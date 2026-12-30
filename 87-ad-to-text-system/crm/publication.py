"""Approval-gated Skill 6 publication and independent canonical readback."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib
import os
from pathlib import Path
import re
import shlex
from urllib.parse import urljoin, urlsplit

from .domain import IN_RUN, page_record, recipe_values
from .fence import require_fence
from .highlevel import native_id
from .journal import InstallationBlocked, NoRecipe, WriteRefused
from .native import (CRM_API_HOSTS, _check_saved, _load_skill6, editor_address, managed_page,
                     read_draft, record_replies)
from .plan import https, identity, valid_page_fields


class _CheckStuck(InstallationBlocked):
    """Cloudflare's browser check never gave way to the page."""


class _PublicUnreachable(InstallationBlocked):
    """The public address timed out or the connection failed."""


class _PublicRedirected(InstallationBlocked):
    """The public address redirected instead of serving the page itself."""


class _PublicStatus(InstallationBlocked):
    """The public address answered with an HTTP status other than 200."""


class _PublicNotHtml(InstallationBlocked):
    """The public address did not answer with an HTML document."""


class _PublicMismatch(InstallationBlocked):
    """The public page answered but does not hold the approved fragment exactly once."""


_PUBLIC_READ_NEXT = (
    "The CRM shows the page as published, so do not press Publish again; wait two minutes, press Retry in "
    "Command Center, and if it stops here again send this to your operator.")


def _unreachable(url):
    return _PublicUnreachable(f"{url} could not be reached: the connection timed out or failed")


def _answered(url, status):
    if 300 <= status < 400:
        return _PublicRedirected(f"{url} redirected with HTTP status {status} instead of serving the page itself")
    return _PublicStatus(f"{url} answered with HTTP status {status} instead of 200")


def _owner_tab():
    """The one writer setting that turns off the build's own browser."""
    return os.environ.get("AD_TO_TEXT_CRM_SCREEN") == "owner-tab"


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
    if name == "page-pause":
        # A takedown needs no yes: the hook only binds its record to this page, address and content.
        _page_evidence(capture["pageId"]).require_approval(client, plan, capture, takedown=True)
        return
    from ghl_publish_approval import require_publish
    root = Path(capture.get("evidenceRoot", ""))
    if (not plan.get("publish") or not root.is_absolute() or root.is_symlink()
            or not root.resolve().is_relative_to(client.state_root.resolve())):
        raise InstallationBlocked("Missing scoped Skill 6 publication authority or evidence root")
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
             "start_url": editor_address(capture["editorUrl"])}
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


def _require_saved_draft(ui, page, scope, bindings, expected):
    """The last read before Publish: the saved draft, in its own tab, is still only the approved block."""
    check = page.context.new_page()
    try:
        draft = read_draft(check, ui, scope, bindings["pageId"], bindings)
    finally:
        check.close()
    if draft is None or hashlib.sha256(draft[1].encode()).hexdigest() != expected:
        raise InstallationBlocked("The saved draft differs from the approved revision; nothing was published")


