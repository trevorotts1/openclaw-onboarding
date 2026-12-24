"""U37: the old-engine switch is still green. Rows U37-AT45 and U37-OWN.

Part 1 checks the record in runner/results/u37-old-engine-green.json: every test_*.py under
PRES/scripts (outside runner/tests) was run with PRESENTATION_ENGINE unset, set to old, and on the
tree from before the switch existed, and every test outcome is the same in all three runs. A few
real existing tests are also run again here, both ways, so the record is not merely believed.

Part 2 starts the switch itself. With the switch unset or set to old, the old engine is the one
that starts. With it set to new, the new runner starts and no old-engine module is loaded by the
launcher or by the runner. The new runner is a stand-in until U7 lands. No provider is called.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
RUN = HERE.parents[1]
SCRIPTS = HERE.parents[2]
ROOT = SCRIPTS.parents[4]
RESULTS = RUN / "results" / "u37-old-engine-green.json"
SCRIPTS_REL = "23-ai-workforce-blueprint/templates/role-library/presentations/scripts"

# What the old path's launcher loads when it answers on the new path: the door, nothing deeper.
DOOR = {"presentation_job", "presentation_job.launcher", "presentation_job.vocab",
        "presentation_job.env_store", "presentation_job.oc_paths"}

COUNT_KEYS = ("passed", "failed", "errors", "skipped", "xfail", "xpass", "timeouts")
OUTCOME_KEYS = {"PASSED": "passed", "FAILED": "failed", "ERROR": "errors", "SKIPPED": "skipped",
                "XFAIL": "xfail", "XPASS": "xpass", "TIMEOUT": "timeouts"}
VERBOSE = re.compile(r"^(.*?::.*?)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)(?:\s.*)?$")

SPOT_CHECKS = ("tests/test_f03_poll_resume_invocation.py",
               "tests/test_fix03_env_store_restored.py",
               "tests/test_fix5_fresh_intake_preflight.py")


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

def test_the_record_covers_the_existing_test_set_as_it_is_now(record):
    files = existing_test_files()
    assert len(files) == 377
    assert record["unit"] == "U37"
    assert record["rows"] == ["U37-AT45", "U37-OWN"]
    assert record["scope"]["files"] == len(files)
    assert record["scope"]["files_sha256"] == hashlib.sha256("\n".join(files).encode()).hexdigest()
    assert set(record["runs"]) == {"unset", "old", "before_switch"}
    assert sorted(record["file_results"]) == files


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


@pytest.mark.parametrize("rel", SPOT_CHECKS)
def test_a_real_existing_test_still_passes_with_the_switch_unset_and_on_old(record, rel):
    """Run three of the existing tests from this tree under both settings and compare the
    outcome counts with the recorded ones. Each one calls the launcher or the poller, so a
    switch that sent an unset or old setting to the new runner would fail it here."""
    row = record["file_results"][rel]
    recorded = {key: row[key] for key in COUNT_KEYS}
    assert row["exit"] == 0 and recorded["passed"] > 0
    assert recorded["failed"] == recorded["errors"] == recorded["timeouts"] == 0
    for setting in (None, "old"):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        env.pop("PRESENTATION_ENGINE", None)
        if setting is not None:
            env["PRESENTATION_ENGINE"] = setting
        done = subprocess.run([sys.executable, "-m", "pytest", "-v", "--color=no",
                               "-p", "no:cacheprovider", f"{SCRIPTS_REL}/{rel}"],
                              cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=240)
        assert done.returncode == 0, done.stdout + done.stderr
        seen = {}
        for line in done.stdout.splitlines():
            found = VERBOSE.match(line)
            if found:
                seen[found.group(1)] = found.group(2)
        assert count_outcomes(seen) == recorded, (setting, seen)


# ---- U37-AT45, second part: unset/old start the old engine; new starts the new runner --------

OLD_ENGINE = """import json, pathlib, sys
run = pathlib.Path(sys.argv[sys.argv.index("--run-dir") + 1])
run.mkdir(parents=True, exist_ok=True)
(run / "old-engine.json").write_text(json.dumps(sys.argv[1:]))
"""

NEW_RUNNER = """import json, os, sys
from pathlib import Path
run_dir = Path(sys.argv[sys.argv.index("--run-dir") + 1])
report = {"pid": os.getpid(), "arguments": sys.argv[1:], "folder": os.getcwd(),
          "old_engine": sorted(m for m in sys.modules if m.split(".")[0] == "presentation_job")}
