#!/usr/bin/env python3
"""Box-side bridge: pick a finished intake up from the app, write the run-dir
record, and trigger the presentation department (kanban card).

This is the SUBMIT-TRIGGER. When a client finishes the Presentation Interview
app, the app (or the Worker /api/intake sink) has the assembled intake record.
This bridge:

  ingest  -> pull the finished intake from the Worker (/api/intake or the
             session answer stream), write working/copy/intake.json +
             working/interview/intake_ledger.json via intake_writer.py, then
             call cc_board.ingest_deck_task() to open the Command Center kanban
             card (department_slug=presentations) — the presentation department
             start. No shortcuts: the deck can only build through
             presentation-canonical-entry.sh's governed gates.

PRES-008 — DURABLE SUBMISSION STATES, NOT A BOOLEAN LEDGER
----------------------------------------------------------
The old bridge declared a submission "processed" (a bare session id appended
to the poll ledger) whenever cmd_ingest returned 0 — and cmd_ingest returned 0
when the CC card existed EVEN WHEN the engine dispatch had been refused, and
when the worker's /api/dept-start answered 202 deferred. A submission the
engine never launched was excluded from every later poll: the deck stalled
with a card and no builder, and the bridge had lost the retry.

The bridge now drives every submission through launch_ledger.py's durable
per-submission state document (working/checkpoints/intake_submission_state.json
inside the run dir, atomic write, crash-safe):

    staged -> board_registered -> launch_pending -> launching
           -> worker_acknowledged           (handoff COMPLETE)
    failed_retryable  (an attempt failed; bounded backoff re-arms)
    blocked_actionable (permanent refusal / exhausted budget; remediation
                        recorded; other sessions keep progressing)

  - Handoff completes ONLY on a persisted current execution id PLUS a live
    worker-start acknowledgement (a held launch lease alone is NOT completion;
    a 202 deferred is NOT success; a bare rc 0 is NOT success).
  - The board task id and run binding persist through launch retries; the
    bridge never re-registers a card that exists (no duplicate cards).
  - A live existing worker's acknowledgement is an IDEMPOTENT success: resume
    discovers the running engine, acks the current execution, and starts no
    second executor.
  - Refusals/deferrals retry with bounded exponential backoff; CEO/operator
    notification thresholds fire once per threshold.
  - Completed intake records and checkpoints are never overwritten by a
    retry: the run-dir record is written exactly once, in `staged`.
  - A crash inside `launching` (between dispatch and ledger write) is
    recoverable: the next tick finds the live worker by its recorded pid,
    acks, and completes — one active execution per run, ownership recoverable
    (launch_ledger's claim TTL takes over a crashed poller's claim).

HOW OFTEN THE BOX ASKS "ANYTHING NEW?"
--------------------------------------
Every 5 seconds while an interview is open for this box, every 60 seconds the
rest of the time. `new` and `resume` start one background `watch` that does
this; `poll` starts it too when it finds an open interview. An interview counts
as open until 30 minutes after its last answer. Only one poll runs at a time per
box, worker and tenant, and the newest watch replaces the one before it. To stop
the watch, delete its `.watch` file (see _box_state); it ends within a few
seconds.

It mirrors the canonical intake-miniapp bridge (intake_bridge.py) for the
hosted-session path, and adds the /api/dept-start hand-off for the static-app
path. Stdlib only (urllib) — nothing to install on a box.

No secrets are printed. The box→worker admin token is read from env
INTAKE_ADMIN_TOKEN (never from argv, never logged).
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import hashlib
import importlib
import hmac
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import time as _time_real
import urllib.error
import urllib.parse
import urllib.request
import uuid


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



HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:  # the durable submission-state machine sits next to this bridge
    import launch_ledger as _ll
except ImportError:  # pragma: no cover — a broken tree must name itself
    _ll = None

sys.path.insert(0, str(HERE.parent))

try:
    import intake_writer
except ImportError:
    # Allow running from a checkout where intake_writer.py sits next to us.
    import importlib.util  # noqa: F401
    intake_writer = None


def _load_by_file(mod_name: str, file_name: str) -> object | None:
    """Locate a sanctioned scripts/ sibling module (cc_board.py,
    operator_requester.py, ...) by file path across the candidate roots this
    bridge can run from -- a checkout, a deployed box, or PRESENTATIONS_SCRIPTS
    override. Same technique for every such module so all of them resolve the
    SAME box/checkout, never a mix."""
    for root in (
        pathlib.Path(os.environ.get("PRESENTATIONS_SCRIPTS", "")) if os.environ.get("PRESENTATIONS_SCRIPTS") else HERE.parent,
        HERE.parent.parent / "scripts",
        pathlib.Path.home() / ".openclaw" / "workspace" / "departments" / "Presentations" / "scripts",
    ):
        cand = root / file_name
        if cand.is_file():
            import importlib.util as _u
            spec = _u.spec_from_file_location(mod_name, cand)
            if spec and spec.loader:
                mod = _u.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


def _load_cc_board() -> object | None:
    """Locate cc_board.py (the Command Center ingest helper) if available."""
    return _load_by_file("cc_board", "cc_board.py")


def _load_operator_requester() -> object | None:
    """Locate operator_requester.py (FIX F19's sanctioned OPERATOR chat-id
    fallback) if available. Returns None -- never raises -- when the module
    is not reachable from any candidate root; callers treat that exactly
    like 'nothing configured' (see resolve_operator_chat_id()'s own
    never-fabricate contract)."""
    return _load_by_file("operator_requester", "operator_requester.py")


# FIX F19: mirrors cc_board.py's _REQUESTER_ENV_KEYS / deck-intake-driver.py's
# _REQUESTER_ENV_KEYS byte-for-byte. Before this fix, this bridge was the ONLY
# intake path reading a DIFFERENT env var name (PRESENTER_CHAT_ID) for the
# identical purpose -- an app-submitted session and a CLI/dispatcher-driven
# session silently disagreed on where the requester lives, the exact
# divergent-intake-path disease behind FAULT-02/05/11. The canonical keys are
# now checked FIRST so both paths agree; PRESENTER_CHAT_ID is kept as a
# back-compat alias (see cmd_ingest() below) so an existing deployment's env
# export keeps working.
_REQUESTER_ENV_KEYS = (
    "PRESENTATION_REQUESTER_CHAT_ID",
    "ROUTE_PRES_REQUESTER_CHAT_ID",
    "MC_ROUTE_REQUESTER_CHAT_ID",
)


_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


# ---------------------------------------------------------------------------
# PRES-008 — launch-policy classification of launcher refusals.
#
# A dispatch refusal is not one thing. Environment faults (notify unconfigured,
# capacity unmeasured, credit preflight, OCR engine missing) are curable
# WITHOUT touching the intake — they retry with bounded backoff. A permanent
# refusal (deck type unresolvable, mode invalid, model plan unsatisfiable)
# would produce the same refusal on every retry forever, so it BLOCKS the
# submission with a remediation instead of consuming the retry budget.
# ---------------------------------------------------------------------------
#: launcher DISPATCH_* refusals that retry (curable environment faults).
RETRYABLE_REFUSAL_RCS = {-4, -6, -7, -8, -11}
#: launcher DISPATCH_* refusals that are permanent for this submission.
PERMANENT_REFUSAL_RCS = {-5, -9, -10}
#: -1 spawn failure / -2 already running / -3 already DONE are handled by
#: their own branches, never classified here.


def _refusal_summary(pid_rc: int) -> str:
    codes = {
        -4: "AF-CAPACITY-UNMEASURED",
        -5: "AF-DECK-TYPE-UNKNOWN",
        -6: "AF-CREDIT-PREFLIGHT",
        -7: "AF-NOTIFY-UNCONFIGURED",
        -8: "AF-OCR-ENGINE-MISSING",
        -9: "AF-MODE-INVALID",
        -10: "AF-MODEL-PLAN-UNSATISFIED",
        -11: "AF-MANIFEST-REPIN-FAILED",
        -1: "spawn failure",
        -2: "already running",
        -3: "already DONE",
    }
    return f"{codes.get(pid_rc, 'refused')} (rc={pid_rc})"


def _bridge_notify(message: str) -> None:
    """Best-effort operator notice via report.dispatch3("intake-bridge", ...).
    presentation_job/report.py is the ONE dispatch implementation in this
    codebase (shell-safe argv, subsystem-label resolution); when the package
    is not reachable the message lands in this process's stdout, which the
    poll cron captures — never silently dropped, never a fabricated send."""
    try:
        pj_pkg = _load_presentation_job()
        report = None
        if pj_pkg is not None:
            report = getattr(pj_pkg, "report", None)
        if report is None:
            try:
                import importlib as _importlib
                report = _importlib.import_module("presentation_job.report")
            except ImportError:
                report = None
        if report is not None and hasattr(report, "dispatch3"):
            report.dispatch3("intake-bridge", "pres008", message)
            return
    except Exception:  # noqa: BLE001 — notify must never break the bridge
        pass
    print(json.dumps({"status": "operator_notice", "channel": "stdout-fallback",
                      "message": message[:400]}), file=sys.stderr)


def _make_notifier():
    """Notifier callable handed to launch_ledger. The kind names the reason;
    every message goes through _bridge_notify exactly once per threshold."""
    def _notify(kind: str, submission_id: str, message: str) -> None:
        _bridge_notify(f"[{kind}] {message}")
    return _notify


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


def _retry_policy() -> dict:
    """Bounded-backoff policy from env (all knobs documented in launch_ledger)."""
    thresholds = os.environ.get("PRES008_NOTIFY_THRESHOLDS", "")
    parsed: list = []
    for part in thresholds.replace(" ", "").split(","):
        if part.isdigit():
            parsed.append(int(part))
    return {
        "backoff_base_s": _env_float("PRES008_BACKOFF_BASE_S", _ll.DEFAULT_BACKOFF_BASE_S),
        "backoff_cap_s": _env_float("PRES008_BACKOFF_CAP_S", _ll.DEFAULT_BACKOFF_CAP_S),
        "max_attempts": _env_int("PRES008_MAX_RETRY_ATTEMPTS", _ll.DEFAULT_MAX_RETRY_ATTEMPTS),
        "notify_thresholds": tuple(parsed) if parsed else _ll.DEFAULT_NOTIFY_THRESHOLDS,
        "claim_ttl_s": _env_float("PRES008_CLAIM_TTL_S", _ll.DEFAULT_CLAIM_TTL_S),
    }


def _submission_hold(run_dir, session_id: str, policy: dict,
                     *, initial: str = "staged",
                     holder: dict | None = None,
                     run_dir_str: str = "") -> dict:
    """Acquire (fresh) or re-acquire (this poller's own claim) the durable
    state document for this submission. A LIVE FOREIGN claim returns {} —
    the caller skips this session this tick (one active execution per run;
    the claim is recoverable after the claim TTL). A CORRUPT state file is
    quarantined into an explicit blocked_actionable document (never silently
    reset, never a permanent skip)."""
    doc = _ll.load(run_dir, session_id)
    if doc is not None:
        if _ll.claim_is_fresh(doc, (holder or {}).get("claimed_by", ""),
                              ttl_s=policy["claim_ttl_s"]):
            return {}
        return _ll.reclaim(run_dir, session_id, doc, holder=holder)
    fresh = _ll.acquire_new(run_dir, session_id, initial=initial, holder=holder,
                            run_dir_str=run_dir_str)
    if fresh is not None:
        return fresh
    # acquire_new failed two ways: (a) a live foreign claimant won the race —
    # skip this tick; (b) an UNREADABLE state file blocks the O_EXCL create.
    # Distinguish: load() returned None for an EXISTING file => corrupt.
    if _ll.state_path(run_dir, session_id).exists():
        return _ll.quarantine_corrupt(run_dir, session_id)
    return {}


def _record_run_dir_files(run_dir: pathlib.Path, intake: dict, verbose: bool) -> bool:
    """Write the run-dir record EXACTLY ONCE (PRES-008: never overwrite a
    completed intake/checkpoint on retry). Idempotent by content: when
    working/copy/intake.json already exists this is a no-op — the retry
    re-reads what the first attempt wrote, and the engine's sealed intake
    (0444, launcher FIX 34) is never touched."""
    intake_path = run_dir / "working" / "copy" / "intake.json"
    if intake_path.is_file():
        if verbose:
            print(f"run-dir record already present under {run_dir}/working/ -- "
                  "retry keeps it (never overwrites completed intake)", file=sys.stderr)
        return True
    if intake_writer is None:
        return False
    intake_writer.migrate_intake(intake)
    missing = intake_writer.validate_intake_completeness(intake)
    if missing:
        raise ValueError("required canonical fields missing: " + ", ".join(missing))
    run_dir.mkdir(parents=True, exist_ok=True)
    intake_writer.write_intake_file(run_dir, intake)
    intake_writer.write_ledger(run_dir, intake)
    if hasattr(intake_writer, "write_transcript"):
        intake_writer.write_transcript(run_dir, intake)
    intake_writer.emit_configuration_pending_events(run_dir, intake, intake.get("intake_session_id", ""))
    if verbose:
        print(f"wrote run-dir record under {run_dir}/working/")
    return True


def _ensure_board_card(run_dir: pathlib.Path, intake: dict, session_id: str,
                       doc: dict, policy: dict) -> tuple[str, str]:
    """Register (or recover) the CC kanban card. Returns (state, task_id):

      "registered", task_id  -- card exists (freshly created, recovered from
                                the submission record, or recovered from the
                                run manifest)
      "unavailable", ""      -- board transport/config failure: retryable

    Dedup by construction: the submission's board_task_id persists across
    retries, so a retry NEVER re-ingests a card that exists; when the
    submission record predates the manifest stamp, the manifest's cc_task_id
    is adopted instead of minting a second card. cc_board.ingest_deck_task is
    itself idempotent (sha256(source_ref+title) key server-side) — the local
    record makes that idempotency durable across bridge restarts.
    """
    expected_task = str(intake.get("cc_task_id") or "").strip()
    existing = str(doc.get("board_task_id") or "").strip()
    if expected_task:
        if existing and existing != expected_task:
            raise ValueError("submission ledger board task conflicts with authenticated contract")
        return "registered", expected_task
    if existing:
        return "registered", existing
    manifest_task = ""
    try:
        man = run_dir / "working" / "checkpoints" / "process_manifest.json"
        if man.is_file():
            manifest_task = str((json.loads(man.read_text(encoding="utf-8"))
                                 .get("cc_task_id")) or "").strip()
    except (OSError, ValueError):
        manifest_task = ""
    if manifest_task:
        return "registered", manifest_task
    cc = _load_cc_board()
    if cc is not None and hasattr(cc, "ingest_deck_task"):
        brief = intake.get("deck_brief") or {}
        title = brief.get("OFFER_NAME") or intake.get("intake_session_id") or session_id
        desc = (f"Intake captured by the Presentation Interview app ({session_id}).\n"
                + json.dumps(intake.get("deck_brief") or intake.get("answers") or {},
                             indent=2))
        # FIX F19: the requester already stamped onto `intake` (canonical env
        # vars -> PRESENTER_CHAT_ID back-compat -> operator fallback) — CC-board
        # registration and the engine's working/copy/intake.json never disagree.
        task_id = cc.ingest_deck_task(
            run_dir,
            deck_slug=session_id,
            title=f"Deck — {title}",
            description=desc,
            priority="medium",
            requester_chat_id=intake.get("requester_chat_id", ""),
        )
        if task_id:
            return "registered", str(task_id)
        # FIX F12/PRES-008: None = no card exists. Retryable — never success.
        return "unavailable", ""
    return "no-cc-board", ""


def _runner_python() -> str:
    """The box's pinned pipeline interpreter when it is usable, else this one."""
    pin = (os.environ.get("PRESENTATION_PIPELINE_INTERPRETER") or "").strip()
    if os.path.isabs(pin) and os.path.isfile(pin) and os.access(pin, os.X_OK):
        return pin
    return sys.executable or "python3"


def _new_runner_switch(run_dir: pathlib.Path):
    """runner/engine_switch.py when the new runner makes this run, else None.
    A run the old engine started (state.json) is never handed to the new one."""
    try:
        switch = importlib.import_module("runner.engine_switch")
    except ImportError:
        return None
    return switch if switch.engine() == "new" and not switch.old_deck_words(run_dir) else None


def _refuse_old_deck(run_dir: pathlib.Path, session_id: str, doc: dict) -> str:
    """Block a deck the older slide maker started and can no longer finish; return the plain
    reason, or "" for any other run. Trying it again would never help, so it is not retried."""
    pj = _load_presentation_job()
    if pj is None or getattr(pj, "launcher", None) is not None or _ll.engine_alive(run_dir):
        return ""
    try:
        importlib.import_module("presentation_job.launcher")
        return ""  # a box that still has the old engine finishes the deck there
    except ImportError:
        pass
    try:
        said = importlib.import_module("runner.engine_switch").old_deck_words(run_dir)
    except ImportError:
        return ""
    if said:
        _ll.mark_blocked(run_dir, session_id, _ll.load(run_dir, session_id) or doc,
                         reason=f"{said} Nothing was started and nothing was spent.",
                         remediation="start this presentation again as a new deck; this one is left as it is",
                         notify=True, notifier=_make_notifier())
    return said


def _dispatch_launch(run_dir: pathlib.Path, intake: dict, session_id: str,
                     doc: dict, policy: dict, verbose: bool) -> tuple[str, str]:
    """Attempt the engine launch for an already-registered submission.

    Returns (verdict, detail):
      "launched"            -- engine process spawned under the run lease;
                               submission moves to launching, then completes
                               on the live-worker acknowledgement below.
      "refused_retryable"   -- environment refusal: bounded backoff re-arms.
      "refused_permanent"   -- permanent refusal: blocked_actionable. Also a deck
                               the older slide maker started (_refuse_old_deck).
      "lease_held"          -- another actor owns the dispatch window; the
                               submission stays launch_pending (a held lease
                               alone is NEVER completion).
      "no_engine"           -- presentation_job unreachable: retryable.
      "acknowledged"        -- a live existing worker was discovered and its
                               start acknowledged (idempotent success).
    """
    pj = _load_presentation_job()
    if pj is None:
        return "no_engine", "presentation_job not reachable"
    said = _refuse_old_deck(run_dir, session_id, doc)
    if said:
        return "refused_permanent", said
    launcher = getattr(pj, "launcher", None)
    lease_mod = getattr(pj, "lease", None)
    # The new runner needs no launcher; only an old-engine run still imports it.
    switch = _new_runner_switch(run_dir) if launcher is None else None
    if (launcher is None and switch is None) or lease_mod is None:
        try:
            import importlib as _importlib
            if launcher is None and switch is None:
                launcher = _importlib.import_module("presentation_job.launcher")
            if lease_mod is None:
                lease_mod = _importlib.import_module("presentation_job.lease")
        except ImportError as exc:
            return "no_engine", f"presentation_job incomplete: {exc}"

    # A live existing worker is an idempotent success: discover it BEFORE any
    # spawn — the crash-window recovery (state.json/.engine.pid named a pid
    # that is alive) completes the handoff without a second executor.
    if _ll.engine_alive(run_dir):
        exec_id = str(intake.get("cc_execution_id") or _ll.execution_id_of(run_dir) or "")
        if exec_id:
            _ll.mark_worker_acknowledged(
                run_dir, session_id, doc, exec_id,
                engine_pid=_ll._read_run_state(run_dir).get("pid"),
                note="existing live worker discovered; acknowledgement idempotent")
            return "acknowledged", f"live worker holds the run ({exec_id})"

    # launcher.dispatch_new validates the engine's presentation_type vocabulary
    # (from_scratch/content_personal/content_general/signature).  The sealed
    # deck_type is a separate derived display axis (for example webinar), so
    # passing it here rejects a valid from_scratch intake before the engine.
    presentation_type = str(intake.get("presentation_type") or "").strip()
    client = str(intake.get("requester_chat_id") or intake.get("intake_session_id")
                 or session_id or "").strip() or "operator"
    holder = {"who": "intake-bridge", "session_id": session_id}
    lease = None
    try:
        lease = lease_mod.acquire(run_dir, holder=holder,
                                  ttl_s=lease_mod.DEFAULT_TTL_S, wait_s=30.0)
        if lease is None:
            lease_doc = lease_mod.read(run_dir) or {}
            return ("lease_held",
                    "lease held by pid {pid} on host {host}; submission stays "
                    "launch_pending for the next tick".format(
                        pid=lease_doc.get("pid"), host=lease_doc.get("host")))
        # A CC-signed operator receipt pins the execution identity before launch;
        # ordinary Worker submissions retain the lease-derived identity.
        exec_id = str(intake.get("cc_execution_id") or _ll.mint_execution_id(lease))
        # `run_mode` is the execution axis resolved from the validated
        # resource-plan child, not the informational answer `mode`. Passing it
        # makes launcher preflight, the immutable mode plan and engine env use
        # the exact declared Ultra/Standard/Economy choice.
        run_mode = intake.get("run_mode")
        if switch is None:
            pid = launcher.dispatch_new(str(run_dir), client=client,
                                        deck_type=presentation_type, background=True,
                                        mode=run_mode)
        elif switch.running(run_dir):
            pid = -2
        else:
            pid = switch.start_new_runner(run_dir, _runner_python(), background=True,
                                          mode=run_mode)
        if isinstance(pid, int) and pid > 0:
            _ll.mark_launching(run_dir, session_id, doc, exec_id,
                               why="dispatch in flight under run lease")
            # The launcher forked an engine. Completion still waits for the
            # LIVE-worker proof: state.json/.engine.pid naming a live pid.
            live = _ll.engine_alive(run_dir)
            live_exec = _ll.execution_id_of(run_dir) or exec_id
            if live and live_exec:
                _ll.mark_worker_acknowledged(
                    run_dir, session_id, _ll.load(run_dir, session_id) or doc,
                    live_exec, engine_pid=pid,
                    note="engine spawned and holds the run")
                return "launched", f"engine dispatched (pid {pid}) and acknowledged"
            return "launched", (f"engine dispatched (pid {pid}) — awaiting the "
                                "live-worker acknowledgement on the next tick")
        if pid in PERMANENT_REFUSAL_RCS:
            _ll.mark_blocked(
                run_dir, session_id, _ll.load(run_dir, session_id) or doc,
                reason=f"engine dispatch permanently refused: {_refusal_summary(pid)} "
                       f"(presentation_type {presentation_type!r})",
                remediation=(
                    "fix the submission's deck_type/mode/model-plan (see the "
                    "refusal code in this submission's state file), correct "
                    "the intake if the deck type itself is wrong, then delete "
                    f"{_ll.state_path(run_dir, session_id)} to re-drive it"),
                notify=True, notifier=_make_notifier())
            return "refused_permanent", _refusal_summary(pid)
        if pid in RETRYABLE_REFUSAL_RCS:
            return "refused_retryable", _refusal_summary(pid)
        if pid == -2:
            # Already running: a worker exists that our pid probe could not
            # see (started between probe and spawn). Treat as the discover path.
            live_exec = _ll.execution_id_of(run_dir) or exec_id
            _ll.mark_worker_acknowledged(
                run_dir, session_id, _ll.load(run_dir, session_id) or doc,
                live_exec, note="launcher reports the engine already running")
            return "acknowledged", "engine already running (idempotent ack)"
        if pid == -3:
            return "acknowledged", "run already DONE (idempotent ack)"
        return "refused_retryable", _refusal_summary(pid)
    except Exception as exc:  # noqa: BLE001 — a dispatch failure must never break ingest
        return "refused_retryable", f"dispatch error: {type(exc).__name__}: {exc}"
    finally:
        if lease is not None:
            try:
                lease_mod.release(lease)
            except Exception:  # noqa: BLE001
                pass


def _mark_handoff_failure(run_dir: pathlib.Path, session_id: str, doc: dict,
                          policy: dict, failure_class: str, reason: str,
                          permanent_note: str = "") -> dict:
    """Route one failed attempt into the bounded retry (or block it when the
    refusal is permanent). The state document carries the truth even if this
    process dies before returning."""
    return _ll.mark_retry_pending(
        run_dir, session_id, doc, reason, failure_class=failure_class,
        backoff_base_s=policy["backoff_base_s"],
        backoff_cap_s=policy["backoff_cap_s"],
        max_attempts=policy["max_attempts"],
        notify_thresholds=policy["notify_thresholds"],
        notifier=_make_notifier())


def _out(rc: int, report: dict) -> dict:
    """Stamp the bridge rc (the durable-state rc contract) onto a report."""
    report["_rc"] = rc
    report.setdefault("state", "")
    return report


def _drive_submission(run_dir: pathlib.Path, intake: dict, session_id: str,
                      policy: dict, verbose: bool) -> dict:
    """Drive ONE submission through the durable states toward completion.

    Acquires the per-tick driver claim, then delegates to
    _drive_submission_claimed; releases the claim afterwards (any verdict).
    Returns a report dict carrying "_rc" — the bridge rc, which is 0 ONLY when
    the submission's handoff is COMPLETE (worker_acknowledged) — never on a
    deferral, never on a refusal, never on "card created but engine not
    launched". The poll loop maps that rc onto the durable state, never onto a
    boolean ledger.
    """
    doc = _submission_hold(run_dir, session_id, policy,
                           holder={"claimed_by": _poller_id()}, run_dir_str=str(run_dir))
    if not doc:
        return _out(7, {"verdict": "claim_held_elsewhere",
                        "detail": "a live claim by another poller holds this submission"})
    try:
        return _drive_submission_claimed(run_dir, intake, session_id, policy,
                                         verbose, doc)
    finally:
        # The claim serialized THIS tick's concurrent drivers; release it so
        # the next tick re-drives without waiting out the claim TTL. A
        # crashed driver never reaches this — its stale claim is taken over
        # after the TTL (recoverable ownership).
        latest = _ll.load(run_dir, session_id)
        if latest is not None:
            _ll.release_claim(run_dir, session_id, latest)


def _drive_submission_claimed(run_dir: pathlib.Path, intake: dict,
                              session_id: str, policy: dict, verbose: bool,
                              doc: dict) -> dict:

    # Complete stays complete (idempotent re-poll).
    if _ll.is_complete(doc):
        return _out(0, {"verdict": "already_complete", "state": _ll.WORKER_ACKNOWLEDGED,
                        "detail": _ll.describe(doc)})
    # Blocked stops consuming retries — other sessions keep progressing.
    if _ll.is_blocked(doc):
        return _out(8, {"verdict": "blocked", "state": _ll.BLOCKED_ACTIONABLE,
                        "detail": doc.get("blocked", {}).get("reason", ""),
                        "remediation": doc.get("blocked", {}).get("remediation", "")})
    # Before the run-dir record and the board card: nothing is written for a deck that cannot run.
    said = _refuse_old_deck(run_dir, session_id, doc)
    if said:
        return _out(8, {"verdict": "blocked", "state": _ll.BLOCKED_ACTIONABLE, "detail": said})
    # Bounded backoff: not due yet.
    if not _ll.due_for_retry(doc):
        return _out(7, {"verdict": "backoff", "state": doc.get("state"),
                        "detail": f"next retry at {doc.get('next_retry_at')} "
                                  f"(attempt {doc.get('retry_attempt') or 0})"})

    # 1) the run-dir record — exactly once, in staged.
    try:
        record_ok = _record_run_dir_files(run_dir, intake, verbose)
    except Exception as exc:  # noqa: BLE001 — classified below
        record_ok = exc
    if isinstance(record_ok, Exception):
        # A PERMANENT intake-grounding refusal (UngroundedDeckTypeError /
        # RunModeVocabularyError: no real presentation_type / run-mode answer
        # exists) would fail identically on every retry — PRES-008 surfaces it
        # as blocked_actionable with a remediation, while other sessions
        # progress. Nothing was written (the writer fails closed).
        if type(exc := record_ok).__name__ in ("UngroundedDeckTypeError",
                                               "RunModeVocabularyError"):
            doc = _ll.load(run_dir, session_id) or doc
            _ll.mark_blocked(
                run_dir, session_id, doc,
                reason=f"intake permanently ungrounded: {type(record_ok).__name__}: "
                       f"{str(record_ok)[:300]}",
                remediation=("the intake is missing the presentation_type / "
                             "run-mode answer the deck-type axis requires — "
                             "collect it (or amend the intake via the sanctioned "
                             "amendment path), then delete this submission state "
                             f"file ({_ll.state_path(run_dir, session_id)}) to "
                             "re-drive it"),
                notify=True, notifier=_make_notifier())
            return _out(8, {"verdict": "blocked", "state": _ll.BLOCKED_ACTIONABLE,
                            "detail": f"intake permanently ungrounded: {type(record_ok).__name__}"})
        # Any other writer fault is an environment problem: retryable.
        doc = _ll.load(run_dir, session_id) or doc
        _mark_handoff_failure(run_dir, session_id, doc, policy,
                              "intake_write_failed",
                              f"{type(record_ok).__name__}: {record_ok}")
        return _out(2, {"verdict": "retry_scheduled",
                        "detail": f"run-dir record write failed ({type(record_ok).__name__}); retry scheduled"})
    if not record_ok:
        doc = _ll.load(run_dir, session_id) or doc
        _mark_handoff_failure(run_dir, session_id, doc, policy,
                              "intake_write_failed",
                              "intake_writer.py not importable — cannot stamp the run dir")
        return _out(2, {"verdict": "retry_scheduled",
                        "detail": "run-dir record unavailable; retry scheduled"})

    # U24: the picked look, the look sample lines and U45's cost guess travel into the run
    # folder now. A helper failure here never stops the handoff.
    _prepare_look_for_run(run_dir, intake, session_id, verbose)

    # PD-081: a web "Signature" choice starts NO build until the 8 questions
    # have been answered. The run-dir record is written by now, so the run dir
    # exists; the driver's turn-gate record is working/copy/sp_intake.json and
    # it is written only when all 8 answers and the frame are in. Without it,
    # stop here — before the board card — with the one remediation that ends
    # the block, and stop consuming retries (this is not an environment fault).
    if str(intake.get("presentation_type") or "").strip() == "signature":
        sp_intake = pathlib.Path(run_dir) / "working" / "copy" / "sp_intake.json"
        if not sp_intake.exists():
            _blocked_reason = ("signature interview not done: the 8 questions "
                               "have not been asked")
            doc = _ll.load(run_dir, session_id) or doc
            _ll.mark_blocked(
                run_dir, session_id, doc,
                reason=_blocked_reason,
                remediation=("ask the 8 questions in chat with "
                             f"deck-intake-driver.py --run-dir {run_dir} "
                             "--signature --sig-next, then delete this "
                             "submission state file to re-drive"),
                notify=True, notifier=_make_notifier())
            return _out(8, {"verdict": "blocked",
                            "state": _ll.BLOCKED_ACTIONABLE,
                            "detail": _blocked_reason})

    # 2) the board card — persisted BEFORE any launch attempt, so the binding
    #    survives launch retries and the card is never duplicated.
    board_state, task_id = _ensure_board_card(run_dir, intake, session_id, doc, policy)
    if board_state == "registered":
        doc = _ll.load(run_dir, session_id) or doc
        if str(doc.get("board_task_id") or "") != task_id or doc.get("state") == _ll.STAGED:
            doc = _ll.transition(run_dir, session_id, doc, _ll.BOARD_REGISTERED,
                                 board_task_id=task_id,
                                 why="board card registered/recovered")
    elif board_state == "unavailable":
        doc = _ll.load(run_dir, session_id) or doc
        _mark_handoff_failure(run_dir, session_id, doc, policy,
                              "board_unavailable",
                              "cc_board.ingest_deck_task returned None (board URL "
                              "unset or transport failure); retry scheduled")
        return _out(5, {"verdict": "retry_scheduled",
                        "detail": "board card unavailable; retry scheduled"})
    else:  # "no-cc-board": the worker /api/dept-start fallback path
        rc, note = _dept_start_via_worker(session_id, intake)
        if rc != 0:
            doc = _ll.load(run_dir, session_id) or doc
            _mark_handoff_failure(run_dir, session_id, doc, policy,
                                  "worker_deferred" if rc == 202 else "board_unavailable",
                                  note)
            return _out(7 if rc == 202 else 4, {
                "verdict": "retry_scheduled",
                "detail": note})
        # The worker acked the start intent — but PRES-008 completion still
        # requires a live worker on THIS run dir. The worker-created card and
        # engine become discoverable on the next poll via _dispatch_launch's
        # discovery path; record the binding and go launch_pending.
        doc = _ll.load(run_dir, session_id) or doc
        if doc.get("state") == _ll.STAGED:
            doc = _ll.transition(run_dir, session_id, doc, _ll.BOARD_REGISTERED,
                                 board_worker_ack=True,
                                 why="worker /api/dept-start accepted the start")
        doc = _ll.load(run_dir, session_id) or doc
        doc = _ll.transition(run_dir, session_id, doc, _ll.LAUNCH_PENDING,
                             why="worker accepted the start; awaiting a live worker")
        return _out(7, {"verdict": "launch_pending",
                        "detail": "worker accepted the start; completion waits for a "
                                  "live worker on the run dir"})

    # 3) the launch — under the run lease, idempotent on a live worker.
    doc = _ll.load(run_dir, session_id) or doc
    verdict, detail = _dispatch_launch(run_dir, intake, session_id, doc, policy,
                                       verbose)
    if verdict == "acknowledged":
        return _out(0, {"verdict": "complete", "state": _ll.WORKER_ACKNOWLEDGED,
                        "detail": detail})
    if verdict == "launched":
        doc = _ll.load(run_dir, session_id) or doc
        if _ll.is_complete(doc):
            return _out(0, {"verdict": "complete", "state": _ll.WORKER_ACKNOWLEDGED,
                            "detail": detail})
        return _out(7, {"verdict": "launching", "state": doc.get("state"),
                        "detail": detail})
    if verdict == "lease_held":
        return _out(7, {"verdict": "launch_pending", "state": doc.get("state"),
                        "detail": detail})
    if verdict == "refused_permanent":
        return _out(8, {"verdict": "blocked", "state": _ll.BLOCKED_ACTIONABLE,
                        "detail": detail})
    if verdict == "no_engine":
        doc = _ll.load(run_dir, session_id) or doc
        _mark_handoff_failure(run_dir, session_id, doc, policy,
                              "engine_unavailable", detail)
        return _out(6, {"verdict": "retry_scheduled",
                        "detail": detail})
    # refused_retryable
    doc = _ll.load(run_dir, session_id) or doc
    _mark_handoff_failure(run_dir, session_id, doc, policy,
                          "dispatch_refused", detail)
    doc = _ll.load(run_dir, session_id) or doc
    return _out(7, {"verdict": "retry_scheduled", "state": doc.get("state"),
                    "detail": detail})


def _poller_id() -> str:
    """This poller process's claim identity (per-process, so two concurrent
    pollers never mistake each other for themselves — even two pollers born
    in the same second, whose pid@second stamps would collide)."""
    return f"pid:{os.getpid()}@{uuid.uuid4().hex[:8]}"


def _dept_start_via_worker(session_id: str, intake: dict) -> tuple[int, str]:
    """The Worker /api/dept-start fallback. Returns (http_status_or_rc, note).
    A 202 'deferred' is NOT success (PRES-008): it means COMMAND_CENTER_URL is
    unset on the worker and the card does not exist — the submission stays
    unprocessed and retries."""
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    status, resp = _http("POST", _DEPT_START_URL.rstrip("/") + "/api/dept-start",
                         token=admin,
                         body={"intake_session_id": session_id, "intake": intake})
    if status in (200, 201):
        return status, json.dumps(resp)
    if status == 202:
        return 202, ("worker returned 202 deferred (COMMAND_CENTER_URL unset) — "
                     "NOT success; submission stays unprocessed and retries")
    return status, f"dept-start failed (HTTP {status}): {resp.get('error')}"


_DEPT_START_URL = ""  # set from args before _dept_start_via_worker runs


def _http(method: str, url: str, *, token: str | None = None, body: dict | None = None,
          timeout: int = 20) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("content-type", "application/json")
    # Browser-like UA so Cloudflare's bot check does not 1010-block the bridge.
    req.add_header("user-agent", _UA)
    if token:
        req.add_header("authorization", f"Bearer {token}")
    try:
        with _open_keyed(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"error": raw[:200]}


def _fetch_intake(args) -> dict:
    """Fetch the finished intake record from the Worker (by session id).

    PRES-009 QC repair (F3c): carries the box's tenant scope alongside the id
    (see _scoped_query) — a tuple-stored intake is only reachable through its
    own tenant scope; an unscoped fetch returns only pre-tenant flat rows.
    """
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    if not admin:
        raise RuntimeError("INTAKE_ADMIN_TOKEN not set in env")
    base = args.worker_url.rstrip("/") + "/api/intake?id=" + urllib.parse.quote(str(args.session_id), safe="")
    url = base + _scoped_query(args).replace("?", "&")
    status, resp = _http("GET", url, token=admin)
    if status != 200:
        raise RuntimeError(f"intake fetch failed (HTTP {status}): {resp.get('error')}")
    return resp


def stamp_requester(intake: dict, env: dict | None = None,
                    load_operator_requester=_load_operator_requester) -> dict:
    """Stamp requester_chat_id/requester_channel onto `intake` IN PLACE from a
    legitimate source, and return it (for easy call-site chaining). Never
    overwrites a value the app itself already supplied. Extracted to its own
    function (FIX F19) so this resolution order is unit-testable without
    driving the network-calling parts of cmd_ingest().

    Order (see operator_requester.py's docstring for the full rationale):
      1. the canonical chat-surface env vars every other intake path already
         reads (_REQUESTER_ENV_KEYS above -- the real client's identity, when
         a dispatcher exported it) -- this is the RIGHT source for a real
         client order and always wins when present;
      2. PRESENTER_CHAT_ID, kept ONLY as a back-compat alias for an existing
         deployment's env export (this bridge used to read ONLY this name --
         see the fix/deck-type-routing-bypass follow-up this replaces);
      3. the sanctioned OPERATOR fallback (operator_requester.py) for a
         genuinely operator-run app session that has neither -- never a
         client identity, never invented.
    `load_operator_requester` is injectable for tests (default: the real
    file-path loader above).
    """
    src_env = env if env is not None else os.environ
    if str(intake.get("requester_chat_id") or "").strip():
        return intake
    chat_id = ""
    channel = ""
    for key in _REQUESTER_ENV_KEYS:
        val = str(src_env.get(key) or "").strip()
        if val:
            chat_id = val
            break
    if not chat_id:
        chat_id = str(src_env.get("PRESENTER_CHAT_ID") or "").strip()
    if chat_id:
        channel = (
            str(src_env.get("PRESENTATION_REQUESTER_CHANNEL") or "").strip()
            or str(src_env.get("PRESENTER_CHANNEL") or "").strip()
            or "telegram"
        )
    else:
        op_mod = load_operator_requester()
        if op_mod is not None and hasattr(op_mod, "resolve_operator_chat_id"):
            chat_id, channel = op_mod.resolve_operator_chat_id()
    if chat_id:
        intake["requester_chat_id"] = chat_id
        intake["requester_channel"] = channel or "telegram"
    return intake


def _load_presentation_job():
    """Locate the presentation_job package root (the scripts/ directory that
    CONTAINS it) the same way every other sanctioned sibling is resolved here:
    by file path across the candidate roots, never a mix of boxes/checkouts.
    Candidate layouts covered:
      PRESENTATIONS_SCRIPTS override (deployed boxes);
      <presentations>/scripts (this checkout: interview-app sits under
      presentations/intake/, so presentations/ is HERE x3 parents up);
      <intake>/scripts and the OC workspace path (other deployed shapes).
    Returns the imported package or None -- never raises (a box without the
    department scripts installed keeps its pre-FIX-61 behavior)."""
    for root in (
        pathlib.Path(os.environ["PRESENTATIONS_SCRIPTS"]) if os.environ.get("PRESENTATIONS_SCRIPTS") else None,
        HERE.parent.parent.parent / "scripts",
        HERE.parent.parent / "scripts",
        pathlib.Path.home() / ".openclaw" / "workspace" / "departments" / "Presentations" / "scripts",
    ):
        if root is None:
            continue
        if (root / "presentation_job" / "lease.py").is_file():
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            try:
                import presentation_job  # noqa: F401
                return presentation_job
            except ImportError:
                continue
    return None


def _load_operator_launch_environment() -> dict:
    """Load the selected box env store for a direct CC bridge launch.

    Scheduler shells already call ``presentation_job.env_store`` before they
    dispatch. The authenticated CC contract path invokes this Python bridge
    directly, so it must use that same sanctioned loader before launcher
    preflight. The loader parses selected stores without executing them; it
    reports only names/counts and rejects an unresolved required transport.
    """
    if _load_presentation_job() is None:
        raise RuntimeError("presentation_job is not reachable for launch environment")
    try:
        store = importlib.import_module("presentation_job.env_store")
        assignments, report = store.resolve()
        unresolved = store.unresolved_required(report)
    except Exception as exc:  # noqa: BLE001 -- fail closed at the known boundary
        raise RuntimeError(f"operator launch environment is unavailable: {type(exc).__name__}") from exc
    if unresolved:
        raise RuntimeError("operator launch required environment is unresolved: " + ", ".join(sorted(unresolved)))
    # resolve() guarantees a nonblank process value wins; retain that rule at
    # the assignment boundary too, so a future resolver regression cannot
    # overwrite an operator's one-invocation override. Values are never logged
    # or serialized.
    for name, value in assignments.items():
        if not str(os.environ.get(name) or "").strip():
            os.environ[name] = value
    return report


# ---------------------------------------------------------------------------
# PD-025 — authenticated operator-contract handoff
# ---------------------------------------------------------------------------
# This path intentionally shares the normal driver's ledger, resolver and
# durable bridge.  It does not accept a browser/Worker tenant tuple, does not
# mint a requester identity, and never writes an engine state directly.
_OPERATOR_CONTRACT_VERSION = 1
_OPERATOR_CONTRACT_REQUIRED = (
    "task_id", "execution_id", "source", "title", "presentation_type",
    "run_mode", "workhorse_model", "slide_count", "pitch_included",
    "want_teleprompter", "want_speech_script", "want_audio_deliverable",
    "want_audio_demo", "want_ghl_upload", "want_sales_checkout", "want_vsl_page",
    "deliverable_set", "delivery_destinations", "answers",
)


def validate_operator_contract(contract: dict) -> dict:
    """Validate the server-authenticated presentation contract before any write.

    The caller is responsible for authentication at the Command Center boundary;
    this function rejects a client-shaped or incomplete payload rather than
    treating free-form text as consent or a tenant identity.
    """
    if not isinstance(contract, dict):
        raise ValueError("operator contract must be a JSON object")
    if contract.get("version") != _OPERATOR_CONTRACT_VERSION:
        raise ValueError("operator contract version is unsupported")
    missing = [k for k in _OPERATOR_CONTRACT_REQUIRED
               if contract.get(k) is None or contract.get(k) == ""]
    if missing:
        raise ValueError("operator contract missing: " + ", ".join(missing))
    if contract.get("source") != "operator-delegated":
        raise ValueError("operator contract source must be operator-delegated")
    if contract.get("presentation_type") != "from_scratch":
        raise ValueError("operator contract presentation_type is not supported")
    if contract.get("run_mode") not in ("ultra", "standard", "economy"):
        raise ValueError("operator contract has invalid run_mode")
    if contract.get("workhorse_model") != "deepseek-flash@deepseek-direct":
        raise ValueError("operator contract workhorse must be deepseek-flash@deepseek-direct")
    if contract.get("pitch_included") is not False:
        raise ValueError("operator contract must explicitly declare pitch_included=false")
    yes_no_extras = ("want_teleprompter", "want_speech_script", "want_audio_deliverable",
                     "want_ghl_upload", "want_sales_checkout", "want_vsl_page")
    if any(contract.get(k) not in ("yes", "no") for k in yes_no_extras):
        raise ValueError("operator contract optional toggles must be yes or no")
    if not isinstance(contract.get("want_audio_demo"), bool):
        raise ValueError("operator contract want_audio_demo must be boolean")
    deliverable_set = contract.get("deliverable_set")
    if not isinstance(deliverable_set, str) or not deliverable_set.strip():
        raise ValueError("operator contract deliverable_set must be a non-empty string")
    destinations = contract.get("delivery_destinations")
    if not (isinstance(destinations, str) and destinations.strip()) and not (
            isinstance(destinations, list) and destinations and
            all(isinstance(v, str) and v.strip() for v in destinations)):
        raise ValueError("operator contract delivery_destinations must be a non-empty string or string list")
    if not isinstance(contract.get("answers"), dict):
        raise ValueError("operator contract answers must be an object")
    # PD-013 pace: the interview depth is a separate axis from run_mode and
    # must be declared explicitly; a value outside the bank's two modes is a
    # refusal, never a default.
    depth = contract.get("interview_depth")
    if depth is not None and depth not in ("quick", "in_depth"):
        raise ValueError("operator contract interview_depth must be quick or in_depth")
    # PD-013/PD-004b: a QUICK run's defaults are only provable through the real
    # owner message that accepted them. This is transport for a message the
    # operator already received; it is never synthesized here.
    acceptance = contract.get("default_acceptance")
    if acceptance is not None:
        if not isinstance(acceptance, dict):
            raise ValueError("operator contract default_acceptance must be an object")
        for field, limit in (("msg_id", 256), ("chat_id", 256), ("text", 4000)):
            value = acceptance.get(field)
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
                raise ValueError(
                    "operator contract default_acceptance %s is invalid" % field)
    return contract


def _driver_path() -> pathlib.Path:
    for root in (
        pathlib.Path(os.environ.get("PRESENTATIONS_SCRIPTS", "")) if os.environ.get("PRESENTATIONS_SCRIPTS") else None,
        HERE.parent.parent.parent / "scripts",
        pathlib.Path.home() / ".openclaw" / "workspace" / "departments" / "Presentations" / "scripts",
    ):
        if root and (root / "deck-intake-driver.py").is_file():
            return root / "deck-intake-driver.py"
    raise RuntimeError("deck-intake-driver.py is not installed")


def _canonical_contract_bytes(contract: dict) -> bytes:
    return json.dumps(contract, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# Public operator intake uses a small, user-facing answer shape.  Translate
# only documented semantic aliases into the driver’s canonical question ids;
# arbitrary keys must fail before a receipt, ledger entry, or partial intake is
# written.  `mode` is a user-facing classification and is intentionally not a
# driver answer (resource_plan owns execution mode).
_OPERATOR_ANSWER_ALIASES = {"brief": "client_notes"}
_OPERATOR_ANSWER_IGNORED = {"mode"}

# Compatibility table: answer ids a contract issued against the old bank
# (deck-intake-questions.json / upsell-questions.json, deleted) may carry,
# listed ONCE here. Command Center passes answers through word for word, so
# a stored contract arrives with these ids; the branch driver accepts only
# pages/questions.json rows. Each old id maps to (today's row id when a row
# has the same meaning, else None) plus the reason. None means the answer
# has no row today and goes word for word into client_notes -- never dropped
# in silence. A mapped value that does not fit the row's choices is not
# guessed either: the row takes the driver's recommended value and the
# person's words go to client_notes. Ids in neither this table nor today's
# rows are still refused before any write. The signed receipt keeps the
# contract's original bytes; this translation is in memory only.
_OPERATOR_ANSWER_COMPAT: dict[str, tuple[str | None, str]] = {
    # same meaning as a row today (value still fit-checked)
    "deck_type_source": ("presentation_type", "where the deck type came from"),
    "duration_and_slide_count": ("duration_min", "talk length; slide count is no longer asked"),
    "core_deliverables": ("deliverables", "what is delivered"),
    "audio_settings": ("voice", "whose voice records the talk"),
    "proof_assets": ("proof", "proof assets"),
    "deliverable_set": ("deliverables", "deliverable set named in the contract"),
    # pace axis: no row today (run_mode is a different axis)
    "interview_depth": (None, "pace decision; no pace row today"),
    "standard_mode": (None, "pace decision; no pace row today"),
    # derived downstream today instead of asked
    "audience_composition_note": (None, "derived from the audience answer today"),
    "representation_mix": (None, "derived from audience/people answers today"),
    "grounded_content": (None, "derived from the offer answer today"),
    "hook_seed": (None, "derived from the transformation promise today"),
    # asked by no row today
    "target_feeling": (None, "no feelings row today"),
    "primary_objection": (None, "no objection row today"),
    "deadline": (None, "a date, not the duration row"),
    "visual_mix": (None, "no visual-mix row today"),
    "dark_ok": (None, "no dark-mode row today"),
    "logo_on_slides": (None, "logo permission, not the logo-file row"),
    "logo_placement": (None, "logo placement; no row today"),
    "style_source": (None, "no style-source row today"),
    "style_prefs": (None, "no style-preferences row today"),
    "style_pick_auto": (None, "style auto-pick; pick_for_me covers all recommendations"),
    "signature_source": (None, "no signature-source row today"),
    "time_to_result": (None, "derived from the offer stack today"),
    "event_price": (None, "no event-price row today"),
    "price_anchor": (None, "no price-anchor row today"),
    "price_mode": (None, "no price-mode row today"),
    "vip_price": (None, "no VIP-price row today"),
    "vip_spots": (None, "no VIP-spots row today"),
    "access_free": (None, "no access row today"),
    "slide_count": (None, "slide count is no longer asked"),
    "target_wpm": (None, "no words-per-minute row today"),
    "build_settings_choice": (None, "build settings are not a question row today"),
    "deepseek_variant": (None, "model choice is not a question row today"),
    "ollama_plan": (None, "model choice is not a question row today"),
    "openrouter_model": (None, "model choice is not a question row today"),
    "qc_model": (None, "model choice is not a question row today"),
    "reasoning_model": (None, "model choice is not a question row today"),
    "thinking_mode": (None, "model choice is not a question row today"),
    "workhorse_model": (None, "secured by the contract field and resource profile, not a row"),
    "want_teleprompter": (None, "a deliverables tick today, not an answer row"),
    "want_speech_script": (None, "a deliverables tick today, not an answer row"),
    "want_audio_deliverable": (None, "a deliverables tick today, not an answer row"),
    "want_ghl_upload": (None, "no row today; kept in the signed receipt"),
    "want_audio_demo": (None, "no row today; kept in the signed receipt"),
    # merged turns: one old id carrying several labelled answers; no single
    # row has that composite meaning, so the whole value is preserved
    "audience_recipient_cast": (None, "merged audience/recipient turn; composite"),
    "grounding_and_method": (None, "merged grounding/method turn; composite"),
    "goal_cta_feeling": (None, "merged goal/cta/feeling turn; composite"),
    "promise_objection_timing": (None, "merged promise/objection/timing turn; composite"),
    "hook_and_tone": (None, "merged hook/tone turn; composite"),
    "deadline_and_notes": (None, "merged deadline/notes turn; composite"),
    "offer_and_stack": (None, "merged offer/stack turn; composite"),
    "event_access": (None, "merged event-access turn; composite"),
    "price_structure": (None, "merged price turn; composite"),
    "payment_and_vip": (None, "merged payment/VIP turn; composite"),
    "style_and_brand": (None, "merged style/brand turn; composite"),
    "resource_plan": (None, "merged execution-plan turn; run_mode rides the contract field"),
    "decline_context": (None, "merged decline-context turn; composite"),
    # declined-reason rows dropped by spec; the toggles are derived today
    "teleprompter_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "speech_script_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "ghl_upload_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "audio_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "sales_checkout_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "vsl_page_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "email_sequences_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
    "motion_graphics_declined_reason": (None, "declined-reason row dropped; tick derives the toggle"),
}


def _operator_value_fits(row: dict, value: str) -> bool:
    """True when `value` is one of the choices `row` accepts, judged the way
    the driver's _normalize_new_answer judges it (ids, labels, quick label)."""
    raw = str(value).strip()
    if not raw:
        return False
    kind = row.get("kind", "text")
    if kind in ("text", "image_links", "logo"):
        return True
    allowed = [str(a) for a in (row.get("allowed_values") or [])]
    labels = row.get("value_labels") or {}
    quick = row.get("quick") or {}
    if kind in ("enum", "look"):
        return (raw.lower() in [a.lower() for a in allowed]
                or raw.lower() in [str(v).strip().lower() for v in labels.values()]
                or raw.lower() == str(quick.get("label", "")).strip().lower())
    if kind == "integer":
        if not allowed:
            return raw.isdigit() or (raw.startswith("-") and raw[1:].isdigit())
        return (raw in allowed
                or raw.lower() in [str(v).strip().lower() for v in labels.values()])
    if kind == "multi":
        joiner = row.get("joiner") or ","
        tokens = [t.strip() for t in (raw.split(joiner) if joiner in raw else raw.split(","))]
        picked = [t for t in tokens if t]
        if not picked:
            return False
        for tok in picked:
            if not (tok.lower() in [a.lower() for a in allowed]
                    or tok.lower() in [str(v).strip().lower() for v in labels.values()]):
                return False
        return True
    return True


def _operator_driver_answers(contract: dict, driver: pathlib.Path) -> dict[str, str]:
    # The one question file is the driver's answerable set: every row is one
    # answer, so its ids are the atomic ids the driver accepts today.
    schema_path = (driver.parent.parent / "intake" / "interview-app"
                   / "pages" / "questions.json")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        rows = [r for r in schema.get("questions", [])
                if isinstance(r, dict) and isinstance(r.get("id"), str)]
        driver_ids = {row["id"] for row in rows}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(f"canonical intake question schema is unavailable: {exc}") from exc
    # PD-927: a one-question-per-message bank answers ATOMIC subfield ids, and
    # the driver resolves --answer against that atomic sequence too. Accept the
    # same ids here or a caller cannot supply the very turns the turn gate
    # requires -- the refusal at :1102 was this whitelist being too narrow, not
    # the gate being too broad. Merged parents stay answerable as well.
    for row in rows:
        subfields = row.get("subfields")
        if isinstance(subfields, dict):
            driver_ids.update(k for k in subfields if isinstance(k, str))
    # The driver permits this typed merged-turn subfield directly.
    driver_ids.add("pitch_included")
    row_by_id = {row["id"]: row for row in rows}

    supplied = contract["answers"]
    answers: dict[str, str] = {}
    unknown: list[str] = []
    notes_lines: list[str] = []
    # Pass 1: today's rows (and the brief alias) exactly as before, except a
    # value that does not fit its row's choices (old contracts carry prose
    # under ids that are enum rows today, e.g. goal): the row is left unset
    # so the driver recommends, and the words go to client_notes.
    for key, value in supplied.items():
        if key in _OPERATOR_ANSWER_IGNORED:
            continue
        target = _OPERATOR_ANSWER_ALIASES.get(key, key)
        if target not in driver_ids:
            continue
        row = row_by_id.get(target)
        if row is not None and value is not None and str(value).strip() \
                and not _operator_value_fits(row, str(value)):
            notes_lines.append(f"{key}: {value}")
            continue
        prior = answers.get(target)
        if prior is not None and prior != value:
            raise ValueError(f"operator contract answers conflict after mapping: {key} -> {target}")
        answers[target] = value
    # Pass 2: old-bank ids from the compatibility table. Today's rows win;
    # an old answer that fits its row joins it, anything else is preserved
    # word for word in client_notes under its old id as the plain label.
    for key, value in supplied.items():
        if key in _OPERATOR_ANSWER_IGNORED:
            continue
        if _OPERATOR_ANSWER_ALIASES.get(key, key) in driver_ids and key not in _OPERATOR_ANSWER_COMPAT:
            continue
        entry = _OPERATOR_ANSWER_COMPAT.get(key)
        if entry is None:
            unknown.append(key)
            continue
        text = "" if value is None else str(value)
        if not text.strip():
            continue
        if key == "interview_depth":
            # kept as a pseudo-answer so drive_operator_contract can still
            # conflict-check it against the contract's interview_depth
            answers.setdefault(key, value)
            notes_lines.append(f"{key}: {text}")
            continue
        target, _reason = entry
        if target is not None and target in row_by_id and _operator_value_fits(row_by_id[target], text):
            prior = answers.get(target)
            if prior is None:
                answers[target] = value
                continue
            if prior == value:
                continue
        # Merged turns carry labelled parts ("audience: ...; goal: ..."): a
        # part whose subkey is a row today fills that row when it fits and
        # the row is still unset. The whole value still goes to the notes
        # below, word for word -- filling a row never replaces preservation.
        for segment in text.split(";"):
            subkey, sep, subvalue = segment.partition(":")
            if not sep:
                continue
            subkey = subkey.strip()
            subvalue = subvalue.strip()
            if not subvalue:
                continue
            sub_entry = _OPERATOR_ANSWER_COMPAT.get(subkey)
            sub_target = sub_entry[0] if sub_entry else subkey
            if sub_target in row_by_id and sub_target not in answers \
                    and _operator_value_fits(row_by_id[sub_target], subvalue):
                answers[sub_target] = subvalue
        notes_lines.append(f"{key}: {text}")
    if unknown:
        raise ValueError("operator contract has unsupported answer keys: " + ", ".join(sorted(unknown)))
    if notes_lines:
        prior_notes = answers.get("client_notes")
        head = str(prior_notes).rstrip("\n") + "\n" if prior_notes and str(prior_notes).strip() else ""
        answers["client_notes"] = head + "\n".join(notes_lines)
    return answers


def _operator_question_rows(driver: pathlib.Path) -> list[dict]:
    """The driver's rows, in the driver's order, from the one question file."""
    schema_path = (driver.parent.parent / "intake" / "interview-app"
                   / "pages" / "questions.json")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError(f"canonical intake question schema is unavailable: {exc}") from exc
    rows = [r for r in schema.get("questions", []) if isinstance(r, dict) and isinstance(r.get("id"), str)]
    return sorted(rows, key=lambda r: r.get("order", 999))


def _operator_truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() not in ("", "no", "false", "none", "0")


def _operator_row_active(row: dict, answers: dict) -> bool:
    """should_ask() from the driver, against the simulated answers."""
    cond = row.get("conditional_on")
    if cond:
        if "any" in cond:
            # One of several conditions is enough (the material box); every
            # conditional_on reader handles this shape the same way.
            if not any(_operator_row_active({"conditional_on": c}, answers)
                       for c in cond.get("any") or []):
                return False
        else:
            val = answers.get(cond.get("id", ""))
            if "equals" in cond and val != cond.get("equals"):
                return False
            if "in" in cond and val not in cond.get("in", []):
                return False
            if "truthy" in cond and not _operator_truthy(val):
                return False
    ask_if = row.get("ask_if")
    if ask_if and row.get("ask_only_if_previously_wanted"):
        ask_if = None
    if ask_if:
        val = answers.get(ask_if.get("question_id", ""))
        if "equals" in ask_if and val != ask_if["equals"]:
            return False
        if "contains" in ask_if and not (isinstance(val, str) and ask_if["contains"] in val):
            return False
        if "contains_any" in ask_if and not (isinstance(val, str) and any(t in val for t in ask_if["contains_any"])):
            return False
        if "truthy" in ask_if and not val:
            return False
    return True


def _operator_rec_value(row: dict, answers: dict):
    """_rec_state() from the driver: on_file/ready rules count as unmet in
    chat (no helper source); every part of a rule must hold."""
    for rule in row.get("recommended_when") or []:
        if not isinstance(rule, dict):
            continue
        ok = True
        if rule.get("on_file"):
            ok = False
        if rule.get("ready"):
            ok = False
        if rule.get("id"):
            val = str(answers.get(rule["id"], "") or "")
            if rule.get("in"):
                ok = ok and val.lower() in [str(x).lower() for x in rule["in"]]
            else:
                ok = ok and val.lower() == str(rule.get("equals", "")).lower()
        if ok:
            return rule.get("value")
    recommended = row.get("recommended")
    if isinstance(recommended, dict) or recommended is None:
        return None
    return recommended


def _operator_mapped_deliverables(contract: dict, rows: list[dict]) -> str:
    row = next((r for r in rows if r.get("id") == "deliverables"), None)
    allowed = [str(a) for a in (row.get("allowed_values") or [])] if row else []
    if not allowed:
        return ""
    tokens = set()
    for part in str(contract.get("deliverable_set") or "").split(","):
        token = part.strip().lower()
        if token in allowed:
            tokens.add(token)
    # Pages labels: script is "Speaker script and teleprompter", voice is the
    # audio recording. The remaining contract wants have no pages row and
    # stay only in the signed receipt.
    if contract.get("want_teleprompter") == "yes" or contract.get("want_speech_script") == "yes":
        tokens.add("script")
    if contract.get("want_audio_deliverable") == "yes":
        tokens.add("voice")
    if contract.get("want_sales_checkout") == "yes":
        tokens.add("sales_checkout")
    elif contract.get("want_sales_checkout") == "no":
        tokens.discard("sales_checkout")
    if contract.get("want_vsl_page") == "yes":
        tokens.add("vsl_page")
    elif contract.get("want_vsl_page") == "no":
        tokens.discard("vsl_page")
    return ", ".join(a for a in allowed if a in tokens)


def _resolve_operator_rows(contract: dict, supplied: dict, rows: list[dict],
                           seeded: dict) -> dict[str, str]:
    """Resolve every row the driver will ask, before any write.

    Priority per row: already-recorded (resume) > contract answer > contract
    top-level mapping > the row's recommended value > empty for an optional
    row. A required row with none of those is refused here, so a missing
    answer leaves no receipt, ledger or intake behind. Hidden rows and
    with-rows the driver fills itself are simulated the way the driver
    fills them, because later conditionals read their values.
    """
    row_ids = {r["id"] for r in rows}
    resolved: dict[str, str] = {}
    for source in (
        {"presentation_type": contract.get("presentation_type"),
         "run_mode": contract.get("run_mode"),
         "title": contract.get("title"),
         # the old bank never asked a topic row; the contract's declared
         # title is the topic source an old contract carries (a supplied
         # topic answer still wins: `supplied` is applied after this map)
         "topic": contract.get("title"),
         "deliverables": _operator_mapped_deliverables(contract, rows) or None},
        supplied,
    ):
        for key, value in (source or {}).items():
            if key in row_ids and value is not None:
                resolved[key] = str(value)
    sim: dict[str, str] = {str(k): str(v) for k, v in (seeded or {}).items()}
    answers: dict[str, str] = {}
    missing: list[str] = []
    by_id = {r["id"]: r for r in rows}
    for row in rows:
        qid = row["id"]
        if qid in sim:
            answers[qid] = sim[qid]
            continue
        if row.get("hidden"):
            if qid == "needs_offer":
                val = "yes" if (sim.get("goal") == "buy_offer"
                                or sim.get("presentation_type") == "signature") else "no"
            elif row.get("from_tick"):
                ticks = [t.strip() for t in str(sim.get("deliverables") or "").split(",")]
                val = "yes" if row["from_tick"] in ticks else "no"
            else:
                val = ""
            sim[qid] = val
            continue
        if not _operator_row_active(row, sim):
            continue
        if row.get("with") and row.get("box_prompts"):
            root_value = sim.get(row["with"])
            if root_value is not None and not row["box_prompts"].get(str(root_value)):
                if qid == "cta_action":
                    labels = (by_id.get(row["with"]) or {}).get("value_labels") or {}
                    val = str(labels.get(root_value, root_value))
                else:
                    val = ""
                sim[qid] = val
                continue
        val = resolved.get(qid)
        if val is None or (not val.strip() and row.get("required")):
            rec = _operator_rec_value(row, sim)
            if rec is not None and str(rec).strip() != "":
                val = str(rec)
            elif not row.get("required"):
                val = ""
            else:
                missing.append(qid)
                sim[qid] = ""
                continue
        answers[qid] = val
        sim[qid] = val
    if missing:
        raise ValueError("operator contract missing required answers: " + ", ".join(missing))
    return answers


def verify_operator_contract_receipt(envelope: dict, *, secret: str | None = None) -> dict:
    """Verify the CC-issued HMAC envelope before any local intake write."""
    if not isinstance(envelope, dict) or envelope.get("receipt_version") != 1:
        raise ValueError("operator contract receipt version is invalid")
    contract = envelope.get("contract")
    supplied = envelope.get("receipt_hmac")
    key = (secret if secret is not None else os.environ.get("WEBHOOK_SECRET", "")).encode("utf-8")
    if not key or not isinstance(contract, dict) or not isinstance(supplied, str):
        raise ValueError("operator contract receipt is unsigned")
    expected = hmac.new(key, _canonical_contract_bytes(contract), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise ValueError("operator contract receipt signature is invalid")
    return contract


def _verified_operator_model_plan(contract: dict) -> dict:
    """Confirm the driver's supported profile projection retained this contract.

    The resource profile is the sole cross-worker model-plan store. A sealed
    intake field is provenance, not a routing override, so a missing or
    different profile plan must refuse before launcher/model-plan gating can
    silently use a department default. This function only reads that durable
    projection; it never writes credentials, profiles, or ledger entries.
    """
    pj = _load_presentation_job()
    if pj is None:
        raise RuntimeError("presentation_job is not reachable for model-plan verification")
    try:
        import importlib as _importlib
        profile_mod = _importlib.import_module("presentation_job.resource_profile")
        router = _importlib.import_module("presentation_job.model_router")
    except ImportError as exc:
        raise RuntimeError(f"presentation model-plan modules are unavailable: {exc}") from exc
    raw = str(contract["workhorse_model"])
    model, provider = raw.split("@", 1)
    profile = profile_mod.load_profile()
    slot = router.plan_slot(router.model_plan(profile), "workhorse")
    if slot != {"provider": provider, "model": model}:
        raise RuntimeError(
            "authenticated operator workhorse was not retained by the supported "
            f"resource profile (expected {provider}/{model}, got {slot!r})")
    return {"provider": provider, "model": model,
            "run_mode": str(contract["run_mode"])}


def _operator_driver_answer(driver: pathlib.Path, rd: pathlib.Path,
                            question_id: str, text: str) -> subprocess.CompletedProcess:
    """One answer turn, stamped as the operator-contract provenance class.

    PD-107: every answer this path records declares where it came from, so
    PD-004b's proof can accept it under `enforce` instead of finding an answer
    with no client message behind it. The receipt the caller already wrote
    (working/interview/operator_contract.json) carries the `receipt_hmac` the
    driver hashes into each entry.

    A driver built before PD-004b does not know the flag yet -- this branch
    gets PD-004b from another lane. That one exact "unrecognized arguments"
    refusal is replayed without the flag; anything else still fails the caller.
    Remove the replay once PD-004b is in main.
    """
    argv = [sys.executable, str(driver), "--run-dir", str(rd),
            "--answer", str(question_id), str(text)]
    proc = subprocess.run(argv + ["--operator-contract"],
                          text=True, capture_output=True, check=False)
    stderr = proc.stderr or ""
    if (proc.returncode == 2 and "unrecognized arguments" in stderr
            and "--operator-contract" in stderr):
        proc = subprocess.run(argv, text=True, capture_output=True, check=False)
    return proc

def _operator_default_acceptance(driver: pathlib.Path, rd: pathlib.Path,
                                 owner_msg_id: str) -> subprocess.CompletedProcess:
    """Answer PD-013's review turn with the owner's real acceptance message.

    `--accept-default`/`--answer defaults_review` requires `--owner-msg-id` (a
    crafted acceptance is a forged approval), so this call carries the id the
    signed contract transported -- never `--operator-contract`, which would be
    the one-flag-not-both refusal.
    """
    argv = [sys.executable, str(driver), "--run-dir", str(rd),
            "--answer", "defaults_review", "good",
            "--owner-msg-id", str(owner_msg_id)]
    return subprocess.run(argv, text=True, capture_output=True, check=False)

def _stamp_defaults_review_turn(rd: pathlib.Path) -> None:
    """Mark the QUICK review turn as the acceptance ACTION, not an answer.

    PD-013's review turn stores the same owner message id the driver stamped on
    every defaulted entry. PD-004b's reuse rule allows that id on `defaulted`
    rows but rejects a second non-defaulted row carrying it, so the review row
    itself would fail the proof even though every defaulted answer is proven.
    The review row is bookkeeping for an action, not a client answer; the
    proof module already exempts `source: "derived"`. Only that one row is
    touched -- no defaulted entry's `default_accepted_msg_id` changes.
    """
    ledger_path = rd / "working" / "interview" / "intake_ledger.json"
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    entries = ledger.get("entries") if isinstance(ledger, dict) else None
    review = entries.get("defaults_review") if isinstance(entries, dict) else None
    if isinstance(review, dict) and review.get("accepted"):
        review["source"] = "derived"
        ledger_path.write_text(json.dumps(ledger, indent=2), encoding="utf-8")

def _verify_operator_acceptance_message(rd: pathlib.Path, acceptance: dict) -> None:
    """Require the signed acceptance message to already exist in run evidence.

    PD-004b's `resolve_owner_message` reads
    `working/interview/inbound_messages.jsonl`, written by the channel that
    actually received the message. The bridge never writes that file: a contract
    that merely NAMES a message is not proof the client sent it. This function
    reads the existing evidence and requires the id, chat and text to match
    before the id is passed to the driver; absent or different evidence is a
    refusal, never a synthesized row.
    """
    msg_id = str(acceptance.get("msg_id") or "").strip()
    if not msg_id:
        raise ValueError("operator contract default_acceptance msg_id is empty")
    path = rd / "working" / "interview" / "inbound_messages.jsonl"
    want_chat = str(acceptance.get("chat_id") or "").strip()
    want_text = str(acceptance.get("text") or "")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(row, dict) or str(row.get("msg_id") or "").strip() != msg_id:
            continue
        if str(row.get("chat_id") or "").strip() != want_chat:
            raise ValueError(
                "operator contract default_acceptance chat does not match the "
                "inbound message")
        if " ".join(str(row.get("text") or "").split()) != " ".join(want_text.split()):
            raise ValueError(
                "operator contract default_acceptance text does not match the "
                "inbound message")
        return
    raise ValueError(
        "operator contract default_acceptance message is not present in this "
        "run's inbound evidence; refusing to synthesize a client approval")

def _stamp_operator_contract_mirrors(rd: pathlib.Path,
                                     receipt_path: pathlib.Path) -> None:
    """Declare the run-mode mirror this contract caused.

    PD-004b's driver derives `run_mode`/`RUN_MODE` from the resource_plan
    answer and records it as `source: "deck-intake-driver"`. Its proof exempts
    only `source: "derived"`, so under `enforce` that derived mirror is the one
    row nothing can prove and `--complete` exits 6. The value itself came from
    this authenticated contract, so the bridge records the class the proof can
    check instead of leaving a false 'no client message' finding. Only these
    two keys are touched; every answer the driver already stamped keeps its
    own provenance.
    """
    ledger_path = rd / "working" / "interview" / "intake_ledger.json"
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    entries = ledger.get("entries") if isinstance(ledger, dict) else None
    if not isinstance(entries, dict):
        return
    try:
        receipt_sha = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
    except OSError:
        return
    changed = False
    for key in ("run_mode", "RUN_MODE"):
        entry = entries.get(key)
        if (isinstance(entry, dict) and entry.get("source") == "deck-intake-driver"
                and not entry.get("skipped")
                and not isinstance(entry.get("value"), (dict, list))):
            entry["source"] = "operator-contract"
            entry["contract_sha256"] = receipt_sha
            changed = True
    if changed:
        ledger_path.write_text(json.dumps(ledger, indent=2), encoding="utf-8")

def _driver_stderr(proc) -> str:
    """The driver's refusal text, whichever stream it used.

    PD-927: `--complete` prints its "incomplete" refusal as JSON on STDOUT and
    writes nothing to stderr, so a caller that reported only stderr reported an
    empty reason. Prefer stderr when it carries something (real crashes), else
    fall back to the tail of stdout.
    """
    return (proc.stderr or "").strip()[-500:] or (proc.stdout or "").strip()[-500:]

def drive_operator_contract(contract: dict, run_dir: pathlib.Path, *,
                            driver_path: pathlib.Path | None = None,
                            launch: bool = True,
                            receipt_hmac: str | None = None) -> dict:
    """Run a CC-authenticated operator contract through the normal local path.

    It writes a compact immutable receipt, invokes the real turn-gated driver
    for each server-validated answer, then delegates to `_drive_submission`.
    `launch=False` is only for offline integration tests; production callers
    use the bridge/lease/launcher path and never invoke the engine directly.
    """
    contract = validate_operator_contract(contract)
    rd = pathlib.Path(run_dir).expanduser().resolve()
    driver = pathlib.Path(driver_path or _driver_path())
    # Validate every supplied answer against the installed canonical driver
    # before creating the receipt or any partial intake artifact.
    answers = _operator_driver_answers(contract, driver)
    # PD-013: the pace decision is a separate axis from run_mode. Today's
    # driver has no pace turn (recommended answers fill the rows), so the
    # declaration is only checked for conflict here, never sent as an answer.
    depth = contract.get("interview_depth")
    if depth:
        depth_text = "QUICK" if depth == "quick" else "IN-DEPTH"
        declared = answers.get("interview_depth")
        if declared is not None:
            declared_text = str(declared)
            if "standard_mode:" in declared_text:
                declared_text = declared_text.split("standard_mode:", 1)[1].split(";", 1)[0]
            normalized = declared_text.strip().upper().replace("-", "")
            if normalized != depth_text.upper().replace("-", ""):
                raise ValueError(
                    "operator contract interview_depth conflicts with answers.interview_depth")
    # Resolve every row today's driver will ask, in its order, before the
    # receipt or any ledger write: a missing required answer refuses here.
    rows = _operator_question_rows(driver)
    seeded: dict = {}
    _seed_path = rd / "working" / "interview" / "intake_ledger.json"
    if _seed_path.is_file():
        try:
            _seed_ledger = json.loads(_seed_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _seed_ledger = {}
        _entries = _seed_ledger.get("entries") if isinstance(_seed_ledger, dict) else None
        if isinstance(_entries, dict):
            seeded = {k: (v.get("value") if isinstance(v, dict) else v)
                      for k, v in _entries.items()
                      if not str(k).startswith("_") and v is not None}
    resolved_answers = _resolve_operator_rows(contract, answers, rows, seeded)
    acceptance = contract.get("default_acceptance")
    receipt_path = rd / "working" / "interview" / "operator_contract.json"
    contract_sha = hashlib.sha256(_canonical_contract_bytes(contract)).hexdigest()
    existing = receipt_path.is_file()
    sealed_intake = rd / "working" / "copy" / "intake.json"
    ledger_path = rd / "working" / "interview" / "intake_ledger.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.is_file() else {}
    needs_initialization = not (bool(ledger.get("complete")) or ledger.get("status") == "complete")
    if existing:
        try:
            prior = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"operator contract receipt is unreadable: {exc}")
        if (prior.get("contract_sha256") != contract_sha or
                prior.get("receipt_hmac") != receipt_hmac or
                prior.get("task_id") != contract["task_id"] or
                prior.get("execution_id") != contract["execution_id"]):
            raise ValueError("operator contract conflicts with existing run receipt")
    elif (rd / "state.json").exists() or (rd / "working" / "copy" / "intake.json").exists():
        raise ValueError("initialized run lacks an authenticated operator contract receipt")
    else:
        # A session/channel may already have created the run directory and
        # written inbound evidence; the guard above refused anything already
        # initialized, so creating the directory itself is safe to repeat.
        rd.mkdir(parents=True, exist_ok=True)
    # The signed acceptance message must already be the client's real inbound
    # message. The bridge reads that evidence and never writes it. Check before
    # the receipt file so a refused acceptance leaves no artifact behind.
    if acceptance:
        _verify_operator_acceptance_message(rd, acceptance)
    receipt = {
        "version": _OPERATOR_CONTRACT_VERSION,
        "source": "operator-delegated",
        "receipt_version": 1 if receipt_hmac else None,
        # INT-AUTH: persist the EXACT received signed contract body so the
        # AUTH004 verifier (receipt_version 1 + contract dict + HMAC over
        # canonical(contract)) can authenticate it. receipt_hmac is stored
        # unchanged — never re-signed, never recomputed here.
        "contract": contract,
        "receipt_hmac": receipt_hmac,
        "contract_sha256": hashlib.sha256(_canonical_contract_bytes(contract)).hexdigest(),
        "task_id": contract["task_id"],
        "execution_id": contract["execution_id"],
        "title": contract["title"],
        "contract_fields": {k: contract[k] for k in (
            "presentation_type", "run_mode", "workhorse_model", "slide_count",
            "pitch_included", "want_sales_checkout", "want_vsl_page")},
    }
    if not existing:
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    # Answer the rows today's driver asks, in the driver's own order: ask
    # --next, answer that one row from the pre-resolved contract answers,
    # repeat until the driver reports every question answered. Resuming a
    # partial transcript needs no bookkeeping here -- --next only ever asks
    # for a row that is not recorded yet.
    if needs_initialization:
        for _turn in range(len(rows) + 10):
            nxt = subprocess.run([sys.executable, str(driver), "--run-dir", str(rd), "--next"],
                                 text=True, capture_output=True, check=False)
            if nxt.returncode:
                raise RuntimeError("driver refused next question: " + _driver_stderr(nxt))
            try:
                pending = json.loads(nxt.stdout)
            except ValueError:
                pending = None
            pending_id = (pending.get("question_id") or pending.get("id")) if isinstance(pending, dict) else None
            if not pending_id or (isinstance(pending, dict) and pending.get("status") == "complete"):
                break
            if pending_id == "defaults_review":
                # PD-013: a QUICK interview on an older driver ends with one
                # review turn listing every default. `--complete` will refuse
                # the unproven defaults under `enforce`, so accept them
                # through the real owner message the signed contract
                # transported. No acceptance message -> refuse; never invent.
                if not acceptance:
                    raise RuntimeError(
                        "driver completion refused: QUICK defaults require a signed "
                        "owner default_acceptance message; refusing to fabricate one")
                accepted = _operator_default_acceptance(driver, rd, acceptance["msg_id"])
                if accepted.returncode:
                    raise RuntimeError("driver refused defaults acceptance: " +
                                       _driver_stderr(accepted))
                _stamp_defaults_review_turn(rd)
                continue
            text = resolved_answers.get(pending_id)
            if text is None:
                rec = pending.get("recommended") if isinstance(pending, dict) else None
                if rec is not None:
                    text = str(rec)
                else:
                    raise RuntimeError(
                        "driver asked %s but the operator contract has no answer for it"
                        % pending_id)
            proc = _operator_driver_answer(driver, rd, pending_id, text)
            if proc.returncode:
                raise RuntimeError("driver refused %s: %s" % (pending_id, _driver_stderr(proc)))
        else:
            raise RuntimeError("driver did not finish the interview within the question file")
        _stamp_operator_contract_mirrors(rd, receipt_path)
        proc = subprocess.run([sys.executable, str(driver), "--run-dir", str(rd), "--complete"],
                              text=True, capture_output=True, check=False)
        if proc.returncode:
            # PD-927: the driver prints a refusal as JSON on STDOUT (stderr is
            # empty), so reporting only stderr reported an empty reason. Name
            # the refusal the driver actually gave; END008 adds the structured
            # missing/unproven fields without discarding the driver's own
            # error text.
            detail = (proc.stderr or "")[-500:]
            try:
                payload = json.loads(proc.stdout)
            except (ValueError, TypeError):
                payload = None
            if isinstance(payload, dict):
                error = str(payload.get("error") or "").strip()
                findings = " | ".join(map(str, payload.get("findings") or []))
                missing = payload.get("missing")
                unproven = payload.get("unproven_questions")
                pieces = []
                if missing:
                    pieces.append("operator contract is incomplete")
                elif unproven:
                    pieces.append("operator contract provenance refused")
                if error:
                    pieces.append(error)
                if missing:
                    pieces.append("missing turns: " + ", ".join(map(str, missing)))
                elif unproven:
                    pieces.append("unproven: " + ", ".join(map(str, unproven)))
                    if findings:
                        pieces.append("findings: " + findings)
                elif findings and not error:
                    pieces.append(findings)
                if pieces:
                    detail = "; ".join(pieces)
            if not detail:
                detail = _driver_stderr(proc)
            raise RuntimeError("driver completion refused: " + detail)
    # The direct CC bridge bypasses scheduler shells, so load their sanctioned
    # selected-box environment before the launcher/model consumers run.
    launch_environment = _load_operator_launch_environment()
    # The driver is the sole intake writer. Verify the separately durable
    # model-plan projection before the bridge can hand this run to launcher.
    # The sealed intake remains driver-owned and is never amended here.
    model_selection = _verified_operator_model_plan(contract)
    intake_path = sealed_intake
    intake = json.loads(intake_path.read_text(encoding="utf-8"))
    intake["cc_task_id"] = contract["task_id"]
    intake["cc_execution_id"] = contract["execution_id"]
    if not launch:
        return {"run_dir": str(rd), "receipt": str(receipt_path),
                "driver_complete": True, "model_selection": model_selection,
                "launch_environment": launch_environment}
    if _ll is None:
        raise RuntimeError("launch_ledger.py is not importable")
    # PD-TEST-036: a same-contract recovery after the reviewed PD034 launcher
    # repair reopens only its recorded obsolete webinar/type refusal. The
    # ledger function preserves the prior block and never resets retry budget.
    session_id = "operator-" + contract["task_id"]
    prior = _ll.load(rd, session_id)
    if prior is not None:
        _ll.reopen_verified_operator_repair(
            rd, session_id, prior, task_id=contract["task_id"],
            contract_sha256=receipt["contract_sha256"],
            repair_key="pd034-presentation-type-launcher")
    stamp_requester(intake)
    # Do not overwrite the driver record: requester resolution must have been
    # available before completion, otherwise resolve_intake correctly refuses.
    if not intake.get("requester_chat_id"):
        raise RuntimeError("no sanctioned operator requester is configured")
    policy = _retry_policy()
    report = _drive_submission(rd, intake, session_id, policy, False)
    return {"run_dir": str(rd), "receipt": str(receipt_path),
            "model_selection": model_selection, "launch_environment": launch_environment,
            "bridge": report}



# ---- subcommand: mint (Fix 63: moved from the deprecated intake-miniapp ------
#      bridge; --company-id duplicate-argument bug repaired — only the
#      required=True instance is kept)

def _payload_needs_dual_page(payload) -> bool:
    """True when the payload is the new question set, which only the dual-set
    page can show (screen/with/hidden row marks, an `any` conditional, or a
    `multi` kind — none of which the old page reads)."""
    if not isinstance(payload, dict):
        return False
    if payload.get("source") == "pages/questions.json":
        return True
    for q in payload.get("questions") or []:
        if not isinstance(q, dict):
            continue
        cond = q.get("conditional_on") or {}
        if (q.get("screen") or q.get("with") or q.get("hidden")
                or q.get("kind") == "multi" or "any" in cond):
            return True
    return False


def _mint_session(worker_url: str, *, token: str, run_id: str, box_id: str,
                  company_id: str, installation_id: str, presentation_id: str,
                  questions_payload: dict, confirm_code: bool = False,
                  recipient_chat_id: str | None = None,
                  ttl_days: float | None = None) -> tuple[int, dict]:
    """POST /api/sessions — the single mint call both `mint` and `new` use.

    Returns (rc, response dict). rc 0 means the worker minted a session; the
    dict carries the machine-usable bits (token / session_id / capability_url
    plus `reused: true` when the worker matched an existing open session).
    Never echoes the admin token.
    """
    body = {
        # PRES-009: the caller's --run-id is DISPLAY-ONLY. The worker mints the
        # durable company/installation/presentation/run tuple server-side; the
        # tenant ids name WHO and WHICH deck this intake feeds and are required.
        "run_id": run_id,
        "box_id": box_id,
        "company_id": company_id,
        "installation_id": installation_id,
        "presentation_id": presentation_id,
        "questions_payload": questions_payload,
        "want_confirm_code": bool(confirm_code),
    }
    if recipient_chat_id:
        body["recipient_chat_id"] = recipient_chat_id
    if ttl_days:
        body["ttl_days"] = ttl_days
    status, resp = _http("POST", worker_url.rstrip("/") + "/api/sessions",
                         token=token, body=body)
    if status not in (200, 201):
        return 3, {"error": f"mint failed (HTTP {status}): {resp.get('error')}"}
    out = {
        "token": resp.get("token"),
        "session_id": resp.get("session_id"),
        "capability_url": resp.get("capability_url"),
        "dual_set_page": resp.get("dual_set_page") is True,
        "reused": resp.get("reused", False),
        "run_id": resp.get("run_id"),
        "intake_session_id": resp.get("intake_session_id"),
        "company_id": resp.get("company_id"),
        "installation_id": resp.get("installation_id"),
        "presentation_id": resp.get("presentation_id"),
    }
    if resp.get("confirm_code"):
        out["confirm_code"] = resp["confirm_code"]  # box speaks this in chat if used
    # R58 gate: a new-set payload may be handed out as a link only when the
    # worker's mint answer says its served page shows both sets. An old
    # worker (or a roll-back to one) lacks the word: hand out no link, no
    # token, and send the person to the chat interview — the deck-intake
    # driver, which reads the same question file one question at a time.
    # The worker has no call to end the just-minted session, so none is
    # left linked; it expires unused and its token is never printed.
    if _payload_needs_dual_page(questions_payload) and not out["dual_set_page"]:
        return 4, {"error": (
            "no interview link was sent: the interview page that answered "
            "does not show the new questions. Do this interview in chat "
            "instead, one question at a time, with "
            "scripts/deck-intake-driver.py (the chat driver), which reads "
            "the same question file.")}
    return 0, out


def cmd_mint(args) -> int:
    """Open a hosted intake session and print the capability link."""
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    if not admin:
        print("error: INTAKE_ADMIN_TOKEN not set in env (box→worker auth)",
              file=sys.stderr)
        return 2
    payload = json.loads(pathlib.Path(args.questions).read_text(encoding="utf-8"))
    rc, out = _mint_session(
        args.worker_url, token=admin, run_id=args.run_id, box_id=args.box_id,
        company_id=args.company_id, installation_id=args.installation_id,
        presentation_id=args.presentation_id, questions_payload=payload,
        confirm_code=args.confirm_code, recipient_chat_id=args.recipient_chat_id,
        ttl_days=args.ttl_days)
    if rc != 0:
        print(f"error: {out['error']}", file=sys.stderr)
        return rc
    print(json.dumps(out, indent=2))
    return 0


# ---- subcommand: new (Fix 63) ------------------------------------------------

def _runs_root(cli_value: str) -> pathlib.Path:
    """Root directory for per-presentation run dirs.

    Resolution: --runs-dir CLI flag, then PRESENTATIONS_RUNS_DIR env, then a
    `runs` directory beside the interview-app root (relative to this bridge).
    """
    if cli_value:
        return pathlib.Path(cli_value).expanduser()
    env = os.environ.get("PRESENTATIONS_RUNS_DIR", "").strip()
    if env:
        return pathlib.Path(env).expanduser()
    return HERE.parent.parent / "runs"


def _build_questions_payload(presentation_id: str) -> dict:
    """Build the questions payload via the interview-app payload builder.

    Runs payload/build_questions_payload.py (sibling of the bridge dir) as a
    subprocess writing to a temp file, reads the JSON back, and removes the
    temp file. Raises RuntimeError on failure.
    """
    builder = HERE.parent / "payload" / "build_questions_payload.py"
    if not builder.is_file():
        raise RuntimeError(f"questions payload builder not found: {builder}")
    fd, tmp_name = tempfile.mkstemp(prefix="questions_payload_", suffix=".json")
    os.close(fd)
    tmp = pathlib.Path(tmp_name)
    try:
        proc = subprocess.run(
            [sys.executable, str(builder), "--run-id", presentation_id,
             "--out", str(tmp)],
            capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(
                f"build_questions_payload.py failed (rc {proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()[:300]}")
        return json.loads(tmp.read_text(encoding="utf-8"))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _write_session_record(run_dir: pathlib.Path, record: dict) -> None:
    (run_dir / "session.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8")


def _read_session_record(runs_root: pathlib.Path, presentation_id: str) -> dict:
    rec_path = runs_root / presentation_id / "session.json"
    if not rec_path.is_file():
        raise RuntimeError(
            f"no session record at {rec_path} — was this session created by "
            f"`intake_bridge.py new`?")
    return json.loads(rec_path.read_text(encoding="utf-8"))


def cmd_new(args) -> int:
    """Fix 63: start a NEW interview session for a fresh deck request.

    Generates a fresh presentation_id (uuid4, never reused), builds the
    questions payload from the canonical JSONs, mints the hosted session,
    creates an empty run directory named after the presentation_id, stores
    session.json inside it (so `resume` can resolve the worker session id),
    and prints the client's interview link.

    If the worker reports `reused: true`, that is an error: a brand-new deck
    request must never inherit an old session. A new presentation_id is
    generated and mint is retried (max 3 attempts).
    """
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    if not admin:
        print("error: INTAKE_ADMIN_TOKEN not set in env (box→worker auth)",
              file=sys.stderr)
        return 2
    runs_root = _runs_root(args.runs_dir)
    try:
        runs_root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"error: cannot create runs root {runs_root}: {e}", file=sys.stderr)
        return 2
    box_id = os.environ.get("INTAKE_BOX_ID", "").strip() or "fleet-box"
    for attempt in range(1, 4):
        presentation_id = str(uuid.uuid4())
        try:
            payload = _build_questions_payload(presentation_id)
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        rc, out = _mint_session(
            args.worker_url, token=admin, run_id=args.title, box_id=box_id,
            company_id=args.company_id, installation_id=args.installation_id,
            presentation_id=presentation_id, questions_payload=payload,
            confirm_code=getattr(args, "confirm_code", False),
            recipient_chat_id=args.recipient_chat_id)
        if rc != 0:
            print(f"error: {out['error']}", file=sys.stderr)
            return rc
        if out.get("reused"):
            print(f"warning: attempt {attempt}: worker reused an existing session "
                  f"for presentation_id {presentation_id}; generating a fresh id "
                  f"and retrying", file=sys.stderr)
            continue
        run_dir = runs_root / presentation_id
        try:
            run_dir.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            print(f"error: run dir already exists: {run_dir}", file=sys.stderr)
            return 6
        except OSError as e:
            print(f"error: cannot create run dir {run_dir}: {e}", file=sys.stderr)
            return 6
        record = {
            "presentation_id": presentation_id,
            "session_id": out.get("session_id"),
            "intake_session_id": out.get("intake_session_id"),
            "token": out.get("token"),
            "capability_url": out.get("capability_url"),
            "title": args.title,
            "company_id": args.company_id,
            "installation_id": args.installation_id,
            "created_at": int(time.time()),
            # U24: only an interview whose questions include `look` buys look samples
            "has_look": _payload_has_look(payload),
        }
        _write_session_record(run_dir, record)
        print(f"Interview link: {out.get('capability_url') or ''}")
        print(f"presentation_id: {presentation_id}")
        print(f"session_id: {out.get('session_id')}")
        print(f"run_dir: {run_dir}")
        print(f"title: {args.title}")
        # PD-106: the box speaks the code to the client in chat, so it prints on
        # its own line (never inside the JSON blob) and only when one was minted.
        if out.get("confirm_code"):
            print(f"confirm_code: {out['confirm_code']}")
        return 0
    print("error: mint kept reusing an existing session after 3 attempts",
          file=sys.stderr)
    return 3


# ---- subcommand: resume (Fix 63) ----------------------------------------------

def cmd_resume(args) -> int:
    """Fix 63: re-mint an expired/lost interview link for an existing session.

    The CLI takes --presentation-id (the run-dir key created by `new`). The
    worker's /api/sessions/renew accepts session_id or run_id (not
    presentation_id), so the session.json written by `new` is read to resolve
    the worker's session id. Prints the renewed interview link and stores the
    new token back into session.json.
    """
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    if not admin:
        print("error: INTAKE_ADMIN_TOKEN not set in env (box→worker auth)",
              file=sys.stderr)
        return 2
    runs_root = _runs_root(args.runs_dir)
    try:
        record = _read_session_record(runs_root, args.presentation_id)
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    session_id = record.get("session_id") or ""
    if not session_id:
        print("error: session.json has no session_id; cannot resume",
              file=sys.stderr)
        return 2
    # PD-085: the worker binds a session to its company and answers 403 to a
    # renew that omits or mismatches it. Send the company from the record.
    company_id = record.get("company_id") or ""
    if not company_id:
        print("error: session.json has no company_id; cannot resume",
              file=sys.stderr)
        return 2
    # main() starts the background watch for this tenant.
    args.company_id, args.installation_id = company_id, record.get("installation_id") or ""
    status, resp = _http("POST", args.worker_url.rstrip("/") + "/api/sessions/renew",
                         token=admin,
                         body={"session_id": session_id, "company_id": company_id})
    if status not in (200, 201):
        print(f"error: resume failed (HTTP {status}): {resp.get('error')}",
              file=sys.stderr)
        return 3
    if resp.get("token"):
        record["token"] = resp["token"]
    if resp.get("capability_url"):
        record["capability_url"] = resp["capability_url"]
    try:
        _write_session_record(runs_root / args.presentation_id, record)
    except OSError as e:
        print(f"warning: could not update session.json: {e}", file=sys.stderr)
    print(f"Renewed interview link: {resp.get('capability_url') or ''}")
    print(f"presentation_id: {args.presentation_id}")
    print(f"session_id: {resp.get('session_id') or session_id}")
    return 0


# ---- subcommand: list (Fix 63) ------------------------------------------------

def cmd_list(args) -> int:
    """Fix 63: list interview sessions — worker intakes plus local run dirs.

    Calls GET /api/intake/list (tenant-scoped by --company-id /
    --installation-id, like poll) for finished intakes, then walks the local
    runs root (the same resolution `new` uses). For each local session.json
    prints title, presentation_id, and status (finished when the worker
    reports the session finished, otherwise open).
    """
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    if not admin:
        print("error: INTAKE_ADMIN_TOKEN not set in env (box→worker auth)",
              file=sys.stderr)
        return 2
    url = args.worker_url.rstrip("/") + "/api/intake/list"
    scope = _scoped_query(args)
    if scope:
        url += "?" + scope.lstrip("?&")
    http_status, resp = _http("GET", url, token=admin)
    finished: set = set()
    if http_status == 200:
        for item in resp.get("intakes", []) or []:
            sid = item.get("session_id")
            if sid:
                finished.add(sid)
    else:
        print(f"warning: /api/intake/list failed (HTTP {http_status}): "
              f"{resp.get('error')}; showing local run dirs only",
              file=sys.stderr)
    runs_root = _runs_root(args.runs_dir)
    rows = []
    if runs_root.is_dir():
        for child in sorted(runs_root.iterdir()):
            rec_path = child / "session.json"
            if not child.is_dir() or not rec_path.is_file():
                continue
            try:
                record = json.loads(rec_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rows.append({
                "title": record.get("title") or "(untitled)",
                "presentation_id": record.get("presentation_id") or child.name,
                "status": ("finished" if record.get("session_id") in finished
                           else "open"),
            })
    if not rows:
        print(f"(no local interview sessions under {runs_root})")
        return 0
    print(f"{'title':<40} {'presentation_id':<38} status")
    for row in rows:
        print(f"{str(row['title'])[:40]:<40} {row['presentation_id']:<38} "
              f"{row['status']}")
    return 0


def cmd_operator_contract(args) -> int:
    """Drive a server-validated local operator contract through the normal bridge."""
    contract_path = pathlib.Path(args.contract_file).expanduser().resolve()
    try:
        envelope = json.loads(contract_path.read_text(encoding="utf-8"))
        contract = verify_operator_contract_receipt(envelope)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"status": "invalid_operator_contract", "error": str(exc)}), file=sys.stderr)
        return 2
    try:
        report = drive_operator_contract(contract, pathlib.Path(args.run_dir),
                                         launch=not args.no_launch,
                                         receipt_hmac=envelope["receipt_hmac"])
    except (ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "operator_contract_rejected", "error": str(exc)}), file=sys.stderr)
        return 8
    bridge_report = report.get("bridge") if isinstance(report, dict) else None
    rc = int(bridge_report.get("_rc", 0)) if isinstance(bridge_report, dict) else 0
    status = ("worker_acknowledged" if rc == 0 else
              "deferred" if rc == 7 else
              "blocked" if rc == 8 else "retry_scheduled")
    print(json.dumps({"status": status, "task_id": contract["task_id"],
                      "execution_id": contract["execution_id"], **report}, sort_keys=True))
    return rc

