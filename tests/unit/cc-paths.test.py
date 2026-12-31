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

    def test_k4_checkout_db_beats_a_stale_shadow_in_parent_data(self):
        # 2026-12-31: an abandoned copy at <cc.parent>/data (migration 148) sits
        # beside the live checkout DB (198); the checkout's own DB must win.
        cc = make_checkout(self.base / "projects" / "command-center", ["001", "148", "198"])
        live = make_db(cc / "mission-control.db", ["001", "198"])
        shadow = make_db(self.base / "projects" / "data" / "mission-control.db", ["001", "148"])
        write_state(self.root, cc)

        out = self.run_cli(None)

        self.assertEqual(out["cc_db_path"], str(live), out)
        self.assertFalse(out["refused"], out)
        self.assertNotIn(str(live), out["stale_candidates"])
        self.assertTrue(shadow.is_file(), "the shadow copy is never deleted")
        self.assertEqual(out["db_max_migration"], 198)

    def test_k5_a_current_candidate_still_wins_over_a_stale_checkout_db(self):
        cc = make_checkout(self.base / "projects" / "command-center", ["001", "198"])
        make_db(cc / "mission-control.db", ["001", "148"])
        current = make_db(self.base / "projects" / "data" / "mission-control.db", ["001", "198"])
        write_state(self.root, cc)

        out = self.run_cli(None)

        self.assertEqual(out["cc_db_path"], str(current), out)
        self.assertFalse(out["refused"], out)


