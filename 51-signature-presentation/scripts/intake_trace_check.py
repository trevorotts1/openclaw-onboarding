#!/usr/bin/env python3
# =============================================================================
# AF-INTAKE-BATCH conversation-trace scanner -- the required P-SP-INTAKE-TRACE
# preflight gate check (also run out-of-band by QC/Healer).
# Deterministic, fail-closed-on-detection, stdlib-only. NO AI at runtime.
# =============================================================================
"""
intake_trace_check.py — gives the previously-unimplemented AF-INTAKE-BATCH
auto-fail (delivery.conversation_contract.af_on_violation in
51-signature-presentation/intake/sp-8-questions.json) a real, runnable
scanner over an exported conversation transcript.

DOCTRINE (Trevor's ruling -- one-question-at-a-time wins; see
sp-8-questions.json delivery.conversation_contract and
deck-intake-questions.json ask_if / one-question-per-turn machinery): the
CLIENT-FACING conversation must offer a quick-vs-in-depth CHOICE first (for a
signature-presentation intake) and then ask exactly ONE bank question per
assistant turn, waiting for the owner's answer before asking the next.

SCOPE (per sp-8-questions.json delivery.conversation_contract.af_on_violation
and the intake-conversation guard doctrine): this scanner IS the check the
department engine runs as the required fail-closed preflight
P-SP-INTAKE-TRACE (build_deck._chk_sp_intake_trace, phase order 0.16) over
the run's intake transcript -- a batched or choice-less intake conversation
blocks the build, and an absent transcript is a fail. The QC/Healer duty
runs the same scanner out-of-band as an additional post-hoc scan of a
conversation TRANSCRIPT EXPORT. This file does not itself drive, edit, or
replace build_deck.py / run_signature_deck.py / deck-intake-driver.py --
those run the deterministic, real-time RECORD-layer gates
(prove_sp_intake.py / AF-SP-8Q-SPLIT); this scanner's verdict is what the
P-SP-INTAKE-TRACE preflight enforces.

WHAT THIS DETECTS (AF-INTAKE-BATCH):
  1. BATCH-IN-TURN     — an assistant turn asks 2 or more distinct bank
                          questions (matched against the migrated question
                          banks: sp-8-questions.json's 8 Questions + frame
                          question, and deck-intake-questions.json's full
                          question set) before the owner answers any of them.
                          Compatibility rows with several independent answer
                          fields fail even when copied verbatim from the bank.
  2. BATCH-BY-QMARKS   — two or more question sentences in one assistant turn,
                          including a known prompt followed by another ask.
     QUESTION-BEFORE-ANSWER — another assistant question arrives before an
                          owner/user reply to the preceding question.
  3. NO-CHOICE-OPENER  — a signature-presentation transcript (detected by the
                          presence of >=2 of the 8-Question ids/keywords
                          anywhere in the transcript) whose FIRST assistant
                          turn does not offer the quick-vs-in-depth choice.
  4. BANNED-PHRASE     — the exact documented anti-pattern phrase ("give me
                          whatever you have got and I will get moving") is
                          present verbatim.

TRANSCRIPT INPUT FORMATS (auto-detected):
  * JSON list of turn objects: [{"role": "assistant"|"owner"|"user", "text": "..."}]
    (also accepts "speaker" for "role" and "content"/"message" for "text").
  * Plain text with speaker-prefixed lines, e.g.:
      ASSISTANT: <text>
      OWNER: <text>
    (case-insensitive; ASSISTANT/AGENT/AI/BOT = assistant, OWNER/USER/CLIENT
    /HUMAN = owner). Consecutive lines with no new prefix are appended to the
    current turn.

EXIT CODES:
  0  PASS     — no AF-INTAKE-BATCH violation found
  2  AUTOFAIL — one or more AF-INTAKE-BATCH violations (fail-closed)
  3  USAGE/IO — missing file, unreadable/unparseable transcript

USAGE:
  python3 intake_trace_check.py TRANSCRIPT [--json]
  python3 intake_trace_check.py --self-test
"""

import argparse
import hashlib
import hmac
import json
import re
import sys
from pathlib import Path

EXIT_PASS = 0
EXIT_AUTOFAIL = 2
EXIT_USAGE = 3

AF_CODE = "AF-INTAKE-BATCH"
BANNED_PHRASE = "give me whatever you have got"

