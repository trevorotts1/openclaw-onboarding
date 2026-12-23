"""F27-A2 and F27-A3: one registration and one fulfilment, whatever import path; no website view from a native form."""
import unittest

from ufa.core.contracts import interfaces, records, stand_ins
from ufa.journeys.forms import intake, marks, restrictions

NATIVE = (
    {"location_id": "location-a", "channel": "meta_lead", "page_key": "solo", "version": "A",
     "form_id": "meta-form-a", "page_id": "meta-page-1"},
    {"location_id": "location-a", "channel": "meta_lead", "page_key": "solo", "version": "B",
     "form_id": "meta-form-b", "page_id": "meta-page-1"},
    {"location_id": "location-a", "channel": "tiktok_lead", "page_key": "solo", "version": "A",
     "form_id": "tiktok-form-a"},
    {"location_id": "location-a", "channel": "tiktok_lead", "page_key": "solo", "version": "B",
     "form_id": "tiktok-form-b"},
)


def form_copy(version):
    return records.new(
        "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a", run_id="run-a",
        kind=restrictions.FORM_COPY, record_id=f"run-a:solo:{version}", revision=1,
        body={"form_id": f"form-solo-{version.lower()}", "page_key": "solo", "version": version,
              "version_tag": marks.version_tag("solo", version)})


def web(**changes):
    return {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a",
            "channel": "web_form", "page_key": "solo", "version": "A", "form_id": "form-solo-a",
            "source_record_id": "submission-1", "contact_id": "contact-1", "visit_ref": "visit-1",
            "audience_tag": "solo", "state": "completed", "environment": "live",
            "occurred_at": "2026-12-22T14:30:00Z", **changes}


def meta(**changes):
    return {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a",
            "channel": "meta_lead", "page_key": "solo", "version": "A", "form_id": "meta-form-a",
            "page_id": "meta-page-1", "source_record_id": "leadgen-1", "contact_id": "contact-1", "visit_ref": None,
            "audience_tag": "solo", "state": "completed", "environment": "live",
            "occurred_at": "2026-12-22T14:31:00Z", **changes}


def tiktok(**changes):
    return {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a",
            "channel": "tiktok_lead", "page_key": "solo", "version": "A", "form_id": "tiktok-form-a",
            "source_record_id": "lead-1", "contact_id": "contact-1", "visit_ref": None, "audience_tag": "solo",
            "state": "completed", "environment": "live", "occurred_at": "2026-12-22T14:32:00Z", **changes}


