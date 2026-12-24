"""F09-A4, F09-A9, F09-A2 at the door, and the frozen DispatcherContract."""
import contextlib
import io
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from world import CHAT, OWNER, World, command, example, records, shape, stand_ins, tables, unittest  # noqa: E402

from ufa.campaign.commands import Dispatcher, command_for, corrected, understood  # noqa: E402
from ufa.campaign.commands.events import INSTRUCTION, STEP_OF  # noqa: E402
from ufa.campaign.commands.pending import main, run_pending  # noqa: E402
from ufa.core.contracts import contract_tests, validate  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, NotAvailable  # noqa: E402

FIVE = ("campaign.set_mode", "page.change_text", "page.undo", "approval.ask", "approval.act")


class TestDispatcherContract(contract_tests.CONTRACT_TESTS["dispatcher"], unittest.TestCase):
    def make(self, store, now):
        return Dispatcher(store, now, modules=[stand_ins.ModuleStandIn("history", now=now), stand_ins.ApprovalsStandIn(now=now)])


class TestDoors(World):
    def test_a4_three_doors_reach_one_dispatcher_and_get_one_result(self):
        first = self.do("page.undo", source_channel="chat")
        self.assertEqual(first, self.do("page.undo", source_channel="command_line", command_id="command-2"))
        self.pending = [command("page.undo", source_channel="command_center", command_id="command-3")]
        self.assertEqual([first], run_pending(self.dispatcher, "client-a"))
        self.assertEqual(["page.undo"], self.handled(), "done once")

    def test_voice_typing_and_a_button_are_the_same_command_at_the_same_revision(self):
        def ask(channel, **what):
            return command_for(self.store, "client-a", "run-a", binding_id="binding-a", principal=OWNER, source_channel=channel, request_key="one", **what)
        spoken, typed = ask("chat", said="Let me drive!"), ask("command_line", said=" let me  drive")
        button = ask("command_center", action="campaign.set_mode", inputs={"working_mode": "drive_it_myself"}, seen_revision=1)
        self.assertEqual(1, len({records.payload_digest(c) for c in (spoken, typed, button)}))
        results = [self.dispatcher.submit(c) for c in (spoken, typed, button)]
        self.assertEqual([results[0]] * 3, results)
        self.assertEqual(2, self.campaign()["revision"])
        self.assertIsNone(ask("chat", said="make the headline warmer"), "other words are the agent's to work out")
        self.assertEqual("campaign.stop", understood("STOP.")[0])

    def test_a2_corrected_inputs_carry_no_old_yes_and_the_old_key_takes_no_new_inputs(self):
        self.approvals.plant(shape("approval"))
        first = command("page.publish", approval_refs=["approval-1"])
        fixed = corrected(self.store, first, {**first["inputs"], "page_id": "page-9"}, "request-2")
        self.assertEqual([], fixed["approval_refs"])
        result = self.dispatcher.submit(fixed)
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.do("page.undo")
        changed = command("page.undo", command_id="command-9")
        changed["inputs"]["undo_point"] = 2
        self.assertEqual("conflict", self.dispatcher.submit(changed)["failure_code"])
        self.assertEqual(["page.undo"], self.handled())

    def test_a_command_for_another_account_does_nothing_and_says_nothing(self):
        for field in ("workspace_id", "location_id"):
            result = self.dispatcher.submit(command("page.undo", **{field: "elsewhere"}))
            self.assertEqual(("refused", "conflict"), (result["state"], result["failure_code"]))
        self.assertEqual(([], []), (self.handled(), self.events()))

    def test_a_handler_that_breaks_is_unknown_and_never_run_again(self):
        ran = []

        def breaks(asked):
            ran.append(asked["command_id"])
            raise KeyError("the private detail")
        self.dispatcher.register("sample.wave", {"type": "object"}, breaks)
        for _ in range(2):
            self.do("sample.wave", state="unknown")
        self.assertEqual(["command-1"], ran)
        self.assertNotIn("the private detail", str(self.events()))


