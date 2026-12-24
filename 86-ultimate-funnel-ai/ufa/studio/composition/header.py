"""The one fixed first line the app puts in front of every turn (F64 contract, section 1).

    origin=<origin tag> | campaign=<run id or no campaign yet> | mode=<working mode> | Use Skill 86 for this campaign.

The engine never stores this line with the owner's words and never shows it. F92 teaches the agent to read
it: `origin` is the tag to pass on every command (`{"door": "app", "ref": "<origin tag>"}`), `campaign` names
the campaign in hand or is None when there is none yet (`no campaign yet`), and `mode` is the stored working
mode. The same shape is `header-line.json` in F64's sample files.
"""
from __future__ import annotations

import re

NO_CAMPAIGN = "no campaign yet"
FIXED_WORDS = "Use Skill 86 for this campaign."
WORKING_MODES = ("do_it_for_me", "drive_it_myself")
ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
ID_RE = re.compile(ID_PATTERN)
ORIGIN_TAG_RE = re.compile(r"^studio:[A-Za-z0-9_][A-Za-z0-9_.:-]{0,120}$")


def _campaign_words(value):
    if value is None:
        return NO_CAMPAIGN
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ValueError("campaign_run_id must be an opaque id or None")
    return value


def render_header_line(header):
    """The one line from the `header-line` shape; validates the shape and never carries a line break."""
    if not isinstance(header, dict):
        raise ValueError("a header line is built from the header-line shape")
    origin_tag = header.get("origin_tag")
    if not isinstance(origin_tag, str) or not ORIGIN_TAG_RE.fullmatch(origin_tag):
        raise ValueError("origin_tag must be an origin tag such as studio:chat_demo_1")
    mode = header.get("working_mode")
    if mode not in WORKING_MODES:
        raise ValueError("working_mode must be do_it_for_me or drive_it_myself")
    if header.get("fixed_words") != FIXED_WORDS:
        raise ValueError(f"fixed_words must be exactly {FIXED_WORDS!r}")
    return (f"origin={origin_tag} | campaign={_campaign_words(header.get('campaign_run_id'))} | "
            f"mode={mode} | {FIXED_WORDS}")


def parse_header_line(line):
    """The `header-line` shape back from one line; raises ValueError with a plain reason for any other line."""
    if not isinstance(line, str) or not line or "\n" in line or "\r" in line:
        raise ValueError("a header line is one line with no line break")
    parts = line.split(" | ")
    if len(parts) != 4 or parts[3] != FIXED_WORDS:
        raise ValueError("that is not the app's header line")
    origin_field, campaign_field, mode_field = parts[:3]
    if not origin_field.startswith("origin=") or not campaign_field.startswith("campaign=") or not mode_field.startswith("mode="):
        raise ValueError("the header line must read origin=... | campaign=... | mode=... | fixed words")
    origin_tag, campaign_words, mode = origin_field[len("origin="):], campaign_field[len("campaign="):], mode_field[len("mode="):]
    if not ORIGIN_TAG_RE.fullmatch(origin_tag):
        raise ValueError("the header line's origin is not an origin tag such as studio:chat_demo_1")
    if mode not in WORKING_MODES:
        raise ValueError("the header line's mode is not do_it_for_me or drive_it_myself")
    if campaign_words == NO_CAMPAIGN:
        campaign_run_id = None
    elif ID_RE.fullmatch(campaign_words):
        campaign_run_id = campaign_words
    else:
        raise ValueError("the header line's campaign is neither a run id nor 'no campaign yet'")
    return {"origin_tag": origin_tag, "campaign_run_id": campaign_run_id, "working_mode": mode,
            "fixed_words": FIXED_WORDS}


def origin_from_header(header):
    """The `origin` every command of this app turn carries, from the parsed header line."""
    return {"door": "app", "ref": header["origin_tag"]}


__all__ = ["FIXED_WORDS", "NO_CAMPAIGN", "WORKING_MODES", "origin_from_header", "parse_header_line",
           "render_header_line"]
