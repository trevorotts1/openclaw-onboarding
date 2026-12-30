"""Bind an existing connected host to one newly journaled Skill 6 funnel.

All evidence is scoped to the approved revision. Watch the app's own GETs on
a full settings reload. Never synthesize a private request, edit a domain,
take over a route, or treat an editor's canonical metadata as a route.
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, unquote, urlsplit

from .fence import require_fence
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import FOLDER, https, identity


_IDS = ("funnelFolderId", "funnelId", "stepId", "pageId")
_OPERATION = "funnel-domain"


def publication_permitted(plan):
    """A connected domain exposes the saved page at its URL at once."""
    draft_only = os.environ.get("GOHIGHLEVEL_DRAFT_ONLY", "").strip().lower() in ("1", "true", "yes", "on")
    return isinstance(plan, dict) and plan.get("publish") is True and not draft_only


def write_intent(capture):
    """Stable across refreshed evidence. Keep every mutation control pinned."""
    fields = {key: value for key, value in capture.items()
              if key not in ("observedAt", "evidenceRef", "routeChecks", "readback")}
    if isinstance(fields.get("inventory"), dict):
        fields["inventory"] = {k: v for k, v in fields["inventory"].items() if k != "evidenceRef"}
    return digest(fields)


IN_RUN = "in-run:"
ASSUMED = "assumed, not observed"


def page_record(client, name, plan, build, check):
    """Keep a stored page record. Save one from this run only when none was ever captured.

    ``build`` returns the record value. ``check`` runs the ordinary record checks
    against it; nothing is saved unless they pass.
    """
    try:
        stored = client._section("pageOperations").get(name)
    except InstallationBlocked:
        stored = None
    if stored is not None:
        return
    from . import registry
    root = os.environ.get("AD_TO_TEXT_CRM_CAPTURE_REGISTRY")
    if not root:
        raise InstallationBlocked(f"No stored {name} record and no private capture registry to save one in")
    permission = client.profile["permissionRevision"]
    path = registry._record_path(Path(root), client.scope, permission)
    revision = plan.get("commandRevision")
    old = registry._record(path, client.scope, permission, create=True)["entries"].get(
        registry._key("pageOperations", name, revision))
    if old is not None and not old["value"].get("evidenceRef", "").startswith(IN_RUN):
        raise InstallationBlocked(f"Refresh the stored {name} record; a captured record is never rebuilt")
    value = {**build(), "scope": client.scope, "observedAt": time.time()}
    value["evidenceRef"] = IN_RUN + digest([name, value.get("pageId"), value.get("url")])
    if revision is not None:
        value["commandRevision"] = revision
    if "${" in json.dumps(value):
        raise InstallationBlocked(f"The shipped {name} recipe needs a value this run does not have")
    operations = client.profile.setdefault("pageOperations", {})
    operations[name] = value
    try:
        check()
        entry = {"section": "pageOperations", "operation": name, "value": value, "approved": True,
                 **{key: value[key] for key in ("evidenceRef", "approvalRef", "observedAt")}}
        if revision is not None:
            entry["commandRevision"] = revision
        if old is not None:
            # The registry still refuses any change to the approved write controls.
            entry["replacesDigest"] = digest(old["value"])
        registry.assemble(Path(root), {"schema": registry.PATCH, "scope": client.scope,
                                       "permissionRevision": permission, "observations": [entry]})
    except BaseException:
        operations.pop(name, None)
        raise


def recipe_values(name, values):
    try:
        from .templates import recipe
    except ModuleNotFoundError:
        raise InstallationBlocked(f"No stored {name} record and no shipped recipe to build one") from None
    return recipe(name, values)


def _path(value):
    return unquote(str(value)).strip().strip("/").casefold()


# Chosen, not measured: one page load per linked site, inside the 30-minute grant.
MAX_LINKED_SITES = 20
MAX_LOOKUP_SECONDS = 300


# The only lookup fields this reader understands, the CRM's saved answer included. Anything else refuses.
_ANSWER_FIELDS = {"data", "count", "total", "traceId"}
_ROW_FIELDS = {"_id", "id", "locationId", "funnelId", "type", "typeId", "domain", "path", "deleted",
               "pathLowercase", "steps", "dateAdded", "dateUpdated", "updatedAt", "publishStatus",
               "publishStatusUpdatedAt", "publishStatusUpdatedBy", "action", "target"}
# Only the names were measured live. These value types are assumed; any other type refuses, by name.
_TIME = (str, int, float)
_VALUE_TYPES = {"steps": (list,), "action": (str,), "target": (str,), "publishStatus": (str,),
                "publishStatusUpdatedBy": (str,), "publishStatusUpdatedAt": _TIME, "dateAdded": _TIME,
                "dateUpdated": _TIME, "updatedAt": _TIME}


def _uses(row, path):
    return any(_path(row[key]) == _path(path) for key in ("path", "pathLowercase") if row.get(key) is not None)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _lowercase_agrees(row):
    lower = row.get("pathLowercase")
    return lower is None or _text(lower) and _path(lower) == _path(row.get("path"))


def _lookup_rows(site, data, location, identifier):
    """The rows of a fully recognised lookup answer. A refusal names fields, never their values."""
    found = data.get("data") if isinstance(data, dict) else None
    wrong = set()
    if not isinstance(found, list) or not all(isinstance(row, dict) for row in found):
        wrong.add("data")
    else:
        wrong |= {f"unknown {key}" for key in set(data) - _ANSWER_FIELDS}
        if data.get("traceId") is not None and not isinstance(data["traceId"], str):
            wrong.add("traceId")
        wrong |= {key for key in ("count", "total")
                  if key in data and (type(data[key]) is not int or data[key] != len(found))}
        for row in found:
            wrong |= {f"unknown {key}" for key in set(row) - _ROW_FIELDS}
            wrong |= {key for key in ("path", "type") if not _text(row.get(key))}
            wrong |= {key for key, value in (("locationId", location), ("funnelId", identifier))
                      if row.get(key) != value}
            if not _text(row.get("_id") or row.get("id")):
                wrong.add("id")
            if type(row.get("deleted")) is not bool:
                wrong.add("deleted")
            if not _lowercase_agrees(row):
                wrong.add("pathLowercase")
            wrong |= {key for key, types in _VALUE_TYPES.items()
                      if row.get(key) is not None and type(row[key]) not in types}
    if wrong:
        raise InstallationBlocked(f"{_unobservable(site)}: unrecognised or missing fields: {', '.join(sorted(wrong))}")
    # A row with an action or target on one of our paths is a clash like any other row there (see the caller).
    if any("redirect" in row["type"].lower() for row in found):
        raise InstallationBlocked(
            f"The {site.get('type')} \"{site.get('name')}\" on this domain has a route row that could be a redirect")
    return found


def _unobservable(site):
    return InstallationBlocked(
        f"The route lookup for the {site.get('type')} \"{site.get('name')}\" on this domain cannot be observed")


def _observe_routes(client, page, ui, domain_id, host, paths, linked):
    """Open every other site on the host and read the route lookup the app itself requests.

    One page load per linked site. A site whose lookup cannot be observed stops the build.
    """
    if len(linked) > MAX_LINKED_SITES:
        raise InstallationBlocked(
            f"The domain serves {len(linked)} other sites; more than {MAX_LINKED_SITES} cannot be checked in one run")
    started = time.monotonic()
    location = native_id(client.location)
    rows, steps = [], []
    identical = 0
    unrouted = 0
    for site in linked:
        if time.monotonic() - started > MAX_LOOKUP_SECONDS:
            raise InstallationBlocked(
                f"Checking the other sites on this domain took more than {MAX_LOOKUP_SECONDS} seconds")
        kind, identifier, own = site.get("type"), native_id(site.get("_id")), site.get("steps")
        if not isinstance(own, list) or not all(isinstance(step, dict) for step in own):
            raise _unobservable(site)
        view = f"{client.origin}/v2/location/{location}/funnels-websites/{kind}s/{identifier}"
        if kind == "funnel" and own:
            view += f"/steps/{native_id(own[0].get('id'))}/overview"
        elif kind == "website":
            view += "/pages"
        else:
            raise _unobservable(site)
        workspace = {"location_id": location, "location_name": client.location_name, "start_url": view}
        source = f"{_BACKEND}lookup/list?funnelId={identifier}&locationId={location}"
        try:
            data = _read(client, page, ui, workspace, {"routes": source})["routes"]
        except InstallationBlocked as error:
            if str(error) == _FILTERED:
                raise InstallationBlocked(f"{_unobservable(site)}: {_FILTERED}") from None
            raise
        except Exception:
            raise _unobservable(site) from None
        found = _lookup_rows(site, data, location, identifier)
        for row, path in ((row, path) for row in found for path in paths):
            if _uses(row, path):
                raise InstallationBlocked(
                    f"A route conflicts with the approved path: the {kind} \"{site.get('name')}\" already answers {path}")
        rows += found
        steps += own
        site_identical = sum(any(row.get("typeId") == step.get("id") and row.get("deleted") is not True
                                 and _path(row.get("path")) == _path(step.get("url")) for row in found)
                             for step in own)
        identical += site_identical
        # A linked step with no live lookup row at all answers nothing, and _conflicts has
        # already checked its own saved path against both of ours: accounted, not a mismatch.
        # Only when this same answer correctly lists at least one other step of this site:
        # an answer listing none of the site's steps is missing evidence, not proof of no route.
        for step in own if site_identical >= 1 else ():
            sid, surl = step.get("id"), step.get("url")
            if not sid or not isinstance(surl, str) or not surl.strip():
                continue
            if _path(surl) in {_path(p) for p in paths}:
                continue
            if any(row.get("deleted") is not True
                   and (row.get("typeId") == sid or _path(row.get("path")) == _path(surl)) for row in found):
                continue
            unrouted += 1
    live = [row for row in rows if row.get("deleted") is not True]
    # Anything that is not a literal path is treated as a pattern rule; their live shape is unseen.
    patterns = sum(not re.fullmatch(r"/?[A-Za-z0-9_./-]*", str(row.get("path")))
                   or "regex" in str(row.get("type")).lower()
                   or any("regex" in str(key).lower() and value for key, value in row.items()) for row in live)
    checks = {}
    for path in paths:
        matching = sum(_path(row.get("path")) == _path(path) for row in live)
        checks[path] = {
            "schema": "ats.ghl.route-observation.v1", "locationId": location,
            "providerCompanyId": client._section("target").get("providerCompanyId"),
            "domainId": domain_id, "domain": host, "path": path,
            "observedAt": datetime.now(timezone.utc).isoformat(), "evidenceRef": IN_RUN + ("token-lookups" if page is None else "native-lookups"),
            "lookupIdsDigest": digest(sorted(str(row.get("_id") or row.get("id")) for row in rows)),
            "linkedInventory": {kind: sum(site["type"] == kind for site in linked)
                                for kind in ("website", "funnel")},
            "inventorySteps": len(steps), "stepsWithIdenticalLookupPath": identical,
            "stepsWithoutLiveLookup": unrouted,
            "allLinkedObjectIdsCovered": True, "collisionObserved": matching > 0, "matchingRouteCount": matching,
            "additionalRoutesCount": sum(bool(step.get("additionalRoutes")) for step in steps),
            "domainRegexCount": patterns,
        }
    return checks


def _build_domain(client, page, ui, plan, bindings):
    """Fill the shipped recipe from this run's ids and the CRM's own answers."""
    approval = client._section("target").get("setupApprovalRef")
    if not isinstance(approval, str) or not approval.strip():
        raise InstallationBlocked("Connecting the domain needs the saved setup approval")
    url = https(plan.get("url"))
    ids = {key: native_id(bindings.get(key)) for key in _IDS}
    location = native_id(client.location)
    settings = f"{client.origin}/v2/location/{location}/funnels-websites/funnels/{ids['funnelId']}/settings"
    sources = {"domains": f"{_BACKEND}domain/?locationId={location}",
               "funnel": f"{_BACKEND}funnel/fetch/{ids['funnelId']}"}
    workspace = {"location_id": location, "location_name": client.location_name, "start_url": settings}
    answer = _read(client, page, ui, workspace, sources)["domains"]
    domains = answer.get("domains") if isinstance(answer, dict) else None
    if not isinstance(domains, list):
        raise InstallationBlocked("Connected domain inventory is unavailable")
    matches = [row for row in domains if isinstance(row, dict) and row.get("url") == url.hostname]
    if len(matches) != 1:
        raise InstallationBlocked("The approved host is not exactly one connected domain in this account")
    domain_id = native_id(matches[0].get("id"))
    rows = _inventory(client)
    target = rows.get(ids["funnelId"]) or {}
    root = target.get("url")
    if not isinstance(root, str) or not root.strip("/"):
        raise InstallationBlocked("The campaign funnel has no address of its own to check")
    linked = [row for key, row in rows.items() if key != ids["funnelId"] and row.get("domainId") == domain_id]
    values = {**ids, "appOrigin": client.origin, "locationId": location, "url": plan["url"],
              "host": url.hostname, "path": url.path, "funnelPath": root, "domainId": domain_id,
              "evidenceRef": IN_RUN + ("token-inventory" if page is None else "inventory")}
    # The recipe asserts the inventory flags. read_domain confirms a complete inventory, clear redirects and
    # no replaced domain before anything is saved; bind_domain has already required publication approval.
    value = {**recipe_values(_OPERATION, values), "approved": True, "approvalRef": approval,
             "permissionRevision": plan.get("permissionRevision"), "installationId": plan.get("installationId")}
    # Nothing can observe before the Save that it keeps a draft and no other route, so record it as assumed.
    if value.get("inventory", {}).get("draftSafe") is True:
        value["inventory"] = {**value["inventory"], "draftSafe": ASSUMED}
    if not target.get("domainId"):
        value["routeChecks"] = _observe_routes(client, page, ui, domain_id, url.hostname,
                                               ("/" + root.lstrip("/"), url.path), linked)
    return value


def domain_capture(client, plan, bindings):
    capture = client._section("pageOperations").get(_OPERATION)
    scope = identity(plan)
    url = https(plan.get("url"))
    if (not isinstance(capture, dict) or digest(capture.get("scope")) != digest(scope) or scope != client.scope
            or scope["locationId"] != client.location or plan.get("folder") != FOLDER
            or any(capture.get(key) != native_id(bindings.get(key)) for key in _IDS)
            or digest(capture.get("commandRevision")) != digest(plan.get("commandRevision"))
            or (plan.get("commandRevision") is not None and "mutation" in capture)
            or capture.get("permissionRevision") != plan.get("permissionRevision")
            or capture.get("installationId") != plan.get("installationId")
            or not plan.get("permissionRevision") or not plan.get("installationId")
            or capture.get("approved") is not True
            or any(not isinstance(capture.get(k), str) or not capture[k].strip()
                   for k in ("approvalRef", "evidenceRef"))
            or capture.get("url") != plan["url"] or bindings.get("url", plan["url"]) != plan["url"]
            or capture.get("host") != url.hostname or capture.get("path") != url.path
            or plan["url"] != f"https://{url.hostname}{url.path}"
            or not re.fullmatch(r"/[A-Za-z0-9_-]+", url.path)
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", url.hostname)):
        raise InstallationBlocked("Skill 6 needs an approved exact folder, funnel, step, page and connected domain")
    stamp = capture.get("observedAt")
    if type(stamp) not in (int, float) or not 0 <= time.time() - stamp <= 86400:
        raise InstallationBlocked("Refresh the scoped Skill 6 domain evidence")
    native_id(capture.get("domainId"))
    expected = f"{client.origin}/v2/location/{client.location}/funnels-websites/funnels/{bindings['funnelId']}/settings"
    if (capture.get("settingsUrl") != expected or not isinstance(capture.get("fields"), dict)
            or not isinstance(capture.get("inventory"), dict)):
        raise InstallationBlocked("Domain controls must target the exact funnel settings and complete route inventory")
    return capture


def _options(client, ui, capture, name):
    actions = capture.get(name)
    if not isinstance(actions, list) or not actions or any(not isinstance(item, dict) for item in actions):
        raise InstallationBlocked("Missing observed Skill 6 domain controls")
    workspace = {"location_id": client.location, "location_name": client.location_name,
                 "start_url": capture["settingsUrl"]}
    step = {"action": "options", "id": "ats-domain", "capture_source": capture["evidenceRef"], "steps": actions}
    approved = ui.validate_job({**workspace, "publish": False, "steps": [step]}, client.state_root)["steps"][0]
    edits = [a for a in approved["steps"] if not a["action"].startswith("expect_")]
    if name != "mutation":
        if edits:
            raise InstallationBlocked("The domain precondition and independent readback must be assertions only")
    else:
        _selection(edits, capture)
    return {**approved, "_context": workspace}


def _selection(edits, capture):
    # Only an observed existing-domain picker followed by its observed Save.
    # No arbitrary navigation, typed URL, add/connect, replace or confirmation.
    if len(edits) not in (2, 3):
        raise InstallationBlocked("Expected a single connected domain choice and save")
    picker, save = edits[0], edits[-1]
    last = save["target"]
    exact_save = (last.get("by") == "role" and last.get("role") == "button" and last.get("value") == "Save"
                  or last.get("by") == "css" and last.get("value") == "button#save-funnel")
    if (save["action"] != "click" or not exact_save
            or any("index" in action["target"] for action in edits)):
        raise InstallationBlocked("Domain changes must end at a unique observed settings save control")
    control = picker["target"]
    if (control.get("scope") != "#add-remove-domain"
            and not (control.get("by") == "css" and control.get("value", "").startswith("#add-remove-domain "))):
        raise InstallationBlocked("The captured picker must be inside the observed domain field")
    if len(edits) == 2:
        if picker["action"] != "select" or picker["value"] not in (capture["host"], capture["domainId"]):
            raise InstallationBlocked("Domain selection differs from the approved host")
    else:
        choice = edits[1]["target"]
        if (picker["action"] != "click" or edits[1]["action"] != "click"
                or choice.get("by") not in ("role", "text") or choice.get("value") != capture["host"]
                or choice.get("by") == "role" and choice.get("role") != "option"):
            raise InstallationBlocked("Choose the exact observed host from the connected domain picker")


def _tenant(page, ui, workspace):
    ui.assert_tenant(page, workspace)
    if page.url != workspace["start_url"]:
        raise InstallationBlocked("Native domain control left the approved funnel settings")


_FILTERED = ("the screen asked for the route lookup only with a typeId filter; a filtered answer is not the full "
             "list, so it cannot show that an address is free")


def _typed(seen, url):
    """The same lookup as ``url``, narrowed by a typeId."""
    seen, url = urlsplit(seen), urlsplit(url)
    query = parse_qs(seen.query, keep_blank_values=True)
    return (seen[:3] == url[:3] and url.path.endswith("/lookup/list") and "typeId" in query
            and parse_qs(url.query).items() <= query.items())


def _load(page, ui, workspace, sources):
    filtered = []

    def wanted(response, url):
        if response.request.method != "GET":
            return False
        if response.url != url and _typed(response.url, url):
            filtered.append(url)
        return response.url == url

    # Reopening the exact native settings discards all unsaved UI state.
    try:
        with ExitStack() as stack:
            pending = {
                key: stack.enter_context(page.expect_response(
                    lambda response, url=url: wanted(response, url), timeout=45000))
                for key, url in sources.items()
            }
            page.goto(workspace["start_url"], wait_until="domcontentloaded", timeout=45000)
            _tenant(page, ui, workspace)
    except InstallationBlocked:
        raise
    except Exception:
        if filtered:
            raise InstallationBlocked(_FILTERED) from None
        raise
    result = {}
    for name, event in pending.items():
        response = event.value
        if (response.status != 200 or response.request.redirected_from or response.from_service_worker
                or response.url != sources[name] or response.request.method != "GET"):
            raise InstallationBlocked("Domain evidence did not come directly from the approved native GET")
        result[name] = response.json()
    _tenant(page, ui, workspace)
    return result


def read_domain(client, page, ui, plan, bindings, before=None):
    capture = domain_capture(client, plan, bindings)
    readback = _options(client, ui, capture, "readback")
    workspace = readback["_context"]
    record = _load(page, ui, workspace, _sources(client, capture))
    assigned = _reconcile(client, plan, capture, record, before)
    ui.options(page, readback if assigned else _options(client, ui, capture, "before"))
    _tenant(page, ui, workspace)
    if assigned:
        _lookup(page, ui, client, capture)
        if before:
            _others_unchanged(client, before, capture["domainId"])
        return {"id": capture["funnelId"], "domainId": capture["domainId"], "url": capture["url"]}
    return None


def read_domain_api(client, plan, bindings, before=None):
    """Owner-tab mode: the same read from the approved token GETs, with no browser.

    The screen-only checks of read_domain (the stored expect_ steps replayed on the
    page, the visible tenant and the page URL) have no equivalent here. The three
    native JSON answers keep every check of _reconcile, _lookup and _clearance.
    """
    if os.environ.get("AD_TO_TEXT_CRM_SCREEN") != "owner-tab":
        raise InstallationBlocked("The token domain read is only for owner-tab mode")
    capture = domain_capture(client, plan, bindings)
    record = {name: _api_answer(client, url) for name, url in _sources(client, capture).items()}
    assigned = _reconcile(client, plan, capture, record, before)
    if assigned:
        _lookup_api(client, capture)
        if before:
            _others_unchanged(client, before, capture["domainId"])
        return {"id": capture["funnelId"], "domainId": capture["domainId"], "url": capture["url"]}
    return None


def record_domain_api(client, plan, bindings):
    """Owner-tab mode: save the domain record built from the approved token GETs, with no browser."""
    if os.environ.get("AD_TO_TEXT_CRM_SCREEN", "").strip().lower() != "owner-tab":
        raise InstallationBlocked("The token domain read is only for owner-tab mode")

    def check():
        domain_capture(client, plan, bindings)
        read_domain_api(client, plan, bindings)

    page_record(client, _OPERATION, plan, lambda: _build_domain(client, None, None, plan, bindings), check)


def _api_answer(client, url):
    """One approved token GET as the screen-shaped JSON; refusals stay InstallationBlocked."""
    from . import token_read
    reply = token_read.get(client, url)
    if (reply.status != 200 or reply.request.method != "GET" or reply.request.redirected_from
            or reply.from_service_worker or reply.url != url):
        raise InstallationBlocked("Domain evidence did not come directly from the approved native GET")
    try:
        return reply.json()
    except Exception:
        raise InstallationBlocked("The native CRM read answer could not be read as JSON") from None


def _read(client, page, ui, workspace, sources):
    """The same sources from the screen, or from the approved token GETs when page is None."""
    if page is None:
        return {name: _api_answer(client, url) for name, url in sources.items()}
    return _load(page, ui, workspace, sources)


def bind_domain(client, page, ui, plan, bindings, state):
    if not publication_permitted(plan):
        raise InstallationBlocked(
            "Binding a connected domain exposes the saved page and CTA at its approved URL; "
            "explicit publication approval is required")
    if plan.get("commandRevision") is not None or state.state.get("scope") != identity(plan):
        raise InstallationBlocked("Domain assignment requires the original campaign installation journal")
    operations = state.state["operations"]
    for name, key in (("step", "stepId"), ("page-shell", "pageId"), ("page-content", "pageId")):
        entry = operations.get(name, {})
        if entry.get("state") != "observed" or entry.get("id") != bindings[key]:
            raise InstallationBlocked("Only a newly journaled campaign page can be connected to a domain")
    def check():
        built = domain_capture(client, plan, bindings)
        for name in ("before", "readback", "mutation"):
            _options(client, ui, built, name)
        read_domain(client, page, ui, plan, bindings)

    page_record(client, _OPERATION, plan, lambda: _build_domain(client, page, ui, plan, bindings), check)
    capture = domain_capture(client, plan, bindings)
    mutation = _options(client, ui, capture, "mutation")
    intent = write_intent(capture)
    before = {}  # other sites on the host, from the last read before the Save; memory only

    def observe(_expected, _key):
        found = read_domain(client, page, ui, plan, bindings, before)
        if found and _OPERATION not in operations:
            raise InstallationBlocked("A prior domain assignment has no matching installation intent")
        return found

    def write(_key):
        require_fence()
        if observe(None, _key) is not None:
            raise InstallationBlocked("Domain assignment changed before save. Reconcile the private journal.")
        workspace = mutation["_context"]
        for action in mutation["steps"]:
            _tenant(page, ui, workspace)
            if not action["action"].startswith("expect_"):
                domain_capture(client, plan, bindings)
                require_fence()
                target = ui.option_locator(page, action["target"])
                if target.count() != 1 or not target.is_visible() or not target.is_enabled():
                    raise InstallationBlocked("Domain control is missing, ambiguous or disabled")
            ui.options(page, {**mutation, "steps": [action]})
        _tenant(page, ui, workspace)
        return bindings["funnelId"]

    return state.apply(_OPERATION, intent, write, observe, ("url", "domainId"), known_id=bindings["funnelId"])


_BACKEND = "https://backend.leadconnectorhq.com/funnels/"


def _sources(client, capture):
    location = native_id(client.location)
    funnel = native_id(capture["funnelId"])
    sources = {"domains": f"{_BACKEND}domain/?locationId={location}",
               "funnel": f"{_BACKEND}funnel/fetch/{funnel}"}
    inventory = capture["inventory"]
    if (inventory.get("domains") != sources["domains"] or capture.get("canonicalRead") != sources["funnel"]
            or inventory.get("lookup") != f"{_BACKEND}lookup/list?funnelId={funnel}&locationId={location}"
            or capture["fields"].get("routes") != ["data"] or capture["fields"].get("funnel") != ["data"]
            or inventory.get("complete") is not True or inventory.get("redirectsClear") is not True
            or inventory.get("noReplacement") is not True
            # True is an operator's observation. A record built in the run can only carry the assumption.
            or inventory.get("draftSafe") is not True and not (
                inventory.get("draftSafe") == ASSUMED and capture["evidenceRef"].startswith(IN_RUN))
            or not inventory.get("evidenceRef")):
        raise InstallationBlocked("Review the exact connected domain, redirects and safe draft assignment first")
    return sources


def _inventory(client, *, redirects=False):
    # Include both websites and funnels. A name, type or parent filter could
    # hide an occupied route in another folder.
    route, key, limit = (("/funnels/lookup/redirect/list", "data", 20) if redirects
                         else ("/funnels/funnel/list", "funnels", 100))
    seen = {}
    total = None
    while len(seen) < 10000:
        data = client.api.request("GET", route,
                                  query={"locationId": client.location, "limit": limit, "offset": len(seen)})
        count, rows = data.get("count"), data.get(key)
        if (type(count) is not int or not 0 <= count <= 10000 or total is not None and count != total
                or not isinstance(rows, list) or len(rows) > limit or (count and not rows) or len(seen) + len(rows) > count):
            raise InstallationBlocked("The location route inventory is incomplete or changed during the read")
        total = count
        for row in rows:
            if (not isinstance(row, dict) or row.get("locationId") != client.location
                    or row.get("deleted") is not False
                    or row.get("type") not in (("redirect",) if redirects else ("funnel", "website", "blog", "webinar"))
                    or native_id(row.get("_id")) in seen):
                raise InstallationBlocked("Ambiguous or out-of-scope native funnel inventory")
            seen[row["_id"]] = row
        if len(seen) == count:
            return seen
    raise InstallationBlocked("The location route inventory exceeds the approved read limit")


def require_unbound_funnel(client, plan, folder_id, funnel_id):
    """A resumed funnel can have acquired a live host since its creation."""
    row = _inventory(client).get(funnel_id)
    if (not row or row.get("type") != "funnel" or row.get("parentId") != folder_id
            or row.get("name") != plan["name"] or row.get("domainId") != ""):
        raise InstallationBlocked("Draft writes require the exact campaign funnel with no connected domain")


def _connected(client, capture, raw):
    domains = raw.get("domains") if isinstance(raw, dict) else None
    if not isinstance(domains, list) or not all(isinstance(row, dict) for row in domains):
        raise InstallationBlocked("Connected domain inventory is unavailable")
    matches = [row for row in domains if row.get("id") == capture["domainId"]
               or str(row.get("url", "")).rstrip(".").lower() == capture["host"]]
    if (len(matches) != 1 or matches[0].get("url") != capture["host"]
            or matches[0].get("id") != capture["domainId"] or matches[0].get("deleted") is not False
            or matches[0].get("locationId") != client.location
            or matches[0].get("companyId") != native_id(client._section("target").get("providerCompanyId"))):
        raise InstallationBlocked("The chosen host does not uniquely identify a connected domain in this account")


def _conflicts(row, capture):
    steps = row.get("steps")
    if not isinstance(steps, list):
        raise InstallationBlocked("Connected site inventory is missing its steps")
    # shortcut: pilot only, the owner has no screen to accept a catch-all yet; widen when one exists.
    # Another site's catch-all only; _reconcile still refuses one on our own step.
    allowed = (None, False, True) if os.environ.get("AD_TO_TEXT_PILOT_ONLY") == "1" else (None, False)
    for step in steps:
        if (not isinstance(step, dict) or step.get("routeAllRequests") not in allowed
                or step.get("additionalRoutes") not in (None, [])):
            raise InstallationBlocked("Independently resolve all aliases or catch-all routes on this host")
    for path in [row.get("url")] + [step.get("url") for step in steps]:
        if not isinstance(path, str):
            raise InstallationBlocked("A connected route cannot be safely identified")
        clean = unquote(path).strip().strip("/").casefold()
        if (clean == capture["path"][1:].casefold() or any(c in clean for c in ("*", "?", "#", "%", "\\"))
                or any(part in (".", "..") for part in clean.split("/"))):
            raise InstallationBlocked(
                "A native route conflicts with the approved path or needs independent review: "
                f"the {row.get('type') or 'redirect'} \"{row.get('name') or ''}\" at {path}")


def _held(site):
    return [tuple(step.get(key) for key in ("id", "url", "routeAllRequests", "additionalRoutes"))
            for step in site.get("steps") or []]


def _others_unchanged(client, before, domain_id):
    """Every site on the host before the Save is still there with each of its old steps. New ones are ignored."""
    rows = _inventory(client)
    for key, held in before.items():
        site = rows.get(key) or {}
        now = _held(site)
        if site.get("domainId") != domain_id or any(step not in now for step in held):
            raise InstallationBlocked("Another site on this domain changed while your page was attached; "
                                      "nothing of ours touched it. Send this to your operator.")


def _reconcile(client, plan, capture, record, before=None):
    _connected(client, capture, record.get("domains"))
    rows = _inventory(client)
    target = rows.get(capture["funnelId"])
    if not target or target.get("parentId") != capture["funnelFolderId"]:
        raise InstallationBlocked("The approved funnel is missing from the exact campaign folder")
    # The native fetch may omit parentId. Independently require that evidence
    # in the complete public inventory above and compare both step identities.
    canonical = record.get("funnel", {}).get("data")
    for row in (canonical, target):
        if (not isinstance(row, dict) or row.get("_id") != capture["funnelId"]
                or row.get("parentId", capture["funnelFolderId"]) != capture["funnelFolderId"]
                or row.get("locationId") != client.location or row.get("name") != plan["name"]
                or row.get("deleted") is not False or row.get("type") != "funnel"
                or row.get("domainId") != target.get("domainId")
                or row.get("domainId") not in (None, "", capture["domainId"])
                or not isinstance(row.get("steps"), list) or len(row["steps"]) != 1):
            raise InstallationBlocked("Native funnel identity, domain or step inventory changed")
        step = row["steps"][0]
        if (not isinstance(step, dict) or step.get("id") != capture["stepId"]
                or step.get("url") != capture["path"] or step.get("pages") != [capture["pageId"]]
                or step.get("additionalRoutes") not in (None, []) or step.get("routeAllRequests") not in (None, False)):
            raise InstallationBlocked("The exact single campaign step, page and route are required")
    # Funnel settings can bind the funnel's own root route as well as the
    # step. Neither route may displace anything on the selected domain.
    root = target.get("url")
    if (not isinstance(root, str) or not re.fullmatch(r"/?[a-zA-Z0-9_-]+", root)
            or canonical.get("url") != root or capture["fields"].get("funnelPath") != root):
        raise InstallationBlocked("Capture the native funnel's own non-root path before attaching a domain")
    root = "/" + root.lstrip("/")
    linked = [row for key, row in rows.items()
              if key != capture["funnelId"] and row.get("domainId") == capture["domainId"]]
    for row in linked:
        _conflicts(row, capture)
        _conflicts(row, {"path": root})
    if not target.get("domainId"):
        _clearance(client, capture, linked, root)
        if before is not None:
            before.clear()
            before.update({row["_id"]: _held(row) for row in linked})
    for redirect in _inventory(client, redirects=True).values():
        host = redirect.get("domain")
        if not isinstance(host, str) or not host or "*" in host:
            raise InstallationBlocked("Redirect host is missing or ambiguous")
        if host.rstrip(".").casefold() == capture["host"]:
            path = redirect.get("path")
            if not isinstance(path, str) or not re.fullmatch(r"/[a-zA-Z0-9_./-]*", path):
                raise InstallationBlocked("Review redirect patterns before connecting the host")
            _conflicts({"url": path, "steps": []}, capture)
            _conflicts({"url": path, "steps": []}, {"path": root})
    return target.get("domainId") == capture["domainId"]


def _lookup_answer(client, capture, data):
    """The JSON checks on the native route lookup answer, shared by the page and token reads."""
    funnel, step = capture["funnelId"], capture["stepId"]
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) or row.get("locationId") != client.location
                                        or row.get("funnelId") != funnel for row in rows):
        raise InstallationBlocked("The independently reopened campaign route is unavailable")
    selected = [row for row in rows if row.get("type") == "step" and row.get("typeId") == step
                or str(row.get("domain", "")).lower() == capture["host"] and _uses(row, capture["path"])]
    if (len(selected) != 1 or selected[0].get("deleted") is not False or selected[0].get("typeId") != step
            or not all(map(_lowercase_agrees, rows))
            or selected[0].get("type") != "step" or selected[0].get("action") is not None
            or selected[0].get("domain") != capture["host"] or selected[0].get("path") != capture["path"]):
        raise InstallationBlocked("Native step lookup did not return the exact selected hostname and path")


def _lookup(page, ui, client, capture):
    # The settings view does not emit the route lookup. Independently reopen
    # the approved step overview and observe its location-scoped native GET.
    funnel, step = capture["funnelId"], capture["stepId"]
    overview = capture["settingsUrl"].removesuffix("/settings") + f"/steps/{step}/overview"
    source = f"{_BACKEND}lookup/list?funnelId={funnel}&locationId={client.location}"
    if capture["inventory"].get("lookup") != source:
        raise InstallationBlocked("The native route lookup must be captured for this exact funnel")
    workspace = {"location_id": client.location, "location_name": client.location_name, "start_url": overview}
    record = _load(page, ui, workspace, {"routes": source})
    _lookup_answer(client, capture, record["routes"])


def _lookup_api(client, capture):
    """The route lookup over its token GET, with the same captured-record and JSON checks."""
    source = f"{_BACKEND}lookup/list?funnelId={capture['funnelId']}&locationId={client.location}"
    if capture["inventory"].get("lookup") != source:
        raise InstallationBlocked("The native route lookup must be captured for this exact funnel")
    _lookup_answer(client, capture, _api_answer(client, source))


def _clearance(client, capture, linked, root):
    # A live legacy alias can exist even when additionalRoutes is absent.
    # Require independent, complete lookup evidence for BOTH routes before
    # touching the picker. Refresh this evidence without changing write intent.
    checks = capture.get("routeChecks")
    paths = {root, capture["path"]}
    if not isinstance(checks, dict) or set(checks) != paths:
        raise InstallationBlocked("Reconcile funnel and step paths against all linked native lookups")
    for path in paths:
        check = checks[path]
        if not isinstance(check, dict):
            raise InstallationBlocked("Missing scoped domain route observation")
        try:
            stamp = datetime.fromisoformat(check["observedAt"].replace("Z", "+00:00"))
            if not stamp.tzinfo or not 0 <= time.time() - stamp.timestamp() <= 86400:
                raise ValueError
        except (AttributeError, KeyError, ValueError, TypeError, OverflowError, OSError):
            raise InstallationBlocked("Refresh the independent native route observation") from None
        steps = sum(len(row["steps"]) for row in linked)
        identical = check.get("stepsWithIdenticalLookupPath")
        unrouted = check.get("stepsWithoutLiveLookup", 0)
        if (type(identical) is not int or identical < 0 or type(unrouted) is not int or unrouted < 0
                or identical + unrouted != steps):
            raise InstallationBlocked("The connected site inventory or route evidence requires reconciliation")
        if (check.get("schema") != "ats.ghl.route-observation.v1" or check.get("locationId") != client.location
                or check.get("providerCompanyId") != client._section("target").get("providerCompanyId")
                or check.get("domainId") != capture["domainId"] or check.get("domain") != capture["host"]
                or check.get("path") != path or check.get("collisionObserved") is not False
                or check.get("allLinkedObjectIdsCovered") is not True or check.get("matchingRouteCount") != 0
                or check.get("domainRegexCount") != 0 or check.get("additionalRoutesCount") != 0
                or check.get("inventorySteps") != steps
                or check.get("linkedInventory") != {kind: sum(row["type"] == kind for row in linked)
                                                   for kind in ("website", "funnel")}
                or not re.fullmatch("[a-f0-9]{64}", str(check.get("lookupIdsDigest")))
                or not check.get("evidenceRef")):
            raise InstallationBlocked("The connected site inventory or route evidence requires reconciliation")
