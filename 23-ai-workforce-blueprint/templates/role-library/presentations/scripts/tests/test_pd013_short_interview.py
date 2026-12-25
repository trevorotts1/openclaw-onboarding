"""PD-013 -- a short interview: pace first, models out of the client's way.

Superseded by the Presentation Dept spec. R25: "The mini app asks 12 to 20
plain questions, each with a recommended answer... No question that needs a
model id typed in." R57/U46: there is one question file
(`pages/questions.json`); the old chat bank (`deck-intake-questions.json`,
`question_sequence.py`, `upsell-questions.json`) is replaced by it. There is
no QUICK/IN-DEPTH axis, no `pitch_included`/`standard_mode`/`defaults_review`
turn, and no depth annotation in the new file, so every PD-013 bank/walk test
that pinned those shapes was removed with the bank. What survives untouched
here is the front-door qualification wording, which never read the bank.
"""
from __future__ import annotations

import json
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
TEMPLATES = SCRIPTS / "conversation_templates.json"


# ---------------------------------------------------------------------------
# the front-door qualification
# ---------------------------------------------------------------------------
def test_frontdoor_asks_one_qualification_question_and_keeps_the_old_wording():
    front = json.loads(TEMPLATES.read_text(encoding="utf-8"))["frontdoor"]
    assert front["qualification"] == [
        "You are here to have a presentation built, and it is OK for me to "
        "message you here about it — is that right?"]
    legacy = front["qualification_legacy"]
    assert len(legacy) >= 2
    assert any("you are here because you would like a presentation" in s
               for s in legacy)
    assert any("is it all right for us to keep this conversation going" in s
               for s in legacy)