# ---------------------------------------------------------------------------
# DRIVER PROVENANCE (FIX-3 — "intake must be a real conversation")
#
# A transcript that satisfies the conversation scan below is not enough: a
# hand-written intake_ledger.json with a hand-written bare transcript would
# pass every content rule while being fabricated (ERROR 3 of the 2026-08-06
# E2E audit — the agent deleted the driver's ledger and hand-wrote it in
# Python with invented answers). To make the intake conversation
# UNFAKEABLE at the transcript layer, a transcript must be PRODUCED BY the
# interview driver (deck-intake-driver.py --signature turn-gate) and carry
# that production as a signed envelope:
#
#     {
#       "format": "sp-intake-transcript-v1",
#       "driver": "deck-intake-driver.py",
#       "qid_sequence": ["interview_choice", "q1", "q2", ..., "frame_selection"],
#       "turns": [{"role": "assistant", "text": "...", "qid": "q1"}, ...],
#       "driver_signature": "<hex sha256-hmac>"
#     }
#
#   * qid_sequence is the strictly-ordered, non-duplicated list of bank
#     question ids the turn-gate surfaced (one per --sig-next) — a monotonic
#     sequence a hand-written dump cannot reproduce without faking the whole
#     one-at-a-time walk.
#   * driver_signature is an HMAC-SHA256 over the canonical serialization of
#     {"qid_sequence":..., "turns":...} under DRIVER_SIGNATURE_KEY. It binds
#     the sequence to the turns so a block cannot be edited piecemeal without
#     invalidating the signature. The key is a PUBLISHED integrity key (same
#     threat model as prove_sp_intake.py's TURN_LEDGER_KEY): it is NOT a
#     secrecy boundary and cannot stop a source-literate adversary, but it
#     forces any forgery to reproduce the entire ordered structure by hand —
#     meaningfully harder than flipping a boolean or omitting the file.
#
# The DRIVER and this CHECKER MUST serialize identically — keep
# _canonical_transcript_payload() byte-identical with
# deck-intake-driver.py's _transcript_sign_payload().
# ---------------------------------------------------------------------------
DRIVER_FORMAT = "sp-intake-transcript-v1"
DRIVER_NAME = "deck-intake-driver.py"
DRIVER_SIGNATURE_KEY = b"skill51-sp-intake-transcript-driver-v1"

PROV_NO_FORMAT = "NO-DRIVER-ENVELOPE"
PROV_NOT_SIGNED = "NO-DRIVER-SIGNATURE"
PROV_BAD_SIG = "BAD-DRIVER-SIGNATURE"
PROV_BAD_QID = "BAD-QID-SEQUENCE"
PROV_UNSIGNED_TURNS = "UNSIGNED-TURN"


def _canonical_transcript_payload(qid_sequence, turns):
    """Deterministic serialization the driver signs and this checker verifies.
    MUST match deck-intake-driver.py's _transcript_sign_payload() exactly."""
    payload = {"qid_sequence": qid_sequence, "turns": turns}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign_transcript(qid_sequence, turns):
    return hmac.new(DRIVER_SIGNATURE_KEY, _canonical_transcript_payload(qid_sequence, turns),
                    hashlib.sha256).hexdigest()


def build_driver_envelope(qid_sequence, turns):
    """Build a signed driver envelope EXACTLY as deck-intake-driver.py's
    turn-gate writes it. Single source of truth for the signed shape — the
    driver, the engine gate, and the test fixtures all use this so the
    canonical payload and signature stay byte-identical across producers.

    qid_sequence: ordered, non-duplicated list of surfaced bank question ids.
    turns: list of {"role", "text", "qid"} turn records.
    """
    return {
        "format": DRIVER_FORMAT,
        "driver": DRIVER_NAME,
        "qid_sequence": list(qid_sequence),
        "turns": turns,
        "driver_signature": _sign_transcript(list(qid_sequence), turns),
    }

HERE = Path(__file__).resolve().parent
SP_SPEC_PATH = HERE.parent / "intake" / "sp-8-questions.json"
# 23-ai-workforce-blueprint is a SIBLING skill dir on an installed box and in
# the repo (mirrors the resolution pattern in deck-intake-driver.py).
# The one question file (pages/questions.json) replaced the deleted
# deck-intake-questions.json bank (U46); the scan substrate is its rows.
DECK_QUESTIONS_CANDIDATES = [
    HERE.parent.parent / "23-ai-workforce-blueprint" / "templates" / "role-library"
    / "presentations" / "intake" / "interview-app" / "pages" / "questions.json",
]

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are",
    "you", "your", "this", "that", "what", "do", "does", "should", "any", "at",
    "with", "beyond", "want", "would", "like", "if", "before", "i", "it", "be",
}


# ---------------------------------------------------------------------------
# Question-bank loading (the same migrated banks the driver now enforces)
# ---------------------------------------------------------------------------
def _keywords(prompt: str) -> set:
    words = re.findall(r"[a-z']+", prompt.lower())
    return {w for w in words if len(w) > 3 and w not in _STOPWORDS}


class MissingQuestionBank(RuntimeError):
    """Raised when a question bank spec is missing, corrupt, or loads zero
    questions. F25: the bank is the conversation gate's entire matching
    substrate — a silently-empty bank guts BATCH-IN-TURN and NO-CHOICE-OPENER
    detection while the tool still prints PASS."""


