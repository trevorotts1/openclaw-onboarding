"""F27-A4: W01 and W02 start on Tag Added from a hidden Tags field; each version carries its own mark;
the keys across the main address's hand-on and the version mark are listed owner proofs, not assumed."""
import copy
import json
import unittest

from ufa.core.contracts import interfaces, stand_ins
from ufa.journeys.forms import intake, marks, proofs, restrictions, workflows
from test_intake import NATIVE, form_copy, web


class TestWorkflows(unittest.TestCase):
    def test_w01_and_w02_load_and_start_on_tag_added_from_the_hidden_tags_field(self):
        self.assertEqual(("W01", "W02"), workflows.WORKFLOW_IDS)
        loaded = workflows.load_all()
        for workflow_id, definition in loaded.items():
            with self.subTest(workflow=workflow_id):
                self.assertEqual([], workflows.check(definition))
                self.assertEqual("Tag Added", definition["trigger"]["title"])
                self.assertEqual(("contact_tag", "tagsAdded"),
                                 (definition["trigger"]["type"], definition["trigger"]["field"]))
                self.assertEqual(("hidden_tags_field", marks.TAGS_FIELD),
                                 (definition["trigger"]["source"], definition["trigger"]["source_field"]))
                self.assertEqual(list(workflows.WORKFLOW_CHANNELS[workflow_id]), definition["channels"])
                self.assertTrue(definition["stops"])
        self.assertIn("Reject any other form and any test send.", loaded["W01"]["stops"][0])
        self.assertIn("Disable competing importers: only this import path runs.", loaded["W02"]["stops"][0])
        self.assertTrue(workflows.path("W01").exists() and workflows.path("W02").exists())

    def test_check_catches_a_definition_that_does_not_start_on_tag_added(self):
        definition = copy.deepcopy(workflows.load("W01"))
        for change, wanted in (({"trigger": {**definition["trigger"], "title": "Form Submitted"}}, "Tag Added"),
                               ({"trigger": {**definition["trigger"], "source": "form_submitted"}}, "hidden Tags"),
                               ({"channels": ["web_form", "meta_lead"]}, "channels"),
                               ({"steps": []}, "no steps")):
            bad = {**definition, **change}
            with self.subTest(wanted=wanted):
                self.assertTrue(any(wanted in problem for problem in workflows.check(bad)), workflows.check(bad))

    def test_each_version_of_a_page_has_its_own_mark(self):
        for definition in workflows.load_all().values():
            self.assertEqual("ufa-solo-a", workflows.tag_for(definition, "solo", "A"))
            self.assertEqual("ufa-solo-b", workflows.tag_for(definition, "solo", "B"))
            self.assertEqual(marks.version_tag("solo", "B"), workflows.tag_for(definition, "solo", "B"))
            self.assertNotEqual(workflows.tag_for(definition, "solo", "A"), workflows.tag_for(definition, "solo", "B"))
        fields_a, fields_b = marks.hidden_fields("solo", "A"), marks.hidden_fields("solo", "B")
        self.assertEqual(
            [("visit_ref", "visit_ref", None), ("aud", "aud", None), ("Tags", None, "ufa-solo-a")],
            [(field["key"], field["query_key"], field["preset"]) for field in fields_a])
        self.assertEqual("ufa-solo-a", fields_a[-1]["preset"])
        self.assertEqual("ufa-solo-b", fields_b[-1]["preset"])
        for definition in workflows.load_all().values():
            self.assertEqual(fields_a[-1]["preset"], workflows.tag_for(definition, "solo", "A"))
        with self.assertRaises(ValueError):
            workflows.tag_for(workflows.load("W01"), "solo", "C")

    def test_plan_entry_is_one_skill44_workflow_for_exactly_that_page_and_version(self):
        definition = workflows.load("W02")
        entry = workflows.plan_entry(definition, "solo", "B", webhook_url="https://hooks.example.com/ufa-intake")
        self.assertEqual("W02 Native lead: solo B", entry["name"])
        self.assertEqual("ufa-solo-b", entry["tag"])
        self.assertEqual({"tags": []}, entry["dependencies"])
        self.assertEqual(1, len(entry["templates"]))
        step = entry["templates"][0]
        self.assertEqual(("w02-hand-to-intake", "webhook", "Hand the lead to the shared intake"),
                         (step["id"], step["type"], step["name"]))
        self.assertEqual({"method": "POST", "url": "https://hooks.example.com/ufa-intake", "customData": [], "headers": []},
                         step["attributes"])
        self.assertNotIn("{intake_webhook}", json.dumps(entry))
        self.assertEqual("ufa-solo-a", workflows.plan_entry(definition, "solo", "A",
                                                           webhook_url="https://hooks.example.com/ufa-intake")["tag"])
        for bad in ("http://hooks.example.com/intake", "", None, "javascript:alert(1)"):
            with self.subTest(webhook_url=bad), self.assertRaises(ValueError):
                workflows.plan_entry(definition, "solo", "A", webhook_url=bad)


