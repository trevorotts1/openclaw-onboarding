"""U37 (new): a REAL new-set intake passes TODAY'S engine start checks.

The switch stays on old, so every intake from the new page or the new chat
goes into the old engine. The existing U37 test proves the switch with a
stand-in engine; this test drives four real intakes through BOTH doors (page
bridge+writer, chat driver to --complete) and then runs the real checks:
resolve_intake, build_deck's _chk_intake/_chk_pitch_flag/_chk_motion_media,
pitch_engines_check, and the real email/sales/VSL gate resolvers.

Proof stops at the intake/start checks: the next engine steps (research
brief, copy, slides) are produced by later phases and can spend paid calls,
so they are not run here.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
PRES = SCRIPTS.parent
APP = PRES / "intake" / "interview-app"
DRIVER = SCRIPTS / "deck-intake-driver.py"

sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(APP / "bridge"))
import build_deck  # noqa: E402
import email_followup  # noqa: E402
import intake_bridge as bridge  # noqa: E402
import intake_writer as iw  # noqa: E402
import pitch_engines_check  # noqa: E402
import sales_checkout_builder  # noqa: E402
import vsl_builder  # noqa: E402
from presentation_job import resolve_intake  # noqa: E402
from presentation_job.defers import load_intake  # noqa: E402

REQUESTER_ENV = ("PRESENTATION_REQUESTER_CHAT_ID", "ROUTE_PRES_REQUESTER_CHAT_ID",
                 "MC_ROUTE_REQUESTER_CHAT_ID", "PRESENTATION_REQUESTER_CHANNEL",
                 "PRESENTER_CHAT_ID", "PRESENTER_CHANNEL")

SIX_QIDS = {
    "representation_mix": "REPRESENTATION_MIX",
    "audience_composition_note": "AUDIENCE_COMPOSITION_NOTE",
    "grounded_content": "GROUNDED_CONTENT",
    "visual_mix": "VISUAL_MIX",
    "dark_ok": "DARK_OK",
    "hook_seed": "HOOK_SEED",
}

REASON_FIELDS = {
    "WANT_SALES_CHECKOUT": "SALES_CHECKOUT_DECLINED_REASON",
    "WANT_VSL_PAGE": "VSL_PAGE_DECLINED_REASON",
    "WANT_EMAIL_SEQUENCES": "EMAIL_SEQUENCES_DECLINED_REASON",
    "WANT_MOTION_GRAPHICS": "MOTION_GRAPHICS_DECLINED_REASON",
}


def base_answers(**over):
    a = {
        "presentation_type": "from_scratch", "needs_offer": "no",
        "topic": "Why bees matter", "audience": "garden club",
        "goal": "just_learn", "cta_action": "Just learn",
        "tone": "Teacher + Storyteller", "duration_min": "45",
        "source_kind": "start_fresh",
        "people_in_pictures": "audience", "people_who": "mostly_women",
        "brand_primary": "none", "deliverables": "script, workbook",
        "want_sales_checkout": "no", "want_vsl_page": "no",
        "want_email_sequences": "no", "want_motion_graphics": "no",
        "client_notes": "no", "look": "a", "picture_model": "sunburst",
        "run_mode": "ultra", "pick_for_me": "no",
        "transformation_promise": "Curious to sure how to help bees.",
    }
    a.update(over)
    return a


OFFER = {
    "needs_offer": "yes", "goal": "buy_offer",
    "cta_action": "Buy my offer: https://example.test/offer",
    "offer_name": "The Momentum Method", "final_price": "497",
    "offer_stack": "The Momentum Method course. See results in 8 weeks",
    "proof": "None yet. Use my story instead.",
    # A deck with an offer must answer the method name (a name, or the
    # no-name words); blank is refused at both doors now.
    "named_methodology": "The Momentum Method",
}

ALL_TICKED = {
    "deliverables": "script, voice, workbook, infographic, video, "
                    "sales_checkout, vsl_page, emails, motion",
    "want_sales_checkout": "yes", "want_vsl_page": "yes",
    "want_email_sequences": "yes", "want_motion_graphics": "yes",
    "pages_kind": "simple", "voice": "studio",
    "speech_speed_preference": "default",
}

SCENARIOS = {
    "deck_only": (base_answers(), False, False),
    "everything_ticked": (base_answers(**OFFER, **ALL_TICKED), True, False),
    "deck_with_offer": (base_answers(**OFFER), True, False),
    "look_picked_for_me": (base_answers(pick_for_me="yes"), False, True),
}


def worker_record(answers):
    """What the live worker hands the bridge (shape pinned by U22 tests)."""
    pre = {"REPRESENTATION_MIX": "100% of the stated audience",
           "AUDIENCE_COMPOSITION_NOTE": answers.get("audience", ""),
           "GROUNDED_CONTENT": answers.get("offer_name", ""), "VISUAL_MIX": "mix",
           "DARK_OK": False, "HOOK_SEED": "", "RUN_MODE": answers.get("run_mode", ""),
           "PRESENTATION_TYPE": answers["presentation_type"]}
    brief = {"AUDIENCE": answers.get("audience", ""), "CTA_ACTION": answers.get("cta_action", ""),
             "TONE": answers.get("tone", ""), "DURATION_MIN": answers.get("duration_min", ""),
             "CLIENT_NOTES": answers.get("client_notes", "")}
    for qid, flag in (("want_sales_checkout", "WANT_SALES_CHECKOUT"),
                      ("want_vsl_page", "WANT_VSL_PAGE"),
                      ("want_email_sequences", "WANT_EMAIL_SEQUENCES"),
                      ("want_motion_graphics", "WANT_MOTION_GRAPHICS")):
        pre[flag] = answers.get(qid, "")
    for qid, flag in (("offer_name", "OFFER_NAME"), ("final_price", "FINAL_PRICE"),
                      ("offer_stack", "OFFER_STACK"), ("proof", "PROOF_ASSETS"),
                      ("transformation_promise", "TRANSFORMATION_PROMISE"),
                      ("named_methodology", "NAMED_METHODOLOGY"),
                      ("brand_primary", "BRAND_PRIMARY")):
        if qid in answers:
            brief[flag] = answers[qid]
    record = {"interview_confirmed": True,
              "target_talk_minutes": int(answers.get("duration_min", "45")),
              "recipient_name": answers.get("recipient_name", ""),
              "source": "presentation-interview-app", "intake_session_id": "sess-u37",
              "requester_chat_id": "test-chat", "requester_channel": "test",
              "pre_presentation_capture": pre, "deck_brief": brief,
              "intake": {}, "answers": dict(answers)}
    record.update(iw.LEGACY_FIELD_MAPPING[answers["presentation_type"]])
    record["presentation_type"] = answers["presentation_type"]
    return record


def page_run(tmp_path, name, answers):
    run_dir = tmp_path / name
    run_dir.mkdir(parents=True)
    assert bridge._record_run_dir_files(run_dir, worker_record(answers), False) is True
    return run_dir


def _run_driver(run_dir, args):
    env = os.environ.copy()
    for key in REQUESTER_ENV:
        env.pop(key, None)
    # The chat door's upstream stamp: resolve_intake requires a requester
    # stamped by the dispatch step that owns the run (both doors).
    env["PRESENTATION_REQUESTER_CHAT_ID"] = "test-chat"
    # Scripted chat answers carry no client messages, so the PD-004b proof
    # at --complete cannot prove them; warn is its documented opt-in (U46).
    env.setdefault("PRESENTATION_INTAKE_PROVENANCE", "warn")
    return subprocess.run([sys.executable, str(DRIVER), "--run-dir", str(run_dir), *args],
                          capture_output=True, text=True, env=env, timeout=90)


def chat_run(tmp_path, name, answers):
    run_dir = tmp_path / name
    run_dir.mkdir(parents=True)
    proc = _run_driver(run_dir, ["--next"])
    assert proc.returncode == 0, proc.stderr + proc.stdout
    q = json.loads(proc.stdout)
    guard = 0
    while q.get("question_id") and guard < 60:
        guard += 1
        qid = q["question_id"]
        if qid in answers:
            answer = str(answers[qid])
        elif q.get("recommended") is not None:
            answer = str(q["recommended"])
        else:
            answer = ""
        proc = _run_driver(run_dir, ["--answer", qid, answer])
        assert proc.returncode == 0, (qid, proc.stderr + proc.stdout)
        q = json.loads(proc.stdout)
    proc = _run_driver(run_dir, ["--complete"])
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert json.loads(proc.stdout)["status"] == "complete"
    return run_dir


def assert_engine_accepts(run_dir, expect_pitch, expect_style_auto):
    intake_path = run_dir / "working" / "copy" / "intake.json"
    ledger_path = run_dir / "working" / "interview" / "intake_ledger.json"
    intake = json.loads(intake_path.read_text(encoding="utf-8"))

    resolved = resolve_intake.resolve(ledger_path, source="u37-test")
    assert resolved["presentation_type"] == intake["presentation_type"]

    assert build_deck._chk_intake(intake_path) == ""
    assert build_deck._chk_pitch_flag(run_dir) == ""
    assert intake["pitch_included"] is expect_pitch
    assert pitch_engines_check.run(run_dir) == []
    assert build_deck._chk_pitch(run_dir) == ""
    assert build_deck._chk_no_dark_slides(run_dir) == ""
    assert build_deck._chk_motion_media(run_dir) == ""

    if expect_style_auto:
        assert intake.get("style_pick_auto") is True
        assert load_intake(run_dir).get("style_pick_auto") is True
    else:
        assert intake.get("style_pick_auto") is not True

    pre = intake["pre_presentation_capture"]
    gates = {
        "WANT_EMAIL_SEQUENCES": (email_followup.resolve_email_gate(intake)["decision"],
                                 ("waived", "prepare")),
        "WANT_SALES_CHECKOUT": (sales_checkout_builder.resolve_sales_checkout_gate(intake)["decision"],
                                ("waived", "build")),
        "WANT_VSL_PAGE": (vsl_builder.resolve_vsl_gate(intake)["decision"],
                          ("waived", "build")),
    }
    for want_field, reason_field in REASON_FIELDS.items():
        want = pre.get(want_field)
        if want_field in gates:
            decision, allowed = gates[want_field]
            assert decision in allowed, (want_field, decision)
            assert decision == ("waived" if want == "no" else allowed[1])
        if want == "no":
            reason = str(pre.get(reason_field) or "")
            assert "not ticked" in reason and "no reason was asked" in reason, reason_field
        else:
            assert not str(pre.get(reason_field) or "").strip(), reason_field
    return intake


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_page_door_intake_passes_the_real_old_engine_checks(tmp_path, scenario):
    answers, expect_pitch, expect_auto = SCENARIOS[scenario]
    run_dir = page_run(tmp_path, f"page-{scenario}", answers)
    assert_engine_accepts(run_dir, expect_pitch, expect_auto)


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_chat_door_intake_passes_the_real_old_engine_checks(tmp_path, scenario):
    answers, expect_pitch, expect_auto = SCENARIOS[scenario]
    run_dir = chat_run(tmp_path, f"chat-{scenario}", answers)
    assert_engine_accepts(run_dir, expect_pitch, expect_auto)


def test_derived_ledger_entries_say_derived_and_a_hand_edit_is_refused(tmp_path):
    run_dir = page_run(tmp_path, "derived", base_answers())
    intake_path = run_dir / "working" / "copy" / "intake.json"
    ledger_path = run_dir / "working" / "interview" / "intake_ledger.json"
    intake = json.loads(intake_path.read_text(encoding="utf-8"))
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    pre = intake["pre_presentation_capture"]
    for qid, field in SIX_QIDS.items():
        entry = ledger["entries"][qid]
        assert entry["source"] == "derived", qid
        assert entry.get("derived_from"), qid
        assert qid not in intake["answers"], qid
        assert entry["value"] == pre[field], qid
    # Hand-edit afterwards: losing the validated flag is refused as today
    # (build_deck ledger consistency, _intake_provenance_gate).
    ledger["entries"]["visual_mix"]["validated"] = False
    ledger_path.write_text(json.dumps(ledger, indent=2), encoding="utf-8")
    refusal = build_deck._chk_intake(intake_path)
    assert refusal and "visual_mix" in refusal
