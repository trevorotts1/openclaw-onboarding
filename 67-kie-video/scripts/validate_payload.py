#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate_payload.py - Skill 67 kie-video payload validator.

Validates a KIE Video payload JSON against the registry (models.json) before submission.
Supports both generic Market API (api_family: "kie-market") and dedicated families
(api_family: "runway-dedicated", "veo3-dedicated").

STDLIB PYTHON3 ONLY. Deterministic. No network. No secrets read.

Exit codes:
  0  valid (warnings may exist)
  1  invalid (errors exist)

Output: single JSON object on stdout with fields:
  valid, model_id, api_family, errors[], warnings[], checked{}.
"""

import argparse
import base64
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adapter_bridge  # noqa: E402  (Skill 74 bridge; optional at runtime)

VERSION = "2.1.0"

REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "models.json")

MARKET_CREATE_ENDPOINT = "/api/v1/jobs/createTask"
RUNWAY_CREATE_ENDPOINT = "/api/v1/runway/generate"
VEO_CREATE_ENDPOINT = "/api/v1/veo/generate"


def load_registry():
    with open(REGISTRY_PATH, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    by_id = {m["canonical_model_id"]: m for m in data["models"]}
    return data, by_id


def parse_data_uri(ref):
    if not isinstance(ref, str) or not ref.startswith("data:"):
        return None
    header, _, b64 = ref.partition(",")
    m = re.match(r"data:([^;,]+)?(;base64)?$", header)
    media = m.group(1) if m and m.group(1) else None
    if m and m.group(2):
        try:
            raw = base64.b64decode(b64, validate=True)
        except Exception:
            return {"error": "base64 decode failed"}
        return {"media": media, "bytes": len(raw)}
    return {"media": media, "bytes": None, "error": "non-base64 data URI (unsupported)"}


def parse_duration_seconds(dur_val):
    """Attempt to parse duration value to int/float seconds."""
    if isinstance(dur_val, (int, float)):
        return float(dur_val)
    if isinstance(dur_val, str):
        m = re.match(r"^(\d+(?:\.\d+)?)s?$", dur_val.strip())
        if m:
            return float(m.group(1))
    return None


def validate_duration_against_window(dur_sec, window, errors, warnings):
    """Check duration against duration_window_seconds (string or [low, high] array).

    Supported window shapes (verified 2026-08-27):
      [3, 15]                    JSON array range -> bounds check (kling-3.0-omni I2V/R2V, seedance-2-mini)
      "2-30s (or -1 auto)"       range string     -> bounds check
      "5s or 10s ('5', '10')"    discrete or-list -> membership required (kling 2.5 turbo, runway)
      "4, 6, 8s" / "4, 6, 8, 10s" discrete comma-list -> membership required (veo3)
      windows containing "-1"    auto duration allowed for dur_sec == -1
    """
    if dur_sec is None or not window:
        return
    # Auto duration: only valid when the window itself documents a -1 option.
    if isinstance(window, str) and dur_sec == -1 and "-1" in window:
        return

    # 1. Array window: [low, high] range (e.g. kling-3.0-omni image-to-video [3, 15]).
    if isinstance(window, list):
        if len(window) == 2 and all(isinstance(x, (int, float)) for x in window):
            low, high = float(window[0]), float(window[1])
            if dur_sec < low or dur_sec > high:
                errors.append(
                    f"duration {dur_sec}s outside supported range {low}s-{high}s ({window})"
                )
        else:
            warnings.append(f"unrecognized duration_window_seconds shape: {window!r}")
        return

    if not isinstance(window, str):
        warnings.append(f"unrecognized duration_window_seconds type: {type(window).__name__}")
        return

    # 2. Range string e.g. "2-30s" or "3-15s" or "4-15s" or "3-15s (1-15s/shot)".
    m_range = re.search(r"(\d+)\s*-\s*(\d+)\s*s", window)
    if m_range:
        low, high = float(m_range.group(1)), float(m_range.group(2))
        if dur_sec < low or dur_sec > high:
            errors.append(
                f"duration {dur_sec}s outside supported range {low}s-{high}s ({window})"
            )
        return

    # 3. Discrete enumeration e.g. "5s or 10s", "4, 6, 8s", "4, 6, 8, 10s".
    discrete_nums = [float(x) for x in re.findall(r"\b(\d+)\s*s?\b", window)]
    if discrete_nums:
        if dur_sec not in discrete_nums:
            errors.append(
                f"duration {dur_sec}s not in supported options {discrete_nums} ({window})"
            )
        return

    warnings.append(f"unrecognized duration_window_seconds format: {window!r}")


def check_media_refs(model, media_dict, errors, warnings):
    """Validate media references (image_url, video_url, input_urls, etc.) against model limits."""
    max_refs_str = model.get("max_media_refs")
    if not max_refs_str:
        return

    # Count inputs across possible keys
    total_imgs = 0
    total_vids = 0
    total_auds = 0

    if "image_url" in media_dict and media_dict["image_url"]:
        total_imgs += 1
    if "first_frame_url" in media_dict and media_dict["first_frame_url"]:
        total_imgs += 1
    if "last_frame_url" in media_dict and media_dict["last_frame_url"]:
        total_imgs += 1
    # Canonical PixVerse V6 transition frame fields (docs.kie.ai/market/pixverse/transition,
    # verified 2026-08-27: first_frame_image_url / last_frame_image_url, both required).
    # Also counts the legacy first_frame/last_frame spellings seen in older payloads.
    if "first_frame_image_url" in media_dict and media_dict["first_frame_image_url"]:
        total_imgs += 1
    if "last_frame_image_url" in media_dict and media_dict["last_frame_image_url"]:
        total_imgs += 1
    if "first_frame" in media_dict and media_dict["first_frame"]:
        total_imgs += 1
    if "last_frame" in media_dict and media_dict["last_frame"]:
        total_imgs += 1
    for key in ("image_urls", "reference_image_urls"):
        if isinstance(media_dict.get(key), list):
            total_imgs += len(media_dict[key])
    if "input_urls" in media_dict and isinstance(media_dict["input_urls"], list):
        total_imgs += len(media_dict["input_urls"])
    if "elements" in media_dict and isinstance(media_dict["elements"], list):
        total_imgs += len(media_dict["elements"])

    if "video_url" in media_dict and media_dict["video_url"]:
        total_vids += 1
    if "driving_video_url" in media_dict and media_dict["driving_video_url"]:
        total_vids += 1
    for key in ("video_urls", "reference_video_urls"):
        if isinstance(media_dict.get(key), list):
            total_vids += len(media_dict[key])

    if "audio_url" in media_dict and media_dict["audio_url"]:
        total_auds += 1
    if "voice_url" in media_dict and media_dict["voice_url"]:
        total_auds += 1
    if isinstance(media_dict.get("reference_audio_urls"), list):
        total_auds += len(media_dict["reference_audio_urls"])

    # Check for models where None / 0 media allowed (e.g. pure text-to-video)
    if "None" in max_refs_str and (total_imgs > 0 or total_vids > 0):
        # If task is explicitly text-to-video and refs are passed
        if model.get("canonical_model_id") in [
            "kling/v2-5-turbo-text-to-video-pro",
            "pixverse-v6/text-to-video",
            "minimax-h3/text-to-video",
            "happyhorse-1-1/text-to-video",
            "happyhorse/text-to-video",
        ]:
            errors.append(
                f"media references ({total_imgs} images, {total_vids} videos) provided for pure text model {model['canonical_model_id']} ({max_refs_str})"
            )

    # Check Kling 3.0 Motion Control: requires 1 driving video + 1 character image
    if model.get("canonical_model_id") in ["kling-3.0/motion-control", "kling-2.6/motion-control"]:
        if total_vids > 1:
            errors.append(f"motion control accepts at most 1 driving video; got {total_vids}")
        if total_imgs > 1:
            errors.append(f"motion control accepts at most 1 character image; got {total_imgs}")

    # Check Wan 2.7 Video Edit: exactly 1 video
    if model.get("canonical_model_id") == "wan/2-7-videoedit":
        if total_vids > 1:
            errors.append(f"video edit accepts at most 1 source video; got {total_vids}")

    # Lenient check for total counts against string if numeric cap present
    m_img_cap = re.search(r"(\d+)\s*imgs?", max_refs_str)
    if m_img_cap:
        img_limit = int(m_img_cap.group(1))
        if total_imgs > img_limit:
            errors.append(f"image reference count {total_imgs} exceeds limit {img_limit} ({max_refs_str})")

    m_vid_cap = re.search(r"(\d+)\s*vids?", max_refs_str)
    if m_vid_cap:
        vid_limit = int(m_vid_cap.group(1))
        if total_vids > vid_limit:
            errors.append(f"video reference count {total_vids} exceeds limit {vid_limit} ({max_refs_str})")

    # Registry-numeric check: max_reference_images/videos/audios are machine-readable
    # integers added to models.json (2026-08-27). Prose regexes above miss limits
    # written as "images"/"videos" (e.g. "Up to 2 images", "1-7 image references"),
    # so the numeric fields are authoritative when present.
    max_imgs = model.get("max_reference_images")
    if max_imgs is not None and total_imgs > max_imgs:
        errors.append(
            f"image reference count {total_imgs} exceeds max_reference_images {max_imgs} for {model['canonical_model_id']}"
        )
    max_vids = model.get("max_reference_videos")
    if max_vids is not None and total_vids > max_vids:
        errors.append(
            f"video reference count {total_vids} exceeds max_reference_videos {max_vids} for {model['canonical_model_id']}"
        )
    max_auds = model.get("max_reference_audios")
    if max_auds is not None and total_auds > max_auds:
        errors.append(
            f"audio reference count {total_auds} exceeds max_reference_audios {max_auds} for {model['canonical_model_id']}"
        )


HAPPYWAN = "happywan/video"
HAPPYWAN_PRIME = "happywan/video-prime"
HAPPYWAN_MAX = "720P"          # owner order 2026-12-29: 480P unless the client asks for more, 720P at most

def happywan_sizes(model, old_approved=False):
    """The sizes a HappyWan job may ask for: the model list up to its max_resolution (480P, 720P).
    An old approved job (before 2026-12-29) keeps every size it was approved on."""
    sizes = list(model["resolutions"])
    top = model.get("max_resolution")
    if not old_approved and top in sizes:
        sizes = sizes[:sizes.index(top) + 1]
    return sizes

def check_happywan(model, inp, errors, old_approved=False):
    """HappyWan's own rules: whole seconds, its field names, frames or references. A new job's
    size is 480P or 720P in capitals, 720P at most; an already-approved job from before 2026-12-29
    may keep the 1080P it was approved on (old_approved)."""
    sizes = happywan_sizes(model, old_approved)
    top = model.get("max_resolution")
    if inp.get("resolution") not in sizes:
        cap = f"; {top} at most" if top and not old_approved else ""
        errors.append(f"{HAPPYWAN} needs resolution {' or '.join(sizes)} in capitals "
                      f"({model['default_resolution']} unless the client asks for more{cap}; left out, KIE makes 1080P); "
                      f"got {inp.get('resolution')!r}")
    unknown = sorted(set(inp) - set(model["allowed_input_fields"]))
    if unknown:
        errors.append(f"{HAPPYWAN} has no field {', '.join(unknown)}; its fields are {', '.join(model['allowed_input_fields'])}")
    dur = inp.get("duration")
    if dur is not None and type(dur) is not int:
        errors.append(f"{HAPPYWAN} duration must be a whole number of seconds; got {dur!r}")
    references = [k for k in inp if k.startswith("reference_") and k.endswith("_urls") and inp[k]]
    if references and (inp.get("first_frame_url") or inp.get("last_frame_url")):
        errors.append(f"{HAPPYWAN} does not take a first or last frame together with {', '.join(references)}")
    task = inp.get("reference_task_type")
    if task in ("edit", "extend") and not inp.get("reference_video_urls"):
        errors.append(f"{HAPPYWAN} {task} needs a reference video")
    if task == "edit" and dur not in (None, -1):
        errors.append(f"{HAPPYWAN} edit takes only duration -1; got {dur!r}")

def validate(payload, model_id_override=None, old_approved=False):
    """Validate one payload. old_approved=True is only for re-checking a job approved before
    2026-12-29 (it may keep 1080P or happywan/video-prime); a new job is refused both."""
    registry, by_id = load_registry()
    errors = []
    warnings = []
    checked = {}

    if not isinstance(payload, dict):
        errors.append("payload must be a JSON object")
        return {
            "valid": False,
            "model_id": model_id_override,
            "api_family": None,
            "errors": errors,
            "warnings": warnings,
            "checked": checked,
        }

    # Detect API family and model name
    model_name = payload.get("model") or model_id_override
    api_family = payload.get("api_family")
    create_endpoint = payload.get("create_endpoint")

    # Runway dedicated payload special handling: no 'model' field required in body
    if model_name == "runway" or create_endpoint == RUNWAY_CREATE_ENDPOINT or api_family == "runway-dedicated":
        model_name = "runway"
        api_family = "runway-dedicated"
        expected_endpoint = RUNWAY_CREATE_ENDPOINT
    elif model_name in ["veo3", "veo3_fast", "veo3_lite"] or create_endpoint == VEO_CREATE_ENDPOINT or api_family == "veo3-dedicated":
        if not model_name:
            model_name = "veo3_lite"
        api_family = "veo3-dedicated"
        expected_endpoint = VEO_CREATE_ENDPOINT
    else:
        api_family = api_family or "kie-market"
        expected_endpoint = MARKET_CREATE_ENDPOINT

    checked["model"] = model_name
    checked["api_family"] = api_family

    if not model_name:
        errors.append("payload missing 'model' (or could not determine dedicated model)")
        return {
            "valid": False,
            "model_id": None,
            "api_family": api_family,
            "errors": errors,
            "warnings": warnings,
            "checked": checked,
        }

    if isinstance(model_name, str) and re.match(r"(google/)?gemini-omni", model_name):
        errors.append(f"{model_name} is no longer used: send model {HAPPYWAN} instead")
        checked["model"] = model_name = HAPPYWAN

    if model_name == HAPPYWAN_PRIME and not old_approved:
        errors.append(f"{model_name} is no longer used: send model {HAPPYWAN} at 480P or 720P, {HAPPYWAN_MAX} at most")
        return {
            "valid": False,
            "model_id": model_name,
            "api_family": api_family,
            "errors": errors,
            "warnings": warnings,
            "checked": checked,
        }

    model = by_id.get(model_name)
    if not model and api_family == "kie-market" and isinstance(payload.get("input"), dict):
        # Not in models.json (a live model KIE added after the registry): the live schema (registry snapshot
        # fallback) in Skill 74 is the authority for required fields, enums and lengths. The model is only
        # validated because the caller NAMED it; it is never selected or made a default (no auto-latest for video).
        got = adapter_bridge.validate(model_name, payload["input"])
        cap = (got or {}).get("capability") or ""
        if got and got.get("state") == "validated" and not re.search(r"to[ -]video", cap, re.I):
            errors.append(f"model {model_name!r} is not a video model per Skill 74 (capability {cap or 'unknown'}); refusing")
            return {"valid": False, "model_id": model_name, "api_family": api_family,
                    "errors": errors, "warnings": warnings, "checked": checked}
        if got and got.get("state") == "validated":
            warnings.append(f"model {model_name!r} is not in models.json; validated by Skill 74 against its schema (explicit pick only, never auto-default)")
            return {"valid": not errors, "model_id": model_name, "api_family": api_family,
                    "errors": errors, "warnings": warnings, "checked": dict(checked, via="skill-74")}
        if got and got.get("error"):
            errors.append("Skill 74 schema validation: %s" % got["error"].get("msg"))
            return {"valid": False, "model_id": model_name, "api_family": api_family,
                    "errors": errors, "warnings": warnings, "checked": checked}
    if not model:
        errors.append(f"model {model_name!r} not present in registry ({REGISTRY_PATH})")
        return {
            "valid": False,
            "model_id": model_name,
            "api_family": api_family,
            "errors": errors,
            "warnings": warnings,
            "checked": checked,
        }

    # Enforce API family / endpoint matching
    reg_family = model.get("api_family")
    if api_family != reg_family:
        errors.append(f"api_family mismatch: payload claims {api_family!r} but registry model {model_name!r} requires {reg_family!r}")

    if create_endpoint and create_endpoint != model.get("create_endpoint"):
        errors.append(
            f"create_endpoint mismatch: payload has {create_endpoint!r} but model {model_name!r} requires {model.get('create_endpoint')!r}"
        )
    checked["create_endpoint"] = model.get("create_endpoint")

    # Determine input container:
    # Generic market models put params under 'input' dict
    # Dedicated runway / veo put params at top-level
    if api_family == "kie-market":
        inp = payload.get("input")
        if not isinstance(inp, dict):
            errors.append("kie-market payload requires an 'input' object")
            return {
                "valid": False,
                "model_id": model_name,
                "api_family": api_family,
                "errors": errors,
                "warnings": warnings,
                "checked": checked,
            }
    else:
        inp = payload

    # 1. Prompt check
    prompt = inp.get("prompt")
    if prompt is not None:
        if not isinstance(prompt, str):
            errors.append("prompt must be a string")
        else:
            p_len = len(prompt.strip())
            hard_cap = model.get("vendor_hard_cap_chars")
            cap_status = model.get("cap_status")
            if hard_cap is not None and p_len > hard_cap and cap_status == "VERIFIED":
                errors.append(
                    f"prompt is {p_len} chars; exceeds VERIFIED hard cap {hard_cap} for {model_name}"
                )
            checked["prompt_chars"] = p_len

    # 1b. Negative prompt cap: Wan 2.7 family publishes a separate 500-char
    # negative_prompt cap alongside the 5,000-char prompt cap (VERIFIED).
    negative_prompt = inp.get("negative_prompt")
    if isinstance(negative_prompt, str) and model_name.startswith("wan/2-7"):
        np_len = len(negative_prompt.strip())
        if np_len > 500:
            errors.append(
                f"negative_prompt is {np_len} chars; hard cap 500 for {model_name} (VERIFIED)"
            )
        checked["negative_prompt_chars"] = np_len

    # 2. Duration check
    dur = inp.get("duration")
    if dur is not None:
        dur_sec = parse_duration_seconds(dur)
        if dur_sec is not None:
            validate_duration_against_window(dur_sec, model.get("duration_window_seconds"), errors, warnings)
            checked["duration_seconds"] = dur_sec
        else:
            warnings.append(f"duration value {dur!r} could not be parsed to seconds")

    # 3. Resolution check
    res = inp.get("resolution") or inp.get("quality")
    allowed_res = model.get("resolutions") or []
    if res and allowed_res:
        # Strip parenthetical annotations ("1080p (5s only)" -> "1080p") so the
        # registry's human-readable annotations do not break membership checks.
        norm_res_list = [re.sub(r"\s*\(.*?\)", "", str(r)).strip().lower() for r in allowed_res]
        if str(res).lower() not in norm_res_list:
            errors.append(
                f"resolution/quality {res!r} not in allowed resolutions {allowed_res} for {model_name}"
            )
        checked["resolution"] = res

    # 4. Runway specific rule: 1080p only supports 5s (10s restricted to 720p)
    if model_name == "runway":
        qual = inp.get("quality")
        dur_val = inp.get("duration")
        if str(qual).lower() in ["1080p", "1080"] and dur_val in [10, "10", "10s"]:
            errors.append("Runway 1080p quality is restricted to 5 seconds duration; 10s requires 720p")

    # 4b. Veo generationType constraints (dedicated Veo API, verified 2026-08-27
    # against references/api-patterns.md):
    #   REFERENCE_2_VIDEO          -> model must be veo3_fast/veo3_lite (veo3 quality
    #                                 tier does not expose it), duration must be 8s,
    #                                 image_urls count 1-3
    #   FIRST_AND_LAST_FRAMES_2_VIDEO -> image_urls exactly 2
    #   default (TEXT_2_VIDEO, no generationType) -> image_urls 1-2
    # Only enforced when the relevant fields are present in the payload.
    if model_name in ["veo3", "veo3_fast", "veo3_lite"]:
        gen_type = inp.get("generationType")
        image_urls = inp.get("image_urls")
        img_count = len(image_urls) if isinstance(image_urls, list) else None

        if gen_type == "REFERENCE_2_VIDEO":
            if model_name == "veo3":
                errors.append(
                    "REFERENCE_2_VIDEO is restricted to veo3_fast / veo3_lite; veo3 (quality tier) does not support it"
                )
            dur_val = inp.get("duration")
            if dur_val is not None and dur_val not in [8, "8", "8s"]:
                errors.append("REFERENCE_2_VIDEO only supports duration 8s")
            if img_count is not None and not (1 <= img_count <= 3):
                errors.append(f"REFERENCE_2_VIDEO requires 1-3 image_urls; got {img_count}")
        elif gen_type == "FIRST_AND_LAST_FRAMES_2_VIDEO":
            if img_count is not None and img_count != 2:
                errors.append(f"FIRST_AND_LAST_FRAMES_2_VIDEO requires exactly 2 image_urls; got {img_count}")
        else:
            # Default / TEXT_2_VIDEO path: images allowed only as 1-2 references
            if img_count is not None and not (1 <= img_count <= 2):
                errors.append(f"veo generationType {gen_type or 'TEXT_2_VIDEO (default)'} allows 1-2 image_urls; got {img_count}")

    # 5. Media refs check
    check_media_refs(model, inp, errors, warnings)
    if model_name == HAPPYWAN:
        check_happywan(model, inp, errors, old_approved)

    # 6. Auth env check
    auth_env = model.get("auth_env", "KIE_API_KEY")
    checked["auth_env"] = auth_env

    return {
        "valid": len(errors) == 0,
        "model_id": model_name,
        "api_family": api_family,
        "errors": errors,
        "warnings": warnings,
        "checked": checked,
    }


# ---------------------------------------------------------------------------
# Self-test battery
# ---------------------------------------------------------------------------

_FAKE_DIRS = []


def _fake_adapter(answer):
    """A stand-in Skill 74 that prints a fixed JSON answer (answer None -> prints nothing: unreachable)."""
    import tempfile
    d = tempfile.mkdtemp(prefix="fake74-")
    _FAKE_DIRS.append(d)
    script = os.path.join(d, "kie_live_adapter.py")
    with open(os.path.join(d, "answer.json"), "w") as fh:
        json.dump(answer, fh)
    with open(script, "w") as fh:
        fh.write("import os, sys\nsys.stdout.write(open(os.path.join(os.path.dirname(__file__), 'answer.json')).read())\n")
    return script


def _adapter_cases():
    """Models absent from models.json, answered by a fake Skill 74. The case name starts with ADAPTER:."""
    new = {"model": "newvendor/video-9", "input": {"prompt": "A"}}
    return [
        ("ADAPTER: live model not in registry validated by Skill 74", (new, {"state": "validated", "capability": "Text to Video, Image to Video", "error": None}), True, None),
        ("ADAPTER: image model named as video refused", (new, {"state": "validated", "capability": "Text to Image", "error": None}), False, "not a video model"),
        ("ADAPTER: unknown capability refused", (new, {"state": "validated", "capability": None, "error": None}), False, "not a video model"),
        ("ADAPTER: schema errors from Skill 74 reject", (new, {"state": "fail", "error": {"code": "validation_failed", "msg": "input.duration: above maximum 15"}}), False, "above maximum 15"),
        ("ADAPTER: adapter prints nothing -> not present in registry", (new, {}), False, "not present in registry"),
    ]


def selftest():
    failures = []

    test_cases = [
        # 1. Valid Wan 3.0 Market payload
        (
            "Valid Wan 3.0",
            {
                "model": "wan/3-0-video",
                "create_endpoint": "/api/v1/jobs/createTask",
                "input": {
                    "prompt": "A cinematic shot of a mountain river at sunset",
                    "duration": 5,
                    "resolution": "1080P",
                    "aspect_ratio": "16:9",
                    "audio": True,
                },
            },
            True,
            None,
        ),
        # 2. Wan 3.0 over character cap (20000)
        (
            "Wan 3.0 over cap",
            {
                "model": "wan/3-0-video",
                "input": {
                    "prompt": "x" * 21000,
                    "duration": 5,
                    "resolution": "1080P",
                },
            },
            False,
            "exceeds VERIFIED hard cap",
        ),
        # 3. Runway left KIE (deprecated): its dedicated payload is refused, never routed
        (
            "Runway retired: dedicated payload refused",
            {
                "api_family": "runway-dedicated",
                "create_endpoint": "/api/v1/runway/generate",
                "prompt": "Cinematic sequence through city street",
                "duration": 5,
                "quality": "1080p",
                "aspectRatio": "16:9",
            },
            False,
            "not present in registry",
        ),
        # 3b. Runway named as the model: refused the same way
        (
            "Runway retired: named model refused",
            {
                "model": "runway",
                "create_endpoint": "/api/v1/jobs/createTask",
                "input": {"prompt": "test"},
            },
            False,
            "not present in registry",
        ),
        # 3c. Wrong endpoint still caught for a live model
        (
            "Wan 3.0 wrong endpoint",
            {
                "model": "wan/3-0-video",
                "create_endpoint": "/api/v1/veo/generate",
                "input": {"prompt": "test"},
            },
            False,
            "create_endpoint mismatch",
        ),
        # 4. Valid Veo3 lite payload (the only Veo tier KIE still sells)
        (
            "Valid Veo3 Lite",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "Aerial view of desert dunes",
                "duration": 8,
                "aspectRatio": "16:9",
                "generationType": "TEXT_2_VIDEO",
            },
            True,
            None,
        ),
        # 7. Kling 3.0 Omni invalid resolution (e.g. 8K) -> must fail
        (
            "Kling Omni invalid res",
            {
                "model": "kling-3.0-omni/text-to-video",
                "input": {
                    "prompt": "A sequence",
                    "duration": 5,
                    "resolution": "8K",
                },
            },
            False,
            "not in allowed resolutions",
        ),
        # 8. Pure text model given image references -> must fail
        (
            "Pure text model given image refs",
            {
                "model": "kling/v2-5-turbo-text-to-video-pro",
                "input": {
                    "prompt": "Fast clip",
                    "image_url": "https://example.com/img.png",
                },
            },
            False,
            "media references",
        ),
        # 9. Array window [3, 15]: in-range duration -> valid
        (
            "Kling omni I2V array window dur 5",
            {
                "model": "kling-3.0-omni/image-to-video",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "resolution": "1080p",
                },
            },
            True,
            None,
        ),
        # 10. Array window [3, 15]: above range -> error (previously crashed on list)
        (
            "Kling omni I2V array window dur 16",
            {
                "model": "kling-3.0-omni/image-to-video",
                "input": {
                    "prompt": "A",
                    "duration": 16,
                    "resolution": "1080p",
                },
            },
            False,
            "outside supported range 3.0s-15.0s",
        ),
        # 11. Discrete comma-list window: veo3_lite dur 8 (default) -> valid
        (
            "Veo3 Lite discrete dur 8",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 8,
            },
            True,
            None,
        ),
        # 12. Discrete comma-list window: veo3_lite dur 12 -> error (previously silent pass)
        (
            "Veo3 Lite discrete dur 12",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 12,
            },
            False,
            "not in supported options",
        ),
        # 13. HappyWan: capital 480P / 720P, whole seconds from 2 to 45 or -1, its own field names
        ("HappyWan 480P with two frames", {"model": "happywan/video", "input": {
            "prompt": "A", "duration": 45, "resolution": "480P", "first_frame_url": "u1", "last_frame_url": "u2"}}, True, None),
        ("HappyWan 720P with references", {"model": "happywan/video", "input": {
            "prompt": "A", "duration": 2, "resolution": "720P", "reference_image_urls": ["u"] * 50}}, True, None),
        ("HappyWan edit", {"model": "happywan/video", "input": {
            "prompt": "A", "duration": -1, "resolution": "480P", "reference_task_type": "edit",
            "reference_video_urls": ["v"], "aspect_ratio": "adaptive"}}, True, None),
        ("HappyWan edit with a length", {"model": "happywan/video", "input": {
            "duration": 5, "resolution": "480P", "reference_task_type": "edit", "reference_video_urls": ["v"]}}, False, "only duration -1"),
        ("HappyWan 1080P allowed for an old approved job", {"model": "happywan/video", "input": {"duration": 5, "resolution": "1080P"}}, True, None, {"old_approved": True}),
        ("HappyWan 1080P refused for a new job", {"model": "happywan/video", "input": {"duration": 5, "resolution": "1080P"}}, False, "720P at most"),
        ("HappyWan 4K refused for a new job", {"model": "happywan/video", "input": {"duration": 5, "resolution": "4K"}}, False, "480P or 720P"),
        ("HappyWan 360P refused", {"model": "happywan/video", "input": {"duration": 5, "resolution": "360P"}}, False, "in capitals"),
        ("HappyWan small letters refused", {"model": "happywan/video", "input": {"duration": 5, "resolution": "480p"}}, False, "in capitals"),
        ("HappyWan size left out refused", {"model": "happywan/video", "input": {"duration": 5}}, False, "in capitals"),
        ("HappyWan 46 seconds refused", {"model": "happywan/video", "input": {"duration": 46, "resolution": "480P"}}, False, "outside supported range"),
        ("HappyWan text duration refused", {"model": "happywan/video", "input": {"duration": "5", "resolution": "480P"}}, False, "whole number"),
        ("HappyWan 51 pictures refused", {"model": "happywan/video", "input": {
            "duration": 5, "resolution": "480P", "reference_image_urls": ["u"] * 51}}, False, "exceeds max_reference_images 50"),
        ("HappyWan frame with reference refused", {"model": "happywan/video", "input": {
            "duration": 5, "resolution": "480P", "first_frame_url": "u", "reference_image_urls": ["u"]}}, False, "together with"),
        ("HappyWan with a Gemini Omni field refused", {"model": "happywan/video", "input": {
            "duration": 5, "resolution": "480P", "character_ids": ["c"]}}, False, "has no field character_ids"),
        ("HappyWan Prime old job still validates", {"model": "happywan/video-prime", "input": {"duration": 8, "resolution": "480P"}},
         True, None, {"old_approved": True}),
        ("HappyWan Prime refused for a new job", {"model": "happywan/video-prime", "input": {"duration": 8, "resolution": "480P"}},
         False, "no longer used: send model happywan/video"),
        # 14. An old Gemini Omni payload resolves to HappyWan and is told so; it is never passed as it stands
        ("Gemini Omni payload", {"model": "gemini-omni-video", "input": {"duration": 8, "resolution": "480P"}},
         False, "no longer used: send model happywan/video"),
        # 15. Kling 2.5 turbo discrete window dur 7 -> error (previously warning-only)
        (
            "Kling turbo discrete dur 7",
            {
                "model": "kling/v2-5-turbo-text-to-video-pro",
                "input": {"prompt": "A", "duration": 7},
            },
            False,
            "not in supported options",
        ),
        # 18. Retired Veo 3.1 Quality tier (veo3) is no longer in the registry -> refused
        (
            "Veo3 retired quality tier refused",
            {
                "model": "veo3",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 8,
                "generationType": "REFERENCE_2_VIDEO",
                "image_urls": ["u1", "u2"],
            },
            False,
            "not present in registry",
        ),
        # 19. Veo lite REFERENCE_2_VIDEO with 5 images -> error (1-3 allowed)
        (
            "Veo lite R2V 5 images",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 8,
                "generationType": "REFERENCE_2_VIDEO",
                "image_urls": ["u1", "u2", "u3", "u4", "u5"],
            },
            False,
            "requires 1-3 image_urls",
        ),
        # 20. Veo lite REFERENCE_2_VIDEO with 3 images at 8s -> valid
        (
            "Veo lite R2V 3 images 8s valid",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 8,
                "generationType": "REFERENCE_2_VIDEO",
                "image_urls": ["u1", "u2", "u3"],
            },
            True,
            None,
        ),
        # 21. Veo lite FIRST_AND_LAST_FRAMES with 3 images -> error (exactly 2 required)
        (
            "Veo lite first-last 3 images",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 8,
                "generationType": "FIRST_AND_LAST_FRAMES_2_VIDEO",
                "image_urls": ["u1", "u2", "u3"],
            },
            False,
            "exactly 2 image_urls",
        ),
        # 22. Veo default path with 3 images -> error (1-2 allowed)
        (
            "Veo default 3 images",
            {
                "model": "veo3_lite",
                "api_family": "veo3-dedicated",
                "create_endpoint": "/api/v1/veo/generate",
                "prompt": "A",
                "duration": 8,
                "image_urls": ["u1", "u2", "u3"],
            },
            False,
            "allows 1-2 image_urls",
        ),
        # 23. Registry-numeric media cap: pixverse I2V 7 images (max 2) -> error
        (
            "Pixverse I2V 7 images",
            {
                "model": "pixverse-v6/image-to-video",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "image_urls": ["u1", "u2", "u3", "u4", "u5", "u6", "u7"],
                },
            },
            False,
            "exceeds max_reference_images 2",
        ),
        # 24. Registry-numeric media cap: wan 3.0 11 images (max 10) -> error
        (
            "Wan 3.0 11 images",
            {
                "model": "wan/3-0-video",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "image_urls": ["u%d" % i for i in range(1, 12)],
                },
            },
            False,
            "11 exceeds",
        ),
        # 25. Registry-numeric media cap: happyhorse 1.1 R2V 10 images (max 9) -> error
        (
            "Happyhorse R2V 10 images",
            {
                "model": "happyhorse-1-1/reference-to-video",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "image_urls": ["u%d" % i for i in range(1, 11)],
                },
            },
            False,
            "exceeds max_reference_images 9",
        ),
        # 26. Wan 2.7 negative_prompt over 500-char cap -> error
        (
            "Wan 2.7 negative prompt over cap",
            {
                "model": "wan/2-7-text-to-video",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "negative_prompt": "n" * 600,
                },
            },
            False,
            "negative_prompt is 600 chars; hard cap 500",
        ),
        # 27. Wan 2.7 negative_prompt within cap -> valid
        (
            "Wan 2.7 negative prompt within cap",
            {
                "model": "wan/2-7-text-to-video",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "negative_prompt": "n" * 400,
                },
            },
            True,
            None,
        ),
        # 28. PixVerse transition: canonical doc field names, exactly 2 frames -> valid
        (
            "Pixverse transition canonical fields",
            {
                "model": "pixverse-v6/transition",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "quality": "1080p",
                    "first_frame_image_url": "u1",
                    "last_frame_image_url": "u2",
                },
            },
            True,
            None,
        ),
        # 29. PixVerse transition: 3 frames via mixed spellings -> error (max 2)
        (
            "Pixverse transition 3 frames",
            {
                "model": "pixverse-v6/transition",
                "input": {
                    "prompt": "A",
                    "duration": 5,
                    "quality": "1080p",
                    "first_frame_image_url": "u1",
                    "last_frame_image_url": "u2",
                    "image_url": "u3",
                },
            },
            False,
            "exceeds max_reference_images 2",
        ),
    ]

    saved_adapter = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    os.environ["KIE_LIVE_ADAPTER_PATH"] = ""  # hermetic: no sibling adapter, no network
    test_cases += _adapter_cases()
    for case in test_cases:
        name, payload, exp_valid, exp_err = case[:4]
        more = case[4] if len(case) > 4 else {}
        if name.startswith("ADAPTER:"):
            payload, answer = payload
            os.environ["KIE_LIVE_ADAPTER_PATH"] = _fake_adapter(answer)
        res = validate(payload, **more)
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        if res["valid"] != exp_valid:
            failures.append(f"FAIL {name}: expected valid={exp_valid} got {res['valid']} ({res['errors']})")
            continue
        if exp_err and not any(exp_err in e for e in res["errors"]):
            failures.append(f"FAIL {name}: expected error {exp_err!r} got {res['errors']}")

    import shutil
    for d in _FAKE_DIRS:
        shutil.rmtree(d, ignore_errors=True)
    if saved_adapter is None:
        os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
    else:
        os.environ["KIE_LIVE_ADAPTER_PATH"] = saved_adapter
    if failures:
        print("validate_payload.py --self-test FAILED", file=sys.stderr)
        for f in failures:
            print("  " + f, file=sys.stderr)
        return 1
    print(f"validate_payload.py --self-test: {len(test_cases)}/{len(test_cases)} passed")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="KIE video payload validator (skill 67)")
    parser.add_argument("payload", nargs="?", help="JSON payload string, or '-' for stdin")
    parser.add_argument("--file", help="path to JSON payload file")
    parser.add_argument("--model", help="canonical_model_id override")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--old-approved", action="store_true",
                        help="re-check a job approved before 2026-12-29 (may keep 1080P or happywan/video-prime)")
    args = parser.parse_args(argv)

    if args.self_test:
        return selftest()

    raw = None
    if args.file:
        with open(args.file, "r", encoding="utf-8") as fh:
            raw = fh.read()
    elif args.payload == "-":
        raw = sys.stdin.read()
    elif args.payload is not None:
        raw = args.payload
    else:
        parser.error("payload (JSON string, '-', or --file) required")

    try:
        data = json.loads(raw)
    except Exception as exc:
        out = {
            "valid": False,
            "model_id": args.model,
            "api_family": None,
            "errors": [f"JSON parse failure: {exc}"],
            "warnings": [],
            "checked": {},
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 1

    res = validate(data, model_id_override=args.model, old_approved=args.old_approved)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0 if res["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
