"""F115 rows: the cloud door for Skill 86.

Offline only: every neighbour is a stand-in (one is a door route on this machine's own loopback), no message
is sent to any person, and no test reads a credential.
"""
import contextlib
import copy
import http.server
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ENGINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ENGINE))

from ufa.adapters.access.host import OpenClawHost  # noqa: E402
from ufa.campaign.commands import Dispatcher, pending, run  # noqa: E402
from ufa.campaign.composition import compose, engine as composition  # noqa: E402
from ufa.core.contracts import records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import Refusal  # noqa: E402
from ufa.doors.cloud import (CloudDoor, ConnectionLost, DOOR_PATH, F120Forwarder, RUN_BY_APP,  # noqa: E402
                             ServiceUnavailable, UNREACHABLE, check_call)
from ufa.doors.cloud.door import DOORS, INTERFACE_CALLS  # noqa: E402
from ufa.operations.scheduler import tick  # noqa: E402

CHAT = {"door": "chat", "ref": "turn-1"}
_DEFAULT = object()


def example(name, **changes):
    return {**copy.deepcopy(tables.examples()["contracts"][name]), **changes}


def shape(name, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][name]), **changes}


def command(action, number=1, **changes):
    ask = copy.deepcopy(tables.actions()[action]["example"]) if action in tables.actions() else {
        "target": {"kind": "campaign", "id": "run-a"}, "inputs": {}}
    base = example("command", action=action, target=ask["target"], inputs=ask["inputs"],
                   command_id=f"command-{number}", request_key=f"request-{number}",
                   expected_revision=int(ask["target"]["kind"] == "campaign"))
    base.update(changes)
    return records.check("command", base)


class QuietHost(stand_ins.OpenClawHostStandIn):
    """A host that fails the test when anything asks it for a child, a worker, a model or a message."""

    def model_connection(self, role):
        raise AssertionError("a model was asked for")

    def run_child(self, argv, **more):
        raise AssertionError("a child process was started")

    def start_skill71_worker(self, *args, **more):
        raise AssertionError("a worker was started")

    def message_owner(self, client_id, text, *, message_key):
        raise AssertionError("a message was sent")


class AccessStub:
    """F02's Access: the run view and capability report Command Center would answer."""

    def __init__(self, *, app=False, command_center="available"):
        self.app, self.command_center = bool(app), command_center

    def run_view(self, client_id, run_id):
        return records.check_shape("run_view", {"mode": "do_it_for_me", "pending_actions": [], "app": self.app,
                                                "open_path": "/funnel-studio/run-a" if self.app else None,
                                                "events": []})

    def report(self, client_id, binding_id, *, run_id=None):
        return records.check_shape("access_report", {
            **shape("access_report"), "client_id": client_id, "binding_id": binding_id, "location_id": "location-a",
            "app": {"turned_on": self.app, "open_path": "/funnel-studio/run-a" if self.app else None},
            "command_center": self.command_center})


class ScriptedForwarder:
    """F120's local forwarder stand-in: records every call and answers in order."""

    def __init__(self, *steps):
        self.steps, self.calls = list(steps), []

    def forward(self, call):
        self.calls.append(copy.deepcopy(call))
        step = self.steps.pop(0) if self.steps else {"ok": True, "request_key": call["request_key"]}
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return step(call)
        return copy.deepcopy(step)


class FakeScheduler:
    def __init__(self, *, store=None, schedule_record=None):
        self.store, self.schedule_record, self.calls = store, schedule_record, []
        self.summary = shape("tick_summary")

    def schedule(self, client_id):
        return copy.deepcopy(self.schedule_record)

    def tick(self, client_id):
        self.calls.append(client_id)
        return copy.deepcopy(self.summary)


class FakeDoorHost:
    """The box host's cc_request: the local Command Center HTTP path."""

    def __init__(self, *steps):
        self.steps, self.calls = list(steps), []

    def cc_request(self, method, path, body=None):
        self.calls.append({"method": method, "path": path, "body": copy.deepcopy(body)})
        step = self.steps.pop(0) if self.steps else (200, {"ok": True})
        if isinstance(step, BaseException):
            raise step
        return step


