#!/usr/bin/env python3
"""Build or inspect the private, versioned guide library using only local files."""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from happywan import MODEL, prepare, sha256, text, token

HERE = Path(__file__).resolve().parent
SCRIPT_VERSION = "r2"
PACK_SCHEMA = "ad-to-text.guide-library.v1"
EXPECTED = ("offer", "audience", "goal", "line", "draft", "reply", "voice", "objection",
            "destination", "style", "review", "qualify", "sale")
LIMITS = {"mp4": 120 * 1024 * 1024, "jpg": 8 * 1024 * 1024, "vtt": 64 * 1024, "txt": 64 * 1024}
REVIEW_CHECKS = ("identity", "spokenMeaning", "timing", "framing", "captions", "rights")


def read_json(path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def scripts():
    source = read_json(HERE / "interview.r2.json")
    clips = source["steps"] + source["alternateDestination"]
    if source.get("contract") != "ad-to-text.v1" or tuple(clip["id"] for clip in clips) != EXPECTED:
        raise ValueError("Unexpected guide script library")
    return {clip["id"]: clip for clip in clips}


def file_in(directory, name, limit):
    path = directory / name
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Missing or unsuitable media file: {name}")
    return path


def file_digest(path):
    import hashlib
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def to_timestamp(milliseconds):
    seconds, millis = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{millis:03}"


def captions(clip, timed_cues, duration):
    """Render measured and reviewed timings, checking exact script words."""
    start = 0
    cue_words = []
    blocks = ["WEBVTT"]
    if not isinstance(timed_cues, list) or not timed_cues:
        raise ValueError("Provide reviewed, measured caption cues")
    for cue in timed_cues:
        left, right = cue["startMs"], cue["endMs"]
        label = text(cue["text"], "Caption text")
        if type(left) is not int or type(right) is not int or not start <= left < right <= duration:
            raise ValueError("Caption timing is out of order or outside the clip")
        if any(mark in label for mark in ("<", ">", "&")) or len(label.splitlines()) > 2:
            raise ValueError("Caption text must use one or two unstyled lines")
        start = right
        cue_words.extend(label.split())
        blocks.append(f"{to_timestamp(left)} --> {to_timestamp(right)}\n{label}")
    if cue_words != clip["script"].split():
        raise ValueError(f"Captions diverge from approved script: {clip['id']}")
    return "\n\n".join(blocks) + "\n"


def clip_review(review, clip, authorization):
    state = review.get("state") if isinstance(review, dict) else None
    if state != "approved":
        if state in ("changes-requested", "changes_requested", "rejected"):
            raise ValueError(f"{clip['id']} review decision is {state}; resolve it before approved assembly")
        raise ValueError(f"{clip['id']} is awaiting media review")
    text(review.get("reviewRef"), "Independent review receipt")
    text(review.get("taskId"), "Recorded provider task ID")
    if review.get("authorizationRef") != authorization or review.get("model") != MODEL:
        raise ValueError("Media review does not match the library’s approved production authority")
    if review.get("scriptSha256") != sha256(clip["script"].encode()):
        raise ValueError("Reviewed media was not bound to this script version")
    duration = review.get("durationMs")
    if type(duration) is not int or not 0 < duration <= 45_000:
        raise ValueError("Reviewed playback duration must be between 0 and 45 seconds")
    for key in REVIEW_CHECKS:
        if review.get("checks", {}).get(key) is not True:
            raise ValueError(f"Missing approved media check: {key}")
    return duration


def base_manifest(*, version, language, presenter, state):
    return {
        "schema": PACK_SCHEMA, "scriptRevision": SCRIPT_VERSION, "version": token(version, "Library version"),
        "language": token(language, "Language"), "presenterRevision": presenter,
        "model": MODEL, "state": state, "clips": {},
    }


def write_text_pack(output, version):
    manifest = base_manifest(version=version, language="en", presenter=None, state="text-only")
    output.mkdir(mode=0o700)
    for ident, clip in scripts().items():
        transcript = output / f"{ident}.txt"
        transcript.write_text(clip["script"] + "\n", encoding="utf-8")
        manifest["clips"][ident] = {"state": "text-only", "plannedSeconds": clip["seconds"],
                                    "scriptSha256": sha256(clip["script"].encode()), "transcriptSha256": file_digest(transcript)}
    write_json(output / "manifest.json", manifest)


def bind_staged_review(media, record, manifest):
    """Keep approval bound to the reviewed cut, production job and staged GHL inventory."""
    if not (media / "pre-release.json").exists() and "preReleaseSha256" not in record:
        return  # Other libraries may come from the generic production runner.
    source = file_in(media, "pre-release.json", 256 * 1024)
    staged = read_json(source)
    original = read_json(file_in(media, "review.json", 1024 * 1024))
    if (staged.get("schema") != "ad-to-text.guide-pre-release.v1" or
            staged.get("scriptRevision") != SCRIPT_VERSION or staged.get("providerModel") != MODEL or
            record.get("preReleaseSha256") != file_digest(source) or record.get("state") != "approved" or
            set(staged["clips"]) != set(EXPECTED) or set(original["clips"]) != set(EXPECTED) or
            record["presenterRevision"] != original["presenterRevision"] or
            record["language"] != "en" or any(staged[k] != record[k] for k in ("version", "language"))):
        raise ValueError("Review does not cover the exact staged library")
    text(record.get("reviewerRef"), "Independent reviewer")
    # The pending baseline in the pre-release must stay untouched. A reviewer
    # decision rewrites only the separate review record; it never edits the
    # staged pending review in place.
    if (original.get("state") != "pending" or original.get("authorizationRef") or
            any(entry.get("state") != "pending" or
                entry.get("checks") != dict.fromkeys(REVIEW_CHECKS, False)
                for entry in original["clips"].values())):
        raise ValueError("The staged pending review baseline is not intact")
    for ident, clip in record["clips"].items():
        cut = staged["clips"][ident]
        before = original["clips"][ident]
        text(clip.get("decidedAt"), "Independent review date")
        if (clip["taskId"] != cut["production"]["taskId"] or
                clip["durationMs"] != cut["durationMs"] or clip["scriptSha256"] != cut["scriptSha256"] or
                any(clip["mediaSha256"][ext] != cut["files"][ext]["sha256"] for ext in ("mp4", "jpg"))):
            raise ValueError(f"Review belongs to a different edit or production job for {ident}")
        if (clip["taskId"] != before.get("taskId") or clip["durationMs"] != before.get("durationMs") or
                clip["scriptSha256"] != before.get("scriptSha256") or
                clip["mediaSha256"] != before.get("mediaSha256")):
            raise ValueError(f"Review does not cover the exact staged cut for {ident}")
    # Commit the private receipt digest into the signed manifest without
    # disclosing any provider URLs, task IDs, operator names or credentials.
    manifest["preReleaseSha256"] = record["preReleaseSha256"]
    manifest["protectedGhlReceiptSha256"] = staged["protectedGhlReceiptSha256"]


def assemble(media, reviewed, output):
    if output.exists():
        raise ValueError("Choose a new version directory for immutable guide production")
    record = read_json(reviewed)
    authorization = text(record.get("authorizationRef"), "Library distribution authorization reference")
    presenter = token(record.get("presenterRevision"), "Presenter reference revision")
    manifest = base_manifest(version=record["version"], language=record["language"], presenter=presenter, state="approved")
    manifest["authorizationRef"] = authorization
    reviews = record.get("clips", {})
    if set(reviews) != set(EXPECTED):
        raise ValueError("Production review must include all thirteen clips")
    bind_staged_review(media, record, manifest)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".guide-") as temporary:
        staging = Path(temporary) / output.name
        staging.mkdir(mode=0o700)
        for ident, clip in scripts().items():
            review = reviews[ident]
            duration = clip_review(review, clip, authorization)
            transcript = clip["script"] + "\n"
            manifest["clips"][ident] = {
                "state": "approved", "durationMs": duration, "scriptSha256": review["scriptSha256"],
                "reviewRef": review["reviewRef"], "authorizationRef": authorization, "files": {},
            }
            for extension in ("mp4", "jpg"):
                name = f"{ident}.{extension}"
                reviewed_media = file_in(media, name, LIMITS[extension])
                if file_digest(reviewed_media) != review.get("mediaSha256", {}).get(extension):
                    raise ValueError(f"Reviewed media changed: {name}")
                shutil.copyfile(reviewed_media, staging / name)
            (staging / f"{ident}.txt").write_text(transcript, encoding="utf-8")
            (staging / f"{ident}.vtt").write_text(captions(clip, review["cues"], duration), encoding="utf-8")
            for extension, limit in LIMITS.items():
                path = file_in(staging, f"{ident}.{extension}", limit)
                actual_digest = file_digest(path)
                if extension in ("mp4", "jpg") and actual_digest != review["mediaSha256"][extension]:
                    raise ValueError("Media changed while packaging")
                manifest["clips"][ident]["files"][extension] = {"sha256": actual_digest, "bytes": path.stat().st_size}
        write_json(staging / "manifest.json", manifest)
        for item in staging.iterdir():
            item.chmod(0o600)
        staging.rename(output)


