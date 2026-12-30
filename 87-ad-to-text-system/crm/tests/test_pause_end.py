"""Where a Pause ends: bot off, automation read back as a draft, and the page named when a person must do it.

The real command, ManagedClient and Skill 44 reader run against a fake CRM. Nothing live.
"""
from contextlib import closing
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
import urllib.request
from unittest.mock import MagicMock, patch

import crm
from crm import managed, publication, registry
from crm import plan as plan_module
from crm.journal import InstallationBlocked, digest
from crm.native import _beyond_the_code_block
from crm.registry import missing_inputs
from crm.routes import operation_keys
from crm.tests import test_page_evidence as pages
from crm.tests import test_pause as pause
from crm.tests import test_skill44_native as native44

STILL_UP = "Bot off. Automation unpublished. The page is still up: unpublish it by hand in the page editor."
NOT_PROVEN = ("Bot off. The automation is not proven stopped and the page was not taken down: unpublish both by "
              "hand.")


class Api(pause.Api):
    """The bot, and the workflow status call writing through to the saved automation."""

    def __init__(self, provider, status_call):
        super().__init__()
        self.provider, self.status_call = provider, status_call

    def workflow_status(self, workflow_id, status):
        self.log.append(f"status {status}")
        if self.status_call == "refused":
            raise InstallationBlocked("refused by the CRM: private provider detail")
        if self.status_call != "ignored":
            self.provider.row["status"] = status
            if self.status_call != "trigger stays on":
                self.provider.triggers[0]["active"] = status == "published"
        return {"workflowId": workflow_id, "status": status}


@patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(native44.SKILL44)})
class AutomationTests(unittest.TestCase):
    setUp, create, saved, linked = (native44.ScreenBoundCredentialTests.setUp,
                                    native44.ScreenBoundCredentialTests.create,
                                    native44.ScreenBoundCredentialTests.saved,
                                    native44.ScreenBoundCredentialTests.linked)

    def pause(self, *, status_call="ok", altered=False, records=()):
        """A published automation, then Pause. records: screen operations a capture would prove."""
        provider = self.linked(native44.advanced(self.draft["templates"]), active=True)
        provider.row["status"] = "published"
        if altered:
            provider.row["allowMultiple"] = not provider.row["allowMultiple"]
        api, stages, ended, result = Api(provider, status_call), [], None, None
        bindings = dict(pause.BINDINGS, workflowId="saved", workflowDigest=digest(self.wanted),
                        workflowDriver="skill44-draft")
        real = managed.ManagedClient.observe

        def observe(client, name, plan, bound, key):
            if name not in records:
                return real(client, name, plan, bound, key)
            return client._receipt(plan, key, bound["pageId" if name == "page-pause" else "agentId"],
                                   pausedNotice=True, automationPaused=True, humanHandoff=True)

        with pause.PauseTests().box(api, bindings=bindings) as (root, job):
            build = crm.managed_client

            def with_driver(job):
                client = build(job)
                client.routes["workflowDriver"] = "skill44-draft"
                client.profile.update({name: self.client._section(name) for name in ("workflowCapture", "guard")})
                return client

            reader = native44.driver(provider, SimpleNamespace(_section=self.client._section))
            reader.location = self.plan["locationId"]
            with patch.object(crm, "managed_client", with_driver), patch("crm.skill44.Workflow", lambda _: reader), \
                    patch("crm.require_fence"), \
                    patch.object(managed.ManagedClient, "observe", observe):
                try:
                    result = crm.command(job, root / "crm.json",
                                         lambda name, state, details=None: stages.append((name, state)))
                except InstallationBlocked as exc:
                    ended = exc
                journal = json.loads((root / "crm.json").read_text())["operations"]
        return SimpleNamespace(api=api, row=provider.row, trigger=provider.triggers[0], stages=stages,
                               ended=ended, result=result, journal=journal)

    def test_bot_off_and_automation_read_back_as_draft_then_the_page_is_named(self):
        run = self.pause()
        self.assertEqual((run.api.mode, run.row["status"], run.trigger["active"]), ("off", "draft", False))
        self.assertEqual(run.api.log.count("status draft"), 1)
        self.assertEqual(run.journal["workflow-draft"]["state"], "observed")
        self.assertEqual((str(run.ended), run.ended.pause_state), (STILL_UP, "bot_off_page_up"))
        self.assertEqual(run.stages[-1], ("page", "blocked"))

    def test_a_proven_page_pause_and_handoff_need_no_hand_step(self):
        run = self.pause(records=("page-pause", "handoff-active"))
        self.assertIsNone(run.ended)
        self.assertEqual((run.api.mode, run.row["status"], run.result["published"]), ("off", "draft", False))

    def test_a_paused_page_with_an_unproven_handoff_does_not_say_the_page_is_up(self):
        run = self.pause(records=("page-pause",))
        self.assertNotIn("page is still up", str(run.ended))
        self.assertEqual(run.ended.pause_state, "bot_off_unfinished")

    def test_an_unpublish_that_is_not_read_back_is_not_proven_stopped(self):
        for case in ("refused", "ignored", "trigger stays on"):
            with self.subTest(case):
                run = self.pause(status_call=case)
                self.assertEqual((str(run.ended), run.ended.pause_state), (NOT_PROVEN, "bot_off_published"))
                self.assertNotEqual(run.journal["workflow-draft"]["state"], "observed")

    def test_a_changed_automation_is_never_read_as_stopped(self):
        run = self.pause(altered=True)
        self.assertEqual((str(run.ended), run.ended.pause_state), (NOT_PROVEN, "bot_off_published"))


