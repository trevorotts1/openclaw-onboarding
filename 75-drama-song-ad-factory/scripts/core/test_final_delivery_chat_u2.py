"""U2: the finished video link goes into the client chat after it is verified,
and the run is marked delivered only after that message went out."""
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
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import approval_test_support as ATS                       # noqa: E402
import final_delivery_chat as FD                          # noqa: E402

URL = "https://media.example.com/final/video.mp4"
GOOD = {"url": URL, "source": "ghl", "verified_http": 200, "sha256": "ab" * 32}
SKILL = os.path.dirname(os.path.dirname(HERE))
VLD = os.path.join(SKILL, "mini-app", "video-link-delivery", "video_link_delivery.py")


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def test_the_chat_message_carries_the_verified_url_on_the_clients_channel(tmp_path, monkeypatch):
    run = ATS.make_run(tmp_path, "whatsapp", "c-1")
    sent = ATS.capture(monkeypatch)
    out = FD.send_final_video(run, {"delivery": GOOD})
    assert out["delivered"] is True and len(sent) == 1
    argv = sent[0]
    assert ATS.val(argv, "--channel") == "whatsapp" and ATS.val(argv, "--target") == "c-1"
    assert URL in ATS.text(argv)                          # the verified URL is in the argv ...
    assert ATS.text(argv).startswith("Your video is done! Tap here to watch it: " + URL)
    assert ATS.media(argv) == []                          # ... as a link, never as a file
    rec = json.load(open(os.path.join(run, FD.DELIVERED_FILE)))
    assert rec["url"] == URL and rec["delivered"] is True


def test_an_unverified_link_is_never_sent_or_marked_delivered(tmp_path, monkeypatch):
    run = ATS.make_run(tmp_path)
    sent = ATS.capture(monkeypatch)
    for bad in ({"url": URL, "verified_http": 0, "sha256": "ab"},
                {"url": URL, "verified_http": 200, "sha256": ""},
                {"url": "http://media.example.com/v.mp4", "verified_http": 200, "sha256": "ab"},
                {"url": "/Us" "ers/me/run/final.mp4", "verified_http": 200, "sha256": "ab"},
                {}):
        with pytest.raises(FD.FinalDeliveryRefused) as e:
            FD.send_final_video(run, bad)
        assert e.value.code == "FINAL_LINK_NOT_VERIFIED"
    assert sent == []
    assert not os.path.exists(os.path.join(run, FD.DELIVERED_FILE))


def test_a_failed_chat_send_is_not_marked_delivered(tmp_path, monkeypatch):
    run = ATS.make_run(tmp_path)
    ATS.capture(monkeypatch, fail=RuntimeError("chat down"))
    with pytest.raises(RuntimeError):
        FD.send_final_video(run, {"delivery": GOOD})
    assert not os.path.exists(os.path.join(run, FD.DELIVERED_FILE))


def test_a_sender_that_says_not_sent_is_not_marked_delivered(tmp_path):
    run = str(tmp_path)
    with pytest.raises(FD.FinalDeliveryRefused) as e:
        FD.send_final_video(run, {"delivery": GOOD},
                            sender=lambda *a, **k: {"sent": False})
    assert e.value.code == "FINAL_SEND_FAILED"
    assert not os.path.exists(os.path.join(run, FD.DELIVERED_FILE))


def test_a_run_with_no_chat_is_refused_loudly_and_not_marked_delivered(tmp_path, monkeypatch):
    run = ATS.make_run(tmp_path, channel="")
    sent = ATS.capture(monkeypatch)
    with pytest.raises(Exception) as e:
        FD.send_final_video(run, {"delivery": GOOD})
    assert getattr(e.value, "code", "") == "NO_CHAT_TARGET"
    assert sent == []
    assert not os.path.exists(os.path.join(run, FD.DELIVERED_FILE))


def test_cli_exit_codes(tmp_path, monkeypatch):
    run = ATS.make_run(tmp_path)
    ATS.capture(monkeypatch)
    rec = tmp_path / "rec.json"
    rec.write_text(json.dumps({"delivery": GOOD}))
    assert FD.main(["send", "--run-dir", run, "--record", str(rec)]) == 0
    rec.write_text(json.dumps({"delivery": dict(GOOD, verified_http=404)}))
    assert FD.main(["send", "--run-dir", run, "--record", str(rec)]) == 4


def test_the_delivery_step_itself_sends_the_verified_link_into_the_chat(tmp_path, monkeypatch):
    """video_link_delivery deliver --run-dir: the pipeline step that verifies the
    link is the step that puts it in the chat (A8), and it marks nothing
    delivered when the chat send fails."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("vld_u2", VLD)
    vld = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vld)
    run = ATS.make_run(tmp_path, "slack", "C-9")
    sent = ATS.capture(monkeypatch)
    record = {"url": URL, "source": "ghl", "ownership": "client-ghl", "fallback": False,
              "verified_http": 200, "bytes": 5, "sha256": "ab" * 32}
    monkeypatch.setattr(vld, "choose_deliverable", lambda request, timeout=30, **k: dict(record))
    req = tmp_path / "req.json"
    req.write_text("{}")
    out_path = tmp_path / "delivered.json"
    rc = vld.main(["deliver", "--request", str(req), "--out", str(out_path), "--run-dir", run])
    assert rc == 0 and len(sent) == 1 and URL in ATS.text(sent[0])
    assert ATS.val(sent[0], "--channel") == "slack"
    assert os.path.isfile(os.path.join(run, FD.DELIVERED_FILE)) and out_path.exists()
    # a dead chat: not delivered, no record written
    os.remove(os.path.join(run, FD.DELIVERED_FILE))
    out_path.unlink()
    ATS.capture(monkeypatch, fail=RuntimeError("chat down"))
    rc = vld.main(["deliver", "--request", str(req), "--out", str(out_path), "--run-dir", run])
    assert rc != 0
    assert not os.path.exists(os.path.join(run, FD.DELIVERED_FILE)) and not out_path.exists()

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
