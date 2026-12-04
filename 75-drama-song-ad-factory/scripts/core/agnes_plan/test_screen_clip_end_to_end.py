"""Round 4: a clip that shows a device is two handed-out steps (plate, then composite), the
plate is never saved as the finished picture, and the door refuses a key that differs from
the request's. Every command below is the one `next` hands out, run for real with a fake
Agnes transport (no network, no key)."""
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
import functools
import io
import json
import os
import shlex
import sqlite3
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

import spend_ledger as L  # noqa: E402
from agnes_dispatch import agnes_dispatch as AD  # noqa: E402
from intake_preflight import factory as F  # noqa: E402
from keyframes import still_writer as SW  # noqa: E402
from keyframes import test_still_writer as T  # noqa: E402
from screen_composite import screen_composite as SC  # noqa: E402
from screen_composite import test_screen_composite as TS  # noqa: E402

RECEIPT = {"answers": {"video_style": "2D Hand-Painted", "audio_style": "Soul Ballad",
                       "length": "60 seconds", "video_model": "MiniMax H3 768P"},
           "who": "operator", "at": "2026-10-13T00:00:00Z",
           "agnes": {"answer": "yes", "at": "2026-10-13T00:00:00Z"}}


class FakeQuota:
    def __init__(self, root):
        self.path = os.path.join(root, "quota", "agnes-quota.sqlite3")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)

    def reserve(self, kind=None, units=None, run_id=None, logical_key=None):
        return {"outcome": "ok", "row_id": 1}

    def state_path(self):
        return self.path

    def settle(self, row_id, outcome, seconds_used=None):
        pass


def _png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeAgnes:
    """The vendor: one submit answer, then the plate (a real green-screen picture)."""

    def __init__(self, plate_bytes):
        self.plate_bytes = plate_bytes
        self.posts = 0

    def __call__(self, method, url, key, body):
        if method == "POST":
            self.posts += 1
            return 200, {"data": [{"url": "https://cdn.example.invalid/p.png"}]}
        if method == "DOWNLOAD":
            return 200, self.plate_bytes
        raise AssertionError("unexpected transport method %r" % method)


def _screen_run(tmp):
    run = T.make_run(tmp)
    (run / "control" / "client-constraints.json").write_text(
        json.dumps({"screens": {"1/start": "phone"}}))
    (run / "control" / "card-receipt.json").write_text(json.dumps(RECEIPT))
    SW.write(run, 20, T.fake_call(), "still-writer-1")
    SW.check(run, T.fake_check(), "still-check-1", 20)
    shots = run / "control" / "app-screens"
    shots.mkdir()
    TS.screenshot(390, 844).save(shots / "phone.png")
    L.init_run(str(run / "spend.sqlite3"), "run-t", 100, repair_cap=2)
    return run


def _jobs(run):
    cmd = F._runbook_rows()[0]["agnes-keyframes"]["command"]
    return F._agnes_keyframe_jobs(str(run), 2, cmd, delivered_s=20)


def _job(run, seg, role):
    return [j for j in _jobs(run) if (j["segment"], j["role"]) == (seg, role)][0]


def _argv(run, command):
    return shlex.split(command.replace("{RUN_ID}", "run-t").replace("{RUN}", str(run)))


def _flag(run, command, name):
    argv = _argv(run, command)
    return argv[argv.index(name) + 1]


def _run_door(run, command, fake, capsys):
    """Run a handed-out agnes_dispatch command through its own CLI, vendor faked."""
    argv = _argv(run, command)
    assert argv[:2] == ["python3", "scripts/core/agnes_dispatch/agnes_dispatch.py"], argv
    real = AD.dispatch_image
    AD.dispatch_image = functools.partial(
        real, transport=fake, key="canary-agnes-0000", quota=FakeQuota(str(run)),
        sleep=lambda s: None, jitter=lambda span: 0.0)
    try:
        rc = AD.main(argv[2:])
    finally:
        AD.dispatch_image = real
    return rc, json.loads(capsys.readouterr().out)


