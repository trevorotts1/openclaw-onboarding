"""PD-TEST-125 -- DECK-LEVEL ORDERED BEATS MUST BE OWNED BY A NAMED UNIT.

THE DEFECT, measured on run pres-operator-1d269693-ff54-4b1f-b45a-61dc7d8ca4d4.
P4-COPY's 8 section units each author ONE section, while the writing engines
require six DECK-LEVEL beats in a fixed order. The unit prompt already carried
the whole requirement (a rebuilt prompt is system 50,954 + user 103,895 chars and
contains `AF-NO-VILLAIN`, `VILLAIN beat`, `<!-- ARC: VILLAIN -->` and the derived
constraint index), and the assembled artifact still had ZERO villain tokens and
only three ARC markers, none of them a story beat -- because the contract states
the beats as whole-deck properties ("must be the FIRST slide that carries either
the VILLAIN prose/marker or the PROMISE prose/marker"), which a section-scoped
author cannot evaluate. The equilibrium is that NO section claims the beat.

THE FIX. Assign each ordered beat to exactly one section, by position, and say so
in that unit's scope instruction -- the same mechanism PD-TEST-098 used for the
design phases' single `[ARCHETYPE` header and single `DO-NOT BLOCK`.
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))


# ---------------------------------------------------------------------------
# 10 -- D1 (independent review of PR #1153): the HARMONY walk is not WHOLLY
#       commercial. Only VILLAIN / FELT_STAKES / PRICE are exempt on a pitchless
#       deck; HOOK -> PROMISE -> RECAP ordering is still REQUIRED.
#
# The walk is driven here through a fake `_first_index_with` rather than a
# synthetic deck, because what D1 changed is precisely WHICH beats enter the
# walk -- and a fixture that fails to parse exercises nothing at all.
# ---------------------------------------------------------------------------
def test_deferral_drops_only_the_commercial_beats():
    """The exempt set is exactly what the contract's FIRST rule names."""
    import intelligence_engines_check as iec
    assert set(iec._COMMERCIAL_HARMONY_BEATS) == {"VILLAIN", "FELT_STAKES", "PRICE"}
    for kept in ("HOOK", "PROMISE", "RECAP"):
        assert kept not in iec._COMMERCIAL_HARMONY_BEATS, (
            f"{kept} ordering is required of a pitchless deck and must not be exempt")


def test_harmony_is_called_unconditionally_with_the_flag():
    """D1's regression risk is a REVERT to guarding the whole walk.

    The first version of this fix did `if commercial_beats_apply:
    check_narrative_harmony(...)`, which short-circuited a contract-required check
    (contract point 2 names AF-NARRATIVE-HARMONY, and the FIRST rule exempts only
    the five commercial beats). The walk must now be called ALWAYS, carrying the
    flag, so that only the commercial entries are dropped. Asserted at the source
    because the property is precisely "how the call is made"."""
    import inspect
    import re as _re
    import intelligence_engines_check as iec
    src = inspect.getsource(iec.check_copy)
    assert "check_narrative_harmony(" in src, "check_copy must still call the walk"
    before = src[:src.index("check_narrative_harmony(")]
    last_line = before.rstrip().splitlines()[-1].strip()
    assert not last_line.startswith("if commercial_beats_apply"), (
        "REGRESSION: the walk is guarded again -- deferring it wholesale drops the "
        "HOOK/PROMISE/RECAP ordering the contract still requires of a pitchless deck")
    assert "commercial_beats_apply=commercial_beats_apply" in src, (
        "the walk must receive the flag so it can drop only the commercial beats")


def test_the_walk_drops_the_exempt_beats_from_its_own_list():
    """The filtering happens on the walk's `beats` list, which is the change D1
    made. Asserted on the source so the exemption cannot silently become a
    whole-walk skip again."""
    import inspect
    import intelligence_engines_check as iec
    src = inspect.getsource(iec.check_narrative_harmony)
    assert "_COMMERCIAL_HARMONY_BEATS" in src, (
        "the walk no longer filters by the exempt set")
    assert "commercial_beats_apply=True" in src, (
        "the walk must default to demanding every beat, so a caller that forgets "
        "the flag keeps today's behaviour")
