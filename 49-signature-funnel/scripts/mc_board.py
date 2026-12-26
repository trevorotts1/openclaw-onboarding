#!/usr/bin/env python3
"""mc_board.py — SHARED, fail-soft mc-route Command Center board card (productized skills).

One canonical helper, dropped byte-for-byte into each productized campaign skill
(49-signature-funnel, 50-email-engine, 53-book-writer, 55-product-bio,
56-sales-page-assets, 57-social-media-in-a-box). It gives every run consistent
Command Center board visibility: it lands ONE Kanban card per run via the generic
mc-route task endpoints and advances that card as the run progresses:

    run begin      -> open card (POST /api/tasks/ingest) + move backlog->in_progress
    per phase      -> card_advance(phase_id, "in_progress", note)   (heartbeat)
    run delivered  -> move ...->review   (NEVER 'done' — see THE BOARD CONTRACT)

THE BOARD CONTRACT (the review-skip root fix, FIX-XC-01a)
  A PRODUCER never posts 'done'. The Command Center lifecycle is
  `in_progress -> review -> done`; only the independent QC sweep (the auto-scorer,
  PASS >= 8.5) may promote a card from `review` to `done`. So the terminal move a
  run makes is to `review` ("certified — awaiting QC promotion"), with the
  deliverable link registered on the card. `card_advance(..., status="done")` is
  hard-blocked here exactly as the sibling board clients (Skill 41's `cc_move_task` among
  them) block it, so no code path can skip the QC column. This mirrors the
  server's own LEGAL_TRANSITIONS map (Skill 48's board client)
  and the Done-Gate in `32-command-center-setup/scripts/move-task.py` (a card must
  pass through `review` before `done`, and only a passing independent sign-off
  promotes it).

It is a direct port of the proven Skill-48 (ad_director board client) and presentations
(build_deck/_board_patch_phase, v17.0.6) pattern, generalized so any skill supplies
its own department / persona / source.

NON-NEGOTIABLE DESIGN RULES (mirrored verbatim from the reference)
  * FAIL-SOFT. A board outage, a missing token, an unreachable URL, an HTTP error,
    a timeout, or any other failure is CAUGHT, LOGGED to stderr, and the run
    CONTINUES. Boarding the run is a convenience, NEVER a gate. Every public
    function returns a value (task_id / bool) and NEVER raises.

  * NO-OP WHEN DISABLED. With no COMMAND_CENTER_URL / MISSION_CONTROL_URL the whole
    module is a clean no-op that writes NOTHING into the run dir — a run on a box
    without a Command Center is byte-for-byte identical to one without this module.

  * RECEIPT-BACKED (only when the board is enabled). The task_id is written into
    <run_dir>/working/checkpoints/mc-board.json so a later advance can recover it
    and repeated opens are idempotent.

  * LEGAL-PATH WALKING. A move to a target status walks the shortest legal path
    from the card's CURRENT status (fetched via GET) over the CC LEGAL_TRANSITIONS
    map, rather than issuing an illegal direct jump — e.g. backlog->in_progress
    ->review. The server is always the final authority; this only avoids obviously
    illegal transitions client-side and keeps board state honest. Verification of
    board state is ALWAYS by querying CC rows (never file mtime — WAL lag).

  * AUTH PARITY with the CC endpoint (same as Skill 48's board client):
      - Authorization: Bearer <CC_API_TOKEN|MC_API_TOKEN>   (global middleware; no-op if unset)
      - x-webhook-signature: HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex (per-route; no-op if unset)
    We sign the EXACT bytes we send, so a configured secret matches byte-for-byte.

  * STDLIB ONLY (urllib) — zero third-party deps. It calls NO LLM and NO delivery
    provider; the Command Center is internal ops infrastructure, contacted best-effort.

Config (env; absent base URL => board disabled, clean no-op):
  COMMAND_CENTER_URL / MISSION_CONTROL_URL   base URL of the Command Center (either name)
  CC_API_TOKEN / MC_API_TOKEN                 long-lived bearer (optional)
  WEBHOOK_SECRET / CC_WEBHOOK_SECRET          HMAC secret (optional)
  CC_BOARD_TIMEOUT                            per-request timeout seconds (default 8)
  CC_STATUS_PATH_TEMPLATE                     status-write path with a literal '{id}'
                                              (default '/api/tasks/{id}'; route parity
                                              with the CC route, e.g. '/api/tasks/{id}/status')
  CC_STATUS_METHOD                            status-write HTTP method (default 'PATCH')
  CC_TASK_PATH_TEMPLATE                       task-read path with a literal '{id}' used to
                                              GET the card's current status (default
                                              '/api/tasks/{id}')

PUBLIC API
  card_open(run_dir, *, slug, title, department, persona="", source="",
            description="", priority="medium", env=None)         -> task_id str | None
  card_advance(run_dir, task_id=None, *, phase_id, status, note="",
               deliverable_url="", env=None)                     -> bool
  begin_run(run_dir, *, slug, title, department, persona="", source="",
            description="", env=None)                             -> task_id str | None  (never raises)
  complete_run(run_dir, task_id=None, *, phase_id="deliver", note="",
               status="review", deliverable_url="", env=None)    -> bool                (never raises)
  block_run(run_dir, task_id=None, *, phase_id="", note="", env=None)
                                                                  -> bool                (never raises)
  report_persona_used(task_id, *, page, voice_persona_id, topic_persona_id, task_persona_id,
                      blend_directive_sha, goal, note="", env=None)
                                                                  -> bool                (never raises)
                                                  copy-stage persona-used report, posted by THIS
                                                  client to the client's own Command Center

  launch_card(run_dir, launch_id, *, offer_name="", env=None)    -> task_id str | None  (never raises)
                                                  CON-21: one card per Black Friday launch (launch mode)

THE BLOCKED STATE (FIX-XC-06)
  Before this helper, a gate failure left a card stranded at `in_progress` forever
  — an invisible failure. `block_run` moves the card to the fail-soft `blocked`
  status (reachable from ANY state in one hop) with the failing phase + AF code as
  the note, so a failed run is VISIBLE on the board. `blocked` is never `done`: a
  fixed re-run may re-open it (blocked -> in_progress) and the independent QC
  scorer still owns the ONLY path to `done` (review -> done).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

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

_DEFAULT_TIMEOUT = 8

# U100 — the producer-reconcile pattern generalized from the B-U13/U27 board-client
# reconcile to this "mc_board six" producer.
# Fixed subdir + filename for the opt-in board-ingest receipt `reconcile`
# sweeps; distinct from the existing `working/checkpoints/mc-board.json`
# per-run receipt above so this is purely additive (see _write_board_ingest_
# receipt's own no-op-when-evidence_root-is-None contract).
_EVIDENCE_ROUTING_SUBDIR = "routing"
_BOARD_INGEST_RECEIPT_FILENAME = "board-ingest-receipt.json"


def _ts() -> str:
    """UTC timestamp, matches the sibling board clients' ``_ts()`` byte-for-byte."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

