"""Test support for the U2 approval senders. The tests drive the REAL
``approval_send`` (U1's one approval sender); only the chat transport is
replaced, so a test sees the exact argv that would go to the client's chat.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def set_origin(run_dir, channel="telegram", conv="900100200", account="acct1"):
    from choice_card.intake_card import delivery_outbox as DO   # noqa: PLC0415
    os.makedirs(str(run_dir), exist_ok=True)
    DO.save_origin(str(run_dir), DO.origin_record(
        channel=channel, conversation_id=conv, account_id=account))
    return str(run_dir)


def make_run(tmp_path, channel="telegram", conv="900100200", name="run"):
    """A run folder with a recorded client chat (or none when channel is '')."""
    run = str(tmp_path / name)
    os.makedirs(run, exist_ok=True)
    if channel:
        set_origin(run, channel, conv)
    return run


def capture(monkeypatch, fail=None):
    """Replace the chat transport. Returns the list of argv lists sent."""
    from choice_card.intake_card import channel_send as CS   # noqa: PLC0415
    sent = []

    def fake(argv):
        if fail is not None:
            raise fail
        sent.append(list(argv))
        return {"ok": True}
    monkeypatch.setattr(CS, "_run_send", fake)
    return sent


def val(argv, flag):
    return argv[argv.index(flag) + 1]


def media(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--media"]


def text(argv):
    return val(argv, "--message") if "--message" in argv else ""
