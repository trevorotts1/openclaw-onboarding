"""Approval-gated Skill 6 publication and independent canonical readback."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib
from pathlib import Path
import re
from urllib.parse import urlsplit

from .domain import IN_RUN, page_record, recipe_values
from .fence import require_fence
from .highlevel import native_id
from .journal import InstallationBlocked
from .native import _load_skill6, read_draft
from .plan import https, identity, valid_page_fields


def _field(record, path):
    if not isinstance(path, list) or not path or len(path) > 32:
        raise InstallationBlocked("Missing canonical Skill 6 response field path")
    try:
        for key in path:
            if not ((isinstance(record, dict) and isinstance(key, str))
                    or (isinstance(record, list) and type(key) is int and key >= 0)):
                raise ValueError
            record = record[key]
        return record
    except (IndexError, KeyError, ValueError):
        raise InstallationBlocked("The canonical page response schema has changed") from None


def _validate(client, name, plan, bindings):
    captured = client._section("pageOperations").get(name)
    page_id = native_id(bindings.get("pageId"))
    if (not isinstance(captured, dict) or not captured.get("evidenceRef")
            or captured.get("scope") != client.scope or captured.get("pageId") != page_id
            or captured.get("commandRevision") != plan.get("commandRevision")
            or captured.get("url") != bindings.get("url") or plan["url"] != bindings.get("url")
            or not bindings.get("pageContentDigest")
            or captured.get("pageContentDigest") != bindings["pageContentDigest"]):
        raise InstallationBlocked(f"Missing target-bound Skill 6 capture for {name}")
    if all(key in plan for key in ("companyId", "workspaceId", "locationId", "campaignId", "revision")):
        scope = identity(plan)
        if scope != client.scope or captured.get("scope") != scope:
            raise InstallationBlocked(f"Missing target-bound Skill 6 capture for {name}")
    if (not isinstance(bindings["pageContentDigest"], str)
            or not re.fullmatch("[a-f0-9]{64}", bindings["pageContentDigest"])):
        raise InstallationBlocked("Missing independent approved page content digest")
    editor = https(captured.get("editorUrl"))
    if (not re.fullmatch(rf"/(?:v2/)?location/{client.location}/page-builder/{page_id}/?", editor.path)
            or f"{editor.scheme}://{editor.netloc}" != client.origin or editor.query):
        raise InstallationBlocked("Skill 6 publication capture points to another editor")
    expected = captured.get("pausedContentDigest") if name == "page-pause" else bindings["pageContentDigest"]
    if (not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected)
            or (name == "page-pause" and expected == bindings["pageContentDigest"])):
        raise InstallationBlocked("Missing independent approved page content digest")
    canonical = https(captured.get("canonicalRead"))
    if (canonical.netloc not in ("services.leadconnectorhq.com", "backend.leadconnectorhq.com", editor.netloc)
            or canonical.query or not canonical.path.startswith(("/funnels/page/", "/funnels/funnel/fetch/"))
            or any(piece in (".", "..") for piece in canonical.path.split("/"))
            or not re.fullmatch(r"/[A-Za-z0-9_/-]+", canonical.path)):
        raise InstallationBlocked("Unapproved canonical Skill 6 page source")
    fields = captured.get("fields")
    if not valid_page_fields(fields):
        raise InstallationBlocked("Supply observed native response field paths")
    return captured, expected, canonical


def _approve(client, name, plan, capture):
    from ghl_publish_approval import require_publish
    root = Path(capture.get("evidenceRoot", ""))
    if (not plan.get("publish") or not root.is_absolute() or root.is_symlink()
            or not root.resolve().is_relative_to(client.state_root.resolve())):
        raise InstallationBlocked("Missing scoped Skill 6 publication authority or evidence root")
    if name != "page-pause":
        # Every publish, resume included, needs the owner's current yes for this page, address and content.
        _page_evidence(capture["pageId"]).require_approval(client, plan, capture)
    record = require_publish(capture["approvalRef"], location_id=client.location, page_id=capture["pageId"],
                             evidence_root=str(root))
    if record.get("location_id") != client.location:
        raise InstallationBlocked("Skill 6 approval requires the exact provider location")


def _steps(client, ui, capture, name, *, writable=False):
    steps = capture.get(name)
    if (not isinstance(steps, list) or not steps
            or not writable and any(not s.get("action", "").startswith("expect_") for s in steps)):
        raise InstallationBlocked("Missing or mutable Skill 6 assertion steps")
    scope = {"location_id": client.location, "location_name": client.location_name,
             "start_url": capture["editorUrl"]}
    step = {"id": "ats-page-state", "action": "options", "frame": "funnel-builder",
            "capture_source": capture["evidenceRef"], "steps": steps}
    prepared = ui.validate_job({**scope, "publish": False, "steps": [step]}, client.state_root)
    return {**prepared["steps"][0], "_context": scope}


def terminal(ui, page, scope, control, *, frame=None):
    """Only the designated, observed exact publication control under caller approval."""
    if (not isinstance(control, dict) or set(control) != {"by", "role", "value"}
            or control["by"] != "role" or control["role"] != "button"
            or control["value"] not in ("Publish", "Publish Page", "Publish Workflow")):
        raise InstallationBlocked("No supported, unambiguous publication control was observed")
    ui.assert_tenant(page, scope)
    if page.url.rstrip("/") != scope["start_url"].rstrip("/"):
        raise InstallationBlocked("Publication editor changed before the approved action")
    target = ui.option_locator(page, control, frame)
    if target.count() != 1 or not target.is_visible() or not target.is_enabled():
        raise InstallationBlocked("Native publication control changed or is ambiguous")
    require_fence()
    ui.click(target)
    ui.assert_tenant(page, scope)


def _require_saved_draft(ui, page, scope, page_id, expected):
    """The last read before Publish: the saved draft, in its own tab, is still only the approved block."""
    check = page.context.new_page()
    try:
        draft = read_draft(check, ui, scope, page_id)
    finally:
        check.close()
    if draft is None or hashlib.sha256(draft[1].encode()).hexdigest() != expected:
        raise InstallationBlocked("The saved draft differs from the approved revision; nothing was published")


def _public(plan, fragment, paused):
    # No CRM credentials, redirects, cookies or execution of landing page scripts.
    from urllib.request import Request, build_opener
    from .guard import NoRedirect
    request = Request(plan["url"], headers={"Cache-Control": "no-cache", "Accept": "text/html"})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        if (response.status != 200 or response.geturl() != plan["url"]
                or response.headers.get_content_type() != "text/html"):
            raise InstallationBlocked("The landing URL did not return its own HTML document")
        raw = response.read(8388609)
        result = raw.decode("utf-8") if len(raw) <= 8388608 else None
    if (not result or result.count(fragment) != 1 or
            (paused and re.search(r'href\s*=\s*["\']?\s*sms:', result, re.I))):
        raise InstallationBlocked("The approved URL does not expose exactly the expected live SMS or pause fragment")


def _page_evidence(page_id):
    """The owner's real approval for this exact page. Never create or infer one here."""
    try:
        page_evidence = importlib.import_module(".page_evidence", __package__)
    except ImportError:
        raise InstallationBlocked(
            f"Publishing needs the owner's publish approval for page {page_id}; "
            "nothing in this build can supply it yet") from None
    return page_evidence


