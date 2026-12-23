"""F23-A1: review price and fulfillment consistency across the set."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402

from ufa.adapters.skill49 import checks  # noqa: E402

STEPS_7 = ["main", "checkout", "upsell", "downsell", "upsell_2", "downsell_2", "thank_you"]


def offer_in(launch, offer_id):
    return next(o for o in launch["offers"] if o["offer_id"] == offer_id)


class OfferReviewUnitTest(unittest.TestCase):
    def test_a_consistent_launch_holds_across_the_seven_step_set(self):
        self.assertEqual(checks.offer_problems(rig.launch_record(), STEPS_7, location_id=rig.LOCATION), [])

    def test_price_problems_are_named(self):
        cases = []

        launch = rig.launch_record()
        offer_in(launch, "MAIN-A")["prices"][0]["approval_status"] = "recommended_unapproved"
        cases.append((launch, "has no approved price"))

        launch = rig.launch_record()
        offer_in(launch, "U2")["prices"][0]["currency"] = "EUR"
        cases.append((launch, "mixes currencies"))

        launch = rig.launch_record()
        u1 = offer_in(launch, "U1")["prices"][0]
        u1["billing_type"], u1["recurring_interval"] = "recurring", None
        cases.append((launch, "recurring_interval"))

        launch = rig.launch_record()
        d1 = offer_in(launch, "D1")["prices"][0]
        d1["billing_type"], d1["schedule"] = "installment", [{"amount_minor": 1000, "due": "today"},
                                                              {"amount_minor": 1000, "due": "in 30 days"}]
        cases.append((launch, "schedule adds up to 2000"))

        launch = rig.launch_record()
        offer_in(launch, "MAIN-A")["prices"] = []
        cases.append((launch, "has no price"))

        launch = rig.launch_record()
        offer_in(launch, "U1")["prices"][0]["amount_minor"] = -100
        cases.append((launch, "amount_minor"))

        launch = rig.launch_record()
        launch["offers"] = [o for o in launch["offers"] if o["slot"] != "upsell_2"]
        cases.append((launch, "no offer in slot 'upsell_2'"))

        launch = rig.launch_record()
        launch["offers"] = [o for o in launch["offers"] if o["slot"] != "bump"]
        cases.append((launch, "no offer in slot 'bump'"))

        launch = rig.launch_record(status="draft")
        cases.append((launch, "approved launch"))
        for launch, wanted in cases:
            problems = checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION)
            self.assertTrue(problems, wanted)
            self.assertTrue(any(wanted in p for p in problems), (wanted, problems))

    def test_a_repeating_price_with_its_interval_and_an_installment_that_adds_up_hold(self):
        launch = rig.launch_record()
        u1 = offer_in(launch, "U1")["prices"][0]
        u1["billing_type"], u1["recurring_interval"] = "recurring", "month"
        d1 = offer_in(launch, "D1")["prices"][0]
        d1["billing_type"], d1["schedule"] = "installment", [{"amount_minor": 1850, "due": "today"},
                                                             {"amount_minor": 1850, "due": "in 30 days"}]
        self.assertEqual(checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION), [])

    def test_fulfillment_problems_are_named(self):
        launch = rig.launch_record()
        offer_in(launch, "U1")["entitlement_ids"] = []
        problems = checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION)
        self.assertTrue(any("grants no entitlement" in p for p in problems), problems)

        launch = rig.launch_record()
        offer_in(launch, "U2")["requires"] = ["mentorship"]
        problems = checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION)
        self.assertTrue(any("requires mentorship, which no earlier purchase in this set grants" in p for p in problems),
                        problems)

        launch = rig.launch_record()
        offer_in(launch, "U2")["requires"] = ["base-a"]  # the main offer grants it
        self.assertEqual(checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION), [])

    def test_the_launch_must_be_for_this_location(self):
        problems = checks.offer_problems(rig.launch_record(location_id="location-elsewhere"), STEPS_7,
                                         location_id=rig.LOCATION)
        self.assertTrue(any("another location" in p or "not this campaign's" in p for p in problems), problems)

    def test_a_launch_that_names_no_location_is_not_this_campaigns(self):
        removed = rig.launch_record()
        del removed["location_id"]
        for launch in (removed, rig.launch_record(location_id=""), rig.launch_record(location_id=None)):
            with self.subTest(location=launch.get("location_id", "removed")):
                problems = checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION)
                self.assertTrue(any("not this campaign's" in p for p in problems), problems)

    def test_a_price_that_does_not_say_how_it_is_billed_is_named(self):
        launch = rig.launch_record()
        price = offer_in(launch, "U1")["prices"][0]
        del price["billing_type"]
        price["recurring_interval"] = "month"
        problems = checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION)
        self.assertTrue(any("offer U1 has billing_type None" in p for p in problems), problems)

    def test_an_installment_part_with_no_amount_is_named(self):
        launch = rig.launch_record()
        price = offer_in(launch, "D1")["prices"][0]
        price["billing_type"] = "installment"
        price["schedule"] = [{"amount_minor": 3700, "due": "today"}, {"due": "in 30 days"}]
        problems = checks.offer_problems(launch, STEPS_7, location_id=rig.LOCATION)
        self.assertTrue(any("offer D1 is paid in parts and a part names no amount" in p for p in problems), problems)

    def test_an_unrequested_offer_is_not_pitched_or_judged(self):
        launch = rig.launch_record()
        offer_in(launch, "U2")["prices"][0]["approval_status"] = "recommended_unapproved"
        self.assertEqual(checks.offer_problems(launch, ["main", "thank_you"], location_id=rig.LOCATION), [])


class OfferReviewThroughActionTest(unittest.TestCase):
    def refused_before_building(self, launch, wanted, *, steps=None):
        case = rig.Rig(self, steps=steps or ["main", "thank_you", "upsell"], launch=launch)
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn(wanted, result["message"])
        self.assertEqual(case.host.children, [], "the review runs before any builder or look child")
        self.assertEqual(case.page_revisions(), [])
        self.assertEqual(case.page_sets(), [])
        return case, result

    def test_an_inconsistent_price_stops_the_set_before_anything_is_built(self):
        launch = rig.launch_record()
        offer_in(launch, "MAIN-A")["prices"][0]["approval_status"] = "recommended_unapproved"
        self.refused_before_building(launch, "has no approved price")

    def test_an_unfulfillable_offer_stops_the_set(self):
        launch = rig.launch_record()
        offer_in(launch, "U1")["requires"] = ["prerequisite-nobody-grants"]
        self.refused_before_building(launch, "no earlier purchase in this set grants")

    def test_a_missing_launch_record_is_a_missing_prerequisite(self):
        case = rig.Rig(self, steps=["main", "thank_you"])
        (case.work_dir / "launch.json").unlink()
        result = case.handle()
        self.assertEqual(("failed", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("no launch record", result["message"])
        self.assertEqual(case.host.children, [])

    def test_the_offer_revision_must_be_the_campaigns(self):
        case = rig.Rig(self, steps=["main", "thank_you"])
        result = case.handle(inputs={"set_key": "class", "style": "signature", "offer_revision": 2,
                                     "steps": ["main", "thank_you"]})
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual(case.host.children, [])

    def test_a_missing_campaign_is_refused(self):
        case = rig.Rig(self, steps=["main", "thank_you"], seed_campaign=False)
        result = case.handle()
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertEqual(case.host.children, [])

    def test_a_verified_order_view_is_checked_against_the_same_approved_prices_and_entitlements(self):
        good = {
            "schema_version": "1.0", "confirmation": {"status": "confirmed", "all_set": True},
            "provenance": {"source": "verified_normalized_purchase_snapshot", "built_from_verified_snapshot": True},
            "items": [{"offer_id": "MAIN-A", "slot": "main", "display_name": "TEST ONLY Main",
                       "amount_minor": 9700, "currency": "USD", "display_status": "paid",
                       "entitlement_ids": ["base-a"]}],
        }
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("order-view.json", good)
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(1, case.page_sets()[-1]["body"]["sale_evidence"]["confirmed_sales"])

        bad = copy.deepcopy(good)
        bad["items"][0]["amount_minor"] = 1
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("order-view.json", bad)
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("not an approved price of slot 'main'", result["message"])
        self.assertEqual(case.host.children, [])

        bad = copy.deepcopy(good)
        bad["items"][0]["entitlement_ids"] = ["not-in-the-offer"]
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("order-view.json", bad)
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("does not include", result["message"])


class PaidLineReviewTest(unittest.TestCase):
    """The paid lines of a verified order view, reviewed through the action."""

    def build(self, launch, **line):
        item = {"offer_id": "MAIN-A", "slot": "main", "amount_minor": 9700, "currency": "USD",
                "display_status": "paid", "entitlement_ids": ["base-a"], **line}
        case = rig.Rig(self, steps=["main", "thank_you"], launch=launch)
        case.write_json("order-view.json", {
            "schema_version": "1.0", "confirmation": {"status": "confirmed", "all_set": True},
            "provenance": {"source": "verified_normalized_purchase_snapshot", "built_from_verified_snapshot": True},
            "items": [item]})
        return case, case.handle()

    def refused_before_building(self, launch, wanted, **line):
        case, result = self.build(launch, **line)
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]), result["message"])
        self.assertIn(wanted, result["message"])
        self.assertEqual(case.host.children, [], "the review runs before any builder or look child")
        self.assertEqual(case.page_sets(), [], "no sale is counted from a refused line")

    def test_a_line_paid_at_an_unapproved_price_is_refused_and_at_the_approved_price_holds(self):
        launch = rig.launch_record()
        prices = offer_in(launch, "MAIN-A")["prices"]
        prices.append({**prices[0], "price_choice_id": "MAIN-A-LOW", "amount_minor": 4900,
                       "approval_status": "recommended_unapproved"})
        self.refused_before_building(launch, "not an approved price of slot 'main'", amount_minor=4900)
        case, result = self.build(launch, amount_minor=9700)
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(1, case.page_sets()[-1]["body"]["sale_evidence"]["confirmed_sales"])

    def test_a_line_is_compared_with_its_own_offer_not_with_another_of_the_same_slot(self):
        launch = rig.launch_record()
        launch["offers"].append({**copy.deepcopy(offer_in(launch, "MAIN-A")), "offer_id": "MAIN-B",
                                 "entitlement_ids": ["base-b"]})
        offer_in(launch, "MAIN-B")["prices"][0]["amount_minor"] = 19700
        self.refused_before_building(launch, "not an approved price of slot 'main'",
                                     offer_id="MAIN-B", amount_minor=9700, entitlement_ids=["base-b"])
        self.refused_before_building(launch, "does not include", entitlement_ids=["base-b"])
        self.refused_before_building(launch, "does not price", offer_id="MAIN-C")
        _, result = self.build(launch, offer_id="MAIN-B", amount_minor=19700, entitlement_ids=["base-b"])
        self.assertEqual("done", result["state"], result["message"])

    def test_a_paid_line_that_grants_nothing_is_refused(self):
        self.refused_before_building(rig.launch_record(), "grants no entitlement", entitlement_ids=[])


if __name__ == "__main__":
    unittest.main()
