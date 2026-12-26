#!/usr/bin/env python3
"""
kie_generate.py — canonical KIE.ai image generation helper for the Presentations pipeline.

USAGE:
    python3 scripts/kie_generate.py <prompts.json> <renders_dir>

    prompts.json shape:
    [
      {
        "slide": "slide-01",
        "prompt": "...",
        "mode": "i2i",          // "i2i" = gpt-image-2-6/sunburst-image-to-image (DEFAULT), "t2i" = gpt-image-2-6/sunburst-text-to-image
        "input_urls": ["https://..."]   // required when mode == "i2i"
      },
      ...
    ]

    renders_dir: path where slide-NN.png files are written (created if absent).

ENVIRONMENT:
    KIE_API_KEY — must be set. Read from the environment first, else from the client's
                  selected client stores resolved by presentation_job.oc_paths.
                  OPENCLAW_SECRETS must remain inside that client boundary.

ENGLISH/LATIN-ONLY PIN: every prompt that renders copy MUST carry the mandatory pin
    verbatim (the caller embeds it in `prompt`):
      "All text rendered in the image MUST be in English, Latin alphabet ONLY. NO
       Chinese/CJK or non-Latin characters anywhere. Render the copy spelled correctly,
       letter-for-letter. No garbled, misspelled, or invented text."

LOCKSTEP NOTE: this helper ships in TWO repo locations —
    23-ai-workforce-blueprint/templates/presentation-render/kie_generate.py
    23-ai-workforce-blueprint/templates/role-library/presentations/scripts/kie_generate.py
Keep the logic they SHARE identical when editing either (v17.0.42 re-unified a drift where
each copy carried a fix the other lacked: HIGH-3 secrets override vs FIX-IMG-03
per-entry aspect_ratio/resolution + the runtime dead-endpoint guard).
Both copies are hash-locked by scripts/shared-script-authority.json (checked by
scripts/check-shared-script-drift.py); after any edit re-record with --record.

FIX 68/67 STATUS (declared 2026-10-05): both copies carry the platform-aware secrets
order (presentation_job.oc_paths) AND the FIX 67 secret-name canon (shared-utils/
secret_helper aliases + placeholder rejection). _load_api_key, _import_secret_helper,
_kie_alias_names and _is_placeholder_value are byte-for-byte identical in the two copies.

INTENTIONAL DIVERGENCE FROM THE PRESENTATION-RENDER TWIN (same text is in the twin's header):
  * This copy has the front-door nonce gate (_require_entry_nonce). The twin does NOT, on
    purpose: it is the copy 06-ghl-install-pages/tools/ghl_media.py runs for non-deck page
    images, with no Presentations run directory and no nonce, and the nonce check imports
    build_deck.py, which does not sit beside the twin. Porting the gate would make every
    Skill 06 call exit 2.
  * This copy submits and polls through kie_tasks.py (round-robin: one pass looks at every
    open task, first look at once, then every 5 seconds, 6,000 second deadline). The twin keeps
    its own submit loop and its own round-robin poll loop, first look at once and then every
    5 seconds, because no kie_tasks.py sits beside it.
The result download is an authenticated GET (Bearer + browser User-Agent, http(s) only), identical in both
copies and to build_deck.download_image (FIX-4; a plain GET returned HTTP 403 live).
Limits and rates shared by every KIE skill: 07-kie-setup/references/kie-common-rules.md.

RATE CAP: KIE allows 20 new generation requests per rolling 10 seconds for the whole account.
          Every submit waits for a turn at the shared counter every skill uses
          (shared-utils/kie_counter.py, through presentation_job.governor). The twin does the same.
LOOKS:    each task is looked at 5 seconds after it is sent, then every 5 seconds; one pass looks at
          every open task and each picture is saved as soon as it is ready.

ENDPOINTS (VERIFIED 2026-06-16, live 200):
    Submit:  POST https://api.kie.ai/api/v1/jobs/createTask
    Poll:    GET  https://api.kie.ai/api/v1/jobs/recordInfo?taskId=<id>

DEAD ENDPOINT (NEVER USE): /api/v1/image/gpt-image — returns HTTP 404.

EXIT CODES:
    0 — all slides downloaded successfully
    1 — one or more slides failed (details printed to stderr)
    2 — fatal configuration error (no API key, bad prompts.json, etc.)
"""

import importlib.util
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import urllib.error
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
_open_download = _safe_http().open_download

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CREATE_URL = "https://api.kie.ai/api/v1/jobs/createTask"
POLL_URL   = "https://api.kie.ai/api/v1/jobs/recordInfo"

