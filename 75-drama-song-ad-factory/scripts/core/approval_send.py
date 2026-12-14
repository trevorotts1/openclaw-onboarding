#!/usr/bin/env python3
"""approval_send: the ONE sender for every approval ask to a client.

Trevor's rule (owner of the product): whenever Skill 75 asks a client to
approve anything, the thing being approved goes in the SAME chat message, in
whatever channel the client talks to the agent (Telegram, WhatsApp, Slack,
iMessage, the OpenClaw app ...):

  * IMAGES are attached to the chat as images (never only a link or a path).
  * VIDEOS are sent as a link the client can tap and watch right there.
  * AUDIO and DOCUMENTS (a PDF, a script) are attached as files.

An approval ask with nothing attached, or one that points the client at a file
path, the Command Center or the studio page, is a defect, so this module
REFUSES to send it:

  APPROVAL_MEDIA_MISSING         no media (and, for a video, no https link)
  APPROVAL_MEDIA_IS_PATH_OR_PAGE the text points at a local path, the Command
                                 Center or the studio page instead of attaching
                                 the item, or the video link is a local path
  NO_CHAT_TARGET                 no origin record and no explicit target: there
                                 is nobody to send to, and that is said loudly

The channel, account and thread come from ``delivery_outbox.resolve_origin``.
A studio mirror is best-effort only and never blocks the chat send.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

_CORE = os.path.dirname(os.path.abspath(__file__))
if _CORE not in sys.path:
    sys.path.insert(0, _CORE)

KINDS = ("script", "document", "song", "image", "storyboard", "character",
         "recap", "video")
MEDIA_MISSING = "APPROVAL_MEDIA_MISSING"
PATH_OR_PAGE = "APPROVAL_MEDIA_IS_PATH_OR_PAGE"
NO_CHAT_TARGET = "NO_CHAT_TARGET"
LOG_NAME = os.path.join("control", "approval-asks.jsonl")

_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic")
_PATHY = re.compile(
    r"(?:(?<=\s)|^)(?:~/|/Us" r"ers/|/home/|/private/|/tmp/|/var/|/opt/|/mnt/|"
    r"[A-Za-z]:\\|\.{1,2}/)[^\s]*"
    r"|(?:(?<=\s)|^)[\w.\-]+/[\w.\-/]+\.(?:mp3|wav|m4a|flac|png|jpe?g|gif|webp|pdf|mp4|mov|json|txt|md)\b",
    re.I)
_PAGEY = re.compile(
    r"command[\s\-_]*center|\bstudio (?:page|link|site|app)\b|open the studio"
    r"|/studio\b|studio\.[a-z0-9.\-]+|\bcc\.[a-z0-9.\-]+\.[a-z]{2,}"
    r"|SONG-CHOICES", re.I)
_HTTPS = re.compile(r"^https://[^\s]+$", re.I)


class ApprovalSendError(ValueError):
    """The approval ask was refused; NOTHING was sent. ``code`` names why."""

    def __init__(self, code, detail):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


def _media_path(m):
    return str(m if isinstance(m, str) else (m or {}).get("path", ""))


def _points_at_page(url):
    u = str(url or "")
    return bool(_PAGEY.search(u))


def check_text(text):
    """Raise PATH_OR_PAGE when client text points at a path, the Command Center
    or the studio page. The text is what the client reads."""
    t = str(text or "")
    m = _PATHY.search(t)
    if m:
        raise ApprovalSendError(
            PATH_OR_PAGE, "the message names a file path (%r); attach the item to the "
            "chat instead of pointing at a path" % m.group(0)[:80])
    m = _PAGEY.search(t)
    if m:
        raise ApprovalSendError(
            PATH_OR_PAGE, "the message sends the client to a page (%r); approvals "
            "happen right in the chat with the item attached" % m.group(0)[:80])


_PATH_TOKEN = re.compile(r"(?:~/|/Us" r"ers/|/home/|/private/|/tmp/|/var/|/opt/|/mnt/|[A-Za-z]:\\)\S*")


def scrub_paths(text):
    """Card text a builder wrote with local file paths in it ("Picture: /var/...")
    becomes "Picture: attached below": the picture rides in the chat as an image,
    so the path is replaced, never shown. Text with no path is returned as is."""
    return _PATH_TOKEN.sub("attached to this message", str(text or ""))


def _resolve(run_dir, target, channel=None):
    """(channel, conversation id, account, thread, defaulted)."""
    from choice_card.intake_card import delivery_outbox as DO   # noqa: PLC0415
    rec = None
    if run_dir:
        try:
            rec = DO.resolve_origin(str(run_dir))
        except Exception:                    # noqa: BLE001 - unreadable origin = none
            rec = None
    if rec and rec.get("channel") == "studio":
        # a studio order is a web page, not the client's chat: the studio is
        # only ever an extra copy, so it is never the destination here
        rec = None
    if rec and rec.get("channel") and (rec.get("conversation_id") or target):
        return (rec["channel"], (rec.get("conversation_id") or str(target)),
                rec.get("account_id") or None, rec.get("thread_id") or None, False)
    if target and str(channel or "").strip() and str(channel).strip().lower() != "studio":
        # a chat id plus a channel the CALLER named on purpose (never guessed)
        return str(channel).strip().lower(), str(target), None, None, False
    if target:
        # A bare chat id with no recorded origin and no named channel. The old
        # code answered on Telegram; a client on another channel then got
        # nothing. An approval is never sent on a guessed channel.
        raise ApprovalSendError(
            NO_CHAT_TARGET, "a chat id was given but no channel is recorded for this "
            "run, so the approval ask was NOT sent (it will not be guessed as "
            "Telegram). Record the client's chat for this run, or name the channel.")
    raise ApprovalSendError(
        NO_CHAT_TARGET, "no chat is recorded for this run and no target was given; "
        "the approval ask was NOT sent. Record the client's chat for this run first.")


def origin_id(run_dir):
    """The client's origin chat id for this run, or '' (used as the default
    ``who`` of every recorded client answer). A studio order is not a chat."""
    try:
        from choice_card.intake_card import delivery_outbox as DO   # noqa: PLC0415
        rec = DO.resolve_origin(str(run_dir)) if run_dir else None
        if (rec or {}).get("channel") == "studio":
            return ""
        return str((rec or {}).get("conversation_id") or "")
    except Exception:                        # noqa: BLE001
        return ""


def _log(run_dir, entry):
    if not run_dir:
        return
    try:
        p = os.path.join(str(run_dir), LOG_NAME)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


def open_asks(run_dir, kind=None):
    """Approval asks sent for this run, oldest first (kind filter optional)."""
    out = []
    try:
        with open(os.path.join(str(run_dir), LOG_NAME), encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict) and (kind is None or d.get("kind") == kind):
                    out.append(d)
    except OSError:
        pass
    return out


def _default_runner():
    from choice_card.intake_card import channel_send as CS   # noqa: PLC0415
    return CS._run_send


#: F11: the stage card each approval kind parks (the skill's own STAGES slugs).
CARD_STAGE = {"script": "script-lyrics", "document": "script-lyrics",
              "song": "music", "storyboard": "storyboard",
              "character": "continuity-bible", "recap": "video-generation",
              "image": "image-keyframes", "video": "video-generation"}


def _workspace():
    """The workspace the card path binds: CC_WORKSPACE, else the box's own (G12).

    G12: the card path used to run only when `CC_WORKSPACE` was hand-set, and it
    is not set on the operator Mac, so approvals never got a card there. An
    empty value now resolves the box's own Command Center workspace for Skill
    75's department (read-only; never written to any settings file). No Command
    Center answers "" and every caller behaves exactly as before: chat only.
    """
    try:
        import cc_workspace                              # noqa: PLC0415
        return cc_workspace.resolve()
    except Exception:                        # noqa: BLE001 - no resolver, old behavior
        return (os.environ.get("CC_WORKSPACE") or "").strip()

def _card_outbox(run_dir):
    """(outbox, job_id) for this run's campaign card, or (None, None).

    Best effort only: a box with no Command Center configured, a run that never
    created a campaign card, or a broken board all answer (None, None) and the
    chat path is never delayed by any of them.
    """
    workspace = _workspace()
    if not workspace:
        return None, None
    try:
        from cc_sync import Outbox                      # noqa: PLC0415
        order = {}
        try:
            with open(os.path.join(str(run_dir), "control", "studio-order.json"),
                      encoding="utf-8") as f:
                order = json.load(f)
        except (OSError, ValueError):
            order = {}
        job_id = str(order.get("order_id") or os.path.basename(
            os.path.abspath(str(run_dir))) or "")
        if not job_id:
            return None, None
        out = Outbox(run_id=job_id, workspace=workspace)
        return out, job_id
    except Exception:                        # noqa: BLE001 - no board, no card
        return None, None


def park_card(run_dir, kind, ask, actor="skill75"):
    """F11: park the stage card on the SAME question the chat just asked.

    Runs AFTER the chat send, never before, and never raises: the client has
    already been asked, so a board that is down can only make the card late,
    never make the chat path late.
    """
    stage = CARD_STAGE.get(str(kind or "").strip().lower())
    if not stage or not run_dir:
        return "skipped"
    out, job_id = _card_outbox(run_dir)
    if out is None:
        return "skipped"
    try:
        import media_campaign_adapter as _adapter       # noqa: PLC0415
        # F11: every run gets the cards, not only studio orders; a run whose
        # card already exists enqueues nothing here.
        from batch_mode.batch import STAGES             # noqa: PLC0415
        _adapter.ensure(out, job_id, _run_title(run_dir),
                        [{"slug": s[0]} for s in STAGES], run_dir=str(run_dir))
        _adapter.park(out, job_id, stage, actor, str(ask or ""))
        _adapter.flush(out)
        return "ok"
    except Exception as exc:                 # noqa: BLE001 - best effort, never blocks
        return "failed: %s" % str(exc)[:120]


def _run_title(run_dir):
    """The run's own name for the card title: its brief, else its folder."""
    try:
        with open(os.path.join(str(run_dir), "control", "brief.json"),
                  encoding="utf-8") as f:
            name = str((json.load(f) or {}).get("show_name") or "").strip()
        if name:
            return name
    except (OSError, ValueError, AttributeError):
        pass
    return os.path.basename(os.path.abspath(str(run_dir))) or "Drama Song Ad"


