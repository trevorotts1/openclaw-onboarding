#!/usr/bin/env python3
"""client_acceptance: the client's own chat words, recorded for the run.

A waiver for a client's own run is the client's recorded chat acceptance. It
only counts when it is tied to a REAL message from the run's origin chat:

  1. ``record_client_message`` appends the client's words to
     ``control/client-messages.jsonl`` and refuses when the sender is not the
     run's recorded origin chat (an operator, a studio order or another chat
     is never the client).
  2. ``check_client_acceptance`` accepts a receipt only when it names the
     origin chat as ``who`` and its ``client_reply`` is, word for word (case and punctuation aside), one of the
     recorded messages from that same chat, and the reply is a plain yes
     (never a question).

Trevor-signed receipts keep working through ``never_again.check_waiver``;
this module only adds the client's own path. Stdlib only.

CLI:  client_acceptance.py record --run-dir RUN --text "yes, keep it" [--who ID]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

LOG = os.path.join("control", "client-messages.jsonl")
NO_ORIGIN = "CLIENT_CHAT_NOT_RECORDED"
NOT_FROM_CLIENT = "MESSAGE_NOT_FROM_CLIENT_CHAT"

_YES = frozenset(
    "yes yep yeah yup ok okay sure fine good great perfect love like approve "
    "approved accept accepted keep kept go ahead it that is its thats all "
    "right looks look sounds works work totally absolutely definitely please "
    "i im and the this one are those them".split())


class AcceptanceError(Exception):
    def __init__(self, code, detail):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _sha(text):
    words = re.sub(r"[^a-z0-9]+", " ", _norm(text).lower()).strip()    # case and punctuation aside
    return hashlib.sha256(words.encode("utf-8")).hexdigest()


def _origin(run_dir):
    import approval_send as _AS                         # noqa: PLC0415
    return _AS.origin_id(str(run_dir))


def log_path(run_dir):
    return os.path.join(str(run_dir), LOG)


def messages(run_dir):
    out = []
    try:
        with open(log_path(run_dir), encoding="utf-8") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        pass
    return out


def record_client_message(run_dir, text, who=None, channel=None, message_id=None):
    """Record one message the client sent in the run's own chat. Refuses when no
    client chat is recorded for the run or ``who`` is not that chat."""
    origin = _origin(run_dir)
    if not origin:
        raise AcceptanceError(NO_ORIGIN, "no client chat is recorded for this run, so "
                              "no message can be kept as the client's")
    who = str(who or "").strip() or origin
    if who != origin:
        raise AcceptanceError(NOT_FROM_CLIENT, "that message did not come from the "
                              "client's chat for this run")
    if not _norm(text):
        raise AcceptanceError(NOT_FROM_CLIENT, "an empty message is not the client's word")
    entry = {"who": who, "channel": str(channel or ""), "message_id": str(message_id or ""),
             "text": _norm(text)[:500], "sha256": _sha(text),
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    p = log_path(run_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def _plain_yes(text):
    t = _norm(text)
    if not t or "?" in t:
        return False
    words = re.sub(r"[^a-z ]+", " ", t.lower().replace("'", " ")).split()
    return bool(words) and len(words) <= 12 and all(w in _YES for w in words) \
        and any(w in _YES - {"i", "im", "and", "the", "this", "one", "that", "it", "is",
                              "its", "thats", "are", "those", "them", "all", "please"}
                for w in words)


def check_client_acceptance(run_dir, receipt):
    """None when ``receipt`` is the client's own recorded acceptance for this
    run; else a refusal dict (same shape as ``never_again.check_waiver``)."""
    def no(detail):
        return {"ok": False, "code": "WAIVER_MISSING", "detail": detail}
    if not run_dir:
        return no("a client acceptance is checked against a run")
    if not (isinstance(receipt, dict)
            and str(receipt.get("accepted_by") or "").lower() == "client"):
        return no("not a client acceptance")
    reply = _norm(receipt.get("client_reply") or receipt.get("reply_text"))
    origin = _origin(run_dir)
    if not (reply and origin):
        return no("the acceptance has no client words, or the run has no client chat")
    if str(receipt.get("who") or "").strip() != origin:
        return no("the acceptance is not from this run's client chat")
    if not _plain_yes(reply):
        return no("the client's words are not a plain yes")
    want = _sha(reply)
    for m in messages(run_dir):
        if m.get("who") == origin and m.get("sha256") == want:
            return None
    return no("the client's words are not among the messages recorded from their chat")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--run-dir", required=True)
    r.add_argument("--text", required=True)
    r.add_argument("--who", default=None)
    r.add_argument("--channel", default=None)
    r.add_argument("--message-id", default=None)
    a = ap.parse_args(argv)
    try:
        e = record_client_message(a.run_dir, a.text, a.who, a.channel, a.message_id)
    except AcceptanceError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "detail": exc.detail}))
        return 2
    print(json.dumps({"ok": True, "recorded": e["sha256"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
