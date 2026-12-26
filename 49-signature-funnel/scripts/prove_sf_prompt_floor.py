#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prove_sf_prompt_floor.py — fail-closed two-floor gate for Signature Funnel image
prompts (Kie.ai gpt-image-2-6). A clone of the presentations two-floor prompt gate
(structural-block / density), with the LENGTH floor measured by the shared KIE rule 12
enforcer (shared-utils/kie_prompt_enforcer.py) instead of a band of its own.

THE TWO FLOORS (both must clear or the prompt NEVER reaches a paid Kie call):
  FLOOR 1 — LENGTH: strict 95 percent <= stripped chars <= 100 percent of the verified
            model max (F18 2026-11-07; below 95 fails, above the max fails, an unknown max
            refuses). -> AF-FUN-PROMPT-FLOOR / -CEILING
  FLOOR 2 — STRUCTURE/EXCELLENCE: a real rich prompt carries the load-bearing blocks:
    * the SIGNATURE GRADE BLOCK fingerprint (the canonical grade paragraph, 2.4). -> AF-FUN-PROMPT-GRADE
    * a final-paragraph NEGATIVE BLOCK with at least one 'Do not ' imperative.     -> AF-FUN-PROMPT-NEGATIVE
    * >= 220 distinct words (padding one paragraph to length has few distinct words).-> AF-FUN-PROMPT-DENSITY
    * NO em dashes anywhere (presentations-inherited model-safety rule).           -> AF-FUN-PROMPT-EMDASH
    * TYPOGRAPHY discipline: a text-bearing prompt (e.g. Sec 11) carries a
      spelling-lock directive AND the exact baked words; a non-text prompt states
      "no text / no letters / no words".                                          -> AF-FUN-PROMPT-TYPO
    * STYLE CARD (Q18, fix spec M4): when the intake names a Skill 45 style_card_id, every
      prompt carries that card's LONG tier VERBATIM as the Brand-Style portion of block 8,
      ahead of the negative directives (the slice is hashed against the card).   -> AF-FUN-PROMPT-STYLE-CARD

CLONE PROVENANCE (cited): build_deck.py REQUIRED_STRUCTURAL_BLOCKS
+ _missing_structural_blocks, PROMPT_MIN_DISTINCT_WORDS density gate. Measured on the SAME
stripped text the char gate measures; any self-reported length in the ledger is IGNORED.

stdlib only. Exit 0 = pass, exit 2 = violation, exit 3 = usage/fail-closed.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

