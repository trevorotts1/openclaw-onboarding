"""F04-A1 to F04-A7: each acceptance row of the store, with its failure path."""
import copy
import sys
import threading
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import store_fixture  # noqa: E402
import ufa.core.store as store_module  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import Conflict, LostLease, NoClient, Refusal  # noqa: E402
from ufa.core.contracts.stand_ins import Clock  # noqa: E402
from ufa.core.store import Store, StoreVersionMismatch  # noqa: E402

example, shape, command = contract_tests.example, contract_tests.shape, contract_tests.command


def new_store(path=None, view="up", now=None):
    return Store(host=store_fixture.host(view=view, path=path), now=now or Clock())


def done(asked, clock):
    return records.result_for(asked, "done", "You are driving now.", records.time_text(clock()),
                              details={"working_mode": "drive_it_myself"})


class ListHost:
    """A host whose sender keeps what it took in a plain list, with a scripted answer per call; when the
    script runs out the view's own state answers (`up` takes the event)."""
    name = "list-host"

    def __init__(self, script=(), view="up", connect=None):
        self.script, self.view = list(script), view
        self.connect = connect or store_fixture.connection()
        self.calls, self.sent, self.known_runs = [], [], set()

    def store_connection(self):
        return self.connect()

    def send_event(self, event):
        records.check(records.event_kind(event), event)
        self.calls.append(copy.deepcopy(event))
        run = (event["client_id"], event["run_id"])
        state = self.script.pop(0) if self.script else {"down": "unreachable", "absent": "absent"}.get(self.view, "sent")
        if state == "sent" and event["event_type"] == "run":
            self.known_runs.add(run)
        elif state == "sent" and self.view == "new" and run not in self.known_runs:
            state = "unknown_run"
        if state == "sent" and event["event_id"] not in [e["event_id"] for e in self.sent]:
            self.sent.append(copy.deepcopy(event))
        return records.check_shape("event_answer", {"state": state, "line": state.replace("_", " ")})


class ConnectionOnlyHost:
    """A host the store may ask only for its database connection (F04-A5)."""
    name = "connection-only"

    def __init__(self, connect):
        self.connect, self.asked = connect, []

    def store_connection(self):
        self.asked.append("store_connection")
        return self.connect()

    def __getattr__(self, name):
        self.asked.append(name)
        raise AssertionError(f"the store asked its host for {name!r}")