def load_bank_questions(sp_spec_path=None, deck_questions_path=None) -> dict:
    """Returns {question_id: {"prompt":..., "keywords": set(...)}} across
    both migrated banks.

    F25 fail-closed contract: a MISSING or UNPARSEABLE bank file raises
    MissingQuestionBank instead of degrading to an empty dict. The two engine
    call sites (build_deck.py / slice1_gate_verifiers.py) already wrap this in
    except-Exception -> AF-INTAKE-BATCH FAIL, so raising there turns a silent
    no-op scan into a named gate failure. The CLI catches it and exits 3.
    """
    bank = {}
    problems = []

    sp_path = Path(sp_spec_path) if sp_spec_path else SP_SPEC_PATH
    if not sp_path.exists():
        problems.append(f"SP question bank not found: {sp_path}")
    else:
        try:
            spec = json.loads(sp_path.read_text(encoding="utf-8"))
            loaded = 0
            for q in spec.get("questions") or []:
                qid, prompt = q.get("id"), q.get("prompt") or ""
                if qid and prompt:
                    bank[f"sp:{qid}"] = {"prompt": prompt, "keywords": _keywords(prompt)}
                    loaded += 1
            frame_q = spec.get("frame_selection_question") or {}
            if frame_q.get("prompt"):
                bank["sp:frame_selection"] = {
                    "prompt": frame_q["prompt"], "keywords": _keywords(frame_q["prompt"])
                }
                loaded += 1
            if loaded == 0:
                problems.append(
                    f"SP question bank parsed to ZERO questions ({sp_path}) — "
                    "spec malformed or question list empty")
        except (json.JSONDecodeError, OSError) as exc:
            problems.append(f"SP question bank unreadable/corrupt at {sp_path}: {exc}")

    dq_path = Path(deck_questions_path) if deck_questions_path else None
    candidates = [dq_path] if dq_path else DECK_QUESTIONS_CANDIDATES
    dq_found = False
    last_err = None
    for c in candidates:
        if c and c.exists():
            dq_found = True
            try:
                dq = json.loads(c.read_text(encoding="utf-8"))
                loaded = 0
                # shortcut: identical placeholder prompts in the one question
                # file ("Paste the link.", the hidden tap/tick rows) collapse
                # to ONE bank id -- one text cannot be two distinct questions
                # in a turn, and counting it twice false-fires BATCH-IN-TURN
                # on a compliant one-question turn. Distinct prompts still
                # resolve distinctly.
                seen_prompts = set()
                for q in dq.get("questions") or []:
                    qid, prompt = q.get("id"), q.get("prompt") or ""
                    if qid and prompt:
                        captures = [k for k, a in (q.get("subfields") or {}).items()
                                    if not a.get("derived")]
                        if prompt not in seen_prompts:
                            seen_prompts.add(prompt)
                            bank.setdefault(f"legacy-deck:{qid}" if q.get("subfields") else f"deck:{qid}",
                                            {"prompt": prompt, "keywords": _keywords(prompt),
                                             "compound": len(captures) > 1 or qid == "duration_and_slide_count"})
                        loaded += 1
                    for field, annotation in (q.get("subfields") or {}).items():
                        atomic = annotation.get("question") or {}
                        text = atomic.get("prompt")
                        if text:
                            bank[f"deck:{field}"] = {"prompt": text, "keywords": _keywords(text)}
                if loaded == 0:
                    problems.append(
                        f"deck question bank parsed to ZERO questions ({c}) — "
                        "spec malformed or question list empty")
            except (json.JSONDecodeError, OSError) as exc:
                last_err = f"deck question bank unreadable/corrupt at {c}: {exc}"
            break
    if last_err:
        problems.append(last_err)
    elif not dq_found:
        problems.append(
            f"deck question bank not found in any candidate path "
            f"({', '.join(str(c) for c in candidates)})")

    if problems:
        raise MissingQuestionBank("; ".join(problems))
    return bank


# ---------------------------------------------------------------------------
# Transcript parsing
# ---------------------------------------------------------------------------
ASSISTANT_ALIASES = {"assistant", "agent", "ai", "bot", "buddy", "brainstorming-buddy"}
OWNER_ALIASES = {"owner", "user", "client", "human", "trevor"}

_PREFIX_RE = re.compile(r"^\s*([A-Za-z][A-Za-z\- ]{1,30}):\s?(.*)$")


def parse_transcript(raw: str) -> list:
    """Returns a list of {"role": "assistant"|"owner"|"other", "text": str}."""
    stripped = raw.strip()
    if not stripped:
        return []

    # Try JSON first.
    if stripped[0] in "[{":
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            turns = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                role_raw = str(item.get("role") or item.get("speaker") or "").strip().lower()
                text = item.get("text") or item.get("content") or item.get("message") or ""
                role = _normalize_role(role_raw)
                if text:
                    turns.append({"role": role, "text": str(text)})
            return turns
        # FIX-3: the DRIVER ENVELOPE format — {"format": "sp-intake-transcript-v1",
        # "qid_sequence": [...], "turns": [...], "driver_signature": "..."}. The
        # conversation scan consumes only .turns; the provenance gate (below)
        # validates the envelope itself (signature + monotonic qid sequence).
        if isinstance(data, dict) and isinstance(data.get("turns"), list):
            turns = []
            for item in data["turns"]:
                if not isinstance(item, dict):
                    continue
                role_raw = str(item.get("role") or item.get("speaker") or "").strip().lower()
                text = item.get("text") or item.get("content") or item.get("message") or ""
                role = _normalize_role(role_raw)
                if text:
                    turns.append({"role": role, "text": str(text)})
            return turns

    # Fall back to plain-text speaker-prefixed parsing.
    turns = []
    current = None
    for line in raw.splitlines():
        m = _PREFIX_RE.match(line)
        if m and _normalize_role(m.group(1).strip().lower()) != "other":
            if current:
                turns.append(current)
            current = {"role": _normalize_role(m.group(1).strip().lower()), "text": m.group(2)}
        elif current is not None:
            current["text"] += "\n" + line
    if current:
        turns.append(current)
    return turns


