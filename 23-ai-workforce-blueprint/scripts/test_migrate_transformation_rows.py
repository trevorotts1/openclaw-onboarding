#!/usr/bin/env python3
"""The department mover records every file it moves in state/sop-transformations.json,
and ready-check accepts that move (no 'path empty while identical bytes sit in another team').

    python3 -I test_migrate_transformation_rows.py
"""
import importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m)
    return m


class MoveProof(unittest.TestCase):
    def test_ready_check_accepts_the_mover_moves(self):
        mover = _load("mig_t", HERE / "migrate-departments-to-ten.py")
        rc = _load("rc_t", HERE.parent.parent / "scripts" / "ready-check.py")
        with tempfile.TemporaryDirectory() as td:
            oc = Path(td) / "oc"; (oc / "state").mkdir(parents=True)
            tree = Path(td) / "departments"
            (tree / "research").mkdir(parents=True)
            (tree / "research" / "sop-a.md").write_text("# A\nbody\n")
            (tree / "research" / "sub").mkdir()
            (tree / "research" / "sub" / "sop-b.md").write_text("# B\nbody\n")
            before = {str(tree): {str(p.relative_to(tree)): rc.sha_file(p) for p in tree.rglob("*.md")}}
            os.environ["OPENCLAW_ROOT"] = str(oc)
            os.environ["OC_MIGRATE_STATE_DB"] = ""
            try:
                mover.migrate(str(tree), apply=True, health_cmd="true", reindex_cmd="true",
                              rebind_cmd="true", receipt_path=str(Path(td) / "r.json"))
            finally:
                os.environ.pop("OPENCLAW_ROOT", None); os.environ.pop("OC_MIGRATE_STATE_DB", None)
            dept = mover.department_layout.department_of("research")
            self.assertTrue((tree / dept / "research" / "sop-a.md").is_file())
            rows = json.loads((oc / "state" / "sop-transformations.json").read_text())["transformations"]
            self.assertEqual(len(rows), 2)
            for r in rows:
                self.assertEqual(r["authority"], "migrate-departments-to-ten")
                self.assertEqual(r["old_home"], "research"); self.assertEqual(r["new_home"], dept)
                self.assertEqual(r["old_sha256"], r["new_sha256"]); self.assertTrue(r["run_id"])
            # with the rows the move is not reported; a copy that lands in a DIFFERENT specialty still is
            # (a group nesting alone is a fold move and needs no row since the dec20 fold rules)
            fails = []
            rc.path_identity_verify({"trees": [str(tree)], "hash_set": {"departments": before}}, oc, fails, [])
            self.assertEqual(fails, [], fails)
            (oc / "state" / "sop-transformations.json").unlink()
            (tree / dept / "project-architecture-office").mkdir()
            for f in sorted((tree / dept / "research").rglob("*.md")):
                f.rename(tree / dept / "project-architecture-office" / f.name)
            fails = []
            rc.path_identity_verify({"trees": [str(tree)], "hash_set": {"departments": before}}, oc, fails, [])
            self.assertTrue(any("another team" in f for f in fails), fails)

    def test_rows_use_the_command_center_sop_ids(self):
        import sqlite3
        mover = _load("mig_t2", HERE / "migrate-departments-to-ten.py")
        rc = _load("rc_t2", HERE.parent.parent / "scripts" / "ready-check.py")
        sid = "573e6637-66c4-4c23-8f01-107060b2546a"
        with tempfile.TemporaryDirectory() as td:
            oc = Path(td) / "oc"; (oc / "state").mkdir(parents=True)
            tree = Path(td) / "departments"; (tree / "research").mkdir(parents=True)
            f = tree / "research" / "sop-a.md"; f.write_text("# A\nbody\n")
            db = Path(td) / "mc.db"
            con = sqlite3.connect(str(db))
            con.execute("create table sops (id text primary key, name text, slug text, file_path text, home_department text, specialty text)")
            con.execute("insert into sops values (?,?,?,?,?,?)", (sid, "A", "sop-a", str(f), "research", "research"))
            con.commit()
            before = {"trees": [str(tree)], "sop_company_map": rc.sop_company_map(db, [tree]), "cc_db_path": str(db)}
            os.environ.update(OPENCLAW_ROOT=str(oc), OC_MIGRATE_STATE_DB="", OC_MIGRATE_CC_DB=str(db))
            try:
                mover.migrate(str(tree), apply=True, health_cmd="true", reindex_cmd="true",
                              rebind_cmd="true", receipt_path=str(Path(td) / "r.json"))
            finally:
                for k in ("OPENCLAW_ROOT", "OC_MIGRATE_STATE_DB", "OC_MIGRATE_CC_DB"): os.environ.pop(k, None)
            dept = mover.department_layout.department_of("research")
            rows = json.loads((oc / "state" / "sop-transformations.json").read_text())["transformations"]
            self.assertEqual([r["sop_id"] for r in rows], [sid])
            # the reindex step repoints the row; ready-check must accept the new home and path
            con.execute("update sops set file_path=?, home_department=?", (str(tree / dept / "research" / "sop-a.md"), dept))
            con.commit(); con.close()
            rc.cc_db = lambda root: db
            fails = []
            rc.sop_identity_verify(before, oc, fails, [])
            self.assertEqual([x for x in fails if "SOP" in x], [], fails)
            (oc / "state" / "sop-transformations.json").unlink()
            fails = []
            rc.sop_identity_verify(before, oc, fails, [])
            self.assertTrue(any("home changed" in x for x in fails), fails)


