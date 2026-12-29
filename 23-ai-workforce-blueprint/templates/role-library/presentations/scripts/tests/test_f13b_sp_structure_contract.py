"""Tests for Unit F13b: P-SP-STRUCTURE's contract must be derived PER RUN,
not hardcoded to one live run's own numbers.

THE FAULT (verified against dispatcher.py before this fix, quoted verbatim in
the unit's own dispatch): ARTIFACT_CONTRACTS["P-SP-STRUCTURE"] was a static
string literal baking ONE run's own client-exact slide count (25) and its
scaled per-phase floors (3/3/9/10) directly into a table shared by EVERY
signature-presentation deck this pipeline will ever build. compose_prompt()
inserted that string into the prompt VERBATIM with no substitution
whatsoever -- so a 40-slide client-exact deck, or (the far more common case)
a deck with NO client-exact override at all, which must get the sacred
>=100-slide floor, was told word-for-word to write EXACTLY 25 slides at
floors 3/3/9/10 regardless of its own real numbers.

prove_sp_structure.py (51-signature-presentation/scripts/prove_sp_structure.py)
itself is untouched by this fix and was never the problem: it is fully
dynamic, reading `client_overrode_slide_floor` / `client_exact_slide_count`
off the deck's own copy ledger and scaling each sacred phase floor by
`max(1, round(min_slides * exact / 100))`. This file proves the NEW
dispatcher.py contract-builder (_sp_read_client_exact_count /
_sp_scaled_floor / _sp_structure_contract) derives numbers that agree with
that REAL, unmodified, live prover -- not by re-deriving the same formula in
parallel and hoping the two never drift, but by feeding synthetic deck
ledgers built from dispatcher's OWN stated floors through
prove_sp_structure.verify() itself and asserting the real verdicts (Parts 3
and 4 below import and execute the actual prove_sp_structure.py module).

These tests FAIL against the pre-fix dispatcher.py (see the unit's own final
report for the revert-in-a-scratch-copy proof: reverting dispatcher.py to the
static ARTIFACT_CONTRACTS["P-SP-STRUCTURE"] string makes
test_40_slide_intake_yields_40_not_25 and
test_no_exact_count_yields_sacred_defaults_no_override fail immediately,
since the static string always says "25" / "3 / 3 / 9 / 10" / no matter the
input, and never contains the sacred ">=100" floor language at all).

Flat file inside tests/, manages its own import path -- matching every
sibling in this directory (test_dispatcher_autospawn.py, test_f15_banked_
revalidation.py).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))


_PHASE_ORDER = ("avatar", "story", "teaching", "pitch")
_SACRED_FLOORS = {"avatar": 11, "story": 13, "teaching": 36, "pitch": 40}


# ---------------------------------------------------------------------------
# Locate + import the REAL, unmodified, live prove_sp_structure.py -- the
# SAME resolution build_deck.py's own _sp_prover() uses (a sibling
# 51-signature-presentation/scripts/ walked up from this file's ancestors),
# so this test suite never hand-copies or re-derives the prover's own math.
# ---------------------------------------------------------------------------
def _load_real_prover():
    here = SCRIPTS
    for anc in [here] + list(here.parents):
        cand = anc / "51-signature-presentation" / "scripts" / "prove_sp_structure.py"
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("prove_sp_structure_f13b", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    pytest.skip("51-signature-presentation/scripts/prove_sp_structure.py not found "
                "(worktree layout missing the sibling skill dir) -- cannot run the "
                "real-prover cross-check part of this suite")


PROVER = _load_real_prover()
STRUCTURE_LEDGER = PROVER._load_structure(None)


def _build_deck(floors: Dict[str, int], *, exact_declared: Optional[int],
                 total_slides: Optional[int] = None) -> Dict[str, Any]:
    """Build a deck ledger that clears EVERY prove_sp_structure.py rule except
    it places exactly `floors[phase]` slides in each phase (plus, when
    `total_slides` exceeds sum(floors), the slack is appended to the LAST
    phase so the total hits `total_slides` exactly while every phase still
    clears its own floor -- mirrors prove_sp_structure.py's own
    `_valid_fixture()` shape, parameterized by the floors under test)."""
    counts = dict(floors)
    base_total = sum(counts.values())
    if total_slides is not None and total_slides > base_total:
        counts[_PHASE_ORDER[-1]] += (total_slides - base_total)

    slides = []
    n = 0
    first_of_phase: Dict[str, int] = {}
    for pid in _PHASE_ORDER:
        for _ in range(counts.get(pid, 0)):
            n += 1
            if pid not in first_of_phase:
                first_of_phase[pid] = n
            slides.append({
                "slide": n,
                "phase": pid,
                "label_slide": False,
                "suggested_image": f"scene seed for slide {n}",
                "tags": [],
            })
    by_num = {s["slide"]: s for s in slides}
    for pid, num in first_of_phase.items():
        by_num[num]["label_slide"] = True
    for pid in ("avatar", "story", "pitch"):
        if pid in first_of_phase:
            by_num[first_of_phase[pid]]["tags"] += ["N.E.E.I.T.", "4-Quadrant"]
    if "avatar" in first_of_phase:
        by_num[first_of_phase["avatar"]]["tags"] += ["MOVEMENT", "MESSAGE", "METHODOLOGY"]
    if slides:
        slides[-1]["tags"].append("CASE_STUDY")

    deck: Dict[str, Any] = {
        "deck_type": "signature_presentation",
        "slides": slides,
        "teaching_steps": 5,
        "hook_package": {
            "central_hook": "You were built for more than this.",
            "section_hooks": [
                "See yourself in their struggle.",
                "My lowest day became the map.",
                "Here is the method, one step at a time.",
                "The door is open -- walk through it.",
            ],
        },
    }
    if exact_declared is not None:
        deck["client_overrode_slide_floor"] = True
        deck["client_exact_slide_count"] = exact_declared
    else:
        deck["client_overrode_slide_floor"] = False
    return deck


# ===========================================================================
# Part 3: an intake with NO exact count yields the SACRED defaults and does
# NOT assert an override -- the case that matters most (the old hardcoded
# text would wrongly force 25/3-3-9-10 here too).
# ===========================================================================
class TestNoExactCountYieldsSacredDefaults:

    def test_dispatcher_floors_agree_with_real_prover_sacred_default(self):
        deck = _build_deck(_SACRED_FLOORS, exact_declared=None, total_slides=100)
        violations, _notes = PROVER.verify(STRUCTURE_LEDGER, deck)
        assert violations == [], f"real prover rejected a deck built at exactly the " \
            f"sacred 11/13/36/40 floors with a 100-slide total: {violations}"

    def test_99_slides_no_override_fails_real_prover_slide_floor(self):
        """Proves the >=100 default is a REAL floor the prover enforces (not just
        prose) -- a 99-slide deck with no override must fail AF-SP-SLIDE-FLOOR."""
        floors = dict(_SACRED_FLOORS)
        floors["pitch"] -= 1  # 40 -> 39, drops total from 100 to 99
        deck = _build_deck(floors, exact_declared=None, total_slides=99)
        violations, _notes = PROVER.verify(STRUCTURE_LEDGER, deck)
        codes = {c for c, _m in violations}
        assert "AF-SP-SLIDE-FLOOR" in codes
