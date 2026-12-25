#!/usr/bin/env python3
"""Owner-side readiness check for the private Ad to Text guide library.

Read-only evidence validation between the staged pre-release, the completed
independent review, the assembled library, the offline signature and the
existing protected Convert and Flow Go High Level uploads.  It never creates a
review decision, a distribution authorization, a signature or an approval: a
missing human decision is reported as missing and the matching next operator
command is shown instead.

The report is written to stdout as one JSON document.  It contains hashes,
counts and booleans only: it never includes a media key, a protected URL, a
provider task ID or a person's name.

Exit codes: 0 = no integrity failure (the state may still await a human
decision); 1 = at least one supplied piece of evidence failed validation;
2 = invocation error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import stat
import sys
from pathlib import Path

from guide_pipeline import EXPECTED, LIMITS, PACK_SCHEMA, SCRIPT_VERSION, captions, read_json
from happywan import MODEL

READINESS_SCHEMA = "ats.guide-readiness.v1"
HANDOFF_SCHEMA = "ats.guide-registration-handoff.v1"
PRE_RELEASE_SCHEMA = "ad-to-text.guide-pre-release.v1"
BLOCK_BYTES = 256 * 1024
INDEX_LIMIT = 2 * 1024 * 1024
CHECK_KEYS = ("identity", "spokenMeaning", "timing", "framing", "captions", "rights")
HASH = re.compile(r"^[a-f0-9]{64}\Z")
SIGNATURE = re.compile(r"^[A-Za-z0-9+/]{86}==\Z")
TOKEN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}\Z")
ID = re.compile(r"^[A-Za-z0-9_-]{1,128}\Z")
GHL_URL = re.compile(
    r"^https://(?:assets[.]cdn[.]filesafe[.]space|storage[.]googleapis[.]com/msgsndr)/"
    r"([A-Za-z0-9_-]+)/media/[A-Za-z0-9_-]{1,256}[.](?:mp4|txt)\Z")
DELIVERY_URL = re.compile(
    r"^https://files[.]leadconnectorhq[.]com/file/"
    r"([a-zA-Z0-9_-]{1,128})/[a-zA-Z0-9_-]{1,256}[.](?:mp4|txt)\Z")
PENDING = "pending"
APPROVED = "approved"
CHANGES = "changes-requested"
REJECTED = "rejected"
OTHER = "other"
PLACEHOLDERS = frozenset({"pending", "todo", "tbd", "none", "n/a", "null", "unset"})


class Invalid(ValueError):
    """Sanitised evidence failure (safe to print)."""


def _need(condition, message):
    if not condition:
        raise Invalid(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _hash(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _placeholder(value):
    return isinstance(value, str) and value.strip().lower() in PLACEHOLDERS


def _regular(path, limit, label):
    """Return bytes for a regular, non-symlink, bounded file."""
    path = Path(path)
    try:
        info = path.lstat()
    except OSError:
        raise Invalid(f"{label} is missing") from None
    _need(stat.S_ISREG(info.st_mode) and not path.is_symlink(), f"{label} must be a regular file")
    _need(0 < info.st_size <= limit, f"{label} size is out of range")
    try:
        return path.read_bytes()
    except OSError:
        raise Invalid(f"{label} could not be read") from None


def _json(raw, label):
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Invalid(f"{label} is not valid UTF-8 JSON") from None
    _need(isinstance(value, dict), f"{label} must be a JSON object")
    return value


def _scan(path, limit, label):
    """Hash a file in streaming 256 KiB blocks. Returns sha/bytes/block hashes."""
    path = Path(path)
    try:
        info = path.lstat()
    except OSError:
        raise Invalid(f"{label} is missing") from None
    _need(stat.S_ISREG(info.st_mode) and not path.is_symlink(), f"{label} must be a regular file")
    size = info.st_size
    _need(0 < size <= limit, f"{label} size is out of range")
    whole = hashlib.sha256()
    blocks = []
    try:
        with path.open("rb") as handle:
            remaining = size
            while remaining:
                part = handle.read(min(BLOCK_BYTES, remaining))
                if not part:
                    raise Invalid(f"{label} changed while reading")
                whole.update(part)
                blocks.append(_sha(part))
                remaining -= len(part)
            _need(handle.read(1) == b"", f"{label} grew while reading")
    except OSError:
        raise Invalid(f"{label} could not be read") from None
    return {"sha256": whole.hexdigest(), "bytes": size, "blocks": blocks}


def _script_hash(script):
    return _sha(script.encode("utf-8"))


def _scripts():
    try:
        from guide_pipeline import scripts
        result = scripts()
    except Exception:
        raise Invalid("interview.r2.json is missing or invalid beside the guide scripts") from None
    _need(set(result) == set(EXPECTED) and len(result) == 13, "guide script library is incomplete")
    return result


def _classify(entry):
    state = entry.get("state") if isinstance(entry, dict) else None
    if state in (PENDING, APPROVED, CHANGES, REJECTED):
        return state
    if state in ("changes_requested", "changesRequested"):
        return CHANGES
    return OTHER


def _check_state_deps():
    """Fail clearly when the optional cryptography dependency is unavailable."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: F401
        from cryptography.hazmat.primitives.serialization import load_pem_public_key  # noqa: F401
    except Exception:
        raise Invalid("the cryptography library is required to verify the signing receipt") from None


# ---------------------------------------------------------------------------
# Pre-release (the immutable staged library awaiting independent review)
# ---------------------------------------------------------------------------