def cmd_ingest(args) -> int:
    """PRES-008: one submission, driven through the durable states. The return
    code mirrors the submission's DURABLE STATE, never a boolean 'processed':

      0  worker_acknowledged  — handoff COMPLETE (current execution id + live
                                worker start acknowledged)
      2  run-dir record unavailable            -> failed_retryable
      4  board transport unreachable           -> failed_retryable
      5  board card unavailable (ingest None)  -> failed_retryable
      6  engine unavailable                    -> failed_retryable
      7  deferred (launch_pending / backoff /
                claim held / worker 202)      -> stays retryable
      8  blocked_actionable — permanent refusal or exhausted budget
    """
    intake_payload = _fetch_intake(args)
    intake = intake_payload.get("intake") or intake_payload
    intake.setdefault("intake_session_id", args.session_id)

    # fix/deck-type-routing-bypass follow-up, extended by FIX F19: this
    # bridge needs a requester_chat_id stamped into `intake` itself, here,
    # BEFORE intake_writer.write_intake_file() persists it as
    # working/copy/intake.json -- the ONE file the engine's
    # resolve_intake.py reads -- or an app-submitted deck's engine job could
    # never report to the client who submitted it. See stamp_requester()'s
    # own docstring for the full resolution order.
    stamp_requester(intake)

    # PRES-008: per-session directories are the DEFAULT and a shared target
    # directory for multiple submissions is forbidden (see
    # _per_session_dirs_active).
    run_dir = pathlib.Path(args.run_dir).expanduser().resolve()
    if _per_session_dirs_active(args, intakes=1):
        run_dir = run_dir / args.session_id

    policy = _retry_policy()
    if _ll is None:
        print("error: launch_ledger.py not importable — cannot drive durable "
              "submission states (PRES-008)", file=sys.stderr)
        return 2

    global _DEPT_START_URL
    _DEPT_START_URL = args.worker_url  # the fallback posts to the SAME worker

    report = _drive_submission(run_dir, intake, args.session_id, policy,
                               verbose=bool(getattr(args, "verbose", False)))
    rc = report.get("_rc")
    verdict = report.get("verdict")
    print(json.dumps({"status": verdict, "session_id": args.session_id,
                      "run_dir": str(run_dir),
                      "state": (report.get("state") or ""),
                      **{k: v for k, v in report.items()
                         if k not in ("_rc", "verdict")}}),
          file=(sys.stderr if rc else sys.stdout))
    return rc



