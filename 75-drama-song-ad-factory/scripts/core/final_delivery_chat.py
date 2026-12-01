#!/usr/bin/env python3
"""final_delivery_chat: the finished video goes INTO the client's chat.

After ``video_link_delivery`` has verified the watch link (the client's own
link, fetched and matched byte for byte), this step sends it in the client's
own chat channel as a tap-to-watch link: "Your video is done! Tap here to
watch it: <link>". The run is marked delivered only after that chat message
went out. No verified link means nothing is sent and nothing is marked
delivered. The studio page and the Command Center are optional mirrors and
are never needed.

The same step runs from ``video_link_delivery.py deliver --run-dir RUN``, right
after the link is verified, so the pipeline never ends at "the link exists".

Usage:
  python3 final_delivery_chat.py send --run-dir RUN --record DELIVERED.json
         [--target CHAT_ID] [--channel CHANNEL]
Exactly one JSON object on stdout. Exit 0 sent, 4 refused.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import approval_ask as AA  # noqa: E402

LINK_NOT_VERIFIED = "FINAL_LINK_NOT_VERIFIED"
CHAT_SEND_FAILED = "FINAL_SEND_FAILED"
DELIVERED_FILE = os.path.join("control", "final-video-delivered.json")


class FinalDeliveryRefused(Exception):
    def __init__(self, code, detail):
        super().__init__("%s: %s" % (code, detail))
        self.code = code
        self.detail = detail


def verified_url(record):
    """The watch link in a delivery record, only when the record proves it
    resolved (HTTP 200, checked bytes). Raises FinalDeliveryRefused otherwise."""
    rec = record.get("delivery") if isinstance(record, dict) and \
        isinstance(record.get("delivery"), dict) else record
    if not isinstance(rec, dict):
        raise FinalDeliveryRefused(LINK_NOT_VERIFIED, "no delivery record")
    url = str(rec.get("url") or "")
    if not url.startswith("https://"):
        raise FinalDeliveryRefused(LINK_NOT_VERIFIED, "the watch link is not an https link")
    if int(rec.get("verified_http") or 0) != 200 or not str(rec.get("sha256") or ""):
        raise FinalDeliveryRefused(
            LINK_NOT_VERIFIED, "the watch link was never checked, so it is not sent")
    return url


def message_for(url):
    return "Your video is done! Tap here to watch it: %s" % url


def send_final_video(run_dir, record, target=None, channel=None, sender=None):
    """Send the verified link into the client chat, then record it. Returns
    {"delivered": True, "url", "message"}. Raises FinalDeliveryRefused when the
    link is not verified; a failed chat send raises and records nothing."""
    url = verified_url(record)
    text = message_for(url)
    res = AA.send_ask(run_dir, "video", text, [url], target=target, channel=channel,
                      sender=sender)
    if not (res or {}).get("sent"):
        raise FinalDeliveryRefused(CHAT_SEND_FAILED, "the watch link did not reach the "
                                   "client chat, so the video is not marked delivered")
    rec = record.get("delivery") if isinstance(record.get("delivery"), dict) else record
    out = {"delivered": True, "url": url, "message": text,
           "verified_http": int(rec.get("verified_http") or 0),
           "sha256": rec.get("sha256"), "sent_at": time.time()}
    path = os.path.join(run_dir, DELIVERED_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dict(out, url=url), f, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Send the finished video link into the client chat.")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("send")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--record", required=True, help="the delivered record from video_link_delivery")
    s.add_argument("--target", default="")
    s.add_argument("--channel", default="")
    a = ap.parse_args(argv)
    if a.cmd != "send":
        ap.print_help()
        return 2
    try:
        with open(a.record, encoding="utf-8") as f:
            record = json.load(f)
        out = send_final_video(a.run_dir, record, a.target or None, a.channel or None)
        print(json.dumps({"outcome": "ok", "reason_code": "delivered", "data": out}))
        return 0
    except (FinalDeliveryRefused, AA.ApprovalAskRefused) as e:
        print(json.dumps({"outcome": "rejected", "reason_code": e.code,
                          "next_action": "do not tell the client the video is delivered"}))
        return 4
    except (OSError, ValueError) as e:
        print(json.dumps({"outcome": "error", "reason_code": "final-delivery-failed",
                          "next_action": str(e)[:200]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
