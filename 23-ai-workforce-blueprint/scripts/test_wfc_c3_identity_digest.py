#!/usr/bin/env python3
"""C3 (fleet roll, Dec 17 revision 3): a moved IDENTITY.md rewritten by the
converter suite keeps its recorded digest; a change by another writer fails.

The converter records each head's own files in the receipt's ``moved_hashes``
and its moved-file proof fails when one changes later.  The suite rewrites a
head's IDENTITY.md itself (core_files.py appends the ROLE-CARD span; the
converter's repair appends SCOPE-IDENTITY), so when that step rewrites a file
it already recorded, the recorded digest moves with it.

  role-card  convert -> core_files --apply appends ROLE-CARD -> convert again
             is still STATUS=consolidated.
  recorded   recorded digest is the CORE-05-only bytes (before SCOPE-IDENTITY
             was appended) -> core_files adds ROLE-CARD -> convert re-appends
             SCOPE-IDENTITY and reads STATUS=consolidated.
  external   another writer changes the moved IDENTITY.md -> core_files does
             not update its digest -> the converter fails the proof with
             "moved file digest mismatch".

Run: python3 -I test_wfc_c3_identity_digest.py
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERTER = HERE / "core-company-convert.py"
CORE_FILES = HERE / "core_files.py"

sys.path.insert(0, str(HERE))
from test_wfc_core09_convert import build_tree  # noqa: E402
from test_canary_convert_finish import STUB, CANONICAL_JOBS  # noqa: E402


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class IdentityDigestSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="c3-identity-digest-"))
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
        jobs = self.stub / "jobs.json"
        jobs.write_text(json.dumps(CANONICAL_JOBS, indent=2), encoding="utf-8")
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        # Shaped folders + the board a real box carries (prove 3/5/9);
        # copytree of the base does not carry the sibling board along.
        from test_core_ceo_routing import make_cc_db
        from test_r1_retired_folders import make_agent_folder
        make_cc_db(dst)
        for aid in json.loads((dst / "openclaw.json").read_text())["agents"]["entries"]:
            if aid.startswith("dept-") and aid not in (
                    "dept-rescue-rangers", "dept-presentations", "dept-podcast",
                    "dept-master-orchestrator"):
                make_agent_folder(dst, aid)
        return dst

    def run_conv(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)

    def run_core_files(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        return subprocess.run(
            [sys.executable, "-I", str(CORE_FILES),
             "--root", str(Path(root) / "workspace"),
             "--config", str(Path(root) / "openclaw.json"),
             "--state", str(Path(root) / "workspace" / ".workforce-build-state.json"),
             "--apply"],
            capture_output=True, text=True, timeout=300, env=env)

    def identity(self, root):
        return (Path(root) / "workspace" / "departments" / "creative-media"
                / "IDENTITY.md")

    def receipt_path(self, root):
        return Path(root) / "workspace" / ".core-company-convert.receipt.json"

    def status(self, proc):
        lines = [l for l in proc.stdout.splitlines() if l.startswith("core-convert: STATUS=")]
        self.assertEqual(len(lines), 1, proc.stdout + proc.stderr)
        return lines[-1]

    def assert_consolidated(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", self.status(proc), proc.stdout + proc.stderr)

    # ── the ROLE-CARD append by core_files --apply ─────────────────────────
    def test_role_card_rewrite_of_moved_identity_passes(self):
        root = self.fresh("rolecard")
        self.assert_consolidated(self.run_conv(root))
        ident = self.identity(root)
        before = _sha(ident)
        self.assertNotIn("CORE-FILES:BEGIN ROLE-CARD", ident.read_text())

        proc = self.run_core_files(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("CORE-FILES:BEGIN ROLE-CARD", ident.read_text())
        self.assertNotEqual(_sha(ident), before)
        # the converter's recorded digest moved with its own rewrite
        rec = json.loads(self.receipt_path(root).read_text())
        recorded = [v for k, v in rec["moved_hashes"].items()
                    if k == "creative-media/IDENTITY.md"]
        self.assertEqual(recorded, [_sha(ident)])

        self.assert_consolidated(self.run_conv(root))

    # ── recorded digest is the CORE-05-only bytes before SCOPE-IDENTITY ───
    def test_recorded_core05_only_then_role_card_and_scope_passes(self):
        root = self.fresh("recorded")
        self.assert_consolidated(self.run_conv(root))
        ident = self.identity(root)
        text = ident.read_text()
        stripped = re.sub(
            r"\n*<!-- CORE-05:BEGIN SCOPE-IDENTITY -->.*?<!-- CORE-05:END SCOPE-IDENTITY -->\n*",
            "", text, flags=re.S)
        self.assertNotEqual(stripped, text)
        ident.write_text(stripped, encoding="utf-8")
        receipt = self.receipt_path(root)
        rec = json.loads(receipt.read_text())
        for key in list(rec["moved_hashes"]):
            if key.endswith("creative-media/IDENTITY.md"):
                rec["moved_hashes"][key] = _sha(ident)
        rec["completed"] = False
        rec["refused"] = "moved file digest mismatch: %s" % ident
        receipt.write_text(json.dumps(rec, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state.pop("rosterModel", None)
        state.pop("coreCompanyPhase", None)
        state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n",
                              encoding="utf-8")

        proc = self.run_core_files(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("CORE-FILES:BEGIN ROLE-CARD", ident.read_text())

        self.assert_consolidated(self.run_conv(root))
        final = ident.read_text()
        self.assertIn("CORE-FILES:BEGIN ROLE-CARD", final)
        self.assertIn("SCOPE-IDENTITY", final)
        rec = json.loads(receipt.read_text())
        self.assertEqual([v for k, v in rec["moved_hashes"].items()
                          if k == "creative-media/IDENTITY.md"], [_sha(ident)])

    # ── another writer changed the moved file: the proof still fails ───────
    def test_other_writer_change_still_fails(self):
        root = self.fresh("external")
        self.assert_consolidated(self.run_conv(root))
        ident = self.identity(root)
        # A pure append is proofed (U20); a change BEFORE the recorded client
        # text is not, so prepend the external writer's edit.
        ident.write_text("EXTERNAL WRITER CHANGED\n" + ident.read_text(),
                         encoding="utf-8")
        tampered = _sha(ident)

        proc = self.run_core_files(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rec = json.loads(self.receipt_path(root).read_text())
        self.assertNotIn(tampered, [rec["moved_hashes"].get(k) for k in
                                    ("creative-media/IDENTITY.md",
                                     str(ident))])

        again = self.run_conv(root)
        self.assertEqual(again.returncode, 4, again.stdout + again.stderr)
        self.assertNotIn("STATUS=consolidated", again.stdout)
        self.assertIn("moved file digest mismatch", again.stdout + again.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
