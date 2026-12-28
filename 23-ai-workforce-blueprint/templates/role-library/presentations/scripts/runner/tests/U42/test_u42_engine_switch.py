"""U42, the old-engine switch: row AT45.

Every start is a real one: the real launcher and the real switch, copied into a throwaway scripts
folder, run in their own Python. Only the two engines are stand-ins. The new one is
fake_runner.py; the old one leaves a note in the run folder and ends. No test calls a provider.
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]

OLD_ENGINE = """import json, pathlib, sys, time
run = pathlib.Path(sys.argv[sys.argv.index("--run-dir") + 1])
run.mkdir(parents=True, exist_ok=True)
(run / "old-engine.json").write_text(json.dumps(sys.argv[1:]))
give_up = time.time() + 30
while (run / "stay").exists() and time.time() < give_up:
    time.sleep(0.05)
"""

# Runs one line of launcher code and says what it gave back and what is loaded afterwards.
CALL = """import json, sys
from presentation_job import launcher
answer = {}
print("ANSWER " + json.dumps({{"back": answer, "loaded": sorted(
    m for m in sys.modules if m.split(".")[0] == "presentation_job")}}))
"""

# The door itself: the launcher, the word list it imports, and the reader of the saved settings.
DOOR = {"presentation_job", "presentation_job.launcher", "presentation_job.vocab",
        "presentation_job.env_store", "presentation_job.oc_paths"}


class Box:
    """A computer with the department installed: a scripts folder, a home folder, a run folder."""

    def __init__(self, folder):
        self.scripts = folder / "the scripts"
        self.home = folder / "home"
        self.run_dir = folder / "runs" / "pres-one"
        self.runner = self.scripts / "runner"
        shutil.copytree(SCRIPTS / "presentation_job", self.scripts / "presentation_job",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.runner.mkdir()
        shutil.copy(SCRIPTS / "runner" / "engine_switch.py", self.runner)
        shutil.copy(HERE / "fake_runner.py", self.runner / "runner.py")
        (self.scripts / "presentation_job.py").write_text(OLD_ENGINE)
        for name in ("build_deck.py", "run_signature_deck.py"):  # how the launcher knows the folder
            (self.scripts / name).touch()
        self.home.mkdir()
        self.run_dir.mkdir(parents=True)

    def python(self, *arguments, setting=None, **more):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "OPENCLAW_PLATFORM": "mac",
               "PYTHONDONTWRITEBYTECODE": "1", **more}
        if setting is not None:
            env["PRESENTATION_ENGINE"] = setting
        return subprocess.run([sys.executable, *arguments], cwd=self.scripts, env=env,
                              capture_output=True, text=True, timeout=120)

    def old_ready(self, *arguments, setting=None):
        """The same, on a box where the old engine's own start checks let it start."""
        return self.python(*arguments, setting=setting, **OLD_READY)

    def call(self, line, setting="new", **more):
        done = self.python("-c", CALL.format(line), str(self.run_dir), setting=setting, **more)
        lines = [l for l in done.stdout.splitlines() if l.startswith("ANSWER ")]
        assert lines, done.stdout + done.stderr
        return json.loads(lines[0][len("ANSWER "):]), done

    def new_starts(self, wait=0.0):
        """What each new runner wrote about its start. Waits for the first when told to."""
        until = time.time() + wait
        while True:
            found = sorted(self.run_dir.glob("new-runner-*.json"))
            if found or time.time() >= until:
                return [json.loads(f.read_text()) for f in found]
            time.sleep(0.05)

    @property
    def old_started(self):
        return (self.run_dir / "old-engine.json").exists()

    def wait_old_started(self, wait=20.0):
        until = time.time() + wait
        while not self.old_started and time.time() < until:
            time.sleep(0.05)
        return self.old_started


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


LAUNCHER = ("-m", "presentation_job.launcher")

# What a box needs for the old engine's own start checks to let it start.
OLD_READY = {"PRESENTATION_NOTIFY_CMD": "/usr/bin/true", "PRESENTATION_OCR_VERIFY": "0",
             "PRESENTATION_ENV_STORE": "0"}


# ---- the switch set to old --------------------------------------------------------------------

