"""Focused offline fixtures for the shared responder event contract."""
from __future__ import annotations

import copy
import sys
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crm import contact_agent  # noqa: E402
from crm.journal import InstallationBlocked  # noqa: E402
from crm.responder import (  # noqa: E402
    ACTION_SCHEMA,
    EVIDENCE_SCHEMA,
    HANDOFF_SCHEMA,
    RESULT_SCHEMA,
    resolve,
    route_action,
)


NOW_MS = 1_700_000_000_000
NUMBER = "+15550001111"
CUSTOMER_PHONE = "+15551234567"
RELEASE = "sha256:release-fixture-1"


def base_fixture(responder="native_ghl"):
    owner = "native_ghl" if responder == "native_ghl" else responder
    agent_id = f"agent-{responder}-1"
    job = {
        "locationId": "loc-1",
        "installationId": "inst-1",
        "campaignId": "camp-1",
        "revision": 1,
        "number": NUMBER,
        "companyId": "company-1",
        "workspaceId": "ws-1",
        "contactId": "contact-1",
        "conversationId": "conv-1",
        "messageId": "msg-1",
        "phone": CUSTOMER_PHONE,
        "messageBody": "synthetic hello",
        "releaseDigest": RELEASE,
    }
    event = {
        "locationId": "loc-1",
        "contactId": "contact-1",
        "conversationId": "conv-1",
        "messageId": "msg-1",
        "to": NUMBER,
        "owner": owner,
        "replyPermitted": True,
        "suppressed": False,
        "optOut": False,
        "channel": "SMS",
        "direction": "inbound",
        "companyId": "company-1",
        "workspaceId": "ws-1",
        "phone": CUSTOMER_PHONE,
        "messageBody": "synthetic hello",
        "releaseDigest": RELEASE,
    }
    if owner != "none":
        event["activeAgentId"] = agent_id
    evidence = {
        "schema": EVIDENCE_SCHEMA,
        "observedAtMs": NOW_MS,
        "evidenceRef": "ev-1",
        "scope": {
            "locationId": "loc-1",
            "installationId": "inst-1",
            "campaignId": "camp-1",
            "revision": 1,
            "receivingLine": NUMBER,
            "contactId": "contact-1",
            "conversationId": "conv-1",
        },
        "installation": {
            "locationId": "loc-1",
            "installationId": "inst-1",
            "conversationResponder": responder,
            "evidenceRef": "inst-ev-1",
        },
        "ownership": {
            "locationId": "loc-1",
            "contactId": "contact-1",
            "conversationId": "conv-1",
            "receivingNumber": NUMBER,
            "owner": owner,
        },
        "permission": {
            "replyPermitted": True,
            "suppressed": False,
            "optOut": False,
        },
        "agents": [{
            "id": agent_id,
            "locationId": "loc-1",
            "installationId": "inst-1",
            "responder": responder,
            "status": "active",
            "mode": "auto-pilot",
        }],
    }
    if owner != "none":
        evidence["ownership"]["activeAgentId"] = agent_id
    return job, event, evidence


def native_claim():
    return {
        "authenticated": True,
        "decision": "claimed",
        "locationId": "loc-1",
        "installationId": "inst-1",
        "campaignId": "camp-1",
        "receivingLine": NUMBER,
        "contactId": "contact-1",
        "conversationId": "conv-1",
        "messageId": "msg-1",
        "revision": 1,
    }


def openclaw_fixture():
    job, event, evidence = base_fixture("openclaw")
    evidence["openclaw"] = {
        "playbookRef": "playbook-1",
        "hook": "hook-1",
        "status": "active",
    }
    response = {
        "decision": "handoff",
        "schema": HANDOFF_SCHEMA,
        "conversationResponder": "openclaw",
        "claimId": "claim-1",
        "direction": "inbound",
        "channel": "sms",
        "releaseDigest": RELEASE,
        "expiresAtUnix": NOW_MS // 1000 + 120,
        "activeClaim": True,
        "permissionVerified": True,
        "priorityCodeMatched": True,
        "receivingNumberVerified": True,
        "ownershipVerified": True,
        "installationId": "inst-1",
        "companyId": "company-1",
        "workspaceId": "ws-1",
        "locationId": "loc-1",
        "campaignId": "camp-1",
        "revision": 1,
        "receivingNumber": NUMBER,
        "contactId": "contact-1",
        "conversationId": "conv-1",
        "messageId": "msg-1",
        "phone": CUSTOMER_PHONE,
        "messageBody": "synthetic hello",
    }
    return job, event, evidence, response


