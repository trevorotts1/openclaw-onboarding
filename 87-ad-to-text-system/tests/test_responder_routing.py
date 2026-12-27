"""Offline contract tests for optional conversation responder routing.

All fixtures are fictional. No network, provider, credential or live action is used.
"""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import crm
import crm.plan
import owner_install
import provision
from crm import responder
from crm.journal import InstallationBlocked

RESPONDERS = ("native_ghl", "openclaw", "crm_sender_pro")
NOW_MS = 1_800_000_000_000
ORIGIN = "https://cc.example.test"
TENANT = "tenant-fixture"
COMPANY = "test-business"
WORKSPACE = "test-workspace"
INSTALLATION = "install-test"
LOCATION = "test-location"
CAMPAIGN = "test-campaign"
REVISION = 1
LINE = "+12025550126"
CONTACT = "contact-fixture"
CONVERSATION = "conversation-fixture"
MESSAGE = "message-fixture"
FRAGMENT = "<a>Text Me Now</a>"
GUARD = "https://private.example.test/v1/guard"
_MISSING = object()

ACTION_KEYS = {
    "schema", "responder", "locationId", "installationId", "campaignId", "revision",
    "receivingLine", "contactId", "conversationId", "messageId", "target",
}


def _provision_profile(**changes):
    profile = {
        "tenantId": "tenant1", "installationId": "install1", "locationId": "location1",
        "companyId": "owner", "workspaceId": "marketing", "permissionRevision": "1",
        "ownerSubject": "person@example.test", "ownerChatId": "34567", "companyName": "Pilot",
        "locationName": "Pilot", "commandOrigin": "https://cc.example.test",
        "domain": "page.example.test", "publicBase": "https://relay.example.test/api/ad-to-text",
        "lines": ["+12025550100"], "calendars": [], "pilotOnly": True,
        "pilotContactIds": ["controlled"],
    }
    profile.update(changes)
    return profile


def _binding_scope(**changes):
    scope = {
        "origin": ORIGIN, "tenantId": TENANT, "companyId": COMPANY,
        "installationId": INSTALLATION, "workspaceId": WORKSPACE, "locationId": LOCATION,
    }
    scope.update(changes)
    return scope


def _make_private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path


def _write_private(path, data):
    path = Path(path)
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)
    return path


def _write_identity(state, scope=None):
    return _write_private(state / "identity.json", dict(_binding_scope() if scope is None else scope))


def _write_binding(state, *, responder_value=_MISSING, scope=None,
                   schema="ats.responder-binding.v1", extra=None):
    data = {"schema": schema, "scope": dict(_binding_scope() if scope is None else scope)}
    if responder_value is not _MISSING:
        data["conversationResponder"] = responder_value
    if extra:
        data.update(extra)
    return _write_private(state / "installation-responder.json", data)


def _state_dir(parent, name="state", *, responder_value=_MISSING, binding=True,
               scope=None, binding_scope=None, schema="ats.responder-binding.v1",
               extra=None, identity=True):
    state = _make_private_dir(Path(parent) / name)
    if identity:
        _write_identity(state, scope)
    if binding:
        _write_binding(state, responder_value=responder_value, scope=binding_scope,
                       schema=schema, extra=extra)
    return state


def _example_job():
    return {
        "companyId": COMPANY, "workspaceId": WORKSPACE, "locationId": LOCATION,
        "campaignId": CAMPAIGN, "revision": REVISION, "goal": "book", "number": LINE,
        "pilotOnly": True, "installationId": INSTALLATION, "permissionRevision": "grant-test",
        "prefix": "TST7", "publicBase": "https://register.example.test/api/ad-to-text",
        "visitScope": "scope-one",
        "approvals": {"plan": True, "nativeTranslation": True, "crmWrites": True},
        "answers": {
            "offer": "A review", "line": LINE, "reply": "How can I help?", "voice": "warm",
            "objection": "gentle", "owner": "owner-one", "backupOwner": "owner-two",
            "founder": "Test owner", "facts": "An appointment", "timeZone": "America/New_York",
            "calendarId": "calendar-one", "domain": "client.example.test", "path": "/review",
            "paymentSource": "irrelevant",
        },
    }


def _agent(responder_value="native_ghl", agent_id="agent-native-1", status="active", mode=_MISSING):
    row = {
        "id": agent_id, "locationId": LOCATION, "installationId": INSTALLATION,
        "responder": responder_value, "status": status,
    }
    if mode is not _MISSING:
        row["mode"] = mode
    return row


def _routing_job(**changes):
    job = {
        "locationId": LOCATION, "installationId": INSTALLATION, "campaignId": CAMPAIGN,
        "revision": REVISION, "number": LINE,
    }
    job.update(changes)
    return job


def _routing_event(owner="native_ghl", **changes):
    event = {
        "locationId": LOCATION, "contactId": CONTACT, "conversationId": CONVERSATION,
        "messageId": MESSAGE, "to": LINE, "owner": owner, "replyPermitted": True,
        "suppressed": False, "optOut": False, "channel": "SMS", "direction": "inbound",
    }
    event.update(changes)
    return event


def _routing_claim(**changes):
    claim = {
        "authenticated": True, "decision": "claimed", "locationId": LOCATION,
        "installationId": INSTALLATION, "campaignId": CAMPAIGN, "revision": REVISION,
        "receivingLine": LINE, "contactId": CONTACT, "conversationId": CONVERSATION,
        "messageId": MESSAGE,
    }
    claim.update(changes)
    return claim