class TestF04A1BoundariesLeasesAndRecovery(unittest.TestCase):
    def test_a_transaction_commits_only_at_its_end(self):
        path = store_fixture.new_path()
        writer, reader = new_store(path), new_store(path)
        with writer.transaction("client-a"):
            writer.put("campaign", example("campaign"))
            self.assertIsNone(reader.get("client-a", "campaign", "run-a"), "an uncommitted write is not seen")
        self.assertEqual(example("campaign"), reader.get("client-a", "campaign", "run-a"))

    def test_a_failed_transaction_leaves_nothing_for_either_connection(self):
        path = store_fixture.new_path()
        writer, reader = new_store(path), new_store(path)
        with self.assertRaises(ZeroDivisionError):
            with writer.transaction("client-a"):
                writer.put("campaign", example("campaign"))
                writer.emit(example("step_event"))
                raise ZeroDivisionError
        self.assertIsNone(reader.get("client-a", "campaign", "run-a"))
        self.assertEqual([], reader.events("client-a", "run-a"))

    def test_one_holder_at_a_time_an_expired_claim_hands_over_and_the_old_holder_writes_nothing(self):
        path = store_fixture.new_path()
        clock_a, clock_b = Clock(), Clock()
        a, b = new_store(path, now=clock_a), new_store(path, now=clock_b)
        first = records.check_shape("lease", a.take_lease("client-a", "writer", "mac", 60))
        self.assertIsNone(b.take_lease("client-a", "writer", "server", 60), "disputed ownership: only one holder")
        clock_b.forward(59)
        self.assertIsNone(b.take_lease("client-a", "writer", "server", 60), "still held one second before the end")
        with a.transaction("client-a", lease=first):
            a.put("campaign", example("campaign"))
        clock_b.forward(1)  # until <= now: the lease has run out at the exact second
        second = records.check_shape("lease", b.take_lease("client-a", "writer", "server", 60))
        self.assertGreater(second["epoch"], first["epoch"], "a new holder has a new writer epoch")
        with self.assertRaises(LostLease):
            with a.transaction("client-a", lease=first):
                a.put("campaign", example("campaign", revision=2))
        self.assertEqual(1, b.get("client-a", "campaign", "run-a")["revision"], "the late writer wrote nothing")
        with b.transaction("client-a", lease=second):
            b.put("campaign", example("campaign", revision=2))
        clock_a.forward(60)
        a.give_back(first)  # not its lease any more: nothing happens
        self.assertIsNone(a.take_lease("client-a", "writer", "mac", 60))
        b.give_back(second)
        self.assertIsNotNone(a.take_lease("client-a", "writer", "mac", 60))

    def test_a_begun_command_is_committed_before_the_provider_and_recovered_from_unknown(self):
        path = store_fixture.new_path()
        clock = Clock()
        a, b = new_store(path, now=clock), new_store(path, now=clock)
        a.put("campaign", example("campaign"))
        asked, handled = example("command"), []
        self.assertIsNone(a.begin_command(asked), "the key is free: the handler may call the provider now")
        for _ in range(2):  # the begun command is already durable on another connection
            answer = b.begin_command(asked)
            self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                             (answer["state"], answer["failure_code"], answer["retry"]))
            self.assertIn("provider", answer["recovery_action"].lower())
        self.assertEqual([], handled, "a blind resend never reaches a handler")
        # Provider answered yes, then the process stopped before the result was committed: still unknown and open.
        self.assertIsNone(b.result_of("client-a", asked["request_key"]))
        self.assertEqual([asked], b.open_commands("client-a", "run-a"))
        final = b.finish_command(done(asked, clock))  # read back from the provider
        self.assertEqual(final, a.begin_command(asked))
        self.assertEqual([], a.open_commands("client-a", "run-a"))


class TestF04A2NoBlindResend(unittest.TestCase):
    def test_a_handler_runs_only_when_begin_answers_none_and_never_twice(self):
        clock = Clock()
        store = new_store(now=clock)
        store.put("campaign", example("campaign"))
        asked, ran = example("command"), []

        def ask_once():
            answer = store.begin_command(asked)
            if answer is None:
                ran.append(asked["command_id"])
                return store.finish_command(done(asked, clock))
            return answer

        first = ask_once()
        self.assertEqual("done", first["state"])
        self.assertEqual(["command-1"], ran)
        for _ in range(3):
            self.assertEqual(first, ask_once())
        self.assertEqual(["command-1"], ran, "the handler is never called twice for one request key")

    def test_an_unknown_outcome_stays_open_and_is_reconciled_before_it_is_final(self):
        clock = Clock()
        store = new_store(now=clock)
        store.put("campaign", example("campaign"))
        asked = example("command")
        self.assertIsNone(store.begin_command(asked))
        unknown = records.result_for(asked, "unknown", "It was sent and no answer came back.", records.time_text(clock()))
        store.finish_command(unknown)
        self.assertEqual(unknown, store.begin_command(asked))
        self.assertEqual(["command-1"], [item["command_id"] for item in store.open_commands("client-a", "run-a")])
        final = store.finish_command(done(asked, clock))
        self.assertEqual(final, store.result_of("client-a", asked["request_key"]))