def crm_fixture():
    job, event, evidence = base_fixture("crm_sender_pro")
    evidence["crm_sender_pro"] = {
        "decision": "contact_tag",
        "status": "active",
        "tagId": "tag-vip",
    }
    return job, event, evidence


def rich_crm_fixture():
    job, event, evidence = crm_fixture()
    evidence["crm_sender_pro"] = {
        "snapshot": {
            "scope": {
                "installation": "inst-1",
                "location": "loc-1",
                "subaccount": "ws-1",
                "contact": "contact-1",
                "message": "msg-1",
                "destination": NUMBER,
            },
            "observed_ms": NOW_MS,
            "complete": True,
            "agents": [{
                "subaccount": "ws-1",
                "agentId": "agent-crm_sender_pro-1",
                "tag": "vip",
                "status": "active",
            }],
            "tags": ["vip"],
            "default_id": None,
            "contact_ai_enabled": True,
            "suppressed": False,
            "human_takeover": False,
            "competing_responder": False,
        }
    }
    return job, event, evidence


class NativeResponderTests(unittest.TestCase):
    def test_native_legacy_authenticated_claim_routes(self):
        job, event, evidence = base_fixture()
        result = resolve(job, event, evidence, native_claim(), now_ms=NOW_MS)
        self.assertEqual(result["schema"], RESULT_SCHEMA)
        self.assertEqual(result["decision"], "route")
        self.assertEqual(result["action"]["schema"], ACTION_SCHEMA)
        self.assertEqual(result["action"]["responder"], "native_ghl")

    def test_owner_none_with_active_agent_conflict_reviews_without_route(self):
        job, event, evidence = base_fixture()
        agent_id = "agent-native_ghl-1"
        event = {**event, "owner": "none", "activeAgentId": agent_id}
        evidence["ownership"] = {
            **evidence["ownership"], "owner": "none", "activeAgentId": agent_id,
        }
        result = resolve(job, event, evidence, native_claim(), now_ms=NOW_MS)
        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["reason"], "conflicting-active-responder")
        self.assertNotIn("action", result)
        job, event, evidence, response = openclaw_fixture()
        agent_id = "agent-openclaw-1"
        event = {**event, "owner": "none", "activeAgentId": agent_id}
        evidence["ownership"] = {
            **evidence["ownership"], "owner": "none", "activeAgentId": agent_id,
        }
        result = resolve(job, event, evidence, now_ms=NOW_MS,
                         callback=lambda decision: response)
        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["reason"], "conflicting-active-responder")
        self.assertNotIn("action", result)

    def test_native_requires_legacy_claim(self):
        job, event, evidence = base_fixture()
        self.assertEqual(
            resolve(job, event, evidence, now_ms=NOW_MS)["reason"],
            "authenticated-claim-required",
        )

    def test_explicit_responder_conflict_is_rejected(self):
        job, event, evidence = base_fixture()
        conflicting = copy.deepcopy(event)
        conflicting["conversationResponder"] = "openclaw"
        with self.assertRaises(InstallationBlocked):
            resolve(job, conflicting, evidence, native_claim(), now_ms=NOW_MS)
        claim = native_claim()
        claim["responder"] = "openclaw"
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, claim, now_ms=NOW_MS)


