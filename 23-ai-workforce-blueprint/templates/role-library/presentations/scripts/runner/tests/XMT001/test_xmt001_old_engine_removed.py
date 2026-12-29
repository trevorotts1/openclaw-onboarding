"""Every door starts a new run on a box where the old engine's files are gone.

The shipped poller, canonical entry, interview bridge and credit check run against a copy of the
scripts folder with no presentation_job.py and no launcher. Only runner.py is a stand-in: it takes
runner.lock, leaves a note and waits. No provider, no network.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from test_xmt001_switch_new_starts import _fake_scripts, _run_dir, _run_entry

SCRIPTS = Path(__file__).resolve().parents[3]
BRIDGE = SCRIPTS.parent / "intake" / "interview-app" / "bridge"
OLD_FILES = ("presentation_job.py", "work_order_dispatcher.py", *(
    f"presentation_job/{n}.py" for n in ("__main__", "auto_resume", "dispatcher", "fanout", "heal",
                                         "launcher", "parallel_prompt_worker", "phases", "width_controller")))

STAND_IN = """import json, os, pathlib, sys, time
run = pathlib.Path(sys.argv[sys.argv.index("--run-dir") + 1])
(run / "runner.lock").write_text(f"{os.getpid()}\\n")
(run / "new-runner-note.json").write_text(json.dumps({"mode": os.environ.get("PRESENTATION_MODE")}))
time.sleep(60)
"""


@pytest.fixture
def box(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    skip = shutil.ignore_patterns("__pycache__", "tests")
    for name in ("presentation_job", "runner"):
        shutil.copytree(SCRIPTS / name, scripts / name, ignore=skip)
    shutil.copy(SCRIPTS / "presentation-intake-poll.sh", scripts)
    for name in OLD_FILES:
        (scripts / name).unlink(missing_ok=True)
    (scripts / "runner" / "runner.py").write_text(STAND_IN)
    run = tmp_path / "runs" / "pres-one"
    (run / "working" / "interview").mkdir(parents=True)
    (run / "working" / "interview" / "intake_ledger.json").write_text(json.dumps({
        "status": "complete", "complete": True,
        "requester_chat_id": "123456789", "requester_channel": "telegram",
        "entries": {"presentation_type": {"value": "from_scratch", "normalized": "from_scratch"}}}))
    (run / "RUN.json").write_text(json.dumps({"run": "run-1", "state": "asking", "asked": []}))
    yield scripts, run
    try:
        os.kill(int((run / "runner.lock").read_text()), signal.SIGKILL)
    except (OSError, ValueError):
        pass


def _poll(tmp_path, scripts, run, setting):
    env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"], "LANG": "en_US.UTF-8",
           "PRESENTATION_RUNS_DIR": str(run.parent), "PRESENTATION_LAUNCH_VERIFY_S": "20",
           "PRESENTATION_PIPELINE_INTERPRETER": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}
    if setting is not None:
        env["PRESENTATION_ENGINE"] = setting
    done = subprocess.run(["bash", str(scripts / "presentation-intake-poll.sh")], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=180)
    log = tmp_path / "home" / "Library" / "Logs" / "openclaw" / "presentation-intake-poll.log"
    return done.returncode, log.read_text(encoding="utf-8") + done.stderr


@pytest.mark.parametrize("setting", [None, "new"])
def test_poller_starts_the_new_runner(tmp_path, box, setting):
    scripts, run = box
    code, log = _poll(tmp_path, scripts, run, setting)
    assert code == 0, log
    assert "scan complete: 1 launched, 0 refused" in log, log
    assert (run / "new-runner-note.json").is_file(), log


def test_poller_set_to_old_refuses_and_says_why(tmp_path, box):
    scripts, run = box
    code, log = _poll(tmp_path, scripts, run, "old")
    assert code == 2, log
    assert "engine switch (runner/engine_switch.py) is not new" in log, log
    assert not (run / "new-runner-note.json").exists()


def test_poller_does_not_resume_or_rebuild_an_old_engine_run(tmp_path, box):
    scripts, run = box
    (run / "RUN.json").unlink()
    (run / "state.json").write_text(json.dumps({"job_id": "pj_old", "terminal": "BLOCKED"}))
    code, log = _poll(tmp_path, scripts, run, "new")
    assert code == 9, log
    assert "NOT RESUMED" in log and "0 launched, 1 refused" in log, log
    assert "No module named" not in log, log
    assert not (run / "new-runner-note.json").exists()


def test_canonical_entry_starts_the_new_runner(tmp_path):
    scripts, run = _fake_scripts(tmp_path), _run_dir(tmp_path)
    (scripts / "presentation_job.py").unlink()
    done = _run_entry(run, scripts, "new")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (run / "new-runner-note.json").is_file(), done.stdout + done.stderr


@pytest.mark.parametrize("setting, old_started", [("old", False), ("new", True)])
def test_canonical_entry_refuses_only_old_engine_runs(tmp_path, setting, old_started):
    scripts, run = _fake_scripts(tmp_path), _run_dir(tmp_path, old_started=old_started)
    (scripts / "presentation_job.py").unlink()
    done = _run_entry(run, scripts, setting)
    assert done.returncode == 9 and "AF-ENGINE-ABSENT" in done.stderr, done.stdout + done.stderr
    assert not (run / "new-runner-note.json").exists()


BRIDGE_CALL = """import json, pathlib, sys
sys.path[:0] = [sys.argv[1]]
import intake_bridge as ib
run = pathlib.Path(sys.argv[2])
doc = ib._submission_hold(run, "s1", {"claim_ttl_s": 120.0}, holder={"claimed_by": "t"}, run_dir_str=str(run))
intake = {"presentation_type": "from_scratch", "requester_chat_id": "1", "run_mode": "ultra"}
print("ANSWER " + json.dumps(ib._dispatch_launch(run, intake, "s1", doc, {}, False)))
"""


@pytest.mark.parametrize("setting, verdict", [(None, "launched"), ("new", "launched"), ("old", "no_engine")])
def test_bridge_launch(tmp_path, box, setting, verdict):
    scripts, run = box
    env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1",
           "PRESENTATIONS_SCRIPTS": str(scripts)}
    if setting is not None:
        env["PRESENTATION_ENGINE"] = setting
    done = subprocess.run([sys.executable, "-c", BRIDGE_CALL, str(BRIDGE), str(run)], env=env,
                          cwd=tmp_path, capture_output=True, text=True, timeout=120)
    found = re.search(r"^ANSWER (.*)$", done.stdout, re.M)
    assert found, done.stdout + done.stderr
    assert json.loads(found.group(1))[0] == verdict, done.stdout + done.stderr
    if verdict == "launched":
        for _ in range(100):
            if (run / "new-runner-note.json").is_file() and (run / "new-runner-note.json").stat().st_size:
                break
            __import__("time").sleep(0.1)
        assert json.loads((run / "new-runner-note.json").read_text()) == {"mode": "ultra"}


def test_credit_check_prices_the_catalog_default_without_the_dispatcher(box, tmp_path):
    scripts, run = box
    code = ("import json\n"
            "from presentation_job import credit_preflight as cp, model_catalog as mc, model_router as mr\n"
            "mr.PHASE_CAPABILITY = {'P1': 'text'}\n"
            "mr.resolve_route = lambda *a, **k: {'route': None, 'capability': 'text'}\n"
            "seen = {}\n"
            "cp.preflight = lambda mode, routes, **k: seen.update(routes) or {}\n"
            "cp.launcher_gate(None, 'standard')\n"
            "assert seen['P1']['route'] == {'provider': 'deepseek-direct', 'model': mc.model_id('text.fast')}, seen\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=scripts, capture_output=True, text=True,
                          env={"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"]}, timeout=60)
    assert done.returncode == 0, done.stderr


def test_nothing_shipped_imports_a_removed_module_unguarded():
    removed = "|".join(Path(n).stem for n in OLD_FILES if n.startswith("presentation_job/"))
    pattern = re.compile(rf"presentation_job(\.| import )(dispatcher|parallel_prompt_worker)\b")
    kept = [p for p in (SCRIPTS / "presentation_job").glob("*.py")]
    assert not [p.name for p in kept if p.stem in removed.split("|")]
    bad = [p.name for p in kept for line in p.read_text(encoding="utf-8").splitlines()
           if re.match(r"\s*(from|import) ", line) and pattern.search(line)]
    assert bad == []
