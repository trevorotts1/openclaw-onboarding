"""U46 operator route: drive_operator_contract answers the rows today's
driver asks (pages/questions.json, in the driver's order) until --complete.

On the base the route still synthesizes the old merged turn ids
(deck_type_source, resource_plan, ...) and the driver refuses the first
one out of order. Unknown ids and missing required answers stay refused
before any receipt, ledger or intake is written.
"""
import hashlib
import hmac
import json
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[7]
PRES = ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations"
APP = PRES / "intake" / "interview-app"
DRIVER = PRES / "scripts" / "deck-intake-driver.py"
SCRIPTS = PRES / "scripts"
_SECRET = "u46-operator-drive-test-secret"

sys.path.insert(0, str(APP / "bridge"))
sys.path.insert(0, str(SCRIPTS))
import intake_bridge as bridge  # noqa: E402
from presentation_job import resource_profile  # noqa: E402


def _sign(contract):
    canonical = json.dumps(contract, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False).encode("utf-8")
    return hmac.new(_SECRET.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _contract(answers):
    return {
        "version": 1, "source": "operator-delegated",
        "task_id": "task-u46-drive", "execution_id": "exec-u46-drive",
        "title": "Why bees matter",
        "presentation_type": "from_scratch", "run_mode": "standard",
        "workhorse_model": "deepseek-flash@deepseek-direct",
        "slide_count": 8, "pitch_included": False,
        "want_teleprompter": "yes", "want_speech_script": "yes",
        "want_audio_deliverable": "yes", "want_audio_demo": True,
        "want_ghl_upload": "no", "want_sales_checkout": "no",
        "want_vsl_page": "no",
        "deliverable_set": "PPTX", "delivery_destinations": ["PPTX"],
        "answers": answers,
    }


_FULL = {
    "topic": "Why bees matter",
    "audience": "garden club",
    "goal": "just_learn",
}


@pytest.fixture
def _launch_env_stubbed(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", _SECRET)
    monkeypatch.setattr(bridge, "_load_operator_launch_environment", lambda: {})
    profile_dir = tmp_path / "profile"
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(profile_dir))
    profile = resource_profile.new_profile()
    profile["providers"]["deepseek-direct"] = {
        "provider": "deepseek-direct", "presence": True,
        "detected": True, "wired_models": ["deepseek-flash"],
        "consented": True,
    }
    profile["model_plan"] = {
        "workhorse": {"provider": "deepseek-direct", "model": "deepseek-flash"},
        "reasoning": None, "judge": None, "thinking": None,
        "floor_waivers": [], "source": "interview",
    }
    resource_profile.save_profile(profile, profile_dir)


def test_operator_contract_drives_todays_driver_to_complete(tmp_path, _launch_env_stubbed):
    rd = tmp_path / "operator-run"
    contract = _contract(dict(_FULL))
    result = bridge.drive_operator_contract(
        contract, rd, driver_path=DRIVER, launch=False,
        receipt_hmac=_sign(contract))
    assert result["driver_complete"] is True
    intake = json.loads((rd / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    assert intake["presentation_type"] == "from_scratch"
    assert intake["deck_type"] == "webinar"
    assert intake["answers"]["topic"] == "Why bees matter"
    assert intake["answers"]["audience"] == "garden club"
    assert intake["answers"]["goal"] == "just_learn"
    assert intake["answers"]["run_mode"] == "standard"
    assert intake["answers"]["presentation_type"] == "from_scratch"
    # mapped from the contract's wants: script (teleprompter/speech) + voice (audio)
    assert intake["answers"]["deliverables"] == "script, voice"
    assert intake["pre_presentation_capture"]["RUN_MODE"] == "standard"
    ledger = json.loads((rd / "working" / "interview" / "intake_ledger.json").read_text(encoding="utf-8"))
    assert ledger["status"] == "complete"
    assert ledger["entries"]["topic"]["value"] == "Why bees matter"
    receipt = json.loads((rd / "working" / "interview" / "operator_contract.json").read_text(encoding="utf-8"))
    assert receipt["contract"]["task_id"] == contract["task_id"]


def test_missing_required_answer_is_refused_before_any_write(tmp_path, _launch_env_stubbed):
    rd = tmp_path / "missing-run"
    contract = _contract({})
    with pytest.raises(ValueError, match="missing required answers"):
        bridge.drive_operator_contract(
            contract, rd, driver_path=DRIVER, launch=False,
            receipt_hmac=_sign(contract))
    assert not (rd / "working" / "interview" / "operator_contract.json").exists()
    assert not (rd / "working" / "interview" / "intake_ledger.json").exists()
    assert not (rd / "working" / "copy" / "intake.json").exists()


def test_unknown_answer_id_is_refused_before_any_write(tmp_path, _launch_env_stubbed):
    rd = tmp_path / "unknown-run"
    contract = _contract({**_FULL, "unsupported_user_field": "x"})
    with pytest.raises(ValueError, match="unsupported answer keys"):
        bridge.drive_operator_contract(
            contract, rd, driver_path=DRIVER, launch=False,
            receipt_hmac=_sign(contract))
    assert not (rd / "working" / "interview" / "operator_contract.json").exists()
    assert not (rd / "working" / "interview" / "intake_ledger.json").exists()