class ReadinessTests(unittest.TestCase):
    def test_a_skill44_pause_needs_no_unpublish_screen_record(self):
        def missing(**routes):
            return missing_inputs({"routes": routes}, goal="guide", phase="publish", command="pause")

        self.assertNotIn("nativeOperations/workflow-draft",
                         missing(workflowApi="managed", workflowDriver="skill44-draft"))
        self.assertIn("nativeOperations/workflow-draft", missing(workflowApi="managed"))


class TakedownTests(unittest.TestCase):
    """page-pause clicks Publish over the paused notice. No recipe ships; these hold any recorded one."""

    NOTICE = "<p>This offer is paused.</p>"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        (base / "store").mkdir()
        env = patch.dict(os.environ, {"LAUNCH_APPROVAL_STORE": str(base / "store")})
        env.start()
        self.addCleanup(env.stop)
        self.store = base / "store"
        self.client = SimpleNamespace(location="loc", state_root=base)
        content = hashlib.sha256(b"<a>Text Me Now</a>").hexdigest()
        ref, root = pages.page_evidence.binding(base, "loc", "page1", "https://example.test/sms", content)
        self.capture = {"pageId": "page1", "url": "https://example.test/sms", "pageContentDigest": content,
                        "approvalRef": ref, "evidenceRoot": str(root), "evidenceRef": "operator",
                        "terminal": {"by": "role", "role": "button", "value": "Publish"},
                        "fields": {key: [key] for key in ("page_id", "location_id", "page_version", "page_type",
                                                          "url", "fragment")}}
        self.paused = hashlib.sha256(self.NOTICE.encode()).hexdigest()

    def operate(self, saved, *, mutate=True):
        page, ui = pages.fake_editor(saved)
        record = {"page_id": "page1", "location_id": "loc", "page_version": 2, "page_type": "published",
                  "url": "https://example.test/sms", "fragment": saved}
        reply = MagicMock(status=200, from_service_worker=False, url="https://app.example.test/funnels/page/page1")
        reply.request.redirected_from = None
        reply.json.return_value = record
        page.expect_response.return_value.__enter__.return_value = SimpleNamespace(value=reply)
        self.client.browser = lambda _plan: contextlib.nullcontext(page)
        steps = {"_context": pages.NothingElseOnThePageTests.SCOPE}
        with patch.object(publication, "_validate",
                          lambda *_: (self.capture, self.paused, SimpleNamespace(geturl=lambda: reply.url))), \
                patch.object(publication, "_steps", lambda *_, **__: steps), \
                patch.object(publication, "_load_skill6", lambda: (None, ui)), \
                patch.object(publication, "_public", lambda *_: None), \
                patch.object(publication, "terminal") as terminal, \
                patch("playwright_recipes.pages_checkout.resolve_code_target"):
            try:
                result = publication.page_operation(self.client, "page-pause", {"url": self.capture["url"]},
                                                    {"pageId": "page1"}, mutate)
            except InstallationBlocked:
                terminal.assert_not_called()
                raise
            return terminal.call_count if mutate else result

    def test_no_missing_or_expired_approval_holds_a_takedown(self):
        stored = self.store / (self.capture["approvalRef"] + ".json")
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        for record in (None, {"expires_at": old, "copied_at": old, "revoked": True}):
            with self.subTest(record=record):
                if record:
                    stored.write_text(json.dumps(record))
                self.assertEqual(self.operate(self.NOTICE), 1)
                self.assertTrue(self.operate(self.NOTICE, mutate=False)["pausedNotice"])

    def test_an_altered_draft_is_never_published_by_a_pause(self):
        with self.assertRaisesRegex(InstallationBlocked, "nothing was published"):
            self.operate(self.NOTICE + "<a href='sms:+12025550123'>Text</a>")

    def test_a_record_for_another_page_address_or_content_is_refused(self):
        for change in ({"pageId": "page2"}, {"url": "https://example.test/other"}, {"approvalRef": "other"},
                       {"pageContentDigest": self.paused}):
            with self.subTest(change=change), patch.dict(self.capture, change), \
                    self.assertRaisesRegex(InstallationBlocked, "not bound"):
                self.operate(self.NOTICE)

    def test_a_paused_page_that_is_not_read_back_live_is_not_accepted(self):
        with patch("ghl_publish_approval.readback_refusals", return_value=["page type is draft"]), \
                self.assertRaisesRegex(InstallationBlocked, "not read back live"):
            self.operate(self.NOTICE, mutate=False)


