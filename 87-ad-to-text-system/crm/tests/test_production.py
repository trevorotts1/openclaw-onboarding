"""Deferred until full assembly. Synthetic fixtures never contact the provider."""
import copy
from pathlib import Path
import tempfile
import unittest

from crm.journal import InstallationBlocked, open_journal
from crm.routes import ROUTES, guard_contract, supported_routes, verify_saved_graph, workflow_values
from crm.publication import _field


class RouteTests(unittest.TestCase):
    def test_permission_and_operation_boundaries(self):
        scope = {"companyId": "demo", "locationId": "location", "workspaceId": "desk",
                 "campaignId": "campaign", "revision": 2}
        methods = {"scope": scope, "installationId": "install", "permissionRevision": "p",
                   "connectionRef": "credential-reference", "operations": {}}
        for field, actions in ROUTES.items():
            methods[field] = "v3"
            for action in actions:
                methods["operations"][field + "." + action] = {
                    "method": "v3", "permitted": True, "schemaRef": "fixture", "evidenceRef": "fixture"}
        self.assertIs(supported_routes(methods, scope, "p"), methods)
        for changes in ({"scope": {**scope, "companyId": "another"}},
                        {"permissionRevision": "revoked"}, {"workflowApi": "v4"}):
            with self.assertRaises(InstallationBlocked):
                supported_routes({**methods, **changes}, scope, "p")
        methods["operations"]["workflowApi.status"]["permitted"] = False
        with self.assertRaises(InstallationBlocked):
            supported_routes(methods, scope, "p")

    def test_replay_cannot_switch_transports(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "provider.json"
            with open_journal(path, {}) as state:
                state.pin_routes({"agentApi": "v3"})
            with open_journal(path, {}) as state, self.assertRaises(InstallationBlocked):
                state.pin_routes({"agentApi": "managed"})

    def test_canonical_fields_cannot_accept_negative_indices(self):
        record = {"pages": [{"id": "approved"}, {"id": "another"}]}
        self.assertEqual(_field(record, ["pages", 0, "id"]), "approved")
        for index in (-1, True, "1"):
            with self.assertRaises(InstallationBlocked):
                _field(record, ["pages", index, "id"])


class ClaimGraphTests(unittest.TestCase):
    def setUp(self):
        scope = {"companyId": "demo", "locationId": "loc", "workspaceId": "desk",
                 "campaignId": "campaign", "revision": 4}
        self.plan = {**scope, "prefix": "TEST-", "number": "+12025550126", "pilot": False,
                     "guard": "https://private.example.test/v1/guard", "reentry": "once-per-campaign"}
        self.guard = {"scope": scope, "url": self.plan["guard"], "pilot": False, "method": "POST",
                      "credentialSource": "managed-connection", "connectionRef": "fixture",
                      "decisionField": "fixture.decision", "responseCampaignField": "fixture.campaign",
                      "responseRevisionField": "fixture.revision", "onFailure": "stop",
                      "messageFields": {"contactId": "fixture.contact", "messageId": "fixture.message",
                                        "conversationId": "fixture.conversation"}}
        self.bindings = {"agentId": "agent"}
        attrs = {"guard": ["GUARD_URL", "GUARD_BODY", "CONNECTION_REF"],
                 "eligible": ["DECISION_FIELD", "CLAIMED", "RESPONSE_CAMPAIGN_FIELD", "CAMPAIGN_ID",
                              "RESPONSE_REVISION_FIELD", "REVISION"],
                 "attribute": [], "assignment": ["AGENT_ID", "ACTIVE"], "claimedEnd": [], "declinedEnd": []}
        values = workflow_values(self.plan, self.bindings, self.guard)
        nodes = {role: {"type": "fixture-end" if role.endswith("End") else "fixture-" + role,
                        "attributes": {k: "$ATS." + k for k in keys}} for role, keys in attrs.items()}
        self.capture = {"scope": scope, "version": "managed", "graphEvidence": "fixture",
                        "authorizationBoundary": "trusted-atomic-claim", "openingMode": "assignment-owned",
                        "guardCredentialSource": "managed-connection", "claimedBranch": "yes",
                        "nodes": nodes, "terminalType": "fixture-end",
                        "trigger": {"type": "fixture-trigger", "conditions": ["$ATS.PREFIX"]},
                        "semantics": {"triggerChannel": "SMS", "triggerDirection": "inbound",
                                      "prefixFilter": "contains", "allowedDecision": "claimed",
                                      "otherDecisions": "stop", "assignmentStatus": "Active",
                                      "onTimeout": "stop", "guardMethod": "POST", "attribution": "silent",
                                      "comparison": "equals"}}
        self.graph = {"settings": {"allowReEntry": False},
                      "triggers": [{"type": "fixture-trigger", "name": "Customer Replied", "conditions": ["TEST-"]}],
                      "actions": [{"id": role, "type": nodes[role]["type"],
                                   "attributes": {k: values[k] for k in attrs[role]}} for role in nodes],
                      "edges": [{"from": "guard", "to": "eligible"},
                                {"from": "eligible", "branch": "yes", "to": "attribute"},
                                {"from": "eligible", "branch": "no", "to": "declinedEnd"},
                                {"from": "attribute", "to": "assignment"},
                                {"from": "assignment", "to": "claimedEnd"}]}

    def test_saved_assignment_preserves_execution_metadata(self):
        capture = {**self.capture, "version": "v3"}
        fields = {"workflowsActionType": "INTERNAL", "isMarketplaceAction": False}
        capture["nodes"]["assignment"].update(fields)
        step = self.graph["actions"][3]
        step.update(fields)

        def verify():
            return verify_saved_graph(self.plan, self.bindings, capture, self.guard, self.graph, managed=False)

        self.assertEqual(verify(), "guard")
        for field, value in (("isMarketplaceAction", True), ("isMarketplaceAction", 0),
                             ("workflowsActionType", "EXTERNAL"), ("workflowsActionType", None)):
            with self.subTest(field=field, value=value):
                step.update(fields)
                if value is None:
                    step.pop(field)
                else:
                    step[field] = value
                with self.assertRaisesRegex(InstallationBlocked, "action metadata"):
                    verify()

    def check_graph(self, graph):
        return verify_saved_graph(self.plan, self.bindings, self.capture, self.guard, graph, managed=True)

    def test_guard_wire_types(self):
        request = guard_contract(self.plan, self.guard)
        self.assertEqual(set(request), {"campaignId", "locationId", "revision", "to", "pilot",
                                        "messageId", "conversationId", "contactId"})
        self.assertIs(request["pilot"], False)
        self.assertIs(type(request["revision"]), int)
        with self.assertRaises(InstallationBlocked):
            guard_contract(self.plan, {**self.guard, "pilot": True})

    def test_every_message_mode_is_pilot_only(self):
        from crm import provider, skill44
        bad = {**self.plan, "reentry": "pilot-every-message", "pilot": False}
        with self.assertRaises(InstallationBlocked):
            provider.compile_workflow(bad, {}, {}, {})
        with self.assertRaises(InstallationBlocked):
            skill44.compile_draft(None, bad, {})
        with self.assertRaises(InstallationBlocked):
            verify_saved_graph(bad, self.bindings, self.capture, self.guard, self.graph, managed=False)

    def test_wrong_edges_or_changed_destination_never_claim(self):
        self.assertEqual(self.check_graph(self.graph), "guard")
        for mutate in (lambda g: g["edges"][1].update(to="declinedEnd"),
                       lambda g: g["edges"][2].update(to="assignment"),
                       lambda g: g["actions"][0]["attributes"]["GUARD_BODY"].update(locationId="another"),
                       lambda g: g["actions"][1]["attributes"].update(CLAIMED="review"),
                       lambda g: g["actions"][3]["attributes"].update(AGENT_ID="other"),
                       lambda g: g["triggers"].append(g["triggers"][0])):
            graph = copy.deepcopy(self.graph)
            mutate(graph)
            with self.assertRaises(InstallationBlocked):
                self.check_graph(graph)


class MobileCopyTests(unittest.TestCase):
    def test_visible_keywords_before_crm_navigation(self):
        import os
        chrome = os.environ.get("ATS_TEST_CHROME")
        if not chrome:
            self.skipTest("Set ATS_TEST_CHROME to run the offline browser regression")
        import sys
        from playwright.sync_api import sync_playwright
        from crm.native import _verify_mobile_copy

        # Use Skill 6's singleton lease, owned temporary profile, watchdog and
        # teardown. The test-only factory selects the explicitly supplied local
        # Chrome and blocks all network in its single persistent context.
        tools = Path(__file__).resolve().parents[3] / "06-ghl-install-pages" / "tools"
        sys.path.insert(0, str(tools))
        from browser_manager import PlaywrightSession

        class OfflineHandle:
            def __init__(self, profile_dir, options):
                self.pw = sync_playwright().start()
                try:
                    self.context = self.pw.chromium.launch_persistent_context(
                        profile_dir, executable_path=chrome, headless=True,
                        service_workers="block", args=["--disable-background-networking", "--disable-sync",
                                                      "--host-resolver-rules=MAP * ~NOTFOUND"])
                    self.context.set_offline(True)
                    self.context.route("**/*", lambda route: route.abort())
                    self.pages = self.context.pages
                except BaseException:
                    self.pw.stop()
                    raise

            def new_page(self):
                page = self.context.new_page()
                self.pages = self.context.pages
                return page

            def close(self):
                try:
                    self.context.close()
                finally:
                    self.pw.stop()

        template = '<div class="ats-live"><section class="ats-hero">{}</section></div>'
        phrase = "Tea &amp; Coffee"
        with PlaywrightSession(session="skill87-mobile-copy-test", launch_fn=OfflineHandle) as managed:
            page = managed.pages[0] if managed.pages else managed.new_page()
            context = page.context
            _verify_mobile_copy(page, template.format("<h1>" + phrase + "</h1>"), ["Tea & Coffee"])
            for hidden in ('<style>/*{}*/</style>', '<script>/*{}*/</script>',
                           '<b title="{}">Offer</b>', '<i hidden>{}</i>',
                           '<b style="display:none">{}</b>', '<div style="opacity:0">{}</div>',
                           '<details><summary>Help</summary><p>{}</p></details>'):
                with self.subTest(hidden=hidden), self.assertRaisesRegex(InstallationBlocked, "visible mobile"):
                    _verify_mobile_copy(page, template.format(hidden.format(phrase)), ["Tea & Coffee"])
            self.assertEqual(page.url, "about:blank")
            self.assertEqual(context.pages, [page])
            managed.assert_alive()
