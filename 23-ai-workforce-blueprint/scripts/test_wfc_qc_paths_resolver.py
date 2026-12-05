#!/usr/bin/env python3
"""F-06: the live-departments resolver is right BEFORE and AFTER the ten-folder migration.

The defect (I-08): the agents-first rule took `Path(ws).resolve().parent`. After
the migration a dept agent's workspace is `<departments>/<department>/<specialty>`
(or the old `<departments>/<specialty>` link, which resolves to the same place),
so the resolved parent is a DEPARTMENT folder. The resolver returned that folder
as "the departments tree": every caller then measured or wrote one department
instead of ten.

The fix: use the UNRESOLVED workspace path's parent, and when the resolved
parent is one of the ten ids AND a department container, step up one level.

Run: HOME=$(mktemp -d) python3 test_wfc_qc_paths_resolver.py
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from _qc_paths import (  # noqa: E402
    _department_map, resolve_live_departments_dir,
)

IDS, _NAMES = _department_map()
SPECIALTIES = {
    "marketing": "marketing-growth",
    "sales": "sales-partnerships",
    "graphics": "creative-media",
}


def _migrated(departments, specialty):
    """The new-layout folder for a specialty; the old path is a relative link.
    An already-present old real folder is removed first — that is the move."""
    old = departments / specialty
    if old.is_dir() and not old.is_symlink():
        shutil.rmtree(old)
    real = departments / SPECIALTIES[specialty] / specialty
    real.mkdir(parents=True, exist_ok=True)
    (real / "how-to.md").write_text("body\n", encoding="utf-8")
    (departments / SPECIALTIES[specialty] / ".department-container").write_text(
        "", encoding="utf-8")
    old.symlink_to(Path(SPECIALTIES[specialty]) / specialty)
    return real


def _old(departments, specialty):
    d = departments / specialty
    d.mkdir(parents=True, exist_ok=True)
    (d / "how-to.md").write_text("body\n", encoding="utf-8")
    return d


class TestResolveBeforeAndAfterMigration(unittest.TestCase):
    def setUp(self):
        if not IDS:
            self.fail("department naming map unreadable: cannot judge a container")
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()

    def tearDown(self):
        self._tmp.cleanup()

    def _box(self, name, specialties):
        """(workspace, config path) for a box holding `specialties`."""
        home = self.base / name
        ws = home / ".openclaw" / "workspace"
        ws.mkdir(parents=True)
        cfg = home / ".openclaw" / "openclaw.json"
        return home, ws, cfg

    def _agents(self, cfg, ws_entries, extra):
        cfg.write_text(json.dumps({"agents": {"entries": dict(
            {"main": {"workspace": str(ws_entries)}}, **extra)}}), encoding="utf-8")

    def _assert_tree(self, got, expected, label):
        folder, reason = got
        self.assertIsNotNone(folder, "%s: resolver returned None" % label)
        self.assertNotEqual(reason, "none", "%s: reason 'none'" % label)
        self.assertEqual(Path(folder), expected, label)
        self.assertNotIn(Path(folder).name, IDS,
                         "%s: returned a DEPARTMENT folder, not the tree" % label)
        self.assertEqual(Path(folder).name, "departments", label)

    def test_old_layout_three_and_one_department(self):
        for name, specialties in (("three", ("marketing", "sales", "graphics")),
                                  ("one", ("marketing",))):
            home, ws, cfg = self._box(name, specialties)
            departments = ws / "departments"
            entries = {}
            for s in specialties:
                entries["dept-" + s] = {"workspace": str(_old(departments, s))}
            self._agents(cfg, ws, entries)
            got = resolve_live_departments_dir({}, ws)
            self._assert_tree(got, departments, "old/%s" % name)
            self.assertEqual(got[1], "agents", "old/%s: reason" % name)

    def test_migrated_layout_three_and_one_department(self):
        for name, specialties in (("three", ("marketing", "sales", "graphics")),
                                  ("one", ("marketing",))):
            home, ws, cfg = self._box("mig-" + name, specialties)
            departments = ws / "departments"
            entries = {}
            for s in specialties:
                entries["dept-" + s] = {"workspace": str(_migrated(departments, s))}
            self._agents(cfg, ws, entries)
            got = resolve_live_departments_dir({}, ws)
            self._assert_tree(got, departments, "migrated/%s" % name)
            self.assertEqual(got[1], "agents", "migrated/%s: reason" % name)

    def test_migrated_layout_agents_still_on_the_old_links(self):
        """An agent whose workspace was never re-pointed sits on departments/<specialty>,
        a link into <departments>/<department>/<specialty>."""
        for name, specialties in (("three", ("marketing", "sales", "graphics")),
                                  ("one", ("marketing",))):
            home, ws, cfg = self._box("link-" + name, specialties)
            departments = ws / "departments"
            entries = {}
            for s in specialties:
                _migrated(departments, s)
                entries["dept-" + s] = {"workspace": str(departments / s)}
            self._agents(cfg, ws, entries)
            got = resolve_live_departments_dir({}, ws)
            self._assert_tree(got, departments, "old-link/%s" % name)

    def test_ten_named_client_folder_is_not_a_container(self):
        """A client folder that merely shares a department's name must not be
        stepped out of: `.../customer-success` holding no specialty folder is a
        department the agents work IN, and its parent is still the tree."""
        home, ws, cfg = self._box("client-named", ())
        departments = ws / "departments"
        (departments / "customer-success" / "01-lead").mkdir(parents=True)
        cfg.write_text(json.dumps({"agents": {"entries": {
            "main": {"workspace": str(ws)},
            "dept-lead": {"workspace": str(departments / "customer-success")},
        }}}), encoding="utf-8")
        got = resolve_live_departments_dir({}, ws)
        self._assert_tree(got, departments, "client-named")

    def test_same_path_before_and_after(self):
        """The proof F-06 names: one box, before and after, identical answer."""
        home, ws, cfg = self._box("same", ())
        departments = ws / "departments"
        specialties = ("marketing", "sales", "graphics")
        entries = {("dept-" + s): {"workspace": str(_old(departments, s))}
                   for s in specialties}
        self._agents(cfg, ws, entries)
        before, before_reason = resolve_live_departments_dir({}, ws)

        for s in specialties:
            real = _migrated(departments, s)
            entries["dept-" + s]["workspace"] = str(real)
        self._agents(cfg, ws, entries)
        after, after_reason = resolve_live_departments_dir({}, ws)

        self.assertEqual(before, after, "path changed across the migration")
        self.assertEqual((before_reason, after_reason), ("agents", "agents"))
        self._assert_tree((before, before_reason), departments, "before")
        self._assert_tree((after, after_reason), departments, "after")

    def test_no_agents_still_scored_not_none(self):
        """Control: with no dept agents the scored rule still finds the tree,
        so a green result cannot come from the agents rule alone."""
        home, ws, cfg = self._box("no-agents", ())
        departments = ws / "departments"
        for s in ("marketing", "sales", "graphics"):
            _old(departments, s)
        cfg.write_text(json.dumps({"agents": {"entries": {}}}), encoding="utf-8")
        got = resolve_live_departments_dir({}, ws)
        self._assert_tree(got, departments, "no-agents")
        self.assertEqual(got[1], "scored")

    def test_nothing_exists_still_none(self):
        """Negative control: the fix must not manufacture a tree."""
        got = resolve_live_departments_dir({}, self.base / "absent" / "workspace")
        self.assertEqual(got, (None, "none"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
