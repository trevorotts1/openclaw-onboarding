"""A stopped build tells Command Center which click it waits for, as a fixed code and nothing else.

The stops are raised by the real CRM, approval and creative code over the fakes their own tests use, then
run through the real worker.install_one(). `python3 -m crm.tests.test_stop_codes` prints the final reports
for Command Center's joint test.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import connection
import crm
import creative
import worker
from crm import approval, publication
from crm.journal import InstallationBlocked
from crm.tests import test_hand_page_publish as page, test_hand_publish as automation

SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc", "installationId": "install",
         "permissionRevision": "grant", "tenantId": "tenant"}
ORIGIN = "https://private.example"


def caught(call):
    try:
        call()
    except Exception as error:
        return error
    raise AssertionError("the step did not stop")


@contextlib.contextmanager
def fixture(kind):
    made = kind()
    made.setUp()
    try:
        yield made
    finally:
        made.doCleanups()


def final_reports(error, *, approvals=None, old_center=False, cap=0):
    """Every final report the worker tries to send when `error` ends a run."""
    job = {**SCOPE, "version": "ad-to-text.v1", "commandOrigin": ORIGIN, "campaignId": "campaign", "revision": 1,
           "runId": "run", "planDigest": "plan", "command": "resume", "capCents": cap,
           "approvals": approvals or {}, "bindings": {}}
    sent = []

    def post(action, data, signed=False):
        if action == "claim":
            return {"job": dict(job), "fence": "fence"}
        if "final" in data:
            sent.append({k: v for k, v in data.items() if k not in ("runId", "fence", "eventId")})
            if old_center and "reason" in data:
                raise RuntimeError("409")
        return {"ok": True}

    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"AD_TO_TEXT_LOCATION_ID": "loc"}), \
            patch.object(worker, "post", post), patch.object(worker, "state", return_value=Path(temp)), \
            patch.object(worker, "service_scope", return_value={**SCOPE, "origin": ORIGIN}), \
            patch.object(worker, "_verify_installation_binding"), patch.object(crm, "command", side_effect=error):
        worker.install_one()
    return sent


def page_approval_stop():
    with fixture(page.HandPagePublishTests) as p:
        return caught(lambda: publication.ready(p.client, "page-publish", p.plan, p.bindings))


def automation_stops():
    """The build's stop at Publish, then Retry build before anybody pressed it."""
    with fixture(automation.HandPublishTests) as a:
        first = caught(lambda: a.install(a.fixture.linked(a.fixture.bound())))
        return first, caught(lambda: a.install(a.fixture.linked(a.fixture.bound())))


def guard_key_stop():
    with fixture(automation.HandPublishTests) as a:
        return caught(lambda: a.install(a.fixture.linked(a.unbound)))


def page_publish_stops():
    """The page's newest version is a draft; then it is published but the address serves old code."""
    with fixture(page.HandPagePublishTests) as p:
        p.yes()
        p.editor(page.record("draft"))
        draft = caught(p.step)
        p.editor()
        p.served = page.CODE.replace("ZX1", "OLD9")
        return draft, caught(p.step)


def older_draft_stop():
    refused = RuntimeError("409")
    refused.code = 409
    refused.read = io.BytesIO(json.dumps(
        {"error": "Review this workflow in Command Center before installing it."}).encode()).read
    with patch.object(connection, "post", side_effect=refused):
        return caught(lambda: approval.decision({"runId": "run", "fence": "fence"}, {}))


def no_pictures_stop():
    rows = [{"variant": v, "headline": "h" + v, "body": "b" + v, "width": 1080, "height": h}
            for v, (h, _, _) in creative.VARIANTS.items()]
    job = {"approvals": {"plan": True}, "planDigest": "plan", "answers": {}, "capCents": 0, "creativePlan": rows,
           "companyId": "company", "locationId": "loc", "campaignId": "campaign", "revision": 1}
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"AD_TO_TEXT_CREATIVE_APPROVALS": ""}):
        return caught(lambda: creative.produce(job, Path(temp).resolve(), lambda *_: None, lambda *_: None))


def three_stops():
    """What Command Center receives at Trevor's stops 1, 2 and 3, in that order."""
    return [final_reports(error)[-1]
            for error in (page_approval_stop(), automation_stops()[0], page_publish_stops()[0])]


class StopCodeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"AD_TO_TEXT_CREATIVE_APPROVALS": ""})
        env.start()
        self.addCleanup(env.stop)

    def code(self, error, **job):
        [report] = final_reports(error, **job)
        self.assertEqual(report["final"], "Needs attention")
        return report.get("reason")

    def test_the_three_stops_are_told_apart(self):
        self.assertEqual([r["reason"] for r in three_stops()],
                         ["page-approval-needed", "automation-publish-needed", "page-publish-needed"])

    def test_retry_before_the_click_and_an_old_public_page_keep_their_code(self):
        self.assertEqual(self.code(automation_stops()[1]), "automation-publish-needed")
        self.assertEqual(self.code(page_publish_stops()[1]), "page-publish-needed")

    def test_guard_key_older_draft_and_pictures(self):
        self.assertEqual(self.code(guard_key_stop()), "guard-key-needed")
        self.assertEqual(self.code(older_draft_stop()), "older-draft-edit-needed")
        self.assertEqual(self.code(no_pictures_stop()), "creative-pictures-needed")

    def test_operator_approved_pictures_are_never_sent_to_edit(self):
        error = no_pictures_stop()
        with patch.dict(os.environ, {"AD_TO_TEXT_CREATIVE_APPROVALS": "/private/approvals.json"}):
            self.assertEqual(self.code(error), "creative-approval-needed")
            # The owner's own pictures and paid generation are not on that list.
            self.assertEqual(self.code(error, approvals={"suppliedArt": True}), "creative-pictures-needed")
            self.assertEqual(self.code(error, cap=500), "creative-pictures-needed")

    def test_only_a_fixed_code_leaves_the_box(self):
        secret = "has not approved this exact draft page sk-live-123456789012 +1 202 555 0123 https://x.test"
        self.assertIsNone(self.code(ValueError(secret)), "not our own refusal")
        self.assertIsNone(self.code(InstallationBlocked("location 123456789 is wrong")))
        [report] = final_reports(InstallationBlocked(secret))
        self.assertEqual(report, {"stage": "workflow", "state": "blocked", "final": "Needs attention",
                                  "reason": "page-approval-needed"})
        for code, _ in worker.STOP_CODES + (("creative-approval-needed", ""),):
            self.assertRegex(code, r"\A[a-z]+(-[a-z]+){1,4}\Z")
            self.assertIsNone(re.search(r"\d", code))

    def test_a_center_that_refuses_the_code_still_learns_how_the_run_ended(self):
        sent = final_reports(older_draft_stop(), old_center=True)
        self.assertEqual([sorted(r) for r in sent],
                         [["final", "reason", "stage", "state"], ["final", "stage", "state"]])


if __name__ == "__main__":
    print(json.dumps(three_stops()))
