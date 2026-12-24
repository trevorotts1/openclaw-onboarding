"""F68-A1 to F68-A4: restyle text, sections and pictures over F39's revision rules."""
import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import style_fixtures as fx  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.releases.history import markup as page_markup  # noqa: E402
from ufa.studio.blocks.document import block_map as document_block_map  # noqa: E402
from ufa.studio.style import INPUT_SCHEMAS, STYLE_PROPERTIES, PageStyler, block_map  # noqa: E402
from ufa.studio.style import blocks  # noqa: E402


def snapshot(world):
    return (copy.deepcopy(world.store.events("client-a", "run-a")),
            copy.deepcopy(world.store.find("client-a", "release")),
            copy.deepcopy(world.store.get("client-a", "page_revision", "run-a:solo:A")),
            fx.files_under(world))


class RowCase(unittest.TestCase):
    def revision(self, world, record_id="run-a:solo:A", revision=None):
        return world.store.get("client-a", "page_revision", record_id, revision=revision)

    def assert_only_block_changed(self, before, after, block_id):
        old, new = blocks.locate(before, block_id), blocks.locate(after, block_id)
        self.assertIsNotNone(old, block_id)
        self.assertIsNotNone(new, block_id)
        self.assertEqual(before[:old["start"]], after[:new["start"]], "bytes before the named block changed")
        self.assertEqual(before[old["end"]:], after[new["end"]:], "bytes after the named block changed")
        for other in blocks.block_map(before, "p", 1)["blocks"]:
            if other["block_id"] == block_id:
                continue
            if other["start"] <= old["start"] and other["end"] >= old["end"]:
                continue  # an ancestor of the named block contains the changed bytes
            moved = blocks.locate(after, other["block_id"])
            self.assertIsNotNone(moved, other["block_id"])
            self.assertEqual(before[other["start"]:other["end"]], after[moved["start"]:moved["end"]],
                             f"block {other['block_id']} changed")
        return new

    def assert_one_change(self, world, result, before_html, block_id, *, lines=()):
        self.assertEqual("done", result["state"], result["message"])
        details = result["details"]
        self.assertEqual((2, 1, False), (details["revision"], details["undo_point"], details["needs_look"]))
        self.assertTrue(details["html_file"].endswith("/solo/A/r2.html"), details["html_file"])
        self.assertEqual(details["html_file"], result["evidence"])
        stored = self.revision(world, revision=2)["body"]
        self.assertEqual((details["html_file"], 1, False), (stored["html_file"], stored["undo_point"], stored["needs_look"]))
        html = world.host.fetch_file("client-a", "run-a", details["html_file"]).decode("utf-8")
        self.assertEqual(fx.page_code(html), world.host.fetch_file("client-a", "run-a", stored["paste_ready_file"]).decode("utf-8"),
                         "the code Skill 6 installs carries the change")
        new = self.assert_only_block_changed(before_html, html, block_id)
        card = fx.cards(world)[0]
        self.assertEqual(("page", "run-a:solo:A", 2, details["html_file"], "draft"),
                         (card["card_kind"], card["record"]["id"], card["record"]["revision"],
                          card["html_file"], card["state"]))
        release = world.store.find("client-a", "release")[0]
        self.assertEqual((1, 2, "applied", self.revision(world, revision=1)["body"]["html_file"], details["html_file"]),
                         (release["expected_version"], release["observed_version"], release["state"],
                          release["before"]["page"], release["after"]["page"]))
        checked = world.skill.checked[0]
        self.assertEqual(("page.check", 2, False, False),
                         (checked["action"], checked["inputs"]["revision"], checked["inputs"]["with_look"],
                          checked["inputs"]["look_only"]))
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")
        for line in lines:
            self.assertIn(line, card["content"]["lines"])
        return html, new


