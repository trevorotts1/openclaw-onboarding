"""F67-A2, F67-A3, F67-A4: move, copy, hide, show and delete; stale refusals; plain refusals."""
import copy
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.studio.blocks import document  # noqa: E402

PAGE = "run-a:solo:A"


def blocks_of(html, revision=1):
    return document.block_map(html, PAGE, revision)["blocks"]


def block(html, block_id, revision=1):
    return next(item for item in blocks_of(html, revision) if item["block_id"] == block_id)


def sections(html, revision=1):
    return [item for item in blocks_of(html, revision) if item["kind"] == "section"]


def ids_in(html):
    return re.findall(r'(?:^|\s)id="([^"]*)"', html)


class ChangeCase(unittest.TestCase):
    def seed(self, html=fx.SECTION_PAGE):
        world = fx.World(self)
        fx.add_revision(world, html)
        return world

    def counters(self, world):
        return (len(fx.cards(world)), len(world.store.find("client-a", "release")), len(world.skill.checked))

    def assert_applied(self, world, answer, before, *, line=None, origin=None):
        """One new revision, its undo point, one card, one release, one page.check through F22."""
        old_revision, old_record, before_counters = before
        self.assertEqual("done", answer["state"], answer["message"])
        details = answer["details"]
        new_revision = old_revision + 1
        old_file = old_record["body"]["html_file"]
        self.assertEqual((new_revision, old_revision, False),
                         (details["revision"], details["undo_point"], details["needs_look"]))
        self.assertTrue(details["html_file"].endswith(f"/solo/A/r{new_revision}.html"), details["html_file"])
        self.assertEqual(details["html_file"], answer["evidence"])
        stored = fx.revision(world, revision=new_revision)
        self.assertEqual((new_revision, old_revision, details["html_file"], False),
                         (stored["revision"], stored["body"]["undo_point"], stored["body"]["html_file"],
                          stored["body"]["needs_look"]))
        self.assertEqual(old_record, fx.revision(world, revision=old_revision), "the earlier revision is unchanged")
        page, code = (world.host.fetch_file("client-a", "run-a", stored["body"][name]).decode("utf-8")
                      for name in ("html_file", "paste_ready_file"))
        self.assertEqual(fx.page_code(page), code, "the code Skill 6 installs carries the change")

        cards = fx.cards(world)
        self.assertEqual(before_counters[0] + 1, len(cards), "one card")
        card = cards[-1]
        self.assertEqual(("page", PAGE, new_revision, details["html_file"], "draft"),
                         (card["card_kind"], card["record"]["id"], card["record"]["revision"],
                          card["html_file"], card["state"]))
        self.assertTrue(card["content"]["lines"])
        if line is not None:
            self.assertIn(line, " ".join(card["content"]["lines"]))
        if origin is not None:
            self.assertEqual(origin, card["origin"])
        else:
            self.assertNotIn("origin", card)

        releases = world.store.find("client-a", "release")
        self.assertEqual(before_counters[1] + 1, len(releases), "one release")
        release = releases[-1]
        self.assertEqual(("applied", old_revision, new_revision, old_file, details["html_file"]),
                         (release["state"], release["expected_version"], release["observed_version"],
                          release["before"]["page"], release["after"]["page"]))

        self.assertEqual(before_counters[2] + 1, len(world.skill.checked), "one page.check")
        checked = world.skill.checked[-1]
        self.assertEqual(("page.check", PAGE, new_revision, False, False, "solo", "A"),
                         (checked["action"], checked["target"]["id"], checked["inputs"]["revision"],
                          checked["inputs"]["with_look"], checked["inputs"]["look_only"],
                          checked["inputs"]["page_key"], checked["inputs"]["version"]))
        self.assertEqual(new_revision, checked["expected_revision"])
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")
        self.assertEqual("skill71", world.skill.module)

    def before(self, world):
        record = fx.revision(world)
        return record["revision"], copy.deepcopy(record), self.counters(world)


