"""U46/D2R: operator simulator must not drop the ready condition.

pages_kind rule (questions.json order 33): ready=signature_pages AND
goal=buy_offer -> signature, else recommended simple. Chat has no helper
source, so ready counts as unmet in the operator simulator too. A contract
with goal=buy_offer, a sales page ticked, and no pages_kind answer must
therefore finish with pages_kind=simple; a contract that names pages_kind
itself keeps its own answer.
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
        "task_id": "task-u46-opready", "execution_id": "exec-u46-opready",
        "title": "Why bees matter",
        "presentation_type": "from_scratch", "run_mode": "standard",
        "workhorse_model": "deepseek-flash@deepseek-direct",
        "slide_count": 8, "pitch_included": False,
        "want_teleprompter": "yes", "want_speech_script": "yes",
        "want_audio_deliverable": "yes", "want_audio_demo": True,
        "want_ghl_upload": "no", "want_sales_checkout": "yes",
        "want_vsl_page": "no",
        "deliverable_set": "PPTX", "delivery_destinations": ["PPTX"],
        "answers": answers,
    }


_FULL = {
    "topic": "Why bees matter",
    "audience": "garden club",
    "goal": "buy_offer",
    "offer_name": "Bee course",
    "final_price": "$99",
    "offer_stack": "Course plus workbook",
    "time_to_result": "in about 2 weeks",
    "named_methodology": "The Bee Method",
    "transformation_promise": "A calm garden that keeps bees thriving.",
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


def _drive(tmp_path, name, answers):
    rd = tmp_path / name
    contract = _contract(dict(answers))
    result = bridge.drive_operator_contract(
        contract, rd, driver_path=DRIVER, launch=False,
        receipt_hmac=_sign(contract))
    assert result["driver_complete"] is True
    return json.loads((rd / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))


def _pages_kind(intake):
    if intake.get("pages_kind") is not None:
        return intake["pages_kind"]
    return (intake.get("answers") or {}).get("pages_kind")


def test_operator_pages_kind_ready_unmet_falls_back_to_simple(tmp_path, _launch_env_stubbed):
    intake = _drive(tmp_path, "opready-run", _FULL)
    answers = intake.get("answers") or {}
    # Sales tick reached the driver, so pages_kind was actually asked.
    assert "sales_checkout" in str(answers.get("deliverables") or intake.get("deliverables") or "")
    assert answers.get("goal") == "buy_offer"
    assert _pages_kind(intake) == "simple"
    # A contract naming pages_kind itself keeps its own answer.
    explicit = _drive(tmp_path, "opready-explicit-run", {**_FULL, "pages_kind": "signature"})
    assert _pages_kind(explicit) == "signature"