class BackfillMovedTree(unittest.TestCase):
    """S1: a tree moved before Dec 16 has no transformation rows; the mover
    backfills one row per file already in the new layout, including a file
    whose hash was never shipped, and a second run adds nothing."""

    def _moved_tree(self, td):
        """A ten-department tree already in the new layout with one old-name
        folder (research -> leadership-planning), a client-added SOP and its
        pre-consolidation Command Center rows (old home spelling)."""
        import sqlite3, shutil
        oc = Path(td) / "oc"; (oc / "state").mkdir(parents=True)
        tree = Path(td) / "departments"
        real = tree / "leadership-planning" / "research"
        (real / "sops").mkdir(parents=True)
        (tree / "leadership-planning" / ".department-container").write_text("", encoding="utf-8")
        (real / "sops" / "a.md").write_text("# A\nbody\n")
        # a client's own SOP we never shipped (hash not in any shipped list)
        (real / "sops" / "client-added.md").write_text("# Client\nmade here\n")
        (tree / "research").symlink_to("leadership-planning/research", target_is_directory=True)
        db = Path(td) / "mc.db"
        con = sqlite3.connect(str(db))
        con.execute("create table sops (id text primary key, name text, slug text, "
                    "file_path text, home_department text, specialty text)")
        con.execute("insert into sops values (?,?,?,?,?,?)",
                    ("573e6637-66c4-4c23-8f01-107060b2546a", "A", "sop-a",
                     "research/sops/a.md", "research", "research"))
        con.commit()
        before = {"trees": [str(tree)],
                  "sop_company_map": rc_module().sop_company_map(db, [tree]),
                  "cc_db_path": str(db)}
        # what the Command Center does on the upgrade: home moves to the department
        con.execute("update sops set home_department=? where id=?",
                    ("leadership-planning", "573e6637-66c4-4c23-8f01-107060b2546a"))
        con.commit(); con.close()
        return oc, tree, db, before

    def _rows(self, oc):
        try:
            return json.loads((oc / "state" / "sop-transformations.json").read_text())["transformations"]
        except (OSError, ValueError):
            return []

    def test_backfill_writes_one_row_per_file_and_a_second_run_adds_nothing(self):
        mover = _load("mig_bf", HERE / "migrate-departments-to-ten.py")
        with tempfile.TemporaryDirectory() as td:
            oc, tree, db, before = self._moved_tree(td)
            os.environ["OPENCLAW_ROOT"] = str(oc)
            os.environ["OC_MIGRATE_STATE_DB"] = ""
            os.environ["OC_MIGRATE_CC_DB"] = str(db)
            try:
                # check mode must see the pending backfill (the updater only
                # runs --apply when --check is non-zero) and must not write yet
                check = mover.migrate(str(tree), apply=False)
                self.assertEqual(check, 1, "check must report the pending backfill")
                self.assertEqual(self._rows(oc), [], "check mode must not write")
                rc1 = mover.migrate(str(tree), apply=True, health_cmd="true",
                                    reindex_cmd="true", rebind_cmd="true",
                                    receipt_path=str(Path(td) / "r.json"))
                rows = self._rows(oc)
                self.assertEqual(rc1, 0)
                # both files: the shipped one (keyed by its Command Center sop_id)
                # and the client-added one (never shipped, path-keyed fallback)
                by_path = {r["old_path"]: r for r in rows}
                self.assertEqual(sorted(by_path), ["research/sops/a.md",
                                                   "research/sops/client-added.md"])
                shipped = by_path["research/sops/a.md"]
                self.assertEqual(shipped["sop_id"], "573e6637-66c4-4c23-8f01-107060b2546a")
                for r in rows:
                    self.assertEqual(r["new_path"], "leadership-planning/" + r["old_path"])
                    self.assertEqual(r["old_home"], "research")
                    self.assertEqual(r["new_home"], "leadership-planning")
                    self.assertEqual(r["authority"], "backfill")
                    self.assertTrue(r["run_id"])
                    self.assertEqual(r["old_sha256"], r["new_sha256"])
                    self.assertEqual(r["old_file_sha256"], r["new_file_sha256"])
                    self.assertEqual(r["old_sha256"], r["old_file_sha256"])
                rc2 = mover.migrate(str(tree), apply=True, health_cmd="true",
                                    reindex_cmd="true", rebind_cmd="true",
                                    receipt_path=str(Path(td) / "r2.json"))
                self.assertEqual(rc2, 0)
                self.assertEqual(len(self._rows(oc)), len(rows), "a second run must add nothing")
                self.assertEqual(mover.migrate(str(tree), apply=False), 0,
                                 "check is clean once the backfill rows exist")
            finally:
                for k in ("OPENCLAW_ROOT", "OC_MIGRATE_STATE_DB", "OC_MIGRATE_CC_DB"):
                    os.environ.pop(k, None)

    def test_ready_check_no_longer_reports_home_changed_after_backfill(self):
        mover = _load("mig_bf2", HERE / "migrate-departments-to-ten.py")
        rc = rc_module()
        with tempfile.TemporaryDirectory() as td:
            oc, tree, db, before = self._moved_tree(td)
            os.environ["OPENCLAW_ROOT"] = str(oc)
            os.environ["OC_MIGRATE_STATE_DB"] = ""
            os.environ["OC_MIGRATE_CC_DB"] = str(db)
            try:
                rc.cc_db = lambda root, _db=db: _db
                fails = []
                rc.sop_identity_verify(before, oc, fails, [])
                self.assertTrue(any("home changed" in x for x in fails), fails)
                mover.migrate(str(tree), apply=True, health_cmd="true",
                              reindex_cmd="true", rebind_cmd="true",
                              receipt_path=str(Path(td) / "r.json"))
                fails = []
                rc.sop_identity_verify(before, oc, fails, [])
                self.assertFalse(any("home changed" in x for x in fails), fails)
            finally:
                for k in ("OPENCLAW_ROOT", "OC_MIGRATE_STATE_DB", "OC_MIGRATE_CC_DB"):
                    os.environ.pop(k, None)


