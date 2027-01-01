"""ZHE-DRIFT: the board join must not count a department container's own Director
role folder as a provisioned department.

Seen on a Contabo client box after the ten-department migration: 30 chosen
departments, 77 "provisioned", 30 displayed. The 77 were 30 chosen + 36 stray role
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

# The 36 stray template trees found on the box (receipt: stray_template_departments).
STRAY_36 = [
    "ai-ceo", "ai-workforce-build-office", "anthology", "automated-webinar",
    "brainstorming", "client-experience-booking",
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
CONTAINERS = list(layout.physical_container_ids())
assert len(CONTAINERS) == 10 and "general" not in CONTAINERS


def _old_iter_specialties(departments_dir):
    """A local copy of department_layout.iter_specialties as it was on main BEFORE
    this fix: the same walk, but a role folder is yielded like any other folder.
    It deliberately does not call the live iter_specialties, so the "before"
    counts below stay meaningful whatever the live walk does."""
    root = Path(departments_dir).resolve()
    ids = set(layout.department_ids())
    rows = {}
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.name in ids and entry.is_dir() and layout.is_department_container(entry):
            for child in sorted(entry.iterdir(), key=lambda p: p.name):
                if child.is_dir():
                    rows[(entry.name, child.name)] = child.resolve()
            continue
        if entry.name in ids and entry.is_dir():
            rows[("custom", entry.name)] = entry.resolve()
            continue
        if entry.is_symlink():
            if entry.is_dir():
                rows.setdefault((layout.department_of(entry.name), entry.name), entry.resolve())
            continue
        if entry.is_dir():
            rows.setdefault((layout.department_of(entry.name), entry.name), entry.resolve())
    return sorted((d, s, r) for (d, s), r in rows.items())


def main_logic_provisioned(departments_dir):
    """What main's read_provisioned returned BEFORE the fix: every specialty the
    old walk yields, no Director-folder exclusion."""
    return sorted({spec for _d, spec, _r in _old_iter_specialties(departments_dir)
                   if not spec.startswith((".", "_")) and not df._is_backup_dirname(spec)})


class ContainerDirectorFolders(unittest.TestCase):
    MIGRATED = False  # True: floor trees live inside their containers, linked at the top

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
        for d in FLOOR + STRAY_36:
            if self.MIGRATED and layout.department_of(d) != "custom":
                home = layout.department_of(d)
                (self.dd / home / d).mkdir(parents=True)
                if home != d:
                    os.symlink(f"{home}/{d}", self.dd / d, target_is_directory=True)
            else:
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
        # Pre-fix (main's logic): 30 chosen + 36 stray + the ten Director folders.
        before = main_logic_provisioned(self.dd)
        self.assertEqual(len(CONTAINERS), 10)
        self.assertEqual(len(before), 76)
        self.assertEqual(len([k for k in before if k.startswith("00-director-of-")]), 10)
        rc, v, out = self._join(self.lanes)
        self.assertEqual(v["counts"]["chosen"], 30, out)
        self.assertEqual(rc, 0, out)
        self.assertEqual(v["status"], "JOIN-OK")
        # With the fix: 30 chosen + 36 stray template trees (a warning) = 66; the
        # ten Director role folders are roles, not departments, and are not counted.
        self.assertEqual(v["counts"]["provisioned"], 66, out)
        self.assertEqual(len(v["stray_template_departments"]), 36)
        self.assertEqual(v["counts"]["displayed"], 30, out)
        self.assertFalse(v["drift_classes"], out)
        self.assertFalse([k for k in v["provisioned"] if k.startswith("00-director-of-")])
        for c in CONTAINERS:  # nothing is deleted
            self.assertTrue((self.dd / f"00-director-of-{c}").is_symlink())
            self.assertTrue((self.dd / c / f"00-director-of-{c}").is_dir())

    def test_no_strays_is_exactly_thirty_thirty_thirty(self):
        import shutil
        for d in STRAY_36:
            for p in [self.dd / d, *self.dd.glob(f"*/{d}")]:
                if p.is_symlink():
                    p.unlink()
                elif p.exists():
                    shutil.rmtree(p)
        self.assertEqual(len(main_logic_provisioned(self.dd)), 40)  # main: 30 + 10
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 0, out)
        self.assertEqual((v["counts"]["chosen"], v["counts"]["provisioned"],
                          v["counts"]["displayed"]), (30, 30, 30), out)
        self.assertFalse(v["drift_classes"], out)

    def test_eleventh_id_general_has_no_container_and_is_not_excluded(self):
        # department-groups.json lists 11 ids (general too); only ten exist on disk.
        self.assertNotIn("general", CONTAINERS)
        (self.dd / "00-director-of-general").mkdir()
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("PROVISIONED_NOT_CHOSEN", v["drift_classes"])

    def test_identity_archive_is_not_a_provisioned_specialty(self):
        # Item 62: the migration moves departments/identity-archive into a container
        # and leaves an old-path link; the join must not count it (chosen=12 vs 13).
        home = self.dd / "creative-media" / "identity-archive"
        home.mkdir(parents=True)
        if not (self.dd / "identity-archive").exists():
            os.symlink("creative-media/identity-archive", self.dd / "identity-archive",
                       target_is_directory=True)
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 0, out)
        self.assertEqual(v["counts"]["provisioned"], 66, out)
        self.assertNotIn("identity-archive", v["provisioned"])
        self.assertFalse(v["drift_classes"], out)

    def test_memory_substrate_is_not_a_provisioned_specialty(self):
        # 2026-12-31: memory-core dreaming writes <container>/memory/.dreams and
        # <container>/memory/dreaming under the dept agent workspace (the
        # container itself). Machine-written agent data, never a specialty.
        mem = self.dd / "marketing-growth" / "memory"
        (mem / ".dreams" / "session-corpus").mkdir(parents=True)
        (mem / ".dreams" / "session-corpus" / "2026-12-22.txt").write_text("dream\n")
        (mem / "dreaming" / "rem").mkdir(parents=True)
        (mem / "dreaming" / "rem" / "2026-12-23.md").write_text("rem\n")
        os.symlink("marketing-growth/memory", self.dd / "memory", target_is_directory=True)
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 0, out)
        self.assertEqual(v["counts"]["provisioned"], 66, out)
        self.assertNotIn("memory", v["provisioned"])
        self.assertFalse(v["drift_classes"], out)
        self.assertTrue(mem.is_dir(), "nothing is deleted")

    def test_plain_memory_folder_without_dreaming_still_drifts(self):
        # Control: the skip is the memory-core signature (.dreams/dreaming), not
        # the name alone; a client's own plain folder named memory still counts.
        (self.dd / "memory").mkdir()
        rc, v, out = self._join(self.lanes)
        self.assertEqual(rc, 2, out)
        self.assertIn("PROVISIONED_NOT_CHOSEN", v["drift_classes"])

    def test_chosen_department_without_a_board_column_still_fails(self):
        rc, v, out = self._join([s for s in self.lanes if s != "podcast"])
        self.assertEqual(rc, 2, out)
        self.assertIn("CHOSEN_NOT_DISPLAYED", v["drift_classes"])

    def test_chosen_department_never_built_still_fails(self):
        import shutil
        top = self.dd / "legal"
        if top.is_symlink():
            top.unlink()
        else:
            shutil.rmtree(top)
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


class ContainerDirectorFoldersMigratedLayout(ContainerDirectorFolders):
    """The same 30 chosen / 77 on-disk shape in the migrated layout: ten container
    folders holding the trees, with top-level links into them (John's box)."""
    MIGRATED = True

    def test_layout_is_really_migrated(self):
        self.assertTrue((self.dd / "podcast").is_symlink())
        self.assertTrue((self.dd / layout.department_of("podcast") / "podcast").is_dir())


if __name__ == "__main__":
    unittest.main()
