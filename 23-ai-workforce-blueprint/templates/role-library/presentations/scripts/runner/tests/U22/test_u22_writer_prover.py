"""U22: the Signature answers as one signed block (AT62 b and c), and the writer
on the new question set."""
import base64
import importlib.util
import json
import os
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[8]
APP = ROOT / "23-ai-workforce-blueprint" / "templates" / "role-library" / "presentations" / "intake" / "interview-app"
PROVER_PATH = ROOT / "51-signature-presentation" / "scripts" / "prove_sp_intake.py"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(APP / "bridge"))
import intake_writer as iw  # noqa: E402
import intake_bridge as bridge  # noqa: E402

prover = _load(PROVER_PATH, "prove_sp_intake")


@pytest.fixture(autouse=True)
def _throwaway_key(monkeypatch):
    monkeypatch.setenv("PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY_ID", "u22-test-key")
    monkeypatch.setenv("PRESENTATION_SP_TURN_LEDGER_ROTATION_STARTED_AT", "2026-12-01T00:00:00Z")
    monkeypatch.delenv("PRESENTATION_SP_TURN_LEDGER_KEYS_FILE", raising=False)
    prover._rotation_state = None
    monkeypatch.setattr(iw, "_load_prover", lambda: prover)
    monkeypatch.setattr(prover, "_default_keys_file", lambda: None)


def tap(qid, value, **extra):
    rec = {"id": qid, "origin": "client", "value": value,
           "asked_at": "2026-12-23T10:00:00Z", "at": "2026-12-23T10:00:05Z"}
    rec.update(extra)
    return json.dumps(rec)


def signature_answers(every_draft_accepted=True):
    """The live worker's answer shape ({qid: value string}) for one Signature
    interview where every draft was accepted with one tap."""
    a = {
        "presentation_type": "signature", "needs_offer": "yes",
        "topic": "A calm home for busy families", "audience": "busy parents, 30 to 50",
        "goal": "buy_offer", "cta_action": "Buy my offer: https://example.test/offer",
        "tone": "Teacher + Storyteller", "duration_min": "90", "source_kind": "start_fresh",
        "people_in_pictures": "me_and_audience", "people_who": "match_audience",
        "brand_primary": "none", "deliverables": "script, voice, workbook, video, sales_checkout, vsl_page",
        "want_sales_checkout": "yes", "want_vsl_page": "yes", "want_email_sequences": "no",
        "want_motion_graphics": "no", "client_notes": "no",
        "offer_name": "The Calm Home Method", "final_price": "497",
        "offer_stack": "The 12 week calm home course. See results in 8 weeks",
        "proof": "None yet. Use my story instead.",
        "pain_points": "1. Too tired\n2. No routine\n3. Guilt",
        "story": "I was broke and scared. I learned to plan. Now my house is calm.",
        "teaching_steps": "1. Tidy at night\n2. Plan meals\n3. One family night",
        "signature_frame": "original", "look": "A",
        "title": "A Calm Home in 12 Weeks", "picture_model": "sunburst", "run_mode": "ultra",
        "pages_kind": "simple", "voice": "studio", "speech_speed_preference": "default",
        "pick_for_me": "yes", "transformation_promise": "Tired and scattered to calm and in control.",
        "named_methodology": "The Calm Home Method",
    }
    ref = "2026-12-23T10:00:05Z"
    drafted = {
        "client_notes": {"origin": "client", "value": "no", "shown": "No, go.", "button": "No, go."},
        "offer_name": {"origin": "client", "value": "The Calm Home Method"},
        "final_price": {"origin": "client", "value": "497"},
        "offer_stack": {"origin": "client", "value": a["offer_stack"]},
        "pain_points": {"origin": "client_confirmed", "value": a["pain_points"], "shown": a["pain_points"]},
        "story": {"origin": "client_confirmed", "value": a["story"], "shown": a["story"]},
        "teaching_steps": {"origin": "client_confirmed", "value": a["teaching_steps"], "shown": a["teaching_steps"]},
        "title": {"origin": "client_confirmed", "value": a["title"], "shown": a["title"],
                  "ideas": ["A Calm Home in 12 Weeks", "The Tidy House Turnaround", "Calm by Sunday"]},
        "named_methodology": {"origin": "client_confirmed", "value": a["named_methodology"],
                              "shown": a["named_methodology"],
                              "ideas": ["The Calm Home Method", "The Quiet House Plan", "The Tidy Turnaround"]},
    }
    for qid, rec in drafted.items():
        rec.setdefault("asked_at", "2026-12-23T10:00:00Z")
        rec.setdefault("at", ref)
        if not every_draft_accepted:
            rec["tapped"] = False
        a[qid + "_tap"] = json.dumps(rec)
    return a