def validate_pre_release(folder):
    folder = Path(folder)
    _need(folder.is_dir() and not folder.is_symlink(), "pre-release directory is missing")
    raw = _regular(folder / "pre-release.json", 256 * 1024, "pre-release manifest")
    manifest = _json(raw, "pre-release manifest")
    _need(manifest.get("schema") == PRE_RELEASE_SCHEMA, "pre-release manifest schema is not recognised")
    _need(manifest.get("state") == "pending-independent-review", "pre-release state is not pending-independent-review")
    _need(manifest.get("scriptRevision") == SCRIPT_VERSION, "pre-release script revision differs")
    _need(manifest.get("providerModel") == MODEL, "pre-release provider model differs")
    _need(TOKEN.fullmatch(str(manifest.get("version", ""))) is not None, "pre-release version is invalid")
    _need(manifest.get("language") == "en", "pre-release language must be en")
    _need(_text(manifest.get("mediaOwner")), "pre-release media owner is missing")
    _need(_hash(manifest.get("protectedGhlReceiptSha256")), "pre-release protected receipt digest is invalid")

    pending = _json(_regular(folder / "review.json", 1024 * 1024, "pending review record"), "pending review record")
    _need(pending.get("state") == PENDING, "pre-release review baseline is not pending")
    _need(not pending.get("authorizationRef"), "pre-release review baseline already carries an authorization reference")
    _need(TOKEN.fullmatch(str(pending.get("presenterRevision", ""))) is not None, "pending review presenter revision is invalid")
    _need(pending.get("version") == manifest.get("version") and pending.get("language") == "en",
          "pending review version or language differs from the pre-release manifest")

    clips = _scripts()
    _need(set(manifest.get("clips", {})) == set(EXPECTED), "pre-release must contain the exact thirteen guides")
    _need(set(pending.get("clips", {})) == set(EXPECTED), "pending review must contain the exact thirteen guides")

    from stage_pre_release import validate_caption_draft

    assets = {}
    for ident in EXPECTED:
        script = clips[ident]["script"]
        cut = manifest["clips"][ident]
        entry = pending["clips"][ident]
        _need(isinstance(cut, dict) and isinstance(entry, dict), f"{ident}: metadata is missing")
        _need(cut.get("state") is None or cut.get("state") == PENDING, f"{ident}: pre-release clip metadata is not pending")
        _need(cut.get("scriptSha256") == _script_hash(script), f"{ident}: script digest differs")
        duration = cut.get("durationMs")
        _need(type(duration) is int and 0 < duration <= 45_000, f"{ident}: duration is out of range")
        _need(entry.get("durationMs") == duration and entry.get("scriptSha256") == cut.get("scriptSha256"),
              f"{ident}: pending review metadata differs from the pre-release")
        _need(entry.get("state") == PENDING, f"{ident}: pending review entry is not pending")
        _need(entry.get("model") == MODEL, f"{ident}: pending review model differs")
        _need(entry.get("checks") == dict.fromkeys(CHECK_KEYS, False), f"{ident}: pending review checks must start unset")
        production = cut.get("production", {})
        _need(isinstance(production, dict), f"{ident}: production provenance is missing")
        _need(_text(production.get("jobKey")) and _text(production.get("taskId")),
              f"{ident}: production job or task reference is missing")
        _need(production.get("library") == manifest.get("version") and _text(production.get("authorizationRef")),
              f"{ident}: production provenance differs from the staged review")
        _need(type(production.get("presenterSeconds")) is int and production["presenterSeconds"] > 0,
              f"{ident}: production presenter duration is invalid")
        _need(entry.get("taskId") == production.get("taskId"), f"{ident}: pending task ID differs from provenance")

        files = cut.get("files", {})
        _need(isinstance(files, dict) and set(files) == {"mp4", "jpg", "vtt", "txt"}, f"{ident}: file set is incomplete")
        for extension in ("mp4", "jpg", "vtt"):
            _need(isinstance(files[extension], dict), f"{ident}.{extension}: manifest entry is missing")
            _need(type(files[extension].get("bytes")) is int and _hash(files[extension].get("sha256")),
                  f"{ident}.{extension}: manifest entry is invalid")
            scanned = _scan(folder / f"{ident}.{extension}", LIMITS[extension], f"{ident}.{extension}")
            _need(scanned["sha256"] == files[extension]["sha256"] and scanned["bytes"] == files[extension]["bytes"],
                  f"{ident}.{extension}: file differs from the pre-release manifest")
            if extension in ("mp4", "jpg"):
                _need(entry.get("mediaSha256", {}).get(extension) == scanned["sha256"],
                      f"{ident}.{extension}: pending review media digest differs")
                assets[f"{ident}.{extension}"] = scanned
            else:
                try:
                    validate_caption_draft((folder / f"{ident}.vtt").read_bytes(), clips[ident], entry)
                except (ValueError, TypeError, KeyError) as exc:
                    raise Invalid(f"{ident}.vtt: captured cues do not validate: {exc}") from None
                assets[f"{ident}.vtt"] = scanned
        txt = _regular(folder / f"{ident}.txt", LIMITS["txt"], f"{ident}.txt")
        _need(txt == (script + "\n").encode("utf-8"), f"{ident}.txt: transcript differs from the approved script")
        _need(files["txt"].get("sha256") == _sha(txt) and files["txt"].get("bytes") == len(txt),
              f"{ident}.txt: transcript digest differs")
        try:
            captions(clips[ident], entry.get("cues"), duration)
        except (ValueError, TypeError, KeyError) as exc:
            raise Invalid(f"{ident}: pending cues do not validate: {exc}") from None

    return {"folder": folder, "raw": raw, "manifest": manifest, "pending": pending,
            "sha256": _sha(raw), "assets": assets}


