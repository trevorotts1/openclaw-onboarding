"""Publishing the landing page by hand, then Retry: no page-publish click recipe ships.

The journal, the managed client, the owner's yes, Skill 6's gate and the saved-draft read are real. The CRM
editor, Command Center, the render and the public address are fakes. Nothing live.
"""
import contextlib
import hashlib
import os
from unittest.mock import MagicMock, patch
import unittest
from urllib.error import URLError

import crm
from crm import native, publication, page_evidence, registry
from crm.journal import InstallationBlocked, WriteRefused, open_journal
from crm.managed import ManagedClient
from crm.tests import test_page_evidence as base

SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc", "campaignId": "campaign",
         "revision": 1}
ORIGIN, URL = "https://app.example.test", "https://example.test/sms"
CODE = '<a href="sms:+1-555-010-0100">Text Me Now</a><p>Code ZX1</p>'
RECORD_URL = "https://backend.leadconnectorhq.com/funnels/page/page1?locationId=loc"
EDITOR = ORIGIN + "/location/loc/page-builder/page1"  # the address that loads; /v2 never did
CLICKS = ('in the CRM open Sites, then Funnels, folder "Folder", funnel "Name", step "Name SMS", press Edit, '
          "press Publish, then press Retry")


def record(*newest_first, pointer=0, **changes):
    """The page record in the shape Skill 6 reads back: its own pageType is empty."""
    return {"_id": "page1", "locationId": "loc", "funnelId": "funnel", "stepId": "step", "pageVersion": 2,
            "pageType": "", "deleted": False, "pageDataUrl": f"path/{pointer}",
            "versionHistory": [{"pageType": kind, "pageDownloadPath": f"path/{index}"}
                               for index, kind in enumerate(newest_first or ("live",))], **changes}