class TestOwnerProofs(unittest.TestCase):
    def setUp(self):
        self.now = stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(now=self.now)

    def prove(self, proof_id, **changes):
        arguments = {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "test-location-1",
                     "run_id": "run-a", "approved_location_id": "test-location-1", "proof_id": proof_id,
                     "evidence": {"contact": "contact-1", "seen": "in Convert & Flow"}, "now": self.now}
        return proofs.prove(self.store, **{**arguments, **changes})

    def test_the_two_owner_proofs_are_listed_unproven_on_the_approved_test_location(self):
        rows = proofs.listed()
        self.assertEqual({"chooser_hand_on_keeps_keys", "version_mark_arrives"}, {row["proof_id"] for row in rows})
        for row in rows:
            self.assertEqual(("unproven", "approved test location", None),
                             (row["state"], row["where"], row["evidence"]))
            self.assertTrue(row["what"])
        for proof_id in proofs.PROOF_IDS:
            self.assertFalse(proofs.trusted(self.store, "client-a", "run-a", proof_id), "never assumed")

    def test_a_proof_is_recorded_only_on_the_approved_test_location_and_with_evidence(self):
        with self.assertRaises(interfaces.Refusal):
            self.prove(proofs.VERSION_MARK_ARRIVES, location_id="another-location")
        with self.assertRaises(interfaces.Refusal):
            self.prove("some_other_proof")
        with self.assertRaises(interfaces.Refusal):
            self.prove(proofs.VERSION_MARK_ARRIVES, evidence=None)
        self.assertFalse(proofs.trusted(self.store, "client-a", "run-a", proofs.VERSION_MARK_ARRIVES))
        record = self.prove(proofs.VERSION_MARK_ARRIVES)
        self.assertEqual(("owner_proof", "run-a:version_mark_arrives", "proven", "test-location-1"),
                         (record["kind"], record["record_id"], record["body"]["state"], record["body"]["location_id"]))
        self.assertTrue(proofs.trusted(self.store, "client-a", "run-a", proofs.VERSION_MARK_ARRIVES))
        self.assertFalse(proofs.trusted(self.store, "client-a", "run-a", proofs.CHOOSER_HAND_ON_KEYS))
        self.assertFalse(proofs.trusted(self.store, "client-b", "run-a", proofs.VERSION_MARK_ARRIVES))
        self.assertFalse(proofs.trusted(self.store, "client-a", "run-b", proofs.VERSION_MARK_ARRIVES))

    def test_the_report_trusts_the_version_mark_only_after_its_proof(self):
        for version in ("A", "B"):
            self.store.put(restrictions.FORM_COPY, form_copy(version))
        rows = restrictions.entries(self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a"), NATIVE)
        intake.accept(self.store, web(version="A"), entries=rows, now=self.now)
        intake.accept(self.store, web(version="B", form_id="form-solo-b", source_record_id="submission-2",
                                      contact_id="contact-2"), entries=rows, now=self.now)
        report = intake.report_signups(self.store, "client-a", "run-a")
        self.assertEqual((None, "not_counted"), (report["by_version"], report["source"]))
        self.assertEqual({proofs.CHOOSER_HAND_ON_KEYS: False, proofs.VERSION_MARK_ARRIVES: False}, report["owner_proofs"])
        self.assertTrue(report["reason"])
        self.prove(proofs.VERSION_MARK_ARRIVES)
        report = intake.report_signups(self.store, "client-a", "run-a")
        self.assertEqual(({"A": 1, "B": 1}, "version_mark"), (report["by_version"], report["source"]))
        self.assertEqual({proofs.CHOOSER_HAND_ON_KEYS: False, proofs.VERSION_MARK_ARRIVES: True}, report["owner_proofs"])
        self.prove(proofs.CHOOSER_HAND_ON_KEYS)
        self.assertEqual({proofs.CHOOSER_HAND_ON_KEYS: True, proofs.VERSION_MARK_ARRIVES: True},
                         intake.report_signups(self.store, "client-a", "run-a")["owner_proofs"])


if __name__ == "__main__":
    unittest.main()
