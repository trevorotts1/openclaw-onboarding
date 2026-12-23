"""Skill 71's thin caller of the page assembler (D13-A6, and the command line end to end).

Every company, person and address here is fictional and TEST-ONLY. No browser, no network, no
credential; the run folder is the Fictional fixture from the shared design tests."""

import contextlib
import copy
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "shared-utils" / "signature_launch" / "design" / "assemble.py").is_file())
sys.path.insert(0, str(SCRIPTS))
import assemble_page  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURES = _load("sl_assemble_design_tests",
                 ROOT / "shared-utils" / "signature_launch" / "design" / "tests" / "test_assemble.py")


def run_cli(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = assemble_page.main(argv)
    return code, out.getvalue()


class AssemblePageCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fixture = FIXTURES.Fixture(Path(self.tmp.name) / "run")

    def snapshot(self):
        return {str(p.relative_to(self.fixture.root)): p.read_bytes()
                for p in sorted(self.fixture.root.rglob("*")) if p.is_file()}

    def test_the_clean_run_writes_the_page_paste_ready_mockup_and_design_record(self):
        code, said = run_cli([str(self.fixture.root)])
        self.assertEqual(code, 0, said)
        self.assertIn("layout %s" % self.fixture.layout["id"], said)
        for rel in ("responsive-html/index.html", "responsive-html/page.txt",
                    "final-mockups/mockup.html", "responsive-html/design-record.json"):
            self.assertTrue((self.fixture.root / rel).is_file(), rel)
        record = json.loads((self.fixture.root / "responsive-html" / "design-record.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(set(record), {"layout", "direction", "token_version", "sections", "file", "sha256"})
        self.assertEqual(record["layout"], self.fixture.layout["id"])
        self.assertEqual(record["direction"], self.fixture.direction["id"])
        page = (self.fixture.root / "responsive-html" / "index.html").read_text(encoding="utf-8")
        self.assertIn("<!doctype html>", page)
        self.assertIn('data-block="%s"' % "hero-portrait-break", page)

    def test_design_system_1_refuses_and_changes_nothing(self):
        intake = dict(self.fixture.intake, design_system=1)
        self.fixture.write("intake.json", intake)
        before = self.snapshot()
        code, said = run_cli([str(self.fixture.root)])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", said)
        self.assertIn("design system 1", said)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.fixture.root / "responsive-html").exists())
        self.assertFalse((self.fixture.root / "final-mockups").exists())

    def test_no_design_system_value_refuses_too(self):
        intake = dict(self.fixture.intake)
        intake.pop("design_system")
        self.fixture.write("intake.json", intake)
        before = self.snapshot()
        code, said = run_cli([str(self.fixture.root)])
        self.assertEqual(code, 1)
        self.assertIn("design system 1", said)
        self.assertEqual(self.snapshot(), before)

    def test_an_unknown_last_layout_is_refused_by_name(self):
        before = self.snapshot()
        code, said = run_cli([str(self.fixture.root), "--last-layout", "no-such-layout"])
        self.assertEqual(code, 1)
        self.assertIn("last_layout", said)
        self.assertEqual(self.snapshot(), before)

    def test_a_missing_copy_block_refuses_the_command_line_by_name(self):
        manifest = copy.deepcopy(self.fixture.manifest)
        del manifest["copy"]["1"]["headline"]
        self.fixture.write("copy/copy-manifest.json", manifest)
        before = self.snapshot()
        code, said = run_cli([str(self.fixture.root)])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", said)
        self.assertIn("headline", said)
        self.assertEqual(self.snapshot(), before)

    def test_an_absent_run_folder_is_refused_without_traceback(self):
        code, said = run_cli([str(Path(self.tmp.name) / "absent")])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", said)


if __name__ == "__main__":
    unittest.main(verbosity=2)
