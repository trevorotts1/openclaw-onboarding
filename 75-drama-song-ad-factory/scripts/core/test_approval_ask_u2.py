"""U2: the one door every approval ask goes through. An ask with nothing
attached, a path-only ask, a studio-page pointer and a local-file video are
all refused BEFORE anything is sent. The tests drive the real approval_send;
only the chat transport is replaced."""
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
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import approval_ask as AA                                 # noqa: E402
import approval_test_support as ATS                       # noqa: E402

KINDS_WITH_FILES = ("image", "storyboard", "character", "song", "audio",
                    "document", "script", "recap")
EXT = {"image": "a.png", "storyboard": "a.png", "character": "a.png"}


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture()
def run(tmp_path):
    return ATS.make_run(tmp_path, "whatsapp", "c-5")


def _file(tmp_path, kind):
    p = tmp_path / EXT.get(kind, "item.mp3")
    p.write_bytes(b"x")
    return str(p)


@pytest.mark.parametrize("kind", KINDS_WITH_FILES + ("video",))
def test_every_kind_refuses_an_empty_media_ask(kind, run, monkeypatch):
    sent = ATS.capture(monkeypatch)
    for media in ([], None, (), [""]):
        with pytest.raises(AA.ApprovalAskRefused) as e:
            AA.send_ask(run, kind, "Please approve this", media)
        assert e.value.code == "APPROVAL_MEDIA_MISSING"
    assert sent == []


@pytest.mark.parametrize("kind", KINDS_WITH_FILES)
def test_path_only_ask_is_refused(kind, run, monkeypatch):
    sent = ATS.capture(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask(run, kind, "It is saved at /Us" "ers/me/run/item.png", [])
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask(run, kind, "Approve", ["/Us" "ers/me/run/does-not-exist.png"])
    assert sent == []


@pytest.mark.parametrize("kind", KINDS_WITH_FILES)
def test_an_ask_with_its_file_goes_to_the_clients_channel_with_the_file(kind, run, tmp_path, monkeypatch):
    sent = ATS.capture(monkeypatch)
    f = _file(tmp_path, kind)
    res = AA.send_ask(run, kind, "Here it is (attached).", [f])
    assert res["sent"] is True
    assert len(sent) == 1
    assert ATS.val(sent[0], "--channel") == "whatsapp" and ATS.val(sent[0], "--target") == "c-5"
    assert len(ATS.media(sent[0])) == 1


def test_a_text_that_shows_a_path_is_refused_even_with_the_file(run, tmp_path, monkeypatch):
    ATS.capture(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask(run, "image", "See /Us" "ers/me/run/item.png", [_file(tmp_path, "image")])
    assert e.value.code == "APPROVAL_POINTS_ELSEWHERE"


@pytest.mark.parametrize("pointer", [
    "Approve it on the studio page.", "Open the Command Center to approve.",
    "The songs are in the SONG-CHOICES folder.", "It is in your delivery folder."])
def test_an_ask_that_points_elsewhere_is_refused(pointer, run, tmp_path, monkeypatch):
    sent = ATS.capture(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask(run, "song", pointer, [_file(tmp_path, "song")])
    assert e.value.code == "APPROVAL_POINTS_ELSEWHERE"
    assert sent == []


def test_a_video_is_a_tap_to_watch_link_never_a_path_or_a_file(run, tmp_path, monkeypatch):
    sent = ATS.capture(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask(run, "video", "Watch it", [_file(tmp_path, "video")])
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask(run, "video", "Watch it", ["/Us" "ers/me/run/final.mp4"])
    assert sent == []
    link = "https://media.example.com/v.mp4"
    res = AA.send_ask(run, "video", "Your video is ready.", [link])
    assert res["sent"] is True
    assert link in ATS.text(sent[0]) and ATS.media(sent[0]) == []


def test_the_run_origin_decides_the_channel_a_passed_channel_never_overrides_it(run, tmp_path, monkeypatch):
    sent = ATS.capture(monkeypatch)
    AA.send_ask(run, "image", "Look", [_file(tmp_path, "image")], target="other", channel="telegram")
    assert ATS.val(sent[0], "--channel") == "whatsapp" and ATS.val(sent[0], "--target") == "c-5"


def test_a_run_with_no_chat_is_refused_with_the_senders_own_code(tmp_path, monkeypatch):
    run = ATS.make_run(tmp_path, channel="")
    sent = ATS.capture(monkeypatch)
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask(run, "image", "Look", [_file(tmp_path, "image")])
    assert e.value.code == "NO_CHAT_TARGET" and sent == []


def test_a_missing_sender_is_a_loud_refusal_not_a_silent_skip(run, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "approval_send", None)   # import fails
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask(run, "image", "Look", [_file(tmp_path, "image")])
    assert e.value.code == "APPROVAL_SENDER_MISSING"


def test_a_failed_chat_transport_is_not_reported_as_sent(run, tmp_path, monkeypatch):
    ATS.capture(monkeypatch, fail=RuntimeError("chat is down"))
    with pytest.raises(RuntimeError):
        AA.send_ask(run, "image", "Look", [_file(tmp_path, "image")])

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
