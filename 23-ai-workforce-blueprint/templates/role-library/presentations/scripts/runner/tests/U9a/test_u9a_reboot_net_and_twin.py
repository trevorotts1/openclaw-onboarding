"""The twin's two-way check, the reboot net files, and the one-shot ensure after a reboot."""
import plistlib
import shlex
import sys
import time
from pathlib import Path

from helpers import HERE, SCRIPTS, alive, child_env, make_run, read_pid, state, stop_run_processes, wait_until
from runner import watchdog

FAKE_RUNNER = HERE / "fake_runner.py"


def test_watchdog_python_parses_as_python_39_and_template_is_xml():
    import ast
    ast.parse((SCRIPTS / "runner" / "watchdog.py").read_text(encoding="utf-8"), feature_version=(3, 9))
    text = (SCRIPTS / "presentation-runner-watchdog.plist.template").read_text(encoding="utf-8")
    assert text.startswith('<?xml version="1.0"') and "<!--" in text and "<plist" in text


def test_launchd_template_renders_every_placeholder_and_runs_every_sixty_seconds(tmp_path):
    run_dir = tmp_path / "a run with spaces"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text('{"run": "run-7"}')
    log = tmp_path / "watchdog log.txt"
    rendered = watchdog.render_launchd(run_dir, python="/usr/bin/python3", scripts_dir=SCRIPTS, log_path=log,
                                       path_value="/opt/homebrew/bin:/usr/bin:/bin")
    data = plistlib.loads(rendered.encode("utf-8"), fmt=plistlib.FMT_XML)
    assert data["Label"].startswith("com.blackceo.presentation-runner-watchdog.run-7-")
    assert data["Label"].endswith(watchdog._run_id(run_dir).rsplit("-", 1)[1])
    assert data["ProgramArguments"] == ["/usr/bin/python3", "-m", "runner.watchdog", "ensure",
                                        "--run-dir", str(run_dir)]
    assert data["WorkingDirectory"] == str(SCRIPTS)
    assert data["EnvironmentVariables"]["PATH"] == "/opt/homebrew/bin:/usr/bin:/bin"
    assert data["StartInterval"] == 60
    assert data["RunAtLoad"] is True
    assert data["StandardOutPath"] == str(log) and data["StandardErrorPath"] == str(log)
    for token in ("PYTHON_PATH", "SCRIPTS_DIR", "RUN_DIR", "RUN_ID", "LOG_PATH", "PATH_VALUE"):
        assert f"<{token}>" not in rendered and f"&lt;{token}&gt;" not in rendered


def test_the_other_reboot_nets_quote_paths_with_spaces(tmp_path):
    run_dir = tmp_path / "run with % and spaces"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text('{"run": "run with % and spaces"}')
    files = watchdog.reboot_net(run_dir, "systemd", python="/usr/bin/python3", scripts_dir=SCRIPTS)
    assert set(files) == {"presentation-runner-watchdog.service", "presentation-runner-watchdog.timer"}
    service, timer = files["presentation-runner-watchdog.service"], files["presentation-runner-watchdog.timer"]
    line = next(row for row in service.splitlines() if row.startswith("ExecStart="))
    assert shlex.split(line[len("ExecStart="):]) == ["/usr/bin/python3", "-m", "runner.watchdog", "ensure",
                                                     "--run-dir", str(run_dir).replace("%", "%%")]
    assert "OnUnitActiveSec=60s" in timer and "Persistent=true" in timer and "OnBootSec=" in timer
    cron = watchdog.reboot_net(run_dir, "cron", python="/usr/bin/python3", scripts_dir=SCRIPTS)["crontab"]
    assert cron.startswith("* * * * * ") and cron.endswith("\n")
    assert r"\%" in cron and " ensure --run-dir " in cron
    assert "watchdog.log" in cron
    with_assignment = watchdog.render_launchd(run_dir)
    assert "run-with-and-spaces-" in with_assignment  # the run id is made safe for a label and filename
    other = tmp_path / "other-folder"
    other.mkdir()
    assert watchdog._run_id(run_dir) != watchdog._run_id(other)  # two runs with one id never share a timer


def test_ensure_after_a_reboot_starts_the_twin_which_starts_the_runner_and_finishes(tmp_path):
    kie = tmp_path / "kie"
    kie.mkdir()
    outline = {"slides": 1, "width": 1, "render_s": 0.02, "kie": str(kie), "watchdog_check_s": 0.02}
    run_dir = make_run(tmp_path, outline)
    argv = [sys.executable, str(FAKE_RUNNER), "--run-dir", str(run_dir)]
    try:
        first = watchdog.ensure_once(run_dir, runner_argv=argv, python=sys.executable, check_seconds=0.02)
        assert first == {"action": "started"}
        wait_until(lambda: alive(read_pid(run_dir / watchdog.TWIN_PID_FILE)), 20, "the twin did not start")
        assert watchdog.ensure_once(run_dir, runner_argv=argv, python=sys.executable, check_seconds=0.02) == {
            "action": "alive"}
        wait_until(lambda: state(run_dir) == "done", 60, "the runner did not finish after the reboot net")
        wait_until(lambda: not alive(read_pid(run_dir / watchdog.TWIN_PID_FILE)), 10, "the twin did not stop")
        assert watchdog.ensure_once(run_dir, runner_argv=argv, python=sys.executable) == {"action": "done"}
    finally:
        stop_run_processes(run_dir)


def test_the_twin_keeper_checks_the_twin_every_sixty_seconds_and_starts_it_when_gone(tmp_path, monkeypatch):
    calls = []
    gone = {"value": True}

    def fake_start(*args, **kwargs):
        calls.append(time.monotonic())
        return object()

    monkeypatch.setattr(watchdog, "twin_alive", lambda run: not gone["value"])
    monkeypatch.setattr(watchdog, "start_twin", fake_start)
    keeper = watchdog.TwinKeeper(tmp_path, ["runner"])
    assert keeper.check(now=100) is True and len(calls) == 1
    assert keeper.check(now=130) is False and len(calls) == 1
    assert keeper.check(now=159) is False and len(calls) == 1
    assert keeper.check(now=161) is True and len(calls) == 2
    gone["value"] = False
    keeper.check(now=999)
    assert len(calls) == 2
    assert watchdog.CHECK_SECONDS == 60


def test_runner_pid_file_and_liveness(tmp_path):
    import subprocess
    pid = watchdog.write_runner_pid(tmp_path)
    assert pid > 1 and (tmp_path / watchdog.RUNNER_PID_FILE).read_text() == f"{pid}\n"
    assert watchdog.runner_alive(tmp_path) is False  # a stale process number is not proof
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, sys, time; f = open(sys.argv[1], 'w'); fcntl.flock(f, fcntl.LOCK_EX); "
         "print('locked', flush=True); time.sleep(20)", str(tmp_path / watchdog.RUN_LOCK_FILE)],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        assert watchdog.runner_alive(tmp_path) is True
    finally:
        holder.kill()
        holder.wait(timeout=10)
    wait_until(lambda: watchdog.runner_alive(tmp_path) is False, 10, "the dead runner's lock did not clear")


def test_cli_rejects_a_start_command_it_cannot_read(capsys):
    code = watchdog.main(["ensure", "--run-dir", ".", "--runner-json", "not json"])
    assert code == 2
    out = capsys.readouterr()
    assert "start command" in out.err and "Start it again" in out.err