def _routing_evidence(configured="native_ghl", *, owner=None, active_agent=_MISSING, agents=None):
    if configured == "native_ghl":
        if owner is None:
            owner = "native_ghl"
        if active_agent is _MISSING:
            active_agent = "agent-native-1"
        if agents is None:
            agents = [_agent("native_ghl", "agent-native-1")]
    elif configured == "openclaw":
        if owner is None:
            owner = "openclaw"
        if active_agent is _MISSING:
            active_agent = None
        if agents is None:
            agents = []
    elif configured == "crm_sender_pro":
        if owner is None:
            owner = "crm_sender_pro"
        if active_agent is _MISSING:
            active_agent = None
        if agents is None:
            agents = []
    ownership = {
        "locationId": LOCATION, "contactId": CONTACT, "conversationId": CONVERSATION,
        "receivingNumber": LINE, "owner": owner, "evidenceRef": "ownership-evidence-fixture",
        "observedAtMs": NOW_MS - 500,
    }
    if active_agent is not None:
        ownership["activeAgentId"] = active_agent
    evidence = {
        "schema": "ats.responder.evidence.v1",
        "observedAtMs": NOW_MS - 1000,
        "evidenceRef": "evidence-fixture",
        "scope": {
            "locationId": LOCATION, "installationId": INSTALLATION, "campaignId": CAMPAIGN,
            "revision": REVISION, "receivingLine": LINE, "contactId": CONTACT,
            "conversationId": CONVERSATION,
        },
        "installation": {
            "locationId": LOCATION, "installationId": INSTALLATION,
            "conversationResponder": configured, "evidenceRef": "installation-evidence-fixture",
        },
        "ownership": ownership,
        "permission": {"replyPermitted": True, "suppressed": False, "optOut": False},
        "agents": list(agents),
    }
    if configured == "openclaw":
        evidence["openclaw"] = {
            "playbookRef": "playbook-fixture-1", "hook": "hook-fixture-1", "status": "active",
        }
    if configured == "crm_sender_pro":
        evidence["crm_sender_pro"] = {
            "decision": "contact_tag", "status": "active", "tagId": "tag-fixture-42",
        }
    return evidence


def _scenario(configured="native_ghl", *, event_changes=None):
    return (
        _routing_job(),
        _routing_event(owner=configured, **(event_changes or {})),
        _routing_evidence(configured),
        _routing_claim(),
    )


def _assert_routed(test, result, configured, target):
    test.assertEqual(result.get("schema"), "ats.responder.route.v1")
    test.assertEqual(result.get("decision"), "route")
    action = result.get("action")
    test.assertIsInstance(action, dict)
    test.assertEqual(set(action), ACTION_KEYS)
    test.assertEqual(action["schema"], "ats.responder.route-action.v1")
    test.assertEqual(action["responder"], configured)
    test.assertEqual(action["locationId"], LOCATION)
    test.assertEqual(action["installationId"], INSTALLATION)
    test.assertEqual(action["campaignId"], CAMPAIGN)
    test.assertEqual(action["revision"], REVISION)
    test.assertEqual(action["receivingLine"], LINE)
    test.assertEqual(action["contactId"], CONTACT)
    test.assertEqual(action["conversationId"], CONVERSATION)
    test.assertEqual(action["messageId"], MESSAGE)
    test.assertEqual(action["target"], target)
    for key in set(action) | set(action["target"]):
        for token in ("endpoint", "url", "send", "delivery"):
            test.assertNotIn(token, key.lower())


def _assert_no_action(test, result, decision=None):
    test.assertIsInstance(result, dict)
    if decision is None:
        test.assertNotEqual(result.get("decision"), "route")
    else:
        test.assertEqual(result.get("decision"), decision)
    test.assertNotIn("action", result)


def _assert_blocked_or_no_route(test, call):
    try:
        result = call()
    except InstallationBlocked:
        return
    _assert_no_action(test, result)


