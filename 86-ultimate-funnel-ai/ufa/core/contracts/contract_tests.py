"""The tests every module behind an interface must pass: the stand-in here, and the real one in its own
feature. Take the class for the interface, add unittest.TestCase and say how the module is made:

    from ufa.core.contracts import contract_tests

    class TestStore(contract_tests.StoreContract, unittest.TestCase):
        def make(self, *, host, now, stage_reporter=None):
            return Store(host=host, now=now, stage_reporter=stage_reporter)

`make` may set up whatever the real module needs (a scratch folder, a scripted child process) but may
not change what a test asks. Every test here uses made-up names, no network and no real home folder.
"""
from __future__ import annotations

import copy
import inspect
import sys
from datetime import datetime, timedelta

from . import interfaces, records, stand_ins, tables
from .interfaces import (PERIOD, QUESTIONS, Conflict, LostLease, NoClient, NotAuthorized, NotAvailable, Refusal, StaleRevision)
from .stand_ins import Clock


def example(name, **changes):
    """A fresh copy of the frozen example of a contract or an event, with some fields changed."""
    return {**copy.deepcopy(tables.examples()["contracts"][name]), **changes}


def shape(name, **changes):
    return {**copy.deepcopy(tables.examples()["shapes"][name]), **changes}


def command(action, **changes):
    """A valid Command for an action, made from the action's own frozen example."""
    ask = tables.actions()[action]["example"]
    return example("command", action=action, target=dict(ask["target"]), inputs=copy.deepcopy(ask["inputs"]), expected_revision=0, **changes)


def missing_parts(module, protocol):
    """What `module` lacks of an interface: a method, or an argument a caller may give it."""
    missing = []
    for name, wanted in inspect.getmembers(protocol, inspect.isfunction):
        if name.startswith("_"):
            continue
        have = getattr(module, name, None)
        if not callable(have):
            missing.append(name)
            continue
        params = list(inspect.signature(wanted).parameters.values())[1:]
        by_place = [None for p in params if p.kind is p.POSITIONAL_OR_KEYWORD]
        by_name = {p.name: None for p in params if p.kind is p.KEYWORD_ONLY}
        try:
            inspect.signature(have).bind(*by_place, **by_name)
        except TypeError as exc:
            missing.append(f"{name}: {exc}")
    return missing


class Contract:
    interface = ""

    def assert_connection(self, connection):
        for part in ("cursor", "commit", "rollback", "close"):
            self.assertTrue(callable(getattr(connection, part, None)), part)
        connection.close()

    def assert_whole(self, module):
        self.assertEqual([], missing_parts(module, interfaces.INTERFACES[self.interface].protocol))


# ---- the host -------------------------------------------------------------------------------------------
class HostContract(Contract):
    """make(settings={name: value}, view="up" | "down" | "absent"): a host on an empty folder whose own
    settings hold exactly `settings`, with a model for the role writer, and whose view answers, is out of
    reach, or is not on this machine. said(host): the texts the owner was really sent."""
    interface = "host"
    SETTING = {"UFA_TEST_SETTING": "only-for-the-child-7431"}

    def host(self, *, settings=None, view="up"):
        return self.make(settings=self.SETTING if settings is None else settings, view=view)

    def child(self, host, text, **more):
        return host.run_child([sys.executable, "-c", text], **more)

    def test_it_is_whole_and_has_a_name(self):
        host = self.host()
        self.assert_whole(host)
        self.assertIn(host.name, ("openclaw", "claude-nine"))

    def test_1_the_model_is_a_connection_with_the_name_of_its_key(self):
        host = self.host()
        records.check_shape("model_connection", host.model_connection("writer"))
        self.assertIsNone(host.model_connection("no-such-role"))

    def test_2_a_skill_is_found_by_its_number_or_not_at_all(self):
        host = self.host()
        self.assertIsNone(host.skill_folder(9999))
        self.assertIsInstance(host.skill_folder(71), (str, type(None)))

    def test_3_a_setting_reaches_the_one_child_and_never_comes_back(self):
        host, name = self.host(), "UFA_TEST_SETTING"
        ask = f"import os; print(len(os.environ.get('{name}', '')), os.environ.get('{name}'), os.environ.get('PLAIN'))"
        answer = records.check_shape("child_result", self.child(host, ask, settings=[name], environment={"PLAIN": "plain"}))
        self.assertEqual(0, answer["exit_code"], answer["error_output"])
        self.assertTrue(answer["output"].startswith(f"{len(self.SETTING[name])} "), answer["output"])
        self.assertIn("plain", answer["output"])
        self.assertNotIn(self.SETTING[name], repr(answer) + repr(host))
        self.assertTrue(self.child(host, ask)["output"].startswith("0 None"), "a child gets only what is named for it")

    def test_3_a_missing_setting_is_named_and_nothing_is_started(self):
        host = self.host(settings={})
        with self.assertRaises(NotAvailable) as caught:
            self.child(host, "raise SystemExit(9)", settings=["UFA_TEST_SETTING"])
        self.assertIn("UFA_TEST_SETTING", str(caught.exception))
        self.assertEqual(0, self.child(host, "pass", optional_settings=["UFA_TEST_SETTING"])["exit_code"])

    def test_3_a_child_that_fails_or_hangs_says_so(self):
        host = self.host()
        self.assertEqual(7, self.child(host, "raise SystemExit(7)")["exit_code"])
        self.assertTrue(self.child(host, "import time; time.sleep(60)", timeout_seconds=1)["timed_out"])

    def test_4_the_store_gets_a_database_connection(self):
        self.assert_connection(self.host().store_connection())

    def test_5_a_file_is_kept_and_fetched_by_its_path_in_the_run(self):
        host = self.host()
        kept = host.keep_file("client-a", "run-a", "solo/r1.html", b"<p>one</p>")
        self.assertEqual([], records.shape_problems("page_revision", shape("page_revision", html_file=kept)), "an event may carry it")
        self.assertEqual(b"<p>one</p>", host.fetch_file("client-a", "run-a", "solo/r1.html"))
        self.assertEqual(b"<p>one</p>", host.fetch_file("client-a", "run-a", kept))
        self.assertIsInstance(host.run_folder("client-a", "run-a"), str)

    def test_5_no_path_leaves_the_run_and_no_run_reads_another(self):
        host = self.host()
        kept = host.keep_file("client-a", "run-a", "solo/r1.html", b"a")
        for path in ("../run-b/x.html", "solo/../../x", "/x.html", "~x.html", ""):
            with self.assertRaises(Refusal, msg=path):
                host.keep_file("client-a", "run-a", path, b"x")
        for client, run in (("client-b", "run-a"), ("client-a", "run-b")):
            for path in (kept, "solo/r1.html"):
                with self.assertRaises(NotAvailable):
                    host.fetch_file(client, run, path)
        with self.assertRaises(NoClient):
            host.run_folder("", "run-a")

    def test_6_two_workers_never_share_a_session(self):
        host = self.host()
        workers = [records.check_shape("worker", host.start_skill71_worker("client-a", "run-a", role, "Read the packet."))
                   for role in ("builder", "reviewer", "reviewer")]
        started = [w["session_id"] for w in workers if w["state"] == "started"]
        self.assertEqual(len(started), len(set(started)))
        self.assertTrue(all(w["session_id"] is None for w in workers if w["state"] != "started"))

    def test_7_the_same_message_is_said_once(self):
        host = self.host()
        for _ in range(2):
            answer = records.check_shape("owner_message", host.message_owner("client-a", "Your page is ready.", message_key="ready-1"))
            self.assertEqual(("ready-1", "sent"), (answer["message_key"], answer["state"]))
        host.message_owner("client-a", "One more thing.", message_key="ready-2")
        self.assertEqual(["Your page is ready.", "One more thing."], self.said(host))

    def test_8_an_event_is_sent_or_the_answer_says_why_not(self):
        for view, state in (("up", "sent"), ("down", "unreachable"), ("absent", "absent")):
            host = self.host(view=view)
            for _ in range(2):  # a repeat is no fault
                answer = records.check_shape("event_answer", host.send_event(example("step_event")))
                self.assertEqual(state, answer["state"])