def clear_card(run_dir, kind, actor="skill75", evidence=None):
    """F11: the client answered in chat, so the stage card leaves blocked.

    Called from the chat reply path after the answer is recorded exactly as it
    is today. Best effort in the same way as :func:`park_card`.
    """
    stage = CARD_STAGE.get(str(kind or "").strip().lower())
    if not stage or not run_dir:
        return "skipped"
    out, job_id = _card_outbox(run_dir)
    if out is None:
        return "skipped"
    try:
        import media_campaign_adapter as _adapter       # noqa: PLC0415
        _adapter.release(out, job_id, stage, actor,
                         evidence=str(evidence or "client answered in chat"))
        _adapter.flush(out)
        return "ok"
    except Exception as exc:                 # noqa: BLE001 - best effort, never blocks
        return "failed: %s" % str(exc)[:120]


def card_answer(run_dir, kind):
    """F11: the client's answer left on the CARD for this stage, or None.

    The mirror of a chat answer: on each `next`, a card the client answered is
    handed back to the same reply path a chat answer takes. A board that cannot
    answer, a stage with no question, or a question still open all return None.
    """
    stage = CARD_STAGE.get(str(kind or "").strip().lower())
    if not stage or not run_dir:
        return None
    out, job_id = _card_outbox(run_dir)
    if out is None:
        return None
    try:
        import media_campaign_adapter as _adapter       # noqa: PLC0415
        for row in _adapter.card_answers(out, job_id):
            if row.get("stage_slug") != stage:
                continue
            answer = str(row.get("answer") or "").strip()
            if answer and row.get("answered_at"):
                return {"value": answer, "who": row.get("answer_source") or "board",
                        "at": row.get("answered_at"), "stage": stage,
                        "digest": None, "card_id": row.get("card_id")}
        return None
    except Exception:                        # noqa: BLE001 - no board answer, no card answer
        return None