class ProvisionResponderTests(unittest.TestCase):
    def test_identity_accepts_old_profile_and_exact_responders(self):
        old = _provision_profile()
        env, target = provision.identity(old)
        self.assertNotIn("conversationResponder", old)
        self.assertNotIn("conversationResponder", env)
        self.assertNotIn("conversationResponder", target)
        self.assertEqual(target["locationId"], "location1")
        self.assertEqual(target["installationId"], "install1")
        self.assertEqual(target["companyId"], "owner")
        self.assertEqual(env["AD_TO_TEXT_LOCATION_ID"], "location1")
        for value in RESPONDERS:
            with self.subTest(responder=value):
                profile = _provision_profile(conversationResponder=value)
                env, target = provision.identity(profile)
                self.assertEqual(profile["conversationResponder"], value)
                self.assertNotIn("conversationResponder", env)
                self.assertNotIn("conversationResponder", target)

    def test_identity_rejects_invalid_responder_and_unknown_keys(self):
        for value in ("other", "", " native_ghl", "Native_GHL", None, True, 1,
                      ["native_ghl"], {"responder": "openclaw"}):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                provision.identity(_provision_profile(conversationResponder=value))
        for extra in ({"responder": "openclaw"}, {"unknownKey": True}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                provision.identity(_provision_profile(**extra))

    def test_identity_rejects_prefill_responder_and_keeps_existing_validation(self):
        provision.identity(_provision_profile(prefill={"offer": "Approved", "voice": "warm"}))
        for prefill in ({"conversationResponder": "openclaw"},
                        {"conversationResponder": "native_ghl"},
                        {"offer": "Approved", "conversationResponder": "openclaw"}):
            with self.subTest(prefill=prefill), self.assertRaises(ValueError):
                provision.identity(_provision_profile(prefill=prefill))
        for changes in (
            {"lines": []}, {"lines": ["12025550100"]},
            {"lines": ["+12025550100", "+12025550100"]}, {"locationId": ""},
            {"ownerSubject": "operator:api"},
            {"conversationResponder": "openclaw", "pilotOnly": False},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                provision.identity(_provision_profile(**changes))

    def test_provision_binding_writes_private_roundtrip_and_rejects_change(self):
        with tempfile.TemporaryDirectory() as directory:
            state = _make_private_dir(Path(directory).resolve() / "state")
            bound = _binding_scope()
            profile = _provision_profile(conversationResponder="openclaw")
            path = provision.write_responder_binding(state, profile, bound)
            self.assertEqual(path.name, "installation-responder.json")
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            _write_identity(state, bound)
            loaded = responder.load_installation_binding(state, bound)
            self.assertEqual(loaded["conversationResponder"], "openclaw")
            provision.write_responder_binding(state, profile, bound)
            with self.assertRaises(ValueError):
                provision.write_responder_binding(
                    state, _provision_profile(conversationResponder="native_ghl"), bound)
            old_state = _make_private_dir(Path(directory).resolve() / "old-state")
            provision.write_responder_binding(old_state, _provision_profile(), bound)
            _write_identity(old_state, bound)
            old = responder.load_installation_binding(old_state, bound)
            self.assertNotIn("conversationResponder", old)
            with self.assertRaises(InstallationBlocked):
                responder.require_native_install(old, bound)


class OwnerServiceRosterResponderTests(unittest.TestCase):
    def setUp(self):
        self.profile = _provision_profile()
        self.plan = {"tenantId": "tenant1", "installationId": "install1",
                     "requestedHost": "cc.example.test"}
        self.services = {key: self.profile[key] for key in
                         ("domain", "publicBase", "calendars", "permissionRevision")}
        self.who = {key: value for key, value in self.profile.items()
                    if key not in {*self.services, "tenantId", "installationId", "commandOrigin"}}

    def test_service_roster_accepts_responder_and_preserves_identity(self):
        self.assertEqual(owner_install.service_roster(self.plan, self.who, self.services), self.profile)
        for value in RESPONDERS:
            with self.subTest(responder=value):
                result = owner_install.service_roster(
                    self.plan, self.who, dict(self.services, conversationResponder=value))
                self.assertEqual(result, dict(self.profile, conversationResponder=value))
                for key in ("ownerSubject", "ownerChatId", "locationId", "installationId",
                            "tenantId", "companyId", "workspaceId", "lines"):
                    self.assertEqual(result[key], self.profile[key])
        approved = dict(self.services, conversationResponder="openclaw",
                        pilotEveryMessage=True, prefill={"offer": "Approved"})
        self.assertEqual(
            owner_install.service_roster(self.plan, self.who, approved),
            dict(self.profile, conversationResponder="openclaw", pilotEveryMessage=True,
                 prefill={"offer": "Approved"}))
        who_only = dict(self.who, conversationResponder="native_ghl")
        self.assertEqual(
            owner_install.service_roster(self.plan, who_only, self.services),
            dict(self.profile, conversationResponder="native_ghl"))
        self.assertEqual(
            owner_install.service_roster(
                self.plan, who_only, dict(self.services, conversationResponder="native_ghl")),
            dict(self.profile, conversationResponder="native_ghl"))

    def test_service_roster_rejects_invalid_conflicting_or_prefill_responder(self):
        for value in ("other", "", " native_ghl", None, True, 1, ["openclaw"]):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                owner_install.service_roster(
                    self.plan, self.who, dict(self.services, conversationResponder=value))
        with self.assertRaises(ValueError):
            owner_install.service_roster(
                self.plan, dict(self.who, conversationResponder="openclaw"),
                dict(self.services, conversationResponder="native_ghl"))
        with self.assertRaises(ValueError):
            owner_install.service_roster(
                self.plan, dict(self.who, conversationResponder="other"), self.services)
        with self.assertRaises(ValueError):
            owner_install.service_roster(
                self.plan, self.who,
                dict(self.services, prefill={"conversationResponder": "openclaw"}))
        with self.assertRaises(ValueError):
            owner_install.service_roster(
                self.plan, dict(self.who, prefill={"conversationResponder": "openclaw"}),
                self.services)
        with self.assertRaises(ValueError):
            owner_install.service_roster(
                self.plan, self.who, dict(self.services, unexpected=True))


class ResponderContractTests(unittest.TestCase):
    def test_constants_and_value_validators(self):
        self.assertEqual(responder.RESPONDERS, RESPONDERS)
        self.assertEqual(responder.EVIDENCE_SCHEMA, "ats.responder.evidence.v1")
        self.assertEqual(responder.RESULT_SCHEMA, "ats.responder.route.v1")
        self.assertEqual(responder.ACTION_SCHEMA, "ats.responder.route-action.v1")
        self.assertEqual(responder.BINDING_SCHEMA, "ats.responder-binding.v1")
        for value in RESPONDERS:
            with self.subTest(valid=value):
                responder.validate_responder(value)
                self.assertEqual(
                    responder.profile_responder({"conversationResponder": value}), value)
        for invalid in ("other", "", " native_ghl", None, True, 1, ["native_ghl"]):
            with self.subTest(invalid=repr(invalid)):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.validate_responder(invalid)
                with self.assertRaises(InstallationBlocked):
                    responder.profile_responder({"conversationResponder": invalid})
        self.assertIsNone(responder.profile_responder({}))
        self.assertIsNone(responder.profile_responder({"locationId": LOCATION}))

    def test_require_native_install_requires_explicit_native(self):
        responder.require_native_install({"conversationResponder": "native_ghl"})
        responder.require_native_install(
            {**_binding_scope(), "conversationResponder": "native_ghl"})
        for profile in ({}, {"locationId": LOCATION},
                        {"conversationResponder": "openclaw"},
                        {"conversationResponder": "crm_sender_pro"},
                        {"conversationResponder": "other"},
                        {"conversationResponder": ""},
                        {"conversationResponder": None}):
            with self.subTest(profile=profile), self.assertRaises(InstallationBlocked):
                responder.require_native_install(profile)


class ResponderRoutingTests(unittest.TestCase):
    def test_native_route_after_authenticated_claim(self):
        job, event, evidence, claim = _scenario("native_ghl")
        result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
        _assert_routed(self, result, "native_ghl",
                       {"type": "native_ghl_conversation_ai", "agentId": "agent-native-1"})
        none_evidence = _routing_evidence(
            "native_ghl", owner="none", active_agent=None,
            agents=[_agent("native_ghl", "agent-none-1")])
        none_result = responder.resolve(
            _routing_job(), _routing_event(owner="none"), none_evidence, _routing_claim(),
            now_ms=NOW_MS)
        _assert_routed(self, none_result, "native_ghl",
                       {"type": "native_ghl_conversation_ai", "agentId": "agent-none-1"})

    def test_openclaw_requires_handoff_instead_of_native_assignment(self):
        job, event, evidence, claim = _scenario("openclaw")
        with self.assertRaises(InstallationBlocked):
            responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)

    def test_crm_sender_pro_observes_existing_mapping_without_assigning(self):
        job, event, evidence, claim = _scenario("crm_sender_pro")
        active = "agent-existing"
        evidence["agents"] = [_agent("crm_sender_pro", active)]
        evidence["ownership"]["activeAgentId"] = active
        event["activeAgentId"] = active
        for mapping in ({"decision":"contact_tag", "tagId":"tag-fixture-42"},
                        {"decision":"contact_tag", "tagId":"tag-fixture-99"},
                        {"decision":"default_ai", "defaultAiId":active}):
            with self.subTest(decision=mapping):
                evidence["crm_sender_pro"] = dict(mapping,status="active")
                result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
                _assert_no_action(self, result, "record-only")
                with self.assertRaises(InstallationBlocked):
                    responder.route_action(job, event, evidence, claim, now_ms=NOW_MS)

    def test_aliases_and_route_action_are_available(self):
        job, event, evidence, claim = _scenario("native_ghl")
        result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
        for name in ("resolve_responder", "resolve_route"):
            alias = getattr(responder, name)
            self.assertTrue(callable(alias), name)
            self.assertEqual(alias(job, event, evidence, claim, now_ms=NOW_MS), result)
        self.assertTrue(callable(responder.route_action))

    def test_missing_claim_returns_review_authenticated_claim_required(self):
        job, event, evidence, _ = _scenario("native_ghl")
        for result in (
            responder.resolve(job, event, evidence, now_ms=NOW_MS),
            responder.resolve(job, event, evidence, None, now_ms=NOW_MS),
        ):
            self.assertEqual(result.get("decision"), "review")
            self.assertEqual(result.get("reason"), "authenticated-claim-required")
            self.assertNotIn("action", result)

    def test_invalid_or_mismatched_claim_blocked(self):
        job, event, evidence, _ = _scenario("native_ghl")
        invalid_claims = [
            {}, _routing_claim(authenticated=False), _routing_claim(authenticated=1),
            _routing_claim(decision="review"), _routing_claim(decision=None),
            _routing_claim(locationId="other-location"),
            _routing_claim(installationId="other-installation"),
            _routing_claim(campaignId="other-campaign"),
            _routing_claim(revision=REVISION + 1),
            _routing_claim(receivingLine="+12025550199"),
            _routing_claim(contactId="other-contact"),
            _routing_claim(conversationId="other-conversation"),
            _routing_claim(messageId="other-message"),
        ]
        for key in ("authenticated", "decision", "locationId", "installationId",
                    "campaignId", "revision", "receivingLine", "contactId",
                    "conversationId", "messageId"):
            missing = _routing_claim()
            missing.pop(key)
            invalid_claims.append(missing)
        for claim in invalid_claims:
            with self.subTest(claim=claim), self.assertRaises(InstallationBlocked):
                responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)

    def test_evidence_scope_binding_mismatch_blocked(self):
        job, event, evidence, claim = _scenario("native_ghl")
        mutations = {
            "scope.locationId": lambda e: e["scope"].update(locationId="other-location"),
            "scope.installationId": lambda e: e["scope"].update(installationId="other-installation"),
            "scope.campaignId": lambda e: e["scope"].update(campaignId="other-campaign"),
            "scope.revision": lambda e: e["scope"].update(revision=REVISION + 1),
            "scope.receivingLine": lambda e: e["scope"].update(receivingLine="+12025550199"),
            "scope.contactId": lambda e: e["scope"].update(contactId="other-contact"),
            "scope.conversationId": lambda e: e["scope"].update(conversationId="other-conversation"),
            "installation.locationId": lambda e: e["installation"].update(locationId="other-location"),
            "installation.installationId": lambda e: e["installation"].update(
                installationId="other-installation"),
            "ownership.locationId": lambda e: e["ownership"].update(locationId="other-location"),
            "ownership.contactId": lambda e: e["ownership"].update(contactId="other-contact"),
            "ownership.conversationId": lambda e: e["ownership"].update(
                conversationId="other-conversation"),
            "ownership.receivingNumber": lambda e: e["ownership"].update(
                receivingNumber="+12025550199"),
        }
        for name, mutate in mutations.items():
            changed = copy.deepcopy(evidence)
            mutate(changed)
            with self.subTest(field=name), self.assertRaises(InstallationBlocked):
                responder.resolve(job, event, changed, claim, now_ms=NOW_MS)

    def test_permission_and_event_booleans_must_match_and_be_exact(self):
        job, event, evidence, claim = _scenario("native_ghl")
        cases = []
        for field in ("replyPermitted", "suppressed", "optOut"):
            other = not event[field]
            changed_event = _routing_event(**{field: other})
            cases.append((f"event {field} mismatch", changed_event, copy.deepcopy(evidence)))
        changed_permission = copy.deepcopy(evidence)
        changed_permission["permission"]["suppressed"] = True
        cases.append(("permission suppressed mismatch", _routing_event(),
                      changed_permission))
        extra_permission = copy.deepcopy(evidence)
        extra_permission["permission"]["extra"] = False
        cases.append(("permission extra key", _routing_event(), extra_permission))
        non_bool = copy.deepcopy(evidence)
        non_bool["permission"]["replyPermitted"] = 1
        cases.append(("permission non-boolean", _routing_event(), non_bool))
        non_bool_event = _routing_event(suppressed=0)
        cases.append(("event non-boolean", non_bool_event, copy.deepcopy(evidence)))
        for name, changed_event, changed_evidence in cases:
            with self.subTest(case=name), self.assertRaises(InstallationBlocked):
                responder.resolve(job, changed_event, changed_evidence, claim, now_ms=NOW_MS)

    def test_event_owner_or_active_agent_conflict_blocked(self):
        job, event, evidence, claim = _scenario("native_ghl")
        for changed in (_routing_event(owner="human"), _routing_event(owner="openclaw"),
                        _routing_event(owner="native_ghl", activeAgentId="agent-other")):
            with self.subTest(event=changed), self.assertRaises(InstallationBlocked):
                responder.resolve(job, changed, evidence, claim, now_ms=NOW_MS)
        matching = _routing_event(owner="native_ghl", activeAgentId="agent-native-1")
        result = responder.resolve(job, matching, evidence, claim, now_ms=NOW_MS)
        _assert_routed(self, result, "native_ghl",
                       {"type": "native_ghl_conversation_ai", "agentId": "agent-native-1"})

    def test_human_ownership_returns_record_only_no_action(self):
        for configured in ("native_ghl", "openclaw"):
            with self.subTest(responder=configured):
                job, event, evidence, claim = _scenario(configured)
                event = _routing_event(owner="human")
                evidence["ownership"]["owner"] = "human"
                evidence["ownership"].pop("activeAgentId", None)
                result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
                _assert_no_action(self, result, "record-only")

    def test_suppressed_opt_out_or_permission_denied_returns_record_only(self):
        job, event, evidence, claim = _scenario("native_ghl")
        for changes in ({"suppressed": True}, {"optOut": True}, {"replyPermitted": False}):
            with self.subTest(changes=changes):
                changed_event = _routing_event(**changes)
                changed_evidence = copy.deepcopy(evidence)
                changed_evidence["permission"].update(changes)
                result = responder.resolve(
                    job, changed_event, changed_evidence, claim, now_ms=NOW_MS)
                _assert_no_action(self, result, "record-only")

    def test_conflicting_active_responder_returns_review(self):
        job, event, evidence, claim = _scenario("openclaw")
        event = _routing_event(owner="other-bot")
        evidence["ownership"]["owner"] = "other-bot"
        result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
        self.assertEqual(result.get("decision"), "review")
        self.assertEqual(result.get("reason"), "conflicting-active-responder")
        self.assertNotIn("action", result)
        evidence = _routing_evidence(
            "openclaw", owner="native_ghl", active_agent="agent-native-1",
            agents=[_agent("native_ghl", "agent-native-1")])
        event = _routing_event(owner="native_ghl", activeAgentId="agent-native-1")
        result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
        self.assertEqual(result.get("decision"), "review")
        self.assertEqual(result.get("reason"), "conflicting-active-responder")
        self.assertNotIn("action", result)

    def test_paused_native_agent_returns_review_agent_paused(self):
        job = _routing_job()
        claim = _routing_claim()
        event = _routing_event(owner="native_ghl")
        cases = [("paused", _MISSING), ("active", "off"),
                 ("active", "suggestive"), ("active", "paused")]
        for status, mode in cases:
            with self.subTest(status=status, mode=mode):
                agent = _agent("native_ghl", "agent-native-1", status=status, mode=mode)
                evidence = _routing_evidence("native_ghl", agents=[agent])
                result = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
                self.assertEqual(result.get("decision"), "review")
                self.assertEqual(result.get("reason"), "agent-paused")
                self.assertNotIn("action", result)

    def test_missing_native_identity_or_agent_record_blocked(self):
        job = _routing_job()
        claim = _routing_claim()
        cases = [
            _routing_evidence("native_ghl", active_agent=None, agents=[]),
            _routing_evidence("native_ghl", active_agent="agent-missing",
                              agents=[_agent("native_ghl", "agent-native-1")]),
            _routing_evidence("native_ghl", owner="none", active_agent=None, agents=[]),
            _routing_evidence("native_ghl", active_agent="agent-native-1",
                              agents=[_agent("openclaw", "agent-native-1")]),
        ]
        for evidence in cases:
            event = _routing_event(owner=evidence["ownership"]["owner"])
            with self.subTest(evidence=evidence["ownership"]), self.assertRaises(InstallationBlocked):
                responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)

    def test_duplicate_agent_id_or_multiple_active_native_blocked(self):
        job = _routing_job()
        claim = _routing_claim()
        event = _routing_event(owner="none")
        cases = [
            [_agent("native_ghl", "agent-native-1"), _agent("native_ghl", "agent-native-1")],
            [_agent("native_ghl", "agent-native-1"), _agent("native_ghl", "agent-native-2")],
        ]
        for agents in cases:
            with self.subTest(agents=agents):
                evidence = _routing_evidence(
                    "native_ghl", owner="none", active_agent=None, agents=agents)
                with self.assertRaises(InstallationBlocked):
                    responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)

    def test_stale_or_missing_evidence_blocked(self):
        job, event, evidence, claim = _scenario("native_ghl")
        with self.assertRaises(InstallationBlocked):
            responder.resolve(job, event, None, claim, now_ms=NOW_MS)
        for key in ("schema", "observedAtMs", "evidenceRef", "scope", "installation",
                    "ownership", "permission", "agents"):
            changed = copy.deepcopy(evidence)
            changed.pop(key)
            with self.subTest(missing=key), self.assertRaises(InstallationBlocked):
                responder.resolve(job, event, changed, claim, now_ms=NOW_MS)
        wrong_schema = copy.deepcopy(evidence)
        wrong_schema["schema"] = "ats.responder.evidence.v2"
        with self.assertRaises(InstallationBlocked):
            responder.resolve(job, event, wrong_schema, claim, now_ms=NOW_MS)
        stale = copy.deepcopy(evidence)
        stale["observedAtMs"] = NOW_MS - 121_000
        with self.assertRaises(InstallationBlocked):
            responder.resolve(job, event, stale, claim, now_ms=NOW_MS)
        fresh = copy.deepcopy(evidence)
        fresh["observedAtMs"] = NOW_MS - 119_000
        result = responder.resolve(job, event, fresh, claim, now_ms=NOW_MS)
        _assert_routed(self, result, "native_ghl",
                       {"type": "native_ghl_conversation_ai", "agentId": "agent-native-1"})

    def test_conflicting_responder_sections_fail_closed(self):
        job = _routing_job()
        claim = _routing_claim()
        event = _routing_event(owner="none")
        evidence = _routing_evidence(
            "native_ghl", owner="none", active_agent=None,
            agents=[_agent("native_ghl", "agent-native-1")])
        evidence["openclaw"] = {
            "playbookRef": "playbook-fixture-1", "hook": "hook-fixture-1", "status": "active",
        }
        with self.assertRaises(InstallationBlocked):
            responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)

    def test_provider_ignored_but_explicit_responder_conflicts_blocked(self):
        job, event, evidence, claim = _scenario("native_ghl")
        baseline = responder.resolve(job, event, evidence, claim, now_ms=NOW_MS)
        changed_job = {**job, "conversationResponder": "openclaw", "responder": "openclaw",
                       "runtime": "openclaw", "phoneProvider": "other-carrier"}
        changed_event = {**event, "conversationResponder": "openclaw",
                         "responder": "openclaw", "phoneProvider": "other-carrier"}
        changed_evidence = {**evidence, "phoneProvider": "other-carrier",
                            "carrier": "other-carrier", "smsProvider": "other-sms"}
        with self.assertRaises(InstallationBlocked):
            responder.resolve(changed_job, event, changed_evidence, claim, now_ms=NOW_MS)
        with self.assertRaises(InstallationBlocked):
            responder.resolve(job, changed_event, changed_evidence, claim, now_ms=NOW_MS)
        changed = responder.resolve(
            dict(job, phoneProvider="other-carrier"), dict(event, phoneProvider="other-carrier"),
            changed_evidence, claim, now_ms=NOW_MS)
        self.assertEqual(changed, baseline)
        _assert_routed(self, changed, "native_ghl",
                       {"type": "native_ghl_conversation_ai", "agentId": "agent-native-1"})

    def test_openclaw_missing_or_paused_section_fails_closed(self):
        job, event, evidence, claim = _scenario("openclaw")
        missing = copy.deepcopy(evidence)
        missing.pop("openclaw")
        _assert_blocked_or_no_route(
            self, lambda: responder.resolve(job, event, missing, claim, now_ms=NOW_MS))
        paused = copy.deepcopy(evidence)
        paused["openclaw"]["status"] = "paused"
        result = responder.resolve(job, event, paused, claim, now_ms=NOW_MS)
        _assert_no_action(self, result)

    def test_crm_sender_pro_missing_or_invalid_choice_no_fallback(self):
        job, event, evidence, claim = _scenario("crm_sender_pro")
        sections = [
            {"decision": "contact_tag", "status": "active"},
            {"decision": "contact_tag", "status": "active", "tagId": ""},
            {"decision": "default_ai", "status": "active"},
            {"status": "active", "tagId": "tag-fixture-42",
             "defaultAiId": "default-ai-fixture-7"},
            {"decision": "other", "status": "active", "tagId": "tag-fixture-42",
             "defaultAiId": "default-ai-fixture-7"},
        ]
        for section in sections:
            with self.subTest(section=section):
                changed = copy.deepcopy(evidence)
                changed["crm_sender_pro"] = section
                _assert_blocked_or_no_route(
                    self, lambda c=changed: responder.resolve(
                        job, event, c, claim, now_ms=NOW_MS))

    def test_crm_sender_pro_paused_tag_or_default_no_action(self):
        job, event, evidence, claim = _scenario("crm_sender_pro")
        for section in (
            {"decision": "contact_tag", "status": "paused", "tagId": "tag-fixture-42"},
            {"decision": "default_ai", "status": "paused",
             "defaultAiId": "default-ai-fixture-7"},
        ):
            with self.subTest(section=section):
                changed = copy.deepcopy(evidence)
                changed["crm_sender_pro"] = section
                result = responder.resolve(job, event, changed, claim, now_ms=NOW_MS)
                _assert_no_action(self, result)


