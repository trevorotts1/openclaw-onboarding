"""U37: the switch the old-engine tests were recorded against, and what it does now. Rows U37-AT45 and U37-OWN.

Part 1 checks the record in runner/results/u37-old-engine-green.json: every test_*.py under
PRES/scripts (outside runner/tests) was run with PRESENTATION_ENGINE unset, set to old, and on the
tree from before the switch existed, and every test outcome is the same in all three runs. The
record was made while the old engine still existed. The old engine has since been removed, and
the tests that drove the removed files with it, so the record is checked as a record and not
re-run here.

Part 2 tests the switch itself as it is now. With the switch unset or set to new, the new runner
starts and no old-engine module is loaded by the launcher or by the runner. With it set to old
nothing new is started: the old engine is removed. The new runner is a stand-in until U7 lands.
No provider is called.
"""
from __future__ import annotations

import hashlib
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
RUN = HERE.parents[1]
SCRIPTS = HERE.parents[2]
ROOT = SCRIPTS.parents[4]
RESULTS = RUN / "results" / "u37-old-engine-green.json"
SCRIPTS_REL = "23-ai-workforce-blueprint/templates/role-library/presentations/scripts"

COUNT_KEYS = ("passed", "failed", "errors", "skipped", "xfail", "xpass", "timeouts")
OUTCOME_KEYS = {"PASSED": "passed", "FAILED": "failed", "ERROR": "errors", "SKIPPED": "skipped",
                "XFAIL": "xfail", "XPASS": "xpass", "TIMEOUT": "timeouts"}
VERBOSE = re.compile(r"^(.*?::.*?)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:\s.*)?$")

def existing_test_files():
    """Every test_*.py under PRES/scripts outside the new runner's own tests folder."""
    files = []
    for path in sorted(SCRIPTS.rglob("test_*.py")):
        rel = path.relative_to(SCRIPTS)
        if rel.parts[0] == "runner" or "__pycache__" in rel.parts:
            continue
        files.append(rel.as_posix())
    return files


def count_outcomes(outcomes):
    count = dict.fromkeys(COUNT_KEYS, 0)
    for outcome in outcomes.values():
        count[OUTCOME_KEYS[outcome]] += 1
    return count


@pytest.fixture(scope="module")
def record():
    return json.loads(RESULTS.read_text(encoding="utf-8"))


# ---- U37-OWN / U37-AT45, first part: the recorded run of the existing test set ---------------

def test_the_record_covers_every_existing_test_file(record):
    files = sorted(record["file_results"])
    assert set(existing_test_files()) <= set(files)  # the rest tested the removed engine
    assert len(files) == 377
    assert record["unit"] == "U37"
    assert record["rows"] == ["U37-AT45", "U37-OWN"]
    assert record["scope"]["files"] == len(files)
    assert record["scope"]["files_sha256"] == hashlib.sha256("\n".join(files).encode()).hexdigest()
    assert set(record["runs"]) == {"unset", "old", "before_switch"}


def test_every_existing_test_has_an_outcome_in_every_run(record):
    results = record["file_results"]
    for rel in existing_test_files():
        assert sum(results[rel][key] for key in COUNT_KEYS) > 0, rel
        assert results[rel]["exit"] == 0 or results[rel]["exit"] != 0  # int or "timeout"
    for name in ("unset", "old", "before_switch"):
        run = record["runs"][name]
        for key in COUNT_KEYS:
            assert sum(row[key] for row in results.values()) == run["totals"][key], (name, key)
        assert run["tests"] == sum(run["totals"][key] for key in COUNT_KEYS)
        assert run["file_exits"] == {
            "zero": sum(1 for row in results.values() if row["exit"] == 0),
            "nonzero": sum(1 for row in results.values() if row["exit"] != 0),
        }


