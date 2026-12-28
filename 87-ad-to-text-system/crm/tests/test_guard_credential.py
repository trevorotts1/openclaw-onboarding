"""Synthetic tests for the redacted UI-saved guard credential readback validator.

No network, no live workflow, no real credential. The fixture mirrors the actual saved draft
shape (templates[] with one custom_webhook guard: event/method/url/body/headers/parameters/
authorization/saveResponse/webhookResponse) and a top-level Customer Replied trigger.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import unittest
from types import SimpleNamespace

guard_credential = importlib.import_module("crm.guard_credential")
# Invented stand-in for the picker's opaque token id, and the pin approved guard settings record.
TOKEN = "invented-picker-token-id"
PIN = hashlib.sha256(TOKEN.encode()).hexdigest()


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


class GuardGraphWiringTests(unittest.TestCase):
    """The scoped saved-graph gate (crm.routes.verify_saved_graph) accepts exactly one delta:
    the single guard's saved Bearer authorization, validated by the readback contract."""

    def setUp(self):
        from crm.tests import test_production
        from crm.journal import InstallationBlocked  # noqa: F401 (used by tests)
        fixture = test_production.ClaimGraphTests()
        fixture.setUp()
        self.plan, self.bindings = fixture.plan, fixture.bindings
        self.guard, self.capture, self.graph = fixture.guard, fixture.capture, fixture.graph
        self.guard["credentialSha256"] = PIN
        # The captured guard shape: an explicit unbound authorization before the UI save.
        self.capture["nodes"]["guard"]["attributes"]["authorization"] = {"type": "NONE", "data": None}
        self.graph["actions"][0]["attributes"]["authorization"] = {"type": "NONE", "data": None}
        self.assertEqual(self.check(self.graph), "guard")

    def check(self, graph):
        from crm.routes import verify_saved_graph
        return verify_saved_graph(self.plan, self.bindings, self.capture, self.guard, graph, managed=True)

    def bound(self, atype="BEARER_TOKEN", data=None):
        graph = copy.deepcopy(self.graph)
        graph["actions"][0]["attributes"]["authorization"] = {
            "type": atype, "data": {"token": TOKEN} if data is None else data}
        return graph

    def test_saved_bearer_authorization_delta_is_accepted(self):
        self.assertEqual(self.check(self.bound()), "guard")
        for atype in ("Bearer Token", "bearer", "bearer-token"):
            with self.subTest(atype=atype):
                self.assertEqual(self.check(self.bound(atype=atype)), "guard")

    def test_non_bearer_or_malformed_authorization_is_not_accepted(self):
        from crm.journal import InstallationBlocked
        for graph in (
            self.bound(atype="BASIC_AUTH"),
            self.bound(atype="NONE"),
            self.bound(atype=""),
            self.bound(data={}),
            self.bound(data={"name": ""}),
        ):
            with self.assertRaises(InstallationBlocked):
                self.check(graph)

    def test_other_guard_attribute_change_with_bearer_delta_still_fails(self):
        from crm.journal import InstallationBlocked
        for mutate in (
            lambda a: a["GUARD_BODY"].update({"locationId": "another"}),
            lambda a: a.update({"GUARD_URL": "https://evil.example.test/v1/guard"}),
            lambda a: a.update({"NEW_FIELD": True}),
        ):
            graph = self.bound()
            mutate(graph["actions"][0]["attributes"])
            with self.subTest(mutate=mutate), self.assertRaises(InstallationBlocked):
                self.check(graph)

    def test_unknown_authorization_subfield_or_bad_data_fails(self):
        from crm.journal import InstallationBlocked
        graph = self.bound()
        graph["actions"][0]["attributes"]["authorization"]["credentialId"] = "c-1"
        with self.assertRaises(InstallationBlocked):
            self.check(graph)

    def test_other_steps_remain_exactly_digest_checked(self):
        from crm.journal import InstallationBlocked
        graph = self.bound()
        graph["actions"][1]["attributes"]["CLAIMED"] = "review"
        with self.assertRaises(InstallationBlocked):
            self.check(graph)

    def test_capture_without_unbound_authorization_cannot_accept_saved_authorization(self):
        from crm.journal import InstallationBlocked
        capture = copy.deepcopy(self.capture)
        del capture["nodes"]["guard"]["attributes"]["authorization"]
        graph = self.bound()
        with self.assertRaises(InstallationBlocked):
            from crm.routes import verify_saved_graph
            verify_saved_graph(self.plan, self.bindings, capture, self.guard, graph, managed=True)

    def test_delta_helper_is_false_unless_bound_bearer(self):
        from crm.guard_credential import saved_bearer_authorization_delta
        before = copy.deepcopy(self.graph["actions"][0]["attributes"])
        after = self.bound()["actions"][0]["attributes"]
        self.assertTrue(saved_bearer_authorization_delta(before, after, PIN))
        self.assertFalse(saved_bearer_authorization_delta(before, after, None))
        self.assertFalse(saved_bearer_authorization_delta(before, before, PIN))
        self.assertFalse(saved_bearer_authorization_delta(
            before, self.bound(atype="BASIC_AUTH")["actions"][0]["attributes"], PIN))


