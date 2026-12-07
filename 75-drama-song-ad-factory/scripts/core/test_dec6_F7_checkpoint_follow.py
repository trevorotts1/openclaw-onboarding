"""DEC6 F7: character pictures follow the client's checkpoint choice.

The client's CHECKPOINTS answer (S75-006) decides whether the character
pictures are an approval or a notice:

  * checkpoint 1 "Everything"        -> the run HOLDS until the client approves
  * checkpoint 2 "Just storyboard"   -> the pictures go out as a notice
  * checkpoint 3 "Nothing"           -> the pictures go out as a notice
  * no recorded answer at all        -> the run HOLDS (an unknown is never
                                        permission, same as before this unit)

CHECKPOINTS is not itself written to the run; the intake card expands it into
the three approval answers (`intake_card._record_lists`), so the fixture writes
those two saved answers the same way the card does.

Run: python3 -I test_dec6_F7_checkpoint_follow.py   (also under pytest)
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
import struct
import sys
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for _p in (CORE, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from character_bible import character_approval as CA        # noqa: E402
from choice_card.intake_card import delivery_outbox as DO   # noqa: E402
from script_approval import card_answers as CAD             # noqa: E402
from storyboard_director import approval_runner as AR       # noqa: E402


def _png(path, w=24, h=32, rgb=(120, 90, 60)):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n"
                 + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                 + chunk(b"IDAT", zlib.compress(raw))
                 + chunk(b"IEND", b""))
    return path


def _entries(img_dir):
    """Generic fixture cast. Never a client name."""
    def four(stem, color):
        return {view: _png(os.path.join(img_dir, "%s-%s.png" % (stem, view)),
                           rgb=color)
                for view in ("close-up", "side-profile", "three-quarter",
                             "full-standing")}
    return [
        {"name": "Sample Actor", "role": "protagonist",
         "background": "Grew up by the harbor and ran the family stall.",
         "appearance": "Short dark hair, a wide grin, work boots.",
         "voice_notes": "Low, even, warm. Sings the verses plainly.",
         "images": four("actor", (120, 90, 60))},
    ]


def _write_checkpoint(run_dir, storyboard_yes, script_yes):
    """Write the two saved card answers CHECKPOINTS expands into -- exactly
    what intake_card._record_lists -> record_card_answer / card_answers.write
    put on the run when the recap is confirmed."""
    AR.record_card_answer(str(run_dir),
                          [{"id": "storyboard", "n": 1 if storyboard_yes else 2}],
                          [{"id": "storyboard"}])
    CAD.write(str(run_dir),
              [{"id": "script", "n": 1 if script_yes else 2, "text": ""}],
              [{"id": "script"}])


class CheckpointChoice(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="dec6f7-")
        self.run = os.path.join(self.t, "run-1")
        self.imgs = os.path.join(self.t, "imgs")
        os.makedirs(self.run)
        os.makedirs(self.imgs)
        DO.save_origin(self.run, DO.origin_record(
            tenant_id="tenant-1", account_id="bot-1", channel="chat",
            conversation_id="conv-1", thread_id=""))
        CA.save_bible(self.run, CA.bible_from_entries(_entries(self.imgs)))
        self.sent = []

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def _send(self, message, images):
        self.sent.append((message, list(images)))

    # -- checkpoint 1: Everything holds ------------------------------------
    def test_checkpoint_1_still_holds_until_approved(self):
        _write_checkpoint(self.run, storyboard_yes=True, script_yes=True)
        self.assertTrue(CA.wants_approval(self.run))
        self.assertIsNone(CA.approval_record(self.run))
        first = CA.run_stage(self.run, send=self._send)
        self.assertEqual(first["outcome"], "waiting")
        self.assertTrue(self.sent)
        self.assertIn('Say "approve"', self.sent[-1][0])
        again = CA.run_stage(self.run, send=self._send)   # resume: never re-send
        self.assertEqual(again["outcome"], "waiting")
        self.assertEqual(len(self.sent), 1)
        # downstream work stays blocked until the client approves
        self.assertIsNotNone(CA.check(self.run, need=CA.LOCK_IMAGE))
        self.assertEqual(CA.approve(self.run, "approve",
                                    approved_by="client-1")["status"], CA.APPROVED)
        self.assertIsNone(CA.check(self.run, need=CA.LOCK_IMAGE))
        self.assertEqual(CA.run_stage(self.run, send=self._send)["outcome"], "go")

    # -- checkpoint 3: Nothing does not hold -------------------------------
    def test_checkpoint_3_sends_a_notice_and_continues(self):
        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
        self.assertFalse(CA.wants_approval(self.run))
        stage = CA.run_stage(self.run, send=self._send)
        self.assertEqual(stage["outcome"], "go")
        self.assertEqual(stage["reason"], "character-approval-not-asked")
        self.assertEqual(len(self.sent), 1)
        text = self.sent[0][0]
        self.assertIn("Tell me if you want changes", text)
        self.assertNotIn('Say "approve"', text)
        self.assertTrue(self.sent[0][1])                  # the pictures did go
        # a resume is a go too, and never re-sends
        again = CA.run_stage(self.run, send=self._send)
        self.assertEqual(again["outcome"], "go")
        self.assertEqual(len(self.sent), 1)
        # dependent work is not blocked by an approval nobody asked for
        self.assertIsNone(CA.check(self.run, need=None))
        self.assertIsNone(CA.check(self.run, need=CA.LOCK_IMAGE))
        refs = CA.locked_references(self.run, need=CA.LOCK_IMAGE)
        self.assertEqual(refs[0]["name"], "Sample Actor")

    # -- checkpoint 2: Just the storyboard does not hold -------------------
    def test_checkpoint_2_sends_a_notice_and_continues(self):
        _write_checkpoint(self.run, storyboard_yes=True, script_yes=False)
        self.assertFalse(CA.wants_approval(self.run))
        stage = CA.run_stage(self.run, send=self._send)
        self.assertEqual(stage["outcome"], "go")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Tell me if you want changes", self.sent[0][0])

    # -- an unknown answer holds, exactly as before ------------------------
    def test_no_recorded_answer_still_holds(self):
        self.assertFalse(os.path.exists(os.path.join(self.run, CAD.ANSWERS)))
        self.assertTrue(CA.wants_approval(self.run))
        stage = CA.run_stage(self.run, send=self._send)
        self.assertEqual(stage["outcome"], "waiting")

    def test_corrupt_answer_holds(self):
        with open(os.path.join(self.run, CAD.ANSWERS), "w", encoding="utf-8") as f:
            f.write("{ not json")
        self.assertTrue(CA.wants_approval(self.run))
        self.assertEqual(CA.run_stage(self.run, send=self._send)["outcome"], "waiting")

    # -- a change asked for on a notice is still a revision request --------
    def test_a_requested_change_on_a_notice_is_applied_and_noticed(self):
        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
        CA.run_stage(self.run, send=self._send)           # the notice
        seen = {}

        def apply_edit(edit, doc):
            seen["edit"] = edit
            new = json.loads(json.dumps(doc))
            new["characters"][0]["appearance"] = "Taller, same grin."
            return new

        stage = CA.run_stage(self.run, send=self._send,
                             reply="make him taller", apply_edit=apply_edit)
        self.assertEqual(stage["outcome"], "go")
        self.assertEqual(stage["reason"], "revised-and-noticed")
        self.assertEqual(seen["edit"], "make him taller")
        self.assertIn("Taller, same grin.",
                      CA.load_bible(self.run)["characters"][0]["appearance"])
        self.assertIn("Tell me if you want changes", self.sent[-1][0])

    # -- a held run never lists the bible as pending beside another --------
    def test_no_pending_item_when_the_client_never_asked(self):
        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
        CA.run_stage(self.run, send=self._send)
        self.assertEqual(CA._pending_approvals(self.run), [])

    # -- the presentation record says which kind it was --------------------
    def test_presentation_records_the_notice(self):
        _write_checkpoint(self.run, storyboard_yes=False, script_yes=False)
        CA.run_stage(self.run, send=self._send)
        pres = CA._presentation_state(self.run)
        self.assertTrue(pres["notice"])
        self.assertTrue(pres["sent"])

    def test_presentation_records_a_hold(self):
        _write_checkpoint(self.run, storyboard_yes=True, script_yes=True)
        CA.run_stage(self.run, send=self._send)
        self.assertFalse(CA._presentation_state(self.run)["notice"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