# ---------------------------------------------------------------------------
# FIX 13 — no literal image model IDs in this helper. They resolve from the
# central versioned catalog (presentation_job/model_catalog.py beside the
# canonical renderer). PRESENTATION_MODEL_CATALOG=0 restores the exact
# pre-FIX-13 gpt-image-2-* literals via the catalog's rollback table; an
# unloadable catalog FAILS CLOSED rather than guessing an id on a paid call.
# ---------------------------------------------------------------------------
def _load_model_catalog():
    import importlib
    here = Path(__file__).resolve().parent
    candidates = [
        here,                                                          # role-library copy (same dir)
        here.parent / "role-library" / "presentations" / "scripts",    # presentation-render copy
        here.parent.parent / "role-library" / "presentations" / "scripts",
    ]
    for cand in candidates:
        if (cand / "presentation_job" / "model_catalog.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return importlib.import_module("presentation_job.model_catalog")
    raise RuntimeError(
        "FIX 13: presentation_job/model_catalog.py not reachable from "
        f"{Path(__file__).resolve()} — refusing to guess model ids.")


_model_catalog = _load_model_catalog()


def _image_models() -> "tuple":
    """(MODEL_T2I, MODEL_I2I) re-resolved from the LIVE catalog on every call,
    so an operator bump changes the next submit without editing code."""
    t = _model_catalog.image_mode_table()
    return t["MODEL_T2I"], t["MODEL_I2I"]

MODEL_T2I, MODEL_I2I = _image_models()  # catalog-resolved import-time snapshot

ASPECT_RATIO = "16:9"
RESOLUTION   = "2K"

INITIAL_POLL_WAIT_S = 5     # first look 5 s after a submit (spec 02 R19)
POLL_INTERVAL_S     = 5     # then every 5 s; one pass looks at all open tasks
MAX_POLL_PASSES     = 1200  # 1200 passes at 5 s = 100 minutes


def _kie_limits():
    """(starts allowed, window seconds) from the ONE shared counter - never typed in here."""
    from presentation_job import governor as _g
    return _g.KIE_MAX, int(_g.KIE_WINDOW_S)


# ---------------------------------------------------------------------------
# Secrets-file resolution (HIGH-3 fix)
# ---------------------------------------------------------------------------
# This is a FLEET template that ships to every client box, so it must NEVER embed
# an operator's literal absolute home path (such a path points at one specific
# machine and would never exist on a client box). The secrets file is resolved at
# RUNTIME:
#   1. $OPENCLAW_SECRETS, validated inside the selected client boundary, then
#   2. that client's standard root/workspace stores via presentation_job.oc_paths.
# Missing authority or invalid pins fail closed, without cross-client fallback.
def _secrets_candidates() -> list:
    """Use the selected-client authority, including its checked explicit override.

    Missing deployment or invalid pins fail closed; no HOME/clawd fallback may
    turn a configuration error into credentials borrowed from another client.
    """
    import importlib
    here = Path(__file__).resolve().parent
    for candidate in (
        here,
        here.parent / "role-library" / "presentations" / "scripts",
        here.parent.parent / "role-library" / "presentations" / "scripts",
    ):
        if (candidate / "presentation_job" / "oc_paths.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.insert(0, str(candidate))
            return [str(path) for path in importlib.import_module(
                "presentation_job.oc_paths").secrets_env_candidates()]
    raise RuntimeError("Selected-client credential path module is missing; no stores loaded")

# ---------------------------------------------------------------------------
# Guardrail: REFUSE to run if caller somehow wired the dead endpoint
# ---------------------------------------------------------------------------

DEAD_ENDPOINT_FRAGMENT = "/api/v1/image/gpt-image"


# ---------------------------------------------------------------------------
# SHARED IMAGE-PROMPT GATE (prompt_gate.py) — the ONE gate every image-API path runs
# ---------------------------------------------------------------------------
# Before this, kie_generate.py submitted any `prompt` to the paid kie.ai API with ZERO
# quality checks — a sanctioned side-door around build_deck.py's 9,000–18,000-char floor.
# It now imports the SAME shared prompt_gate every canonical path uses. Because this helper
# is REUSED by non-presentations skills (06 GHL, 49 funnel, ...), the FULL presentations
# rich gate is OPT-IN via KIE_PROMPT_GATE=presentations; every caller ALWAYS gets the
# universal-safe floor (dead-endpoint + empty-prompt refusal).
#
# The import is NON-FATAL (returns None if the module is not yet deployed beside this file)
# so a shared caller on a partially-updated box is never hard-broken; the per-slide gate
# then degrades to an inline universal-safe check — UNLESS KIE_PROMPT_GATE=presentations was
# explicitly requested, in which case a missing gate FAILS CLOSED (a presentation run must
# never submit ungated).
def _import_prompt_gate():
    import importlib
    here = Path(__file__).resolve().parent
    candidates = [
        here,                                                         # role-library copy (same dir)
        here.parent / "role-library" / "presentations" / "scripts",  # presentation-render copy
        here.parent.parent / "role-library" / "presentations" / "scripts",
    ]
    for cand in candidates:
        if (cand / "prompt_gate.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            try:
                return importlib.import_module("prompt_gate")
            except Exception:  # noqa: BLE001 — a broken module degrades to the inline check
                return None
    return None


def _presentations_gate_requested() -> bool:
    """True iff KIE_PROMPT_GATE opts into the FULL presentations gate. Read directly from
    the environment so it works even when the shared prompt_gate module could not be
    imported (in which case a requested presentations gate FAILS CLOSED)."""
    return os.environ.get("KIE_PROMPT_GATE", "").strip().lower() in (
        "presentations", "full", "1", "on", "true")


prompt_gate = _import_prompt_gate()


def _load_api_key() -> str:
    """Read KIE_API_KEY from environment, falling back to the client's standard
    secrets stores (resolved at runtime — no hardcoded operator home path; HIGH-3).
    FIX 67: the NAME is resolved through the one secret-name canon
    (shared-utils/secret_helper: any KIE family alias — KIE_AI_API_KEY,
    KIE_KEY, KIE_VIDEO_API_KEY, KIE_API_KEY_IAFS — resolves to the same
    credential), and a placeholder value (PASTE_REAL_TOKEN / CHANGE_ME / ...)
    is REJECTED wherever it sits. The canon helper is path-imported from the
    repo checkout, the installed skills dir, or /data/.openclaw/skills — the
    same seam _import_prompt_gate/_load_model_catalog use; without it the
    pre-canon direct-name behavior holds, never a hard break."""
    _key_from_env = os.environ.get("KIE_API_KEY", "").strip()
    if _key_from_env:
        value = _key_from_env.strip("'\"")
        if value and not _is_placeholder_value(value):
            return value
    candidates = _secrets_candidates()
    # FIX 67 canon: accept every alias in the KIE key family.
    accepted_names = _kie_alias_names()
    # Try each candidate secrets file in priority order.
    for path in candidates:
        env_path = Path(path)
        if not env_path.exists():
            continue
        for line in env_path.read_text().splitlines():
            line = line.strip()
            for name in accepted_names:
                if line.startswith(f"{name}="):
                    value = line[len(f"{name}="):].strip().strip("'\"")
                    if value and not _is_placeholder_value(value):
                        return value
    print("FATAL: KIE_API_KEY not found in environment or in any of:", file=sys.stderr)
    for path in candidates:
        print("   ", path, file=sys.stderr)
    print("   (set KIE_API_KEY in env, or point $OPENCLAW_SECRETS at the client's .env)",
          file=sys.stderr)
    sys.exit(2)


def _import_secret_helper():
    """Path-import shared-utils/secret_helper.py (the FIX 67 canon helper).
    Returns the module or None when no candidate location has it."""
    import importlib
    here = Path(__file__).resolve().parent
    repo_root = None
    for anc in here.parents:
        if (anc / "shared-utils" / "secret_helper.py").is_file():
            repo_root = anc
            break
    from presentation_job.oc_paths import skills as client_skills
    for d in (os.environ.get("SHARED_UTILS_DIR", "").strip(),
              str(repo_root / "shared-utils") if repo_root else "",
              str(client_skills() / "shared-utils")):
        if d and (Path(d) / "secret_helper.py").is_file():
            try:
                spec = importlib.util.spec_from_file_location(
                    "secret_helper_s51", str(Path(d) / "secret_helper.py"))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)  # type: ignore
                return mod
            except Exception:  # noqa: BLE001 -- a broken helper is the no-canon path
                return None
    return None


def _kie_alias_names() -> list:
    """The accepted names for the KIE_API_KEY credential: the canonical name
    plus every canon alias; falls back to the pre-canon direct name."""
    helper = _import_secret_helper()
    if helper is None:
        return ["KIE_API_KEY"]
    try:
        return list(helper.alias_list(helper.canonical_for("KIE_API_KEY")))
    except Exception:  # noqa: BLE001 -- canon failure degrades to the direct name
        return ["KIE_API_KEY"]


def _is_placeholder_value(value: str) -> bool:
    """FIX 67: a placeholder value is rejected by every reader. Uses the
    canon's is_placeholder when the helper is reachable; otherwise the same
    minimal inline gate so a partial deploy still refuses."""
    helper = _import_secret_helper()
    if helper is not None:
        try:
            return bool(helper.is_placeholder(value))
        except Exception:  # noqa: BLE001
            pass
    if not value:
        return True
    low = value.strip().lower()
    if len(low) < 10:
        return True
    for sub in ("paste_real_token", "your_key_here", "change_me", "changeme",
                "<todo>", "[replace]", "{{", "placeholder", "example_key",
                "todo:", "xxx"):
        if sub in low:
            return True
    if low.startswith("<") and low.endswith(">"):
        return True
    if low.startswith("[") and low.endswith("]"):
        return True
    return False


class RateLimited(Exception):
    """KIE said 429: outside the reply as HTTP 429, or inside the body `code` of
    an HTTP 200. It did NOT run and is not queued; send it again later."""


class CreditsOut(RuntimeError):
    """KIE said 402: the account's credits are out (a person decides what next)."""


class AuthError(Exception):
    """Permanent authentication failure (HTTP 401/403) — the request is identical
    and will fail forever: the key is wrong, the Authorization header format is
    wrong, or the account is locked/rate-locked by the provider. Retrying the same
    request is a guaranteed token furnace. Fail loud, NEVER back off, NEVER
    re-submit. FIX-6: a 401/403 raised as AuthError is never treated as transient."""


def _http_json(method: str, url: str, api_key: str, body: Optional[dict] = None) -> dict:
    """Minimal HTTP helper; returns parsed JSON response. Raises on non-200."""
    if DEAD_ENDPOINT_FRAGMENT in url:
        raise RuntimeError(
            f"REFUSED: attempted to call the dead endpoint {DEAD_ENDPOINT_FRAGMENT}. "
            "This script only uses /api/v1/jobs/createTask and /api/v1/jobs/recordInfo."
        )
    data = json.dumps(body).encode() if body is not None else None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _open_keyed(req, timeout=30) as resp:
            raw = resp.read().decode()
            reply = json.loads(raw)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            # PERMANENT auth failure (FIX-6): never transient, never retried.
            body_text = exc.read().decode(errors="replace")
            raise AuthError(
                f"HTTP {exc.code} {method} {url}\n"
                f"Response: {body_text}\n"
                "Permanent auth failure — do NOT re-submit. Check the KIE_API_KEY, "
                "the Authorization: Bearer header format, and that the key is not "
                "locked/rate-blocked by the provider."
            ) from exc
        if exc.code == 429:
            raise RateLimited(f"HTTP 429 {method} {url}") from exc
        if exc.code == 402:
            raise CreditsOut(f"HTTP 402 {method} {url}: KIE credits are out") from exc
        body_text = exc.read().decode(errors="replace")
        raise RuntimeError(
            f"HTTP {exc.code} {method} {url}\n"
            f"Response: {body_text}\n"
            "If this is a 404 and you see /api/v1/image/gpt-image in the URL above,\n"
            "you have wired the DEAD endpoint. This script only uses /api/v1/jobs/createTask.\n"
            "Check your call site."
        ) from exc
    # KIE answers HTTP 200 and still puts 429, 402, 401 or 403 in the body `code`. Always read it.
    _body_code = reply.get("code") if isinstance(reply, dict) else None
    if _body_code == 429:
        raise RateLimited(f"KIE code 429 {method} {url}")
    if _body_code == 402:
        raise CreditsOut(f"KIE code 402 {method} {url}: KIE credits are out")
    if _body_code in (401, 403):
        raise AuthError(
            f"KIE code {_body_code} {method} {url}\nResponse: {json.dumps(reply)}\n"
            "Permanent auth failure — do NOT re-submit.")
    return reply


def _expected_ratio_and_minwidth(slide: dict):
    """Return (expected_ratio, min_width) for post-download aspect verification of this
    slide. The ratio is parsed from the slide's declared 'W:H' aspect_ratio (default 16:9).
    The 2K width floor is applied ONLY for the default 16:9 pin; a slide that deliberately
    requests a different ratio (FIX-IMG-03, e.g. 3:4) is shape-checked against that ratio
    without the 16:9-specific 2K floor (min_width=1 = off)."""
    ar = str(slide.get("aspect_ratio", ASPECT_RATIO)).strip()
    try:
        w_s, h_s = ar.split(":")
        ratio = float(w_s) / float(h_s)
    except Exception:  # noqa: BLE001 — malformed ratio falls back to the 16:9 pin
        ratio = 16.0 / 9.0
    is_default_169 = abs(ratio - (16.0 / 9.0)) <= prompt_gate.ASPECT_RATIO_TOLERANCE
    min_width = prompt_gate.MIN_2K_WIDTH if is_default_169 else 1
    return ratio, min_width


def _submit_slide(slide: dict, api_key: str) -> str:
    """Submit one slide to createTask; return taskId."""
    mode = slide.get("mode", "i2i").lower()
    _model_t2i, _model_i2i = _image_models()  # catalog-live, per submit
    if mode == "i2i":
        model = _model_i2i
    elif mode == "t2i":
        model = _model_t2i
    else:
        raise ValueError(f"Slide {slide['slide']}: unknown mode '{mode}'. Use 'i2i' or 't2i'.")

    # SHARED PROMPT GATE (prompt_gate.py). This helper is REUSED by non-presentations
    # skills (06 GHL, 49 funnel, and others), so the FULL presentations rich gate
    # (9,000–18,000-char floor + structural / 8-class negative / spelling-lock / density /
    # demographic teeth + English pin + gpt-image-2-6 mode-pin) is OPT-IN via
    # KIE_PROMPT_GATE=presentations. Every caller ALWAYS gets the universal-safe floor
    # (dead-endpoint + empty-prompt refusal) so no path submits a literally-empty prompt.
    raw_prompt = slide["prompt"]
    if prompt_gate is None:
        # Shared prompt_gate module unavailable (not-yet-deployed / partial update).
        if _presentations_gate_requested():
            raise RuntimeError(
                f"Slide {slide['slide']}: KIE_PROMPT_GATE=presentations is set but the shared "
                "prompt_gate.py was not found beside kie_generate.py — refusing to submit "
                "ungated presentation prompts to the paid kie.ai API.")
        # Inline universal-safe check for shared callers (degraded, module absent).
        if DEAD_ENDPOINT_FRAGMENT in raw_prompt:
            raise ValueError(f"Slide {slide['slide']}: dead endpoint fragment in prompt — refusing.")
        if not raw_prompt.strip():
            raise ValueError(f"Slide {slide['slide']}: empty / whitespace-only prompt — refusing.")
        _pres_gate = False
    else:
        _pres_gate = prompt_gate.presentations_gate_enabled()
        if _pres_gate:
            prompt_gate.verify_prompt(raw_prompt, copy_val=slide.get("copy"),
                                      slide_id=slide.get("slide"))
        else:
            prompt_gate.verify_prompt_minimal(raw_prompt, slide_id=slide.get("slide"))

    urls = slide.get("input_urls", []) if mode == "i2i" else []
    if _pres_gate:
        # Mode consistency (transport-layer kill for the invented-logo defect): references
        # present => model MUST be gpt-image-2-6/sunburst-image-to-image; a logo-bearing slide with
        # empty input_urls hard-fails. Presentations-only (other skills use other models).
        prompt_gate.check_mode_consistency(model, urls,
                                           logo_bearing=bool(slide.get("logo_bearing")),
                                           slide_id=slide.get("slide"))
    if mode == "i2i" and not urls:
        raise ValueError(
            f"Slide {slide['slide']}: mode=i2i requires at least one input_urls entry "
            "(first entry must be the logo URL). If there truly is no logo, set mode=t2i."
        )

    # Make the English/Latin anti-garble pin REAL: append it if the author omitted it
    # (belt-and-braces). Presentations-only — other skills may legitimately render
    # non-Latin text, so the pin is scoped to the presentations gate.
    prompt = prompt_gate.ensure_english_pin(raw_prompt) if _pres_gate else raw_prompt

    # FIX-IMG-03: honor an OPTIONAL per-entry aspect_ratio / resolution when the
    # prompts.json entry carries one, else fall back to the module defaults. This
    # is purely additive — a slide without these keys renders exactly as before
    # (16:9 / 2K). It lets the Skill 6 rail respect a section's mandated ratio
    # (e.g. 49 Section 12 -> 3:4) instead of silently forcing 16:9.
    input_block: dict = {
        "prompt": prompt,
        "aspect_ratio": slide.get("aspect_ratio", ASPECT_RATIO),
        "resolution": slide.get("resolution", RESOLUTION),
    }

    if mode == "i2i":
        input_block["input_urls"] = urls

    payload = {"model": model, "input": input_block}

    resp = _http_json("POST", CREATE_URL, api_key, body=payload)

    if resp.get("code") != 200:
        raise RuntimeError(
            f"Slide {slide['slide']}: createTask returned non-200 code.\n"
            f"Full response: {json.dumps(resp)}"
        )

    task_id = resp.get("data", {}).get("taskId")
    if not task_id:
        raise RuntimeError(
            f"Slide {slide['slide']}: createTask 200 but no taskId in response.\n"
            f"Full response: {json.dumps(resp)}"
        )

    return task_id


def poll_task_once(task_id: str, api_key: str) -> dict:
    """Single recordInfo status check for ONE task (shared with kie_tasks).

    Returns {"state": "success", "result_url": resultUrls[0]} on success or
    {"state": <in-flight>, "result_url": None} while waiting. Raises
    RuntimeError on a terminal FAIL state, AuthError on 401/403, RateLimited
    on 429 — the caller retries on the next round-robin pass.
    """
    url = f"{POLL_URL}?taskId={task_id}"
    resp = _http_json("GET", url, api_key)
    data = resp.get("data", {})
    state = str(data.get("state", "")).lower()

    if state == "success":
        result_json_str = data.get("resultJson")
        if not result_json_str:
            raise RuntimeError(
                f"taskId {task_id}: state=success but resultJson is missing.\n"
                f"Full response: {json.dumps(resp)}"
            )
        try:
            result_obj = json.loads(result_json_str)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                f"taskId {task_id}: resultJson is not valid JSON: {exc}") from exc
        urls = result_obj.get("resultUrls", []) or []
        if not urls:
            raise RuntimeError(
                f"taskId {task_id}: resultJson parsed but resultUrls is empty.\n"
                f"Parsed resultJson: {json.dumps(result_obj)}"
            )
        return {"state": "success", "result_url": urls[0]}

    if state in ("fail", "failed", "error", "cancelled"):
        fail_code = data.get("failCode", "unknown")
        fail_msg = data.get("failMsg", "no message")
        raise RuntimeError(
            f"taskId {task_id}: terminal state '{state}'. "
            f"failCode={fail_code} failMsg={fail_msg}"
        )
    return {"state": state, "result_url": None}


def _poll_task(task_id: str, api_key: str) -> str:
    """Legacy serial poll kept for backward callers; new code uses the shared
    round-robin lifecycle (kie_tasks.run + poll_task_once)."""
    for attempt in range(MAX_POLL_PASSES):
        status = poll_task_once(task_id, api_key)
        if status.get("state") == "success":
            return status["result_url"]
        state = status.get("state", "")
        # still waiting
        print(f"  [{attempt+1}/{MAX_POLL_PASSES}] taskId {task_id}: state={state!r}, sleeping {POLL_INTERVAL_S}s...")
        time.sleep(POLL_INTERVAL_S)

    raise RuntimeError(
        f"taskId {task_id}: exceeded {MAX_POLL_PASSES} poll passes still in 'waiting'. "
        "Checkpoint task ID and escalate."
    )


def _download(url: str, dest: Path, api_key: str) -> None:
    """
    Download the KIE result image URL to dest path.
    AUTHENTICATED GET, identical to build_deck.download_image (FIX-4): the result URL
    needs `Authorization: Bearer <key>` plus a browser User-Agent; a plain GET with
    neither returned HTTP 403 in the live run (see tests/test_fix4_authenticated_download.py
    in the role-library presentations scripts, and test_kie_generate_authenticated_download.py
    beside this file). Only http(s) URLs are opened (SSRF / local-file-read guard).
    """
    scheme = (urllib.parse.urlparse(str(url)).scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(
            f"REFUSED: KIE result URL {url!r} has scheme {scheme!r}; only http(s) may be opened.")
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    })
    try:
        with _open_download(req, timeout=180) as resp, open(dest, "wb") as f:
            f.write(resp.read())
    except Exception as exc:
        raise RuntimeError(f"Download failed for {url}: {exc}") from exc


