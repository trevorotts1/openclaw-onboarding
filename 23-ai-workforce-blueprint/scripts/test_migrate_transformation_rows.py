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


if __name__ == "__main__":
    unittest.main()