class TestF04A3ThreeDoors(unittest.TestCase):
    DOORS = ("chat", "command_line", "command_center")

    def ready(self):
        clock = Clock()
        store = new_store(now=clock)
        store.put("campaign", example("campaign"))
        return store, clock

    def test_the_same_key_and_payload_from_three_doors_gets_the_one_prior_result(self):
        store, clock = self.ready()
        first = example("command")
        self.assertIsNone(store.begin_command(first))
        result = store.finish_command(done(first, clock))
        for number, door in enumerate(self.DOORS):
            again = dict(first, command_id=f"command-{number + 5}", source_channel=door,
                         origin={"door": "claude-nine" if door == "command_line" else "app", "ref": "tab-1"})
            self.assertEqual(result, store.begin_command(again), door)
        self.assertEqual(result, store.result_of("client-a", first["request_key"]))
        self.assertEqual([], store.open_commands("client-a", "run-a"))

    def test_the_same_key_with_other_content_is_refused_from_every_door(self):
        store, clock = self.ready()
        first = example("command")
        store.begin_command(first)
        store.finish_command(done(first, clock))
        for door in self.DOORS:
            answer = store.begin_command(dict(first, source_channel=door, inputs={"working_mode": "do_it_for_me"}))
            self.assertEqual(("refused", "conflict"), (answer["state"], answer["failure_code"]), door)
        self.assertEqual(done(first, clock), store.result_of("client-a", first["request_key"]))

    def test_a_stale_expected_revision_is_refused_from_every_door_and_leaves_the_key_free(self):
        store, _ = self.ready()
        store.put("campaign", example("campaign", revision=2))
        for door in self.DOORS:
            stale = dict(example("command", source_channel=door), request_key=f"request-{door}")
            answer = store.begin_command(stale)
            self.assertEqual(("refused", "stale_revision", "after_fresh_diff", 1, 2),
                             (answer["state"], answer["failure_code"], answer["retry"],
                              answer["prior_version"], answer["observed_version"]), door)
            self.assertIsNone(store.result_of("client-a", stale["request_key"]), "a refused command is not begun")
            self.assertIsNone(store.begin_command(dict(stale, expected_revision=2)), door)
        self.assertEqual(sorted(f"request-{door}" for door in self.DOORS),
                         sorted(item["request_key"] for item in store.open_commands("client-a", "run-a")),
                         "the refused key stayed free and was begun once its revision was fresh")

    def test_a_page_targets_revision_is_the_stored_page_revision(self):
        store, _ = self.ready()
        page = stand_ins.stored("page_revision", shape("page_revision"), record_id="run-a:solo:A")
        store.put("page_revision", page)
        stale = command("page.publish")  # expected_revision 0: the page already has a stored revision
        answer = store.begin_command(stale)
        self.assertEqual(("refused", "stale_revision", 0, 1),
                         (answer["state"], answer["failure_code"], answer["prior_version"], answer["observed_version"]))
        self.assertIsNone(store.begin_command(dict(stale, expected_revision=1)))


