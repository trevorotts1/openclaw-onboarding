#!/usr/bin/env python3
"""DEC8 21-f: ``workforce_completion.py --check --json`` is read-only and truthful.

Fails on ``main``: there is no ``--check`` mode there, so the script treats
``--check`` as the state path, prints ``{"verified": ...}`` and exits 0 whatever
the build state says. Every case below reads the ``verdict`` key, which only the
read-only mode prints.

Cases:
  1. a complete fixture prints ``complete`` and exits 0;
  2. an incomplete fixture prints ``not-complete``, names the missing checks and
     exits 1;
  3. a path with no readable state prints ``unread`` and exits 2 (never a pass);
  4. nothing is written: the state file's bytes and the sha256 of every file in
     the fixture tree are identical before and after;
  5. ``--departments <tree>`` lists the tree's department folders.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from workforce_state import atomic_write, read  # noqa: E402
from workforce_completion import finalize, REQUIRED_CHECKS  # noqa: E402

SCRIPT = HERE / "workforce_completion.py"


def listing_sha(root):
    """sha256 over every path under root plus each file's own sha256."""
    entries = []
    for path in sorted(Path(root).rglob("*")):
        rel = str(path.relative_to(root))
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "dir"
        entries.append(rel + "\0" + digest)
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()


def run_check(*args):
    return subprocess.run([sys.executable, str(SCRIPT), "--check", "--json", *args],
                          capture_output=True, text=True, timeout=120)


class CompletionCheck(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.art = self.root / "company" / "departments"
        self.art.mkdir(parents=True)
        (self.art / "role.md").write_text("Current fixture role")
        self.state = self.root / "state.json"
        atomic_write(self.state, {"companyId": "fixture", "companySlug": "fixture",
                                  "interviewComplete": True, "interviewQc": {"status": "pass"},
                                  "interviewCompletedAt": "now", "roleLibraryStatus": "done",
                                  "sopLibraryStatus": "done", "commsAutomationStatus": "not-applicable",
                                  "departments": [{"slug": "engineering", "status": "done"}]})
        self.assertTrue(finalize(self.state, {k: 0 for k in REQUIRED_CHECKS}, self.art))

    def tearDown(self):
        self.temp.cleanup()

    def verdict(self, result):
        try:
            return json.loads(result.stdout)
        except ValueError:
            self.fail("not JSON: %r (stderr %r)" % (result.stdout, result.stderr))

    def test_complete_fixture_prints_complete_and_exits_zero(self):
        result = run_check(str(self.state))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.verdict(result)
        self.assertEqual(payload.get("verdict"), "complete")
        self.assertEqual(payload.get("missing"), [])
        self.assertEqual(payload.get("departments"), [{"id": "engineering", "status": "done"}])

    def test_incomplete_fixture_prints_not_complete_and_exits_one(self):
        atomic_write(self.state, dict(read(self.state), commsAutomationStatus="pending"))
        result = run_check(str(self.state))
        self.assertEqual(result.returncode, 1, result.stderr)
        payload = self.verdict(result)
        self.assertEqual(payload.get("verdict"), "not-complete")
        self.assertIn("communications", payload.get("missing"))

    def test_unread_is_never_a_pass(self):
        result = run_check(str(self.root / "absent-state.json"))
        self.assertEqual(result.returncode, 2, result.stderr)
        payload = self.verdict(result)
        self.assertEqual(payload.get("verdict"), "unread")
        self.assertTrue(payload.get("reason"))

    def test_writes_nothing(self):
        before = listing_sha(self.root)
        before_bytes = self.state.read_bytes()
        self.assertEqual(run_check(str(self.state)).returncode, 0)
        self.assertEqual(listing_sha(self.root), before)
        self.assertEqual(self.state.read_bytes(), before_bytes)

    def test_departments_tree_listing(self):
        tree = self.root / "departments-tree"
        (tree / "finance").mkdir(parents=True)
        (tree / "operations-delivery").mkdir()
        result = run_check(str(self.state), "--departments", str(tree))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = self.verdict(result)
        self.assertEqual([row["id"] for row in payload.get("departments")], ["finance", "operations-delivery"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
