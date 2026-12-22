#!/usr/bin/env python3
"""Dec 22 U20: the moved-file digest proof accepts an append-only agent note.

    python3 -I tests/unit/dec22-u20-followup.test.py

Beverly Grandison's box: --apply refused departments/marketing-growth/MEMORY.md
("moved file digest mismatch") because the live agent appended a dated note
after the move and the CORE-05 blocks were regenerated. The recorded
outside-blocks digest is still the exact prefix of the live outside-blocks
text, so no client byte was lost. The proof accepts that append-only change,
rebaselines the receipt, and still refuses a deletion or edit.

  U20.1  append-only: machine blocks regenerated + lines appended after them
         passes; moved_hashes takes the new digest for every key, outside[new]
         is recorded, moved_rebaselined has why "append-only change" with the
         old digest kept; a second pass is a no-op.
  U20.2  control: a deleted client line still fails mismatch, no rebaseline.
  U20.3  control: edited client text (not a prefix) still fails mismatch.
  U20.4  control: unchanged file passes with no rebaseline, and a machine-block
         regeneration with unchanged client text passes with no rebaseline.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import core_files  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / "core-company-convert.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONV = _load("u20_conv")

MEM_V1 = ("<!-- CORE-05:BEGIN MEMORY -->\n"
          "# Head Of Marketing Growth - memory index\n"
          "Read first.\n"
          "<!-- CORE-05:END MEMORY -->\n")
SCOPE_V1 = ("<!-- CORE-05:BEGIN SCOPE-MEMORY -->\n"
            "owns: marketing-growth\n"
            "<!-- CORE-05:END SCOPE-MEMORY -->\n")
CLIENT = "client note line\n"
RECORDED = MEM_V1 + "\n" + SCOPE_V1 + "\n" + CLIENT
MEM_V2 = MEM_V1.replace("Read first.", "Read first (regenerated).")
SCOPE_V2 = SCOPE_V1.replace("owns: marketing-growth", "owns: marketing-growth (2026-12-22)")
APPENDED = ("\n## 2026-12-22 - Card b23f4cc2 (Book Writer - tmp.*)\n"
            "- Appended by the marketing-growth agent after the move.\n")
LIVE = MEM_V2 + "\n" + SCOPE_V2 + "\n" + CLIENT + APPENDED


def sha(text):
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha256(text).hexdigest()


class U20AppendOnlyMovedDigest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dec22-u20-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.box = CONV.Box(self.tmp)
        self.depts = self.tmp / "workspace" / "departments"
        self.depts.mkdir(parents=True)
        self.agents = self.tmp / "agents"
        self.agents.mkdir(parents=True)
        self.mem = self.depts / "marketing-growth" / "MEMORY.md"
        self.mem.parent.mkdir(parents=True)

    def receipt(self, live_text):
        self.mem.write_text(live_text, encoding="utf-8")
        digest = sha(RECORDED)
        outside = core_files.outside_digest(RECORDED)
        self.assertIsNotNone(outside)
        return {
            "files_moved": [str(self.mem)],
            "moved_hashes": {str(self.mem): digest, "marketing-growth/MEMORY.md": digest},
            "moved_hashes_outside": {digest: outside},
        }, digest

    def test_append_only_rebaselines_and_records_new_digest(self):
        rec, old = self.receipt(LIVE)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        new = sha(LIVE)
        self.assertNotEqual(new, old)
        self.assertEqual(set(rec["moved_hashes"].values()), {new})
        self.assertEqual(rec["moved_hashes_outside"][new], core_files.outside_digest(LIVE))
        row = rec["moved_rebaselined"][0]
        self.assertEqual(row["why"], "append-only change")
        self.assertEqual(row["old"], [old])
        self.assertEqual(row["new"], new)
        # flushed to disk, and a second pass is a no-op (no duplicate row)
        on_disk = json.loads(self.box.receipt.read_text(encoding="utf-8"))
        self.assertEqual(set(on_disk["moved_hashes"].values()), {new})
        ok2, why2 = CONV._moved_digests_ok(on_disk, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok2, why2), (True, ""))
        self.assertEqual(len(on_disk["moved_rebaselined"]), 1)

    def test_deleted_client_line_still_fails(self):
        live = MEM_V2 + "\n" + SCOPE_V2 + "\n" + APPENDED
        rec, old = self.receipt(live)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertFalse(ok)
        self.assertIn("moved file digest mismatch", why)
        self.assertFalse(rec.get("moved_rebaselined"))
        self.assertEqual(set(rec["moved_hashes"].values()), {old})

    def test_edited_client_text_still_fails(self):
        live = (MEM_V2 + "\n" + SCOPE_V2 + "\n"
                + CLIENT.replace("client note line", "client note EDITED") + APPENDED)
        rec, old = self.receipt(live)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertFalse(ok)
        self.assertIn("moved file digest mismatch", why)
        self.assertFalse(rec.get("moved_rebaselined"))
        self.assertEqual(set(rec["moved_hashes"].values()), {old})

    def test_unchanged_and_machine_only_files_pass_without_rebaseline(self):
        rec, old = self.receipt(RECORDED)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        self.assertNotIn("moved_rebaselined", rec)
        self.assertEqual(set(rec["moved_hashes"].values()), {old})

        rec2, old2 = self.receipt(MEM_V2 + "\n" + SCOPE_V2 + "\n" + CLIENT)
        ok2, why2 = CONV._moved_digests_ok(rec2, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok2, why2), (True, ""))
        self.assertNotIn("moved_rebaselined", rec2)
        self.assertEqual(set(rec2["moved_hashes"].values()), {old2})


if __name__ == "__main__":
    unittest.main(verbosity=2)
