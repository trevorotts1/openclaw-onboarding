#!/usr/bin/env python3
"""Unit test: scripts/cc-pin-follow.py decides correctly and moves all seven pins.

The Command Center pin lives in seven checked places (cc-compat.json, the
release-cohort pair + its sources block, three doc tokens and the CC_PIN literal
in cc-runtime-preflight). Nothing followed a new CC tag, so the pin moved only
when a human noticed. cc-pin-follow.py is that follow-up; this suite pins its
behaviour in throwaway temp repos, with no writes outside them. One test does
reach the public Command Center tag list (the --apply refusal needs to prove the
remote has no such tag):

  * --check with a FAKE newer tag decides "newer" and writes NOTHING;
  * --check with a tag equal to (or older than) pinnedTag decides "current";
  * --apply refuses a tag the remote does not carry (cc_sha is never a guess);
  * an unrecognised pinnedTag value is refused, not "bumped";
  * MUTATION PROOF: with the comparison forced to "not newer" in a throwaway copy,
    the real decision=newer above stops happening — so that decision is the
    comparison doing the work, not a constant.

The --apply path is proven end to end by the workflow itself (and by
tests/unit/cc-runtime-preflight.test.py, which asserts all seven sites agree and
the pinned tag is a real annotated tag on the remote).

Run: python3 tests/unit/cc-pin-follow.test.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent.parent
_SCRIPT = _REPO_ROOT / "scripts" / "cc-pin-follow.py"

_PINNED = "v1.2.3"
_FAKE_NEW = "v9.9.9"
_MIN = "v1.0.0"


def _run(*args, script=None):
    return subprocess.run([sys.executable, str(script or _SCRIPT), *args],
                          capture_output=True, text=True, timeout=60)


def _make_repo(tmp_path: Path, pinned: str = _PINNED) -> None:
    """A minimal tree: a valid cc-compat.json plus the companion files whose
    tokens must agree with it."""
    (tmp_path / "shared-utils").mkdir()
    shutil.copy2(_REPO_ROOT / "shared-utils" / "cc_compat.py",
                 tmp_path / "shared-utils" / "cc_compat.py")
    (tmp_path / "scripts").mkdir()
    for helper in ("pin-cc-tag.py", "roll-release-cohort.py"):
        shutil.copy2(_REPO_ROOT / "scripts" / helper, tmp_path / "scripts" / helper)
    (tmp_path / "docs").mkdir()
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "cc-compat.json").write_text(json.dumps({
        "schemaVersion": 1,
        "onboardingVersion": "v9.9.9",
        "commandCenter": {"minVersion": _MIN, "maxVersion": None,
                          "repo": "trevorotts1/blackceo-command-center",
                          "pinnedTag": pinned},
    }, indent=2) + "\n", encoding="utf-8")
    (tmp_path / "release-cohort.json").write_text(json.dumps({
        "onb_sha": "a" * 40, "cc_sha": "b" * 40,
        "onb_version": "v9.9.9", "cc_version": pinned, "contract": "1.1.0",
    }, indent=2) + "\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        f"> **v9.9.9 - note.** Paired Command Center: **{pinned}**.\n", encoding="utf-8")
    (tmp_path / "DIRECT-TO-AGENT-UPDATE-MESSAGE.md").write_text(
        f"This release pairs with Command Center {pinned}. Notes.\n", encoding="utf-8")
    (tmp_path / "docs" / "interview-launch-recovery.md").write_text(
        f"Paired releases: onboarding v9.9.9 / Command Center {pinned}. Notes.\n",
        encoding="utf-8")
    (tmp_path / "tests" / "unit" / "cc-runtime-preflight.test.py").write_text(
        f"CC_FLOOR = '{_MIN}'\nCC_PIN = '{pinned}'\n", encoding="utf-8")


def _tokens(tmp_path: Path):
    """Every site the script is supposed to keep in lockstep."""
    compat = json.loads((tmp_path / "cc-compat.json").read_text(encoding="utf-8"))
    return {
        "pinnedTag": compat["commandCenter"]["pinnedTag"],
        "README": re.search(r"Paired Command Center: \*\*(v\d+\.\d+\.\d+)\*\*",
                            (tmp_path / "README.md").read_text(encoding="utf-8")).group(1),
        "DTA": re.search(r"pairs with Command Center (v\d+\.\d+\.\d+)",
                         (tmp_path / "DIRECT-TO-AGENT-UPDATE-MESSAGE.md")
                         .read_text(encoding="utf-8")).group(1),
        "ILR": re.search(r"/ Command Center (v\d+\.\d+\.\d+)",
                         (tmp_path / "docs" / "interview-launch-recovery.md")
                         .read_text(encoding="utf-8")).group(1),
        "CC_PIN": re.search(r"CC_PIN = '(v\d+\.\d+\.\d+)'",
                            (tmp_path / "tests" / "unit" / "cc-runtime-preflight.test.py")
                            .read_text(encoding="utf-8")).group(1),
    }


class ScriptExists(unittest.TestCase):
    def test_script_exists(self):
        self.assertTrue(_SCRIPT.is_file(), "scripts/cc-pin-follow.py is missing")


class CheckMode(unittest.TestCase):
    def test_fake_newer_tag_decides_newer_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            before = {p: (tmp / p).read_bytes() for p in (
                "cc-compat.json", "release-cohort.json", "README.md",
                "DIRECT-TO-AGENT-UPDATE-MESSAGE.md",
                "docs/interview-launch-recovery.md",
                "tests/unit/cc-runtime-preflight.test.py")}
            r = _run("--repo-root", str(tmp), "--check", "--newest", _FAKE_NEW)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("decision=newer", r.stdout)
            self.assertIn("(dry run", r.stdout)
            for rel, raw in before.items():
                self.assertEqual((tmp / rel).read_bytes(), raw, f"{rel} was written by --check")

    def test_equal_or_older_tag_decides_current(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            for tag in (_PINNED, "v1.0.0"):
                with self.subTest(tag=tag):
                    r = _run("--repo-root", str(tmp), "--check", "--newest", tag)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn("decision=current", r.stdout)
                    self.assertEqual(set(_tokens(tmp).values()), {_PINNED})

    def test_major_bump_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            r = _run("--repo-root", str(tmp), "--check", "--newest", _FAKE_NEW)
            self.assertIn("major bump : YES", r.stdout)

    def test_check_mode_cannot_pass_vacuously(self):
        """MUTATION PROOF: force the comparison to "never newer" in a throwaway
        copy and the decision=newer above disappears — the real one is the
        comparison working, not a constant."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            copy = tmp / "mutated.py"
            src = _SCRIPT.read_text(encoding="utf-8")
            mutated = src.replace(
                "newer = _semver(newest) > _semver(pinned)",
                "newer = False  # mutation: comparison disabled")
            self.assertNotEqual(src, mutated, "mutation site not found — the test is stale")
            copy.write_text(mutated, encoding="utf-8")
            r = _run("--repo-root", str(tmp), "--check", "--newest", _FAKE_NEW, script=copy)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("decision=current", r.stdout)
            self.assertNotIn("decision=newer", r.stdout)


