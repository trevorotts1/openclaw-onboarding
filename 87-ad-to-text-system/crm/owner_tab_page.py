"""Owner-tab mode: the page and domain reads that run without the product's own Chrome.

Plan row 3 (adoption read), row 9 (offline mobile copy) and row 4 (domain hooks).
A person makes the page and connects the domain in the CRM; every answer comes
from piece A's token reader and the existing JSON checkers stay unchanged.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from .domain import (_OPERATION, _inventory, domain_capture, publication_permitted,
                     require_unbound_funnel, write_intent)
from .highlevel import native_id
from .journal import InstallationBlocked, WriteRefused, digest
from .native import _check_saved, _owner_tab, _verify_mobile_copy
from .plan import https, identity

_BACKEND = "https://backend.leadconnectorhq.com"
_FRAGMENT_FILE = "approved-page-fragment.html"
_FOLDER_FILE = "owner-tab-folder-list.json"
_FOLDER_SOURCE = "owner-tab-read"
_SNAPSHOT_FILE = "owner-tab-other-sites-before.json"


def _reply(client, url):
    """One allowed token GET, refused unless it answered directly from that address."""
    from . import token_read
    reply = token_read.get(client, url)
    if (reply.status != 200 or reply.request.method != "GET" or reply.request.redirected_from
            or reply.from_service_worker or reply.url != url):
        raise InstallationBlocked("The CRM answer did not come directly from the approved native GET")
    try:
        reply.json()
    except Exception:
        raise InstallationBlocked("The CRM answer could not be read as JSON") from None
    return reply


def _folder_rows(answer):
    """The folder rows of a list answer: the measured root array or the old folders/data key."""
    if isinstance(answer, list):
        return answer
    if not isinstance(answer, dict):
        raise InstallationBlocked("The funnel folder inventory is unavailable")
    lists = [key for key in ("folders", "data") if isinstance(answer.get(key), list)]
    if len(lists) != 1:
        raise InstallationBlocked("The funnel folder inventory has an unknown shape")
    return answer[lists[0]]


def _owner_tab_folder_rows(state):
    """Plan 4.1 weaker read: the folder list answer from the owner's tab, labelled owner-tab-read.

    Private file beside the journal: {"source": "owner-tab-read", "answer": <folder list answer>}.
    """
    path = state.path.with_name(_FOLDER_FILE)
    if not path.is_file():
        raise InstallationBlocked(
            "The owner-tab-read funnel folder list file is missing beside the journal; stop")
    try:
        record = json.loads(path.read_text())
    except Exception:
        raise InstallationBlocked(
            "The owner-tab-read funnel folder list file cannot be read as JSON") from None
    if not isinstance(record, dict) or record.get("source") != _FOLDER_SOURCE:
        raise InstallationBlocked(
            'The owner-tab-read funnel folder list file is not labelled "source": "owner-tab-read"')
    return _folder_rows(record.get("answer"))


def _folder_id(client, plan, state):
    """The funnel folder id for the exact approved folder name: one row, or refuse.

    Outcome B (Dec 30 live GET): the one token GET answered 200 with a bare JSON array whose
    row fields were not measured, so the token answer is not a proven machine read. The token
    GET is still tried; on refusal or an unrecognised shape the same answer is read from the
    private owner-tab-read file beside the journal and labelled source owner-tab-read.
    """
    location = native_id(client.location)
    url = f"{_BACKEND}/funnels/funnel/folder/list?locationId={location}&type=funnel"
    try:
        answer = _reply(client, url).json()
        if not isinstance(answer, dict):
            raise InstallationBlocked("The funnel folder inventory is unavailable")
        rows = _folder_rows(answer)
        source = "token-read"
    except InstallationBlocked:
        rows = _owner_tab_folder_rows(state)
        source = _FOLDER_SOURCE
    found = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("name"), str)
                or row.get("locationId") != client.location or row.get("type") != "funnel"
                or row.get("deleted") not in (None, False)):
            raise InstallationBlocked("The funnel folder inventory holds an unrecognised row")
        identifier = native_id(row.get("id") or row.get("_id"))
        if row.get("name") == plan["folder"]:
            found.append(identifier)
    if len(found) != 1:
        raise InstallationBlocked(f'The approved folder "{plan["folder"]}" is absent or not unique')
    return found[0], source


def _read_step(client, plan, names, page_target, origin, location, state):
    """Plan 1.1 steps 1-2. None while the campaign funnel or its step is not there yet."""
    rows = _inventory(client).values()
    named = [row for row in rows if row.get("name") == plan["name"]]
    if not named:
        return None
    if len(named) != 1 or named[0].get("type") != "funnel":
        raise InstallationBlocked("The campaign funnel name is not unique or the row is not a funnel")
    funnel = named[0]
    folder_id, folder_source = _folder_id(client, plan, state)
    funnel_id = native_id(funnel.get("_id"))
    # Plan 4.4 stand-in: the exact campaign funnel, in the approved folder, not on a live host.
    require_unbound_funnel(client, plan, folder_id, funnel_id)
    answer = _reply(client, f"{_BACKEND}/funnels/funnel/fetch/{funnel_id}").json()
    data = answer.get("data") if isinstance(answer, dict) else None
    if (not isinstance(data, dict) or data.get("_id") != funnel_id
            or data.get("locationId") != location or data.get("name") != plan["name"]
            or data.get("deleted") is not False or data.get("type") != "funnel"
            or data.get("parentId", folder_id) != folder_id
            or data.get("domainId") not in (None, "")):
        raise InstallationBlocked("The funnel fetch answer does not identify the approved campaign funnel")
    steps = data.get("steps")
    if not isinstance(steps, list):
        raise InstallationBlocked("The campaign funnel step inventory is unavailable")
    if not steps:
        return None
    if len(steps) != 1:
        raise InstallationBlocked("The campaign funnel does not contain exactly its approved step")
    step = steps[0]
    if (not isinstance(step, dict) or step.get("deleted") not in (None, False)
            or not isinstance(step.get("id"), str) or step.get("name") != names["step"]
            or step.get("url") != page_target.path):
        raise InstallationBlocked("The campaign funnel step differs from the approved name or path")
    step_id = native_id(step["id"])
    pages = step.get("pages")
    if not isinstance(pages, list) or len(pages) > 1 or any(not isinstance(p, str) for p in pages):
        raise InstallationBlocked("The campaign step page inventory is ambiguous")
    page_id = native_id(pages[0]) if pages else None
    step_url = (f"{origin}/v2/location/{location}/funnels-websites/funnels/{funnel_id}"
                f"/steps/{step_id}/overview")
    return {"folderId": folder_id, "folderSource": folder_source,
            "funnelId": funnel_id, "stepId": step_id,
            "pageId": page_id, "stepUrl": step_url}


def _compare_seo(seo, *answers):
    """Plan 1.1 step 5: the saved SEO fields must equal the approved values.

    Live proof (saved page records, Dec 30): the SEO fields ride on the page record's
    ``meta`` object -- title, description, author strings; ``canonicalMeta`` a list of
    ``{"content": ...}``; ``keywords`` a comma-separated string. Builder page data
    carries none of them.
    """
    metas = []
    for answer in answers:
        holders = [answer] + ([answer.get("data")] if isinstance(answer, dict) else [])
        metas += [holder["meta"] for holder in holders
                  if isinstance(holder, dict) and isinstance(holder.get("meta"), dict)]
    if len(metas) != 1:
        raise InstallationBlocked(
            "The saved answers carry no readable SEO fields (meta), so the approved title, description, "
            "author, canonical and keywords cannot be compared; the page is not adopted")
    meta = metas[0]
    for key, approved in (("title", seo["title"]), ("description", seo["description"]),
                          ("author", seo["author"])):
        if meta.get(key) != approved:
            raise InstallationBlocked(f"The saved page SEO {key} differs from the approved value")
    canonical = meta.get("canonicalMeta")
    if (not isinstance(canonical, list)
            or any(not isinstance(row, dict) or not isinstance(row.get("content"), str) for row in canonical)
            or [row["content"] for row in canonical] != [seo["canonical"]]):
        raise InstallationBlocked("The saved page SEO canonical differs from the approved value")
    keywords = meta.get("keywords")
    if (not isinstance(keywords, str)
            or [term.strip() for term in keywords.split(",")] != [term.strip() for term in seo["keywords"]]):
        raise InstallationBlocked("The saved page SEO keywords differs from the approved value")


def _write_fragment(state, fragment):
    """Keep the approved fragment in a private file beside the journal for the paste card."""
    path = state.path.with_name(_FRAGMENT_FILE)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(fragment)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.chmod(path, 0o600)
    return str(path)


def _write_snapshot(state, before):
    """Keep the other sites on the host from before the Save for the Retry compare."""
    path = state.path.with_name(_SNAPSHOT_FILE)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(before, stream)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.chmod(path, 0o600)


def _load_snapshot(state):
    """The other-sites snapshot from the card raise, or empty when no snapshot is present."""
    path = state.path.with_name(_SNAPSHOT_FILE)
    if not path.is_file():
        return {}
    try:
        record = json.loads(path.read_text())
    except Exception:
        raise InstallationBlocked("The other-sites snapshot file cannot be read as JSON") from None
    if (not isinstance(record, dict)
            or any(not isinstance(key, str) or not isinstance(held, list)
                   or any(not isinstance(step, list) or len(step) != 4 for step in held)
                   for key, held in record.items())):
        raise InstallationBlocked("The other-sites snapshot file has an unknown shape")
    return {key: [tuple(step) for step in held] for key, held in record.items()}


def _installed_chrome():
    """The installed Chrome binary; nothing is downloaded."""
    candidates = []
    if sys.platform == "darwin":
        candidates += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                       str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    elif os.name == "nt":
        for root in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
                     os.environ.get("LOCALAPPDATA")):
            if root:
                candidates.append(os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"))
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    raise InstallationBlocked("An installed Chrome is required for the offline mobile copy check")


def mobile_copy_offline(fragment, keywords):
    """Plan 4.3: the same visible-copy check in a throwaway offline headless Chrome."""
    from playwright.sync_api import sync_playwright
    executable = _installed_chrome()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=executable, headless=True,
            args=["--disable-background-networking", "--disable-sync",
                  "--host-resolver-rules=MAP * ~NOTFOUND", "--no-first-run", "--no-default-browser-check"])
        try:
            context = browser.new_context(service_workers="block")
            context.set_offline(True)
            context.route("**/*", lambda route: route.abort())
            page = context.new_page()
            _verify_mobile_copy(page, fragment, keywords)
        finally:
            browser.close()


def draft_page(bridge, plan, fragment, seo, state, *, location, origin, names, page_target):
    """Owner-tab mode: each journal step's read is the adoption read; each write names the clicks."""
    if not _owner_tab():
        raise InstallationBlocked("Owner-tab page adoption is only for owner-tab mode")
    mobile_copy_offline(fragment, seo["keywords"])
    fragment_file = _write_fragment(state, fragment)
    adopted = {}

    def step_read(_saved, _key):
        found = _read_step(bridge, plan, names, page_target, origin, location, state)
        if found is None:
            return None
        adopted.update(found)
        return {"id": found["stepId"], "stepUrl": found["stepUrl"]}

    def step_write(_key):
        raise WriteRefused(
            f'in the CRM open Sites, then Funnels, make folder "{plan["folder"]}" and funnel '
            f'"{plan["name"]}" with one step "{names["step"]}" at path {page_target.path}, then press '
            "Retry in Command Center.")

    def shell_read(_saved, _key):
        found = _read_step(bridge, plan, names, page_target, origin, location, state)
        if found is None or found["pageId"] is None:
            return None
        adopted.update(found)
        return {"id": found["pageId"],
                "editorUrl": f"{origin}/location/{location}/page-builder/{found['pageId']}"}

    def shell_write(_key):
        raise WriteRefused(
            f'in the CRM open Sites, then Funnels, folder "{plan["folder"]}", funnel "{plan["name"]}", '
            f'step "{names["step"]}", press Edit, then Create from blank, then press Retry in Command Center.')

    def content_read(_saved, _key):
        found = _read_step(bridge, plan, names, page_target, origin, location, state)
        if found is None or found["pageId"] is None:
            return None
        adopted.update(found)
        page_id = found["pageId"]
        expected = {"pageId": page_id, "locationId": location,
                    "funnelId": found["funnelId"], "stepId": found["stepId"]}
        record_reply = _reply(bridge, f"{_BACKEND}/funnels/page/{page_id}")
        data_reply = _reply(bridge, f"{_BACKEND}/funnels/builder/page/data?pageId={page_id}")
        checked = _check_saved([], [data_reply], [record_reply], expected)
        block = next(item for section in checked["sections"] for item in section["elements"]
                     if item["type"] not in ("row", "col"))
        code = block.get("extra", {}).get("customCode", {}).get("value", {}).get("rawCustomCode")
        if not isinstance(code, str):
            raise InstallationBlocked("The saved Code block has no readable code text")
        if code != fragment:
            raise InstallationBlocked("Saved native Code fragment differs from the approved revision")
        if "fragmentDigest" in plan and digest(code) != plan.get("fragmentDigest"):
            raise InstallationBlocked("The saved Code digest differs from the frozen plan fragmentDigest")
        _compare_seo(seo, record_reply.json(), data_reply.json())
        # Plan 4.2: the editor's Custom CSS box read has no proven page-data equivalent. The
        # customCss expectation inside _check_saved passed only over page-data customCss arrays.
        raise InstallationBlocked(
            "The page is not adopted: the editor's Custom CSS box cannot be read in owner-tab mode and its "
            "page-data customCss equivalent is unproven (plan 4.2); nothing was changed")

    def content_write(_key):
        raise WriteRefused(
            f'in the CRM open Sites, then Funnels, folder "{plan["folder"]}", funnel "{plan["name"]}", '
            f'step "{names["step"]}", press Edit, add one Code block, open its Code editor, paste the exact '
            f"contents of {fragment_file} into the Code editor, save, set the SEO fields, then press Retry "
            "in Command Center. Paste that file and nothing typed by hand.")

    pre = _read_step(bridge, plan, names, page_target, origin, location, state)
    step_intent = {"funnelId": pre["funnelId"] if pre else None, "name": names["step"],
                   "path": page_target.path}
    step = state.apply("step", step_intent, step_write, step_read, ("stepUrl",))
    shell = state.apply("page-shell", {"stepId": step["id"]}, shell_write, shell_read, ("editorUrl",))
    bindings = {"funnelFolderId": adopted["folderId"], "funnelFolderSource": adopted["folderSource"],
                "funnelId": adopted["funnelId"], "stepId": step["id"], "pageId": shell["id"]}
    content = hashlib.sha256(fragment.encode()).hexdigest()
    stored = state.apply("page-content", {**bindings, "digest": digest([content, seo])},
                         content_write, content_read, ("contentDigest", "codeElementId"),
                         known_id=shell["id"])
    if not publication_permitted(plan):
        require_unbound_funnel(bridge, plan, adopted["folderId"], adopted["funnelId"])
    return {**bindings, "pageContentDigest": stored["contentDigest"],
            "codeElementId": stored["codeElementId"]}


def attach_domain(client, plan, bindings, state):
    """Owner-tab mode row 4: connect the domain by hand; the same token GETs reconcile it."""
    from .domain import read_domain_api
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
    before = _load_snapshot(state)
    capture = domain_capture(client, plan, bindings)
    intent = write_intent(capture)
    host = https(plan["url"]).hostname
    click = (f'in the CRM open Sites, then Funnels, folder "{plan["folder"]}", funnel "{plan["name"]}", '
             f'step "{plan["name"]} SMS", open Settings, under Connected domain choose "{host}" and press '
             "Save, then press Retry in Command Center.")

    def observe(_expected, _key):
        return read_domain_api(client, plan, bindings, before)

    def write(_key):
        raise WriteRefused(click)

    try:
        return state.apply(_OPERATION, intent, write, observe, ("url", "domainId"),
                           known_id=bindings["funnelId"])
    except WriteRefused:
        _write_snapshot(state, before)
        raise