def _guardrail_scan_prompts(slides: list) -> None:
    """
    Guardrail: scan the incoming prompts JSON for any usage of the dead endpoint fragment.
    This catches agents that embed raw HTTP calls in their prompts or pass dead-endpoint URLs
    as input_urls by mistake. The fragment appearing in plain prompt TEXT is not a problem;
    the fragment appearing as a URL value in input_urls is.
    """
    for slide in slides:
        for url in slide.get("input_urls", []):
            if DEAD_ENDPOINT_FRAGMENT in str(url):
                print(
                    f"GUARDRAIL FAIL (slide {slide.get('slide', '?')}): "
                    f"The dead KIE endpoint '{DEAD_ENDPOINT_FRAGMENT}' was found in input_urls. "
                    f"input_urls must contain image reference URLs, not API endpoints. "
                    f"Offending value: {url}",
                    file=sys.stderr,
                )
                sys.exit(2)


# ---------------------------------------------------------------------------
# FIX 18 — front-door nonce gate. kie_generate.py spends real KIE.ai credits, so
# it must be admitted only through presentation-canonical-entry.sh (the canonical
# entry chain), never by blind direct invocation. The nonce blocks blind direct
# calls; it is NOT tamper-proof against a same-user agent (anything running as
# the same OS user can read the exported OC_DECK_ENTRY_NONCE / the 0600
# checkpoint file and replay them), so this is front-door spend discipline, not
# a security boundary. The nonce check is the single source of truth
# (build_deck._verify_entry_nonce).
# ---------------------------------------------------------------------------
def _run_dir_from_renders(renders_dir: Path) -> Optional[Path]:
    """Walk up from renders_dir to the run root (the dir holding working/checkpoints)."""
    for cand in (renders_dir.resolve(), *renders_dir.resolve().parents):
        if (cand / "working" / "checkpoints").is_dir():
            return cand
    return None


