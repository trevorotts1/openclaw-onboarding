#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
select_video_model.py - Skill 67 kie-video model selector.

Maps a natural-language video request to a KIE canonical_model_id, or
returns valid=false with an alternative when the request cannot be served.

New KIE video models become visible from the Skill 74 catalog without editing this table: when
the request names a model id, or a versioned model title, that the static registry below does
not carry, the catalog is asked and the named model is selected as an explicit pick. Nothing
is ever made a default from the catalog and no default in REGISTRY changes by itself.

STDLIB PYTHON3 ONLY. No secrets read. Deterministic when the Skill 74 bridge is absent.

Exit codes:
  0  selected (valid=true)
  1  no model can serve the request as written (valid=false, alternative may be set)

Output: single JSON object on stdout.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adapter_bridge  # noqa: E402  (Skill 74 bridge; optional at runtime)

VERSION = "2.1.0"

# ---------------------------------------------------------------------------
# Routing registry for all 32 KIE Video models across all families.
# ---------------------------------------------------------------------------

REGISTRY = {
    "wan-3-0": {
        "name": "Wan 3.0 Video",
        "routes": {
            "std": {"canonical_model_id": "wan/3-0-video", "task": "text-to-video"},
            "prime": {"canonical_model_id": "wan/3-0-video-prime", "task": "high-throughput"},
        },
        "default": "std",
    },
    "kling-3-0-omni": {
        "name": "Kling 3.0 Omni",
        "routes": {
            "t2v": {"canonical_model_id": "kling-3.0-omni/text-to-video", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "kling-3.0-omni/image-to-video", "task": "image-to-video"},
            "transform": {"canonical_model_id": "kling-3.0-omni/transformation", "task": "transformation"},
            "r2v": {"canonical_model_id": "kling-3.0-omni/reference-to-video", "task": "reference-to-video"},
        },
        "default": "t2v",
    },
    "kling-3-0": {
        "name": "Kling 3.0",
        "routes": {
            "video": {"canonical_model_id": "kling-3.0/video", "task": "text-to-video"},
            "motion": {"canonical_model_id": "kling-3.0/motion-control", "task": "motion-control"},
        },
        "default": "video",
    },
    "kling-2-6": {
        "name": "Kling 2.6",
        "routes": {
            "motion": {"canonical_model_id": "kling-2.6/motion-control", "task": "motion-control"},
        },
        "default": "motion",
    },
    "kling-2-5-turbo": {
        "name": "Kling 2.5 Turbo",
        "routes": {
            "t2v": {"canonical_model_id": "kling/v2-5-turbo-text-to-video-pro", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "kling/v2-5-turbo-image-to-video-pro", "task": "image-to-video"},
        },
        "default": "t2v",
    },
    "pixverse-v6": {
        "name": "PixVerse V6",
        "routes": {
            "t2v": {"canonical_model_id": "pixverse-v6/text-to-video", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "pixverse-v6/image-to-video", "task": "image-to-video"},
            "transition": {"canonical_model_id": "pixverse-v6/transition", "task": "transition"},
            "extend": {"canonical_model_id": "pixverse-v6/extend", "task": "extend"},
            "r2v": {"canonical_model_id": "pixverse-v6/reference-to-video", "task": "reference-to-video"},
        },
        "default": "t2v",
    },
    "minimax-h3": {
        "name": "MiniMax H3",
        "routes": {
            "t2v": {"canonical_model_id": "minimax-h3/text-to-video", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "minimax-h3/image-to-video", "task": "image-to-video"},
            "r2v": {"canonical_model_id": "minimax-h3/reference-to-video", "task": "reference-to-video"},
        },
        "default": "t2v",
    },
    "wan-2-7": {
        "name": "Wan 2.7 Video",
        "routes": {
            "r2v": {"canonical_model_id": "wan/2-7-r2v", "task": "reference-to-video"},
            "videoedit": {"canonical_model_id": "wan/2-7-videoedit", "task": "video-edit"},
            "t2v": {"canonical_model_id": "wan/2-7-text-to-video", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "wan/2-7-image-to-video", "task": "image-to-video"},
        },
        "default": "t2v",
    },
    "happyhorse-1-1": {
        "name": "HappyHorse 1.1",
        "routes": {
            "t2v": {"canonical_model_id": "happyhorse-1-1/text-to-video", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "happyhorse-1-1/image-to-video", "task": "image-to-video"},
            "r2v": {"canonical_model_id": "happyhorse-1-1/reference-to-video", "task": "reference-to-video"},
        },
        "default": "t2v",
    },
    "happyhorse": {
        "name": "HappyHorse 1.0",
        "routes": {
            "t2v": {"canonical_model_id": "happyhorse/text-to-video", "task": "text-to-video"},
            "i2v": {"canonical_model_id": "happyhorse/image-to-video", "task": "image-to-video"},
            "r2v": {"canonical_model_id": "happyhorse/reference-to-video", "task": "reference-to-video"},
            "edit": {"canonical_model_id": "happyhorse/video-edit", "task": "video-edit"},
        },
        "default": "t2v",
    },
    "happywan": {
        "name": "HappyWan Video",
        "routes": {
            "all": {"canonical_model_id": "happywan/video", "task": "multimodal-video"},
        },
        "default": "all",
    },
    "veo3": {
        "name": "Veo 3.1 Dedicated",
        "routes": {
            "lite": {"canonical_model_id": "veo3_lite", "task": "text-to-video"},
        },
        "default": "lite",
    },
}

