"""Native Skill 6 funnel creation in an authenticated managed browser."""
from contextlib import contextmanager
from functools import lru_cache
from html import escape
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, unquote, urlsplit

from .domain import bind_domain, domain_capture, publication_permitted, read_domain, require_unbound_funnel
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import https, identity, resolved_text


def _skill6_root():
    configured = os.environ.get("AD_TO_TEXT_SKILL6_ROOT")
    return (Path(configured) if configured else Path(__file__).resolve().parents[2] / "06-ghl-install-pages").resolve()


def _load_skill6():
    tools = _skill6_root() / "tools"
    if not (tools / "playwright_recipes" / "page_folders.py").is_file():
        raise InstallationBlocked("The installed Skill 6 native funnel recipes are unavailable")
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    from playwright_recipes import page_folders, skill6_playwright
    return page_folders, skill6_playwright


# The saved page data as Skill 6 recorded it (references/golden/funnel-optin.page-data.json).
_PAGE_DATA = {"sections", "settings", "general", "pageStyles", "trackingCode", "fontsForPreview", "popups",
              "popupsList"}
_TRACKING = {"head", "body", "headerCode", "footerCode"}
_EDITOR_ONLY_KEYS = {"tabletStyles", "tabletWrapper", "classStr", "hideTablet"}
_SECTION_ID_KEYS = {"pageId", "funnelId", "locationId"}
# The hosts whose GETs the editor's own answers are taken from, besides the CRM's own.
CRM_API_HOSTS = ("backend.leadconnectorhq.com", "services.leadconnectorhq.com")


def _owner_tab():
    """AD_TO_TEXT_CRM_SCREEN=owner-tab in the writer settings; absent or any other value is today's mode."""
    return os.environ.get("AD_TO_TEXT_CRM_SCREEN", "").strip().lower() == "owner-tab"


def _css_rules(styles):
    """A page stylesheet without its :root variable blocks (those hold the theme's colours)."""
    return " ".join(re.sub(r":root\s*\{(?:\s*--[\w-]+\s*:[^;{}<]*;)*\s*\}", "", styles).split())


_CURRENT_PAGE = Path(__file__).resolve().parent / "templates" / "page-data-current.json"


def _own_ids_masked(data):
    """A copy of the page data with its own ids (id/_id strings in sections, popups, popupsList, in walk
    order) replaced by ID1, ID2, ... in pageStyles, popups and popupsList; longer ids are replaced first."""
    ids = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("id", "_id") and isinstance(value, str) and value and value not in ids:
                    ids.append(value)
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for key in ("sections", "popups", "popupsList"):
        walk(data.get(key))
    labels = {name: f"ID{index}" for index, name in enumerate(ids, 1)}
    ordered = sorted(labels, key=len, reverse=True)

    def mask(value):
        if isinstance(value, str):
            for name in ordered:
                value = value.replace(name, labels[name])
            return value
        if isinstance(value, list):
            return [mask(item) for item in value]
        if isinstance(value, dict):
            return {key: mask(item) for key, item in value.items()}
        return value

    return {**data, **{key: mask(value) for key, value in data.items()
                       if key in ("pageStyles", "popups", "popupsList")}}


def _check_page_styles(data):
    """Plan 4.2 Outcome A: Skill 6's full_bleed padding rule is the only page-wide Custom CSS.

    Live proof (Dec 30): the editor's Custom CSS box saves into general.general.pageStyles.
    The box read (native.py:259) accepts the text, whitespace stripped, only when it is empty
    or the rule built from this page's own section, row and column ids; the same compare applies.
    Returns the saved box text, or None when the box is missing.
    """
    general = data.get("general")
    inner = general.get("general") if isinstance(general, dict) else None
    if not isinstance(inner, dict) or "pageStyles" not in inner:
        return None
    written = inner["pageStyles"]
    if isinstance(written, str):
        try:
            section = data["sections"][0]
            elements = section["elements"]
            block = next(item for item in elements if item.get("type") not in ("row", "col"))
            cols = [item for item in elements
                    if item.get("type") == "col" and block.get("id") in (item.get("child") or ())]
            rows = [item for item in elements if item.get("type") == "row" and len(cols) == 1
                    and cols[0].get("id") in (item.get("child") or ())]
            ids = [section.get("id"), rows[0].get("id"), cols[0].get("id")] if len(cols) == len(rows) == 1 else []
            rule = ",".join(f"#{name}" for name in ids) + "{padding:0!important}"
            if (len(ids) == 3
                    and all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in ids)
                    and re.sub(r"\s", "", written) in ("", rule)):
                return written
        except (KeyError, IndexError, TypeError, AttributeError, StopIteration):
            pass
    raise InstallationBlocked("The page holds Custom CSS the build did not write")


