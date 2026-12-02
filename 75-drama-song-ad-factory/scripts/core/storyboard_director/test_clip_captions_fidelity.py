"""Clip captions come from the approved lyrics and the picture, never typed by hand."""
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

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from storyboard_director import approval_package as AP  # noqa: E402

LYR = {"L1": "I am awake", "L2": "I hear her ask again"}
PARTS = {"seg-1-start": {"shows": "the lead asleep upright in the armchair"},
         "seg-1-end": {"shows": "the lead awake, sitting forward"},
         "seg-2-start": {"shows": "pills laid in a row"},
         "seg-2-end": {"shows": "her mother looks up and asks"}}
CLIPS = [{"clip": 1, "lyric_ids": ["L1"]}, {"clip": 2, "lyric_ids": ["L2"]}]


def test_caption_is_lyrics_plus_the_pictures_own_shows_text():
    caps = AP.clip_captions(CLIPS, LYR, PARTS)
    assert [c["clip"] for c in caps] == [1, 2]
    assert caps[0]["caption"] == ('Clip 1 - sings "I am awake". Start picture: the lead asleep '
                                  'upright in the armchair. End picture: the lead awake, '
                                  'sitting forward.')


def test_hand_typed_caption_is_refused():
    with pytest.raises(AP.ApprovalError) as e:
        AP.check_caption("Clip 1 - Her daughter watches her from the doorway", 1, ["L1"], LYR,
                         PARTS["seg-1-start"]["shows"], PARTS["seg-1-end"]["shows"])
    assert e.value.code == "CAPTION_NOT_FROM_PICTURE"


def test_built_caption_passes_its_own_check():
    cap = AP.clip_captions(CLIPS, LYR, PARTS)[1]["caption"]
    assert AP.check_caption(cap, 2, ["L2"], LYR, PARTS["seg-2-start"]["shows"],
                            PARTS["seg-2-end"]["shows"]) == cap


def test_unapproved_lyric_or_missing_shows_refuses():
    with pytest.raises(AP.ApprovalError) as e:
        AP.clip_caption(3, ["L9"], LYR, "a", "b")
    assert e.value.code == "CAPTION_NOT_FROM_PICTURE"
    with pytest.raises(AP.ApprovalError):
        AP.clip_caption(1, ["L1"], LYR, "a", "")


def test_caption_order_follows_clip_order_and_lyric_order():
    caps = AP.clip_captions(CLIPS, LYR, PARTS)
    assert caps[0]["caption"].index("I am awake") >= 0 and "ask again" in caps[1]["caption"]