def _per_session_dirs_active(args, intakes: int = 1) -> bool:
    """PRES-008: per-session directories are the DEFAULT. A legacy opt-out is
    honored ONLY for a root that provably holds one submission — a shared
    target directory for MULTIPLE submissions is forbidden outright (two
    submissions in one run dir would race one lease, one engine pid slot, one
    state document). Returns True when the submission must stamp under
    <run-dir>/<session-id>/."""
    if getattr(args, "per_session_dirs", True):
        return True
    return intakes > 1  # the forbidden shape: opt-out overridden, never shared


def _tenant_scope(args) -> tuple[str, str]:
    """PRES-009 QC repair (F3c): the box's tenant identity for worker scoping.

    Resolution order: explicit CLI args (--company-id/--installation-id) then
    the per-box env (INTAKE_COMPANY_ID / INTAKE_INSTALLATION_ID). Both must be
    present for the bridge to present tenant scope to the worker; with only
    one set the scope is invalid and is NOT sent (the worker then serves only
    pre-tenant flat rows — fail closed, never a half-tuple guess).
    """
    company = str(getattr(args, "company_id", "") or os.environ.get("INTAKE_COMPANY_ID", "") or "")
    installation = str(getattr(args, "installation_id", "") or os.environ.get("INTAKE_INSTALLATION_ID", "") or "")
    return company, installation