class World(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = stand_ins.Clock()
        self.host = QuietHost(folder.name, skills={23: "skills/23"})
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.now, stage_reporter=stand_ins.StageReporterStandIn())
        self.store.put("campaign", example("campaign"))
        self.store.put("binding", example("binding"))
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.history = stand_ins.ModuleStandIn("history", now=self.now)
        self.access = AccessStub(app=False)
        self.forwarder = ScriptedForwarder()
        self.orders = stand_ins.WorkOrdersStandIn(self.store, now=self.now)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.now)
        self.dispatcher = Dispatcher(self.store, self.now, host=self.host, access=self.access, work_orders=self.orders,
                                     authority=self.authority, modules=[self.approvals, self.history])

    def make_door(self, *, access=None, forwarder=_DEFAULT, scheduler=None, host=None, **more):
        access = AccessStub(app=False) if access is None else access
        self.access = access
        self.dispatcher.access = access
        chosen = self.forwarder if forwarder is _DEFAULT else forwarder
        return CloudDoor(dispatcher=self.dispatcher, access=access, forwarder=chosen, host=host,
                         scheduler=scheduler, now=self.now, **more)

    def snapshot(self):
        return copy.deepcopy(self.store._state)


class TestAppOnCommand(World):
    def test_a1_app_on_forwards_one_call_with_the_request_key_and_runs_nothing_in_the_box_store(self):
        answer = {"ok": True, "chat_id": "chat-1", "request_key": "request-1", "job_id": "job-1"}
        forwarder = ScriptedForwarder(answer)
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        asked = command("page.undo", 1, origin=CHAT)
        before = self.snapshot()

        got = door.submit(asked, words="Undo the last change.")

        self.assertEqual(answer, got)
        self.assertEqual(1, len(forwarder.calls), "exactly one forwarded call")
        call = forwarder.calls[0]
        self.assertEqual({"version": 1, "call": "start_chat", "request_key": "request-1", "door": "chat",
                          "chat_id": None, "words": "Undo the last change.", "page_ref": "run-a:solo:A"}, call)
        self.assertEqual(call, check_call(call))
        self.assertEqual("start_chat", call["call"])
        self.assertEqual(asked["request_key"], call["request_key"], "the original request key is kept")
        self.assertEqual(before, self.snapshot(), "nothing in the box's store was touched")
        self.assertEqual([], self.history.handled)
        self.assertEqual([], self.store.events("client-a", "run-a"))
        self.assertEqual([], self.store.jobs("client-a", "run-a"))
        self.assertIsNone(self.store.result_of("client-a", "request-1"))
        self.assertEqual([], self.store.open_commands("client-a", "run-a"))
        self.assertEqual({}, self.host.messages)
        self.assertEqual([], self.host.sent)

    def test_a1_with_no_words_the_call_carries_the_command_and_f09_fixed_phrases_stay_plain(self):
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)

        door.submit(command("page.undo", 1, origin=CHAT))
        self.assertIn("page.undo", forwarder.calls[0]["words"])
        self.assertIn("undo_point", forwarder.calls[0]["words"])
        self.assertEqual("request-1", forwarder.calls[0]["request_key"])

        door.submit(command("campaign.set_mode", 2, origin=CHAT))
        self.assertEqual("let me drive", forwarder.calls[1]["words"])
        self.assertEqual("request-2", forwarder.calls[1]["request_key"])
        self.assertEqual("chat", forwarder.calls[1]["door"])

    def test_a1_f66_registered_names_are_forwarded_and_an_unknown_name_is_refused_without_a_call(self):
        ran = []

        def handler(asked):
            ran.append(asked["command_id"])
            return records.result_for(asked, "done", "Mapped.", records.time_text(self.now()), details={})

        self.dispatcher.register("page.block_map", {"type": "object", "additionalProperties": False, "required": ["page"],
                                                    "properties": {"page": {"type": "string"}}}, handler, no_model=True)
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        self.assertIn("page.block_map", door.command_names())

        registered = records.check("command", {
            **example("command"), "command_id": "command-7", "request_key": "request-7", "action": "page.block_map",
            "target": {"kind": "page", "id": "run-a:solo:A"}, "expected_revision": 1, "inputs": {"page": "run-a:solo:A"}})
        door.submit(registered, words="Show the blocks")
        self.assertEqual(1, len(forwarder.calls))
        self.assertEqual("request-7", forwarder.calls[0]["request_key"])
        self.assertEqual("run-a:solo:A", forwarder.calls[0]["page_ref"])
        self.assertEqual([], ran)

        before = self.snapshot()
        unknown = records.check("command", {
            **example("command"), "command_id": "command-8", "request_key": "request-8", "action": "page.dream",
            "target": {"kind": "campaign", "id": "run-a"}, "expected_revision": 0, "inputs": {}})
        refused = door.submit(unknown)
        self.assertEqual(("refused", "unsupported"), (refused["state"], refused["failure_code"]))
        self.assertEqual(1, len(forwarder.calls), "a name F66 does not know is never forwarded")
        self.assertEqual(before, self.snapshot())

    def test_app_on_never_forwards_a_decision_on_an_approval(self):
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        before = self.snapshot()
        result = door.submit(command("approval.act", 1))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))
        self.assertIn("approval", result["message"])
        self.assertEqual([], forwarder.calls)
        self.assertEqual(before, self.snapshot())

    def test_invalid_words_are_refused_without_a_forwarded_call(self):
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        before = self.snapshot()
        result = door.submit(command("page.undo", 1, origin=CHAT), words="   ")
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertEqual([], forwarder.calls)
        self.assertEqual(before, self.snapshot())