@lru_cache(maxsize=None)
def _recorded_pages(root):
    """({path: field names}, {path: value types}, {stylesheet rules}, masked (popups, popupsList)) from
    Skill 6's two recorded pages and Skill 87's current-editor page (stored already masked)."""
    known, kinds, styles = {}, {}, {""}

    def walk(node, path):
        kinds.setdefault(path, set()).add(type(node))
        if isinstance(node, dict):
            known.setdefault(path, set()).update(node)
            for key, value in node.items():
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for value in node:
                walk(value, path + "[]")

    golden = [json.loads((root / "references" / "golden" / f"{name}.page-data.json").read_text())
              for name in ("funnel-optin", "website-page")]
    current = json.loads(_CURRENT_PAGE.read_text())
    for page in golden + [current]:
        walk(page, "")
    styles |= {_css_rules(_own_ids_masked(page)["pageStyles"]) for page in golden}
    styles.add(_css_rules(current["pageStyles"]))
    return known, kinds, styles, (current["popups"], current["popupsList"])


def _unknown_fields(node, known, kinds, path=""):
    seen = kinds.get(path, set())
    if seen & {dict, list} and type(node) not in seen:  # a block of settings replaced by something else
        yield path.lstrip(".")
    if isinstance(node, list):
        for value in node:
            yield from _unknown_fields(value, known, kinds, path + "[]")
    elif isinstance(node, dict):
        for key, value in node.items():
            if key in known.get(path, ()):
                yield from _unknown_fields(value, known, kinds, f"{path}.{key}")
            elif not (key.startswith("--") and isinstance(value, str) and "<" not in value):  # a theme colour
                yield f"{path}.{key}".lstrip(".")


def _beyond_the_code_block(data):
    """What saved page data holds besides the one code block, as names; empty when nothing."""
    if not isinstance(data, dict) or set(data) != _PAGE_DATA:
        return ["page data of an unknown shape"]
    found = set()
    tracking, sections, popups = data["trackingCode"], data["sections"], data["popups"]
    if not isinstance(tracking, dict) or set(tracking) - _TRACKING:
        found.add("tracking code of an unknown shape")
    else:
        found |= {f"tracking code ({key})" for key, value in tracking.items() if value != ""}
    try:
        box_text = _check_page_styles(data)  # the Custom CSS box is checked first, then taken out
    except InstallationBlocked:
        found.add("page styles the build did not write")
        box_text = None
    page_styles = data["pageStyles"]
    if isinstance(box_text, str) and box_text and isinstance(page_styles, str):
        page_styles = page_styles.replace(box_text, "", 1)  # its text appears once in the page stylesheet
    masked = _own_ids_masked({**data, "pageStyles": page_styles})
    known, kinds, styles, current_popups = _recorded_pages(_skill6_root())
    if not (data["popupsList"] == [] and isinstance(popups, list)
            and all(isinstance(popup, dict) and popup.get("child") == [] for popup in popups)) and not (
            json.dumps(masked["popups"], sort_keys=True) == json.dumps(current_popups[0], sort_keys=True)
            and json.dumps(masked["popupsList"], sort_keys=True) == json.dumps(current_popups[1], sort_keys=True)):
        found.add("a popup")
    try:
        # Empty rows and columns show nothing; their backgrounds are checked below.
        items = [(item["type"], item["meta"]) for section in sections for item in section["elements"]
                 if item["type"] not in ("row", "col")]
    except (KeyError, TypeError):
        items = None
    if not isinstance(sections, list) or len(sections) != 1 or items != [("element", "custom-code")]:
        found.add("sections or items other than the one code block")
    found |= {f"an unknown field ({name})" for name in _unknown_fields(data, known, kinds)
              if name.rsplit(".", 1)[-1] not in _EDITOR_ONLY_KEYS
              and name not in {"sections[]." + key for key in _SECTION_ID_KEYS}}
    if not isinstance(masked["pageStyles"], str) or _css_rules(masked["pageStyles"]) not in styles:
        found.add("page styles the build did not write")
    nodes = [data]
    while nodes:
        node = nodes.pop()
        if isinstance(node, list):
            nodes.extend(node)
        elif isinstance(node, dict):
            if node.get("customCss") not in (None, [], ""):
                found.add("item custom CSS")
            image = node.get("bgImage")
            if image is not None:
                image = image.get("value", image) if isinstance(image, dict) else None
                if not isinstance(image, dict) or any(image.get(k) for k in ("url", "svgCode", "videoUrl")):
                    found.add("a background image or video")
            nodes.extend(node.values())
    return sorted(found)