class GuardGraphBridgeTests(unittest.TestCase):
    """Actual saved-readback entry point: crm.ats_bridge.saved_graph_check -> verify_saved_graph."""

    def _bridge(self):
        from crm.tests import test_ats_bridge
        bridge = test_ats_bridge.TestBridge()
        bridge.setUp()
        return bridge

    def test_ats_bridge_saved_readback_accepts_saved_bearer_authorization_delta(self):
        from crm.provider import workflow_digest
        bridge = self._bridge()
        capture = bridge.f.capture
        graph = bridge.f.graph
        capture["nodes"]["guard"]["attributes"]["authorization"] = {"type": "NONE", "data": None}
        graph["actions"][0]["attributes"]["authorization"] = {"type": "NONE", "data": None}
        bridge.bindings["workflowDigest"] = workflow_digest(graph)
        bridge.obs["definition"] = graph
        self.assertIs(bridge.call(), True)
        bridge.f.guard["credentialSha256"] = PIN
        graph["actions"][0]["attributes"]["authorization"] = {"type": "BEARER_TOKEN",
                                                              "data": {"token": TOKEN}}
        bridge.bindings["workflowDigest"] = workflow_digest(graph)
        bridge.obs["definition"] = graph
        self.assertIs(bridge.call(), True)


def screen_fixture(pin=PIN, connection=False):
    """A capture shaped like the CRM screen's own save: raw body, revision condition, no connection key."""
    from crm.tests import test_production
    f = test_production.ClaimGraphTests()
    f.setUp()
    f.plan["name"] = "Synthetic workflow"
    if pin:
        f.guard["credentialSha256"] = pin
    nodes = f.capture["nodes"]
    nodes["guard"] = {"type": "custom_webhook", "attributes": {
        "url": "$ATS.GUARD_URL", "body": {"contentType": "application/json", "rawData": "$ATS.GUARD_BODY"},
        "authorization": {"type": "NONE", "data": None}}}
    if connection:
        nodes["guard"]["attributes"]["connectionRef"] = "$ATS.CONNECTION_REF"
    nodes["eligible"] = {"type": "if_else", "attributes": {
        "conditionName": "Condition", "operator": "and", "noneBranchName": "None",
        "branches": [{"id": "claimed-arm", "name": "claimed", "segments": [{"conditions": [
            {"conditionSubType": "$ATS.DECISION_FIELD", "conditionValue": "$ATS.CLAIMED"},
            {"conditionSubType": "$ATS.RESPONSE_CAMPAIGN_FIELD", "conditionValue": "$ATS.CAMPAIGN_ID"},
            {"conditionSubType": "$ATS.RESPONSE_REVISION_FIELD", "conditionValue": "$ATS.REVISION"}]}]}]}}
    return f


def compile_screen(f):
    from crm.skill44 import TRIGGER, compile_draft
    f.capture.update(guardBinding=f.guard, driver="skill44-draft", trigger=TRIGGER)
    sections = {"skill44": {"workflowFolderId": "folder-id", "reference": {"version": 1}},
                "workflowCapture": f.capture, "guard": f.guard}
    client = SimpleNamespace(scope=f.guard["scope"], _section=sections.__getitem__,
                             check_location=lambda: None, workflow_capture=lambda *_: f.capture,
                             check_workflow_graph=lambda *_, **__: None)
    bindings = dict(f.bindings, workflowApi="managed")
    return client, bindings, compile_draft(client, f.plan, bindings)