class TestAppState(World):
    def test_app_on_comes_from_the_command_center_report_when_run_view_is_absent(self):
        class ReportOnly:
            def report(self, client_id, binding_id):
                return records.check_shape("access_report", {
                    **shape("access_report"), "client_id": client_id, "binding_id": binding_id,
                    "app": {"turned_on": True, "open_path": "/funnel-studio/run-a"}})

        forwarder = ScriptedForwarder()
        door = self.make_door(access=ReportOnly(), forwarder=forwarder)
        door.submit(command("page.undo", 1, origin=CHAT), words="Undo")
        self.assertEqual(1, len(forwarder.calls))
        self.assertEqual("request-1", forwarder.calls[0]["request_key"])

    def test_a_report_with_command_center_unavailable_keeps_phase_one_behaviour(self):
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=False, command_center="unavailable"), forwarder=forwarder)
        result = door.submit(command("page.undo", 1, origin=CHAT))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([], forwarder.calls)
        self.assertEqual(["page.undo"], [c["action"] for c in self.history.handled])


class TestLostConnection(World):
    def test_a2_a_lost_connection_is_followed_by_a_status_read_and_never_a_second_send(self):
        status_answer = {"ok": True, "events": [{"event_id": "evt-1", "state": "done"}]}
        forwarder = ScriptedForwarder(ConnectionLost("answer lost after the send"), status_answer)
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        asked = command("page.undo", 1, origin=CHAT)
        before = self.snapshot()

        result = door.submit(asked, words="Undo the last change.")

        self.assertEqual(2, len(forwarder.calls), "one send, then one status read")
        sent, status = forwarder.calls
        self.assertEqual(("start_chat", "request-1"), (sent["call"], sent["request_key"]))
        self.assertEqual("read_events", status["call"])
        self.assertEqual("run-a", status["run_id"])
        self.assertIsNone(status["after"])
        self.assertNotEqual("request-1", status["request_key"])
        self.assertTrue(status["request_key"].startswith("status-"))
        for call in forwarder.calls:
            check_call(call)
        self.assertEqual(1, len([c for c in forwarder.calls if c["call"] == "start_chat"]), "never a second send")
        self.assertEqual("unknown", result["state"])
        self.assertEqual("unknown_outcome", result["failure_code"])
        self.assertEqual("after_reconcile", result["retry"])
        self.assertEqual("request-1", result["request_key"])
        self.assertEqual("status", result["details"]["next_supported_action"])
        self.assertFalse(result["details"]["local_fallback"])
        self.assertEqual("app-only", result["details"]["writer"])
        self.assertEqual(status_answer, result["details"]["status"])
        self.assertEqual(before, self.snapshot(), "nothing was written in the box's store")
        self.assertEqual([], self.history.handled)
        self.assertEqual({}, self.host.messages)

    def test_a2_when_the_status_read_loses_its_connection_the_original_is_still_never_resent(self):
        for second in (ConnectionLost("status lost"), ServiceUnavailable("status unreachable")):
            forwarder = ScriptedForwarder(ConnectionLost("answer lost after the send"), second)
            door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
            before = self.snapshot()
            result = door.submit(command("page.undo", 1, origin=CHAT), words="Undo")
            self.assertEqual(2, len(forwarder.calls))
            self.assertEqual(["start_chat", "read_events"], [c["call"] for c in forwarder.calls])
            self.assertEqual(1, len([c for c in forwarder.calls if c["request_key"] == "request-1"]))
            self.assertEqual("unknown", result["state"])
            self.assertEqual("unavailable", result["details"]["status_read"])
            self.assertIn("not been sent again", result["message"])
            self.assertEqual(before, self.snapshot())
            self.assertEqual([], self.history.handled)

    def test_read_status_sends_only_a_read_events_call(self):
        forwarder = ScriptedForwarder({"ok": True, "events": []})
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        answer = door.read_status("client-a", "run-a", request_key="status-1")
        self.assertEqual({"ok": True, "events": []}, answer)
        self.assertEqual([{"version": 1, "call": "read_events", "request_key": "status-1", "door": "chat",
                           "after": None, "run_id": "run-a"}], forwarder.calls)