class NestedFieldTests(unittest.TestCase):
    def test_an_unknown_field_below_the_top_level_is_refused(self):
        self.assertEqual(_beyond_the_code_block(pages.page_data()), [])
        cases = {
            "code item": lambda d: d["sections"][0]["elements"][2].update(customJs="<script>"),
            "general": lambda d: d["general"].update(headerScript="<script>"),
            "settings": lambda d: d["settings"].update(headerScript="<script>"),
            "deeper": lambda d: d["settings"]["settings"].update(onLoad="x"),
            "page styles": lambda d: d.update(pageStyles={"after": "x"}),
            "page style rules": lambda d: d.update(pageStyles="body:after{content:'x'}"),
            "a rule in the variables": lambda d: d.update(pageStyles=":root{display:none;}"),
        }
        for name, change in cases.items():
            data = json.loads(json.dumps(pages.page_data()))
            change(data)
            with self.subTest(name):
                self.assertTrue(_beyond_the_code_block(data))

    def test_a_themes_own_colour_variables_are_not_unknown(self):
        golden = native44.SKILL44.parent / "06-ghl-install-pages" / "references" / "golden"
        data = json.loads((golden / "funnel-optin.page-data.json").read_text())
        data["sections"][0]["general"]["rootVars"]["--brand-new"] = "#123456"
        data["pageStyles"] = data["pageStyles"].replace("--primary: #37ca37;", "--primary: #000001;")
        self.assertFalse([found for found in _beyond_the_code_block(data) if "unknown" in found or "styles" in found])

    def test_skill6s_recorded_page_has_no_unknown_field(self):
        golden = native44.SKILL44.parent / "06-ghl-install-pages" / "references" / "golden"
        for name in ("funnel-optin", "website-page"):
            data = json.loads((golden / f"{name}.page-data.json").read_text())
            self.assertFalse([found for found in _beyond_the_code_block(data) if "unknown" in found], name)


class ReportedCodeTests(unittest.TestCase):
    """The board gets its own code for a page left up, and an external responder gets one too."""

    def test_page_left_up_and_paused_page_send_different_codes(self):
        for page_down, code in ((False, "bot_off_page_up"), (True, "bot_off_unfinished")):
            def lifecycle(job, journal, emit):
                emit("workflow", "review")
                if page_down:
                    emit("page", "review")
                raise InstallationBlocked("later step")
            for external in (False, True):
                with self.subTest(page_down=page_down, external=external), \
                        patch.object(crm, "_lifecycle", lifecycle), patch.object(crm, "_bot_off") as bot_off, \
                        patch.object(plan_module, "external_requested", return_value=external), \
                        self.assertRaises(InstallationBlocked) as ended:
                    crm.command({"command": "pause"}, None, lambda *a: None)
                self.assertEqual(ended.exception.pause_state, code)
                self.assertEqual(bot_off.called, not external)

    def test_an_external_pause_that_left_the_automation_sends_no_code(self):
        with patch.object(crm, "_lifecycle", side_effect=InstallationBlocked("no")), \
                patch.object(plan_module, "external_requested", return_value=True), \
                self.assertRaises(InstallationBlocked) as ended:
            crm.command({"command": "pause"}, None, lambda *a: None)
        self.assertFalse(hasattr(ended.exception, "pause_state"))