def worker_record(answers):
    """What the live worker hands the bridge (deploy-r2 assembleValidatedIntake)."""
    pre = {"REPRESENTATION_MIX": "100% of the stated audience",
           "AUDIENCE_COMPOSITION_NOTE": answers.get("audience", ""),
           "GROUNDED_CONTENT": answers.get("offer_name", ""), "VISUAL_MIX": "mix",
           "DARK_OK": False, "HOOK_SEED": "", "RUN_MODE": answers.get("run_mode", ""),
           "PRESENTATION_TYPE": answers["presentation_type"]}
    brief = {"AUDIENCE": answers.get("audience", ""), "CTA_ACTION": answers.get("cta_action", ""),
             "TONE": answers.get("tone", ""), "DURATION_MIN": answers.get("duration_min", ""),
             "CLIENT_NOTES": answers.get("client_notes", "")}
    for qid, flag in (("want_sales_checkout", "WANT_SALES_CHECKOUT"), ("want_vsl_page", "WANT_VSL_PAGE"),
                      ("want_email_sequences", "WANT_EMAIL_SEQUENCES"),
                      ("want_motion_graphics", "WANT_MOTION_GRAPHICS")):
        pre[flag] = answers.get(qid, "")
    for qid, flag in (("offer_name", "OFFER_NAME"), ("final_price", "FINAL_PRICE"),
                      ("offer_stack", "OFFER_STACK"), ("proof", "PROOF_ASSETS"),
                      ("transformation_promise", "TRANSFORMATION_PROMISE"),
                      ("named_methodology", "NAMED_METHODOLOGY"), ("brand_primary", "BRAND_PRIMARY"),
                      ("time_to_result", "TIME_TO_RESULT")):
        if qid in answers:
            brief[flag] = answers[qid]
    return {"interview_confirmed": True, "target_talk_minutes": int(answers.get("duration_min", "45")),
            "recipient_name": answers.get("recipient_name", ""),
            "source": "presentation-interview-app", "intake_session_id": "sess-u22",
            "presentation_type": answers["presentation_type"],
            "deck_type": "signature_presentation" if answers["presentation_type"] == "signature" else "webinar",
            "creation_mode": "from_scratch", "presentation_mode": "general", "audience_mode": "STANDARD",
            "pre_presentation_capture": pre, "deck_brief": brief, "intake": {}, "answers": answers}


def write(run_dir, answers):
    return iw.write_intake_file(run_dir, worker_record(answers))


