#!/usr/bin/env python3
"""
test_install_md_named_files_exist.py -- static check that every file named in
58-podcast-production-engine/INSTALL.md exists in this tree. No box, no network.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_install_md_named_files_exist.py
"""

import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE_ROOT = HERE.parent.parent
REPO_ROOT = ENGINE_ROOT.parent
INSTALL = ENGINE_ROOT / "INSTALL.md"
NAMED_FILE_RE = re.compile(r"`([A-Za-z0-9_./-]+\.(?:py|sh|md|json))`")


class InstallDocNamedFilesTest(unittest.TestCase):
    def test_every_named_file_exists(self):
        text = INSTALL.read_text(encoding="utf-8")
        missing = []
        for rel in sorted(set(NAMED_FILE_RE.findall(text))):
            if not ((ENGINE_ROOT / rel).is_file() or (REPO_ROOT / rel).is_file()):
                missing.append(rel)
        self.assertEqual(missing, [])

    def test_missing_guard_script_is_not_named(self):
        text = INSTALL.read_text(encoding="utf-8")
        self.assertNotIn("guard-no-anthropic-runtime.py", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
