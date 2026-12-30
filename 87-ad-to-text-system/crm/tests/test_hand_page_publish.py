"""Publishing the landing page by hand, then Retry: no page-publish click recipe ships.

The journal, the managed client, the owner's yes, Skill 6's gate and the saved-draft read are real. The CRM
editor, Command Center, the render and the public address are fakes. Nothing live.
"""
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
import shutil
from unittest.mock import MagicMock, patch
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

import crm
import worker
from crm import native, publication, page_evidence, page_seen, registry, token_read
from crm.journal import InstallationBlocked, WriteRefused, open_journal
from crm.managed import ManagedClient
from crm.tests import test_page_evidence as base

SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc", "campaignId": "campaign",
         "revision": 1}
ORIGIN, URL = "https://app.example.test", "https://example.test/sms"
CODE = '<a href="sms:+1-555-010-0100">Text Me Now</a><p>Code ZX1</p>'
RECORD_URL = "https://backend.leadconnectorhq.com/funnels/page/page1?locationId=loc"
EDITOR = ORIGIN + "/location/loc/page-builder/page1"  # the address that loads; /v2 never did
STUCK = (f"Cloudflare's browser check stopped the build from reading {URL}, so a person must look. Open {URL} on "
         'your phone. If you see the Text Me Now button, tell your operator "I see the page", then press Retry in '
         "Command Center.")
CLICKS = ('in the CRM open Sites, then Funnels, folder "Folder", funnel "Name", step "Name SMS", press Edit, '
          "press Publish, then press Retry")
NEXT = ("The CRM shows the page as published, so do not press Publish again; wait two minutes, press Retry in "
        "Command Center, and if it stops here again send this to your operator.")
OLD_CLICKS = "press Publish, then press Retry"
TOKEN_RECORD = "https://backend.leadconnectorhq.com/funnels/page/page1?locationId=loc"
TOKEN_DRAFT = "https://backend.leadconnectorhq.com/funnels/builder/page/data?pageId=page1"


def refused(code=403, mark="challenge"):
    """What the plain fetch gets from Cloudflare; "challenge" is its own mark for the "Just a moment" check."""
    return HTTPError(URL, code, "refused", {"cf-mitigated": mark} if mark else {}, None)


def answer(body=CODE, *, status=200, url=URL, kind="text/html; charset=utf-8", mark=None, redirected=None,
           worker=False, navigation=True, to=None):
    """One thing the managed browser receives at the public address."""
    response = MagicMock(status=status, url=url, from_service_worker=worker)
    response.request.is_navigation_request.return_value = navigation
    response.request.redirected_from = redirected
    response.headers = {"content-type": kind, **({"cf-mitigated": mark} if mark else {}),
                        **({"location": to} if to else {})}
    response.body.return_value = f"<html>{body}</html>".encode()
    return response


CHECK = dict(status=403, mark="challenge")


def came_from(url=URL, earlier=None):
    """Playwright's redirected_from: the request a navigation was redirected from."""
    return MagicMock(url=url, redirected_from=earlier)


def record(*newest_first, pointer=0, **changes):
    """The page record in the shape Skill 6 reads back: its own pageType is empty."""
    return {"_id": "page1", "locationId": "loc", "funnelId": "funnel", "stepId": "step", "pageVersion": 2,
            "pageType": "", "deleted": False, "pageDataUrl": f"path/{pointer}",
            "versionHistory": [{"pageType": kind, "pageDownloadPath": f"path/{index}"}
                               for index, kind in enumerate(newest_first or ("live",))], **changes}


