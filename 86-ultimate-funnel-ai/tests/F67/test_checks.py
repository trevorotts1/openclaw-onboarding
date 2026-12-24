"""F67-A5: every change runs Skill 71's page checks through F22's adapter; a failing page stays a failed draft."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.studio.blocks import document  # noqa: E402

PAGE = "run-a:solo:A"


def sections_of(html, revision=1):
    return [item for item in document.block_map(html, PAGE, revision)["blocks"] if item["kind"] == "section"]


class TestPageChecks(unittest.TestCase):
    def seed(self, html=fx.SECTION_PAGE, **world_args):
        world = fx.World(self, **world_args)
        fx.add_revision(world, html)
        return world

    def test_a_passing_check_keeps_the_revision_a_draft_and_calls_f22_with_no_look(self):
        world = self.seed()
        story = sections_of(fx.SECTION_PAGE)[1]
        answer = world.handle(fx.change_command("page.hide_section", story["block_id"],
                                                origin={"door": "app", "ref": "studio:chat-1"}))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertFalse(answer["details"]["needs_look"])
        self.assertNotIn("failed", answer["message"])
        stored = fx.revision(world, revision=2)["body"]
        self.assertEqual((False, fx.LOOK_PASSED), (stored["needs_look"], stored["look_receipt"]))
        card = fx.cards(world)[0]
        self.assertEqual("draft", card["state"])
        self.assertEqual({"door": "app", "ref": "studio:chat-1"}, card["origin"])

        self.assertEqual(1, len(world.skill.checked))
        checked = world.skill.checked[0]
        records.check("command", checked)
        self.assertEqual(("page.check", "page", PAGE, 2),
                         (checked["action"], checked["target"]["kind"], checked["target"]["id"],
                          checked["expected_revision"]))
        self.assertEqual({"page_key": "solo", "version": "A", "revision": 2,
                          "with_look": False, "look_only": False}, checked["inputs"])
        self.assertEqual({"door": "app", "ref": "studio:chat-1"}, checked["origin"])
        self.assertEqual("applied", world.store.find("client-a", "release")[-1]["state"])
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")

    def test_what_a_failed_check_kept_is_not_rolled_back_with_its_candidate(self):
        world = self.seed(passed=False, failing_lines=["validate_page.py: h1 is missing its text"])
        kept = {"revision": 2, "measured_checks": [], "pictures": [{"view": "phone", "file": "solo/A/r2-390.png"}]}
        answer = world.skill.handle

        def check(command):  # as F22's adapter does, inside the change's own transaction
            world.store.put("page_checks", records.new(
                "stored_record", **{name: command[name] for name in records.SCOPE}, kind="page_checks",
                record_id=f"{PAGE}:r2", revision=1, body=kept))
            return answer(command)
        world.skill.handle = check
        story = sections_of(fx.SECTION_PAGE)[1]
        self.assertTrue(world.handle(fx.change_command("page.hide_section", story["block_id"]))["details"]["needs_look"])
        self.assertEqual(kept, world.store.get("client-a", "page_checks", f"{PAGE}:r2")["body"])

    def test_a_failing_check_stores_a_failed_draft_a_blocked_card_and_never_offers_it(self):
        lines = ["validate_page.py: h1 is missing its text",
                 "contrast: h1.hero in section hero: 2.4 to 1, needs 4.5 to 1 (phone)"]
        world = self.seed(passed=False, failing_lines=lines)
        old_record = copy.deepcopy(fx.revision(world))
        story = sections_of(fx.SECTION_PAGE)[1]
        answer = world.handle(fx.change_command("page.move_section_down", story["block_id"]))
        self.assertEqual("done", answer["state"], answer["message"])
        details = answer["details"]
        self.assertEqual((2, 1, True), (details["revision"], details["undo_point"], details["needs_look"]))
        self.assertIn("failed", answer["message"])
        self.assertIn("cannot be offered or published", answer["message"])
        self.assertIn("draft", answer["message"])

        stored = fx.revision(world, revision=2)["body"]
        self.assertEqual((True, None, 1), (stored["needs_look"], stored["look_receipt"], stored["undo_point"]))
        self.assertEqual(details["html_file"], stored["html_file"])
        self.assertEqual(old_record, fx.revision(world, revision=1), "the earlier passing revision stays as it was")
        self.assertEqual(old_record["body"]["html_file"], fx.revision(world, revision=1)["body"]["html_file"])
        self.assertTrue(fx.revision(world, revision=1)["body"]["look_receipt"])

        cards = fx.cards(world)
        self.assertEqual(1, len(cards))
        card = cards[0]
        self.assertEqual(("page", PAGE, 2, details["html_file"], "blocked"),
                         (card["card_kind"], card["record"]["id"], card["record"]["revision"],
                          card["html_file"], card["state"]))
        joined = " ".join(card["content"]["lines"])
        for line in lines:
            self.assertIn("Page check failed: " + line, joined)
        self.assertEqual(1, len(world.store.find("client-a", "release")))
        release = world.store.find("client-a", "release")[0]
        self.assertEqual(("applied", 1, 2), (release["state"], release["expected_version"], release["observed_version"]))
        note = world.store.get("client-a", "page_history", "run-a:solo:A:r2")
        self.assertEqual(("owner_chat", "Moved section story down."),
                         (note["body"]["by"], note["body"]["description"]))
        self.assertEqual(1, len(world.skill.checked))
        self.assertEqual((2, False, False),
                         (world.skill.checked[0]["inputs"]["revision"], world.skill.checked[0]["inputs"]["with_look"],
                          world.skill.checked[0]["inputs"]["look_only"]))
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages), "no model call")

        # A later passing check never clears a revision already marked as failed on the stored look.
        world.skill.passed = True
        moved_html = world.host.fetch_file("client-a", "run-a", details["html_file"]).decode("utf-8")
        close_now = sections_of(moved_html, 2)[1]
        later = world.handle(fx.change_command("page.move_section_up", close_now["block_id"], revision=2,
                                               command_id="command-2", request_key="request-2"))
        self.assertEqual("done", later["state"], later["message"])
        self.assertTrue(later["details"]["needs_look"])
        later_body = fx.revision(world, revision=3)["body"]
        self.assertEqual((True, None), (later_body["needs_look"], later_body["look_receipt"]))
        self.assertIn("cannot be offered or published", later["message"])
        self.assertEqual("blocked", fx.cards(world)[-1]["state"])
        self.assertEqual(2, len(world.skill.checked))

    def test_a_missing_skill71_adapter_fails_closed_and_keeps_the_revision_blocked(self):
        world = fx.World(self)
        world.blocks.skill71 = None
        fx.add_revision(world, fx.SECTION_PAGE)
        story = sections_of(fx.SECTION_PAGE)[1]
        answer = world.handle(fx.change_command("page.hide_section", story["block_id"]))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertTrue(answer["details"]["needs_look"])
        body = fx.revision(world, revision=2)["body"]
        self.assertEqual((True, None), (body["needs_look"], body["look_receipt"]))
        card = fx.cards(world)[0]
        self.assertEqual("blocked", card["state"])
        self.assertIn("Page check failed: Skill 71's page check is not connected.", card["content"]["lines"])
        self.assertEqual([], world.skill.checked)


if __name__ == "__main__":
    unittest.main()
