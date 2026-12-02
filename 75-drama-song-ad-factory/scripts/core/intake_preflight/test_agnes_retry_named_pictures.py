"""Retry-named pictures are used, never remade: every reader, end to end.

A picture already made under ``keyframe-seg-N-ROLE-rK`` (or
``segment-N-ROLE-rK``) counts as that segment's picture for the factory's
status and job list, the approved-picture binding, the segment request and the
frame-link publisher. Nothing is remade, nothing is skipped without the
client's approval binding still holding.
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
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(CORE / "intake_preflight"))

import factory  # noqa: E402
from agnes_dispatch import agnes_dispatch as AD  # noqa: E402
from frame_support import approved_frames as AF  # noqa: E402

START, END = b"approved-start-bytes", b"approved-end-bytes"


def _approve(run):
    sb = run / "storyboard"
    sb.mkdir(parents=True, exist_ok=True)
    (sb / "s1.png").write_bytes(START)
    (sb / "s1-end.png").write_bytes(END)
    (sb / "shot-list.json").write_text(json.dumps({"shots": [
        {"shot_id": "s1", "song_start": 0, "song_end": 10}]}))
    (sb / "stills.json").write_text(json.dumps({"s1": str(sb / "s1.png")}))
    (sb / "end-stills.json").write_text(json.dumps({"s1": str(sb / "s1-end.png")}))
    (sb / "approval.json").write_text(json.dumps({"state": "approved", "shots": {"s1": {
        "status": "approved",
        "still_sha256": hashlib.sha256(START).hexdigest(),
        "end_still_sha256": hashlib.sha256(END).hexdigest()}}}))


def _run(tmp, start_name, end_name):
    run = Path(tmp) / "run"
    seg = run / "generation" / "segments" / "segment-1"
    seg.mkdir(parents=True)
    (seg / start_name).write_bytes(START)
    (seg / end_name).write_bytes(END)
    _approve(run)
    return run, seg


def test_factory_path_and_status_use_the_retry_pictures():
    with tempfile.TemporaryDirectory(prefix="s75-retry-") as tmp:
        run, seg = _run(tmp, "keyframe-seg-1-start.png", "segment-1-end-r2.png")
        assert factory._agnes_frame_path(run, 1, "end") == seg / "segment-1-end-r2.png"
        assert factory._agnes_frame_path(run, 1, "start") == seg / "keyframe-seg-1-start.png"
        ready, why, _urls = factory._agnes_frame_status(run, 1)
        # the pictures are found and bound to the approval; only the web links
        # are still to come (never "agnes-end-still-missing")
        assert not ready and why == "AGNES_FRAME_URL_MISSING", why


def test_a_retry_picture_is_not_remade_by_the_job_list():
    with tempfile.TemporaryDirectory(prefix="s75-retry-") as tmp:
        run, _seg = _run(tmp, "keyframe-seg-1-start-r2.png", "keyframe-seg-1-end-r3.jpg")
        jobs = factory._agnes_keyframe_jobs(run, 1, "cmd {SEGMENT} {ROLE}")
        assert jobs == [], jobs


def test_the_binding_still_refuses_a_retry_picture_that_is_not_the_approved_one():
    with tempfile.TemporaryDirectory(prefix="s75-retry-") as tmp:
        run, seg = _run(tmp, "keyframe-seg-1-start.png", "keyframe-seg-1-end-r2.png")
        (seg / "keyframe-seg-1-end-r2.png").write_bytes(b"a different picture")
        bound = AF.refusal(run, 1)
        assert bound and bound["reason_code"] == AF.REFUSAL and bound["role"] == "end"


def test_frame_links_are_published_from_the_retry_pictures_under_the_plain_key():
    with tempfile.TemporaryDirectory(prefix="s75-retry-") as tmp:
        run, seg = _run(tmp, "segment-1-start-r2.png", "keyframe-seg-1-end-r4.png")
        sent = []
        up = lambda f: (sent.append(os.path.basename(f)),
                        "https://files.example/%d.png" % len(sent))[1]
        out = AD.publish_frame_urls(run, 1, uploader=up)
        assert out["outcome"] == "ok", out
        assert sent == ["segment-1-start-r2.png", "keyframe-seg-1-end-r4.png"], sent
        book = json.loads((run / "control" / "agnes-frame-urls.json").read_text())
        assert book["keyframe-seg-1-start"].startswith("https://")
        assert book["keyframe-seg-1-end"].startswith("https://")
        ready, why, urls = factory._agnes_frame_status(run, 1)
        assert ready and set(urls) == {"start", "end"}, why
        req = factory._agnes_write_segment_request(run, 1, urls)
        doc = json.loads(Path(req).read_text())
        assert doc["frame_bindings"]["last_frame"]["path"].endswith(
            "keyframe-seg-1-end-r4.png")
        assert doc["first_frame"] == urls["start"] and doc["last_frame"] == urls["end"]


def test_the_plain_name_still_wins_in_every_reader():
    with tempfile.TemporaryDirectory(prefix="s75-retry-") as tmp:
        run, seg = _run(tmp, "keyframe-seg-1-start.png", "keyframe-seg-1-end.png")
        (seg / "keyframe-seg-1-end-r9.png").write_bytes(b"later retry")
        assert factory._agnes_frame_path(run, 1, "end") == seg / "keyframe-seg-1-end.png"
        assert AD.frame_picture_path(run, 1, "end") == seg / "keyframe-seg-1-end.png"
        assert AF.segment_path(run, 1, "end") == str(seg / "keyframe-seg-1-end.png")


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
