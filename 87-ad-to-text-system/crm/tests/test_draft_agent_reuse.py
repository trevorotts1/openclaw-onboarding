"""Offline check: a draft-only edit may reuse an inactive prior native agent."""
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from crm import InstallationBlocked, digest
from crm.journal import digest as json_digest
from crm.plan import identity, install_plan
from crm.provider import native_agent_body


FRAGMENT = "<section>Text Me Now</section>"


def _job(prior_bindings):
    return {
        "companyId": "company-one", "workspaceId": "workspace-one",
        "locationId": "location-one", "campaignId": "campaign-one", "revision": 2,
        "goal": "guide", "number": "+12025550126", "pilotOnly": False,
        "installationId": "installation-one", "permissionRevision": "grant-one",
        "prefix": "TST7", "publicBase": "https://register.example.test/api/ad-to-text",
        "visitScope": "scope-one",
        "approvals": {"plan": True, "nativeTranslation": True, "crmWrites": True,
                      "publish": False},
        "bindings": prior_bindings,
        "answers": {
            "offer": "A review", "line": "+12025550126", "reply": "How can I help?",
            "voice": "warm", "objection": "gentle", "owner": "owner-one",
            "backupOwner": "owner-two", "founder": "Test owner", "facts": "A helpful review",
            "nextStep": "Send details", "destination": "https://offer.example.test/",
            "domain": "client.example.test", "path": "/review",
            "reentry": "once-per-campaign",
        },
    }


class _State:
    def __init__(self):
        self.state = {"scope": None, "operations": {}}

    def pin_routes(self, routes):
        pass

    def apply(self, name, intent, write, observe, fields, known_id=None):
        key = json_digest([self.state["scope"], name, json_digest(intent)])
        found = observe(known_id, key)
        if found is None:
            raise InstallationBlocked(f"{name}: unexpected mutation")
        return {"id": found["id"], **{field: found[field] for field in fields}}


class _Bridge:
    def __init__(self, mode):
        self.mode = mode
        self.verify_calls = []
        self.routes = {
            "installationId": "installation-one", "permissionRevision": "grant-one",
            "connectionRef": "credential-reference", "agentApi": "v3",
            "agentActionsApi": "v3", "workflowApi": "v3",
        }
        self.scope = None

    def preflight(self, plan):
        return {
            **{key: plan[key] for key in ("companyId", "workspaceId", "locationId", "campaignId", "revision")},
            "verifiedLine": plan["number"], "verifiedUrl": plan["url"],
            "nativeOnly": True, "guardAuthenticated": True, "ownershipEnforced": True,
            "owner": plan["owner"], "backupOwner": plan["backupOwner"], "goalReady": True,
            "agentApi": "v3", "agentActionsApi": "v3", "workflowApi": "v3",
            "knowledgeBaseIds": [], "appOrigin": "https://app.gohighlevel.com",
            "locationName": "Synthetic workspace",
        }

    def agent_action_capture(self, plan, agent_id):
        return {
            "workingHours": {"fixture": "hours"},
            "actions": [{"name": "ZHC ATS Stop", "type": "stopBot", "details": {"x": 1}}],
            "translationReceipt": "receipt-one",
        }

    def verify_agent(self, plan, bindings, readiness, *, armed):
        self.verify_calls.append((dict(bindings), armed))
        expected = "auto-pilot" if armed else "off"
        if self.mode != expected:
            raise InstallationBlocked("Native agent settings no longer match the approved playbook")

    def observe(self, name, plan, bindings, key):
        if name != "workflow-handoff":
            raise AssertionError("unexpected observe " + name)
        return {
            "id": bindings["workflowId"], "locationId": plan["locationId"],
            "campaignId": plan["campaignId"], "revision": plan["revision"],
            "operationKey": key, "skill44Receipt": "skill44-receipt",
            "status": "draft", "eligibilityBeforeAssignment": True,
            "singleResponder": True, "parallelRouteCount": 0,
            "openingMode": "assignment-owned",
        }

    def mutate(self, *args, **kwargs):
        raise AssertionError("draft-only reuse must not mutate")


class _Api:
    def __init__(self, location, mode):
        self.location = location
        self.mode = mode
        self.requests = []

    def request(self, method, path, *, version="v3", query=None, body=None, multipart=None):
        self.requests.append((method, path, version))
        if method == "GET" and path.startswith("/conversation-ai/agents/"):
            return {"id": path.rsplit("/", 1)[-1], "locationId": self.location, "mode": self.mode}
        raise AssertionError("unexpected provider call")


class DraftAgentReuseTests(unittest.TestCase):
    def _run(self, mode):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"}):
                job = _job({})
                plan = install_plan(job, FRAGMENT)
                scope = identity(job)
                readiness = _Bridge(mode).preflight(plan)
                agent_body = native_agent_body(plan, readiness)
                settings = _Bridge(mode).agent_action_capture(plan, None)
                responder_digest = digest([
                    scope["companyId"], scope["workspaceId"], scope["locationId"],
                    scope["campaignId"], {k: v for k, v in agent_body.items() if k != "name"},
                    settings["actions"], settings["workingHours"],
                    plan["owner"], plan["backupOwner"],
                ])
                job = _job({
                    "agentId": "prior-agent", "agentName": "Prior agent",
                    "responderDigest": responder_digest,
                })
                bridge = _Bridge(mode)
                bridge.scope = scope
                api = _Api(plan["locationId"], mode)
                state = _State()
                state.state["scope"] = scope

                @contextmanager
                def opened(path, selected_scope):
                    yield state

                with patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"}), \
                        patch("crm._require_native_install_responder", return_value=None), \
                        patch("crm.HighLevel", return_value=api), \
                        patch("crm.managed_client", return_value=bridge), \
                        patch("crm.open_journal", side_effect=opened), \
                        patch("crm.draft_page", return_value={
                            "funnelFolderId": "folder-one", "funnelId": "funnel-one",
                            "stepId": "step-one", "pageId": "page-one",
                            "pageContentDigest": "a" * 64,
                        }), \
                        patch("crm.campaign_media_folder", return_value="media-one"), \
                        patch("crm.ensure_workflow", return_value={
                            "id": "workflow-one", "workflowFolderId": "workflow-folder-one",
                            "workflowDigest": "b" * 64,
                        }), \
                        patch("crm.captured_working_hours", side_effect=lambda value: value["workingHours"]):
                    result = crm_install(job, root)
        return result, bridge, api

    def test_reuses_prior_inactive_agent_for_draft_only_edit(self):
        result, bridge, api = self._run("off")
        self.assertIs(result["published"], False)
        self.assertEqual(result["agentId"], "prior-agent")
        self.assertEqual([armed for _, armed in bridge.verify_calls], [False, False])
        self.assertIn(("GET", "/conversation-ai/agents/prior-agent", "v3"), api.requests)

    def test_reuses_prior_armed_agent_when_provider_still_armed(self):
        result, bridge, api = self._run("auto-pilot")
        self.assertIs(result["published"], False)
        self.assertEqual(result["agentId"], "prior-agent")
        self.assertEqual([armed for _, armed in bridge.verify_calls], [True, True])


def crm_install(job, root):
    import crm
    return crm.install(job, FRAGMENT, root / "crm.json", lambda *_: None)


if __name__ == "__main__":
    unittest.main()
