"""One actual decision per turn, including resumed and hosted interviews."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
DEPT = SCRIPTS.parent
ROOT = DEPT.parents[3]
APP = DEPT / "intake/interview-app"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DRIVER = load("atomic_driver", SCRIPTS / "deck-intake-driver.py")
BUILDER = load("atomic_payload", APP / "payload/build_questions_payload.py")
SCANNER = load("atomic_scanner", ROOT / "51-signature-presentation/scripts/intake_trace_check.py")


@pytest.fixture
def interview(tmp_path):
    env = dict(os.environ)
    env.update(PRESENTATION_RESOURCE_PROFILE_DIR=str(tmp_path / "profile"),
               PRESENTATION_CAPACITY_CONFIG_DIR=str(tmp_path / "profile"),
               PRESENTATION_PROVIDER_PROBES="0", PRESENTATION_MODEL_FRESHNESS="0")
    run = tmp_path / "run"
    run.mkdir()

    def call(*args, entry=SCRIPTS / "deck-intake-driver.py", ok=True):
        # PD-004b: a test may flip the intake-provenance switch on the real
        # process by setting it in os.environ (the driver reads it per run).
        call_env = dict(env)
        if "PRESENTATION_INTAKE_PROVENANCE" in os.environ:
            call_env["PRESENTATION_INTAKE_PROVENANCE"] = \
                os.environ["PRESENTATION_INTAKE_PROVENANCE"]
        result = subprocess.run([sys.executable, str(entry), "--run-dir", str(run), *args],
                                env=call_env, capture_output=True, text=True, timeout=20)
        if ok:
            assert result.returncode == 0, result.stdout + result.stderr
        return result, json.loads(result.stdout)

    return run, call


def ledger(run):
    return json.loads((run / "working/interview/intake_ledger.json").read_text())["entries"]


def test_every_asked_field_has_its_own_prompt_even_with_old_rollback_flag(monkeypatch):
    # R57: the one question file (pages/questions.json) replaced the old
    # bank; there is no session_budget/subfields shape any more. The promise
    # kept: every row is its own single question, whatever the rollback flag.
    schema = DRIVER.load_question_schema()
    monkeypatch.setenv("PRESENTATION_INTAKE_V2", "0")
    questions = DRIVER.get_questions(schema)
    assert [q["id"] for q in questions] == [q["id"] for q in
                                            sorted(schema["questions"],
                                                   key=lambda q: q.get("order", 999))]
    assert len({q["id"] for q in questions}) == len(questions)
    for q in questions:
        assert q["kind"] != "merged"
        assert "subfields" not in q
        assert q["prompt"].count("?") <= 1


@pytest.mark.parametrize("entry", [SCRIPTS / "deck-intake-driver.py", ROOT / "23-ai-workforce-blueprint/scripts/deck-intake-driver.py"])
def test_type_and_pitch_are_separate_questions(interview, entry):
    # R57/R25: pitch_included is a hidden derived row, never asked. The
    # separate-questions promise now reads in pages order: type -> topic ->
    # audience -> goal, one row per turn.
    run, call = interview
    _, first = call("--next", entry=entry)
    assert first["question_id"] == "presentation_type"
    _, second = call("--answer", "presentation_type", "from_scratch", entry=entry)
    assert second["question_id"] == "topic"
    assert "pitch_included" not in ledger(run)
    _, third = call("--answer", "topic", "Build trust with owners", entry=entry)
    assert third["question_id"] == "audience"
    assert "pitch_included" not in ledger(run)
    _, same = call("--next", entry=entry)
    assert same["question_id"] == third["question_id"]
    _, fourth = call("--answer", "audience", "New business owners", entry=entry)
    assert fourth["question_id"] == "goal"


def test_individual_answers_do_not_invent_sibling_answers(interview):
    # R57: answers land in pages order, one row at a time. R25: the
    # *_declined_reason rows are gone ("no" is saved as "no") and the want_*
    # rows are hidden, derived from the deliverables tick -- so a sibling
    # want_* exists only as that derivation, never as an invented answer.
    run, call = interview
    call("--answer", "presentation_type", "from_scratch")
    call("--answer", "topic", "Build trust with owners")
    call("--answer", "audience", "New business owners")
    entries = ledger(run)
    assert entries["audience"]["value"] == "New business owners"
    assert "goal" not in entries
    assert "tone" not in entries
    assert "representation_mix" not in entries
    assert "audience_composition_note" not in entries
    assert "want_motion_graphics" not in entries
    assert "want_email_sequences" not in entries
    call("--answer", "goal", "just_learn")
    call("--answer", "tone", "Teacher")
    call("--answer", "duration_min", "45")
    call("--answer", "source_kind", "start_fresh")
    call("--answer", "people_in_pictures", "no_people")
    call("--answer", "brand_primary", "none")
    call("--answer", "deliverables", "script")
    entries = ledger(run)
    assert entries["want_motion_graphics"]["value"] == "no"
    assert entries["want_motion_graphics"]["source"] == "derived"
    assert not [k for k in entries if k.endswith("_declined_reason")]


def test_existing_merged_session_resumes_with_only_missing_fields(interview):
    # R57: no merged rows remain to resume from. A resumed session now seeds
    # the answered rows (presentation_type + its conditional recipient_name)
    # and only the missing fields are asked, in pages order.
    run, call = interview
    ledger_dir = run / "working" / "interview"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    now = "2026-01-01T00:00:00+00:00"
    (ledger_dir / "intake_ledger.json").write_text(json.dumps({
        "status": "in_progress",
        "entries": {
            "presentation_type": {"value": "content_personal", "validated": True,
                                  "source": "deck-intake-driver",
                                  "answered_at": now, "normalized": "content_personal",
                                  "answer": "content_personal"},
            "recipient_name": {"value": "Jordan", "validated": True,
                               "source": "deck-intake-driver",
                               "answered_at": now, "normalized": "Jordan",
                               "answer": "Jordan"},
        },
    }))
    _, next_q = call("--next")
    assert next_q["question_id"] == "topic"
    _, after_topic = call("--answer", "topic", "Build trust")
    assert after_topic["question_id"] == "audience"
    assert ledger(run)["recipient_name"]["value"] == "Jordan"
    # extracted_substance is only reached later (order 7.1, after source_kind
    # for content decks) -- a resumed session is not asked it early.
    assert "extracted_substance" not in ledger(run)


def test_derivations_and_consent_remain_typed(interview):
    # R25/R27: event_price/style_pick_auto rows are gone (look is picked
    # inside the interview). What remains typed: duration_min normalizes its
    # label word to the allowed value, and the hidden needs_offer derivation
    # is recorded as derived, never as a client answer.
    run, call = interview
    call("--answer", "presentation_type", "from_scratch")
    call("--answer", "topic", "Build trust with owners")
    call("--answer", "audience", "New business owners")
    call("--answer", "goal", "just_learn")
    entries = ledger(run)
    assert entries["needs_offer"]["value"] == "no"
    assert entries["needs_offer"]["source"] == "derived"
    call("--answer", "tone", "Teacher")
    call("--answer", "duration_min", "45 minutes")
    assert ledger(run)["duration_min"]["value"] == "45"
    assert ledger(run)["duration_min"]["normalized"] == "45"
    assert "slide_count" not in ledger(run)


def test_blank_optional_reply_preserves_an_existing_run_mode(interview):
    # run_mode is plan row order 32, reached in pages order. A blank reply
    # after it is answered is refused (required row / no longer the pending
    # turn) and the recorded value survives untouched.
    run, call = interview
    for qid, answer in (("presentation_type", "from_scratch"),
                        ("topic", "Build trust with owners"),
                        ("audience", "New business owners"),
                        ("goal", "just_learn"),
                        ("tone", "Teacher"),
                        ("duration_min", "45"),
                        ("source_kind", "start_fresh"),
                        ("people_in_pictures", "no_people"),
                        ("brand_primary", "none"),
                        ("deliverables", "script"),
                        ("client_notes", "no"),
                        ("look", "a"),
                        ("title", ""),
                        ("picture_model", "sunburst")):
        _, payload = call("--answer", qid, answer)
    assert payload["question_id"] == "run_mode"
    call("--answer", "run_mode", "ultra")
    blank, _ = call("--answer", "run_mode", "", ok=False)
    assert blank.returncode != 0
    assert ledger(run)["run_mode"]["value"] == "ultra"


def test_conditionals_are_individual_and_still_apply():
    by_id = {q["id"]: q for q in DRIVER.get_questions(DRIVER.load_question_schema())}
    for values, expected in [({"presentation_type": "from_scratch"}, False),
                             ({"presentation_type": "content_personal"}, True)]:
        assert DRIVER.should_ask(by_id["recipient_name"], values)[0] is expected
    # vip_tier (order 14.2) replaced the old vip_price conditional: it is a
    # switch row gated only on needs_offer=yes.
    assert not DRIVER.should_ask(by_id["vip_tier"], {"needs_offer": "no"})[0]
    assert DRIVER.should_ask(by_id["vip_tier"], {"needs_offer": "yes"})[0]
    # R25: the *_declined_reason rows are removed outright; a "no" is saved
    # as "no" with no waiver follow-up to ask.
    assert not [qid for qid in by_id if qid.endswith("_declined_reason")]
    # The shape behind those asks: conditional_on is the gate, recipient_name
    # is required when asked, vip_tier is an optional switch.
    assert by_id["recipient_name"]["required"] is True
    assert by_id["vip_tier"]["required"] is False
    assert "ask_if" not in by_id["vip_tier"]


def test_hosted_embedded_and_signature_prompts_are_single_questions():
    # R57: the hosted standard payload is built from the one question file
    # (build_pages_payload), not the retired curated bank list. The old
    # byte-equality pin against deployed-r2/public/index.html is dropped:
    # that deployed snapshot no longer matches pages/index.html at the base
    # (verified byte differ) and is not a file this test may change.
    embedded = json.loads((APP / "pages/questions.json").read_text())
    payload = BUILDER.build_pages_payload("atomic", embedded)
    signature = BUILDER.build_signature_payload("atomic", BUILDER.load_signature_spec(ROOT))
    for source in (payload, embedded, signature):
        for q in source["questions"]:
            assert q["prompt"].count("?") <= 1, q
            assert q["kind"] != "merged"
            assert "subfields" not in q


def test_custom_hosted_question_list_cannot_request_a_merged_parent():
    # R57: merged parents are gone; a custom list naming a non-row id (the
    # old merged goal_cta_feeling) refuses instead of minting a payload.
    specs, _, targets = BUILDER.load_specs(ROOT)
    with pytest.raises(ValueError):
        BUILDER.build_curated_payload("atomic", specs, ["goal_cta_feeling"], targets)


def test_scanner_rejects_compound_bank_prompts_and_accepts_atomic_questions():
    schema = DRIVER.load_question_schema()
    bank = SCANNER.load_bank_questions()
    opener = [{"role": "assistant", "text": "QUICK or IN-DEPTH?"},
              {"role": "owner", "text": "quick"}]
    for q in schema["questions"]:
        captures = [a for a in (q.get("subfields") or {}).values() if not a.get("derived")]
        if len(captures) > 1:
            result = SCANNER.scan_transcript(opener + [{"role": "assistant", "text": q["prompt"]}], bank)
            assert not result["pass"], q["id"]
            assert any(v["reason"] == "COMPOUND-BANK-PROMPT" for v in result["violations"])
    for q in DRIVER.get_questions(schema):
        result = SCANNER.scan_transcript(opener + [{"role": "assistant", "text": q["prompt"]}], bank)
        assert result["pass"], (q["id"], result)

    prompt = DRIVER.get_questions(schema)[0]["prompt"]
    assert not SCANNER.scan_transcript(opener + [
        {"role": "assistant", "text": prompt + " Which date works?"}], bank)["pass"]
    assert not SCANNER.scan_transcript(opener + [
        {"role": "assistant", "text": prompt},
        {"role": "assistant", "text": "What is the purpose of this presentation?"}], bank)["pass"]


WALK_VALUES = {"presentation_type": "from_scratch", "pitch_included": "yes",
               "duration_min": "45", "provider_plan": "use conservative default",
               "standard_mode": "QUICK", "run_mode": "standard",
               "event_price": "free", "price_mode": "straight", "final_price": "$97",
               "vip_tier": "no", "style_pick_auto": "no",
               "time_to_result": "about 2 weeks"}


def _walk_to_complete(call, values):
    """Answer the live turn gate until every question is answered; return the
    last (complete) question payload."""
    seen = []
    _, q = call("--next")
    for _ in range(80):
        if q.get("status") == "complete":
            break
        qid = q["question_id"]
        assert qid not in seen, (qid, seen)
        seen.append(qid)
        assert q["prompt"].count("?") <= 1
        if qid == "defaults_review":
            # PD-013: the QUICK review turn only clears on a plain acceptance,
            # and PD-004b refuses an acceptance that names no client message.
            _, q = call("--answer", qid, "good", "--owner-msg-id", "walk-1")
            continue
        if qid in values:
            answer = values[qid]
        elif qid.startswith("want_") or qid == "dark_ok" or qid == "logo_on_slides":
            answer = "no"
        elif qid in ("workhorse_model", "reasoning_model", "qc_model", "thinking_mode", "deepseek_variant", "openrouter_model", "ollama_plan"):
            answer = ""
        elif q.get("allowed_values"):
            answer = q["allowed_values"][0]
        else:
            answer = "Client supplied " + qid
        _, q = call("--answer", qid, answer)
    assert q["status"] == "complete", q
    return q


def test_real_cli_walk_completes_and_proves_a_single_question_transcript(interview, monkeypatch):
    # PD-004c: enforce is now the default, and this walk records no client
    # message ids -- it exercises the walk, so it asks for warn explicitly.
    monkeypatch.setenv("PRESENTATION_INTAKE_PROVENANCE", "warn")
    run, call = interview
    _walk_to_complete(call, WALK_VALUES)
    _, complete = call("--complete")
    assert complete["status"] == "complete"
    trace = json.loads((run / "working/interview/intake_transcript.json").read_text())
    bank = SCANNER.load_bank_questions()
    assert SCANNER.scan_transcript(trace["turns"], bank)["pass"]
    entries = ledger(run)
    # The writer's ledger keys answers by their lowercase pages row ids.
    for field in ("audience", "goal", "cta_action", "duration_min"):
        assert entries[field]["validated"] is True
    # R25: want_* rows are hidden derivations from the deliverables tick,
    # recorded lowercase with source "derived" -- never a default-acceptance
    # stamp, and there is no defaults_review row or *_declined_reason entry.
    assert entries["want_motion_graphics"]["validated"] is True
    assert entries["want_motion_graphics"]["value"] == "no"
    assert entries["want_motion_graphics"]["source"] == "derived"
    assert "defaults_review" not in entries
    assert not [k for k in entries if k.lower().endswith("_declined_reason")]

def test_complete_under_enforce_refuses_an_interview_with_no_message_ids(interview, monkeypatch):
    """PD-004b: the same real walk, under ENFORCE, cannot complete -- none of
    its answers names the client message it came from."""
    monkeypatch.setenv("PRESENTATION_INTAKE_PROVENANCE", "enforce")
    run, call = interview
    _walk_to_complete(call, WALK_VALUES)
    result, payload = call("--complete", ok=False)
    assert result.returncode == 6, result.stdout + result.stderr
    assert payload["status"] == "unproven", result.stdout
    assert payload["mode"] == "enforce", result.stdout
    assert payload["unproven_questions"], result.stdout
    assert json.loads((run / "working/interview/intake_ledger.json").read_text()).get("complete") is not True
