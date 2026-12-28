"""Page approval and gate evidence. Fake CRM, fake Command Center, fake render. Nothing live."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from crm import native, page_evidence
from crm.journal import InstallationBlocked, Journal, digest
from crm.native import _load_skill6
from crm.publication import _approve

_load_skill6()
import browser_manager  # noqa: E402
import ghl_builder  # noqa: E402
import ghl_publish_approval  # noqa: E402
import ghl_verify  # noqa: E402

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
                patch.object(browser_manager, "session_active", lambda: False),
                patch.object(browser_manager, "browser_session",
                             lambda slug=None: contextlib.nullcontext("fake"))):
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
        out = {"ok": self.http == 200, "http": self.http, "marker_in_rendered_dom": True, "render_errors": []}
        for key, text in (("dom", "<div>Text Me Now</div>"), ("png", "pixels"), ("console", "[]")):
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

    def review_file(self):
        self.blocked()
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
        _approve(self.client, self.plan, self.capture())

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
                       {"pageContentDigest": hashlib.sha256(b"edited").hexdigest()},
                       {"evidenceRoot": str(self.client.state_root)}):
            with self.assertRaisesRegex(InstallationBlocked, "not bound"):
                self.require({**approved, **change})
        with self.assertRaisesRegex(ghl_publish_approval.PublishApprovalError, "does not name page"):
            _approve(self.client, self.plan, {**approved, "pageId": "page2", "evidenceRef": "operator"})

    def test_yes_for_other_words_or_taken_back_writes_no_record(self):
        review_file = self.review_file()
        page_evidence.review(review_file)
        self.status = "approved"
        for change in ({"plan_hash": "sha256:" + "0" * 64}, {"revoked": True}):
            with patch.object(verifier, "_fetch", lambda *_: {**self.row, **change}):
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
        page, ui, folders = MagicMock(), MagicMock(unsafe=True), MagicMock()  # ui has assert_tenant
        page.goto.side_effect = lambda url, **_: setattr(page, "url", url)
        page.locator.return_value.locator.return_value.count.return_value = 1
        page.locator.return_value.locator.return_value.get_by_text.return_value.count.return_value = 1
        page.locator.return_value.get_by_text.return_value.count.return_value = 1
        ui.click.side_effect = lambda _: setattr(
            page, "url", editor if page.url.endswith("/overview") else funnel + "/step/overview")
        ui.visible.return_value = False
        ui.validate_job.return_value = {"steps": [seo]}
        frame = ui.builder.return_value
        frame.locator.return_value.count.return_value = 1
        frame.locator.return_value.get_attribute.return_value = "code"
        frame.get_by_role.return_value.get_by_role.return_value.input_value.return_value = saved_in_crm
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