class ApplyRefusals(unittest.TestCase):
    def test_apply_refuses_a_tag_the_remote_does_not_carry(self):
        """cc_sha must be a proven peel. A fake tag is refused, and NOTHING is
        written — the pin is never left naming a tag that does not exist."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            r = _run("--repo-root", str(tmp), "--apply", "--newest", _FAKE_NEW)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("has no tag", r.stderr)
            self.assertEqual(set(_tokens(tmp).values()), {_PINNED})

    def test_bad_pinned_tag_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp, pinned="latest")
            r = _run("--repo-root", str(tmp), "--check", "--newest", _FAKE_NEW)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("not vX.Y.Z", r.stderr)

    def test_bad_newest_argument_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            r = _run("--repo-root", str(tmp), "--check", "--newest", "8.0.3")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("--newest must be vX.Y.Z", r.stderr)

    def test_apply_and_check_are_mutually_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            _make_repo(tmp)
            r = _run("--repo-root", str(tmp), "--check", "--apply", "--newest", _FAKE_NEW)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class WorkflowTriggersCi(unittest.TestCase):
    """GUARD (ONB-PINBOT): the default GITHUB_TOKEN never starts other workflows,
    so the bump PR got no CI and the batch merger waited forever (#4119). The
    workflow must either use PIN_FOLLOW_TOKEN for the push and PR, or explicitly
    dispatch the PR workflows on the bump branch."""

    _WF = _SCRIPT.parent.parent / ".github" / "workflows" / "cc-pin-follow.yml"

    def _text(self):
        return self._WF.read_text(encoding="utf-8")

    def test_pat_is_used_for_push_and_pr(self):
        s = self._text()
        self.assertIn("token: ${{ secrets.PIN_FOLLOW_TOKEN || github.token }}", s)
        self.assertIn("GH_TOKEN: ${{ secrets.PIN_FOLLOW_TOKEN || github.token }}", s)

    def test_fallback_dispatches_ci_on_the_bump_branch(self):
        s = self._text()
        self.assertRegex(s, r"(?m)^\s+actions: write\b")
        self.assertIn("gh workflow run", s)
        self.assertIn("--ref cc-pin-bump", s)
        self.assertIn("PIN_FOLLOW_TOKEN != ''", s)

    def test_dispatch_step_runs_after_pr_step_and_only_for_real_runs(self):
        s = self._text()
        pr = s.index("gh pr create")
        step = s.index("Start CI on the bump branch")
        self.assertGreater(step, pr)
        tail = s[step:]
        self.assertIn("steps.decide.outputs.newer == 'true' && !inputs.dry_run", tail)

    def test_schedule_has_a_redundant_trigger(self):
        crons = re.findall(r'(?m)^\s+- cron: "([^"]+)"', self._text())
        self.assertGreaterEqual(len(crons), 2, crons)


if __name__ == "__main__":
    unittest.main(verbosity=2)
