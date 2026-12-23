"""Pure image-quality and media checks for F14. No I/O and no provider calls belong here.

Every refusal names the fact that failed. A score alone never approves a picture: the review
record must carry the reviewer's pass, the automatic-fail battery, the exact overlay words
read from the picture, and the digest of the bytes that were looked at.
"""
from __future__ import annotations

import hashlib
import math
import re

PASS_AVERAGE = 8.5
# The frozen contract examples use 64 zeros until a real file is hashed.
PLACEHOLDER_SHA256 = "0" * 64
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")

_RIGHTS_PLACEHOLDERS = {
    "", "unknown", "none", "n/a", "na", "null", "tbd", "pending", "unconfirmed", "unverified",
    "unlicensed", "not licensed", "no rights", "not owned", "expired", "draft", "internal",
    "internal only", "do not use", "all rights reserved",
}
_RIGHTS_REFUSALS = (
    "not permitted", "no permission", "no rights", "not licensed", "unlicensed", "unknown",
    "unconfirmed", "pending", "tbd", "expired", "third party", "third-party", "internal only",
    "draft only", "do not use", "not owned", "another client", "other client", "not approved",
)
_RIGHTS_GRANTS = (
    "made for this client", "for this client", "this client", "client's own", "clients own",
    "owned", "licensed", "permission", "approved", "public domain", "cc0", "royalty-free",
    "royalty free",
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def png_problem(data: bytes):
    """Why these bytes are not a real PNG picture, or None."""
    if not isinstance(data, (bytes, bytearray)) or not bytes(data).startswith(PNG_MAGIC):
        return "is not a PNG picture"
    if len(data) < 24 or bytes(data)[12:16] != b"IHDR":
        return "is not a complete PNG picture"
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width < 1 or height < 1:
        return "is not a complete PNG picture"
    return None


def digest_problem(declared: str, actual: str):
    """The declared digest must match the bytes, except for the frozen example's zeros."""
    if declared == PLACEHOLDER_SHA256:
        return None
    if declared != actual:
        return f"the file hashes to {actual[:12]}..., not the digest given"
    return None


def _rights_placements(text: str):
    """Optional `; placements: A, B` list inside a usage-rights line."""
    for part in text.split(";"):
        low = part.strip().lower()
        if low.startswith("placements:") or low.startswith("placement:"):
            inner = part.split(":", 1)[1]
            return [item.strip().lower() for item in inner.split(",") if item.strip()]
    return None


def rights_problem(usage_rights: str, placement: str):
    """Why these usage rights do not cover this placement, or None."""
    rights = " ".join(str(usage_rights or "").split())
    place = " ".join(str(placement or "").split())
    if not rights:
        return "usage_rights is empty"
    if not place:
        return "placement is empty"
    if place.lower() in ("unknown", "none", "tbd", "unconfirmed", "pending"):
        return f"placement {place!r} names no real surface"
    low = rights.lower()
    if low in _RIGHTS_PLACEHOLDERS or any(bad in low for bad in _RIGHTS_REFUSALS):
        return f"usage rights {rights!r} do not grant use for this client"
    if not any(grant in low for grant in _RIGHTS_GRANTS):
        return f"usage rights {rights!r} name no right this client holds"
    allowed = _rights_placements(rights)
    if allowed is not None and place.lower() not in allowed:
        return f"usage rights cover {', '.join(allowed)!r}, not {place!r}"
    return None


def review_problems(review, *, sha256, expected_overlay, reviewer_model, producer_model):
    """(missing, failed) reasons. `missing` means no complete review record exists; `failed`
    means the review exists and refuses the picture. Both are empty only for an approval."""
    if not isinstance(review, dict):
        return ["the review record is missing"], []
    missing = []
    for key in ("review_id", "reviewer_session", "reviewer_model"):
        value = review.get(key)
        if not isinstance(value, str) or not value.strip():
            missing.append(f"{key} is missing")
    reviewed = review.get("reviewed_sha256")
    if not isinstance(reviewed, str) or not re.fullmatch(r"[0-9a-f]{64}", reviewed):
        missing.append("reviewed_sha256 is missing")
    if not isinstance(review.get("pass"), bool):
        missing.append("pass is missing")
    average = review.get("average")
    if isinstance(average, bool) or not isinstance(average, (int, float)) or not math.isfinite(average):
        missing.append("average is missing")
    if not isinstance(review.get("triggered_autofails"), list):
        missing.append("triggered_autofails is missing")
    if not isinstance(review.get("overlay_seen"), str):
        missing.append("overlay_seen is missing")
    if missing:
        return missing, []

    failed = []
    if not ID.fullmatch(review["review_id"]):
        failed.append("review_id is not an id")
    if not ID.fullmatch(review["reviewer_session"]):
        failed.append("reviewer_session is not an id")
    if reviewed != sha256:
        failed.append(f"the review looked at {reviewed[:12]}..., not these bytes")
    if review.get("independent_review") is not True:
        failed.append("the review is not marked independent")
    if reviewer_model and review["reviewer_model"] != reviewer_model:
        failed.append("the reviewer model is not the one the host chose")
    if producer_model and review["reviewer_model"] == producer_model:
        failed.append("the reviewer model is the picture's own model")
    if review.get("author_model") and review["author_model"] == review["reviewer_model"]:
        failed.append("the reviewer model is the picture's author model")
    if review.get("author_session") and review["author_session"] == review["reviewer_session"]:
        failed.append("the reviewer session is the picture's author session")
    if review["triggered_autofails"]:
        failed.append("automatic failures: " + ", ".join(map(str, review["triggered_autofails"])))
    if review["pass"] is not True:
        failed.append("the reviewer's verdict is not pass")
    if average < PASS_AVERAGE:
        failed.append(f"average {average:g} is below {PASS_AVERAGE:g}")
    if expected_overlay is not None and review["overlay_seen"] != expected_overlay:
        failed.append(f"overlay words {review['overlay_seen']!r} do not match {expected_overlay!r}")
    return [], failed
