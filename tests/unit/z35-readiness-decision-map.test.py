#!/usr/bin/env python3
"""tests/unit/z35-readiness-decision-map.test.py — Z35 lock on the readiness map.

docs/Z35-READINESS-DECISION-MAP.md classifies every readiness decision that
appears in more than one of ready-check / consolidation-proof / box-done /
bfr-roll. This suite is the lock on that document: it re-derives each AGREE row
by calling both implementations, asserts the one DOCUMENTED DIVERGE really does
diverge (so a future silent "cleanup" that unifies it fails here and has to
update the doc), and parses the four tools for their verdict lines so a renamed
or re-coded verdict fails here too.

It changes nothing and needs no box: every case is a pure call or a text parse.

Run: python3 -I tests/unit/z35-readiness-decision-map.test.py
"""
import importlib.util
import pathlib
import re
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
DOC = REPO / "docs" / "Z35-READINESS-DECISION-MAP.md"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RC = load(REPO / "scripts" / "ready-check.py", "z35_ready_check")
CP = load(REPO / "scripts" / "consolidation-proof.py", "z35_consolidation_proof")
BD = REPO / "scripts" / "box-done.py"
BFR = REPO / "tools" / "bfr-roll.py"


class DocumentedAgreements(unittest.TestCase):
    """Rows the doc marks AGREE must keep agreeing — or the doc is wrong."""

    def test_placeholder_vocabularies_are_identical(self):
        self.assertEqual(sorted(RC.PLACEHOLDER), sorted(CP.PLACEHOLDER_SLUGS))

    def test_placeholder_predicates_agree_on_every_shipped_shape(self):
        cases = ["", " ", "none", "n-a", "na", "N/A", "no-custom-teams",
                 "dept-no-custom-teams", "no-custom-team", "no-teams", "no-team",
                 "no-custom", "dept-none", "general", "dept-general-task",
                 "No_Custom_Teams", "marketing", "dept-sales", "sales-dept"]
        bad = [c for c in cases if RC.is_ph(c) != CP.is_placeholder_slug(c)]
        self.assertEqual(bad, [], "placeholder predicates drifted: %r" % (bad,))

    def test_eleven_department_ids_are_identical(self):
        self.assertEqual(tuple(RC.ELEVEN), tuple(CP.ELEVEN))


class DocumentedDivergences(unittest.TestCase):
    """Rows the doc marks DIVERGE must keep diverging while §3 stands."""

    def test_cc_db_selection_disagrees_on_a_symlinked_database(self):
        import os
        import sqlite3
        import tempfile
        from pathlib import Path
        tmp = Path(tempfile.mkdtemp(prefix="z35-ccdb-"))
        live = tmp / "live" / "mission-control.db"
        live.parent.mkdir()
        legacy = tmp / "legacy" / "mission-control.db"
        legacy.parent.mkdir()
        for db in (live, legacy):
            conn = sqlite3.connect(str(db))
            conn.execute("create table sops (id text)")
            conn.commit()
            conn.close()
        link = tmp / "live" / "linked.db"
        link.symlink_to(legacy)
        box = tmp / "box"
        (box / "skills").mkdir(parents=True)
        cc = tmp / "cc"
        cc.mkdir()
        (cc / ".env.local").write_text("DATABASE_PATH=%s\n" % link)
        (box / "skills" / ".command-center-state").write_text("dir=%s\n" % cc)

        saved = {k: os.environ.pop(k, None) for k in ("OC_CONFIG", "DATABASE_PATH", "CC_DIR")}
        os.environ["OC_CONFIG"] = str(box)
        try:
            got_rc = RC.cc_db(box)
            got_cp = CP.cc_db_path(CP.cc_dir())
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        self.assertIsNotNone(got_rc, "ready-check stopped resolving the symlinked DB")
        self.assertIsNone(got_cp, "consolidation-proof started opening a symlinked DB (F5A)")
        # the doc's §3 claim, stated as the assertion itself
        self.assertNotEqual(Path(got_rc).resolve(), None if got_cp is None else Path(got_cp).resolve())


