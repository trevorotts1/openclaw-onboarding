"""Native Skill 6 funnel creation in an authenticated managed browser."""
from contextlib import contextmanager
from html import escape
import hashlib
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from .domain import bind_domain, domain_capture, publication_permitted, read_domain, require_unbound_funnel
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import https, identity, resolved_text


def _load_skill6():
    configured = os.environ.get("AD_TO_TEXT_SKILL6_ROOT")
    root = Path(configured) if configured else Path(__file__).resolve().parents[2] / "06-ghl-install-pages"
    tools = root.resolve() / "tools"
    if not (tools / "playwright_recipes" / "page_folders.py").is_file():
        raise InstallationBlocked("The installed Skill 6 native funnel recipes are unavailable")
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    from playwright_recipes import page_folders, skill6_playwright
    return page_folders, skill6_playwright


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
    _, ui = _load_skill6()
    with managed_page(client, plan) as page:
        bind_domain(client, page, ui, plan, bindings, state)


def verify_domain(client, plan, bindings):
    """Read only. Called before arming and again before opening enrollment."""
    domain_capture(client, plan, bindings)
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
            page.goto(shell["editorUrl"], wait_until="domcontentloaded", timeout=45000)
            if current_page_id() != shell["id"]:
                raise InstallationBlocked("The reopened editor belongs to another native page")
            frame = ui.builder(page)
            code = frame.locator(".c-custom-code")
            if not code.count() and ui.visible(frame.get_by_role("button", name="Blank Section", exact=True)):
                return None
            if ("page-content" not in state.state["operations"] or code.count() != 1
                    or frame.locator(".c-section").count() != 1 or frame.locator(".c-section.fullSection").count() != 1):
                raise InstallationBlocked("Expected one native Code block inside a full-width section")
            from playwright_recipes.pages_checkout import resolve_code_target
            element_id = native_id(code.get_attribute("id"))
            resolve_code_target(frame, element_id, "ZHC Code ats")
            ui.click(frame.get_by_role("button", name="Open Code Editor", exact=True))
            modal = frame.get_by_role("dialog", name="UI Modal", exact=True)
            saved = modal.get_by_role("textbox").input_value()
            if saved != fragment:
                raise InstallationBlocked("Saved native Code fragment differs from the approved revision")
            if not bridge.read_page_metadata(plan, bindings, seo, page=page):
                raise InstallationBlocked("Saved page metadata could not be independently reconciled")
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
