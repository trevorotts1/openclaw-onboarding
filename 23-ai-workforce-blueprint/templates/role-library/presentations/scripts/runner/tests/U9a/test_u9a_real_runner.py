"""W1-D2/D3: the REAL runner program as its own process.

Starts `python -m runner.runner --run-dir <folder>` (the command engine_switch and the
watchdog spawn) with a fake provider on loopback and an empty home, on a small deck run:
writing units reach done, the ledger holds the writer's submitting lines, a hard-killed
runner is alive again within 60 seconds and finishes with no unit done twice, nothing
restarts a done or stopped_by_you run, and no process is left behind.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from helpers import HERE, SCRIPTS, alive, make_run, read_pid, state, wait_until
from runner import watchdog
from runner.ledger import read_lines

TINY_LANE = '''
from runner.unit_api import Unit


def _work(given):
    answer = given.writer.write("You write one slide.", "Slide one")
    return given.save(answer.text)


def units(run_dir, asked):
    if "deck" not in (asked or ()):
        return []
    return [Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", _work)]
'''

DELAY_SECONDS = 2.0


class _Handler(BaseHTTPRequestHandler):
    delay = DELAY_SECONDS
    requests = 0
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def _send_json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send_json({"data": [{"id": "fake-flash-1"}, {"id": "fake-pro-1"}]})

    def do_POST(self):
        with _Handler.lock:
            _Handler.requests += 1
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if _Handler.delay:
            time.sleep(_Handler.delay)
        lines = [
            'data: {"choices": [{"delta": {"content": "hello slide one"}, "finish_reason": null}]}',
            'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
            "data: [DONE]",
            "",
        ]
        body = ("\n".join(lines)).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the runner was killed mid-call; that is the point of the test


@pytest.fixture
def provider():
    _Handler.requests = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _lanes_dir(tmp_path):
    folder = tmp_path / "lanes"
    folder.mkdir()
    (folder / "tiny_lane.py").write_text(TINY_LANE)
    return folder


def _child_env(tmp_path, port, with_key=True):
    home, temp = tmp_path / "home", tmp_path / "tmp"
    home.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "TMPDIR": str(temp),
           "PYTHONDONTWRITEBYTECODE": "1", "LANG": "en_US.UTF-8"}
    if with_key:
        env["DEEPSEEK_API_KEY"] = "fake-test-key-not-real"
        env["DEEPSEEK_BASE_URL"] = "http://127.0.0.1:%d/v1" % port
        env["PRESENTATION_WRITER_DIR"] = str(tmp_path / "writer-inflight")
    return env


def _start_real(run_dir, lanes_dir, env, tmp_path, name="runner"):
    out = open(tmp_path / (name + ".out.log"), "ab")
    err = open(tmp_path / (name + ".err.log"), "ab")
    proc = subprocess.Popen(
        [sys.executable, "-m", "runner.runner", "--run-dir", str(run_dir),
         "--lanes-dir", str(lanes_dir)],
        cwd=str(SCRIPTS), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
    return proc


def _kill(run_dir, proc=None):
    for pid_file, sig in (("watchdog.pid", signal.SIGTERM), ("runner.pid", signal.SIGKILL)):
        pid = read_pid(Path(run_dir) / pid_file)
        if pid and alive(pid):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    if proc is not None and proc.poll() is None:
        proc.kill()
    if proc is not None:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    time.sleep(0.2)
    for pid_file in ("watchdog.pid", "runner.pid"):
        pid = read_pid(Path(run_dir) / pid_file)
        if pid and alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def _ledger(run_dir, event=None, unit=None):
    lines = read_lines(Path(run_dir) / "ledger.jsonl")
    return [line for line in lines
            if event in (None, line["event"]) and unit in (None, line.get("unit"))]


def test_real_program_writes_done_killed_runner_restarts_once_and_leaves_nothing(tmp_path, provider):
    _Handler.delay = DELAY_SECONDS
    run_dir = make_run(tmp_path, {}, state="asking")
    lanes = _lanes_dir(tmp_path)
    env = _child_env(tmp_path, provider)
    proc = _start_real(run_dir, lanes, env, tmp_path)
    try:
        wait_until(lambda: read_pid(run_dir / "runner.pid") and alive(read_pid(run_dir / "runner.pid")),
                   20, "the real runner never wrote runner.pid")
        wait_until(lambda: alive(read_pid(run_dir / "watchdog.pid")), 20, "no twin beside the real runner")
        wait_until(lambda: _ledger(run_dir, "submitting"), 20, "no submitting line from the real program")
        first_pid = read_pid(run_dir / "runner.pid")

        began = time.monotonic()
        os.kill(first_pid, signal.SIGKILL)
        wait_until(lambda: (lambda pid: pid if pid and pid != first_pid and alive(pid) else None)(
            read_pid(run_dir / "runner.pid")), 60, "the killed real runner was not alive again in 60 seconds")
        assert time.monotonic() - began <= 60

        wait_until(lambda: state(run_dir) == "done", 60, "the restarted real runner did not finish")
        done = _ledger(run_dir, "done", "copy/slide-001")
        assert len(done) == 1, "one unit done twice: %r" % done
        assert (run_dir / "copy" / "slide-001.json").read_text() == "hello slide one"
        submitting = _ledger(run_dir, "submitting", "copy/slide-001")
        assert submitting and all(line.get("tag") and line.get("model") for line in submitting)
        assert _Handler.requests >= 2  # the killed call and the restarted call

        wait_until(lambda: not alive(read_pid(run_dir / "watchdog.pid")), 15, "the twin did not stop after done")
        wait_until(lambda: not alive(read_pid(run_dir / "runner.pid")), 15, "the runner did not stop after done")
    finally:
        _kill(run_dir, proc)

    # A finished run is never started again: launch the real program once more, it leaves at once.
    proc2 = _start_real(run_dir, lanes, env, tmp_path, name="runner-again")
    try:
        assert proc2.wait(timeout=30) == 0
        time.sleep(1.0)
        assert len(_ledger(run_dir, "done", "copy/slide-001")) == 1
        assert not alive(read_pid(run_dir / "runner.pid"))
        assert not alive(read_pid(run_dir / "watchdog.pid"))
    finally:
        _kill(run_dir, proc2)


def test_real_program_with_no_writer_key_says_so_plainly_and_never_crashes(tmp_path, provider):
    _Handler.delay = 0
    run_dir = make_run(tmp_path, {}, state="asking")
    lanes = _lanes_dir(tmp_path)
    env = _child_env(tmp_path, provider, with_key=False)
    proc = _start_real(run_dir, lanes, env, tmp_path)
    try:
        def asked_plainly():
            failed = _ledger(run_dir, "failed", "copy/slide-001")
            return any("I do not have a key yet" in str(line.get("reason") or "") for line in failed)

        wait_until(asked_plainly, 30, "the missing key was never said in plain words in the ledger")
        wait_until(lambda: [line for line in _ledger(run_dir, "decision_opened")
                            if line.get("unit") == "copy/slide-001"],
                   10, "the run never asked the person about the missing key")
        assert proc.poll() is None, "the real program crashed or left instead of waiting"
        err = (tmp_path / "runner.err.log").read_text(errors="replace")
        assert "Traceback" not in err
    finally:
        _kill(run_dir, proc)


def test_real_program_never_starts_a_stopped_run(tmp_path, provider):
    _Handler.delay = 0
    run_dir = make_run(tmp_path, {}, state="stopped_by_you")
    lanes = _lanes_dir(tmp_path)
    env = _child_env(tmp_path, provider)
    proc = _start_real(run_dir, lanes, env, tmp_path)
    try:
        assert proc.wait(timeout=30) in (0, 1)
        time.sleep(1.0)
        assert state(run_dir) == "stopped_by_you"
        assert not _ledger(run_dir, "done")
        assert _Handler.requests == 0
        assert not alive(read_pid(run_dir / "watchdog.pid"))
    finally:
        _kill(run_dir, proc)
