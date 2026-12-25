"""F25-A6, F25-A7, F25-A8: the code block plan cuts only between sections, names blocks, and refuses bad pages."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from ufa.adapters.skill06 import blocks  # noqa: E402

STYLE = "<style>.hero{color:#112233}.close{color:#112233}</style>\n"
CHOOSER = "<script>/* ufa chooser */ var pages = {};</script>"


def section(name, words, chars):
    body = ("Word%s " % name) + ("lorem ipsum dolor sit amet " * (chars // 27 + 1))
    return f'<section id="{name}"><h2>Section {name} heading</h2><p>{body[:chars]}</p></section>\n'


def twin(name, words):
    """A section big enough to be a block of its own; its filler is the same in every one."""
    return f'<section id="{name}">{words}<p>{"lorem ipsum dolor sit amet " * 4500}</p></section>\n'


class TestBlockPlan(unittest.TestCase):
    def plan(self, code, key="solo", existing=0):
        return blocks.plan_blocks(code, key, existing)

    def test_small_page_is_one_block_and_joins_exactly(self):
        code = STYLE + section("hero", "a", 100) + section("close", "b", 100)
        plan = self.plan(code)
        self.assertEqual(1, len(plan["blocks"]))
        block = plan["blocks"][0]
        self.assertEqual(("solo-b01", 1, len(code.encode())), (block["name"], block["place"], block["bytes"]))
        self.assertEqual(code, block["code"])
        self.assertEqual(blocks._sha256(code), block["sha256"])
        self.assertIn(block["marker"], block["code"])
        self.assertIn(block["marker"], blocks.visible_text(block["code"]))
        self.assertEqual(code, "".join(b["code"] for b in plan["blocks"]))

    def test_planted_page_over_256kb_is_cut_between_sections_and_joins_exactly(self):
        code = STYLE + "".join(section(f"s{i}", i, 70000) for i in range(6))
        self.assertGreater(len(code.encode()), blocks.MAX_BLOCK_BYTES)
        plan = self.plan(code, "solo")
        self.assertGreaterEqual(len(plan["blocks"]), 2)
        joined = "".join(b["code"] for b in plan["blocks"])
        self.assertEqual(code.encode(), joined.encode(), "blocks joined in order give back the code byte for byte")
        self.assertEqual([f"solo-b{i:02d}" for i in range(1, len(plan["blocks"]) + 1)], [b["name"] for b in plan["blocks"]])
        self.assertEqual(list(range(1, len(plan["blocks"]) + 1)), [b["place"] for b in plan["blocks"]])
        self.assertEqual(6, joined.count("<section"))
        seen = set()
        for block in plan["blocks"]:
            self.assertLessEqual(block["bytes"], blocks.MAX_BLOCK_BYTES, block["name"])
            self.assertTrue(block["code"].lstrip().startswith(("<style", "<section")), block["name"])
            self.assertTrue(block["code"].rstrip().endswith(("</section>", "</style>")), block["name"])
            self.assertEqual(block["code"].count("<section"), block["code"].count("</section>"))
            self.assertIn(block["marker"], block["code"])
            self.assertIn(block["marker"], blocks.visible_text(block["code"]))
            self.assertNotIn(block["marker"], seen)
            seen.add(block["marker"])
        self.assertTrue(plan["blocks"][0]["code"].startswith(STYLE), "the shared style is at the top of the first block")

    def test_each_block_aims_at_180kb(self):
        code = STYLE + "".join(section(f"s{i}", i, 65000) for i in range(5))
        plan = self.plan(code)
        self.assertGreaterEqual(len(plan["blocks"]), 2)
        for block in plan["blocks"][1:]:
            self.assertLessEqual(block["bytes"], blocks.TARGET_BYTES, block["name"])
        self.assertTrue(all(b["bytes"] <= blocks.TARGET_BYTES for b in plan["blocks"][:-1]))

    def test_a_part_bigger_than_180kb_sits_alone(self):
        big = section("big", "a", 200000)
        small = section("small", "b", 200)
        self.assertLess(len(big.encode()), blocks.MAX_BLOCK_BYTES)
        plan = self.plan(STYLE + big + small)
        self.assertEqual(2, len(plan["blocks"]))
        self.assertIn('id="big"', plan["blocks"][0]["code"])
        self.assertNotIn('id="small"', plan["blocks"][0]["code"])
        self.assertIn('id="small"', plan["blocks"][1]["code"])
        self.assertTrue(plan["blocks"][0]["code"].startswith(STYLE))

    def test_a_part_over_256kb_is_refused_by_name(self):
        code = STYLE + f'<section id="huge"><p>{"x" * (blocks.MAX_BLOCK_BYTES + 10)}</p></section>'
        with self.assertRaises(blocks.BlockPlanError) as caught:
            self.plan(code)
        self.assertIn("huge", str(caught.exception))
        self.assertIn("256", str(caught.exception))

    def test_a_style_after_the_first_section_is_refused_by_name(self):
        code = section("hero", "a", 100) + STYLE
        with self.assertRaises(blocks.BlockPlanError) as caught:
            self.plan(code)
        self.assertIn("style", str(caught.exception).lower())
        self.assertIn("first section", str(caught.exception))

    def test_an_id_used_twice_is_refused_before_anything_is_installed(self):
        code = STYLE + section("hero", "a", 100) + section("hero", "b", 100)
        with self.assertRaises(blocks.BlockPlanError) as caught:
            self.plan(code)
        self.assertIn("hero", str(caught.exception))
        self.assertIn("more than once", str(caught.exception))

    def test_style_and_script_parts_ride_with_their_neighbour(self):
        a, b = section("one", "a", 120000), section("two", "b", 120000)
        mid = "<script>/* between */ var a = 1;</script>\n"
        tail = "<script>/* tail */ var b = 2;</script>\n"
        code = STYLE + a + mid + b + tail
        plan = self.plan(code)
        self.assertEqual(2, len(plan["blocks"]))
        first, second = plan["blocks"]
        self.assertTrue(first["code"].startswith(STYLE))
        self.assertIn('id="one"', first["code"])
        self.assertIn("/* between */", first["code"])
        self.assertNotIn('id="two"', first["code"])
        self.assertIn('id="two"', second["code"])
        self.assertIn("/* tail */", second["code"])
        self.assertTrue(all(blocks.visible_text(blk["code"]) for blk in plan["blocks"]))
        self.assertEqual(code, first["code"] + second["code"])

    def test_the_chooser_comes_first_in_the_first_block_before_the_style(self):
        code = STYLE + "".join(section(f"s{i}", i, 70000) for i in range(5))
        whole = CHOOSER + code
        plan = self.plan(whole)
        self.assertGreaterEqual(len(plan["blocks"]), 2)
        first = plan["blocks"][0]["code"]
        self.assertTrue(first.startswith(CHOOSER))
        self.assertLess(first.index(CHOOSER), first.index("<style"))
        self.assertLess(first.index("<style"), first.index("<section"))
        self.assertEqual(whole.encode(), "".join(b["code"] for b in plan["blocks"]).encode())
        self.assertNotIn("ufa chooser", plan["blocks"][0]["marker"])

    def test_a_page_that_fits_one_block_gets_one_block(self):
        code = STYLE + section("hero", "a", 500)
        plan = self.plan(code)
        self.assertEqual(1, len(plan["blocks"]))
        self.assertEqual(plan, self.plan(code), "the same code always gives the same plan")

    def test_a_revision_is_never_planned_with_fewer_blocks_than_the_page_holds(self):
        code = STYLE + section("hero", "a", 500)
        with self.assertRaises(blocks.BlockPlanError) as caught:
            blocks.plan_blocks(code, "solo", existing_blocks=2)
        self.assertIn("already holds 2", str(caught.exception))
        self.assertIn("1", str(caught.exception))

    def test_a_page_with_no_words_a_visitor_can_see_is_refused(self):
        for code in (STYLE, STYLE + "<script>var x = 1;</script>", "<section id=\"empty\"><img src=\"https://media.example.com/a.png\"></section>"):
            with self.assertRaises(blocks.BlockPlanError, msg=code):
                self.plan(code)

    def test_comments_whitespace_and_nested_same_tags_are_kept_byte_for_byte(self):
        code = ("<!-- top -->\n" + STYLE + "  \n<section id=\"a\"><div><section id=\"inner\"><p>Nested words</p></section></div></section>\n"
                + "<section id=\"b\"><p>More words here</p></section><!-- end -->")
        plan = self.plan(code)
        self.assertEqual(code, "".join(b["code"] for b in plan["blocks"]))
        self.assertNotIn("inner", [d for d in blocks._duplicate_ids(code)])

    def test_an_unclosed_top_level_tag_is_refused(self):
        with self.assertRaises(blocks.BlockPlanError):
            self.plan("<section id=\"a\"><p>Never closed</p>")

    def test_sections_opening_with_the_same_heading_get_markers_found_once_on_the_whole_page(self):
        code = STYLE + twin("one", "<h2>Save your seat</h2><p>Tuesday evening class</p><p>Save this page.</p>") \
            + twin("two", "<h2>Save your seat</h2><p>Questions before you join</p>")
        plan = self.plan(code)
        page = blocks.visible_text(code)
        self.assertEqual(2, len(plan["blocks"]))
        for block in plan["blocks"]:
            self.assertEqual(1, page.count(block["marker"]), block["marker"])
            self.assertIn(block["marker"], blocks.visible_text(block["code"]))
        self.assertEqual(["Tuesday evening class", "Questions before you join"], [b["marker"] for b in plan["blocks"]])
        self.assertEqual(code, "".join(b["code"] for b in plan["blocks"]))

    def test_a_block_with_no_words_of_its_own_is_refused_by_number(self):
        code = STYLE + twin("one", "<h2>Save your seat</h2><p>Tuesday evening class</p>") + twin("two", "<h2>Save your seat</h2>")
        with self.assertRaises(blocks.BlockPlanError) as caught:
            self.plan(code)
        self.assertEqual("block 2 has no words that appear only once on the page", str(caught.exception))

    def test_the_name_of_a_character_code_is_never_a_marker(self):
        # A visitor sees "Q&A", never "amp"; the only "amp" a visitor can see is inside block 1's "example".
        code = STYLE + twin("one", "<h2>One example</h2>") + twin("two", "<h2>Q&amp;A</h2><p>Ask before you join</p>")
        self.assertEqual(["One example", "Ask before you join"], [b["marker"] for b in self.plan(code)["blocks"]])

    def test_markers_that_were_already_unique_stay_the_same(self):
        long_words = "This paragraph is the first thing in its block and " + "runs on well past the marker's own length, " * 4
        code = STYLE + twin("one", "<h2>Section one heading</h2>") + twin("two", f"<p>{long_words}</p>") \
            + twin("three", "<h2>Tomas &amp; Ana teach</h2>")
        self.assertEqual(["Section one heading", long_words[:120].rstrip(), "Tomas"],
                         [b["marker"] for b in self.plan(code)["blocks"]])

    def test_public_plan_leaves_the_code_out(self):
        plan = self.plan(STYLE + section("hero", "a", 100))
        public = blocks.public_blocks(plan)
        self.assertEqual([{"name", "place", "bytes", "sha256"}], [set(b) for b in public])

    def test_a_revision_with_new_words_prefers_a_marker_the_earlier_code_did_not_have(self):
        old = STYLE + '<section id="hero"><h1>Plan your book in one evening</h1><p>Price 97</p></section>\n'
        new = old.replace("97", "47")
        before = self.plan(old)
        after = blocks.plan_blocks(new, "solo", existing_blocks=1, earlier=old)
        self.assertEqual("Plan your book in one evening", before["blocks"][0]["marker"])
        self.assertEqual("Price 47", after["blocks"][0]["marker"])
        self.assertNotIn(after["blocks"][0]["marker"], blocks.visible_text(old))
        self.assertIn(after["blocks"][0]["marker"], blocks.visible_text(new))

    def test_a_revision_whose_words_did_not_change_keeps_todays_marker(self):
        old = STYLE + '<section id="hero"><h1>Plan your book in one evening</h1><p>Price 97</p></section>\n'
        new = old.replace("#112233", "#443322")
        before = self.plan(old)
        after = blocks.plan_blocks(new, "solo", existing_blocks=1, earlier=old)
        self.assertNotEqual(before["blocks"][0]["sha256"], after["blocks"][0]["sha256"])
        self.assertEqual(before["blocks"][0]["marker"], after["blocks"][0]["marker"])


if __name__ == "__main__":
    unittest.main()