# ---------------------------------------------------------------------------
# Completed independent review record (a human decision)
# ---------------------------------------------------------------------------

def validate_review(review_path, pre):
    raw = _regular(review_path, 1024 * 1024, "review record")
    rec = _json(raw, "review record")
    manifest = pre["manifest"]
    pending = pre["pending"]
    _need(_hash(rec.get("preReleaseSha256")), "review record does not bind a pre-release digest")
    _need(rec["preReleaseSha256"] == pre["sha256"], "review record belongs to a different pre-release")
    _need(rec.get("version") == manifest.get("version") and rec.get("language") == manifest.get("language") == "en",
          "review record version or language differs")
    _need(rec.get("presenterRevision") == pending.get("presenterRevision"),
          "review record presenter revision differs from the staged review")
    _need(isinstance(rec.get("clips"), dict) and set(rec["clips"]) == set(EXPECTED),
          "review record must contain the exact thirteen guides")

    clips = _scripts()
    counts = {PENDING: 0, APPROVED: 0, CHANGES: 0, REJECTED: 0, OTHER: 0}
    problems = []
    for ident in EXPECTED:
        entry = rec["clips"][ident]
        kind = _classify(entry)
        counts[kind] += 1
        if kind != APPROVED:
            continue
        script = clips[ident]["script"]
        cut = manifest["clips"][ident]
        _need(_text(entry.get("reviewRef")), f"{ident}: independent review reference is missing")
        _need(_text(entry.get("decidedAt")), f"{ident}: review decision date is missing")
        _need(entry.get("model") == MODEL, f"{ident}: reviewed model differs")
        _need(entry.get("authorizationRef") == rec.get("authorizationRef"), f"{ident}: clip authorization reference differs")
        _need(entry.get("taskId") == cut["production"].get("taskId"), f"{ident}: review belongs to a different production task")
        _need(entry.get("durationMs") == cut.get("durationMs"), f"{ident}: reviewed duration differs")
        _need(entry.get("scriptSha256") == cut.get("scriptSha256") == _script_hash(script),
              f"{ident}: review belongs to a different script")
        _need(entry.get("mediaSha256", {}).get("mp4") == cut["files"]["mp4"]["sha256"] and
              entry.get("mediaSha256", {}).get("jpg") == cut["files"]["jpg"]["sha256"],
              f"{ident}: review media digest differs from the pre-release")
        checks = entry.get("checks")
        _need(isinstance(checks, dict) and all(checks.get(key) is True for key in CHECK_KEYS),
              f"{ident}: all six independent review checks must be true")
        try:
            captions(clips[ident], entry.get("cues"), cut.get("durationMs"))
        except (ValueError, TypeError, KeyError) as exc:
            raise Invalid(f"{ident}: reviewed cues do not validate: {exc}") from None

    reviewer_ref = rec.get("reviewerRef")
    authorization = rec.get("authorizationRef")
    if _text(reviewer_ref):
        _need(not _placeholder(reviewer_ref),
              "reviewer reference is a placeholder, not an independent reviewer identifier")
    if _text(authorization):
        _need(not _placeholder(authorization), "authorization reference is a placeholder, not an owner decision")
    for ident, entry in rec["clips"].items():
        if _classify(entry) == APPROVED and _text(authorization):
            _need(entry.get("authorizationRef") == authorization,
                  f"{ident}: clip authorization reference differs from the record")

    state = rec.get("state")
    complete = (state == APPROVED and counts[APPROVED] == len(EXPECTED) and _text(reviewer_ref)
                and _text(authorization))
    if counts[CHANGES] or counts[REJECTED]:
        stage = "changes-requested"
    elif counts[APPROVED] < len(EXPECTED) or state != APPROVED or not _text(reviewer_ref):
        stage = "awaiting-review"
    elif not _text(authorization):
        stage = "awaiting-owner-authorization"
    else:
        stage = "review-complete"
    return {"path": Path(review_path), "raw": raw, "record": rec, "counts": counts,
            "complete": complete, "stage": stage, "reviewerRef": bool(_text(reviewer_ref)),
            "authorizationRef": bool(_text(authorization))}


# ---------------------------------------------------------------------------
# Assembled approved library
# ---------------------------------------------------------------------------

