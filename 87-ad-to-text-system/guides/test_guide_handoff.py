"""Deferred B1 registration coverage using synthetic files and no network."""
import os
from pathlib import Path
import tempfile
import unittest

from guide_ghl_release import neon_owner, central_root
from render_review import media_root
from guide_pipeline import EXPECTED, REVIEW_CHECKS, bind_staged_review, file_digest, write_json


class Handoff(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.owner = self.base / "synthetic-url"
        self.endpoint = "ep-example.us-east-1.aws.neon.tech"
        self.url = "postgresql://placeholder:test@" + self.endpoint + "/sample"
        self.owner.write_text(self.url + "?sslmode=require&channel_binding=require")
        self.owner.chmod(0o600)

    def test_explicit_roots_stay_within_private_project(self):
        central = self.base / "custom-central"
        (central / "tools").mkdir(parents=True)
        (central / "tools/publish-media.ts").write_text("synthetic")
        media = self.base / "private" / "custom-media"
        media.mkdir(parents=True)
        self.assertEqual(central_root(self.base, str(central)), central)
        self.assertEqual(media_root(self.base, str(media)), media)
        for fn, candidate in ((central_root, str(self.base.parent)),
                              (media_root, str(central)), (media_root, "relative")):
            with self.assertRaises((ValueError, OSError)): fn(self.base, candidate)
        link = self.base / "media-link"
        link.symlink_to(media, target_is_directory=True)
        with self.assertRaises(ValueError): media_root(self.base, str(link))

    def test_direct_database_only(self):
        self.assertEqual(neon_owner(self.owner, self.endpoint, "sample"), self.url)
        for host, database in [(self.endpoint, "other"), ("ep-other.us-east-1.aws.neon.tech", "sample"),
                               ("ep-example-pooler.us-east-1.aws.neon.tech", "sample")]:
            with self.assertRaises(ValueError):
                neon_owner(self.owner, host, database)
        for suffix in ("?sslmode=disable", "?sslmode=require&sslmode=disable", "?options=unexpected"):
            self.owner.write_text(self.url + suffix)
            with self.assertRaises(ValueError):
                neon_owner(self.owner, self.endpoint, "sample")
        self.owner.write_text(self.url)
        self.owner.chmod(0o644)
        with self.assertRaises(ValueError):
            neon_owner(self.owner, self.endpoint, "sample")

    def test_private_receipt_and_review_binding(self):
        staged = {"schema": "ad-to-text.guide-pre-release.v1", "scriptRevision": "r2", "language": "en",
                  "version": "synthetic", "providerModel": "happywan/video", "protectedGhlReceiptSha256": "d"*64,
                  "clips": {}}
        # stage_pre_release.py writes the untouched pending baseline to
        # pre-release/review.json (state pending, no authorization, all checks
        # unset). The reviewer's approved export is a separate record and must
        # never rewrite that baseline in place.
        def pending_baseline():
            return {"language": "en", "version": "synthetic", "presenterRevision": "fixture",
                    "state": "pending", "authorizationRef": "",
                    "clips": {ident: {"state": "pending", "taskId": ident, "durationMs": 15000,
                        "scriptSha256": "a"*64, "mediaSha256": {"mp4": "b"*64, "jpg": "c"*64},
                        "checks": dict.fromkeys(REVIEW_CHECKS, False)} for ident in EXPECTED}}
        review = {"language": "en", "version": "synthetic", "presenterRevision": "fixture",
                  "state": "approved", "reviewerRef": "test-reviewer", "clips": {}}
        for ident in EXPECTED:
            staged["clips"][ident] = {"production": {"taskId": ident}, "durationMs": 15000,
                "scriptSha256": "a"*64, "files": {"mp4": {"sha256": "b"*64}, "jpg": {"sha256": "c"*64}}}
            review["clips"][ident] = {"taskId": ident, "durationMs": 15000, "scriptSha256": "a"*64,
                "decidedAt": "2026-01-01T00:00:00Z", "mediaSha256": {"mp4": "b"*64, "jpg": "c"*64}}
        original = self.base / "pre-release.json"
        write_json(original, staged)
        write_json(self.base / "review.json", pending_baseline())
        review["preReleaseSha256"] = file_digest(original)
        manifest = {}
        bind_staged_review(self.base, review, manifest)
        self.assertEqual(manifest, {"preReleaseSha256": file_digest(original), "protectedGhlReceiptSha256": "d"*64})
        for target, key, change in [(review, "state", "pending"), (review, "reviewerRef", ""),
                                     (review["clips"]["sale"], "taskId", "another"),
                                     (review["clips"]["qualify"]["mediaSha256"], "mp4", "e"*64)]:
            prior, target[key] = target[key], change
            with self.assertRaises(ValueError):
                bind_staged_review(self.base, review, {})
            target[key] = prior
        # Approval supplied in the staged baseline (the stale fixture error)
        # or a mutated pending baseline must be refused by the baseline guard.
        approved_baseline = pending_baseline()
        approved_baseline["state"] = "approved"
        write_json(self.base / "review.json", approved_baseline)
        with self.assertRaisesRegex(ValueError, "The staged pending review baseline is not intact"):
            bind_staged_review(self.base, review, {})
        authorized_baseline = pending_baseline()
        authorized_baseline["authorizationRef"] = "owner-approved"
        write_json(self.base / "review.json", authorized_baseline)
        with self.assertRaisesRegex(ValueError, "The staged pending review baseline is not intact"):
            bind_staged_review(self.base, review, {})
        mutated_baseline = pending_baseline()
        mutated_baseline["clips"]["offer"]["checks"]["identity"] = True
        write_json(self.base / "review.json", mutated_baseline)
        with self.assertRaisesRegex(ValueError, "The staged pending review baseline is not intact"):
            bind_staged_review(self.base, review, {})
        write_json(self.base / "review.json", pending_baseline())
        staged["protectedGhlReceiptSha256"] = "e"*64
        write_json(original, staged)
        with self.assertRaises(ValueError):
            bind_staged_review(self.base, review, {})
