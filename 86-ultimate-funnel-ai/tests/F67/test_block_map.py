"""F67-A1: the block map of a saved page, read from its stored HTML file, stable on a second run."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402
from ufa.studio.blocks import document  # noqa: E402

ID_PATTERN = "^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"


class TestBlockMap(unittest.TestCase):
    def assert_block_shape(self, mapping, html, page, revision):
        self.assertEqual({"page", "revision", "blocks"}, set(mapping))
        self.assertEqual((page, revision), (mapping["page"], mapping["revision"]))
        blocks = mapping["blocks"]
        self.assertIsInstance(blocks, list)
        previous, seen = -1, set()
        for block in blocks:
            self.assertEqual({"block_id", "kind", "parent_id", "start", "end"}, set(block))
            self.assertRegex(block["block_id"], ID_PATTERN)
            self.assertIn(block["kind"], ("section", "heading", "text", "list_item", "picture", "button", "form"))
            self.assertNotIn(block["block_id"], seen, "a block appears once")
            seen.add(block["block_id"])
            self.assertIsInstance(block["start"], int)
            self.assertIsInstance(block["end"], int)
            self.assertGreaterEqual(block["start"], 0)
            self.assertGreaterEqual(block["end"], block["start"])
            self.assertLessEqual(block["end"], len(html))
            self.assertGreaterEqual(block["start"], previous, "blocks are ordered by start offset")
            previous = block["start"]
        for block in blocks:
            self.assertTrue(block["parent_id"] is None or block["parent_id"] in seen)
            if block["parent_id"] is not None:
                parent = next(item for item in blocks if item["block_id"] == block["parent_id"])
                self.assertLessEqual(parent["start"], block["start"])
                self.assertGreaterEqual(parent["end"], block["end"])

    def test_every_kind_is_listed_once_with_offsets_that_cut_the_stored_file_exactly(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE)
        html = fx.SAVED_PAGE
        answer = world.handle(fx.block_map_command())
        self.assertEqual("done", answer["state"], answer["message"])
        mapping = answer["details"]
        self.assert_block_shape(mapping, html, "run-a:solo:A", 1)
        blocks = mapping["blocks"]
        self.assertEqual(["section", "heading", "text", "list_item", "picture", "button", "form"],
                         [block["kind"] for block in blocks])
        self.assertEqual(["block_section_1", "block_heading_1", "block_text_1", "block_list_item_1",
                          "block_picture_1", "block_button_1", "block_form_1"],
                         [block["block_id"] for block in blocks])
        self.assertEqual([None] + ["block_section_1"] * 6, [block["parent_id"] for block in blocks])

        section, heading, text, item, picture, button, form = blocks
        for block, opening, closing in ((section, "<section ", "</section>"), (heading, "<h1 ", "</h1>"),
                                        (text, "<p ", "</p>"), (item, "<li", "</li>"),
                                        (button, "<button ", "</button>"), (form, "<form ", "</form>")):
            piece = html[block["start"]:block["end"]]
            self.assertTrue(piece.startswith(opening), (block["block_id"], piece[:30]))
            self.assertTrue(piece.endswith(closing), (block["block_id"], piece[-30:]))
        piece = html[picture["start"]:picture["end"]]
        self.assertTrue(piece.startswith("<img "), piece[:30])
        self.assertTrue(piece.endswith(">"), piece[-30:])
        self.assertIn('alt="A writer outlining a book"', piece)
        self.assertEqual("\n</body>\n</html>\n", html[section["end"]:])

        # Every element of each listed kind in the page appears once in the map.
        self.assertEqual(html.count("<section "), sum(b["kind"] == "section" for b in blocks))
        self.assertEqual(html.count("<h1 "), sum(b["kind"] == "heading" for b in blocks))
        self.assertEqual(html.count("<p "), sum(b["kind"] == "text" for b in blocks))
        self.assertEqual(html.count("<li>"), sum(b["kind"] == "list_item" for b in blocks))
        self.assertEqual(html.count("<img "), sum(b["kind"] == "picture" for b in blocks))
        self.assertEqual(html.count("<button "), sum(b["kind"] == "button" for b in blocks))
        self.assertEqual(html.count("<form "), sum(b["kind"] == "form" for b in blocks))

        stored_file = fx.revision(world)["body"]["html_file"]
        card = fx.cards(world)[0]
        self.assertEqual(("page", "run-a:solo:A", 1, stored_file, "draft"),
                         (card["card_kind"], card["record"]["id"], card["record"]["revision"],
                          card["html_file"], card["state"]))
        self.assertIn("Block map", card["title"])
        self.assertEqual(len(blocks), len(card["content"]["lines"]))
        self.assertTrue(card["content"]["lines"][0].startswith("block_section_1 section"))
        self.assertEqual([], world.skill.checked)
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")

    def test_the_same_revision_gives_the_same_map_on_a_second_run(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE)
        first = world.handle(fx.block_map_command())
        stored_before = world.host.fetch_file("client-a", "run-a", fx.revision(world)["body"]["html_file"])
        second = world.handle(fx.block_map_command(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", second["state"], second["message"])
        self.assertEqual(first["details"], second["details"])
        self.assertEqual(first["details"], document.block_map(fx.SAVED_PAGE, "run-a:solo:A", 1))
        self.assertEqual(stored_before,
                         world.host.fetch_file("client-a", "run-a", fx.revision(world)["body"]["html_file"]))
        self.assertEqual(1, fx.revision(world)["revision"])
        self.assertEqual(2, len(fx.cards(world)))

    def test_two_sections_list_every_block_once_with_its_own_section_as_parent(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SECTION_PAGE)
        answer = world.handle(fx.block_map_command())
        self.assertEqual("done", answer["state"], answer["message"])
        mapping = answer["details"]
        self.assert_block_shape(mapping, fx.SECTION_PAGE, "run-a:solo:A", 1)
        blocks = mapping["blocks"]
        counts = {}
        for block in blocks:
            counts[block["kind"]] = counts.get(block["kind"], 0) + 1
        self.assertEqual({"section": 3, "heading": 3, "text": 2, "list_item": 2, "picture": 1, "button": 2, "form": 1}, counts)
        sections = [block for block in blocks if block["kind"] == "section"]
        for section in sections:
            inside = [b for b in blocks if b["start"] > section["start"] and b["end"] <= section["end"]]
            self.assertTrue(inside, section["block_id"])
            for block in inside:
                ancestor = block
                while ancestor["parent_id"] is not None:
                    ancestor = next(item for item in blocks if item["block_id"] == ancestor["parent_id"])
                self.assertEqual(section["block_id"], ancestor["block_id"], block["block_id"])
        button = next(block for block in blocks if block["block_id"] == "block_button_1")
        self.assertIn('class="sl-cta sl-opening-button"', fx.SECTION_PAGE[button["start"]:button["end"]])

    def test_a_design_system_2_page_lists_its_sections_and_button_anchors(self):
        world = fx.World(self)
        fx.add_revision(world, fx.DESIGN_SYSTEM_PAGE)
        answer = world.handle(fx.block_map_command())
        self.assertEqual("done", answer["state"], answer["message"])
        mapping = answer["details"]
        self.assert_block_shape(mapping, fx.DESIGN_SYSTEM_PAGE, "run-a:solo:A", 1)
        blocks = mapping["blocks"]
        self.assertEqual(2, sum(block["kind"] == "section" for block in blocks))
        self.assertEqual(1, sum(block["kind"] == "picture" for block in blocks))
        self.assertEqual(2, sum(block["kind"] == "button" for block in blocks))
        first_section = next(block for block in blocks if block["block_id"] == "block_section_1")
        self.assertIn('data-block="hero-type-led"', fx.DESIGN_SYSTEM_PAGE[first_section["start"]:first_section["end"]])
        buttons = [block for block in blocks if block["kind"] == "button"]
        self.assertIn("sl-opening-button", fx.DESIGN_SYSTEM_PAGE[buttons[0]["start"]:buttons[0]["end"]])

    def test_a_hidden_section_or_picture_stays_in_the_map(self):
        html = (fx.SECTION_PAGE
                .replace('<section data-section="story"', '<section hidden data-section="story"')
                .replace('<img id="hero-pic"', '<img hidden id="hero-pic"'))
        mapping = document.block_map(html, "run-a:solo:A", 2)
        self.assertEqual(3, sum(block["kind"] == "section" for block in mapping["blocks"]))
        self.assertEqual(1, sum(block["kind"] == "picture" for block in mapping["blocks"]))
        self.assert_block_shape(mapping, html, "run-a:solo:A", 2)

    def test_a_bad_input_or_another_campaign_is_refused_and_writes_nothing(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE)
        cases = [
            (fx.block_map_command(revision=2), "stale_revision"),
            (fx.make_command("page.block_map", {"page": "run-b:solo:A", "revision": 1}, page="run-b:solo:A"), "invalid_input"),
            (fx.make_command("page.block_map", {"page": "run-a:solo:A", "revision": 1, "extra": "x"}), "invalid_input"),
            (fx.make_command("page.block_map", {"page": "run-a:solo:A", "revision": 0}), "invalid_input"),
            (fx.block_map_command(target={"kind": "page", "id": "run-a:other:A"}), "invalid_input"),
        ]
        for command, code in cases:
            answer = world.handle(command)
            self.assertEqual(("refused", code), (answer["state"], answer["failure_code"]), command["action"])
        self.assertEqual(1, fx.revision(world)["revision"])
        self.assertEqual([], fx.cards(world))


if __name__ == "__main__":
    unittest.main()
