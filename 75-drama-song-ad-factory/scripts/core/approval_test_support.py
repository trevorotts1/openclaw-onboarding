"""Test support for the U2 approval senders: a stand-in for
``approval_send.send_approval_request`` (the channel-resolving sender) that
records every ask. It lets the senders be tested without a chat channel and
without depending on the sender's own implementation.
"""
import sys
import types


def install_fake(monkeypatch, result=None, raises=None):
    """Put a fake ``approval_send`` module in sys.modules. Returns the list of
    recorded asks: dicts with run_dir, kind, text, media, extra."""
    calls = []

    def send_approval_request(run_dir, kind, text, media=(), **extra):
        if raises is not None:
            raise raises
        calls.append({"run_dir": run_dir, "kind": kind, "text": text,
                      "media": list(media), "extra": extra})
        return dict(result or {"sent": True})

    mod = types.ModuleType("approval_send")
    mod.send_approval_request = send_approval_request
    monkeypatch.setitem(sys.modules, "approval_send", mod)
    return calls
