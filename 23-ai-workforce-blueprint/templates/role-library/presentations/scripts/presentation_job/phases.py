from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import shlex
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait as _fut_wait
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# FIX 11: the engine consults the real capacity probe (module + its refusal
# helpers) instead of a hand-stamped stub dict.
from . import capacity as _capacity
from .capacity import CapacityUnmeasured, autofail_payload, refusal_message
from .execution_plan import (build_execution_plan, build_edge_records,
                             load_persisted_graph, optional_edge_predecessors,
                             persist_execution_graph, required_prerequisites,
                             _load_raw_phases)
from .state import (
    StateStore, utcnow, sha256_file, EXIT_OK, EXIT_GATE_BLOCKED, EXIT_WAIVER_INVALID,
    ENTRY_COMMAND, ensure_run_key,
)
from .manifest import Manifest, Phase
from .report import Reporter
from .gates import Gates, ALL_GATE_KEYS, NON_WAIVABLE_GATES, WARN_ONLY_GATES
from .waivers import WaiverError, load_waivers, validate_waiver
from .defers import load_intake, phase_is_deferred
from .artifacts import validate_artifact
from .heal import HEAL_CAP_TRANSIENT, HEAL_CAP_REGENERATE, HEAL_CAP_ALT_ROUTE, HEAL_CAP_REGATE, record_heal_event
from . import heal
from . import persona
from . import curate as _curate
# ITEM 15 (swarm FORCING): the width controller. Defensive, matching the
# optional-import pattern used across this package: a tree without the
# module keeps the pre-Item-15 ready-queue width verbatim.
try:
    from . import width_controller as _width_controller
except ImportError:  # pragma: no cover - pre-Item-15 trees force nothing
    _width_controller = None  # type: ignore[assignment]


_ENGINE_ATTESTED_BY_PREFIX = "engine:"

def _process_manifest_path(run_dir) -> Path:
    return run_dir / "working" / "checkpoints" / "process_manifest.json"

def _load_process_manifest(run_dir) -> dict:
    p = _process_manifest_path(run_dir)
    if not p.exists():
        return {}
    try:
        obj = json.loads(p.read_text())
        return obj if isinstance(obj, dict) else {}
    except Exception:  # noqa: BLE001
        return {}

def _atomic_write_json(path: Path, obj) -> None:
    """F18-style atomic replace: the process manifest is the attestation chain,
    so a torn write must never truncate it (readers see either the old complete
    file or the new complete one)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    try:
        tmp.write_text(json.dumps(obj, indent=2))
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass

def _combined_artifact_sha(shas) -> str:
    """FIX 30 — one deterministic sha256 over the banked artifact set, so
    artifact_sha256 means 'hash of exactly what this phase produced'. Mirrors
    the runner's _compute_artifact_sha discipline: sorted (path, sha) pairs fed
    into a fresh sha256. Empty set => 'no-artifact-spec' (same marker the
    runner's attest_phase accepts for system phases with no concrete
    artifact)."""
    import hashlib as _hl
    if not shas:
        return "no-artifact-spec"
    h = _hl.sha256()
    for rel in sorted(shas):
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(str(shas[rel]).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()

def _intake_sha_now(run_dir):
    """FIX 109: the intake sha to stamp alongside a DONE checkpoint.

    phases.py records, on every phase it parks at status=done, WHICH intake
    the phase's work was built from — runfacts.invalidate_intake_consumers()
    compares that stamp against the provenance row's sha_before to decide
    freshness by CONTENT, never by a 1-second-resolution wall clock (a
    sanctioned intake write and a phase completion landing in the same
    second would otherwise skip the consumer invalidation silently).
    Best-effort by contract: an import or read failure yields None and the
    invalidation falls back to the attested_at rule — never blocks the
    checkpoint."""
    try:
        from .runfacts import current_intake_sha
        return current_intake_sha(run_dir)
    except Exception:  # noqa: BLE001 — stamping must never block a completion
        return None


def _deliverable_specs():
    """FIX 7 (W06b-B4): the ten-deliverable whitelist from deliverables.py
    (the single source of truth). Returns [] when the module cannot be
    imported -- board registration is fail-soft by contract and can never
    block a run."""
    try:
        from .deliverables import DELIVERABLE_AUDIT_SPEC
        return DELIVERABLE_AUDIT_SPEC
    except Exception:  # noqa: BLE001 -- registration never blocks a run
        return []


# F54b (SMOKE-1, 2026-09-01): serializes each script phase's nonce
# mint -> child -> unlink critical section (see _run_script_phase). Module-level so
# ALL Job instances in this process — one engine process dispatches every wave
# sibling — share the same mutual exclusion.
# FIX 25 (MASTER Part 8): the lock stays for the umask-protected mint, but the
# FILE is now PER PHASE (.nonce-<sanitized phase id>) instead of one shared
# run-scoped path, so sibling script phases in one wave no longer overwrite
# each other's nonce and the exec critical section need not serialize the
# whole wave.
_NONCE_LOCK = threading.Lock()

# FIX 25 (MASTER Part 8): sanitize a manifest phase id into a safe nonce-file
# basename segment. Mirrors build_deck._entry_nonce_phase_file's own sanitizer
# byte-for-byte so the engine's minted name and the guard's derived name can
# never diverge. Falls back to the empty string on a malformed id, which the
# caller treats as "no per-phase file" (legacy run-scoped handshake).
def _nonce_phase_token(phase_id: str) -> str:
    try:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(phase_id or ""))
    except Exception:  # noqa: BLE001 — never let a malformed id break dispatch
        safe = ""
    return safe


def _entry_nonce_phase_file(run_dir: Path, phase_id: str) -> Path:
    """FIX 25: run-scoped PER-PHASE nonce file
    <run_dir>/working/checkpoints/.nonce-<sanitized phase id>."""
    return (Path(run_dir) / "working" / "checkpoints"
            / f".nonce-{_nonce_phase_token(phase_id)}")
# FIX-21 (D21): run_with_cleanup spawns the phase exec in a NEW PROCESS GROUP and, on
# budget expiry, kills the WHOLE group (SIGTERM -> SIGKILL) so a timed-out phase leaves
# no orphaned grandchildren (the D21 zombie path). Direct-child-only `subprocess.run`
# timeout is what let a `find` zombie run 18+ minutes beside the real build.
try:
    from process_reaper import run_with_cleanup
except ImportError:  # pragma: no cover — module ships beside presentation_job
    run_with_cleanup = None


# ---------------------------------------------------------------------------
# FIX 105 (Master Part 8): ENGINE SHUTDOWN REAPS IN-FLIGHT EXEC HANDLES.
# A render batch is spawned by _run_script_phase_locked through
# run_with_cleanup, which puts the exec in its OWN session
# (start_new_session=True). That own session is what makes a budget-timeout
# group-kill work — but it also means the launcher's stop_engine killpg of the
# ENGINE'S group does NOT reach the render child: a SIGTERM (or SIGKILL) that
# kills the engine mid-render leaves the own-session render batch alive,
# writing stale renders into a dead run (the FIX 105 orphan the QC probe
# catches). The engine's FIX 19 SIGTERM handler only set a flag nothing read.
#
# The engine therefore REGISTERS every in-flight exec handle at spawn time and
# (a) the SIGTERM/SIGINT handler flips _ENGINE_SHUTDOWN_EVENT AND kills every
#     registered handle's whole process group (TERM, engine's own 10s-grace
#     escalation is the launcher's SIGKILL; the handler KILLs after its own
#     short grace inside communicate()'s wake-up path);
# (b) each blocking communicate() waits on the handle in small slices and
#     returns as soon as the shutdown event fires, so the wave's finally path
#     runs immediately instead of blocking for the remaining phase budget.
# Handles are unregistered the moment their wait returns — the registry only
# ever names LIVE execs.
# ---------------------------------------------------------------------------
_ENGINE_SHUTDOWN_EVENT = threading.Event()
_EXEC_REGISTRY_LOCK = threading.Lock()
_EXEC_REGISTRY: Dict[int, subprocess.Popen] = {}

def _register_exec(proc: subprocess.Popen) -> None:
    with _EXEC_REGISTRY_LOCK:
        _EXEC_REGISTRY[proc.pid] = proc

def _unregister_exec(proc: subprocess.Popen) -> None:
    with _EXEC_REGISTRY_LOCK:
        _EXEC_REGISTRY.pop(proc.pid, None)

def _kill_registered_execs(sig: int) -> None:
    """os.killpg every registered exec's own process group, best-effort. The
    execs ARE group leaders (run_with_cleanup spawns start_new_session=True);
    a non-leader fallback covers a plain subprocess.run child."""
    with _EXEC_REGISTRY_LOCK:
        procs = list(_EXEC_REGISTRY.values())
    for proc in procs:
        try:
            os.killpg(os.getpgid(proc.pid), sig)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass

def _shutdown_requested() -> bool:
    return _ENGINE_SHUTDOWN_EVENT.is_set()

#: FIX 105: slice width for the shutdown-aware exec wait (seconds). Small
#: enough that a SIGTERM's kill-and-unwind lands well inside the launcher's
#: 10 s grace; large enough that the poll loop costs nothing.
#: PRES-036 repair (2026-09-09): 0.5 -> 0.1. MEASURED on the operator box: a
#: 0.02 s exec occupied a full 0.5 s quantum through this poll (C-link 0.51 s
#: for a 0.02 s exec), which both inflated every stage's wall time by up to a
#: slice AND made run-to-run scheduling comparisons flip on ±1 quantum of OS
#: jitter -- the flake the QC judge saw. 0.1 s keeps the poll cheap (a sysloop
#: iteration is ~0.1 ms) and is shutdown-NEUTRAL: the shutdown path's own
#: latency is dominated by the reaper's TERM->KILL grace (measured 11.01 s at
#: 0.5, 10.72 s at 0.1 -- the slice is not the term), and the readiness
#: detection a 0.1 s slice costs is far inside every phase budget.
_EXEC_JOIN_SLICE_S = 0.1

def _run_exec_joined(spawn_and_wait, timeout_s: Optional[float]):
    """FIX 105: run `spawn_and_wait()` (a run_with_cleanup / subprocess.run
    call that BLOCKS until the exec exits or hits `timeout_s`) while staying
    responsive to engine shutdown. The spawned exec's Popen handle is
    REGISTERED in the engine's exec registry for its whole life (via
    run_with_cleanup's on_spawn hook), so the shutdown path can killpg the
    render batch's own session; the wait is sliced so the moment the shutdown
    event fires the call returns what it has (the killed exec's
    CompletedProcess, or None when the kill races the very first slice).
    Normal runs behave EXACTLY like the bare call: the whole timeout is
    honoured and the return value passes through unchanged."""
    deadline = (time.monotonic() + timeout_s) if timeout_s else None
    handle: Dict[str, Any] = {"proc": None, "result": None, "exc": None, "done": False}

    def _on_spawn(proc) -> None:  # noqa: ANN001 — Popen from run_with_cleanup
        handle["proc"] = proc
        _register_exec(proc)

    def _runner() -> None:
        try:
            handle["result"] = spawn_and_wait(on_spawn=_on_spawn)
        except BaseException as exc:  # noqa: BLE001 — forwarded to the caller verbatim
            handle["exc"] = exc
        finally:
            if handle["proc"] is not None:
                _unregister_exec(handle["proc"])
            handle["done"] = True

    th = threading.Thread(target=_runner, daemon=True)
    th.start()
    while not handle["done"]:
        if _shutdown_requested():
            # Kill every own-session exec this engine knows about, then join.
            _kill_registered_execs(signal.SIGTERM)
            time.sleep(0.5)
            _kill_registered_execs(signal.SIGKILL)
            th.join(timeout=10)
            return handle["result"]
        if deadline is not None and time.monotonic() >= deadline:
            th.join(timeout=5)  # the inner call enforces its own cap
            return handle["result"] if handle["done"] else None
        time.sleep(_EXEC_JOIN_SLICE_S)
    if handle["exc"] is not None:
        raise handle["exc"]
    return handle["result"]

def _fallback_run(argv, budget: float, child_env, on_spawn, run_dir: Optional[Path] = None):
    """FIX 105: the process_reaper-absent fallback for
    _run_script_phase_locked — the same bare subprocess.run contract the
    pre-FIX 105 code ran (CompletedProcess / TimeoutExpired, no env mutation),
    with an on_spawn hook so the exec is still registered for engine-shutdown
    reaping. NOT its own group leader here — _kill_registered_execs falls back
    to a direct pid kill for it. `run_dir` carries the caller's cwd explicitly:
    wave members run on pool threads, so any module-global handoff would race."""
    proc = subprocess.Popen(argv, shell=False, cwd=str(run_dir or Path.cwd()),
                            stdout=None, stderr=None,
                            env=child_env)
    if on_spawn is not None:
        try:
            on_spawn(proc)
        except Exception:  # noqa: BLE001 — hook never breaks the exec
            pass
    try:
        out, err = proc.communicate(timeout=budget)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, Exception):  # noqa: BLE001
            pass
        raise


# ---------------------------------------------------------------------------
# FIX 9a (MASTER Part 8 Fix 9): the per-unit status enum -- the ONLY values a
# phase record in state.json's "phases" list may carry. QC FIX 9 proof binds
# one of them by name: a unit the stub provider fails must end with
# state.phases['<id>'].status == 'quarantined' while every other phase
# reaches done and state.terminal stays None until the end-of-run park.
#
#   pending -> running -> done | deferred | quarantined | blocked
#                       (| failed  -- normalized by run() for a unit that
#                                    died without parking its own status;
#                        | obsolete -- repin FIX 20, set in __main__.py)
#
# quarantined: unit-level failure (substance FAIL, budget or regeneration
#   exhausted). The wave-mates and every downstream wave still run; run()
#   parks the RUN exactly once at the end, with the failed_units ledger row
#   naming the unit.
# blocked: operator/gate park (intake gate, executor wiring) -- resumable.
# ---------------------------------------------------------------------------
PHASE_STATUS_PENDING = "pending"
PHASE_STATUS_RUNNING = "running"
PHASE_STATUS_DONE = "done"
PHASE_STATUS_DEFERRED = "deferred"
PHASE_STATUS_QUARANTINED = "quarantined"
PHASE_STATUS_BLOCKED = "blocked"
PHASE_STATUS_FAILED = "failed"
PHASE_STATUS_OBSOLETE = "obsolete"
# PD-048b: an external page install whose receipt says a PERSON still has to
# execute the delegated Skill 06/44 step. A pause, not a failure: the phase is
# recorded waiting, its descendants are withheld, its siblings keep running,
# and a resume re-enters it (readmit) so it finishes the moment the install
# receipt turns complete. Never terminal-bad, never healed, never quarantined.
PHASE_STATUS_WAITING = "waiting"

PHASE_STATUSES = (
    PHASE_STATUS_PENDING,
    PHASE_STATUS_RUNNING,
    PHASE_STATUS_DONE,
    PHASE_STATUS_DEFERRED,
    PHASE_STATUS_QUARANTINED,
    PHASE_STATUS_BLOCKED,
    PHASE_STATUS_FAILED,
    PHASE_STATUS_OBSOLETE,
    PHASE_STATUS_WAITING,
)
assert len(PHASE_STATUSES) == len(set(PHASE_STATUSES)), \
    "duplicate value in the per-unit status enum"


def _wave_execution_enabled() -> bool:
    """FIX 1: default ON. The only value that disables is exactly "0" (also
    strip quotes/whitespace so `PRESENTATION_WAVE_EXECUTION=""` counts as
    unset, not OFF — an EMPTY value must never silently select the rollback
    path). =0 restores the exact pre-fix serial engine loop."""
    raw = os.environ.get("PRESENTATION_WAVE_EXECUTION")
    if raw is None:
        return True
    return raw.strip().strip("'\"") != "0"


def _ready_scheduler_enabled() -> bool:
    """PRES-002 (2026-09-09): the dynamic ready scheduler is DEFAULT ON.
    Only exactly "0" disables (same quote/whitespace discipline as
    _wave_execution_enabled -- an EMPTY value is ON, never a silent
    rollback). =0 restores the FIX-1 wave-join loop byte-for-byte."""
    raw = os.environ.get("PRESENTATION_READY_SCHEDULER")
    if raw is None:
        return True
    return raw.strip().strip("'\"") != "0"

# ---------------------------------------------------------------------------
# FIX 5 (emitter): mirror stage-timing rows to the Command Center ingest route.
#
# PRESENTATION_TELEMETRY_CC: default ON (=1). =0 disables the CC mirror POST
# entirely (the durable working/telemetry/stage-timings.jsonl file is still
# written — the file is the source of truth, the POST is only a mirror).
# Value semantics match _wave_execution_enabled: strips quotes/whitespace, so
# "" counts as unset (ON), and only exactly "0" selects OFF.
#
# Env used (all optional; resolver mirrors cc_board.board_config):
#   COMMAND_CENTER_URL | MISSION_CONTROL_URL   CC base URL (unset -> mirror off)
#   CC_API_TOKEN | MC_API_TOKEN                CC bearer token (required by CC
#                                              middleware Gate B for /api/*)
#   WEBHOOK_SECRET | CC_WEBHOOK_SECRET         HMAC-SHA256 signing secret for
#                                              x-webhook-signature. If unset the
#                                              POST is SKIPPED with one warning
#                                              line — never sent unsigned, and
#                                              never allowed to break a run.
#
# Endpoint: POST {base}/api/presentations/stage-timings (route in the CC repo,
# src/app/api/presentations/stage-timings/route.ts). Envelope and signing
# mirror that route's validator byte-for-byte:
#   body    = {"rows":[...]}  (StageTimingBatchSchema: 1..1000 rows)
#   auth    = x-webhook-signature: HMAC-SHA256(WEBHOOK_SECRET, raw_body) hex
#   limits  = 64KB body cap (the route 413s bigger; we chunk at 100 rows so a
#             batch can never approach it)
# The route is in WEBHOOK_SECRET_ROUTES: middleware Gate A 503s the box when
# WEBHOOK_SECRET is unset, and Gate B requires the Bearer token — both are
# satisfied by the envs above.
# ---------------------------------------------------------------------------
_CC_TELEMETRY_MAX_ROWS = 100          # chunk size: stays far under the 64KB cap
_CC_TELEMETRY_CONNECT_TIMEOUT_S = 5   # socket timeout: fail fast, never hang a run

def _telemetry_mirror_enabled() -> bool:
    """FIX 5 emitter flag — default ON; exactly "0" disables the CC mirror POST."""
    raw = os.environ.get("PRESENTATION_TELEMETRY_CC")
    if raw is None:
        return True
    return raw.strip().strip("'\"") != "0"

# One-time latch: when CC is configured (base set) but WEBHOOK_SECRET is unset,
# the mirror is disabled with exactly ONE warning line per process — never a
# per-row spam, never an unsigned POST, never an exception.
_CC_TELEMETRY_SECRET_WARNED = [False]

def _telemetry_mirror_config() -> Optional[Dict[str, str]]:
    """Resolve base URL / bearer / secret the same way cc_board.board_config()
    does. Returns None (mirror disabled) when the base URL is unset (a box with
    no CC configured — clean silent no-op) OR when the HMAC secret is unset
    (fail-soft: one warning line, then skip — an unsigned write to an
    authenticated route is never attempted). Never raises."""
    base = (os.environ.get("COMMAND_CENTER_URL") or
            os.environ.get("MISSION_CONTROL_URL") or "").strip().rstrip("/")
    token = (os.environ.get("CC_API_TOKEN") or
             os.environ.get("MC_API_TOKEN") or "").strip()
    secret = (os.environ.get("WEBHOOK_SECRET") or
              os.environ.get("CC_WEBHOOK_SECRET") or "").strip()
    if not base:
        return None
    if not secret:
        if not _CC_TELEMETRY_SECRET_WARNED[0]:
            _CC_TELEMETRY_SECRET_WARNED[0] = True
            print("WARN telemetry: CC stage-timings mirror disabled — "
                  "WEBHOOK_SECRET/CC_WEBHOOK_SECRET unset (unsupported "
                  "unsigned write never attempted)", flush=True)
        return None
    return {"base_url": base, "token": token, "secret": secret}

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


def _post_stage_timings_cc(rows: List[Dict[str, Any]]) -> None:
    """FIX 5 (emitter): POST stage-timing rows to the CC ingest route.

    Called after each batch append to working/telemetry/stage-timings.jsonl —
    the jsonl file stays the durable source of truth; this POST is a mirror
    for CC-side history. BEST-EFFORT by contract (same invariant as the jsonl
    writer): a telemetry POST can never abort a presentation run. Every exit
    path degrades to at most ONE printed warning line; nothing is raised.

    Failure modes covered: flag off, config unset (base or secret), URL
    construction errors, urllib/OS/ValueError on the request itself.
    """
    if not _telemetry_mirror_enabled():
        return
    if not rows:
        return
    cfg = _telemetry_mirror_config()
    if cfg is None:
        return
    url = f"{cfg['base_url']}/api/presentations/stage-timings"
    try:
        for i in range(0, len(rows), _CC_TELEMETRY_MAX_ROWS):
            chunk = rows[i:i + _CC_TELEMETRY_MAX_ROWS]
            raw_body = json.dumps({"rows": chunk}, separators=(",", ":")).encode("utf-8")
            headers = {"Content-Type": "application/json",
                       "Accept": "application/json"}
            if cfg["token"]:
                headers["Authorization"] = f"Bearer {cfg['token']}"
            headers["x-webhook-signature"] = hmac.new(
                cfg["secret"].encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
            headers.update(_cc_host_header(url))
            req = urllib.request.Request(url, data=raw_body, headers=headers,
                                         method="POST")
            try:
                with urllib.request.urlopen(req,
                                            timeout=_CC_TELEMETRY_CONNECT_TIMEOUT_S) as resp:
                    status = resp.getcode()
                if status >= 300:
                    print(f"WARN telemetry: CC stage-timings POST failed "
                          f"(status {status})", flush=True)
            except urllib.error.HTTPError as exc:  # 4xx/5xx — read body for context
                print(f"WARN telemetry: CC stage-timings POST failed "
                      f"(status {exc.code})", flush=True)
    except Exception as exc:  # noqa: BLE001 — telemetry must NEVER break a run
        print(f"WARN telemetry: CC stage-timings POST failed: {exc}", flush=True)


# FIX 11 (real capacity width, stub deleted): the engine no longer carries a
# hand-stamped capacity probe. The old `_PHASE_A_CAPACITY_PROBE` constant --
# a fabricated deepseek-direct/available=8 dict -- was the exact defect this
# fix removes: whatever capacity_override.json declared (say 100) or whatever
# the box actually measured, the engine's wave plan was pinned to 8, so a
# 12-independent-phase manifest could never run wider than 8 and telemetry
# never showed more than 8 overlapping phase_exit intervals. The probe the
# engine passes to build_execution_plan is now the REAL capacity.probe()
# result (capacity.py), which reads capacity_override.json first, then
# 9Router/OpenClaw detection, then the cap table / PARK / conservative
# fallback. Unmeasured stays loud: a probe that produces no dispatchable
# number raises CapacityUnmeasured and the run refuses with
# AF-CAPACITY-UNMEASURED (same refusal execution_plan's CLI serves) -- it is
# never papered over with a constant.

# ---------------------------------------------------------------------------
# U069: named error for unparseable executor.cmd.
# ---------------------------------------------------------------------------
class PhaseExecutorContractError(RuntimeError):
    """U069: a phase's executor.cmd is not a parseable argument vector."""

# FIX 17: named error for a substance-verifier IMPORT failure. The engine must
# fail CLOSED: a phase that can never be substance-verified may never reach its
# done attestation, so the run aborts (raised out of run_phase) instead of the
# old warn-and-skip that advanced every phase unverified.
class VerifierImportError(RuntimeError):
    """FIX 17: phase_verifiers could not be imported -- the run aborts, unverified."""


# ---------------------------------------------------------------------------
# FIX-PLAN Item 16: named error for an undeclared fanout width reaching plan
# construction. A phase that declares a `fanout` field but no `workers` in
# the manifest would run its fan-out at the Phase.workers fallback of 1
# (serial). Item 11 (B23) made that condition loud (Manifest.fanout_width_warnings
# at load, sync_check W2 at advisory level, the run record); Item 16 promotes
# it: the drift gate fails on it (sync_check W2 as a drift class) and the
# engine refuses to plan a run over it (Engine._refuse_undeclared_fanout_widths).
# Manifest.load stays non-fatal and the fallback stays 1, so scratch and
# legacy manifests still parse; the refusal lives here, at plan time.
# ---------------------------------------------------------------------------
class UndeclaredFanoutWidthError(RuntimeError):
    """FIX-PLAN Item 16: a fanout phase in the run's plan declares no workers width."""


# ---------------------------------------------------------------------------
# B2b (fix/engine-client-report-unformatted -- MASTER-WORK-ORDER-20260818 Wave
# B, unit B2b). This engine (presentation_job.py) is the path
# presentation-canonical-entry.sh actually dispatches to production -- it
# prefers ENGINE_ENTRY (this package) over the legacy run_signature_deck.py
# runner and only falls back to the runner when the engine component is
# absent from the box, which it is not on the live box. B2 fixed
# run_signature_deck.py's client-facing step count/messages, but that runner
# is not the code path production dispatches through, so B2's fix never
# reached a client.
#
# The defect here was worse than the one B2 fixed: run_phase() (below) read
# phase.client_report["start_template"] / ["done_template"] straight off the
# manifest -- "Step {k} of {N} -- {name} -- starting{eta}" -- and handed that
# STRING, UNFORMATTED, to self.report.to_requester(). A client received the
# literal text "Step {k} of {N} -- ... -- starting{eta}", braces and all,
# never a real step number. Verified: PIPELINE-MANIFEST.json v50 declares
# this exact template on all 36 phases, and no call to .format()/format_map()
# existed anywhere in this file before this fix.
#
# _client_deck_shape / _client_visible_phases / _client_phase_index below
# mirror run_signature_deck.py's B2 fix of the SAME name 1:1: SAME phase-id
# sets (_SP_ONLY_PHASE_IDS, _CONVERTER_ONLY_PHASE_IDS -- P-SP-CLAIM is the
# router and is NEVER filtered), SAME fail-safe direction (an unknown
# deck-shape signal WIDENS the visible/N count to the full 36-phase
# superset, never narrows it to a guessed smaller number). Unlike B2 (which
# discards the manifest's own client_report templates and hardcodes its own
# message string in emit_client_report()), _render_client_report_msg below
# ACTUALLY formats the manifest-declared template -- client_report is a real
# per-phase manifest field this engine is supposed to honor, not dead
# configuration to route around, and Phase.name (manifest.py) now parses the
# {name} token's source so it can be substituted too, not just {k}/{N}.
#
# None of this touches self.manifest.phases, the phase walk/dispatch loop,
# the DAG, declared_plan.json, or the 36-phase attestation/certificate chain
# -- display-only, exactly like B2's constraint on the runner side.
_SP_ONLY_PHASE_IDS = frozenset({
    "P-SP-INTAKE", "P-SP-INTAKE-TRACE", "P-SP-STRUCTURE", "P-SP-P3-HYGIENE",
})
# PD-TEST-010/PD-TEST-011 (2026-09-15): the value of working/copy/intake.json's
# `deck_type` that declares a SIGNATURE presentation. `deck_type` -- NOT the
# engine's `presentation_type` -- is the authoritative axis for "is this deck a
# signature presentation":
#   * deck-intake-driver.py's LEGACY_FIELD_MAPPING (line 98) / intake/
#     deck-intake-questions.json's legacy_field_mapping are the single declared
#     derivation point, and they map ONLY presentation_type "signature" onto
#     deck_type "signature_presentation" -- every other type derives "webinar".
#     That same module states the rule at line 95: "THIS IS THE SOURCE OF TRUTH
#     for deck_type. Every other consumer reads intake.json.deck_type -- never
#     derives it independently."
#   * presentation_type is a DIFFERENT axis: its canonical vocabulary is
#     {from_scratch, content_personal, content_general, signature} (vocab.py:50)
#     and "signature_presentation" is merely an ALIAS onto "signature"
#     (vocab.py:62). The live run carries presentation_type "from_scratch" while
#     its deck_type is "webinar" -- reading presentation_type here would be the
#     cross-axis confusion PD-TEST-011 names.
#   * the SP machinery itself already keys on deck_type: deck-intake-driver.py's
#     _run_sp_claim_gate declares `intake.get("deck_type") ==
#     "signature_presentation"` (line 2058) and phase_verifiers' SP gates /
#     _sp_claim_matches_intake read the same field.
#   * signature_source is NOT a usable predicate: for a signature deck it may be
#     "from_scratch" (an existing non-signature value) and the live non-signature
#     run carries signature_source "from_scratch" too -- it cannot separate the
#     two decks at all.
_SIGNATURE_DECK_TYPE = "signature_presentation"
_CONVERTER_ONLY_PHASE_IDS = frozenset({"P-CONVERTER"})
# Wave C unit C1 (manifest_version 51) -- the upsell branch. Same fail-safe shape as the
# two sets above: filtered out ONLY when the electing intake flag is POSITIVELY known to be
# something other than "yes"; an absent/unknown flag WIDENS the visible count, never narrows
# it. P-U-FORM-CHECKOUT rides the same WANT_SALES_CHECKOUT flag as P-U-SALES-BUILD /
# P-U-CHECKOUT-BUILD -- intake/upsell-questions.json has one combined yes/no for the pair.
_SALES_CHECKOUT_ONLY_PHASE_IDS = frozenset({
    "P-U-SALES-BUILD", "P-U-CHECKOUT-BUILD", "P-U-FORM-CHECKOUT",
})
_VSL_ONLY_PHASE_IDS = frozenset({"P-U-VSL-BUILD"})
# AF-INTAKE-GATE (Ticket 6, presentation department fix campaign, 2026-08-27):
# the artifact every content-authoring phase downstream ultimately depends on.
# See Engine._intake_gate_applies / Engine._check_intake_gate below -- a run
# that reaches a content phase before this file exists on disk was building
# on no client data at all, which is the defect this gate closes.
_INTAKE_ARTIFACT = "working/copy/intake.json"

# ---------------------------------------------------------------------------
# PRES-036 (2026-09-08): durable READY-QUEUE scheduling behind
# PRESENTATION_READY_QUEUE (default ON; =0 restores the FIX-1 wave-join loop
# byte-for-byte). The wave loop joined EVERY member of a wave before starting
# later-wave work, so one hung ancestor delayed the whole run behind it
# (SPEC.md PRES-036 source: the phases.py wave barrier). The ready queue
# admits a phase the moment its prerequisite set passes and runs long tasks on
# a persistent pool -- no per-wave join, ever.
#
# Design (TODO.md PRES-036 steps 1-4):
#   1. durable ready queue + short nonblocking claim scans:
#      Engine._ready_queue_tick re-evaluates the artifact-DAG ready predicate
#      every admission cycle; long tasks execute in _run_ready_queue's
#      persistent ThreadPoolExecutor, each member wrapped in run_phase_timed's
#      own containment contract (a hung/crashed member is contained to its
#      unit; the pool itself outlives waves).
#   2. admit newly ready descendants as soon as their prerequisite set passes;
#      waves survive as REPORTING groups only (each phase still runs under the
#      `wave` number the pinned plan assigned, so stage telemetry/grouping is
#      unchanged -- the GROUP is no longer a SCHEDULING barrier).
#   3. fair sharing + critical-path/age priority: _ready_queue_tick ranks the
#      ready set by (longest dependent-descendant chain, manifest order) so
#      the head of the critical path is never starved by busywork; admission
#      order across equal-priority phases is stable manifest order.
#   4. queued/running counts, last real progress and an ETA built from the
#      OBSERVED critical path (measured stage durations when present) are
#      written to state["ready_queue"] every admission cycle.
#
# QC reserve: when the pool is saturated, exactly one slot is kept available
# for a QC-owning phase (_READY_QUEUE_QC_PHASE_IDS -- the eight QC gates the
# pipeline manifest declares) so queued authors cannot starve QC (QC.md
# QC-PRES-036 check 2). With the pool unsaturated the reserve is unused and
# QC phases run like anyone else.
#
# Failing ancestor handling: a descendant whose required ancestor ended the
# run in QUARANTINED/FAILED/BLOCKED/OBSOLETE is never admitted -- it stays
# parked in state["ready_queue"]["waiting_dependencies"] with the blocking
# edge named, and no transport call is made for it. Siblings keep running.
# A DEFERRED ancestor does not block: its consumers pass the same defers
# gate themselves (Engine.run's phase_is_deferred filter).
_READY_QUEUE_QC_PHASE_IDS = frozenset({
    "P1Q-COPY-QC", "P-TYPO-QC", "P-PROMPT-QC", "P-IMAGE-QC",
    "P-SHIFT-QC", "P-SPEECH-QC", "P-QC-AGGREGATE", "P-U-QC",
})

def _ready_queue_enabled() -> bool:
    """PRES-036: default ON. Only exactly "0" disables (same quote/whitespace
    discipline as _wave_execution_enabled -- an EMPTY value is ON, never a
    silent rollback). =0 restores the FIX-1 wave-join loop exactly."""
    raw = os.environ.get("PRESENTATION_READY_QUEUE")
    if raw is None:
        return True
    return raw.strip().strip("'\"") != "0"

def _phase_terminal_bad(status: Optional[str]) -> bool:
    """True when a phase status can never again unblock its descendants on
    this run: quarantined (unit failed, run continues), failed (died without
    recording its own terminal state), blocked (operator park) or obsolete.
    PENDING/RUNNING/DONE/DEFERRED are NOT bad -- pending/running may still
    pass, and a deferred phase's consumers run the defers gate themselves."""
    return status in (PHASE_STATUS_QUARANTINED, PHASE_STATUS_FAILED,
                      PHASE_STATUS_BLOCKED, PHASE_STATUS_OBSOLETE)


# ---------------------------------------------------------------------------
# PD-TEST-060 -- a FAILED/QUARANTINED unit is re-enterable on an unpark.
#
# _ready_queue_tick admits PENDING phases only: it `continue`s past RUNNING,
# QUARANTINED, FAILED, BLOCKED, DEFERRED and OBSOLETE without ever appending
# them to the ready set, and _phase_terminal_bad then withholds every
# descendant of a failed ancestor. __main__._reset_parked_state cleared
# terminal/blocked but reset NO phase status, so a unit that ended `failed`
# (or `quarantined`) was excluded from every later resume, its descendants
# stayed in waiting_dependencies forever, and the run re-parked identically.
# _fail_unit's own docstring already promises the opposite: "Resume treats a
# quarantined unit exactly like a blocked one: it is not 'done', so the next
# run re-enters it."
#
# The re-admission is deliberately NOT a budget bypass. A phase the DISPATCHER
# parked keeps its durable ceiling: _park_blocked writes a per-phase blocked
# marker whose own text says only a verified owner input amendment re-arms
# that generation, so a phase carrying the marker is left exactly as it is --
# DISPATCH_REPEAT_CEILING and the paid DISPATCH_RETRY_CAP therefore still bind
# across resumes. Owner-decision parks (PHASE_STATUS_BLOCKED, FIX 10) are
# never re-admitted: only the client can make that call.
# ---------------------------------------------------------------------------
# PD-048b: WAITING is re-admitted too. A person-wait is not re-runnable while
# the install is still pending, but a resume is exactly how the run notices
# that the person finished it -- without this the phase stayed waiting forever
# and every resume re-parked identically.
_READMITTABLE_PHASE_STATUSES = (PHASE_STATUS_FAILED, PHASE_STATUS_QUARANTINED,
                                PHASE_STATUS_WAITING)

#: The literal prefix the engine's own substance park writes (phases.py `_block`
#: callers build it as f"substance check failed: {verdict}"). PD-TEST-135 matches
#: a block against this SO THAT operator prose can never be mistaken for a
#: checker verdict, however it is worded.
_VERIFIER_VERDICT_PREFIX = "substance check failed"

#: PD-206b. The prefix PD-206a writes into the FIRST reason of a failed prompt
#: check when the only thing standing between the deck and a pass is a PERSON's
#: verdict under working/qc/human-review/. A park carrying it is a routine
#: operator review, not a client alarm: the operator gets the full reason, the
#: client gets one plain sentence, and the step stays parked for the human.
OPERATOR_REVIEW_PREFIX = "OPERATOR-REVIEW:"

#: PD-206b. The ONE sentence a client whose slides are in operator review
#: receives. Deliberately names no phase, no file, no checker code, and asks for
#: nothing -- acceptance A1 asserts none of those reach the client transport.
OPERATOR_REVIEW_CLIENT_SENTENCE = (
    "Your presentation is moving ahead. One of our team is doing a quick "
    "review of your slides. You do not need to do anything.")

#: PD-018b. The ONE sentence a client gets when the engine hits an internal
#: close-time failure. The technical text (integrity reasons, missing
#: deliverables, audit output) goes to the event log and the operator console
#: only -- never to the client transport.
CLIENT_INTERNAL_SENTENCE = (
    "We are fixing something on our side. You do not need to do anything.")


def _client_need_line(state: Dict[str, Any]) -> str:
    """PD-018b: the client-safe "<plain need>" for a pause message.

    Sourced from the park record the engine already classifies
    (presentation_job.auto_resume.classify_park), whose `needed` field is
    plain words written for the client -- never the raw blocked reason, a
    phase id, or an AF- code. When the park cannot be classified at all, the
    generic internal-work sentence is used instead of guessing.
    """
    try:
        from .auto_resume import classify_park
        needed = str(classify_park(state).get("needed") or "").strip()
        if needed:
            return needed
    except Exception:  # noqa: BLE001 -- a pause message must still go out
        pass
    return CLIENT_INTERNAL_SENTENCE


#: PD-042. The one sentence a client receives when the style-pick wait expires
#: without a verifiable pick. Plain words, names no phase, asks for nothing but
#: the pick itself, and says the work is safe.
STYLE_PICK_TIMEOUT_SENTENCE = (
    "I still need your style pick (A, B or C). Nothing is lost — reply any "
    "time and I will pick right back up.")

#: PD-042. The one sentence a client receives when the finished message cannot
#: be composed because no delivery destination is recorded as verified. The
#: engine sends NOTHING and logs `report.done_withheld` instead of claiming a
#: readiness it cannot point at.
DONE_WITHHELD_EVENT = "report.done_withheld"

