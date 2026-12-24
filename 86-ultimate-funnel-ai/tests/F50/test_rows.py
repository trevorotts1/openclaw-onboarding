"""F50-A1, F50-A2 and F50-A3 on the scheduler itself."""
import ast
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import f50_fixtures as fx  # noqa: E402
from f50_fixtures import CLIENT, OTHER, RUN, example, shape  # noqa: E402
from ufa.core.contracts import records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal  # noqa: E402

HEALTH, IMPORT, REPORT = ("health_check", "daily_import", "weekly_report")
MONDAY = (2026, 12, 28, 14)  # 09:00 in New York
WEEK = "report-2026-12-21"


class RowCase(unittest.TestCase):
    def world(self, only=None, **more):
        """A world; with `only`, every other job is opted out."""
        return fx.World(self, **({"opt_outs": [job for job in (HEALTH, IMPORT, REPORT) if job != only]} if only else {}), **more)


class TestSchedule(RowCase):
    def test_the_first_tick_starts_the_schedule_in_the_clients_own_zone(self):
        for zone, morning, monday in (("America/New_York", "2026-12-23T12:00:00Z", "2026-12-28T14:00:00Z"),
                                      ("Asia/Kolkata", "2026-12-23T01:30:00Z", "2026-12-28T03:30:00Z")):
            world = self.world(zone=zone)
            self.assertEqual({"ran": [], "missed": [], "next_due_at": "2026-12-22T14:45:00Z"}, world.tick())
            self.assertEqual((morning, monday), (world.due(IMPORT), world.due(REPORT)), zone)

    def test_a_client_with_no_binding_or_two_is_never_guessed_at(self):
        world = self.world()
        self.assertIsNone(world.tick(client_id=OTHER))
        world.store.put("binding", example("binding", binding_id="binding-b", timezone="Asia/Kolkata"))
        with self.assertRaises(Refusal):
            world.tick()
        world.scheduler.configure(CLIENT, binding_id="binding-b")
        self.assertEqual("2026-12-23T01:30:00Z", world.due(IMPORT))
        with self.assertRaises(NoClient):
            world.tick(client_id=" ")

    def test_a_change_moves_only_what_it_is_about(self):
        world = self.world()
        world.tick()
        before = world.scheduler.schedule(CLIENT)
        self.assertEqual(before, world.scheduler.configure(CLIENT, import_time="07:00"), "nothing changed, so nothing is written")
        world.scheduler.configure(CLIENT, report_weekday="wed", report_time="10:30")
        self.assertEqual("2026-12-23T15:30:00Z", world.due(REPORT))
        self.assertEqual(before["body"]["jobs"][IMPORT], world.body["jobs"][IMPORT])

    def test_a_wrong_setting_is_refused_and_nothing_is_written(self):
        world = self.world()
        for wrong in ({"import_time": "25:00"}, {"report_weekday": "funday"}, {"opt_outs": ["the_build"]}, {"binding_id": "binding-x"}, {"timezone": "UTC"}):
            with self.assertRaises((Refusal, records.ContractError), msg=str(wrong)):
                world.scheduler.configure(CLIENT, **wrong)
        self.assertIsNone(world.scheduler.schedule(CLIENT))

    def test_two_clients_never_meet(self):
        world = self.world(HEALTH)
        world.store.put("campaign", example("campaign", client_id=OTHER))
        world.store.put("binding", example("binding", client_id=OTHER))
        world.scheduler.configure(OTHER)
        theirs = world.scheduler.schedule(OTHER)
        world.tick(2026, 12, 22, 14, 45)
        self.assertEqual([(CLIENT, RUN)], world.recovery.calls)
        self.assertEqual((theirs, []), (world.scheduler.schedule(OTHER), world.store.events(OTHER, RUN)))