def approved_asset(library, ident, extension):
    """Resolve a private asset after checking library, provenance and bytes."""
    if ident not in EXPECTED or extension not in LIMITS:
        raise ValueError("Unknown guide asset")
    manifest = read_json(file_in(library, "manifest.json", 256 * 1024))
    if (manifest.get("schema"), manifest.get("scriptRevision"), manifest.get("state"), manifest.get("model")) != (
            PACK_SCHEMA, SCRIPT_VERSION, "approved", MODEL):
        raise ValueError("Guide metadata is unavailable or unapproved")
    token(manifest.get("version"), "Library version")
    token(manifest.get("presenterRevision"), "Presenter revision")
    token(manifest.get("language"), "Language")
    authorization = text(manifest.get("authorizationRef"), "Distribution authorization")
    clips = manifest.get("clips", {})
    if set(clips) != set(EXPECTED):
        raise ValueError("Incomplete guide library")
    clip = clips[ident]
    duration = clip.get("durationMs")
    if clip.get("state") != "approved" or type(duration) is not int or not 0 < duration <= 45_000:
        raise ValueError("Clip metadata is incomplete or unapproved")
    text(clip.get("reviewRef"), "Independent review receipt")
    if clip.get("authorizationRef") != authorization or clip.get("scriptSha256") != sha256(scripts()[ident]["script"].encode()):
        raise ValueError("Clip does not match the authorized guide")
    entry = clip.get("files", {}).get(extension, {})
    path = file_in(library, f"{ident}.{extension}", LIMITS[extension])
    if path.stat().st_size != entry.get("bytes") or file_digest(path) != entry.get("sha256"):
        raise ValueError("Guide file differs from approved library metadata")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="operation", required=True)
    text_pack = modes.add_parser("text-pack")
    text_pack.add_argument("output", type=Path)
    text_pack.add_argument("--version", default="r2-text")
    package = modes.add_parser("assemble")
    for argument in ("media", "reviewed", "output"):
        package.add_argument(argument, type=Path)
    asset = modes.add_parser("asset")
    asset.add_argument("library", type=Path)
    asset.add_argument("clip", choices=EXPECTED)
    asset.add_argument("extension", choices=LIMITS)
    handoff = modes.add_parser("prepare")
    handoff.add_argument("clip", choices=EXPECTED)
    for argument in ("approval", "mapping", "source", "output"):
        handoff.add_argument(argument, type=Path)
    args = parser.parse_args()
    if args.operation == "text-pack":
        write_text_pack(args.output, args.version)
    elif args.operation == "assemble":
        assemble(args.media, args.reviewed, args.output)
    elif args.operation == "asset":
        print(approved_asset(args.library, args.clip, args.extension))
    else:
        sources = read_json(args.source)
        request, job_key = prepare(scripts()[args.clip], read_json(args.approval), read_json(args.mapping), sources["imageUrl"], sources.get("audioUrl"))
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump({"jobKey": job_key, "request": request}, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


if __name__ == "__main__":
    main()
