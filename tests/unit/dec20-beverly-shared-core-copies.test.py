#!/usr/bin/env python3
"""Beverly canary: department AGENTS.md that were byte copies of the workspace core.

Shape: the updater regenerated the workspace core AGENTS.md (a shipped block moved
to a playbook, version lines changed) and every department copy followed it. The
earlier core stays beside it as AGENTS.md.bak-<stamp>. Those copies are shipped
template changes, not client tails; client text in one copy must still FAIL.
Fixtures hold no client text.

Run: python3 -I tests/unit/dec20-beverly-shared-core-copies.test.py
"""
import importlib.util, unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("f4", Path(__file__).with_name("fable-f4-ready-check.test.py"))
F4 = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(F4)

BASE = "core baseline\n<!-- BEGIN SHIPPED-SECTION -->\nBIG PROJECT MODE block\nUPDATE PENDING v1\n"
NEW = "core regenerated\n<!-- BEGIN SHIPPED-SECTION -->\nUPDATE PENDING v2\n"


class SharedCore(unittest.TestCase):
    setUp, tearDown, run_tool, snap, verify = (F4.ReadyCheck.setUp, F4.ReadyCheck.tearDown, F4.ReadyCheck.run_tool,
                                             F4.ReadyCheck.snap, F4.ReadyCheck.verify)

    def depts(self):
        return sorted((self.root / "workspace" / "departments").glob("*/AGENTS.md"))

    def start(self, bak=True):
        ws = self.root / "workspace"
        (ws / "AGENTS.md").write_text(BASE)
        for f in self.depts(): f.write_text(BASE)
        before = self.snap("before.json")
        (ws / "AGENTS.md").write_text(NEW)
        if bak: (ws / "AGENTS.md.bak-20261220-044609").write_text(BASE)
        return before

    def test_copies_regenerated_with_kept_baseline_pass(self):
        before = self.start()
        for f in self.depts(): f.write_text(NEW)
        rc, out = self.verify(before)
        self.assertNotIn("client content tail", out, out)

    def test_without_kept_baseline_still_fails(self):
        before = self.start(bak=False)
        for f in self.depts(): f.write_text(NEW)
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    def test_client_text_in_one_copy_still_fails(self):
        before = self.start()
        for f in self.depts(): f.write_text(NEW)
        self.depts()[0].write_text(NEW + "client note: call the vendor on Fridays\n")
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)

    def test_client_text_at_snapshot_time_still_fails(self):
        ws = self.root / "workspace"
        (ws / "AGENTS.md").write_text(BASE)
        for f in self.depts(): f.write_text(BASE)
        self.depts()[0].write_text(BASE + "client note: call the vendor on Fridays\n")
        before = self.snap("before.json")
        (ws / "AGENTS.md").write_text(NEW)
        (ws / "AGENTS.md.bak-20261220-044609").write_text(BASE)
        for f in self.depts(): f.write_text(NEW)
        rc, out = self.verify(before)
        self.assertEqual(rc, 1, out); self.assertIn("client content tail", out)


if __name__ == "__main__":
    unittest.main()