class Deployment(unittest.TestCase):
    """Z22: one deployment status every consumer publishes, and no empty DB is ever created."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.home = self.base / "home"; self.home.mkdir()
        self.root = self.base / "openclaw"
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("DATABASE_PATH", "OPENCLAW_ROOT")}
        self.env["HOME"] = str(self.home)

    def tearDown(self):
        self._tmp.cleanup()

    def run_dep(self):
        cmd = [sys.executable, "-I", str(SCRIPT), "--deployment", "--json", "--root", str(self.root)]
        proc = subprocess.run(cmd, capture_output=True, text=True, env=self.env, timeout=60)
        return proc.returncode, json.loads(proc.stdout)

    def build_state(self, **kw):
        ws = self.root / "workspace"; ws.mkdir(parents=True, exist_ok=True)
        (ws / ".workforce-build-state.json").write_text(json.dumps(kw), encoding="utf-8")

    def test_d1_no_state_file_and_no_checkout_is_not_installed_never_a_failure(self):
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "not-installed", out)
        self.assertEqual(rc, 0, "an intentionally absent dashboard exits 0")

    def test_d2_state_file_naming_a_gone_checkout_is_service_missing_and_blocks(self):
        write_state(self.root, self.base / "gone")
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "service-missing", out)
        self.assertNotEqual(rc, 0, "an expected service that is missing blocks")

    def test_d3_incomplete_interview_is_its_own_status(self):
        cc = make_checkout(self.base / "cc", ["001"])
        make_db(cc / "mission-control.db", ["001"])
        write_state(self.root, cc)
        self.build_state(interviewComplete=False)
        _, out = self.run_dep()
        self.assertEqual(out["status"], "interview-pending", out)

    def test_d4_stale_db_beside_the_live_instance_is_refused_not_selected(self):
        cc = make_checkout(self.base / "cc", ["001", "187"])
        make_db(cc / "mission-control.db", ["001", "131"])   # the live DB lags its checkout
        newer = make_db(self.base / "elsewhere" / "mission-control.db", ["001", "190"])
        write_state(self.root, cc)
        self.build_state(interviewComplete=True)
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "stale-db", out)
        self.assertIsNone(out["database"], "a stale database is never returned as the active one")
        self.assertNotEqual(rc, 0)
        self.assertTrue(newer.is_file(), "the newer sibling is reported, never adopted")

    def test_d5_database_serving_another_company_is_wrong_company(self):
        cc = make_checkout(self.base / "cc", ["001"])
        db = make_db(cc / "mission-control.db", ["001"])
        con = sqlite3.connect(db); con.execute("CREATE TABLE companies (id TEXT, slug TEXT)")
        con.execute("INSERT INTO companies VALUES ('c1','other-co')"); con.commit(); con.close()
        write_state(self.root, cc)
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "wrong-company", out)
        self.assertEqual(out["client"], "acme")
        self.assertNotEqual(rc, 0)

    def test_d6_read_only_discovery_never_creates_an_empty_database(self):
        cc = make_checkout(self.base / "cc", ["001"])
        write_state(self.root, cc)
        self.build_state(interviewComplete=True)
        before = sorted(p for p in self.base.rglob("*.db"))
        self.run_dep()
        self.assertEqual(sorted(p for p in self.base.rglob("*.db")), before,
                         "the resolve must never create a database file")

    def test_d8_state_absent_with_legacy_candidate_is_not_installed(self):
        skills = self.root / "skills"; skills.mkdir(parents=True, exist_ok=True)
        (skills / ".command-center-state").write_text("state=absent\ndir=\nhead=\nbranch=\nchecked_utc=x\n", encoding="utf-8")
        legacy = make_checkout(self.home / "projects" / "command-center", ["001"])
        ldb = make_db(legacy / "mission-control.db", ["001"])
        con = sqlite3.connect(ldb); con.execute("CREATE TABLE companies (id TEXT, slug TEXT)")
        con.execute("INSERT INTO companies VALUES ('c1','old-client')"); con.commit(); con.close()
        (legacy / ".env.local").write_text("", encoding="utf-8")
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "not-installed", out)
        self.assertEqual(rc, 0, out)
        self.assertIsNone(out["installation"], out)
        self.assertIsNone(out["database"], out)

    def test_d9_gone_checkout_with_legacy_installation_database_are_none(self):
        write_state(self.root, self.base / "gone")
        legacy = make_checkout(self.home / "projects" / "command-center", ["001"])
        make_db(legacy / "mission-control.db", ["001"])
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "service-missing", out)
        self.assertIsNone(out["installation"], out)
        self.assertIsNone(out["database"], out)

    def test_d10_multi_company_db_missing_selected_is_wrong_company(self):
        cc = make_checkout(self.base / "cc", ["001"])
        db = make_db(cc / "mission-control.db", ["001"])
        con = sqlite3.connect(db); con.execute("CREATE TABLE companies (id TEXT, slug TEXT)")
        con.execute("INSERT INTO companies VALUES ('c1','default')")
        con.execute("INSERT INTO companies VALUES ('c2','other-co')"); con.commit(); con.close()
        write_state(self.root, cc)
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "wrong-company", out)
        self.assertNotEqual(rc, 0)

    def test_d11_multi_company_db_containing_selected_is_current(self):
        cc = make_checkout(self.base / "cc", ["001"])
        db = make_db(cc / "mission-control.db", ["001"])
        con = sqlite3.connect(db); con.execute("CREATE TABLE companies (id TEXT, slug TEXT)")
        con.execute("INSERT INTO companies VALUES ('c1','acme')")
        con.execute("INSERT INTO companies VALUES ('c2','other-co')"); con.commit(); con.close()
        write_state(self.root, cc)
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "current", out)
        self.assertEqual(rc, 0)

    def test_d12_workspace_from_env_local(self):
        cc = make_checkout(self.base / "cc", ["001"])
        db = make_db(cc / "mission-control.db", ["001"])
        con = sqlite3.connect(db); con.execute("CREATE TABLE companies (id TEXT, slug TEXT)")
        con.execute("INSERT INTO companies VALUES ('c1','acme')"); con.commit(); con.close()
        (cc / ".env.local").write_text("CC_WORKSPACE=ws-known\n", encoding="utf-8")
        write_state(self.root, cc)
        self.build_state(interviewComplete=True, companySlug="acme")
        env = dict(self.env); env["CC_WORKSPACE"] = ""
        cmd = [sys.executable, "-I", str(SCRIPT), "--deployment", "--json", "--root", str(self.root)]
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
        out = json.loads(proc.stdout)
        self.assertEqual(out["workspace"], "ws-known", out)

    def test_d13_interview_pending_resolves_the_current_database_over_a_shadow(self):
        # 2026-12-31: the box's interview is incomplete (status interview-pending)
        # yet the deployment tuple must still name the live DB, not the stale copy.
        cc = make_checkout(self.base / "projects" / "command-center", ["001", "148", "198"])
        live = make_db(cc / "mission-control.db", ["001", "198"])
        make_db(self.base / "projects" / "data" / "mission-control.db", ["001", "148"])
        write_state(self.root, cc)
        self.build_state(interviewComplete=False)
        _, out = self.run_dep()
        self.assertEqual(out["status"], "interview-pending", out)
        self.assertEqual(out["database"], str(live), out)
        self.assertEqual(out["db_max_migration"], 198, out)

    def test_d7_healthy_box_is_current(self):
        cc = make_checkout(self.base / "cc", ["001", "187"])
        db = make_db(cc / "mission-control.db", ["001", "187"])
        con = sqlite3.connect(db); con.execute("CREATE TABLE companies (id TEXT, slug TEXT)")
        con.execute("INSERT INTO companies VALUES ('c1','acme')"); con.commit(); con.close()
        write_state(self.root, cc)
        self.build_state(interviewComplete=True, companySlug="acme")
        rc, out = self.run_dep()
        self.assertEqual(out["status"], "current", out)
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
