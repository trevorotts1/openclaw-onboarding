"""F23-A2: no imitation payment inputs and no sale inferred from a thank-you view."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig  # noqa: E402

from ufa.adapters.skill49 import checks  # noqa: E402


class PaymentInputUnitTest(unittest.TestCase):
    def test_card_expiry_and_security_code_fields_are_found(self):
        hits = [
            '<input name="card_number" type="text">',
            '<input id="cc-number" autocomplete="cc-number">',
            '<input placeholder="Card number">',
            '<input data-next="/a?id=5" id="cc-number">',
            '<input name="expiry_date" placeholder="MM/YY">',
            '<input aria-label="CVC">',
            '<textarea name="cardholder"></textarea>',
            "Card number: ____",
            "Please enter your card number to continue.",
            "Expiry date: [MM/YY]",
            "Security code: 123",
            "Enter your CVC:",
        ]
        for text in hits:
            with self.subTest(text=text):
                self.assertTrue(checks.card_field_hits(text), text)

    def test_an_input_whose_only_payment_signal_is_its_autocomplete_is_found(self):
        for value in ('"cc-number"', "'cc-csc'", '"billing cc-exp"', "cc-number"):
            text = f'<input type="text" name="field-3" id="f3" placeholder="Type here" autocomplete={value}>'
            with self.subTest(text=text):
                self.assertTrue(checks.card_field_hits(text), text)

    def test_ordinary_fields_and_reassurance_prose_are_not_payment_inputs(self):
        clean = [
            '<input name="first_name" placeholder="Your first name">',
            '<input type="email" name="email">',
            '<input name="phone" placeholder="Phone">',
            '<input name="first_name" autocomplete="given-name">',
            "<input name=email autocomplete=email>",
            "<p>We never store your credit card on this page.</p>",
            "<p>Payments are handled on our secure order form.</p>",
            '<button type="submit">Save my seat</button>',
            "",
        ]
        for text in clean:
            with self.subTest(text=text):
                self.assertEqual(checks.card_field_hits(text), [], text)


class PaymentInputThroughActionTest(unittest.TestCase):
    def test_a_step_page_with_an_imitation_payment_input_is_named_and_not_finished(self):
        html = rig.page_html("checkout").replace(
            "</main>", '<form><input name="card_number" placeholder="Card number"></form></main>')
        case = rig.Rig(self, steps=["main", "checkout", "thank_you"],
                       host_kw={"html_overrides": {"checkout": html}})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("checkout", result["message"])
        self.assertIn("imitation payment input", result["message"])
        self.assertNotIn("checkout", [r["body"]["page_key"] for r in case.page_revisions()])
        self.assertFalse(case.page_sets()[-1]["body"]["finished"])

    def test_a_page_whose_only_payment_signal_is_an_autocomplete_is_refused(self):
        html = rig.page_html("checkout").replace(
            "</main>", '<form><input name="field-3" placeholder="Type here" autocomplete="cc-number"></form></main>')
        case = rig.Rig(self, steps=["main", "checkout", "thank_you"],
                       host_kw={"html_overrides": {"checkout": html}})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("The checkout page carries an imitation payment input", result["message"])
        self.assertFalse(case.page_sets()[-1]["body"]["finished"])

    def test_every_step_page_is_scanned_not_only_checkout(self):
        html = rig.page_html("upsell_1").replace("</main>", "<p>Expiry date: MM/YY</p></main>")
        case = rig.Rig(self, steps=["main", "upsell", "thank_you"],
                       host_kw={"html_overrides": {"upsell_1": html}})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("upsell", result["message"])
        self.assertIn("imitation payment input", result["message"])

    def test_reassurance_prose_on_a_page_is_allowed(self):
        html = rig.page_html("landing").replace("</main>", "<p>We never store your credit card.</p></main>")
        case = rig.Rig(self, steps=["main", "thank_you"], host_kw={"html_overrides": {"landing": html}})
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])


class SaleEvidenceUnitTest(unittest.TestCase):
    def test_a_thank_you_view_is_never_a_sale(self):
        case = rig.Rig(self, steps=["main", "thank_you"], seed_work=True)
        case.write_json("thank-you-view.json", {"views": 12, "confirmation_shown": 3})
        evidence, problems = checks.sale_evidence(case.work_dir)
        self.assertEqual(problems, [])
        self.assertIsNone(evidence["confirmed_sales"], "a view count is not a sale: unknown reads None, never nought")
        self.assertEqual("none", evidence["source"])
        self.assertEqual(12, evidence["thank_you_views_ignored"])

    def test_a_record_claiming_a_sale_from_a_thank_you_view_is_refused(self):
        for claim in ({"sale_inferred_from_thank_you_view": True}, {"source": "thank_you_view", "confirmed_sale": True},
                      {"purchase": True}):
            with self.subTest(claim=claim):
                case = rig.Rig(self, steps=["main", "thank_you"])
                case.write_json("thank-you-view.json", claim)
                evidence, problems = checks.sale_evidence(case.work_dir)
                self.assertTrue(problems)
                self.assertTrue(all("never inferred from a thank-you view" in p for p in problems), problems)

    def test_an_order_view_must_come_from_a_verified_purchase_snapshot(self):
        order = {"schema_version": "1.0", "confirmation": {"status": "confirmed"},
                 "provenance": {"source": "thank_you_page", "built_from_verified_snapshot": False},
                 "items": [{"offer_id": "MAIN-A", "slot": "main", "amount_minor": 9700, "currency": "USD",
                            "display_status": "paid", "entitlement_ids": ["base-a"]}]}
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("order-view.json", order)
        _, problems = checks.sale_evidence(case.work_dir)
        self.assertTrue(problems)
        self.assertIn("verified purchase snapshot", problems[0])

    def test_only_paid_lines_of_a_verified_order_are_counted(self):
        order = {"schema_version": "1.0", "confirmation": {"status": "confirmed", "all_set": True},
                 "provenance": {"source": "verified_normalized_purchase_snapshot", "built_from_verified_snapshot": True},
                 "items": [
                     {"offer_id": "MAIN-A", "slot": "main", "amount_minor": 9700, "currency": "USD",
                      "display_status": "paid", "entitlement_ids": ["base-a"]},
                     {"offer_id": "BUMP", "slot": "bump", "amount_minor": 2700, "currency": "USD",
                      "display_status": "pending", "entitlement_ids": ["workbook"]},
                 ]}
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("order-view.json", order)
        evidence, problems = checks.sale_evidence(case.work_dir)
        self.assertEqual(problems, [])
        self.assertEqual((1, "verified_order"), (evidence["confirmed_sales"], evidence["source"]))
        self.assertEqual(["MAIN-A"], [i["offer_id"] for i in evidence["paid_items"]])

    def test_a_thank_you_view_is_ignored_when_a_verified_order_exists_too(self):
        order = {"schema_version": "1.0", "confirmation": {"status": "confirmed"},
                 "provenance": {"built_from_verified_snapshot": True},
                 "items": [{"offer_id": "MAIN-A", "slot": "main", "amount_minor": 9700, "currency": "USD",
                            "display_status": "paid", "entitlement_ids": ["base-a"]}]}
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("order-view.json", order)
        case.write_json("thank-you-view.json", {"views": 40})
        evidence, problems = checks.sale_evidence(case.work_dir)
        self.assertEqual(problems, [])
        self.assertEqual((1, 40), (evidence["confirmed_sales"], evidence["thank_you_views_ignored"]))


class SaleEvidenceThroughActionTest(unittest.TestCase):
    def test_the_set_record_keeps_the_ignored_thank_you_views_and_no_sale(self):
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("thank-you-view.json", {"views": 12})
        result = case.handle()
        self.assertEqual("done", result["state"], result["message"])
        evidence = case.page_sets()[-1]["body"]["sale_evidence"]
        self.assertIsNone(evidence["confirmed_sales"])
        self.assertEqual(12, evidence["thank_you_views_ignored"])

    def test_a_sale_claimed_from_a_thank_you_view_stops_the_set(self):
        case = rig.Rig(self, steps=["main", "thank_you"])
        case.write_json("thank-you-view.json", {"views": 12, "sale_inferred_from_thank_you_view": True})
        result = case.handle()
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("never inferred from a thank-you view", result["message"])
        self.assertEqual(case.host.children, [])


if __name__ == "__main__":
    unittest.main()
