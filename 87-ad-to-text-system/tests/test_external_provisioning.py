"""Offline contract tests for external responder provisioning.

Synthetic fixtures only. No network, provider, browser, credential, external
path or real installation is used.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import crm
import crm.activation
import crm.captured
import crm.plan
import crm.provider
import crm.publication
import crm.routes
import crm.skill44
import creative
import notices
import render
import worker
from crm.journal import InstallationBlocked, digest
from crm.managed import ManagedClient

RESPONDERS = ("openclaw", "crm_sender_pro")
ORIGIN = "https://cc.example.test"
TENANT = "tenant-external-fixture"
COMPANY = "company-external-fixture"
WORKSPACE = "workspace-external-fixture"
INSTALLATION = "installation-external-fixture"
LOCATION = "location-external-fixture"
CAMPAIGN = "campaign-external-fixture"
REVISION = 3
PERMISSION = "grant-external-fixture"
LINE = "+12025550126"
CONTACT = "contact-external-fixture"
CONVERSATION = "conversation-external-fixture"
MESSAGE = "message-external-fixture"
FRAGMENT = "<section><a>Text Me Now</a></section>"
GUARD_URL = "https://private.example.test/v1/guard"
FENCE = "12345678-1234-5678-1234-567812345678"

IDENTITY_FIELDS = ("companyId", "workspaceId", "locationId", "campaignId", "revision")
RESPONDER_SCOPE_FIELDS = (
    "origin", "tenantId", "companyId", "installationId", "workspaceId", "locationId",
)
EXTERNAL_BINDING_ORDER = (
    "funnelId", "funnelFolderId", "pageId", "stepId", "conversationResponder",
    "responderDigest", "workflowId", "url", "pageContentDigest", "workflowDigest",
    "skill44Receipt", "workflowApi", "workflowDriver",
)
FORBIDDEN_EXTERNAL_BINDING_KEYS = ("agentId", "agentName", "translationReceipt")
NATIVE_PLAN_KEYS = {
    "companyId", "workspaceId", "locationId", "campaignId", "revision",
    "runId", "fence", "name", "folder", "prefix", "number", "visitScope",
    "registration", "guard", "pilot", "pilotEveryMessage", "installationId",
    "permissionRevision", "url", "formIds", "goal", "goalFields", "reentry",
    "repeatCooldownHours", "runtime", "owner", "backupOwner",
    "handoffMinutes", "founder", "offer", "personality", "prompt",
    "fragmentDigest", "knowledgeVersion", "publish",
}


def _private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path


def _write_private(path, data):
    path = Path(path)
    path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    path.chmod(0o600)
    return path


def _responder_scope(**changes):
    scope = {
        "origin": ORIGIN, "tenantId": TENANT, "companyId": COMPANY,
        "installationId": INSTALLATION, "workspaceId": WORKSPACE,
        "locationId": LOCATION,
    }
    scope.update(changes)
    return scope


def _binding_record(responder="openclaw", *, scope=None):
    return {
        "schema": "ats.responder-binding.v1",
        "scope": dict(_responder_scope() if scope is None else scope),
        "conversationResponder": responder,
    }


def _make_state(parent, name="state", *, responder="openclaw", record=None,
                identity=True, binding=True, identity_scope=None, binding_scope=None):
    state = _private_dir(Path(parent).resolve() / name)
    if identity:
        _write_private(state / "identity.json",
                       _responder_scope() if identity_scope is None else identity_scope)
    if binding:
        data = _binding_record(responder, scope=binding_scope) if record is None else record
        _write_private(state / "installation-responder.json", data)
    return state


def _state_env(state):
    return {
        "AD_TO_TEXT_CRM_STATE_DIR": str(state),
        "AD_TO_TEXT_GUARD_URL": GUARD_URL,
    }


def _full_identity_env(state):
    return {
        "CC_PUBLIC_URL": ORIGIN,
        "AD_TO_TEXT_TENANT_ID": TENANT,
        "AD_TO_TEXT_COMPANY_ID": COMPANY,
        "AD_TO_TEXT_INSTALLATION_ID": INSTALLATION,
        "AD_TO_TEXT_WORKSPACE_ID": WORKSPACE,
        "AD_TO_TEXT_LOCATION_ID": LOCATION,
        "AD_TO_TEXT_CRM_PERMISSION_REVISION": PERMISSION,
        "AD_TO_TEXT_CRM_STATE_DIR": str(state),
        "AD_TO_TEXT_GUARD_URL": GUARD_URL,
    }


def _answers(goal="book"):
    data = {
        "offer": "A review", "line": LINE, "reply": "How can I help?",
        "voice": "warm", "objection": "gentle", "owner": "owner-one",
        "backupOwner": "owner-two", "founder": "Test owner",
        "facts": "An appointment", "timeZone": "America/New_York",
        "calendarId": "calendar-one", "domain": "client.example.test",
        "path": "/review", "nextStep": "Book the approved appointment",
        "paymentSource": "irrelevant",
    }
    return data


def _base_job(goal="book", **changes):
    job = {
        "companyId": COMPANY, "workspaceId": WORKSPACE, "locationId": LOCATION,
        "campaignId": CAMPAIGN, "revision": REVISION, "goal": goal,
        "number": LINE, "pilotOnly": True, "installationId": INSTALLATION,
        "permissionRevision": PERMISSION, "prefix": "EXT7",
        "publicBase": "https://register.example.test/api/ad-to-text",
        "visitScope": "visit-scope-fixture",
        "origin": ORIGIN, "commandOrigin": ORIGIN, "tenantId": TENANT,
        "answers": _answers(goal),
    }
    job.update(changes)
    return job


def _external_job(responder="openclaw", *, record=None, **changes):
    binding = _binding_record(responder) if record is None else record
    selected = {
        "approvals": {
            "plan": True, "crmWrites": True, "publish": True,
            "nativeTranslation": False,
        },
        "conversationResponder": responder,
        "responderDigest": digest(binding),
    }
    selected.update(changes)
    return _base_job(**selected)


def _native_job(**changes):
    selected = {
        "approvals": {"plan": True, "crmWrites": True, "nativeTranslation": True},
    }
    selected.update(changes)
    return _base_job(**selected)


def _native_plan(**changes):
    with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": GUARD_URL}):
        return crm.plan.install_plan(_native_job(**changes), FRAGMENT)


def _external_plan(state, responder="openclaw", **job_changes):
    job = _external_job(responder, **job_changes)
    with patch.dict(os.environ, _state_env(state)):
        plan = crm.plan.install_plan(job, FRAGMENT)
    return plan, job


def _identity_scope(value):
    return {key: value[key] for key in IDENTITY_FIELDS}


def _guard(plan, *, runtime="native_ghl"):
    return {
        "scope": _identity_scope(plan),
        "url": plan["guard"],
        "pilot": plan["pilot"],
        "method": "POST",
        "credentialSource": "managed-connection",
        "connectionRef": "credential-reference-fixture",
        "decisionField": "fixture.decision",
        "responseCampaignField": "fixture.campaign",
        "responseRevisionField": "fixture.revision",
        "onFailure": "stop",
        "messageFields": {
            "contactId": "fixture.contact",
            "messageId": "fixture.message",
            "conversationId": "fixture.conversation",
        },
        "evidenceRef": "guard-evidence-fixture",
        "contactLock": True,
        "enforcedBeforeAssignment": True,
        "runtime": runtime,
        "competingResponder": False,
    }


def _capture(plan, *, guard_style="simple", nodes_extra=None):
    attributes = {
        "GUARD_URL": "$ATS.GUARD_URL",
        "GUARD_BODY": "$ATS.GUARD_BODY",
        "CONNECTION_REF": "$ATS.CONNECTION_REF",
    }
    if guard_style == "realistic":
        attributes = {
            "url": "$ATS.GUARD_URL",
            "method": "POST",
            "connectionRef": "$ATS.CONNECTION_REF",
            "body": {
                "contentType": "application/json",
                "rawData": "$ATS.GUARD_BODY",
                "keyValueData": [],
            },
            "headers": [],
            "authorization": {"type": "NONE", "data": None},
            "saveResponse": True,
        }
    nodes = {
        "guard": {
            "type": "custom_webhook",
            "name": "ATS Guard",
            "attributes": attributes,
        },
        "end": {"type": "end", "attributes": {}},
    }
    if nodes_extra:
        nodes.update(nodes_extra)
    return {
        "schema": "ats.ghl.workflow-capture.v1",
        "scope": _identity_scope(plan),
        "locationId": plan["locationId"],
        "offer": plan["offer"],
        "version": "managed",
        "graphEvidence": "capture-evidence-fixture",
        "authorizationBoundary": "trusted-atomic-claim",
        "openingMode": "assignment-owned",
        "guardCredentialSource": "managed-connection",
        "terminalType": "end",
        "nodes": nodes,
        "trigger": copy.deepcopy(crm.skill44.TRIGGER),
        "semantics": {
            "triggerChannel": "SMS", "triggerDirection": "inbound",
            "prefixFilter": "contains", "allowedDecision": "claimed",
            "otherDecisions": "stop", "assignmentStatus": "Active",
            "onTimeout": "stop", "guardMethod": "POST",
            "attribution": "silent", "comparison": "equals",
        },
    }


def _skill44_proof(plan, folder_id="workflow-folder-fixture"):
    return {
        "scope": _identity_scope(plan),
        "line": plan["number"],
        "prefix": plan["prefix"],
        "formIds": [],
        "guardDominatesAssignment": True,
        "soleRoute": True,
        "captureEvidenceRef": "capture-evidence-fixture",
        "folderEvidenceRef": "folder-evidence-fixture",
        "workflowFolderName": plan["folder"],
        "workflowFolderId": folder_id,
    }


def _external_bindings(plan, responder, responder_digest, **changes):
    bindings = {
        "funnelId": "funnel-fixture-1",
        "funnelFolderId": "funnel-folder-fixture-1",
        "pageId": "page-fixture-1",
        "stepId": "step-fixture-1",
        "conversationResponder": responder,
        "responderDigest": responder_digest,
        "workflowId": "workflow-fixture-1",
        "url": plan["url"],
        "pageContentDigest": hashlib.sha256(FRAGMENT.encode()).hexdigest(),
        "workflowDigest": "b" * 64,
        "skill44Receipt": "c" * 64,
        "workflowApi": "managed",
        "workflowDriver": "skill44-draft",
    }
    bindings.update(changes)
    return bindings


def _capture_rendered_guard_body(plan, guard):
    return crm.routes.guard_contract(plan, guard)


class FakeExternalClient:
    """Minimal public interface consumed by crm.skill44 external helpers."""

    def __init__(self, plan, guard, capture, *, folder_id="workflow-folder-fixture"):
        self.scope = _identity_scope(plan)
        self.location = plan["locationId"]
        self.location_name = "Synthetic workspace"
        self.origin = "https://app.gohighlevel.com"
        self.routes = {
            "installationId": plan["installationId"],
            "permissionRevision": plan["permissionRevision"],
            "connectionRef": guard["connectionRef"],
            "agentApi": "managed",
            "agentActionsApi": "managed",
            "workflowApi": "managed",
            "workflowDriver": "skill44-draft",
        }
        self.profile = {"permissionRevision": plan["permissionRevision"]}
        self.guard = guard
        self.capture = capture
        self.folder_id = folder_id
        self.proof = _skill44_proof(plan, folder_id)
        self.workflow_capture_calls = []
        self.graph_calls = []

    def _section(self, name):
        if name == "guard":
            return copy.deepcopy(self.guard)
        if name == "skill44":
            return copy.deepcopy(self.proof)
        if name == "workflowCapture":
            return copy.deepcopy(self.capture)
        if name == "target":
            return {"providerCompanyId": "provider-company-fixture"}
        if name == "agentActionCapture":
            raise AssertionError("external path must not read agentActionCapture")
        raise InstallationBlocked("unknown fake section: " + name)

    def workflow_capture(self, plan, bindings):
        self.workflow_capture_calls.append(copy.deepcopy(bindings))
        result = copy.deepcopy(self.capture)
        result.setdefault("guardBinding", copy.deepcopy(self.guard))
        result.setdefault("driver", "skill44-draft")
        return result

    def check_workflow_graph(self, plan, bindings, definition, *, draft=False,
                             saved_observed=None):
        self.graph_calls.append({"draft": draft, "definition": copy.deepcopy(definition)})
        crm.routes.verify_saved_graph(
            plan, bindings, self.workflow_capture(plan, bindings),
            self.guard, definition, managed=True)
        return {"verdict": "PASS"}, {"verdict": "PASS"}

    def agent_action_capture(self, *args, **kwargs):
        raise AssertionError("external path must not read agentActionCapture")


class ReleaseIdentityTests(unittest.TestCase):
    def test_profile_and_service_must_match_every_identity_field(self):
        from release_packet import _bound_scope
        scope = _responder_scope(permissionRevision=PERMISSION)
        profile = dict(scope)
        profile["commandOrigin"] = profile.pop("origin")
        self.assertTrue(_bound_scope(profile, scope))
        for key in scope:
            with self.subTest(key=key):
                self.assertFalse(_bound_scope(profile, {**scope, key: "other"}))
                self.assertFalse(_bound_scope(profile, {k: v for k, v in scope.items() if k != key}))
        self.assertFalse(_bound_scope(profile, {**scope, "extra": "unused"}))
        self.assertFalse(_bound_scope({**profile, "locationId": None}, {**scope, "locationId": None}))


class ExternalPlanTests(unittest.TestCase):
    def test_external_certification_refuses_native_agent_and_translation_evidence(self):
        from crm.ats_contract import _external_evidence_matches
        scope = _identity_scope({"companyId": COMPANY, "workspaceId": WORKSPACE,
                                 "locationId": LOCATION, "campaignId": CAMPAIGN,
                                 "revision": REVISION})
        binding = _binding_record("openclaw", scope=_responder_scope())
        plan = {"companyId": COMPANY, "workspaceId": WORKSPACE, "locationId": LOCATION,
                "campaignId": CAMPAIGN, "revision": REVISION,
                "conversationResponder": "openclaw", "responderDigest": digest(binding),
                "responderBinding": binding}
        bindings = {"conversationResponder": "openclaw",
                    "responderDigest": digest(binding)}
        capture = {"schema": "ats.ghl.actions-capture.v1", "scope": scope,
                   "locationId": LOCATION, "revision": REVISION}
        sources = (plan, capture, bindings)
        self.assertTrue(_external_evidence_matches(plan, capture, bindings))
        crm_sender = dict(binding, conversationResponder="crm_sender_pro")
        selected = dict(conversationResponder="crm_sender_pro", responderDigest=digest(crm_sender))
        self.assertTrue(_external_evidence_matches(
            dict(plan, **selected, responderBinding=crm_sender), capture, selected))
        for index, source in enumerate(sources):
            for key, value in (("agentId", "native-agent"),
                               ("agentName", "Native agent"),
                               ("translationReceipt", "native-receipt")):
                changed = list(copy.deepcopy(sources))
                changed[index] = {**changed[index], key: value}
                with self.subTest(target=index, field=key):
                    self.assertFalse(_external_evidence_matches(*changed))

    def test_external_plan_uses_verified_record_and_keeps_native_shape(self):
        native = _native_plan(approvals={
            "plan": True, "nativeTranslation": True, "crmWrites": True, "publish": True,
        })
        self.assertEqual(set(native), NATIVE_PLAN_KEYS)
        self.assertEqual(native["runtime"], "native_ghl")
        self.assertNotIn("conversationResponder", native)
        self.assertNotIn("responderDigest", native)
        self.assertIs(_native_plan()["publish"], False)
        for responder in RESPONDERS:
            with self.subTest(responder=responder), tempfile.TemporaryDirectory() as tmp:
                state = _make_state(tmp, responder=responder)
                record = _binding_record(responder)
                plan, job = _external_plan(state, responder)
                self.assertEqual(plan["runtime"], responder)
                self.assertEqual(plan["conversationResponder"], responder)
                self.assertEqual(plan["responderDigest"], digest(record))
                self.assertIs(plan["publish"], True)
                if "responderBinding" in plan:
                    self.assertEqual(plan["responderBinding"], record)
                self.assertNotIn("agentId", plan)
                self.assertNotIn("agentName", plan)
                self.assertNotIn("translationReceipt", plan)
                for key in NATIVE_PLAN_KEYS - {"runtime"}:
                    self.assertEqual(plan[key], native[key], key)
                self.assertNotIn("conversationResponder", job["answers"])

    def test_external_plan_requires_files_authority_and_stale_or_mismatched_state_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            valid = _make_state(root, "valid")
            job = _external_job("openclaw")

            cases = []
            cases.append(("missing-binding", {"state": _make_state(root, "missing-binding", binding=False), "env": None}))
            cases.append(("missing-identity", {"state": _make_state(root, "missing-identity", identity=False), "env": None}))
            cases.append(("missing-state-env", {"state": None, "env": None}))
            cases.append(("wrong-state-dir", {"state": root / "no-such-state", "env": None}))
            mismatch_state = _make_state(
                root, "file-responder-mismatch", responder="crm_sender_pro")
            cases.append(("file-responder-mismatch", {
                "state": mismatch_state,
                "env": _state_env(mismatch_state),
            }))
            wrong_digest = copy.deepcopy(job)
            wrong_digest["responderDigest"] = "0" * 64
            cases.append(("wrong-digest", {"state": valid, "env": _state_env(valid), "job": wrong_digest}))
            only_digest = copy.deepcopy(job)
            only_digest.pop("conversationResponder")
            cases.append(("digest-without-responder", {"state": valid, "env": _state_env(valid), "job": only_digest}))
            only_responder = copy.deepcopy(job)
            only_responder.pop("responderDigest")
            cases.append(("responder-without-digest", {"state": valid, "env": _state_env(valid), "job": only_responder}))
            native_label = _external_job("openclaw")
            native_label["conversationResponder"] = "native_ghl"
            cases.append(("native-label-not-external", {"state": valid, "env": _state_env(valid), "job": native_label}))
            legacy = _make_state(root, "legacy-binding", responder="openclaw")
            _write_private(legacy / "installation-responder.json",
                           {"schema": "ats.responder-binding.v1", "scope": _responder_scope()})
            cases.append(("legacy-binding-without-responder", {"state": legacy, "env": _state_env(legacy)}))
            bad_schema = _make_state(root, "bad-schema", responder="openclaw")
            _write_private(bad_schema / "installation-responder.json",
                           {**_binding_record("openclaw"), "schema": "ats.responder-binding.v2"})
            cases.append(("bad-schema", {"state": bad_schema, "env": _state_env(bad_schema)}))
            seven_scope = _responder_scope()
            seven_scope["permissionRevision"] = PERMISSION
            seven = _make_state(root, "seven-scope", responder="openclaw")
            _write_private(seven / "installation-responder.json",
                           {"schema": "ats.responder-binding.v1", "scope": seven_scope,
                            "conversationResponder": "openclaw"})
            cases.append(("permission-in-binding-scope", {"state": seven, "env": _state_env(seven)}))
            mismatch_identity = _make_state(root, "identity-mismatch", responder="openclaw",
                                            identity_scope=_responder_scope(locationId="other-location"))
            cases.append(("binding-identity-mismatch", {"state": mismatch_identity, "env": _state_env(mismatch_identity)}))

            for name, case in cases:
                selected_job = case.get("job", job)
                with self.subTest(case=name):
                    env = case.get("env")
                    if case["state"] is not None and env is None:
                        env = _state_env(case["state"])
                    context = (patch.dict(os.environ, env) if env is not None
                               else patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": GUARD_URL}, clear=True))
                    with context, self.assertRaises((InstallationBlocked, ValueError)):
                        crm.plan.install_plan(selected_job, FRAGMENT)

            # A digest copied from a previous file is stale once the binding changes.
            stale_state = _make_state(root, "stale", responder="openclaw")
            old_job = _external_job("openclaw")
            _write_private(stale_state / "installation-responder.json",
                           _binding_record("crm_sender_pro"))
            with patch.dict(os.environ, _state_env(stale_state)), \
                    self.assertRaises((InstallationBlocked, ValueError)):
                crm.plan.install_plan(old_job, FRAGMENT)

    def test_external_plan_rejects_answers_and_prefill_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = _make_state(tmp)
            base = _external_job("openclaw")
            with patch.dict(os.environ, _state_env(state)):
                self.assertEqual(
                    crm.plan.install_plan(copy.deepcopy(base), FRAGMENT)["conversationResponder"],
                    "openclaw")
                for name, mutate in {
                    "answers-responder": lambda j: j["answers"].update(
                        conversationResponder="openclaw"),
                    "answers-native": lambda j: j["answers"].update(
                        conversationResponder="native_ghl"),
                    "prefill-responder": lambda j: j["answers"].update(
                        prefill={"conversationResponder": "openclaw"}),
                    "prefill-native": lambda j: j["answers"].update(
                        prefill={"conversationResponder": "native_ghl"}),
                }.items():
                    changed = copy.deepcopy(base)
                    mutate(changed)
                    with self.subTest(case=name), self.assertRaises(InstallationBlocked):
                        crm.plan.install_plan(changed, FRAGMENT)

    def test_external_approvals_require_exact_flags_and_native_behavior_is_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = _make_state(tmp)
            valid = _external_job("openclaw")
            with patch.dict(os.environ, _state_env(state)):
                self.assertTrue(crm.plan.install_plan(copy.deepcopy(valid), FRAGMENT)["publish"])
                cases = []
                for key in ("plan", "crmWrites", "publish"):
                    missing = copy.deepcopy(valid)
                    missing["approvals"].pop(key)
                    cases.append((f"missing-{key}", missing))
                    false = copy.deepcopy(valid)
                    false["approvals"][key] = False
                    cases.append((f"false-{key}", false))
                    non_bool = copy.deepcopy(valid)
                    non_bool["approvals"][key] = 1
                    cases.append((f"nonbool-{key}", non_bool))
                for value in (True, 1, None):
                    changed = copy.deepcopy(valid)
                    changed["approvals"]["nativeTranslation"] = value
                    cases.append((f"nativeTranslation-{value!r}", changed))
                missing_translation = copy.deepcopy(valid)
                missing_translation["approvals"].pop("nativeTranslation")
                cases.append(("missing-nativeTranslation", missing_translation))
                for name, job in cases:
                    with self.subTest(case=name), self.assertRaises(InstallationBlocked):
                        crm.plan.install_plan(job, FRAGMENT)

        native_publish = _native_job(approvals={
            "plan": True, "nativeTranslation": True, "crmWrites": True, "publish": True,
        })
        native_false = copy.deepcopy(native_publish)
        native_false["approvals"]["nativeTranslation"] = False
        with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": GUARD_URL}):
            self.assertTrue(crm.plan.install_plan(native_publish, FRAGMENT)["publish"])
            with self.assertRaises(InstallationBlocked):
                crm.plan.install_plan(native_false, FRAGMENT)

    def test_native_job_with_native_bindings_responder_digest_is_not_misclassified(self):
        # Existing native deployment bindings carry their own responderDigest
        # together with agentId. They must keep the native plan path.
        native = _native_job(bindings={
            "agentId": "agent-native-fixture",
            "agentName": "Synthetic agent",
            "responderDigest": digest({"native": "agent-fixture"}),
            "translationReceipt": "translation-fixture",
        })
        with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": GUARD_URL}):
            plan = crm.plan.install_plan(native, FRAGMENT)
        self.assertEqual(plan["runtime"], "native_ghl")
        self.assertEqual(set(plan), NATIVE_PLAN_KEYS)
        self.assertNotIn("conversationResponder", plan)

    def test_external_binding_digest_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = _make_state(tmp, responder="crm_sender_pro")
            plan, job = _external_plan(state, "crm_sender_pro")
            record = _binding_record("crm_sender_pro")
            bindings = _external_bindings(plan, "crm_sender_pro", digest(record))
            self.assertEqual(
                crm.plan.external_binding_digest(bindings),
                digest([bindings[key] for key in EXTERNAL_BINDING_ORDER]))
            reordered = {key: bindings[key] for key in reversed(EXTERNAL_BINDING_ORDER)}
            self.assertEqual(crm.plan.external_binding_digest(reordered),
                             crm.plan.external_binding_digest(bindings))
            changed = dict(bindings, workflowId="workflow-other")
            self.assertNotEqual(crm.plan.external_binding_digest(changed),
                                crm.plan.external_binding_digest(bindings))
            self.assertIs(crm.plan.validate_external_bindings(bindings, plan), bindings)
            with_digest = dict(bindings, bindingDigest=crm.plan.external_binding_digest(bindings))
            crm.plan.validate_external_bindings(with_digest, plan)

            for key in EXTERNAL_BINDING_ORDER:
                missing = dict(bindings)
                missing.pop(key)
                with self.subTest(missing=key), self.assertRaises(InstallationBlocked):
                    crm.plan.validate_external_bindings(missing, plan)
                empty = dict(bindings, **{key: ""})
                with self.subTest(empty=key), self.assertRaises(InstallationBlocked):
                    crm.plan.validate_external_bindings(empty, plan)
            for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
                forbidden = dict(bindings, **{key: "forbidden-fixture"})
                with self.subTest(forbidden=key), self.assertRaises(InstallationBlocked):
                    crm.plan.validate_external_bindings(forbidden, plan)
            for field, value in (("workflowApi", "v3"), ("workflowDriver", "native"),
                                 ("conversationResponder", "native_ghl"),
                                 ("responderDigest", "0" * 64)):
                invalid = dict(bindings, **{field: value})
                with self.subTest(field=field), self.assertRaises(InstallationBlocked):
                    crm.plan.validate_external_bindings(invalid, plan)
            bad_digest = dict(with_digest, bindingDigest="0" * 64)
            with self.assertRaises(InstallationBlocked):
                crm.plan.validate_external_bindings(bad_digest, plan)
            mismatched_plan = dict(plan, conversationResponder="openclaw")
            with self.assertRaises(InstallationBlocked):
                crm.plan.validate_external_bindings(bindings, mismatched_plan)

    def test_install_run_drives_external_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = _make_state(tmp, responder="openclaw")
            plan, job = _external_plan(state, "openclaw")
            with patch.dict(os.environ, _state_env(state)):
                self.assertEqual(crm.plan.install_plan(job, FRAGMENT)["responderDigest"],
                                 plan["responderDigest"])


class ExternalSkill44DraftTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.state = _make_state(self.root, responder="openclaw")
        self.plan, self.job = _external_plan(
            self.state, "openclaw", goal="guide", answers=_answers("guide"))
        self.record = _binding_record("openclaw")
        self.bindings = _external_bindings(
            self.plan, "openclaw", self.plan["responderDigest"])
        self.guard = _guard(self.plan)
        self.capture = _capture(self.plan)
        self.client = FakeExternalClient(self.plan, self.guard, self.capture)

    def tearDown(self):
        self._tmp.cleanup()

    def _valid_draft(self, *, responder="openclaw", capture=None, guard_style="simple"):
        state = _make_state(self.root, f"draft-{responder}-{guard_style}-{id(capture)}",
                            responder=responder)
        plan, _ = _external_plan(state, responder)
        record = _binding_record(responder)
        bindings = _external_bindings(plan, responder, plan["responderDigest"])
        guard = _guard(plan)
        chosen_capture = capture if capture is not None else _capture(plan, guard_style=guard_style)
        client = FakeExternalClient(plan, guard, chosen_capture)
        return plan, bindings, guard, chosen_capture, client

    def test_compile_draft_has_only_guard_and_end_with_exact_trigger_links_and_metadata(self):
        for responder in RESPONDERS:
            with self.subTest(responder=responder):
                plan, bindings, guard, capture, client = self._valid_draft(responder=responder)
                draft = crm.skill44.compile_draft(client, plan, bindings)
                self.assertEqual(set(draft), {"name", "folderId", "templates", "trigger", "allowMultiple"})
                self.assertEqual(draft["name"], plan["name"])
                self.assertEqual(draft["folderId"], "workflow-folder-fixture")
                self.assertIs(draft["allowMultiple"], False)
                templates = draft["templates"]
                self.assertEqual(len(templates), 2)
                guard_step, end_step = templates
                self.assertEqual(guard_step["type"], "custom_webhook")
                self.assertEqual(end_step["type"], "end")
                self.assertTrue(isinstance(guard_step["id"], str) and guard_step["id"])
                self.assertTrue(isinstance(end_step["id"], str) and end_step["id"])
                self.assertNotEqual(guard_step["id"], end_step["id"])
                self.assertEqual(guard_step["order"], 0)
                self.assertEqual(end_step["order"], 1)
                self.assertIsNone(guard_step.get("parentKey"))
                self.assertEqual(end_step["parentKey"], guard_step["id"])
                self.assertEqual(guard_step.get("next"), end_step["id"])
                self.assertFalse(end_step.get("next"))
                self.assertNotIn("branches", guard_step)
                self.assertNotIn("branches", end_step)
                self.assertEqual(guard_step["attributes"]["GUARD_URL"], plan["guard"])
                expected_body = crm.routes.guard_contract(plan, guard)
                self.assertEqual(guard_step["attributes"]["GUARD_BODY"], expected_body)
                self.assertEqual(guard_step["attributes"]["CONNECTION_REF"],
                                 guard["connectionRef"])
                self.assertEqual(end_step["attributes"], {})
                for step in templates:
                    self.assertNotIn("goto", step)
                    self.assertNotIn("branches", step)
                trigger = draft["trigger"]
                self.assertEqual(trigger["name"], "Customer Replied")
                self.assertEqual(trigger["type"], crm.skill44.TRIGGER["type"])
                self.assertEqual(len(trigger["conditions"]), 2)
                self.assertEqual(trigger["conditions"][0]["field"], "message.type")
                self.assertEqual(trigger["conditions"][0]["value"], 2)
                self.assertEqual(trigger["conditions"][1]["field"], "message.body")
                self.assertEqual(trigger["conditions"][1]["value"], [plan["prefix"]])
                self.assertIn(plan["prefix"], trigger["conditions"][1]["value"])
                self.assertTrue(client.graph_calls)
                graph = client.graph_calls[-1]["definition"]
                self.assertTrue(client.graph_calls[-1]["draft"])
                self.assertEqual(len(graph["actions"]), 2)
                self.assertEqual(len(graph["edges"]), 1)
                self.assertEqual(graph["edges"][0],
                                 {"from": guard_step["id"], "to": end_step["id"]})
                self.assertEqual(graph["triggers"], [trigger])
                self.assertIs(graph["settings"]["allowReEntry"], False)
                # No native assignment, attribution, send or second webhook.
                types = [row["type"] for row in graph["actions"]]
                self.assertEqual(types, ["custom_webhook", "end"])
                self.assertNotIn("assignment", json.dumps(graph))

    def test_compile_draft_reentry_controls_allow_multiple_and_reentry(self):
        state = _make_state(self.root, "repeat-state", responder="openclaw")
        job = _external_job("openclaw", answers={
            **_answers("book"), "reentry": "repeat",
        })
        with patch.dict(os.environ, _state_env(state)):
            plan = crm.plan.install_plan(job, FRAGMENT)
        guard = _guard(plan)
        capture = _capture(plan)
        client = FakeExternalClient(plan, guard, capture)
        bindings = _external_bindings(plan, "openclaw", plan["responderDigest"])
        draft = crm.skill44.compile_draft(client, plan, bindings)
        self.assertIs(draft["allowMultiple"], True)
        graph = client.graph_calls[-1]["definition"]
        self.assertIs(graph["settings"]["allowReEntry"], True)

    def test_compile_draft_accepts_realistic_rawdata_guard_capture(self):
        plan, bindings, guard, capture, client = self._valid_draft(
            responder="openclaw", guard_style="realistic")
        draft = crm.skill44.compile_draft(client, plan, bindings)
        guard_step = draft["templates"][0]
        attrs = guard_step["attributes"]
        self.assertEqual(attrs["url"], plan["guard"])
        self.assertEqual(attrs["method"], "POST")
        raw = attrs["body"]["rawData"]
        if isinstance(raw, str):
            raw = json.loads(raw)
        self.assertEqual(raw, crm.routes.guard_contract(plan, guard))
        self.assertEqual(attrs["connectionRef"], guard["connectionRef"])
        self.assertEqual(attrs["authorization"], {"type": "NONE", "data": None})
        self.assertEqual([row["type"] for row in draft["templates"]],
                         ["custom_webhook", "end"])

    def test_approval_intent_and_operator_input_are_external_and_agent_free(self):
        intent = crm.skill44.approval_intent(self.client, self.plan, self.bindings)
        self.assertEqual(set(intent), {
            "scope", "installationId", "permissionRevision", "line", "draft",
            "conversationResponder", "responderDigest",
        })
        self.assertNotIn("translationReceipt", intent)
        self.assertNotIn("agentId", intent)
        self.assertEqual(intent["scope"], self.client.scope)
        self.assertEqual(intent["installationId"], self.plan["installationId"])
        self.assertEqual(intent["permissionRevision"], self.plan["permissionRevision"])
        self.assertEqual(intent["line"], self.plan["number"])
        self.assertEqual(intent["conversationResponder"], self.plan["conversationResponder"])
        self.assertEqual(intent["responderDigest"], self.plan["responderDigest"])
        self.assertEqual(intent["draft"]["name"], self.plan["name"])
        # operator_input must not consult agentActionCapture/agentId/translationReceipt.
        packet = crm.skill44.operator_input(self.client, self.plan, self.bindings)
        self.assertEqual(packet["intent"], intent)
        self.assertEqual(packet["approval"]["kind"], "automation_write")
        self.assertEqual(packet["approval"]["plan_hash"], "sha256:" + digest(intent))
        self.assertEqual(packet["operatorSettings"]["CAF_WRITE_ACTION"], "workflow-create")
        self.assertEqual(packet["operatorSettings"]["CAF_DRAFT_ONLY"], "true")
        self.assertEqual(packet["operatorSettings"]["CAF_OBJECT_KEY"], self.plan["name"])
        self.assertEqual(packet["operatorSettings"]["CAF_PLAN_SHA256"], digest(intent))
        self.assertEqual(packet["schema"], "ats.skill44.operator.v1")
        self.assertIs(packet["enabled"], False)

    def test_operator_input_rejects_agent_fields_and_unbound_responder(self):
        for key, value in (("agentId", "agent-fixture"),
                           ("agentName", "Agent fixture"),
                           ("translationReceipt", "translation-fixture")):
            bad = dict(self.bindings, **{key: value})
            with self.subTest(field=key), self.assertRaises(InstallationBlocked):
                crm.skill44.operator_input(self.client, self.plan, bad)
        for key in ("conversationResponder", "responderDigest"):
            bad = dict(self.bindings)
            bad.pop(key)
            with self.subTest(missing=key), self.assertRaises(InstallationBlocked):
                crm.skill44.operator_input(self.client, self.plan, bad)
        mismatch = dict(self.bindings, conversationResponder="crm_sender_pro")
        with self.assertRaises(InstallationBlocked):
            crm.skill44.operator_input(self.client, self.plan, mismatch)
        changed_digest = dict(self.bindings, responderDigest="0" * 64)
        with self.assertRaises(InstallationBlocked):
            crm.skill44.operator_input(self.client, self.plan, changed_digest)

    def test_capture_mutations_are_blocked(self):
        for responder in RESPONDERS:
            with self.subTest(responder=responder):
                plan, bindings, guard, base_capture, client = self._valid_draft(responder=responder)
                # Sanity: the base capture compiles.
                crm.skill44.compile_draft(client, plan, bindings)
                simple_mutations = {}
                simple_mutations["guard-url"] = lambda c: c["nodes"]["guard"]["attributes"].update(
                    GUARD_URL="https://other.example.test/v1/guard")
                simple_mutations["guard-body-field"] = lambda c: c["nodes"]["guard"]["attributes"].update(
                    GUARD_BODY={**crm.routes.guard_contract(plan, guard),
                                "locationId": "other-location"})
                simple_mutations["guard-body-missing"] = lambda c: c["nodes"]["guard"]["attributes"].pop(
                    "GUARD_BODY")
                simple_mutations["guard-credential-ref"] = lambda c: c["nodes"]["guard"]["attributes"].update(
                    CONNECTION_REF="other-connection")
                simple_mutations["guard-bearer-credential"] = lambda c: c["nodes"]["guard"]["attributes"].update(
                    authorization={"type": "BEARER",
                                   "data": "Bearer synthetic-secret-value-123456"})
                simple_mutations["guard-literal-header"] = lambda c: c["nodes"]["guard"]["attributes"].update(
                    headers=[{"key": "Authorization",
                              "value": "Bearer synthetic-secret-value-123456"}])
                simple_mutations["extra-assignment-node"] = lambda c: c["nodes"].update(
                    assignment={"type": "update_conversation_ai_status",
                                "attributes": {"assignedEmployeeId": "agent-fixture",
                                               "status": "active"}})
                simple_mutations["extra-attribute-node"] = lambda c: c["nodes"].update(
                    attribute={"type": "update_contact_field", "attributes": {}})
                simple_mutations["extra-send-node"] = lambda c: c["nodes"].update(
                    send={"type": "send_sms", "attributes": {}})
                simple_mutations["second-webhook-end-type"] = lambda c: c["nodes"]["end"].update(
                    type="custom_webhook")
                simple_mutations["changed-trigger-prefix"] = lambda c: c["trigger"]["conditions"][1].update(
                    value=["OTHER-"])
                simple_mutations["changed-trigger-name"] = lambda c: c["trigger"].update(name="Other")
                simple_mutations["bad-capture-version"] = lambda c: c.update(version="v3")
                simple_mutations["bad-capture-schema"] = lambda c: c.update(schema="ats.ghl.workflow-capture.v2")
                simple_mutations["wrong-capture-scope"] = lambda c: c["scope"].update(locationId="other-location")
                for name, mutate in simple_mutations.items():
                    capture = copy.deepcopy(base_capture)
                    mutate(capture)
                    bad_client = FakeExternalClient(plan, guard, capture)
                    with self.subTest(case=name), self.assertRaises(
                            (InstallationBlocked, ValueError)):
                        crm.skill44.compile_draft(bad_client, plan, bindings)
                plan_r, bindings_r, guard_r, realistic_capture, client_r = self._valid_draft(
                    responder=responder, guard_style="realistic")
                crm.skill44.compile_draft(client_r, plan_r, bindings_r)
                realistic_mutations = {
                    "guard-url": lambda c: c["nodes"]["guard"]["attributes"].update(
                        url="https://other.example.test/v1/guard"),
                    "guard-method": lambda c: c["nodes"]["guard"]["attributes"].update(
                        method="GET"),
                    "guard-body": lambda c: c["nodes"]["guard"]["attributes"]["body"].update(
                        rawData={**crm.routes.guard_contract(plan_r, guard_r),
                                 "contactId": "other-contact"}),
                    "guard-credential-ref": lambda c: c["nodes"]["guard"]["attributes"].update(
                        connectionRef="other-connection"),
                    "guard-bearer-credential": lambda c: c["nodes"]["guard"]["attributes"].update(
                        authorization={"type": "BEARER",
                                       "data": "Bearer synthetic-secret-value-123456"}),
                    "guard-literal-header": lambda c: c["nodes"]["guard"]["attributes"].update(
                        headers=[{"key": "Authorization",
                                  "value": "Bearer synthetic-secret-value-123456"}]),
                    "extra-assignment-node": lambda c: c["nodes"].update(
                        assignment={"type": "update_conversation_ai_status",
                                    "attributes": {"assignedEmployeeId": "agent-fixture"}}),
                }
                for name, mutate in realistic_mutations.items():
                    capture = copy.deepcopy(realistic_capture)
                    mutate(capture)
                    bad_client = FakeExternalClient(plan_r, guard_r, capture)
                    with self.subTest(case="realistic-" + name), self.assertRaises(
                            (InstallationBlocked, ValueError)):
                        crm.skill44.compile_draft(bad_client, plan_r, bindings_r)

    def test_verify_saved_graph_accepts_exact_guard_end_and_rejects_changes(self):
        plan, bindings, guard, capture, client = self._valid_draft(responder="openclaw")
        draft = crm.skill44.compile_draft(client, plan, bindings)
        definition = crm.skill44.definition(
            draft["templates"], draft["trigger"], draft["allowMultiple"])
        root = crm.routes.verify_saved_graph(
            plan, bindings, {**capture, "guardBinding": guard, "driver": "skill44-draft"},
            guard, copy.deepcopy(definition), managed=True)
        self.assertEqual(root, draft["templates"][0]["id"])

        def check(changed):
            crm.routes.verify_saved_graph(
                plan, bindings, {**capture, "guardBinding": guard, "driver": "skill44-draft"},
                guard, changed, managed=True)

        check(copy.deepcopy(definition))
        mutations = {}
        mutations["guard-body-location"] = lambda g: g["actions"][0]["attributes"]["GUARD_BODY"].update(
            locationId="other-location")
        mutations["guard-body-contact"] = lambda g: g["actions"][0]["attributes"]["GUARD_BODY"].update(
            contactId="other-contact")
        mutations["guard-url"] = lambda g: g["actions"][0]["attributes"].update(
            GUARD_URL="https://other.example.test/v1/guard")
        mutations["guard-credential"] = lambda g: g["actions"][0]["attributes"].update(
            authorization={"type": "BEARER",
                           "data": "Bearer synthetic-secret-value-123456"})
        mutations["end-type-send"] = lambda g: g["actions"][1].update(type="send_sms")
        mutations["guard-workflows-action-type"] = lambda g: g["actions"][0].update(
            workflowsActionType="EXTERNAL")
        mutations["end-workflows-action-type"] = lambda g: g["actions"][1].update(
            workflowsActionType="EXTERNAL")
        mutations["extra-assignment"] = lambda g: g["actions"].append(
            {"id": "assignment-extra", "type": "update_conversation_ai_status",
             "attributes": {}})
        mutations["extra-webhook"] = lambda g: (g["actions"].append(
            {"id": "webhook-extra", "type": "custom_webhook", "attributes": {}}))
        mutations["extra-edge"] = lambda g: g["edges"].append(
            {"from": g["actions"][0]["id"], "to": g["actions"][1]["id"]})
        mutations["changed-edge"] = lambda g: g["edges"][0].update(to=g["actions"][0]["id"])
        mutations["branch-edge"] = lambda g: g["edges"][0].update(branch="yes")
        mutations["goto-edge"] = lambda g: g["edges"][0].update(goto=True)
        mutations["removed-edge"] = lambda g: g["edges"].clear()
        mutations["trigger-prefix"] = lambda g: g["triggers"][0]["conditions"][1].update(
            value=["OTHER-"])
        mutations["trigger-name"] = lambda g: g["triggers"][0].update(name="Other")
        mutations["trigger-type"] = lambda g: g["triggers"][0].update(type="other")
        mutations["extra-trigger"] = lambda g: g["triggers"].append(
            copy.deepcopy(g["triggers"][0]))
        mutations["reentry"] = lambda g: g["settings"].update(allowReEntry=True)
        for name, mutate in mutations.items():
            changed = copy.deepcopy(definition)
            mutate(changed)
            with self.subTest(case=name), self.assertRaises(
                    (InstallationBlocked, ValueError)):
                check(changed)

    def test_guard_body_is_written_as_text_and_compared_by_meaning(self):
        plan, bindings, guard, capture, client = self._valid_draft(
            responder="openclaw", guard_style="realistic")
        draft = crm.skill44.compile_draft(client, plan, bindings)
        raw = draft["templates"][0]["attributes"]["body"]["rawData"]
        self.assertIsInstance(raw, str)
        saved = crm.skill44.definition(draft["templates"], draft["trigger"], draft["allowMultiple"])
        body = saved["actions"][0]["attributes"]["body"]
        authorized = {**capture, "guardBinding": guard, "driver": "skill44-draft"}
        body["rawData"] = json.dumps(json.loads(raw), indent=2, sort_keys=True)
        crm.routes.verify_saved_graph(plan, bindings, authorized, guard, copy.deepcopy(saved), managed=True)
        body["rawData"] = json.dumps(dict(json.loads(raw), locationId="other-location"))
        with self.assertRaises(InstallationBlocked):
            crm.routes.verify_saved_graph(plan, bindings, authorized, guard, saved, managed=True)

    def test_compile_draft_rejects_extra_capture_nodes_even_before_graph(self):
        for responder in RESPONDERS:
            with self.subTest(responder=responder):
                plan, bindings, guard, capture, client = self._valid_draft(responder=responder)
                for role in ("assignment", "attribute", "send"):
                    bad_capture = copy.deepcopy(capture)
                    bad_capture["nodes"][role] = {
                        "type": "send_sms" if role == "send" else "assignment",
                        "attributes": {"assignedEmployeeId": "agent-fixture"},
                    }
                    bad_client = FakeExternalClient(plan, guard, bad_capture)
                    with self.subTest(role=role), self.assertRaises(
                            (InstallationBlocked, ValueError)):
                        crm.skill44.compile_draft(bad_client, plan, bindings)


class ExternalReadbackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.state = _make_state(self.root, responder="openclaw")
        self.plan, self.job = _external_plan(
            self.state, "openclaw", goal="guide", answers=_answers("guide"))
        self.guard = _guard(self.plan)
        self.capture = _capture(self.plan)
        self.proof = _skill44_proof(self.plan)
        self.bindings = _external_bindings(
            self.plan, "openclaw", self.plan["responderDigest"],
            workflowFolderId="workflow-folder-fixture",
            mediaFolderId="media-folder-fixture")

    def tearDown(self):
        self._tmp.cleanup()

    def _managed_client(self, *, routes=None, sections=None, client_scope=None,
                        location=None):
        client = ManagedClient.__new__(ManagedClient)
        client.scope = _identity_scope(self.plan) if client_scope is None else client_scope
        client.location = self.plan["locationId"] if location is None else location
        client.location_name = "Synthetic workspace"
        client.origin = "https://app.gohighlevel.com"
        client.state_root = self.root / "browser-state"
        client.start_url = client.origin + "/v2/location/" + client.location + "/funnels-websites/funnels"
        base_routes = {
            "installationId": self.plan["installationId"],
            "permissionRevision": self.plan["permissionRevision"],
            "connectionRef": self.guard["connectionRef"],
            "agentApi": "managed",
            "agentActionsApi": "managed",
            "workflowApi": "managed",
            "workflowDriver": "skill44-draft",
        }
        base_routes.update(routes or {})
        client.routes = base_routes
        target = {
            "providerCompanyId": "provider-company-fixture",
            "url": self.plan["url"],
            "owner": self.plan["owner"],
            "backupOwner": self.plan["backupOwner"],
            "goal": self.plan["goal"],
            "goalFieldsDigest": digest(self.plan["goalFields"]),
            "goalEvidenceRef": "goal-evidence-fixture",
            "guidanceNeedsNativeAction": False,
            "knowledgeBaseIds": [],
        }
        seo = {
            "title": "Synthetic", "description": "Synthetic",
            "keywords": ["synthetic"], "author": "Synthetic",
            "canonical": self.plan["url"],
        }
        default_sections = {
            "guard": self.guard,
            "target": target,
            "seo": seo,
            "skill44": self.proof,
            "workflowCapture": copy.deepcopy(self.capture),
        }
        default_sections.update(sections or {})
        client.profile = {"permissionRevision": self.plan["permissionRevision"],
                          **default_sections}
        client.api = Mock()
        client.api.location = client.location
        client.api.active_number.return_value = {"phoneNumber": self.plan["number"]}
        client._section = lambda field: self._section_lookup(client, field, default_sections)
        client.check_location = Mock(return_value={
            "id": client.location, "name": client.location_name,
            "companyId": "provider-company-fixture",
            "timezone": self.plan["goalFields"].get("timeZone", "America/New_York"),
        })
        client.sms_primary = Mock(side_effect=AssertionError("external must not read SMS primary"))
        client.agent_action_capture = Mock(
            side_effect=AssertionError("external must not read agentActionCapture"))
        client.agent_settings = Mock(side_effect=AssertionError("external must not read agent settings"))
        return client

    @staticmethod
    def _section_lookup(client, field, sections):
        if field in sections:
            return copy.deepcopy(sections[field])
        if field == "agentActionCapture":
            raise AssertionError("external must not require agentActionCapture")
        if field == "nativeOperations":
            raise InstallationBlocked("external preflight must not require native operation captures")
        raise InstallationBlocked("missing fake section: " + str(field))

    def _realistic_full_bindings(self):
        plan = self.plan
        guard = self.guard
        capture = self.capture
        client = FakeExternalClient(plan, guard, capture)
        draft = crm.skill44.compile_draft(client, plan, self.bindings)
        definition = crm.skill44.definition(
            draft["templates"], draft["trigger"], draft["allowMultiple"])
        root = draft["templates"][0]["id"]
        saved_definition = {
            **copy.deepcopy(definition),
            "name": plan["name"],
            "folderId": "workflow-folder-fixture",
            "targetActionId": root,
        }
        bindings = {**copy.deepcopy(self.bindings),
                    "workflowId": "workflow-fixture-1",
                    "workflowFolderId": "workflow-folder-fixture",
                    "workflowDigest": crm.provider.workflow_digest(saved_definition)}
        saved_observed = {
            "id": "workflow-fixture-1",
            "status": "published",
            "workflowFolderId": "workflow-folder-fixture",
            "definition": copy.deepcopy(saved_definition),
        }
        return draft, definition, saved_definition, bindings, saved_observed

    def test_preflight_external_skips_agent_capture_and_reports_responder_binding(self):
        client = self._managed_client()
        readiness = client.preflight(self.plan)
        self.assertEqual(readiness["locationId"], self.plan["locationId"])
        self.assertEqual(readiness["verifiedLine"], self.plan["number"])
        self.assertEqual(readiness["verifiedUrl"], self.plan["url"])
        self.assertEqual(readiness["workflowApi"], "managed")
        self.assertEqual(readiness["workflowDriver"], "skill44-draft")
        self.assertIn("responderBinding", readiness)
        rb = readiness["responderBinding"]
        self.assertTrue(rb)
        if isinstance(rb, dict):
            self.assertEqual(
                rb.get("conversationResponder", self.plan["conversationResponder"]),
                self.plan["conversationResponder"])
            if "responderDigest" in rb:
                self.assertEqual(rb["responderDigest"], self.plan["responderDigest"])
        client.agent_action_capture.assert_not_called()
        client.sms_primary.assert_not_called()
        self.assertNotIn("translationReceipt", readiness)

    def test_preflight_external_requires_managed_skill44_route(self):
        for changes in ({"workflowApi": "v3"}, {"workflowDriver": "other"},
                        {"workflowDriver": None}):
            client = self._managed_client(routes=changes)
            with self.subTest(changes=changes), self.assertRaises(
                    (InstallationBlocked, ValueError)):
                client.preflight(self.plan)

    def test_preflight_external_rejects_unsafe_guard_capture(self):
        for field, value in (("runtime", "other"), ("competingResponder", True),
                             ("contactLock", False), ("enforcedBeforeAssignment", False),
                             ("evidenceRef", ""), ("url", "https://other.example.test/v1/guard")):
            guard = copy.deepcopy(self.guard)
            guard[field] = value
            client = self._managed_client(sections={"guard": guard})
            with self.subTest(field=field), self.assertRaises(
                    (InstallationBlocked, ValueError)):
                client.preflight(self.plan)

    def test_check_workflow_graph_accepts_two_node_saved_graph_and_rejects_mutations(self):
        draft, _definition, saved_definition, bindings, saved_observed = (
            self._realistic_full_bindings())
        client = self._managed_client()
        client.workflow_capture = lambda plan, selected: {
            **copy.deepcopy(self.capture),
            "guardBinding": copy.deepcopy(self.guard),
            "driver": "skill44-draft",
        }
        result = client.check_workflow_graph(
            self.plan, bindings, copy.deepcopy(saved_definition), draft=False,
            saved_observed=copy.deepcopy(saved_observed))
        self.assertIsNotNone(result)
        if isinstance(result, tuple):
            report = result[0]
            if isinstance(report, dict):
                self.assertIn(report.get("verdict"), ("PASS", None))

        mutations = {}
        mutations["guard-body-location"] = lambda g: g["actions"][0]["attributes"]["GUARD_BODY"].update(
            locationId="other-location")
        mutations["guard-url"] = lambda g: g["actions"][0]["attributes"].update(
            GUARD_URL="https://other.example.test/v1/guard")
        mutations["guard-credential"] = lambda g: g["actions"][0]["attributes"].update(
            authorization={"type": "BEARER",
                           "data": "Bearer synthetic-secret-value-123456"})
        mutations["end-type"] = lambda g: g["actions"][1].update(type="send_sms")
        mutations["extra-node"] = lambda g: g["actions"].append(
            {"id": "extra-node", "type": "update_conversation_ai_status",
             "attributes": {}})
        mutations["extra-webhook"] = lambda g: g["actions"].append(
            {"id": "extra-webhook", "type": "custom_webhook", "attributes": {}})
        mutations["changed-edge"] = lambda g: g["edges"][0].update(to=g["actions"][0]["id"])
        mutations["branch-edge"] = lambda g: g["edges"][0].update(branch="yes")
        mutations["extra-trigger"] = lambda g: g["triggers"].append(
            copy.deepcopy(g["triggers"][0]))
        mutations["trigger-prefix"] = lambda g: g["triggers"][0]["conditions"][1].update(
            value=["OTHER-"])
        mutations["trigger-name"] = lambda g: g["triggers"][0].update(name="Other")
        mutations["reentry"] = lambda g: g["settings"].update(allowReEntry=True)
        for name, mutate in mutations.items():
            changed = copy.deepcopy(saved_definition)
            mutate(changed)
            changed_bindings = dict(bindings,
                                    workflowDigest=crm.provider.workflow_digest(changed))
            changed_observed = {**saved_observed, "definition": copy.deepcopy(changed)}
            with self.subTest(case=name), self.assertRaises(
                    (InstallationBlocked, ValueError)):
                client.check_workflow_graph(
                    self.plan, changed_bindings, changed, draft=False,
                    saved_observed=changed_observed)

        # A saved workflow with a changed target identity must also be rejected.
        wrong_target = copy.deepcopy(saved_definition)
        wrong_target["targetActionId"] = "another-root"
        wrong_bindings = dict(bindings, workflowDigest=crm.provider.workflow_digest(wrong_target))
        with self.assertRaises(InstallationBlocked):
            client.check_workflow_graph(
                self.plan, wrong_bindings, wrong_target, draft=False,
                saved_observed={**saved_observed, "definition": wrong_target})

    def test_activation_verify_agent_external_requires_responder_not_agent(self):
        client = self._managed_client()
        client.api.request = Mock(side_effect=AssertionError("external activation must not read agent"))
        readiness = {"responderBinding": self.plan.get("responderBinding", _binding_record("openclaw"))}
        with patch.dict(os.environ, _state_env(self.state)):
            for armed in (False, True):
                with self.subTest(armed=armed):
                    crm.activation.verify_agent(
                        client, self.plan, self.bindings, readiness, armed=armed)
        for key, value in (("agentId", "agent-fixture"),
                           ("agentName", "Agent fixture"),
                           ("translationReceipt", "translation-fixture")):
            bad = dict(self.bindings, **{key: value})
            with self.subTest(field=key), self.assertRaises((InstallationBlocked, ValueError)):
                crm.activation.verify_agent(
                    client, self.plan, bad, readiness, armed=False)
        for key in ("conversationResponder", "responderDigest"):
            bad = copy.deepcopy(self.bindings)
            bad.pop(key)
            with self.subTest(missing=key), self.assertRaises((InstallationBlocked, ValueError)):
                crm.activation.verify_agent(client, self.plan, bad, readiness, armed=False)
        mismatch = dict(self.bindings, conversationResponder="crm_sender_pro")
        with self.assertRaises((InstallationBlocked, ValueError)):
            crm.activation.verify_agent(client, self.plan, mismatch, readiness, armed=False)
        client.api.request.assert_not_called()

    def test_rollback_target_external_bindings_have_no_agent_fields(self):
        plan = {**self.plan, "commandRevision": 2, "sourceRunId": "source-run-fixture"}
        bindings = {**self.bindings, "mediaFolderId": "media-folder-fixture",
                    "workflowFolderId": "workflow-folder-fixture"}
        keys = (
            "funnelFolderId", "funnelId", "stepId", "pageId", "workflowId",
            "mediaFolderId", "workflowFolderId", "url", "workflowDigest",
            "pageContentDigest", "skill44Receipt", "conversationResponder",
            "responderDigest",
        )
        expected = {key: bindings[key] for key in keys}
        snapshot = {
            "scope": _identity_scope(plan), "commandRevision": 2,
            "evidenceRef": "snapshot-evidence-fixture", "bindings": expected,
            "sourceRunId": "source-run-fixture",
        }
        client = Mock()
        client.scope = _identity_scope(plan)
        client._section.return_value = snapshot
        result = crm.activation.rollback_target(client, plan, bindings)
        self.assertEqual(result, expected)
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            self.assertNotIn(key, result)
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            changed = copy.deepcopy(snapshot)
            changed["bindings"][key] = "agent-fixture"
            client._section.return_value = changed
            with self.subTest(field=key), self.assertRaises(
                    (InstallationBlocked, ValueError)):
                crm.activation.rollback_target(client, plan, bindings)
        changed = copy.deepcopy(snapshot)
        changed["bindings"].pop("responderDigest")
        client._section.return_value = changed
        with self.assertRaises((InstallationBlocked, ValueError)):
            crm.activation.rollback_target(client, plan, bindings)

    def test_rollback_target_native_keeps_agent_fields(self):
        plan = {**self.plan, "runtime": "native_ghl", "commandRevision": 2,
                "sourceRunId": "source-run-fixture"}
        plan.pop("conversationResponder", None)
        plan.pop("responderDigest", None)
        plan.pop("responderBinding", None)
        bindings = dict(self.bindings)
        bindings.pop("conversationResponder")
        bindings.pop("responderDigest")
        bindings.update({
            "agentId": "agent-native-fixture", "agentName": "Native agent",
            "translationReceipt": "translation-fixture",
            "workflowFolderId": "workflow-folder-fixture",
            "mediaFolderId": "media-folder-fixture",
        })
        keys = (
            "funnelFolderId", "funnelId", "stepId", "pageId", "agentId",
            "workflowId", "mediaFolderId", "workflowFolderId", "url",
            "workflowDigest", "pageContentDigest", "skill44Receipt",
            "translationReceipt",
        )
        expected = {key: bindings[key] for key in keys}
        snapshot = {
            "scope": _identity_scope(plan), "commandRevision": 2,
            "evidenceRef": "snapshot-evidence-fixture", "bindings": expected,
            "sourceRunId": "source-run-fixture",
        }
        client = Mock()
        client.scope = _identity_scope(plan)
        client._section.return_value = snapshot
        self.assertEqual(crm.activation.rollback_target(client, plan, bindings), expected)


class FakeBridge:
    """Offline managed bridge for install/command/reconcile lifecycle tests."""

    def __init__(self, plan, record, *, workflow_digest_value=None):
        self.scope = _identity_scope(plan)
        self.location = plan["locationId"]
        self.location_name = "Synthetic workspace"
        self.origin = "https://app.gohighlevel.com"
        self.routes = {
            "installationId": plan["installationId"],
            "permissionRevision": plan["permissionRevision"],
            "connectionRef": "credential-reference-fixture",
            "agentApi": "managed",
            "agentActionsApi": "managed",
            "workflowApi": "managed",
            "workflowDriver": "skill44-draft",
        }
        self.profile = {"permissionRevision": plan["permissionRevision"]}
        self.record = record
        self.workflow_digest_value = workflow_digest_value or ("b" * 64)
        self.observe_calls = []
        self.mutate_calls = []
        self.verify_agent_calls = []
        self.mutated = set()

    def check_location(self):
        return {"id": self.location, "name": self.location_name,
                "companyId": "provider-company-fixture"}

    def preflight(self, plan):
        result = {
            "companyId": plan["companyId"], "workspaceId": plan["workspaceId"],
            "locationId": plan["locationId"], "campaignId": plan["campaignId"],
            "revision": plan["revision"], "verifiedLine": plan["number"],
            "verifiedUrl": plan["url"], "nativeOnly": True,
            "guardAuthenticated": True, "ownershipEnforced": True,
            "owner": plan["owner"], "backupOwner": plan["backupOwner"],
            "goalReady": True, "workflowApi": self.routes["workflowApi"],
            "workflowDriver": self.routes.get("workflowDriver"),
            "responderBinding": self.record,
            "agentApi": self.routes.get("agentApi"),
            "agentActionsApi": self.routes.get("agentActionsApi"),
            "appOrigin": self.origin, "locationName": self.location_name,
        }
        if plan["goal"] == "book":
            fields = plan["goalFields"]
            calendar = {
                "locationId": plan["locationId"], "active": True,
                "timeZone": fields["timeZone"],
            }
            if "calendarId" in fields:
                calendar["id"] = fields["calendarId"]
            if "bookingLink" in fields:
                calendar["url"] = fields["bookingLink"]
            result["calendar"] = calendar
        return result

    def verify_agent(self, plan, bindings, readiness, *, armed):
        self.verify_agent_calls.append((copy.deepcopy(bindings), armed))

    def agent_action_capture(self, *args, **kwargs):
        raise AssertionError("external path must not call agent_action_capture")

    def ensure_agent(self, *args, **kwargs):
        raise AssertionError("external path must not call ensure_agent")

    def agent_settings(self, *args, **kwargs):
        raise AssertionError("external path must not call agent_settings")

    def sms_primary(self, *args, **kwargs):
        raise AssertionError("external path must not call sms_primary")

    def _receipt(self, name, plan, bindings, key):
        base = {
            "locationId": plan["locationId"], "campaignId": plan["campaignId"],
            "revision": plan["revision"], "operationKey": key,
        }
        if name == "workflow-handoff":
            base.update({
                "id": bindings["workflowId"], "status": "published",
                "eligibilityBeforeAssignment": True, "singleResponder": True,
                "parallelRouteCount": 0, "openingMode": "assignment-owned",
                "skill44Receipt": bindings.get("skill44Receipt") or "skill44-receipt-fixture",
            })
        elif name == "deployment-prepare":
            base.update({"id": "hold-fixture",
                         "eligibleRouteBound": True, "trafficHeld": True,
                         "registrationReady": True})
        elif name == "deployment-open":
            base.update({"id": "open-fixture", "enrollmentOpen": True})
        elif name == "deployment-hold":
            base.update({"id": "hold-fixture", "enrollmentOpen": False})
        elif name == "deployment-resume-ready":
            base.update({"id": "resume-fixture", "sameRevision": True,
                         "permissionCurrent": True, "enrollmentOpen": False})
        elif name in ("workflow-draft", "prior-workflow-draft"):
            base.update({"id": bindings["workflowId"], "status": "draft"})
        elif name == "workflow-published":
            base.update({"id": bindings["workflowId"], "status": "published"})
        elif name == "page-resume":
            base.update({"id": bindings["pageId"], "pausedNotice": False})
        elif name == "page-pause":
            base.update({"id": bindings["pageId"], "pausedNotice": True})
        elif name == "page-publish":
            base.update({"id": bindings["pageId"], "url": plan["url"],
                         "published": True,
                         "pageContentDigest": bindings["pageContentDigest"]})
        elif name in ("agent-arm", "handoff-active"):
            raise AssertionError("external path must not run " + name)
        else:
            raise AssertionError("unexpected operation in fake bridge: " + name)
        return base

    def observe(self, name, plan, bindings, key):
        self.observe_calls.append((name, copy.deepcopy(bindings), key))
        return self._receipt(name, plan, bindings, key)

    def mutate(self, name, plan, bindings, key):
        self.mutate_calls.append((name, copy.deepcopy(bindings), key))
        if name in ("agent-arm", "handoff-active"):
            raise AssertionError("external path must not mutate " + name)
        return self._receipt(name, plan, bindings, key)["id"]


class ExternalLifecycleTests(unittest.TestCase):
    def setUp(self):
        # No external responder ships armable; the publish machinery is still exercised here.
        armable = patch.object(crm, "ARMABLE_RESPONDERS", RESPONDERS)
        armable.start()
        self.addCleanup(armable.stop)
        proven = patch("crm.dnd.valid_proof", return_value=True)
        proven.start()
        self.addCleanup(proven.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.state = _make_state(self.root, responder="openclaw")
        self.plan, self.job = _external_plan(self.state, "openclaw")
        self.record = _binding_record("openclaw")
        self.bindings = _external_bindings(
            self.plan, "openclaw", self.plan["responderDigest"])

    def tearDown(self):
        self._tmp.cleanup()

    def _install_mocks(self, bridge):
        return (
            patch.dict(os.environ, _state_env(self.state)),
            patch.object(crm, "HighLevel", return_value=Mock()),
            patch.object(crm, "managed_client", return_value=bridge),
            patch.object(crm, "require_fence", return_value=None),
            patch.object(crm, "draft_page", side_effect=lambda *args: {
                "funnelFolderId": "funnel-folder-fixture-1",
                "funnelId": "funnel-fixture-1",
                "stepId": "step-fixture-1",
                "pageId": "page-fixture-1",
                "pageContentDigest": hashlib.sha256(FRAGMENT.encode()).hexdigest(),
            }),
            patch.object(crm, "campaign_media_folder", return_value="media-folder-fixture"),
            patch.object(crm, "ensure_agent", side_effect=AssertionError("unexpected native agent")),
            patch.object(crm, "ensure_workflow", return_value={
                "id": "workflow-fixture-1",
                "workflowFolderId": "workflow-folder-fixture",
                "workflowDigest": "b" * 64,
            }),
            patch.object(crm, "verify_domain", return_value=None),
            patch.object(crm, "attach_domain", return_value=None),
        )

    def _run_install(self, responder="openclaw", bridge=None):
        job = _external_job(responder)
        bridge = bridge or FakeBridge(self.plan, self.record)
        journal_path = self.root / "crm-journal.json"
        events = []
        patches = self._install_mocks(bridge)
        with patches[0], patches[1], patches[2], patches[3], patches[4], \
                patches[5], patches[6], patches[7], patches[8], patches[9]:
            result = crm.install(job, FRAGMENT, journal_path,
                                 lambda name, status, details=None: events.append((name, status, details)))
        return result, bridge, events

    def test_draft_then_publish_requires_page_approval_before_binding(self):
        job = _external_job("openclaw")
        bridge = FakeBridge(self.plan, self.record)
        journal = self.root / "draft.json"
        patches = self._install_mocks(bridge)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], \
                patches[7], patches[8], patch.object(crm.publication, "ready") as ready, \
                patch.object(crm.native, "_load_skill6", return_value=(None, Mock())), \
                patch.object(crm.native, "managed_page"), patch.object(crm.native, "bind_domain") as bind, \
                patch.dict(os.environ, {"GOHIGHLEVEL_DRAFT_ONLY": "1"}):
            def install():
                return crm.install(job, FRAGMENT, journal, lambda *args: None)

            draft = install()
            self.assertFalse(draft["published"])
            ready.assert_not_called()
            bind.assert_not_called()
            os.environ["GOHIGHLEVEL_DRAFT_ONLY"] = "0"
            ready.side_effect = InstallationBlocked("missing page approval")
            with self.assertRaisesRegex(InstallationBlocked, "missing page approval"):
                install()
            bind.assert_not_called()
            ready.side_effect = None
            published = install()
            self.assertTrue(published["published"])
            bind.assert_called_once()
            for key in ("pageId", "funnelId", "stepId", "url"):
                self.assertEqual(draft[key], published[key])
                self.assertEqual(bind.call_args.args[4][key], draft[key])

    def test_install_external_has_no_agent_lifecycle_and_returns_external_bindings(self):
        result, bridge, events = self._run_install()
        for key in EXTERNAL_BINDING_ORDER:
            self.assertIn(key, result)
            self.assertTrue(result[key])
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            self.assertNotIn(key, result)
        self.assertEqual(result["conversationResponder"], "openclaw")
        self.assertEqual(result["responderDigest"], self.plan["responderDigest"])
        self.assertEqual(result["workflowApi"], "managed")
        self.assertEqual(result["workflowDriver"], "skill44-draft")
        self.assertIs(result["published"], True)
        crm.plan.validate_external_bindings(result, self.plan)
        if "bindingDigest" in result:
            self.assertEqual(result["bindingDigest"],
                             crm.plan.external_binding_digest(result))
        self.assertFalse(any(name == "agent-arm" for name, *_ in bridge.observe_calls))
        self.assertFalse(any(name == "agent-arm" for name, *_ in bridge.mutate_calls))
        self.assertFalse(any(name == "handoff-active" for name, *_ in bridge.observe_calls))

    def test_command_pause_external_skips_agent_handoff_and_keeps_external_fields(self):
        plan = {**self.plan, "commandRevision": 2}
        job = _external_job(
            "openclaw", command="pause", commandRevision=2, runId="run-fixture",
            fence=FENCE, bindings={**self.bindings, "fragment": FRAGMENT},
            sourceRunId="source-run-fixture")
        job["approvals"] = {}
        bridge = FakeBridge(plan, self.record)
        journal_path = self.root / "pause-journal.json"
        events = []
        with patch.dict(os.environ, _state_env(self.state)), \
                patch.object(crm, "HighLevel", return_value=Mock()), \
                patch.object(crm, "managed_client", return_value=bridge), \
                patch.object(crm, "require_fence", return_value=None), \
                patch.object(crm, "verify_domain", return_value=None), \
                patch.object(crm.publication, "ready", return_value=None):
            result = crm.command(
                job, journal_path,
                lambda name, status, details=None: events.append((name, status, details)))
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            self.assertNotIn(key, result)
        self.assertEqual(result["conversationResponder"], "openclaw")
        self.assertEqual(result["responderDigest"], self.plan["responderDigest"])
        self.assertIs(result["published"], False)
        self.assertEqual(result["lifecycle"], "pause")
        observed_names = [name for name, *_ in bridge.observe_calls]
        self.assertIn("deployment-hold", observed_names)
        self.assertIn("workflow-draft", observed_names)
        self.assertIn("page-pause", observed_names)
        self.assertNotIn("handoff-active", observed_names)
        self.assertFalse(any(name in ("agent-arm", "handoff-active")
                             for name, *_ in bridge.mutate_calls))

    def test_command_resume_external_reactivates_without_agent_arm(self):
        plan = {**self.plan, "commandRevision": 2, "sourceRunId": "source-run-fixture"}
        full_bindings = {
            **self.bindings,
            "funnelFolderId": "funnel-folder-fixture-1",
            "funnelId": "funnel-fixture-1",
            "stepId": "step-fixture-1",
            "pageId": "page-fixture-1",
            "fragment": FRAGMENT,
            "mediaFolderId": "media-folder-fixture",
            "workflowFolderId": "workflow-folder-fixture",
        }
        base = _external_job("openclaw")
        job = {**base, "command": "resume", "commandRevision": 2,
               "runId": "run-fixture", "fence": FENCE,
               "sourceRunId": "source-run-fixture", "bindings": full_bindings,
               "approvals": {"plan": True, "crmWrites": True, "publish": True,
                             "nativeTranslation": False}}
        bridge = FakeBridge(plan, self.record)
        journal_path = self.root / "resume-journal.json"
        events = []
        with patch.dict(os.environ, _state_env(self.state)), \
                patch.object(crm, "HighLevel", return_value=Mock()), \
                patch.object(crm, "managed_client", return_value=bridge), \
                patch.object(crm, "require_fence", return_value=None), \
                patch.object(crm, "verify_domain", return_value=None), \
                patch.object(crm.publication, "ready", return_value=None):
            result = crm.command(
                job, journal_path,
                lambda name, status, details=None: events.append((name, status, details)))
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            self.assertNotIn(key, result)
        self.assertIs(result["published"], True)
        self.assertEqual(result["lifecycle"], "resume")
        self.assertEqual(result["conversationResponder"], "openclaw")
        observed_names = [name for name, *_ in bridge.observe_calls]
        self.assertIn("deployment-resume-ready", observed_names)
        self.assertNotIn("agent-arm", observed_names)
        self.assertFalse(any(name == "agent-arm" for name, *_ in bridge.mutate_calls))

    def _use(self, responder):
        self.state = _make_state(self.root, "route-" + responder, responder=responder)
        self.plan, _ = _external_plan(self.state, responder)
        self.record = _binding_record(responder)

    def test_install_and_resume_refuse_to_arm_either_responder(self):
        for responder in RESPONDERS:
            self._use(responder)
            saved = _external_bindings(
                self.plan, responder, self.plan["responderDigest"], fragment=FRAGMENT,
                mediaFolderId="media-folder-fixture", workflowFolderId="workflow-folder-fixture")
            resume = _external_job(
                responder, command="resume", commandRevision=2, runId="run-fixture", fence=FENCE,
                sourceRunId="source-run-fixture", bindings=saved)
            for route in ("install", "resume"):
                bridge = FakeBridge(self.plan, self.record)
                with self.subTest(responder=responder, route=route), \
                        patch.object(crm, "ARMABLE_RESPONDERS", ()), \
                        self.assertRaisesRegex(InstallationBlocked, "cannot be armed"):
                    if route == "install":
                        self._run_install(responder, bridge)
                    else:
                        with patch.dict(os.environ, _state_env(self.state)), \
                                patch.object(crm, "HighLevel", return_value=Mock()), \
                                patch.object(crm, "managed_client", return_value=bridge), \
                                patch.object(crm, "require_fence", return_value=None), \
                                patch.object(crm, "verify_domain", return_value=None), \
                                patch.object(crm.publication, "ready", return_value=None):
                            crm.command(resume, self.root / (responder + "-resume.json"), lambda *args: None)
                names = [name for name, *_ in bridge.mutate_calls]
                self.assertNotIn("deployment-open", names)
                self.assertNotIn("page-publish" if route == "install" else "page-resume", names)

    def test_import_adoption_refuses_to_arm_either_responder(self):
        identity = {
            "locationId": LOCATION, "companyId": COMPANY, "workspaceId": WORKSPACE,
            "installationId": INSTALLATION, "permissionRevision": PERMISSION,
            "tenantId": TENANT, "origin": ORIGIN,
        }
        worker_root = _private_dir(self.root / "worker-root")
        for responder in RESPONDERS:
            self._use(responder)
            answers = {**_answers("guide"), "style": "3"}
            approvals = {"plan": True, "crmWrites": True, "publish": True, "nativeTranslation": False}
            plan, _ = _external_plan(self.state, responder, answers=answers, approvals=approvals,
                                     goal="guide", prefix="EXT7")
            saved = _external_bindings(
                plan, responder, plan["responderDigest"], fragment=FRAGMENT, imported=True,
                transferId="transfer-fixture", mediaFolderId="media-folder-fixture",
                workflowFolderId="workflow-folder-fixture")
            job = _base_job(
                goal="guide", answers=answers, approvals=approvals, conversationResponder=responder,
                responderDigest=plan["responderDigest"], version="ad-to-text.v1", command="install",
                runId="run-worker-fixture", planDigest="plan-digest-fixture",
                expires=int(time.time() * 1000) + 3_600_000, bindings=saved)
            observed = dict(saved, published=True, singleResponder=True, contentDigest=plan["fragmentDigest"],
                            planDigest="plan-digest-fixture", url=plan["url"])
            for armable, opened in ((RESPONDERS, ["deployment-prepare", "deployment-open"]), ((), [])):
                posts = []

                def fake_post(action, data, signed=False, **kwargs):
                    posts.append((action, data))
                    if action == "claim":
                        return {"job": copy.deepcopy(job), "fence": FENCE}
                    return {"ok": True, "receipt": True}

                with self.subTest(responder=responder, armable=bool(armable)), \
                        patch.object(crm, "ARMABLE_RESPONDERS", armable), \
                        patch.dict(os.environ, _full_identity_env(self.state)), \
                        patch.object(worker, "state", return_value=worker_root), \
                        patch.object(worker, "service_scope", return_value=identity), \
                        patch.object(worker, "post", side_effect=fake_post), \
                        patch.object(crm, "_verify_readiness", return_value=None), \
                        patch.object(crm, "verify_domain", return_value=None), \
                        patch.object(crm.provider, "managed_client",
                                     return_value=FakeBridge(plan, self.record)), \
                        patch.object(crm.captured, "run_capture", return_value=observed):
                    self.assertIs(worker.install_one(), True)
                    self.assertEqual(
                        [data["operation"] for action, data in posts if action == "deployment"], opened)

    def test_reconcile_import_external_produces_external_bindings_without_agent_capture(self):
        plan = {**self.plan, "commandRevision": 1}
        digest_fragment = hashlib.sha256(FRAGMENT.encode()).hexdigest()
        workflow_digest = "b" * 64
        skill44_receipt = "d" * 64
        saved = {
            **self.bindings,
            "funnelFolderId": "funnel-folder-fixture-1",
            "funnelId": "funnel-fixture-1",
            "stepId": "step-fixture-1",
            "pageId": "page-fixture-1",
            "workflowId": "workflow-fixture-1",
            "funnelFolderId": "funnel-folder-fixture-1",
            "mediaFolderId": "media-folder-fixture",
            "workflowFolderId": "workflow-folder-fixture",
            "fragment": FRAGMENT,
            "workflowDigest": workflow_digest,
            "skill44Receipt": skill44_receipt,
            "url": plan["url"],
            "pageContentDigest": digest_fragment,
            "conversationResponder": "openclaw",
            "responderDigest": plan["responderDigest"],
        }
        observed = {
            "contentDigest": plan["fragmentDigest"], "published": True,
            "singleResponder": True, "url": plan["url"],
            "funnelFolderId": saved["funnelFolderId"],
            "funnelId": saved["funnelId"], "stepId": saved["stepId"],
            "pageId": saved["pageId"], "workflowId": saved["workflowId"],
            "mediaFolderId": saved["mediaFolderId"],
            "workflowFolderId": saved["workflowFolderId"],
            "workflowDigest": workflow_digest,
            "skill44Receipt": skill44_receipt,
            "conversationResponder": "openclaw",
            "responderDigest": plan["responderDigest"],
        }
        bridge = FakeBridge(plan, self.record, workflow_digest_value=workflow_digest)
        with patch.dict(os.environ, _state_env(self.state)), \
                patch.object(crm, "verify_domain", return_value=None):
            bindings = crm.reconcile_import(bridge, plan, saved, observed)
        for key in EXTERNAL_BINDING_ORDER:
            self.assertIn(key, bindings)
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            self.assertNotIn(key, bindings)
        self.assertEqual(bindings["conversationResponder"], "openclaw")
        self.assertEqual(bindings["responderDigest"], plan["responderDigest"])
        self.assertEqual(bindings["workflowApi"], "managed")
        self.assertEqual(bindings["workflowDriver"], "skill44-draft")
        self.assertIs(bindings["published"], True)
        self.assertEqual(bindings["pageContentDigest"], digest_fragment)
        self.assertEqual(bindings["workflowDigest"], workflow_digest)
        self.assertEqual(bindings["skill44Receipt"], skill44_receipt)
        crm.plan.validate_external_bindings(bindings, plan)

        for name, change in {
            "saved-responder": lambda s, o: s.update(
                conversationResponder="crm_sender_pro"),
            "saved-digest": lambda s, o: s.update(
                responderDigest="0" * 64),
            "observed-url": lambda s, o: o.update(url="https://other.example.test/"),
            "observed-published": lambda s, o: o.update(published=False),
        }.items():
            changed_saved = copy.deepcopy(saved)
            changed_observed = copy.deepcopy(observed)
            change(changed_saved, changed_observed)
            with self.subTest(case=name), self.assertRaises(
                    (InstallationBlocked, ValueError)):
                with patch.dict(os.environ, _state_env(self.state)), \
                        patch.object(crm, "verify_domain", return_value=None):
                    crm.reconcile_import(bridge, plan, changed_saved, changed_observed)

    def test_install_rejects_external_job_without_verified_files_before_provider(self):
        bad_state = _make_state(self.root, "bad-install-state", responder="openclaw")
        _write_private(bad_state / "installation-responder.json",
                       _binding_record("crm_sender_pro"))
        job = _external_job("openclaw")
        with patch.dict(os.environ, _state_env(bad_state)), \
                patch.object(crm, "HighLevel", side_effect=AssertionError("HighLevel touched")) as api, \
                patch.object(crm, "managed_client", side_effect=AssertionError("managed_client touched")) as managed, \
                patch.object(crm, "open_journal", side_effect=AssertionError("journal touched")) as journal, \
                patch.object(crm, "require_fence", return_value=None):
            with self.assertRaises((InstallationBlocked, ValueError)):
                crm.install(job, FRAGMENT, self.root / "unused-journal.json",
                            lambda *args, **kwargs: None)
            api.assert_not_called()
            managed.assert_not_called()
            journal.assert_not_called()


class ExternalWorkerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.state = _make_state(self.root, responder="openclaw")
        self.worker_root = _private_dir(self.root / "worker-root")
        self.identity = {
            "locationId": LOCATION, "companyId": COMPANY, "workspaceId": WORKSPACE,
            "installationId": INSTALLATION, "permissionRevision": PERMISSION,
            "tenantId": TENANT, "origin": ORIGIN,
        }

    def tearDown(self):
        self._tmp.cleanup()

    def _worker_job(self, **changes):
        job = _base_job(
            goal="guide",
            answers={**_answers("guide"), "style": "3"},
            approvals={"plan": True, "crmWrites": True, "publish": True,
                       "nativeTranslation": False},
            conversationResponder="openclaw",
            responderDigest=digest(_binding_record("openclaw")),
            version="ad-to-text.v1", command="install", runId="run-worker-fixture",
            planDigest="plan-digest-fixture",
            expires=int(time.time() * 1000) + 3_600_000,
            bindings={},
        )
        job.update(changes)
        return job

    def test_no_external_responder_can_be_armed(self):
        self.assertEqual(crm.ARMABLE_RESPONDERS, ())  # until the sealed stop check passes
        for responder in RESPONDERS:
            state = _make_state(self.root, "arm-" + responder, responder=responder)
            plan, job = _external_plan(state, responder)
            with self.subTest(responder=responder), patch.dict(os.environ, _state_env(state)), \
                    self.assertRaisesRegex(InstallationBlocked, "cannot be armed"):
                crm._require_external_install_responder(job, plan)

    @patch.object(crm, "ARMABLE_RESPONDERS", ("openclaw",))  # the proof gate, for when openclaw is let back in
    def test_openclaw_is_armed_only_with_a_live_stop_proof_and_sender_pro_never(self):
        import time
        from crm import dnd
        for responder in RESPONDERS:
            state = _make_state(self.root, "proof-" + responder, responder=responder)
            plan, job = _external_plan(state, responder)
            _write_private(state / "stop-enforcement.json", {
                "schema": dnd.SCHEMA, "locationId": LOCATION, "number": LINE,
                "observedAt": int(time.time()), **dict.fromkeys(dnd.FLAGS, True)})
            with self.subTest(responder=responder), patch.dict(os.environ, _full_identity_env(state)):
                if responder == "openclaw":
                    crm._require_external_install_responder(job, plan)
                else:
                    with self.assertRaisesRegex(InstallationBlocked, "cannot be armed"):
                        crm._require_external_install_responder(job, plan)

    def _adopt(self, responder, *, proven):
        """Run the real worker and the real reconcile_import over an imported deployment."""
        import time
        from crm import captured, dnd
        state = _make_state(self.root, f"adopt-{responder}-{proven}", responder=responder)
        job = self._worker_job(conversationResponder=responder,
                               responderDigest=digest(_binding_record(responder)),
                               adoptionOnly=True, adoptionId="transfer-fixture")
        with patch.dict(os.environ, _state_env(state)):
            plan = crm.plan.install_plan(job, FRAGMENT)
        saved = _external_bindings(
            plan, responder, plan["responderDigest"], mediaFolderId="media-folder-fixture",
            workflowFolderId="workflow-folder-fixture", url=plan["url"], fragment=FRAGMENT,
            pageContentDigest=hashlib.sha256(FRAGMENT.encode()).hexdigest(),
            workflowDigest="b" * 64, skill44Receipt="d" * 64)
        saved.pop("bindingDigest", None)
        job["bindings"] = {**saved, "imported": True, "transferId": "transfer-fixture"}
        observed = {**{key: saved[key] for key in (
            "funnelFolderId", "mediaFolderId", "workflowFolderId", "funnelId", "pageId", "stepId",
            "workflowId", "url", "skill44Receipt", "workflowDigest")},
            "published": True, "singleResponder": True, "planDigest": job["planDigest"],
            "contentDigest": plan["fragmentDigest"]}
        if proven:
            _write_private(state / "stop-enforcement.json", {
                "schema": dnd.SCHEMA, "locationId": LOCATION, "number": LINE,
                "observedAt": int(time.time()), **dict.fromkeys(dnd.FLAGS, True)})
        posts = []

        def fake_post(action, data, signed=False, **kwargs):
            posts.append((action, copy.deepcopy(data)))
            if action == "claim":
                return {"job": copy.deepcopy(job), "fence": FENCE}
            return {"ok": True, "receipt": "receipt-fixture"}

        with patch.dict(os.environ, _full_identity_env(state)), \
                patch.object(worker, "state", return_value=self.worker_root), \
                patch.object(worker, "service_scope", return_value=self.identity), \
                patch.object(worker, "post", side_effect=fake_post), \
                patch.object(crm, "_verify_readiness", return_value=None), \
                patch.object(crm, "verify_domain", return_value=None), \
                patch.object(crm.provider, "managed_client",
                             return_value=FakeBridge(plan, _binding_record(responder))), \
                patch.object(captured, "run_capture", return_value=observed), \
                patch.object(notices, "bind_page_task", return_value=None):
            worker.install_one()
        opened = [data["operation"] for action, data in posts if action == "deployment"]
        final = [data["final"] for _, data in posts if data.get("final")]
        stopped = [json.loads(path.read_text()) for path in self.worker_root.glob("*/interruption.json")]
        for path in self.worker_root.glob("*/interruption.json"):
            path.unlink()
        return [(item["stage"], item["kind"]) for item in stopped], opened, final

    @patch.object(crm, "ARMABLE_RESPONDERS", ("openclaw",))
    def test_import_adoption_opens_nothing_unless_the_responder_is_armable(self):
        for responder, proven in (("openclaw", False), ("crm_sender_pro", True)):
            with self.subTest(responder=responder):
                self.assertEqual(self._adopt(responder, proven=proven),
                                 ([("tracking", "InstallationBlocked")], [], ["Needs attention"]))
        self.assertEqual(self._adopt("openclaw", proven=True),
                         ([], ["deployment-prepare", "deployment-open"], ["Published"]))

    def test_install_one_rejects_bad_external_state_binding_before_claim_and_provider(self):
        bad = _make_state(self.root, "worker-bad-binding", responder="openclaw",
                          binding_scope=_responder_scope(locationId="other-location"))
        calls = []
        with patch.dict(os.environ, _full_identity_env(bad)), \
                patch.object(worker, "state", return_value=self.worker_root), \
                patch.object(worker, "service_scope", return_value=self.identity), \
                patch.object(worker, "post", side_effect=lambda *a, **k: calls.append((a, k))) as post, \
                patch.object(crm, "install", side_effect=AssertionError("crm.install touched")) as install, \
                patch.object(crm.provider, "managed_client",
                             side_effect=AssertionError("managed_client touched")) as managed:
            with self.assertRaises((InstallationBlocked, RuntimeError, ValueError)):
                worker.install_one()
            post.assert_not_called()
            install.assert_not_called()
            managed.assert_not_called()
        self.assertEqual(calls, [])

    def test_install_one_does_not_add_agent_name_to_external_bindings(self):
        job = self._worker_job()
        # Build a valid bound external result as crm.install would return it.
        plan, _ = _external_plan(self.state, "openclaw", answers={
            **_answers("guide"), "style": "3"},
            approvals={"plan": True, "crmWrites": True, "publish": True,
                       "nativeTranslation": False},
            goal="guide", prefix="EXT7")
        external_bindings = _external_bindings(
            plan, "openclaw", plan["responderDigest"],
            mediaFolderId="media-folder-fixture",
            workflowFolderId="workflow-folder-fixture",
            published=True)
        external_bindings.pop("bindingDigest", None)
        bridge = Mock()
        bridge.preflight.return_value = {}
        post_calls = []

        def fake_post(action, data, signed=False, **kwargs):
            post_calls.append((action, copy.deepcopy(data)))
            if action == "claim":
                return {"job": copy.deepcopy(job), "fence": FENCE}
            return {"ok": True}

        with patch.dict(os.environ, _full_identity_env(self.state)), \
                patch.object(worker, "state", return_value=self.worker_root), \
                patch.object(worker, "service_scope", return_value=self.identity), \
                patch.object(worker, "post", side_effect=fake_post), \
                patch.object(crm, "_verify_readiness", return_value=None), \
                patch.object(crm.provider, "managed_client", return_value=bridge), \
                patch.object(crm, "install", return_value=external_bindings), \
                patch.object(render, "render", return_value=FRAGMENT), \
                patch.object(creative, "produce", return_value=["ad-1", "ad-2", "ad-3", "ad-4"]), \
                patch.object(notices, "bind_page_task", return_value=None):
            self.assertIs(worker.install_one(), True)

        self.assertEqual([data.get("namePolicyVersion") for action, data in post_calls
                          if action == "claim"], ["2"])
        reported = []
        for action, data in post_calls:
            if isinstance(data, dict) and isinstance(data.get("bindings"), dict):
                if "conversationResponder" in data["bindings"]:
                    reported.append(data["bindings"])
        self.assertTrue(reported, post_calls)
        final = reported[-1]
        for key in FORBIDDEN_EXTERNAL_BINDING_KEYS:
            self.assertNotIn(key, external_bindings)
            self.assertNotIn(key, final)
        self.assertEqual(final["conversationResponder"], "openclaw")
        self.assertEqual(final["responderDigest"], plan["responderDigest"])
        self.assertNotIn("translationReceipt", json.dumps(final))
        self.assertNotIn("agentName", json.dumps(final))
        self.assertNotIn("agentId", json.dumps(final))


if __name__ == "__main__":
    unittest.main()