def test_old_starts_the_old_engine(box):
    done = box.old_ready(*LAUNCHER, "--new", "--run-dir", str(box.run_dir), "--foreground",
                         setting="old")
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.old_started
    assert box.new_starts() == []
    assert "PRESENTATION_ENGINE" not in done.stdout + done.stderr


def test_old_still_refuses_to_resume_a_folder_it_never_made(box):
    done = box.old_ready(*LAUNCHER, "--resume", "--run-dir", str(box.run_dir), setting="old")
    assert done.returncode == 1
    assert "cannot resume" in done.stderr
    assert not box.old_started and box.new_starts() == []


# ---- a value that is neither ------------------------------------------------------------------

@pytest.mark.parametrize("setting", ["nwe", "NEW", "new runner", "1", "true"])
def test_an_unknown_value_is_old_and_the_log_says_so(box, setting):
    done = box.old_ready(*LAUNCHER, "--new", "--run-dir", str(box.run_dir), "--foreground",
                         setting=setting)
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.old_started
    assert box.new_starts() == []
    said = [l for l in done.stderr.splitlines() if "PRESENTATION_ENGINE" in l]
    assert len(said) == 1, done.stderr
    assert repr(setting) in said[0] and "the old engine is used" in said[0]


# ---- the switch unset, or set to new ----------------------------------------------------------

@pytest.mark.parametrize("setting", [None, "", "new"])
@pytest.mark.parametrize("line", [
    'launcher.dispatch_new(sys.argv[1], "operator", "no such deck type")',
    'launcher.dispatch_resume(sys.argv[1])',
    'launcher.dispatch(sys.argv[1])',
])
def test_new_starts_the_new_runner_and_loads_no_old_engine_module(box, line, setting):
    """Nothing here would let the old engine start: no way to send messages is set, the deck type
    is made up and the folder has no state.json. Its checks must not even be asked."""
    answer, done = box.call(line, setting=setting)
    [start] = box.new_starts(wait=20)
    assert start["old_engine"] == []
    assert set(answer["loaded"]) <= DOOR, "the launcher loaded more than the door"
    assert not box.old_started
    assert answer["back"] == start["pid"], done.stderr
    assert start["arguments"] == ["--run-dir", str(box.run_dir)]
    assert Path(start["folder"]) == box.scripts
    assert start["own_group"], "it would end when the program that started it ends"
    assert start["mode"] is None


@pytest.mark.parametrize("door", ["--new", "--resume"])
def test_new_from_the_command_line(box, door):
    done = box.python(*LAUNCHER, door, "--run-dir", str(box.run_dir), "--mode", "ultra",
                      setting="new")
    assert done.returncode == 0, done.stderr
    [start] = box.new_starts(wait=20)
    assert start["old_engine"] == [] and start["mode"] == "ultra"
    assert not box.old_started
    assert f"PID {start['pid']}" in done.stdout


def test_the_setting_saved_on_the_box_is_enough(box):
    """The timer that starts runs has no settings of its own; the launcher reads the saved ones."""
    saved = box.home / ".openclaw" / "secrets" / ".env"
    saved.parent.mkdir(parents=True)
    saved.write_text("PRESENTATION_ENGINE=new\n")
    done = box.python(*LAUNCHER, "--new", "--run-dir", str(box.run_dir))
    assert done.returncode == 0, done.stderr
    assert len(box.new_starts(wait=20)) == 1 and not box.old_started


def test_a_second_start_does_not_make_a_second_runner(box):
    stay = box.run_dir / "stay"
    stay.touch()
    try:
        first, _ = box.call('launcher.dispatch_new(sys.argv[1], "operator", "standard")')
        [start] = box.new_starts(wait=20)
        for line in ('launcher.dispatch_new(sys.argv[1], "operator", "standard")',
                     'launcher.dispatch_resume(sys.argv[1])', 'launcher.dispatch(sys.argv[1])'):
            assert box.call(line)[0]["back"] == -2
        time.sleep(0.5)
        assert [s["pid"] for s in box.new_starts()] == [start["pid"]] == [first["back"]]
        check = box.python(*LAUNCHER, "--check", "--run-dir", str(box.run_dir), setting="new")
        assert check.returncode == 0 and "IS running" in check.stdout
    finally:
        stay.unlink()