# Mirror of the CC server's TaskStatus enum + LEGAL_TRANSITIONS map, ported verbatim
# from Skill 48's board client (which reads them from
# src/lib/validation.ts + src/lib/task-lifecycle.ts). Kept here ONLY to walk a
# minimal legal path client-side; the server is always the final authority. The
# producer NEVER targets 'done' (review->done is the QC sweep's job), but 'done'
# stays in the map so a legal walk from a mistakenly-'done' card is still possible.
VALID_STATUSES = ("backlog", "in_progress", "review", "blocked", "done")
_LEGAL = {
    "backlog": {"in_progress", "blocked"},
    "in_progress": {"review", "blocked", "backlog"},
    "review": {"done", "in_progress", "blocked", "backlog"},
    "done": {"backlog"},
    "blocked": {"backlog", "in_progress"},
}

# A producer helper may NEVER move a card here — only the independent QC scorer can
# (review -> done). Hard-blocked in card_advance, identical to Skill 41.
_PRODUCER_FORBIDDEN = ("done",)

# ---------------------------------------------------------------------------
# P2-07 hardening: last-resort department_slug routing. An UNRECOGNIZED
# department_slug (a typo, a regressed hardcoded fake slug like the historical
# "funnels"/"books"/"email" family, or an empty string) must never be sent to
# the Command Center unchanged and never silently dropped — the CC's own
# unrecognized-slug handling is exactly the silent-drop that enabled that fake-
# slug family (v18.0.6-v18.1.1). It re-routes client-side to the general-task
# catch-all instead, so the card is ALWAYS visible somewhere on the board.
#
# This mirrors — does NOT import — the 22 HARDCODED_MANDATORY + 6
# HARDCODED_UNIVERSAL_PRIMARY canonical department ids plus their known variant
# aliases from 23-ai-workforce-blueprint/scripts/department-floor.py:116-158
# (v2.6.1 naming map). mc_board.py stays STDLIB-ONLY / zero-deps and is dropped
# byte-for-byte into skill dirs with no shared relative path to that file, so
# the canonical ids are mirrored here exactly like VALID_STATUSES/_LEGAL mirror
# the CC server's enum above. general-task is always a member of this set — it
# is both a real floor department and the re-route target.
_CANONICAL_MANDATORY_DEPARTMENTS = (
    "marketing", "sales", "billing-finance", "customer-support",
    "web-development", "app-development", "graphics", "video", "audio",
    "research", "communications", "crm", "openclaw-maintenance", "legal",
    "social-media", "paid-advertisement", "personal-assistant",
    "general-task", "project-architecture-office",
    "bugs", "healer", "quality-control",
)
_CANONICAL_UNIVERSAL_PRIMARY_DEPARTMENTS = (
    "presentations", "scheduling-dispatch", "logistics-fulfillment",
    "engineering", "account-management", "podcast",
)
_CANONICAL_VARIANT_ALIASES = {
    "billing-finance": ("finance", "finance-ops", "billing", "finance-billing", "accounting"),
    "customer-support": ("support", "customer-service", "cs", "client-success"),
    "web-development": ("web-dev", "webdev", "website", "web"),
    "app-development": ("app-dev", "appdev", "mobile", "application-development"),
    "legal": ("legal-compliance", "compliance", "legal-ops", "risk-compliance"),
    "graphics": ("graphics-design", "design", "creative", "graphic-design"),
    "openclaw-maintenance": ("openclaw", "maintenance", "ops", "platform-maintenance"),
    "paid-advertisement": ("paid-ads", "paid-advertising", "ads", "advertising", "paid-media"),
    "social-media": ("social", "smm", "social-media-management"),
    "crm": ("crm-ops", "customer-relationship-management"),
    "communications": ("comms", "communication", "pr", "public-relations"),
    "video": ("video-production", "video-content", "video-editing"),
    "audio": ("audio-production", "audio-content", "sound", "podcast"),
}


def _known_department_slugs() -> frozenset:
    known = set(_CANONICAL_MANDATORY_DEPARTMENTS) | set(_CANONICAL_UNIVERSAL_PRIMARY_DEPARTMENTS)
    for aliases in _CANONICAL_VARIANT_ALIASES.values():
        known.update(aliases)
    return frozenset(known)


