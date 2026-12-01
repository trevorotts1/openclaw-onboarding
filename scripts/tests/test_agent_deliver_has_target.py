#!/usr/bin/env python3
"""Lint: every `openclaw agent ... --deliver` call must also name where the reply goes.

`--deliver` alone cannot work out a chat id on a session that has no stored
delivery route. With best-effort delivery on, the run still exits 0, so the caller
believes the message arrived when it did not. A call must carry --reply-to (or --to).

Run: python3 scripts/tests/test_agent_deliver_has_target.py   Exit 0 clean, 1 on a violation.
"""
import pathlib
import re
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CALL = re.compile(r"openclaw\s+agent\b")
DELIVER = re.compile(r"--deliver(?![-\w])")
TARGET = re.compile(r"--reply-to\b|--to\b")


def violations(text):
    """Line numbers of logical lines that deliver without a target."""
    out = []
    logical = re.sub(r"\\\n", " ", text)
    for i, line in enumerate(logical.split("\n"), 1):
        if CALL.search(line) and DELIVER.search(line) and not TARGET.search(line):
            out.append((i, line.strip()[:120]))
    return out


class DeliverNeedsTarget(unittest.TestCase):
    def test_lint_discriminates(self):
        self.assertTrue(violations("openclaw agent --message x --deliver"))
        self.assertTrue(violations("openclaw agent \\\n  --deliver --channel telegram"))
        self.assertFalse(violations(
            "openclaw agent --deliver --reply-channel telegram --reply-to 1"))
        self.assertFalse(violations("openclaw agent --message x"))
        self.assertFalse(violations("owner_approval.py request --deliver telegram"))

    def test_repo_has_no_blind_deliver(self):
        files = subprocess.run(
            ["git", "ls-files", "*.sh", "*.md", "*.py", "*.txt"],
            cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
        bad = []
        for rel in files:
            if not rel or "/tests/" in rel or "/checks/" in rel or "test_" in rel:
                continue
            path = ROOT / rel
            if not path.is_file():
                continue
            for line_no, line in violations(path.read_text(errors="ignore")):
                bad.append("%s:%d: %s" % (rel, line_no, line))
        self.assertEqual(bad, [], "openclaw agent --deliver without --reply-to:\n" + "\n".join(bad))


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
