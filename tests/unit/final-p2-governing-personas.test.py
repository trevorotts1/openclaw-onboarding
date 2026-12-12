#!/usr/bin/env python3
"""FINAL P2: ten core heads have governing-personas.md after convert.

Row P2 (FLEET-READY-REPO-FIXES-20261211.md): the ten new heads have no
``governing-personas.md`` on either box (Mac snapshot: 0 of 11 head folders;
Monique: 0 of 10). The generator ``generate-governing-personas.sh`` runs only
in the Skill 23 build; the converter never calls it. Prescription: convert
after head files (``_head_own_files`` / ``write_head_files`` call site) or
backfill for already-registered heads, per head folder.

This test builds the shared ``build_tree`` box with no governing file in any
head folder, converts, and proves:

* every shipped head folder now holds a valid governing file
  (``## Primary Persona`` present);
* two sampled departments carry their own specialty content
  (marketing-growth names marketing; finance-legal names billing AND
  legal — both specialties, via the shipped billing / legal-compliance
  library folders);
* a rerun is byte-idempotent (valid files never overwritten);
* a governing file deleted from a finished box is backfilled on rerun
  (existing-head path, not only new-head path);
* a client custom folder with a valid governing file stays byte-identical.

Run: python3 -I tests/unit/final-p2-governing-personas.test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]
EXPECTED_HEADS = [
    "creative-media", "customer-success", "finance-legal", "general",
    "leadership-planning", "marketing-growth", "operations-delivery",
    "personal-assistance", "quality-reliability", "sales-partnerships",
    "technology-automation",
]
CORE = {
    "AGENTS.md": "# Shared rules\n" + "shared core line\n" * 400,
    "TOOLS.md": "# Tools\n" + "tool line\n" * 200,
    "USER.md": "# User\n" + "user line\n" * 100,
}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FinalP2GoverningPersonas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="final-p2-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                    "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                    "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)

    def mac_shape(self, root):
        depts = Path(root) / "workspace" / "departments"
        for dept in EXPECTED_HEADS:
            for name, text in CORE.items():
                if not (depts / dept / name).exists():
                    (depts / dept / name).write_text(text, encoding="utf-8")
        for name, text in CORE.items():
            (Path(root) / "workspace" / name).write_text(text, encoding="utf-8")
        general_ws = depts / "operations-delivery" / "general-task"
        general_ws.mkdir(parents=True, exist_ok=True)
        for name, text in CORE.items():
            (general_ws / name).write_text(text, encoding="utf-8")
        custom = depts / "acme-print"
        custom.mkdir(parents=True, exist_ok=True)
        (custom / "governing-personas.md").write_text(
            "# Client custom governing\n\n## Primary Persona\n- **Name:** Client Own\n",
            encoding="utf-8")
        return depts, custom

    def test_convert_writes_governing_for_every_head_idempotent_and_backfills(self):
        root = self.fresh("convert")
        depts, custom = self.mac_shape(root)
        custom_before = (custom / "governing-personas.md").read_bytes()
        for dept in EXPECTED_HEADS:
            self.assertFalse((depts / dept / "governing-personas.md").exists(),
                             "fixture must start without governing file: %s" % dept)

        first = self.run_conv(root)
        out = first.stdout + first.stderr
        self.assertEqual(first.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        for dept in EXPECTED_HEADS:
            path = depts / dept / "governing-personas.md"
            self.assertTrue(path.is_file(), "governing missing after convert: %s" % dept)
            self.assertIn("## Primary Persona",
                          path.read_text(encoding="utf-8", errors="replace"))

        # Sample two department lists: each names its own specialties.
        marketing = (depts / "marketing-growth" / "governing-personas.md").read_text(encoding="utf-8")
        self.assertIn("## marketing", marketing)
        self.assertIn("Gary Halbert", marketing)
        finance = (depts / "finance-legal" / "governing-personas.md").read_text(encoding="utf-8")
        self.assertIn("## billing-finance", finance)
        self.assertIn("Profit First", finance)
        self.assertIn("## legal", finance)
        self.assertIn("Bryan Garner", finance)
        # Both specialties present, neither dropped: two Primary Persona
        # sections, and the composed file is comfortably over the size of
        # either specialty file alone (~2.9KB composed vs ~1.5KB billing-only).
        self.assertEqual(finance.count("## Primary Persona"), 2)
        self.assertGreater(len(finance.encode("utf-8")), 2500)

        self.assertEqual((custom / "governing-personas.md").read_bytes(), custom_before,
                         "custom department governing file was modified")

        before = {d: sha(depts / d / "governing-personas.md") for d in EXPECTED_HEADS}
        second = self.run_conv(root)
        out2 = second.stdout + second.stderr
        self.assertEqual(second.returncode, 0, out2)
        self.assertIn("STATUS=consolidated", out2)
        after = {d: sha(depts / d / "governing-personas.md") for d in EXPECTED_HEADS}
        self.assertEqual(before, after, "rerun changed governing bytes (not idempotent)")

        # Existing-head backfill: delete two on the finished box, rerun.
        for dept in ("creative-media", "sales-partnerships"):
            (depts / dept / "governing-personas.md").unlink()
        third = self.run_conv(root)
        out3 = third.stdout + third.stderr
        self.assertEqual(third.returncode, 0, out3)
        for dept in ("creative-media", "sales-partnerships"):
            path = depts / dept / "governing-personas.md"
            self.assertTrue(path.is_file(), "backfill missing: %s" % dept)
            self.assertIn("## Primary Persona",
                          path.read_text(encoding="utf-8", errors="replace"))
            self.assertEqual(sha(path), before[dept],
                             "backfilled bytes differ from first write: %s" % dept)


if __name__ == "__main__":
    unittest.main(verbosity=2)
