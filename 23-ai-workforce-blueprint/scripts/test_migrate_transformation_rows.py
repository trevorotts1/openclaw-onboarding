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
            # without the rows the same move is reported; with them it is not
            fails = []
            rc.path_identity_verify({"trees": [str(tree)], "hash_set": {"departments": before}}, oc, fails, [])
            self.assertEqual(fails, [], fails)
            (oc / "state" / "sop-transformations.json").unlink()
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


if __name__ == "__main__":
    unittest.main()
