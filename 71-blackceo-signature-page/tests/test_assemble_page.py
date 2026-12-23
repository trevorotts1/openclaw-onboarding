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
write_intake = _load("sl_write_intake_under_test", SCRIPTS / "write_intake.py")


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
        self.fixture.write("intake.json", dict(self.fixture.intake, last_layout="no-such-layout"))
        before = self.snapshot()
        code, said = run_cli([str(self.fixture.root), "--last-layout", "no-such-layout"])
        self.assertEqual(code, 1)
        self.assertIn("last_layout 'no-such-layout' is not one of", said)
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

    def test_d14fu3_a3_a_last_layout_flag_with_nothing_in_intake_is_refused_naming_intake(self):
        last = self.second_page()
        for held in ({}, {"last_layout": ""}, {"last_layout": None}):
            self.fixture.write("intake.json", dict(self.fixture.intake, **held,
                                                   brand_owner=self.fixture.brand["brand_id"]))
            before = self.snapshot()
            for flag in (last, "no-such-layout"):  # an unknown id too: refused before a layout is chosen
                with self.subTest(held=held, flag=flag):
                    code, said = run_cli([str(self.fixture.root), "--last-layout", flag])
                    self.assertEqual(code, 1, said)
                    self.assertEqual(said, "REFUSED: last layout: write last_layout into intake.json before the "
                                           "picture stages; the picture prompts read it there\n")
                    self.assertEqual(self.snapshot(), before)

    def test_d14fu1_a2_the_layout_command_reads_the_last_layout_from_intake(self):
        self.second_page()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = FIXTURES.assemble.recipes.main(["--brand", str(self.fixture.root / "private" / "brand.json"),
                                                   "--intake", str(self.fixture.root / "intake.json")])
        self.assertEqual(code, 0)
        self.assertIn("layout: %s" % self.drawn_layouts()[0], out.getvalue().splitlines())

    # ---- D14FU2: writing intake again keeps the client's last layout ------------------------------
    def write_intake_again_like_the_adapter(self):
        """write_intake.py run again the way the Skill 71 adapter's _build_page calls it, plus the
        run's design style and brand file (the adapter's run already holds them at intake)."""
        self.fixture.write("private/brand.json", dict(self.fixture.brand, founder_photos="0" * 64))
        argv = [str(self.fixture.root), "--page-version", self.fixture.form,
                "--copy-version", self.fixture.form, "--page-kind", self.fixture.kind,
                "--brand-owner", self.fixture.brand["brand_id"], "--image-cap", "0",
                "--design-system", "2", "--traffic-temperature", "cold",
                "--handoff-missing-reason", "the form identity comes from F24 and F27 after the page is built",
                "--design-style", self.fixture.style, "--brand-file", "private/brand.json"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = write_intake.main(argv)
        return code, out.getvalue()

    def write_intake_on_a_new_run(self, name, prior):
        run = Path(self.tmp.name) / name
        run.mkdir()
        (run / "brand.json").write_text(json.dumps({"brand_id": "fixture-owner"}), encoding="utf-8")
        if prior is not None:
            (run / "intake.json").write_text(json.dumps(prior), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = write_intake.main([str(run), "--page-version", "standard", "--copy-version", "standard",
                                      "--page-kind", "sales", "--brand-owner", "fixture-owner",
                                      "--image-cap", "0", "--design-style", "A",
                                      "--brand-file", "brand.json"])
        return code, out.getvalue(), run

    def test_d14fu2_a1_write_intake_keeps_a_nonempty_last_layout(self):
        last = self.second_page()
        code, said = self.write_intake_again_like_the_adapter()
        self.assertEqual(code, 0, said)
        written = json.loads((self.fixture.root / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(written["last_layout"], last)
        self.assertNotIn("last_layout", self.fixture.intake)

    def test_d14fu2_a1_with_no_earlier_intake_or_none_in_it_nothing_is_added(self):
        code, said, fresh = self.write_intake_on_a_new_run("fresh", None)
        self.assertEqual(code, 0, said)
        base_bytes = (fresh / "intake.json").read_bytes()
        self.assertNotIn("last_layout", json.loads(base_bytes))
        for name, prior in (("no-last-layout", {"page_version": "long-form"}),
                            ("empty-text", {"last_layout": ""}),
                            ("null", {"last_layout": None}),
                            ("not-text", {"last_layout": 7})):
            with self.subTest(prior=prior):
                code, said, run = self.write_intake_on_a_new_run(name, prior)
                self.assertEqual(code, 0, said)
                self.assertEqual((run / "intake.json").read_bytes(), base_bytes)

    def test_d14fu2_a3_write_intake_again_keeps_the_layout_the_picture_prompts_drew(self):
        last = self.second_page()
        drawn = self.drawn_layouts()
        self.assertEqual(len(drawn), 1)
        self.assertNotEqual(drawn[0], last)
        code, said = self.write_intake_again_like_the_adapter()
        self.assertEqual(code, 0, said)
        code, said = run_cli([str(self.fixture.root)])
        self.assertEqual(code, 0, said)
        record = json.loads((self.fixture.root / "responsive-html" / "design-record.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(record["layout"], drawn[0])
        self.assertNotEqual(record["layout"], last)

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
