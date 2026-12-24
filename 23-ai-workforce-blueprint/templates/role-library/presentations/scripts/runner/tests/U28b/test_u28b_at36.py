"""U28b-AT36: the same run folder can be started in OpenClaw, killed, and finished from claude-nine.

Also the door's start path: the local router address is read from the host's own settings file
and handed to the background runner. Fakes only; no network, no real home, no key.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner.doors import claude  # noqa: E402

ROUTER = "http://127.0.0.1:20128/v1"
CHILD = HERE / "openclaw_child.py"


def test_at36_run_started_in_openclaw_killed_and_finished_from_claude_nine(tmp_path):
    run_dir = F.make_run(tmp_path, asked=("deck",))
    child = subprocess.Popen([sys.executable, str(CHILD), "--run-dir", str(run_dir)],
                             cwd=str(SCRIPTS), env=dict(os.environ), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        # OpenClaw side: one or more pieces done, one piece started and sitting half done.
        F.wait_for(lambda: F.events(run_dir, "done")
                   and F.events(run_dir, "started", "copy/slide-002")
                   and F.unit_states(run_dir).get("copy/slide-002") == "started", timeout=20)
        os.kill(child.pid, signal.SIGKILL)
        child.wait(timeout=10)
        done_before = {line["unit"] for line in F.events(run_dir, "done")}
        assert child.returncode is not None and child.returncode != 0, "the runner was really killed"
        assert F.run_state(run_dir) != "done"
        assert "copy/slide-002" not in done_before
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)

    # Claude-nine side: the same folder, the local router writer, a fresh runner.
    transport = F.FakeTransport()
    client = claude.claude_nine_client(ROUTER, transport=transport,
                                       live_models={"router": list(F.ROUTER_LIVE)},
                                       counter_dir=tmp_path / "ctr")
    units = [F.copy_unit(1), F.copy_unit(2), F.copy_unit(3)]
    runner = claude.build_runner(run_dir, client, modules=[F.lane(units)],
                                 safe_width=F.FakeRoom(200), money=F.money())
    summary = runner.run()

    assert summary["state"] == "done" and F.run_state(run_dir) == "done"
    assert set(F.unit_states(run_dir).values()) == {"done"}
    done_lines = F.events(run_dir, "done")
    for name in ("copy/slide-001", "copy/slide-002", "copy/slide-003"):
        assert sum(1 for line in done_lines if line["unit"] == name) == 1, f"{name} done once only"
        assert (run_dir / f"copy/slide-{name[-3:]}.json").stat().st_size > 0
    assert len(F.events(run_dir, "runner_restarted")) == 1
    skipped = {line["unit"] for line in F.events(run_dir, "skipped_done")}
    assert done_before <= skipped
    remaining = {"copy/slide-001", "copy/slide-002", "copy/slide-003"} - done_before
    assert len(transport.requests) == len(remaining), "only the unfinished pieces were written again"
    for request in transport.requests:
        assert request["url"] == f"{ROUTER}/chat/completions"
        assert request["body"]["model"] == "ds/deepseek-flash"
    line = claude.progress_line(run_dir)
    assert line == "It is finished. Copy 3/3." and str(run_dir) not in line


def test_router_address_reads_the_host_settings_and_the_environment(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": ROUTER + "/"}}), encoding="utf-8")
    assert claude.router_address(settings_path=settings, env={}) == ROUTER
    assert claude.router_address(settings_path=tmp_path / "missing.json", env={}) == ""
    assert claude.router_address(
        settings_path=settings, env={"ANTHROPIC_BASE_URL": "http://127.0.0.1:9/v1"}) == \
        "http://127.0.0.1:9/v1"
    top = tmp_path / "top.json"
    top.write_text(json.dumps({"ANTHROPIC_BASE_URL": "http://127.0.0.1:20200/v1"}), encoding="utf-8")
    assert claude.router_address(settings_path=top, env={}) == "http://127.0.0.1:20200/v1"


def test_start_runner_starts_the_door_in_the_background_with_the_router_address(tmp_path):
    run_dir = F.make_run(tmp_path)
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": ROUTER}}), encoding="utf-8")
    seen = {}

    class FakeProcess:
        pid = 4242

    def fake_spawn(argv, **kwargs):
        seen["argv"] = list(argv)
        seen.update(kwargs)
        return FakeProcess()

    proc = claude.start_runner(run_dir, settings_path=settings, env={}, spawn=fake_spawn)
    assert proc.pid == 4242
    assert seen["argv"][0] == sys.executable
    assert seen["argv"][1:3] == ["-m", "runner.doors.claude"]
    assert seen["argv"][3:5] == ["--run-dir", str(run_dir)]
    assert seen["argv"][5:] == ["--router", ROUTER]
    assert seen["env"]["ANTHROPIC_BASE_URL"] == ROUTER
    assert seen["env"]["PRESENTATION_HOST"] == "claude-nine"
    assert seen["start_new_session"] is True and seen["stdin"] == subprocess.DEVNULL
    assert Path(seen["cwd"]) == SCRIPTS
    assert Path(seen["stdout"].name) == run_dir / "runner.log"
    assert (run_dir / "runner.log").is_file()


def test_start_runner_refuses_in_plain_words_without_a_router_address_or_a_folder(tmp_path):
    run_dir = F.make_run(tmp_path)
    with pytest.raises(claude.DoorError) as caught:
        claude.start_runner(run_dir, settings_path=tmp_path / "missing.json", env={},
                            spawn=lambda *a, **k: None)
    message = str(caught.value)
    assert "router" in message.lower() and str(tmp_path) not in message and "/" not in message

    with pytest.raises(claude.DoorError) as caught:
        claude.start_runner(tmp_path / "no such folder", router_base=ROUTER, env={},
                            spawn=lambda *a, **k: None)
    assert "build folder" in str(caught.value) and str(tmp_path) not in str(caught.value)

    def boom(*args, **kwargs):
        raise OSError("no such program")

    with pytest.raises(claude.DoorError) as caught:
        claude.start_runner(run_dir, router_base=ROUTER, env={}, spawn=boom)
    assert "could not start" in str(caught.value) and str(tmp_path) not in str(caught.value)
    assert (run_dir / "runner.log").is_file()


def test_the_module_entry_shows_a_plain_error_when_no_router_address_is_known(tmp_path):
    run_dir = F.make_run(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", "runner.doors.claude", "--run-dir", str(run_dir)],
                          cwd=str(SCRIPTS), env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 2
    assert "What happened:" in done.stderr and "Back on track:" in done.stderr
    assert str(tmp_path) not in done.stderr and "router" not in done.stderr.lower(), \
        "the reason goes in the log; the person reads the plain message"
    log = (run_dir / "errors.log").read_text(encoding="utf-8").strip().splitlines()
    assert len(log) == 1 and json.loads(log[0])["code"] == "E25"
    assert "router" in json.loads(log[0])["detail"].lower()