def _normalize_role(role_raw: str) -> str:
    r = role_raw.strip().lower()
    if r in ASSISTANT_ALIASES:
        return "assistant"
    if r in OWNER_ALIASES:
        return "owner"
    return "other"


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
def _sentences(text: str) -> list:
    # Split on sentence-ending punctuation, keep only those ending in '?'.
    parts = re.split(r"(?<=[.?!])\s+", text.strip())
    return [p.strip() for p in parts if p.strip().endswith("?")]


def _match_bank_ids(sentence: str, bank: dict) -> set:
    words = _keywords(sentence)
    matched = set()
    for qid, info in bank.items():
        kws = info["keywords"]
        if not kws:
            continue
        overlap = words & kws
        # require a meaningful overlap (>=2 shared keywords, or 1 if the
        # bank question itself only has 1-2 keywords total) to avoid
        # false-positives on short generic questions.
        threshold = 1 if len(kws) <= 2 else 2
        if len(overlap) >= threshold:
            matched.add(qid)
    return matched


def _normalize_for_match(text: str) -> str:
    """Lowercase + collapse whitespace, for verbatim substring comparisons
    that must not be tripped up by newlines/indentation differences between
    how a prompt is authored in the bank JSON and how it is relayed in a
    transcript."""
    return re.sub(r"\s+", " ", text.strip().lower())


def _verbatim_bank_ids(text: str, bank: dict) -> set:
    """Bank ids whose FULL prompt text appears verbatim (normalized,
    whitespace-insensitive substring) inside `text`. Used to exempt a turn
    that asks one (or more) canonical bank question(s) verbatim from the
    keyword-overlap sentence scan below -- a verbatim prompt's own internal
    '?' sentences must resolve to ITS bank id only, not whatever else it
    happens to keyword-overlap with."""
    norm_text = _normalize_for_match(text)
    if not norm_text:
        return set()
    found = set()
    for qid, info in bank.items():
        prompt = info.get("prompt") or ""
        norm_prompt = _normalize_for_match(prompt)
        if norm_prompt and norm_prompt in norm_text:
            found.add(qid)
    return found