def _public(client, plan, fragment, paused):
    # No CRM credentials, redirects or cookies. Page scripts run only when a browser check forces a browser read.
    from http.client import HTTPException
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, build_opener
    from .guard import NoRedirect
    url = plan["url"]
    request = Request(url, headers={"Cache-Control": "no-cache", "Accept": "text/html", "User-Agent": "AdToText-Service/1.0"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            if response.status != 200:
                raise _answered(url, response.status)
            if response.geturl() != url:
                raise _PublicRedirected(f"{url} redirected to another address instead of serving the page itself")
            if response.headers.get_content_type() != "text/html":
                raise _PublicNotHtml(f"{url} did not answer with an HTML document")
            raw = response.read(8388609)
    except HTTPError as error:
        # Cloudflare's "Just a moment" check is not the page: only a browser can see what is behind it.
        if error.code != 403 or error.headers.get("cf-mitigated") != "challenge":
            raise _answered(url, error.code) from None
        try:
            raw = _browser_public(client, plan)
        except (TimeoutError, OSError, HTTPException):
            raise _unreachable(url) from None
    except (URLError, TimeoutError, OSError, HTTPException):
        raise _unreachable(url) from None
    try:
        result = raw.decode("utf-8") if len(raw) <= 8388608 else None
    except UnicodeDecodeError:
        raise _PublicNotHtml(f"{url} did not answer with an HTML document that could be read as text") from None
    if (not result or result.count(fragment) != 1 or
            (paused and re.search(r'href\s*=\s*["\']?\s*sms:', result, re.I))):
        raise _PublicMismatch("The approved URL does not expose exactly the expected live SMS or pause fragment")


def _browser_public(client, plan):
    """The same address rule, read through the managed browser the hand-publish check uses."""
    url = plan["url"]
    if _owner_tab():
        raise _CheckStuck(
            f"Cloudflare's browser check on {url} stopped the build, and owner-tab mode has no browser to clear it.")
    with managed_page(client, plan) as page:
        def arrived(response):  # the document that replaces the check: never the check, never a reload of this address
            to = response.headers.get("location")
            return (response.request.is_navigation_request() and response.frame == page.main_frame
                    and response.headers.get("cf-mitigated") != "challenge"
                    and not (300 <= response.status < 400 and to and urljoin(url, to) == url))

        # A service worker left in the CRM profile would make every later browser lease refuse.
        page.add_init_script("if (window.ServiceWorkerContainer) ServiceWorkerContainer.prototype.register = "
                             "() => Promise.reject(new Error('blocked'))")
        try:
            with page.expect_response(arrived, timeout=45000) as pending:
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
            response = pending.value
        except Exception as error:
            if type(error).__name__ != "TimeoutError":
                raise
            raise _CheckStuck(
                f"Cloudflare's browser check on {url} did not clear for the build's browser, so your page could not "
                "be read; pressing Publish again will not help. Press Retry in Command Center, and if it stops here "
                "again send this to your operator.") from None
        # One reload of the same address (Chrome restarting for Cloudflare's Critical-CH header) is not a redirect.
        before = response.request.redirected_from
        if 300 <= response.status < 400:
            raise _PublicRedirected(f"{url} redirected with HTTP status {response.status} instead of serving the page itself")
        if response.status != 200:
            raise _answered(url, response.status)
        if response.url != url or before and (before.url != url or before.redirected_from):
            raise _PublicRedirected(f"{url} redirected to another address instead of serving the page itself")
        if response.from_service_worker:
            raise _PublicNotHtml(f"{url} did not answer with its own HTML document: a service worker answered instead")
        if response.headers.get("content-type", "").split(";")[0].strip().lower() != "text/html":
            raise _PublicNotHtml(f"{url} did not answer with an HTML document")
        return response.body()


def _page_evidence(page_id):
    """The owner's real approval for this exact page. Never create or infer one here."""
    try:
        page_evidence = importlib.import_module(".page_evidence", __package__)
    except ImportError:
        raise InstallationBlocked(
            f"Publishing needs the owner's publish approval for page {page_id}; "
            "nothing in this build can supply it yet") from None
    return page_evidence


def _recipe_for(client, name, plan, bindings):
    location, page_id = native_id(client.location), native_id(bindings.get("pageId"))
    known = {"url": plan.get("url"), "pageId": page_id, "pageContentDigest": bindings.get("pageContentDigest"),
             "editorUrl": f"{client.origin}/location/{location}/page-builder/{page_id}"}
    # The recipe comes first: never ask the owner to approve a page whose controls cannot be built.
    recipe = recipe_values(name, {**known, "appOrigin": client.origin, "locationId": location,
                                  "funnelId": bindings.get("funnelId"), "stepId": bindings.get("stepId"),
                                  "evidenceRef": IN_RUN + "page"})
    return recipe, known, location


def _build_page(client, name, plan, bindings):
    recipe, known, location = _recipe_for(client, name, plan, bindings)
    approval, root = _page_evidence(known["pageId"]).binding(
        client.state_root, location, known["pageId"], known["url"], known["pageContentDigest"])
    return {**recipe, **known, "approvalRef": approval, "evidenceRoot": str(root)}


def _by_hand(client, plan, bindings):
    """No click recipe ships, so a person presses Publish. The owner's yes and Skill 6's gate still come first."""
    _load_skill6()
    location, page_id = native_id(client.location), native_id(bindings.get("pageId"))
    url, content = plan.get("url"), bindings.get("pageContentDigest")
    if not url or bindings.get("url") != url:
        raise InstallationBlocked("The page is not bound to the approved address")
    approval, root = _page_evidence(page_id).binding(client.state_root, location, page_id, url, content)
    capture = {"pageId": page_id, "url": url, "pageContentDigest": content, "approvalRef": approval,
               "evidenceRoot": str(root), "editorUrl": f"{client.origin}/location/{location}/page-builder/{page_id}"}
    _approve(client, "page-publish", plan, capture)
    return capture


def ready(client, name, plan, bindings):
    """The checks before anything can make the page public. Returns the by-hand record when no recipe ships."""
    # Pause and resume need a recorded paused notice, so they stay capture-only.
    if name == "page-publish" and _owner_tab():
        try:
            stored = client._section("pageOperations").get(name)
        except InstallationBlocked:
            stored = None
        refuse = ("Owner-tab mode refuses a stored page click recipe; publish the page by hand in the CRM, "
                  "then press Retry in Command Center.")
        if stored is not None:
            raise InstallationBlocked(refuse)
        try:
            _recipe_for(client, name, plan, bindings)
        except NoRecipe:
            return _by_hand(client, plan, bindings)
        raise InstallationBlocked(refuse)
    if name == "page-publish":
        try:
            page_record(client, name, plan, lambda: _build_page(client, name, plan, bindings),
                        lambda: _ready(client, name, plan, bindings))
        except NoRecipe:
            return _by_hand(client, plan, bindings)
    _ready(client, name, plan, bindings)
    return None


def _page_records(replies, expected):
    """The editor asks for the page record two or three times a load. Every complete reply, none of them wrong."""
    records, complete = [], record_replies(replies, expected)
    for record in complete:
        version, history = record.get("pageVersion"), record.get("versionHistory")
        if type(version) is int and version >= 1 and isinstance(history, list) and history:
            records.append(record)
    if not records:
        if complete and not any(type(record.get("pageVersion")) is int and record.get("pageVersion") >= 1
                                for record in complete):
            raise InstallationBlocked(
                "The CRM's own record of this landing page could not be read: the saved page record has no "
                "pageVersion, so nothing proves it is published; press Retry in Command Center, and if it stops "
                "here again send this to your operator.")
        raise InstallationBlocked(
            "The CRM's own record of this landing page could not be read, so nothing proves it is published; "
            "press Retry in Command Center, and if it stops here again send this to your operator.")
    return records


def _saved_draft(draft_reply, record_reply, expected):
    """The saved draft from its builder-page-data GET, checked exactly as the editor's own read."""
    data = _check_saved([], [draft_reply], [record_reply], expected)
    try:
        element = next(item for section in data["sections"] for item in section["elements"]
                       if isinstance(item, dict) and item.get("type") == "element"
                       and item.get("meta") == "custom-code")
        code = element["extra"]["customCode"]["value"]["rawCustomCode"]
        if not isinstance(code, str):
            raise ValueError
    except (KeyError, TypeError, ValueError, StopIteration):
        raise InstallationBlocked(
            "The saved page's code block could not be read from its page data, so do not press Publish; "
            "send this to your operator.") from None
    return element.get("id"), code, data


def _hand_publish(client, plan, bindings, capture):
    """Read only: the editor's page record, its saved draft and the public address must all show this page live."""
    _, ui = _load_skill6()
    from http.client import HTTPException
    from urllib.error import HTTPError, URLError
    from ghl_publish_approval import require_published
    from ghl_rest_canvas import page_type_at_pointer
    page_id, location = capture["pageId"], client.location
    click = (f'in the CRM open Sites, then Funnels, folder "{plan["folder"]}", funnel "{plan["name"]}", step '
             f'"{plan["name"]} SMS", press Edit, press Publish, then press Retry in Command Center (the build '
             "already connected your domain, so leave that as it is).")
    path = f"/funnels/page/{page_id}"
    expected = {"_id": page_id, "id": page_id, "locationId": location,
                "funnelId": bindings.get("funnelId"), "stepId": bindings.get("stepId")}
    if _owner_tab():
        from . import token_read
        backend = "https://backend.leadconnectorhq.com"
        record = token_read.get(client, f"{backend}{path}?locationId={location}")
        saved = token_read.get(client, f"{backend}/funnels/builder/page/data?pageId={page_id}")
        draft = _saved_draft(saved, record, {"pageId": page_id, "locationId": location,
                                             "funnelId": bindings.get("funnelId"),
                                             "stepId": bindings.get("stepId")})
        records = _page_records([record], expected)
    else:
        hosts = (*CRM_API_HOSTS, urlsplit(client.origin).netloc)
        seen = []

        def keep(response):
            # The editor's own GET; nothing here builds a private request.
            url = urlsplit(response.url)
            if response.request.method == "GET" and url.netloc in hosts and url.path == path:
                seen.append(response)

        scope = {"location_id": location, "location_name": client.location_name, "start_url": capture["editorUrl"]}
        with managed_page(client, plan) as page:
            page.on("response", keep)
            try:
                draft = read_draft(page, ui, scope, page_id, bindings)
            finally:
                page.remove_listener("response", keep)
            records = _page_records(seen, expected)
    if draft is None or hashlib.sha256(draft[1].encode()).hexdigest() != capture["pageContentDigest"]:
        raise InstallationBlocked(
            "The page saved in the CRM is not the approved page, so do not press Publish; send this to your operator.")
    record = records[-1] if records else {}
    if not isinstance(record, dict) or "pageVersion" not in record:
        raise InstallationBlocked(
            "Nothing proves the landing page is published: the saved page record has no pageVersion; "
            "press Retry in Command Center, and if it stops here again send this to your operator.")
    types = [page_type_at_pointer(item) for item in records]
    if any(kind not in ("published", "live") for kind in types):
        raise InstallationBlocked(f"The newest saved version of your landing page is not published yet, so {click}")
    version, page_type, owner_seen = record["pageVersion"], types[-1], {}
    try:
        try:
            _public(client, plan, draft[1], False)
        except HTTPError as error:
            raise _answered(plan["url"], error.code) from None
        except (URLError, TimeoutError, OSError, HTTPException):
            raise _unreachable(plan["url"]) from None
    except _CheckStuck:  # publishing again cannot clear the check: only the owner's own eyes can answer
        from .page_seen import seen
        url = plan["url"]
        if not seen(client.state_root, location, page_id, url, capture["pageContentDigest"], version):
            review = shlex.quote(str(Path(capture["evidenceRoot"]) / "review.json"))
            raise InstallationBlocked(
                f"Cloudflare's browser check stopped the build from reading {url}, so a person must look. Open {url} "
                'on your phone. If you see the Text Me Now button, tell your operator "I see the page", then press '
                "Retry in Command Center. Operator, only after the owner has said it: python3 -m crm.page_seen record "
                f"--review {review} --page-version {version} --stated-by NAME --approval-ref TEXT") from None
        owner_seen = {"publicRead": "owner-seen"}
    except _PublicMismatch:
        raise InstallationBlocked(
            f"{plan['url']} does not serve exactly the approved text button and code yet, so {click}") from None
    except (_PublicUnreachable, _PublicRedirected, _PublicStatus, _PublicNotHtml) as error:
        raise InstallationBlocked(f"{error}. {_PUBLIC_READ_NEXT}") from None
    except InstallationBlocked:
        raise
    except Exception:
        raise InstallationBlocked(
            f"{plan['url']} could not be read as the approved page, so nothing proves it is published; "
            "send this to your operator.") from None
    actual = {"page_id": page_id, "location_id": location, "page_version": version, "page_type": page_type,
              "url": plan["url"], "source": "GET " + path, "observed_at": datetime.now(timezone.utc).isoformat()}
    require_published(capture["approvalRef"], actual, location_id=location, page_id=page_id,
                      evidence_root=capture["evidenceRoot"])
    return {"url": plan["url"], "published": True, "pausedNotice": False,
            "pageContentDigest": capture["pageContentDigest"], "pageVersion": version, **owner_seen}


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
    hand = ready(client, name, plan, bindings)
    if hand:
        if mutate:
            raise WriteRefused("Nothing here can press Publish; publish the page in the CRM, then press Retry.")
        return _hand_publish(client, plan, bindings, hand)
    _, ui = _load_skill6()
    capture, expected, source = _validate(client, name, plan, bindings)
    _approve(client, name, plan, capture)
    from ghl_publish_approval import readback_refusals, require_published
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
            _require_saved_draft(ui, page, scope, bindings, expected)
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
        paused = name == "page-pause"
        if paused:  # the same live readback, without asking for the publish yes
            refused = readback_refusals(actual, page_id=bindings["pageId"], location_id=client.location)
            if refused:
                raise InstallationBlocked("The paused page was not read back live: " + "; ".join(refused))
        else:
            require_published(capture["approvalRef"], actual, location_id=client.location,
                              page_id=bindings["pageId"], evidence_root=capture["evidenceRoot"])
    # Outside the editor's browser lease: behind a browser check, this read takes the same lease again.
    _public(client, plan, fragment, paused)
    return {"url": actual["url"], "published": True, "pausedNotice": paused,
            "pageContentDigest": expected, "pageVersion": actual["page_version"]}