class TestF04A4EventsOutOnce(unittest.TestCase):
    KINDS = ("step_event", "card_event", "named_event")

    def event_ids(self, events):
        return [event["event_id"] for event in events]

    def test_event_and_outbound_row_are_written_in_one_transaction(self):
        host = ListHost()
        store = Store(host=host, now=Clock())
        store.put("campaign", example("campaign"))
        with self.assertRaises(ZeroDivisionError):
            with store.transaction("client-a"):
                store.emit(example("step_event"))
                raise ZeroDivisionError
        self.assertEqual([], store.events("client-a", "run-a"))
        told = store.deliver("client-a")
        self.assertEqual((0, 0), (told["sent"], told["left"]), "a rolled back event leaves no outbound row")
        self.assertEqual([], host.calls)
        store.emit(example("step_event"))
        told = store.deliver("client-a")
        self.assertEqual((1, 0, "sent"), (told["sent"], told["left"], told["last_answer"]))
        self.assertEqual([example("step_event")], host.sent, "the committed event and its outbound row are both there")

    def test_delivered_in_order_marked_sent_once_and_a_repeat_carries_the_same_id(self):
        host = ListHost()
        store = Store(host=host, now=Clock())
        store.put("campaign", example("campaign"))
        sent = [store.emit(example(kind)) for kind in self.KINDS]
        told = store.deliver("client-a")
        self.assertEqual({"sent": 3, "left": 0, "last_answer": "sent"}, told)
        self.assertEqual(sent, host.sent)
        self.assertEqual(self.event_ids(sent), self.event_ids(host.sent))
        calls = list(host.calls)
        again = store.deliver("client-a")
        self.assertEqual((0, 0), (again["sent"], again["left"]))
        self.assertEqual(calls, host.calls, "a sent event is never handed over again")
        extra = store.emit(example("step_event", event_id="event-9", line="One more line"))
        store.deliver("client-a")
        self.assertEqual(calls + [extra], host.calls)

    def test_unreachable_absent_and_refusing_views_lose_nothing_and_a_later_call_catches_up(self):
        for state, view, script in (("unreachable", "down", []), ("absent", "absent", []), ("refused", "up", ["refused"])):
            host = ListHost(script=script, view=view)
            store = Store(host=host, now=Clock())
            store.put("campaign", example("campaign"))
            events = [store.emit(example(kind)) for kind in self.KINDS]
            told = store.deliver("client-a")
            self.assertEqual((state, 3), (told["last_answer"], told["left"]), state)
            self.assertEqual(events, store.events("client-a", "run-a"), "nothing is lost")
            self.assertEqual([], host.sent)
            host.view = "up"
            caught = store.deliver("client-a")
            self.assertEqual((3, 0), (caught["sent"], caught["left"]), state)
            self.assertEqual(events, host.sent)

    def test_a_partly_delivered_queue_retries_with_the_same_event_id_and_never_repeats_a_sent_one(self):
        clock = Clock()
        host = ListHost(script=["sent", "unreachable"])
        store = Store(host=host, now=clock)
        store.put("campaign", example("campaign"))
        events = [store.emit(example(kind)) for kind in self.KINDS]
        first = store.deliver("client-a")
        self.assertEqual((1, 2, "unreachable"), (first["sent"], first["left"], first["last_answer"]))
        self.assertEqual([events[0], events[1]], host.calls)
        clock.forward(30)
        second = store.deliver("client-a")
        self.assertEqual((2, 0), (second["sent"], second["left"]))
        self.assertEqual([events[0], events[1], events[1], events[2]], host.calls)
        self.assertEqual([events[0]["event_id"], events[1]["event_id"], events[1]["event_id"], events[2]["event_id"]],
                         self.event_ids(host.calls), "a repeated delivery carries the same event ID")
        self.assertEqual(events, host.sent)

    def test_a_run_the_view_does_not_know_is_registered_first(self):
        host = ListHost(view="new")
        store = Store(host=host, now=Clock())
        campaign = store.put("campaign", example("campaign"))
        events = [store.emit(example(kind)) for kind in self.KINDS]
        told = store.deliver("client-a")
        self.assertEqual((3, 0, "sent"), (told["sent"], told["left"], told["last_answer"]))
        self.assertEqual("run", host.sent[0]["event_type"])
        self.assertEqual(f"run:{campaign['run_id']}", host.sent[0]["event_id"])
        self.assertEqual(campaign, host.sent[0]["body"]["campaign"])
        self.assertEqual(events, host.sent[1:])
        self.assertEqual(self.event_ids(events), self.event_ids(host.sent[1:]))

    def test_with_the_stand_in_host_whose_sender_is_a_plain_list_events_arrive_in_order_with_their_ids(self):
        host = store_fixture.host(view="new")
        store = Store(host=host, now=Clock())
        store.put("campaign", example("campaign"))
        events = [store.emit(example(kind)) for kind in ("step_event", "card_event")]
        told = store.deliver("client-a")
        self.assertEqual((2, 0), (told["sent"], told["left"]))
        self.assertEqual(["run", "step", "card"], [event["event_type"] for event in host.sent])
        self.assertEqual(events, host.sent[1:])
        self.assertEqual(self.event_ids(events), self.event_ids(host.sent[1:]))
        store.deliver("client-a")
        self.assertEqual(3, len(host.sent), "a second delivery adds no second copy")

    def test_the_store_asks_the_host_where_events_go_and_names_no_address_itself(self):
        host = ListHost()
        store = Store(host=host, now=Clock())
        store.put("campaign", example("campaign"))
        store.emit(example("step_event"))
        self.assertEqual([], host.calls, "nothing is sent until deliver")
        store.deliver("client-a")
        self.assertEqual(1, len(host.calls))
        store_dir = Path(__file__).resolve().parents[2] / "ufa" / "core" / "store"
        for path in sorted(store_dir.glob("*")):
            if path.suffix in (".py", ".md"):
                text = path.read_text(encoding="utf-8")
                for word in ("http://", "https://", "/api/", "Command Center", "funnel-runs"):
                    self.assertNotIn(word, text, f"{path.name} names {word!r}; the host names the place")