def _scoped_query(args) -> str:
    """Query-string fragment carrying the tenant scope, '' when unscoped."""
    company, installation = _tenant_scope(args)
    if company and installation:
        return "?company_id=" + urllib.parse.quote(company, safe="") \
            + "&installation_id=" + urllib.parse.quote(installation, safe="")
    return ""


def _list_intakes(args) -> list:
    """GET /api/intake/list — one page of PENDING finished intakes.

    PRES-023: the worker's list endpoint is a paginated scoped pending index.
    This function follows `truncated`/`cursor` across pages (bounded by
    --max-pages, default 10) so more submissions than one page are ALL
    discovered exactly once per poll, and acks every session this box has in
    its processed checkpoint so the worker removes processed rows from the
    index — discovery cost tracks PENDING work, not history.

    Ack protocol: each processed session is sent as a repeatable
    `ack=<session_id>&stored_at_<session_id>=<stored_at>` pair, so the worker
    can delete the exact index row without any per-row lookup, and no ack is
    dropped by a batch cap. Acks are bounded per REQUEST (MAX_ACKS_PER_POLL,
    200) only by transport sanity — anything left over rides the next poll
    and is reported, never silently discarded.
    """
    admin = os.environ.get("INTAKE_ADMIN_TOKEN", "")
    if not admin:
        print("error: INTAKE_ADMIN_TOKEN not set in env", file=sys.stderr)
        sys.exit(2)
    base = args.worker_url.rstrip("/") + "/api/intake/list"
    intakes: list = []
    cursor = None
    pages = 0
    max_pages = int(getattr(args, "max_pages", 10) or 10)
    # session_id -> stored_at for every processed session still on the index.
    all_acks = _pending_acks(args)
    # Previously-flushed acks whose rows the worker has already removed must
    # not occupy the per-request ack budget forever: on the FIRST request of
    # this poll, the pending listing itself is the ground truth — only ids the
    # worker still reports are acked; anything else is gone from the index and
    # its ack work is complete. Polls before the first listing simply ack
    # nothing (the discovery below feeds the next poll's acks).
    acked: dict = {}
    primed = False
    while True:
        url = base
        params: list[str] = [_scoped_query(args).lstrip("?&")] if _scoped_query(args) else []
        if cursor:
            params.append("cursor=" + urllib.parse.quote(str(cursor)))
        if acked:
            batch = sorted(acked.items())[:MAX_ACKS_PER_POLL]
            for sid, stored_at in batch:
                params.append("ack=" + urllib.parse.quote(str(sid)))
                params.append(f"stored_at_{urllib.parse.quote(str(sid))}={int(stored_at or 0)}")
            for sid, _ in batch:
                acked.pop(sid, None)
        if params:
            url += "?" + "&".join(params)
        status, resp = _http("GET", url, token=admin)
        if status != 200:
            print(f"error: intake list failed (HTTP {status}): {resp.get('error')}", file=sys.stderr)
            sys.exit(3)
        prev_count = len(intakes)
        intakes.extend(resp.get("intakes") or [])
        pages += 1
        if not primed:
            # After the FIRST page of the poll: the pending listing is ground
            # truth — ack exactly the processed ids the index still holds
            # (bounded). Rows already gone never consume the budget, so the
            # ack set cannot wedge on stale entries.
            primed = True
            pending_now = {}
            for it in intakes[prev_count:]:
                sid = str(it.get("session_id") or "")
                if sid and sid in all_acks:
                    pending_now[sid] = all_acks[sid] or it.get("stored_at") or 0
            acked = dict(sorted(pending_now.items())[:MAX_ACKS_PER_POLL])
        if not resp.get("truncated") or not resp.get("cursor"):
            break
        cursor = resp.get("cursor")
        if pages >= max_pages:
            # Unacked remainder stays pending — next poll picks it up. Never
            # silently drop: report the truncation.
            print(json.dumps({"status": "poll_page_budget",
                              "pages": pages, "note": "more pages pending; next poll continues"}),
                  file=sys.stderr)
            break
    # Flush leftover acks (the last page broke out of the loop before another
    # request could carry them): one final ack-only request per bounded batch.
    while acked:
        batch = sorted(acked.items())[:MAX_ACKS_PER_POLL]
        params = [_scoped_query(args).lstrip("?&")] if _scoped_query(args) else []
        for sid, stored_at in batch:
            params.append("ack=" + urllib.parse.quote(str(sid)))
            params.append(f"stored_at_{urllib.parse.quote(str(sid))}={int(stored_at or 0)}")
        for sid, _ in batch:
            acked.pop(sid, None)
        status, resp = _http("GET", base + "?" + "&".join(params), token=admin)
        if status != 200:
            print(f"error: intake list failed (HTTP {status}): {resp.get('error')}", file=sys.stderr)
            sys.exit(3)
    return intakes