def editor_address(url):
    """The page editor loads at /location/...; the same address under /v2 never loaded in the live CRM."""
    return url.replace("/v2/location/", "/location/", 1).rstrip("/")


def record_replies(replies, expected):
    """The editor's page record replies that carry every id. Any reply for another or a deleted page refuses."""
    wrong = "The CRM's page record is for a deleted or different page, funnel or account, so it was not accepted."
    records = []
    for response in replies:
        if response.status in (404, 410):
            raise InstallationBlocked(wrong)
        record = _answer(response)
        if not isinstance(record, dict):
            continue
        if (record.get("deleted") not in (None, False)
                or any(key in record and record[key] != value for key, value in expected.items())):
            raise InstallationBlocked(wrong)
        # The live record has no "id" key; "_id" and the rest must all be there.
        if all(key in record for key in (*expected, "deleted") if key != "id"):
            records.append(record)
    return records


def _answer(response):
    """The reply's JSON, or None when it was not read straight from the CRM."""
    try:
        if response.status != 200 or response.from_service_worker or response.request.redirected_from:
            return None
        return response.json()
    except Exception:
        return None


def _refuse_extras(data):
    found = _beyond_the_code_block(data)
    if found:
        raise InstallationBlocked(f"The saved page holds more than the approved Code block: {', '.join(found)}")


def _check_saved(downloads, answers, records, expected):
    """The saved page data, as the editor's download, its builder read or both. Both must say the same."""
    copies = []
    for response in downloads:
        try:
            data = response.json() if response.status == 200 else None
        except Exception:
            data = None
        _refuse_extras(data)
        copies.append(data)
    if answers:
        if not all(expected.values()) or not record_replies(records, {**{
                key: expected[key] for key in ("locationId", "funnelId", "stepId")},
                "_id": expected["pageId"], "id": expected["pageId"]}):
            raise InstallationBlocked("The CRM's own page record was not read, so the saved page data cannot be "
                                      "matched to this page")
        built = []
        for response in answers:
            data = _answer(response)
            # Exactly the key set the live editor's answer had; anything else is an unknown shape.
            if isinstance(data, dict) and set(data) == _PAGE_DATA | set(expected) | {"traceId"}:
                if any(data[key] != value for key, value in expected.items()):
                    raise InstallationBlocked("The saved page data is for a different page, step, funnel or account")
                data = {key: data[key] for key in _PAGE_DATA}
            else:
                data = None
            _refuse_extras(data)
            built.append(data)
        if any(one != other for one in built for other in copies):
            raise InstallationBlocked("The editor's two copies of the saved page disagree")
    elif not downloads:
        raise InstallationBlocked("The editor's saved page data was not seen, so its tracking code cannot be checked")
    return built[0] if answers else copies[0]


