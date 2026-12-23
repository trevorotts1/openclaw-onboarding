"""F48-A1: a client's campaigns combine by what they were divided by; one currency; client and location scope."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import CLIENT, NY, business, campaign, figure, make_composer, temp_folder, utc

from ufa.core.contracts import stand_ins
from ufa.core.contracts.interfaces import Refusal

WEEK = {"start": "2026-12-14T05:00:00Z", "end": "2026-12-21T05:00:00Z"}
TWO = [campaign(), campaign(run_id="run-b")]


class CombineCase(unittest.TestCase):
    def report(self, figures, campaigns=TWO, **more):
        composer, self.store, _ = make_composer(temp_folder(self), now=stand_ins.Clock(utc("2026-12-22T14:30:00Z")), campaigns=campaigns,
                                                figures=figures, **more)
        found = composer.compose(CLIENT, WEEK)
        return found, {item["name"]: item for item in found["metrics"]}

    def pair(self, a, b):
        return self.report(lambda c, run_id, p: a if run_id == "run-a" else b)


class TestCombining(CombineCase):
    def test_totals_add_and_rates_are_divided_again(self):
        report, found = self.pair(business(spend=30000, registrations=20, assigned=700, attended=13, net=10000),
                                  business(spend=12000, registrations=22, assigned=300, attended=15, net=10000))
        self.assertEqual(["run-a", "run-b"], report["run_ids"])
        self.assertEqual((42000, 42, 1000, 20000), (found["spend"]["value"], found["registrations"]["value"],
                                                    found["registrations"]["denominator"], found["net_sales"]["value"]))
        self.assertEqual((28 / 42, 28, 42), tuple(found["show_rate"][k] for k in ("value", "count", "denominator")))
        self.assertAlmostEqual(20000 / 42000, found["return_on_ad_spend"]["value"])
        self.assertEqual((1000, 1500), (found["cost_per_registration"]["value"], found["cost_per_attendee"]["value"]))

    def test_a_campaign_with_spend_and_no_results_still_counts_in_the_cost(self):
        def cost(spend, results):
            return [figure("cost_per_verified_outcome", spend / results if results else None, count=spend, denominator=results,
                           currency="USD", note="No confirmed results yet.")]
        report, found = self.pair(cost(10000, 10), cost(5000, 0))
        self.assertEqual((1500, 15000, 10), tuple(found["cost_per_verified_outcome"][k] for k in ("value", "count", "denominator")))
        self.assertEqual([], report["missing_counts"])

    def test_one_campaign_with_an_unknown_total_makes_the_whole_unknown(self):
        report, found = self.pair(business(spend=30000, registrations=20, assigned=700, attended=13, net=10000),
                                  business(registrations=22, assigned=300, attended=15, net=10000))
        self.assertIsNone(found["spend"]["value"])
        self.assertIsNone(found["cost_per_registration"]["value"])
        self.assertIn("spend: spend unknown", report["missing_counts"])
        self.assertTrue(report["action"].startswith("Recommendation withheld"))

    def test_two_currencies_are_never_added_and_the_report_says_why(self):
        report, found = self.pair([figure("spend", 30000, currency="USD")], [figure("spend", 12000, currency="EUR")])
        self.assertIsNone(found["spend"]["value"])
        self.assertIn("spend: in more than one currency (EUR, USD), so not added", report["missing_counts"])

    def test_a_rate_that_does_not_say_what_it_was_divided_by_is_not_combined(self):
        report, found = self.pair([figure("sign_up_rate", 0.1, count=1, denominator=10)], [figure("sign_up_rate", 0.2, count=2)])
        self.assertIsNone(found["sign_up_rate"]["value"])
        self.assertTrue(report["action"].startswith("Recommendation withheld"))


class TestScope(CombineCase):
    def one(self, client_id, run_id, period):
        self.asked.append((client_id, run_id))
        return [figure("registrations", 1, count=1, denominator=10)]

    def setUp(self):
        self.asked = []

    def test_a_report_holds_one_client_and_one_location(self):
        report, _ = self.report(self.one, [campaign(), campaign(run_id="run-b", location_id="location-b"), campaign(client_id="client-b", run_id="run-c")])
        self.assertEqual(["run-a"], report["run_ids"])
        self.assertEqual({(CLIENT, "run-a")}, set(self.asked))

    def test_two_locations_need_one_to_be_named(self):
        there = [campaign(), campaign(run_id="run-b", location_id="location-b")]
        with self.assertRaises(Refusal):
            self.report(self.one, there, access=None, timezone=NY)
        report, _ = self.report(self.one, there, access=None, timezone=NY, location_id="location-b")
        self.assertEqual(("location-b", ["run-b"]), (report["location_id"], report["run_ids"]))


if __name__ == "__main__":
    unittest.main()
