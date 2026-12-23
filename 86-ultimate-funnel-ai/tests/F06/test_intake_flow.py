"""F06 flow: one question at a time, versioned edits, confirm and override, the actions, and client scope."""
import json
import unittest

from support import CLASS, CORE_ANSWERS, HOME, NOBRAND, REFERENCE, IntakeCase, answer_core, command, fixture
from ufa.campaign.intake import intake as intake_module, rules
from ufa.core.contracts import contract_tests, records
from ufa.core.contracts.interfaces import NoClient, Refusal


def named(facts, name):
    return [f for f in facts if f["name"] == name]


class TestQuestionsAndRevisions(IntakeCase, unittest.TestCase):
    def test_questions_come_one_at_a_time_until_the_offer_is_complete(self):
        c, r = "client-a", "run-a"
        asked = []
        while True:
            question = self.intake.next_question(c, r)
            if question is None:
                break
            asked.append(question["name"])
            self.intake.answer(c, r, question["name"], dict(CORE_ANSWERS)[question["name"]])
        self.assertEqual(["offer_name", "primary_action", "quality_outcome", "terms", "start_date"], asked)
        body = self.intake.offer(c, r)["body"]
        self.assertTrue(body["confirmed"])
        self.assertEqual(("Evening class", "Register", "Attended", None),
                         (body["name"], body["primary_action"], body["quality_outcome"], body["terms"]))
        self.assertEqual("2027-01-10", named(body["facts"], "start_date")[0]["value"])
        self.assertIsNone(self.intake.next_question(c, r))

    def test_the_offer_name_question_suggests_what_the_site_said(self):
        self.intake.scan_page("client-a", "run-a", HOME, True)
        question = self.intake.next_question("client-a", "run-a")
        self.assertEqual("offer_name", question["name"])
        self.assertIn("We saw on the site: Evening class.", question["question"])

    def test_every_edit_is_a_new_revision_and_the_older_ones_stay(self):
        c, r = "client-a", "run-a"
        first = self.intake.answer(c, r, "offer_name", "Evening class")
        self.assertEqual(1, first["revision"])
        self.assertEqual(1, self.store.get(c, "campaign", r)["offer_revision"])
        second = self.intake.answer(c, r, "primary_action", "Register")
        self.assertEqual(2, second["revision"])
        campaign = self.store.get(c, "campaign", r)
        self.assertEqual((2, 2), (campaign["offer_revision"], campaign["revision"]))
        again = self.intake.answer(c, r, "primary_action", "Register")
        self.assertEqual(second, again, "the same answer twice makes no new revision")
        third = self.intake.override(c, r, "primary_action", "Book a call")
        self.assertEqual(3, third["revision"])
        self.assertEqual(3, self.store.get(c, "campaign", r)["offer_revision"])
        self.assertEqual("Evening class", self.store.get(c, "offer", "run-a:offer", revision=1)["body"]["name"])
        self.assertEqual("Register", self.store.get(c, "offer", "run-a:offer", revision=2)["body"]["primary_action"])
        self.assertEqual("Book a call", self.intake.offer(c, r)["body"]["primary_action"])

    def test_the_offer_interface_returns_the_checked_stored_record_or_none(self):
        c, r = "client-a", "run-a"
        self.assertIsNone(self.intake.offer(c, r))
        self.intake.answer(c, r, "offer_name", "Evening class")
        record = self.intake.offer(c, r)
        self.assertEqual(("offer", "run-a:offer", "run-a", "client-a", 1),
                         (record["kind"], record["record_id"], record["run_id"], record["client_id"], record["revision"]))
        records.check("stored_record", record)
        records.check_shape("offer", record["body"])
        self.assertIsNone(self.intake.offer("client-b", r))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                self.intake.offer(blank, r)
            with self.assertRaises(NoClient):
                self.intake.missing_sources(blank, r)
            with self.assertRaises(NoClient):
                self.intake.read_profile(blank, r)
            with self.assertRaises(NoClient):
                self.intake.correct_date(blank, r, "2027-01-17")

    def test_confirm_and_override_settle_the_scanned_facts(self):
        c, r = "client-a", "run-a"
        self.intake.scan_page(c, r, HOME, True)
        answer_core(self.intake)
        self.assertFalse(self.intake.offer(c, r)["body"]["confirmed"])
        self.assertEqual(2, len(named(self.intake.offer(c, r)["body"]["facts"], "brand_colour")))

        logo = self.intake.confirm(c, r, "logo")
        logo = named(logo["body"]["facts"], "logo")[0]
        self.assertEqual(("confirmed", HOME), (logo["state"], logo["source"]))
        settled = self.intake.offer(c, r)["revision"]
        self.assertEqual(settled, self.intake.confirm(c, r, "logo")["revision"], "confirming again changes nothing")
        one = self.intake.confirm(c, r, "brand_colour", "#000000")
        colours = named(one["body"]["facts"], "brand_colour")
        self.assertEqual([("#000000", "confirmed", rules.OWNER_SOURCE)],
                         [(f["value"], f["state"], f["source"]) for f in colours])
        over = self.intake.override(c, r, "brand_colour", "#abcdef")
        colours = named(over["body"]["facts"], "brand_colour")
        self.assertEqual([("#abcdef", "client override")], [(f["value"], f["source"]) for f in colours])
        self.intake.confirm(c, r, "tone_of_writing")
        self.intake.confirm(c, r, "product_or_offer")
        self.assertIsNone(self.intake.next_question(c, r))
        self.assertTrue(self.intake.offer(c, r)["body"]["confirmed"])
        with self.assertRaises(Refusal):
            self.intake.confirm(c, r, "no_such_fact")

    def test_answer_refuses_a_blank_value_a_bad_name_and_no_client(self):
        c, r = "client-a", "run-a"
        for name, value in (("Bad Name!", "x"), ("offer_name", "   "), ("offer_name", None)):
            with self.assertRaises(Refusal, msg=str((name, value))):
                self.intake.answer(c, r, name, value)
        with self.assertRaises(NoClient):
            self.intake.answer("", r, "offer_name", "x")
        with self.assertRaises(NoClient):
            self.intake.next_question("", r)
        self.assertIsNone(self.intake.offer(c, r))

    def test_two_clients_never_meet(self):
        self.store.put("campaign", contract_tests.example("campaign", client_id="client-b", revision=1, offer_revision=1))
        self.intake.answer("client-a", "run-a", "offer_name", "Evening class")
        self.assertIsNone(self.intake.offer("client-b", "run-a"))
        self.intake.answer("client-b", "run-a", "offer_name", "Morning workshop")
        self.assertEqual("Evening class", self.intake.offer("client-a", "run-a")["body"]["name"])
        self.assertEqual("Morning workshop", self.intake.offer("client-b", "run-a")["body"]["name"])
        self.assertIsNone(self.store.get("client-a", "offer", "run-a:offer", revision=2))