# ---- the store ---------------------------------------------------------------------------------------------
class StoreBase(Contract):
    """make(host, now, stage_reporter=None): an empty store. `host` is a stand-in host; `now` a Clock."""

    def store(self, *, view="up", **more):
        self.now = Clock()
        self.host = stand_ins.OpenClawHostStandIn(".", view=view)
        return self.make(host=self.host, now=self.now, **more)


class StoreConnectorContract(Contract):
    """make(): the connector. place(): where a store may be made, inside a folder the test owns."""
    interface = "store_connector"

    def test_it_opens_the_place_it_is_given_as_often_as_asked(self):
        connector, place = self.make(), self.place()
        self.assert_whole(connector)
        for _ in range(2):
            self.assert_connection(connector.connect(place))


class RecordsContract(StoreBase):
    interface = "records"

    def test_what_is_written_is_what_is_read(self):
        store = self.store()
        self.assert_whole(store)
        for kind in records.CONTRACTS:
            if kind not in ("command", "result"):
                record = example(kind)
                store.put(kind, record)
                self.assertEqual(record, store.get("client-a", kind, records.record_id(kind, record)), kind)

    def test_an_invalid_record_is_not_written(self):
        store, bad = self.store(), example("campaign", working_mode="sometimes")
        with self.assertRaises(records.ContractError):
            store.put("campaign", bad)
        self.assertIsNone(store.get("client-a", "campaign", "run-a"))

    def test_a_revision_follows_the_last_one_and_the_old_ones_stay(self):
        store, one = self.store(), example("campaign")
        two = dict(one, revision=2, offer_revision=2)
        store.put("campaign", one)
        store.put("campaign", two)
        for late in (dict(one, offer_revision=9), dict(two, offer_revision=9), dict(two, revision=4)):
            with self.assertRaises(StaleRevision):
                store.put("campaign", late)
        self.assertEqual(two, store.get("client-a", "campaign", "run-a"))
        self.assertEqual(one, store.get("client-a", "campaign", "run-a", revision=1))
        self.assertIsNone(store.get("client-a", "campaign", "run-a", revision=3))
        self.assertEqual([two], store.find("client-a", "campaign"))

    def test_what_is_written_once_is_never_changed(self):
        store, line = self.store(), example("assignment_outcome")
        store.put("assignment_outcome", line)
        store.put("assignment_outcome", line)
        with self.assertRaises(Conflict):
            store.put("assignment_outcome", dict(line, arm="A"))

    def test_a_feature_keeps_a_kind_of_its_own(self):
        store, plan = self.store(), example("stored_record")
        store.put("page_plan", plan)
        self.assertEqual([plan], store.find("client-a", "page_plan", run_id="run-a"))
        self.assertEqual([], store.find("client-a", "page_plan", run_id="run-b"))
        with self.assertRaises(Refusal):
            store.put("other_plan", plan)

    def test_two_clients_never_meet(self):
        store = self.store()
        a, b = example("campaign"), example("campaign", client_id="client-b", offer_revision=7)
        store.put("campaign", a)
        store.put("campaign", b)
        self.assertEqual((a, b), (store.get("client-a", "campaign", "run-a"), store.get("client-b", "campaign", "run-a")))
        self.assertEqual([b], store.find("client-b", "campaign"))
        self.assertIsNone(store.get("client-c", "campaign", "run-a"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                store.get(blank, "campaign", "run-a")
            with self.assertRaises(NoClient):
                store.find(blank, "campaign")

    def test_a_transaction_is_all_or_nothing(self):
        store = self.store()
        with self.assertRaises(ZeroDivisionError):
            with store.transaction("client-a"):
                store.put("campaign", example("campaign"))
                store.emit(example("step_event"))
                raise ZeroDivisionError
        self.assertIsNone(store.get("client-a", "campaign", "run-a"))
        self.assertEqual([], store.events("client-a", "run-a"))
        with store.transaction("client-a"):
            store.put("campaign", example("campaign"))
        self.assertIsNotNone(store.get("client-a", "campaign", "run-a"))

    def test_a_transaction_belongs_to_one_client(self):
        store = self.store()
        with self.assertRaises(Refusal):
            with store.transaction("client-a"):
                store.put("campaign", example("campaign", client_id="client-b"))
        self.assertIsNone(store.get("client-b", "campaign", "run-a"))


class CommandLogContract(StoreBase):
    interface = "command_log"

    def ready(self):
        store = self.store()
        store.put("campaign", example("campaign"))
        return store

    def done(self, asked, **more):
        return records.result_for(asked, "done", "You are driving now.", records.time_text(self.now()),
                                  details={"working_mode": "drive_it_myself"}, **more)

    def test_the_same_request_from_three_doors_is_done_once(self):
        store, first = self.ready(), example("command")
        self.assert_whole(store)
        self.assertIsNone(store.begin_command(first))
        self.assertIsNone(store.result_of("client-a", "request-1"))
        result = store.finish_command(self.done(first))
        self.assertEqual(result, store.result_of("client-a", "request-1"))
        self.assertIsNone(store.result_of("client-b", "request-1"))
        for number, door in enumerate(("chat", "command_line", "command_center")):
            again = dict(first, command_id=f"command-{number + 5}", source_channel=door, origin={"door": "app", "ref": "tab-1"})
            self.assertEqual(result, store.begin_command(again))
        self.assertEqual([], store.open_commands("client-a", "run-a"))

    def test_the_same_key_with_other_content_is_refused(self):
        store, first = self.ready(), example("command")
        store.begin_command(first)
        store.finish_command(self.done(first))
        answer = store.begin_command(dict(first, inputs={"working_mode": "do_it_for_me"}))
        self.assertEqual(("refused", "conflict"), (answer["state"], answer["failure_code"]))

    def test_a_stale_command_is_refused_from_every_door_and_its_key_stays_free(self):
        store = self.ready()
        store.put("campaign", example("campaign", revision=2))
        for door in ("chat", "command_line", "command_center"):
            answer = store.begin_command(example("command", source_channel=door))
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff"), (answer["state"], answer["failure_code"], answer["retry"]))
        self.assertIsNone(store.begin_command(example("command", expected_revision=2)))

    def test_begun_and_never_finished_is_unknown_and_is_not_sent_again(self):
        store, first = self.ready(), example("command")
        store.begin_command(first)
        for _ in range(2):
            answer = store.begin_command(first)
            self.assertEqual(("unknown", "after_reconcile"), (answer["state"], answer["retry"]))
        self.assertEqual([first], store.open_commands("client-a", "run-a"))
        store.finish_command(records.result_for(first, "unknown", "No answer came back.", records.time_text(self.now())))
        self.assertEqual([first], store.open_commands("client-a", "run-a"))
        final = store.finish_command(self.done(first))  # read back from the provider
        self.assertEqual(final, store.begin_command(first))

    def test_a_final_result_is_never_replaced(self):
        store, first = self.ready(), example("command")
        with self.assertRaises(Refusal):
            store.finish_command(self.done(first))
        store.begin_command(first)
        store.finish_command(self.done(first))
        with self.assertRaises(Conflict):
            store.finish_command(self.done(first, observed_version=9))

    def test_one_key_for_two_clients_is_two_requests(self):
        store, first = self.ready(), example("command")
        store.put("campaign", example("campaign", client_id="client-b"))
        self.assertIsNone(store.begin_command(first))
        self.assertIsNone(store.begin_command(dict(first, client_id="client-b")))


class EmitterContract(StoreBase):
    """The one sender of step, card and named events."""
    interface = "emitter"
    KINDS = ("step_event", "card_event", "named_event")

    def ready(self, **more):
        store = self.store(**more)
        store.put("campaign", example("campaign"))
        return store

    def test_step_card_and_named_events_arrive_once_and_in_order(self):
        store = self.ready()
        self.assert_whole(store)
        sent = [store.emit(example(kind)) for kind in self.KINDS]
        for event in sent:
            store.emit(dict(event))
        self.assertEqual(sent, store.events("client-a", "run-a"))
        self.assertEqual(sent[1:], store.events("client-a", "run-a", after="event-1"))
        for _ in range(2):
            self.assertEqual(0, records.check_shape("delivery", store.deliver("client-a"))["left"])
        self.assertEqual(sent, self.host.sent)

    def test_an_invalid_event_is_refused(self):
        store = self.ready()
        for bad in (example("step_event", step="page.dream"), example("step_event", stage="pages", stage_state="resting"),
                    example("card_event", card_kind="poster"), example("card_event", html_file="/tmp/x.html"),
                    example("named_event", body={"working_mode": "sometimes"})):
            with self.assertRaises(records.ContractError):
                store.emit(bad)
        self.assertEqual([], store.events("client-a", "run-a"))

    def test_an_event_id_is_never_used_for_something_else(self):
        store = self.ready()
        store.emit(example("step_event"))
        with self.assertRaises(Conflict):
            store.emit(example("step_event", line="Something else"))

    def test_the_board_fields_and_the_origin_come_through_as_sent(self):
        store = self.ready()
        full = example("step_event", state="waiting", stage="pages", stage_state="waiting_on_owner", approval_id="approval-1",
                       result_ref="runs/run-a/solo/r1.html", origin={"door": "claude-nine", "ref": "terminal-1"})
        self.assertEqual(full, store.emit(full))
        store.deliver("client-a")
        self.assertEqual([full], self.host.sent)

    def test_the_running_commands_origin_goes_on_a_step_or_card_that_names_none_ahead_of_the_campaigns(self):
        store = self.store(stage_reporter=stand_ins.StageReporterStandIn())
        store.put("campaign", example("campaign", origin={"door": "chat", "ref": "turn-1"}))
        app = {"door": "app", "ref": "tab-1"}
        store.origin = app
        given = [example(kind) for kind in self.KINDS]
        for event in given:
            self.assertNotIn("origin", event)
        self.assertEqual([app, app, None], [store.emit(event).get("origin") for event in given])
        own = {"door": "claude-nine", "ref": "terminal-1"}
        self.assertEqual(own, store.emit(example("step_event", event_id="event-own", origin=own))["origin"])
        store.origin = None
        self.assertEqual(app, store.emit(given[0])["origin"], "told again later, it is the same event")
        self.assertEqual("chat", store.emit(example("step_event", event_id="event-later"))["origin"]["door"])

    def test_a_view_that_is_down_or_absent_loses_nothing(self):
        for view, answer in (("down", "unreachable"), ("absent", "absent")):
            store = self.ready(view=view)
            sent = [store.emit(example(kind)) for kind in self.KINDS]
            told = store.deliver("client-a")
            self.assertEqual((3, answer), (told["left"], told["last_answer"]))
            self.host.view = "up"
            store.deliver("client-a")
            self.assertEqual(sent, self.host.sent)

    def test_a_view_that_does_not_know_the_campaign_hears_of_it_first(self):
        store = self.ready(view="new")
        sent = [store.emit(example(kind)) for kind in self.KINDS]
        store.deliver("client-a")
        self.assertEqual(["run"] + [e["event_type"] for e in sent], [e["event_type"] for e in self.host.sent])
        self.assertEqual(example("campaign"), self.host.sent[0]["body"]["campaign"])
        self.assertEqual(sent, self.host.sent[1:])

    def test_the_stage_reporter_adds_the_board_fields(self):
        store = self.ready(stage_reporter=stand_ins.StageReporterStandIn())
        self.assertEqual(("pages", "working"), tuple(store.emit(example("step_event"))[k] for k in ("stage", "stage_state")))

    def test_two_clients_never_meet(self):
        store = self.ready()
        store.emit(example("step_event"))
        store.put("campaign", example("campaign", client_id="client-b"))
        theirs = store.emit(example("step_event", client_id="client-b", line="Another client's page"))
        self.assertEqual([theirs], store.events("client-b", "run-a"))
        store.deliver("client-b")
        self.assertIn(theirs, self.host.sent)
        with self.assertRaises(NoClient):
            store.events("", "run-a")


class JobQueueContract(StoreBase):
    interface = "job_queue"

    def job(self, number=1, **changes):
        return example("job", job_id=f"job-{number}", request_key=f"key-{number}", **changes)

    def test_a_job_is_queued_once_and_claimed_by_one_runner(self):
        store = self.store()
        self.assert_whole(store)
        self.assertEqual(self.job(), store.add_job(self.job()))
        self.assertEqual("job-1", store.add_job(dict(self.job(), job_id="job-9"))["job_id"])
        with self.assertRaises(Conflict):
            store.add_job(dict(self.job(), inputs={"page_key": "other"}))
        mine = store.claim_job("client-a", "runner-1", 60)
        self.assertEqual(("running", "runner-1"), (mine["state"], mine["runner"]))
        self.assertIsNone(store.claim_job("client-a", "runner-2", 60))
        self.assertEqual("done", store.finish_job("client-a", "job-1", "runner-1", "done", result_ref="runs/run-a/x.json")["state"])
        self.now.forward(3600)
        self.assertIsNone(store.claim_job("client-a", "runner-2", 60), "a finished job is never run again")
        self.assertEqual("done", store.add_job(self.job())["state"])

    def test_a_claim_that_runs_out_goes_back(self):
        store = self.store()
        store.add_job(self.job())
        store.claim_job("client-a", "runner-1", 60)
        self.now.forward(61)
        self.assertEqual("runner-2", store.claim_job("client-a", "runner-2", 60)["runner"])
        with self.assertRaises(LostLease):
            store.finish_job("client-a", "job-1", "runner-1", "done")

    def test_a_runner_takes_only_what_it_asked_for_oldest_first(self):
        store = self.store()
        store.add_job(self.job(1, doer="agent"))
        store.add_job(self.job(2, doer="no_model"))
        store.add_job(self.job(3, doer="no_model", run_id="run-b"))
        store.add_job(self.job(4, client_id="client-b"))
        self.assertEqual("job-2", store.claim_job("client-a", "tick", 60, doer="no_model")["job_id"])
        self.assertEqual("job-3", store.claim_job("client-a", "tick", 60, run_id="run-b")["job_id"])
        self.assertEqual("job-1", store.claim_job("client-a", "tick", 60)["job_id"])
        self.assertIsNone(store.claim_job("client-a", "tick", 60))
        self.assertEqual(["job-4"], [j["job_id"] for j in store.jobs("client-b", "run-a")])
        with self.assertRaises(NoClient):
            store.claim_job("", "tick", 60)

    def test_stopping_leaves_what_is_running(self):
        store = self.store()
        for number in (1, 2, 3):
            store.add_job(self.job(number))
        store.claim_job("client-a", "runner-1", 60)
        store.claim_job("client-a", "runner-1", 60)
        store.finish_job("client-a", "job-2", "runner-1", "waiting")
        self.assertEqual("queued", store.wake_job("client-a", "job-2")["state"])
        self.assertEqual(["job-2", "job-3"], store.stop_jobs("client-a", "run-a"))
        self.assertEqual(["running", "stopped", "stopped"], [j["state"] for j in store.jobs("client-a", "run-a")])


class LeasesContract(StoreBase):
    interface = "leases"

    def test_one_holder_at_a_time_and_the_late_one_writes_nothing(self):
        store = self.store()
        self.assert_whole(store)
        first = records.check_shape("lease", store.take_lease("client-a", "writer", "mac", 60))
        self.assertIsNone(store.take_lease("client-a", "writer", "server", 60))
        self.assertIsNotNone(store.take_lease("client-b", "writer", "server", 60))
        self.assertEqual(first["epoch"], store.take_lease("client-a", "writer", "mac", 60)["epoch"])
        with store.transaction("client-a", lease=first):
            store.put("campaign", example("campaign"))
        self.now.forward(61)
        second = store.take_lease("client-a", "writer", "server", 60)
        self.assertGreater(second["epoch"], first["epoch"])
        with self.assertRaises(LostLease):
            with store.transaction("client-a", lease=first):
                store.put("campaign", example("campaign", revision=2))
        self.assertEqual(1, store.get("client-a", "campaign", "run-a")["revision"])
        store.give_back(first)  # not its lease any more: nothing happens
        self.assertIsNone(store.take_lease("client-a", "writer", "mac", 60))
        store.give_back(second)
        self.assertIsNotNone(store.take_lease("client-a", "writer", "mac", 60))


class StoreContract(RecordsContract, CommandLogContract, EmitterContract, JobQueueContract, LeasesContract):
    """All five at once, for the real store."""

    def assert_whole(self, module):
        self.assertEqual([], missing_parts(module, interfaces.Store))

    def ready(self, **more):
        return EmitterContract.ready(self, **more)


# ---- modules that carry out actions, and modules that answer questions ---------------------------------------
class ModuleContract(Contract):
    """make(world): the module `interface`, ready to carry out the frozen example of each of its actions
    with the approval `approval-1`. world is "works"; "refuses" when the provider says no; "no_answer" when
    the request is sent and no answer comes back. Set `offline` to the actions that send nothing out."""
    offline = ()

    def ask(self, name, **changes):
        needs = tables.actions()[name]["approval"]
        return command(name, approval_refs=["approval-1"] if needs else [], **changes)

    def mine(self):
        return [name for name, action in tables.actions().items() if action["module"] == self.interface]

    def test_every_action_gives_a_checked_result_that_carries_the_request_back(self):
        self.assertTrue(self.mine(), self.interface)
        for name in self.mine():
            module, asked = self.make("works"), self.ask(name)
            self.assert_whole(module)
            self.assertEqual(self.interface, module.module)
            result = records.check("result", module.handle(copy.deepcopy(asked)))
            self.assertEqual("done", result["state"], f"{name}: {result['message']}")
            for key in ("client_id", "location_id", "run_id", "command_id", "request_key", "action"):
                self.assertEqual(asked[key], result[key])

    def test_a_missing_yes_stops_it(self):
        for name in self.mine():
            if tables.actions()[name]["approval"]:
                result = records.check("result", self.make("works").handle(command(name)))
                self.assertEqual(("refused", "not_authorized", "after_owner"), (result["state"], result["failure_code"], result["retry"]), name)

    def test_an_answer_that_never_came_is_unknown_never_done(self):
        for name in self.mine():
            if name not in self.offline:
                result = records.check("result", self.make("no_answer").handle(self.ask(name)))
                self.assertEqual(("unknown", "after_reconcile"), (result["state"], result["retry"]), name)

    def test_a_refusal_is_told_and_not_hidden(self):
        for name in self.mine():
            if name not in self.offline:
                result = records.check("result", self.make("refuses").handle(self.ask(name)))
                self.assertIn(result["state"], ("failed", "refused"), name)
                self.assertTrue(result["recovery_action"])

    def test_another_modules_action_is_refused(self):
        other = "report.send" if self.interface != "report_delivery" else "page.build"
        result = records.check("result", self.make("works").handle(command(other, approval_refs=["approval-1"])))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))

    def test_a_command_that_breaks_its_contract_is_not_carried_out(self):
        for name in self.mine():
            broken = self.ask(name)
            broken["inputs"]["something_else"] = 1
            with self.assertRaises(records.ContractError):
                self.make("works").handle(broken)


