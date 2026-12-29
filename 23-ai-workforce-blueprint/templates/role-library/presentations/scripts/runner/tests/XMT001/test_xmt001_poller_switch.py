"""U42 follow-up: the intake poller's new-intake branch follows the box switch.

It runs the SHIPPED walk-loop body and POLLER-LAUNCH-VERIFY helpers against a scratch
scripts dir and runs root. `python3` is a stand-in: the switch probe and the JSON probes
run the real interpreter against the scratch tree, only the dispatch steps are stubbed.
With the switch on new, a new intake is started through the runner's own door and counted
launched when the runner holds runner.lock. With the switch off, the old path runs as
before. Nothing is installed, no engine is started, no network.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
POLL_SCRIPT = SCRIPTS / "presentation-intake-poll.sh"

_WALK_RE = re.compile(
    r"while IFS= read -r run_dir;\s*do(?P<body>.*?)done\s*<\s*<\(find",
    re.S,
)
_HELPERS_RE = re.compile(
    r"# >>> POLLER-LAUNCH-VERIFY-BEGIN\n(?P<block>.*?)# <<< POLLER-LAUNCH-VERIFY-END",
    re.S,
)

_SHIM = """#!/usr/bin/env bash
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
    *subprocess*)
      _dir="$(printf '%s\\n' "$2" | sed -n "s/.*'--run-dir', *'\\([^']*\\)'.*/\\1/p" | head -n 1)"
      if [ -n "$_dir" ]; then
        mkdir -p "$_dir/working/logs"
        sleep 20 >/dev/null 2>&1 </dev/null &
        _epid=$!
        printf '%s\\n' "$_epid" > "$_dir/.engine.pid"
        printf '%s stub-engine\\n' "$_epid" > "$_dir/.job.lock"
      fi
      exit 0
      ;;
    *)
      exec "$REAL_PY" "$@"
      ;;
  esac
fi
case " $* " in
  *" -m presentation_job.launcher "*|*" -m runner.doors.openclaw start "*)
    _run_dir_from_argv "$@"
    printf '%s\\n' "$*" >> "{launcher_marker}"
    echo "launcher: New runner started (stub)"
    if [ -n "$_dir" ]; then
      mkdir -p "$_dir/working/logs"
      sleep 20 >/dev/null 2>&1 </dev/null &
      _epid=$!
      printf '%s\\n' "$_epid" > "$_dir/.engine.pid"
      printf '%s\\n' "$_epid" > "$_dir/runner.lock"
    fi
    exit 0
    ;;
  *" --new "*)
    printf '%s\\n' "$*" >> "{old_marker}"
    _run_dir_from_argv "$@"
    if [ -n "$_dir" ]; then
      mkdir -p "$_dir"
      printf '{"schema_version":1,"job_id":"pj_stub","run_dir":"%s","terminal":"","phases":[]}' "$_dir" > "$_dir/state.json"
    fi
    exit 0
    ;;
  *" -m presentation_job."*) exit 0 ;;
  *) exec "$REAL_PY" "$@" ;;