#: PD-042 / PD-210. The sentence the finished message carries for a teleprompter
#: whose publish record is anything other than `published`. A URL that was
#: recorded but never verified live is not a link the client may be handed.
TELEPROMPTER_NO_LINK_SENTENCE = (
    "Your teleprompter file is included. No web link was made for it.")

#: PD-042. The relative paths the finished message is built from: the verified
#: destination plan and the media library the publish record lives in.
DELIVERY_PLAN_REL = "working/checkpoints/delivery_plan.json"
MEDIA_LIBRARY_REL = "working/checkpoints/media_library.json"

#: PD-042. The style-pick records: the samples P-STYLE-PREVIEW rendered (with
#: one `render` path per variant/slide) and the spec whose `style_directive`
#: per variant is the one-sentence description the client is shown.
SAMPLES_MANIFEST_REL = "working/style-preview/style_samples_manifest.json"
STYLE_SPEC_REL = "working/copy/style_preview_spec.json"

#: PD-031. How many sibling run dirs beside this run are scanned for recorded
#: stage durations when the run's own telemetry has none. Bounds the read; the
#: newest ones win, because they are the most representative of this box.
_ETA_HISTORY_SIBLING_LIMIT = 20

#: PD-042. The literal line the engine reports when it must ask for a pick
#: without having attached the images -- the reporter's transport carries JSON
#: text, never an image. Reported so the operator can decide; the messages
#: themselves still carry each variant's description and its three file paths.
STYLE_PICK_TRANSPORT_LINE = "BLOCKED: transport cannot carry images"

#: PD-042. The literal line the engine reports when it refuses to ask for a
#: pick at all: the samples manifest gives the client nothing to look at.
STYLE_PICK_UNDELIVERED_LINE = "BLOCKED: samples are not delivered to the client"


