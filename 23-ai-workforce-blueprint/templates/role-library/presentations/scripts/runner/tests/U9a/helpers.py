"""Small shared helpers for the U9a tests."""
import json
import os
import signal
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]
from runner.run_folder import RunFolder  # noqa: E402


def make_run(root, outline, state="working"):
    root = Path(root)
    source = root / "outline.json"
    source.write_text(json.dumps(outline))
    run_dir = root / "run"
    RunFolder.create(run_dir, run="run-1", title="U9a test run", asked=["deck"],
                     pin={"outline.json": source})
    with RunFolder(run_dir) as folder:
        folder.update(state=state)
    return run_dir


def wait_until(check, seconds, message="waited too long"):
    end = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        assert time.monotonic() < end, message
        time.sleep(0.01)


def read_pid(path):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True


def state(run_dir):
    try:
        return json.loads((Path(run_dir) / "RUN.json").read_text())["state"]
    except (OSError, ValueError):
        return None


def child_env(tmp_path):
    home, temp = Path(tmp_path) / "home", Path(tmp_path) / "tmp"
    home.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "TMPDIR": str(temp),
            "PYTHONDONTWRITEBYTECODE": "1"}


def stop_run_processes(run_dir):
    run_dir = Path(run_dir)
    for name, sig in (("watchdog.pid", signal.SIGTERM), ("runner.pid", signal.SIGKILL)):
        pid = read_pid(run_dir / name)
        if pid and alive(pid):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    time.sleep(0.05)
    for name in ("watchdog.pid", "runner.pid"):
        pid = read_pid(run_dir / name)
        if pid and alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
