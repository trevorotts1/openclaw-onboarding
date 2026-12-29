"""Where a Pause ends: bot off, automation read back as a draft, and the page named when a person must do it.

The real command, ManagedClient and Skill 44 reader run against a fake CRM. Nothing live.
"""
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import crm
from crm import managed, publication
from crm import plan as plan_module
from crm.journal import InstallationBlocked, digest
from crm.native import _beyond_the_code_block
from crm.registry import missing_inputs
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


if __name__ == "__main__":
    unittest.main()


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
        _, kinds, _ = native._recorded_pages(native._skill6_root())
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
            self.assertEqual(self.run_check({"status": "published"}, driver), [ask])
        self.assertEqual(self.run_check({"status": "draft", "statusUnset": True}), [ask])
