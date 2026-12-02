#!/usr/bin/env python3
"""frame_support: the one answer to "does this video model take an end picture?"

Trevor 2026-12-01 (binding): whenever Skill 75 makes an image-to-video clip it
uses TWO approved pictures, a START image and an END image (10 clips = 20
images). A model that cannot take an end frame keeps the start picture only
and the plan records that plainly (``END_FRAME_UNSUPPORTED:<model>``).

Source of every row: the live KIE registry
(``lip_sync/references/kie-model-registry.json`` ``input_fields``), Skill 67
``models.json`` and the Agnes vendor page
(https://wiki.agnes-ai.com/en/docs/agnes-video-25-flash.md, keyframe mode:
``first_frame`` + ``last_frame``). A model that is not listed is treated as one
picture and named ``END_FRAME_UNDETERMINED`` rather than guessed.

Pure functions, stdlib only: no file, no network, no spend.
"""
from __future__ import annotations

#: Two pictures per clip, for every model that accepts an end frame.
FRAMES_PER_CLIP = 2

END_FRAME_UNSUPPORTED = "END_FRAME_UNSUPPORTED"
END_FRAME_UNDETERMINED = "END_FRAME_UNDETERMINED"

#: model id -> (start field, end field). ``image_urls[0]``/``image_urls[1]``
#: means one list carrying both pictures in order.
TWO_FRAME = {
    "agnes-video-2.5-flash": ("first_frame", "last_frame"),
    "bytedance/seedance-2-5": ("first_frame_url", "last_frame_url"),
    "bytedance/seedance-2-mini": ("first_frame_url", "last_frame_url"),
    "veo-3-1": ("image_urls[0]", "image_urls[1]"),
    "wan/2-7-image-to-video": ("first_frame_url", "last_frame_url"),
    "wan/3-0-video": ("first_frame_url", "last_frame_url"),
    "wan/3-0-video-prime": ("first_frame_url", "last_frame_url"),
    "kling-3.0/video": ("image_urls[0]", "image_urls[1]"),
    "kling/v2-5-turbo-image-to-video-pro": ("image_url", "tail_image_url"),
    "pixverse-v6/transition": ("first_frame_image_url",
                               "last_frame_image_url"),
    "hailuo/02-image-to-video-standard": ("image_url", "end_image_url"),
    "hailuo/02-image-to-video-pro": ("image_url", "end_image_url"),
    "google/gemini-omni-flash-1-1": ("first_frame_url", "last_frame_url"),
}

#: model id -> (start field, reason). The start picture is kept.
START_ONLY = {
    "minimax-h3/image-to-video": (
        "first_frame_url",
        "the registry takes first_frame_url OR last_frame_url, never both "
        "(Skill 67: '1 image'; template rule ending_pose_rule.never)"),
    "happyhorse-1-1/image-to-video": ("image_urls[0]", "exactly 1 image"),
    "happyhorse/image-to-video": ("image_urls[0]", "exactly 1 image"),
    "runway": ("imageUrl", "1 imageUrl"),
    "omnihuman-2-0": ("image_url", "audio-driven from one picture"),
}

#: Skill 67 and the live registry disagree: treated as one picture until the
#: conflict is settled.
UNDETERMINED = {
    "kling-3.0-omni/image-to-video": (
        "image_urls[0]",
        "Skill 67 lists first_frame and last_frame, the live registry has "
        "image_urls with maxItems 1"),
    "pixverse-v6/image-to-video": (
        "image_urls[0]", "'up to 2 images' but no named end field"),
    "gemini-omni-video": ("image_urls[0]", "no frame fields published"),
}

#: Prefix families that take one picture only.
START_ONLY_PREFIXES = (
    ("hailuo/2-3-image-to-video", "image_url", "no end field"),
    ("minimax-h3/", "first_frame_url",
     "takes first_frame_url OR last_frame_url, never both"),
    ("runway", "imageUrl", "1 imageUrl"),
)


def _row(model_id):
    """(kind, start_field, end_field, reason) for one model id."""
    mid = str(model_id or "").strip()
    if mid in TWO_FRAME:
        s, e = TWO_FRAME[mid]
        return "two", s, e, None
    if mid in START_ONLY:
        s, why = START_ONLY[mid]
        return "one", s, None, "%s:%s (%s)" % (END_FRAME_UNSUPPORTED, mid, why)
    if mid in UNDETERMINED:
        s, why = UNDETERMINED[mid]
        return "one", s, None, "%s:%s (%s)" % (END_FRAME_UNDETERMINED, mid, why)
    for prefix, s, why in START_ONLY_PREFIXES:
        if mid.startswith(prefix):
            return "one", s, None, "%s:%s (%s)" % (END_FRAME_UNSUPPORTED, mid,
                                                    why)
    return ("one", None, None,
            "%s:%s (model not in the frame-support table)"
            % (END_FRAME_UNDETERMINED, mid or "unknown"))


def frames_per_clip(model_id, catalog=None):
    """``(2, None)`` when the model takes a start and an end picture, else
    ``(1, reason)`` with the reason the plan records.

    ``catalog`` (optional) is a registry entry or models list; when it
    publishes both a start and an end field for a model the table does not
    know, that wins. The table is the default so no catalog is needed.
    """
    kind, _s, _e, reason = _row(model_id)
    if kind == "two":
        return FRAMES_PER_CLIP, None
    if catalog is not None and reason and reason.startswith(
            END_FRAME_UNDETERMINED + ":"):
        entry = catalog
        if isinstance(catalog, (list, tuple)):
            entry = next((m for m in catalog
                          if isinstance(m, dict) and
                          (m.get("id") or m.get("canonical_model_id")) == model_id),
                         None)
        fields = set()
        if isinstance(entry, dict):
            fields = set(entry.get("control_fields") or ()) | set(
                (entry.get("input_fields") or {}).keys())
        starts = {"first_frame", "first_frame_url", "first_frame_image_url",
                  "image_url", "start_image_url"}
        ends = {"last_frame", "last_frame_url", "last_frame_image_url",
                "end_image_url", "tail_image_url"}
        if fields & starts and fields & ends:
            return FRAMES_PER_CLIP, None
    return 1, reason


def supports_end_frame(model_id, catalog=None):
    return frames_per_clip(model_id, catalog)[0] == FRAMES_PER_CLIP


def start_field(model_id):
    return _row(model_id)[1]


def end_field(model_id):
    """The request field that carries the end picture, or None."""
    return _row(model_id)[2]