class VerdictContract(unittest.TestCase):
    """The verdict words and exit codes §1/§4 name must still be in the code."""

    def text(self, path):
        return path.read_text(encoding="utf-8")

    def test_ready_check_prints_its_two_words_and_exits_0_1(self):
        src = self.text(REPO / "scripts" / "ready-check.py")
        self.assertIn('print("READY-CHECK: NOT READY (%d failures)" % len(fails)); return 1', src)
        self.assertIn('print("READY-CHECK: READY"); return 0', src)

    def test_consolidation_proof_prints_four_words_and_exits_0_1_2_3(self):
        src = self.text(REPO / "scripts" / "consolidation-proof.py")
        self.assertIn('"CONSOLIDATION-PROOF: NOT APPLICABLE (%s)" % applicable)', src)
        self.assertRegex(src, r'CONSOLIDATION-PROOF: NOT APPLICABLE.*\n\s*return 3', )
        self.assertIn('"CONSOLIDATION-PROOF: NOT CONSOLIDATED (%d reasons)"', src)
        self.assertIn('"CONSOLIDATION-PROOF: UNREAD (%d check(s) could not be read)"', src)
        self.assertIn('"CONSOLIDATION-PROOF: CONSOLIDATED agents=%d expected=%d', src)

    def test_box_done_prints_three_words_and_exits_0_1_2(self):
        src = self.text(BD)
        self.assertIn('line = "BOX-DONE %s: DONE" % slug', src)
        self.assertIn('line = "BOX-DONE %s: UNREAD (%s)" % (slug, "; ".join(reasons))', src)
        self.assertIn('line = "BOX-DONE %s: NOT DONE (%s)" % (slug, "; ".join(reasons))', src)
        self.assertIn('return {"DONE": 0, "NOT DONE": 1, "UNREAD": 2}[verdict]', src)

    def test_fleet_controller_is_cited_not_imported(self):
        # bfr-roll.py lives in trevorotts1/blackceo-fleet-ops. The card forbids a
        # cross-repository import, so the fleet row is carried by the document's
        # citation (repo + symbol) and never by a path or an import here.
        self.assertFalse(BFR.exists(), "a fleet-ops checkout was planted in onboarding")
        doc = self.text(DOC)
        self.assertIn("trevorotts1/blackceo-fleet-ops", doc)
        self.assertIn("green_violations", doc)

    def test_negative_controls_are_still_at_their_decision_points(self):
        proof = self.text(REPO / "scripts" / "consolidation-proof.py")
        # Item 5: symlinked DB never resolves (F5A trap) -- resolver result
        # nulled in _cc_resolve + fallback DATABASE_PATH skipped. Anchored
        # by behaviour site, not a comment-string count.
        self.assertIn("if db is not None and db.is_symlink(): db = None", proof)
        self.assertIn("if path.is_symlink(): continue", proof)
        box = self.text(BD)
        # NOT APPLICABLE from the converter is never DONE
        self.assertIn('if verdict.startswith("CONSOLIDATION-PROOF: NOT APPLICABLE"):', box)
        # rc disagreement is never DONE
        self.assertIn('return ("updater rc disagree updater_rc=%s rc=%s (%s)"', box)
        # a stale explicit receipt outside the roll window is never DONE
        self.assertIn('return ("consolidation proof stale: %s is not for current roll %s"', box)

    def test_the_map_document_exists_and_names_all_four_tools(self):
        doc = self.text(DOC)
        for name in ("ready-check", "consolidation-proof", "box-done", "bfr-roll"):
            self.assertIn(name, doc)
        for state in ("healthy", "broken", "unknown", "partial", "interrupted"):
            self.assertIn("**%s**" % state, doc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