def test_a_screen_clip_is_handed_out_as_a_plate_then_a_composite_that_writes_the_keyframe(capsys):
    with tempfile.TemporaryDirectory() as tmp:
        run = _screen_run(tmp)
        seg = run / "generation" / "segments" / "segment-1"
        job = _job(run, 1, "start")
        # 1. the plate: its own key, never the keyframe name
        assert job["step"] == "plate" and job["screen"] == "phone" and "held" not in job
        assert _flag(run, job["command"], "--logical-key") == "plate-seg-1-start"
        assert "keyframe-seg-1-start" not in job["command"]
        assert [s["step"] for s in job["steps"]] == ["plate", "screen_composite"]
        plate_png = _png(TS.plate(TS.PHONE_QUAD, decoy=False))
        rc, env = _run_door(run, job["command"], FakeAgnes(plate_png), capsys)
        assert rc == 0 and env["outcome"] == "ok", env
        assert (seg / "plate-seg-1-start.png").is_file()
        assert not (seg / "keyframe-seg-1-start.png").exists()     # the green plate is not the picture
        # 2. next hands out the composite step, which writes the keyframe the video stage reads
        job = _job(run, 1, "start")
        assert job["step"] == "screen_composite" and "held" not in job
        argv = _argv(run, job["command"])
        assert argv[1] == "scripts/core/screen_composite/screen_composite.py"
        assert argv[argv.index("--out") + 1].endswith(
            "generation/segments/segment-1/keyframe-seg-1-start.png")
        assert argv[argv.index("--orient") + 1] == "portrait"
        with redirect_stdout(io.StringIO()):
            assert SC.main(argv[2:]) == 0
        done = Image.open(seg / "keyframe-seg-1-start.png").convert("RGB")
        assert TS.green_left(done) < 100                              # the screen is the app, not green
        assert done.tobytes() != Image.open(seg / "plate-seg-1-start.png").convert("RGB").tobytes()
        # 3. the picture now exists for every reader: the job is gone, the end picture is plain
        left = [(j["segment"], j["role"]) for j in _jobs(run)]
        assert (1, "start") not in left and (1, "end") in left
        end = _job(run, 1, "end")
        assert _flag(run, end["command"], "--logical-key") == "keyframe-seg-1-end"
        assert "steps" not in end


def test_the_composite_step_waits_for_the_clients_own_screenshot():
    with tempfile.TemporaryDirectory() as tmp:
        run = _screen_run(tmp)
        (run / "control" / "app-screens" / "phone.png").unlink()
        seg = run / "generation" / "segments" / "segment-1"
        seg.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (40, 40), (0, 255, 0)).save(seg / "plate-seg-1-start.png")
        job = _job(run, 1, "start")
        assert job["step"] == "screen_composite" and job["held"] == "SCREEN_IMAGE_MISSING"


def test_the_door_refuses_a_key_that_differs_from_the_requests_key(capsys):
    with tempfile.TemporaryDirectory() as tmp:
        run = _screen_run(tmp)
        job = _job(run, 1, "start")
        wrong = job["command"].replace("'plate-seg-1-start'", "'keyframe-seg-1-start'")
        assert wrong != job["command"] and _flag(run, wrong, "--logical-key") == "keyframe-seg-1-start"
        fake = FakeAgnes(_png(TS.plate(TS.PHONE_QUAD, decoy=False)))
        rc, env = _run_door(run, wrong, fake, capsys)
        assert rc != 0 and env["reason_code"] == "KEYFRAME_PATH_MISMATCH", env
        assert fake.posts == 0
        seg = run / "generation" / "segments" / "segment-1"
        assert not seg.exists() or not list(seg.glob("*seg-1-start*"))
        conn = sqlite3.connect(str(run / "spend.sqlite3"))
        try:
            assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0   # nothing reserved
        finally:
            conn.close()


def test_a_retry_name_of_the_same_key_is_not_a_mismatch():
    assert AD.check_request_key({"logical_key": "plate-seg-1-start"}, "plate-seg-1-start-r2") is None
    assert AD.check_request_key({"logical_key": "plate-seg-1-start-r2"}, "plate-seg-1-start") is None
    assert AD.check_request_key({}, "anything") is None
    assert AD.check_request_key({"logical_key": "plate-seg-1-end"}, "keyframe-seg-1-end")[0] \
        == "KEYFRAME_PATH_MISMATCH"


def test_a_plate_saved_under_a_retry_name_is_found_and_next_hands_out_the_composite():
    with tempfile.TemporaryDirectory() as tmp:
        run = _screen_run(tmp)
        seg = run / "generation" / "segments" / "segment-1"
        seg.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (40, 40), (0, 255, 0)).save(seg / "plate-seg-1-start-r2.png")
        assert F._segment_file(run, 1, "plate-seg-1-start").name == "plate-seg-1-start-r2.png"
        job = _job(run, 1, "start")
        assert job["step"] == "screen_composite", job


def _stale_run(tmp):
    """A screen clip whose keyframe name already holds the raw green plate (a pre-fix run)."""
    run = _screen_run(tmp)
    seg = run / "generation" / "segments" / "segment-1"
    seg.mkdir(parents=True, exist_ok=True)
    TS.plate(TS.PHONE_QUAD, decoy=False).save(seg / "keyframe-seg-1-start.png")
    return run, seg