def _require_entry_nonce(renders_dir: Path) -> None:
    """Fail closed (exit 2) unless the front-door nonce verifies for this run."""
    try:
        import build_deck as _build_deck
    except ImportError:  # noqa: BLE001 - without build_deck the gate cannot verify
        print(
            "FATAL: kie_generate.py must run beside build_deck.py - the front-door "
            "nonce gate is unavailable. Direct invocation is denied.",
            file=sys.stderr,
        )
        sys.exit(2)
    run_dir = _run_dir_from_renders(renders_dir)
    if run_dir is None or not _build_deck._verify_entry_nonce(run_dir):
        print(
            "FATAL: kie_generate.py must be invoked via "
            "presentation-canonical-entry.sh - the per-run front-door nonce "
            "(OC_DECK_ENTRY_NONCE) is missing or does not match "
            "<run-dir>/working/checkpoints/.canonical-entry-nonce (or the per-phase "
            ".nonce-<id> file). Direct invocation is denied (front-door "
            "enforcement).",
            file=sys.stderr,
        )
        sys.exit(2)


def main():

    if len(sys.argv) != 3:
        print(
            "Usage: python3 scripts/kie_generate.py <prompts.json> <renders_dir>",
            file=sys.stderr,
        )
        sys.exit(2)

    prompts_path = Path(sys.argv[1])
    renders_dir  = Path(sys.argv[2])

    if not prompts_path.exists():
        print(f"FATAL: prompts file not found: {prompts_path}", file=sys.stderr)
        sys.exit(2)

    renders_dir.mkdir(parents=True, exist_ok=True)

    _require_entry_nonce(renders_dir)

    api_key = _load_api_key()
    slides  = json.loads(prompts_path.read_text())

    if not isinstance(slides, list) or not slides:
        print("FATAL: prompts.json must be a non-empty JSON array.", file=sys.stderr)
        sys.exit(2)

    _guardrail_scan_prompts(slides)

    # PRES-032: run every slide through the SHARED resumable lifecycle
    # (kie_tasks.run) — the only submit/poll/download path in this helper.
    # The lifecycle persists each taskId atomically on createTask response
    # (state dir beside renders_dir), resumes known ids on restart with zero
    # duplicate createTask calls, and round-robin polls all due tasks so a
    # ready result downloads + QCs immediately instead of waiting behind a
    # slow sibling. Rate sharing: the lifecycle always holds the KIE
    # 20-submits/10s wave ceiling; governor leases (same acquire/report seam
    # build_deck.py uses) are taken whenever the governor module is importable,
    # because the call below passes governor="auto".
    import kie_tasks as _lifecycle

    _gov = _lifecycle.governor_for(Path(__file__).resolve().parent)

    def _tell(code):
        tell = getattr(_gov, "kie_answer", None)
        if tell is not None:
            tell(code, key=api_key)

    _cap, _window = _kie_limits()
    print(f"\n=== KIE.ai generate — {len(slides)} slides ===")
    print(f"Submit endpoint: {CREATE_URL}")
    print(f"Rate cap: {_cap} per {_window}s, the shared counter every skill uses; first look "
          f"{INITIAL_POLL_WAIT_S}s, then every {POLL_INTERVAL_S}s\n")

    # The lifecycle state lives beside renders_dir (one dir per run/artifact
    # for the CLI; builders pass their own run-scoped dir — see run_kie_tasks).
    state_dir = renders_dir / ".kie-tasks"

    def _model_for_slide(slide: dict):
        try:
            t2i, i2i = _image_models()
        except Exception:  # noqa: BLE001 — catalog failure degrades the pin
            return None
        return i2i if str(slide.get("mode", "i2i")).lower() == "i2i" else t2i

    def _verify_downloaded(tmp_path: Path, slide_name: str) -> dict:
        # Caller's slide dict for aspect/copy context.
        slide = next((s for s in slides
                      if str(s.get("slide")) == str(slide_name)), {})
        extra_dims = None
        readback = {"matched": None, "available": False}
        if prompt_gate is not None and prompt_gate.presentations_gate_enabled():
            exp_ratio, min_w = _expected_ratio_and_minwidth(slide)
            dims = prompt_gate.verify_aspect_ratio(
                tmp_path, expected_ratio=exp_ratio, min_width=min_w,
                slide_id=slide_name)
            readback = prompt_gate.ocr_readback(
                tmp_path, slide.get("copy"), slide_id=slide_name)
            if readback.get("checked") and readback.get("matched") is False:
                raise RuntimeError(
                    f"OCR readback: rendered text does not match approved copy "
                    f"(unreadable/garbled: {readback.get('misses')}). "
                    "Re-render this slide."
                )
            extra_dims = dims
        width = extra_dims["width"] if extra_dims else None
        height = extra_dims["height"] if extra_dims else None
        return {"width": width, "height": height, "ocr": readback}

    lifecycle_tasks = []
    for slide in slides:
        slide_name = str(slide.get("slide", "slide-??"))
        spec = _lifecycle.build_spec(
            prompt=slide.get("prompt", ""),
            mode=slide.get("mode", "i2i"),
            model=_model_for_slide(slide),
            aspect_ratio=slide.get("aspect_ratio", ASPECT_RATIO),
            resolution=slide.get("resolution", RESOLUTION),
            copy=slide.get("copy"),
            input_urls=(slide.get("input_urls", [])
                        if str(slide.get("mode", "i2i")).lower() == "i2i" else []),
        )
        out_path = renders_dir / f"{slide_name}.png"

        def _make_submit(s=slide, out=out_path, name=slide_name):
            def _go():
                _serve_due_looks()
                while True:
                    try:
                        task_id = _submit_slide(s, api_key)
                    except RateLimited:
                        _tell(429)
                        # Back to the FRONT of the shared line for the retry
                        # (spec 02 R18), looking at due tasks while it waits.
                        # The lifecycle already took this attempt's turn, so
                        # this front turn is the retry attempt's own turn.
                        try:
                            lease = _gov.acquire(
                                "kie", n=1, timeout_s=600.0, poll=False,
                                kind="slide", front=True, key=api_key,
                                sleep=_look_and_rest)
                            _gov.release(lease)
                        except TypeError:
                            time.sleep(POLL_INTERVAL_S)
                        continue
                    except AuthError:
                        _tell(401)
                        raise
                    except CreditsOut:
                        _tell(402)
                        raise
                    _tell(200)
                    early_pending[task_id] = {
                        "slide": name, "out_path": out,
                        "next": time.time() + INITIAL_POLL_WAIT_S}
                    return task_id
            return _go

        lifecycle_tasks.append({
            "slide": slide_name,
            "spec": spec,
            "submit": _make_submit(),
            "out_path": out_path,
        })

    def _poll_once(task_id: str) -> dict:
        try:
            return poll_task_once(task_id, api_key)
        except RateLimited:
            _tell(429)
            raise
        except AuthError:
            _tell(401)
            raise
        except CreditsOut:
            _tell(402)
            raise

    # Early looks (spec 02 R19, row U4-AT19): kie_tasks submits every slide
    # before it polls, and its governor waits take no sleeper, so this copy
    # looks at due tasks itself — before each later submit and while a 429
    # retry waits at the front. A ready picture is saved at once; the lifecycle
    # then finds it already on disk and copies it instead of downloading again.
    early_pending: dict = {}   # taskId -> {"slide", "out_path", "next"}
    early_done: set = set()

    def _serve_due_looks() -> None:
        now = time.time()
        for tid, st in list(early_pending.items()):
            if st["next"] > now:
                continue
            try:
                status = _poll_once(tid)
            except Exception:  # noqa: BLE001 — the lifecycle tells/fails it in its own poll pass
                early_pending.pop(tid, None)
                continue
            st["next"] = time.time() + POLL_INTERVAL_S
            if (status or {}).get("state") != "success":
                continue
            tmp_path = st["out_path"].parent / (st["out_path"].name + ".early-part")
            try:
                _download(status.get("result_url"), tmp_path, api_key)
                _verify_downloaded(tmp_path, st["slide"])
                os.replace(str(tmp_path), str(st["out_path"]))
            except Exception:  # noqa: BLE001 — leave the file to the lifecycle pass
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                early_pending.pop(tid, None)
                continue
            early_done.add(st["slide"])
            early_pending.pop(tid, None)

    def _look_and_rest(seconds: float) -> None:
        _serve_due_looks()
        time.sleep(seconds)

    def _download_to(url: str, tmp_path: Path) -> None:
        name = Path(tmp_path).name
        slide_name = name[:-len(".png.part")] if name.endswith(".png.part") else None
        done_path = renders_dir / f"{slide_name}.png" if slide_name else None
        if slide_name in early_done and done_path is not None and done_path.is_file():
            tmp_path.write_bytes(done_path.read_bytes())
            return
        _download(url, tmp_path, api_key)

    try:
        result = _lifecycle.run(
            lifecycle_tasks,
            state_dir=state_dir,
            run_id=str(prompts_path),
            artifact_id="kie-generate",
            poll_once=_poll_once,
            download=_download_to,
            verify=_verify_downloaded,
            out_dir=renders_dir,
            poll_interval_s=float(
                os.environ.get("KIE_ROUND_POLL_S", str(POLL_INTERVAL_S))),
            deadline_s=float(
                os.environ.get("KIE_DEADLINE_S",
                               str(MAX_POLL_PASSES * POLL_INTERVAL_S))),
            governor="auto",
            scripts_dir=Path(__file__).resolve().parent,
            # No local count: the shared KIE counter (via the governor) is the pace.
            submit_wave_cap=0, submit_wave_window_s=0.0,
            # A 429 never fails a slide (spec 02 R18): it is sent again until it goes.
            max_429_streak=float("inf"), max_submit_429_streak=float("inf"),
        )
    except _lifecycle.FatalAuth as exc:
        # FIX-6 preserved: a 401/403 is PERMANENT — abort the run now with one
        # clear diagnosis instead of burning the wave budget. No backoff.
        print(f"FATAL: {exc}", file=sys.stderr)
        print("A 401/403 is a permanent auth failure — no slide can submit. "
              "Fix the KIE_API_KEY / Authorization header, do NOT retry.",
              file=sys.stderr)
        sys.exit(2)

    succeeded = [str(r["slide"]) for r in result["completed"]]
    failed = ([str(r["slide"]) for r in result["failed"]]
              + [str(s.get("slide", "unknown")) for s in slides
                 if str(s.get("slide")) not in
                 {str(r["slide"]) for r in result["completed"]}
                 and str(s.get("slide")) not in
                 {str(r["slide"]) for r in result["failed"]}])

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    print(f"\n=== SUMMARY ===")
    print(f"Succeeded: {len(succeeded)}")
    print(f"Failed:    {len(failed)}")
    for rec in result["completed"]:
        print(f"  OK {rec['slide']} file={rec.get('file')} "
              f"taskId={rec.get('taskId')}")
    for rec in result["failed"]:
        print(f"  FAILED {rec['slide']}: [{rec.get('error_kind')}] "
              f"{rec.get('error')}", file=sys.stderr)
    if failed:
        sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