class TestMissedRunsAndClocks(RowCase):
    """F50-A1: missed runs and clock changes."""

    def test_missed_health_checks_are_caught_up_by_one(self):
        world = self.world(HEALTH)
        summary = world.tick(2026, 12, 22, 15, 37)
        self.assertEqual((1, "2026-12-22T15:45:00Z"), (len(world.recovery.calls), summary["next_due_at"]))
        self.assertEqual(["health_check: 3 missed since 2026-12-22T14:45:00Z, caught up once."], summary["missed"])
        self.assertEqual(([], []), (world.tick()["ran"], world.tick()["missed"]))
        self.assertEqual(1, len(world.recovery.calls))

    def test_every_missed_day_is_imported_once(self):
        world = self.world(IMPORT)
        world.tick(2026, 12, 25, 13)
        world.tick()
        starts = [call[2]["start"] for call in world.reconciliation.calls]
        self.assertEqual(["2026-12-22T05:00:00Z", "2026-12-23T05:00:00Z", "2026-12-24T05:00:00Z"], sorted(set(starts)))
        self.assertEqual(6, len(starts), "three days imported once each, and earlier days re-reconciled")
        kept = world.store.find(CLIENT, "daily_reconciliation", run_id=RUN)
        self.assertEqual(["2026-12-22:run-a", "2026-12-23:run-a", "2026-12-24:run-a"], [record["record_id"] for record in kept])
        self.assertEqual(world.reconciliation.calls[0][2], records.check_shape("reconciliation", kept[0]["body"])["period"])

    def test_after_a_long_time_off_the_days_have_a_limit_and_the_owner_gets_one_report(self):
        world = self.world()
        world.tick()
        world.tick(2027, 3, 1, 15)
        starts = [call[2]["start"] for call in world.reconciliation.calls]
        kept = world.store.find(CLIENT, "daily_reconciliation", run_id=RUN)
        self.assertEqual((1, 31, 31), (len(world.recovery.calls), len(kept), len({call[2]["start"] for call in world.reconciliation.calls})))
        self.assertEqual(196, len(starts), "31 days imported once each and the six prior days re-read")
        self.assertEqual("2027-02-28T05:00:00Z", max(starts), "the latest days, not the oldest")
        self.assertEqual(["report-2027-02-22"], [entry["report_id"] for entry in world.body["awaiting_yes"]])

    def test_a_clock_set_back_a_little_repeats_nothing(self):
        world = self.world(HEALTH)
        world.tick(2026, 12, 22, 14, 45)
        for back in ((14, 40), (14, 46), (14, 59)):
            self.assertEqual([], world.tick(2026, 12, 22, *back)["ran"])
        world.tick(2026, 12, 22, 15, 0)
        self.assertEqual(2, len(world.recovery.calls))

    def test_a_clock_that_was_years_ahead_does_not_stop_the_schedule(self):
        world = self.world(HEALTH)
        world.tick(2030, 1, 1, 0, 1)
        self.assertEqual("2030-01-01T00:15:00Z", world.due(HEALTH))
        self.assertEqual("2026-12-22T15:00:00Z", world.tick(2026, 12, 22, 14, 50)["next_due_at"])
        self.assertTrue(world.tick(2026, 12, 22, 15, 0)["ran"])

    def test_both_changes_of_the_clocks_give_one_import_a_day(self):
        for at in (fx.utc(2026, 3, 6, 13), fx.utc(2026, 10, 30, 13)):
            world = self.world(IMPORT, at=at)
            for _ in range(5 * 96):
                world.clock.forward(900)
                world.tick()
            kept = world.store.find(CLIENT, "daily_reconciliation", run_id=RUN)
            starts = [record["body"]["period"]["start"] for record in kept]
            self.assertEqual((5, 5), (len(starts), len(set(starts))))
            self.assertEqual(15, len(world.reconciliation.calls), "five days imported once each and earlier days re-read")


