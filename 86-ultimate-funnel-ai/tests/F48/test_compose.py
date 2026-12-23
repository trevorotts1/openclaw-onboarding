"""F48-A1: report content, worked arithmetic, zero outcomes, missing baseline, stale totals and corrections."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ufa.core.contracts import contract_tests, records, stand_ins
from ufa.core.contracts.interfaces import NoClient, Refusal

from support import (CLIENT, NY, ShapeReconciliation, campaign, figure, make_composer, reconciliation,
                     source, temp_folder, utc)

WEEK = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
PREV = {"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}
LATE_CLOCK = "2026-12-22T14:30:00Z"
RUN_AT = "2026-12-21T14:00:00Z"


def recommendation(action, reason):
    def answer(client_id, run_id, **more):
        if client_id != CLIENT:
            return None
        body = contract_tests.shape("recommendation", action=action, reason=reason)
        return stand_ins.stored("recommendation", body, record_id=f"recommendation:{run_id}", run_id=run_id)
    return answer


def worked_figures(state, previous):
    def figures(client_id, run_id, period):
        if client_id != CLIENT:
            return None
        if period == WEEK:
            return [
                figure("spend", state["spend"], currency="USD", source="Meta ad account"),
                figure("registrations", state["registrations"], count=state["registrations"], denominator=700, source="Convert & Flow"),
                figure("attendees", 28, count=28, source="Convert & Flow"),
                figure("attendance_rate", 66.7, count=28, denominator=42, source="Convert & Flow"),
                figure("net_sales", state["sales"], currency="USD", source="Payments"),
                figure("cost_per_registration", 10.0, denominator=42, currency="USD", source="Spend and registrations"),
                figure("cost_per_attendee", 15.0, denominator=28, currency="USD", source="Spend and attendees"),
                figure("roas", 0.4762, denominator=420, currency="USD", source="Payments and Meta ad account"),
            ]
        if period == PREV:
            return [
                figure("spend", previous["spend"], currency="USD", source="Meta ad account"),
                figure("registrations", previous["registrations"], count=previous["registrations"], denominator=600, source="Convert & Flow"),
                figure("attendees", 18, count=18, source="Convert & Flow"),
                figure("attendance_rate", 60.0, count=18, denominator=30, source="Convert & Flow"),
                figure("net_sales", previous["sales"], currency="USD", source="Payments"),
                figure("cost_per_registration", 10.0, denominator=prev_count(previous), currency="USD", source="Spend and registrations"),
                figure("cost_per_attendee", 20.0, denominator=18, currency="USD", source="Spend and attendees"),
                figure("roas", 0.5, denominator=prev_count(previous) * 10, currency="USD", source="Payments and Meta ad account"),
            ]
        return []
    return figures


def prev_count(previous):
    return previous["registrations"]


def worked_source(name, *, read_at, total=42, spend=None):
    return source(name, read_at=read_at, total=total, spend=spend)


def worked_reconciliation(client_id, run_id, period):
    return reconciliation(
        period,
        sources=[worked_source("convert_and_flow", read_at="2026-12-22T14:29:00Z",
                               spend={"amount_minor": 42000, "currency": "USD"}),
                 worked_source("meta", read_at="2026-12-22T14:28:00Z")],
        unmatched=["line-9"],
        corrections=["Revenue of $50 arrived after the cutoff and was left out of this report."],
        trusted=True)


class TestWorkedReport(unittest.TestCase):
    """The worked report of REA section 12 and its visible comparison."""

    def build(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc(LATE_CLOCK))
        return make_composer(
            folder, now=now,
            figures=worked_figures({"registrations": 42, "sales": 200, "spend": 420},
                                   {"registrations": 30, "sales": 150, "spend": 300}),
            reconciliation_fn=worked_reconciliation,
            recommendation_fn=recommendation("Keep the ad and try a new reminder.", "The reminder brings more people back."))

    def test_example_arithmetic_is_shown_with_denominators_and_comparison(self):
        composer, store, host = self.build()
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual(report, records.check("report", report))
        self.assertEqual(("client-a", "workspace-a", "location-a", ["run-a"]),
                         (report["client_id"], report["workspace_id"], report["location_id"], report["run_ids"]))
        self.assertEqual(WEEK, report["period"])
        self.assertEqual(LATE_CLOCK, report["cutoff"])
        self.assertEqual(NY, report["timezone"])
        self.assertEqual("Keep the ad and try a new reminder.", report["action"])
        self.assertEqual([], report["missing_counts"])
        self.assertEqual({"convert_and_flow": "fresh", "meta": "fresh"},
                         {row["source"]: row["state"] for row in report["freshness"]})
        by_name = {item["name"]: item for item in report["metrics"]}
        self.assertEqual((42, 42, 700), (by_name["registrations"]["value"], by_name["registrations"]["count"],
                                         by_name["registrations"]["denominator"]))
        self.assertEqual((28, 28), (by_name["attendees"]["value"], by_name["attendees"]["count"]))
        self.assertEqual((66.7, 28, 42), (by_name["attendance_rate"]["value"], by_name["attendance_rate"]["count"],
                                          by_name["attendance_rate"]["denominator"]))
        self.assertEqual(("USD", 420), (by_name["spend"]["currency"], by_name["spend"]["value"]))
        self.assertEqual(("USD", 200), (by_name["net_sales"]["currency"], by_name["net_sales"]["value"]))
        self.assertEqual((10.0, 15.0, 0.4762),
                         (by_name["cost_per_registration"]["value"], by_name["cost_per_attendee"]["value"],
                          by_name["roas"]["value"]))
        self.assertTrue(report["text_file"].startswith("runs/client-a/run-a/reports/report-"))
        self.assertTrue(report["text_file"].endswith(".html"))
        self.assertTrue(host.fetch_file(CLIENT, "run-a", report["text_file"]).startswith(b"<!doctype html>"))
        self.assertEqual(1, len(store.find(CLIENT, "report")))

        sent = composer.scheduled_summary(CLIENT, as_of=RUN_AT)
        self.assertTrue(sent["sent"])
        message = sent["message"]
        for expected in (
                "Last week (2026-12-14 to 2026-12-20, America/New_York):",
                "42 registrations (out of 700), up from 30 (12).",
                "28 attendees, up from 18 (10).",
                "66.7% attendance (28 of 42), up from 60% (6.7 points).",
                "$420 spend, up from $300 ($120).",
                "$200 recorded net sales, up from $150 ($50).",
                "$10 per registration, unchanged from $10.",
                "$15 per attendee, down from $20 ($5).",
                "$0.48 back per ad dollar so far, down from $0.50 ($0.02).",
                "I recommend: Keep the ad and try a new reminder. The reminder brings more people back."):
            self.assertIn(expected, message)
        self.assertIn("Next summary: 2026-12-28T14:00:00Z (Monday 9 am America/New_York).", message)

    def test_detail_view_shows_periods_sources_unmatched_records_and_next_run(self):
        composer, _, host = self.build()
        report = composer.compose(CLIENT, WEEK)
        detail = host.fetch_file(CLIENT, "run-a", report["text_file"]).decode("utf-8")
        for expected in (
                "<h1>Report</h1>",
                "Period: 2026-12-14T05:00:00Z to 2026-12-21T05:00:00Z UTC (2026-12-14 to 2026-12-20, America/New_York). Start included, end excluded.",
                "Comparison period: 2026-12-07T05:00:00Z to 2026-12-14T05:00:00Z UTC.",
                "Cutoff: 2026-12-22T14:30:00Z. Event delay allowance: 6 hours. Attribution rule version: 1.0.",
                "Campaigns: run-a.",
                "42000 USD minor units",
                "Sources this report relies on: convert_and_flow fresh, meta fresh.",
                "Campaign run-a reconciliation: trusted yes; unmatched 1; gaps none; corrections Revenue of $50 arrived after the cutoff and was left out of this report.",
                "<td>up from 30 (12)</td>",
                "<td>down from $20 ($5)</td>",
                "Reason: The reminder brings more people back. Affected group: Solo owners.",
                "status not_sent (preview; not sent yet).",
                "Next scheduled run: 2026-12-28T14:00:00Z (Monday 9 am America/New_York)."):
            self.assertIn(expected, detail)
        self.assertIn(f"key {report['delivery_key']};", detail)
        self.assertIn("recipient owner-1 by email", detail)


class TestZeroAndMissing(unittest.TestCase):
    def test_zero_outcomes_never_divide_and_replace_the_conclusion_with_the_explanation(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc(LATE_CLOCK))
        figures = lambda client_id, run_id, period: [
            figure("spend", 300, currency="USD"),
            figure("registrations", 0, count=0, denominator=500),
            figure("cost_per_registration", None, denominator=0, currency="USD", note="no outcomes yet"),
        ] if period == WEEK else []
        composer, _, _ = make_composer(
            folder, now=now, figures=figures,
            recommendation_fn=recommendation("Keep the ad and try a new reminder.", "The reminder brings more people back."))
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual(report, records.check("report", report))
        by_name = {item["name"]: item for item in report["metrics"]}
        self.assertEqual((0, 0, 500), (by_name["registrations"]["value"], by_name["registrations"]["count"],
                                       by_name["registrations"]["denominator"]))
        self.assertIsNone(by_name["cost_per_registration"]["value"])
        self.assertEqual(["per registration: no outcomes yet"], report["missing_counts"])
        self.assertTrue(report["action"].startswith("Recommendation withheld:"))
        self.assertIn("per registration: no outcomes yet", report["action"])
        sent = composer.scheduled_summary(CLIENT, as_of=RUN_AT)
        self.assertIn("0 registrations (out of 500)", sent["message"])
        self.assertIn("Recommendation withheld: per registration: no outcomes yet", sent["message"])
        self.assertNotIn("I recommend", sent["message"])
        for bad in ("$0 per registration", "$inf", "ZeroDivisionError"):
            self.assertNotIn(bad, sent["message"] + report["action"] + " ".join(report["missing_counts"]))

    def test_missing_baseline_is_named_and_no_recommendation_reads_no_recommendation_yet(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc(LATE_CLOCK))
        figures = lambda client_id, run_id, period: [
            figure("registrations", 42, count=42, denominator=700),
            figure("spend", 420, currency="USD"),
        ] if period == WEEK else []
        composer, _, _ = make_composer(
            folder, now=now, figures=figures,
            recommendation_fn=recommendation("Keep the ad and try a new reminder.", "The reminder brings more people back."))
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual("Keep the ad and try a new reminder.", report["action"])
        self.assertEqual([], report["missing_counts"])
        sent = composer.scheduled_summary(CLIENT, as_of=RUN_AT)
        self.assertIn("42 registrations (out of 700), no baseline to compare.", sent["message"])
        self.assertIn("I recommend: Keep the ad and try a new reminder.", sent["message"])

        quiet, _, _ = make_composer(folder + "/quiet", now=now, figures=figures,
                                    recommendation_fn=lambda *args, **more: None)
        self.assertIsNone(quiet.compose(CLIENT, WEEK)["action"])
        self.assertIn("There is no recommendation yet.", quiet.scheduled_summary(CLIENT, as_of=RUN_AT)["message"])

        missing_previous = lambda client_id, run_id, period: [
            figure("registrations", None, denominator=600, note="not counted")] if period == PREV else figures(client_id, run_id, period)
        other, _, _ = make_composer(folder + "/other", now=now, figures=missing_previous)
        message = other.scheduled_summary(CLIENT, as_of=RUN_AT)["message"]
        self.assertIn("42 registrations (out of 700), no baseline to compare.", message)


class TestStaleAndMissingTotals(unittest.TestCase):
    def figures(self, client_id, run_id, period):
        if period != WEEK:
            return []
        return [figure("registrations", 42, count=42, denominator=700), figure("spend", 420, currency="USD")]

    def build(self, reconciliation_fn):
        folder = temp_folder(self)
        return make_composer(folder, now=stand_ins.Clock(utc(LATE_CLOCK)), figures=self.figures,
                             reconciliation_fn=reconciliation_fn)

    def test_a_stale_source_withholds_the_recommendation_and_explains(self):
        composer, _, _ = self.build(lambda c, r, p: reconciliation(
            p, sources=[source("meta", state="stale", read_at="2026-12-20T10:00:00Z", total=40)], trusted=True))
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual([{"source": "meta", "last_good_at": "2026-12-20T10:00:00Z", "state": "stale"}],
                         report["freshness"])
        self.assertEqual([], report["missing_counts"])
        self.assertTrue(report["action"].startswith("Recommendation withheld:"))
        self.assertIn("source meta is stale", report["action"])
        message = composer.scheduled_summary(CLIENT, as_of=RUN_AT)["message"]
        self.assertIn("Recommendation withheld: source meta is stale", message)
        self.assertNotIn("I recommend", message)

    def test_a_missing_source_and_untrusted_reconciliation_explain_what_is_missing(self):
        composer, _, _ = self.build(lambda c, r, p: reconciliation(
            p, sources=[source("meta", state="missing", read_at=None, total=None)],
            gaps=["meta: not counted"], trusted=False))
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual([{"source": "meta", "last_good_at": None, "state": "missing"}], report["freshness"])
        self.assertEqual(["meta: not counted"], report["missing_counts"])
        for phrase in ("source meta is missing", "the reconciliation for run-a is not trusted", "meta: not counted"):
            self.assertIn(phrase, report["action"])
        self.assertTrue(report["action"].startswith("Recommendation withheld:"))

        untrusted, _, _ = self.build(lambda c, r, p: reconciliation(
            p, sources=[source("convert_and_flow")], gaps=[], trusted=False))
        report = untrusted.compose(CLIENT, WEEK)
        self.assertEqual([], report["missing_counts"])
        self.assertIn("the reconciliation for run-a is not trusted", report["action"])
        self.assertIn("Recommendation withheld", untrusted.scheduled_summary(CLIENT, as_of=RUN_AT)["message"])


class TestDelayedRecordsAndCorrections(unittest.TestCase):
    def test_late_records_are_labelled_as_a_correction_and_never_rewrite_the_first_snapshot(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc("2026-12-21T12:00:00Z"))  # 7 hours after the week ends
        state = {"registrations": 42, "sales": 200, "spend": 420}

        def figures(client_id, run_id, period):
            if period == WEEK:
                return [figure("registrations", state["registrations"], count=state["registrations"], denominator=700),
                        figure("net_sales", state["sales"], currency="USD"),
                        figure("spend", state["spend"], currency="USD")]
            return [figure("registrations", 30, count=30, denominator=600)] if period == PREV else []

        composer, store, host = make_composer(
            folder, now=now, figures=figures, event_delay_allowance_hours=24,
            recommendation_fn=recommendation("Keep the ad and try a new reminder.", "The reminder brings more people back."))
        first = composer.compose(CLIENT, WEEK)
        self.assertEqual(["records may still arrive: the event delay allowance ends 2026-12-22T05:00:00Z"],
                         first["missing_counts"])
        self.assertIn("event delay allowance", first["action"])
        self.assertTrue(first["action"].startswith("Recommendation withheld:"))
        self.assertEqual(1, len(store.find(CLIENT, "report")))

        state.update(registrations=43, sales=300)
        now.time = utc("2026-12-22T14:30:00Z")
        with self.assertRaises(Refusal) as caught:
            composer.compose(CLIENT, WEEK)
        self.assertIn("correction", str(caught.exception).lower())
        self.assertEqual(first, store.get(CLIENT, "report", first["report_id"]))

        corrected = composer.compose(CLIENT, WEEK, corrects_report_id=first["report_id"])
        self.assertEqual(corrected, records.check("report", corrected))
        self.assertNotEqual(first["report_id"], corrected["report_id"])
        self.assertEqual((1, first["report_id"]), (corrected["revision"], corrected["corrects_report_id"]))
        self.assertNotEqual(first["delivery_key"], corrected["delivery_key"])
        self.assertEqual(WEEK, corrected["period"])
        metric = {item["name"]: item for item in corrected["metrics"]}
        self.assertEqual(43, metric["registrations"]["value"])
        self.assertEqual("Keep the ad and try a new reminder.", corrected["action"])
        self.assertEqual([], corrected["missing_counts"])
        self.assertEqual(2, len(store.find(CLIENT, "report")))
        self.assertEqual(42, {item["name"]: item for item in first["metrics"]}["registrations"]["value"])
        detail = host.fetch_file(CLIENT, "run-a", corrected["text_file"]).decode("utf-8")
        self.assertIn("<h1>Correction to the report</h1>", detail)
        self.assertIn(f"Correction to report {first['report_id']}.", detail)

        for bad in ("report-made-up",):
            with self.assertRaises(Refusal):
                composer.compose(CLIENT, WEEK, corrects_report_id=bad)
        with self.assertRaises(Refusal):
            composer.compose(CLIENT, PREV, corrects_report_id=first["report_id"])


class TestSnapshotAndScope(unittest.TestCase):
    def test_one_snapshot_per_period_client_isolation_and_input_checks(self):
        folder = temp_folder(self)
        now = stand_ins.Clock(utc(LATE_CLOCK))
        state = {"registrations": 42}

        def figures(client_id, run_id, period):
            return [figure("registrations", state["registrations"], count=state["registrations"], denominator=700)] \
                if period == WEEK and client_id == CLIENT else []

        composer, store, _ = make_composer(
            folder, now=now, campaigns=[campaign(), campaign(client_id="client-b", run_id="run-b")], figures=figures)
        first = composer.compose(CLIENT, WEEK)
        self.assertEqual(first, composer.compose(CLIENT, WEEK))
        self.assertEqual([first], store.find(CLIENT, "report"))
        self.assertIsNone(composer.compose("client-b", WEEK))
        self.assertEqual([], store.find("client-b", "report"))
        state["registrations"] = 99
        with self.assertRaises(Refusal):
            composer.compose(CLIENT, WEEK)
        self.assertEqual([first], store.find(CLIENT, "report"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                composer.compose(blank, WEEK)
        with self.assertRaises(Refusal):
            composer.compose(CLIENT, {"start": "2026-12-21T05:00:00Z", "end": "2026-12-14T05:00:00Z"})

        empty, _, host = make_composer(folder + "/empty", now=now, campaigns=[], figures=figures)
        self.assertIsNone(empty.compose(CLIENT, WEEK))
        self.assertIsNone(empty.scheduled_summary(CLIENT, as_of=RUN_AT))
        self.assertEqual({}, host.messages)

        bad, _, _ = make_composer(folder + "/bad", now=now, figures=lambda c, r, p: [{"name": "registrations"}])
        with self.assertRaises(records.ContractError):
            bad.compose(CLIENT, WEEK)


if __name__ == "__main__":
    unittest.main()
