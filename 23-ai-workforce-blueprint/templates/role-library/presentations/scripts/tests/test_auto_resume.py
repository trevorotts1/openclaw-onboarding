"""F1 -- the intake poller asks the restart decider about a parked run.

A box updated in place can still hold the old engine, and there the poller's
BLOCKED branch asks `presentation_job.auto_resume` before it restarts anything.
The decider itself is removed from this checkout, and its own tests with it.

EVERY LEG IS OFFLINE. The shipped walk-loop body runs against a scratch runs
root with `python3` stubbed.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent  # .../presentations/scripts
POLL_SCRIPT = _SCRIPTS_DIR / "presentation-intake-poll.sh"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


#: The measured tail failure: nine of these passed on the very next resume.
TRANSIENT_REASON = "script executor failed after 3 attempts"

#: A verifier substance failure -- a judgement, not a blip.


def _stamp(when: datetime) -> str:
    """The same shape `state.utcnow()` writes (tz-aware ISO, seconds)."""
    return when.astimezone().isoformat(timespec="seconds")


@pytest.fixture(autouse=True)
def _no_rollback_no_transport(monkeypatch, tmp_path):
    """Every leg runs with the rollback OFF and no notify transport, unless
    the leg itself sets one. Inheriting an operator's env into a test is how a
    suite passes on one box and fails on another."""
    monkeypatch.delenv("PRESENTATION_AUTO_RESUME", raising=False)
    monkeypatch.delenv("PRESENTATION_NOTIFY_CMD", raising=False)
    monkeypatch.delenv("PRESENTATION_MANIFEST", raising=False)
    # PRES-019 QC4: the known-plan recovery path reads the resource profile
    # (the ask-once store). A test must never read the OPERATOR's live
    # profile -- on the operator box that profile has ollama-cloud locked,
    # which would flip every plan-park leg to KNOWN-PLAN -- so both profile
    # store envs are pointed at an empty per-test directory. A leg that
    # wants a KNOWN-PLAN state writes its own profile there.
    cfg = tmp_path / "profile-store"
    cfg.mkdir(exist_ok=True)
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(cfg))
    monkeypatch.setenv("PRESENTATION_CAPACITY_CONFIG_DIR", str(cfg))


# ===========================================================================
# 9. THE POLLER. Extract the SHIPPED walk-loop body and execute it.
#    A decider nothing calls is a decider that changes nothing.
# ===========================================================================

_WALK_RE = re.compile(
    r"while IFS= read -r run_dir;\s*do(?P<body>.*?)done\s*<\s*<\(find", re.S)
_HELPERS_RE = re.compile(
    r"# >>> POLLER-LAUNCH-VERIFY-BEGIN\n(?P<block>.*?)"
    r"# <<< POLLER-LAUNCH-VERIFY-END", re.S)

_STUB = """#!/usr/bin/env bash
REAL_PY={real_py}
_run_dir_from_argv() {
  _dir=""
  _prev=""
  for _a in "$@"; do
    if [ "$_prev" = "--run-dir" ]; then _dir="$_a"; fi
    _prev="$_a"
  done
}
if [ "$1" = "-c" ]; then
  case "$2" in
    *subprocess*) exit 0 ;;
    *) exec "$REAL_PY" "$@" ;;
  esac
fi
case " $* " in
  *" -m presentation_job.auto_resume "*)
    _run_dir_from_argv "$@"
    echo "auto-resume [STUB] rc {AUTO_RESUME_RC} for $_dir"
    exit {AUTO_RESUME_RC}
    ;;
  *" -m presentation_job.launcher "*)
    _run_dir_from_argv "$@"
    echo "launcher: dispatched (stub)"
    if [ -n "$_dir" ]; then
      mkdir -p "$_dir/working/logs"
      sleep 20 >/dev/null 2>&1 </dev/null &
      _epid=$!
      printf '%s\\n' "$_epid" > "$_dir/.engine.pid"
      printf '%s stub-engine\\n' "$_epid" > "$_dir/.job.lock"
    fi
    exit 0
    ;;
  *" -m "*) exit 0 ;;
  *) exec "$REAL_PY" "$@" ;;
