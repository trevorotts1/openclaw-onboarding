#!/usr/bin/env python3
"""fleet_preflight.py -- the weekly update's pre-flight checks.

Runs BEFORE any install step. Any enforced failure means NO install on this box
this run: the caller exits with the documented status PAUSED-PREFLIGHT (never a
crash, never a half-changed box). Order: (a) account standing, (b) provider
standing, (c) storage, (d) memory pressure.

  fleet_preflight.py --phase standing --standing blocked   (a, from the shell gate)
  fleet_preflight.py --phase checks                        (b, c, d)
  fleet_preflight.py --phase early                         (c, d; the roll runner, before its snapshot)

MODEL-PROVIDER OR GATE (Trevor, 2026-12-06: "SO LONG AS THEY HAVE EITHER OLLAMA OR
OPENROUTER OR AGNES IN GOOD STANDING THE UPDATE SHOULD WORK"): the model-provider
gate PASSES when AT LEAST ONE of Ollama, OpenRouter or Agnes is in good standing on
this box, and pauses only when EVERY one of them that this box actually has configured
failed. "Configured" means a key resolves for it, or the box's own openclaw.json
models.providers names it, or a fresh external result exists. A provider the client
stopped using is out of play: never a failure, never a pause. One request per provider
(OpenRouter GET /api/v1/key; Ollama/Agnes GET <base>/v1/models; a local Ollama daemon
is probed at /api/tags), never one per model. OpenRouter's embeddings smoke is
informational and can never pause a box. kie.ai is NOT a model provider for this
rule and keeps its own gate. The Gemini key is informational too (Trevor, 2026-12-16):
its result is recorded, never a pause and never a client notice.

SCOPE (BFX-010): provider-billing gates (b) only run for providers the run can touch.
  --scope repo-only | FLEET_PREFLIGHT_SCOPE=repo-only   no provider gate at all (repo-only update)
  --only "66,63"    | FLEET_PREFLIGHT_ONLY="66,63"      only the providers those skills use (PROVIDER_SKILLS)
Storage and memory (c, d) and the account standing gate (a) are never skipped by scope.
FLEET_PREFLIGHT_NO_NOTIFY=1 is the same as --no-notify (no client note).

Exit: 0 = proceed, 10 = PAUSED-PREFLIGHT (reasons on stdout, status in
<root>/fleet-preflight/status.json), 2 = bad arguments. Any other internal error
also exits 0 (fail open: a broken check never freezes a box; same stance as the
fleet standing gate).

Status vocabulary (status.json "status"): "proceed" | "paused-preflight".
Per check: "ok" | "fail" | "warn" | "paused" | "skipped"; providers add
"not-configured" and "external-check-not-wired".

FIRST-WEEK GRACE: standing and provider failures only warn (and notify) until
FLEET_PREFLIGHT_ENFORCE_FROM (UTC). Storage and memory are enforced immediately.

NOTICES: one note per issue per ISO week, through the client's own Telegram
agent (`openclaw message send`, never direct HTTP), to the owner chat from
.workforce-build-state.json, never an operator chat id, never while
ownerSendsHold is set, at most NOTE_CAP_PER_WEEK notes per week. Signed
"Steph, BlackCEO Fleet Manager". The client-facing name is Convert and Flow.

Never prints a key or secret.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path


def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# --- named constants ---------------------------------------------------------
FLEET_PREFLIGHT_ENFORCE_FROM = date(2026, 11, 5)   # UTC; standing/provider checks pause from this day

GIB = 1024 ** 3
# Storage minimum = measured footprint of one update + safety margin. The
# 20261029 roll saw 1-2 GB of snapshot/doctor captures per box (worst case 2),
# the package installs (the OpenClaw npm package, a private Node runtime and the
# npm cache) are estimated at 1 GB, and the margin is 1 GB. The skills snapshot
# keeps its own dynamic check (2x the skills tree + 512 MB) in take_snapshot.
STORAGE_CAPTURES_MAX_BYTES = 2 * GIB
STORAGE_PACKAGE_INSTALLS_BYTES = 1 * GIB
STORAGE_SAFETY_MARGIN_BYTES = 1 * GIB
STORAGE_MIN_FREE_BYTES = STORAGE_CAPTURES_MAX_BYTES + STORAGE_PACKAGE_INSTALLS_BYTES + STORAGE_SAFETY_MARGIN_BYTES

# Memory pressure thresholds. Heavy when ANY of these trips.
MEM_FREE_PCT_MIN = 10            # system-wide free percentage below this (Mac memory_pressure; Linux MemAvailable)
# Trevor's only memory rule (Dec 6, DEC6:3108-3124, 3686): red ONLY above 90 percent pressure.
# kern.memorystatus_vm_pressure_level 2 is Apple's "warn": it sits lit on an idle Mac Mini
# (measured Dec 9 2026 on the operator Mac: level 2, 44-57 percent free, update PAUSED), so
# pausing on 2 is a false red that switched the update's own safety check off (status P12).
# Only 4 (critical) is real pressure; free < 10 percent already covers Trevor's 90 percent line.
MAC_PRESSURE_HEAVY_LEVELS = (4,)
PSI_SOME_AVG60_MAX = 25.0        # Linux /proc/pressure/memory "some avg60" percent
PSI_FULL_AVG60_MAX = 5.0         # Linux /proc/pressure/memory "full avg60" percent
MEMORY_MAX_DEFERRALS = 3         # consecutive pressure-skipped runs; the next run proceeds (bounded retry)

EXTERNAL_STATUS_MAX_AGE_S = 8 * 24 * 3600   # a result older than a week plus a day is ignored
NOTE_CAP_PER_WEEK = 2            # client-message cap: at most this many preflight notes per box per week
SIGNATURE = "Steph, BlackCEO Fleet Manager"
EX_PAUSED = 10

GRACE_TEXT = ("Since this is the first week the system is running, I'm not holding back any of your updates. "
              "Starting next week, the full system goes into effect, and you'll get your latest updates "
              "once everything is resolved.")

PROVIDERS = {  # key -> name a client sees
    "openrouter": "OpenRouter",
    "ollama": "Ollama",
    "agnes": "Agnes AI",
    "kie": "kie.ai",
    "gemini": "the Gemini API key",
}
# ONE read point per provider for results produced by other systems. Each entry
# is read from the single standing file (see read_external_provider_standing).
EXTERNAL_STANDING_KEYS = {p: p for p in PROVIDERS}
# Skill number prefix -> providers whose billing standing that skill's install or QC can touch.
# A skill not listed is provider-unrelated: an --only run of it skips every provider gate.
PROVIDER_SKILLS = {
    "kie": {"07", "28", "46", "47", "48", "66", "67", "68", "72", "74", "75"},
    "openrouter": {"12"},
    "gemini": {"31"},
    "agnes": {"63", "64"},
    "ollama": set(),   # skill 76 is a LOCAL embedder; nothing here uses Ollama Cloud billing
}
# Providers that have a check in this repo: embedding_health's smoke embeds.
REPO_SMOKE = {"gemini": "gemini", "openrouter": "openrouter"}
# The three MODEL providers the OR gate weighs (Trevor, 2026-12-06). kie.ai and the
# Gemini key are deliberately absent: kie.ai keeps its own gate; Gemini is informational.
MODEL_PROVIDERS = ("ollama", "openrouter", "agnes")

# One request per provider, never per model. Each URL is a standing/credential read,
# never a generation call: OpenRouter's /key returns the credential's limit; the
# OpenAI-compatible /models inventory and a local daemon's /api/tags are metadata.
# Agnes is measured on its own authenticated GET /v1/models (2026-09-21).
OPENROUTER_KEY_URL = "https://openrouter.ai/api/v1/key"
OLLAMA_CLOUD_MODELS_URL = "https://ollama.com/v1/models"
AGNES_MODELS_URL = "https://apihub.agnes-ai.com/v1/models"
OLLAMA_LOCAL_TAGS_URL = "http://127.0.0.1:11434/api/tags"
PROVIDER_PROBE_TIMEOUT_S = 15
# Key-name families, in resolution order. Kept here (not imported from llm_score) so
# the preflight has no new module dependency; the canon in secret_names.json is the
# authority and both lists agree with it.
PROVIDER_KEY_NAMES = {
    "openrouter": ("OPENROUTER_API_KEY", "OPENROUTER_KEY", "OPEN_ROUTER_API_KEY"),
    "ollama": ("OLLAMA_CLOUD_API_KEY", "OLLAMA_API_KEY", "OLLAMA_KEY", "OLLAMA_TOKEN"),
    "agnes": ("AGNES_API_KEY", "AGNES_AI_API_KEY", "AGNES_KEY"),
    "gemini": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
}
# The host fragment that marks a models.providers entry as belonging to a provider.
PROVIDER_HOST_FRAGMENTS = {
    "openrouter": "openrouter.ai",
    "ollama": "ollama.com",
    "agnes": "agnes-ai.com",
    "gemini": "generativelanguage.googleapis.com",
}
_AUTH_BILLING = re.compile(r"\b(401|402|403|429)\b|quota|billing|credit|insufficient|depleted|exhausted|"
                           r"invalid.*key|api key|permission|unauthori[sz]ed|forbidden", re.I)


# --- small helpers -----------------------------------------------------------
def now_utc() -> datetime:
    v = os.environ.get("FLEET_PREFLIGHT_NOW")      # test seam: ISO date or datetime, UTC
    if v:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(timezone.utc) if "T" in v \
            else datetime.fromisoformat(v).replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def grace_active(now: datetime | None = None) -> bool:
    return (now or now_utc()).date() < FLEET_PREFLIGHT_ENFORCE_FROM


def resolve_root(arg: str = "") -> Path:
    if arg:   # an explicit root always wins, even before it has an openclaw.json
        return Path(arg)
    for r in (os.environ.get("OPENCLAW_ROOT", ""), "/data/.openclaw", str(Path.home() / ".openclaw")):
        if r and (Path(r) / "openclaw.json").exists():
            return Path(r)
    return Path(os.environ.get("OPENCLAW_ROOT") or Path.home() / ".openclaw")


def _load_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(p: Path, d: dict) -> None:
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(d, indent=2, sort_keys=True))
        os.replace(tmp, p)
    except OSError:
        pass


def state_dir(root: Path) -> Path:
    return root / "fleet-preflight"


# --- (b) provider standing ---------------------------------------------------
def read_external_provider_standing(root: Path, provider: str) -> dict | None:
    """THE read point for provider results produced by other systems. One file,
    FLEET_PROVIDER_STANDING_FILE or <root>/provider-standing.json:
      {"<provider>": {"status": "ok"|"fail", "checked_at": "<ISO UTC>", "detail": "..."}}
    Returns the entry, or None when there is none (or it is stale/malformed)."""
    f = Path(os.environ.get("FLEET_PROVIDER_STANDING_FILE") or root / "provider-standing.json")
    ent = _load_json(f).get(EXTERNAL_STANDING_KEYS[provider])
    if not isinstance(ent, dict) or ent.get("status") not in ("ok", "fail"):
        return None
    try:
        age = now_utc().timestamp() - datetime.fromisoformat(str(ent.get("checked_at")).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None
    return ent if -3600 <= age <= EXTERNAL_STATUS_MAX_AGE_S else None


def _redact(detail: str) -> str:
    """Never let a key-shaped token reach status.json, a notice or stdout."""
    return re.sub(r"[A-Za-z0-9_-]{24,}", "<redacted>", str(detail))[:160]


def _resolve_key(provider: str, cfg: dict) -> str:
    """The box's own key for `provider`, via embedding_health's resolution order
    (OS env -> openclaw.json env.vars -> Mac gateway env file). "" when absent."""
    try:
        import embedding_health as eh  # type: ignore
        for name in PROVIDER_KEY_NAMES.get(provider, ()):
            key = eh._get_api_key(name, cfg)
            if key:
                return key
    except Exception:  # noqa: BLE001 -- no key resolves if the reader is broken
        pass
    return ""


def _provider_configured(provider: str, cfg: dict, key: str, external: dict | None) -> bool:
    """Does this box actually use this provider? A key that resolves, a models.providers
    entry whose baseUrl names the provider, or a fresh external result all say yes. A
    provider the client stopped using (none of those) is skipped, never failed."""
    if key or external:
        return True
    frag = PROVIDER_HOST_FRAGMENTS.get(provider, "")
    try:
        provs = (cfg.get("models") or {}).get("providers") or {}
        entries = provs.values() if isinstance(provs, dict) else provs
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if frag and frag in str(entry.get("baseUrl") or entry.get("base_url") or "").lower():
                return True
    except Exception:  # noqa: BLE001 -- a malformed config names nothing
        pass
    return False


def _get_json(url: str, key: str = "") -> tuple[int, dict | None, str]:
    """ONE GET. Returns (status, body, error-class-name). status 0 = transport failure.
    The key goes into the Authorization header and nowhere else; no caller sees it."""
    import urllib.error
    import urllib.request
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with _open_keyed(req, timeout=PROVIDER_PROBE_TIMEOUT_S) as resp:
            raw = resp.read() or b"{}"
            code = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as e:
        code = int(e.code)
        try:
            e.close()
        except Exception:  # noqa: BLE001
            pass
        return code, None, ""
    except Exception as e:  # noqa: BLE001 -- timeout / DNS / TLS
        return 0, None, e.__class__.__name__
    try:
        body = json.loads(raw)
    except ValueError:
        return code, None, "unreadable body"
    return code, (body if isinstance(body, dict) else None), ""


def openrouter_standing(key: str) -> tuple[str, str]:
    """OpenRouter standing: GET /api/v1/key with the box's own key.
    "ok" on 200 with credit left; "fail" on 401/403 or limit_remaining <= 0;
    "warn" on any network/parse problem (fail open). Never echoes the key."""
    code, body, err = _get_json(OPENROUTER_KEY_URL, key)
    if code == 0:
        return "warn", f"GET /api/v1/key could not run ({err}); standing not decided (fail open)"
    if code in (401, 403):
        return "fail", f"GET /api/v1/key answered HTTP {code}: the OpenRouter key is not accepted"
    if code != 200:
        return "warn", f"GET /api/v1/key answered HTTP {code}; standing not decided (fail open)"
    data = (body or {}).get("data")
    if not isinstance(data, dict):
        return "warn", "GET /api/v1/key answered without a data object; standing not decided (fail open)"
    remaining, limit = data.get("limit_remaining"), data.get("limit")
    try:
        if remaining is not None and float(remaining) <= 0:
            return "fail", f"GET /api/v1/key answered 200 but limit_remaining is {remaining} (limit {limit})"
    except (TypeError, ValueError):
        return "warn", "GET /api/v1/key returned an unreadable limit_remaining; standing not decided (fail open)"
    if limit is not None:
        return "ok", f"GET /api/v1/key OK (limit {limit}, remaining {remaining})"
    return "ok", "GET /api/v1/key OK (no spend limit set)"


def _models_standing(url: str, key: str, label: str, err_hint: str = "") -> tuple[str, str]:
    """Standing from ONE authenticated inventory GET (<base>/v1/models). 200 = ok;
    401/403 = fail; anything else, or a transport problem, = warn (fail open)."""
    code, body, err = _get_json(url, key)
    if code == 0:
        return "warn", f"{label} could not be reached ({err}); standing not decided (fail open)"
    if code in (401, 403):
        return "fail", f"{label} answered HTTP {code}: the key is not accepted{err_hint}"
    if code != 200:
        return "warn", f"{label} answered HTTP {code}; standing not decided (fail open)"
    models = (body or {}).get("data")
    if isinstance(models, list):
        return "ok", f"{label} OK ({len(models)} models listed)"
    return "ok", f"{label} OK"


def _local_ollama_running() -> bool:
    """A local Ollama daemon is a model provider even with no cloud key: its tags
    endpoint needs no credential. One request; an absent daemon is not configured."""
    code, body, _err = _get_json(OLLAMA_LOCAL_TAGS_URL)
    return code == 200 and isinstance((body or {}).get("models"), list)


def _local_ollama_configured(cfg: dict) -> bool:
    """Cheap, no-request check that this box even expects a local daemon: its
    models.providers entry for Ollama points at loopback. Used to decide whether
    a no-key Ollama is worth one probe at all."""
    try:
        provs = (cfg.get("models") or {}).get("providers") or {}
        entries = provs.values() if isinstance(provs, dict) else provs
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            base = str(entry.get("baseUrl") or entry.get("base_url") or "").lower()
            if "127.0.0.1" in base or "localhost" in base:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _ollama_standing(key: str) -> tuple[str, str]:
    """Ollama standing -- ONE request. With a cloud key the cloud inventory (Bearer
    key) decides: 200 ok, 401/403 fail, else warn. With no cloud key, a local daemon
    is the provider: /api/tags is unauthenticated and a 200 with a models list means
    it answers. Never judge a KEY by /api/tags -- that endpoint is public and returns
    200 for any key (measured trap, orchestrator task-64 bug 3)."""
    if not key:
        if _local_ollama_running():
            return "ok", "local Ollama daemon answers /api/tags (no cloud key on this box)"
        return "warn", "no Ollama cloud key and no local daemon; standing not decided (fail open)"
    return _models_standing(OLLAMA_CLOUD_MODELS_URL, key, "GET ollama.com/v1/models",
                            " (never probed via /api/tags: that endpoint is public)")


def _box_embedder(root: Path) -> str:
    """The embedder this box actually uses (memory.search.provider), for the
    embeddings-not-available warning text. A label only; failure is harmless."""
    try:
        import embedding_health as eh  # type: ignore
        prov = eh._resolve_memory_search_provider(eh.load_openclaw_json(root))
        return str(prov).strip() if prov else "not configured"
    except Exception:  # noqa: BLE001 -- only a label
        return "not reported"


def _openrouter_probe(key: str, root: Path) -> tuple[str, str]:
    """OpenRouter's one request is /key (standing); its embeddings smoke is
    informational and folds into the detail, never into the verdict."""
    standing, detail = openrouter_standing(key)
    if standing != "ok":
        return standing, detail
    try:
        import embedding_health as eh  # type: ignore
        ok, emb_detail = eh._smoke_embed_openrouter(key)
    except Exception as e:  # noqa: BLE001 -- informational only
        return "ok", f"{detail}; embeddings smoke could not run ({e.__class__.__name__})"
    if ok:
        return "ok", f"{detail}; embeddings OK"
    return "ok", (f"{detail}; embeddings not available for this key "
                  f"(this box's embedder is {_box_embedder(root)}) -- informational, never a pause")


def _model_provider_probe(provider: str, key: str, root: Path) -> tuple[str, str]:
    """ONE request for one model provider. -> (status, detail)."""
    if provider == "openrouter":
        return _openrouter_probe(key, root)
    if provider == "ollama":
        return _ollama_standing(key)
    return _models_standing(AGNES_MODELS_URL, key, "GET agnes-ai.com/v1/models")


def _repo_smoke(provider: str, root: Path) -> tuple[str, str] | None:
    """The repo's own check for the providers that keep a non-OR gate: today that is
    the Gemini key's smoke embed ("gemini"). (status, detail), or None when the box
    has no key. A transient failure is "warn", never "fail". The model providers
    (Ollama, OpenRouter, Agnes) are judged by _model_provider_probe under the OR gate."""
    try:
        import embedding_health as eh  # type: ignore
        cfg = eh.load_openclaw_json(root)
        key = _resolve_key("gemini", cfg)
        if not key:
            return None
        ok, detail = eh._smoke_embed_google(key)
    except Exception as e:  # noqa: BLE001 -- a broken check never blocks
        return "warn", f"check could not run ({e.__class__.__name__})"
    detail = _redact(detail)
    if ok:
        return "ok", detail
    return ("fail" if _AUTH_BILLING.search(detail) else "warn"), detail


def providers_in_scope(scope: str = "", only: str = "") -> set:
    """The providers this run may be paused for. repo-only = none; --only = those its skills use."""
    if (scope or "").strip().lower() == "repo-only":
        return set()
    wanted = {s.strip().split("-")[0] for s in (only or "").split(",") if s.strip()}
    if not wanted:
        return set(PROVIDERS)
    return {p for p, skills in PROVIDER_SKILLS.items() if skills & wanted}


def check_providers(root: Path, wanted: set | None = None) -> dict:
    """Provider standing for this box.

    Model providers (Ollama, OpenRouter, Agnes) are weighed by the OR gate: each one
    this box has configured is probed once; each one it does not have is "skipped"
    (never a failure); the gate's verdict is "ok" when at least one probe is in good
    standing and "fail" only when every configured one failed. A transport/inconclusive
    probe is "warn" and counts as neither good nor failed standing.

    kie.ai keeps its old gate unchanged. The Gemini key is informational only.
    """
    out = {}
    cfg, seen = {}, {}
    for p in PROVIDERS:
        if wanted is not None and p not in wanted:
            out[p] = {"status": "skipped", "source": "scope", "detail": "not used by this run"}
            continue
        if p not in MODEL_PROVIDERS:
            repo = _repo_smoke(p, root) if p in REPO_SMOKE else None
            if repo and repo[0] != "warn":
                out[p] = {"status": repo[0], "source": "repo-smoke", "detail": repo[1]}
                continue
            ext = read_external_provider_standing(root, p)
            if ext:
                out[p] = {"status": ext["status"], "source": "external",
                          "detail": str(ext.get("detail", ""))[:160]}
            elif repo:   # inconclusive repo check, nothing external
                out[p] = {"status": "warn", "source": "repo-smoke", "detail": repo[1]}
            elif p in REPO_SMOKE:
                out[p] = {"status": "not-configured", "source": "none", "detail": "no key on this box"}
            else:
                out[p] = {"status": "external-check-not-wired", "source": "none",
                          "detail": "no repo check and no result at the external read point"}
            continue
        if not cfg:   # one config read for every model provider on this box
            try:
                import embedding_health as eh  # type: ignore
                cfg = eh.load_openclaw_json(root) or {}
            except Exception:  # noqa: BLE001
                cfg = {}
        key = _resolve_key(p, cfg)
        ext = read_external_provider_standing(root, p)
        if not _provider_configured(p, cfg, key, ext):
            out[p] = {"status": "skipped", "source": "not-configured",
                      "detail": "no key and not in this box's model config (provider not used here)"}
            continue
        if not key:
            if ext:   # a fresh external result decides when no key resolves
                out[p] = {"status": ext["status"], "source": "external",
                          "detail": str(ext.get("detail", ""))[:160]}
                seen[p] = out[p]["status"]
                continue
            if p == "ollama":
                # No cloud key: the box may be served by its own local daemon. Only
                # probe loopback when the config even names one -- no blind requests.
                if _local_ollama_configured(cfg):
                    status, detail = _ollama_standing("")
                else:
                    status, detail = "warn", (
                        "in this box's model config but no cloud key and no local daemon "
                        "named; standing not decided (fail open)")
            else:
                status, detail = "warn", (
                    f"{PROVIDERS[p]} is in this box's model config but no key resolves; "
                    "standing not decided (fail open)")
            out[p] = {"status": status, "source": "repo-probe", "detail": _redact(detail)}
            seen[p] = status
            continue
        status, detail = _model_provider_probe(p, key, root)
        out[p] = {"status": status, "source": "repo-probe", "detail": _redact(detail)}
        seen[p] = status

    g = out.get("gemini")
    if g and g["status"] == "fail":   # Trevor, 2026-12-20: any Gemini failure (repo smoke or external) is a WARN.
        g.update(status="warn", enforced=False, informational=True)
    gate = _or_gate(seen, out)
    if gate:
        out["_model_provider_gate"] = gate
    return out


def _or_gate(seen: dict, out: dict) -> dict:
    """The OR gate's verdict over the configured model providers.
    - nobody configured -> "skipped" (nothing to weigh; never a pause)
    - any "ok"        -> "ok"
    - any "warn"      -> "warn"  (inconclusive, fail open)
    - all "fail"      -> "fail"  (THE only pause case)
    """
    configured = [p for p in MODEL_PROVIDERS if seen.get(p) in ("ok", "fail", "warn")]
    if not configured:
        return {"status": "skipped", "configured": [],
                "detail": "no model provider configured on this box; nothing to weigh"}
    statuses = {p: seen[p] for p in configured}
    if "ok" in statuses.values():
        ok = [p for p, s in statuses.items() if s == "ok"]
        return {"status": "ok", "configured": configured,
                "detail": "in good standing: " + ", ".join(ok)}
    if "warn" in statuses.values():
        return {"status": "warn", "configured": configured,
                "detail": "no model provider is confirmed in good standing; inconclusive (fail open)"}
    return {"status": "fail", "configured": configured,
            "detail": "every configured model provider failed: " + ", ".join(configured)}


# --- (c) storage -------------------------------------------------------------
def check_storage(root: Path) -> dict:
    ov = os.environ.get("FLEET_PREFLIGHT_FREE_BYTES")
    try:
        free = int(ov) if ov else shutil.disk_usage(root if root.exists() else root.parent).free
    except (OSError, ValueError) as e:
        return {"status": "warn", "detail": f"could not measure free space ({e.__class__.__name__})"}
    ok = free >= STORAGE_MIN_FREE_BYTES
    return {"status": "ok" if ok else "fail", "free_bytes": free, "required_bytes": STORAGE_MIN_FREE_BYTES,
            "detail": f"{free // 2**20} MB free, {STORAGE_MIN_FREE_BYTES // 2**20} MB needed"}


# --- (d) memory pressure -----------------------------------------------------
def _run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def memory_reading() -> dict:
    """{"free_pct", "level" (Mac), "psi_some", "psi_full"}; absent keys = not measurable."""
    r: dict = {}
    for env, key, cast in (("FLEET_PREFLIGHT_MEM_FREE_PCT", "free_pct", float),
                           ("FLEET_PREFLIGHT_MAC_LEVEL", "level", int),
                           ("FLEET_PREFLIGHT_PSI_SOME", "psi_some", float),
                           ("FLEET_PREFLIGHT_PSI_FULL", "psi_full", float)):
        if os.environ.get(env):
            r[key] = cast(os.environ[env])
    if r:
        return r
    if sys.platform == "darwin":
        m = re.search(r"free percentage:\s*(\d+)", _run("memory_pressure"))
        if m:
            r["free_pct"] = float(m.group(1))
        m = re.search(r"^\s*(\d+)\s*$", _run("sysctl", "-n", "kern.memorystatus_vm_pressure_level"), re.M)
        if m:
            r["level"] = int(m.group(1))
        return r
    try:   # Linux / Docker
        mi = {k: int(v) for k, v in re.findall(r"^(MemTotal|MemAvailable):\s+(\d+)", Path("/proc/meminfo").read_text(), re.M)}
        if mi.get("MemTotal"):
            r["free_pct"] = 100.0 * mi.get("MemAvailable", 0) / mi["MemTotal"]
        psi = Path("/proc/pressure/memory").read_text()
        for kind in ("some", "full"):
            m = re.search(rf"^{kind} avg10=\S+ avg60=([\d.]+)", psi, re.M)
            if m:
                r[f"psi_{kind}"] = float(m.group(1))
    except OSError:
        pass
    return r


def check_memory(root: Path, run_id: str, count: bool = True) -> dict:
    rd = memory_reading()
    why = []
    if rd.get("free_pct") is not None and rd["free_pct"] < MEM_FREE_PCT_MIN:
        why.append(f"free memory {rd['free_pct']:.0f}% < {MEM_FREE_PCT_MIN}%")
    if rd.get("level") in MAC_PRESSURE_HEAVY_LEVELS:
        why.append(f"memory pressure level {rd['level']} (critical)")
    if rd.get("psi_some") is not None and rd["psi_some"] > PSI_SOME_AVG60_MAX:
        why.append(f"memory stall some avg60 {rd['psi_some']}% > {PSI_SOME_AVG60_MAX}%")
    if rd.get("psi_full") is not None and rd["psi_full"] > PSI_FULL_AVG60_MAX:
        why.append(f"memory stall full avg60 {rd['psi_full']}% > {PSI_FULL_AVG60_MAX}%")
    sf = state_dir(root) / "memory-deferrals.json"
    st = _load_json(sf)
    out = {"status": "ok", "reading": rd, "detail": "; ".join(why) or "normal"}
    if not why:
        if st.get("count"):
            _write_json(sf, {"count": 0, "run_id": run_id})
        return out
    if st.get("run_id") != run_id and count:
        st = {"count": int(st.get("count") or 0) + 1, "run_id": run_id}
        _write_json(sf, st)
    n = int(st.get("count") or 0)
    if n > MEMORY_MAX_DEFERRALS:   # bounded: after this many skipped runs, install anyway
        out.update(status="warn", detail=out["detail"] + f"; deferred {n - 1} runs already, proceeding (bound {MEMORY_MAX_DEFERRALS})")
    else:
        out.update(status="fail", deferrals=n)
    return out


# --- notices -----------------------------------------------------------------
def _operator_chat_ids() -> set:
    try:
        t = (HERE / "nudge-incomplete-interviews.py").read_text()
        return set(re.findall(r"\d{6,}", re.search(r"OPERATOR_CHAT_IDS\s*=\s*\{([^}]*)\}", t).group(1)))
    except (OSError, AttributeError):
        return set()


def _owner_chat(root: Path) -> str:
    for ws in (root / "workspace", root):
        c = str(_load_json(ws / ".workforce-build-state.json").get("ownerChat") or "").strip()
        if c:
            return c.replace("telegram:", "").replace("tg:", "")
    return ""


def _held(root: Path) -> bool:
    for ws in (root / "workspace", root):
        f = ws / ".workforce-build-state.json"
        if f.exists():
            return _load_json(f).get("ownerSendsHold") is True
    return False


def note_text(issue: str, detail: str = "", grace: bool = False) -> str:
    """Plain, ELI5, signed. Convert and Flow is the only product name used."""
    if issue == "storage":
        body = ("Your computer is running low on storage space, so I'm not installing this week's update yet. "
                "I'll let you know so your AI can help you free up space. Nothing is broken and nothing was changed.")
    elif issue == "memory":
        body = ("Your computer is busy right now. I'm waiting so nothing gets interrupted, "
                "and I'll try again at the next scheduled update.")
    elif issue == "standing":
        body = "I ran the account standing check for your update and it did not pass."
    else:
        body = f"I ran the connection check for {detail} and it did not pass."
    if issue in ("standing", "provider"):
        body += " " + (GRACE_TEXT if grace else
                       "I'm holding this week's update. Once everything is resolved, you'll get your latest updates.")
    return f"{body}\n\n- {SIGNATURE}"


def _week_key(now: datetime) -> str:
    y, w, _ = now.isocalendar()
    return f"{y}-W{w:02d}"


def send_note(root: Path, issue_key: str, text: str, now: datetime | None = None) -> str:
    """One note per issue per ISO week. Returns "sent", or the reason it was not."""
    now = now or now_utc()
    nf = state_dir(root) / "notices.json"
    led = _load_json(nf)
    wk = _week_key(now)
    week = led.get(wk) if isinstance(led.get(wk), dict) else {}
    if issue_key in week:
        return "already-noted-this-week"
    if len(week) >= NOTE_CAP_PER_WEEK:
        return "weekly-note-cap"
    chat = _owner_chat(root)
    if not chat:
        return "no-owner-chat"
    if chat in _operator_chat_ids():
        return "refused-operator-chat"
    if _held(root):
        return "owner-sends-hold"
    if os.environ.get("FLEET_PREFLIGHT_NO_SEND") == "1" or not shutil.which("openclaw"):
        return "not-sent-no-gateway-cli"
    try:
        r = subprocess.run(["openclaw", "message", "send", "--channel", "telegram", "--target", chat,
                            "--message", text, "--json"], capture_output=True, text=True, timeout=30)
        from interview_invitation import acknowledgement  # type: ignore
        ok = r.returncode == 0 and acknowledgement(json.loads(r.stdout), chat) is not None
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        return "send-unverified"   # not recorded, so the next run may try again
    led = {wk: {**week, issue_key: now.strftime("%Y-%m-%dT%H:%M:%SZ")}}   # older weeks are dropped
    _write_json(nf, led)
    return "sent"


# --- orchestration -----------------------------------------------------------
def run(phase: str, root: Path, standing: str = "unknown", notify: bool = True, run_id: str = "",
        scope: str = "", only: str = "") -> dict:
    if os.environ.get("FLEET_PREFLIGHT_NO_NOTIFY") == "1":
        notify = False
    now = now_utc()
    grace = grace_active(now)
    run_id = run_id or os.environ.get("FLEET_PREFLIGHT_RUN_ID") or str(os.getpid())
    checks: dict = {}
    pauses: list = []      # (issue_key, text, label)
    notes: dict = {}
    notes_q: list = []   # (issue key, text), in check order

    if phase == "standing":
        blocked = standing == "blocked"
        checks["standing"] = {"status": ("warn" if grace else "paused") if blocked else "ok", "verdict": standing}
        if blocked:
            notes_q.append(("standing", note_text("standing", "", grace)))
            if not grace:
                pauses.append("account standing")
    if phase == "checks":
        pv = check_providers(root, providers_in_scope(scope, only))
        gate = pv.pop("_model_provider_gate", None)
        checks["providers"] = pv
        if gate:
            checks["model_provider_gate"] = gate
        # Model providers (Ollama/OpenRouter/Agnes) are weighed by the OR gate: a
        # per-provider "fail" is NOT a pause while any of them is in good standing.
        # kie.ai keeps the per-provider rule, unchanged. Gemini is informational.
        gate_failed = bool(gate and gate["status"] == "fail")
        for p, r in pv.items():
            if r["status"] != "fail":
                continue
            if p in MODEL_PROVIDERS:
                # The gate speaks for all three of them; the per-provider fail is
                # recorded in status.json and never becomes its own pause reason.
                r["enforced"] = gate_failed and not grace
                r["or_gate"] = gate["status"] if gate else "skipped"
                continue
            if p == "gemini":
                # Trevor, 2026-12-16: the Gemini key is no longer a requirement.
                r["enforced"] = False
                r["informational"] = True
                continue
            r["enforced"] = not grace
            notes_q.append((f"provider:{p}", note_text("provider", PROVIDERS[p], grace)))
            if not grace:
                pauses.append(f"{PROVIDERS[p]} standing")
        if gate_failed:
            # THE one model-provider pause: every configured one failed.
            notes_q.append(("provider:model", note_text("provider", "your AI model providers", grace)))
            if not grace:
                pauses.append("model provider standing")
        checks["providers_grace_warn_only"] = grace
    if phase in ("checks", "early"):
        checks["storage"] = check_storage(root)
        if checks["storage"]["status"] == "fail":
            pauses.append("storage"); notes_q.append(("storage", note_text("storage")))
        checks["memory"] = check_memory(root, run_id)
        if checks["memory"]["status"] == "fail":
            pauses.append("memory pressure"); notes_q.append(("memory", note_text("memory")))
    if notify:
        for key, text in notes_q:
            notes[key] = send_note(root, key, text, now)
    status = "paused-preflight" if pauses else "proceed"
    res = {"status": status, "phase": phase, "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "enforce_from": FLEET_PREFLIGHT_ENFORCE_FROM.isoformat(), "grace_active": grace,
           "pause_reasons": pauses, "checks": checks, "notices": notes}
    prev = _load_json(state_dir(root) / "status.json").get("checks") or {}
    _write_json(state_dir(root) / "status.json", {**res, "checks": {**prev, **checks}})
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--phase", choices=("standing", "checks", "early"), required=True)
    ap.add_argument("--standing", choices=("allowed", "blocked", "unknown"), default="unknown")
    ap.add_argument("--root", default="")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--scope", default=os.environ.get("FLEET_PREFLIGHT_SCOPE", ""), choices=("", "repo-only"))
    ap.add_argument("--only", default=os.environ.get("FLEET_PREFLIGHT_ONLY", ""))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        res = run(a.phase, resolve_root(a.root), a.standing, not a.no_notify, scope=a.scope, only=a.only)
    except Exception as e:  # noqa: BLE001 -- fail open
        print(f"[fleet-preflight] internal error ({e.__class__.__name__}); proceeding (fail open)")
        return 0
    if a.json:
        print(json.dumps(res, indent=2, sort_keys=True))
    if res["status"] == "paused-preflight":
        print("FLEET-PREFLIGHT-PAUSED: " + ", ".join(res["pause_reasons"]))
        return EX_PAUSED
    for name, c in res["checks"].items():
        if isinstance(c, dict) and c.get("status") in ("warn",):
            print(f"[fleet-preflight] {name}: warn (grace or inconclusive) -- proceeding")
    print("[fleet-preflight] proceed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
