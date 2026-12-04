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

from urllib.parse import urlsplit

#: Two pictures per clip, for every model that accepts an end frame.
FRAMES_PER_CLIP = 2

END_FRAME_UNSUPPORTED = "END_FRAME_UNSUPPORTED"
END_FRAME_UNDETERMINED = "END_FRAME_UNDETERMINED"

H3_IMAGE_TO_VIDEO = "minimax-h3/image-to-video"
H3_REFERENCE_TO_VIDEO = "minimax-h3/reference-to-video"
H3_TEXT_TO_VIDEO = "minimax-h3/text-to-video"
H3_REFERENCE_MAX = 9
#: KIE list rate, USD cents: 1 credit = half a cent. Five input images
#: are included; each additional reference image is four credits.
H3_INCLUDED_REFERENCES = 5
H3_EXTRA_REFERENCE_CREDITS = 4
H3_VIDEO_CREDITS_PER_S = {"768P": 8, "2K": 13}
_H3_FRAMES = frozenset({
    "first_frame", "last_frame", "first_frame_url", "last_frame_url",
    "first_frame_image_url", "last_frame_image_url", "image_urls",
    "image_url", "start_image_url", "end_image_url", "tail_image_url",
})
_H3_REFERENCES = frozenset({
    "reference_image_urls", "reference_video_urls", "reference_audio_urls",
})


def h3_https_url(value):
    if not isinstance(value, str) or any(ch.isspace() for ch in value):
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    return (url.scheme == "https" and bool(url.hostname) and bool(url.netloc)
            and url.username is None and url.password is None
            and (port is None or 1 <= port <= 65535))


def h3_reference_shot(shot, run_model=None):
    """Recognize a pinned H3 reference route, not a generic editing label alone."""
    if not isinstance(shot, dict):
        return False
    if run_model and run_model not in (H3_IMAGE_TO_VIDEO, H3_REFERENCE_TO_VIDEO, "minimax-h3/*"):
        return False
    # An explicit model is authoritative. Agnes and other models may share
    # editorial labels such as long_take; those are not H3 request authority.
    model = shot.get("model") or shot.get("model_id")
    if model:
        return model == H3_REFERENCE_TO_VIDEO
    modes = {str(shot.get(key) or "").strip().lower().replace("-", "_").replace(" ", "_")
             for key in ("route", "video_route", "clip_route", "model_route",
                         "picture_mode", "underlying_route")}
    if modes & {"minimax_h3/reference_to_video", "h3_nine_picture", "h3_r2v"}:
        return True
    return ("reference_image_urls" in shot and bool(modes & {
        "nine_picture", "ninepicture", "9_picture", "long_take",
        "reference_to_video", "reference_video",
    }))


def h3_input_problem(model, inp):
    """The verified vendor envelope, with Skill 75's stricter route rules.

    Docs: https://docs.kie.ai/market/minimax-h3/image-to-video
    and https://docs.kie.ai/market/minimax-h3/reference-to-video.
    Returns (code, detail) or None; no transport and no writes.
    """
    if model not in (H3_IMAGE_TO_VIDEO, H3_REFERENCE_TO_VIDEO, H3_TEXT_TO_VIDEO):
        return None
    frames = _H3_FRAMES & inp.keys()
    refs = _H3_REFERENCES & inp.keys()
    if frames and refs:
        return ("REFERENCE_MIXED_WITH_FRAMES",
                "H3 reference-to-video cannot be mixed with start or end frames.")
    if model == H3_IMAGE_TO_VIDEO:
        if refs or frames - {"first_frame_url", "last_frame_url"}:
            return ("H3_INPUT_ROUTE_MISMATCH",
                    "Use only first_frame_url and last_frame_url for the H3 two-picture route.")
        if not h3_https_url(inp.get("first_frame_url")):
            return ("PROVIDER_FRAME_REQUIRED", "H3 needs its approved start picture (first_frame_url).")
        if not h3_https_url(inp.get("last_frame_url")):
            return ("END_FRAME_URL_MISSING", "H3 needs this same shot's approved end picture (last_frame_url); no one-frame or chained fallback.")
    elif model == H3_REFERENCE_TO_VIDEO:
        if frames or refs - {"reference_image_urls"}:
            return ("H3_INPUT_ROUTE_MISMATCH", "The H3 reference route takes image references only, not start/end frames, video, or audio.")
        values = inp.get("reference_image_urls")
        if values is not None and not isinstance(values, list):
            return ("REFERENCE_IMAGE_URLS_NOT_A_LIST", "Use a list of approved HTTPS image URLs.")
        if not values:
            return ("REFERENCE_IMAGE_URLS_REQUIRED", "The H3 reference route needs at least one approved reference picture.")
        if len(values) > H3_REFERENCE_MAX:
            return ("REFERENCE_IMAGE_LIMIT", "H3 accepts at most nine references; choose the relevant set before approval.")
        if any(not h3_https_url(value) for value in values):
            return ("FRAME_URL_REQUIRED", "Every H3 reference must be an HTTPS image URL.")
        if len(set(values)) != len(values):
            return ("REFERENCE_IMAGE_DUPLICATE", "Do not pad H3's reference set with repeated pictures.")
    elif frames or refs:
        return ("H3_INPUT_ROUTE_MISMATCH", "H3 text-to-video does not take frames or reference images.")
    return None


def h3_reference_cost_credits(duration, resolution, count):
    """KIE's priced floor for image-only H3 reference-to-video."""
    if type(duration) is not int or not 4 <= duration <= 15:
        return None
    rate = H3_VIDEO_CREDITS_PER_S.get(resolution) if isinstance(resolution, str) else None
    if rate is None or type(count) is not int or not 1 <= count <= H3_REFERENCE_MAX:
        return None
    return rate * duration + H3_EXTRA_REFERENCE_CREDITS * max(0, count - H3_INCLUDED_REFERENCES)


#: model id -> (start field, end field). ``image_urls[0]``/``image_urls[1]``
#: means one list carrying both pictures in order.
TWO_FRAME = {
    H3_IMAGE_TO_VIDEO: ("first_frame_url", "last_frame_url"),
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