class TestAppOff(World):
    def test_a3_app_off_runs_the_command_through_phase_one_dispatcher_unchanged(self):
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=False), forwarder=forwarder)
        asked = command("page.undo", 1, origin=CHAT)

        result = door.submit(asked)

        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["page.undo"], [c["action"] for c in self.history.handled])
        self.assertEqual(asked["command_id"], self.history.handled[0]["command_id"])
        self.assertEqual([], forwarder.calls)
        self.assertEqual(result, self.dispatcher.submit(asked), "the command log returns the same Result once")
        self.assertEqual(1, len(self.history.handled))
        self.assertEqual(asked["origin"], [e for e in self.store.events("client-a", "run-a") if e.get("origin")][0]["origin"])

    def test_a3_app_off_open_workspace_says_the_phase_one_sentence(self):
        door = self.make_door(access=AccessStub(app=False))
        result = door.submit(command("campaign.open_workspace", 1))
        self.assertEqual({"app_turned_on": False, "open_path": None,
                          "say": "The app is not turned on for you yet. I can do it here."}, result["details"])
        self.assertEqual([], self.forwarder.calls)


class TestA3PhaseOneRows(unittest.TestCase):
    def test_a3_every_phase_one_f09_test_passes_unchanged(self):
        folder = str(ENGINE / "tests" / "F09")
        suite = unittest.TestLoader().discover(folder, pattern="test_*.py")
        self.assertGreater(suite.countTestCases(), 0)
        outcome = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        faults = [f"{test}: {text.strip().splitlines()[-1] if text.strip() else ''}"
                  for test, text in outcome.failures + outcome.errors]
        self.assertTrue(outcome.wasSuccessful(), "; ".join(faults))


class TestUnreachable(World):
    def test_a4_app_unreachable_says_the_exact_sentence_and_starts_no_local_job(self):
        forwarder = ScriptedForwarder(ServiceUnavailable("app down"))
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        before = self.snapshot()

        result = door.submit(command("page.undo", 1, origin=CHAT), words="Undo the last change.")

        self.assertEqual(UNREACHABLE, result["message"])
        self.assertEqual("The app cannot be reached right now. Your work is saved there. Try again in a few minutes.",
                         result["message"])
        self.assertEqual("failed", result["state"])
        self.assertEqual("unavailable", result["failure_code"])
        self.assertEqual("request-1", result["request_key"])
        self.assertFalse(result["details"]["local_fallback"])
        self.assertEqual(1, len(forwarder.calls))
        self.assertEqual("request-1", forwarder.calls[0]["request_key"])
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], self.store.jobs("client-a", "run-a"))
        self.assertEqual([], self.store.events("client-a", "run-a"))
        self.assertEqual([], self.history.handled)
        self.assertEqual({}, self.host.messages)
        self.assertEqual([], self.host.sent)

    def test_a4_a_forwarder_answer_that_says_unavailable_gives_the_same_sentence(self):
        for answer in ({"state": "unavailable"}, {"failure_code": "unavailable"}, {"error": "app_unreachable"},
                       {"ok": False, "refusal": "app_unreachable"}):
            forwarder = ScriptedForwarder(answer)
            door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
            before = self.snapshot()
            result = door.submit(command("page.undo", 1, origin=CHAT), words="Undo")
            self.assertEqual(UNREACHABLE, result["message"], answer)
            self.assertEqual(1, len(forwarder.calls))
            self.assertEqual(before, self.snapshot())
            self.assertEqual([], self.store.jobs("client-a", "run-a"))
            self.assertEqual([], self.history.handled)

    def test_a4_no_forwarder_on_this_machine_is_unreachable(self):
        door = self.make_door(access=AccessStub(app=True), forwarder=None, host=None)
        before = self.snapshot()
        result = door.submit(command("page.undo", 1, origin=CHAT), words="Undo")
        self.assertEqual(UNREACHABLE, result["message"])
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], self.store.jobs("client-a", "run-a"))
        self.assertEqual([], self.store.events("client-a", "run-a"))


