"""Synthetic tests for the redacted UI-saved guard credential readback validator.

No network, no live workflow, no real credential. The fixture mirrors the actual saved draft
shape (templates[] with one custom_webhook guard: event/method/url/body/headers/parameters/
authorization/saveResponse/webhookResponse) and a top-level Customer Replied trigger.
"""
from __future__ import annotations

import copy
import importlib
import json
import unittest

guard_credential = importlib.import_module("crm.guard_credential")


def fixture():
    body = json.dumps({
        "campaignId": "campaign-1", "revision": 1, "locationId": "loc-1",
        "messageId": "{{message.id}}", "contactId": "{{contact.id}}",
        "conversationId": "{{conversation.id}}", "to": "+12025550126", "pilot": True,
    })
    templates = [
        {"id": "guard-1", "stepIndex": 1, "order": 0, "name": "Guard webhook",
         "type": "custom_webhook",
         "attributes": {
             "event": "CUSTOM", "method": "POST",
             "url": "https://guard.example.test/v1/guard",
             "body": {"contentType": "application/json", "rawData": body, "keyValueData": []},
             "headers": [], "parameters": [],
             "authorization": {"type": "NONE", "data": None},
             "saveResponse": True,
             "webhookResponse": {"selectedContact": "contact-1", "recordType": "contact",
                                  "loading": False, "isSampleRequested": True,
                                  "data": {}, "status": 200, "headers": {}},
         },
         "advanceCanvasMeta": {"position": {"x": 0, "y": 0}}, "next": "if-1"},
        {"id": "if-1", "stepIndex": 2, "order": 1, "name": "If/else", "type": "if_else",
         "attributes": {"branches": [{"id": "yes-1", "name": "claimed"}]},
         "advanceCanvasMeta": {"position": {"x": 0, "y": 0}}, "next": ["yes-1", "no-1"]},
        {"id": "yes-1", "stepIndex": 3, "order": 2, "name": "Claimed", "type": "if_else",
         "attributes": {}, "advanceCanvasMeta": {"position": {"x": 0, "y": 0}}, "next": []},
        {"id": "no-1", "stepIndex": 3, "order": 3, "name": "No", "type": "if_else",
         "attributes": {}, "advanceCanvasMeta": {"position": {"x": 0, "y": 0}}, "next": []},
    ]
    triggers = [{"id": "trig-1", "type": "customer_reply", "name": "Customer Replied",
                 "active": False,
                 "conditions": [
                     {"operator": "==", "field": "message.type", "value": 2,
                      "title": "Reply channel", "type": "select"},
                     {"operator": "string-contains-any-of", "field": "message.body",
                      "value": ["TEST-"], "title": "Message body", "type": "string"}]}]
    return {"_id": "wf-1", "locationId": "loc-1", "name": "Synthetic draft workflow",
            "status": "draft", "version": 12,
            "workflowData": {"templates": templates}, "triggers": triggers}


def guard_attributes(doc):
    return doc["workflowData"]["templates"][0]["attributes"]


def with_authorization(doc, authorization, *, attr_extra=None, drop_unknown=False):
    out = copy.deepcopy(doc)
    attrs = guard_attributes(out)
    attrs["authorization"] = authorization
    if attr_extra:
        attrs.update(attr_extra)
    return out