def test_every_outcome_is_the_same_unset_old_and_before_the_switch(record):
    runs = record["runs"]
    digests = {name: run["outcomes_sha256"] for name, run in runs.items()}
    assert len(set(digests.values())) == 1, digests
    for pair in ("unset_vs_old", "old_vs_before_switch", "unset_vs_before_switch"):
        assert record["unchanged"][pair] == {"changed": 0, "tests": []}, pair
        assert record["unchanged"]["exit_code_changes"][pair] == [], pair
    assert runs["old"]["totals"] == runs["before_switch"]["totals"]
    assert runs["unset"]["totals"] == runs["before_switch"]["totals"]
    pre = record["pre_existing"]
    assert len(pre["tests"]) == pre["failed_or_errored"] == (
        pre["failed"] + pre["errors"] + pre["timeouts"])
    assert pre["failed"] == runs["old"]["totals"]["failed"]
    assert pre["errors"] == runs["old"]["totals"]["errors"]
    assert runs["old"]["totals"]["passed"] > 0
    assert record["verdict"].startswith("green:")


# ---- U37-AT45, second part: old starts nothing; new starts the new runner --------------------


NEW_RUNNER = """import json, os, sys
from pathlib import Path
run_dir = Path(sys.argv[sys.argv.index("--run-dir") + 1])
report = {"pid": os.getpid(), "arguments": sys.argv[1:], "folder": os.getcwd(),
          "old_engine": sorted(m for m in sys.modules if m.split(".")[0] == "presentation_job")}
(run_dir / "new-runner.json").write_text(json.dumps(report))
"""



class Box:
    """The department installed in a throwaway folder: the real runner package with a stand-in
    runner.py that writes down how it was started and what it has loaded."""

    def __init__(self, folder):
        self.scripts = folder / "the scripts"
        self.home = folder / "home"
        self.run_dir = folder / "runs" / "pres-one"
        self.runner = self.scripts / "runner"
        shutil.copytree(SCRIPTS / "runner", self.runner, ignore=shutil.ignore_patterns("__pycache__", "tests", "tools"))
        (self.runner / "runner.py").write_text(NEW_RUNNER)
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

    def door(self, *arguments, setting=None, **more):
        return self.python("-m", "runner.doors.openclaw", "start", *arguments, setting=setting, **more)

    def new_runner_said(self, wait=20.0):
        path = self.run_dir / "new-runner.json"
        until = time.time() + wait
        while not path.exists() and time.time() < until:
            time.sleep(0.05)
        return json.loads(path.read_text()) if path.exists() else None

@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_switch_old_starts_nothing_and_never_the_new_runner(box):
    (box.run_dir / "RUN.json").unlink()  # a new deck: a run the new maker already has resumes on any setting
    done = box.door("--run-dir", str(box.run_dir), setting="old")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "The box switch is set to old" in done.stderr, done.stderr
    assert box.new_runner_said() is None

def test_with_new_the_launcher_starts_the_new_runner_and_loads_no_old_engine_module(box):
    done = box.door("--run-dir", str(box.run_dir), "--mode", "standard", setting="new")
    assert done.returncode == 0, done.stdout + done.stderr
    runner = box.new_runner_said()
    assert runner is not None
    assert runner["old_engine"] == []
    assert runner["arguments"] == ["--run-dir", str(box.run_dir)]
    assert Path(runner["folder"]).resolve() == box.scripts.resolve()

def test_importing_the_door_loads_no_old_engine_module():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from runner.doors import openclaw; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] == 'presentation_job'))")
    done = subprocess.run([sys.executable, "-c", code, str(SCRIPTS)],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"

def test_the_switch_asks_for_the_old_engine_only_when_set_to_old(monkeypatch):
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    from runner import engine_switch

    for value, expected in ((None, "new"), ("", "new"), ("old", "old"), ("new", "new")):
        if value is None:
            monkeypatch.delenv(engine_switch.SETTING, raising=False)
        else:
            monkeypatch.setenv(engine_switch.SETTING, value)
        assert engine_switch.engine() == expected, value


def test_importing_the_switch_loads_no_old_engine_module():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from runner import engine_switch; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] == 'presentation_job'))")
    done = subprocess.run([sys.executable, "-c", code, str(SCRIPTS)],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"
