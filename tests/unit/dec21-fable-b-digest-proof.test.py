#!/usr/bin/env python3
"""Fable PR B: the moved-file digest proof (item 24 class).

  B1  a file whose every byte is inside our machine blocks (no client text)
      re-baselines when the recorded version was also all-machine (ledger row
      or empty outside digest); a client edit still fails; a missing proof fails.
  B2  an agent's moved file archived to agents-retired/<id>[-N]/ is found;
      _archive_agent_folder rewrites the absolute key and files_moved row.
  B3  None/ keys are refused at _record_moved and dropped once by the proof.
  B4  a kill after repair.finish (raise inside _record_moved) is recovered on
      the next run from rewrite_in_progress.
  B5  every mismatch is listed in moved_mismatches; the first is the reason.
  B6  matches_archived_prior globs "<stem>.*.md" (SOUL/MEMORY archives count).

Run: python3 -I tests/unit/dec21-fable-b-digest-proof.test.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import core_files  # noqa: E402


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONV = load("conv_fable_b", "core-company-convert.py")
EMPTY = hashlib.sha256(b"").hexdigest()

SOUL_BLOCK = "<!-- CORE-05:BEGIN SOUL -->\n# Head Of Marketing Growth\nWhy I am here.\n<!-- CORE-05:END SOUL -->\n"
SCOPE_BLOCK = "<!-- CORE-05:BEGIN SCOPE-SOUL -->\nscope v1\n<!-- CORE-05:END SCOPE-SOUL -->\n"
ALL_MACHINE_V1 = SOUL_BLOCK + "\n" + SCOPE_BLOCK
ALL_MACHINE_V2 = SOUL_BLOCK + "\n" + SCOPE_BLOCK.replace("scope v1", "scope v2 longer")
CLIENT_BASE = "# Soul\n\nclient words\n"
CLIENT_LIVE = CLIENT_BASE + "\n" + ALL_MACHINE_V1


def sha(text_or_bytes):
    if isinstance(text_or_bytes, str):
        text_or_bytes = text_or_bytes.encode("utf-8")
    return hashlib.sha256(text_or_bytes).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


class B1MachineOnly(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fable-b1-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.box = CONV.Box(self.tmp)
        self.depts = self.tmp / "workspace" / "departments"
        self.depts.mkdir(parents=True)
        self.agents = self.tmp / "agents"
        self.agents.mkdir(parents=True)
        self.soul = self.depts / "marketing-growth" / "SOUL.md"
        self.soul.parent.mkdir(parents=True)

    def receipt(self, recorded_text, live_text, ledger_digest=True):
        self.soul.write_text(live_text, encoding="utf-8")
        rec = {"files_moved": [str(self.soul)],
               "moved_hashes": {str(self.soul): sha(recorded_text),
                                "marketing-growth/SOUL.md": sha(recorded_text)}}
        if ledger_digest:
            write_json(self.tmp / "state" / "sop-transformations.json",
                       {"transformations": [{"authority": "core-05",
                                             "new_file_sha256": sha(recorded_text),
                                             "new_outside_sha256": EMPTY}]})
        return rec

    def test_all_machine_rewrite_rebaselines_with_ledger_row(self):
        rec = self.receipt(ALL_MACHINE_V1, ALL_MACHINE_V2)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        self.assertEqual(len(rec.get("moved_rebaselined") or []), 1)
        self.assertEqual(rec["moved_rebaselined"][0]["why"], "machine-only file")
        self.assertEqual(set(rec["moved_hashes"].values()), {sha(ALL_MACHINE_V2)})

    def test_two_machine_files_make_two_rows_and_acceptance(self):
        mem = self.depts / "marketing-growth" / "MEMORY.md"
        mem_text = ("<!-- CORE-05:BEGIN MEMORY -->\n# Head - memory index\nRead first.\n"
                    "<!-- CORE-05:END MEMORY -->\n")
        soul = self.soul
        soul.write_text(ALL_MACHINE_V2, encoding="utf-8")
        mem.write_text(mem_text, encoding="utf-8")
        rec = {"files_moved": [str(soul), str(mem)],
               "moved_hashes": {str(soul): sha(ALL_MACHINE_V1),
                                "marketing-growth/SOUL.md": sha(ALL_MACHINE_V1),
                                str(mem): sha(mem_text.replace("Read first.", "Read before.")),
                                "marketing-growth/MEMORY.md": sha(mem_text.replace("Read first.", "Read before."))}}
        write_json(self.tmp / "state" / "sop-transformations.json",
                   {"transformations": [{"authority": "core-05",
                                         "new_file_sha256": sha(ALL_MACHINE_V1),
                                         "new_outside_sha256": EMPTY},
                                        {"authority": "core-05",
                                         "new_file_sha256": sha(mem_text.replace("Read first.", "Read before.")),
                                         "new_outside_sha256": EMPTY}]})
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        self.assertEqual(len(rec["moved_rebaselined"]), 2)
        # control: one character of client text outside the blocks fails
        soul.write_text(ALL_MACHINE_V2 + "x", encoding="utf-8")
        rec2 = {"files_moved": [str(soul)],
                "moved_hashes": {str(soul): sha(ALL_MACHINE_V1)}}
        ok2, why2 = CONV._moved_digests_ok(rec2, [self.depts], self.agents, box=self.box)
        self.assertFalse(ok2)
        self.assertIn("moved file digest mismatch", why2)

    def test_no_ledger_and_no_outside_digest_fails(self):
        rec = self.receipt(ALL_MACHINE_V1, ALL_MACHINE_V2, ledger_digest=False)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertFalse(ok)
        self.assertIn("moved file digest mismatch", why)

    def test_outside_empty_digest_alone_also_proves(self):
        rec = self.receipt(ALL_MACHINE_V1, ALL_MACHINE_V2, ledger_digest=False)
        rec["moved_hashes_outside"] = {sha(ALL_MACHINE_V1): EMPTY}
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))

    def test_client_text_lost_is_not_a_pass(self):
        # recorded had client text, live is all machine: a loss, never a rebaseline
        rec = self.receipt(CLIENT_BASE, ALL_MACHINE_V1)
        rec["moved_hashes"][str(self.soul)] = sha(CLIENT_BASE)
        rec["moved_hashes"]["marketing-growth/SOUL.md"] = sha(CLIENT_BASE)
        # the ledger truthfully says the recorded version HAD client text
        write_json(self.tmp / "state" / "sop-transformations.json",
                   {"transformations": [{"authority": "core-05",
                                         "new_file_sha256": sha(CLIENT_BASE),
                                         "new_outside_sha256": sha("client words\n")}]})
        ok, _why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertFalse(ok)
        self.assertFalse(rec.get("moved_rebaselined"))

    def test_rewrite_in_progress_flushed_when_box_has_receipt(self):
        rec = self.receipt(ALL_MACHINE_V1, ALL_MACHINE_V2)
        CONV.flush_receipt(self.box, rec)
        CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        on_disk = json.loads(self.box.receipt.read_text())
        self.assertEqual(on_disk["moved_hashes"][str(self.soul)], sha(ALL_MACHINE_V2))


class B2ArchivedAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fable-b2-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.box = CONV.Box(self.tmp)
        self.depts = self.tmp / "workspace" / "departments"
        self.depts.mkdir(parents=True)
        self.agents = self.tmp / "agents"
        self.agents.mkdir(parents=True)
        self.tools = self.agents / "dept-accounting" / "TOOLS.md"
        self.tools.parent.mkdir(parents=True)
        (self.tools.parent / "agent").mkdir()
        self.tools.write_text("# Tools\nclient tools text\n", encoding="utf-8")
        self.recorded = sha(self.tools.read_bytes())
        self.rec = {"files_moved": [str(self.tools)],
                    "moved_hashes": {"dept-accounting/TOOLS.md": self.recorded},
                    "retired": [{"id": "dept-accounting", "done": True}]}

    def test_archived_folder_file_passes_by_digest(self):
        dest = self.tmp / "agents-retired" / "dept-accounting"
        dest.parent.mkdir(parents=True)
        shutil.move(str(self.tools.parent), str(dest))
        ok, why = CONV._moved_digests_ok(dict(self.rec, files_moved=[]), [self.depts],
                                         self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))

    def test_files_moved_absolute_row_finds_archived_file(self):
        # Fold shape: files_moved holds agents/<id>/TOOLS.md; after the fold
        # the file is under agents-retired/<id>/TOOLS.md.
        dest = self.tmp / "agents-retired" / "dept-accounting"
        dest.parent.mkdir(parents=True)
        shutil.move(str(self.tools.parent), str(dest))
        ok, why = CONV._moved_digests_ok(self.rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        # control: tamper with the archived copy -> mismatch
        (dest / "TOOLS.md").write_text("# Tools\nedited\n", encoding="utf-8")
        rec2 = {"files_moved": [str(self.tools)],
                "moved_hashes": {"dept-accounting/TOOLS.md": self.recorded},
                "retired": [{"id": "dept-accounting", "done": True}]}
        ok2, why2 = CONV._moved_digests_ok(rec2, [self.depts], self.agents, box=self.box)
        self.assertFalse(ok2)
        self.assertIn("digest mismatch", why2)

    def test_suffixed_archive_passes(self):
        dest = self.tmp / "agents-retired" / "dept-accounting-2"
        dest.parent.mkdir(parents=True)
        shutil.move(str(self.tools.parent), str(dest))
        ok, why = CONV._moved_digests_ok(dict(self.rec, files_moved=[]), [self.depts],
                                         self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))

    def test_missing_archived_file_fails(self):
        shutil.rmtree(self.tools.parent)
        ok, why = CONV._moved_digests_ok(dict(self.rec, files_moved=[]), [self.depts],
                                         self.agents, box=self.box)
        self.assertFalse(ok)
        self.assertIn("moved file missing", why)

    def test_archive_rewrites_absolute_key_and_row(self):
        dest = self.tmp / "agents-retired" / "dept-accounting"
        self.assertTrue(CONV._rewrite_moved_keys_for_archive(self.rec, self.tools.parent, dest))
        self.assertIn(str(dest / "TOOLS.md"), self.rec["moved_hashes"])
        self.assertNotIn("dept-accounting/TOOLS.md", self.rec["moved_hashes"])
        self.assertEqual(self.rec["files_moved"], [str(dest / "TOOLS.md")])

    def test_archive_agent_folder_rewrites_receipt_in_the_fold(self):
        # record an absolute agents/<id>/ path and a relative key, then run the
        # real archive function: the receipt keys follow the folder.
        rec = {"files_moved": [],
               "moved_hashes": {str(self.tools): self.recorded,
                                "dept-accounting/TOOLS.md": self.recorded}}
        saved = CONV._archive_precondition
        CONV._archive_precondition = lambda box, aid: (True, "")
        try:
            out = CONV._archive_agent_folder(self.box, "dept-accounting", head_id=None,
                                             receipt=rec)
        finally:
            CONV._archive_precondition = saved
        self.assertTrue(out)
        dest = self.tmp / "agents-retired" / "dept-accounting"
        self.assertIn(str(dest / "TOOLS.md"), rec["moved_hashes"])
        self.assertNotIn("dept-accounting/TOOLS.md", rec["moved_hashes"])
        self.assertEqual(rec["moved_hashes"][str(dest / "TOOLS.md")], self.recorded)
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))


class B3NoneKeys(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fable-b3-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.box = CONV.Box(self.tmp)
        self.depts = self.tmp / "workspace" / "departments"
        self.depts.mkdir(parents=True)
        self.agents = self.tmp / "agents"
        self.agents.mkdir(parents=True)

    def test_none_key_is_dropped_and_listed_once(self):
        rec = {"files_moved": ["None/IDENTITY.md"],
               "moved_hashes": {"None/IDENTITY.md": sha("x")}}
        ok, why = CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        self.assertEqual([r["path"] for r in rec["moved_dropped"]], ["None/IDENTITY.md"])
        CONV._moved_digests_ok(rec, [self.depts], self.agents, box=self.box)
        self.assertEqual(len(rec["moved_dropped"]), 1)

    def test_record_moved_refuses_none_key(self):
        real = self.tmp / "something" / "IDENTITY.md"
        real.parent.mkdir(parents=True)
        real.write_text("x\n", encoding="utf-8")
        rel = {"None": self.agents}
        orig = CONV._rel_keys

        def fake_rel(text, dr, ad):
            return {str(real), "None/IDENTITY.md"}

        CONV._rel_keys = fake_rel
        try:
            with self.assertRaises(CONV.HeadFilesFailed):
                CONV._record_moved({}, [str(real)], None, self.agents)
        finally:
            CONV._rel_keys = orig
        _ = rel


class B4RewriteInProgress(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fable-b4-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.box = CONV.Box(self.tmp)
        self.depts = self.tmp / "workspace" / "departments" / "marketing-growth"
        self.depts.mkdir(parents=True)
        self.agents = self.tmp / "agents"
        self.agents.mkdir(parents=True)
        self.ident = self.depts / "IDENTITY.md"
        self.v1 = ("# Head\n<!-- CORE-05:BEGIN IDENTITY -->\nv1\n<!-- CORE-05:END IDENTITY -->\n\n"
                   + "client words\n")
        self.v2 = ("# Head\n<!-- CORE-05:BEGIN IDENTITY -->\nv2 changed\n<!-- CORE-05:END IDENTITY -->\n\n"
                   + "client words\n")
        self.ident.write_text(self.v1, encoding="utf-8")
        write_json(self.box.config, {"agents": {"entries": {"main": {"name": "CEO"}}}})

    def test_killed_after_repair_finish_recovers_next_run(self):
        rec = {"files_moved": [str(self.ident)],
               "moved_hashes": {str(self.ident): sha(self.v1)}}
        write_json(self.box.receipt, rec)
        real_record = CONV._record_moved

        def boom(*a, **k):
            raise RuntimeError("killed before flush")

        def fake_finish(root, cfg, state, receipt, depts_root=None, **k):
            self.ident.write_text(self.v2, encoding="utf-8")
            return {"dangling_links": []}

        saved = CONV.repair
        fake = type("R", (), {"finish": staticmethod(fake_finish),
                              "repair_cfg": staticmethod(lambda cfg, st: [])})()
        CONV.repair, CONV._record_moved = fake, boom
        try:
            with self.assertRaises(RuntimeError):
                CONV._repair_step(self.box, {}, rec)
        finally:
            CONV.repair, CONV._record_moved = saved, real_record
        on_disk = json.loads(self.box.receipt.read_text())
        self.assertEqual(on_disk.get("rewrite_in_progress"), [str(self.ident)])

        # next run: the proof recovers the digest before judging
        rec2 = json.loads(self.box.receipt.read_text())
        ok, why = CONV._moved_digests_ok(rec2, [self.tmp / "workspace" / "departments"],
                                         self.agents, box=self.box)
        self.assertEqual((ok, why), (True, ""))
        self.assertNotIn("rewrite_in_progress", rec2)
        self.assertEqual(rec2["moved_hashes"][str(self.ident)], sha(self.v2))

    def test_client_edit_during_in_progress_is_not_recovered(self):
        rec = {"files_moved": [str(self.ident)],
               "moved_hashes": {str(self.ident): sha(self.v1)}}
        write_json(self.box.receipt, rec)
        saved = CONV.repair
        fake = type("R", (), {"finish": staticmethod(lambda *a, **k: {"dangling_links": []}),
                              "repair_cfg": staticmethod(lambda cfg, st: [])})()
        real_record = CONV._record_moved

        def boom(*a, **k):
            raise RuntimeError("killed before flush")

        CONV.repair, CONV._record_moved = fake, boom
        try:
            with self.assertRaises(RuntimeError):
                CONV._repair_step(self.box, {}, rec)
        finally:
            CONV.repair, CONV._record_moved = saved, real_record
        # someone edits client text after the kill
        self.ident.write_text(self.v2.replace("client words", "client EDITED"), encoding="utf-8")
        rec2 = json.loads(self.box.receipt.read_text())
        ok, _why = CONV._moved_digests_ok(rec2, [self.tmp / "workspace" / "departments"],
                                          self.agents, box=self.box)
        self.assertFalse(ok)
        self.assertNotIn("rewrite_in_progress", rec2)


class B5MismatchList(unittest.TestCase):
    def test_two_bad_files_list_two_rows(self):
        tmp = Path(tempfile.mkdtemp(prefix="fable-b5-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        depts = tmp / "departments"
        depts.mkdir()
        a = depts / "a.md"
        b = depts / "b.md"
        a.write_text("changed a\n", encoding="utf-8")
        b.write_text("changed b\n", encoding="utf-8")
        rec = {"files_moved": [str(a), str(b)],
               "moved_hashes": {str(a): sha("old a\n"), str(b): sha("old b\n")}}
        ok, why = CONV._moved_digests_ok(rec, [depts], None)
        self.assertFalse(ok)
        self.assertEqual(len(rec["moved_mismatches"]), 2)
        self.assertEqual(why, rec["moved_mismatches"][0]["why"])
        self.assertIn("a.md", why)
        self.assertIn("b.md", rec["moved_mismatches"][1]["why"])


class B6ArchivedSoulPrior(unittest.TestCase):
    def test_soul_archive_with_recorded_digest_and_equal_client_text_passes(self):
        recorded = "# Soul\n\nclient words\n\n" + SOUL_BLOCK + "\n" + SCOPE_BLOCK
        live = recorded.replace("scope v1", "scope v2")
        self.assertNotEqual(sha(recorded), sha(live))
        self.assertEqual(core_files.client_text(recorded), core_files.client_text(live))
        tmp = Path(tempfile.mkdtemp(prefix="fable-b6-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        d = tmp / "marketing-growth"
        (d / "identity-archive").mkdir(parents=True)
        (d / "identity-archive" / "SOUL.20261220T073939Z.md").write_text(recorded, encoding="utf-8")
        soul = d / "SOUL.md"
        soul.write_text(live, encoding="utf-8")
        self.assertTrue(core_files.matches_archived_prior(soul, live, {sha(recorded)}))
        (d / "identity-archive" / "SOUL.20261220T073939Z.md").write_text(
            recorded.replace("client words", "other words"), encoding="utf-8")
        self.assertFalse(core_files.matches_archived_prior(soul, live, {sha(recorded)}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