def _read_run_json(run_dir: Path, rel: str) -> Dict[str, Any]:
    """Read one run-dir JSON object, or {} when it is absent/unreadable.

    PD-042: every message this unit builds reads real records, and a missing
    record must degrade to "nothing to say" -- never to an exception on the
    client transport path, and never to an invented destination.
    """
    try:
        obj = json.loads((Path(run_dir) / rel).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _verified_destination_lines(run_dir: Path) -> List[str]:
    """PD-042: one plain line per VERIFIED delivery destination.

    Only a destination whose own `status` is `verified` counts (the spec's
    "destinations with status verified"); a `planned`, `uploaded` or absent
    status is not a place the client can reach, so it is never named.
    """
    plan = _read_run_json(run_dir, DELIVERY_PLAN_REL)
    lines: List[str] = []
    for dest in plan.get("destinations") or []:
        if not isinstance(dest, dict):
            continue
        if str(dest.get("status") or "").strip() != "verified":
            continue
        where = str(dest.get("url") or dest.get("path")
                    or dest.get("verify_anchor") or "").strip()
        kind = str(dest.get("type") or "file").strip()
        lines.append(f"{kind}: {where}" if where else kind)
    return lines


def _teleprompter_publish(run_dir: Path) -> Tuple[str, bool]:
    """PD-042 / PD-210: (verified web link, a publish record exists at all).

    The publish record (build_deck.publish_teleprompter) writes `status` and
    `public_url`. ONLY a `published` record may put a web link in the client's
    message: a `warned_no_credentials` record carries a URL that was never
    verified live, and handing it over is the defect PD-210 names. The link is
    the record's own verified URL; `media_library.json.teleprompter_public_url`
    is used only when it names that same verified URL.
    """
    rec: Dict[str, Any] = {}
    media_url = str(_read_run_json(run_dir, MEDIA_LIBRARY_REL)
                    .get("teleprompter_public_url") or "").strip()
    try:
        import fix_bundle_complete as _fbc  # flat module beside the package
        rec = _read_run_json(_fbc.resolve_bundle_dir(Path(run_dir)),
                             "teleprompter_publish.json")
    except Exception:  # noqa: BLE001 -- an unreadable record proves nothing
        return "", bool(media_url)
    if not rec:
        # No publish record at all: a media-library URL was never a verified
        # publish, so it is not a link and the client is told so when one exists.
        return "", bool(media_url)
    if str(rec.get("status") or "").strip() != "published":
        return "", True
    live = str(rec.get("public_url") or "").strip()
    if not live:
        return "", True
    if media_url and media_url != live:
        # The two records disagree: the media library names a URL the publish
        # record never verified, so the verified publish URL is the only link.
        return live, True
    return live, True


def _compose_done_message(run_dir: Path) -> str:
    """PD-042: the client's finished message, built from verified records only.

    Returns the ready sentence with one line per verified destination, or ""
    when NO destination is recorded as verified. The caller sends nothing on ""
    and logs `report.done_withheld` -- a deck that cannot say where the work is
    is not a delivered deck. PD-313 calls this same function.
    """
    lines = _verified_destination_lines(run_dir)
    tele, attempted = _teleprompter_publish(run_dir)
    if tele:
        lines.append(f"teleprompter: {tele}")
    if not lines:
        return ""
    body = "\n".join(f"  - {line}" for line in lines)
    msg = f"Your presentation is ready. Here is where to find it:\n{body}"
    if not tele and attempted:
        msg = f"{msg}\n{TELEPROMPTER_NO_LINK_SENTENCE}"
    return msg


def _style_pick_samples_were_sent(run_dir: Path) -> bool:
    """PD-042: True only when the samples manifest records that the images
    actually reached the client on the transport."""
    manifest = _read_run_json(run_dir, SAMPLES_MANIFEST_REL)
    return bool(str(manifest.get("samples_sent_to_client") or "").strip())


def _style_pick_messages(run_dir: Path) -> List[str]:
    """PD-042: the client's style-pick messages, one per variant.

    THE DELIVERY FINDING (recorded in the build report): nothing sends the
    sample images -- `build_deck.run_style_preview_samples` writes the nine
    PNGs and the manifest, and no step attaches them to the client's chat.
    The reporter's transport (a JSON text payload to
    `PRESENTATION_NOTIFY_CMD`) cannot carry an image at all, so the engine
    takes the addendum's fallback branch: ONE message per variant carrying the
    variant letter, its one-sentence style description from
    `working/copy/style_preview_spec.json` (`variants[].style_directive`) and
    the three file paths. It never sends only letters.

    Returns [] when no variant has anything a client could act on -- a pick
    request with no sample, no description and no path is unanswerable, and
    the caller must not send one.
    """
    manifest = _read_run_json(run_dir, SAMPLES_MANIFEST_REL)
    spec = _read_run_json(run_dir, STYLE_SPEC_REL)
    descriptions: Dict[str, str] = {}
    for v in spec.get("variants") or []:
        if isinstance(v, dict):
            vid = str(v.get("id") or "").strip()
            if vid:
                descriptions[vid] = str(v.get("style_directive") or "").strip()
    order: List[str] = []
    renders: Dict[str, List[str]] = {}
    for s in manifest.get("samples") or []:
        if not isinstance(s, dict):
            continue
        vid = str(s.get("variant") or "").strip()
        path = str(s.get("render") or "").strip()
        if not vid or not path:
            continue
        if vid not in renders:
            renders[vid] = []
            order.append(vid)
        renders[vid].append(path)
    for v in manifest.get("variants") or []:
        vid = str(v).strip()
        if vid and vid not in order:
            order.append(vid)
    messages: List[str] = []
    for vid in order:
        paths = renders.get(vid) or []
        desc = descriptions.get(vid) or ""
        if not paths and not desc:
            continue  # nothing this variant can show the client
        parts: List[str] = []
        if desc:
            parts.append(f"Style {vid} — {desc}")
        where = ", ".join(paths)
        parts.append(f"Your 3 style samples are ready: {where}." if where
                     else "Your 3 style samples are ready.")
        parts.append("Reply A, B or C to pick the look for your whole "
                     "presentation. I will wait for you.")
        messages.append("\n".join(parts))
    return messages


def _first_check_reason(reason: str) -> str:
    """The FIRST reason a failed step check reported, out of the single string
    the call path carries.

    RD-05 measured that the engine carries one reason string, not a list:
    `_fail_unit` and `_block` both take `reason: str`, and the substance park
    builds its reason as `f"substance check failed: {'; '.join(notes)}"`. The
    first reason is therefore the head of that string: strip the engine's own
    verdict prefix, then take the first `; `-joined note. Every other call site
    passes a single sentence, which is returned unchanged.
    """
    text = str(reason or "").strip()
    marker = _VERIFIER_VERDICT_PREFIX + ": "
    if text.startswith(marker):
        text = text[len(marker):]
    return text.split("; ", 1)[0].strip()

#: PD-TEST-194: the identifiers a substance verdict names, used to identify WHICH
#: EPISODE a park belongs to by identity rather than by a text prefix (this
#: checker's verdict list is non-deterministic in both order and membership
#: between two attempts of the same episode -- see `_block_is_verifier_sourced`).
#:
#: THE CHECK LABEL IS NOT AN IDENTITY. phase_verifiers builds each line as
#:   f"AF-PROMPT-FLOOR slide-{sid}: {code} -- {detail}"
#: so the literal label `AF-PROMPT-FLOOR` is hard-coded on EVERY line that checker
#: emits. Intersecting ALL `AF-` tokens therefore makes the match a TAUTOLOGY for
#: the only pairing that occurs in reality (block and heal are written by the same
#: verifier call). Independent review MEASURED the consequence: two draws with
#: wholly disjoint autofails (AF-AAA vs AF-ZZZ) matched on the constant label
#: alone. The autofails are the part that varies, and the grammar places them
#: AFTER `slide-<n>:`, so take them from there; keep the all-token form only as a
#: fallback for a verdict that does not follow the grammar.
_VERDICT_AUTOFAIL_RE = re.compile(r"slide-\d+\s*:\s*(AF-[A-Z0-9][A-Z0-9-]*)",
                                  re.IGNORECASE)
_VERDICT_ID_RE = re.compile(r"\bAF-[A-Z0-9][A-Z0-9-]*", re.IGNORECASE)


def _dispatch_blocked_marker(run_dir: Path, phase_id: str) -> Path:
    """The dispatcher's own park marker for a phase (the F9 resolution, with
    the same literal fallback Engine._blocked_marker_path uses so a degraded
    install still finds the marker)."""
    try:
        from . import dispatcher as _dispatcher
        return _dispatcher._blocked_marker_path(Path(run_dir), phase_id)
    except Exception:  # noqa: BLE001 -- see docstring
        return (Path(run_dir) / "working" / "work-orders"
                / f"{phase_id}.dispatch-blocked.txt")


# ---------------------------------------------------------------------------
# PD-TEST-080 (2026-09-11) -- the park marker only binds while its OWNER is
# still alive to own it.
#
# PD-TEST-060 (above) skipped any phase whose dispatcher marker was on disk, on
# the rationale "the dispatcher owns this generation's durable budget". That
# rationale is true only while the dispatcher exists. It routinely outlives its
# owner: the dispatcher re-arms on the Engine's own quarantine (dispatcher
# .should_dispatch keys on the phase's state.json status, and quarantined IS a
# change -- phases.py:3537-3539), sweeps again, fails identically, RE-PARKS and
# re-writes the marker AFTER the Engine cleared it (phases.py:3546), and then
# reaches state.terminal and exits ("run terminal is set -- exiting"). The
# marker is left with no owner, and none of the three marker-clearing sites can
# fire for a phase parked by a CODE bug: dispatcher._reserve_paid_attempt only
# clears on a new approved-input generation (:7806-7810), the Engine only
# clears on a work-order reissue (:2722) which needs a runnable phase, and the
# quarantine clear (:3546) has already happened and been undone.
#
# The result was a closed loop: the code fix is deployed, --resume runs,
# readmission skips the phase because a dead dispatcher's marker is still on
# disk, the phase stays quarantined, _phase_terminal_bad withholds its
# descendants, and the run re-parks identically -- exactly the failure
# PD-TEST-060 was written to eliminate. Measured on
# pres-operator-1d269693-ff54-4b1f-b45a-61dc7d8ca4d4 (terminal BLOCKED, 10/57
# done): four quarantined phases held markers owned by pids 55801 and 71266,
# all dead, and with those markers set aside the same call re-admitted all five
# failed/quarantined phases -- the markers were the sole gate.
#
# THE BUDGET IS STILL NOT BYPASSED, and that is why this is the right seam. The
# durable paid ceiling is the LEDGER (.dispatch-state/<phase>.json: `blocked`,
# `paid_attempts`, DISPATCH_RETRY_CAP), enforced by dispatcher.should_dispatch
# and dispatcher._reserve_paid_attempt -- neither of which this decision
# touches, and neither of which reads the marker. The marker is a SIGNAL ("a
# human needs to look at this"), so a marker whose owner is gone is retired
# here, loudly, rather than left to make the Engine's own park reaction
# (phases.py:3144-3162) fire for a park nobody holds. Every ambiguity resolves
# to LIVE: see dispatcher.park_marker_owner_state.
# ---------------------------------------------------------------------------
_PARK_MARKER_HONOURED_STATES = ("live", "unknown")


def _park_marker_owner_state(run_dir: Any, phase_id: str) -> Tuple[str, str]:
    """dispatcher.park_marker_owner_state for this run dir, degrading to
    "unknown" -- i.e. the marker is honoured -- when that module will not
    import. Same fail-closed fallback discipline as _dispatch_blocked_marker:
    a degraded install must never silently start discarding live parks."""
    try:
        from . import dispatcher as _dispatcher
        return _dispatcher.park_marker_owner_state(Path(run_dir), phase_id)
    except Exception:  # noqa: BLE001 -- see docstring
        return "unknown", "dispatcher module unavailable"


# PD-TEST-155. A phase the Engine still calls `running` may be re-opened ONLY
# when the dispatcher worker named by its own dispatch ledger is provably gone.
# `_ready_queue_tick()` skips `running` outright, so without this the phase is never
# re-planned and its whole descendant subtree waits on it forever. The set is
# the SAME fail-closed vocabulary as the park marker's on purpose: "live" and
# "unknown" both mean HONOUR IT (never reclaim a phase out from under a worker
# that might still be finishing it), and only a positive "orphaned" verdict
# re-opens the phase.
_RUNNING_OWNER_HONOURED_STATES = ("live", "unknown")


def _running_worker_owner_state(run_dir: Any, phase_id: str) -> Tuple[str, str]:
    """dispatcher.running_worker_owner_state for this run dir, degrading to
    "unknown" -- i.e. honoured -- when that module will not import, so a
    degraded install never reclaims a possibly-live phase."""
    try:
        from . import dispatcher as _dispatcher
        return _dispatcher.running_worker_owner_state(Path(run_dir), phase_id)
    except Exception:  # noqa: BLE001 -- see docstring
        return "unknown", "dispatcher module unavailable"


def _retire_orphaned_park_marker(run_dir: Any, phase_id: str) -> bool:
    """Delete a park marker whose owner is provably gone. True when one was
    removed.

    Called BEFORE the phase's status flips to PENDING, deliberately: a crash
    between the two then leaves a still-quarantined phase with no marker (the
    next resume re-admits it, idempotently) instead of a PENDING phase still
    carrying a park nobody owns -- which is the one shape that would make the
    Engine's own F9 park reaction (phases.py:3144) fire for an ownerless park.
    Best-effort: an unlink that fails is reported to the caller, never raised,
    and the readmission itself stands -- the marker is a signal, not the lock."""
    path = _dispatch_blocked_marker(run_dir, phase_id)
    try:
        if path.is_file():
            path.unlink()
            return True
    except OSError:
        pass
    return False


def _block_is_verifier_sourced(ps: Dict[str, Any]) -> bool:
    """True ONLY when the phase's current block is the engine's own SUBSTANCE park
    (PD-TEST-135).

    The gap this closes: `_phase_terminal_bad` treats
    {QUARANTINED, FAILED, BLOCKED, OBSOLETE} as terminal -- it withholds every
    descendant -- but `_READMITTABLE_PHASE_STATUSES` covered only
    FAILED and QUARANTINED. BLOCKED was therefore the ONE status that was
    terminal-bad yet never re-admittable: a phase parked by a substance check
    could not be re-entered on ANY resume, so its descendants stayed withheld
    and the run re-parked identically forever -- even after the checker that
    parked it had been fixed.

    Measured 2026-09-16 on run pres-operator-1d269693: P4-COPY sat
    status="blocked" on "substance check failed: AF-NO-VILLAIN ..." while the
    INSTALLED intelligence_engines_check.check_copy() returned ZERO problems
    against the same copy -- already fixed by PD-TEST-125 -- and 34 downstream
    phases (including PF-DESIGN -> P4-RENDER -> out.pptx) waited on the stale
    string.

    WHY THIS MATCHES A SHAPE, NOT heal's VOCABULARY. An earlier cut tested the
    reason for heal's verifier keywords ("verifier", "verify"); an independent
    review measured that this reopened 12 of 12 crafted OPERATOR park reasons --
    any operator prose mentioning verification -- and so contradicted the rule
    stated immediately above `_READMITTABLE_PHASE_STATUSES` ("Owner-decision
    parks (PHASE_STATUS_BLOCKED, FIX 10) are never re-admitted: only the client
    can make that call") and the pre-existing test
    test_owner_blocked_and_done_phases_are_never_readmitted.

    heal.classify_failure() cannot arbitrate either: it tests
    _OWNER_DECISION_MARKERS FIRST, and the engine appends the boilerplate "An
    owner_skip_approval token for this phase is required to advance it to
    done." to EVERY substance park -- so heal returns owner_decision for the
    very reason P4-COPY carries. Deferring to heal would refuse the one block
    this fix exists to reopen. Both were measured, not assumed.

    The engine's substance park has a shape, so this matches the shape:
      (a) the reason BEGINS with the checker's own verdict prefix, never with
          operator prose; AND
      (b) the phase's MOST RECENT heal event is a verifier_substance event whose
          reason the current block quotes -- the SAME episode -- so a stale
          verifier heal cannot reopen a later dispatcher budget park.
    The class constant comes from heal at module scope (phases.py:40), so it
    cannot drift behind a silent fallback."""
    reason = str(ps.get("blocked_reason") or "").strip()
    if not reason.lower().startswith(_VERIFIER_VERDICT_PREFIX):
        return False
    events = [h for h in (ps.get("heal_events") or []) if isinstance(h, dict)]
    if not events:
        return False
    last = events[-1]
    ev_reason = str(last.get("reason") or "").strip()
    if not ev_reason:
        return False
    # PD-TEST-194 (F2, independent review): the heal event's `class` is DERIVED,
    # not authoritative. phases.py writes it as heal.classify_failure(sub_reason),
    # and _PROVIDER_ERROR_MARKERS matches bare words -- "provider", "timeout",
    # "connection", "quota", "429". A genuine substance verdict that merely
    # MENTIONS the transport is therefore labelled provider_error, and trusting
    # that label left a measurable class of substance parks permanently
    # unreopenable:
    #   "substance check failed: AF-IMAGE-GROUNDING: the image provider returned
    #    429 rate limit for slide-3."  -> class=provider_error -> gate (b) False.
    # The reason is the structural fact; the label is an inference from it.
    # Accept either, so the gate cannot be defeated by vocabulary alone.
    if (last.get("class") != heal.FAILURE_VERIFIER_SUBSTANCE
            and not ev_reason.lower().startswith(_VERIFIER_VERDICT_PREFIX)):
        return False
    # NOTE (delta review): the 60-char test is a SUBSTRING test, not episode
    # equality, so two verdicts from the same check that share a 60-char prefix
    # but different tails would match (measured: OP12). It is not reachable by an
    # operator -- the only writer of a state blocked_reason is Engine._block
    # (phases.py:4039). PD-TEST-194 (F3, independent review) CORRECTS the earlier
    # wording here, which claimed "all its call sites pass engine-authored text
    # beginning with this prefix": an AST sweep of all 21 _block/_fail_unit call
    # sites found EXACTLY ONE whose reason literal starts with the prefix (the
    # substance park itself). The guarantee is the CALL-SITE INVENTORY plus
    # _block being the sole writer -- NOT a property every call site enforces,
    # and nothing in this module enforces it. A future call site that prefixed
    # operator prose with the verdict string WOULD be misread as a verifier park;
    # that hole is latent, not reachable today, and is recorded rather than
    # implied away.
    if reason.startswith(ev_reason) or ev_reason[:60] in reason:
        return True
    # PD-TEST-194 -- THE EPISODE MATCH ABOVE IS STRUCTURALLY FRAGILE, and it was
    # measured inert on the very park this function exists to reopen.
    #
    # Both gates above pass for the live P4-PROMPT park (the reason begins with
    # the checker's prefix, and the newest heal event IS a verifier_substance
    # event), and the function still returned False -- so PD-TEST-135's re-open
    # path never fired and the phase could not be re-entered on ANY resume. The
    # two verdicts, from the SAME checker on the SAME phase in the SAME episode:
    #
    #   blocked_reason : substance check failed: ... slide-1: AF-WORLD-SCALE -- ;
    #                    ... AF-FACE-PROMPT-MISSING -- ; ... AF-LIGHT-...
    #   heal ev_reason : substance check failed: ... slide-1: AF-FACE-PROMPT-MISSING
    #                    -- ; ... AF-LIGHT-PROMPT-MISSING -- ; ... AF-P-DENSITY ...
    #
    # Neither `startswith` nor the 60-char substring can hold, because the lists
    # differ in BOTH order and membership -- the block leads with AF-WORLD-SCALE
    # (absent from the heal event) and the heal event carries AF-P-DENSITY
    # (absent from the block). A text-prefix episode test assumes the checker
    # emits one stable string; this checker does not. PD-TEST-190 measured that
    # its omissions are NON-DETERMINISTIC (which required family is missing
    # varies per draw), so the tail of the verdict -- and often its head -- moves
    # BETWEEN ATTEMPTS OF THE SAME EPISODE. Any park whose verdict list shifted
    # was therefore misclassified as an operator park and could never be
    # reopened, which is the exact defect PD-TEST-135 was written to fix.
    #
    # WHAT IS ACTUALLY INVARIANT is the IDENTITY OF THE FAILING CHECKS, not their
    # order or the prose between them. So compare the check-id SETS. This keeps
    # every protection the note above relies on: the caller has already required
    # the checker's own verdict prefix (so operator prose cannot reach here), and
    # the newest heal event has already been required to be a verifier_substance
    # event (so a stale verifier heal cannot reopen a LATER dispatcher budget
    # park -- that park's text does not carry the prefix and is rejected at the
    # gate above). A single shared failing check id, in an episode the phase's own
    # newest verifier heal produced, is the same episode by identity rather than
    # by string luck.
    block_ids = _verdict_check_ids(reason)
    heal_ids = _verdict_check_ids(ev_reason)
    if block_ids and heal_ids:
        return bool(block_ids & heal_ids)
    if block_ids or heal_ids:
        # PD-TEST-194 (mixed grammar, independent delta review): EXACTLY ONE side
        # carries structural autofails. That side is specific; the other names no
        # autofail at all, so it cannot CONTRADICT it -- and refusing here was a
        # reachable FALSE NEGATIVE. Both shapes are real and produced by the SAME
        # checker (phase_verifiers emits the detailed
        # "AF-PROMPT-FLOOR slide-<n>: <code> -- <detail>" and the summary-only
        # "AF-PROMPT-FLOOR: <verdict>" / "AF-PROMPT-FLOOR: check_prompt_qc_
        # deterministic returned pass:false"). The heal is written from one draw
        # and the block from the next, so a phase whose verdict flips between
        # draws lands here -- measured on BASE as True, and my first cut of the
        # fallback closure made it False, i.e. one narrow shape of the very
        # defect this PR exists to fix.
        #
        # This does NOT reopen F1's tautology: that was two STRUCTURED verdicts
        # with disjoint autofails matching on the constant label, which the
        # intersection above still rejects.
        return True
    # PD-TEST-194 (adversarial self-probe, closing a hole F1 left open): when
    # either verdict lacks the `slide-<n>:` grammar the set match CANNOT be used,
    # and falling back to "all AF- tokens" silently reintroduced the very
    # tautology F1 removed -- two grammar-less verdicts sharing only the constant
    # label would match. That path is REACHABLE: phase_verifiers emits
    #   "AF-PROMPT-FLOOR: check_prompt_qc_deterministic returned pass:false"  and
    #   f"AF-PROMPT-FLOOR: {verdict}"
    # So when there is no structural identity to compare, fall back to the
    # ORIGINAL text tests (already tried above) and otherwise stay CLOSED. A
    # park we cannot identify is not a park we reopen.
    return False


def _verdict_check_ids(text: str) -> set:
    """The autofail/check identifiers a substance verdict names, order-insensitive.

    PD-TEST-194. A verdict reads
    `substance check failed: <CHECK> slide-1: <AUTOFAIL> -- ; <CHECK> slide-1: ...`
    so the identifiers are the `AF-...` autofail tokens plus the leading check
    names. Extracting the `AF-` tokens is enough to identify the episode: they are
    the checker's own vocabulary, they are not free prose, and two unrelated
    episodes do not share them by accident."""
    return {m.upper() for m in _VERDICT_AUTOFAIL_RE.findall(text or "")}


def readmit_retryable_phases(state: Dict[str, Any], *,
                             orphan_running_disposition: str = "pending",
                             only_orphaned_running: bool = False
                             ) -> List[Dict[str, Any]]:
    """Reset FAILED/QUARANTINED phases -- and verifier-parked BLOCKED phases
    (PD-TEST-135) -- to PENDING so the next run re-enters them.
    Returns one record per re-admitted phase; each record is also
    appended to that phase's `readmissions` history and to the run-level
    state["resume_readmissions"]. The phase's `attempts`, `heal_events`,
    `failed_rc`/`failed_reason` are PRESERVED -- the failed attempt is never
    erased, and the next attempt increments the same counter.

    A phase is skipped only while the dispatcher that parked it is STILL ALIVE
    (PD-TEST-080: a marker whose owner is gone is adjudicated by
    dispatcher.park_marker_owner_state and retired, and its record carries
    `orphaned_park_marker` / `orphaned_park_marker_retired`).

    Called from __main__._reset_parked_state, the shared --run/--resume
    unpark helper (FIX 22), so both entry verbs stay identical.

    ITEM 9(b) -- THE SUPERVISOR-SWEEP MODE. supervisor.supervise() calls this
    with only_orphaned_running=True and orphan_running_disposition="failed"
    when it finds, mid-run, a phase left `running` by a dead engine on a path
    where it will NOT restart one (stale run, restart budget spent). The
    adjudication is this function's own -- same _running_worker_owner_state
    verdict, same honoured set, same reclaim record -- because a second,
    drifting orphan definition is exactly what PD-TEST-155's fix forbids.
    Two deliberate differences, both forced by the caller's shape:
      * only_orphaned_running: FAILED/QUARANTINED/verifier-BLOCKED phases are
        NOT touched. Re-admitting them is the startup path's job, where a
        fresh engine exists to service the pending phase; a sweep that
        flipped them with no engine present would just re-bury them.
      * disposition "failed": the startup path re-opens to PENDING because
        an engine is starting NOW to service it. The sweep's whole premise
        is that no engine is coming, so PENDING would leave the subtree in
        waiting_dependency forever -- the forever state being fixed. FAILED
        is terminal-bad (_phase_terminal_bad), so the subtree is released
        to the run's normal failure path, with the orphan reason recorded
        as the phase's failed_reason.
    The defaults preserve the startup path's behaviour exactly."""
    run_dir = state.get("run_dir") or "."
    readmitted: List[Dict[str, Any]] = []
    for ps in state.get("phases") or []:
        pid = ps.get("id")
        if not pid:
            continue
        status = ps.get("status")
        if only_orphaned_running and status != PHASE_STATUS_RUNNING:
            continue
        _reclaimed_running: Optional[str] = None
        if status == PHASE_STATUS_RUNNING:
            # PD-TEST-155: a phase left `running` by an engine that died mid-wait
            # is ORPHANED, and nothing else in the engine can rescue it --
            # `_ready_queue_tick()` collects `running` into its own bucket and
            # `continue`s, so it is never re-planned, never expired, and (being
            # neither terminal-bad nor done) it silently holds its entire
            # descendant subtree in `waiting_dependency` forever. The run ends up
            # INERT with a full queue and zero dispatches.
            #
            # This function is called ONLY from __main__._reset_parked_state, on
            # the --run/--resume startup path, INSIDE RunLock's exclusive flock --
            # so by the time we are here no other engine is servicing this run,
            # and a `running` status can only be a leftover. The verdict below is
            # still taken from the phase's own dispatch ledger rather than from
            # that argument alone, and every ambiguity resolves to "honoured"
            # (fail closed), so a phase whose worker is genuinely alive is never
            # reclaimed out from under it.
            owner_state, owner_detail = _running_worker_owner_state(run_dir, pid)
            if owner_state in _RUNNING_OWNER_HONOURED_STATES:
                continue
            _reclaimed_running = owner_detail
        elif status not in _READMITTABLE_PHASE_STATUSES:
            # PD-TEST-135: a verifier-parked BLOCKED phase is re-openable so the
            # repaired checker actually reaches it; an operator park is not.
            if not (status == PHASE_STATUS_BLOCKED
                    and _block_is_verifier_sourced(ps)):
                continue
        owner_state, owner_detail = _park_marker_owner_state(run_dir, pid)
        if owner_state in _PARK_MARKER_HONOURED_STATES:
            # The dispatcher owns this generation's durable budget -- and it is
            # still running to enforce it.
            continue
        record: Dict[str, Any] = {
            "phase": pid,
            "at": utcnow(),
            "prior_status": ps.get("status"),
            "prior_attempts": ps.get("attempts"),
            # PD-TEST-155: name the reclaim so the audit trail says WHY a phase
            # that was `running` is suddenly pending again -- and carry the
            # phase's own `waiting_for` so the artifact it was blocked on is on
            # the record rather than only in the state being overwritten.
            **({"reclaimed_orphaned_running": _reclaimed_running,
                "reclaimed_waiting_for": list(ps.get("waiting_for") or []),
                "reclaimed_waited_seconds": ps.get("waited_seconds")}
               if _reclaimed_running else {}),
            # PD-TEST-135: record the reason ACTUALLY being cleared, which
            # depends on which status is being re-admitted.
            #   * blocked -> blocked_reason is the one being adjudicated. Both
            #     reviews flagged the opposite order: the live P4-COPY record
            #     carries a STALE quarantined_reason ("agent-authored phase
            #     produced nothing within 60 minutes"), so a reopened BLOCK
            #     named a missing-artifact cause instead of the substance
            #     verdict.
            #   * failed/quarantined -> the mirror case, measured on the live
            #     run: P-U-DESIGN-SALES carries BOTH a stale substance
            #     blocked_reason AND the quarantined_reason that actually parked
            #     it ("dispatcher retry ceiling: 8 consecutive identical 'error'
            #     dispatch outcomes"), with failed_reason None. Blocked-first
            #     would log the stale block for a phase that was never blocked.
            # Control flow is unaffected either way; this is the audit trail.
            "prior_reason": (
                ((ps.get("blocked_reason") or ps.get("quarantined_reason")
                  or ps.get("failed_reason"))
                 if ps.get("status") == PHASE_STATUS_BLOCKED else
                 (ps.get("quarantined_reason") or ps.get("failed_reason")
                  or ps.get("blocked_reason")))),
        }
        if owner_state == "orphaned":
            record["orphaned_park_marker"] = owner_detail
            record["orphaned_park_marker_retired"] = _retire_orphaned_park_marker(
                run_dir, pid)
        ps.setdefault("readmissions", []).append(record)
        ps["readmitted_at"] = record["at"]
        if _reclaimed_running and orphan_running_disposition == "failed":
            # ITEM 9(b) supervisor disposition (see the docstring): no
            # engine is coming to service this phase, so it is marked
            # FAILED with the orphan reason -- terminal-bad, releasing its
            # subtree to the normal failure path -- instead of PENDING,
            # which would re-bury the subtree in waiting_dependency.
            ps["status"] = PHASE_STATUS_FAILED
            ps["failed_reason"] = (
                f"orphaned running phase reclaimed by the supervisor "
                f"sweep: {_reclaimed_running}")
            ps["failed_at"] = record["at"]
            record["orphan_disposition"] = "failed"
        else:
            ps["status"] = PHASE_STATUS_PENDING
        readmitted.append(record)
    if readmitted:
        state.setdefault("resume_readmissions", []).extend(readmitted)
    return readmitted

def _critical_path_len(pid: str, dag: Dict[str, List[str]], memo: Dict[str, int]) -> int:
    """Longest chain of ARTIFACT-DEPENDENT descendants below pid (the dag is
    the artifact graph in execution_plan.build_edges adjacency shape:
    producer -> [dependents]; it is cycle-free by construction --
    load_phase_dag / topological_sort validated it). This is the scheduling
    priority: a phase sitting on the head of the longest downstream chain
    starts before one that blocks nothing."""
    if pid in memo:
        return memo[pid]
    best = 0
    for child in dag.get(pid, ()):
        c = _critical_path_len(child, dag, memo)
        if c > best:
            best = c
    memo[pid] = best + 1
    return memo[pid]


class _SafeFormatDict(dict):
    """str.format_map() helper: a {token} in a manifest-authored client_report
    template that this dict does not recognize resolves to "" instead of
    raising KeyError (which would abort phase reporting entirely) or leaving
    the literal '{token}' in the client-facing message (the exact defect this
    fix exists to close). Only {k}/{N}/{name}/{eta} are ever populated today;
    this is forward defense for a future manifest edit that adds a new token
    to the template without a matching code change."""

    def __missing__(self, key: str) -> str:
        return ""

# ---------------------------------------------------------------------------
# The engine.
# ---------------------------------------------------------------------------
class Engine:
    def __init__(self, run_dir: Path, manifest: Manifest, store: StateStore,
                 state: Dict[str, Any], dry_run: bool = False) -> None:
        self.run_dir = run_dir
        self.manifest = manifest
        self.store = store
        self.state = state
        self.dry_run = dry_run
        self.report = Reporter(state, store, manifest)
        # PD-018b: (client_label, client_visible) per phase, read from the
        # manifest's own retokened phase entries (PD-018a). The Phase dataclass
        # does not parse these two fields, so the raw manifest mapping is the
        # single source -- never a phase id or role name turned into copy.
        self._client_meta: Dict[str, Tuple[str, bool]] = {}
        _raw = getattr(manifest, "raw", None)
        if isinstance(_raw, dict):
            for _entry in _raw.get("phases") or []:
                if isinstance(_entry, dict) and _entry.get("id"):
                    self._client_meta[str(_entry["id"])] = (
                        str(_entry.get("client_label") or "").strip(),
                        bool(_entry.get("client_visible", True)))
        from .board import BoardMirror
        try:
            self.board = BoardMirror(run_dir, state, store, self.report)
        except Exception:
            self.report.event("warn", "board init failed — running without board mirror")
            self.board = None
        # FIX 1: wave execution runs independent phases concurrently, so every
        # mutation of the shared run state (self.state, store.save, report,
        # board mirror) is guarded by this engine-level lock. RLock, because
        # the guarded call sites re-enter each other (run_phase -> _checkpoint
        # -> _phase_state; run_phase -> report -> store.save).
        self._state_lock = threading.RLock()
        # FIX 5 (emitter): rows accepted into the durable jsonl that are still
        # waiting to be mirrored to the CC ingest route. Flushed (under the
        # state lock) by _emit_stage_timing at 100-row boundaries and on the
        # run_summary row; also flushed on every early run() exit and on a
        # phase crash so completed-phase telemetry is never stranded.
        self._telemetry_cc_pending: List[Dict[str, Any]] = []
        # FIX 25 (MASTER Part 8): the per-phase nonce file minted by the most
        # recent _script_nonce_env call; None once consumed/cleared.
        self._script_nonce_file: Optional[Path] = None

    # -- Option B child cards -----------------------------------------------
    def _child_card_meta(self, phase: Phase) -> Tuple[str, str]:
        """(title, description) for phase.id's Command Center child card."""
        return (
            f"{phase.id} — {phase.owning_role}",
            f"Phase {phase.id} of presentation build {self.run_dir.name}, "
            f"owned by {phase.owning_role}.",
        )

    # -- state helpers ----------------------------------------------------
    def _phase_state(self, pid: str) -> Dict[str, Any]:
        with self._state_lock:
            for ps in self.state.setdefault("phases", []):
                if ps["id"] == pid:
                    return ps
            ps = {"id": pid, "status": PHASE_STATUS_PENDING, "artifacts": [],
                  "sha256": {}, "attempts": 0, "heal_events": [],
                  "attested_at": None}
            self.state["phases"].append(ps)
            return ps

    def _checkpoint(self, pid: str, **fields: Any) -> None:
        """Invariant 3: called BEFORE an expensive call, and again after success."""
        with self._state_lock:
            ps = self._phase_state(pid)
            ps.update(fields)
            hb = self.state.setdefault("heartbeat", {})
            hb["last_checkpoint_at"] = utcnow()
            hb["current_phase"] = pid
            # The watchdog is read-only and must not resolve a manifest (Super Spec 8.3). The engine,
            # which already has the pinned Phase, writes the two numbers the watchdog needs.
            try:
                ph = self.manifest.phase_or_none(pid)
            except AttributeError:
                ph = None
            if ph is not None:
                hb["interval_minutes"] = ph.heartbeat_interval_minutes
                hb["budget_minutes"] = ph.budget_minutes
                hb["interval_source"] = ("manifest_heartbeat_minutes" if ph.heartbeat_minutes
                                         else "phase_budget_fallback")
            self.store.save(self.state)
            # FIX-20 (D19): checkpoint phase state to disk so a compaction that
            # drops in-memory history cannot lose it. Best-effort — a working-set
            # checkpoint failure must never block the phase loop (mirrors the
            # invariant-1 fail-soft discipline of the board mirror).
            # FIX 26 (MASTER Part 8): stat-only by default. A checkpoint that
            # reads every PNG's bytes on a 40-slide dir blew the 100 ms bar
            # inside P4-RENDER; the measurement is now stat-based (size +
            # mtime), and the real byte read happens ONLY on a phase-completion
            # checkpoint (fields["status"] == "done") where attestation needs
            # it. This keeps the hot loop under budget by construction.
            try:
                from . import workingset
                workingset.checkpoint_phase(
                    self.run_dir, pid, self.state, self.store,
                    hash_on_completion=bool(fields.get("status") == "done"))
            except Exception:  # noqa: BLE001
                pass

    # -- PRES-052: supervised relay helper ----------------------------------
    def _relay_emit(self, kind: str, text: str, stage: str = "") -> None:
        """PRES-052: emit one supervised-relay row under the state lock.

        Best-effort by contract: the relay module never raises, and this
        wrapper swallows even an import failure so an old/new module skew
        keeps the pre-fix engine behavior byte-for-byte.
        """
        try:
            with self._state_lock:
                try:
                    from . import relay as _relay
                except ImportError:
                    import relay as _relay  # type: ignore[no-redef]
                _relay.emit(self.state, self.run_dir, kind, text,
                            stage=stage, store=self.store)
        except Exception:  # noqa: BLE001 — never let the relay break a phase
            pass

    def _relay_session_open(self) -> None:
        """PRES-052: open the supervised relay session at job start."""
        try:
            with self._state_lock:
                try:
                    from . import relay as _relay
                except ImportError:
                    import relay as _relay  # type: ignore[no-redef]
                _relay.session_open(self.state, self.run_dir, store=self.store)
        except Exception:  # noqa: BLE001 — never let the relay break a run
            pass

    # -- FIX 30: engine-written attestations --------------------------------
    def _engine_attest(self, phase: Phase, substance_verified: bool,
                       shas: Dict[str, str], method: str,
                       notes: Optional[List[str]] = None) -> None:
        """FIX 30 — attestations WRITTEN BY THE ENGINE.

        Every phase this engine marks done appends ONE row to
        working/checkpoints/process_manifest.json["phase_attestations"]:

          {phase_id, owning_role, status: "done", method,
           substance_verified, artifact_sha256, artifact_sha,
           attested_at (tz-aware ISO from the engine's own clock — never a
           placeholder T00:00:00),
           attested_by: "engine:<pid>"}

        attested_by is the WRITER IDENTITY the shared phase chain gate
        (build_deck.check_phase_preconditions) now requires: a row without an
        "engine:"-prefixed attested_by is a hand-edited / self-minted shape and
        satisfies nothing, even when it carries a completed status and
        substance_verified True. Both engine writers sign the same way — the
        engine above and run_signature_deck.attest_phase — so the ledger rows
        are indistinguishable-by-shape from hand rows only in the sense that a
        hand editor must forge the attested_by to launder one, and the
        artifact_sha256 (deterministic over the banked artifact set) plus the
        tz-aware timestamp make the row auditable.

        The read-modify-write runs under the engine lock, so concurrent wave
        siblings append without losing each other's rows (every checkpoint in
        this module is lock-guarded; the ledger write keeps the same
        discipline). Best-effort by contract at the END of a completed phase:
        a ledger write failure is loud on stderr and must never block a
        finished phase from reporting or the run from advancing — the row is
        skipped, remaining on stderr for the operator."""
        sha = _combined_artifact_sha(shas)
        row = {
            "phase_id": phase.id,
            "owning_role": phase.owning_role,
            "status": PHASE_STATUS_DONE,
            "method": method,
            "substance_verified": bool(substance_verified),
            "artifact_sha256": sha,
            "artifact_sha": sha,
            "attested_at": utcnow(),
            "attested_by": _ENGINE_ATTESTED_BY_PREFIX + str(os.getpid()),
        }
        if notes:
            row["notes"] = list(notes)
        try:
            with self._state_lock:
                mpath = _process_manifest_path(self.run_dir)
                obj = _load_process_manifest(self.run_dir)
                obj.setdefault("phase_attestations", [])
                obj["phase_attestations"].append(row)
                _atomic_write_json(mpath, obj)
        except Exception as exc:  # noqa: BLE001 — stamping must never block completion
            print(
                f"WARN: engine attestation for {phase.id} not written to "
                f"process_manifest.json: {exc!r}",
                file=sys.stderr)

    # -- fix/run-slides: converter routing ---------------------------------
    # ROOT CAUSE (live run pj_34a56a26caca04532ec6e9cba6, 2026-08-18): P-CONVERTER
    # (manifest order -1) declares "converter_path": true and a routing_note of
    # "Content-first path only" -- but nothing in this package ever read either
    # field, so every deck, including a from_scratch deck with no source to
    # convert, walked straight into P-CONVERTER's substance verifier, which
    # then demanded a "slides" key inside working/copy/intake.json that NO
    # writer in this codebase (production or otherwise) ever produces -- the
    # owning role's own SOP (content-to-presentation-architect/how-to.md line
    # 25: "You never build slides yourself... Your single deliverable is the
    # source-derived presentation brief") confirms this phase's real output is
    # a source brief, not a "slides" key, and that it only applies when a
    # content source exists at all (creation_mode content_personal /
    # content_general -- build_deck.py:8212 CREATION_MODES). This is a
    # dispatch/routing defect, not a substance-check defect: the fix routes
    # converter-only phases around a from_scratch deck instead of touching
    # what the substance check demands of a deck the phase actually applies to.
    _CONTENT_FIRST_CREATION_MODES = ("content_personal", "content_general")

    def _deck_creation_mode(self) -> Optional[str]:
        """Best-effort read of working/copy/intake.json's creation_mode.

        Returns None on ANY absence/parse failure -- a routing decision that
        depends on this must NEVER skip a phase on missing information, only
        on a positively-read, confirmed creation_mode. This mirrors the
        fail-open-to-full-enforcement posture the rest of this module already
        uses (e.g. _artifacts_present, the substance verifier's FAIL-HARD
        rule): when in doubt, the phase still runs and still has to earn its
        pass the normal way.
        """
        p = self.run_dir / "working" / "copy" / "intake.json"
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(obj, dict):
            return None
        val = obj.get("creation_mode")
        return val if isinstance(val, str) and val else None

    def _deck_type(self) -> Optional[str]:
        """Best-effort read of working/copy/intake.json's `deck_type` -- the
        SOP-governed, authoritative "is this deck a signature presentation"
        axis (see _SIGNATURE_DECK_TYPE for why this field and not
        presentation_type/signature_source).

        Returns None on ANY absence/parse failure -- exactly the same
        fail-open-to-full-enforcement contract as _deck_creation_mode above:
        the signature-only routing decision may NEVER skip a phase on missing
        information, only on a positively-read, confirmed deck_type. When in
        doubt the phase still runs and still has to earn its pass the normal
        way (and the SP gates fail closed on a signature deck that cannot
        prove its type).

        Read from the same source the CLIENT-FACING filter already reads
        (_client_deck_shape), so the walk and the step-count message can never
        disagree about this run's deck type."""
        return self._client_deck_shape().get("deck_type") or None

    # -- B2b: CLIENT-FACING deck-shape + step-count/message rendering -------
    def _client_deck_shape(self) -> Dict[str, Any]:
        """Best-effort read of intake.json's deck-shape signals for
        CLIENT-FACING messages/counts ONLY (mirrors
        run_signature_deck._client_deck_shape 1:1). `*_known` is False
        whenever this run's intake.json does not yet declare that signal;
        callers MUST treat known=False as "do not filter on this signal" --
        never guess (same fail-safe rule as _deck_creation_mode above)."""
        p = self.run_dir / "working" / "copy" / "intake.json"
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            obj = {}
        if not isinstance(obj, dict):
            obj = {}
        deck_type = str(obj.get("deck_type") or "").strip()
        creation_mode = str(obj.get("creation_mode") or "").strip()
        pre_capture = obj.get("pre_presentation_capture")
        if not isinstance(pre_capture, dict):
            pre_capture = {}
        sales_checkout = str(pre_capture.get("WANT_SALES_CHECKOUT") or "").strip().lower()
        vsl_page = str(pre_capture.get("WANT_VSL_PAGE") or "").strip().lower()
        return {
            "deck_type": deck_type,
            "deck_type_known": bool(deck_type),
            "is_signature": deck_type == _SIGNATURE_DECK_TYPE,
            "creation_mode_known": bool(creation_mode),
            "is_content_first": creation_mode in self._CONTENT_FIRST_CREATION_MODES,
            "sales_checkout_known": bool(sales_checkout),
            "wants_sales_checkout": sales_checkout == "yes",
            "vsl_known": bool(vsl_page),
            "wants_vsl": vsl_page == "yes",
        }

    def _client_visible_phases(self, phases: List[Phase]) -> List[Phase]:
        """The subset of `phases` (kept in manifest `order`) a CLIENT should
        be told about for THIS run's deck shape -- filters out only the
        phases that do no real work on this deck (defer-unless-applicable,
        per FABLE-TRUTH SS1 / MASTER-WORK-ORDER B2/B2b). Returns the full
        input unchanged whenever a signal is not yet knowable (fail-safe).

        Does NOT change `phases` itself, the attestation chain, the DAG, or
        anything the phase walk/dispatch loop iterates -- this is
        display-only, consumed solely by the ack message and
        _render_client_report_msg's per-phase {k}/{N}."""
        shape = self._client_deck_shape()
        ordered = sorted(phases, key=lambda p: p.order)
        visible = []
        for ph in ordered:
            if ph.id in _CONVERTER_ONLY_PHASE_IDS:
                if shape["creation_mode_known"] and not shape["is_content_first"]:
                    continue  # positively known non-content-first deck: no-ops
            elif ph.id in _SP_ONLY_PHASE_IDS:
                if shape["deck_type_known"] and not shape["is_signature"]:
                    continue  # positively known non-signature deck: no-ops
            elif ph.id in _SALES_CHECKOUT_ONLY_PHASE_IDS:
                if shape["sales_checkout_known"] and not shape["wants_sales_checkout"]:
                    continue  # positively known decline: no-ops
            elif ph.id in _VSL_ONLY_PHASE_IDS:
                if shape["vsl_known"] and not shape["wants_vsl"]:
                    continue  # positively known decline: no-ops
            else:
                # defers_unless-gated optional phase (DESIGN-OPUS §4, merged
                # 2026-09-01): visible ONLY when this run's intake proves the
                # gate open. Fail-safe: no intake record or unevaluable gate
                # keeps the phase visible (unknown widens).
                gate = getattr(ph, "defers_unless", None)
                if gate:
                    intake = self.state.get("intake") if isinstance(self.state, dict) else None
                    if not isinstance(intake, dict) or not intake:
                        intake = load_intake(self.run_dir)
                    if intake:
                        from .defers import evaluate_defers_unless
                        try:
                            if not evaluate_defers_unless(gate, intake):
                                continue  # provably deferred by intake
                        except Exception:
                            pass  # cannot prove closed -> keep visible
            visible.append(ph)
        return visible

    def _client_rendered_phases(self, phases: List[Phase]) -> List[Phase]:
        """The phases that WILL actually send this deck's client a message:
        in the deck-filtered visible list (`_client_visible_phases`) AND
        declared `client_visible: true` with a non-empty plain client_label.

        PD-018b item-4 ruling: N in "Step {k} of {N}" must be the number of
        RENDERED phases, not the deck-filtered count. A hidden or
        deck-deferred phase sends nothing, so counting it left the client's
        step numbers gapped (16 rendered phases read as k of 46).

        Ceiling: a manifest template that formats to an empty string (e.g. a
        template that is only `{eta}` with no eta) is still counted here; no
        real manifest phase declares one, and the fallback default always
        renders a label.
        """
        out: List[Phase] = []
        for ph in self._client_visible_phases(phases):
            label, client_visible = self._phase_client_meta(ph)
            if client_visible and label:
                out.append(ph)
        return out

    def _client_phase_index(self, phase_id: str,
                            phases: List[Phase]) -> Tuple[Optional[int], int]:
        """CLIENT-FACING (k, N) for phase_id against the phases this deck's
        client is actually told about (`_client_rendered_phases`). k is None
        when phase_id is being walked/attested (the phase enforcement never
        skips it) but is NOT one of the N steps the client was told to expect
        -- e.g. a hidden phase, P-CONVERTER on a non-content-conversion deck,
        or an SP-only phase on a non-signature deck. N is always the rendered
        count."""
        rendered = self._client_rendered_phases(phases)
        for i, ph in enumerate(rendered):
            if ph.id == phase_id:
                return i + 1, len(rendered)
        return None, len(rendered)

    def _phase_client_meta(self, phase: Phase) -> Tuple[str, bool]:
        """(client_label, client_visible) for `phase` from the loaded manifest.

        Fail-safe: an unknown phase (a synthetic Phase a test built, or a
        manifest entry without the field) is treated as VISIBLE with an empty
        label, so nothing is silently suppressed for a reason the engine cannot
        see.
        """
        meta = getattr(self, "_client_meta", None)
        if not isinstance(meta, dict):
            return ("", True)
        return meta.get(phase.id, ("", True))

    def _render_client_report_msg(self, phase: Phase, kind: str) -> str:
        """Render phase.client_report's start/done template for the client,
        substituting {k}/{N}/{client_label}/{eta} for real -- and NEVER sending
        a phase's own internal text.

        PD-018b: returns "" (the caller sends nothing) when the phase is
        declared `client_visible: false`, when it has no step number for this
        deck (k is None), or when the manifest gives it no client label. The
        returned text never carries a manifest phase id or a role name; a
        template or default that would is replaced by the plain default.

        Fails safe in two independent ways:
          1. deck shape unknown  -> the deck filter widens to the full phase
             superset instead of asserting a smaller number (only phases the
             manifest marks client_visible and labels count toward N).
          2. a malformed manifest template (stray brace) -> caught and
             replaced with the plain default message, never raised, never
             leaked partially-formatted.
        """
        label, client_visible = self._phase_client_meta(phase)
        if not client_visible or not label:
            return ""
        k, n = self._client_phase_index(phase.id, self.manifest.phases)
        if k is None:
            # Walked/attested internal step, not one of this deck's N client
            # steps: the client hears nothing rather than a fabricated number.
            return ""
        tmpl_key = "start_template" if kind == "start" else "done_template"
        default = (f"Step {k} of {n} — {label} — starting" if kind == "start"
                   else f"Step {k} of {n} — {label} — complete")
        tmpl = phase.client_report.get(tmpl_key) or default
        eta_val = phase.client_report.get("eta_minutes") or phase.client_report.get("eta")
        eta_str = f" (ETA ~{eta_val} min)" if (kind == "start" and eta_val) else ""
        fields = _SafeFormatDict(k=k, N=n, client_label=label, name=label, eta=eta_str)
        if "{" not in tmpl:
            text = tmpl  # nothing to substitute (default string, or a static template)
        else:
            try:
                text = tmpl.format_map(fields)
            except (ValueError, IndexError):
                # Malformed template syntax (e.g. a stray unmatched '{' or '}') --
                # never let a bad template string reach the client verbatim, and
                # never crash phase reporting over it.
                text = default
        if phase.id in text or (phase.owning_role and phase.owning_role in text):
            text = default
        if kind == "start" and text:
            # PD-031: the client's "how long is left" sentence. Computed from
            # recorded durations only; "" when the box has no history, so the
            # client sees nothing rather than an invented number.
            eta_sentence = self._client_eta_sentence()
            if eta_sentence:
                text = f"{text} {eta_sentence}"
        return text

    def _stage_timing_medians(self) -> Dict[str, float]:
        """PD-031: per-phase MEDIAN recorded duration, from the box's own
        stage-timing history -- the same source `eta` is filled from today
        (`_observed_stage_seconds`, `_emit_stage_timing`, FIX 5's
        working/telemetry/stage-timings.jsonl `phase_exit` rows).

        This run's own file comes first, then the run dirs beside it under the
        same runs root, so a fresh run still speaks from what the box measured
        before it. A phase with no recorded row has no median and is absent --
        never defaulted to a guessed constant.

        Ceiling: the newest `_ETA_HISTORY_SIBLING_LIMIT` sibling run dirs are
        scanned. Upgrade path: a durable per-phase history file if a box ever
        needs cross-root history.
        """
        files: List[Path] = [self._telemetry_dir() / "stage-timings.jsonl"]
        try:
            siblings = sorted(p for p in self.run_dir.parent.iterdir()
                              if p.is_dir() and p != self.run_dir)
        except OSError:
            siblings = []
        for sib in siblings[-_ETA_HISTORY_SIBLING_LIMIT:]:
            files.append(sib / "working" / "telemetry" / "stage-timings.jsonl")
        samples: Dict[str, List[float]] = {}
        for path in files:
            try:
                with path.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(row, dict) or row.get("event") != "phase_exit":
                            continue
                        pid = row.get("phase_id")
                        dur = row.get("duration_s")
                        if not pid or isinstance(dur, bool) \
                                or not isinstance(dur, (int, float)):
                            continue
                        samples.setdefault(str(pid), []).append(float(dur))
            except OSError:
                continue
        return {pid: statistics.median(vals) for pid, vals in samples.items() if vals}

    def _client_eta_sentence(self) -> str:
        """PD-031: `About <N> minutes to go.` for the START message, or "".

        N is the sum of the MEDIAN recorded durations of the phases still
        ahead of the run, rounded to whole minutes. Nothing is stated unless
        every minute of it came from a recorded duration: no median for any
        remaining phase -> no sentence.
        """
        medians = self._stage_timing_medians()
        if not medians:
            return ""
        remaining: List[str] = []
        for ph in self.manifest.phases:
            status = PHASE_STATUS_PENDING
            for ps in self.state.get("phases") or []:
                if ps.get("id") == ph.id:
                    status = ps.get("status") or PHASE_STATUS_PENDING
                    break
            if status in (PHASE_STATUS_DONE, PHASE_STATUS_DEFERRED,
                          PHASE_STATUS_OBSOLETE):
                continue
            remaining.append(ph.id)
        total_s = sum(medians[pid] for pid in remaining if pid in medians)
        minutes = int(round(total_s / 60.0))
        if minutes < 1:
            return ""
        return f"About {minutes} minutes to go."

    def _route_around_converter_phase(self, phase: Phase, creation_mode: str) -> None:
        """Record a converter_path phase as not applicable to this deck, WITHOUT
        running its executor or its substance verifier, and WITHOUT disguising
        the routing decision as a genuine execution.

        This is not an owner_skip_approval bypass (that mechanism silences a
        gate that fired; this phase's gate never fires at all, because the
        phase itself does not apply). status="done" so certificate/gap/
        all_done accounting stays consistent with a deck that never had this
        phase's precondition to begin with -- but `routed_around` +
        `routed_around_reason` make the distinction from a real, verified
        execution fully auditable, permanently, in state.json and the event
        log. verifier_ok stays None (never checked, not "checked and passed")
        and artifacts stays empty (nothing was produced), so
        _mint_process_certificate's substance_unverified scan
        (verifier_ok is None and artifacts) does not misflag it either.
        """
        reason = (f"creation_mode={creation_mode!r} — {phase.id} declares "
                  "converter_path:true (\"Content-first path only\"); not "
                  "applicable to this deck, so it was never dispatched")
        self.report.event("phase.routed_around", f"{phase.id}: {reason}")
        self._checkpoint(phase.id, status=PHASE_STATUS_DONE, attested_at=utcnow(),
                         artifacts=[], sha256={}, verifier_ok=None,
                         verifier_notes=[f"NOTE: {reason}"],
                         owner_skip_approval=None, routed_around=True,
                         routed_around_reason=reason,
                         intake_sha_at_done=_intake_sha_now(self.run_dir))
        # FIX 30 — a routed-around phase is also 'completed': it gets an engine
        # row too, honestly marked (never verified, no artifact). Its
        # substance_verified=False means the shared chain gate does NOT count it
        # as attested — the routing distinction stays auditable in the row and
        # in state.json, exactly as the method docstring promises.
        self._engine_attest(
            phase,
            substance_verified=False,
            shas={},
            method="engine_routed_around",
            notes=[f"NOTE: {reason}"])

    def _route_around_sp_only_phase(self, phase: Phase, deck_type: str) -> None:
        """PD-TEST-010 / PD-TEST-011 (2026-09-15): record a SIGNATURE-ONLY
        phase as not applicable to a non-signature deck, WITHOUT running its
        executor or its substance verifier -- the exact shape
        _route_around_converter_phase above already gives P-CONVERTER.

        THE DEFECT THIS CLOSES (live run
        pres-operator-1d269693-ff54-4b1f-b45a-61dc7d8ca4d4, 2026-09-14, the
        first run that ever walked this manifest's full phase list):
        _SP_ONLY_PHASE_IDS was consumed ONLY by _client_visible_phases -- a
        DISPLAY-ONLY filter (see its own docstring: "Does NOT change `phases`
        itself, the attestation chain, the DAG, or anything the phase walk/
        dispatch loop iterates"). So the walk still queued P-SP-INTAKE on a
        webinar deck (presentation_type=from_scratch, deck_type=webinar,
        pitch_included=false), the executor refused to author a signature
        artifact for a non-signature deck (dispatcher reason: "driver_only:
        build_deck._chk_sp_intake -> Skill 51's prove_sp_intake..."), and after
        DISPATCH_REPEAT_CEILING=8 identical 'declined' outcomes the dispatcher
        retry ceiling marked the phase failed -- taking the WHOLE run to
        terminal=BLOCKED behind one phase that never applied to this deck.

        This is a dispatch/routing defect, not a substance-check defect: the
        executor's refusal is CORRECT and is deliberately left untouched. What
        was missing is the gate that keeps an inapplicable phase out of the
        walk in the first place -- what P-CONVERTER already has.

        status="done" so certificate/gap/all_done accounting stays consistent
        with a deck that never had this phase's precondition -- but
        `routed_around` + `routed_around_reason` keep the distinction from a
        real, verified execution fully auditable, permanently, in state.json
        and the event log. verifier_ok stays None (never checked, not "checked
        and passed") and artifacts stays empty (nothing was produced), so
        _mint_process_certificate's substance_unverified scan (verifier_ok is
        None and artifacts) does not misflag it either.
        """
        reason = (f"deck_type={deck_type!r} — {phase.id} is a signature-"
                  "presentation-only stage (signature-presentation-architect / "
                  "the sacred-structure ledger); not applicable to this deck, "
                  "so it was never dispatched")
        self.report.event("phase.routed_around", f"{phase.id}: {reason}")
        self._checkpoint(phase.id, status=PHASE_STATUS_DONE, attested_at=utcnow(),
                         artifacts=[], sha256={}, verifier_ok=None,
                         verifier_notes=[f"NOTE: {reason}"],
                         owner_skip_approval=None, routed_around=True,
                         routed_around_reason=reason,
                         intake_sha_at_done=_intake_sha_now(self.run_dir))
        # FIX 30 — a routed-around phase is also 'completed': it gets an engine
        # row too, honestly marked (never verified, no artifact). Its
        # substance_verified=False means the shared chain gate does NOT count it
        # as attested — the routing distinction stays auditable in the row and
        # in state.json, exactly as the converter twin's contract promises.
        self._engine_attest(
            phase,
            substance_verified=False,
            shas={},
            method="engine_routed_around",
            notes=[f"NOTE: {reason}"])

    def _sp_only_route_around_applies(self, phase: Phase) -> bool:
        """PD-TEST-010: should `phase` be routed around for THIS run's deck?

        True only when BOTH hold:
          1. the phase is one of the four signature-presentation-only stages
             (_SP_ONLY_PHASE_IDS); and
          2. this run's deck is POSITIVELY known to be a non-signature deck --
             working/copy/intake.json declares a non-empty deck_type that is
             not _SIGNATURE_DECK_TYPE.

        Fails OPEN to full enforcement, never closed: an absent/unreadable
        intake.json or a missing deck_type returns False, so the phase stays
        in the walk exactly as before. A genuinely signature deck (deck_type
        == "signature_presentation") returns False and keeps every one of the
        four stages. This is the same fail-safe direction _client_visible_phases
        already documents ("an unknown deck-shape signal WIDENS", never
        narrows)."""
        if phase.id not in _SP_ONLY_PHASE_IDS:
            return False
        deck_type = self._deck_type()
        return bool(deck_type) and deck_type != _SIGNATURE_DECK_TYPE

    def _deck_infographic_required(self):
        """PD-TEST-168 part B: does THIS deck require the infographic extra?

        Returns True / False / None, and only False ever routes the phase
        around:

          * None  -- intake.json absent, unreadable, or the deciding keys are
            not positively present. FAIL OPEN: the phase stays in the walk.
          * True  -- a non-empty `deliverable_bundle.checklist_items`, or a
            content-first creation_mode (a converter origin). The phase runs.
          * False -- intake.json WAS read, `checklist_items` is absent/empty,
            AND the creation_mode is confirmed non-content-first.

        The rule is not invented here: sops/slide-image-creator-sops.md step 1
        states it -- "Confirm the run requires an infographic by checking
        `deliverable_bundle.checklist_items` in intake.json. If the key is
        absent or empty and the run is NOT a converter origin, skip this SOP
        and record `infographic_skipped: true` ... Do NOT produce the file
        speculatively." build_infographic.py:702-711 already honours that
        marker; this makes the WALK agree with it, so a legitimately skipped
        infographic cannot deadlock the phase on an artifact that will never
        exist.
        """
        p = self.run_dir / "working" / "copy" / "intake.json"
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            return None
        if not isinstance(obj, dict):
            return None
        creation_mode = self._deck_creation_mode()
        if creation_mode in self._CONTENT_FIRST_CREATION_MODES:
            return True
        if creation_mode is None:
            return None
        bundle = obj.get("deliverable_bundle")
        if isinstance(bundle, dict):
            items = bundle.get("checklist_items")
        else:
            items = obj.get("checklist_items")
        if items:
            return True
        return False

    def _infographic_route_around_applies(self, phase: Phase) -> bool:
        """True only when `phase` is the infographic stage AND this deck is
        POSITIVELY known not to require one. Fails OPEN, exactly like
        _sp_only_route_around_applies above: an absent/unreadable signal keeps
        the phase in the walk and it must earn its pass the normal way."""
        if not getattr(phase, "infographic_path", False):
            return False
        return self._deck_infographic_required() is False

    def _route_around_infographic_phase(self, phase: Phase) -> None:
        """Record the infographic stage as not applicable to this deck, with no
        executor and no verifier run -- and WITHOUT disguising the decision as a
        genuine execution. Mirrors _route_around_converter_phase exactly:
        status=done so all_done accounting matches a deck that never had the
        precondition, verifier_ok=None and artifacts=[] so no substance scan
        mistakes it for a verified pass, and routed_around + reason so the
        distinction is permanently auditable in state.json and the event log.
        """
        reason = ("this deck positively does not require an infographic — "
                  "working/copy/intake.json carries no deliverable_bundle."
                  "checklist_items and its creation_mode is not a content-first "
                  "mode, so the slide-image-creator SOP 9.10 step 1 skip "
                  "applies; not dispatched")
        self.report.event("phase.routed_around", f"{phase.id}: {reason}")
        self._checkpoint(phase.id, status=PHASE_STATUS_DONE, attested_at=utcnow(),
                         artifacts=[], sha256={}, verifier_ok=None,
                         verifier_notes=[f"NOTE: {reason}"],
                         owner_skip_approval=None, routed_around=True,
                         routed_around_reason=reason,
                         intake_sha_at_done=_intake_sha_now(self.run_dir))

    def _phases_applicable_to_this_deck(self, phases: List[Phase],
                                        only: Optional[str] = None) -> List[Phase]:
        """THE phase walk's applicability selection: return the subset of
        `phases` this run's deck actually walks, recording every phase it
        routes around (file: presentation_job/phases.py; consumed only by
        Engine.run, which passes the result to the plan/wave/ready-queue
        schedulers).

        Two deck-conditional branches are decided here, both by READING the
        deck's own sealed intake and both failing OPEN to full enforcement
        when the deciding signal is not positively known:

          * converter_path phases (P-CONVERTER) on a deck whose confirmed
            creation_mode is not a content-conversion mode
            (fix/run-slides -- the original precedent);
          * the four signature-presentation-only stages (_SP_ONLY_PHASE_IDS)
            on a deck whose confirmed deck_type is not
            _SIGNATURE_DECK_TYPE (PD-TEST-010 / PD-TEST-011).

        Routing a phase around marks it status=done + routed_around=true with
        NO executor and NO verifier run (see _route_around_converter_phase /
        _route_around_sp_only_phase) -- it is never dispatched, so it can never
        decline into the dispatcher's retry ceiling, and the deck that never
        had the phase's precondition still completes.

        `only` is honored as-is, for both branches: an operator who explicitly
        asked for ONE phase by id is asking for that phase by name, never for a
        silent reroute. `until` selection still gets the filter -- it walks the
        same automatic phase list this decision governs.

        This is deliberately a separate, side-effecting step from
        _client_visible_phases (which stays DISPLAY-ONLY): one decides what the
        walk DISPATCHES, the other what the client is TOLD. Both read the same
        _client_deck_shape()/_deck_type() source, so they can never disagree
        about this run's deck.
        """
        if only:
            return list(phases)

        creation_mode = self._deck_creation_mode()
        if (creation_mode is not None
                and creation_mode not in self._CONTENT_FIRST_CREATION_MODES):
            keep, routed = [], []
            for p in phases:
                (routed if p.converter_path else keep).append(p)
            for p in routed:
                self._route_around_converter_phase(p, creation_mode)
            phases = keep

        sp_routed = [p for p in phases if self._sp_only_route_around_applies(p)]
        if sp_routed:
            deck_type = self._deck_type() or ""
            for p in sp_routed:
                self._route_around_sp_only_phase(p, deck_type)
            routed_ids = {p.id for p in sp_routed}
            phases = [p for p in phases if p.id not in routed_ids]

        # PD-TEST-168 part B — the optional infographic extra. Without this a
        # deck that legitimately skips the infographic deadlocks P8.3-INFOGRAPHIC
        # on working/deliverables/infographic.png, an artifact that will never
        # exist (phase_verifiers has no skip path).
        info_routed = [p for p in phases if self._infographic_route_around_applies(p)]
        if info_routed:
            for p in info_routed:
                self._route_around_infographic_phase(p)
            info_ids = {p.id for p in info_routed}
            phases = [p for p in phases if p.id not in info_ids]
        return list(phases)

    # -- verification -----------------------------------------------------
    def _artifacts_present(self, phase: Phase) -> Tuple[bool, List[str]]:
        # U01-R2 (QC FAIL 6.46): the phase's raw produces_artifact may carry
        # {deck_slug}/{run_dir} tokens (P8.25-WORKBOOK declares
        # 'working/deliverables/{deck_slug}-WORKBOOK.pdf + {deck_slug}-WORKBOOK-FILLABLE.pdf').
        # Resolve EVERY pattern through phase.resolve_artifact_patterns(run_dir) BEFORE
        # globbing/existence checks -- the literal token path never exists on disk and
        # previously hard-blocked the phase despite real workbook PDFs being present.
        #
        # FIX 107 — ONE artifact resolver for engine and verifiers. This engine-side
        # check used to hand-mirror the verifier's resolver (the F60 working/upsell
        # retry was a copy of _pu_artifact_paths logic) and the two copies DRIFTED:
        # the mirror handled files only, so the P-U-COLLATERAL dir-glob pattern
        # ('delivery/upsell/*') sat "missing" engine-side while the very same
        # pattern resolved and PASSED in the verifier — the final phase waiting
        # forever on its own PASS, again. phase_verifiers.artifact_path() is now
        # the single resolution rule (same ordering: literal run-dir path first,
        # then the working/upsell/ convention; '/*' resolves to the non-empty
        # upsell dir), and both sides go through it. The engine keeps ONLY the
        # token substitution and 'a + b' splitting, which belong to the manifest
        # spelling, not to path resolution.
        try:
            import phase_verifiers
        except ImportError:  # degraded CI context: no verifier module beside the runner
            phase_verifiers = None  # type: ignore[assignment]
        missing: List[str] = []
        for rel in phase.resolve_artifact_patterns(self.run_dir):
            # Manifest 'a + b' multi-artifact spelling (same expansion the
            # verifier's _pu_artifact_paths applies).
            parts = [p.strip() for p in rel.split(" + ")] if " + " in rel else [rel]
            for part in parts:
                if phase_verifiers is not None:
                    if phase_verifiers.artifact_path(self.run_dir, part) is not None:
                        continue
                    missing.append(part)
                    continue
                # Degraded fallback (verifier module absent): literal path, then
                # the working/upsell/ convention — never a silent pass.
                if (self.run_dir / part).exists() \
                        or (self.run_dir / "working" / "upsell" / part).is_file():
                    continue
                missing.append(part)
        return (not missing), missing

    def _phase_is_gate_declined(self, phase: Phase) -> bool:
        """True when the phase legitimately made no artifact because the client
        declined its gate — decided from the manifest's structured gate
        (`defers_unless`) against the run's recorded intake answers, never from
        words in the verifier's notes (PD-045).

        The phase must still pass its substance verifier; a failed verifier is
        a real finding, not a declination.
        """
        if not getattr(phase, "defers_unless", None):
            return False
        intake = (self.state.get("intake")
                  if isinstance(self.state, dict) else None) or load_intake(
                      self.run_dir)
        if not intake:
            return False
        try:
            import phase_verifiers
            ok, _notes = phase_verifiers.verify(phase.id, self.run_dir)
        except Exception:  # noqa: BLE001 — verifier unusable: not a decline
            return False
        if not ok:
            return False
        return phase_is_deferred(phase, intake)

    def _revalidate_banked(self, phase: Phase, ps: Dict[str, Any]) -> List[str]:
        """Return a list of human-readable reasons, empty when every banked artifact is still good."""
        bad = []
        shas = ps.get("sha256") or {}
        for rel in (ps.get("artifacts") or []):
            ok, why = validate_artifact(self.run_dir, rel, self.manifest,
                                        recorded_sha=shas.get(rel))
            if not ok:
                bad.append(f"{rel}: {why}")
        if not (ps.get("artifacts") or []) and phase.resolve_artifact_patterns(self.run_dir):
            bad.append("phase recorded status=done with an empty artifact list")
        return bad

    # -- executors --------------------------------------------------------
    def _telemetry_dir(self) -> Path:
        """FIX 5: durable per-stage timing telemetry location."""
        return self.run_dir / "working" / "telemetry"

    def _emit_stage_timing(self, record: Dict[str, Any]) -> None:
        """FIX 5: append one stage-timing row to working/telemetry/stage-timings.jsonl.

        Best-effort: telemetry must NEVER break a run. On write failure the row is
        dropped with a printed warning (visible in engine output, not silent).
        A row successfully appended to the jsonl is ALSO queued for the CC mirror
        POST (_post_stage_timings_cc) — the file remains the durable source of
        truth, the POST is only a mirror; queue flush failures never raise.
        """
        try:
            tdir = self._telemetry_dir()
            tdir.mkdir(parents=True, exist_ok=True)
            with (tdir / "stage-timings.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
        except OSError as exc:
            print(f"WARN telemetry: could not write stage timing: {exc}", flush=True)
            return
        with self._state_lock:
            self._telemetry_cc_pending.append(record)
            if len(self._telemetry_cc_pending) >= 100:
                self._flush_telemetry_cc()

    def _flush_telemetry_cc(self) -> None:
        """FIX 5 (emitter): drain the pending CC mirror queue as one batched POST
        (or several 100-row chunks). Expected to be called holding the state lock;
        the POST itself is fire-and-forget so a slow/unreachable CC never blocks
        the phase loop past the socket timeout. Never raises."""
        rows = list(self._telemetry_cc_pending)
        self._telemetry_cc_pending = []
        if rows:
            _post_stage_timings_cc(rows)

    def run_phase_timed(self, phase: Phase, wave: int = 0) -> int:
        """FIX 5: telemetry wrapper around run_phase.

        Emits ONE phase_exit row per run_phase call covering every exit path
        (done, blocked, gate-blocked, crash escape) with duration measured on
        time.monotonic(). Telemetry never alters the return code, and never
        raises: a telemetry failure must not be able to break a run.
        """
        started_t = time.monotonic()
        started_iso = utcnow()
        try:
            rc = self.run_phase(phase)
        except BaseException as exc:
            self._emit_stage_timing({
                "run_id": self.run_dir.name,
                "phase_id": phase.id,
                "wave": wave,
                "model_used": None,
                "event": "phase_exit",
                "started_at": started_iso,
                "ended_at": utcnow(),
                "duration_s": round(time.monotonic() - started_t, 3),
                "status": "crashed",
                "error_class": type(exc).__name__,
            })
            with self._state_lock:
                # FIX 5 (emitter): a crashing phase is THIS process's last
                # chance to flush completed-phase telemetry — drain the mirror
                # queue on the way out (best-effort, cannot mask the crash).
                self._flush_telemetry_cc()
            raise
        self._emit_stage_timing({
            "run_id": self.run_dir.name,
            "phase_id": phase.id,
            "wave": wave,
            "model_used": None,
            "event": "phase_exit",
            "started_at": started_iso,
            "ended_at": utcnow(),
            "duration_s": round(time.monotonic() - started_t, 3),
            "status": {EXIT_OK: "done"}.get(rc, f"nonzero_rc_{rc}"),
            "return_code": rc,
        })
        return rc

    # -- PRES-002: the runtime predecessor-success gate --------------------
    def _pred_input_hashes_valid(self, pred_id: str) -> bool:
        """PRES-002: are the predecessor's CURRENT banked artifacts still the
        bytes it banked at done?

        The ready predicate accepts a DONE predecessor only when every banked
        artifact still validates against the sha256 recorded at its DONE
        checkpoint (artifacts.validate_artifact with the recorded sha). A
        predecessor whose files were deleted, truncated, or rewritten after it
        banked is NOT current -- the descendant must wait (or, once the run
        re-runs the predecessor, re-admit on the fresh hashes). Never raises."""
        try:
            ps = self._phase_state(pred_id)
            if ps.get("status") != PHASE_STATUS_DONE:
                return False
            bad = self._revalidate_banked_by_id(pred_id, ps)
            return not bad
        except Exception:  # noqa: BLE001 — a freshness probe must never crash the run
            return False

    def _revalidate_banked_by_id(self, pid: str, ps: Dict[str, Any]) -> List[str]:
        """_revalidate_banked against the phase object for pid, resolved from
        the pinned manifest (a prerequisite may sit outside the phases this
        run() invocation walks -- `only`/`until`/routed-around). A phase id
        the manifest no longer carries validates its banked sha256 only
        (existence + byte-identity), never a per-type floor it may not
        declare."""
        ph = self.manifest.phase_or_none(pid)
        if ph is not None:
            return self._revalidate_banked(ph, ps)
        bad: List[str] = []
        shas = ps.get("sha256") or {}
        for rel in (ps.get("artifacts") or []):
            ok, why = validate_artifact(self.run_dir, rel, self.manifest,
                                        recorded_sha=shas.get(rel))
            if not ok:
                bad.append(f"{rel}: {why}")
        return bad

    def _check_predecessor_success(self, phase: Phase) -> Optional[int]:
        """PRES-002 (TODO.md step 1): THE runtime ready predicate.

        Called at the TOP of run_phase, BEFORE the phase is marked running,
        before any transport call. A phase whose required predecessors have
        not passed never runs:

          * every REQUIRED predecessor (edge not optional) must be DONE with
            its banked artifacts still valid against the hashes recorded at
            its done checkpoint -- CURRENT input-version hashes, not stale
            files left by an earlier life (a stale prior A cannot unlock C);
          * a predecessor still PENDING/RUNNING withholds admission:
            waiting_dependency, no transport call -- the wave loop simply
            records the rc and moves on, and the phase stays pending for the
            next pass;
          * a predecessor in QUARANTINED/FAILED/BLOCKED/OBSOLETE parks the
            descendant in waiting_dependencies with the blocking edge NAMED
            (phase + status + via pattern), and no transport call happens;
          * a DEFERRED predecessor satisfies only an OPTIONAL edge -- the
            consumer belongs to the same declinable branch (defers_unless on
            the consumer itself), or is a conditional executor that resolves
            its own gate (F59). A deferred predecessor can NEVER satisfy a
            required edge.

        Returns None to proceed (ready), or EXIT_GATE_BLOCKED with the phase
        left PENDING when admission is withheld. Best-effort on every
        failure: a graph/read problem fails OPEN for RUNNING-only ancestors
        (the wave scheduler still orders phases correctly) but never admits
        past a known-terminal-bad ancestor.

        PRESENTATION_DAG_ADMISSION=0 disables the whole gate (documented
        rollback to the pre-fix run_phase)."""
        if os.environ.get("PRESENTATION_DAG_ADMISSION", "").strip().strip("'\"") == "0":
            return None
        # PRES-002: the gate rides the SCHEDULER. It applies only when this
        # run dir carries the persisted edge graph (Engine.run persisted it
        # at plan build -- the run is scheduler-driven, and the ready loop
        # re-admits withheld phases as blockers settle). A DIRECT single-phase
        # run_phase call (fix29's style-pick stage, fault17's
        # _run_agent_phase tiebreaker checks, --phase diagnostics) is the
        # pre-fix single-phase path and is NOT gated: the predecessor
        # question there belongs to whoever invoked the phase, exactly as
        # before this unit.
        try:
            graph = load_persisted_graph(self.run_dir, self.manifest.sha256)
        except Exception as exc:  # noqa: BLE001 — a graph failure must never block a run
            self.report.event(
                "warn", f"dag admission: prerequisite graph unavailable ({exc!r}) "
                        "-- proceeding without the predecessor gate")
            return None
        if graph is None:
            # No persisted graph: not a scheduler-driven run (direct
            # single-phase call or pre-plan entry) -- no runtime gate.
            return None
        try:
            required = required_prerequisites(graph)
        except Exception as exc:  # noqa: BLE001 — a graph failure must never block a run
            self.report.event(
                "warn", f"dag admission: prerequisite graph unavailable ({exc!r}) "
                        "-- proceeding without the predecessor gate")
            return None
        preds = required.get(phase.id) or []
        if not preds:
            return None
        deferred_ok = optional_edge_predecessors(graph).get(phase.id, set())
        waiting: List[Dict[str, Any]] = []
        for pred_id in preds:
            ps_pred = self._phase_state(pred_id)
            status = ps_pred.get("status")
            if status == PHASE_STATUS_DONE:
                if self._pred_input_hashes_valid(pred_id):
                    continue
                # DONE on paper but its banked bytes no longer validate --
                # a STALE predecessor cannot unlock its consumer. The run
                # re-runs the predecessor first (banked revalidation reset it
                # to pending); this pass refuses admission.
                waiting.append({
                    "phase": phase.id, "blocked_by": pred_id,
                    "pred_status": status,
                    "reason": f"{pred_id} is done but its banked artifact(s) "
                              "no longer match the hashes recorded at its "
                              "done checkpoint (stale input version)",
                })
                continue
            if status == PHASE_STATUS_DEFERRED:
                if pred_id in deferred_ok:
                    # Optional branch declined as a whole: the consumer defers
                    # itself (defers_unless) or its conditional executor
                    # resolves the gate (F59). Satisfied-by-declaration.
                    continue
                waiting.append({
                    "phase": phase.id, "blocked_by": pred_id,
                    "pred_status": status,
                    "reason": f"{pred_id} deferred, but phase {phase.id} requires "
                              "it through a non-optional edge",
                })
                continue
            if status in (PHASE_STATUS_QUARANTINED, PHASE_STATUS_FAILED,
                          PHASE_STATUS_BLOCKED, PHASE_STATUS_OBSOLETE):
                waiting.append({
                    "phase": phase.id, "blocked_by": pred_id,
                    "pred_status": status,
                    "reason": f"{pred_id} ended in {status} -- the blocking edge "
                              f"{pred_id} -> {phase.id} stops this phase",
                })
                continue
            # pending / running / unknown: in flight, not yet passed.
            waiting.append({
                "phase": phase.id, "blocked_by": pred_id,
                "pred_status": status,
                "reason": f"{pred_id} still {status} -- prerequisite not yet done",
            })
        if not waiting:
            return None
        # Admission withheld. The phase record keeps status PENDING (never
        # running) and carries the durable waiting_dependency record; the
        # wave loop collects the rc and continues with every other runnable
        # phase. NO transport call happens for this phase on this pass.
        for w in waiting:
            self.report.event(
                "phase.waiting_dependency",
                f"{w['phase']} waits on {w['blocked_by']} "
                f"({w['pred_status']}): {w['reason']}")
        with self._state_lock:
            ps = self._phase_state(phase.id)
            ps["waiting_dependency"] = waiting
            self.store.save(self.state)
        return EXIT_GATE_BLOCKED

    def _snapshot_predecessor_hashes(self, phase: Phase) -> None:
        """PRES-002: at DONE time, stamp the phase record with the banked
        input-version hashes of every required predecessor whose work this
        phase consumed. The next admission of a CONSUMER of THIS phase
        re-validates against these hashes (via _pred_input_hashes_valid) --
        the persisted predecessor input-version hashes TODO.md step 1 asks
        for. Best-effort: stamping must never block a completion."""
        try:
            graph = load_persisted_graph(self.run_dir, self.manifest.sha256)
            if graph is None:
                graph = build_edge_records(_load_raw_phases(self.manifest.path))
            preds = required_prerequisites(graph).get(phase.id) or []
            if not preds:
                return
            snap: Dict[str, Dict[str, str]] = {}
            for pred_id in preds:
                ps_pred = self._phase_state(pred_id)
                shas = ps_pred.get("sha256") or {}
                if isinstance(shas, dict) and shas:
                    snap[pred_id] = dict(shas)
            if snap:
                with self._state_lock:
                    ps = self._phase_state(phase.id)
                    ps["pred_input_hashes"] = snap
                    self.store.save(self.state)
        except Exception as exc:  # noqa: BLE001 — stamping must never block completion
            self.report.event("warn", f"predecessor hash stamp failed: {exc!r}")

    def run_phase(self, phase: Phase) -> int:
        ps = self._phase_state(phase.id)
        # FIX 109 (wave-B3, judge defect a): the intake provenance check runs
        # BEFORE the done-skip. A DONE consumer whose banked artifacts are
        # still byte-valid was previously skipped here (EXIT_OK) before any
        # gate ran — so an approval-path intake rewrite never re-ran it on the
        # new intake unless some LATER pending phase happened to fire the
        # gate. The gate's _check_intake_provenance is where consumer
        # invalidation lands in self.state; running it first makes the
        # done-skip below see the post-invalidation record and re-run the
        # phase. A refusal (out-of-band edit) blocks every phase exactly as
        # the gate would have — fail-closed, naming the sha.
        with self._state_lock:
            prov_rc = self._check_intake_provenance(phase)
        if prov_rc is not None:
            return prov_rc
        with self._state_lock:
            if ps.get("status") == PHASE_STATUS_DONE:
                bad = self._revalidate_banked(phase, ps)
                if not bad:
                    print(f"SKIP {phase.id}: already done, {len(ps.get('artifacts', []))} artifact(s) "
                          f"re-validated (resuming reuses banked work)", flush=True)
                    return EXIT_OK
                self.report.event(
                    "phase.banked_invalid",
                    f"{phase.id} was marked done but {len(bad)} banked artifact(s) no longer validate: "
                    + "; ".join(bad) + " -- re-running this phase.")
                self._checkpoint(phase.id, status=PHASE_STATUS_PENDING, banked_invalid=bad)

            gate_rc = self._check_intake_gate(phase)
            if gate_rc is not None:
                return gate_rc

        # PRES-002 (2026-09-09): the runtime predecessor-success gate, AFTER
        # the intake gate (whose AF-INTAKE-GATE park is the pre-fix contract
        # for the intake cluster) and BEFORE any RUNNING checkpoint. A phase
        # whose required predecessors have not passed with current
        # input-version hashes never enters its executor here:
        # waiting_dependency is recorded with the blocking edge named, and NO
        # transport call is made.
        dag_rc = self._check_predecessor_success(phase)
        if dag_rc is not None:
            return dag_rc
        with self._state_lock:
            self.state["current_phase"] = phase.id
            self.state.setdefault("heartbeat", {})["phase_started_at"] = utcnow()
            self._checkpoint(phase.id, status=PHASE_STATUS_RUNNING,
                             attempts=ps.get("attempts", 0) + 1)

            start_msg = self._render_client_report_msg(phase, "start")
            if start_msg:
                self.report.to_requester("progress", start_msg, phase_id=phase.id)
                # PRES-052: supervised relay emits at stage time, from job start —
                # stage/waiting/retrying/progress visible before final output.
                self._relay_emit("stage_start", f"{phase.id} starting — {start_msg}",
                                 stage=phase.id)

        # PRES-031: build the canonical scoped persona context (client /
        # company / presentation IDs, audience, topic, offer, owner voice,
        # framework) from sealed intake and pass it explicitly to the shared
        # seam -- never generic phase text alone. Context build never blocks:
        # resolve_for_phase rebuilds it when None arrives here.
        try:
            from presentation_job import persona_context as _persona_context
            _scoped_context = _persona_context.build_persona_context(
                self.run_dir, phase.id)
        except Exception:  # noqa: BLE001 -- context build never blocks
            _scoped_context = None
        try:
            _resolved_bundle = persona.resolve_for_phase(
                self.run_dir, phase.id, persona_context=_scoped_context)
        except (RuntimeError, TimeoutError) as exc:
            return self._fail_unit(phase, f"persona governance: {exc}")
        # Z17/D1 — ONE write path through the engine: persona.py no longer
        # writes state.json itself (its private load/save was erased by the
        # engine's next checkpoint). Stamp bundle+decision on the
        # authoritative in-memory record under the lock (FIX 109 pattern).
        if isinstance(_resolved_bundle, dict):
            try:
                from . import persona_decision as _pd
                _ctx = _scoped_context if isinstance(_scoped_context, dict) else {}
                _decision = _pd.build(
                    _resolved_bundle, phase=phase.id,
                    executor=(_ctx.get("execution_persona") or {}).get("role", "") or "",
                    executor_source=("persona_context.execution_persona"
                                     if _ctx.get("execution_persona") else "unrecorded"),
                    audience=str((_ctx.get("audience") or {}).get("value") or ""),
                    audience_source=str((_ctx.get("audience") or {}).get("source") or ""),
                    override=str((_ctx.get("client_voice") or {}).get("owner_voice", "") or ""),
                    override_source=str((_ctx.get("client_voice") or {}).get("owner_voice_source", "") or ""),
                    revision=str(_ctx.get("context_hash") or ""),
                    revision_source="persona_context.context_hash",
                    source=persona._decision_source(_resolved_bundle))
                with self._state_lock:
                    _ps = self._phase_state(phase.id)
                    _ps["persona_bundle"] = _resolved_bundle
                    _ps["persona_decision"] = _decision
                    self.store.save(self.state)
            except Exception:  # noqa: BLE001 -- record is additive, never blocks
                pass

        with self._state_lock:
            if phase.id == "P4-RENDER" and self.board:
                self.board.mark_in_progress()

        # PD-TEST-081: materialise working/copy/slides.json for a phase that
        # declares it, BEFORE its executor runs. This is THE producer for the
        # manifest's only orphan consumed pattern -- three phases consume it
        # (P-STYLE-SPEC, P-STYLE-PREVIEW, P4-RENDER) and none produced it, so
        # P4-RENDER's `build_deck.py {run_dir}/working/copy/slides.json ...`
        # positional hit "FATAL: slides.json not found" and exited 2 on every
        # run; only ~20 TEST sites ever wrote the file, which is why CI stayed
        # green while the live pipeline could not render.
        #
        # NO MANIFEST CHANGE. manifest.py's V5 exemption note and
        # manifest._ROOT_INPUTS already declare this file engine-owned run-setup
        # state ("written at run setup by the P4 copy tooling + engine prep ...
        # a build artifact of the run harness, not of any single declared
        # phase"). Producing it here implements that documented intent, so the
        # manifest sha256 is untouched: no EXIT_MANIFEST_MISMATCH and no gated
        # --repin, which is what lets this reach an IN-FLIGHT run on its next
        # phase dispatch.
        #
        # Placed at the single executor choke point so all three consumers are
        # covered by ONE seam (P-STYLE-SPEC is kind=agent, P-STYLE-PREVIEW and
        # P4-RENDER are kind=script). Fail-soft and never raising: when the
        # copy/arc cannot yield a complete honest deck the producer writes
        # NOTHING and the phase's own verifier stays the authority on failure.
        self._materialise_slides_index(phase)

        if phase.executor_kind == "script":
            rc = self._run_script_phase(phase)
        elif phase.executor_kind == "agent":
            rc = self._run_agent_phase(phase)
        elif phase.executor_kind == "human":
            # FIX 29 (MASTER Part 8, W05+W07): a declared human executor is a
            # REAL executor kind now, never the install-time error the old
            # fall-through called it. P-STYLE-PICK (order 4.86, kind human) is
            # the owner gateway stage: deliver the pick request, wait for the
            # owner's choice file with a verified owner_msg_id, and auto-pick
            # variant 1 only when the client's own intake opted in
            # (intake.style_pick_auto: true) and the wait times out. See
            # _run_human_phase for the full contract.
            rc = self._run_human_phase(phase)
        else:
            with self._state_lock:
                self.report.event("phase.no_executor",
                                  f"{phase.id} declares no executor. This is an install-time error "
                                  "once fix A3 is enforced; blocking rather than skipping.")
            return self._block(phase, "no executor is defined for this phase")

        if rc == EXIT_OK:
            # PD-048b: THE PAUSE. A delegated page install that is waiting on
            # a person (its receipt says pending_external_execution) is
            # recorded waiting HERE -- before the artifact/verifier/heal
            # ladder can read the pending receipt as a substance failure and
            # tell the client "<phase id> artifact check failed ... Regenerating".
            pause = heal.waiting_on_person(self.run_dir, phase)
            if pause is not None:
                return self._pause_for_person(phase, pause)
            ok, missing = self._artifacts_present(phase)
            if not ok:
                # F59 (SMOKE-1, 2026-09-01): a gate-decline script phase (the
                # upsell-BUILD phases P-U-VSL-BUILD / P-U-SALES-BUILD /
                # P-U-CHECKOUT-BUILD / P-U-FORM-CHECKOUT) runs a CONDITIONAL
                # executor: when the client declined the option (e.g.
                # want_vsl_page == "no") the executor resolves its gate to
                # WAIVED/DEFER and exits 0 WITHOUT writing produces_artifact.
                # The artifact-presence pre-check used to fire REGENERATION on
                # that (run64: "regeneration reported success but produced
                # nothing: missing working/vsl/html/vsl.html") -- an infinite
                # block on a phase that is legitimately declined. The phase's
                # OWN substance verifier is the authority on the gate: it
                # already returns PASS for defer/waived (see
                # _verify_upsell_vsl_build etc. -- "NOTE: ... {defer,waived} --
                # gated OUT (not a failure)"). So BEFORE regenerating, consult
                # the verifier: a PASS whose NOTE names a gate decline means
                # this phase is deferred-by-design, not missing a product.
                if self._phase_is_gate_declined(phase):
                    with self._state_lock:
                        self._checkpoint(phase.id, status=PHASE_STATUS_DEFERRED,
                                         deferred_reason=(
                                             "decline-gated (WANT_VSL_PAGE / "
                                             "WANT_SALES_CHECKOUT = no) — conditional "
                                             "executor resolved WAIVED/DEFER, no artifact "
                                             "by design"))
                        self.report.event(
                            "phase.deferred",
                            f"{phase.id} deferred — client declined this upsell; "
                            "the conditional executor produced no artifact by design.")
                        print(f"DEFER {phase.id}: gate resolved to decline "
                              "(WAIVED/DEFER) — no artifact produced, deferred by "
                              "design.", flush=True)
                    return EXIT_OK
                with self._state_lock:
                    # heal internals record events + checkpoints — held under
                    # the engine lock; a rare regeneration serializes its wave
                    # rather than risk a torn state save.
                    # FIX 10: classify first. A PROVIDER error at the
                    # artifact-presence stage (the executor died on a provider
                    # refusal) takes the alternate-provider rung; everything
                    # else (missing input / transient) takes the regenerate
                    # rung as before.
                    miss_reason = f"missing {', '.join(missing)}"
                    if heal.classify_failure(miss_reason) == heal.FAILURE_PROVIDER_ERROR:
                        rc2 = heal.rung2_provider_failover(
                            self, phase, miss_reason,
                            child_env=self._script_nonce_env(phase))
                    else:
                        heal._ledger(self, phase=phase.id, rung=2, attempt=0,
                                     failure_class=heal.classify_failure(miss_reason),
                                     reason=miss_reason, route_change=False,
                                     outcome="rung2_regenerate")
                        rc2 = heal.rung2_regenerate(self, phase, miss_reason,
                                                    child_env=self._script_nonce_env(phase))
                if rc2 != EXIT_OK:
                    return self._fail_unit(phase, f"produced no artifact after "
                                                  f"{heal.HEAL_CAP_REGENERATE} regeneration attempt(s): "
                                                  f"missing {', '.join(missing)}")
                ok, missing = self._artifacts_present(phase)
                if not ok:
                    return self._fail_unit(phase, f"regeneration reported success but produced "
                                                  f"nothing: missing {', '.join(missing)}")
            shas = {}
            # U01-R2: resolve tokens before globbing -- same rule as _artifacts_present,
            # so the banked sha256 list covers the RESOLVED files, never the literal
            # {deck_slug} path.
            for rel in phase.resolve_artifact_patterns(self.run_dir):
                for m in self.run_dir.glob(rel) if any(c in rel for c in "*?[") else [self.run_dir / rel]:
                    if m.is_file():
                        shas[str(m.relative_to(self.run_dir))] = sha256_file(m)
            # F4 (warn-mode): substance verifier runs after artifact presence, before done checkpoint.
            # WORK-ITEM-14 (R3 U03): a FAILING substance verifier no longer records a warning
            # and advances. It BLOCKS the phase (parked resumable) unless an AUTHENTIC
            # owner_skip_approval token covers this exact phase.
            # R3 U03-R2 (QC FAIL 8.00): the ONLY authentic source is the operator-signed
            # waivers.json ledger (validated against the client's own recorded words by
            # waivers.validate_waiver — client_request_quote + captured_at + issuer).
            # A token found in this run's own process_manifest.json is a self-mint and
            # authorizes nothing; owner_skip_approval_authorizes returns None and appends
            # an AF-FORGED-APPROVAL reason (naming the missing authenticity field) to the
            # live verifier_notes list, so the block message carries it.
            # The credential-dependent allowed_simulated exception stays — it degrades the
            # verifier to a NOTE pass inside phase_verifiers.verify(), so it never reaches
            # this branch.
            verifier_ok = None
            verifier_notes = None
            verifier_skipped = None
            try:
                import phase_verifiers
                verifier_ok, verifier_notes = phase_verifiers.verify(phase.id, self.run_dir)
                if not verifier_ok:
                    # Mechanical gate: a substance FAIL parks the phase unless the owner has
                    # recorded an authentic skip-approval waiver for this exact phase
                    # (waivers.json, rule mapped to the phase id).  Rejection reasons are
                    # appended to verifier_notes in place by the authorizer.
                    token = phase_verifiers.owner_skip_approval_authorizes(
                        phase.id, verifier_notes, self.run_dir)
                    if token is not None:
                        verifier_skipped = token
                        with self._state_lock:
                            self.report.event(
                                "phase.verifier_skipped",
                                f"{phase.id}: substance check failed ({'; '.join(verifier_notes)}) "
                                f"but an owner_skip_approval token ({token.get('gate') or token.get('phase_id')}) "
                                f"recorded by {token.get('approved_by')} authorizes the skip")
                    else:
                        with self._state_lock:
                            self.report.event("phase.verifier_block",
                                              f"{phase.id}: {'; '.join(verifier_notes)}")
                        # FIX 10: the verifier's message IS the heal reason.
                        # Record it on the phase record (last_verifier_notes)
                        # so the regeneration and any human reading state.json
                        # see exactly what substance failed, ledger the class,
                        # then take the regenerate rung ONCE with the notes
                        # appended; a second substance failure quarantines.
                        sub_reason = (f"substance check failed: "
                                      f"{'; '.join(verifier_notes)}.")
                        with self._state_lock:
                            ps = self._phase_state(phase.id)
                            ps["last_verifier_notes"] = list(verifier_notes or [])
                            heal._ledger(self, phase=phase.id, rung=2, attempt=0,
                                         failure_class=heal.classify_failure(sub_reason),
                                         reason=sub_reason, route_change=False,
                                         outcome="rung2_regenerate")
                        if not ps.get("verifier_regen_done"):
                            with self._state_lock:
                                self._checkpoint(phase.id,
                                                 verifier_regen_done=True)
                            rc2 = heal.rung2_regenerate(
                                self, phase, sub_reason,
                                child_env=(self._script_nonce_env(phase)
                                           if phase.executor_kind == "script"
                                           else None))
                            if rc2 == EXIT_OK:
                                return self.run_phase(phase)
                        return self._fail_unit(
                            phase,
                            f"substance check failed: {'; '.join(verifier_notes)}. "
                            "An owner_skip_approval token for this phase is required to "
                            "advance it to done.")
            except ImportError as exc:
                # FIX 17 (fail-closed): the OLD behaviour here warned and SKIPPED the
                # substance check, then fell through to the status="done" checkpoint
                # below -- attesting a phase whose substance was never verified. An
                # unavailable verifier aborts the run instead: the raise propagates
                # through run_phase_timed (telemetry records the crash) and run(),
                # and the done checkpoint below is never reached, so no attestation
                # is minted.
                self.report.event(
                    "phase.verifier_unavailable",
                    f"{phase.id}: phase_verifiers not importable -- aborting before "
                    f"any attestation is minted ({exc})")
                raise VerifierImportError(
                    f"substance verifier import failed for {phase.id}: {exc} "
                    "(FIX 17: the run aborts instead of advancing unverified)") from exc
            self._checkpoint(phase.id, status=PHASE_STATUS_DONE, attested_at=utcnow(),
                             sha256=shas, artifacts=sorted(shas.keys()),
                             verifier_ok=verifier_ok, verifier_notes=verifier_notes,
                             owner_skip_approval=verifier_skipped,
                             intake_sha_at_done=_intake_sha_now(self.run_dir))
            # PRES-002: stamp the input-version hashes this phase consumed at
            # done (each required predecessor's banked artifact sha256). The
            # persisted record the ready predicate re-validates consumers
            # against -- best-effort, never blocks the completion.
            self._snapshot_predecessor_hashes(phase)
            # FIX 30 — the engine itself writes the attestation row on done.
            # Runs BEFORE the (heavier) board/report work so a crash between
            # this checkpoint and the report can never leave a checked-out
            # phase with no ledger row.
            self._engine_attest(
                phase,
                substance_verified=bool(verifier_ok),
                shas=shas,
                method="engine_done")
            done_msg = self._render_client_report_msg(phase, "done")
            with self._state_lock:
                if done_msg:
                    self.report.to_requester("progress", done_msg, phase_id=phase.id)
                    # PRES-052: stage completion visible in the supervised view.
                    self._relay_emit("stage_done",
                                     f"{phase.id} complete — {done_msg}",
                                     stage=phase.id)
                if self.board:
                    # The board is the OPERATOR view: when the phase is not one
                    # the client is told about, the card still names it plainly.
                    board_msg = done_msg or f"{phase.id} complete"
                    self.board.phase_progress(phase.id, board_msg)
                    # Option B: the phase's verifier has already passed by this point
                    # (a failing verifier returns via _block() above, never reaching
                    # here) -- so this phase's FIRST progress report both mints its
                    # child card (idempotent, see BoardMirror.child_report) and closes
                    # it 'done' in the same call.
                    title, description = self._child_card_meta(phase)
                    # PD-TEST-195: hand the board the phase's VERIFIED artifacts
                    # as completion evidence. `shas` is the same mapping already
                    # checkpointed three lines up (`artifacts=sorted(shas.keys())`),
                    # so this is the exact set the phase is claiming, not a
                    # re-derivation. Without it the CC server 403s the
                    # done-transition ("no completion evidence") and the board is
                    # left disagreeing with the run.
                    self.board.child_report(phase.id, title, description, "done", board_msg,
                                            deliverables=sorted(shas.keys()))
        return rc

    def _intake_gate_applies(self, phase: Phase) -> bool:
        """AF-INTAKE-GATE (Ticket 6): does `phase` need working/copy/intake.json
        to already exist before it is allowed to start?

        A manifest that declares no phase producing intake.json at all does not
        model the intake concept -- most existing tests build narrow, single- or
        few-phase synthetic manifests to exercise unrelated behavior (checkpoint
        persistence, working-set measurement, ...) and never write intake.json;
        the gate is a deliberate no-op there, never a false block.

        Within a manifest that DOES declare an intake producer, a phase is
        exempt only if it IS a declared producer itself (P0A-INTAKE / P-CONVERTER
        / P-SP-CLAIM all (re)write this same file -- gating them would deadlock
        the pipeline against its own intake step) or if its own order sits at or
        before the LATEST declared producer's order (P-0.5-RESEARCH, order -0.5,
        runs before P0A-INTAKE, order 0.1, in the standard from-scratch walk --
        every routing variant this manifest declares puts every producer at or
        below order 0.14, so <= that ceiling is the whole "Phase 0" cluster).
        Every phase past that ceiling reads intake.json's content directly or
        depends on a downstream artifact that does, so it is gated for real.
        """
        producer_orders = [p.order for p in self.manifest.phases
                            if _INTAKE_ARTIFACT in p.produces_artifact]
        if not producer_orders:
            return False
        if _INTAKE_ARTIFACT in phase.produces_artifact:
            return False
        return phase.order > max(producer_orders)

    def _check_intake_provenance(self, phase: Phase) -> Optional[int]:
        """FIX 109 — the engine-side intake provenance pre-phase check.

        intake.json is the trust root: only the intake phase and the owner's
        approval path may write it, and every sanctioned write appends a row
        {writer_phase, writer_pid, ts, sha_before, sha_after} to
        working/checkpoints/intake.provenance.jsonl (via runfacts).
        Before ANY phase runs, the engine checks the CURRENT intake sha:

          1. no provenance row ends at the current sha -> the file was edited
             out-of-band (a leftover worker / a shell edit) and EVERY phase
             refuses, naming the sha (AF-INTAKE-PROVENANCE). This is
             fail-closed: the sanctioned rewrite through the approval path
             (resolve_intake.py / deck-intake-driver.py) appends the missing
             row and unblocks the run.
          2. provenance OK but the intake was re-written after some phase
             banked -> every DONE phase whose manifest consumes[] includes
             intake.json is invalidated (reset to pending) HERE, so the
             engine re-runs exactly those consumers on the new intake
             instead of failing later on artifacts built from the old one.

        Runs for every phase (including intake producers and phases the
        AF-INTAKE-GATE does not apply to): an out-of-band edit must block
        the whole run, not only the content-authoring phases. No provenance
        log at all (a pre-FIX-109 run) stays allowed — the regime activates
        the moment the first sanctioned write lands its row. Import failure
        of runfacts is fail-closed loud, never a silent pass."""
        try:
            from . import runfacts as _rf
        except ImportError:
            try:
                import runfacts as _rf  # type: ignore[no-redef]
            except ImportError:
                print(
                    "AF-INTAKE-PROVENANCE: presentation_job.runfacts could not be "
                    "imported — the intake provenance check cannot run and every "
                    "phase is refused (fail-closed). Fix the engine install.",
                    file=sys.stderr)
                return self._block(
                    phase,
                    "AF-INTAKE-PROVENANCE: runfacts unavailable — refusing to "
                    "run without the intake provenance check (fail-closed).")
        try:
            ok, why, invalidated = _rf.check_intake_provenance(
                self.run_dir, manifest_path=self.manifest.path)
        except Exception as exc:  # noqa: BLE001 — fail closed, never crash the loop
            return self._block(
                phase,
                f"AF-INTAKE-PROVENANCE: the intake provenance check itself failed "
                f"({exc!r}) — refusing to run against an unverifiable intake.")
        if not ok:
            return self._block(phase, why)
        if invalidated:
            print(f"FIX 109: intake re-written — invalidated {len(invalidated)} "
                  f"consuming phase(s), they re-run on the new intake: "
                  f"{', '.join(invalidated)}", flush=True)
            # FIX 109 (wave-B3, judge defect b): runfacts.invalidate_intake_
            # consumers() reset those phases to pending ON DISK, but this
            # engine's authoritative copy is self.state — and the report.event
            # loop below saves self.state right back over state.json, silently
            # resurrecting every consumer the disk rewrite just invalidated.
            # The next SKIP in run_phase then serves stale banked artifacts
            # built from the OLD intake. So apply the invalidation to the
            # in-memory phase records FIRST, under the state lock, and only
            # then report — the event saves the already-invalidated state.
            with self._state_lock:
                by_id = {ps.get("id"): ps
                         for ps in self.state.get("phases", []) if isinstance(ps, dict)}
                for pid in invalidated:
                    ps = by_id.get(pid)
                    if ps is None or ps.get("status") != PHASE_STATUS_DONE:
                        continue
                    ps["status"] = PHASE_STATUS_PENDING
                    ps["intake_invalidated"] = {
                        "reason": "intake.json re-written through the approval "
                                  "path after this phase banked; banked artifacts "
                                  "invalidated — the phase re-runs on the new intake",
                    }
                    ps["artifacts"] = []
                    ps["sha256"] = {}
                self.store.save(self.state)
            for pid in invalidated:
                self.report.event(
                    "phase.intake_invalidated",
                    f"{pid}: banked artifacts invalidated — intake.json was "
                    "re-written through the approval path after this phase "
                    "banked; the phase re-runs on the new intake.")
        return None

    def _check_intake_gate(self, phase: Phase) -> Optional[int]:
        """AF-INTAKE-GATE (Ticket 6): fail-closed pre-check run before any phase
        this manifest doesn't exempt (see _intake_gate_applies) is allowed to
        start. Refuses to author content -- priority-shift spec, arc allocation,
        slide copy, renders, deliverables, all of it -- without a completed
        client intake on disk. Returns a block exit code on failure, None when
        the gate passes (or does not apply) and the caller should proceed."""
        # FIX 109: the provenance gate runs FIRST, for every phase — an
        # out-of-band intake edit blocks the whole run before any other check.
        prov_rc = self._check_intake_provenance(phase)
        if prov_rc is not None:
            return prov_rc
        if not self._intake_gate_applies(phase):
            return None
        intake_path = self.run_dir / "working" / "copy" / "intake.json"
        if not intake_path.is_file():
            return self._block(
                phase,
                "AF-INTAKE-GATE: working/copy/intake.json missing — client "
                "intake (Phase 0) has not completed; refusing to author "
                "content without client data.")
        try:
            intake = json.loads(intake_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return self._block(
                phase,
                f"AF-INTAKE-GATE: working/copy/intake.json is unreadable or "
                f"not valid JSON ({exc}) — client intake (Phase 0) has not "
                "completed; refusing to author content without client data.")
        if not intake:
            return self._block(
                phase,
                "AF-INTAKE-GATE: working/copy/intake.json is empty — client "
                "intake (Phase 0) has not completed; refusing to author "
                "content without client data.")
        return None


    def _build_executor_argv(self, raw_cmd: Optional[str], phase_id: str) -> List[str]:
        """U069: tokenise FIRST, substitute SECOND.

        This is the ONLY sanctioned way to turn a manifest executor.cmd (or
        alt_cmd) into an argv anywhere in this package. `run_dir` can contain
        arbitrary characters (it is derived from client-controlled intake
        text upstream) -- if it were substituted into a raw command string
        before that string is split, a run_dir crafted with shell metacharacters
        would be re-interpreted as shell syntax. Splitting first means
        substitution only ever lands inside an already-tokenised argument,
        so it can never introduce a new token or an operator.

        heal.py's retry rungs (rung2_regenerate, rung3_alt_route) MUST call
        this too instead of re-deriving a command themselves -- that
        duplication is exactly how U069's original fix in this method left a
        live bypass in the retry path.
        """
        raw = raw_cmd or ""
        try:
            argv = shlex.split(raw)
        except ValueError as exc:
            raise PhaseExecutorContractError(
                f"phase {phase_id}: executor.cmd is not a valid argument vector "
                f"({exc}). Fix the manifest; this is not sanitised for you."
            ) from exc
        run_dir_str = str(self.run_dir)
        tokens = [run_dir_str if tok == "{run_dir}" else tok.replace("{run_dir}", run_dir_str)
                  for tok in argv]
        # D2 (canary DEFECT D2): resolve relative scripts/xxxx.py paths against
        # the actual scripts directory (parent of the presentation_job package).
        # Without this, subprocess.run(cwd=run_dir) interprets "scripts/pdf_export.py"
        # relative to /tmp/canary-client-.../ where no scripts/ subdirectory exists,
        # causing "can't open file" and a hard BLOCKED after 3 retries.
        scripts_dir = Path(__file__).resolve().parent.parent
        return [str(scripts_dir / tok[len('scripts/'):])
                if tok.startswith('scripts/') and not tok.startswith('/')
                else tok
                for tok in tokens]

    # -- FIX 10: captured-exec output helpers --------------------------------
    @staticmethod
    def _last_exec_stderr(captured) -> str:
        """The stderr of a CAPTURED rung-1 attempt (the final one), as a short
        single-line tail. FIX 10: classify_failure can only see the failure
        CLASS the executor printed -- HTTP 402/429/5xx, quota, connection
        refused -- if that text rides the reason string. None/empty when the
        attempt was not captured or printed nothing. Never raises."""
        try:
            err = (getattr(captured, "stderr", "") or "")
            if isinstance(err, bytes):
                err = err.decode("utf-8", errors="replace")
            tail = " ".join(err.strip().split())
            return tail[-400:] if tail else ""
        except Exception:  # noqa: BLE001 -- best-effort classification aid
            return ""

    @staticmethod
    def _flush_captured_output(captured) -> None:
        """Print a captured attempt's stdout/stderr to the operator console
        (FIX 10: only the FINAL attempt is captured, and only on success does
        anything remain to show -- failure output rides the reason). Best
        effort, never raises."""
        try:
            if captured is None:
                return
            out = getattr(captured, "stdout", "") or ""
            if isinstance(out, bytes):
                out = out.decode("utf-8", errors="replace")
            if out.strip():
                print(out, end="" if out.endswith("\n") else "\n", flush=True)
        except Exception:  # noqa: BLE001
            pass

    # -- FIX 25: per-phase front-door nonce minting -------------------------
    def _script_nonce_env(self, phase: Phase) -> Optional[Dict[str, str]]:
        """Mint (or return the live) per-phase front-door nonce env.

        FIX 25 (MASTER Part 8): returns the env dict a script-phase child needs
        to pass build_deck's front door — OC_DECK_ENTRY_NONCE plus, for a
        non-empty sanitized phase token, OC_DECK_ENTRY_NONCE_FILE naming THIS
        phase's own .nonce-<id> file (which this helper also writes, 0600). A
        phase whose id sanitizes to empty stays on the legacy run-scoped
        handshake (OC_DECK_ENTRY_NONCE_FILE unset) so `_verify_entry_nonce`
        falls back to .canonical-entry-nonce untouched.

        Each call mints a FRESH nonce over the previous file: attempt 1's file
        is unlinked by _run_script_phase's finally, but a rung2 regenerate
        re-executes the same guarded script and must mint its own rather than
        reuse a consumed (deleted) one.

        PD-906: this nonce is NOT a run identity. It is per-phase and
        per-invocation and is never linked or kept. Rows that must be keyed by
        RUN use state.ensure_run_key's key (persisted in state.json, read back
        with state.run_key_of); the two live side by side and neither replaces
        the other.
        """
        phase_token = _nonce_phase_token(phase.id)
        nonce = secrets.token_hex(32)
        nonce_file = _entry_nonce_phase_file(self.run_dir, phase.id)
        with _NONCE_LOCK:
            umask = os.umask(0o077)
            try:
                nonce_file.write_text(nonce)
            finally:
                os.umask(umask)
            os.chmod(nonce_file, 0o600)
        child_env = dict(os.environ)
        child_env["OC_DECK_ENTRY_NONCE"] = nonce
        if phase_token:
            child_env["OC_DECK_ENTRY_NONCE_FILE"] = phase_token
        self._script_nonce_file = nonce_file
        return child_env

    def _clear_script_nonce(self) -> None:
        """Remove the engine's remembered per-phase nonce file if one is live."""
        try:
            self._script_nonce_file.unlink(missing_ok=True)
        except OSError:
            pass
        except AttributeError:
            pass
        self._script_nonce_file = None

    def _materialise_slides_index(self, phase: Phase) -> None:
        """PD-TEST-081: produce working/copy/slides.json for a consumer of it.

        The renderer's index is the manifest's ONLY orphan consumed pattern --
        P-STYLE-SPEC, P-STYLE-PREVIEW and P4-RENDER all declare it in
        ``consumes`` and NO phase declared it in ``produces_artifact``, so
        ``build_deck.py``'s positional (``{run_dir}/working/copy/slides.json``)
        never existed on a live run and the render step exited 2 every time.
        See ``presentation_job/slides_assembly.py`` for the full analysis, the
        emitted shape, and why this is engine-owned run-setup state rather than
        a manifest change.

        Called once per dispatch, immediately before the executor branch, so
        the single seam covers every executor kind. Strictly fail-soft:

          * a phase that does not declare the index is a no-op;
          * an incomplete assembly writes NOTHING (no silently-empty or
            fabricated deck) and the phase's own verifier owns the failure;
          * no exception ever escapes -- a producer bug must not take the
            engine down or change any gating decision.
        """
        try:
            from presentation_job import slides_assembly
        except ImportError:  # pragma: no cover - defensive
            return
        try:
            if not slides_assembly.phase_consumes_slides_json(
                    getattr(phase, "consumes", None)):
                return
            result = slides_assembly.ensure_slides_json(self.run_dir)
        except Exception as exc:  # noqa: BLE001 -- never take the engine down
            self.report.event(
                "phase.slides_index_producer_error",
                f"{phase.id}: slides.json producer raised {exc!r}; continuing "
                "without materialising the render index")
            return
        if result.written:
            self.report.event(
                "phase.slides_index_produced",
                f"{phase.id}: wrote {slides_assembly.SLIDES_JSON_REL} "
                f"({result.reason})")
        elif not result.ok:
            # Honest, non-fatal: the why is recorded, the failure stays with
            # the phase's own verifier / executor so the run still fails on the
            # REAL cause rather than on a missing file it cannot explain.
            self.report.event(
                "phase.slides_index_unavailable",
                f"{phase.id}: {slides_assembly.SLIDES_JSON_REL} not produced "
                f"({result.status}: {result.reason})")

    def _run_script_phase(self, phase: Phase) -> int:
        # U069: tokenise FIRST, substitute SECOND -- via the single shared helper.
        argv = self._build_executor_argv(phase.executor_cmd, phase.id)
        if not argv:
            return self._fail_unit(phase, "executor kind is 'script' but no cmd is declared")
        if self.dry_run:
            print(f"DRY-RUN {phase.id}: {' '.join(argv)}", flush=True)
            return EXIT_OK

        ps = self._phase_state(phase.id)

        # FIX 4 (presentation rev2 phase A): canonical front-door nonce provisioning.
        # executors whose kind is "script" run build_deck.py, whose front-door guard
        # (AF-CANONICAL-RENDER-BYPASS) demands BOTH the nonce file
        # ({run_dir}/working/checkpoints/.canonical-entry-nonce) AND the matching
        # OC_DECK_ENTRY_NONCE environment value. The standalone canonical entry
        # (presentation-canonical-entry.sh) mints these; the engine dispatch never
        # did, so every engine-spawned script phase exited 2 at the front door.
        # The run_dir may not have a checkpoints dir yet on a fresh run; create it.
        checkpoints_dir = self.run_dir / "working" / "checkpoints"
        checkpoints_dir.mkdir(parents=True, exist_ok=True)

        # FIX 25 (MASTER Part 8): the nonce FILE is PER PHASE —
        # working/checkpoints/.nonce-<sanitized phase id> — not one shared
        # run-scoped path. F54b's single shared file forced every script phase in
        # a wave through the serialized mint -> child -> unlink critical section
        # because sibling B minted its nonce OVER A's file (run61 P9.6 attempt 3).
        # With a per-phase file there is no cross-sibling overwrite, so phases run
        # concurrently and the _NONCE_LOCK critical section shrinks to the 0600
        # mint itself. build_deck._verify_entry_nonce prefers
        # OC_DECK_ENTRY_NONCE_FILE and confines the value to THIS run's
        # checkpoints dir with a .nonce-* basename (phase-id form or confined
        # path form) — the consumer side of this contract is already merged.
        child_env = self._script_nonce_env(phase)
        nonce_file = (None if child_env is None
                      else _entry_nonce_phase_file(self.run_dir, phase.id))

        try:
            return self._run_script_phase_locked(phase, argv, checkpoints_dir,
                                                 nonce_file, child_env)
        finally:
            # FIX 4 cleanup: the nonce is per-invocation. Remove the file on EVERY
            # exit path (success return, heal exhaustion, rung 3, block, exception),
            # so a later run can never reuse (or leak) this front-door nonce.
            # FIX 25: this file is THIS phase's own — a concurrent sibling's
            # per-phase file is a different path, so unlinking here can no longer
            # destroy a sibling's in-flight handshake. If run_phase then fires a
            # rung2 regeneration, _script_nonce_env mints a FRESH file for it.
            if nonce_file is not None:
                try:
                    nonce_file.unlink(missing_ok=True)
                except OSError:
                    pass
            self._clear_script_nonce()

    def _run_script_phase_locked(self, phase: Phase, argv, checkpoints_dir, nonce_file,
                                 child_env: Optional[dict] = None) -> int:
        ps = self._phase_state(phase.id)

        # Checkpoint BEFORE the expensive call (invariant 3), so a resume never re-burns it.
        self._checkpoint(phase.id, pending_cmd=' '.join(argv), pending_started_at=utcnow(),
                         pre_run_artifacts=sorted(
                             str(m.relative_to(self.run_dir))
                             # U01-R2: resolve {deck_slug}/{run_dir} tokens before the scan
                             # so pre_run_artifacts reflects the real files, not the literal
                             # token path (QC FAIL 6.46).
                             for rel in phase.resolve_artifact_patterns(self.run_dir)
                             for m in (self.run_dir.glob(rel) if any(c in rel for c in "*?[")
                                       else ([self.run_dir / rel] if (self.run_dir / rel).exists() else []))
                             if m.is_file()))
        budget = phase.budget_minutes * 60
        # FIX 10: the FINAL rung-1 attempt runs captured (stdout+stderr piped) so
        # the failure CLASS the executor printed is available to the class
        # dispatch below. Earlier attempts keep the live passthrough the operator
        # watches; the final attempt's output is dead weight -- the phase already
        # failed twice with visible output -- and its stderr is exactly what
        # classify_failure needs (a bare "exit 146" names no class; the 402 the
        # executor printed does).
        _captured = None
        # ITEM 9(d): rung 1's RETRY budget is per phase per rolling window
        # (heal.HEAL_WINDOW_HOURS, auto_resume's precedent), not per engine
        # invocation. Transient attempts a previous invocation already
        # spent are persisted in this phase's heal_events, so a
        # crash-looping phase arrives here with its retries already gone
        # instead of a fresh slice. The ONE floor: a phase always gets a
        # single primary execution attempt per invocation. Rung 1's first
        # attempt is the phase's own work, not a heal, and the pinned
        # PD-TEST-060/080 property -- a re-admitted phase EXECUTES on
        # resume, so a deployed repair can actually reach it -- forbids
        # locking a phase out of executing at all. What the persisted
        # budget removes is the RETRYING: with the window spent, one failed
        # attempt goes straight to the class dispatch below, and rungs
        # 2/3/4 (pure heals, capped the same way in heal.py) refuse too.
        _prior_transient = heal.heal_attempts_in_window(ps, rung=1)
        _attempts_this_invocation = max(
            1, heal.HEAL_CAP_TRANSIENT - _prior_transient)
        _final_attempt = _attempts_this_invocation
        for attempt in range(1, _attempts_this_invocation + 1):
            failure_kind = None
            try:
                # FIX-21 (D21): process-group exec with cleanup — on budget expiry the
                # whole group dies, so a timed-out phase never leaves a stray orphan.
                # Falls back to the old direct-child subprocess.run only if the reaper
                # module is absent (it ships beside this package).
                if run_with_cleanup is not None:
                    r = _run_exec_joined(
                        lambda on_spawn=None: run_with_cleanup(
                            argv, cwd=str(self.run_dir),
                            timeout=budget,
                            capture=(attempt == _final_attempt),
                            env=child_env, on_spawn=on_spawn),
                        budget)
                    if attempt == _final_attempt:
                        _captured = r
                else:
                    # F54: even the fallback path must not mutate os.environ —
                    # pass the per-invocation env dict instead.
                    # FIX 105: the bare-subprocess fallback still registers its
                    # handle so the shutdown path can kill it (it is NOT its own
                    # group leader here — _kill_registered_execs falls back to a
                    # direct kill on the pid).
                    r = _run_exec_joined(
                        lambda on_spawn=None: _fallback_run(
                            argv, budget, child_env, on_spawn,
                            run_dir=self.run_dir),
                        budget)
                if _shutdown_requested() and r is not None:
                    # FIX 105: the engine was signalled to stop while THIS exec
                    # ran; the shutdown path killed the exec's whole process
                    # group. Surface the shutdown rc instead of a heal retry —
                    # the engine is going down regardless of the exit code.
                    reason = f"engine shutdown requested -- exec {argv[0]} reaped"
                    with self._state_lock:
                        self.state.setdefault("shutdown_events", []).append(
                            {"at": utcnow(), "phase": phase.id, "attempt": attempt})
                        self.store.save(self.state)
                    print(f"[engine shutdown] {phase.id}: in-flight exec reaped "
                          f"({reason}); no restart attempt", file=sys.stderr, flush=True)
                    return EXIT_GATE_BLOCKED
                if r.returncode == 0:
                    # FIX 10: a captured success still has to SHOW its output.
                    self._flush_captured_output(_captured)
                    return EXIT_OK
                reason = f"exit {r.returncode}"
                # PD-045: the exit code is a structured fact. 402 masked by the
                # shell is 146 (402 & 255) -- decisive, so it names the class
                # without reading words. Any other code is NOT decisive, so the
                # captured stderr still supplies the evidence (logged as
                # heal.classified_by_text).
                if r.returncode == 146:
                    failure_kind = "exit_code:146"
                # FIX 10: a bare exit code names no failure CLASS -- the provider
                # refusal (HTTP 402/429/5xx, quota, connection refused...) is only
                # visible in the executor's stderr, and 402's masked exit code
                # (402 & 255 == 146) is opaque. The final attempt's captured
                # stderr (the SAME invocation -- no re-run, no side-effect replay)
                # rides the reason string so classify_failure sees the class and
                # the alternate-provider rung can fire.
                tail = self._last_exec_stderr(_captured)
                if tail:
                    reason = f"exit {r.returncode}: {tail}"
            except subprocess.TimeoutExpired:
                reason = f"exceeded its {phase.budget_minutes}-minute budget"
                failure_kind = "timeout"
            except OSError as exc:
                reason = f"could not start: {exc}"
                failure_kind = "exec_os_error"

            with self._state_lock:
                record_heal_event(self.state, phase.id, self.store, ps, rung=1, attempt=attempt, reason=reason)
                # ANNOUNCE BEFORE RETRYING (invariant 6) -- but PD-018b: a retry
                # is the engine's own internal work, so the client is told
                # nothing until a step finishes or a pause is real. The retry
                # line goes to the event log, where the operator reads it.
                self.report.event(
                    "report.internal",
                    f"{phase.id} failed ({reason}). Retrying — attempt {attempt} of "
                    f"{heal.HEAL_CAP_TRANSIENT}. Nothing you need to do yet.")
                # PRES-052: retrying state visible in the supervised view.
                self._relay_emit("retrying",
                                 f"{phase.id} retrying — attempt {attempt} of "
                                 f"{heal.HEAL_CAP_TRANSIENT} ({reason}).",
                                 stage=phase.id)
            if attempt < _attempts_this_invocation:
                time.sleep(min(60, 5 * (2 ** (attempt - 1))))

        # FIX 10: class-dispatch the exhaustion. The reason from the LAST
        # rung-1 attempt is classified: a PROVIDER error takes the
        # alternate-provider rung (cap x1, ledger records route_change with
        # both providers -- the QC FIX 10 proof row), any other class falls
        # through to the alternate-route rung (cap x1) exactly as before.
        last_reason = reason  # always bound: >= 1 attempt ran (Item 9(d) floor)
        if heal.classify_failure(last_reason, failure_kind=failure_kind) \
                == heal.FAILURE_PROVIDER_ERROR:
            with self._state_lock:
                rc_pf = heal.rung2_provider_failover(self, phase, last_reason,
                                                     child_env=child_env)
            if rc_pf == EXIT_OK:
                return EXIT_OK
            return self._fail_unit(
                phase, f"script executor failed after {heal.HEAL_CAP_TRANSIENT} "
                       f"transient attempt(s) and {heal.HEAL_CAP_PROVIDER} "
                       f"alternate-provider failover(s): {last_reason}")

        # Rung 3: alternate route -- MECHANISM ONLY, NO CLIENT POLICY
        with self._state_lock:
            rc3 = heal.rung3_alt_route(self, phase, child_env=child_env)
        if rc3 == EXIT_OK:
            _r3 = 3
            with self._state_lock:
                heal.record_heal_event(self.state, phase.id, self.store, ps,
                                       rung=_r3, attempt=1, reason="alternate route")
            return EXIT_OK

        return self._fail_unit(phase, f"script executor failed after {heal.HEAL_CAP_TRANSIENT} attempts")

    # -- FAULT-16 / FAULT-09 helpers -----------------------------------------
    def _phase_glob_patterns(self, phase: Phase) -> List[str]:
        """The subset of phase.resolve_artifact_patterns() that are GLOBS
        (contain *, ?, or [) -- i.e. a pattern that can match MORE THAN ONE
        file (P4-PROMPT's working/prompts/slide-*.txt: 25 independently-
        graded files for a 25-slide deck). An exact/single-file pattern's
        presence already IS its completeness (there is no "partial" way for
        one named file to exist) -- this list is empty for those, which is
        exactly what keeps this fix a no-op for the vast majority of phases."""
        return [rel for rel in phase.resolve_artifact_patterns(self.run_dir)
                if any(c in rel for c in "*?[")]

    def _glob_progress_marker(self, patterns: List[str]) -> float:
        """Latest mtime across every file currently matching any pattern in
        `patterns` (0.0 when none match yet). A cheap, mechanism-only proxy
        for "has anything changed here since I looked" -- a brand-new file
        raises it (one more slide written), and so does dispatcher.py's own
        in-place rewrite of an existing failing file (_dispatch_prompt_phase:
        `os.replace(tmp_path, target)`, same name, later mtime) -- both count
        as real forward progress. This never inspects content; deciding
        whether the content is actually GOOD stays phase_verifiers.verify()'s
        job, unchanged."""
        latest = 0.0
        for rel in patterns:
            for m in self.run_dir.glob(rel):
                try:
                    latest = max(latest, m.stat().st_mtime)
                except OSError:
                    continue
        return latest

    def _sidecar_pending(self, phase_id: str) -> bool:
        """FIX 21: for an EXACT-path agent phase, bare on-disk presence is not
        completion while the dispatcher is still mid-flight on that order --
        the dispatcher writes the artifact, runs its own substance verifier,
        and RETRIES when it fails (attempt 1 failed, attempt 2 can pass). The
        engine's old path trusted presence alone and could exit the poll loop
        the same second attempt 1 landed, kill the dispatcher mid-retry, and
        park the phase BLOCKED on artifact the dispatcher itself was about to
        fix. The dispatcher's own sidecar log
        (working/work-orders/<phase_id>.dispatcher-log.jsonl, appended by
        dispatcher._append_sidecar -- the engine never writes it) is the
        coordination point: it carries one row per dispatch attempt with a
        `status` field (`verified` = attempt passed its verifier;
        `exhausted`/`declined`/`already_satisfied`/`already_done_in_state`/
        `phase_exhausted`/`blocked_retry_ceiling` = the dispatcher has finished
        with this order either way; everything else -- call_failed,
        empty_completion, failed, error,
        routing_unavailable, parked, ... -- means the order is still LIVE and
        a later attempt may land). Returns True while a sidecar exists whose
        LATEST status row is not yet settled, so the
        poll loop keeps its identical wait cadence within the phase budget
        instead of trusting presence. Read-only and best-effort: a missing,
        unreadable, or empty sidecar returns False -- an engine-restart
        re-entry (or a pre-sidecar run) keeps the FALSE-BLOCK tiebreaker
        path (verifier PASS accepts a complete inherited artifact), so no
        phase that is genuinely done can ever hang on this.

        DEADLOCK-1 (live run 2026-09-04/05, phase P-SP-INTAKE): `blocked_retry_
        ceiling` was MISSING from the settled list above, and it is the one park
        the dispatcher writes for itself. Its own marker file says re-dispatch
        "resumes automatically if the Engine reissues the work order"
        (dispatcher.py:4374-4376) -- so after that row lands NO later attempt can
        ever come without the Engine acting first. Reading it as "still mid-flight"
        made this method permanently True, which forced ok=False in the poll loop
        below (phases.py:2037) on every single tick: the Engine waited its whole
        budget for a dispatcher that was waiting for the Engine. Observed at
        23:22:54 (ceiling park) against a valid artifact, with the 00:02:29
        --resume then sitting silent for 22 minutes. A ceiling park is the
        dispatcher DONE with this order, so it settles."""
        log = self.run_dir / "working" / "work-orders" / f"{phase_id}.dispatcher-log.jsonl"
        try:
            if not log.is_file():
                return False
            last: Optional[Dict[str, Any]] = None
            with log.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict) and "status" in row:
                        last = row
            if last is None:
                return False
            # Terminal settle states: the dispatcher is done either way.
            if last.get("status") in ("verified", "exhausted", "declined",
                                      "already_satisfied", "already_done_in_state",
                                      "phase_exhausted", "blocked_retry_ceiling"):
                return False
            return True
        except OSError:
            return False

    def _phase_artifact_satisfied(self, phase: Phase) -> bool:
        """True when this phase's declared artifact is BOTH on disk AND passes
        its own substance verifier -- the engine-side twin of the dispatcher's
        already_satisfied pre-check (dispatcher.py:3557-3561).

        Presence alone is deliberately NOT enough. _artifacts_present()
        (phases.py:921) gates on LITERAL FILE EXISTENCE and never consults
        substance -- the hazard documented at dispatcher.py:3541-3544 for
        P1Q-COPY-QC, and the same hole through which one phase writing another
        phase's declared path can suppress that phase. Both halves must hold, so
        this can never complete a phase on a file it did not earn.

        Cheap and model-free: phase_verifiers.verify() only reads the run dir --
        it dispatches nothing and spends nothing, and the poll loop already calls
        it on every tick a few lines below. Fail-closed: an unimportable module
        or a raising verifier returns False, i.e. keep waiting, exactly as
        before."""
        ok, _missing = self._artifacts_present(phase)
        if not ok:
            return False
        try:
            import phase_verifiers
            v_ok, _notes = phase_verifiers.verify(phase.id, self.run_dir)
        except Exception:  # noqa: BLE001 -- unusable verifier: never claim satisfied
            return False
        return bool(v_ok)

    def _run_agent_phase(self, phase: Phase) -> int:
        """
        Emit a work order, then poll for the artifact until the phase budget expires.
        This is a stall detector, not an executor — see the module docstring. The gain over today
        is that a missing artifact BLOCKS AND ANNOUNCES instead of being silently skipped.

        FAULT-16 / FAULT-09 (2026-08-20, orchestrator-verified from the live event
        log): two related coordination defects lived here.

        (a) The poll loop's ONLY completion signal was _artifacts_present() -- bare
        glob-match existence. For a phase whose produces_artifact is a glob covering
        MANY independently-graded files, "the pattern matches >=1 file" is true the
        instant a SINGLE stale file from an earlier, blocked attempt is still sitting
        on disk -- which it always is on re-entry. That let the FIRST poll (before
        any sleep, in the SAME SECOND the work order below was written) declare the
        phase done and fall straight into run_phase()'s substance verifier, which of
        course failed against admittedly partial output. terminal then flipped to
        BLOCKED, and the dispatcher process that would have written the rest refused
        to run at all once it saw that ("run terminal is set -- exiting") -- a real
        deck sat blocked 9.5 hours with 14 of 25 slide prompts never written,
        re-verifying the SAME partial artifact on every --resume instead of waiting
        for the rest of it (FAULT-09: a ~2-second re-block, state.json.resume_history
        growing past 180 entries with zero forward progress between any of them).
        Other agent phases (P1Q-COPY-QC, "Still waiting ... About 9 minutes before I
        flag it") never hit this because their produces_artifact is a single exact
        path, where presence really does equal completeness -- only a multi-file glob
        can be PARTIALLY, misleadingly "present."

        (b) This method also unconditionally overwrote the work order file on every
        call, including on --resume -- even when a dispatcher process still held a
        live claim on this exact phase (working/work-orders/<phase>.claim). One
        component silently reissuing work another was already mid-flight on is the
        "two components, no coordination" half of FAULT-09.

        FIX: (a) for a GLOB pattern only, the loop requires genuine forward progress
        (a matching file with a newer mtime than THIS dispatch's own entry baseline)
        before trusting presence -- so a stale re-entry snapshot can never satisfy it
        by itself. The loop then runs its IDENTICAL pre-existing wait/announce/
        checkpoint cadence (same budget, same "About N minutes before I flag it"
        mechanism P1Q-COPY-QC already uses correctly) until real progress appears or
        the budget genuinely expires -- re-entry with partial output takes the exact
        same waiting path as a fresh dispatch, never an invented new one. An exact/
        single-file pattern is untouched: presence alone still exits immediately,
        byte-for-byte the pre-fix behaviour. (b) a live claim, or a work order that
        is simply still outstanding and not yet stale, is reused rather than
        clobbered -- the engine stops racing the dispatcher for the same phase.

        Neither change touches WHETHER phase_verifiers.verify() can fail -- only
        WHEN it is ever reached.

        FALSE-BLOCK (2026-08-20, Fable-diagnosed from the live run
        pres-wave-e-v3-1787240658, phase PF-DESIGN): the FAULT-16 mtime-growth
        guard above is itself an overcorrection. baseline_progress is captured
        fresh at every ENTRY of this method (line ~697) -- so on an engine
        restart that re-enters a phase AFTER a dispatcher has already finished
        and verify-passed the artifact, the finished file's own mtime becomes
        the baseline, the strict `>` can never become true again, and the loop
        burns its entire budget declaring a COMPLETE phase to have "produced
        nothing." The dispatcher, watching the same filesystem with
        phase_verifiers.verify(), correctly logged already_satisfied the whole
        time -- the two components never agreed because the poll loop had no
        path to consult substance, only a filesystem proxy. FIX: when presence
        is true but the mtime-growth check fails, that state is ambiguous (a
        stale partial from an earlier blocked attempt, or a complete artifact
        inherited across a restart) -- ask phase_verifiers.verify() itself as
        the tiebreaker. PASS means genuinely done: accept it. FAIL changes
        nothing: falls through to the identical wait/announce/checkpoint
        cadence, so a stale or bad artifact still cannot block early and a
        phase that truly produced nothing still times out honestly. See the
        inline comment at the tiebreaker call below for the full mechanics.
        """
        wo = self.run_dir / "working" / "work-orders"
        wo.mkdir(parents=True, exist_ok=True)
        wo_path = wo / f"{phase.id}.json"
        claim_path = wo / f"{phase.id}.claim"  # dispatcher.py's own claim-file convention

        glob_patterns = self._phase_glob_patterns(phase)
        # FAULT-16: snapshot what already exists BEFORE (re)issuing this work
        # order -- the re-entry baseline. Computed only for glob patterns;
        # see _phase_glob_patterns' docstring for why an exact path skips this.
        baseline_progress = self._glob_progress_marker(glob_patterns) if glob_patterns else 0.0

        # FAULT-09b: never clobber a work order a dispatcher is actively
        # holding, or one that is simply still outstanding and not obviously
        # abandoned. "Stale" mirrors a fresh dispatch's own patience: no sign
        # of life for more than 2x this phase's OWN budget is presumed
        # abandoned (crashed worker), not slow, and is still safe to reissue.
        stale_after = max(120.0, phase.budget_minutes * 60 * 2)
        now_ts = time.time()
        claim_live = claim_path.is_file() and (now_ts - claim_path.stat().st_mtime) < stale_after
        wo_live = wo_path.is_file() and (now_ts - wo_path.stat().st_mtime) < stale_after
        # DEADLOCK-1 (live run 2026-09-04/05, phase P-SP-INTAKE). "Live" above is
        # decided PURELY by file mtime; it never asked whether the artifact the
        # order exists to produce is ALREADY THERE. Observed: order written
        # 23:19:18, dispatcher parked it at its retry ceiling 23:22:54, the real
        # driver-signed artifact landed afterwards, and the 00:02:29 --resume
        # still logged "a work order is already outstanding ... waiting on it
        # instead of reissuing" -- then waited. Nothing was ever coming: the
        # dispatcher's own park marker says re-dispatch resumes only "if the
        # Engine reissues the work order" (dispatcher.py:4374-4376), and the
        # Engine was waiting on the dispatcher. A circular wait, silent, for up
        # to the whole phase budget on any interrupted run.
        #
        # An outstanding work order for an ALREADY-SATISFIED artifact is not a
        # reason to wait. "Satisfied" is not bare presence (see
        # _phase_artifact_satisfied) -- it is presence AND the phase's own
        # substance verifier, the same authority the poll loop tiebreaker below
        # and the dispatcher's already_satisfied pre-check use, so all three
        # components agree by construction.
        #
        # FAULT-09 IS NOT WEAKENED. A LIVE CLAIM -- a dispatcher process actually
        # holding this phase right now -- still wins unconditionally, satisfied
        # artifact or not: that IS the "two components must never act on one
        # phase simultaneously" guarantee, and the claim holder may be mid-rewrite
        # of the very file just measured. Only the claim-less "an order file is
        # merely still outstanding" case is short-circuited.
        wo_satisfied = bool(wo_live and not claim_live) and self._phase_artifact_satisfied(phase)
        # DEADLOCK-2 (same run). state.json carried terminal="BLOCKED" from
        # 00:25:20 (_block() parks the run mid-plan, phases.py:2446) and from that
        # instant every dispatcher watching this run exits on its next tick
        # ("run terminal is set -- exiting", dispatcher.py:4679 / :4738). The
        # Engine never noticed: it kept walking the plan and queueing work orders
        # (00:55:20 -- P-STYLE-SPEC and P-3.5-RESEARCH-MAP) for a run nothing
        # would ever dispatch, and each such phase then burns its FULL budget
        # before failing "produced nothing" -- exactly what P3-ARC did between
        # 00:25:20 and 00:55:20. To an operator that is indistinguishable from
        # slow progress.
        #
        # This is FIX 22's bug recurring MID-RUN. FIX 22 (__main__.py:866-876)
        # diagnosed the identical mechanism -- "the dispatcher's watch loop saw
        # the set terminal and exited immediately, and every agent phase then
        # blocked after its full budget with nothing servicing its work order" --
        # and fixed it only at ENTRY, by clearing a stale terminal on --run /
        # --resume. Nothing stopped a fresh one being set half way through.
        #
        # The Engine now honours its own park: no NEW work order is queued for a
        # parked run, and it says so loudly rather than accumulating silent work.
        # Visibility at the top of status already exists (diagnose.py:16 prints
        # "terminal : BLOCKED"); the missing half was the Engine ignoring it.
        # The terminal check itself is untouched everywhere it lives -- BLOCKED
        # stays load-bearing for supervisor.py:406, watchdog.py:131, sweep.py:120,
        # cc_board.py:188 and process_reaper.py:351.
        run_parked = None if wo_satisfied else (self.state.get("terminal") or None)
        with self._state_lock:
            if wo_satisfied:
                self.report.event(
                    "phase.work_order_satisfied",
                    f"{phase.id}: a work order was still outstanding at "
                    f"working/work-orders/{phase.id}.json, but "
                    f"{', '.join(phase.produces_artifact)} already exists and PASSES its "
                    "substance verifier, and no dispatcher holds a live claim - completing "
                    "the phase instead of waiting on an order nothing is servicing "
                    "(DEADLOCK-1).")
            elif run_parked:
                self.report.event(
                    "phase.no_dispatch_run_parked",
                    f"{phase.id}: NOT queueing a work order - this run is PARKED "
                    f"(state.terminal={run_parked!r}). Every dispatcher exits while a "
                    "terminal is set, so the order could never be serviced and this phase "
                    "would burn its whole budget producing nothing (DEADLOCK-2). Re-enter "
                    "with --resume (or --run): both clear terminal/blocked (FIX 22).")
            elif claim_live or wo_live:
                self.report.event(
                    "phase.work_order_reused",
                    f"{phase.id}: {'a dispatcher holds a live claim on' if claim_live else 'a work order is already outstanding for'} "
                    f"working/work-orders/{phase.id}.json — waiting on it instead of "
                    "reissuing a new one (FAULT-09: two components must not act on one "
                    "phase with no coordination).")
            else:
                order = {
                    "phase": phase.id, "owning_role": phase.owning_role,
                    "produces_artifact": phase.produces_artifact,
                    "verifier": phase.verifier,
                    "budget_minutes": phase.budget_minutes,
                    "issued_at": utcnow(),
                }
                wo_path.write_text(json.dumps(order, indent=2), encoding="utf-8")
                # F9: reissuing the order is EXACTLY the event the dispatcher's
                # own park marker names as the un-parking condition ("Dispatch
                # resumes automatically if the Engine reissues the work order").
                # Clearing it here is what makes the marker mean "the dispatcher
                # parked THIS order" for the wait below, rather than "a park
                # happened here at some point" -- without it, a marker that
                # survived an engine SIGKILL would make the very next dispatch
                # quarantine on its first poll tick without ever waiting.
                self._clear_blocked_marker(phase.id)
                self.report.event("phase.work_order",
                                  f"{phase.id} is agent-authored. Work order written to "
                                  f"working/work-orders/{phase.id}.json. Waiting for "
                                  f"{', '.join(phase.produces_artifact)}.")
        if wo_satisfied:
            return EXIT_OK
        if run_parked:
            print("\n" + "=" * 72, file=sys.stderr)
            print(f"NO DISPATCH - run is PARKED (state.terminal={run_parked})", file=sys.stderr)
            print(f"  phase    : {phase.id} ({phase.owning_role})", file=sys.stderr)
            print(f"  expected : {', '.join(phase.produces_artifact) or '(none declared)'}",
                  file=sys.stderr)
            print("  why      : every dispatcher exits while state.terminal is set, so a "
                  "work order", file=sys.stderr)
            print("             queued now could never be serviced - the phase would just "
                  "burn its budget.", file=sys.stderr)
            print("  fix      : re-enter with --resume (or --run) - both clear "
                  "terminal/blocked (FIX 22).", file=sys.stderr)
            print("=" * 72 + "\n", file=sys.stderr)
            return EXIT_GATE_BLOCKED
        if self.dry_run:
            return EXIT_OK

        # F11 (2026-09-06): before this phase starts waiting on a dispatcher,
        # make sure one is actually alive. See _respawn_dispatcher_if_dead.
        self._respawn_dispatcher_if_dead(phase.id)

        outcome, last_present, last_verify_notes, marker_text = self._await_agent_artifact(
            phase, budget_seconds=phase.budget_minutes * 60,
            glob_patterns=glob_patterns, baseline_progress=baseline_progress)
        if outcome == "ok":
            return EXIT_OK
        if outcome == "dispatch_blocked":
            # F9 (2026-09-06): the dispatcher PARKED this phase at its retry
            # ceiling and said so in a marker file. Measured cost of ignoring
            # it: P4-COPY and P4-PROMPT together burned 8.3 hours across ten
            # fail-park-resume cycles in one run, 60-90 minutes of budget spent
            # waiting for a dispatcher that had already stopped, every time.
            # PD-014: a durable paid-attempt budget is an explicit park, not
            # a transient artifact defect.  Reissuing the same order would
            # only loop the heal ladder against a marker that correctly says
            # no more provider calls are permitted.  _fail_unit records the
            # visible, resumable run park; a verified owner amendment is the
            # only supported path that re-arms this generation.
            if "paid retry budget exhausted" in marker_text:
                return self._fail_unit(
                    phase, f"dispatcher paid retry budget: {marker_text}")
            return self._heal_or_fail_agent_phase(
                phase, f"dispatcher retry ceiling: {marker_text}",
                failure_kind="dispatcher_retry_ceiling")
        if last_present:
            return self._heal_or_fail_agent_phase(
                phase,
                f"artifact matching {', '.join(phase.produces_artifact)} exists but failed "
                f"substance verification for {phase.budget_minutes} minutes: "
                f"{'; '.join(last_verify_notes) or 'no verifier notes captured'}",
                failure_kind="check_failed")
        return self._heal_or_fail_agent_phase(
            phase,
            f"agent-authored phase produced nothing within {phase.budget_minutes} minutes. "
            f"Expected: {', '.join(phase.produces_artifact)}",
            failure_kind="produced_nothing")

    # -- F9 / F10 / F11: the shared agent-phase wait -------------------------

    def _blocked_marker_path(self, phase_id: str) -> Path:
        """F9: the dispatcher's own park marker for this phase.

        Resolved through dispatcher._blocked_marker_path so the two components
        can never disagree about the filename; the literal fallback exists only
        so a tree whose dispatcher module will not import (a degraded install,
        an import-time failure of one of its optional deps) still gets the F9
        reaction instead of silently reverting to waiting out the budget."""
        try:
            from . import dispatcher as _dispatcher
            return _dispatcher._blocked_marker_path(self.run_dir, phase_id)
        except Exception:  # noqa: BLE001 -- see docstring
            return (self.run_dir / "working" / "work-orders"
                    / f"{phase_id}.dispatch-blocked.txt")

    _BLOCKED_MARKER_SUMMARY_CHARS = 200

    def _read_blocked_marker(self, phase_id: str) -> Optional[str]:
        """A SHORT summary of the marker, or None when no marker exists.

        Short on purpose. This string becomes the phase's failure reason, and
        that reason is passed to Reporter.to_requester -- i.e. it reaches the
        CLIENT's chat. Dumping the whole marker file there would put internal
        dispatcher diagnostics ("consecutive: 3 identical outcomes", the ledger
        path) in front of a client who can do nothing with them. So: prefer the
        marker's own `reason:` field, which is the one line that says what
        happened, and otherwise fall back to a bounded slice of the collapsed
        text. The full marker stays on disk for the operator, exactly where
        dispatcher._park_blocked put it.

        Read-only and best-effort: an unreadable marker is reported as a
        present-but-unreadable park, never as "no park"."""
        path = self._blocked_marker_path(phase_id)
        try:
            if not path.is_file():
                return None
        except OSError:
            return None
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return "(park marker present but unreadable)"
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("reason:"):
                reason = stripped.split(":", 1)[1].strip()
                if reason:
                    return reason[:self._BLOCKED_MARKER_SUMMARY_CHARS]
        collapsed = " ".join(text.split())
        if not collapsed:
            return "(park marker present but empty)"
        return collapsed[:self._BLOCKED_MARKER_SUMMARY_CHARS]

    def _clear_blocked_marker(self, phase_id: str) -> bool:
        """Delete this phase's dispatcher park marker. True when one was
        removed. F9: the marker must not outlive the quarantine that reacted
        to it -- should_dispatch() already re-arms on a work-order or status
        change, and a stale marker sitting in `ls` after the Engine has moved
        on is a lie to the operator the marker exists to inform."""
        path = self._blocked_marker_path(phase_id)
        try:
            if path.is_file():
                path.unlink()
                return True
        except OSError:
            pass
        return False

    def _respawn_dispatcher_if_dead(self, phase_id: str) -> bool:
        """F11 (2026-09-06): keep a dispatcher alive for the length of the run.

        H5: work_order_dispatcher.py's --watch mode exits on its own
        --max-lifetime-minutes ceiling (and on an OOM/crash/kill). Measured runs
        last 22 hours. Nothing ever noticed the death: every agent phase queued
        after it burned its FULL budget producing nothing, one phase at a time,
        and to an operator that is indistinguishable from slow progress.

        PRES-017 (2026-09-08) repair on top of F11: a MISSING owner lock is no
        longer read as "never armed / user disabled". A clean dispatcher
        retirement (max lifetime, FIX 9 exit) DELETES its lock while desired
        state (working/dispatcher-desired-state.json, written by autospawn)
        stays enabled -- so a missing lock with desired-enabled triggers a
        fresh respawn with a new owner lease and readiness handshake exactly
        like a dead holder does. Desired-DISABLED (or a legacy tree with no
        desired-state record at all, meaning an operator may run one by hand)
        still leaves a missing lock alone, preserving F11's original
        never-arm-uninvited guarantee.

        The check is the same one __main__ makes before its own spawn -- the
        pid recorded in working/dispatcher-autospawn.lock, tested for liveness
        with os.kill(pid, 0). A live pid is left completely alone; only a lock
        whose holder is GONE (or a desired-enabled missing lock, above)
        triggers a respawn, so this can never create a second dispatcher
        racing a healthy one.

        Fail-soft in every direction: auto-dispatch disabled by flag/env, an
        unresolvable scripts_dir, a spawn refusal -- all return False and the
        phase waits exactly as it did before. Returns True only on a real
        respawn."""
        try:
            from . import autospawn as _autospawn
        except Exception:  # noqa: BLE001 -- degraded tree: never block a phase
            return False
        if _autospawn._auto_dispatch_disabled(False):
            return False
        lock_path = _autospawn._auto_dispatch_lock_path(self.run_dir)
        try:
            if not lock_path.is_file():
                # PRES-017: a missing lock is ONLY "not our business" when
                # dispatch is not DESIRED. A clean retirement deletes its
                # lock while desired state stays enabled -- that case must
                # re-arm, or the six-hour lifetime leaves later orders
                # without a consumer (the exact PRES-017 defect).
                try:
                    if not _autospawn._desired_enabled(self.run_dir):
                        return False
                except Exception:  # noqa: BLE001 -- unreadable desired-state
                    return False
                recorded_pid = 0
            else:
                recorded = json.loads(lock_path.read_text(encoding="utf-8"))
                pid = int(recorded.get("pid") or 0)
                recorded_pid = pid
                if _autospawn._pid_is_alive(pid):
                    # PRES-017: alive but possibly not consuming -- the
                    # readiness heartbeat says whether it is. A stale
                    # heartbeat on a live pid is a progress alarm, reported
                    # once per phase wait; the respawn decision stays with
                    # the supervisor (PRES-019), not a kill from here.
                    self._report_nonconsuming_alarm(phase_id, pid, recorded)
                    return False
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return False
        try:
            from . import dispatcher as _dispatcher
            scripts_dir = _dispatcher.resolve_scripts_dir_for_run(self.run_dir)
        except Exception:  # noqa: BLE001
            return False
        try:
            if lock_path.is_file():
                lock_path.unlink()
        except OSError:
            pass
        proc = _autospawn._spawn_dispatcher_if_available(self.run_dir, scripts_dir)
        if proc is None:
            return False
        with self._state_lock:
            self.report.event(
                "phase.dispatcher_respawned",
                f"{phase_id}: the dispatcher that was servicing this run "
                f"(pid {recorded_pid}) is "
                f"gone -- respawned work_order_dispatcher.py --watch (pid {proc.pid}) "
                "with a fresh owner lease and readiness handshake. "
                "Without this the phase would have waited out its whole budget for a "
                "process that had already exited (F11).")
        return True

    _DISPATCHER_NONCONSUMING_HEARTBEAT_MAX_AGE_S = 300.0

    def _report_nonconsuming_alarm(self, phase_id: str, pid: int,
                                   recorded: Dict[str, Any]) -> None:
        """PRES-017: a live dispatcher whose readiness heartbeat is stale is
        an ALIVE-NOT-CONSUMING alarm -- reported once per wait through the
        phase checkpoint (best-effort; never fails the wait)."""
        try:
            ready_path = self.run_dir / "working" / "dispatcher-ready.json"
            obj = json.loads(ready_path.read_text(encoding="utf-8"))
            hb = obj.get("heartbeat_at")
            if not hb:
                return
            from datetime import datetime as _dt, timezone as _tz
            hb_dt = _dt.fromisoformat(str(hb).replace("Z", "+00:00"))
            age = (_dt.now(_tz.utc) - hb_dt).total_seconds()
            if age <= self._DISPATCHER_NONCONSUMING_HEARTBEAT_MAX_AGE_S:
                return
            with self._state_lock:
                self.report.event(
                    "phase.dispatcher_not_consuming",
                    f"{phase_id}: dispatcher pid {pid} is alive but its readiness "
                    f"heartbeat is {int(age)}s stale (last claim "
                    f"{obj.get('last_claim_phase')}, outstanding orders "
                    f"{obj.get('outstanding_orders')}) -- progress alarm.")
        except Exception:  # noqa: BLE001 -- the alarm must never fail the wait
            return

    def _heal_or_fail_agent_phase(self, phase: Phase, reason: str,
                                  failure_kind: Optional[str] = None) -> int:
        """F10 (2026-09-06): run the REAL heal ladder for an agent phase before
        quarantining it.

        MEASURED: on the 22 h run, 9 of the 21 human --resumes succeeded
        IMMEDIATELY on the very next try. Those were transient failures that any
        retry would have cleared -- and nothing retried them, because the heal
        ladder had no arm that could act on an agent phase at all. run_phase()
        only reaches heal.rung2_* when the executor returned EXIT_OK, and
        _run_agent_phase never does on failure: it went straight to _fail_unit.
        38 of 62 phases are agent-authored, so the ladder did nothing for
        roughly two thirds of the pipeline.

        The rungs themselves do the agent-specific work (heal.rung2_regenerate /
        heal.rung2_provider_failover reissue the work order rather than
        re-running an executor argv -- an agent phase has no argv). This method
        only decides WHICH rung and enforces the once-per-run cap.

        Bounded exactly like run_phase's own verifier-regeneration arm: one
        ladder pass per phase per run, recorded on the phase record as
        agent_heal_done, so a --resume cannot spin the ladder forever.
        Owner-decision reasons never heal -- they fall through to _fail_unit,
        which routes them to _block (park and notify).

        PD-045: `failure_kind` is the structured fact the caller holds (the
        verifier verdict, the wait outcome) — a check message that mentions
        the word "provider" is a failed check, never a provider outage."""
        failure_class = heal.classify_failure(reason, failure_kind=failure_kind)
        if failure_class == heal.FAILURE_OWNER_DECISION:
            return self._fail_unit(phase, reason)
        with self._state_lock:
            ps = self._phase_state(phase.id)
            already = bool(ps.get("agent_heal_done"))
        if already:
            with self._state_lock:
                heal._ledger(self, phase=phase.id, rung=2, attempt=0,
                             failure_class=failure_class, reason=reason,
                             route_change=False, outcome="agent_heal_cap_reached")
            return self._fail_unit(phase, reason)
        with self._state_lock:
            self._checkpoint(phase.id, agent_heal_done=True)
            heal._ledger(self, phase=phase.id, rung=2, attempt=0,
                         failure_class=failure_class, reason=reason,
                         route_change=False,
                         outcome=("rung2_provider_failover"
                                  if failure_class == heal.FAILURE_PROVIDER_ERROR
                                  else "rung2_regenerate"))
        if failure_class == heal.FAILURE_PROVIDER_ERROR:
            rc = heal.rung2_provider_failover(self, phase, reason)
        else:
            rc = heal.rung2_regenerate(self, phase, reason)
        if rc == EXIT_OK:
            with self._state_lock:
                self.report.event(
                    "phase.agent_healed",
                    f"{phase.id}: the heal ladder recovered this agent phase after "
                    f"'{reason}' -- the artifact now exists and passes its substance "
                    "verifier (F10).")
            return EXIT_OK
        return self._fail_unit(phase, reason)

    def _await_agent_artifact(self, phase: Phase, *, budget_seconds: float,
                              glob_patterns: List[str],
                              baseline_progress: float,
                              ) -> Tuple[str, bool, List[str], str]:
        """THE agent-phase wait. Extracted verbatim from _run_agent_phase so the
        F10 heal rungs wait on a reissued work order with the SAME loop -- same
        completion rules, same tiebreaker, same announce/checkpoint cadence --
        rather than a second, drifting copy of it.

        Returns (outcome, last_present, last_verify_notes, marker_text) where
        outcome is one of:
          "ok"               -- the artifact is present and complete;
          "dispatch_blocked" -- the dispatcher parked this phase at its retry
                                ceiling (F9); marker_text carries its message;
          "timeout"          -- the budget expired.
        """
        # --dry-run NEVER waits. _run_agent_phase already returns EXIT_OK before
        # reaching this method, but F10 gave this loop a SECOND caller: the heal
        # rungs, which run_phase reaches from its artifact-missing and
        # verifier-failed branches -- and those branches are live under dry_run.
        # Without this guard a dry-run engine sits in a real 30-minute sleep
        # loop waiting for a dispatcher that a dry run never even spawns.
        # Caught by tests/test_checkpoint.py, which builds dry_run engines whose
        # P9 artifact is deliberately deleted; the whole suite hung there.
        if self.dry_run:
            return "timeout", False, [], ""
        deadline = time.time() + budget_seconds
        announced_half = False
        checkpoint_every = max(60, phase.heartbeat_interval_minutes * 60 // 4)
        last_cp = time.time()
        started_at = time.time()
        last_present = False
        last_verify_notes: List[str] = []
        import phase_verifiers  # local-import idiom, same as run_phase (phases.py:461)
        while time.time() < deadline:
            ok, _ = self._artifacts_present(phase)
            last_present = last_present or ok
            if ok and (glob_patterns or self._sidecar_pending(phase.id)):
                # FAULT-16: bare presence is not completion for a multi-file
                # glob -- something NEWER than this dispatch's own baseline
                # (a new file, or an existing one rewritten) is still the
                # cheap fast path that trusts presence outright.
                # FIX 21: for an EXACT path (no glob), _sidecar_pending() says
                # the dispatcher is still mid-retry on this order (its sidecar's
                # latest attempt row is not yet `verified`) -- presence alone
                # must not complete the phase while attempt 2 may still fix
                # attempt 1's failure. And a pending sidecar also OVERRIDES the
                # verifier tiebreaker below: a stale artifact left by attempt 1
                # can pass the verifier, yet attempt 2 is about to REPLACE that
                # file -- accepting it would re-create exactly the race this
                # fix removes. The verifier is only ever a TIEBREAKER when NO
                # sidecar row is pending (engine-restart re-entry, which
                # _sidecar_pending() itself excludes); while a row IS pending
                # the loop keeps its identical wait cadence within the phase
                # budget instead of completing and killing the dispatcher
                # mid-retry.
                if not glob_patterns or not (
                        self._glob_progress_marker(glob_patterns) > baseline_progress):
                    # FALSE-BLOCK fix (PF-DESIGN, run pres-wave-e-v3-1787240658,
                    # 2026-08-20): presence with NO new mtime is ambiguous -- a
                    # stale partial from an earlier blocked attempt (FAULT-16:
                    # keep waiting) or a COMPLETE artifact inherited across an
                    # engine restart (accept). Only the substance verifier can
                    # tell them apart -- the same authority run_phase() applies
                    # after this loop and the same check dispatcher.py's
                    # already_satisfied pre-check uses (dispatcher.py:1953,1980),
                    # so the two components now agree by construction. A FAIL
                    # here NEVER blocks -- it keeps waiting exactly as before;
                    # a phase that truly produced nothing still times out below.
                    try:
                        v_ok, v_notes = phase_verifiers.verify(phase.id, self.run_dir)
                    except Exception as exc:  # fail closed: treat as not-yet-complete
                        v_ok, v_notes = False, [f"verifier error: {exc}"]
                    last_verify_notes = list(v_notes or [])
                    # DEFECT-3 REPAIR (2026-09-05): honour the tiebreaker.
                    # v22.0.63 wrote `ok = v_ok` right here; FIX 21
                    # (commit 4019cf9b0) replaced that line with the sidecar
                    # override below and never put it back, so v_ok became a
                    # computed-and-never-read local and this branch completed
                    # the phase on FILE PRESENCE ALONE. FIX 21's own comment
                    # above still states the contract it dropped -- "the
                    # verifier is only ever a TIEBREAKER when NO sidecar row is
                    # pending" -- and the budget-timeout message below ("exists
                    # but failed substance verification") is unreachable
                    # without it. A FAIL still never blocks early: it keeps the
                    # identical wait/announce/checkpoint cadence, which is
                    # exactly the retry window FAULT-16 and FIX 21 both exist
                    # to preserve.
                    ok = v_ok
                    # FIX 21: a pending dispatcher sidecar wins over the
                    # verifier tiebreaker -- the phase may not complete while
                    # the dispatcher is mid-flight on this order. Keep waiting
                    # (notes captured for the timeout message) until the
                    # sidecar settles (verified/exhausted => _sidecar_pending
                    # goes False and presence completes) or the budget expires.
                    if self._sidecar_pending(phase.id):
                        ok = False
            if ok:
                return "ok", last_present, last_verify_notes, ""
            # F9 (2026-09-06): REACT TO THE DISPATCHER'S PARK MARKER.
            #
            # H3: dispatcher._park_blocked writes
            # working/work-orders/<phase>.dispatch-blocked.txt the moment a
            # phase hits DISPATCH_REPEAT_CEILING, and its own text says
            # re-dispatch "resumes automatically if the Engine reissues the
            # work order". The Engine never read it. So the two components sat
            # facing each other: the dispatcher waiting on the Engine, the
            # Engine waiting on the dispatcher, for the REST OF THE BUDGET --
            # 60-90 minutes per park, ten parks across P4-COPY and P4-PROMPT in
            # one measured run, 8.3 hours of pure waiting.
            #
            # Deliberately placed AFTER the completion check above: a park
            # marker left over from an earlier attempt must never override an
            # artifact that is genuinely finished now. And gated on
            # _sidecar_pending being False -- a LIVE dispatcher attempt still in
            # flight on this order outranks a marker from a previous one (the
            # same precedence FIX 21 established for presence).
            if not self._sidecar_pending(phase.id):
                marker_text = self._read_blocked_marker(phase.id)
                if marker_text:
                    # PD-014: a prior generation's paid-budget marker must
                    # not trap a run after the dispatcher independently sees
                    # a verified owner amendment.  Ask the dispatcher's
                    # read-mostly gate to refresh that witness; ordinary
                    # reissues still leave the marker in force.
                    try:
                        from . import dispatcher as _dispatcher
                        rearmed, why = _dispatcher.should_dispatch(
                            self.run_dir, phase.id,
                            order_file=(self.run_dir / "working" / "work-orders"
                                        / f"{phase.id}.json"))
                    except Exception:  # noqa: BLE001 -- a park stays fail-closed
                        rearmed, why = False, ""
                    if rearmed and why == "approved input revision changed":
                        continue
                    return "dispatch_blocked", last_present, last_verify_notes, marker_text
            now = time.time()
            remaining = deadline - now
            if not announced_half and remaining < budget_seconds / 2:
                announced_half = True
                with self._state_lock:
                    # PD-018b: waiting on a step is internal work. The client
                    # hears nothing until a step finishes or a pause is real;
                    # the full line goes to the event log and the relay.
                    self.report.event(
                        "report.internal",
                        f"Still waiting on {phase.id} ({phase.owning_role}). "
                        f"About {int(remaining/60)} minutes before I flag it.")
                    # PRES-052: active progress before final output.
                    self._relay_emit("progress",
                                     f"Still waiting on {phase.id} "
                                     f"({phase.owning_role}) — about "
                                     f"{int(remaining/60)} minutes before it is flagged.",
                                     stage=phase.id)
            if now - last_cp >= checkpoint_every:
                last_cp = now
                self._checkpoint(phase.id, status=PHASE_STATUS_RUNNING,
                                 waiting_for=list(phase.produces_artifact),
                                 waited_seconds=int(now - started_at))
                # F11: the checkpoint cadence is also the dispatcher-liveness
                # cadence. A phase with a 90-minute budget can easily outlive
                # the dispatcher that was servicing it when the wait began, so
                # checking only at entry would still strand the rest of it.
                self._respawn_dispatcher_if_dead(phase.id)
            time.sleep(15)
        return "timeout", last_present, last_verify_notes, ""

    # -- FIX 29 (W05 + W07): the human executor kind -------------------------
    #
    # A declared human executor is a REAL executor kind now. Before this fix the
    # engine dispatched every unknown executor kind to _run_agent_phase's
    # work-order loop, which for a human phase meant the engine "assigned" the
    # owner decision to the LLM dispatcher — the exact forged-approval vector
    # Fix 32 closed for skip records. P-STYLE-PICK (order 4.86, kind human) is
    # the owner gateway stage: the engine itself delivers the pick request, then
    # waits for the owner's choice file, then proves the choice authentic.
    #
    # Contract (the full _run_human_phase):
    #
    #   1. DELIVER: on first entry (no pick-request record on the phase yet) the
    #      engine sends the owner a pick request through the SAME reporter
    #      transport every client message already uses (Reporter.to_requester —
    #      the request text carries the three variants from the samples
    #      manifest). The delivered record is stamped on the phase checkpoint
    #      (pick_request_sent_at) so a --resume NEVER re-spams the owner's chat.
    #      If the phase is re-entered with the request already stamped and not
    #      yet timed out, delivery is skipped and the wait continues.
    #   2. WAIT: poll working/copy/style_preview_choice.json on the standard
    #      15 s engine cadence until the phase budget expires (budget 45 via
    #      PHASE_BUDGET_MINUTES — the owner-response polling cadence the
    #      manifest declares as heartbeat_minutes 45).
    #   3. PROVE: a choice file alone is never proof (the live E2E forged
    #      "e2e-test-002"). The choice must carry owner_approved:true, a
    #      chosen_variant that exists in the samples manifest, AND an
    #      owner_msg_id that approvals.verify() — the single Fix 32 oracle —
    #      resolves to a REAL owner-authored message. Any failure shape
    #      (missing id, unresolvable id, UNDETERMINED oracle) is DENIED and the
    #      wait continues; the run never advances on an unproven pick.
    #   4. TIMEOUT: the configurable default (style-pick-timeout-minutes,
    #      env PRESENTATION_STYLE_PICK_TIMEOUT_MINUTES) is the phase's own
    #      budget. When the wait times out the engine auto-picks variant 1
    #      (manifest order) ONLY when the client's own intake opted in
    #      (intake.style_pick_auto: true) — a recorded opt-in, never inferred.
    #      Without the opt-in the phase BLOCKS (park and notify — an owner
    #      decision, never auto-healed).
    #
    # Return codes: EXIT_OK advances to run_phase's substance verifier (the
    # P-STYLE-PICK verifier re-measures the choice file itself); _block parks
    # the run resumably.

    _STYLE_PICK_CHOICE_REL = "working/copy/style_preview_choice.json"

    def _style_pick_timeout_minutes(self) -> float:
        """Configurable owner-response window (FIX 29). Precedence: the env
        override PRESENTATION_STYLE_PICK_TIMEOUT_MINUTES (a real number,
        refusing garbage), then the phase's own budget. Never raises."""
        raw = (os.environ.get("PRESENTATION_STYLE_PICK_TIMEOUT_MINUTES") or "").strip()
        if raw:
            try:
                v = float(raw)
                if v > 0:
                    return v
            except ValueError:
                pass
        return float(self.manifest.phase_or_none("P-STYLE-PICK").budget_minutes
                     if self.manifest.phase_or_none("P-STYLE-PICK") is not None
                     else 45)

    def _read_style_choice(self) -> Optional[Dict[str, Any]]:
        """Read + parse working/copy/style_preview_choice.json. Returns the
        parsed dict, or None when absent/unparseable (parse failure is NOT a
        valid choice — never trusted, never raised)."""
        p = self.run_dir / self._STYLE_PICK_CHOICE_REL
        if not p.is_file():
            return None
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        return obj if isinstance(obj, dict) else None

    def _style_choice_authentic(self, choice: Dict[str, Any],
                                offered_variants: List[str]) -> Tuple[bool, str]:
        """The pick-proof gate. owner_approved:true + a chosen_variant that
        exists in the offered set + an owner_msg_id the Fix 32 oracle resolves
        to a real owner-authored message. Undetermined DENIES (fail-closed,
        same contract as every consumer of presentation_job.approvals).
        Returns (ok, denial_reason)."""
        if choice.get("owner_approved") is not True:
            return False, ("style choice carries owner_approved != true — "
                           "presence of a file is never an owner decision")
        picked = str(choice.get("chosen_variant") or "").strip()
        if not picked:
            return False, "style choice records no chosen_variant"
        if offered_variants and picked not in offered_variants:
            return False, (f"chosen_variant {picked!r} is not one of the "
                           f"offered variants {offered_variants}")
        owner_msg_id = str(choice.get("owner_msg_id") or "").strip()
        if not owner_msg_id:
            return False, ("style choice has NO owner_msg_id — a pick without a "
                           "resolvable owner message id is a forged approval "
                           "(AF-FORGED-APPROVAL)")
        approval = {
            "gate": "P-STYLE-PICK",
            "approved_by": str(choice.get("approved_by") or "owner"),
            "owner_msg_id": owner_msg_id,
            "reason": str(choice.get("reason") or
                          f"owner style pick: variant {picked}"),
            "granted_at": str(choice.get("granted_at") or choice.get("picked_at")
                              or utcnow()),
        }
        try:
            from . import approvals as _approvals
            _approvals.verify_with_gate_text(approval, self.run_dir)
        except Exception as exc:  # ApprovalError or oracle transport — DENIED either way
            return False, (f"style choice owner_msg_id {owner_msg_id!r} failed "
                           f"authenticity verification: {exc}")
        return True, ""

    def _style_pick_offered_variants(self) -> List[str]:
        """The variant ids the owner was offered, in manifest order, from the
        samples manifest P-STYLE-PREVIEW produced. Empty list when the samples
        manifest is absent/unreadable (the chosen_variant check then skips the
        membership test — the substance verifier still enforces the file's
        own shape)."""
        p = self.run_dir / "working" / "style-preview" / "style_samples_manifest.json"
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        variants = obj.get("variants") if isinstance(obj, dict) else None
        if not isinstance(variants, list):
            return []
        return [str(v).strip() for v in variants if str(v).strip()]

    def _style_pick_intake_auto(self) -> bool:
        """True ONLY when the client's own intake record opted in
        (intake.style_pick_auto: true). A missing or falsy field is NEVER an
        opt-in — auto-picking for a silent client is the forgery this fix
        exists to prevent."""
        try:
            from .defers import load_intake
            intake = load_intake(self.run_dir)
        except Exception:
            return False
        auto = intake.get("style_pick_auto",
                          (intake.get("pre_presentation_capture") or {})
                          .get("STYLE_PICK_AUTO")
                          if isinstance(intake.get("pre_presentation_capture"), dict)
                          else None)
        return auto is True

    def _style_pick_write_auto_choice(self, variants: List[str]) -> str:
        """The timeout auto-pick: write the choice file on the owner's behalf
        with auto_pick provenance (intake.style_pick_auto:true recorded the
        standing consent) and a reason that says so — never an owner_msg_id,
        which would forge one."""
        picked = variants[0] if variants else "A"
        choice = {
            "owner_approved": True,
            "chosen_variant": picked,
            "auto_pick": True,
            "auto_pick_basis": "intake.style_pick_auto:true (recorded client "
                               "opt-in; the owner-response wait timed out)",
            "picked_at": utcnow(),
            "reason": "variant 1 auto-picked after the owner-response timeout "
                      "under a recorded intake.style_pick_auto opt-in",
        }
        p = self.run_dir / self._STYLE_PICK_CHOICE_REL
        try:
            import tempfile
            dest_dir = p.parent
            dest_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(dest_dir))
            os.write(fd, json.dumps(choice, indent=2).encode("utf-8"))
            os.close(fd)
            os.replace(tmp, str(p))
        except OSError as exc:
            return f"auto-pick could not write {self._STYLE_PICK_CHOICE_REL}: {exc}"
        self.report.event(
            "phase.style_pick.auto_pick",
            f"{self.state.get('current_phase') or 'P-STYLE-PICK'}: "
            "intake.style_pick_auto opt-in honored — variant "
            f"{picked} auto-picked after the owner-response timeout.")
        return ""


    def _run_human_phase(self, phase: Phase) -> int:
        """FIX 29: the human executor contract (see the block comment above
        _STYLE_PICK_CHOICE_REL for the full design). Deliver the pick request
        once, wait for an AUTHENTIC choice file (owner_msg_id proven through
        the Fix 32 oracle), and on timeout auto-pick variant 1 only under a
        recorded intake.style_pick_auto opt-in — otherwise park resumable
        (an owner decision is never auto-healed)."""
        ps = self._phase_state(phase.id)
        variants = self._style_pick_offered_variants()
        choice = self._read_style_choice()

        # Re-entry fast path: a choice already on disk from an earlier attempt.
        # Prove it before trusting it (presence is never proof).
        if choice is not None:
            ok, denial = self._style_choice_authentic(choice, variants)
            if ok:
                # FIX 29: stamp the proven pick on the phase record here too —
                # the re-entry path (the choice landed while the run was parked,
                # and --resume re-enters this phase) must attest the SAME
                # owner_pick record the live-wait path stamps below, or a
                # resumed attestation carries no record of WHICH variant the
                # owner picked and under which message id.
                with self._state_lock:
                    self._checkpoint(
                        phase.id,
                        owner_pick={k: choice.get(k) for k in
                                    ("chosen_variant", "owner_msg_id")},
                        picked_at=utcnow())
                self.report.event(
                    "phase.style_pick.choice_received",
                    f"{phase.id}: owner choice verified — variant "
                    f"{choice.get('chosen_variant')} (owner_msg_id verified).")
                return EXIT_OK
            self.report.event(
                "phase.style_pick.choice_rejected",
                f"{phase.id}: choice file present but DENIED — {denial}. "
                "Waiting for a verifiable owner pick.")
            choice = None

        if self.dry_run:
            print(f"DRY-RUN {phase.id}: human executor — pick request would be "
                  f"delivered to the requester; waiting on "
                  f"{self._STYLE_PICK_CHOICE_REL}", flush=True)
            return EXIT_OK

        # 1. DELIVER (once per run: stamped on the phase record so --resume
        #    never re-spams the owner's chat for the same outstanding request).
        with self._state_lock:
            already_sent = bool(ps.get("pick_request_sent_at"))
        if not already_sent:
            # PD-042: the pick request carries what the client needs to answer
            # it -- each variant's own one-sentence style description from the
            # spec, and where that variant's three samples are. The phase id
            # line the old message carried is gone (PD-018b's rule: no phase id
            # ever reaches the client).
            pick_msgs = _style_pick_messages(self.run_dir)
            if not pick_msgs:
                reason = (
                    f"{phase.id}: {STYLE_PICK_UNDELIVERED_LINE} — the samples "
                    f"manifest at {SAMPLES_MANIFEST_REL} records no sample path "
                    "and the style spec records no directive, so a pick request "
                    "would be unanswerable. Parked instead of asking.")
                self.report.event("phase.style_pick.samples_missing", reason)
                return self._block(phase, reason)
            if not _style_pick_samples_were_sent(self.run_dir):
                # The reporter's transport is a JSON text payload; it cannot
                # carry an image. The addendum's fallback branch is in force:
                # one message per variant, each naming the variant's own
                # description and its three file paths -- never letters alone.
                self.report.event(
                    "phase.style_pick.transport_text_only",
                    f"{phase.id}: {STYLE_PICK_TRANSPORT_LINE} — the reporter "
                    "transport carries text; each variant message names its "
                    "description and its three sample paths instead.")
            # Delivered as kind="ack", deliberately: "progress" is the one kind
            # _throttle_decision may suppress (PROGRESS_MIN_INTERVAL_MINUTES), and
            # a pick request that the throttle eats is an owner never asked — the
            # run then times out and parks with no request EVER delivered. "ack"
            # (the "Got it, building your presentation" class) bypasses the
            # throttle unconditionally, so the ask is always on the wire exactly
            # once per run (the pick_request_sent_at stamp guards re-entry).
            for msg in pick_msgs:
                self.report.to_requester("ack", msg)
            self._relay_emit("waiting_configuration",
                             f"{phase.id} waiting on configuration — style pick "
                             f"requested ({len(variants) or len(pick_msgs)} "
                             "variants). Deck renders only after the owner pick.",
                             stage=phase.id)
            self._checkpoint(phase.id, pick_request_sent_at=utcnow())
            self.report.event(
                "phase.style_pick.request_delivered",
                f"{phase.id}: pick request delivered to the requester "
                f"({len(variants) or len(pick_msgs)} variants, "
                f"{len(pick_msgs)} message(s); waiting on "
                f"{self._STYLE_PICK_CHOICE_REL} with a verified owner_msg_id).")

        # 2. WAIT + PROVE on the standard 15 s cadence.
        timeout_minutes = self._style_pick_timeout_minutes()
        deadline = time.time() + timeout_minutes * 60
        checkpoint_every = max(60, phase.heartbeat_interval_minutes * 60 // 4)
        last_cp = time.time()
        started_at = time.time()
        while time.time() < deadline:
            choice = self._read_style_choice()
            if choice is not None:
                ok, denial = self._style_choice_authentic(choice, variants)
                if ok:
                    with self._state_lock:
                        self._checkpoint(
                            phase.id,
                            owner_pick={k: choice.get(k) for k in
                                        ("chosen_variant", "owner_msg_id")},
                            picked_at=utcnow())
                    self.report.event(
                        "phase.style_pick.choice_received",
                        f"{phase.id}: owner choice verified — variant "
                        f"{choice.get('chosen_variant')} (owner_msg_id verified "
                        f"through the approvals oracle).")
                    return EXIT_OK
                # DENIED — keep waiting (the owner may rewrite the file with a
                # real id); the denial is loud, never silent.
                self.report.event(
                    "phase.style_pick.choice_rejected",
                    f"{phase.id}: choice file DENIED — {denial}. "
                    "Continuing to wait for a verifiable owner pick.")
            now = time.time()
            if now - last_cp >= checkpoint_every:
                last_cp = now
                self._checkpoint(phase.id, status=PHASE_STATUS_RUNNING,
                                 waiting_for=[self._STYLE_PICK_CHOICE_REL],
                                 waited_seconds=int(now - started_at))
            time.sleep(15)

        # 3. TIMEOUT: auto-pick ONLY under the recorded opt-in.
        if self._style_pick_intake_auto():
            err = self._style_pick_write_auto_choice(variants)
            if not err:
                self.report.event(
                    "phase.style_pick.auto_pick",
                    f"{phase.id}: intake.style_pick_auto opt-in honored — "
                    f"variant {variants[0] if variants else 'A'} auto-picked "
                    "after the owner-response timeout.")
                return EXIT_OK
            return self._block(phase, err)
        reason = (
            f"{phase.id}: the owner style pick timed out after "
            f"{timeout_minutes:.0f} minutes with no verifiable owner choice. "
            "The full deck must NOT render until the owner picks A/B/C via "
            "their OWN gateway — this is an owner decision "
            f"(record intake.style_pick_auto:true to allow a timeout auto-pick "
            "of variant 1)."
        )
        self.report.event("phase.style_pick.timeout", reason)
        return self._block(phase, reason, client_text=STYLE_PICK_TIMEOUT_SENTENCE)

    def _pause_for_person(self, phase: Phase, pause: Dict[str, Any]) -> int:
        """PD-048b: record ONE phase as WAITING on a person and let the run go
        on. Returns EXIT_OK so neither run() nor the ready queue counts it as
        a failed unit.

        What this deliberately does NOT do: run the substance verifier, enter
        the heal ladder, quarantine, or call _block. All four are the failure
        loop this unit removes -- the receipt is honest, it simply is not
        execution evidence YET. The client is told in plain words (no phase
        id, no AF- code, no "artifact check failed"); the operator console
        keeps the full detail. Descendants are held by the ready predicate;
        an independent sibling is unaffected."""
        with self._state_lock:
            self._checkpoint(phase.id, status=PHASE_STATUS_WAITING,
                             waiting_reason=pause["waiting_for"],
                             waiting_on="person",
                             waiting_status=pause["status"],
                             waiting_receipts=list(pause["receipts"]),
                             waiting_since=utcnow())
            self._clear_blocked_marker(phase.id)
            self.report.event(
                "phase.waiting_on_person",
                f"{phase.id} is waiting on a person "
                f"({pause['status']}; receipts: {', '.join(pause['receipts'])}) "
                "-- recorded waiting, not failed; independent phases keep running")
            self.report.to_requester("waiting", pause["waiting_for"])
        print(f"WAITING {phase.id}: a person still has to finish the delegated "
              f"install ({pause['status']}). Nothing is lost; a resume picks "
              "it up once the install receipt is complete.", flush=True)
        return EXIT_OK

    def _pause_run_for_person(self) -> Optional[int]:
        """PD-048b: the run has drained with at least one phase WAITING on a
        person. Park it ONCE as a pause and never call close(): close() would
        mint a process certificate and then fail the delivery gates over the
        missing page installs -- reporting a wait as a failure.

        The park record carries the full phase detail for the operator and
        watchdog (which flags it PARKED-FOR-HUMAN, exactly right). The client
        was already told in plain words per phase by _pause_for_person. A
        resume re-admits the waiting phase (_READMITTABLE_PHASE_STATUSES) and
        finishes it the moment the receipt is complete. Returns
        EXIT_GATE_BLOCKED (the department's resumable-park code) or None when
        nothing is waiting."""
        waiting = [ps for ps in (self.state.get("phases") or [])
                   if ps.get("status") == PHASE_STATUS_WAITING]
        if not waiting:
            return None
        phase_ids = [str(ps.get("id")) for ps in waiting]
        with self._state_lock:
            self.state["terminal"] = "BLOCKED"
            self.state["blocked"] = {
                "phase": phase_ids[0],
                "reason": (f"{len(phase_ids)} page install(s) waiting on a "
                           f"person: {', '.join(phase_ids)} -- the install "
                           "plan is written and a resume finishes this the "
                           "moment the install receipt is complete"),
                "at": utcnow(),
                "kind": "waiting_on_person",
                "phases": phase_ids,
            }
            self.state["waiting_for_person"] = [
                {"phase": ps.get("id"), "reason": ps.get("waiting_reason"),
                 "since": ps.get("waiting_since"),
                 "receipts": list(ps.get("waiting_receipts") or [])}
                for ps in waiting]
            self.store.save(self.state)
            self.report.event(
                "run.waiting_on_person",
                f"run paused: {len(phase_ids)} page install(s) waiting on a "
                f"person ({', '.join(phase_ids)}) -- not a failure, resumable")
        print("\n" + "=" * 72, file=sys.stderr)
        print(f"PAUSED -- waiting on a person at {', '.join(phase_ids)}", file=sys.stderr)
        print("  This is a pause, not a failure. Nothing is lost.", file=sys.stderr)
        print("\n  continue with:", file=sys.stderr)
        print(f"    python3 {ENTRY_COMMAND} --resume --run-dir {self.run_dir}",
              file=sys.stderr)
        print("=" * 72 + "\n", file=sys.stderr)
        return EXIT_GATE_BLOCKED

    def _fail_unit(self, phase: Phase, reason: str) -> int:
        """FIX 9a (MASTER Part 8 Fix 9): quarantine ONE unit, park nothing.

        Replaces the old unit-level _block() park for execution failures.
        The failing phase's record becomes status='quarantined' (the QC FIX 9
        enum value) with its failure reason; terminal is NEVER set here and
        state["blocked"] is never written here, so the dispatcher keeps
        running every still-runnable wave and run() parks the run exactly
        ONCE at the end with the failed_units ledger row naming this unit.
        Resume treats a quarantined unit exactly like a blocked one: it is
        not 'done', so the next run re-enters it.

        FIX 10: OWNER-DECISION failures are the exception — they classify to
        FAILURE_OWNER_DECISION (waiver / owner-skip-approval / gate decline
        vocabulary) and route to _block() instead: park and notify, never
        auto-heal, never quarantine a decision only the client can make."""
        if _first_check_reason(reason).startswith(OPERATOR_REVIEW_PREFIX):
            # PD-206b: the checker's first reason says a PERSON must look before
            # this can pass. That is the operator's message to carry, never the
            # client's -- and the raw verdict (AF- codes, phase ids) must not
            # reach the client at all. Park exactly as a substance failure parks,
            # so the existing resume path re-admits it and the check runs again.
            return self._park_operator_review(phase, reason)
        if heal.classify_failure(reason) == heal.FAILURE_OWNER_DECISION:
            with self._state_lock:
                heal._ledger(self, phase=phase.id, rung=None, attempt=0,
                             failure_class=heal.FAILURE_OWNER_DECISION,
                             reason=reason, route_change=False,
                             outcome="park_and_notify")
            return self._block(phase, reason)
        with self._state_lock:
            self._checkpoint(phase.id, status=PHASE_STATUS_QUARANTINED,
                             quarantined_reason=reason, quarantined_at=utcnow())
            # F9 (2026-09-06): a quarantine is the END of the Engine's dealings
            # with this attempt, so the dispatcher's park marker must not
            # outlive it. Two reasons, both load-bearing:
            #   * re-dispatch: dispatcher.should_dispatch already re-arms on the
            #     phase's own state.json status change (quarantined is a change),
            #     so a later --resume re-dispatches regardless -- but a marker
            #     still sitting there would make the NEXT _await_agent_artifact
            #     react to a stale park on its very first tick and quarantine
            #     again without ever waiting;
            #   * honesty: the marker exists to make `ls working/work-orders/`
            #     tell an operator what needs attention. One left behind for a
            #     unit already recorded in the failed-units ledger is noise.
            self._clear_blocked_marker(phase.id)
            self.report.event(
                "phase.quarantined",
                f"{phase.id}: unit quarantined (run continues past it): {reason}")
            if self.board:
                # Option B, same mint-on-demand contract as the old _block
                # path: a unit that never reached its own progress report
                # still gets its child card, closed 'blocked' with the reason
                # (the CC board's own status vocabulary has no quarantine).
                title, description = self._child_card_meta(phase)
                self.board.child_report(phase.id, title, description,
                                        "blocked", reason)
        print("\n" + "=" * 72, file=sys.stderr)
        print(f"QUARANTINED UNIT {phase.id}", file=sys.stderr)
        print(f"  reason   : {reason}", file=sys.stderr)
        print(f"  owner    : {phase.owning_role}", file=sys.stderr)
        print(f"  expected : {', '.join(phase.produces_artifact) or '(none declared)'}",
              file=sys.stderr)
        print("  note     : the run continues — this unit is recorded in the "
              "failed-units ledger at the end", file=sys.stderr)
        print("=" * 72 + "\n", file=sys.stderr)
        return EXIT_GATE_BLOCKED

    def _block(self, phase: Phase, reason: str,
               client_text: str = "") -> int:
        """Park resumable. Never die, never restart from scratch (decision #5).

        FIX 9a: this is now the OPERATOR/GATE park only (intake gate, missing
        executor wiring). Unit-level execution failures go through _fail_unit
        (status='quarantined', run continues) instead of parking the whole
        run mid-flight.

        PD-042: `client_text` lets a caller whose park has a SPECIFIC, client-
        answerable need (the style pick: reply A, B or C) send its own one
        sentence instead of the generic pause sentence. It is still client
        copy the caller is responsible for: no phase id, no AF- code. Empty
        means the generic park sentence stays."""
        # Count banked artifacts BEFORE checkpointing, so the current
        # phase is still "done" when we look for done phases.
        with self._state_lock:
            banked, lost = [], []
            for ps_ in self.state.get("phases", []):
                if ps_.get("status") != PHASE_STATUS_DONE:
                    continue
                for a in (ps_.get("artifacts") or []):
                    ok, _why = validate_artifact(self.run_dir, a, self.manifest,
                                                 recorded_sha=(ps_.get("sha256") or {}).get(a))
                    (banked if ok else lost).append(a)
            self._checkpoint(phase.id, status=PHASE_STATUS_BLOCKED, blocked_reason=reason)
            self.state["terminal"] = "BLOCKED"
            self.state["blocked"] = {"phase": phase.id, "reason": reason, "at": utcnow()}
            self.store.save(self.state)
            if self.board:
                self.board.mark_blocked(phase.id, reason)
                # Option B: a gate failure on a phase that never reached its own
                # progress report (the success-path child_report call above) still
                # needs a child card -- child_report mints one on demand (idempotent,
                # same as the success path) and closes it 'blocked' with the reason.
                title, description = self._child_card_meta(phase)
                self.board.child_report(phase.id, title, description, "blocked", reason)
            # PD-018b: the raw reason (phase id, AF- code, path) never reaches
            # the client; the plain need comes from the park record. PD-042: a
            # caller with a specific client-answerable need passes its own
            # sentence. The banked/lost accounting stays on the operator
            # console below.
            self.report.to_requester(
                "blocked",
                client_text or
                f"Your presentation is paused. {_client_need_line(self.state)} "
                "Everything you sent is saved.",
                phase_id=phase.id, reason=reason)
        print("\n" + "=" * 72, file=sys.stderr)
        print(f"BLOCKED at {phase.id}", file=sys.stderr)
        print(f"  reason   : {reason}", file=sys.stderr)
        print(f"  owner    : {phase.owning_role}", file=sys.stderr)
        print(f"  expected : {', '.join(phase.produces_artifact) or '(none declared)'}",
              file=sys.stderr)
        print(f"  banked   : {len(banked)} artifact(s) — reused on resume, not regenerated",
              file=sys.stderr)
        if lost:
            print(f"  lost     : {len(lost)} artifact(s) — will be rebuilt on resume",
                  file=sys.stderr)
        print("\n  continue with:", file=sys.stderr)
        print(f"    python3 {ENTRY_COMMAND} --resume --run-dir {self.run_dir}",
              file=sys.stderr)
        print("=" * 72 + "\n", file=sys.stderr)
        return EXIT_GATE_BLOCKED

    def _park_operator_review(self, phase: Phase, reason: str) -> int:
        """PD-206b: an operator review is an OPERATOR message, not a client alarm.

        A failed step check whose FIRST reason begins `OPERATOR-REVIEW:` means
        the slides are waiting on a person's verdict (PD-206a), not on anything
        the client did wrong. Before this, such a reason classified as
        owner_decision and went through `_block`, which sent the client the raw
        checker verdict -- AF- codes, phase ids and paths included. Here instead:

          * the client gets ONE plain sentence per phase (no phase id, no file
            path, no checker code), sent once per phase and once per run even
            across resumes (`operator_review_notified` on the phase record);
          * the operator gets the full reason on the board event the engine
            already posts for a blocked phase (`mark_blocked` + the child card
            closed "blocked"). RD-05 found no other operator transport reachable
            from this file, so with no board at all the event
            `report.operator_review_needed` is recorded in the job state and
            `BLOCKED-FOLLOWUP: no operator channel` is reported;
          * the phase is parked BLOCKED with the checker's own reason, exactly
            as `_block` parks a substance failure -- `blocked_reason` keeps the
            verdict prefix and the newest heal event is the verifier's own, so
            `readmit_retryable_phases` re-admits it on the next resume and the
            check RUNS AGAIN once the verdict file exists. Nothing is skipped,
            softened or bypassed.
        """
        with self._state_lock:
            ps = self._phase_state(phase.id)
            already_notified = bool(ps.get("operator_review_notified"))
            self._checkpoint(phase.id, status=PHASE_STATUS_BLOCKED,
                             blocked_reason=reason,
                             operator_review_notified=True)
            self.state["terminal"] = "BLOCKED"
            self.state["blocked"] = {"phase": phase.id, "reason": reason,
                                     "at": utcnow()}
            self.store.save(self.state)
            self.report.event("report.operator_review_needed", reason)
            if self.board:
                self.board.mark_blocked(phase.id, reason)
                title, description = self._child_card_meta(phase)
                self.board.child_report(phase.id, title, description, "blocked", reason)
            else:
                print("BLOCKED-FOLLOWUP: no operator channel", file=sys.stderr)
            if not already_notified:
                # force=True: a once-per-phase sentence must not be swallowed by
                # the progress throttle -- the phase's own start message may have
                # stamped that window seconds ago (PD-206b, acceptance A1).
                self.report.to_requester(
                    "progress", OPERATOR_REVIEW_CLIENT_SENTENCE,
                    phase_id=phase.id, force=True)
        print("\n" + "=" * 72, file=sys.stderr)
        print(f"OPERATOR REVIEW at {phase.id}", file=sys.stderr)
        print(f"  reason   : {reason}", file=sys.stderr)
        print(f"  owner    : {phase.owning_role}", file=sys.stderr)
        print("  the step stays parked; --resume re-admits it and the check "
              "runs again once the human verdict file exists", file=sys.stderr)
        print("=" * 72 + "\n", file=sys.stderr)
        return EXIT_GATE_BLOCKED

    # -- PRES-036: the durable ready queue ---------------------------------
    def _ancestors_of(self, pid: str, dep_dag: Dict[str, List[str]]) -> set:
        """Every phase pid transitively DEPENDS on, via the artifact DAG
        reversed to prerequisite shape (dep_dag[consumer] = [prerequisites]).
        Computed on the small phase graph, memoized per call site."""
        seen: set = set()
        stack = [pid]
        while stack:
            cur = stack.pop()
            for dep in dep_dag.get(cur, ()):
                if dep not in seen:
                    seen.add(dep)
                    stack.append(dep)
        seen.discard(pid)
        return seen

    def _prereq_dag(self) -> Dict[str, List[str]]:
        """Consumer -> [prerequisite phase ids] over the SAME artifact edges
        the plan builder uses (execution_plan.load_phase_dag adjacency is
        producer -> [dependents]; this is its transpose). Built from the
        pinned manifest path so scheduler and plan never disagree."""
        try:
            from .execution_plan import load_phase_dag
            fwd = load_phase_dag(self.manifest.path)
        except Exception as exc:  # noqa: BLE001 — a DAG failure here is reported, never a crash
            self.report.event(
                "warn", f"ready queue: prerequisite graph unavailable ({exc!r}); "
                        "treating every phase as its own ready set")
            return {}
        # Reverse it: prerequisites[consumer] = [producers it waits on].
        prereq: Dict[str, List[str]] = {pid: [] for pid in fwd}
        for producer, dependents in fwd.items():
            for consumer in dependents:
                if producer not in prereq.setdefault(consumer, []):
                    prereq[consumer].append(producer)
        return prereq

    def _ready_queue_tick(self, phases: List[Phase], dag_fwd: Dict[str, List[str]],
                          memo: Dict[str, int]) -> Dict[str, Any]:
        """ONE short nonblocking claim scan over the durable ready queue.

        Returns {"ready": [Phase...], "waiting": [(pid, blocking_pid)...],
        "running": [pid...], "queued": n, "done": n, "blocked_descendants": n}
        -- NEVER sleeps, NEVER touches transport, never mutates phase state
        beyond reading it. The ready predicate (TODO.md step 2): every
        transitive prerequisite is DONE; an ancestor still pending/running
        holds the descendant QUEUED; an ancestor in a terminal-bad status
        parks the descendant in waiting_dependencies with the edge named --
        the descendant never runs and never makes a transport call.

        Priority (TODO.md step 3): longest critical path first, then manifest
        order (age/stability tie-break) -- fair sharing falls out of the
        persistent pool draining whichever phase is ready, not of any per-job
        quota (one run = one job here; fairness ACROSS jobs is the
        dispatcher's scan-root scheduler, dispatcher.py _ScanRootScheduler).
        """
        prereq = self._prereq_dag()
        ready: List[Phase] = []
        waiting: List[Tuple[str, Optional[str]]] = []
        running: List[str] = []
        done_n = 0
        for p in phases:
            ps = self._phase_state(p.id)
            status = ps.get("status")
            if status == PHASE_STATUS_DONE:
                done_n += 1
                continue
            if status in (PHASE_STATUS_RUNNING, PHASE_STATUS_QUARANTINED,
                          PHASE_STATUS_FAILED, PHASE_STATUS_BLOCKED,
                          PHASE_STATUS_DEFERRED, PHASE_STATUS_OBSOLETE,
                          # PD-048b: a person-wait is NOT re-admitted inside
                          # this invocation -- without this it would fall
                          # through to the pending branch and be re-run on
                          # every tick (the failure loop, moved). Descendants
                          # below still see it as not-passed and wait.
                          PHASE_STATUS_WAITING):
                if status == PHASE_STATUS_RUNNING:
                    running.append(p.id)
                continue
            # status is pending (or absent): evaluate the prerequisite set.
            blocking: Optional[str] = None
            for anc in sorted(self._ancestors_of(p.id, prereq)):
                if anc == p.id:
                    continue
                anc_status = self._phase_state(anc).get("status")
                if _phase_terminal_bad(anc_status):
                    blocking = anc
                    break
                if anc_status != PHASE_STATUS_DONE and anc_status != PHASE_STATUS_DEFERRED:
                    # Still in flight (pending/running) -- prerequisite not
                    # yet passed; keep waiting, no transport call.
                    blocking = anc
                    break
            if blocking is None:
                ready.append(p)
            else:
                waiting.append((p.id, blocking))
        ready.sort(key=lambda p: (-_critical_path_len(p.id, dag_fwd, memo), p.order, p.id))
        return {"ready": ready, "waiting": waiting, "running": running,
                "queued": len(ready), "done": done_n}

    def _observed_stage_seconds(self) -> Dict[str, float]:
        """Read back this run's own stage-timings phase_exit rows -- the raw
        material for the observed-critical-path ETA (TODO.md step 4)."""
        out: Dict[str, float] = {}
        try:
            tf = self._telemetry_dir() / "stage-timings.jsonl"
            if tf.exists():
                with tf.open("r", encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if row.get("event") != "phase_exit":
                            continue
                        pid = row.get("phase_id")
                        if pid:
                            out[pid] = out.get(pid, 0.0) + float(row.get("duration_s") or 0.0)
        except OSError:
            pass
        return out

    def _write_ready_queue_state(self, waiting: List[Tuple[str, Optional[str]]],
                                 running: List[str], queued: int, done_n: int,
                                 total: int) -> None:
        """The durable queue report (TODO.md step 4): queued vs running
        counts, last real progress (heartbeat + slowest current phase) and an
        ETA derived from the OBSERVED critical path -- the measured duration
        of the longest remaining dependent chain, never a guess off the plan.

        Best-effort and bounded: written under the state lock, never raised."""
        try:
            observed = self._observed_stage_seconds()
            # Longest remaining chain by OBSERVED durations (0s for phases
            # that have not run yet -- they contribute their measured peers'
            # median, else zero, never a made-up constant presented as data).
            measured = [v for v in observed.values() if v > 0]
            median = sorted(measured)[len(measured) // 2] if measured else 0.0
            remaining_ids = set()
            for ps in self.state.get("phases", []):
                if ps.get("status") not in (PHASE_STATUS_DONE, PHASE_STATUS_DEFERRED):
                    remaining_ids.add(ps.get("id"))
            # ETA walks the critical chain of NOT-YET-DONE phases using
            # observed durations where they exist, the peers' median duration
            # for phases that have never run, and zero only when the run has
            # no measurement at all. Labeled honestly in the payload as an
            # observed-critical-path ESTIMATE (eta_basis), never a promise.
            eta_s = 0.0
            prereq = self._prereq_dag()
            # The recursion needs the FORWARD adjacency; build it once from
            # the prerequisite graph (prerequisite -> [consumers]).
            fwd: Dict[str, List[str]] = {}
            for consumer, prods in prereq.items():
                for pr in prods:
                    fwd.setdefault(pr, []).append(consumer)

            def _chain(node: str, visiting: set) -> float:
                if node in visiting or node not in remaining_ids:
                    return 0.0
                visiting = visiting | {node}
                dur = observed.get(node)
                if dur is None:
                    dur = median
                return dur + max((_chain(c, visiting) for c in fwd.get(node, ())), default=0.0)

            eta_s = max((_chain(p, set()) for p in sorted(remaining_ids)), default=0.0)
            hb = self.state.get("heartbeat") or {}
            payload = {
                "queued": queued,
                "running": len(running),
                "running_ids": sorted(running),
                "done": done_n,
                "total": total,
                "waiting_dependencies": [
                    {"phase": pid, "blocked_by": by} for pid, by in waiting],
                "last_progress_at": hb.get("last_checkpoint_at") or hb.get("phase_started_at"),
                "current_phase": hb.get("current_phase"),
                "eta_basis": "observed_critical_path",
                "eta_seconds": round(eta_s, 1),
                "eta_measured_phases": sum(1 for p in remaining_ids if p in observed),
                "updated_at": utcnow(),
            }
            # ITEM 15: planned vs target vs current width for the phase
            # pool, with the binding constraint named -- the run record's
            # answer to "why is it running at N".
            _rq_swarm = getattr(self, "_rq_swarm", None)
            if _rq_swarm is not None:
                payload["swarm"] = {
                    "planned_width": _rq_swarm.get("planned_width"),
                    "target_width": _rq_swarm.get("target_width"),
                    "current_width": len(running),
                    "binding_constraint": _rq_swarm.get("binding_constraint"),
                    "binding_value": _rq_swarm.get("binding_value"),
                    "shortfall": bool(_rq_swarm.get("shortfall")),
                    "caps": _rq_swarm.get("caps"),
                }
            with self._state_lock:
                self.state["ready_queue"] = payload
                self.store.save(self.state)
        except Exception as exc:  # noqa: BLE001 — reporting must never break scheduling
            self.report.event("warn", f"ready-queue report failed: {exc!r}")

    def _swarm_width_decision(self, plan: dict) -> Optional[dict]:
        """ITEM 15 (swarm FORCING): the ready queue's width as a DECISION.

        The plan width for the phase pool is the run mode's operator
        ceiling (Item 15's formula: as wide as the hard caps allow),
        bounded by capacity.py's reserve-adjusted `available` for the run
        (a positive int; the UNBOUNDED sentinel contributes no term) and
        by the text-class hardware budget when hardware_budget holds a
        MEASURED snapshot (its live memory-pressure verdict included; an
        UNMEASURED snapshot contributes no term, per that module's own
        doctrine that an absence is never evidence for a lower width).
        Returns None when the controller is unavailable or faults, in
        which case the caller keeps the pre-Item-15 width verbatim."""
        if _width_controller is None:
            return None
        try:
            hw_budget = None
            try:
                from . import hardware_budget as _hb
                snap = _hb.cached_snapshot()
                if str(snap.get("status")) == "MEASURED":
                    hw_budget = _hb.budget_for_class("text", snap)
            except Exception:  # noqa: BLE001 -- unmeasured: no term
                hw_budget = None
            mode = _width_controller.active_mode()
            ceiling = _width_controller.mode_operator_ceiling(mode)
            return _width_controller.decide_width(
                ceiling if ceiling is not None else 1,
                mode=mode, mode_ceiling=ceiling,
                capacity_available=plan.get("available"),
                hardware_budget=hw_budget,
                work_class="text")
        except Exception:  # noqa: BLE001 -- a controller fault never breaks scheduling
            return None

    def _run_ready_queue(self, phases: List[Phase], plan: dict) -> List[Tuple[str, int]]:
        """PRES-036 step 1: the durable ready queue + persistent supervised
        pool. Replaces the wave-join loop as the DEFAULT scheduler.

        Every admission cycle:
          * _ready_queue_tick (short, nonblocking) re-derives the ready set;
          * admitted members run on the PERSISTENT pool -- the pool is never
            joined per wave, so one hung member cannot head-of-line block
            later-ready work (SPEC.md PRES-036 check 1);
          * waves remain the per-phase REPORTING group (`wave=` from the
            pinned plan) -- stage telemetry/grouping unchanged;
          * one QC reserve slot is honored while the pool is saturated;
          * state["ready_queue"] carries queued/running counts, last real
            progress and the observed-critical-path ETA.

        Containment mirrors FIX 9b: a member crash is folded into its rc,
        every sibling's rc is still collected, and the run parks ONCE at the
        end (the caller's failed_rcs handling is unchanged).
        """
        dag_fwd = self._prereq_dag()  # producer -> [dependents] adjacency
        memo: Dict[str, int] = {}
        available = plan.get("available")
        if not isinstance(available, int) or isinstance(available, bool):
            # UNBOUNDED (a real measurement): width is bounded by ready work,
            # never by the sentinel literal (same contract as the wave loop).
            available = 8
        # ITEM 15 (swarm FORCING): the pool width is a width-controller
        # TARGET, reached and held by the persistent pool below (finished
        # members are reaped every cycle and their slots refill from the
        # ready set, so a member that dies mid-phase is replaced by the
        # next admission, never by a narrower pool). An UNBOUNDED capacity
        # no longer collapses to the hard-coded 8 above: the target is the
        # mode operator ceiling, bounded by the measured capacity when
        # there is one and by the hardware budget's live verdict. The
        # `available = 8` fallback survives ONLY for when the controller
        # itself is unavailable. The decision is recorded on the run
        # record (state["ready_queue"]["swarm"], via
        # _write_ready_queue_state) and on the event stream; a hard cap
        # below the plan is a named swarm.shortfall event.
        self._rq_swarm = self._swarm_width_decision(plan)
        if self._rq_swarm is not None:
            available = max(1, int(self._rq_swarm["target_width"]))
            self.report.event(
                "swarm.width",
                f"ready queue width target {available} "
                f"(planned {self._rq_swarm['planned_width']}, bound by "
                f"{self._rq_swarm['binding_constraint']}="
                f"{self._rq_swarm['binding_value']})")
            if self._rq_swarm.get("shortfall") and _width_controller is not None:
                self.report.event(
                    "swarm.shortfall",
                    _width_controller.shortfall_reason(self._rq_swarm))
        total = len(phases)
        failed_rcs: List[Tuple[str, int]] = []
        wave_of = {}
        for wno, wave in enumerate(plan.get("waves") or [], 1):
            for pid in wave:
                wave_of[pid] = wno
        pending = {p.id: p for p in phases}
        by_id = pending
        in_flight: Dict[Any, Phase] = {}

        def _width() -> int:
            return max(1, available)

        with ThreadPoolExecutor(max_workers=_width()) as pool:
            while True:
                if _shutdown_requested():
                    break
                tick = self._ready_queue_tick(list(by_id.values()), dag_fwd, memo)
                # Reap finished futures first (frees slots before admitting).
                for fut in [f for f in list(in_flight) if f.done()]:
                    ph = in_flight.pop(fut)
                    try:
                        rc = fut.result()
                    except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                        rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                    if rc != EXIT_OK:
                        failed_rcs.append((ph.id, rc))
                # Parked-blocked descendants: record + skip, never transport.
                for pid, blocked_by in tick["waiting"]:
                    ps = self._phase_state(pid)
                    if ps.get("status") == PHASE_STATUS_PENDING and blocked_by \
                            and _phase_terminal_bad(self._phase_state(blocked_by).get("status")):
                        # Not admitted, never re-queued for transport this run.
                        self.report.event(
                            "phase.waiting_dependency",
                            f"{pid} waits on {blocked_by} "
                            f"({self._phase_state(blocked_by).get('status')}) -- not admitted")
                # Admit from the ready set while slots exist. While the pool
                # is saturated, hold exactly ONE slot for a QC phase if any
                # ready phase is QC (the QC reserve, TODO.md step 3): the
                # reserve is the LAST slot only -- when the pool has free
                # slots the reserve costs nothing and QC runs like anyone
                # else.
                running_ids = {ph.id for ph in in_flight.values()}
                qc_in_ready = [p for p in tick["ready"] if p.id in _READY_QUEUE_QC_PHASE_IDS]
                for p in tick["ready"]:
                    if len(in_flight) >= _width():
                        break
                    is_qc = p.id in _READY_QUEUE_QC_PHASE_IDS
                    if not is_qc and qc_in_ready and \
                            len(in_flight) == _width() - 1:
                        # Last slot while saturated: reserve it for QC.
                        continue
                    in_flight[pool.submit(
                        self.run_phase_timed, p, wave=wave_of.get(p.id, 0))] = p
                # Durable report every cycle (cheap: json + one save).
                self._write_ready_queue_state(
                    tick["waiting"],
                    sorted({ph.id for ph in in_flight.values()}),
                    queued=len([p for p in tick["ready"] if p.id not in
                                {q.id for q in in_flight.values()}]),
                    done_n=tick["done"], total=total)
                if not in_flight:
                    # Nothing running and nothing admissible: the run has
                    # drained, or every survivor waits on a failed ancestor.
                    break
                # Short nonblocking wait: the next claim scan re-evaluates
                # readiness the MOMENT any member finishes, not on a wave
                # boundary. FIRST_COMPLETED returns instantly on completion
                # with no CPU burn (the dispatcher's own interval is 10s).
                if in_flight:
                    _fut_wait(set(in_flight), timeout=1.0,
                              return_when=FIRST_COMPLETED)
        # with-block exit JOINED the pool: every in-flight member is done.
        for fut, ph in in_flight.items():
            try:
                rc = fut.result()
            except BaseException as exc:  # noqa: BLE001
                rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
            if rc != EXIT_OK:
                failed_rcs.append((ph.id, rc))
        return failed_rcs

    # -- the loop ---------------------------------------------------------
    def _refuse_undeclared_fanout_widths(self, phases: List[Phase]) -> None:
        """FIX-PLAN Item 16 (plan-time half): refuse to plan a run whose plan
        carries a fanout phase with no declared workers width.

        The condition is B23's substrate, Phase.workers_declared: the phase's
        manifest entry carries a `fanout` dict but no usable `workers` key.
        Its fan-out would run at the fallback width of 1, a serial pocket
        inside a parallel pipeline, with the declaration nowhere on record.
        Item 11 made the condition loud (Manifest.load warnings, sync_check
        W2 advisory, the run record); Item 16 makes it a refusal here and a
        drift failure at the gate (sync_check W2 as a drift class).

        Only the phases THIS run will execute are judged: the caller passes
        the selected, applicability-filtered, non-deferred plan set, so a
        phase routed around or deferred out of this run is not planned and
        cannot refuse it. Raises UndeclaredFanoutWidthError naming every
        offending phase."""
        undeclared = [p for p in phases
                      if p.fanout is not None and not p.workers_declared]
        if not undeclared:
            return
        names = ", ".join(p.id for p in undeclared)
        raise UndeclaredFanoutWidthError(
            f"undeclared fanout width: fanout phase(s) {names} declare no "
            f"workers in PIPELINE-MANIFEST.json, so the fan-out width would "
            f"fall back to 1 (serial). FIX-PLAN Item 16: declare workers on "
            f"each fanout phase (the phase's own fanout batch_width, or an "
            f"explicit 1 for a deliberately serial phase) before planning a "
            f"run over it. Plan refused; no phase has run.")

    def run(self, only: Optional[str] = None, until: Optional[str] = None) -> int:
        # PD-906: one key per RUN, minted once and persisted in state.json so
        # every phase, retry and resume of this run can be keyed by it. It is
        # read back (never re-minted) on resume, and it is never logged or
        # printed. This sits BESIDE the per-phase front-door nonce below --
        # the nonce is per-phase/per-invocation and stays exactly as it was.
        with self._state_lock:
            ensure_run_key(self.state, self.store)

        # U024 — sacred-structure warn check, once at engine start-up.
        # DELIBERATELY NON-BLOCKING: a structure drift is a signal to a human,
        # not grounds to refuse a client's job. A missing pin file is likewise
        # reported and stepped over, never treated as a failure.
        # NOTE: persona.resolve_for_phase() is already wired in _run_phase();
        # this adds ONLY the start-up check, so there is exactly one resolution
        # call per phase.
        try:
            warn = persona.structure_warn_check()
        except Exception as exc:  # never let a warn-only check break a run
            self.report.event("warn", f"sacred-structure check failed to run: {exc}")
        else:
            if warn.get("mismatched"):
                self.report.event(
                    "warn", f"sacred-structure mismatch: {warn['mismatched']}")
            elif not warn.get("pin_file_found"):
                self.report.event(
                    "warn", "sacred-structure pin file not found — skipping structure check")

        phases = self.manifest.phases
        if only:
            phases = [self.manifest.phase(only)]
        elif until:
            stop = self.manifest.phase(until)
            phases = [p for p in phases if p.order <= stop.order]

        # fix/run-slides: route converter_path phases (P-CONVERTER) around any
        # deck whose confirmed creation_mode is not a content-conversion mode.
        # PD-TEST-010 / PD-TEST-011 (2026-09-15): the SAME routing decision for
        # the four SIGNATURE-PRESENTATION-ONLY stages (_SP_ONLY_PHASE_IDS).
        # They were previously gated only in the DISPLAY layer
        # (_client_visible_phases), so the walk still dispatched P-SP-INTAKE
        # onto a webinar deck and the dispatcher's retry ceiling blocked the
        # whole run on a phase that never applied to it. Selection is the
        # correct place to gate applicability (the same place, and the same
        # fail-open-on-unknown posture, as the converter route): a phase keeps
        # its executor and verifier for every deck it DOES apply to.
        phases = self._phases_applicable_to_this_deck(phases, only=only)
        # DESIGN-OPUS.md §4.2 — defers_unless gating. A phase whose gate evaluates
        # false is DEFERRED for this run: never surfaced, never attested, but
        # recorded with a skip_attestation so the attestation chain stays complete
        # and downstream phases never fail on a missing optional phase.
        # Intake answers come from state["intake"] (the record passed to --new);
        # falls back to working/copy/intake.json written by deck-intake-driver.py.
        intake = self.state.get("intake")
        if not isinstance(intake, dict):
            intake = load_intake(self.run_dir)
        deferred_ids = {p.id for p in phases if phase_is_deferred(p, intake)}
        if deferred_ids:
            for p in phases:
                if p.id not in deferred_ids:
                    continue
                ps = self._phase_state(p.id)
                if ps.get("status") in (PHASE_STATUS_DONE, PHASE_STATUS_DEFERRED):
                    continue
                self._checkpoint(
                    p.id, status=PHASE_STATUS_DEFERRED,
                    deferred_reason=f"defers_unless: {p.defers_unless or ''}")
                self.report.event(
                    "phase.deferred",
                    f"{p.id} deferred — defers_unless ({p.defers_unless or ''}) "
                    "not satisfied by intake answers.")
                print(f"DEFER {p.id}: defers_unless ({p.defers_unless or ''}) "
                      "not satisfied — skipped for this run.", flush=True)
            phases = [p for p in phases if p.id not in deferred_ids]

        # FIX-PLAN Item 16: plan-time refusal. The plan set is final now
        # (selected, applicability-filtered, non-deferred); a fanout phase in
        # it with no declared workers width refuses the run here, before the
        # client ack and before any phase executes, on both the wave path
        # and the serial rollback path below.
        self._refuse_undeclared_fanout_widths(phases)

        if not self.state.get("sent", {}).get("ack"):
            # B2b: use the SAME client-visible filtering the per-phase
            # {k}/{N} messages use (_client_visible_phases), so the ack's
            # step count is never a different number than what the
            # individual "Step k of N" messages report later in this same
            # run. `phases` here already excludes any P-CONVERTER routed
            # around above; _client_visible_phases additionally excludes the
            # four SP-only phases when deck_type is positively known
            # non-signature -- fails safe to the full count otherwise.
            n = len(self._client_visible_phases(phases))
            self.report.to_requester(
                "ack",
                f"Got it. Building your presentation in {n} steps. "
                "I will tell you as each step finishes, and immediately if anything stops.")
            # PRES-052: supervised session opens at job start — the viewer is
            # live from here, not at finish.
            self._relay_session_open()

        if self.board:
            deck_slug = self.run_dir.name
            intake = self.state.get("intake") or {}
            title = intake.get("title") or f"Presentation {self.state.get('job_id', '?')[:8]}"
            description = intake.get("description") or ""
            self.board.open_card(deck_slug, title, description)

        run_started_t = time.monotonic()
        # FIX 1: wave execution behind PRESENTATION_WAVE_EXECUTION (default ON).
        # =0 selects the exact pre-fix serial loop (documented rollback). Flag ON:
        # the plan is built through the SAME build_execution_plan the department
        # CLI serves (reuse-as-is boundary) from the pinned manifest path; the
        # probe is the REAL capacity.probe() result — capacity_override.json is
        # honoured first (FIX 11: a declared max_concurrent drives the width),
        # then 9Router/OpenClaw detection, then the cap table. Only
        # phases the DAG marks independent share a wave — independence is never
        # invented here. A wave runs bounded by the measured capacity; every
        # future of a wave joins before a failure rc is returned, so a blocking
        # phase never abandons its wave-mates mid-flight.
        if _wave_execution_enabled():
            capacity_probe = _capacity.probe()
            try:
                plan = build_execution_plan(self.manifest.path, capacity_probe)
            except CapacityUnmeasured as exc:
                # Same loud refusal as execution_plan's own CLI: refuse, never
                # substitute an unmeasured width (Master-Spec file 9 AUTOFAIL).
                print(f"CAPACITY AUTOFAIL: {exc}", file=sys.stderr)
                print(json.dumps(autofail_payload(capacity_probe), indent=2),
                      file=sys.stderr)
                return EXIT_GATE_BLOCKED
            # PRES-002 step 1: persist the EXPLICIT edge graph for this run,
            # built from the same pinned manifest the plan just scheduled.
            # The runtime predecessor gate (run_phase) reads it back; a graph
            # persisted under a different manifest sha satisfies nothing.
            # Best-effort on the state SUMMARY only -- the file write failing
            # is loud, and the gate falls back to building the graph from the
            # pinned manifest directly.
            try:
                graph_payload = persist_execution_graph(
                    self.manifest.path, self.run_dir)
                with self._state_lock:
                    self.state["dependency_edges"] = {
                        "graph": graph_payload["graph"],
                        "manifest_sha256": graph_payload["manifest_sha256"],
                        "manifest_version": graph_payload.get("manifest_version"),
                        "phase_count": graph_payload.get("phase_count"),
                        "edge_count": len(graph_payload.get("edges") or []),
                        "built_at": graph_payload.get("built_at"),
                        "path": str(Path(self.run_dir) /
                                    "working/checkpoints/dependency-edges.json"),
                    }
                    self.store.save(self.state)
            except Exception as exc:  # noqa: BLE001 — persistence must never block the run
                self.report.event(
                    "warn", f"dag admission: edge-graph persistence failed ({exc!r}) "
                            "-- the runtime gate falls back to the pinned manifest")
            by_id = {p.id: p for p in phases}
            planned_ids = [pid for wave in plan["waves"] for pid in wave]
            wave_phases = [[by_id[pid] for pid in wave if pid in by_id]
                           for wave in plan["waves"]]
            # Phases the operator selected (`only`/`until`/converter routing)
            # that the plan's waves never named still run — serially, appended
            # after the waves, in manifest order. A selected phase is never
            # dropped just because a subset selection didn't intersect a wave.
            extra = [p for p in phases if p.id not in planned_ids]

            # PRES-036: the durable ready queue is the DEFAULT scheduler when
            # it is enabled -- same plan, same wave REPORTING groups, same
            # capacity ceiling, but admission is per-phase (prerequisite set
            # passes -> run now) on a persistent pool with no per-wave join.
            # =0 (or the ready queue explicitly disabled) selects the FIX-1
            # wave-join loop below, byte-for-byte, as the documented rollback.
            if _ready_queue_enabled():
                failed_rcs = self._run_ready_queue(phases, plan)
                for p in extra:
                    # Same per-unit crash guard as _run_wave (FIX 9b): an
                    # extra (selected-but-unplanned) phase that crashes
                    # records its rc instead of aborting the run.
                    try:
                        rc = self.run_phase_timed(p, wave=len(plan["waves"]) + 1)
                    except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                        rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                    if rc != EXIT_OK:
                        failed_rcs.append((p.id, rc))
                if failed_rcs:
                    return self._park_failed_units(failed_rcs)
                # PD-048b: a drained run with a person-wait is PAUSED, never
                # closed as done and never parked as a failure.
                paused_rc = self._pause_run_for_person()
                if paused_rc is not None:
                    return paused_rc
                self._emit_run_summary(run_started_t)
                if only:
                    return EXIT_OK
                return self.close()

            # FIX 9b (MASTER Part 8 Fix 9): one failing unit no longer stops the
            # run. _run_wave COLLECTS every result — all wave members are joined
            # (list(pool.map) already guarantees that) and ALL their exit codes
            # are returned, not just the first non-OK. run() records the failed
            # rcs, keeps going while anything is runnable, and parks once at the
            # end if any unit failed. Proof contract (QC.md FIX 9): a forced
            # failure in one leaf phase leaves every other phase done.
            def _run_wave(wave_no: int, members: List[Phase]) -> List[int]:
                available = plan["available"]
                if not isinstance(available, int) or isinstance(available, bool):
                    # UNBOUNDED (a real measurement): no ceiling to enforce —
                    # the width is the wave size, never the sentinel literal.
                    available = len(members)
                width = max(1, min(len(members), available))
                with ThreadPoolExecutor(max_workers=width) as pool:
                    # list() joins EVERY future before returning, so all wave
                    # members finish (telemetry included) before we look at rcs.
                    # FIX 9b containment: run_phase_timed re-raises on a member
                    # crash, and pool.map propagates the FIRST exception,
                    # discarding every wave-mate's result and ending run() while
                    # downstream waves are still runnable. Each member therefore
                    # runs inside its own try/except: a crash is contained to
                    # that unit and surfaces as its failed rc; every wave-mate's
                    # rc is still collected and every downstream wave still runs.
                    def _member_rc(m: Phase) -> int:
                        try:
                            return self.run_phase_timed(m, wave=wave_no)
                        except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                            return getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                    return list(pool.map(_member_rc, members))

            failed_rcs: List[Tuple[str, int]] = []
            # PRES-002 (TODO.md step 2): DYNAMIC READY SCHEDULER. The planned
            # waves remain the per-phase REPORTING group (`wave=` telemetry
            # unchanged), but the loop is a dynamic ready queue, never a
            # full-wave join barrier: a persistent pool admits every phase
            # whose predecessor set passes the moment it passes -- a quick
            # ancestor unlocks its descendant while an UNRELATED slow peer in
            # the same planned wave is still running -- and a member withheld
            # by the runtime predecessor gate is re-queued (its rc was
            # collected without any transport call) until its prerequisite
            # set passes or the run parks. FIX 9b containment (per-unit crash
            # guard, all rcs collected, park ONCE at the end) is unchanged.
            # PRESENTATION_READY_SCHEDULER=0 restores the FIX-1 wave-join
            # loop below byte-for-byte (documented rollback).
            if _ready_scheduler_enabled():
                available = plan["available"]
                if not isinstance(available, int) or isinstance(available, bool):
                    # UNBOUNDED (a real measurement): width is bounded by
                    # ready work, never the sentinel literal.
                    available = max(1, len(planned_ids))
                wave_of: Dict[str, int] = {}
                for wno, wave in enumerate(plan["waves"], 1):
                    for pid in wave:
                        wave_of[pid] = wno
                queue = list(wave_phases and [p for wave in wave_phases
                                              for p in wave] or [])
                in_flight: Dict[Any, Phase] = {}
                last_blocker_status: Dict[str, tuple] = {}
                with ThreadPoolExecutor(max_workers=max(1, available)) as pool:
                    while True:
                        if _shutdown_requested():
                            break
                        # Reap finished futures first (frees slots). A member
                        # the runtime gate WITHHELD (still pending with a
                        # waiting_dependency entry, rc collected without any
                        # transport call) is RE-QUEUED whenever its blocker's
                        # recorded status ADVANCED since the last withhold
                        # (pending -> running -> done/quarantined/...): the
                        # world moved and the gate must re-read it -- the
                        # moment the blocker settles the descendant is
                        # admitted again, even while an unrelated slow peer
                        # still runs. Same-status repeats are NOT re-admitted
                        # (re-running the gate every tick would spin hot for
                        # the blocker's whole budget). A blocker already
                        # terminal-bad NEVER clears this run: the withhold is
                        # final immediately (the blocking edge is recorded;
                        # the run parks once at the end).
                        requeue: List[Phase] = []
                        completed_now: set = set()
                        for fut in [f for f in list(in_flight) if f.done()]:
                            ph = in_flight.pop(fut)
                            completed_now.add(ph.id)
                            try:
                                rc = fut.result()
                            except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                                rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                            if rc == EXIT_OK:
                                # A phase that succeeds on a later admission
                                # clears any earlier withhold record -- the
                                # withhold was provisional, not final.
                                failed_rcs = [(p, r) for (p, r) in failed_rcs
                                              if p != ph.id]
                                continue
                            ps = self._phase_state(ph.id)
                            if ps.get("waiting_dependency") and \
                                    ps.get("status") == PHASE_STATUS_PENDING:
                                # EVERY withhold lands in failed_rcs NOW: it is
                                # a non-OK rc. If the member later re-runs and
                                # succeeds it is removed (above); if it never
                                # does, the post-loop refresh re-evaluates it
                                # against the settled world (runs it when the
                                # gate passes, else the final
                                # waiting_dependency record stands and the
                                # run parks once).
                                # PRES-002-R2 (QC repair): ONE entry per phase.
                                # A member re-admitted and withheld AGAIN on a
                                # later tick re-lands here; without the guard
                                # every withhold cycle appends a duplicate row,
                                # inflating failed_units with repeats of one
                                # phase and double-running it in the final
                                # refresh (which iterates failed_rcs). The
                                # FIRST withhold entry is authoritative; the
                                # refresh re-reads the phase record anyway.
                                if not any(p == ph.id for p, _r in failed_rcs):
                                    failed_rcs.append((ph.id, rc))
                                blockers = tuple(
                                    (w.get("blocked_by"),
                                     w.get("pred_status"))
                                    for w in (ps.get("waiting_dependency")
                                              or []))
                                bad = all(
                                    st in (PHASE_STATUS_QUARANTINED,
                                           PHASE_STATUS_FAILED,
                                           PHASE_STATUS_BLOCKED,
                                           PHASE_STATUS_OBSOLETE)
                                    for _pid, st in blockers)
                                if bad:
                                    continue
                                # Re-queue on a blocker-status ADVANCE since
                                # the last withhold; the first withhold always
                                # re-queues (nothing to compare against yet).
                                if blockers != last_blocker_status.get(ph.id):
                                    requeue.append(ph)
                                last_blocker_status[ph.id] = blockers
                            else:
                                failed_rcs.append((ph.id, rc))
                        if requeue:
                            queue.extend(requeue)
                        # Post-reap sweep: a member parked-withheld in a prior
                        # cycle (its own future long reaped, statuses unchanged
                        # then) whose blocker has since ADVANCED (e.g. A went
                        # running -> done while C sat parked) gets re-queued
                        # NOW -- its gate re-reads the moved world. Without
                        # this, a quick ancestor completing would never wake
                        # its parked descendant until some other future
                        # completed, deferring admission past the ancestor's
                        # own completion (the exact barrier this scheduler
                        # removes).
                        for psx in list(self.state.get("phases", [])):
                            if not isinstance(psx, dict):
                                continue
                            pid = psx.get("id")
                            wd = psx.get("waiting_dependency")
                            if not wd or psx.get("status") != \
                                    PHASE_STATUS_PENDING:
                                continue
                            if any(p.id == pid for p in in_flight.values()):
                                continue
                            cur = tuple(
                                (w.get("blocked_by"),
                                 self._phase_state(
                                     w.get("blocked_by") or "").get("status"))
                                for w in wd)
                            if cur != last_blocker_status.get(pid):
                                ph = by_id.get(pid)
                                if ph is not None:
                                    last_blocker_status[pid] = cur
                                    queue.insert(0, ph)
                                    break
                        # Admit the head of the queue while slots exist.
                        while queue and len(in_flight) < max(1, available):
                            m = queue.pop(0)
                            in_flight[pool.submit(
                                self.run_phase_timed, m,
                                wave=wave_of.get(m.id, 0))] = m
                        if not in_flight:
                            if not queue:
                                break
                            # Nothing running and nothing admissible: every
                            # survivor's blocker ended terminal-bad (the gate
                            # will never clear it this run). Record the
                            # withholds so the run parks once at the end,
                            # exactly as FIX 9b does for units.
                            for ph in queue:
                                failed_rcs.append((ph.id, EXIT_GATE_BLOCKED))
                            break
                        _fut_wait(set(in_flight), timeout=0.5,
                                  return_when=FIRST_COMPLETED)
                    # with-block exit JOINED the pool: every in-flight member
                    # is done; collect its rc.
                    for fut, ph in in_flight.items():
                        try:
                            rc = fut.result()
                        except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                            rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                        if rc != EXIT_OK:
                            failed_rcs.append((ph.id, rc))
            else:
                # FIX-1 wave-join loop (PRES-002 rollback path): every member
                # of a wave joins before the next wave starts. PRESERVED
                # byte-for-byte as the documented rollback.
                for wave_no, members in enumerate(wave_phases, 1):
                    if not members:
                        continue
                    # Per-unit results, in wave-member order. A non-OK rc from
                    # one unit (the phase quarantined itself via _fail_unit or
                    # parked via _block) is recorded — the rest of the wave
                    # already ran to completion and every DOWNSTREAM wave
                    # still runs while it is runnable.
                    for m, rc in zip(members, _run_wave(wave_no, members)):
                        if rc != EXIT_OK:
                            failed_rcs.append((m.id, rc))
            for p in extra:
                # FIX 9b containment: same per-unit crash guard as _run_wave so
                # an extra (selected-but-unplanned) phase that crashes records
                # its rc instead of aborting the run with waves still runnable.
                try:
                    rc = self.run_phase_timed(p, wave=len(plan["waves"]) + 1)
                except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                    rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                if rc != EXIT_OK:
                    failed_rcs.append((p.id, rc))
            # PRES-002: FINAL withhold refresh. A member withheld-final while
            # its blocker was mid-flight (or carrying a stale status from a
            # prior pass) gets ONE last gate evaluation now that every future
            # has settled. Three outcomes:
            #   * the gate PASSES  -> the phase is READY: run it now,
            #     synchronously (few members, and the pool is drained); a
            #     success REMOVES it from failed_rcs so the run need not park.
            #   * the gate withholds again -> the durable waiting_dependency
            #     record (and the event row) now names the blocker's FINAL
            #     status -- the exact terminal-bad edge the operator must see.
            #   * the gate raises -> keep the withhold as recorded.
            _refreshed: set = set()
            for pid, _rc in list(failed_rcs):
                if pid in _refreshed:
                    continue
                ps = self._phase_state(pid)
                if ps.get("status") != PHASE_STATUS_PENDING or \
                        not ps.get("waiting_dependency"):
                    continue
                _refreshed.add(pid)
                ph = by_id.get(pid) or self.manifest.phase_or_none(pid)
                if ph is None:
                    continue
                try:
                    rc = self._check_predecessor_success(ph)
                except Exception:  # noqa: BLE001 — a refresh must never break the park
                    continue
                if rc is None:
                    # Ready now: run it for real (same containment as _run_wave).
                    try:
                        rc = self.run_phase_timed(
                            ph, wave=len(plan["waves"]) + 1)
                    except BaseException as exc:  # noqa: BLE001 — collect, never abandon
                        rc = getattr(exc, "exit_code", EXIT_GATE_BLOCKED)
                    if rc == EXIT_OK:
                        failed_rcs = [(p, r) for (p, r) in failed_rcs
                                      if p != pid]
            if failed_rcs:
                # FIX 9b: park ONCE for the whole run, after every runnable
                # phase has been given its chance. No mid-run early exits.
                # (PRES-036: factored verbatim into _park_failed_units so the
                # ready-queue path parks identically -- same terminal, same
                # failed_units ledger, same resume banner.)
                return self._park_failed_units(failed_rcs)
        else:
            # PRESENTATION_WAVE_EXECUTION=0 rollback path: the pre-fix serial
            # loop, byte-for-byte (every phase wave=0).
            for p in phases:
                rc = self.run_phase_timed(p, wave=0)
                if rc != EXIT_OK:
                    with self._state_lock:
                        # FIX 5 (emitter): same early-exit drain as the wave fail.
                        self._flush_telemetry_cc()
                    return rc

        # PD-048b: same pause rule on the wave/rollback path -- a person-wait
        # is never closed as done and never parked as a failure.
        paused_rc = self._pause_run_for_person()
        if paused_rc is not None:
            return paused_rc

        # FIX 5: one-line run summary (total wall-clock, slowest phases).
        self._emit_run_summary(run_started_t)

        if only:
            return EXIT_OK
        return self.close()

    def _park_failed_units(self, failed_rcs: List[Tuple[str, int]]) -> int:
        """FIX 9b park, factored (PRES-036): park ONCE for the whole run,
        after every runnable phase has been given its chance. No mid-run
        early exits. Identical behavior for the wave-join path and the
        ready-queue path: drain the telemetry mirror, extend failed_units,
        set terminal=BLOCKED once, normalize any unit that died without
        recording its own terminal state, print the resume banner."""
        with self._state_lock:
            # FIX 5 (emitter): a parked run skips the run summary,
            # so drain the mirror queue before leaving.
            self._flush_telemetry_cc()
            self.state.setdefault("failed_units", []).extend(
                {"phase": pid, "rc": rc} for pid, rc in failed_rcs)
            if self.state.get("terminal") is None:
                self.state["terminal"] = "BLOCKED"
                self.state["blocked"] = {
                    "phase": failed_rcs[0][0],
                    "reason": (
                        f"{len(failed_rcs)} unit(s) failed after all runnable "
                        f"phases ran: " + ", ".join(
                            f"{pid} (rc {rc})" for pid, rc in failed_rcs)),
                    "at": utcnow(),
                    "units": [pid for pid, _ in failed_rcs],
                }
            self.store.save(self.state)
        for pid, rc in failed_rcs:
            ps = self._phase_state(pid)
            # PRES-002: a phase the runtime gate WITHHELD (still
            # pending with a waiting_dependency entry, rc collected
            # without any transport call) did not die -- it never
            # ran. It stays pending for the next run/resume; it must
            # NOT be normalized to failed here.
            if ps.get("waiting_dependency"):
                continue
            if ps.get("status") in (PHASE_STATUS_RUNNING,
                                    PHASE_STATUS_PENDING):
                # The unit parked itself below (blocked/quarantined/failed
                # status from _fail_unit); only normalize a unit that died
                # without recording its own terminal state.
                with self._state_lock:
                    self._checkpoint(
                        pid, status=PHASE_STATUS_FAILED, failed_rc=rc,
                        failed_reason=f"phase exited rc={rc} without parking")
        first_pid, first_rc = failed_rcs[0]
        print("\n" + "=" * 72, file=sys.stderr)
        print(f"PARKED at {first_pid} (+{len(failed_rcs) - 1} other failed unit(s))",
              file=sys.stderr)
        for pid, rc in failed_rcs:
            print(f"  failed unit: {pid} rc={rc}", file=sys.stderr)
        print("\n  continue with:", file=sys.stderr)
        print(f"    python3 {ENTRY_COMMAND} --resume --run-dir {self.run_dir}",
              file=sys.stderr)
        print("=" * 72 + "\n", file=sys.stderr)
        return failed_rcs[0][1]

    def _emit_run_summary(self, run_started_t: float) -> None:
        """FIX 5: emit a run-level summary -- total wall clock + slowest 3 phases.

        Reads back the run's own stage-timings rows (event=phase_exit only) so
        blocks/crashes are visible too. Best-effort, never raises.
        """
        try:
            rows = []
            tf = self._telemetry_dir() / "stage-timings.jsonl"
            if tf.exists():
                with tf.open("r", encoding="utf-8") as fh:
                    rows = [json.loads(line) for line in fh if line.strip()]
            exits = [r for r in rows if r.get("event") == "phase_exit"]
            by_phase: Dict[str, float] = {}
            for r in exits:
                pid = r.get("phase_id")
                if pid:
                    by_phase[pid] = by_phase.get(pid, 0.0) + float(r.get("duration_s") or 0.0)
            slowest = sorted(by_phase.items(), key=lambda kv: kv[1], reverse=True)[:3]
            total = time.monotonic() - run_started_t
            summary = {
                "run_id": self.run_dir.name,
                "event": "run_summary",
                "total_wall_s": round(total, 3),
                "phase_count": len(exits),
                "slowest_3": [{"phase_id": pid, "duration_s": round(d, 3)} for pid, d in slowest],
                "generated_at": utcnow(),
            }
            self._emit_stage_timing(summary)
            with self._state_lock:
                # FIX 5 (emitter): the summary is the LAST row of a run, so any
                # pending mirror rows are drained with it (best-effort).
                self._flush_telemetry_cc()
            slow_str = ", ".join(f"{pid} {d:.0f}s" for pid, d in slowest)
            print(f"RUN SUMMARY: total {total:.0f}s | phases executed: {len(exits)} | "
                  f"slowest: {slow_str}", flush=True)
        except Exception as exc:  # noqa: BLE001 telemetry must never break a run
            print(f"WARN telemetry: run summary failed: {exc}", flush=True)

    def _mint_process_certificate(self) -> dict:
        """U067 -- WORK-ITEM-05: Mint PROCESS-CERTIFICATE inside engine close().

        Imports prove-deck's cert minting logic. Checks every declared step:
        attestation record, substance_verified, client_reports start+done,
        monotonic timestamps, no gaps. Writes PROCESS-CERTIFICATE.json to
        working/checkpoints/. Records sha256 in state. Returns the cert dict.
        """
        now = utcnow()
        phases = self.state.get('phases', [])
        manifest_version = self.state.get('manifest_version', 'unknown')
        manifest_sha = self.state.get('manifest_sha256', '')[:12]

        # 1. Collect attestation records -- every phase that reached status 'done'
        attested = [p for p in phases if p.get('status') == PHASE_STATUS_DONE]
        all_phase_ids = [p.get('id') for p in phases]

        # 2. Verify no gaps
        manifest_phase_ids = [p.id for p in self.manifest.phases]
        unentered = [pid for pid in manifest_phase_ids if pid not in all_phase_ids]
        # FIX 20: an obsolete row is a phase REMOVED from the manifest at
        # repin, not a gap in this run — it must not read as incomplete and
        # brick the close gate for a job whose manifest legitimately changed.
        # PD-076: a step that is blocked, running, pending, failed or
        # quarantined is NOT a settled step. Only done, deferred (the client
        # declined that page) and obsolete (removed from the manifest at
        # repin) count, otherwise the certificate claims an integrity the run
        # does not have.
        incomplete = [p.get('id') for p in phases
                      if p.get('status') not in (PHASE_STATUS_DONE,
                                                 PHASE_STATUS_DEFERRED,
                                                 PHASE_STATUS_OBSOLETE)]

        # 3. Check substance verification
        substance_unverified = [
            p.get('id') for p in attested
            if p.get('verifier_ok') is False
            or (p.get('verifier_ok') is None and p.get('artifacts'))
        ]
        substance_verified_count = len([
            p for p in attested if p.get('verifier_ok') is True
        ])

        # 4. Check client reports
        sent = self.state.get('sent') or {}
        has_ack = bool(sent.get('ack'))
        has_done = bool(sent.get('done'))
        progress_sent = (sent.get('progress', {}).get('count', 0)
                         if isinstance(sent.get('progress'), dict) else 0)
        blocked_sent = (sent.get('blocked', {}).get('count', 0)
                        if isinstance(sent.get('blocked'), dict) else 0)

        # 5. Monotonic timestamp check — CHRONOLOGICAL order, not manifest order.
        # F48 (SMOKE-1, 2026-09-01): the previous loop compared attested_at in
        # manifest sequence, so a phase that re-ran later in wall clock but sits
        # EARLIER in the manifest (banked revalidation, driver-authored heals)
        # counted as a "violation" purely from ordering. The integrity property
        # that matters is that attestation timestamps never go backwards in TIME.
        timestamps = []
        for p in attested:
            at = p.get('attested_at')
            if at:
                timestamps.append((p.get('id'), at))
        timestamps.sort(key=lambda t: t[1] or "")
        monotonic_violations = []
        for i in range(1, len(timestamps)):
            if timestamps[i][1] < timestamps[i-1][1]:
                monotonic_violations.append(
                    f"{timestamps[i][0]} @ {timestamps[i][1]} < "
                    f"{timestamps[i-1][0]} @ {timestamps[i-1][1]}"
                )

        # 6. Gate results
        gates_state = self.state.get('gates', {})
        gate_pass_count = sum(
            1 for g in gates_state.values()
            if isinstance(g, dict) and g.get('state') in ('pass', 'waived')
        )
        gate_total = len(ALL_GATE_KEYS)
        gate_failures = [
            k for k, v in gates_state.items()
            if isinstance(v, dict) and v.get('state') not in ('pass', 'waived')
        ]
        # PD-076: `total` is the CONTRACT (every key in ALL_GATE_KEYS). A key
        # the state never recorded was never evaluated, and an unevaluated
        # gate is not a pass -- name each one that is missing.
        missing_gate_keys = [
            k for k in ALL_GATE_KEYS if not isinstance(gates_state.get(k), dict)
        ]

        # PD-201: a gate that passed only in degraded mode or through a test
        # seam is not a real pass. working/checkpoints/gate_log.jsonl is the
        # engine's own record of gate results; any row whose result is
        # degraded_pass or test_seam_used means this run's evidence is weaker
        # than the certificate would imply.
        degraded_rows: List[str] = []
        gate_log_path = self.run_dir / 'working' / 'checkpoints' / 'gate_log.jsonl'
        try:
            gate_log_lines = gate_log_path.read_text(
                encoding='utf-8', errors='replace').splitlines()
        except OSError:
            gate_log_lines = []
        for lineno, line in enumerate(gate_log_lines, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(row, dict):
                continue
            result = row.get('result')
            if result in ('degraded_pass', 'test_seam_used'):
                label = (row.get('phase_id') or row.get('gate')
                         or row.get('check') or row.get('step') or '?')
                degraded_rows.append(f'line {lineno} ({label} result={result})')

        # 7. Build the certificate
        cert = {
            'certificate_version': 1,
            'job_id': self.state.get('job_id'),
            'run_dir': str(self.run_dir),
            'minted_at': now,
            'manifest': {
                'version': manifest_version,
                'sha256': manifest_sha,
            },
            'phase_integrity': {
                'manifest_phase_count': len(manifest_phase_ids),
                'phases_attested': len(attested),
                'phases_incomplete': len(incomplete),
                'phases_unentered': len(unentered),
                'unentered_phase_ids': unentered,
                'incomplete_phase_ids': incomplete,
                'no_gaps': len(unentered) == 0,
                'all_done': len(attested) == len(manifest_phase_ids),
            },
            'substance_verification': {
                'verified_count': substance_verified_count,
                'unverified_phase_ids': substance_unverified,
                'all_verified': len(substance_unverified) == 0,
            },
            'client_reports': {
                'ack_sent': has_ack,
                'done_sent': has_done,
                'progress_messages': progress_sent,
                'blocked_messages': blocked_sent,
            },
            'timestamp_integrity': {
                'attestation_count': len(timestamps),
                'monotonic': len(monotonic_violations) == 0,
                'violations': monotonic_violations,
            },
            'gate_results': {
                'passed': gate_pass_count,
                'total': gate_total,
                'failed_gate_keys': gate_failures,
                'missing_gate_keys': missing_gate_keys,
                'degraded_or_test_seam_rows': degraded_rows,
                'all_passed': (len(gate_failures) == 0
                               and len(missing_gate_keys) == 0
                               and len(degraded_rows) == 0),
            },
            'integrity_pass': (
                len(unentered) == 0 and
                len(incomplete) == 0 and
                len(substance_unverified) == 0 and
                len(monotonic_violations) == 0 and
                len(gate_failures) == 0 and
                len(missing_gate_keys) == 0 and
                len(degraded_rows) == 0
            ),
            'integrity_fail_reasons': [],
        }

        if not cert['integrity_pass']:
            if unentered:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(unentered)} manifest phase(s) '
                    'never entered: ' + ', '.join(unentered))
            if substance_unverified:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(substance_unverified)} phase(s) '
                    'without substance verification: ' + ', '.join(substance_unverified))
            if incomplete:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(incomplete)} step(s) not done, '
                    'deferred or obsolete: ' + ', '.join(incomplete))
            if monotonic_violations:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(monotonic_violations)} timestamp '
                    'monotonicity violation(s)')
            if gate_failures:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(gate_failures)} gate(s) did not '
                    'pass and were not waived: ' + ', '.join(gate_failures))
            if missing_gate_keys:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(missing_gate_keys)} gate key(s) '
                    'never evaluated: ' + ', '.join(missing_gate_keys))
            if degraded_rows:
                cert['integrity_fail_reasons'].append(
                    f'AF-PROCESS-INTEGRITY: {len(degraded_rows)} gate-log row(s) '
                    'recorded a degraded or test-seam pass: '
                    + '; '.join(degraded_rows))

        # 8. Write to checkpoints (atomic, same pattern as state.save())
        import tempfile as _tempfile
        import os as _os
        checkpoints_dir = self.run_dir / 'working' / 'checkpoints'
        checkpoints_dir.mkdir(parents=True, exist_ok=True)
        cert_path = checkpoints_dir / 'PROCESS-CERTIFICATE.json'
        cert_json = json.dumps(cert, indent=2, ensure_ascii=False, sort_keys=True)
        fd, tmp = _tempfile.mkstemp(dir=str(checkpoints_dir),
                                    prefix='.cert-', suffix='.tmp')
        try:
            with _os.fdopen(fd, 'w', encoding='utf-8') as fh:
                fh.write(cert_json)
                fh.flush()
                _os.fsync(fh.fileno())
            _os.replace(tmp, str(cert_path))
        except Exception:
            try:
                _os.unlink(tmp)
            except OSError:
                pass
            raise

        # 9. Compute sha256 and record in state
        cert_sha = sha256_file(cert_path)
        self.state['process_certificate'] = {
            'path': str(cert_path.relative_to(self.run_dir)),
            'sha256': cert_sha,
            'minted_at': now,
            'integrity_pass': cert['integrity_pass'],
        }

        self.report.event(
            'certificate.minted',
            f'PROCESS-CERTIFICATE minted: sha256={cert_sha[:12]}, '
            f'integrity={"PASS" if cert["integrity_pass"] else "FAIL"}, '
            f'{len(attested)}/{len(manifest_phase_ids)} phases attested'
        )
        print(f'CERT: {cert_path.relative_to(self.run_dir)} '
              f'sha256={cert_sha[:12]} '
              f'integrity={"PASS" if cert["integrity_pass"] else "FAIL"}', flush=True)

        return cert

    def _run_self_audit(self) -> Tuple[bool, str, str]:
        """WORK-ITEM-16 (ANTI-DRIFT CORE): mechanical self-audit of the run
        directory, run as the FINAL step before handoff. Invokes
        self_audit.py as a subprocess against this run's deliverables; a
        non-zero exit means one or more deliverables failed verification
        (missing, undersized, or wrong file type) and handoff must be
        rejected.

        Returns (ok, reason, output) -- output is captured stdout+stderr,
        truncated to a sane length for state.json.
        """
        scripts_dir = Path(__file__).resolve().parent.parent
        self_audit_path = scripts_dir / "self_audit.py"
        argv = ["python3", str(self_audit_path), "--run-dir", str(self.run_dir)]
        try:
            r = subprocess.run(argv, cwd=str(self.run_dir), capture_output=True,
                               text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"self-audit could not run: {exc}", str(exc)[-4000:]
        output = ((r.stdout or "") + (r.stderr or ""))[-4000:]
        if r.returncode != 0:
            return False, f"self-audit exited {r.returncode}", output
        return True, "", output

    # FIX 7 (W06b-B4) -- make done reachable from the engine: close() itself
    # registers the run's deliverables and the PROCESS-CERTIFICATE on the
    # parent card, then PATCHes it to review with process_certificate_sha so
    # the board-side QC scorer has everything it needs to promote
    # review->done with NO human PATCH.
    #
    # WHY THIS LIVES HERE (not in board.py): board.py's mark_review() goes
    # through cc_board.patch_phase, which reads the certificate sha ONLY from
    # delivery/*-FINAL/PROCESS-CERTIFICATE.json (the prove-deck/runner path).
    # The ENGINE mints its own certificate at
    # working/checkpoints/PROCESS-CERTIFICATE.json (_mint_process_certificate),
    # so on engine runs the review PATCH went out with NO
    # process_certificate_sha and the CC-side registration gate (F14) held
    # every engine-owned card in review forever -- zero done, ever.
    #
    # Everything below is FAIL-SOFT by the same contract as every other board
    # advance: the board is a VIEW; a board outage, a missing token, or a
    # rejected row can never block the build (Invariant 1). Any failure falls
    # back to the pre-existing mark_review() path so the movement receipt
    # still records the attempt.
    def _board_register_close(self) -> bool:
        """Register the ten deliverables + the engine certificate on the
        parent card and PATCH it to review with process_certificate_sha.

        Returns True ONLY when the explicit review PATCH landed (HTTP 200);
        every other outcome returns False and the caller falls back to
        board.mark_review(). Never raises.
        """
        try:
            import cc_board as _cc_board
        except ImportError:
            return False
        cfg = _cc_board.board_config(os.environ)
        if cfg is None:
            return False

        # task_id: the same dual source BoardMirror uses.
        task_id = (self.state.get("board") or {}).get("task_id")
        if not task_id:
            manifest = _cc_board._read_manifest(self.run_dir)
            cc_task_id = manifest.get("cc_task_id")
            task_id = str(cc_task_id) if cc_task_id else None
        if not task_id:
            return False

        # Certificate sha: the ENGINE-minted certificate first (this is the
        # engine path), the delivery/*-FINAL runner certificate second.
        cert_sha = ((self.state.get("process_certificate") or {})
                    .get("sha256"))
        if not cert_sha:
            cert_sha = _cc_board._read_certificate_sha(self.run_dir)
        if not cert_sha:
            self.report.event(
                "board.cert_sha_missing",
                "close(): no PROCESS-CERTIFICATE sha in state or delivery/; "
                "registering deliverables but skipping the cert-bearing PATCH")
            return False

        registered = 0
        for spec in _deliverable_specs():
            dest = spec.get("standardized_dest") or ""
            if not dest:
                continue
            fpath = self.run_dir / "deliverables" / dest
            if not fpath.is_file():
                # Deliverable gated separately (workbook, webinar audio) or
                # not produced this run: registration is per-file, skip
                # silently -- the flat folder was already gate-verified by
                # curate() and the self-audit before this point.
                continue
            payload = {
                "deliverable_type": "file",
                "title": dest,
                "path": str(fpath.resolve()),
                "description": json.dumps({
                    "key": spec.get("key"),
                    "label": spec.get("label"),
                    "run_dir": str(self.run_dir),
                }, separators=(",", ":")),
            }
            url = f"{cfg['base_url']}/api/tasks/{task_id}/deliverables"
            try:
                st, body = _cc_board._request("POST", url, payload, cfg)
            except (urllib.error.URLError, OSError, ValueError) as exc:
                self.report.event(
                    "board.error",
                    f"register_deliverable {dest}: {type(exc).__name__}: {exc}")
                continue
            if 200 <= st < 300:
                registered += 1
            else:
                self.report.event(
                    "board.error",
                    f"register_deliverable {dest} non-2xx (HTTP {st}); "
                    "build continues.")

        # The cert-bearing terminal PATCH: status review + the sha the
        # no-skip done gate reads. Same endpoint cc_board.patch_phase uses
        # for cert-bearing transitions (review/done).
        patch_payload = {
            "phase_id": "TERMINAL",
            "status": "review",
            "process_certificate_sha": cert_sha,
            "note": "Engine close: deliverables registered, "
                    f"{registered} on the card; process certificate attached.",
        }
        patch_url = f"{cfg['base_url']}/api/tasks/{task_id}"
        try:
            st, body = _cc_board._request("PATCH", patch_url, patch_payload, cfg)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.report.event(
                "board.error",
                f"close review PATCH failed: {type(exc).__name__}: {exc}")
            return False
        _cc_board._record_movement(self.run_dir, {
            "phase_id": "TERMINAL", "kind": "status", "target": "review",
            "endpoint": "PATCH /api/tasks/{id}", "http_status": st,
            "ok": st == 200,
            "detail": ("OK (engine-registered, "
                       f"{registered} deliverables)" if st == 200
                       else str(body)[:300]),
        })
        if st == 200:
            self.report.event(
                "board.review_registered",
                f"parent card {task_id} -> review with "
                f"process_certificate_sha={cert_sha[:12]}... and "
                f"{registered} deliverable(s) registered")
            return True
        return False

    def _send_done_message(self, waived_count: int = 0) -> None:
        """PD-042: send the client their finished message, or send nothing.

        The message is `_compose_done_message`'s output: the ready sentence
        plus one line per verified destination. PD-313 calls the same compose
        function for its own path. When it returns "" there is no verified
        destination -- the client is NOT told "ready" and `report.done_withheld`
        records why, so the run stays visible to the delivery step instead of
        claiming a handoff nobody can point at.

        PD-313: when gates were waived at the client's own request, the
        waived-checks sentence is appended to the same message. Nothing is
        appended when no gate was waived.
        """
        msg = _compose_done_message(self.run_dir)
        if not msg:
            self.report.event(
                DONE_WITHHELD_EVENT,
                "no verified delivery destination is recorded "
                f"({DELIVERY_PLAN_REL} carries no destination with status "
                "'verified'), so no 'ready' message was sent to the client; "
                "the run is left for the delivery step.")
            return
        if waived_count > 0:
            msg = f"{msg} {waived_count} check(s) were waived at your request."
        self.report.to_requester("done", msg)

    def close(self) -> int:
        gates = Gates(self.run_dir, self.state).evaluate_all()

        # F15 — fail closed on certificate integrity. _mint_process_certificate
        # computes integrity_pass (no unentered phases, substance verified,
        # monotonic timestamps, gates passed) but nothing read it before this
        # fix: a cert minted with FAIL integrity still reached terminal DONE.
        # The gate check runs AFTER evaluate_all() so the same gate failures
        # that would fail here anyway are handled by the normal path; this
        # guard catches integrity gaps the gate list alone does not cover
        # (unentered phases, unverified substance, non-monotonic timestamps).
        def _integrity_block(cert: dict) -> int:
            reasons = cert.get('integrity_fail_reasons') or [
                'AF-PROCESS-INTEGRITY: integrity_pass=False (no specific reasons recorded)']
            lines = "\n".join(f"    - {r}" for r in reasons)
            self.state["terminal"] = "BLOCKED"
            self.state["blocked"] = {
                "phase": "CERT-INTEGRITY",
                "reason": "PROCESS-CERTIFICATE integrity_pass=False",
                "at": utcnow(),
                "gates": [r.split(':', 1)[0] for r in reasons],
            }
            self.store.save(self.state)
            # PD-018b: integrity detail is internal -- event log and the operator
            # console below only; the client gets one plain sentence.
            self.report.event(
                "report.internal",
                f"Process integrity failed — deck cannot ship: {len(reasons)} integrity violation(s)")
            self.report.to_requester("blocked", CLIENT_INTERNAL_SENTENCE)
            print("\nCANNOT CLOSE -- process certificate integrity FAILED:", file=sys.stderr)
            print(lines, file=sys.stderr)
            print("\n  Every manifest phase must have run and been substance-verified.", file=sys.stderr)
            print("\n  continue with:", file=sys.stderr)
            print(f"    python3 {ENTRY_COMMAND} --resume --run-dir {self.run_dir}", file=sys.stderr)
            return EXIT_GATE_BLOCKED

        try:
            waivers = load_waivers(self.run_dir)
            for w in waivers:
                validate_waiver(w, self.run_dir)
        except WaiverError as exc:
            self.report.event("waiver.invalid", str(exc))
            print("\nFATAL: " + str(exc), file=sys.stderr)
            print("  Valid waiver: {rule, source, client_request_quote, intake_field?, captured_at, captured_from}", file=sys.stderr)
            print("\n  Resume: python3 presentation_job.py --resume --run-dir " + str(self.run_dir), file=sys.stderr)
            return EXIT_WAIVER_INVALID
        waived = {w.get("rule") for w in waivers if w.get("rule")}
        self.state["waivers"] = waivers
        failures = []
        gate_warnings = []
        for k in ALL_GATE_KEYS:
            g = gates.get(k, {"state": "fail", "reason": "not evaluated"})
            if g.get("state") == "pass":
                continue
            if k in waived and k not in NON_WAIVABLE_GATES:
                g["state"] = "waived"
                continue
            if g.get("warn_only", False):
                gate_warnings.append({"gate": k, "reason": g.get("reason") or "failed"})
                continue
            failures.append((k, g.get("reason") or "failed"))
        # PD-313: how many checks reached DONE only because the client waived
        # them -- the finished message says so instead of claiming a clean run.
        waived_n = sum(1 for k in ALL_GATE_KEYS
                       if (gates.get(k) or {}).get("state") == "waived")
        if gate_warnings:
            self.state["gate_warnings"] = gate_warnings
            print(f"{len(gate_warnings)} gate(s) in warn-mode did not pass -- see state.json gate_warnings", file=sys.stderr)
        self.store.save(self.state)
        if failures:
            failed_keys = [k for k, _ in failures]
            regated = heal.rung4_regate(self, failed_keys)
            failures = [(k, r.get("reason") or "failed") for k, r in regated.items()
                        if r.get("state") != "pass"]
            if not failures:
                # All failed gates passed on re-evaluation.
                # WORK-ITEM-05: Mint certificate BEFORE terminal transition.
                cert = self._mint_process_certificate()
                if not cert.get('integrity_pass', False):
                    return _integrity_block(cert)
                # WORK-ITEM-13: assemble flat deliverables/ folder.
                try:
                    _curate.curate(self.run_dir)
                except _curate.CurateAlreadyRan:
                    # F50/FIX 106 (SMOKE-1): the regate path re-enters the same
                    # curation the main close path already ran — curate refuses a
                    # second pass by design (duplicate-file safety), and a prior
                    # curation with the full deliverable set present IS the
                    # close-time end state. Treat it as success (mirrors the main
                    # path's catch below) so close() stays idempotent: close
                    # called twice returns success both times instead of crashing
                    # the re-gate branch on CurateAlreadyRan.
                    pass
                except _curate.AFBundleIncomplete as exc:
                    self.state["terminal"] = "BLOCKED"
                    self.state["blocked"] = {
                        "phase": "CURATION",
                        "reason": str(exc),
                        "at": utcnow(),
                        "missing_keys": exc.missing_keys,
                    }
                    self.store.save(self.state)
                    # PD-018b: technical text to the event log, plain sentence
                    # to the client (see CLIENT_INTERNAL_SENTENCE).
                    self.report.event(
                        "report.internal",
                        f"Curation failed — {len(exc.missing_keys)} deliverable(s) missing: {exc}")
                    self.report.to_requester("blocked", CLIENT_INTERNAL_SENTENCE)
                    print(f"\nCANNOT CLOSE — curation failed:\n{exc}", file=sys.stderr)
                    return EXIT_GATE_BLOCKED
                # WORK-ITEM-16: self-audit runs as the FINAL step before
                # handoff -- after curation succeeds, before terminal=DONE.
                # A non-zero exit REJECTS the handoff.
                audit_ok, audit_reason, audit_output = self._run_self_audit()
                if not audit_ok:
                    self.state["terminal"] = "BLOCKED"
                    self.state["blocked"] = {
                        "phase": "SELF-AUDIT",
                        "reason": audit_reason,
                        "at": utcnow(),
                        "output": audit_output,
                    }
                    self.store.save(self.state)
                    # PD-018b: technical text to the event log, plain sentence
                    # to the client (see CLIENT_INTERNAL_SENTENCE).
                    self.report.event(
                        "report.internal",
                        f"Self-audit failed before handoff — {audit_reason}")
                    self.report.to_requester("blocked", CLIENT_INTERNAL_SENTENCE)
                    print(f"\nCANNOT CLOSE — self-audit failed:\n{audit_output}", file=sys.stderr)
                    return EXIT_GATE_BLOCKED
                if not self._board_register_close():
                    if self.board:
                        self.board.mark_review()
                self.state["terminal"] = "DONE"
                self.state["completed_at"] = utcnow()
                self.store.save(self.state)
                # PD-042: the finished message says WHERE the deck is, from the
                # verified delivery record. No verified destination -> nothing
                # is sent and the withholding is logged (PD-313 reuses this).
                self._send_done_message(waived_count=waived_n)
                print("DONE — all gates passed after re-evaluation.", flush=True)
                return EXIT_OK
            self.state["terminal"] = "BLOCKED"
            # Symmetric with _block: write state["blocked"] here too, so a gate-failure
            # park is recorded exactly like a phase-failure park and diagnose.py has one
            # primary source to read (U017). "phase" is the sentinel "CLOSE" because no
            # single manifest phase owns a gate.
            self.state["blocked"] = {
                "phase": "CLOSE",
                "reason": f"{len(failures)} gate(s) did not pass: " +
                          ", ".join(k for k, _ in failures),
                "at": utcnow(),
                "gates": [k for k, _ in failures],
            }
            self.store.save(self.state)
            lines = "\n".join(f"    - {k}: {r}" for k, r in failures)
            print("\nCANNOT CLOSE -- fail-closed gates did not pass:\n" + lines, file=sys.stderr)
            print("\n  A gate can only be skipped with a recorded client waiver. See waivers.json.", file=sys.stderr)
            print("\n  continue with:", file=sys.stderr)
            print(f"    python3 {ENTRY_COMMAND} --resume --run-dir {self.run_dir}", file=sys.stderr)
            return EXIT_GATE_BLOCKED
        # WORK-ITEM-05: Mint certificate BEFORE terminal DONE transition.
        cert = self._mint_process_certificate()
        if not cert.get('integrity_pass', False):
            return _integrity_block(cert)
        # WORK-ITEM-13: assemble flat deliverables/ folder.
        try:
            _curate.curate(self.run_dir)
        except _curate.CurateAlreadyRan:
            # F50 (SMOKE-1, 2026-09-01): close() re-runs curate on EVERY invocation,
            # and curate refuses a second pass by design (duplicate-file safety). A
            # prior curation with the full deliverable set present IS the close-time
            # end state — the fix is to treat it as success, not crash close().
            # Re-verified below by the self-audit (flat folder audit) either way.
            pass
        except _curate.AFBundleIncomplete as exc:
            self.state["terminal"] = "BLOCKED"
            self.state["blocked"] = {
                "phase": "CURATION",
                "reason": str(exc),
                "at": utcnow(),
                "missing_keys": exc.missing_keys,
            }
            self.store.save(self.state)
            # PD-018b: technical text to the event log, plain sentence to the
            # client (see CLIENT_INTERNAL_SENTENCE).
            self.report.event(
                "report.internal",
                f"Curation failed — {len(exc.missing_keys)} deliverable(s) missing: {exc}")
            self.report.to_requester("blocked", CLIENT_INTERNAL_SENTENCE)
            print(f"\nCANNOT CLOSE — curation failed:\n{exc}", file=sys.stderr)
            return EXIT_GATE_BLOCKED
        # WORK-ITEM-16: self-audit runs as the FINAL step before handoff --
        # after curation succeeds, before terminal=DONE. A non-zero exit
        # REJECTS the handoff.
        audit_ok, audit_reason, audit_output = self._run_self_audit()
        if not audit_ok:
            self.state["terminal"] = "BLOCKED"
            self.state["blocked"] = {
                "phase": "SELF-AUDIT",
                "reason": audit_reason,
                "at": utcnow(),
                "output": audit_output,
            }
            self.store.save(self.state)
            # PD-018b: technical text to the event log, plain sentence to the
            # client (see CLIENT_INTERNAL_SENTENCE).
            self.report.event(
                "report.internal",
                f"Self-audit failed before handoff — {audit_reason}")
            self.report.to_requester("blocked", CLIENT_INTERNAL_SENTENCE)
            print(f"\nCANNOT CLOSE — self-audit failed:\n{audit_output}", file=sys.stderr)
            return EXIT_GATE_BLOCKED
        if not self._board_register_close():
            if self.board:
                self.board.mark_review()
        self.state["terminal"] = "DONE"
        self.state["completed_at"] = utcnow()
        self.store.save(self.state)
        # PD-313: the normal close (every gate passed first time) tells the
        # client the deck is ready, exactly like the re-gated close above. The
        # same PD-042 compose function decides the text; no verified
        # destination -> nothing is sent and the withholding is logged.
        self._send_done_message(waived_count=waived_n)
        print("DONE -- all gates passed.", flush=True)
        return EXIT_OK


# ---------------------------------------------------------------------------
# Watchdog. Stall detection is SEPARATE from error detection: a hung tool call
# throws nothing, so error handling never fires (decision #5e).
# ---------------------------------------------------------------------------
