"""F06 hand-written rows: A1 date corrections, A2 no invented content, A3 missing sources, A4 website scan."""
import json
import unittest

from support import (ABOUT, CLASS, CORE_ANSWERS, DATED, GONE, HOME, NOBRAND, PRICING, REFERENCE, IntakeCase,
                     SavedSites, command, fixture)
from ufa.campaign.intake import intake as intake_module, rules, website
from ufa.core.contracts import contract_tests, records
from ufa.core.contracts.interfaces import Refusal


def named(facts, name):
    return [f for f in facts if f["name"] == name]


class TestWebsiteScanRow(IntakeCase, unittest.TestCase):
    """F06-A4: nothing is guessed; every fact carries its address and waits for confirmation;
    a failed or refused fetch is reported, not filled in."""

    def scan(self, address, own_site):
        return records.check("result", self.intake.handle(command("offer.scan_page", inputs={"address": address, "own_site": own_site})))

    def test_scanned_facts_carry_their_address_and_wait_for_the_owner(self):
        result = self.scan(HOME, True)
        self.assertEqual("done", result["state"], result["message"])
        facts = result["details"]["facts"]
        self.assertTrue(facts)
        self.assertEqual("https://www.example.com/assets/logo.svg", named(facts, "logo")[0]["value"])
        self.assertTrue(all(f["source"] == HOME for f in facts))
        self.assertTrue(all(f["state"] == "unconfirmed" for f in facts))
        record = self.intake.offer("client-a", "run-a")
        self.assertEqual(1, record["revision"])
        self.assertFalse(record["body"]["confirmed"])
        self.assertTrue(all(f["state"] == "unconfirmed" for f in record["body"]["facts"]))

        for name, value in CORE_ANSWERS:
            self.intake.answer("client-a", "run-a", name, value)
        self.assertFalse(self.intake.offer("client-a", "run-a")["body"]["confirmed"],
                         "scanned facts still wait for the owner")
        question = self.intake.next_question("client-a", "run-a")
        self.assertEqual(("logo", "unconfirmed"), (question["name"], question["why"]))
        self.assertIn("We read logo as https://www.example.com/assets/logo.svg", question["question"])
        self.intake.confirm("client-a", "run-a", "logo")
        self.assertTrue(named(self.intake.offer("client-a", "run-a")["body"]["facts"], "logo")[0]["state"] == "confirmed")

    def test_a_page_without_a_logo_or_colour_says_not_found_and_asks(self):
        result = self.scan(NOBRAND, True)
        facts = result["details"]["facts"]
        for name in ("logo", "brand_colour", "product_or_offer"):
            fact = named(facts, name)[0]
            self.assertEqual(("not found", "not_found", NOBRAND), (fact["value"], fact["state"], fact["source"]), name)
        self.assertNotIn("#", json.dumps(named(facts, "brand_colour")))
        body = self.intake.offer("client-a", "run-a")["body"]
        self.assertIsNone(body["terms"])
        self.assertIsNone(body["primary_action"])
        self.assertIsNone(body["quality_outcome"])

        for name, value in CORE_ANSWERS:
            self.intake.answer("client-a", "run-a", name, value)
        question = self.intake.next_question("client-a", "run-a")
        self.assertEqual(("logo", "not_found"), (question["name"], question["why"]))
        self.assertIn("could not find logo at " + NOBRAND, question["question"])
        with self.assertRaises(Refusal):
            self.intake.confirm("client-a", "run-a", "logo")
        self.intake.answer("client-a", "run-a", "logo", "none")
        remaining = {f["name"] for f in self.intake.missing_sources("client-a", "run-a")}
        self.assertNotIn("logo", remaining)
        self.assertIn("brand_colour", remaining)

    def test_a_failed_or_refused_fetch_is_reported_and_never_filled_in(self):
        missing = self.scan(GONE, True)
        self.assertEqual("done", missing["state"])
        self.assertEqual([], missing["details"]["facts"])
        self.assertEqual([], missing["details"]["section_order"])
        self.assertIsNotNone(missing["details"]["refused"])
        self.assertIn("answered 404", missing["details"]["refused"])
        self.assertIsNone(self.intake.offer("client-a", "run-a"))

        self.sites.routes[CLASS] = website.FetchFailed("connection refused")
        failed = self.scan(CLASS, True)
        self.assertIn("could not be reached", failed["details"]["refused"])
        self.assertEqual([], failed["details"]["facts"])
        self.assertIsNone(self.intake.offer("client-a", "run-a"))

        self.sites.routes[CLASS] = fixture("class.html")
        self.sites.robots["www.example.com"] = "User-agent: *\nDisallow: /\n"
        refused = self.scan(CLASS, True)
        self.assertIn("robots file does not allow", refused["details"]["refused"])
        self.assertEqual([], refused["details"]["facts"])
        self.assertIsNone(self.intake.offer("client-a", "run-a"))

    def test_a_reference_page_keeps_only_the_order_and_kind_of_its_sections(self):
        result = self.scan(REFERENCE, False)
        self.assertEqual("done", result["state"])
        self.assertEqual([], result["details"]["facts"])
        self.assertEqual(["hero", "benefits", "story", "offer", "proof", "faq", "form", "footer"],
                         result["details"]["section_order"])
        text = json.dumps(result["details"]).lower()
        for other_company in ("their", "aa0000", "other.example.net", "logo.png", "$997"):
            self.assertNotIn(other_company, text)
        self.assertIsNone(self.intake.offer("client-a", "run-a"), "nothing of another company is kept")

    def test_the_site_scan_keeps_the_home_page_and_a_small_fixed_number_of_its_links(self):
        result = self.intake.scan_site("client-a", "run-a", HOME)
        self.assertEqual([HOME, CLASS, ABOUT, PRICING], [p["address"] for p in result["pages"]])
        record = self.intake.offer("client-a", "run-a")
        self.assertTrue(record["body"]["facts"])
        self.assertTrue(all(f["state"] == "unconfirmed" for f in record["body"]["facts"]))
        self.assertEqual("https://www.example.com/assets/logo.svg", named(record["body"]["facts"], "logo")[0]["value"])

    def test_bad_scan_inputs_are_refused_before_anything_is_fetched(self):
        with self.assertRaises(records.ContractError):
            self.intake.handle(command("offer.scan_page", inputs={"address": "http://www.example.com/class", "own_site": True}))
        with self.assertRaises(Refusal):
            self.intake.scan_site("client-a", "run-a", "http://www.example.com/")
        self.assertEqual([], self.sites.calls)


