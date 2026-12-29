#!/usr/bin/env python3
"""FU-INTRO-MESSAGE tests: the one-time intro before question 1.

Run: python3 core/choice_card/intake_card/test_intro_message.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(os.path.dirname(HERE))
FACTORY = os.path.join(CORE, "intake_preflight", "factory.py")
sys.path.insert(0, CORE)
from choice_card.intake_card import intake_card as IC  # noqa: E402
from choice_card.intake_card import intro as INTRO  # noqa: E402
from choice_card.intake_card import questionnaire  # noqa: E402

EXPECTED = (
    "Turn your offer into a video dramatization with music that people actually feel.\n\n"
    "I'll ask about 9 short questions, and we handle the rest:\n"
    "- Write the story and script, with the song lyrics woven in\n"
    "- Create your characters (or bring back ones you've saved)\n"
    "- Compose an original song in the music style you choose\n"
    "- Create every image and build the storyboard, shot by shot\n"
    "- Make the video shots and lip-sync the singers\n"
    "- Edit it all together with captions and your call to action\n\n"
    "You approve the script, pick your favorite of 3 song versions, and sign off "
    "on the storyboard before any video is made. Longer videos also come with "
    "60- and 90-second clips for social media.\n\n"
    "Before we start: if your video uses KIE.ai or OpenRouter models, top up your "
    "credits there first so your video doesn't stop halfway.\n\n"
    "Let's start."
)
#: As shipped (engine_enabled on) a new chat is asked the 16 questions of questions.json.
EXPECTED_FILE = EXPECTED.replace("about 9 short", "about 16 short")


def card(*extra, expected_rc=0):
    r = subprocess.run([sys.executable, FACTORY, "card", "--step", *extra],
                       capture_output=True, text=True)
    assert r.returncode == expected_rc, (r.returncode, r.stdout, r.stderr)
    return r.stdout.rstrip("\n")


def _state():
    return os.path.join(tempfile.mkdtemp(), "run-state.json")


def test_text_matches_exact_wording():
    assert INTRO.INTRO == EXPECTED
    assert EXPECTED_FILE != EXPECTED
    assert INTRO.build(questionnaire.load_questions()["main_question_count"]) == EXPECTED_FILE


def test_intro_once_then_question_one_on_new_interactive_run():
    st = _state()
    first = card("--run-state-file", st)
    assert first == EXPECTED_FILE                  # intro, its own message
    assert "Question 1" not in first
    second = card("--run-state-file", st)          # next message is question 1
    assert second.startswith("Question 1 of 16 - ")
    assert second == questionnaire.conversation([])["message"]
    assert json.load(open(st))["intro_shown"] is True

def test_intro_once_then_question_one_on_the_purpose_card():
    st = _state()
    assert card("--purpose-flow", "--run-state-file", st) == EXPECTED
    second = card("--purpose-flow", "--run-state-file", st)
    assert second == IC.conversation([], purpose_flow=True)["message"]
    assert json.load(open(st))["intro_shown"] is True


def test_not_shown_on_resume_or_recap():
    st = _state()
    json.dump({"intro_shown": True, "keep": 1}, open(st, "w"))
    assert card("--run-state-file", st).startswith("Question 1 of ")   # resume
    for reply in IC.example_replies():
        message = card("--run-state-file", st, "--reply", reply)
    assert "Here is what you picked" in message
    assert json.load(open(st))["keep"] == 1                            # state kept


def test_not_shown_once_replies_exist():
    st = _state()                                  # fresh file, but no question was rendered
    message = card("--run-state-file", st, "--reply", IC.example_replies()[0], expected_rc=2)
    assert message.startswith("Question 1 of ")     # unseen answer cannot skip a question
    assert "Question 2 of " not in message and "Turn your offer" not in message
    saved = json.load(open(os.path.join(os.path.dirname(st), "intake-session.json")))
    assert saved["answers"] == {} and saved["events"] == [] and saved["done"] is False

def test_not_shown_once_replies_exist_on_the_purpose_card():
    st = _state()
    message = card("--purpose-flow", "--run-state-file", st, "--reply", "1", expected_rc=2)
    assert message.startswith("Question 1 of ")
    assert "Question 2 of " not in message and "Turn your offer" not in message
    saved = json.load(open(os.path.join(os.path.dirname(st), "intake-session.json")))
    assert saved["answer_records"] == {} and saved["done"] is False


def test_batch_and_cli_only_paths_unchanged():
    assert card() == IC.conversation([])["message"]                    # no run-state flag
    full = subprocess.run([sys.executable, FACTORY, "card"], capture_output=True, text=True).stdout
    assert full.rstrip("\n") == IC.render_card()
    assert "Turn your offer" not in full


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("PASS", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    print("%d failed" % fails)
    raise SystemExit(1 if fails else 0)