def _build_page(client, name, plan, bindings):
    location, page_id = native_id(client.location), native_id(bindings.get("pageId"))
    known = {"url": plan.get("url"), "pageId": page_id, "pageContentDigest": bindings.get("pageContentDigest"),
             "editorUrl": f"{client.origin}/v2/location/{location}/page-builder/{page_id}"}
    # The recipe comes first: never ask the owner to approve a page whose controls cannot be built.
    recipe = recipe_values(name, {**known, "appOrigin": client.origin, "locationId": location,
                                  "funnelId": bindings.get("funnelId"), "stepId": bindings.get("stepId"),
                                  "evidenceRef": IN_RUN + "page"})
    approval, root = _page_evidence(page_id).binding(
        client.state_root, location, page_id, known["url"], known["pageContentDigest"])
    return {**recipe, **known, "approvalRef": approval, "evidenceRoot": str(root)}


def ready(client, name, plan, bindings):
    # Pause and resume need a recorded paused notice, so they stay capture-only.
    if name == "page-publish":
        page_record(client, name, plan, lambda: _build_page(client, name, plan, bindings),
                    lambda: _ready(client, name, plan, bindings))
    _ready(client, name, plan, bindings)


def _ready(client, name, plan, bindings):
    _, ui = _load_skill6()
    capture, _, _ = _validate(client, name, plan, bindings)
    _approve(client, name, plan, capture)
    _steps(client, ui, capture, "readback")
    _steps(client, ui, capture, "before")
    if capture.get("mutation"):
        _steps(client, ui, capture, "mutation", writable=True)
    if capture.get("terminal") not in ({"by": "role", "role": "button", "value": "Publish"},
                                        {"by": "role", "role": "button", "value": "Publish Page"}):
        raise InstallationBlocked("No approved terminal page control")