# ---- versioned processed checkpoint (PRES-023) ------------------------------
#
# The old ledger was a plain text file rewritten WHOLE on every
# _mark_processed: read set -> add -> write_text(entire set). Two concurrent
# pollers (or a poller and a manual ingest) lost each other's entries, and a
# crash mid-write could truncate the file — silently un-processing sessions.
#
# The checkpoint is now a VERSIONED append: each processed session is one JSON
# line {"session_id", "version", "recorded_at"} with a monotonically
# increasing version, appended (never rewritten). Readers fold the lines into
# the latest state (a session id's PRESENCE is its processed fact — duplicates
# and superseded lines are harmless), and a torn tail line (crash mid-append)
# is skipped, never fatal. Concurrent writers interleave lines; no entry is
# ever lost because nothing is rewritten.

# Max ack pairs sent on ONE list request (transport sanity bound, not a
# correctness bound — the remainder rides the next poll and is reported).
MAX_ACKS_PER_POLL = 200


def _pending_acks(args) -> dict:
    """session_id -> stored_at for every processed session whose row may still
    sit on the worker's pending index. Used to drive the repeatable
    ack=<sid>&stored_at_<sid>=<ts> pairs; entries whose stored_at is unknown
    carry 0 and the worker resolves the row against the index itself."""
    processed = _processed_ledger(args) if _checkpoint_exists(args) else set()
    acks: dict = {}
    for sid in processed:
        acks[str(sid)] = 0
    # Attach a known stored_at when the worker previously reported the row:
    # <poll-ledger>.stored_at.json maps session_id -> stored_at, maintained by
    # the poll loop below. Best-effort — 0 always works.
    meta = pathlib.Path(str(_checkpoint_path(args)) + ".stored_at.json")
    try:
        known = json.loads(meta.read_text())
        if isinstance(known, dict):
            for sid, ts in known.items():
                if str(sid) in acks:
                    acks[str(sid)] = int(ts or 0)
    except (OSError, ValueError):
        pass
    return acks


def _remember_stored_at(args, sid: str, stored_at) -> None:
    meta = pathlib.Path(str(_checkpoint_path(args)) + ".stored_at.json")
    try:
        known = json.loads(meta.read_text())
        if not isinstance(known, dict):
            known = {}
    except (OSError, ValueError):
        known = {}
    known[sid] = int(stored_at or 0)
    # Bounded sidecar: drop ids the checkpoint no longer holds (their rows are
    # long gone from the index, so their stored_at can never be needed).
    try:
        live = _processed_ledger(args)
        known = {k: v for k, v in known.items() if k in live}
    except OSError:
        pass
    try:
        meta.write_text(json.dumps(known, sort_keys=True))
    except OSError:
        pass


def _checkpoint_path(args) -> pathlib.Path:
    return pathlib.Path(getattr(args, "poll_ledger", "") or str(pathlib.Path(getattr(args, "run_dir", ".")) / "poll-checkpoint.jsonl")).expanduser()


def _checkpoint_exists(args) -> bool:
    return _checkpoint_path(args).is_file()