esac
exit 0
"""


def _src() -> str:
    return POLL_SCRIPT.read_text(encoding="utf-8")


def _walk_body() -> str:
    m = _WALK_RE.search(_src())
    assert m, "could not find the poller's walk loop -- has its shape changed?"
    return m.group("body").rstrip("\n")


def _helpers() -> str:
    m = _HELPERS_RE.search(_src())
    assert m, "could not find the POLLER-LAUNCH-VERIFY block"
    return m.group("block").rstrip("\n")


def _make_blocked_run(runs_root: Path, name: str = "parked") -> Path:
    run_dir = runs_root / f"pres-{name}"
    (run_dir / "working" / "interview").mkdir(parents=True)
    (run_dir / "working" / "interview" / "intake_ledger.json").write_text(
        json.dumps({"status": "complete", "complete": True,
                    "requester_chat_id": "123456789",
                    "entries": {"presentation_type":
                                {"value": "from_scratch",
                                 "normalized": "from_scratch"}}}),
        encoding="utf-8")
    (run_dir / "state.json").write_text(json.dumps({
        "schema_version": 1, "job_id": "pj_parked", "terminal": "BLOCKED",
        "blocked": {"phase": "P9.6-WEBINAR-VIDEO",
                    "reason": TRANSIENT_REASON,
                    "at": _stamp(datetime.now(timezone.utc))},
    }), encoding="utf-8")
    return run_dir


def _run_walk(tmp_path: Path, runs_root: Path, *, auto_resume_rc: int,
              body: str | None = None, log_name: str = "poll.log",
              stub: bool = True) -> str:
    bindir = tmp_path / f"bin-{log_name}"
    bindir.mkdir()
    if stub:
        py = bindir / "python3"
        py.write_text(_STUB.replace("{real_py}", f'"{sys.executable}"')
                           .replace("{AUTO_RESUME_RC}", str(auto_resume_rc)),
                      encoding="utf-8")
        py.chmod(0o755)
    log_file = tmp_path / log_name
    harness = "\n".join([
        "set -uo pipefail",
        f'export PATH="{bindir}:$PATH"',
        "PROG=presentation-intake-poll.sh",
        f'LOG_FILE="{log_file}"',
        "log() {",
        '    echo "$(date \'+%Y-%m-%dT%H:%M:%S%z\') [$PROG] $*" >> "$LOG_FILE"',
        "}",
        "export PRESENTATION_LAUNCH_VERIFY_S=1",
        _helpers(),
        "read_run_mode() { :; }",
        f'RUNS_ROOT="{runs_root}"',
        f'SCRIPTS_DIR="{_SCRIPTS_DIR}"',
        f'ENGINE_ENTRY="{_SCRIPTS_DIR / "presentation_job.py"}"',
        # Any existing file: a box that still has the old engine. The shim stands in for it.
        f'LAUNCHER="{POLL_SCRIPT}"',
        'LEASE_ENABLED="0"',
        "NEW_LAUNCHES=0", "REFUSED_DISPATCH=0", "SKIPPED_RUNNING=0",
        "SKIPPED_NO_INTAKE=0", "SKIPPED_TERMINAL=0", "SKIPPED_LEASE_HELD=0",
        "SKIPPED_REFUSED_STICKY=0", "LEASE_TAKEOVERS=0", "RUN_DIRS_SEEN=0",
        'RUN_MODE=""',
        "while IFS= read -r run_dir; do",
        _walk_body() if body is None else body,
        'done < <(find "$RUNS_ROOT" -maxdepth 2 -type d -name "pres-*" '
        '-not -path "$RUNS_ROOT/_*" 2>/dev/null)',
        'log "scan complete: $NEW_LAUNCHES launched, $REFUSED_DISPATCH '
        'refused, $SKIPPED_TERMINAL terminal, $RUN_DIRS_SEEN seen"',
        "",
    ])
    result = subprocess.run(["bash", "-c", harness], capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, (
        "the harness itself failed -- a harness that aborts proves nothing.\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}")
    return log_file.read_text(encoding="utf-8")


def test_poller_resumes_a_parked_run_when_the_decider_says_yes(tmp_path):
    runs_root = tmp_path / "runs"
    _make_blocked_run(runs_root)
    log_text = _run_walk(tmp_path, runs_root, auto_resume_rc=0)
    assert "resuming parked job" in log_text, (
        "a BLOCKED run the decider AUTHORISED was still not dispatched -- "
        "this is the entire F1 defect, unchanged. Log:\n" + log_text
    )
    assert "1 launched, 0 refused, 0 terminal, 1 seen" in log_text, log_text


def test_poller_leaves_it_parked_when_the_decider_says_no(tmp_path):
    """CONTROL: the leg above must not be passing because the poller now
    dispatches every BLOCKED run unconditionally, which is the unbounded
    auto-resume this whole design exists to avoid."""
    runs_root = tmp_path / "runs"
    _make_blocked_run(runs_root)
    log_text = _run_walk(tmp_path, runs_root, auto_resume_rc=3,
                         log_name="skip.log")
    assert "resuming parked job" not in log_text, log_text
    assert "0 launched, 0 refused, 1 terminal, 1 seen" in log_text, (
        "a declined auto-resume was not counted as terminal, so the run dir "
        "left the walk unaccounted for. Log:\n" + log_text
    )


def test_poller_leaves_it_parked_on_undetermined(tmp_path):
    runs_root = tmp_path / "runs"
    _make_blocked_run(runs_root)
    log_text = _run_walk(tmp_path, runs_root, auto_resume_rc=4,
                         log_name="undet.log")
    assert "resuming parked job" not in log_text, log_text
    assert "0 launched, 0 refused, 1 terminal, 1 seen" in log_text, log_text


#: What `python3 -m presentation_job.auto_resume` does on a box that has not
#: taken the scripts refresh: the interpreter aborts with exit 1 before any of
#: this module's code runs. Byte-for-byte the message CPython prints.
_NO_MODULE_STUB = """#!/usr/bin/env bash
REAL_PY={real_py}
if [ "$1" = "-c" ]; then
  case "$2" in
    *subprocess*) exit 0 ;;
    *) exec "$REAL_PY" "$@" ;;
  esac
