"""U2: the script approval goes to the client's chat first, with the script
attached; the studio page is an optional mirror that can fail without hiding
the chat copy."""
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
    run = run_dir(story(), None)
    with open(os.path.join(run, "control", "studio-order.json"), "w") as f:
        json.dump({"order_id": "o-1"}, f)
    return run


def test_studio_publish_returning_none_still_sends_the_chat_copy(monkeypatch):
    run = _studio_run()
    calls = ATS.install_fake(monkeypatch)
    chat = []
    env = stage.run_stage(run, chat.append, studio_publish=lambda r, m: None)
    assert env["outcome"] == "waiting" and env["reason"] == "script-sent"
    assert calls or chat, "the client got the script in the chat"
    assert SA.record_for(run).get("sent") is True
    assert os.path.isfile(os.path.join(run, "control", "studio-mirror-error.json"))


def test_studio_publish_raising_still_sends_the_chat_copy(monkeypatch):
    run = _studio_run()
    calls = ATS.install_fake(monkeypatch)
    chat = []

    def boom(r, m):
        raise RuntimeError("studio is down")
    env = stage.run_stage(run, chat.append, studio_publish=boom)
    assert env["reason"] == "script-sent" and (calls or chat)
    assert SA.record_for(run).get("sent") is True


def test_no_studio_sink_wired_never_blocks_the_chat(monkeypatch):
    run = _studio_run()
    calls = ATS.install_fake(monkeypatch)
    chat = []
    env = stage.run_stage(run, chat.append)           # no studio_publish at all
    assert env["reason"] == "script-sent" and (calls or chat)


def test_a_failed_chat_send_leaves_the_script_unsent(monkeypatch):
    run = run_dir(story(), None)                      # a plain chat run

    def dead(text):
        raise RuntimeError("chat is down")
    with pytest.raises(RuntimeError):
        stage.run_stage(run, dead, studio_publish=lambda r, m: {"ok": 1})
    rec = SA.record_for(run)
    assert not (rec or {}).get("sent")


def test_the_script_rides_in_the_chat_as_an_attached_file(monkeypatch):
    run = run_dir(story(), None)
    calls = ATS.install_fake(monkeypatch)
    chat = []
    env = stage.run_stage(run, chat.append, media_sender=lambda r, k, t, m: calls.append(
        {"run_dir": r, "kind": k, "text": t, "media": list(m)}))
    assert env["reason"] == "script-sent"
    assert len(calls) == 1 and calls[0]["kind"] == "script"
    media = calls[0]["media"]
    assert len(media) == 1 and os.path.isfile(media[0])
    assert "One closed door." in open(media[0], encoding="utf-8").read()
    assert run not in calls[0]["text"]
    assert chat == []                                  # one message, with the file


def test_script_media_refuses_an_empty_ask():
    import approval_ask as AA
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask("r", "script", "Here is your script", [])
    assert e.value.code == "APPROVAL_MEDIA_MISSING"
