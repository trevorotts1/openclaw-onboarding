#!/usr/bin/env python3
"""WS16 k1-k3 — the ONE Command Center path resolver.

Fails on main: shared-utils/cc_paths.py does not exist there (the resolver IS
the unit). Hermetic: every case builds its own HOME and OpenClaw root under this
file's temp dir, runs cc_paths.py in a subprocess with DATABASE_PATH cleared,
and asserts on the frozen --json payload (SPEC-DEC8-ALL-FIXES Part 3.0).

  k1  three databases on disk, one named by the state file and the CC's own
      .env.local -> the resolver returns that one and lists the other two as
      stale candidates
  k2  no state file -> the existing candidates, in order
  k3  a database older than the checkout -> REFUSED, never returned as usable
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "shared-utils" / "cc_paths.py"


def make_db(path: Path, migration_ids) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE _migrations (id TEXT PRIMARY KEY)")
        con.executemany("INSERT INTO _migrations (id) VALUES (?)", [(m,) for m in migration_ids])
        con.commit()
    finally:
        con.close()
    return path


def make_checkout(path: Path, migration_ids) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    d = path / "src" / "lib" / "db"
    d.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"  {{ id: '{m}', up: () => {{}} }}," for m in migration_ids)
    (d / "migrations.ts").write_text(
        "export const migrations = [\n" + body + "\n];\n", encoding="utf-8"
    )
    return path


def write_state(root: Path, cc: Path | None) -> None:
    skills = root / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    lines = ["state=current"]
    if cc is not None:
        lines.append(f"dir={cc}")
    (skills / ".command-center-state").write_text("\n".join(lines) + "\n", encoding="utf-8")


class CcPaths(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.root = self.base / "openclaw"
        self.env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_PATH", "OPENCLAW_ROOT")}
        self.env["HOME"] = str(self.home)

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, cc_dir: Path | None):
        cmd = [sys.executable, "-I", str(SCRIPT), "--json", "--root", str(self.root)]
        if cc_dir is not None:
            cmd += ["--cc-dir", str(cc_dir)]
        proc = subprocess.run(cmd, capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(proc.returncode, 0, f"cc_paths failed: {proc.stderr}")
        return json.loads(proc.stdout)

    def test_k1_state_file_names_the_live_database_others_are_stale(self):
        cc = make_checkout(self.base / "cc-live", ["001", "187"])
        live = make_db(self.base / "live" / "mission-control.db", ["001", "187"])
        (cc / ".env.local").write_text(f"DATABASE_PATH={live}\n", encoding="utf-8")
        other_a = make_db(self.home / "data" / "mission-control.db", ["001", "131"])
        other_b = make_db(self.home / "projects" / "mission-control" / "mission-control.db", ["001", "044"])
        # A decoy candidate checkout exists too; the state file must win.
        (self.home / "projects" / "command-center").mkdir(parents=True, exist_ok=True)
        write_state(self.root, cc)

        out = self.run_cli(None)

        self.assertEqual(out["cc_dir"], str(cc))
        self.assertEqual(out["cc_db_path"], str(live))
        self.assertFalse(out["refused"])
        stale = set(out["stale_candidates"])
        self.assertIn(str(other_a), stale)
        self.assertIn(str(other_b), stale)
        self.assertNotIn(str(live), stale)
        self.assertEqual(out["db_max_migration"], 187)
        self.assertEqual(out["checkout_max_migration"], 187)

    def test_k2_no_state_file_uses_the_existing_candidates_in_order(self):
        # A decoy checkout at a path that is NOT a candidate must never win.
        make_checkout(self.home / "projects" / "mission-control", ["001", "050"])
        cc = make_checkout(self.home / "projects" / "command-center", ["001", "050"])
        db = make_db(cc / "mission-control.db", ["001", "050"])
        write_state(self.root, None)  # no state file at all

        out = self.run_cli(None)
        self.assertEqual(out["cc_dir"], str(cc), "the first EXISTING candidate wins")
        self.assertEqual(out["cc_db_path"], str(db), "no .env.local -> the CC's own default DB")

    def test_k2b_the_candidate_order_is_real_not_first_found(self):
        # Both candidates on disk: ~/projects/command-center must win over none,
        # and with the checkout gone a a decoy is still never picked.
        cc = make_checkout(self.home / "projects" / "command-center", ["001", "050"])
        make_db(cc / "mission-control.db", ["001", "050"])
        write_state(self.root, None)
        self.assertEqual(self.run_cli(None)["cc_dir"], str(cc))

        import shutil
        shutil.rmtree(cc)
        out2 = self.run_cli(None)
        self.assertIsNone(out2["cc_dir"], "no candidate exists -> no dir, never a guess")
        self.assertIsNone(out2["cc_db_path"])

    def test_k3_database_older_than_the_checkout_is_refused(self):
        cc = make_checkout(self.base / "cc-new", ["001", "187"])
        old = make_db(self.home / "data" / "mission-control.db", ["001", "131"])
        (cc / ".env.local").write_text(f"DATABASE_PATH={old}\n", encoding="utf-8")
        write_state(self.root, cc)

        out = self.run_cli(None)

        self.assertTrue(out["refused"], f"expected refusal, got {out}")
        self.assertIsNone(out["cc_db_path"], "a stale database is NEVER returned as the usable one")
        self.assertIn("stale database", (out["refusal_reason"] or ""))
        self.assertIn(str(old), out["stale_candidates"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