def validate_library(library, pre, review=None):
    library = Path(library)
    _need(library.is_dir() and not library.is_symlink(), "approved library directory is missing")
    raw = _regular(library / "manifest.json", 256 * 1024, "library manifest")
    manifest = _json(raw, "library manifest")
    _need(manifest.get("schema") == PACK_SCHEMA and manifest.get("state") == APPROVED,
          "library manifest is not an approved guide library")
    _need(manifest.get("model") == MODEL and manifest.get("scriptRevision") == SCRIPT_VERSION
          and manifest.get("language") == "en", "library manifest metadata differs")
    _need(TOKEN.fullmatch(str(manifest.get("version", ""))) is not None and
          TOKEN.fullmatch(str(manifest.get("presenterRevision", ""))) is not None,
          "library version or presenter revision is invalid")
    _need(_text(manifest.get("authorizationRef")), "library distribution authorization reference is missing")
    _need(manifest.get("preReleaseSha256") == pre["sha256"],
          "library manifest is not bound to this staged pre-release")
    _need(manifest.get("protectedGhlReceiptSha256") == pre["manifest"].get("protectedGhlReceiptSha256"),
          "library manifest protected receipt digest differs from the pre-release")
    clips = _scripts()
    _need(set(manifest.get("clips", {})) == set(EXPECTED), "library must contain the exact thirteen guides")

    assets = {}
    for ident in EXPECTED:
        script = clips[ident]["script"]
        clip = manifest["clips"][ident]
        _need(isinstance(clip, dict) and clip.get("state") == APPROVED, f"{ident}: library clip is not approved")
        _need(_text(clip.get("reviewRef")), f"{ident}: library review reference is missing")
        _need(clip.get("authorizationRef") == manifest["authorizationRef"], f"{ident}: clip authorization differs")
        _need(clip.get("scriptSha256") == _script_hash(script), f"{ident}: library script digest differs")
        duration = clip.get("durationMs")
        _need(type(duration) is int and 0 < duration <= 45_000, f"{ident}: library duration is out of range")
        files = clip.get("files", {})
        _need(isinstance(files, dict) and set(files) == {"mp4", "jpg", "vtt", "txt"}, f"{ident}: library file set is incomplete")
        for extension in ("mp4", "jpg", "vtt"):
            entry = files[extension]
            _need(isinstance(entry, dict) and type(entry.get("bytes")) is int and _hash(entry.get("sha256")),
                  f"{ident}.{extension}: library file entry is invalid")
            _need(0 < entry["bytes"] <= LIMITS[extension], f"{ident}.{extension}: library file size is out of range")
            scanned = _scan(library / f"{ident}.{extension}", LIMITS[extension], f"{ident}.{extension}")
            _need(scanned["sha256"] == entry["sha256"] and scanned["bytes"] == entry["bytes"],
                  f"{ident}.{extension}: file differs from the library manifest")
            assets[f"{ident}.{extension}"] = scanned
        txt = _regular(library / f"{ident}.txt", LIMITS["txt"], f"{ident}.txt")
        _need(txt == (script + "\n").encode("utf-8"), f"{ident}.txt: transcript differs from the approved script")
        _need(files["txt"].get("sha256") == _sha(txt) and files["txt"].get("bytes") == len(txt),
              f"{ident}.txt: transcript digest differs")
        if review is not None:
            _need(clip.get("reviewRef") == review["record"]["clips"][ident].get("reviewRef"),
                  f"{ident}: library review reference differs from the reviewed record")
            try:
                expected = captions(clips[ident], review["record"]["clips"][ident].get("cues"), duration)
            except (ValueError, TypeError, KeyError) as exc:
                raise Invalid(f"{ident}: reviewed cues do not validate: {exc}") from None
            _need((library / f"{ident}.vtt").read_text(encoding="utf-8") == expected,
                  f"{ident}.vtt: library captions differ from the reviewed cues")
        else:
            words = []
            vtt = (library / f"{ident}.vtt").read_text(encoding="utf-8")
            for block in vtt.split("\n\n")[1:]:
                lines = block.split("\n")
                words.extend(lines[1].split() if len(lines) > 1 else [])
            _need(words == script.split(), f"{ident}.vtt: caption words differ from the approved script")

    if review is not None:
        record = review["record"]
        _need(manifest.get("version") == record.get("version") and
              manifest.get("language") == record.get("language") and
              manifest.get("presenterRevision") == record.get("presenterRevision") and
              manifest.get("authorizationRef") == record.get("authorizationRef"),
              "library manifest differs from the reviewed record")

    index = _build_index(raw, manifest, assets)
    return {"path": library, "raw": raw, "manifest": manifest, "sha256": _sha(raw),
            "assets": assets, "index": index, "indexSha256": _sha(index)}


def _build_index(manifest_raw, manifest, assets):
    blocks = {}
    for ident in EXPECTED:
        for extension in ("mp4", "jpg", "vtt"):
            name = f"{ident}.{extension}"
            blocks[name] = assets[name]["blocks"]
    index = {"schema": "ats.guide-index.v1", "manifest": manifest_raw.decode("utf-8"),
             "manifestSha256": _sha(manifest_raw), "blockBytes": BLOCK_BYTES, "blocks": blocks}
    raw = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _need(len(raw) <= INDEX_LIMIT, "reconstructed index exceeds the server limit")
    return raw


# ---------------------------------------------------------------------------
# Offline signature and the existing protected GHL upload receipt
# ---------------------------------------------------------------------------

def _public_key(public_key_file=None):
    _check_state_deps()
    if public_key_file:
        raw = _regular(public_key_file, 16384, "public key file")
        text = raw.decode("utf-8", errors="strict").strip()
    else:
        text = os.environ.get("ATS_MEDIA_PUBLIC_KEY", "").replace("\\n", "\n").strip()
    _need(text.startswith("-----BEGIN PUBLIC KEY-----"), "the pinned Ed25519 public key is not supplied")
    try:
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_public_key
        key = load_pem_public_key(text.encode("utf-8"))
        der = key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        _need(key.__class__.__name__ == "Ed25519PublicKey", "the pinned public key is not Ed25519")
    except Invalid:
        raise
    except Exception:
        raise Invalid("the pinned public key could not be parsed") from None
    return {"key": key, "text": text, "fingerprint": _sha(der)}