class TestOptOuts(RowCase):
    """F50-A1: intentional opt-outs."""

    def test_an_opt_out_is_quiet_lasts_and_ends_without_a_flood(self):
        world = self.world(HEALTH)
        world.scheduler.configure(CLIENT, import_time="08:00")
        self.assertEqual([IMPORT, REPORT], world.body["opt_outs"], "another change does not end it")
        world.tick(2027, 3, 1, 15)
        self.assertEqual(([], []), (world.reconciliation.calls, world.reports.calls))
        world.scheduler.configure(CLIENT, opt_outs=[HEALTH, REPORT])
        self.assertEqual({"ran": [], "missed": [], "next_due_at": "2027-03-02T13:00:00Z"}, world.tick())

    def test_out_of_everything_still_delivers_what_is_queued_and_says_nothing(self):
        world = self.world(view="absent", opt_outs=[HEALTH, IMPORT, REPORT])
        world.store.emit(example("step_event"))
        self.assertEqual({"ran": [], "missed": [], "next_due_at": None}, world.tick(2027, 1, 4, 14))
        self.assertEqual({}, world.host.messages)
        world.host.view = "up"
        world.tick()
        self.assertEqual(["step"], [event["event_type"] for event in world.host.sent])

    def test_an_opt_out_given_while_a_tick_runs_stands(self):
        world = self.world(HEALTH)
        world.recovery.answer = lambda *_: world.scheduler.configure(CLIENT, opt_outs=[HEALTH, IMPORT, REPORT]) and []
        world.tick(2026, 12, 22, 14, 45)
        self.assertEqual({HEALTH, IMPORT, REPORT}, set(world.body["opt_outs"]))

    def test_an_opt_out_after_the_yes_stops_the_report(self):
        world = self.world(REPORT)
        world.tick(*MONDAY)
        world.decide()
        world.scheduler.configure(CLIENT, opt_outs=[HEALTH, IMPORT, REPORT])
        world.tick(*MONDAY, 15)
        self.assertEqual([], world.delivery.sent)

    def test_an_opt_out_after_the_yes_stops_the_report_even_in_the_same_tick(self):
        world = self.world()
        world.tick()
        world.tick(*MONDAY)
        world.decide()
        world.recovery.answer = lambda *_: world.scheduler.configure(CLIENT, opt_outs=[REPORT]) and []
        world.tick(*MONDAY, 15)
        self.assertEqual(([], []), (world.delivery.sent, world.body["awaiting_yes"]))


class TestOneWorker(RowCase):
    """F50-A1: takeover and stale worker attempts."""

    def test_while_one_works_the_other_does_nothing(self):
        world, second = self.world(HEALTH), []
        world.recovery.answer = lambda *_: second.append(world.worker().tick(CLIENT)) or []
        world.tick(2026, 12, 22, 14, 45)
        self.assertEqual([{"ran": [], "missed": [], "next_due_at": "2026-12-22T14:45:00Z"}], second)
        self.assertEqual(1, len(world.recovery.calls))

    def test_a_worker_that_was_replaced_saves_nothing_and_starts_nothing_more(self):
        world, new = self.world(), []
        world.tick()

        def taken_over(*_):
            if not new:
                new.append(world.worker())
                world.clock.forward(301)
                new[0].tick(CLIENT)
            return []
        world.recovery.answer = taken_over
        stale = world.tick(2026, 12, 23, 12)
        self.assertEqual(([], []), (stale["ran"], stale["missed"]))
        self.assertEqual({new[0].worker}, {world.body["jobs"][job]["worker"] for job in (HEALTH, IMPORT)})
        self.assertEqual(1, len(world.reconciliation.calls), "the replaced worker did not go on to the import")
        self.assertEqual([new[0].worker], [event["body"]["worker"] for event in world.events("check_in")])

    def test_a_slow_check_with_no_other_worker_loses_nothing(self):
        for only, imports in ((None, 1), (HEALTH, 0)):  # slow in the middle of a tick, and slow at its end
            world = self.world(only)
            world.tick()
            world.recovery.answer = lambda *_: world.clock.forward(1000) or []
            self.assertTrue(world.tick(2026, 12, 23, 12)["ran"])
            self.assertEqual((imports, "ok"), (len(world.reconciliation.calls), world.body["jobs"][HEALTH]["last_result"]))

    def test_a_worker_that_died_is_replaced_when_its_lease_runs_out(self):
        world = self.world(HEALTH)
        world.clock.time = fx.utc(2026, 12, 22, 14, 45)
        world.store.take_lease(CLIENT, "ufa-scheduler", "tick-that-died", 300)
        self.assertEqual([], world.tick()["ran"])
        world.clock.forward(300)
        self.assertTrue(world.tick()["ran"])

    def test_a_takeover_in_the_middle_of_a_send_sends_once(self):
        world = self.world(REPORT)
        world.tick(*MONDAY)
        world.decide()

        def taken_over():
            world.delivery.before = None
            world.clock.forward(301)
            world.worker().tick(CLIENT)
        world.delivery.before = taken_over
        world.tick(*MONDAY, 15)
        world.tick(*MONDAY, 45)
        self.assertEqual([WEEK], world.delivery.sent)


