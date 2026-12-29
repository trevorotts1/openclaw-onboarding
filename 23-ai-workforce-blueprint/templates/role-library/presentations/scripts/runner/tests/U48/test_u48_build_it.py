"""U48: the build_it producer. Offline only: fake probes, the run folder is the only record."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import build_it  # noqa: E402
from runner.decisions import AlreadyAnswered, Decisions  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

BASE = datetime(2026, 12, 22, 21, 0, tzinfo=timezone(timedelta(hours=-5)))


def make_run(tmp_path, asked=("deck",)):
    path = tmp_path / "run"
    RunFolder.create(path, run="run-1", title="My talk", asked=list(asked))
    return path


def decision_lines(run_dir):
    path = Path(run_dir) / "decisions.jsonl"
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def test_build_it_waits_while_a_missing_tool_question_is_open(tmp_path):
    run_dir = make_run(tmp_path, asked=["deck"])
    assert build_it.open_build_it(run_dir, asked=["deck"], probe=lambda tool: True, now=BASE) is not None
    other = make_run(tmp_path / "blocked", asked=["video"])
    no_ffmpeg = lambda tool: tool != "ffmpeg"
    assert build_it.open_build_it(other, asked=["video"], probe=no_ffmpeg, now=BASE) is None
    assert [d["id"] for d in decision_lines(other)] == ["missing_tool"]
    # Once the missing tool is back the question opens, one button, no recommended choice.
    Decisions(other).answer("missing_tool", "video", "A", answered_from="page", now=BASE)
    opened = build_it.open_build_it(other, asked=["video"], probe=no_ffmpeg, now=BASE)
    assert opened is not None and opened["id"] == "build_it"
    assert opened["choices"] == [{"key": "build_it", "label": "Build it"}]
    assert opened["recommended"] is None and opened["person_only"] is True
    assert opened["auto_pick_after_seconds"] is None


def test_a_person_tap_records_build_it_and_a_second_tap_is_refused(tmp_path):
    run_dir = make_run(tmp_path)
    book = Decisions(run_dir)
    book.open("build_it", "run", build_it.QUESTION, [dict(c) for c in build_it.CHOICES],
              recommended=None, now=BASE)
    assert build_it.is_built(run_dir) is False
    # The timer never answers it.
    assert book.tick(now=BASE + timedelta(hours=1)) == []
    assert build_it.is_built(run_dir) is False
    answered = build_it.answer_build_it(run_dir, "page", now=BASE)
    assert answered["state"] == "answered" and answered["answer"] == "build_it"
    assert build_it.is_built(run_dir) is True
    try:
        build_it.answer_build_it(run_dir, "terminal", now=BASE)
        raise AssertionError("a second answer must be refused")
    except AlreadyAnswered:
        pass