class TestNoInventedRow(IntakeCase, unittest.TestCase):
    """F06-A2: no invented testimonials, terms, urgency, claims or protected-trait targeting."""

    def test_nothing_is_filled_in_for_the_owner(self):
        self.intake.scan_page("client-a", "run-a", HOME, True)
        body = self.intake.offer("client-a", "run-a")["body"]
        self.assertIsNone(body["terms"])
        self.assertIsNone(body["primary_action"])
        self.assertIsNone(body["quality_outcome"])
        names = {f["name"] for f in body["facts"]}
        self.assertEqual({"logo", "brand_colour", "tone_of_writing", "product_or_offer"}, names)
        self.assertEqual(["Evening class"], [f["value"] for f in named(body["facts"], "product_or_offer")])
        text = json.dumps(body)
        for not_a_fact in ("Seats are limited", "Register today", "testimonial", "guarantee"):
            self.assertNotIn(not_a_fact, text)

        for said, terms in (("None.", None), ("None yet", None), ("No refunds.", "No refunds."), ("none", None)):
            self.intake.answer("client-a", "run-a", "terms", said)
            self.assertEqual(terms, self.intake.offer("client-a", "run-a")["body"]["terms"], said)
        self.assertIsNone(self.intake.offer("client-a", "run-a")["body"]["terms"], "the owner said there are none")
        self.intake.answer("client-a", "run-a", "terms", "Free class. No purchase needed.")
        self.assertEqual("Free class. No purchase needed.", self.intake.offer("client-a", "run-a")["body"]["terms"])

    def test_a_protected_trait_is_never_a_fact_or_a_targeting_rule(self):
        self.intake.answer("client-a", "run-a", "offer_name", "Evening class")
        before = self.intake.offer("client-a", "run-a")["body"]["facts"]
        for name in ("target_age", "protected_age_group", "exclude_by_race", "targeting_gender"):
            with self.assertRaises(Refusal, msg=name):
                self.intake.answer("client-a", "run-a", name, "women aged 25 to 54")
        with self.assertRaises(Refusal):
            self.intake.answer("client-a", "run-a", "target_audience", "women over 50")
        self.assertEqual(before, self.intake.offer("client-a", "run-a")["body"]["facts"])
        self.intake.answer("client-a", "run-a", "audience_profile", "First-time authors with notes")
        self.assertEqual("First-time authors with notes",
                         named(self.intake.offer("client-a", "run-a")["body"]["facts"], "audience_profile")[0]["value"])

    def test_a_confirmed_claim_must_name_the_owner_or_the_page_it_came_from(self):
        with self.assertRaises(Refusal):
            rules.check_fact(rules.make_fact("testimonial", "Best class ever!", "assumed", "confirmed"))
        with self.assertRaises(Refusal):
            rules.check_fact(rules.make_fact("guarantee", "Money back guaranteed.", "not found", "confirmed"))
        with self.assertRaises(Refusal):
            rules.check_fact(rules.make_fact("logo", "https://www.example.com/a.svg", "unknown", "confirmed"))
        rules.check_fact(rules.make_fact("testimonial", "Best class ever!", rules.OWNER_SOURCE, "confirmed"))
        rules.check_fact(rules.make_fact("testimonial", "Best class ever!", HOME, "confirmed"))
        rules.check_fact(rules.make_fact("urgency", "Only 3 spots left", HOME, "unconfirmed"))
        with self.assertRaises(records.ContractError):
            rules.make_fact("logo", "", HOME, "unconfirmed")
        with self.assertRaises(Refusal):
            self.intake.answer("client-a", "run-a", "testimonial", "   ")

    def test_a_regulated_offer_is_marked_and_the_owner_can_correct_it(self):
        self.intake.answer("client-a", "run-a", "offer_name", "Oak Street open house")
        self.intake.answer("client-a", "run-a", "offer_description", "A tour of a new real estate listing.")
        self.assertEqual("housing", self.intake.offer("client-a", "run-a")["body"]["restricted_category"])
        self.intake.answer("client-a", "run-a", "restricted_category", "none")
        self.assertIsNone(self.intake.offer("client-a", "run-a")["body"]["restricted_category"])
        self.intake.override("client-a", "run-a", "restricted_category", "employment")
        self.assertEqual("employment", self.intake.offer("client-a", "run-a")["body"]["restricted_category"])

    def test_a_pages_urgency_and_claims_are_not_taken_as_facts(self):
        result = self.intake.scan_page("client-a", "run-a", REFERENCE, True)
        facts = result["facts"]
        self.assertTrue(all(f["state"] == "unconfirmed" and f["source"] == REFERENCE for f in facts))
        self.assertFalse({"testimonial", "guarantee", "urgency", "deadline"} & {f["name"] for f in facts})
        text = json.dumps(facts)
        for page_claim in ("Only 3 spots left", "guaranteed", "$997", "changed my life"):
            self.assertNotIn(page_claim, text)


