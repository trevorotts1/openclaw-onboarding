"""The two timed scripts still do, for the new runner, the part that the removed old engine's
presentation_job.py used to do: presentation-watchdog.sh restarts a lost watchdog twin
(python -m runner.scheduled twins), board-reconcile-sweep.sh moves a finished run's card to done
(python -m runner.scheduled board). With the old entry gone both scripts skip the old passes and
say so. No network, no paid call.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS)]

from runner import scheduled, watchdog  # noqa: E402

WATCHDOG = SCRIPTS / "presentation-watchdog.sh"
SWEEP = SCRIPTS / "board-reconcile-sweep.sh"

def _run_dir(root: Path, name: str, *, state_json: bool = False) -> Path:
    run_dir = root / name
    run_dir.mkdir(parents=True)
    (run_dir / "RUN.json").write_text(json.dumps({"run": name, "state": "working"}))
    (run_dir / "ledger.jsonl").write_text("")
    if state_json:
        (run_dir / "state.json").write_text(json.dumps({"job_id": "pj_old"}))
    return run_dir

# ---- which folders count -----------------------------------------------------------------------

def test_run_folders_finds_new_runs_only_and_leaves_shelves_and_old_runs_alone(tmp_path):
    root = tmp_path / "runs"
    one = _run_dir(root, "pres-one")
    shallow = tmp_path / "other"
    deep = _run_dir(shallow / "client" / "deck", "pres-two")
    _run_dir(root, "pres-old", state_json=True)
    _run_dir(root / "_parked", "pres-shelved")
    found = scheduled.run_folders([root, shallow], depth=3)
    assert found == [one.resolve(), deep.resolve()]

# ---- twins: only already-started runs are given one ---------------------------------------------

def test_keep_twin_skips_an_unstarted_folder_and_asks_ensure_once_for_a_started_one(tmp_path, monkeypatch):
    folder = _run_dir(tmp_path, "pres-one")
    assert scheduled.keep_twin(folder) == "not started yet"
    (folder / watchdog.RUNNER_PID_FILE).write_text("123\n")
    calls = []
    monkeypatch.setattr(watchdog, "ensure_once", lambda run_dir: calls.append(run_dir) or {"action": "started"})
    assert scheduled.keep_twin(folder) == "twin started"
    assert calls == [folder]

# ---- board: a finished run closes its card; an unfinished one is left alone ---------------------

class _Board:
    def __init__(self, configured=True):
        self.configured = configured
        self.synced = []

    def board_config(self):
        return {"base_url": "https://cc.example.test"} if self.configured else None

    def _read_manifest(self, root):
        return {"cc_task_id": "task-1"}

    def ledger_says_done(self, root):
        return json.loads((Path(root) / "RUN.json").read_text())["state"] == "done"

    def sync_card(self, root):
        self.synced.append(Path(root))
        return True

def _install_board(monkeypatch, board):
    monkeypatch.setitem(sys.modules, "cc_board", board)

def test_close_card_moves_only_a_finished_young_run_with_a_card(tmp_path, monkeypatch):
    board = _Board()
    _install_board(monkeypatch, board)
    working = _run_dir(tmp_path, "pres-working")
    assert scheduled.close_card(working, 72) == "not finished"
    done = _run_dir(tmp_path, "pres-done")
    (done / "RUN.json").write_text(json.dumps({"run": "pres-done", "state": "done"}))
    assert scheduled.close_card(done, 72) == "card is done"
    assert board.synced == [done]
    old = _run_dir(tmp_path, "pres-old")
    (old / "RUN.json").write_text(json.dumps({"run": "pres-old", "state": "done"}))
    stamp = time.time() - 100 * 3600
    os.utime(old / "RUN.json", (stamp, stamp))
    assert scheduled.close_card(old, 72) == "too old to check"
    assert board.synced == [done]

def test_close_card_without_a_board_configured_says_so(tmp_path, monkeypatch):
    _install_board(monkeypatch, _Board(configured=False))
    done = _run_dir(tmp_path, "pres-done")
    (done / "RUN.json").write_text(json.dumps({"run": "pres-done", "state": "done"}))
    assert scheduled.close_card(done, 72) == "finished, no card to move"

# ---- the command line and the two scripts ------------------------------------------------------

def test_main_on_an_empty_root_exits_zero_and_names_the_roots(tmp_path, capsys):
    root = tmp_path / "runs"
    root.mkdir()
    assert scheduled.main(["twins", "--scan-root", str(root)]) == 0
    assert scheduled.main(["board", "--scan-root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "new runner twins: 0 run(s) checked, 0 failed" in out
    assert "new runner board: 0 run(s) checked, 0 failed" in out

def test_watchdog_runs_the_new_twin_pass_and_skips_the_removed_engine_with_a_line():
    text = WATCHDOG.read_text(encoding="utf-8")
    assert "python3 -m runner.scheduled twins" in text
    assert 'if [ ! -f "${SCRIPT_DIR}/presentation_job.py" ]; then' in text
    assert "[old engine] not installed" in text and "exit 0" in text
    # the twin pass must come before that skip, or no new run ever gets its twin back
    assert text.index("runner.scheduled twins") < text.index("[old engine] not installed")

def test_board_sweep_runs_the_new_board_pass_then_skips_the_removed_engine_with_a_line():
    text = SWEEP.read_text(encoding="utf-8")
    assert "python3 -m runner.scheduled board" in text
    assert "[old engine] not installed" in text
    assert 'if [ -f "${SCRIPT_DIR}/presentation_job.py" ]; then' in text
    # FIX 37 capture stays inside the old-engine branch, unchanged for a box that still has it
    assert "&& rc=0 || rc=$?" in text

def test_both_scripts_parse():
    for script, shell in ((WATCHDOG, "sh"), (SWEEP, "bash")):
        done = subprocess.run([shell, "-n", str(script)], capture_output=True, text=True, timeout=10)
        assert done.returncode == 0, done.stderr
