#!/usr/bin/env python3
"""
embedding_health.py — PRD Addendum B item B.6 (P1)
=====================================================
Per-box embedding-provider health check, covering ALL THREE embedding consumers:

  Index 1 — OpenClaw memory search
             (memory.search, or agents.defaults.memorySearch on older OpenClaw;
              ~/.openclaw/memory/*.sqlite meta stamp)
  Index 2 — Persona gemini-index
             (gemini-embedding-2 @3072; ~/.openclaw/gemini-index/ stamp)
  Index 3 — CC SOP embeddings
             (mission-control.db; sqlite stamp in the Command Center DB)

For EACH index three legs are checked:
  (a) Embedding-CAPABLE provider configured + key present + one cheap smoke embed.
      Ollama Cloud is NEVER embedding-capable (hard rule — no exceptions).
  (b) The index's stamped provider/model/dim matches the currently configured
      provider.  Mismatch -> FLAG RE-INDEX (not a pass).
  (c) The configured generative provider is NEVER assumed to embed.

LOCAL OLLAMA MODE (explicit per-box opt-in, free): a persona index whose rows
are stamped provider='ollama' (embedding_engine.py --reembed-local), or a CC
SOP store carrying the `sop_embeddings_local_provider` marker (the CC's
SOP_EMBEDDING_PROVIDER=ollama backfill), is checked against its OWN contract:
leg-a smoke-embeds against the LOOPBACK Ollama (OLLAMA_EMBED_URL, default
http://127.0.0.1:11434) with the stamped model and dims. Ollama Cloud still
never embeds: a non-loopback URL fails leg-a/leg-c.

Failures are LOUD and name both the index and the specific failed leg.

Also verifies that the memorySearch fallback config (PRD item 2.6) is present
(memory.search.fallback -- agents.defaults.memorySearch.fallback on older
OpenClaw -- exists and is non-empty).

This module is designed to run:
  - Inline, called from fleet_refresh_runner.py (step_embedding_health)
  - Standalone:  python3 embedding_health.py [--json] [--openclaw-root <path>]

Output (JSON) schema:
  {
    "overall": "pass" | "fail" | "warn",
    "indexes": {
      "memory_search":   <IndexResult>,
      "persona_gemini":  <IndexResult>,
      "cc_sop":          <IndexResult>
    },
    "memory_fallback_ok":  bool,
    "memory_fallback_val": str | null,
    "errors":  [str, ...],
    "warnings":[str, ...],
    "notes":   [str, ...]
  }

  IndexResult:
  {
    "name":                           str,
    "leg_a_provider_capable":         bool,
    "leg_a_smoke":                    bool | null,   # null = provider not capable (smoke not attempted)
    "leg_b_stamp_match":              bool | null,   # null = no stamp on disk (not yet indexed)
    "leg_b_detail":                   str,
    "leg_c_generative_not_embedding": bool,
    "pass":                           bool,
    "needs_reindex":                  bool,
    "errors":                         [str],
    "warnings":                       [str]
  }

PRD Addendum B.6 — ships in v11.16.0
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import urllib.request
from pathlib import Path
from typing import Optional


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

# ── Colour helpers ─────────────────────────────────────────────────────────────
RED    = "\033[0;31m"
YELLOW = "\033[1;33m"
GREEN  = "\033[0;32m"
CYAN   = "\033[0;36m"
NC     = "\033[0m"


def _err(msg: str)  -> None: print(f"{RED}[embedding-health] FAIL  {msg}{NC}", file=sys.stderr)
def _warn(msg: str) -> None: print(f"{YELLOW}[embedding-health] WARN  {msg}{NC}", file=sys.stderr)
def _info(msg: str) -> None: print(f"{CYAN}[embedding-health] INFO  {msg}{NC}", file=sys.stderr)
def _ok(msg: str)   -> None: print(f"{GREEN}[embedding-health] PASS  {msg}{NC}", file=sys.stderr)


# ── Hard rule: providers that are NEVER embedding-capable ──────────────────────
# Ollama Cloud serves ONLY generative models.  Any box configured to use Ollama
# Cloud as its embedding provider is BROKEN.  This list is authoritative and is
# checked in leg (a) and leg (c) for every index.
NEVER_EMBEDDING_PROVIDERS = frozenset([
    "ollama",         # when baseUrl == https://ollama.com (cloud mode)
    "ollama:cloud",
    "ollama_cloud",
])

# Providers that CAN embed (canonical set known at release time)
EMBEDDING_CAPABLE_PROVIDERS = frozenset([
    "google",
    "gemini",
    "openai",
    "openrouter",   # only for text-embedding-3-small via OpenRouter
    "azure",
    "cohere",
    "voyageai",
    "voyage",
])

# Canonical embedding model for the persona gemini-index (PRD 1.8)
GEMINI_EMBED_MODEL = "gemini-embedding-2"
GEMINI_EMBED_DIMS  = 3072

# OpenAI / OpenRouter fallback for memory search
OPENAI_EMBED_MODEL = "text-embedding-3-small"
OPENAI_EMBED_DIMS  = 1536


# ─────────────────────────────────────────────────────────────────────────────
# Provider resolution helpers
# ─────────────────────────────────────────────────────────────────────────────

def _is_ollama_cloud(openclaw_json: dict) -> bool:
    """Return True if the Ollama provider baseUrl points to ollama.com (Cloud)."""
    try:
        base_url = (
            openclaw_json
            .get("models", {})
            .get("providers", {})
            .get("ollama", {})
            .get("baseUrl", "")
            or ""
        )
        return "ollama.com" in base_url.lower()
    except Exception:
        return False


def _memory_search_cfg(openclaw_json: dict) -> dict:
    """The memory-search block. Current OpenClaw keeps it at top-level
    memory.search; older releases at agents.defaults.memorySearch. Reading only
    the old key failed Index 1 on every current box ("no memorySearch.provider
    configured") while memory search was configured and on."""
    try:
        cur = (openclaw_json.get("memory") or {}).get("search")
        if isinstance(cur, dict) and cur:
            return cur
        return ((openclaw_json.get("agents") or {}).get("defaults") or {}).get("memorySearch") or {}
    except AttributeError:
        return {}


def _memory_search_is_ollama_cloud(provider: str, openclaw_json: dict) -> bool:
    """Ollama Cloud as the MEMORY-SEARCH provider. An ollama memory search with
    its own remote.baseUrl embeds there: a local Ollama (127.0.0.1:11434) is not
    Cloud, even when the chat provider models.providers.ollama is ollama.com.
    Judging it by the chat provider failed every box on local embeddings."""
    if (provider or "").lower().strip() == "ollama":
        remote = (_memory_search_cfg(openclaw_json).get("remote") or {})
        base = str(remote.get("baseUrl") or "").strip() if isinstance(remote, dict) else ""
        if base:
            return "ollama.com" in base.lower()
    return _provider_is_ollama_cloud(provider, openclaw_json)


def _resolve_memory_search_provider(openclaw_json: dict) -> Optional[str]:
    """Return the memory-search provider (memory.search / agents.defaults.memorySearch)."""
    return _memory_search_cfg(openclaw_json).get("provider")


def _resolve_memory_search_fallback(openclaw_json: dict) -> Optional[str]:
    """Return the memory-search fallback (PRD 2.6)."""
    return _memory_search_cfg(openclaw_json).get("fallback")


# DEC 8 WS14 item 2 (row 25): the operator Mac carries the literal text "none"
# as its memorySearch fallback and the old check passed it because the string
# was non-empty. These values mean the fallback is OFF, not configured.
FALLBACK_OFF_VALUES = frozenset(["none", "off", "false", "disabled", "null", "0", "-"])


def _memory_fallback_verdict(openclaw_json: dict) -> tuple[bool, Optional[str], str]:
    """(ok, value, why) for memory.search.fallback.

    ok is False when the key is absent, empty, or one of FALLBACK_OFF_VALUES.
    `value` is the raw configured value (shown in the report so the reader sees
    exactly what is set). `why` is a one-line explanation for a False."""
    raw = _resolve_memory_search_fallback(openclaw_json)
    value = None if raw is None else str(raw)
    shown = "null" if value is None else f"'{value}'"
    if value is None:
        return False, None, f"memory.search.fallback is not set (missing). Configure it (e.g. 'openai' or 'google')."
    stripped = value.strip()
    if not stripped:
        return False, value, "memory.search.fallback is empty. Configure it (e.g. 'openai' or 'google')."
    if stripped.lower() in FALLBACK_OFF_VALUES:
        return (False, value,
                f"memory.search.fallback is {shown}, which means OFF: memory search has no "
                f"fallback provider when the primary embedder is unavailable. This tool changes "
                f"no setting; set memory.search.fallback to an embedding-capable provider "
                f"(e.g. 'openai' or 'google') on this box yourself.")
    return True, value, f"memory.search.fallback is {shown}"


def _openclaw_env_vars(openclaw_json: Optional[dict]) -> dict:
    """
    Return the box's OWN openclaw.json env.vars map (env.vars).

    Bug-fix (v11.18.1): on gateway boxes the embedding key is wired into
    openclaw.json `env.vars` (and may not be exported into this Python process's
    OS env). NO CO-MINGLING: this reads env.vars ONLY from the openclaw_json
    already parsed for THIS box — it never borrows another box's key or hits
    another gateway.
    """
    if not isinstance(openclaw_json, dict):
        return {}
    env = openclaw_json.get("env", {})
    if not isinstance(env, dict):
        return {}
    vars_ = env.get("vars", {})
    return vars_ if isinstance(vars_, dict) else {}


def _load_gateway_env_file() -> dict:
    """
    Load the Mac OpenClaw launchd gateway env snapshot file.

    On Mac clients the gateway is managed by launchd and its env vars are
    loaded from a static snapshot file that is NOT inherited by subprocess
    environments (per the openclaw-mac-gateway-env-and-slack memory pattern):

        ~/.openclaw/service-env/ai.openclaw.gateway.env

    Returns an empty dict if the file is absent or unparseable.
    This is checked as a third source in _get_api_key (after os.environ and
    openclaw_json["env"]["vars"]) so Mac clients find their embedding keys
    without any co-mingling.
    """
    candidates = [
        Path.home() / ".openclaw" / "service-env" / "ai.openclaw.gateway.env",
        Path("/data/.openclaw/service-env/ai.openclaw.gateway.env"),
    ]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        result: dict = {}
        try:
            for line in candidate.read_text(errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:]
                if "=" in line:
                    k, _, v = line.partition("=")
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k:
                        result[k] = v
        except Exception:
            continue
        return result
    return {}


# Module-level lazy cache for gateway env file (loaded once per process)
_GATEWAY_ENV_CACHE: Optional[dict] = None


def _get_gateway_env_file() -> dict:
    """Return cached gateway env file contents (loaded once per process)."""
    global _GATEWAY_ENV_CACHE
    if _GATEWAY_ENV_CACHE is None:
        _GATEWAY_ENV_CACHE = _load_gateway_env_file()
    return _GATEWAY_ENV_CACHE


# The Command Center's own service env names the Google key GOOGLE_AI_STUDIO_API_KEY.
_API_KEY_ALIASES = {
    "GOOGLE_API_KEY": ("GOOGLE_AI_STUDIO_API_KEY", "GEMINI_API_KEY"),
    "GEMINI_API_KEY": ("GOOGLE_AI_STUDIO_API_KEY", "GOOGLE_API_KEY"),
}


def _get_api_key(env_key: str, openclaw_json: Optional[dict] = None,
                 extra_env: Optional[dict] = None) -> Optional[str]:
    """Resolve an API key from multiple sources.  Returns None if absent/empty.

    Search order (first non-empty value wins):
      1. os.environ — VPS Docker / CI / shell-injected envs.
      2. openclaw_json["env"]["vars"] — keys wired via `openclaw config set env.vars.X`
         (present in the parsed openclaw.json; not always in OS env on gateway boxes).
      3. Mac gateway env file (~/.openclaw/service-env/ai.openclaw.gateway.env) —
         the launchd static snapshot; never inherited by subprocess envs on Mac
         (per openclaw-mac-gateway-env-and-slack pattern).
      4. extra_env — the box's own Command Center .env.local when the caller read it.

    The Google key is also accepted under its other names on this box:
    GOOGLE_AI_STUDIO_API_KEY and GEMINI_API_KEY.

    NO CO-MINGLING: sources 2, 3 and 4 are box-local only; they are never read
    from another box's files.
    """
    names = (env_key,) + tuple(a for a in _API_KEY_ALIASES.get(env_key, ()) if a != env_key)
    for name in names:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    env_vars = _openclaw_env_vars(openclaw_json)
    for name in names:
        raw = env_vars.get(name, "")
        val = str(raw).strip() if raw is not None else ""
        if val:
            return val
    # Mac launchd gateway env file (third source)
    gw_env = _get_gateway_env_file()
    for name in names:
        val = gw_env.get(name, "").strip()
        if val:
            return val
    if isinstance(extra_env, dict):
        for name in names:
            raw = extra_env.get(name, "")
            val = str(raw).strip() if raw is not None else ""
            if val:
                return val
    return None


def _cc_env_local_vars(app_dir: Optional[Path]) -> dict:
    """KEY=VALUE pairs from the Command Center's own <app_dir>/.env.local (box-local)."""
    out: dict = {}
    if not app_dir:
        return out
    try:
        lines = (Path(app_dir) / ".env.local").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" in line:
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k:
                out[k] = v
    return out


def _provider_is_ollama_cloud(provider: str, openclaw_json: dict) -> bool:
    """Return True if this provider string resolves to Ollama Cloud."""
    if not provider:
        return False
    p = provider.lower().strip()
    if p in NEVER_EMBEDDING_PROVIDERS:
        return True
    if p == "ollama" and _is_ollama_cloud(openclaw_json):
        return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Smoke embed helpers — one cheap call per provider
# ─────────────────────────────────────────────────────────────────────────────

def _smoke_embed_google(api_key: str) -> tuple[bool, str]:
    """Smoke embed via Google Generative AI (gemini-embedding-2 @3072)."""
    try:
        import urllib.request
        import urllib.error
        payload = json.dumps({
            "model": f"models/{GEMINI_EMBED_MODEL}",
            "content": {"parts": [{"text": "embedding health smoke test"}]},
            "taskType": "RETRIEVAL_QUERY",
            "outputDimensionality": GEMINI_EMBED_DIMS,
        }).encode()
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_EMBED_MODEL}:embedContent?key={api_key}"
        )
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Content-Type": "application/json"},
        )
        with _open_keyed(req, timeout=20) as resp:
            body = json.loads(resp.read())
            vals = body.get("embedding", {}).get("values", [])
            if len(vals) == GEMINI_EMBED_DIMS:
                return True, f"gemini-embedding-2 smoke OK: {len(vals)}-dim vector"
            return False, f"gemini-embedding-2 smoke: unexpected dim count {len(vals)}"
    except Exception as exc:
        return False, f"gemini-embedding-2 smoke FAILED: {exc.__class__.__name__}: {exc}"


