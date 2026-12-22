#!/usr/bin/env python3
"""CORE-15: a new department's head is "Head Of <Name>" (add-department.sh).

    HOME=$(mktemp -d) python3 -B test_add_department_head_name.py

Requirements 3 and 4 for custom departments, proven end to end against a
hermetic $HOME:

  A. A new department's head is "Head Of Grant Writing".
  B. With --given-name Ana, it is "Head Of Grant Writing - Ana".
  C. An explicit --head-name still wins over both.
  D. The new department is recorded in the roster state as ``origin: client``,
     and CORE-04's core_roster.py prints exactly that name for it.
  E. An existing department is not renamed (re-running keeps its own name).

The name function is IMPORTED from 23-ai-workforce-blueprint/scripts/
core_roster.py, never copied, so each case also asserts the script's own
header really is the one CORE-04 renders.

Hermeticity mirrors test_add_department_runtime.py: HOME is a throwaway temp
dir, scripts/ is a throwaway COPY (so SCRIPT_DIR-relative lookups never write
into the real repo tree), and the run refuses if /data/.openclaw exists.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent.parent
ADD_DEPT = SCRIPTS_DIR / "add-department.sh"
CORE_ROSTER = REPO_ROOT / "23-ai-workforce-blueprint" / "scripts" / "core_roster.py"

BASE_OPENCLAW_CFG = {
    "agents": {
        "defaults": {"model": "ollama/kimi-k2.6:cloud"},
        "list": [{"id": "main", "name": "Main", "workspace": "/x/main"}],
    }
}


def _make_fixture(home):
    """Hermetic $HOME with an OC_ROOT (openclaw.json + build state) and a
    mission-control.db carrying the exact schema add-department.sh expects."""
    oc_root = home / ".openclaw"
    oc_root.mkdir(parents=True, exist_ok=True)
    (oc_root / "openclaw.json").write_text(
        json.dumps(BASE_OPENCLAW_CFG, indent=2), encoding="utf-8")

    workspace_dir = oc_root / "workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    (workspace_dir / ".workforce-build-state.json").write_text(
        json.dumps({"interviewComplete": True}), encoding="utf-8")

    db_dir = home / "projects" / "command-center"
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = db_dir / "mission-control.db"
    db = sqlite3.connect(str(db_path))
    db.executescript(
        """
        CREATE TABLE workspaces (
            id TEXT PRIMARY KEY, name TEXT, slug TEXT, description TEXT,
            icon TEXT, parent TEXT, sort_order INTEGER,
            created_at TEXT, updated_at TEXT
        );
        CREATE TABLE agents (
            id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, role TEXT,
            role_type TEXT, persona TEXT, description TEXT,
            specialist_type TEXT, status TEXT, avatar_emoji TEXT,
            is_master INTEGER, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, workspace_id TEXT, department TEXT,
            title TEXT, description TEXT, status TEXT, priority TEXT,
            assigned_agent_id TEXT, created_by_agent_id TEXT,
            created_at TEXT, updated_at TEXT
        );
        """
    )
    db.commit()
    db.close()
    return oc_root, db_path


def _scripts_copy(home):
    """Repo-shaped throwaway copy so SCRIPT_DIR-relative lookups never resolve
    back into the real repo tree (see test_add_department_runtime.py).

    The copy mirrors only what add-department.sh resolves: its own scripts/
    dir, and a sibling 23-ai-workforce-blueprint/ holding CORE-04's
    core_roster.py + workforce_state.py + department-groups.json (the three
    files the name function and the state writer need). templates/ is
    deliberately absent, so upsert_role_library() no-ops exactly as it does on
    a real installed box.
    """
    dest = home / "repo" / "32-command-center-setup"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SCRIPTS_DIR, dest / "scripts")
        skill23 = dest.parent / "23-ai-workforce-blueprint"
        (skill23 / "scripts").mkdir(parents=True)
        src23 = REPO_ROOT / "23-ai-workforce-blueprint"
        for rel in ("scripts/core_roster.py", "scripts/workforce_state.py",
                    "department-groups.json"):
            shutil.copy2(src23 / rel, skill23 / rel)
    return dest / "scripts" / "add-department.sh"


def _run(home, args, script=None):
    assert not Path("/data/.openclaw").exists(), (
        "refusing to run this hermetic test: /data/.openclaw exists on this host")
    env = dict(os.environ)
    env["HOME"] = str(home)
    return subprocess.run(
        ["bash", str(script or _scripts_copy(home))] + args,
        capture_output=True, text=True, timeout=120, env=env)


def _state(home):
    return json.loads(
        (home / ".openclaw" / "workspace" / ".workforce-build-state.json")
        .read_text(encoding="utf-8"))


def _head_row(db_path, slug):
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    try:
        return db.execute(
            "SELECT name, role FROM agents WHERE workspace_id = ? "
            "AND role LIKE '%Department Head' ORDER BY created_at LIMIT 1",
            (slug,)).fetchone()
    finally:
        db.close()


def _roster_name(home):
    """Ask CORE-04's own roster what it prints for the custom department."""
    sys.path.insert(0, str(CORE_ROSTER.parent))
    import core_roster  # noqa: E402
    out = core_roster.roster(
        _state(home),
        config=json.loads(
            (home / ".openclaw" / "openclaw.json").read_text(encoding="utf-8")))
    return {h["department"]: h for h in out["custom_heads"]}


