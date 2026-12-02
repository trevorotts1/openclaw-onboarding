#!/usr/bin/env python3
"""H12 tests: a master must come from the skill assembler, not a hand script.

  PASS: a clean run folder + a master vouched for by an assembler receipt.
  FAIL: run folder with edit/final.py that calls ffmpeg directly.
  FAIL: a caption script (writes .srt) in the run folder.
  FAIL: no receipt / receipt from another module / swapped master.
  WIRE: assemble() writes produced_by + master_sha256 (fake ffmpeg).
  GATE: the FAIL record is accepted-as-FAIL by qc_gate (final_edit).
Run: python3 core/final_assembler/test_master_provenance_h12.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import qc_gate as G                                      # noqa: E402
import final_assembler.assembler as A                    # noqa: E402
from final_assembler import master_provenance as M      # noqa: E402

REV = {"identity": "qc-bot", "session": "s1", "authority": "qc"}


def _run(tmp, scripts=None, receipt="good"):
    """Build a run folder; return master path."""
    os.makedirs(os.path.join(tmp, "edit"))
    master = os.path.join(tmp, "master.mp4")
    with open(master, "wb") as f:
        f.write(b"fake-master-bytes")
    for rel, body in (scripts or {}).items():
        with open(os.path.join(tmp, rel), "w") as f:
            f.write(body)
    if receipt:
        rc = {"outcome": "ok", "produced_by": M.producer_stamp(),
              "master_sha256": M.sha256_file(master)}
        if receipt == "other":
            rc["produced_by"] = {"module": "edit.final"}
        if receipt == "swapped":
            rc["master_sha256"] = "0" * 64
        with open(master + ".receipt.json", "w") as f:
            json.dump(rc, f)
    return master


class T(unittest.TestCase):
    def check(self, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            master = _run(tmp, **kw)
            return M.check_master_provenance(tmp, master)

    def test_clean_pass(self):
        r = self.check(scripts={"edit/notes.py": "print('hi')"})
        self.assertTrue(r["pass"], r)

    def test_edit_final_py_with_ffmpeg_fails(self):
        r = self.check(scripts={"edit/final.py":
                                "subprocess.run(['ffmpeg','-r','24'])"})
        self.assertFalse(r["pass"])
        self.assertEqual(r["reason_code"], M.NON_SKILL_SCRIPT)
        self.assertEqual(r["evidence"]["scripts"], ["edit/final.py"])

    def test_caption_script_fails(self):
        r = self.check(scripts={"edit/caps.sh": "echo x > out.srt"})
        self.assertEqual(r["reason_code"], M.NON_SKILL_SCRIPT)

    def test_receipt_cases(self):
        self.assertEqual(self.check(receipt=None)["reason_code"],
                         M.RECEIPT_MISSING)
        self.assertEqual(self.check(receipt="other")["reason_code"],
                         M.NOT_SKILL_MODULE)
        self.assertEqual(self.check(receipt="swapped")["reason_code"],
                         M.MASTER_HASH_MISMATCH)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "needs real ffmpeg/ffprobe (tiny 64x64 render)")
    def test_assembler_receipt_carries_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = os.path.join(tmp, "c.mp4")
            # H3: the dup gate now measures the rendered master with
            # mpdecimate, so the fixture must carry moving content —
            # `testsrc` yields ~56% duplicate frames at 64x64 and is
            # refused; `testsrc2` animates every frame (0%).
            subprocess.run(["ffmpeg", "-v", "error", "-threads", "2", "-f",
                            "lavfi", "-i", "testsrc2=s=64x64:r=30:d=1.6",
                            "-pix_fmt", "yuv420p", clip], check=True)
            tl = os.path.join(tmp, "timeline.json")
            with open(tl, "w") as f:
                json.dump({"schema_version": "blackceo.timeline/v1",
                           "fps": 30, "width": 64, "height": 64,
                           "song_path": None, "transition": "none",
                           "segments": [{"src": "c.mp4", "dur": 1.5,
                                         "motion_score": 0.9,
                                         "beat_cut": True,
                                         "lip_sync": True,
                                         "eye_check": {"sheet": "s.jpg",
                                                       "who": "op",
                                                       "verdict": "clean"}}] * 3},
                      f)
            out = os.path.join(tmp, "master.mp4")
            # This fixture tests producer stamps, not the independently tested
            # approved lip-sync evidence contract. F-LETTER-RENDER runs the
            # hard gate on every take at the render, so give it a clean reader
            # (no text) rather than a stub (which would refuse by design).
            import final_assembler.frame_text as _FT
            _FT.register_extractor("prov-clean",
                                   lambda paths: [None] * len(paths))
            with patch.object(A, "lipsync_gate", return_value=None), \
                    patch("lipsync_evidence.check_plan",
                          return_value={"pass": True, "evidence": {}}), \
                    patch.object(A, "_onscreen_extractor",
                                 lambda _ff: "prov-clean"):
                rc = A.assemble(tl, out)
            self.assertEqual(rc["outcome"], "ok", rc)
            self.assertEqual(rc["produced_by"], M.producer_stamp())
            self.assertEqual(rc["master_sha256"], M.sha256_file(out))
            self.assertTrue(M.check_master_provenance(tmp, out)["pass"])

    def test_qc_gate_rejects_fail_record(self):
        res = self.check(scripts={"edit/final.py": "ffmpeg"})
        rec = M.to_qc_record(res, "run1", "final", REV)
        out = G.evaluate("run1", "final", [rec], {"master-provenance": "builder"},
                         ["final_edit"], master={"chosen_length_s": 60, "measured_s": 58})
        self.assertEqual(out["gate"], "FAIL")
        ok = M.to_qc_record({"pass": True, "evidence": {"summary": "ok"}},
                            "run1", "final", REV)
        out = G.evaluate("run1", "final", [ok], {"master-provenance": "builder"},
                         ["final_edit"], master={"chosen_length_s": 60, "measured_s": 58})
        self.assertEqual(out["gate"], "PASS")


if __name__ == "__main__":
    unittest.main()
