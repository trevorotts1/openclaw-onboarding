"""U15-AT22: one slide's picture fails its check forever.

The ledger shows the first render, 2 re-renders on the same maker and 1 on the other maker, then an
open picture_fix decision whose recommended choice is "Use this one" while the other 99 slides are
done. Two "Try again" answers add 3 renders each; the third decision has no "Try again".

Real runner, real ledger, real decisions module and U14's real pictures lane; fake KIE and fake
picture-reading model only (offline, no key, no paid call).
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
import u14_fakes as F  # noqa: E402
from runner.lanes import picture_check, pictures  # noqa: E402
from runner.ladder import AUTO_PICK_SECONDS, MAX_TRY_AGAIN  # noqa: E402

SLIDES = 100
FAILING = 7
FAILING_UNIT = "picture/slide-%03d" % FAILING
CHECK_UNIT = "picture_check/slide-%03d" % FAILING
FIRST = H.SUNBURST[0]
OTHER = H.FLARE[0]


def _decisions_for(run, unit):
    path = Path(run) / "decisions.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("id") == "picture_fix" and rec.get("unit") == unit:
            rows.append(rec)
    return rows


def _open_question(run, unit):
    rows = _decisions_for(run, unit)
    return rows[-1] if rows and rows[-1].get("state") == "open" else None


def _wait_open(run, unit, at_least):
    def ready():
        rows = _decisions_for(run, unit)
        return len(rows) >= at_least and rows[-1].get("state") == "open"
    F.wait_for(ready, limit=90)
    return _open_question(run, unit)


def _models(run, number):
    # the fake KIE is module-scoped by the fixture below
    return [job.model for job in KIE.starts(number)]


KIE = None


@pytest.fixture
def hundred(tmp_path, monkeypatch):
    """A 100-slide run with the failing slide's picture check in a real runner."""
    global KIE
    run = tmp_path / "run"
    copies = H.copies_for(SLIDES)
    F.make_deck(run, SLIDES, copies=copies)
    F.isolate(monkeypatch, tmp_path)
    H.patch_pictures(monkeypatch)
    F.fast_clock(monkeypatch, 50)
    KIE = F.plug_in(monkeypatch, F.FakeKie())
    writers = H.FakeWriters(failing=[FAILING], problems=[
        "The headline spells Blueprint wrong as Bluprint.",
        "The words are too small to read at a glance.",
    ])
    runner = H.runner_for(run, [F.feeder(), pictures, picture_check], writers)
    return {"run": run, "runner": runner, "writers": writers}


def _start(state):
    thread = threading.Thread(target=state["runner"].run, daemon=True)
    thread.start()
    state["thread"] = thread
    return thread


def _stop(state):
    state["runner"].stop()
    state["thread"].join(20)
    assert not state["thread"].is_alive(), "the runner stopped"


def _play(state):
    run = state["run"]
    _start(state)

    # --- first pass: 2 re-renders on the same maker, then 1 on the other maker ----------------
    q1 = _wait_open(run, FAILING_UNIT, 1)
    F.wait_for(lambda: all(
        H.units_json(run).get("picture_check/slide-%03d" % n, {}).get("state") == "done"
        for n in range(1, SLIDES + 1) if n != FAILING), limit=90)
    units = H.units_json(run)
    for n in range(1, SLIDES + 1):
        if n == FAILING:
            continue
        assert units["picture/slide-%03d" % n]["state"] == "done", n
        assert units["picture_check/slide-%03d" % n]["state"] == "done", n
    assert units[FAILING_UNIT]["state"] == "done"
    assert len([n for n in units if n.startswith("picture/")]) == SLIDES
    assert _models(run, FAILING) == [FIRST, FIRST, FIRST, OTHER], "2 + 1 re-renders after the first render"
    assert len(KIE.starts(FAILING)) == 4
    back = [line for line in F.ledger(run, event="failed") if line.get("redo") == FAILING_UNIT]
    assert len(back) == 3
    assert all(line["unit"] == CHECK_UNIT for line in back)
    assert any("Blueprint" in line["reason"] for line in back)
    assert len(F.ledger(run, FAILING_UNIT, "submitted")) == 4
    _check_question(q1, third=False)
    assert q1["recommended"] == "A" and q1["auto_pick_after_seconds"] == AUTO_PICK_SECONDS
    assert q1["person_only"] is False and q1["blocks"] == [FAILING_UNIT]
    assert q1["choices"][0]["label"] == "Use this one" and q1["choices"][0]["recommended"] is True
    assert q1["choices"][0]["image"] == "renders/slide-%03d.png" % FAILING
    assert [c["label"] for c in q1["choices"]] == ["Use this one", "Try again", "Let me change the words on this slide"]
    assert q1["question"].endswith("?")
    assert "Blueprint" in q1["question"] or "too small" in q1["question"]

    # --- first "Try again": 3 more renders (2 same maker + 1 other) -----------------------------
    H.answer_decision(run, q1, "Try again")  # answered by its label, as a chat reply
    q2 = _wait_open(run, FAILING_UNIT, 3)
    assert len(KIE.starts(FAILING)) == 7
    assert _models(run, FAILING) == [FIRST, FIRST, FIRST, OTHER, FIRST, FIRST, OTHER]
    assert len([line for line in F.ledger(run, event="failed") if line.get("redo") == FAILING_UNIT]) == 6
    assert len(F.ledger(run, FAILING_UNIT, "submitted")) == 7
    _check_question(q2, third=False)
    assert q2["choices"][1]["label"] == "Try again" and q2["person_only"] is False

    # --- second "Try again": 3 more renders, then the third question has no Try again ----------
    H.answer_decision(run, q2, "B")
    q3 = _wait_open(run, FAILING_UNIT, 5)
    assert len(KIE.starts(FAILING)) == 10
    assert _models(run, FAILING) == [FIRST, FIRST, FIRST, OTHER, FIRST, FIRST, OTHER, FIRST, FIRST, OTHER]
    assert len([line for line in F.ledger(run, event="failed") if line.get("redo") == FAILING_UNIT]) == 9
    assert len(F.ledger(run, FAILING_UNIT, "submitted")) == 10
    _check_question(q3, third=True)
    assert [c["label"] for c in q3["choices"]] == ["Use this one", "Let me change the words on this slide"]
    assert "try again" not in [c["label"].lower() for c in q3["choices"]]
    assert q3["person_only"] is True and q3["auto_pick_after_seconds"] is None
    assert q3["recommended"] == "A"

    # every other slide kept its first render and one check only
    for n in range(1, SLIDES + 1):
        if n != FAILING:
            assert len(KIE.starts(n)) == 1, n
    assert len([rec for rec in _decisions_for(run, FAILING_UNIT) if rec.get("state") == "open"]) == 3
    assert MAX_TRY_AGAIN == 2
    _stop(state)


def _check_question(question, *, third):
    assert question["id"] == "picture_fix"
    assert question["unit"] == FAILING_UNIT
    assert question["state"] == "open"
    assert question["blocks"] == [FAILING_UNIT]
    assert question["allow_typed_answer"] is True
    labels = [c["label"] for c in question["choices"]]
    assert labels[0] == "Use this one"
    if third:
        assert labels == ["Use this one", "Let me change the words on this slide"]
    else:
        assert labels == ["Use this one", "Try again", "Let me change the words on this slide"]
    assert question["recommended"] == "A"
    assert question["question"].endswith("?")
    assert "slide 7" in question["question"].lower()
    assert "/" not in question["question"] and "renders" not in question["question"]


def test_at22_the_fix_ladder_then_picture_fix_with_use_this_one_and_two_try_agains(hundred):
    _play(hundred)
