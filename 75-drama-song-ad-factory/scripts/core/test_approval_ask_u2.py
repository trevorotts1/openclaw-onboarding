"""U2: the one door every approval ask goes through. An ask with nothing
attached, a path-only ask, a studio-page pointer and a local-file video are
all refused BEFORE anything is sent."""
import os
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import approval_ask as AA                                 # noqa: E402
import approval_test_support as ATS                       # noqa: E402

KINDS_WITH_FILES = ("image", "storyboard", "character", "song", "audio",
                    "document", "script", "recap")


@pytest.fixture()
def afile(tmp_path):
    p = tmp_path / "item.bin"
    p.write_bytes(b"x")
    return str(p)


@pytest.mark.parametrize("kind", KINDS_WITH_FILES + ("video",))
def test_every_kind_refuses_an_empty_media_ask(kind, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    for media in ([], None, (), [""]):
        with pytest.raises(AA.ApprovalAskRefused) as e:
            AA.send_ask("run", kind, "Please approve this", media)
        assert e.value.code == "APPROVAL_MEDIA_MISSING"
    assert calls == []


@pytest.mark.parametrize("kind", KINDS_WITH_FILES)
def test_path_only_ask_is_refused(kind, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask("run", kind, "It is saved at /Users/me/run/item.png", [])
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask("run", kind, "Approve", ["/Users/me/run/does-not-exist.png"])
    assert calls == []


def test_a_file_ask_with_the_file_is_sent(afile, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    for kind in KINDS_WITH_FILES:
        AA.send_ask("run", kind, "Here it is (attached).", [afile])
    assert len(calls) == len(KINDS_WITH_FILES)
    assert all(c["media"] == [afile] for c in calls)


def test_a_text_that_shows_a_path_is_refused_even_with_the_file(afile, monkeypatch):
    ATS.install_fake(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask("run", "image", "See /Users/me/run/item.png", [afile])
    assert e.value.code == "APPROVAL_POINTS_ELSEWHERE"


@pytest.mark.parametrize("pointer", [
    "Approve it on the studio page.", "Open the Command Center to approve.",
    "The songs are in the SONG-CHOICES folder.", "It is in your delivery folder."])
def test_an_ask_that_points_elsewhere_is_refused(pointer, afile, monkeypatch):
    ATS.install_fake(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask("run", "song", pointer, [afile])
    assert e.value.code == "APPROVAL_POINTS_ELSEWHERE"


def test_a_video_is_a_tap_to_watch_link_never_a_path(afile, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask("run", "video", "Watch it", [afile])
    AA.send_ask("run", "video", "Watch it: https://media.example.com/v.mp4",
                ["https://media.example.com/v.mp4"])
    assert calls[0]["media"] == ["https://media.example.com/v.mp4"]


def test_target_and_channel_ride_along_when_the_sender_takes_them(afile, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    AA.send_ask("run", "image", "Look", [afile], target="chat-1", channel="whatsapp")
    assert calls[0]["extra"] == {"target": "chat-1", "channel": "whatsapp"}


def test_a_missing_sender_is_a_loud_refusal_not_a_silent_skip(afile, monkeypatch):
    monkeypatch.setitem(sys.modules, "approval_send", None)   # import fails
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask("run", "image", "Look", [afile])
    assert e.value.code == "APPROVAL_SENDER_MISSING"