def _mirror_to_studio(run_dir, kind, text, media):
    """Best effort. Never raises, never blocks the chat send."""
    try:
        from choice_card.intake_card import channel_send as CS   # noqa: PLC0415
        if not CS.studio_order(str(run_dir)):
            return "skipped"
        CS.studio_send(str(run_dir), kind, 0, text, files=list(media))
        return "ok"
    except Exception as exc:                 # noqa: BLE001
        return "failed: %s" % str(exc)[:120]


def send_approval_request(run_dir, kind, text, media=(), *, video_url=None,
                          target=None, runner=None, mirror=True, channel=None):
    """Send ONE approval ask to the client's own chat with the item attached.

    Returns {"ok", "kind", "channel", "target", "argv", "media", "video_url",
    "studio_mirror", "receipt"}. Raises :class:`ApprovalSendError` (nothing
    sent) when the ask carries nothing to look at or points at a path or page.
    """
    kind = str(kind or "").strip().lower()
    if kind not in KINDS:
        raise ApprovalSendError(MEDIA_MISSING, "unknown approval kind %r (use one of %s)"
                                % (kind, ", ".join(KINDS)))
    text = str(text or "")
    paths = [_media_path(m) for m in (media or ()) if _media_path(m)]
    # a script or document IS its own text (lyrics and story), so only its
    # opening is read for a path or a page; every other ask is a short message
    check_text(text[:400] if kind in ("script", "document") else text)
    url = str(video_url or "").strip()
    if kind == "video":
        if not url:
            m = re.search(r"https://\S+", text)
            url = m.group(0) if m else ""
        if not url:
            raise ApprovalSendError(MEDIA_MISSING, "a video approval needs an https "
                                    "link the client can tap to watch")
        if not _HTTPS.match(url) or _points_at_page(url):
            raise ApprovalSendError(
                PATH_OR_PAGE, "the video link %r is a local path or a page; send a "
                "link that plays the video itself" % url[:120])
        if url not in text:
            text = "%s\n\nWatch it here: %s" % (text.rstrip(), url)
    else:
        if not paths:
            raise ApprovalSendError(MEDIA_MISSING, "a %s approval needs the item "
                                    "attached to the chat; nothing was attached" % kind)
        gone = [p for p in paths if not os.path.isfile(p)]
        if gone:
            raise ApprovalSendError(MEDIA_MISSING, "the file to attach is not on disk: "
                                    "%s" % ", ".join(os.path.basename(g) for g in gone))
        if kind in ("image", "storyboard", "character"):
            if not any(p.lower().endswith(_IMAGE_EXT) for p in paths):
                raise ApprovalSendError(MEDIA_MISSING, "a %s approval needs the picture "
                                        "itself attached as an image" % kind)
    channel, dest, account, thread, defaulted = _resolve(run_dir, target, channel)
    from choice_card.intake_card import intake_card as IC   # noqa: PLC0415
    argv = IC.channel_send_argv(channel, dest, text, media=paths,
                                account=account, thread_id=thread)
    receipt = (runner or _default_runner())(argv)
    mirrored = _mirror_to_studio(run_dir, kind, text, paths) if (mirror and run_dir) \
        else "skipped"
    # F11: the card asks the SAME question the chat just asked. After the send,
    # never before, and best effort: a board that is down never delays this path.
    card = park_card(run_dir, kind, text) if run_dir else "skipped"
    _log(run_dir, {"kind": kind, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "channel": channel, "target": dest, "media": [os.path.basename(p) for p in paths],
                   "video_url": url or None})
    return {"ok": True, "kind": kind, "channel": channel, "target": dest,
            "argv": list(argv), "media": paths, "video_url": url or None,
            "studio_mirror": mirrored, "receipt": receipt,
            "card_parked": card,
            "legacy_channel_default": defaulted}


def send_text_part(run_dir, text, *, target=None, runner=None, channel=None):
    """A continuation or acknowledgement that is NOT an approval ask (a later
    page of the same script, a "got it, making the song now" note). Same
    channel resolution as an ask and the same path / page refusal; no media
    is needed because nothing is being approved in it."""
    text = str(text or "")
    check_text(text)
    channel, dest, account, thread, defaulted = _resolve(run_dir, target, channel)
    from choice_card.intake_card import intake_card as IC   # noqa: PLC0415
    argv = IC.channel_send_argv(channel, dest, text, account=account, thread_id=thread)
    receipt = (runner or _default_runner())(argv)
    return {"ok": True, "kind": "text", "channel": channel, "target": dest,
            "argv": list(argv), "receipt": receipt, "legacy_channel_default": defaulted}


def chat_target(run_dir, target=None):
    """The client's chat id for this run (explicit target, else the recorded
    origin), or '' when there is none. Used to decide whether an ask can go."""
    return str(target or "").strip() or origin_id(run_dir)