def saved_page(code=CODE, **changes):
    """The saved draft as the builder page-data GET returns it, one Code block carrying the fragment."""
    data = base.page_data()
    element = next(item for item in data["sections"][0]["elements"] if item.get("meta") == "custom-code")
    element.update(id="code1", extra={"customCode": {"value": {"rawCustomCode": code}}})
    return {**data, "pageId": "page1", "stepId": "step", "funnelId": "funnel", "locationId": "loc",
            "traceId": "t", **changes}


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

    def browser_receives(self, *responses):
        """Playwright's expect_response over the fake editor page: the first response the predicate takes."""
        page, open_editor, waiting = self.page, self.page.goto.side_effect, []
        self.visits = 0

        def goto(url, **options):
            if url != URL:
                return open_editor(url, **options)
            self.visits += 1
            page.url = url
            for response in responses:
                response.frame = page.main_frame
                for match, got in waiting:
                    if not got and match(response):
                        got.append(response)

        @contextlib.contextmanager
        def expect_response(match, **_):
            pending, got = MagicMock(), []
            waiting.append((match, got))
            yield pending
            if not got:
                raise TimeoutError("no matching response")
            pending.value = got[0]

        page.goto.side_effect, page.expect_response = goto, expect_response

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
        }
        for case, (words, editor, served) in cases.items():
            with self.subTest(case):
                self.editor(**editor)
                self.served = served
                with self.assertRaisesRegex(InstallationBlocked, words):
                    self.step()
                self.assertIsNone(self.kept)
        with self.subTest("address does not answer"):
            self.editor()
            self.served = URLError("down")
            self.refuses_with_next(f"{URL} could not be reached: the connection timed out or failed")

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

    def test_a_browser_check_is_passed_by_reading_the_page_in_the_managed_browser(self):
        self.yes()
        self.served = refused()
        self.browser_receives(answer("", **CHECK), answer())
        self.assertEqual(self.step()["id"], "page1")
        self.assertEqual((self.kept, self.visits), ("observed", 1))

    def test_the_browsers_own_reload_of_the_same_address_is_not_a_redirect(self):
        self.yes()
        self.served = refused()
        # Cloudflare's Critical-CH header makes Chrome restart the first visit as a 307 to the same address.
        reload = answer("", status=307, to=URL)
        cases = {"then the check, then the page": [reload, answer(**CHECK, redirected=came_from()), answer()],
                 "then the page, no check": [reload, answer(redirected=came_from())]}
        for case, responses in cases.items():
            with self.subTest(case):
                self.editor()
                self.served = refused()
                self.browser_receives(*responses)
                self.assertEqual(self.step()["id"], "page1")

    def test_behind_a_browser_check_the_same_rule_refuses(self):
        self.yes()
        cases = {
            "older code": [answer(CODE.replace("ZX1", "OLD9"))],
            "redirect elsewhere": [answer("", status=307, to=URL + "/other"), answer()],
            "reloaded twice": [answer(redirected=came_from(earlier=came_from()))],
            "other line": [answer(CODE.replace("010-0100", "010-0101"))],
            "block served twice": [answer(CODE + CODE)],
            "redirect": [answer("", status=301)],
            "arrived by redirect": [answer(redirected=came_from(URL + "/other"))],
            "another address": [answer(url=URL + "/other")],
            "missing": [answer(status=404)],
            "service worker": [answer(worker=True)],
            "not a document": [answer(kind="application/json")],
        }
        stuck = {"only the check page, even holding the block": [],
                 "only a script file holds the block": [answer(navigation=False)]}
        reasons = {
            "redirect elsewhere": f"{URL} redirected with HTTP status 307 instead of serving the page itself",
            "reloaded twice": f"{URL} redirected to another address instead of serving the page itself",
            "redirect": f"{URL} redirected with HTTP status 301 instead of serving the page itself",
            "arrived by redirect": f"{URL} redirected to another address instead of serving the page itself",
            "another address": f"{URL} redirected to another address instead of serving the page itself",
            "missing": f"{URL} answered with HTTP status 404 instead of 200",
            "service worker": f"{URL} did not answer with its own HTML document: a service worker answered instead",
            "not a document": f"{URL} did not answer with an HTML document",
        }
        for case, after in {**cases, **stuck}.items():
            with self.subTest(case):
                self.editor()
                self.served = refused()
                self.browser_receives(answer(**CHECK), *after)
                if case in reasons:
                    self.refuses_with_next(reasons[case])
                else:
                    with self.assertRaisesRegex(InstallationBlocked, STUCK if case in stuck else CLICKS):
                        self.step()
                self.assertEqual(self.visits, 1)
                self.assertIsNone(self.kept)

    def test_no_other_refusal_opens_the_browser(self):
        self.yes()
        for case, (served, reason) in {
                "blocked, not a check": (refused(mark=None), f"{URL} answered with HTTP status 403 instead of 200"),
                "missing": (refused(404), f"{URL} answered with HTTP status 404 instead of 200"),
                "check mark on another status": (refused(503), f"{URL} answered with HTTP status 503 instead of 200")
                }.items():
            with self.subTest(case):
                self.editor()
                self.served = served
                self.browser_receives(answer())
                self.refuses_with_next(reason)
                self.assertEqual(self.visits, 0)

    def test_a_recipe_readback_frees_the_browser_before_the_public_read(self):
        digest, held, page = hashlib.sha256(CODE.encode()).hexdigest(), [], MagicMock()

        @contextlib.contextmanager
        def lease(_plan):
            if held:
                raise InstallationBlocked("Managed browser already leased")
            held.append(True)
            try:
                yield page
            finally:
                held.clear()

        self.client.browser = lease
        live = {"page_id": "page1", "location_id": "loc", "page_version": 2, "page_type": "live", "url": URL,
                "fragment": CODE}
        read = MagicMock(status=200, url=RECORD_URL, from_service_worker=False)
        read.request.redirected_from, read.json.return_value = None, live
        public = answer()
        public.frame = page.main_frame
        page.goto.side_effect = lambda url, **_: setattr(page, "url", url)
        page.expect_response.side_effect = [contextlib.nullcontext(MagicMock(value=read)),
                                            contextlib.nullcontext(MagicMock(value=public))]
        capture = {"fields": {key: [key] for key in live}, "approvalRef": "a", "evidenceRoot": "e"}
        steps = {"_context": {"start_url": EDITOR}}
        self.served = refused()
        with patch.object(publication, "ready", lambda *_: None), \
                patch.object(publication, "_validate", lambda *_: (capture, digest, urlsplit(RECORD_URL))), \
                patch.object(publication, "_approve"), \
                patch.object(publication, "_steps", lambda *_, **__: steps), \
                patch("ghl_publish_approval.require_published"):
            done = publication.page_operation(self.client, "page-publish", self.plan, self.bindings, False)
        self.assertEqual((done["published"], done["pageContentDigest"]), (True, digest))

    def test_the_editor_that_downloads_nothing_still_proves_the_hand_publish(self):
        self.yes()
        self.page, self.ui = base.fake_editor(CODE, seen=False, replies=[
            base.reply("/funnels/page/page1", record()), base.builder_reply()])
        self.assertEqual(self.step()["id"], "page1")

    def test_every_editor_open_uses_the_address_that_loads(self):
        self.yes()
        self.assertEqual(publication.ready(self.client, "page-publish", self.plan, self.bindings)["editorUrl"], EDITOR)
        self.step()
        self.assertEqual({call.args[0] for call in self.page.goto.call_args_list}, {EDITOR})
        stored = EDITOR.replace("/location/", "/v2/location/")  # saved by an earlier build or by the CRM's own tab
        self.editor()
        native.read_draft(self.page, self.ui, {"location_id": "loc", "location_name": "Account",
                                               "start_url": stored}, "page1", self.bindings)
        self.assertEqual(self.page.goto.call_args.args[0], EDITOR)
        self.ui.validate_job.return_value = {"steps": [{}]}
        capture = {"editorUrl": stored, "evidenceRef": "e", "readback": [{"action": "expect_text"}]}
        self.assertEqual(publication._steps(self.client, self.ui, capture, "readback")["_context"]["start_url"],
                         EDITOR)

    def stuck(self, **editor):
        """The plain fetch meets Cloudflare's check and it never clears for the managed browser."""
        self.editor(**editor)
        self.served = refused()
        self.browser_receives(answer(**CHECK))

    def statement(self, **changes):
        facts = {"location": "loc", "page_id": "page1", "url": URL,
                 "content_digest": self.bindings["pageContentDigest"], "page_version": 2, "stated_by": "Owner",
                 "approval_ref": "ledger line 1", **changes}
        return page_seen.record(self.client.state_root, **facts)

    def path(self, page="page1", url=URL, content=None):
        content = content or self.bindings["pageContentDigest"]
        return page_evidence.binding(self.client.state_root, "loc", page, url, content)[1] / "owner-seen.json"

    def check(self):
        return publication.page_operation(self.client, "page-publish", self.plan, self.bindings, False)

    def refuses(self, words=STUCK):
        with self.assertRaises(InstallationBlocked) as raised:
            self.step()
        self.assertIn(words, str(raised.exception))
        self.assertIsNone(self.kept)

    def refuses_with_next(self, reason):
        with self.assertRaises(InstallationBlocked) as raised:
            self.step()
        message = str(raised.exception)
        self.assertIn(reason, message)
        self.assertIn(NEXT, message)
        self.assertNotIn(OLD_CLICKS, message)
        self.assertIsNone(worker.stop_code(raised.exception, {}))
        self.assertIsNone(self.kept)

    def test_a_stuck_check_finishes_on_the_owners_own_word(self):
        self.yes()
        self.statement()
        self.stuck()
        done = self.check()
        self.assertEqual((done["published"], done["publicRead"], done["pageVersion"]), (True, "owner-seen", 2))
        self.stuck()
        self.assertEqual(self.step()["id"], "page1")
        saved = json.loads(self.path().read_text())
        self.assertEqual((saved["machineRead"], saved["publicRead"], self.path().stat().st_mode & 0o777),
                         (False, "blocked by Cloudflare browser check", 0o600))

    def test_a_stuck_check_with_no_statement_says_what_to_do(self):
        self.yes()
        self.stuck()
        self.refuses()
        self.stuck()
        with self.assertRaisesRegex(InstallationBlocked, "crm.page_seen record --review .*review.json.*"
                                                         "--page-version 2 "):
            self.step()

    def test_a_statement_for_anything_else_is_refused(self):
        self.yes()
        other = hashlib.sha256(b"other").hexdigest()
        cases = {"page": (dict(page_id="page2"), dict(page="page2")),
                 "address": (dict(url=URL + "x"), dict(url=URL + "x")),
                 "content": (dict(content_digest=other), dict(content=other)),
                 "version": (dict(page_version=3), {})}
        for case, (changes, where) in cases.items():
            with self.subTest(case):
                self.path().unlink(missing_ok=True)
                self.statement(**changes)
                self.stuck()
                self.refuses()
                if where:  # and the same file carried into this page's folder is still refused
                    shutil.copy(self.path(**where), self.path())
                    self.stuck()
                    self.refuses()

    def test_an_old_future_or_altered_statement_is_refused(self):
        self.yes()
        now = datetime.now(timezone.utc)
        cases = {"61 minutes old": dict(statedAt=(now - timedelta(minutes=61)).isoformat()),
                 "in the future": dict(statedAt=(now + timedelta(minutes=5)).isoformat()),
                 "no time zone": dict(statedAt=now.replace(tzinfo=None).isoformat()),
                 "no time": dict(statedAt=None),
                 "other schema": dict(schema="ats.page-owner-seen.v0"),
                 "other words": dict(statement="ok"),
                 "nobody": dict(statedBy=" "),
                 "no reference": dict(approvalRef=""),
                 "name not text": dict(statedBy=1),
                 "version as text": dict(pageVersion="2")}
        for case, changes in cases.items():
            with self.subTest(case):
                document = self.statement()
                self.path().write_text(json.dumps({**document, **changes}))
                self.stuck()
                self.refuses()

    def test_the_statement_is_not_used_when_the_fetch_failed_any_other_way(self):
        self.yes()
        self.statement()
        cases = {"missing": refused(404), "blocked, not a check": refused(mark=None), "redirect": refused(301, None),
                 "check mark on another status": refused(503), "down": URLError("down"),
                 "wrong content": CODE.replace("ZX1", "OLD9")}
        reasons = {"missing": f"{URL} answered with HTTP status 404 instead of 200",
                   "blocked, not a check": f"{URL} answered with HTTP status 403 instead of 200",
                   "redirect": f"{URL} redirected with HTTP status 301 instead of serving the page itself",
                   "check mark on another status": f"{URL} answered with HTTP status 503 instead of 200",
                   "down": f"{URL} could not be reached: the connection timed out or failed"}
        for case, served in cases.items():
            with self.subTest(case):
                self.editor()
                self.served = served
                if case in reasons:
                    self.refuses_with_next(reasons[case])
                else:
                    self.refuses(CLICKS)
        for case, after in {"browser reads wrong content": answer(CODE.replace("ZX1", "OLD9")),
                            "browser gets 404": answer(status=404)}.items():
            with self.subTest(case):
                self.stuck()
                self.browser_receives(answer(**CHECK), after)
                if case == "browser gets 404":
                    self.refuses_with_next(f"{URL} answered with HTTP status 404 instead of 200")
                else:
                    self.refuses(CLICKS)

    def test_the_crm_record_and_the_saved_draft_are_checked_before_the_statement_is_read(self):
        self.yes()
        self.statement()
        for case, (words, editor) in {"draft": (CLICKS, dict(answer=record("draft"))),
                                      "other draft": ("do not press Publish", dict(saved=CODE + "<p>x</p>"))}.items():
            with self.subTest(case), patch.object(page_seen, "seen", return_value=True) as read:
                self.stuck(**editor)
                self.refuses(words)
                read.assert_not_called()

    def test_a_linked_or_shared_statement_file_is_refused(self):
        self.yes()
        self.statement()
        self.path().chmod(0o640)
        self.stuck()
        self.refuses()
        self.path().chmod(0o600)
        elsewhere = self.path().with_name("elsewhere.json")
        self.path().rename(elsewhere)
        self.path().symlink_to(elsewhere)
        self.stuck()
        self.refuses()
        self.statement()  # a new statement replaces the link and leaves its target alone
        self.assertFalse(self.path().is_symlink())

    def test_a_page_the_build_can_read_ignores_the_statement(self):
        self.yes()
        self.statement()
        done = self.check()
        self.assertTrue(done["published"])
        self.assertNotIn("publicRead", done)

    def test_the_operator_command_records_and_shows_the_statement(self):
        self.yes()
        review = self.path().with_name("review.json")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            page_seen.main(["record", "--review", str(review), "--page-version", "2", "--stated-by", "Owner",
                            "--approval-ref", "ledger line 1"])
            page_seen.main(["show", "--review", str(review)])
        said = (f"OWNER STATEMENT (what the owner said, not a machine read)\n{URL}\n")
        self.assertEqual(out.getvalue().count(said), 2)
        self.assertEqual(out.getvalue().count("page version 2\ncounts now: yes"), 2)
        self.stuck()
        self.assertEqual(self.check()["publicRead"], "owner-seen")
        moved = self.client.state_root / "page-evidence" / "elsewhere"
        moved.mkdir(mode=0o700)
        shutil.copy(review, moved / "review.json")
        with self.assertRaisesRegex(InstallationBlocked, "changed or moved"):
            page_seen.main(["show", "--review", str(moved / "review.json")])
        with self.assertRaisesRegex(InstallationBlocked, "all required"):
            page_seen.main(["record", "--review", str(review), "--page-version", "2"])

    def owner_tab(self):
        env = patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"})
        env.start()
        self.addCleanup(env.stop)

    def token_replies(self, record_body=None, draft_body=None):
        self.token_calls = []
        record_body = record() if record_body is None else record_body
        draft_body = saved_page() if draft_body is None else draft_body

        def get(_client, url):
            self.token_calls.append(url)
            body = record_body if url == TOKEN_RECORD else draft_body
            return token_read._Reply(url, 200, json.dumps(body).encode())

        return patch.object(token_read, "get", side_effect=get)

    def test_owner_tab_mode_reads_the_page_record_and_saved_draft_by_token(self):
        self.owner_tab()
        self.yes()
        self.client.browser = lambda _plan: self.fail("owner-tab mode leased the managed browser")
        with self.token_replies() as fetch:
            done = self.step()
        self.assertEqual((done["id"], self.kept), ("page1", "observed"))
        self.assertEqual(self.token_calls, [TOKEN_RECORD, TOKEN_DRAFT])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(self.page.goto.call_args_list, [])

    def test_owner_tab_mode_refuses_wrong_unpublished_or_unread_page_data(self):
        self.owner_tab()
        self.yes()
        cases = {
            "draft record": (CLICKS, dict(record_body=record("draft"))),
            "other page record": ("deleted or different page", dict(record_body=record(_id="page2"))),
            "deleted record": ("deleted or different page", dict(record_body=record(deleted=True))),
            "partial record": ("page record was not read", dict(record_body={"_id": "page1"})),
            "record without version": ("could not be read", dict(record_body=record(pageVersion=None))),
            "other saved page": ("different page", dict(draft_body=saved_page(pageId="page2"))),
            "other saved location": ("different page", dict(draft_body=saved_page(locationId="other"))),
            "other saved words": ("do not press Publish", dict(draft_body=saved_page(CODE + "<p>x</p>"))),
            "extra tracking code": (r"tracking code \(head\)",
                                    dict(draft_body=saved_page(trackingCode={"head": "<script></script>"}))),
            "code missing": ("do not press Publish", dict(draft_body=saved_page(None))),
        }
        for case, (words, kwargs) in cases.items():
            with self.subTest(case), self.token_replies(**kwargs), \
                    self.assertRaisesRegex(InstallationBlocked, words):
                self.step()
            self.assertIsNone(self.kept)

    def test_owner_tab_mode_still_needs_the_owners_yes(self):
        self.owner_tab()
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            self.step()
        self.assertIsNone(self.kept)

    def test_owner_tab_mode_never_treats_a_refused_token_read_as_a_page(self):
        self.yes()
        self.owner_tab()
        refused_read = InstallationBlocked("The CRM token read was refused with status 403")
        with patch.object(token_read, "get", side_effect=refused_read):
            with self.assertRaisesRegex(InstallationBlocked, "refused with status 403"):
                self.step()
        self.assertIsNone(self.kept)

    def test_owner_tab_mode_sends_a_browser_check_straight_to_the_owner_statement(self):
        self.yes()
        self.owner_tab()
        self.client.browser = lambda _plan: self.fail("owner-tab mode leased the managed browser")
        with self.token_replies():
            self.editor()
            self.served = refused()
            with self.assertRaisesRegex(InstallationBlocked, STUCK):
                self.step()
            self.assertIsNone(self.kept)
            self.statement()
            done = self.check()
            self.assertEqual((done["published"], done["publicRead"], done["pageVersion"]),
                             (True, "owner-seen", 2))
            self.assertEqual(self.step()["id"], "page1")

    def test_owner_tab_mode_name_is_read_exact(self):
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}):
            self.assertTrue(publication._owner_tab())
        for value in (" owner-tab", "owner-tab ", "OWNER-TAB", "Owner-Tab", "owner-tab\n", "", "other"):
            with self.subTest(value=value), patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": value}):
                self.assertFalse(publication._owner_tab())
        with patch.dict(os.environ):
            os.environ.pop("AD_TO_TEXT_CRM_SCREEN", None)
            self.assertFalse(publication._owner_tab())

    def test_it_never_clicks_and_still_needs_the_owner(self):
        with self.assertRaisesRegex(InstallationBlocked, "has not approved"):
            self.step()  # a page already live is not accepted without the yes
        self.yes()
        with self.assertRaises(WriteRefused):
            self.client.mutate("page-publish", self.plan, self.bindings, "key")
        self.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
