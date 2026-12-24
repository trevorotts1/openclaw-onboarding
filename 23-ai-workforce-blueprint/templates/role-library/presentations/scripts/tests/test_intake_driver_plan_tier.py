"""EVERY invocable intake driver must LOCK the client's PLAN TIER onto the profile.

Superseded turn, live discovery gate. The Presentation Dept spec asks no
intake plan-tier question: R25 "No question that needs a model id typed in",
R49 "The person is never asked which one", and U22's plan screen
(`run_mode`, `voice`, `speech_speed_preference`, `pick_for_me`,
`plan_decisions`, `pages_kind`, `picture_model`) has no tier row. The
`resource_plan` merged turn and its lock/refusal flow were removed with the
old bank (`pages/questions.json` has no such row), so the per-driver
tier-lock cases were removed with the turn. What stays is the non-vacuity
control: a gate that discovers no driver must never report green, because
the sibling run-mode gate depends on the same discovery.
"""
from __future__ import annotations

from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_PRES_SCRIPTS = _TESTS_DIR.parent                    # .../presentations/scripts
_SKILL23 = _PRES_SCRIPTS.parents[3]                  # .../23-ai-workforce-blueprint
_SKILL23_SCRIPTS = _SKILL23 / "scripts"


def _is_intake_driver(path: Path) -> bool:
    """A driver is a deck-intake script exposing the answer-recording CLI.

    Anchored on the CLI surface rather than the filename, so a rename cannot
    slip a copy past this gate."""
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return '"--answer"' in src or "'--answer'" in src


def _discover_drivers() -> list:
    found = []
    for d in (_PRES_SCRIPTS, _SKILL23_SCRIPTS):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("deck-intake-*.py")):
            if _is_intake_driver(p):
                found.append(p)
    return found


_DRIVERS = _discover_drivers()


def test_discovery_found_the_drivers():
    assert _DRIVERS, (
        f"no intake drivers discovered under {_PRES_SCRIPTS} or "
        f"{_SKILL23_SCRIPTS} -- the plan-tier gate inspected nothing."
    )
    canonical = _PRES_SCRIPTS / "deck-intake-driver.py"
    assert canonical in _DRIVERS, (
        f"the canonical driver {canonical} was not discovered; the gate is not "
        "looking where the shipping implementation lives."
    )