class QuestionContract(Contract):
    """make_ready(): the module `interface` holding facts for client-a and none for any other client, so
    that each question of interfaces.QUESTIONS has an answer for client-a."""

    def test_an_answer_has_its_shape_and_only_the_client_asked_for(self):
        for method, question in QUESTIONS[self.interface].items():
            module = self.make_ready()
            self.assertEqual([], missing_parts(module, interfaces.INTERFACES[self.interface].protocol))
            answer = getattr(module, method)("client-a", *question.args)
            self.assertIsNotNone(answer, method)
            for item in answer if question.many else [answer]:
                kind = question.returns
                if kind.startswith("kind:"):
                    self.assertEqual(kind[5:], records.check("stored_record", item)["kind"])
                elif kind in records.KINDS:
                    records.check(kind, item)
                else:
                    records.check_shape(kind, item)
                self.assertIn(item.get("client_id", "client-a"), ("client-a",))
            self.assertIn(getattr(module, method)("client-b", *question.args), (None, []), method)
            for blank in ("", None):
                with self.assertRaises(NoClient, msg=method):
                    getattr(module, method)(blank, *question.args)


# ---- permission --------------------------------------------------------------------------------------------------
class ApprovalsContract(ModuleContract):
    """Also decide(module, approval_id, status): the owner answers, outside the engine."""
    interface = "approvals"

    def asked(self, module):
        return module.handle(self.ask("approval.ask"))["details"]["approval_id"]

    def test_asking_makes_one_pending_request_and_no_yes(self):
        module = self.make("works")
        approval_id = self.asked(module)
        self.assertEqual(approval_id, module.handle(self.ask("approval.ask", command_id="command-2", request_key="request-2"))["details"]["approval_id"])
        approval = records.check_shape("approval", module.read("client-a", approval_id))
        self.assertEqual(("pending", None), (approval["status"], approval["decided_by"]))
        self.assertIsNone(module.read("client-b", approval_id))
        self.assertIsNone(module.read("client-a", "approval-made-up"))
        with self.assertRaises(NoClient):
            module.read("", approval_id)

    def test_the_first_decision_stands(self):
        module = self.make("works")
        approval_id = self.asked(module)
        self.decide(module, approval_id, "approved")
        first = module.read("client-a", approval_id)
        self.decide(module, approval_id, "changes_requested")
        self.assertEqual("approved", first["status"])
        self.assertEqual(first, module.read("client-a", approval_id))

    def test_only_a_decided_yes_to_publish_is_copied_for_the_publish_gate(self):
        module = self.make("works")
        approval_id = self.asked(module)
        with self.assertRaises(NotAuthorized):
            module.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"])
        self.decide(module, approval_id, "approved")
        records.check_shape("publish_gate", module.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"]))
        for client, run, wanted in (("client-b", "run-a", approval_id), ("client-a", "run-b", approval_id), ("client-a", "run-a", "approval-made-up")):
            with self.assertRaises(NotAuthorized):
                module.copy_for_publish_gate(client, run, wanted, ["page-1"])


class AuthorityContract(Contract):
    """make(approvals, store, now): `approvals` and `store` are stand-ins."""
    interface = "authority"

    def setUp(self):
        self.now = Clock()
        self.approvals, self.store = stand_ins.ApprovalsStandIn(now=self.now), stand_ins.StoreStandIn(now=self.now)
        self.asked = command("page.publish", approval_refs=["approval-1"])
        self.page = shape("approval")["request"]["object"]

    def plant(self, request=None, **changes):
        self.approvals.plant(shape("approval", request={**shape("approval")["request"], **(request or {})}, **changes))
        return self.make(approvals=self.approvals, store=self.store, now=self.now)

    def refused(self, authority, asked=None, kind="publish", page=None, **more):
        with self.assertRaises(NotAuthorized):
            authority.check(asked or self.asked, kind, page or self.page, **more)

    def test_a_current_yes_for_exactly_this_gives_a_grant(self):
        authority = self.plant()
        self.assert_whole(authority)
        grant = records.check_shape("grant", authority.check(self.asked, "publish", self.page))
        self.assertEqual("approval-1", grant["approval_id"])

    def test_anything_else_is_refused(self):
        ok = self.plant()
        self.refused(ok, asked=dict(self.asked, approval_refs=[]))
        self.refused(ok, asked=dict(self.asked, approval_refs=["yes"]))
        self.refused(ok, asked=dict(self.asked, client_id="client-b"))
        self.refused(ok, asked=dict(self.asked, location_id="location-b"))
        self.refused(ok, asked=dict(self.asked, action="page.restore"))
        self.refused(ok, kind="paid_launch")
        self.refused(ok, page=dict(self.page, id="run-a:creators:A"))
        self.refused(ok, page=dict(self.page, revision=2))
        self.refused(ok, amount={"amount_minor": 100, "currency": "USD"})
        for status in ("pending", "changes_requested", "revoked", "superseded", "expired"):
            self.refused(self.plant(status=status))
        self.refused(self.plant(decided_by={"kind": "agent", "id": "worker-1"}))
        self.refused(self.plant(decided_by=None))

    def test_it_is_asked_again_at_the_moment_of_action(self):
        authority = self.plant()
        authority.check(self.asked, "publish", self.page)
        self.now.time = datetime(2027, 1, 1, tzinfo=self.now.time.tzinfo)
        self.refused(authority)
        self.now.time -= timedelta(days=1)
        self.approvals.plant(shape("approval", status="revoked"))
        self.refused(authority)

    def test_money_stays_inside_the_yes(self):
        limit = {"amount_minor": 5000, "currency": "USD"}
        asked = command("ads.launch", approval_refs=["approval-1"])
        ads = {"kind": "ad_set", "id": "ads-1", "revision": 1}
        authority = self.plant({"kind": "paid_launch", "action": "ads.launch", "object": ads, "amount": limit})
        self.assertEqual(limit, authority.check(asked, "paid_launch", ads, amount=limit)["amount"])
        for amount in ({"amount_minor": 5001, "currency": "USD"}, {"amount_minor": 5000, "currency": "EUR"}, None):
            self.refused(authority, asked, "paid_launch", ads, amount=amount)

    def test_a_yes_covers_the_steps_it_is_made_of_and_no_other(self):
        test = {"kind": "experiment", "id": "experiment-1", "revision": 1}
        authority = self.plant({"kind": "traffic_routing", "action": "split.start", "object": test})
        step = command("convert_flow.split_step", approval_refs=["approval-1"])
        self.assertEqual("convert_flow.split_step", authority.check(step, "traffic_routing", test)["action"])
        self.refused(authority, command("split.finish", approval_refs=["approval-1"]), "traffic_routing", test)
        self.refused(authority, step, "traffic_routing", dict(test, id="experiment-2"))
        authority = self.plant({"kind": "traffic_routing", "action": "convert_flow.split_step", "object": test})
        self.refused(authority, command("split.start", approval_refs=["approval-1"]), "traffic_routing", test)

    def test_an_interruption_stops_the_unsent_and_sets_the_unanswered_aside(self):
        authority = self.plant()
        self.store.add_job(example("job"))
        self.store.begin_command(command("report.send", approval_refs=["approval-1"], command_id="command-7"))
        answer = records.check_shape("interruption", authority.interrupt("client-a", "run-a"))
        self.assertEqual((["job-1"], ["command-7"]), (answer["stopped_jobs"], answer["to_reconcile"]))


class ModelsContract(Contract):
    """make(host, local_only): `host` is a stand-in host."""
    interface = "models"

    def models(self, local_only=False):
        self.host = stand_ins.OpenClawHostStandIn(".")
        return self.make(host=self.host, local_only=local_only)

    def test_a_role_gives_the_hosts_own_connection_and_nothing_is_sent(self):
        models = self.models()
        self.assert_whole(models)
        found = records.check_shape("model_connection", models.connection("writer"))
        self.assertEqual(self.host.model_connection("writer"), found)
        self.assertEqual(([], []), (self.host.children, self.host.sent))

    def test_it_never_falls_back_by_itself(self):
        models = self.models()
        with self.assertRaises(NotAvailable):
            models.connection("no-such-role")
        with self.assertRaises(NotAvailable):
            models.connection("reviewer", avoid_model="reviewer-model")
        self.assertEqual("reviewer-model", models.connection("reviewer", avoid_model="writer-model")["model"])

    def test_local_only_lets_no_remote_model_through(self):
        models = self.models(local_only=True)
        self.assertTrue(models.local_only)
        self.assertTrue(models.connection("checker")["local"])
        with self.assertRaises(NotAvailable):
            models.connection("writer")


# ---- steps and hand-overs --------------------------------------------------------------------------------------------
class StageReporterContract(Contract):
    """make(): the stage reporter."""
    interface = "stage_reporter"
    STAGES = ("plan", "ads", "pictures", "pages", "follow-up")

    def test_every_step_on_the_board_has_one_stage_and_no_other_has_any(self):
        reporter = self.make()
        self.assert_whole(reporter)
        for step, about in tables.steps().items():
            self.assertIn(reporter.stage_of(step), self.STAGES if about["on_board"] else (None,), step)
        self.assertIsNone(reporter.stage_of("page.dream"), "a step that is not on the list makes no card")

    def told(self, *events, campaign=None):
        reporter, earlier = self.make(), []
        for number, event in enumerate(events):
            event = example("step_event", event_id=f"event-{number}", **event)
            answer = records.check("step_event", reporter.add_stage(dict(event), campaign or example("campaign"), list(earlier)))
            self.assertEqual(event, {k: answer[k] for k in event}, "what the step said is not changed")
            earlier.append(answer)
        return earlier

    def test_the_stage_state_follows_the_step(self):
        events = [{"step": "page.words", "state": "now"}, {"step": "page.look", "state": "now"},
                  {"step": "page.approve", "state": "waiting", "approval_id": "approval-1"}, {"step": "page.approve", "state": "done"},
                  {"step": "page.install", "state": "failed"}, {"step": "page.install", "state": "now"},
                  {"step": "page.install", "state": "done", "result_ref": "https://www.example.com/preview/solo"},
                  {"step": "page.publish", "state": "done", "result_ref": "https://www.example.com/solo"}]
        first, again = self.told(*events), self.told(*events)
        states = [e["stage_state"] for e in first]
        self.assertEqual(["working", "checking", "waiting_on_owner", "working", "failed", "working"], states[:6])
        self.assertEqual("done", states[-1], "whichever of the two is this stage's last step, both are done now")
        self.assertEqual({"pages"}, {e["stage"] for e in first})
        self.assertEqual(first, again, "the same steps give the same stages")

    def test_done_needs_the_last_step_and_a_result(self):
        states = [e["stage_state"] for e in self.told({"step": "page.words", "state": "done", "result_ref": "runs/run-a/x.md"},
                                                      {"step": "page.publish", "state": "done"})]
        self.assertNotIn("done", states)

    def test_a_step_that_makes_no_card_gets_no_stage(self):
        self.assertNotIn("stage", self.told({"step": "report.write", "state": "now"})[0])

    def test_the_origin_is_the_steps_own_or_the_campaigns(self):
        campaign = example("campaign", origin={"door": "chat"})
        doors = [e["origin"]["door"] for e in self.told({"step": "page.words", "state": "now"},
                 {"step": "page.look", "state": "now", "origin": {"door": "claude-nine"}}, campaign=campaign)]
        self.assertEqual(["chat", "claude-nine"], doors)

    def test_when_a_work_order_is_allowed(self):
        allowed = self.make().work_order_allowed
        self.assertTrue(allowed(example("campaign"), "agent", {"door": "chat"}))
        self.assertTrue(allowed(example("campaign"), "agent", {"door": "schedule"}))
        for campaign, doer, door in ((example("campaign"), "agent", "app"), (example("campaign"), "agent", "claude-nine"),
                                     (example("campaign"), "no_model", "chat"), (example("campaign", working_mode="drive_it_myself"), "agent", "chat")):
            self.assertFalse(allowed(campaign, doer, {"door": door}))


class WorkOrdersContract(Contract):
    """make(store, stage_reporter, now, board="up" | "down"): the first three are stand-ins."""
    interface = "work_orders"

    def orders(self, board="up"):
        now = Clock()
        self.store = stand_ins.StoreStandIn(now=now)
        return self.make(store=self.store, stage_reporter=stand_ins.StageReporterStandIn(), now=now, board=board)

    def queue(self, orders, step="page.words", campaign=None, **more):
        return orders.queue_step(campaign or example("campaign"), step, "page.build", {"page_key": "solo"},
                                 **{"doer": "agent", "department": "web-development", "origin": {"door": "chat"}, **more})

    def test_a_step_is_one_job_and_a_stage_one_card(self):
        orders = self.orders()
        self.assert_whole(orders)
        first, again, second = self.queue(orders), self.queue(orders), self.queue(orders, "page.design")
        self.assertEqual(first, again)
        self.assertEqual([first, second], self.store.jobs("client-a", "run-a"))
        cards = [records.check_shape("work_order", orders.post_work_order(example("campaign"), job)) for job in (first, first, second)]
        self.assertTrue(all(card["posted"] for card in cards))
        self.assertEqual(1, len({card["card_ref"] for card in cards}))

    def test_no_card_when_it_is_not_an_agents_step(self):
        orders, driving = self.orders(), example("campaign", working_mode="drive_it_myself")
        for campaign, more in ((None, {"origin": {"door": "app"}}), (None, {"origin": {"door": "claude-nine"}}), (None, {"doer": "no_model"}), (driving, {})):
            job = self.queue(orders, campaign=campaign, **more)
            answer = orders.post_work_order(campaign or example("campaign"), dict(job, doer=more.get("doer", "agent"), origin=more.get("origin", {"door": "chat"})))
            self.assertEqual((False, None), (answer["posted"], answer["card_ref"]))
            self.assertTrue(answer["reason"])

    def test_with_the_board_down_the_job_waits_in_the_store(self):
        orders = self.orders(board="down")
        job = self.queue(orders)
        self.assertFalse(orders.post_work_order(example("campaign"), job)["posted"])
        self.assertEqual("queued", self.store.jobs("client-a", "run-a")[0]["state"])


class DispatcherContract(Contract):
    """make(store, now): a dispatcher whose own three actions and the five no-model ones can be carried
    out. `store` is a stand-in with the campaign in it."""
    interface = "dispatcher"

    def dispatcher(self):
        now = Clock()
        self.store = stand_ins.StoreStandIn(now=now)
        self.store.put("campaign", example("campaign"))
        return self.make(store=self.store, now=now)

    def test_three_doors_one_result(self):
        dispatcher = self.dispatcher()
        self.assert_whole(dispatcher)
        first = records.check("result", dispatcher.submit(example("command")))
        self.assertEqual("done", first["state"], first["message"])
        for door in ("command_line", "command_center"):
            self.assertEqual(first, dispatcher.submit(example("command", source_channel=door, command_id="command-9")))

    def test_the_five_that_need_no_model(self):
        self.assertEqual(set(tables.no_model_actions()), set(self.dispatcher().no_model_commands()))

    def test_a_new_action_is_registered_and_a_name_only_once(self):
        dispatcher, handled = self.dispatcher(), []

        def handler(asked):
            handled.append(asked["command_id"])
            return records.result_for(asked, "done", "Done.", "2026-12-22T14:30:00Z")
        asked = example("command", action="sample.wave", target={"kind": "tag", "id": "tag-1"}, inputs={}, expected_revision=0)
        self.assertEqual("unsupported", dispatcher.submit(asked)["failure_code"])
        dispatcher.register("sample.wave", {"type": "object"}, handler, no_model=True)
        for _ in range(2):
            self.assertEqual("done", dispatcher.submit(asked)["state"])
        self.assertEqual(["command-1"], handled)
        self.assertIn("sample.wave", dispatcher.no_model_commands())
        with self.assertRaises(Conflict):
            dispatcher.register("campaign.set_mode", {"type": "object"}, handler)

    def test_a_registered_action_takes_only_the_inputs_it_was_registered_with(self):
        dispatcher, handled = self.dispatcher(), []

        def handler(asked):
            handled.append(asked["request_key"])
            return records.result_for(asked, "done", "Done.", "2026-12-22T14:30:00Z")
        dispatcher.register("sample.wave", {"type": "object", "additionalProperties": False, "required": ["mode"],
                                            "properties": {"mode": {"enum": ["slow", "fast"]}}}, handler)
        asked = example("command", action="sample.wave", target={"kind": "tag", "id": "tag-1"}, inputs={"mode": "slow"}, expected_revision=0)
        for inputs, field in (({"mode": "wrong"}, "inputs.mode"), ({}, "inputs.mode"), ({"mode": "slow", "extra": 1}, "inputs.extra")):
            with self.assertRaises(records.ContractError, msg=inputs) as caught:
                dispatcher.submit(dict(asked, inputs=inputs))
            self.assertEqual([field], [problem.where for problem in caught.exception.problems])
        self.assertEqual(([], []), (handled, self.store.open_commands("client-a", "run-a")), "nothing was begun")
        for number in (1, 1, 2, 2):  # the refused inputs left request-1 free
            self.assertEqual("done", dispatcher.submit(dict(asked, command_id=f"command-{number}", request_key=f"request-{number}"))["state"])
        self.assertEqual(["request-1", "request-2"], handled)


# ---- pages and routes ----------------------------------------------------------------------------------------------------
class RoutesContract(ModuleContract):
    """make(world, destination=None): the routes of client-a's campaign run-a, with this one Destination
    stored when it is given."""
    interface = "routes"
    offline = ("destination.save",)

    def routes(self):
        return self.make("works", destination=example("destination"))

    def choose(self, **click):
        return records.check_shape("page_choice", self.routes().choose_page(example("destination"), shape("click", **click)))

    def test_a_link_leads_to_its_promise(self):
        routes = self.routes()
        self.assert_whole(routes)
        found = records.check_shape("resolved_source", routes.resolve("client-a", "run-a", {"aud": "solo"}))
        self.assertEqual(("promise-1", "destination-1"), (found["promise_id"], found["destination_id"]))
        self.assertIn(routes.resolve("client-a", "run-a", {"aud": "nobody"})["source_precision"], ("default", "unknown"))
        self.assertIsNone(routes.resolve("client-b", "run-a", {"aud": "solo"})["promise_id"])
        with self.assertRaises(NoClient):
            routes.resolve("", "run-a", {})

    def test_an_approved_tag_finds_its_page_and_nothing_else_does(self):
        self.assertEqual(("solo", "ad_set"), tuple(self.choose()[k] for k in ("page_key", "source_precision")))
        for labels in ({}, {"aud": "nobody"}, {"aud": "https://elsewhere.example.com"}):
            self.assertEqual(("main", "default"), tuple(self.choose(labels=labels)[k] for k in ("page_key", "source_precision")))
        self.assertEqual("main", self.choose(labels={"aud": "creators"})["page_key"], "a draft page takes no traffic")

    def test_an_own_answer_replaces_the_remembered_page_and_an_ad_tag_does_not(self):
        self.assertEqual("main", self.choose(remembered_page="main")["page_key"])
        own = self.choose(remembered_page="main", labels={"aud": "solo", "pick": "1"}, link_from="quiz")
        self.assertEqual(("solo", "own_answer"), (own["page_key"], own["source_precision"]))

    def test_only_a_running_test_on_this_page_splits_it(self):
        routes, destination, running = self.routes(), example("destination"), example("experiment")

        def versions(page, test):
            return records.check_shape("page_versions", routes.page_versions(destination, page, test))
        self.assertEqual({"takes_traffic": True, "versions": ["A", "B"]}, versions("solo", running))
        for test in (None, dict(running, state="planned"), dict(running, state="restored")):
            self.assertEqual(["A"], versions("solo", test)["versions"])
        self.assertEqual(["A"], versions("main", running)["versions"])
        self.assertEqual({"takes_traffic": False, "versions": []}, versions("creators", None))

    def test_each_link_is_that_pages_own_address(self):
        links = self.routes().links("client-a", "run-a")
        addresses = {p["page_key"]: p["address"] for p in example("destination")["pages"]}
        self.assertTrue(links)
        for link in links:
            records.check_shape("link", link)
            self.assertTrue(link["address"].startswith(addresses[link["page_key"]]))
        self.assertIsNone(self.routes().links("client-b", "run-a"))


class ChooserContract(Contract):
    """make(): the chooser."""
    interface = "chooser"

    def test_the_script_goes_first_and_is_found_again(self):
        chooser = self.make()
        self.assert_whole(chooser)
        script = chooser.script(example("destination"))
        self.assertEqual(script, chooser.script(example("destination")))
        self.assertIn("https://www.example.com/solo", script)
        self.assertTrue(chooser.carried_by(script + "<style></style><section>Hello</section>"))
        self.assertFalse(chooser.carried_by("<section>Hello</section>" + script))
        self.assertFalse(chooser.carried_by("<section>Hello</section>"))


# ---- numbers and tests ------------------------------------------------------------------------------------------------------
class OutcomesContract(Contract):
    """make(): an empty ledger."""
    interface = "outcomes"

    def line(self, number=1, **changes):
        return example("assignment_outcome", **{"record_id": f"line-{number}", "provider_key": f"delivery-{number}", **changes})

    def assignment(self, number, **changes):
        return self.line(number, **{"record_type": "assignment", "outcome_key": None, "outcome_kind": None, "status": "received", **changes})

    def counts(self, ledger, **more):
        found = ledger.counts("client-a", "location-a", "run-a", **more)
        return found and records.check_shape("outcome_counts", found)

    def test_a_result_is_counted_once_however_often_it_is_reported(self):
        ledger = self.make()
        self.assert_whole(ledger)
        self.assertIsNone(self.counts(ledger), "nothing recorded is not nought")
        self.assertTrue(ledger.record(self.line()))
        for again in (self.line(), self.line(2, provider_key="delivery-1"), self.line(3)):  # same line, same delivery, same business result
            self.assertFalse(ledger.record(again))
        self.assertEqual({"registration": 1}, self.counts(ledger)["by_kind"])

    def test_a_past_assignment_is_never_moved(self):
        ledger = self.make()
        self.assertTrue(ledger.record(self.assignment(1, arm="A")))
        self.assertFalse(ledger.record(self.assignment(2, arm="B")))
        self.assertEqual(1, self.counts(ledger, experiment_id="experiment-1", arm="A")["assigned"])
        self.assertIsNone(self.counts(ledger, experiment_id="experiment-1", arm="B"))

    def test_a_late_status_is_the_last_word(self):
        ledger = self.make()
        ledger.record(self.line())
        self.assertTrue(ledger.record(self.line(2, record_type="status_change", status="cancelled", event_at="2026-12-23T00:00:00Z")))
        self.assertEqual({}, self.counts(ledger)["by_kind"])

    def test_two_clients_may_use_one_id_and_a_test_event_is_not_counted(self):
        ledger = self.make()
        ledger.record(self.line())
        self.assertTrue(ledger.record(self.line(client_id="client-b")))
        self.assertTrue(ledger.record(self.line(9, outcome_key="submission-9", environment="test")))
        self.assertEqual({"registration": 1}, self.counts(ledger)["by_kind"])


    def test_a_period_and_an_age_narrow_the_count(self):
        ledger, early, late = self.make(), "2026-12-01T00:00:00Z", "2026-12-20T00:00:00Z"
        december = {"start": "2026-12-01T00:00:00Z", "end": "2026-12-15T00:00:00Z"}
        for number, assigned in ((1, early), (2, late)):
            unit = {"unit_id": f"visit-{number}", "assigned_at": assigned}
            ledger.record(self.assignment(number, event_at=assigned, **unit))
            ledger.record(self.line(number + 2, outcome_key=f"submission-{number}", event_at=late if number == 2 else "2026-12-16T00:00:00Z", **unit))
        ledger.record(self.line(5, outcome_key="class-1", outcome_kind="attendance", status="attended", unit_id="visit-1", assigned_at=early, event_at=late))
        cohort = self.counts(ledger, experiment_id="experiment-1", period=december, mature_before="2026-12-18T00:00:00Z")
        self.assertEqual((1, {"attendance": 1, "registration": 1}), (cohort["assigned"], cohort["by_kind"]), "a visitor assigned in it counts, whenever the result came")
        self.assertEqual({"attendance": 1, "registration": 1}, cohort["mature_by_kind"])
        self.assertEqual({}, self.counts(ledger, period=december)["by_kind"], "with no experiment, only what happened in it")
        self.assertEqual({"attendance": 1, "registration": 1}, self.counts(ledger, mature_before="2026-12-18T00:00:00Z")["mature_by_kind"])
        self.assertEqual(5, len(ledger.lines("client-a", "location-a", "run-a")))
        self.assertEqual(1, len(ledger.lines("client-a", "location-a", "run-a", period=december)))
        self.assertIsNone(ledger.lines("client-b", "location-a", "run-a"))


class ReconciliationContract(Contract):
    """make(): a reconciler with no sources."""
    interface = "reconciliation"

    def test_a_missing_source_stays_missing(self):
        module = self.make()
        self.assert_whole(module)
        module.register_source("forms", lambda client_id, run_id, period: shape("source_reading"))
        good = records.check_shape("reconciliation", module.reconcile("client-a", "run-a", PERIOD))
        self.assertTrue(good["trusted"])
        module.register_source("meta", lambda client_id, run_id, period: None)
        found = records.check_shape("reconciliation", module.reconcile("client-a", "run-a", PERIOD))
        self.assertFalse(found["trusted"])
        self.assertEqual({"forms": 42, "meta": None}, {s["name"]: s["total"] for s in found["sources"]})
        with self.assertRaises(Conflict):
            module.register_source("meta", lambda *_: None)

    def test_no_source_at_all_is_not_trusted(self):
        self.assertFalse(self.make().reconcile("client-a", "run-a", PERIOD)["trusted"])


class DecisionsContract(Contract):
    """make(): the decision calculation."""
    interface = "decisions"

    def decide(self, a, b, trusted=True):
        module = self.make()
        self.assert_whole(module)

        def counts(assigned, done):
            return shape("outcome_counts", assigned=assigned, by_kind={"registration": done})
        return records.check("decision", module.decide(example("experiment"), counts(*a), counts(*b), shape("reconciliation", trusted=trusted)))

    def test_a_finished_decision_has_its_numbers_and_names_the_idea(self):
        found = self.decide((700, 70), (700, 74))
        self.assertEqual("B0", found["idea"])
        if found["verdict"] in ("keep_a", "inconclusive", "recommend_b"):
            self.assertEqual((700, 70), (found["number_verdict"]["a"]["visitors"], found["number_verdict"]["a"]["outcomes"]))
        self.assertEqual(found, self.decide((700, 70), (700, 74)), "arithmetic gives the same answer twice")

    def test_numbers_that_cannot_be_trusted_never_give_a_winner(self):
        found = self.decide((700, 70), (700, 112), trusted=False)
        self.assertEqual("repair", found["verdict"])
        self.assertIsNone((found["number_verdict"] or {}).get("winner"))


class LearningLedgerContract(Contract):
    """make(): an empty ledger."""
    interface = "learning_ledger"

    def test_it_starts_with_the_second_angle_and_learns_only_from_numbers(self):
        ledger = self.make()
        self.assert_whole(ledger)
        self.assertEqual("B0", ledger.next_idea("client-a", "opt_in", "cold"))
        with self.assertRaises(Refusal):
            ledger.add(example("decision", verdict="wait", number_verdict=None))
        ledger.add(example("decision", verdict="keep_a", number_verdict={**example("decision")["number_verdict"], "winner": "A"}))
        self.assertNotIn(ledger.next_idea("client-a", "opt_in", "cold"), ("B0", None))
        self.assertEqual("B2", ledger.next_idea("client-a", "opt_in", "cold", not_possible=("B1",)))
        self.assertEqual("B0", ledger.next_idea("client-b", "opt_in", "cold"), "nothing crosses from one client to another")


SPECIAL = {
    "host": HostContract, "store_connector": StoreConnectorContract, "records": RecordsContract, "command_log": CommandLogContract, "emitter": EmitterContract, "job_queue": JobQueueContract,
    "leases": LeasesContract, "authority": AuthorityContract, "approvals": ApprovalsContract, "models": ModelsContract, "stage_reporter": StageReporterContract,
    "work_orders": WorkOrdersContract, "dispatcher": DispatcherContract, "routes": RoutesContract, "chooser": ChooserContract, "outcomes": OutcomesContract,
    "reconciliation": ReconciliationContract, "decisions": DecisionsContract, "learning_ledger": LearningLedgerContract,
}


def _tests_for(name):
    if name in SPECIAL:
        return SPECIAL[name]
    parts = ((ModuleContract,) if interfaces.Module in interfaces.INTERFACES[name].protocol.__mro__ else ()) + \
            ((QuestionContract,) if name in QUESTIONS else ())
    return type(f"{name.title().replace('_', '')}Contract", parts, {"interface": name, "__doc__": parts[0].__doc__})


# {interface name: the test class}. For the modules and questions with no class of their own above:
#     class TestSkill71(contract_tests.CONTRACT_TESTS["skill71"], unittest.TestCase): ...
CONTRACT_TESTS = {name: _tests_for(name) for name in interfaces.INTERFACES}