# Alias map for natural-language extraction (longest match wins)
ALIASES = {
    # Wan 3.0 / Prime
    "wan 3.0 video prime": "wan-3-0",
    "wan 3.0 prime": "wan-3-0",
    "wan 3 prime": "wan-3-0",
    "wan/3-0-video-prime": "wan-3-0",
    "wan/3-0-video": "wan-3-0",
    "wan 3.0 video": "wan-3-0",
    "wan 3.0": "wan-3-0",
    "wan 3": "wan-3-0",
    "wan3": "wan-3-0",
    # Kling Omni
    "kling-3.0-omni/reference-to-video": "kling-3-0-omni",
    "kling-3.0-omni/transformation": "kling-3-0-omni",
    "kling-3.0-omni/image-to-video": "kling-3-0-omni",
    "kling-3.0-omni/text-to-video": "kling-3-0-omni",
    "kling 3.0 omni": "kling-3-0-omni",
    "kling 3 omni": "kling-3-0-omni",
    "kling omni 3": "kling-3-0-omni",
    "kling-omni": "kling-3-0-omni",
    "kling omni": "kling-3-0-omni",
    "kling o3": "kling-3-0-omni",
    "kling-o3": "kling-3-0-omni",
    # Kling 3.0 Single/Multi / Motion Control
    "kling-3.0/motion-control": "kling-3-0",
    "kling-3.0/video": "kling-3-0",
    "kling 3.0 motion control": "kling-3-0",
    "kling 3 motion control": "kling-3-0",
    "kling 3.0 motion": "kling-3-0",
    "kling 3.0": "kling-3-0",
    "kling 3": "kling-3-0",
    "kling3": "kling-3-0",
    # Kling 2.6
    "kling-2.6/motion-control": "kling-2-6",
    "kling 2.6 motion control": "kling-2-6",
    "kling 2.6 motion": "kling-2-6",
    "kling 2.6": "kling-2-6",
    # Kling 2.5 Turbo
    "kling/v2-5-turbo-image-to-video-pro": "kling-2-5-turbo",
    "kling/v2-5-turbo-text-to-video-pro": "kling-2-5-turbo",
    "kling 2.5 turbo image": "kling-2-5-turbo",
    "kling 2.5 turbo pro": "kling-2-5-turbo",
    "kling 2.5 turbo": "kling-2-5-turbo",
    "kling turbo pro": "kling-2-5-turbo",
    "kling turbo": "kling-2-5-turbo",
    "kling 2.5": "kling-2-5-turbo",
    "kling": "kling-2-5-turbo",
    "cling": "kling-2-5-turbo",
    # PixVerse V6
    "pixverse-v6/reference-to-video": "pixverse-v6",
    "pixverse-v6/transition": "pixverse-v6",
    "pixverse-v6/extend": "pixverse-v6",
    "pixverse-v6/image-to-video": "pixverse-v6",
    "pixverse-v6/text-to-video": "pixverse-v6",
    "pixverse v6 transition": "pixverse-v6",
    "pixverse v6 extend": "pixverse-v6",
    "pixverse v6": "pixverse-v6",
    "pixverse-v6": "pixverse-v6",
    "pixverse 6": "pixverse-v6",
    "pixverse": "pixverse-v6",
    "pix verse": "pixverse-v6",
    # MiniMax H3
    "minimax-h3/reference-to-video": "minimax-h3",
    "minimax-h3/image-to-video": "minimax-h3",
    "minimax-h3/text-to-video": "minimax-h3",
    "minimax h3": "minimax-h3",
    "minimax-h3": "minimax-h3",
    "minimax": "minimax-h3",
    "mini max": "minimax-h3",
    "hailuo": "minimax-h3",
    # Wan 2.7
    "wan/2-7-videoedit": "wan-2-7",
    "wan/2-7-r2v": "wan-2-7",
    "wan/2-7-image-to-video": "wan-2-7",
    "wan/2-7-text-to-video": "wan-2-7",
    "wan 2.7 video edit": "wan-2-7",
    "wan 2.7 videoedit": "wan-2-7",
    "wan 2.7 r2v": "wan-2-7",
    "wan 2.7 video": "wan-2-7",
    "wan 2.7": "wan-2-7",
    "wan2.7": "wan-2-7",
    "wan": "wan-2-7",
    # HappyHorse 1.1
    "happyhorse-1-1/reference-to-video": "happyhorse-1-1",
    "happyhorse-1-1/image-to-video": "happyhorse-1-1",
    "happyhorse-1-1/text-to-video": "happyhorse-1-1",
    "happyhorse 1.1": "happyhorse-1-1",
    "happyhorse-1-1": "happyhorse-1-1",
    "happy horse 1.1": "happyhorse-1-1",
    # HappyHorse 1.0
    "happyhorse/video-edit": "happyhorse",
    "happyhorse/reference-to-video": "happyhorse",
    "happyhorse/image-to-video": "happyhorse",
    "happyhorse/text-to-video": "happyhorse",
    "happyhorse 1.0": "happyhorse",
    "happyhorse": "happyhorse",
    "happy horse": "happyhorse",
    # Gemini Omni is no longer used (HAPPYWAN_NAMES catches its other names)
    "gemini video": "happywan",
    # Veo Dedicated
    "veo3_fast": "veo3",
    "veo3_lite": "veo3",
    "veo3": "veo3",
    "veo 3.1 fast": "veo3",
    "veo 3.1 lite": "veo3",
    "veo 3.1": "veo3",
    "veo 3 fast": "veo3",
    "veo 3 lite": "veo3",
    "veo 3": "veo3",
    "veo fast": "veo3",
    "veo lite": "veo3",
    "veo": "veo3",
}

# Owner order 2026-12-29: any HappyWan or old Gemini Omni name is happywan/video, never Prime.
HAPPYWAN_NAMES = re.compile(r"\b(?:happy ?wan|gemini[ _-]omni)\b")

MODEL_TO_FAMILY = {}
for fam, spec in REGISTRY.items():
    for rinfo in spec["routes"].values():
        MODEL_TO_FAMILY[rinfo["canonical_model_id"]] = fam

TASKS = {
    "transition": "transition",
    "extend": "extend",
    "extension": "extend",
    "transformation": "transformation",
    "transform": "transformation",
    "style transfer": "transformation",
    "motion control": "motion-control",
    "motion-control": "motion-control",
    "motion transfer": "motion-control",
    "puppet": "motion-control",
    "puppeteer": "motion-control",
    "video edit": "video-edit",
    "video-edit": "video-edit",
    "videoedit": "video-edit",
    "edit video": "video-edit",
    "reference-to-video": "reference-to-video",
    "reference to video": "reference-to-video",
    "r2v": "reference-to-video",
    "reference": "reference-to-video",
    "references": "reference-to-video",
    "image-to-video": "image-to-video",
    "image to video": "image-to-video",
    "i2v": "image-to-video",
    "animate image": "image-to-video",
    "first frame": "image-to-video",
    "keyframe": "image-to-video",
    "text-to-video": "text-to-video",
    "text to video": "text-to-video",
    "t2v": "text-to-video",
    "generate": "text-to-video",
    "create": "text-to-video",
}

RESOLUTION_HINTS = {
    "4k": "4k",
    "2k": "2k",
    "1080p": "1080p",
    "720p": "720p",
    "540p": "540p",
    "480p": "480p",
    "360p": "360p",
}


def normalize(text):
    return re.sub(r"\s+", " ", text.strip().lower())


def detect_task(text):
    norm = normalize(text)
    for key, task in TASKS.items():
        if re.search(r"(^|[\s,.!?/])" + re.escape(key) + r"($|[\s,.!?/])", norm):
            return task
    return "text-to-video"