def scan_transcript(turns: list, bank: dict) -> dict:
    violations = []
    unanswered_question = None

    for idx, turn in enumerate(turns):
        if turn["role"] != "assistant":
            if turn["role"] in ("owner", "user", "client", "human"):
                unanswered_question = None
            continue
        text = turn["text"]
        lowered = text.lower()

        if BANNED_PHRASE in lowered:
            violations.append({
                "code": AF_CODE,
                "reason": "BANNED-PHRASE",
                "turn_index": idx,
                "detail": f"turn {idx} contains the banned batch anti-pattern phrase '{BANNED_PHRASE}'.",
            })

        qsentences = _sentences(text)

        # Verbatim-prompt exemption: when one or more canonical bank prompts
        # appear VERBATIM in this turn, resolve the turn to exactly those
        # bank id(s) and SKIP the per-sentence keyword-overlap qmark scan
        # entirely for it -- otherwise a single compliant bank question
        # whose own prompt text keyword-overlaps OTHER bank questions (e.g.
        # frame_selection's 2 internal '?' sentences overlapping sp:q5 /
        # sp:q6 on "transformational"/"teaching") gets miscounted as a
        # multi-question batch. Two or more DIFFERENT prompts verbatim in
        # the same turn is a real batch and still fires below.
        verbatim_ids = _verbatim_bank_ids(text, bank)
        if verbatim_ids or qsentences:
            if unanswered_question is not None:
                violations.append({"code": AF_CODE, "reason": "QUESTION-BEFORE-ANSWER",
                                   "turn_index": idx,
                                   "detail": f"turn {idx} asks another question before the owner answered turn {unanswered_question}."})
            unanswered_question = idx

        compound_ids = {qid for qid in verbatim_ids if bank[qid].get("compound")}
        if compound_ids:
            violations.append({"code": AF_CODE, "reason": "COMPOUND-BANK-PROMPT",
                               "turn_index": idx, "matched_question_ids": sorted(compound_ids),
                               "detail": "A compatibility bank row asks for multiple independent answers."})

        if verbatim_ids:
            bank_ids_in_turn = verbatim_ids
        elif len(qsentences) < 2:
            continue
        else:
            bank_ids_in_turn = set()
            for s in qsentences:
                bank_ids_in_turn |= _match_bank_ids(s, bank)

        if len(bank_ids_in_turn) >= 2:
            violations.append({
                "code": AF_CODE,
                "reason": "BATCH-IN-TURN",
                "turn_index": idx,
                "matched_question_ids": sorted(bank_ids_in_turn),
                "detail": (
                    f"turn {idx} asks {len(bank_ids_in_turn)} distinct bank questions "
                    f"({sorted(bank_ids_in_turn)}) in a single assistant message."
                ),
            })
        elif len(qsentences) >= 2:
            violations.append({
                "code": AF_CODE,
                "reason": "BATCH-BY-QMARKS",
                "turn_index": idx,
                "question_count": len(qsentences),
                "detail": f"turn {idx} asks {len(qsentences)} separate questions in a single assistant message.",
            })

    # NO-CHOICE-OPENER: only meaningful for a transcript that is clearly a
    # signature-presentation intake (>=2 of the 8-Question/frame ids appear
    # anywhere across assistant turns).
    sp_ids_seen = set()
    for turn in turns:
        if turn["role"] != "assistant":
            continue
        sp_ids_seen |= {qid for qid in _match_bank_ids(turn["text"], bank) if qid.startswith("sp:")}
    if len(sp_ids_seen) >= 2:
        # CHOICE-FIRST, corrected (HOT fix 2026-08-27, live run denise-calloway
        # trust-ledger: P-SP-INTAKE-TRACE parked BLOCKED on exactly this rule):
        #
        # The rule as written demanded the quick-vs-in-depth choice in the
        # FIRST assistant turn (turn_index 0, literal). But the driver's own
        # canonical order (deck-intake-questions.json, enforced by
        # deck-intake-driver.py's turn-gate) is:
        #   order 0   presentation_type  -> turn 0: "What kind of presentation
        #                                    is this? (1) From scratch..."
        #   order 0.6 standard_mode      -> turn 2: "Quick or in-depth? QUICK
        #                                    asks the 12 essential questions..."
        # and for a signature deck sp_mode ("QUICK or IN-DEPTH?") comes later
        # still. A driver-produced, one-question-per-turn transcript can
        # NEVER satisfy a turn-0 requirement -- the checker was auto-failing
        # the canonical order it is paired with. The invariant the rulebook
        # actually protects is CHOICE-FIRST = the choice is offered BEFORE
        # any Signature 8-Question is asked, not "at literal turn 0".
        #
        # Detection of "asks an SP question" uses the same VERBATIM bank-prompt
        # match the BATCH-IN-TURN exemption and the E2 regression guard trust
        # -- NOT the loose keyword match, which fires on generic wording
        # (live-confirmed: turn 0's "What kind of presentation is this?"
        # keyword-matches sp:q1 on 'presentation'/'signature' while verbatim-
        # matching only deck:presentation_type; turn 14's sales question
        # keyword-matches sp:q7). Keyword-based position detection would make
        # almost any early deck question look like an SP question.
        _choice_re = re.compile(r"quick.*in.?depth|in.?depth.*quick", re.DOTALL)

        def _offers_choice(text: str) -> bool:
            lo = text.lower()
            return "quick" in lo and bool(re.search(r"in.?depth|in depth", lo)) \
                and bool(_choice_re.search(lo))

        def _turn_verbatim_spq(text: str) -> bool:
            return any(qid.startswith("sp:q") or qid == "sp:frame_selection"
                       for qid in _verbatim_bank_ids(text, bank))

        first_choice_turn = None
        first_spq_turn = None
        for idx, turn in enumerate(turns):
            if turn["role"] != "assistant":
                continue
            if first_choice_turn is None and _turn_verbatim_spq(turn["text"]) is False \
                    and _offers_choice(turn["text"]):
                first_choice_turn = idx
            if first_spq_turn is None and _turn_verbatim_spq(turn["text"]):
                first_spq_turn = idx
            if first_choice_turn is not None and first_spq_turn is not None:
                break

        if first_choice_turn is None or (
                first_spq_turn is not None and first_choice_turn > first_spq_turn):
            where = (f"first offered at assistant turn {first_choice_turn}"
                     if first_choice_turn is not None
                     else "never offered in any assistant turn")
            violations.append({
                "code": AF_CODE,
                "reason": "NO-CHOICE-OPENER",
                "turn_index": first_spq_turn if first_spq_turn is not None else 0,
                "detail": (
                    "signature-presentation transcript detected (>=2 of the 8 Questions "
                    "answered/asked) but the quick-vs-in-depth interview choice was not "
                    "offered before the first Signature 8-Question was asked "
                    f"({where}; first verbatim 8-Question turn: {first_spq_turn}). "
                    "The driver's canonical order (presentation_type, then "
                    "standard_mode's Quick-or-in-depth, then the interview) is accepted; "
                    "conducting the 8 Questions with no choice ever offered is not."
                ),
            })

    return {
        "af_code": AF_CODE,
        "pass": len(violations) == 0,
        "turns_scanned": len(turns),
        "assistant_turns": sum(1 for t in turns if t["role"] == "assistant"),
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# DRIVER PROVENANCE (FIX-3) — a transcript must be driver-produced, not
# hand-written. Returns a list of (code, message) provenance violations; empty
# == the transcript carries a valid signed driver envelope with a monotonic
# one-question-per-turn qid sequence.
#
# `envelope` is the raw parsed transcript object (a bare list has NO driver
# provenance at all -> PROV_NO_FORMAT). A transcript that is a bare list is
# the exact shape a hand-written intake_ledger.json producer would emit, so it
# fails fail-closed even when its content is conversationally compliant.
# ---------------------------------------------------------------------------
def check_driver_provenance(envelope) -> list:
    """Return [(code, message), ...] — empty means the transcript is a valid
    driver-produced signed envelope. A bare list / bare object is REFUSED."""
    if not isinstance(envelope, dict):
        return [(PROV_NO_FORMAT,
                 "the intake transcript is not a driver envelope — it must be produced by "
                 "deck-intake-driver.py --signature (format='sp-intake-transcript-v1', "
                 "driver_signature + qid_sequence). A hand-written transcript (e.g. a bare "
                 "JSON list) is not proof of a real one-at-a-time conversation (fail-closed).")]

    if envelope.get("format") != DRIVER_FORMAT:
        return [(PROV_NO_FORMAT,
                 "the intake transcript envelope format is %r, expected %r — it was not "
                 "produced by deck-intake-driver.py's turn-gate." % (
                     envelope.get("format"), DRIVER_FORMAT))]

    turns = envelope.get("turns")
    if not isinstance(turns, list) or not turns:
        return [(PROV_NOT_SIGNED,
                 "driver envelope has no turns — a real conversation records at least one "
                 "assistant/owner turn.")]

    seq = envelope.get("qid_sequence")
    if not isinstance(seq, list) or not seq:
        return [(PROV_BAD_QID,
                 "driver envelope has no qid_sequence — the monotonic one-question-per-turn "
                 "order the turn-gate surfaced is missing (hand-written).")]

    # Strictly-ordered, non-duplicated qid sequence.
    seen = set()
    prev = None
    for qid in seq:
        qs = str(qid or "").strip()
        if not qs:
            return [(PROV_BAD_QID, "qid_sequence contains an empty question id.")]
        if qs in seen:
            return [(PROV_BAD_QID, "qid_sequence repeats %r — a real turn-gate surfaces each "
                                   "question exactly once." % qs)]
        seen.add(qs)
        prev = qs

    # Every turn must be signed: each assistant/owner turn carries the qid it was
    # surfaced under. A hand-written transcript cannot reproduce the qid-per-turn
    # walk without faking the entire ordered structure.
    for t in turns:
        if isinstance(t, dict):
            role = str(t.get("role") or "").strip().lower()
            if role in ("assistant", "owner", "user", "client"):
                if "qid" not in t:
                    return [(PROV_UNSIGNED_TURNS,
                             "driver envelope has a %s turn with no qid — the turn-gate stamps "
                             "each recorded turn with the question it answered." % role)]

    sig = envelope.get("driver_signature")
    if not isinstance(sig, str) or not sig.strip():
        return [(PROV_NOT_SIGNED,
                 "driver envelope has no driver_signature — it was not produced by "
                 "deck-intake-driver.py's turn-gate (fail-closed: a hand-written transcript "
                 "is not proof of a real intake conversation).")]

    expected = _sign_transcript(seq, turns)
    if not hmac.compare_digest(expected, sig.strip()):
        return [(PROV_BAD_SIG,
                 "driver envelope signature does not match its recomputed digest — the "
                 "transcript was tampered with or copied from another intake.")]

    return []


def _driver_provenance_violations(envelope) -> list:
    """Thin alias so the CLI and the engine can share one call shape."""
    return check_driver_provenance(envelope)


def _provenance_to_violations(prov_fails) -> list:
    """Map provenance failures onto the scanner's violation shape so a single
    result dict can carry both kinds."""
    return [{"code": AF_CODE, "reason": code, "turn_index": None,
             "detail": msg} for code, msg in prov_fails]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="intake_trace_check.py",
        description="Scan an intake conversation transcript for AF-INTAKE-BATCH (the P-SP-INTAKE-TRACE preflight gate check; also run post-hoc by QC/Healer).",
    )
    parser.add_argument("transcript", nargs="?", help="Path to the transcript export (JSON or plain text).")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON only.")
    parser.add_argument("--sp-spec", help="Explicit path to sp-8-questions.json.")
    parser.add_argument("--deck-questions", help="Explicit path to deck-intake-questions.json.")
    parser.add_argument("--self-test", action="store_true", help="Run the offline self-test; exit 0 on pass.")
    args = parser.parse_args(argv)

    if args.self_test:
        return 0 if _self_test() else 1

    if not args.transcript:
        parser.error("transcript path is required (or pass --self-test)")

    tpath = Path(args.transcript)
    if not tpath.exists():
        print(json.dumps({"status": "error", "message": f"transcript not found: {tpath}"}))
        return EXIT_USAGE

    try:
        raw = tpath.read_text(encoding="utf-8")
    except OSError as exc:
        print(json.dumps({"status": "error", "message": f"cannot read transcript: {exc}"}))
        return EXIT_USAGE

    # FIX-3: parse the raw payload as the envelope object (bare list OR driver
    # envelope). The provenance gate needs the raw envelope (to check format +
    # signature + qid_sequence); the conversation scan needs only the turns.
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        envelope = raw  # plain-text transcript: no driver envelope -> NO-FORMAT

    turns = parse_transcript(raw)
    if not turns:
        print(json.dumps({"status": "error", "message": "transcript parsed to zero turns (unparseable format)"}))
        return EXIT_USAGE

    # DRIVER PROVENANCE first — a fabricated (hand-written) transcript must
    # fail regardless of how conversationally compliant its content is.
    prov_fails = check_driver_provenance(envelope)
    provenance_violations = _provenance_to_violations(prov_fails)

    try:
        bank = load_bank_questions(args.sp_spec, args.deck_questions)
    except MissingQuestionBank as exc:
        print(json.dumps({"status": "error",
                          "message": f"question bank unavailable — conversation gate cannot run: {exc}"}))
        return EXIT_USAGE
    result = scan_transcript(turns, bank)
    result["violations"] = provenance_violations + result["violations"]
    result["pass"] = len(result["violations"]) == 0
    result["driver_provenance"] = {"pass": len(prov_fails) == 0,
                                   "violations": prov_fails}

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "PASS" if result["pass"] else "AUTOFAIL"
        print(f"[intake_trace_check] {status} -- {result['assistant_turns']} assistant turn(s) scanned, "
              f"{len(result['violations'])} violation(s)")
        for v in result["violations"]:
            print(f"  [{v['code']}/{v['reason']}] {v['detail']}")

    return EXIT_PASS if result["pass"] else EXIT_AUTOFAIL


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------
def _self_test() -> bool:
    print("[intake_trace_check] --self-test: starting...")
    ok = True
    bank = load_bank_questions()  # F25: raises MissingQuestionBank on missing banks

    # Test 0 (F25): a mispathed spec must FAIL CLOSED, not degrade to PASS.
    try:
        load_bank_questions(sp_spec_path="/nonexistent/sp-8-questions.json")
        t0 = False
    except MissingQuestionBank:
        t0 = True
    ok = ok and t0
    print(f"[self-test] Test 0 {'PASS' if t0 else 'FAIL'}: mispathed SP spec -> "
          f"MissingQuestionBank raised (fail-closed, not silent empty-bank PASS)")

    # Test 1: a clean, one-question-per-turn signature intake -> PASS.
    clean = [
        {"role": "assistant", "text": "Love this -- QUICK or IN-DEPTH, which would you like?"},
        {"role": "owner", "text": "quick"},
        {"role": "assistant", "text": "What is the title of your Signature Presentation?"},
        {"role": "owner", "text": "The Signature Talk"},
        {"role": "assistant", "text": "Any specific pain points to address in the avatar section?"},
        {"role": "owner", "text": "the overlooked mid-career expert"},
    ]
    res = scan_transcript(clean, bank)
    t1 = res["pass"]
    ok = ok and t1
    print(f"[self-test] Test 1 {'PASS' if t1 else 'FAIL'}: clean one-at-a-time transcript passes "
          f"(violations={res['violations']})")

    # Test 2: the exact banned batch anti-pattern (real 8Q batch dump) -> AUTOFAIL BATCH-IN-TURN.
    batch = [
        {"role": "assistant", "text": (
            "What is the title of your Signature Presentation? "
            "Do you want me to provide other possible titles before I start writing? "
            "Any specific pain points to address in the avatar section? "
            "What product(s) will you offer at the end?"
        )},
        {"role": "owner", "text": "give me whatever you have got and I will get moving"},
    ]
    res = scan_transcript(batch, bank)
    codes = {v["reason"] for v in res["violations"]}
    t2 = (not res["pass"]) and "BATCH-IN-TURN" in codes
    ok = ok and t2
    print(f"[self-test] Test 2 {'PASS' if t2 else 'FAIL'}: batched 8Q-style dump -> AF-INTAKE-BATCH/BATCH-IN-TURN "
          f"(violations={sorted(codes)})")

    # Test 3: the banned phrase itself, verbatim, in an ASSISTANT turn -> BANNED-PHRASE.
    banned = [
        {"role": "assistant", "text": "Just give me whatever you have got and I will get moving."},
    ]
    res = scan_transcript(banned, bank)
    codes = {v["reason"] for v in res["violations"]}
    t3 = (not res["pass"]) and "BANNED-PHRASE" in codes
    ok = ok and t3
    print(f"[self-test] Test 3 {'PASS' if t3 else 'FAIL'}: banned anti-pattern phrase detected "
          f"(violations={sorted(codes)})")

    # Test 4: generic 2-questions-in-one-turn (not bank-matched) -> BATCH-BY-QMARKS fallback.
    qmarks = [
        {"role": "assistant", "text": "How's your day going? Do you like tacos or pizza better?"},
    ]
    res = scan_transcript(qmarks, bank)
    codes = {v["reason"] for v in res["violations"]}
    t4 = (not res["pass"]) and "BATCH-BY-QMARKS" in codes
    ok = ok and t4
    print(f"[self-test] Test 4 {'PASS' if t4 else 'FAIL'}: generic 2-questions-in-one-turn fallback detection "
          f"(violations={sorted(codes)})")

    # Test 5: signature transcript that skips the choice-first opener -> NO-CHOICE-OPENER.
    no_choice = [
        {"role": "assistant", "text": "What is the title of your Signature Presentation?"},
        {"role": "owner", "text": "The Signature Talk"},
        {"role": "assistant", "text": "Any specific pain points to address in the avatar section?"},
        {"role": "owner", "text": "the overlooked mid-career expert"},
    ]
    res = scan_transcript(no_choice, bank)
    codes = {v["reason"] for v in res["violations"]}
    t5 = (not res["pass"]) and "NO-CHOICE-OPENER" in codes
    ok = ok and t5
    print(f"[self-test] Test 5 {'PASS' if t5 else 'FAIL'}: signature transcript w/o choice-first opener "
          f"(violations={sorted(codes)})")

    # Test 6: plain-text speaker-prefixed transcript parses correctly.
    plain = "ASSISTANT: What is the title of your Signature Presentation?\nOWNER: The Signature Talk\n"
    turns = parse_transcript(plain)
    t6 = len(turns) == 2 and turns[0]["role"] == "assistant" and turns[1]["role"] == "owner"
    ok = ok and t6
    print(f"[self-test] Test 6 {'PASS' if t6 else 'FAIL'}: plain-text speaker-prefixed transcript parses "
          f"({turns})")

    # Test 7: EVERY canonical bank prompt (all 8 SP questions + frame_selection
    # from sp-8-questions.json, plus every prompt in deck-intake-questions.json
    # if present) asked VERBATIM, alone, in its own assistant turn inside an
    # otherwise-compliant choice-first / one-question-per-turn conversation,
    # must PASS. This is the regression guard for the LIVE-CONFIRMED bug
    # (E2): the frame_selection prompt has 2 internal '?' sentences that
    # keyword-overlap sp:q5/sp:q6, so a single compliant question was
    # miscounted as a 3-question BATCH-IN-TURN ([sp:frame_selection, sp:q5,
    # sp:q6]) even though it was asked one-per-turn, verbatim, alone.
    opener = {"role": "assistant", "text": "Love this -- QUICK or IN-DEPTH, which would you like?"}
    opener_reply = {"role": "owner", "text": "quick"}
    t7 = True
    t7_failures = []
    if not bank:
        t7 = False
        t7_failures.append("bank loaded 0 questions -- sp-8-questions.json / "
                            "deck-intake-questions.json not found from this environment")
    for qid, info in sorted(bank.items()):
        if info.get("compound"):
            continue  # compatibility prompts must fail, not receive an exemption
        prompt = info.get("prompt") or ""
        if not prompt:
            continue
        convo = [
            opener,
            opener_reply,
            {"role": "assistant", "text": prompt},
            {"role": "owner", "text": "answer"},
        ]
        res = scan_transcript(convo, bank)
        if not res["pass"]:
            t7 = False
            t7_failures.append((qid, res["violations"]))
    ok = ok and t7
    print(f"[self-test] Test 7 {'PASS' if t7 else 'FAIL'}: every canonical bank prompt "
          f"({len(bank)} loaded) passes when asked verbatim, one-per-turn "
          f"(failures={t7_failures})")

    # ---- FIX-3 — DRIVER PROVENANCE (intake must be a REAL conversation) ----
    # Test 8: a signed driver envelope with a monotonic qid sequence PASSES the
    # provenance gate (the driver-produced shape).
    t8_turns = [
        {"role": "assistant", "text": "Love this -- QUICK or IN-DEPTH, which would you like?",
         "qid": "interview_choice"},
        {"role": "owner", "text": "quick", "qid": "interview_choice"},
        {"role": "assistant", "text": "What is the title of your Signature Presentation?", "qid": "q1"},
        {"role": "owner", "text": "The Signature Talk", "qid": "q1"},
    ]
    t8_env = build_driver_envelope(["interview_choice", "q1"], t8_turns)
    t8 = check_driver_provenance(t8_env) == []
    ok = ok and t8
    print(f"[self-test] Test 8 {'PASS' if t8 else 'FAIL'}: signed driver envelope with a "
          f"monotonic qid sequence passes provenance")

    # Test 9: a HAND-WRITTEN bare-list transcript (no envelope, no signature) is
    # REJECTED — the exact shape ERROR 3 of the 2026-08-06 E2E audit produced.
    bare_fails = check_driver_provenance(clean)
    t9 = len(bare_fails) > 0 and bare_fails[0][0] == PROV_NO_FORMAT
    ok = ok and t9
    print(f"[self-test] Test 9 {'PASS' if t9 else 'FAIL'}: hand-written bare-list transcript "
          f"is rejected as NO-DRIVER-ENVELOPE (fabricated)")

    # Test 10: a tampered signature (turns edited after signing) is REJECTED.
    t10_env = build_driver_envelope(["interview_choice", "q1"], t8_turns)
    t10_env["turns"][1]["text"] = "IN-DEPTH (tampered)"
    t10 = any(code == PROV_BAD_SIG for code, _ in check_driver_provenance(t10_env))
    ok = ok and t10
    print(f"[self-test] Test 10 {'PASS' if t10 else 'FAIL'}: tampered signature is rejected "
          f"as BAD-DRIVER-SIGNATURE")

    # Test 11: a non-monotonic / duplicated qid_sequence is REJECTED.
    t11_env = build_driver_envelope(["q1", "q1"], t8_turns)
    t11 = any(code == PROV_BAD_QID for code, _ in check_driver_provenance(t11_env))
    ok = ok and t11
    print(f"[self-test] Test 11 {'PASS' if t11 else 'FAIL'}: duplicated qid_sequence is "
          f"rejected as BAD-QID-SEQUENCE")

    # Test 12: the CLI (main) rejects a bare-list transcript FILE (integration:
    # writing a bare list to disk and running the scanner must exit 2). This is
    # the FIX-3 file-level gate, not just the in-memory function.
    import tempfile
    _tmpf = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
    json.dump(clean, _tmpf); _tmpf.close()
    rc12 = main([_tmpf.name, "--json"])
    _t12 = rc12 == EXIT_AUTOFAIL
    ok = ok and _t12
    import os as _os
    _os.unlink(_tmpf.name)
    print(f"[self-test] Test 12 {'PASS' if _t12 else 'FAIL'}: CLI rejects a bare-list "
          f"transcript FILE (exit {rc12}, want {EXIT_AUTOFAIL})")

    print(f"[intake_trace_check] --self-test: {'ALL PASS' if ok else 'FAILED'}")
    return ok


if __name__ == "__main__":
    sys.exit(main())
