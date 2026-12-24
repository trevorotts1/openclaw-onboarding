"""U46/D6: the operator-contract answer check reads pages/questions.json.

The first accepted answer maps through the one question file (with the brief
alias); an unknown id is still refused before any receipt or intake write.
On the base both raise RuntimeError because the check reads the deleted bank.
"""
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[7]
PRES = ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations"
APP = PRES / "intake" / "interview-app"
DRIVER = PRES / "scripts" / "deck-intake-driver.py"

sys.path.insert(0, str(APP / "bridge"))
import intake_bridge as bridge  # noqa: E402


def _contract(answers):
    return {
        "version": 1, "source": "operator-delegated",
        "task_id": "task-d6", "execution_id": "exec-d6",
        "title": "D6 deck",
        "presentation_type": "from_scratch", "run_mode": "standard",
        "workhorse_model": "deepseek-flash@deepseek-direct",
        "slide_count": 8, "pitch_included": False,
        "want_teleprompter": "yes", "want_speech_script": "yes",
        "want_audio_deliverable": "yes", "want_audio_demo": True,
        "want_ghl_upload": "yes", "want_sales_checkout": "yes",
        "want_vsl_page": "yes",
        "deliverable_set": "PPTX", "delivery_destinations": ["PPTX"],
        "answers": answers,
    }


def test_first_accepted_answer_maps_through_pages_questions():
    mapped = bridge._operator_driver_answers(
        _contract({"topic": "Why bees matter", "brief": "operator notes"}), DRIVER)
    assert mapped == {"topic": "Why bees matter", "client_notes": "operator notes"}


def test_unknown_answer_id_is_refused_before_any_write(tmp_path):
    payload = _contract({"topic": "Why bees matter",
                         "unsupported_user_field": "must never reach the driver"})
    rd = tmp_path / "operator-run"
    with pytest.raises(ValueError, match="unsupported answer keys"):
        bridge.drive_operator_contract(payload, rd, driver_path=DRIVER, launch=False)
    assert not (rd / "working" / "interview" / "operator_contract.json").exists()
    assert not (rd / "working" / "interview" / "intake_ledger.json").exists()