class TestIntake(unittest.TestCase):
    def setUp(self):
        self.now = stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(now=self.now)
        for version in ("A", "B"):
            self.store.put(restrictions.FORM_COPY, form_copy(version))
        self.rows = restrictions.entries(self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a"), NATIVE)

    def accept(self, submission):
        return intake.accept(self.store, submission, entries=self.rows, now=self.now)

    def records_of(self, kind):
        return self.store.find("client-a", kind, run_id="run-a")

    def test_a_completed_web_submission_writes_one_registration_and_one_eligible_fulfilment(self):
        outcome = self.accept(web())
        self.assertEqual({"state": "registered", "contact_id": "contact-1", "created_contact": False,
                          "website_view": None},
                         {key: outcome[key] for key in ("state", "contact_id", "created_contact", "website_view")})
        registrations, fulfilments = self.records_of(intake.REGISTRATION), self.records_of(intake.FULFILMENT)
        self.assertEqual((1, 1), (len(registrations), len(fulfilments)))
        body = registrations[0]["body"]
        self.assertEqual(("registered", "contact-1", "solo", "A", "ufa-solo-a", "web_form", "form-solo-a", "visit-1"),
                         tuple(body[key] for key in ("state", "contact_id", "page_key", "version", "version_tag",
                                                     "channel", "form_id", "visit_ref")))
        self.assertEqual(["submission-1"], [record["body"]["source_record_id"] for record in self.records_of(intake.SUBMISSION)])
        self.assertEqual({"state": "eligible", "registration_id": outcome["registration_id"], "contact_id": "contact-1"},
                         fulfilments[0]["body"])
        self.assertTrue(intake.claim_fulfilment(self.store, "client-a", outcome["registration_id"]))
        self.assertFalse(intake.claim_fulfilment(self.store, "client-a", outcome["registration_id"]), "never two sends")

    def test_the_same_submission_arriving_twice_answers_once(self):
        first, again = self.accept(web()), self.accept(web())
        self.assertEqual(first, again)
        self.assertEqual((1, 1, 1), (len(self.records_of(intake.REGISTRATION)), len(self.records_of(intake.FULFILMENT)),
                                     len(self.records_of(intake.SUBMISSION))))

    def test_the_two_import_paths_make_one_contact_one_registration_and_one_send(self):
        for first, second in ((web(), meta()), (meta(), web())):
            with self.subTest(order=(first["channel"], second["channel"])):
                self.setUp()
                one, two = self.accept(first), self.accept(second)
                self.assertEqual(("registered", "duplicate"), (one["state"], two["state"]))
                self.assertEqual((one["registration_id"], "contact-1", False),
                                 (two["registration_id"], two["contact_id"], two["created_contact"]))
                self.assertEqual(1, len(self.records_of(intake.REGISTRATION)))
                self.assertEqual(1, len(self.records_of(intake.FULFILMENT)))
                self.assertEqual(2, len(self.records_of(intake.SUBMISSION)), "each real source event is kept")
                self.assertTrue(intake.claim_fulfilment(self.store, "client-a", one["registration_id"]))
                self.assertFalse(intake.claim_fulfilment(self.store, "client-a", one["registration_id"]))
                self.assertEqual(one["registration_id"], self.accept(first)["registration_id"])
                self.assertEqual(1, len(self.records_of(intake.REGISTRATION)))

    def test_a_tiktok_lead_goes_through_the_same_intake(self):
        outcome = self.accept(tiktok())
        self.assertEqual("registered", outcome["state"])
        body = self.records_of(intake.REGISTRATION)[0]["body"]
        self.assertEqual(("tiktok_lead", "lead-1", "tiktok-form-a"), (body["channel"], body["source_record_id"], body["form_id"]))
        self.assertEqual("duplicate", self.accept(web())["state"], "the same contact by the web path is not registered again")

    def test_two_contacts_are_two_registrations_and_two_eligible_fulfilments(self):
        self.accept(web())
        self.assertEqual("registered", self.accept(web(source_record_id="submission-2", contact_id="contact-2"))["state"])
        self.assertEqual(2, len(self.records_of(intake.REGISTRATION)))
        self.assertEqual(2, len(self.records_of(intake.FULFILMENT)))

    def test_a_completed_submission_without_a_contact_is_refused_and_no_contact_is_invented(self):
        with self.assertRaises(intake.IntakeRefused):
            self.accept(web(contact_id=None))
        self.assertEqual(([], [], []), (self.records_of(intake.REGISTRATION), self.records_of(intake.FULFILMENT),
                                        self.records_of(intake.SUBMISSION)))
        self.assertEqual("registered", self.accept(web())["state"])
        self.assertFalse(self.accept(web(contact_id="contact-2", source_record_id="submission-2"))["created_contact"])

    def test_a_submission_from_an_unselected_form_or_location_is_refused_and_writes_nothing(self):
        for submission in (web(form_id="form-other"), web(location_id="location-b"),
                           meta(form_id="meta-form-a", page_id="another-page"), tiktok(form_id="form-solo-a")):
            with self.subTest(submission={key: submission[key] for key in ("channel", "form_id", "location_id")}):
                with self.assertRaises(intake.IntakeRefused):
                    self.accept(submission)
        self.assertEqual(([], [], []), (self.records_of(intake.REGISTRATION), self.records_of(intake.FULFILMENT),
                                        self.records_of(intake.SUBMISSION)))

    def test_a_test_send_is_rejected(self):
        with self.assertRaises(intake.IntakeRefused):
            self.accept(web(environment="test"))
        self.assertEqual([], self.records_of(intake.SUBMISSION))

    def test_a_missing_visit_reference_is_an_unknown_source_not_a_lost_registration(self):
        outcome = self.accept(web(visit_ref=None))
        self.assertEqual("registered", outcome["state"])
        body = self.records_of(intake.REGISTRATION)[0]["body"]
        self.assertEqual(("unknown", None), (body["source_precision"], body["visit_ref"]))

    def test_a_carried_visit_reference_is_not_trusted_until_the_hand_on_proof(self):
        self.accept(web())
        body = self.records_of(intake.REGISTRATION)[0]["body"]
        self.assertEqual(("visit-1", "unknown"), (body["visit_ref"], body["source_precision"]), "kept as given, not trusted")
        self.assertFalse(body["owner_proofs"]["chooser_hand_on_keeps_keys"])
        from ufa.journeys.forms import proofs
        proofs.prove(self.store, client_id="client-a", workspace_id="workspace-a", location_id="test-location-1",
                     run_id="run-a", approved_location_id="test-location-1",
                     proof_id=proofs.CHOOSER_HAND_ON_KEYS, evidence={"seen": "in Convert & Flow"}, now=self.now)
        self.accept(web(source_record_id="submission-2", contact_id="contact-2"))
        body = [record for record in self.records_of(intake.REGISTRATION) if record["body"]["contact_id"] == "contact-2"][0]["body"]
        self.assertEqual(("visit-1", "visit"), (body["visit_ref"], body["source_precision"]))

    def test_starts_and_abandonments_are_told_apart_and_write_no_registration(self):
        start = self.accept(web(state="started", source_record_id="partial-1", contact_id=None, visit_ref=None))
        self.assertEqual(("started", None, None), (start["state"], start["registration_id"], start["fulfilment_id"]))
        self.assertEqual(start, self.accept(web(state="started", source_record_id="partial-1", contact_id=None, visit_ref=None)))
        gone = self.accept(web(state="abandoned", source_record_id="partial-1", contact_id=None, visit_ref=None))
        self.assertEqual("abandoned", gone["state"])
        self.assertEqual([], self.records_of(intake.REGISTRATION))
        self.assertEqual([], self.records_of(intake.FULFILMENT))
        self.assertEqual({"started", "abandoned"}, {record["body"]["state"] for record in self.records_of(intake.SUBMISSION)})
        self.assertEqual("registered", self.accept(web(source_record_id="submission-1"))["state"])
        self.assertEqual(1, len(self.records_of(intake.REGISTRATION)))

    def test_a_native_form_generates_no_website_view(self):
        for submission in (meta(), tiktok()):
            with self.subTest(channel=submission["channel"]):
                self.setUp()
                outcome = self.accept(submission)
                self.assertEqual(("registered", False), (outcome["state"], outcome["website_view"]))
                self.assertIs(False, self.records_of(intake.REGISTRATION)[0]["body"]["website_view"])
                self.assertIs(False, self.records_of(intake.SUBMISSION)[0]["body"]["outcome"]["website_view"])
                for kind in ("website_view", "page_view", "exposure"):
                    self.assertEqual([], self.store.find("client-a", kind, run_id="run-a"))
        self.setUp()
        with self.assertRaises(intake.IntakeRefused):
            self.accept(meta(website_view=True))
        self.assertEqual([], self.records_of(intake.SUBMISSION))
        self.assertIsNone(self.accept(web())["website_view"], "a web form is submitted on a page; no view is invented here either")

    def test_a_native_lead_needs_its_real_source_id_and_its_page(self):
        with self.assertRaises(intake.IntakeRefused):
            self.accept(meta(source_record_id=""))
        with self.assertRaises(intake.IntakeRefused):
            self.accept({key: value for key, value in meta().items() if key != "page_id"})
        with self.assertRaises(intake.IntakeRefused):
            self.accept(meta(page_id="another-page"))
        self.assertEqual(([], []), (self.records_of(intake.REGISTRATION), self.records_of(intake.SUBMISSION)))

    def test_one_client_never_touches_another_clients_registration(self):
        self.accept(web())
        self.assertEqual("registered", self.accept(web(client_id="client-b"))["state"])
        self.assertEqual(1, len(self.records_of(intake.REGISTRATION)))
        self.assertEqual(1, len(self.store.find("client-b", intake.REGISTRATION, run_id="run-a")))
        with self.assertRaises(interfaces.NoClient):
            self.accept(web(client_id=""))
        with self.assertRaises(interfaces.NoClient):
            self.accept(web(client_id="   "))

    def test_an_unknown_registration_cannot_be_claimed(self):
        with self.assertRaises(intake.IntakeRefused):
            intake.claim_fulfilment(self.store, "client-a", "reg-made-up")

    def test_an_entry_found_unrestricted_cannot_take_a_submission(self):
        rows = restrictions.inspect(self.rows)["rows"]
        for row in rows:
            if row["form_id"] == "form-solo-a":
                row["restricted"] = False
        with self.assertRaises(intake.IntakeRefused):
            intake.accept(self.store, web(), entries=rows, now=self.now)
        self.assertEqual([], self.records_of(intake.REGISTRATION))


if __name__ == "__main__":
    unittest.main()