class TestNoMessage(World):
    def test_a5_no_path_sends_a_message_to_any_person(self):
        cases = (
            (ScriptedForwarder({"ok": True}), "page.undo"),
            (ScriptedForwarder(ConnectionLost("lost"), {"ok": True}), "page.undo"),
            (ScriptedForwarder(ServiceUnavailable("down")), "page.undo"),
            (ScriptedForwarder({"ok": True}), "campaign.send_link"),
        )
        for number, (forwarder, action) in enumerate(cases, start=1):
            self.setUp()
            door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
            door.submit(command(action, number, origin=CHAT), words="Please do that.")
            self.assertEqual({}, self.host.messages)
            self.assertEqual([], self.host.children)
            self.assertEqual([], self.host.sent)
        self.setUp()
        scheduler = FakeScheduler(store=self.store)
        self.make_door(access=AccessStub(app=True), forwarder=ScriptedForwarder(), scheduler=scheduler).tick("client-a")
        self.assertEqual({}, self.host.messages)
        self.assertEqual([], self.host.children)
        self.assertEqual([], self.host.sent)

    def test_a5_campaign_send_link_is_forwarded_and_the_box_sends_nothing_itself(self):
        forwarder = ScriptedForwarder({"ok": True, "chat_id": "chat-1"})
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder)
        answer = door.submit(command("campaign.send_link", 1, origin=CHAT))
        self.assertEqual({"ok": True, "chat_id": "chat-1"}, answer)
        self.assertEqual(1, len(forwarder.calls))
        self.assertEqual("send me the link", forwarder.calls[0]["words"])
        self.assertEqual([], self.host.children)
        self.assertEqual({}, self.host.messages)


class TestTimedJob(World):
    def test_a6_app_on_tick_runs_nothing_says_the_app_runs_it_and_makes_no_forwarded_call(self):
        scheduler = FakeScheduler(store=self.store)
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=True), forwarder=forwarder, scheduler=scheduler)
        before = self.snapshot()

        answer = door.tick("client-a")

        self.assertEqual({"ran": [RUN_BY_APP], "missed": [], "next_due_at": None}, answer)
        self.assertEqual("run by the app", answer["ran"][0])
        self.assertIn("app", " ".join(answer["ran"]))
        self.assertEqual([], scheduler.calls, "phase one's scheduler did not run")
        self.assertEqual([], forwarder.calls, "no forwarded call")
        self.assertEqual(before, self.snapshot(), "nothing in the box's store was touched")
        self.assertEqual([], self.store.events("client-a", "run-a"))
        self.assertEqual([], self.store.jobs("client-a", "run-a"))
        self.assertEqual({}, self.host.messages)

    def test_a6_app_on_tick_learns_the_app_is_on_from_the_report_when_run_view_is_absent(self):
        class ReportOnly:
            def report(self, client_id, binding_id):
                return records.check_shape("access_report", {
                    **shape("access_report"), "client_id": client_id, "binding_id": binding_id,
                    "app": {"turned_on": True, "open_path": "/funnel-studio/run-a"}})

        scheduler = FakeScheduler(store=self.store)
        forwarder = ScriptedForwarder()
        door = self.make_door(access=ReportOnly(), forwarder=forwarder, scheduler=scheduler)
        before = self.snapshot()
        answer = door.tick("client-a")
        self.assertEqual([RUN_BY_APP], answer["ran"])
        self.assertEqual([], scheduler.calls)
        self.assertEqual([], forwarder.calls)
        self.assertEqual(before, self.snapshot())

    def test_a6_app_off_tick_runs_the_phase_one_scheduler_as_before(self):
        scheduler = FakeScheduler(store=self.store)
        forwarder = ScriptedForwarder()
        door = self.make_door(access=AccessStub(app=False), forwarder=forwarder, scheduler=scheduler)
        answer = door.tick("client-a")
        self.assertEqual(["client-a"], scheduler.calls)
        self.assertEqual(scheduler.summary, answer)
        self.assertEqual([], forwarder.calls)