class TestPendingCommands(World):
    def queue(self, *commands):
        self.pending = [{**c, "source_channel": "command_center"} for c in commands]

    def outcomes(self):
        return {e["command_id"]: e["command_outcome"] for e in self.events() if "command_id" in e}

    def test_a4_it_runs_the_five_and_refuses_the_rest_with_no_model_and_never_twice(self):
        report = shape("approval_request", kind="report_delivery", action="report.send", object={"kind": "report", "id": "report-1", "revision": 1})
        self.store.put("report", example("report"))
        self.approvals.plant(shape("approval", approval_id="approval-9", request=report))
        act = command("approval.act", 5, inputs={"approval_id": "approval-9"}, target={"kind": "approval", "id": "approval-9"})
        self.queue(command("campaign.set_mode", 1), command("page.change_text", 2), command("page.undo", 3), command("approval.ask", 4), act,
                   command("ads.write", 6))
        results = run_pending(self.dispatcher, "client-a")
        self.assertEqual([*FIVE, "ads.write"], [r["action"] for r in results])
        self.assertEqual(["done"] * 5 + ["refused"], [r["state"] for r in results])
        self.assertIn("work for the agent", results[-1]["message"])
        self.assertEqual({**{f"command-{n}": "done" for n in range(1, 6)}, "command-6": "refused"}, self.outcomes())
        self.assertIn("work for the agent", [e["line"] for e in self.events() if e.get("command_id") == "command-6"][0])
        self.assertEqual(["page.change_text", "page.undo", "report.send"], self.handled())
        self.assertEqual("pending", self.approvals.read("client-a", "approval-2")["status"])
        before = self.events()
        self.assertEqual(before, self.host.sent, "everything was delivered")
        self.assertEqual([], run_pending(self.dispatcher, "client-a"), "Command Center may still list them; they are not done again")
        self.assertEqual((before, 3), (self.events(), len(self.handled())))
        self.assertEqual([], self.host.children)

    def test_a4_an_unknown_outcome_is_not_reported_as_done_or_refused(self):
        self.modules["history"].world = "no_answer"
        self.queue(command("page.undo"))
        for _ in range(2):
            self.assertEqual("unknown", run_pending(self.dispatcher, "client-a")[0]["state"])
        self.assertEqual((["page.undo"], {}), (self.handled(), self.outcomes()))
        self.store.finish_command(records.result_for(command("page.undo"), "done", "It did arrive.", records.time_text(self.now()),
                                                     details=tables.actions()["page.undo"]["example"]["outputs"]))
        run_pending(self.dispatcher, "client-a")
        self.assertEqual((["page.undo"], {"command-1": "done"}), (self.handled(), self.outcomes()))

    def test_a4_broken_stale_and_foreign_commands_do_not_stop_the_others(self):
        self.store.put("campaign", example("campaign", revision=2))
        self.queue(command("campaign.set_mode", 1), command("page.undo", 2, client_id="client-b"), command("page.undo", 3))
        self.assertEqual(["stale_revision", None], [r["failure_code"] for r in run_pending(self.dispatcher, "client-a")])
        self.assertEqual({"command-1": "refused", "command-3": "done"}, self.outcomes())

    def test_a4_a_yes_is_carried_out_once_and_only_when_it_is_a_current_yes_for_this(self):
        page = stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A")
        self.store.put("page_revision", page)
        self.store.put("destination", example("destination"))
        self.approvals.plant(shape("approval", status="pending", decided_by=None, decided_at=None, decided_in=None))
        self.assertEqual("not_authorized", self.do("approval.act", 1, state="refused")["failure_code"])
        self.approvals.owner_decides("client-a", "approval-1", "approved")
        done = self.do("approval.act", 2)
        self.assertEqual(done["details"], {**self.do("approval.act", 3)["details"]})
        self.assertEqual(["page.publish"], self.handled(), "one yes, one publish")
        sent = self.modules["skill06"].handled[0]
        self.assertEqual((["approval-1"], {"page_key": "solo", "version": "A", "revision": 1, "page_id": "page-1"}), (sent["approval_refs"], sent["inputs"]))

    def test_a_yes_for_an_installed_page_reads_its_id_from_the_install(self):
        destination = example("destination")
        for page in destination["pages"]:
            for version in page["versions"]:
                version["page_id"] = None  # as an install leaves it
        self.store.put("destination", destination)
        self.store.put("page_revision", stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A"))
        self.approvals.plant(shape("approval"))
        installed = {"page_id": "page-7", "page_revision": 2}  # another revision stands in the account than the one the owner saw
        self.store.put("skill06_current", stand_ins.stored("skill06_current", installed, record_id="run-a:solo:A"))
        self.assertIn("The yes does not say: page_id", self.do("approval.act", 1, state="refused")["message"])
        self.store.put("skill06_current", stand_ins.stored("skill06_current", {**installed, "page_revision": 1}, record_id="run-a:solo:A", revision=2))
        self.do("approval.act", 2)
        self.assertEqual("page-7", self.modules["skill06"].handled[0]["inputs"]["page_id"])

    def test_a_yes_whose_read_failed_as_it_was_carried_out_is_tried_again_and_done_once(self):
        self.store.put("page_revision", stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A"))
        self.store.put("destination", example("destination"))
        self.approvals.plant(shape("approval"))
        with mock.patch.dict(self.dispatcher._handlers, {"page.publish": mock.Mock(side_effect=NotAvailable("The owner's answer could not be read."))}):
            for number in (1, 2):
                self.assertEqual("unavailable", self.do("approval.act", number, state="refused")["failure_code"])
        for number in (3, 4):
            self.do("approval.act", number)
        self.assertEqual(["page.publish"], self.handled(), "one yes, one publish")

    def test_a2_a_new_page_version_or_a_late_moment_ends_the_old_yes(self):
        self.store.put("destination", example("destination"))
        for revision in (1, 2):
            self.store.put("page_revision", stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A", revision=revision))
        self.approvals.plant(shape("approval"))
        self.assertEqual("stale_revision", self.do("approval.act", 1, state="refused")["failure_code"])
        self.now.forward(60 * 60 * 24 * 30)
        self.assertEqual("not_authorized", self.do("approval.act", 2, state="refused")["failure_code"])
        self.assertEqual([], self.handled())

    def test_a_yes_that_does_not_say_everything_is_left_to_the_agent(self):
        ads = shape("approval_request", kind="paid_launch", action="split.finish", object={"kind": "experiment", "id": "experiment-1", "revision": 1})
        self.approvals.plant(shape("approval", request=ads))
        self.start(modules=[self.approvals, stand_ins.ModuleStandIn("split", now=self.now)])
        result = self.do("approval.act", state="refused")
        self.assertIn("keep", result["message"])

    def test_a4_a_due_step_that_is_not_one_of_the_five_is_refused_not_run(self):
        self.orders.queue_step(example("campaign"), "ads.write", "ads.write", {"ad_set_id": "ads-1"}, doer="no_model", origin={"door": "chat"})
        results = run_pending(self.dispatcher, "client-a")
        self.assertEqual([("ads.write", "refused", "unsupported")], [(r["action"], r["state"], r["failure_code"]) for r in results])
        self.assertEqual(([], "failed"), (self.handled(), self.jobs()[0]["state"]))

    def test_the_script_says_when_nothing_is_wired_and_prints_no_words_of_the_client(self):
        # None makes the import raise ModuleNotFoundError: a machine without F60's composition.
        with mock.patch.dict(sys.modules, {"ufa.campaign.composition": None}), \
                contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(3, main(["--client", "client-a"]))
        self.assertIn("not wired", said.getvalue())
        self.assertNotIn("client-a", said.getvalue())
        self.assertEqual("", printed.getvalue())
        self.queue(command("page.undo"))
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(0, main(["--client", "client-a", "--run", "run-a"], compose=lambda client_id: self.dispatcher))
        self.assertEqual("command-1 page.undo done\n", said.getvalue())


class TestRegistry(World):
    def test_a9_the_five_are_registered_like_any_other_and_a_name_only_once(self):
        self.assertEqual(sorted(FIVE), sorted(self.dispatcher.no_model_commands()))
        for name in FIVE:
            with self.assertRaises(Conflict):
                self.dispatcher.register(name, {"type": "object"}, print, no_model=True)

    def test_a9_a_later_feature_adds_a_no_model_command_and_the_queue_runs_it(self):
        ran = []
        wave = {"type": "object", "additionalProperties": False, "required": ["mode"], "properties": {"mode": {"enum": ["slow", "fast"]}}}

        def handler(asked):
            ran.append(asked["inputs"]["mode"])
            return records.result_for(asked, "done", "Waved.", records.time_text(self.now()))
        self.pending = [command("sample.wave", 1, inputs={"mode": "slow"}), command("sample.wave", 2, inputs={"mode": "wild"})]
        self.dispatcher.register("sample.wave", wave, handler, no_model=True)
        self.assertEqual(["done", "refused"], [r["state"] for r in run_pending(self.dispatcher, "client-a")])
        self.assertEqual(["slow"], ran)

    def test_a9_a_schema_with_a_rule_nobody_checks_is_not_registered(self):
        for schema in ({"type": "object", "properties": {"x": {"type": "string", "maxLength": 5}}}, {"oneOf": []}):
            with self.assertRaises(validate.SchemaError):
                self.dispatcher.register("sample.wave", schema, print)
        self.assertEqual("unsupported", self.do("sample.wave", state="refused")["failure_code"])

    def test_the_part_that_is_not_there_is_said_and_nothing_is_done(self):
        self.start(modules=[])
        self.assertEqual("unavailable", self.do("page.undo", state="refused")["failure_code"])

    def test_every_step_named_for_an_action_is_on_the_fixed_list(self):
        self.assertLessEqual({*STEP_OF.values(), INSTRUCTION}, set(tables.steps()))
        self.assertLessEqual(set(STEP_OF), set(tables.actions()))


if __name__ == "__main__":
    unittest.main()
