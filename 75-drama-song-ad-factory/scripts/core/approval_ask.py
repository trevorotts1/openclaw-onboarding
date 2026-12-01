#!/usr/bin/env python3
"""approval_ask: the one door every U2 approval sender goes through.

Trevor's rule (MEDIA IN THE CHAT): whenever Skill 75 asks a client to approve
anything, the thing being approved goes in the SAME chat message, in the
client's own channel: images as images, videos as a tap-to-watch link, audio
and documents as attached files. An ask with nothing attached, or one that
points to the Command Center, the studio page or a file path, is a defect.

This module checks the ask (``check_ask``) and then hands it to
``approval_send.send_approval_request`` (the channel-resolving sender). It
refuses BEFORE anything is sent, so a defective ask never reaches a client.
Stdlib only.
"""
from __future__ import annotations

import inspect
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

MEDIA_MISSING = "APPROVAL_MEDIA_MISSING"
POINTS_ELSEWHERE = "APPROVAL_POINTS_ELSEWHERE"
SENDER_MISSING = "APPROVAL_SENDER_MISSING"

#: Kinds that must always carry the item. Videos carry a link, the rest a file.
KINDS = ("image", "storyboard", "character", "song", "audio", "video",
         "document", "script", "recap")
LINK_KINDS = ("video",)

_URL = re.compile(r"^https?://\S+$", re.I)
_PATHISH = re.compile(r"(?:^|[\s(\"'])(?:/(?:Users|home|private|tmp|var|opt)/|~/|[A-Za-z]:\\)\S+")
_ELSEWHERE = re.compile(
    r"command center|studio page|studio link|open the studio|on the studio|"
    r"personal studio|SONG-CHOICES|FOR-LISTENING|delivery folder", re.I)


class ApprovalAskRefused(Exception):
    def __init__(self, code, detail):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


def _media_list(media):
    if media is None:
        return []
    if isinstance(media, (str, bytes, os.PathLike)):
        media = [media]
    return [os.fspath(m) if not isinstance(m, str) else m for m in media if m]


def check_ask(kind, text, media):
    """Raise ApprovalAskRefused unless this ask carries what it asks about.
    Returns the cleaned media list."""
    kind = str(kind or "").strip().lower()
    if kind not in KINDS:
        raise ApprovalAskRefused(MEDIA_MISSING, "unknown approval kind %r" % kind)
    items = _media_list(media)
    if not items:
        raise ApprovalAskRefused(
            MEDIA_MISSING, "%s approval asked with nothing attached" % kind)
    if kind in LINK_KINDS:
        bad = [m for m in items if not _URL.match(m)]
        if bad:
            raise ApprovalAskRefused(
                MEDIA_MISSING, "a video goes to the client as a tap-to-watch "
                "link; a local file path is not one")
    else:
        gone = [m for m in items if not os.path.isfile(m)]
        if gone:
            raise ApprovalAskRefused(
                MEDIA_MISSING, "%s approval names a file that does not exist" % kind)
    body = str(text or "")
    if _ELSEWHERE.search(body):
        raise ApprovalAskRefused(
            POINTS_ELSEWHERE, "the approval ask points to another place; it must "
            "carry the item in the chat")
    if kind not in LINK_KINDS and _PATHISH.search(body):
        raise ApprovalAskRefused(
            POINTS_ELSEWHERE, "the approval text shows a file path; attach the file")
    return items


def _sender():
    try:
        import approval_send as _AS          # noqa: PLC0415
    except ImportError as e:
        raise ApprovalAskRefused(SENDER_MISSING, "approval_send is not importable: %s" % e)
    return _AS.send_approval_request


def send_ask(run_dir, kind, text, media, target=None, channel=None, sender=None):
    """Check, then send one approval ask into the client's own chat channel.
    Returns the sender's result (a dict with ``sent``)."""
    items = check_ask(kind, text, media)
    fn = sender or _sender()
    kw = {"target": target, "channel": channel}
    try:
        accepted = set(inspect.signature(fn).parameters)
        has_var = any(p.kind is p.VAR_KEYWORD
                      for p in inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        accepted, has_var = set(), False
    extra = {k: v for k, v in kw.items() if v and (has_var or k in accepted)}
    return fn(run_dir, kind, text, items, **extra)
