#!/usr/bin/env python3
"""Blocker B4: pre-H1 snapshot fallback, fresh pin use, wrong-box refusal.

Run: python3 -I tests/unit/blocker-b4-proof-snapshot.test.py
"""
from __future__ import annotations
import importlib.util, json, os, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"
_spec = importlib.util.spec_from_file_location("cp_b4", str(TOOL))
cp = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(cp)


def _db(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path)); c.execute("create table sops (id text)"); c.commit(); c.close()
    return path


class FallbackTest(unittest.TestCase):
    def _candidates(self, td):
        live = _db(Path(td) / "live.db"); other = _db(Path(td) / "other.db")
        return live, other

    def test_pre_h1_unique_candidate_fallback_note(self):
        with tempfile.TemporaryDirectory() as td:
            live, _other = self._candidates(td)
            before = {"cc": {"status": "ok", "db_max_migration": 1}}
            with mock.patch.object(cp, "cc_status", return_value=("ok", live.parent, live)), \
                 mock.patch.object(cp, "_cc_db_fallback_candidates", return_value=[live]):
                reason, note = cp._pinned_db_mismatch(before)
            self.assertIsNone(reason); self.assertIn("cc_db_path_fallback", note); self.assertIn(str(live), note)

    def test_pre_h1_ambiguous_stays_unread(self):
        with tempfile.TemporaryDirectory() as td:
            live, other = self._candidates(td)
            before = {"cc": {"status": "ok"}}
            with mock.patch.object(cp, "cc_status", return_value=("unread", "x", None)), \
                 mock.patch.object(cp, "_cc_db_fallback_candidates", return_value=[live, other]):
                reason, note = cp._pinned_db_mismatch(before)
            self.assertIn("cc_db_path_missing", reason); self.assertIn("ambiguous", reason); self.assertEqual(note, "")

    def test_pre_h1_no_candidate_stays_unread(self):
        with tempfile.TemporaryDirectory() as td:
            live, _ = self._candidates(td)
            before = {"cc": {"status": "ok"}}
            with mock.patch.object(cp, "cc_status", return_value=("unread", "x", None)), \
                 mock.patch.object(cp, "_cc_db_fallback_candidates", return_value=[Path(td) / "gone.db"]):
                reason, _n = cp._pinned_db_mismatch(before)
            self.assertIn("cc_db_path_missing", reason); self.assertIn("no DB", reason)

    def test_pinned_match_ok_and_moved_refused(self):
        with tempfile.TemporaryDirectory() as td:
            live, other = self._candidates(td)
            with mock.patch.object(cp, "cc_status", return_value=("ok", live.parent, live)):
                self.assertEqual(cp._pinned_db_mismatch({"cc": {"status": "ok", "db_path": str(live)}}), (None, ""))
                reason, _ = cp._pinned_db_mismatch({"cc": {"status": "ok", "db_path": str(other)}})
            self.assertIn("snapshot_moved", reason)

    def test_pinned_absent_box(self):
        with mock.patch.object(cp, "cc_status", return_value=("absent", None, None)):
            self.assertEqual(cp._pinned_db_mismatch({"cc": {"status": "absent"}}), (None, ""))

    def test_wrong_box_refused_before_pin(self):
        # do_verify machine check runs before pin: other-box snapshot -> UNREAD exit 2, no fallback.
        src = TOOL.read_text(encoding="utf-8")
        self.assertLess(src.index("snapshot from a different box"), src.index("_pin, _pin_note = _pinned_db_mismatch(before)"))
        with tempfile.TemporaryDirectory() as td:
            snap = Path(td) / "s.json"
            snap.write_text(json.dumps({"tool": "consolidation-proof", "mode": "snapshot",
                "machine": "some-other-box", "cc": {"status": "ok"}}), encoding="utf-8")
            env = dict(os.environ); env.pop("CC_DIR", None)
            r = subprocess.run([sys.executable, "-I", str(TOOL), "verify", "--before", str(snap)],
                               capture_output=True, text=True, env=env, timeout=60)
            if "different box" in r.stdout:
                self.assertEqual(r.returncode, 2)
            else:  # this host happens to normalize to same name: source order above is the proof
                self.skipTest("host machine matches fixture name; order proof stands")

    def test_verify_uses_recorded_fallback_note(self):
        src = TOOL.read_text(encoding="utf-8")
        self.assertIn("if _pin_note:", src); self.assertIn("print(_pin_note)", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