def _processed_ledger(args) -> set:
    """Fold the versioned checkpoint into the set of processed session ids.

    Legacy format support: a plain-text ledger (the pre-PRES-023 format) is
    still readable (whitespace-separated ids) — a legacy file is transparently
    upgraded on the next _mark_processed."""
    led = _checkpoint_path(args)
    try:
        raw = led.read_text()
    except FileNotFoundError:
        return set()
    done: set = set()
    legacy: set = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            try:
                rec = json.loads(line)
                sid = rec.get("session_id")
                if sid:
                    done.add(str(sid))
            except json.JSONDecodeError:
                continue  # torn tail line from a crashed append — skip
        else:
            legacy.update(line.split())
    todo = sorted(legacy - done)
    done |= legacy
    if todo:
        # Upgrade transparently, once per id: this runs on every poll.
        try:
            _append_checkpoint_lines(led, [{"session_id": s, "version": _next_version(done), "recorded_at": 0, "migrated_from": "legacy-ledger"} for s in todo])
        except OSError:
            pass
    return done


def _next_version(done: set) -> int:
    return len(done) + 1


def _append_checkpoint_lines(led: pathlib.Path, records: list) -> None:
    led.parent.mkdir(parents=True, exist_ok=True)
    with open(led, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")


def _mark_processed(args, session_id: str) -> None:
    """Append one versioned checkpoint line (idempotent, append-only — never a
    full rewrite, so concurrent writers and crash-recovery never lose an
    entry)."""
    _append_checkpoint_lines(_checkpoint_path(args), [{
        "session_id": session_id,
        "version": 0,  # folded by readers; monotonic per line order
        "recorded_at": int(time.time()),
        "durable_complete": True,
    }])


def _valid_session_id(sid: object) -> bool:
    """PRES-009: a session id may become a filesystem path segment (per-session
    run dirs) and a poll-ledger token. Accept ONLY opaque ids — 3-64 chars,
    start alphanumeric, then [A-Za-z0-9._-]; never '/', '\\', '..' or control
    characters. The old code appended whatever the worker returned unvalidated:
    a traversal-shaped sid ("../other-run", an absolute path, "a/../b") could
    stamp a run dir OUTSIDE the configured root."""
    if not isinstance(sid, str):
        return False
    if len(sid) < 3 or len(sid) > 64:
        return False
    if "/" in sid or "\\" in sid or "\x00" in sid or ".." in sid:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", sid))


def _shared_dir_forbidden(args, sid: str) -> bool:
    """PRES-009: per-session dirs are OFF and the ledger already holds at least
    one DIFFERENT session — this submission would share its target directory.
    True (forbidden)."""
    processed = _processed_ledger(args)
    return any(other != sid for other in processed)


# ---- how often this box asks "anything new?" ----------------------------------

FAST_POLL_S = 5            # while an interview is open for this box
SLOW_POLL_S = 60           # the rest of the time
QUIET_AFTER_S = 30 * 60    # this long after the last answer, back to the slow pace
LINK_LIFE_S = 7 * 86400    # the worker closes a link after 7 days; stop looking then


def _box_state(args) -> pathlib.Path:
    """This box's notes for one worker and one tenant: `.lock` (a poll is
    running), `.watch` (which watch is current) and one small file per
    submission naming the folder it is built in."""
    try:
        _load_presentation_job()
        base = importlib.import_module("presentation_job.oc_paths").state_dir()
    except (ImportError, ValueError):  # department scripts missing or box paths in conflict
        base = pathlib.Path(args.run_dir).expanduser().resolve()
    key = "|".join((args.worker_url.rstrip("/"), *_tenant_scope(args)))
    state = base / ("intake-poll-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16])
    state.mkdir(parents=True, exist_ok=True)
    return state


@contextlib.contextmanager
def _poll_lock(args, take_over: bool = False):
    """One poll at a time. Yields None when another poll is running, else a
    function that says whether this process is still the current watch.

    take_over=True (the watch) first writes its own name in `.watch`: the watch
    that runs now sees the newer name, ends, and this one waits for its lock."""
    state = _box_state(args)
    current, me = state / ".watch", uuid.uuid4().hex
    with open(state / ".lock", "w", encoding="utf-8") as fh:
        if take_over:
            mine = state / f".watch.{me}"
            mine.write_text(me, encoding="utf-8")
            os.replace(mine, current)
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if take_over else fcntl.LOCK_NB))
        except BlockingIOError:
            yield None
            return

        def still_current() -> bool:
            try:
                return current.read_text(encoding="utf-8") == me
            except OSError:
                return False
        yield still_current


def _submission_home(args, sid: str, run_dir: pathlib.Path) -> pathlib.Path:
    """The folder this submission was first built in. Two pollers given
    different runs folders must never build (and pay for) one submission twice."""
    note = _box_state(args) / sid
    try:
        first = note.read_text(encoding="utf-8")
    except FileNotFoundError:
        first = ""
    if first and pathlib.Path(first).is_dir():
        return pathlib.Path(first)
    note.write_text(str(run_dir), encoding="utf-8")
    return run_dir


def _open_link_records(args, runs_root: pathlib.Path) -> dict:
    """Token -> its session.json record (with `_folder` = the interview folder) for the
    interviews `new` handed out for this tenant that have not been picked up yet.
    Reads local files only; the same rule as `_open_links` always had."""
    done = _processed_ledger(args)
    out = {}
    for path in runs_root.glob("*/session.json"):
        try:
            if time.time() - path.stat().st_mtime > LINK_LIFE_S:
                continue
            rec = json.loads(path.read_text(encoding="utf-8"))
            tenant = (rec.get("company_id"), rec.get("installation_id"))
            if (rec.get("token") and tenant == _tenant_scope(args)
                    and done.isdisjoint((rec.get("session_id"), rec.get("intake_session_id")))):
                row = dict(rec)
                row["_folder"] = str(path.parent)
                out[rec["token"]] = row
        except (OSError, ValueError, AttributeError):
            continue
    return out


def _open_links(args, runs_root: pathlib.Path) -> set:
    """Tokens of the interviews `new` handed out for this tenant that have not
    been picked up yet. Reads local files only."""
    return set(_open_link_records(args, runs_root))


def _look(args, links: dict, now: float) -> None:
    """Ask the worker about one open link, each link at most once a minute.
    A new answer keeps the fast pace; a closed link stops counting. When the
    worker does not answer, nothing changes.

    shortcut: the worker reports WHICH questions are answered, so changing an
    answer does not count as activity; upgrade when it reports a last-answer time."""
    due = [t for t, link in links.items() if not link["closed"] and now - link["looked"] >= SLOW_POLL_S]
    if not due:
        return
    token = min(due, key=lambda t: links[t]["looked"])
    link = links[token]
    link["looked"] = now
    try:
        status, resp = _http("GET", args.worker_url.rstrip("/") + "/api/sessions/"
                             + urllib.parse.quote(token, safe=""), timeout=5)
    except Exception:  # noqa: BLE001 — the worker did not answer: keep the last known state
        return
    if status == 200 and resp.get("answered") != link["answered"]:
        link.update(answered=resp.get("answered"), active=now)
    elif status == 409:  # sent: stay fast until this box has picked it up
        link.update(closed=True, active=now)
    elif status in (404, 410):  # expired or replaced by a newer link
        link.update(closed=True, active=float("-inf"))


# ---- U24: look samples in the interview (R27, AT27, AT70) ------------------------------------
# While an interview with the look question is open:
#   * the look helper reads the answers about once a second; the moment the brand answer
#     (question 9, id brand_primary) is saved it starts 3 sample slides (Sunburst, quality
#     medium, first in the KIE line: governor kind look_sample), polls them every 5 seconds
#     and uploads each picture to the worker as it lands;
#   * "Show me 3 more" is allowed twice: the worker counts it, the helper starts the next 3
#     and never more than 9 pictures;
#   * every paid start is written to the interview folder's ledger before the POST (R5), a
#     saved task id is polled and never sent again (R6), and an open tag after a crash gets
#     one possible_double_pay line and one more start;
#   * the price line in plain words comes from Skill 74's written reference table at run time
#     (no price typed here) and every started sample is counted in the cost guess;
#   * the box also runs U45's runner.interview_helpers.refresh while the interview is open,
#     and runner.interview_helpers.save_cost when the run folder is made.
# Every helper call sits in its own daemon thread and catches its own errors: a failing
# helper never stops the poll or the interview.

LOOK_QUALITY = "medium"            # R20: look samples are made at medium quality
LOOK_SET_SIZE = 3
LOOK_SETS_MAX = 3                  # 3 + "Show me 3 more" twice = 9 pictures at most (R27)
LOOK_MAX_SAMPLES = LOOK_SET_SIZE * LOOK_SETS_MAX
LOOK_KEYS = ("a", "b", "c")
LOOK_POLL_S = 1.0                  # how often the helper reads the interview's answers
LOOK_TASK_POLL_S = 5.0             # R19: first look 5 s after submit, then every 5 s
LOOK_REFUSED_MAX_TRIES = 3         # a plain refusal is retried a few times, then the sample stops
LOOK_REFUSED_BACKOFF_S = 5.0       # first wait after a plain refusal; the wait grows per try
LOOK_WAIT_ESTIMATE_S = 30          # R27 "About [N] seconds" while samples are not ready
LOOK_COST_WAIT_S = 6.0             # bounded wait for U45's save_cost at run-folder time
LOOK_PREVIEW_WIDTH = 640           # uploaded preview width; the full PNG stays in renders/

_LOOK_COLOR_HEX = {
    "navy": "#1F3A5F", "gold": "#C9A24B", "crimson": "#C8104E", "red": "#B3261E",
    "black": "#231F20", "charcoal": "#2E2E2E", "white": "#FFFFFF", "ivory": "#FBF7F4",
    "cream": "#F7F1E6", "green": "#2F6B4F", "sage": "#7A9A7E", "teal": "#1F7A7A",
    "blue": "#2E6B9E", "sky": "#9CC3E0", "pink": "#D98BA4", "blush": "#F4D7DF",
    "purple": "#5B4B8A", "orange": "#D97A2B", "yellow": "#E5C14C", "brown": "#6B4A2F",
    "burgundy": "#7A2033", "silver": "#B9BEC4", "gray": "#8A8A8A", "grey": "#8A8A8A",
}


class _LookRefused(RuntimeError):
    """The picture service clearly refused a start (no task can exist), or the helper stopped."""

    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


