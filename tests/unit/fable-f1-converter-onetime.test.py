#!/usr/bin/env python3
"""Fable F1 item 1: converter is one-time; moved digests only.

Cases:
  second-apply   consolidated box: --apply rc0 consolidated, zero changed files.
  moved-missing  consolidated box receipt moved path deleted -> apply rc4 named.
  moved-tamper   consolidated box moved file content changed -> apply rc4 named.
  status-agrees  --status consolidated and --apply consolidated both rc0.

Run: python3 -I tests/unit/fable-f1-converter-onetime.test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import test_canary_convert_finish as _c1  # noqa: E402


def _tree_hashes(root):
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and not p.is_symlink():
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class FableF1(_c1.CanaryConvertFinish):
    def _status(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for k in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                  "STUB_APPEND_MEMORY", "STUB_GATEWAY_CHANNELS"):
            env.pop(k, None)
        return subprocess.run(
            [sys.executable, "-I", str(_c1.CONVERTER), "--root", str(root), "--status"],
            capture_output=True, text=True, timeout=600, env=env)

    def _apply(self, root):
        return self.run_conv(root)

    def test_second_apply_noop_zero_changed(self):
        root = self.fresh("f1noop")
        self.assert_consolidated(self._apply(root))
        before = _tree_hashes(root)
        proc = self._apply(root)
        self.assert_consolidated(proc)
        self.assertEqual(_tree_hashes(root), before, "second --apply changed files")

    def test_status_and_apply_agree(self):
        root = self.fresh("f1agree")
        self.assert_consolidated(self._apply(root))
        st = self._status(root)
        self.assertEqual(st.returncode, 0, st.stdout + st.stderr)
        self.assertIn("STATUS=consolidated", st.stdout)
        self.assert_consolidated(self._apply(root))

    def test_moved_missing_fails_named(self):
        root = self.fresh("f1missing")
        self.assert_consolidated(self._apply(root))
        receipt_p = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_p.read_text())
        moved = receipt.get("files_moved") or []
        self.assertTrue(moved, "need at least one moved file")
        victim = Path(moved[0])
        victim.unlink()
        proc = self._apply(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 4, out)
        self.assertIn("STATUS=failed", out)
        self.assertIn("moved file", out)
        self.assertIn(str(victim), out)

    def test_moved_tamper_fails_named(self):
        root = self.fresh("f1tamper")
        self.assert_consolidated(self._apply(root))
        receipt_p = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_p.read_text())
        moved = receipt.get("files_moved") or []
        self.assertTrue(moved)
        victim = Path(moved[0])
        victim.write_text("tampered\n", encoding="utf-8")
        proc = self._apply(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 4, out)
        self.assertIn("STATUS=failed", out)
        self.assertIn("moved file digest mismatch", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
