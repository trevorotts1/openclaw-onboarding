"""U2: an approval reminder carries the thing being approved again, and the
finish message gives a tap-to-watch link, not a folder."""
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
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import run_watch as RW                                   # noqa: E402
import test_run_watch as T                               # noqa: E402

URL = "https://media.example.com/final/video.mp4"


def _waiting(tmp, name, stage, **files):
    run = T.make_run(tmp, name, base_ago_s=20 * 60)
    for s in T.STAGES:
        if s == stage:
            break
        T.set_stage(run, name, s, "COMPLETE", age_s=10 * 60)
    T.set_stage(run, name, stage, "WAITING_APPROVAL", age_s=60)
    return run


def test_script_reminder_attaches_the_script_again():
    tmp = tempfile.mkdtemp(prefix="rw-u2-")
    run = _waiting(tmp, "s1", "script-lyrics")
    (run / "creative").mkdir()
    (run / "creative" / "script-for-approval.txt").write_text("the words")
    env = RW.build(run, now=T.NOW)
    assert env["media_for_client"] == [str(run / "creative" / "script-for-approval.txt")]
    assert env["send_blocked"] == "" and env["media_missing_for"] == []
    assert "(attached)" in env["message_for_client"] or "attached" in env["message_for_client"]


def test_song_reminder_attaches_all_the_songs_again():
    tmp = tempfile.mkdtemp(prefix="rw-u2-")
    run = _waiting(tmp, "s2", "music")
    (run / "song-choices").mkdir()
    files = []
    for n in (1, 2, 3):
        f = run / "song-choices" / ("song-%d.mp3" % n)
        f.write_bytes(b"a")
        files.append(str(f))
    (run / "song-choices" / "state.json").write_text(json.dumps(
        {"offered": {str(n): {"label": "Version %d" % n, "file": files[n - 1]} for n in (1, 2, 3)}}))
    env = RW.build(run, now=T.NOW)
    assert env["media_for_client"] == files


def test_storyboard_reminder_attaches_the_pictures_again():
    tmp = tempfile.mkdtemp(prefix="rw-u2-")
    run = _waiting(tmp, "s3", "storyboard")
    (run / "storyboard").mkdir()
    stills = {}
    for i in (1, 2):
        f = run / "storyboard" / ("s%d.png" % i)
        f.write_bytes(b"p")
        stills["s%d" % i] = str(f)
    (run / "storyboard" / "stills.json").write_text(json.dumps(stills))
    env = RW.build(run, now=T.NOW)
    assert env["media_for_client"] == list(stills.values())


def test_a_reminder_with_nothing_to_attach_is_blocked_not_sent_bare():
    tmp = tempfile.mkdtemp(prefix="rw-u2-")
    run = _waiting(tmp, "s4", "script-lyrics")          # no script file on disk
    env = RW.build(run, now=T.NOW)
    assert env["media_for_client"] == []
    assert env["send_blocked"] == "APPROVAL_MEDIA_MISSING"
    assert env["media_missing_for"] == ["script-lyrics"]


def _complete(tmp, name):
    run = T.make_run(tmp, name, base_ago_s=190 * 60)
    for s in T.STAGES:
        T.set_stage(run, name, s, "COMPLETE", age_s=20 * 60)
    return run


def test_finish_message_gives_the_verified_link():
    tmp = tempfile.mkdtemp(prefix="rw-u2-")
    run = _complete(tmp, "d1")
    (run / "control" / "final-video-delivered.json").write_text(json.dumps(
        {"url": URL, "verified_http": 200, "sha256": "ab" * 32, "delivered": True}))
    env = RW.build(run, now=T.NOW)
    assert env["message_for_client"] == "Your video is done! Tap here to watch it: " + URL
    assert env["video_link"] == URL


