"""U1 (F10): the skill's own style text is COMPACTED, never refused.

An over-1000-character style is written by the skill (compliance trailer,
delivery map, hook-order clause, pace clause), never by the client, so a batch
of three songs must not be refused for it. The clauses are shortened in a
fixed order, the variant's own directions stay word for word, and only the
one over-long variant is rebuilt.

Run: python3 -m pytest -q scripts/core/song_choices/test_style_compaction_u1.py
"""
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
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)
import suno_recipe as R                         # noqa: E402
from song_choices import song_choices as SC     # noqa: E402

sr = getattr(R, "suno_recipe", R)
CLIENT = ("I am not small. I never was. One seed of truth made me strong. "
          "She Found Power in the Climb.")
HOOK = ["I am not sma-a-all", "I ne-ever wa-a-as"]
SHEET = [{"tag": "Intro", "delivery": "spoken", "lines": ["One closed door."]},
         {"tag": "Vocalise", "delivery": "sung", "lines": ["Oo-o-o-o-o-oh,"]},
         {"tag": "Verse", "delivery": "sung", "lines": ["One seed of truth made me stro-o-ong,"]},
         {"tag": "Hook 1", "delivery": "sung", "lines": HOOK},
         {"tag": "Hook 2", "delivery": "sung", "lines": HOOK},
         {"tag": "Hook 3", "delivery": "sung", "lines": HOOK},
         {"tag": "Outro", "delivery": "spoken",
          "lines": ["She Found Power in the Climb. Get the book. Link below."]}]
PACE = {"drop": "half-time drop, thin drums", "return": "turn and rise back to the groove",
        "boundary_s": 15.0, "return_boundary_s": 38.0}
PLAN = {"true_at_beat": "the_world"}


def _rows():
    return SC.build_requests("soul-ballad", SHEET, CLIENT, "T", 58, hook_plan=PLAN, pace_plan=PACE)


def test_a_1100_character_style_is_compacted_under_the_cap_and_three_requests_are_made(monkeypatch):
    base = [len(r["input"]["style"]) for _v, r in _rows()]
    assert max(base) < 1000
    # the skill's own hook-order clause grows until the style would be ~1100 chars
    pad = " and every section keeps its place in the order written" * 4
    monkeypatch.setattr(sr._HP, "PROMPT_CLAUSE", sr._HP.PROMPT_CLAUSE + pad)
    rows = _rows()
    assert len(rows) == 3                                   # nothing refused, no batch lost
    for v, r in rows:
        style = r["input"]["style"]
        assert len(style) <= 1000, len(style)
        word = sr.vocal_gender_word("f")
        for field in SC._BRIEF_FIELDS:                      # every direction, word for word
            need = str(v["brief"][field]).replace("{gender}", word)
            assert need in style, field


def test_compact_style_never_touches_protected_text_and_reports_what_it_did():
    text = "very calm piano, very " + "x" * 5 + "  " + sr._EQ.STYLE_ENDING + ", very warm"
    out, changed = sr.compact_style(text, cap=len(text) - 10, protect=("very calm piano",))
    assert "very calm piano" in out and changed
    assert len(out) <= len(text) - 10 or "filler" in changed


def test_one_over_long_variant_is_rebuilt_and_the_other_two_are_untouched():
    rows = _rows()
    keep = [r["input"]["style"] for _v, r in rows]
    v0, r0 = rows[0]
    r0["input"]["style"] = r0["input"]["style"] + " very calm," * 10     # ~1040 chars
    assert len(r0["input"]["style"]) > 1000
    SC._check_three_briefs(rows)
    assert len(rows[0][1]["input"]["style"]) <= 1000
    assert [r["input"]["style"] for _v, r in rows[1:]] == keep[1:]


def test_a_style_whose_required_text_alone_is_over_the_cap_is_still_refused():
    rows = _rows()
    rows[0][1]["input"]["style"] = rows[0][1]["input"]["style"] + " " + ("keep this exact wording. " * 30)
    try:
        SC._check_three_briefs(rows)
    except SC.ChoiceError as exc:
        assert "STYLE_TOO_LONG" in str(exc)
    else:
        raise AssertionError("text that cannot be shortened must still be refused")


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
