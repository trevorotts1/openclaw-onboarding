"""Offline adapter handoff for the reusable Ad to Text guide library."""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit

MODEL = "happywan/video"
PROFILE = "ad-to-text.guide.happywan.v1"
VERSION = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}\Z")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required")
    return value.strip()


def token(value, label):
    value = text(value, label)
    if not VERSION.fullmatch(value):
        raise ValueError(f"{label} has invalid characters")
    return value


def reference_url(value, label):
    url = urlsplit(text(value, label))
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
        raise ValueError(f"{label} must be an approved HTTPS reference URL")
    return value


def prepare(clip, approval, mapping, image_url, audio_url=None):
    """Prepare one vendor input using an approved bound reference-mode schema."""
    if mapping.get("profile") != PROFILE or mapping.get("model") != MODEL or mapping.get("mode") != "reference":
        raise ValueError("An approved HappyWan reference-mode mapping is required")
    if not re.fullmatch(r"[a-f0-9]{64}", mapping.get("schemaDigest", "")):
        raise ValueError("The exact provider reference-mode schema digest is required")
    language = token(approval.get("language"), "Language")
    text(approval.get("authorizationRef"), "Media authorization reference")
    text(approval.get("sourceApprovalRef"), "Approved single-presenter source reference")
    presenter = token(approval.get("presenterRevision"), "Presenter revision")
    if approval.get("model") != MODEL or approval.get("referenceMode") != "single-presenter":
        raise ValueError("Approval must bind the HappyWan model and a single-presenter source")
    if approval.get("clipId") != clip["id"] or approval.get("scriptSha256") != sha256(clip["script"].encode()):
        raise ValueError("Approved script digest does not match this clip")
    cap = approval.get("maxCredits")
    if type(cap) is not int or cap <= 0:
        raise ValueError("A positive owner-approved credit cap is required")
    seconds = approval.get("plannedSeconds")
    spoken = clip["script"]
    if approval.get("shotType") == "presenter-opening":
        final = approval.get("finalSeconds")
        opening = text(approval.get("openingText"), "Opening script")
        if (type(seconds) is not int or type(final) is not int or not 2 <= seconds < final
                or not 15 <= final <= 45 or not audio_url or not spoken.startswith(opening + " ")
                or opening[-1] not in ".?!" or mapping["settings"].get("resolution") != "480P"
                or mapping["settings"].get("duration") != seconds):
            raise ValueError("The opening must be a complete spoken prefix of a full narrated guide")
        spoken = opening
    elif type(seconds) is not int or not 15 <= seconds <= 45:
        raise ValueError("Approve a complete clip between 15 and 45 seconds")

    prompt_key = token(mapping.get("promptField"), "Prompt field")
    image_key = token(mapping.get("imageArrayField"), "Image array field")
    audio_key = token(mapping.get("audioArrayField"), "Audio array field") if audio_url else None
    keys = [prompt_key, image_key] + ([audio_key] if audio_key else [])
    if len(keys) != len(set(keys)) or any(re.search(r"first|last|frame", key) for key in keys):
        raise ValueError("Use distinct vendor reference fields without first/last frame inputs")
    settings = mapping.get("settings")
    if not isinstance(settings, dict) or any(key in settings for key in keys):
        raise ValueError("Set explicit approved provider rendering settings")
    if approval.get("renderSettingsDigest") != digest(settings):
        raise ValueError("Rendering settings differ from the authorized resolution, duration or aspect ratio")
    if any(re.search(r"first|last|frame|url|callback|key", key, re.I) for key in settings):
        raise ValueError("Keep references and secrets out of rendering settings")
    input_obj = dict(settings)
    input_obj[image_key] = [reference_url(image_url, "Single-presenter image")]
    direction = "Use Image1 as the single on-camera presenter. Keep framing stable, lighting even, and background quiet."
    audio_revision = None
    if audio_url:
        text(approval.get("voiceAuthorizationRef"), "Permission to use the reference voice")
        audio_revision = token(approval.get("voiceRevision"), "Voice revision")
        input_obj[audio_key] = [reference_url(audio_url, "Approved reference audio")]
        direction += " Use the approved audio in Audio1 for the presenter’s voice."
    if approval.get("cameraDirection"):
        direction += " " + text(approval["cameraDirection"], "Approved camera direction")
    input_obj[prompt_key] = (
        direction + " Speak naturally to the camera. No baked-in text, extra speakers or music. "
        "Deliver these exact words in one take:\n" + spoken
    )
    job_key = digest({
        "model": MODEL, "schema": mapping["schemaDigest"], "settings": settings,
        "language": language, "presenter": presenter, "audio": audio_revision,
        "clip": clip["id"], "script": approval["scriptSha256"],
    })
    return {"model": MODEL, "input": input_obj}, job_key