KNOWN_DEPARTMENT_SLUGS = _known_department_slugs()
GENERAL_TASK_SLUG = "general-task"


def _normalize_department_slug(dep: Optional[str]) -> str:
    return (dep or "").strip().lower()


# ---------------------------------------------------------------------------
# Config — read from the environment; absent base URL => board disabled.
# ---------------------------------------------------------------------------
def board_config(env: Optional[dict] = None) -> Optional[dict]:
    """Resolve board config from the environment. Returns None (board disabled, a
    clean no-op) when neither COMMAND_CENTER_URL nor MISSION_CONTROL_URL is set.
    Never raises."""
    env = env if env is not None else os.environ
    base = (
        env.get("COMMAND_CENTER_URL") or env.get("MISSION_CONTROL_URL") or ""
    ).strip().rstrip("/")
    if not base:
        return None
    try:
        timeout = int(env.get("CC_BOARD_TIMEOUT", "") or _DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = _DEFAULT_TIMEOUT
    status_tmpl = (env.get("CC_STATUS_PATH_TEMPLATE") or "/api/tasks/{id}").strip()
    if "{id}" not in status_tmpl:
        _log(f"CC_STATUS_PATH_TEMPLATE missing '{{id}}' ({status_tmpl!r}); using default '/api/tasks/{{id}}'.")
        status_tmpl = "/api/tasks/{id}"
    task_tmpl = (env.get("CC_TASK_PATH_TEMPLATE") or "/api/tasks/{id}").strip()
    if "{id}" not in task_tmpl:
        _log(f"CC_TASK_PATH_TEMPLATE missing '{{id}}' ({task_tmpl!r}); using default '/api/tasks/{{id}}'.")
        task_tmpl = "/api/tasks/{id}"
    return {
        "base_url": base,
        "token": (env.get("CC_API_TOKEN") or env.get("MC_API_TOKEN") or "").strip(),
        "secret": (env.get("WEBHOOK_SECRET") or env.get("CC_WEBHOOK_SECRET") or "").strip(),
        "timeout": timeout,
        "status_tmpl": status_tmpl,
        "status_method": (env.get("CC_STATUS_METHOD") or "PATCH").strip().upper() or "PATCH",
        "task_tmpl": task_tmpl,
    }


def _log(msg: str) -> None:
    """Single, greppable degrade line. Board failures are logged, not silent,
    and never fatal."""
    print(f"[mc_board] {msg}", file=sys.stderr, flush=True)


def _sign(secret: str, raw_body: bytes) -> Optional[str]:
    """x-webhook-signature = HMAC-SHA256(WEBHOOK_SECRET, rawBody) hex — byte-for-
    byte parity with the route handler. None when no secret (endpoint no-ops too)."""
    if not secret:
        return None
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _cc_host_header(url):
    """{"Host": <public host>} for a loopback Command Center call on a box whose
    tenant registry has no loopback entry (else the call gets 403
    unverified_tenant_registration), or {}. Uses shared-utils/cc_loopback_host.py;
    when that is not found, no Host is sent (the old behaviour). Never raises."""
    fn = getattr(_cc_host_header, "_fn", None)
    if fn is None:
        fn = lambda _url: {}  # noqa: E731
        import importlib.util, os, pathlib
        roots = [*pathlib.Path(__file__).resolve().parents,
                 pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
        for helper in (r / "shared-utils" / "cc_loopback_host.py" for r in roots):
            if helper.is_file():
                try:
                    spec = importlib.util.spec_from_file_location("cc_loopback_host", helper)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    fn = mod.host_header_for
                except Exception:
                    pass
                break
        _cc_host_header._fn = fn
    try:
        return fn(url)
    except Exception:
        return {}


def _request(method: str, url: str, payload: Optional[dict], cfg: dict):
    """One signed JSON request. Returns (status_code, parsed_json_or_None). Raises
    only urllib/OS errors, which the public callers catch (fail-soft). A None
    payload issues a bodyless request (GET) signed over empty bytes."""
    raw_body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if cfg["token"]:
        headers["Authorization"] = f"Bearer {cfg['token']}"
    sig = _sign(cfg["secret"], raw_body)
    if sig is not None:
        headers["x-webhook-signature"] = sig
    data = raw_body if payload is not None else None
    headers.update(_cc_host_header(url))
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _open_keyed(req, timeout=cfg["timeout"]) as resp:
            body = resp.read().decode("utf-8", "replace")
            status = resp.getcode()
    except urllib.error.HTTPError as exc:  # 4xx/5xx — read the body for context
        body = exc.read().decode("utf-8", "replace") if exc.fp else ""
        status = exc.code
    try:
        parsed = json.loads(body) if body else None
    except json.JSONDecodeError:
        parsed = None
    return status, parsed


# ---------------------------------------------------------------------------
# Legal-transition walking (ported from the Skill 48 board client's _legal_path). The server owns
# the final say; this only avoids obviously-illegal client-side direct jumps.
# ---------------------------------------------------------------------------
def _legal_path(src: str, dst: str) -> Optional[List[str]]:
    """Shortest legal status path src..dst (inclusive of dst, excluding src) over
    the CC LEGAL_TRANSITIONS map. [] when src == dst (a no-op). None when
    unreachable. 'blocked' is reachable from any state in one hop."""
    if src == dst:
        return []
    if dst == "blocked":
        return ["blocked"]
    q = deque([(src, [])])
    seen = {src}
    while q:
        node, path = q.popleft()
        for nxt in sorted(_LEGAL.get(node, ())):  # sorted => deterministic path
            if nxt in seen:
                continue
            npath = path + [nxt]
            if nxt == dst:
                return npath
            seen.add(nxt)
            q.append((nxt, npath))
    return None


# ---------------------------------------------------------------------------
# Receipt — atomic read / merge under <run_dir>/working/checkpoints/mc-board.json.
# Only written when the board is ENABLED (a disabled run touches nothing).
# ---------------------------------------------------------------------------
def _receipt_path(run_dir) -> Path:
    return Path(run_dir) / "working" / "checkpoints" / "mc-board.json"


def _read_receipt(run_dir) -> dict:
    p = _receipt_path(run_dir)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _merge_receipt(run_dir, updates: dict) -> bool:
    """Merge `updates` into the receipt atomically. Never raises."""
    p = _receipt_path(run_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        receipt = _read_receipt(run_dir)
        receipt.update(updates)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(receipt, indent=2))
        os.replace(tmp, p)
        return True
    except OSError as exc:
        _log(f"receipt write failed ({exc}).")
        return False


def _write_board_ingest_receipt(
    evidence_root: Optional[str],
    *,
    mc_url_set: bool,
    ok: bool,
    task_id: Optional[str],
    department_slug: Optional[str] = None,
    source: Optional[str] = None,
    reason: str = "",
) -> None:
    """U100 — the producer-reconcile pattern generalized from B-U13/U27's
    ``_write_board_ingest_receipt``.
    Persists ONE receipt per ``card_open()`` call recording whether the board
    was even configured and whether the card landed, so ``mc_board.py
    reconcile`` can later distinguish "no card because nothing to build" from
    "no card because the board was unreachable/unconfigured and the build
    silently continued unregistered".

    Best-effort / fail-soft: ``evidence_root=None`` (the default — every
    EXISTING caller of ``card_open``/``begin_run`` is unaffected, matching the
    module's own NO-OP-WHEN-DISABLED contract) is a clean no-op; any OSError
    writing the receipt is swallowed. NEVER raises; NEVER changes
    ``card_open()``'s return value."""
    if not evidence_root:
        return
    try:
        receipt_dir = os.path.join(evidence_root, _EVIDENCE_ROUTING_SUBDIR)
        os.makedirs(receipt_dir, exist_ok=True)
        record = {
            "attempted_at": _ts(),
            "mc_url_set": bool(mc_url_set),
            "ok": bool(ok),
            "task_id": task_id,
            "department_slug": department_slug,
            "source": source,
            "reason": reason,
        }
        final_path = os.path.join(receipt_dir, _BOARD_INGEST_RECEIPT_FILENAME)
        tmp_path = final_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
        os.replace(tmp_path, final_path)
    except OSError:
        pass  # receipt is best-effort; card_open()'s return value is unaffected


# ---------------------------------------------------------------------------
# CREATE — POST /api/tasks/ingest (idempotent on idempotency_key server-side).
# ---------------------------------------------------------------------------
def card_open(
    run_dir,
    *,
    slug: str,
    title: str,
    department: str,
    persona: str = "",
    source: str = "",
    description: str = "",
    priority: str = "medium",
    env: Optional[dict] = None,
    evidence_root: Optional[str] = None,
) -> Optional[str]:
    """Open (or idempotently re-fetch) this run's board card. Returns the task_id
    string on success, else None. FAIL-SOFT — a None return never blocks the run.

    A disabled board (no COMMAND_CENTER_URL/MISSION_CONTROL_URL) is a clean no-op
    that writes NOTHING. When enabled, the task_id is stamped into the receipt so a
    later advance can recover it and a re-open reuses it (no duplicate card).

    ``evidence_root`` (U100, opt-in, default None): when a caller passes a
    per-run evidence directory, ONE board-ingest receipt is ALSO written there
    (``<evidence_root>/routing/board-ingest-receipt.json``) recording whether
    the board was even configured and whether the card landed — the run-
    evidence ledger ``mc_board.py reconcile`` sweeps. Every EXISTING caller
    (evidence_root=None) is completely unaffected — this preserves the
    module's own NO-OP-WHEN-DISABLED / byte-for-byte-identical contract."""
    if run_dir is None:
        return None
    cfg = board_config(env)
    if cfg is None:
        _log("COMMAND_CENTER_URL/MISSION_CONTROL_URL unset — board disabled (no-op); run continues.")
        _write_board_ingest_receipt(
            evidence_root, mc_url_set=False, ok=False, task_id=None,
            department_slug=department, source=source or "productized-skill",
            reason="COMMAND_CENTER_URL/MISSION_CONTROL_URL unset",
        )
        return None

    # Idempotent: reuse a task_id already recorded for this run dir.
    existing = _read_receipt(run_dir).get("mc_task_id")
    if existing:
        return str(existing)

    # Mark the attempt (receipt-backed) BEFORE the network call.
    _merge_receipt(run_dir, {"mc_register_attempted": True, "slug": slug})

    # P2-07: last-resort department_slug hardening. An UNRECOGNIZED slug (typo,
    # regressed hardcoded fake slug, or empty string) is NEVER sent through
    # unchanged and NEVER silently dropped — log loudly and re-route to the
    # general-task catch-all, annotating the card with the original bad slug.
    original_bad_slug: Optional[str] = None
    department_slug = department
    if _normalize_department_slug(department) not in KNOWN_DEPARTMENT_SLUGS:
        original_bad_slug = department
        _log(
            f"UNRECOGNIZED department_slug {department!r} for slug={slug!r} — "
            f"re-routing card to '{GENERAL_TASK_SLUG}' (never silently dropped; "
            f"this is the last-resort catch-all)."
        )
        department_slug = GENERAL_TASK_SLUG
        _merge_receipt(run_dir, {
            "department_slug_rerouted": True,
            "original_department_slug": original_bad_slug,
        })

    source_ref = slug or source or "run"
    idem_input = f"{source_ref}{title}".encode("utf-8")
    idempotency_key = hashlib.sha256(idem_input).hexdigest()

    base_description = description or title
    if original_bad_slug is not None:
        base_description = (
            f"[AUTO-REROUTED — unrecognized department_slug {original_bad_slug!r} -> "
            f"'{GENERAL_TASK_SLUG}'] {base_description}"
        )

    payload: dict = {
        "title": title,
        "description": base_description,
        "priority": priority,
        "source": source or "productized-skill",
        "source_ref": source_ref,
        "department_slug": department_slug,
        "external_session_id": source_ref,
        "idempotency_key": idempotency_key,
    }
    if persona:
        payload["persona"] = persona

    url = f"{cfg['base_url']}/api/tasks/ingest"
    try:
        status, body = _request("POST", url, payload, cfg)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _log(f"ingest POST failed ({type(exc).__name__}: {exc}); run continues ungrouped.")
        _write_board_ingest_receipt(
            evidence_root, mc_url_set=True, ok=False, task_id=None,
            department_slug=department_slug, source=source or "productized-skill",
            reason=f"{type(exc).__name__}: {exc}",
        )
        return None

    if status in (200, 201) and isinstance(body, dict) and body.get("task_id"):
        task_id = str(body["task_id"])
        deduped = body.get("deduped", False)
        _log(f"card {'deduped (reused)' if deduped else 'created'}: task_id={task_id} slug={slug}")
        _merge_receipt(run_dir, {"mc_task_id": task_id})
        _write_board_ingest_receipt(
            evidence_root, mc_url_set=True, ok=True, task_id=task_id,
            department_slug=department_slug, source=source or "productized-skill",
            reason="deduped" if deduped else "created",
        )
        return task_id

    _log(f"ingest POST non-OK (HTTP {status}): {body}; run continues ungrouped.")
    _write_board_ingest_receipt(
        evidence_root, mc_url_set=True, ok=False, task_id=None,
        department_slug=department_slug, source=source or "productized-skill",
        reason=f"HTTP {status}: {body}",
    )
    return None


# ---------------------------------------------------------------------------
# Current status — GET the card and read its status (rows, not mtime). None when
# the board is unreachable or the card/status is absent.
# ---------------------------------------------------------------------------
def _current_status(tid: str, cfg: dict) -> Optional[str]:
    """GET the task and return its current board status, or None when the board is
    unreachable or the status is absent. Tolerant of a few common response shapes
    ({status}, {task:{status}}, {task:{...}})."""
    url = f"{cfg['base_url']}{cfg['task_tmpl'].format(id=tid)}"
    try:
        st, body = _request("GET", url, None, cfg)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _log(f"status GET failed for task {tid} ({type(exc).__name__}: {exc}).")
        return None
    if st != 200 or not isinstance(body, dict):
        return None
    cur = body.get("status")
    if not cur and isinstance(body.get("task"), dict):
        cur = body["task"].get("status")
    cur = (cur or "").strip().lower()
    return cur or None


# ---------------------------------------------------------------------------
# ADVANCE — move the card to (phase_id, status), walking the legal path.
# ---------------------------------------------------------------------------
def _move_once(tid: str, phase_id: str, status: str, cfg: dict,
               note: str = "", deliverable_url: str = "") -> bool:
    """Issue ONE status write honoring CC_STATUS_PATH_TEMPLATE / CC_STATUS_METHOD.
    Returns True on HTTP 200-2xx, else False. Never raises past urllib/OS."""
    payload: dict = {"phase_id": phase_id, "status": status}
    if note:
        payload["note"] = note
    if deliverable_url:
        payload["deliverable_url"] = deliverable_url
    url = f"{cfg['base_url']}{cfg['status_tmpl'].format(id=tid)}"
    try:
        st, body = _request(cfg["status_method"], url, payload, cfg)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _log(f"advance {phase_id}->{status} failed ({type(exc).__name__}: {exc}).")
        return False
    if 200 <= st < 300:
        _log(f"advance {phase_id}->{status} OK (task_id={tid}).")
        return True
    _log(f"advance {phase_id}->{status} non-OK (HTTP {st}): {body}.")
    return False


def card_advance(
    run_dir,
    task_id: Optional[str] = None,
    *,
    phase_id: str,
    status: str,
    note: str = "",
    deliverable_url: str = "",
    env: Optional[dict] = None,
) -> bool:
    """Advance this run's card to (phase_id, status), walking the shortest LEGAL
    path from its current status. FAIL-SOFT: returns False (never raises) on any
    board problem; the run is never blocked. task_id is recovered from the receipt
    when not supplied. Disabled board => no-op False.

    THE BOARD CONTRACT: a producer may never target 'done'. review->done is owned
    exclusively by the independent QC scorer, so status='done' is HARD-BLOCKED here
    (identical to Skill 41 cc_move_task)."""
    cfg = board_config(env)
    if cfg is None:
        return False

    target = (status or "").strip().lower()
    if target not in VALID_STATUSES:
        _log(f"advance refused — invalid target status {status!r} "
             f"(allowed: {', '.join(VALID_STATUSES)}).")
        return False
    if target in _PRODUCER_FORBIDDEN:
        _log("advance BLOCKED — a producer must never post 'done' directly. The ONLY "
             "valid path to 'done' is review -> done via the independent QC scorer "
             "(PASS >= 8.5). Post 'review' and let the QC sweep promote the card.")
        return False

    tid = task_id or _read_receipt(run_dir).get("mc_task_id")
    if not tid:
        _log(f"advance {phase_id}->{target} skipped — no task_id (card never opened).")
        return False
    tid = str(tid)

    current = _current_status(tid, cfg)
    if current is None:
        # Card status unknown (board unreachable / card missing): attempt a single
        # direct move and let the server reject an illegal jump (fail-soft).
        return _move_once(tid, phase_id, target, cfg, note=note, deliverable_url=deliverable_url)
    if current == target:
        _log(f"advance {phase_id}->{target} no-op (card already at {target}).")
        return True
    path = _legal_path(current, target)
    if path is None:
        _log(f"no legal path {current}->{target} for task {tid}; skipping (server owns the truth).")
        return False
    ok = True
    for i, step in enumerate(path):
        last = i == len(path) - 1
        ok = _move_once(
            tid, phase_id, step, cfg,
            note=note if last else f"auto-step toward {target}",
            deliverable_url=deliverable_url if last else "",
        )
        if not ok:
            break
    return ok


# ---------------------------------------------------------------------------
# Convenience wrappers — the ONE-LINE seam each orchestrator wires in. These are
# GUARANTEED non-raising (belt-and-suspenders on top of the fail-soft internals),
# so a caller can invoke them without its own try/except and still never crash.
# ---------------------------------------------------------------------------
def begin_run(
    run_dir,
    *,
    slug: str,
    title: str,
    department: str,
    persona: str = "",
    source: str = "",
    description: str = "",
    env: Optional[dict] = None,
    evidence_root: Optional[str] = None,
) -> Optional[str]:
    """Open the run's card and move it to in_progress. Returns the task_id or None.
    Never raises — the board is a view, never a gate.

    ``evidence_root`` (U100, opt-in, default None): forwarded to ``card_open``
    — see its docstring."""
    try:
        tid = card_open(
            run_dir, slug=slug, title=title, department=department,
            persona=persona, source=source, description=description, env=env,
            evidence_root=evidence_root,
        )
        if tid:
            note = "run started"
            reroute = _read_receipt(run_dir).get("original_department_slug")
            if reroute:
                note = (
                    f"run started (auto-rerouted from unrecognized department_slug "
                    f"{reroute!r} to '{GENERAL_TASK_SLUG}')"
                )
            card_advance(run_dir, tid, phase_id="run", status="in_progress",
                         note=note, env=env)
        return tid
    except Exception as exc:  # noqa: BLE001 — board hookup must NEVER break the run.
        _log(f"begin_run best-effort skip ({type(exc).__name__}: {exc}).")
        return None


def complete_run(run_dir, task_id: Optional[str] = None, *, phase_id: str = "deliver",
                 note: str = "", status: str = "review", deliverable_url: str = "",
                 env: Optional[dict] = None) -> bool:
    """Move the run's card to its TERMINAL producer status — `review` by default,
    NEVER `done`. review->done is owned exclusively by the independent QC scorer
    (PASS >= 8.5); a producer that posted `done` here would skip the QC column,
    which is THE board bug this helper exists to prevent. The deliverable link, when
    supplied, is registered on the card. Recovers the task_id from the receipt when
    not supplied. Never raises — the board is a view, never a gate."""
    try:
        target = (status or "review").strip().lower() or "review"
        if target in _PRODUCER_FORBIDDEN:
            _log("complete_run refused 'done' — the terminal producer status is 'review'; "
                 "the QC scorer owns review -> done. Falling back to 'review'.")
            target = "review"
        default_note = "certified — awaiting QC promotion"
        return card_advance(run_dir, task_id, phase_id=phase_id, status=target,
                            note=note or default_note, deliverable_url=deliverable_url,
                            env=env)
    except Exception as exc:  # noqa: BLE001
        _log(f"complete_run best-effort skip ({type(exc).__name__}: {exc}).")
        return False


def block_run(run_dir, task_id: Optional[str] = None, *, phase_id: str = "",
              note: str = "", env: Optional[dict] = None) -> bool:
    """Move the run's card to the fail-soft dead-end `blocked` status when a gate
    FAILS, so a blocked run is VISIBLE on the board instead of stranding forever at
    `in_progress` (FIX-XC-06: gate failures used to leave invisible, permanently-
    in_progress cards). The failing phase + AF code (passed as `note`) are recorded
    on the card.

    `blocked` is reachable from ANY status in one hop (see _legal_path) and is NEVER
    `done`: a producer may re-open it (blocked -> in_progress) on a fixed re-run, and
    the independent QC scorer still owns the ONLY path to `done` (review -> done).
    Recovers the task_id from the receipt when not supplied. Never raises — the board
    is a view, never a gate, so a board outage can never change the run's exit code."""
    try:
        detail = (note or "").strip()
        if phase_id:
            prefix = "BLOCKED at %s (gate failed)" % phase_id
            detail = ("%s — %s" % (prefix, detail)) if detail else prefix
        elif not detail:
            detail = "run BLOCKED (a gate failed)"
        return card_advance(run_dir, task_id, phase_id=phase_id or "blocked",
                            status="blocked", note=detail, env=env)
    except Exception as exc:  # noqa: BLE001 — board hookup must NEVER break the run.
        _log(f"block_run best-effort skip ({type(exc).__name__}: {exc}).")
        return False


def launch_card(run_dir, launch_id: str, *, offer_name: str = "",
                env: Optional[dict] = None) -> Optional[str]:
    """CON-21: land ONE board card for a Black Friday launch (launch mode) so the
    launch is visible in the Command Center. Idempotent per run_dir (the receipt
    reuses the card) and per launch_id (stable idempotency key). Opens the card
    and moves it to in_progress; later steps advance it with ``card_advance`` and
    the terminal move is ``complete_run`` (review, never done). Fail-soft: returns
    the task_id or None and never raises, so a CC outage never fails a launch."""
    try:
        launch_id = str(launch_id or "").strip()
        if not launch_id:
            return None
        title = "Launch: %s" % (offer_name.strip() or launch_id)
        return begin_run(
            run_dir, slug="launch-%s" % launch_id, title=title, department="marketing",
            source="signature-funnel-launch",
            description="Black Friday launch %s (Skill 49 launch mode)" % launch_id,
            env=env,
        )
    except Exception as exc:  # noqa: BLE001 — board hookup must NEVER break the launch.
        _log(f"launch_card best-effort skip ({type(exc).__name__}: {exc}).")
        return None


def report_persona_used(
    task_id: str,
    *,
    page: Optional[str] = None,
    voice_persona_id: Optional[str] = None,
    topic_persona_id: Optional[str] = None,
    task_persona_id: Optional[str] = None,
    blend_directive_sha: Optional[str] = None,
    goal: Optional[str] = None,
    note: str = "",
    env: Optional[dict] = None,
) -> bool:
    """Report the personas the copy step ACTUALLY wrote with, onto the card (declared-vs-used, never
    silent). Posts ONE ``updated`` activity to this client's own Command Center
    (``/api/tasks/{id}/activities``, bearer only) whose metadata is exactly
    ``{kind: 'persona_used', page, voice_persona_id, topic_persona_id, task_persona_id,
    blend_directive_sha, goal}``; omitted keys are never sent. The voice persona is REQUIRED (nothing to
    compare without it). Skill 49's own board client: the copy seam does not borrow another skill's.

    Best-effort: a missing task_id or voice persona, a disabled board, an HTTP error or a timeout all
    return False; this never raises and never blocks the copy step it rides on."""
    try:
        tid = (task_id or "").strip()
        vpid = (voice_persona_id or "").strip()
        if not tid or not vpid:
            _log("report_persona_used skipped — empty task_id or voice_persona_id.")
            return False
        cfg = board_config(env)
        if cfg is None:
            _log("COMMAND_CENTER_URL/MISSION_CONTROL_URL unset — board disabled; persona report not posted.")
            return False
        page_label = (page or "").strip()
        message = f"Persona used: {page_label or 'page'} -> {vpid}"
        if (note or "").strip():
            message += f" — {note.strip()}"
        metadata: dict = {"kind": "persona_used", "voice_persona_id": vpid}
        for key, value in (("page", page_label), ("topic_persona_id", topic_persona_id),
                           ("task_persona_id", task_persona_id), ("blend_directive_sha", blend_directive_sha),
                           ("goal", goal)):
            if (value or "").strip():
                metadata[key] = value.strip()
        payload = {"activity_type": "updated", "message": message, "metadata": metadata}
        # the activities route is bearer-authenticated: no HMAC body signature is sent
        status, body = _request("POST", f"{cfg['base_url']}/api/tasks/{tid}/activities", payload,
                                dict(cfg, secret=""))
        if 200 <= status < 300:
            _log(f"persona_used posted for task {tid} (HTTP {status}).")
            return True
        _log(f"persona_used non-OK (HTTP {status}): {body}; copy continues.")
        return False
    except Exception as exc:  # noqa: BLE001 — board hookup must NEVER break the copy step.
        _log(f"report_persona_used best-effort skip ({type(exc).__name__}: {exc}).")
        return False


# ---------------------------------------------------------------------------
# RECONCILE (U100) — the producer-reconcile pattern generalized from B-U13/U27
# to this "mc_board six" producer. Sweeps every run-evidence root a caller has
# opted into (evidence_root= passed to card_open/begin_run) and reports
# clean/drift/unwired per run. Read-only, non-gating, fail-soft, idempotent —
# safe to run repeatedly (a health-probe cron tick or ad hoc from the CLI).
# ---------------------------------------------------------------------------
def resolve_state_dir(env: Optional[dict] = None) -> str:
    """Resolve the run-evidence root to sweep for `reconcile` (U100 — cloned
    from the B-U13/U27 `resolve_evidence_base()`). Resolution order:
      1. ``MC_BOARD_EVIDENCE_BASE_DIR`` env override (explicit, highest
         precedence).
      2. ``$HOME/.openclaw/data/<skill-dir-name>/runs`` — the productized-
         skill runs-root convention (mirrors Skill 35's own
         ``$HOME/.openclaw/data/skill-35/runs/<run-id>``). ``<skill-dir-name>``
         is derived from this file's own containing directory (e.g.
         ``49-signature-funnel``) so this module stays byte-for-byte identical
         across every skill that vendors it.
      3. ``""`` — no resolvable base (CI / a bare checkout with no HOME);
         callers treat this as "not applicable", never as an error.

    Never raises; never touches the network."""
    env = env if env is not None else os.environ
    explicit = (env.get("MC_BOARD_EVIDENCE_BASE_DIR") or "").strip()
    if explicit:
        return explicit
    home = (env.get("HOME") or "").strip()
    if not home:
        return ""
    try:
        skill_dir_name = Path(__file__).resolve().parents[1].name
    except (IndexError, OSError):
        skill_dir_name = "unknown-skill"
    return os.path.join(home, ".openclaw", "data", skill_dir_name, "runs")


def list_evidence_runs(base_dir: str) -> List[str]:
    """Every immediate subdirectory of ``base_dir`` — the run-evidence ledger
    roots `reconcile` sweeps (each one is an ``evidence_root`` a caller may
    have passed to ``card_open``/``begin_run``). Read-only; never raises (an
    unreadable base_dir yields an empty list, never an exception)."""
    runs: List[str] = []
    try:
        if not base_dir or not os.path.isdir(base_dir):
            return runs
        for name in sorted(os.listdir(base_dir)):
            run_dir = os.path.join(base_dir, name)
            if os.path.isdir(run_dir):
                runs.append(run_dir)
    except OSError:
        return runs
    return runs


def _read_board_ingest_receipt(run_dir: str) -> Optional[dict]:
    path = os.path.join(run_dir, _EVIDENCE_ROUTING_SUBDIR, _BOARD_INGEST_RECEIPT_FILENAME)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


@dataclass
class ReconcileReport:
    base_dir: str
    applicable: bool = True
    total_runs: int = 0
    clean: list = field(default_factory=list)       # run ids: receipt present + landed OK
    drift: list = field(default_factory=list)        # [{run, reason}]
    unwired: list = field(default_factory=list)       # run ids: no board-ingest receipt

    def all_clean(self) -> bool:
        return not self.drift

    def as_dict(self) -> dict:
        return {
            "base_dir": self.base_dir,
            "applicable": self.applicable,
            "total_runs": self.total_runs,
            "clean": self.clean,
            "drift": self.drift,
            "unwired": self.unwired,
            "all_clean": self.all_clean(),
        }


def reconcile(base_dir: Optional[str] = None, *, env: Optional[dict] = None) -> ReconcileReport:
    """Run ONE reconciliation pass (U100 — the producer-reconcile pattern
    generalized from B-U13/U27 to this productized-skill's mc_board.py).

    Never raises; never mutates anything; never blocks a build — this is a
    read-only diagnostic sweep, safe to run repeatedly (idempotent) in the
    daily maintenance window or ad hoc from the CLI."""
    resolved = (base_dir or "").strip() or resolve_state_dir(env)
    report = ReconcileReport(base_dir=resolved)

    if not resolved or not os.path.isdir(resolved):
        report.applicable = False
        return report

    for run_dir in list_evidence_runs(resolved):
        run_id = os.path.basename(run_dir)
        receipt = _read_board_ingest_receipt(run_dir)

        if receipt is None:
            # No board-ingest receipt: either a caller that has not threaded
            # evidence_root= through to card_open()/begin_run() yet, or a run
            # this producer never tried to board at all. Informational only —
            # never counted as drift (mirrors B-U13's module note).
            report.unwired.append(run_id)
            continue

        report.total_runs += 1

        if not receipt.get("mc_url_set"):
            report.drift.append({
                "run": run_id,
                "reason": "COMMAND_CENTER_URL/MISSION_CONTROL_URL unset at "
                          "ingest — card never landed",
            })
            continue

        if not receipt.get("ok") or not receipt.get("task_id"):
            report.drift.append({
                "run": run_id,
                "reason": f"board configured but ingest failed: {receipt.get('reason', 'unknown')}",
            })
            continue

        report.clean.append(run_id)

    return report


def _reconcile_cli(argv: Optional[list] = None) -> int:
    """``mc_board.py reconcile [--base-dir DIR] [--json]`` (U100, cloned from
    the B-U13/U27 board-client CLI form). ALWAYS exits 0 — this is a non-gating,
    fail-soft, read-only sweep. The verdict lives in the printed report's
    ``all_clean`` / ``drift`` fields for the caller (operator, cron, or the
    Command Center's health probe) to read — never in the process exit code.
    """
    import argparse

    p = argparse.ArgumentParser(
        prog="mc_board.py reconcile",
        description="U100 — sweep this producer's run-evidence roots for "
                     "board-ingest drift (non-gating; never flips a box red).",
    )
    p.add_argument("--base-dir", default="",
                    help="Run-evidence root to sweep (default: "
                         "MC_BOARD_EVIDENCE_BASE_DIR env, else "
                         "$HOME/.openclaw/data/<skill-dir>/runs).")
    p.add_argument("--json", action="store_true", help="Print the report as JSON.")
    args = p.parse_args(argv)

    report = reconcile(args.base_dir or None)
    d = report.as_dict()

    if args.json:
        print(json.dumps(d, indent=2))
    else:
        print(f"Base dir: {d['base_dir']} (applicable={d['applicable']})")
        print(f"Total runs (with a board-ingest receipt): {d['total_runs']}")
        print(f"  Clean:   {len(d['clean'])} {d['clean']}")
        print(f"  Drift:   {len(d['drift'])} {d['drift']}")
        print(f"  Unwired: {len(d['unwired'])} {d['unwired']}")
        print("RESULT:", "CLEAN" if d["all_clean"] else "ATTENTION NEEDED (non-gating)")

    return 0  # non-gating — always exit 0, per B-U13/U27


if __name__ == "__main__":
    # U100 — literal ``mc_board.py reconcile [--base-dir DIR] [--json]``
    # subcommand (cloned from the B-U13/U27 board-client CLI form). This module
    # previously had no CLI entrypoint at all (library-only, imported by each
    # producer's orchestrator) — reconcile is purely additive.
    if len(sys.argv) > 1 and sys.argv[1] == "reconcile":
        sys.exit(_reconcile_cli(sys.argv[2:]))