class TestMove(ChangeCase):
    def test_a_page_whose_installed_code_is_another_page_is_refused_and_nothing_is_written(self):
        world = self.seed()
        world.host.keep_file("client-a", "run-a", "solo/A/r1-paste.html", b"<section>Another page</section>")
        answer = world.handle(fx.change_command("page.move_section_up", sections(fx.SECTION_PAGE)[1]["block_id"]))
        self.assertEqual(("refused", 1), (answer["state"], fx.revision(world)["revision"]))

    def test_move_up_then_down_swaps_only_the_swapped_sections_and_returns_exact_bytes(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        hero, story = sections(html)[0], sections(html)[1]
        before = self.before(world)
        answer = world.handle(fx.change_command("page.move_section_up", story["block_id"], origin={"door": "chat"}))
        self.assert_applied(world, answer, before, line="Moved section story up.", origin={"door": "chat"})
        new_html = world.host.fetch_file("client-a", "run-a", answer["details"]["html_file"]).decode("utf-8")
        expected = (html[:hero["start"]] + html[story["start"]:story["end"]] + html[hero["end"]:story["start"]]
                    + html[hero["start"]:hero["end"]] + html[story["end"]:])
        self.assertEqual(expected, new_html)
        self.assertEqual(html[:hero["start"]], new_html[:hero["start"]])
        self.assertEqual(html[story["end"]:], new_html[story["end"]:])
        self.assertEqual("Moved section story up.", answer["details"]["description"])
        release = world.store.find("client-a", "release")[-1]
        self.assertEqual("story", release["before"]["component"])

        # Now move the same section down again: the original bytes come back exactly.
        current_sections = sections(new_html, 2)
        story_now = current_sections[0]
        before = self.before(world)
        back = world.handle(fx.change_command("page.move_section_down", story_now["block_id"], revision=2,
                                              command_id="command-2", request_key="request-2"))
        self.assert_applied(world, back, before, line="Moved section story down.")
        self.assertEqual(html.encode("utf-8"), world.host.fetch_file("client-a", "run-a", back["details"]["html_file"]))
        self.assertEqual(1, fx.revision(world, revision=2)["body"]["undo_point"])
        self.assertEqual(2, fx.revision(world, revision=3)["body"]["undo_point"])
        self.assertEqual(3, fx.revision(world)["revision"])


class TestCopy(ChangeCase):
    def test_copy_inserts_a_copy_straight_after_the_section_with_fresh_ids(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        hero = sections(html)[0]
        before = self.before(world)
        answer = world.handle(fx.change_command("page.copy_section", hero["block_id"], expected_revision=1))
        self.assert_applied(world, answer, before, line="Copied section hero.")
        new_html = world.host.fetch_file("client-a", "run-a", answer["details"]["html_file"]).decode("utf-8")
        inserted = len(new_html) - len(html)
        self.assertEqual(html[:hero["end"]], new_html[:hero["end"]])
        self.assertEqual(html[hero["end"]:], new_html[hero["end"] + inserted:])
        copied = new_html[hero["end"]:hero["end"] + inserted]
        self.assertTrue(copied.startswith("<section "), copied[:20])
        self.assertTrue(copied.endswith("</section>"), copied[-20:])
        for fresh in ('id="hero-2"', 'id="hero-title-2"', 'id="hero-pic-2"'):
            self.assertIn(fresh, copied)
            self.assertNotIn(fresh, html)
        self.assertIn('id="hero"', html[:hero["end"]])
        self.assertEqual(len(ids_in(new_html)), len(set(ids_in(new_html))), "every id in the page is unique")
        new_sections = sections(new_html, 2)
        self.assertEqual(4, len(new_sections))
        self.assertEqual(hero["start"], new_sections[0]["start"])
        self.assertEqual(hero["end"], new_sections[1]["start"])
        self.assertIn("Copied section hero.", answer["details"]["description"])

    def test_copy_of_a_form_makes_its_label_field_and_button_references_unique(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        close = sections(html)[2]
        before = self.before(world)
        answer = world.handle(fx.change_command("page.copy_section", close["block_id"]))
        self.assert_applied(world, answer, before, line="Copied section close.")
        new_html = world.host.fetch_file("client-a", "run-a", answer["details"]["html_file"]).decode("utf-8")
        self.assertEqual(1, new_html.count('id="signup"'))
        self.assertEqual(1, new_html.count('id="signup-2"'))
        self.assertEqual(1, new_html.count('id="email"'))
        self.assertEqual(1, new_html.count('id="email-2"'))
        self.assertEqual(1, new_html.count('for="email"'))
        self.assertEqual(1, new_html.count('for="email-2"'))
        self.assertEqual(len(ids_in(new_html)), len(set(ids_in(new_html))))
        self.assertEqual(2, sum(item["kind"] == "form" for item in blocks_of(new_html, 2)))


class TestHideShow(ChangeCase):
    def test_hide_and_show_a_section_change_only_its_opening_tag_and_round_trip(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        story = sections(html)[1]
        before = self.before(world)
        answer = world.handle(fx.change_command("page.hide_section", story["block_id"]))
        self.assert_applied(world, answer, before, line="Hid section story.")
        hidden_html = world.host.fetch_file("client-a", "run-a", answer["details"]["html_file"]).decode("utf-8")
        updated = block(hidden_html, story["block_id"], 2)
        self.assertEqual(html[:story["start"]], hidden_html[:updated["start"]])
        self.assertEqual(html[story["end"]:], hidden_html[updated["end"]:])
        self.assertTrue(hidden_html[updated["start"]:updated["end"]].startswith('<section hidden data-section="story"'))
        self.assertEqual(html[story["start"]:story["end"]].replace("<section ", "<section hidden ", 1),
                         hidden_html[updated["start"]:updated["end"]])

        before = self.before(world)
        shown = world.handle(fx.change_command("page.show_section", story["block_id"], revision=2,
                                               command_id="command-2", request_key="request-2"))
        self.assert_applied(world, shown, before, line="Showed section story.")
        self.assertEqual(html.encode("utf-8"), world.host.fetch_file("client-a", "run-a", shown["details"]["html_file"]))

    def test_hide_and_show_a_picture_change_only_the_picture_tag_and_round_trip(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        picture = next(item for item in blocks_of(html) if item["kind"] == "picture")
        before = self.before(world)
        answer = world.handle(fx.change_command("page.hide_section", picture["block_id"]))
        self.assert_applied(world, answer, before, line=f"Hid picture {picture['block_id']}.")
        hidden_html = world.host.fetch_file("client-a", "run-a", answer["details"]["html_file"]).decode("utf-8")
        updated = block(hidden_html, picture["block_id"], 2)
        self.assertEqual(html[:picture["start"]], hidden_html[:updated["start"]])
        self.assertEqual(html[picture["end"]:], hidden_html[updated["end"]:])
        self.assertEqual(html[picture["start"]:picture["end"]].replace("<img ", "<img hidden ", 1),
                         hidden_html[updated["start"]:updated["end"]])

        before = self.before(world)
        shown = world.handle(fx.change_command("page.show_section", picture["block_id"], revision=2,
                                               command_id="command-2", request_key="request-2"))
        self.assert_applied(world, shown, before, line=f"Showed picture {picture['block_id']}.")
        self.assertEqual(html.encode("utf-8"), world.host.fetch_file("client-a", "run-a", shown["details"]["html_file"]))

    def test_hiding_a_hidden_block_or_showing_a_shown_one_is_refused_and_writes_nothing(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        story = sections(html)[1]
        hidden = world.handle(fx.change_command("page.hide_section", story["block_id"]))
        self.assertEqual("done", hidden["state"])
        hidden_html = world.host.fetch_file("client-a", "run-a", hidden["details"]["html_file"]).decode("utf-8")
        before = self.before(world)
        again = world.handle(fx.change_command("page.hide_section", story["block_id"], revision=2,
                                               command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "invalid_input"), (again["state"], again["failure_code"]))
        self.assertIn("already hidden", again["message"])
        shown = world.handle(fx.change_command("page.show_section", sections(hidden_html, 2)[0]["block_id"],
                                               revision=2, command_id="command-3", request_key="request-3"))
        self.assertEqual("refused", shown["state"])
        self.assertIn("already shown", shown["message"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(2, fx.revision(world)["revision"])
        self.assertEqual(hidden["details"]["html_file"], fx.revision(world)["body"]["html_file"])
        self.assertEqual(hidden_html, world.host.fetch_file("client-a", "run-a",
                                                           fx.revision(world)["body"]["html_file"]).decode("utf-8"))


class TestDeleteAndRefusals(ChangeCase):
    def test_a_plain_link_is_not_a_way_forward(self):
        html = ("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Plain links</title></head>
<body><main>
<section data-section="hero" id="hero">
  <h1>Start today</h1>
  <a class="btn" href="https://pay.example.com/x">Buy</a>
</section>
<section data-section="footer" id="footer">
  <p>Footer words.</p>
  <a href="/privacy">Privacy</a>
</section>
</main></body></html>
""")
        world = self.seed(html)
        before = self.before(world)
        refused = world.handle(fx.change_command("page.delete_section", "block_section_1"))
        self.assertEqual(("refused", "invalid_input"), (refused["state"], refused["failure_code"]))
        self.assertIn("only way forward", refused["message"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(1, fx.revision(world)["revision"])

        before = self.before(world)
        done = world.handle(fx.change_command("page.delete_section", "block_section_2", command_id="command-2",
                                              request_key="request-2"))
        self.assert_applied(world, done, before, line="Deleted section footer.")
        new_html = world.host.fetch_file("client-a", "run-a", done["details"]["html_file"]).decode("utf-8")
        self.assertNotIn("Privacy", new_html)
        self.assertIn("pay.example.com/x", new_html)

    def test_the_last_link_off_the_page_is_kept_when_only_a_plain_link_or_an_in_page_jump_is_left(self):
        def page(first, second, third="<p>Words.</p>"):
            return (f'<!doctype html><html><body><main><section id="first">{first}</section>'
                    f'<section id="second">{second}</section><section id="third">{third}</section></main></body></html>')

        pay, plain = '<a class="sl-cta" href="https://pay.example.com/x">Buy</a>', '<a href="https://pay.example.com/x">Buy</a>'
        for name, html, refused in (
                ("the only link is a plain one", page(plain, "<p>Words.</p>"), True),
                ("a plain jump in the page is no next step", page(plain, '<a href="#third">See more</a>'), True),
                ("the button left over jumps to the deleted section", page(pay, '<a class="sl-cta" href="#first">Order</a>'), True),
                ("the button left over only jumps inside the page", page(pay, '<a class="sl-cta" href="#third">More</a>'), True),
                ("the deleted section is where the only button jumps", page("<p>Order here.</p>", '<a class="sl-cta" href="#first">Order</a>'), True),
                ("another plain link leaves the page", page(plain, plain), False),
                ("another button leaves the page", page(pay, pay), False),
                ("a jump goes and the pay button stays", page('<a class="sl-cta" href="#third">More</a>', pay), False),
                ("a jump to a section that stays is still there", page('<a class="sl-cta" href="#third">A</a>', '<a class="sl-cta" href="#third">B</a>'), False)):
            with self.subTest(name):
                if refused:
                    with self.assertRaisesRegex(Refusal, "only way forward"):
                        document.delete_section(html, "block_section_1")
                else:
                    self.assertNotIn('id="first"', document.delete_section(html, "block_section_1")["html"])

    def test_delete_removes_a_plain_section_and_writes_one_revision_one_card(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        story = sections(html)[1]
        before = self.before(world)
        answer = world.handle(fx.change_command("page.delete_section", story["block_id"]))
        self.assert_applied(world, answer, before, line="Deleted section story.")
        new_html = world.host.fetch_file("client-a", "run-a", answer["details"]["html_file"]).decode("utf-8")
        self.assertEqual(html[:story["start"]] + html[story["end"]:], new_html)
        self.assertEqual(2, len(sections(new_html, 2)))

    def test_deleting_the_only_form_or_only_way_forward_is_refused_plainly_and_writes_nothing(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        hero, story, close = sections(html)
        before = self.before(world)
        only_forward = world.handle(fx.change_command("page.delete_section", hero["block_id"]))
        self.assertEqual(("refused", "invalid_input"), (only_forward["state"], only_forward["failure_code"]))
        self.assertIn("only way forward", only_forward["message"])
        self.assertIn("next step", only_forward["message"])
        only_form = world.handle(fx.change_command("page.delete_section", close["block_id"], command_id="command-2",
                                                   request_key="request-2"))
        self.assertEqual(("refused", "invalid_input"), (only_form["state"], only_form["failure_code"]))
        self.assertIn("only form", only_form["message"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(1, fx.revision(world)["revision"])
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))

        # Still refused once the plain middle section is gone and the remaining sections shift their block ids.
        deleted = world.handle(fx.change_command("page.delete_section", story["block_id"], command_id="command-3",
                                                 request_key="request-3"))
        self.assertEqual("done", deleted["state"], deleted["message"])
        new_html = world.host.fetch_file("client-a", "run-a", deleted["details"]["html_file"]).decode("utf-8")
        before = self.before(world)
        for block_id, words in ((sections(new_html, 2)[0]["block_id"], "only way forward"),
                                (sections(new_html, 2)[1]["block_id"], "only form")):
            refused = world.handle(fx.change_command("page.delete_section", block_id, revision=2,
                                                     command_id=f"cmd-{block_id}", request_key=f"req-{block_id}"))
            self.assertEqual("refused", refused["state"], block_id)
            self.assertIn(words, refused["message"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(2, fx.revision(world)["revision"])

    def test_moving_the_first_up_or_the_last_down_is_refused_plainly_and_writes_nothing(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        first, middle, last = sections(html)
        before = self.before(world)
        up = world.handle(fx.change_command("page.move_section_up", first["block_id"]))
        self.assertEqual(("refused", "invalid_input"), (up["state"], up["failure_code"]))
        self.assertIn("first section", up["message"])
        self.assertIn("up", up["message"])
        down = world.handle(fx.change_command("page.move_section_down", last["block_id"], command_id="command-2",
                                              request_key="request-2"))
        self.assertEqual(("refused", "invalid_input"), (down["state"], down["failure_code"]))
        self.assertIn("last section", down["message"])
        self.assertIn("down", down["message"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(1, fx.revision(world)["revision"])
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))

    def test_a_non_section_block_or_unknown_block_is_refused_for_each_operation(self):
        world = self.seed()
        before = self.before(world)
        for action in ("page.move_section_up", "page.move_section_down", "page.copy_section", "page.delete_section"):
            refused = world.handle(fx.change_command(action, "block_heading_1"))
            self.assertEqual("refused", refused["state"], action)
            self.assertIn("top-level section", refused["message"])
            missing = world.handle(fx.change_command(action, "block_section_9", command_id=f"c-{action}", request_key=f"r-{action}"))
            self.assertEqual("refused", missing["state"], action)
            self.assertIn("no block", missing["message"])
        for action in ("page.hide_section", "page.show_section"):
            refused = world.handle(fx.change_command(action, "block_heading_1"))
            self.assertEqual("refused", refused["state"], action)
            self.assertIn("section or a picture", refused["message"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(1, fx.revision(world)["revision"])
        self.assertEqual([], fx.cards(world))


class TestStale(ChangeCase):
    def test_commands_against_an_older_revision_are_refused_with_the_current_revision_and_write_nothing(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        story = sections(html)[1]
        moved = world.handle(fx.change_command("page.move_section_down", story["block_id"]))
        self.assertEqual("done", moved["state"], moved["message"])
        self.assertEqual(2, fx.revision(world)["revision"])
        before = self.before(world)
        old_file = world.host.fetch_file("client-a", "run-a", fx.revision(world, revision=1)["body"]["html_file"])
        new_file = world.host.fetch_file("client-a", "run-a", fx.revision(world, revision=2)["body"]["html_file"])

        stale = [
            fx.change_command("page.copy_section", "block_section_2", revision=1, expected_revision=1),
            fx.change_command("page.copy_section", "block_section_2", revision=1, expected_revision=2,
                              command_id="command-c2", request_key="request-c2"),
            fx.change_command("page.hide_section", "block_section_2", revision=2, expected_revision=1,
                              command_id="command-c3", request_key="request-c3"),
            fx.change_command("page.delete_section", "block_section_2", revision=3, expected_revision=3,
                              command_id="command-c4", request_key="request-c4"),
            fx.block_map_command(revision=1, expected_revision=1, command_id="command-c5", request_key="request-c5"),
        ]
        for command in stale:
            answer = world.handle(command)
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                             (answer["state"], answer["failure_code"], answer["retry"]), command["action"])
            self.assertEqual(2, answer["observed_version"], command["action"])
            self.assertTrue(answer["recovery_action"])
        self.assertEqual(2, world.handle(fx.block_map_command(revision=1, expected_revision=1,
                                                              command_id="command-c6", request_key="request-c6"))["observed_version"])
        self.assertEqual(2, fx.revision(world)["revision"])
        self.assertEqual(before[2], self.counters(world))
        self.assertEqual(old_file, world.host.fetch_file("client-a", "run-a", fx.revision(world, revision=1)["body"]["html_file"]))
        self.assertEqual(new_file, world.host.fetch_file("client-a", "run-a", fx.revision(world, revision=2)["body"]["html_file"]))
        self.assertIsNone(fx.revision(world, revision=3))


class TestHistoryNotes(ChangeCase):
    def test_each_section_change_stores_the_maker_and_one_line_note(self):
        world = self.seed()
        html = fx.SECTION_PAGE
        story = sections(html)[1]
        moved = world.handle(fx.change_command("page.move_section_up", story["block_id"],
                                               principal={"kind": "agent", "id": "agent-1"}))
        self.assertEqual("done", moved["state"], moved["message"])
        note = world.store.get("client-a", "page_history", "run-a:solo:A:r2")
        self.assertIsNotNone(note)
        self.assertEqual(("agent", "Moved section story up.", "change", 2, "solo", "A"),
                         (note["body"]["by"], note["body"]["description"], note["body"]["change_kind"],
                          note["body"]["revision"], note["body"]["page_key"], note["body"]["version"]))
        moved_html = world.host.fetch_file("client-a", "run-a", moved["details"]["html_file"]).decode("utf-8")
        story_now = sections(moved_html, 2)[0]
        down = world.handle(fx.change_command("page.move_section_down", story_now["block_id"], revision=2,
                                              origin={"door": "app", "ref": "studio:chat-1"},
                                              command_id="command-2", request_key="request-2"))
        self.assertEqual("done", down["state"], down["message"])
        note2 = world.store.get("client-a", "page_history", "run-a:solo:A:r3")
        self.assertIsNotNone(note2)
        self.assertEqual(("owner_app", "Moved section story down."),
                         (note2["body"]["by"], note2["body"]["description"]))


class TestDesignSystem2(ChangeCase):
    def test_move_copy_and_hide_keep_the_section_library_markup_and_run_measured_checks(self):
        world = self.seed(fx.DESIGN_SYSTEM_PAGE)
        html = fx.DESIGN_SYSTEM_PAGE
        hero, close = sections(html)
        before = self.before(world)
        moved = world.handle(fx.change_command("page.move_section_up", close["block_id"]))
        self.assert_applied(world, moved, before, line="Moved section 2 up.")
        after_move = world.host.fetch_file("client-a", "run-a", moved["details"]["html_file"]).decode("utf-8")
        self.assertEqual(html[:hero["start"]] + html[close["start"]:close["end"]]
                         + html[hero["end"]:close["start"]] + html[hero["start"]:hero["end"]] + html[close["end"]:],
                         after_move)
        for marker in ('class="sl-opening"', 'data-block="close-footer"', 'data-section="2"', 'data-ground="ground_light"'):
            self.assertIn(marker, after_move)

        before = self.before(world)
        copied = world.handle(fx.change_command("page.copy_section", sections(after_move, 2)[0]["block_id"],
                                                revision=2, command_id="command-2", request_key="request-2"))
        self.assert_applied(world, copied, before, line="Copied section 2.")
        after_copy = world.host.fetch_file("client-a", "run-a", copied["details"]["html_file"]).decode("utf-8")
        self.assertEqual(len(ids_in(after_copy)), len(set(ids_in(after_copy))))
        self.assertIn('id="signup-2"', after_copy)
        self.assertEqual(3, len(sections(after_copy, 3)))
        for marker in ('class="sl-opening"', 'data-block="close-footer"'):
            self.assertIn(marker, after_copy)

        before = self.before(world)
        hidden = world.handle(fx.change_command("page.hide_section", sections(after_copy, 3)[0]["block_id"],
                                                revision=3, command_id="command-3", request_key="request-3"))
        self.assert_applied(world, hidden, before, line="Hid section ")
        after_hide = world.host.fetch_file("client-a", "run-a", hidden["details"]["html_file"]).decode("utf-8")
        first = sections(after_hide, 4)[0]
        opening = after_hide[first["start"]:first["start"] + 120]
        self.assertIn("hidden", opening)
        for marker in ('class="sl-opening"', 'data-block="close-footer"', 'data-section="2"'):
            self.assertIn(marker, opening)
        self.assertEqual(3, len(world.skill.checked))
        for checked in world.skill.checked:
            self.assertEqual((False, False), (checked["inputs"]["with_look"], checked["inputs"]["look_only"]))
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))


if __name__ == "__main__":
    unittest.main()
