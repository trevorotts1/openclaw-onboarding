#!/usr/bin/env python3
"""Assemble the dept-format intake JSON from the app's answers.

The Presentation Interview app produces an intake record in the shape
build_deck.py's _chk_intake / _chk_mode and the canonical entry gates expect:

    working/copy/intake.json   (the deck brief: deck_brief.* fields, the six
                                mandatory pre_presentation_capture fields, the
                                derived legacy axis fields, the upsell flags)
    working/interview/intake_ledger.json  (the completed, turn-gated interview
                                record that GATE 0 / _intake_provenance_gate
                                require)

This module performs that assembly on the BOX, so the app's submission is
replayed through the same governed record the chat driver would have produced.
It is the WRITER half of the submit-trigger: intake_bridge.py (below) polls the
Worker, this writer stamps the run dir, then cc_board.ingest_deck_task opens the
kanban card — the presentation department start. No shortcuts: the deck can only
build through presentation-canonical-entry.sh's gates.

FIX 11 (hosted run mode): the app's client can declare ultra|standard|economy
and this writer persists it to the intake ledger under the RUN_MODE key, in
deck-intake-driver._record_run_mode's exact record shape, so
presentation-intake-poll.sh reads it with no poller change. Absence writes
nothing and the launcher default (standard) applies -- never ultra by default.
The interview-depth vocabulary (quick/in-depth) is REFUSED here naming both
axes: run mode is FIX 11 build policy, interview depth is FIX 30/36 intake
length, and the two never share a slot. See _RUN_MODE_SUBFIELD below.

FAIL-CLOSED on deck type (PRES-DEPT-FIX-REVIEW-2026-08-17.md Part 6 #3): this
module used to hardcode deck_type="webinar" (+ creation_mode/presentation_mode/
audience_mode) unconditionally, so a client who asked for a signature talk
silently got a webinar with "complete": true written on top of it -- a
fabricated answer made to look like an approved one. It no longer guesses.
deck_type is derived ONLY from a real `presentation_type` answer (see
_grounded_deck_type_fields()); when that answer is missing or unrecognized,
write_intake_file()/write_ledger() raise UngroundedDeckTypeError and write
NOTHING rather than mark an intake complete on a fabricated field. Full
routing through deck-intake-driver.py's presentation_type picker + turn
ledger + prove_sp_routing.py is the correct long-term fix and is deliberately
NOT implemented here -- see UngroundedDeckTypeError.__doc__.

Stdlib only. Run:
  python3 intake_writer.py --intake intake.json --run-dir /path/to/run
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import sys
from datetime import datetime, timezone

# The six mandatory pre_presentation_capture fields build_deck.py's
# _intake_provenance_gate requires (mirrored here for the non-driver path).
MANDATORY_PRE_CAPTURE = (
    "REPRESENTATION_MIX",
    "AUDIENCE_COMPOSITION_NOTE",
    "GROUNDED_CONTENT",
    "VISUAL_MIX",
    "DARK_OK",
    "HOOK_SEED",
)

#: The six mandatory fields' ledger question ids (build_deck.py's
#: _INTAKE_MANDATORY_FIELDS). None of the six is a page/chat row, so
#: write_ledger() stamps a derived entry for each (see there).
MANDATORY_QID_FIELDS = (
    ("representation_mix", "REPRESENTATION_MIX"),
    ("audience_composition_note", "AUDIENCE_COMPOSITION_NOTE"),
    ("grounded_content", "GROUNDED_CONTENT"),
    ("visual_mix", "VISUAL_MIX"),
    ("dark_ok", "DARK_OK"),
    ("hook_seed", "HOOK_SEED"),
)

# Item 13: the six MANDATORY_PRE_CAPTURE fields are DERIVED, never asked.
# Every record this writer assembles stamps derived_field_provenance for
# each of the six it synthesized (source answer or constant + the rule),
# so no consumer mistakes a synthesized value for something the client
# said. A field the client actually answered is NOT listed: it carries
# its own answer. The same map, word for word, is stamped by the hosted
# page (../pages/index.html) and the live worker
# (../deployed-r2/src/index.js assembleValidatedIntake).
_DERIVED_PRE_CAPTURE_PROVENANCE = {
    "REPRESENTATION_MIX": {"source": "audience", "rule": "Derived from the audience answer: the stated audience stands as the representation mix. No separate representation-mix question is asked."},
    "AUDIENCE_COMPOSITION_NOTE": {"source": "audience", "rule": "Derived from the audience answer, which doubles as the audience composition note. No separate composition question is asked."},
    "GROUNDED_CONTENT": {"source": "offer_name", "rule": "Derived from the offer name answer, the grounded content anchor. No separate grounded-content question is asked."},
    "VISUAL_MIX": {"source": "constant", "rule": "Fixed default 'mix'. No visual-mix question is asked."},
    "DARK_OK": {"source": "constant", "rule": "Fixed default false (light design). No dark-mode question is asked."},
    "HOOK_SEED": {"source": "transformation_promise", "rule": "Derived from the transformation promise answer, which seeds the hook. No separate hook question is asked."},
}


def _stamp_derived_provenance(record: dict) -> None:
    """Stamp derived_field_provenance on a frontend-shaped record.

    Keeps a provenance map the producer already stamped (the hosted page
    knows its own synthesis); otherwise derives one: each of the six
    fields present in pre_presentation_capture that no answer in the
    record maps to was synthesized by the producer.
    """
    if record.get("derived_field_provenance"):
        return
    pre = record.get("pre_presentation_capture") or {}
    if not isinstance(pre, dict):
        return
    answered_fields = set()
    for qid, v in (record.get("answers") or {}).items():
        if isinstance(v, dict):
            v = v.get("value", "")
        answered_fields.add(field_for(qid, v))
    provenance = {
        field: dict(spec)
        for field, spec in _DERIVED_PRE_CAPTURE_PROVENANCE.items()
        if field in pre and field not in answered_fields
    }
    if provenance:
        record["derived_field_provenance"] = provenance

# presentation_type -> {deck_type, creation_mode, presentation_mode,
# audience_mode}. Mirrors deck-intake-driver.py:LEGACY_FIELD_MAPPING /
# intake/deck-intake-questions.json's legacy_field_mapping -- THE SOURCE OF
# TRUTH for deck_type (same mirroring pattern as MANDATORY_PRE_CAPTURE above;
# this module runs standalone, stdlib only, so it cannot import the driver).
# presentation_type is the ONE client answer that legitimately determines
# these fields. Deliberately omits the driver table's "requires"/signature_
# source handling (recipient_name, extracted_substance, signature_source
# overrides) -- that is real intake-flow logic belonging to the driver
# integration named in UngroundedDeckTypeError.__doc__, not this patch.
LEGACY_FIELD_MAPPING = {
    "from_scratch": {
        "deck_type": "webinar",
        "creation_mode": "from_scratch",
        "presentation_mode": "general",
        "audience_mode": "STANDARD",
    },
    "content_personal": {
        "deck_type": "webinar",
        "creation_mode": "content_personal",
        "presentation_mode": "one-person",
        "audience_mode": "PERSONAL",
    },
    "content_general": {
        "deck_type": "webinar",
        "creation_mode": "content_general",
        "presentation_mode": "general",
        "audience_mode": "GENERAL",
    },
    "signature": {
        "deck_type": "signature_presentation",
        "creation_mode": "from_scratch",
        "presentation_mode": "general",
        "audience_mode": "STANDARD",
    },
}


class UngroundedDeckTypeError(RuntimeError):
    """Raised when deck_type/creation_mode/presentation_mode/audience_mode
    cannot be derived from an answer the client actually gave.

    FAIL CLOSED (PRES-DEPT-FIX-REVIEW-2026-08-17.md Part 6 #3): this is the
    replacement for the hardcoded deck_type="webinar" bug. When
    presentation_type was not actually answered -- note the interview app's
    current 12-question set (interview-app/pages/index.html QUESTIONS) never
    asks it, so today this ALWAYS raises for every real app submission --
    callers must not write any file claiming the intake is complete. A
    caller-supplied deck_type/presentation_type claim (e.g. the app
    frontend's own buildIntakePayload(), which separately hardcodes
    presentation_type: "from_scratch" in JS) is never trusted either; only
    the client's own answers are. Full routing through
    deck-intake-driver.py's presentation_type picker, its turn-gated ledger,
    and prove_sp_routing.py (--signature --sig-record) is the correct
    long-term fix and is deliberately NOT implemented here -- that is a real
    design task (turn-ledger shape reconciliation between the two sanctioned
    driver copies, a non-signature batch-record path that does not exist
    today) out of scope for this fail-closed patch. See
    PRES-DEPT-FIX-REVIEW-2026-08-17.md Part 6 #3.
    """


def _grounded_deck_type_fields(answers: dict) -> dict:
    """Derive {deck_type, creation_mode, presentation_mode, audience_mode,
    presentation_type} from the client's OWN presentation_type answer.

    Never defaults, never fabricates -- raises UngroundedDeckTypeError naming
    exactly what is missing/invalid when presentation_type was not answered
    or was answered with something unrecognized. This is the ONE function
    permitted to set these four fields; nothing else in this module may
    hardcode them.
    """
    raw = answers.get("presentation_type")
    if isinstance(raw, dict):
        raw = raw.get("value", "")
    raw = str(raw or "").strip()
    if not raw:
        raise UngroundedDeckTypeError(
            "no 'presentation_type' answer was captured in this intake -- "
            "cannot determine deck_type/creation_mode/presentation_mode/"
            "audience_mode. Refusing to default to webinar (or any other "
            "type). See UngroundedDeckTypeError.__doc__ for why and what to "
            "do instead."
        )
    if raw not in LEGACY_FIELD_MAPPING:
        raise UngroundedDeckTypeError(
            f"presentation_type answer {raw!r} is not one of "
            f"{sorted(LEGACY_FIELD_MAPPING)} -- refusing to guess a deck_type."
        )
    derived = dict(LEGACY_FIELD_MAPPING[raw])
    derived["presentation_type"] = raw
    return derived


def _require_grounded_deck_type(intake: dict) -> dict:
    """Validate -- and correct -- intake's deck-type axis against its OWN
    `answers`, in place.

    Called by both write_intake_file() and write_ledger() so the gate holds
    no matter which caller built `intake`: assemble_intake() below is NOT the
    only path into this module. intake_bridge.py's cmd_ingest() -- the real
    submit-trigger the app actually uses in production -- builds `intake`
    straight from the Worker payload and calls write_intake_file()/
    write_ledger() directly, never through assemble_intake(). Overwrites the
    four derived fields with the grounded values (never trusts whatever a
    caller pre-stamped there) so a stale or fabricated claim can never
    survive into a written file. Raises UngroundedDeckTypeError -- nothing is
    written -- if it cannot be grounded.
    """
    grounded = _grounded_deck_type_fields(intake.get("answers") or {})
    intake.update(grounded)
    return intake


# Question id -> intake.json field key (deck_brief section unless noted).
# Mirrors the canonical deck-intake-questions.json storeTarget mapping so the
# flat-answers fallback path produces the same keys the frontend-shaped path
# produces. Keys absent here are passed through uppercase.
ID_TO_FIELD = {
    "offer_name": "OFFER_NAME",
    "transformation_promise": "TRANSFORMATION_PROMISE",
    "audience": "AUDIENCE",
    "cta_action": "CTA_ACTION",
    "brand_primary": "BRAND_PRIMARY",
    "tone": "TONE",
    "final_price": "FINAL_PRICE",
    "price_mode": "PRICE_MODE",
    "goal": "GOAL",
    "target_feeling": "TARGET_FEELING",
    "hook_seed": "HOOK_SEED",
    "client_notes": "CLIENT_NOTES",
    "deadline": "DEADLINE",
    "slide_count": "SLIDE_COUNT",
    "delivery_destinations": "DELIVERY_DESTINATIONS",
    "primary_objection": "PRIMARY_OBJECTION",
    "proof_assets": "PROOF_ASSETS",
    "style_prefs": "STYLE_PREFS",
    # upsell yes-no (the sales/checkout + VSL questions) and the Skill 50
    # email-sequence election + its verbatim declined-reason waiver
    "want_sales_checkout": "WANT_SALES_CHECKOUT",
    "want_vsl_page": "WANT_VSL_PAGE",
    # U026 waiver follow-ups (FIX-PLAN Item 12): the client's VERBATIM
    # declined reasons. Mapped explicitly, like run_mode below, rather than
    # left to field_for()'s qid.upper() fallback, and carried in
    # PRE_CAPTURE_FIELDS so they land at their canonical
    # pre_presentation_capture.* home. Before this mapping existed, the
    # fallback produced the right key but PRE_CAPTURE_FIELDS did not contain
    # it, so the reason was filed into deck_brief -- a section neither
    # builder gate reads -- and a hosted "no" could never produce the
    # waiver the gates require. The value is the client's own words, stored
    # byte-for-byte: never inferred, never written by the assistant, and a
    # blank answer stays blank (the builder gates fail closed on it).
    "sales_checkout_declined_reason": "SALES_CHECKOUT_DECLINED_REASON",
    "vsl_page_declined_reason": "VSL_PAGE_DECLINED_REASON",
    "want_email_sequences": "WANT_EMAIL_SEQUENCES",
    "email_sequences_declined_reason": "EMAIL_SEQUENCES_DECLINED_REASON",
    # Item 34 motion graphics election + its verbatim declined-reason
    # waiver: same discipline as the pairs above (canonical home
    # pre_presentation_capture.*, value stored byte-for-byte).
    "want_motion_graphics": "WANT_MOTION_GRAPHICS",
    "motion_graphics_declined_reason": "MOTION_GRAPHICS_DECLINED_REASON",
    # speech speed lives flat on the intake record (not deck_brief)
    "speech_speed_preference": "speech_speed_preference",
    # FIX 11 (hosted path): the client's run-mode declaration. Mapped
    # explicitly rather than left to field_for()'s qid.upper() fallback so the
    # key is stated once, next to the PRE_CAPTURE_FIELDS entry that keeps it
    # OUT of deck_brief. See _RUN_MODE_* below.
    "run_mode": "RUN_MODE",
}

# Fields that land under pre_presentation_capture rather than deck_brief.
# RUN_MODE is here for a different reason than the upsell flags: it is an
# EXECUTION axis, not deck content, and deck-intake-questions.json's run_mode
# subfield says so in as many words ("Deliberately NOT in storeTarget -- a run
# mode is an execution axis, not deck content, so it stays out of
# working/copy/intake.json's deck_brief"). pre_presentation_capture.RUN_MODE is
# a location presentation-intake-poll.sh's read_run_mode() already reads
# (candidate 2), so this routing costs the poller no change.
# The DECLINED_REASON fields ride with their toggles (the two U026 upsell
# waivers, FIX-PLAN Item 12, the Skill 50 email election pair, Item 33c,
# and the Item 34 motion graphics election pair):
# pre_presentation_capture.* is their canonical home per
# upsell-questions.json's storeTarget and the PRES-006 contract, and it is
# the first location both builder gates read.
PRE_CAPTURE_FIELDS = {"WANT_SALES_CHECKOUT", "WANT_VSL_PAGE", "RUN_MODE",
                      "SALES_CHECKOUT_DECLINED_REASON",
                      "VSL_PAGE_DECLINED_REASON",
                      "WANT_EMAIL_SEQUENCES",
                      "EMAIL_SEQUENCES_DECLINED_REASON",
                      "WANT_MOTION_GRAPHICS",
                      "MOTION_GRAPHICS_DECLINED_REASON"}


# ===========================================================================
# PRES-006 — THE CANONICAL FIELD-PATH CONTRACT (box-side mirror)
# ===========================================================================
# schema/intake_fields.js is the SOURCE OF TRUTH for where every intake answer
# lives; tools/gen_ui_questions.mjs regenerates the UI and
# schema/intake_fields.json (the JSON projection) from it in one pass, and
# test_pres006_canonical_paths.py fails if THIS mirror stops matching that
# projection. The pre-contract defect: the hosted form stored the upsell flags
# under pre_presentation_capture.* (the storeTarget home every engine consumer
# — defers.py, resolve_intake.py, sales_checkout_builder.py, vsl_builder.py —
# reads) while both Workers' hand-copied REQUIRED_BRIEF_FIELDS arrays required
# them inside deck_brief, so every complete form payload was rejected 422 by
# its own backend. The canonical location is pre_presentation_capture.*
# (engine-consumer need), declared ONCE here and pinned to the contract.
INTAKE_CONTRACT_VERSION = 2
_CONTRACT_PROJECTION_RELPATH = (
    "schema/intake_fields.json")

#: canonical_path -> the field's own id (the answers{} key the app records).
CANONICAL_FIELD_PATHS = {
    "presentation_type": "pre_presentation_capture.PRESENTATION_TYPE",
    "duration_min": "deck_brief.DURATION_MIN",
    "recipient_name": "pre_presentation_capture.RECIPIENT_NAME",
    "extracted_substance": "pre_presentation_capture.EXTRACTED_SUBSTANCE",
    "offer_name": "deck_brief.OFFER_NAME",
    "named_methodology": "deck_brief.NAMED_METHODOLOGY",
    "transformation_promise": "deck_brief.TRANSFORMATION_PROMISE",
    "time_to_result": "deck_brief.TIME_TO_RESULT",
    "audience": "deck_brief.AUDIENCE",
    "cta_action": "deck_brief.CTA_ACTION",
    "brand_primary": "deck_brief.BRAND_PRIMARY",
    "image_links": "deck_brief.IMAGE_LINKS",
    "tone": "deck_brief.TONE",
    "final_price": "deck_brief.FINAL_PRICE",
    "speech_speed_preference": "intake.json.speech_speed_preference",
    "want_sales_checkout": "pre_presentation_capture.WANT_SALES_CHECKOUT",
    "sales_checkout_declined_reason":
        "pre_presentation_capture.SALES_CHECKOUT_DECLINED_REASON",
    "want_vsl_page": "pre_presentation_capture.WANT_VSL_PAGE",
    "vsl_page_declined_reason":
        "pre_presentation_capture.VSL_PAGE_DECLINED_REASON",
    "want_email_sequences": "pre_presentation_capture.WANT_EMAIL_SEQUENCES",
    "email_sequences_declined_reason":
        "pre_presentation_capture.EMAIL_SEQUENCES_DECLINED_REASON",
    "want_motion_graphics": "pre_presentation_capture.WANT_MOTION_GRAPHICS",
    "motion_graphics_declined_reason":
        "pre_presentation_capture.MOTION_GRAPHICS_DECLINED_REASON",
    "run_mode": "pre_presentation_capture.RUN_MODE",
    "ollama_plan": "pre_presentation_capture.OLLAMA_PLAN",
    "deepseek_variant": "pre_presentation_capture.DEEPSEEK_VARIANT",
    "openrouter_model": "pre_presentation_capture.OPENROUTER_MODEL",
    "client_notes": "deck_brief.CLIENT_NOTES",
    # The new question set (QUESTION_SET in schema/intake_contract.js).
    "topic": "intake.json.topic",
    "goal": "intake.json.goal",
    "needs_offer": "intake.json.needs_offer",
    "source_kind": "intake.json.source_kind",
    "people_in_pictures": "intake.json.people_in_pictures",
    "people_who": "intake.json.people_who",
    "deliverables": "intake.json.deliverables",
    "payment_plan": "deck_brief.PAYMENT_PLAN",
    "vip_tier": "deck_brief.VIP_TIER",
    "offer_stack": "deck_brief.OFFER_STACK",
    "proof": "deck_brief.PROOF_ASSETS",
    "pain_points": "intake.json.pain_points",
    "story": "intake.json.story",
    "teaching_steps": "intake.json.teaching_steps",
    "signature_frame": "intake.json.signature_frame",
    "look": "intake.json.look",
    "title": "intake.json.title",
    "picture_model": "intake.json.picture_model",
    "pages_kind": "intake.json.pages_kind",
    "voice": "intake.json.voice",
    "pick_for_me": "intake.json.pick_for_me",
    "plan_decisions": "intake.json.plan_decisions",
}

#: The canonical REQUIRED set. A "no"/"false" value is a REAL answer (a client
#: decline the engine gates on) and never counts as missing — only
#: absent/None/blank does. This mirrors schema/intake_fields.js's
#: required_fields; the mirror is pinned by test_pres006_canonical_paths.py.
REQUIRED_CANONICAL_FIELDS = (
    "deck_brief.OFFER_NAME",
    "deck_brief.NAMED_METHODOLOGY",
    "deck_brief.TRANSFORMATION_PROMISE",
    "deck_brief.TIME_TO_RESULT",
    "deck_brief.AUDIENCE",
    "deck_brief.CTA_ACTION",
    "deck_brief.TONE",
    "deck_brief.FINAL_PRICE",
    "pre_presentation_capture.PRESENTATION_TYPE",
    "pre_presentation_capture.WANT_SALES_CHECKOUT",
    "pre_presentation_capture.WANT_VSL_PAGE",
    "pre_presentation_capture.WANT_EMAIL_SEQUENCES",
    "pre_presentation_capture.WANT_MOTION_GRAPHICS",
)

#: The goal buttons. A record whose goal is one of them came from the new
#: question set; the old chat interview kept a goal as free text.
NEW_SET_GOALS = ("buy_offer", "book_call", "sign_up", "just_learn", "something_else")

#: What a new-set record must hold, by path (NEW_SET_REQUIRED in the contract).
#: For a deck with an offer the method name is required (a name, or the
#: person's own no-name words). The time to result is required only while
#: today's engine makes the decks and no time was stated -- see
#: validate_intake_completeness().
NEW_SET_REQUIRED = {
    "always": (
        "pre_presentation_capture.PRESENTATION_TYPE",
        "intake.json.topic",
        "deck_brief.AUDIENCE",
        "intake.json.goal",
        "deck_brief.CTA_ACTION",
        "deck_brief.TONE",
        "deck_brief.DURATION_MIN",
        "intake.json.deliverables",
        "pre_presentation_capture.WANT_SALES_CHECKOUT",
        "pre_presentation_capture.WANT_VSL_PAGE",
        "pre_presentation_capture.WANT_EMAIL_SEQUENCES",
        "pre_presentation_capture.WANT_MOTION_GRAPHICS",
    ),
    "offer": ("deck_brief.OFFER_NAME", "deck_brief.FINAL_PRICE", "deck_brief.OFFER_STACK",
              "deck_brief.NAMED_METHODOLOGY"),
    "signature": (
        "intake.json.title", "intake.json.pain_points", "intake.json.story",
        "intake.json.teaching_steps", "intake.json.signature_frame",
    ),
}

#: Version-aware legacy migration: version-1 records stored the upsell flags,
#: their declined reasons, and RUN_MODE in inconsistent locations. Each
#: canonical field's aliases, in the order the JS contract declares them. A
#: legacy alias is moved to the canonical path when the canonical path is
#: empty; a legacy value that CONTRADICTS a present canonical value refuses
#: the migration (never arbitrarily chosen). Pinned to
#: schema/intake_fields.js's legacy_aliases.
LEGACY_ALIASES = {
    "want_sales_checkout": ("deck_brief.WANT_SALES_CHECKOUT", "WANT_SALES_CHECKOUT"),
    "sales_checkout_declined_reason": (
        "deck_brief.SALES_CHECKOUT_DECLINED_REASON",
        "SALES_CHECKOUT_DECLINED_REASON"),
    "want_vsl_page": ("deck_brief.WANT_VSL_PAGE", "WANT_VSL_PAGE"),
    "vsl_page_declined_reason": (
        "deck_brief.VSL_PAGE_DECLINED_REASON",
        "VSL_PAGE_DECLINED_REASON"),
    "want_email_sequences": ("deck_brief.WANT_EMAIL_SEQUENCES", "WANT_EMAIL_SEQUENCES"),
    "email_sequences_declined_reason": (
        "deck_brief.EMAIL_SEQUENCES_DECLINED_REASON",
        "EMAIL_SEQUENCES_DECLINED_REASON"),
    "want_motion_graphics": ("deck_brief.WANT_MOTION_GRAPHICS", "WANT_MOTION_GRAPHICS"),
    "motion_graphics_declined_reason": (
        "deck_brief.MOTION_GRAPHICS_DECLINED_REASON",
        "MOTION_GRAPHICS_DECLINED_REASON"),
    "run_mode": ("deck_brief.RUN_MODE", "RUN_MODE", "run_mode"),
    "ollama_plan": ("OLLAMA_PLAN", "ollama_plan"),
    "deepseek_variant": ("DEEPSEEK_VARIANT", "deepseek_variant"),
    "openrouter_model": ("OPENROUTER_MODEL", "openrouter_model"),
    "presentation_type": ("deck_brief.PRESENTATION_TYPE", "PRESENTATION_TYPE"),
}

#: booleanish strings legacy records used, normalized during migration.
_LEGACY_BOOLEAN_NORMALIZATION = {"true": "yes", "false": "no"}


class ContractMigrationError(RuntimeError):
    """Raised when a legacy intake record carries CONTRADICTORY values for one
    canonical field — the same answer recorded in two places with different
    values. FAIL CLOSED, the module's standing discipline: the record is not
    migrated, nothing is written, and the error names BOTH values so a human
    resolves the record rather than the code guessing which one wins."""


class IntakeIncompleteError(RuntimeError):
    """Raised when a migrated intake still misses canonical REQUIRED fields.

    Distinguishes missing from answered-no: WANT_SALES_CHECKOUT="no" is a real
    answer (the engine's waiver gate needs it); WANT_SALES_CHECKOUT absent is
    missing. The error names the missing canonical paths."""


def _split_path(path: str) -> tuple:
    """'deck_brief.OFFER_NAME' -> ('deck_brief', 'OFFER_NAME');
    'intake.json.speech_speed_preference' -> ('intake',
    'speech_speed_preference') — the flat intake.json section is stored under
    the record key 'intake', so its canonical path maps to
    record['intake'][key]. A single-segment alias ('WANT_SALES_CHECKOUT',
    'run_mode') names a FLAT top-level key on the record."""
    if path.startswith("intake.json."):
        return ("intake", path[len("intake.json."):])
    parts = tuple(p for p in path.split(".") if p)
    if not parts:
        raise ValueError(f"malformed canonical path: {path!r}")
    return parts


def read_canonical(intake: dict, path: str):
    """Read one canonical field path. Returns the value, or None when absent.
    Absence and answered-no are DIFFERENT results here: an answered-no reads
    back as the string 'no'."""
    if not isinstance(intake, dict):
        return None
    parts = _split_path(path)
    obj = intake
    for part in parts:
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    if obj is None:
        return None
    if isinstance(obj, str) and not obj.strip():
        return None
    return obj


def _write_canonical(intake: dict, path: str, value) -> None:
    parts = _split_path(path)
    obj = intake
    for part in parts[:-1]:
        nxt = obj.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            obj[part] = nxt
        obj = nxt
    obj[parts[-1]] = value


def _delete_alias(intake: dict, alias: str) -> None:
    parts = _split_path(alias)
    obj = intake
    for part in parts[:-1]:
        if not isinstance(obj, dict):
            return
        obj = obj.get(part) or {}
    if isinstance(obj, dict):
        obj.pop(parts[-1], None)


def _same_answer(a, b) -> bool:
    """Normalize both sides (booleanish, case, surrounding whitespace) and
    compare — 'True' and 'yes' are the same answer; 'yes' and 'no' are not."""
    def norm(v):
        if isinstance(v, bool):
            return "yes" if v else "no"
        s = str(v).strip().lower()
        return _LEGACY_BOOLEAN_NORMALIZATION.get(s, s)
    return norm(a) == norm(b)


#: "in 8 weeks": a time the person stated in the offer list, never a guess.
_TIME_NUM = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)"
_TIME_UNIT = r"(?:day|week|month|hour|session)s?"
_DURATION = (r"(?:(?:just|only|about|under)\s+)?"
             + _TIME_NUM + r"[\s-]+" + _TIME_UNIT)
_STATED_TIME_RE = re.compile(r"\b(?:in|within)\s+(" + _DURATION + r")\b",
                             re.IGNORECASE)
#: "8 weeks to your first client": a bare duration tied to the result by "to".
#: A programme or access length ("12 weeks of calls") has no "to <result>", so
#: it never matches here.
_STATED_TIME_TO_RE = re.compile(
    r"\b(" + _DURATION + r")\s+(?:to|until)\s+[^.\n]{0,40}?"
    r"\b(?:clients?|results?|outcomes?|sales?|bookings?)\b", re.IGNORECASE)
#: "results after 30 days": the result named first, then "after <duration>".
_STATED_TIME_AFTER_RE = re.compile(
    r"\b(?:results?|outcomes?|first\s+client)\b[^.\n]{0,40}?"
    r"\bafter\s+(" + _DURATION + r")\b", re.IGNORECASE)

#: A duration in a direct answer to "How soon ...?" ("8 weeks", "about 2
#: weeks", "30 days", "three sessions"). Mirrors the copy check's duration
#: token, plus the word numbers a person naturally types.
_DURATION_RE = re.compile(
    r"\b" + _TIME_NUM + r"[\s-]*(?:day|week|month|hour|minute|session)s?\b",
    re.IGNORECASE)


def stated_time_duration(text):
    """The duration the person stated in `text`, or None. Only wordings that
    tie the time to the result count -- "12 weeks of calls" (programme or
    access length) is not a time to result and returns None."""
    s = str(text or "")
    for rx in (_STATED_TIME_RE, _STATED_TIME_TO_RE, _STATED_TIME_AFTER_RE):
        m = rx.search(s)
        if m:
            return m.group(1)
    return None


def has_time_duration(text) -> bool:
    """True when `text` holds a duration at all (the direct-answer check)."""
    return bool(_DURATION_RE.search(str(text or "")))


_ENGINE_SWITCH_MOD = None
_ENGINE_SWITCH_TRIED = False


def _engine_is_old() -> bool:
    """True while today's engine makes the decks, via runner/engine_switch.py
    (called, never edited). A box without that file keeps today's default:
    old -- the same default engine() itself applies when unset."""
    global _ENGINE_SWITCH_MOD, _ENGINE_SWITCH_TRIED
    if not _ENGINE_SWITCH_TRIED:
        _ENGINE_SWITCH_TRIED = True
        try:
            # The switch lives under presentations/scripts/runner/ on the
            # templates side; this file's canonical side has no scripts/, so
            # walk up to the first ancestor that reaches it.
            here = pathlib.Path(__file__).resolve().parent
            path = None
            for anc in (here, *here.parents):
                for cand in (anc / "scripts" / "runner" / "engine_switch.py",
                             anc / "templates" / "role-library" / "presentations"
                             / "scripts" / "runner" / "engine_switch.py"):
                    if cand.is_file():
                        path = cand
                        break
                if path is not None:
                    break
            if path is None:
                raise FileNotFoundError("engine_switch.py")
            spec = importlib.util.spec_from_file_location(
                "engine_switch_for_writer", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _ENGINE_SWITCH_MOD = mod
        except Exception:  # noqa: BLE001 -- missing switch file: old is the default
            _ENGINE_SWITCH_MOD = None
    if _ENGINE_SWITCH_MOD is None:
        return True
    return _ENGINE_SWITCH_MOD.engine() != "new"

_PEOPLE_WHO_WORDS = {"mostly_women": "Mostly women", "mostly_men": "Mostly men",
                     "even_mix": "An even mix of women and men"}

#: wanted flag -> its tick on question 10.
_WANT_TICKS = {"WANT_SALES_CHECKOUT": "sales_checkout", "WANT_VSL_PAGE": "vsl_page",
               "WANT_EMAIL_SEQUENCES": "emails", "WANT_MOTION_GRAPHICS": "motion"}


def _plain_answers(intake: dict) -> dict:
    """{qid: value} from answers that are plain values or {"value": ...}."""
    return {qid: (v.get("value", "") if isinstance(v, dict) else v)
            for qid, v in (intake.get("answers") or {}).items()}


def _settle_new_set(intake: dict) -> None:
    """Put a new-set record's answers in their canonical places, once.

    The live worker files an answer by the first two parts of storeOn, so the
    pace lands under the key "json"; a flat-answers payload lands in
    deck_brief. The proof rows (<id>_tap) move out of the answers into
    answer_taps: they say how an answer was given and are not answers."""
    said = _plain_answers(intake)
    if said.get("goal") not in NEW_SET_GOALS or "answer_taps" in intake:
        return
    for section in ("deck_brief", "pre_presentation_capture", "intake", "derived_field_provenance"):
        if not isinstance(intake.get(section), dict):
            intake[section] = {}
    brief, pre, root = (intake[k] for k in ("deck_brief", "pre_presentation_capture", "intake"))
    root.pop("json", None)
    taps = {}
    for qid, value in said.items():
        home = CANONICAL_FIELD_PATHS.get(qid)
        if home != f"deck_brief.{qid.upper()}":
            brief.pop(qid.upper(), None)
        if qid.endswith("_tap"):
            try:
                taps[qid[:-len("_tap")]] = json.loads(value)
            except (TypeError, ValueError):
                pass  # unreadable proof is no proof: the prover refuses the answer
            del intake["answers"][qid]
            root.pop(qid, None)
        elif home and read_canonical(intake, home) is None:
            _write_canonical(intake, home, value)
    intake["answer_taps"] = taps

    ticks = {t.strip() for t in str(said.get("deliverables") or "").split(",")}
    # A "no" from an unticked piece: the four why-not questions were removed
    # (owner decision D4), so no reason was asked. Record that plainly so the
    # old engine's declined-reason gates waive the piece without reading any
    # of this as the person's own words.
    _DECLINED_REASON_FIELDS = {
        "WANT_SALES_CHECKOUT": "SALES_CHECKOUT_DECLINED_REASON",
        "WANT_VSL_PAGE": "VSL_PAGE_DECLINED_REASON",
        "WANT_EMAIL_SEQUENCES": "EMAIL_SEQUENCES_DECLINED_REASON",
        "WANT_MOTION_GRAPHICS": "MOTION_GRAPHICS_DECLINED_REASON",
    }
    for flag, tick in _WANT_TICKS.items():
        pre.setdefault(flag, "yes" if tick in ticks else "no")
        reason_field = _DECLINED_REASON_FIELDS[flag]
        if pre[flag] == "no" and not str(pre.get(reason_field) or "").strip():
            pre[reason_field] = ("This piece was not ticked on the choice "
                                 "screen and no reason was asked.")
    root.setdefault("pick_for_me", "yes")
    # pitch_included (root bool the old engine requires): the SAME rule that
    # decides whether there is an offer in the new intake --
    # deck-intake-driver._auto_row_value needs_offer ("yes" iff goal is
    # buy_offer or presentation_type is signature) and required_fields_for's
    # offer set below use this one predicate; pitch_included mirrors it.
    intake["pitch_included"] = (
        said.get("goal") == "buy_offer"
        or (said.get("presentation_type") or pre.get("PRESENTATION_TYPE")) == "signature")
    # style_pick_auto: the plan-screen choice says "If I need you and you do
    # not answer in 15 minutes, should I pick the recommended answer for
    # you?" with the yes label "Pick the recommended answer for me". Only an
    # explicit yes opts in; anything else leaves today's wait behaviour.
    if said.get("pick_for_me") == "yes":
        intake["style_pick_auto"] = True

    derived = intake["derived_field_provenance"]
    for field in ("GROUNDED_CONTENT", "HOOK_SEED"):
        if not pre.get(field):
            pre[field] = said.get("topic") or ""
            derived[field] = {"source": "topic", "rule": (
                "Derived from the topic answer: this path asks no offer name or promise.")}
    if said.get("people_who") in _PEOPLE_WHO_WORDS:
        pre["REPRESENTATION_MIX"] = _PEOPLE_WHO_WORDS[said["people_who"]]
        derived["REPRESENTATION_MIX"] = {"source": "people_who", "rule": (
            "The person's own pick for who is in the pictures.")}
    stated = stated_time_duration(said.get("offer_stack"))
    if stated and not brief.get("TIME_TO_RESULT"):
        brief["TIME_TO_RESULT"] = stated
        derived["TIME_TO_RESULT"] = {"source": "offer_stack", "rule": (
            "The time the person stated in what the buyer gets.")}


def required_fields_for(intake: dict) -> tuple:
    """The required list for this record: the old set's, or this person's path."""
    goal = read_canonical(intake, "intake.json.goal")
    if goal not in NEW_SET_GOALS:
        return REQUIRED_CANONICAL_FIELDS
    signature = read_canonical(
        intake, "pre_presentation_capture.PRESENTATION_TYPE") == "signature"
    return (NEW_SET_REQUIRED["always"]
            + (NEW_SET_REQUIRED["offer"] if goal == "buy_offer" or signature else ())
            + (NEW_SET_REQUIRED["signature"] if signature else ()))


def migrate_intake(intake: dict) -> dict:
    """Migrate a legacy (pre-contract / version-1) intake record IN PLACE.

    Returns the record. Every canonical field with declared LEGACY_ALIASES is
    reconciled: an empty canonical path adopts the first present alias
    (booleanish-normalized for the flag fields) and the alias copies are
    removed; an alias that AGREES with the canonical value is dropped as
    redundant; an alias that CONTRADICTS the canonical value raises
    ContractMigrationError naming both — never an arbitrary choice.

    A record already stamped with the current schema_version passes through
    untouched. A record stamped with a NEWER version refuses (refusing to
    downgrade)."""
    if not isinstance(intake, dict):
        raise ContractMigrationError(
            "migration refused: intake is not an object")
    _settle_new_set(intake)
    version = intake.get("schema_version")
    if version == INTAKE_CONTRACT_VERSION:
        return intake
    if version is not None:
        try:
            v = int(version)
        except (TypeError, ValueError):
            v = None
        if v is not None and v > INTAKE_CONTRACT_VERSION:
            raise ContractMigrationError(
                f"migration refused: record declares schema_version {v}, newer "
                f"than this build's contract version {INTAKE_CONTRACT_VERSION} "
                "-- refusing to downgrade")

    conflicts = []
    for qid, aliases in LEGACY_ALIASES.items():
        canonical = CANONICAL_FIELD_PATHS[qid]
        canon_value = read_canonical(intake, canonical)
        for alias in aliases:
            legacy_value = read_canonical(intake, alias)
            if legacy_value is None:
                continue
            if canon_value is None:
                moved = legacy_value
                if isinstance(moved, bool):
                    moved = "yes" if moved else "no"
                _write_canonical(intake, canonical, moved)
                canon_value = moved
                _delete_alias(intake, alias)
            elif not _same_answer(canon_value, legacy_value):
                conflicts.append((canonical, canon_value, alias, legacy_value))
            else:
                _delete_alias(intake, alias)

    if conflicts:
        details = "; ".join(
            f"{alias}={legacy!r} vs {canonical}={canon!r}"
            for canonical, canon, alias, legacy in conflicts)
        raise ContractMigrationError(
            f"migration refused: contradictory legacy values cannot be "
            f"migrated (contract v{INTAKE_CONTRACT_VERSION}) -- {details}. "
            f"Both locations were read; they disagree, so neither was chosen. "
            f"Resolve the record and re-submit.")

    intake["schema_version"] = INTAKE_CONTRACT_VERSION
    return intake


def validate_intake_completeness(intake: dict) -> list:
    """The canonical REQUIRED check — false/no distinguished from missing.

    Returns the list of missing canonical paths (empty = complete). A present
    but falsy-LOOKING answer ('no', 'false', 0, False) is a REAL answer and is
    never reported missing; only absent/None/blank is."""
    missing = []
    for path in required_fields_for(intake):
        if read_canonical(intake, path) is None:
            missing.append(path)
    # M8: the time to result is required only for a deck with an offer, only
    # while today's engine makes the decks, and only when no time was stated
    # (a stated time was already derived into TIME_TO_RESULT by
    # _settle_new_set; the offer_stack check covers a record validated
    # before migration). With the switch on new it is never required.
    goal = read_canonical(intake, "intake.json.goal")
    if goal in NEW_SET_GOALS:
        signature = read_canonical(
            intake, "pre_presentation_capture.PRESENTATION_TYPE") == "signature"
        if (goal == "buy_offer" or signature) and _engine_is_old() \
                and read_canonical(intake, "deck_brief.TIME_TO_RESULT") is None \
                and not stated_time_duration(
                    read_canonical(intake, "deck_brief.OFFER_STACK")):
            missing.append("deck_brief.TIME_TO_RESULT")
        # The material box (extracted_substance, the row's own {any: [...]}
        # condition): required whenever the person builds from something,
        # and for a content deck even when they start fresh. Mirrors
        # requiredFieldsFor in schema/intake_contract.js.
        if (read_canonical(intake, "intake.json.source_kind")
                in ("upload_file", "paste_link", "talk_it_out")
                or read_canonical(intake, "pre_presentation_capture.PRESENTATION_TYPE")
                in ("content_personal", "content_general")) \
                and read_canonical(
                    intake, "pre_presentation_capture.EXTRACTED_SUBSTANCE") is None:
            missing.append("pre_presentation_capture.EXTRACTED_SUBSTANCE")
    return missing


def validate_and_migrate(intake: dict) -> dict:
    """The Workers' POST /api/intake contract, box-side: migrate first, then
    the completeness gate. Raises ContractMigrationError on a contradictory
    legacy record and IntakeIncompleteError (naming the missing canonical
    paths) on an incomplete one — never writes a hollow intake."""
    migrate_intake(intake)
    missing = validate_intake_completeness(intake)
    if missing:
        raise IntakeIncompleteError(
            "intake incomplete -- required canonical fields missing or empty "
            f"(contract v{INTAKE_CONTRACT_VERSION}): {', '.join(missing)}")
    return intake


# ===========================================================================
# PRES-006 — configuration_pending (missing optional resource-plan subfields)
# ===========================================================================
# The resource_plan turn is OPTIONAL (required:false, block_gate:false): its
# model/mode subfields ride along, and its PLAN-TIER half is asked only when
# the capacity probe leaves a provider pending. An intake that answered the
# interview but left a plan tier (or the whole plan turn) unstated is NOT
# declined and NOT answered — it is configuration_pending. Before this fix the
# writer treated the empty tier as absence and said nothing, so a dispatched
# build PARKed on AF-CAPACITY-UNMEASURED with no durable record of WHY, no
# owner, and no next action. The durable event (below) carries the missing
# field, the provider, a scoped resume link and the next action; already
# configured independent routes proceed — the pending configuration never
# blocks the run, it stays VISIBLE.

#: The durable event's kind, as intake-poll/supervisor integrations read it.
CONFIGURATION_PENDING_EVENT = "configuration_pending"

#: Where the durable events live in the run dir (JSONL — appended, never
#: rewritten, so concurrent writers cannot clobber each other).
CONFIG_EVENTS_RELPATH = "working/events/configuration_events.jsonl"

#: The resource-plan canonical subfields whose absence is configuration-pending
#: (never "declined", never "answered"). Mirrors deck-intake-questions.json's
#: resource_plan subfields + LEGACY_ALIASES's canonical homes.
_RESOURCE_PLAN_CONFIG_FIELDS = (
    ("resource_plan", "pre_presentation_capture.RESOURCE_PLAN",
     "plan tier for the provider whose concurrency could not be detected"),
    ("workhorse_model", "pre_presentation_capture.WORKHORSE_MODEL",
     "workhorse model (model@provider)"),
    ("reasoning_model", "pre_presentation_capture.REASONING_MODEL",
     "reasoning model (model@provider)"),
    ("qc_model", "pre_presentation_capture.QC_MODEL",
     "qc judge model (model@provider)"),
    ("thinking_mode", "pre_presentation_capture.THINKING_MODE",
     "thinking mode (max/high/medium/low/off)"),
    ("run_mode", "pre_presentation_capture.RUN_MODE",
     "run mode (ultra/standard/economy)"),
    # FIX 61.2: client model picks.
    ("deepseek_variant", "pre_presentation_capture.DEEPSEEK_VARIANT",
     "DeepSeek variant (flash/pro)"),
    ("openrouter_model", "pre_presentation_capture.OPENROUTER_MODEL",
     "OpenRouter model (free text)"),
)

#: Where pending providers are read from, BEFORE the empty-tier return —
#: resource_profile.pending_questions()'s shape ({id, provider, ...}).
_PENDING_PROVIDER_KEY = "pending_providers"


def _resume_url(session_id: str) -> str:
    """The client's scoped resume link for a pending configuration. The base
    comes from the PRESENTATION_INTAKE_BASE_URL env (the hosted app's own
    origin); without it the link is relative and the poller/supervisor renders
    it against the deployment it knows. NEVER an admin URL — this is the
    client's own capability surface."""
    base = os.environ.get("PRESENTATION_INTAKE_BASE_URL", "").rstrip("/")
    if base:
        return f"{base}/s/{session_id}"
    return f"/s/{session_id}"


def pending_configurations(intake: dict, pending_providers: "list | None" = None) -> list:
    """The optional resource-plan subfields this intake left unstated.

    Inspects the pending providers FIRST (the ask-gate the bank documents:
    'asked only when the capacity probe leaves a pending question') and pairs
    each still-unstated subfield with the provider(s) it is owed for. Returns
    one record per pending configuration:

        {field, missing_field, provider, next_action, state}

    state is always "configuration_pending" — NEVER "declined" and NEVER
    "answered". Absence here is absence; silence is not consent. An intake
    that stated every subfield returns [] — nothing is invented."""
    if not isinstance(intake, dict):
        return []
    providers = pending_providers
    if providers is None:
        providers = intake.get(_PENDING_PROVIDER_KEY) or []
    if not isinstance(providers, list):
        providers = []
    provider_ids = []
    for p in providers:
        if isinstance(p, dict) and p.get("provider"):
            provider_ids.append(str(p["provider"]))
        elif isinstance(p, str) and p.strip():
            provider_ids.append(p.strip())
    if not provider_ids:
        # No probe left any provider pending (or none was recorded): nothing
        # is OWED, so nothing is pending — never a placeholder record for an
        # unstated subfield nobody is waiting on.
        return []

    out = []
    for sub_id, canonical, human in _RESOURCE_PLAN_CONFIG_FIELDS:
        if read_canonical(intake, canonical) is not None:
            continue  # stated — nothing pending for this subfield
        for provider in provider_ids:
            out.append({
                "field": canonical,
                "missing_field": sub_id,
                "provider": provider,
                "state": CONFIGURATION_PENDING_EVENT,
                "next_action": (
                    f"answer the resource-plan {sub_id} for {provider} ({human}); "
                    "the run is NOT blocked — already configured routes proceed"),
            })
    return out


def emit_configuration_pending_events(run_dir: pathlib.Path, intake: dict,
                                      session_id: str = "") -> list:
    """Write the configuration_pending durable events for `intake`'s unstated
    optional resource-plan subfields.

    Durable = appended (one JSON line each) to
    working/events/configuration_events.jsonl — never rewritten, so a
    concurrent reader (intake-poll, the supervisor, the engine) sees every
    event ever emitted. Each record carries the missing field, the provider,
    the SCOPED RESUME LINK (the client's own /s/<session> capability URL, never
    an admin surface) and the next action. Returns the records written.

    The pending-provider list is read from the intake record's own
    pending_providers key (stamped by the caller from the capacity probe's
    resource_profile.pending_questions BEFORE any empty-tier return) — this
    function never runs the probe itself (read-only caller contract, no
    network). Independent already-configured routes are NOT touched: this
    writes visibility, never a block."""
    pending = pending_configurations(intake)
    if not pending:
        return []
    events = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for rec in pending:
        events.append({
            "event": CONFIGURATION_PENDING_EVENT,
            "at": now_iso,
            "session_id": session_id or str(intake.get("intake_session_id") or ""),
            "run_dir": str(run_dir),
            "field": rec["field"],
            "missing_field": rec["missing_field"],
            "provider": rec["provider"],
            "resume_url": _resume_url(session_id or str(intake.get("intake_session_id") or "")),
            "next_action": rec["next_action"],
            "state": CONFIGURATION_PENDING_EVENT,
            "owner": "presentation-intake",
            "source": "intake_writer",
        })
    out = run_dir / CONFIG_EVENTS_RELPATH
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return events


# ===========================================================================
# FIX 11 -- THE CLIENT'S RUN MODE, ON THE HOSTED PATH
# ===========================================================================
# The hosted interview app is a THIRD intake path, beside the agent-driven
# deck-intake-driver.py and the canonical entry script. FIX 11 wired the run
# mode (ultra|standard|economy) through the bank, the driver and the poller --
# but this writer, pages/questions.json, pages/index.html and
# payload/build_questions_payload.py had no run-mode handling of ANY kind. The
# app never ASKED, so no client could declare one, and every hosted run
# executed STANDARD while every surface reported success. Silent, on real
# paying clients.
#
# Stated precisely, because it is not quite "the writer could not persist it":
# an INJECTED run_mode answer -- one no client could produce, because nothing
# asked -- fell through write_ledger()'s generic answer loop into
# entries["run_mode"] RAW, and read_run_mode()'s SECOND candidate key did pick
# that up. What was missing was everything around it: the question, the
# canonical RUN_MODE key (the poller's FIRST candidate, and the driver's), any
# normalisation, and any refusal -- "quick", "in-depth" and "turbo" all landed
# in the ledger and in deck_brief unrefused, to be dropped later by the poller
# with a stderr line no client ever sees.
#
# THE CONTRACT IS THE DRIVER'S, NOT A NEW ONE. deck-intake-driver.py's
# _record_run_mode is the reference implementation and this mirrors it exactly:
#
#   * the ledger key is RUN_MODE, and the subfield id run_mode is written
#     alongside it as the SAME record (driver: _RUN_MODE_SUBFIELD);
#   * the record shape is {value, validated, source, answered_at, normalized,
#     answer} -- only `source` differs, naming this writer;
#   * case-insensitive in, normalised lowercase out;
#   * an OMITTED declaration writes NOTHING AT ALL. Absence is absence, and
#     model_router.DEFAULT_MODE ("standard") then applies downstream. Never
#     "ultra" by default: nothing silently launches at the operator ceiling.
#
# WHAT THIS ADDS OVER THE DRIVER: a refusal. The driver refuses bad vocabulary
# one layer up, in validate_labeled_enums(), before _record_run_mode ever sees
# it. This module has no such layer -- write_intake_file()/write_ledger() ARE
# the entry points intake_bridge.cmd_ingest() calls -- so the refusal lives
# here, in the same fail-closed idiom as _require_grounded_deck_type(): raise,
# and write NOTHING, rather than let an unvalidated word reach a file.
#
# Stdlib only, so the vocabulary is MIRRORED from the bank rather than
# imported (the same reason MANDATORY_PRE_CAPTURE and LEGACY_FIELD_MAPPING
# above are mirrored). The mirror is not allowed to drift: the source of truth
# is deck-intake-questions.json's resource_plan.run_mode subfield, and
# test_intake_writer_run_mode.py fails if these constants stop matching it.
_RUN_MODE_SOURCE_OF_TRUTH = (
    "23-ai-workforce-blueprint/templates/role-library/presentations/intake/"
    "deck-intake-questions.json :: questions[resource_plan].subfields.run_mode")

#: (subfield id, ledger key) -- deck-intake-driver.py's _RUN_MODE_SUBFIELD.
_RUN_MODE_SUBFIELD = ("run_mode", "RUN_MODE")

#: The FIX 11 vocabulary. Mirrors the bank's enum AND
#: presentation_job.model_router.MODES, the authority the poller validates
#: against.
RUN_MODES = ("ultra", "standard", "economy")

#: What a run with NO declaration executes as -- model_router.DEFAULT_MODE.
#: Stated here so "the client said nothing" has a named, testable answer; it is
#: NOT written into any file (see _record_run_mode).
DEFAULT_RUN_MODE = "standard"

#: The OTHER axis's vocabulary, refused here. Mirrors the bank's refuse_values.
RUN_MODE_REFUSED_VALUES = ("quick", "in-depth", "in_depth", "indepth")

#: Mirrors the bank's refuse_message verbatim.
RUN_MODE_REFUSE_MESSAGE = (
    "run mode got interview-depth vocabulary {value}. The RUN-MODE axis "
    "(FIX 11) is ultra|standard|economy and decides how the deck is BUILT "
    "(concurrency, ceiling, model mix); the INTERVIEW-DEPTH axis (FIX 30/36 "
    "standard_mode, --intake-depth) is quick|in-depth and decides how much of "
    "this interview you are asked. The two axes are never interchangeable and "
    "never share a slot.")


class RunModeVocabularyError(RuntimeError):
    """Raised when a run-mode declaration is not one of RUN_MODES.

    FAIL CLOSED, like UngroundedDeckTypeError above: write_intake_file() and
    write_ledger() both raise this BEFORE writing anything, so a refused
    declaration can never half-land -- no intake.json carrying the bad word, no
    ledger marked "complete" on top of it.

    Two distinct refusals, both loud:

      * INTERVIEW-DEPTH vocabulary (quick / in-depth) gets
        RUN_MODE_REFUSE_MESSAGE, which names BOTH axes. Run mode is FIX 11
        concurrency/cost policy; interview depth is FIX 30/36 intake length.
        Conflating them is the exact mistake the FIX-11/FIX-36 split exists to
        prevent, so the client is told which two axes they crossed rather than
        given a bare "invalid value".
      * anything else unrecognised is refused naming the allowed vocabulary.
        NEVER coerced -- an unknown word is not quietly rounded to a cheaper or
        more expensive run.
    """


def normalize_run_mode(raw) -> "str | None":
    """One raw declaration -> a legal lowercase mode, or None when absent.

    Returns None for an omitted/blank declaration -- absence, which writes
    nothing and lets DEFAULT_RUN_MODE apply downstream. Raises
    RunModeVocabularyError for the interview-depth words and for anything else
    unrecognised.
    """
    if isinstance(raw, dict):
        raw = raw.get("value", raw.get("normalized", ""))
    text = str(raw or "").strip().strip("'\"").strip(";,.").strip().lower()
    if not text:
        return None
    if text in RUN_MODE_REFUSED_VALUES:
        raise RunModeVocabularyError(
            RUN_MODE_REFUSE_MESSAGE.replace("{value}", repr(text)))
    if text not in RUN_MODES:
        raise RunModeVocabularyError(
            f"run_mode declaration {text!r} is not one of "
            f"{'|'.join(RUN_MODES)} -- refusing to guess a run mode. An "
            f"unknown mode is never silently coerced into a cheaper or more "
            f"expensive one.")
    return text


def _raw_run_mode(intake: dict):
    """Find the client's declaration wherever this module's callers put it.

    The hosted app reaches write_intake_file()/write_ledger() by more than one
    route (see _require_grounded_deck_type's docstring): assemble_intake()'s
    flat-answers assembly, and intake_bridge.cmd_ingest() handing over the
    frontend-shaped payload whole. Checked in declaration order: the client's
    own answers first, then wherever a caller's routing already filed it.
    """
    sub_id, ledger_key = _RUN_MODE_SUBFIELD
    for candidate in (
            (intake.get("answers") or {}).get(sub_id),
            (intake.get("pre_presentation_capture") or {}).get(ledger_key),
            (intake.get("deck_brief") or {}).get(ledger_key),
            intake.get(ledger_key),
            intake.get(sub_id)):
        if isinstance(candidate, dict):
            candidate = candidate.get("value", candidate.get("normalized"))
        if str(candidate or "").strip():
            return candidate
    return None


def _require_grounded_run_mode(intake: dict) -> "str | None":
    """Validate -- and normalise -- intake's run-mode axis in place.

    Called by both write_intake_file() and write_ledger(), for the same reason
    _require_grounded_deck_type() is: assemble_intake() is not the only path
    into this module. Raises RunModeVocabularyError -- nothing is written -- on
    a refused declaration.

    On a VALID declaration the normalised lowercase value replaces whatever the
    client typed, everywhere it landed, so intake.json and the ledger can never
    disagree about the mode. On absence every trace is removed, so a blank
    answer leaves no empty RUN_MODE for a reader to trip over.

    deck_brief NEVER keeps it either way: a run mode is an execution axis, not
    deck content (see PRE_CAPTURE_FIELDS).
    """
    sub_id, ledger_key = _RUN_MODE_SUBFIELD
    mode = normalize_run_mode(_raw_run_mode(intake))

    brief = intake.get("deck_brief")
    if isinstance(brief, dict):
        brief.pop(ledger_key, None)
        brief.pop(sub_id, None)

    pre = intake.get("pre_presentation_capture")
    answers = intake.get("answers")
    if mode is None:
        if isinstance(pre, dict):
            pre.pop(ledger_key, None)
        if isinstance(answers, dict):
            answers.pop(sub_id, None)
        intake.pop(ledger_key, None)
        return None
    if not isinstance(pre, dict):
        # A caller that filed the mode somewhere else and supplied no capture
        # section at all still gets it recorded. Dropping the declaration here
        # -- silently, on a payload we know carried one -- is the exact defect
        # class this whole fix exists to close.
        pre = {}
        intake["pre_presentation_capture"] = pre
    pre[ledger_key] = mode
    if isinstance(answers, dict) and sub_id in answers:
        answers[sub_id] = mode
    return mode


def _record_run_mode(mode: "str | None", entries: dict) -> None:
    """Stamp the declared run mode onto the ledger in the DRIVER's shape.

    deck-intake-driver.py's _record_run_mode writes entries[RUN_MODE] and
    entries[run_mode] as the same record; presentation-intake-poll.sh's
    read_run_mode() reads exactly those two keys (candidate 1) and needs no
    change to see this one.

    Takes the mode _require_grounded_run_mode() already validated rather than
    re-deriving it from `intake`. Deriving twice was a real trap: the first
    pass normalises the record IN PLACE, so a second pass over the mutated
    intake could read a different answer than the one that was validated -- and
    the way it fails is by finding nothing and silently writing nothing, which
    is the defect this fix exists to close.

    An omitted declaration writes NOTHING and REMOVES the empty passthrough
    entry write_ledger()'s generic answer loop would otherwise leave behind --
    the driver writes no key at all in that case, and a ledger that says
    run_mode="" is not the same record as one that never mentions it.
    """
    sub_id, ledger_key = _RUN_MODE_SUBFIELD
    if mode is None:
        entries.pop(sub_id, None)
        entries.pop(ledger_key, None)
        return
    now_iso = __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc).isoformat()
    rec = {"value": mode, "validated": True,
           "source": "presentation-interview-app",
           "answered_at": now_iso, "normalized": mode, "answer": mode}
    entries[ledger_key] = rec
    entries[sub_id] = dict(rec)


def field_for(qid: str, value) -> str:
    """Resolve the intake.json field key for a question id."""
    mapped = ID_TO_FIELD.get(qid)
    if mapped:
        return mapped
    return qid.upper()


def map_section(section: str) -> str:
    """Map a storeOn prefix to an intake.json section key."""
    return {
        "deck_brief": "deck_brief",
        "pre_presentation_capture": "pre_presentation_capture",
        "intake.json": "intake",
    }.get(section, "deck_brief")


# FIX-PITCH-ANTI-FAB: fields that MUST land as TRUE ROOT keys on intake.json
# (never nested under deck_brief/pre_presentation_capture/answers) because
# scripts/pitch_engines_check.py's chk_branded_method / chk_time_to_result
# read them with a bare `intake.get("named_methodology")` /
# `intake.get("time_to_result")` at the file's top level -- deliberately, so
# a copywriter can never invent a method name or delivery timeline, only the
# client's own answer can supply them. pitch_engines_check.py is a verifier
# this unit may not edit to add a nested-shape fallback (unlike
# sales_checkout_builder.py / vsl_builder.py, which test_upsell_intake_shape.py
# pins as reading BOTH the driver's flat shape and this bridge's nested
# shape) -- so the flat ROOT shape must be guaranteed on the write side
# instead. deck-intake-driver.py's cmd_complete() already produces this shape
# natively for the chat path (entries[qid] aliasing); this promotion is the
# equivalent guarantee for the app path.
ANTI_FABRICATION_ROOT_FIELDS = ("named_methodology", "time_to_result")


def _promote_anti_fabrication_fields(intake: dict) -> dict:
    """Ensure named_methodology/time_to_result land as TRUE ROOT keys, in place.

    Runs on every path into write_intake_file() -- the flat-answers assembly
    (which files the value under deck_brief.<UPPER> via field_for()'s
    qid.upper() fallback) AND the frontend-shaped passthrough (which has no
    "root" bucket at all in its client-side buildIntakePayload() and would
    otherwise strand the answer inside deck_brief.<UPPER> or the raw
    answers{} map, where pitch_engines_check.py's bare intake.get(...) read
    can never see it). Never invents a value -- only relocates one the client
    actually supplied, checked in this order: already at root, then
    deck_brief.<UPPER>, then answers.<qid>. A question the client was never
    asked (or left unanswered) is correctly left absent -- the gate should
    fail closed on that, not be papered over here.
    """
    answers = intake.get("answers") or {}
    brief = intake.get("deck_brief") or {}
    for qid in ANTI_FABRICATION_ROOT_FIELDS:
        if intake.get(qid):
            continue
        val = brief.get(qid.upper())
        if not val:
            raw = answers.get(qid)
            val = raw.get("value") if isinstance(raw, dict) else raw
        if val:
            intake[qid] = val
    # extracted_substance rides the same way: build_deck's _chk_mode reads it
    # at the record root, while the intake files the person's answer nested
    # under pre_presentation_capture. Relocate the person's own words (never
    # invent one) beside the fields above.
    if not intake.get("extracted_substance"):
        pre = intake.get("pre_presentation_capture") or {}
        val = pre.get("EXTRACTED_SUBSTANCE") or brief.get("EXTRACTED_SUBSTANCE")
        if not val:
            raw = answers.get("extracted_substance")
            val = raw.get("value") if isinstance(raw, dict) else raw
        if val:
            intake["extracted_substance"] = val
    return intake


_MINUTES_RE = re.compile(r"\d+")


def _talk_length_minutes(answers: dict) -> int:
    """PD-082b: the client's own talk length, in whole minutes.

    The page asks "How many minutes should the talk run?" and the hosted worker
    stores what the client typed ("45 minutes", "45mins", or 45). A record that
    never captured the answer has NO talk length -- the old constant of 20 sized
    every deck to a number the client never said -- so this fails closed and
    names the missing answer instead of inventing one.
    """
    raw = answers.get("duration_min")
    if isinstance(raw, dict):
        raw = raw.get("value", "")
    found = _MINUTES_RE.search(str(raw if raw is not None else ""))
    minutes = int(found.group()) if found else 0
    if minutes <= 0:
        raise IntakeIncompleteError(
            "intake incomplete -- required canonical field missing or empty "
            f"(contract v{INTAKE_CONTRACT_VERSION}): deck_brief.DURATION_MIN "
            "-- the duration_min answer is absent, so the record has no talk "
            "length. Ask the client how many minutes the talk should run and "
            "resend; nothing was assembled.")
    return minutes


def assemble_intake(app_payload: dict, run_id: str = "") -> dict:
    """Turn the app's answer map into the dept-format intake record.

    app_payload may carry either `answers` (a flat {qid: value} map) or an
    `intake` object already shaped by the frontend (interview_confirmed, deck
    fields, pre_presentation_capture, deck_brief, intake). When both exist the
    frontend-shaped intake wins and `answers` is attached for provenance.
    """
    if isinstance(app_payload.get("intake"), dict):
        base = dict(app_payload["intake"])
        base["answers"] = app_payload.get("answers") or base.get("answers") or {}
        # PD-082b: the speech harness reads DURATION_MIN at the record root;
        # the hosted worker stamps target_talk_minutes on this shape, so mirror
        # the client's number across rather than let the harness fall back to
        # its own default.
        if base.get("DURATION_MIN") is None and base.get("target_talk_minutes") is not None:
            base["DURATION_MIN"] = base["target_talk_minutes"]
        _stamp_derived_provenance(base)
        return base

    answers = app_payload.get("answers") or {}
    brief = {}
    pre = {}
    intake_flat = {}
    for qid, v in answers.items():
        if qid.startswith("_"):
            continue
        if isinstance(v, dict):
            v = v.get("value", "")
        field = field_for(qid, v)
        if field == "speech_speed_preference":
            intake_flat[field] = v
        elif field in PRE_CAPTURE_FIELDS:
            pre[field] = v
        else:
            brief[field] = v
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()

    # deck_type/creation_mode/presentation_mode/audience_mode/
    # presentation_type: grounded ONLY in the client's own presentation_type
    # answer -- may raise UngroundedDeckTypeError. This used to be a
    # hardcoded "webinar" here; see UngroundedDeckTypeError.__doc__.
    deck_type_fields = _grounded_deck_type_fields(answers)

    # PD-082b: the talk length is the CLIENT's number, never a constant. It
    # rides both keys on purpose -- target_talk_minutes is what build_deck.py's
    # size floor reads, DURATION_MIN is what speech_build_harness.py reads --
    # so deck sizing and speech pacing cannot disagree.
    talk_minutes = _talk_length_minutes(answers)

    intake = {
        "interview_confirmed": True,
        "target_talk_minutes": talk_minutes,
        "DURATION_MIN": talk_minutes,
        "created_at": now,
        "source": "presentation-interview-app",
        "run_id": run_id,
        "deck_brief": brief,
        "pre_presentation_capture": {
            "REPRESENTATION_MIX": brief.get("AUDIENCE") or "the stated audience",
            "AUDIENCE_COMPOSITION_NOTE": brief.get("AUDIENCE") or "",
            "GROUNDED_CONTENT": brief.get("OFFER_NAME") or "",
            "VISUAL_MIX": "mix",
            "DARK_OK": False,
            "HOOK_SEED": brief.get("TRANSFORMATION_PROMISE") or "",
            **pre,
        },
        "intake": intake_flat,
        "answers": answers,
    }
    # PD-049: the box-minted session payload carries the question list the
    # client was asked from; keep it so the transcript can quote the real
    # prompts instead of a label table.
    if isinstance(app_payload.get("questions"), list):
        intake["questions"] = app_payload["questions"]
    # Item 13: stamp provenance for the synthesized six (a field a real
    # answer landed in `pre` for is the client's own, not derived).
    provenance = {
        field: dict(spec)
        for field, spec in _DERIVED_PRE_CAPTURE_PROVENANCE.items()
        if field not in pre
    }
    if provenance:
        intake["derived_field_provenance"] = provenance
    intake.update(deck_type_fields)
    return intake


def write_intake_file(run_dir: pathlib.Path, intake: dict) -> pathlib.Path:
    """Write working/copy/intake.json in the run dir (the deck brief).

    FAIL CLOSED: raises UngroundedDeckTypeError -- writing nothing -- if
    `intake`'s deck-type axis cannot be grounded in its own `answers`. Runs
    for every caller, not just assemble_intake()'s output: intake_bridge.py's
    cmd_ingest() calls this directly with a raw Worker payload. See
    _require_grounded_deck_type().

    PRES-006: migrates any legacy (pre-contract) record forward FIRST
    (ContractMigrationError refuses a contradictory one, writing nothing) and
    then runs the canonical completeness gate (IntakeIncompleteError names the
    missing canonical paths -- a real "no" answer never counts as missing).

    Also runs _promote_anti_fabrication_fields() (FIX-PITCH-ANTI-FAB) for the
    same reason -- so named_methodology/time_to_result land at intake.json's
    TRUE ROOT no matter which caller built `intake`.
    """
    _require_grounded_deck_type(intake)
    _require_grounded_run_mode(intake)
    migrate_intake(intake)
    _promote_anti_fabrication_fields(intake)
    missing = validate_intake_completeness(intake)
    if missing:
        raise IntakeIncompleteError(
            "intake incomplete -- required canonical fields missing or empty "
            f"(contract v{INTAKE_CONTRACT_VERSION}): {', '.join(missing)}")
    out = run_dir / "working" / "copy" / "intake.json"
    # Before intake.json: a retry stops once intake.json exists.
    _write_signature_record(out.parent / "sp_intake.json", intake)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(intake, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


# ===========================================================================
# The Signature answers as one block for Skill 51's prover
# ===========================================================================

class SignatureIntakeError(RuntimeError):
    """The Signature answers could not be signed on this computer. Nothing was
    written, so the next try starts clean."""


def _load_prover():
    """Skill 51's own prover, beside this repo or in the bound installation."""
    bound = next((os.environ[k] for k in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG")
                  if os.environ.get(k)), None)
    if bound is None:
        bound = "/data/.openclaw" if os.path.isdir("/data/.openclaw") else "~/.openclaw"
    root = pathlib.Path(bound).expanduser()
    for base in (*pathlib.Path(__file__).resolve().parents, root / "skills",
                 root / "workspace" / "skills"):
        path = base / "51-signature-presentation" / "scripts" / "prove_sp_intake.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("prove_sp_intake", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return None


def _signature_block(qid: str, text: str, parts: list) -> tuple:
    """(answer_provenance entry, turn or None) for one of the eight answers.

    parts = [(tap, saved answer, shown text)]. The entry is confirmed only when
    every part was typed, or shown and tapped, and still says the same thing."""
    origins = {tap.get("origin") for tap, _, _ in parts}
    good = origins <= {"client", "client_confirmed"} and all(
        tap.get("at") and tap.get("value") == saved
        and (tap["origin"] == "client" or shown) for tap, saved, shown in parts)
    block = {"client_text": text, "origin": "client", "confirmed_by_client": good,
             "confirmation": "direct" if good else None}
    if origins != {"client"}:
        block["origin"] = "client_confirmed" if "client_confirmed" in origins else "agent_authored"
        block["shown_text"] = " / ".join(str(shown) for _, _, shown in parts if shown).strip()
        times = [str(tap.get("at")) for tap, _, _ in parts if tap.get("at")]
        block["tapped_at"] = max(times) if times else ""
    if not good:
        return block, None
    return block, {"question_id": qid, "screen": parts[0][0].get("id"),
                   "asked_at": min(tap.get("asked_at") or tap["at"] for tap, _, _ in parts),
                   "validated_at": max(tap["at"] for tap, _, _ in parts)}


def _signature_record(prover, intake: dict) -> dict:
    """The eight answers and the frame as ONE signed record."""
    said, taps = _plain_answers(intake), intake["answer_taps"]

    def saw(qid):
        """(tap, saved answer, shown text); a typed answer shows itself."""
        tap = {**taps.get(qid, {}), "id": qid}
        value = said.get(qid) or ""
        shown = tap.get("shown") if tap.get("origin") == "client_confirmed" else value
        if shown != value and value != "no":
            shown = ""  # what was shown is not what was saved
        return tap, value, shown

    def ideas(qid):
        """(other ideas were shown, part): the person tapped one of the ideas,
        typed their own, or tapped the button that says they need none."""
        tap, value, self_shown = saw(qid)
        listed = [str(i) for i in tap.get("ideas") or []]
        if tap.get("origin") == "client_confirmed":
            shown = " / ".join(listed) or str(tap.get("button") or "")
        else:
            shown = self_shown
        return bool(listed), (tap, value, shown)

    title_ideas, title_part = ideas("title")
    name_ideas, name_part = ideas("named_methodology")
    name = said.get("named_methodology") or ""
    offer = [saw(q) for q in ("offer_name", "final_price", "offer_stack")]
    answers = {
        "q1": (said.get("title") or "", [title_part]),
        "q2": ("yes" if title_ideas else "no", [title_part]),
        "q3": (said.get("pain_points") or "", [saw("pain_points")]),
        "q4": (said.get("story") or "", [saw("story")]),
        "q5": (said.get("teaching_steps") or "", [saw("teaching_steps")]),
        "q6": (", ".join(x for x in ("yes" if name_ideas else "no", name) if x), [name_part]),
        "q7": ("{}. Price: {}. What the buyer gets: {}".format(*(v for _, v, _ in offer)), offer),
        "q8": (said.get("client_notes") or "", [saw("client_notes")]),
    }
    commit_id = "rec_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    provenance, turns = {}, []
    for qid, (text, parts) in answers.items():
        provenance[qid], turn = _signature_block(qid, text, parts)
        if turn:
            turns.append(turn)
    turns.sort(key=lambda t: t["validated_at"])
    for number, turn in enumerate(turns, 1):
        turn["turn"] = number
    texts = {qid: text for qid, (text, _) in answers.items()}
    return {
        "deck_type": prover.DECK_TYPE,
        "committed_at": datetime.now(timezone.utc).isoformat(),
        "source": "presentation-interview-app",
        "record_committed_atomically": True,
        "record_commit_ids": commit_id,
        "one_block": True,
        "mode": "IN-DEPTH",  # the mini app has one interview and asks all eight
        "delivery": {"mode": "one_block", "record_committed_atomically": True},
        "signature_frame": said.get("signature_frame") or "",
        **texts,
        "answers": texts,
        "offer_token_ledger": [said["offer_name"]] if said.get("offer_name") else [],
        "answer_provenance": provenance,
        "turn_ledger_provenance": prover.sign_turn_ledger(turns, prover.DECK_TYPE, commit_id),
    }


def _write_signature_record(dest: pathlib.Path, intake: dict) -> None:
    """Write sp_intake.json for a finished new-set Signature interview.

    Only a record the prover passes is written. When it does not pass, the
    reasons go in intake["signature_check"] and no block is written, so the
    bridge asks for the eight answers in chat, as it does today."""
    if (intake.get("presentation_type") != "signature" or "answer_taps" not in intake
            or dest.is_file()):
        return
    prover = _load_prover()
    if prover is None:
        raise SignatureIntakeError(
            "The Signature answers are safe but could not be checked: Skill 51 is not "
            "on this computer yet. Install it, and this picks up by itself.")
    try:
        record = _signature_record(prover, intake)
    except prover.KeyConfigError as exc:
        raise SignatureIntakeError(
            "The Signature answers are safe but could not be signed: this computer has "
            "no signing key yet. Add it, and this picks up by itself.") from exc
    problems = prover.evaluate(record)
    intake["signature_check"] = {"passed": not problems, "problems": [m for _, m in problems]}
    if problems:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".json.part")
    part.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(part, dest)


def write_ledger(run_dir: pathlib.Path, intake: dict) -> pathlib.Path:
    """Write working/interview/intake_ledger.json as 'complete'.

    This satisfies presentation-canonical-entry.sh GATE 0 (intake ledger) and
    the _intake_provenance_gate's ledger-consistency check for app-captured
    runs. `answers` carries the captured Q&A pairs so the ledger is NOT an
    empty fabrication.

    FAIL CLOSED: raises UngroundedDeckTypeError -- writing nothing, never
    "complete": true -- if `intake`'s deck-type axis cannot be grounded in
    its own `answers`. See _require_grounded_deck_type(). PRES-006: also runs
    the contract migration + canonical completeness gate first, so a
    contradictory legacy record or an incomplete one never reaches a
    "complete" ledger.
    """
    _require_grounded_deck_type(intake)
    _require_grounded_run_mode(intake)
    migrate_intake(intake)
    missing = validate_intake_completeness(intake)
    if missing:
        raise IntakeIncompleteError(
            "intake incomplete -- required canonical fields missing or empty "
            f"(contract v{INTAKE_CONTRACT_VERSION}): {', '.join(missing)}")
    run_mode = _require_grounded_run_mode(intake)
    ledger_path = run_dir / "working" / "interview" / "intake_ledger.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    # Preserve each existing entry's provenance stamp (source and, for the
    # operator-contract class, contract_sha256 / owner message ids): this
    # rewrite rebuilds entries from answer values alone, and dropping the
    # stamp would leave a completed ledger nothing can prove under enforce.
    prior_entries: dict = {}
    try:
        prior = json.loads(ledger_path.read_text(encoding="utf-8"))
        if isinstance(prior, dict) and isinstance(prior.get("entries"), dict):
            prior_entries = prior["entries"]
    except (OSError, ValueError):
        prior_entries = {}
    prior_by_lower = {str(k).lower(): v for k, v in prior_entries.items()
                      if isinstance(v, dict)}
    answers = intake.get("answers") or {}
    entries = {}
    for qid, value in answers.items():
        if isinstance(value, dict):
            value = value.get("value", "")
        entries[qid] = {
            "value": value,
            "validated": True,
            "source": "presentation-interview-app",
        }
    # FIX 11: the run mode is stamped EXPLICITLY, after the generic loop, in
    # deck-intake-driver._record_run_mode's exact shape -- the loop above would
    # otherwise leave the client's raw, unnormalised word under the lowercase
    # id alone, with no RUN_MODE key for the poller's first candidate.
    _record_run_mode(run_mode, entries)
    for qid, entry in entries.items():
        prior_entry = prior_by_lower.get(str(qid).lower())
        if not prior_entry:
            continue
        for stamp_key in ("source", "contract_sha256", "owner_msg_id",
                          "defaulted", "default_accepted_msg_id"):
            if prior_entry.get(stamp_key) is not None:
                entry[stamp_key] = prior_entry[stamp_key]
    # The six mandatory fields are derived, never asked (see
    # _DERIVED_PRE_CAPTURE_PROVENANCE), so no answer row produced an entry
    # for them above -- and build_deck's ledger consistency check refuses a
    # mandatory field with no validated ledger entry. Stamp one derived
    # entry per field the record holds, in the driver's own derived shape
    # (deck-intake-driver hidden-row entries: validated + source "derived"),
    # naming the answer it was derived from. Added AFTER the prior-stamp
    # merge so no earlier stamp can relabel it as the person's own answer.
    pre_capture = intake.get("pre_presentation_capture") or {}
    provenance_map = intake.get("derived_field_provenance") or {}
    for qid, field in MANDATORY_QID_FIELDS:
        if qid in entries or field not in pre_capture:
            continue
        spec = (provenance_map.get(field)
                or _DERIVED_PRE_CAPTURE_PROVENANCE.get(field) or {})
        entries[qid] = {
            "value": pre_capture[field],
            "validated": True,
            "source": "derived",
            "derived": True,
            "derived_from": spec.get("source", ""),
            "derived_rule": spec.get("rule", ""),
        }
    ledger = {
        "status": "complete",
        "complete": True,
        "source": "presentation-interview-app",
        "intake_session_id": intake.get("intake_session_id", ""),
        "entries": entries,
    }
    ledger_path.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")
    return ledger_path


_DRIVER_ENVELOPE_FORMAT = "sp-intake-transcript-v1"

# PD-049: the transcript must show the question the client was REALLY asked.
# The box-minted session payload (../payload/build_questions_payload.py) keeps
# the question list the client answered from; when the intake record carries
# that list it is the source of record. Otherwise the page's own generated set
# (../pages/questions.json) is. Neither is ever replaced by an invented prompt.
_QUESTIONS_JSON = pathlib.Path(__file__).resolve().parent.parent / "pages" / "questions.json"
_FIELDS_JSON = pathlib.Path(__file__).resolve().parent.parent / _CONTRACT_PROJECTION_RELPATH
_MARKUP_TAG_RE = re.compile(r"<[^>]+>")
_QUESTION_NOT_RECORDED = "(question text not recorded for {qid})"


class SignedEnvelopePresentError(RuntimeError):
    """Raised by write_transcript() when working/interview/intake_transcript.json
    already holds a SIGNED driver envelope (format == 'sp-intake-transcript-v1',
    written by deck-intake-driver.py's turn-gate -- see intake_trace_check.py's
    DRIVER PROVENANCE doctrine).

    FIX F21-SIBLING (2026-08-20): this module's own write_transcript()
    unconditionally overwrote intake_transcript.json with no read-first check
    at all -- the same "blind write destroys signed provenance" hazard fixed
    at its root in deck-intake-driver.py's cmd_answer/_sig_answer (FAULT-21).
    A driver-produced signed envelope is HIGHER-evidentiary-value provenance
    ("these turns really happened, in this order, through the driver") than
    this bridge's own synthetic Q&A-pair transcript (this module's own
    docstring: full routing through the driver's turn-gate "is the correct
    long-term fix and is deliberately NOT implemented here"). Silently
    replacing the former with the latter would be a real provenance loss, so
    this fails loudly instead -- naming the file -- rather than guessing which
    source should win."""


def write_transcript(run_dir: pathlib.Path, intake: dict) -> pathlib.Path:
    """Write working/interview/intake_transcript.json — the real conversation trace.

    presentation-canonical-entry.sh GATE 0b requires this file to exist and be
    non-trivial (>= 200 bytes) with a REAL one-at-a-time conversation (FIX-3:
    intake must be a REAL conversation, not a fabricated block). We build it from
    the app's captured answers: each Q&A pair becomes a dialogue turn, so the
    trace is grounded in the client's actual responses.

    FAIL CLOSED (FIX F21-SIBLING): refuses -- raises SignedEnvelopePresentError,
    writes nothing -- when a SIGNED driver envelope already exists at the
    destination path. See SignedEnvelopePresentError.__doc__.

    PD-049: this is a RECONSTRUCTION, and the record says so ("reconstructed":
    true + the note naming where the question text came from). Each turn quotes
    the prompt resolved by _question_text() -- the question the client was
    really asked -- and carries only a "source", never a blanket "validated"
    flag this writer cannot honestly claim.
    """
    out = run_dir / "working" / "interview" / "intake_transcript.json"
    if out.is_file():
        try:
            existing = json.loads(out.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            existing = None
        if isinstance(existing, dict) and existing.get("format") == _DRIVER_ENVELOPE_FORMAT:
            raise SignedEnvelopePresentError(
                f"{out} already holds a signed driver envelope (format="
                f"{_DRIVER_ENVELOPE_FORMAT!r}) -- refusing to overwrite it with "
                "this bridge's own synthetic transcript. Writing nothing.")
    out.parent.mkdir(parents=True, exist_ok=True)
    answers = intake.get("answers") or {}
    questions, question_source = _question_map(intake)
    turns = []
    for qid, value in answers.items():
        if isinstance(value, dict):
            value = value.get("value", "")
        q = _question_text(qid, questions)
        turns.append({
            "question_id": qid,
            "question": q,
            "answer": str(value) if value not in (None, "") else "(skipped)",
            "source": "presentation-interview-app",
        })
    transcript = {
        "intake_session_id": intake.get("intake_session_id", ""),
        "interview_mode": "one_at_a_time",
        "completed": True,
        "reconstructed": True,
        "reconstructed_note": (
            "Built on the client's machine from answers saved by the interview "
            "web application; question text taken from "
            f"{question_source}."),
        "source": "presentation-interview-app",
        "turn_count": len(turns),
        "turns": turns,
    }
    out.write_text(json.dumps(transcript, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def _strip_markup(text: str) -> str:
    """The page's prompts carry inline markup (<span class="emph">...) that was
    never spoken; the transcript records the words, not the tags."""
    return _MARKUP_TAG_RE.sub("", str(text or "")).strip()


def _session_questions(intake: dict) -> dict:
    """qid -> prompt from the session's own question payload, when the intake
    record carries it (the box-minted `questions` list: id + prompt)."""
    out = {}
    for entry in intake.get("questions") or []:
        if not isinstance(entry, dict):
            continue
        qid = entry.get("id") or entry.get("question_id")
        prompt = entry.get("prompt") or entry.get("question") or entry.get("text")
        if qid and prompt:
            out[str(qid)] = _strip_markup(prompt)
    return out


def _page_questions() -> dict:
    """qid -> prompt from the interview page's own generated question set."""
    try:
        data = json.loads(_QUESTIONS_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = data.get("questions") if isinstance(data, dict) else data
    out = {}
    for entry in rows or []:
        if isinstance(entry, dict) and entry.get("id") and entry.get("prompt"):
            out[str(entry["id"])] = _strip_markup(entry["prompt"])
    return out


def _old_set_questions() -> dict:
    """qid -> the old set's prompt, for a session that started on the old set."""
    try:
        fields = json.loads(_FIELDS_JSON.read_text(encoding="utf-8"))["fields"]
    except (OSError, ValueError, KeyError):
        return {}
    return {f["id"]: _strip_markup(f["old_prompt"]) for f in fields if f.get("old_prompt")}


def _question_map(intake: dict):
    """The resolved qid -> prompt map, plus the source the transcript must name.

    The session's own question payload wins over the page's generated set: it
    is the list this client was actually asked from.
    """
    session = _session_questions(intake)
    page = _page_questions()
    merged = dict(page)
    if "goal" not in (intake.get("answers") or {}):  # only the new set asks the goal
        merged.update(_old_set_questions())
    merged.update(session)
    if session:
        return merged, "the intake record's own question payload"
    if page:
        return merged, "the interview page's question set (pages/questions.json)"
    return merged, "no source (no question text was recorded)"


def _question_text(qid: str, questions: dict) -> str:
    """The question the client was REALLY asked, for a captured answer id.

    Resolved from the session's own question payload or the page's generated
    set; an id in neither yields the explicit "not recorded" marker. Never an
    invented question.
    """
    return questions.get(str(qid)) or _QUESTION_NOT_RECORDED.format(qid=str(qid))


def cmd(args) -> int:
    raw = json.loads(pathlib.Path(args.intake).read_text(encoding="utf-8"))
    try:
        intake = assemble_intake(raw, run_id=args.run_id)
        run_dir = pathlib.Path(args.run_dir).expanduser().resolve()
        ipath = write_intake_file(run_dir, intake)
        lpath = write_ledger(run_dir, intake)
        tpath = write_transcript(run_dir, intake)
    except UngroundedDeckTypeError as exc:
        # Fail closed: nothing above wrote a file before raising. Exit 3
        # distinguishes "ungrounded deck type" from other failures.
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except RunModeVocabularyError as exc:
        # Fail closed the same way, with its own code: exit 4 distinguishes a
        # refused run-mode declaration from an ungrounded deck type, so a
        # caller can tell the client WHICH answer to fix.
        print(f"error: {exc}", file=sys.stderr)
        return 4
    except SignatureIntakeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    if args.verbose:
        print(f"wrote {ipath}")
        print(f"wrote {lpath}")
        print(f"wrote {tpath}")
        print(f"mandatory pre_capture present: {all(k in intake.get('pre_presentation_capture', {}) for k in MANDATORY_PRE_CAPTURE)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--intake", required=True, help="path to the app intake payload JSON")
    ap.add_argument("--run-dir", required=True, help="deck run directory (contains working/)")
    ap.add_argument("--run-id", default="", help="optional run id stamped into the record")
    ap.add_argument("--verbose", action="store_true")
    return cmd(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
