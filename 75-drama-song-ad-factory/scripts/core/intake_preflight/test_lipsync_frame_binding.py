"""Lip-sync shots on an Agnes run, and the binding failing closed.

Trevor 2026-12-01: every Agnes clip is sent a START and an END picture; the
client sees, and approves, exactly the pictures that get sent; nothing the
client did not see is ever sent.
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
import sys
import tempfile
import unittest
from pathlib import Path

CORE = str(Path(__file__).resolve().parent.parent)
if CORE not in sys.path:
    sys.path.insert(0, CORE)

from storyboard_director import approval_package as AP        # noqa: E402
from storyboard_director import approval_runner as AR         # noqa: E402
from frame_support import approved_frames as AF               # noqa: E402
from agnes_dispatch import agnes_dispatch as AD               # noqa: E402


def make_run(with_lip_end):
    d = tempfile.mkdtemp()
    sb = os.path.join(d, "storyboard")
    os.makedirs(sb)
    shots = [{"shot_id": "s1", "song_start": 0, "song_end": 8, "line": "l", "meaning": "m",
              "where_action": "w", "face_emotion": "f"},
             {"shot_id": "s2", "song_start": 8, "song_end": 20, "lip_sync": True, "line": "l",
              "meaning": "m", "where_action": "w", "face_emotion": "f"},
             {"shot_id": "s3", "song_start": 20, "song_end": 30, "line": "l", "meaning": "m",
              "where_action": "w", "face_emotion": "f"}]
    contracts = {s["shot_id"]: {"lyric_text": "la", "viewer_understanding": "m",
                                "character_action": "walks", "visible_emotion": "joy"}
                 for s in shots}
    stills, ends = {}, {}
    for s in shots:
        sid = s["shot_id"]
        p = os.path.join(sb, sid + ".png")
        Path(p).write_bytes(b"start " + sid.encode())
        stills[sid] = p
        if sid != "s2" or with_lip_end:
            q = os.path.join(sb, sid + "-end.png")
            Path(q).write_bytes(b"end " + sid.encode())
            ends[sid] = q
    json.dump({"shots": shots}, open(os.path.join(sb, "shot-list.json"), "w"))
    json.dump(stills, open(os.path.join(sb, "stills.json"), "w"))
    json.dump(ends, open(os.path.join(sb, "end-stills.json"), "w"))
    os.makedirs(os.path.join(d, "control"))
    json.dump({"agnes": {"answer": "yes"}}, open(os.path.join(d, "control", "card-receipt.json"), "w"))
    end, start_only = AR._end_args(d, shots, contracts)
    entries = AP.approval_entries(shots, contracts, stills, end_stills=end,
                                  start_only_shots=start_only)
    for v in entries.values():
        v["status"] = "approved"
    json.dump({"state": "approved", "shots": entries}, open(os.path.join(sb, "approval.json"), "w"))
    pkg = AP.build(shots, contracts, stills, end_stills=end, start_only_shots=start_only)
    return d, shots, entries, pkg


def shown_hashes(pkg):
    import hashlib
    return {hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in pkg["images"]}


class LipSyncEndPicture(unittest.TestCase):
    def check_run(self, with_lip_end):
        d, shots, entries, pkg = make_run(with_lip_end)
        self.addCleanup(shutil.rmtree, d, True)
        # a lip-sync shot keeps one picture: no end receipt, whatever is on disk
        self.assertNotIn("end_still_sha256", entries["s2"])
        self.assertTrue(entries["s2"]["start_only"])
        shown = shown_hashes(pkg)
        for n in (1, 2, 3):
            AF.adopt(d, n)
            self.assertIsNone(AF.refusal(d, n), "clip %d must be able to dispatch" % n)
            for role in ("start", "end"):
                sent = AF._sha(AF.segment_path(d, n, role))
                self.assertIn(sent, shown, "clip %d %s picture was never shown" % (n, role))
        # clip 1 ends at 9.999 s and clip 2 at 19.999 s, both inside the lip-sync shot
        self.assertEqual(AF.expected(d, 1)["end"]["shot_id"], "s2")
        self.assertEqual(AF.expected(d, 1)["end"]["sha256"], entries["s2"]["still_sha256"])
        # the chat names the exact pair sent for every clip
        pairs = {r["clip"]: r for r in pkg["clip_pairs"]}
        self.assertEqual(pairs[1]["end"], {"shot": 2, "role": "start"})
        self.assertEqual(pairs[3]["end"], {"shot": 3, "role": "end"})
        self.assertIn("Clip 1: start = shot 1 start picture; end = shot 2 start picture",
                      pkg["message"])
        self.assertEqual(len(pkg["clip_pairs"]), 3)

    def test_a_end_picture_present_for_the_lip_sync_shot(self):
        self.check_run(with_lip_end=True)

    def test_b_end_picture_absent_for_the_lip_sync_shot(self):
        self.check_run(with_lip_end=False)


class BindingFailsClosed(unittest.TestCase):
    def test_unreadable_timeline_refuses_by_name(self):
        d, *_ = make_run(True)
        self.addCleanup(shutil.rmtree, d, True)
        os.remove(os.path.join(d, "storyboard", "shot-list.json"))
        self.assertIsNone(AF.expected(d, 1))
        self.assertEqual(AF.refusal(d, 1)["reason_code"], "AGNES_FRAME_BINDING_UNAVAILABLE")

    def test_no_approval_record_refuses_by_name(self):
        d, *_ = make_run(True)
        self.addCleanup(shutil.rmtree, d, True)
        os.remove(os.path.join(d, "storyboard", "approval.json"))
        self.assertEqual(AF.refusal(d, 1)["reason_code"], "AGNES_FRAME_BINDING_UNAVAILABLE")

    def test_publish_frame_urls_refuses_when_binding_unreadable(self):
        d, *_ = make_run(True)
        self.addCleanup(shutil.rmtree, d, True)
        for n in (1,):
            AF.adopt(d, n)
        os.remove(os.path.join(d, "storyboard", "shot-list.json"))
        calls = []
        out = AD.publish_frame_urls(d, 1, uploader=lambda p: calls.append(p) or "https://x.invalid/a.png")
        self.assertEqual(out["outcome"], "rejected")
        self.assertEqual(out["reason_code"], "AGNES_FRAME_BINDING_UNAVAILABLE")
        self.assertEqual(calls, [], "nothing may be uploaded")

    def test_publish_frame_urls_refuses_when_module_import_fails(self):
        d, *_ = make_run(True)
        self.addCleanup(shutil.rmtree, d, True)
        AF.adopt(d, 1)
        import frame_support as FSP
        saved = sys.modules.pop("frame_support.approved_frames")
        sys.modules["frame_support.approved_frames"] = None     # import raises ImportError
        delattr(FSP, "approved_frames")
        try:
            out = AD.publish_frame_urls(d, 1, uploader=lambda p: "https://x.invalid/a.png")
        finally:
            sys.modules["frame_support.approved_frames"] = saved
            FSP.approved_frames = saved
        self.assertEqual(out["reason_code"], "AGNES_FRAME_BINDING_UNAVAILABLE")

    def test_factory_status_and_jobs_refuse_when_module_missing(self):
        sys.path.insert(0, str(Path(CORE) / "intake_preflight"))
        import factory as F
        d, *_ = make_run(True)
        self.addCleanup(shutil.rmtree, d, True)
        orig = F._approved_frames
        F._approved_frames = lambda: None
        try:
            ready, reason, _ = F._agnes_frame_status(d, 1)
            jobs = F._agnes_keyframe_jobs(d, 2, "echo {SEGMENT} {ROLE}")
        finally:
            F._approved_frames = orig
        self.assertFalse(ready)
        self.assertEqual(reason, "AGNES_FRAME_BINDING_UNAVAILABLE")
        self.assertTrue(all(j.get("held") == "AGNES_FRAME_BINDING_UNAVAILABLE" for j in jobs))


if __name__ == "__main__":
    unittest.main()