class TestNewDepartmentHeadName(unittest.TestCase):

    def test_A_new_department_head_is_head_of_name(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _, db_path = _make_fixture(home)
            r = _run(home, ["--slug", "grant-writing", "--name", "Grant Writing"])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            row = _head_row(db_path, "grant-writing")
            self.assertIsNotNone(row)
            self.assertEqual(row["name"], "Head Of Grant Writing")

    def test_B_given_name_appends_the_suffix(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _, db_path = _make_fixture(home)
            r = _run(home, ["--slug", "grant-writing", "--name", "Grant Writing",
                            "--given-name", "Ana"])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            row = _head_row(db_path, "grant-writing")
            self.assertEqual(row["name"], "Head Of Grant Writing - Ana")

    def test_C_explicit_head_name_still_wins(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _, db_path = _make_fixture(home)
            r = _run(home, ["--slug", "grant-writing", "--name", "Grant Writing",
                            "--head-name", "Grant Writing Lead", "--given-name", "Ana"])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            row = _head_row(db_path, "grant-writing")
            self.assertEqual(row["name"], "Grant Writing Lead")

    def test_D_state_records_origin_client_and_core04_prints_the_name(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _make_fixture(home)
            r = _run(home, ["--slug", "grant-writing", "--name", "Grant Writing",
                            "--given-name", "Ana"])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

            rows = {row["slug"]: row for row in _state(home)["customDepartments"]}
            self.assertIn("grant-writing", rows)
            self.assertEqual(rows["grant-writing"]["origin"], "client")
            self.assertEqual(rows["grant-writing"]["name"], "Grant Writing")

            heads = _roster_name(home)
            self.assertIn("grant-writing", heads)
            self.assertEqual(heads["grant-writing"]["name"],
                             "Head Of Grant Writing - Ana")
            self.assertEqual(heads["grant-writing"]["origin"], "client")

    def test_E_existing_department_is_not_renamed(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _, db_path = _make_fixture(home)
            first = _run(home, ["--slug", "grant-writing", "--name", "Grant Writing"])
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            before = _head_row(db_path, "grant-writing")["name"]
            self.assertEqual(before, "Head Of Grant Writing")

            # A re-run under a DIFFERENT --name, with no --head-name, would
            # compute "Head Of Something Else". The existing department keeps
            # the name it has.
            second = _run(home, ["--slug", "grant-writing", "--name", "Something Else"])
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(_head_row(db_path, "grant-writing")["name"], before)
            self.assertIn("keeping existing head name", second.stdout)

            # MUTATION PROOF: drop the keep-existing guard and E flips. The
            # re-run then names the head from its own --name.
            sys.path.insert(0, str(CORE_ROSTER.parent))
            from core_roster import head_display_name  # noqa: E402
            self.assertEqual(head_display_name("Something Else"),
                             "Head Of Something Else")
            self.assertNotEqual(head_display_name("Something Else"), before)

    # Fable Dec 21 unit J (J1/J2): a junk folder name, a junk id pattern or an
    # old/twin shape is refused on a core-v1 box before any DB row is written.
    def test_F_junk_slugs_are_refused(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _, db_path = _make_fixture(home)
            for slug in ("departments", "company", "memory", "total-departments"):
                r = _run(home, ["--slug", slug, "--name", "Not A Dept"])
                self.assertEqual(r.returncode, 1, slug + ": " + r.stdout + r.stderr)
                self.assertIn("REFUSED slug", r.stderr)
            db = sqlite3.connect(str(db_path))
            n = db.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]
            db.close()
            self.assertEqual(n, 0, "a refused slug still wrote a workspaces row")

    def test_G_core_v1_refuses_an_old_or_twin_id(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            _make_fixture(home)
            st_path = home / ".openclaw" / "workspace" / ".workforce-build-state.json"
            st = json.loads(st_path.read_text(encoding="utf-8"))
            st["rosterModel"] = "core-v1"
            st_path.write_text(json.dumps(st), encoding="utf-8")
            # Before core-v1 the twin is allowed through to the normal path; on
            # core-v1 every old/twin shape is refused.
            legacy = _run(home, ["--slug", "grant-writing", "--name", "Grant Writing"])
            self.assertEqual(legacy.returncode, 0, legacy.stdout + legacy.stderr)
            for slug in ("healer-marketing", "cc-sales", "dept-foo"):
                r = _run(home, ["--slug", slug, "--name", "Old Shape"])
                self.assertEqual(r.returncode, 1, slug + ": " + r.stdout + r.stderr)
                self.assertIn("REFUSED slug", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
