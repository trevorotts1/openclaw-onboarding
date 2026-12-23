"""F30 workflows: W06 payment and refund, W07 recovery and suppression, W08 results and errors."""
import copy
import json
import unittest

from ufa.journeys.payments import common, workflows


class TestWorkflowDefinitions(unittest.TestCase):
    def test_w06_w07_w08_load_with_their_triggers_steps_and_stops(self):
        self.assertEqual(("W06", "W07", "W08"), workflows.WORKFLOW_IDS)
        loaded = workflows.load_all()
        for workflow_id, definition in loaded.items():
            with self.subTest(workflow=workflow_id):
                self.assertEqual([], workflows.check(definition))
                self.assertTrue(workflows.path(workflow_id).exists())
                self.assertEqual(workflows.WORKFLOW_ROUTES[workflow_id], definition["build_route"])
                self.assertEqual(list(workflows.WORKFLOW_CHANNELS[workflow_id]), definition["channels"])
        w06, w07, w08 = loaded["W06"], loaded["W07"], loaded["W08"]
        self.assertEqual(("payment_received", "Payment Received", True, True),
                         (w06["trigger"]["type"], w06["trigger"]["title"], w06["trigger"]["successful_only"],
                          w06["trigger"]["same_transaction_for_refunds"]))
        self.assertEqual("{payments_webhook}", w06["steps"][0]["attributes"]["url"])
        self.assertEqual(("contact_tag", "Tag Added", "tagsAdded", "ufa-payment-complete"),
                         (w07["trigger"]["type"], w07["trigger"]["title"], w07["trigger"]["field"],
                          w07["trigger"]["value"]))
        self.assertEqual([("add_contact_tag", "ufa-followup-stop")],
                         [(step["type"], step["attributes"]["tag"]) for step in w07["steps"]])
        self.assertEqual(("verified_result", "ufa-payments", True),
                         (w08["trigger"]["type"], w08["trigger"]["source"], w08["trigger"]["once_per_event_id"]))
        self.assertEqual("{results_webhook}", w08["steps"][0]["attributes"]["url"])
        self.assertEqual(w06["trigger"]["type"], "payment_received")
        self.assertIn("duplicate", " ".join(w06["stops"]).lower())
        self.assertIn("refund", " ".join(w06["stops"]).lower())
        self.assertIn("opt-out", " ".join(w07["stops"]).lower())
        self.assertIn("recovery", " ".join(w07["stops"]).lower())
        self.assertIn("verified", " ".join(w08["stops"]).lower())
        for definition in loaded.values():
            joined = " ".join(definition["stops"]).lower()
            self.assertIn("synthetic", joined)
            self.assertIn("loop", joined)
        self.assertNotEqual(workflows.WORKFLOW_PLACEHOLDERS["W06"], workflows.WORKFLOW_PLACEHOLDERS["W08"])

    def test_check_refuses_a_definition_that_loses_a_required_trigger_step_or_stop(self):
        w06, w07, w08 = (copy.deepcopy(workflows.load(wid)) for wid in workflows.WORKFLOW_IDS)
        cases = [
            ({**w06, "trigger": {**w06["trigger"], "title": "Form Submitted"}}, "Payment Received"),
            ({**w06, "trigger": {**w06["trigger"], "successful_only": False}}, "successful payments only"),
            ({**w06, "steps": [{**w06["steps"][0], "attributes": {"method": "POST", "url": "https://evil.example.com"}}]},
             "{payments_webhook}"),
            ({**w06, "stops": [line for line in w06["stops"] if "duplicate" not in line.lower()]}, "duplicate"),
            ({**w06, "channels": ["payment_received"]}, "channels must be"),
            ({**w06, "build_route": "caf"}, "build_route"),
            ({**w06, "restrictions": {"by_page": "x", "by_form": "y"}}, "restrictions"),
            ({**w06, "steps": []}, "no steps"),
            ({**w07, "trigger": {**w07["trigger"], "value": "ufa-other"}}, "ufa-payment-complete"),
            ({**w07, "trigger": {**w07["trigger"], "title": "Form Submitted"}}, "Tag Added"),
            ({**w07, "steps": [{**w07["steps"][0], "attributes": {"tag": "ufa-other"}}]}, "ufa-followup-stop"),
            ({**w07, "steps": [{"id": "w", "type": "webhook", "name": "x", "attributes": {"method": "POST", "url": "{payments_webhook}"}}]},
             "has no webhook step"),
            ({**w08, "trigger": {**w08["trigger"], "source": "other"}}, "verified result at a time"),
            ({**w08, "trigger": {**w08["trigger"], "once_per_event_id": False}}, "verified result at a time"),
            ({**w08, "stops": [line for line in w08["stops"] if "verified" not in line.lower()]}, "verified"),
            ({**w08, "name": "Results", "id": "W09"}, "W09"),
        ]
        for bad, wanted in cases:
            with self.subTest(wanted=wanted):
                self.assertTrue(any(wanted in problem for problem in workflows.check(bad)), workflows.check(bad))
        with self.assertRaises(workflows.WorkflowError):
            broken = {**w06, "trigger": {**w06["trigger"], "title": "wrong"}}
            workflows.plan_entry(broken, webhook_url="https://hooks.example.com/x")

    def test_plan_entry_binds_only_https_and_leaves_the_definitions_neutral(self):
        loaded = workflows.load_all()
        w06 = workflows.plan_entry(loaded["W06"], webhook_url="https://hooks.example.com/ufa-payments-intake")
        self.assertEqual(("W06", "managed_browser"), (w06["id"], w06["build_route"]))
        self.assertEqual({"method": "POST", "url": "https://hooks.example.com/ufa-payments-intake",
                          "customData": loaded["W06"]["steps"][0]["attributes"]["customData"], "headers": []},
                         w06["templates"][0]["attributes"])
        self.assertEqual("w06-hand-to-payments", w06["templates"][0]["id"])
        self.assertNotIn("{payments_webhook}", json.dumps(w06))
        w07 = workflows.plan_entry(loaded["W07"])
        self.assertEqual(("caf", "ufa-payment-complete"), (w07["build_route"], w07["tag"]))
        self.assertEqual([{"id": "w07-stop-follow-up", "type": "add_contact_tag",
                           "name": "Mark the contact so the follow-up stops",
                           "attributes": {"tag": "ufa-followup-stop"}}], w07["templates"])
        w08 = workflows.plan_entry(loaded["W08"], webhook_url="https://hooks.example.com/ufa-results")
        self.assertEqual("{results_webhook}".replace("{results_webhook}", "https://hooks.example.com/ufa-results"),
                         w08["templates"][0]["attributes"]["url"])
        self.assertNotIn("{results_webhook}", json.dumps(w08))
        for workflow_id in ("W06", "W08"):
            for bad in ("http://hooks.example.com/x", "", None, "javascript:alert(1)", "https://" + "a" * 400):
                with self.subTest(workflow_id=workflow_id, webhook_url=bad), self.assertRaises(ValueError):
                    workflows.plan_entry(loaded[workflow_id], webhook_url=bad)
        for definition in loaded.values():
            text = json.dumps(definition)
            self.assertNotIn("http", text, "the definitions carry only placeholders, never an address")
            self.assertNotIn("client-", text, "the definitions carry no client id")
            self.assertNotIn("/Volumes", text)
            self.assertNotIn("/Users", text)


if __name__ == "__main__":
    unittest.main()