class TestBlockMap(unittest.TestCase):
    """The block map of a saved test page follows F64's shape and cuts the stored file exactly."""

    def test_every_block_once_with_exact_offsets_and_stable(self):
        first = block_map(fx.PAGE, "run-a:solo:A", 1)
        second = block_map(fx.PAGE, "run-a:solo:A", 1)
        self.assertEqual(first, second)
        self.assertEqual({"page", "revision", "blocks"}, set(first))
        self.assertEqual(("run-a:solo:A", 1), (first["page"], first["revision"]))
        json.dumps(first)
        kinds = [block["kind"] for block in first["blocks"]]
        self.assertEqual(["section", "heading", "text", "list_item", "picture", "button", "form", "button",
                          "picture", "picture"], kinds)
        self.assertEqual(["block_section_1", "block_heading_1", "block_text_1", "block_list_item_1",
                          "block_picture_1", "block_button_1", "block_form_1", "block_button_2",
                          "block_picture_2", "block_picture_3"], [block["block_id"] for block in first["blocks"]])
        by_id = {block["block_id"]: block for block in first["blocks"]}
        self.assertEqual("block_section_1", by_id["block_heading_1"]["parent_id"])
        self.assertEqual("block_section_1", by_id["block_picture_1"]["parent_id"])
        self.assertEqual("block_form_1", by_id["block_button_2"]["parent_id"])
        self.assertIsNone(by_id["block_section_1"]["parent_id"])
        for block in first["blocks"]:
            cut = fx.PAGE[block["start"]:block["end"]]
            self.assertTrue(cut.startswith("<"), block["block_id"])
            self.assertTrue(cut.endswith(">"), block["block_id"])
            if block["kind"] == "section":
                self.assertTrue(cut.startswith("<section") and cut.endswith("</section>"))
            if block["kind"] == "heading":
                self.assertTrue(cut.startswith("<h1") and cut.endswith("</h1>"))
            if block["kind"] == "picture":
                self.assertTrue(cut.startswith("<img ") and cut.endswith(">"))
            if block["kind"] == "form":
                self.assertTrue(cut.startswith("<form") and cut.endswith("</form>"))
        self.assertEqual("<img src=\"runs/run-a/solo/old.png\" alt=\"A writer outlining a book\" width=\"800\" "
                         "height=\"600\" style=\"max-width: 100%\">", fx.PAGE[by_id["block_picture_1"]["start"]:by_id["block_picture_1"]["end"]])

    def test_a_nested_section_and_a_head_element_are_not_separate_blocks(self):
        html = ("<!doctype html><html><head><title>T</title></head><body><section><p>Outer</p>"
                "<section><p>Inner</p></section></section></body></html>")
        mapping = block_map(html, "run-a:solo:A", 1)
        self.assertEqual(["section", "text", "text"], [block["kind"] for block in mapping["blocks"]])
        self.assertEqual("block_section_1", mapping["blocks"][2]["parent_id"])


class TestOneBlockReader(unittest.TestCase):
    """F68 carries no second reader: block ids match F67's reader on every fixture page."""

    def test_style_block_map_uses_f67s_reader_only(self):
        self.assertFalse(hasattr(blocks, "scan"))
        path = Path(__file__).resolve().parent.parent / "F67" / "fixtures.py"
        spec = importlib.util.spec_from_file_location("f67_fixtures_for_f68", path)
        f67 = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(f67)
        for name, html in (("saved", f67.SAVED_PAGE), ("section", f67.SECTION_PAGE),
                           ("design_system", f67.DESIGN_SYSTEM_PAGE), ("page", fx.PAGE),
                           ("simple", fx.SIMPLE_PAGE)):
            ours = blocks.block_map(html, "run-a:solo:A", 1)
            theirs = document_block_map(html, "run-a:solo:A", 1)
            self.assertEqual([block["block_id"] for block in theirs["blocks"]],
                             [block["block_id"] for block in ours["blocks"]], name)
            self.assertEqual(theirs, ours, name)