class TestF120Forwarder(World):
    def test_f120_forwarder_posts_the_interface_call_to_the_door_route_and_reads_the_answer_back(self):
        answer = {"ok": True, "chat_id": "chat-1", "request_key": "request-1"}
        fake_host = FakeDoorHost((200, answer))
        door = self.make_door(access=AccessStub(app=True), forwarder=None, host=fake_host)
        got = door.submit(command("page.undo", 1, origin=CHAT), words="Undo the last change.")
        self.assertEqual(answer, got)
        self.assertEqual(1, len(fake_host.calls))
        request = fake_host.calls[0]
        self.assertEqual(("POST", DOOR_PATH), (request["method"], request["path"]))
        self.assertEqual("start_chat", request["body"]["call"])
        self.assertEqual("request-1", request["body"]["request_key"])
        self.assertEqual("chat", request["body"]["door"])
        self.assertEqual(request["body"], check_call(request["body"]))

    def test_f120_forwarder_maps_a_server_error_or_refused_connection_to_the_exact_sentence(self):
        for step in ((503, None), ConnectionRefusedError("refused")):
            fake_host = FakeDoorHost(step)
            door = self.make_door(access=AccessStub(app=True), forwarder=None, host=fake_host)
            before = self.snapshot()
            result = door.submit(command("page.undo", 1, origin=CHAT), words="Undo")
            self.assertEqual(UNREACHABLE, result["message"], step)
            self.assertEqual(1, len(fake_host.calls))
            self.assertEqual(before, self.snapshot())
            self.assertEqual([], self.store.jobs("client-a", "run-a"))
            self.assertEqual([], self.history.handled)

    def test_f120_forwarder_maps_a_timeout_to_lost_connection_and_reads_status_through_the_same_route(self):
        status_answer = {"ok": True, "events": []}
        fake_host = FakeDoorHost(TimeoutError("timed out"), (200, status_answer))
        door = self.make_door(access=AccessStub(app=True), forwarder=None, host=fake_host)
        before = self.snapshot()
        result = door.submit(command("page.undo", 1, origin=CHAT), words="Undo the last change.")
        self.assertEqual(2, len(fake_host.calls))
        self.assertEqual(["start_chat", "read_events"], [c["body"]["call"] for c in fake_host.calls])
        self.assertEqual("request-1", fake_host.calls[0]["body"]["request_key"])
        self.assertEqual("run-a", fake_host.calls[1]["body"]["run_id"])
        self.assertTrue(all(c["path"] == DOOR_PATH and c["method"] == "POST" for c in fake_host.calls))
        self.assertEqual("unknown", result["state"])
        self.assertEqual(status_answer, result["details"]["status"])
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], self.history.handled)

    def test_f120_forwarder_returns_a_refused_answer_as_read_back_and_runs_nothing_locally(self):
        refused = {"state": "refused", "failure_code": "not_authorized", "message": "The box token was refused."}
        fake_host = FakeDoorHost((401, refused))
        door = self.make_door(access=AccessStub(app=True), forwarder=None, host=fake_host)
        before = self.snapshot()
        got = door.submit(command("page.undo", 1, origin=CHAT), words="Undo")
        self.assertEqual(refused, got)
        self.assertEqual(before, self.snapshot())
        self.assertEqual([], self.history.handled)


class CommandCenterBox(OpenClawHost):
    """The box's own host, with Command Center played: its run view, its events route and its door route."""

    def __init__(self, home):
        super().__init__(home=home, settings={}, http=None, command_center_url="http://cc.test")
        self.queued, self.door_answers, self.sent, self.events = [], [], [], []

    def cc_request(self, method, path, body=None):
        if path == DOOR_PATH:
            self.sent.append(copy.deepcopy(body))
            return self.door_answers.pop(0) if self.door_answers else (200, {"ok": True, "chat_id": "chat-1"})
        if method == "GET":
            told = {event.get("command_id") for event in self.events}
            return 200, {"mode": None, "app": False, "open_path": None, "events": [],
                         "pending_actions": [c for c in self.queued if c["command_id"] not in told]}
        self.events.append(copy.deepcopy(body))
        return 200, {"ok": True}


