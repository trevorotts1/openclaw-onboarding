#!/usr/bin/env python3
"""ROUND C3R: Monique second --apply must not fail on its own stale baseline.

Final3 (final3-convert2.txt):

    core-convert: memory paths refreshed for existing head(s):
    dept-finance-legal,dept-quality-reliability
    core-convert: failed: memory hash changed during convert

Root cause: do_convert kept a resumable receipt's before-proof whenever
``added``/``retired`` were non-empty -- including a FINISHED receipt
(completed=true). A finished box re-running with any fold deferral (not a
pure no-op) compared memory against the previous conversion's baseline, so
drift since then read as tamper. B3 guarded equal-content writes and H3/M2
already allow converter-owned writes and proven appends; the stale
completed baseline was the remaining seam.

Fix: receipt["completed"] is captured before it is reset; a completed
receipt re-baselines at run start (fresh memory snapshot, empty
files_moved). In-run external tamper still fails against that snapshot;
an incomplete killed run keeps its original before-proof.

Cases (C1 harness, Monique shape: refresh fires + one fold this run):

  finished-clean  completed receipt + corrupted before-hash + refresh +
                  one fold, no in-run tamper -> consolidated.
  finished-tamper same shape, stub rewrites a memory file mid-run ->
                  rc=4 memory hash changed, never consolidated.
  rerun-noop      third run on the finished box stays consolidated.

Run: python3 -I tests/unit/roundc-c3-memory-hash.test.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import test_canary_convert_finish as _c1  # noqa: E402


def _wj(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


class RoundCMemoryHash(_c1.CanaryConvertFinish):
    def _monique_shape(self, name):
        """Consolidate once, then rebuild the final3 second-run state."""
        root = self.fresh(name)
        self.assert_consolidated(self.run_conv(root))
        cfg_path = root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        # H3/E4 refresh must fire for exactly the Monique heads.
        for hid in ("dept-finance-legal", "dept-quality-reliability"):
            entry = cfg["agents"]["entries"].get(hid)
            if entry and isinstance(entry.get("memory"), dict):
                entry["memory"].pop("search", None)
        # One foldable specialty live again, so this run is not a pure
        # no-op (the old code kept the stale baseline on this path).
        ws = root / "workspace" / "departments" / "creative-media" / "video"
        cfg["agents"]["entries"]["dept-video"] = {
            "name": "Video", "workspace": str(ws),
            "agentDir": str(root / "agents" / "dept-video")}
        _wj(cfg_path, cfg)
        _wj(self.stub / "jobs.json", [
            {"id": "rr1", "name": "rr-repair-desk-nightly",
             "agent": "dept-rescue-rangers"},
            {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
        ])
        receipt_path = root / "workspace" / ".core-company-convert.receipt.json"
        receipt = json.loads(receipt_path.read_text())
        self.assertIs(receipt.get("completed"), True, receipt.get("completed"))
        receipt["retired"] = [r for r in (receipt.get("retired") or [])
                               if r.get("id") != "dept-video"]
        receipt["retired"].append({
            "id": "dept-video", "done": False, "head": "dept-creative-media",
            "entry": cfg["agents"]["entries"]["dept-video"]})
        hashes = dict(receipt.get("memory_hashes_before") or {})
        self.assertIn("creative-media/graphics/MEMORY.md", hashes)
        hashes["creative-media/graphics/MEMORY.md"] = "0" * 64
        receipt["memory_hashes_before"] = hashes
        receipt["memory_prefixes_before"] = {}
        _wj(receipt_path, receipt)
        return root

    def test_finished_box_refresh_and_fold_consolidates(self):
        root = self._monique_shape("c3rclean")
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertIn(
            "memory paths refreshed for existing head(s): "
            "dept-finance-legal,dept-quality-reliability", out)
        self.assert_consolidated(proc)
        # Rerun is a no-op consolidation, not another stale-baseline fail.
        self.assert_consolidated(self.run_conv(root))

    def test_finished_box_in_run_tamper_still_fails(self):
        root = self._monique_shape("c3rtamper")
        victim = (root / "workspace" / "departments" / "creative-media"
                  / "graphics" / "MEMORY.md")
        proc = self.run_conv(root, {"STUB_MUTATE_MEMORY": str(victim)})
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 4, out)
        self.assertIn("STATUS=failed", out)
        self.assertIn("memory hash changed", out)
        self.assertNotIn("STATUS=consolidated", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