def validate_signing_receipt(receipt_path, lib, public_key, fingerprint_file=None):
    raw = _regular(receipt_path, 4096, "signing receipt")
    rec = _json(raw, "signing receipt")
    _need(set(rec) == {"ATS_MEDIA_INDEX_SHA256", "ATS_MEDIA_SIGNATURE"}, "signing receipt must contain only the two signed values")
    _need(_hash(rec["ATS_MEDIA_INDEX_SHA256"]), "signed index digest is invalid")
    _need(isinstance(rec["ATS_MEDIA_SIGNATURE"], str) and SIGNATURE.fullmatch(rec["ATS_MEDIA_SIGNATURE"]) is not None,
          "signed index signature is invalid")
    _need(rec["ATS_MEDIA_INDEX_SHA256"] == lib["indexSha256"],
          "signing receipt does not belong to this approved library")
    try:
        import base64
        public_key["key"].verify(base64.b64decode(rec["ATS_MEDIA_SIGNATURE"], validate=True), lib["index"])
    except Exception:
        raise Invalid("the signed index signature does not verify under the pinned public key") from None
    env_manifest = os.environ.get("ATS_MEDIA_MANIFEST_SHA256", "").strip()
    if env_manifest:
        _need(env_manifest == lib["sha256"], "ATS_MEDIA_MANIFEST_SHA256 differs from this library manifest")
    recorded = None
    if fingerprint_file:
        text = _regular(fingerprint_file, 4096, "public fingerprint record").decode("utf-8", errors="strict")
        found = set(m.group(0).lower() for m in re.finditer(r"[a-fA-F0-9]{64}", text))
        recorded = public_key["fingerprint"] in found
        _need(recorded, "the pinned public key does not match the recorded candidate fingerprint")
    return {"path": Path(receipt_path), "raw": raw, "record": rec,
            "fingerprint": public_key["fingerprint"], "fingerprintMatched": recorded}


def validate_protected_receipt(path, pre, lib, media_key_file=None, location_id=None):
    raw = _regular(path, 256 * 1024, "protected upload receipt")
    _need(_sha(raw) == pre["manifest"].get("protectedGhlReceiptSha256"),
          "protected upload receipt differs from the reviewed pre-release binding")
    receipt = _json(raw, "protected upload receipt")
    _need(receipt.get("mode") == "protected" and receipt.get("inventoryMatched") == 13 and not receipt.get("pending"),
          "protected upload receipt is not complete and reconciled")
    _need(ID.fullmatch(str(receipt.get("locationId", ""))) is not None, "protected receipt location is invalid")
    _need(ID.fullmatch(str(receipt.get("folderId", ""))) is not None, "protected receipt folder is invalid")
    _need(_hash(receipt.get("keyId")), "protected receipt key ID is invalid")
    _need(bool(location_id),
          "a protected receipt requires the verified media location id (pass --location-id or set ATS_GHL_MEDIA_LOCATION_ID)")
    _need(receipt.get("locationId") == location_id, "protected receipt belongs to a different media location")
    _need(bool(media_key_file),
          "a protected receipt requires the owner-only media key file to verify its key-ID binding")

    files = receipt.get("files")
    _need(isinstance(files, dict) and set(files) == {f"{ident}.mp4" for ident in EXPECTED},
          "protected receipt must cover the exact thirteen clips")
    ids, urls = set(), set()
    for name, row in files.items():
        _need(isinstance(row, dict), f"{name}: protected receipt row is missing")
        _need(_text(row.get("fileId")) and ID.fullmatch(row["fileId"]) is not None, f"{name}: file ID is invalid")
        _need(row["fileId"] not in ids, f"{name}: duplicate protected file ID")
        _need(_text(row.get("url")) and row["url"] not in urls, f"{name}: duplicate protected URL")
        ids.add(row["fileId"]); urls.add(row["url"])
        asset = lib["assets"][name] if lib is not None else pre["assets"][name]
        _need(row.get("bytes") == asset["bytes"] and row.get("sha256") == asset["sha256"],
              f"{name}: protected receipt differs from the reviewed media digest")
        _need(row["url"].endswith(".txt") and row["bytes"] <= 4 * 1024 * 1024,
              f"{name}: protected receipt is not an encrypted text object within the 4 MiB limit")
        matched = GHL_URL.match(row["url"])
        delivery = DELIVERY_URL.match(row["url"])
        _need((matched is not None and matched.group(1) == receipt["locationId"]) or
              (delivery is not None and delivery.group(1) == row["fileId"]),
              f"{name}: protected URL does not match the verified location or file ID")

    key_text = _media_key(media_key_file)
    _need(_sha(bytes.fromhex(key_text)) == receipt["keyId"],
          "the owner-only media key does not match the protected receipt key ID")
    return {"path": Path(path), "raw": raw, "receipt": receipt,
            "locationMatched": True, "keyIdMatched": True}


def _media_key(path):
    path = Path(path)
    try:
        info = path.lstat()
    except OSError:
        raise Invalid("media key file is missing") from None
    _need(stat.S_ISREG(info.st_mode) and not path.is_symlink(), "media key must be a regular file")
    _need(info.st_uid == os.getuid() and not (info.st_mode & 0o077), "media key file must be owner-only")
    _need(info.st_size <= 65, "media key file size is out of range")
    value = path.read_text(encoding="utf-8").strip()
    _need(HASH.fullmatch(value) is not None, "the media key has the wrong format")
    return value


