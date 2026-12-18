#!/usr/bin/env python3
"""D2 (fleet roll, Dec 17 revision 3): the board join agrees with a consolidated
box.

An interview-not-finished box that a converter folded (rosterModel core-v1) has
a board with its old specialty rows AND the eleven department group rows on it,
and a chosen list of the old specialty slugs. Before: the join keyed every slug
to itself, so the department group rows (and the department trees) landed in
DISPLAYED_NOT_CHOSEN / DISPLAYED_NOT_PROVISIONED. Now: on a consolidated box
all three layers key to the owning department (department_groups.owner_of), so
the join compares the eleven departments; a row no department owns still drifts.

Run: python3 -I test_wfc_d2_consolidated_board_join.py
"""
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOIN = HERE / "prove-board-join.py"

_spec = importlib.util.spec_from_file_location("department_floor_d2", HERE / "department-floor.py")
df = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(df)
_nm = df.load_naming_map()
FLOOR = df.mandatory_ids(_nm) + df.universal_primary_vertical_departments(_nm)

sys.path.insert(0, str(HERE))
import department_groups  # noqa: E402
import department_layout  # noqa: E402


def _departments():
    return sorted(department_layout.department_ids())


class ConsolidatedBoardJoin(unittest.TestCase):
    """A consolidated box with the eleven department trees on disk and the
    eleven department rows (plus old specialty rows) on the board."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name)
        self.company = self.home / ".openclaw/workspace/zero-human-company/acme"
        chosen = [{"id": "dept-ceo", "slug": "ceo",
                   "workspacePath": "departments/master-orchestrator"}]
        chosen += [{"id": f"dept-{d}", "slug": d} for d in FLOOR if d != "master-orchestrator"]
        self.company.mkdir(parents=True)
        (self.company / "departments.json").write_text(json.dumps(chosen))
        # the nested tree: every floor specialty inside its owning department,
        # plus the old-path symlink (the migrated layout the converter leaves).
        self.dd = self.company / "departments"
        for spec in FLOOR:
            if spec == "master-orchestrator":
                continue
            owner = department_groups.owner_of(spec)
            real = self.dd / owner / spec
            real.mkdir(parents=True, exist_ok=True)
            os.symlink(f"{owner}/{spec}", self.dd / spec, target_is_directory=True)
        self.state = self.home / ".openclaw/workspace/.workforce-build-state.json"
        self._state(consolidated=True)

    def _state(self, consolidated):
        state = {"interviewComplete": False}
        if consolidated:
            state["rosterModel"] = "core-v1"
            state["coreCompanyPhase"] = "retired"
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps(state))

    def _db(self, lanes):
        db = self.home / "mission-control.db"
        if db.exists():
            db.unlink()
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE workspaces (slug TEXT, name TEXT, company_id TEXT, "
                  "department_group TEXT, archived_at TEXT)")
        for slug in lanes:
            group = department_groups.owner_of(slug) if slug != "ceo" else "leadership-planning"
            c.execute("INSERT INTO workspaces VALUES (?, ?, 'acme', ?, NULL)",
                      (slug, slug, group))
        c.commit()
        c.close()
        return db

    def _lanes(self):
        # the eleven department group rows + the old specialty rows + ceo
        depts = _departments()
        return ["ceo"] + depts + [s for s in FLOOR if s != "master-orchestrator"]

    def _join(self, lanes):
        env = {k: v for k, v in os.environ.items()
               if k not in ("DATABASE_PATH", "DASHBOARD_DB_PATH")}
        env["HOME"] = str(self.home)
        p = subprocess.run([sys.executable, str(JOIN), "--company-dir", str(self.company),
                            "--db", str(self._db(lanes)), "--company-slug", "acme", "--json"],
                           capture_output=True, text=True, env=env, timeout=60)
        verdict = json.loads(p.stdout[p.stdout.index("\n{") + 1:]) if "\n{" in p.stdout else {}
        return p.returncode, verdict, p.stdout + p.stderr

    def test_consolidated_board_joins_at_department_level(self):
        rc, v, out = self._join(self._lanes())
        self.assertEqual(rc, 0, out)
        self.assertEqual(v["status"], "JOIN-OK")
        self.assertEqual(v["counts"]["chosen"], 12, out)   # ceo + eleven
        self.assertFalse(v["drift_classes"], out)

    def test_consolidated_board_with_group_rows_only_still_joins(self):
        # after reconciliation the board may carry only the department rows
        rc, v, out = self._join(["ceo"] + _departments())
        self.assertEqual(rc, 0, out)
        self.assertEqual(v["status"], "JOIN-OK")

    def test_wrong_row_on_a_consolidated_board_still_fails(self):
        lanes = self._lanes() + ["bogus-dept"]
        rc, v, out = self._join(lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("DISPLAYED_NOT_CHOSEN", v["drift_classes"])
        self.assertIn("DISPLAYED_NOT_PROVISIONED", v["drift_classes"])
        named = [e["department"] for e in v["diffs"]["DISPLAYED_NOT_CHOSEN"]]
        self.assertIn("bogus", named)

    def test_missing_department_row_still_fails(self):
        # drop every row the department has: its group row and its old specialty rows
        lanes = [s for s in self._lanes()
                 if s != "marketing-growth" and department_groups.owner_of(s) != "marketing-growth"]
        rc, v, out = self._join(lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("CHOSEN_NOT_DISPLAYED", v["drift_classes"])
        named = [e["department"] for e in v["diffs"]["CHOSEN_NOT_DISPLAYED"]]
        self.assertIn("marketing-growth", named)

    def test_custom_board_row_on_a_consolidated_board_still_fails(self):
        rc, v, out = self._join(self._lanes() + ["my-own-dept"])
        self.assertEqual(rc, 2, out)
        self.assertIn("DISPLAYED_NOT_CHOSEN", v["drift_classes"])

    def test_unconsolidated_box_keeps_the_old_join(self):
        # no rosterModel -> exact old behavior: the department group rows are
        # ghosts and the old specialty rows are the board.
        self._state(consolidated=False)
        rc, v, out = self._join(self._lanes())
        self.assertEqual(rc, 2, out)
        self.assertIn("DISPLAYED_NOT_CHOSEN", v["drift_classes"])

    def test_declined_department_tree_on_disk_still_drifts(self):
        # A stray-template name must not swallow a declined department's tree as a
        # WARN: drop every personal-assistance entry from the chosen list and the
        # board; the tree still on disk must stay PROVISIONED_NOT_CHOSEN drift.
        chosen = json.loads((self.company / "departments.json").read_text())
        keep = [e for e in chosen if department_groups.owner_of(e.get("slug", "ceo")) != "personal-assistance"]
        self.assertLess(len(keep), len(chosen))
        (self.company / "departments.json").write_text(json.dumps(keep))
        lanes = [s for s in self._lanes()
                 if s == "ceo" or department_groups.owner_of(s) != "personal-assistance"]
        rc, v, out = self._join(lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("PROVISIONED_NOT_CHOSEN", v["drift_classes"])
        named = [e["department"] for e in v["diffs"]["PROVISIONED_NOT_CHOSEN"]]
        self.assertIn("personal-assistance", named)


if __name__ == "__main__":
    unittest.main()
