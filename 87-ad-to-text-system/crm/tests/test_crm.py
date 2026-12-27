"""Deferred suite. Invoke only after the entire Ad to Text product is assembled."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

crm = importlib.import_module("crm")
journal = importlib.import_module("crm.journal")
plan = importlib.import_module("crm.plan")
provider = importlib.import_module("crm.provider")


class JournalTests(unittest.TestCase):
    def test_lost_response_reconciles_same_resource_without_replaying_write(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            calls = []
            provider_rows = {}

            def lost(key):
                calls.append(key)
                provider_rows[key] = {"id": "one", "status": "draft"}
                raise TimeoutError

            def observe(_id, key):
                return provider_rows.get(key)

            scope = {"locationId": "test"}
            with self.assertRaises(TimeoutError), journal.open_journal(path, scope) as state:
                state.apply("create", {"draft": True}, lost, observe, ("status",))
            with journal.open_journal(path, scope) as state:
                receipt = state.apply("create", {"draft": True}, lost, observe, ("status",))
            self.assertEqual(receipt, {"id": "one", "status": "draft"})
            self.assertEqual(len(calls), 1)

    def test_unknown_receipt_cannot_try_same_mutation_or_another_intent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"

            def interrupted(_key):
                raise TimeoutError

            absent = lambda _id, _key: None
            with self.assertRaises(TimeoutError), journal.open_journal(path, {}) as state:
                state.apply("draft", {"revision": 1}, interrupted, absent, ())
            with self.assertRaises(journal.InstallationBlocked), journal.open_journal(path, {}) as state:
                state.apply("draft", {"revision": 1}, self.fail, absent, ())
            with self.assertRaises(journal.InstallationBlocked), journal.open_journal(path, {}) as state:
                state.apply("draft", {"revision": 2}, self.fail, absent, ())

    def test_an_existing_id_cannot_switch_locations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            with journal.open_journal(path, {"locationId": "one"}) as state:
                state.apply("draft", {"x": True}, self.fail, lambda _id, _key: {"id": "one"}, ())
            with self.assertRaises(journal.InstallationBlocked), journal.open_journal(path, {"locationId": "two"}):
                self.fail("foreign journal was opened")


def example_job():
    return {
        "companyId": "test-business", "workspaceId": "test-workspace", "locationId": "test-location",
        "campaignId": "test-campaign", "revision": 1, "goal": "book", "number": "+12025550126",
        "pilotOnly": True, "installationId": "install-test", "permissionRevision": "grant-test", "prefix": "TST7", "publicBase": "https://register.example.test/api/ad-to-text", "visitScope": "scope-one",
        "approvals": {"plan": True, "nativeTranslation": True, "crmWrites": True},
        "answers": {"offer": "A review", "line": "+12025550126", "reply": "How can I help?", "voice": "warm",
                    "objection": "gentle", "owner": "owner-one", "backupOwner": "owner-two",
                    "founder": "Test owner", "facts": "An appointment", "timeZone": "America/New_York",
                    "calendarId": "calendar-one", "domain": "client.example.test", "path": "/review",
                    "paymentSource": "irrelevant"},
    }


class RecoveryTests(unittest.TestCase):
    def test_missing_installation_root_is_never_recreated(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve() / "volume" / "state"
            root.parent.mkdir()
            with patch.dict(os.environ, {"AD_TO_TEXT_CRM_STATE_DIR": str(root)}, clear=True):
                with self.assertRaises(journal.InstallationBlocked), journal.open_journal(root / "run" / "job.json", {}):
                    self.fail("Missing installation root accepted")
            self.assertFalse(root.exists())

    def test_lost_publication_response_only_reconciles_exact_receipt(self):
        job, bridge = example_job(), Mock()
        bridge.routes = {"workflowApi": "managed", "workflowDriver": "skill44-draft"}
        bindings = {"workflowId": "saved", "workflowDigest": "graph", "workflowDriver": "skill44-draft"}
        bridge.mutate.side_effect = TimeoutError()
        bridge.observe.return_value = None
        with tempfile.TemporaryDirectory() as folder, patch.object(crm, "require_fence"):
            def publish():
                with journal.open_journal(Path(folder) / "job.json", {}) as state:
                    return crm._set_workflow(state, None, bridge, job, bindings, True, "managed")
            with self.assertRaises(TimeoutError):
                publish()
            with self.assertRaises(journal.InstallationBlocked):
                publish()
            receipt = dict(job, status="published", id="other", operationKey=bridge.mutate.call_args.args[-1])
            bridge.observe.return_value = receipt
            with self.assertRaises(journal.InstallationBlocked):
                publish()
            receipt["id"] = "saved"
            self.assertEqual(publish()["id"], "saved")
        bridge.mutate.assert_called_once()

    def test_creative_restart_reconciles_only_the_interrupted_variant(self):
        import creative

        job = dict(example_job(), runId="run", planDigest="plan", capCents=0)
        job["approvals"]["suppliedArt"] = True
        job["answers"]["audience"] = "visitors"
        images = {variant: variant.encode() for variant in "ABCD"}
        assets = {}
        calls = []

        def upload(meta, path, journal_root, *, recover_digest=None):
            calls.append((path.stem, recover_digest))
            if len(calls) == 1:
                raise TimeoutError()
            return "https://media.example.test/" + path.name

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            workspace = root / "creative"
            workspace.mkdir()
            for variant, data in images.items():
                job["answers"]["art" + variant] = variant
                (workspace / variant).write_bytes(data)
                assets[variant] = {"file": variant, "sha256": creative._digest(data)}
            with patch.object(creative, "_supplied_assets", return_value=assets), \
                    patch.object(creative, "_normalize_image", side_effect=lambda src, *a, **kw: creative._digest(src.read_bytes())):
                with self.assertRaises(TimeoutError):
                    creative.produce(job, root, Mock(), upload)
                self.assertEqual(len(creative.produce(job, root, Mock(), upload)), 4)
        self.assertEqual(calls, [("creative-A", None), ("creative-A", creative._digest(images["A"])),
                                 ("creative-B", None), ("creative-C", None), ("creative-D", None)])

    def test_interrupted_media_upload_reuses_only_original_journal_and_raster(self):
        import hashlib
        from crm import media

        job = example_job()
        data = b"\x89PNG\r\n\x1a\nfixture"
        checksum = hashlib.sha256(data).hexdigest()
        api = Mock(location=job["locationId"])
        api.request.side_effect = TimeoutError()
        remote = {"id": "saved", "url": "https://media.example.test/saved.png"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            image = root / "image.png"
            image.write_bytes(data)
            with patch.dict(os.environ, {"AD_TO_TEXT_CRM_STATE_DIR": str(root)}, clear=True), \
                    patch.object(media, "HighLevel", return_value=api), \
                    patch.object(media, "ensure_media_folder", return_value="folder"), \
                    patch.object(media, "_unique", return_value=None) as lookup:
                with self.assertRaises(TimeoutError):
                    media.upload_media(job, image, root)
                with self.assertRaises(journal.InstallationBlocked):
                    media.upload_media(job, image, root, recover_digest=checksum)
                lookup.return_value = remote
                self.assertEqual(media.upload_media(job, image, root, recover_digest=checksum), remote["url"])
                image.write_bytes(data + b"changed")
                with self.assertRaises(journal.InstallationBlocked):
                    media.upload_media(job, image, root, recover_digest=checksum)
                image.write_bytes(data)
                next(root.glob("*/media.json")).rename(root / "missing.json")
                with self.assertRaises(journal.InstallationBlocked):
                    media.upload_media(job, image, root, recover_digest=checksum)
        api.request.assert_called_once()


class PlanTests(unittest.TestCase):
    @patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"})
    def test_reviewed_name_policy_is_shared_by_preview_and_install(self):
        job = example_job()
        answers = job["answers"]
        answers["goal"] = job["goal"]
        fragment = "<a>Text Me Now</a>"
        legacy = plan.conversation_preview(answers)
        self.assertEqual(legacy["promptDigest"],
                         "80ab871e044dd0ecf132ef232e2ba214f80c5ea7e8bb34fbd1d79293a15894d8")
        self.assertEqual(legacy["prompt"], plan.install_plan(job, fragment)["prompt"])
        answers["namePolicyVersion"] = "2"
        prompt = plan.conversation_preview(answers)["prompt"]
        self.assertEqual(prompt, plan.install_plan(job, fragment)["prompt"])
        self.assertIn("skip any name question", prompt)
        self.assertIn("only after giving value", prompt)
        self.assertIn("Continue without it", prompt)
        self.assertIn("actual booking requires a name", prompt)
        self.assertNotIn("unless the required action needs it", prompt)
        for value in (None, 2, "1", "3", "", "2 ", True):
            answers["namePolicyVersion"] = value
            with self.subTest(version=value), self.assertRaises(crm.InstallationBlocked):
                plan.conversation_preview(answers)
            with self.subTest(version=value), self.assertRaises(crm.InstallationBlocked):
                plan.install_plan(job, fragment)

    @patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"})
    def test_only_goal_specific_fields_and_trusted_guard(self):
        chosen = plan.install_plan(example_job(), "<a>Text Me Now</a>")
        self.assertEqual(chosen["guard"], "https://private.example.test/v1/guard")
        self.assertEqual(chosen["registration"], "https://register.example.test/api/ad-to-text/visits")
        self.assertEqual(chosen["goalFields"], {"timeZone": "America/New_York", "calendarId": "calendar-one"})
        self.assertFalse(chosen["publish"])

    @patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"})
    def test_booking_calendar_and_link_match_the_native_contract_without_new_required_fields(self):
        for value in (" calendar-one", "calendar.one", 7):
            job = example_job()
            job["answers"]["calendarId"] = value
            with self.assertRaises(crm.InstallationBlocked):
                plan.install_plan(job, "<a>Text Me Now</a>")
        booking = example_job()
        booking["answers"]["bookingLink"] = "   "
        with self.assertRaises(crm.InstallationBlocked):
            plan.install_plan(booking, "<a>Text Me Now</a>")
        link_only = example_job()
        link_only["answers"]["calendarId"] = ""
        link_only["answers"]["bookingLink"] = "https://book.example.test/widget/bookings/review"
        chosen = plan.install_plan(link_only, "<a>Text Me Now</a>")
        self.assertNotIn("calendarId", chosen["goalFields"])
        self.assertEqual(chosen["goalFields"]["bookingLink"], link_only["answers"]["bookingLink"])

    @patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"})
    def test_booking_readiness_requires_a_calendar_object(self):
        chosen = plan.install_plan(example_job(), "<a>Text Me Now</a>")
        readiness = {key: chosen[key] for key in ("companyId", "workspaceId", "locationId", "campaignId", "revision")}
        readiness.update(verifiedLine=chosen["number"], verifiedUrl=chosen["url"],
                         nativeOnly=True, guardAuthenticated=True, ownershipEnforced=True,
                         owner=chosen["owner"], backupOwner=chosen["backupOwner"],
                         goalReady=True, calendar=None)
        with self.assertRaises(crm.InstallationBlocked):
            crm._verify_readiness(chosen, readiness)

    @patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"})
    def test_revoked_scope_blocks_before_any_mutation(self):
        job = example_job()
        job["approvals"]["nativeTranslation"] = False
        with patch.object(crm, "HighLevel") as api, self.assertRaises(crm.InstallationBlocked):
            crm.install(job, "<a>Text Me Now</a>", Path("/unused"), self.fail)
        api.assert_not_called()


class GuardedWorkflowTests(unittest.TestCase):
    def test_catalog_mismatch_keeps_campaign_inactive(self):
        chosen = {"locationId": "test-location"}
        with self.assertRaises(crm.InstallationBlocked):
            provider.compile_workflow(chosen, {}, {}, {})

    def test_workflow_status_revision_does_not_mask_graph_edits(self):
        a = {"version": 1, "triggers": [{"type": "one"}]}
        b = {"version": 2, "triggers": [{"type": "one"}]}
        c = {"version": 2, "triggers": [{"type": "two"}]}
        self.assertEqual(provider.workflow_digest(a), provider.workflow_digest(b))
        self.assertNotEqual(provider.workflow_digest(a), provider.workflow_digest(c))


class FencingTests(unittest.TestCase):
    def test_rejects_missing_uuid_and_fails_closed_on_unconfirmed_fence(self):
        fence = importlib.import_module("crm.fence")
        self.assertTrue(fence.valid_fence("68ceb4c9-048c-4cd0-880f-03736cfd568b"))
        self.assertFalse(fence.valid_fence(1))
        self.assertFalse(fence.valid_fence("not-a-uuid"))

        @fence.fenced
        def fenced_call(_):
            fence.require_fence()

        with self.assertRaises(crm.InstallationBlocked):
            fenced_call({"runId": "example-run", "fence": ""})


class CaptureRegistryTests(unittest.TestCase):
    def test_profile_scope_is_exact_and_partial_sections_are_reported(self):
        import time

        registry = importlib.import_module("crm.registry")
        duration = int(time.time())
        scope = plan.identity(example_job())
        packet = {"schema": registry.PATCH, "scope": scope, "permissionRevision": "grant-test", "observations": [
            {"section": "locationName", "value": "Test Account", "approvalRef": "approval-1",
             "evidenceRef": "location-read", "observedAt": duration, "approved": True},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder).resolve()
            registry.assemble(directory, packet, now=duration)
            selected, expired = registry.profile(directory, scope, "grant-test", now=duration)
            self.assertEqual(selected["locationName"], "Test Account")
            self.assertEqual(expired, [])
            self.assertIn("agentActionCapture", registry.missing_inputs(
                {**selected, "routes": {"agentActionsApi": "v3"}}, goal="book", phase="agent"))
            with self.assertRaises(crm.InstallationBlocked):
                registry.profile(directory, {**scope, "campaignId": "another"}, "grant-test", now=duration)
            with self.assertRaises(crm.InstallationBlocked):
                registry.profile(directory, scope, "another-grant", now=duration)

    def test_observation_refresh_preserves_the_original_write_controls(self):
        registry = importlib.import_module("crm.registry")
        old = {"observedAt": 100, "section": "nativeOperations",
               "value": {"mutation": {"steps": ["write"]}, "readback": {"steps": ["previous"]}}}
        updated = {**old["value"], "readback": {"steps": ["current"]}}
        registry._review(old, updated, {"observedAt": 101, "replacesDigest": journal.digest(old["value"])})
        with self.assertRaises(crm.InstallationBlocked):
            registry._review(old, {**updated, "mutation": {"steps": ["another write"]}},
                             {"observedAt": 101, "replacesDigest": journal.digest(old["value"])})


class HighLevelInboundTests(unittest.TestCase):
    def test_verified_native_opt_out_remains_suppressed(self):
        inbound = importlib.import_module("crm.inbound")
        stamp = 1704067200000
        location, contact, thread, to, sender = "loc-1", "ct-1", "cv-1", "+12025550126", "+12025550111"
        job = {"locationId": location, "number": to, "pilot": True, "provider": "ghl"}
        route = {"locationId": location, "contactId": contact, "conversationId": thread, "receivingNumber": to}
        source = {"observedAtMs": stamp, "evidenceRef": "provider-readback"}
        raw = {"type": "InboundMessage", "locationId": location, "contactId": contact, "conversationId": thread,
               "messageId": "msg-1", "direction": "inbound", "messageType": "SMS", "dateAdded": "2024-01-01T00:00:00Z",
               "body": "", "status": "opt_out", "to": to, "from": sender}
        message = {**raw, "id": raw["messageId"], "messageType": "TYPE_SMS", "type": 2}
        readback = {"schema": "ats.ghl.inbound-readback.v1", "providerWebhookVerified": True,
                    "webhookEvidenceRef": "signed-hook", "message": {**source, "record": message},
                    "line": {**source, "locationId": location, "phoneNumber": to, "active": True, "smsCapable": True},
                    "contact": {**source, "locationId": location, "contactId": contact, "verifiedSender": sender},
                    "permission": {**source, **route, "globalDnd": False, "smsDnd": False,
                                   "locationSuppressed": False, "replyPermitted": True, "smsOptOut": False},
                    "ownership": {**source, **route, "owner": "none"}}
        observed = inbound.highlevel_sms(job, raw, readback, now_ms=stamp)
        trusted = {**readback, "ownership": {**readback["ownership"], "owner": "native_ghl", "activeAgentId": "agent-1"}}
        self.assertEqual(inbound.highlevel_sms(job, raw, trusted, now_ms=stamp)["activeAgentId"], "agent-1")
        no_identity = {**trusted, "ownership": {**readback["ownership"], "owner": "native_ghl"}}
        self.assertNotIn("activeAgentId", inbound.highlevel_sms(job, {**raw, "activeAgentId":"forged"}, no_identity, now_ms=stamp))
        stale = {**trusted, "ownership": {**trusted["ownership"], "observedAtMs": stamp-200000}}
        with self.assertRaises(crm.InstallationBlocked):
            inbound.highlevel_sms(job, raw, stale, now_ms=stamp)
        custom = {**raw, "conversationProviderId": "custom-1"}
        record = {**message, "conversationProviderId": "custom-1", "type": 20, "messageType": "TYPE_CUSTOM_SMS"}
        proof = {**readback, "message": {**source, "record": record}}
        for label in ("SMS", "CUSTOM_SMS", "TYPE_CUSTOM_SMS"):
            event = {**custom, "messageType": label, "messageTypeString": "TYPE_CUSTOM_SMS", "messageTypeId": 20}
            self.assertTrue(inbound.highlevel_sms(job, event, proof, now_ms=stamp)["suppressed"])
        self.assertTrue(inbound.highlevel_sms(job, custom, proof, now_ms=stamp)["suppressed"])
        self.assertIsNone(inbound.highlevel_sms(job, {**custom, "messageType": "WHATSAPP"}, proof, now_ms=stamp))
        for conflict in ({"conversationProviderId": "other"}, {"messageTypeId": 2}, {"messageTypeId": 22},
                         {"messageTypeString": "TYPE_SMS"}, {"messageTypeId": "20"}, {"from": to}):
            with self.assertRaises(crm.InstallationBlocked):
                inbound.highlevel_sms(job, {**custom, **conflict}, proof, now_ms=stamp)
        for conflict in ({"type": 2}, {"type": 22}, {"to": sender}, {"conversationProviderId": ""}):
            with self.assertRaises(crm.InstallationBlocked):
                bad = {**proof, "message": {**source, "record": {**record, **conflict}}}
                inbound.highlevel_sms(job, custom, bad, now_ms=stamp)
        self.assertTrue(observed["optOut"])
        self.assertTrue(observed["suppressed"])
        self.assertFalse(observed["replyPermitted"])
        self.assertIsNone(inbound.highlevel_sms(job, {**raw, "to": "+12025550127"}, readback, now_ms=stamp))
        with self.assertRaises(crm.InstallationBlocked):
            inbound.highlevel_sms(job, raw, {**readback, "ownership": {**readback["ownership"], "contactId": "other"}},
                                  now_ms=stamp)