class TestMissingSourcesRow(IntakeCase, unittest.TestCase):
    """F06-A3: missing sources surface clearly."""

    def test_read_profile_reports_the_missing_bio_and_interview(self):
        result = records.check("result", self.intake.handle(command("offer.read_profile")))
        self.assertEqual("done", result["state"])
        facts = result["details"]["facts"]
        self.assertEqual(["product_bio", "workforce_interview"], [f["name"] for f in facts])
        by = {f["name"]: f for f in facts}
        self.assertEqual(("55-product-bio", "not_found", "not found"),
                         (by["product_bio"]["source"], by["product_bio"]["state"], by["product_bio"]["value"]))
        self.assertEqual(("workforce-interview", "not_found", "not found"),
                         (by["workforce_interview"]["source"], by["workforce_interview"]["state"], by["workforce_interview"]["value"]))
        self.assertIsNone(self.intake.offer("client-a", "run-a"), "nothing is stored when nothing was found")

    def test_missing_facts_surface_with_the_place_they_were_looked_for(self):
        self.intake.scan_page("client-a", "run-a", NOBRAND, True)
        for name, value in CORE_ANSWERS:
            self.intake.answer("client-a", "run-a", name, value)
        missing = self.intake.missing_sources("client-a", "run-a")
        self.assertEqual({"logo", "brand_colour", "product_or_offer"}, {f["name"] for f in missing})
        self.assertTrue(all(f["state"] == "not_found" and f["source"] == NOBRAND for f in missing))
        self.intake.answer("client-a", "run-a", "logo", "none")
        self.assertNotIn("logo", {f["name"] for f in self.intake.missing_sources("client-a", "run-a")})

    def test_the_existing_bio_and_interview_are_read_before_anything_is_asked(self):
        self.profile_files()
        facts = self.intake.read_profile("client-a", "run-a")
        by = {f["name"]: f for f in facts}
        self.assertEqual(("Evening class", "55-product-bio"), (by["offer_name"]["value"], by["offer_name"]["source"]))
        self.assertEqual(("Example Company", "workforce-interview"), (by["business_name"]["value"], by["business_name"]["source"]))
        self.assertEqual(("Warm and direct", "workforce-interview"), (by["tone_of_writing"]["value"], by["tone_of_writing"]["source"]))
        self.assertEqual(("#112233", "workforce-interview"), (by["brand_colour"]["value"], by["brand_colour"]["source"]))
        self.assertEqual("https://www.example.com/assets/logo.svg", by["logo"]["value"])
        self.assertEqual("First-time authors with notes but no outline", by["audience_profile"]["value"])
        self.assertTrue(all(f["state"] == "confirmed" for f in facts))
        self.assertEqual([], self.intake.missing_sources("client-a", "run-a"))
        self.assertEqual("Evening class", self.intake.offer("client-a", "run-a")["body"]["name"])
        question = self.intake.next_question("client-a", "run-a")
        self.assertEqual("primary_action", question["name"], "what the profile already answered is not asked again")
        revision = self.intake.offer("client-a", "run-a")["revision"]
        self.intake.read_profile("client-a", "run-a")
        self.assertEqual(revision, self.intake.offer("client-a", "run-a")["revision"], "reading twice changes nothing")

    def test_only_the_source_that_is_missing_is_reported_and_it_is_never_a_question(self):
        self.host.keep_file("client-a", "run-a", intake_module.BIO_PATH, fixture("product-bio.json").encode("utf-8"))
        facts = self.intake.read_profile("client-a", "run-a")
        by = {f["name"]: f for f in facts}
        self.assertEqual("55-product-bio", by["offer_name"]["source"])
        self.assertEqual("not_found", by["workforce_interview"]["state"])
        self.assertEqual("55-product-bio", by["offer_description"]["source"])
        for name, value in CORE_ANSWERS:
            self.intake.answer("client-a", "run-a", name, value)
        self.assertIsNone(self.intake.next_question("client-a", "run-a"),
                          "a missing profile source is surfaced, never asked as an offer question")
        self.assertEqual(["workforce_interview"], [f["name"] for f in self.intake.missing_sources("client-a", "run-a")])

    def test_the_profile_beats_the_website_and_the_owner_beats_the_profile(self):
        self.profile_files()
        self.intake.read_profile("client-a", "run-a")
        self.intake.scan_page("client-a", "run-a", HOME, True)
        facts = self.intake.offer("client-a", "run-a")["body"]["facts"]
        self.assertEqual("workforce-interview", named(facts, "brand_colour")[0]["source"])
        self.assertEqual("confirmed", named(facts, "brand_colour")[0]["state"])
        self.intake.answer("client-a", "run-a", "brand_colour", "#0a0b0c")
        facts = self.intake.offer("client-a", "run-a")["body"]["facts"]
        self.assertEqual(("#0a0b0c", "owner answer"),
                         (named(facts, "brand_colour")[0]["value"], named(facts, "brand_colour")[0]["source"]))


