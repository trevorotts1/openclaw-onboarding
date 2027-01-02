#!/usr/bin/env python3
"""
test_install_podcast_department_heartbeat.py -- static contract test for the
heartbeat file name in install-podcast-department.sh. No live box, no root.

The shared scaffold writes HEARTBEAT.md in the workspace, so the runtime dir
file list must use the same extensioned name in both the materialize step and
the --verify check, and the installer must never delete an old extensionless
HEARTBEAT copy.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_install_podcast_department_heartbeat.py
"""

import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
REPO_ROOT = SCRIPTS.parent.parent
INSTALLER = SCRIPTS / "install-podcast-department.sh"
SCAFFOLD = REPO_ROOT / "32-command-center-setup" / "scripts" / "scaffold-agent-files.sh"
EXPECTED = 'RUNTIME_FILES="AGENTS.md IDENTITY.md SOUL.md MEMORY.md HEARTBEAT.md"'


class InstallerHeartbeatNameTest(unittest.TestCase):
    def setUp(self):
        self.text = INSTALLER.read_text(encoding="utf-8")

    def test_both_runtime_file_lists_name_heartbeat_md(self):
        self.assertEqual(self.text.count(EXPECTED), 2)

    def test_no_extensionless_heartbeat_reference_remains(self):
        self.assertEqual(re.findall(r"HEARTBEAT(?!\.md)", self.text), [])

    def test_old_wrongly_named_copy_is_not_deleted(self):
        for line in self.text.splitlines():
            if "HEARTBEAT" in line:
                self.assertNotRegex(line, r"\brm\b|\bunlink\b")

    def test_shared_scaffold_writes_heartbeat_md(self):
        self.assertIn("HEARTBEAT.md", SCAFFOLD.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
