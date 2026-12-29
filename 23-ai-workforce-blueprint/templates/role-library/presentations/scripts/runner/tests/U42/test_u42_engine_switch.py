"""U42, the old-engine switch: row AT45.

The old launcher is removed, so the switch is the one door every starter goes through
(runner/doors/openclaw.py start). Every start is a real one: the real door and the real switch,
copied into a throwaway scripts folder and run in their own Python. The new runner is a stand-in
(fake_runner.py). The old engine is gone, so "old" starts nothing. No provider is called.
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

# The door's own start, then what it loaded afterwards.
DOOR_CALL = """import json, sys
from runner.doors import openclaw as door
back = door.start(sys.argv[1], mode=%r)
print("ANSWER " + json.dumps({"back": back, "loaded": sorted(
    m for m in sys.modules if m.split(".")[0] == "presentation_job")}))
"""

OLD_STATE = {"engine_pid": 0, "terminal": "BLOCKED", "job_id": "pj_old"}

class Box:
    """A computer with the department installed: a scripts folder, a home folder, a run folder."""

    def __init__(self, folder):
        self.scripts = folder / "the scripts"
        self.home = folder / "home"
        self.run_dir = folder / "runs" / "pres-one"
        self.runner = self.scripts / "runner"
        shutil.copytree(SCRIPTS / "runner", self.runner, ignore=shutil.ignore_patterns("__pycache__", "tests", "tools"))
        shutil.copy(HERE / "fake_runner.py", self.runner / "runner.py")
        self.home.mkdir()
        self.run_dir.mkdir(parents=True)
        (self.run_dir / "RUN.json").write_text(json.dumps({"run": "run-1", "state": "asking", "asked": []}))

    def python(self, *arguments, setting=None, **more):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "OPENCLAW_PLATFORM": "mac",
               "PYTHONDONTWRITEBYTECODE": "1", **more}
        if setting is not None:
            env["PRESENTATION_ENGINE"] = setting
        return subprocess.run([sys.executable, *arguments], cwd=self.scripts, env=env,
                              capture_output=True, text=True, timeout=120)

    def call(self, mode=None, setting="new", **more):
        done = self.python("-c", DOOR_CALL % (mode,), str(self.run_dir), setting=setting, **more)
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

@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)

# ---- the switch set to old: nothing is started -------------------------------------------------

@pytest.mark.parametrize("setting", ["old", "nwe", "NEW", "new runner", "1", "true"])
def test_old_and_any_other_value_start_nothing_and_say_why(box, setting):
    (box.run_dir / "RUN.json").unlink()  # a new deck: a run the new maker already has resumes on any setting
    answer, done = box.call(setting=setting)
    assert answer["back"] == -1 and done.returncode == 0
    assert box.new_starts() == []
    assert "The box switch is set to old" in done.stderr and "Nothing was started" in done.stderr, done.stderr

@pytest.mark.parametrize("setting", ["nwe", "NEW", "new runner", "1", "true"])
def test_an_unknown_value_is_named_in_the_log(box, setting):
    (box.run_dir / "RUN.json").unlink()
    answer, done = box.call(setting=setting)
    said = [l for l in done.stderr.splitlines() if "PRESENTATION_ENGINE" in l]
    assert len(said) == 1, done.stderr
    assert repr(setting) in said[0] and "counts as old" in said[0], said

# ---- the switch unset, or set to new ----------------------------------------------------------

@pytest.mark.parametrize("setting", [None, "", "new"])
def test_new_starts_the_new_runner_and_loads_no_old_engine_module(box, setting):
    answer, done = box.call(setting=setting)
    [start] = box.new_starts(wait=20)
    assert start["old_engine"] == []
    assert answer["loaded"] == [], "the door loaded an old-engine module"
    assert answer["back"] == start["pid"], done.stderr
    assert start["arguments"] == ["--run-dir", str(box.run_dir)]
    assert Path(start["folder"]) == box.scripts
    assert start["own_group"], "it would end when the program that started it ends"
    assert start["mode"] is None

def test_new_from_the_command_line_starts_the_new_runner(box):
    done = box.python("-m", "runner.doors.openclaw", "start", "--run-dir", str(box.run_dir),
                      "--mode", "ultra", setting="new")
    assert done.returncode == 0, done.stdout + done.stderr
    [start] = box.new_starts(wait=20)
    assert start["old_engine"] == [] and start["mode"] == "ultra"
    assert f"Started the run (process {start['pid']})" in done.stdout

def test_the_setting_saved_on_the_box_is_enough(box):
    """The timer that starts runs has no settings of its own; the switch reads the saved ones."""
    saved = box.home / ".openclaw" / "secrets" / ".env"
    saved.parent.mkdir(parents=True)
    saved.write_text("PRESENTATION_ENGINE=new\n")
    done = box.python("-m", "runner.doors.openclaw", "start", "--run-dir", str(box.run_dir))
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(box.new_starts(wait=20)) == 1

def test_a_second_start_does_not_make_a_second_runner(box):
    stay = box.run_dir / "stay"
    stay.touch()
    try:
        first, _ = box.call()
        [start] = box.new_starts(wait=20)
        assert first["back"] == start["pid"]
        assert box.call()[0]["back"] == start["pid"], "a second runner was started on the same folder"
        time.sleep(0.5)
        assert [s["pid"] for s in box.new_starts()] == [start["pid"]]
    finally:
        stay.unlink()

@pytest.mark.parametrize("setting", [None, "", "new", "old"])
def test_a_folder_the_old_engine_made_is_never_started_by_the_new_runner(box, setting):
    """It holds the old engine's state.json: the old engine is gone, so nothing starts on it."""
    (box.run_dir / "RUN.json").unlink()
    (box.run_dir / "state.json").write_text(json.dumps(OLD_STATE))
    answer, done = box.call(setting=setting)
    assert answer["back"] == -1
    assert box.new_starts() == [], "the new runner started on an old state.json folder"
    assert json.loads((box.run_dir / "state.json").read_text()) == OLD_STATE
    assert "it must be started again as a new deck. Nothing was started" in done.stderr, done.stderr

# ---- when it cannot start ---------------------------------------------------------------------

def test_new_with_no_runner_yet_starts_nothing(box):
    (box.runner / "runner.py").unlink()
    answer, done = box.call()
    assert answer["back"] == -1
    assert "not on this computer yet" in done.stderr
    assert not (box.run_dir / ".engine.pid").exists()

def test_new_that_cannot_be_started_says_so(box):
    (box.run_dir / "working").write_text("a file where the log folder goes")
    answer, done = box.call()
    assert answer["back"] == -1
    assert "could not be started" in done.stderr
    assert box.new_starts() == []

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