class TestDateCorrectionRow(IntakeCase, unittest.TestCase):
    """F06-A1: a date correction is followed to every dependent reference."""

    def test_a_date_correction_is_followed_to_every_dependent_reference(self):
        c, r = "client-a", "run-a"
        for name, value in (("offer_name", "Evening class"), ("primary_action", "Register"), ("quality_outcome", "Attended"),
                            ("terms", "Doors open January 10, 2027 and the recording is yours."),
                            ("start_date", "2027-01-10"),
                            ("early_price_note", "Sign up by 01/10/2027 for the early price."),
                            ("first_session", "First session: 10 January 2027 at 7pm.")):
            self.intake.answer(c, r, name, value)
        self.intake.scan_page(c, r, DATED, True)
        before = self.intake.offer(c, r)
        scanned = named(before["body"]["facts"], "product_or_offer")[0]
        self.assertEqual(("Evening class - January 10, 2027", "unconfirmed"), (scanned["value"], scanned["state"]))

        after = self.intake.correct_date(c, r, "2027-01-17")
        self.assertEqual(before["revision"] + 1, after["revision"])
        body, facts = after["body"], after["body"]["facts"]
        self.assertEqual(("2027-01-17", "confirmed"), (named(facts, "start_date")[0]["value"], named(facts, "start_date")[0]["state"]))
        self.assertEqual("Doors open January 17, 2027 and the recording is yours.", body["terms"])
        self.assertEqual("Sign up by 01/17/2027 for the early price.", named(facts, "early_price_note")[0]["value"])
        self.assertEqual("First session: 17 January 2027 at 7pm.", named(facts, "first_session")[0]["value"])
        note = named(facts, "product_or_offer")[0]
        self.assertEqual("Evening class - January 17, 2027", note["value"])
        self.assertEqual("old", note["state"], "a page still saying the old date is marked old for rechecking")
        text = json.dumps(body)
        for gone in ("2027-01-10", "January 10, 2027", "01/10/2027", "10 January 2027"):
            self.assertNotIn(gone, text, gone)
        self.assertEqual(after["revision"], self.store.get(c, "campaign", r)["offer_revision"])
        first = self.store.get(c, "offer", "run-a:offer", revision=before["revision"])
        self.assertEqual("2027-01-10", named(first["body"]["facts"], "start_date")[0]["value"])
        self.assertIn("January 10, 2027", first["body"]["terms"])

    def test_a_date_must_be_real_and_something_must_mention_the_old_one(self):
        c, r = "client-a", "run-a"
        with self.assertRaises(Refusal):
            self.intake.correct_date(c, r, "2027-01-17")
        self.intake.answer(c, r, "offer_name", "Evening class")
        with self.assertRaises(Refusal):
            self.intake.correct_date(c, r, "2027-01-17")
        with self.assertRaises(Refusal):
            self.intake.correct_date(c, r, "2027-01-17", old_date="2027-01-10")
        self.intake.answer(c, r, "start_date", "2027-01-10")
        for bad in ("2027-1-1", "2027-02-30", "next Friday", "01/17/2027"):
            with self.assertRaises(Refusal, msg=bad):
                self.intake.correct_date(c, r, bad)
        same = self.intake.correct_date(c, r, "2027-01-10")
        self.assertEqual(self.intake.offer(c, r)["revision"], same["revision"])

    def test_an_explicit_old_date_is_followed_without_a_start_date_fact(self):
        self.intake.answer("client-a", "run-a", "offer_name", "Evening class")
        self.intake.answer("client-a", "run-a", "terms", "The class runs 2027-02-01 at 7pm.")
        after = self.intake.correct_date("client-a", "run-a", "2027-02-08", old_date="2027-02-01")
        self.assertEqual("The class runs 2027-02-08 at 7pm.", after["body"]["terms"])
        self.assertEqual([], named(after["body"]["facts"], "start_date"))


if __name__ == "__main__":
    unittest.main()