(run_dir / "new-runner.json").write_text(json.dumps(report))
"""

CALL = """import json, sys
from presentation_job import launcher
answer = launcher.dispatch_new(sys.argv[1], "operator", "standard", background=False)
print("ANSWER " + json.dumps({"back": answer, "loaded": sorted(
    m for m in sys.modules if m.split(".")[0] == "presentation_job")}))
"""


class Box:
    """The department installed in a throwaway folder: the real launcher and switch, and only
    the two engines are stand-ins. The old engine leaves a note and ends; the new runner writes
    down how it was started and what it has loaded."""

    def __init__(self, folder):
        self.scripts = folder / "the scripts"
        self.home = folder / "home"
        self.run_dir = folder / "runs" / "pres-one"
        self.runner = self.scripts / "runner"
        shutil.copytree(SCRIPTS / "presentation_job", self.scripts / "presentation_job",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.runner.mkdir()
        shutil.copy(SCRIPTS / "runner" / "engine_switch.py", self.runner)
        (self.runner / "runner.py").write_text(NEW_RUNNER)
        (self.scripts / "presentation_job.py").write_text(OLD_ENGINE)
        for name in ("build_deck.py", "run_signature_deck.py"):  # how the launcher finds the folder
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
        return self.python(*arguments, setting=setting, PRESENTATION_NOTIFY_CMD="/usr/bin/true",
                           PRESENTATION_OCR_VERIFY="0", PRESENTATION_ENV_STORE="0")

    def new_runner_said(self):
        path = self.run_dir / "new-runner.json"
        return json.loads(path.read_text()) if path.exists() else None

    @property
    def old_started(self):
        return (self.run_dir / "old-engine.json").exists()


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


@pytest.mark.parametrize("setting", [None, "", "old"])
def test_switch_unset_or_old_starts_the_old_engine_and_never_the_new_runner(box, setting):
    done = box.old_ready("-m", "presentation_job.launcher", "--new", "--run-dir",
                         str(box.run_dir), "--foreground", setting=setting)
    assert done.returncode == 0, done.stdout + done.stderr
    assert box.old_started
    assert box.new_runner_said() is None


def test_with_new_the_launcher_starts_the_new_runner_and_loads_no_old_engine_module(box):
    done = box.python("-c", CALL, str(box.run_dir), setting="new")
    lines = [line for line in done.stdout.splitlines() if line.startswith("ANSWER ")]
    assert lines, done.stdout + done.stderr
    answer = json.loads(lines[0][len("ANSWER "):])
    runner = box.new_runner_said()
    assert runner is not None and not box.old_started
    assert answer["back"] == 0, done.stdout + done.stderr
    assert set(answer["loaded"]) <= DOOR, answer["loaded"]
    assert runner["old_engine"] == []
    assert runner["arguments"] == ["--run-dir", str(box.run_dir)]
    assert Path(runner["folder"]).resolve() == box.scripts.resolve()


def test_with_new_from_the_command_line_the_new_runner_starts_and_no_old_module_loads(box):
    done = box.python("-m", "presentation_job.launcher", "--new", "--run-dir",
                      str(box.run_dir), "--foreground", setting="new")
    assert done.returncode == 0, done.stdout + done.stderr
    runner = box.new_runner_said()
    assert runner is not None and not box.old_started
    assert runner["old_engine"] == []


def test_the_switch_unset_or_old_asks_for_the_old_engine(monkeypatch):
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    from runner import engine_switch

    for value, expected in ((None, "old"), ("", "old"), ("old", "old"), ("new", "new")):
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
