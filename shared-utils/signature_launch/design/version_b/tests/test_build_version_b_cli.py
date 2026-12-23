"""The Skill 71 thin caller scripts/build_version_b.py (D15 rows A1 to A5).

Every company, word and address here is fictional and TEST-ONLY. No browser, provider or credential."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import support  # noqa: E402
from support import APPROVED_B0, B0_CHANGES, NUMBER, REASON, checks  # noqa: E402

cli = support.cli


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def fixture(self, name="run", **options):
        return support.Fixture(self.root / name, **options)

    def run_cli(self, args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main([str(item) for item in args])
        return code, out.getvalue()


class BuildsThroughTheScript(CliCase):
    def test_writes_the_b_page_version_b_and_the_paste_ready_file(self):
        fixture = self.fixture()
        code, out = self.run_cli([fixture.root, "--idea", "B1", "--reason", REASON,
                                  "--number-to-move", NUMBER, "--design-system", "2"])
        self.assertEqual(0, code, out)
        self.assertIn("wrote version-b.json: idea B1", out)
        self.assertIn("NOT OFFERED", out)
        for rel in ("responsive-html/index.html", "responsive-html/page.txt",
                    "responsive-html/paste-ready.html", "responsive-html/design-record.json",
                    "version-b.json", "version-b-diff.json"):
            self.assertTrue((fixture.root / rel).is_file(), rel)
        body = json.loads((fixture.root / "version-b.json").read_text(encoding="utf-8"))
        self.assertEqual("B1", body["idea"])
        self.assertEqual(REASON, body["reason"])
        self.assertEqual(NUMBER, body["number_to_move"])

    def test_b0_takes_its_approved_second_angle_from_file_flags(self):
        fixture = self.fixture()
        changes_file = self.root / "changes.json"
        changes_file.write_text(json.dumps(B0_CHANGES), encoding="utf-8")
        approved_file = self.root / "approved-copy.md"
        approved_file.write_text("\n\n".join(APPROVED_B0) + "\n", encoding="utf-8")
        code, out = self.run_cli([fixture.root, "--idea", "B0", "--reason", REASON,
                                  "--number-to-move", NUMBER, "--changes", changes_file,
                                  "--approved-copy", approved_file])
        self.assertEqual(0, code, out)
        page = (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8")
        self.assertIn(APPROVED_B0[0], page)
        self.assertIn(APPROVED_B0[4], page)

    def test_a_request_file_in_the_run_folder_drives_the_script(self):
        fixture = self.fixture()
        request_doc = support.request("B0", approved_copy=list(APPROVED_B0), changes=B0_CHANGES,
                                      checks=checks())
        (fixture.root / "version-b-request.json").write_text(json.dumps(request_doc), encoding="utf-8")
        code, out = self.run_cli([fixture.root])
        self.assertEqual(0, code, out)
        self.assertIn("OFFERED", out)
        self.assertIn(APPROVED_B0[0], (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8"))

    def test_checks_file_passes_the_offer_gate(self):
        fixture = self.fixture()
        checks_file = self.root / "checks.json"
        checks_file.write_text(json.dumps(checks()), encoding="utf-8")
        code, out = self.run_cli([fixture.root, "--idea", "B1", "--reason", REASON,
                                  "--number-to-move", NUMBER, "--checks", checks_file])
        self.assertEqual(0, code, out)
        self.assertIn("OFFERED", out)


class Refusals(CliCase):
    def test_no_idea_two_ideas_and_design_system_1_are_refused_without_writing(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        for args in (
            [fixture.root, "--reason", REASON, "--number-to-move", NUMBER],
            [fixture.root, "--idea", "B0", "--idea", "B1", "--reason", REASON, "--number-to-move", NUMBER],
            [fixture.root, "--idea", "B1", "--reason", REASON, "--number-to-move", NUMBER, "--design-system", "1"],
            [fixture.root, "--idea", "B1", "--reason", REASON],
            [fixture.root, "--idea", "B1", "--number-to-move", NUMBER],
        ):
            with self.subTest(args=args):
                code, out = self.run_cli(args)
                self.assertEqual(1, code, out)
                self.assertIn("REFUSED", out)
                self.assertEqual(before, support.snapshot(fixture.root))

    def test_b2_without_the_approval_is_refused_and_with_it_builds(self):
        fixture = self.fixture()
        before = support.snapshot(fixture.root)
        code, out = self.run_cli([fixture.root, "--idea", "B2", "--reason", REASON,
                                  "--number-to-move", NUMBER])
        self.assertEqual(1, code, out)
        self.assertIn("REFUSED", out)
        self.assertEqual(before, support.snapshot(fixture.root))

        entry = support.add_picture_entry(fixture, "IMG-900")
        code, out = self.run_cli([fixture.root, "--idea", "B2", "--reason", REASON,
                                  "--number-to-move", NUMBER, "--allow-paid",
                                  "--picture-approval-id", "approval-2", "--picture", "IMG-900"])
        self.assertEqual(0, code, out)
        self.assertIn(entry["ghl_media_url"], (fixture.root / "responsive-html/index.html").read_text(encoding="utf-8"))
        diff = json.loads((fixture.root / "version-b-diff.json").read_text(encoding="utf-8"))
        self.assertEqual("approval-2", diff["paid_picture_approval"])
        self.assertEqual("IMG-900", diff["new_picture"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