fi
case " $* " in
  *" -m presentation_job.auto_resume "*)
    echo "/usr/bin/python3: No module named presentation_job.auto_resume" >&2
    exit 1
    ;;
  *" -m presentation_job.launcher "*)
    echo "launcher: dispatched (stub) -- THIS MUST NOT HAPPEN"
    exit 0
    ;;
  *" -m "*) exit 0 ;;
  *) exec "$REAL_PY" "$@" ;;
esac
exit 0
"""


def test_poller_fails_closed_when_the_decider_is_missing(tmp_path):
    """A box that has not taken the scripts refresh has no auto_resume module.
    `python3 -m` then exits 1 before any decision is made, and the poller must
    behave exactly as it did before F1 -- leave the run parked. FAIL-CLOSED is
    the requirement: an unavailable decider must never mean "resume anyway"."""
    runs_root = tmp_path / "runs"
    _make_blocked_run(runs_root)
    bindir = tmp_path / "bin-nomodule"
    bindir.mkdir()
    py = bindir / "python3"
    py.write_text(_NO_MODULE_STUB.replace("{real_py}", f'"{sys.executable}"'),
                  encoding="utf-8")
    py.chmod(0o755)

    log_file = tmp_path / "nomodule.log"
    harness = "\n".join([
        "set -uo pipefail",
        f'export PATH="{bindir}:$PATH"',
        "PROG=presentation-intake-poll.sh",
        f'LOG_FILE="{log_file}"',
        "log() {",
        '    echo "$(date \'+%Y-%m-%dT%H:%M:%S%z\') [$PROG] $*" >> "$LOG_FILE"',
        "}",
        "export PRESENTATION_LAUNCH_VERIFY_S=1",
        _helpers(),
        "read_run_mode() { :; }",
        f'RUNS_ROOT="{runs_root}"',
        f'SCRIPTS_DIR="{_SCRIPTS_DIR}"',
        f'ENGINE_ENTRY="{_SCRIPTS_DIR / "presentation_job.py"}"',
        # Any existing file: a box that still has the old engine. The shim stands in for it.
        f'LAUNCHER="{POLL_SCRIPT}"',
        'LEASE_ENABLED="0"',
        "NEW_LAUNCHES=0", "REFUSED_DISPATCH=0", "SKIPPED_RUNNING=0",
        "SKIPPED_NO_INTAKE=0", "SKIPPED_TERMINAL=0", "SKIPPED_LEASE_HELD=0",
        "SKIPPED_REFUSED_STICKY=0", "LEASE_TAKEOVERS=0", "RUN_DIRS_SEEN=0",
        'RUN_MODE=""',
        "while IFS= read -r run_dir; do",
        _walk_body(),
        'done < <(find "$RUNS_ROOT" -maxdepth 2 -type d -name "pres-*" '
        '-not -path "$RUNS_ROOT/_*" 2>/dev/null)',
        'log "scan complete: $NEW_LAUNCHES launched, $REFUSED_DISPATCH '
        'refused, $SKIPPED_TERMINAL terminal, $RUN_DIRS_SEEN seen"',
        "",
    ])
    result = subprocess.run(["bash", "-c", harness], capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, (
        f"harness aborted.\nstdout: {result.stdout}\nstderr: {result.stderr}")
    log_text = log_file.read_text(encoding="utf-8")

    assert "No module named presentation_job.auto_resume" in log_text, (
        "the poller never called the decider (or swallowed its error), so "
        "this leg proves nothing about the missing-module case. Log:\n"
        + log_text
    )
    assert "THIS MUST NOT HAPPEN" not in log_text, (
        "the poller resumed a parked run even though the decider could not "
        "run -- an unavailable bound is being read as permission. Log:\n"
        + log_text
    )
    assert "0 launched, 0 refused, 1 terminal, 1 seen" in log_text, log_text


def test_prefix_terminal_branch_would_never_have_resumed(tmp_path):
    """NEGATIVE CONTROL, permanently in the suite. Revert a SCRATCH COPY of
    the walk body to the pre-F1 three-value terminal test and confirm the same
    authorised run is NOT resumed -- proving the passing leg above is F1's
    change and not an artifact of the harness."""
    runs_root = tmp_path / "runs"
    _make_blocked_run(runs_root)
    body = _walk_body()
    reverted = body.replace(
        'if [ "$TERMINAL" = "DONE" ] || [ "$TERMINAL" = "ABANDONED" ]; then',
        'if [ "$TERMINAL" = "DONE" ] || [ "$TERMINAL" = "BLOCKED" ] '
        '|| [ "$TERMINAL" = "ABANDONED" ]; then')
    assert reverted != body, (
        "could not synthesize the pre-F1 terminal test -- this control would "
        "pass vacuously"
    )
    log_text = _run_walk(tmp_path, runs_root, auto_resume_rc=0,
                         body=reverted, log_name="prefix.log")
    assert "resuming parked job" not in log_text, log_text
    assert "0 launched" in log_text and "1 terminal" in log_text, log_text


def test_the_dispatch_line_is_unchanged_and_still_the_only_one(tmp_path):
    """F1 must not become a SECOND engine dispatcher. The authorised resume
    goes through the same launcher line every other resume uses, with the same
    client run-mode passthrough."""
    src = _src()
    resume_lines = [l for l in src.splitlines()
                    if "-m presentation_job.launcher --resume" in l
                    and not l.lstrip().startswith("#")]
    assert len(resume_lines) == 1, (
        f"expected exactly one --resume dispatch line, found {len(resume_lines)}"
        f": {resume_lines}"
    )
    assert '${RUN_MODE:+--mode "$RUN_MODE"}' in resume_lines[0], resume_lines[0]


def test_a_successful_auto_resume_is_not_refunded(tmp_path):
    """CONTROL for the leg above: when the dispatch DOES leave a running
    engine, the attempt stays charged. A refund that fired on success would
    make the cap unreachable and the bound imaginary."""
    runs_root = tmp_path / "runs"
    run_dir = _make_blocked_run(runs_root)
    log_text = _run_walk(tmp_path, runs_root, auto_resume_rc=0,
                         log_name="no-refund.log")
    assert "1 launched" in log_text, log_text
    assert "refunded" not in log_text, (
        "a SUCCESSFUL auto-resume was refunded. Log:\n" + log_text
    )


def test_poll_script_is_valid_bash():
    result = subprocess.run(["bash", "-n", str(POLL_SCRIPT)],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
