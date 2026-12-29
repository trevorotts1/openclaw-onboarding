#!/usr/bin/env python3
"""The test_decks_go producer: the one place the six-test-deck price question is opened (04 Part 4).

    python3 tools/test_decks_go.py --run-dir DIR --per-picture 0.09635

Opens `test_decks_go` for the run, person only (the 15 minute timer never answers it), with the
one price number in its question: "The six test decks will cost about $X. Go?" Choices: A Go
(recommended), B Not yet. The run folder is the record: opened once; a second call returns the
same decision and opens nothing new. Nothing here starts a deck or spends money.

The six runs (Spec 02 R44): a 10-slide simple deck, a 40-slide selling deck with pages and video,
and a 100-slide Signature deck with everything, each through OpenClaw and through claude-nine.
Python 3.9; standard library only.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Optional

HERE = Path(__file__).resolve().parent
RUN_DIR = HERE.parent                       # .../presentations/scripts/runner
SCRIPTS = RUN_DIR.parent                    # .../presentations/scripts
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import interview_helpers, money  # noqa: E402
from runner.decisions import Decisions  # noqa: E402

DECISION_ID = "test_decks_go"
EVERYTHING = "script,voice,video,sales_checkout,vsl_page,workbook,infographic,emails,motion"
# The six runs of 02 R44, in their order (the door pair shares one price).
SIX = (
    {"run": "simple-10-openclaw", "slides": 10, "kind": "simple", "minutes": "8", "deliverables": ""},
    {"run": "simple-10-claude-nine", "slides": 10, "kind": "simple", "minutes": "8", "deliverables": ""},
    {"run": "selling-40-openclaw", "slides": 40, "kind": "selling", "minutes": "30",
     "deliverables": "video,sales_checkout,vsl_page"},
    {"run": "selling-40-claude-nine", "slides": 40, "kind": "selling", "minutes": "30",
     "deliverables": "video,sales_checkout,vsl_page"},
    {"run": "signature-100-openclaw", "slides": 100, "kind": "signature", "minutes": "77",
     "deliverables": EVERYTHING},
    {"run": "signature-100-claude-nine", "slides": 100, "kind": "signature", "minutes": "77",
     "deliverables": EVERYTHING},
)
CHOICES = ({"key": "A", "label": "Go"}, {"key": "B", "label": "Not yet"})
RECOMMENDED = "A"


def guess_for(spec: Mapping[str, Any], per_picture: float) -> float:
    """One run's cost guess in dollars: the R7 formula at the slide count the spec names."""
    answers = {"presentation_type": "signature" if spec["kind"] == "signature" else "from_scratch",
               "duration_min": spec["minutes"], "deliverables": spec["deliverables"],
               "teaching_steps": []}
    counts = interview_helpers.plan_counts(answers)
    return money.cost_guess(dataclasses.replace(counts, slides=int(spec["slides"])),
                            float(per_picture))


def price_total(per_picture: float) -> float:
    """The six runs' guesses summed into one number."""
    return round(sum(guess_for(spec, per_picture) for spec in SIX), 4)


def question_for(total: float) -> str:
    """The test_decks_go question, the one price number in plain words (04 Part 4)."""
    return "The six test decks will cost about $%.2f. Go?" % total


def open_test_decks_go(run_dir: Any, per_picture: float) -> dict:
    """Open test_decks_go once on the run; a second call returns the decision already there."""
    book = Decisions(Path(run_dir))
    existing = book.get(DECISION_ID, "run")
    if existing is not None:
        return existing
    made = book.open(DECISION_ID, "run", question_for(price_total(per_picture)),
                     [dict(choice) for choice in CHOICES], recommended=RECOMMENDED, blocks=[])
    return made.decision


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run-dir", required=True, help="the run folder that holds the decision")
    parser.add_argument("--per-picture", type=float, required=True,
                        help="today's price of one picture in dollars")
    args = parser.parse_args(argv)
    rec = open_test_decks_go(args.run_dir, args.per_picture)
    print(rec["question"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