def test_a_raw_green_plate_under_the_keyframe_name_is_composited_never_skipped_or_remade(capsys):
    with tempfile.TemporaryDirectory() as tmp:
        run, seg = _stale_run(tmp)
        raw = (seg / "keyframe-seg-1-start.png").read_bytes()
        job = _job(run, 1, "start")
        assert job["step"] == "screen_composite" and job.get("stale_keyframe") is True, job
        assert "held" not in job
        argv = _argv(run, job["command"])
        assert argv[1] == "scripts/core/screen_composite/screen_composite.py"       # no paid picture
        assert "--replace-stale" in argv
        assert argv[argv.index("--plate") + 1] == argv[argv.index("--out") + 1]
        # the plain command (no flag) still never overwrites
        plain = [a for a in argv[2:] if a != "--replace-stale"]
        with redirect_stdout(io.StringIO()):
            assert SC.main(plain) == 0
        assert (seg / "keyframe-seg-1-start.png").read_bytes() == raw
        with redirect_stdout(io.StringIO()):
            assert SC.main(argv[2:]) == 0
        done = Image.open(seg / "keyframe-seg-1-start.png").convert("RGB")
        assert TS.green_left(done) < 100
        assert (seg / "keyframe-seg-1-start.composite.json").is_file()
        assert (1, "start") not in [(j["segment"], j["role"]) for j in _jobs(run)]
        finished = (seg / "keyframe-seg-1-start.png").read_bytes()
        with redirect_stdout(io.StringIO()):
            assert SC.main(argv[2:]) == 0                    # a finished picture is never touched
        assert (seg / "keyframe-seg-1-start.png").read_bytes() == finished


def test_a_stale_keyframe_uses_the_plate_file_when_one_exists_and_waits_for_the_screenshot():
    with tempfile.TemporaryDirectory() as tmp:
        run, seg = _stale_run(tmp)
        (seg / "plate-seg-1-start.png").write_bytes((seg / "keyframe-seg-1-start.png").read_bytes())
        job = _job(run, 1, "start")
        argv = _argv(run, job["command"])
        assert argv[argv.index("--plate") + 1].endswith("plate-seg-1-start.png")
        assert "--replace-stale" in argv
        (run / "control" / "app-screens" / "phone.png").unlink()
        assert _job(run, 1, "start")["held"] == "SCREEN_IMAGE_MISSING"


def test_only_a_screen_clip_with_no_composite_record_and_a_green_key_is_stale():
    with tempfile.TemporaryDirectory() as tmp:
        run, seg = _stale_run(tmp)
        (seg / "keyframe-seg-1-end.png").write_bytes((seg / "keyframe-seg-1-start.png").read_bytes())
        ends = [j for j in _jobs(run) if (j["segment"], j["role"]) == (1, "end")]
        assert ends == []                                     # no device on the end: skipped as made
        Image.new("RGB", (60, 60), (120, 90, 80)).save(seg / "keyframe-seg-1-start.png")
        assert (1, "start") not in [(j["segment"], j["role"]) for j in _jobs(run)]   # no green key


def test_a_finished_picture_with_a_record_is_not_stale_even_if_the_app_screen_is_green():
    with tempfile.TemporaryDirectory() as tmp:
        run, seg = _stale_run(tmp)
        key = seg / "keyframe-seg-1-start.png"
        assert SC.needs_composite(str(key)) is True
        (seg / "keyframe-seg-1-start.composite.json").write_text(
            json.dumps({"outcome": "ok", "sha256": SC._sha256(str(key))}))
        assert SC.needs_composite(str(key)) is False
        assert (1, "start") not in [(j["segment"], j["role"]) for j in _jobs(run)]
        (seg / "keyframe-seg-1-start.composite.json").write_text(
            json.dumps({"outcome": "ok", "sha256": "0" * 64}))      # the file changed since
        assert SC.needs_composite(str(key)) is True


def test_an_unreadable_keyframe_on_a_screen_clip_is_held_never_skipped_as_made():
    with tempfile.TemporaryDirectory() as tmp:
        run, seg = _stale_run(tmp)
        (seg / "keyframe-seg-1-start.png").write_bytes(b"not a png")
        job = _job(run, 1, "start")
        assert job["step"] == "screen_composite", job
        assert job["held"] == "SCREEN_COMPOSITE_CHECK_UNAVAILABLE", job
        assert "agnes_dispatch" not in job.get("command", "")          # never a new paid picture
