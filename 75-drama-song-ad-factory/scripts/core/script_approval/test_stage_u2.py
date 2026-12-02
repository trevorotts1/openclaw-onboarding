"""U2: the script approval goes to the client's chat first, with the script
attached; the studio page is an optional mirror that can fail without hiding
the chat copy."""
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

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for _p in (HERE, CORE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import approval_test_support as ATS                       # noqa: E402
from script_approval import script_approval as SA         # noqa: E402
from script_approval import stage                         # noqa: E402
from test_stage_purpose import BEATS, run_dir, story      # noqa: E402


def _studio_run():
    run = ATS.set_origin(run_dir(story(), None))
    with open(os.path.join(run, "control", "studio-order.json"), "w") as f:
        json.dump({"order_id": "o-1"}, f)
    return run


def test_studio_publish_returning_none_still_sends_the_chat_copy(monkeypatch):
    run = _studio_run()
    calls = ATS.capture(monkeypatch)
    chat = []
    env = stage.run_stage(run, chat.append, studio_publish=lambda r, m: None)
    assert env["outcome"] == "waiting" and env["reason"] == "script-sent"
    assert len(calls) == 1 and ATS.media(calls[0]), "the script file rode in the chat"
    assert SA.record_for(run).get("sent") is True
    assert os.path.isfile(os.path.join(run, "control", "studio-mirror-error.json"))


def test_studio_publish_raising_still_sends_the_chat_copy(monkeypatch):
    run = _studio_run()
    calls = ATS.capture(monkeypatch)
    chat = []

    def boom(r, m):
        raise RuntimeError("studio is down")
    env = stage.run_stage(run, chat.append, studio_publish=boom)
    assert env["reason"] == "script-sent" and len(calls) == 1 and ATS.media(calls[0])
    assert SA.record_for(run).get("sent") is True


def test_no_studio_sink_wired_never_blocks_the_chat(monkeypatch):
    run = _studio_run()
    calls = ATS.capture(monkeypatch)
    chat = []
    env = stage.run_stage(run, chat.append)           # no studio_publish at all
    assert env["reason"] == "script-sent" and len(calls) == 1 and ATS.media(calls[0])


def test_a_failed_chat_send_with_the_file_leaves_the_script_unsent(monkeypatch):
    run = ATS.set_origin(run_dir(story(), None))
    ATS.capture(monkeypatch, fail=RuntimeError("chat is down"))
    with pytest.raises(RuntimeError):
        stage.run_stage(run, lambda t: None, studio_publish=lambda r, m: {"ok": 1})
    assert not (SA.record_for(run) or {}).get("sent")


def test_a_failed_chat_send_leaves_the_script_unsent(monkeypatch):
    run = run_dir(story(), None)                      # a plain chat run

    def dead(text):
        raise RuntimeError("chat is down")
    with pytest.raises(RuntimeError):
        stage.run_stage(run, dead, studio_publish=lambda r, m: {"ok": 1})
    rec = SA.record_for(run)
    assert not (rec or {}).get("sent")


def test_the_script_rides_in_the_chat_as_an_attached_file_on_the_clients_channel(monkeypatch):
    run = ATS.set_origin(run_dir(story(), None), channel="whatsapp", conv="c-77")
    calls = ATS.capture(monkeypatch)
    chat = []
    env = stage.run_stage(run, chat.append)           # a plain text sink, no media_sender
    assert env["reason"] == "script-sent"
    assert len(calls) == 1
    argv = calls[0]
    assert ATS.val(argv, "--channel") == "whatsapp" and ATS.val(argv, "--target") == "c-77"
    files = ATS.media(argv)
    assert len(files) == 1 and os.path.isfile(files[0])
    with open(files[0], "rb") as fh:
        blob = fh.read()
    # a real script PDF (U1 builds one) or, on a tree without it, the text file
    assert blob.startswith(b"%PDF-") or b"One closed door." in blob
    assert run not in ATS.text(argv)
    assert chat == []                                  # one message, with the file


def test_an_approval_aware_deliverer_is_not_sent_to_twice(monkeypatch):
    """The factory's deliverer already uses the approval sender; the stage
    hands it the text and does not also send a second copy."""
    run = ATS.set_origin(run_dir(story(), None))
    calls = ATS.capture(monkeypatch)
    got = []

    def deliver(text):
        got.append(text)
    deliver.no_chat_target = False
    stage.run_stage(run, deliver)
    assert got and calls == []


def test_script_media_refuses_an_empty_ask():
    import approval_ask as AA
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask("r", "script", "Here is your script", [])
    assert e.value.code == "APPROVAL_MEDIA_MISSING"

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
