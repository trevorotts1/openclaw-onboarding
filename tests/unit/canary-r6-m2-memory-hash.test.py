#!/usr/bin/env python3
"""R6-M2: live appends to specialty MEMORY.md never abort convert; tamper still fails.

Monique canary shape (roll-5 receipt): 8454 memory keys, exactly one
changed mid-run -- leadership-planning/master-orchestrator/MEMORY.md, a
non-moved specialty index a live session appended to while the converter
ran. The old guard compared full hashes and aborted rc=4
"memory hash changed during convert" on that append alone.

Cases (fixture box from test_wfc_core09_convert via the C1 harness, with
an extended stub modeled on canary-rerun-r2):

  liveappend  stub appends (not rewrites) to graphics/MEMORY.md on the
              first delete -> STATUS=consolidated, append survives.
  liveappend2 stub appends to graphics/memory/note.md -> consolidated.
  tamper      stub rewrites graphics/MEMORY.md wholesale -> rc=4 failed
              "memory hash changed", never consolidated (guard intact).
  moved       outside overwrite of a head file this run moved still
              fails rc=4 (C1 moved_hashes strictness preserved).
  noop        second run on a finished box still consolidates.

Run: python3 -I tests/unit/canary-r6-m2-memory-hash.test.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import test_canary_convert_finish as _c1  # noqa: E402


class R6M2MemoryHash(_c1.CanaryConvertFinish):
    """C1 harness with an append hook on agents.delete (gateway/delete stubs)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        exe = Path(cls.stub) / "openclaw"
        text = exe.read_text(encoding="utf-8")
        anchor = '        victim = os.environ.get("STUB_MUTATE_MEMORY") or ""\n'
        assert anchor in text, "stub anchor missing"
        hook = anchor + (
            '        app = os.environ.get("STUB_APPEND_MEMORY") or ""\n'
            "        if app:\n"
            '            with open(app, "a") as h:\n'
            '                h.write("live session append during convert\\n")\n'
        )
        exe.write_text(text.replace(anchor, hook, 1), encoding="utf-8")
        exe.chmod(0o755)

    def fresh2(self, name):
        return self.fresh("r6" + name)

    def graphics_memory(self, root):
        return (root / "workspace" / "departments" / "creative-media"
                / "graphics" / "MEMORY.md")

    def test_live_append_to_specialty_memory_consolidates(self):
        root = self.fresh2("liveappend")
        victim = self.graphics_memory(root)
        self.assertTrue(victim.is_file(), victim)
        proc = self.run_conv(root, {"STUB_APPEND_MEMORY": str(victim)})
        self.assert_consolidated(proc)
        self.assertIn("live session append during convert",
                      victim.read_text(encoding="utf-8"),
                      "live append was lost or rolled back")

    def test_live_append_to_memory_note_consolidates(self):
        root = self.fresh2("liveappend2")
        note = (root / "workspace" / "departments" / "creative-media"
                / "graphics" / "memory" / "note.md")
        self.assertTrue(note.is_file(), note)
        proc = self.run_conv(root, {"STUB_APPEND_MEMORY": str(note)})
        self.assert_consolidated(proc)
        self.assertIn("live session append during convert",
                      note.read_text(encoding="utf-8"))

    def test_wholesale_rewrite_still_fails(self):
        root = self.fresh2("tamper")
        victim = self.graphics_memory(root)
        proc = self.run_conv(root, {"STUB_MUTATE_MEMORY": str(victim)})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("STATUS=failed", proc.stdout)
        self.assertNotIn("STATUS=consolidated", proc.stdout)
        self.assertIn("memory hash changed", proc.stdout + proc.stderr)

    def test_moved_file_overwrite_still_fails(self):
        root = self.fresh2("moved")
        dept = root / "workspace" / "departments" / "creative-media"
        victim = dept / "MEMORY.md"
        (dept / ".department-container").unlink()
        victim.write_text(
            "# Creative Media\n<!-- CORE-05:BEGIN MEMORY -->\nstale index\n"
            "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
        proc = self.run_conv(root, {"STUB_MUTATE_MEMORY": str(victim)})
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        self.assertIn("memory hash changed", proc.stdout + proc.stderr)
        self.assertNotIn("STATUS=consolidated", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