def validate_pins(path, lib, receipt, public_key):
    raw = _regular(path, 4096, "registered pins file")
    pins = _json(raw, "registered pins file")
    expected = {"ATS_MEDIA_MANIFEST_SHA256", "ATS_MEDIA_INDEX_SHA256", "ATS_MEDIA_SIGNATURE", "ATS_MEDIA_PUBLIC_KEY"}
    _need(set(pins) == expected, "registered pins file must contain exactly the four media pins")
    _need(pins["ATS_MEDIA_MANIFEST_SHA256"] == lib["sha256"], "registered manifest pin differs from this library")
    _need(pins["ATS_MEDIA_INDEX_SHA256"] == receipt["record"]["ATS_MEDIA_INDEX_SHA256"],
          "registered index pin differs from the signing receipt")
    _need(pins["ATS_MEDIA_SIGNATURE"] == receipt["record"]["ATS_MEDIA_SIGNATURE"],
          "registered signature pin differs from the signing receipt")
    _need(pins["ATS_MEDIA_PUBLIC_KEY"].replace("\\n", "\n").strip() == public_key["text"],
          "registered public key pin differs from the pinned public key")
    return {"path": Path(path), "record": pins}


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------

def _quote(path):
    return shlex.quote(str(path)) if path else '"$PATH"'


def _report(pre_release, args):
    report = {
        "schema": READINESS_SCHEMA,
        "state": "awaiting-review",
        "blocked": False,
        "checks": [],
        "outstanding": [],
        "clips": {"expected": len(EXPECTED), "approved": 0, "pending": len(EXPECTED),
                  "changesRequested": 0, "rejected": 0, "other": 0},
        "next": None,
        "evidence": {"preReleaseSha256": None, "manifestSha256": None, "indexSha256": None,
                     "publicKeySha256": None, "protectedReceiptSha256": None,
                     "locationIdMatched": None, "keyIdMatched": None, "fingerprintMatched": None},
    }

    def check(ident, ok, detail):
        report["checks"].append({"id": ident, "ok": bool(ok), "detail": detail})
        if not ok:
            report["blocked"] = True

    try:
        pre = validate_pre_release(pre_release)
    except Invalid as exc:
        check("pre-release", False, str(exc))
        report["state"] = "blocked"
        return report, None, None, None, None, None, None
    check("pre-release", True, "13 clips: manifest, 39 media files, transcripts, captions and pending review match")
    report["evidence"]["preReleaseSha256"] = pre["sha256"]

    review = None
    review_path = getattr(args, "review", None)
    review_present = bool(review_path) and Path(review_path).exists()
    if review_present:
        try:
            review = validate_review(review_path, pre)
        except Invalid as exc:
            check("review", False, str(exc))
            report["state"] = "blocked"
            return report, pre, None, None, None, None, None
        report["clips"] = {"expected": len(EXPECTED), "approved": review["counts"][APPROVED],
                           "pending": review["counts"][PENDING],
                           "changesRequested": review["counts"][CHANGES],
                           "rejected": review["counts"][REJECTED], "other": review["counts"][OTHER]}
        complete = review["stage"] == "review-complete"
        check("review", True,
              f"review record validates: {review['counts'][APPROVED]}/13 clips approved; "
              f"{review['counts'][PENDING]} pending, {review['counts'][CHANGES]} changes requested, "
              f"{review['counts'][REJECTED]} rejected")
        if not complete:
            report["state"] = (review["stage"] if review["stage"] in ("changes-requested", "awaiting-owner-authorization")
                               else "awaiting-review")
            if review["counts"][PENDING] or review["counts"][OTHER]:
                report["outstanding"].append("independent review decision for every clip")
            if review["counts"][CHANGES] or review["counts"][REJECTED]:
                report["outstanding"].append("reviewer changes requested or rejected -- resolve before assembly")
            if not review["reviewerRef"]:
                report["outstanding"].append("independent reviewer reference (reviewerRef)")
            if not review["authorizationRef"]:
                report["outstanding"].append("owner distribution authorization reference (authorizationRef)")
            if review["counts"][APPROVED] == len(EXPECTED) and review["counts"][PENDING] == 0 and review["counts"][CHANGES] == 0 and review["counts"][REJECTED] == 0:
                report["outstanding"].append("review record top-level state is not approved")
            report["next"] = _next_for(report["state"], args, pre, review, None, None, None, None)
            return report, pre, review, None, None, None, None

    if review is None:
        report["state"] = "awaiting-review"
        if review_path:
            report["outstanding"].append("review record was not found at the supplied path; independent review has not been supplied")
        else:
            report["outstanding"].append("independent review record has not been supplied")
        report["next"] = _next_for(report["state"], args, pre, None, None, None, None, None)
        return report, pre, None, None, None, None, None

    library = None
    library_path = getattr(args, "library", None)
    library_present = bool(library_path) and Path(library_path).exists()
    if library_present:
        try:
            library = validate_library(library_path, pre, review)
        except Invalid as exc:
            check("library", False, str(exc))
            report["state"] = "blocked"
            return report, pre, review, None, None, None, None
        check("library", True, "approved manifest and 52 files match the reviewed record and staged pre-release")
        report["evidence"]["manifestSha256"] = library["sha256"]
        report["evidence"]["indexSha256"] = library["indexSha256"]
    else:
        report["state"] = "ready-to-assemble"
        report["next"] = _next_for("ready-to-assemble", args, pre, review, None, None, None, None)
        return report, pre, review, None, None, None, None

    public_key = None
    try:
        public_key = _public_key(getattr(args, "public_key_file", None))
        report["evidence"]["publicKeySha256"] = public_key["fingerprint"]
    except Invalid as exc:
        report["outstanding"].append(str(exc))

    receipt = None
    receipt_path = getattr(args, "signing_receipt", None)
    receipt_present = bool(receipt_path) and Path(receipt_path).exists()
    if receipt_present:
        if public_key is None:
            check("signing-receipt", False, "supply the pinned public key to verify the signing receipt")
            report["state"] = "blocked"
            return report, pre, review, library, None, None, None
        try:
            receipt = validate_signing_receipt(receipt_path, library, public_key,
                                               getattr(args, "fingerprint_file", None))
        except Invalid as exc:
            check("signing-receipt", False, str(exc))
            report["state"] = "blocked"
            return report, pre, review, library, None, None, None
        check("signing-receipt", True, "Ed25519 signature verifies over the reconstructed index and manifest pin")
        report["evidence"]["fingerprintMatched"] = receipt.get("fingerprintMatched")
        report["state"] = "ready-to-register"
        report["next"] = _next_for("ready-to-register", args, pre, review, library, receipt, None, public_key)
    else:
        report["state"] = "ready-to-sign"
        report["next"] = _next_for("ready-to-sign", args, pre, review, library, None, None, public_key)
        return report, pre, review, library, None, None, None

    protected = None
    protected_path = getattr(args, "protected_receipt", None)
    if protected_path and Path(protected_path).exists():
        try:
            protected = validate_protected_receipt(protected_path, pre, library,
                                                    getattr(args, "media_key_file", None),
                                                    getattr(args, "location_id", None) or os.environ.get("ATS_GHL_MEDIA_LOCATION_ID"))
        except Invalid as exc:
            check("protected-receipt", False, str(exc))
            report["state"] = "blocked"
            return report, pre, review, library, receipt, None, public_key
        check("protected-receipt", True, "13 existing encrypted uploads match the reviewed media; key ID binds to the owner-only key")
        report["evidence"]["protectedReceiptSha256"] = _sha(protected["raw"])
        report["evidence"]["locationIdMatched"] = protected["locationMatched"]
        report["evidence"]["keyIdMatched"] = protected.get("keyIdMatched")
        report["next"] = _next_for("ready-to-register", args, pre, review, library, receipt, protected, public_key)
    else:
        report["outstanding"].append("protected upload receipt (existing encrypted guides) not supplied")

    pins = None
    pins_path = getattr(args, "pins_file", None)
    if pins_path and Path(pins_path).exists():
        try:
            pins = validate_pins(pins_path, library, receipt, public_key)
        except Invalid as exc:
            check("registered-pins", False, str(exc))
            report["state"] = "blocked"
            return report, pre, review, library, receipt, protected, public_key
        check("registered-pins", True, "the four deployment pins match the signed release")
        # Pins alone do not prove the protected upload evidence or the verified
        # location. Enter 'registered' only after both validated.
        if protected is not None and protected.get("locationMatched") is True:
            report["state"] = "registered"
            report["next"] = _next_for("registered", args, pre, review, library, receipt, protected, public_key)
        else:
            report["state"] = "ready-to-register"
            if protected is None:
                report["outstanding"].append("registered pins present, but the protected upload receipt has not been validated")
            else:
                report["outstanding"].append("registered pins present, but the verified media location id has not been matched")
            report["next"] = _next_for("ready-to-register", args, pre, review, library, receipt, protected, public_key)

    report["_context"] = {"pre": pre, "review": review, "library": library, "receipt": receipt,
                          "protected": protected, "public_key": public_key}
    return report, pre, review, library, receipt, protected, public_key


