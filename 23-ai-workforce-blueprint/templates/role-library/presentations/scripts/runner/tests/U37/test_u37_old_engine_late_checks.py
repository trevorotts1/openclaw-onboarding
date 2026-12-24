"""U37 (late): intake answers the pitch/content copy checks read later.

The old-engine start checks pass an offer deck with no method name and a
content deck whose substance stays nested; the copy-stage checks then refuse
forever. These tests drive both doors and run the REAL pitch check on a
hand-written fake slides copy carrying every beat it asks for, plus the real
build_deck _chk_mode.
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
import intake_bridge as bridge  # noqa: E402
import intake_writer as iw  # noqa: E402
import pitch_engines_check  # noqa: E402

NONE_WORDS = "It has no name. Go on without one."
SUBSTANCE = "The core idea from my existing material, in my own words."

FAKE_COPY = """## Slide 1
<!-- ARC: FELT_STAKES -->
3,285 mornings left. Every morning you wait is a morning you never get back.
## Slide 2
<!-- ARC: VILLAIN -->
The villain is doing it the old way.
## Slide 3
<!-- ARC: HERO PROMISE -->
The promise: a calm, clear result.
## Slide 4
<!-- ARC: NAMED_METHOD -->
The way we teach this, step by step.
## Slide 5
<!-- ARC: EXPECTATION -->
Clients see results in 8 weeks.
## Slide 6
<!-- ARC: COST_OF_INACTION -->
Staying stuck costs more every month.
## Slide 7
<!-- ARC: FINAL -->
The offer.
"""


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
}


def worker_record(answers):
    pre = {"REPRESENTATION_MIX": "100% of the stated audience",
           "AUDIENCE_COMPOSITION_NOTE": answers.get("audience", ""),
           "GROUNDED_CONTENT": answers.get("offer_name", ""), "VISUAL_MIX": "mix",
           "DARK_OK": False, "HOOK_SEED": "", "RUN_MODE": answers.get("run_mode", ""),
           "PRESENTATION_TYPE": answers["presentation_type"]}
    if "extracted_substance" in answers:
        pre["EXTRACTED_SUBSTANCE"] = answers["extracted_substance"]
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
              "source": "presentation-interview-app", "intake_session_id": "sess-u37-late",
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
    for key in ("PRESENTATION_REQUESTER_CHAT_ID", "ROUTE_PRES_REQUESTER_CHAT_ID",
                "MC_ROUTE_REQUESTER_CHAT_ID", "PRESENTATION_REQUESTER_CHANNEL",
                "PRESENTER_CHAT_ID", "PRESENTER_CHANNEL"):
        env.pop(key, None)
    env["PRESENTATION_REQUESTER_CHAT_ID"] = "test-chat"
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


def add_fake_copy(run_dir):
    copy_dir = run_dir / "working" / "copy"
    (copy_dir / "slides_copy.md").write_text(FAKE_COPY, encoding="utf-8")
    (copy_dir / "price_ladder.json").write_text(json.dumps({
        "rungs": [], "cost_of_inaction_slide": 6,
        "guarantee": {"statement": "", "guarantee_felt_frame": ""},
    }), encoding="utf-8")


def load_intake(run_dir):
    return json.loads((run_dir / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))


def assert_late_checks_clean(run_dir):
    add_fake_copy(run_dir)
    assert pitch_engines_check.run(run_dir) == []
    assert build_deck._chk_mode(run_dir) == ""


@pytest.mark.parametrize("named", ["The Momentum Method", NONE_WORDS])
def test_offer_deck_named_or_no_name_passes_pitch_copy_both_doors(tmp_path, named):
    answers = base_answers(**OFFER, named_methodology=named)
    for door, run_dir in (("page", page_run(tmp_path, "offer-page", answers)),
                          ("chat", chat_run(tmp_path, "offer-chat", answers))):
        intake = load_intake(run_dir)
        assert intake["pitch_included"] is True, door
        assert intake.get("named_methodology") == named, door
        assert intake.get("time_to_result") == "8 weeks", door
        assert build_deck._chk_pitch_flag(run_dir) == "", door
        assert_late_checks_clean(run_dir)


@pytest.mark.parametrize("source_kind", ["start_fresh", "upload_file"])
def test_content_deck_substance_at_root_both_start_cases_both_doors(tmp_path, source_kind):
    answers = base_answers(presentation_type="content_general",
                           source_kind=source_kind,
                           extracted_substance=SUBSTANCE)
    for door, run_dir in (("page", page_run(tmp_path, f"content-{source_kind}-page", answers)),
                          ("chat", chat_run(tmp_path, f"content-{source_kind}-chat", answers))):
        intake = load_intake(run_dir)
        assert intake.get("creation_mode") == "content_general", door
        assert intake.get("extracted_substance") == SUBSTANCE, door
        assert build_deck._chk_mode(run_dir) == "", door


def test_offer_deck_blank_name_is_incomplete_at_both_doors(tmp_path):
    answers = base_answers(**OFFER, named_methodology="")
    page_dir = tmp_path / "blank-page"
    page_dir.mkdir(parents=True)
    with pytest.raises(ValueError, match="NAMED_METHODOLOGY"):
        bridge._record_run_dir_files(page_dir, worker_record(answers), False)
    assert not (page_dir / "working" / "copy" / "intake.json").is_file()

    chat_dir = tmp_path / "blank-chat"
    chat_dir.mkdir(parents=True)
    proc = _run_driver(chat_dir, ["--next"])
    assert proc.returncode == 0, proc.stderr + proc.stdout
    q = json.loads(proc.stdout)
    refused = None
    guard = 0
    while q.get("question_id") and guard < 60 and refused is None:
        guard += 1
        qid = q["question_id"]
        if qid == "named_methodology":
            proc = _run_driver(chat_dir, ["--answer", qid, ""])
            assert proc.returncode == 1, proc.stdout + proc.stderr
            refused = proc.stdout
            break
        if qid in answers:
            answer = str(answers[qid])
        elif q.get("recommended") is not None:
            answer = str(q["recommended"])
        else:
            answer = ""
        proc = _run_driver(chat_dir, ["--answer", qid, answer])
        assert proc.returncode == 0, (qid, proc.stderr + proc.stdout)
        q = json.loads(proc.stdout)
    assert refused is not None, "chat never asked named_methodology"
    # plain words naming both choices: type a name, or the no-name words
    assert NONE_WORDS in refused
    assert "name" in refused.lower()


def test_deck_without_offer_is_not_asked_for_a_name(tmp_path):
    answers = base_answers()  # just_learn, no named_methodology at all
    for door, run_dir in (("page", page_run(tmp_path, "plain-page", answers)),
                          ("chat", chat_run(tmp_path, "plain-chat", answers))):
        intake = load_intake(run_dir)
        assert intake["pitch_included"] is False, door
        assert not str(intake.get("named_methodology") or "").strip(), door
        assert build_deck._chk_pitch_flag(run_dir) == "", door
