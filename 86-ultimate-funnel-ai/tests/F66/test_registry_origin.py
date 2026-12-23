"""F66-A1, A2, A3, A4: studio command registry, pending-commands parity, origin tag, phase-one rows."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f66_fixtures as fx  # noqa: E402
from ufa.campaign.commands import Dispatcher  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.studio.blocks import Blocks  # noqa: E402
from ufa.studio.blocks.document import block_map  # noqa: E402
from ufa.studio.history import PageHistory  # noqa: E402
from ufa.studio.registry import Command, declared_commands  # noqa: E402

PAGE = fx.PAGE


class TestA1RegistryRunsFromEveryDoor(fx.World):
    def setUp(self):
        super().setUp()
        self.add_page()
        self.dispatcher = self.start(studio=[Blocks(self.store, self.host, self.now)])

    def block_map_command(self, number=1, **more):
        return fx.make_command("page.block_map", {"page": PAGE, "revision": 1}, target={"kind": "page", "id": PAGE},
                               number=number, expected_revision=1, **more)

    def test_a_command_registered_under_the_studio_folder_runs_from_chat_the_command_line_and_a_queued_action(self):
        asked = self.block_map_command(1, source_channel="chat")
        from_chat = self.dispatcher.submit(asked)
        self.assertEqual("done", from_chat["state"], from_chat["message"])
        self.assertEqual(block_map(fx.HTML, PAGE, 1), from_chat["details"])

        from_line = self.dispatcher.submit({**asked, "source_channel": "command_line"})
        self.assertEqual(from_chat, from_line)

        self.pending = [{**asked, "source_channel": "command_center"}]
        from_queue = fx.run_pending(self.dispatcher, "client-a")
        self.assertEqual([from_chat], from_queue)
        self.assertEqual(1, len([e for e in self.events("card") if e["card_kind"] == "page"]), "the handler ran once")
        self.assertIn("page.block_map", self.dispatcher.no_model_commands())
        self.assertEqual(([], [], {}), (self.host.children, self.host.workers, self.host.messages))

    def test_a_queued_action_alone_runs_the_registered_studio_command_with_no_model_call(self):
        asked = self.block_map_command(2, request_key="request-2", command_id="command-2", source_channel="command_center")
        self.pending = [asked]
        results = fx.run_pending(self.dispatcher, "client-a")
        self.assertEqual(["page.block_map"], [r["action"] for r in results])
        self.assertEqual("done", results[0]["state"], results[0]["message"])
        self.assertEqual(block_map(fx.HTML, PAGE, 1), results[0]["details"])
        self.assertEqual(1, len(self.events("card")))
        self.assertEqual(([], [], {}), (self.host.children, self.host.workers, self.host.messages), "no model call")


class TestA1Unregistered(fx.World):
    def test_an_unregistered_name_is_refused_with_a_reason_and_nothing_is_written(self):
        asked = fx.make_command("page.dream", {}, target={"kind": "page", "id": PAGE})
        answer = self.dispatcher.submit(asked)
        self.assertEqual(("refused", "unsupported"), (answer["state"], answer["failure_code"]))
        self.assertIn("do not know how to do that", answer["message"])
        self.assertEqual([], self.store.find("client-a", "page_revision"))
        self.assertEqual([], self.store.find("client-a", "release"))
        self.assertEqual([], self.store.find("client-a", "media_upload"))
        self.assertEqual([], self.store.jobs("client-a", "run-a"))
        self.assertIsNone(self.store.result_of("client-a", "request-1"), "no command was begun")
        self.assertEqual(1, self.store.get("client-a", "campaign", "run-a")["revision"])
        self.assertNotIn("page.dream", self.dispatcher.no_model_commands())


class TestRegistryModuleDeclarations(fx.World):
    def test_a_studio_module_with_a_register_method_is_picked_up_and_its_read_card_validates(self):
        self.add_page()
        self.add_page_card()
        self.dispatcher = self.start(studio=[PageHistory(self.store, self.host, self.now)])
        for action in ("page.history", "page.versions", "page.undo_revision", "page.redo_revision", "page.restore_revision"):
            self.assertIn(action, self.dispatcher.no_model_commands())
        asked = fx.make_command("page.history", {"page": PAGE}, target={"kind": "page", "id": PAGE}, number=7,
                                expected_revision=1, origin=fx.APP)
        seen = len(self.events())
        answer = self.dispatcher.submit(asked)
        self.assertEqual("done", answer["state"], answer["message"])
        events = self.events()[seen:]
        cards = [e for e in events if e["event_type"] == "card"]
        self.assertEqual(["history_list"], [c["card_kind"] for c in cards])
        self.assertEqual(fx.APP, cards[0]["origin"])
        self.assertEqual(answer["details"], cards[0]["content"])
        self.assertEqual({"page", "entries"}, set(cards[0]["content"]))
        self.assertTrue(all(e.get("origin") == fx.APP for e in events if e["event_type"] in ("step", "card")))


class MappingCommands:
    """A studio module declaring its commands in the advertised COMMANDS mapping form."""

    module = "mapping"
    SCHEMA = {"type": "object", "additionalProperties": False, "required": [], "properties": {}}

    def __init__(self, now):
        self.now = now
        self.handled = []
        self.COMMANDS = {
            "page.tuple_note": (self.SCHEMA, self.handle, True),
            "page.command_note": Command("ignored", self.SCHEMA, self.handle, True),
            "page.dict_note": {"inputs": self.SCHEMA, "handler": self.handle, "no_model": True},
        }

    def handle(self, command):
        records.check("command", command)
        self.handled.append(command["action"])
        return records.result_for(command, "done", f"Noted {command['action']}.", records.time_text(self.now()),
                                  details={"action": command["action"]})


class TestRegistryMappingDeclaration(fx.World):
    def setUp(self):
        super().setUp()
        self.module = MappingCommands(self.now)
        self.dispatcher = self.start(studio=[self.module])

    def test_a_commands_mapping_keeps_each_key_for_tuple_command_and_dict_values(self):
        declared = declared_commands(self.module)
        self.assertEqual(["page.tuple_note", "page.command_note", "page.dict_note"], [c.name for c in declared])
        self.assertEqual({self.module.SCHEMA["type"]}, {c.inputs["type"] for c in declared})
        self.assertTrue(all(c.no_model for c in declared))
        self.assertTrue({"page.tuple_note", "page.command_note", "page.dict_note"}.issubset(
            self.dispatcher.no_model_commands()))

    def test_a_command_declared_as_a_mapping_runs_from_chat_and_through_the_queued_script(self):
        asked = fx.make_command("page.tuple_note", {}, target={"kind": "campaign", "id": "run-a"}, number=1,
                                expected_revision=1, source_channel="chat")
        from_chat = self.dispatcher.submit(asked)
        self.assertEqual("done", from_chat["state"], from_chat["message"])
        self.assertEqual({"action": "page.tuple_note"}, from_chat["details"])

        self.pending = [fx.make_command("page.tuple_note", {}, target={"kind": "campaign", "id": "run-a"}, number=2,
                                        expected_revision=1, source_channel="command_center")]
        from_queue = fx.run_pending(self.dispatcher, "client-a")
        self.assertEqual(["page.tuple_note"], [r["action"] for r in from_queue])
        self.assertEqual("done", from_queue[0]["state"], from_queue[0]["message"])
        self.assertEqual({"action": "page.tuple_note"}, from_queue[0]["details"])
        self.assertEqual(["page.tuple_note", "page.tuple_note"], self.module.handled, "each door ran the handler once")
        self.assertEqual(([], [], {}), (self.host.children, self.host.workers, self.host.messages), "no model call")


class TestA2PendingCommands(fx.World):
    def test_pending_runs_phase_one_five_and_a_registered_no_model_command_refuses_model_work_and_never_repeats(self):
        self.add_page()
        self.add_page_card()
        self.dispatcher = self.start(studio=[PageHistory(self.store, self.host, self.now)])
        report = fx.shape("approval_request", kind="report_delivery", action="report.send",
                          object={"kind": "report", "id": "report-1", "revision": 1})
        self.store.put("report", fx.example("report"))
        self.approvals.plant(fx.shape("approval", approval_id="approval-9", request=report))
        act = fx.command("approval.act", 5, inputs={"approval_id": "approval-9"}, target={"kind": "approval", "id": "approval-9"})
        history = fx.make_command("page.history", {"page": PAGE}, target={"kind": "page", "id": PAGE}, number=60,
                                  request_key="request-60", command_id="command-60", expected_revision=1,
                                  source_channel="command_center", origin=fx.CHAT)
        queued = [fx.command("campaign.set_mode", 1),
                  fx.command("page.change_text", 2, expected_revision=1),
                  fx.command("page.undo", 3, expected_revision=1),
                  fx.command("approval.ask", 4, expected_revision=1),
                  act, history, fx.command("ads.write", 6)]
        self.pending = [{**item, "source_channel": "command_center"} for item in queued]

        results = fx.run_pending(self.dispatcher, "client-a")
        self.assertEqual(["campaign.set_mode", "page.change_text", "page.undo", "approval.ask", "approval.act",
                          "page.history", "ads.write"], [r["action"] for r in results])
        self.assertEqual(["done"] * 6 + ["refused"], [r["state"] for r in results])
        self.assertIn("work for the agent", results[-1]["message"])
        self.assertEqual(["page.change_text", "page.undo", "report.send"],
                         [c["action"] for m in self.modules.values() for c in m.handled])
        self.assertTrue(set(tables.no_model_actions()).issubset(self.dispatcher.no_model_commands()))
        self.assertEqual(([], [], {}), (self.host.children, self.host.workers, self.host.messages), "no model call")

        cards = [e for e in self.events("card") if e["card_kind"] == "history_list"]
        self.assertEqual(1, len(cards))
        self.assertEqual(fx.CHAT, cards[0]["origin"])
        self.assertEqual(results[5]["details"], cards[0]["content"])
        ended = [e for e in self.events("step") if e.get("command_id") == "command-60"]
        self.assertTrue(ended and all(e["origin"] == fx.CHAT for e in ended))
        self.assertEqual("done", [e for e in ended if "command_outcome" in e][0]["command_outcome"])

        before = (self.events(), results[5]["details"])
        self.assertEqual([], fx.run_pending(self.dispatcher, "client-a"), "nothing is done twice")
        self.assertEqual(before, (self.events(), results[5]["details"]))
        self.assertEqual(["page.change_text", "page.undo", "report.send"], [c["action"] for m in self.modules.values() for c in m.handled])
        self.assertEqual(1, len([e for e in self.events("card") if e["card_kind"] == "history_list"]))


class TestA3OriginTag(fx.World):
    def setUp(self):
        super().setUp()
        self.add_page()
        self.dispatcher = self.start(studio=[Blocks(self.store, self.host, self.now)])

    def ask(self, origin):
        more = {"origin": origin} if origin is not None else {}
        asked = fx.make_command("page.block_map", {"page": PAGE, "revision": 1}, target={"kind": "page", "id": PAGE},
                                number=1, expected_revision=1, **more)
        answer = self.dispatcher.submit(asked)
        self.assertEqual("done", answer["state"], answer["message"])
        return answer

    def test_the_origin_appears_unchanged_on_each_step_and_card_event(self):
        self.ask(fx.APP)
        events = self.events()
        self.assertTrue(any(e["event_type"] == "step" for e in events))
        self.assertTrue(any(e["event_type"] == "card" for e in events))
        self.assertTrue(all(e.get("origin") == fx.APP for e in events), [e["event_type"] for e in events])
        self.assertEqual([fx.APP], [e["origin"] for e in events if e["event_type"] == "card"])

    def test_without_an_origin_the_events_are_exactly_phase_one_bytes(self):
        self.ask(None)
        first = records.canonical(self.events())
        self.assertNotIn('"origin"', first)
        self.assertTrue(all(e["event_type"] in ("step", "card") for e in self.events()))
        self.assertEqual({"step_event", "card_event"}, {records.event_kind(e) for e in self.events()})

        self.setUp()  # a second identical run from the same starting state
        self.ask(None)
        self.assertEqual(first, records.canonical(self.events()), "the same run gives byte-for-byte the same events")

        self.setUp()  # phase one's own command and dispatcher, with no studio module
        answer = self.do("page.undo", 1, expected_revision=1)
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertNotIn('"origin"', records.canonical(self.events()))
        self.assertEqual({"step_event"}, {records.event_kind(e) for e in self.events()})


class TestA4PhaseOneStillPasses(fx.World):
    def test_the_default_dispatcher_still_has_only_phase_ones_five_no_model_commands(self):
        self.assertEqual(set(tables.no_model_actions()), set(Dispatcher(self.store, self.now).no_model_commands()))
        self.assertEqual({"campaign.set_mode", "page.change_text", "page.undo", "approval.ask", "approval.act"},
                         set(self.dispatcher.no_model_commands()))

    def test_phase_one_own_events_are_unchanged_without_an_origin(self):
        answer = self.do("campaign.set_mode", 1)
        self.assertEqual("done", answer["state"], answer["message"])
        steps = self.events("step")
        self.assertEqual([(f"{tables.actions()['campaign.set_mode']['words']}: started.", None), (answer["message"], None)],
                         [(e["line"], e.get("origin")) for e in steps])
        mode = self.events("mode")
        self.assertEqual([{"working_mode": "drive_it_myself"}], [e["body"] for e in mode])
        self.assertNotIn("origin", mode[0])


if __name__ == "__main__":
    fx.unittest.main()