class InstallationBindingTests(unittest.TestCase):
    def test_load_binding_accepts_old_and_all_responders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            old = _state_dir(root, "old")
            responder.load_installation_binding(old)
            responder.load_installation_binding(old, scope=_binding_scope())
            for index, value in enumerate(RESPONDERS):
                with self.subTest(responder=value):
                    state = _state_dir(root, f"state-{index}", responder_value=value)
                    responder.load_installation_binding(state)
                    responder.load_installation_binding(state, scope=_binding_scope())

    def test_load_binding_rejects_invalid_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cases = []
            for index, value in enumerate(("other", "", " native_ghl", None, True, 1,
                                           ["native_ghl"])):
                cases.append((f"responder-{index}", {"responder_value": value}))
            cases.extend([
                ("schema", {"schema": "ats.responder-binding.v2"}),
                ("binding-scope-mismatch",
                 {"binding_scope": _binding_scope(locationId="other-location")}),
                ("extra-key", {"extra": {"extra": True}}),
                ("scope-extra-key",
                 {"binding_scope": _binding_scope(extra="unexpected")}),
                ("scope-missing-key",
                 {"binding_scope": {key: value for key, value in _binding_scope().items()
                                    if key != "workspaceId"}}),
                ("identity-extra-key", {"scope": _binding_scope(extra="unexpected")}),
                ("identity-missing-key",
                 {"scope": {key: value for key, value in _binding_scope().items()
                            if key != "workspaceId"}}),
            ])
            for index, (name, options) in enumerate(cases):
                state = _state_dir(root, f"bad-{index}", **options)
                with self.subTest(case=name):
                    with self.assertRaises((InstallationBlocked, ValueError)):
                        responder.load_installation_binding(state)
            valid = _state_dir(root, "valid-for-scope-arg", responder_value="native_ghl")
            with self.subTest(case="scope-arg-mismatch"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(
                        valid, scope=_binding_scope(locationId="other-location"))

    def test_load_binding_rejects_unsafe_files_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            missing_binding = _state_dir(root, "missing-binding", binding=False)
            with self.subTest(case="missing-binding-file"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(missing_binding)
            with self.subTest(case="missing-state-dir"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(root / "does-not-exist")
            missing_identity = _state_dir(
                root, "missing-identity", identity=False, responder_value="native_ghl")
            with self.subTest(case="missing-identity"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(missing_identity)
            wrong_file_mode = _state_dir(root, "wrong-file-mode", responder_value="native_ghl")
            (wrong_file_mode / "installation-responder.json").chmod(0o644)
            with self.subTest(case="wrong-file-mode"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(wrong_file_mode)
            wrong_dir_mode = _state_dir(root, "wrong-dir-mode", responder_value="native_ghl")
            wrong_dir_mode.chmod(0o755)
            with self.subTest(case="wrong-dir-mode"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(wrong_dir_mode)
            symlink_state = _make_private_dir(root / "symlink-binding")
            _write_identity(symlink_state)
            real_binding = _write_private(
                root / "real-binding.json",
                {"schema": "ats.responder-binding.v1", "scope": _binding_scope(),
                 "conversationResponder": "native_ghl"})
            (symlink_state / "installation-responder.json").symlink_to(real_binding)
            with self.subTest(case="symlink-binding"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(symlink_state)
            symlink_identity_state = _make_private_dir(root / "symlink-identity")
            real_identity = _write_private(root / "real-identity.json", _binding_scope())
            (symlink_identity_state / "identity.json").symlink_to(real_identity)
            _write_binding(symlink_identity_state, responder_value="native_ghl")
            with self.subTest(case="symlink-identity"):
                with self.assertRaises((InstallationBlocked, ValueError)):
                    responder.load_installation_binding(symlink_identity_state)


class NativeInstallGateTests(unittest.TestCase):
    def _blocked_install(self, env, job=None, *, clear=False):
        with patch.dict(os.environ, env, clear=clear), \
                patch.object(crm, "HighLevel", side_effect=AssertionError("HighLevel touched")) as api, \
                patch.object(crm, "managed_client", side_effect=AssertionError("managed_client touched")) as managed, \
                patch.object(crm, "open_journal", side_effect=AssertionError("open_journal touched")) as journal:
            with self.assertRaises(crm.InstallationBlocked) as caught:
                crm.install(job or _example_job(), FRAGMENT, Path("/unused"),
                            lambda *args, **kwargs: None)
            api.assert_not_called()
            managed.assert_not_called()
            journal.assert_not_called()
        return caught.exception

    def _assert_explicit_absence(self, error):
        text = str(error).strip().casefold()
        self.assertTrue(text)
        self.assertTrue(any(word in text for word in (
            "missing", "absent", "not found", "required", "binding", "responder",
            "state", "native", "profile", "trusted", "installation")), text)

    def test_install_plan_allows_example_and_forces_native_runtime(self):
        with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": GUARD}):
            chosen = crm.plan.install_plan(_example_job(), FRAGMENT)
        self.assertEqual(chosen["runtime"], "native_ghl")
        self.assertEqual(chosen["locationId"], LOCATION)
        self.assertEqual(chosen["installationId"], INSTALLATION)
        self.assertEqual(chosen["guard"], GUARD)

    def test_install_plan_rejects_untrusted_responder_and_non_native_runtime(self):
        def mutate(change):
            job = _example_job()
            change(job)
            return job
        cases = {
            "job conversationResponder openclaw":
                mutate(lambda job: job.update(conversationResponder="openclaw")),
            "job conversationResponder native":
                mutate(lambda job: job.update(conversationResponder="native_ghl")),
            "answers conversationResponder":
                mutate(lambda job: job["answers"].update(conversationResponder="openclaw")),
            "answers prefill conversationResponder":
                mutate(lambda job: job["answers"].update(
                    prefill={"conversationResponder": "openclaw"})),
            "job runtime openclaw":
                mutate(lambda job: job.update(runtime="openclaw")),
            "job runtime crm_sender_pro":
                mutate(lambda job: job.update(runtime="crm_sender_pro")),
            "answers runtime openclaw":
                mutate(lambda job: job["answers"].update(runtime="openclaw")),
        }
        with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": GUARD}):
            for name, job in cases.items():
                with self.subTest(case=name), self.assertRaises(crm.InstallationBlocked):
                    crm.plan.install_plan(job, FRAGMENT)

    def test_install_rejects_non_native_binding_before_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for value in ("openclaw", "crm_sender_pro"):
                with self.subTest(responder=value):
                    state = _state_dir(root, f"state-{value}", responder_value=value)
                    error = self._blocked_install({
                        "AD_TO_TEXT_CRM_STATE_DIR": str(state), "AD_TO_TEXT_GUARD_URL": GUARD,
                    })
                    self.assertTrue(str(error).strip())

    def test_install_rejects_missing_old_or_untrusted_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            missing = _state_dir(root, "missing-binding", binding=False)
            with self.subTest(case="missing-binding-file"):
                error = self._blocked_install({
                    "AD_TO_TEXT_CRM_STATE_DIR": str(missing), "AD_TO_TEXT_GUARD_URL": GUARD,
                })
                self._assert_explicit_absence(error)
            with self.subTest(case="missing-state-dir-env"):
                error = self._blocked_install({"AD_TO_TEXT_GUARD_URL": GUARD}, clear=True)
                self._assert_explicit_absence(error)
            old = _state_dir(root, "old-binding")
            with self.subTest(case="old-binding-without-responder"):
                error = self._blocked_install({
                    "AD_TO_TEXT_CRM_STATE_DIR": str(old), "AD_TO_TEXT_GUARD_URL": GUARD,
                })
                self._assert_explicit_absence(error)
            openclaw_state = _state_dir(root, "openclaw-binding", responder_value="openclaw")
            env = {"AD_TO_TEXT_CRM_STATE_DIR": str(openclaw_state), "AD_TO_TEXT_GUARD_URL": GUARD}
            job_trusted = _example_job()
            job_trusted["conversationResponder"] = "openclaw"
            with self.subTest(case="job-responder-label"):
                error = self._blocked_install(env, job_trusted)
                self.assertTrue(str(error).strip())
            job_answers = _example_job()
            job_answers["answers"]["conversationResponder"] = "openclaw"
            with self.subTest(case="answers-responder-label"):
                error = self._blocked_install(env, job_answers)
                self.assertTrue(str(error).strip())
            job_prefill = _example_job()
            job_prefill["answers"]["prefill"] = {"conversationResponder": "openclaw"}
            with self.subTest(case="answers-prefill-responder"):
                error = self._blocked_install(env, job_prefill)
                self.assertTrue(str(error).strip())

    def test_install_native_binding_passes_responder_gate(self):
        class GateReached(RuntimeError):
            pass
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = _state_dir(root, "native-binding", responder_value="native_ghl")
            env = {"AD_TO_TEXT_CRM_STATE_DIR": str(state), "AD_TO_TEXT_GUARD_URL": GUARD}
            with patch.dict(os.environ, env), \
                    patch.object(crm, "HighLevel", side_effect=GateReached("reached")) as api, \
                    patch.object(crm, "managed_client", side_effect=GateReached("reached")) as managed, \
                    patch.object(crm, "open_journal", side_effect=GateReached("reached")) as journal:
                with self.assertRaises(GateReached):
                    crm.install(_example_job(), FRAGMENT, Path("/unused"),
                                lambda *args, **kwargs: None)
                self.assertTrue(api.called or managed.called or journal.called)

    def test_native_release_gate_requires_native_binding_and_approved_translation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            native = _state_dir(root, "native-gate", responder_value="native_ghl")
            job = _example_job()
            with patch.dict(os.environ, {"AD_TO_TEXT_CRM_STATE_DIR": str(native)}):
                self.assertEqual(crm._require_native_install_responder(job, job), "native_ghl")
                for change in ({"nativeTranslation": False},
                               {"nativeTranslation": "true"},
                               {"plan": False},
                               {"crmWrites": False}):
                    changed = {**job, "approvals": {**job["approvals"], **change}}
                    with self.subTest(change=change), self.assertRaises(crm.InstallationBlocked):
                        crm._require_native_install_responder(changed, job)
            openclaw = _state_dir(root, "openclaw-gate", responder_value="openclaw")
            with patch.dict(os.environ, {"AD_TO_TEXT_CRM_STATE_DIR": str(openclaw)}), \
                    self.assertRaises(crm.InstallationBlocked):
                crm._require_native_install_responder(job, job)


if __name__ == "__main__":
    unittest.main()
