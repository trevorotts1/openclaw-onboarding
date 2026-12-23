"""F48-A1: all of a client's campaigns combine with denominators; one currency; client and location scope."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ufa.core.contracts import stand_ins
from ufa.core.contracts.interfaces import Refusal

from support import CLIENT, NY, campaign, figure, make_composer, temp_folder, utc

WEEK = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
PREV = {"start": "2026-12-07T05:00:00Z", "end": "2026-12-14T05:00:00Z"}
LATE_CLOCK = "2026-12-22T14:30:00Z"
RUN_AT = "2026-12-21T14:00:00Z"

CURRENT = {
    "run-a": [("registrations", 20, 20, 700), ("spend", 300, None, None), ("attendance_rate", 70.0, 7, 10),
              ("cost_per_registration", 15.0, None, 20), ("roas", 0.5, None, 300)],
    "run-b": [("registrations", 22, 22, 300), ("spend", 120, None, None), ("attendance_rate", 50.0, 5, 10),
              ("cost_per_registration", 5.4545, None, 22), ("roas", 0.4, None, 120)],
}
PREVIOUS = {
    "run-a": [("registrations", 15, 15, 600), ("spend", 200, None, None), ("attendance_rate", 60.0, 6, 10),
              ("cost_per_registration", 10.0, None, 15), ("roas", 0.45, None, 200)],
    "run-b": [("registrations", 10, 10, 200), ("spend", 100, None, None), ("attendance_rate", 40.0, 4, 10),
              ("cost_per_registration", 10.0, None, 10), ("roas", 0.4, None, 100)],
}


def two_campaign_figures(client_id, run_id, period):
    rows_source = CURRENT if period == WEEK else PREVIOUS
    if client_id != CLIENT or run_id not in rows_source:
        return []
    result = []
    for name, value, count, denominator in rows_source[run_id]:
        currency = "USD" if name in ("spend", "cost_per_registration", "roas") else None
        source_name = "Meta ad account" if name == "spend" else "Convert & Flow"
        result.append(figure(name, value, count=count, denominator=denominator, currency=currency, source=source_name))
    return result


class TestCombiningCampaigns(unittest.TestCase):
    def test_figures_sum_counts_and_denominators_and_rates_are_weighted(self):
        folder = temp_folder(self)
        composer, _, _ = make_composer(
            folder, now=stand_ins.Clock(utc(LATE_CLOCK)), campaigns=[campaign(), campaign(run_id="run-b")],
            figures=two_campaign_figures)
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual(["run-a", "run-b"], report["run_ids"])
        by_name = {item["name"]: item for item in report["metrics"]}
        self.assertEqual((42, 42, 1000), (by_name["registrations"]["value"], by_name["registrations"]["count"],
                                         by_name["registrations"]["denominator"]))
        self.assertEqual((420, "USD"), (by_name["spend"]["value"], by_name["spend"]["currency"]))
        self.assertEqual("combined from 2 campaigns", by_name["spend"]["note"])
        self.assertEqual((60.0, 12, 20), (by_name["attendance_rate"]["value"], by_name["attendance_rate"]["count"],
                                          by_name["attendance_rate"]["denominator"]))
        self.assertEqual((10.0, 42), (by_name["cost_per_registration"]["value"], by_name["cost_per_registration"]["denominator"]))
        self.assertEqual((0.4714, 420), (by_name["roas"]["value"], by_name["roas"]["denominator"]))
        message = composer.scheduled_summary(CLIENT, as_of=RUN_AT)["message"]
        self.assertIn("42 registrations (out of 1000), up from 25 (17).", message)
        self.assertIn("$420 spend, up from $300 ($120).", message)
        self.assertIn("60% attendance (12 of 20), up from 50% (10 points).", message)
        self.assertIn("$10 per registration, unchanged from $10.", message)
        self.assertIn("$0.47 back per ad dollar so far", message)

    def test_two_currencies_are_never_added_together(self):
        folder = temp_folder(self)

        def mixed(client_id, run_id, period):
            if period != WEEK:
                return []
            return [figure("spend", 300 if run_id == "run-a" else 120,
                           currency="USD" if run_id == "run-a" else "EUR", source="Ad accounts")]

        composer, store, _ = make_composer(folder, now=stand_ins.Clock(utc(LATE_CLOCK)),
                                           campaigns=[campaign(), campaign(run_id="run-b")], figures=mixed)
        with self.assertRaises(Refusal) as caught:
            composer.compose(CLIENT, WEEK)
        self.assertIn("different currencies", str(caught.exception))
        self.assertEqual([], store.find(CLIENT, "report"))

    def test_a_rate_without_denominators_is_not_invented(self):
        folder = temp_folder(self)

        def figures(client_id, run_id, period):
            if period != WEEK:
                return []
            return [figure("conversion_rate", 10.0 if run_id == "run-a" else 20.0,
                           count=1 if run_id == "run-a" else 2, denominator=10 if run_id == "run-a" else None)]

        composer, _, _ = make_composer(folder, now=stand_ins.Clock(utc(LATE_CLOCK)),
                                       campaigns=[campaign(), campaign(run_id="run-b")], figures=figures)
        report = composer.compose(CLIENT, WEEK)
        rate = report["metrics"][0]
        self.assertIsNone(rate["value"])
        self.assertIn("not combined: no denominator on every campaign", rate["note"])
        self.assertTrue(report["action"].startswith("Recommendation withheld:"))
        self.assertIn("conversion rate: combined from 2 campaigns; not combined: no denominator on every campaign",
                      report["missing_counts"])

    def test_worked_report_arithmetic_is_derived_from_business_metrics_figures(self):
        folder = temp_folder(self)
        rows = {
            (WEEK["start"], "run-a"): [("spend", 300, None, None), ("registrations", 20, 20, 700),
                                       ("show_rate", 65.0, 13, 20), ("net_sales", 100, None, None),
                                       ("return_on_ad_spend", 0.3333, None, 300)],
            (WEEK["start"], "run-b"): [("spend", 120, None, None), ("registrations", 22, 22, 300),
                                       ("show_rate", 68.1818, 15, 22), ("net_sales", 100, None, None),
                                       ("return_on_ad_spend", 0.8333, None, 120)],
            (PREV["start"], "run-a"): [("spend", 300, None, None), ("registrations", 18, 18, 600),
                                       ("show_rate", 61.1111, 11, 18), ("net_sales", 100, None, None),
                                       ("return_on_ad_spend", 0.4, None, 300)],
            (PREV["start"], "run-b"): [("spend", 120, None, None), ("registrations", 12, 12, 300),
                                       ("show_rate", 58.3333, 7, 12), ("net_sales", 100, None, None),
                                       ("return_on_ad_spend", 0.5, None, 120)],
        }

        def figures(client_id, run_id, period):
            rows_here = rows.get((period["start"], run_id), [])
            result = []
            for name, value, count, denominator in rows_here:
                currency = "USD" if name in ("spend", "net_sales", "return_on_ad_spend") else None
                source_name = "Meta ad account" if name == "spend" else "Payments" if name in ("net_sales", "return_on_ad_spend") else "Convert & Flow"
                result.append(figure(name, value, count=count, denominator=denominator, currency=currency, source=source_name))
            return result

        composer, _, _ = make_composer(folder, now=stand_ins.Clock(utc(LATE_CLOCK)),
                                       campaigns=[campaign(), campaign(run_id="run-b")], figures=figures)
        report = composer.compose(CLIENT, WEEK)
        by_name = {item["name"]: item for item in report["metrics"]}
        self.assertEqual((42, 42, 1000), (by_name["registrations"]["value"], by_name["registrations"]["count"],
                                         by_name["registrations"]["denominator"]))
        self.assertEqual((66.6667, 28, 42), (by_name["show_rate"]["value"], by_name["show_rate"]["count"],
                                             by_name["show_rate"]["denominator"]))
        self.assertEqual((420, "USD"), (by_name["spend"]["value"], by_name["spend"]["currency"]))
        self.assertEqual((200, "USD"), (by_name["net_sales"]["value"], by_name["net_sales"]["currency"]))
        self.assertEqual((10.0, 42, "USD"), (by_name["cost_per_registration"]["value"],
                                             by_name["cost_per_registration"]["denominator"],
                                             by_name["cost_per_registration"]["currency"]))
        self.assertEqual((15.0, 28), (by_name["cost_per_attendee"]["value"], by_name["cost_per_attendee"]["denominator"]))
        self.assertIn("calculated from spend divided by 42 registrations", by_name["cost_per_registration"]["note"])
        self.assertIn("calculated from spend divided by 28 attendees", by_name["cost_per_attendee"]["note"])
        self.assertEqual([], report["missing_counts"])
        message = composer.scheduled_summary(CLIENT, as_of=RUN_AT)["message"]
        for expected in (
                "42 registrations (out of 1000), up from 30 (12).",
                "$420 spend, unchanged from $420.",
                "$10 per registration, down from $14 ($4).",
                "$15 per attendee, down from $23.33 ($8.33).",
                "66.7% show rate (28 of 42), up from 60% (6.7 points).",
                "$200 recorded net sales, unchanged from $200.",
                "$0.48 back per ad dollar so far, up from $0.43 ($0.05)."):
            self.assertIn(expected, message)
        self.assertIn("Detailed view: runs/client-a/run-a/reports/", message)

    def test_zero_outcomes_across_campaigns_are_never_divided(self):
        folder = temp_folder(self)

        def figures(client_id, run_id, period):
            if period != WEEK:
                return []
            return [figure("registrations", 0, count=0, denominator=500),
                    figure("cost_per_registration", None, denominator=0, currency="USD", note="no outcomes yet")]

        composer, _, _ = make_composer(folder, now=stand_ins.Clock(utc(LATE_CLOCK)),
                                       campaigns=[campaign(), campaign(run_id="run-b")], figures=figures)
        report = composer.compose(CLIENT, WEEK)
        by_name = {item["name"]: item for item in report["metrics"]}
        self.assertEqual((0, 0, 1000), (by_name["registrations"]["value"], by_name["registrations"]["count"],
                                        by_name["registrations"]["denominator"]))
        self.assertIsNone(by_name["cost_per_registration"]["value"])
        self.assertEqual(["per registration: no outcomes yet"], report["missing_counts"])
        self.assertIn("per registration: no outcomes yet", report["action"])
        self.assertNotIn("I recommend", composer.scheduled_summary(CLIENT, as_of=RUN_AT)["message"])

    def test_a_ratio_style_rate_reads_as_a_percentage(self):
        folder = temp_folder(self)
        figures = lambda client_id, run_id, period: [
            figure("attendance_rate", 0.667, count=28, denominator=42)] if period == WEEK else []
        composer, _, _ = make_composer(folder, now=stand_ins.Clock(utc(LATE_CLOCK)), figures=figures)
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual(0.667, report["metrics"][0]["value"])
        self.assertIn("66.7% attendance (28 of 42)", composer.scheduled_summary(CLIENT, as_of=RUN_AT)["message"])


class TestScope(unittest.TestCase):
    def test_a_report_holds_one_client_and_one_location(self):
        folder = temp_folder(self)
        calls = []

        def figures(client_id, run_id, period):
            calls.append((client_id, run_id, period))
            return [figure("registrations", 1, count=1, denominator=10)] if period == WEEK else []

        composer, _, _ = make_composer(
            folder, now=stand_ins.Clock(utc(LATE_CLOCK)),
            campaigns=[campaign(), campaign(run_id="run-b", location_id="location-b"),
                       campaign(client_id="client-b", run_id="run-c", location_id="location-a")],
            figures=figures)
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual(["run-a"], report["run_ids"])
        self.assertEqual({"run-a"}, {run_id for _, run_id, _ in calls})
        self.assertEqual({CLIENT}, {client for client, _, _ in calls})

    def test_two_locations_for_one_client_are_refused_without_a_named_location(self):
        folder = temp_folder(self)
        composer, store, _ = make_composer(
            folder, now=stand_ins.Clock(utc(LATE_CLOCK)), access=None, timezone=NY, currency="USD",
            campaigns=[campaign(), campaign(run_id="run-b", location_id="location-b")],
            figures=lambda c, r, p: [figure("registrations", 1, count=1, denominator=10)])
        with self.assertRaises(Refusal) as caught:
            composer.compose(CLIENT, WEEK)
        self.assertIn("more than one location", str(caught.exception))
        self.assertEqual([], store.find(CLIENT, "report"))

    def test_a_composer_without_a_binding_uses_the_named_location_and_zone(self):
        folder = temp_folder(self)
        composer, _, _ = make_composer(
            folder, now=stand_ins.Clock(utc(LATE_CLOCK)), access=None, timezone=NY, currency="USD",
            location_id="location-b",
            campaigns=[campaign(), campaign(run_id="run-b", location_id="location-b")],
            figures=lambda c, r, p: [figure("spend", 10, currency="USD")] if p == WEEK else [])
        report = composer.compose(CLIENT, WEEK)
        self.assertEqual(("location-b", NY, "USD"), (report["location_id"], report["timezone"], report["metrics"][0]["currency"]))


if __name__ == "__main__":
    unittest.main()
