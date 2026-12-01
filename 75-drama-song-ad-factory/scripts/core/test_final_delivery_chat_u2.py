"""U2: the finished video link goes into the client chat after it is verified,
and the run is marked delivered only after that message went out."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import approval_test_support as ATS                       # noqa: E402
import final_delivery_chat as FD                          # noqa: E402

URL = "https://media.example.com/final/video.mp4"
GOOD = {"url": URL, "source": "ghl", "verified_http": 200, "sha256": "ab" * 32}


def test_the_chat_message_carries_the_verified_url(tmp_path, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    out = FD.send_final_video(str(tmp_path), {"delivery": GOOD}, target="c-1", channel="telegram")
    assert out["delivered"] is True
    assert len(calls) == 1 and calls[0]["kind"] == "video"
    assert calls[0]["media"] == [URL]
    assert calls[0]["text"] == "Your video is done! Tap here to watch it: %s" % URL
    rec = json.load(open(os.path.join(str(tmp_path), FD.DELIVERED_FILE)))
    assert rec["url"] == URL and rec["delivered"] is True


def test_an_unverified_link_is_never_sent_or_marked_delivered(tmp_path, monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    for bad in ({"url": URL, "verified_http": 0, "sha256": "ab"},
                {"url": URL, "verified_http": 200, "sha256": ""},
                {"url": "http://media.example.com/v.mp4", "verified_http": 200, "sha256": "ab"},
                {"url": "/Users/me/run/final.mp4", "verified_http": 200, "sha256": "ab"},
                {}):
        with pytest.raises(FD.FinalDeliveryRefused) as e:
            FD.send_final_video(str(tmp_path), bad)
        assert e.value.code == "FINAL_LINK_NOT_VERIFIED"
    assert calls == []
    assert not os.path.exists(os.path.join(str(tmp_path), FD.DELIVERED_FILE))


def test_a_failed_chat_send_is_not_marked_delivered(tmp_path, monkeypatch):
    ATS.install_fake(monkeypatch, raises=RuntimeError("chat down"))
    with pytest.raises(RuntimeError):
        FD.send_final_video(str(tmp_path), GOOD)
    assert not os.path.exists(os.path.join(str(tmp_path), FD.DELIVERED_FILE))


def test_cli_exit_codes(tmp_path, monkeypatch, capsys):
    ATS.install_fake(monkeypatch)
    rec = tmp_path / "rec.json"
    rec.write_text(json.dumps({"delivery": GOOD}))
    assert FD.main(["send", "--run-dir", str(tmp_path), "--record", str(rec)]) == 0
    rec.write_text(json.dumps({"delivery": dict(GOOD, verified_http=404)}))
    assert FD.main(["send", "--run-dir", str(tmp_path), "--record", str(rec)]) == 4
