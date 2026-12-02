"""Trevor 2026-12-01: every Agnes clip has a START and an END picture.

10 clips = 20 pictures; a 90 s ad = 9 clips = 18 pictures. `next` hands out two
keyframe jobs per segment, holds a clip back until both pictures and links
exist, and writes the request with first_frame AND last_frame.

Run: python3 -m pytest -q scripts/core/intake_preflight/test_agnes_two_pictures.py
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
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_factory_method_agnes import (  # noqa: E402
    make_run, next_env, seed_agnes_pictures, method)


def test_keyframes_stage_hands_out_two_jobs_per_clip():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "image-keyframes", agnes="yes", method=method(),
                       progress={"clips_total": 6, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        proc, doc = next_env(run)
        agnes = doc["data"]["agnes"]
        jobs = agnes["keyframe_jobs"]
        assert proc.returncode == 0, doc
        assert agnes["frames_per_clip"] == 2 and agnes["images_total"] == 12
        assert len(jobs) == 12
        assert [(j["segment"], j["role"]) for j in jobs[:4]] == [
            (1, "start"), (1, "end"), (2, "start"), (2, "end")]
        assert all("{SEGMENT}" not in j["command"] and "{ROLE}" not in j["command"]
                   for j in jobs)
        assert "keyframe-seg-1-end" in jobs[1]["command"]


def test_a_clip_with_no_end_picture_is_held_back_by_name():
    # With an approved storyboard an empty slot fills from the approved END
    # picture; with no approval on record nothing can fill it and the clip
    # is held by name, never sent with one picture.
    from intake_preflight import factory
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        start = Path(tmp) / "generation/segments/segment-1/keyframe-seg-1-start.png"
        start.parent.mkdir(parents=True)
        start.write_bytes(b"start picture")
        ready, why, _ = factory._agnes_frame_status(tmp, 1)
        assert (ready, why) == (False, "agnes-end-still-missing")


def test_a_picture_with_no_web_link_is_held_back_by_name():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "video-generation", agnes="yes", method=method(),
                       storyboard="approved",
                       progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        (run / "control" / "agnes-frame-urls.json").write_text("{}")
        proc, doc = next_env(run)
        assert doc["reason_code"] == "AGNES_FRAME_URL_MISSING", doc


def test_the_segment_request_carries_first_frame_and_last_frame():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "video-generation", agnes="yes", method=method(),
                       storyboard="approved",
                       progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        proc, doc = next_env(run)
        assert doc["outcome"] == "ok", doc
        jobs = doc["data"]["agnes"]["segment_jobs"]
        assert [j["segment"] for j in jobs] == [1, 2, 3]
        req = json.loads(Path(jobs[1]["request"]).read_text())
        assert req["first_frame"].endswith("seg-2-start.png")
        assert req["last_frame"].endswith("seg-2-end.png")
        assert req["frame_bindings"]["first_frame"]["role"] == "start"
        assert req["frame_bindings"]["last_frame"]["role"] == "end"
        assert len(req["frame_bindings"]["last_frame"]["sha256"]) == 64


def _approved_two_picture_run(tmp):
    return make_run(Path(tmp), "video-generation", agnes="yes", method=method(),
                    storyboard="approved",
                    progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                              "waiting_reason": None})


def _as_jpeg(run, segments):
    """Rename every segment picture to .jpg: what the still door saves when
    Agnes sends a JPEG. The bytes stay the approved pictures' bytes."""
    for n in segments:
        for role in ("start", "end"):
            pic = run / "generation/segments" / ("segment-%d" % n) / (
                "keyframe-seg-%d-%s.png" % (n, role))
            pic.rename(pic.with_suffix(".jpg"))


def test_a_jpeg_keyframe_is_found_by_every_reader():
    from agnes_dispatch import agnes_dispatch as AD
    from frame_support import approved_frames as AF
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = _approved_two_picture_run(tmp)
        _as_jpeg(run, range(1, 11))
        assert not list((run / "generation/segments").rglob("*.png"))
        # video stage: the picture check, the binding and the request all see .jpg
        proc, doc = next_env(run)
        assert doc["outcome"] == "ok", doc
        jobs = doc["data"]["agnes"]["segment_jobs"]
        assert [j["segment"] for j in jobs] == [1, 2, 3]
        req = json.loads(Path(jobs[1]["request"]).read_text())
        assert req["frame_bindings"]["first_frame"]["path"].endswith("keyframe-seg-2-start.jpg")
        assert req["frame_bindings"]["last_frame"]["path"].endswith("keyframe-seg-2-end.jpg")
        # the approved-picture binding accepts the .jpg bytes
        assert AF.refusal(run, 2) is None
        assert AF.segment_path(run, 2, "start").endswith("keyframe-seg-2-start.jpg")
        # frame-urls finds the .jpg pictures and uploads them
        sent = []
        out = AD.publish_frame_urls(
            run, 2, uploader=lambda p: sent.append(p) or "https://x.invalid/%s" % Path(p).name)
        assert out.get("outcome") != "rejected", out
        assert [Path(p).name for p in sent] == ["keyframe-seg-2-start.jpg",
                                                "keyframe-seg-2-end.jpg"]
        book = json.loads((run / "control" / "agnes-frame-urls.json").read_text())
        assert book["keyframe-seg-2-start"].startswith("https://")


