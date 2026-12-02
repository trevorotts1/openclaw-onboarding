"""U1: the ONE approval sender (approval_send).

An approval ask carries the thing being approved, in the client's own channel:
images attached as images, audio and documents attached as files, a video as a
tappable https link. An ask with nothing attached, or one that points to a
path, the Command Center or the studio page, is refused and nothing is sent.

Run: python3 -m pytest -q scripts/core/test_approval_send_u1.py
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

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import approval_send as AS                                   # noqa: E402
from choice_card.intake_card import delivery_outbox as DO    # noqa: E402


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def _run(tmp_path, channel="telegram", conv="900100200"):
    run = str(tmp_path / "run")
    os.makedirs(run)
    if channel:
        DO.save_origin(run, DO.origin_record(channel=channel, conversation_id=conv,
                                             account_id="acct1"))
    return run


def _file(tmp_path, name, data=b"x"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


class Sink:
    def __init__(self):
        self.argv = []

    def __call__(self, argv):
        self.argv.append(list(argv))
        return {"ok": True}


def _val(argv, flag):
    return argv[argv.index(flag) + 1]


def _media(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--media"]


@pytest.mark.parametrize("channel", ["telegram", "whatsapp", "slack", "imessage", "app"])
def test_the_send_uses_the_clients_own_channel(tmp_path, channel):
    run = _run(tmp_path, channel)
    sink = Sink()
    out = AS.send_approval_request(run, "image", "Do you like this picture?",
                                   media=[_file(tmp_path, "a.png")], runner=sink, mirror=False)
    argv = sink.argv[0]
    assert _val(argv, "--channel") == channel and _val(argv, "--target") == "900100200"
    assert _val(argv, "--account") == "acct1"
    assert out["channel"] == channel and len(_media(argv)) == 1


def test_every_kind_attaches_its_item(tmp_path):
    run = _run(tmp_path, "whatsapp")
    items = {"song": ["s1.mp3", "s2.mp3"], "image": ["a.png"], "storyboard": ["b.png", "c.jpg"],
             "character": ["d.webp"], "script": ["script.pdf"], "document": ["doc.pdf"],
             "recap": ["song.mp3", "sheet.png"]}
    for kind, names in items.items():
        sink = Sink()
        AS.send_approval_request(run, kind, "Here is your %s. Say yes if you like it." % kind,
                                 media=[_file(tmp_path, n) for n in names], runner=sink,
                                 mirror=False)
        assert [os.path.basename(m) for m in _media(sink.argv[0])] == names, kind
        assert _val(sink.argv[0], "--channel") == "whatsapp"


def test_a_video_is_a_tappable_https_link_in_the_text(tmp_path):
    run = _run(tmp_path, "slack")
    sink = Sink()
    out = AS.send_approval_request(run, "video", "Your video is ready.",
                                   video_url="https://media.example.com/v/abc.mp4",
                                   runner=sink, mirror=False)
    assert "https://media.example.com/v/abc.mp4" in _val(sink.argv[0], "--message")
    assert out["video_url"] == "https://media.example.com/v/abc.mp4"
    assert _media(sink.argv[0]) == []                  # a link, not a file


@pytest.mark.parametrize("kind", ["song", "image", "storyboard", "character", "script",
                                  "document", "recap"])
def test_empty_media_is_refused_and_nothing_is_sent(tmp_path, kind):
    run, sink = _run(tmp_path), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, kind, "Do you like it?", media=[], runner=sink)
    assert e.value.code == "APPROVAL_MEDIA_MISSING" and sink.argv == []


def test_a_missing_file_counts_as_nothing_attached(tmp_path):
    run, sink = _run(tmp_path), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, "image", "Like it?", media=[str(tmp_path / "nope.png")],
                                 runner=sink)
    assert e.value.code == "APPROVAL_MEDIA_MISSING" and sink.argv == []


def test_a_video_with_no_link_is_refused(tmp_path):
    run, sink = _run(tmp_path), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, "video", "Your video is ready.", runner=sink)
    assert e.value.code == "APPROVAL_MEDIA_MISSING"


@pytest.mark.parametrize("text", [
    "Please look at /Us" "ers/someone/run/storyboard/001.png and tell me if you like it",
    "Your song is in the SONG-CHOICES folder",
    "Open the Command Center and approve it there",
    "Go to the studio page to approve",
    "see ~/Downloads/song.mp3",
])
def test_an_ask_that_points_to_a_path_or_page_is_refused_even_with_media(tmp_path, text):
    run, sink = _run(tmp_path), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, "image", text, media=[_file(tmp_path, "a.png")], runner=sink)
    assert e.value.code == "APPROVAL_MEDIA_IS_PATH_OR_PAGE" and sink.argv == []


@pytest.mark.parametrize("url", ["/Us" "ers/me/final.mp4", "file:///tmp/final.mp4",
                                 "http://insecure.example.com/v.mp4",
                                 "https://command-center.example.com/video/1"])
def test_a_video_link_that_is_a_path_or_page_is_refused(tmp_path, url):
    run, sink = _run(tmp_path), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, "video", "Your video is ready.", video_url=url, runner=sink)
    assert e.value.code == "APPROVAL_MEDIA_IS_PATH_OR_PAGE" and sink.argv == []


def test_no_origin_and_no_target_is_loud(tmp_path):
    run, sink = _run(tmp_path, channel=None), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, "image", "Like it?", media=[_file(tmp_path, "a.png")],
                                 runner=sink)
    assert e.value.code == "NO_CHAT_TARGET" and sink.argv == []


def test_a_bare_target_with_no_origin_is_never_guessed_as_telegram(tmp_path):
    run, sink = _run(tmp_path, channel=None), Sink()
    with pytest.raises(AS.ApprovalSendError) as e:
        AS.send_approval_request(run, "image", "Like it?", media=[_file(tmp_path, "a.png")],
                                 target="555", runner=sink, mirror=False)
    assert e.value.code == "NO_CHAT_TARGET" and sink.argv == []
    # a channel the caller NAMES on purpose is honoured, never defaulted
    out = AS.send_approval_request(run, "image", "Like it?", media=[_file(tmp_path, "a.png")],
                                   target="555", channel="whatsapp", runner=sink, mirror=False)
    assert _val(sink.argv[0], "--channel") == "whatsapp" and out["legacy_channel_default"] is False


def test_the_studio_mirror_never_blocks_the_chat_send(tmp_path, monkeypatch):
    run, sink = _run(tmp_path), Sink()
    from choice_card.intake_card import channel_send as CS

    def boom(*a, **k):
        raise RuntimeError("studio is down")
    monkeypatch.setattr(CS, "studio_order", lambda r: {"order_id": "o", "base_url": "https://x"})
    monkeypatch.setattr(CS, "studio_send", boom)
    out = AS.send_approval_request(run, "image", "Like it?", media=[_file(tmp_path, "a.png")],
                                   runner=sink)
    assert len(sink.argv) == 1 and out["studio_mirror"].startswith("failed")


def test_text_parts_follow_the_same_channel(tmp_path):
    run, sink = _run(tmp_path, "whatsapp"), Sink()
    AS.send_text_part(run, "Part two of your script.", runner=sink)
    assert _val(sink.argv[0], "--channel") == "whatsapp"


def test_an_unknown_kind_is_refused(tmp_path):
    run = _run(tmp_path)
    with pytest.raises(AS.ApprovalSendError):
        AS.send_approval_request(run, "mystery", "hi", media=[_file(tmp_path, "a.png")],
                                 runner=Sink())


def test_the_intake_card_sender_no_longer_defaults_to_telegram_for_approvals(capsys):
    from choice_card.intake_card import intake_card as IC
    with pytest.raises(ValueError) as e:
        IC.openclaw_send_argv("123", "Do you like it?", strict=True)
    assert "NO_CHAT_TARGET" in str(e.value)
    # a named channel is always honoured
    argv = IC.openclaw_send_argv("123", "hi", channel="whatsapp", strict=True)
    assert argv[argv.index("--channel") + 1] == "whatsapp"
    # the legacy bare-id caller (the intake card itself) is no longer silent
    IC.openclaw_send_argv("123", "hi")
    assert "WARNING" in capsys.readouterr().err


def test_scrub_paths_removes_every_local_path_from_card_text():
    text = "Shot 1\nPicture: /var/folders/x/T/run/storyboard/s1.png\nMore: ~/Downloads/a.png"
    out = AS.scrub_paths(text)
    assert "/var/" not in out and "~/" not in out and "attached to this message" in out

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
