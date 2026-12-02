"""frame_paths: every reader finds a picture saved under a ``-rN`` retry name.

An agent that met a busy refusal used to invent a new logical key such as
``keyframe-seg-1-end-r2`` or ``segment-1-end-r2``. The picture it made is real
work; the readers (the factory's frame path, the approved-picture binding and
the frame-link publisher) must find it: the plain name wins, otherwise the
highest ``rN`` for THAT segment and role. A different segment or role never
matches.
"""
from __future__ import annotations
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
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))                 # core/

from frame_support import frame_paths as FP   # noqa: E402
from frame_support import approved_frames as AF   # noqa: E402


def _seg(run, n=1):
    d = os.path.join(run, "generation", "segments", "segment-%d" % n)
    os.makedirs(d, exist_ok=True)
    return d


def _put(folder, name, data=b"x"):
    path = os.path.join(folder, name)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def test_plain_name_wins_over_every_retry_name():
    with tempfile.TemporaryDirectory() as run:
        seg = _seg(run)
        _put(seg, "keyframe-seg-1-end-r2.png")
        plain = _put(seg, "keyframe-seg-1-end.png")
        _put(seg, "segment-1-end-r9.png")
        assert FP.picture_path(run, 1, "end") == plain


def test_highest_retry_number_wins_numerically_not_alphabetically():
    with tempfile.TemporaryDirectory() as run:
        seg = _seg(run)
        _put(seg, "keyframe-seg-1-end-r2.png")
        best = _put(seg, "keyframe-seg-1-end-r10.png")
        _put(seg, "keyframe-seg-1-end-r9.png")
        assert FP.picture_path(run, 1, "end") == best


def test_both_retry_spellings_and_jpeg_are_found():
    with tempfile.TemporaryDirectory() as run:
        seg = _seg(run)
        only = _put(seg, "segment-1-end-r2.jpg")
        assert FP.picture_path(run, 1, "end") == only
    with tempfile.TemporaryDirectory() as run:
        seg = _seg(run)
        _put(seg, "keyframe-seg-1-start-r3.png")
        assert FP.picture_path(run, 1, "start").endswith("keyframe-seg-1-start-r3.png")


def test_a_retry_picture_in_the_segments_folder_is_found():
    with tempfile.TemporaryDirectory() as run:
        _seg(run)
        root = os.path.join(run, "generation", "segments")
        only = _put(root, "segment-1-end-r2.png")
        assert FP.picture_path(run, 1, "end") == only


def test_another_segment_role_or_empty_file_never_matches():
    with tempfile.TemporaryDirectory() as run:
        seg = _seg(run)
        _put(seg, "keyframe-seg-1-start-r2.png")          # other role
        _put(seg, "keyframe-seg-2-end-r2.png")            # other segment
        _put(seg, "keyframe-seg-1-end-r2.png", b"")       # empty
        _put(seg, "keyframe-seg-1-end-r2x.png")           # not rN
        _put(seg, "keyframe-seg-1-end-r2.txt")            # not a picture
        _put(seg, "keyframe-seg-11-end-r2.png")           # segment 11, not 1
        want = os.path.join(seg, "keyframe-seg-1-end.png")
        assert FP.picture_path(run, 1, "end") == want     # nothing: the plain .png path


def test_nothing_on_disk_names_the_plain_png_path():
    with tempfile.TemporaryDirectory() as run:
        assert FP.picture_path(run, 3, "start") == os.path.join(
            run, "generation", "segments", "segment-3", "keyframe-seg-3-start.png")


def test_the_approved_frame_binding_finds_the_retry_picture():
    with tempfile.TemporaryDirectory() as run:
        seg = _seg(run)
        only = _put(seg, "keyframe-seg-1-end-r2.png")
        assert AF.segment_path(run, 1, "end") == only
        assert AF.segment_path(run, 1, "start").endswith("keyframe-seg-1-start.png")


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