class TestReport(RowCase):
    def test_the_owner_is_asked_once_and_the_yes_sends_it_once(self):
        world = self.world(REPORT)
        for minute in (0, 15, 30):
            world.tick(*MONDAY, minute)
        self.assertEqual([(CLIENT, {"start": "2026-12-21T05:00:00Z", "end": "2026-12-28T05:00:00Z"})], world.reports.calls)
        self.assertEqual(([], 1), (world.delivery.sent, len(world.approvals.handled)))
        world.decide()
        for minute in (45, 46):
            world.tick(*MONDAY, minute)
        self.assertEqual(([WEEK], []), (world.delivery.sent, world.body["awaiting_yes"]))
        self.assertEqual("2027-01-04T14:00:00Z", world.due(REPORT))

    def test_no_yes_no_report(self):
        for status in ("changes_requested", "revoked"):
            world = self.world(REPORT)
            world.tick(*MONDAY)
            world.decide(status)
            self.assertIn("was not sent", world.tick(*MONDAY, 15)["ran"][0])
            self.assertEqual(([], []), (world.delivery.sent, world.body["awaiting_yes"]))

    def test_an_answer_that_could_not_be_read_is_said_and_read_again_at_the_next_run(self):
        world = self.world(REPORT)
        world.tick(*MONDAY)
        world.decide()
        with mock.patch.object(world.approvals, "read", side_effect=NotAvailable("not read")):
            ran = world.tick(*MONDAY, 15)["ran"]
        self.assertIn("the owner's answer could not be read", ran[0])
        self.assertEqual(([], 1), (world.delivery.sent, len(world.body["awaiting_yes"])))
        world.tick(*MONDAY, 30)
        self.assertEqual(([WEEK], 1), (world.delivery.sent, len(world.approvals.handled)), "sent on the first yes, never asked again")

    def test_a_yes_after_the_week_is_too_late(self):
        world = self.world(REPORT)
        world.tick(*MONDAY)
        self.assertIn("no yes came in time", " ".join(world.tick(2027, 1, 4, 14)["ran"]))
        self.assertEqual(["report-2026-12-28"], [entry["report_id"] for entry in world.body["awaiting_yes"]])

    def test_a_crash_after_the_send_does_not_send_again(self):
        world = self.world(REPORT)
        world.tick(*MONDAY)
        world.decide()
        world.scheduler._save_run = lambda run: (_ for _ in ()).throw(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            world.tick(*MONDAY, 15)
        world.scheduler = world.worker()
        world.tick(*MONDAY, 30)
        self.assertEqual(([WEEK], []), (world.delivery.sent, world.body["awaiting_yes"]))

    def test_the_first_monday_stores_the_month_and_asks_for_one_message(self):
        world = self.world(REPORT, at=fx.utc(2027, 1, 1))
        world.tick(2027, 1, 4, 14)
        self.assertEqual(["report-2026-12-28"], [entry["report_id"] for entry in world.body["awaiting_yes"]])
        self.assertIsNotNone(world.store.get(CLIENT, "report", "report-2026-12-01"))

    def test_nothing_to_report_and_another_clients_report(self):
        world = self.world(REPORT)
        world.reports.answer = lambda client_id, period: None
        self.assertIn("nothing to report on", world.tick(*MONDAY)["ran"][0])
        world = self.world(REPORT)
        world.reports.answer = lambda client_id, period: example("report", client_id=OTHER)
        self.assertEqual(["weekly_report: failed (Refusal)."], world.tick(*MONDAY)["ran"])
        self.assertEqual([], world.store.find(OTHER, "report"))


class TestEvents(RowCase):
    def test_an_alert_that_changed_is_sent_once_also_when_f46_sent_it_itself(self):
        for sent_already in (False, True):
            world, alert = self.world(HEALTH), stand_ins.stored("alert", shape("alert"), record_id="run-a:slow_page:solo")
            if sent_already:
                world.store.emit(example("named_event", event_type="alert", body={"alert": alert["body"]}))
            world.recovery.answer = lambda *_: [alert]
            world.tick(2026, 12, 22, 14, 45)
            world.tick(2026, 12, 22, 15, 0)
            self.assertEqual([{"alert": alert["body"]}], [event["body"] for event in world.events("alert")])

    def test_a_check_in_carries_the_worker_and_the_next_due_time(self):
        world = self.world(HEALTH)
        world.tick(2026, 12, 22, 14, 45)
        world.tick(2026, 12, 22, 14, 46)
        self.assertEqual([{"worker": world.scheduler.worker, "next_due_at": "2026-12-22T15:00:00Z"}], [event["body"] for event in world.host.sent])
        self.assertEqual({"next_due_at": "2026-12-22T15:00:00Z", "heartbeat_at": "2026-12-22T14:45:00Z", "worker": world.scheduler.worker,
                          "last_result": "ok"}, world.body["jobs"][HEALTH])

    def test_one_failure_holds_up_nothing_and_its_text_is_not_repeated(self):
        world = self.world()
        world.store.put("campaign", example("campaign", run_id="run-b"))
        world.tick()

        def broken(client_id, run_id):
            if run_id == RUN:
                raise RuntimeError("https://example.com/?key=do-not-repeat-7431")
            return []
        world.recovery.answer = broken
        summary = world.tick(2026, 12, 23, 12)
        self.assertEqual(["health_check run-a: failed (RuntimeError).", "health_check run-b: 0 alerts changed."], summary["ran"][:2])
        self.assertEqual((2, "failed", "ok"), (len(world.reconciliation.calls), *(world.body["jobs"][job]["last_result"] for job in (HEALTH, IMPORT))))
        self.assertNotIn("7431", repr(summary) + repr(world.store.events(CLIENT, RUN)))


class TestProductScheduler(RowCase):
    """F50-A2: the product's own scheduler, apart from build oversight."""

    def test_it_uses_its_own_lease_and_its_own_records(self):
        world = self.world(HEALTH)
        oversight = world.store.take_lease(CLIENT, "build-oversight", "the-build", 86400)
        self.assertTrue(world.tick(2026, 12, 22, 14, 45)["ran"])
        self.assertEqual(oversight, world.store._state["leases"][(CLIENT, "build-oversight")])
        self.assertEqual({(CLIENT, "build-oversight"), (CLIENT, "ufa-scheduler")}, set(world.store._state["leases"]))
        self.assertEqual({"campaign", "binding", "schedule"}, {kind for _, kind, _ in world.store._state["records"]})

    def test_it_reaches_nothing_but_the_contracts_and_the_wired_engine(self):
        folder = Path(__file__).resolve().parents[2] / "ufa" / "operations" / "scheduler"
        used = set()
        for file in folder.glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    used |= {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    used.add(node.module)
        self.assertEqual({"ufa.core.contracts", "ufa.core.contracts.interfaces", "ufa.core.contracts.records", "ufa.campaign.composition"},
                         {name for name in used if name.startswith("ufa")})
        self.assertEqual(set(), used & {"subprocess", "socket", "urllib", "urllib.request", "http", "http.client", "asyncio", "sqlite3"})


class TestNoModelAndNoView(RowCase):
    """F50-A3: no model in the loop, and one plain message when there is no view."""

    def test_a_whole_week_asks_for_no_model(self):
        world = self.world()
        world.tick()
        while world.clock.time < fx.utc(2026, 12, 29, 15):
            world.clock.time += timedelta(minutes=15)
            world.tick()
            world.decide()
        self.assertEqual([], world.host.asked_for)
        kept = world.store.find(CLIENT, "daily_reconciliation", run_id=RUN)
        self.assertEqual((674, 7, [WEEK]), (len(world.recovery.calls), len(kept), world.delivery.sent))
        self.assertEqual(28, len(world.reconciliation.calls), "seven days imported once each and earlier days re-read")
        self.assertEqual({}, world.host.messages)

    def test_a_missing_or_older_command_center_is_told_of_once_and_loses_nothing(self):
        for view in ("absent", "older", "down"):
            world = self.world(HEALTH, view=view)
            for minute in (45, 46, 50):
                world.tick(2026, 12, 22, 14, minute)
            world.scheduler = world.worker()  # another process keeps the promise too
            world.host.messages.clear()       # and does not lean on the host to do so
            world.tick(2026, 12, 22, 15, 0)
            self.assertEqual(({}, 2, []), (world.host.messages, len(world.recovery.calls), world.host.sent), view)
            world.host.view = "up"
            world.tick(2026, 12, 22, 15, 15)
            self.assertEqual(["check_in"] * 3, [event["event_type"] for event in world.host.sent])

    def test_the_message_is_plain_and_is_tried_until_it_is_said(self):
        world = self.world(HEALTH, view="absent")
        world.host.tell = "unavailable"
        world.tick(2026, 12, 22, 14, 45)
        self.assertIsNone(world.body["told_no_view_at"])
        world.host.tell = "sent"
        world.tick(2026, 12, 22, 14, 46)
        (said,) = world.host.messages.values()
        self.assertTrue(said.startswith("Command Center view unavailable."))


if __name__ == "__main__":
    unittest.main()