def _load_kie_prompt_enforcer():
    """Find shared-utils/kie_prompt_enforcer.py (repo checkout or installed skills tree) and import it."""
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    dirs = [p / "shared-utils" for p in Path(__file__).resolve().parents]
    dirs += ([Path(envd) / "shared-utils"] if envd else []) + [
        Path.home() / ".openclaw" / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")]
    for d in dirs:
        if (d / "kie_prompt_enforcer.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            import kie_prompt_enforcer
            return kie_prompt_enforcer
    raise ImportError("shared-utils/kie_prompt_enforcer.py not found; install or update the onboarding skills")


KPE = _load_kie_prompt_enforcer()


def _load_prompt_policy():
    """The ONE canonical prompt policy (shared-utils/prompt_policy.py)."""
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    dirs = [p / "shared-utils" for p in Path(__file__).resolve().parents]
    dirs += ([Path(envd) / "shared-utils"] if envd else []) + [
        Path.home() / ".openclaw" / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")]
    for d in dirs:
        if (d / "prompt_policy.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            import prompt_policy
            return prompt_policy
    return None


POLICY = _load_prompt_policy()


def _load_design_intelligence():
    """shared-utils/signature_launch/design_intelligence.py (the one read-only Skill 45 reader)."""
    import importlib.util
    envd = os.environ.get("OPENCLAW_SKILLS_DIR")
    dirs = [p / "shared-utils" for p in Path(__file__).resolve().parents]
    dirs += ([Path(envd) / "shared-utils"] if envd else []) + [
        Path.home() / ".openclaw" / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")]
    for d in dirs:
        path = d / "signature_launch" / "design_intelligence.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("signature_launch_design_intelligence", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return None


DI = _load_design_intelligence()

EXIT_OK = 0
EXIT_VIOLATION = 2
EXIT_FAILCLOSED = 3

# --- prompt length: KIE rule 12 (owner order 2026-10-05), measured by the shared enforcer ----------
# 95 to 100 percent of the model maxLength, hard floor 80 percent (AF-FUN-PROMPT-FLOOR), hard ceiling
# 100 percent (AF-FUN-PROMPT-CEILING). The limit comes from Skill 74 prompt-budget; no band lives here.
IMAGE_MODEL_DEFAULT = "gpt-image-2-6/sunburst-text-to-image"
PROMPT_MIN_DISTINCT_WORDS = 220  # AF-FUN-PROMPT-DENSITY: catches paragraph-repeat padding

# The canonical SIGNATURE GRADE BLOCK (SACRED IP) — embedded verbatim in block 4 of
# every image prompt (funnel_structure / IMPROVED-FRAMEWORK-v2 §2.4 and MASTERDOC §4).
# This constant is the single source of truth for the verbatim-containment gate below.
_GRADE_BLOCK = (
    "Render this image in the Trevor Otts Signature aesthetic, and treat this grading "
    "direction as the single most important instruction in this prompt. The color is "
    "extremely vibrant and boldly saturated: push global saturation to roughly 140 percent "
    "of natural, so every hue reads jewel-rich and electric, never muddy, never washed out, "
    "never polite. The image is heavily and deliberately color-graded like a high-fashion "
    "editorial cover with deep crushed inky shadows set against luminous glowing highlights. "
    "This is signature color: vivid, graded, unforgettable. Every human subject is lit and "
    "graded with melanin-true intelligence, deep skin tones rendered rich and dimensional."
)

# SIGNATURE GRADE BLOCK fingerprints — a FAST PRE-CHECK only (a canonical phrase must be
# somewhere in the prompt). Passing a fingerprint no longer CLEARS the gate: the verbatim
# containment check below is authoritative (funnel_structure / IMPROVED-FRAMEWORK-v2 §2.4).
GRADE_FINGERPRINTS = (
    "140 percent",
    "signature color",
    "melanin-true",
    "signature aesthetic",
    "signature grade",
)

# FIX-IMG-06: the "verbatim" grade-block requirement is enforced as normalized
# containment vs the canonical _GRADE_BLOCK — NOT any-of-five short substrings (the
# words "signature grade" alone previously cleared it). A prompt passes only when it
# carries the real block: >= 85% of its sentences present (normalized) OR a contiguous
# >= 600-normalized-char verbatim run of the block. Fingerprints remain a fast pre-check.
GRADE_MIN_SENTENCE_RATIO = 0.85
GRADE_CONTIGUOUS_NORM_CHARS = 600
_NORM_RE = re.compile(r"[^a-z0-9]+")

# Negative-block imperative and text-presence markers.
NEGATIVE_IMPERATIVE = "do not "
NO_TEXT_MARKERS = (
    "no text", "no letters", "no words", "without any text", "no typography",
    "zero text", "no lettering",
)
SPELLING_LOCK_TOKENS = (
    "spelling-lock", "spelling lock", "letter-for-letter", "letter for letter",
    "spelled exactly", "exact spelling", "render this exact", "reads exactly",
)

# em dash + unicode variants (model-safety rule; the source forbids em dashes in prompts)
EM_DASH_CHARS = ("—", "–", "―")  # em dash, en dash, horizontal bar

_WORD_RE = re.compile(r"[a-z0-9]+")


def _stripped(text: Any) -> str:
    return str(text).strip()


def _distinct_words(text: str) -> int:
    return len({m.group(0) for m in _WORD_RE.finditer(text.lower())})


def _normalize_for_match(text: str) -> str:
    """Lowercase, fold every run of non-alphanumeric (punctuation/whitespace) to a
    single space, and strip. Verbatim grade-block containment is measured on THIS
    form so that spacing/punctuation drift never masks a genuinely-missing block."""
    return _NORM_RE.sub(" ", str(text).lower()).strip()


def _grade_sentences() -> List[str]:
    """The canonical grade block split into normalized sentences (empties dropped)."""
    return [n for n in (_normalize_for_match(s) for s in _GRADE_BLOCK.split(".")) if n]


def _contiguous_block_present(prompt_norm: str, block_norm: str, window: int) -> bool:
    """True iff any contiguous `window`-char slice of the normalized grade block
    appears verbatim in the normalized prompt. A block shorter than `window` can
    never produce a >= window contiguous match, so returns False (fail-closed)."""
    if len(block_norm) < window:
        return False
    for i in range(0, len(block_norm) - window + 1):
        if block_norm[i:i + window] in prompt_norm:
            return True
    return False


def _check_grade_block(stripped: str, lc: str, who: str) -> List[Tuple[str, str]]:
    """FIX-IMG-06: normalized VERBATIM containment of the canonical _GRADE_BLOCK.
    Fingerprints are a fast pre-check only; clearing them does NOT clear the gate."""
    # Fast pre-check: no fingerprint at all -> the canonical block is nowhere near.
    if not any(fp in lc for fp in GRADE_FINGERPRINTS):
        return [("AF-FUN-PROMPT-GRADE",
                 f"{who}: the SIGNATURE GRADE BLOCK is not embedded "
                 f"(no fingerprint of {list(GRADE_FINGERPRINTS)} present)")]
    prompt_norm = _normalize_for_match(stripped)
    sentences = _grade_sentences()
    present = [s for s in sentences if s in prompt_norm]
    ratio = (len(present) / len(sentences)) if sentences else 0.0
    if ratio >= GRADE_MIN_SENTENCE_RATIO:
        return []
    if _contiguous_block_present(prompt_norm, _normalize_for_match(_GRADE_BLOCK),
                                 GRADE_CONTIGUOUS_NORM_CHARS):
        return []
    missing = [s for s in sentences if s not in present]
    miss_preview = "; ".join(s[:48] + ("..." if len(s) > 48 else "")
                             for s in missing[:3]) or "(none isolated)"
    return [("AF-FUN-PROMPT-GRADE",
             f"{who}: the SIGNATURE GRADE BLOCK appears only in fragments "
             f"({len(present)}/{len(sentences)} canonical sentences = {ratio * 100:.0f}% "
             f"< {GRADE_MIN_SENTENCE_RATIO * 100:.0f}%, and no contiguous "
             f">={GRADE_CONTIGUOUS_NORM_CHARS}-char verbatim run) — missing e.g.: {miss_preview}")]


STYLE_CARD_CODE = "AF-FUN-PROMPT-STYLE-CARD"


def _check_style_card(stripped: str, card: Dict[str, str], who: str) -> List[Tuple[str, str]]:
    """AF-FUN-PROMPT-STYLE-CARD: the registered Skill 45 card's LONG tier is embedded VERBATIM in
    block 8 (Brand-Style), ahead of the always-on negative directives. The slice found in the prompt
    is hashed and must equal the card's own hash, so a paraphrase, a truncation or a card the run
    never read cannot pass. A global 'Do not' is not enough: a negative must FOLLOW the card text."""
    tier = card["long_tier"]
    at = stripped.rfind(tier)
    if at < 0:
        return [(STYLE_CARD_CODE,
                 f"{who}: the intake names style card {card['id']} (Q18) but its LONG tier "
                 f"(sha256 {card['sha256'][:12]}, {len(tier)} chars) is not embedded verbatim as the "
                 "Brand-Style portion of block 8; a requested style is never silently dropped")]
    found = hashlib.sha256(stripped[at:at + len(tier)].encode("utf-8")).hexdigest()
    if found != card["sha256"]:
        return [(STYLE_CARD_CODE, f"{who}: the style card slice hashes to {found[:12]}, not the card's "
                                  f"{card['sha256'][:12]}")]
    if NEGATIVE_IMPERATIVE not in stripped[at + len(tier):].lower():
        return [(STYLE_CARD_CODE,
                 f"{who}: style card {card['id']} is present but no negative directive ('Do not ...') "
                 "follows it; block 8 is the card text ahead of the always-on negatives")]
    return []


def _resolve_requested_card(ledger: Dict[str, Any], intake_card_id: Optional[str]
                            ) -> Tuple[Optional[Dict[str, str]], List[Tuple[str, str]]]:
    """(card, violations). The intake (the brief) is authoritative; a ledger that names another card
    than the intake does is a violation. No card requested -> (None, [])."""
    ledger_id = str(ledger.get("style_card_id") or "").strip() or None
    intake_id = str(intake_card_id or "").strip() or None
    if intake_id and ledger_id and ledger_id.lower() != intake_id.lower():
        return None, [(STYLE_CARD_CODE, f"the prompt ledger names style card {ledger_id!r} but the intake "
                                        f"asked for {intake_id!r}")]
    card_id = intake_id or ledger_id
    if not card_id:
        return None, []
    if DI is None:
        return None, [(STYLE_CARD_CODE, f"style card {card_id!r} was requested but the shared Skill 45 reader "
                                        "(shared-utils/signature_launch/design_intelligence.py) is not installed")]
    try:
        return DI.resolve_style_card(card_id), []
    except DI.DesignIntelligenceError as exc:
        return None, [(STYLE_CARD_CODE, f"style card {card_id!r} cannot be read: {exc}")]


def _brief_style_card_id(brief_path: Optional[str]) -> Optional[str]:
    """The Q18 answer in the locked brief (answers.q18_style_card_id, else a top-level style_card_id)."""
    if not brief_path:
        return None
    brief = json.loads(Path(brief_path).read_text(encoding="utf-8"))
    if not isinstance(brief, dict):
        raise ValueError("the brief is not a JSON object")
    answers = brief.get("answers") if isinstance(brief.get("answers"), dict) else {}
    value = answers.get("q18_style_card_id", brief.get("style_card_id"))
    return str(value).strip() or None if value is not None else None


def _adapter_path() -> Optional[Path]:
    """Skill 74's transport, or None. KIE_LIVE_ADAPTER_PATH="" disables the bridge (66's own rule)."""
    env = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    if env is not None:
        return Path(env) if env and Path(env).is_file() else None
    roots = [Path(__file__).resolve().parents[2]]
    if os.environ.get("OPENCLAW_SKILLS_DIR"):
        roots.append(Path(os.environ["OPENCLAW_SKILLS_DIR"]))
    roots += [Path.home() / ".openclaw" / "skills", Path("/data/.openclaw/skills")]
    for root in roots:
        for name in ("74-kie-live-adapter", "kie-live-adapter"):
            p = root / name / "scripts" / "kie_live_adapter.py"
            if p.is_file():
                return p
    return None

# G-8: one check per (model, prompt sha). The adapter resolves a schema once per model;
# re-shelling per ledger row would multiply that cost for no extra proof.
_ADAPTER_CACHE: Dict[Tuple[str, str], Optional[Dict[str, Any]]] = {}

def _adapter_prompt_budget(model: str, text: str) -> Optional[Dict[str, Any]]:
    """G-8 — run the SAME `prompt-budget --check` Skill 74 runs, at Skill 49's submit path.

    The fix plan's A3 is explicit: the length check must live at the call site and must use
    the transport's own mechanism, so Skill 49 and Skill 74 can never hold two bands. This
    shells the adapter's own CLI (the command a human runs) rather than importing it, so
    there is exactly one implementation. Returns the adapter's `data` block with the
    transport's exit_code, or None when the adapter cannot answer (absent, broken, timeout)
    — in which case the canonical policy service alone governs, exactly as before.

    The result can only ADD refusals (see evaluate_prompt): it never clears a prompt the
    canonical service refused, so this change cannot let anything through.
    """
    if not text or not model:
        return None
    key = (str(model), hashlib.sha256(text.encode("utf-8")).hexdigest())
    if key in _ADAPTER_CACHE:
        return _ADAPTER_CACHE[key]
    path = _adapter_path()
    if path is None:
        _ADAPTER_CACHE[key] = None
        return None
    try:
        proc = subprocess.run(
            [sys.executable, str(path), "prompt-budget", "--model", str(model),
             "--check", "--prompt-file", "-"],
            input=text, capture_output=True, text=True, timeout=60,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    except (OSError, subprocess.SubprocessError):
        _ADAPTER_CACHE[key] = None
        return None
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        _ADAPTER_CACHE[key] = None
        return None
    if not isinstance(payload, dict):
        _ADAPTER_CACHE[key] = None
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    got = dict(data)
    got["exit_code"] = int(got.get("exit_code") or 0) or int(proc.returncode)
    got["state"] = payload.get("state")
    got["error"] = payload.get("error")
    got["warnings"] = list(payload.get("warnings") or [])
    _ADAPTER_CACHE[key] = got
    return got

def evaluate_prompt(record: Dict[str, Any], style_card: Optional[Dict[str, str]] = None
                    ) -> Tuple[List[Tuple[str, str]], Optional[Dict[str, Any]]]:
    """Return (list of (AF-code, message), frozen policy receipt). Empty failures == clean.

    The length verdict and the frozen hash come from the ONE canonical policy service.
    A record that carries `prompt_sha256` (the review artifact's hash) is bound to the
    SAME frozen string; a stale review fails rather than authorizing a different prompt.
    """
    fails: List[Tuple[str, str]] = []
    receipt = None
    who = f"page '{record.get('page_type', '?')}' section {record.get('section', '?')}"
    prompt = record.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        fails.append(("AF-FUN-PROMPT-FLOOR", f"{who}: empty / whitespace-only prompt"))
        return fails, receipt

    stripped = _stripped(prompt)
    lc = stripped.lower()
    model = str(record.get("model") or IMAGE_MODEL_DEFAULT)

    # FLOOR 1 — length band (strict 95-100 percent through the one policy service)
    if POLICY is not None:
        receipt = POLICY.freeze(stripped, model=model,
                                review_ref=record.get("prompt_sha256"),
                                job_id=record.get("job_id"))
        if not receipt["verdict"]["ok"]:
            status = receipt["verdict"]["status"]
            code = "AF-FUN-PROMPT-CEILING" if status == "ABOVE_MAX" else "AF-FUN-PROMPT-FLOOR"
            # A3: this prover is the P2-PROMPTS phase over ledgers already on disk, so it cannot
            # claim a prompt "was not sent". The submit path (Skill 74, _prompt_gate) refuses the
            # same band before its HTTP call, which is what makes the prompt unsubmittable.
            fails.append((code, f"{who}: {receipt['verdict']['message']}; the Kie submit path "
                                "refuses this prompt before its HTTP call"))
    else:
        verdict = KPE.check(model, stripped)
        if not verdict["ok"]:
            code = "AF-FUN-PROMPT-CEILING" if verdict["status"] == "ABOVE_MAX" else "AF-FUN-PROMPT-FLOOR"
            fails.append((code, f"{who}: {verdict['message']}; the Kie submit path "
                                "refuses this prompt before its HTTP call"))
        receipt = {"final_prompt_sha256": verdict.get("prompt_sha256"),
                   "count": verdict.get("count"), "max": verdict.get("max"),
                   "ratio": verdict.get("ratio"),
                   "policy_version": verdict.get("policy_version"),
                   "payload_sha256": None}

    # FLOOR 1b (G-8) — THE TRANSPORT'S OWN CHECK, at this submit path.
    # Skill 74's `prompt-budget --check` is the command the paid transport itself runs. It can
    # only ADD a refusal here: a prompt the canonical service already refused stays refused,
    # and one it accepted can still be refused by the transport. The reverse never happens.
    adapter = _adapter_prompt_budget(model, stripped)
    if adapter is not None:
        exit_code = int(adapter.get("exit_code") or 0)
        if exit_code in (3, 4) or adapter.get("state") == "fail":
            code = "AF-FUN-PROMPT-CEILING" if exit_code == 4 else "AF-FUN-PROMPT-FLOOR"
            msg = (adapter.get("error") or {}).get("msg") or adapter.get("status") or "refused"
            fails.append((code, f"{who}: Skill 74 prompt-budget --check refused it "
                                f"({msg}, exit {exit_code}); refused before any Kie submit"))

    # FLOOR 1c (G-9) — WARN-AND-EXPAND IS NOT A PASS. The 80-to-below-95 band emits a warning
    # naming the characters to ADD. If that warning is still on the verdict, the prompt was never
    # expanded, so certifying it would ship a short prompt as if it were compliant. Fail closed.
    # Only a length warning counts: the resolved limit carries informational provenance notes
    # (e.g. "owner cap governs over the vendor schema"), and refusing those would be noise.
    verdict_warnings = list(((receipt or {}).get("verdict") or {}).get("warnings") or [])
    unexpanded = [w for w in verdict_warnings
                  if "warn and expand" in str(w).lower()
                  or ("add " in str(w).lower() and "percent band" in str(w).lower())]
    if not unexpanded and adapter is not None and int(adapter.get("exit_code") or 0) == 5:
        # Exit 5 is the transport's own warn-and-expand / out-of-band answer. It is not a
        # refusal by itself, but it is never an expansion either: fail closed here.
        unexpanded = [str(adapter.get("status") or "warn-and-expand")]
    if unexpanded:
        fails.append(("AF-FUN-PROMPT-UNEXPANDED",
                      f"{who}: the length verdict carries {len(unexpanded)} unexpanded "
                      f"warn-and-expand warning(s) — expand the prompt to the target band before "
                      f"submit; first: {unexpanded[0]}"))

    # FLOOR 2 — density
    distinct = _distinct_words(stripped)
    if distinct < PROMPT_MIN_DISTINCT_WORDS:
        fails.append(("AF-FUN-PROMPT-DENSITY",
                      f"{who}: only {distinct} distinct words (< {PROMPT_MIN_DISTINCT_WORDS}) — "
                      "reads as repetition padding, not a genuinely rich prompt"))

    # FLOOR 2 — signature grade block (FIX-IMG-06: verbatim containment, not a fingerprint)
    fails.extend(_check_grade_block(stripped, lc, who))

    # FLOOR 2 — negative block imperative
    if NEGATIVE_IMPERATIVE not in lc:
        fails.append(("AF-FUN-PROMPT-NEGATIVE",
                      f"{who}: no negative block ('Do not ...' imperative) in the prompt"))

    # FLOOR 2 — em dash ban
    for ch in EM_DASH_CHARS:
        if ch in stripped:
            fails.append(("AF-FUN-PROMPT-EMDASH",
                          f"{who}: contains an em/en dash ({ch!r}) — forbidden in image prompts "
                          "(model-safety rule)"))
            break

    # FLOOR 2 — typography discipline
    text_bearing = bool(record.get("text_bearing"))
    if text_bearing:
        if not any(tok in lc for tok in SPELLING_LOCK_TOKENS):
            fails.append(("AF-FUN-PROMPT-TYPO",
                          f"{who}: text-bearing prompt lacks a spelling-lock directive"))
        words = record.get("words")
        if isinstance(words, list) and words:
            for w in words:
                if str(w).strip() and str(w).strip().lower() not in lc:
                    fails.append(("AF-FUN-PROMPT-TYPO",
                                  f"{who}: baked word {w!r} is not present verbatim in the prompt body"))
                    break
        else:
            fails.append(("AF-FUN-PROMPT-TYPO",
                          f"{who}: text-bearing prompt declares no 'words' array to spelling-lock"))
    else:
        if not any(m in lc for m in NO_TEXT_MARKERS):
            fails.append(("AF-FUN-PROMPT-TYPO",
                          f"{who}: non-text prompt does not state 'no text / no letters / no words'"))

    # FLOOR 2 — Q18 style card (fix spec M4): the card's LONG tier, verbatim, in block 8
    if style_card is not None:
        fails.extend(_check_style_card(stripped, style_card, who))

    return fails, receipt


def verify(ledger: Dict[str, Any], style_card_id: Optional[str] = None
           ) -> Tuple[List[Tuple[str, str]], List[str]]:
    violations: List[Tuple[str, str]] = []
    notes: List[str] = []
    card, card_violations = _resolve_requested_card(ledger, style_card_id)
    violations.extend(card_violations)
    if card is not None:
        notes.append(f"style card {card['id']} (LONG tier sha256 {card['sha256']}) is required in block 8 "
                     "of every prompt (Q18)")
    prompts = ledger.get("prompts")
    if not isinstance(prompts, list) or not prompts:
        violations.append(("AF-FUN-PROMPT-FLOOR", "prompt ledger carries no non-empty 'prompts' array"))
        return violations, notes
    for rec in prompts:
        if not isinstance(rec, dict):
            violations.append(("AF-FUN-PROMPT-FLOOR", "a prompt entry is not an object"))
            continue
        got, receipt = evaluate_prompt(rec, card)
        violations.extend(got)
        if receipt:
            # A4: the owner rule's 80-to-below-95 percent band PASSES with a warn-and-expand
            # warning naming the characters to ADD. That verdict was dropped here (the string
            # "warning" appeared zero times in this file). Surfaced here; the same verdict
            # fails closed at FLOOR 1c (AF-FUN-PROMPT-UNEXPANDED).
            for warning in (receipt.get("verdict") or {}).get("warnings") or []:
                notes.append("WARNING (prompt policy) %s section %s: %s"
                             % (rec.get("page_type", "?"), rec.get("section", "?"), warning))
            payload_sha = (POLICY.payload_sha256(
                {"model": str(rec.get("model") or IMAGE_MODEL_DEFAULT),
                 "input": {"prompt": receipt.get("prompt")}})
                if POLICY is not None and receipt.get("prompt") is not None else None)
            notes.append(
                "frozen %s section %s: %s chars, %.2f%% of %s, prompt sha256 %s, payload %s"
                % (rec.get("page_type", "?"), rec.get("section", "?"), receipt.get("count"),
                   receipt.get("ratio") or 0.0, receipt.get("max"),
                   receipt.get("final_prompt_sha256"), payload_sha))
    notes.append(f"checked {len(prompts)} image prompt(s) against the strict 95-100 percent band")
    return violations, notes


# ===========================================================================
# FIX-IMG-07 — COVERAGE (the --structure mode).
# ---------------------------------------------------------------------------
# The two-floor gate above proves each prompt that IS present is rich enough. It
# says nothing about whether the ledger is COMPLETE: a 2-prompt ledger for a
# 12-section, 5-page funnel cleared P2, and a 2-image media ledger certified a
# ~40-image funnel. This mode cross-checks the prompt ledger AND the media ledger
# against the REQUIRED (page_type, section) image set derived deterministically
# from structure/funnel_structure.json (profiles + funnel_matrix) + the brief's
# funnel_size, per MASTERDOC §4 (every numbered copy section carries one signature
# image; the Thank-You page carries one celebratory hero; the Checkout order page
# carries none). Missing pairs fail closed:
#   * a prompt ledger missing a required slot  -> AF-FUN-PROMPT-COVERAGE
#   * a media ledger missing a required slot    -> AF-FUN-IMG-COVERAGE
# ===========================================================================

# A page-level requirement (">= 1 image on this page, no per-section split") is
# carried as this sentinel section key so thank-you/one-hero pages are honored.
ANY_IMAGE = "*"


class StructureError(Exception):
    """Raised when the funnel structure / size cannot resolve -> fail-closed (exit 3)."""


def _default_structure_path() -> Path:
    """structure/funnel_structure.json beside the skill (mirror of prove_sf_graph)."""
    return Path(__file__).resolve().parent.parent / "structure" / "funnel_structure.json"


def load_structure(structure_path: Optional[Path] = None) -> Dict[str, Any]:
    path = structure_path or _default_structure_path()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StructureError(f"cannot load funnel structure {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise StructureError(f"funnel structure {path} is not a JSON object")
    return data


def _norm_section(sec: Any) -> str:
    return str(sec).strip()


def required_image_pairs(size: Any,
                         structure: Dict[str, Any]) -> List[Tuple[str, str]]:
    """The ordered required (page_type, section_key) image set for a funnel size.

    section_key is str(section) for a numbered copy section, or ANY_IMAGE ('*')
    for a page that requires >= 1 image with no per-section split (Thank-You). A
    page whose policy declares zero images (Checkout order page) contributes none.
    Source of truth: funnel_matrix[size] (which pages) + profiles[page].sections
    (which sections) + the image_coverage.page_policies overrides — all in
    structure/funnel_structure.json, per MASTERDOC §4."""
    matrix = structure.get("funnel_matrix")
    if not isinstance(matrix, dict) or not matrix:
        raise StructureError("funnel_structure.json carries no funnel_matrix")
    key = str(size)
    pages = matrix.get(key)
    if not isinstance(pages, list) or not pages:
        raise StructureError(
            f"funnel_size {size!r} is not a matrix key (known sizes: "
            f"{sorted(k for k in matrix if k.isdigit())})")
    profiles = structure.get("profiles") if isinstance(structure.get("profiles"), dict) else {}
    coverage = structure.get("image_coverage") if isinstance(structure.get("image_coverage"), dict) else {}
    page_policies = coverage.get("page_policies") if isinstance(coverage.get("page_policies"), dict) else {}

    pairs: List[Tuple[str, str]] = []
    for raw_page in pages:
        page = str(raw_page).strip()
        if not page:
            continue
        profile = profiles.get(page) if isinstance(profiles.get(page), dict) else {}
        policy = page_policies.get(page) if isinstance(page_policies.get(page), dict) else None
        # 1) explicit per-page policy wins (unless it re-opts into per_section).
        if policy is not None and not policy.get("per_section", False):
            try:
                min_images = int(policy.get("min_images", 0))
            except (TypeError, ValueError):
                min_images = 0
            if min_images >= 1:
                pairs.append((page, ANY_IMAGE))
            continue  # min_images == 0 -> no image required (e.g. checkout)
        # 2) a page with numbered copy sections -> one image per section.
        sections = profile.get("sections")
        if isinstance(sections, list) and sections:
            for sec in sections:
                pairs.append((page, _norm_section(sec)))
            continue
        # 3) a section-less page: thank-you (one hero) needs >= 1; a microcopy-only
        #    order page needs none; anything else defensively needs >= 1.
        if profile.get("thank_you"):
            pairs.append((page, ANY_IMAGE))
        elif profile.get("microcopy_only"):
            continue
        else:
            pairs.append((page, ANY_IMAGE))
    return pairs


def _index_records(records: List[Any]) -> Tuple[set, set]:
    """(present (page_type, section) pairs, present page_types) for a record list."""
    pairs: set = set()
    pages: set = set()
    for rec in records:
        if not isinstance(rec, dict):
            continue
        page = str(rec.get("page_type", "")).strip()
        if not page:
            continue
        pages.add(page)
        sec = rec.get("section")
        if sec is not None and str(sec).strip():
            pairs.add((page, _norm_section(sec)))
    return pairs, pages


def coverage_violations(required: List[Tuple[str, str]],
                        records: List[Any],
                        af_code: str,
                        kind: str) -> List[Tuple[str, str]]:
    """List the required image slots that `records` does NOT cover. A concrete
    (page, section) requirement is met by a matching record; an ANY_IMAGE
    requirement is met by ANY record on that page."""
    present_pairs, present_pages = _index_records(records)
    missing: List[str] = []
    for page, sec in required:
        if sec == ANY_IMAGE:
            if page not in present_pages:
                missing.append(f"{page}:<any-image>")
        elif (page, sec) not in present_pairs:
            missing.append(f"{page}:{sec}")
    if missing:
        return [(af_code,
                 f"the {kind} ledger is missing {len(missing)} of {len(required)} required image "
                 f"slot(s) per MASTERDOC §4 (a partial ledger can never certify a full funnel) — "
                 f"missing: {', '.join(missing)}")]
    return []


def verify_structure(size: Any,
                     ledger: Dict[str, Any],
                     structure: Optional[Dict[str, Any]] = None
                     ) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Coverage cross-check for one ledger. Auto-detects kind by content:
    a `prompts` array is checked for AF-FUN-PROMPT-COVERAGE; an `images` array for
    AF-FUN-IMG-COVERAGE; a ledger carrying both is checked for both. A ledger with
    neither array is a fail-closed usage error (raised by the caller)."""
    structure = structure if structure is not None else load_structure()
    required = required_image_pairs(size, structure)
    violations: List[Tuple[str, str]] = []
    notes: List[str] = []
    prompts = ledger.get("prompts")
    images = ledger.get("images")
    checked_any = False
    if isinstance(prompts, list):
        checked_any = True
        violations.extend(coverage_violations(required, prompts, "AF-FUN-PROMPT-COVERAGE", "prompt"))
        notes.append(f"prompt coverage: {len(prompts)} prompt(s) vs {len(required)} required slot(s)")
    if isinstance(images, list):
        checked_any = True
        violations.extend(coverage_violations(required, images, "AF-FUN-IMG-COVERAGE", "media"))
        notes.append(f"image coverage: {len(images)} image(s) vs {len(required)} required slot(s)")
    if not checked_any:
        raise StructureError(
            "ledger carries neither a 'prompts' nor an 'images' array — nothing to "
            "coverage-check (fail-closed; a vacuous PASS is never allowed)")
    return violations, notes


def _resolve_size(explicit: Optional[str], brief_path: Optional[str]) -> int:
    """Resolve the funnel size from --funnel-size or the brief's funnel_size."""
    if explicit is not None:
        try:
            return int(explicit)
        except (TypeError, ValueError):
            raise StructureError(f"--funnel-size {explicit!r} is not an integer")
    if brief_path:
        try:
            brief = json.loads(Path(brief_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StructureError(f"cannot read --brief {brief_path}: {exc}")
        size = brief.get("funnel_size") if isinstance(brief, dict) else None
        if not isinstance(size, int):
            raise StructureError(f"brief {brief_path} has no integer funnel_size (got {size!r})")
        return size
    raise StructureError("no funnel size — pass --funnel-size N or --brief brief.json")


# ---------------------------------------------------------------------------
# IO
# ---------------------------------------------------------------------------
def _load_json(path: str) -> Any:
    if path == "-":
        return json.loads(sys.stdin.read())
    return json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))


def _report(violations, notes) -> None:
    for note in notes:
        print(f"NOTE: {note}")
    if not violations:
        print("PASS: every image prompt clears the two-floor gate (KIE rule 12 length band).")
        return
    print(f"FAIL: {len(violations)} prompt violation(s) — the Kie submit path refuses a failing "
          "prompt before its HTTP call.")
    for code, msg in violations:
        print(f"  VIOLATION [{code}] {msg}")


# ---------------------------------------------------------------------------
# Self-test fixtures.
# ---------------------------------------------------------------------------
# A large distinct-word vocabulary so the valid fixture clears the density floor without padding.
_VOCAB = (
    "commanding runway editorial wardrobe tailored silk velvet emerald sapphire crimson "
    "amber onyx pearl bronze copper indigo scarlet marigold teal magenta ivory obsidian "
    "posture stance confidence composition foreground midground background aperture bokeh "
    "strobe softbox rimlight backlight golden dawn dusk horizon skyline atelier boulevard "
    "sculpted cheekbones jawline gaze intensity serenity triumph resilience momentum ascent "
    "photographer hasselblad medium format microcontrast grain filmic tackssharp focal plane "
    "gallery canvas frame lighting texture material couture threadwork embroidery lapel cuff "
    "hue chroma luminance vibrance grade cinematic palette contrast shadow highlight radiance "
    "portrait figure silhouette angle profile symmetry asymmetry negative space rulethirds "
    "brand emerald deep green accent statement garment jewelry adornment regal spiritual deco "
    "oilpaint depth painterly stroke pigment saturation dimensional warmth undertone glow "
    "electric jeweltone disruptive provocative unforgettable striking scrolling thumb stops"
)


def _budget_or_unavailable() -> Dict[str, Any]:
    """Rule 12 band for the default model; fail closed with the plain ADAPTER_UNAVAILABLE message."""
    b = KPE.budget_for(IMAGE_MODEL_DEFAULT)
    if b is None:
        raise StructureError("ADAPTER_UNAVAILABLE: %s"
                             % KPE.check(IMAGE_MODEL_DEFAULT, "")["message"])
    return b


def _target() -> int:
    """The middle of the rule 12 target band for the default image model (self-test fixtures)."""
    b = _budget_or_unavailable()
    return (b["target_min"] + b["max"]) // 2


def _valid_photo_prompt(target: Optional[int] = None) -> str:
    target = target or _target()
    body = ("A single commanding subject fills the frame in a fashion-show hero portrait. "
            "SUBJECT AND WARDROBE: an editorial figure in brand-color couture. "
            "COMPOSITION AND SHOT: eye level, off center left on rule of thirds. ")
    body += _GRADE_BLOCK + " "
    body += "LIGHTING: studio strobe with a rim light carving the silhouette. "
    body += "QUALITY AND RENDER: 2K editorial finish, medium format microcontrast. "
    body += "FACIAL INTELLIGENCE: deep skin tones rendered rich and dimensional, never ashy. "
    body += "No text, no letters, no words anywhere in the image. "
    # extend with distinct vocabulary until the length target is met (no em dashes)
    words = (_VOCAB + " ").split()
    i = 0
    while len(body) < target:
        body += words[i % len(words)] + " "
        i += 1
    body += ("BRAND STYLE AND NEGATIVE BLOCK: fashion show rendered as gallery art. "
             "Do not produce flat, muted, pastel, desaturated, washed out, or low contrast color. "
             "Do not add any text. Do not distort hands, eyes, or teeth.")
    return body


def _valid_typography_prompt(target: Optional[int] = None) -> str:
    target = target or _target()
    body = ("An art gallery interior with three framed canvases. TYPOGRAPHY: each canvas "
            "carries one big bold artistic word, spelling-lock each string letter for letter, "
            'the words "DECIDE" and "COMMIT" and "RISE" spelled exactly as written. ')
    body += _GRADE_BLOCK + " "
    body += "LIGHTING: gallery track lighting grazing each canvas. "
    words = (_VOCAB + " ").split()
    i = 0
    while len(body) < target:
        body += words[i % len(words)] + " "
        i += 1
    body += ("BRAND STYLE AND NEGATIVE BLOCK. Do not misspell any word. "
             "Do not add any words other than those specified. Do not distort the letterforms.")
    return body


FIXTURE_CARD_ID = "FN-TEST-001"
FIXTURE_CARD_TIER = ("Bold cinematic gold funnel style: hero subject on the left third, headline room on the "
                     "right, rich metallic gold accents against deep emerald. Do not place text over any face.")


@contextlib.contextmanager
def fixture_library():
    """A throwaway Skill 45 library holding one funnel style card (FN-TEST-001), for the self-test and the
    negative-test battery. DIU_LIBRARY_DIR points at it for the block and is restored on exit."""
    tmp = Path(tempfile.mkdtemp(prefix="sf_style_card_"))
    saved = os.environ.get("DIU_LIBRARY_DIR")
    try:
        (tmp / "funnel-page-designs").mkdir(parents=True)
        (tmp / "INDEX.md").write_text(
            "| Sig # | ID | Style Name | One-Line Summary | Status | Ver | Date | File Path |\n|---|---|---|---|---|---|---|---|\n"
            f"| 1 | {FIXTURE_CARD_ID} | Fixture | fixture | production | v1.0 | 2026-11-10 | "
            "funnel-page-designs/FN-TEST-001.md |\n", encoding="utf-8")
        (tmp / "funnel-page-designs" / "FN-TEST-001.md").write_text(
            f"# {FIXTURE_CARD_ID}\n\n### LONG (<=19,000 chars)\n```\n{FIXTURE_CARD_TIER}\n```\n", encoding="utf-8")
        os.environ["DIU_LIBRARY_DIR"] = str(tmp)
        yield tmp
    finally:
        if saved is None:
            os.environ.pop("DIU_LIBRARY_DIR", None)
        else:
            os.environ["DIU_LIBRARY_DIR"] = saved
        shutil.rmtree(tmp, ignore_errors=True)


def _carded_photo_prompt() -> str:
    """A passing photo prompt whose block 8 carries the fixture card's LONG tier ahead of the negatives."""
    marker = "BRAND STYLE AND NEGATIVE BLOCK:"
    base = _valid_photo_prompt()
    assert marker in base
    return base.replace(marker, f"{marker} {FIXTURE_CARD_TIER} ", 1)


def _valid_ledger() -> Dict[str, Any]:
    return {
        "funnel_type": "signature_funnel",
        "prompts": [
            {"page_type": "main", "section": 1, "aspect_ratio": "16:9",
             "text_bearing": False, "prompt": _valid_photo_prompt()},
            {"page_type": "main", "section": 11, "aspect_ratio": "16:9",
             "text_bearing": True, "words": ["DECIDE", "COMMIT", "RISE"],
             "prompt": _valid_typography_prompt()},
        ],
    }


def _violation_cases():
    def too_short(led):
        led["prompts"][0]["prompt"] = "short prompt " * 5
    def too_long(led):
        led["prompts"][0]["prompt"] = _valid_photo_prompt(_budget_or_unavailable()["max"] + 200)
    def no_grade(led):
        p = _valid_photo_prompt().replace("140 percent", "a bit more").replace(
            "signature color", "regular color").replace("melanin-true", "even").replace(
            "Signature aesthetic", "plain look")
        led["prompts"][0]["prompt"] = p
    def no_negative(led):
        p = _valid_photo_prompt()
        led["prompts"][0]["prompt"] = p.replace("Do not ", "Please avoid ")
    def em_dash(led):
        p = _valid_photo_prompt()
        led["prompts"][0]["prompt"] = p + " a striking subject — the hero of the page."
    def typo_notext(led):
        p = _valid_photo_prompt().replace("No text, no letters, no words anywhere in the image. ", "")
        led["prompts"][0]["prompt"] = p
    def typo_nolock(led):
        p = _valid_typography_prompt()
        for tok in SPELLING_LOCK_TOKENS:
            p = p.replace(tok, "written").replace(tok.title(), "written")
        p = p.replace("spelling-lock", "written").replace("spelled exactly", "written")
        led["prompts"][1]["prompt"] = p
    def density(led):
        # long enough but only a few distinct words repeated
        led["prompts"][0]["text_bearing"] = False
        led["prompts"][0]["prompt"] = ((_GRADE_BLOCK.split(".")[0] + ". no text here. do not add text. ")
                                       + "signature color grade vibrant bold " * 400)

    def grade_fingerprint_only(led):
        # FIX-IMG-06 anti-gaming: a fingerprint phrase ("signature grade") is present
        # but the canonical block is NOT — the old any-of-five substring gate cleared
        # this; verbatim containment must now reject it.
        p = _valid_photo_prompt().replace(
            _GRADE_BLOCK, "The overall look should feel like signature grade work. ")
        led["prompts"][0]["prompt"] = p

    def style_card_missing(led):
        # Q18 answered, block 8 never got the card: the default Signature look would ship instead.
        led["style_card_id"] = FIXTURE_CARD_ID

    def style_card_paraphrased(led):
        led["style_card_id"] = FIXTURE_CARD_ID
        for rec in led["prompts"]:
            rec["prompt"] = _carded_photo_prompt().replace("rich metallic gold accents", "gold-ish accents")

    def style_card_unregistered(led):
        led["style_card_id"] = "FN-NOPE-404"

    def _mk(fn):
        led = _valid_ledger()
        fn(led)
        return led

    return [
        ("too_short", "AF-FUN-PROMPT-FLOOR", lambda: _mk(too_short)),
        ("too_long", "AF-FUN-PROMPT-CEILING", lambda: _mk(too_long)),
        ("no_grade_block", "AF-FUN-PROMPT-GRADE", lambda: _mk(no_grade)),
        ("no_negative_block", "AF-FUN-PROMPT-NEGATIVE", lambda: _mk(no_negative)),
        ("em_dash", "AF-FUN-PROMPT-EMDASH", lambda: _mk(em_dash)),
        ("typo_missing_no_text", "AF-FUN-PROMPT-TYPO", lambda: _mk(typo_notext)),
        ("typo_missing_spelling_lock", "AF-FUN-PROMPT-TYPO", lambda: _mk(typo_nolock)),
        ("density_padding", "AF-FUN-PROMPT-DENSITY", lambda: _mk(density)),
        ("grade_fingerprint_only", "AF-FUN-PROMPT-GRADE", lambda: _mk(grade_fingerprint_only)),
        ("style_card_missing_from_block_8", STYLE_CARD_CODE, lambda: _mk(style_card_missing)),
        ("style_card_paraphrased", STYLE_CARD_CODE, lambda: _mk(style_card_paraphrased)),
        ("style_card_unregistered", STYLE_CARD_CODE, lambda: _mk(style_card_unregistered)),
    ]


# --- FIX-IMG-07 coverage fixtures -------------------------------------------
def _full_coverage_prompts(size: int) -> Dict[str, Any]:
    """A prompt ledger whose (page_type, section) set exactly covers the required
    image set for `size` (prompt bodies are irrelevant to the coverage gate)."""
    required = required_image_pairs(size, load_structure())
    prompts = []
    for page, sec in required:
        section = 1 if sec == ANY_IMAGE else sec
        prompts.append({"page_type": page, "section": section, "prompt": "covered"})
    return {"funnel_type": "signature_funnel", "prompts": prompts}


def _floor_passing_full_prompts(size: int) -> Dict[str, Any]:
    """A prompt ledger that covers the required set for `size` AND whose every prompt
    clears the two-floor gate — used by the orchestrator self-test so a valid run
    passes BOTH the P2 floor gate and the P2 coverage cross-check."""
    required = required_image_pairs(size, load_structure())
    prompts = []
    for page, sec in required:
        if page == "main" and str(sec) == "11":
            prompts.append({"page_type": page, "section": 11, "text_bearing": True,
                            "words": ["DECIDE", "COMMIT", "RISE"],
                            "prompt": _valid_typography_prompt()})
        else:
            section = "hero" if sec == ANY_IMAGE else sec
            prompts.append({"page_type": page, "section": section, "text_bearing": False,
                            "prompt": _valid_photo_prompt()})
    return {"funnel_type": "signature_funnel", "prompts": prompts}


def _full_coverage_images(size: int) -> Dict[str, Any]:
    """A media ledger whose image records exactly cover the required set for `size`."""
    required = required_image_pairs(size, load_structure())
    images = []
    for page, sec in required:
        section = "hero" if sec == ANY_IMAGE else sec
        images.append({"page_type": page, "section": section,
                       "kie_task_id": f"kie_{page}_{section}",
                       "media_url": f"https://storage.gohighlevel.com/loc/x/{page}-{section}.png"})
    return {"funnel_type": "signature_funnel", "images": images}


def run_coverage_self_test() -> bool:
    ok = True
    structure = load_structure()
    for size in (3, 5, 7):
        required = required_image_pairs(size, structure)
        # (a) a full-coverage prompt ledger clears AF-FUN-PROMPT-COVERAGE.
        v, _ = verify_structure(size, _full_coverage_prompts(size), structure)
        if v:
            ok = False
            print(f"COVERAGE SELF-TEST FAIL: full prompt coverage (size {size}) flagged: {v}")
        else:
            print(f"COVERAGE SELF-TEST ok: full prompt coverage (size {size}) PASSES ({len(required)} slots).")
        # (b) a full-coverage media ledger clears AF-FUN-IMG-COVERAGE.
        v, _ = verify_structure(size, _full_coverage_images(size), structure)
        if v:
            ok = False
            print(f"COVERAGE SELF-TEST FAIL: full image coverage (size {size}) flagged: {v}")
        else:
            print(f"COVERAGE SELF-TEST ok: full image coverage (size {size}) PASSES ({len(required)} slots).")
        # (c) a 2-prompt ledger for a full funnel is caught (AF-FUN-PROMPT-COVERAGE).
        skimpy_p = {"prompts": [{"page_type": "main", "section": 1, "prompt": "x"},
                                {"page_type": "main", "section": 2, "prompt": "y"}]}
        v, _ = verify_structure(size, skimpy_p, structure)
        codes = {c for c, _ in v}
        if "AF-FUN-PROMPT-COVERAGE" in codes:
            print(f"COVERAGE SELF-TEST ok: 2-prompt ledger (size {size}) -> AF-FUN-PROMPT-COVERAGE.")
        else:
            ok = False
            print(f"COVERAGE SELF-TEST FAIL: 2-prompt ledger (size {size}) not caught: {sorted(codes)}")
        # (d) a 2-image media ledger for a full funnel is caught (AF-FUN-IMG-COVERAGE).
        skimpy_i = {"images": [{"page_type": "main", "section": 1, "kie_task_id": "k",
                                "media_url": "https://msgsndr.com/a.png"},
                               {"page_type": "main", "section": 5, "kie_task_id": "k2",
                                "media_url": "https://msgsndr.com/b.png"}]}
        v, _ = verify_structure(size, skimpy_i, structure)
        codes = {c for c, _ in v}
        if "AF-FUN-IMG-COVERAGE" in codes:
            print(f"COVERAGE SELF-TEST ok: 2-image ledger (size {size}) -> AF-FUN-IMG-COVERAGE.")
        else:
            ok = False
            print(f"COVERAGE SELF-TEST FAIL: 2-image ledger (size {size}) not caught: {sorted(codes)}")
    # (e) an unknown funnel size is fail-closed (StructureError).
    try:
        required_image_pairs(4, structure)
        ok = False
        print("COVERAGE SELF-TEST FAIL: funnel_size 4 did not raise StructureError.")
    except StructureError:
        print("COVERAGE SELF-TEST ok: unknown funnel_size 4 -> fail-closed (StructureError).")
    # (f) a ledger with neither prompts nor images is fail-closed.
    try:
        verify_structure(3, {"funnel_type": "signature_funnel"}, structure)
        ok = False
        print("COVERAGE SELF-TEST FAIL: empty ledger did not raise StructureError.")
    except StructureError:
        print("COVERAGE SELF-TEST ok: ledger with no prompts/images -> fail-closed (StructureError).")
    return ok


def run_self_test() -> int:
    ok = True
    try:
        _budget_or_unavailable()
    except StructureError as exc:
        print(f"SELF-TEST SKIPPED (fail closed): {exc}")
        return EXIT_FAILCLOSED
    v, _ = verify(_valid_ledger())
    if v:
        ok = False
        print(f"SELF-TEST FAIL: valid fixture produced {len(v)} violation(s): {v}")
    else:
        print("SELF-TEST ok: valid fixture PASSES (0 violations).")
    # Q18: a ledger whose every prompt carries the card's LONG tier verbatim passes (with the intake's id too)
    with fixture_library():
        carded = _valid_ledger()
        carded["prompts"][0]["prompt"] = _carded_photo_prompt()
        carded["prompts"][1]["prompt"] = _carded_photo_prompt()
        carded["prompts"][1]["text_bearing"] = False
        vc, _ = verify(carded, FIXTURE_CARD_ID)
        if vc:
            ok = False
            print(f"SELF-TEST FAIL: a prompt ledger carrying the style card verbatim produced {vc}")
        else:
            print("SELF-TEST ok: style card embedded verbatim in block 8 PASSES (Q18).")
    cases = _violation_cases()
    caught = 0
    for name, expected, build in cases:
        with fixture_library():
            vio, _ = verify(build())
        codes = {c for c, _ in vio}
        if not vio:
            ok = False
            print(f"SELF-TEST FAIL: '{name}' produced NO violations (expected {expected}).")
        elif expected not in codes:
            ok = False
            print(f"SELF-TEST FAIL: '{name}' -> {sorted(codes)} (expected {expected}).")
        else:
            caught += 1
            print(f"SELF-TEST ok: '{name}' -> nonzero, carries {expected}.")
    print(f"SELF-TEST FIXTURES: {1 if not v else 0} valid-pass, {caught}/{len(cases)} violation-catch")
    # FIX-IMG-07 — the --structure coverage cross-check (prompt + image ledgers).
    if not run_coverage_self_test():
        ok = False
    print("SELF-TEST RESULT:", "PASS (exit 0)" if ok else "FAIL (exit 1)")
    return 0 if ok else 1


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(
        description=f"Fail-closed two-floor gate for Signature Funnel image prompts "
                    "(KIE rule 12 length band). Exit 0 pass, 2 violation, 3 usage.")
    ap.add_argument("--ledger", help="path to the image-prompt ledger JSON ('-' reads stdin)")
    # FIX-IMG-05: also accept an optional POSITIONAL ledger path so the SOP-FUNNEL-03
    # verify form (`prove_sf_prompt_floor.py <ledger>`) resolves to a real run instead
    # of an argparse rc=2 that is indistinguishable from a genuine violation.
    ap.add_argument("ledger_pos", nargs="?",
                    help="optional positional ledger path (equivalent to --ledger)")
    ap.add_argument("--self-test", action="store_true",
                    help="construct a VALID fixture (must PASS) + each VIOLATION fixture (must FAIL)")
    # FIX-IMG-07: --structure runs the COVERAGE cross-check instead of the two-floor
    # gate — the ledger's (page_type, section) set must cover the required image set
    # derived from funnel_structure.json + funnel_size (per MASTERDOC §4).
    ap.add_argument("--structure", action="store_true",
                    help="coverage mode: prove the ledger covers the required (page_type, section) "
                         "image set for the funnel size (AF-FUN-PROMPT-COVERAGE / AF-FUN-IMG-COVERAGE)")
    ap.add_argument("--funnel-size", help="funnel size 3/5/7 (coverage mode; or use --brief)")
    ap.add_argument("--brief", help="brief.json: funnel_size in coverage mode; in the prompt gate, its "
                                    "answers.q18_style_card_id (the Skill 45 card every prompt must embed)")
    ap.add_argument("--structure-source",
                    help="path to funnel_structure.json (default: the skill's structure/funnel_structure.json)")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    ledger_path = args.ledger or args.ledger_pos
    if not ledger_path:
        print("USAGE ERROR: pass --ledger <prompts.json> (or a positional path, or --self-test).")
        return EXIT_FAILCLOSED
    try:
        ledger = _load_json(ledger_path)
    except Exception as exc:  # noqa: BLE001
        print(f"USAGE/IO ERROR: cannot load ledger {ledger_path!r}: {exc}")
        return EXIT_FAILCLOSED
    if not isinstance(ledger, dict):
        print("USAGE/IO ERROR: ledger must be a JSON object.")
        return EXIT_FAILCLOSED

    if args.structure:
        try:
            structure = load_structure(Path(args.structure_source) if args.structure_source else None)
            size = _resolve_size(args.funnel_size, args.brief)
            violations, notes = verify_structure(size, ledger, structure)
        except StructureError as exc:
            print(f"FAIL-CLOSED: {exc}")
            return EXIT_FAILCLOSED
        for note in notes:
            print(f"NOTE: {note}")
        if not violations:
            print(f"PASS: the ledger covers every required (page_type, section) image slot "
                  f"for the {size}-step funnel.")
            return EXIT_OK
        print(f"FAIL: {len(violations)} coverage violation(s) — a partial ledger can never certify a full funnel.")
        for code, msg in violations:
            print(f"  VIOLATION [{code}] {msg}")
        return EXIT_VIOLATION

    try:
        card_id = _brief_style_card_id(args.brief)  # Q18: the intake decides whether a card is required
    except (OSError, ValueError) as exc:
        print(f"USAGE/IO ERROR: cannot read --brief {args.brief!r}: {exc}")
        return EXIT_FAILCLOSED
    violations, notes = verify(ledger, card_id)
    _report(violations, notes)
    return EXIT_OK if not violations else EXIT_VIOLATION


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