def test_a_jpeg_reply_through_dispatch_image_is_found_by_the_readers():
    """The whole chain, with the real still door: a JPEG reply is saved by
    dispatch_image under the keyframe's logical key, and the file it names is
    the one the keyframe skip check, the binding and frame-urls find."""
    import factory as FA
    from agnes_dispatch import agnes_dispatch as AD
    from frame_support import approved_frames as AF
    import spend_ledger as SL
    jpeg = b"\xff\xd8\xff\xe0 jpeg still"
    pic_url = "https://platform-outputs.agnes-ai.space/img/still.jpg"

    def transport(method, url, key, body):
        method = str(method).upper()
        if method == "POST":
            return 200, {"data": [{"b64_json": "", "url": pic_url}]}
        if method == "DOWNLOAD":
            return 200, jpeg
        raise AssertionError(method)

    class Quota:
        def reserve(self, **kw):
            return {"outcome": "ok"}

        def state_path(self):
            return os.path.join(tempfile.mkdtemp(prefix="agnes-quota-"),
                                "agnes-quota-test.sqlite3")

    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = _approved_two_picture_run(tmp)
        seg = run / "generation/segments/segment-2"
        old = seg / "keyframe-seg-2-start.png"
        approved = old.read_bytes()
        old.unlink()                      # the still door makes this one again
        ledger = run / "control" / "chain-spend.sqlite3"
        SL.init_run(str(ledger), "run-t", 100)
        card = {"answers": {"video_style": "2D Hand-Painted",
                            "audio_style": "Soul Ballad", "length": "60 seconds",
                            "video_model": "MiniMax H3 768P"},
                "who": "trevor", "at": "2026-10-13T00:00:00Z",
                "agnes": {"answer": "yes", "at": "2026-10-13T00:00:00Z"}}
        env = AD.dispatch_image({"card_receipt": card}, save_dir=str(seg),
                                ledger_db=str(ledger), run_id="run-t",
                                logical_key="keyframe-seg-2-start", attempt_id="a1",
                                prompt="A still.", quota=Quota(), run_dir=str(run),
                                key="cpk-FAKE-never-real", transport=transport)
        assert env["outcome"] == "ok", (env["outcome"], env.get("reason_code"), env.get("next_action"))
        saved = Path(env["evidence"]["saved_paths"][0])
        assert saved.name == "keyframe-seg-2-start.jpg", saved
        assert saved.parent == seg and saved.read_bytes() == jpeg
        # the keyframe skip check finds it (no second Agnes call for this picture)
        assert FA._agnes_frame_path(run, 2, "start") == saved
        assert AD.frame_picture_path(run, 2, "start") == saved
        assert Path(AF.segment_path(run, 2, "start")) == saved
        assert not old.exists()
        assert approved != jpeg           # the .png it replaced was a different file


def test_a_jpeg_keyframe_is_not_made_again():
    # No second Agnes call: the keyframe stage skips a picture that already
    # exists as .jpg, exactly as it skips a .png.
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "image-keyframes", agnes="yes", method=method(),
                       progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        seg = run / "generation/segments/segment-1"
        seg.mkdir(parents=True, exist_ok=True)
        (seg / "keyframe-seg-1-start.jpg").write_bytes(b"\xff\xd8\xff\xe0 start")
        (seg / "keyframe-seg-1-end.jpg").write_bytes(b"\xff\xd8\xff\xe0 end")
        proc, doc = next_env(run)
        jobs = doc["data"]["agnes"]["keyframe_jobs"]
        assert proc.returncode == 0, doc
        assert [(j["segment"], j["role"]) for j in jobs] == [
            (2, "start"), (2, "end"), (3, "start"), (3, "end")], jobs


def test_the_pictures_sent_are_the_pictures_the_client_approved():
    import hashlib
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = _approved_two_picture_run(tmp)
        proc, doc = next_env(run)
        assert doc["outcome"] == "ok", doc
        sb = run / "storyboard"
        stills = json.loads((sb / "stills.json").read_text())
        ends = json.loads((sb / "end-stills.json").read_text())
        req = json.loads(Path(doc["data"]["agnes"]["segment_jobs"][1]["request"]).read_text())
        sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()  # noqa: E731
        assert req["frame_bindings"]["first_frame"]["sha256"] == sha(stills["s2"])
        assert req["frame_bindings"]["last_frame"]["sha256"] == sha(ends["s2"])


def test_changing_an_approved_start_or_end_picture_after_approval_refuses_dispatch():
    for role in ("start", "end"):
        with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
            run = _approved_two_picture_run(tmp)
            pic = run / "generation/segments/segment-2" / ("keyframe-seg-2-%s.png" % role)
            pic.write_bytes(pic.read_bytes() + b" swapped after approval")
            proc, doc = next_env(run)
            held = {h["segment"]: h["reason_code"]
                    for h in doc["data"]["agnes"]["segments_held"]}
            assert held == {2: "AGNES_PICTURE_NOT_APPROVED"}, doc
            assert 2 not in [j["segment"] for j in doc["data"]["agnes"]["segment_jobs"]]
            from agnes_dispatch import agnes_dispatch as AD
            out = AD.publish_frame_urls(run, 2, uploader=lambda p: "https://x.invalid/a.png")
            assert out["reason_code"] == "AGNES_PICTURE_NOT_APPROVED" and role in out["detail"], out
            assert not (run / "control" / "agnes-frame-urls.json").read_text().count("_sha256")


def test_changing_the_approved_storyboard_picture_itself_refuses_dispatch():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = _approved_two_picture_run(tmp)
        ends = json.loads((run / "storyboard" / "end-stills.json").read_text())
        Path(ends["s1"]).write_bytes(b"a different end picture")
        proc, doc = next_env(run)
        assert doc["outcome"] == "waiting", doc
        assert doc["reason_code"] == "storyboard-approval-required", doc


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
