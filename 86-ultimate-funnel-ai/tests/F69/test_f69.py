"""F69-A1 to F69-A5 and the F64 app contract: history list, undo, redo, restore and versions list."""
import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history_fixtures as fx  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, Refusal  # noqa: E402
from ufa.studio.blocks.blocks import Blocks  # noqa: E402
from ufa.campaign.composition.own_actions import OwnActions  # noqa: E402
from ufa.campaign.composition.looks import Skill71WithStoredLook  # noqa: E402
from ufa.studio.history import PageHistory  # noqa: E402
from ufa.studio.style.style import PageStyler  # noqa: E402


class TestHistoryListF69A2(unittest.TestCase):
    def test_history_list_names_every_revision_once_newest_first_with_time_maker_and_description(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        fx.emit_page_card(world, "run-a:solo:A", 1, lines=["Version A, revision 1 is ready."],
                          at="2026-12-22T14:10:00Z")
        second = world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night",
                                                     principal={"kind": "agent", "id": "agent-1"},
                                                     command_id="c2", request_key="r2"))
        self.assertEqual("done", second["state"], second["message"])
        world.clock.forward(600)
        third = world.base.handle(fx.change_command(revision=2, old_text="Join Thursday night", new_text="Save your seat",
                                                    origin={"door": "app", "ref": "studio:chat-1"},
                                                    command_id="c3", request_key="r3"))
        self.assertEqual("done", third["state"], third["message"])
        pages_before = copy.deepcopy(world.store.find("client-a", "page_revision"))
        releases_before = copy.deepcopy(world.store.find("client-a", "release"))

        answer = world.handle(fx.read_command("page.history"))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        payload = answer["details"]
        fx.check_history_list(payload)
        self.assertEqual("run-a:solo:A", payload["page"])
        self.assertEqual([3, 2, 1], [entry["revision"] for entry in payload["entries"]])
        self.assertEqual(["owner_app", "agent", "owner_chat"], [entry["by"] for entry in payload["entries"]])
        self.assertEqual(["2026-12-22T14:40:00Z", "2026-12-22T14:30:00Z", "2026-12-22T14:10:00Z"],
                         [entry["at"] for entry in payload["entries"]])
        self.assertEqual("Started the page", payload["entries"][2]["description"])
        self.assertIn("Words changed from Start today to Join Thursday night", payload["entries"][1]["description"])
        self.assertIn("Words changed from Join Thursday night to Save your seat", payload["entries"][0]["description"])

        # from stored records alone: a fresh module over the same store gives the same list
        fresh = PageHistory(world.store, world.host, world.clock)
        again = fresh.handle(fx.read_command("page.history", command_id="c4", request_key="r4"))
        self.assertEqual(payload, again["details"])
        self.assertEqual(pages_before, world.store.find("client-a", "page_revision"))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))
        cards = fx.app_cards(world, "history_list")
        self.assertEqual(1, len(cards), "the same history list is one card")
        self.assertEqual(payload, cards[0]["content"])

    def test_history_list_falls_back_to_the_page_card_and_the_nearest_stored_time(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        fx.add_revision(world, fx.OTHER_PAGE, revision=2, undo_point=1)
        fx.emit_page_card(world, "run-a:solo:A", 1, lines=["Version A, revision 1 is ready."],
                          at="2026-12-22T14:10:00Z", origin={"door": "app"})
        answer = world.handle(fx.read_command("page.history"))
        self.assertEqual("done", answer["state"], answer["message"])
        entries = answer["details"]["entries"]
        fx.check_history_list(answer["details"])
        self.assertEqual([2, 1], [entry["revision"] for entry in entries])
        self.assertEqual("Started the page", entries[1]["description"])
        self.assertEqual(("2026-12-22T14:10:00Z", "owner_app"), (entries[1]["at"], entries[1]["by"]))
        self.assertEqual(entries[1]["at"], entries[0]["at"])
        self.assertEqual(entries[1]["by"], entries[0]["by"])
        self.assertTrue(entries[0]["description"].startswith("time not recorded"), entries[0]["description"])

    def test_history_list_shows_agent_and_owner_app_after_a_section_move_and_a_style_change(self):
        two_sections = ("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Two sections</title></head>
<body><main>
<section data-section="hero" id="hero"><h1>Start today</h1><p>Bring your notes.</p></section>
<section data-section="story" id="story"><h2>What happens</h2><p>Two quiet hours.</p></section>
</main></body></html>
""")
        world = fx.World(self)
        fx.add_revision(world, two_sections, revision=1)
        blocks = Blocks(world.store, world.host, world.clock, skill71=world.skill)
        styler = PageStyler(world.store, world.host, world.clock, skill71=world.skill)
        moved = blocks.handle(fx.make_command(
            "page.move_section_up", {"page": "run-a:solo:A", "revision": 1, "block_id": "block_section_2"},
            expected_revision=1, principal={"kind": "agent", "id": "agent-1"}, command_id="m1", request_key="rm1"))
        self.assertEqual("done", moved["state"], moved["message"])
        styled = styler.handle(fx.make_command(
            "page.set_style", {"page": "run-a:solo:A", "revision": 2, "block_id": "block_heading_1",
                               "property": "bold", "value": True},
            expected_revision=2, origin={"door": "app", "ref": "studio:chat-1"},
            command_id="s1", request_key="rs1"))
        self.assertEqual("done", styled["state"], styled["message"])
        answer = world.handle(fx.read_command("page.history", command_id="h1", request_key="rh1"))
        self.assertEqual("done", answer["state"], answer["message"])
        entries = {entry["revision"]: entry for entry in answer["details"]["entries"]}
        self.assertEqual([3, 2, 1], [entry["revision"] for entry in answer["details"]["entries"]])
        self.assertEqual("agent", entries[2]["by"])
        self.assertIn("Moved section story up.", entries[2]["description"])
        self.assertEqual("owner_app", entries[3]["by"])
        self.assertIn("Set bold on block_heading_1 to True", entries[3]["description"])
        self.assertTrue(entries[1]["description"].startswith("time not recorded"))

    def test_every_builder_keeps_its_own_time_maker_and_line_beside_the_revision(self):
        rig = fx.neighbour("F22", "rig")
        r = rig.Rig(self, seed=False)
        agent = {"principal": {"kind": "agent", "id": "agent-1"}, "origin": {"door": "app", "ref": "studio:chat-1"}}
        owner = {"principal": {"kind": "owner", "id": "owner-1"}}
        skill71 = Skill71WithStoredLook(r.adapter, r.store, None, r.clock)
        skill71._move_destination = lambda *_: None  # F21's own command, not this row
        steps = [("page.build", {}, agent, "Built the page"),
                 ("page.add_question", {"page_key": "solo", "version": "A", "revision": 1}, owner, "Added a question"),
                 ("page.check", {"page_key": "solo", "version": "A", "revision": 2, "with_look": True,
                                 "look_only": False}, agent, "The look passed")]
        times = []
        for number, (action, inputs, who, _line) in enumerate(steps, 1):
            ask = rig.fresh_command(action, command_id=f"b{number}", request_key=f"rb{number}", **who)
            ask["inputs"] = {**ask["inputs"], **inputs}
            answer = skill71.handle(ask)
            self.assertEqual("done", answer["state"], answer["message"])
            times.append(records.time_text(r.clock()))
            r.clock.forward(600)
        store = fx.StudioStore(host=r.host, now=r.clock)
        store._state = r.store._state  # the same records, with F64's two read cards allowed
        entries = PageHistory(store, r.host, r.clock).handle(fx.read_command("page.history"))["details"]["entries"]
        self.assertEqual([(3, "agent", times[2]), (2, "owner_chat", times[1]), (1, "agent", times[0])],
                         [(e["revision"], e["by"], e["at"]) for e in entries])
        for entry, step in zip(entries, reversed(steps)):
            self.assertTrue(entry["description"].startswith(step[3]), entry["description"])

    def test_a_step_page_and_a_promoted_page_keep_their_note(self):
        steps = fx.neighbour("F23", "rig").Rig(self)
        ask = steps.ask()
        ask["principal"] = {"kind": "agent", "id": "agent-1"}
        built = steps.adapter.handle(ask)
        self.assertEqual("done", built["state"], built["message"])
        for page in steps.page_revisions():
            note = steps.store.get("client-a", "page_history", f"{page['record_id']}:r{page['revision']}")["body"]
            self.assertEqual(("agent", page["body"]["page_key"]), (note["by"], note["page_key"]))
            self.assertIn("step of the page set", note["description"])
        finish = fx.neighbour("F45", "support").World(self)
        finish.ready()
        promoted = finish.promote()
        self.assertEqual("done", promoted["state"], promoted["message"])
        page = finish.latest("page_revision", "run-a:solo:A")
        note = finish.latest("page_history", f"run-a:solo:A:r{page['revision']}")["body"]
        self.assertEqual("Version B won its test and became version A", note["description"])

    def test_a_new_quiz_page_lists_who_built_it_and_when(self):
        quiz_world = fx.neighbour("F63", "_world")
        app = {"door": "app", "ref": "studio:chat-1"}
        for look, who, origin, by, line in (
                ("passed", {"kind": "agent", "id": "agent-1"}, app, "agent", "The look passed on revision 1"),
                ("passed", {"kind": "owner", "id": "owner-1"}, app, "owner_app", "The look passed on revision 1"),
                ("failed", {"kind": "owner", "id": "owner-1"}, None, "owner_chat", "The look did not pass on revision 1")):
            with self.subTest(look=look, by=by), quiz_world.World(look=look) as world:
                handle = world.skill71.handle

                def later(command):
                    world.now.forward(600)
                    return handle(command)

                world.skill71.handle = later
                brand = world.host.keep_file("client-a", "run-a", "brand.json",
                                             records.canonical(world.brand()).encode("utf-8"))
                command = fx.make_command("quiz.build", {"questions": world.questions, "brand_file": brand}, principal=who,
                                          **({"origin": origin} if origin else {}))
                actions = OwnActions(SimpleNamespace(store=world.store, quiz=world.quiz, now=world.now))
                if look == "passed":
                    self.assertEqual("done", actions._quiz_build(command)["state"])
                else:
                    with self.assertRaises(Refusal):
                        actions._quiz_build(command)
                store = fx.StudioStore(host=world.host, now=world.now)
                store._state = world.store._state  # the same records, with F64's two read cards allowed
                answer = PageHistory(store, world.host, world.now).handle(
                    fx.read_command("page.history", page="run-a:quiz-page:A"))
                self.assertEqual("done", answer["state"], answer["message"])
                self.assertEqual([(2, by, "2026-12-22T14:40:00Z", line),
                                  (1, by, "2026-12-22T14:30:00Z", "Built the quiz page")],
                                 [(e["revision"], e["by"], e["at"], e["description"]) for e in answer["details"]["entries"]])

    def test_a_quiz_page_revision_is_not_stored_without_its_note(self):
        quiz_world = fx.neighbour("F63", "_world")
        for kept, answers in ((0, [RuntimeError("no note")]), (1, [mock.DEFAULT, RuntimeError("no note")])):
            with self.subTest(kept=kept), quiz_world.World() as world, \
                    mock.patch("ufa.journeys.quiz.module.write_note", side_effect=answers):
                with self.assertRaisesRegex(RuntimeError, "no note"):
                    world.build()
                newest = world.store.get("client-a", "page_revision", "run-a:quiz-page:A")
                self.assertEqual(kept, newest["revision"] if newest else 0)

    def test_history_list_without_any_stored_time_is_refused_and_writes_nothing(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        events_before = copy.deepcopy(world.store.events("client-a", "run-a"))
        answer = world.handle(fx.read_command("page.history"))
        self.assertEqual(("refused", "missing_prerequisite", "never"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertTrue(answer["recovery_action"])
        self.assertEqual(events_before, world.store.events("client-a", "run-a"))

    def test_history_list_refuses_an_unknown_page_or_another_campaign_or_client(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        unknown = world.handle(fx.read_command("page.history", page="run-a:missing:A"))
        self.assertEqual(("refused", "missing_prerequisite"), (unknown["state"], unknown["failure_code"]))
        other_run = world.handle(fx.read_command("page.history", page="run-b:solo:A"))
        self.assertEqual(("refused", "invalid_input"), (other_run["state"], other_run["failure_code"]))
        other_client = world.handle(fx.read_command("page.history", client_id="client-b", page="run-a:solo:A"))
        self.assertEqual(("refused", "missing_prerequisite"), (other_client["state"], other_client["failure_code"]))
        self.assertEqual([], fx.app_cards(world, "history_list"))


class TestUndoRedoF69A1(unittest.TestCase):
    def seeded(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        first = world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        self.assertEqual("done", first["state"], first["message"])
        return world, first["details"]["html_file"]

    def test_undo_then_redo_returns_the_page_to_byte_for_byte_the_same_stored_file(self):
        world, second_file = self.seeded()
        second_bytes = world.host.fetch_file("client-a", "run-a", second_file)
        world.clock.forward(60)
        undone = world.handle(fx.move_command("page.undo_revision", revision=2, command_id="u1", request_key="ru1"))
        self.assertEqual("done", undone["state"], undone["message"])
        self.assertEqual(undone, records.check("result", undone))
        self.assertEqual((3, 1), (undone["details"]["revision"], undone["details"]["restored_from"]))
        self.assertEqual(fx.SAVED_PAGE.encode("utf-8"),
                         world.host.fetch_file("client-a", "run-a", undone["details"]["html_file"]))
        world.clock.forward(60)
        redone = world.handle(fx.move_command("page.redo_revision", revision=3, command_id="d1", request_key="rd1"))
        self.assertEqual("done", redone["state"], redone["message"])
        self.assertEqual((4, 2), (redone["details"]["revision"], redone["details"]["restored_from"]))
        self.assertEqual(second_bytes, world.host.fetch_file("client-a", "run-a", redone["details"]["html_file"]))
        self.assertNotEqual(second_file, redone["details"]["html_file"])
        self.assertEqual(second_file, world.store.get("client-a", "page_revision", "run-a:solo:A",
                                                      revision=2)["body"]["html_file"])
        for number in (1, 2, 3, 4):
            record = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=number)
            self.assertIsNotNone(record, number)
            self.assertTrue(world.host.fetch_file("client-a", "run-a", record["body"]["html_file"]), number)
        history = world.handle(fx.read_command("page.history", command_id="h1", request_key="rh1"))
        self.assertEqual([4, 3, 2, 1], [entry["revision"] for entry in history["details"]["entries"]])

    def test_two_undos_and_two_redos_walk_the_line_and_stop_with_plain_refusals(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        world.base.handle(fx.change_command(revision=2, old_text="Join Thursday night", new_text="Save your seat",
                                            command_id="c2", request_key="r2"))
        files = {n: world.store.get("client-a", "page_revision", "run-a:solo:A", revision=n)["body"]["html_file"]
                 for n in (1, 2, 3)}
        stored = {n: world.host.fetch_file("client-a", "run-a", files[n]) for n in files}
        first_undo = world.handle(fx.move_command("page.undo_revision", revision=3, command_id="u1", request_key="ru1"))
        self.assertEqual((4, 2), (first_undo["details"]["revision"], first_undo["details"]["restored_from"]))
        self.assertEqual(stored[2], world.host.fetch_file("client-a", "run-a", first_undo["details"]["html_file"]))
        second_undo = world.handle(fx.move_command("page.undo_revision", revision=4, command_id="u2", request_key="ru2"))
        self.assertEqual((5, 1), (second_undo["details"]["revision"], second_undo["details"]["restored_from"]))
        self.assertEqual(stored[1], world.host.fetch_file("client-a", "run-a", second_undo["details"]["html_file"]))
        stop_undo = world.handle(fx.move_command("page.undo_revision", revision=5, command_id="u3", request_key="ru3"))
        self.assertEqual(("refused", "invalid_input", "never"),
                         (stop_undo["state"], stop_undo["failure_code"], stop_undo["retry"]))
        self.assertIn("nothing to undo", stop_undo["message"].lower())
        first_redo = world.handle(fx.move_command("page.redo_revision", revision=5, command_id="d1", request_key="rd1"))
        self.assertEqual((6, 2), (first_redo["details"]["revision"], first_redo["details"]["restored_from"]))
        self.assertEqual(stored[2], world.host.fetch_file("client-a", "run-a", first_redo["details"]["html_file"]))
        second_redo = world.handle(fx.move_command("page.redo_revision", revision=6, command_id="d2", request_key="rd2"))
        self.assertEqual((7, 3), (second_redo["details"]["revision"], second_redo["details"]["restored_from"]))
        self.assertEqual(stored[3], world.host.fetch_file("client-a", "run-a", second_redo["details"]["html_file"]))
        stop_redo = world.handle(fx.move_command("page.redo_revision", revision=7, command_id="d3", request_key="rd3"))
        self.assertEqual(("refused", "invalid_input", "never"),
                         (stop_redo["state"], stop_redo["failure_code"], stop_redo["retry"]))
        self.assertIn("nothing to redo", stop_redo["message"].lower())
        self.assertEqual(7, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])

    def test_a_new_change_after_an_undo_ends_redo_while_every_earlier_revision_stays_in_history(self):
        world, second_file = self.seeded()
        undone = world.handle(fx.move_command("page.undo_revision", revision=2, command_id="u1", request_key="ru1"))
        self.assertEqual("done", undone["state"], undone["message"])
        world.clock.forward(30)
        changed = world.base.handle(fx.change_command(revision=3, old_text="Start today", new_text="Save your seat",
                                                      origin={"door": "app", "ref": "studio:chat-1"},
                                                      command_id="c2", request_key="r2"))
        self.assertEqual("done", changed["state"], changed["message"])
        self.assertEqual(4, changed["details"]["revision"])
        self.assertIn("Save your seat",
                      world.host.fetch_file("client-a", "run-a", changed["details"]["html_file"]).decode())
        events_before = copy.deepcopy(world.store.events("client-a", "run-a"))
        redo = world.handle(fx.move_command("page.redo_revision", revision=4, command_id="d1", request_key="rd1"))
        self.assertEqual(("refused", "invalid_input", "never"), (redo["state"], redo["failure_code"], redo["retry"]))
        self.assertEqual(events_before, world.store.events("client-a", "run-a"))
        self.assertEqual(4, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])
        history = world.handle(fx.read_command("page.history"))
        self.assertEqual([4, 3, 2, 1], [entry["revision"] for entry in history["details"]["entries"]])
        for number in (1, 2, 3, 4):
            record = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=number)
            self.assertIsNotNone(record, number)
            self.assertTrue(world.host.fetch_file("client-a", "run-a", record["body"]["html_file"]), number)
        self.assertEqual(world.host.fetch_file("client-a", "run-a", second_file),
                         world.host.fetch_file("client-a", "run-a",
                                               world.store.get("client-a", "page_revision", "run-a:solo:A",
                                                               revision=2)["body"]["html_file"]))
        again = world.handle(fx.move_command("page.undo_revision", revision=4, command_id="u2", request_key="ru2"))
        self.assertEqual("done", again["state"], again["message"])
        self.assertEqual(1, again["details"]["restored_from"])
        self.assertEqual(fx.SAVED_PAGE.encode("utf-8"),
                         world.host.fetch_file("client-a", "run-a", again["details"]["html_file"]))

    def test_stale_wrong_target_and_broken_inputs_refuse_or_raise_and_write_nothing(self):
        world, _second_file = self.seeded()
        events_before = copy.deepcopy(world.store.events("client-a", "run-a"))
        releases_before = copy.deepcopy(world.store.find("client-a", "release"))
        stale = world.handle(fx.move_command("page.undo_revision", revision=1, command_id="s1", request_key="rs1"))
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff", 1, 2),
                         (stale["state"], stale["failure_code"], stale["retry"], stale["prior_version"],
                          stale["observed_version"]))
        expected = world.handle(fx.move_command("page.undo_revision", revision=2, expected_revision=1,
                                                command_id="s2", request_key="rs2"))
        self.assertEqual(("refused", "stale_revision"), (expected["state"], expected["failure_code"]))
        wrong_target = world.handle(fx.make_command("page.redo_revision",
                                                    {"page": "run-a:solo:A", "revision": 2, "block_id": "page"},
                                                    page="run-a:solo:B", expected_revision=2,
                                                    command_id="s3", request_key="rs3"))
        self.assertEqual(("refused", "invalid_input"), (wrong_target["state"], wrong_target["failure_code"]))
        broken = (
            ("page.undo_revision", {"page": "run-a:solo:A", "revision": 2, "block_id": "block_1"}),
            ("page.undo_revision", {"page": "run-a:solo:A", "revision": 2}),
            ("page.undo_revision", {"page": "run-a:solo:A", "revision": 2, "block_id": "page", "extra": 1}),
            ("page.restore_revision", {"page": "run-a:solo:A", "revision": 2, "block_id": "page"}),
            ("page.restore_revision", {"page": "run-a:solo:A", "revision": 2, "block_id": "page", "target_revision": 0}),
            ("page.history", {"page": "run-a:solo:A", "extra": 1}),
            ("page.versions", {}),
        )
        for action, inputs in broken:
            with self.assertRaises(records.ContractError, msg=action):
                world.handle(fx.make_command(action, inputs, expected_revision=2))
        self.assertEqual(events_before, world.store.events("client-a", "run-a"))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))
        self.assertEqual(2, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])

    def test_undo_after_phase_ones_page_undo_goes_back_to_the_state_before_it(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        world.base.handle(fx.change_command(revision=2, old_text="Join Thursday night", new_text="Save your seat",
                                            command_id="c2", request_key="r2"))
        three_file = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=3)["body"]["html_file"]
        three_bytes = world.host.fetch_file("client-a", "run-a", three_file)
        phase_one_undo = world.base.handle(fx.make_command(
            "page.undo", {"page_key": "solo", "version": "A", "revision": 3, "undo_point": 1},
            expected_revision=3, command_id="pu1", request_key="rpu1"))
        self.assertEqual("done", phase_one_undo["state"], phase_one_undo["message"])
        self.assertEqual(4, phase_one_undo["details"]["revision"])
        back = world.handle(fx.move_command("page.undo_revision", revision=4, command_id="u1", request_key="ru1"))
        self.assertEqual("done", back["state"], back["message"])
        self.assertEqual((5, 3), (back["details"]["revision"], back["details"]["restored_from"]))
        self.assertEqual(three_bytes, world.host.fetch_file("client-a", "run-a", back["details"]["html_file"]))
        redo = world.handle(fx.move_command("page.redo_revision", revision=5, command_id="d1", request_key="rd1"))
        self.assertEqual("done", redo["state"], redo["message"])
        self.assertEqual(4, redo["details"]["restored_from"])
        self.assertEqual(world.host.fetch_file("client-a", "run-a", phase_one_undo["details"]["html_file"]),
                         world.host.fetch_file("client-a", "run-a", redo["details"]["html_file"]))

    def test_an_undo_whose_target_file_is_missing_is_refused_and_nothing_is_written(self):
        world, _second_file = self.seeded()
        (Path(world.folder) / "runs" / "client-a" / "run-a" / "solo" / "A" / "r1.html").unlink()
        events_before = copy.deepcopy(fx.page_cards(world))
        releases_before = copy.deepcopy(world.store.find("client-a", "release"))
        answer = world.handle(fx.move_command("page.undo_revision", revision=2))
        self.assertEqual(("refused", "missing_prerequisite", "never"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertEqual(2, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])
        self.assertEqual(events_before, fx.page_cards(world))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))

    def test_an_undo_writes_one_page_card_one_release_and_calls_no_model(self):
        world, _second_file = self.seeded()
        cards_before = len(fx.page_cards(world))
        second_file = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=2)["body"]["html_file"]
        undone = world.handle(fx.move_command("page.undo_revision", revision=2,
                                              origin={"door": "app", "ref": "studio:chat-1"}))
        self.assertEqual("done", undone["state"], undone["message"])
        self.assertEqual(cards_before + 1, len(fx.page_cards(world)))
        card = fx.page_cards(world)[-1]
        self.assertEqual(("page", "run-a:solo:A", 3, undone["details"]["html_file"], "draft",
                          {"door": "app", "ref": "studio:chat-1"}),
                         (card["card_kind"], card["record"]["id"], card["record"]["revision"], card["html_file"],
                          card["state"], card["origin"]))
        release = world.store.find("client-a", "release")[-1]
        self.assertEqual(("restored", 2, 3), (release["state"], release["expected_version"], release["observed_version"]))
        self.assertEqual(second_file, release["before"]["page"])
        self.assertEqual(undone["details"]["html_file"], release["after"]["page"])
        self.assertEqual(second_file, release["restore_ref"])
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))


class TestRestoreF69A3(unittest.TestCase):
    def three(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        world.base.handle(fx.change_command(revision=2, old_text="Join Thursday night", new_text="Save your seat",
                                            command_id="c2", request_key="r2"))
        files = {n: world.store.get("client-a", "page_revision", "run-a:solo:A", revision=n)["body"]["html_file"]
                 for n in (1, 2, 3)}
        return world, files, {n: world.host.fetch_file("client-a", "run-a", files[n]) for n in files}

    def test_restore_writes_a_new_revision_equal_to_the_chosen_one_and_deletes_nothing(self):
        world, files, stored = self.three()
        world.clock.forward(120)
        restored = world.handle(fx.move_command("page.restore_revision", revision=3, target_revision=1,
                                                command_id="rst1", request_key="rrst1"))
        self.assertEqual("done", restored["state"], restored["message"])
        self.assertEqual(restored, records.check("result", restored))
        self.assertEqual((4, 1), (restored["details"]["revision"], restored["details"]["restored_from"]))
        self.assertNotEqual(files[1], restored["details"]["html_file"])
        self.assertEqual(stored[1], world.host.fetch_file("client-a", "run-a", restored["details"]["html_file"]))
        self.assertEqual(fx.SAVED_PAGE.encode("utf-8"), stored[1])
        for number in (1, 2, 3, 4):
            record = world.store.get("client-a", "page_revision", "run-a:solo:A", revision=number)
            self.assertIsNotNone(record, number)
            self.assertTrue(world.host.fetch_file("client-a", "run-a", record["body"]["html_file"]), number)
        again = world.handle(fx.move_command("page.restore_revision", revision=4, target_revision=2,
                                             command_id="rst2", request_key="rrst2"))
        self.assertEqual((5, 2), (again["details"]["revision"], again["details"]["restored_from"]))
        self.assertEqual(stored[2], world.host.fetch_file("client-a", "run-a", again["details"]["html_file"]))
        history = world.handle(fx.read_command("page.history", command_id="h1", request_key="rh1"))
        self.assertEqual([5, 4, 3, 2, 1], [entry["revision"] for entry in history["details"]["entries"]])
        self.assertIn("Restored revision 2 as revision 5", history["details"]["entries"][0]["description"])
        self.assertIn("Restored revision 1 as revision 4", history["details"]["entries"][1]["description"])
        release = world.store.find("client-a", "release")[-1]
        self.assertEqual(("restored", 4, 5), (release["state"], release["expected_version"], release["observed_version"]))

    def test_restore_refuses_a_target_not_in_the_list_and_writes_nothing(self):
        world, _files, _stored = self.three()
        events_before = copy.deepcopy(world.store.events("client-a", "run-a"))
        releases_before = copy.deepcopy(world.store.find("client-a", "release"))
        answer = world.handle(fx.move_command("page.restore_revision", revision=3, target_revision=99,
                                              command_id="bad-99", request_key="rbad-99"))
        self.assertEqual(("refused", "invalid_input", "never"), (answer["state"], answer["failure_code"], answer["retry"]))
        with self.assertRaises(records.ContractError):
            world.handle(fx.move_command("page.restore_revision", revision=3, target_revision=0))
        self.assertEqual(events_before, world.store.events("client-a", "run-a"))
        self.assertEqual(releases_before, world.store.find("client-a", "release"))
        self.assertEqual(3, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])

    def test_restore_whose_target_file_is_missing_is_refused_and_writes_nothing(self):
        world, _files, _stored = self.three()
        (Path(world.folder) / "runs" / "client-a" / "run-a" / "solo" / "A" / "r1.html").unlink()
        releases_before = copy.deepcopy(world.store.find("client-a", "release"))
        answer = world.handle(fx.move_command("page.restore_revision", revision=3, target_revision=1))
        self.assertEqual(("refused", "missing_prerequisite", "never"),
                         (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertEqual(3, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])
        self.assertEqual(releases_before, world.store.find("client-a", "release"))

    def test_restore_after_an_undo_ends_the_redo_line(self):
        world, _files, stored = self.three()
        undone = world.handle(fx.move_command("page.undo_revision", revision=3, command_id="u1", request_key="ru1"))
        self.assertEqual("done", undone["state"], undone["message"])
        restored = world.handle(fx.move_command("page.restore_revision", revision=4, target_revision=2,
                                                command_id="rst1", request_key="rrst1"))
        self.assertEqual("done", restored["state"], restored["message"])
        self.assertEqual(stored[2], world.host.fetch_file("client-a", "run-a", restored["details"]["html_file"]))
        redo = world.handle(fx.move_command("page.redo_revision", revision=5, command_id="d1", request_key="rd1"))
        self.assertEqual(("refused", "invalid_input"), (redo["state"], redo["failure_code"]))
        history = world.handle(fx.read_command("page.history"))
        self.assertEqual([5, 4, 3, 2, 1], [entry["revision"] for entry in history["details"]["entries"]])


class TestVersionsF69A4(unittest.TestCase):
    def world_with_versions(self, *, approval_status="pending", publish_a=True, publish_b=False, state="published",
                            experiment_page="solo", approval_page="run-a:solo:A"):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1, version="A")
        fx.add_revision(world, fx.OTHER_PAGE, revision=2, version="A", undo_point=1)
        version_b = copy.deepcopy(fx.tables.examples()["shapes"]["version_b_record"])
        fx.add_revision(world, fx.VERSION_B_PAGE, revision=1, version="B", version_b=version_b)
        versions = [{"version": "A", "revision": 1, "page_id": "page-1" if publish_a else None}]
        if publish_b:
            versions.append({"version": "B", "revision": 1, "page_id": "page-2"})
        fx.add_destination(world, pages=[{"page_key": "solo", "address": "https://www.example.com/solo",
                                          "rules": {"audience_tag": "solo"}, "state": state, "versions": versions}])
        if publish_a:
            fx.add_publish(world, version="A", revision=1, page_id="page-1", published=True)
        if publish_b:
            fx.add_publish(world, version="B", revision=1, page_id="page-2", published=True)
        fx.add_experiment(world, "experiment-1", page_key=experiment_page, baseline_revision=1, challenger_revision=1)
        world.approval_id = fx.add_approval(world, page_id=approval_page, revision=2, status=approval_status,
                                            audience="solo owners")
        return world

    def test_versions_list_gives_each_version_exactly_one_tag_that_agrees_with_experiment_and_approval(self):
        world = self.world_with_versions()
        answer = world.handle(fx.read_command("page.versions", origin={"door": "app", "ref": "studio:chat-1"}))
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(answer, records.check("result", answer))
        payload = answer["details"]
        fx.check_versions_list(payload)
        self.assertEqual("run-a:solo:A", payload["page"])
        self.assertEqual([
            {"version_id": "version_a", "version_name": "Version A", "tag": "original", "revision": 1, "live": True},
            {"version_id": "version_b", "version_name": "Version B", "tag": "test", "revision": 1, "live": False},
            {"version_id": world.approval_id, "version_name": "Draft for solo owners", "tag": "waiting_for_yes",
             "revision": 2, "live": False},
        ], payload["versions"])
        for version in payload["versions"]:
            self.assertIn(version["tag"], ("original", "test", "waiting_for_yes"))
        card = fx.app_cards(world, "versions_list")[0]
        self.assertEqual(payload, card["content"])
        self.assertEqual({"door": "app", "ref": "studio:chat-1"}, card["origin"])
        self.assertEqual({"kind": "page", "id": "run-a:solo:A"}, card["record"])

    def test_a_decided_approval_is_not_waiting_for_yes(self):
        for status in ("approved", "revoked", "changes_requested", "superseded"):
            world = self.world_with_versions(approval_status=status)
            payload = world.handle(fx.read_command("page.versions"))["details"]
            fx.check_versions_list(payload)
            self.assertEqual([("original", 2, True), ("test", 1, False)],
                             [(v["tag"], v["revision"], v["live"]) for v in payload["versions"]], status)

    def test_versions_list_marks_both_live_versions_and_takes_nothing_from_another_page(self):
        world = self.world_with_versions(publish_b=True)
        payload = world.handle(fx.read_command("page.versions"))["details"]
        self.assertEqual([("original", True), ("test", True), ("waiting_for_yes", False)],
                         [(v["tag"], v["live"]) for v in payload["versions"]])
        other = fx.World(self)
        fx.add_revision(other, fx.SAVED_PAGE, revision=1, version="A")
        fx.add_experiment(other, "experiment-1", page_key="creators", baseline_revision=1, challenger_revision=1)
        fx.add_approval(other, page_id="run-a:creators:A", revision=2)
        other_payload = other.handle(fx.read_command("page.versions"))["details"]
        self.assertEqual([("original", False)], [(v["tag"], v["live"]) for v in other_payload["versions"]])

    def test_a_version_whose_only_revision_waits_for_a_yes_is_listed_once(self):
        version_b = copy.deepcopy(fx.tables.examples()["shapes"]["version_b_record"])
        for letter in ("A", "B"):
            world = fx.World(self)
            fx.add_revision(world, fx.SAVED_PAGE, revision=1)
            if letter == "B":
                fx.add_revision(world, fx.VERSION_B_PAGE, revision=1, version="B", version_b=version_b)
            fx.add_approval(world, page_id=f"run-a:solo:{letter}", revision=1)
            payload = world.handle(fx.read_command("page.versions"))["details"]
            waiting = [(f"version_{letter.lower()}", "waiting_for_yes", 1)]
            self.assertEqual(waiting if letter == "A" else [("version_a", "original", 1), *waiting],
                             [(v["version_id"], v["tag"], v["revision"]) for v in payload["versions"]])

    def test_an_approval_command_center_cannot_be_asked_about_is_said_not_hidden(self):
        world = self.world_with_versions()
        world.host.inbox.requests.clear()
        answer = world.handle(fx.read_command("page.versions"))
        self.assertEqual(["original", "test"], [v["tag"] for v in answer["details"]["versions"]])
        self.assertIn("1 publish request could not be read", answer["message"])

    def test_versions_list_refuses_an_unknown_page_or_another_client(self):
        world = self.world_with_versions()
        other = world.handle(fx.read_command("page.versions", client_id="client-b"))
        self.assertEqual(("refused", "missing_prerequisite"), (other["state"], other["failure_code"]))
        unknown = world.handle(fx.read_command("page.versions", page="run-a:missing:A"))
        self.assertEqual(("refused", "missing_prerequisite"), (unknown["state"], unknown["failure_code"]))
        self.assertEqual([], fx.app_cards(world, "versions_list"))


class TestLiveUntouchedF69A5(unittest.TestCase):
    def test_no_history_command_changes_what_is_live(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        world.base.handle(fx.change_command(revision=2, old_text="Join Thursday night", new_text="Save your seat",
                                            command_id="c2", request_key="r2"))
        fx.add_publish(world, version="A", revision=1, page_id="page-1", published=True)
        fx.add_destination(world, pages=[{"page_key": "solo", "address": "https://www.example.com/solo", "rules": {},
                                          "state": "published",
                                          "versions": [{"version": "A", "revision": 1, "page_id": "page-1"}]}])
        skills_checked = len(world.skill.checked)
        live_before = {
            "destination": copy.deepcopy(world.store.get("client-a", "destination", "destination-1")),
            "publishes": copy.deepcopy(world.store.find("client-a", "skill06_publish", run_id="run-a")),
            "versions": [(v["version_id"], v["tag"], v["live"])
                         for v in world.handle(fx.read_command("page.versions"))["details"]["versions"] if v["live"]],
        }
        self.assertEqual([("version_a", "original", True)], live_before["versions"])
        undone = world.handle(fx.move_command("page.undo_revision", revision=3, command_id="u1", request_key="ru1"))
        redone = world.handle(fx.move_command("page.redo_revision", revision=4, command_id="d1", request_key="rd1"))
        restored = world.handle(fx.move_command("page.restore_revision", revision=5, target_revision=1,
                                                command_id="rst1", request_key="rrst1"))
        world.handle(fx.read_command("page.history"))
        world.handle(fx.read_command("page.versions"))
        for answer in (undone, redone, restored):
            self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual(6, world.store.get("client-a", "page_revision", "run-a:solo:A")["revision"])
        self.assertEqual(live_before["destination"],
                         world.store.get("client-a", "destination", "destination-1"))
        self.assertEqual(live_before["publishes"],
                         world.store.find("client-a", "skill06_publish", run_id="run-a"))
        live_after = [(v["version_id"], v["tag"], v["live"])
                      for v in world.handle(fx.read_command("page.versions", command_id="v2", request_key="rv2")
                                            )["details"]["versions"] if v["live"]]
        self.assertEqual(live_before["versions"], live_after)
        publish = world.store.get("client-a", "skill06_publish", "run-a:solo:A:r1")["body"]
        self.assertEqual((1, "page-1", True, "https://www.example.com/solo"),
                         (publish["revision"], publish["page_id"], publish["published"], publish["address"]))
        for kind in ("skill06_current", "skill06_install"):
            self.assertEqual([], world.store.find("client-a", kind))
        self.assertEqual(skills_checked, len(world.skill.checked), "no page check or model call by F69")
        self.assertEqual(([], [], {}), (world.host.children, world.host.workers, world.host.messages))


class TestF64ContractAndDispatcher(unittest.TestCase):
    def test_the_five_commands_register_with_f66s_dispatcher_and_return_checked_results(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        world.base.handle(fx.change_command(old_text="Start today", new_text="Join Thursday night"))
        dispatcher = fx.stand_ins.DispatcherStandIn(world.store, now=world.clock)
        world.history.register(dispatcher)
        for action in world.history.ACTIONS:
            self.assertIn(action, dispatcher.no_model_commands())
        with self.assertRaises(Conflict):
            world.history.register(dispatcher)
        undone = dispatcher.submit(fx.move_command("page.undo_revision", revision=2, command_id="d-undo",
                                                   request_key="rd-undo"))
        self.assertEqual(undone, records.check("result", undone))
        self.assertEqual(("done", 3), (undone["state"], undone["details"]["revision"]))
        history = dispatcher.submit(fx.read_command("page.history", command_id="d-hist", request_key="rd-hist",
                                                    expected_revision=3))
        self.assertEqual("done", history["state"], history["message"])
        fx.check_history_list(history["details"])
        self.assertEqual([3, 2, 1], [entry["revision"] for entry in history["details"]["entries"]])
        with self.assertRaises(records.ContractError):
            dispatcher.submit(fx.make_command("page.history", {"page": "run-a:solo:A", "extra": 1},
                                              expected_revision=3))
        unknown = dispatcher.submit(fx.make_command("page.unknown", {"page": "run-a:solo:A"}, expected_revision=3))
        self.assertEqual(("refused", "unsupported"), (unknown["state"], unknown["failure_code"]))

    def test_read_cards_carry_the_f64_payloads_and_origin_is_copied_unchanged(self):
        world = fx.World(self)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        fx.emit_page_card(world, "run-a:solo:A", 1, lines=["Started."], at="2026-12-22T14:10:00Z")
        with_origin = world.handle(fx.read_command("page.history", origin={"door": "app", "ref": "studio:chat-1"}))
        card = fx.app_cards(world, "history_list")[0]
        self.assertEqual("history_list", card["card_kind"])
        self.assertEqual(with_origin["details"], card["content"])
        self.assertEqual({"door": "app", "ref": "studio:chat-1"}, card["origin"])
        self.assertEqual({"kind": "page", "id": "run-a:solo:A"}, card["record"])
        self.assertEqual(("done", [], []), (card["state"], card["pictures"], card["next_actions"]))
        no_origin = world.handle(fx.read_command("page.versions"))
        versions_card = fx.app_cards(world, "versions_list")[0]
        self.assertNotIn("origin", versions_card)
        self.assertEqual(no_origin["details"], versions_card["content"])

    def test_a_store_whose_emit_refuses_the_card_makes_page_history_raise(self):
        class RejectingStore(fx.stand_ins.StoreStandIn):
            def emit(self, event):
                if event.get("card_kind") in fx.APP_CARD_KINDS:
                    raise records.ContractError("card_event", [])
                return super().emit(event)

        world = fx.World(self)
        world.store = RejectingStore(host=world.host, now=world.clock)
        world.history = PageHistory(world.store, world.host, world.clock)
        fx.add_revision(world, fx.SAVED_PAGE, revision=1)
        fx.emit_page_card(world, "run-a:solo:A", 1, lines=["Started."], at="2026-12-22T14:10:00Z")
        with self.assertRaises(records.ContractError):
            world.handle(fx.read_command("page.history"))

    def test_unknown_action_and_other_modules_action_are_refused_unsupported(self):
        world = fx.World(self)
        other = world.handle(fx.make_command("page.explode", {"page": "run-a:solo:A"}))
        self.assertEqual(("refused", "unsupported"), (other["state"], other["failure_code"]))
        self.assertTrue(other["recovery_action"])
        self.assertEqual([], fx.app_cards(world))


if __name__ == "__main__":
    unittest.main()