def page_operation(client, name, plan, bindings, mutate):
    ready(client, name, plan, bindings)
    _, ui = _load_skill6()
    capture, expected, source = _validate(client, name, plan, bindings)
    _approve(client, name, plan, capture)
    from ghl_publish_approval import require_published
    steps = _steps(client, ui, capture, "readback")
    scope = steps["_context"]
    with client.browser(plan) as page:
        if mutate:
            before = _steps(client, ui, capture, "before")
            page.goto(scope["start_url"], wait_until="domcontentloaded", timeout=45000)
            ui.options(page, before)
            if capture.get("mutation"):
                ui.options(page, _steps(client, ui, capture, "mutation", writable=True))
            _approve(client, name, plan, capture)
            if name != "page-pause":  # a pause takes the page down, so nothing here may hold it back
                _require_saved_draft(ui, page, scope, bindings["pageId"], expected)
            terminal(ui, page, scope, capture.get("terminal"), frame="funnel-builder")
            return bindings["pageId"]

        # Observe the editor's own canonical GET. Never construct private requests.
        def match(response):
            return response.request.method == "GET" and response.url == source.geturl()

        with page.expect_response(match, timeout=45000) as pending:
            page.goto(scope["start_url"], wait_until="domcontentloaded", timeout=45000)
            ui.assert_tenant(page, scope)
        response = pending.value
        if response.status != 200 or response.from_service_worker or response.request.redirected_from:
            raise InstallationBlocked("Missing independent live page response")
        record = response.json()
        fields = capture["fields"]
        actual = {key: _field(record, fields.get(key)) for key in
                  ("page_id", "location_id", "page_version", "page_type", "url", "fragment")}
        if actual["location_id"] != client.location or actual["page_id"] != bindings["pageId"]:
            raise InstallationBlocked("Canonical page readback belongs to another object")
        fragment = actual.pop("fragment")
        if (actual["page_type"] not in ("published", "live") or actual["url"] != plan["url"]
                or not isinstance(fragment, str) or hashlib.sha256(fragment.encode()).hexdigest() != expected):
            # Positive precondition evidence is mandatory for a transition.
            ui.options(page, _steps(client, ui, capture, "before"))
            return None
        ui.options(page, steps)
        actual.update(source="GET " + urlsplit(response.url).path,
                      observed_at=datetime.now(timezone.utc).isoformat())
        require_published(capture["approvalRef"], actual, location_id=client.location, page_id=bindings["pageId"],
                          evidence_root=capture["evidenceRoot"])
        paused = name == "page-pause"
        _public(plan, fragment, paused)
        return {"url": actual["url"], "published": True, "pausedNotice": paused,
                "pageContentDigest": expected, "pageVersion": actual["page_version"]}
