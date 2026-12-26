"""A restart with a picture_fix question open: the check lane and the runner both hold the answer.

The order of the two threads is forced: the answer is in and the restarted picture check finishes its
turn (Try again sends the picture back) before the runner's loop reads the answer. The runner must not
stop with an error.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U14")]

import harness as H  # noqa: E402
import u14_fakes as F  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.lanes import picture_check, pictures  # noqa: E402


def _rows(run):
    path = Path(run) / "decisions.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _start(runner, box):
    def go():
        try:
            box["end"] = runner.run()
        except BaseException as exc:  # noqa: BLE001 -- a raise here is the fault under test
            box["error"] = repr(exc)

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread


def test_a_restart_with_a_picture_question_open_and_try_again_never_stops_the_runner(tmp_path, monkeypatch):
    run = tmp_path / "run"
    F.make_deck(run, 1, copies=H.copies_for(1))
    F.isolate(monkeypatch, tmp_path)
    H.patch_pictures(monkeypatch)
    F.fast_clock(monkeypatch, 50)
    F.plug_in(monkeypatch, F.FakeKie())

    def make():
        return H.runner_for(run, [F.feeder(), pictures, picture_check], H.FakeWriters(failing=[1]))

    first, box = make(), {}
    thread = _start(first, box)
    F.wait_for(lambda: bool(_rows(run)) and _rows(run)[-1]["state"] == "open")
    first.stop()
    thread.join(20)
    assert not thread.is_alive()

    second, box = make(), {}
    collect = second._collect_results

    def check_finishes_first(now):
        # The order of the two threads, forced: the answer is in and the check ends its turn first.
        try_ = second._active.get("picture_check/slide-001")
        if try_ is not None and _rows(run) and _rows(run)[-1]["state"] == "answered":
            try_.finished.wait(10)
        return collect(now)

    second._collect_results = check_finishes_first
    thread = _start(second, box)
    try:
        F.wait_for(lambda: "picture_check/slide-001" in second._active)
        Decisions(run).answer("picture_fix", "picture/slide-001", "B", answered_from="chat")
        F.wait_for(lambda: "error" in box or sum(row["state"] == "open" for row in _rows(run)) >= 2, limit=60)
        assert "error" not in box, box["error"]
        assert sum(row["state"] == "open" for row in _rows(run)) == 2
    finally:
        second.stop()
        thread.join(20)
    assert not thread.is_alive()
