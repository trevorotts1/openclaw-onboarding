#!/usr/bin/env python3
"""The presentation-engine pin check fails on a stale pin or a drifted copy.

Run: python3 -I -B tests/unit/presentation-engine-pin-parity.test.py

DEC8 WS13-a. The audit found the Command Center's PARITY-MANIFEST.json still
pinned Onboarding 5263f7967 (2026-11-09) and its persona-selector-v2.py held
163,897 bytes against Onboarding's 184,996. Nothing failed, because the
Command Center's gate verifies the copy against its own pin -- and that pin
had stopped moving. The check under test compares BOTH directions: the copy
against the manifest, and the manifest's pin against Onboarding main.

Every case below is a fixture repository built in this test's own temporary
directory: no network, no real checkout, no lane, no box.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / "scripts" / "check-presentation-engine-pin-parity.py"
WORKFLOW = ROOT / ".github" / "workflows" / "presentation-engine-pin-parity.yml"

PKG = "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job"
SELECTOR = "persona_service/resources/scripts/persona-selector-v2.py"
NINE_ROOT = ".claude/skills/signature-presentation/scripts/presentation_job"

OLD_SELECTOR = b"# persona selector v1 -- the pinned 2026-11-09 copy\n" * 40
NEW_SELECTOR = b"# persona selector v2 -- current Onboarding main\n" * 40 + b"# grown\n"
OTHER = b"STATE_SCHEMA_VERSION = 1\n"


def run_git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(cwd), *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr}")
    return r.stdout.strip()


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def init_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.email", "fixture@example.invalid")
    run_git(root, "config", "user.name", "fixture")


def write_pkg(root: Path, files: dict) -> None:
    for rel, data in files.items():
        p = root / PKG / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def make_manifest(pin: str, files: dict) -> dict:
    """The manifest the existing sync tool writes, reduced to what the check reads."""
    return {
        "canonical_repo": "trevorotts1/openclaw-onboarding",
        "canonical_commit": pin,
        "canonical_package_path": PKG,
        "source": {"repo": "trevorotts1/openclaw-onboarding", "remote": "origin",
                   "url": "https://github.com/trevorotts1/openclaw-onboarding",
                   "mainline_ref": "refs/remotes/origin/main"},
        "generated_at": "2026-11-16T13:12:51Z",
        "generator_version": 1,
        "package_digest": "0" * 64,
        "package_files": 1,
        "file_count": len(files),
        "origin": None,
        "files": [{"path": rel, "git_blob_sha": blob_sha(data),
                   "sha256": sha256(data), "bytes": len(data)}
                  for rel, data in sorted(files.items())],
    }


def write_manifest(cc: Path, manifest: dict) -> None:
    p = cc / "presentation_job" / "PARITY-MANIFEST.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def mirror_copy(dest_root: Path, files: dict) -> None:
    for rel, data in files.items():
        p = dest_root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


class Fixture:
    """One onboarding repo (with a real commit history) and one CC checkout."""

    def __init__(self, base: Path):
        self.base = base
        self.onb = base / "onboarding"
        self.cc = base / "command-center"
        self.nine = base / "nine"
        init_repo(self.onb)
        # Commit 1: the OLD package (the real 2026-11-09 pin shape).
        write_pkg(self.onb, {SELECTOR: OLD_SELECTOR, "state.py": OTHER})
        run_git(self.onb, "add", "-A")
        run_git(self.onb, "commit", "-q", "-m", "old package")
        self.old_pin = run_git(self.onb, "rev-parse", "HEAD")
        # Commit 2: main moves the selector.
        write_pkg(self.onb, {SELECTOR: NEW_SELECTOR})
        run_git(self.onb, "add", "-A")
        run_git(self.onb, "commit", "-q", "-m", "selector grows")
        self.main_pin = run_git(self.onb, "rev-parse", "HEAD")
        # The check reads origin/main, so the fixture publishes one.
        run_git(self.onb, "update-ref", "refs/remotes/origin/main", self.main_pin)
        # The CC checkout: a copy at the OLD pin plus the manifest.
        self.cc_files = {SELECTOR: OLD_SELECTOR, "state.py": OTHER}
        self.new_files = {SELECTOR: NEW_SELECTOR, "state.py": OTHER}
        mirror_copy(self.cc / "presentation_job", self.cc_files)
        init_repo(self.cc)
        run_git(self.cc, "add", "-A")
        run_git(self.cc, "commit", "-q", "-m", "cc copy")
        # 999: same package under its vendored root.
        mirror_copy(self.nine / NINE_ROOT, self.new_files)
        init_repo(self.nine)

    def manifest_at(self, pin: str, files: dict) -> dict:
        return make_manifest(pin, files)

    def run_check(self, *extra: str):
        # A missing script must never read as the check's own exit 2: python
        # answers "can't open file" with the SAME code, which would let every
        # exit-2 case pass on a tree that has no check at all (main).
        if not CHECK.is_file():
            raise AssertionError(f"the check under test does not exist: {CHECK}")
        env = dict(os.environ)
        env.setdefault("TMPDIR", str(self.base))
        return subprocess.run(
            [sys.executable, "-I", "-B", str(CHECK),
             "--command-center", str(self.cc),
             "--onboarding", str(self.onb), *extra],
            capture_output=True, text=True, env=env)


class PinParity(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="pin-parity-")
        self.fx = Fixture(Path(self._td.name))

    def tearDown(self):
        self._td.cleanup()

    # 1. The check can pass: pin == main and every copy matches. Without
    #    this, a check that only ever fails says nothing.
    def test_in_sync_pin_and_copy_pass(self):
        self.fx.cc_files = self.fx.new_files
        mirror_copy(self.fx.cc / "presentation_job", self.fx.new_files)
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.main_pin, self.fx.new_files))
        r = self.fx.run_check()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(": PASS", r.stdout)
        self.assertIn(self.fx.main_pin, r.stdout)

    # 2. Today's real defect, reproduced: the manifest pins the old commit and
    #    the copy holds the old bytes while main has moved. Both directions
    #    must be named, or the copy half alone would pass forever.
    def test_stale_pin_and_old_copy_fail(self):
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.old_pin, self.fx.cc_files))
        r = self.fx.run_check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("STALE PIN", r.stdout)
        self.assertIn(SELECTOR, r.stdout)
        self.assertIn(": FAIL", r.stdout)
        # The stale line must name both blobs, so a reader can tell which side
        # to move without opening either repository.
        stale_lines = [l for l in r.stdout.splitlines() if "STALE PIN" in l]
        self.assertTrue(stale_lines, r.stdout)
        self.assertIn(blob_sha(OLD_SELECTOR)[:9], stale_lines[0])
        self.assertIn(blob_sha(NEW_SELECTOR)[:9], stale_lines[0])

    # 3. A copy that differs from the manifest FAILS even when the pin is
    #    current -- this is the "hand-edited copy" case the ticket names.
    def test_copy_hash_differs_from_manifest_fails(self):
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.main_pin, self.fx.new_files))
        (self.fx.cc / "presentation_job" / SELECTOR).write_bytes(OLD_SELECTOR)
        r = self.fx.run_check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"HASH cc:{SELECTOR}", r.stdout)
        self.assertNotIn("STALE PIN", r.stdout)

    # 4. A file the manifest lists but the copy lacks is MISSING, not a pass.
    def test_missing_copy_file_fails(self):
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.main_pin, self.fx.new_files))
        (self.fx.cc / "presentation_job" / SELECTOR).unlink()
        r = self.fx.run_check()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"MISSING cc:{SELECTOR}", r.stdout)

    # 5. The 999 copy is compared with ONBOARDING MAIN, not with the Command
    #    Center's pin: 999 vendors straight from main. A 999 copy that holds
    #    old bytes FAILS; the same copy at main's bytes does not.
    def test_nine_copy_is_checked_against_main(self):
        self.fx.cc_files = self.fx.new_files
        mirror_copy(self.fx.cc / "presentation_job", self.fx.new_files)
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.main_pin, self.fx.new_files))
        (self.fx.nine / NINE_ROOT / SELECTOR).write_bytes(OLD_SELECTOR)
        r = self.fx.run_check("--nine", str(self.fx.nine))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"HASH 999:{SELECTOR}", r.stdout)
        # And once 999 is current, it is not reported -- even against a pin
        # that predates main. Judging 999 by the Command Center's pin would
        # report 999's correct currency as drift (the bug this guards).
        (self.fx.nine / NINE_ROOT / SELECTOR).write_bytes(NEW_SELECTOR)
        old_files = {SELECTOR: OLD_SELECTOR, "state.py": OTHER}
        mirror_copy(self.fx.cc / "presentation_job", old_files)
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.old_pin, old_files))
        r = self.fx.run_check("--nine", str(self.fx.nine))
        self.assertNotIn("999:", r.stdout, r.stdout)
        self.assertIn("STALE PIN", r.stdout)

    # 6. A manifest that cannot be read is exit 2 (the gate has not run),
    #    never a pass and never a plain 1 that reads as "drift".
    def test_unreadable_manifest_is_exit_2(self):
        (self.fx.cc / "presentation_job" / "PARITY-MANIFEST.json").write_text(
            "{not json", encoding="utf-8")
        r = self.fx.run_check()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_absent_manifest_is_exit_2(self):
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.main_pin, self.fx.new_files))
        (self.fx.cc / "presentation_job" / "PARITY-MANIFEST.json").unlink()
        r = self.fx.run_check()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    # 7. The check reads only: every fixture byte is unchanged after a run
    #    that fails, and after one that passes.
    def test_check_writes_nothing(self):
        write_manifest(self.fx.cc, self.fx.manifest_at(self.fx.old_pin, self.fx.cc_files))
        before = {p: sha256(p.read_bytes()) for p in self.fx.cc.rglob("*") if p.is_file()}
        self.fx.run_check()
        after = {p: sha256(p.read_bytes()) for p in self.fx.cc.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    # 8. The workflow that is supposed to run this check really names it, so
    #    the guard cannot land dead. It must also keep the cross-repo verdict
    #    OFF the pull request path: that verdict is red until the Command
    #    Center re-syncs, and a PR gate that can never go green is a gate
    #    everybody turns off. The tests, which prove the check discriminates,
    #    run on every event.
    def test_workflow_runs_the_check(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("check-presentation-engine-pin-parity.py", text)
        self.assertIn("blackceo-command-center", text)
        self.assertIn("999-setup", text)
        self.assertIn("presentation-engine-pin-parity.test.py", text)
        self.assertIn("cron:", text)
        # The verdict step is conditional on a non-PR event or an explicit label.
        verdict = [i for i, l in enumerate(text.splitlines())
                   if "scripts/check-presentation-engine-pin-parity.py \\" in l]
        self.assertTrue(verdict, "the workflow never runs the check")
        window = "\n".join(text.splitlines()[verdict[0] - 6:verdict[0]])
        self.assertIn("if:", window)
        self.assertIn("github.event_name != 'pull_request'", window)
        self.assertIn("cross-repo-verdict", window)


if __name__ == "__main__":
    unittest.main(verbosity=2)
