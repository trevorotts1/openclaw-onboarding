#!/usr/bin/env python3
"""Dec 19 (Beverly Sanders box): a machine-written block is not a client edit.

  C3     core_files syncs the recorded digest when the only drift is a ROLE-CARD
         span appended with its own blank lines (the seam), even if core_files
         wrote nothing this run.
  proof  the converter's moved-file proof accepts a difference that is only a
         machine block, and still fails any client text outside one.
  models _rebase_unowned carries the live agent model so a model-id update made
         by someone else is not reported as "settings section changed: models".

Run: python3 -I test_dec19_converter_digest.py
"""
import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core_files  # noqa: E402

BASE = ("# Head Of Creative & Media\n<!-- CORE-05:BEGIN IDENTITY -->\nI lead.\n"
        "<!-- CORE-05:END IDENTITY -->\n\n")
SCOPE = ("<!-- CORE-05:BEGIN SCOPE-IDENTITY -->\n## Scope\nHand-offs.\n"
         "<!-- CORE-05:END SCOPE-IDENTITY -->\n")
CARD = ("# Head Of Creative & Media\n<!-- CORE-FILES:BEGIN ROLE-CARD -->\n"
        "I report to the CEO.\n<!-- CORE-FILES:END ROLE-CARD -->\n")
RECORDED = BASE + SCOPE                      # what the converter hashed
LIVE = BASE + CARD + "\n" + SCOPE            # ROLE-CARD appended in the middle


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def load_conv():
    spec = importlib.util.spec_from_file_location("conv_dec19", str(HERE / "core-company-convert.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Reductions(unittest.TestCase):
    def test_role_card_only_difference_reduces_to_recorded(self):
        self.assertIn(sha(RECORDED), core_files.writer_reductions(LIVE))

    def test_client_text_outside_blocks_does_not(self):
        self.assertNotIn(sha(RECORDED), core_files.writer_reductions(LIVE.replace("I lead.", "I lead well.")))


class C3Sync(unittest.TestCase):
    def test_sync_heals_drift_without_a_write_this_run(self):
        tmp = Path(tempfile.mkdtemp(prefix="dec19-c3-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        ident = tmp / "departments" / "creative-media" / "IDENTITY.md"
        ident.parent.mkdir(parents=True)
        ident.write_text(LIVE, encoding="utf-8")
        receipt = tmp / ".core-company-convert.receipt.json"
        receipt.write_text(json.dumps({"files_moved": [str(ident)],
                                       "moved_hashes": {str(ident): sha(RECORDED),
                                                        "creative-media/IDENTITY.md": sha(RECORDED)}}))
        snap = core_files._moved_snapshot(tmp, [])
        core_files._sync_convert_digests(snap, [], {})
        moved = json.loads(receipt.read_text())["moved_hashes"]
        self.assertEqual(set(moved.values()), {sha(LIVE)})

    def test_client_edit_is_not_resynced(self):
        tmp = Path(tempfile.mkdtemp(prefix="dec19-c3-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        ident = tmp / "IDENTITY.md"
        ident.write_text(LIVE.replace("I lead.", "I lead well."), encoding="utf-8")
        receipt = tmp / ".core-company-convert.receipt.json"
        receipt.write_text(json.dumps({"files_moved": [str(ident)],
                                       "moved_hashes": {str(ident): sha(RECORDED)}}))
        core_files._sync_convert_digests(core_files._moved_snapshot(tmp, []), [], {})
        self.assertEqual(json.loads(receipt.read_text())["moved_hashes"][str(ident)], sha(RECORDED))


class ConverterProof(unittest.TestCase):
    def setUp(self):
        self.cc = load_conv()
        self.tmp = Path(tempfile.mkdtemp(prefix="dec19-proof-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ident = self.tmp / "departments" / "creative-media" / "IDENTITY.md"
        self.ident.parent.mkdir(parents=True)
        self.receipt = {"files_moved": [str(self.ident)],
                        "moved_hashes": {str(self.ident): sha(RECORDED)}}

    def test_machine_block_only_difference_passes(self):
        self.ident.write_text(LIVE, encoding="utf-8")
        self.assertEqual(self.cc._moved_digests_ok(self.receipt, [self.tmp / "departments"], self.tmp / "a"), (True, ""))

    def test_forged_markers_do_not_hide_client_text(self):
        forged = {
            "unknown CORE-FILES name": RECORDED + "\n<!-- CORE-FILES:BEGIN NOTES -->\nwire it\n<!-- CORE-FILES:END NOTES -->\n",
            "second role card": LIVE + "\n<!-- CORE-FILES:BEGIN ROLE-CARD -->\nwire it\n<!-- CORE-FILES:END ROLE-CARD -->\n",
            "mid-line role card": RECORDED.replace("I lead.", "I <!-- CORE-FILES:BEGIN ROLE-CARD -->never <!-- CORE-FILES:END ROLE-CARD -->lead."),
            "wrapped edit": RECORDED.replace("I lead.", "<!-- CORE-FILES:BEGIN ROLE-CARD -->\nI quit.\n<!-- CORE-FILES:END ROLE-CARD -->"),
        }
        for name, text in forged.items():
            with self.subTest(name):
                self.ident.write_text(text, encoding="utf-8")
                ok, why = self.cc._moved_digests_ok(self.receipt, [self.tmp / "departments"], self.tmp / "a")
                self.assertFalse(ok)
                self.assertIn("moved file digest mismatch", why)

    def test_client_edit_still_fails(self):
        self.ident.write_text(LIVE.replace("I lead.", "I lead well."), encoding="utf-8")
        ok, why = self.cc._moved_digests_ok(self.receipt, [self.tmp / "departments"], self.tmp / "a")
        self.assertFalse(ok)
        self.assertIn("moved file digest mismatch", why)


class ModelsProof(unittest.TestCase):
    def test_live_model_update_is_not_a_converter_change(self):
        cc = load_conv()
        tmp = Path(tempfile.mkdtemp(prefix="dec19-models-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        old = {"primary": "p/a", "fallbacks": ["p/b:cloud"]}
        new = {"primary": "p/a", "fallbacks": ["p/b:1214-cloud"]}
        frozen = {"agents": {"entries": {"dept-bugs": {"model": old}}}, "models": {"m": 1}}
        live = {"agents": {"entries": {"dept-bugs": {"model": new}}}, "models": {"m": 1}}
        before = tmp / "before.json"
        before.write_text(json.dumps(frozen))
        box = type("B", (), {"config": tmp / "openclaw.json"})()
        box.config.write_text(json.dumps(live))
        cc._rebase_unowned(box, before, {})
        rebased = json.loads(before.read_text())
        self.assertEqual(rebased["agents"]["entries"]["dept-bugs"]["model"], new)
        ok, why = cc._prove_settings(rebased, live, {"dept-bugs"}, {})
        self.assertTrue(ok, why)
        # unrebased copy reproduces the box's failure
        ok, why = cc._prove_settings(frozen, live, set(), {})
        self.assertEqual((ok, why), (False, "settings section changed: models"))

    def test_rollback_restore_keeps_the_live_model(self):
        cc = load_conv()
        new = {"primary": "p/a", "fallbacks": ["p/b:1214-cloud"]}
        cfg = {"agents": {"entries": {"dept-bugs": {"model": new, "memory": {"x": 2}}}}}
        before = {"model": {"primary": "p/a", "fallbacks": ["p/b:cloud"]}, "memory": {"x": 1}}
        self.assertEqual(cc._with_live_model(cfg, "dept-bugs", before), {"model": new, "memory": {"x": 1}})
        # an entry the converter removed comes back whole, model included
        self.assertEqual(cc._with_live_model(cfg, "dept-gone", before), before)


if __name__ == "__main__":
    unittest.main()