class PageShapeTests(unittest.TestCase):
    def test_markup_in_a_theme_value_or_a_replaced_block_is_refused(self):
        from crm import native
        _, kinds, _, _ = native._recorded_pages(native._skill6_root())
        known = {"": {"general", "settings"}, ".settings": set()}
        breakout = ":root{--a:</style><script src=//x.example/a.js></script>;}"
        self.assertTrue(native._css_rules(breakout))
        self.assertEqual(native._css_rules(":root{--a:#fff;}"), "")
        self.assertIn(dict, kinds[".general"])
        for data, names in (({"general": "text"}, ["general"]),
                            ({"settings": {"--z": "<script></script>"}}, ["settings.--z"]),
                            ({"settings": {"--z": "#fff"}}, [])):
            self.assertEqual(list(native._unknown_fields(data, known, kinds)), names)


class AutomationCheckTests(unittest.TestCase):
    """The writer reports a hand unpublish, and only a status the CRM actually names."""

    def run_check(self, row, driver="skill44-draft"):
        import notices
        sent = []

        def post(action, data, signed=False):
            sent.append(data)
            job = {"runId": "run", "locationId": "demo"}
            return {"automations": [{"job": job, "bindings": {"workflowId": "workflow"}}]}

        bridge = type("Bridge", (), {"routes": {"workflowDriver": driver},
                                     "check_location": lambda self: None,
                                     "api": type("Api", (), {"workflow_definition": lambda self, i: row})()})()
        workflow = type("Workflow", (), {"__init__": lambda self, b: None,
                                         "read": lambda self, i: (row, [])})
        notices._next_check = 0.0
        with patch.object(notices, "post", post), patch.dict(os.environ, {"AD_TO_TEXT_LOCATION_ID": "demo"}), \
                patch("crm.provider.managed_client", return_value=bridge), patch("crm.skill44.Workflow", workflow):
            notices.check_automations()
            notices.check_automations()  # throttled: no second poll
        return sent

    def test_only_a_named_draft_is_reported(self):
        ask = {"automations": True}
        for driver in ("skill44-draft", None):
            self.assertEqual(self.run_check({"status": "draft"}, driver), [ask, {"unpublished": "run"}])
            self.assertEqual(self.run_check({"status": "published"}, driver), [ask, {**ask, "checked": ["run"]}])
            self.assertEqual(self.run_check({}, None), [ask])
        for status in ("draft", "published"):
            self.assertEqual(self.run_check({"status": status, "statusUnset": True}), [ask])

    def test_another_location_is_not_read_and_a_failed_read_or_send_never_raises(self):
        import notices
        items = [{"job": {"runId": run, "locationId": location}, "bindings": {"workflowId": run}}
                 for run, location in (("broken", "demo"), ("elsewhere", "other"), ("good", "demo"))]
        for send_fails in (False, True):
            sent, read = [], []

            def post(action, data, signed=False):
                sent.append(data)
                if "checked" in data and send_fails:
                    raise RuntimeError("down")
                return {"automations": items}

            def definition(identifier):
                read.append(identifier)
                if identifier == "broken":
                    raise InstallationBlocked("unreadable")
                return {"status": "published"}

            bridge = SimpleNamespace(routes={}, check_location=lambda: None,
                                     api=SimpleNamespace(workflow_definition=definition))
            notices._next_check = 0.0
            with patch.object(notices, "post", post), patch.dict(os.environ, {"AD_TO_TEXT_LOCATION_ID": "demo"}), \
                    patch("crm.provider.managed_client", return_value=bridge):
                notices.check_automations()
            self.assertEqual(read, ["broken", "good"])
            self.assertEqual(sent[1:], [{"automations": True, "checked": ["good"]}])


SCOPE = {"companyId": "company1", "workspaceId": "workspace1", "locationId": "location1", "campaignId": "camp",
         "revision": 1}


class Reply:
    def __init__(self, value):
        self.raw = json.dumps(value).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, limit):
        return self.raw[:limit]