class TestHistoryNotes(RowCase):
    """F68's two changes keep the maker and one-line summary beside the new revision."""

    def test_page_set_style_stores_the_maker_and_summary_line_note(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        first = world.handle(fx.style_command(block_id="block_text_1", prop="bold", value=True,
                                              principal={"kind": "agent", "id": "agent-1"}))
        self.assertEqual("done", first["state"], first["message"])
        note = world.store.get("client-a", "page_history", "run-a:solo:A:r2")
        self.assertIsNotNone(note)
        self.assertEqual(("agent", "Set bold on block_text_1 to True", "change", 2),
                         (note["body"]["by"], note["body"]["description"], note["body"]["change_kind"],
                          note["body"]["revision"]))
        second = world.handle(fx.style_command(revision=2, block_id="block_heading_1", prop="italic", value=True,
                                               origin={"door": "app", "ref": "studio:chat-1"},
                                               command_id="command-2", request_key="request-2"))
        self.assertEqual("done", second["state"], second["message"])
        note2 = world.store.get("client-a", "page_history", "run-a:solo:A:r3")
        self.assertIsNotNone(note2)
        self.assertEqual(("owner_app", "Set italic on block_heading_1 to True"),
                         (note2["body"]["by"], note2["body"]["description"]))


class TestA1ListedProperties(RowCase):
    """F68-A1: each listed property applies to the named block only, as a new revision, undo point and card."""

    CASES = (
        ("corner", 24, "block_picture_1", "border-radius: 24px"),
        ("fit", "fill the box", "block_picture_1", "object-fit: cover"),
        ("fit", "fit inside it", "block_picture_1", "object-fit: contain"),
        ("opacity", 40, "block_picture_1", "opacity: 0.4"),
        ("visible", False, "block_picture_1", "display: none"),
        ("visible", False, "block_section_1", "display: none"),
        ("text_size", "lg", "block_heading_1", "font-size: var(--sl-text-subheading)"),
        ("bold", True, "block_text_1", "font-weight: 700"),
        ("italic", True, "block_heading_1", "font-style: italic"),
        ("underline", True, "block_text_1", "text-decoration-line: underline"),
        ("strike_through", True, "block_text_1", "text-decoration-line: line-through"),
        ("alignment", "centre", "block_heading_1", "text-align: center"),
        ("colour", "#B45309", "block_text_1", "color: var(--sl-color-accent)"),
        ("link", "https://www.example.com/class", "block_button_1", 'href="https://www.example.com/class"'),
        ("link", "https://www.example.com/class", "block_text_1",
         '<a href="https://www.example.com/class">Bring your notes'),
    )

    def test_each_property_changes_only_its_named_block(self):
        for prop, value, block_id, expected in self.CASES:
            with self.subTest(prop=prop, block_id=block_id):
                world = fx.World(self)
                fx.add_revision(world, fx.PAGE, revision=1)
                result = world.handle(fx.style_command(block_id=block_id, prop=prop, value=value))
                html, new = self.assert_one_change(world, result, fx.PAGE, block_id)
                cut = html[new["start"]:new["end"]]
                self.assertIn(expected, cut)
                self.assertIn("Set " + prop, fx.cards(world)[0]["content"]["lines"][0])
                if prop != "visible":
                    self.assertEqual(page_markup.Page(fx.PAGE).visible_text(), page_markup.Page(html).visible_text())
                if prop == "corner":
                    self.assertIn("max-width: 100%", cut, "the picture keeps its own style")
                if prop == "bold" and block_id == "block_heading_1":
                    self.assertIn("margin: 0", cut, "other style declarations stay")

    def test_existing_style_is_kept_and_toggles_off_write_normal(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        first = world.handle(fx.style_command(block_id="block_heading_1", prop="bold", value=True))
        self.assertEqual("done", first["state"], first["message"])
        html = world.host.fetch_file("client-a", "run-a", first["details"]["html_file"]).decode("utf-8")
        cut = html[blocks.locate(html, "block_heading_1")["start"]:blocks.locate(html, "block_heading_1")["open_end"]]
        self.assertIn('style="margin: 0; font-weight: 700"', cut)

        world2 = fx.World(self)
        fx.add_revision(world2, fx.PAGE, revision=1)
        off = world2.handle(fx.style_command(block_id="block_text_1", prop="italic", value=False))
        again = world2.handle(fx.style_command(revision=2, block_id="block_text_1", prop="underline", value=False,
                                               command_id="command-2", request_key="request-2"))
        self.assertEqual("done", off["state"], off["message"])
        self.assertEqual((3, 2), (again["details"]["revision"], again["details"]["undo_point"]))
        html2 = world2.host.fetch_file("client-a", "run-a", again["details"]["html_file"]).decode("utf-8")
        cut2 = html2[blocks.locate(html2, "block_text_1")["start"]:blocks.locate(html2, "block_text_1")["open_end"]]
        self.assertIn("font-style: normal", cut2)
        self.assertIn("text-decoration-line: none", cut2)

    def test_show_removes_the_hiding_and_a_section_can_be_shown_or_hidden(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        shown = world.handle(fx.style_command(block_id="block_picture_3", prop="visible", value=True))
        self.assertEqual("done", shown["state"], shown["message"])
        html = world.host.fetch_file("client-a", "run-a", shown["details"]["html_file"]).decode("utf-8")
        opening = html[blocks.locate(html, "block_picture_3")["start"]:blocks.locate(html, "block_picture_3")["open_end"]]
        attrs = blocks.attrs_of(opening)
        self.assertNotIn("hidden", attrs)
        self.assertNotIn("style", attrs)
        self.assertEqual("Hidden picture", attrs["alt"])

        world2 = fx.World(self)
        fx.add_revision(world2, fx.PAGE, revision=1)
        hidden = world2.handle(fx.style_command(block_id="block_section_1", prop="visible", value=False))
        self.assertEqual("done", hidden["state"], hidden["message"])
        html2 = world2.host.fetch_file("client-a", "run-a", hidden["details"]["html_file"]).decode("utf-8")
        section_tag = html2[blocks.locate(html2, "block_section_1")["start"]:blocks.locate(html2, "block_section_1")["open_end"]]
        self.assertIn("hidden", blocks.attrs_of(section_tag))
        self.assertIn("display: none", section_tag)

    def test_a_change_carries_the_origin_and_keeps_the_rest_of_the_page(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        result = world.handle(fx.style_command(block_id="block_text_1", prop="alignment", value="right",
                                               origin={"door": "app", "ref": "studio:chat-1"}))
        self.assertEqual("done", result["state"], result["message"])
        card = fx.cards(world)[0]
        self.assertEqual({"door": "app", "ref": "studio:chat-1"}, card["origin"])
        html = world.host.fetch_file("client-a", "run-a", result["details"]["html_file"]).decode("utf-8")
        self.assertEqual(fx.PAGE[:blocks.locate(fx.PAGE, "block_text_1")["start"]],
                         html[:blocks.locate(html, "block_text_1")["start"]])
        self.assertEqual((fx.PAGE.count("<script"), fx.PAGE.count("<style")),
                         (html.count("<script"), html.count("<style")), "no script or style block was added")

    def test_text_size_without_page_tokens_uses_the_step_in_rem(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SIMPLE_PAGE, revision=1)
        result = world.handle(fx.style_command(block_id="block_heading_1", prop="text_size", value="xl"))
        self.assertEqual("done", result["state"], result["message"])
        html = world.host.fetch_file("client-a", "run-a", result["details"]["html_file"]).decode("utf-8")
        self.assertIn("font-size: 1.5rem", html)


class TestA2Refusals(RowCase):
    """F68-A2: a property or value off the list, a colour outside the palette, and any script/style value."""

    def assert_refused(self, world, command, *, contains=None, code="invalid_input"):
        before = snapshot(world)
        result = world.handle(command)
        self.assertEqual("refused", result["state"], result["message"])
        self.assertEqual(code, result["failure_code"])
        self.assertTrue(result["message"].strip())
        self.assertTrue(result["recovery_action"])
        if contains:
            self.assertIn(contains.lower(), result["message"].lower())
        self.assertEqual(before, snapshot(world), "a refusal wrote nothing")
        return result

    def test_property_not_on_the_list_is_refused_with_its_reason(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        for n, prop in enumerate(("background", "margin", "css", "style", "html", "display", "border")):
            self.assert_refused(world, fx.style_command(block_id="block_text_1", prop=prop, value="#112233",
                                                        command_id=f"c-{n}", request_key=f"r-{n}"),
                                contains="not one of the styles")

    def test_values_outside_their_range_or_form_are_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        bad = (
            ("corner", -1, "block_picture_1"), ("corner", 49, "block_picture_1"),
            ("corner", 12.5, "block_picture_1"), ("corner", "12", "block_picture_1"),
            ("corner", True, "block_picture_1"),
            ("opacity", 9, "block_picture_1"), ("opacity", 101, "block_picture_1"),
            ("opacity", 50.5, "block_picture_1"), ("opacity", "50", "block_picture_1"),
            ("fit", "stretch", "block_picture_1"), ("fit", "fill", "block_picture_1"),
            ("text_size", "huge", "block_heading_1"), ("text_size", "3xl", "block_heading_1"),
            ("alignment", "center", "block_heading_1"), ("alignment", "justify", "block_heading_1"),
            ("bold", "yes", "block_text_1"), ("bold", 1, "block_text_1"), ("italic", None, "block_text_1"),
            ("visible", "false", "block_picture_1"),
            ("colour", "112233", "block_text_1"), ("colour", "#12345", "block_text_1"),
            ("colour", "#1234567", "block_text_1"), ("colour", "red", "block_text_1"),
            ("colour", "#gggggg", "block_text_1"), ("colour", "#112233\n", "block_text_1"),
        )
        for n, (prop, value, block_id) in enumerate(bad):
            with self.subTest(prop=prop, value=value):
                self.assert_refused(world, fx.style_command(block_id=block_id, prop=prop, value=value,
                                                            command_id=f"c-{n}", request_key=f"r-{n}"))

    def test_colour_must_be_in_the_page_palette_or_the_brand_stored_colours(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        fx.offer_record(world, [
            {"name": "brand_teal", "value": "#0F766E", "source": "owner", "state": "confirmed"},
            {"name": "brand_plum", "value": "#334455", "source": "owner", "state": "unconfirmed"},
        ])
        before = snapshot(world)
        outside = self.assert_refused(world, fx.style_command(block_id="block_text_1", prop="colour", value="#ABCDEF"),
                                      contains="not in the page's palette")
        self.assertIn("#abcdef", outside["message"])
        self.assertEqual(before, snapshot(world))
        for n, colour in enumerate(("#334455", "#00ff00")):
            self.assert_refused(world, fx.style_command(block_id="block_text_1", prop="colour", value=colour,
                                                        command_id=f"c-{n}", request_key=f"r-{n}"),
                                contains="not in the page's palette")

        page_colour = world.handle(fx.style_command(block_id="block_text_1", prop="colour", value="#FFFDD0"))
        self.assertEqual("done", page_colour["state"], page_colour["message"])
        html = world.host.fetch_file("client-a", "run-a", page_colour["details"]["html_file"]).decode("utf-8")
        self.assertIn("color: var(--sl-color-ground-light)", html)

        brand = world.handle(fx.style_command(revision=2, block_id="block_text_1", prop="colour", value="#0F766E",
                                              command_id="command-2", request_key="request-2"))
        self.assertEqual("done", brand["state"], brand["message"])
        html2 = world.host.fetch_file("client-a", "run-a", brand["details"]["html_file"]).decode("utf-8")
        self.assertIn("color: #0f766e", html2)

        world.host.keep_file("client-a", "run-a", "assets/brand/blackceo-brand.json", json.dumps(
            {"palette": {"gold": "#AA5500"}, "logo_only_colors": {"black": "#010203"}}).encode("utf-8"))
        brand_file = world.handle(fx.style_command(revision=3, block_id="block_text_1", prop="colour", value="#AA5500",
                                                   command_id="command-3", request_key="request-3"))
        self.assertEqual("done", brand_file["state"], brand_file["message"])
        self.assertEqual("#aa5500", brand_file["details"]["value"])

    def test_any_script_or_style_block_in_a_value_is_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        for n, (prop, value, block_id) in enumerate((
                ("link", "<script>alert(1)</script>", "block_button_1"),
                ("link", "https://www.example.com/<style>body{}</style>", "block_button_1"),
                ("colour", "<script>alert(1)</script>", "block_text_1"),
                ("fit", "<style>body{background:url(x)}</style>", "block_picture_1"),
                ("text_size", "<script>", "block_heading_1"),
                ("alignment", "left</style><script>x</script>", "block_heading_1"))):
            with self.subTest(prop=prop, value=value):
                self.assert_refused(world, fx.style_command(block_id=block_id, prop=prop, value=value,
                                                            command_id=f"c-{n}", request_key=f"r-{n}"),
                                    contains="markup")

    def test_a_property_not_for_that_block_kind_is_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        cases = (("corner", 12, "block_heading_1"), ("fit", "fill the box", "block_text_1"),
                 ("opacity", 50, "block_section_1"), ("bold", True, "block_picture_1"),
                 ("colour", "#112233", "block_form_1"), ("link", "https://www.example.com/class", "block_form_1"))
        for n, (prop, value, block_id) in enumerate(cases):
            with self.subTest(prop=prop, block_id=block_id):
                self.assert_refused(world, fx.style_command(block_id=block_id, prop=prop, value=value,
                                                            command_id=f"c-{n}", request_key=f"r-{n}"),
                                    contains="can only be set")

    def test_unknown_block_wrong_target_and_unknown_action_are_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        self.assert_refused(world, fx.style_command(block_id="block_ghost_1"), contains="no block")
        wrong_target = fx.style_command(block_id="block_text_1")
        wrong_target["target"] = {"kind": "page", "id": "run-a:solo:B"}
        self.assert_refused(world, wrong_target, contains="target")
        wrong_page = fx.style_command(page="run-b:solo:A", block_id="block_text_1")
        self.assert_refused(world, wrong_page)
        unsupported = fx.make_command("page.unknown_style", {"page": "run-a:solo:A"})
        self.assert_refused(world, unsupported, code="unsupported")

    def test_a_stale_revision_is_refused_with_the_current_one_and_nothing_written(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        first = world.handle(fx.style_command(block_id="block_text_1", prop="bold", value=True))
        self.assertEqual("done", first["state"], first["message"])
        before = snapshot(world)
        for n, (wanted, expected) in enumerate(((1, 1), (2, 1), (3, 0))):
            result = world.handle(fx.style_command(revision=wanted, expected_revision=expected, block_id="block_text_1",
                                                   prop="italic", value=True, command_id=f"c-{n}", request_key=f"r-{n}"))
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                             (result["state"], result["failure_code"], result["retry"]))
            self.assertEqual(2, result["observed_version"])
            self.assertTrue(result["recovery_action"])
        self.assertEqual(before, snapshot(world))
        retry = world.handle(fx.style_command(revision=2, expected_revision=2, block_id="block_text_1", prop="italic",
                                              value=True, command_id="c-ok", request_key="r-ok"))
        self.assertEqual("done", retry["state"], retry["message"])
        self.assertEqual(3, retry["details"]["revision"])

    def test_a_page_check_that_fails_keeps_the_revision_marked_needs_the_look(self):
        lines = ["contrast: p in section hero: 2.4 to 1, needs 4.5 to 1 (phone)"]
        world = fx.World(self, passed=False, failing_lines=lines)
        fx.add_revision(world, fx.PAGE, revision=1)
        result = world.handle(fx.style_command(block_id="block_text_1", prop="colour", value="#B45309"))
        self.assertEqual("done", result["state"], result["message"])
        self.assertTrue(result["details"]["needs_look"])
        stored = self.revision(world, revision=2)["body"]
        self.assertEqual((True, None), (stored["needs_look"], stored["look_receipt"]))
        card = fx.cards(world)[0]
        self.assertEqual("blocked", card["state"])
        self.assertTrue(any(line in " ".join(card["content"]["lines"]) for line in lines))
        self.assertIn("needs the look", result["message"])
        self.assertIs(False, world.skill.checked[0]["inputs"]["with_look"])

    def test_a_revision_already_needing_the_look_is_not_cleared_by_a_style_change(self):
        world = fx.World(self, passed=True)
        fx.add_revision(world, fx.PAGE, revision=1, needs_look=True, look_receipt=None)
        result = world.handle(fx.style_command(block_id="block_text_1", prop="bold", value=True))
        self.assertEqual("done", result["state"], result["message"])
        self.assertTrue(result["details"]["needs_look"])
        self.assertEqual("blocked", fx.cards(world)[0]["state"])


class TestA3Links(RowCase):
    """F68-A3: a link target must be a page of this campaign, a stored booking or checkout address, or pass F21."""

    PAGES = (fx.dest_page("main", "https://www.example.com/class"),
             fx.dest_page("solo", "https://www.example.com/solo", tag="solo"))

    def link(self, value, *, pages=None, target=None, offer=None, block_id="block_button_1"):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        if pages is not None:
            fx.destination_record(world, pages, target=target)
        if offer is not None:
            fx.offer_record(world, offer)
        result = world.handle(fx.style_command(block_id=block_id, prop="link", value=value))
        return world, result

    def test_accepted_link_targets_become_the_href(self):
        cases = (
            ("https://www.example.com/solo", self.PAGES, None, None, "https://www.example.com/solo"),
            ("run-a:solo:A", self.PAGES, None, None, "https://www.example.com/solo"),
            ("solo", self.PAGES, None, None, "https://www.example.com/solo"),
            ("https://book.example.com/call", self.PAGES, {"kind": "booking", "ref": "https://book.example.com/call"},
             None, "https://book.example.com/call"),
            ("https://checkout.example.com/order", self.PAGES, None,
             [{"name": "checkout_url", "value": "https://checkout.example.com/order", "source": "owner",
               "state": "confirmed"}], "https://checkout.example.com/order"),
            ("https://www.example.org/class?x=1", None, None, None, "https://www.example.org/class?x=1"),
        )
        for value, pages, target, offer, expected in cases:
            with self.subTest(value=value):
                world, result = self.link(value, pages=pages, target=target, offer=offer)
                html, new = self.assert_one_change(world, result, fx.PAGE, "block_button_1")
                self.assertIn(f'href="{expected}"', html[new["start"]:new["open_end"]])
                self.assertEqual(expected, result["details"]["value"])

    def test_link_on_words_wraps_them_and_a_second_link_updates_the_same_anchor(self):
        world, first = self.link("https://www.example.org/class", block_id="block_text_1")
        self.assertEqual("done", first["state"], first["message"])
        html = world.host.fetch_file("client-a", "run-a", first["details"]["html_file"]).decode("utf-8")
        self.assertIn('<p class="lede"><a href="https://www.example.org/class">Bring your notes', html)
        second = world.handle(fx.style_command(revision=2, block_id="block_text_1", prop="link",
                                               value="https://www.example.org/other", command_id="command-2",
                                               request_key="request-2"))
        self.assertEqual("done", second["state"], second["message"])
        html2 = world.host.fetch_file("client-a", "run-a", second["details"]["html_file"]).decode("utf-8")
        self.assertIn('<p class="lede"><a href="https://www.example.org/other">Bring your notes', html2)
        self.assertNotIn("<a href=\"https://www.example.org/class\">", html2)

    def test_every_other_link_target_is_refused_and_nothing_is_written(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        fx.destination_record(world, self.PAGES)
        before = snapshot(world)
        bad = ("http://www.example.com/solo", "javascript:alert(1)", "//evil.example/x",
               "https://user@evil.example/x", "https://evil.example/a b", "/relative/path",
               "mailto:hello@example.com", "data:text/html,hello", "run-b:main:A", "run-a:ghost:A",
               "https://www.example.com/a\n", "https://www.example.com/a@b", "https://", "ftp://example.com/x")
        for n, value in enumerate(bad):
            with self.subTest(value=value):
                result = world.handle(fx.style_command(block_id="block_button_1", prop="link", value=value,
                                                       command_id=f"c-{n}", request_key=f"r-{n}"))
                self.assertEqual("refused", result["state"], (value, result["message"]))
                self.assertEqual("invalid_input", result["failure_code"])
                self.assertTrue(result["message"].strip())
                self.assertTrue(result["recovery_action"])
        self.assertEqual(before, snapshot(world))

    def test_a_page_of_this_campaign_without_a_stored_address_is_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        fx.destination_record(world, (fx.dest_page("creators", None),))
        before = snapshot(world)
        result = world.handle(fx.style_command(block_id="block_button_1", prop="link", value="creators"))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("no stored address", result["message"])
        self.assertEqual(before, snapshot(world))


class TestA4SwapPicture(RowCase):
    """F68-A4: a swapped picture comes only from F14's media library and keeps its box and alt text."""

    def test_swap_picture_changes_only_the_source_and_keeps_box_and_description(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        fx.media_record(world, media_id="media-2", address="https://media.example.com/new.png")
        result = world.handle(fx.swap_command(block_id="block_picture_1", media_ref="media-2"))
        html, new = self.assert_one_change(world, result, fx.PAGE, "block_picture_1",
                                           lines=["Swapped the picture in block_picture_1 for media-2"])
        opening = html[new["start"]:new["open_end"]]
        attrs = blocks.attrs_of(opening)
        self.assertEqual("https://media.example.com/new.png", attrs["src"])
        self.assertEqual("A writer outlining a book", attrs["alt"])
        self.assertEqual(("800", "600"), (attrs["width"], attrs["height"]))
        self.assertEqual("max-width: 100%", attrs["style"])
        self.assertNotIn("runs/run-a/solo/old.png", opening)
        self.assertEqual("https://media.example.com/new.png", result["details"]["picture"]["address"])
        self.assertEqual("media-2", result["details"]["picture"]["media_id"])

    def test_a_record_id_or_file_id_may_name_the_library_item_and_srcset_is_dropped(self):
        html = fx.PAGE.replace('src="runs/run-a/solo/second.png"',
                               'src="runs/run-a/solo/second.png" srcset="runs/run-a/solo/second.png 1x"')
        world = fx.World(self)
        fx.add_revision(world, html, revision=1)
        fx.media_record(world, media_id="media-7", address="https://media.example.com/seven.png",
                        record_id="media-upload-seven")
        result = world.handle(fx.swap_command(block_id="block_picture_2", media_ref="media-upload-seven"))
        self.assertEqual("done", result["state"], result["message"])
        new_html = world.host.fetch_file("client-a", "run-a", result["details"]["html_file"]).decode("utf-8")
        opening = new_html[blocks.locate(new_html, "block_picture_2")["start"]:blocks.locate(new_html, "block_picture_2")["open_end"]]
        attrs = blocks.attrs_of(opening)
        self.assertEqual("https://media.example.com/seven.png", attrs["src"])
        self.assertNotIn("srcset", attrs)
        self.assertEqual(("Second picture", "400", "300"), (attrs["alt"], attrs["width"], attrs["height"]))

    def test_a_missing_or_unusable_library_item_refuses_and_writes_nothing(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        fx.media_record(world, media_id="media-unverified", address="https://media.example.com/u.png", state="unverified")
        fx.media_record(world, media_id="media-badlink", address="http://media.example.com/plain.png")
        fx.media_record(world, client_id="client-b", media_id="media-other", address="https://media.example.com/o.png")
        before = snapshot(world)
        cases = (("media-ghost", "missing_prerequisite", "no picture"),
                 ("media-unverified", "check_failed", "not a complete"),
                 ("media-badlink", "check_failed", "not a complete"),
                 ("media-other", "missing_prerequisite", "no picture"))
        for n, (media_ref, code, text) in enumerate(cases):
            with self.subTest(media_ref=media_ref):
                result = world.handle(fx.swap_command(media_ref=media_ref, command_id=f"c-{n}", request_key=f"r-{n}"))
                self.assertEqual("refused", result["state"], result["message"])
                self.assertEqual(code, result["failure_code"])
                self.assertIn(text, result["message"])
                self.assertTrue(result["recovery_action"])
        self.assertEqual(before, snapshot(world))

    def test_swap_on_a_non_picture_or_bad_media_ref_is_refused(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        fx.media_record(world, media_id="media-2", address="https://media.example.com/new.png")
        before = snapshot(world)
        for n, (block_id, media_ref) in enumerate((("block_heading_1", "media-2"), ("block_picture_1", "bad ref"),
                                                   ("block_picture_1", "<script>alert(1)</script>"),
                                                   ("block_ghost_1", "media-2"))):
            result = world.handle(fx.swap_command(block_id=block_id, media_ref=media_ref, command_id=f"c-{n}",
                                                  request_key=f"r-{n}"))
            self.assertEqual("refused", result["state"], (block_id, media_ref))
            self.assertEqual("invalid_input", result["failure_code"])
            self.assertTrue(result["message"].strip())
        self.assertEqual(before, snapshot(world))


class TestRegistration(unittest.TestCase):
    """F66's registry takes the two commands as needing no model and checks their structural shape."""

    def test_register_and_submit_through_the_dispatcher(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.clock)
        styler = PageStyler(world.store, world.host, world.clock, skill71=world.skill)
        styler.register(dispatcher)
        self.assertIn("page.set_style", dispatcher.no_model_commands())
        self.assertIn("page.swap_picture", dispatcher.no_model_commands())
        result = dispatcher.submit(fx.style_command(block_id="block_text_1", prop="bold", value=True))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(2, result["observed_version"])
        self.assertEqual(result, world.store.result_of("client-a", "request-1"))
        self.assertEqual({"page.set_style", "page.swap_picture"}, set(INPUT_SCHEMAS))
        self.assertEqual(12, len(STYLE_PROPERTIES))
        self.assertEqual("style", styler.module)

    def test_a_structural_break_is_a_refused_contract_error_from_the_dispatcher(self):
        world = fx.World(self)
        fx.add_revision(world, fx.PAGE, revision=1)
        dispatcher = stand_ins.DispatcherStandIn(world.store, now=world.clock)
        PageStyler(world.store, world.host, world.clock, skill71=world.skill).register(dispatcher)
        broken = fx.style_command(block_id="block_text_1", prop="bold", value=True)
        del broken["inputs"]["value"]
        with self.assertRaises(records.ContractError):
            dispatcher.submit(broken)


if __name__ == "__main__":
    unittest.main()
