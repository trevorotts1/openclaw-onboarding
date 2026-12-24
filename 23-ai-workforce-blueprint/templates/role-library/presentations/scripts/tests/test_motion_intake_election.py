#!/usr/bin/env python3
"""test_motion_intake_election.py -- Item 34 (FIX-PLAN) R5 acceptance for the

SUPERSEDED IN PART: Presentation Dept spec R25 removed all four
"why don't you want it?" questions ("a \"no\" is saved as \"no\"" -- D4;
AT25 searches the question file for `*_declined_reason` ids and finds
zero) and U46 removed both old banks. The definition class below now
pins the surviving pages toggle row (hidden, tick-derived from
`deliverables`) and the writer mirror for that toggle only. Every other
class in this file still guards live writer/projection/election code and
is unchanged.

motion graphics intake election (R1): T2 and T3 in full, T12 hosted-path
parity, and the three-state election fixture proof.

WHAT THIS PINS
--------------
Motion is the FOURTH upsell election, wired exactly like its three siblings
(sales_checkout, vsl_page, email_sequences):
  * want_motion_graphics (upsell order 7.8, required, block_gate, default
    "no": opt-in, asked every run) and motion_graphics_declined_reason
    (order 7.81, conditional on a "no", stored VERBATIM as the waiver's
    client_request_quote, no default, empty re-asked), defined in
    intake/upsell-questions.json and mirrored in
    intake/deck-intake-questions.json (subfields riding the growth_assets
    and decline_context turns; alias rows at orders 20.04 and 22.08);
  * the fourth waiver_field_mapping entry, motion_graphics, in both banks;
  * the hosted path: the pair lands in pre_presentation_capture through
    intake/interview-app/bridge/intake_writer.py (T12) and projects
    identically through presentation_job/resolve_intake.py from the
    nested, flat, and both ledger shapes;
  * the seam: a decline with the client's verbatim reason is the recorded
    motion_graphics waiver (T2); a decline WITHOUT a reason is recorded
    NOWHERE as a waiver (T3, pinned at the definition, writer, projection,
    and seam layers; the chat driver's --complete refusal itself is a
    parent-verification integration step, per build/B34-TESTPLAN.md).

COPY RULE PINNED HERE: the client-facing question must NOT promise the
pieces play inside PowerPoint (landed doctrine: PowerPoint playback is
UNVERIFIED). It promises the pieces are embedded in the deck file with
the designed slide as their still.

Unit-level, house style: flat file in tests/, SCRIPTS on sys.path, direct
function calls, no network, no spend, no media dependency (this file must
never skip). The mg036 suite covers the engine YES side
(test_election_default_no_and_capture_yes); this file is the missing
decline side plus the wiring.

ASSEMBLY-PREP UNION (recorded in build/B34-ITEM34.md): this file is the
staging lineage's suite, merged with the assertions the contribution
lineage's same-named suite carried that this one lacked (the generated
UI question set's conditional_on/storeOn for the reason, and the direct
writer-mirror pins). Everything else in the contribution suite was
already covered here, in several places more strictly.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))  # sibling test-module imports (house style)

import pytest  # noqa: E402

import build_deck  # noqa: E402
from presentation_job import defers  # noqa: E402
from presentation_job import motion as pm  # noqa: E402
from presentation_job import resolve_intake  # noqa: E402

PRESENTATIONS = SCRIPTS.parent
UPSELL_BANK = PRESENTATIONS / "intake" / "upsell-questions.json"
DECK_BANK = PRESENTATIONS / "intake" / "deck-intake-questions.json"
APP = PRESENTATIONS / "intake" / "interview-app"
CONTRACT_JSON = APP / "schema" / "intake_fields.json"

#: The verbatim waiver quote used across this file (and the exclusion
#: sibling): mixed case and punctuation on purpose -- any strip, lower,
#: or summarize mutation breaks byte equality.
REASON = "No thanks, our brand team handles ALL motion in-house."
VSL_REASON = "We don't have a video."

NESTED_DECLINE = {
    "pre_presentation_capture": {
        "WANT_MOTION_GRAPHICS": "no",
        "MOTION_GRAPHICS_DECLINED_REASON": REASON,
    },
    "waivers": [{"rule": "motion_graphics", "client_request_quote": REASON}],
}
WAIVER_ONLY_DECLINE = {
    "waivers": [{"rule": "motion_graphics", "client_request_quote": REASON}],
}
BARE_DECLINE = {"pre_presentation_capture": {"WANT_MOTION_GRAPHICS": "no"}}
BLANK_REASON = {
    "pre_presentation_capture": {
        "WANT_MOTION_GRAPHICS": "no",
        "MOTION_GRAPHICS_DECLINED_REASON": "   ",
    },
}


def _writer():
    bridge = str(APP / "bridge")
    if bridge not in sys.path:
        sys.path.insert(0, bridge)
    import intake_writer  # noqa: PLC0415

    return intake_writer


def _hosted_answers(**overrides):
    """An otherwise complete hosted answers map (the PRES-006 complete
    set plus every election answered)."""
    answers = {
        "presentation_type": "from_scratch",
        "offer_name": "The Momentum Method",
        "named_methodology": "The Three-Move Pipeline",
        "transformation_promise": "stuck -> closing",
        "time_to_result": "8 weeks",
        "audience": "women entrepreneurs, 35-55",
        "cta_action": "book a call",
        "tone": "Inspirational",
        "final_price": "$497",
        "speech_speed_preference": "default",
        "want_sales_checkout": "yes",
        "want_vsl_page": "no",
        "vsl_page_declined_reason": VSL_REASON,
        "want_email_sequences": "no",
        "email_sequences_declined_reason": "We run our own email list.",
        "want_motion_graphics": "yes",
        # PD-082b's contract-v2 talk length is fail-closed: the writer refuses a
        # record with no client-supplied duration. The complete hosted set
        # carries it, exactly as the page asks it.
        "duration_min": "30",
    }
    answers.update(overrides)
    return answers


def _still_run(tmp_path: Path, intake: dict) -> Path:
    run_dir = tmp_path / "run"
    (run_dir / "working" / "copy").mkdir(parents=True, exist_ok=True)
    (run_dir / "working" / "copy" / "intake.json").write_text(
        json.dumps(intake), encoding="utf-8")
    slides = [{"slide": 1, "scene": "scene-1",
               "copy": ["Northwind Co", "A still opening slide"]}]
    (run_dir / "working" / "copy" / "slides.json").write_text(
        json.dumps({"slides": slides}), encoding="utf-8")
    return run_dir


def _slides_of(run_dir: Path):
    obj = json.loads(
        (run_dir / "working" / "copy" / "slides.json").read_text(
            encoding="utf-8"))
    return obj["slides"] if isinstance(obj, dict) else obj


# ===========================================================================
# Definition shape (T3 arm 1; also T12 assertion 6, payload lockstep)
# ===========================================================================

class TestMotionQuestionDefinitions:
    """The motion election in the one question file (pages/questions.json).

    `want_motion_graphics` is a hidden tick-derived row under
    `deliverables` (from_tick "motion"): unticked saves "no", ticked saves
    "yes", and no declined-reason question follows either way (R25/D4).
    """

    @classmethod
    def setup_class(cls):
        cls.pages = json.loads(
            (APP / "pages" / "questions.json").read_text(encoding="utf-8"))
        cls.pq = {q["id"]: q for q in cls.pages["questions"]}

    def test_pages_toggle_shape(self):
        q = self.pq["want_motion_graphics"]
        assert q["from_tick"] == "motion"
        assert q["storeOn"] == "pre_presentation_capture.WANT_MOTION_GRAPHICS"
        assert q["required"] is True
        assert q["hidden"] is True
        assert q["allowed_values"] == ["yes", "no"]

    def test_pages_store_target_and_no_reason_row(self):
        assert self.pq["want_motion_graphics"]["storeOn"] == \
            "pre_presentation_capture.WANT_MOTION_GRAPHICS"
        assert "motion_graphics_declined_reason" not in self.pq, (
            "R25/D4: the declined-reason questions are removed; a 'no' is "
            "saved as 'no'")

    def test_question_copy_never_promises_powerpoint_playback(self):
        # Landed doctrine holds PowerPoint playback UNVERIFIED; neither the
        # toggle row nor the deliverables tick label may promise it.
        toggle = self.pq["want_motion_graphics"]
        deliverables = self.pq["deliverables"]
        text = (toggle.get("prompt", "") + " "
                + deliverables.get("value_labels", {}).get("motion", ""))
        assert "PowerPoint" not in text
        assert "play inside" not in text.lower()

    def test_fields_contract_rows(self):
        # The pages row carries the canonical storeOn for the toggle, and
        # (R25/D4) no declined-reason row exists beside it.
        q = self.pq["want_motion_graphics"]
        assert q["storeOn"] == "pre_presentation_capture.WANT_MOTION_GRAPHICS"
        assert q["from_tick"] == "motion"
        assert "motion_graphics_declined_reason" not in self.pq

    def test_writer_mirror_carries_the_toggle(self):
        iw = _writer()
        assert iw.ID_TO_FIELD["want_motion_graphics"] == \
            "WANT_MOTION_GRAPHICS"
        assert "WANT_MOTION_GRAPHICS" in iw.PRE_CAPTURE_FIELDS
        assert iw.CANONICAL_FIELD_PATHS["want_motion_graphics"] == \
            "pre_presentation_capture.WANT_MOTION_GRAPHICS"
        assert "pre_presentation_capture.WANT_MOTION_GRAPHICS" in \
            iw.REQUIRED_CANONICAL_FIELDS


# ===========================================================================
# T2 -- decline with verbatim reason, recorded as the motion_graphics waiver
# ===========================================================================

class TestMotionDeclineWithReason:
    def test_resolve_value_reads_the_capture_toggle(self):
        assert defers.resolve_intake_value(
            NESTED_DECLINE, "want_motion_graphics") == "no"

    def test_election_from_capture_is_a_recorded_decline(self):
        out = pm.election_for_run(Path("."), intake=NESTED_DECLINE)
        assert out == {"elected": False, "value": "no",
                       "source": "intake_capture"}

    def test_election_from_waiver_only_is_the_waiver(self):
        # The recorded waiver ALONE is the decline (defers resolution
        # step 4): this is the arm that proves the decline is recorded
        # AS the motion_graphics waiver, not merely as a toggle value.
        out = pm.election_for_run(Path("."), intake=WAIVER_ONLY_DECLINE)
        assert out == {"elected": False, "value": "no", "source": "waiver"}

    def test_waiver_quote_and_capture_reason_are_the_same_bytes(self):
        assert NESTED_DECLINE["waivers"][0]["client_request_quote"] == \
            REASON
        assert NESTED_DECLINE["pre_presentation_capture"][
            "MOTION_GRAPHICS_DECLINED_REASON"] == REASON

    def test_plan_on_declined_still_run_plans_nothing(self, tmp_path):
        run_dir = _still_run(tmp_path, NESTED_DECLINE)
        record, motion_media = build_deck.plan_motion_media(
            run_dir, _slides_of(run_dir))
        assert motion_media == {}
        assert record["election"] == {
            "field": "want_motion_graphics", "value": "no",
            "elected": False, "source": "intake_capture"}
        assert record["slides"] == []
        on_disk = json.loads(
            (run_dir / "working" / "checkpoints" / "motion.json")
            .read_text(encoding="utf-8"))
        assert on_disk["election"] == record["election"]
        manifest = json.loads(
            (run_dir / "working" / "checkpoints"
             / "slide_media_manifest.json").read_text(encoding="utf-8"))
        assert manifest["slides"] == []

    def test_declared_media_on_declined_run_degrades_not_elected(
            self, tmp_path):
        from test_mg036_motion_integration import media_block

        run_dir = _still_run(tmp_path, NESTED_DECLINE)
        slides = _slides_of(run_dir)
        slides[0]["media"] = media_block(1)
        record, motion_media = build_deck.plan_motion_media(
            run_dir, slides)
        assert motion_media == {}
        entry = record["slides"][0]
        assert entry["status"] == "degraded"
        assert entry["reason_code"] == pm.MOTION_NOT_ELECTED
        assert "_embed" not in entry


# ===========================================================================
# T3 -- decline without reason blocks completion (definition, writer,
# projection, and seam layers; the driver --complete refusal itself is a
# parent-verification integration step, per build/B34-TESTPLAN.md)
# ===========================================================================

class TestMotionDeclineWithoutReason:
    def test_writer_never_fabricates_a_reason(self):
        iw = _writer()
        intake = iw.assemble_intake(
            {"answers": _hosted_answers(want_motion_graphics="no")},
            run_id="RUNTEST")
        pre = intake["pre_presentation_capture"]
        assert pre["WANT_MOTION_GRAPHICS"] == "no"
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in pre
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in \
            intake.get("deck_brief", {})
        # The writer never authors a waiver.
        assert "waivers" not in intake

    def test_projection_of_missing_or_blank_reason_is_missing(self):
        # A MISSING reason projects as missing: nothing downstream can
        # mistake it for a recorded waiver.
        assert resolve_intake._resolve_upsell_capture(
            {}, BARE_DECLINE) == {"WANT_MOTION_GRAPHICS": "no"}
        # A BLANK (whitespace-only) reason projects verbatim, exactly
        # like the VSL pair's blank reason (parity, verified against
        # the sibling): the projection is a carrier, not a judge. The
        # fail-closed judgment lives at the waiver seam (asserted in
        # test_reasonless_decline_is_never_a_waiver_at_the_seam: a
        # blank capture reason never becomes a waiver record).
        blank_vsl = {"pre_presentation_capture": {
            "WANT_VSL_PAGE": "no", "VSL_PAGE_DECLINED_REASON": "   "}}
        assert resolve_intake._resolve_upsell_capture(
            {}, BLANK_REASON) == {
                "WANT_MOTION_GRAPHICS": "no",
                "MOTION_GRAPHICS_DECLINED_REASON": "   "}
        assert resolve_intake._resolve_upsell_capture(
            {}, blank_vsl) == {
                "WANT_VSL_PAGE": "no",
                "VSL_PAGE_DECLINED_REASON": "   "}

    def test_reasonless_decline_is_never_a_waiver_at_the_seam(self):
        out = pm.election_for_run(Path("."), intake=BARE_DECLINE)
        assert out["source"] == "intake_capture"  # answered, not waived
        assert "motion_graphics" not in defers._waiver_rules(BARE_DECLINE)
        assert "motion_graphics" not in defers._waiver_rules(BLANK_REASON)


# ===========================================================================
# T12 -- hosted-path parity (writer landing + projection parity)
# ===========================================================================

class TestMotionHostedParity:
    def test_writer_landing_no_with_reason_byte_for_byte(self):
        iw = _writer()
        intake = iw.assemble_intake(
            {"answers": _hosted_answers(
                want_motion_graphics="no",
                motion_graphics_declined_reason=REASON)},
            run_id="RUNTEST")
        pre = intake["pre_presentation_capture"]
        assert pre["WANT_MOTION_GRAPHICS"] == "no"
        assert pre["MOTION_GRAPHICS_DECLINED_REASON"] == REASON
        assert "WANT_MOTION_GRAPHICS" not in intake.get("deck_brief", {})
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in \
            intake.get("deck_brief", {})

    def test_writer_landing_yes_carries_no_reason(self):
        iw = _writer()
        intake = iw.assemble_intake(
            {"answers": _hosted_answers(want_motion_graphics="yes")},
            run_id="RUNTEST")
        pre = intake["pre_presentation_capture"]
        assert pre["WANT_MOTION_GRAPHICS"] == "yes"
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in pre

    def test_projection_nested_shape_matches_vsl_pair(self):
        intake = {"pre_presentation_capture": {
            "WANT_MOTION_GRAPHICS": "no",
            "MOTION_GRAPHICS_DECLINED_REASON": REASON,
            "WANT_VSL_PAGE": "no",
            "VSL_PAGE_DECLINED_REASON": VSL_REASON}}
        out = resolve_intake._resolve_upsell_capture({}, intake)
        assert out == {
            "WANT_MOTION_GRAPHICS": "no",
            "MOTION_GRAPHICS_DECLINED_REASON": REASON,
            "WANT_VSL_PAGE": "no",
            "VSL_PAGE_DECLINED_REASON": VSL_REASON}

    def test_projection_flat_shape_is_identical(self):
        flat = {"WANT_MOTION_GRAPHICS": "no",
                "MOTION_GRAPHICS_DECLINED_REASON": REASON,
                "WANT_VSL_PAGE": "no",
                "VSL_PAGE_DECLINED_REASON": VSL_REASON}
        nested = {"pre_presentation_capture": dict(flat)}
        assert resolve_intake._resolve_upsell_capture({}, flat) == \
            resolve_intake._resolve_upsell_capture({}, nested)

    def test_projection_both_ledger_dialects(self):
        entries_a = {
            "want_motion_graphics": {"value": "no"},
            "motion_graphics_declined_reason": {"value": REASON},
            "want_vsl_page": {"value": "no"},
            "vsl_page_declined_reason": {"value": VSL_REASON}}
        entries_b = {
            key: {"answer": val["value"], "normalized": val["value"]}
            for key, val in entries_a.items()}
        expected = {
            "WANT_MOTION_GRAPHICS": "no",
            "MOTION_GRAPHICS_DECLINED_REASON": REASON,
            "WANT_VSL_PAGE": "no",
            "VSL_PAGE_DECLINED_REASON": VSL_REASON}
        assert resolve_intake._resolve_upsell_capture(
            entries_a, {}) == expected
        assert resolve_intake._resolve_upsell_capture(
            entries_b, {}) == expected

    def test_writer_completeness_names_the_missing_toggle(self, tmp_path):
        iw = _writer()
        answers = _hosted_answers()
        del answers["want_motion_graphics"]
        intake = iw.assemble_intake({"answers": answers}, run_id="RUNTEST")
        with pytest.raises(iw.IntakeIncompleteError) as excinfo:
            iw.write_intake_file(tmp_path / "run", intake)
        assert "pre_presentation_capture.WANT_MOTION_GRAPHICS" in \
            str(excinfo.value)


# ===========================================================================
# The three-state election fixture proof (B34-TESTPLAN Section 7)
# ===========================================================================

class TestThreeStateElectionProof:
    def test_state_1_yes(self, tmp_path):
        iw = _writer()
        intake = iw.assemble_intake(
            {"answers": _hosted_answers(want_motion_graphics="yes")},
            run_id="RUNTEST")
        pre = intake["pre_presentation_capture"]
        assert pre["WANT_MOTION_GRAPHICS"] == "yes"
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in pre
        assert "waivers" not in intake

        chat = {"pre_presentation_capture": {"WANT_MOTION_GRAPHICS": "yes"}}
        assert resolve_intake._resolve_upsell_capture({}, chat) == \
            {"WANT_MOTION_GRAPHICS": "yes"}
        assert resolve_intake._resolve_upsell_capture(
            {}, {"WANT_MOTION_GRAPHICS": "yes"}) == \
            {"WANT_MOTION_GRAPHICS": "yes"}
        assert resolve_intake._resolve_upsell_capture(
            {"want_motion_graphics": {"value": "yes"}}, {}) == \
            {"WANT_MOTION_GRAPHICS": "yes"}

        assert defers.resolve_intake_value(
            chat, "want_motion_graphics") == "yes"
        assert pm.election_for_run(Path("."), intake=chat) == {
            "elected": True, "value": "yes", "source": "intake_capture"}
        assert "motion_graphics" not in defers._waiver_rules(chat)

        run_dir = _still_run(tmp_path, chat)
        record, _media = build_deck.plan_motion_media(
            run_dir, _slides_of(run_dir))
        assert record["election"] == {
            "field": "want_motion_graphics", "value": "yes",
            "elected": True, "source": "intake_capture"}
        assert record["slides"] == []

    def test_state_2_no_with_verbatim_reason(self, tmp_path):
        iw = _writer()
        intake = iw.assemble_intake(
            {"answers": _hosted_answers(
                want_motion_graphics="no",
                motion_graphics_declined_reason=REASON)},
            run_id="RUNTEST")
        pre = intake["pre_presentation_capture"]
        assert pre["WANT_MOTION_GRAPHICS"] == "no"
        assert pre["MOTION_GRAPHICS_DECLINED_REASON"] == REASON

        expected = {"WANT_MOTION_GRAPHICS": "no",
                    "MOTION_GRAPHICS_DECLINED_REASON": REASON}
        assert resolve_intake._resolve_upsell_capture(
            {}, NESTED_DECLINE) == expected
        flat = {"WANT_MOTION_GRAPHICS": "no",
                "MOTION_GRAPHICS_DECLINED_REASON": REASON}
        assert resolve_intake._resolve_upsell_capture({}, flat) == expected
        entries_a = {"want_motion_graphics": {"value": "no"},
                     "motion_graphics_declined_reason": {"value": REASON}}
        entries_b = {
            key: {"answer": val["value"], "normalized": val["value"]}
            for key, val in entries_a.items()}
        assert resolve_intake._resolve_upsell_capture(
            entries_a, {}) == expected
        assert resolve_intake._resolve_upsell_capture(
            entries_b, {}) == expected

        assert defers.resolve_intake_value(
            NESTED_DECLINE, "want_motion_graphics") == "no"
        assert pm.election_for_run(Path("."), intake=NESTED_DECLINE) == {
            "elected": False, "value": "no", "source": "intake_capture"}
        assert pm.election_for_run(
            Path("."), intake=WAIVER_ONLY_DECLINE)["source"] == "waiver"
        rules = defers._waiver_rules(NESTED_DECLINE)
        assert "motion_graphics" in rules

        run_dir = _still_run(tmp_path, NESTED_DECLINE)
        record, motion_media = build_deck.plan_motion_media(
            run_dir, _slides_of(run_dir))
        assert motion_media == {}
        assert record["election"]["elected"] is False
        assert record["slides"] == []

    def test_state_3_no_without_reason_is_blocked_not_waived(self):
        # Definition layer: TestMotionQuestionDefinitions above (the
        # block_gate + conditional_on + no-default shape that blocks
        # --complete). Writer, projection, and seam layers:
        iw = _writer()
        intake = iw.assemble_intake(
            {"answers": _hosted_answers(want_motion_graphics="no")},
            run_id="RUNTEST")
        pre = intake["pre_presentation_capture"]
        assert pre["WANT_MOTION_GRAPHICS"] == "no"
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in pre
        assert "MOTION_GRAPHICS_DECLINED_REASON" not in \
            intake.get("deck_brief", {})
        assert "waivers" not in intake

        assert resolve_intake._resolve_upsell_capture(
            {}, BARE_DECLINE) == {"WANT_MOTION_GRAPHICS": "no"}
        # Blank projects verbatim (VSL parity) but is never a waiver:
        # the seam asserts that below and in the T3 class.
        out = pm.election_for_run(Path("."), intake=BARE_DECLINE)
        assert out["source"] == "intake_capture"
        assert "motion_graphics" not in defers._waiver_rules(BARE_DECLINE)
        assert "motion_graphics" not in defers._waiver_rules(BLANK_REASON)

    def test_default_no_is_not_a_waiver(self):
        # Default, capture, and waiver are three different records of
        # "no"; only the waiver is a client decline with a reason.
        assert pm.election_for_run(Path("."), intake={}) == {
            "elected": False, "value": "no", "source": "default"}