class StoredFormAndPinTests(unittest.TestCase):
    """Body and revision are saved as text; the only credential that may appear is the pinned one."""

    def setUp(self):
        from crm.skill44 import definition
        self.f = screen_fixture()
        self.client, self.bindings, self.draft = compile_screen(self.f)
        self.graph = definition(self.draft["templates"], self.draft["trigger"], self.draft["allowMultiple"])

    def verify(self, graph, guard=None):
        from crm.routes import verify_saved_graph
        return verify_saved_graph(self.f.plan, self.bindings, self.f.capture, guard or self.f.guard,
                                  graph, managed=True)

    def bound(self, **authorization):
        graph = copy.deepcopy(self.graph)
        graph["actions"][0]["attributes"]["authorization"] = {
            "type": "BEARER_TOKEN", "data": {"token": TOKEN}, **authorization}
        return graph

    def refused(self, graph, guard=None):
        from crm.journal import InstallationBlocked
        with self.assertRaises(InstallationBlocked):
            self.verify(graph, guard)

    @staticmethod
    def body(graph):
        return graph["actions"][0]["attributes"]["body"]

    @staticmethod
    def revision(graph):
        return graph["actions"][1]["attributes"]["branches"][0]["segments"][0]["conditions"][2]

    def test_compile_writes_text_and_no_connection_value(self):
        from crm.routes import guard_contract
        raw = self.body(self.graph)["rawData"]
        self.assertIsInstance(raw, str)
        self.assertEqual(json.loads(raw), guard_contract(self.f.plan, self.f.guard))
        self.assertEqual(self.revision(self.graph)["conditionValue"], "4")
        self.assertEqual(set(self.draft["templates"][0]["attributes"]), {"url", "body", "authorization"})

    def test_same_body_in_other_formatting_is_the_same_body(self):
        graph = copy.deepcopy(self.graph)
        body = self.body(graph)
        body["rawData"] = json.dumps(json.loads(body["rawData"]), indent=4, sort_keys=True)
        self.verify(graph)

    def test_any_other_body_or_revision_is_refused(self):
        raw = json.loads(self.body(self.graph)["rawData"])
        duplicate = self.body(self.graph)["rawData"].replace("{", '{"revision":999,', 1)
        for text in (json.dumps(dict(raw, campaignId="other")), json.dumps(dict(raw, revision="4")),
                     json.dumps(dict(raw, revision=True)), json.dumps(dict(raw, extra=1)), duplicate, "{"):
            graph = copy.deepcopy(self.graph)
            self.body(graph)["rawData"] = text
            with self.subTest(body=text):
                self.refused(graph)
        for value in ("04", "4.0", " 4", "5", True):
            graph = copy.deepcopy(self.graph)
            self.revision(graph)["conditionValue"] = value
            with self.subTest(revision=value):
                self.refused(graph)

    def test_only_the_pinned_credential_is_accepted(self):
        self.assertEqual(self.verify(self.bound()), self.draft["templates"][0]["id"])
        for name, authorization in (("other id", {"data": {"token": "another-invented-id"}}),
                                    ("extra data field", {"data": {"token": TOKEN, "name": "x"}}),
                                    ("renamed field", {"data": {"name": TOKEN}}),
                                    ("number", {"data": {"token": 7}}),
                                    ("extra authorization field", {"credentialId": "x"}),
                                    ("other type", {"type": "BASIC_AUTH"})):
            with self.subTest(name):
                self.refused(self.bound(**authorization))
        unpinned = {key: value for key, value in self.f.guard.items() if key != "credentialSha256"}
        self.refused(self.bound(), unpinned)
        elsewhere = self.bound()
        elsewhere["actions"][3]["attributes"]["authorization"] = self.bound()["actions"][0]["attributes"]["authorization"]
        self.refused(elsewhere)

    def test_disk_copy_holds_no_credential(self):
        data = {"templates": self.bound()["actions"], "other": 1}
        kept = guard_credential.redacted(data)
        self.assertNotIn(TOKEN, json.dumps(kept))
        self.assertEqual(kept["templates"][1:], data["templates"][1:])
        self.assertIn(TOKEN, json.dumps(data))  # the caller's row is not edited

    def test_without_a_pin_the_connection_value_is_still_required(self):
        from crm.journal import InstallationBlocked
        with self.assertRaisesRegex(InstallationBlocked, "lacks its deployment bindings"):
            compile_screen(screen_fixture(pin=None))
        compile_screen(screen_fixture(pin=None, connection=True))

    def test_digest_of_a_readback_ignores_only_the_pinned_binding(self):
        from crm.provider import workflow_digest
        approved = workflow_digest(self.graph)
        self.assertEqual(workflow_digest(self.bound(), self.client), approved)
        self.assertNotEqual(workflow_digest(self.bound()), approved)
        from crm.journal import InstallationBlocked
        with self.assertRaisesRegex(InstallationBlocked, "approve it again") as refusal:
            workflow_digest(self.bound(data={"token": "another-invented-id"}), self.client)
        self.assertNotIn("another-invented-id", str(refusal.exception))
        changed = self.bound()
        changed["actions"][0]["attributes"]["url"] += "x"
        self.assertNotEqual(workflow_digest(changed, self.client), approved)
        external = {"actions": [self.bound()["actions"][0], {"id": "end", "type": "end", "attributes": {}}]}
        self.assertEqual(workflow_digest(external, self.client), workflow_digest(external))


if __name__ == "__main__":
    unittest.main()
