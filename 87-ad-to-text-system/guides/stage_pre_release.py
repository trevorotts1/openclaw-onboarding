#!/usr/bin/env python3
"""Collect existing guide assets and production references for independent review."""
from __future__ import annotations

import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile

from guide_pipeline import EXPECTED, LIMITS, SCRIPT_VERSION, file_digest, file_in, read_json, scripts, write_json
from happywan import MODEL, sha256, token


CHECKS = ("identity", "spokenMeaning", "timing", "framing", "captions", "rights")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def production_reference(production, binding, row, clip, script_hash, grant, edit):
    key, library, authorization, credits, task, status = row
    approval = binding["row"]["approval"]
    token(key, "Provider job key")
    require(binding["jobKey"] == key and isinstance(task, str) and task.strip() and status == "success",
            f"Reconcile saved production job for {clip}")
    require((library, authorization, approval["presenterRevision"]) ==
            (grant["version"], grant["authorizationRef"], grant["presenterRevision"]) and
            (approval["clipId"], approval["scriptSha256"], approval["model"], approval["authorizationRef"],
             approval["plannedSeconds"], approval["maxCredits"]) ==
            (clip, script_hash, MODEL, authorization, edit["presenterSeconds"], credits),
            f"Production reservation differs from the edit for {clip}")
    recovered = read_json(production / key / "recovered.json")
    submitted = read_json(production / key / "submission.json")
    require((recovered["jobKey"], recovered["clipId"], recovered["taskId"], recovered["authorizationRef"],
             recovered["scriptSha256"], recovered["model"]) == (key, clip, task, authorization, script_hash, MODEL) and
            (submitted["task_id"], submitted["model_id"], submitted["adapter"], submitted["adapter_mode"]) ==
            (task, MODEL, "74-kie-live-adapter", "active"), f"Provider receipts differ for {clip}")
    return {"jobKey": key, "taskId": task, "library": library, "authorizationRef": authorization,
            "photoAuthorizationRef": approval["sourceApprovalRef"],
            "voiceAuthorizationRef": approval["voiceAuthorizationRef"],
            "presenterSeconds": edit["presenterSeconds"], "reservedCredits": credits,
            "reportedCredits": recovered["creditsConsumed"]}


def expected_account(path):
    # Independent owner-only configuration, never infer the account from the receipt.
    require(path.is_absolute() and path.resolve(strict=True) == path,
            "Use an absolute owner-only expected-account file")
    parent, info = path.parent.stat(), path.lstat()
    require(stat.S_ISDIR(parent.st_mode) and stat.S_ISREG(info.st_mode) and
            parent.st_uid == info.st_uid == os.getuid() and info.st_nlink == 1 and
            not (parent.st_mode & 0o077) and not (info.st_mode & 0o077) and info.st_size <= 8192,
            "Use an owner-only expected-account file")
    expected = read_json(path)
    require(isinstance(expected, dict) and set(expected) == {"locationId", "locationName"} and
            all(isinstance(v, str) and v and v.strip() == v for v in expected.values()),
            "Provide the exact expected account identity")
    return expected