def test_finish_message_never_points_to_a_folder_or_an_unverified_link():
    tmp = tempfile.mkdtemp(prefix="rw-u2-")
    run = _complete(tmp, "d2")
    (run / "control" / "final-video-delivered.json").write_text(json.dumps(
        {"url": URL, "verified_http": 0, "sha256": "ab"}))
    env = RW.build(run, now=T.NOW)
    msg = env["message_for_client"]
    assert "folder" not in msg and URL not in msg
    assert env["video_link"] == ""


# --- the keepalive that actually sends the reminders (M14) ------------------
import subprocess                                          # noqa: E402
import types                                               # noqa: E402

import keepalive_core as KC                                # noqa: E402

NOON_EASTERN = 1796144400   # 2026-12-01 12:00 PM US Eastern (17:00 UTC)


def _tick_with(envelope, tmp):
    """Run ONE real keepalive tick over a run whose watcher reports ``envelope``;
    returns the argv lists the tick handed to the chat sender."""
    runs = os.path.join(tmp, "runs")
    run = os.path.join(runs, "run-a")
    os.makedirs(os.path.join(run, "control"))
    open(os.path.join(run, "control", "state.sqlite3"), "w").close()
    origin = {"kind": "chat", "channel": "whatsapp", "target": "c-42"}
    os.makedirs(os.path.join(runs, ".keepalive"))
    with open(os.path.join(runs, ".keepalive", "run-registry.json"), "w") as f:
        json.dump({"schema": "blackceo.run-registry/v1", "cursor": {"next_index": 0},
                   "runs": {"run-a": {"run_id": "run-a", "state": "active",
                                      "next_due_at": 0, "origins": [origin],
                                      "origin": origin}}}, f)
    sends = []
    real = subprocess.run

    def fake(argv, *a, **k):
        argv = list(argv)
        if any(str(x).endswith("run_watch.py") for x in argv):
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(envelope), stderr="")
        if any(str(x).endswith("channel_send.py") for x in argv):
            sends.append(argv)
            return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
        return real(argv, *a, **k)
    KC.subprocess.run = fake
    # Pin the clock to noon US Eastern so quiet hours (9 PM to 8 AM) never
    # hold the progress message, whatever hour the suite runs at.
    real_now = KC.now
    KC.now = lambda: NOON_EASTERN
    try:
        KC.tick(runs)
    finally:
        KC.subprocess.run = real
        KC.now = real_now
    return sends


def _envelope(**kw):
    env = {"message_for_client": "Your script is ready (attached). Do you approve it, or "
                                 "would you like a change?",
           "message_key": "k1", "message_kind": "needs_you", "decisions_pending": [],
           "media_for_client": [], "media_missing_for": [], "send_blocked": ""}
    env.update(kw)
    return env


def _media_of(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--media"]


def test_the_keepalive_sends_the_approval_reminder_with_its_files():
    tmp = tempfile.mkdtemp(prefix="ka-u2-")
    script = os.path.join(tmp, "script.pdf")
    open(script, "wb").write(b"%PDF")
    sends = _tick_with(_envelope(media_for_client=[script]), tmp)
    assert len(sends) == 1
    assert _media_of(sends[0]) == [script]
    assert "whatsapp" in sends[0][sends[0].index("--origin") + 1]


def test_the_keepalive_never_sends_an_approval_ask_with_nothing_attached():
    tmp = tempfile.mkdtemp(prefix="ka-u2-")
    sends = _tick_with(_envelope(media_missing_for=["script-lyrics"],
                                 send_blocked="APPROVAL_MEDIA_MISSING"), tmp)
    assert sends == []


def test_a_plain_progress_message_needs_no_attachment():
    tmp = tempfile.mkdtemp(prefix="ka-u2-")
    sends = _tick_with(_envelope(message_kind="progress", message_for_client="Step 2 of 6 is moving."), tmp)
    assert len(sends) == 1 and _media_of(sends[0]) == []


def test_delivery_argv_carries_every_file():
    argv = KC.delivery_argv("cs.py", {"kind": "chat", "channel": "telegram", "target": "1"},
                            "/r", "hi", media=["/a.png", "/b.mp3"])
    assert _media_of(argv) == ["/a.png", "/b.mp3"]


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