class _LookTaskFailed(RuntimeError):
    """A task the picture service took ended with no usable picture."""

    def __init__(self, reason: str, credits=None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.credits = credits


def _scripts_roots():
    roots = []
    env = os.environ.get("PRESENTATIONS_SCRIPTS", "").strip()
    if env:
        roots.append(pathlib.Path(env))
    roots += [HERE.parent.parent.parent / "scripts", HERE.parent.parent / "scripts",
              pathlib.Path.home() / ".openclaw" / "workspace" / "departments" / "Presentations" / "scripts"]
    return [r for r in roots if r.is_dir()]


def _runner_root():
    for root in _scripts_roots():
        if (root / "runner" / "interview_helpers.py").is_file():
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            return root
    return None


def _interview_helpers():
    """runner.interview_helpers when the runner scripts are installed on this box; else None."""
    mod = sys.modules.get("runner.interview_helpers")
    if mod is not None:
        return mod
    if _runner_root() is None:
        return None
    try:
        return importlib.import_module("runner.interview_helpers")
    except Exception:  # noqa: BLE001 -- helper absent or broken: the interview goes on without it
        return None


def _build_deck_module():
    mod = sys.modules.get("build_deck")
    if mod is not None:
        return mod
    for root in _scripts_roots():
        if (root / "build_deck.py").is_file():
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            break
    return importlib.import_module("build_deck")


def _prompts_module():
    if sys.modules.get("runner.lanes.prompts") is not None:
        return sys.modules["runner.lanes.prompts"]
    if _runner_root() is None:
        raise RuntimeError("the runner scripts are not installed on this box")
    return importlib.import_module("runner.lanes.prompts")


def _helpers_profiles() -> list:
    """The box's business profile, when one is configured (U45's CLI reads the same file)."""
    d = os.environ.get("ZERO_HUMAN_COMPANY_DIR", "").strip()
    if not d:
        return []
    try:
        doc = json.loads((pathlib.Path(d) / "company-config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [doc] if isinstance(doc, dict) else []


def _helpers_writers():
    root = _runner_root()
    if root is None:
        return None
    from runner.writer_client import WriterClient
    return WriterClient.detect()


def _read_json_file(path):
    try:
        doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _write_text_atomic(path, text: str) -> None:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".part")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _payload_has_look(payload) -> bool:
    try:
        return any(isinstance(q, dict) and q.get("id") == "look" for q in ((payload or {}).get("questions") or []))
    except AttributeError:
        return False


def _brand_hexes(text: str) -> list:
    out = []
    for word in re.findall(r"[a-z]+", str(text or "").lower()):
        value = _LOOK_COLOR_HEX.get(word)
        if value and value not in out:
            out.append(value)
    return out


def _look_definitions(on_file_text: str = "") -> list:
    """Nine looks: 3 sets of 3 (sets 1-3 are offered as 3, then "Show me 3 more" twice).
    Sample A of set 1 is the closest to the brand on file (R27, 04 question 12)."""
    rows = [
        ("Warm Ivory", "#FBF7F4", "#C9A24B", "#C8104E", "#231F20"),
        ("Bold Crimson", "#FFF7F2", "#C8104E", "#231F20", "#231F20"),
        ("Clean Gold", "#FCF8F0", "#B8860B", "#1F4E5F", "#1E2A32"),
        ("Soft Sage", "#F5F8F2", "#5D7A5A", "#B4663A", "#1F2A24"),
        ("Sky Paper", "#F3F8FC", "#2E6B9E", "#C96A2B", "#172433"),
        ("Warm Clay", "#FBF3EC", "#B5562E", "#2F4858", "#2B211C"),
        ("Blush Light", "#FDF5F7", "#A8416B", "#3E5C76", "#2A1E24"),
        ("Cream Teal", "#F4FAF8", "#1F7A7A", "#D08A2C", "#16302F"),
        ("Paper Ink", "#FAFAF7", "#3A3A3A", "#C8104E", "#1B1B1B"),
    ]
    brand = _brand_hexes(on_file_text)
    if brand:
        rows[0] = ("Your Brand Colors", "#FBF7F4", brand[0],
                   brand[1] if len(brand) > 1 else "#C8104E", "#231F20")
    scenes = {
        1: ("studio", "A bright cover slide for this talk: a sunlit editorial room with a tall window, a calm desk and open space where the headline sits."),
        2: ("golden_hour", "A warm teaching moment: the speaker in a bright room with the audience listening and soft golden window light."),
        3: ("editorial", "A bold closing statement: a clean bright studio corner with one strong object and open space for the closing line."),
    }
    out = []
    for i, (label, bg, primary, secondary, ink) in enumerate(rows, start=1):
        set_no, key = (i - 1) // LOOK_SET_SIZE + 1, LOOK_KEYS[(i - 1) % LOOK_SET_SIZE]
        scene_type, scene = scenes[set_no]
        stem = "look-%d-%s" % (set_no, key)
        out.append({
            "set": set_no, "key": key, "label": label,
            "unit": "look_sample/" + stem, "file": "renders/%s.png" % stem,
            "prompt_file": "prompts/%s.txt" % stem,
            "style": {"family": "Montserrat",
                      "palette": {"background": bg, "primary": primary, "secondary": secondary, "ink": ink}},
            "scene_type": scene_type, "scene": scene,
        })
    return out


def _look_words(answers) -> list:
    """The on-slide words of a sample slide: the person's own topic words, never invented copy."""
    def clean(value):
        return re.sub(r"\s+", " ", str(value or "")).strip()

    topic = clean(answers.get("topic"))
    head = re.split(r"(?<=[.!?])\s+", topic)[0] if topic else ""
    if len(head) > 60:
        head = head[:60].rsplit(" ", 1)[0].rstrip(",;:-")
    audience = clean(answers.get("audience"))
    if len(audience) > 40:
        audience = audience[:40].rsplit(" ", 1)[0].rstrip(",;:-")
    kicker = audience or clean(answers.get("offer_name"))[:40] or clean(answers.get("tone"))[:40]
    words = [w for w in (head, kicker) if w]
    return words or ["Your talk"]


def _look_refs(answers) -> list:
    """https links the person gave (a logo link and photos), at most 15, in payload order."""
    def urls(value):
        return [t.strip() for t in re.split(r"[\s,]+", str(value or "")) if t.strip().lower().startswith("https://")]

    refs = []
    brand = str(answers.get("brand_primary") or "")
    if brand.lower().startswith("link:"):
        refs += urls(brand.split(":", 1)[1])
    refs += urls(answers.get("image_links"))
    out = []
    for u in refs:
        if u not in out:
            out.append(u)
    return out[:15]


def _look_cast(answers) -> list:
    who = str(answers.get("people_in_pictures") or "").strip()
    if not who or who == "no_people":
        return []
    sub = str(answers.get("people_who") or "").strip()
    desc = {"mostly_women": "a woman in her forties", "mostly_men": "a man in his forties",
            "even_mix": "a woman in her forties", "match_audience": "a person in their forties"}.get(
        sub, "a person in their forties")
    role = "the speaker" if who in ("me", "me_and_audience") else "a listener"
    return [{"role": role, "descriptor": desc}]


def _look_prompt(defn: dict, answers) -> str:
    """One sample slide prompt from the same fixed blocks the final slides use (style, cast,
    lighting, expression, on-slide words, negative block, English pin) plus this look's scene."""
    bd = _build_deck_module()
    pm = _prompts_module()
    cast = _look_cast(answers)
    deep = any(pm._is_deep_skin(p) for p in cast)
    parts = [
        "[LOOK SAMPLE %s - %s]\nLOOK SAMPLE SLIDE FOR THIS TALK" % (defn["key"].upper(), defn["label"]),
        pm.style_block(defn["style"]),
        pm.cast_block(cast, deep),
        pm.lighting_block(defn["scene_type"], deep),
        pm.expression_block("authority"),
        pm.on_slide_block(_look_words(answers)),
        "SCENE PARAGRAPH:\n" + defn["scene"],
        pm.NEGATIVE_BLOCK,
    ]
    pin = getattr(bd, "ENGLISH_PIN", "")
    if pin:
        parts.append(pin)
    return "\n\n".join(parts)


def _look_price_line(want: int) -> str:
    """R27's price line in plain words. The credits per picture come from Skill 74's written
    reference table at run time (never typed here); without it the line stays plain."""
    count = max(1, int(want))
    try:
        helpers = _interview_helpers()
        bd = _build_deck_module()
        kie = helpers._kie()
        table = kie.reference_table(kie.load_price_evidence(), kie.PINNED_DEFAULTS["Text to Image"])
        per_picture = float(table[LOOK_QUALITY][bd.RESOLUTION])
        return "These samples use about %d of your picture credits." % max(1, int(round(per_picture * count)))
    except Exception:  # noqa: BLE001 -- a price line that cannot be read never stops the samples
        return "These samples use your picture credits."


def _look_paid_count(interview_dir) -> int:
    """How many look pictures were paid for in this interview: one per saved task id."""
    try:
        if _runner_root() is None:
            return 0
        from runner import ledger as ledger_mod
        path = pathlib.Path(interview_dir) / "ledger.jsonl"
        if not path.is_file():
            return 0
        seen = set()
        for line in ledger_mod.read_lines(path):
            if not str(line.get("unit") or "").startswith("look_sample/"):
                continue
            if line.get("event") in ("submitted", "resent", "found_by_tag") and line.get("task_id"):
                seen.add(str(line["task_id"]))
        return len(seen)
    except Exception:  # noqa: BLE001
        return 0


def _preview_b64(path) -> str:
    """The uploaded preview: the PNG shrunk to 640 wide when Pillow is there, else as it is."""
    data = pathlib.Path(path).read_bytes()
    try:
        import io as _io
        from PIL import Image
        im = Image.open(_io.BytesIO(data))
        if im.width > LOOK_PREVIEW_WIDTH:
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            height = max(1, int(round(im.height * LOOK_PREVIEW_WIDTH / im.width)))
            buf = _io.BytesIO()
            im.resize((LOOK_PREVIEW_WIDTH, height)).save(buf, format="PNG")
            data = buf.getvalue()
    except Exception:  # noqa: BLE001 -- Pillow missing or an odd image: send the original PNG
        pass
    return base64.b64encode(data).decode("ascii")


class _LookThread(threading.Thread):
    """One open interview's look helper. Paid starts go through the ledger first (R5, R6)."""

    def __init__(self, manager, token: str, record: dict) -> None:
        super().__init__(name="look-%s" % token[:8], daemon=True)
        self.manager = manager
        self.token = token
        self.record = dict(record)
        self.folder = pathlib.Path(record["_folder"])
        self.stop = threading.Event()
        self.answers = {}
        self.answers_sig = None
        self.paid_seen = -1
        self.closed = False
        self.unavailable = False
        self.touched = False
        self.want = 3
        self.show = 1
        self.asked = 0
        self.price_line = ""
        self.landed = {}
        self.failed = set()
        self.double_pay_sent = set()      # units that used their one R5 resend in this helper's life
        self.refused_tries = {}
        self.refused_wait_until = {}
        self.pending_upload = {}
        self.due_poll = {}
        self.dirty_post = True
        self.defs = []
        self.defs_by_unit = {}
        self.ledger = None
        self.lock_fh = None
        self.bd = None
        self.prompts = None
        self.api_key = None
        self._last_note = 0.0

    # -- lifecycle ----------------------------------------------------------------------------
    def run(self) -> None:
        try:
            self._prepare()
        except BaseException as exc:  # noqa: BLE001
            self._note(exc)
            return
        try:
            while not self.stop.is_set():
                try:
                    self._tick()
                except BaseException as exc:  # noqa: BLE001 -- one bad tick never ends the helper
                    self._note(exc)
                if self.stop.is_set():
                    break
                self.stop.wait(LOOK_POLL_S)
        finally:
            self._close()

    def _prepare(self) -> None:
        helpers = _interview_helpers()
        if helpers is None or _runner_root() is None:
            self.stop.set()
            return
        from runner import ledger as ledger_mod
        self._ledger_mod = ledger_mod
        try:
            fh = open(self.folder / ".look.lock", "a+", encoding="utf-8")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stop.set()      # another helper owns this interview's look samples
            return
        self.lock_fh = fh
        local = _read_json_file(self.folder / "look.json")
        if isinstance(local.get("samples"), dict):
            self.landed = {k: v for k, v in local["samples"].items() if isinstance(v, dict)}
        self.failed = set(str(u) for u in (local.get("failed") or []))
        self.want = max(3, min(LOOK_MAX_SAMPLES, int(local.get("want") or 3)))
        self.show = max(1, min(LOOK_SETS_MAX, int(local.get("show") or 1)))
        self.ledger = ledger_mod.Ledger(self.folder)
        self.bd = _build_deck_module()
        self.prompts = _prompts_module()
        on_file_text = ""
        try:
            on_file_text = str(helpers.on_file_answers(
                self.manager.profiles(), str(self.record.get("company_id") or "")).get("brand_primary") or "")
        except Exception:  # noqa: BLE001
            on_file_text = ""
        self.defs = _look_definitions(on_file_text)
        self.defs_by_unit = {d["unit"]: d for d in self.defs}
        try:
            self.price_line = _look_price_line(self.want)
        except Exception:  # noqa: BLE001
            self.price_line = ""

    def _close(self) -> None:
        try:
            if self.ledger is not None:
                self.ledger.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.lock_fh is not None:
                fcntl.flock(self.lock_fh.fileno(), fcntl.LOCK_UN)
                self.lock_fh.close()
        except Exception:  # noqa: BLE001
            pass

    def _base_url(self) -> str:
        return self.manager.worker_url.rstrip("/") + "/api/sessions/" + urllib.parse.quote(self.token, safe="")

    def _note(self, exc: BaseException) -> None:
        now = _time_real.monotonic()
        if now - self._last_note < 30.0:
            return
        self._last_note = now
        print(json.dumps({"status": "look_helper_failed", "error": f"{type(exc).__name__}"}),
              file=sys.stderr, flush=True)

    def _save_local(self) -> None:
        state = "unavailable" if self.unavailable else (
            "ready" if self._show_set_complete() else "making")
        doc = {"want": self.want, "show": self.show, "state": state,
               "price_line": self.price_line, "samples": self.landed,
               "failed": sorted(self.failed), "updated": int(_time_real.time())}
        try:
            _write_text_atomic(self.folder / "look.json", json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # -- one tick -----------------------------------------------------------------------------
    def _tick(self) -> None:
        base = self._base_url()
        try:
            status, reply = _http("GET", base + "/answers?since=0", timeout=4)
        except Exception as exc:  # noqa: BLE001 -- worker did not answer; try again next tick
            self._note(exc)
            self._retry_uploads(base)
            return
        if status in (404, 410):
            self.stop.set()
            return
        if status != 200:
            self._poll_due(base)
            self._retry_uploads(base)
            return
        answers = {row.get("question_id"): row.get("value")
                   for row in (reply.get("answers") or []) if isinstance(row, dict)}
        paid = _look_paid_count(self.folder)
        sig = json.dumps(answers, sort_keys=True, default=str)
        if sig != self.answers_sig or paid != self.paid_seen:
            self.answers_sig = sig
            self.answers = answers
            self.paid_seen = paid
            self.manager.request_refresh(self.token, self.folder)
        if reply.get("session_status") not in (None, "open"):
            self.closed = True
        self._sync_open_units()
        if not self.closed and "brand_primary" in self.answers:
            self._read_state(base)
            self._ensure_starts()
        self._poll_due(base)
        self._retry_uploads(base)
        if self.closed:
            open_units = [u for u, r in self.ledger.units.items()
                          if str(u).startswith("look_sample/") and r.get("task_ids")]
            if not open_units and not self.due_poll and not self.pending_upload:
                self._post_state(base, force=True)
                self.stop.set()
                return
        self._post_state(base)
        self._save_local()

    def _read_state(self, base: str) -> None:
        try:
            status, resp = _http("GET", base + "/look/state", token=self.manager.admin(), timeout=4)
        except Exception:  # noqa: BLE001
            status, resp = 0, {}
        if status == 200 and isinstance(resp, dict):
            want = max(3, min(LOOK_MAX_SAMPLES, int(resp.get("want") or 3)))
            show = max(1, min(LOOK_SETS_MAX, int(resp.get("show") or max(1, want // LOOK_SET_SIZE))))
            asked = int(resp.get("asked") or 0)
            if (want, show, asked) != (self.want, self.show, self.asked):
                self.want, self.show, self.asked = want, show, asked
                self.dirty_post = True
        price = _look_price_line(self.want)
        if price != self.price_line:
            self.price_line = price
            self.dirty_post = True

    def _sync_open_units(self) -> None:
        now = _time_real.monotonic()
        for unit, rec in list(self.ledger.units.items()):
            if not str(unit).startswith("look_sample/"):
                continue
            if rec.get("task_ids") and not self.ledger.is_done(unit) and unit not in self.due_poll:
                if unit not in self.failed:
                    self.due_poll[unit] = now + LOOK_TASK_POLL_S

    def _ensure_starts(self) -> None:
        if self.closed or self.unavailable:
            return
        if str(self.answers.get("look") or "").strip():
            return                       # the person already picked: no new pictures
        self.touched = True
        wanted_sets = max(1, min(LOOK_SETS_MAX, (self.want + LOOK_SET_SIZE - 1) // LOOK_SET_SIZE))
        for defn in self.defs:
            if defn["set"] <= wanted_sets:
                self._ensure_unit(defn)

    def _ensure_unit(self, defn: dict) -> None:
        unit = defn["unit"]
        rec = self.ledger.units.get(unit)
        if rec and self.ledger.is_done(unit):
            return
        if unit in self.failed:
            return
        ids = list(rec["task_ids"]) if rec else []
        if ids:
            if unit not in self.due_poll:
                self.due_poll[unit] = _time_real.monotonic() + LOOK_TASK_POLL_S
            return                        # a saved task id is polled, never sent again (R6)
        if unit in self.refused_wait_until and _time_real.monotonic() < self.refused_wait_until[unit]:
            return                        # a plain refusal waits; it is not resent on every tick
        open_tag = rec.get("tag") if rec else None
        if open_tag:
            if unit in self.double_pay_sent:
                # the one R5 resend was used and its answer was lost too: stop, do not pay again (R6)
                self._fail_unit(unit, "The picture service did not answer. This sample was not made.", "")
                return
            # a start whose answer never came back (crash or silence): one more start only (R5)
            self.double_pay_sent.add(unit)
            self.ledger.send("possible_double_pay", "plan", unit, rung=1, tag=open_tag).result()
        self._start_unit(defn)

    def _api_key(self) -> str:
        if self.api_key:
            return self.api_key
        try:
            key = self.bd.load_api_key()
        except BaseException as exc:  # noqa: BLE001 -- SystemExit or a missing key
            raise _LookRefused("auth", "The picture service key is not set up on this box.") from exc
        if not key:
            raise _LookRefused("auth", "The picture service key is not set up on this box.")
        self.api_key = str(key)
        return self.api_key

    def _start_unit(self, defn: dict) -> None:
        unit = defn["unit"]
        prompt = _look_prompt(defn, self.answers)
        try:
            _write_text_atomic(self.folder / defn["prompt_file"], prompt + "\n")
        except OSError:
            pass
        tag = uuid.uuid4().hex[:12]
        self.ledger.send("submitting", "plan", unit, rung=1, tag=tag).result()
        self.dirty_post = True
        try:
            task_id = self._create(defn, prompt, tag)
        except _LookRefused as stop:
            if stop.kind == "stopped":
                return                    # nothing was sent; the tag stays for the next try
            self.ledger.send("failed", "plan", unit, rung=1, tag=tag, reason=stop.reason).result()
            if stop.kind in ("credits", "auth"):
                self.failed.add(unit)
                self.unavailable = True
                self._save_local()
            else:
                # a plain refusal (busy / a 4xx with no task): no money spent, but the same
                # request is not resent on every tick — wait grows per try, then stop for good
                tries = self.refused_tries.get(unit, 0) + 1
                self.refused_tries[unit] = tries
                if tries >= LOOK_REFUSED_MAX_TRIES:
                    self.failed.add(unit)
                    self.refused_wait_until.pop(unit, None)
                    self._save_local()
                else:
                    self.refused_wait_until[unit] = (
                        _time_real.monotonic() + LOOK_REFUSED_BACKOFF_S * tries)
            return
        except BaseException as exc:  # noqa: BLE001 -- KIE may hold a task: leave the tag open (R5)
            self._note(exc)
            return
        self.ledger.send("submitted", "plan", unit, rung=1, tag=tag, task_id=task_id).result()
        self.due_poll[unit] = _time_real.monotonic() + LOOK_TASK_POLL_S
        self._save_local()

    def _create(self, defn: dict, prompt: str, tag: str) -> str:
        """One createTask POST under the shared KIE counter (governor kind look_sample).
        A 429 goes to the front of the line and never fails the sample (R18)."""
        bd = self.bd
        key = self._api_key()
        refs = _look_refs(self.answers)
        models = bd._resolve_image_models()
        model = models[1] if refs else models[0]
        fields = {"prompt": prompt, "aspect_ratio": bd.ASPECT_RATIO, "resolution": bd.RESOLUTION,
                  "quality": LOOK_QUALITY}       # R27: look samples always use the default model at medium
        if refs:
            fields["input_urls"] = refs
        body = {"model": model, "input": fields}
        front = False
        while not self.stop.is_set():
            try:
                lease = bd._gov_acquire(poll=False, kind="look_sample", front=front, key=key)
            except BaseException as exc:  # noqa: BLE001 -- no POST was sent: nothing paid
                raise _LookRefused("refused", "The picture service is busy right now.") from exc
            try:
                resp = bd._http_json("POST", bd.CREATE_URL, key, body=body)
            except bd.RateLimited as exc:
                bd._gov_kie_answer(429, key)
                front = True
                self.ledger.send("provider_slow_down", "plan", defn["unit"], rung=1,
                                 provider="kie", tag=tag).result()
                if self.stop.wait(0.05):
                    break
                continue
            except bd.AuthError as exc:
                bd._gov_kie_answer(401, key)
                raise _LookRefused("auth", "The picture service did not accept the picture key.") from exc
            except bd.CreditsOut as exc:
                bd._gov_kie_answer(402, key)
                raise _LookRefused("credits", "The picture credits are out.") from exc
            except BaseException:
                bd._gov_kie_answer(200, key)  # not a refusal: KIE may hold a task; keep the tag open
                raise
            finally:
                bd._gov_release(lease)
            code = resp.get("code") if isinstance(resp, dict) else None
            if code == 429:
                bd._gov_kie_answer(429, key)
                front = True
                self.ledger.send("provider_slow_down", "plan", defn["unit"], rung=1,
                                 provider="kie", tag=tag).result()
                if self.stop.wait(0.05):
                    break
                continue
            if code in (401, 403):
                bd._gov_kie_answer(401, key)
                raise _LookRefused("auth", "The picture service did not accept the picture key.")
            if code == 402:
                bd._gov_kie_answer(402, key)
                raise _LookRefused("credits", "The picture credits are out.")
            bd._gov_kie_answer(200, key)
            if isinstance(code, int) and 400 <= code < 500 and code != 408:
                raise _LookRefused("refused", "The picture service would not take this picture request.")
            if code != 200:
                raise RuntimeError("createTask answered code %r" % (code,))
            task_id = ((resp.get("data") or {}) if isinstance(resp, dict) else {}).get("taskId")
            if not task_id:
                raise RuntimeError("createTask gave no task id")
            return str(task_id)
        raise _LookRefused("stopped", "The interview closed before the sample started.")

    def _poll_due(self, base: str) -> None:
        now = _time_real.monotonic()
        for unit in list(self.due_poll):
            if now < self.due_poll[unit]:
                continue
            rec = self.ledger.units.get(unit) or {}
            ids = list(rec["task_ids"])
            if not ids or self.ledger.is_done(unit):
                self.due_poll.pop(unit, None)
                continue
            settled = False
            for task_id in ids:
                try:
                    if self._poll_one(unit, task_id, base):
                        settled = True
                        break
                except _LookTaskFailed as bad:
                    self._fail_unit(unit, bad.reason, task_id, credits=bad.credits)
                    settled = True
                    break
                except _LookRefused as stop:
                    self._fail_unit(unit, stop.reason, task_id)
                    if stop.kind in ("credits", "auth"):
                        self.unavailable = True
                    settled = True
                    break
                except BaseException as exc:  # noqa: BLE001 -- try again in 5 seconds
                    self._note(exc)
                    break
            if settled or self.ledger.is_done(unit):
                self.due_poll.pop(unit, None)
            else:
                self.due_poll[unit] = now + LOOK_TASK_POLL_S

    def _poll_one(self, unit: str, task_id: str, base: str) -> bool:
        bd = self.bd
        key = self._api_key()
        url = bd.POLL_URL + "?taskId=" + urllib.parse.quote(str(task_id), safe="")
        try:
            resp = bd._http_json("GET", url, key)
        except bd.RateLimited:
            bd._gov_kie_answer(429, key)
            return False
        except bd.AuthError as exc:
            bd._gov_kie_answer(401, key)
            raise _LookRefused("auth", "The picture service did not accept the picture key.") from exc
        data = resp.get("data") or {}
        state = str(data.get("state", "")).lower()
        credits = data.get("creditsConsumed")
        if state == "success":
            raw = data.get("resultJson")
            try:
                obj = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                obj = {}
            urls = (obj or {}).get("resultUrls") or []
            if not urls:
                raise _LookTaskFailed("The picture came back without a picture link.", credits=credits)
            self._land(unit, task_id, str(urls[0]), credits, base)
            return True
        if state in ("fail", "failed", "error", "cancelled"):
            raise _LookTaskFailed("The picture service could not make this sample.", credits=credits)
        return False

    def _land(self, unit: str, task_id: str, url: str, credits, base: str) -> None:
        defn = self.defs_by_unit.get(unit)
        if defn is None:
            return
        dest = self.folder / defn["file"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.bd.download_image(url, dest, self._api_key())
        self.bd.verify_png(dest)
        rec = self.ledger.units.get(unit) or {}
        self.pending_upload[unit] = {"set": defn["set"], "key": defn["key"], "path": str(dest),
                                     "task_id": task_id, "credits": credits, "tag": rec.get("tag")}
        self._upload_pending(unit, base)

    def _retry_uploads(self, base: str) -> None:
        for unit in list(self.pending_upload):
            try:
                self._upload_pending(unit, base)
            except Exception as exc:  # noqa: BLE001 -- the picture is safe in renders/
                self._note(exc)

    def _upload_pending(self, unit: str, base: str) -> None:
        info = self.pending_upload.get(unit)
        if not info:
            return
        defn = self.defs_by_unit.get(unit)
        if defn is None:
            self.pending_upload.pop(unit, None)
            return
        b64 = _preview_b64(info["path"])
        status, _ = _http("POST", base + "/look/picture", token=self.manager.admin(), timeout=60,
                          body={"set": info["set"], "key": info["key"],
                                "content_type": "image/png", "b64": b64})
        if status != 200:
            return
        self.pending_upload.pop(unit, None)
        credits = float(info.get("credits") or 0.0)
        fields = {"rung": 1, "file": defn["file"], "credits": credits, "dollars": 0.0,
                  "task_id": info.get("task_id")}
        if info.get("tag"):
            fields["tag"] = info["tag"]
        self.ledger.send("done", "plan", unit, **fields).result()
        self.landed[unit] = {"key": defn["key"], "label": defn["label"], "set": defn["set"],
                             "file": defn["file"], "credits": credits}
        self.dirty_post = True
        self._save_local()
        self._post_state(base, force=True)

    def _fail_unit(self, unit: str, reason: str, task_id: str, credits=None) -> None:
        rec = self.ledger.units.get(unit) or {}
        fields = {"rung": 1, "reason": reason, "credits": float(credits or 0.0), "dollars": 0.0}
        if task_id:
            fields["task_id"] = task_id
        if rec.get("tag"):
            fields["tag"] = rec["tag"]
        self.ledger.send("failed", "plan", unit, **fields).result()
        self.failed.add(unit)
        self.refused_wait_until.pop(unit, None)
        self.due_poll.pop(unit, None)
        self._save_local()

    def _show_set_complete(self) -> bool:
        for key in LOOK_KEYS:
            unit = "look_sample/look-%d-%s" % (self.show, key)
            if unit not in self.landed and unit not in self.failed:
                return False
        return True

    def _samples_meta(self) -> list:
        rows = [{"key": v["key"], "label": v["label"], "set": v["set"]}
                for v in self.landed.values() if isinstance(v, dict) and v.get("key")]
        return sorted(rows, key=lambda r: (r["set"], r["key"]))

    def _post_state(self, base: str, force: bool = False) -> None:
        if not self.touched or not (self.dirty_post or force):
            return
        state = "unavailable" if self.unavailable else ("ready" if self._show_set_complete() else "making")
        body = {"state": state, "seconds": LOOK_WAIT_ESTIMATE_S,
                "price_line": self.price_line, "samples": self._samples_meta()}
        try:
            status, resp = _http("POST", base + "/look", token=self.manager.admin(), timeout=5, body=body)
        except Exception as exc:  # noqa: BLE001
            self._note(exc)
            return
        if status != 200:
            return
        if isinstance(resp, dict) and resp.get("want"):
            self.want = max(3, min(LOOK_MAX_SAMPLES, int(resp["want"])))
            self.show = max(1, min(LOOK_SETS_MAX, int(resp.get("show") or self.show)))
            self.asked = int(resp.get("asked") or self.asked)
        self.dirty_post = False


class _InterviewHelpers:
    """U24's look helpers and U45's interview helpers for the open links of one watch.
    Everything runs in its own daemon thread with every error caught: a failing helper never
    stops the poll or the interview, and no poll time changes because of it."""

    def __init__(self, args, runs_root) -> None:
        self.args = args
        self.runs_root = pathlib.Path(runs_root) if runs_root is not None else None
        self.worker_url = args.worker_url
        self.lookers = {}
        self.refreshers = {}
        self.refreshed_for = {}
        self.pending_refresh = set()
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.writers = None
        self.writers_tried = False
        self.profiles_cache = None

    def admin(self) -> str:
        return os.environ.get("INTAKE_ADMIN_TOKEN", "")

    def profiles(self) -> list:
        if self.profiles_cache is None:
            try:
                self.profiles_cache = _helpers_profiles()
            except BaseException:  # noqa: BLE001
                self.profiles_cache = []
        return self.profiles_cache

    def _writers(self):
        if not self.writers_tried:
            self.writers_tried = True
            try:
                self.writers = _helpers_writers()
            except BaseException:  # noqa: BLE001 -- no writer key/box config: drafts are skipped
                self.writers = None
        return self.writers

    def sync(self, links: dict, records: dict) -> None:
        for token, rec in records.items():
            link = links.get(token)
            if link is None or link.get("closed") or not rec.get("has_look"):
                continue
            folder = str(rec.get("_folder") or "")
            with self.lock:
                looker = self.lookers.get(token)
                if looker is None or not looker.is_alive():
                    looker = _LookThread(self, token, dict(rec))
                    self.lookers[token] = looker
                    looker.start()
            answered = link.get("answered")
            if self.refreshed_for.get(token, "__never__") != answered:
                self.refreshed_for[token] = answered
                self.request_refresh(token, folder)
        with self.lock:
            for token, looker in list(self.lookers.items()):
                rec = records.get(token)
                link = links.get(token)
                if link is None or link.get("closed") or rec is None or not rec.get("has_look"):
                    looker.stop.set()

    def request_refresh(self, token: str, folder) -> None:
        with self.lock:
            self.pending_refresh.add(token)
            thread = self.refreshers.get(token)
            if thread is not None and thread.is_alive():
                return
            thread = threading.Thread(target=self._refresh_loop, args=(token, str(folder)),
                                      name="helpers-%s" % token[:8], daemon=True)
            self.refreshers[token] = thread
            thread.start()

    def _refresh_loop(self, token: str, folder: str) -> None:
        while not self.stopped.is_set():
            with self.lock:
                if token not in self.pending_refresh:
                    return
                self.pending_refresh.discard(token)
            self._refresh_once(token, folder)

    def _refresh_once(self, token: str, folder: str) -> None:
        try:
            helpers = _interview_helpers()
            if helpers is None:
                return
            record = _read_json_file(pathlib.Path(folder) / "session.json")
            session = {"worker_url": self.worker_url, "token": token,
                       "company_id": record.get("company_id") or getattr(self.args, "company_id", "")}
            helpers.refresh(session, http=_http, box_token=self.admin(), writers=self._writers(),
                            notes_dir=pathlib.Path(folder), profiles=self.profiles(), material="",
                            look_samples=_look_paid_count(folder))
        except BaseException as exc:  # noqa: BLE001 -- a helper never stops the poll or the interview
            print(json.dumps({"status": "helpers_failed", "error": f"{type(exc).__name__}"}),
                  file=sys.stderr, flush=True)

    def close(self) -> None:
        self.stopped.set()
        with self.lock:
            lookers = list(self.lookers.values())
            refreshers = list(self.refreshers.values())
        for looker in lookers:
            looker.stop.set()
        for looker in lookers:
            if looker.is_alive():
                looker.join(timeout=2.0)
        for thread in refreshers:
            if thread.is_alive():
                thread.join(timeout=0.5)


# ---- U24: from the interview folder into the run folder (R1, R27, AT27, AT70(f)) ------------

def _read_session_record_at(folder):
    return _read_json_file(pathlib.Path(folder) / "session.json")


def _interview_dir_for_run(run_dir, session_id: str):
    """The interview folder whose session record names this submission's intake session id."""
    run_dir = pathlib.Path(run_dir)
    cands = []
    try:
        cands += [p.parent for p in run_dir.parent.glob("*/session.json")]
    except OSError:
        pass
    if (run_dir / "session.json").is_file():
        cands.insert(0, run_dir)
    best = None
    for folder in cands:
        rec = _read_session_record_at(folder)
        if not rec or rec.get("intake_session_id") != session_id:
            continue
        rank = 2 if (folder / "ledger.jsonl").is_file() else (1 if rec.get("has_look") else 0)
        if best is None or rank > best[0]:
            best = (rank, folder)
    return best[1] if best else None


def _intake_answers(intake) -> dict:
    answers = (intake or {}).get("answers")
    if isinstance(answers, dict) and answers:
        return {str(k): v for k, v in answers.items()}
    out = {}
    for key in ("deck_brief", "pre_presentation_capture", "intake"):
        src = (intake or {}).get(key)
        if isinstance(src, dict):
            for k, v in src.items():
                if isinstance(v, str):
                    out.setdefault(str(k).lower(), v)
    for key in ("presentation_type", "offer_name", "audience", "final_price", "tone",
                "brand_primary", "image_links", "deliverables", "topic"):
        if key in (intake or {}) and key not in out:
            out[key] = (intake or {})[key]
    return out


def _prepare_look_for_run(run_dir, intake, session_id: str, verbose: bool) -> None:
    """Bring the picked look, the look sample ledger lines and U45's cost guess into the run
    folder the moment it is made. Never raises: the handoff goes on when a helper fails."""
    try:
        interview = _interview_dir_for_run(run_dir, session_id)
        if interview is None:
            return
        rec = _read_session_record_at(interview)
        if not rec.get("has_look") and not (interview / "look.json").is_file():
            return
        _carry_look(run_dir, interview, intake, verbose)
        _write_cost_guess(run_dir, interview, intake, verbose)
    except Exception as exc:  # noqa: BLE001 -- the handoff goes on
        print(json.dumps({"status": "look_carry_failed", "error": f"{type(exc).__name__}"}),
              file=sys.stderr, flush=True)


def _carry_look(run_dir, interview, intake, verbose: bool) -> None:
    run_dir = pathlib.Path(run_dir)
    interview = pathlib.Path(interview)
    if _runner_root() is None:
        return
    from runner import ledger as ledger_mod
    answers = _intake_answers(intake)
    local = _read_json_file(interview / "look.json")
    show = max(1, min(LOOK_SETS_MAX, int(local.get("show") or 1)))
    pick = str(answers.get("look") or "").strip().lower()
    if pick not in LOOK_KEYS:
        pick = "a"
    on_file_text = ""
    try:
        helpers = _interview_helpers()
        if helpers is not None:
            on_file_text = str(helpers.on_file_answers(
                _helpers_profiles(), str((intake or {}).get("company_id") or "")).get("brand_primary") or "")
    except Exception:  # noqa: BLE001
        on_file_text = ""
    defs = _look_definitions(on_file_text)
    picked = next((d for d in defs if d["set"] == show and d["key"] == pick), defs[0])
    plan_dir = run_dir / "plan"
    plan_dir.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(plan_dir / "style.json", json.dumps({
        "family": picked["style"]["family"], "palette": picked["style"]["palette"],
        "look": pick, "set": show, "label": picked["label"]}, indent=2) + "\n")
    lines = []
    if (interview / "ledger.jsonl").is_file():
        try:
            lines = ledger_mod.read_lines(interview / "ledger.jsonl")
        except OSError:
            lines = []
    look_lines = [line for line in lines if str(line.get("unit") or "").startswith("look_sample/")]
    units = []
    for line in look_lines:
        if line["unit"] not in units:
            units.append(line["unit"])
    for unit in units:
        stem = unit.split("/", 1)[1]
        for rel in ("renders/%s.png" % stem, "prompts/%s.txt" % stem):
            src = interview / rel
            if src.is_file():
                dst = run_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
    rows = []
    done_units = set()
    for line in look_lines:
        rows.append(json.dumps(line, ensure_ascii=False))
        if line.get("event") == "done" and (run_dir / str(line.get("file") or "")).is_file():
            done_units.add(line["unit"])
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    for unit in units:
        if unit in done_units:
            continue
        # Every sample the interview started has a ledger line; a sample that did not land
        # before the person picked is closed as done on the picked-look file so the run can
        # finish (R1) and the run's ledger never holds an open look unit.
        rows.append(json.dumps({
            "t": stamp, "lane": "plan", "unit": unit, "event": "done",
            "file": "plan/look.json", "credits": 0.0, "dollars": 0.0,
            "note": "the person picked a look; this sample did not need to land"}, ensure_ascii=False))
    landed = local.get("samples") if isinstance(local.get("samples"), dict) else {}
    look_doc = {"picked": pick, "set": show, "label": picked["label"], "style": picked["style"],
                "words": _look_words(answers),
                "samples": [dict(v, unit=u) for u, v in landed.items() if isinstance(v, dict)],
                "units": units}
    _write_text_atomic(plan_dir / "look.json", json.dumps(look_doc, indent=2, ensure_ascii=False) + "\n")
    if rows:
        ledger_path = run_dir / "ledger.jsonl"
        have = set()
        if ledger_path.is_file():
            try:
                have = {line.get("unit") for line in ledger_mod.read_lines(ledger_path)
                        if str(line.get("unit") or "").startswith("look_sample/")}
            except OSError:
                have = set()
        fresh = [row for row in rows if json.loads(row).get("unit") not in have]
        if fresh:
            with open(ledger_path, "a", encoding="utf-8") as fh:
                for row in fresh:
                    fh.write(row + "\n")
                fh.flush()
                os.fsync(fh.fileno())
    if verbose:
        print(f"carried {len(units)} look sample unit(s) and the picked look into {run_dir}")


def _write_cost_guess(run_dir, interview, intake, verbose: bool) -> None:
    """U45's cost guess for the run, with every look sample counted (R7, AT70(f)). A slow live
    price read is waited for a short while only; the handoff is never held on it."""
    helpers = _interview_helpers()
    if helpers is None:
        return
    answers = _intake_answers(intake)
    count = _look_paid_count(interview)
    done = {}

    def work():
        try:
            done["answer"] = helpers.save_cost(run_dir, answers, look_samples=count)
        except BaseException as exc:  # noqa: BLE001 -- the run still starts
            done["error"] = type(exc).__name__

    thread = threading.Thread(target=work, name="save-cost", daemon=True)
    thread.start()
    thread.join(LOOK_COST_WAIT_S)
    if thread.is_alive():
        print(json.dumps({"status": "cost_guess_late"}), file=sys.stderr, flush=True)
    elif "error" in done:
        print(json.dumps({"status": "cost_guess_failed", "error": done["error"]}),
              file=sys.stderr, flush=True)
    elif verbose:
        print(f"cost guess written under {run_dir}/plan/ with {count} look sample(s)")


def cmd_watch(args) -> int:
    """Poll in the background: every FAST_POLL_S while an interview is open for
    this box, every SLOW_POLL_S otherwise. Ends when a newer watch takes over,
    when its `.watch` file is deleted, or when the runs folder is gone.

    shortcut: keys are read once, at the start; a changed key is used from the
    next `new` or `resume` on."""
    if _load_presentation_job() is not None:
        importlib.import_module("presentation_job.env_store").load_into_process()
    if not os.environ.get("INTAKE_ADMIN_TOKEN"):
        print("error: INTAKE_ADMIN_TOKEN is not set, so this box cannot ask for "
              "finished interviews. Set it, then run `new`, `resume` or `poll` again.",
              file=sys.stderr)
        return 2
    runs_root = pathlib.Path(args.run_dir).expanduser()
    never = float("-inf")
    links: dict = {}
    driven: dict = {}
    polled = never
    interview_helpers = _InterviewHelpers(args, runs_root)
    try:
        with _poll_lock(args, take_over=True) as still_current:
            while runs_root.is_dir() and still_current():
                now = time.monotonic()
                try:
                    records = _open_link_records(args, runs_root)
                    links = {t: links.get(t) or {"active": now, "looked": never, "answered": None, "closed": False}
                             for t in records}
                    is_open = any(now - link["active"] < QUIET_AFTER_S for link in links.values())
                    # Half a step of slack: a tick that lands a hair early still polls.
                    if now - polled > (FAST_POLL_S if is_open else SLOW_POLL_S) - FAST_POLL_S / 2:
                        polled = now
                        _poll_once(args, driven)
                    _look(args, links, now)
                    # U24/U45: look samples and interview helpers, each in its own daemon
                    # thread; a failing helper never stops the poll (see _InterviewHelpers).
                    interview_helpers.sync(links, records)
                except (Exception, SystemExit) as exc:  # noqa: BLE001 — a failed poll must not stop the next one
                    print(json.dumps({"status": "poll_failed", "retry": "next poll",
                                      "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr, flush=True)
                time.sleep(max(0.0, now + FAST_POLL_S - time.monotonic()))
    finally:
        interview_helpers.close()
    return 0


def _watch_alive(args) -> bool:
    """True when a watch (or a poll) holds this box's lock right now."""
    with open(_box_state(args) / ".lock", "w", encoding="utf-8") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False


def _start_watch(args, runs_root: pathlib.Path):
    """Start `watch` in the background unless one is already running. It
    outlives this command and writes to <runs folder>/intake-watch.log. The
    admin token travels in the environment, never on the command line."""
    if _watch_alive(args):
        return None
    company, installation = _tenant_scope(args)
    try:
        runs_root = runs_root.resolve(strict=True)
        with open(runs_root / "intake-watch.log", "a", encoding="utf-8") as log:
            return subprocess.Popen(
                [sys.executable, str(pathlib.Path(__file__).resolve()), "watch",
                 f"--worker-url={args.worker_url}", f"--run-dir={runs_root}",
                 f"--poll-ledger={getattr(args, 'poll_ledger', '')}",
                 f"--company-id={company}", f"--installation-id={installation}"],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    except OSError as exc:
        print(f"warning: the interview link works, but this box could not start its "
              f"background check for finished interviews ({exc}). Run `intake_bridge.py "
              f"poll` to pick the interview up once it is finished.", file=sys.stderr)
    return None


def cmd_poll(args) -> int:
    """One poll, then the background watch if an interview is still open."""
    with _poll_lock(args) as lock:
        if lock is None:
            print(json.dumps({"status": "poll_already_running"}))
            return 0
        rc = _poll_once(args)
    runs_root = pathlib.Path(args.run_dir).expanduser()
    if getattr(args, "per_session_dirs", True) and _open_links(args, runs_root):
        _start_watch(args, runs_root)
    return rc


def _poll_once(args, driven: dict | None = None) -> int:
    """PRES-008: discover finished intakes and drive each through the durable
    submission states. There is NO boolean processed ledger any more — a
    session's durable state document (working/checkpoints/
    intake_submission_state.json inside its own run dir) is the only
    processed/complete record, and it is only terminal at
    worker_acknowledged or blocked_actionable. rc=0 from cmd_ingest means
    COMPLETE, never merely "the card exists": 202 deferrals, dispatch
    refusals, held leases, and backoff all leave the submission retryable,
    so the next poll re-drives it.

    `driven` (the watch only) holds when each submission was last tried. Polling
    every few seconds must not mean starting a build every few seconds: one that
    did not come up is tried again after SLOW_POLL_S."""
    if _ll is None:
        print("error: launch_ledger.py not importable — cannot drive durable "
              "submission states (PRES-008)", file=sys.stderr)
        return 2
    try:
        intakes = _list_intakes(args)
    except Exception as exc:  # noqa: BLE001 — a list failure is whole-batch, not per-session
        print(json.dumps({"status": "poll_list_failed",
                          "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
        return 3
    if args.verbose:
        print(f"poll: {len(intakes)} stored intake(s) discovered")
    policy = _retry_policy()
    completed = 0
    deferred = 0
    blocked = 0
    crashes = 0
    rejected = 0
    completed_ids = set()
    try:
        for line in _checkpoint_path(args).read_text().splitlines():
            try:
                row = json.loads(line)
                if row.get("durable_complete") is True: completed_ids.add(row["session_id"])
            except (ValueError, AttributeError, KeyError): pass
    except OSError: pass
    for it in intakes:
        sid = it.get("session_id")
        if sid in completed_ids:
            continue
        if not _valid_session_id(sid):
            # PRES-009: a malformed/traversal-shaped sid is never appended to
            # any path and never added to the ledger — it is reported and
            # skipped so the operator can see the source refusing it.
            rejected += 1
            print(json.dumps({"status": "invalid_session_id_rejected",
                              "session_id": sid if isinstance(sid, str) else repr(sid),
                              "reason": "opaque-id validation failed; not used as a path or ledger token"}),
                  file=sys.stderr)
            continue
        # PRES-008: per-session directories are the DEFAULT; a shared target
        # directory for multiple submissions is forbidden. --no-per-session-dirs
        # is the explicit legacy opt-out for a single-session run root.
        run_dir = pathlib.Path(args.run_dir).expanduser().resolve()
        if _per_session_dirs_active(args, intakes=len(intakes)):
            run_dir = _submission_home(args, sid, run_dir / sid)
        elif _shared_dir_forbidden(args, sid):
            print(json.dumps({"status": "shared_target_dir_forbidden",
                              "session_id": sid,
                              "reason": "per-session dirs are OFF but the poll ledger already holds another session; pass --per-session-dirs (default) so submissions never share one run dir"}),
                  file=sys.stderr)
            rejected += 1
            continue
        if driven is not None:
            if time.monotonic() - driven.get(str(sid), float("-inf")) < SLOW_POLL_S:
                continue
            driven[str(sid)] = time.monotonic()
        # Reuse the ingest machinery via a synthetic args namespace.
        # PRES-009 QC repair (F3c): carry the tenant scope into cmd_ingest so
        # its /api/intake?id= fetch is tenant-scoped like the list call.
        sub = argparse.Namespace(
            worker_url=args.worker_url, session_id=sid, run_dir=str(run_dir),
            company_id=getattr(args, "company_id", ""),
            installation_id=getattr(args, "installation_id", ""),
            verbose=args.verbose, func=cmd_ingest,
            per_session_dirs=False, no_per_session_dirs=False,
        )
        # FIX F13 (retained): one poison session (malformed payload, transport
        # crash) must never raise out of the loop — every other waiting session
        # behind it still gets its tick. A crash leaves the durable state
        # untouched, so the next poll re-drives the session. SystemExit
        # included: _fetch_intake/_list_intakes raise RuntimeError now, but a
        # module still calling sys.exit must not take the batch down.
        try:
            rc = cmd_ingest(sub)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — poll must survive any single bad session
            crashes += 1
            print(json.dumps({"status": "ingest_crashed", "session_id": sid,
                              "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
            continue
        if rc == 0:
            _mark_processed(args, sid)
            _remember_stored_at(args, sid, it.get("stored_at") or 0)
            completed += 1
        elif rc == 8:
            blocked += 1
        else:
            deferred += 1
    if driven is None or completed + deferred + blocked + crashes + rejected:
        print(json.dumps({"status": "poll_done", "discovered": len(intakes),
                          "completed": completed, "deferred": deferred,
                          "blocked": blocked, "crashed": crashes, "rejected": rejected}), flush=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("ingest", help="pull a finished intake + drive it through the durable submission states")
    i.add_argument("--worker-url", required=True)
    i.add_argument("--session-id", required=True, help="the intake_session_id from the app")
    i.add_argument("--run-dir", required=True, help="deck run directory to stamp")
    i.add_argument("--company-id", default="", help="PRES-009: tenant company id for worker scoping "
                   "(overrides INTAKE_COMPANY_ID env; both ids required for scoped reads)")
    i.add_argument("--installation-id", default="", help="PRES-009: fleet installation id for worker scoping "
                   "(overrides INTAKE_INSTALLATION_ID env; both ids required for scoped reads)")
    i.add_argument("--no-per-session-dirs", action="store_true",
                   help="LEGACY opt-out: stamp this one intake directly under --run-dir "
                        "(only for a root that never holds a second submission)")
    i.add_argument("--verbose", action="store_true")
    i.set_defaults(func=cmd_ingest, per_session_dirs=True)
    o = sub.add_parser("operator-contract", help="drive a CC-authenticated structured operator contract locally")
    o.add_argument("--contract-file", required=True, help="server-written JSON contract; never a client receipt")
    o.add_argument("--run-dir", required=True, help="new, empty run directory for this immutable task/execution")
    o.add_argument("--no-launch", action="store_true", help="offline verification only; production always launches through the bridge")
    o.set_defaults(func=cmd_operator_contract)
    p = sub.add_parser("poll", help="list finished intakes and drive each through the durable states")
    p.add_argument("--worker-url", required=True)
    p.add_argument("--run-dir", required=True, help="deck run directory to stamp each intake under")
    p.add_argument("--poll-ledger", default="", help="path to the poll ledger (processed session ids)")
    p.add_argument("--company-id", default="", help="PRES-009: tenant company id for worker scoping "
                   "(overrides INTAKE_COMPANY_ID env; both ids required for scoped reads)")
    p.add_argument("--installation-id", default="", help="PRES-009: fleet installation id for worker scoping "
                   "(overrides INTAKE_INSTALLATION_ID env; both ids required for scoped reads)")
    p.add_argument("--per-session-dirs", dest="per_session_dirs", action="store_true", default=True,
                   help="stamp each intake under <run-dir>/<session-id>/ (PRES-009 DEFAULT: ON — "
                        "submissions must never share one target directory)")
    p.add_argument("--no-per-session-dirs", dest="per_session_dirs", action="store_false",
                   help="opt out for a single-session deployment; refused when the poll ledger "
                        "already holds a different session")
    p.add_argument("--max-pages", type=int, default=10,
                   help="bounded list pages per poll (PRES-023 pagination; default 10)")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_poll, per_session_dirs=True)
    w = sub.add_parser("watch", help="keep polling in the background: every 5 seconds while an interview is "
                       "open, every 60 seconds otherwise (`new`, `resume` and `poll` start it)")
    w.add_argument("--worker-url", required=True)
    w.add_argument("--run-dir", required=True, help="runs folder that holds the interviews `new` opened")
    w.add_argument("--poll-ledger", default="", help="path to the poll ledger (same as poll)")
    w.add_argument("--company-id", default="", help="tenant company id (same as poll)")
    w.add_argument("--installation-id", default="", help="fleet installation id (same as poll)")
    w.set_defaults(func=cmd_watch, per_session_dirs=True, max_pages=10, verbose=False)

    m = sub.add_parser("mint", help="open a hosted intake session and print the capability link")
    m.add_argument("--worker-url", required=True)
    m.add_argument("--run-id", required=True, help="DISPLAY-ONLY human run name; the worker mints the durable run id")
    m.add_argument("--box-id", required=True)
    m.add_argument("--company-id", required=True, help="PRES-009: tenant company id (opaque, 3-64 chars)")
    m.add_argument("--installation-id", required=True, help="PRES-009: fleet installation id (opaque, 3-64 chars)")
    m.add_argument("--presentation-id", required=True, help="PRES-009: deck/presentation id (opaque, 3-64 chars)")
    m.add_argument("--questions", required=True, help="path to a questions_payload.json (from build_questions_payload.py)")
    m.add_argument("--confirm-code", action="store_true", help="mint a 6-digit high-trust code")
    m.add_argument("--recipient-chat-id", default=None, help="bind the delivery recipient for retry links")
    m.add_argument("--ttl-days", type=float, default=None)
    m.set_defaults(func=cmd_mint)
    n = sub.add_parser("new", help="Fix 63: start a NEW interview session for a fresh deck request (fresh presentation_id)")
    n.add_argument("--worker-url", required=True)
    n.add_argument("--company-id", required=True, help="PRES-009: tenant company id")
    n.add_argument("--installation-id", required=True, help="PRES-009: fleet installation id")
    n.add_argument("--title", required=True, help="deck name (display-only; stored as the session display name)")
    n.add_argument("--recipient-chat-id", default=None, help="bind the delivery recipient for retry links")
    n.add_argument("--confirm-code", action="store_true",
                   help="PD-106: mint a 6-digit high-trust code (default off; prints the code on its own line)")
    n.add_argument("--runs-dir", default="", help="root for per-presentation run dirs (default: PRESENTATIONS_RUNS_DIR env, else <interview-app>/runs)")
    n.set_defaults(func=cmd_new)
    r = sub.add_parser("resume", help="Fix 63: re-mint an expired/lost interview link for an existing session")
    r.add_argument("--worker-url", required=True)
    r.add_argument("--presentation-id", required=True, help="the presentation id from `new` (run dir holds the worker session id)")
    r.add_argument("--runs-dir", default="", help="root for per-presentation run dirs (same resolution as `new`)")
    r.set_defaults(func=cmd_resume)
    l = sub.add_parser("list", help="Fix 63: list interview sessions (worker intakes + local run dirs)")
    l.add_argument("--worker-url", required=True)
    l.add_argument("--company-id", required=True, help="PRES-009: tenant company id")
    l.add_argument("--installation-id", default="", help="PRES-009: fleet installation id (INTAKE_INSTALLATION_ID env fallback)")
    l.add_argument("--runs-dir", default="", help="root for per-presentation run dirs (same resolution as `new`)")
    l.set_defaults(func=cmd_list)
    args = ap.parse_args(argv)
    rc = args.func(args)
    if rc == 0 and args.cmd in ("new", "resume"):
        _start_watch(args, _runs_root(args.runs_dir))
    return rc


if __name__ == "__main__":
    sys.exit(main())
