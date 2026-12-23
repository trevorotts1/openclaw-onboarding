"""F92-A1: every app command gives the same Result from chat, the command line and a queued action, on the
real handlers and the real store, and every event it emits carries its origin when one was given."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402

from ufa.campaign.commands.pending import run_pending  # noqa: E402
from ufa.studio.blocks.document import block_map  # noqa: E402
from ufa.studio.quizview import preview_file_path  # noqa: E402

DOORS = {"chat": "chat", "command_line": "command_line", "queued": "command_center"}
_BLOCKS = block_map(fx.PAGE_HTML, fx.PAGE_ID, 1)["blocks"]
_SECTIONS = [item["block_id"] for item in _BLOCKS if item["kind"] == "section"]
HEADING = next(item["block_id"] for item in _BLOCKS if item["kind"] == "heading")
PICTURE = next(item["block_id"] for item in _BLOCKS if item["kind"] == "picture")
SECTION_STORY, SECTION_PROMO = _SECTIONS[1], _SECTIONS[3]
PAGE_TARGET = {"kind": "page", "id": fx.PAGE_ID}
CAMPAIGN_TARGET = {"kind": "campaign", "id": fx.RUN}
FILTERS = {"campaign_id": None, "source": None, "ad_network": None}
PERIOD = {"kind": "days", "days": 7}


class ThreeDoors(unittest.TestCase):
    def check(self, build, *, prepare=None, design=False):
        """Run one command for each door in a fresh real world and compare the three Results and events."""
        made = []
        for door, channel in DOORS.items():
            world = fx.World(self, design=design)
            if prepare is not None:
                prepare(world)
            command = build(world, channel)
            mark = len(world.events())
            if door == "queued":
                world.set_pending(command)
                found = run_pending(world.engine.dispatcher, fx.CLIENT, fx.RUN)
                mine = [r for r in found if r["request_key"] == command["request_key"]]
                self.assertEqual(1, len(mine), found)
                result = mine[0]
            else:
                result = world.engine.dispatcher.submit(command)
            made.append((door, world, command, result, world.events(mark)))
        first = made[0][3]
        self.assertEqual("done", first["state"], first["message"])
        for door, _world, _command, result, events in made[1:]:
            self.assertEqual(first, result, f"{door} gave a different Result")
        for door, world, command, result, events in made:
            self.assertIn(command["action"], world.engine.dispatcher.no_model_commands(), door)
            self.assertTrue(events, f"{command['action']} emitted no events")
            for event in events:
                self.assertEqual(fx.APP_ORIGIN, event.get("origin"), f"{door} {event['event_type']} lost its origin")
        return made

    def page_builder(self, action, inputs, *, expected_revision=1, target=PAGE_TARGET):
        return lambda world, channel: world.command(
            action, inputs(world) if callable(inputs) else inputs, target=target,
            expected_revision=expected_revision, source_channel=channel)

    # ---- F66: stop ------------------------------------------------------------------------------------
    def test_campaign_stop(self):
        self.check(lambda world, channel: world.command(
            "campaign.stop", {"run_id": fx.RUN}, target=CAMPAIGN_TARGET, expected_revision=1, source_channel=channel))

    # ---- F67: block map and section commands ----------------------------------------------------------
    def test_page_block_map(self):
        self.check(self.page_builder("page.block_map", {"page": fx.PAGE_ID, "revision": 1}))

    def test_page_move_section_up(self):
        self.check(self.page_builder("page.move_section_up",
                                     {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_STORY}))

    def test_page_move_section_down(self):
        self.check(self.page_builder("page.move_section_down",
                                     {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_STORY}))

    def test_page_copy_section(self):
        self.check(self.page_builder("page.copy_section",
                                     {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_STORY}))

    def test_page_hide_section(self):
        self.check(self.page_builder("page.hide_section",
                                     {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_STORY}))

    def test_page_show_section(self):
        self.check(self.page_builder("page.show_section",
                                     {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_PROMO}))

    def test_page_delete_section(self):
        self.check(self.page_builder("page.delete_section",
                                     {"page": fx.PAGE_ID, "revision": 1, "block_id": SECTION_STORY}))

    # ---- F68: style -----------------------------------------------------------------------------------
    def test_page_set_style(self):
        self.check(self.page_builder("page.set_style", {
            "page": fx.PAGE_ID, "revision": 1, "block_id": HEADING, "property": "bold", "value": True}))

    def test_page_swap_picture(self):
        self.check(self.page_builder("page.swap_picture", {
            "page": fx.PAGE_ID, "revision": 1, "block_id": PICTURE, "media_ref": "media-2"}))

    # ---- F69: history ---------------------------------------------------------------------------------
    def test_page_history(self):
        self.check(self.page_builder("page.history", {"page": fx.PAGE_ID}))

    def test_page_versions(self):
        self.check(self.page_builder("page.versions", {"page": fx.PAGE_ID}))

    def test_page_undo_revision(self):
        def prepare(world):
            world.add_page(fx.PAGE_OTHER, revision=2, description="Second revision")
        self.check(self.page_builder("page.undo_revision",
                                     {"page": fx.PAGE_ID, "revision": 2, "block_id": "page"}, expected_revision=2),
                   prepare=prepare)

    def test_page_redo_revision(self):
        def prepare(world):
            world.add_page(fx.PAGE_OTHER, revision=2, description="Second revision")
            world.add_page(fx.PAGE_THIRD, revision=3, change_kind="undo", description="Undid revision 2")
        self.check(self.page_builder("page.redo_revision",
                                     {"page": fx.PAGE_ID, "revision": 3, "block_id": "page"}, expected_revision=3),
                   prepare=prepare)

    def test_page_restore_revision(self):
        def prepare(world):
            world.add_page(fx.PAGE_OTHER, revision=2, description="Second revision")
        self.check(self.page_builder("page.restore_revision",
                                     {"page": fx.PAGE_ID, "revision": 2, "block_id": "page", "target_revision": 1},
                                     expected_revision=2), prepare=prepare)

    # ---- F70: map -------------------------------------------------------------------------------------
    def test_map_read(self):
        self.check(self.page_builder("map.read", {"target": {"target_kind": "campaign", "target_id": fx.RUN}},
                                     target=CAMPAIGN_TARGET))

    # ---- F71: numbers ---------------------------------------------------------------------------------
    def test_tile_data(self):
        self.check(self.page_builder("tile.data", {
            "measure": "visitors", "grouping": "funnel", "period": PERIOD, "filters": FILTERS},
            target=CAMPAIGN_TARGET))

    def test_tile_request(self):
        self.check(self.page_builder("tile.request", {
            "title": "Visitors by funnel", "measure": "visitors", "grouping": "funnel",
            "period": PERIOD, "filters": FILTERS}, target=CAMPAIGN_TARGET))

    # ---- F72: quiz view -------------------------------------------------------------------------------
    def quiz_prepare(self, world):
        world.quiz_id, world.quiz_rev = world.seed_quiz()
        command = world.command("quiz.step_pages", {"page": world.quiz_id, "revision": world.quiz_rev},
                                target={"kind": "quiz", "id": world.quiz_id}, expected_revision=world.quiz_rev,
                                command_id="setup-step-pages", request_key="setup-step-pages", origin=None)
        world.step_payload = world.engine.dispatcher.submit(command)["details"]

    def quiz_builder(self, action, inputs_factory):
        def build(world, channel):
            return world.command(action, inputs_factory(world), target={"kind": "quiz", "id": world.quiz_id},
                                 expected_revision=world.quiz_rev, source_channel=channel)
        return build

    def test_quiz_step_pages(self):
        self.check(self.quiz_builder("quiz.step_pages", lambda world: {
            "page": world.quiz_id, "revision": world.quiz_rev}), prepare=self.quiz_prepare)

    def test_quiz_change_text(self):
        def prepare(world):
            self.quiz_prepare(world)
            mapping = world.step_payload["frame"]["block_map"]
            html = world.host.fetch_file(fx.CLIENT, fx.RUN, preview_file_path(
                world.quiz_id, "frame", world.quiz_rev)).decode("utf-8")
            block = next(item for item in mapping["blocks"] if item["kind"] == "heading")
            at = html.find("Evening", block["start"], block["end"])
            self.assertGreaterEqual(at, 0)
            world.change = (block["block_id"], at)
        self.check(self.quiz_builder("quiz.change_text", lambda world: {
            "page": world.quiz_id, "revision": world.quiz_rev, "block_id": world.change[0],
            "offset": world.change[1], "old_words": "Evening", "new_words": "Morning"}), prepare=prepare)

    def test_quiz_add_step(self):
        self.check(self.quiz_builder("quiz.add_step", lambda world: {
            "page": world.quiz_id, "revision": world.quiz_rev,
            "block_id": world.step_payload["steps"][0]["step_id"]}), prepare=self.quiz_prepare)

    def test_quiz_remove_step(self):
        self.check(self.quiz_builder("quiz.remove_step", lambda world: {
            "page": world.quiz_id, "revision": world.quiz_rev,
            "block_id": world.step_payload["steps"][-1]["step_id"]}), prepare=self.quiz_prepare)

    def test_quiz_move_step_up(self):
        self.check(self.quiz_builder("quiz.move_step_up", lambda world: {
            "page": world.quiz_id, "revision": world.quiz_rev,
            "block_id": world.step_payload["steps"][1]["step_id"]}), prepare=self.quiz_prepare)

    def test_quiz_move_step_down(self):
        self.check(self.quiz_builder("quiz.move_step_down", lambda world: {
            "page": world.quiz_id, "revision": world.quiz_rev,
            "block_id": world.step_payload["steps"][0]["step_id"]}), prepare=self.quiz_prepare)

    # ---- F106: design import --------------------------------------------------------------------------
    def test_design_import(self):
        self.check(self.page_builder("design.import", {"link": fx.FRAME_LINK}, target=CAMPAIGN_TARGET), design=True)

    def test_design_link_state(self):
        self.check(self.page_builder("design.link_state", {}, target=CAMPAIGN_TARGET), design=True)


if __name__ == "__main__":
    unittest.main()
