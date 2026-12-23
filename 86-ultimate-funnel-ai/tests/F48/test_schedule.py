"""F48-A2: the Monday 9 am note goes once per scheduled period; first Monday combines both in one message."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ufa.core.contracts import contract_tests, stand_ins
from ufa.core.contracts.interfaces import Refusal
from ufa.reports.compose import ReportComposer, periods

from support import (BindingAccess, CLIENT, NY, ShapeReconciliation, campaign, figure, make_composer,
                     reconciliation, source, temp_folder, utc)

WEEK_A = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
PREV_A = {"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}
WEEK_B = {"start": "2026-12-21T05:00:00Z", "end": "2026-12-28T05:00:00Z"}
FIRST_WEEK = {"start": "2026-12-28T05:00:00Z", "end": "2027-01-04T05:00:00Z"}
FIRST_WEEK_BEFORE = {"start": "2026-12-21T05:00:00Z", "end": "2026-12-28T05:00:00Z"}
MONTH = {"start": "2026-12-01T05:00:00Z", "end": "2027-01-01T05:00:00Z"}
MONTH_BEFORE = {"start": "2026-11-01T04:00:00Z", "end": "2026-12-01T05:00:00Z"}


def recommendation(action="Keep the ad and try a new reminder."):
    def answer(client_id, run_id, **more):
        if client_id != CLIENT:
            return None
        body = contract_tests.shape("recommendation", action=action)
        return stand_ins.stored("recommendation", body, record_id=f"recommendation:{run_id}", run_id=run_id)
    return answer


def weekly_figures(client_id, run_id, period):
    counts = {tuple(PREV_A.values()): 30, tuple(WEEK_A.values()): 42, tuple(WEEK_B.values()): 50}
    if period not in (PREV_A, WEEK_A, WEEK_B):
        return []
    return [figure("registrations", counts[tuple(period.values())],
                   count=counts[tuple(period.values())], denominator=700)]


def first_monday_figures(client_id, run_id, period):
    counts = {tuple(FIRST_WEEK_BEFORE.values()): 4, tuple(FIRST_WEEK.values()): 5,
              tuple(MONTH_BEFORE.values()): 30, tuple(MONTH.values()): 40}
    if period not in (FIRST_WEEK_BEFORE, FIRST_WEEK, MONTH_BEFORE, MONTH):
        return []
    value = counts[tuple(period.values())]
    return [figure("registrations", value, count=value, denominator=100 if period in (FIRST_WEEK_BEFORE, FIRST_WEEK) else 800)]


class TestWeeklySchedule(unittest.TestCase):
    def test_the_note_goes_once_at_nine_local_for_its_monday(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2026-12-21T13:59:59Z"))
        composer, store, host = make_composer(folder, now=now, figures=weekly_figures,
                                              recommendation_fn=recommendation())
        early = composer.scheduled_summary(CLIENT)
        self.assertEqual((False, False), (early["sent"], early["due"]))
        self.assertEqual(("2026-12-21T14:00:00Z", "2026-12-21T14:00:00Z"),
                         (early["scheduled_for"], early["next_scheduled_for"]))
        self.assertEqual((None, None, [], None), (early["message_key"], early["message"], early["reports"], early["answer"]))
        self.assertEqual({}, host.messages)
        self.assertEqual([], store.find(CLIENT, "report"))

        now.time = utc("2026-12-21T14:00:00Z")
        first = composer.scheduled_summary(CLIENT)
        self.assertEqual((True, "weekly", "2026-12-21T14:00:00Z", "2026-12-28T14:00:00Z"),
                         (first["sent"], first["kind"], first["scheduled_for"], first["next_scheduled_for"]))
        key = "report:client-a:monday:2026-12-21"
        self.assertEqual(key, first["message_key"])
        self.assertEqual([("client-a", key)], list(host.messages))
        self.assertEqual("sent", first["answer"]["state"])
        for expected in (
                "Last week (2026-12-14 to 2026-12-20, America/New_York):",
                "42 registrations (out of 700), up from 30 (12).",
                "I recommend: Keep the ad and try a new reminder.",
                "Next summary: 2026-12-28T14:00:00Z (Monday 9 am America/New_York)."):
            self.assertIn(expected, first["message"])
        self.assertEqual(1, len(first["reports"]))
        weekly = first["reports"][0]
        self.assertEqual((WEEK_A, "not_sent", "owner-1", "email"),
                         (weekly["period"], weekly["provider_status"], weekly["recipient_ref"], weekly["channel"]))
        self.assertTrue(weekly["delivery_key"].startswith(weekly["report_id"] + ":"))
        self.assertEqual(1, len(store.find(CLIENT, "report")))

        again = composer.scheduled_summary(CLIENT)
        self.assertEqual(first["message"], again["message"])
        self.assertEqual(key, again["message_key"])
        self.assertEqual(1, len(host.messages), "the same scheduled period says one message")
        self.assertEqual(1, len(store.find(CLIENT, "report")), "one immutable snapshot for the period")
        self.assertEqual(weekly, again["reports"][0])

        now.time = utc("2026-12-22T14:00:00Z")
        missed = composer.scheduled_summary(CLIENT, as_of=utc("2026-12-22T14:00:00Z"))
        self.assertEqual((True, key, "2026-12-21T14:00:00Z"), (missed["sent"], missed["message_key"], missed["scheduled_for"]))
        self.assertEqual(1, len(host.messages), "a late run of Monday's job still says Monday's one message")
        self.assertEqual(weekly, missed["reports"][0])

        now.time = utc("2026-12-28T14:00:00Z")
        nxt = composer.scheduled_summary(CLIENT)
        self.assertEqual((True, "weekly", "report:client-a:monday:2026-12-28"),
                         (nxt["sent"], nxt["kind"], nxt["message_key"]))
        self.assertEqual(2, len(host.messages))
        self.assertIn("50 registrations (out of 700), up from 42 (8)", nxt["message"])
        self.assertIn("Next summary: 2027-01-04T14:00:00Z (Monday 9 am America/New_York).", nxt["message"])
        self.assertEqual(2, len(store.find(CLIENT, "report")))


class TestSaidOnce(unittest.TestCase):
    def setUp(self):
        self.now, self.shown = stand_ins.Clock(utc("2026-12-21T14:00:00Z")), {"registrations": 42}
        self.composer, self.store, self.host = make_composer(
            temp_folder(self), now=self.now, recommendation_fn=recommendation(),
            figures=lambda c, r, p: [figure("registrations", self.shown["registrations"], count=self.shown["registrations"], denominator=700)])
        self.asked, self.state = [], "sent"

        def message_owner(client_id, text, *, message_key):
            self.asked.append((message_key, text))
            return {"message_key": message_key, "state": self.state, "line": "Answered."}
        self.host.message_owner = message_owner

    def test_a_replay_with_new_numbers_does_not_even_ask_the_host_again(self):
        first = self.composer.scheduled_summary(CLIENT)
        self.shown["registrations"] = 99
        self.now.forward(7200)
        again = self.composer.scheduled_summary(CLIENT)
        self.assertEqual((first["message"], first["reports"], True), (again["message"], again["reports"], again["sent"]))
        self.assertEqual(1, len(self.asked))

    def test_a_message_that_did_not_go_out_is_not_called_sent_and_is_tried_again_word_for_word(self):
        for self.state in ("unavailable", "unknown"):
            self.assertFalse(self.composer.scheduled_summary(CLIENT)["sent"], self.state)
        self.shown["registrations"], self.state = 99, "sent"
        self.assertTrue(self.composer.scheduled_summary(CLIENT)["sent"])
        self.assertEqual((3, 1), (len(self.asked), len(set(self.asked))), "one key and one text, however often it is tried")

    def test_a_run_that_breaks_off_while_sending_says_the_same_words_under_the_same_key(self):
        works, self.host.message_owner = self.host.message_owner, None
        with self.assertRaises(TypeError):
            self.composer.scheduled_summary(CLIENT)
        kept = self.store.find(CLIENT, "report_message")[0]["body"]
        self.host.message_owner, self.shown["registrations"] = works, 99
        self.composer.scheduled_summary(CLIENT)
        self.assertEqual([("report:client-a:monday:2026-12-21", kept["text"])], self.asked)


class TestFirstMondayCombined(unittest.TestCase):
    def test_first_monday_sends_one_combined_message_with_weekly_and_month_views(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2027-01-04T14:00:00Z"))
        composer, store, host = make_composer(folder, now=now, figures=first_monday_figures,
                                              recommendation_fn=recommendation())
        sent = composer.scheduled_summary(CLIENT)
        self.assertEqual((True, "monthly", "2027-01-04T14:00:00Z", "2027-01-11T14:00:00Z"),
                         (sent["sent"], sent["kind"], sent["scheduled_for"], sent["next_scheduled_for"]))
        self.assertEqual("report:client-a:monday:2027-01-04", sent["message_key"])
        self.assertEqual(1, len(host.messages), "no second message on the first Monday")
        message = sent["message"]
        for expected in (
                "Last week (2026-12-28 to 2027-01-03, America/New_York): 5 registrations (out of 100), up from 4 (1).",
                "Last month (2026-12-01 to 2026-12-31, America/New_York): 40 registrations (out of 800), up from 30 (10).",
                "The week overlaps the month on 2026-12-28 to 2026-12-31 (local dates); "
                "results from those days are in both summaries, so the two are not to be added together.",
                "Next summary: 2027-01-11T14:00:00Z (Monday 9 am America/New_York)."):
            self.assertIn(expected, message)
        self.assertEqual(2, message.count("I recommend: Keep the ad and try a new reminder."))
        self.assertEqual(2, len(sent["reports"]))
        weekly, monthly = sent["reports"]
        self.assertEqual((FIRST_WEEK, MONTH), (weekly["period"], monthly["period"]))
        self.assertEqual((5, 40), (weekly["metrics"][0]["value"], monthly["metrics"][0]["value"]))
        self.assertNotEqual(weekly["report_id"], monthly["report_id"])
        self.assertNotEqual(weekly["text_file"], monthly["text_file"])
        self.assertEqual(2, len(store.find(CLIENT, "report")))

        again = composer.scheduled_summary(CLIENT)
        self.assertEqual(message, again["message"])
        self.assertEqual(1, len(host.messages))
        self.assertEqual(2, len(store.find(CLIENT, "report")))

    def test_a_stale_month_withholds_only_the_month_conclusion_in_the_same_message(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2027-01-04T14:00:00Z"))

        def recon(client_id, run_id, period):
            state = "stale" if period == MONTH else "fresh"
            return reconciliation(period, sources=[source("convert_and_flow", state=state,
                                                          read_at="2026-12-20T10:00:00Z", total=40)], trusted=True)

        composer, _, host = make_composer(folder, now=now, figures=first_monday_figures,
                                          reconciliation_fn=recon, recommendation_fn=recommendation())
        sent = composer.scheduled_summary(CLIENT)
        self.assertEqual(1, len(host.messages))
        self.assertIn("Last week (2026-12-28 to 2027-01-03, America/New_York): 5 registrations (out of 100), "
                      "up from 4 (1). I recommend: Keep the ad and try a new reminder.", sent["message"])
        self.assertIn("Recommendation withheld: source convert_and_flow is stale", sent["message"])
        self.assertEqual("Keep the ad and try a new reminder.", sent["reports"][0]["action"])
        self.assertIn("Recommendation withheld", sent["reports"][1]["action"])


class TestOtherZonesAndAdHocRequests(unittest.TestCase):
    def test_london_wall_clock_and_daylight_saving_set_the_boundaries(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2026-03-30T07:59:59Z"))
        reply = lambda client_id, run_id, period: [figure("registrations", 10, count=10, denominator=100)]
        london, _, london_host = make_composer(folder, now=now, figures=reply,
                                               access=BindingAccess(timezone="Europe/London"),
                                               recommendation_fn=recommendation())
        early = london.scheduled_summary(CLIENT)
        self.assertFalse(early["due"])
        self.assertEqual("2026-03-30T08:00:00Z", early["next_scheduled_for"])
        self.assertEqual({}, london_host.messages)

        now.time = utc("2026-03-30T08:00:00Z")
        sent = london.scheduled_summary(CLIENT)
        self.assertTrue(sent["sent"])
        self.assertEqual("report:client-a:monday:2026-03-30", sent["message_key"])
        self.assertIn("Last week (2026-03-23 to 2026-03-29, Europe/London)", sent["message"])
        self.assertEqual({"start": "2026-03-23T00:00:00Z", "end": "2026-03-29T23:00:00Z"},
                         sent["reports"][0]["period"])
        self.assertIn("Next summary: 2026-04-06T08:00:00Z (Monday 9 am Europe/London).", sent["message"])

        june = stand_ins.Clock(utc("2026-06-01T08:00:00Z"))
        june_folder = temp_folder(self)
        first, _, june_host = make_composer(june_folder, now=june, figures=reply, access=BindingAccess(timezone="Europe/London"),
                                           recommendation_fn=recommendation())
        combined = first.scheduled_summary(CLIENT)
        self.assertEqual(("monthly", 1), (combined["kind"], len(june_host.messages)))
        self.assertEqual({"start": "2026-05-24T23:00:00Z", "end": "2026-05-31T23:00:00Z"},
                         combined["reports"][0]["period"])
        self.assertEqual({"start": "2026-04-30T23:00:00Z", "end": "2026-05-31T23:00:00Z"},
                         combined["reports"][1]["period"])
        self.assertIn("Last week (2026-05-25 to 2026-05-31, Europe/London)", combined["message"])
        self.assertIn("Last month (2026-05-01 to 2026-05-31, Europe/London)", combined["message"])

    def test_client_may_ask_for_a_summary_of_any_period(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2026-12-22T14:30:00Z"))
        composer, store, host = make_composer(
            folder, now=now, figures=lambda c, r, p: [figure("registrations", 10, count=10, denominator=100)])
        asked = {"start": "2026-12-15T05:00:00Z", "end": "2026-12-17T05:00:00Z"}
        report = composer.compose(CLIENT, asked)
        self.assertEqual(asked, report["period"])
        self.assertEqual("2026-12-22T14:30:00Z", report["cutoff"])
        detail = host.fetch_file(CLIENT, "run-a", report["text_file"]).decode("utf-8")
        self.assertIn("Comparison period: 2026-12-13T05:00:00Z to 2026-12-15T05:00:00Z UTC.", detail)
        self.assertEqual(1, len(store.find(CLIENT, "report")))


class TestGuards(unittest.TestCase):
    def test_unknown_client_and_bad_inputs_send_nothing(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2026-12-21T14:00:00Z"))
        composer, store, host = make_composer(folder, now=now, figures=weekly_figures)
        self.assertIsNone(composer.scheduled_summary("client-b"))
        self.assertEqual({}, host.messages)
        self.assertEqual([], store.find("client-b", "report"))
        with self.assertRaises(Refusal):
            composer.scheduled_summary(CLIENT, as_of="2026-12-21")
        with self.assertRaises(Refusal):
            composer.scheduled_summary(CLIENT, as_of="2026-12-21 14:00")
        self.assertEqual({}, host.messages)

    def test_configuration_and_message_keys_are_validated(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2026-12-21T14:00:00Z"))
        for options in ({"channel": "sms"}, {"event_delay_allowance_hours": -1},
                        {"event_delay_allowance_hours": True}, {"recipient_ref": "not an id"},
                        {"event_delay_allowance_hours": 1.5}):
            with self.assertRaises(Refusal, msg=options):
                make_composer(folder, now=now, figures=weekly_figures, **options)
        store = stand_ins.StoreStandIn(now=now)
        host = stand_ins.OpenClawHostStandIn(folder)
        with self.assertRaises(Refusal):
            ReportComposer(store, stand_ins.ModuleStandIn("metrics"), ShapeReconciliation(lambda c, r, p: None),
                           stand_ins.ModuleStandIn("recommendations"), host, now=now, access=BindingAccess(),
                           channel="email", event_delay_allowance_hours=6)
        long_key = periods.message_key("c" * 128, "monday:2026-12-21")
        self.assertLessEqual(len(long_key), 128)
        self.assertTrue(long_key.startswith("report:"))


if __name__ == "__main__":
    unittest.main()