class TestF04A5ConnectionAndVersionStamp(unittest.TestCase):
    def test_the_store_gets_its_connection_from_the_host_and_asks_it_for_nothing_else(self):
        host = ConnectionOnlyHost(store_fixture.connection())
        store = Store(host=host, now=Clock())
        store.put("campaign", example("campaign"))
        store.emit(example("step_event"))
        self.assertEqual(example("campaign"), store.get("client-a", "campaign", "run-a"))
        self.assertEqual(["store_connection"], host.asked)

    def test_a_new_store_is_stamped_with_the_engine_version_that_wrote_it(self):
        path = store_fixture.new_path()
        written_by = store_module.ENGINE_VERSION
        new_store(path).put("campaign", example("campaign"))
        other = f"{int(written_by.split('.')[0]) + 1}.0"
        with unittest.mock.patch.object(store_module, "ENGINE_VERSION", other):
            newer = new_store(path)
            self.assertEqual(example("campaign"), newer.get("client-a", "campaign", "run-a"))
            with self.assertRaises(StoreVersionMismatch) as caught:
                newer.put("campaign", example("campaign", revision=2))
        self.assertIn(written_by, str(caught.exception))

    def test_an_engine_of_another_major_version_reads_but_refuses_to_write_and_names_the_version_needed(self):
        path = store_fixture.new_path()
        store = new_store(path)
        store.put("campaign", example("campaign"))
        written_by = store_module.ENGINE_VERSION
        other = f"{int(written_by.split('.')[0]) + 1}.0"
        with unittest.mock.patch.object(store_module, "ENGINE_VERSION", other):
            newer = new_store(path)
            self.assertEqual(example("campaign"), newer.get("client-a", "campaign", "run-a"), "reading is allowed")
            attempts = (
                lambda: newer.put("campaign", example("campaign", revision=2)),
                lambda: newer.emit(example("step_event")),
                lambda: newer.begin_command(example("command")),
                lambda: newer.add_job(example("job")),
                lambda: newer.take_lease("client-a", "writer", "mac", 60),
            )
            for attempt in attempts:
                with self.assertRaises(StoreVersionMismatch) as caught:
                    attempt()
                message = str(caught.exception)
                self.assertIn(written_by, message, "the message says which version the store needs")
                self.assertIn(other, message, "and which engine refused")
                self.assertEqual("unsupported_version", caught.exception.code)
            with self.assertRaises(StoreVersionMismatch):
                with newer.transaction("client-a"):
                    pass
        self.assertEqual(1, store.get("client-a", "campaign", "run-a")["revision"])
        store.put("campaign", example("campaign", revision=2))  # the stamp is still this engine's own major version
        self.assertEqual(2, store.get("client-a", "campaign", "run-a")["revision"])

    def test_a_store_written_by_another_major_version_is_refused_by_this_engine_and_names_it(self):
        path = store_fixture.new_path()
        written_by = store_module.ENGINE_VERSION
        other = f"{int(written_by.split('.')[0]) + 1}.0"
        with unittest.mock.patch.object(store_module, "ENGINE_VERSION", other):
            new_store(path).put("campaign", example("campaign"))
        older = new_store(path)
        self.assertEqual(example("campaign"), older.get("client-a", "campaign", "run-a"))
        with self.assertRaises(StoreVersionMismatch) as caught:
            older.put("campaign", example("campaign", revision=2))
        self.assertIn(other, str(caught.exception))
        with unittest.mock.patch.object(store_module, "ENGINE_VERSION", other):
            self.assertEqual(1, new_store(path).get("client-a", "campaign", "run-a")["revision"])
            new_store(path).put("campaign", example("campaign", revision=2))  # the refused engine wrote nothing

    def test_a_later_engine_of_the_same_major_version_writes_and_moves_the_stamp_on(self):
        path = store_fixture.new_path()
        written_by = store_module.ENGINE_VERSION
        major = written_by.split(".")[0]
        later = major + (".1" if written_by == f"{major}.0" else ".0")
        new_store(path).put("campaign", example("campaign"))
        with unittest.mock.patch.object(store_module, "ENGINE_VERSION", later):
            upgraded = new_store(path)
            upgraded.put("campaign", example("campaign", revision=2))
        with unittest.mock.patch.object(store_module, "ENGINE_VERSION", f"{int(major) + 1}.0"):
            probe = new_store(path)
            self.assertEqual(2, probe.get("client-a", "campaign", "run-a")["revision"])
            with self.assertRaises(StoreVersionMismatch) as caught:
                probe.put("campaign", example("campaign", revision=3))
            self.assertIn(later, str(caught.exception), "the stamp moved on to the later engine")
        back = new_store(path)
        back.put("campaign", example("campaign", revision=3))
        self.assertEqual(3, back.get("client-a", "campaign", "run-a")["revision"])


