"""U46 operator contracts: old answer ids are translated in the bridge.

Command Center passes a contract's answers through word for word with the
ids of the bank that was live when the contract was issued. The sanitized
live shape (test_operator_contract_handoff.py) carries 17 ids that are not
rows of pages/questions.json, and the older merged shape (PD-107) carries
merged-turn ids. On the base both are refused as unsupported before any
write. After the fix each old answer lands in its row (same meaning, value
fits) or word for word in client_notes; a real unknown id is still refused
with nothing written; after --complete every entry keeps its
operator-contract source and receipt stamp; a tampered stamp is refused
at --complete (exit 6 path) exactly as on main.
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
_SECRET = "u46-compat-test-secret"

sys.path.insert(0, str(APP / "bridge"))
sys.path.insert(0, str(SCRIPTS))
import intake_bridge as bridge  # noqa: E402
from presentation_job import resource_profile  # noqa: E402


def _sign(contract):
    canonical = json.dumps(contract, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False).encode("utf-8")
    return hmac.new(_SECRET.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def _contract(answers, **top):
    contract = {
        "version": 1, "source": "operator-delegated",
        "task_id": "task-u46-compat", "execution_id": "exec-u46-compat",
        "title": "How the Presentation Department Works",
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
    contract.update(top)
    return contract


# The sanitized accepted live shape: every answer key of the stored
# contract, values sanitized (test_operator_contract_handoff.py).
_LIVE = {
    "audience_composition_note": "department leads and operators; no people in imagery",
    "transformation_promise": "No commercial transformation promise - informational demo",
    "cta_action": "Request or use the Presentation Department",
    "tone": "teacher",
    "representation_mix": "operators and department leads, uniform mix",
    "grounded_content": "the department itself and its SOPs; no named method",
    "goal": "Show the department end to end",
    "target_feeling": "Confident the department can be trusted",
    "primary_objection": "Distrust of unsourced claims",
    "hook_seed": "propose",
    "deadline": "2026-11-20",
    "visual_mix": "clean technical diagrams, minimal text",
    "dark_ok": "no",
    "logo_on_slides": "no",
    "standard_mode": "QUICK",
    "style_source": "create-new",
    "style_prefs": "navy and gold, clean technical diagrams",
    "brand_primary": "navy #0b1f3a",
    "style_pick_auto": "no",
    "speech_speed_preference": "default",
    "email_sequences_declined_reason": "Not requested for an informational demo",
    "motion_graphics_declined_reason": "Not requested for an informational demo",
    "audience": "general informational audience learning how to request and use the Presentation Department",
    "brief": "How the Presentation Department Works",
    "deck_type_source": "presentation_type: from_scratch; pitch_included: false",
    "mode": "general",
}

# The older merged-turn shape (test_pd107_operator_contract_flag.py).
_MERGED = {
    "audience_recipient_cast": (
        "recipient_name: General informational audience; "
        "audience: General informational audience learning how to use the Presentation Department; "
        "audience_composition_note: Department operators; "
        "representation_mix: mix"),
    "deadline_and_notes": (
        "deadline: no fixed deadline; "
        "client_notes: informational department demonstration"),
    "goal_cta_feeling": (
        "goal: Show how the department works; "
        "cta_action: Request or use the Presentation Department; "
        "target_feeling: confident"),
    "grounding_and_method": (
        "grounded_content: Department workflow and roles; "
        "named_methodology: none"),
    "interview_depth": "standard_mode: QUICK",
    "pitch_included": "no",
    "promise_objection_timing": (
        "transformation_promise: No commercial transformation promise; "
        "primary_objection: Is this real?; "
        "time_to_result: immediate"),
    "standard_mode": "QUICK",
    "style_and_brand": (
        "style_source: create-new; style_prefs: fresh clean-white; "
        "brand_primary: black; dark_ok: False; style_pick_auto: yes"),
    "visual_mix": "visual_mix: mix",
    "logo_placement": "logo_on_slides: False",
}


@pytest.fixture
def _env(tmp_path, monkeypatch):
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


def _saved_text(rd):
    intake = json.loads((rd / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    blob = "\n".join(str(v) for v in (intake.get("answers") or {}).values())
    return intake, blob


def _assert_every_answer_found(intake, blob, supplied):
    notes = str((intake.get("answers") or {}).get("client_notes") or "")
    for key, value in supplied.items():
        if key in ("mode", "pitch_included"):
            continue  # classification / receipt-only pseudo answers, kept in the signed receipt
        assert str(value) in blob or str(value).lower() in blob.lower(), (key, value)
    return notes


def test_live_shape_contract_completes_and_keeps_every_answer(tmp_path, _env):
    rd = tmp_path / "live-run"
    contract = _contract(dict(_LIVE), interview_depth="quick")
    result = bridge.drive_operator_contract(
        contract, rd, driver_path=DRIVER, launch=False, receipt_hmac=_sign(contract))
    assert result["driver_complete"] is True
    intake, blob = _saved_text(rd)
    notes = _assert_every_answer_found(intake, blob, _LIVE)
    # ids with no row today survive word for word in client_notes
    for key in ("audience_composition_note", "representation_mix", "grounded_content",
                "target_feeling", "primary_objection", "hook_seed", "deadline",
                "visual_mix", "dark_ok", "logo_on_slides", "standard_mode",
                "style_source", "style_prefs", "style_pick_auto",
                "email_sequences_declined_reason", "motion_graphics_declined_reason"):
        assert _LIVE[key] in notes, key
    # goal prose does not fit the goal enum: the row takes the recommended
    # value and the person's words stay in the notes
    assert intake["answers"]["goal"] == "book_call"
    assert _LIVE["goal"] in notes
    # the signed receipt keeps the contract's original bytes
    receipt = json.loads((rd / "working" / "interview" / "operator_contract.json").read_text(encoding="utf-8"))
    assert receipt["contract"]["answers"] == _LIVE


def test_older_merged_shape_completes_and_keeps_every_answer(tmp_path, _env):
    rd = tmp_path / "merged-run"
    contract = _contract(dict(_MERGED))
    result = bridge.drive_operator_contract(
        contract, rd, driver_path=DRIVER, launch=False, receipt_hmac=_sign(contract))
    assert result["driver_complete"] is True
    intake, blob = _saved_text(rd)
    notes = _assert_every_answer_found(intake, blob, _MERGED)
    for key, value in _MERGED.items():
        if key not in ("pitch_included",):
            assert value in notes or value in blob, key
    receipt = json.loads((rd / "working" / "interview" / "operator_contract.json").read_text(encoding="utf-8"))
    assert receipt["contract"]["answers"] == _MERGED


def test_unknown_id_still_refused_with_nothing_written(tmp_path, _env):
    rd = tmp_path / "unknown-run"
    contract = _contract({**_LIVE, "totally_made_up_old_thing": "x"})
    with pytest.raises(ValueError, match="unsupported answer keys"):
        bridge.drive_operator_contract(
            contract, rd, driver_path=DRIVER, launch=False, receipt_hmac=_sign(contract))
    assert not (rd / "working" / "interview" / "operator_contract.json").exists()
    assert not (rd / "working" / "interview" / "intake_ledger.json").exists()
    assert not (rd / "working" / "copy" / "intake.json").exists()


def test_completed_ledger_keeps_source_and_contract_stamp(tmp_path, _env):
    rd = tmp_path / "stamped-run"
    contract = _contract(dict(_LIVE), interview_depth="quick")
    bridge.drive_operator_contract(
        contract, rd, driver_path=DRIVER, launch=False, receipt_hmac=_sign(contract))
    receipt_sha = hashlib.sha256(
        (rd / "working" / "interview" / "operator_contract.json").read_bytes()).hexdigest()
    ledger = json.loads((rd / "working" / "interview" / "intake_ledger.json").read_text(encoding="utf-8"))
    for qid in ("topic", "audience", "goal", "run_mode", "RUN_MODE"):
        entry = ledger["entries"][qid]
        assert entry["source"] == "operator-contract", qid
        assert entry["contract_sha256"] == receipt_sha, qid


def test_tampered_stamp_is_refused_at_complete(tmp_path, _env, monkeypatch):
    rd = tmp_path / "tampered-run"
    contract = _contract(dict(_LIVE), interview_depth="quick")
    real_run = bridge.subprocess.run
    tampered = {"done": False}

    def tamper_then_complete(argv, *args, **kwargs):
        if (not tampered["done"] and "--complete" in argv):
            tampered["done"] = True
            path = rd / "working" / "interview" / "intake_ledger.json"
            ledger = json.loads(path.read_text(encoding="utf-8"))
            ledger["entries"]["topic"]["source"] = "operator-contract"
            ledger["entries"]["topic"]["contract_sha256"] = "0" * 64
            path.write_text(json.dumps(ledger, indent=2), encoding="utf-8")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(bridge.subprocess, "run", tamper_then_complete)
    with pytest.raises(RuntimeError, match="provenance refused"):
        bridge.drive_operator_contract(
            contract, rd, driver_path=DRIVER, launch=False, receipt_hmac=_sign(contract))
    assert tampered["done"] is True
    # the gate runs before the intake is written: no sealed intake, no completion
    assert not (rd / "working" / "copy" / "intake.json").exists()
    ledger = json.loads((rd / "working" / "interview" / "intake_ledger.json").read_text(encoding="utf-8"))
    assert ledger.get("status") != "complete"
