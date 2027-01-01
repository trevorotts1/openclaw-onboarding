#!/usr/bin/env python3
"""WF-05: one layout helper for the old, new and half-migrated departments tree."""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import department_layout  # noqa: E402


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestDepartmentLayout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "departments"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self):
        return [(d, s, pathlib.Path(p)) for d, s, p in
                department_layout.iter_specialties(self.root)]

    def test_old_layout(self):
        _write(self.root / "marketing" / "roles" / "cmo.md")
        _write(self.root / "video" / "sops" / "editor.md")
        rows = self._rows()
        self.assertEqual([(d, s) for d, s, _ in rows],
                         [("creative-media", "video"), ("marketing-growth", "marketing")])
        self.assertEqual(rows[1][2], (self.root / "marketing").resolve())

    def test_new_layout_with_relative_links(self):
        _write(self.root / "marketing-growth" / "marketing" / "roles" / "cmo.md")
        _write(self.root / "creative-media" / "video" / "sops" / "editor.md")
        (self.root / "marketing").symlink_to("marketing-growth/marketing")
        (self.root / "video").symlink_to("creative-media/video")
        rows = self._rows()
        self.assertEqual([(d, s) for d, s, _ in rows],
                         [("creative-media", "video"), ("marketing-growth", "marketing")])
        self.assertEqual(rows[0][2], (self.root / "creative-media" / "video").resolve())
        self.assertEqual(rows[1][2], (self.root / "marketing-growth" / "marketing").resolve())

    def test_half_migrated_tree(self):
        # video already moved and linked; marketing still a real top-level folder.
        _write(self.root / "creative-media" / "video" / "sops" / "editor.md")
        (self.root / "video").symlink_to("creative-media/video")
        _write(self.root / "marketing" / "roles" / "cmo.md")
        rows = self._rows()
        self.assertEqual(sorted((d, s) for d, s, _ in rows),
                         [("creative-media", "video"), ("marketing-growth", "marketing")])
        reals = [str(p) for _, _, p in rows]
        self.assertEqual(len(reals), len(set(reals)), "a symlink must not be yielded twice")

    def test_interrupted_migration_yields_one_row(self):
        # Both the stale old copy and the real new folder exist: one specialty.
        _write(self.root / "marketing" / "roles" / "cmo.md")
        _write(self.root / "marketing-growth" / "marketing" / "roles" / "cmo.md")
        rows = self._rows()
        self.assertEqual([(d, s) for d, s, _ in rows], [("marketing-growth", "marketing")])
        self.assertEqual(rows[0][2], (self.root / "marketing-growth" / "marketing").resolve())

    def test_memory_substrate_is_never_a_specialty(self):
        # memory-core dreaming writes <container>/memory/.dreams and /dreaming
        _write(self.root / "marketing-growth" / "marketing" / "roles" / "cmo.md")
        _write(self.root / "marketing-growth" / "memory" / ".dreams" / "session-corpus" / "x.txt")
        _write(self.root / "marketing-growth" / "memory" / "dreaming" / "rem" / "y.md")
        rows = self._rows()
        self.assertEqual([(d, s) for d, s, _ in rows], [("marketing-growth", "marketing")])
        (self.root / "memory").symlink_to("marketing-growth/memory")
        self.assertEqual([(d, s) for d, s, _ in self._rows()],
                         [("marketing-growth", "marketing")])

    def test_plain_memory_folder_is_still_a_custom_specialty(self):
        _write(self.root / "memory" / "MEMORY.md")
        self.assertEqual([(d, s) for d, s, _ in self._rows()], [("custom", "memory")])

    def test_never_yields_department_folder_as_specialty(self):
        _write(self.root / "marketing-growth" / "marketing" / "roles" / "cmo.md")
        _write(self.root / "creative-media" / "video" / "roles" / "v.md")
        # empty department container must not become a specialty
        (self.root / "finance-legal").mkdir()
        # a department container that is a link must still be a container
        shared = self.root.parent / "sales-partnerships-real"
        _write(shared / "sales" / "roles" / "s.md")
        (self.root / "sales-partnerships").symlink_to(shared)
        rows = self._rows()
        ids = set(department_layout.department_ids())
        for _, specialty, _ in rows:
            self.assertNotIn(specialty, ids)
        self.assertEqual(sorted((d, s) for d, s, _ in rows),
                         [("creative-media", "video"),
                          ("marketing-growth", "marketing"),
                          ("sales-partnerships", "sales")])

    def test_skips_regular_files(self):
        (self.root / "README.md").write_text("x\n", encoding="utf-8")
        _write(self.root / "video" / "roles" / "v.md")
        rows = self._rows()
        self.assertEqual([(d, s) for d, s, _ in rows], [("creative-media", "video")])

    def test_skips_dot_prefixed_folders(self):
        # H5 box fixture: departments/quality-reliability/.openclaw/tmp was
        # treated as specialty ".openclaw" (proof D1 "1 repair(s)").
        _write(self.root / "quality-reliability" / "reliability" / "roles" / "r.md")
        _write(self.root / "quality-reliability" / ".department-container", "")
        _write(self.root / "quality-reliability" / ".openclaw" / "tmp" / "x.md")
        _write(self.root / ".hidden-top" / "roles" / "h.md")
        _write(self.root / "video" / "roles" / "v.md")
        (self.root / ".hidden-file").write_text("x\n", encoding="utf-8")
        rows = self._rows()
        self.assertEqual([(d, s) for d, s, _ in rows],
                         [("creative-media", "video"),
                          ("quality-reliability", "reliability")])
        for _, specialty, _ in rows:
            self.assertFalse(specialty.startswith("."), specialty)

    def test_cli_json_and_list(self):
        _write(self.root / "marketing" / "roles" / "cmo.md")
        script = str(HERE / "department_layout.py")
        listed = subprocess.run([sys.executable, script, "--list", str(self.root)],
                                capture_output=True, text=True)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("marketing-growth\tmarketing\t", listed.stdout)
        as_json = subprocess.run([sys.executable, script, "--json", str(self.root)],
                                 capture_output=True, text=True)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        rows = json.loads(as_json.stdout)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["department"], rows[0]["specialty"]),
                         ("marketing-growth", "marketing"))
        self.assertEqual(pathlib.Path(rows[0]["real_path"]),
                         (self.root / "marketing").resolve())

    def _general_tree(self, kind):
        _write(self.root / "operations-delivery" / "general-task" / "task.md")
        _write(self.root / "operations-delivery" / ".department-container", "")
        _write(self.root / "general" / ".department-container", "")
        if kind == "canonical":
            (self.root / "general" / "general-task").symlink_to(
                "../operations-delivery/general-task")
        elif kind == "occupied":
            _write(self.root / "general" / "general-task" / "note.md", "client\n")
        elif kind == "foreign":
            (self.root / "general" / "general-task").symlink_to("../my-own-stuff")
            _write(self.root / "my-own-stuff" / "note.md", "client\n")
        elif kind == "alias":
            (self.root / "general" / "general-task").symlink_to(
                "../operations-delivery/general-task")
            (self.root / "ana-notes").symlink_to("operations-delivery/general-task")

    def test_general_states_keep_physical_home(self):
        # Z30 D1 closure: canonical/occupied/foreign/alias must not drop or
        # misattribute the General Task row regardless of walk order.
        for kind in ("canonical", "occupied", "foreign", "alias"):
            with self.subTest(kind=kind):
                import shutil
                shutil.rmtree(self.root)
                self.root.mkdir()
                self._general_tree(kind)
                rows = self._rows()
                expected_general = ("operations-delivery", "general-task",
                                    (self.root / "operations-delivery" / "general-task").resolve())
                self.assertIn(expected_general, rows, rows)
                if kind == "alias":
                    self.assertIn(("custom", "ana-notes",
                                   (self.root / "operations-delivery" / "general-task").resolve()), rows)

    def test_cli_missing_directory_fails(self):
        script = str(HERE / "department_layout.py")
        missing = subprocess.run([sys.executable, script, "--list",
                                  str(self.root / "nope")],
                                 capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("not a directory", missing.stderr)


if __name__ == "__main__":
    unittest.main()