def stage(media, account_path, output, temporary_root):
    require(not output.exists() and not output.is_symlink(), "Choose a new pre-release directory")
    production = media / "pass-1"
    masters = media / "guides-480p"
    drafts = media / "caption-drafts"
    ledger = production / "guide-tasks.sqlite"
    protected_path = media / "ghl" / "protected.json"
    receipt_bytes = protected_path.read_bytes()
    protected = json.loads(receipt_bytes)
    account = read_json(account_path)
    expected_path = os.environ.get("ATS_GUIDE_EXPECTED_ACCOUNT_FILE")
    require(expected_path, "Set ATS_GUIDE_EXPECTED_ACCOUNT_FILE to the independently verified account pin")
    require(Path(expected_path).resolve() != account_path.resolve(),
            "Expected account pin must be separate from the account record")
    expected = expected_account(Path(expected_path))
    clips = scripts()
    videos = {f"{clip}.mp4" for clip in clips}
    require(account["locationName"] == expected["locationName"] and
            account["locationId"] == expected["locationId"] == protected["locationId"] and
            protected["mode"] == "protected" and protected["inventoryMatched"] == len(clips) and
            not protected.get("pending") and set(protected["files"]) == videos,
            "Protected media receipt does not cover the independently specified library")
    review = read_json(drafts / "review.json")
    require(review["state"] == "pending" and not review["authorizationRef"] and
            set(review["clips"]) == set(clips), "Use the complete pending caption draft")
    grant = read_json(production / "directions.json")["grant"]
    review["presenterRevision"] = grant["presenterRevision"]
    timeline = read_json(media / "timed" / "timeline.json")
    manifest = {"schema": "ad-to-text.guide-pre-release.v1", "state": "pending-independent-review",
                "scriptRevision": SCRIPT_VERSION, "version": review["version"], "language": review["language"],
                "mediaOwner": account["locationName"], "providerModel": MODEL,
                "protectedGhlReceiptSha256": sha256(receipt_bytes), "clips": {}}
    with (production / "production.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        require(not any(production.glob("guide-tasks.sqlite-*")), "Resolve the private production journal first")
        with closing(sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            rows = db.execute("SELECT job_key,library,authorization,credits,task_id,status FROM guide_tasks").fetchall()
    require(len(rows) == len(clips), "Reconcile the thirteen saved guide reservations")
    reservations = {row[0]: row for row in rows}
    seen = set()
    with tempfile.TemporaryDirectory(prefix="skill87-media-", dir=temporary_root) as staging_dir:
        staging = Path(staging_dir) / "pre-release"
        staging.mkdir(mode=0o700)
        for clip, script in clips.items():
            script_hash = sha256(script["script"].encode())
            pending = review["clips"][clip]
            edit = read_json(masters / f"{clip}.json")
            require(pending["state"] == "pending" and not any(pending.get(key) for key in
                    ("reviewRef", "authorizationRef", "taskId")) and
                    pending["checks"] == dict.fromkeys(CHECKS, False), f"Use the pending review draft for {clip}")
            require(pending["model"] == MODEL and edit["clip"] == clip and
                    pending["scriptSha256"] == edit["scriptSha256"] == timeline[clip]["scriptSha256"] == script_hash and
                    pending["durationMs"] == edit["seconds"] * 1000 == timeline[clip]["duration"] * 1000 and
                    pending["mediaSha256"] == edit["mediaSha256"], f"Media sources differ for {clip}")
            binding = read_json(production / (clip + ".bind.json"))
            key = binding["jobKey"]
            require(key in reservations and key not in seen, f"Resolve the unique production reservation for {clip}")
            seen.add(key)
            provenance = production_reference(production, binding, reservations[key], clip, script_hash, grant, edit)
            pending["taskId"] = provenance["taskId"]
            files = {}
            for extension in ("mp4", "jpg", "vtt", "txt"):
                name = f"{clip}.{extension}"
                target = staging / name
                if extension == "txt":
                    target.write_text(script["script"] + "\n", encoding="utf-8")
                else:
                    source = drafts if extension == "vtt" else masters
                    shutil.copyfile(file_in(source, name, LIMITS[extension]), target)
                digest = file_digest(target)
                size = target.stat().st_size
                if extension in ("mp4", "jpg"):
                    require(digest == pending["mediaSha256"][extension], f"Copied media differs for {name}")
                if extension == "mp4":
                    staged = protected["files"][name]
                    require((staged["sha256"], staged["bytes"]) == (digest, size) and
                            staged["url"].endswith(".txt"), f"Protected receipt differs for {name}")
                files[extension] = {"sha256": digest, "bytes": size}
            manifest["clips"][clip] = {"durationMs": pending["durationMs"], "scriptSha256": script_hash,
                                        "production": provenance, "files": files}
        write_json(staging / "review.json", review)
        write_json(staging / "pre-release.json", manifest)
        for path in staging.iterdir():
            path.chmod(0o600)
        staging.rename(output)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("media", "account", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    root = Path(os.environ["ROOT"]).resolve(strict=True)
    tmp = Path(os.environ["TMPDIR"]).resolve(strict=True)
    expected_path = os.environ.get("ATS_GUIDE_EXPECTED_ACCOUNT_FILE")
    require(expected_path, "Set ATS_GUIDE_EXPECTED_ACCOUNT_FILE to the independently verified account pin")
    paths = [args.media, args.account, Path(expected_path), args.output, tmp]
    require(root.stat().st_dev != Path("/").stat().st_dev and
            all(path.resolve().is_relative_to(root) for path in paths), "Source portable.sh from the portable project")
    stage(args.media, args.account, args.output, tmp)
    print(f"Assembled {len(EXPECTED)} guides and their sidecars for independent review.")


if __name__ == "__main__":
    main()
