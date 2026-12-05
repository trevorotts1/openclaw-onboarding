#!/usr/bin/env python3
"""U12: docs in lockstep with the code. Stdlib only.

(a) the choice-card-spec "Offered lengths (seconds)" line equals
    music_styles.OFFERED_LENGTHS_S;
(b) SKILL.md names the request-limit section and the not-built captions check;
(c) the onboarding SOP (when present) no longer says "three to four lip-sync
    lines, 15 to 20 seconds" or a fixed "6 to 8" clip count, states the new
    lip-sync share of runtime, and DS-2 lists the 2-minute length.
Run: python3 scripts/core/prompt_templates/test_docs_u12.py (pytest-collectable)."""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
SKILL = CORE.parent.parent
sys.path[:0] = [str(CORE), str(CORE / "music_styles")]
import music_styles as MS  # noqa: E402

SOP_REL = "23-ai-workforce-blueprint/templates/role-library/video/sops/SOP--drama-song-ad-pipeline.md"


def find_sop(skill_dir):
    """First ancestor holding the SOP, else None. Walks the real ancestor list:
    a fixed parents[0..4] index raised IndexError on short checkout paths."""
    for anc in skill_dir.parents:
        c = anc / SOP_REL
        if c.is_file():
            return c
    return None


SOP = find_sop(SKILL)


def test_find_sop_shallow_path_no_indexerror():
    # regression: fewer than five ancestors must not raise (was IndexError: 4).
    shallow = Path("/x/.claude/skills/drama-song-ad-factory")
    assert len(shallow.parents) < 5
    try:
        shallow.parents[4]  # the old fixed-depth index
    except IndexError:
        pass
    else:  # pragma: no cover - fixture must keep exercising the defect
        raise AssertionError("shallow fixture has 5+ ancestors; regression is unarmed")
    assert find_sop(shallow) is None


def test_card_length_list_equals_offered_lengths():
    t = (SKILL / "references/choice-card-spec.md").read_text(encoding="utf-8")
    m = re.search(r"Offered lengths \(seconds\):\s*([0-9, ]+)\.", t)
    assert m, "choice-card-spec.md has no 'Offered lengths (seconds):' line"
    got = tuple(int(x) for x in m.group(1).replace(" ", "").split(",") if x)
    assert got == tuple(MS.OFFERED_LENGTHS_S), (got, MS.OFFERED_LENGTHS_S)


def test_skill_md_sections():
    t = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for s in ("## Request and prompt limits", "PROMPT_OVER_CAP", "NOT built on main (FU-U9",
              "BOOK_SHOT_NOT_CONTRACTED", "UNTAGGED_LYRIC_LINES"):
        assert s in t, s


def test_sop_lipsync_counts_and_lengths():
    if SOP is None:
        return  # 999-setup carries no SOP
    t = SOP.read_text(encoding="utf-8")
    assert "three to four lines" not in t, "stale DS-4 step 5 lip-sync count"
    assert "6 to 8" not in t, "stale fixed lip-sync clip count"
    assert "25-30%" in t and "35% HARD MAXIMUM" in t, "lip-sync share of runtime missing"
    assert "2 minutes" in t.split("### DS-3")[0]


if __name__ == "__main__":
    for n, f in sorted(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok:", n)
    print("ALL PASS")