def _smoke_embed_openai(api_key: str) -> tuple[bool, str]:
    """Smoke embed via OpenAI text-embedding-3-small."""
    try:
        import urllib.request
        payload = json.dumps({
            "model": OPENAI_EMBED_MODEL,
            "input": "embedding health smoke test",
        }).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/embeddings",
            data=payload, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        with _open_keyed(req, timeout=20) as resp:
            body = json.loads(resp.read())
            vals = body.get("data", [{}])[0].get("embedding", [])
            if len(vals) == OPENAI_EMBED_DIMS:
                return True, f"text-embedding-3-small smoke OK: {len(vals)}-dim vector"
            return False, f"text-embedding-3-small smoke: unexpected dim count {len(vals)}"
    except Exception as exc:
        return False, f"text-embedding-3-small smoke FAILED: {exc.__class__.__name__}: {exc}"


def _smoke_embed_openrouter(api_key: str) -> tuple[bool, str]:
    """Smoke embed via OpenRouter (text-embedding-3-small @1536)."""
    try:
        import urllib.request
        payload = json.dumps({
            "model": "openai/text-embedding-3-small",
            "input": "embedding health smoke test",
        }).encode()
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/embeddings",
            data=payload, method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        with _open_keyed(req, timeout=20) as resp:
            body = json.loads(resp.read())
            vals = body.get("data", [{}])[0].get("embedding", [])
            if len(vals) == OPENAI_EMBED_DIMS:
                return True, f"openrouter/text-embedding-3-small smoke OK: {len(vals)}-dim vector"
            return False, f"openrouter/text-embedding-3-small smoke: unexpected dim count {len(vals)}"
    except Exception as exc:
        return False, f"openrouter/text-embedding-3-small smoke FAILED: {exc.__class__.__name__}: {exc}"


def _attempt_smoke_embed(provider: str, openclaw_json: dict,
                         extra_env: Optional[dict] = None) -> tuple[bool, str]:
    """Dispatch a smoke embed call to the given provider."""
    p = (provider or "").lower().strip()

    # Hard rule: never attempt smoke on Ollama Cloud
    if _provider_is_ollama_cloud(p, openclaw_json):
        return False, "Ollama Cloud CANNOT embed — hard rule B.6 (no exceptions)"

    if p in ("google", "gemini"):
        key = _get_api_key("GOOGLE_API_KEY", openclaw_json, extra_env=extra_env)
        if not key:
            return False, "GOOGLE_API_KEY / GEMINI_API_KEY / GOOGLE_AI_STUDIO_API_KEY not set"
        return _smoke_embed_google(key)

    if p == "openai":
        key = _get_api_key("OPENAI_API_KEY", openclaw_json, extra_env=extra_env)
        if not key:
            return False, "OPENAI_API_KEY not set"
        return _smoke_embed_openai(key)

    if p == "openrouter":
        key = _get_api_key("OPENROUTER_API_KEY", openclaw_json, extra_env=extra_env)
        if not key:
            return False, "OPENROUTER_API_KEY not set"
        return _smoke_embed_openrouter(key)

    return False, f"Provider '{provider}' not supported for smoke embed in this check"