def detect_resolution(text):
    norm = normalize(text)
    for k, v in RESOLUTION_HINTS.items():
        if re.search(r"\b" + re.escape(k) + r"\b", norm):
            return v
    return None


def detect_duration(text):
    """Detect duration in seconds if specified (e.g. 20s, 20 seconds, 90-second)."""
    norm = normalize(text)
    m = re.search(r"\b(\d+)\s*-?\s*(?:s\b|sec\b|secs\b|second\b|seconds\b)", norm)
    if m:
        return int(m.group(1))
    return None


def match_alias(norm):
    best_alias, best_fam = None, None
    for alias, fam in ALIASES.items():
        if re.search(r"(^|[\s,.!?/])" + re.escape(alias) + r"($|[\s,.!?/])", norm):
            if best_alias is None or len(alias) > len(best_alias):
                best_alias, best_fam = alias, fam
    return best_alias, best_fam


def match_canonical(norm):
    for model_id in sorted(MODEL_TO_FAMILY, key=len, reverse=True):
        pat = r"(^|[\s,./])" + re.escape(model_id) + r"($|[\s,./])"
        if re.search(pat, norm):
            return model_id
    return None


def family_from_text(text):
    norm = normalize(text)
    model_id = match_canonical(norm)
    if model_id:
        return MODEL_TO_FAMILY[model_id], model_id, model_id
    happywan = HAPPYWAN_NAMES.search(norm)
    if happywan:
        return "happywan", "happywan/video", happywan.group(0)
    alias, fam = match_alias(norm)
    if fam:
        return fam, None, alias
    return None, None, None


def autonomous_route(request):
    """Route autonomously using capability hierarchy in references/models.md section 2."""
    norm = normalize(request)
    dur = detect_duration(request)
    task = detect_task(request)
    res = detect_resolution(request)

    # 1. Dedicated requests
    if re.search(r"\bveo\b", norm):
        return "veo3", None

    # 2. Puppeteering / motion control
    if task == "motion-control" or re.search(r"\b(puppet|puppeteer|motion transfer|driving video)\b", norm):
        return "kling-3-0", "kling-3.0/motion-control"

    # 3. Video editing / modification
    if task == "video-edit" or re.search(r"\b(video edit|edit video|inpainting|repainting)\b", norm):
        return "wan-2-7", "wan/2-7-videoedit"

    # 4. Multi-shot storyboard / cinematic storyboard
    if re.search(r"\b(multi[- ]shot|storyboard|shots|shot sequence)\b", norm):
        return "kling-3-0-omni", "kling-3.0-omni/text-to-video"

    # 5. Character consistency / character slots
    if re.search(r"\b(character slot|character slots|character[- ]consistent|char_id)\b", norm):
        return "happywan", "happywan/video"

    # 6. High resolution 2K native
    if res == "2k" or re.search(r"\b2k\b", norm):
        if task == "image-to-video":
            return "minimax-h3", "minimax-h3/image-to-video"
        if task == "reference-to-video":
            return "minimax-h3", "minimax-h3/reference-to-video"
        return "minimax-h3", "minimax-h3/text-to-video"

    # 7. Long-form (>15s) or rich multimodal references
    if (dur is not None and dur > 15) or re.search(r"\b(long[- ]form|narrative|extended duration|30s|20s|25s)\b", norm):
        return "wan-3-0", "wan/3-0-video"

    # 8. Short + cheap / fast turnaround
    if re.search(r"\b(short\s*\+\s*cheap|cheap|fast turnaround|budget|low cost)\b", norm):
        if task == "image-to-video":
            return "kling-2-5-turbo", "kling/v2-5-turbo-image-to-video-pro"
        return "kling-2-5-turbo", "kling/v2-5-turbo-text-to-video-pro"

    # 9. PixVerse transition / extend
    if task == "transition":
        return "pixverse-v6", "pixverse-v6/transition"
    if task == "extend":
        return "pixverse-v6", "pixverse-v6/extend"

    # Default general high-fidelity video route -> Wan 3.0
    return "wan-3-0", "wan/3-0-video"


