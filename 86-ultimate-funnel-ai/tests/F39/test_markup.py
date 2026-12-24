"""F39-A3 support: which words are visible, where runs and sections sit, and how the HTML is spliced."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history_fixtures as fx  # noqa: E402
from ufa.releases.history import markup  # noqa: E402


class TestMarkup(unittest.TestCase):
    def test_only_what_a_visitor_can_see_is_visible_text(self):
        page = markup.Page(fx.SAVED_PAGE)
        visible = page.visible_text()
        self.assertEqual(1, visible.count("Start today"))
        for hidden in ("Start today | Evening class", 'label": "Start today', "<!-- Start today -->",
                       "padding:24px", "placeholder", "textarea", "<option", '<p hidden>', 'aria-hidden'):
            self.assertNotIn(hidden, visible)
        self.assertIn("Start today with your outline", visible)
        self.assertEqual("hero", page.section_at(fx.visible_offset(fx.SAVED_PAGE, "Start today")))
        self.assertEqual("hero", page.section_at(fx.visible_offset(fx.SAVED_PAGE, "Register now")))

    def test_a_hidden_input_between_the_words_does_not_hide_the_words_after_it(self):
        html = ('<section data-section="intro"><p>Before <input type="hidden" name="ref" value="Start today"> after</p>'
                '<p>Start today</p></section>')
        page = markup.Page(html)
        self.assertEqual("Before after Start today", page.visible_text())
        plan = markup.find_changes(html, "Start today", "Begin now")
        self.assertTrue(plan["ok"], plan)
        self.assertEqual([{"offset": fx.visible_offset(html, "Start today"), "old_text": "Start today", "new_text": "Begin now"}],
                         plan["changes"])
        self.assertEqual('<section data-section="intro"><p>Before <input type="hidden" name="ref" value="Start today"> after</p>'
                         '<p>Begin now</p></section>', markup.apply_changes(html, plan["changes"]))

    def test_a_style_block_is_not_visible_text_and_a_link_keeps_its_address(self):
        html = ('<style>.x::after{content:"Start today"}</style>'
                '<p>Start today in <a href="https://www.example.com/join">the class</a></p>')
        page = markup.Page(html)
        self.assertEqual(1, page.visible_text().count("Start today"))
        style_offset = fx.offset_of(html, 'content:"Start today"') + len('content:"')
        plan = markup.find_changes(html, "Start today", "Join now", style_offset)
        self.assertFalse(plan["ok"])
        self.assertEqual("not_visible", plan["reason"])
        found = markup.find_changes(html, "Start today", "Join now")
        self.assertTrue(found["ok"], found)
        new_html = markup.apply_changes(html, found["changes"])
        self.assertIn('<style>.x::after{content:"Start today"}</style>', new_html)
        self.assertIn('<a href="https://www.example.com/join">the class</a>', new_html)
        self.assertIn('<p>Join now in <a href="https://www.example.com/join">the class</a></p>', new_html)

    def test_runs_stay_in_their_section_and_are_grouped_only_through_inline_tags(self):
        page = markup.Page(fx.RUNS_PAGE)
        groups = [[r["text"] for r in group] for group in page.groups() if "".join(r["text"] for r in group).strip()]
        self.assertEqual([["Build ", "your", " book tonight"], ["Bring your notes."]], groups)
        self.assertTrue(all(run["section"] == "hero" for run in page.runs if run["text"].strip()))
        plan = markup.find_changes(fx.RUNS_PAGE, "Build your book tonight", "Write your outline tonight")
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(["Build ", "your", " book tonight"], [c["old_text"] for c in plan["changes"]])
        self.assertEqual("".join(c["new_text"] for c in plan["changes"]), "Write your outline tonight")
        self.assertEqual(markup.Page(fx.RUNS_PAGE).visible_text().replace("Build your book", "Write your outline"),
                         markup.Page(markup.apply_changes(fx.RUNS_PAGE, plan["changes"])).visible_text())


if __name__ == "__main__":
    unittest.main()