def _smoke_embed_ollama_local(url: str, model: str, dims: int) -> tuple[bool, str]:
    """Smoke embed via a local Ollama server (local opt-in mode only)."""
    try:
        import urllib.request
        req = urllib.request.Request(
            f"{url}/api/embed",
            data=json.dumps({"model": model, "input": "embedding health smoke test"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            vals = json.loads(resp.read())["embeddings"][0]
        if len(vals) == int(dims):
            return True, f"local ollama/{model} smoke OK: {len(vals)}-dim vector"
        return False, f"local ollama/{model} smoke: {len(vals)}-dim vector, expected {dims}"
    except Exception as exc:
        return False, f"local ollama/{model} smoke FAILED: {exc.__class__.__name__}: {exc}"


def _apply_local_smoke(res: dict, lbl: str, model: str, dims: int) -> None:
    """Legs a+c for a store in local Ollama mode: only a LOOPBACK Ollama counts."""
    from urllib.parse import urlparse
    url = os.environ.get("OLLAMA_EMBED_URL", "http://127.0.0.1:11434").rstrip("/")
    if (urlparse(url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        res["leg_c_generative_not_embedding"] = False
        msg = (f"{lbl} leg-a FAIL: local-mode Ollama URL {url} is not loopback — "
               f"Ollama Cloud CANNOT embed (hard rule B.6)")
        res["errors"].append(msg)
        _err(msg)
        return
    res["leg_a_provider_capable"] = True
    ok, detail = _smoke_embed_ollama_local(url, model, dims)
    res["leg_a_smoke"] = ok
    if ok:
        _ok(f"{lbl} leg-a smoke: {detail}")
    else:
        msg = f"{lbl} leg-a FAIL smoke: {detail}"
        res["errors"].append(msg)
        _err(msg)


# Skill 76 local embedder: memory.search on a LOOPBACK Ollama. Checked by
# metadata only (no model load); the real embed runs only with EMBED_HEALTH_SMOKE=1.
LOCAL_EMBED_MODEL = "embeddinggemma-2:740m"
LOCAL_EMBED_NUM_CTX = 8192
LOCAL_EMBED_DIMS = 768


def _memory_search_loopback_ollama_url(openclaw_json: dict) -> Optional[str]:
    """remote.baseUrl when memory search is provider ollama on 127.0.0.1/localhost/::1."""
    from urllib.parse import urlparse
    cfg = _memory_search_cfg(openclaw_json)
    if str(cfg.get("provider") or "").lower().strip() != "ollama":
        return None
    remote = cfg.get("remote") if isinstance(cfg.get("remote"), dict) else {}
    url = str(remote.get("baseUrl") or "").strip().rstrip("/")
    return url if (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1") else None


def _local_ollama_metadata_check(url: str, model: str) -> tuple[bool, str]:
    """/api/tags lists the model; /api/show reports the embedding capability and
    num_ctx 8192. Metadata endpoints only: nothing is loaded."""
    import re
    import urllib.request
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=10) as resp:
            names = {m.get("name") for m in json.loads(resp.read()).get("models", [])}
        if model not in names:
            return False, f"local ollama: {model} is not pulled ({url}/api/tags)"
        req = urllib.request.Request(
            f"{url}/api/show",
            data=json.dumps({"model": model}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            show = json.loads(resp.read())
    except Exception as exc:
        return False, f"local ollama metadata FAILED: {exc.__class__.__name__}: {exc}"
    if "embedding" not in (show.get("capabilities") or []):
        return False, f"local ollama: {model} has no 'embedding' capability"
    ctx = re.findall(r"^num_ctx\s+(\d+)\s*$", show.get("parameters") or "", re.M)
    if ctx != [str(LOCAL_EMBED_NUM_CTX)]:
        return False, f"local ollama: {model} num_ctx pin is {ctx or 'missing'}, expected {LOCAL_EMBED_NUM_CTX}"
    return True, f"local ollama/{model} metadata OK: pulled, embedding-capable, num_ctx {LOCAL_EMBED_NUM_CTX} (no load)"


# ─────────────────────────────────────────────────────────────────────────────
# Index stamp readers
# ─────────────────────────────────────────────────────────────────────────────

def _memory_stamp_from_agent_store(sqlite_file: Path) -> Optional[dict]:
    """Current OpenClaw keeps each agent's memory index in its own agent store
    (agents/<id>/openclaw-agent.sqlite or agents/<id>/agent/openclaw-agent.sqlite)
    under memory_index_meta key memory_index_meta_v1 (JSON: provider/model/vectorDims).
    Returns {provider, model, dim, source} or None when that file has no stamp."""
    try:
        con = sqlite3.connect(f"file:{sqlite_file}?mode=ro", uri=True, timeout=5)
        try:
            try:
                row = con.execute(
                    "SELECT value FROM memory_index_meta WHERE key='memory_index_meta_v1'"
                ).fetchone()
            except sqlite3.OperationalError:
                return None
        finally:
            con.close()
    except sqlite3.Error:
        return None
    if not row or not row[0]:
        return None
    try:
        meta = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    provider = str(meta.get("provider") or "")
    model = str(meta.get("model") or "")
    if not provider and not model:
        return None
    return {
        "provider": provider,
        "model": model,
        "dim": str(meta.get("vectorDims") or meta.get("dim") or ""),
        "source": str(sqlite_file),
    }


def _agent_memory_stores(openclaw_root: Path) -> list[tuple[str, Path]]:
    """(agent id, store path) for every per-agent memory store on the box."""
    out: list[tuple[str, Path]] = []
    base = openclaw_root / "agents"
    if not base.is_dir():
        return out
    for entry in sorted(base.iterdir()):
        if not entry.is_dir():
            continue
        for cand in (entry / "agent" / "openclaw-agent.sqlite",
                     entry / "openclaw-agent.sqlite"):
            if cand.is_file():
                out.append((entry.name, cand))
                break
    return out


def _configured_agent_ids(openclaw_json: Optional[dict]) -> set[str]:
    """Agent ids listed in openclaw.json (agents.entries keys or legacy agents.list ids)."""
    out: set[str] = set()
    if not isinstance(openclaw_json, dict):
        return out
    agents = openclaw_json.get("agents")
    if not isinstance(agents, dict):
        return out
    entries = agents.get("entries")
    if isinstance(entries, dict):
        out.update(str(k) for k in entries.keys() if k)
    lst = agents.get("list")
    if isinstance(lst, list):
        for item in lst:
            if isinstance(item, dict) and item.get("id"):
                out.add(str(item["id"]))
    return out


def _read_memory_stamp(openclaw_root: Path, openclaw_json: Optional[dict] = None) -> Optional[dict]:
    """
    Read the embedded-provider meta stamp from the OpenClaw memory index.

    Order (DEC 8 WS14 item 3 — row 26): the CURRENT OpenClaw keeps one index per
    agent under <root>/agents/<id>/[agent/]openclaw-agent.sqlite. When the config
    lists agents, only their stores are the box's stamp: a legacy agents/main
    store that is not a configured agent is never preferred over them. With no
    configured agents the owner's agent ("main") is read first, as before. The
    legacy <root>/memory/*.sqlite store (meta / embedding_meta / settings
    tables) is still read afterwards so old installs keep working.
    Returns {provider, model, dim[, source]} or None if no stamp exists.
    """
    stores = dict(_agent_memory_stores(openclaw_root))
    configured = _configured_agent_ids(openclaw_json)
    if configured:
        order = [a for a in sorted(stores) if a in configured]
    else:
        order = [a for a in stores if a == "main"] + sorted(stores)
    for agent_id in order:
        stamp = _memory_stamp_from_agent_store(stores[agent_id])
        if stamp is not None:
            return stamp

    memory_dir = openclaw_root / "memory"
    if not memory_dir.is_dir():
        return None

    for sqlite_file in sorted(memory_dir.glob("*.sqlite")):
        try:
            con = sqlite3.connect(str(sqlite_file), timeout=5)
            cur = con.cursor()

            # Attempt 1: canonical meta table key/value
            try:
                cur.execute(
                    "SELECT key, value FROM meta "
                    "WHERE key IN ('provider','model','dim')"
                )
                rows = cur.fetchall()
                if rows:
                    stamp = {k: v for k, v in rows}
                    if "provider" in stamp or "model" in stamp:
                        con.close()
                        return stamp
            except sqlite3.OperationalError:
                pass

            # Attempt 2: embedding_meta (provider/model/dim columns)
            try:
                cur.execute(
                    "SELECT provider, model, dim FROM embedding_meta LIMIT 1"
                )
                row = cur.fetchone()
                if row:
                    con.close()
                    return {"provider": row[0], "model": row[1], "dim": str(row[2])}
            except sqlite3.OperationalError:
                pass

            # Attempt 3: settings table with embedding_* keys
            try:
                cur.execute(
                    "SELECT key, value FROM settings "
                    "WHERE key IN ('embedding_provider','embedding_model','embedding_dim')"
                )
                rows = cur.fetchall()
                if rows:
                    mapping = {k.replace("embedding_", ""): v for k, v in rows}
                    con.close()
                    return mapping
            except sqlite3.OperationalError:
                pass

            con.close()
        except Exception:
            continue

    return None


# DEC 8 WS14-a (audit row 8): the persona leg used to read only the index STAMP,
# so an index holding 88 of 105 personas still reported `overall: pass`. These
# helpers count which personas are actually IN the index against the keys of
# persona-categories.json; any gap makes leg-b fail and names the missing ids.
PERSONA_CATEGORIES_RELATIVE_CANDIDATES = (
    ("workspace", "data", "coaching-personas", "persona-categories.json"),
    ("workspace", "coaching-personas", "persona-categories.json"),
)

def _read_persona_categories_keys(openclaw_root: Path) -> list[str]:
    """Return the persona slugs (keys of .personas) persona-categories.json declares
    for THIS box, or [] when no copy is readable. Resolution mirrors
    shared-utils/resolve_persona_categories_path.py; PERSONA_CATEGORIES overrides.
    Deliberately box-local only: the repository's shipped seed is not this box's
    declaration, so it is never used as the denominator."""
    candidates: list[Path] = []
    env_override = os.environ.get("PERSONA_CATEGORIES", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    for parts in PERSONA_CATEGORIES_RELATIVE_CANDIDATES:
        candidates.append(openclaw_root.joinpath(*parts))
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text())
            personas = data.get("personas") if isinstance(data, dict) else None
            if isinstance(personas, dict) and personas:
                return sorted(personas.keys())
        except Exception:
            continue
    return []

def _persona_index_db_candidates(openclaw_root: Path) -> list[Path]:
    """The persona index files embedding_engine.search() reads, in order."""
    return [
        openclaw_root / "workspace" / "data" / "coaching-personas" / "gemini-index.sqlite",
        Path("/data/.openclaw/workspace/data/coaching-personas/gemini-index.sqlite"),
    ]

def _persona_ids_in_index(db: Path) -> Optional[set[str]]:
    """Distinct persona slugs present in one index DB, or None when it cannot be read.

    Two id shapes share the table: section rows carry persona_id (= folder slug,
    gemini-section-indexer.py) and legacy chunk rows carry only file_path
    (.../coaching-personas/personas/<slug>/persona-blueprint.md). A persona is
    covered when it is found by either, never by count of rows. Opened mode=ro:
    a health check never writes (WAL sidecars included) on a client box."""
    from urllib.parse import quote
    try:
        con = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return None
    try:
        cur = con.cursor()
        cols = {r[1] for r in cur.execute("PRAGMA table_info(embeddings)")}
        found: set[str] = set()
        if "persona_id" in cols:
            for (pid,) in cur.execute(
                "SELECT DISTINCT persona_id FROM embeddings "
                "WHERE persona_id IS NOT NULL AND persona_id != ''"
            ):
                found.add(str(pid))
        for (fp,) in cur.execute(
            "SELECT DISTINCT file_path FROM embeddings "
            "WHERE file_path LIKE '%coaching-personas/personas/%' AND file_path IS NOT NULL"
        ):
            try:
                name = Path(str(fp)).parent.name
            except Exception:
                continue
            if name and name != "personas":
                found.add(name)
        return found
    except sqlite3.Error:
        return None
    finally:
        con.close()

def _persona_coverage(openclaw_root: Path) -> Optional[dict]:
    """persona_coverage for THIS box: {have, want, missing, source}.

    Returns None when the question cannot be answered honestly (no readable
    persona-categories.json, or no readable index) — callers must then leave the
    verdict exactly as the legacy legs left it, never turn a silence into a pass."""
    want_ids = _read_persona_categories_keys(openclaw_root)
    if not want_ids:
        return None
    for db in _persona_index_db_candidates(openclaw_root):
        if not db.is_file():
            continue
        have_ids = _persona_ids_in_index(db)
        if have_ids is None:
            continue
        missing = sorted(set(want_ids) - have_ids)
        return {
            "have": len(set(want_ids) & have_ids),
            "want": len(want_ids),
            "missing": missing,
            "indexed_distinct": len(have_ids),
            "source": str(db),
        }
    return None


def _read_gemini_index_stamp(openclaw_root: Path) -> Optional[dict]:
    """
    Read the persona embedding index's provider/model/dim stamp.

    EMBED-8: the AUTHORITATIVE source is the embeddings table of the actual
    runtime DB (workspace/data/coaching-personas/gemini-index.sqlite — the
    file embedding_engine.search() reads and provision-persona-index.sh
    installs). The old stamp-file search probed gemini-index/ directories
    that never exist on modern installs, so leg-b was a silent no-op for the
    persona index. The stamp-file search is kept as a legacy fallback.
    Returns {provider, model, dim} or None. Adds "fake_or_wrong_dim_rows"
    when any row's vector blob disagrees with its stamped dim (fake-vector
    detection).
    """
    db_candidates = [
        openclaw_root / "workspace" / "data" / "coaching-personas" / "gemini-index.sqlite",
        Path("/data/.openclaw/workspace/data/coaching-personas/gemini-index.sqlite"),
    ]
    for db in db_candidates:
        if not db.is_file():
            continue
        try:
            con = sqlite3.connect(str(db), timeout=10)
            cur = con.cursor()
            cols = {r[1] for r in cur.execute("PRAGMA table_info(embeddings)")}
            if not {"provider", "model", "dim"} <= cols:
                con.close()
                continue
            rows = cur.execute(
                "SELECT DISTINCT provider, model, dim FROM embeddings "
                "WHERE provider IS NOT NULL AND provider != '' "
                "AND provider != 'unknown'"
            ).fetchall()
            bad = cur.execute(
                "SELECT COUNT(*) FROM embeddings "
                "WHERE dim IS NOT NULL AND length(vector) != dim * 4"
            ).fetchone()[0]
            con.close()
            if len(rows) == 1:
                prov, mdl, dim = rows[0]
                stamp = {"provider": prov, "model": mdl, "dim": dim,
                         "source": str(db)}
                if bad:
                    stamp["fake_or_wrong_dim_rows"] = int(bad)
                return stamp
            if rows:
                return {"provider": "mixed", "model": "mixed", "dim": 0,
                        "source": str(db),
                        "distinct": [list(r) for r in rows]}
        except Exception:
            continue

    # Legacy fallback: stamp files in gemini-index/ dirs (old installs only).
    search_dirs = [
        openclaw_root / "gemini-index",
        openclaw_root / "workspace" / "gemini-index",
        openclaw_root.parent / "clawd" / "gemini-index",
        openclaw_root.parent.parent / "clawd" / "gemini-index",
    ]
    stamp_filenames = [
        "meta.json",
        "stamp.json",
        "index-meta.json",
        "embedding-meta.json",
    ]

    for d in search_dirs:
        for fname in stamp_filenames:
            p = d / fname
            if p.is_file():
                try:
                    data = json.loads(p.read_text())
                    if isinstance(data, dict) and ("provider" in data or "model" in data):
                        return data
                except Exception:
                    continue

    return None


_CC_STATE_REL = ("skills", ".command-center-state")


def _read_cc_state(openclaw_root: Optional[Path]) -> dict:
    """The `key=value` lines of <root>/skills/.command-center-state ({} when absent).
    This file is the ONE authoritative statement of which checkout the box's
    Command Center is (its `dir=` line) and which commit that checkout is at."""
    if openclaw_root is None:
        return {}
    path = Path(openclaw_root).joinpath(*_CC_STATE_REL)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out


def _checkout_max_migration(cc_dir: Optional[Path]) -> Optional[int]:
    """Highest migration id the Command Center CHECKOUT would apply, or None when
    the checkout cannot be read. Reads src/lib/db/migrations.ts for `id: '<n>'`."""
    if not cc_dir:
        return None
    src = Path(cc_dir) / "src" / "lib" / "db" / "migrations.ts"
    try:
        text = src.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    ids = [int(m) for m in re.findall(r"^\s*id:\s*['\"](\d+)['\"]", text, re.M)]
    return max(ids) if ids else None


def _db_max_migration(db_path: Path) -> Optional[str]:
    """Highest applied migration id in the Command Center database, as text
    (the table stores ids as text). Reads _migrations, then schema_migrations."""
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return None
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for table in ("_migrations", "schema_migrations"):
            if table not in tables:
                continue
            try:
                rows = con.execute(f"SELECT id FROM {table}").fetchall()
            except sqlite3.Error:
                continue
            ids = [str(r[0]) for r in rows if r[0] is not None]
            numeric = [i for i in ids if i.isdigit()]
            return max(numeric, key=int) if numeric else (max(ids) if ids else None)
        return None
    except sqlite3.Error:
        return None
    finally:
        con.close()


def _env_local_db_path(app_dir: Path) -> Optional[Path]:
    """DATABASE_PATH from <app_dir>/.env.local — the var the Command Center app
    itself resolves against (src/lib/db/index.ts). None when not set there."""
    try:
        lines = (app_dir / ".env.local").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    value = ""
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if line.startswith("DATABASE_PATH="):
            value = line.split("=", 1)[1].strip().strip("'\"")
    if not value:
        return None
    p = Path(os.path.expanduser(value))
    return p if p.is_absolute() else (app_dir / p)


def _run_quiet(args: list[str], timeout: int = 15) -> Optional[str]:
    try:
        import subprocess
        proc = subprocess.run(args, capture_output=True, timeout=timeout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def _running_cc_open_db(cc_dir: Optional[Path], port: int = 4000) -> Optional[str]:
    """The database file the running Command Center (the server whose working
    directory IS this checkout, listening on `port`) has open, or None.

    None means "could not be determined" (no lsof, no server for this port, no
    server whose cwd is this checkout, or no mission-control.db open by it) —
    never "it is open somewhere else". The caller only uses a non-None answer,
    so an undetermined box keeps whatever the migration comparison said."""
    if not cc_dir:
        return None
    listening = _run_quiet(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"])
    if not listening:
        return None
    want = os.path.realpath(cc_dir)
    for pid in [p.strip() for p in listening.split() if p.strip().isdigit()]:
        cwd_out = _run_quiet(["lsof", "-a", "-p", pid, "-d", "cwd", "-Fn"])
        if not cwd_out:
            continue
        cwd = next((ln[1:] for ln in cwd_out.splitlines() if ln.startswith("n")), "")
        if not cwd or os.path.realpath(cwd) != want:
            continue
        files_out = _run_quiet(["lsof", "-p", pid, "-Fn"])
        if not files_out:
            continue
        for ln in files_out.splitlines():
            if ln.startswith("n") and ln.endswith("mission-control.db"):
                return ln[1:]
        return ""  # this checkout's server is up but holds no mission-control.db
    return None


def resolve_cc_paths(
    openclaw_root: Optional[Path],
    cc_dir_hint: Optional[Path] = None,
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
) -> dict:
    """ONE resolver for the Command Center folder and the database it opens.

    Order (frozen in the Dec 8 spec §3.0, WS16's contract; WS14 carries the same
    rule until shared-utils/cc_paths.py lands):
      1. `dir=` of <root>/skills/.command-center-state (the box's own statement)
      2. the caller's hint (fleet_refresh_runner's find_cc_dir / --cc-dir)
      3. the legacy fixed candidates
    Database: an explicit override, then the app's own DATABASE_PATH (process env,
    then openclaw.json env.vars, then <cc_dir>/.env.local), then the install
    layouts the app falls back to (<cc_dir>/mission-control.db, parent data/).

    Returns {cc_dir, cc_db_path, cc_db_state, db_max_migration,
    checkout_max_migration, stale_candidates, legacy_candidates}.

    cc_db_state is one of:
      "live"      the database is at least as new as the checkout
      "stale"     highest migration id is BELOW the checkout's — never a pass
      "unread"    a database exists but its migration level cannot be read
      "absent"    no database file at all (nothing provisioned yet)
    """
    state = _read_cc_state(openclaw_root)
    legacy = [
        Path("/data/projects/command-center"),
        Path.home() / "projects" / "command-center",
        Path.home() / "projects" / "mission-control",
        Path.home() / "blackceo-command-center",
    ]
    cc_dir: Optional[Path] = None
    # Z22 D5: a state file naming a gone checkout (or state=absent) is authoritative;
    # never silently fall back to a legacy copy.
    _state_names_gone = (state.get("state") == "absent" and not str(state.get("dir") or ""))
    _stated_dir = str(state.get("dir") or "").strip()
    if _stated_dir and not Path(_stated_dir).is_dir():
        _state_names_gone = True
    if not _state_names_gone:
        for cand in ([Path(state["dir"])] if state.get("dir") else []) + \
                    ([Path(cc_dir_hint)] if cc_dir_hint and not state else []) + legacy:
            if cand.is_dir():
                cc_dir = cand
                break
    elif cc_dir_hint and not state:
        # legacy path taken only when no state file names anything (see above guard)
        if Path(cc_dir_hint).is_dir():
            cc_dir = Path(cc_dir_hint)

    db_candidates: list[Path] = []
    explicit = str(db_path_override or "").strip()
    if explicit:
        db_candidates.append(Path(os.path.expanduser(explicit)))
    for var in ("DASHBOARD_DB_PATH", "DATABASE_PATH"):
        val = os.environ.get(var, "").strip()
        if val:
            db_candidates.append(Path(os.path.expanduser(val)))
    env_var = str(_openclaw_env_vars(openclaw_json).get("DATABASE_PATH", "") or "").strip()
    if env_var:
        db_candidates.append(Path(os.path.expanduser(env_var)))
    if cc_dir:
        local = _env_local_db_path(cc_dir)
        if local:
            db_candidates.append(local)
        db_candidates += [
            cc_dir / "mission-control.db",
            cc_dir / "data" / "mission-control.db",
            cc_dir.parent / "data" / "mission-control.db",
        ]

    db_path: Optional[Path] = None
    for cand in db_candidates:
        if cand.is_file():
            db_path = cand
            break

    checkout_max = _checkout_max_migration(cc_dir)
    running_open = _running_cc_open_db(cc_dir) if db_path is not None else None
    if db_path is None:
        db_state = "absent"
        db_max = None
    else:
        db_max = _db_max_migration(db_path)
        if db_max is None or not str(db_max).isdigit():
            db_state = "unread"
        elif checkout_max is not None and int(db_max) < int(checkout_max):
            db_state = "stale"
        elif running_open == "" or (
                running_open and os.path.realpath(running_open) != os.path.realpath(db_path)):
            # The running Command Center for this checkout holds a DIFFERENT
            # database (or none). What we would read is not what it serves.
            db_state = "stale"
        else:
            db_state = "live"

    stale_candidates = []
    for cand in legacy:
        for db in (cand / "mission-control.db", cand / "data" / "mission-control.db"):
            if not db.is_file():
                continue
            if db_path is not None and os.path.realpath(db) == os.path.realpath(db_path):
                continue
            stale_candidates.append(str(db))

    return {
        "cc_dir": str(cc_dir) if cc_dir else "",
        "cc_db_path": str(db_path) if db_path else "",
        "cc_db_state": db_state,
        "db_max_migration": db_max,
        "checkout_max_migration": checkout_max,
        "stale_candidates": stale_candidates,
        "legacy_candidates": [str(p) for p in legacy],
    }


def _cc_sop_db_candidates(
    cc_dir: Optional[Path],
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
    openclaw_root: Optional[Path] = None,
) -> list[Path]:
    """Shared candidate-path resolver for the CC mission-control.db, used by
    BOTH _read_cc_sop_stamp (legacy stamp-table lookup) and
    _read_cc_sop_row_counts (P4-03 — real row-count reconciliation) so the two
    surfaces can never disagree about WHICH FILE they are inspecting.

    DEC 8 WS14 item 1 (row 24): the Command Center folder and database are now
    resolved by resolve_cc_paths() — `.command-center-state`'s `dir=` first, then
    the database the app itself opens — instead of a fixed list of folder names
    that missed the live pair on the operator Mac. The fixed candidates stay at
    the END of the list for boxes laid out the old way.

    Bug-fix (v11.18.1): DATABASE_PATH may be wired into the box's own
    openclaw.json env.vars rather than this process's OS env, so we consult
    env.vars as a fallback (OS env still wins). NO CO-MINGLING: env.vars are
    read only from the openclaw_json already passed in for THIS box.
    """
    candidates: list[Path] = []
    env_db = os.environ.get("DATABASE_PATH", "").strip()
    if not env_db:
        env_db = str(_openclaw_env_vars(openclaw_json).get("DATABASE_PATH", "") or "").strip()
    if env_db:
        candidates.insert(0, Path(env_db))
    if db_path_override:
        candidates.append(Path(db_path_override))
    resolved = resolve_cc_paths(openclaw_root, cc_dir, db_path_override)
    if resolved["cc_db_path"]:
        candidates.append(Path(resolved["cc_db_path"]))
    if cc_dir and cc_dir.exists():
        candidates += [
            cc_dir / "mission-control.db",
            cc_dir / "data" / "mission-control.db",
            cc_dir / "db" / "mission-control.db",
            cc_dir / "prisma" / "dev.db",
        ]
    dedup: list[Path] = []
    seen = set()
    for c in candidates:
        key = os.path.realpath(c)
        if key in seen:
            continue
        seen.add(key)
        dedup.append(c)
    return dedup


def _read_cc_sop_row_counts(
    cc_dir: Optional[Path],
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
    active_model: Optional[str] = None,
    openclaw_root: Optional[Path] = None,
    active_dims: Optional[int] = None,
) -> Optional[dict]:
    """P4-03 reconciliation — read REAL row counts from the CC SOP database.

    Root cause this fixes: CC's own migrations (migration 057) never create an
    `embedding_meta` / `meta` / `settings` stamp table — _read_cc_sop_stamp()
    ALWAYS returns None on a real CC box, which made leg_b_stamp_match ALWAYS
    None regardless of how many (or how few) sop_embeddings rows existed. The
    heartbeat probe (32-command-center-setup/scripts/heartbeat-embedding-probe.py)
    correctly gates on the REAL row counts of `sops` and `sop_embeddings` —
    this function reads the SAME ground truth so the two health surfaces can
    never disagree about the same box state again.

    Returns None only when NO candidate DB file exists on disk (box not yet
    provisioned — informational, not a failure). Once a DB file exists, this
    ALWAYS returns real counts (defaulting missing tables to 0 rows) so the
    caller can distinguish "nothing to embed yet" (sops_total==0) from
    "SOP content loaded but embeddings never ran" (sops_total>0, count==0) —
    the exact dark-but-reported-pass gap this closes.
    """
    for db_file in _cc_sop_db_candidates(cc_dir, db_path_override, openclaw_json, openclaw_root):
        if not db_file.is_file():
            continue
        try:
            con = sqlite3.connect(str(db_file), timeout=5)
            cur = con.cursor()

            def _count(table: str, where: str = "", params: tuple = ()) -> int:
                exists = cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if not exists:
                    return 0
                sql = f"SELECT COUNT(*) FROM {table}"
                if where:
                    sql += f" WHERE {where}"
                return cur.execute(sql, params).fetchone()[0]

            sops_total = _count("sops")
            sop_embeddings_count = _count("sop_embeddings")
            live_sops_total = (
                _count("sops", "deleted_at IS NULL")
                if cur.execute("SELECT name FROM pragma_table_info('sops') WHERE name='deleted_at'").fetchone()
                else sops_total
            )
            live_sops_without_vector = 0
            # Dec 19: a sops table with no deleted_at column has only live rows;
            # it used to report 0 here, so the updater never backfilled it while
            # ready-check (which reads sop_embeddings directly) failed on it.
            _has_sops = cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sops'").fetchone()
            if _has_sops:
                _live = ("s.deleted_at IS NULL AND " if cur.execute(
                    "SELECT name FROM pragma_table_info('sops') WHERE name='deleted_at'").fetchone() else "")
                live_sops_without_vector = cur.execute(
                    "SELECT COUNT(*) FROM sops s WHERE " + _live + "NOT EXISTS "
                    "(SELECT 1 FROM sop_embeddings e WHERE e.sop_id = s.id)"
                ).fetchone()[0] if cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='sop_embeddings'").fetchone() \
                    else _count("sops", "deleted_at IS NULL" if _live else "")
            active_model_count = (
                _count("sop_embeddings", "embedding_model = ?", (active_model,))
                if active_model
                else sop_embeddings_count
            )
            # Z28 B1: a row on the active MODEL but a different WIDTH is still
            # incompatible — rankSOPsBySemantic filters on model AND dims, so
            # such a row is invisible to semantic routing. Count it separately
            # from absent (no row) and stale (wrong content/model).
            active_model_dim_mismatch = 0
            has_dims = cur.execute(
                "SELECT name FROM pragma_table_info('sop_embeddings') WHERE name='embedding_dims'"
            ).fetchone()
            if active_model and has_dims and active_dims:
                active_model_dim_mismatch = _count(
                    "sop_embeddings",
                    "embedding_model = ? AND embedding_dims IS NOT NULL AND embedding_dims != ?",
                    (active_model, int(active_dims)),
                )
            con.close()
            return {
                "db_file": str(db_file),
                "sops_total": sops_total,
                "sop_embeddings_count": sop_embeddings_count,
                "active_model_count": active_model_count,
                "active_model_dim_mismatch": active_model_dim_mismatch,
                "live_sops_total": live_sops_total,
                "live_sops_without_vector": live_sops_without_vector,
            }
        except sqlite3.Error:
            continue
    return None


def _read_cc_local_marker(cc_dir: Optional[Path], openclaw_json: Optional[dict] = None,
                          openclaw_root: Optional[Path] = None) -> Optional[tuple]:
    """(provider, model, dims) from the CC's sop_embeddings_local_provider marker, else None."""
    for db_file in _cc_sop_db_candidates(cc_dir, None, openclaw_json, openclaw_root):
        if not db_file.is_file():
            continue
        try:
            con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5)
            try:
                return con.execute(
                    "SELECT provider, model, dims FROM sop_embeddings_local_provider WHERE id=1"
                ).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            return None
    return None


def _read_cc_sop_stamp(
    cc_dir: Path,
    db_path_override: Optional[str] = None,
    openclaw_json: Optional[dict] = None,
    openclaw_root: Optional[Path] = None,
) -> Optional[dict]:
    """
    Read the embedding stamp from the Command Center SOP database (mission-control.db).
    Returns {provider, model, dim} or None.

    NOTE (P4-03): CC's own migrations never create an embedding_meta / meta /
    settings stamp table, so this ALWAYS returns None on a real box — it is
    kept for forward-compat with any future stamp-table writer, but
    check_cc_sop_index's PRIMARY leg-b signal is now _read_cc_sop_row_counts()
    (real row counts), not this function. See that docstring for the root
    cause this reconciliation fixes.
    """
    candidates = _cc_sop_db_candidates(cc_dir, db_path_override, openclaw_json, openclaw_root)

    for db_file in candidates:
        if not db_file.is_file():
            continue
        try:
            con = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5)
            cur = con.cursor()

            # Attempt 1: embedding_meta table
            try:
                cur.execute(
                    "SELECT provider, model, dim FROM embedding_meta LIMIT 1"
                )
                row = cur.fetchone()
                if row:
                    con.close()
                    return {"provider": row[0], "model": row[1], "dim": str(row[2])}
            except sqlite3.OperationalError:
                pass

            # Attempt 2: meta key/value
            try:
                cur.execute(
                    "SELECT key, value FROM meta "
                    "WHERE key IN ('embedding_provider','embedding_model','embedding_dim')"
                )
                rows = cur.fetchall()
                if rows:
                    mapping = {k.replace("embedding_", ""): v for k, v in rows}
                    con.close()
                    return mapping
            except sqlite3.OperationalError:
                pass

            # Attempt 3: settings / system_settings / config
            for tbl in ("system_settings", "settings", "config"):
                try:
                    cur.execute(
                        f"SELECT key, value FROM {tbl} "
                        f"WHERE key LIKE 'embedding_%' LIMIT 10"
                    )
                    rows = cur.fetchall()
                    if rows:
                        mapping = {k.replace("embedding_", ""): v for k, v in rows}
                        con.close()
                        return mapping
                except sqlite3.OperationalError:
                    continue

            con.close()
        except Exception:
            continue

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Per-index health check functions
# ─────────────────────────────────────────────────────────────────────────────

def _make_index_result(name: str) -> dict:
    return {
        "name":                           name,
        "leg_a_provider_capable":         False,
        "leg_a_smoke":                    None,
        "leg_b_stamp_match":              None,
        "leg_b_detail":                   "no stamp on disk (index not yet built)",
        "leg_c_generative_not_embedding": True,
        "pass":                           False,
        "needs_reindex":                  False,
        "errors":                         [],
        "warnings":                       [],
    }


def check_memory_search_index(
    openclaw_root: Path,
    openclaw_json: dict,
    generative_provider: Optional[str],
    interview_complete: Optional[bool] = None,
) -> dict:
    """Check Index 1: OpenClaw memory search (memory.search / agents.defaults.memorySearch).

    interview_complete (DEC 8 WS14 item 3, row 26): a MISSING memory stamp used
    to count as a pass ("index not yet built — OK on fresh box") on a box with
    70 agents and a finished interview. It is a pass only while the interview is
    not complete; on a finished box it is needs_reindex. None means "the build
    state could not be read" and is treated as finished (strict)."""
    res = _make_index_result("memory_search (memory.search)")
    LBL = "Index 1 (memory_search)"
    finished = interview_complete is not False

    mem_provider = _resolve_memory_search_provider(openclaw_json)
    local_url = _memory_search_loopback_ollama_url(openclaw_json)

    # ── Leg (a) ────────────────────────────────────────────────────────────────
    if not mem_provider:
        msg = f"{LBL} leg-a FAIL: no memory.search.provider configured in openclaw.json"
        res["errors"].append(msg)
        _err(msg)
    elif local_url:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a provider: local Ollama at {local_url} (Skill 76 local embedder)")
    elif _memory_search_is_ollama_cloud(mem_provider, openclaw_json):
        msg = (
            f"{LBL} leg-a FAIL: memorySearch.provider='{mem_provider}' is Ollama Cloud — "
            f"NEVER embedding-capable (hard rule B.6). "
            f"Set a real embedding provider (google / openai / openrouter)."
        )
        res["errors"].append(msg)
        _err(msg)
    elif mem_provider.lower() not in EMBEDDING_CAPABLE_PROVIDERS:
        msg = (
            f"{LBL} leg-a WARN: memorySearch.provider='{mem_provider}' is not in the "
            f"known-capable set. Smoke embed may fail."
        )
        res["warnings"].append(msg)
        _warn(msg)
    else:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a provider: '{mem_provider}' is embedding-capable")

    if local_url:
        local_model = str(_memory_search_cfg(openclaw_json).get("model") or LOCAL_EMBED_MODEL)
        smoke_ok, smoke_detail = _local_ollama_metadata_check(local_url, local_model)
        if smoke_ok and os.environ.get("EMBED_HEALTH_SMOKE") == "1":
            smoke_ok, smoke_detail = _smoke_embed_ollama_local(local_url, local_model, LOCAL_EMBED_DIMS)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)
    elif res["leg_a_provider_capable"]:
        smoke_ok, smoke_detail = _attempt_smoke_embed(mem_provider, openclaw_json)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a smoke: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL smoke: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (b) ────────────────────────────────────────────────────────────────
    stamp = _read_memory_stamp(openclaw_root, openclaw_json)
    if stamp is None:
        res["leg_b_stamp_match"] = None
        if finished:
            res["needs_reindex"] = True
            res["leg_b_detail"] = (
                "no memory stamp found in any agent memory store "
                "(<root>/agents/*/[agent/]openclaw-agent.sqlite memory_index_meta_v1) "
                "or <root>/memory/*.sqlite — the interview is complete, so this index "
                "was expected to be built; it is not. A bounded re-index is needed."
            )
            msg = f"{LBL} leg-b FLAG RE-INDEX: {res['leg_b_detail']}"
            res["errors"].append(msg)
            _err(msg)
        else:
            res["leg_b_detail"] = "no memory stamp on disk (index not yet built — interview not complete)"
            _info(f"{LBL} leg-b: no stamp (not yet indexed; interview not complete)")
    else:
        stamped_provider = (stamp.get("provider") or "").lower().strip()
        current_provider = (mem_provider or "").lower().strip()
        match = bool(stamped_provider and current_provider and stamped_provider == current_provider)
        res["leg_b_stamp_match"] = match
        res["leg_b_detail"] = (
            f"stamped provider='{stamped_provider}' model='{stamp.get('model')}' "
            f"dim='{stamp.get('dim')}' | configured='{current_provider}'"
        )
        if match:
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")
        else:
            res["needs_reindex"] = True
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: stamped provider '{stamped_provider}' "
                f"!= configured '{current_provider}'. "
                f"Re-index memory with the current provider."
            )
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (c) ────────────────────────────────────────────────────────────────
    if generative_provider and _provider_is_ollama_cloud(generative_provider, openclaw_json):
        # Same provider NAME is not the same endpoint: an ollama memory search
        # with a local remote.baseUrl does not embed on Ollama Cloud.
        if mem_provider == generative_provider and _memory_search_is_ollama_cloud(mem_provider, openclaw_json):
            msg = (
                f"{LBL} leg-c FAIL: generative provider '{generative_provider}' is "
                f"Ollama Cloud and is configured as the embedding provider — HARD VIOLATION."
            )
            res["errors"].append(msg)
            res["leg_c_generative_not_embedding"] = False
            _err(msg)
        else:
            _ok(f"{LBL} leg-c: generative ({generative_provider}) != embedding ({mem_provider}) — correct")
    else:
        _ok(f"{LBL} leg-c: generative provider not used as embedding provider")

    # ── Overall ────────────────────────────────────────────────────────────────
    res["pass"] = (
        res["leg_a_provider_capable"]
        and res["leg_a_smoke"] is True
        and res["leg_b_stamp_match"] is not False
        and res["leg_c_generative_not_embedding"]
        and not res["needs_reindex"]
    )
    return res


def _apply_persona_coverage(res: dict, openclaw_root: Path, lbl: str) -> None:
    """Leg (b) coverage: every persona declared in persona-categories.json must be
    IN the index (WS14-a). A gap is `persona_coverage: <have>/<want>` with the
    missing ids named, sets needs_reindex, and makes the index's verdict not pass."""
    cov = _persona_coverage(openclaw_root)
    if cov is None:
        res["persona_coverage"] = None
        return
    res["persona_coverage"] = f"{cov['have']}/{cov['want']}"
    res["persona_coverage_detail"] = cov
    if cov["missing"]:
        res["needs_reindex"] = True
        res["persona_coverage_ok"] = False
        shown = ", ".join(cov["missing"][:25])
        if len(cov["missing"]) > 25:
            shown += f", and {len(cov['missing']) - 25} more"
        msg = (
            f"{lbl} leg-b persona_coverage: {cov['have']}/{cov['want']} — "
            f"{len(cov['missing'])} persona(s) declared in persona-categories.json have "
            f"no vector in {cov['source']}: {shown}"
        )
        res["errors"].append(msg)
        _err(msg)
    else:
        res["persona_coverage_ok"] = True
        _ok(f"{lbl} leg-b persona_coverage: {cov['have']}/{cov['want']} — every declared persona is indexed")


def check_persona_gemini_index(
    openclaw_root: Path,
    openclaw_json: dict,
    generative_provider: Optional[str],
) -> dict:
    """Check Index 2: Persona gemini-index (gemini-embedding-2 @3072)."""
    res = _make_index_result(f"persona_gemini ({GEMINI_EMBED_MODEL} @{GEMINI_EMBED_DIMS})")
    LBL = "Index 2 (persona_gemini)"

    # ── Local Ollama mode (explicit opt-in: every row stamped provider='ollama') ──
    stamp = _read_gemini_index_stamp(openclaw_root)
    if stamp and (stamp.get("provider") or "").lower() == "ollama":
        model, dim = stamp.get("model") or "", int(stamp.get("dim") or 0)
        res["name"] = f"persona_gemini (local ollama {model} @{dim})"
        _apply_local_smoke(res, LBL, model, dim)
        fake_rows = int(stamp.get("fake_or_wrong_dim_rows", 0) or 0)
        res["leg_b_stamp_match"] = fake_rows == 0 and bool(model) and dim > 0
        res["leg_b_detail"] = f"local mode: stamped=ollama/{model}/{dim} fake_or_wrong_dim_rows={fake_rows}"
        if res["leg_b_stamp_match"]:
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")
        else:
            res["needs_reindex"] = True
            msg = f"{LBL} leg-b FLAG RE-INDEX: {res['leg_b_detail']} — re-run embedding_engine.py --reembed-local"
            res["errors"].append(msg)
            _err(msg)
        # Gemini fallback for persona selection while Ollama is down: names only,
        # informational (never changes pass/fail; the local leg is the contract).
        fb_present = any(
            (d / "gemini-fallback-index.sqlite").is_file() for d in (
                openclaw_root / "workspace" / "data" / "coaching-personas",
                Path("/data/.openclaw/workspace/data/coaching-personas")))
        fb_key = bool(_get_api_key("GOOGLE_API_KEY", openclaw_json)
                      or _get_api_key("GEMINI_API_KEY", openclaw_json))
        res["gemini_fallback_copy_present"] = fb_present
        res["gemini_fallback_key_present"] = fb_key
        _info(f"{LBL} gemini-fallback: copy gemini-fallback-index.sqlite "
              f"{'present' if fb_present else 'ABSENT'}; own Google key "
              f"{'present' if fb_key else 'ABSENT'} -> persona selection with "
              f"Ollama down uses {'Gemini' if fb_present and fb_key else 'keyword'}")
        # DEC 8 WS14-a: a stamp is not coverage — 88 of 105 personas is not a pass.
        _apply_persona_coverage(res, openclaw_root, LBL)
        res["pass"] = (res["leg_a_provider_capable"] and res["leg_a_smoke"] is True
                       and res["leg_b_stamp_match"] and res["leg_c_generative_not_embedding"]
                       and not res["needs_reindex"])
        return res

    google_key = _get_api_key("GOOGLE_API_KEY", openclaw_json) or _get_api_key("GEMINI_API_KEY", openclaw_json)

    # ── Leg (a) ────────────────────────────────────────────────────────────────
    # DEC 19 (Trevor's order): a missing Gemini key is never a failure. No key
    # -> informational WARN, leg-a skipped, the index's own state (below) is
    # still reported. A present key is smoke-tested; a failing smoke is a WARN
    # here too (the key's standing is not this index's verdict).
    if not google_key:
        msg = (
            f"{LBL} leg-a: GOOGLE_API_KEY / GEMINI_API_KEY not set — "
            f"persona gemini-index ({GEMINI_EMBED_MODEL} @{GEMINI_EMBED_DIMS}) "
            f"leg-a not checked (informational; never a failure)."
        )
        res["warnings"].append(msg)
        _warn(msg)
    else:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a: GOOGLE_API_KEY present, provider=google")
        smoke_ok, smoke_detail = _smoke_embed_google(google_key)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a smoke: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a WARN smoke: {smoke_detail}"
            res["warnings"].append(msg)
            _warn(msg)

    # ── Leg (b) ────────────────────────────────────────────────────────────────
    stamp = _read_gemini_index_stamp(openclaw_root)
    if stamp is None:
        res["leg_b_stamp_match"] = None
        res["leg_b_detail"] = "no gemini-index stamp on disk (index not yet built)"
        _info(f"{LBL} leg-b: no stamp (not yet indexed)")
    else:
        stamped_model    = (stamp.get("model") or "").lower().strip()
        stamped_dim      = str(stamp.get("dim", "") or "").strip()
        stamped_provider = (stamp.get("provider") or "").lower().strip()

        provider_mismatch = stamped_provider not in ("", "google", "gemini")
        model_ok = GEMINI_EMBED_MODEL.lower() in stamped_model if stamped_model else False
        dim_ok   = stamped_dim == str(GEMINI_EMBED_DIMS) if stamped_dim else True
        fake_rows = int(stamp.get("fake_or_wrong_dim_rows", 0) or 0)

        if fake_rows:
            # EMBED-8: rows whose vector blob length disagrees with their
            # stamped dim can only be fake/corrupt vectors. FLAG loudly.
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: {fake_rows} row(s) in the persona "
                f"index carry vectors whose byte-length disagrees with their "
                f"stamped dim — fake or corrupt vectors. Re-embed the "
                f"offending personas (gemini-indexer --verify for details)."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = f"fake_or_wrong_dim_rows={fake_rows}"
            _err(msg)
        elif provider_mismatch:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: index is stamped with provider "
                f"'{stamped_provider}' but must use google/{GEMINI_EMBED_MODEL}. "
                f"Re-index with GOOGLE_API_KEY set."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"stamped={stamped_provider}/{stamped_model}/{stamped_dim} "
                f"expected=google/{GEMINI_EMBED_MODEL}/{GEMINI_EMBED_DIMS}"
            )
            _err(msg)
        elif not model_ok or not dim_ok:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: model or dim mismatch. "
                f"stamped model='{stamped_model}' dim='{stamped_dim}' "
                f"expected='{GEMINI_EMBED_MODEL}' dim='{GEMINI_EMBED_DIMS}'."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"model_ok={model_ok} dim_ok={dim_ok} "
                f"stamped={stamped_model}/{stamped_dim}"
            )
            _err(msg)
        else:
            res["leg_b_stamp_match"] = True
            res["leg_b_detail"] = (
                f"stamped model='{stamped_model}' dim='{stamped_dim}' "
                f"matches {GEMINI_EMBED_MODEL}@{GEMINI_EMBED_DIMS}"
            )
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")

    # ── Leg (c) ────────────────────────────────────────────────────────────────
    if generative_provider and _provider_is_ollama_cloud(generative_provider, openclaw_json):
        _info(
            f"{LBL} leg-c: generative=Ollama Cloud. "
            f"Confirming persona index uses a separate Google embedding call."
        )
        if stamp and (stamp.get("provider") or "").lower() in NEVER_EMBEDDING_PROVIDERS:
            res["leg_c_generative_not_embedding"] = False
            msg = (
                f"{LBL} leg-c FAIL: index stamped with Ollama provider — "
                f"Ollama Cloud CANNOT embed. Re-index with Google."
            )
            res["errors"].append(msg)
            _err(msg)
        else:
            _ok(f"{LBL} leg-c: no Ollama stamp on gemini-index — correct")
    else:
        _ok(f"{LBL} leg-c: generative provider not confused with embedding provider")

    # ── Leg (b) coverage: every declared persona must be in the index (WS14-a) ──
    _apply_persona_coverage(res, openclaw_root, LBL)

    # ── Overall ────────────────────────────────────────────────────────────────
    # DEC 19: leg-a (the Gemini key) no longer decides pass/fail as a FAILURE.
    # With no key this index is not evaluated — pass stays False (never a false
    # pass on an unbuilt index) and no error is recorded (WARN at most).
    res["pass"] = bool(
        google_key
        and res["leg_a_smoke"] is True
        and res["leg_b_stamp_match"] is not False
        and res["leg_c_generative_not_embedding"]
        and not res["needs_reindex"]
    )
    return res


def _canonical_sop_count(explicit: Optional[int] = None) -> Optional[int]:
    """Canonical `sops` population a fully-ingested box must hold.

    Read from the ONE committed pin, shared-utils/sop-library/
    SOP-LIBRARY-MANIFEST.json, so this health surface, ingest-sop-library.sh
    and update-skills.sh Step U6c can never disagree about the target.
    Returns None when the manifest is absent/unreadable -- in which case the
    coverage leg below reports UNKNOWN and does NOT invent a verdict.
    """
    if explicit is not None:
        return explicit
    try:
        mf = Path(__file__).resolve().parent / "sop-library" / "SOP-LIBRARY-MANIFEST.json"
        with open(mf) as fh:
            v = json.load(fh).get("canonical_sop_count")
        return int(v) if v else None
    except Exception:
        return None


def check_cc_sop_index(
    cc_dir: Path,
    openclaw_json: dict,
    generative_provider: Optional[str],
    expected_sop_count: Optional[int] = None,
    db_path_override: Optional[str] = None,
    openclaw_root: Optional[Path] = None,
    cc_db_state: Optional[str] = None,
) -> dict:
    """Check Index 3: CC SOP embeddings (mission-control.db).

    `expected_sop_count` overrides the manifest pin for the leg-d COVERAGE
    check. Pass it explicitly from tests that are exercising a different leg
    on a deliberately small fixture, so leg-d does not editorialise about a
    fixture size that is not what the test is about.

    `db_path_override` pins the database this check reads (resolve_cc_paths'
    answer, so the health surface reads the SAME file the Command Center opens).
    `cc_db_state` is that resolver's verdict: a "stale" database (highest
    migration id below the checkout's) or an "unread" one is UNREAD inside this
    index — never a pass (DEC 8 WS14 item 1, row 24)."""
    res = _make_index_result("cc_sop (mission-control.db)")
    LBL = "Index 3 (cc_sop)"
    stale_state = cc_db_state in ("stale", "unread")
    if stale_state:
        verdict = "stale database" if cc_db_state == "stale" else "database level unreadable"
        res["leg_b_stamp_match"] = False
        res["leg_b_detail"] = f"UNREAD ({verdict})"
        res["errors"].append(
            f"{LBL} leg-b UNREAD: the Command Center database this check resolved is "
            f"{verdict}: {db_path_override or '(resolver returned no path)'}. "
            f"Nothing read from it can be called a pass; run the Command Center's own "
            f"migrations (or point the state file at the live checkout) and re-run."
        )

    cc_env        = _cc_env_local_vars(cc_dir)
    google_key    = _get_api_key("GOOGLE_API_KEY", openclaw_json, extra_env=cc_env)
    openai_key    = _get_api_key("OPENAI_API_KEY", openclaw_json, extra_env=cc_env)
    openrouter_key = _get_api_key("OPENROUTER_API_KEY", openclaw_json, extra_env=cc_env)

    capable_provider: Optional[str] = None
    local = _read_cc_local_marker(cc_dir, openclaw_json, openclaw_root)
    if local:
        capable_provider = "ollama"  # explicit local opt-in beats any key present
    elif google_key:
        capable_provider = "google"
    elif openai_key:
        capable_provider = "openai"
    elif openrouter_key:
        capable_provider = "openrouter"

    # ── Leg (a) ────────────────────────────────────────────────────────────────
    if local:
        res["name"] = f"cc_sop (mission-control.db, local ollama {local[1]} @{local[2]})"
        _apply_local_smoke(res, LBL, local[1], local[2])
    elif not capable_provider:
        msg = (
            f"{LBL} leg-a FAIL: no embedding-capable key present. "
            f"Need GOOGLE_API_KEY / GEMINI_API_KEY / GOOGLE_AI_STUDIO_API_KEY, "
            f"OPENAI_API_KEY, or OPENROUTER_API_KEY (shell, openclaw.json, gateway env "
            f"or the Command Center's .env.local). "
            f"CC SOP embeddings will not work."
        )
        res["errors"].append(msg)
        _err(msg)
    else:
        res["leg_a_provider_capable"] = True
        _ok(f"{LBL} leg-a: capable provider='{capable_provider}' (key present)")
        smoke_ok, smoke_detail = _attempt_smoke_embed(capable_provider, openclaw_json, extra_env=cc_env)
        res["leg_a_smoke"] = smoke_ok
        if smoke_ok:
            _ok(f"{LBL} leg-a smoke: {smoke_detail}")
        else:
            msg = f"{LBL} leg-a FAIL smoke: {smoke_detail}"
            res["errors"].append(msg)
            _err(msg)

    # ── Leg (b) ────────────────────────────────────────────────────────────────
    stamp = _read_cc_sop_stamp(cc_dir, db_path_override, openclaw_json, openclaw_root)
    if stale_state:
        # resolve_cc_paths already established this database is stale or its
        # migration level is unreadable. Nothing from it may pass.
        pass
    elif stamp is None:
        res["leg_b_stamp_match"] = None
        res["leg_b_detail"] = "no CC SOP stamp on disk (DB not found or index not yet built)"
        _info(f"{LBL} leg-b: no stamp")
    else:
        stamped_provider = (stamp.get("provider") or "").lower().strip()
        stamped_model    = (stamp.get("model") or "").lower().strip()

        if stamped_provider in NEVER_EMBEDDING_PROVIDERS or (
            stamped_provider == "ollama" and _is_ollama_cloud(openclaw_json)
        ):
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: CC SOP index stamped with "
                f"'{stamped_provider}' — Ollama Cloud CANNOT embed. "
                f"Re-index with Google / OpenAI."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = f"stamped={stamped_provider}/{stamped_model}"
            _err(msg)
        elif capable_provider and stamped_provider and stamped_provider != capable_provider:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FLAG RE-INDEX: stamped provider='{stamped_provider}' "
                f"!= current capable provider='{capable_provider}'. "
                f"Re-index required."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"stamped={stamped_provider}/{stamped_model} "
                f"vs current capable={capable_provider}"
            )
            _err(msg)
        else:
            res["leg_b_stamp_match"] = True
            res["leg_b_detail"] = (
                f"stamped={stamped_provider}/{stamped_model} (consistent with current capable provider)"
            )
            _ok(f"{LBL} leg-b stamp: {res['leg_b_detail']}")

    # ── Leg (b) RECONCILIATION (P4-03) ───────────────────────────────────────
    # Root cause: CC's migrations never create the embedding_meta/meta/settings
    # stamp table _read_cc_sop_stamp() looks for, so `stamp` above is ALWAYS
    # None on a real box — leg_b_stamp_match stayed None regardless of row
    # counts, and the overall `pass` gate (`leg_b_stamp_match is not False`)
    # treated None as a PASS. A brand-new box with a valid key and ZERO
    # embedded SOPs showed `pass` here while
    # 32-command-center-setup/scripts/heartbeat-embedding-probe.py correctly
    # screamed `dark` from the SAME box state — the exact two-surfaces-
    # disagree bug this closes. This block reads the REAL row counts (the
    # heartbeat probe's own ground truth) and OVERRIDES leg_b_stamp_match to
    # False whenever the box has SOP content loaded (`sops_total>0`) but zero
    # rows on the currently-capable provider's model — it never loosens an
    # already-False verdict from the stamp check above, only tightens a
    # None/True verdict the stamp check could not see.
    active_model_hint = None
    active_dims_hint = None
    if capable_provider == "google":
        active_model_hint = GEMINI_EMBED_MODEL
        active_dims_hint = GEMINI_EMBED_DIMS
    elif capable_provider == "openai":
        active_model_hint = OPENAI_EMBED_MODEL
        active_dims_hint = OPENAI_EMBED_DIMS
    elif local:
        active_model_hint = local[1]
        active_dims_hint = int(local[2] or 0) or None
    counts = _read_cc_sop_row_counts(cc_dir, db_path_override, openclaw_json,
                                     active_model_hint, openclaw_root,
                                     active_dims_hint)
    if stale_state:
        pass  # UNREAD: row counts from a stale database prove nothing (item 1)
    elif counts is not None:
        sops_total = counts["sops_total"]
        emb_total = counts["sop_embeddings_count"]
        active_count = counts["active_model_count"]
        res["live_sops_total"] = counts.get("live_sops_total", sops_total)
        res["live_sops_without_vector"] = counts.get("live_sops_without_vector", 0)
        res["db_sops_total"] = sops_total
        res["db_sop_embeddings_count"] = emb_total
        _info(f"{LBL} live procedures: {res['live_sops_total']} "
              f"({res['live_sops_without_vector']} without a vector); "
              f"rows sops={sops_total} sop_embeddings={emb_total} "
              f"(db={counts['db_file']})")
        if sops_total > 0 and emb_total == 0:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FAIL (row-count reconciliation): {sops_total} SOP(s) loaded in "
                f"`sops` but sop_embeddings is EMPTY (0 rows) — embeddings never ran. "
                f"This box previously reported a false PASS here (no stamp table to detect it); "
                f"the heartbeat probe's row-count gate agrees this is dark. Run the SOP-embeddings "
                f"provisioning step (P4-03 step 2) or the backfill for client-specific SOPs (step 3)."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = f"sops_total={sops_total} sop_embeddings_count=0 (db={counts['db_file']})"
            _err(msg)
        elif sops_total > 0 and emb_total > 0 and active_model_hint and active_count == 0:
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            msg = (
                f"{LBL} leg-b FAIL (row-count reconciliation): {emb_total} sop_embeddings row(s) exist "
                f"but ZERO match the currently-capable model '{active_model_hint}' — semantic routing is "
                f"blind for the active provider even though rows are present. Re-index required."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"sops_total={sops_total} sop_embeddings_count={emb_total} "
                f"active_model_count=0 (db={counts['db_file']})"
            )
            _err(msg)
        elif counts.get("active_model_dim_mismatch", 0) > 0:
            # Z28 B1: same model name, incompatible width. rankSOPsBySemantic
            # matches on model AND dims, so these rows are INVISIBLE to semantic
            # routing while every count above says the index is covered.
            dim_mismatch = counts["active_model_dim_mismatch"]
            res["needs_reindex"] = True
            res["leg_b_stamp_match"] = False
            res["active_model_dim_mismatch"] = dim_mismatch
            msg = (
                f"{LBL} leg-b FAIL (dimension reconciliation): {dim_mismatch} sop_embeddings row(s) "
                f"carry model '{active_model_hint}' but a width other than {active_dims_hint} — "
                f"semantic routing filters on model AND dims, so those rows are invisible to search. "
                f"Re-embed them at {active_dims_hint} dimensions."
            )
            res["errors"].append(msg)
            res["leg_b_detail"] = (
                f"sops_total={sops_total} sop_embeddings_count={emb_total} "
                f"active_model_count={active_count} active_model_dim_mismatch={dim_mismatch} "
                f"(expected dims={active_dims_hint}) (db={counts['db_file']})"
            )
            _err(msg)
        elif res["leg_b_stamp_match"] is None:
            # No legacy stamp AND no dark condition proven by row counts —
            # e.g. a fresh box with sops_total==0 (nothing to embed yet), or
            # rows present and covering the active model. Report informational
            # detail from the real counts instead of the uninformative
            # "no stamp on disk" default, but do NOT force a pass/fail verdict
            # the row counts don't support (sops_total==0 is legitimately "not
            # yet provisioned", not a failure).
            res["leg_b_detail"] = (
                f"row-count reconciliation: sops_total={sops_total} "
                f"sop_embeddings_count={emb_total} active_model_count={active_count} "
                f"(db={counts['db_file']}) — no dark condition detected"
            )
            if emb_total > 0 and (active_model_hint is None or active_count > 0):
                # Rows exist and (when a model is known) they are on the active
                # model: that IS a stamp match by ground truth. Leaving it null
                # would let e7 block a healthy box forever — CC never writes a
                # stamp table (P4-03), so the row counts are the only truth.
                res["leg_b_stamp_match"] = True
                res["leg_b_detail"] += " — rows match the active model (no stamp table; ground truth)"
            _info(f"{LBL} leg-b (row-count): {res['leg_b_detail']}")

    # ── Leg (c) ────────────────────────────────────────────────────────────────
    if generative_provider and _provider_is_ollama_cloud(generative_provider, openclaw_json):
        if stamp and (stamp.get("provider") or "").lower() in NEVER_EMBEDDING_PROVIDERS:
            res["leg_c_generative_not_embedding"] = False
            msg = (
                f"{LBL} leg-c FAIL: CC SOP index is stamped with Ollama provider — "
                f"Ollama Cloud CANNOT embed. Re-index with Google / OpenAI."
            )
            res["errors"].append(msg)
            _err(msg)
        else:
            _ok(f"{LBL} leg-c: no Ollama stamp found on CC SOP index")
    else:
        _ok(f"{LBL} leg-c: generative provider not confused with embedding provider")

    # ── Leg (d): SOP CORPUS COVERAGE ──────────────────────────────────────────
    # THE BLIND SPOT THIS CLOSES. Every leg above checks INTERNAL CONSISTENCY --
    # "do the embeddings match the rows?" -- and a box whose `sops` table holds
    # nothing but the CC boot-seed demo fixture is perfectly self-consistent. So
    # a box carrying 24 rows where the canonical library is 2555 reported
    # `overall: pass` while its semantic SOP search covered 0.9% of the corpus.
    # That false-green is precisely what let the never-wired-into-the-updater
    # SOP ingestion survive unnoticed. Consistency is not coverage: this leg
    # compares the table against the canonical population it is SUPPOSED to hold.
    res["leg_d_sop_coverage"] = None
    res["leg_d_detail"] = "not evaluated"
    expected = _canonical_sop_count(expected_sop_count)
    if stale_state:
        res["leg_d_sop_coverage"] = False
        res["leg_d_detail"] = "UNREAD: resolved Command Center database is stale/unreadable"
    elif counts is None:
        res["leg_d_detail"] = "no CC SOP database on this box — coverage not applicable"
    elif expected is None:
        res["leg_d_detail"] = (
            "SOP-LIBRARY-MANIFEST.json unreadable — canonical population unknown, "
            "coverage NOT evaluated (no verdict invented)"
        )
        _info(f"{LBL} leg-d: {res['leg_d_detail']}")
    elif counts["sops_total"] == 0:
        # Genuinely not provisioned yet. Unchanged semantics from leg-b: a fresh
        # box with nothing loaded is not a failure.
        res["leg_d_detail"] = (
            f"sops_total=0 — box not provisioned yet (canonical {expected}); not a coverage failure"
        )
        _info(f"{LBL} leg-d: {res['leg_d_detail']}")
    elif counts["sops_total"] < expected:
        res["leg_d_sop_coverage"] = False
        pct = 100.0 * counts["sops_total"] / expected
        fixture = (
            " This is DEMO-FIXTURE-SIZED: consistent with a table holding only the CC "
            "autoSeedStarterSOPs boot seed, i.e. the SOP library was NEVER ingested here."
            if counts["sops_total"] <= 60
            else ""
        )
        msg = (
            f"{LBL} leg-d FAIL (SOP corpus coverage): the `sops` table holds "
            f"{counts['sops_total']} row(s) but the canonical SOP V2 library is {expected} — "
            f"semantic SOP search covers only {pct:.1f}% of the corpus.{fixture} "
            f"Every other leg here checks embeddings-vs-rows consistency and therefore CANNOT "
            f"see this: an under-populated table is self-consistent and used to report "
            f"`overall: pass`. Remedy: run a fleet update (update-skills.sh Step U6c ingests "
            f"the library and FAILS LOUD if it cannot), or run "
            f"32-command-center-setup/scripts/ingest-sop-library.sh <client-slug> directly. "
            f"NOTE: ingestion loads CONTENT ONLY and costs nothing — embedding the ingested "
            f"rows is a SEPARATE, explicit operator action billed to the CLIENT's own key."
        )
        res["errors"].append(msg)
        res["leg_d_detail"] = (
            f"sops_total={counts['sops_total']} canonical={expected} coverage={pct:.1f}% "
            f"(db={counts['db_file']})"
        )
        _err(msg)
    else:
        res["leg_d_sop_coverage"] = True
        res["leg_d_detail"] = (
            f"sops_total={counts['sops_total']} >= canonical {expected} — SOP corpus fully populated"
        )
        _ok(f"{LBL} leg-d: {res['leg_d_detail']}")

    # ── Overall ────────────────────────────────────────────────────────────────
    res["pass"] = (
        res["leg_a_provider_capable"]
        and res["leg_a_smoke"] is True
        and res["leg_b_stamp_match"] is not False
        and res["leg_c_generative_not_embedding"]
        and res["leg_d_sop_coverage"] is not False
        and not res["needs_reindex"]
    )
    return res


# ─────────────────────────────────────────────────────────────────────────────
# Top-level orchestrator
# ─────────────────────────────────────────────────────────────────────────────

def _read_interview_complete(openclaw_root: Optional[Path]) -> Optional[bool]:
    """interviewComplete from <root>/workspace/.workforce-build-state.json.
    None when the file is absent or unreadable (the caller treats that as
    finished — strict — so a missing index never passes by accident)."""
    if openclaw_root is None:
        return None
    path = Path(openclaw_root) / "workspace" / ".workforce-build-state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or "interviewComplete" not in state:
        return None
    return state.get("interviewComplete") is True


def _is_core_box(openclaw_root: Optional[Path]) -> bool:
    """True when the box carries the core-v1 roster marker (built state)."""
    if openclaw_root is None:
        return False
    path = Path(openclaw_root) / "workspace" / ".workforce-build-state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return False
    return isinstance(state, dict) and str(state.get("rosterModel") or "") == "core-v1"


def _memory_index_sources(sqlite_file: Path) -> list[str]:
    """Every source path the agent store's memory index covers (as stored)."""
    try:
        con = sqlite3.connect(f"file:{sqlite_file}?mode=ro", uri=True, timeout=5)
        try:
            return [str(r[0]) for r in con.execute(
                "SELECT path FROM memory_index_sources").fetchall() if r and r[0]]
        finally:
            con.close()
    except sqlite3.Error:
        return []


def _last_index_time(sqlite_file: Path) -> Optional[str]:
    """Newest chunk timestamp in the store (ms epoch, as OpenClaw writes it)."""
    try:
        con = sqlite3.connect(f"file:{sqlite_file}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute("SELECT MAX(updated_at) FROM memory_index_chunks").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    if not row or row[0] is None:
        return None
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(int(row[0]) / 1000.0, _dt.timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return str(row[0])


def _extra_path_covered(extra: str, sources: list[str], openclaw_root: Optional[Path],
                        workspace: Optional[str] = None) -> bool:
    """Is this configured extraPath represented in the index's own source list?

    OpenClaw stores index sources relative to the agent workspace, so resolve
    the extraPath against the agent workspace (and each source to its real
    path) before comparing. A directory that is missing or holds no non-empty
    files has nothing to index and is covered. A path that is itself a file
    matches on its basename."""
    raw = os.path.expanduser(str(extra or ""))
    needle = Path(raw)
    parts = [p for p in needle.parts if p not in ("/", "")]
    if not parts:
        return True
    ws = None
    if workspace:
        wraw = os.path.expanduser(str(workspace))
        wpath = Path(wraw)
        if not wpath.is_absolute() and openclaw_root is not None:
            wpath = Path(openclaw_root) / wpath
        try:
            ws = os.path.realpath(str(wpath))
        except OSError:
            ws = None
    # Resolve the extraPath: absolute as given; relative against the workspace or the root.
    tries = []
    if needle.is_absolute():
        tries.append(needle)
    else:
        if ws:
            tries.append(Path(ws) / needle)
        if openclaw_root is not None:
            tries.append(Path(openclaw_root) / needle)
            tries.append(Path(openclaw_root) / "workspace" / needle)
        tries.append(needle)
    cand = next((t for t in tries if os.path.exists(str(t))), tries[0])
    try:
        cand_real = os.path.realpath(str(cand))
    except OSError:
        cand_real = str(cand)
    # Normalized source spellings and workspace-resolved real paths.
    srcs = []
    for s in sources:
        s2 = str(s).replace("\\", "/")
        while s2.startswith("./"):
            s2 = s2[2:]
        srcs.append(s2)
    resolved_src = []
    for s in sources:
        try:
            sp = Path(os.path.expanduser(str(s)))
            if not sp.is_absolute() and ws:
                sp = Path(ws) / sp
            if sp.exists():
                resolved_src.append(os.path.realpath(str(sp)))
        except (OSError, ValueError):
            continue
    try:
        is_dir = cand.is_dir()
        is_file = cand.is_file()
    except OSError:
        is_dir = is_file = False
    if is_dir:
        files = []
        for dp, _dn, fns in os.walk(cand_real):
            for fn in fns:
                fp = os.path.join(dp, fn)
                try:
                    if os.path.getsize(fp) > 0:
                        files.append(fp)
                except OSError:
                    pass
        if not files:
            return True  # missing/empty directory: nothing to index
        # 1. a stored source that resolves to a file inside this directory
        for rp in resolved_src:
            if rp == cand_real or rp.startswith(cand_real + os.sep):
                return True
        # 2. directory inside the agent's own workspace: its relative form
        if ws and cand_real == ws:
            if any(not s.startswith("..") and not s.startswith("/") for s in srcs):
                return True
        for root in [r for r in (ws, cand_real) if r]:
            try:
                rel = os.path.relpath(cand_real, root).replace(os.sep, "/")
            except ValueError:
                continue
            if rel and rel != "." and not rel.startswith(".."):
                if any(s == rel or s.startswith(rel + "/") for s in srcs):
                    return True
        # 3. files inside the directory indexed under an <dirname>/<relfile> form
        base = os.path.basename(cand_real.rstrip(os.sep))
        for fp in files:
            relf = os.path.relpath(fp, cand_real).replace(os.sep, "/")
            tail = f"{base}/{relf}"
            if any(s == tail or s.endswith("/" + tail) for s in srcs):
                return True
        # 4. legacy tail match on the last two absolute components
        tail = "/".join(parts[-2:]) if len(parts) >= 2 else parts[-1]
        return any(tail in s for s in srcs)
    tail = "/".join(parts[-2:]) if len(parts) >= 2 else parts[-1]
    if needle.suffix or is_file:
        base = needle.name
        if is_file and any(rp == cand_real for rp in resolved_src):
            return True
        return any(s.endswith(base) or s.endswith(tail) for s in srcs)
    # A no-suffix path that does not exist: nothing to index there.
    return True


def _agent_memory_search_provider(openclaw_json: dict, entry: dict) -> str:
    """memory.search provider in effect for one agent (own setting, then global)."""
    prov = None
    mem = entry.get("memory") if isinstance(entry, dict) else None
    search = mem.get("search") if isinstance(mem, dict) else None
    if isinstance(search, dict) and search.get("provider") is not None:
        prov = search.get("provider")
    if prov is None and isinstance(entry, dict):
        ms = entry.get("memorySearch")
        if isinstance(ms, dict) and ms.get("provider") is not None:
            prov = ms.get("provider")
    if prov is None:
        prov = _resolve_memory_search_provider(openclaw_json)
    return str(prov).strip().lower() if prov is not None else ""


def _agent_workspace(openclaw_json: dict, entry: dict) -> Optional[str]:
    """The agent's configured workspace path (own, else agents.defaults.workspace)."""
    ws = entry.get("workspace") if isinstance(entry, dict) else None
    if not isinstance(ws, str) or not ws.strip():
        defaults = (openclaw_json.get("agents") or {}).get("defaults")
        ws = defaults.get("workspace") if isinstance(defaults, dict) else None
    if not isinstance(ws, str) or not ws.strip():
        return None
    return ws.strip()


def _report_heads(openclaw_root: Optional[Path], openclaw_json: dict) -> list[dict]:
    """DEC 8 WS14 item 4: per head on a core-v1 box — paths configured, paths
    indexed, last index time. extra_paths_unindexed lists any configured path
    that no source in that head's own store covers (the caller turns a non-empty
    list into needs_reindex). Heads whose memory.search.provider is off (none)
    have no embedding index and are skipped."""
    stores = {aid: p for aid, p in _agent_memory_stores(openclaw_root)} \
        if openclaw_root is not None else {}
    out = []
    entries = ((openclaw_json.get("agents") or {}).get("entries") or {})
    if not isinstance(entries, dict):
        return out
    for agent_id, entry in sorted(entries.items()):
        if not isinstance(entry, dict):
            continue
        if _agent_memory_search_provider(openclaw_json, entry) in FALLBACK_OFF_VALUES:
            continue  # fts-only / no embedding index: nothing to index or check
        mem = entry.get("memory")
        search = mem.get("search") if isinstance(mem, dict) else None
        paths = search.get("extraPaths") if isinstance(search, dict) else None
        paths = [str(p) for p in paths if p] if isinstance(paths, list) else []
        # Heads are dept-<department>; a non-head entry with no extraPaths has
        # nothing to report, so it is skipped rather than padding the table.
        if not paths and not str(agent_id).startswith("dept-"):
            continue
        store = stores.get(agent_id)
        sources = _memory_index_sources(store) if store else []
        ws = _agent_workspace(openclaw_json, entry)
        unindexed = [p for p in paths if not _extra_path_covered(p, sources, openclaw_root, ws)]
        out.append({
            "agent": agent_id,
            "paths_configured": len(paths),
            "paths_indexed": sum(1 for p in paths if p not in unindexed),
            "last_index_time": _last_index_time(store) if store else None,
            "extra_paths_unindexed": unindexed,
            "store": str(store) if store else "",
        })
    return out


def _null_legs(result: dict) -> list[str]:
    """Every leg a PASS would be standing on while it is null (DEC 8 item 3:
    no leg is ever null in a pass)."""
    nulls = []
    for key, idx in (result.get("indexes") or {}).items():
        for leg in ("leg_a_provider_capable", "leg_a_smoke", "leg_b_stamp_match",
                    "leg_c_generative_not_embedding"):
            if idx.get(leg) is None and leg != "leg_b_stamp_match":
                nulls.append(f"{key}.{leg}")
        if idx.get("leg_b_stamp_match") is None:
            nulls.append(f"{key}.leg_b_stamp_match")
    return nulls


# DEC 19 (Trevor's order): a missing/failing Gemini key, or a Gemini-related
# embedding mismatch, is never a failure in the update path. Kept text-shaped so
# it also filters failures an older check produced.
_GEMINI_UPDATE_ERR_RE = re.compile(
    r"GOOGLE_API_KEY|GEMINI_API_KEY|GOOGLE_AI_STUDIO_API_KEY|gemini-embedding|"
    r"gemini-index|gemini_fallback", re.IGNORECASE)


def _gemini_related_update_error(msg: str, memory_provider: Optional[str] = None) -> bool:
    """True for an error that exists only because of a Gemini key/mismatch."""
    if _GEMINI_UPDATE_ERR_RE.search(msg):
        return True
    low = msg.lower()
    if "stamped provider" in low and ("'gemini'" in low or "'google'" in low):
        return True
    if "!= configured" in low and (memory_provider or "").strip().lower() in ("gemini", "google"):
        return True
    if "current capable provider='google'" in low or 'current capable provider="google"' in low:
        return True
    return False


def run_embedding_health(
    openclaw_root: Path,
    openclaw_json: dict,
    cc_dir: Optional[Path],
    db_path_override: Optional[str] = None,
    update_mode: bool = False,
) -> dict:
    """
    Run the full B.6 embedding-health check for all three indexes.
    Called by fleet_refresh_runner.step_embedding_health() and standalone CLI.
    Returns the canonical result dict.

    DEC 8 WS14:
      * the Command Center database is found by resolve_cc_paths() (the one
        resolver) and printed as cc_db_path; a database whose highest migration
        id is below the checkout's is UNREAD, never a pass (item 1);
      * the memorySearch fallback "none"/"off"/"false"/"disabled"/empty is
        memory_fallback_ok False with the value shown (item 2);
      * a missing memory stamp is needs_reindex on a finished box (item 3);
      * a core-v1 box reports every head's configured/indexed paths and last
        index time, and an unindexed extra path is needs_reindex (item 4);
      * the overall verdict is never "pass" while any leg is null (e7).

    update_mode (DEC 19, Trevor's order): the update/fleet-refresh path. The
    persona_gemini index is not run (a Gemini key never fails an update), and
    any Gemini-key / Gemini-mismatch error from another index is moved to
    warnings before it can count. Non-Gemini failures are unchanged.
    """
    _info("=" * 60)
    _info("B.6 Embedding-Health Check — all three indexes, three legs each")
    _info("=" * 60)

    resolved = resolve_cc_paths(openclaw_root, cc_dir, db_path_override, openclaw_json)
    _info(f"Command Center database: {resolved['cc_db_path'] or '(none found)'} "
          f"[{resolved['cc_db_state']}] checkout migrations="
          f"{resolved['checkout_max_migration']} db migrations={resolved['db_max_migration']}")
    if resolved["stale_candidates"]:
        _info(f"stale Command Center databases present (not read): "
              f"{', '.join(resolved['stale_candidates'])}")

    interview_complete = _read_interview_complete(openclaw_root)
    finished = interview_complete is not False

    # Resolve the generative provider for leg-c checks
    generative_raw = (
        openclaw_json
        .get("agents", {})
        .get("defaults", {})
        .get("model", {})
    )
    if isinstance(generative_raw, dict):
        generative_provider: Optional[str] = generative_raw.get("provider") or generative_raw.get("primary", "")
    else:
        generative_provider = str(generative_raw) if generative_raw else ""

    if isinstance(generative_provider, str) and "/" in generative_provider:
        generative_provider = generative_provider.split("/")[0]

    if _is_ollama_cloud(openclaw_json):
        _warn(
            "OLLAMA CLOUD BOX DETECTED: this box's Ollama baseUrl is https://ollama.com. "
            "Ollama Cloud serves generative models ONLY — it CANNOT embed. "
            "All three indexes require a separate embedding key (Google / OpenAI / OpenRouter)."
        )

    # ── Index 1: memory search ─────────────────────────────────────────────────
    _info("--- Index 1: OpenClaw memory search ---")
    mem_result = check_memory_search_index(openclaw_root, openclaw_json, generative_provider,
                                           interview_complete=interview_complete)

    # ── Index 2: persona gemini-index ─────────────────────────────────────────
    if update_mode:
        _info("--- Index 2: Persona gemini-index — skipped in update mode ---")
        gemini_result = _make_index_result("persona_gemini (skipped: update mode)")
        gemini_result["pass"] = True
        gemini_result["skipped_update_mode"] = True
    else:
        _info("--- Index 2: Persona gemini-index ---")
        gemini_result = check_persona_gemini_index(openclaw_root, openclaw_json, generative_provider)

    # ── Index 3: CC SOP embeddings ─────────────────────────────────────────────
    _info("--- Index 3: CC SOP embeddings ---")
    cc_sop_result = check_cc_sop_index(
        Path(resolved["cc_dir"]) if resolved["cc_dir"] else (cc_dir if cc_dir is not None else Path("/nonexistent")),
        openclaw_json,
        generative_provider,
        db_path_override=resolved["cc_db_path"] or None,
        openclaw_root=openclaw_root,
        cc_db_state=resolved["cc_db_state"],
    )
    cc_sop_result["cc_db_path"] = resolved["cc_db_path"]
    cc_sop_result["cc_db_state"] = resolved["cc_db_state"]

    # ── PRD 2.6: memorySearch fallback ────────────────────────────────────────
    _info("--- PRD 2.6 memorySearch fallback check ---")
    fallback_ok, fallback_val, fallback_why = _memory_fallback_verdict(openclaw_json)
    if fallback_ok:
        _ok(fallback_why)
    else:
        _warn(fallback_why)

    # ── DEC 8 item 4: per-head memory index (core-v1 box) ─────────────────────
    heads: list[dict] = []
    if _is_core_box(openclaw_root):
        heads = _report_heads(openclaw_root, openclaw_json)
        for h in heads:
            line = (f"head {h['agent']}: paths configured={h['paths_configured']} "
                    f"indexed={h['paths_indexed']} last_index={h['last_index_time'] or 'never'}")
            if h["extra_paths_unindexed"]:
                _err(line + " UNINDEXED: " + ", ".join(h["extra_paths_unindexed"]))
            else:
                _info(line)
        unindexed_heads = [h for h in heads if h["extra_paths_unindexed"]]
        if unindexed_heads:
            mem_result["needs_reindex"] = True
            mem_result.setdefault("head_reindex_flags", []).extend(
                h["agent"] for h in unindexed_heads)
            mem_result["errors"].append(
                "Index 1 head extraPaths not indexed: " +
                ", ".join(f"{h['agent']}({len(h['extra_paths_unindexed'])})" for h in unindexed_heads) +
                " — these paths have no indexed source in the head's own store; build or refresh "
                "the index with the gateway stopped (openclaw memory index --force --agent <id>); "
                "this tool only reports."
            )

    # ── Update mode: Gemini errors are warnings, never failures ────────────────
    if update_mode:
        memory_provider = _resolve_memory_search_provider(openclaw_json)
        for _idx in (mem_result, cc_sop_result):
            _keep = []
            for _e in _idx.get("errors", []):
                if _gemini_related_update_error(_e, memory_provider):
                    _idx.setdefault("warnings", []).append(
                        "informational (update mode; never fails an update): "
                        + re.sub(r"\bFAIL\b", "NOTE", _e))
                else:
                    _keep.append(_e)
            _idx["errors"] = _keep

    # ── Aggregate ──────────────────────────────────────────────────────────────
    all_errors   = mem_result["errors"] + gemini_result["errors"] + cc_sop_result["errors"]
    all_warnings = mem_result["warnings"] + gemini_result["warnings"] + cc_sop_result["warnings"]

    if not fallback_ok:
        all_warnings.append(
            "memorySearch fallback (PRD 2.6) not configured — " + fallback_why
        )

    needs_reindex_any = (
        mem_result["needs_reindex"]
        or (False if update_mode else gemini_result["needs_reindex"])
        or cc_sop_result["needs_reindex"]
    )
    all_pass = (mem_result["pass"]
                and (True if update_mode else gemini_result["pass"])
                and cc_sop_result["pass"])

    result = {
        "overall":             None,
        "cc_db_path":          resolved["cc_db_path"],
        "cc_db_state":         resolved["cc_db_state"],
        "db_max_migration":    resolved["db_max_migration"],
        "checkout_max_migration": resolved["checkout_max_migration"],
        "stale_cc_dbs":        resolved["stale_candidates"],
        "interview_complete":  interview_complete,
        "indexes": {
            "memory_search":   mem_result,
            "persona_gemini":  gemini_result,
            "cc_sop":          cc_sop_result,
        },
        "heads":               heads,
        "memory_fallback_ok":  fallback_ok,
        "memory_fallback_val": fallback_val,
        "memory_fallback_why": fallback_why,
        "errors":              all_errors,
        "warnings":            all_warnings,
        "notes": [
            "Ollama Cloud (ollama.com) NEVER serves embeddings — hard rule B.6.",
            "leg_b_stamp_match=null passes only while the interview is not complete; "
            "on a finished box it is needs_reindex.",
            "needs_reindex=true means the index was built with a different provider or "
            "was never built on a finished box; the vectors are stale and MUST be rebuilt.",
            "PRD 2.6: memory.search.fallback must name an embedding-capable provider; "
            "none/off/false/disabled/empty mean OFF and are reported as not set.",
            "N32: a model-provider change is NOT complete until embedding-health passes on this box.",
        ],
    }

    if update_mode:
        result["update_mode"] = True
        result["notes"].append(
            "Update mode (2026-12-19): the persona_gemini index is skipped and a "
            "missing/failing Gemini key or Gemini mismatch is informational — it "
            "never fails an update."
        )
        null_legs = _null_legs({"indexes": {k: v for k, v in result["indexes"].items()
                                            if k != "persona_gemini"}})
    else:
        null_legs = _null_legs(result)
    if null_legs:
        result["null_legs"] = null_legs

    if all_pass and fallback_ok and not needs_reindex_any and not null_legs:
        result["overall"] = "pass"
        _ok("B.6 overall: PASS — all three indexes healthy, fallback configured")
    elif all_errors:
        result["overall"] = "fail"
        _err(f"B.6 overall: FAIL — {len(all_errors)} error(s) across {sum(1 for r in [mem_result, gemini_result, cc_sop_result] if r['errors'])} index(es)")
        for e in all_errors:
            _err(f"  {e}")
    else:
        result["overall"] = "warn"
        _warn(f"B.6 overall: WARN — {len(all_warnings)} warning(s), no hard failures")

    # e7: NO pass is allowed to stand on a null leg, whatever else said pass.
    if result["overall"] == "pass" and null_legs:
        result["overall"] = "warn"
        result["warnings"].append(
            "verdict downgraded from pass: null leg(s) " + ", ".join(null_legs))
        _warn("B.6 overall: WARN — downgraded from pass because leg(s) are null: "
              + ", ".join(null_legs))

    return result


def load_openclaw_json(openclaw_root: Path) -> dict:
    """Load openclaw.json from the openclaw root. Returns {} on failure."""
    for candidate in [
        openclaw_root / "openclaw.json",
        openclaw_root.parent / "openclaw.json",
    ]:
        if candidate.is_file():
            try:
                return json.loads(candidate.read_text())
            except Exception:
                pass
    return {}


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry point — standalone use and fixture tests
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "embedding_health.py — PRD B.6 per-box embedding health check.\n"
            "Checks all three embedding indexes (memory, persona, CC SOP) "
            "across three legs each (provider capable + smoke + stamp match)."
        )
    )
    parser.add_argument(
        "--openclaw-root", default="",
        help="Path to .openclaw root dir (auto-detected from /data/.openclaw or ~/.openclaw if omitted)",
    )
    parser.add_argument(
        "--cc-dir", default="",
        help="Path to Command Center install dir (auto-detected if omitted: "
             "`.command-center-state` dir=, then the legacy candidates)",
    )
    parser.add_argument(
        "--cc-db", default="",
        help="Path to the Command Center database (default: the one the app opens)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Print result JSON to stdout in addition to diagnostic logs on stderr",
    )
    parser.add_argument(
        "--update-mode", action="store_true",
        help="Update path: skip persona_gemini and never fail on a Gemini key/mismatch "
             "(also enabled by OC_EMBEDDING_HEALTH_UPDATE_MODE=1)",
    )
    args = parser.parse_args()

    # Resolve openclaw root
    if args.openclaw_root:
        openclaw_root = Path(args.openclaw_root).resolve()
    else:
        candidates = [Path("/data/.openclaw"), Path.home() / ".openclaw"]
        openclaw_root = next((c for c in candidates if c.is_dir()), candidates[-1])

    openclaw_json = load_openclaw_json(openclaw_root)

    # Resolve CC dir: the state file, the flag, then the legacy candidates.
    cc_dir: Optional[Path] = Path(args.cc_dir).resolve() if args.cc_dir else None
    if cc_dir is None:
        state = _read_cc_state(openclaw_root)
        if state.get("dir") and Path(state["dir"]).is_dir():
            cc_dir = Path(state["dir"])
    if cc_dir is None:
        for cand in [
            Path("/data/projects/command-center"),
            Path.home() / "projects" / "command-center",
        ]:
            if cand.is_dir():
                cc_dir = cand
                break

    result = run_embedding_health(
        openclaw_root, openclaw_json, cc_dir,
        db_path_override=args.cc_db or None,
        update_mode=(args.update_mode
                     or os.environ.get("OC_EMBEDDING_HEALTH_UPDATE_MODE", "") == "1"),
    )

    if args.json:
        print(json.dumps(result, indent=2))

    if result["overall"] == "fail" or result.get("cc_db_state") in ("stale", "unread"):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