class TestTheBoxsOwnScripts(unittest.TestCase):
    """The run, pending and tick scripts with the real composition, store and move stamps: all three use the door."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.host = CommandCenterBox(self.folder / "box")
        self.engine = compose(self.host)
        self.engine.store.put("campaign", example("campaign"))
        self.engine.access.add_binding(example("binding", permitted_operations=sorted(tables.actions())))
        self.engine.store.deliver("client-a")
        self.host.events.clear()

    def move_to_the_app(self):
        move_file = self.engine.move.export_move("client-a", "app")
        self.engine.move.finish_move(move_file)
        self.engine.move.mark_company("moved", move_file)

    def kept(self):
        """Every row of the box's store."""
        return list(self.engine.store._conn.iterdump())

    def ask(self, *more, action="campaign.set_mode", inputs=None):
        """(exit code, the Result) of the run script, as the agent on the box sends it."""
        file = self.folder / "inputs.json"
        file.write_text(json.dumps(inputs or {"working_mode": "drive_it_myself"}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = run.main(["--client", "client-a", "--action", action, "--inputs-file", str(file), *more], compose=lambda: self.engine)
        return code, records.check("result", json.loads(printed.getvalue()))

    def test_a1_the_run_script_hands_the_command_to_the_app_once_and_writes_nothing_here(self):
        self.move_to_the_app()
        before = self.kept()
        for asked in ({"run": "run-a"}, {"run": "run-made-in-the-app"}, {"action": "campaign.start", "inputs": {"goal": "Fill the class."}}):
            run_id = asked.pop("run", None)
            code, result = self.ask(*(("--run", run_id) if run_id else ()), **asked)
            self.assertEqual((0, "running"), (code, result["state"]), result["message"])
            self.assertEqual({"ok": True, "chat_id": "chat-1"}, result["details"]["app"])
            self.assertEqual([("start_chat", result["request_key"])], [(c["call"], c["request_key"]) for c in self.host.sent])
            self.host.sent.clear()
        self.assertEqual(before, self.kept())

    def test_a1_the_run_scripts_origin_tag_goes_with_the_command_to_the_app(self):
        self.move_to_the_app()
        for more, door in (((), "chat"), (("--origin", "studio:chat_demo_1"), "app")):
            code, _ = self.ask("--run", "run-a", *more)
            self.assertEqual((0, [door]), (code, [c["door"] for c in self.host.sent]))
            self.host.sent.clear()

    def test_a2_an_answer_lost_behind_command_center_is_a_status_read_and_no_second_send(self):
        self.move_to_the_app()
        self.host.door_answers = [(504, {"ok": False, "refusal": "answer_lost", "message": "Lost."}), (200, {"ok": True, "events": []})]
        code, result = self.ask("--run", "run-a")
        self.assertEqual((4, "unknown", "after_reconcile"), (code, result["state"], result["retry"]))
        self.assertEqual(["start_chat", "read_events"], [c["call"] for c in self.host.sent])

    def test_a2_an_answer_cut_off_on_its_way_back_is_a_status_read_and_no_second_send(self):
        """The real host's HTTP against a door route that takes start_chat and breaks its answer."""
        for broken in (b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n{\"ok\": tr",
                       b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n40\r\n{\"ok\": tr",
                       b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 500\r\n\r\n{\"ok\"", b"not an answer\r\n"):
            with self.subTest(broken):
                self.setUp()
                self.move_to_the_app()
                got = []

                class DoorRoute(http.server.BaseHTTPRequestHandler):
                    def do_POST(self):
                        got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                        whole = b'HTTP/1.1 200 OK\r\nContent-Length: 26\r\n\r\n{"ok": true, "events": []}'
                        self.wfile.write(broken if got[-1]["call"] == "start_chat" else whole)
                        self.close_connection = True

                    def log_message(self, *args):
                        pass

                server = http.server.HTTPServer(("127.0.0.1", 0), DoorRoute)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.host._cc_url = f"http://127.0.0.1:{server.server_port}"
                played = self.host.cc_request
                self.host.cc_request = lambda method, path, body=None: (
                    OpenClawHost.cc_request(self.host, method, path, body) if path == DOOR_PATH else played(method, path, body))
                self.host.queued = [command("page.undo", 9, source_channel="command_center")]
                turns = [[r["state"] for r in pending.run_pending(self.engine.dispatcher, "client-a")] for _ in range(2)]
                self.assertEqual([["unknown"], []], turns)
                self.assertEqual(["start_chat", "read_events"], [call["call"] for call in got])

    def test_a3_with_the_app_off_the_run_script_and_the_queue_work_here_and_the_door_route_is_not_called(self):
        self.assertEqual((0, "done"), (lambda code, result: (code, result["state"]))(*self.ask("--run", "run-a")))
        self.host.queued = [command("page.undo", 9, source_channel="command_center")]
        self.assertEqual(["command-9"], [r["command_id"] for r in pending.run_pending(self.engine.dispatcher, "client-a")])
        self.assertIsNotNone(self.engine.store.result_of("client-a", "request-9"))
        self.assertEqual([], self.host.sent)

    def test_a4_the_run_script_with_the_app_unreachable_says_the_sentence_and_starts_nothing_here(self):
        self.move_to_the_app()
        before = self.kept()
        self.host.door_answers = [(503, {"ok": False, "refusal": "app_unreachable", "message": UNREACHABLE})]
        code, result = self.ask("--run", "run-a")
        self.assertEqual((4, UNREACHABLE), (code, result["message"]))
        self.assertEqual((1, before), (len(self.host.sent), self.kept()))

    def test_a1_a_command_queued_in_command_center_goes_to_the_app_once_and_an_unreachable_app_keeps_it_queued(self):
        self.move_to_the_app()
        before = self.kept()
        self.host.queued = [command("page.undo", 9, source_channel="command_center")]
        self.host.door_answers = [(503, None)]
        turn = lambda: [r["state"] for r in pending.run_pending(self.engine.dispatcher, "client-a")]  # noqa: E731
        self.assertEqual((["failed"], []), (turn(), self.host.events))
        self.assertEqual((["running"], []), (turn(), turn()))
        self.assertEqual(["request-9", "request-9"], [c["request_key"] for c in self.host.sent])
        self.assertEqual([("command-9", "done")], [(e["command_id"], e["command_outcome"]) for e in self.host.events])
        self.assertEqual(before, self.kept())

    def test_a6_the_tick_script_runs_nothing_and_says_the_app_runs_it(self):
        with mock.patch.object(self.engine.scheduler, "tick", return_value=None) as ticked, \
                mock.patch.object(composition, "compose", lambda: self.engine):
            def said():
                with contextlib.redirect_stdout(io.StringIO()) as printed:
                    self.assertEqual(0, tick.main(["--client", "client-a"]))
                return printed.getvalue()
            self.assertEqual("client-a: no schedule\n", said())
            ticked.assert_called_once_with("client-a")
            self.move_to_the_app()
            before = self.kept()
            self.assertIn("client-a: run by the app\n", said())
            ticked.assert_called_once()
        self.assertEqual(([], before), (self.host.sent, self.kept()))

    def test_the_apps_own_engine_never_hands_a_command_to_itself(self):
        self.host.move_side = "app"
        engine = compose(self.host, store=self.engine.store)
        self.assertFalse(engine.door.app_on("client-a", run_id="run-a"))


class TestContract(unittest.TestCase):
    def test_check_call_accepts_the_two_f64_interface_calls_and_refuses_broken_ones(self):
        start = {"version": 1, "call": "start_chat", "request_key": "request-1", "door": "chat",
                 "chat_id": None, "words": "Hello", "page_ref": None}
        status = {"version": 1, "call": "read_events", "request_key": "status-1", "door": "chat",
                  "after": None, "run_id": "run-a"}
        self.assertEqual(start, check_call(dict(start)))
        self.assertEqual(status, check_call(dict(status)))
        bad = [
            {**start, "call": "approval.act"},
            {**start, "call": "nonsense"},
            {**start, "version": 2},
            {**start, "version": True},
            {**start, "request_key": "has space"},
            {**start, "door": "telegram"},
            {k: v for k, v in start.items() if k != "words"},
            {**start, "extra": True},
            {**start, "words": ""},
            {**start, "chat_id": "bad id"},
            {**status, "after": "bad id"},
            {**status, "run_id": None, "extra": 1},
        ]
        for call in bad:
            with self.assertRaises(Refusal):
                check_call(call)

    def test_the_interface_call_constants_match_f64s_contract(self):
        self.assertEqual(("start_chat", "read_chat", "answer_question", "owner_link", "read_events",
                          "transfer_campaign"), INTERFACE_CALLS)
        self.assertEqual(("chat", "app", "claude-nine", "schedule"), DOORS)

    def test_f120_forwarder_without_a_host_is_unavailable(self):
        with self.assertRaises(ServiceUnavailable):
            F120Forwarder(None).forward({"version": 1, "call": "read_events", "request_key": "status-1",
                                         "door": "chat", "after": None, "run_id": "run-a"})


if __name__ == "__main__":
    unittest.main()