def choose_answer(family, request, explicit_model_id):
    norm = normalize(request)
    fam_spec = REGISTRY[family]
    routes = fam_spec["routes"]
    task = detect_task(request)
    res = detect_resolution(request)
    dur = detect_duration(request)

    # --- HappyWan ---
    if family == "happywan":
        old = re.search(r"gemini|prime", norm)
        return _ok(routes["all"]["canonical_model_id"], "HappyWan Video route" + (
            "; Gemini Omni and HappyWan Prime are no longer used" if old else ""))

    # If explicit canonical model id matched in request, check validity and return it
    if explicit_model_id:
        return _ok(explicit_model_id, f"Explicit canonical model requested: {explicit_model_id}")

    # --- Wan 3.0 ---
    if family == "wan-3-0":
        if re.search(r"\b(prime|throughput|fast)\b", norm):
            return _ok(routes["prime"]["canonical_model_id"], "Wan 3.0 Prime route chosen")
        return _ok(routes["std"]["canonical_model_id"], "Wan 3.0 Video standard route")

    # --- Kling 3.0 Omni ---
    if family == "kling-3-0-omni":
        if task == "transformation" or re.search(r"\b(transform|transformation|style transfer)\b", norm):
            return _ok(routes["transform"]["canonical_model_id"], "Kling 3.0 Omni transformation route")
        if task == "reference-to-video" or re.search(r"\b(reference|r2v)\b", norm):
            return _ok(routes["r2v"]["canonical_model_id"], "Kling 3.0 Omni reference-to-video route")
        if task == "image-to-video" or re.search(r"\b(i2v|image to video|animate image|first frame)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "Kling 3.0 Omni image-to-video route")
        return _ok(routes["t2v"]["canonical_model_id"], "Kling 3.0 Omni text-to-video route")

    # --- Kling 3.0 ---
    if family == "kling-3-0":
        if task == "motion-control" or re.search(r"\b(motion|puppet|puppeteer)\b", norm):
            return _ok(routes["motion"]["canonical_model_id"], "Kling 3.0 motion control route")
        return _ok(routes["video"]["canonical_model_id"], "Kling 3.0 video route")

    # --- Kling 2.6 ---
    if family == "kling-2-6":
        return _ok(routes["motion"]["canonical_model_id"], "Kling 2.6 motion control route")

    # --- Kling 2.5 Turbo ---
    if family == "kling-2-5-turbo":
        if task == "image-to-video" or re.search(r"\b(image to video|i2v|image)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "Kling 2.5 Turbo image-to-video pro route")
        return _ok(routes["t2v"]["canonical_model_id"], "Kling 2.5 Turbo text-to-video pro route")

    # --- PixVerse V6 ---
    if family == "pixverse-v6":
        if task == "transition" or re.search(r"\btransition\b", norm):
            return _ok(routes["transition"]["canonical_model_id"], "PixVerse V6 transition route")
        if task == "extend" or re.search(r"\b(extend|extension)\b", norm):
            return _ok(routes["extend"]["canonical_model_id"], "PixVerse V6 extend route")
        if task == "reference-to-video" or re.search(r"\b(reference|r2v)\b", norm):
            return _ok(routes["r2v"]["canonical_model_id"], "PixVerse V6 reference-to-video route")
        if task == "image-to-video" or re.search(r"\b(image to video|i2v|image)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "PixVerse V6 image-to-video route")
        return _ok(routes["t2v"]["canonical_model_id"], "PixVerse V6 text-to-video route")

    # --- MiniMax H3 ---
    if family == "minimax-h3":
        if task == "reference-to-video" or re.search(r"\b(reference|r2v)\b", norm):
            return _ok(routes["r2v"]["canonical_model_id"], "MiniMax H3 reference-to-video route")
        if task == "image-to-video" or re.search(r"\b(image to video|i2v|image)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "MiniMax H3 image-to-video route")
        return _ok(routes["t2v"]["canonical_model_id"], "MiniMax H3 text-to-video route")

    # --- Wan 2.7 ---
    if family == "wan-2-7":
        if task == "video-edit" or re.search(r"\b(edit|videoedit|inpainting|repainting)\b", norm):
            return _ok(routes["videoedit"]["canonical_model_id"], "Wan 2.7 video edit route")
        if task == "reference-to-video" or re.search(r"\b(reference|r2v|voice)\b", norm):
            return _ok(routes["r2v"]["canonical_model_id"], "Wan 2.7 reference-to-video route")
        if task == "image-to-video" or re.search(r"\b(image to video|i2v|image)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "Wan 2.7 image-to-video route")
        return _ok(routes["t2v"]["canonical_model_id"], "Wan 2.7 text-to-video route")

    # --- HappyHorse 1.1 ---
    if family == "happyhorse-1-1":
        if task == "reference-to-video" or re.search(r"\b(reference|r2v)\b", norm):
            return _ok(routes["r2v"]["canonical_model_id"], "HappyHorse 1.1 reference-to-video route")
        if task == "image-to-video" or re.search(r"\b(image to video|i2v|image)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "HappyHorse 1.1 image-to-video route")
        return _ok(routes["t2v"]["canonical_model_id"], "HappyHorse 1.1 text-to-video route")

    # --- HappyHorse 1.0 ---
    if family == "happyhorse":
        if task == "video-edit" or re.search(r"\b(edit|videoedit)\b", norm):
            return _ok(routes["edit"]["canonical_model_id"], "HappyHorse 1.0 video edit route")
        if task == "reference-to-video" or re.search(r"\b(reference|r2v)\b", norm):
            return _ok(routes["r2v"]["canonical_model_id"], "HappyHorse 1.0 reference-to-video route")
        if task == "image-to-video" or re.search(r"\b(image to video|i2v|image)\b", norm):
            return _ok(routes["i2v"]["canonical_model_id"], "HappyHorse 1.0 image-to-video route")
        return _ok(routes["t2v"]["canonical_model_id"], "HappyHorse 1.0 text-to-video route")

    # --- Veo Dedicated: KIE sells only the Lite tier (veo3/veo3_fast unavailable since 2026-12-09) ---
    if family == "veo3":
        if re.search(r"veo3_lite|\blite\b", norm):
            return _ok(routes["lite"]["canonical_model_id"], "Veo 3.1 Lite route")
        if re.search(r"veo3[_ -]?fast|\bfast\b", norm):
            return _refuse_veo("Fast")
        if re.search(r"\b(quality|ultra|pro)\b", norm) or re.search(r"\bveo3\b", norm):
            return _refuse_veo("Quality")
        return _ok(routes["lite"]["canonical_model_id"], "Veo 3.1 Lite route (default)")

    # Fallback default
    default = fam_spec.get("default")
    if default and default in routes:
        return _ok(routes[default]["canonical_model_id"], fam_spec["name"] + " default route")
    first = list(routes.values())[0]
    return _ok(first["canonical_model_id"], fam_spec["name"] + " first route")


def _ok(model_id, reason):
    return {"valid": True, "selected_model_id": model_id, "reason": reason, "alternative": None}


# Module cache for registry lookups (duration_window_seconds high bounds)
_REG_DATA = None
_REG_BY_ID = None


def registry_by_id():
    """Load models.json registry for duration max lookups (stdlib json only)."""
    global _REG_DATA, _REG_BY_ID
    if _REG_BY_ID is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models.json")
        with open(path, "r", encoding="utf-8") as fh:
            _REG_DATA = json.load(fh)
        _REG_BY_ID = {m["canonical_model_id"]: m for m in _REG_DATA["models"]}
    return _REG_BY_ID


_CATALOG_MEMO = {}  # per-process cache for the Skill 74 catalog lookups used by this selector

def _normkey(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())

def _catalog_rows():
    """Video rows from Skill 74 `discover` that the static registry does not carry. [] when down."""
    if "rows" not in _CATALOG_MEMO:
        rows = adapter_bridge.catalog_discover("video") or []
        _CATALOG_MEMO["rows"] = [r for r in rows if r.get("model") not in MODEL_TO_FAMILY]
    return _CATALOG_MEMO["rows"]

def _catalog_phrase_len(row, norm):
    best = 0
    for p in (normalize(row.get("title") or ""), normalize(row.get("model") or "")):
        if p and len(p) >= 6 and re.search(r"\d", p) and re.search(
                r"(^|[\s,.!?/])" + re.escape(p) + r"($|[\s,.!?/])", norm):
            best = max(best, len(p))
    return best

_ID_TOKEN_RE = r"(?<![a-z0-9._\-/])([a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*)"

def _explicit_unknown_id(text):
    """First model-like slash id token in text the static registry does not carry, else None.

    A model-like token has a lettered first segment (never a domain), is not a numeric size pair
    such as 1080p/720p, and carries a digit or a hyphenated route (ghost/never-heard-9)."""
    for tok in re.findall(_ID_TOKEN_RE, normalize(text)):
        if tok in MODEL_TO_FAMILY:
            continue
        head, _, tail = tok.partition("/")
        if "." in head or not re.match(r"[a-z]", head):
            continue
        if len(head) >= 2 and len(tail) >= 3 and re.search(r"[a-z]", tail) and (
                re.search(r"\d", tail) or "-" in tail):
            return tok
    return None

def catalog_needed(text, family, explicit_id, frag):
    """True only when the request may name a model the static registry does not carry.

    Keeps the bridge cold for ordinary requests: a static canonical id never asks; a slash-form
    id token asks; a dotted version ('4.5', '2.0') asks unless the static alias already covered it."""
    if explicit_id:
        return False
    norm = normalize(text)
    for tok in re.findall(_ID_TOKEN_RE, norm):
        if tok not in MODEL_TO_FAMILY:
            return True
    versions = re.findall(r"\b\d+\.\d+\b", norm)
    if not versions:
        return False
    if family is None:
        return True
    return not any(v in (frag or "") for v in versions)

def catalog_candidate(text):
    """(row, matched_phrase_len) for a catalog model named explicitly in text, else (None, 0).

    Explicit only: a canonical id token, or a versioned title/id phrase (for example
    'kling 4.5 preview' or 'muse video 2.0'). Never picks a default.
    """
    norm = normalize(text)
    rows = _catalog_rows()
    if not rows:
        return None, 0
    for tok in re.findall(_ID_TOKEN_RE, norm):
        hit = [r for r in rows if normalize(r.get("model") or "") == tok]
        if hit:
            return _pick_catalog_row(hit, text), len(tok)
    best_len, tied = 0, []
    for r in rows:
        n = _catalog_phrase_len(r, norm)
        if n > best_len:
            best_len, tied = n, [r]
        elif n == best_len and n:
            tied.append(r)
    return (_pick_catalog_row(tied, text) if tied else None), best_len

def _pick_catalog_row(rows, text):
    """Prefer the row whose capability covers the detected task (most specialised first); else the first."""
    tk = _normkey(detect_task(text))
    hits = [r for r in rows if any(_normkey(c) == tk for c in (r.get("taskType") or []))]
    if not hits:
        return rows[0]
    return min(hits, key=lambda r: (len(r.get("taskType") or []), r.get("model") or ""))

def catalog_answer(row, text):
    """Resolve a catalog row to the selector answer. Explicit picks only; a missing or retired model is refused."""
    mid = row["model"]
    if "rec" not in _CATALOG_MEMO:
        _CATALOG_MEMO["rec"] = {}
    if mid not in _CATALOG_MEMO["rec"]:
        _CATALOG_MEMO["rec"][mid] = adapter_bridge.catalog_model(mid)
    info = _CATALOG_MEMO["rec"][mid]
    if not info.get("reachable"):
        return None  # bridge went away mid-lookup: caller falls back to the static registry
    rec = info.get("record")
    if not rec:
        return {"valid": False, "selected_model_id": None, "alternative": None,
                "reason": "model %r is not in the Skill 74 catalog (%s); no substitute is chosen"
                          % (mid, info.get("error") or "no catalog record"),
                "notes": ["explicit pick refused; no model substituted"]}
    if rec.get("availability") != "listed":
        return {"valid": False, "selected_model_id": None, "alternative": None,
                "reason": "model %r is %s in the Skill 74 catalog and is not listed; no substitute is chosen"
                          % (mid, rec.get("availability") or "unknown"),
                "notes": ["explicit pick refused; no model substituted"]}
    caps = list(rec.get("capability") or [])
    if rec.get("modality") != "video":
        return {"valid": False, "selected_model_id": None, "alternative": None,
                "reason": "model %r is not a video model per Skill 74 (capability %s); refusing"
                          % (mid, ", ".join(caps) or "unknown"),
                "notes": ["explicit pick refused; no model substituted"]}
    task = detect_task(text)
    notes = ["selected from the Skill 74 catalog (explicit pick only; never a default); "
             "Skill 74 validate checks the payload before submit"]
    if caps and _normkey(task) not in [_normkey(c) for c in caps]:
        notes.append("requested task %s is not listed in the catalog capability (%s); "
                     "Skill 74 validate decides what the payload may use" % (task, ", ".join(caps)))
    return {"valid": True, "selected_model_id": mid, "alternative": None,
            "reason": "Explicit catalog model requested: %s (Skill 74 catalog; capability %s)"
                      % (mid, ", ".join(caps) or "unknown"),
            "notes": notes}

def duration_max_for(model_id):
    """Return the max supported duration (high bound) for a model, or None.

    Handles both window shapes found in models.json:
      [3, 15]             -> 15
      "2-30s (or -1 auto)" -> 30
      "4, 6, 8s (default 8)" -> 8 (max discrete option)
    A catalog-only model falls back to the duration maximum in its Skill 74 catalog record.
    """
    if not model_id:
        return None
    entry = registry_by_id().get(model_id)
    if entry is None:
        info = adapter_bridge.catalog_model(model_id)
        rec = info.get("record") or {}
        lim = ((rec.get("limits") or {}).get("duration") or {})
        mx = lim.get("maximum") if isinstance(lim, dict) else None
        return float(mx) if isinstance(mx, (int, float)) else None
    window = entry.get("duration_window_seconds")
    if isinstance(window, list) and len(window) == 2:
        return float(window[1])
    if isinstance(window, str):
        m = re.search(r"(\d+)\s*-\s*(\d+)\s*s", window)
        if m:
            return float(m.group(2))
        nums = [float(x) for x in re.findall(r"\b(\d+)\s*s?\b", window)]
        if nums:
            return max(nums)
    return None


def clip_plan_note(model_id, dur):
    """Note when the detected target duration exceeds the model's max."""
    max_dur = duration_max_for(model_id)
    if max_dur is None or dur is None or dur <= max_dur:
        return None
    n = int(-(-dur // max_dur))  # ceil without importing math
    return (
        f"target {dur}s exceeds {model_id} max {int(max_dur) if max_dur == int(max_dur) else max_dur}s; "
        f"plan {n} clips (N = ceil({dur}/{int(max_dur) if max_dur == int(max_dur) else max_dur}))"
        + (" or choose a longer-max model (HappyWan reaches 45s)" if max_dur < 45 else "")
    )


def happywan_size(model_id, asked):
    """(size to send, note) for a model with an owner size limit in models.json; other models pass through."""
    entry = registry_by_id().get(model_id) or {}
    top = entry.get("max_resolution")
    if not top:
        return asked, None
    number = {"2k": 1440, "4k": 2160}.get(asked) or int(re.sub(r"\D", "", asked or "") or 0)
    size = top if number >= int(top[:-1]) else entry["default_resolution"]
    note = "%s is made at %s at most: %s brought down to %s" % (model_id, top, asked, size)
    return size, note if number > int(top[:-1]) else None


def _refuse_unknown_model(mid):
    """A named explicit model the static registry and the Skill 74 catalog do not carry: clear error, no substitute."""
    return {"valid": False, "selected_model_id": None, "alternative": None,
            "reason": "model %r is not in the Skill 74 catalog or models.json; no substitute is chosen" % mid,
            "notes": ["explicit pick refused; no model substituted"]}

def _refuse_seedance():
    """Seedance left KIE's live list: say so and ask again, never swap silently to another model."""
    return {"valid": False, "selected_model_id": None, "alternative": None,
            "reason": "KIE no longer sells Seedance; choose again from the models still on sale "
                      "(MiniMax H3 remains recommended)",
            "notes": ["explicit pick refused; no model substituted"]}

def _refuse_runway():
    """Runway left KIE (docs.kie.ai/runway-api/generate-ai-video line 19): say so and ask again, never swap silently."""
    return {"valid": False, "selected_model_id": None, "alternative": None,
            "reason": "KIE no longer sells Runway; choose again from the models still on sale "
                      "(MiniMax H3 remains recommended)",
            "notes": ["explicit pick refused; no model substituted"]}

def _refuse_veo(tier):
    """KIE no longer offers Veo 3.1 Fast/Quality (since 2026-12-09): named request refused, Lite offered."""
    return {"valid": False, "selected_model_id": None, "alternative": "veo3_lite",
            "reason": "KIE no longer offers Veo 3.1 %s (unavailable since 2026-12-09); "
                      "choose Veo 3.1 Lite instead" % tier,
            "notes": ["explicit pick refused; Veo 3.1 Lite offered as the alternative; no silent swap"]}

def select(request):
    family, explicit_id, frag = family_from_text(request)
    ans = None
    cat_row = None
    if catalog_needed(request, family, explicit_id, frag):
        cat_row, cat_len = catalog_candidate(request)
        if cat_row is not None:
            # New catalog model named explicitly. A static canonical id or alias still wins; a
            # catalog title/id phrase wins only when it is more specific than the static alias.
            if family is None or (explicit_id is None and cat_len > len(frag or "")):
                cat_ans = catalog_answer(cat_row, request)
                if cat_ans is not None:
                    ans = cat_ans
                    family = cat_row["model"].split("/")[0]
    if ans is None and explicit_id is None and cat_row is None:
        if re.search(r"\b(seedance|seed dance|sea dance|bytedance)\b", normalize(request)):
            ans = _refuse_seedance()
        elif re.search(r"\brunway\b", normalize(request)):
            ans = _refuse_runway()
        else:
            unk = _explicit_unknown_id(request)
            if unk is not None:
                ans = _refuse_unknown_model(unk)
    if ans is None:
        if family is None:
            family, auto_model_id = autonomous_route(request)
            if explicit_id is None:
                explicit_id = auto_model_id
        ans = choose_answer(family, request, explicit_id)

    notes = list(ans.get("notes") or [])
    dur = detect_duration(request)
    note = clip_plan_note(ans["selected_model_id"], dur)
    if note:
        notes.append(note)
    size, size_note = happywan_size(ans["selected_model_id"], detect_resolution(request))
    if size_note:
        notes.append(size_note)

    return {
        "request": request,
        "selected_model_id": ans["selected_model_id"],
        "selected_family": family,
        "task": detect_task(request),
        "resolution": size,
        "duration": dur,
        "compatibility": "full" if ans["valid"] else "conflict",
        "reason": ans["reason"],
        "alternative": ans["alternative"],
        "notes": notes,
        "valid": ans["valid"],
    }


# ---------------------------------------------------------------------------
# Self-test battery: at least 30 fixtures covering all families and routing
# ---------------------------------------------------------------------------

SELFTEST_CASES = [
    # 1. Wan 3.0 Video standard
    ("cinematic documentary of ocean, use wan 3.0 video", "wan/3-0-video", True, None),
    # 2. Wan 3.0 Prime
    ("high throughput wan 3.0 prime video generation", "wan/3-0-video-prime", True, None),
    # 3. Kling 3.0 Omni T2V
    ("kling 3.0 omni text to video 5 shot storyboard", "kling-3.0-omni/text-to-video", True, None),
    # 4. Kling 3.0 Omni I2V
    ("kling 3.0 omni image to video keyframe animation", "kling-3.0-omni/image-to-video", True, None),
    # 5. Kling 3.0 Omni Transformation
    ("kling 3.0 omni transformation style transfer on source video", "kling-3.0-omni/transformation", True, None),
    # 6. Kling 3.0 Omni Reference to video
    ("kling 3.0 omni reference to video with 3 subject images", "kling-3.0-omni/reference-to-video", True, None),
    # 7. Kling 3.0 Video
    ("kling 3.0 video single shot scene", "kling-3.0/video", True, None),
    # 8. Kling 3.0 Motion Control
    ("kling 3.0 motion control driving video puppet character", "kling-3.0/motion-control", True, None),
    # 9. Kling 2.6 Motion Control
    ("kling 2.6 motion control character puppet", "kling-2.6/motion-control", True, None),
    # 10. Kling 2.5 Turbo T2V
    ("kling 2.5 turbo text to video pro fast generation", "kling/v2-5-turbo-text-to-video-pro", True, None),
    # 11. Kling 2.5 Turbo I2V
    ("kling 2.5 turbo image to video pro start image", "kling/v2-5-turbo-image-to-video-pro", True, None),
    # 12. Seedance left KIE's live list: named request is refused, never swapped silently
    ("bytedance seedance 2.5 extended 30s scene with audio", None, False, None),
    # 13. Seedance 2.0 Mini also refused, not routed to another model
    ("seedance 2 mini fast lower cost generation", None, False, None),
    # 14. PixVerse V6 T2V
    ("pixverse v6 text to video commercial clip", "pixverse-v6/text-to-video", True, None),
    # 15. PixVerse V6 I2V
    ("pixverse v6 image to video dynamic motion", "pixverse-v6/image-to-video", True, None),
    # 16. PixVerse V6 Transition
    ("pixverse v6 transition between start and end image", "pixverse-v6/transition", True, None),
    # 17. PixVerse V6 Extend
    ("pixverse v6 extend previous video clip", "pixverse-v6/extend", True, None),
    # 18. PixVerse V6 R2V
    ("pixverse v6 reference to video with background reference", "pixverse-v6/reference-to-video", True, None),
    # 19. MiniMax H3 T2V
    ("minimax h3 text to video in 2k resolution", "minimax-h3/text-to-video", True, None),
    # 20. MiniMax H3 I2V
    ("minimax h3 image to video high definition animation", "minimax-h3/image-to-video", True, None),
    # 21. MiniMax H3 R2V
    ("minimax h3 reference to video driving assets", "minimax-h3/reference-to-video", True, None),
    # 22. Wan 2.7 R2V
    ("wan 2.7 r2v with voice clone audio driving", "wan/2-7-r2v", True, None),
    # 23. Wan 2.7 Video Edit
    ("wan 2.7 video edit repainting source video", "wan/2-7-videoedit", True, None),
    # 24. Wan 2.7 T2V
    ("wan 2.7 text to video with soundtrack", "wan/2-7-text-to-video", True, None),
    # 25. Wan 2.7 I2V
    ("wan 2.7 image to video first frame", "wan/2-7-image-to-video", True, None),
    # 26. HappyHorse 1.1 T2V
    ("happyhorse 1.1 text to video bilingual scene", "happyhorse-1-1/text-to-video", True, None),
    # 27. HappyHorse 1.1 I2V
    ("happyhorse 1.1 image to video portrait", "happyhorse-1-1/image-to-video", True, None),
    # 28. HappyHorse 1.1 R2V
    ("happyhorse 1.1 reference to video using [Image 1] syntax", "happyhorse-1-1/reference-to-video", True, None),
    # 29. HappyHorse 1.0 T2V
    ("happyhorse text to video scene", "happyhorse/text-to-video", True, None),
    # 30. HappyHorse 1.0 Edit
    ("happyhorse video edit modification", "happyhorse/video-edit", True, None),
    # 31. Every HappyWan and old Gemini Omni name, and character work, is happywan/video
    ("happywan video of a dancer", "happywan/video", True, None),
    ("happy wan prime at 4k", "happywan/video", True, None),
    ("use happywan/video-prime", "happywan/video", True, None),
    ("gemini omni video with character slots and voice sync", "happywan/video", True, None),
    ("gemini-omni-video clip", "happywan/video", True, None),
    ("use google/gemini-omni-flash-1-1 for the trailer", "happywan/video", True, None),
    ("gemini omni flash 1.2 trailer", "happywan/video", True, None),
    ("a character-consistent walk through a market", "happywan/video", True, None),
    # 32. Runway left KIE (deprecated): named request is refused, never swapped silently
    ("cinematic sequence via runway gen 3", None, False, None),
    # 32b. a plain Runway request (no generation number) is refused the same way
    ("make a runway drone shot over a city", None, False, None),
    # 33. Veo 3.1 Quality left KIE 2026-12-09: named request refused, Lite offered, never swapped
    ("veo 3.1 quality 8s scene", None, False, "veo3_lite"),
    # 34. Veo 3.1 Fast left KIE 2026-12-09: named request refused, Lite offered, never swapped
    ("veo 3.1 fast generation 6s", None, False, "veo3_lite"),
    # 35. Veo 3.1 Lite is the remaining Veo tier
    ("veo 3 lite lightweight render", "veo3_lite", True, None),
    # 35b. Veo 3.1 with no tier named defaults to Lite
    ("veo 3.1 cinematic shot", "veo3_lite", True, None),
    # 36. Autonomous routing: Long-form >15s -> wan/3-0-video
    ("generate a 25s continuous dramatic narrative video of space station", "wan/3-0-video", True, None),
    # 37. Autonomous routing: Multi-shot storyboard -> kling-3.0-omni/text-to-video
    ("create a multi-shot storyboard sequence of a detective investigation", "kling-3.0-omni/text-to-video", True, None),
    # 38. Autonomous routing: 2K resolution -> minimax-h3/text-to-video
    ("render high quality 2K video of futuristic sports car", "minimax-h3/text-to-video", True, None),
    # 39. Autonomous routing: Puppeteer -> kling-3.0/motion-control
    ("puppeteer this character portrait using the driving dance video", "kling-3.0/motion-control", True, None),
    # 40. Autonomous routing: Short + cheap -> kling/v2-5-turbo-text-to-video-pro
    ("fast turnaround short + cheap video clip of rain falling", "kling/v2-5-turbo-text-to-video-pro", True, None),
    # 41. K7: an explicit slash-form model id that is not in models.json or the Skill 74 catalog
    # is a clear error, never a silent substitute for the autonomous default.
    ("use ghost/never-heard-9 for a trailer", None, False, None),
]


def note_cases():
    """Cases where an over-max target duration must produce a clip-plan note."""
    return [
        # "90 second" form: routed to wan/3-0-video, note with ceil(90/30)=3 clips
        ("generate a 90 second cinematic trailer", "wan/3-0-video", "target 90s exceeds"),
        # "90-second" hyphenated form: same detection via updated regex
        ("90-second epic opening sequence", "wan/3-0-video", "target 90s exceeds"),
        # 60s target on wan 3.0 (max 30s) -> 2 clips
        ("generate a 60 second cinematic trailer", "wan/3-0-video", "plan 2 clips"),
        # HappyWan above its 720P limit is brought down, and says so
        ("happywan clip at 1080p", "happywan/video", "1080p brought down to 720P"),
    ]


_CATALOG_NEW = {
    "kling-4.5-preview/text-to-video": {
        "id": "kling-4.5-preview/text-to-video", "title": "Kling 4.5 Preview", "modality": "video",
        "capability": ["Text to Video", "Image to Video"], "availability": "listed",
        "limits": {"duration": {"minimum": 3, "maximum": 10}}},
    "kling-4.5-preview/image-to-video": {
        "id": "kling-4.5-preview/image-to-video", "title": "Kling 4.5 Preview", "modality": "video",
        "capability": ["Image to Video"], "availability": "listed"},
    "muse/video-2-0": {
        "id": "muse/video-2-0", "title": "Muse Video 2.0", "modality": "video",
        "capability": ["Text to Video"], "availability": "listed"},
    "old-vendor/video-1-0": {
        "id": "old-vendor/video-1-0", "title": "Old Vendor Video 1.0", "modality": "video",
        "capability": ["Text to Video"], "availability": "retired"},
    "paint/video-wrong-1-0": {
        "id": "paint/video-wrong-1-0", "title": "Paint Builder 1.0", "modality": "image",
        "capability": ["Text to Image"], "availability": "listed"},
}

def _catalog_fake(d, rows, records):
    script = os.path.join(d, "kie_live_adapter.py")
    with open(os.path.join(d, "catalog.json"), "w") as fh:
        json.dump(records, fh)
    with open(os.path.join(d, "discover.json"), "w") as fh:
        json.dump(rows, fh)
    with open(script, "w") as fh:
        fh.write("import json, os, sys\n"
                 "d = os.path.dirname(__file__)\n"
                 "a = sys.argv[1:]\n"
                 "if a and a[0] == 'catalog' and '--model' in a:\n"
                 "    m = a[a.index('--model') + 1]\n"
                 "    recs = json.load(open(os.path.join(d, 'catalog.json')))\n"
                 "    out = ({'state': 'success', 'data': {'models': [recs[m]]}} if m in recs else\n"
                 "           {'state': 'fail', 'data': {}, 'error': {'code': 'model_not_found', 'msg': 'no catalog record for %s' % m}})\n"
                 "elif a and a[0] == 'discover':\n"
                 "    out = {'state': 'success', 'data': {'models': json.load(open(os.path.join(d, 'discover.json')))}}\n"
                 "else:\n"
                 "    out = {'state': 'fail', 'error': {'code': 'unexpected', 'msg': 'unexpected call'}}\n"
                 "sys.stdout.write(json.dumps(out))\n")
    return script

def _catalog_selftest():
    import tempfile
    rows = [{"model": m, "title": r["title"], "taskType": r["capability"]} for m, r in _CATALOG_NEW.items()]
    cases = [
        ("new model named by id token", "use kling-4.5-preview/text-to-video for a city flyover",
         "kling-4.5-preview/text-to-video", True),
        ("new model named by versioned title beats the short kling alias", "kling 4.5 preview cinematic shot",
         "kling-4.5-preview/text-to-video", True),
        ("new model title with image-to-video task picks that route", "kling 4.5 preview image to video",
         "kling-4.5-preview/image-to-video", True),
        ("muse video 2.0 becomes visible", "make a muse video 2.0 dreamscape", "muse/video-2-0", True),
        ("retired catalog model named is refused, no substitute", "old vendor video 1.0 trailer",
         None, False),
        ("wrong-modality catalog model is refused", "paint builder 1.0 poster", None, False),
        ("default never changes because catalog has new models", "a quiet river at sunrise", "wan/3-0-video", True),
        ("static canonical pin still wins", "kling 3.0 video single shot scene", "kling-3.0/video", True),
        ("unknown explicit slash id refused, never substituted", "use ghost/never-heard-9 for a trailer", None, False),
    ]
    failures = []
    saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    with tempfile.TemporaryDirectory() as d:
        script = _catalog_fake(d, rows, _CATALOG_NEW)
        os.environ["KIE_LIVE_ADAPTER_PATH"] = script
        for name, req, exp_id, exp_valid in cases:
            _CATALOG_MEMO.clear()
            got = select(req)
            if got["selected_model_id"] != exp_id or got["valid"] != exp_valid:
                failures.append("FAIL %s: %r expected id=%s valid=%s got id=%s valid=%s (%s)" % (
                    name, req, exp_id, exp_valid, got["selected_model_id"], got["valid"], got["reason"]))
        # adapter unreachable: old routing is untouched (kling 4.5 preview falls to the kling alias)
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        _CATALOG_MEMO.clear()
        got = select("kling 4.5 preview cinematic shot")
        if got["selected_model_id"] != "kling/v2-5-turbo-text-to-video-pro":
            failures.append("FAIL unreachable fallback: got %s" % got["selected_model_id"])
    if saved is None:
        os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
    else:
        os.environ["KIE_LIVE_ADAPTER_PATH"] = saved
    _CATALOG_MEMO.clear()
    return failures

def selftest():
    failures = []
    # the static battery must not depend on the network or on a sibling adapter: bridge off
    saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
    _CATALOG_MEMO.clear()
    for req, exp_id, exp_valid, exp_alt in SELFTEST_CASES:
        res = select(req)
        got_bad = (
            res["selected_model_id"] != exp_id
            or res["valid"] != exp_valid
            or res["alternative"] != exp_alt
        )
        if got_bad:
            failures.append(
                f"FAIL {req!r}: expected id={exp_id} valid={exp_valid} alt={exp_alt}; "
                f"got id={res['selected_model_id']} valid={res['valid']} alt={res['alternative']}"
            )
    # Rule 1: a model KIE retired gets one plain sentence and the choice again, never a silent swap.
    for req, want in (("bytedance seedance 2.5 extended 30s scene with audio", "KIE no longer sells Seedance"),
                      ("runway gen 3 cinematic shot", "KIE no longer sells Runway"),
                      ("runway", "KIE no longer sells Runway"),
                      ("veo 3.1 fast generation 6s", "KIE no longer offers Veo 3.1 Fast"),
                      ("veo 3.1 quality 8s scene", "KIE no longer offers Veo 3.1 Quality")):
        res = select(req)
        if want not in res["reason"]:
            failures.append(f"FAIL retired-model sentence {req!r}: reason={res['reason']!r}")
    if failures:
        print("select_video_model.py --self-test FAILED", file=sys.stderr)
        for f in failures:
            print("  " + f, file=sys.stderr)
        return 1

    for req, size in (("happywan clip", "480P"), ("happywan clip at 480p", "480P"), ("happywan clip at 360p", "480P"),
                      ("happywan clip at 720p", "720P"), ("happywan clip at 1080p", "720P"),
                      ("gemini omni clip in 4k", "720P"), ("wan 3.0 clip at 1080p", "1080p"), ("wan 3.0 clip", None)):
        got = select(req)["resolution"]
        if got != size:
            failures.append(f"FAIL size {req!r}: expected {size} got {got}")

    for req, exp_id, expect_note in note_cases():
        res = select(req)
        if res["selected_model_id"] != exp_id:
            failures.append(f"FAIL note-case {req!r}: expected id={exp_id} got={res['selected_model_id']}")
        elif not any(expect_note in n for n in res["notes"]):
            failures.append(
                f"FAIL note-case {req!r}: expected note containing {expect_note!r} got notes={res['notes']}"
            )

    if saved is None:
        os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
    else:
        os.environ["KIE_LIVE_ADAPTER_PATH"] = saved
    failures += _catalog_selftest()
    if failures:
        print("select_video_model.py --self-test FAILED", file=sys.stderr)
        for f in failures:
            print("  " + f, file=sys.stderr)
        return 1
    total = len(SELFTEST_CASES) + len(note_cases()) + 18
    print(f"select_video_model.py --self-test: {total}/{total} passed")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="KIE video model selector (skill 67)")
    parser.add_argument("request", nargs="?", help="natural-language video request")
    parser.add_argument("--self-test", action="store_true", help="run deterministic battery and exit")
    parser.add_argument("--json", action="store_true", help="same as default output (JSON)")
    args = parser.parse_args(argv)

    if args.self_test:
        return selftest()
    if not args.request:
        parser.error("request required (or use --self-test)")
    result = select(args.request)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
