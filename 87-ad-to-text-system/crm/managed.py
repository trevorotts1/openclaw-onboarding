"""Built-in managed client connector for recorded, tenant-scoped capabilities."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from .captured import OWNER_TAB_PUBLISH, capture_operation, run_capture
from .fence import require_fence, valid_fence
from .highlevel import HighLevel, native_id, owner_tab_mode
from .journal import InstallationBlocked, WriteRefused, digest
from .native import _load_skill6
from .plan import https

APP_ORIGINS = {"https://app.gohighlevel.com", "https://app.convertandflow.com"}
CAPTURE_LIFETIME = 24 * 60 * 60


def _is_external(plan=None, bindings=None):
    """Use the frozen responder classification without breaking older profiles."""
    try:
        from .plan import is_external
    except ImportError:
        is_external = None
    if callable(is_external):
        return bool(is_external(plan, bindings))
    try:
        from .plan import EXTERNAL_RESPONDERS
    except ImportError:
        responders = ("openclaw", "crm_sender_pro")
    else:
        responders = tuple(EXTERNAL_RESPONDERS)
    for source in (plan, bindings):
        if isinstance(source, dict) and source.get("conversationResponder") in responders:
            return True
    return False


def _render_ats(value, values):
    """Render the frozen $ATS placeholders exactly like routes.verify_saved_graph."""
    if isinstance(value, str) and value.startswith("$ATS."):
        if value[5:] not in values:
            raise InstallationBlocked("Unknown value in the frozen workflow graph")
        return values[value[5:]]
    if isinstance(value, dict):
        return {key: _render_ats(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [_render_ats(item, values) for item in value]
    return value


def _occurrences(value, needle):
    """Count exact occurrences of one rendered guard binding in native attributes."""
    if value == needle:
        return 1
    if isinstance(value, dict):
        return sum(_occurrences(item, needle) for item in value.values())
    if isinstance(value, list):
        return sum(_occurrences(item, needle) for item in value)
    return 0


def connect(scope, command_revision=None):
    registry_root = os.environ.get("AD_TO_TEXT_CRM_CAPTURE_REGISTRY")
    permission = os.environ.get("AD_TO_TEXT_CRM_PERMISSION_REVISION")
    if registry_root:
        from .registry import profile
        capture, _expired = profile(Path(registry_root), scope, permission, command_revision)
        return ManagedClient(scope, capture)
    settings = os.environ.get("AD_TO_TEXT_CRM_PROFILE")
    if not settings or not Path(settings).is_absolute():
        raise InstallationBlocked("Set AD_TO_TEXT_CRM_CAPTURE_REGISTRY to the private client registry")
    try:
        from .registry import private_read
        profile = private_read(Path(settings))
    except (OSError, ValueError):
        raise InstallationBlocked("Client CRM profile cannot be opened") from None
    if (not isinstance(profile, dict)
            or profile.get("schema") != "ats.ghl.managed.v1" or profile.get("scope") != scope):
        raise InstallationBlocked("Managed CRM profile does not match the approved campaign revision")
    now = time.time()
    observed = profile.get("observedAt")
    permission = os.environ.get("AD_TO_TEXT_CRM_PERMISSION_REVISION")
    if (type(observed) not in (float, int) or not 0 <= now - observed <= CAPTURE_LIFETIME
            or not permission or permission != profile.get("permissionRevision")):
        raise InstallationBlocked("CRM provider capability is stale or differs from the current permission revision")
    return ManagedClient(scope, profile)


class ManagedClient:
    def __init__(self, scope, profile):
        self.scope = scope
        self.profile = profile
        self.api = HighLevel(scope["locationId"])
        self.location = self.api.location
        if (profile.get("scope") != scope or profile.get("permissionRevision") != os.environ.get("AD_TO_TEXT_CRM_PERMISSION_REVISION")
                or not profile.get("permissionRevision")):
            raise InstallationBlocked("Managed provider connection differs from the scoped permission revision")
        from .routes import supported_routes
        self.routes = supported_routes(self._section("routes"), scope, profile["permissionRevision"])
        self.origin = profile.get("appOrigin")
        if self.origin not in APP_ORIGINS:
            raise InstallationBlocked("CRM application origin is outside the approved Skill 6 hosts")
        self.location_name = profile.get("locationName")
        if not isinstance(self.location_name, str) or not self.location_name:
            raise InstallationBlocked("Managed capability lacks a visible workspace identity")
        self.state_root = Path(os.environ.get("AD_TO_TEXT_CRM_STATE_DIR", ""))
        if not self.state_root.is_absolute():
            raise InstallationBlocked("Managed CRM needs an absolute shared state root")
        self.start_url = f"{self.origin}/v2/location/{self.location}/funnels-websites/funnels"

    def _section(self, field):
        value = self.profile.get(field)
        if not isinstance(value, dict):
            raise InstallationBlocked(f"Managed CRM capability is missing {field}")
        return value

    def _require_external_routes(self, *, require_api=True):
        api = self.routes.get("workflowApi")
        if (api is not None and api != "managed") or self.routes.get("workflowDriver") != "skill44-draft":
            raise InstallationBlocked("External conversations require the managed Skill 44 workflow driver")
        if require_api and api != "managed":
            raise InstallationBlocked("External conversations require the managed workflow API")

    def _calendar(self, goal, location):
        evidence = self._section("calendar")
        identifier = native_id(evidence.get("id"))
        raw = self.api.request("GET", f"/calendars/{identifier}").get("calendar", {})
        if (raw.get("id") != identifier or raw.get("locationId") != self.location
                or raw.get("isActive") is not True or raw.get("widgetSlug") != evidence.get("widgetSlug")
                or not isinstance(raw.get("widgetSlug"), str) or not raw["widgetSlug"]
                or type(raw.get("slotDuration")) is not int or raw["slotDuration"] < 1
                or raw["slotDuration"] != evidence.get("slotDuration")
                or evidence.get("requiredFieldsKnown") is not True
                or evidence.get("depositRulesKnown") is not True
                or evidence.get("staffRoutingKnown") is not True):
            raise InstallationBlocked("Native calendar, required fields, deposits or routing are unconfirmed")
        link = evidence.get("url")
        if (https(link).path.rstrip("/") != "/widget/bookings/" + str(raw.get("widgetSlug"))
                or not location.get("timezone")
                or any(raw[key] != goal["timeZone"] for key in ("timezone", "timeZone") if key in raw)
                or location.get("timezone") != goal["timeZone"]):
            raise InstallationBlocked("Calendar widget or timezone differs from the scoped binding")
        return {"id": identifier, "locationId": self.location, "active": True,
                "timeZone": location["timezone"], "url": link}

    def check_location(self):
        location = self.api.request("GET", f"/locations/{self.location}").get("location", {})
        company = native_id(self._section("target").get("providerCompanyId"))
        if (not isinstance(location, dict) or location.get("id") != self.location
                or location.get("name") != self.location_name or location.get("companyId") != company):
            raise InstallationBlocked("CRM location, account name or provider company changed")
        return location

    def preflight(self, plan):
        target = self._section("target")
        location = self.check_location()
        if (plan.get("permissionRevision") != self.profile["permissionRevision"]
                or plan.get("installationId") != self.routes["installationId"]):
            raise InstallationBlocked("The installation or CRM permission grant changed")
        if (location.get("id") != self.location or location.get("name") != self.location_name
                or location.get("companyId") != target.get("providerCompanyId")
                or target.get("url") != plan["url"]
                or target.get("owner") != plan["owner"] or target.get("backupOwner") != plan["backupOwner"]):
            raise InstallationBlocked("Native workspace and approved routing identities differ")
        external = _is_external(plan)
        if external:
            self._require_external_routes()
        capture = self._section("guard")
        from .routes import guard_contract
        guard_contract(plan, capture)
        if external:
            if (capture.get("url") != plan["guard"] or capture.get("scope") != self.scope
                    or not capture.get("evidenceRef") or capture.get("contactLock") is not True
                    or capture.get("enforcedBeforeAssignment") is not True
                    or capture.get("runtime") not in (plan["conversationResponder"], "external", "native_ghl")
                    or capture.get("competingResponder") is not False):
                raise InstallationBlocked("A location-specific trusted guard with sole external ownership is required")
        elif (capture.get("url") != plan["guard"] or capture.get("scope") != self.scope
                or not capture.get("evidenceRef") or capture.get("contactLock") is not True
                or capture.get("enforcedBeforeAssignment") is not True or capture.get("runtime") != "native_ghl"
                or capture.get("competingResponder") is not False):
            raise InstallationBlocked("A location-specific trusted guard with sole native ownership is required")
        if (target.get("goal") != plan["goal"] or target.get("goalFieldsDigest") != digest(plan["goalFields"])
                or not target.get("goalEvidenceRef")):
            raise InstallationBlocked("Campaign target setup does not match the frozen goal or destinations")
        routes = self.routes
        if routes.get("workflowDriver") == "skill44-draft":
            self.workflow_capture(plan, {})
        seo = dict(self._section("seo"))
        result = {**self.scope, **{k: routes.get(k) for k in ("agentApi", "agentActionsApi", "workflowApi")},
                  "appOrigin": self.origin, "locationName": self.location_name,
                  "verifiedLine": self.api.active_number(plan["number"], pilot=plan["pilot"])["phoneNumber"], "verifiedUrl": plan["url"],
                  "nativeOnly": True, "guardAuthenticated": True, "ownershipEnforced": True,
                  "owner": target["owner"], "backupOwner": target["backupOwner"], "goalReady": True,
                  "knowledgeBaseIds": target.get("knowledgeBaseIds", []), "seo": seo}
        if external:
            result["workflowDriver"] = routes.get("workflowDriver")
            responder = plan.get("responderBinding")
            if not responder:
                responder = {"conversationResponder": plan.get("conversationResponder"),
                             "responderDigest": plan.get("responderDigest")}
                if not responder["conversationResponder"] or not responder["responderDigest"]:
                    raise InstallationBlocked("External installation lacks a verified responder binding")
            result["responderBinding"] = responder
        if plan["goal"] == "book":
            result["calendar"] = self._calendar(plan["goalFields"], location)
        result["guidanceNeedsNativeAction"] = target.get("guidanceNeedsNativeAction") is True
        if not external:
            if routes["agentApi"] == "v3":
                result["smsPrimaryId"] = self.sms_primary(plan)
            from .activation import check_actions
            check_actions(self, plan, result)
        return result

    def sms_primary(self, plan, *, target_id=None):
        from .sms_primary import read_sms_dashboard
        if owner_tab_mode():
            from .sms_primary import read_sms_dashboard_api
            return read_sms_dashboard_api(self, target_id=target_id)
        agents = self.api.search_agents()
        with self.browser(plan) as page:
            return read_sms_dashboard(page, self.origin, self.location, self.location_name,
                                      agents, target_id=target_id)

    def checked_responder(self, plan, identifier, raw, expected_primary=None):
        if _is_external(plan):
            raise InstallationBlocked("External conversations have no native responder")
        identifier = native_id(identifier)
        if (not isinstance(raw, dict) or raw.get("id") != identifier
                or raw.get("locationId", self.location) != self.location
                or ("isPrimary" in raw and raw["isPrimary"] is not False)
                or ("channels" in raw and raw["channels"] != ["SMS"])):
            raise InstallationBlocked("Native responder conflicts with the SMS-only binding")
        if expected_primary is not None or "isPrimary" not in raw or "channels" not in raw:
            observed = self.sms_primary(plan, target_id=identifier)
            if expected_primary is not None and observed != expected_primary:
                raise InstallationBlocked("The location's SMS primary changed during installation")
            # The dashboard explicitly proved this ID has SMS only, with isPrimary false.
            return dict(raw, channels=["SMS"], isPrimary=False)
        return raw

    @contextmanager
    def browser(self, plan):
        if owner_tab_mode():
            raise InstallationBlocked("owner-tab mode: the build has no browser")
        endpoint = os.environ.get("GHL_MANAGED_CDP_URL", "")
        url = urlsplit(endpoint)
        if (url.scheme not in ("http", "ws") or url.hostname not in ("localhost", "127.0.0.1", "::1")
                or url.username or url.password or url.query or url.fragment):
            raise InstallationBlocked("Supply the client host's authenticated managed loopback browser")
        root = self.state_root
        lock_root = Path(os.environ.get("GHL_BROWSER_LOCK_DIR", ""))
        if (not lock_root.is_absolute() or not lock_root.is_dir() or lock_root.is_symlink()
                or not root.is_dir() or root.is_symlink()):
            raise InstallationBlocked("A shared Skill 6 endpoint lease directory and private state root are required")
        from playwright.sync_api import sync_playwright
        _, ui = _load_skill6()
        with (lock_root / (ui.sha(endpoint) + ".lock")).open("a") as lock, (
                root / "ats-browser-global.lock").open("a") as tenant_lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(tenant_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise InstallationBlocked("Managed browser already leased") from None
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(endpoint)
                devtools = browser.new_browser_cdp_session()
                try:
                    args = devtools.send("Browser.getBrowserCommandLine").get("arguments", [])
                finally:
                    devtools.detach()
                dedicated = os.environ.get("AD_TO_TEXT_CHROME_PROFILE")
                if (not dedicated or not Path(dedicated).is_absolute()
                        or not Path(dedicated).resolve().is_relative_to(root.resolve())
                        or Path(dedicated).resolve() == root.resolve() or Path(dedicated).is_symlink()
                        or [a for a in args if a.startswith("--user-data-dir")] != [f"--user-data-dir={dedicated}"]
                        or [a for a in args if a.startswith("--headless")] not in (["--headless"], ["--headless=new"])
                        or len(browser.contexts) != 1 or browser.contexts[0].service_workers):
                    raise InstallationBlocked("CDP target is not the dedicated headless CRM browser")
                tabs = [tab for context in browser.contexts for tab in context.pages]
                if len(tabs) != 1 or tabs[0].url != self.start_url:
                    raise InstallationBlocked("Exactly one managed browser tab must match the location's Funnels list")
                context = {"location_id": self.location, "location_name": self.location_name,
                           "start_url": self.start_url}
                ui.assert_tenant(tabs[0], context)
                context = tabs[0].context
                denied = []

                from contextvars import copy_context
                writer_context = copy_context()

                def gate(route):
                    if (denied or tabs[0].is_closed() or tabs[0].url != self.start_url or context.service_workers
                            or not browser.is_connected() or len(browser.contexts) != 1):
                        denied.append(True)
                        route.abort()
                        return
                    if route.request.method not in ("GET", "HEAD", "OPTIONS"):
                        try:
                            writer_context.copy().run(require_fence)
                        except InstallationBlocked:
                            denied.append(True)
                            route.abort()
                            return
                    route.continue_()

                def count_pages(extra):
                    if sum(len(item.pages) for item in browser.contexts) > 5:
                        denied.append(True)
                        extra.close()

                context.route("**/*", gate)
                context.on("page", count_pages)
                try:
                    tab = context.new_page()
                    try:
                        yield tab
                        if (denied or not browser.is_connected() or context.service_workers
                                or tabs[0].is_closed() or tabs[0].url != self.start_url):
                            raise InstallationBlocked("Browser write lease or global tab limit no longer permits this action")
                    finally:
                        tab.close()
                finally:
                    for extra in list(context.pages):
                        if extra not in tabs and not extra.is_closed():
                            extra.close()
                    context.remove_listener("page", count_pages)
                    context.unroute("**/*", gate)

    def read_page_metadata(self, plan, bindings, seo, *, page=None):
        if page is None:
            raise InstallationBlocked("Native SEO readback needs the active scoped editor")
        _, ui = _load_skill6()
        link = ui.builder(page).locator('a[href*="/preview/"]')
        if link.count() != 1:
            raise InstallationBlocked("Native preview link is ambiguous")
        url = https(link.get_attribute("href"))
        if f"{url.scheme}://{url.netloc}" != self.origin:
            raise InstallationBlocked("Native preview requires the permitted builder origin")
        view = page.context.new_page()
        try:
            response = view.goto(url.geturl(), wait_until="domcontentloaded", timeout=45000)
            if response is None or response.status != 200:
                return False
            observed = view.evaluate("""() => ({
                title: document.title,
                description: document.querySelector('meta[name="description"]')?.content,
                keywords: document.querySelector('meta[name="keywords"]')?.content,
                author: document.querySelector('meta[name="author"]')?.content,
                canonical: document.querySelector('link[rel="canonical"]')?.href
            })""")
            return observed == {"title": seo["title"], "description": seo["description"],
                                "keywords": ", ".join(seo["keywords"]), "author": seo["author"],
                                "canonical": seo["canonical"]}
        finally:
            view.close()

    def workflow_capture(self, plan, bindings):
        capture = self._section("workflowCapture")
        if capture.get("offer") != plan["offer"] or capture.get("scope") != self.scope:
            raise InstallationBlocked("Guarded workflow capture does not bind this approved offer")
        external = _is_external(plan, bindings)
        driver = self.routes.get("workflowDriver")
        if external and driver != "skill44-draft":
            raise InstallationBlocked("External conversations require the managed Skill 44 workflow driver")
        if driver == "skill44-draft":
            if external:
                from .skill44 import bind_external_capture
                capture = bind_external_capture(self, plan, capture)
            else:
                from .skill44 import bind_reference
                capture = bind_reference(self, plan, capture)
        return {**capture, "guardBinding": self._section("guard")}

    def agent_action_capture(self, plan, agent_id):
        if _is_external(plan):
            raise InstallationBlocked("External conversations have no native agent action capture")
        capture = self._section("agentActionCapture")
        if capture.get("scope") != self.scope or capture.get("knowledgeVersion") != plan["knowledgeVersion"]:
            raise InstallationBlocked("Native agent action capture was prepared for a different translation")
        return capture

    def validate_agent_actions(self, plan, readiness, specs):
        if _is_external(plan):
            raise InstallationBlocked("External conversations have no native agent actions")
        capture = self._section("agentActionCapture")
        expected = capture.get("actionBindings")
        if (not isinstance(expected, dict) or expected.get("payloadDigest") != digest(specs)
                or expected.get("owner") != plan["owner"] or expected.get("backupOwner") != plan["backupOwner"]
                or expected.get("goalFieldsDigest") != digest(plan["goalFields"]) or not expected.get("evidenceRef")):
            return False
        from .publication import _field
        if not isinstance(specs, list) or any(
                not isinstance(s, dict) or not isinstance(s.get("type"), str)
                or not isinstance(s.get("details"), dict) for s in specs):
            return False
        items = {s["type"]: s["details"] for s in specs}
        if len(items) != len(specs) or "humanHandOver" not in items:
            return False
        handoff = items["humanHandOver"]
        if _field(handoff, expected.get("ownerPath")) != plan["owner"]:
            return False
        if plan["goal"] == "book":
            calendar = readiness.get("calendar") if isinstance(readiness, dict) else None
            calendar_id = calendar.get("id") if isinstance(calendar, dict) else None
            booking = items.get("appointmentBooking")
            if (not isinstance(calendar_id, str) or not calendar_id
                    or not isinstance(booking, dict)
                    or expected.get("calendarId") != calendar_id):
                return False
            return _field(booking, expected.get("calendarPath")) == calendar_id
        if plan["goal"] == "qualify":
            update = items.get("updateContactField")
            field = plan["goalFields"].get("crmField")
            return (isinstance(update, dict) and isinstance(field, str) and bool(field.strip())
                    and _field(update, expected.get("fieldPath")) == field)
        if "triggerWorkflow" in items:
            return (_field(items["triggerWorkflow"], expected.get("workflowPath"))
                    == native_id(expected.get("outcomeWorkflowId")) and expected.get("silentOutcome") is True)
        return plan["goal"] == "guide"

    def agent_settings(self, plan, agent_id):
        if _is_external(plan):
            raise InstallationBlocked("External conversations have no native agent settings")
        hours = self._section("agentActionCapture").get("workingHours")
        from .provider import _matches, validate_working_hours
        validate_working_hours(hours)
        raw = self.api.request("GET", f"/conversation-ai/agents/{native_id(agent_id)}", version="v3")
        raw = self.checked_responder(plan, agent_id, raw)
        observed = self.api.request("GET", f"/conversation-ai/agents/{agent_id}/working-hours")
        return {"runtime": "native_ghl", "mode": raw.get("mode"), "nonPrimary": raw.get("isPrimary") is False,
                "workingHoursVerified": isinstance(hours, dict) and observed.get("success") is True
                and _matches(observed.get("data"), hours)}

    def workflow_folder(self, plan, folder_id):
        result = self.api.workflow("POST", "/workflows/search", {"filters": [
            {"field": "folderId", "operator": "eq", "value": native_id(folder_id)},
            {"field": "name", "operator": "eq", "value": plan["name"]},
        ], "limit": 2})
        rows = result.get("workflows")
        return (isinstance(rows, list) and len(rows) == result.get("count") == result.get("total") == 1
                and rows[0].get("locationId", self.location) == self.location
                and rows[0].get("folderId") == folder_id and rows[0].get("name") == plan["name"])

    def ensure_agent(self, plan, state):
        if _is_external(plan):
            raise InstallationBlocked("External conversations have no native agent")
        fields = ("mode", "nonPrimary", "runtime", "translationReceipt")
        observed = capture_operation(self, state, "agent-create", plan, {}, fields)
        modes = ("off", "auto-pilot") if "agent-arm" in state.state["operations"] else ("off",)
        if (observed.get("mode") not in modes or observed.get("nonPrimary") is not True
                or observed.get("runtime") != "native_ghl"):
            raise InstallationBlocked("Captured agent was not independently observed as an inactive native non-primary agent")
        return self.ensure_agent_actions(plan, observed["id"], state)

    def ensure_agent_actions(self, plan, agent_id, state):
        if _is_external(plan):
            raise InstallationBlocked("External conversations have no native agent actions")
        fields = ("mode", "nonPrimary", "runtime", "translationReceipt")
        return capture_operation(self, state, "agent-actions", plan, {"agentId": agent_id}, fields,
                                 known_id=agent_id)

    def ensure_guarded_workflow(self, plan, bindings, state):
        if _is_external(plan, bindings):
            self._require_external_routes(require_api=False)
        if self.routes.get("workflowDriver") == "skill44-draft":
            from .skill44 import Workflow
            return Workflow(self).create(plan, bindings, state)
        # The journal is on disk, so it keeps the checked digest and never the definition.
        fields = ("workflowFolderId", "workflowDigest", "status")
        observed = capture_operation(self, state, "workflow-create", plan, bindings, fields)
        if (not observed.get("workflowDigest")
                or observed.get("status") not in ("draft", "published")
                or (observed["status"] != "draft" and "workflow-published" not in state.state["operations"])):
            raise InstallationBlocked("Captured workflow lacks the expected guard graph and scoped draft status")
        return {"id": observed["id"], "workflowFolderId": native_id(observed["workflowFolderId"]),
                "workflowDigest": observed["workflowDigest"]}

    def verify_agent(self, plan, bindings, readiness, *, armed):
        from .activation import verify_agent
        verify_agent(self, plan, bindings, readiness, armed=armed)

    def validate_restore(self, plan, bindings):
        from .activation import rollback_target
        return rollback_target(self, plan, bindings)

    def _receipt(self, plan, key, identifier, **observations):
        return {"id": identifier, **{name: plan[name] for name in ("locationId", "campaignId", "revision")},
                "operationKey": key, **observations}

    def _deployment(self, name, plan, bindings, key, mode):
        if not plan.get("runId") or not valid_fence(plan.get("fence")):
            raise InstallationBlocked("Deployment control requires an active fenced Command Center run")
        try:
            from connection import post
        except ImportError:
            raise InstallationBlocked("The worker's authenticated Command Center connector is unavailable") from None
        return post("deployment", {"runId": plan["runId"], "fence": plan["fence"], "operation": name,
                                  "key": key, "mode": mode, "bindings": bindings}, signed=True)["receipt"]

    def _agent(self, bindings):
        identifier = native_id(bindings.get("agentId"))
        path = f"/conversation-ai/agents/{identifier}"
        current = self.api.request("GET", path, version="v3")
        current = self.checked_responder({}, identifier, current)
        if current.get("autoPilotMaxMessages") != 6:
            raise InstallationBlocked("Native agent no longer matches the non-primary SMS-only binding")
        return path, current

    def _workflow_handoff(self, plan, bindings, key):
        from .provider import workflow_digest

        workflow_id = native_id(bindings.get("workflowId"))
        external = _is_external(plan, bindings)
        if external:
            self._require_external_routes(require_api=False)
            if (bindings.get("workflowApi") != "managed"
                    or not isinstance(bindings.get("workflowFolderId"), str)
                    or not bindings.get("workflowFolderId")
                    or not isinstance(bindings.get("workflowDigest"), str)
                    or not bindings.get("workflowDigest")):
                raise InstallationBlocked("External workflow handoff requires the managed workflow binding")
        if bindings.get("workflowApi") == "v3":
            observed = self.api.workflow_definition(workflow_id)
        elif self.routes.get("workflowDriver") == "skill44-draft":
            from .skill44 import Workflow
            observed = Workflow(self).observed(workflow_id)
        else:
            observed = run_capture(self, "workflow-definition", plan, bindings)
            if not observed or observed.get("id") != workflow_id or not isinstance(observed.get("definition"), dict):
                raise InstallationBlocked("Captured workflow lacks independent full native definition and identity readback")
        if observed.get("warnings") or workflow_digest(observed["definition"], self) != bindings["workflowDigest"]:
            raise InstallationBlocked("Skill 44 could not reconcile the complete installed workflow graph")
        if bindings.get("workflowApi") == "v3":
            folder_verified = self.workflow_folder(plan, bindings["workflowFolderId"])
        else:
            folder_verified = observed.get("workflowFolderId") == bindings["workflowFolderId"]
        if not folder_verified:
            raise InstallationBlocked("Skill 44 workflow folder readback failed")
        if observed.get("status") == "published" and not external:
            from .routes import require_bound_guard
            skill44 = bindings.get("workflowApi") != "v3" and self.routes.get("workflowDriver") == "skill44-draft"
            require_bound_guard(lambda: (self._saved_steps(plan, bindings) if skill44
                                         else observed["definition"].get("actions")),
                                lambda: self._section("guard"), InstallationBlocked,
                                (lambda: self._saved_row(bindings)) if skill44 else None)
        report, dependencies = self.check_workflow_graph(plan, bindings, observed["definition"],
                                                         saved_observed=observed)
        return self._receipt(plan, key, workflow_id, status=observed.get("status"), eligibilityBeforeAssignment=True,
                             singleResponder=True, parallelRouteCount=0, openingMode="assignment-owned",
                             skill44Receipt=digest([self.scope, workflow_id, bindings["workflowDigest"], report, dependencies]))

    def check_workflow_graph(self, plan, bindings, definition, *, draft=False, saved_observed=None):
        if _is_external(plan, bindings):
            self._require_external_routes(require_api=False)
            proof = self._section("skill44")
            if (proof.get("scope") != self.scope or not plan.get("prefix")
                    or proof.get("prefix") != plan.get("prefix")
                    or not plan.get("number") or proof.get("line") != plan.get("number")
                    or proof.get("formIds") != []
                    or not proof.get("captureEvidenceRef")
                    or not proof.get("folderEvidenceRef")
                    or not plan.get("folder")
                    or proof.get("workflowFolderName") != plan.get("folder")):
                raise InstallationBlocked("Skill 44 role, line, folder and guard evidence is incomplete")
            folder_id = native_id(proof.get("workflowFolderId"))
            capture = self.workflow_capture(plan, bindings)
            from .routes import verify_saved_graph
            root_id = verify_saved_graph(plan, bindings, capture, self._section("guard"),
                                         definition, managed=bindings.get("workflowApi") != "v3")
            if (not plan.get("name")
                    or definition.get("name", plan.get("name")) != plan.get("name")
                    or definition.get("folderId", folder_id) != folder_id
                    or definition.get("targetActionId", root_id) != root_id):
                raise InstallationBlocked("Saved workflow identity or folder binding changed")
            if draft:
                if saved_observed is not None:
                    raise InstallationBlocked("Draft intent cannot claim a saved workflow")
            else:
                if (not isinstance(saved_observed, dict)
                        or saved_observed.get("definition") != definition
                        or saved_observed.get("warnings")):
                    raise InstallationBlocked("Independent saved workflow readback is required")
            return {"verdict": "PASS"}, {"verdict": "PASS", "ats_saved_trigger_guard": "passed"}
        from importlib.util import module_from_spec, spec_from_file_location
        proof = self._section("skill44")
        if (proof.get("scope") != self.scope or proof.get("prefix") != plan["prefix"]
                or proof.get("line") != plan["number"] or proof.get("formIds") != []
                or proof.get("guardDominatesAssignment") is not True or proof.get("soleRoute") is not True
                or not proof.get("captureEvidenceRef")):
            raise InstallationBlocked("Skill 44 role, line and guard evidence is incomplete")
        configured = os.environ.get("AD_TO_TEXT_SKILL44_ROOT")
        root = Path(configured) if configured else Path(__file__).resolve().parents[2] / "44-convert-and-flow-operator"
        tool = root / "tools" / "validate_graph.py"
        if not tool.is_file():
            raise InstallationBlocked("The installed Skill 44 graph validator is unavailable")
        spec = spec_from_file_location("ats_skill44_graph", tool)
        if spec is None or spec.loader is None:
            raise InstallationBlocked("The installed Skill 44 graph validator does not load")
        mod = module_from_spec(spec)
        spec.loader.exec_module(mod)
        if self.routes.get("workflowDriver") == "skill44-draft":
            from inspect import Parameter, signature
            try:
                callback = signature(mod.validate_build_contract).parameters.get("ats_saved_graph_check")
                compatible = (callback is not None and callback.kind in (Parameter.KEYWORD_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
                              and getattr(mod, "ATS_SAVED_TRIGGER_GUARD", None) == "ats_saved_trigger_guard")
            except (AttributeError, TypeError, ValueError):
                compatible = False
            if not compatible:
                raise InstallationBlocked("The installed Skill 44 validator lacks saved ATS graph verification; install the matching approved version")
        # Check the compiled intent and independently read saved graph using
        # the same branch, dependency and termination rules.
        from .routes import verify_saved_graph
        capture = self.workflow_capture(plan, bindings)
        root_id = verify_saved_graph(plan, bindings, capture, self._section("guard"),
                                     definition, managed=bindings.get("workflowApi") != "v3")
        if self.routes.get("workflowDriver") == "skill44-draft":
            from .routes import workflow_values
            values = workflow_values(plan, bindings, self._section("guard"))
            if not draft:
                # Workflow.observed() adds name/folderId/targetActionId to the saved
                # readback; skill44.definition() (the compiler's graph form) has
                # actions/edges/triggers/settings only. A present identity field must
                # match exactly; an absent field falls back to its expected value.
                if (definition.get("name", plan.get("name")) != plan.get("name")
                        or definition.get("folderId", proof.get("workflowFolderId"))
                        != proof.get("workflowFolderId")
                        or definition.get("targetActionId", root_id) != root_id):
                    raise InstallationBlocked("Saved workflow identity or folder binding changed")
            # Each provider message identity and the scoped claim body are embedded
            # exactly once: a duplicate guard body would duplicate the message ID.
            rendered_guard = _render_ats(capture["nodes"]["guard"].get("attributes"), values)
            for field in ("messageId", "contactId", "conversationId"):
                if _occurrences(rendered_guard, values["GUARD_BODY"][field]) != 1:
                    raise InstallationBlocked("The guard must carry each provider message identity exactly once")
            if _occurrences(rendered_guard, values["GUARD_BODY"]) != 1:
                raise InstallationBlocked("The guard must carry one exact scoped claim body")
        actions = definition["actions"]
        edges = definition["edges"]
        if not actions or any(edge.get("goto") for edge in edges):
            raise InstallationBlocked("Skill 44 handoff received an unexpected native graph")
        observed_ids = {action["id"] for action in actions}
        parents = {}
        successor = {}
        for edge in edges:
            source, target = edge["from"], edge["to"]
            if source not in observed_ids or target not in observed_ids or target in parents:
                raise InstallationBlocked("Saved workflow has ambiguous native parent identities")
            parents[target] = source
            successor.setdefault(source, []).append(edge)
        nodes = []
        for action in actions:
            identifier = action["id"]
            outgoing = successor.get(identifier, [])
            node = {"id": identifier, "parentKey": parents.get(identifier), "type": action["type"]}
            if len(outgoing) == 2 and all(edge.get("branch") for edge in outgoing):
                node["type"] = "if_else"
                node["branches"] = {edge["branch"]: edge["to"] for edge in outgoing}
            elif len(outgoing) == 1 and not outgoing[0].get("branch"):
                node["next"] = outgoing[0]["to"]
            elif not outgoing and action["type"] == self.workflow_capture(plan, bindings)["terminalType"]:
                node["type"] = "end"
            else:
                raise InstallationBlocked("Skill 44 could not project an explicit observed workflow branch or terminal")
            nodes.append(node)
        report = mod.graph(nodes, nodes, root_id)
        manifest = proof.get("dependencyManifest")
        contract = proof.get("buildContract")
        managed_ats = self.routes.get("workflowDriver") == "skill44-draft"
        kwargs = {}
        if managed_ats:
            if "reviewedPlaybook" in proof:
                from .ats_contract import produce_contract
                contract = produce_contract(plan, proof, self.agent_action_capture(plan, bindings.get("agentId")), bindings)
            # ATS intent and scope are bound to the frozen plan even before a
            # saved workflow exists; this is not evidence of saved behavior.
            from .ats_bridge import expected_ats_trigger, saved_graph_check
            if not isinstance(contract, dict) or contract.get("trigger") != expected_ats_trigger(plan):
                raise InstallationBlocked("The Skill 38 contract does not bind this ATS trigger")
            if draft:
                if saved_observed is not None:
                    raise InstallationBlocked("Draft intent cannot claim a saved workflow")
            else:
                if not isinstance(saved_observed, dict) or saved_observed.get("definition") != definition:
                    raise InstallationBlocked("Independent saved workflow readback is required")
                kwargs["ats_saved_graph_check"] = saved_graph_check(self, plan, bindings, saved_observed)
        elif draft:
            raise InstallationBlocked("Invalid saved workflow verification mode")
        dependencies = mod.validate_build_contract(
            contract, manifest if isinstance(manifest, dict) else {},
            not isinstance(manifest, dict), "ats-skill44-build-contract", **kwargs,
        )
        references = mod.dependencies(definition)
        manifest = proof.get("dependencyManifest", {})
        if (not isinstance(manifest, dict) or any(
                value not in mod.strings(manifest.get(kind))
                for kind, values in references.items() for value in values)):
            raise InstallationBlocked("Saved graph refers to an unconfirmed Skill 44 dependency")
        # The sole permitted pre-create exception remains visibly UNVERIFIED:
        # every other schema, manifest, dependency, and graph check must pass.
        draft_unverified = (managed_ats and draft and isinstance(manifest, dict)
                            and dependencies.get("verdict") == "UNVERIFIED"
                            and dependencies.get("ats_saved_trigger_guard") == "unverified"
                            and dependencies.get("reason") == "ats_saved_graph_check missing; ats saved graph unproven"
                            and not dependencies.get("schema_errors") and not dependencies.get("missing"))
        saved_pass = (not draft and dependencies.get("verdict") == "PASS"
                      and (not managed_ats or dependencies.get("ats_saved_trigger_guard") == "passed"))
        if report["verdict"] != "PASS" or not (saved_pass or draft_unverified):
            raise InstallationBlocked("Skill 44 workflow graph or dependency verification failed")
        return report, dependencies

    def _captured_page_operation(self, name, plan, bindings, mutate):
        from .publication import page_operation
        return page_operation(self, name, plan, bindings, mutate)

    def observe(self, name, plan, bindings, key):
        if _is_external(plan, bindings) and (name.startswith("agent-") or name == "handoff-active"):
            raise InstallationBlocked(f"External installations do not support the native {name} operation")
        if name in ("deployment-prepare", "deployment-open", "deployment-hold", "deployment-resume-ready",
                    "deployment-archive", "deployment-restore"):
            return self._deployment(name, plan, bindings, key, "observe")
        if name == "workflow-handoff":
            return self._workflow_handoff(plan, bindings, key)
        if name in ("workflow-draft", "workflow-published", "handoff-active", "deployment-rollback", "prior-workflow-draft") or (
                name == "agent-arm" and self._section("routes").get("agentApi") != "v3"):
            if (name in ("workflow-draft", "workflow-published", "prior-workflow-draft")
                    and self.routes.get("workflowDriver") == "skill44-draft"):
                from .skill44 import Workflow
                observed = Workflow(self).observed(native_id(bindings["workflowId"]))
            else:
                observed = run_capture(self, name, plan, bindings)
            if observed is None:
                return None
            if name.startswith("workflow-") or name == "prior-workflow-draft":
                from .provider import workflow_digest
                if (not isinstance(observed.get("definition"), dict)
                        or workflow_digest(observed["definition"], self) != bindings.get("workflowDigest")):
                    raise InstallationBlocked("Captured provider workflow graph differs from the approved deployment")
            # Raise rather than return None: nothing is clicked on a state the CRM has not named.
            if name == "workflow-draft" and observed.get("statusUnset"):
                raise InstallationBlocked("The CRM shows no status for this automation, so it is not proven stopped")
            if (name == "workflow-published" and observed.get("status") == "published"
                    and not _is_external(plan, bindings)):
                # A person can press Publish in the CRM, so an already published guard is checked too.
                from .routes import require_bound_guard
                require_bound_guard(lambda: self._saved_steps(plan, bindings), lambda: self._section("guard"),
                                    InstallationBlocked, lambda: self._saved_row(bindings))
            if name == "handoff-active" and (observed.get("id") != bindings["agentId"]
                    or observed.get("automationPaused") is not True or observed.get("humanHandoff") is not True
                    or observed.get("owner") != plan["owner"]
                    or observed.get("backupOwner") != plan["backupOwner"]
                    or type(observed.get("activeCount")) is not int or observed["activeCount"] < 0
                    or type(observed.get("handedOffCount")) is not int
                    or observed["handedOffCount"] != observed["activeCount"]
                    or not observed.get("activeThreadInventoryRef")):
                raise InstallationBlocked("Active thread handoff lacks scoped ownership and completion evidence")
            if name == "deployment-rollback":
                reviewed = self.validate_restore(plan, bindings)
                snapshot = self._section("rollbackSnapshot")
                restored = observed.get("bindings")
                if (not isinstance(restored, dict) or restored != reviewed
                        or observed.get("workflowStatus") != "draft" or observed.get("pausedNotice") is not True
                        or observed.get("automationPaused") is not True
                        or observed.get("enrollmentOpen") is not False or snapshot.get("scope") != self.scope
                        or snapshot.get("commandRevision") != plan.get("commandRevision")):
                    raise InstallationBlocked("Rollback readback differs from the reviewed paused snapshot")
            return self._receipt(plan, key, native_id(observed.pop("id")), **observed)
        if name == "agent-arm":
            _, observed = self._agent(bindings)
            return self._receipt(plan, key, observed["id"], mode=observed.get("mode"), nonPrimary=True)
        if name in ("page-publish", "page-pause", "page-resume"):
            observed = self._captured_page_operation(name, plan, bindings, False)
            return self._receipt(plan, key, bindings["pageId"], **observed) if observed else None
        raise InstallationBlocked(f"No supported managed readback for {name}")

    def _saved_row(self, bindings):
        """The saved row with its layout keys. Only the Skill 44 draft route reads one."""
        if self.routes.get("workflowDriver") != "skill44-draft":
            return None
        from .skill44 import Workflow
        return Workflow(self).read(native_id(bindings["workflowId"]))[0]

    def _saved_steps(self, plan, bindings):
        """The guard step exactly as saved: the other readbacks show a bound credential as unbound."""
        if self.routes.get("workflowDriver") == "skill44-draft":
            from .skill44 import Workflow, _six_steps
            return _six_steps(self, Workflow(self).read(native_id(bindings["workflowId"]))[0])
        observed = run_capture(self, "workflow-definition", plan, bindings) or {}
        return (observed.get("definition") or {}).get("actions")

    def mutate(self, name, plan, bindings, key):
        if _is_external(plan, bindings) and (name.startswith("agent-") or name == "handoff-active"):
            raise InstallationBlocked(f"External installations do not support the native {name} operation")
        if name in ("deployment-prepare", "deployment-open", "deployment-hold", "deployment-resume-ready",
                    "deployment-archive", "deployment-restore"):
            result = self._deployment(name, plan, bindings, key, "mutate")
            return result.get("id") if isinstance(result, dict) else None
        if (name == "workflow-draft" and self.routes.get("workflowDriver") == "skill44-draft"
                and not self.profile.get("nativeOperations", {}).get(name)):
            # No screen recipe: the CRM's documented status call. The driver's read is the proof.
            self.api.workflow_status(native_id(bindings["workflowId"]), "draft")
            receipt = self.observe(name, plan, bindings, key)
            if not receipt:
                raise InstallationBlocked(f"{name}: could not independently reconcile the native operation")
            return receipt["id"]
        if name in ("workflow-draft", "workflow-published", "handoff-active", "deployment-rollback", "prior-workflow-draft") or (
                name == "agent-arm" and self._section("routes").get("agentApi") != "v3"):
            if name == "deployment-rollback":
                self.validate_restore(plan, bindings)
            if name in ("agent-arm", "workflow-published") and not plan.get("publish"):
                raise InstallationBlocked("Captured native activation requires publication approval")
            if name == "workflow-published" and owner_tab_mode():
                raise WriteRefused(OWNER_TAB_PUBLISH)
            if name == "workflow-published" and not _is_external(plan, bindings):
                from .routes import require_bound_guard
                require_bound_guard(lambda: self._saved_steps(plan, bindings), lambda: self._section("guard"),
                                    load_row=lambda: self._saved_row(bindings))
            run_capture(self, name, plan, bindings, mutate=True)
            receipt = self.observe(name, plan, bindings, key)
            if not receipt:
                raise InstallationBlocked(f"{name}: could not independently reconcile the native operation")
            return receipt["id"]
        if name == "agent-arm":
            readiness = self.preflight(plan)
            self.verify_agent(plan, bindings, readiness, armed=False)
            path, observed = self._agent(bindings)
            if observed.get("mode") != "off":
                raise InstallationBlocked("Native agent cannot safely enter autopilot from the observed mode")
            updated = self.api.request("PUT", path, version="v3", body={
                "mode": "auto-pilot", "isPrimary": False, "autoPilotMaxMessages": 6})
            return native_id(updated.get("id"))
        if name in ("page-publish", "page-pause", "page-resume"):
            return self._captured_page_operation(name, plan, bindings, True)
        raise InstallationBlocked(f"No supported managed mutation for {name}")
