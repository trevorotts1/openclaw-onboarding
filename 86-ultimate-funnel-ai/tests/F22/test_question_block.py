"""F22-A5 and F22-A9 (and F22-A2): the one question block, added to the default page only."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402
from ufa.adapters.skill71 import question_block  # noqa: E402
from ufa.core.contracts import tables  # noqa: E402

QUESTION = "Which sounds most like you?"
CHOICES = [
    {"label": "I work alone", "address": "https://www.example.com/solo?aud=solo&pick=1"},
    {"label": "I make videos", "address": "https://www.example.com/creators?aud=creators&pick=1"},
]


def add_question(r, **changes):
    command = rig.fresh_command("page.add_question")
    command["inputs"].update(changes)
    return r.adapter.handle(command)


class TestTheBlockItself(unittest.TestCase):
    def test_the_block_is_plain_links_with_no_script_and_no_raw_colour_or_size(self):
        block = question_block.render(QUESTION, CHOICES)
        self.assertEqual([], question_block.block_problems(block))
        self.assertEqual([], question_block.raw_style_problems(block))
        self.assertIn(QUESTION, block)
        self.assertEqual(2, block.count("<a "))
        self.assertIn('href="https://www.example.com/solo?aud=solo&amp;pick=1"', block)
        self.assertIn(">I work alone</a>", block)
        self.assertNotIn("<script", block.lower())
        self.assertNotIn("javascript:", block.lower())
        for token in question_block.tokens_used(block):
            self.assertTrue(token.startswith("--sl-"), token)
        self.assertIn("sl-opening", block)
        self.assertIn("sl-opening-headline", block)

    def test_raw_colours_sizes_scripts_and_other_tags_are_named_as_problems(self):
        block = ('<section class="sl-opening" style="color: #ff0000; font-size: 14px"><script>x()</script>'
                 '<img src="https://example.com/x.png"></section>')
        problems = " ".join(question_block.block_problems(block))
        self.assertIn("raw hex colour", problems)
        self.assertIn("raw size", problems)
        self.assertIn("<script>", problems)
        self.assertIn("img", problems)

    def test_the_page_style_check_names_missing_tokens_and_classes(self):
        block = question_block.render(QUESTION, CHOICES)
        self.assertEqual([], question_block.missing_page_style(rig.FIXTURE_HTML, block))
        bare = "<section data-section=\"1\"></section>"
        missing = question_block.missing_page_style(bare, block)
        self.assertIn("--sl-space-3", missing)
        self.assertIn(".sl-opening", missing)


class TestAddQuestion(unittest.TestCase):
    def test_the_block_is_added_under_the_first_section_as_a_new_revision(self):
        r = rig.Rig(self)
        rev1 = copy.deepcopy(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
        html1 = (Path(r.workspace) / rev1["body"]["html_file"]).read_text(encoding="utf-8")
        result = add_question(r)
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertTrue(details["added"])
        self.assertIsNone(details["why_not"])
        self.assertEqual((2, "solo", "A"), (details["revision"], details["page_key"], details["version"]))
        rev2 = r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2)
        self.assertEqual(details["html_file"], rev2["body"]["html_file"])
        html2 = (Path(r.workspace) / rev2["body"]["html_file"]).read_text(encoding="utf-8")
        first_close = html2.index("</section>")
        block_at = html2.index('data-block="question-block"')
        second_open = html2.index('data-section="2"')
        self.assertTrue(first_close < block_at < second_open, "directly under the page's first section")
        self.assertIn(QUESTION, html2)
        self.assertIn("I work alone", html2)
        self.assertIn("I make videos", html2)
        self.assertNotIn("<script", html2.split("</section>", 1)[1].split('data-section="2"')[0].lower())
        self.assertTrue(rev2["body"]["needs_look"])
        self.assertIsNone(rev2["body"]["look_receipt"])
        self.assertEqual(1, rev2["body"]["undo_point"])
        paste2 = (Path(r.workspace) / rev2["body"]["paste_ready_file"]).read_text(encoding="utf-8")
        self.assertIn('data-block="question-block"', paste2)
        self.assertEqual(rev1, r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
        self.assertEqual(html1, (Path(r.workspace) / rev1["body"]["html_file"]).read_text(encoding="utf-8"))
        self.assertEqual([], r.called("write_intake.py"), "the block needs no new intake")

    def test_the_revision_is_checked_by_page_measured_and_conversion_checks_before_it_is_stored(self):
        r = rig.Rig(self)
        self.assertEqual("done", add_question(r)["state"])
        names = [Path(argv[1]).name for argv in r.argvs() if "--help" not in argv]
        self.assertEqual(["validate_page.py", "validate_design.py", "conversion_check.py", "pictures.py"], names)
        kept = r.store.get(rig.CLIENT, "page_checks", f"{rig.RUN}:solo:A:r2")["body"]
        self.assertEqual((3, 2), (len(kept["measured_checks"]), len(kept["pictures"])), "its own checks and pictures")

    def test_when_skill_71_refuses_the_block_it_is_left_out_and_the_quiz_link_offered(self):
        for script, output in (("validate_design.py", "FAIL: contrast on the question choice is 2.0 to 1"),
                               ("conversion_check.py", "FAIL: a second action competes with the main one")):
            with self.subTest(script=script):
                r = rig.Rig(self, check_failures={script: (1, output)})
                rev1 = copy.deepcopy(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
                result = add_question(r)
                self.assertEqual("done", result["state"], result["message"])
                details = result["details"]
                self.assertFalse(details["added"])
                self.assertEqual(1, details["revision"])
                self.assertEqual(rev1["body"]["html_file"], details["html_file"])
                self.assertIn(output, details["why_not"])
                self.assertIn("quiz link", details["why_not"])
                self.assertIsNone(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
                self.assertEqual(rev1, r.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
                current = (Path(r.workspace) / "runs/client-a/run-a/responsive-html/index.html").read_text(encoding="utf-8")
                self.assertEqual(rig.FIXTURE_HTML, current, "the page is put back as it was")

    def test_the_block_is_added_to_the_default_page_only(self):
        r = rig.Rig(self, store_seed=False)
        r.store.put("campaign", copy.deepcopy(tables.examples()["contracts"]["campaign"]))
        r.store.put("destination", rig.destination_record(default_page_key="main"))
        r.store.put("offer", rig.offer_record())
        rig.seed_page(self, r.host, r.store)
        result = add_question(r)
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("default page", result["message"])
        self.assertIsNone(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual(["write_intake.py"], [Path(a[1]).name for a in r.argvs()], "only the readiness probe ran")

    def test_a_page_without_the_tokens_leaves_the_block_out(self):
        html = rig.FIXTURE_HTML.replace("  --sl-space-3: 0.75rem;\n", "")
        r = rig.Rig(self, html=html)
        result = add_question(r)
        self.assertEqual("done", result["state"], result["message"])
        self.assertFalse(result["details"]["added"])
        self.assertIn("--sl-space-3", result["details"]["why_not"])
        self.assertIsNone(r.store.get("client-a", "page_revision", "run-a:solo:A", revision=2))
        self.assertEqual(["write_intake.py"], [Path(a[1]).name for a in r.argvs()])

    def test_a_missing_stored_revision_is_refused(self):
        r = rig.Rig(self)
        result = add_question(r, revision=5)
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))


if __name__ == "__main__":
    unittest.main()