class GuardCredentialReadbackTests(unittest.TestCase):
    def test_unbound_baseline_is_reported_unbound(self):
        report = guard_credential.validate_guard_credential_readback(fixture(), fixture())
        self.assertEqual(report["status"], "unbound")
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["authorization"]["afterType"], "NONE")

    def test_bound_named_reference_passes_and_reports_digest_not_value(self):
        name = "Guard credential (synthetic pilot)"
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": name}})
        report = guard_credential.validate_guard_credential_readback(
            fixture(), saved, expected_key_name=name)
        self.assertEqual(report["status"], "bound")
        self.assertEqual(report["authorization"]["afterType"], "BEARER_TOKEN")
        self.assertTrue(report["authorization"]["reference"]["namedMatch"])
        self.assertEqual(len(report["authorization"]["reference"]["sha256"]), 64)
        self.assertNotIn(name, json.dumps(report))
        self.assertEqual(report["graphChanges"], [])
        self.assertFalse(report["secretLeak"])

    def test_bound_without_expected_name_is_reported_but_named_is_none(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"id": "ref-1"}})
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "bound")
        self.assertIsNone(report["authorization"]["reference"]["namedMatch"])

    def test_bare_string_reference_data_is_accepted(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": "saved-key-name"})
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "bound")
        self.assertEqual(report["authorization"]["dataFieldNames"], ["[string]"])

    def test_expected_name_mismatch_fails_closed(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "another"}})
        report = guard_credential.validate_guard_credential_readback(
            fixture(), saved, expected_key_name="Guard credential (synthetic pilot)")
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(any("expected credential" in e for e in report["errors"]))

    def test_trigger_change_is_a_graph_filter_change(self):
        saved = copy.deepcopy(fixture())
        saved["triggers"][0]["conditions"][1]["value"] = ["OTHER-"]
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(report["triggerChanged"])
        self.assertTrue(any("trigger" in e for e in report["errors"]))

    def test_guard_body_change_fails_closed(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        guard_attributes(saved)["body"]["rawData"] = guard_attributes(saved)["body"]["rawData"].replace("campaign-1", "campaign-2")
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(report["graphChanges"])

    def test_guard_url_or_method_change_fails_closed(self):
        for field, value in (("url", "https://other.example.test/v1/guard"), ("method", "GET")):
            with self.subTest(field=field):
                saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
                guard_attributes(saved)[field] = value
                report = guard_credential.validate_guard_credential_readback(fixture(), saved)
                self.assertEqual(report["status"], "invalid")

    def test_unknown_authorization_subfield_fails_closed(self):
        saved = with_authorization(
            fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}, "credentialId": "c-1"})
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("credentialId", report["unknownFields"])

    def test_unknown_guard_attribute_field_fails_closed(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        guard_attributes(saved)["authToken"] = "x"
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("authToken", report["unknownFields"])

    def test_literal_secret_and_trivial_encodings_are_detected(self):
        import base64
        secret = "sk-synthetic-very-secret-value-1234567890"
        for value in (secret, base64.b64encode(secret.encode()).decode()):
            with self.subTest(value=value[:20]):
                saved = with_authorization(
                    fixture(), {"type": "BEARER_TOKEN", "data": {"value": value}})
                report = guard_credential.validate_guard_credential_readback(
                    fixture(), saved, forbidden_secrets=[secret])
                self.assertEqual(report["status"], "invalid")
                self.assertTrue(report["secretLeak"])
        # The same secret held in memory must not appear in the report.
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"value": secret}})
        report = guard_credential.validate_guard_credential_readback(
            fixture(), saved, forbidden_secrets=[secret])
        self.assertNotIn(secret, json.dumps(report))

    def test_bearer_literal_header_is_detected_as_secret_leak(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        guard_attributes(saved)["headers"] = [{"key": "Authorization",
                                               "value": "Bearer abcdefghijklmnopqrstuvwx"}]
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(report["secretLeak"])

    def test_multiple_guards_fail_closed(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        extra = copy.deepcopy(saved["workflowData"]["templates"][0])
        extra["id"] = "guard-2"
        saved["workflowData"]["templates"].append(extra)
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(any("exactly one custom_webhook guard" in e for e in report["errors"]))

    def test_bound_baseline_is_refused(self):
        base = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        saved = copy.deepcopy(base)
        report = guard_credential.validate_guard_credential_readback(base, saved)
        self.assertEqual(report["status"], "invalid")

    def test_non_authorization_template_count_or_identity_change_fails(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        saved["workflowData"]["templates"][1]["id"] = "if-changed"
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(any("template identity changed" in e for e in report["errors"]))

    def test_top_level_version_metadata_change_is_tolerated(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        saved["version"] = 13
        saved["updatedAt"] = "2026-12-26T19:00:00.000Z"
        report = guard_credential.validate_guard_credential_readback(fixture(), saved)
        self.assertEqual(report["status"], "bound")

    def test_raw_workflow_record_workflowdata_templates_shape_is_accepted(self):
        saved = with_authorization(fixture(), {"type": "BEARER_TOKEN", "data": {"name": "k"}})
        # Same as fixture but wrapped without top-level templates/triggers (raw record shape).
        base_raw = {"_id": "wf-1", "status": "draft", "version": 12,
                    "workflowData": copy.deepcopy(fixture()["workflowData"])}
        saved_raw = {"_id": "wf-1", "status": "draft", "version": 13,
                     "workflowData": copy.deepcopy(saved["workflowData"])}
        report = guard_credential.validate_guard_credential_readback(base_raw, saved_raw)
        self.assertEqual(report["status"], "bound")


if __name__ == "__main__":
    unittest.main()