class TestF04A6JobQueue(unittest.TestCase):
    def test_a_job_is_queued_once_per_request_key_and_claimed_by_one_runner_across_connections(self):
        path = store_fixture.new_path()
        clock = Clock()
        a, b = new_store(path, now=clock), new_store(path, now=clock)
        a.add_job(example("job"))
        self.assertEqual("job-1", b.add_job(dict(example("job"), job_id="job-9"))["job_id"], "one job per request key")
        with self.assertRaises(Conflict):
            b.add_job(dict(example("job"), inputs={"page_key": "other"}))
        first = a.claim_job("client-a", "runner-1", 60)
        self.assertEqual(("running", "runner-1"), (first["state"], first["runner"]))
        self.assertIsNone(b.claim_job("client-a", "runner-2", 60), "claimed by exactly one runner")

    def test_two_runners_racing_across_connections_claim_it_once(self):
        path = store_fixture.new_path()
        new_store(path).add_job(example("job"))
        barrier, claims, errors = threading.Barrier(2), [], []

        def runner(name):
            try:
                store = new_store(path)
                barrier.wait(15)
                claims.append((name, store.claim_job("client-a", name, 60)))
            except BaseException as caught:  # reported by the test below
                errors.append(caught)

        threads = [threading.Thread(target=runner, args=(f"runner-{number}",), daemon=True) for number in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual([], errors)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(1, sum(claim is not None for _, claim in claims))
        self.assertEqual(1, sum(claim is not None and claim["runner"] == name for name, claim in claims))

    def test_a_claim_not_finished_in_its_lease_returns_to_the_queue_and_a_finished_job_never_runs_again(self):
        path = store_fixture.new_path()
        clock_a, clock_b = Clock(), Clock()
        a, b = new_store(path, now=clock_a), new_store(path, now=clock_b)
        a.add_job(example("job"))
        self.assertEqual("runner-1", a.claim_job("client-a", "runner-1", 60)["runner"])
        clock_b.forward(59)
        self.assertIsNone(b.claim_job("client-a", "runner-2", 60), "still claimed one second before its end")
        clock_b.forward(1)
        self.assertEqual("runner-2", b.claim_job("client-a", "runner-2", 60)["runner"],
                         "at the end of the lease the job is back in the queue")
        with self.assertRaises(LostLease):
            a.finish_job("client-a", "job-1", "runner-1", "done")
        self.assertEqual("done", b.finish_job("client-a", "job-1", "runner-2", "done", result_ref="runs/run-a/x.json")["state"])
        clock_b.forward(3600)
        clock_a.forward(3600)
        self.assertIsNone(b.claim_job("client-a", "runner-3", 60), "a finished job is never run again")
        self.assertEqual("done", a.jobs("client-a", "run-a")[0]["state"])


class TestF04A7ClientScope(unittest.TestCase):
    def test_every_read_and_write_that_names_no_client_is_refused(self):
        store = new_store()
        calls = (
            ("transaction", lambda blank: store.transaction(blank).__enter__()),
            ("get", lambda blank: store.get(blank, "campaign", "run-a")),
            ("find", lambda blank: store.find(blank, "campaign")),
            ("result_of", lambda blank: store.result_of(blank, "request-1")),
            ("open_commands", lambda blank: store.open_commands(blank, "run-a")),
            ("events", lambda blank: store.events(blank, "run-a")),
            ("deliver", lambda blank: store.deliver(blank)),
            ("claim_job", lambda blank: store.claim_job(blank, "runner", 60)),
            ("jobs", lambda blank: store.jobs(blank, "run-a")),
            ("stop_jobs", lambda blank: store.stop_jobs(blank, "run-a")),
            ("finish_job", lambda blank: store.finish_job(blank, "job-1", "runner", "done")),
            ("wake_job", lambda blank: store.wake_job(blank, "job-1")),
            ("take_lease", lambda blank: store.take_lease(blank, "writer", "mac", 60)),
        )
        for name, call in calls:
            for blank in ("", None):
                with self.assertRaises(NoClient, msg=f"{name} {blank!r}"):
                    call(blank)

    def test_every_record_with_no_client_is_refused_and_nothing_is_written(self):
        store = new_store()
        missing = example("campaign")
        del missing["client_id"]
        cases = (
            (missing, lambda value: store.put("campaign", value)),
            (example("campaign", client_id=""), lambda value: store.put("campaign", value)),
            (example("step_event", client_id=""), lambda value: store.emit(value)),
            (example("command", client_id=""), lambda value: store.begin_command(value)),
            (example("job", client_id=""), lambda value: store.add_job(value)),
        )
        for record, act in cases:
            with self.assertRaises(records.ContractError):
                act(dict(record))
        self.assertIsNone(store.get("client-a", "campaign", "run-a"))
        self.assertEqual([], store.events("client-a", "run-a"))
        self.assertEqual([], store.jobs("client-a", "run-a"))

    def test_a_transaction_of_one_client_refuses_a_write_for_another(self):
        store = new_store()
        for act in (lambda: store.put("campaign", example("campaign", client_id="client-b")),
                    lambda: store.emit(example("step_event", client_id="client-b")),
                    lambda: store.begin_command(example("command", client_id="client-b")),
                    lambda: store.add_job(example("job", client_id="client-b")),
                    lambda: store.take_lease("client-b", "writer", "server", 60)):
            with self.assertRaises(Refusal):
                with store.transaction("client-a"):
                    act()
        self.assertIsNone(store.get("client-b", "campaign", "run-a"))
        self.assertEqual([], store.events("client-b", "run-a"))
        self.assertEqual([], store.jobs("client-b", "run-a"))

    def test_two_clients_in_one_store_never_appear_in_each_others_reads(self):
        store = new_store()
        a = example("campaign")
        b = example("campaign", client_id="client-b", offer_revision=7)
        store.put("campaign", a)
        store.put("campaign", b)
        self.assertEqual((a, b), (store.get("client-a", "campaign", "run-a"), store.get("client-b", "campaign", "run-a")))
        self.assertEqual([b], store.find("client-b", "campaign"))
        self.assertIsNone(store.get("client-c", "campaign", "run-a"))
        plan_a = stand_ins.stored("page_plan", {"pages": ["solo"]}, record_id="plan-1", client_id="client-a")
        plan_b = stand_ins.stored("page_plan", {"pages": ["creators"]}, record_id="plan-1", client_id="client-b")
        store.put("page_plan", plan_a)
        store.put("page_plan", plan_b)
        self.assertEqual([plan_a], store.find("client-a", "page_plan", run_id="run-a"))
        self.assertEqual([plan_b], store.find("client-b", "page_plan", run_id="run-a"))
        event_a = store.emit(example("step_event", event_id="shared-event"))
        event_b = store.emit(example("step_event", client_id="client-b", event_id="shared-event",
                                     line="Another client's page"))
        self.assertEqual([event_a], store.events("client-a", "run-a"))
        self.assertEqual([event_b], store.events("client-b", "run-a"))
        store.deliver("client-b")
        self.assertEqual([event_b], store.host.sent)
        self.assertIsNone(store.begin_command(example("command")))
        self.assertIsNone(store.begin_command(dict(example("command"), client_id="client-b")))
        store.add_job(example("job"))
        store.add_job(example("job", client_id="client-b"))
        self.assertEqual(["job-1"], [job["job_id"] for job in store.jobs("client-b", "run-a")])
        self.assertIsNotNone(store.take_lease("client-a", "writer", "mac", 60))
        self.assertIsNotNone(store.take_lease("client-b", "writer", "server", 60))


if __name__ == "__main__":
    unittest.main()
