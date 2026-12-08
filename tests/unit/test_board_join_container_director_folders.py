"""ZHE-DRIFT: the board join must not count a department container's own Director
role folder as a provisioned department.

Seen on a Contabo client box after the ten-department migration: 30 chosen
departments, 77 "provisioned", 30 displayed. The 77 were 30 chosen + 37 stray role
library template trees (WARN only, by design) + 10 ``00-director-of-<container>``
role folders. The migration keeps each of those inside its container AND links it
at the top of the departments dir, so the join listed it as a department nobody
chose and no board column showed -> PROVISIONED_NOT_CHOSEN + PROVISIONED_NOT_DISPLAYED
-> the Zero Human Experience gate failed -> update rc=2.

A real problem must still fail: a chosen department with no board column, an
unchosen floor tree, and a client's own folder that is not a Director role folder.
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

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
JOIN = SCRIPTS / "prove-board-join.py"

# The 37 stray template trees found on the box (receipt: stray_template_departments).
STRAY_37 = [
    "ai-ceo", "ai-workforce-build-office", "anthology", "automated-webinar",
    "black-woman-ink", "brainstorming", "client-experience-booking",
    "client-meeting-intelligence", "coaching", "community-builder", "content-clips",
    "copywriting", "courses", "fleet-operations-and-rescue", "founding-member-concierge",
    "future-launches", "launch-operations", "leadership-development", "linkedin-crm",
    "my-ai-coach", "no-script", "podcast-sandbox-pilot", "product-development",
    "product-production", "public-relations", "publishing-studio", "quiz-builder",
    "relationships", "rescue-rangers", "school-of-ai", "signature-quotes-hooks",
    "speaker-engagements", "speeches-thought-leadership-studio", "spiritual-development",
    "trevors-books", "zero-human-workforce", "zoom-google-meetings",
]

_spec = importlib.util.spec_from_file_location("department_floor_t2", SCRIPTS / "department-floor.py")
df = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(df)
_nm = df.load_naming_map()
FLOOR = df.mandatory_ids(_nm) + df.universal_primary_vertical_departments(_nm)

_lspec = importlib.util.spec_from_file_location("department_layout_t", SCRIPTS / "department_layout.py")
sys.path.insert(0, str(SCRIPTS))
layout = importlib.util.module_from_spec(_lspec)
_lspec.loader.exec_module(layout)
CONTAINERS = list(layout.department_ids())


class ContainerDirectorFolders(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name)
        self.company = self.home / ".openclaw/workspace/zero-human-company/acme"
        chosen = [{"id": "dept-ceo", "slug": "ceo",
                   "workspacePath": "departments/master-orchestrator"}]
        chosen += [{"id": f"dept-{d}", "slug": d} for d in FLOOR if d != "master-orchestrator"]
        self.assertEqual(len(chosen), 30)
        self.company.mkdir(parents=True)
        (self.company / "departments.json").write_text(json.dumps(chosen))
        self.dd = self.company / "departments"
        for d in FLOOR + STRAY_37:
            (self.dd / d).mkdir(parents=True)
        self.lanes = ["ceo"] + [d for d in FLOOR if d != "master-orchestrator"]
        self._add_container_directors()

    def _add_container_directors(self):
        for c in CONTAINERS:
            container = self.dd / c
            container.mkdir(parents=True, exist_ok=True)
            (container / ".department-container").write_text("")
            role = container / f"00-director-of-{c}"
            role.mkdir()
            os.symlink(f"{c}/00-director-of-{c}", self.dd / f"00-director-of-{c}",
                       target_is_directory=True)

    def _db(self, lanes):
        db = self.home / "mission-control.db"
        if db.exists():
            db.unlink()
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE workspaces (slug TEXT, name TEXT, company_id TEXT)")
        c.executemany("INSERT INTO workspaces VALUES (?, ?, 'acme')", [(s, s) for s in lanes])
        c.commit()
        c.close()
        return db

    def _join(self, lanes):
        env = {k: v for k, v in os.environ.items()
               if k not in ("DATABASE_PATH", "DASHBOARD_DB_PATH")}
        env["HOME"] = str(self.home)
        p = subprocess.run([sys.executable, str(JOIN), "--company-dir", str(self.company),
                            "--db", str(self._db(lanes)), "--json"],
                           capture_output=True, text=True, env=env, timeout=60)
        verdict = json.loads(p.stdout[p.stdout.index("\n{") + 1:]) if "\n{" in p.stdout else {}
        return p.returncode, verdict, p.stdout + p.stderr

    def test_thirty_chosen_seventy_seven_provisioned_passes(self):
        rc, v, out = self._join(self.lanes)
        self.assertEqual(v["counts"]["chosen"], 30, out)
        self.assertEqual(rc, 0, out)
        self.assertEqual(v["status"], "JOIN-OK")
        # 30 chosen + 37 stray template trees = 67 keys; the ten director role
        # folders are roles, not departments, and are not counted.
        self.assertEqual(v["counts"]["provisioned"], 67, out)
        self.assertEqual(len(v["stray_template_departments"]), 37)
        self.assertFalse([k for k in v["provisioned"] if k.startswith("00-director-of-")])
        for c in CONTAINERS:  # nothing is deleted
            self.assertTrue((self.dd / f"00-director-of-{c}").is_symlink())

    def test_chosen_department_without_a_board_column_still_fails(self):
        rc, v, out = self._join([s for s in self.lanes if s != "podcast"])
        self.assertEqual(rc, 2, out)
        self.assertIn("CHOSEN_NOT_DISPLAYED", v["drift_classes"])

    def test_chosen_department_never_built_still_fails(self):
        import shutil
        shutil.rmtree(self.dd / "legal")
        for p in list(self.dd.glob("*/legal")):
            shutil.rmtree(p)
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("CHOSEN_NOT_PROVISIONED", v["drift_classes"])

    def test_client_folder_that_is_not_a_director_role_still_drifts(self):
        (self.dd / "00-director-of-acme-custom").mkdir()
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("PROVISIONED_NOT_CHOSEN", v["drift_classes"])

    def test_unchosen_floor_tree_still_fails(self):
        chosen = json.loads((self.company / "departments.json").read_text())
        (self.company / "departments.json").write_text(
            json.dumps([e for e in chosen if e["slug"] != "podcast"]))
        rc, v, out = self._join([s for s in self.lanes if s != "podcast"])
        self.assertEqual(rc, 2, out)
        self.assertIn("PROVISIONED_NOT_CHOSEN", v["drift_classes"])


if __name__ == "__main__":
    unittest.main()