@pytest.mark.parametrize("setting", [None, "", "new", "old"])
@pytest.mark.parametrize("line", [
    'launcher.dispatch_resume(sys.argv[1])',
    'launcher.dispatch(sys.argv[1], resume=True)',
    'launcher.dispatch(sys.argv[1])',
])
def test_a_folder_the_old_engine_made_stays_on_the_old_engine(box, line, setting):
    """It holds the old engine's state.json: whatever the switch says it finishes on the old engine
    (the same guard as the canonical entry door), never the new runner. A second resume while it
    is alive is refused with -2."""
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    state = box.run_dir / "state.json"
    state.write_text(json.dumps({"engine_pid": ended.pid, "terminal": "BLOCKED",
                                 "job_id": "pj_old"}))
    stay = box.run_dir / "stay"
    stay.touch()
    try:
        answer, done = box.call(line, setting=setting, **OLD_READY)
        assert answer["back"] > 0 and box.wait_old_started(), done.stdout + done.stderr
        assert box.new_starts() == [], "the new runner started on an old state.json folder"
        kept = json.loads(state.read_text())
        assert kept["job_id"] == "pj_old" and kept["terminal"] == "BLOCKED"
        assert box.call('launcher.dispatch_resume(sys.argv[1])', setting=setting,
                        **OLD_READY)[0]["back"] == -2
    finally:
        stay.unlink()


def test_a_folder_the_old_engine_made_and_is_gone_resumes_the_old_engine_foreground(box):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    (box.run_dir / "state.json").write_text(json.dumps({"engine_pid": ended.pid,
                                                        "terminal": "BLOCKED"}))
    done = box.old_ready(*LAUNCHER, "--resume", "--run-dir", str(box.run_dir), "--foreground",
                         setting=None)
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.old_started and box.new_starts() == []


@pytest.mark.parametrize("code", [0, 3])
def test_in_the_foreground_the_exit_code_comes_back(box, code):
    (box.run_dir / "exit-with").write_text(str(code))
    answer, _ = box.call("launcher.dispatch(sys.argv[1], background=False)")
    assert answer["back"] == code
    assert len(box.new_starts()) == 1


# ---- when it cannot start ---------------------------------------------------------------------

def test_new_with_no_runner_yet_starts_nothing(box):
    (box.runner / "runner.py").unlink()
    done = box.old_ready(*LAUNCHER, "--new", "--run-dir", str(box.run_dir), setting="new")
    assert done.returncode == 1
    assert "not on this computer yet" in done.stderr
    assert not box.old_started, "the old engine was started in place of the new one"
    assert not (box.run_dir / ".engine.pid").exists()


def test_new_that_cannot_be_started_says_so(box):
    (box.run_dir / "working").write_text("a file where the log folder goes")
    done = box.old_ready(*LAUNCHER, "--new", "--run-dir", str(box.run_dir), setting="new")
    assert done.returncode == 1
    assert "could not be started" in done.stderr
    assert not box.old_started and box.new_starts() == []


def test_a_copy_without_the_runner_folder_still_runs_the_old_engine(box):
    """The Command Center carries a copy of the old engine and no runner folder."""
    shutil.rmtree(box.runner)
    done = box.old_ready(*LAUNCHER, "--new", "--run-dir", str(box.run_dir), "--foreground",
                         setting="new")
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.old_started
    assert "this copy has no engine switch, so the old engine is used" in done.stderr


# ---- one setting, read in one place -----------------------------------------------------------

def test_the_setting_is_read_in_one_place():
    readers = []
    for path in SCRIPTS.rglob("*"):
        if path.suffix not in (".py", ".sh") or "tests" in path.relative_to(SCRIPTS).parts:
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".sh":
            found = re.search(r"\bPRESENTATION_ENGINE\b", text)
        else:
            found = any(isinstance(n, ast.Constant) and n.value == "PRESENTATION_ENGINE"
                        for n in ast.walk(ast.parse(text)))
        if found:
            readers.append(path.relative_to(SCRIPTS).as_posix())
    assert readers == ["runner/engine_switch.py"]
