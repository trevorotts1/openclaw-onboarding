#!/usr/bin/env python3
"""A migrate run on a tree outside the home must leave that home's state files byte-identical.

    python3 -I test_no_real_home_leak.py
"""
import hashlib, importlib.util, json, os, sqlite3, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    m = importlib.util.module_from_spec(spec); sys.modules[name] = m; spec.loader.exec_module(m)
    return m


def _snapshot(home):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(home.rglob("*")) if p.is_file()}


class NoRealHomeLeak(unittest.TestCase):
    def _run(self, td, tree_parent):
        """Migrate a one-SOP tree under tree_parent with HOME=<td>/fakehome; return (home, before, after)."""
        mover = _load("mig_leak", HERE / "migrate-departments-to-ten.py")
        home = Path(td) / "fakehome"; state = home / ".openclaw" / "state"; state.mkdir(parents=True)
        sqlite3.connect(str(state / "openclaw.sqlite")).close()
        (state / "sop-transformations.json").write_text('{"transformations": []}\n')
        (state / "department-fold-moves.json").write_text('{"moves": []}\n')
        tree = Path(tree_parent) / "departments"; (tree / "research").mkdir(parents=True)
        (tree / "research" / "sop-a.md").write_text("# A\nbody\n")
        before = _snapshot(home)
        saved = {k: os.environ.pop(k, None) for k in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG", "OC_MIGRATE_STATE_DB")}
        old_home, os.environ["HOME"] = os.environ.get("HOME"), str(home)
        try:
            mover.migrate(str(tree), apply=True, health_cmd="true", reindex_cmd="true",
                          rebind_cmd="true", receipt_path=str(Path(td) / "r.json"))
        finally:
            os.environ["HOME"] = old_home
            for k, v in saved.items():
                if v is not None: os.environ[k] = v
        self.assertTrue(any(tree.rglob("sop-a.md")))
        return home, before, _snapshot(home)

    def test_tree_outside_home_never_writes_home_state(self):
        with tempfile.TemporaryDirectory() as td:
            home, before, after = self._run(td, Path(td) / "elsewhere")
            self.assertEqual(after, before)

    def test_tree_under_home_still_records_rows(self):
        # Control: the real layout (company tree beside ~/.openclaw) keeps its record.
        with tempfile.TemporaryDirectory() as td:
            home, before, after = self._run(td, Path(td) / "fakehome" / "Downloads" / "acme")
            rows = json.loads((home / ".openclaw" / "state" / "sop-transformations.json").read_text())["transformations"]
            self.assertTrue(any(r.get("old_path") == "research/sop-a.md" for r in rows), rows)


if __name__ == "__main__":
    unittest.main()
