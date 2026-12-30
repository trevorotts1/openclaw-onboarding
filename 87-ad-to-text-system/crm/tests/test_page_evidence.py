"""Page approval and gate evidence. Fake CRM, fake Command Center, fake render. Nothing live."""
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

from crm import native, page_evidence, publication
from crm.journal import InstallationBlocked, Journal, digest
from crm.native import _load_skill6
from crm.publication import _approve

_load_skill6()
import browser_manager  # noqa: E402
import ghl_builder  # noqa: E402
import ghl_publish_approval  # noqa: E402
import ghl_verify  # noqa: E402
import ghl_rest_canvas  # noqa: E402

_REAL_PHONE_VIEWPORT = page_evidence._phone_viewport
asking = page_evidence._shared("owner_approval", "owner_approval", "owner_approval.py")
verifier = page_evidence._shared("launch_approval_record", "signature_launch_contract", "approval_record.py")


class PageEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        state, store = base / "state", base / "store"
        state.mkdir()
        store.mkdir()
        self.client = SimpleNamespace(location="loc", state_root=state)
        self.plan = {"url": "https://example.test/sms", "publish": True}
        self.status, self.row, self.renders, self.http = "pending", {}, [], 200
        self.dom_text, self.extra_render_errors = "<div>Text Me Now</div>", []
        for patcher in (
                patch.dict(os.environ, {"LAUNCH_APPROVAL_STORE": str(store), "COMPANY_SLUG": "tenant",
                                        "GHL_VERIFY_NONCE_DIR": str(base / "nonces"),
                                        "OWNER_APPROVAL_STATE_DIR": str(base / "asked")}),
                patch.object(asking, "_call", self.command_center),
                patch.object(asking, "_abs_url", lambda url: url),
                patch.object(verifier, "_fetch", lambda *_: dict(self.row)),
                patch.object(verifier, "box_tenant", lambda: "tenant"),
                patch.object(ghl_builder, "render_check", self.render),
                patch.object(ghl_verify, "select_html_repair_model", lambda: {}),
                # the saved page verify reads back to check its editor shape
                patch.object(ghl_verify, "read_page_data", lambda page_id, loc: ghl_rest_canvas.new_page_blob(
                    "<p>x</p>", page_id=page_id, funnel_id="f", location_id=loc)),
                patch.object(browser_manager, "session_active", lambda: False),
                patch.object(browser_manager, "browser_session",
                             lambda slug=None: contextlib.nullcontext("fake")),
                patch.object(page_evidence, "_phone_viewport", lambda: None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def command_center(self, method, path, body=None):
        if method == "POST":
            self.asked = body
        elif "launch-approvals" in path:
            return {"active": True, "expires_at": self.row["expires_at"]}
        answer = {"request_id": "request-0001", "status": self.status, "path": "/approvals/request-0001"}
        if self.status == "approved":
            self.row = {
                "approval_id": "approval-0001", "request_id": "request-0001", "kind": "publish",
                "plan_hash": "sha256:" + self.asked["plan_sha256"], "tenant_id": "tenant",
                "client_identity_ref": "owner", "approver": "owner",
                "verification_class": "authenticated_platform_record", "revoked": False,
                "source_message_ref": "approval-request:request-0001", "expires_at": "2999-01-01T00:00:00Z",
                "scope": json.dumps({k: self.asked[k] for k in ("location_id", "action", "object_key")},
                                    separators=(",", ":"))}
            answer["approval_id"] = "approval-0001"
        return answer

    def render(self, url, marker, *, run_dir, step, timeout):
        self.renders.append(url)
        folder = Path(run_dir) / "render"
        folder.mkdir(exist_ok=True)
        out = {"ok": self.http == 200, "http": self.http, "marker_in_rendered_dom": True,
               "render_errors": list(self.extra_render_errors)}
        for key, text in (("dom", self.dom_text), ("png", "pixels"), ("console", "[]")):
            path = folder / f"{step}.{key}"
            path.write_text(text)
            out[key + "_path"] = str(path)
            out[key + "_sha256"] = hashlib.sha256(text.encode()).hexdigest()
        out["dom_bytes"] = 22
        return out

    def capture(self, page="page1", content=b"draft", url="https://example.test/sms"):
        """The record the publisher builds in-run."""
        digest = hashlib.sha256(content).hexdigest()
        ref, root = page_evidence.binding(self.client.state_root, "loc", page, url, digest)
        return {"pageId": page, "url": url, "pageContentDigest": digest, "approvalRef": ref,
                "evidenceRoot": str(root), "evidenceRef": "in-run:page"}

    def require(self, capture):
        page_evidence.require_approval(self.client, self.plan, capture)

    def blocked(self, **draft):
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            self.require(self.capture(**draft))

    def review_file(self, **draft):
        self.blocked(**draft)
        return next((self.client.state_root / "page-evidence").glob("*/review.json"))

    def test_happy_path_passes_skill6_gate(self):
        review_file = self.review_file()
        status, message = page_evidence.review(review_file)
        self.assertEqual(status, "pending")
        self.assertIn("/preview/page1", message)
        self.assertEqual((self.asked["kind"], self.asked["object_key"]), ("publish", "page1"))
        self.blocked()  # asking is not a yes
        self.status = "approved"
        self.assertEqual(page_evidence.review(review_file)[0], "approved")
        self.assertEqual(len(self.renders), 1)  # passing evidence is reused
        self.require(self.capture())
        _approve(self.client, "page-publish", self.plan, self.capture())
        self.assertIn("Publishing stops if its text has changed, or if another item, tracking code or custom CSS is "
                      "found on the page; tracking code set on the whole funnel is not checked", self.asked["summary"])

    DATA_SRC = "data:image/svg+xml;base64,QUJD"

    def _saved_code(self, html):
        self.client.saved_page_data = ghl_rest_canvas.new_page_blob(
            html, page_id="page1", funnel_id="f", location_id="loc", require_ghl_media=False)
        return html.encode()

    def test_phone_viewport_command_and_refusal(self):
        calls = []
        class Done:
            returncode = 0
            stderr = ""
        def fake_run(cmd, **kw):
            calls.append(cmd)
            return Done()
        with patch.object(ghl_builder, "browser_cmd", lambda *a: "agent-browser " + " ".join(a)), \
                patch.object(page_evidence.subprocess, "run", fake_run):
            _REAL_PHONE_VIEWPORT()
        self.assertEqual(calls[0][-4:], ["set", "viewport", "390", "844"])
        class Refused:
            returncode = 1
            stderr = "nope"
        with patch.object(ghl_builder, "browser_cmd", lambda *a: "agent-browser " + " ".join(a)), \
                patch.object(page_evidence.subprocess, "run", lambda *a, **k: Refused()):
            with self.assertRaisesRegex(InstallationBlocked, "phone viewport refused"):
                _REAL_PHONE_VIEWPORT()

    def test_data_image_in_approved_code_passes(self):
        html = f'<div>Text Me Now</div><img src="{self.DATA_SRC}">'
        content = self._saved_code(html)
        self.dom_text = html
        review_file = self.review_file(content=html.encode())
        self.assertEqual(page_evidence.review(review_file)[0], "pending")  # asked, not blocked
        self.assertEqual(self.asked["object_key"], "page1")

    def test_blank_render_still_fails(self):
        html = f'<div>Text Me Now</div><img src="{self.DATA_SRC}">'
        self._saved_code(html)
        self.dom_text = html
        self.extra_render_errors = ["screenshot_blank_render: single_color_0.99"]
        review_file = self.review_file(content=html.encode())
        with self.assertRaisesRegex(InstallationBlocked, "failed its check"):
            page_evidence.review(review_file)

    def test_data_image_not_in_approved_code_fails(self):
        html = f'<div>Text Me Now</div><img src="{self.DATA_SRC}">'
        self._saved_code(html)
        self.dom_text = '<div>Text Me Now</div><img src="data:image/svg+xml;base64,WFla">'
        review_file = self.review_file(content=html.encode())
        with self.assertRaisesRegex(InstallationBlocked, "failed its check"):
            page_evidence.review(review_file)

    def test_https_image_not_in_manifest_fails(self):
        html = f'<div>Text Me Now</div><img src="https://example.test/x.png">'
        self._saved_code(html)
        self.dom_text = html
        review_file = self.review_file(content=html.encode())
        with self.assertRaisesRegex(InstallationBlocked, "failed its check"):
            page_evidence.review(review_file)

    def test_unmanifested_check_restored_after_success_and_exception(self):
        html = f'<div>Text Me Now</div><img src="{self.DATA_SRC}">'
        content = self._saved_code(html)
        self.dom_text = html
        original = ghl_verify._unmanifested_images
        review_file = self.review_file(content=content)
        page_evidence.review(review_file)
        self.assertIs(ghl_verify._unmanifested_images, original)
        # exception inside the render: original still restored
        def boom(*a, **k):
            raise RuntimeError("render exploded")
        self.extra_render_errors = []
        with patch.object(ghl_builder, "render_check", boom):
            # fresh evidence root so the gate does not short-circuit on the pass above
            self.client.saved_page_data = ghl_rest_canvas.new_page_blob(
                html, page_id="page2", funnel_id="f", location_id="loc", require_ghl_media=False)
            self.blocked(content=content, page="page2")
            review2 = Path(self.capture(content=content, page="page2")["evidenceRoot"]) / "review.json"
            with self.assertRaises(RuntimeError):
                page_evidence.review(review2)
        self.assertIs(ghl_verify._unmanifested_images, original)

    def test_wrong_digest_approves_no_data_image(self):
        html = f'<div>Text Me Now</div><img src="{self.DATA_SRC}">'
        self._saved_code(html)
        self.dom_text = html
        review_file = self.review_file(content=b"some other code")
        with self.assertRaisesRegex(InstallationBlocked, "failed its check"):
            page_evidence.review(review_file)

    def test_another_page_changed_content_or_address_is_refused(self):
        review_file = self.review_file()
        self.status = "approved"
        page_evidence.review(review_file)
        approved = self.capture()
        self.require(approved)
        for draft in ({"page": "page2"}, {"content": b"edited"}, {"url": "https://example.test/other"}):
            self.blocked(**draft)
        # An old yes cannot be carried onto a record whose page, address or content moved.
        for change in ({"pageId": "page2"}, {"url": "https://example.test/other"},
                       {"pageContentDigest": hashlib.sha256(b"edited").hexdigest()}, {"approvalRef": "ats-page-other"},
                       {"evidenceRoot": str(self.client.state_root)}):
            with self.assertRaisesRegex(InstallationBlocked, "not bound"):
                self.require({**approved, **change})
        with self.assertRaisesRegex(InstallationBlocked, "not bound"):
            # A pause needs no yes, and is still held to this page, address and content.
            _approve(self.client, "page-pause", self.plan, {**approved, "pageId": "page2"})

    def test_yes_for_other_words_or_taken_back_writes_no_record(self):
        review_file = self.review_file()
        page_evidence.review(review_file)
        self.status = "approved"
        for change in ({"plan_hash": "sha256:" + "0" * 64}, {"revoked": True}):
            page_evidence.review(review_file)
            with patch.object(verifier, "_fetch", lambda *_: {**self.row, **change}):
                with self.assertRaises(verifier.ApprovalRefused):
                    page_evidence.review(review_file)
            self.blocked()  # the copy from the earlier yes is gone

    def test_yes_taken_back_in_command_center_removes_the_copy(self):
        review_file = self.review_file()
        for status in ("changes_requested", "expired", "revoked", "anything else"):
            # A finished request is remembered, so each case asks with a fresh memory.
            with self.subTest(status), patch.dict(os.environ, {"OWNER_APPROVAL_STATE_DIR": str(
                    self.client.state_root.parent / ("asked-" + status.split()[0]))}):
                self.status = "approved"
                page_evidence.review(review_file)
                self.require(self.capture())
                self.status = status
                try:
                    self.assertNotEqual(page_evidence.review(review_file)[0], "approved")
                except asking.ApprovalError:
                    pass  # Command Center's answer was a stop, not a status
                self.blocked()

    def test_stored_record_must_name_this_page_and_be_unexpired_and_freshly_confirmed(self):
        review_file = self.review_file()
        self.status = "approved"
        page_evidence.review(review_file)
        stored = Path(os.environ["LAUNCH_APPROVAL_STORE"]) / (self.capture()["approvalRef"] + ".json")
        good = json.loads(stored.read_text())
        ago = lambda minutes: (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        bad = [{"plan_sha256": "0" * 64}, {"expires_at": ago(1)}, {"expires_at": None}, {"expires_at": "soon"},
               {"copied_at": ago(61)}, {"copied_at": ago(-5)}, {"copied_at": None},
               {"copied_at": "2026-01-01T00:00:00"}]
        records = [{**good, **change} for change in bad]
        records += [{k: v for k, v in good.items() if k != gone} for gone in ("expires_at", "copied_at")]
        for record in records:
            stored.write_text(json.dumps(record))
            self.blocked()
        stored.write_text(json.dumps({**good, "copied_at": ago(59)}))
        self.require(self.capture())

    def test_resume_needs_a_fresh_yes_and_the_hook_does_not_hold_a_pause(self):
        review_file = self.review_file()
        self.status = "approved"
        page_evidence.review(review_file)
        capture = {**self.capture(), "evidenceRef": "operator",
                   "terminal": {"by": "role", "role": "button", "value": "Publish"}}
        page, ui = fake_editor("draft")
        self.client.browser = lambda _plan: contextlib.nullcontext(page)
        stored = Path(os.environ["LAUNCH_APPROVAL_STORE"]) / (capture["approvalRef"] + ".json")

        def clicks(name):
            scope = {"_context": NothingElseOnThePageTests.SCOPE}
            with patch.object(publication, "_validate", lambda *_: (capture, capture["pageContentDigest"], None)), \
                    patch.object(publication, "_steps", lambda *_, **__: scope), \
                    patch.object(publication, "_load_skill6", lambda: (None, ui)), \
                    patch.object(publication, "terminal") as terminal, \
                    patch("playwright_recipes.pages_checkout.resolve_code_target"):
                try:
                    publication.page_operation(self.client, name, self.plan, {"pageId": "page1"}, True)
                except InstallationBlocked:
                    terminal.assert_not_called()
                    raise
                return terminal.call_count

        self.assertEqual(clicks("page-resume"), 1)
        old = (datetime.now(timezone.utc) - timedelta(days=6)).isoformat()
        stored.write_text(json.dumps({**json.loads(stored.read_text()), "copied_at": old}))
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            clicks("page-resume")
        self.assertEqual(clicks("page-pause"), 1)

    def test_yes_for_another_location_is_refused(self):
        review_file = self.review_file()
        self.status = "approved"
        page_evidence.review(review_file)
        approved = self.capture()
        stored = Path(os.environ["LAUNCH_APPROVAL_STORE"]) / (approved["approvalRef"] + ".json")
        good = json.loads(stored.read_text())
        stored.write_text(json.dumps({**good, "location_id": "other"}))
        self.blocked()
        stored.write_text(json.dumps(good))
        self.require(approved)
        self.client.location = "other"
        with self.assertRaisesRegex(InstallationBlocked, "not bound"):
            self.require(approved)

    def test_expired_yes_writes_no_record(self):
        review_file = self.review_file()
        page_evidence.review(review_file)
        self.status = "approved"
        with patch.object(verifier, "_fetch", lambda *_: {**self.row, "expires_at": "2000-01-01T00:00:00Z"}):
            with self.assertRaises(verifier.ApprovalRefused):
                page_evidence.review(review_file)
        self.blocked()

    def test_failed_gate_is_refused_and_owner_not_asked(self):
        review_file = self.review_file()
        self.http = 500
        with self.assertRaisesRegex(InstallationBlocked, "failed its check"):
            page_evidence.review(review_file)
        self.assertFalse(hasattr(self, "asked"))
        self.http = 200  # a fixed page is checked afresh
        self.assertEqual(page_evidence.review(review_file)[0], "pending")

    def test_edited_review_file_is_refused(self):
        review_file = self.review_file()
        saved = json.loads(review_file.read_text())
        review_file.write_text(json.dumps({**saved, "url": "https://example.test/other"}))
        with self.assertRaisesRegex(InstallationBlocked, "changed or moved"):
            page_evidence.review(review_file)


def page_data(**changes):
    """The saved page data a build leaves, in the shape of Skill 6's golden capture."""
    image = {"value": {"url": "", "svgCode": "", "videoUrl": ""}}
    items = [{"type": "row", "meta": "row", "extra": {"bgImage": image}}, {"type": "col", "meta": "col"},
             {"type": "element", "meta": "custom-code", "customCss": []}]
    return {"sections": [{"metaData": {"extra": {"bgImage": image}}, "elements": items}],
            "settings": {"settings": {"background": {"bgImage": {"value": {"url": ""}}}}}, "general": {}, "pageStyles": ":root{}",
            "trackingCode": {"head": "", "body": ""}, "fontsForPreview": [],
            "popups": [{"child": [], "customCss": []}], "popupsList": [], **changes}


EDITOR_HOST = "https://backend.leadconnectorhq.com"


def builder_data(**changes):
    """The draft as the live editor read it (Dec 28): the saved page data, the page's four ids and a trace id."""
    return {**page_data(), "pageId": "page1", "stepId": "step", "funnelId": "funnel", "locationId": "loc",
            "traceId": "t", **changes}


def page_record(**changes):
    return {"_id": "page1", "locationId": "loc", "funnelId": "funnel", "stepId": "step", "deleted": False,
            "pageVersion": 1, "versionHistory": [{"pageType": "draft"}], **changes}


def reply(path, body, status=200, host=EDITOR_HOST):
    response = MagicMock(status=status, url=host + path, from_service_worker=False)
    response.request.method, response.request.redirected_from = "GET", None
    response.json.return_value = body
    return response


def builder_reply(body=None, **where):
    return reply("/funnels/builder/page/data?pageId=page1", builder_data() if body is None else body, **where)


def record_reply(**changes):
    return reply("/funnels/page/page1", page_record(**changes))


def fake_editor(saved, data=None, css="", others=0, seen=True, replies=()):
    page, ui = MagicMock(), MagicMock(unsafe=True)  # unsafe: ui has assert_tenant
    listeners = []
    page.on.side_effect = lambda _event, keep: listeners.append(keep)

    def goto(url, **_):
        page.url = url
        if seen and "/page-builder/" in url:
            response = MagicMock(status=200)
            response.request.method = "GET"
            response.url = "https://store.example.test/o/funnel%2Ff%2Fpage%2Fpage1%2Fpage-data-1?alt=media"
            response.json.return_value = page_data() if data is None else data
            for keep in listeners:
                keep(response)
        if "/page-builder/" in url:
            for response in replies:
                for keep in listeners:
                    keep(response)

    page.goto.side_effect = goto
    page.context.new_page.return_value = page
    code, extra, one = MagicMock(), MagicMock(), MagicMock()
    code.count.return_value = one.count.return_value = 1
    code.get_attribute.return_value = "code"
    code.evaluate.return_value = ["s", "r", "c"]
    extra.count.return_value = others
    frame = ui.builder.return_value
    frame.locator.side_effect = lambda selector: {".c-custom-code": code,
                                                  ".element:not(.c-custom-code)": extra}.get(selector, one)
    dialog = frame.get_by_role.return_value
    dialog.filter.return_value.get_by_role.return_value.evaluate.return_value = css
    dialog.get_by_role.return_value.input_value.return_value = saved
    ui.visible.return_value = False
    return page, ui


class MeasuredDraftReadTests(unittest.TestCase):
    """The live editor made no page-data download; it read the draft from funnels/builder/page/data."""
    SAVED = "<a>Text Me Now</a>"
    SCOPE = {"location_id": "loc", "location_name": "Business",
             "start_url": "https://app.example.test/location/loc/page-builder/page1"}

    def read(self, *replies, download=None, bindings={"funnelId": "funnel", "stepId": "step"}):
        page, ui = fake_editor(self.SAVED, data=download, seen=download is not None, replies=replies)
        with patch("playwright_recipes.pages_checkout.resolve_code_target"):
            return native.read_draft(page, ui, self.SCOPE, "page1", bindings)

    def refused(self, words, *replies, **options):
        with self.assertRaisesRegex(InstallationBlocked, words):
            self.read(*replies, **options)

    def test_the_measured_answer_is_the_saved_draft(self):
        for host in (EDITOR_HOST, "https://services.leadconnectorhq.com", "https://app.example.test"):
            with self.subTest(host):
                self.assertEqual(self.read(record_reply(), builder_reply(host=host)), ("code", self.SAVED, page_data()))

    def test_any_id_that_is_not_this_page_is_refused(self):
        for key in ("pageId", "stepId", "funnelId", "locationId"):
            with self.subTest(key):
                self.refused("different page", record_reply(), builder_reply(builder_data(**{key: "other"})))
                self.refused("different page", record_reply(), builder_reply(),
                             builder_reply(builder_data(**{key: None})))
        for changes in (dict(_id="page2"), dict(stepId="other"), dict(funnelId="other"), dict(locationId="other"),
                        dict(deleted=True)):
            with self.subTest(record=changes):
                self.refused("deleted or different page", record_reply(**changes), builder_reply())

    def test_without_the_page_record_or_the_builds_own_ids_nothing_is_matched(self):
        self.refused("page record was not read", builder_reply())
        partial = reply("/funnels/page/page1", {"_id": "page1"})
        self.refused("page record was not read", partial, builder_reply())
        self.refused("page record was not read", record_reply(), builder_reply(), bindings={"funnelId": "funnel"})

    def test_an_unknown_or_unread_answer_is_refused(self):
        missing = builder_data()
        del missing["traceId"]
        cases = {"extra key": builder_reply(builder_data(extraScripts=[])), "missing key": builder_reply(missing),
                 "not an object": builder_reply([builder_data()]), "refused": builder_reply(status=403)}
        for case, answer in cases.items():
            with self.subTest(case):
                self.refused("unknown shape", record_reply(), answer)
        self.refused("tracking code \\(head\\)", record_reply(),
                     builder_reply(builder_data(trackingCode={"head": "<script></script>"})))

    def test_another_address_is_not_the_saved_draft(self):
        cases = {"host": builder_reply(host="https://other.example.test"),
                 "page": reply("/funnels/builder/page/data?pageId=page2", builder_data()),
                 "path": reply("/funnels/builder/page/data/x?pageId=page1", builder_data())}
        for case, answer in cases.items():
            with self.subTest(case):
                self.refused("page data was not seen", record_reply(), answer)

    def test_the_download_still_works_and_both_must_agree(self):
        self.assertEqual(self.read(download=page_data()), ("code", self.SAVED, page_data()))
        self.assertEqual(self.read(record_reply(), builder_reply(), download=page_data()), ("code", self.SAVED, page_data()))
        self.refused("two copies .* disagree", record_reply(), builder_reply(),
                     download=page_data(pageStyles=":root{--a:b;}"))
        self.refused("different page", record_reply(), builder_reply(builder_data(funnelId="other")),
                     download=page_data())


class NothingElseOnThePageTests(unittest.TestCase):
    APPROVED = "<a>Text Me Now</a>"
    EDITOR = "https://app.example.test/v2/location/loc/page-builder/page1"
    SCOPE = {"location_id": "loc", "location_name": "Business", "start_url": EDITOR}
    BUILD_CSS = "#s,#r,#c {\n  padding: 0 !important\n}"

    def defects(self):
        data = page_data()
        items = data["sections"][0]["elements"]
        text = {"type": "element", "meta": "paragraph"}
        image = {"value": {"url": "https://x.example.test/a.png"}}
        styled = [*items[:2], {**items[2], "customCss": ["a{}"]}]
        return {
            "another item": dict(others=1),
            "Custom CSS the build": dict(css="body:after{content:'x'}"),
            "page data was not seen": dict(seen=False),
            "unknown shape": dict(data=page_data(extraScripts=[])),
            "tracking code \\(head\\)": dict(data=page_data(trackingCode={"head": "<script></script>"})),
            "tracking code of an unknown": dict(data=page_data(trackingCode={"other": ""})),
            "a popup": dict(data=page_data(popupsList=[{}])),
            "popup": dict(data=page_data(popups=[{"child": ["x"]}])),
            "other than the one code block": dict(data=page_data(sections=[{"elements": [*items, text]}])),
            "item custom CSS": dict(data=page_data(sections=[{"elements": styled}])),
            "background image": dict(data=page_data(sections=[{"elements": items, "bgImage": image}])),
        }

    def publish(self, name="page-publish", saved=None, **editor):
        page, ui = fake_editor(self.APPROVED if saved is None else saved, **{"css": self.BUILD_CSS, **editor})
        client = SimpleNamespace(location="loc", browser=lambda _plan: contextlib.nullcontext(page))
        capture = {"terminal": {"by": "role", "role": "button", "value": "Publish"}}
        digest = hashlib.sha256(self.APPROVED.encode()).hexdigest()
        with patch.object(publication, "ready", return_value=None), patch.object(publication, "_approve"), \
                patch.object(publication, "_validate", lambda *_: (capture, digest, None)), \
                patch.object(publication, "_steps", lambda *_, **__: {"_context": self.SCOPE}), \
                patch.object(publication, "_load_skill6", lambda: (None, ui)), \
                patch.object(publication, "terminal") as click, \
                patch("playwright_recipes.pages_checkout.resolve_code_target"):
            try:
                publication.page_operation(client, name, {}, {"pageId": "page1"}, True)
            except InstallationBlocked:
                click.assert_not_called()
                raise
            return click.call_count

    def test_publish_is_clicked_only_over_the_one_approved_block(self):
        self.assertEqual(self.publish(), 1)
        self.assertEqual(self.publish(css=""), 1)
        for reason, editor in self.defects().items():
            with self.subTest(reason), self.assertRaisesRegex(InstallationBlocked, reason):
                self.publish(**editor)
        with self.assertRaisesRegex(InstallationBlocked, "nothing was published"):
            self.publish(saved=self.APPROVED + "<p>added</p>")
        # A takedown publishes too: it re-reads the saved page like every other click.
        self.assertEqual(self.publish("page-pause"), 1)
        with self.assertRaisesRegex(InstallationBlocked, "another item"):
            self.publish("page-pause", others=1)


class SavedDraftComparedOnRetryTests(unittest.TestCase):
    """What page approval relies on: the Retry that publishes first re-reads the saved draft."""

    def retry(self, saved_in_crm):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        approved = "<a>Text Me Now</a>"
        content = hashlib.sha256(approved.encode()).hexdigest()
        start = "https://app.example.test/v2/location/loc/funnels-websites/funnels"
        funnel = start + "/funnel/steps"
        plan = {"locationId": "loc", "name": "Name", "folder": "Folder", "publish": True,
                "founder": "Founder", "url": "https://example.test/sms"}
        seo = {"author": "Founder", "canonical": plan["url"], "canonical_host": "example.test", "title": "Title",
               "description": "Words", "page_copy": "Words", "keywords": ["one", "two", "three"]}
        bindings = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step", "pageId": "page1"}
        editor = "https://app.example.test/v2/location/loc/page-builder/page1"
        done = lambda intent, **receipt: {"state": "observed", "fingerprint": digest(intent), **receipt}
        journal = Journal(Path(tmp.name) / "crm.json", {"scope": None, "operations": {
            "step": done({"funnelId": "funnel", "name": "Name SMS", "path": "/sms"}, id="step",
                         stepUrl=funnel + "/step/overview"),
            "page-shell": done({"stepId": "step"}, id="page1", editorUrl=editor),
            "page-content": done({**bindings, "digest": digest([content, seo])}, id="page1",
                                 contentDigest=content, codeElementId="code")}})
        page, ui = fake_editor(saved_in_crm)
        folders = MagicMock()
        page.locator.return_value.locator.return_value.count.return_value = 1
        page.locator.return_value.locator.return_value.get_by_text.return_value.count.return_value = 1
        page.locator.return_value.get_by_text.return_value.count.return_value = 1
        ui.click.side_effect = lambda _: setattr(
            page, "url", editor if page.url.endswith("/overview") else funnel + "/step/overview")
        ui.validate_job.return_value = {"steps": [seo]}
        folders.ensure_folder.return_value = {"id": "folder"}
        folders.create_in_folder.return_value = {"id": "funnel", "url": funnel}
        with patch.object(native, "_load_skill6", lambda: (folders, ui)), \
                patch.object(native, "_verify_mobile_copy"), \
                patch.object(native, "managed_page", lambda *_: contextlib.nullcontext(page)), \
                patch("playwright_recipes.pages_checkout.resolve_code_target"):
            return native.draft_page(MagicMock(), plan, {"appOrigin": "https://app.example.test",
                                     "locationName": "Business", "seo": seo}, approved, journal)

    def test_edit_in_the_crm_stops_the_retry_before_publication(self):
        self.assertEqual(self.retry("<a>Text Me Now</a>")["pageId"], "page1")
        with self.assertRaisesRegex(InstallationBlocked, "differs from the approved revision"):
            self.retry("<a>Text Me Now</a><p>added inside the CRM</p>")


if __name__ == "__main__":
    unittest.main()