esac
exit 0
"""


def _walk_body() -> str:
    m = _WALK_RE.search(POLL_SCRIPT.read_text(encoding="utf-8"))
    assert m, "could not find the poller's walk loop"
    return m.group("body").rstrip("\n")


def _helpers() -> str:
    m = _HELPERS_RE.search(POLL_SCRIPT.read_text(encoding="utf-8"))
    assert m, "could not find the POLLER-LAUNCH-VERIFY block"
    return m.group("block").rstrip("\n")


def _rig(tmp_path: Path, *, setting: str):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    pj = scripts / "presentation_job"
    pj.mkdir()
    (pj / "__init__.py").write_text("")
    (pj / "resolve_intake.py").write_text(
        "import json, sys\n"
        "a = sys.argv[1:]\n"
        "out = a[a.index('--out') + 1]\n"
        "json.dump({'presentation_type': 'from_scratch'}, open(out, 'w'))\n"
        "sys.exit(0)\n"
    )
    (pj / "launch_plan.py").write_text("import sys\nsys.exit(0)\n")
    (pj / "launcher.py").write_text("# stand-in: intercepted by the python3 shim\n")
    (scripts / "presentation_job.py").write_text(
        "import json, pathlib, sys\n"
        "run = pathlib.Path(sys.argv[sys.argv.index('--run-dir') + 1])\n"
        "(run / 'old-engine-note.json').write_text(json.dumps(sys.argv[1:]))\n"
    )
    (scripts / "runner").mkdir()
    shutil.copy(SCRIPTS / "runner" / "engine_switch.py", scripts / "runner")
    (scripts / "runner" / "runner.py").write_text(
        "import json, pathlib, sys\n"
        "run = pathlib.Path(sys.argv[sys.argv.index('--run-dir') + 1])\n"
        "(run / 'new-runner-note.json').write_text(json.dumps(sys.argv[1:]))\n"
    )
    runs = tmp_path / "runs"
    run_dir = runs / "pres-rig-0001"
    (run_dir / "working" / "interview").mkdir(parents=True)
    (run_dir / "working" / "interview" / "intake_ledger.json").write_text(json.dumps({
        "status": "complete", "complete": True,
        "requester_chat_id": "123456789", "requester_channel": "telegram",
        "entries": {"presentation_type": {"value": "from_scratch", "normalized": "from_scratch"}},
    }), encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    shim = bindir / "python3"
    shim.write_text(_SHIM.replace("{real_py}", f'"{sys.executable}"')
                    .replace("{launcher_marker}", str(tmp_path / "launcher-called.txt"))
                    .replace("{old_marker}", str(tmp_path / "old-new-called.txt")))
    shim.chmod(0o755)
    return scripts, runs, run_dir, bindir


def _run_walk(tmp_path: Path, *, setting: str, prepare=None) -> str:
    scripts, runs, run_dir, bindir = _rig(tmp_path, setting=setting)
    if prepare is not None:
        prepare(run_dir)
    log_file = tmp_path / "poll.log"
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
        f'RUNS_ROOT="{runs}"',
        f'SCRIPTS_DIR="{scripts}"',
        f'ENGINE_ENTRY="{scripts / "presentation_job.py"}"',
        f'LAUNCHER="{scripts / "presentation_job" / "launcher.py"}"',
        'LEASE_ENABLED="0"',
        "NEW_LAUNCHES=0",
        "REFUSED_DISPATCH=0",
        "SKIPPED_RUNNING=0",
        "SKIPPED_NO_INTAKE=0",
        "SKIPPED_TERMINAL=0",
        "SKIPPED_LEASE_HELD=0",
        "SKIPPED_REFUSED_STICKY=0",
        "LEASE_TAKEOVERS=0",
        "RUN_DIRS_SEEN=0",
        'RUN_MODE=""',
        "while IFS= read -r run_dir; do",
        _walk_body(),
        'done < <(find "$RUNS_ROOT" -maxdepth 2 -type d -name "pres-*" 2>/dev/null)',
        'log "scan complete: $NEW_LAUNCHES launched, $REFUSED_DISPATCH refused, $SKIPPED_RUNNING skipped"',
        "",
    ])
    env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"}
    if setting is not None:
        env["PRESENTATION_ENGINE"] = setting
    result = subprocess.run(["bash", "-c", harness], env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, (
        f"harness failed:\nstdout: {result.stdout}\nstderr: {result.stderr}")
    return log_file.read_text(encoding="utf-8")


def test_poller_new_intake_starts_new_builder_when_switch_is_new(tmp_path):
    log_text = _run_walk(tmp_path, setting="new")
    assert "scan complete: 1 launched, 0 refused" in log_text, log_text
    assert "[new-builder] launcher: New runner started (stub)" in log_text, log_text
    assert "LAUNCHED: engine pid" in log_text and "runner.lock (new builder)" in log_text, log_text
    called = (tmp_path / "launcher-called.txt").read_text(encoding="utf-8")
    assert called.startswith("-m runner.doors.openclaw start --run-dir "), called
    assert not (tmp_path / "old-new-called.txt").exists(), "the old engine --new ran on a new switch"


def test_poller_new_intake_keeps_the_old_engine_when_switch_is_old(tmp_path):
    log_text = _run_walk(tmp_path, setting="old")
    assert "scan complete: 1 launched, 0 refused" in log_text, log_text
    assert (tmp_path / "old-new-called.txt").is_file(), "the old engine --new did not run"
    assert not (tmp_path / "launcher-called.txt").exists(), "the launcher ran with the switch set to old"


@pytest.mark.parametrize("setting", [None, "", "new", "old"])
def test_poller_resume_of_an_old_state_json_run_goes_through_the_launcher(tmp_path, setting):
    """A folder that already has the old engine's state.json is resumed through the launcher's
    --resume whatever the switch says; the poller never starts it as a new run."""
    def prepare(run_dir):
        (run_dir / "state.json").write_text(json.dumps({"job_id": "pj_old", "terminal": ""}))

    log_text = _run_walk(tmp_path, setting=setting, prepare=prepare)
    assert "scan complete: 1 launched, 0 refused" in log_text, log_text
    called = (tmp_path / "launcher-called.txt").read_text(encoding="utf-8")
    assert called.startswith("-m presentation_job.launcher --resume --run-dir "), called
    assert not (tmp_path / "old-new-called.txt").exists(), (
        "the old engine --new ran on a state.json folder")
    assert not (tmp_path / "new-runner-note.json").exists()


def test_poller_skips_a_live_new_builder_run(tmp_path):
    """A live new-builder run has RUN.json and runner.lock, not state.json: it is skipped, not started again."""
    sleeper = subprocess.Popen(["sleep", "20"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)

    def prepare(run_dir):
        (run_dir / "RUN.json").write_text(json.dumps({"run": "run-1", "state": "working"}))
        (run_dir / ".engine.pid").write_text(f"{sleeper.pid}\n")
        (run_dir / "runner.lock").write_text(f"{sleeper.pid}\n")

    try:
        log_text = _run_walk(tmp_path, setting="new", prepare=prepare)
        assert "0 launched, 0 refused, 1 skipped" in log_text, log_text
        assert not (tmp_path / "launcher-called.txt").exists(), "a live run was started a second time"
    finally:
        sleeper.terminate()


def test_poller_skips_a_live_new_builder_run_restarted_by_the_watchdog(tmp_path):
    """After the twin restarts the runner, .engine.pid still names the dead first spawn while
    runner.lock/runner.pid name the live runner: the run is skipped, not started again."""
    sleeper = subprocess.Popen(["sleep", "20"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    dead = subprocess.Popen(["true"])
    dead.wait()

    def prepare(run_dir):
        (run_dir / "RUN.json").write_text(json.dumps({"run": "run-1", "state": "working"}))
        (run_dir / ".engine.pid").write_text(f"{dead.pid}\n")
        (run_dir / "runner.lock").write_text(f"{sleeper.pid}\n")
        (run_dir / "runner.pid").write_text(f"{sleeper.pid}\n")

    try:
        log_text = _run_walk(tmp_path, setting="new", prepare=prepare)
        assert "0 launched, 0 refused, 1 skipped" in log_text, log_text
        assert not (tmp_path / "launcher-called.txt").exists(), (
            "a live new-builder run restarted by the watchdog was started a second time")
    finally:
        sleeper.terminate()


def test_verify_engine_running_accepts_live_runner_after_watchdog_restart(tmp_path):
    """verify_engine_running: a stale dead .engine.pid plus a live runner.lock/runner.pid
    is a running new-builder engine."""
    sleeper = subprocess.Popen(["sleep", "20"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    dead = subprocess.Popen(["true"])
    dead.wait()
    run_dir = tmp_path / "pres-rig-live"
    run_dir.mkdir()
    (run_dir / ".engine.pid").write_text(f"{dead.pid}\n")
    (run_dir / "runner.lock").write_text(f"{sleeper.pid}\n")
    (run_dir / "runner.pid").write_text(f"{sleeper.pid}\n")
    harness = "\n".join([
        "set -uo pipefail",
        "PROG=presentation-intake-poll.sh",
        "log() { :; }",
        "export PRESENTATION_LAUNCH_VERIFY_S=0",
        _helpers(),
        f'if verify_engine_running "{run_dir}" 0; then echo "RC=0 $VERIFY_WHY"; else echo "RC=1 $VERIFY_WHY"; fi',
    ])
    try:
        result = subprocess.run(["bash", "-c", harness], capture_output=True,
                                text=True, timeout=120,
                                env={"HOME": str(tmp_path / "home"),
                                     "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8"})
        assert result.returncode == 0, (
            f"harness failed:\nstdout: {result.stdout}\nstderr: {result.stderr}")
        assert result.stdout.startswith("RC=0 "), result.stdout
    finally:
        sleeper.terminate()