class TestActions(IntakeCase, unittest.TestCase):
    def test_read_profile_returns_a_checked_result_and_names_the_offer_it_read(self):
        self.profile_files()
        result = records.check("result", self.intake.handle(command("offer.read_profile")))
        self.assertEqual("done", result["state"])
        self.assertEqual("offer.read_profile", result["action"])
        self.assertTrue(result["details"]["facts"])
        self.assertEqual([{"kind": "offer", "id": "run-a", "revision": 1}], result["object_refs"])
        self.assertEqual(1, result["observed_version"])
        self.assertEqual("Evening class", self.intake.offer("client-a", "run-a")["body"]["name"])

    def test_scan_page_returns_a_checked_result_and_keeps_the_facts(self):
        result = records.check("result", self.intake.handle(command("offer.scan_page", inputs={"address": CLASS, "own_site": True})))
        self.assertEqual("done", result["state"])
        self.assertEqual(1, result["observed_version"])
        self.assertIsNone(result["details"]["refused"])
        self.assertTrue(result["details"]["facts"])
        self.assertIn("offer", result["details"]["section_order"])
        self.assertEqual(1, self.intake.offer("client-a", "run-a")["revision"])

    def test_scanning_the_same_page_twice_makes_no_new_revision(self):
        asked = command("offer.scan_page", inputs={"address": CLASS, "own_site": True})
        first = self.intake.handle(asked)
        second = self.intake.handle(asked)
        self.assertEqual(first["observed_version"], second["observed_version"])
        self.assertEqual(1, self.intake.offer("client-a", "run-a")["revision"])

    def test_scanning_a_reference_page_stores_nothing(self):
        result = records.check("result", self.intake.handle(command("offer.scan_page", inputs={"address": REFERENCE, "own_site": False})))
        self.assertEqual("done", result["state"])
        self.assertEqual([], result["details"]["facts"])
        self.assertTrue(result["details"]["section_order"])
        self.assertIsNone(self.intake.offer("client-a", "run-a"))
        self.assertEqual([], result["object_refs"])

    def test_a_secret_in_a_profile_answer_stops_the_read_and_is_never_echoed(self):
        token = "abcdef" + "".join(str(n % 10) for n in range(10))
        secret = "Bear" + "er " + token  # built here so no credential-shaped text sits in the test file
        self.host.keep_file("client-a", "run-a", intake_module.INTERVIEW_PATH,
                            ("**QID:** brand_logo\n**Q:** logo?\n**A:** " + secret + "\n---\n").encode("utf-8"))
        result = records.check("result", self.intake.handle(command("offer.read_profile")))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertNotIn(token, json.dumps(result))
        self.assertIsNone(self.intake.offer("client-a", "run-a"), "nothing was written")

    def test_the_failure_path_is_a_result_and_never_a_crash(self):
        module = intake_module.Intake(self.store, self.host, now=self.now, fetch=self.sites)
        result = module.handle(command("sample.wave", inputs={}))
        self.assertEqual(("refused", "unsupported"), (records.check("result", result)["state"], result["failure_code"]))


if __name__ == "__main__":
    unittest.main()
