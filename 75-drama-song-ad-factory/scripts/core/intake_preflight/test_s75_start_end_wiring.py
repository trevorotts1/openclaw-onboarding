"""Trevor 2026-12-01: the start-and-end picture rule is wired end to end.

Covers the production paths the plan added: the prompt/request files written
from the prompt templates, the Agnes frame-link step, the KIE end-role upload
flag, the two-picture KIE request builder, and the atomic whole-shot redo.

Run: python3 -m pytest -q scripts/core/intake_preflight/test_s75_start_end_wiring.py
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

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(CORE / "intake_preflight"))
sys.path.insert(0, str(CORE / "storyboard_director"))

import agnes_plan as AP  # noqa: E402
from agnes_dispatch import agnes_dispatch as AD  # noqa: E402

BLUEPRINT = {"story_beats": [
    {"story_beat_id": "BASELINE", "start_s": 0.0, "end_s": 5.0,
     "development": "she opens the laptop", "change": "she settles into the routine",
     "intended_emotion": "weary"},
    {"story_beat_id": "PAIN", "start_s": 5.0, "end_s": 10.0,
     "development": "the routine fails", "change": "she pushes back from the desk",
     "intended_emotion": "frustration"},
    {"story_beat_id": "TURN", "start_s": 10.0, "end_s": 20.0,
     "development": "she finds the one change", "change": "she types the new line",
     "intended_emotion": "hope"}]}


sys.path.insert(0, str(CORE / "keyframes"))
import test_still_writer as TSW  # noqa: E402  the real-records fixture run
from keyframes import still_writer as SW  # noqa: E402
from prompt_templates import prompt_builder as PB  # noqa: E402


def _run_with_lock(tmp):
    """A run built from real records (look lock, approved character bible,
    World Bible) whose writer parts were written through the BUILD binding."""
    run = TSW.make_run(tmp)
    SW.write(run, 30, TSW.fake_call(), "still-writer-1")
    SW.check(run, TSW.fake_check(), "still-check-1", 30)
    return run


def test_still_files_are_written_from_the_templates_in_band():
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        run = _run_with_lock(tmp)
        out = AP.write_still_files(run, 1, total_clips=3)
        assert set(out) == {"start", "end"}
        seg = run / "generation" / "segments"
        for role in ("start", "end"):
            text = (seg / ("segment-1-%s.prompt.txt" % role)).read_text()
            lo, _, hi, _ = PB.agnes_image_band()
            assert lo <= len(text) <= hi
            req = json.loads((seg / ("segment-1-%s-req.json" % role)).read_text())
            assert req["frame_role"] == role and req["segment"] == 1
        assert ((seg / "segment-1-start.prompt.txt").read_text()
                != (seg / "segment-1-end.prompt.txt").read_text())


def test_still_files_refuse_a_missing_lock_and_write_nothing():
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        run = _run_with_lock(tmp)
        (run / "control" / "look-lock.json").unlink()
        try:
            AP.write_still_files(run, 1, total_clips=3)
        except AP.PlanError as exc:
            assert exc.code == "LOOK_LOCK_MISSING"
        else:
            raise AssertionError("no lock was not refused")
        assert not (run / "generation").exists()


def test_still_files_cli_exits_two_on_a_refusal():
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        run = Path(tmp) / "empty"
        run.mkdir()
        assert AP.main(["still-files", "--run-dir", str(run), "--segment", "1",
                        "--clips", "3"]) == 2


def test_keyframe_jobs_prepare_files_and_hold_a_thin_spec():
    import factory
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        run = _run_with_lock(tmp)
        jobs = factory._agnes_keyframe_jobs(run, 2, "cmd {SEGMENT} {ROLE}")
        assert len(jobs) == 4 and all("held" not in j for j in jobs)
        assert "still-files" in jobs[0]["prepare"]
        assert (run / "generation" / "segments" / "segment-2-end.prompt.txt").is_file()
        (run / "storyboard" / "still-parts.json").unlink()
        held = factory._agnes_keyframe_jobs(run, 1, "cmd {SEGMENT} {ROLE}")
        assert all(j.get("held") == "STILL_PARTS_MISSING" for j in held)


def _approve_one_clip(run, start_bytes, end_bytes):
    """An approved one-shot storyboard whose pictures are these bytes (the
    binding refuses a run with no approval on record)."""
    import hashlib
    sb = run / "storyboard"
    sb.mkdir(parents=True, exist_ok=True)
    (sb / "s1.png").write_bytes(start_bytes)
    (sb / "s1-end.png").write_bytes(end_bytes)
    (sb / "shot-list.json").write_text(json.dumps({"shots": [
        {"shot_id": "s1", "song_start": 0, "song_end": 10}]}))
    (sb / "stills.json").write_text(json.dumps({"s1": str(sb / "s1.png")}))
    (sb / "end-stills.json").write_text(json.dumps({"s1": str(sb / "s1-end.png")}))
    (sb / "approval.json").write_text(json.dumps({"state": "approved", "shots": {"s1": {
        "status": "approved",
        "still_sha256": hashlib.sha256(start_bytes).hexdigest(),
        "end_still_sha256": hashlib.sha256(end_bytes).hexdigest()}}}))


def test_frame_urls_upload_both_pictures_and_record_links():
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        run = Path(tmp) / "run"
        seg = run / "generation" / "segments" / "segment-1"
        seg.mkdir(parents=True)
        (seg / "keyframe-seg-1-start.png").write_bytes(b"a")
        (run / "control").mkdir()
        _approve_one_clip(run, b"a", b"b")
        calls = []
        up = lambda f: (calls.append(f), "https://files.example/%d.png" % len(calls))[1]
        out = AD.publish_frame_urls(run, 1, uploader=up)
        assert out["reason_code"] == "AGNES_FRAME_PICTURE_MISSING" and not calls
        (seg / "keyframe-seg-1-end.png").write_bytes(b"b")
        out = AD.publish_frame_urls(run, 1, uploader=up)
        assert out["outcome"] == "ok" and len(calls) == 2
        book = json.loads((run / "control" / "agnes-frame-urls.json").read_text())
        assert book["keyframe-seg-1-start"].startswith("https://")
        assert book["keyframe-seg-1-end"].startswith("https://")
        again = AD.publish_frame_urls(run, 1, uploader=up)      # same bytes: no re-upload
        assert again["outcome"] == "ok" and len(calls) == 2
        import factory
        ready, why, urls = factory._agnes_frame_status(run, 1)
        assert ready and set(urls) == {"start", "end"}


def test_frame_urls_refuse_a_non_https_link():
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        run = Path(tmp) / "run"
        seg = run / "generation" / "segments" / "segment-1"
        seg.mkdir(parents=True)
        for role in ("start", "end"):
            (seg / ("keyframe-seg-1-%s.png" % role)).write_bytes(b"x")
        _approve_one_clip(run, b"x", b"x")
        out = AD.publish_frame_urls(run, 1, uploader=lambda f: "/local/path.png")
        assert out["reason_code"] == "AGNES_FRAME_URL_MISSING"


def test_upload_storyboard_frame_cli_takes_a_role_flag():
    from kie_dispatch import kie_dispatch as KD
    seen = {}

    def fake(run_dir, shot_id, **kw):
        seen.update(kw)
        return {"frame_role": kw["role"]}
    real = KD.upload_storyboard_frame
    KD.upload_storyboard_frame = fake
    try:
        for argv, want in ((["upload-storyboard-frame", "--run-dir", "/x", "--shot-id", "s1"], "start"),
                           (["upload-storyboard-frame", "--run-dir", "/x", "--shot-id", "s1",
                             "--role", "end"], "end")):
            assert KD.main(argv) == 0
            assert seen["role"] == want
    finally:
        KD.upload_storyboard_frame = real


def test_video_request_cli_sends_both_frames_or_refuses():
    from unittest import mock
    from choice_card.video_models import video_models as VM
    import frame_support as FS
    two = [m for m in VM.MODELS if FS.frames_per_clip(m["kie_model"])[0] == 2]
    assert two, "no two-picture model on the card"
    model = two[0]
    import kie_dispatch.model_lock as ML
    with tempfile.TemporaryDirectory(prefix="s75-wire-") as tmp:
        prompt = Path(tmp) / "p.txt"
        prompt.write_text("a clip")
        out = Path(tmp) / "req.json"
        secs = min(model.get("clip_s") or [model["shot_s"]])
        base = ["request", "--state-store", "s", "--run-id", "r", "--prompt-file",
                str(prompt), "--duration", str(secs),
                "--first-frame-url", "https://f.example/a.png", "--out", str(out)]
        with mock.patch.object(VM, "chosen", return_value=model), \
                mock.patch.object(ML, "read_locked_model", return_value=None):
            assert VM.main(base) == 2 and not out.exists()
            assert VM.main(base + ["--last-frame-url", "https://f.example/b.png"]) == 0
        body = json.dumps(json.loads(out.read_text()))
        assert "a.png" in body and "b.png" in body


def _redo_run():
    from test_end_pictures import fixture
    return fixture()


def test_whole_shot_redo_makes_exactly_two_pictures():
    import approval_runner as AR
    run, *_ = _redo_run()
    AR.run(run, lambda m, i: None)
    AR.run(run, lambda m, i: None, reply="GO")
    redo = os.path.join(run, "storyboard", "redo")
    asked = []
    step = AR.run(run, lambda m, i: None, reply="shot 2: she smiles")
    assert step["action"] == "regenerate_still" and step["picture"] == "start"
    asked.append(step["pictures"][0]["card"])
    open(os.path.join(redo, "s2.png"), "wb").write(b"new start")
    step = AR.run(run, lambda m, i: None)
    assert step["action"] == "regenerate_still" and step["picture"] == "end", step
    asked.append(step["pictures"][0]["card"])
    open(os.path.join(redo, "s2-end.png"), "wb").write(b"new end")
    done = AR.run(run, lambda m, i: None)
    assert done["action"] == "revised", done
    assert [os.path.basename(c) for c in asked] == ["s2.json", "s2-end.json"]
    made = [f for f in os.listdir(redo) if f.endswith(".png")]
    assert len(made) == 2, made                      # 2 pictures, never 3
    assert not [f for f in os.listdir(redo) if f.endswith(".consumed.json")]


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