class Dedupe(unittest.TestCase):
    ROW = {"sop_id": "s1", "old_path": "a/x.md", "new_path": "d/a/x.md",
           "old_sha256": "1", "new_sha256": "1"}

    def _oc(self, td):
        oc = Path(td) / "oc"; (oc / "state").mkdir(parents=True)
        os.environ["OPENCLAW_ROOT"] = str(oc)
        return oc, oc / "state" / "sop-transformations.json"

    def test_rerun_does_not_reappend(self):
        mover = _load("mig_d", HERE / "migrate-departments-to-ten.py")
        with tempfile.TemporaryDirectory() as td:
            oc, f = self._oc(td)
            try:
                for run in ("r1", "r2"):
                    mover._write_transformations(Path(td) / "departments", [dict(self.ROW)], run)
                other = dict(self.ROW, new_sha256="2")
                mover._write_transformations(Path(td) / "departments", [other], "r3")
            finally:
                os.environ.pop("OPENCLAW_ROOT", None)
            self.assertEqual(len(json.loads(f.read_text())["transformations"]), 2)

    def test_compaction_drops_exact_duplicates_only(self):
        mover = _load("mig_c", HERE / "migrate-departments-to-ten.py")
        with tempfile.TemporaryDirectory() as td:
            oc, f = self._oc(td)
            a = dict(self.ROW, run_id="r1", authority="backfill")
            # the operator-box shape: the same move re-appended by later runs
            dups = [dict(a), dict(a, run_id="r2"), dict(a, run_id="r3", authority="migrate-departments-to-ten")]
            distinct = [dict(a, new_sha256="2"), dict(a, new_home="other"),
                        dict(a, sop_id="s2"), {k: v for k, v in a.items() if k != "authority"}]
            f.write_text(json.dumps({"transformations": [a] + dups + distinct, "keep": 1}))
            try:
                self.assertEqual(mover.compact_transformations(str(oc)), 3)
                self.assertEqual(mover.compact_transformations(str(oc)), 0)
            finally:
                os.environ.pop("OPENCLAW_ROOT", None)
            data = json.loads(f.read_text())
            self.assertEqual(data["transformations"], [a] + distinct)
            self.assertEqual(data["keep"], 1)
            self.assertFalse(f.with_name(f.name + ".tmp").exists())


def rc_module():
    return _load("rc_bf", HERE.parent.parent / "scripts" / "ready-check.py")


if __name__ == "__main__":
    unittest.main()
