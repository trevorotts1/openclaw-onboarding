"""U2: an approval reminder carries the thing being approved again, and the
finish message gives a tap-to-watch link, not a folder."""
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