def read_draft(page, ui, scope, page_id, bindings):
    """Read the saved draft from a fresh load of its editor (scope["start_url"]). None while it is still blank.

    (code element id, saved code, checked saved page data) only when the page holds that one element
    and no page code of its own.
    """
    loaded, answered, records = [], [], []
    hosts = (*CRM_API_HOSTS, urlsplit(scope["start_url"]).netloc)

    def keep(response):
        if response.request.method != "GET":
            return
        url = urlsplit(response.url)
        # The editor's own download of the saved page; Skill 6 recorded it as .../page/<id>/page-data-<uuid>.
        if f"/page/{page_id}/page-data-" in unquote(response.url):
            loaded.append(response)
        elif url.netloc not in hosts:
            return
        elif url.path == "/funnels/builder/page/data" and parse_qs(url.query).get("pageId") == [page_id]:
            answered.append(response)  # the live editor's read when it downloads nothing
        elif url.path == f"/funnels/page/{page_id}":
            records.append(response)

    page.on("response", keep)
    try:
        start = editor_address(scope["start_url"])  # an earlier run may have saved the /v2 form
        page.goto(start, wait_until="domcontentloaded", timeout=45000)
        ui.page_builder_ready(page)
        if editor_address(page.url) != start:
            raise InstallationBlocked("The reopened editor belongs to another native page")
        ui.assert_tenant(page, {**scope, "start_url": page.url})
        frame = ui.builder(page)
        code = frame.locator(".c-custom-code")
        if not code.count() and ui.visible(frame.get_by_role("button", name="Blank Section", exact=True)):
            return None
        if (code.count() != 1 or frame.locator(".c-section").count() != 1
                or frame.locator(".c-section.fullSection").count() != 1):
            raise InstallationBlocked("Expected one native Code block inside a full-width section")
        if frame.locator(".element:not(.c-custom-code)").count():
            raise InstallationBlocked("The page holds another item besides the approved Code block")
        # The only Custom CSS a build writes is Skill 6's full_bleed padding rule round that block.
        ids = code.evaluate("el => ['.c-section', '.c-row', '.c-column'].map(kind => el.closest(kind)?.id)")
        ui.click(frame.locator("#hl-builder-custom-css-button"))
        modal = frame.get_by_role("dialog", name="UI Modal", exact=True).filter(has_text="Custom CSS")
        editor = modal.get_by_role("textbox")
        editor.wait_for(state="visible", timeout=45000)
        written = editor.evaluate(ui.CODE_IN_EDITOR)
        if not isinstance(written, str):
            raise InstallationBlocked("The page's Custom CSS could not be read")
        if re.sub(r"\s", "", written) not in ("", ",".join(f"#{name}" for name in ids) + "{padding:0!important}"):
            raise InstallationBlocked("The page holds Custom CSS the build did not write")
        ui.click(modal.get_by_role("button", name="Cancel", exact=True))
        modal.wait_for(state="hidden")
        from playwright_recipes.pages_checkout import resolve_code_target
        element_id = native_id(code.get_attribute("id"))
        resolve_code_target(frame, element_id, "ZHC Code ats")
        ui.click(frame.get_by_role("button", name="Open Code Editor", exact=True))
        saved = frame.get_by_role("dialog", name="UI Modal", exact=True).get_by_role("textbox").input_value()
    finally:
        page.remove_listener("response", keep)
    checked = _check_saved(loaded, answered, records, {"pageId": page_id, "locationId": scope["location_id"],
                                             "funnelId": bindings.get("funnelId"), "stepId": bindings.get("stepId")})
    return element_id, saved, checked


@contextmanager
def managed_page(bridge, plan):
    # The client browser host owns authentication, headless lease and shutdown.
    try:
        with bridge.browser(plan) as page:
            yield page
    except InstallationBlocked:
        raise
    except Exception as exc:
        raise InstallationBlocked(f"Skill 6 managed browser stopped ({type(exc).__name__}); reconcile the journal") from None


