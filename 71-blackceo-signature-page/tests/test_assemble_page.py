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
import wireframe_spec  # noqa: E402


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

    # ---- D14FU1: the picture prompts and the page build read the last layout from intake.json -----
    def second_page(self):
        """Swap in the run of the client's next page: intake.json holds the last page's layout id."""
        last = self.fixture.layout["id"]
        following = FIXTURES.assemble.recipes.choose(self.fixture.brand, self.fixture.intake,
                                                     self.fixture.direction, last)[0]
        self.fixture = FIXTURES.Fixture(Path(self.tmp.name) / "second", layout_id=following["id"])
        self.fixture.write("intake.json", dict(self.fixture.intake, last_layout=last,
                                               brand_owner=self.fixture.brand["brand_id"]))
        return last

    def drawn_layouts(self):
        """The ids of the layouts whose drawings are the ones layout_lines() gives the picture prompts."""
        lines = wireframe_spec.layout_lines(self.fixture.root, {})
        drawings = wireframe_spec.block_drawings()
        return [one["id"] for one in FIXTURES.assemble.recipes.load()["layouts"]
                if {row["section"]: drawings[row["block"]] for row in one["forms"][self.fixture.form]} == lines]

    def test_d14fu1_a1_the_page_is_built_in_the_layout_the_picture_prompts_name_not_the_last_one(self):
        last = self.second_page()
        for flag in ([], ["--last-layout", last]):
            with self.subTest(flag=flag):
                code, said = run_cli([str(self.fixture.root), *flag])
                self.assertEqual(code, 0, said)
                record = json.loads((self.fixture.root / "responsive-html" / "design-record.json")
                                    .read_text(encoding="utf-8"))
                self.assertEqual([record["layout"]], self.drawn_layouts())
                self.assertNotEqual(record["layout"], last)

    def test_d14fu1_a1_a_last_layout_flag_that_disagrees_with_intake_is_refused_by_name(self):
        last, flag = self.second_page(), self.fixture.layout["id"]
        before = self.snapshot()
        code, said = run_cli([str(self.fixture.root), "--last-layout", flag])
        self.assertEqual(code, 1, said)
        self.assertEqual(said, "REFUSED: last layout: the flag says %s, intake.json says %s\n" % (flag, last))
        self.assertEqual(self.snapshot(), before)

    def test_d14fu1_a2_the_layout_command_reads_the_last_layout_from_intake(self):
        self.second_page()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = FIXTURES.assemble.recipes.main(["--brand", str(self.fixture.root / "private" / "brand.json"),
                                                   "--intake", str(self.fixture.root / "intake.json")])
        self.assertEqual(code, 0)
        self.assertIn("layout: %s" % self.drawn_layouts()[0], out.getvalue().splitlines())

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
