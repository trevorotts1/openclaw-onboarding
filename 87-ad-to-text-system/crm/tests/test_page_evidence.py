"""Page approval and gate evidence. Fake CRM, fake Command Center, fake render. Nothing live."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from crm import page_evidence
from crm.journal import InstallationBlocked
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
        self.bindings = {"pageId": "page1", "pageContentDigest": hashlib.sha256(b"draft").hexdigest()}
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

    def blocked(self, bindings=None, plan=None):
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            page_evidence.publish_approval(self.client, plan or self.plan, bindings or self.bindings)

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
        capture = {**page_evidence.publish_approval(self.client, self.plan, self.bindings), "pageId": "page1"}
        _approve(self.client, self.plan, capture)

    def test_another_page_changed_content_or_address_is_refused(self):
        review_file = self.review_file()
        self.status = "approved"
        page_evidence.review(review_file)
        approved = page_evidence.publish_approval(self.client, self.plan, self.bindings)
        self.blocked({**self.bindings, "pageId": "page2"})
        self.blocked({**self.bindings, "pageContentDigest": hashlib.sha256(b"edited").hexdigest()})
        self.blocked(plan={**self.plan, "url": "https://example.test/other"})
        with self.assertRaisesRegex(ghl_publish_approval.PublishApprovalError, "does not name page"):
            _approve(self.client, self.plan, {**approved, "pageId": "page2"})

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


if __name__ == "__main__":
    unittest.main()
