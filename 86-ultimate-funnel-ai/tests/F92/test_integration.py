"""F92-A2, A4 and A5: one revision chain across app commands and chat words, a composition that runs
nothing, the header line, and a stand-in agent turn whose origin reaches every event."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures as fx  # noqa: E402

from ufa.campaign.composition import Engine  # noqa: E402
from ufa.releases.history import History  # noqa: E402
from ufa.studio.blocks import Blocks  # noqa: E402
from ufa.studio.blocks.document import block_map  # noqa: E402
from ufa.studio.composition import (FIXED_WORDS, NO_CAMPAIGN, attach_studio, compose, dispatcher_for,  # noqa: E402
                                    origin_from_header, parse_header_line, render_header_line)
from ufa.studio.design_import import DesignImport  # noqa: E402
from ufa.studio.history import PageHistory  # noqa: E402
from ufa.studio.map import FunnelMap  # noqa: E402
from ufa.studio.quizview import QuizView  # noqa: E402
from ufa.studio.style import PageStyler  # noqa: E402
from ufa.studio.tiles import DashboardTiles  # noqa: E402

APP_COMMANDS = (
    "campaign.stop", "page.block_map", "page.move_section_up", "page.move_section_down", "page.copy_section",
    "page.hide_section", "page.show_section", "page.delete_section", "page.set_style", "page.swap_picture",
    "page.history", "page.versions", "page.undo_revision", "page.redo_revision", "page.restore_revision",
    "map.read", "tile.data", "tile.request", "quiz.step_pages", "quiz.change_text", "quiz.add_step",
    "quiz.remove_step", "quiz.move_step_up", "quiz.move_step_down", "design.import", "design.link_state",
)
NO_CAMPAIGN_LINE = f"origin=studio:chat_demo_1 | campaign={NO_CAMPAIGN} | mode=do_it_for_me | {FIXED_WORDS}"
HEADER_ONE = {"origin_tag": "studio:chat_demo_1", "campaign_run_id": "run_demo_1",
              "working_mode": "drive_it_myself", "fixed_words": FIXED_WORDS}


class TestRevisionChain(unittest.TestCase):
    """F92-A2: app commands and chat words write one chain with one undo point per change."""

    def submit(self, world, action, inputs, *, revision, origin, command_id, request_key, principal=None):
        command = world.command(action, inputs, target={"kind": "page", "id": fx.PAGE_ID}, expected_revision=revision,
                                origin=origin, command_id=command_id, request_key=request_key,
                                principal=principal or fx.OWNER)
        result = world.engine.dispatcher.submit(command)
        self.assertEqual("done", result["state"], result["message"])
        return result

    def test_one_chain_of_revisions_with_one_undo_point_per_change(self):
        world = fx.World(self)
        blocks = block_map(fx.PAGE_HTML, fx.PAGE_ID, 1)["blocks"]
        sections = [item["block_id"] for item in blocks if item["kind"] == "section"]
        heading = next(item["block_id"] for item in blocks if item["kind"] == "heading")
        moved = self.submit(world, "page.move_section_down", {"page": fx.PAGE_ID, "revision": 1,
                                                             "block_id": sections[1]},
                            revision=1, origin=fx.APP_ORIGIN, command_id="app-1", request_key="app-1")
        self.assertEqual((2, 1), (moved["details"]["revision"], moved["details"]["undo_point"]))

        html2 = world.host.fetch_file(fx.CLIENT, fx.RUN, world.page(revision=2)["body"]["html_file"]).decode("utf-8")
        at = html2.find("Start today")
        self.assertGreaterEqual(at, 0)
        words = self.submit(world, "page.change_text", {
            "page_key": "solo", "version": "A", "revision": 2, "offset": at,
            "old_text": "Start today", "new_text": "Start this evening"},
            revision=2, origin=fx.CHAT_ORIGIN, command_id="chat-1", request_key="chat-1")
        self.assertEqual((3, 2), (words["details"]["revision"], words["details"]["undo_point"]))

        styled = self.submit(world, "page.set_style", {
            "page": fx.PAGE_ID, "revision": 3, "block_id": heading, "property": "bold", "value": True},
            revision=3, origin=fx.APP_ORIGIN, command_id="app-2", request_key="app-2")
        self.assertEqual((4, 3), (styled["details"]["revision"], styled["details"]["undo_point"]))

        undone = self.submit(world, "page.undo_revision", {"page": fx.PAGE_ID, "revision": 4, "block_id": "page"},
                             revision=4, origin=fx.APP_ORIGIN, command_id="app-3", request_key="app-3")
        self.assertEqual((5, 4, 3), (undone["details"]["revision"], undone["details"]["undo_point"],
                                     undone["details"]["restored_from"]))

        html5 = world.host.fetch_file(fx.CLIENT, fx.RUN, world.page(revision=5)["body"]["html_file"]).decode("utf-8")
        self.assertIn("Start this evening", html5)
        back = html5.find("Start this evening")
        again = self.submit(world, "page.change_text", {
            "page_key": "solo", "version": "A", "revision": 5, "offset": back,
            "old_text": "Start this evening", "new_text": "Start this morning"},
            revision=5, origin=fx.CHAT_ORIGIN, command_id="chat-2", request_key="chat-2")
        self.assertEqual((6, 5), (again["details"]["revision"], again["details"]["undo_point"]))

        # one stored page record, six revisions in one chain, one undo point per change
        revisions = [world.page(revision=number) for number in range(1, 7)]
        self.assertEqual([1, 2, 3, 4, 5, 6, None],
                         [world.page(revision=n) and world.page(revision=n)["revision"] for n in (1, 2, 3, 4, 5, 6, 7)])
        self.assertTrue(all(record and record["record_id"] == fx.PAGE_ID and record["run_id"] == fx.RUN
                            for record in revisions))
        self.assertTrue(all(record["body"]["undo_point"] == number - 1
                            for number, record in enumerate(revisions, 1) if number > 1))
        html3 = world.host.fetch_file(fx.CLIENT, fx.RUN, revisions[2]["body"]["html_file"])
        html5_raw = world.host.fetch_file(fx.CLIENT, fx.RUN, revisions[4]["body"]["html_file"])
        html6 = world.host.fetch_file(fx.CLIENT, fx.RUN, revisions[5]["body"]["html_file"]).decode("utf-8")
        self.assertEqual(html3, html5_raw, "undo put revision 3's stored bytes back")
        self.assertIn("Start this morning", html6)

        notes = [world.store.get(fx.CLIENT, "page_history", f"{fx.PAGE_ID}:r{number}")["body"]
                 for number in range(1, 7)]
        self.assertEqual(["owner_chat", "owner_app", "owner_chat", "owner_app", "owner_app", "owner_chat"],
                         [note["by"] for note in notes])
        self.assertEqual(["change", "change", "change", "change", "undo", "change"],
                         [note["change_kind"] for note in notes])
        releases = world.store.find(fx.CLIENT, "release", run_id=fx.RUN)
        self.assertEqual([(1, 2), (2, 3), (3, 4), (4, 5), (5, 6)],
                         [(item["expected_version"], item["observed_version"]) for item in releases])

        # the history list names every revision once, newest first, from stored records alone
        listed = self.submit(world, "page.history", {"page": fx.PAGE_ID}, revision=6, origin=fx.APP_ORIGIN,
                             command_id="history-1", request_key="history-1")
        entries = listed["details"]["entries"]
        self.assertEqual([6, 5, 4, 3, 2, 1], [entry["revision"] for entry in entries])
        self.assertEqual([note["by"] for note in reversed(notes)], [entry["by"] for entry in entries])
        card = [event for event in world.events() if event.get("card_kind") == "history_list"][-1]
        self.assertEqual(fx.APP_ORIGIN, card["origin"])
        self.assertEqual(entries, card["content"]["entries"])
        self.assertIsNone(world.page(revision=7), "history writes no revision")


class TestCompositionStartsNothing(unittest.TestCase):
    """F92-A4: putting the composition together runs nothing and reaches nothing live."""

    def test_composing_runs_nothing_and_wires_real_modules(self):
        world = fx.World(self, seed=False)
        self.assertIs(world.engine.store, world.store)
        self.assertTrue(callable(world.engine.dispatcher.submit))
        self.assertIsInstance(world.engine.history, History)
        self.assertIsInstance(world.engine.blocks, Blocks)
        self.assertIsInstance(world.engine.style, PageStyler)
        self.assertIsInstance(world.engine.page_history, PageHistory)
        self.assertIsInstance(world.engine.funnel_map, FunnelMap)
        self.assertIsInstance(world.engine.tiles, DashboardTiles)
        self.assertIsInstance(world.engine.quizview, QuizView)
        self.assertIsInstance(world.engine.design_import, DesignImport)
        self.assertEqual(([], [], {}, []), (world.host.children, world.host.workers, world.host.messages, world.host.sent))
        self.assertEqual([], world.store.events(fx.CLIENT, fx.RUN))
        self.assertEqual([], world.store.jobs(fx.CLIENT, fx.RUN))
        self.assertIsNone(world.store.get(fx.CLIENT, "campaign", fx.RUN))
        names = set(world.engine.dispatcher.no_model_commands())
        self.assertTrue(set(APP_COMMANDS) <= names, sorted(set(APP_COMMANDS) - names))
        self.assertTrue(set(fx.tables.no_model_actions()) <= names)
        self.assertEqual(world.engine, attach_studio(world.engine))
        again = dispatcher_for(fx.CLIENT, host=world.host, now=world.now)
        self.assertEqual(world.engine.dispatcher.no_model_commands(), again.no_model_commands())
        self.assertTrue(set(APP_COMMANDS) <= set(again.no_model_commands()))

    def test_the_app_runs_on_phase_ones_full_engine(self):
        world = fx.World(self, seed=False)
        self.assertIsInstance(world.engine, Engine)
        live = set(world.engine.dispatcher._handlers)
        wanted = set(fx.tables.actions()) | set(APP_COMMANDS) | {"campaign.start", "page.build", "page.install"}
        self.assertEqual(set(), wanted - live)

    def test_the_composition_sources_name_no_operator_path_and_no_live_tool(self):
        root = fx.ENGINE / "ufa" / "studio" / "composition"
        forbidden = ("/" + "Users" + "/", "/" + "Volumes" + "/", "subprocess", "urllib", "socket", "requests",
                     "os.system", "browser", "openclaw")
        for path in sorted(root.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                self.assertNotIn(needle, text, f"{needle} in {path.name}")
        self.assertNotIn("subprocess", (fx.HERE / "fixtures.py").read_text(encoding="utf-8"))


class TestHeaderLine(unittest.TestCase):
    """F92-A5: the header line shape, its origin tag, and the no-campaign case."""

    def test_header_line_round_trip_matches_f64_sample_shape(self):
        line = render_header_line(HEADER_ONE)
        self.assertEqual("origin=studio:chat_demo_1 | campaign=run_demo_1 | mode=drive_it_myself | "
                         "Use Skill 86 for this campaign.", line)
        self.assertEqual(HEADER_ONE, parse_header_line(line))
        self.assertEqual({"door": "app", "ref": "studio:chat_demo_1"}, origin_from_header(parse_header_line(line)))
        none_header = {"origin_tag": "studio:chat_demo_1", "campaign_run_id": None, "working_mode": "do_it_for_me",
                       "fixed_words": FIXED_WORDS}
        rendered = render_header_line(none_header)
        self.assertEqual(NO_CAMPAIGN_LINE, rendered)
        self.assertEqual(none_header, parse_header_line(rendered))
        self.assertIsNone(parse_header_line(NO_CAMPAIGN_LINE)["campaign_run_id"])

    def test_any_other_line_is_refused_with_a_reason(self):
        for bad in ("", "origin=studio:chat_demo_1 | campaign=run_demo_1",
                    NO_CAMPAIGN_LINE.replace("Use Skill 86 for this campaign.", "Use another skill."),
                    NO_CAMPAIGN_LINE.replace("origin=studio:chat_demo_1", "origin=x:chat_demo_1"),
                    NO_CAMPAIGN_LINE.replace("mode=do_it_for_me", "mode=other"),
                    NO_CAMPAIGN_LINE + "\nsecond line"):
            with self.assertRaises(ValueError):
                parse_header_line(bad)
        with self.assertRaises(ValueError):
            render_header_line({**HEADER_ONE, "campaign_run_id": "not an id"})


class TestStandInAgentTurn(unittest.TestCase):
    """F92-A5: a stand-in agent turn reads the header line, starts the first campaign with phase one's own
    command when it says no campaign yet, passes its origin on every command, and the origin reaches events."""

    def test_the_header_origin_reaches_every_event_of_the_turn(self):
        header = parse_header_line(NO_CAMPAIGN_LINE)
        origin = origin_from_header(header)
        self.assertIsNone(header["campaign_run_id"])
        world = fx.World(self, seed=False)
        world.store.put("binding", fx.new_record("binding"))
        mark = len(world.events())
        started = world.engine.dispatcher.submit(world.command(
            "campaign.start", {"goal": "Start my first campaign"}, target={"kind": "campaign", "id": fx.RUN},
            expected_revision=0, origin=origin, source_channel="chat", command_id="turn-start",
            request_key="turn-start", principal={"kind": "agent", "id": "agent-1"}))
        self.assertEqual("done", started["state"], started["message"])
        campaign = world.campaign()
        self.assertEqual((fx.RUN, 1, "do_it_for_me", origin), (campaign["run_id"], campaign["revision"],
                         campaign["working_mode"], campaign["origin"]))
        asked = world.engine.dispatcher.submit(world.command(
            "tile.request", {"title": "Visitors by funnel", "measure": "visitors", "grouping": "funnel",
                             "period": {"kind": "days", "days": 7},
                             "filters": {"campaign_id": None, "source": None, "ad_network": None}},
            target={"kind": "campaign", "id": fx.RUN}, expected_revision=1, origin=origin, source_channel="chat",
            command_id="turn-tile", request_key="turn-tile", principal={"kind": "agent", "id": "agent-1"}))
        self.assertEqual("done", asked["state"], asked["message"])
        events = world.events(mark)
        self.assertTrue(events)
        self.assertTrue(all(event.get("origin") == origin for event in events), [e["event_type"] for e in events])
        self.assertIn("campaign.start", [event["step"] for event in events if event["event_type"] == "step"])
        cards = [event["card_kind"] for event in events if event["event_type"] == "card"]
        self.assertEqual(["tile_request"], cards)
        card = next(event for event in events if event.get("card_kind") == "tile_request")
        self.assertEqual(origin, card["origin"])


if __name__ == "__main__":
    unittest.main()
