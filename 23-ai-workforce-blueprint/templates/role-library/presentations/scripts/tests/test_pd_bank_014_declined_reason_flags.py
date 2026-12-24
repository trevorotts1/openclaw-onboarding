"""PD-014: no "why not?" for options that default to no.

Superseded stronger: Presentation Dept spec R25 -- "No question about why
someone said no: the four "why don't you want it?" questions (sales and
checkout page, VSL page, email sequences, motion graphics) are removed, and
a "no" is saved as "no" (owner decision D4)." AT25: "A search of the
question file for the four `*_declined_reason` ids finds zero." The four
toggles are now hidden tick-derived rows on `deliverables` in
`pages/questions.json`; no bank row, subfield, waiver mapping or sequencer
projection for a declined reason exists to pin.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
PAGES_PATH = (SCRIPTS.parent / "intake" / "interview-app" / "pages"
              / "questions.json")

TOGGLES = {
    "want_sales_checkout": "sales_checkout",
    "want_vsl_page": "vsl_page",
    "want_email_sequences": "emails",
    "want_motion_graphics": "motion",
}


def _pages():
    return json.loads(PAGES_PATH.read_text(encoding="utf-8"))


def test_no_declined_reason_questions_exist_and_a_no_is_saved_as_no():
    rows = {q["id"]: q for q in _pages()["questions"]}
    assert not [qid for qid in rows if qid.endswith("_declined_reason")], \
        sorted(qid for qid in rows if qid.endswith("_declined_reason"))
    for toggle, tick in TOGGLES.items():
        row = rows[toggle]
        assert row["from_tick"] == tick, toggle
        assert row["allowed_values"] == ["yes", "no"], toggle
        assert row["required"] is True, toggle
        assert row["hidden"] is True, toggle