def _next_for(state, args, pre, review, library, receipt, protected, public_key):
    """Return the exact next operator action for the current state."""
    if state == "awaiting-review":
        pre_dir = _quote(args.pre_release)
        return {"step": "independent-review", "owner": "independent reviewer",
                "detail": "Have the independent reviewer open the staged review page, assess every clip and save the completed review record to a new private path. Do not mark any check on the reviewer's behalf.",
                "command": f'python3 -B "$GUIDES/render_review.py" {pre_dir}'}
    if state == "changes-requested":
        return {"step": "resolve-review-changes", "owner": "independent reviewer",
                "detail": "The review record records changes requested or rejected clips. Resolve those decisions with the reviewer (and a new review round if needed); do not overwrite a reviewer decision.",
                "command": None}
    if state == "awaiting-owner-authorization":
        return {"step": "owner-distribution-decision", "owner": "owner",
                "detail": "All thirteen clips are approved by the reviewer. The owner must record the separate distribution authorization reference in the review record before approved assembly; the command must not infer it.",
                "command": None}
    if state == "ready-to-assemble":
        review_path = getattr(args, "review", None) or '"$REVIEWED"'
        library_path = getattr(args, "library", None) or '"$LIBRARY"'
        return {"step": "assemble-approved-library", "owner": "operator",
                "detail": "Assemble the approved library from the staged pre-release and the completed review record. Choose a new version directory.",
                "command": f'python3 -B "$GUIDES/guide_pipeline.py" assemble {_quote(args.pre_release)} {_quote(review_path)} {_quote(library_path)}'}
    if state == "ready-to-sign":
        library_path = getattr(args, "library", None) or '"$LIBRARY"'
        receipt_path = getattr(args, "signing_receipt", None) or '"$SIGNING_RECEIPT"'
        return {"step": "sign-offline", "owner": "release signer",
                "detail": "In the approved offline signing environment set ATS_MEDIA_MANIFEST_SHA256 to the manifest digest and ATS_MEDIA_PUBLIC_KEY to the independently pinned public key, then sign with the owner-only Ed25519 key. Choose a new receipt path.",
                "command": f'python3 -B "$GUIDES/guide_ghl_release.py" sign {_quote(library_path)} {_quote(receipt_path)} "$SIGNING_KEY"'}
    if state == "ready-to-register":
        library_path = getattr(args, "library", None) or '"$LIBRARY"'
        receipt_path = getattr(args, "signing_receipt", None) or '"$SIGNING_RECEIPT"'
        return {"step": "register-approved-catalog", "owner": "operator + provisioning database credential",
                "detail": "After the separate registration decision, set the four pins from the signing receipt and the verified media location. Reuse the existing protected GHL receipt and owner-only media key; do not upload again. Choose a new pins file path.",
                "command": f'python3 -B "$GUIDES/guide_ghl_release.py" register {_quote(library_path)} {_quote(receipt_path)} "$MEDIA/ghl/protected.json" "$MEDIA/ghl/media.key" --neon-owner-file "$PRIVATE_ADMIN_URL_FILE" --direct-host "$EXPECTED_DIRECT_HOST" --database "$EXPECTED_DATABASE" --pins-file "$PINS_FILE"'}
    if state == "registered":
        return {"step": "deployment-pins", "owner": "release operator",
                "detail": "The catalog row and sidecars are registered. Apply the four registered pins to the authorized runtime during the separate deployment phase; keep the previous approved pins for rollback.",
                "command": None}
    return None