class HandPagePublishTests(unittest.TestCase):
    def setUp(self):
        self.owner = f = base.PageEvidenceTests()  # fake Command Center and render for the owner's yes
        f.setUp()
        self.addCleanup(f.doCleanups)
        folder = f.client.state_root.parent / "registry"
        folder.mkdir(mode=0o700)
        env = patch.dict(os.environ, {"AD_TO_TEXT_CRM_CAPTURE_REGISTRY": str(folder), "GOHIGHLEVEL_DRAFT_ONLY": ""})
        env.start()
        self.addCleanup(env.stop)
        client = ManagedClient.__new__(ManagedClient)  # the real observe and mutate, with no provider sign-in
        client.scope, client.location, client.location_name, client.origin = SCOPE, "loc", "Account", ORIGIN
        client.state_root = f.client.state_root
        client.profile = dict(registry.profile(folder, SCOPE, "grant", allow_empty=True)[0])
        client.browser = lambda _plan: contextlib.nullcontext(self.page)
        self.client = client
        self.plan = {**SCOPE, "url": URL, "publish": True, "permissionRevision": "grant", "folder": "Folder",
                     "name": "Name", "installationId": "install"}
        self.bindings = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step", "pageId": "page1",
                         "pageContentDigest": hashlib.sha256(CODE.encode()).hexdigest(), "url": URL}
        self.editor()
        self.served = CODE
        for patcher in (patch.object(publication, "_load_skill6", lambda: (None, self.ui)),
                        patch.object(publication, "terminal"),
                        patch("playwright_recipes.pages_checkout.resolve_code_target"),
                        patch("urllib.request.build_opener", self.public)):
            patched = patcher.start()
            self.addCleanup(patcher.stop)
            if patcher.attribute == "terminal":
                self.click = patched

    def editor(self, answer=None, *, saved=CODE, status=200, asks=True, replies=None):
        replies = replies or [(status, record() if answer is None else answer)]
        self.page, self.ui = base.fake_editor(saved)
        page, open_page = self.page, self.page.goto.side_effect

        def goto(url, **options):
            open_page(url, **options)
            for code, body in replies if asks else ():
                response = MagicMock(status=code, url=RECORD_URL, from_service_worker=False)
                response.request.method, response.request.redirected_from = "GET", None
                if isinstance(body, Exception):
                    response.json.side_effect = body
                else:
                    response.json.return_value = body
                for listener in page.on.call_args_list:
                    listener.args[1](response)

        page.goto.side_effect = goto

    def public(self, *_):
        opener = MagicMock()
        if isinstance(self.served, Exception):
            opener.open.side_effect = self.served
        answer = opener.open.return_value.__enter__.return_value
        answer.status, answer.geturl.return_value = 200, URL
        answer.headers.get_content_type.return_value = "text/html"
        answer.read.return_value = f"<html>{self.served}</html>".encode()
        return opener

    def yes(self):
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            publication.ready(self.client, "page-publish", self.plan, self.bindings)
        self.owner.status = "approved"
        review = next((self.client.state_root / "page-evidence").glob("*/review.json"))
        self.assertEqual(page_evidence.review(review)[0], "approved")

    def step(self):
        """Exactly the call install() makes."""
        with open_journal(self.client.state_root / "crm.json", SCOPE) as journal:
            try:
                return crm._operation(
                    journal, self.client, "page-publish", self.plan, self.bindings,
                    {"url": URL, "published": True, "pageContentDigest": self.bindings["pageContentDigest"]}, (),
                    expected_id="page1")
            finally:
                self.kept = journal.state["operations"].get("page-publish", {}).get("state")
                self.click.assert_not_called()

    def test_the_owner_is_asked_before_the_domain_and_the_build_then_connects_it(self):
        with patch.object(native, "bind_domain") as connect, patch.object(native, "_load_skill6",
                                                                         lambda: (None, self.ui)):
            with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
                native.attach_domain(self.client, self.plan, self.bindings, None)
            connect.assert_not_called()
            self.yes()
            native.attach_domain(self.client, self.plan, self.bindings, None)
            connect.assert_called_once()

    def test_unpublished_says_what_to_click_and_retry_accepts_the_hand_publish(self):
        self.yes()
        self.editor(record("draft"))
        with self.assertRaisesRegex(InstallationBlocked, "not published yet, so " + CLICKS):
            self.step()
        self.assertIsNone(self.kept)  # nothing was sent, so nothing waits to be reconciled
        self.editor(record("live", "draft"))
        self.assertEqual(self.step()["id"], "page1")
        self.assertEqual(self.kept, "observed")
        self.assertEqual(self.step()["id"], "page1")

    def test_a_page_that_is_not_proven_is_never_accepted(self):
        self.yes()
        unread, other = "could not be read", "deleted or different page"
        cases = {
            "newer draft over an older publish": (CLICKS, dict(answer=record("draft", "live", pointer=1)), CODE),
            "live entry the page does not point at": (CLICKS, dict(answer=record(pointer=9)), CODE),
            "another page": (other, dict(answer=record(_id="page2")), CODE),
            "another funnel": (other, dict(answer=record(funnelId="elsewhere")), CODE),
            "deleted page": (other, dict(answer=record(deleted=True)), CODE),
            "editor never read the record": (unread, dict(asks=False), CODE),
            "record refused": (unread, dict(status=403), CODE),
            "no live version number": (unread, dict(answer=record(pageVersion=None)), CODE),
            "saved draft has other words": ("do not press Publish", dict(saved=CODE + "<p>x</p>"), CODE),
            "older code still public": (CLICKS, {}, CODE.replace("ZX1", "OLD9")),
            "other line still public": (CLICKS, {}, CODE.replace("010-0100", "010-0101")),
            "block served twice": (CLICKS, {}, CODE + CODE),
            "address does not answer": (CLICKS, {}, URLError("down")),
        }
        for case, (words, editor, served) in cases.items():
            with self.subTest(case):
                self.editor(**editor)
                self.served = served
                with self.assertRaisesRegex(InstallationBlocked, words):
                    self.step()
                self.assertIsNone(self.kept)

    def test_one_complete_matching_reply_is_enough_whatever_else_the_editor_read(self):
        self.yes()
        part = {"_id": "page1", "pageVersion": 9}
        self.editor(replies=[(401, {}), (200, record()), (200, part), (200, OSError("body gone"))])
        self.assertEqual(self.step()["id"], "page1")

    def test_a_missing_partial_or_wrong_reply_is_never_read_as_published(self):
        self.yes()
        unread, other = "could not be read", "deleted or different page"
        live, draft = (200, record()), (200, record("draft"))
        def without(key):
            return (200, {name: value for name, value in record().items() if name != key})
        cases = {name: (unread, [without(name)]) for name in
                 ("_id", "locationId", "funnelId", "stepId", "deleted", "versionHistory")}
        cases.update({
            "empty history": (unread, [(200, record(versionHistory=[]))]),
            "body is not a record": (unread, [(200, [record()])]),
            "only a partial live claim": (unread, [(200, {"versionHistory": record()["versionHistory"]})]),
            "draft, then a partial live claim": (CLICKS, [draft, without("stepId")]),
            "published, then a draft": (CLICKS, [live, draft]),
            "draft, then published": (CLICKS, [draft, live]),
            "published, then another page": (other, [live, (200, record(_id="page2"))]),
            "published, then deleted": (other, [live, (200, record(deleted=True))]),
            "published, then missing": (other, [live, (404, {})]),
        })
        for case, (words, replies) in cases.items():
            with self.subTest(case):
                self.editor(replies=replies)
                with self.assertRaisesRegex(InstallationBlocked, words):
                    self.step()
                self.assertIsNone(self.kept)

    def test_every_editor_open_uses_the_address_that_loads(self):
        self.yes()
        self.assertEqual(publication.ready(self.client, "page-publish", self.plan, self.bindings)["editorUrl"], EDITOR)
        self.step()
        self.assertEqual({call.args[0] for call in self.page.goto.call_args_list}, {EDITOR})
        stored = EDITOR.replace("/location/", "/v2/location/")  # saved by an earlier build or by the CRM's own tab
        self.editor()
        native.read_draft(self.page, self.ui, {"location_id": "loc", "location_name": "Account",
                                               "start_url": stored}, "page1")
        self.assertEqual(self.page.goto.call_args.args[0], EDITOR)
        self.ui.validate_job.return_value = {"steps": [{}]}
        capture = {"editorUrl": stored, "evidenceRef": "e", "readback": [{"action": "expect_text"}]}
        self.assertEqual(publication._steps(self.client, self.ui, capture, "readback")["_context"]["start_url"],
                         EDITOR)

    def test_it_never_clicks_and_still_needs_the_owner(self):
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            self.step()  # a page already live is not accepted without the yes
        self.yes()
        with self.assertRaises(WriteRefused):
            self.client.mutate("page-publish", self.plan, self.bindings, "key")
        self.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