def test_at62b_a_signature_interview_of_accepted_drafts_passes_the_prover(tmp_path):
    write(tmp_path, signature_answers())
    sp = tmp_path / "working" / "copy" / "sp_intake.json"
    assert sp.is_file()
    failures = prover.evaluate(json.loads(sp.read_text(encoding="utf-8")))
    assert failures == []
    intake = json.loads((tmp_path / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    assert intake["signature_check"] == {"passed": True, "problems": []}
    assert intake["intake"]["speech_speed_preference"] == "default"
    assert "json" not in intake["intake"]
    assert "client_notes_tap" not in intake["answers"]
    assert intake["answer_taps"]["pain_points"]["origin"] == "client_confirmed"
    assert intake["pre_presentation_capture"]["REPRESENTATION_MIX"] == "100% of the stated audience"
    assert intake["deck_brief"]["TIME_TO_RESULT"] == "8 weeks"
    assert intake["intake"]["pick_for_me"] == "yes"


def test_at62c_an_answer_never_seen_or_tapped_fails_the_prover(tmp_path):
    answers = signature_answers()
    rec = json.loads(answers["pain_points_tap"])
    del rec["at"]
    answers["pain_points_tap"] = json.dumps(rec)
    write(tmp_path, answers)
    assert not (tmp_path / "working" / "copy" / "sp_intake.json").is_file()
    intake = json.loads((tmp_path / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    check = intake["signature_check"]
    assert check["passed"] is False
    assert any("q3" in msg for msg in check["problems"])


def test_at62c_an_answer_whose_tap_is_missing_entirely_fails(tmp_path):
    answers = signature_answers()
    del answers["teaching_steps_tap"]
    write(tmp_path, answers)
    assert not (tmp_path / "working" / "copy" / "sp_intake.json").is_file()
    check = json.loads((tmp_path / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))["signature_check"]
    assert check["passed"] is False and any("q5" in m for m in check["problems"])


def test_the_signature_block_is_signed_by_skill_51s_own_signer(monkeypatch, tmp_path):
    monkeypatch.setattr(prover, "sign_turn_ledger", lambda turns, deck_type, commit_id: {
        "turns": turns, "signature": prover._sign_turn_ledger(turns, deck_type, commit_id, key_value=b"wrong"),
        "key_id": "u22-test-key", "signed_at": "2026-12-23T10:00:00Z"})
    write(tmp_path, signature_answers())
    assert not (tmp_path / "working" / "copy" / "sp_intake.json").is_file()
    check = json.loads((tmp_path / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))["signature_check"]
    assert check["passed"] is False and any("signature" in m for m in check["problems"])


def test_people_who_is_the_representation_mix(tmp_path):
    answers = signature_answers()
    answers["people_who"] = "mostly_women"
    write(tmp_path, answers)
    intake = json.loads((tmp_path / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    assert intake["pre_presentation_capture"]["REPRESENTATION_MIX"] == "Mostly women"
    assert intake["derived_field_provenance"]["REPRESENTATION_MIX"]["source"] == "people_who"


def test_no_signing_key_writes_nothing_and_says_so(monkeypatch, tmp_path):
    monkeypatch.delenv("PRESENTATION_SP_TURN_LEDGER_CURRENT_KEY")
    prover._rotation_state = None
    with pytest.raises(iw.SignatureIntakeError):
        write(tmp_path, signature_answers())
    assert not (tmp_path / "working" / "copy").exists()


def test_bridge_writes_the_block_before_the_intake_and_then_unblocks(tmp_path):
    intake = worker_record(signature_answers())
    assert bridge._record_run_dir_files(tmp_path, intake, False) is True
    assert (tmp_path / "working" / "copy" / "sp_intake.json").is_file()
    assert (tmp_path / "working" / "interview" / "intake_ledger.json").is_file()
    # an old-set Signature intake keeps today's behaviour: no block, so the bridge asks in chat
    old_dir = tmp_path / "old"
    old = worker_record({
        "presentation_type": "signature", "offer_name": "X", "named_methodology": "M",
        "transformation_promise": "T", "time_to_result": "8w", "audience": "A", "cta_action": "buy",
        "tone": "Teacher", "final_price": "$1", "speech_speed_preference": "default",
        "want_sales_checkout": "yes", "want_vsl_page": "yes", "want_email_sequences": "no",
        "want_motion_graphics": "no", "duration_min": "45", "run_mode": "standard"})
    assert bridge._record_run_dir_files(old_dir, old, False) is True
    assert not (old_dir / "working" / "copy" / "sp_intake.json").is_file()


def _simple_answers():
    return {
        "presentation_type": "from_scratch", "needs_offer": "no", "topic": "Why bees matter",
        "audience": "garden club", "goal": "just_learn", "cta_action": "Just learn",
        "tone": "Teacher + Storyteller", "duration_min": "45", "source_kind": "start_fresh",
        "people_in_pictures": "no_people", "brand_primary": "none", "deliverables": "script, workbook",
        "want_sales_checkout": "no", "want_vsl_page": "no", "want_email_sequences": "no",
        "want_motion_graphics": "no", "client_notes": "no", "look": "A", "picture_model": "sunburst",
        "run_mode": "ultra", "pick_for_me": "yes",
        "transformation_promise": "Curious to sure how to help bees.",
        "named_methodology": "",
    }


def test_a_simple_deck_is_complete_without_offer_or_signature_fields(tmp_path):
    answers = _simple_answers()
    intake = worker_record(answers)
    intake.update({"deck_type": "webinar", "creation_mode": "from_scratch", "presentation_type": "from_scratch"})
    intake["pre_presentation_capture"]["PRESENTATION_TYPE"] = "from_scratch"
    for key in ("OFFER_NAME", "FINAL_PRICE", "OFFER_STACK", "PROOF_ASSETS"):
        intake["deck_brief"].pop(key, None)
    iw.write_intake_file(tmp_path, intake)
    saved = json.loads((tmp_path / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    assert saved["pre_presentation_capture"]["WANT_SALES_CHECKOUT"] == "no"
    assert saved["pre_presentation_capture"]["GROUNDED_CONTENT"] == "Why bees matter"
    assert "OFFER_NAME" not in saved["deck_brief"]


def test_the_required_list_follows_the_path():
    off = {"pre_presentation_capture": {"PRESENTATION_TYPE": "from_scratch"},
           "intake": {"goal": "just_learn"}}
    sell = {"pre_presentation_capture": {"PRESENTATION_TYPE": "from_scratch"},
            "intake": {"goal": "buy_offer"}}
    sig = {"pre_presentation_capture": {"PRESENTATION_TYPE": "signature"}, "intake": {"goal": "just_learn"}}
    assert "deck_brief.OFFER_NAME" not in iw.required_fields_for(off)
    assert "intake.json.story" not in iw.required_fields_for(off)
    assert "deck_brief.OFFER_NAME" in iw.required_fields_for(sell)
    assert "intake.json.story" not in iw.required_fields_for(sell)
    assert "deck_brief.OFFER_NAME" in iw.required_fields_for(sig)
    assert "intake.json.story" in iw.required_fields_for(sig)
    assert "deck_brief.TIME_TO_RESULT" not in iw.required_fields_for(sig)
    for goal in ("buy_offer", "book_call", "sign_up", "just_learn", "something_else"):
        rec = {"intake": {"goal": goal}, "pre_presentation_capture": {"PRESENTATION_TYPE": "signature"}}
        asked = set(iw.required_fields_for(rec))
        asks = set()
        for q in json.loads((APP / "pages" / "questions.json").read_text(encoding="utf-8"))["questions"]:
            so = q["storeOn"]
            asks.add("intake.json." + q["key"] if so == "intake.json"
                     else "intake.json." + so[len("intake."):] if so.startswith("intake.") else so)
        assert asked <= asks, goal

def test_an_old_set_record_keeps_its_own_required_list_and_transcript_copy(tmp_path):
    old = {"answers": {"offer_name": "X", "audience": "A"}, "deck_brief": {}}
    tr_path = iw.write_transcript(tmp_path, old)
    tr = json.loads(tr_path.read_text(encoding="utf-8"))
    by = {t["question_id"]: t["question"] for t in tr["turns"]}
    assert by["offer_name"] == "What are you selling at the end — the exact name of your product or offer?"
    assert iw.required_fields_for({"intake": {"goal": "make money"}}) == iw.REQUIRED_CANONICAL_FIELDS
