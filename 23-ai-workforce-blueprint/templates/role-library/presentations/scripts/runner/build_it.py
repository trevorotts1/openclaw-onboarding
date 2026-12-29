"""The build_it producer: open the one-button BUILD IT question once the plan is ready, and record the tap.

    opened = build_it.open_build_it(run_dir)      # None while the plan is not ready yet
    build_it.answer_build_it(run_dir, "page")     # the person tapped BUILD IT
    build_it.is_built(run_dir)                    # True once the person's own tap is recorded

The 04 Part 4 build_it decision has one button ("Build it") and no recommended choice, so the
15 minute timer never answers it (decisions.PERSON_ONLY). It opens only when
`preflight.Report.build_it_live` is True: a missing_tool question open means BUILD IT stays off.
"""
from __future__ import annotations

from typing import Any, Optional

from . import preflight
from .decisions import Decisions

DECISION_ID = "build_it"
UNIT = "run"
QUESTION = "Here is my plan. Build it?"
CHOICES = ({"key": "build_it", "label": "Build it"},)


def open_build_it(run_dir: Any, *, now: Any = None, asked: Any = None,
                  probe: Any = None) -> Optional[dict]:
    """Open the build_it question once when preflight is live; None when not ready or already opened."""
    book = Decisions(run_dir)
    if book.get(DECISION_ID, UNIT) is not None:
        return None
    report = preflight.check(run_dir, asked, probe=probe, now=now)
    if not report.build_it_live:
        return None
    return book.open(DECISION_ID, UNIT, QUESTION, [dict(choice) for choice in CHOICES],
                     recommended=None, blocks=(), now=now).decision


def answer_build_it(run_dir: Any, answered_from: str = "page", *, answered_by: str = "person",
                    now: Any = None) -> dict:
    """Record the person's BUILD IT tap. First answer wins; a second one raises AlreadyAnswered."""
    return Decisions(run_dir).answer(DECISION_ID, UNIT, "build_it",
                                     answered_from=answered_from, answered_by=answered_by, now=now)


def is_built(run_dir: Any) -> bool:
    """True only when the person's own tap (state answered, answer build_it) is recorded."""
    rec = Decisions(run_dir).get(DECISION_ID, UNIT)
    return bool(rec and rec.get("state") == "answered" and rec.get("answer") == "build_it")
