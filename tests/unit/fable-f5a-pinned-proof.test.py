#!/usr/bin/env python3
"""FABLE-F5A: proof runs only from pinned copy; legacy symlink DB refused.

Fixture only: temp roots + sqlite DBs, never a live box DB.
 1. Running consolidation-proof.py copied under fleet-refresh/onboarding/
    -> UNREAD refused stale clone, rc 2, tool not executed past guard.
 2. cc_db_path: DATABASE_PATH naming a symlinked DB -> not returned.
 3. cc_db_path fallback <cc>/mission-control.db symlink -> not returned.
 4. cc_dir with no state file: projects/command-center is NOT a candidate;
    projects/mission-control wins.
Run: python3 tests/unit/fable-f5a-pinned-proof.test.py
"""
import importlib.util, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROOF = REPO / "scripts" / "consolidation-proof.py"

def load_proof(path=PROOF, name="proof_f5a"):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def make_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE sops (id INTEGER PRIMARY KEY)")
    con.commit(); con.close()
    return path

class F5AProof(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.base = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def test_stale_clone_copy_refused(self):
        clone_dir = self.base / "fleet-refresh" / "onboarding" / "scripts"
        clone_dir.mkdir(parents=True)
        clone = clone_dir / "consolidation-proof.py"
        shutil.copy(str(PROOF), str(clone))
        r = subprocess.run([sys.executable, "-I", str(clone), "verify", "--before", str(self.base / "x.json")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("refused stale clone", r.stdout + r.stderr)
        self.assertIn("fleet-refresh/onboarding", r.stdout + r.stderr)

    def test_symlink_database_path_refused(self):
        mod = load_proof()
        real = make_db(self.base / "live" / "mission-control.db")
        link = self.base / "cc" / "mission-control.db"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(real)
        (self.base / "cc" / ".env.local").write_text("DATABASE_PATH=%s\n" % link)
        got = mod.cc_db_path(self.base / "cc")
        self.assertIsNone(got, "symlinked DATABASE_PATH must never resolve")

    def test_symlink_fallback_db_refused(self):
        mod = load_proof()
        real = make_db(self.base / "legacy" / "mission-control.db")
        cc = self.base / "cc2"; cc.mkdir()
        (cc / "mission-control.db").symlink_to(real)
        got = mod.cc_db_path(cc)
        self.assertIsNone(got, "symlinked fallback DB must never resolve")

    def test_command_center_checkout_not_a_candidate(self):
        mod = load_proof()
        home = self.base / "home"; home.mkdir()
        (home / "projects" / "command-center").mkdir(parents=True)
        (home / "projects" / "mission-control").mkdir(parents=True)
        old_root = mod.openclaw_root
        mod.openclaw_root = lambda: home / ".openclaw"
        old_state = mod.cc_state
        mod.cc_state = lambda: {}
        old_env = os.environ.pop("CC_DIR", None)
        try:
            got = mod.cc_dir()
        finally:
            mod.openclaw_root = old_root; mod.cc_state = old_state
            if old_env is not None: os.environ["CC_DIR"] = old_env
        self.assertEqual(got, home / "projects" / "mission-control")

if __name__ == "__main__":
    unittest.main()