def _handoff(report, args, pre, review, library, receipt, protected, public_key):
    return {
        "schema": HANDOFF_SCHEMA,
        "preReleaseSha256": pre["sha256"],
        "manifestSha256": library["sha256"],
        "indexSha256": receipt["record"]["ATS_MEDIA_INDEX_SHA256"],
        "signature": receipt["record"]["ATS_MEDIA_SIGNATURE"],
        "publicKeySha256": public_key["fingerprint"],
        "clipCount": len(EXPECTED),
        "assetCount": len(library["assets"]),
        "authorizationRefPresent": True,
        "reviewerRefPresent": bool(review["reviewerRef"]),
        "protectedReceiptSha256": _sha(protected["raw"]) if protected else None,
        "locationIdVerified": bool(protected and protected["locationMatched"]),
        "registered": report["state"] == "registered",
        "paths": {
            "preRelease": str(Path(args.pre_release).resolve()),
            "review": str(Path(args.review).resolve()) if getattr(args, "review", None) else None,
            "library": str(library["path"].resolve()),
            "signingReceipt": str(receipt["path"].resolve()),
            "protectedReceipt": str(protected["path"].resolve()) if protected else None,
            "mediaKeyFile": str(Path(args.media_key_file).resolve()) if getattr(args, "media_key_file", None) else None,
            "pinsFile": str(Path(args.pins_file).resolve()) if getattr(args, "pins_file", None) else None,
        },
    }


def _write_new(path, data):
    path = Path(path)
    _need(not path.exists() and not path.is_symlink(), "choose a new file for the report or handoff")
    parent = path.parent
    _need(parent.is_dir(), "report directory does not exist")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pre_release", type=Path, help="the staged indexable pre-release directory")
    parser.add_argument("--review", type=Path, help="the completed private review record")
    parser.add_argument("--library", type=Path, help="the assembled approved library directory")
    parser.add_argument("--signing-receipt", type=Path, help="the offline signing receipt JSON")
    parser.add_argument("--protected-receipt", type=Path, help="the existing protected GHL upload receipt")
    parser.add_argument("--media-key-file", type=Path, help="the owner-only 32-byte media key file (never printed)")
    parser.add_argument("--public-key-file", type=Path, help="the independently pinned Ed25519 public key PEM")
    parser.add_argument("--fingerprint-file", type=Path, help="the recorded candidate public fingerprint")
    parser.add_argument("--pins-file", type=Path, help="the four pins written after registration")
    parser.add_argument("--location-id", default=None, help="the verified media library location id (defaults to ATS_GHL_MEDIA_LOCATION_ID)")
    parser.add_argument("--report", type=Path, help="write the readiness report to this new private file")
    parser.add_argument("--handoff", type=Path, help="write the registration handoff to this new private file when signed")
    args = parser.parse_args(argv)

    report, pre, review, library, receipt, protected, public_key = _report(args.pre_release, args)

    if args.handoff:
        if report["state"] not in ("ready-to-register", "registered"):
            raise SystemExit("Handoff refused. The signed chain is not verified yet (state: " + report["state"] + ").")
        context = report.get("_context") or {}
        if not all(context.get(k) for k in ("pre", "review", "library", "receipt", "public_key")):
            raise SystemExit("Handoff refused. The signed chain is incomplete.")
        try:
            _write_new(args.handoff, _handoff(report, args, context["pre"], context["review"],
                                             context["library"], context["receipt"],
                                             context.get("protected"), context["public_key"]))
        except Invalid as exc:
            raise SystemExit(f"Handoff refused. {exc}")
    report.pop("_context", None)
    if args.report:
        try:
            _write_new(args.report, report)
        except Invalid as exc:
            raise SystemExit(f"Report refused. {exc}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 1 if report["blocked"] else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Invalid as exc:
        raise SystemExit(f"Guide readiness check refused. {exc}")