class OpenClawHandoffTests(unittest.TestCase):
    def test_valid_handoff_requires_callback_and_routes(self):
        job, event, evidence, response = openclaw_fixture()
        with self.assertRaises(InstallationBlocked):
            route_action(job, event, evidence, response, now_ms=NOW_MS)
        action = route_action(
            job, event, evidence, response, now_ms=NOW_MS,
            callback=lambda decision: decision,
        )
        self.assertEqual(action["responder"], "openclaw")
        self.assertEqual(action["target"]["playbookRef"], "playbook-1")

    def test_callback_can_return_verified_decision(self):
        job, event, evidence, response = openclaw_fixture()
        result = resolve(
            job, event, evidence, now_ms=NOW_MS,
            callback=lambda: response,
        )
        self.assertEqual(result["decision"], "route")

    def test_native_claimed_decision_is_never_accepted_for_openclaw(self):
        job, event, evidence, _ = openclaw_fixture()
        claimed = native_claim()
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, claimed, now_ms=NOW_MS,
                    callback=lambda: True)

    def test_body_authenticated_flag_does_not_replace_callback(self):
        job, event, evidence, response = openclaw_fixture()
        body_flag = copy.deepcopy(response)
        body_flag["authenticated"] = True
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, body_flag, now_ms=NOW_MS)

    def test_invalid_handoff_contract_fields_are_rejected(self):
        cases = [
            ("decision", "claimed"),
            ("schema", "ats.responder-handoff.v0"),
            ("conversationResponder", "native_ghl"),
            ("claimId", ""),
            ("direction", "outbound"),
            ("channel", "email"),
            ("releaseDigest", "sha256:old"),
            ("expiresAtUnix", NOW_MS // 1000 - 1),
        ]
        for field, value in cases:
            with self.subTest(field=field):
                job, event, evidence, response = openclaw_fixture()
                response[field] = value
                with self.assertRaises(InstallationBlocked):
                    resolve(job, event, evidence, response, now_ms=NOW_MS,
                            callback=lambda decision: decision)
        for flag in ("activeClaim", "permissionVerified", "priorityCodeMatched",
                     "receivingNumberVerified", "ownershipVerified"):
            with self.subTest(flag=flag):
                job, event, evidence, response = openclaw_fixture()
                response[flag] = False
                with self.assertRaises(InstallationBlocked):
                    resolve(job, event, evidence, response, now_ms=NOW_MS,
                            callback=lambda decision: decision)

    def test_trusted_job_cross_check_rejects_mismatches(self):
        for field in ("installationId", "companyId", "workspaceId",
                      "locationId", "campaignId", "revision",
                      "receivingNumber", "contactId", "conversationId",
                      "messageId", "phone", "messageBody", "releaseDigest"):
            with self.subTest(field=field):
                job, event, evidence, response = openclaw_fixture()
                current = response[field]
                response[field] = current + 1 if type(current) is int else "wrong"
                with self.assertRaises(InstallationBlocked):
                    resolve(job, event, evidence, response, now_ms=NOW_MS,
                            callback=lambda decision: decision)


class CrmSenderProTests(unittest.TestCase):
    def test_active_tag_mapping_records_only_without_route_or_details(self):
        job, event, evidence = crm_fixture()
        result = resolve(job, event, evidence, native_claim(), now_ms=NOW_MS)
        self.assertEqual(result["decision"], "record-only")
        self.assertNotIn("action", result)
        self.assertNotIn("messageBody", result)
        self.assertNotIn("contactId", result)
        self.assertNotIn("phone", result)
        with self.assertRaises(InstallationBlocked):
            route_action(job, event, evidence, native_claim(), now_ms=NOW_MS)

    def test_active_default_mapping_records_only(self):
        job, event, evidence = crm_fixture()
        evidence["crm_sender_pro"] = {
            "decision": "default_ai",
            "status": "active",
            "defaultAiId": "agent-crm_sender_pro-1",
        }
        result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertEqual(result["decision"], "record-only")
        self.assertNotIn("action", result)

    def test_uses_contact_agent_as_decision_source(self):
        job, event, evidence = rich_crm_fixture()
        with mock.patch(
            "crm.responder.contact_agent.inspect_contact",
            wraps=contact_agent.inspect_contact,
        ) as inspect_spy:
            result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertEqual(result["decision"], "record-only")
        self.assertEqual(inspect_spy.call_count, 1)

    def test_rich_snapshot_valid_active_mapping(self):
        for absent_default in (None, ""):
            with self.subTest(default_id=absent_default):
                job, event, evidence = rich_crm_fixture()
                evidence["crm_sender_pro"]["snapshot"]["default_id"] = absent_default
                result = resolve(job, event, evidence, now_ms=NOW_MS)
                self.assertEqual(result["decision"], "record-only")
                self.assertNotIn("action", result)

    def test_rich_snapshot_untagged_default_selection(self):
        for tag_value in (None, ""):
            with self.subTest(tag=tag_value):
                job, event, evidence = rich_crm_fixture()
                snapshot = evidence["crm_sender_pro"]["snapshot"]
                snapshot["tags"] = []
                snapshot["default_id"] = "agent-crm_sender_pro-1"
                if tag_value is None:
                    snapshot["agents"][0].pop("tag")
                else:
                    snapshot["agents"][0]["tag"] = tag_value
                result = resolve(job, event, evidence, now_ms=NOW_MS)
                self.assertEqual(result["decision"], "record-only")
                self.assertEqual(result["reason"], "already-managed")
                self.assertNotIn("action", result)

    def test_rich_snapshot_agent_tag_remains_strictly_typed(self):
        for bad_tag in (None, " vip", 1):
            with self.subTest(tag=bad_tag):
                job, event, evidence = rich_crm_fixture()
                evidence["crm_sender_pro"]["snapshot"]["agents"][0]["tag"] = bad_tag
                with self.assertRaises(InstallationBlocked):
                    resolve(job, event, evidence, now_ms=NOW_MS)

    def test_owner_none_with_active_agent_conflict_reviews_for_crm(self):
        job, event, evidence = rich_crm_fixture()
        agent_id = "agent-crm_sender_pro-1"
        event = {**event, "owner": "none", "activeAgentId": agent_id}
        evidence["ownership"] = {
            **evidence["ownership"], "owner": "none", "activeAgentId": agent_id,
        }
        result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["reason"], "ownership-conflict")
        self.assertNotIn("action", result)

    def test_ambiguous_missing_and_misbound_evidence_rejected(self):
        job, event, evidence = rich_crm_fixture()
        snapshot = evidence["crm_sender_pro"]["snapshot"]
        snapshot["tags"] = ["vip", "pro"]
        snapshot["agents"].append({
            "subaccount": "ws-1",
            "agentId": "agent-crm_sender_pro-2",
            "tag": "pro",
            "status": "active",
        })
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, now_ms=NOW_MS)

        job, event, evidence = rich_crm_fixture()
        evidence["crm_sender_pro"]["snapshot"]["tags"] = []
        evidence["crm_sender_pro"]["snapshot"]["default_id"] = None
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, now_ms=NOW_MS)

        job, event, evidence = rich_crm_fixture()
        evidence["crm_sender_pro"]["snapshot"]["agents"][0]["subaccount"] = "other-ws"
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, now_ms=NOW_MS)

    def test_scope_mismatch_rejected(self):
        job, event, evidence = rich_crm_fixture()
        evidence["crm_sender_pro"]["snapshot"]["scope"]["location"] = "loc-other"
        with self.assertRaises(InstallationBlocked):
            resolve(job, event, evidence, now_ms=NOW_MS)

    def test_suppression_takeover_and_paused_are_rejected(self):
        job, event, evidence = rich_crm_fixture()
        evidence["crm_sender_pro"]["snapshot"]["suppressed"] = True
        result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertEqual(result["decision"], "review")
        self.assertNotIn("action", result)

        job, event, evidence = rich_crm_fixture()
        evidence["crm_sender_pro"]["snapshot"]["human_takeover"] = True
        result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertEqual(result["decision"], "review")
        self.assertNotIn("action", result)

        job, event, evidence = rich_crm_fixture()
        evidence["crm_sender_pro"]["snapshot"]["agents"][0]["status"] = "paused"
        result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["reason"], "agent-paused")
        self.assertNotIn("action", result)


class NoSecondDispatcherTests(unittest.TestCase):
    def test_crm_never_emits_route_action(self):
        job, event, evidence = crm_fixture()
        result = resolve(job, event, evidence, now_ms=NOW_MS)
        self.assertNotEqual(result["decision"], "route")
        self.assertNotIn("action", result)
        with self.assertRaises(InstallationBlocked):
            route_action(job, event, evidence, now_ms=NOW_MS)


if __name__ == "__main__":
    unittest.main()