class SignedInBox(unittest.TestCase):
    """The real capture registry, ManagedClient, session binding and Skill 44 reader. Only the network is fake."""

    @contextlib.contextmanager
    def box(self, minutes):
        """A client install whose sign-in approval and captures are this many minutes old."""
        seen = int(time.time() - minutes * 60)
        subject = "owner@example.test"
        binding = {
            "schema": "ats.skill44.session-binding.v1", "scope": SCOPE, "permissionRevision": "grant1",
            "ownerSubject": subject, "observedAt": seen, "expiresAt": seen + 1800, "evidenceRef": "synthetic",
            "observed": {"principalDigest": digest(["user1", subject]), "providerCompanyId": "provider1",
                         "locationId": "location1", "companyId": "company1", "workspaceId": "workspace1",
                         "tenantId": "tenant1", "installationId": "installation1", "pilotOnly": False},
            "independent": {"source": "managed account current user", "observedAt": seen,
                            "matchedSessionUser": True, "locationInRoles": True,
                            "user": {"id": "user1", "email": subject, "companyId": "provider1",
                                     "locationIds": ["location1"]},
                            "location": {"id": "location1", "companyId": "provider1"}}}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        for name in ("registry", "state"):
            (root / name).mkdir(mode=0o700)
        self.board(root / "board.db", binding)
        routes = {"scope": SCOPE, "permissionRevision": "grant1", "installationId": "installation1",
                  "connectionRef": "ref", "agentApi": "v3", "agentActionsApi": "v3", "workflowApi": "managed",
                  "workflowDriver": "skill44-draft"}
        routes["operations"] = {key: {"method": routes[key.split(".")[0]], "evidenceRef": "e", "schemaRef": "s",
                                      "permitted": True} for key in operation_keys()}
        sections = {"routes": routes, "target": {"providerCompanyId": "provider1"},
                    "skill44": {"principalBinding": binding}, "appOrigin": sorted(managed.APP_ORIGINS)[0],
                    "locationName": "Workspace"}
        registry.assemble(root / "registry", {
            "schema": registry.PATCH, "scope": SCOPE, "permissionRevision": "grant1",
            "observations": [{"section": name, "value": value, "evidenceRef": "synthetic",
                              "approvalRef": "approval", "observedAt": seen, "approved": True}
                             for name, value in sections.items()]}, now=seen)
        net = SimpleNamespace(mode="auto-pilot", log=[])

        def crm_api(request, timeout):
            path = request.full_url.split(".com", 1)[1]
            net.log.append(f"{request.get_method()} {path}")
            if path == "/locations/location1":
                return Reply({"location": {"id": "location1", "name": "Workspace", "companyId": "provider1"}})
            if path != "/conversation-ai/agents/bot1":
                raise OSError("not on the fake network")
            if request.get_method() == "PUT":
                net.mode = json.loads(request.data)["mode"]
            return Reply({"id": "bot1", "locationId": "location1", "mode": net.mode})

        def canvas(_transport, method, path, body, token):
            net.log.append(f"canvas {method}")
            if "trigger" in path:
                return []
            return {"id": "wf", "locationId": "location1", "companyId": "provider1", "type": "workflow",
                    "deleted": False, "status": "published"}

        env = {"GOHIGHLEVEL_LOCATION_ID": "location1", "GOHIGHLEVEL_API_KEY": "synthetic-key",
               "GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN": "synthetic-refresh",
               "AD_TO_TEXT_SKILL44_ROOT": str(native44.SKILL44), "AD_TO_TEXT_TENANT_ID": "tenant1",
               "AD_TO_TEXT_COMPANY_ID": "company1", "AD_TO_TEXT_WORKSPACE_ID": "workspace1",
               "AD_TO_TEXT_INSTALLATION_ID": "installation1", "AD_TO_TEXT_LOCATION_ID": "location1",
               "AD_TO_TEXT_CRM_PERMISSION_REVISION": "grant1", "AD_TO_TEXT_PILOT_ONLY": "0",
               "AD_TO_TEXT_CRM_CAPTURE_REGISTRY": str(root / "registry"),
               "AD_TO_TEXT_CRM_STATE_DIR": str(root / "state"), "AD_TO_TEXT_SESSION_BOARD_DB": str(root / "board.db"),
               "AD_TO_TEXT_SESSION_APPROVAL_ID": "syntheticapproval1234",
               "AD_TO_TEXT_MANAGED_SESSION_SHA256": digest(binding)}
        job = {**SCOPE, "tenantId": "tenant1", "installationId": "installation1", "permissionRevision": "grant1",
               "origin": "https://cc.example", "runId": "run", "fence": "0f8b6c1e-3a52-4c1d-9a43-2f6f1c9d5e10",
               "bindings": {"agentId": "bot1", "workflowId": "wf"}, "answers": {}}
        with patch.dict(os.environ, env, clear=True), self.repo_engine(), \
                patch("crm.highlevel.build_opener", return_value=SimpleNamespace(open=crm_api)):
            from crm.skill44 import load_engine
            load_engine()
            from cli_anything.gohighlevel.internal.transport import InternalTransport
            sign_in = SimpleNamespace(open=lambda request, timeout: Reply({"user_id": "user1", "id_token": "t"}))
            with patch.object(InternalTransport, "_do_request", canvas), \
                    patch.object(urllib.request, "build_opener", return_value=sign_in), \
                    patch("connection.post", return_value={"ok": True}):
                yield root, job, net

    @staticmethod
    @contextlib.contextmanager
    def repo_engine():
        """Load this repo's Skill 44 engine, then put back whatever other tests had loaded."""
        def loaded():
            return [name for name in sys.modules if name.partition(".")[0] == "cli_anything"]

        saved = {name: sys.modules.pop(name) for name in loaded()}
        try:
            yield
        finally:
            for name in loaded():
                del sys.modules[name]
            sys.modules.update(saved)

    @staticmethod
    def board(path, binding):
        """The owner's approval of that sign-in, as the decision board stores it."""
        from crm.session_decision import fields
        row = fields(binding)
        stamp = lambda seconds: (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE approval_requests(request_id,tenant_id,kind,location_id,action,object_key,plan_sha256,"
                "title,summary,status,decided_by,decided_at,expires_at,approval_id); CREATE TABLE launch_approvals("
                "approval_id,tenant_id,client_identity_ref,kind,plan_hash,scope,expires_at,revoked,source_message_ref);")
            db.execute("INSERT INTO approval_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "syntheticrequest1234", "tenant1", row["kind"], row["location_id"], row["action"], row["object_key"],
                row["plan_sha256"], row["title"], row["summary"], "approved", binding["ownerSubject"], stamp(-5),
                stamp(300), "syntheticapproval1234"))
            db.execute("INSERT INTO launch_approvals VALUES (?,?,?,?,?,?,?,?,?)", (
                "syntheticapproval1234", "tenant1", binding["ownerSubject"], row["kind"], "sha256:" + row["plan_sha256"],
                json.dumps({"location_id": row["location_id"], "action": row["action"],
                            "object_key": row["object_key"]}), stamp(1200), 0,
                "approval-request:syntheticrequest1234"))
        path.chmod(0o600)

    def test_the_status_read_proves_published_only_inside_thirty_minutes(self):
        import notices
        for minutes, checked in ((29, [["run"]]), (31, []), (1440, [])):
            with self.subTest(minutes=minutes), self.box(minutes) as (_, job, net):
                sent = []

                def post(action, data, signed=False):
                    sent.append(data)
                    return {"automations": [{"job": job, "bindings": job["bindings"]}]}

                notices._next_check = 0.0
                with patch.object(notices, "post", post):
                    notices.check_automations()
                self.assertEqual([data["checked"] for data in sent if "checked" in data], checked)
                self.assertFalse([data for data in sent if "unpublished" in data])
                self.assertEqual(bool([line for line in net.log if line.startswith("canvas")]), bool(checked))

    def test_bot_off_outlives_the_sign_in_but_not_the_day_old_capture(self):
        for minutes, mode, code in ((31, "off", "bot_off_published"), (25 * 60, "auto-pilot", "not_stopped")):
            with self.subTest(minutes=minutes), self.box(minutes) as (root, job, net):
                with self.assertRaises(InstallationBlocked) as ended:
                    crm.command({**job, "command": "pause", "commandRevision": 2, "planDigest": "plan"},
                                root / "crm.json", lambda *a: None)
                self.assertEqual((net.mode, ended.exception.pause_state), (mode, code))
                if mode == "auto-pilot":
                    self.assertFalse([line for line in net.log if line.startswith("PUT")])


if __name__ == "__main__":
    unittest.main()