def attach_domain(client, plan, bindings, state):
    """The host can expose the CTA immediately, even before pressing Publish."""
    from .publication import ready
    ready(client, "page-publish", plan, bindings)
    if _owner_tab():
        from . import owner_tab_page
        return owner_tab_page.attach_domain(client, plan, bindings, state)
    _, ui = _load_skill6()
    with managed_page(client, plan) as page:
        bind_domain(client, page, ui, plan, bindings, state)


def verify_domain(client, plan, bindings):
    """Read only. Called before arming and again before opening enrollment."""
    domain_capture(client, plan, bindings)
    if _owner_tab():
        from .domain import read_domain_api
        if not read_domain_api(client, plan, bindings):
            raise InstallationBlocked("The campaign route is no longer bound to the approved host")
        return
    _, ui = _load_skill6()
    with managed_page(client, plan) as page:
        if not read_domain(client, page, ui, plan, bindings):
            raise InstallationBlocked("The campaign route is no longer bound to the approved host")


def _verify_mobile_copy(page, fragment, keywords):
    """Check rendered text in a temporary blank tab before any CRM navigation."""
    if page.url != "about:blank":
        raise InstallationBlocked("A fresh page is required for the mobile copy check")
    # Keep the fragment on a blank page with no scripts or network.
    # A second browser context would violate the managed browser's single-context lease.
    policy = ("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; "
              "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">")
    def deny(route):
        route.abort()
    preview = page.context.new_page()
    try:
        preview.route("**/*", deny)
        preview.set_content("<!doctype html>" + policy + fragment, timeout=10000)
        if preview.url != "about:blank":
            raise InstallationBlocked("Could not inspect the approved mobile copy")
        preview.set_viewport_size({"width": 390, "height": 844})
        text = preview.evaluate("""() => {
            const heroes = document.querySelectorAll('.ats-live .ats-hero');
            if (heroes.length !== 1) return '';
            const walker = document.createTreeWalker(heroes[0], NodeFilter.SHOW_TEXT);
            const parts = [];
            while (walker.nextNode()) {
                const node = walker.currentNode, parent = node.parentElement;
                if (!parent || parent.closest('script,style,template,[hidden],[aria-hidden="true"],details:not([open])')
                    || !parent.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})) continue;
                const range = document.createRange();
                range.selectNodeContents(node);
                if ([...range.getClientRects()].some(r => r.width && r.height && r.right > 0
                    && r.left < innerWidth && r.bottom > 0)) parts.push(node.data);
            }
            return parts.join(' ');
        }""")
        visible = " ".join(text.casefold().split())
        if any(" ".join(term.casefold().split()) not in visible for term in keywords):
            raise InstallationBlocked("The approved keywords must appear in the visible mobile page copy")
    finally:
        preview.close()



def draft_page(bridge, plan, readiness, fragment, state):
    folders, ui = _load_skill6()
    journal_state = getattr(state, "state", None)
    if isinstance(journal_state, dict):
        stored_scope = journal_state.get("scope")
        if stored_scope is not None and stored_scope != identity(plan):
            raise InstallationBlocked("The Skill 6 page install journal belongs to another campaign")
    if not isinstance(fragment, str) or not fragment:
        raise InstallationBlocked("The approved page fragment is required")
    if "fragmentDigest" in plan and digest(fragment) != plan.get("fragmentDigest"):
        raise InstallationBlocked("The approved page fragment differs from the frozen plan digest")
    location = native_id(plan["locationId"])
    host = https(readiness["appOrigin"])
    if host.path not in ("", "/") or host.query:
        raise InstallationBlocked("The managed browser did not supply an app origin")
    origin = host.scheme + "://" + host.netloc
    start = f"{origin}/v2/location/{location}/funnels-websites/funnels"
    workspace = {"start_url": start, "location_id": location, "location_name": readiness["locationName"]}
    names = {"funnel": plan["name"], "step": plan["name"] + " SMS"}
    root = state.path.with_name(state.path.name + ".skill6")
    root.mkdir(mode=0o700, exist_ok=True)
    page_target = https(plan["url"])
    marker = "Text Me Now"
    if marker not in fragment:
        raise InstallationBlocked("Approved page fragment is missing the text-message CTA")
    seo = readiness.get("seo") if isinstance(readiness, dict) else None
    if (not isinstance(seo, dict)
            or seo.get("author") != plan["founder"] or seo.get("canonical") != plan["url"]
            or seo.get("canonical_host") != page_target.hostname
            or any(not resolved_text(seo.get(key)) for key in (
                "title", "description", "author", "canonical", "canonical_host",
                "page_copy"))
            or not isinstance(seo.get("keywords"), list)
            or any(not resolved_text(term) for term in seo["keywords"])
            or len({term.strip().casefold() for term in seo["keywords"]}) < 3
            or not 1 <= len(seo.get("title", "")) <= 70
            or not 1 <= len(seo.get("description", "")) <= 155):
        raise InstallationBlocked("Skill 6 SEO details must bind the approved founder, page and visible keywords")

    from playwright_recipes.native_payment_policy import validate_payment_inputs
    if validate_payment_inputs("pages.install_code", {"html": fragment}):
        raise InstallationBlocked("Unexpected payment collection in the SMS landing page")
    seo = ui.validate_job({**workspace, "publish": False,
                           "steps": [{**seo, "id": "ats-seo", "action": "seo"}]}, root)["steps"][0]

    if _owner_tab():
        # Plan 4.4: owner-tab mode adopts the hand-made step, page and Code block through
        # owner_tab_page.draft_page; the unbound-step, unbound-page and unbound-block refusals
        # in the browser flow below are left exactly as they were for its own path.
        from . import owner_tab_page
        return owner_tab_page.draft_page(bridge, plan, fragment, seo, state, location=location,
                                         origin=origin, names=names, page_target=page_target)

    with managed_page(bridge, plan) as page:
        _verify_mobile_copy(page, fragment, seo["keywords"])
        page.goto(start, wait_until="domcontentloaded", timeout=45000)
        ui.assert_tenant(page, workspace)
        folder = folders.ensure_folder(
            page, location_id=location, folder_type="funnel", name=plan["folder"],
            start_url=start, journal_path=root / "folder.json",
        )
        funnel = folders.create_in_folder(page, folder=folder, name=names["funnel"],
                                          journal_path=root / "funnel.json")
        funnel_id = native_id(funnel["id"])
        parent_route = f"{start}/{funnel_id}"
        if not re.fullmatch(re.escape(parent_route) + r"(?:/steps(?:/.*)?)?/?", funnel["url"]):
            raise InstallationBlocked("The independently reopened funnel route differs from its native identity")

        def step_read(_saved, _key):
            page.goto(funnel["url"], wait_until="domcontentloaded", timeout=45000)
            ui.assert_tenant(page, workspace)
            list_target = page.locator("#steps-tab #steps-sidebar .steps-list")
            list_target.wait_for(state="attached", timeout=45000)
            cards = list_target.locator("#step-container")
            if cards.count() == 0:
                empty = page.get_by_text("Get started by adding a new step!", exact=True)
                empty.wait_for(state="visible", timeout=45000)
                if cards.count() or empty.count() != 1:
                    raise InstallationBlocked("The blank funnel step inventory could not be reconciled")
                return None
            if "step" not in state.state["operations"]:
                raise InstallationBlocked("An unbound step is already present in this campaign funnel")
            if cards.count() != 1 or cards.get_by_text(names["step"], exact=True).count() != 1:
                raise InstallationBlocked("The campaign funnel does not contain exactly its approved step")
            ui.click(cards)
            detail = page.locator("#funnel-step-details").get_by_text(names["step"], exact=True)
            detail.wait_for(state="visible", timeout=45000)
            match = re.fullmatch(re.escape(parent_route) + r"/steps/([A-Za-z0-9_-]+)/overview/?", page.url)
            if not match or detail.count() != 1:
                raise InstallationBlocked("The funnel step could not be reopened by ID")
            return {"id": match.group(1), "stepUrl": page.url}

        def step_write(_key):
            require_unbound_funnel(bridge, plan, folder["id"], funnel_id)
            add = page.locator("#steps-tab #add-step").and_(
                page.get_by_role("button", name="Add new step or import", exact=True))
            ui.click(add)
            dialog = page.get_by_role("dialog")
            ui.fill(dialog.get_by_role("textbox", name="Name for page", exact=True), names["step"])
            ui.fill(dialog.get_by_role("textbox", name="Path", exact=True), page_target.path)
            ui.click(dialog.get_by_role("button", name="Create funnel step", exact=True))
            page.get_by_role("button", name="Create from blank", exact=True).wait_for(state="visible", timeout=45000)
            read = step_read(None, None)
            if read is None:
                raise InstallationBlocked("The step create could not be independently reconciled")
            return read["id"]

        step = state.apply("step", {"funnelId": funnel_id, "name": names["step"], "path": page_target.path},
                           step_write, step_read, ("stepUrl",))

        def editor_page():
            details = page.locator("#funnel-step-details")
            edit = details.get_by_role("button", name="Edit", exact=True)
            ui.click(edit)
            return current_page_id()

        def current_page_id():
            ui.page_builder_ready(page)
            match = re.fullmatch(re.escape(origin) + rf"/(?:v2/)?location/{location}/page-builder/([A-Za-z0-9_-]+)/?", page.url)
            if not match:
                raise InstallationBlocked("Editor identity does not match the managed workspace")
            ui.assert_tenant(page, {**workspace, "start_url": page.url})
            return match.group(1)

        def shell_read(_saved, _key):
            page.goto(step["stepUrl"], wait_until="domcontentloaded", timeout=45000)
            ui.assert_tenant(page, workspace)
            detail = page.locator("#funnel-step-details")
            detail.get_by_text(names["step"], exact=True).wait_for(state="visible", timeout=45000)
            if ui.visible(detail.get_by_role("button", name="Create from blank", exact=True)):
                return None
            if "page-shell" not in state.state["operations"]:
                raise InstallationBlocked("An existing page has no matching create intent")
            page_id = editor_page()
            return {"id": page_id, "editorUrl": page.url}

        def shell_write(_key):
            require_unbound_funnel(bridge, plan, folder["id"], funnel_id)
            ui.click(page.locator("#funnel-step-details").get_by_role("button", name="Create from blank", exact=True))
            return current_page_id()

        shell = state.apply("page-shell", {"stepId": step["id"]}, shell_write, shell_read, ("editorUrl",))
        bindings = {"funnelFolderId": folder["id"], "funnelId": funnel_id, "stepId": step["id"], "pageId": shell["id"]}
        content = hashlib.sha256(fragment.encode()).hexdigest()

        def content_read(_saved, _key):
            draft = read_draft(page, ui, {**workspace, "start_url": shell["editorUrl"]}, shell["id"], bindings)
            if draft is None:
                return None
            element_id, saved, checked = draft
            if "page-content" not in state.state["operations"]:
                raise InstallationBlocked("An unbound Code block is already on this page")
            if saved != fragment:
                raise InstallationBlocked("Saved native Code fragment differs from the approved revision")
            if not bridge.read_page_metadata(plan, bindings, seo, page=page):
                raise InstallationBlocked("Saved page metadata could not be independently reconciled")
            bridge.saved_page_data = checked
            return {"id": shell["id"], "contentDigest": content, "codeElementId": element_id}

        def content_write(_key):
            require_unbound_funnel(bridge, plan, folder["id"], funnel_id)
            ui.install_html(page, {"id": "ats", "html": fragment, "marker": marker,
                                   "html_sha256": content, "width_policy": "full"})
            ui.seo(page, seo)
            return shell["id"]

        stored = state.apply("page-content", {**bindings, "digest": digest([content, seo])},
                             content_write, content_read, ("contentDigest", "codeElementId"), known_id=shell["id"])
        if not publication_permitted(plan):
            require_unbound_funnel(bridge, plan, folder["id"], funnel_id)
        return {**bindings, "pageContentDigest": stored["contentDigest"], "codeElementId": stored["codeElementId"]}
