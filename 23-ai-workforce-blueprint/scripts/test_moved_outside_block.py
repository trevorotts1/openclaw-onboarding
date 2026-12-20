#!/usr/bin/env python3
"""Beverly prevent: a moved file that later changes INSIDE a CORE-05 machine block
still passes via moved_hashes_outside; any outside change, forged marker, or an
old receipt without the field behaves as before.  Run: python3 -I test_moved_outside_block.py"""
import hashlib, importlib.util, shutil, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def load():
    spec = importlib.util.spec_from_file_location("conv_mob", str(HERE / "core-company-convert.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


BASE = "# Soul\n\nclient words\n"
BLOCK = "\n<!-- CORE-05:BEGIN SCOPE-SOUL -->\nscope v1\n<!-- CORE-05:END SCOPE-SOUL -->\n"


class T(unittest.TestCase):
    def setUp(self):
        self.cc = load()
        self.tmp = Path(tempfile.mkdtemp(prefix="mob-")); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.f = self.tmp / "agents" / "a" / "SOUL.md"; self.f.parent.mkdir(parents=True)
        self.f.write_text(BASE + BLOCK)
        self.rc = {}
        self.cc._record_moved(self.rc, [str(self.f)], None, self.tmp / "agents")
        self.rc["files_moved"] = [str(self.f)]

    def ok(self, rc=None):
        return self.cc._moved_digests_ok(rc or self.rc, None, self.tmp / "agents")[0]

    def test_recorded_and_untouched(self):
        self.assertTrue(self.rc["moved_hashes_outside"]); self.assertTrue(self.ok())

    def test_change_inside_block_passes(self):
        self.f.write_text(BASE + BLOCK.replace("scope v1", "scope v2 longer"))
        self.assertTrue(self.ok())

    def test_change_outside_refuses(self):
        self.f.write_text(BASE + "client edit\n" + BLOCK.replace("scope v1", "v2"))
        self.assertFalse(self.ok())

    def test_forged_marker_refuses(self):
        forged = BASE + BLOCK.replace("scope v1", "v2") + "x <!-- CORE-05:BEGIN EVIL --> stolen client text\n"
        self.f.write_text(forged)
        self.assertFalse(self.ok())

    def test_old_receipt_unchanged(self):
        old = {k: v for k, v in self.rc.items() if k != "moved_hashes_outside"}
        self.f.write_text(BASE + BLOCK.replace("scope v1", "v2"))
        self.assertFalse(self.ok(old))
        self.f.write_text(BASE + BLOCK)
        self.assertTrue(self.ok(old))


if __name__ == "__main__":
    unittest.main()
