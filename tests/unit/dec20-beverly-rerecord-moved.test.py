#!/usr/bin/env python3
"""Beverly canary: --rerecord-moved re-records a moved file's digest only on proof.

Shape: a converter-written block inside SOUL.md lost one name by Trevor's order,
so the recorded digest never matches again. The operator pipes the earlier text
on stdin; the tool refuses unless that text hashes to the recorded digest and
differs from the live file only inside machine blocks. Fixtures hold no client text.

Run: python3 -I tests/unit/dec20-beverly-rerecord-moved.test.py
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "23-ai-workforce-blueprint" / "scripts" / "core-company-convert.py"

BLOCK = "<!-- CORE-05:BEGIN SCOPE-SOUL -->\nowns: alpha%s\n<!-- CORE-05:END SCOPE-SOUL -->\n"
TAIL = "\nclient-written line\n"
PRIOR = "# Soul\n" + BLOCK % ", removed-name" + TAIL
LIVE = "# Soul\n" + BLOCK % "" + TAIL


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Rerecord(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "openclaw.json").write_text("{}")
        self.soul = self.root / "workspace" / "departments" / "marketing" / "SOUL.md"
        self.soul.parent.mkdir(parents=True)
        self.soul.write_text(LIVE)
        self.receipt = self.root / "workspace" / ".core-company-convert.receipt.json"
        self.write_receipt(sha(PRIOR))

    def tearDown(self):
        self.tmp.cleanup()

    def write_receipt(self, digest):
        self.receipt.write_text(json.dumps({
            "files_moved": [str(self.soul)],
            "moved_hashes": {str(self.soul): digest, "marketing/SOUL.md": digest}}))

    def run_tool(self, prior, reason="test reason", path=None):
        args = [sys.executable, "-I", str(TOOL), "--root", str(self.root),
                "--rerecord-moved", str(path or self.soul), "--prior-bytes", "-"]
        if reason is not None:
            args += ["--reason", reason]
        return subprocess.run(args, input=prior, capture_output=True, text=True)

    def test_authorized_edit_inside_block_rerecords(self):
        proc = self.run_tool(PRIOR)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = json.loads(self.receipt.read_text())
        self.assertEqual(set(rc["moved_hashes"].values()), {sha(LIVE)})
        row = rc["moved_rerecorded"][0]
        self.assertEqual((row["old"], row["new"], row["reason"]), (sha(PRIOR), sha(LIVE), "test reason"))
        self.assertEqual(self.soul.read_text(), LIVE)  # content untouched

    def refused(self, proc):
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertNotIn("moved_rerecorded", json.loads(self.receipt.read_text()))

    def test_wrong_earlier_text_refused(self):
        self.refused(self.run_tool(PRIOR + "x"))

    def test_change_outside_block_refused(self):
        self.soul.write_text(LIVE + "client added this\n")
        self.refused(self.run_tool(PRIOR))

    def test_other_change_inside_block_refused(self):
        self.soul.write_text("# Soul\n" + BLOCK % ", removed-nane" + TAIL)  # substituted, not removed
        self.refused(self.run_tool(PRIOR))

    def test_text_added_inside_block_refused(self):
        self.soul.write_text("# Soul\n" + BLOCK % ", removed-name, added-name" + TAIL)
        self.refused(self.run_tool(PRIOR))

    def test_reason_required(self):
        self.refused(self.run_tool(PRIOR, reason=None))

    def test_unrecorded_file_refused(self):
        other = self.soul.with_name("OTHER.md")
        other.write_text(LIVE)
        self.refused(self.run_tool(PRIOR, path=other))


if __name__ == "__main__":
    unittest.main()
