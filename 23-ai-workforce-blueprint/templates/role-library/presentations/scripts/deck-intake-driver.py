#!/usr/bin/env python3
"""
deck-intake-driver.py -- THE ONE sanctioned intake bridge for Presentations.

WORK-ITEM-06: Un-hardcode deck_type. This driver is the SINGLE place deck_type
is written -- via derive_legacy_fields() from the ONE presentation_type answer.
Never hand-typed. Never defaulted to "webinar" by a hardcoded write.

Reads its question list from intake/interview-app/pages/questions.json -- the
one question file the mini app and the chat both ask from. Supports two
interview modes:

  STANDARD  (--next / --answer / --complete)
    Asks the rows of that one question file one at a time, each with the
    recommended answer, fills the rows the mini app fills by itself, and at
    --complete writes the same intake file the mini app writes (through the
    app's own writer under intake/interview-app/bridge/).

  SIGNATURE (--signature --sig-next / --signature --sig-answer ID TEXT)
    Choice-first (QUICK vs IN-DEPTH), then the SACRED 8 Questions +
    frame-selection question ONE at a time. Answers are assembled into ONE
    atomic record per sp-8-questions.json. The turn-gate is REQUIRED --
    a batch dump is AF-INTAKE-BATCH.

It also carries ONE non-interview command:

  STYLE PICK (--style-pick A|B|C --owner-msg-id ID)
    F5: the ONLY sanctioned client-side writer of
    working/copy/style_preview_choice.json -- the artifact the human gateway
    phase P-STYLE-PICK (order 4.86, executor kind "human", budget 45 min) waits
    for. Records the client's A/B/C reply in the exact shape
    presentation_job.phases.Engine._style_choice_authentic verifies, and
    REFUSES without --owner-msg-id (a pick with no resolvable owner message id
    is a forged approval, AF-FORGED-APPROVAL). It never writes the auto_pick
    provenance -- that belongs to the engine's own timeout auto-pick, which
    fires only under the client's recorded intake.style_pick_auto opt-in
    (the style_and_brand turn's style_pick_auto subfield).

At --complete, the driver writes/merges working/copy/intake.json with all
derived fields, runs prove_sp_routing.py unconditionally for claim-gate
enforcement, and marks the intake ledger complete.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# canonical paths
# ---------------------------------------------------------------------------
SCRIPTS_DIR = Path(__file__).resolve().parent
DEPT_ROOT = SCRIPTS_DIR.parent
INTAKE_DIR = DEPT_ROOT / "intake"
QUESTIONS_PATH = INTAKE_DIR / "interview-app" / "pages" / "questions.json"

# ---------------------------------------------------------------------------
# PRESENTATION_INTAKE_V2 controls legacy-bank compatibility only. A bank's
# one-question conversation contract always takes precedence over the flag.
# ---------------------------------------------------------------------------
def intake_v2_enabled() -> bool:
    raw = (os.environ.get("PRESENTATION_INTAKE_V2") or "on").strip().lower()
    return raw not in ("0", "off", "false", "no")

# ---------------------------------------------------------------------------
# legacy_field_mapping -- the canonical derivation table.
# MIRROR of intake/deck-intake-questions.json's legacy_field_mapping.
# THIS IS THE SOURCE OF TRUTH for deck_type. Every other consumer reads
# intake.json.deck_type -- never derives it independently.
# ---------------------------------------------------------------------------
LEGACY_FIELD_MAPPING: Dict[str, Dict[str, Any]] = {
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
        "requires": ["recipient_name", "extracted_substance"],
    },
    "content_general": {
        "deck_type": "webinar",
        "creation_mode": "content_general",
        "presentation_mode": "general",
        "audience_mode": "GENERAL",
        "requires": ["extracted_substance"],
    },
    "signature": {
        "deck_type": "signature_presentation",
        "creation_mode": "from_scratch",
        "presentation_mode": "general",
        "audience_mode": "STANDARD",
        "note": "creation_mode defaults to from_scratch; overridden to "
                "content_personal/content_general by the signature_source "
                "follow-up when the client is converting existing material "
                "into the signature talk. Never left unset (AF-MODE-UNSET).",
    },
}

# legal presentation_type values -- mirrors __main__.py cmd_new
LEGAL_PRESENTATION_TYPES = ("from_scratch", "content_personal",
                            "content_general", "signature")


# ---------------------------------------------------------------------------
# derive_legacy_fields -- the ONE function that writes deck_type
# ---------------------------------------------------------------------------
def derive_legacy_fields(presentation_type: str,
                         signature_source: Optional[str] = None) -> Dict[str, Any]:
    """Map presentation_type to {deck_type, creation_mode, presentation_mode,
    audience_mode}. This is THE SINGLE derivation point -- every other consumer
    reads intake.json.deck_type; nothing else derives it.

    For presentation_type='signature', signature_source overrides creation_mode:
      'existing_content' -> creation_mode defaults to 'content_general' (safe
      default) until the signature intake clarifies the audience, then corrected.
      'from_scratch' (or unset) -> creation_mode stays 'from_scratch'.
    """
    if presentation_type not in LEGAL_PRESENTATION_TYPES:
        raise ValueError(
            f"presentation_type {presentation_type!r} is not one of "
            f"{LEGAL_PRESENTATION_TYPES}. This is the ONE answer that derives "
            f"deck_type -- it cannot be unset or invalid (AF-MODE-UNSET).")

    mapping = LEGACY_FIELD_MAPPING[presentation_type]
    derived = dict(mapping)  # shallow copy

    if presentation_type == "signature" and signature_source:
        if signature_source == "existing_content":
            # Safe default: content_general until the signature intake
            # clarifies audience scope. Never left unset (AF-MODE-UNSET).
            derived["creation_mode"] = "content_general"
        # 'from_scratch' keeps the default

    return derived


# ---------------------------------------------------------------------------
# question schema loader
# ---------------------------------------------------------------------------
def load_question_schema() -> Dict[str, Any]:
    """Read the one question file (the mini app's pages/questions.json).
    Returns the full parsed document. Exits 2 if missing."""
    if not QUESTIONS_PATH.is_file():
        print("FATAL: the one question file is missing.",
              file=sys.stderr)
        print("  Re-materialize the Presentations department.", file=sys.stderr)
        sys.exit(2)
    with open(QUESTIONS_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def get_questions(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The ordered rows of the one question file. Every row is one answer."""
    questions = list(schema.get("questions", []))
    questions.sort(key=lambda q: q.get("order", 999))
    return questions


# ---------------------------------------------------------------------------
# conditional evaluation
# ---------------------------------------------------------------------------
def should_ask(question: Dict[str, Any],
               answers: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Determine if a conditional question should be asked given current answers.

    Returns (should_ask, skip_reason).
    """
    # conditional_on: {id, equals}, {id, in: [...]} or {any: [cond, ...]}
    # (one of several is enough; _condition_met owns that shape).
    cond = question.get("conditional_on")
    if cond:
        if "any" in cond and not _condition_met(cond, answers):
            return False, f"conditional_on none of {cond.get('any')}"
        cond_id = cond.get("id", "")
        cond_val = answers.get(cond_id)
        if "equals" in cond:
            if cond_val != cond.get("equals"):
                return False, f"conditional_on {cond_id}!={cond['equals']}"
        if "in" in cond:
            if cond_val not in cond.get("in", []):
                return False, f"conditional_on {cond_id} not in {cond['in']}"
        if "truthy" in cond and not _truthy_value(cond_val):
            return False, f"conditional_on {cond_id} is not truthy"

    # ask_if: {question_id, equals}, {question_id, contains}, etc.
    #
    # PD-014: a question marked ask_only_if_previously_wanted carries TWO
    # gates in two DIFFERENT stores -- conditional_on ("this run's answer is
    # no") and ask_if ("the client's preference record holds an earlier
    # yes"). should_ask only ever reads this run's answers, so evaluating the
    # ask_if half here demands the same toggle be both "yes" and "no" at once
    # and leaves the question unaskable in every state. The prior-YES half is
    # enforced where the preference record is readable, never here.
    ask_if = question.get("ask_if")
    if ask_if and question.get("ask_only_if_previously_wanted"):
        ask_if = None
    if ask_if:
        qid = ask_if.get("question_id", "")
        qval = answers.get(qid)
        if "equals" in ask_if:
            if qval != ask_if["equals"]:
                return False, f"ask_if {qid}!={ask_if['equals']}"
        if "contains" in ask_if:
            if not isinstance(qval, str) or ask_if["contains"] not in qval:
                return False, f"ask_if {qid} does not contain {ask_if['contains']}"
        if "contains_any" in ask_if:
            if not isinstance(qval, str) or not any(
                    t in qval for t in ask_if["contains_any"]):
                return False, f"ask_if {qid} contains none of {ask_if['contains_any']}"
        if "truthy" in ask_if:
            if not qval:
                return False, f"ask_if {qid} is not truthy"

    return True, None


# ---------------------------------------------------------------------------
# intake JSON read/write
# ---------------------------------------------------------------------------
def read_intake_json(run_dir: Path) -> Dict[str, Any]:
    """Read working/copy/intake.json. Returns empty dict if absent."""
    path = run_dir / "working" / "copy" / "intake.json"
    if not path.is_file():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
            return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def write_intake_json(run_dir: Path, intake: Dict[str, Any]) -> None:
    """Write working/copy/intake.json atomically."""
    dest = run_dir / "working" / "copy"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "intake.json"
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(intake, fh, indent=2, default=str)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# requester identity -- fix/deck-type-routing-bypass follow-up.
#
# b01d2a09 diagnosed the gap in these exact words: "the dispatcher knows it
# but never writes it down." Two dispatchers (mc-route.sh's REQUESTER_CHAT_ID
# / REQUESTER_CHANNEL and whatever exports PRESENTATION_REQUESTER_CHAT_ID /
# ROUTE_PRES_REQUESTER_CHAT_ID / MC_ROUTE_REQUESTER_CHAT_ID before invoking
# this driver) already know the requester at dispatch time, and cc_board.py's
# resolve_requester() already reads that SAME set of env keys -- but only for
# CC-board task registration, a different purpose than the engine's own hard
# gate (presentation_job.py --new dies with no requester.chat_id; see
# presentation_job/__main__.py cmd_new). Neither dispatcher ever persisted the
# value into working/copy/intake.json, the ONE file resolve_intake.py (and
# therefore the engine) actually reads. This driver is where intake.json is
# actually produced, so --complete is the correct place to make the stamp
# durable: whichever env var the calling dispatcher exported is read once,
# here, and merged into intake -- never overwriting a value already on disk
# (an upstream writer or a re-run always wins over the environment).
#
# _REQUESTER_ENV_KEYS mirrors cc_board.py's own constant of the same name
# byte-for-byte -- one vocabulary, read in two places for two purposes.
_REQUESTER_ENV_KEYS = (
    "PRESENTATION_REQUESTER_CHAT_ID",
    "ROUTE_PRES_REQUESTER_CHAT_ID",
    "MC_ROUTE_REQUESTER_CHAT_ID",
)


def _resolve_operator_fallback() -> Tuple[str, str]:
    """Lazily import operator_requester.py (same directory as this driver)
    and call its resolve_operator_chat_id(). Returns ("", "") -- never
    raises -- if the module cannot be imported, so a missing/broken OPTIONAL
    module degrades to 'no operator fallback available', never a crash of
    --complete/--record. See operator_requester.py's own docstring for the
    full FIX F19 rationale."""
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from operator_requester import resolve_operator_chat_id  # type: ignore
        return resolve_operator_chat_id()
    except Exception:
        return ("", "")


def _resolve_requester_from_env(existing_intake: Dict[str, Any]) -> Dict[str, str]:
    """Return {requester_chat_id, requester_channel} updates to merge into
    working/copy/intake.json. Returns {} -- never a fabricated value -- when
    intake already has a requester_chat_id (do not clobber).

    Order:
      1. the environment the dispatcher already sets (_REQUESTER_ENV_KEYS
         above) -- the real client's chat-surface identity, when a
         dispatcher exported it. This is the RIGHT source for a genuine
         client order and always wins when present.
      2. FIX F19: the sanctioned OPERATOR fallback (operator_requester.py),
         read by NAME from ~/.openclaw/openclaw.json's env.vars -- never a
         client identity, never invented. Closes the case the env-var path
         above never covered: a genuinely operator-initiated run where no
         dispatcher ever had a client chat id to export. Before this fix
         that case resolved to {} forever, and presentation_job.py --new's
         own F1 hard-fail then caught every such run with nobody able to
         start a deck unattended.
    Only when BOTH resolve nothing does this return {} and leave the
    engine's F1 gate to fire exactly as designed -- this function never
    bypasses that gate, it only ever adds a legitimate source.
    """
    if str(existing_intake.get("requester_chat_id") or "").strip():
        return {}
    chat_id = ""
    for key in _REQUESTER_ENV_KEYS:
        val = str(os.environ.get(key) or "").strip()
        if val:
            chat_id = val
            break
    if chat_id:
        channel = str(os.environ.get("PRESENTATION_REQUESTER_CHANNEL") or "").strip() or "telegram"
        return {"requester_chat_id": chat_id, "requester_channel": channel}

    op_chat_id, op_channel = _resolve_operator_fallback()
    if op_chat_id:
        return {"requester_chat_id": op_chat_id, "requester_channel": op_channel}
    return {}


# ---------------------------------------------------------------------------
# the NESTED requester object -- the shape the ENGINE itself reads
# (PD-TEST-049).
#
# THE SECOND HALF OF THE F19 GAP. The block above makes the requester durable
# as the FLAT pair working/copy/intake.json's OTHER readers use:
# presentation_job/resolve_intake.py reads `requester_chat_id` /
# `requester_channel` there (resolve_intake.py:477-480) and turns them into the
# nested `requester: {chat_id, client_name, channel}` object the engine's --new
# wants (resolve_intake.py:498-504). That works for the two SHELL callers that
# run resolve_intake.py first -- presentation-canonical-entry.sh:1188 and
# presentation-intake-poll.sh:1270 -- because they hand the engine
# `working/checkpoints/.engine-intake.json`, resolve_intake.py's OWN output.
#
# The launcher path does NOT go through resolve_intake.py: launcher.py:
# 1763-1771 passes `working/copy/intake.json` STRAIGHT to the engine as
# --intake (its documented launcher contract -- launcher.py:1760-1761 and
# dispatch_new's docstring, launcher.py:1884-1885: "The engine's --new path
# reads intake_json from the run directory's working/copy/intake.json").
# The engine then reads the NESTED object
# (presentation_job/__main__.py:266 `intake.get("requester") or {}`) and
# hard-fails F1 when it carries no chat_id (__main__.py:278-281).
#
# So a run produced by THIS driver and launched by the launcher -- the
# operator-delegated bridge path, intake_bridge.drive_operator_contract()
# -> `deck-intake-driver.py --complete` -> launcher.dispatch_new() -- carried a
# perfectly good requester in the FLAT shape and still died at F1 with an
# EMPTY NESTED object. Because this driver is the SOLE writer of the file
# (comment above; intake_bridge.py:1108-1110), the mirror belongs HERE: the
# producer emits both shapes and the file is self-sufficient for both
# consumers. resolve_intake.py is left untouched and still reads the flat pair.
_OPERATOR_REQUESTER_CLIENT_NAME = "operator"


def _ensure_nested_requester(intake: Dict[str, Any]) -> None:
    """Mirror intake.json's FLAT requester pair into the NESTED `requester`
    object the engine's --new actually reads, IN PLACE.

    Sourced from whatever the file already carries, so this covers both the
    freshly-stamped case AND the upstream-stamped case
    (_resolve_requester_from_env() returns {} -- deliberately, never
    clobbering -- when a value is already on disk; the nested mirror must
    still be derived from it, or such a run keeps dying at F1).

    Never fabricates: with no chat_id anywhere this writes NOTHING and the
    engine's own F1 gate fires exactly as designed. The emitted shape is the
    product's own canonical one -- `{"chat_id", "client_name", "channel"}`,
    byte-for-byte the object resolve_intake.py:498-500 builds and the shape
    real runs' state.json carries.
    """
    existing = intake.get("requester")
    if isinstance(existing, dict) and str(existing.get("chat_id") or "").strip():
        return
    chat_id = str(intake.get("requester_chat_id") or "").strip()
    if not chat_id:
        return
    channel = str(intake.get("requester_channel") or "").strip() or "telegram"
    client_name = str(intake.get("client_name") or "").strip() \
        or _OPERATOR_REQUESTER_CLIENT_NAME
    intake["requester"] = {"chat_id": chat_id,
                           "client_name": client_name,
                           "channel": channel}


def _stamp_requester(intake: Dict[str, Any]) -> Dict[str, Any]:
    """Stamp the requester onto `intake` in BOTH shapes its readers use, and
    return it (for easy call-site chaining). Resolve first (env -> sanctioned
    operator fallback), then mirror into the nested engine object. The single
    entry point every finalize path in this driver calls."""
    intake.update(_resolve_requester_from_env(intake))
    _ensure_nested_requester(intake)
    return intake


def read_intake_ledger(run_dir: Path) -> Dict[str, Any]:
    """Read working/interview/intake_ledger.json. Returns empty dict if absent."""
    path = run_dir / "working" / "interview" / "intake_ledger.json"
    if not path.is_file():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
            return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def write_intake_ledger(run_dir: Path, ledger: Dict[str, Any]) -> None:
    """Write working/interview/intake_ledger.json atomically."""
    dest = run_dir / "working" / "interview"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "intake_ledger.json"
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, indent=2, default=str)
    os.replace(tmp, path)


def write_intake_transcript(run_dir: Path,
                            envelope: Any) -> None:
    """Write working/interview/intake_transcript.json atomically.

    FAULT-21 fix (2026-08-20): this is now ONLY ever called with the full,
    freshly-signed driver envelope produced by _finalize_transcript_envelope()
    -- never with a read-then-append of whatever was already on disk. The old
    read-append-write pattern (read_intake_transcript() -- list-only, silently
    returned [] for a dict -- then write back over the same path) is exactly
    how a signed envelope got silently replaced by a 2-entry bare list live:
    the append saw a dict, treated it as "no prior transcript", and clobbered
    it. See read_intake_transcript_raw()/write_intake_transcript_raw() below
    for where turns are actually appended now (a SEPARATE file the signed
    envelope is never read-modified from)."""
    dest = run_dir / "working" / "interview"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "intake_transcript.json"
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(envelope, fh, indent=2, default=str)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# FAULT-21 fix (2026-08-20): the driver's OWN append-only turn log.
#
# Root cause of the live incident: cmd_answer / _sig_answer both did a
# read-append-write directly against working/interview/intake_transcript.json
# -- the SAME path the signed envelope ({"format": "sp-intake-transcript-v1",
# ..., "driver_signature": ...}) lives at once an intake (or a signature
# intake) has been finalized. The read side (the old read_intake_transcript())
# only understood a bare list -- `obj if isinstance(obj, list) else []` -- so
# once the file held a signed dict envelope, the very next --answer silently
# saw "no prior transcript", appended its 1-2 new turns to an empty list, and
# wrote that 2-entry bare list straight over the signed envelope. No error, no
# warning, no backup -- driver_signature and qid_sequence just vanished, and
# P-SP-INTAKE-TRACE correctly (but confusingly, after the fact) fail-closed.
#
# The fix: turns are appended ONLY here, to a file the signed envelope NEVER
# lives at. The envelope at intake_transcript.json is always a full,
# from-scratch regeneration from this log (_finalize_transcript_envelope(),
# below) -- never a read-modify-write of the envelope file itself. That
# structurally removes the hazard rather than papering over it with an
# isinstance() check at each call site.
# ---------------------------------------------------------------------------
def read_intake_transcript_raw(run_dir: Path) -> List[Dict[str, Any]]:
    """Read working/interview/intake_transcript_raw.json -- the append-only
    turn log ({"role", "text", "qid"} records) cmd_answer/_sig_answer append
    to. Returns [] if absent/unreadable (same tolerant-degrade posture as
    every other reader in this file)."""
    path = run_dir / "working" / "interview" / "intake_transcript_raw.json"
    if not path.is_file():
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
            return obj if isinstance(obj, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def write_intake_transcript_raw(run_dir: Path,
                                turns: List[Dict[str, Any]]) -> None:
    """Write working/interview/intake_transcript_raw.json atomically. This
    file is ALWAYS a bare list -- it is never the signed envelope, so there is
    no dict-vs-list ambiguity for a caller to mishandle."""
    dest = run_dir / "working" / "interview"
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "intake_transcript_raw.json"
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(turns, fh, indent=2, default=str)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# STANDARD mode -- turn-gate: --next / --answer / --complete
# ---------------------------------------------------------------------------
def _first_unanswered(questions: List[Dict[str, Any]],
                      answers: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Find the first question whose storeOn key is not in answers,
    respecting conditional skips."""
    for q in questions:
        qid = q["id"]
        store_on = q.get("storeOn", qid)
        if store_on in answers or qid in answers or q.get("answer_field", qid) in answers:
            continue
        should, _reason = should_ask(q, answers)
        if not should:
            continue
        return q
    return None


def _first_unanswered_progressive(questions: List[Dict[str, Any]],
                                    answers: Dict[str, Any],
                                    preferences: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """PRES-056 progressive variant of _first_unanswered: the next turn in
    bank order that the progressive gate still wants asked (canonical skip
    + deliverable conditioning + preference reuse). Pure read -- callers
    persist skips themselves."""
    selected = selected_deliverables(answers)
    for q in questions:
        qid = q["id"]
        store_on = q.get("storeOn", qid)
        if store_on in answers or qid in answers or q.get("answer_field", qid) in answers:
            continue
        ask, _reason = should_ask_progressive(q, answers, selected,
                                              preferences)
        if not ask:
            continue
        return q
    return None


# ---------------------------------------------------------------------------
# THE CHAT INTERVIEW ON THE ONE QUESTION FILE (R57, U46)
#
# pages/questions.json is the only question set. Standard mode asks its rows
# one at a time with the recommended answer, fills the rows the mini app fills
# itself, and at --complete builds the record the page and worker build and
# hands it to the app's own writer so both doors write the same intake file.
# ---------------------------------------------------------------------------
_INTAKE_WRITER_MODULE = None


def _intake_writer_module():
    global _INTAKE_WRITER_MODULE
    if _INTAKE_WRITER_MODULE is None:
        import importlib.util as _ilu
        path = (DEPT_ROOT / "intake" / "interview-app" / "bridge"
                / "intake_writer.py")
        spec = _ilu.spec_from_file_location("intake_writer_u46", str(path))
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _INTAKE_WRITER_MODULE = mod
    return _INTAKE_WRITER_MODULE


_ENGINE_SWITCH_MODULE = None
_ENGINE_SWITCH_TRIED = False


def _engine_is_old() -> bool:
    """True while today's engine makes the decks -- runner/engine_switch.py,
    called not edited. Loading the file directly avoids importing the runner
    package (and everything its __init__ might pull in) for one env read."""
    global _ENGINE_SWITCH_MODULE, _ENGINE_SWITCH_TRIED
    if not _ENGINE_SWITCH_TRIED:
        _ENGINE_SWITCH_TRIED = True
        try:
            import importlib.util as _ilu
            path = SCRIPTS_DIR / "runner" / "engine_switch.py"
            spec = _ilu.spec_from_file_location("engine_switch_for_driver", str(path))
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _ENGINE_SWITCH_MODULE = mod
        except Exception:  # noqa: BLE001 -- no switch file: old is today's default
            _ENGINE_SWITCH_MODULE = None
    if _ENGINE_SWITCH_MODULE is None:
        return True
    return _ENGINE_SWITCH_MODULE.engine() != "new"


def _has_offer(answers: Dict[str, Any]) -> bool:
    """The one offer rule (the same predicate that sets pitch_included)."""
    return (answers.get("needs_offer") == "yes"
            or answers.get("goal") == "buy_offer"
            or answers.get("presentation_type") == "signature")


def _stated_offer_time(answers: Dict[str, Any]) -> Optional[str]:
    iw = _intake_writer_module()
    return iw.stated_time_duration(answers.get("offer_stack"))


def _time_question_active(answers: Dict[str, Any]) -> bool:
    """M8: the time question is shown and required only when all three hold:
    a deck with an offer, today's engine making the decks, and no time
    already stated in the offer list."""
    return (_has_offer(answers) and _engine_is_old()
            and not _stated_offer_time(answers))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rows_sorted(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    return sorted(schema.get("questions", []),
                  key=lambda q: q.get("order", 999))


def _answers_from_entries(entries: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in entries.items():
        if str(k).startswith("_"):
            continue
        out[k] = v.get("value") if isinstance(v, dict) else v
    return out


def _rec_label_of(q: Dict[str, Any], value: Any) -> str:
    text = str(value if value is not None else "").strip()
    joiner = q.get("joiner")
    parts = [p.strip() for p in text.split(joiner)] if joiner else [text]
    labels = q.get("value_labels") or {}
    return ", ".join(str(labels.get(p, p)) for p in parts)


def _rec_state(q: Dict[str, Any],
               answers: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    # shortcut: chat has no helper source yet, so on_file/ready rules count as
    # unmet; feed them from the helper source when the chat door has one.
    for rule in q.get("recommended_when") or []:
        ok = True
        if rule.get("on_file"):
            ok = False
        if rule.get("ready"):
            ok = False
        if rule.get("id"):
            # Same evaluation as pages/index.html recState: the id condition
            # is added to any on_file/ready conditions above, never replacing
            # them. pages_kind needs ready AND goal=buy_offer; chat has no
            # ready source yet, so it falls back to its recommended value.
            val = str(answers.get(rule["id"], "") or "")
            if rule.get("in"):
                ok = ok and val.lower() in [str(x).lower() for x in rule["in"]]
            else:
                ok = ok and val.lower() == str(rule.get("equals", "")).lower()
        if ok:
            return {"value": rule.get("value")}
    recommended = q.get("recommended")
    if isinstance(recommended, dict):
        return None
    if recommended is None:
        return None
    return {"value": recommended}


def _rec_shown(q: Dict[str, Any], rec: Dict[str, Any]) -> str:
    value = rec.get("value")
    quick = q.get("quick") or {}
    if quick and quick.get("value") == value:
        return str(quick.get("label", value))
    if q.get("kind") in ("multi", "enum", "integer", "logo", "look"):
        return _rec_label_of(q, value)
    return str(value if value is not None else "").strip()


def _tap_record(root: str, answers: Dict[str, Any], tap_meta: Dict[str, Any],
                asked_at: Dict[str, Any]) -> Dict[str, Any]:
    if root in tap_meta:
        m = tap_meta[root]
        return {"origin": m.get("origin", "client"), "value": m.get("value", ""),
                "shown": m.get("shown", ""),
                "asked_at": m.get("asked_at") or asked_at.get(root) or _now_iso(),
                "at": m.get("at") or _now_iso()}
    if root in answers:
        val = str(answers[root])
        return {"origin": "client", "value": val, "shown": val,
                "asked_at": asked_at.get(root) or _now_iso(), "at": _now_iso()}
    return {"origin": "client", "value": "", "shown": "",
            "asked_at": asked_at.get(root) or _now_iso(), "at": _now_iso()}


def _auto_row_value(row: Dict[str, Any], answers: Dict[str, Any],
                    tap_meta: Dict[str, Any], asked_at: Dict[str, Any]) -> str:
    qid = row["id"]
    if qid == "needs_offer":
        return "yes" if (answers.get("goal") == "buy_offer"
                         or answers.get("presentation_type") == "signature") else "no"
    if row.get("from_tick"):
        ticks = [t.strip() for t in str(answers.get("deliverables") or "").split(",")]
        return "yes" if row["from_tick"] in ticks else "no"
    if qid.endswith("_tap"):
        return json.dumps(_tap_record(qid[:-4], answers, tap_meta, asked_at),
                          separators=(",", ":"))
    if qid == "plan_decisions":
        return ""
    return ""


def _row_is_active(row: Dict[str, Any], answers: Dict[str, Any]) -> bool:
    if row.get("id") == "time_to_result":
        return _time_question_active(answers)
    should, _reason = should_ask(row, answers)
    return should


def _next_visible_row(entries: Dict[str, Any], rows: List[Dict[str, Any]],
                      ledger: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Fill the rows the mini app fills itself and return the next row a person
    answers. Returns (row_or_None, entries_changed)."""
    answers = _answers_from_entries(entries)
    asked_at = ledger.setdefault("asked_at", {})
    tap_meta = ledger.setdefault("tap_meta", {})
    rows_by_id = {q["id"]: q for q in rows}
    changed = False
    for _ in range(len(rows) * 4 + 10):
        progressed = False
        for row in rows:
            qid = row["id"]
            if qid in answers:
                continue
            if row.get("hidden"):
                val = _auto_row_value(row, answers, tap_meta, asked_at)
                now = _now_iso()
                entries[qid] = {"value": val, "validated": True,
                                "source": "derived", "answered_at": now,
                                "normalized": val, "answer": str(val)}
                answers[qid] = val
                progressed = True
                changed = True
                continue
            if qid == "time_to_result" and _has_offer(answers) \
                    and _engine_is_old() and _stated_offer_time(answers):
                # A time was already stated in the offer list: the question is
                # not asked. Record the same empty answer the page posts for
                # this row, so both doors write the same intake file; the
                # writer derives the stated time from the offer list.
                now = _now_iso()
                entries[qid] = {"value": "", "validated": True,
                                "source": "derived", "answered_at": now,
                                "normalized": "", "answer": ""}
                answers[qid] = ""
                progressed = True
                changed = True
                continue
            if not _row_is_active(row, answers):
                continue
            if row.get("with") and row.get("box_prompts"):
                root_value = answers.get(row["with"])
                if root_value is not None and not row["box_prompts"].get(str(root_value)):
                    parent = rows_by_id.get(row["with"]) or {}
                    val = (_rec_label_of(parent, root_value)
                           if qid == "cta_action" else "")
                    now = _now_iso()
                    entries[qid] = {"value": val, "validated": True,
                                    "source": "derived", "answered_at": now,
                                    "normalized": val, "answer": str(val)}
                    answers[qid] = val
                    progressed = True
                    changed = True
                    continue
            return row, changed
        if not progressed:
            break
    return None, changed


def _emit_new_question(qdef: Dict[str, Any], answers: Dict[str, Any]) -> int:
    prompt = qdef.get("prompt", "")
    if qdef.get("with") and qdef.get("box_prompts"):
        root_value = answers.get(qdef["with"])
        if root_value is not None and qdef["box_prompts"].get(str(root_value)):
            prompt = qdef["box_prompts"][str(root_value)]
    output: Dict[str, Any] = {
        "question_id": qdef["id"],
        "order": qdef.get("order"),
        "prompt": prompt,
        "kind": qdef.get("kind", "text"),
        "required": qdef.get("required", False),
        "label": qdef.get("label", ""),
    }
    for key in ("help", "why", "allowed_values", "value_labels", "value_help",
                "joiner", "max_picks", "quick", "examples", "no_recommendation",
                "screen", "with", "switch", "conditional_on", "ask_if",
                "recommended_label", "accept_label", "none_label", "ideas",
                "required_box", "box_prompts"):
        if qdef.get(key) is not None:
            output[key] = qdef[key]
    rec = _rec_state(qdef, answers)
    if rec is not None:
        output["recommended"] = rec["value"]
        shown = _rec_shown(qdef, rec)
        row_rec = qdef.get("recommended")
        label = (qdef.get("recommended_label")
                 if isinstance(row_rec, str) and row_rec == rec["value"]
                 and qdef.get("recommended_label") else shown)
        output["recommended_label"] = label
        output["recommended_shown"] = shown
    print(json.dumps(output, indent=2))
    return 0


def _new_cmd_next(args) -> int:
    run_dir = args.run_dir.expanduser().resolve()
    schema = load_question_schema()
    rows = _rows_sorted(schema)
    ledger = read_intake_ledger(run_dir)
    entries = ledger.setdefault("entries", {})
    next_q, changed = _next_visible_row(entries, rows, ledger)
    if changed:
        ledger["entries"] = entries
        ledger.setdefault("status", "in_progress")
        ledger["updated_at"] = _now_iso()
        write_intake_ledger(run_dir, ledger)
    if next_q is None:
        print(json.dumps({"status": "complete",
                          "message": "All questions answered. Run --complete to finalize."}))
        return 0
    ledger.setdefault("asked_at", {})[next_q["id"]] = _now_iso()
    ledger["entries"] = entries
    ledger.setdefault("status", "in_progress")
    ledger["updated_at"] = _now_iso()
    write_intake_ledger(run_dir, ledger)
    return _emit_new_question(next_q, _answers_from_entries(entries))


def _normalize_new_answer(row: Dict[str, Any], text: Any,
                          answers: Dict[str, Any],
                          rows_by_id: Dict[str, Dict[str, Any]]):
    raw = str(text if text is not None else "").strip()
    qid = row["id"]
    kind = row.get("kind", "text")
    required = bool(row.get("required"))
    if kind == "logo" and not raw:
        rec = _rec_state(row, answers)
        raw = str(rec["value"]) if rec else "none"
    if raw == "":
        if qid == "named_methodology" and _has_offer(answers):
            return None, ("For a deck with an offer I need the name of what "
                          "you teach -- type a name, or type \"It has no "
                          "name. Go on without one.\" if it has no name.")
        if qid == "time_to_result" and _time_question_active(answers):
            return None, ("I need a rough time here -- for example, about "
                          "2 weeks. How soon your buyer sees the result is "
                          "written on the deck, and without a time the "
                          "build stops later.")
        if required:
            return None, "an answer is required"
        return "", None
    if qid == "time_to_result" and _time_question_active(answers) \
            and not _intake_writer_module().has_time_duration(raw):
        return None, ("I need a rough time here -- for example, about "
                      "2 weeks. How soon your buyer sees the result is "
                      "written on the deck, and without a time the "
                      "build stops later.")
    if qid == "cta_action":
        goal = answers.get("goal")
        parent = rows_by_id.get("goal") or {}
        return f"{_rec_label_of(parent, goal)}: {raw}", None
    if kind in ("enum", "look"):
        allowed = [str(a) for a in (row.get("allowed_values") or [])]
        labels = row.get("value_labels") or {}
        for a in allowed:
            if a.lower() == raw.lower():
                return a, None
        for a in allowed:
            if str(labels.get(a, "")).strip().lower() == raw.lower():
                return a, None
        quick = row.get("quick") or {}
        if quick and str(quick.get("label", "")).strip().lower() == raw.lower():
            return quick.get("value"), None
        return None, f"{raw!r} is not one of: {', '.join(allowed)}"
    if kind == "integer":
        allowed = [str(a) for a in (row.get("allowed_values") or [])]
        labels = row.get("value_labels") or {}
        for a in allowed:
            if a == raw or str(labels.get(a, "")).strip().lower() == raw.lower():
                return a, None
        if not allowed and re.fullmatch(r"-?\d+", raw):
            return raw, None
        return None, f"{raw!r} is not one of: {', '.join(allowed)}"
    if kind == "multi":
        allowed = [str(a) for a in (row.get("allowed_values") or [])]
        labels = row.get("value_labels") or {}
        joiner = row.get("joiner") or ","
        tokens = [t.strip() for t in
                  (raw.split(joiner) if joiner in raw else raw.split(","))]
        picked = set()
        for tok in tokens:
            if not tok:
                continue
            hit = None
            for a in allowed:
                if (a.lower() == tok.lower()
                        or str(labels.get(a, "")).strip().lower() == tok.lower()):
                    hit = a
                    break
            if hit is None:
                return None, f"{tok!r} is not one of: {', '.join(allowed)}"
            picked.add(hit)
        for v, also in (row.get("ticks_too") or {}).items():
            if v in picked:
                picked.add(also)
        if not picked:
            return (None, "an answer is required") if required else ("", None)
        vals = [a for a in allowed if a in picked]
        return (joiner.join(vals) if row.get("joiner") else ", ".join(vals)), None
    if kind == "logo":
        low = raw.lower()
        if (low == "none"
                or low == str(row.get("recommended_label", "")).strip().lower()):
            return "none", None
        if low == "on_file":
            return "on_file", None
        if low.startswith("link:"):
            return "link: " + raw[5:].strip(), None
        if raw.startswith("http://") or raw.startswith("https://"):
            return "link: " + raw, None
        return raw, None
    quick = row.get("quick") or {}
    if quick and str(quick.get("label", "")).strip().lower() == raw.lower():
        return str(quick.get("value")), None
    return raw, None


def _new_cmd_answer(args) -> int:
    run_dir = args.run_dir.expanduser().resolve()
    qid = args.question_id
    schema = load_question_schema()
    rows = _rows_sorted(schema)
    rows_by_id = {q["id"]: q for q in rows}
    ledger = read_intake_ledger(run_dir)
    entries = ledger.setdefault("entries", {})
    next_q, _changed = _next_visible_row(entries, rows, ledger)
    post_completion = False
    if next_q is None:
        row = rows_by_id.get(qid)
        if row is None:
            print(json.dumps({"error": "All questions are already answered."}))
            return 1
        # FAULT-21: a known row answered after completion appends to the raw
        # log and re-signs below (mirrors _sig_answer); unknown ids stay
        # refused above.
        next_q = row
        post_completion = True
    if next_q["id"] != qid:
        print(json.dumps({"error": f"Out-of-order answer: expected "
                                   f"{next_q['id']!r}, got {qid!r}. One "
                                   f"question at a time."}))
        return 1
    answers = _answers_from_entries(entries)
    value, err = _normalize_new_answer(next_q, args.text, answers, rows_by_id)
    if err:
        print(json.dumps({"error": err}))
        return 1
    now = _now_iso()
    owner_msg_id = str(getattr(args, "owner_msg_id", None) or "").strip()
    operator_contract = bool(getattr(args, "operator_contract", False))
    prov_stamp: Dict[str, Any] = {}
    if operator_contract and owner_msg_id:
        print(json.dumps({"error": "--operator-contract replaces "
                                   "--owner-msg-id; give one, not both"}))
        return 1
    if operator_contract:
        verified, _vc, digest_or_reason = _verify_operator_contract(run_dir)
        if not verified:
            print(json.dumps({"error": "--operator-contract needs a signed "
                                       "working/interview/operator_contract.json: "
                                       + str(digest_or_reason)}))
            return 1
        prov_stamp = {"source": "operator-contract",
                      "contract_sha256": digest_or_reason}
    elif owner_msg_id:
        prov_stamp = {"owner_msg_id": owner_msg_id}
    tap_row = rows_by_id.get(qid + "_tap")
    if tap_row is not None:
        rec = _rec_state(next_q, answers)
        untouched = bool(rec) and str(value) == str(rec["value"])
        ledger.setdefault("tap_meta", {})[qid] = {
            "origin": "client_confirmed" if untouched else "client",
            "value": value,
            "shown": _rec_shown(next_q, rec) if untouched else value,
            "asked_at": ledger.setdefault("asked_at", {}).get(qid) or now,
            "at": now,
        }
    entries[qid] = {"value": value, "validated": True,
                    "source": "deck-intake-driver", "answered_at": now,
                    "normalized": value, "answer": str(value), **prov_stamp}
    ledger["entries"] = entries
    ledger["status"] = "in_progress"
    ledger["updated_at"] = now
    write_intake_ledger(run_dir, ledger)
    prompt = next_q.get("prompt", qid)
    if next_q.get("with") and next_q.get("box_prompts"):
        rv = answers.get(next_q["with"])
        if rv is not None and next_q["box_prompts"].get(str(rv)):
            prompt = next_q["box_prompts"][str(rv)]
    raw_turns = read_intake_transcript_raw(run_dir)
    raw_turns.append({"role": "assistant", "text": prompt, "qid": qid})
    raw_turns.append({"role": "owner", "text": str(value), "qid": qid})
    write_intake_transcript_raw(run_dir, raw_turns)
    if post_completion:
        envelope, warning = _finalize_transcript_envelope(run_dir)
        print("  NOTICE  [POST-COMPLETION-APPEND] this answer was recorded "
              "after the intake already completed. The signed driver "
              "envelope at working/interview/intake_transcript.json was "
              "RE-SIGNED to include this new turn -- provenance was "
              "preserved and extended, never overwritten.",
              file=sys.stderr)
        if warning:
            print(f"  WARN  {warning}", file=sys.stderr)
        ledger["entries"] = entries
        ledger["updated_at"] = _now_iso()
        write_intake_ledger(run_dir, ledger)
        print(json.dumps({"status": "complete", "question_id": qid,
                          "post_completion_append": True,
                          "envelope_resigned": envelope is not None},
                         indent=2))
        return 0
    next2, changed = _next_visible_row(entries, rows, ledger)
    ledger["entries"] = entries
    if next2 is None:
        ledger["updated_at"] = _now_iso()
        write_intake_ledger(run_dir, ledger)
        print(json.dumps({"status": "complete",
                          "message": "All questions answered. Run --complete "
                                     "to finalize."}))
        return 0
    ledger.setdefault("asked_at", {})[next2["id"]] = _now_iso()
    ledger["updated_at"] = _now_iso()
    write_intake_ledger(run_dir, ledger)
    return _emit_new_question(next2, _answers_from_entries(entries))


def _assemble_app_intake(answers: Dict[str, Any],
                         rows: List[Dict[str, Any]],
                         run_dir: Path) -> Dict[str, Any]:
    """Build the same record the mini app's page + worker build for these
    answers, ready for the app's own writer (intake_writer.py)."""
    iw = _intake_writer_module()
    schema = load_question_schema()
    by_id = {q["id"]: q for q in rows}
    brief: Dict[str, Any] = {}
    pre: Dict[str, Any] = {}
    intake_flat: Dict[str, Any] = {}
    out_answers: Dict[str, Any] = {}
    for qid, value in answers.items():
        row = by_id.get(qid, {})
        store_on = row.get("storeOn") or ("deck_brief." + str(qid).upper())
        out_answers[qid] = value
        parts = str(store_on).split(".")
        section = parts[0] if len(parts) > 1 else "deck_brief"
        key = parts[1] if len(parts) > 1 else str(qid).upper()
        if section == "pre_presentation_capture":
            pre[key] = value
        elif section == "intake":
            intake_flat[key] = value
        else:
            brief[key] = value
    ptype = out_answers.get("presentation_type")
    mapping = iw.LEGACY_FIELD_MAPPING.get(str(ptype))
    if not mapping:
        raise ValueError("deck type could not be grounded: presentation_type "
                         "is missing or unrecognized")
    duration_min: Optional[Any] = None
    raw_duration = out_answers.get("duration_min")
    if raw_duration is not None and str(raw_duration).strip() != "":
        try:
            num = float(str(raw_duration))
            if math.isfinite(num):
                duration_min = int(num) if num.is_integer() else num
        except ValueError:
            duration_min = None
    session: Dict[str, Any] = {}
    sp = run_dir / "session.json"
    if sp.is_file():
        try:
            loaded = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                session = loaded
        except (OSError, json.JSONDecodeError):
            session = {}
    intake_session_id = (os.environ.get("PRESENTATION_INTAKE_SESSION_ID")
                         or str(session.get("intake_session_id") or "")
                         or run_dir.name)
    company_id = (os.environ.get("INTAKE_COMPANY_ID")
                  or str(session.get("company_id") or ""))
    installation_id = (os.environ.get("INTAKE_INSTALLATION_ID")
                       or str(session.get("installation_id") or ""))
    presentation_id = (os.environ.get("PRESENTATION_PRESENTATION_ID")
                       or str(session.get("presentation_id") or ""))
    run_id = (os.environ.get("PRESENTATION_RUN_ID")
              or str(session.get("run_id") or ""))
    record: Dict[str, Any] = {}
    record["interview_confirmed"] = True
    if duration_min is not None:
        record["target_talk_minutes"] = duration_min
    recipient = out_answers.get("recipient_name")
    record["recipient_name"] = "" if recipient is None else str(recipient)
    record["created_at"] = _now_iso()
    record["source"] = "presentation-interview-app"
    record["intake_session_id"] = intake_session_id
    record["company_id"] = company_id
    record["installation_id"] = installation_id
    record["presentation_id"] = presentation_id
    record["run_id"] = run_id
    record["question_set"] = str(schema.get("question_set") or "standard")
    record["presentation_type"] = ptype
    for k in ("deck_type", "creation_mode", "presentation_mode", "audience_mode"):
        if k in mapping:
            record[k] = mapping[k]
    pre_out = {
        "REPRESENTATION_MIX": ("100% of the stated audience"
                               if brief.get("AUDIENCE") else ""),
        "AUDIENCE_COMPOSITION_NOTE": brief.get("AUDIENCE") or "",
        "GROUNDED_CONTENT": brief.get("OFFER_NAME") or "",
        "VISUAL_MIX": "mix",
        "DARK_OK": False,
        "HOOK_SEED": brief.get("TRANSFORMATION_PROMISE") or "",
    }
    pre_out.update(pre)
    record["pre_presentation_capture"] = pre_out
    provenance = getattr(iw, "_DERIVED_PRE_CAPTURE_PROVENANCE", {})
    record["derived_field_provenance"] = {
        k: dict(provenance[k]) for k in provenance if k not in pre}
    record["deck_brief"] = brief
    record["intake"] = intake_flat
    record["answers"] = out_answers
    return record


def _new_cmd_complete(args) -> int:
    run_dir = args.run_dir.expanduser().resolve()
    ledger = read_intake_ledger(run_dir)
    if not ledger.get("entries"):
        print(json.dumps({"error": "No intake answers recorded. Run "
                                   "--next / --answer first."}))
        return 1
    schema = load_question_schema()
    rows = _rows_sorted(schema)
    entries = ledger.get("entries", {})
    next_q, changed = _next_visible_row(entries, rows, ledger)
    if changed:
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
    if next_q is not None:
        print(json.dumps({
            "status": "incomplete",
            "error": "the interview is not finished: a turn is still unanswered",
            "missing": [next_q["id"]],
        }))
        return 3
    # PD-004b (same check main's cmd_complete runs): no answer reaches a
    # "complete" intake without proof of where it came from. Runs BEFORE
    # anything is written, so an `enforce` refusal leaves intake.json and
    # the ledger exactly as they were.
    prov_rc = _provenance_gate(run_dir, ledger, door="--complete")
    if prov_rc:
        return prov_rc
    answers = _answers_from_entries(entries)
    iw = _intake_writer_module()
    try:
        record = _assemble_app_intake(answers, rows, run_dir)
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    # Carry a requester already on disk onto the fresh record so
    # _stamp_requester() no-clobbers and mirrors it instead of letting the
    # box fallback win by omission (main's cmd_complete stamped the on-disk
    # intake dict itself).
    _existing_intake = read_intake_json(run_dir)
    for _key in ("requester_chat_id", "requester_channel", "requester"):
        if not record.get(_key) and _existing_intake.get(_key):
            record[_key] = _existing_intake[_key]
    _stamp_requester(record)
    try:
        iw.migrate_intake(record)
        missing = iw.validate_intake_completeness(record)
        if missing:
            raise iw.IntakeIncompleteError(
                "intake incomplete: required fields missing: "
                + ", ".join(missing))
        iw.write_intake_file(run_dir, record)
    except (iw.UngroundedDeckTypeError, iw.RunModeVocabularyError,
            iw.IntakeIncompleteError, iw.SignatureIntakeError,
            iw.ContractMigrationError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    # PD-011 (main's cmd_complete): sign BEFORE the ledger is marked
    # complete; a --complete that cannot sign is BLOCKED (exit 5, no
    # reconstruction transcript) instead of failing soft unsigned.
    envelope, warning = _finalize_transcript_envelope(run_dir)
    if envelope is None:
        _signer, searched = _import_skill51_module("intake_trace_check")
        if _signer is None:
            error = ("The interview transcript could not be signed because "
                     "Skill 51 (51-signature-presentation/scripts/"
                     "intake_trace_check.py) was not found. The build door "
                     "will refuse this run. Install or update Skill 51, then "
                     "run --complete again.")
        else:
            error = ("The interview transcript could not be signed because no "
                     "interview turns were recorded for this run. Answer the "
                     "intake with --answer first, then run --complete again.")
        print(json.dumps({"status": "blocked", "error": error,
                          "searched": searched}, indent=2))
        return 5
    if warning:
        print(f"  WARN  {warning}", file=sys.stderr)
    try:
        iw.write_ledger(run_dir, record)
    except (iw.UngroundedDeckTypeError, iw.RunModeVocabularyError,
            iw.IntakeIncompleteError, iw.SignatureIntakeError,
            iw.ContractMigrationError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    try:
        iw.emit_configuration_pending_events(
            run_dir, record, str(record.get("intake_session_id") or ""))
    except Exception:  # noqa: BLE001 -- visibility only
        pass
    result = {
        "status": "complete",
        "deck_type": record.get("deck_type"),
        "creation_mode": record.get("creation_mode"),
        "presentation_type": record.get("presentation_type"),
        "intake_path": str(run_dir / "working" / "copy" / "intake.json"),
        "intake_transcript_signed": envelope is not None,
    }
    print(json.dumps(result, indent=2))
    return 0


def _new_cmd_question_set(args) -> int:
    schema = load_question_schema()
    questions = _rows_sorted(schema)
    output = {
        "schema_version": schema.get("version", "unknown"),
        "question_set": schema.get("question_set"),
        "description": schema.get("description", ""),
        "total_questions": len(questions),
        "questions": questions,
    }
    print(json.dumps(output, indent=2))
    return 0


def cmd_next(args) -> int:
    """Return exactly ONE question -- the next unanswered one."""
    return _new_cmd_next(args)
    run_dir = args.run_dir.expanduser().resolve()
    schema = load_question_schema()
    questions = get_questions(schema)
    ledger = read_intake_ledger(run_dir)
    entries = ledger.get("entries", {})
    # BUGFIX (fresh-process --next after presentation_type is answered): entries
    # are nested ledger records ({"value": ..., "validated": ..., ...}), never
    # bare strings. Flatten through the SAME tolerant accessor cmd_answer already
    # uses to build its post-answer `answers` dict (below, and in cmd_complete's
    # val extraction) -- reusing it here rather than adding a fourth way to read
    # the same field. Feeding the raw nested entries dict straight into
    # derive_legacy_fields() (or into should_ask()'s conditional_on/ask_if
    # comparisons via _first_unanswered) crashed cmd_next with a ValueError on
    # every bare --next call once presentation_type had been recorded.
    answers = _answer_view(entries)

    # FIX 30: pitchless sessions skip rows 11-15 with documented defaults.
    if apply_pitchless_skips(entries, schema, answers):
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
        answers = _answer_view(entries)

    # PD-013: a QUICK interview records the bank's own defaults instead of
    # asking them. The client sees the whole list once, in the review turn.
    if apply_quick_defaults(entries, schema, answers):
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
        answers = _answer_view(entries)

    # PRES-056: locked plan-tier reuse. The resource_plan turn is asked ONLY
    # while the probe leaves a pending plan question; when every provider is
    # locked the turn resolves from the lock and is never asked -- a locked
    # valid preference never triggers an extra plan prompt. Consulted here
    # (not copied): the lock IS the reuse proof.
    preferences = load_preferences()
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import resource_profile as _rp_next  # type: ignore
        _prof_next = _rp_next.load_profile()
        _locked_next = (isinstance(_prof_next, dict)
                        and bool((_prof_next.get("providers") or {}))
                        and not _rp_next.pending_questions(profile=_prof_next))
    except Exception:
        _locked_next = False
    # FIX 61.2: locked clients skip resource_plan -- UNLESS the mode/model
    # picks were never answered. Then ask the models and mode part anyway.
    _mode_fields_answered = any(
        (entries.get(k) or {}).get("value")
        for k in ("RUN_MODE", "DEEPSEEK_VARIANT", "OPENROUTER_MODEL")
    )
    # FIX 62: also ask if Ollama Cloud is in use and plan_tier is empty.
    # The client must pick $20/month or $100/month (3 vs 8 at once).
    _ollama_needs_plan = False
    try:
        _providers = (_prof_next.get("providers") or {}) if isinstance(_prof_next, dict) else {}
        _ollama = _providers.get("ollama-cloud") or {}
        if _ollama:
            _tier = _ollama.get("plan_tier")
            if not _tier:
                _ollama_needs_plan = True
    except Exception:
        pass
    _can_skip = _mode_fields_answered and not _ollama_needs_plan
    if (schema.get("conversation_contract") or {}).get("one_question_per_message"):
        _can_skip = not _ollama_needs_plan  # mode/model choices now have their own questions
    if _locked_next and "resource_plan" not in entries and _can_skip:
        now_iso = datetime.now(timezone.utc).isoformat()
        entries["resource_plan"] = {
            "value": "locked (ask-once)", "validated": True,
            "source": "plan-lock", "answered_at": now_iso,
            "normalized": "locked (ask-once)",
            "answer": "locked (ask-once)"}
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
        answers = _answer_view(entries)

    # If presentation_type is answered, auto-derive legacy fields.
    # FIX 30 fail-soft: a merged deck_type_source turn may store raw prose
    # that matches no legal type; --next must still surface the next question
    # (the interviewer re-prompts), while cmd_complete keeps the loud gate.
    ptype = answers.get("presentation_type")
    if ptype in LEGAL_PRESENTATION_TYPES:
        try:
            sig_src = answers.get("signature_source")
            derived = derive_legacy_fields(ptype, signature_source=sig_src)
            intake = read_intake_json(run_dir)
            intake.update(derived)
            intake["presentation_type"] = ptype
            write_intake_json(run_dir, intake)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1

    # PRES-056 progressive ask: deliverable conditioning + preference
    # reuse narrow the sequence; canonical _first_unanswered stays the
    # fallback so an unparsable progressive signal can never strand the
    # interview. The progressive snapshot is autosaved per company /
    # presentation run dir (TODO step 2: continuity after token renewal
    # reads the ledger; this snapshot is the progress meter).
    next_q = _first_unanswered_progressive(questions, answers, preferences)
    if next_q is None:
        next_q = _first_unanswered_residual(questions, answers)
    if next_q is None:
        # PD-013: a QUICK interview ends with ONE review turn listing every
        # assumed default, so the client can accept the lot or change one.
        review = _core_defaults_review(entries, schema, answers)
        if review is not None:
            return _emit_question(review, answers)
        print(json.dumps({"status": "complete",
                          "message": "All questions answered. Run --complete to "
                                     "finalize."}))
        return 0

    snap = read_autosave(run_dir)
    asked_order = snap.get("asked_order") or []
    if next_q["id"] not in asked_order:
        asked_order.append(next_q["id"])
    autosave_state(run_dir, answers, asked_order, preferences)
    extra = None
    if _stage_of(next_q) == 2:
        _s1 = [q["id"] for q in questions if _stage_of(q) == 1]
        if all(k in answers for k in ("presentation_type", "goal",
                                      "cta_action", "deadline")):
            extra = {"stage": 2,
                     "stage_note": "refinement: conditioned on your selected "
                                   "deliverables and missing stage inputs"}
    return _emit_question(next_q, answers, extra=extra)


# ---------------------------------------------------------------------------
# FIX 30 -- merged-turn derive logic.
# One numbered conversational turn may return several legacy subfields.
# derive_structured_answer() splits a free-text turn answer into
# {legacy_key: value} covering every subfield of the turn row (captured,
# derived, or the documented default/skip value -- never null), per the
# bank's "subfields" annotations. This parser remains for legacy imports;
# active questions pass one captured field plus deterministic derivations.
#
# Parsing contract (mirrored in the bank prompts): unlabelled prose routes
# to the row's FIRST subfield in full (never dropped); lines of the form
# "<legacy id or storeOn>: value" fill named subfields exactly once, in
# declaration order. A subfield captured explicitly is kept even if its
# conditional_on is unmet (client words are never discarded); an UNCAPTURED
# subfield with an unmet condition records its documented default/derived/
# none_value, and only a fully undocumentable skip leaves the marker entry.
# ---------------------------------------------------------------------------
_INT_RE = re.compile(r"(\d+)")
_WPM_RE = re.compile(r"(\d{2,4})\s*w(?:ords)?[\s-]*p(?:m|er\s?min)", re.I)
_MIN_RE = re.compile(r"(\d{1,3})\s*(?:minutes|minute|mins|m)\b", re.I)
_H_RE = re.compile(r"(\d{1,2})\s*(?:hours|hour|hrs|hr)\b", re.I)
_SLIDES_RE = re.compile(r"(\d{1,4})\s*slides?\b", re.I)

def derive_target_talk_minutes(duration_min: Any) -> Optional[int]:
    """Turn-7 (duration_and_slide_count) -> flat intake root
    target_talk_minutes. build_deck._chk_intake requires a positive NUMBER
    here; nothing wrote it before FIX 30 because the pre-v1.8 bank never
    asked duration in QUICK mode. Returns None when there is no usable
    duration so the caller can fall back to the documented default."""
    try:
        d = int(float(str(duration_min).strip()))
    except (TypeError, ValueError):
        return None
    return d if 5 <= d <= 600 else None

def derive_slide_count_from_duration(duration_min: Any) -> Optional[int]:
    """Blank slide count is DERIVED, not null: ~0.8 slides per talk minute
    (the engine's enforced SLIDES_PER_MINUTE floor is 1.3; 0.8 is the
    conservative planning target well clear of it)."""
    try:
        d = int(float(str(duration_min).strip()))
    except (TypeError, ValueError):
        return None
    if not (1 <= d <= 600):
        return None
    return max(1, int(round(d * 0.8)))

def pitchless_session(derived: Dict[str, Any]) -> bool:
    """Only the explicit, typed pitch decision can suppress commercial turns.

    Free text such as ``"without a pitch"`` is not a durable intake decision:
    it may describe one section while the owner still selected an offer, or
    vice versa. ``pitch_included`` is written as a real bool by cmd_answer;
    missing or non-bool values intentionally do not skip anything.
    """
    return derived.get("pitch_included") is False


def _explicit_pitch_value(text: str) -> Optional[bool]:
    """Parse the one owner-selected pitch decision without inferring it."""
    normalized = (text or "").strip().lower()
    if normalized in ("true", "yes"):
        return True
    if normalized in ("false", "no"):
        return False
    return None

def _answer_view(entries: Dict[str, Any]) -> Dict[str, Any]:
    """Flatten ledger entries to a {key: value} answers view. Structured
    parent entries (value is a dict of subfields) additionally merge their
    subfields so conditional_on/ask_if checks against legacy ids keep
    working."""
    answers: Dict[str, Any] = {}
    for k, v in entries.items():
        if k.startswith("_"):
            continue
        val = v.get("value") if isinstance(v, dict) else v
        answers[k] = val
        if isinstance(val, dict):
            for sk, sv in val.items():
                answers.setdefault(sk, sv)
    return answers

def _enum_match(text: str, allowed: List[str]) -> Optional[str]:
    lowered = (text or "").strip().lower()
    for v in allowed:
        if str(v).lower() == lowered:
            return v
    for v in allowed:
        toks = str(v).replace("_", " ").lower().split()
        if toks and all(t in lowered for t in toks):
            return v
    return None

def _yes_or_no(text: str) -> Optional[str]:
    lowered = (text or "").strip().lower()
    if re.match(r"^(true|y|yes|ya|yeah|yep|sure|do\b|want\b|need\b|please\b|add\b|include\b|build\b|keep\b|upload\b|with\b)", lowered):
        return "yes"
    if re.match(r"^(false|n|no|nope|none|without|skip\b|decline\b|don'?t|dont\b|negative)", lowered):
        return "no"
    return None

_PACE_WPM = {"standard": 140, "teaching": 130, "high-energy": 155,
             "default": 140, "medium": 150, "fast": 160}


def _pace_wpm(value: Any) -> int:
    """Words a minute for one speaking-pace answer (PD-023).

    The bank asks standard / teaching / high-energy; the pre-PD-023 words
    stay accepted. Blank or unknown reads as the one default, 140.
    """
    pace = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    return _PACE_WPM.get(pace, _PACE_WPM["standard"])

def _truthy_value(cval: Any) -> bool:
    if isinstance(cval, bool):
        return cval
    if cval is None:
        return False
    return str(cval).strip().lower() not in ("", "no", "false", "none", "0")

def _condition_met(cond: Dict[str, Any], answers: Dict[str, Any]) -> bool:
    if "any" in cond:
        # One of several conditions is enough ({any: [cond, ...]}, the
        # material box): every conditional_on reader reads this shape alike.
        return any(_condition_met(c, answers) for c in cond.get("any") or [])
    cid = cond.get("id", "")
    cval = answers.get(cid)
    if "equals" in cond:
        return str(cval if cval is not None else "") == str(cond["equals"])
    if "in" in cond:
        return cval in cond.get("in", [])
    if "truthy" in cond:
        return _truthy_value(cval)
    return True

# "<label>: value" anywhere in the answer. Left boundary: start or
# sentence-ish punctuation/whitespace; the key must name a subfield of the
# CURRENT row (checked in the caller) so arbitrary colons in prose survive.
_SUBFIELD_LABEL_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s.,;:!?]))([A-Za-z][A-Za-z0-9_ ]{0,40}?)\s*[=:]\s*")

def _claim_labels(qdef: Dict[str, Any], raw: str):
    """Scan one merged-turn answer for "<legacy id or storeOn>: value" labels
    (anywhere in the text, not only at line starts -- clients type them
    inline). Each subfield claims its label exactly once, first occurrence
    wins; a label's value runs to the next CLAIMED label's start. Returns
    (values_by_key, prose_head) where prose_head is the text before the first
    claimed label (or the whole answer when nothing is claimed)."""
    sub = qdef.get("subfields") or {}
    variants: Dict[str, str] = {}
    for k in sub:
        variants[k.lower()] = k
        variants[str(sub[k].get("storeOn", "")).lower()] = k
        # A subfield may declare the extra labels clients actually type for it
        # ("workhorse" for workhorse_model, "qc"/"judge" for qc_model). The
        # label vocabulary stays in the question bank -- the parser reads it,
        # it never hardcodes a field's synonyms. Spaces fold to underscores to
        # match the lookup below ("thinking mode" -> "thinking_mode").
        for label in (sub[k].get("labels") or []):
            token = str(label).strip().lower().replace(" ", "_")
            if token and token not in variants:
                variants[token] = k
    claims: List[List[int]] = []  # [key, value_start, match_start]
    seen: set = set()
    for m in _SUBFIELD_LABEL_RE.finditer(raw or ""):
        key = variants.get(m.group(1).strip().lower().replace(" ", "_"))
        if key is None or key in seen:
            continue
        seen.add(key)
        claims.append([key, m.end(), m.start()])
    values: Dict[str, str] = {}
    for i, item in enumerate(claims):
        end = claims[i + 1][2] if i + 1 < len(claims) else len(raw or "")
        values[item[0]] = (raw or "")[item[1]:end].strip()
    head = (raw or "")[:claims[0][2]].strip() if claims else (raw or "").strip()
    return values, head

def labeled_subfield_values(qdef: Dict[str, Any], text: str) -> Dict[str, str]:
    """Just the labeled {key: value} map of a merged-turn answer."""
    return _claim_labels(qdef, text)[0]

def derive_structured_answer(qdef: Dict[str, Any], text: str,
                             prior: Dict[str, Any]) -> Dict[str, Any]:
    """Split one merged-turn answer into {legacy_key: value}.

    Every declared subfield gets a value unless it is a conditionally-
    inapplicable field with NO documented default/derived/none value --
    those return as a SKIP marker instead (the caller writes a skipped
    entry, never a null answer)."""
    sub = qdef.get("subfields") or {}
    raw = (text or "").strip()
    keys = list(sub.keys())
    labeled, prose_head = _claim_labels(qdef, raw)
    captured: Dict[str, str] = {k: v for k, v in labeled.items() if v != ""}

    merged = dict(prior)
    merged.update(captured)

    # Unlabeled prose routes to the FIRST subfield in declaration order that
    # is neither already claimed nor blocked by an unmet conditional_on (the
    # audience row must not hand its head prose to a skipped recipient_name).
    first = keys[0] if keys else None
    if prose_head and first:
        target = None
        for k in keys:
            if k in captured:
                continue
            cond = (sub[k] or {}).get("conditional_on")
            if cond and not _condition_met(cond, merged):
                continue
            target = k
            break
        if target is None:
            target = first if first not in captured else None
        if target is not None:
            captured[target] = prose_head or raw
            merged[target] = captured[target]
    out: Dict[str, Any] = {}
    skipped: List[str] = []

    def _skip_or_default(k: str, ann: Dict[str, Any]) -> None:
        if "default" in ann:
            out[k] = ann["default"]
        elif ann.get("no_note"):
            out[k] = "no note."
        elif "none_value" in ann:
            out[k] = ann["none_value"]
        elif "conservative_value" in ann:
            out[k] = ann["conservative_value"]
        elif "derived" in ann or k == "target_wpm":
            pass  # handled by the per-field derivations below
        else:
            skipped.append(k)

    for k in keys:
        ann = sub[k]
        cond = ann.get("conditional_on")
        val = captured.get(k)
        if val is None and cond and not _condition_met(cond, merged):
            _skip_or_default(k, ann)
            if k not in out:
                continue
            merged[k] = out[k]
            continue
        if val is None:
            if "default" in ann:
                val = str(ann["default"])
            elif k == "target_wpm" or "derived" in ann:
                val = ""
            else:
                _skip_or_default(k, ann)
                if k in out:
                    merged[k] = out[k]
                continue
        # typed coercions
        if ann.get("boolish"):
            b = _yes_or_no(val)
            out[k] = b if b is not None else (val.strip() or str(ann.get("default", "yes")))
            merged[k] = out[k]
            continue
        if ann.get("enum"):
            e = _enum_match(val, ann["enum"])
            if e is None:
                e = (ann.get("aliases") or {}).get(str(val).strip().lower())
            out[k] = e if e is not None else val.strip()
            merged[k] = out[k]
            continue
        if ann.get("kind") == "boolean":
            b = _yes_or_no(val)
            if b == "yes":
                out[k] = True
            elif b == "no":
                out[k] = False
            elif val.strip().lower() in ("free", "open", "access is free"):
                out[k] = True
            elif isinstance(ann.get("default"), bool):
                out[k] = ann["default"]
            else:
                out[k] = bool(val.strip())
            merged[k] = out[k]
            continue
        if ann.get("kind") == "integer" or k in ("duration_min", "target_wpm", "vip_spots"):
            nums = [int(x) for x in _INT_RE.findall(val)]
            if k == "target_wpm":
                wp = _WPM_RE.search(val)
                cand = [n for n in ([int(wp.group(1))] if wp else []) + nums if 60 <= n <= 400]
                if cand:
                    out[k] = cand[0]
                else:
                    pace = str(merged.get("speech_speed_preference") or "default").lower()
                    out[k] = _pace_wpm(pace)
                merged[k] = out[k]
                continue
            if k == "duration_min":
                mins = list(nums)
                hm = _H_RE.search(val)
                if hm:
                    mins.insert(0, int(hm.group(1)) * 60)
                mm = _MIN_RE.search(val)
                if mm:
                    mins.insert(0, int(mm.group(1)))
                cand = [n for n in mins if 1 <= n <= 600]
                out[k] = cand[0] if cand else int(ann.get("default", 30))
                merged[k] = out[k]
                continue
            out[k] = nums[0] if nums else ann.get("default", 0)
            merged[k] = out[k]
            continue
        out[k] = val.strip()
        merged[k] = out[k]

    # ---- documented per-turn derivations (spec FIX 30) ----
    if "slide_count" in sub and "slide_count" not in captured:
        sm = _SLIDES_RE.search(captured.get(first or "", ""))
        if sm:
            out["slide_count"] = sm.group(1) + " (client-stated)"
        else:
            sc = derive_slide_count_from_duration(out.get("duration_min"))
            out["slide_count"] = str(sc) if sc is not None else "duration math decides"
        merged["slide_count"] = out["slide_count"]
    if "access_free" in sub and "access_free" not in captured:
        ev = str(out.get("event_price") or "").strip().lower()
        if any(t in ev for t in ("free", "no cost", "no charge")) or ev in ("", "none"):
            out["access_free"] = True
        elif "$" in ev or re.search(r"\d", ev):
            out["access_free"] = False
        else:
            out["access_free"] = _yes_or_no(ev) == "no"
        merged["access_free"] = out["access_free"]
    if "target_wpm" in sub and "target_wpm" not in captured:
        pace = str(out.get("speech_speed_preference") or merged.get("speech_speed_preference") or "default").lower()
        out["target_wpm"] = _pace_wpm(pace)
        merged["target_wpm"] = out["target_wpm"]
    if "deliverable_set" in sub and "deliverable_set" not in captured:
        parts = ["deck"]
        if str(out.get("want_teleprompter", "yes")).lower().startswith("y"):
            parts.append("teleprompter")
        if str(out.get("want_speech_script", "yes")).lower().startswith("y"):
            parts.append("speech script")
        if str(out.get("want_audio_deliverable", "yes")).lower().startswith("y"):
            parts.append("audio deliverable")
        out["deliverable_set"] = ", ".join(parts) if len(parts) > 1 else "deck-only"
        merged["deliverable_set"] = out["deliverable_set"]
    result = dict(out)
    if skipped:
        result["__skipped__"] = skipped
    return result

# ---- FIX 30 wiring helpers ----
def validate_labeled_enums(qdef: Dict[str, Any], text: str) -> Optional[str]:
    """An explicitly labeled answer for an enum subfield must resolve to one of
    the enum values (exact or keyword-containment) BEFORE anything is written;
    prose routed to the first subfield is matched leniently by the engine.

    A subfield may ALSO declare `refuse_values` + `refuse_message`: a
    vocabulary that belongs to a DIFFERENT axis and must never be quietly
    accepted here. It is checked FIRST, and answered with the subfield's own
    message, so the client is told which two axes they crossed instead of a
    bare "invalid value". This is the mirror image of the canonical entry's
    --intake-depth guard (that flag refuses the run-mode words; run_mode
    refuses the interview-depth words) -- the two axes are never
    interchangeable in either direction. The vocabulary lives in the question
    bank, exactly like the label vocabulary: this parser never hardcodes a
    field's words."""
    values = labeled_subfield_values(qdef, text)
    for k, ann in (qdef.get("subfields") or {}).items():
        if k not in values:
            continue
        val = values[k]
        refused = [str(v).strip().lower()
                   for v in (ann.get("refuse_values") or []) if str(v).strip()]
        if refused:
            cleaned = str(val).strip().strip(";,.").strip().lower()
            # Whole-word, so "quick" is caught inside "quick please" but never
            # inside an unrelated word. re.escape keeps hyphens ("in-depth")
            # literal.
            if any(re.search(rf"(?<![\w-]){re.escape(tok)}(?![\w-])", cleaned)
                   for tok in refused):
                msg = ann.get("refuse_message") or (
                    f"Value {val!r} for {k} belongs to a different axis and is "
                    f"refused here.")
                return str(msg).replace("{value}", repr(str(val).strip()))
        allowed = ann.get("enum")
        if not allowed:
            continue
        if _enum_match(val, allowed) is None:
            # PD-023: a subfield may declare `aliases` (old client word ->
            # the bank's word). The vocabulary stays in the question bank;
            # this parser never hardcodes it.
            alias = (ann.get("aliases") or {}).get(str(val).strip().lower())
            if alias is None or _enum_match(alias, allowed) is None:
                return (f"Invalid value {val!r} for {k}. Allowed: {allowed}")
    return None

def _skip_default_value(ann: Dict[str, Any]) -> Any:
    if "default" in ann:
        return ann["default"]
    if ann.get("no_note"):
        return "no note."
    if "none_value" in ann:
        return ann["none_value"]
    if "conservative_value" in ann:
        return ann["conservative_value"]
    return ""

def apply_pitchless_skips(entries: Dict[str, Any],
                          schema: Dict[str, Any],
                          answers: Dict[str, Any]) -> bool:
    """FIX 30 / spec rows 11-15: a session with no pitch skips the five group-2
    turns. A skip writes each subfield's documented default/none value with a
    skipped marker -- never null. Returns True when entries changed."""
    if not pitchless_session(answers):
        return False
    now = datetime.now(timezone.utc).isoformat()
    store_target = schema.get("storeTarget") or {}
    changed = False
    for q in schema.get("questions", []):
        if not q.get("pitchless_skip") or q["id"] in entries:
            continue
        vals: Dict[str, Any] = {}
        for k, ann in (q.get("subfields") or {}).items():
            v = _skip_default_value(ann)
            vals[k] = v
            rec = {"value": v, "validated": False, "skipped": True,
                   "skip_reason": "pitchless session: rows 11-15 not applicable",
                   "source": "deck-intake-driver", "answered_at": now,
                   "normalized": v, "answer": str(v)}
            entries[k] = rec
            so = str(ann.get("storeOn") or "")
            if so in store_target and so != k:
                entries[so] = rec
        entries[q["id"]] = {"value": vals, "validated": False, "skipped": True,
                            "skip_reason": "pitchless session: rows 11-15 not applicable",
                            "source": "deck-intake-driver", "answered_at": now,
                            "normalized": vals, "answer": "skipped (pitchless)"}
        changed = True
    return changed

# ---------------------------------------------------------------------------
# CLIENT MODEL PLAN -- the intake half of the "nothing is forced" contract
# ---------------------------------------------------------------------------
#: subfield id -> (model-plan slot, ledger key). The ledger keys are written
#: EXPLICITLY here rather than through schema["storeTarget"]: storeTarget
#: entries flow into working/copy/intake.json (the run directory, which ships
#: in the client package), and a client's model plan belongs in the
#: secrets-adjacent profile store, not in the run directory.
_MODEL_PLAN_SUBFIELDS = (
    ("workhorse_model", "workhorse", "WORKHORSE_MODEL"),
    ("reasoning_model", "reasoning", "REASONING_MODEL"),
    ("qc_model", "judge", "QC_MODEL"),
)
_THINKING_SUBFIELD = ("thinking_mode", "THINKING_MODE")

# ---------------------------------------------------------------------------
# PD-013 -- QUICK interview: record the bank's own defaults instead of asking
# ---------------------------------------------------------------------------
_QUESTION_SEQUENCE = None

def _question_sequence():
    """The bank-wide projection + depth rules, imported once."""
    global _QUESTION_SEQUENCE
    if _QUESTION_SEQUENCE is None:
        if str(INTAKE_DIR) not in sys.path:
            sys.path.insert(0, str(INTAKE_DIR))
        import question_sequence as _qs  # noqa: PLC0415 -- lazy by design
        _QUESTION_SEQUENCE = _qs
    return _QUESTION_SEQUENCE

def _quick_skip(question: Dict[str, Any],
                answers: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Depth gate: (skip?, reason) for one question. IN-DEPTH never skips."""
    return _question_sequence().quick_skip(question, answers)

def apply_quick_defaults(entries: Dict[str, Any],
                         schema: Dict[str, Any],
                         answers: Dict[str, Any]) -> bool:
    """Record every QUICK field the bank already answers as a default.

    Each record carries ``source: "default"`` and ``defaulted: True`` so the
    review turn can list it and PD-004b's proof can find it. Nothing is
    recorded for a field whose conditional branch is not met. Returns True
    when entries changed.
    """
    qs = _question_sequence()
    if not qs.is_quick(answers):
        return False
    now = datetime.now(timezone.utc).isoformat()
    store_target = schema.get("storeTarget") or {}
    changed = False
    for q in get_questions(schema):
        qid = q["id"]
        store_on = q.get("storeOn", qid)
        if store_on in entries or qid in entries:
            continue
        if not qs.defaulted_in_quick(q, answers):
            continue
        ask, _reason = should_ask(q, answers)
        if not ask:
            continue
        value = q.get("default")
        rec = {"value": value, "validated": False, "defaulted": True,
               "source": "default", "answered_at": now,
               "normalized": value, "answer": str(value)}
        entries[qid] = rec
        if store_on != qid:
            entries[store_on] = rec
        if store_target.get(qid) and store_target[qid] != store_on:
            entries[store_target[qid]] = rec
        changed = True
    return changed

def quick_defaults_review(entries: Dict[str, Any],
                          schema: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The one review turn that ends a QUICK interview: every default listed.

    Returns the question definition (never None when at least one field was
    defaulted) or None when there is nothing to review.
    """
    labels: Dict[str, str] = {}
    orders: Dict[str, Any] = {}
    for q in get_questions(schema):
        rec = entries.get(q["id"])
        if not isinstance(rec, dict) or not rec.get("defaulted"):
            continue
        label = (q.get("prompt") or q["id"]).strip().rstrip("?").strip()
        labels[q["id"]] = f"{label}: {rec.get('value')}"
        orders[q["id"]] = q.get("order", 999)
    if not labels:
        return None
    body = "; ".join(labels[k] for k in sorted(labels, key=orders.__getitem__))
    return {
        "id": _question_sequence().DEFAULTS_REVIEW_ID,
        "order": 99,
        "kind": "text",
        "required": False,
        "block_gate": False,
        "prompt": ("Here is what I assumed so you did not have to answer: "
                   f"{body}. Reply \"good\" to accept, or tell me what to change."),
        "reviewed_fields": list(labels),
    }

#: Replies that accept the whole defaults list unchanged.
_DEFAULT_ACCEPT_WORDS = frozenset({
    "good", "ok", "okay", "yes", "y", "accept", "accepted", "looks good",
    "all good", "fine", "correct", "sounds good", "perfect",
})

def _default_accepts(text: str) -> bool:
    return (text or "").strip().strip(".!").strip().lower() in _DEFAULT_ACCEPT_WORDS

def _core_defaults_review(entries: Dict[str, Any],
                          schema: Dict[str, Any],
                          answers: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The QUICK review turn, or None when it is not this interview's turn."""
    qs = _question_sequence()
    if not qs.is_quick(answers) or qs.DEFAULTS_REVIEW_ID in answers:
        return None
    return quick_defaults_review(entries, schema)

def _answer_defaults_review(args, run_dir: Path) -> int:
    """Record the client's verdict on the QUICK defaults list.

    "good" (and the other plain acceptances) stamps ``default_accepted_msg_id``
    -- the owner message id PD-004b's proof reads -- on EVERY defaulted entry.
    Anything else is recorded as a change request and the review turn comes
    back, so the agent applies the change with a normal --answer and re-asks.
    A crafted acceptance is a forged approval, so an acceptance without
    --owner-msg-id is refused.

    PD-004c compat: an acceptance carried on the signed operator-contract
    path (``--operator-contract``) stamps the receipt digest instead. The
    receipt must still hash to the stored ``contract_sha256`` at ``--complete``
    (PD-004b / PD-107), so tampering with the receipt still refuses. A bare
    acceptance with neither ``--owner-msg-id`` nor ``--operator-contract`` is
    still refused -- no approval is manufactured.
    """
    schema = load_question_schema()
    ledger = read_intake_ledger(run_dir)
    entries = ledger.get("entries", {})
    answers = _answer_view(entries)
    qid = _question_sequence().DEFAULTS_REVIEW_ID
    text = (args.text or "").strip()
    now_iso = datetime.now(timezone.utc).isoformat()

    if not _default_accepts(text):
        entries[qid] = {"value": text, "validated": False, "source":
                        "deck-intake-driver", "answered_at": now_iso,
                        "accepted": False,
                        "note": "client asked for a change; apply it with --answer"}
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
        review = quick_defaults_review(entries, schema)
        if review is None:
            print(json.dumps({"error": "no defaulted fields to review"}))
            return 1
        return _emit_question(review, answers)

    msg_id = str(getattr(args, "owner_msg_id", None) or "").strip()
    operator_contract = bool(getattr(args, "operator_contract", False))
    if operator_contract and msg_id:
        print(json.dumps({"error": "--operator-contract replaces "
                                   "--owner-msg-id; give one, not both"}))
        return 1
    contract_stamp: Optional[Dict[str, Any]] = None
    verified_contract: Optional[Dict[str, Any]] = None
    if operator_contract:
        # AUTH004: a nonempty receipt_hmac alone is a bypass. Require the real
        # HMAC over canonical(contract) before any default is stamped.
        verified, verified_contract, digest_or_reason = _verify_operator_contract(run_dir)
        if not verified:
            print(json.dumps({"error": "--operator-contract needs a signed "
                                       "working/interview/operator_contract.json: "
                                       + str(digest_or_reason)}))
            return 1
        digest = digest_or_reason
        contract_stamp = {"source": "operator-contract", "contract_sha256": digest}
        # A contract signature alone does not prove the client accepted the
        # defaults. The defaults class requires the contract to carry an
        # explicit default_acceptance naming a real inbound message; a valid
        # signatue without it must not manufacture an approval (AUTH004).
        # A complete contract that records no defaults never reaches this
        # review turn (PD-107 complete fixture), so this gate only fires
        # where defaults actually exist.
        has_defaults = any(isinstance(r, dict) and r.get("defaulted")
                           for r in entries.values())
        if has_defaults:
            acceptance = verified_contract.get("default_acceptance") \
                if isinstance(verified_contract, dict) else None
            if not isinstance(acceptance, dict):
                print(json.dumps({"error": "--operator-contract on the defaults "
                                           "review requires the signed contract to "
                                           "carry default_acceptance (msg_id/chat_id/"
                                           "text); a contract signature alone does "
                                           "not prove the client accepted the "
                                           "defaults"}))
                return 1
            # The named acceptance must already be the client's inbound
            # evidence in this run. The driver reads it; it never writes it.
            acc_id = str(acceptance.get("msg_id") or "").strip()
            acc_chat = str(acceptance.get("chat_id") or "").strip()
            acc_text = " ".join(str(acceptance.get("text") or "").split()).casefold()
            inbound = run_dir / "working" / "interview" / "inbound_messages.jsonl"
            matched = False
            try:
                lines = inbound.read_text(encoding="utf-8").splitlines()
            except OSError:
                lines = []
            for line in lines:
                try:
                    row = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not isinstance(row, dict):
                    continue
                if str(row.get("msg_id") or "").strip() != acc_id:
                    continue
                if str(row.get("chat_id") or "").strip() != acc_chat:
                    break
                if " ".join(str(row.get("text") or "").split()).casefold() != acc_text:
                    break
                matched = True
                break
            if not matched:
                print(json.dumps({"error": "--operator-contract default_acceptance "
                                           "is not present in this run's inbound "
                                           "evidence; refusing to synthesize a "
                                           "client approval"}))
                return 1
    if not msg_id and not operator_contract:
        print(json.dumps({
            "error": "accepting the defaults requires --owner-msg-id (the "
                     "client's message id) or --operator-contract on the "
                     "signed operator-contract path; an acceptance with no "
                     "owner message id is a forged approval"}))
        return 1

    stamped = 0
    seen_ids = set()
    for rec in entries.values():
        if isinstance(rec, dict) and rec.get("defaulted") and id(rec) not in seen_ids:
            seen_ids.add(id(rec))
            if contract_stamp is not None:
                rec.update({"defaulted": True, **contract_stamp})
            else:
                rec["default_accepted_msg_id"] = msg_id
            stamped += 1
    view_stamp: Dict[str, Any] = (dict(contract_stamp) if contract_stamp is not None
                                  else {"owner_msg_id": msg_id})
    entries[qid] = {"value": text, "validated": True, "source":
                    "deck-intake-driver", "answered_at": now_iso,
                    "accepted": True, **view_stamp,
                    "normalized": text, "answer": text}
    ledger["entries"] = entries
    write_intake_ledger(run_dir, ledger)
    print(json.dumps({"status": "complete",
                      "message": "Defaults accepted. Run --complete to finalize.",
                      "defaults_accepted": stamped,
                      "default_accepted_msg_id": msg_id}))
    return 0


def _import_resource_profile():
    """Import presentation_job.resource_profile beside this driver.

    Fail-soft by design: an intake box that carries the driver but not the
    engine package must still take the interview. Absence is announced LOUDLY
    on stderr and the answer is still recorded in the ledger -- it is never
    swallowed, and it is never reported as a successfully recorded plan."""
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import resource_profile as _rp  # noqa: PLC0415
        return _rp
    except Exception as exc:  # noqa: BLE001 -- a partial deploy must not kill intake
        print(f"  WARN  [MODEL-PLAN] presentation_job.resource_profile is not "
              f"importable from {SCRIPTS_DIR} ({exc.__class__.__name__}: {exc}) "
              f"-- the client's model choice was recorded in the intake ledger "
              f"but NOT persisted to the resource profile, so routing will use "
              f"the department defaults. Fix the deploy, then re-answer "
              f"resource_plan.", file=sys.stderr)
        return None


def _import_route_honesty():
    """Import presentation_job.route_honesty beside this driver.

    Fail-soft on the same terms as _import_resource_profile(): a box that
    carries the driver but not the engine package must still take the
    interview. Absence is announced LOUDLY on stderr -- never swallowed.
    The honesty block is presentation and record, never a gate: losing it
    must never lose the client's answers."""
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import route_honesty as _rh  # noqa: PLC0415
        return _rh
    except Exception as exc:  # noqa: BLE001 -- a partial deploy must not kill intake
        print(f"  WARN  [ROUTE-HONESTY] presentation_job.route_honesty is not "
              f"importable from {SCRIPTS_DIR} ({exc.__class__.__name__}: {exc}) "
              f"-- the numeric honesty block for an Ollama route cannot be "
              f"presented or recorded on this box. Fix the deploy; the "
              f"interview itself proceeds.", file=sys.stderr)
        return None


def _route_honesty_pre_state():
    """The honesty block's pre-answer state for the resource_plan turn:
    whether it is owed, and the selection signature it is owed against,
    read BEFORE the plan-tier / model-plan recorders below mutate the
    profile. The decision recorder compares this against the selection in
    force after the answer -- that comparison IS the accept/decline
    verdict, so reading it after the recorders would erase the very
    change it exists to detect. Fail-soft: None means no offer was
    tracked for this answer and no decision will be recorded."""
    rh = _import_route_honesty()
    if rh is None or not rh.flag_enabled():
        return None
    try:
        rp = _import_resource_profile()
        prof = rp.load_profile() if rp is not None else {}
        return {"owed": rh.block_owed(prof),
                "signature": rh.selection_signature(prof)}
    except Exception:  # noqa: BLE001 -- presentation state never kills intake
        return None


def _record_route_honesty(pre_state, entries) -> None:
    """Record the client's route decision (FIX 18) after the resource_plan
    answer has been durably recorded by the plan-tier / model-plan
    recorders. Fail-soft with a loud WARN, deliberately unlike the
    recorders above: the decision record is VISIBILITY over an answer
    that already landed -- refusing the answer itself at this point
    would punish the client for a bookkeeping failure, and the profile
    write order (tier, then model plan, then this) means the answer is
    already on disk either way."""
    if not pre_state or not pre_state.get("owed"):
        return
    rh = _import_route_honesty()
    if rh is None:
        return
    try:
        answers = _answer_view(entries)
        slides = rh.coerce_deck_slides(
            answers.get("slide_count"), answers.get("SLIDE_COUNT"),
            answers.get("client_requested_slide_count"))
        rh.record_route_decision(pre_signature=pre_state.get("signature"),
                                 pre_owed=True, deck_slides=slides,
                                 source="intake")
    except Exception as exc:  # noqa: BLE001 -- visibility must never kill intake
        print(f"  WARN  [ROUTE-HONESTY] could not record the route decision "
              f"({exc.__class__.__name__}: {exc}) -- the client's plan "
              f"answer above IS recorded; only the honesty decision record "
              f"is missing, so the block may be shown once more.",
              file=sys.stderr)


def _import_model_freshness():
    """Import presentation_job.model_freshness beside this driver.

    Fail-soft on the same terms as _import_route_honesty(): a box that
    carries the driver but not the engine package must still take the
    interview. Absence is announced LOUDLY on stderr -- never swallowed.
    The freshness check is presentation and record, never a gate: losing
    it must never lose the client's answers."""
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import model_freshness as _mf  # noqa: PLC0415
        return _mf
    except Exception as exc:  # noqa: BLE001 -- a partial deploy must not kill intake
        print(f"  WARN  [MODEL-FRESHNESS] presentation_job.model_freshness "
              f"is not importable from {SCRIPTS_DIR} "
              f"({exc.__class__.__name__}: {exc}) -- the model freshness "
              f"check cannot run or be recorded on this box. Fix the "
              f"deploy; the interview itself proceeds.", file=sys.stderr)
        return None


#: The client's explicit freshness decision, carried as a labelled
#: segment of the resource_plan answer ("model_freshness: switch" /
#: "keep" / "defer"). It is parsed HERE, out of the raw answer text,
#: rather than derived from the plan the answer records: silence must
#: stay silence (the offer stays pending, which is a state, not a
#: decision), and only an explicit label is the client's act.
_FRESHNESS_DECISION_RE = re.compile(
    r"(?:model[ _-]?freshness|freshness)\s*(?:decision)?\s*[:=]\s*"
    r"(switch|keep|defer)\b", re.IGNORECASE)


def _freshness_decision_label(text: str) -> Optional[str]:
    match = _FRESHNESS_DECISION_RE.search(str(text or ""))
    return match.group(1).lower() if match else None


def _record_model_freshness(text: str) -> Optional[Dict[str, Any]]:
    """FIX 31 (B11 Hook A): the freshness beat of the resource_plan turn,
    run AFTER the model plan is recorded and immediately after the
    route-honesty decision -- the check is against the just-saved
    profile, never before it.

    (1) An explicit decision label in THIS answer settles the offer that
    was outstanding when the turn began (the most recent pending offer),
    through record_freshness_decision -- the single decision writer.
    (2) The check itself runs and is recorded at the intake surface; a
    successor found becomes a pending offer.

    Returns the block cmd_answer presents in THIS turn's response
    ({"offers", "decision", "text"}): the decision's own message when a
    decision was recorded (a refused switch tells the client, in plain
    terms, that the switch could not be applied and why), plus the text
    of a newly found offer. No decision label and no offer means None:
    the offer from an earlier detection stays pending, which the
    _emit_question seam re-presents at the next resource_plan turn.
    Fail-soft with a loud WARN, on _record_route_honesty's terms: the
    client's answer is already recorded above, and a freshness failure
    must never un-record it or block the interview."""
    mf = _import_model_freshness()
    if mf is None:
        return None
    try:
        if not mf.flag_enabled():
            return None
        decision = None
        outcome = _freshness_decision_label(text)
        if outcome:
            rp = _import_resource_profile()
            prof = rp.load_profile() if rp is not None else {}
            offers = mf.pending_offers(prof)
            if offers:
                decision = mf.record_freshness_decision(
                    offers[-1].get("check_id"), outcome)
        verdict = mf.intake_check()
        found = (verdict or {}).get("offers") or []
        if decision is None and not found:
            return None
        block: Dict[str, Any] = {"offers": found, "decision": decision,
                                 "text": ""}
        parts = []
        if decision is not None:
            parts.append(str(decision.get("message") or ""))
        if found:
            parts.append(str(found[0].get("text") or ""))
        block["text"] = "\n\n".join(p for p in parts if p)
        return block
    except Exception as exc:  # noqa: BLE001 -- visibility must never kill intake
        print(f"  WARN  [MODEL-FRESHNESS] could not run or record the "
              f"freshness check ({exc.__class__.__name__}: {exc}) -- the "
              f"client's plan answer above IS recorded; only the "
              f"freshness check is missing, so it will run again at the "
              f"next surface.", file=sys.stderr)
        return None


def _import_capacity():
    """Import presentation_job.capacity beside this driver.

    Fail-soft on the same terms as _import_resource_profile(): a box that
    carries the driver but not the engine package must still take the
    interview. Absence is announced LOUDLY on stderr -- never swallowed."""
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import capacity as _cap  # noqa: PLC0415
        return _cap
    except Exception as exc:  # noqa: BLE001 -- a partial deploy must not kill intake
        print(f"  WARN  [PLAN-TIER] presentation_job.capacity is not importable "
              f"from {SCRIPTS_DIR} ({exc.__class__.__name__}: {exc}) -- this "
              f"turn's PLAN TIER was recorded in the intake ledger but NOT "
              f"locked onto the resource profile, so the question will be "
              f"asked again and dispatch may PARK with AF-CAPACITY-UNMEASURED. "
              f"Fix the deploy, then re-answer resource_plan.", file=sys.stderr)
        return None


#: The turn id that is ALSO its own plan-tier subfield (FIX 30 folded question
#: 10 into it), and the ledger key that subfield stores on.
_PLAN_TIER_SUBFIELD = "resource_plan"

#: PRES-006 — the durable configuration_pending event. An intake turn whose
#: PLAN-TIER half went unstated (the client answered the model/mode subfields
#: but not the tier, or skipped the turn) is NOT a decline and NOT an answer:
#: it is configuration_pending. Before this event, the empty-tier return said
#: nothing, so the run later PARKed on AF-CAPACITY-UNMEASURED with no durable
#: record of why, no owner and no next action. The event is APPENDED to the
#: run dir's configuration_events.jsonl (never rewritten) and names the
#: missing field, the provider still owed an answer, the scoped resume link
#: and the next action. It never BLOCKS anything: independent already-
#: configured routes proceed, and the ask-once lock stays untouched (no lock
#: is written for a turn the client did not answer — that is exactly the
#: no-ask-once-lock rule this implements).
CONFIGURATION_PENDING_EVENT = "configuration_pending"
_CONFIG_EVENTS_RELPATH = Path("working") / "events" / "configuration_events.jsonl"


def _emit_configuration_pending(run_dir: Path, pending_providers: List[str],
                                missing_field: str, session_hint: str = "") -> List[dict]:
    """Append one configuration_pending event per still-owed provider.

    Read-only inputs, append-only output. Never raises into the intake flow:
    a failed event write is reported on stderr and the turn proceeds — the
    event is VISIBILITY, never a gate. The resume link is the client's own
    /s/<session> capability surface scoped to this interview (never an admin
    URL); without a base URL configured it is emitted relative for the
    poller/supervisor to render."""
    events: List[dict] = []
    if not pending_providers:
        return events
    base = (os.environ.get("PRESENTATION_INTAKE_BASE_URL") or "").rstrip("/")
    session_id = session_hint or ""
    resume = f"{base}/s/{session_id}" if base else f"/s/{session_id}"
    now_iso = datetime.now(timezone.utc).isoformat()
    for provider in pending_providers:
        events.append({
            "event": CONFIGURATION_PENDING_EVENT,
            "at": now_iso,
            "session_id": session_id,
            "run_dir": str(run_dir),
            "field": "resource_plan",
            "missing_field": missing_field,
            "provider": provider,
            "resume_url": resume,
            "next_action": (
                f"answer the resource-plan {missing_field} for {provider}; "
                "the run is NOT blocked — already configured routes proceed"),
            "state": CONFIGURATION_PENDING_EVENT,
            "owner": "presentation-intake",
            # FIX-PLAN Item 10: the park-class vocabulary owned by
            # presentation_job.auto_resume. This wait is a CLIENT-ACTION
            # park: the missing resource-plan answer is owed by the client,
            # it never auto-resumes, and the run waits on the client. The
            # "owner" field above names the emitting subsystem and is kept
            # for existing readers; "waiting_on" names the actor who must
            # act, which is what Item 33b's conversational layer keys on.
            "park_class": "client_action",
            "waiting_on": "client",
            "source": "deck-intake-driver",
        })
    try:
        out = run_dir / _CONFIG_EVENTS_RELPATH
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as fh:
            for ev in events:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"  WARN  [CONFIG-PENDING] could not append the "
              f"configuration_pending event ({exc.__class__.__name__}: {exc}) "
              f"-- the pending configuration is still real, only its durable "
              f"record is missing.", file=sys.stderr)
    return events


def _claimed_plan_tier(qdef: Dict[str, Any], text: str) -> str:
    """The plan-tier half of the answer AS THE CLIENT ACTUALLY GAVE IT.

    WHY NOT derived["resource_plan"]. derive_structured_answer() fills an
    unanswered subfield with its documented default, and this subfield's
    documented default is its own ``conservative_value`` -- the literal
    "use conservative default". MEASURED on the shipping parser: the answer
    ``"workhorse: X@deepseek-direct; mode: ultra"`` derives
    ``resource_plan == "use conservative default"`` even though the client
    said nothing whatsoever about a plan. Reading the derived value would
    therefore record a DECLINE the client never made -- locking ask-once at
    the conservative floor 3 for a client who is actually on $100/month, and
    doing it on the very turn where they only meant to pick a model. That is
    a worse defect than the one this function exists to close, so the value
    is taken from the CLAIMED half only.

    Reuses the driver's own _claim_labels() rather than re-deriving the
    routing, so the label vocabulary stays single-sourced in the bank (the
    same rule _record_run_mode follows for its enum). Mirrors
    derive_structured_answer()'s unlabeled-prose rule exactly: the head prose
    routes to the first unclaimed subfield in declaration order, and
    ``resource_plan`` is declared first with no ``conditional_on``, so it is
    that target whenever it was not labelled by name.

    Returns "" when the client did not address the plan half at all --
    absence stays absence, exactly as it does for the run mode."""
    labeled, prose_head = _claim_labels(qdef, text)
    claimed = labeled.get(_PLAN_TIER_SUBFIELD, "")
    if str(claimed).strip():
        return str(claimed).strip().strip(";,.").strip()
    if _PLAN_TIER_SUBFIELD in labeled:
        return ""  # labelled but empty: an explicit blank, not prose
    return str(prose_head or "").strip().strip(";,.").strip()


def _record_plan_tier(qdef: Dict[str, Any], text: str,
                      entries: Dict[str, Any],
                      run_dir: Optional[Path] = None,
                      session_hint: str = "") -> int:
    """Lock the client's PLAN TIER onto the resource profile. THE F5 WIRE.

    THE DEFECT THIS CLOSES (MEASURED on v25.0.17 / eaedc0633). Production
    intake never recorded a plan tier anywhere. The order-9 turn recorded the
    model plan and the run mode and nothing else: no call to
    ``resource_profile.record_plan_answer`` or ``record_conservative_default``
    existed anywhere outside tests, docstrings and the ``capacity.py
    --answer-plan`` operator CLI. Driving this turn with "$100/month" against
    a profile owing an ollama-cloud answer returned rc=0 and
    ``"validated": true`` -- a success -- while the profile stayed
    ``plan_tier=None plan_known=None concurrency_ceiling=None locked=None``
    and ``pending_questions()`` still returned ``['ollama-cloud']``.

    Two consequences, both live on the fleet today:
      * ASK-ONCE IS VIOLATED. The bank promises "asked once, then locked
        forever" and the lock is the profile entry. Nothing wrote it, so an
        Ollama client is re-asked their plan on every single deck.
      * DISPATCH PARKS. With no locked ceiling the run PARKs on
        AF-CAPACITY-UNMEASURED until an operator hand-runs the capacity CLI --
        which writes capacity_override.json instead, the single-provider file
        that pins every OTHER provider's width too.

    FAIL-CLOSED, the same posture the model plan already takes. A tier the cap
    table does not know is REFUSED right here, while the client is still in the
    conversation, with the accepted tiers named -- never accepted-and-dropped
    (that silent acceptance IS the defect). An OMITTED tier records nothing and
    returns 0: this turn is asked unconditionally for its model/mode subfields,
    but its plan half is asked ONLY when the probe left a pending question, so
    refusing an answer that never claimed to be about a plan would break the
    turn for every fully-detected client.

    Returns 0 when nothing was owed / nothing was said / the answer was
    recorded; 1 (after printing {"error": ...}) when the declaration is
    refused. Called BEFORE the model plan so a refused answer never
    half-lands."""
    raw = _claimed_plan_tier(qdef, text)
    cap = _import_capacity()
    rp = _import_resource_profile()

    # PRES-006: WHO IS STILL OWED A TIER, inspected BEFORE the empty-tier
    # return. The empty return used to say nothing; now, when providers are
    # still owed an answer and THIS turn did not state one, a durable
    # configuration_pending event is emitted (missing field, provider, scoped
    # resume link, next action) so the waiting state stays visible with an
    # owner — while the run itself stays UNBLOCKED and the ask-once lock is
    # untouched (absence never writes a lock, a default, or another provider's
    # answer).
    if not raw and cap is not None:
        try:
            surface = (cap.probe() or {}).get("resource_profile") or {}
            owed = [q.get("provider") for q in (surface.get("pending_questions") or [])
                    if q.get("id") == _PLAN_TIER_SUBFIELD and q.get("provider")]
            owed = list(dict.fromkeys(owed))
            if owed:
                _emit_configuration_pending(run_dir or Path.cwd(), owed,
                                            _PLAN_TIER_SUBFIELD,
                                            session_hint=session_hint)
        except Exception:  # noqa: BLE001 — visibility must never kill intake
            pass

    if not raw:
        return 0  # the client said nothing about a plan: absence is absence

    if cap is None or rp is None:
        return 0  # already announced loudly on stderr; the ledger keeps the answer

    # WHO IS OWED AN ANSWER. Read from the probe rather than guessed here --
    # it is the same surface the bank's own help text names as the ask-gate
    # ("asked only when capacity.probe()['resource_profile']
    # ['pending_questions'] is non-empty").
    try:
        surface = (cap.probe() or {}).get("resource_profile") or {}
        pending = [q.get("provider") for q in (surface.get("pending_questions") or [])
                   if q.get("id") == _PLAN_TIER_SUBFIELD and q.get("provider")]
    except Exception as exc:  # noqa: BLE001 -- a probe failure must not kill intake
        print(f"  WARN  [PLAN-TIER] the capacity probe failed "
              f"({exc.__class__.__name__}: {exc}) -- cannot tell which provider "
              f"is owed a plan answer, so the tier was recorded in the intake "
              f"ledger but NOT locked onto the resource profile.",
              file=sys.stderr)
        return 0
    # De-duplicate while keeping probe order (two sources can name one provider).
    pending = list(dict.fromkeys(pending))
    if not pending:
        return 0  # a fully detected client is never asked the plan half


    # THE DECLINE. Its literal comes from the BANK's own conservative_value,
    # never a constant duplicated here -- the same single-source rule the run
    # mode follows for its enum.
    ann = (qdef.get("subfields") or {}).get(_PLAN_TIER_SUBFIELD) or {}
    decline = str(ann.get("conservative_value") or "").strip().lower()
    if decline and raw.strip().lower() == decline:
        for provider in pending:
            try:
                rp.record_conservative_default(provider)
            except Exception as exc:  # noqa: BLE001 -- a store failure is loud
                print(json.dumps({"error": f"could not record the conservative "
                                           f"default for {provider} "
                                           f"({exc.__class__.__name__}): {exc}"}))
                return 1
        return 0

    # A REAL TIER. Matched per provider against PLANS_BY_PROVIDER, so a tier
    # that belongs to another provider's table can never be recorded against
    # this one ("$100/month" is an ollama-cloud row, never a deepseek one).
    matched = []
    for provider in pending:
        plan = cap.normalize_plan(raw, provider)
        if plan and plan in (cap.PLANS_BY_PROVIDER.get(provider) or ()):
            matched.append((provider, plan))
    if not matched:
        # Owner ruling 2026-10-15: a NO_CAP provider (deepseek-direct,
        # openrouter) never OWES a plan answer, so it is never in `pending`
        # -- but a tier label the client states for one it OWNS is still
        # their answer to record, as metadata through record_plan_answer's
        # BYOK branch (it changes no ceiling; there is none). Without this
        # arm, a merged turn naming a DeepSeek tier ("plan: v4-flash") is
        # refused whole and the model plan riding in the same answer is
        # dropped with it -- the refusal below exists to prevent exactly
        # that accept-and-drop shape.
        try:
            prof = rp.load_profile()
            owned_nocap = [cap.normalize_provider(pid)
                           for pid in (prof.get("providers") or {})]
        except Exception:  # noqa: BLE001 -- metadata matching is best-effort
            owned_nocap = []
        for provider in owned_nocap:
            if provider and provider in cap.NO_CAP_PROVIDERS \
                    and provider not in pending:
                plan = cap.normalize_plan(raw, provider)
                if plan:
                    matched.append((provider, plan))
    if not matched:
        offers = "; ".join(
            f"{p}: {', '.join(cap.PLANS_BY_PROVIDER.get(p) or ()) or '(none)'}"
            for p in pending)
        print(json.dumps({"error":
            f"refusing the plan tier {raw!r}: it is not a plan any provider "
            f"still owing an answer can be on. Accepted tiers -- {offers} -- "
            f"or answer {ann.get('conservative_value')!r} to decline and keep "
            f"the conservative default. The tier is recorded ONCE and then "
            f"locked, so it is refused here rather than accepted and dropped."}))
        return 1

    for provider, plan in matched:
        try:
            rp.record_plan_answer(provider, plan)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
        except Exception as exc:  # noqa: BLE001 -- a store failure is loud, not silent
            print(json.dumps({"error": f"could not record the plan tier for "
                                       f"{provider} ({exc.__class__.__name__}): "
                                       f"{exc}"}))
            return 1
    return 0


def _variant_match_from_client_inventory(variant: str):
    """Resolve a DeepSeek variant word against the CLIENT'S wired inventory.

    The variant word ("flash" / "pro") is the client's shorthand for a tier
    of THEIR OWN DeepSeek inventory, never a pinned model id: the recorded
    workhorse is the client's own selected model, the exact id their box
    wires on deepseek-direct. Returns (model_id, wired_models) with
    model_id None when the inventory holds no unique match, so the caller
    refuses at intake with the inventory named instead of recording a
    model nobody chose.
    """
    rp = _import_resource_profile()
    if rp is None:
        return None, []
    try:
        profile = rp.load_profile()
    except Exception:  # noqa: BLE001 -- an unreadable store is no inventory
        return None, []
    providers = (profile or {}).get("providers") or {}
    entry = providers.get("deepseek-direct") or providers.get("deepseek") or {}
    wired = [str(m) for m in (entry.get("wired_models") or []) if str(m).strip()]

    def _norm(model_id: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", model_id.lower())

    def _version_token(model_id: str) -> float:
        m = re.search(r"(\d+(?:\.\d+)*)", model_id)
        if not m:
            return 0.0
        parts = m.group(1).split(".")
        try:
            return float(parts[0]) + (float(parts[1]) / 100.0
                                      if len(parts) > 1 else 0.0)
        except ValueError:
            return 0.0

    # The two words name the two ends of the client's OWN wired DeepSeek
    # inventory: "flash" is the lighter tier, "pro" the stronger one. A
    # pro-named id wins outright; otherwise the tiers split the wired
    # flash family by version (the stronger sibling carries the higher
    # version token). One wired model total: both words name it -- there
    # is no tier choice to make on a one-model box.
    flash_family = [m for m in wired if "flash" in _norm(m)]
    pro_named = [m for m in wired
                 if "pro" in _norm(m) and "flash" not in _norm(m)]
    if variant == "flash":
        if len(flash_family) == 1:
            return flash_family[0], wired
        if len(flash_family) >= 2:
            return min(flash_family, key=_version_token), wired
        return None, wired
    if len(pro_named) == 1:
        return pro_named[0], wired
    if len(flash_family) >= 2:
        return max(flash_family, key=_version_token), wired
    if len(flash_family) == 1 and len(wired) == 1:
        return flash_family[0], wired
    return None, wired


def _record_client_model_plan(derived: Dict[str, Any],
                              entries: Dict[str, Any],
                              prov_stamp: Optional[Dict[str, Any]] = None) -> int:
    """Persist the resource_plan turn's model subfields as a client model plan.

    Returns 0 when there is nothing to record or the plan was recorded, and 1
    (after printing {"error": ...}) when the client's declaration is refused --
    so the client is told AT INTAKE, with the wired inventory named, instead of
    at dispatch time. Called BEFORE the ledger is written, so a refused answer
    never half-lands."""
    # The merged-turn label parser hands a value through with the client's own
    # punctuation still attached ("...@deepseek-direct; qc: ..."), so the
    # trailing separator is trimmed HERE -- once -- and the ledger records the
    # same cleaned text that is recorded on the profile.
    def _clean(raw):
        return str(raw or "").strip().strip(";,.").strip()

    picks = {slot: _clean(derived.get(sub))
             for sub, slot, _key in _MODEL_PLAN_SUBFIELDS}
    thinking = _clean(derived.get(_THINKING_SUBFIELD[0])).lower()
    # FIX 61.2: client picks the DeepSeek variant (flash|pro) and OpenRouter model.
    deepseek_variant = _clean(derived.get("deepseek_variant")).lower()
    openrouter_model = _clean(derived.get("openrouter_model"))
    if deepseek_variant in ("flash", "pro"):
        # The variant word records the CLIENT'S OWN selected model, resolved
        # against the client's wired deepseek-direct inventory -- never a
        # pinned id translated from the word. No unique wired match: refuse
        # AT INTAKE with the inventory named (the standing doctrine for a
        # declaration this box cannot serve), so the client names the exact
        # model (model@provider) instead.
        match, wired = _variant_match_from_client_inventory(deepseek_variant)
        if match is None:
            print(json.dumps({"error": (
                f"deepseek_variant {deepseek_variant!r} names no unique model "
                f"in the client's wired deepseek-direct inventory "
                f"({', '.join(wired) if wired else 'none probed'}): name the "
                f"exact model as model@provider, or run the capacity probe "
                f"so the inventory names it")}))
            return 1
        picks["workhorse"] = f"{match}@deepseek-direct"
    if not any(picks.values()) and not thinking and not openrouter_model:
        return 0  # every slot omitted: the department defaults stand

    # Mirror the answers onto their storeOn ledger keys (see the note above:
    # deliberately not routed through storeTarget/intake.json).
    now_iso = datetime.now(timezone.utc).isoformat()
    stamp = dict(prov_stamp or {})
    for sub, slot, key in _MODEL_PLAN_SUBFIELDS:
        if sub not in derived and not picks[slot]:
            continue
        value = picks[slot]
        entries[key] = {"value": value, "validated": True,
                        "source": "deck-intake-driver", "answered_at": now_iso,
                        "normalized": value, "answer": value, **stamp}
    # FIX 61.2: mirror the new fields to their storeOn ledger keys.
    if deepseek_variant:
        entries["DEEPSEEK_VARIANT"] = {"value": deepseek_variant, "validated": True,
                        "source": "deck-intake-driver", "answered_at": now_iso,
                        "normalized": deepseek_variant, "answer": deepseek_variant,
                        **stamp}
    if openrouter_model:
        entries["OPENROUTER_MODEL"] = {"value": openrouter_model, "validated": True,
                        "source": "deck-intake-driver", "answered_at": now_iso,
                        "normalized": openrouter_model, "answer": openrouter_model,
                        **stamp}
    if thinking or _THINKING_SUBFIELD[0] in derived:
        entries[_THINKING_SUBFIELD[1]] = {
            "value": thinking, "validated": True, "source": "deck-intake-driver",
            "answered_at": now_iso, "normalized": thinking, "answer": thinking,
            **stamp}

    rp = _import_resource_profile()
    if rp is None:
        return 0  # already announced loudly on stderr; the answer is kept
    plan: Dict[str, Any] = {slot: (picks[slot] or None)
                            for _sub, slot, _key in _MODEL_PLAN_SUBFIELDS}
    plan["thinking"] = thinking or None
    # FIX 61.2: openrouter_model rides the plan; ultra uses it to replace Ollama steps.
    if openrouter_model:
        plan["openrouter_model"] = openrouter_model
    try:
        rp.record_model_plan(plan, source="interview")
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    except Exception as exc:  # noqa: BLE001 -- a store failure is loud, not silent
        print(json.dumps({"error": f"could not record the model plan "
                                   f"({exc.__class__.__name__}): {exc}"}))
        return 1
    return 0


#: The fleet-shape question's identity on the configuration_pending event
#: stream: the missing field a fleet_shape event names. The question is not
#: a bank turn (see _record_system_gauge_and_fleet_question), so the bank
#: carries no literal for it; the name is the event vocabulary's own.
_FLEET_SHAPE_FIELD = "fleet_shape"


def _emit_fleet_shape_question(run_dir: Path, question: Dict[str, Any],
                               session_hint: str = "") -> List[dict]:
    """Append the ONE owed fleet-shape question to the run's
    configuration_pending event stream.

    WHY AN EVENT AND NOT A BANK TURN. The fleet-shape question is asked
    ONCE, at the gauge moment (the resource_plan turn), and its answer is a
    profile-level fact recorded through resource_profile's own channels
    (record_fleet_shape: the client's answer, the install-time
    $PRESENTATION_FLEET_SHAPE declaration, certain detection). The bank is
    the ceiling of 23 conversational turns (Trevor ruling) and carries
    deck-content and per-deck axes; a 24th bank turn for an install-level
    question would break that ceiling for a question most installs never
    owe (detection settles fleet-mac outright, and a recorded shape is
    never re-asked). The configuration_pending stream is this driver's
    durable channel for exactly this shape of debt -- a question the client
    owes, named with its next action, that never blocks the run (PRES-006)
    -- so the fleet question is asked there, in the same vocabulary
    (park_class client_action, waiting_on client: FIX-PLAN Item 10's park
    classes). There is no per-provider row: the shape is one install-level
    fact, owed once.

    Never raises into the intake flow: the event is VISIBILITY, never a
    gate; a failed append is reported on stderr and the turn proceeds."""
    base = (os.environ.get("PRESENTATION_INTAKE_BASE_URL") or "").rstrip("/")
    session_id = session_hint or ""
    resume = f"{base}/s/{session_id}" if base else f"/s/{session_id}"
    candidates = [str(c) for c in (question.get("candidates") or [])]
    event = {
        "event": CONFIGURATION_PENDING_EVENT,
        "at": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "run_dir": str(run_dir),
        "field": _FLEET_SHAPE_FIELD,
        "missing_field": _FLEET_SHAPE_FIELD,
        "question": question.get("question"),
        "candidates": candidates,
        "resume_url": resume,
        "next_action": (
            "answer the fleet-shape question for this install (one of: "
            + ", ".join(candidates)
            + "); the run is NOT blocked -- the gauge already recorded "
              "what detection could measure and the shape stays honestly "
              "unrecorded until the answer lands"),
        "state": CONFIGURATION_PENDING_EVENT,
        "owner": "presentation-intake",
        # FIX-PLAN Item 10 park-class vocabulary, as on the PRES-006
        # events: the answer is owed by the client and never auto-resumes.
        "park_class": "client_action",
        "waiting_on": "client",
        "source": "deck-intake-driver",
    }
    try:
        out = run_dir / _CONFIG_EVENTS_RELPATH
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"  WARN  [FLEET-SHAPE] could not append the fleet-shape "
              f"question event ({exc.__class__.__name__}: {exc}) -- the "
              f"question is still owed, only its durable record is "
              f"missing.", file=sys.stderr)
    return [event]


def _record_system_gauge_and_fleet_question(run_dir: Path,
                                              session_hint: str = "") -> None:
    """FIX-PLAN Item 17 (B27 driver-wiring follow-up): THE SYSTEM GAUGE at
    the resource_plan moment, plus the ONE fleet-shape question when one is
    still owed.

    B27 built record_system_gauge() / fleet_shape_question() at the profile
    layer and named this turn as their production hook in so many words:
    the resource_plan moment is the gauge moment, and the wiring is "one
    call to record_system_gauge() at that moment, plus asking
    fleet_shape_question() when it returns a question". Before this wire,
    nothing in production called either function: the gauge was never taken
    at intake (a later run started from unmeasured assertion instead of the
    remembered measurement), and the fleet-shape question was never asked
    (a Linux container's shape stayed unrecorded forever, so the gauge's
    per-shape budget derivation -- the container budget and the host
    ceiling it was sliced from -- never had its input).

    ORDER, and why. The gauge FIRST: record_system_gauge() resolves the
    shape itself (a shape already recorded wins; a valid
    $PRESENTATION_FLEET_SHAPE declaration is recorded as declared and
    locked; a certain detection is recorded as detected), so asking after
    gauging never puts a question the gauge just settled.
    fleet_shape_question() then returns a question exactly when one is
    still owed (an ambiguous Linux container) and None otherwise. The
    inputs are the functions' own defaults BY DESIGN: the manifest names
    no driver-supplied readings, record_system_gauge() measures the box
    itself (the hardware snapshot, detection, and the capacity refresh's
    pure resolve_capacity() reading -- zero discovery, per PRES-015),
    and fleet_shape_question() reads the same profile and detection.

    PLACEMENT. At the END of the resource_plan block, after the plan tier,
    the run mode and the model plan have all landed: a REFUSED answer (any
    of those returning rc=1) never half-lands a gauge either -- the same
    never-half-land rule this block already keeps. Re-answering the turn
    re-gauges (record_system_gauge's own contract: a stale or superseded
    gauge is overwritten, never trusted) and re-states a still-owed
    question on the event stream, append-only like every
    configuration_pending event.

    FAILURE POSTURE. record_system_gauge() never raises for a measurement
    (its readers degrade to notes); a store failure here is reported
    LOUDLY on stderr and the turn still completes -- the gauge is a
    measurement, not a client declaration, so it must not refuse the
    client's resource_plan answer the way an unrecordable plan tier is
    refused. Silence is the only unacceptable outcome."""
    rp = _import_resource_profile()
    if rp is None:
        return  # already announced loudly on stderr by the importer
    try:
        rp.record_system_gauge()
    except Exception as exc:  # noqa: BLE001 -- a gauge failure is loud, never fatal
        print(f"  WARN  [SYSTEM-GAUGE] record_system_gauge() failed "
              f"({exc.__class__.__name__}: {exc}) -- this run starts from "
              f"unmeasured truth and the fleet shape may stay unrecorded. "
              f"The resource_plan answer itself was recorded.",
              file=sys.stderr)
        return
    try:
        question = rp.fleet_shape_question()
    except Exception as exc:  # noqa: BLE001 -- same posture as the gauge
        print(f"  WARN  [FLEET-SHAPE] fleet_shape_question() failed "
              f"({exc.__class__.__name__}: {exc}) -- the gauge was "
              f"recorded; whether a fleet-shape question is owed is "
              f"unknown for this run.", file=sys.stderr)
        return
    if question is not None:
        _emit_fleet_shape_question(run_dir, question,
                                   session_hint=session_hint)


#: The client's RUN-MODE declaration (FIX 11: ultra|standard|economy). It
#: is asked separately in current interviews; the same writer also accepts
#: the resource_plan subfield from legacy answer imports.
_RUN_MODE_SUBFIELD = ("run_mode", "RUN_MODE")


def _record_run_mode(qdef: Dict[str, Any], derived: Dict[str, Any],
                     entries: Dict[str, Any],
                     prov_stamp: Optional[Dict[str, Any]] = None) -> None:
    """Mirror the resource_plan turn's run-mode subfield onto its RUN_MODE
    ledger key, normalised to the bank's own vocabulary.

    Written EXPLICITLY here rather than through schema["storeTarget"], for the
    same reason the model plan is (see _MODEL_PLAN_SUBFIELDS): storeTarget
    entries flow into working/copy/intake.json -- the deck brief the authoring
    phases read -- and a run mode is an EXECUTION axis, not deck content. Its
    reader is presentation-intake-poll.sh, which carries it to the run-mode
    door (launcher --mode on the resume path; PRESENTATION_MODE on the
    new-intake path, which does not go through the launcher at all).

    The allowed vocabulary is read from the BANK (this subfield's own enum),
    never from a constant duplicated here -- the same single-source rule the
    label vocabulary follows in _claim_labels.

    An omitted or unrecognised declaration writes NOTHING. Absence is absence,
    and model_router.DEFAULT_MODE ("standard") then applies downstream. Never
    "ultra" by default: nothing silently launches at the operator ceiling.

    Writing nothing also means a RE-ANSWER of this turn that omits the mode
    leaves an earlier declaration standing. That is deliberate: a client who
    already said ultra is not "saying nothing", so a later answer about models
    must not silently downgrade their run -- and the asymmetry is the safe one,
    because only an explicit "ultra" can ever escalate TO ultra."""
    sub_id, ledger_key = _RUN_MODE_SUBFIELD
    ann = (qdef.get("subfields") or {}).get(sub_id) or {}
    allowed = [str(v).strip().lower() for v in (ann.get("enum") or [])]
    want = str(derived.get(sub_id) or "").strip().strip(";,.").strip().lower()
    if not want or want not in allowed:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    rec = {"value": want, "validated": True, "source": "deck-intake-driver",
           "answered_at": now_iso, "normalized": want, "answer": want,
           **(prov_stamp or {})}
    entries[ledger_key] = rec
    entries[sub_id] = rec


#: The client's STYLE-PICK AUTO opt-in (F5). Like the run mode above it rides
#: its own question in current interviews. Legacy imports still use
#: `style_and_brand` (order 15), NOT `resource_plan`: resource_plan's own help
#: text says it is asked ONLY when the capacity probe left a pending question
#: ("a fully detected client is never asked it"), so an opt-in parked there
#: would be unreachable for most clients, whereas style_and_brand is
#: required + block_gate and is asked on every deck.
_STYLE_PICK_AUTO_SUBFIELD = ("style_pick_auto", "STYLE_PICK_AUTO")


def _record_style_pick_auto(qdef: Dict[str, Any], derived: Dict[str, Any],
                            entries: Dict[str, Any],
                            prov_stamp: Optional[Dict[str, Any]] = None) -> None:
    """Mirror the style turn's style-pick-auto subfield onto its
    STYLE_PICK_AUTO ledger key as a REAL BOOLEAN.

    Why a boolean and not the answered string: the engine's opt-in reader,
    presentation_job.phases.Engine._style_pick_intake_auto(), tests
    ``auto is True`` against intake.json's ``style_pick_auto`` (falling back to
    ``pre_presentation_capture.STYLE_PICK_AUTO``). The generic merged-turn
    writer in cmd_answer records an enum subfield as the answered STRING
    ("yes"), and ``"yes" is True`` is False -- so without this explicit record
    a client who opted in would still park at P-STYLE-PICK. This runs AFTER
    that generic loop and overwrites both keys with the boolean.

    Unlike the run mode this one IS routed into working/copy/intake.json: the
    opt-in is read from the run directory by the engine, so it must land there.
    cmd_complete's flat merge carries entries["style_pick_auto"] to the intake
    root (the engine's primary read), and the bank's storeTarget entry carries
    entries["STYLE_PICK_AUTO"] to pre_presentation_capture.STYLE_PICK_AUTO
    (the engine's fallback read).

    The allowed vocabulary is read from the BANK (this subfield's own enum),
    never from a constant duplicated here -- the same single-source rule
    _record_run_mode and _claim_labels follow.

    An omitted or unrecognised answer writes NOTHING: absence is absence, and
    the engine reads a missing/falsy field as NO opt-in, so the pick stays a
    real owner decision. An explicit "no" IS recorded (as False) so a client
    who declined is on the record as having been asked -- it reads identically
    to absence at the gate.

    Re-answering the turn WITHOUT the subfield leaves an earlier declaration
    standing, exactly as _record_run_mode does: a client who already said yes
    is not "saying nothing", and a later answer about brand colours must not
    silently revoke their standing consent. Only an explicit "no" revokes it.
    """
    sub_id, ledger_key = _STYLE_PICK_AUTO_SUBFIELD
    ann = (qdef.get("subfields") or {}).get(sub_id) or {}
    allowed = [str(v).strip().lower() for v in (ann.get("enum") or [])]
    want = str(derived.get(sub_id) or "").strip().strip(";,.").strip().lower()
    if not want or want not in allowed:
        # Nothing declared (or unparseable). Never invent an opt-in -- and
        # never leave the generic subfield loop's RAW STRING (or its skipped
        # "" placeholder) sitting on these keys, where a downstream reader
        # could mistake the truthy string "no" for a decision.
        #
        # A STANDING declaration from an earlier answer survives, on BOTH keys.
        # The generic loop records an unclaimed no-default subfield as a
        # skipped entry under the SUBFIELD ID only and never touches the
        # storeOn key, so a naive pop leaves STYLE_PICK_AUTO holding the
        # standing boolean while style_pick_auto -- the key cmd_complete's flat
        # merge carries to the intake ROOT, and the engine's FIRST read -- is
        # gone. The two keys must never disagree about a consent, so whichever
        # one still carries a boolean is mirrored back onto the other.
        standing = None
        for key in (ledger_key, sub_id):
            prior = entries.get(key)
            if isinstance(prior, dict) and isinstance(prior.get("value"), bool):
                standing = prior
                break
        if standing is None:
            entries.pop(ledger_key, None)
            entries.pop(sub_id, None)
            return
        entries[ledger_key] = standing
        entries[sub_id] = standing
        return
    value = want == "yes"
    now_iso = datetime.now(timezone.utc).isoformat()
    rec = {"value": value, "validated": True, "source": "deck-intake-driver",
           "answered_at": now_iso, "normalized": value, "answer": want,
           **(prov_stamp or {})}
    entries[ledger_key] = rec
    entries[sub_id] = rec


def cmd_answer(args) -> int:
    """Record one answer and return the next question."""
    return _new_cmd_answer(args)
    run_dir = args.run_dir.expanduser().resolve()
    qid = args.question_id
    text = args.text
    # PD-013: the QUICK review turn is not a bank row; it has its own handler.
    if qid == _question_sequence().DEFAULTS_REVIEW_ID:
        return _answer_defaults_review(args, run_dir)
    schema = load_question_schema()
    questions = get_questions(schema)

    # Find the question definition. FIX 30: resolve against the FULL physical
    # row list (turn rows AND alias rows) so an alias id stays answerable even
    # while the flag filters it out of the ask sequence (the anti-fab test
    # drives --answer presentation_type / named_methodology / time_to_result
    # with V2 on; those rows are aliases).
    all_rows = questions + list(schema.get("questions", []))
    qdef = None
    for q in all_rows:
        if q["id"] == qid:
            qdef = q
            break
    # pitch_included is a typed subfield of the first merged type/source
    # turn.  Accept its id directly as well because the local bridge records
    # individual canonical fields; this does not create another interview
    # turn or loosen its validation.
    if qdef is None and qid == "pitch_included":
        qdef = {"id": qid, "storeOn": "PITCH_INCLUDED",
                "prompt": "Does this presentation include a pitch?"}
    if qdef is None:
        print(json.dumps({"error": f"Unknown question id: {qid}"}))
        return 1

    # PD-004b step 2: an answer is tied to the client's own message, to the
    # operator contract, or to the message in which the client accepted a
    # default. PD-004b's proof reads these stamps at every completion door.
    owner_msg_id = str(getattr(args, "owner_msg_id", None) or "").strip()
    operator_contract = bool(getattr(args, "operator_contract", False))
    accept_default = bool(getattr(args, "accept_default", False))
    prov_stamp: Dict[str, Any] = {}
    if operator_contract and owner_msg_id:
        print(json.dumps({"error": "--operator-contract replaces "
                                   "--owner-msg-id; give one, not both"}))
        return 1
    if operator_contract:
        # AUTH004: same real-HMAC gate as the defaults path. A nonempty
        # receipt_hmac string is not authentication.
        verified, _verified_contract, digest_or_reason = _verify_operator_contract(run_dir)
        if not verified:
            print(json.dumps({"error": "--operator-contract needs a signed "
                                       "working/interview/operator_contract.json: "
                                       + str(digest_or_reason)}))
            return 1
        digest = digest_or_reason
        prov_stamp = {"source": "operator-contract", "contract_sha256": digest}
    elif owner_msg_id:
        prov_stamp["owner_msg_id"] = owner_msg_id
    if accept_default:
        if not owner_msg_id:
            print(json.dumps({"error": "--accept-default requires "
                                       "--owner-msg-id naming the message in "
                                       "which the client accepted it"}))
            return 1
        if qdef.get("default") is None and qdef.get("answer_field"):
            # Plain rows carry the default on their answer_field's annotation.
            qdef = dict(qdef)
            qdef["default"] = _skip_default_value(
                (qdef.get("subfields") or {}).get(qdef["answer_field"], {}))
        if qdef.get("default") is None:
            print(json.dumps({"error": f"{qid} has no documented default to "
                                       f"accept"}))
            return 1
        text = str(qdef.get("default"))
        prov_stamp.update({"defaulted": True,
                           "default_accepted_msg_id": owner_msg_id,
                           "owner_msg_id": owner_msg_id})

    if qdef.get("answer_field") and qdef.get("required") and not text.strip():
        print(json.dumps({"error": f"{qid} requires the client's answer"}))
        return 1

    # Only deterministic derivations accompany an atomic answer. Unasked
    # sibling decisions must never receive defaults or overwrite prior words.
    if qdef.get("derived_fields"):
        qdef = dict(qdef, subfields={**qdef["subfields"], **qdef["derived_fields"]})

    # The pitch branch is a typed owner decision, never a text inference.
    # Validate before creating a ledger row so malformed or contradictory
    # answers leave no partial intake state behind.
    pitch_value: Optional[bool] = None
    if qid == "pitch_included":
        pitch_value = _explicit_pitch_value(text)
        if pitch_value is None:
            print(json.dumps({"error": "pitch_included must be an explicit yes/no or true/false decision"}))
            return 1

    # Validate enum values (plain rows keep the legacy exact-match gate)
    allowed = qdef.get("allowed_values")
    if qid != "pitch_included" and allowed and text.strip() not in allowed and (text.strip() or qdef.get("required")):
        # PD-023: an old client word stays accepted through the question's
        # own aliases map. The canonical bank word is what gets recorded.
        alias = (qdef.get("aliases") or {}).get(text.strip().lower())
        if alias in allowed:
            text = alias
        else:
            print(json.dumps({"error": f"Invalid value {text!r} for {qid}. "
                                       f"Allowed: {allowed}"}))
            return 1

    # Record the answer
    ledger = read_intake_ledger(run_dir)
    # FAULT-21 fix: capture completion state BEFORE this answer touches the
    # ledger. A --complete that already ran (status=="complete"/complete==True)
    # means a signed driver envelope may already exist at
    # working/interview/intake_transcript.json -- if so, this answer's turn
    # must be APPENDED and the envelope RE-SIGNED after it is recorded below,
    # never silently left stale or (the old bug) clobbered.
    already_complete = bool(ledger.get("complete")) or ledger.get("status") == "complete"
    entries = ledger.get("entries", {})
    prior_answers = _answer_view(entries)
    if qid == "pitch_included":
        prior_type = prior_answers.get("presentation_type")
        if prior_type == "signature" and pitch_value is False:
            print(json.dumps({"error": "signature presentations require pitch_included:true"}))
            return 1
    store_on = qdef.get("storeOn", qid)
    preserved = {}
    if qdef.get("answer_field") and not text.strip():
        preserved = {key: entries[key] for key in (qid, store_on)
                     if key in entries and prior_answers.get(key) not in (None, "")}
    entries[store_on] = {"value": text.strip(), "validated": True,
                         "source": "deck-intake-driver",
                         "answered_at": datetime.now(timezone.utc).isoformat(),
                         **prov_stamp}
    # Also store by question id for lookup
    entries[qid] = entries[store_on]
    if qid == "pitch_included":
        pitch_record = dict(entries[store_on])
        pitch_record.update({"value": pitch_value, "normalized": pitch_value,
                             "answer": "true" if pitch_value else "false"})
        entries[store_on] = pitch_record
        entries[qid] = pitch_record

    # FIX 30: merged-turn answer -- split into legacy subfield records, each
    # with the SAME shape the drift-side waiver builder reads (validated +
    # normalized + answer), then apply the legacy special handlers.
    structured_intake_writes: Dict[str, Any] = {}
    # FIX 31: the freshness block this answer's response presents, set by
    # the resource_plan branch below and attached to `extra` at the end.
    _freshness_offer: Optional[Dict[str, Any]] = None
    if qdef.get("subfields"):
        err = validate_labeled_enums(qdef, text)
        if err:
            print(json.dumps({"error": err}))
            return 1
        prior = _answer_view(entries)
        derived = derive_structured_answer(qdef, text, prior)
        skipped_keys = derived.pop("__skipped__", [])
        now_iso = datetime.now(timezone.utc).isoformat()
        store_target = schema.get("storeTarget") or {}
        for k, v in derived.items():
            rec = {"value": v, "validated": True, "source": "deck-intake-driver",
                   "answered_at": now_iso, "normalized": v, "answer": str(v),
                   **prov_stamp}
            if prov_stamp.get("owner_msg_id"):
                # One client message can carry several labelled values.
                rec["from_same_message"] = True
            entries[k] = rec
            so = str((qdef["subfields"].get(k) or {}).get("storeOn") or "")
            if so in store_target and so != k:
                entries[so] = rec
        for k in skipped_keys:
            rec = {"value": "", "validated": False, "skipped": True,
                   "skip_reason": "no value given and no documented default",
                   "source": "deck-intake-driver", "answered_at": now_iso,
                   "normalized": "", "answer": ""}
            entries[k] = rec
        # Parent record keyed by the turn id, holding the full split. FIX 30:
        # when the turn's id IS one of its own subfield ids (resource_plan,
        # proof_assets, visual_mix), the subfield loop above already wrote the
        # scalar record there -- keep it scalar; consumers read a plain value.
        if qid not in derived:
            parent = {k: derived.get(k, "") for k in (qdef["subfields"] or {})}
            entries[qid] = {"value": parent, "validated": True,
                            "source": "deck-intake-driver",
                            "answered_at": now_iso,
                            "normalized": parent, "answer": text.strip()}
        # presentation_type special (mirrors the legacy plain-row handler)
        ptype = derived.get("presentation_type")
        selected_pitch = derived.get("pitch_included")
        if ptype == "signature" and selected_pitch is False:
            print(json.dumps({"error": "signature presentations require pitch_included:true"}))
            return 1
        if ptype in LEGAL_PRESENTATION_TYPES:
            try:
                dl = derive_legacy_fields(
                    ptype,
                    signature_source=derived.get("signature_source")
                    if ptype == "signature" else None)
            except ValueError as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            structured_intake_writes.update(dl)
            structured_intake_writes["presentation_type"] = ptype
        elif ptype is not None and str(ptype).strip():
            # prose that resolved to no legal type: do NOT silently derive a
            # wrong deck_type; cmd_complete keeps its own loud gate.
            pass
        # duration -> flat root target_talk_minutes (build_deck._chk_intake)
        ttm = derive_target_talk_minutes(derived.get("duration_min"))
        if ttm:
            structured_intake_writes["target_talk_minutes"] = ttm
        # client-STATED slide count -> client_requested_slide_count. A
        # duration-derived count must NOT set it (craft_judgement treats
        # presence as client-fixed).
        sc_raw = derived.get("slide_count")
        sc_m = re.search(r"\d+", str(sc_raw or ""))
        if sc_m and ("(client-stated)" in str(sc_raw)
                     or re.search(r"slide[_ ]?count\s*[:=]", text, re.I)):
            structured_intake_writes["client_requested_slide_count"] = int(sc_m.group(0))

        # CLIENT MODEL PLAN (operator requirement 2026-09-04): the client is
        # never forced onto a department default. Recorded HERE, at intake, so
        # a provider the profile does not carry or a model it does not wire is
        # refused while the client is still in the conversation -- never
        # twenty minutes into a dispatch. The plan's home is the
        # secrets-adjacent resource profile (never intake.json, never the run
        # directory): the P4-PROMPT fan-out children re-resolve routes in a
        # separate process that inherits the profile path but has no run_dir.
        if qid == "resource_plan" or qdef.get("legacy_parent") == "resource_plan":
            # FIX 18 ROUTE HONESTY -- capture the pre-answer offer state
            # FIRST, before any recorder below mutates the profile: whether
            # the numeric honesty block is owed for this account, and the
            # selection signature it is owed against. The decision is
            # recorded after the model plan lands (see _record_route_honesty
            # below); without this snapshot the comparison that produces
            # the accept/decline verdict has nothing to compare against.
            _honesty_pre = _route_honesty_pre_state()
            # CLIENT PLAN TIER (F5) -- FIRST, because it is the ask-once lock.
            # Before this wire, production intake recorded the model plan and
            # the run mode and NOTHING about the plan tier, so the profile lock
            # the bank promises ("asked once, then locked") was never written:
            # an Ollama client was re-asked every deck and dispatch PARKed on
            # AF-CAPACITY-UNMEASURED until an operator hand-ran the capacity
            # CLI. Recorded ahead of the model plan so a refused tier never
            # half-lands a model plan either.
            rc = 0
            if qid == "resource_plan" or qdef.get("answer_field") in ("resource_plan", "ollama_plan"):
                tier_text = text if qid == "resource_plan" or qdef.get("answer_field") == "resource_plan" else "ollama plan: " + text
                rc = _record_plan_tier(qdef, tier_text, entries, run_dir=run_dir,
                                       session_hint=str(run_dir.name))
            if rc != 0:
                return rc
            # FIX 16: CLIENT RUN MODE (FIX 11) is recorded FIRST, so the
            # declared mode is always recorded even when the model plan is
            # refused. Previously _record_run_mode ran after
            # _record_client_model_plan, and a refused model plan dropped
            # the declared ultra on a box with no provider profile.
            _record_run_mode(qdef, derived, entries, prov_stamp)
            rc = _record_client_model_plan(derived, entries, prov_stamp)
            if rc != 0:
                return rc
            # FIX 18: the answer just recorded IS the client's decision
            # about the route the honesty block priced for them -- kept
            # Ollama means declined, moved off Ollama means accepted, and
            # either way the run proceeds on their selection. Recorded
            # LAST and fail-soft (see the helper): a refused answer above
            # never reaches this, and a failure here never un-records the
            # answer.
            _record_route_honesty(_honesty_pre, entries)
            # FIX 31 MODEL FRESHNESS (B11 Hook A) -- immediately after
            # the route-honesty decision, against the profile the
            # recorders above just saved: an explicit decision label in
            # this answer settles the outstanding offer first, then the
            # check runs and any offer it finds is presented in THIS
            # turn's response (attached to `extra` below). Fail-soft:
            # a freshness failure never un-records the answer.
            _freshness_offer = _record_model_freshness(text)
            # FIX-PLAN Item 17 (B27 follow-up): THE GAUGE MOMENT. With the
            # turn's declarations landed, take the remembered system gauge
            # and ask the one fleet-shape question if it is still owed --
            # the production hook B27 named for record_system_gauge() /
            # fleet_shape_question(). See that function for the contract.
            _record_system_gauge_and_fleet_question(
                run_dir, session_hint=str(run_dir.name))

        # STYLE-PICK AUTO OPT-IN (F5) rides the style turn -- the one turn that
        # is required + block_gate and therefore asked on EVERY deck (unlike
        # resource_plan, which the capacity probe can skip entirely). Written
        # explicitly, as a real boolean, because the engine's opt-in reader
        # tests `auto is True` and the generic loop above records the answered
        # string. See _record_style_pick_auto for the full contract.
        if qid in ("style_and_brand", "style_pick_auto"):
            _record_style_pick_auto(qdef, derived, entries, prov_stamp)

    if qdef.get("answer_field") in ("want_teleprompter", "want_speech_script", "want_audio_deliverable"):
        current = _answer_view(entries)
        toggles = ("want_teleprompter", "want_speech_script", "want_audio_deliverable")
        if all(current.get(k) in ("yes", "no") for k in toggles):
            parts = ["deck"] + [label for key, label in zip(toggles, ("teleprompter", "speech script", "audio deliverable")) if current[key] == "yes"]
            value = ", ".join(parts) if len(parts) > 1 else "deck-only"
            rec = {"value": value, "validated": True, "source": "derived", "normalized": value, "answer": value}
            entries["deliverable_set"] = entries["DELIVERABLE_SET"] = rec

    # Handle presentation_type -- derive legacy fields immediately
    if qid == "presentation_type":
        ptype = text.strip()
        if ptype not in LEGAL_PRESENTATION_TYPES:
            print(json.dumps({"error": f"Invalid presentation_type {ptype!r}"}))
            return 1
        if ptype == "signature" and prior_answers.get("pitch_included") is False:
            print(json.dumps({"error": "signature presentations require pitch_included:true"}))
            return 1
        try:
            derived = derive_legacy_fields(ptype)
            intake = read_intake_json(run_dir)
            intake.update(derived)
            intake["presentation_type"] = ptype
            write_intake_json(run_dir, intake)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1

    # Handle signature_source -- override creation_mode if needed
    if qid == "signature_source":
        ptype = entries.get("presentation_type", {}).get("value", "")
        sig_src = text.strip()
        if ptype == "signature":
            try:
                derived = derive_legacy_fields(ptype, signature_source=sig_src)
                intake = read_intake_json(run_dir)
                intake.update(derived)
                intake["signature_source"] = sig_src
                write_intake_json(run_dir, intake)
            except ValueError as exc:
                print(json.dumps({"error": str(exc)}))
                return 1

    # Save ledger
    entries.update(preserved)
    ledger["entries"] = entries
    ledger["status"] = "in_progress"
    ledger["updated_at"] = datetime.now(timezone.utc).isoformat()
    write_intake_ledger(run_dir, ledger)

    # FIX 30: structured-turn intake.json writes (deck_type derivation,
    # target_talk_minutes, client-stated slide count), applied AFTER the
    # ledger persisted so a rejection above can never half-write.
    if structured_intake_writes:
        intake = read_intake_json(run_dir)
        intake.update(structured_intake_writes)
        write_intake_json(run_dir, intake)

    # FAULT-21 fix: append to the RAW turn log (never the signed envelope file
    # directly -- see write_intake_transcript()'s docstring above). Two turns
    # per answer (assistant prompt + owner answer), the SAME {"role","text",
    # "qid"} shape _sig_answer already used, so cmd_complete's envelope
    # builder and the signature pass's share one signer with no format drift
    # between STANDARD and SIGNATURE mode.
    raw_turns = read_intake_transcript_raw(run_dir)
    raw_turns.append({"role": "assistant", "text": qdef.get("prompt", qid), "qid": qid})
    raw_turns.append({"role": "owner", "text": text.strip(), "qid": qid})
    write_intake_transcript_raw(run_dir, raw_turns)

    # FAULT-21 fix: this answer arrived AFTER --complete already ran. A
    # signed envelope may already exist -- re-sign it now so it grows to
    # include this turn instead of going stale (or, under the old bug, being
    # silently destroyed). Never silent: stderr NOTICE + a JSON field below.
    extra: Dict[str, Any] = {}
    if _freshness_offer is not None and not qdef.get("answer_field"):
        # FIX 31: the freshness offer (or the decision's own message,
        # including a refused switch's plain reason) rides THIS turn's
        # response, under the same turn's numbers.
        extra["model_freshness"] = _freshness_offer
    if already_complete:
        envelope, warning = _finalize_transcript_envelope(run_dir)
        extra["post_completion_append"] = True
        extra["envelope_resigned"] = envelope is not None
        print("  NOTICE  [POST-COMPLETION-APPEND] this answer was recorded "
              "after --complete already ran (intake_ledger.json status== "
              "complete). The signed driver envelope at working/interview/"
              "intake_transcript.json was RE-SIGNED to include this new turn "
              "-- provenance was preserved and extended, never overwritten. "
              "Re-run --complete if intake.json / the SP claim gate also need "
              "to reflect this answer.", file=sys.stderr)
        if warning:
            extra["envelope_warning"] = warning
            print(f"  WARN  {warning}", file=sys.stderr)

    # Return next question (or complete signal)
    answers = _answer_view(entries)
    if apply_pitchless_skips(entries, schema, answers):
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
        answers = _answer_view(entries)
    # PD-013: record the QUICK defaults for every field this answer left
    # unasked (the driver answers question-after-question, so --next may never
    # run between two answers).
    if apply_quick_defaults(entries, schema, answers):
        ledger["entries"] = entries
        write_intake_ledger(run_dir, ledger)
        answers = _answer_view(entries)
    # PRES-056: persist newly confirmed preference-bearing values to the
    # profile (autosave direction ledger -> profile) and refresh the
    # progressive snapshot, so pause/renew/resume and simultaneous decks
    # keep answers and resource choices.
    try:
        save_preferences(entries)
    except Exception:
        pass
    try:
        _answers_now = _answer_view(entries)
        _sel_now = selected_deliverables(_answers_now)
        _prefs_now = load_preferences()
        _snap_now = read_autosave(run_dir)
        _order_now = _snap_now.get("asked_order") or []
        if qid not in _order_now:
            _order_now.append(qid)
        autosave_state(run_dir, _answers_now, _order_now, _prefs_now)
    except Exception:
        pass
    _prefs_next = load_preferences()
    next_q = _first_unanswered_progressive(questions, answers, _prefs_next)
    if next_q is None:
        next_q = _first_unanswered_residual(questions, answers)
    if next_q is None:
        review = _core_defaults_review(entries, schema, answers)
        if review is not None:
            return _emit_question(review, answers, extra=extra)
        payload = {"status": "complete",
                  "message": "All questions answered. Run --complete "
                             "to finalize."}
        payload.update(extra)
        print(json.dumps(payload))
        return 0

    return _emit_question(next_q, answers, extra=extra)


def _emit_question(qdef: Dict[str, Any],
                   answers: Dict[str, Any],
                   extra: Optional[Dict[str, Any]] = None) -> int:
    """Print one question as JSON to stdout."""
    prompt = qdef.get("prompt", "")
    help_text = qdef.get("help", "")
    kind = qdef.get("kind", "text")
    allowed = qdef.get("allowed_values")
    value_labels = qdef.get("value_labels")
    default = qdef.get("default")
    required = qdef.get("required", False)
    block_gate = qdef.get("block_gate", False)

    output = {
        "question_id": qdef["id"],
        "order": qdef.get("order"),
        "prompt": prompt,
        "kind": kind,
        "required": required,
        "block_gate": block_gate,
    }
    if help_text:
        output["help"] = help_text
    if allowed:
        output["allowed_values"] = allowed
        if value_labels:
            output["value_labels"] = value_labels
    if default is not None:
        output["default"] = default
    if extra:
        output.update(extra)

    # FIX 18 ROUTE HONESTY: the resource_plan turn carries the numeric
    # honesty block when it is owed -- once per account-level answer set,
    # and route_honesty owns that state machine (asked, remembered, and
    # re-opened only by a changed selection). The block rides AFTER the
    # bank's own help text and as its own field, so a consumer can present
    # either. The showing is recorded (status "offered") at presentation
    # time; the decision is recorded in cmd_answer when the turn is
    # answered. B11 SEAM: B11's freshness offer for this same turn
    # attaches immediately after this block, in this same output, under
    # these numbers (route_honesty.py's docstring names the seam).
    if qdef.get("id") == "resource_plan":
        rh = _import_route_honesty()
        if rh is not None:
            try:
                rp = _import_resource_profile()
                prof = rp.load_profile() if rp is not None else {}
                slides = rh.coerce_deck_slides(
                    answers.get("slide_count"), answers.get("SLIDE_COUNT"),
                    answers.get("client_requested_slide_count"))
                pend = rh.pending_honesty(prof, deck_slides=slides)
                if pend.get("owed") and pend.get("block"):
                    output["route_honesty"] = pend["block"]
                    output["help"] = (
                        (help_text + "\n\n") if help_text else ""
                    ) + pend["block"]
                    rh.note_block_shown(deck_slides=slides, source="intake")
            except Exception as exc:  # noqa: BLE001 -- presentation never kills intake
                print(f"  WARN  [ROUTE-HONESTY] could not present the "
                      f"honesty block ({exc.__class__.__name__}: {exc}) -- "
                      f"the turn itself is unaffected.",
                      file=sys.stderr)
        # FIX 31 MODEL FRESHNESS: a pending offer (detected at an
        # earlier intake check or at launch) is presented with THIS
        # turn, immediately after the route_honesty block above, under
        # the same numbers. Presentation only: the pending state is
        # read from the profile, no new check runs here, and nothing is
        # decided by showing it -- the client's answer (an explicit
        # "model_freshness: switch|keep|defer" label in the
        # resource_plan answer) is what cmd_answer records.
        mf = _import_model_freshness()
        if mf is not None:
            try:
                if mf.flag_enabled():
                    rp = _import_resource_profile()
                    prof = rp.load_profile() if rp is not None else {}
                    block = mf.pending_offer_block(prof)
                    if block:
                        output["model_freshness"] = block
                        output["help"] = (
                            (output.get("help") + "\n\n")
                            if output.get("help") else ""
                        ) + block["text"]
            except Exception as exc:  # noqa: BLE001 -- presentation never kills intake
                print(f"  WARN  [MODEL-FRESHNESS] could not present the "
                      f"pending freshness offer "
                      f"({exc.__class__.__name__}: {exc}) -- the turn "
                      f"itself is unaffected.", file=sys.stderr)

    print(json.dumps(output, indent=2))
    return 0


def _intake_provenance():
    """The PD-004b proof module, or None on a box that does not carry it."""
    try:
        import intake_provenance  # noqa: PLC0415
        return intake_provenance
    except Exception:  # noqa: BLE001 -- absent module: the caller decides
        return None


def _verify_operator_contract(run_dir: Path) -> tuple[bool, Optional[Dict[str, Any]], str]:
    """Verify working/interview/operator_contract.json is a signed envelope.

    Real HMAC-SHA256 over canonical(contract) with WEBHOOK_SECRET, byte-for-
    byte the verifier intake_bridge.verify_operator_contract_receipt uses:
    receipt_version==1, contract dict, constant-time compare. A nonempty
    string alone is NOT accepted (AUTH004 bypass). Imports the bridge
    read-only when it is co-located, otherwise falls back to the provenance
    helper that implements the identical check; either way, missing key,
    missing module, or bad HMAC fails CLOSED (no fallback allow).
    Returns (ok, verified_contract, receipt_sha256). The caller must refuse
    when ok is False without stamping anything.
    """
    prov = _intake_provenance()
    if prov is not None and hasattr(prov, "contract_receipt_verified"):
        ok, contract, reason = prov.contract_receipt_verified(run_dir)
        digest = prov.receipt_sha256(run_dir)
        if not ok or not digest:
            return False, None, (reason or "operator contract receipt HMAC does not verify")
        return True, contract, digest
    # provenance helper absent (older provenance): verify via the bridge file.
    bridge_path = (DEPT_ROOT / "intake" / "interview-app" / "bridge"
                   / "intake_bridge.py")
    if not bridge_path.is_file():
        return False, None, ("operator contract verification unavailable; refusing")
    try:
        import importlib.util as _ilu  # noqa: PLC0415
        spec = _ilu.spec_from_file_location("intake_bridge_auth004", str(bridge_path))
        if spec is None or spec.loader is None:
            return False, None, "operator contract verifier is unavailable"
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        receipt_path = run_dir / "working" / "interview" / "operator_contract.json"
        envelope = json.loads(receipt_path.read_text(encoding="utf-8"))
        contract = mod.verify_operator_contract_receipt(envelope)
        import hashlib as _h  # noqa: PLC0415
        return True, contract, _h.sha256(receipt_path.read_bytes()).hexdigest()
    except Exception as exc:  # noqa: BLE001 -- fail closed, name the reason
        return False, None, str(exc) or "operator contract receipt HMAC does not verify"


def _provenance_mode() -> str:
    """The rollout mode; a box without the module fails CLOSED (enforce).

    PD-004c: the module's own default is enforce, so the missing-module
    fallback must agree. Only an explicit `warn` opts a box out.
    """
    prov = _intake_provenance()
    if prov is not None:
        return prov.provenance_mode()
    raw = str(os.environ.get("PRESENTATION_INTAKE_PROVENANCE") or "").strip().lower()
    return "warn" if raw == "warn" else "enforce"


def _provenance_requester(intake: Dict[str, Any]) -> str:
    """The chat id this run's answers must come from (same rule as PD-015)."""
    chat = str((intake.get("requester") or {}).get("chat_id")
               or intake.get("requester_chat_id") or "").strip()
    if not chat:
        try:
            chat = str(
                _resolve_requester_from_env(intake).get("requester_chat_id") or ""
            ).strip()
        except Exception:  # noqa: BLE001
            chat = ""
    return chat


def _question_ids() -> set:
    ids = set()
    try:
        for q in get_questions(load_question_schema()):
            ids.add(str(q.get("id") or ""))
            ids.add(str(q.get("answer_field") or ""))
    except Exception:  # noqa: BLE001 -- names are cosmetic, never the proof
        pass
    return {q for q in ids if q}


def _provenance_gate(run_dir: Path, ledger: Dict[str, Any],
                     question_ids=None, door: str = "intake") -> int:
    """PD-004b proof at a completion door: 0 continue, 6 refuse.

    A box without intake_provenance.py cannot prove anything -- under
    `enforce` that is a refusal, never a silent pass.
    """
    prov = _intake_provenance()
    if prov is None:
        if _provenance_mode() != "enforce":
            print("  WARN  [INTAKE-PROVENANCE] intake_provenance.py is missing; "
                  "no answer can be proven (mode=warn, not blocking).",
                  file=sys.stderr)
            return 0
        print(json.dumps({
            "status": "unproven",
            "door": door,
            "mode": "enforce",
            "unproven_questions": [],
            "error": "intake_provenance.py is missing; nothing can be proven.",
        }, indent=2))
        return 6
    return prov.apply(
        run_dir, ledger,
        requester_chat=_provenance_requester(read_intake_json(run_dir)),
        question_ids=question_ids if question_ids is not None else _question_ids(),
        door=door)


def _provenance_block_problems(block: Any) -> List[str]:
    """Every answer_provenance entry must name a provenance class.

    A batch record (--sig-record) has to CARRY its provenance: an owner message
    id, an operator-contract digest, or the message in which the client
    accepted a default.
    """
    if not isinstance(block, dict) or not block:
        return ["answer_provenance block is missing from the record"]
    problems: List[str] = []
    for qid in sorted(block):
        entry = block[qid]
        if not isinstance(entry, dict):
            problems.append(f"{qid}: answer_provenance entry is not an object")
            continue
        if (str(entry.get("owner_msg_id") or "").strip()
                or str(entry.get("contract_sha256") or "").strip()
                or (entry.get("defaulted")
                    and str(entry.get("default_accepted_msg_id") or "").strip())):
            continue
        problems.append(f"{qid}: answer_provenance entry carries no owner_msg_id")
    return problems


def cmd_complete(args) -> int:
    """Finalize the intake: write merged intake.json, run SP claim gate,
    mark ledger complete."""
    return _new_cmd_complete(args)
    run_dir = args.run_dir.expanduser().resolve()
    ledger = read_intake_ledger(run_dir)

    if not ledger.get("entries"):
        print(json.dumps({"error": "No intake answers recorded. Run "
                                   "--next / --answer first."}))
        return 1

    # PD-913: --complete may not finalize an interview the turn gate has not
    # finished. --next reports "complete" only when neither the progressive
    # gate nor the residual sweep has a turn left; without this check a
    # caller could skip the walk and --complete wrote intake.json and signed
    # a transcript with required answers (pitch_included) absent. Runs BEFORE
    # anything is written, so a refusal leaves every file as it was.
    _answers = _answer_view(ledger.get("entries", {}))
    _questions = get_questions(load_question_schema())
    _pending = (_first_unanswered_progressive(
                    _questions, _answers, load_preferences())
                or _first_unanswered_residual(_questions, _answers))
    if _pending is not None:
        print(json.dumps({
            "status": "incomplete",
            "error": "the interview is not finished: a turn is still "
                     "unanswered",
            "missing": [_pending["id"]],
        }))
        return 3

    # Merge all answers into intake.json
    entries = ledger.get("entries", {})
    intake = read_intake_json(run_dir)

    # PD-004b: no answer reaches a "complete" intake without proof it came
    # from a message the client sent. Runs BEFORE anything is written, so an
    # `enforce` refusal leaves intake.json and the ledger exactly as they were.
    prov_rc = _provenance_gate(run_dir, ledger, door="--complete")
    if prov_rc:
        return prov_rc

    for store_key, entry in entries.items():
        if isinstance(entry, dict):
            # A commercial-only field skipped because the owner selected an
            # informational deck is not an empty client answer. Keep the
            # provenance marker in the ledger but do not manufacture a root
            # intake value that a later consumer could mistake for supplied
            # content.
            if (entry.get("skipped") and store_key in
                    ("named_methodology", "time_to_result",
                     "NAMED_METHODOLOGY", "TIME_TO_RESULT")):
                continue
            val = entry.get("value")
            if val is not None:
                intake[store_key] = val

    # FIX 30: mirror every captured field into its bank-declared storeTarget
    # location (pre_presentation_capture.* / deck_brief.*). build_deck.py's
    # _intake_provenance_gate reads the SIX mandatory fields from
    # intake.json.pre_presentation_capture, and the pre-FIX-30 chat driver
    # never wrote them (only the interview-app bridge writer did) -- so a
    # driver-run intake failed the gate on a fully-answered interview. This
    # mirrors using the SAME storeTarget table the merged turns annotate, so
    # the chat driver and the app writer now produce the same record shape.
    # Only under the V2 flag: PRESENTATION_INTAKE_V2=0 restores the exact
    # pre-FIX-30 behavior, capture-absence included.
    store_target = {}
    if intake_v2_enabled():
        store_target = load_question_schema().get("storeTarget") or {}
    for field, path in store_target.items():
        entry = entries.get(field)
        if not isinstance(entry, dict):
            continue
        val = entry.get("value")
        if val is None:
            continue
        parts = path.split(".")
        node = intake
        for p in parts[:-1]:
            nxt = node.get(p)
            if not isinstance(nxt, dict):
                nxt = {}
                node[p] = nxt
            node = nxt
        node[parts[-1]] = val

    # Ensure deck_type is set (should already be from derive_legacy_fields)
    if not intake.get("deck_type"):
        ptype = intake.get("presentation_type") or \
                (entries.get("presentation_type", {}).get("value")
                 if isinstance(entries.get("presentation_type"), dict) else
                 entries.get("presentation_type"))
        if ptype:
            try:
                derived = derive_legacy_fields(ptype)
            except ValueError as exc:
                print(json.dumps({"error": str(exc)}))
                return 1
            intake.update(derived)
        else:
            print(json.dumps({"error": "presentation_type was never answered. "
                                       "Cannot derive deck_type."}))
            return 1

    # SP claim gate -- run unconditionally for every deck
    sp_result = _run_sp_claim_gate(run_dir, intake)
    if sp_result:
        print(json.dumps({"error": "SP claim gate failed",
                          "failures": sp_result}))
        return 2

    # fix/deck-type-routing-bypass follow-up: stamp the requester identity
    # (env -> intake.json) so the engine's resolve_intake.py has something to
    # read besides an empty ledger. See _resolve_requester_from_env() above.
    # PD-TEST-049: _stamp_requester() also mirrors it into the NESTED
    # `requester` object the engine's own --new reads -- this run's real
    # consumer, because the launcher passes THIS file straight to --intake.
    _stamp_requester(intake)

    # Mark interview_confirmed
    intake["interview_confirmed"] = True
    intake["interview_completed_at"] = \
        datetime.now(timezone.utc).isoformat()
    write_intake_json(run_dir, intake)

    # FAULT-22 fix (2026-08-20): build the signed driver-envelope transcript
    # on EVERY completion path -- not only via the separate 8-Sacred-
    # Questions signature pass's _sig_finalize(). Before this fix, --complete
    # never called a signer at all: it only merged answers into intake.json
    # and flipped ledger flags, so a signature deck driven the obvious way
    # (--next / --answer / --complete, never the separate --signature pass)
    # produced a bare-list transcript with no driver envelope, and
    # P-SP-INTAKE-TRACE could never pass for it. This calls the SAME shared
    # signer _sig_finalize() now also calls (_finalize_transcript_envelope --
    # itself built on intake_trace_check.build_driver_envelope(), never a
    # local reimplementation), so the two completion paths can never drift.
    # Built for every deck_type, not just signature_presentation, so the
    # transcript's provenance is always true regardless of which gate happens
    # to check it today. PD-011 (this unit): a --complete that cannot sign is
    # now BLOCKED (exit 5, ledger never marked complete, no transcript
    # written) instead of failing soft. The old fail-soft posture let a run
    # reach the build door with an unsigned transcript; the door then refused
    # it with a message that never said the signer was missing. The refusal
    # names the cause and every path that was searched.
    envelope, envelope_warning = _finalize_transcript_envelope(run_dir)
    if envelope is None:
        _signer, searched = _import_skill51_module("intake_trace_check")
        if _signer is None:
            error = ("The interview transcript could not be signed because "
                     "Skill 51 (51-signature-presentation/scripts/"
                     "intake_trace_check.py) was not found. The build door "
                     "will refuse this run. Install or update Skill 51, then "
                     "run --complete again.")
        else:
            # The signer resolved, so the only other way to get no envelope
            # is an empty turn log -- state that cause, never blame Skill 51.
            error = ("The interview transcript could not be signed because no "
                     "interview turns were recorded for this run. Answer the "
                     "intake with --answer first, then run --complete again.")
        print(json.dumps({"status": "blocked", "error": error,
                          "searched": searched}, indent=2))
        return 5
    if envelope_warning:
        print(f"  WARN  {envelope_warning}", file=sys.stderr)

    # Mark ledger complete
    ledger["status"] = "complete"
    ledger["complete"] = True
    ledger["completed_at"] = datetime.now(timezone.utc).isoformat()
    write_intake_ledger(run_dir, ledger)

    result = {
        "status": "complete",
        "deck_type": intake.get("deck_type"),
        "creation_mode": intake.get("creation_mode"),
        "presentation_type": intake.get("presentation_type"),
        "intake_path": str(run_dir / "working" / "copy" / "intake.json"),
        "intake_transcript_signed": envelope is not None,
    }
    print(json.dumps(result, indent=2))
    return 0


def _run_sp_claim_gate(run_dir: Path,
                       intake: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Run the SP claim gate unconditionally. Returns list of (code, reason)
    failures, or empty list on pass.

    If sp_intake.json is present but deck_type != signature_presentation,
    fail-closed AF-SP-TYPE-UNDECLARED. A non-signature deck with no SP signal
    passes untouched."""
    sp_intake = run_dir / "working" / "copy" / "sp_intake.json"
    declared = intake.get("deck_type") == "signature_presentation"

    if sp_intake.is_file() and not declared:
        return [("AF-SP-TYPE-UNDECLARED",
                 f"working/copy/sp_intake.json is present but intake.json "
                 f"does not declare deck_type == signature_presentation "
                 f"(declared={intake.get('deck_type')!r}). A signature "
                 f"presentation must declare its type -- omitting the magic "
                 f"word makes every SP gate no-op.")]

    return []


# ---------------------------------------------------------------------------
# SIGNATURE mode -- turn-gate with 8 Sacred Questions + frame selection
# ---------------------------------------------------------------------------
SP_EIGHT_QUESTIONS_SPEC: Optional[Dict[str, Any]] = None


def _skill51_helper_candidates(mod_name: str) -> List[Path]:
    """The ONE helper search (Z15/B3), shared by _import_skill51_module and
    _run_prove_sp_intake. Order: the same scripts package, then a declared
    sibling source (51-signature-presentation/scripts) at each ancestor of
    SCRIPTS_DIR — the supported development layout where both trees are siblings
    at the repo root — then the bound installation's skills dir.

    Never Path.home()/.openclaw unconditionally: an unbound home directory is
    another client's installation, which this process has no permission to read.
    The bound root is $OPENCLAW_ROOT/$OC_ROOT/$OC_CONFIG when pinned, else
    /data/.openclaw for a real container, else $HOME/.openclaw — the same rule
    presentation-resolve-scripts.sh and oc_paths.root() use."""
    cands = [SCRIPTS_DIR / (mod_name + ".py")]
    cands += [anc / "51-signature-presentation" / "scripts" / (mod_name + ".py")
              for anc in SCRIPTS_DIR.parents]
    for _base in _bound_roots():
        cands.append(_base / "skills" / "51-signature-presentation" / "scripts" / (mod_name + ".py"))
        cands.append(_base / "workspace" / "skills" / "51-signature-presentation" / "scripts" / (mod_name + ".py"))
    return cands


def _bound_roots() -> List[Path]:
    """The bound client root(s) this process may read, in one place. Explicit
    pins first; a real /data/.openclaw is the container/VPS marker; the home
    root is the native install. A pinned root REPLACES the home root rather
    than adding to it — a pin is a statement about which installation is ours."""
    roots: List[Path] = []
    for _name in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
        _v = os.environ.get(_name, "")
        if not _v:
            continue
        _p = Path(os.path.expanduser(_v))
        # A pin may name the root or the .openclaw dir inside its parent.
        if (_p / "openclaw.json").is_file() or (_p / "workspace").is_dir():
            roots.append(_p)
        elif (_p / ".openclaw" / "openclaw.json").is_file():
            roots.append(_p / ".openclaw")
        else:
            roots.append(_p)
        break
    if roots:
        return roots
    if Path("/data/.openclaw").is_dir():
        return [Path("/data/.openclaw")]
    return [Path.home() / ".openclaw"]


def _import_skill51_module(mod_name: str):
    """Lazily import a Skill-51 module (prove_sp_intake / intake_trace_check) by
    file, same candidate-path search _run_prove_sp_intake already uses below.
    Returns a 2-tuple ``(module_or_None, searched_paths)``. The paths are every
    candidate this search actually tried, in order, so a caller that has to
    refuse (PD-011: --complete with no signer) can name them instead of telling
    the operator to guess. Used so the driver signs turn-ledger/transcript
    provenance with the EXACT SAME canonicalization + key the prover verifies
    with -- never a hand-rolled reimplementation that could silently drift.

    FAULT-22 follow-up (2026-08-20): candidate list widened to walk every
    ancestor of SCRIPTS_DIR (mirrors build_deck.py's _sp_prover(), which was
    already more robust than this) -- a plain repo/worktree checkout
    (23-ai-workforce-blueprint/ and 51-signature-presentation/ as SIBLING
    top-level dirs) sits more than 2 levels apart from this file and the old
    fixed-depth candidates never resolved it, silently falling through to
    "module not found" outside a materialized/installed layout."""
    from importlib import util as importlib_util
    cands = _skill51_helper_candidates(mod_name)
    for cand in cands:
        if cand.is_file():
            try:
                spec = importlib_util.spec_from_file_location(mod_name, cand)
                mod = importlib_util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod, [str(c) for c in cands]
            except Exception:
                continue
    return None, [str(c) for c in cands]


# ---------------------------------------------------------------------------
# FAULT-22 fix (2026-08-20): the ONE shared signer both cmd_complete() and
# _sig_finalize() call. Previously ONLY _sig_finalize() -- reachable exclusively
# through the SEPARATE --signature --sig-next/--sig-answer 8-Sacred-Questions
# pass -- ever built the signed driver envelope; a standard --complete (the
# obvious path: --next / --answer / --complete) never did, so P-SP-INTAKE-TRACE
# could never pass for a signature deck completed that way. Extracting the
# logic here (rather than duplicating a second signer in cmd_complete) means
# the two completion paths use byte-identical signing and can never drift.
# ---------------------------------------------------------------------------
def _transcript_qid_sequence(turns: List[Dict[str, Any]]) -> List[str]:
    """Strictly-ordered, non-duplicated qid sequence from the raw turn log's
    first-surfaced order -- the SAME dedup _sig_finalize always did inline
    (FIX-3-COMPLETION), now the ONE place both completion paths derive it so
    they can never disagree on the shape intake_trace_check.
    check_driver_provenance() requires."""
    seen: set = set()
    seq: List[str] = []
    for t in turns:
        q = t.get("qid") if isinstance(t, dict) else None
        if q and q not in seen:
            seen.add(q)
            seq.append(q)
    return seq


def _build_signed_transcript_envelope(
        raw_turns: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Sign `raw_turns` into a driver envelope using intake_trace_check.py's
    OWN build_driver_envelope() -- never a local reimplementation -- so the
    signature this driver writes is byte-identical to what the checker
    recomputes. Returns (envelope, None) on success, or (None, warning) when
    there is nothing to sign (empty raw_turns -- an intake with no recorded
    Q&A has nothing to attest to) or the signing module cannot be found
    (fail-soft, matching _sig_finalize's pre-existing posture: a missing
    skill-51 install degrades to a loud warning, never a crash of --complete
    /--answer)."""
    if not raw_turns:
        return None, None
    mod, _searched = _import_skill51_module("intake_trace_check")
    if mod is None:
        return None, (
            "51-signature-presentation/scripts/intake_trace_check.py could not "
            "be located -- no signed driver envelope was built for this "
            "intake. P-SP-INTAKE-TRACE will fail-closed with AF-INTAKE-BATCH "
            "at build time for a signature_presentation deck until skill 51 "
            "is installed next to deck-intake-driver.py.")
    qid_sequence = _transcript_qid_sequence(raw_turns)
    envelope = mod.build_driver_envelope(qid_sequence, raw_turns)
    return envelope, None


def _finalize_transcript_envelope(
        run_dir: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Read the append-only raw turn log, sign it, and write the ONE
    canonical envelope to working/interview/intake_transcript.json --
    ALWAYS a full regeneration from the raw log via write_intake_transcript(),
    NEVER a read-modify-write of the envelope file itself (that read-modify-
    write against the same path was FAULT-21's root cause). Returns
    (envelope_or_None, warning_or_None); the envelope is written to disk only
    when one was actually built (raw_turns non-empty and the signer resolved)."""
    raw_turns = read_intake_transcript_raw(run_dir)
    envelope, warning = _build_signed_transcript_envelope(raw_turns)
    if envelope is not None:
        write_intake_transcript(run_dir, envelope)
    return envelope, warning


# FIX-3-COMPLETION (live run pj_34a56a26caca04532ec6e9cba6, 2026-08-18): FIX-3's
# own comment in intake_trace_check.py names two producer-side functions this
# driver was documented to carry -- _transcript_sign_payload() (driver_signature
# over {"qid_sequence":...,"turns":...}) and a matching turn_ledger_provenance
# builder for prove_sp_intake.py's AF-SP-INTAKE-UNPACED gate -- but neither was
# ever implemented here. Every signature intake this driver ever finalized
# therefore produced a bare-list transcript with no driver envelope and an
# sp_intake.json with no turn_ledger_provenance: P-SP-INTAKE-TRACE and (post
# 2026-08-15 grace window) P-SP-INTAKE could never pass for ANY signature deck
# run through the sanctioned tool. _sig_answer/_sig_finalize below now build
# both real, using the provers' own signing functions (never a local
# reimplementation) so the signature is byte-identical to what gets verified.

# PD-001 (decision D-7 default): QUICK and IN-DEPTH ask the SAME eight
# questions. The choice now names what actually differs (answer length, one
# follow-up per answer) instead of promising a shorter interview. ONE literal,
# used both by _sig_next's question and by _sp_bank_prompt's transcript turn,
# so the two can never drift out of byte-identity.
_SP_MODE_PROMPT = (
    "Would you like the QUICK interview or the IN-DEPTH interview? Both ask "
    "the same 8 questions, one at a time. QUICK takes short answers. IN-DEPTH "
    "adds one follow-up after each answer so the talk sounds more like you.")

# PD-001 step 3: the one optional IN-DEPTH follow-up after q3/q4/q5/q7.
_SP_FOLLOWUP_QIDS = ("q3", "q4", "q5", "q7")
_SP_FOLLOWUP_IDS = tuple(q + "_more" for q in _SP_FOLLOWUP_QIDS)
_SP_FOLLOWUP_PROMPT = (
    'Anything you want to add to that before we move on? Say "no" to keep '
    'going.')

_SP_BANK_PROMPTS_CACHE: Optional[Dict[str, str]] = None


def _sp_bank_prompt(qid: str) -> str:
    """The exact prompt text shown for `qid` -- q1..q8 from the bank spec,
    sp_mode/signature_frame from the same literal strings _sig_next/
    _emit_frame_question already show the owner. Must stay byte-identical to
    those so intake_trace_check.py's verbatim-bank-prompt match resolves the
    turn to exactly one question id."""
    global _SP_BANK_PROMPTS_CACHE
    if _SP_BANK_PROMPTS_CACHE is None:
        spec = _load_sp_spec()
        _SP_BANK_PROMPTS_CACHE = {sq["id"]: sq.get("prompt", "") for sq in spec.get("questions", [])}
        _SP_BANK_PROMPTS_CACHE["sp_mode"] = _SP_MODE_PROMPT
        # PD-016: the frame prompt is the spec's own text, never a literal.
        _SP_BANK_PROMPTS_CACHE["signature_frame"] = \
            _frame_selection_spec().get("prompt", "")
        # PD-001: an IN-DEPTH follow-up turn is a real assistant turn in the
        # transcript, so it must carry the exact prompt _sig_next emitted.
        for _fq in _SP_FOLLOWUP_QIDS:
            _SP_BANK_PROMPTS_CACHE[_fq + "_more"] = _SP_FOLLOWUP_PROMPT
    return _SP_BANK_PROMPTS_CACHE.get(qid, qid)


def _load_sp_spec() -> Dict[str, Any]:
    """Lazily load the SACRED 8 Questions spec."""
    global SP_EIGHT_QUESTIONS_SPEC
    if SP_EIGHT_QUESTIONS_SPEC is not None:
        return SP_EIGHT_QUESTIONS_SPEC
    # Try known paths
    cands = [
        DEPT_ROOT / "51-signature-presentation" / "intake" / "sp-8-questions.json",
        SCRIPTS_DIR.parent.parent / "51-signature-presentation" / "intake" / "sp-8-questions.json",
        Path.home() / ".openclaw" / "skills" / "51-signature-presentation" / "intake" / "sp-8-questions.json",
    ]
    # FIX 19 repair: this mirror lives at
    # 23-ai-workforce-blueprint/templates/role-library/presentations/scripts/,
    # so the hard-coded spots never cover a plain repo checkout, where skill 51
    # sits at the REPO ROOT (51-signature-presentation/intake/...). Walk up from
    # this script and check each ancestor for the spec. Bounded so a missing
    # spec still fails fast.
    _d = SCRIPTS_DIR.resolve()
    for _ in range(10):
        _cand = _d / "51-signature-presentation" / "intake" / "sp-8-questions.json"
        if _cand not in cands:
            cands.append(_cand)
        _d = _d.parent
    # FIX 19: also honor the deployment env roots — the canonical driver runs from
    # repo checkouts and skill installs the three hard-coded spots never cover.
    _skills_dir = (os.environ.get("OC_SKILLS_DIR") or "").strip()
    _oc_root = (os.environ.get("OPENCLAW_ROOT") or "").strip()
    if _skills_dir:
        cands.append(Path(_skills_dir) / "51-signature-presentation" / "intake" / "sp-8-questions.json")
    if _oc_root:
        cands.append(Path(_oc_root) / "51-signature-presentation" / "intake" / "sp-8-questions.json")
    for cand in cands:
        if cand.is_file():
            with open(cand, "r", encoding="utf-8") as fh:
                SP_EIGHT_QUESTIONS_SPEC = json.load(fh)
            return SP_EIGHT_QUESTIONS_SPEC
    # FIX 19: fail closed. The old embedded fallback silently ran an invented
    # 3-question bank (sp_q1..sp_q3) with exit 0 — an interview the Sacred 8
    # Questions spec never authorized. There is no embedded fallback anymore:
    # a missing spec is a fatal configuration error.
    print(
        "FATAL [FIX 19]: sp-8-questions.json not found in any known location "
        "(checked: " + ", ".join(str(c) for c in cands) + "). "
        "Set OC_SKILLS_DIR or OPENCLAW_ROOT to the skills/deploy root, or run "
        "from a repo checkout containing "
        "51-signature-presentation/intake/sp-8-questions.json. "
        "The driver refuses to invent a question bank.",
        file=sys.stderr,
    )
    sys.exit(3)


def _frame_selection_spec() -> Dict[str, Any]:
    """PD-016: the spec's `frame_selection_question` block, or {} when the
    spec lacks it. ONE source for both the emitted question and the
    transcript bank prompt, so the two can never drift out of byte-identity."""
    block = _load_sp_spec().get("frame_selection_question")
    return block if isinstance(block, dict) else {}


def cmd_signature(args) -> int:
    """SIGNATURE mode entry. With --sig-next: return the choice-first offer
    (QUICK vs IN-DEPTH). With --sig-answer ID TEXT: record one answer. With
    --sig-record:
    assemble pre-gathered answers into one atomic record and run prove_sp_intake.

    Legacy bare --signature (no subcommand): returns a pointer to use the
    turn-gate. The old escape hatch that dumped the full payload is gone."""
    run_dir = args.run_dir.expanduser().resolve()

    # Fix 7 (C1): --signature combined with the STANDARD-mode --next / --answer
    # flags is a caller error -- the signature turn-gate is --sig-next /
    # --sig-answer. Fail closed with a message naming the right flag instead of
    # silently ignoring the legacy flag (old behavior: exit 0, answer dropped).
    if getattr(args, 'next', False):
        print(json.dumps({
            "status": "error",
            "message": "with --signature, use --sig-next (not --next): "
                       "deck-intake-driver.py --run-dir <RUN_DIR> --signature --sig-next",
        }))
        return 2
    if getattr(args, 'answer', None):
        print(json.dumps({
            "status": "error",
            "message": "with --signature, use --sig-answer ID TEXT (not --answer): "
                       "deck-intake-driver.py --run-dir <RUN_DIR> --signature "
                       '--sig-answer <ID> "<TEXT>"',
        }))
        return 2

    if getattr(args, 'sig_next', False):
        return _sig_next(run_dir)
    if getattr(args, 'sig_answer', None):
        # sig_answer is a list of [question_id, text] from nargs=2
        sig_answer_val = args.sig_answer
        if isinstance(sig_answer_val, list) and len(sig_answer_val) == 2:
            origin = getattr(args, 'sig_origin', None) or "client"
            return _sig_answer(run_dir, sig_answer_val[0], sig_answer_val[1],
                               origin=origin,
                               owner_msg_id=getattr(args, 'owner_msg_id', None))
        else:
            print(json.dumps({"error": "--sig-answer requires ID and TEXT"}))
            return 2
    if getattr(args, 'sig_confirm', None):
        return _sig_confirm(run_dir, args.sig_confirm,
                            confirmed=bool(getattr(args, 'sig_confirmed', False)))
    if getattr(args, 'sig_record_file', None):
        return _sig_record(run_dir, args.sig_record_file)
    if getattr(args, 'sig_plan', False):
        return _sig_plan()

    # Bare --signature: pointer to turn-gate
    print(json.dumps({
        "status": "use_turn_gate",
        "next_command": "deck-intake-driver.py --signature --sig-next --run-dir <RUN_DIR>",
        "message": "The signature intake is a turn-gate interview. Use "
                   "--sig-next to get the first question (choice-first: QUICK "
                   "vs IN-DEPTH), then --sig-answer ID TEXT to record each "
                   "response. The old batch-dump "
                   "escape hatch is removed -- a batch is AF-INTAKE-BATCH.",
    }))
    return 0


def _sig_next(run_dir: Path) -> int:
    """Emit the next signature question."""
    ledger = read_intake_ledger(run_dir)
    sp_entries = ledger.get("sp_entries", {})

    # Step 1: choice-first -- QUICK vs IN-DEPTH
    if "sp_mode" not in sp_entries:
        print(json.dumps({
            "question_id": "sp_mode",
            "prompt": _SP_MODE_PROMPT,
            "kind": "enum",
            "allowed_values": ["QUICK", "IN-DEPTH"],
            "value_labels": {"QUICK": "QUICK (short answers)",
                             "IN-DEPTH": "IN-DEPTH (one follow-up per answer)"},
            "required": True,
        }))
        return 0

    mode = sp_entries.get("sp_mode", {}).get("value", "IN-DEPTH") \
        if isinstance(sp_entries.get("sp_mode"), dict) else "IN-DEPTH"

    # PD-001 (decision D-7 default): BOTH modes walk the eight questions, then
    # the frame question. The old QUICK branch skipped the Sacred 8 outright,
    # so a "quick" signature deck was assembled from a frame answer alone while
    # the driver reported success. The only difference between the modes is
    # answer length and the one optional IN-DEPTH follow-up below.
    spec = _load_sp_spec()
    sp_questions = spec.get("questions", [])

    for sq in sp_questions:
        sqid = sq["id"]
        if sqid not in sp_entries:
            print(json.dumps({
                "question_id": sqid,
                "prompt": sq.get("prompt", ""),
                "kind": sq.get("kind", "text"),
                "required": sq.get("required", True),
                "help": sq.get("help", ""),
            }))
            return 0
        # IN-DEPTH: one optional follow-up after q3/q4/q5/q7. Stored under
        # "<qid>_more" in sp_entries; it is never one of the eight required
        # answers and never enters the answers/answer_provenance record.
        more_id = sqid + "_more"
        if mode == "IN-DEPTH" and sqid in _SP_FOLLOWUP_QIDS \
                and more_id not in sp_entries:
            print(json.dumps({
                "question_id": more_id,
                "prompt": _SP_FOLLOWUP_PROMPT,
                "kind": "text",
                "required": False,
                "help": "Optional. Answer with what you want to add, or say "
                        "\"no\" to keep going.",
            }))
            return 0

    # After all 8 Questions: frame selection
    if "signature_frame" not in sp_entries:
        return _emit_frame_question()

    return _sig_finalize(run_dir, ledger, sp_entries)


def _emit_frame_question() -> int:
    """Emit the frame-selection question, using the spec's own wording.

    PD-016: prompt, allowed_values, value_labels and help come verbatim from
    `frame_selection_question` in sp-8-questions.json. No invented text -- a
    spec without that block is a fatal configuration error (exit 3).
    """
    frame_q = _frame_selection_spec()
    if not frame_q:
        print(json.dumps({
            "status": "error",
            "error": "frame question spec missing",
        }))
        return 3
    print(json.dumps({
        "question_id": "signature_frame",
        "prompt": frame_q["prompt"],
        "kind": frame_q.get("kind", "enum"),
        "allowed_values": frame_q.get("allowed_values", []),
        "value_labels": frame_q.get("value_labels", {}),
        "required": frame_q.get("required", True),
        "help": frame_q.get("help", ""),
    }))
    return 0


_OWNER_TEXT_WS = re.compile(r"\s+")

def _normalize_owner_text(text: str) -> str:
    """One normalization for BOTH sides of the owner-message proof: collapse
    whitespace, strip, casefold. Punctuation stays significant."""
    return _OWNER_TEXT_WS.sub(" ", str(text or "")).strip().casefold()

def _prove_owner_message(run_dir: Path, owner_msg_id: str,
                         text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Prove one `--owner-msg-id` against the message the client really sent.

    PD-015: the id proves the answer DIRECTLY only when the message
    (1) exists, (2) came from THIS run's requester, and (3) carries the same
    normalized text as the answer. The resolver is PD-004a's
    `presentation_job.approvals.resolve_owner_message` -- this unit only
    calls it. A box without that module (or without a record of the text)
    cannot prove anything, so the answer stays unconfirmed.

    Returns (row, reason) where reason is one of 'proven', 'text_mismatch',
    'no_resolver', 'unresolved', 'no_requester', 'other_chat'. Only 'proven'
    carries a row."""
    try:
        from presentation_job.approvals import resolve_owner_message  # noqa: PLC0415
    except Exception:  # noqa: BLE001 -- absent dependency is "cannot prove"
        return None, "no_resolver"
    try:
        row = resolve_owner_message(owner_msg_id, run_dir)
    except Exception:  # noqa: BLE001 -- a resolver failure proves nothing
        return None, "unresolved"
    if not isinstance(row, dict):
        return None, "unresolved"
    if (_normalize_owner_text(row.get("text"))
            != _normalize_owner_text(text)):
        return None, "text_mismatch"
    intake = read_intake_json(run_dir)
    requester_chat = str(intake.get("requester_chat_id") or "").strip()
    if not requester_chat:
        requester_chat = str(
            _resolve_requester_from_env(intake).get("requester_chat_id") or ""
        ).strip()
    if not requester_chat:
        return None, "no_requester"
    if str(row.get("chat_id") or "").strip() != requester_chat:
        return None, "other_chat"
    return row, "proven"

def _sig_answer(run_dir: Path, qid: str, text: str,
                origin: str = "client",
                owner_msg_id: Optional[str] = None) -> int:
    """Record one signature answer and return the next question.

    CONTENT-PROVENANCE contract (2026-08-27 live defect: 2 of 8 answers on a
    passing record were AUTHORED BY THE SYSTEM): every recorded answer carries
    the caller-declared `origin` — "client" (the text is the client's own
    words as received) or "agent_authored" (an operator/agent drafted it).
    An agent-authored answer is a VISIBLY-MARKED DRAFT: it is recorded with
    confirmed_by_client=False, and prove_sp_intake.py's AF-SP-PROVENANCE gate
    refuses it until the client confirms it via --sig-confirm. The flag is a
    DECLARATION by the caller, not proof — the proof is the --sig-confirm
    quote-back step, which is the only thing that can flip
    confirmed_by_client to True (origin stays visible either way).

    PD-015: when --owner-msg-id is supplied, PD-004a's resolver must PROVE the
    message exists, came from this run's requester, and carries this answer's
    text. Proven → the answer is recorded as confirmed_by_client=True,
    confirmation="direct", owner_msg_id=... (the client typed it themselves;
    no quote-back is needed). An id whose text differs is a caller error
    (exit 1, nothing stored). An id that cannot be resolved stays unconfirmed
    and takes the quote-back path — "cannot resolve" is never treated as
    proven."""
    ledger = read_intake_ledger(run_dir)
    # FAULT-21 sibling fix: capture completion state BEFORE this call flips
    # ledger["status"] back to "in_progress" below. _sig_finalize() (reached
    # via the normal walk once every required question is present again) will
    # rebuild the envelope from scratch anyway, but a caller answering one
    # NEW post-completion bank question and stopping there (never reaching
    # finalize again in this call) must not leave the signed envelope stale
    # -- re-sign it immediately, same guarantee cmd_answer now gives.
    already_complete = bool(ledger.get("complete")) or ledger.get("status") == "complete"
    sp_entries = ledger.get("sp_entries", {})

    if origin not in ("client", "agent_authored"):
        print(json.dumps({"error": f"Invalid origin {origin!r}. "
                                   f"Must be 'client' or 'agent_authored'."}))
        return 2

    # Validate frame selection
    if qid == "signature_frame":
        allowed = ["rulebook", "vault", "quest", "original"]
        if text.strip() not in allowed:
            print(json.dumps({"error": f"Invalid frame {text!r}. "
                                       f"Must be one of: {allowed}"}))
            return 1

    # PD-015: an owner message id is a CLAIM until the resolver proves it.
    # A mismatch in text is a hard caller error (nothing stored); anything
    # the resolver cannot prove leaves the answer on the quote-back path.
    owner_proven = False
    if owner_msg_id:
        _row, _reason = _prove_owner_message(run_dir, str(owner_msg_id), text)
        if _reason == "text_mismatch":
            print(json.dumps({
                "status": "error",
                "question_id": qid,
                "owner_msg_id": str(owner_msg_id),
                "message": "the owner message id does not carry this "
                           "answer's text; nothing was stored.",
            }))
            return 1
        owner_proven = _reason == "proven"
        if not owner_proven:
            print(f"  WARN  [OWNER-MSG-UNPROVEN] --owner-msg-id "
                  f"{owner_msg_id!r} for {qid} was not proven ({_reason}); "
                  "the answer stays unconfirmed and needs the quote-back "
                  "step (--sig-confirm).", file=sys.stderr)

    asked_at = datetime.now(timezone.utc).isoformat()
    # CONTENT-PROVENANCE: the answer entry records WHO the words came from and
    # whether the client has confirmed them. --sig-confirm sets
    # confirmed_by_client=True after reading the answer back to the client
    # (confirmation="quote_back"); PD-015's proven owner message sets it
    # directly (confirmation="direct") because the client typed the words
    # themselves. A fresh --sig-answer otherwise (re)opens unconfirmed, so an
    # edited answer can never ride a confirmation captured for older wording.
    sp_entries[qid] = {"value": text.strip(), "validated": True,
                       "source": "deck-intake-driver --signature",
                       "origin": origin,
                       "confirmed_by_client": owner_proven,
                       "confirmation": "direct" if owner_proven else None,
                       "answered_at": asked_at}
    if owner_proven:
        sp_entries[qid]["owner_msg_id"] = str(owner_msg_id)
    ledger["sp_entries"] = sp_entries
    ledger["status"] = "in_progress"
    ledger["updated_at"] = asked_at
    if origin == "agent_authored":
        print("  NOTICE  [AGENT-AUTHORED-DRAFT] this answer was recorded with "
              f"origin='agent_authored' (qid={qid}) -- the text was NOT typed "
              "by the client. It is a visibly-marked draft: it will carry "
              "confirmed_by_client=false into sp_intake.json and AF-SP-"
              "PROVENANCE will refuse the record until the client confirms it "
              f"via: deck-intake-driver.py --run-dir <RUN_DIR> --sig-confirm {qid}",
              file=sys.stderr)

    # FIX-3-COMPLETION: the driver's own turn-gate stamp (per-question turn id +
    # asked_at/validated_at), one entry per question actually surfaced through
    # THIS turn gate -- required for prove_sp_intake.py's AF-SP-INTAKE-UNPACED
    # (turn_ledger_provenance) and never faked by hand (see module docstring
    # above _sp_bank_prompt).
    turn_log = ledger.setdefault("sp_turn_log", [])
    turn_log.append({"question_id": qid, "turn": len(turn_log) + 1,
                     "asked_at": asked_at,
                     "validated_at": datetime.now(timezone.utc).isoformat()})
    write_intake_ledger(run_dir, ledger)

    # Append BOTH the assistant's exact bank-prompt turn and the owner's answer
    # turn -- a real one-question-per-turn conversation has both sides, and
    # intake_trace_check.py's verbatim-prompt match needs the assistant turn's
    # text to be byte-identical to the bank prompt to resolve to exactly one
    # question id (never a multi-question-per-turn false positive).
    #
    # PD-001: an IN-DEPTH follow-up (<qid>_more) is NOT a bank question. Its
    # answer is stored in sp_entries (and in the turn log) only; the signed
    # transcript envelope stays the bank's eight questions, which is the shape
    # intake_trace_check.py resolves turn by turn.
    #
    # FAULT-21 sibling fix: this now appends to the RAW turn log, never the
    # signed envelope file itself -- same hazard, same fix as cmd_answer's
    # (see write_intake_transcript()'s docstring).
    if qid not in _SP_FOLLOWUP_IDS:
        raw_turns = read_intake_transcript_raw(run_dir)
        raw_turns.append({"role": "assistant", "text": _sp_bank_prompt(qid), "qid": qid})
        raw_turns.append({"role": "owner", "text": text.strip(), "qid": qid})
        write_intake_transcript_raw(run_dir, raw_turns)

    if already_complete:
        _envelope, _warning = _finalize_transcript_envelope(run_dir)
        print("  NOTICE  [POST-COMPLETION-APPEND] this signature answer was "
              "recorded after the signature intake already completed. The "
              "signed driver envelope at working/interview/"
              "intake_transcript.json was RE-SIGNED to include this new turn "
              "-- provenance was preserved and extended, never overwritten.",
              file=sys.stderr)
        if _warning:
            print(f"  WARN  {_warning}", file=sys.stderr)

    return _sig_next(run_dir)


def _sig_confirm(run_dir: Path, qid: str, confirmed: bool = False) -> int:
    """QUOTE-BACK CONFIRMATION (2026-08-27 content-provenance contract): read
    the recorded answer for `qid` back VERBATIM and mark it confirmed by the
    client. The operator/agent running the driver relays the quoted text to
    the client and re-runs this command with --confirmed once (and only once)
    the client has actually seen and approved their own words. The no-flag
    first leg prints the quote and exits with the answer STILL UNCONFIRMED
    (fail-closed by construction: nothing here confirms on the client's
    behalf — a confirmation requires a second, explicit --confirmed call).

    The confirmation mode is recorded as 'quote_back'. The gate also accepts
    'direct' (the client voiced/typed the answer themselves): PD-015 stamps it
    from --sig-answer only when --owner-msg-id is PROVEN to be the client's own
    message carrying this exact text. This quote-back step is therefore needed
    only for answers the client did not type themselves."""
    ledger = read_intake_ledger(run_dir)
    sp_entries = ledger.get("sp_entries", {})
    entry = sp_entries.get(qid)

    if not isinstance(entry, dict) or "value" not in entry:
        print(json.dumps({"error": f"No recorded answer for {qid!r} -- nothing "
                                   f"to confirm. Use --sig-answer {qid} <text> first."}))
        return 1

    value = str(entry.get("value") or "")

    if not confirmed:
        # First leg: emit the verbatim quote-back and STOP, unconfirmed.
        print(json.dumps({
            "quote_back": True,
            "question_id": qid,
            "client_text": value,
            "origin": entry.get("origin", "client"),
            "confirmed_by_client": bool(entry.get("confirmed_by_client")),
            "message": "Read this answer back to the client verbatim. Re-run with "
                       "--confirmed ONLY after the client approves their own words: "
                       "deck-intake-driver.py --run-dir <RUN_DIR> --sig-confirm "
                       f"{qid} --confirmed",
        }, indent=2))
        return 0

    entry["confirmed_by_client"] = True
    entry["confirmation"] = "quote_back"
    entry["confirmed_at"] = datetime.now(timezone.utc).isoformat()
    ledger["sp_entries"] = sp_entries
    ledger["updated_at"] = entry["confirmed_at"]
    write_intake_ledger(run_dir, ledger)
    if entry.get("origin") == "agent_authored":
        print("  NOTICE  [AGENT-AUTHORED-CONFIRMED] the client confirmed the "
              f"agent-authored draft for {qid} via quote-back. The record will "
              "carry origin='agent_authored' with confirmed_by_client=true -- "
              "the provenance stays visible, but NOTE: prove_sp_intake.py's "
              "AF-SP-PROVENANCE gate still refuses an agent-authored answer. "
              "Have the client re-answer with --sig-answer --origin client "
              "(or accept that this record must be re-assembled from client "
              "answers only).", file=sys.stderr)
    print(json.dumps({
        "confirmed": True,
        "question_id": qid,
        "client_text": value,
        "origin": entry.get("origin", "client"),
        "confirmation": "quote_back",
        "confirmed_at": entry["confirmed_at"],
    }, indent=2))
    return 0


def _sig_finalize(run_dir: Path, ledger: Dict[str, Any],
                  sp_entries: Dict[str, Any]) -> int:
    """Assemble the ONE atomic record, write sp_intake.json, run prove_sp_intake."""
    # PD-004b: the same proof guards the signature door, before any record is
    # written. Under `enforce` an unproven answer refuses with exit 6 and the
    # ledger keeps its in-progress state.
    _prov_view = dict(ledger)
    _prov_view["sp_entries"] = sp_entries
    _prov_rc = _provenance_gate(
        run_dir, _prov_view,
        question_ids={str(sq.get("id")) for sq in
                      _load_sp_spec().get("questions", []) if sq.get("id")},
        door="--signature")
    if _prov_rc:
        return _prov_rc

    mode_value = (sp_entries.get("sp_mode", {}).get("value", "IN-DEPTH")
                 if isinstance(sp_entries.get("sp_mode"), dict)
                 else sp_entries.get("sp_mode", "IN-DEPTH"))
    frame_value = (sp_entries.get("signature_frame", {}).get("value")
                  if isinstance(sp_entries.get("signature_frame"), dict)
                  else sp_entries.get("signature_frame"))
    commit_id = "rec_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")

    # Build the atomic record. "mode" stays the interview DEPTH (QUICK/IN-DEPTH)
    # -- prove_sp_routing.py's P-SP-CLAIM gate (one phase earlier) requires it.
    # "delivery.mode" is the SEPARATE record-commit-mode signal prove_sp_intake.py's
    # AF-SP-8Q-SPLIT actually means ("the assembled RECORD's atomic-commit mode, NOT
    # a batch of questions" -- its own docstring); FIX-3-COMPLETION above namespaces
    # it so the two never collide on one key (see prove_sp_intake._resolve_mode).
    record = {
        "deck_type": "signature_presentation",
        "committed_at": datetime.now(timezone.utc).isoformat(),
        "record_committed_atomically": True,
        "record_commit_ids": commit_id,
        "one_block": True,
        "mode": mode_value,
        "delivery": {"mode": "one_block", "record_committed_atomically": True,
                    "asked_all_at_once": True},
        "signature_frame": frame_value,
    }

    # Add the 8 Questions -- both the RUNTIME "answers" shape prove_sp_intake.py's
    # evaluate() actually reads (_missing_questions/_evaluate_turn_pacing) and the
    # flat top-level keys older/other readers in this codebase use. Same values,
    # never re-typed.
    spec = _load_sp_spec()
    answers: Dict[str, str] = {}
    for sq in spec.get("questions", []):
        sqid = sq["id"]
        entry = sp_entries.get(sqid, {})
        val = entry.get("value") if isinstance(entry, dict) else entry
        answers[sqid] = val or ""
        record[sqid] = val or ""
    record["answers"] = answers

    # PD-001 step 4: never announce a finished signature interview that is not
    # finished. A required answer that is present-but-empty (a blank typed
    # answer, a hand-edited ledger, a resumed run) or an empty frame leaves the
    # record incomplete: say so in JSON, write NO sp_intake.json, and leave the
    # ledger exactly as it was.
    missing = [sq["id"] for sq in spec.get("questions", [])
               if not answers.get(sq["id"])]
    if missing or not record.get("signature_frame"):
        print(json.dumps({
            "status": "incomplete",
            "missing": missing,
            "message": "The signature interview is not finished.",
        }))
        return 3

    q7_offer = answers.get("q7") or ""
    record["offer_token_ledger"] = [q7_offer] if q7_offer else []

    # CONTENT-PROVENANCE (2026-08-27): answer_provenance -- one entry per
    # REQUIRED question, carried straight from the sp_entries the turn gate
    # wrote (verbatim client_text, origin, confirmed_by_client, confirmation).
    # NEVER fabricated here: an answer recorded before the provenance fields
    # existed (or via a path that did not stamp them) gets an EXPLICIT
    # unprovenanced entry, which AF-SP-PROVENANCE refuses after its dated
    # migration window -- fail-closed, never silently attested.
    answer_provenance: Dict[str, Any] = {}
    for sq in spec.get("questions", []):
        sqid = sq["id"]
        entry = sp_entries.get(sqid, {})
        if not isinstance(entry, dict):
            continue
        val = entry.get("value") or ""
        if not val:
            continue
        origin = entry.get("origin")
        confirmed = bool(entry.get("confirmed_by_client"))
        answer_provenance[sqid] = {
            "client_text": val,
            "origin": origin if origin in ("client", "agent_authored") else "client",
            "confirmed_by_client": confirmed,
            "confirmation": entry.get("confirmation")
                            if confirmed and entry.get("confirmation") in ("quote_back", "direct")
                            else None,
        }
    if answer_provenance:
        record["answer_provenance"] = answer_provenance

    # FIX-3-COMPLETION: turn_ledger_provenance -- one entry per REQUIRED question
    # (q1..q8) from the turn-gate's own log (ledger["sp_turn_log"], written by
    # _sig_answer as each turn actually happened), signed with prove_sp_intake.py's
    # OWN _sign_turn_ledger so the signature the prover recomputes matches exactly.
    turn_log = ledger.get("sp_turn_log", [])
    req_ids = [sq["id"] for sq in spec.get("questions", [])]
    ledger_turns = [{"question_id": t["question_id"], "turn": t["turn"],
                     "asked_at": t.get("asked_at"), "validated_at": t.get("validated_at")}
                    for t in turn_log if t.get("question_id") in req_ids]
    prove_sp_intake_mod, _searched = _import_skill51_module("prove_sp_intake")
    if ledger_turns and prove_sp_intake_mod is not None:
        # FIX 29: prefer the one-time envelope API so this record carries
        # key_id + signed_at INSIDE the authenticated payload, signed with the
        # CURRENT rotation key from the secrets store. The store-backed 3-arg
        # shim remains the fallback for a pre-FIX-29 sibling checkout.
        signer = getattr(prove_sp_intake_mod, "sign_turn_ledger", None)
        try:
            if signer is not None:
                record["turn_ledger_provenance"] = signer(
                    ledger_turns, record["deck_type"], commit_id)
            else:
                sig = prove_sp_intake_mod._sign_turn_ledger(ledger_turns, record["deck_type"], commit_id)
                record["turn_ledger_provenance"] = {"turns": ledger_turns, "signature": sig}
        except getattr(prove_sp_intake_mod, "KeyConfigError", ()) as exc:
            # G1: no usable signing key on this computer. Stop with the same
            # plain sentence the new-set writer gives, writing nothing.
            print(json.dumps({
                "status": "blocked",
                "error": ("The Signature answers are safe but could not be signed: "
                          "this computer has no signing key yet. Add it, and this "
                          "picks up by itself."),
                "detail": str(exc),
            }, indent=2))
            return 5

    # FIX-3-COMPLETION / FAULT-22 shared-signer refactor (2026-08-20): wrap the
    # raw turn log (appended turn-by-turn by _sig_answer into the SEPARATE
    # intake_transcript_raw.json -- see FAULT-21) into the signed driver
    # envelope P-SP-INTAKE-TRACE / intake_trace_check.check_driver_provenance()
    # requires -- {"format": "sp-intake-transcript-v1", "qid_sequence": [...],
    # "turns": [...], "driver_signature": ...}. This now calls the SAME shared
    # signer cmd_complete() calls (_finalize_transcript_envelope --
    # intake_trace_check.py's OWN build_driver_envelope(), never a local
    # reimplementation) so the two completion paths can never drift.
    # G2: an envelope that cannot be signed STOPS the finish here, as the
    # standard --complete door does: exit 5, ledger left incomplete, nothing written.
    _envelope, _envelope_warning = _finalize_transcript_envelope(run_dir)
    if _envelope is None:
        _signer, searched = _import_skill51_module("intake_trace_check")
        if _signer is None:
            error = ("The interview transcript could not be signed because "
                     "Skill 51 (51-signature-presentation/scripts/"
                     "intake_trace_check.py) was not found. The build door "
                     "will refuse this run. Install or update Skill 51, then "
                     "run --sig-next again.")
        else:
            error = ("The interview transcript could not be signed because no "
                     "interview turns were recorded for this run. Answer the "
                     "questions with --sig-answer first, then run --sig-next again.")
        print(json.dumps({"status": "blocked", "error": error,
                          "searched": searched}, indent=2))
        return 5

    # Write sp_intake.json atomically
    sp_dest = run_dir / "working" / "copy"
    sp_dest.mkdir(parents=True, exist_ok=True)
    sp_path = sp_dest / "sp_intake.json"
    sp_tmp = sp_path.with_suffix(".json.tmp")
    with open(sp_tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, default=str)
    os.replace(sp_tmp, sp_path)

    # Ensure deck_type is signature_presentation
    intake = read_intake_json(run_dir)
    intake["deck_type"] = "signature_presentation"
    intake["presentation_type"] = "signature"
    intake["signature_frame"] = record.get("signature_frame")
    # FIX F19: this is a finalize path (same as cmd_complete's) -- stamp the
    # requester here too, or a signature-mode deck driven straight to
    # --record never picks up either the chat-surface env vars or the
    # operator fallback. See _resolve_requester_from_env()'s own docstring.
    # PD-TEST-049: BOTH shapes, as in cmd_complete -- see _stamp_requester().
    _stamp_requester(intake)
    write_intake_json(run_dir, intake)

    # Run prove_sp_intake if available (fail-soft warn -- the claim gate in
    # build_deck.py's preflight is the real enforcement). The driver's early
    # prove is advisory only; it must never block intake completion.
    # PD-001 step 5: the pair distinguishes "the prover was not found"
    # (not_run) from "the prover passed" (found, no failures) -- the old bare
    # list made both look like an empty pass.
    prover_found, prove_warnings = _run_prove_sp_intake(run_dir)
    if prove_warnings:
        for code, reason in prove_warnings:
            print(f"  WARN  [{code}] {reason}", file=sys.stderr)

    # CONTENT-PROVENANCE surface (2026-08-27): unconfirmed / agent-authored
    # answers are named HERE at finalize time, not only at build preflight --
    # the operator assembling the record sees the exact questions and the
    # exact remedy while the conversation is still open.
    unconfirmed = [qid for qid, blk in answer_provenance.items()
                   if not blk.get("confirmed_by_client")]
    agent_authored = [qid for qid, blk in answer_provenance.items()
                      if blk.get("origin") == "agent_authored"]
    for qid in agent_authored:
        print(f"  WARN  [AF-SP-PROVENANCE] {qid} is origin='agent_authored' -- the "
              f"system authored this answer. AF-SP-PROVENANCE refuses it; the "
              f"client must re-answer it themselves (or confirm via quote-back "
              f"and re-answer as client).", file=sys.stderr)
    for qid in unconfirmed:
        print(f"  WARN  [AF-SP-PROVENANCE] {qid} is NOT confirmed by the client -- "
              f"run: deck-intake-driver.py --run-dir {run_dir} --sig-confirm {qid} "
              f"(then --confirmed after the client approves the verbatim quote).",
              file=sys.stderr)

    # PD-001 step 5: the verdict is built from FACTS, never a hard-coded
    # success sentence. "complete" requires all three: the prover actually ran
    # and passed, every answer is confirmed by the client, and none was
    # authored by the system. Anything else is needs_attention (exit 4) and the
    # ledger is left NOT complete, so no downstream gate can mistake it.
    prover = "not_run" if not prover_found else (
        "passed" if not prove_warnings else "failed")
    needs_attention = bool(prover != "passed" or unconfirmed or agent_authored)
    status = "needs_attention" if needs_attention else "complete"

    ledger["answer_provenance"] = answer_provenance
    if needs_attention:
        # Only the provenance is stamped; status/complete stay untouched.
        write_intake_ledger(run_dir, ledger)
    else:
        ledger["status"] = "complete"
        ledger["complete"] = True
        ledger["completed_at"] = datetime.now(timezone.utc).isoformat()
        write_intake_ledger(run_dir, ledger)

    print(json.dumps({
        "status": status,
        "deck_type": "signature_presentation",
        "signature_frame": record.get("signature_frame"),
        "mode": record.get("mode"),
        "sp_intake_path": str(sp_path),
        "prover": prover,
        "prover_failures": [f"{code}: {reason}"
                            for code, reason in prove_warnings],
        "unconfirmed_answers": unconfirmed,
        "agent_authored_answers": agent_authored,
        "message": ("Signature intake complete. Atomic record written."
                    if not needs_attention else
                    "Signature intake needs attention before it counts as "
                    "complete: see prover, prover_failures, "
                    "unconfirmed_answers and agent_authored_answers."),
    }))
    return 0 if not needs_attention else 4


def _sig_record(run_dir: Path, record_file: str) -> int:
    """Assemble a pre-gathered answers file into one atomic record and verify.
    For tooling that already ran the turn-gate through another surface
    (e.g., the intake mini-app bridge)."""
    try:
        with open(record_file, "r", encoding="utf-8") as fh:
            answers = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        print(json.dumps({"error": f"Cannot read record file: {exc}"}))
        return 1

    # Validate it has at minimum a signature_frame
    if not answers.get("signature_frame"):
        print(json.dumps({"error": "Record is missing signature_frame. "
                                   "A signature intake MUST select a frame."}))
        return 1

    # PD-004b step 4: the batch door carries its own provenance. A record file
    # that does not name, per answer, the client message (or the operator
    # contract) that proves it cannot become an atomic record.
    prov_problems = _provenance_block_problems(answers.get("answer_provenance"))
    if prov_problems:
        if _provenance_mode() == "enforce":
            print(json.dumps({
                "status": "unproven",
                "door": "--sig-record",
                "mode": "enforce",
                "unproven_questions": [],
                "problems": prov_problems,
                "message": "The record file carries no usable answer_provenance "
                           "block; nothing was written.",
            }, indent=2))
            return 6
        print("  WARN  [INTAKE-PROVENANCE] the record carries no usable "
              "answer_provenance block (mode=warn, not blocking):",
              file=sys.stderr)
        for line in prov_problems:
            print(f"  WARN  [INTAKE-PROVENANCE] {line}", file=sys.stderr)

    # The same proof the completion doors run, before ANY file is written.
    prov_view = read_intake_ledger(run_dir)
    prov_view["sp_entries"] = dict(answers)
    prov_rc = _provenance_gate(run_dir, prov_view, door="--sig-record")
    if prov_rc:
        return prov_rc

    # Write the atomic record
    record = dict(answers)
    record["committed_at"] = datetime.now(timezone.utc).isoformat()
    record["record_committed_atomically"] = True
    record["one_block"] = True

    sp_dest = run_dir / "working" / "copy"
    sp_dest.mkdir(parents=True, exist_ok=True)
    sp_path = sp_dest / "sp_intake.json"
    sp_tmp = sp_path.with_suffix(".json.tmp")
    with open(sp_tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, default=str)
    os.replace(sp_tmp, sp_path)

    # Set deck_type
    intake = read_intake_json(run_dir)
    intake["deck_type"] = "signature_presentation"
    intake["presentation_type"] = "signature"
    intake["signature_frame"] = record.get("signature_frame")
    # FIX F19: this is a finalize path (same as cmd_complete's) -- stamp the
    # requester here too, or a mini-app-driven signature record (this
    # function exists specifically for "tooling that already ran the
    # turn-gate through another surface") never picks one up. See
    # _resolve_requester_from_env()'s own docstring.
    # PD-TEST-049: BOTH shapes, as in cmd_complete -- see _stamp_requester().
    _stamp_requester(intake)
    write_intake_json(run_dir, intake)

    # Prove it (fail-soft -- build_deck.py preflight is the real gate)
    _, prove_warnings = _run_prove_sp_intake(run_dir)
    if prove_warnings:
        for code, reason in prove_warnings:
            print(f"  WARN  [{code}] {reason}", file=sys.stderr)

    # Mark complete
    ledger = read_intake_ledger(run_dir)
    ledger["status"] = "complete"
    ledger["complete"] = True
    ledger["sp_entries"] = record
    ledger["completed_at"] = datetime.now(timezone.utc).isoformat()
    write_intake_ledger(run_dir, ledger)

    print(json.dumps({
        "status": "complete",
        "deck_type": "signature_presentation",
        "signature_frame": record.get("signature_frame"),
        "sp_intake_path": str(sp_path),
    }))
    return 0


def _sig_plan() -> int:
    """Print the full signature question set for offline inspection.
    Read-only, never a substitute for driving the live interview."""
    spec = _load_sp_spec()
    output = {
        "mode": "signature_plan",
        "choice_first": {
            "question_id": "sp_mode",
            "prompt": "QUICK or IN-DEPTH?",
            "options": ["QUICK", "IN-DEPTH"],
        },
        "questions": spec.get("questions", []),
        "frame_question": spec.get("frame_question", {}),
        "warning": "This is a READ-ONLY plan for inspection. The live "
                   "interview MUST use --signature --sig-next / --sig-answer. "
                   "A batch dump of all questions is AF-INTAKE-BATCH.",
    }
    print(json.dumps(output, indent=2))
    return 0


def _run_prove_sp_intake(run_dir: Path) -> Tuple[bool, List[Tuple[str, str]]]:
    """Run prove_sp_intake.py if available.

    Returns (found, failures): `found` is False only when the prover file is
    on none of the search paths -- so "the prover never ran" is a fact the
    caller can report, never an empty pass; `failures` is the prover's own
    list of (code, reason), empty when it passed. Fail-closed: a missing
    prover stays a non-blocking warn here (the claim gate in build_deck.py
    will catch it), but it is NAMED as not_run by the caller."""
    sp_intake = run_dir / "working" / "copy" / "sp_intake.json"
    if not sp_intake.is_file():
        return True, [("AF-SP-8Q-MISSING",
                       "working/copy/sp_intake.json was not written")]

    # Try importing prove_sp_intake from the SAME search the signer uses (Z15/B3
    # — one helper search, not two that can disagree on which copy runs).
    from importlib import util as importlib_util
    cands = _skill51_helper_candidates("prove_sp_intake")
    for cand in cands:
        if cand.is_file():
            try:
                spec = importlib_util.spec_from_file_location(
                    "prove_sp_intake", cand)
                mod = importlib_util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                # FIX-3-COMPLETION: this was passing the Path object itself, not
                # its parsed contents -- evaluate() always saw "not a JSON
                # object" (AF-SP-TYPE-MISMATCH) regardless of what the record
                # actually contained. Advisory-only (never blocked intake
                # completion either way -- build_deck.py's preflight is the
                # real enforcement) but worth reading correctly.
                with open(sp_intake, "r", encoding="utf-8") as _fh:
                    sp_intake_obj = json.load(_fh)
                fails = mod.evaluate(sp_intake_obj)
                return True, (fails if fails else [])
            except Exception as exc:
                return True, [("AF-SP-8Q-MISSING",
                               f"prove_sp_intake raised {exc} -- fail-closed")]
    # Prover not found -- warn but don't block (build_deck.py will catch)
    print(f"  WARN  prove_sp_intake.py not found -- SP intake prover not run. "
          f"The claim gate in build_deck.py will verify at preflight.",
          file=sys.stderr)
    return False, []


# ---------------------------------------------------------------------------
# question-set export
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# PRES-056 -- progressive intake: stage plan, preference reuse, review/edit,
# deliverable-conditioned refinement, autosave, UX metrics.
#
# The legacy 23-turn count is an informational baseline, never an ask limit. Every canonical required field, storeTarget mapping and
# waiver (decline-reason) contract is unchanged: this block only decides WHAT
# to ask next, from WHERE a value may come, and HOW progress is measured.
# Nothing here writes deck content, offer/pricing/research facts, credentials
# or plan tiers -- those stay with their existing writers and stores.
# ---------------------------------------------------------------------------

#: Stage-1 beats in ask order: the first interaction groups into purpose /
#: audience, existing materials, desired outputs, deadline/CTA and
#: provider/resource preference (TODO PRES-056 step 1). Beats are read from
#: the bank ("stage_beat" on stage-1 rows) with this literal order as the
#: fallback when a bank copy predates the metadata.
STAGE1_BEAT_ORDER = (
    "purpose/audience",
    "existing materials",
    "desired outputs",
    "deadline/CTA",
    "provider/resource preference",
)

#: Deliverable tokens the refinement stage conditions on (TODO PRES-056
#: step 2). Derived ONLY from the client's own core/growth/audio answers,
#: never assumed: "deck" is on once the brief exists, "sales_checkout" /
#: "vsl_page" follow want_sales_checkout / want_vsl_page == yes, "audio"
#: follows want_audio_deliverable (or want_audio_demo) == yes.
DELIVERABLE_DECK = "deck"
DELIVERABLE_SALES = "sales_checkout"
DELIVERABLE_VSL = "vsl_page"
DELIVERABLE_AUDIO = "audio"

#: Preference keys reused across decks without re-interview (TODO PRES-056
#: step 1: reuse confirmed values). Model-plan slots live on the profile
#: (the router reads them there directly -- never copied); creative prefs
#: are copied into the ledger by --reuse-preferences with provenance
#: "preference-reuse". RESOURCE_PLAN/plan-tier locks are consulted in
#: place (is_plan_locked) and never copied: the lock IS the reuse proof.
#: RUN_MODE and STYLE_PICK_AUTO are deliberately ABSENT: the run mode
#: defaults to standard unless the client declares it on THIS deck (never
#: ultra by inheritance), and the style auto-pick is a per-deck consent.
PREFERENCE_REUSE_KEYS = (
    "WORKHORSE_MODEL", "REASONING_MODEL", "QC_MODEL", "THINKING_MODE",
    "STYLE_PREFS", "BRAND_PRIMARY", "DARK_OK", "VISUAL_MIX",
    "LOGO_ON_SLIDES", "TARGET_WPM",
)

#: Preference-bearing ledger keys saved back to the profile's creative_prefs
#: once the client confirms them in-run (autosave direction ledger->profile).
CREATIVE_PREF_KEYS = (
    "STYLE_PREFS", "BRAND_PRIMARY", "DARK_OK", "VISUAL_MIX",
    "LOGO_ON_SLIDES", "TARGET_WPM",
)

#: Advanced settings surface: shown on demand (or once confirmed), never
#: re-interviewed while locked. Vocabulary read from the BANK first --
#: same single-source rule as _record_run_mode / _claim_labels.
ADVANCED_SETTING_KEYS = (
    "WORKHORSE_MODEL", "REASONING_MODEL", "QC_MODEL", "THINKING_MODE",
    "RUN_MODE", "RESOURCE_PLAN", "STYLE_PICK_AUTO", "TARGET_WPM",
)

#: UX targets (fixture-designed; bank session_budget.ux_targets mirrors).
UX_TARGET_NEW_CLIENT_MAX = 11
UX_TARGET_REPEAT_CLIENT_MAX = 6
UX_BASELINE_TURNS = 23


def _stage_of(qdef):
    """Bank stage for one question row; defaults keep old banks working."""
    try:
        return int(qdef.get("stage", 2 if (qdef.get("order") or 0) >= 10 else 1))
    except (TypeError, ValueError):
        return 1


def stage_plan(schema):
    """Group the ask sequence into stage 1 (brief) + stage 2 (refinement).

    Returns {"stage1": [turn ids...], "stage2": [turn ids...],
    "review_after": <last stage-1 turn id>}. Read-only: derived from the
    bank's stage metadata, never hardcoded here."""
    questions = get_questions(schema)
    s1 = [q["id"] for q in questions if _stage_of(q) == 1]
    s2 = [q["id"] for q in questions if _stage_of(q) == 2]
    return {"stage1": s1, "stage2": s2,
            "review_after": s1[-1] if s1 else None}


def selected_deliverables(answers):
    """Deliverables the CLIENT selected, from their own toggle answers.

    {"deck"} is always present (the brief exists to build a deck);
    sales_checkout / vsl_page join on an explicit yes; audio joins on an
    explicit yes to want_audio_deliverable or want_audio_demo. Anything
    else (omitted, declined, unparseable) stays out -- omission and decline
    differ downstream and neither is invented here."""
    selected = {DELIVERABLE_DECK}
    if _truthy_value(answers.get("want_sales_checkout")):
        selected.add(DELIVERABLE_SALES)
    if _truthy_value(answers.get("want_vsl_page")):
        selected.add(DELIVERABLE_VSL)
    if _truthy_value(answers.get("want_audio_deliverable")) or \
            _truthy_value(answers.get("want_audio_demo")):
        selected.add(DELIVERABLE_AUDIO)
    return selected


def _decline_present(answers):
    """True when any waiver toggle carries an explicit client "no"."""
    for key in ("want_teleprompter", "want_speech_script", "want_ghl_upload",
                "want_audio_deliverable", "want_sales_checkout",
                "want_vsl_page", "want_email_sequences",
                "want_motion_graphics"):
        val = answers.get(key)
        if isinstance(val, bool):
            if val is False:
                return True
        elif isinstance(val, str) and val.strip().lower() in (
                "no", "false", "n", "0", "none"):
            return True
    return False


def _refine_condition_met(qdef, answers, selected):
    """True when a stage-2 turn's bank refine_condition is satisfied: every
    listed deliverable selected AND every listed missing-input turn answered.

    Turns without bank metadata stay unconditional (old banks behave as
    before): the condition can only narrow the interview, never widen it.
    An unparsable condition fails OPEN (ask) so no required field is lost.
    A decline_context turn still surfaces when a decline that feeds it was
    actually recorded -- conditioned-out toggles never need reasons, but a
    recorded "no" always does. With no bank condition (the bank leaves
    decline_context unconditional) the all-yes rule applies: skip only when
    every waiver toggle is answered AND none declined."""
    cond = qdef.get("refine_condition")
    if not cond:
        if qdef["id"] == "decline_context":
            toggles = ("want_teleprompter", "want_speech_script",
                       "want_ghl_upload", "want_audio_deliverable",
                       "want_sales_checkout", "want_vsl_page",
                       "want_email_sequences", "want_motion_graphics")
            if _decline_present(answers):
                return True
            if all(answers.get(t) is not None for t in toggles):
                return False
        return True
    if qdef["id"] == "decline_context":
        # Asked when a decline was recorded (reasons owed) or while any
        # waiver toggle is still unanswered (fail OPEN so a reason owed is
        # never lost). Skipped only when every toggle is answered AND none
        # declined -- there is nothing to explain. Omitted versus declined
        # stays distinct: silence routes here, never to a reason.
        # EXCEPTION: the all-yes run answers every toggle yes. The waiver
        # contract's own bank rows make each reason conditional_on its
        # toggle == "no", so the turn derives to documented defaults with
        # no client words owed. Asking it anyway costs the all-yes run its
        # only skippable turn, so it is skipped exactly then.
        toggles = ("want_teleprompter", "want_speech_script",
                   "want_ghl_upload", "want_audio_deliverable",
                   "want_sales_checkout", "want_vsl_page",
                   "want_email_sequences", "want_motion_graphics")
        if _decline_present(answers):
            return True
        if all(answers.get(t) is not None for t in toggles):
            # All toggles answered yes: the bank's own conditional_on
            # (each reason only when its toggle == "no") leaves no reason
            # owed, so the turn is skipped. The waiver contract is met by
            # the toggle rows themselves, not by an empty reasons turn.
            return False
        return True
    want = cond.get("deliverables") or []
    if any(w not in selected for w in want):
        return False
    for dep in cond.get("missing_inputs") or []:
        if answers.get(dep) is None and dep not in answers:
            return False
    return True


def _answer_present(answers, key, store_on):
    for cand in (key, store_on):
        val = answers.get(cand)
        if isinstance(val, dict):
            if any(_answer_present(val, sk, sk) for sk in val):
                return True
            continue
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        return True
    return False


def _preference_holds(preferences, key, store_on):
    for cand in (key, store_on):
        if cand in preferences and preferences[cand] not in (None, ""):
            return True
    return False


def _preference_satisfies(qdef, answers, preferences):
    """True when every required subfield of this turn is already satisfied
    by a locked preference or an in-run answer, with AT LEAST one subfield
    satisfied from a preference (defaults alone never satisfy -- otherwise
    a defaulted turn would always skip even for a brand-new client).

    Subfields with documented defaults / derived values / none_values do
    not need a preference. Preference reuse NEVER fabricates a ledger
    entry: it only reports the turn as satisfied when the preference store
    already holds a confirmed value AND the ledger carries it (via
    --reuse-preferences, provenance "preference-reuse", or the client's
    own earlier answer in this run)."""
    if not preferences:
        return False
    sub = qdef.get("subfields") or {}
    if not sub:
        return False
    hit = False
    for key, ann in sub.items():
        store_on = str(ann.get("storeOn") or key)
        if _answer_present(answers, key, store_on):
            if _preference_holds(preferences, key, store_on):
                hit = True
            elif key in PREFERENCE_REUSE_KEYS or store_on in PREFERENCE_REUSE_KEYS:
                # Reused from a locked preference (copied by
                # --reuse-preferences or confirmed in a prior deck): the
                # ledger IS the preference record. Only keys on the reuse
                # list count -- a fresh client answer to a non-reuse key is
                # just an answer, never a preference hit.
                hit = True
            continue
        if _preference_holds(preferences, key, store_on):
            hit = True
            continue
        if ("default" in ann or "none_value" in ann or "derived" in ann
                or ann.get("no_note") or "conservative_value" in ann
                or key == "target_wpm"):
            continue
        cond = ann.get("conditional_on")
        if cond and not _condition_met(cond, answers):
            continue
        return False
    return hit


def should_ask_progressive(qdef, answers, selected, preferences):
    """PRES-056 ask gate: canonical should_ask AND deliverable conditioning
    AND preference reuse. A turn already answered, canonically skipped,
    refinement-conditioned-out, or satisfied from a locked preference is
    not asked again."""
    if qdef["id"] == "audio_settings" and not (
            _truthy_value(answers.get("want_audio_deliverable"))
            or _truthy_value(answers.get("want_audio_demo"))):
        # Asked only when the client selected audio (core deliverables or
        # the audio demo flag). Silence is never consent for a paid
        # deliverable: an unanswered toggle skips the turn too, and the
        # waiver contract is untouched.
        return False, "refine-condition-unmet"
    should, _reason = should_ask(qdef, answers)
    if not should:
        return False, "canonical-skip"
    # PD-013: a QUICK interview never asks an in-depth field, a field the bank
    # already answers, or a model question the client did not ask to choose.
    skip, skip_reason = _quick_skip(qdef, answers)
    if skip:
        return False, skip_reason
    if _stage_of(qdef) == 2 and not _refine_condition_met(
            qdef, answers, selected):
        return False, "refine-condition-unmet"
    if _preference_satisfies(qdef, answers, preferences):
        return False, "preference-reuse"
    return True, None


def _residual_skippable(qdef, answers):
    """Turns the canonical safety-net sweep still skips: audio_settings when
    audio was not selected, decline_context when no decline was recorded.
    Keeps the fallback from re-asking what the progressive gate settled."""
    if qdef["id"] == "audio_settings" and not (
            _truthy_value(answers.get("want_audio_deliverable"))
            or _truthy_value(answers.get("want_audio_demo"))):
        return True
    if qdef["id"] == "decline_context":
        toggles = ("want_teleprompter", "want_speech_script",
                   "want_ghl_upload", "want_audio_deliverable",
                   "want_sales_checkout", "want_vsl_page",
                   "want_email_sequences", "want_motion_graphics")
        if not _decline_present(answers) and all(
                answers.get(t) is not None for t in toggles):
            return True
    return False


def _first_unanswered_residual(questions, answers):
    """Canonical-order safety net: first unanswered, canonically-askable
    turn MINUS the two principled progressive skips. Pure read."""
    for q in questions:
        qid = q["id"]
        store_on = q.get("storeOn", qid)
        if store_on in answers or qid in answers or q.get("answer_field", qid) in answers:
            continue
        should, _reason = should_ask(q, answers)
        if not should:
            continue
        if _residual_skippable(q, answers):
            continue
        if _quick_skip(q, answers)[0]:
            continue
        return q
    return None


def review_summary(schema, answers):
    """Review-and-edit summary after stage 1: one row per captured field
    with its value. Values come ONLY from the ledger's own answers view --
    never invented, never defaulted here. The agent renders this and lets
    the client correct any row (a correction is a normal --answer, which
    re-validates; downstream invalidation follows the existing ledger and
    provenance rules)."""
    questions = get_questions(schema)
    rows = []
    for q in questions:
        if _stage_of(q) != 1:
            continue
        sub = q.get("subfields") or {}
        if not sub:
            # One-question-file rows carry no subfields: the row itself is
            # the field, with its own label and storeOn.
            key = q["id"]
            store_on = str(q.get("storeOn") or key)
            val = answers.get(key, answers.get(store_on))
            if isinstance(val, dict):
                val = val.get("value")
            if val is None or (isinstance(val, str) and not val.strip()):
                rows.append({"field": key, "label": q.get("label") or key,
                             "storeOn": store_on, "value": None,
                             "state": "missing"})
            else:
                rows.append({"field": key, "label": q.get("label") or key,
                             "storeOn": store_on, "value": val,
                             "state": "captured"})
            continue
        for key, ann in sub.items():
            store_on = str(ann.get("storeOn") or key)
            val = answers.get(key, answers.get(store_on))
            if isinstance(val, dict):
                continue
            if val is None or (isinstance(val, str) and not val.strip()):
                rows.append({"field": key, "label": ann.get("label") or key,
                             "storeOn": store_on,
                             "value": None, "state": "missing"})
            else:
                rows.append({"field": key, "label": ann.get("label") or key,
                             "storeOn": store_on,
                             "value": val, "state": "captured"})
    return {"beats": list(STAGE1_BEAT_ORDER), "fields": rows,
            "missing": [r["field"] for r in rows if r["state"] == "missing"]}


def measure_progress(schema, answers, asked_count, preferences=None,
                     returning_client=False):
    """UX measurement against the 23-turn baseline (bank ux_targets).

    Returns {"asked": n, "baseline": 23, "saved": 23-n, "target": t,
    "meets_target": bool, "preference_hits": m}. asked_count is the number
    of interactions the run actually spent. The baseline is informational
    -- a required SOP/QC obligation is never dropped to hit a target, so
    this measures, never gates."""
    target = (UX_TARGET_REPEAT_CLIENT_MAX if returning_client
              else UX_TARGET_NEW_CLIENT_MAX)
    hits = 0
    if preferences:
        for key in PREFERENCE_REUSE_KEYS:
            if preferences.get(key) not in (None, ""):
                hits += 1
    return {"asked": asked_count, "baseline": UX_BASELINE_TURNS,
            "saved": max(0, UX_BASELINE_TURNS - asked_count),
            "target": target, "meets_target": asked_count <= target,
            "preference_hits": hits,
            "returning_client": returning_client}


def autosave_state(run_dir, answers, asked_order, preferences=None):
    """Autosave per company/presentation run dir (TODO step 2): one atomic
    write of the progressive snapshot beside the ledger. Crash-safe: tmp +
    os.replace, same pattern as the ledger writers. Resume-after-renewal
    reads the LEDGER (the authority); this snapshot is the progress meter
    and the asked-order log. Never touches the profile store (preferences
    live there under their own locks)."""
    dest = run_dir / "working" / "interview"
    dest.mkdir(parents=True, exist_ok=True)
    snap = {"saved_at": datetime.now(timezone.utc).isoformat(),
            "asked_order": list(asked_order),
            "answers": {k: v for k, v in answers.items()
                        if not str(k).startswith("_")},
            "preference_keys": sorted((preferences or {}).keys())}
    path = dest / "progressive_state.json"
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, indent=2, default=str)
    os.replace(tmp, path)
    return snap


def read_autosave(run_dir):
    """Read the progressive autosave snapshot. {} when absent/unreadable --
    an absent snapshot is never evidence of anything (negative-result
    contract: absence is absence, the interview just starts at turn 1)."""
    path = run_dir / "working" / "interview" / "progressive_state.json"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
            return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def load_preferences(config_dir=None):
    """Read-only view of locked client preferences for reuse decisions.

    Sources: the resource profile -- model_plan slots, creative_prefs --
    the ONE store each already lives in; plus the plan-tier lock marker
    (consulted in place, never copied as a value). Returns a flat
    {LEDGER_KEY: value} map of CONFIRMED values only; nothing is invented,
    and an unreadable profile yields {} (new client), never an error."""
    prefs = {}
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import resource_profile as _rp  # type: ignore
    except Exception:
        return {}
    try:
        prof = _rp.load_profile(config_dir)
    except Exception:
        return {}
    if not isinstance(prof, dict):
        return {}
    if prof.get("error") and not prof.get("providers"):
        return {}
    plan = _rp.model_plan(profile=prof) or {}
    slot_keys = {"workhorse": "WORKHORSE_MODEL", "reasoning": "REASONING_MODEL",
                 "judge": "QC_MODEL"}
    for slot, ledger_key in slot_keys.items():
        spec = plan.get(slot)
        if isinstance(spec, dict) and spec.get("model") and spec.get("provider"):
            prefs[ledger_key] = f"{spec['model']}@{spec['provider']}"
        elif isinstance(spec, str) and spec.strip():
            prefs[ledger_key] = spec.strip()
    thinking = plan.get("thinking")
    if isinstance(thinking, str) and thinking.strip().lower() in (
            "max", "high", "medium", "low", "off"):
        prefs["THINKING_MODE"] = thinking.strip().lower()
    creative = prof.get("creative_prefs") or {}
    if isinstance(creative, dict):
        for key in ("style_prefs", "brand_primary", "dark_ok", "visual_mix",
                    "logo_on_slides", "target_wpm"):
            val = creative.get(key)
            if val is None or (isinstance(val, str) and not val.strip()):
                continue
            prefs[key.upper()] = val
    # The plan-tier lock marker is set ONLY when no provider still owes a
    # plan answer (pending_questions() empty) AND at least one provider is
    # locked. A partially-locked profile must still be asked -- otherwise a
    # pending provider's tier would never be recorded and dispatch would
    # PARK on AF-CAPACITY-UNMEASURED. The lock IS the reuse proof, consulted
    # in place and never copied as a value.
    try:
        still_owed = _rp.pending_questions(profile=prof)
    except Exception:
        still_owed = None
    if not still_owed:
        try:
            locked = any(_rp.is_plan_locked(p, profile=prof)
                         for p in (prof.get("providers") or {}))
        except Exception:
            locked = False
        if locked:
            prefs["RESOURCE_PLAN"] = "locked"
    return prefs


def save_preferences(entries, config_dir=None):
    """Persist newly CONFIRMED preference-bearing ledger values to the
    profile's creative_prefs (autosave direction ledger -> profile).

    Only validated, non-empty values move; the profile's own redact + save
    path applies. Returns the list of keys saved. Never raises -- a store
    failure is reported on stderr and the ledger keeps the answer."""
    saved = []
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import resource_profile as _rp  # type: ignore
    except Exception as exc:
        print(f"  WARN  [PREF-SAVE] resource_profile not importable "
              f"({exc.__class__.__name__}): preferences kept in ledger only.",
              file=sys.stderr)
        return saved
    try:
        prof = _rp.load_profile(config_dir)
    except Exception as exc:
        print(f"  WARN  [PREF-SAVE] could not load profile "
              f"({exc.__class__.__name__}): preferences kept in ledger only.",
              file=sys.stderr)
        return saved
    if not isinstance(prof, dict) or (prof.get("error") and not prof.get("providers")):
        return saved
    creative = prof.setdefault("creative_prefs", {})
    if not isinstance(creative, dict):
        return saved
    for key in CREATIVE_PREF_KEYS:
        entry = entries.get(key)
        if not isinstance(entry, dict) or not entry.get("validated"):
            continue
        val = entry.get("value")
        if val is None or (isinstance(val, str) and not val.strip()):
            continue
        creative[key.lower()] = val
        saved.append(key)
        low = {"STYLE_PREFS": "style_prefs", "BRAND_PRIMARY": "brand_primary",
               "DARK_OK": "dark_ok", "VISUAL_MIX": "visual_mix",
               "LOGO_ON_SLIDES": "logo_on_slides",
               "TARGET_WPM": "target_wpm"}.get(key)
        if low:
            low_entry = entries.get(low)
            if isinstance(low_entry, dict) and low_entry.get("validated"):
                low_val = low_entry.get("value")
                if low_val is not None and not (
                        isinstance(low_val, str) and not low_val.strip()):
                    creative[low] = low_val
    if not saved:
        return saved
    try:
        _rp.save_profile(prof, config_dir)
    except Exception as exc:
        print(f"  WARN  [PREF-SAVE] could not save profile "
              f"({exc.__class__.__name__}): preferences kept in ledger only.",
              file=sys.stderr)
        return []
    return saved


def record_preference_reuse(entries, preferences):
    """Copy locked preference values into the ledger with provenance
    "preference-reuse" (never "client-answered"): every required downstream
    field keeps a real / approved-derived / pending provenance, and reuse
    is distinguishable from a fresh client answer in the ledger.

    Only keys in PREFERENCE_REUSE_KEYS that the profile confirms AND the
    ledger does not already carry are copied. Model-plan slots are NOT
    copied (the router reads them from the profile directly); the
    RESOURCE_PLAN lock marker is NOT copied (consulted in place).
    Returns the list of keys copied."""
    copied = []
    if not preferences:
        return copied
    #: UPPER ledger key -> lowercase subfield id. The generic merged-turn
    #: writer records BOTH cases (entries[subfield] and entries[storeOn]);
    #: reuse must do the same so ledger readers pinning either case
    #: (e.g. the provenance gate reads lowercase visual_mix) agree.
    lower = {"STYLE_PREFS": "style_prefs", "BRAND_PRIMARY": "brand_primary",
             "DARK_OK": "dark_ok", "VISUAL_MIX": "visual_mix",
             "LOGO_ON_SLIDES": "logo_on_slides", "TARGET_WPM": "target_wpm"}
    now_iso = datetime.now(timezone.utc).isoformat()
    for key in PREFERENCE_REUSE_KEYS:
        if key in ("WORKHORSE_MODEL", "REASONING_MODEL", "QC_MODEL",
                   "THINKING_MODE"):
            continue
        if key in entries:
            continue
        val = preferences.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            continue
        rec = {"value": val, "validated": True,
               "source": "preference-reuse",
               "answered_at": now_iso, "normalized": val, "answer": str(val)}
        entries[key] = rec
        if key in lower and lower[key] not in entries:
            entries[lower[key]] = rec
        copied.append(key)
    return copied


def _progressive_context(schema, entries):
    """Shared read for the progressive commands: answers view, selected
    deliverables, locked preferences, asked order. Read-only."""
    answers = _answer_view(entries)
    selected = selected_deliverables(answers)
    preferences = load_preferences()
    plan = stage_plan(schema)
    return answers, selected, preferences, plan


def cmd_brief_status(args):
    """Read-only: stage plan + review-and-edit summary + UX measurement.

    The agent calls this after stage 1 (or any time) to render the grouped
    brief, show what is missing, and read the measured interaction count
    against the fixture-designed targets. Never writes, never gates."""
    run_dir = args.run_dir.expanduser().resolve()
    schema = load_question_schema()
    ledger = read_intake_ledger(run_dir)
    entries = ledger.get("entries", {})
    answers, selected, preferences, plan = _progressive_context(
        schema, entries)
    snap = read_autosave(run_dir)
    asked_order = snap.get("asked_order") or []
    raw_turns = read_intake_transcript_raw(run_dir)
    asked_count = len(asked_order) or (len(raw_turns) // 2)
    returning = bool(preferences)
    summary = review_summary(schema, answers)
    measurement = measure_progress(schema, answers, asked_count,
                                   preferences, returning)
    print(json.dumps({
        "stage_plan": plan,
        "stage1_beats": list(STAGE1_BEAT_ORDER),
        "selected_deliverables": sorted(selected),
        "review": summary,
        "measurement": measurement,
        "returning_client": returning,
        "ledger_status": ledger.get("status", "not-started"),
    }, indent=2, default=str))
    return 0


def cmd_reuse_preferences(args):
    """Copy locked client preferences into this run's ledger (provenance
    "preference-reuse") so a repeat client is not re-interviewed.

    Copies creative-pref keys only; model-plan slots stay on the profile
    (the router reads them there) and the plan-tier lock is consulted in
    place. Prints what was copied; the next --next then skips satisfied
    turns. A locked valid preference never triggers an extra plan prompt:
    when every provider is locked, the resource_plan turn resolves from
    the lock and is not asked."""
    run_dir = args.run_dir.expanduser().resolve()
    schema = load_question_schema()
    ledger = read_intake_ledger(run_dir)
    entries = ledger.get("entries", {})
    _answers, _selected, preferences, _plan = _progressive_context(
        schema, entries)
    if not preferences:
        print(json.dumps({"status": "no-preferences",
                          "message": "No locked preferences found (new "
                                     "client). Interview starts at turn 1.",
                          "copied": []}))
        return 0
    copied = record_preference_reuse(entries, preferences)
    if copied:
        ledger["entries"] = entries
        if ledger.get("status") != "complete":
            ledger["status"] = "in_progress"
        ledger["updated_at"] = datetime.now(timezone.utc).isoformat()
        write_intake_ledger(run_dir, ledger)
    print(json.dumps({"status": "reused", "copied": copied,
                      "preference_keys": sorted(preferences.keys())},
                     indent=2))
    return 0


def cmd_advanced_settings(args):
    """Read-only: the advanced panel (model slots, thinking, run mode,
    reserve-relevant plan state, style auto-pick, speech pace) with each
    value's source: the locked preference, the in-run answer, or unset.

    Exposes advanced model/thinking/reserve settings WITHOUT repeatedly
    interviewing the same client: a locked value is shown, never re-asked.
    Reserve figures come from the capacity cap table via the profile's
    locked ceilings -- this command reports them, never sets them."""
    run_dir = args.run_dir.expanduser().resolve()
    schema = load_question_schema()
    ledger = read_intake_ledger(run_dir)
    entries = ledger.get("entries", {})
    answers, _selected, preferences, _plan = _progressive_context(
        schema, entries)
    bank = {q["id"]: q for q in schema.get("questions", [])}
    panel = []
    for key in ADVANCED_SETTING_KEYS:
        row = {"key": key, "value": None, "source": "unset"}
        if _answer_present(answers, key, key):
            row["value"] = answers.get(key, answers.get(key))
            entry = entries.get(key)
            row["source"] = ("preference-reuse"
                             if isinstance(entry, dict)
                             and entry.get("source") == "preference-reuse"
                             else "this-interview")
        elif key in preferences and preferences[key] not in (None, ""):
            row["value"] = preferences[key]
            row["source"] = ("plan-lock" if key == "RESOURCE_PLAN"
                             else "locked-preference")
        vocab = None
        for q in bank.values():
            ann = (q.get("subfields") or {}).get(key.lower(), {})
            if ann and ann.get("enum"):
                vocab = list(ann["enum"])
                break
        if vocab:
            row["vocabulary"] = vocab
        panel.append(row)
    print(json.dumps({"advanced_settings": panel}, indent=2, default=str))
    return 0



def cmd_question_set(args) -> int:
    """Export the full question bank (all modes). Read-only."""
    return _new_cmd_question_set(args)
    schema = load_question_schema()
    questions = get_questions(schema)

    output = {
        "schema_version": schema.get("version", "unknown"),
        "description": schema.get("description", ""),
        "legacy_field_mapping": schema.get("legacy_field_mapping", {}),
        "total_questions": len(questions),
        "questions": questions,
    }
    print(json.dumps(output, indent=2))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# F5 -- THE CLIENT-SIDE STYLE-PICK RECORDER
#
# P-STYLE-PICK (order 4.86, executor kind "human", budget 45 min) is the one
# guaranteed human gate in every deck. The engine delivers "pick A, B or C" to
# the requester and then waits for working/copy/style_preview_choice.json --
# but nothing client-side ever WROTE that file, so the agent handling the
# client's "B" reply had no sanctioned way to record it and every deck timed
# out and parked. This command is that way.
#
# It writes the exact shape phases.Engine._style_choice_authentic verifies:
# owner_approved:true + a chosen_variant that is in the offered set + an
# owner_msg_id the Fix 32 approvals oracle can resolve to a real owner-authored
# message. It NEVER writes auto_pick (that provenance belongs only to the
# engine's own timeout auto-pick under a recorded intake.style_pick_auto
# opt-in), and it REFUSES to run without --owner-msg-id: a pick with no
# resolvable owner message id is a forged approval (AF-FORGED-APPROVAL), and
# the gate would deny it anyway.
#
# ONE ORACLE: this command does NOT re-implement authenticity. It runs
# presentation_job.approvals.verify() as a courtesy PRE-CHECK and reports the
# result, but the binding decision is always the engine's own re-verification
# at the gate. A pre-check that cannot reach the oracle (partial deploy,
# UNDETERMINED transport) is reported, never treated as proof either way, and
# never blocks the record -- the engine keeps waiting and re-proves it there.
# ---------------------------------------------------------------------------
STYLE_CHOICE_REL = "working/copy/style_preview_choice.json"
STYLE_SAMPLES_REL = "working/style-preview/style_samples_manifest.json"


def read_style_variants(run_dir: Path) -> List[str]:
    """The variant ids the owner was offered, in manifest order, from the
    samples manifest P-STYLE-PREVIEW produced. Returns [] when the manifest is
    absent or unreadable -- the SAME posture the engine's
    _style_pick_offered_variants() takes, so the two never disagree about what
    was on offer."""
    path = run_dir / STYLE_SAMPLES_REL
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
    except (json.JSONDecodeError, OSError):
        return []
    variants = obj.get("variants") if isinstance(obj, dict) else None
    if not isinstance(variants, list):
        return []
    return [str(v).strip() for v in variants if str(v).strip()]


def resolve_style_variant(picked: str, variants: List[str]) -> Optional[str]:
    """Resolve the client's reply to one of the OFFERED variant ids, exactly.

    Clients type "B", "b", "variant B", or "2". The engine compares
    `chosen_variant not in offered_variants` with no normalisation at all, so
    the resolution has to happen HERE or a lowercase reply is denied at the
    gate for no reason a client could understand. Returns the offered id
    verbatim, or None when the reply matches nothing on offer."""
    raw = str(picked or "").strip()
    if not raw:
        return None
    if not variants:
        # No manifest to check against: record what was given (the engine skips
        # its membership test in exactly this case too) -- never invent one.
        return raw
    if raw in variants:
        return raw
    low = raw.lower()
    for v in variants:
        if v.lower() == low:
            return v
    m = re.search(r"variant\s+([A-Za-z0-9]+)", raw, re.I)
    if m:
        tok = m.group(1)
        for v in variants:
            if v.lower() == tok.lower():
                return v
    if raw.isdigit():
        idx = int(raw)
        if 1 <= idx <= len(variants):
            return variants[idx - 1]
    return None


def _style_pick_precheck(choice: Dict[str, Any], run_dir: Path) -> Dict[str, Any]:
    """Courtesy pre-check through the SINGLE Fix 32 oracle. Never binding, never
    a gate: it tells the agent NOW whether the id it was handed will resolve, so
    a typo is caught while the client is still in the conversation instead of 45
    minutes later. Returns {"ran": bool, "ok": bool|None, "detail": str}."""
    approval = {
        "gate": "P-STYLE-PICK",
        "approved_by": str(choice.get("approved_by") or "owner"),
        "owner_msg_id": str(choice.get("owner_msg_id") or ""),
        "reason": str(choice.get("reason") or ""),
        "granted_at": str(choice.get("granted_at") or ""),
    }
    try:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from presentation_job import approvals as _approvals  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001 -- a partial deploy is not a verdict
        return {"ran": False, "ok": None,
                "detail": f"presentation_job.approvals is not importable from "
                          f"{SCRIPTS_DIR} ({exc.__class__.__name__}: {exc}) -- "
                          f"the owner_msg_id was NOT pre-checked. The engine "
                          f"re-verifies it at the gate either way."}
    try:
        _approvals.verify(approval, run_dir)
    except Exception as exc:  # noqa: BLE001 -- ApprovalError or transport alike
        return {"ran": True, "ok": False,
                "detail": f"{exc.__class__.__name__}: {exc}"}
    return {"ran": True, "ok": True, "detail": "owner_msg_id resolved."}


def cmd_style_pick(args) -> int:
    """Record the owner's A/B/C style pick as working/copy/style_preview_choice.json.

    This is the ONLY sanctioned client-side writer of that file. Hand-writing it
    is how the forged "e2e-test-002" pick got in; this command cannot produce
    that shape because --owner-msg-id is mandatory."""
    run_dir = args.run_dir.expanduser().resolve()
    owner_msg_id = str(args.owner_msg_id or "").strip()
    if not owner_msg_id:
        print(json.dumps({
            "error": "--style-pick requires --owner-msg-id: the message id of "
                     "the client's OWN reply carrying A, B or C. A pick without "
                     "a resolvable owner message id is a forged approval "
                     "(AF-FORGED-APPROVAL) and the P-STYLE-PICK gate denies it. "
                     "Never invent an id, and never fall back to the auto-pick "
                     "path -- that one belongs to the engine and only under a "
                     "recorded intake.style_pick_auto opt-in.",
        }))
        return 2

    variants = read_style_variants(run_dir)
    chosen = resolve_style_variant(args.style_pick, variants)
    if chosen is None:
        print(json.dumps({
            "error": f"style pick {str(args.style_pick).strip()!r} is not one of "
                     f"the offered variants {variants}. Read them from "
                     f"{STYLE_SAMPLES_REL} and record the client's reply as one "
                     f"of those ids (A/B/C, 1/2/3 and 'variant b' all resolve).",
            "offered_variants": variants,
        }))
        return 1

    now_iso = datetime.now(timezone.utc).isoformat()
    choice = {
        "owner_approved": True,
        "chosen_variant": chosen,
        "owner_msg_id": owner_msg_id,
        "approved_by": str(getattr(args, "approved_by", "") or "owner").strip()
                       or "owner",
        "reason": f"owner style pick: variant {chosen} (client reply recorded "
                  f"by deck-intake-driver.py --style-pick)",
        "granted_at": now_iso,
        "picked_at": now_iso,
        "recorded_at": now_iso,
        "recorded_by": "deck-intake-driver.py --style-pick",
    }

    precheck = _style_pick_precheck(choice, run_dir)
    if precheck["ran"] and precheck["ok"] is False:
        print(f"  WARN  [STYLE-PICK] the owner_msg_id {owner_msg_id!r} did NOT "
              f"pre-verify: {precheck['detail']} The choice file is still "
              f"written (the engine is the single oracle and re-checks it at "
              f"the gate), but expect P-STYLE-PICK to keep waiting until a "
              f"resolvable id is recorded.", file=sys.stderr)
    elif not precheck["ran"]:
        print(f"  WARN  [STYLE-PICK] {precheck['detail']}", file=sys.stderr)

    dest = run_dir / "working" / "copy"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / "style_preview_choice.json"
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(choice, fh, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        print(json.dumps({"error": f"could not write {STYLE_CHOICE_REL}: {exc}"}))
        return 2

    print(json.dumps({
        "status": "recorded",
        "chosen_variant": chosen,
        "owner_msg_id": owner_msg_id,
        "offered_variants": variants,
        "choice_path": str(run_dir / STYLE_CHOICE_REL),
        "owner_msg_id_precheck": precheck,
    }, indent=2))
    return 0


def cmd_selftest() -> int:
    """Fix 7 (D1) --selftest: exercise the canonical --sig-* turn-gate offline.

    Runs in a temp run dir, in-process. Exits 0 on pass, 1 on failure.
    """
    import io
    import tempfile
    from contextlib import redirect_stdout

    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"[selftest] PASS: {name}")
        else:
            print(f"[selftest] FAIL: {name} {detail}")
            failures.append(name)

    with tempfile.TemporaryDirectory() as tmpdir:
        rd = str(tmpdir)

        # 1. --signature --sig-next returns the choice-first question.
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--run-dir", rd, "--signature", "--sig-next"])
        try:
            out = json.loads(buf.getvalue())
        except (json.JSONDecodeError, ValueError):
            out = {}
        check("--sig-next exits 0", rc == 0, f"rc={rc}")
        check("--sig-next returns sp_mode choice-first",
              out.get("question_id") == "sp_mode", f"out={buf.getvalue()[:200]}")

        # 2. --signature --sig-answer records the choice. PD-001: BOTH modes
        # then ask the eight Sacred Questions, so QUICK's next question is q1
        # (the old QUICK branch jumped straight to the frame question).
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--run-dir", rd, "--signature", "--sig-answer",
                       "sp_mode", "QUICK"])
        try:
            out = json.loads(buf.getvalue())
        except (json.JSONDecodeError, ValueError):
            out = {}
        check("--sig-answer exits 0", rc == 0, f"rc={rc}")
        check("QUICK asks q1 next (both modes walk the 8 questions)",
              out.get("question_id") == "q1", f"out={buf.getvalue()[:200]}")

        # 3. Legacy --signature --next is rejected (non-zero, names --sig-next).
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--run-dir", rd, "--signature", "--next"])
        check("--signature --next exits non-zero", rc != 0, f"rc={rc}")
        check("--signature --next names --sig-next",
              "--sig-next" in buf.getvalue(), f"out={buf.getvalue()[:200]}")

        # 4. Legacy --signature --answer is rejected (non-zero, names --sig-answer).
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--run-dir", rd, "--signature", "--answer",
                       "sp_mode", "QUICK"])
        check("--signature --answer exits non-zero", rc != 0, f"rc={rc}")
        check("--signature --answer names --sig-answer",
              "--sig-answer" in buf.getvalue(), f"out={buf.getvalue()[:200]}")

        # 5. Bare --signature still returns the use_turn_gate pointer.
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--run-dir", rd, "--signature"])
        try:
            out = json.loads(buf.getvalue())
        except (json.JSONDecodeError, ValueError):
            out = {}
        check("bare --signature exits 0", rc == 0, f"rc={rc}")
        check("bare --signature returns use_turn_gate pointer",
              out.get("status") == "use_turn_gate", f"out={buf.getvalue()[:200]}")

    if failures:
        print(f"[selftest] FAILED: {failures}", file=sys.stderr)
        return 1
    print("[selftest] ALL PASS")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="deck-intake-driver.py",
        description="THE ONE sanctioned intake bridge for Presentations. "
                    "Writes deck_type via derive_legacy_fields() -- never "
                    "hardcoded, never hand-typed.")
    p.add_argument("--run-dir", type=Path, required=False, default=None,
                   help="the deck's run directory (not needed for --selftest)")
    p.add_argument("--selftest", action="store_true",
                   help="run offline self-test in a temp dir; exits 0 on pass")

    # Standard mode
    std = p.add_argument_group("standard mode (one question per turn)")
    std.add_argument("--next", action="store_true",
                     help="return the next unanswered question")
    std.add_argument("--answer", metavar=("ID", "TEXT"), nargs=2,
                     help="record one answer: --answer <question_id> <text>")
    std.add_argument("--complete", action="store_true",
                     help="finalize intake: merge fields, run SP claim gate, "
                          "mark ledger complete")
    std.add_argument("--accept-default", dest="accept_default",
                     action="store_true",
                     help="with --answer: record the question's documented "
                          "default as the value (defaulted=true). Requires "
                          "--owner-msg-id naming the message in which the "
                          "client accepted it")
    std.add_argument("--operator-contract", dest="operator_contract",
                     action="store_true",
                     help="with --answer: the answer came over the signed "
                          "operator-contract path. Replaces --owner-msg-id; "
                          "needs working/interview/operator_contract.json "
                          "carrying receipt_hmac")

    # Signature mode
    sig = p.add_argument_group("signature mode (8 Sacred Questions + frame)")
    sig.add_argument("--signature", action="store_true",
                     help="enter SIGNATURE intake mode")
    sig.add_argument("--sig-next", dest="sig_next", action="store_true",
                     help="signature: return next question (choice-first)")
    sig.add_argument("--sig-answer", dest="sig_answer", nargs=2,
                     metavar=("ID", "TEXT"),
                     help="signature: record one answer")
    sig.add_argument("--sig-origin", dest="sig_origin",
                     choices=["client", "agent_authored"], default=None,
                     help="signature: declare who the --sig-answer text came from "
                          "(default 'client'). 'agent_authored' records a "
                          "visibly-marked draft the client must confirm via "
                          "--sig-confirm before the record can pass AF-SP-PROVENANCE")
    sig.add_argument("--sig-confirm", dest="sig_confirm", metavar="ID",
                     help="signature: quote-back confirmation -- print the recorded "
                          "answer verbatim for the client to approve (no flag), or "
                          "mark it confirmed after the client approved (--sig-confirmed). "
                          "Needed only for answers the client did not type themselves: "
                          "an answer given with a PROVEN --owner-msg-id is already "
                          "directly confirmed")
    sig.add_argument("--sig-confirmed", dest="sig_confirmed", action="store_true",
                     help="with --sig-confirm: record the client's approval of the "
                          "quoted answer (confirmed_by_client=true, mode=quote_back)")
    sig.add_argument("--sig-record", dest="sig_record_file", metavar="FILE",
                     help="signature: assemble pre-gathered answers from FILE "
                          "into atomic record and verify")
    sig.add_argument("--sig-plan", dest="sig_plan", action="store_true",
                     help="signature: print full question set for inspection "
                          "(read-only -- never a substitute for the live "
                          "interview)")

    # PRES-056 progressive intake (stage plan, preference reuse, review,
    # advanced panel) -- read-only views plus the preference importer. None
    # of these write deck content; --reuse-preferences copies locked
    # creative-pref values into the ledger with provenance
    # "preference-reuse" so a repeat client is not re-interviewed.
    prog = p.add_argument_group("progressive intake (PRES-056)")
    prog.add_argument("--brief-status", dest="brief_status",
                      action="store_true",
                      help="read-only: stage plan + review-and-edit summary + "
                           "UX measurement against the 23-turn baseline")
    prog.add_argument("--reuse-preferences", dest="reuse_preferences",
                      action="store_true",
                      help="copy locked client preferences into this run's "
                           "ledger (provenance 'preference-reuse'); repeat "
                           "clients skip satisfied turns")
    prog.add_argument("--advanced-settings", dest="advanced_settings",
                      action="store_true",
                      help="read-only: advanced model/thinking/run-mode/"
                           "reserve panel with each value's source")

    # Owner style pick (F5) -- the client-side recorder for P-STYLE-PICK
    pick = p.add_argument_group("owner style pick (P-STYLE-PICK, order 4.86)")
    pick.add_argument("--style-pick", dest="style_pick", metavar="VARIANT",
                      help="record the client's A/B/C style-preview pick into "
                           "working/copy/style_preview_choice.json. REQUIRES "
                           "--owner-msg-id (the id of the client's own reply); "
                           "A/B/C, a/b/c, 'variant b' and 1/2/3 all resolve "
                           "against the offered variants")
    pick.add_argument("--owner-msg-id", dest="owner_msg_id", metavar="ID",
                      help="with --style-pick: the message id of the CLIENT's "
                           "own A/B/C reply. Mandatory -- a pick without a "
                           "resolvable owner message id is a forged approval. "
                           "With --sig-answer ID TEXT: the client's own message "
                           "carrying that answer; when the resolver proves its "
                           "text matches, the answer is recorded as directly "
                           "confirmed and needs no --sig-confirm")
    pick.add_argument("--approved-by", dest="approved_by", metavar="WHO",
                      default="owner",
                      help="with --style-pick: who approved (default 'owner')")

    # Export
    p.add_argument("--question-set", action="store_true",
                   help="export the full question bank (all modes, read-only)")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    # Fix 7 (D1): offline self-test runs without --run-dir.
    if getattr(args, "selftest", False):
        return cmd_selftest()

    if not args.run_dir:
        print("FATAL: --run-dir is required", file=sys.stderr)
        return 2

    run_dir = args.run_dir.expanduser().resolve()

    # --question-set
    if args.question_set:
        # Import here to avoid circular issues with the parser's run_dir requirement
        return cmd_question_set(args)

    # PRES-056 progressive views -- read-only except --reuse-preferences
    # (which only copies locked preferences into the ledger, never deck
    # content). Checked before the interview modes: they never answer turns.
    if getattr(args, "brief_status", None):
        return cmd_brief_status(args)
    if getattr(args, "reuse_preferences", None):
        return cmd_reuse_preferences(args)
    if getattr(args, "advanced_settings", None):
        return cmd_advanced_settings(args)

    # Owner style pick (F5) -- checked before the interview modes: it is not
    # an interview turn at all, it is the recorder for the human gateway phase.
    if getattr(args, "style_pick", None):
        return cmd_style_pick(args)

    # Signature mode
    if args.signature:
        return cmd_signature(args)

    # Standard mode: --next
    if args.next:
        return cmd_next(args)

    # Standard mode: --answer ID TEXT
    if args.answer:
        # argparse gives us nargs=2 directly as a list; we need to extract
        # question_id and text from the args
        setattr(args, 'question_id', args.answer[0])
        setattr(args, 'text', args.answer[1])
        return cmd_answer(args)

    # Standard mode: --complete
    if args.complete:
        return cmd_complete(args)

    # No mode selected
    print(json.dumps({
        "error": "No mode selected. Use one of: --next, --answer, --complete, "
                 "--brief-status, --reuse-preferences, --advanced-settings, "
                 "--signature --sig-next, --signature --sig-answer ID TEXT, "
                 "--style-pick VARIANT --owner-msg-id ID, --question-set.",
        "usage": "deck-intake-driver.py --run-dir <DIR> [--next | --answer "
                 "ID TEXT | --complete | --brief-status | --reuse-preferences | "
                 "--advanced-settings | --signature [--sig-next | --sig-answer "
                 "ID TEXT | --sig-record FILE] | --style-pick A|B|C "
                 "--owner-msg-id ID | --question-set]",
    }))
    return 2


if __name__ == "__main__":
    sys.exit(main())
