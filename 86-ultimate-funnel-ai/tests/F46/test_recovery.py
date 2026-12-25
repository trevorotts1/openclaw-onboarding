"""F46: Recovery and incident handling - the feature's own tests.

Standard library only; no network (the page reader is a fake), no browser, no model, no credential.
"""
from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAuthorized, Refusal  # noqa: E402
from ufa.experiments.finish import finish  # noqa: E402
from ufa.releases.restore import recovery  # noqa: E402

SCOPE = {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a"}
PAGE_CODE = "<section>Outline your book tonight</section>"
START = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)


def ex(name, **changes):
    return contract_tests.example(name, **changes)


def ok_read(body="<html>ok</html>", status=200, seconds=0.2):
    return {"ok": True, "status": status, "seconds": seconds, "body": body, "error": None}


def failed_read(status=500, seconds=0.4):
    return {"ok": False, "status": status, "seconds": seconds, "body": "", "error": f"HTTP {status}"}


BOT_CHECK = {"ok": False, "status": 403, "seconds": 0.1, "body": "", "error": "HTTP 403", "bot_check": True}


class FakeHttp:
    """A plain web request the test answers. A list is consumed in order; its last entry repeats."""

    def __init__(self, reads=None):
        self.calls = []
        self._reads = None
        self._read = None
        if isinstance(reads, list):
            self._reads = list(reads)
        elif reads is not None:
            self._read = reads

    def __call__(self, url):
        self.calls.append(url)
        if self._reads is not None:
            value = self._reads.pop(0) if len(self._reads) > 1 else self._reads[0]
        elif callable(self._read):
            value = self._read(url)
        elif isinstance(self._read, dict):
            value = self._read
        else:
            value = ok_read()
        return {**value, "address": url}

    def set(self, reads):
        self._reads = list(reads) if isinstance(reads, list) else None
        self._read = None if isinstance(reads, list) else reads


class StoreHistory:
    def __init__(self, store):
        self.store = store
        self.calls = []

    def page_revision(self, client_id, run_id, record_id, *, revision=None):
        self.calls.append((client_id, run_id, record_id, revision))
        return self.store.get(client_id, "page_revision", record_id, revision=revision)


class FakeAccess:
    def __init__(self, report=None):
        self.report_value = report
        self.calls = []

    def report(self, client_id, binding_id):
        self.calls.append((client_id, binding_id))
        value = self.report_value
        if callable(value):
            value = value(client_id, binding_id)
        return copy.deepcopy(value)


class RefusingPublishSkill06(stand_ins.ModuleStandIn):
    """Works for page.put_back and refuses page.publish."""
    by_hand = None

    def __init__(self, *, now):
        super().__init__("skill06", now=now)
        self.actions = []

    def handle(self, command):
        self.actions.append(command["action"])
        if command["action"] == "page.publish":
            records.check("command", command)
            if self.by_hand:
                return records.result_for(command, "refused", "One click is yours.", records.time_text(self.now()), failure_code="unavailable",
                                          retry="after_owner", details={"by_hand": self.by_hand},
                                          recovery_action="Open the page and click Publish. Then tell your agent, who sends page.publish again.")
            return records.result_for(command, "failed", "The provider refused it.", records.time_text(self.now()),
                                      failure_code="provider_refused", recovery_action="Read what the provider says.")
        return super().handle(command)


def access_report(operations, **changes):
    return contract_tests.shape("access_report", operations=operations, **changes)


def op(name, state):
    return {"operation": name, "state": state, "last_proof_at": None, "next_step": None if state == "available" else "Fix it."}


def outcome_line(number, record_type="outcome", arrived_at="2026-12-22T14:25:00Z", environment="live", **more):
    moment = more.pop("event_at", arrived_at)
    base = ex("assignment_outcome", record_id=f"line-{number}", record_type=record_type, arrived_at=arrived_at,
              event_at=moment, environment=environment, provider_key=f"delivery-{number}", **more)
    if record_type == "assignment":
        base.update(outcome_key=None, outcome_kind=None, experiment_id="experiment-1", arm="A", assigned_at=arrived_at)
    elif record_type in ("exposure", "status_change"):
        base.update(outcome_key=None, outcome_kind=None)
    else:
        base.update(outcome_key=f"submission-{number}", outcome_kind="registration")
    return records.check("assignment_outcome", base)


class World:
    """One client's engine store, host, approvals, Skill 6 stand-in and the module under test."""

    def __init__(self, test, *, skill06_world="works", release_state="verified", pre_applied=False,
                 release_before_page="page-1", http=None, tracking_reader=None, access=None, settings=None,
                 campaign_changes=None, page_id="page-1", page_address="https://www.example.com/solo",
                 release_keep=True, release_extra_before=False, with_destination=True, with_revision=True,
                 form_id="form-1", scripts=("ua-track-1",), page_body_changes=None, with_binding=True,
                 history_override=None, skill06=None, now=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="f46-")
        test.addCleanup(self.tmp.cleanup)
        self.clock = stand_ins.Clock(now or START)
        self.host = stand_ins.OpenClawHostStandIn(self.tmp.name, view="up")
        self.reporter = stand_ins.StageReporterStandIn()
        self.store = stand_ins.StoreStandIn(host=self.host, now=self.clock, stage_reporter=self.reporter)
        self.campaign = ex("campaign", **(campaign_changes or {}))
        self.store.put("campaign", self.campaign)

        if with_destination:
            destination = ex("destination")
            if page_id != "page-1" or page_address != "https://www.example.com/solo" or page_id is None:
                for page in destination["pages"]:
                    if page["page_key"] == "solo":
                        page["versions"][0]["page_id"] = page_id
                        page["address"] = page_address
            for page in destination["pages"]:
                if page["page_key"] == "main":
                    page["state"] = "draft"
            self.destination = records.check("destination", destination)
            self.store.put("destination", self.destination)

        self.code = PAGE_CODE
        self.html_kept = self.host.keep_file("client-a", "run-a", "solo/r1.html", PAGE_CODE.encode("utf-8"))
        self.paste_kept = self.host.keep_file("client-a", "run-a", "solo/r1-paste.html", PAGE_CODE.encode("utf-8"))
        self.revision_record = None
        if with_revision:
            body = contract_tests.shape("page_revision", html_file=self.html_kept, paste_ready_file=self.paste_kept,
                                        form_id=form_id, scripts=list(scripts), destination_id="destination-1",
                                        needs_look=False)
            if page_body_changes:
                body.update(page_body_changes)
            body = records.check_shape("page_revision", body)
            self.revision_record = records.new(
                "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                run_id="run-a", kind="page_revision", record_id="run-a:solo:A", revision=1, body=body)
            self.store.put("page_revision", self.revision_record)

        self.release = None
        if release_keep:
            before = {"page": release_before_page, "component": None, "form": None, "script": None, "destination": None}
            after = {"page": "page-2" if release_extra_before else "page-1", "component": None, "form": None,
                     "script": None, "destination": None}
            verified = ex("release", state="verified", revision=1, before=before, after=after, restore_ref=None)
            if pre_applied:
                self.store.put("release", verified)
                applied = records.check("release", dict(verified, revision=2, state="applied"))
                self.store.put("release", applied)
                self.release = applied
            elif release_state == "verified":
                self.store.put("release", verified)
                self.release = verified
            else:
                other = records.check("release", dict(verified, state=release_state))
                self.store.put("release", other)
                self.release = other

        if with_binding:
            self.store.put("binding", ex("binding"))

        self.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self.plant_approval()
        self.authority = stand_ins.AuthorityStandIn(self.approvals, store=self.store, now=self.clock)
        if skill06 is not None:
            self.skill06 = skill06
        else:
            self.skill06 = stand_ins.ModuleStandIn("skill06", now=self.clock, world=skill06_world)
        self.history = history_override or StoreHistory(self.store)
        self.access = access

        served = PAGE_CODE
        if form_id is not None:
            served += f"<form id='{form_id}'></form>"
        for script in scripts:
            served += f"<script>{script}</script>"
        if http is None:
            self.http = FakeHttp(ok_read(body=f"<html><body>{served}</body></html>"))
        elif isinstance(http, FakeHttp):
            self.http = http
        else:
            self.http = FakeHttp(http)
        self.settings = settings
        self.tracking_reader = tracking_reader
        self.recovery = recovery.Recovery(
            self.store, self.host, authority=self.authority, skill06=self.skill06, history=self.history,
            access=self.access, stage_reporter=self.reporter, now=self.clock, settings=settings,
            http_get=self.http, tracking_reader=tracking_reader)

    def plant_approval(self, object_ref=None, *, approval_id="approval-1", status="approved", action="page.restore",
                       client_id="client-a", location_id="location-a", run_id="run-a",
                       expires_at="2027-01-01T00:00:00Z", plan="Put the last good page back live."):
        request = {"kind": "publish", "action": action,
                   "object": object_ref or {"kind": "page", "id": "run-a:solo:A", "revision": 1},
                   "plan": plan, "audience": "Solo owners who clicked the ad",
                   "amount": None, "expires_at": expires_at,
                   "undo": "The page can be published again from its stored revision."}
        approval = records.check_shape("approval", {
            "approval_id": approval_id, "client_id": client_id, "location_id": location_id, "run_id": run_id,
            "request": request, "status": status,
            "decided_by": {"kind": "owner", "id": "owner-1"} if status == "approved" else None,
            "decided_at": records.time_text(self.clock()) if status == "approved" else None,
            "decided_in": "chat" if status == "approved" else None})
        self.approvals.plant(approval)

    def restore(self, **changes):
        asked = contract_tests.command("page.restore", approval_refs=["approval-1"], command_id="command-1",
                                       request_key="request-1")
        asked.update(changes)
        return self.recovery.handle(asked)

    def checks(self):
        return self.recovery.run_checks("client-a", "run-a")

    def alert(self, repeat_key):
        found = self.store.get("client-a", "alert", f"run-a:{repeat_key}")
        return found["body"] if found else None

    def alert_events(self):
        return [event for event in self.store.events("client-a", "run-a") if event["event_type"] == "alert"]

    def step_events(self):
        return [event for event in self.store.events("client-a", "run-a") if event["event_type"] == "step"]

    def owner_texts(self, client_id="client-a"):
        return [text for (who, _), text in self.host.messages.items() if who == client_id]

    def evidence(self, result):
        raw = self.host.fetch_file("client-a", "run-a", result["evidence"])
        return json.loads(raw.decode("utf-8"))


# ---- the frozen contract class, against the real module ---------------------------------------------
class TestRecoveryContract(contract_tests.CONTRACT_TESTS["recovery"], unittest.TestCase):
    def make(self, world):
        return World(self, skill06_world=world).recovery

    def make_ready(self):
        world = World(self, http=[ok_read(), failed_read()],
                      tracking_reader=lambda client_id, run_id, now: {
                          "arrivals": [records.time_text(now - timedelta(minutes=5))], "tracking_events": []})
        # Two old failed page checks, so one more failure makes 3 of the last 5.
        samples = [{"at": records.time_text(START - timedelta(minutes=15 * (i + 1))), "failed": True, "status": 500,
                    "seconds": 0.2} for i in range(2)]
        world.store.put(recovery.KIND_PAGE_CHECK, records.new(
            "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
            run_id="run-a", kind=recovery.KIND_PAGE_CHECK, record_id="run-a:solo", revision=1,
            body={"page_key": "solo", "address": "https://www.example.com/solo", "samples": samples}))
        first = world.recovery.run_checks("client-a", "run-a")
        self.assertEqual(["tracking_stopped"], [record["body"]["alert_kind"] for record in first])
        self.assertIsNone(world.alert("page_error_spike:solo"), "the good check does not fire the page alert")
        self.assertEqual("open", world.alert("tracking_stopped")["state"])
        return world.recovery


# ---- F46-A1, A2, A3: page.restore -------------------------------------------------------------------
class RestoreCase(unittest.TestCase):
    def assert_refused(self, result, code):
        self.assertEqual("refused", result["state"], result)
        self.assertEqual(code, result["failure_code"], result)
        self.assertTrue(result["recovery_action"])
        records.check("result", result)


class TestBeforeStateOwnershipAndScope(RestoreCase):
    """F46-A1: before-state ownership and scope are checked before anything is sent or written."""

    def test_the_good_case_restores_and_reads_back(self):
        world = World(self)
        result = world.restore()
        records.check("result", result)
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([{"kind": "page", "id": "run-a:solo:A", "revision": 1},
                          {"kind": "release", "id": "release-1", "revision": 3}], result["object_refs"])
        self.assertEqual({"page_key": "solo", "version": "A", "revision": 1, "release_id": "release-1",
                          "verified": True, "read_back_at": records.time_text(world.clock())}, result["details"])
        release = world.store.get("client-a", "release", "release-1")
        self.assertEqual(("restored", 3), (release["state"], release["revision"]))
        self.assertEqual(result["evidence"], release["restore_ref"])
        evidence = world.evidence(result)
        self.assertTrue(evidence["verified"])
        self.assertEqual({"traffic": True, "content": True, "form": True, "events": True, "release": True},
                         evidence["checks"])
        self.assertEqual([], evidence["problems"])
        self.assertEqual([], world.owner_texts(), "a good restore is not an incident")

    def test_the_installer_is_asked_to_put_the_revision_back_and_then_publish_with_the_same_yes(self):
        world = World(self)
        result = world.restore()
        self.assertEqual("done", result["state"])
        self.assertEqual(["page.put_back", "page.publish"], [c["action"] for c in world.skill06.handled])
        put_back, publish = world.skill06.handled
        for command in (put_back, publish):
            self.assertEqual(("client-a", "workspace-a", "location-a", "run-a"), tuple(command[k] for k in records.SCOPE))
            self.assertEqual("binding-a", command["binding_id"])
            self.assertEqual({"page_key": "solo", "version": "A", "revision": 1, "page_id": "page-1"}, command["inputs"])
            self.assertEqual({"kind": "page", "id": "run-a:solo:A"}, command["target"])
            self.assertEqual(1, command["expected_revision"])
        self.assertEqual(["approval-1"], put_back["approval_refs"], "in a funnel with a domain the code is public once it is back")
        self.assertEqual(["approval-1"], publish["approval_refs"])

    def test_a_change_of_words_is_put_back_by_the_release_it_left(self):
        # what page.change_text writes: the stored file it changed, and `applied`, though nothing was sent live
        world = World(self)
        world.store.put("release", {**world.release, "revision": 2, "state": "applied", "before": {**world.release["before"], "page": world.html_kept}})
        result = world.restore()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["page.put_back", "page.publish"], [c["action"] for c in world.skill06.handled])

    def test_a_restore_without_the_owners_yes_is_refused_and_sends_nothing(self):
        world = World(self)
        result = world.restore(approval_refs=[])
        self.assert_refused(result, "not_authorized")
        self.assertEqual("after_owner", result["retry"])
        self.assertEqual([], world.skill06.handled)
        self.assertEqual("verified", world.store.get("client-a", "release", "release-1")["state"])

    def test_a_yes_for_another_revision_or_an_expired_one_is_refused(self):
        world = World(self)
        world.plant_approval({"kind": "page", "id": "run-a:solo:A", "revision": 2}, approval_id="approval-2")
        result = world.restore(approval_refs=["approval-2"])
        self.assert_refused(result, "not_authorized")
        world.plant_approval(expires_at="2026-12-01T00:00:00Z", approval_id="approval-3")
        result = world.restore(approval_refs=["approval-3"])
        self.assert_refused(result, "not_authorized")
        world.plant_approval(status="pending", approval_id="approval-4")
        result = world.restore(approval_refs=["approval-4"])
        self.assert_refused(result, "not_authorized")
        self.assertEqual([], world.skill06.handled)

    def test_the_release_must_exist_and_match_the_command_scope(self):
        world = World(self, release_keep=False)
        result = world.restore()
        self.assert_refused(result, "missing_prerequisite")
        self.assertEqual([], world.skill06.handled)

        world = World(self)
        before = dict(world.release, run_id="run-b", release_id="release-other")
        world.store.put("release", records.check("release", before))
        result = world.restore(target={"kind": "release", "id": "release-other"},
                               inputs={**contract_tests.command("page.restore")["inputs"], "release_id": "release-other"})
        self.assert_refused(result, "invalid_input")
        self.assertEqual("verified", world.store.get("client-a", "release", "release-1")["state"])
        self.assertEqual([], world.skill06.handled)

    def test_the_request_must_name_the_release_it_puts_back(self):
        world = World(self)
        result = world.restore(target={"kind": "release", "id": "release-9"})
        self.assert_refused(result, "invalid_input")
        self.assertEqual([], world.skill06.handled)

    def test_the_stored_revision_must_exist_match_and_have_passed_the_look(self):
        world = World(self, with_revision=False)
        self.assert_refused(world.restore(), "missing_prerequisite")

        world = World(self, page_body_changes={"needs_look": True})
        self.assert_refused(world.restore(), "conflict")

        world = World(self)
        world.plant_approval({"kind": "page", "id": "run-a:solo:B", "revision": 1}, approval_id="approval-b")
        wrong_version = contract_tests.command("page.restore", approval_refs=["approval-b"])
        wrong_version["inputs"].update(version="B")
        result = world.recovery.handle(wrong_version)
        self.assert_refused(result, "missing_prerequisite")
        self.assertEqual([], world.skill06.handled)

    def test_a_history_that_returns_another_revision_is_refused(self):
        class WrongHistory(StoreHistory):
            def page_revision(self, client_id, run_id, record_id, *, revision=None):
                return self.store.get(client_id, "page_revision", record_id)

        world = World(self)
        latest = world.store.get("client-a", "page_revision", "run-a:solo:A")
        world.store.put("page_revision", records.new(
            "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
            run_id="run-a", kind="page_revision", record_id="run-a:solo:A", revision=2, body=latest["body"]))
        world.history = WrongHistory(world.store)
        world.recovery.history = world.history
        result = world.restore()
        self.assert_refused(result, "invalid_input")
        self.assertEqual([], world.skill06.handled)

    def test_the_before_state_page_must_be_owned_by_this_clients_destination_and_page_id(self):
        world = World(self, release_before_page="page-9")
        result = world.restore()
        self.assert_refused(result, "conflict")
        self.assertEqual([], world.skill06.handled)

        world = World(self, page_id="page-9")
        result = world.restore()
        self.assert_refused(result, "conflict")

        world = World(self, release_keep=True, with_destination=False)
        result = world.restore()
        self.assert_refused(result, "missing_prerequisite")

        world = World(self, page_id=None)
        result = world.restore()
        self.assert_refused(result, "missing_prerequisite")

        world = World(self, page_address=None)
        result = world.restore()
        self.assert_refused(result, "missing_prerequisite")

    def test_a_release_with_nothing_before_it_is_not_put_back(self):
        world = World(self, release_before_page=None)
        self.assert_refused(world.restore(), "missing_prerequisite")
        self.assertEqual([], world.skill06.handled)

    def test_only_an_applied_release_can_be_put_back(self):
        for state, code in (("prepared", "missing_prerequisite"), ("restored", "conflict"), ("unknown", "conflict")):
            world = World(self, release_state=state)
            self.assert_refused(world.restore(), code)
            self.assertEqual([], world.skill06.handled)


class TestNoOtherClientOrHistoryIsMutated(RestoreCase):
    """F46-A2: no other client and no historical record is changed by a restore."""

    def plant_client_b(self, world):
        before = {"page": "page-b", "component": None, "form": None, "script": None, "destination": None}
        after = {"page": "page-b", "component": None, "form": None, "script": None, "destination": None}
        world.store.put("campaign", ex("campaign", client_id="client-b", workspace_id="workspace-b",
                                       location_id="location-b"))
        world.store.put("destination", ex("destination", client_id="client-b", workspace_id="workspace-b",
                                          location_id="location-b"))
        world.store.put("release", ex("release", client_id="client-b", workspace_id="workspace-b",
                                      location_id="location-b", before=before, after=after, state="verified",
                                      revision=1, restore_ref=None))
        body = contract_tests.shape("page_revision", page_key="solo", version="A", html_file="runs/client-b/run-a/solo/r1.html")
        world.store.put("page_revision", records.new(
            "stored_record", client_id="client-b", workspace_id="workspace-b", location_id="location-b",
            run_id="run-a", kind="page_revision", record_id="run-a:solo:A", revision=1, body=body))
        return copy.deepcopy({
            "campaign": world.store.get("client-b", "campaign", "run-a"),
            "destination": world.store.get("client-b", "destination", "destination-1"),
            "release": world.store.get("client-b", "release", "release-1"),
            "page_revision": world.store.get("client-b", "page_revision", "run-a:solo:A"),
            "events": world.store.events("client-b", "run-a"),
        })

    def test_only_this_clients_release_gets_a_new_revision_and_history_stays(self):
        world = World(self)
        theirs_before = self.plant_client_b(world)
        mine_before = {
            "release_1": world.store.get("client-a", "release", "release-1", revision=1),
            "release_latest": world.store.get("client-a", "release", "release-1"),
            "page_revision": world.store.get("client-a", "page_revision", "run-a:solo:A"),
            "page_revision_1": world.store.get("client-a", "page_revision", "run-a:solo:A", revision=1),
            "destination": world.store.get("client-a", "destination", "destination-1"),
            "campaign": world.store.get("client-a", "campaign", "run-a"),
        }
        result = world.restore()
        self.assertEqual("done", result["state"], result["message"])

        self.assertEqual(theirs_before, {
            "campaign": world.store.get("client-b", "campaign", "run-a"),
            "destination": world.store.get("client-b", "destination", "destination-1"),
            "release": world.store.get("client-b", "release", "release-1"),
            "page_revision": world.store.get("client-b", "page_revision", "run-a:solo:A"),
            "events": world.store.events("client-b", "run-a"),
        }, "the other client's records and events are untouched")
        self.assertEqual([], world.owner_texts("client-b"))
        self.assertNotIn("client-b", result["evidence"])
        self.assertTrue(result["evidence"].startswith("runs/client-a/run-a/"))

        self.assertEqual(mine_before["release_1"], world.store.get("client-a", "release", "release-1", revision=1))
        self.assertEqual(mine_before["release_1"], world.store.get("client-a", "release", "release-1", revision=1))
        self.assertEqual(mine_before["page_revision"], world.store.get("client-a", "page_revision", "run-a:solo:A"))
        self.assertEqual(mine_before["page_revision_1"],
                         world.store.get("client-a", "page_revision", "run-a:solo:A", revision=1))
        self.assertEqual(mine_before["destination"], world.store.get("client-a", "destination", "destination-1"))
        self.assertEqual(mine_before["campaign"], world.store.get("client-a", "campaign", "run-a"))
        self.assertIsNone(world.store.get("client-a", "release", "release-1", revision=4))

    def test_a_refused_restore_writes_nothing_anywhere(self):
        world = World(self, release_before_page="page-9")
        release_before = world.store.get("client-a", "release", "release-1")
        events_before = world.store.events("client-a", "run-a")
        result = world.restore()
        self.assertEqual("refused", result["state"])
        self.assertEqual(release_before, world.store.get("client-a", "release", "release-1"))
        self.assertEqual(events_before, world.store.events("client-a", "run-a"))
        self.assertEqual({}, world.host.messages)


class TestRestorationIsNotDeclaredByACommandAlone(RestoreCase):
    """F46-A3: success needs the live read-back; the installer's command answer is never enough."""

    def test_the_installer_saying_done_but_the_page_answering_an_error_is_not_success(self):
        world = World(self, http=failed_read())
        result = world.restore()
        records.check("result", result)
        self.assertEqual("failed", result["state"])
        self.assertEqual(("check_failed", "after_reconcile"), (result["failure_code"], result["retry"]))
        self.assertEqual(2, len(world.skill06.handled), "both installer commands were issued")
        release = world.store.get("client-a", "release", "release-1")
        self.assertEqual(("unknown", 3), (release["state"], release["revision"]))
        self.assertNotIn("verified", result["details"])
        evidence = world.evidence(result)
        self.assertFalse(evidence["verified"])
        self.assertFalse(evidence["checks"]["traffic"])
        self.assertTrue(world.recovery.switches_locked("client-a", "run-a", "solo"))
        self.assertTrue(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))
        self.assertEqual(1, len(world.owner_texts()), "escalated once")

    def test_the_installer_saying_done_but_the_live_page_showing_other_code_is_not_success(self):
        other = "<html><body><section>Old page</section><form id='form-1'></form><script>ua-track-1</script></body></html>"
        world = World(self, http=ok_read(body=other))
        result = world.restore()
        self.assertEqual("failed", result["state"])
        self.assertEqual("check_failed", result["failure_code"])
        evidence = world.evidence(result)
        self.assertEqual({"traffic": True, "content": False, "form": True, "events": True, "release": True},
                         evidence["checks"])
        self.assertEqual("unknown", world.store.get("client-a", "release", "release-1")["state"])

    def test_the_restored_revisions_form_is_confirmed_on_the_page(self):
        body = f"<html><body>{PAGE_CODE}<script>ua-track-1</script></body></html>"
        world = World(self, http=ok_read(body=body))
        result = world.restore()
        self.assertEqual("failed", result["state"])
        self.assertFalse(world.evidence(result)["checks"]["form"])
        self.assertIn("form", " ".join(world.evidence(result)["problems"]).lower())

    def test_the_restored_revisions_tracking_script_is_confirmed_on_the_page(self):
        body = f"<html><body>{PAGE_CODE}<form id='form-1'></form></body></html>"
        world = World(self, http=ok_read(body=body))
        result = world.restore()
        self.assertEqual("failed", result["state"])
        self.assertFalse(world.evidence(result)["checks"]["events"])
        self.assertIn("tracking script", " ".join(world.evidence(result)["problems"]).lower())

    def test_a_refused_installer_command_is_failed_and_never_success(self):
        world = World(self, skill06_world="refuses")
        result = world.restore()
        records.check("result", result)
        self.assertEqual("failed", result["state"])
        self.assertEqual("provider_refused", result["failure_code"])
        self.assertEqual("unknown", world.store.get("client-a", "release", "release-1")["state"])
        self.assertTrue(world.recovery.switches_locked("client-a", "run-a", "solo"))

    def test_put_back_done_and_publish_refused_is_failed_and_never_success(self):
        world = World(self, skill06=None)
        world.skill06 = RefusingPublishSkill06(now=world.clock)
        world.recovery.skill06 = world.skill06
        result = world.restore()
        self.assertEqual("failed", result["state"])
        self.assertEqual("provider_refused", result["failure_code"])
        self.assertEqual(["page.put_back", "page.publish"], world.skill06.actions)
        self.assertEqual("unknown", world.store.get("client-a", "release", "release-1")["state"])

    def test_a_publish_that_waits_for_the_owners_click_locks_nothing_and_can_be_sent_again(self):
        world = World(self, skill06=None)
        world.skill06 = RefusingPublishSkill06(now=world.clock)
        world.skill06.by_hand = ["Click the blue Publish button."]
        world.recovery.skill06 = world.skill06
        before = world.store.get("client-a", "release", "release-1")
        result = world.restore()
        self.assertEqual(("refused", "unavailable", "after_owner"), (result["state"], result["failure_code"], result["retry"]))
        self.assertIn("click Publish", result["recovery_action"])
        self.assertIn("page.restore", result["recovery_action"])
        self.assertEqual(before, world.store.get("client-a", "release", "release-1"))
        self.assertFalse(world.recovery.switches_locked("client-a", "run-a", "solo"))

    def test_an_answer_that_never_came_is_unknown_and_never_success(self):
        world = World(self, skill06_world="no_answer")
        result = world.restore()
        records.check("result", result)
        self.assertEqual("unknown", result["state"])
        self.assertEqual(("unknown_outcome", "after_reconcile"), (result["failure_code"], result["retry"]))
        self.assertEqual("unknown", world.store.get("client-a", "release", "release-1")["state"])
        self.assertTrue(world.recovery.switches_locked("client-a", "run-a", "solo"))

    def test_a_failed_restore_escalates_once_locks_switches_and_refuses_a_second_attempt(self):
        world = World(self, http=failed_read())
        first = world.restore()
        self.assertEqual("failed", first["state"])
        self.assertEqual(1, len(world.owner_texts()))
        text = world.owner_texts()[0]
        self.assertIn("did not verify", text)
        self.assertIn("campaign agent is fixing it", text)
        self.assertEqual([], world.alert_events())
        self.assertTrue(world.recovery.switches_locked("client-a", "run-a", "solo"))
        self.assertFalse(world.recovery.switches_locked("client-a", "run-a", "main"))

        second = world.restore(command_id="command-2", request_key="request-2")
        self.assert_refused(second, "conflict")
        self.assertEqual(1, len(world.owner_texts()), "escalated once, never repeated")
        self.assertEqual(2, len(world.skill06.handled), "nothing was sent again")

        self.assertTrue(world.recovery.clear_restore_lock("client-a", "run-a", "solo"))
        self.assertFalse(world.recovery.clear_restore_lock("client-a", "run-a", "solo"))
        self.assertFalse(world.recovery.switches_locked("client-a", "run-a", "solo"))
        self.assertFalse(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))

    def test_a_release_left_applied_is_verified_without_sending_the_installer_again(self):
        world = World(self, pre_applied=True)
        result = world.restore()
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([], world.skill06.handled, "read back before anything is sent again")
        release = world.store.get("client-a", "release", "release-1")
        self.assertEqual(("restored", 3), (release["state"], release["revision"]))

    def test_a_bot_check_waits_for_the_owners_own_word_and_locks_nothing(self):
        says = "I opened https://www.example.com/solo in a private browser window and saw version A of solo there, the same as its preview."
        world = World(self, http=BOT_CHECK)
        first = world.restore()
        self.assertEqual(("refused", "unavailable", "after_owner"), (first["state"], first["failure_code"], first["retry"]), first)
        self.assertEqual({"plan": says}, first["details"])
        self.assertIn("action page.restore", first["recovery_action"])
        self.assertFalse(world.recovery.switches_locked("client-a", "run-a", "solo"))
        self.assertEqual([], world.owner_texts())
        self.assertEqual("applied", world.store.get("client-a", "release", "release-1")["state"])
        world.plant_approval(approval_id="approval-2", plan=says)
        done = world.restore(command_id="command-2", request_key="request-2", approval_refs=["approval-2"])
        self.assertEqual("done", done["state"], done)
        self.assertIsNone(done["details"]["read_back_at"])
        self.assertTrue(done["details"]["seen_by_owner_at"])
        self.assertIn("The owner saw it", done["message"])
        self.assertNotIn("reads back", done["message"])
        kept = world.evidence(done)
        self.assertEqual((None, done["details"]["seen_by_owner_at"], False), (kept["read_back_at"], kept["seen_by_owner_at"], kept["checks"]["content"]))
        self.assertEqual("restored", world.store.get("client-a", "release", "release-1")["state"])

    def test_the_owners_word_never_stands_in_for_a_missing_or_another_page(self):
        says = "I opened https://www.example.com/solo in a private browser window and saw version A of solo there, the same as its preview."
        for label, answer in (("404", {**failed_read(), "status": 404}), ("403 without a bot check", {**failed_read(), "status": 403}),
                              ("another page", ok_read(body="<p>another page</p>")), ("no answer", {**failed_read(), "status": None})):
            with self.subTest(label):
                world = World(self, http=answer)
                world.plant_approval(plan=says)
                self.assertEqual("failed", world.restore()["state"])
                self.assertTrue(world.recovery.switches_locked("client-a", "run-a", "solo"))

    def test_only_cloudflares_own_mark_is_a_bot_check(self):
        for module in (recovery, finish):
            for headers, expected in (({"cf-mitigated": "challenge"}, True), ({}, False), ({"Server": "cloudflare"}, False)):
                sent = Message()
                for name, value in headers.items():
                    sent[name] = value
                refused = urllib.error.HTTPError("https://www.example.com/solo", 403, "Forbidden", sent, io.BytesIO(b""))
                with self.subTest(module=module.__name__, headers=headers), mock.patch("urllib.request.urlopen", side_effect=refused):
                    read = module._http_get("https://www.example.com/solo")
                    self.assertEqual((False, 403, expected), (read["ok"], read["status"], read["bot_check"]))

    def test_readback_uses_the_fetch_it_was_given(self):
        world = World(self)
        world.recovery = recovery.Recovery(
            world.store, world.host, authority=world.authority, skill06=world.skill06, history=world.history,
            stage_reporter=world.reporter, now=world.clock, fetch=world.http)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("opened the web itself")) as urlopen:
            result = world.restore()
            world.checks()
        urlopen.assert_not_called()  # the plain read turns any exception into a reading, so ask the patch
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["https://www.example.com/solo"] * 2, world.http.calls, "the restore, then the page check")
        self.assertIs(recovery._http_get, recovery.Recovery(world.store, world.host).http_get, "the default is unchanged")

    def test_an_unresolvable_evidence_write_does_not_declare_success(self):
        world = World(self)

        def refuse_keep(client_id, run_id, path, content):
            raise NotAuthorized("cannot write the evidence here")

        world.host.keep_file = refuse_keep
        result = world.restore()
        self.assertEqual("failed", result["state"])
        self.assertEqual("check_failed", result["failure_code"])
        self.assertEqual("unknown", world.store.get("client-a", "release", "release-1")["state"])
        self.assertEqual(1, len(world.owner_texts()))


# ---- F46-A4: the four named alerts -------------------------------------------------------------------
class AlertCase(unittest.TestCase):
    def assert_alert(self, world, repeat_key, state, alert_kind, page_key):
        stored = world.store.get("client-a", "alert", f"run-a:{repeat_key}")
        self.assertIsNotNone(stored, repeat_key)
        body = records.check_shape("alert", stored["body"])
        self.assertEqual((state, alert_kind, page_key, repeat_key),
                         (body["state"], body["alert_kind"], body["page_key"], body["repeat_key"]))
        self.assertEqual("alert", stored["kind"])
        self.assertEqual("run-a", stored["run_id"])
        return stored

    def assert_alert_events(self, world, expected_states):
        events = world.alert_events()
        self.assertEqual(sorted(expected_states), sorted(event["body"]["alert"]["state"] for event in events))
        for event in events:
            records.check("named_event", event)
            records.check_shape("alert", event["body"]["alert"])


class TestSettings(unittest.TestCase):
    def test_the_starting_values_are_one_settings_file(self):
        loaded = recovery._load_settings()
        self.assertEqual({"failures": 3, "of_last": 5}, loaded["page_error_spike"])
        self.assertEqual({"minutes_without_tracking_event": 60}, loaded["tracking_stopped"])
        self.assertEqual({"seconds": 4, "checks_in_a_row": 3}, loaded["slow_page"])
        self.assertEqual({"checks_in_a_row": 2}, loaded["disconnected"])
        self.assertEqual({"minutes": 30}, loaded["stuck_stage"])
        raw = json.loads(recovery.SETTINGS_FILE.read_text(encoding="utf-8"))
        self.assertEqual(loaded, raw)
        with self.assertRaises(ValueError):
            recovery._load_settings({"page_error_spike": {"failures": 3}})


class TestPageAlerts(AlertCase):
    def test_page_error_spike_fires_on_three_of_the_last_five_and_not_before(self):
        reads = [failed_read(), ok_read(), failed_read(), ok_read(), failed_read(), ok_read()]
        world = World(self, http=reads)
        for number in range(4):
            self.assertEqual([], world.checks(), f"check {number + 1}")
            self.assertIsNone(world.alert("page_error_spike:solo"))
        changed = world.checks()  # fifth check fails: 3 failures of the last 5
        self.assertEqual(["page_error_spike"], [record["body"]["alert_kind"] for record in changed])
        self.assert_alert(world, "page_error_spike:solo", "open", "page_error_spike", "solo")
        self.assert_alert_events(world, ["open"])
        self.assertEqual(1, len(world.owner_texts()))
        self.assertEqual("open", world.alert("page_error_spike:solo")["state"])
        changed = world.checks()  # sixth check passes: 2 failures of the last 5
        self.assertEqual(["recovered"], [record["body"]["state"] for record in changed])
        self.assert_alert(world, "page_error_spike:solo", "recovered", "page_error_spike", "solo")
        self.assert_alert_events(world, ["open", "recovered"])
        self.assertEqual(2, len(world.owner_texts()))
        self.assertEqual([], world.checks())
        self.assert_alert_events(world, ["open", "recovered"])

    def test_a_bot_check_is_neither_a_failed_load_nor_a_recovery(self):
        world = World(self, http=BOT_CHECK)
        for _ in range(4):
            self.assertEqual([], world.checks())
        self.assertFalse(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))
        world = World(self, http=[failed_read()] * 3 + [BOT_CHECK])
        for _ in range(3):
            world.checks()
        self.assertEqual([], world.checks())
        self.assertEqual("open", world.alert("page_error_spike:solo")["state"], "a page nobody can read has not recovered")

    def test_a_page_that_fails_to_load_counts_as_a_failure(self):
        unreachable = {"ok": False, "status": None, "seconds": None, "body": "", "error": "TimeoutError"}
        world = World(self, http=[unreachable, unreachable, unreachable])
        self.assertEqual([], world.checks())
        self.assertEqual([], world.checks())
        changed = world.checks()
        self.assertEqual(["page_error_spike"], [record["body"]["alert_kind"] for record in changed])

    def test_slow_page_fires_after_three_checks_in_a_row_over_four_seconds(self):
        world = World(self, http=[ok_read(seconds=4.1), ok_read(seconds=4.2), ok_read(seconds=3.9),
                                  ok_read(seconds=4.1), ok_read(seconds=4.1), ok_read(seconds=4.1)])
        for _ in range(5):
            self.assertEqual([], world.checks())
            self.assertIsNone(world.alert("slow_page:solo"))
        changed = world.checks()
        self.assertEqual(["slow_page"], [record["body"]["alert_kind"] for record in changed])
        body = self.assert_alert(world, "slow_page:solo", "open", "slow_page", "solo")["body"]
        self.assertIn("4", body["line"])
        self.assertIn("3", body["line"])
        self.assertEqual(1, len(world.owner_texts()))

        world.http.set(ok_read(seconds=4.0))
        changed = world.checks()
        self.assertEqual(["recovered"], [record["body"]["state"] for record in changed])
        self.assertEqual(2, len(world.owner_texts()))

    def test_four_seconds_exactly_is_not_slow(self):
        world = World(self, http=[ok_read(seconds=4.0), ok_read(seconds=4.0), ok_read(seconds=4.0)])
        for _ in range(3):
            world.checks()
        self.assertIsNone(world.alert("slow_page:solo"))

    def test_an_alert_fires_once_per_episode_and_records_open_acknowledged_and_recovered(self):
        world = World(self, http=[ok_read(seconds=4.5)])
        for _ in range(3):
            world.checks()
        self.assert_alert(world, "slow_page:solo", "open", "slow_page", "solo")
        first_seen = world.alert("slow_page:solo")["first_seen_at"]
        world.clock.forward(60)
        self.assertEqual([], world.checks(), "no repeat while open")
        self.assertEqual([], world.checks())
        self.assertEqual(1, len(world.owner_texts()), "escalated once per episode")
        self.assertEqual(1, len(world.alert_events()))
        body = world.alert("slow_page:solo")
        self.assertEqual(("open", first_seen, records.time_text(world.clock())),
                         (body["state"], body["first_seen_at"], body["last_seen_at"]))

        acknowledged = world.recovery.acknowledge("client-a", "run-a", "slow_page:solo")
        self.assertEqual("acknowledged", acknowledged["state"])
        self.assertEqual("acknowledged", world.alert("slow_page:solo")["state"])
        self.assert_alert_events(world, ["open", "acknowledged"])
        again = world.recovery.acknowledge("client-a", "run-a", "slow_page:solo")
        self.assertEqual("acknowledged", again["state"])
        self.assertEqual(2, len(world.alert_events()), "acknowledging twice sends nothing more")
        self.assertEqual(1, len(world.owner_texts()), "acknowledging sends no owner message")
        self.assertEqual([], world.checks(), "still firing while acknowledged: no repeat")
        self.assertEqual("acknowledged", world.alert("slow_page:solo")["state"])

        world.http.set(ok_read(seconds=0.5))
        changed = world.checks()
        self.assertEqual(["recovered"], [record["body"]["state"] for record in changed])
        self.assert_alert(world, "slow_page:solo", "recovered", "slow_page", "solo")
        self.assert_alert_events(world, ["open", "acknowledged", "recovered"])
        self.assertEqual(2, len(world.owner_texts()), "recovery confirmed once")
        self.assertIn("Recovery confirmed", world.owner_texts()[1])
        self.assertEqual([], world.checks())
        self.assert_alert_events(world, ["open", "acknowledged", "recovered"])
        self.assertEqual(2, len(world.owner_texts()))
        self.assertEqual([], world.recovery.open_alerts("client-a", "run-a"))
        self.assertIsNone(world.recovery.acknowledge("client-a", "run-a", "slow_page:solo"))

    def test_a_new_episode_after_recovery_fires_and_escalates_with_a_new_key(self):
        world = World(self, http=[ok_read(seconds=4.5)])
        for _ in range(3):
            world.checks()
        world.http.set(ok_read(seconds=0.2))
        world.checks()
        self.assertEqual("recovered", world.alert("slow_page:solo")["state"])
        self.assertEqual(2, len(world.owner_texts()))

        world.http.set(ok_read(seconds=4.5))
        for _ in range(3):
            world.checks()
        self.assertEqual("open", world.alert("slow_page:solo")["state"])
        self.assert_alert_events(world, ["open", "recovered", "open"])
        event_ids = [event["event_id"] for event in world.alert_events()]
        self.assertEqual(3, len(set(event_ids)), "each state change of each episode has its own event id")
        self.assertEqual(3, len(world.owner_texts()), "each episode escalates once")
        ids = [record["body"]["state"] for record in world.recovery.open_alerts("client-a", "run-a")]
        self.assertEqual(["open"], ids)

    def test_an_open_alert_freezes_winner_decisions_for_its_page_only(self):
        world = World(self, http=[ok_read(seconds=4.5)])
        for _ in range(3):
            world.checks()
        self.assertTrue(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))
        self.assertFalse(world.recovery.winner_decisions_frozen("client-a", "run-a", "main"))
        world.http.set(ok_read(seconds=0.2))
        world.checks()
        self.assertFalse(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))

    def test_a_run_wide_alert_freezes_every_page_until_recovered(self):
        world = World(self, tracking_reader=lambda client_id, run_id, now: {
            "arrivals": [records.time_text(now - timedelta(minutes=5))], "tracking_events": []})
        changed = world.checks()
        self.assertEqual(["tracking_stopped"], [record["body"]["alert_kind"] for record in changed])
        self.assertTrue(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))
        self.assertTrue(world.recovery.winner_decisions_frozen("client-a", "run-a", "main"))
        world.tracking_reader = lambda client_id, run_id, now: {
            "arrivals": [records.time_text(now - timedelta(minutes=5))],
            "tracking_events": [records.time_text(now - timedelta(minutes=5))]}
        world.recovery.tracking_reader = world.tracking_reader
        world.checks()
        self.assertFalse(world.recovery.winner_decisions_frozen("client-a", "run-a", "solo"))


class TestTrackingStoppedAlert(AlertCase):
    def test_arrivals_with_no_tracking_event_for_sixty_minutes_fires(self):
        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T14:25:00Z"))
        changed = world.checks()
        self.assertEqual(["tracking_stopped"], [record["body"]["alert_kind"] for record in changed])
        body = self.assert_alert(world, "tracking_stopped", "open", "tracking_stopped", None)["body"]
        self.assertIn("60 minutes", body["line"])
        self.assertIn("Visits or sign-ups are still arriving", body["line"])
        self.assert_alert_events(world, ["open"])
        self.assertEqual(1, len(world.owner_texts()))

    def test_a_tracking_event_within_the_hour_means_tracking_has_not_stopped(self):
        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T14:25:00Z"))
        world.store.put("assignment_outcome", outcome_line(2, "exposure", "2026-12-22T14:00:00Z"))
        self.assertEqual([], world.checks())
        self.assertIsNone(world.alert("tracking_stopped"))
        self.assertEqual([], world.owner_texts())

    def test_without_recent_arrivals_a_quiet_page_is_not_this_alert(self):
        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T12:00:00Z"))
        self.assertEqual([], world.checks())
        self.assertIsNone(world.alert("tracking_stopped"))

    def test_the_sixty_minute_boundary(self):
        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T14:25:00Z"))
        world.store.put("assignment_outcome", outcome_line(2, "exposure", "2026-12-22T13:30:01Z"))
        self.assertEqual([], world.checks(), "59 minutes 59 seconds: still recorded inside the hour")

        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T14:25:00Z"))
        world.store.put("assignment_outcome", outcome_line(2, "exposure", "2026-12-22T13:30:00Z"))
        changed = world.checks()
        self.assertEqual(["tracking_stopped"], [record["body"]["alert_kind"] for record in changed])

    def test_test_environment_lines_are_not_counted(self):
        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T14:25:00Z", environment="test"))
        world.store.put("assignment_outcome", outcome_line(2, "exposure", "2026-12-22T14:25:00Z", environment="test"))
        self.assertEqual([], world.checks())
        self.assertIsNone(world.alert("tracking_stopped"))

    def test_tracking_recovers_once_when_events_arrive_again(self):
        world = World(self)
        world.store.put("assignment_outcome", outcome_line(1, "assignment", "2026-12-22T14:25:00Z"))
        world.checks()
        world.store.put("assignment_outcome", outcome_line(2, "exposure", "2026-12-22T14:29:00Z"))
        changed = world.checks()
        self.assertEqual(["recovered"], [record["body"]["state"] for record in changed])
        self.assert_alert_events(world, ["open", "recovered"])
        self.assertEqual(2, len(world.owner_texts()))


class TestDisconnectedAlert(AlertCase):
    def test_an_ad_account_blocked_on_two_checks_in_a_row_fires(self):
        access = FakeAccess(access_report([op("ads.launch", "blocked"), op("page.publish", "available")]))
        world = World(self, access=access)
        self.assertEqual([], world.checks())
        self.assertIsNone(world.alert("ad_account_disconnected"))
        changed = world.checks()
        self.assertEqual(["ad_account_disconnected"], [record["body"]["alert_kind"] for record in changed])
        body = self.assert_alert(world, "ad_account_disconnected", "open", "ad_account_disconnected", None)["body"]
        self.assertIn("2 checks in a row", body["line"])
        self.assertEqual([("client-a", "binding-a")], access.calls[:1])
        self.assert_alert_events(world, ["open"])

    def test_a_stale_operation_counts_and_an_available_check_breaks_the_run(self):
        report = [access_report([op("ads.read_delivery", "stale")])]
        access = FakeAccess(lambda client_id, binding_id: report[0])
        world = World(self, access=access)
        self.assertEqual([], world.checks())
        report[0] = access_report([op("ads.read_delivery", "available")])
        self.assertEqual([], world.checks())
        report[0] = access_report([op("ads.read_delivery", "blocked")])
        self.assertEqual([], world.checks(), "one blocked check after a good one is not two in a row")
        changed = world.checks()
        self.assertEqual(["ad_account_disconnected"], [record["body"]["alert_kind"] for record in changed])

    def test_a_required_integration_blocked_or_stale_on_two_checks_fires_its_own_alert(self):
        access = FakeAccess(access_report([op("ads.launch", "available"), op("records.write", "stale")]))
        world = World(self, access=access)
        self.assertEqual([], world.checks())
        changed = world.checks()
        self.assertEqual(["integration_disconnected"], [record["body"]["alert_kind"] for record in changed])
        self.assertIsNone(world.alert("ad_account_disconnected"))
        self.assert_alert(world, "integration_disconnected", "open", "integration_disconnected", None)

    def test_an_unknown_capability_check_is_neither_blocked_nor_stale(self):
        access = FakeAccess(None)
        world = World(self, access=access)
        self.assertEqual([], world.checks())
        self.assertEqual([], world.checks())
        self.assertIsNone(world.alert("ad_account_disconnected"))
        self.assertIsNone(world.alert("integration_disconnected"))

    def test_without_a_binding_the_capability_report_is_unknown(self):
        access = FakeAccess(access_report([op("ads.launch", "blocked")]))
        world = World(self, access=access, with_binding=False)
        self.assertEqual([], world.checks())
        self.assertEqual([], world.checks())
        self.assertEqual([], access.calls)
        self.assertIsNone(world.alert("ad_account_disconnected"))

    def test_the_disconnected_alert_recovers_when_capability_is_back(self):
        report = [access_report([op("ads.launch", "blocked")])]
        access = FakeAccess(lambda client_id, binding_id: report[0])
        world = World(self, access=access)
        world.checks()
        world.checks()
        self.assertEqual("open", world.alert("ad_account_disconnected")["state"])
        report[0] = access_report([op("ads.launch", "available")])
        changed = world.checks()
        self.assertEqual(["recovered"], [record["body"]["state"] for record in changed])
        self.assert_alert_events(world, ["open", "recovered"])
        self.assertEqual(2, len(world.owner_texts()))


class TestAlertScopeAndClients(AlertCase):
    def test_another_client_never_sees_or_recovers_this_clients_alert(self):
        world = World(self, http=[ok_read(seconds=4.5)])
        for _ in range(3):
            world.checks()
        self.assertEqual("open", world.alert("slow_page:solo")["state"])
        self.assertEqual([], world.recovery.open_alerts("client-b", "run-a"))
        self.assertIsNone(world.recovery.run_checks("client-b", "run-a"))
        with self.assertRaises(NoClient):
            world.recovery.open_alerts("", "run-a")
        with self.assertRaises(NoClient):
            world.recovery.run_checks(None, "run-a")
        with self.assertRaises(NoClient):
            world.recovery.acknowledge("", "run-a", "slow_page:solo")
        self.assertEqual("open", world.alert("slow_page:solo")["state"])

    def test_open_alerts_returns_open_and_acknowledged_only(self):
        world = World(self, http=[ok_read(seconds=4.5)])
        for _ in range(3):
            world.checks()
        world.checks()
        world.checks()
        self.assertEqual(1, len(world.recovery.open_alerts("client-a", "run-a")))
        world.recovery.acknowledge("client-a", "run-a", "slow_page:solo")
        self.assertEqual(["acknowledged"],
                         [record["body"]["state"] for record in world.recovery.open_alerts("client-a", "run-a")])
        world.http.set(ok_read(seconds=0.2))
        world.checks()
        self.assertEqual([], world.recovery.open_alerts("client-a", "run-a"))


# ---- F46-A5: the 30-minute stuck-stage check ---------------------------------------------------------
class TestStuckStageCheck(unittest.TestCase):
    """F46-A5: one failed event for a stage whose work order nobody started, one working event when repaired."""

    def setUp(self):
        self.world = World(self)
        self.orders = stand_ins.WorkOrdersStandIn(self.world.store, stage_reporter=self.world.reporter, now=self.world.clock)

    def queue(self, step="page.words", *, doer="agent", department="web-development", origin={"door": "chat"},
              campaign=None):
        return self.orders.queue_step(campaign or self.world.store.get("client-a", "campaign", "run-a"), step,
                                      "page.build", {"page_key": "solo"}, doer=doer, department=department,
                                      origin=origin)

    def failed_events(self):
        return [event for event in self.world.step_events() if event.get("state") == "failed"]

    def fixed_events(self):
        return [event for event in self.world.step_events() if str(event.get("line", "")).startswith("Fixed: ")]

    def test_nobody_starting_within_thirty_minutes_sends_one_failed_and_one_working_event(self):
        job = self.queue()
        self.world.clock.forward(29 * 60 + 59)
        self.assertEqual([], self.world.checks(), "not yet thirty minutes")
        self.assertEqual([], self.world.step_events())
        self.world.clock.forward(1)
        self.world.checks()
        events = self.failed_events()
        self.assertEqual(1, len(events))
        event = events[0]
        records.check("step_event", event)
        self.assertEqual(("page.words", "failed", "No one picked this up", "pages", "failed"),
                         (event["step"], event["state"], event["line"], event["stage"], event["stage_state"]))
        self.assertEqual("stuck:run-a:pages:1", event["event_id"])
        self.assertEqual(job["job_id"], self.world.recovery.store.get("client-a", recovery.KIND_STAGE_WATCH, "run-a:pages")["body"]["job_id"])
        self.assertEqual(1, len(self.world.owner_texts()), "the stuck stage is said to the owner once")

        self.assertEqual([], self.world.checks(), "still stuck: no second event")
        self.assertEqual([], self.world.checks())
        self.assertEqual(1, len(self.failed_events()))

        claimed = self.world.store.claim_job("client-a", "runner-1", 3600)
        self.assertEqual(job["job_id"], claimed["job_id"])
        self.world.checks()
        fixed = self.fixed_events()
        self.assertEqual(1, len(fixed))
        event = fixed[0]
        records.check("step_event", event)
        self.assertEqual(("page.words", "now", "pages", "working"),
                         (event["step"], event["state"], event["stage"], event["stage_state"]))
        self.assertTrue(event["line"].startswith("Fixed: "))
        self.assertIn("page.words", event["line"])
        self.assertEqual("fixed:run-a:pages:1", event["event_id"])
        self.assertEqual([], self.world.checks())
        self.assertEqual([], self.world.checks())
        self.assertEqual(1, len(self.fixed_events()), "the Fixed event is sent once per episode")

    def test_a_repaired_stage_whose_job_finished_says_what_fixed_it(self):
        job = self.queue()
        self.world.clock.forward(30 * 60)
        self.world.checks()
        self.assertEqual(1, len(self.failed_events()))
        self.world.store.claim_job("client-a", "runner-1", 3600)
        self.world.store.finish_job("client-a", job["job_id"], "runner-1", "done", result_ref="runs/run-a/result.json")
        self.world.checks()
        fixed = self.fixed_events()
        self.assertEqual(1, len(fixed))
        self.assertEqual("Fixed: the work order for page.words finished.", fixed[0]["line"])
        self.assertEqual("working", fixed[0]["stage_state"])

    def test_a_new_episode_after_repair_gets_its_own_pair_of_events(self):
        first_job = self.queue()
        self.world.clock.forward(30 * 60)
        self.world.checks()
        self.assertEqual(1, len(self.failed_events()))
        self.assertEqual(0, len(self.fixed_events()))
        self.world.store.claim_job("client-a", "runner-1", 3600)
        self.world.checks()
        self.assertEqual(1, len(self.failed_events()))
        self.assertEqual(1, len(self.fixed_events()))
        self.world.store.finish_job("client-a", first_job["job_id"], "runner-1", "done",
                                    result_ref="runs/run-a/first.json")
        second = self.queue(step="page.install")
        self.world.clock.forward(30 * 60)
        self.world.checks()
        events = self.failed_events()
        self.assertEqual(2, len(events))
        self.assertEqual("stuck:run-a:pages:2", events[1]["event_id"])
        self.assertEqual("page.install", events[1]["step"])
        self.world.store.claim_job("client-a", "runner-2", 3600)
        self.world.checks()
        fixed = self.fixed_events()
        self.assertEqual(2, len(fixed))
        self.assertEqual("fixed:run-a:pages:2", fixed[1]["event_id"])
        self.assertNotEqual(first_job["job_id"], second["job_id"])

    def test_a_job_not_yet_thirty_minutes_old_never_fires(self):
        self.queue()
        self.world.clock.forward(29 * 60)
        self.world.checks()
        self.assertEqual([], self.world.step_events())

    def test_a_no_model_job_is_not_a_work_order(self):
        self.queue(doer="no_model", department=None)
        self.world.clock.forward(31 * 60)
        self.world.checks()
        self.assertEqual([], self.world.step_events())

    def test_a_job_with_no_department_or_an_app_door_is_not_a_work_order(self):
        self.queue(department=None)
        self.queue(step="page.install", origin={"door": "app"})
        self.world.clock.forward(31 * 60)
        self.world.checks()
        self.assertEqual([], self.world.step_events())

    def test_no_stuck_event_when_the_mode_is_drive_it_myself(self):
        world = World(self, campaign_changes={"working_mode": "drive_it_myself"})
        world.orders = stand_ins.WorkOrdersStandIn(world.store, stage_reporter=world.reporter, now=world.clock)
        campaign = world.store.get("client-a", "campaign", "run-a")
        world.orders.queue_step(campaign, "page.words", "page.build", {"page_key": "solo"}, doer="agent",
                                department="web-development", origin={"door": "chat"})
        world.clock.forward(31 * 60)
        world.checks()
        self.assertEqual([], [event for event in world.step_events() if event.get("state") == "failed"])

    def test_a_started_or_failed_job_in_the_stage_keeps_the_card_out_of_no_one_picked_this_up(self):
        first = self.queue(step="page.words")
        second = self.queue(step="page.install")
        self.world.clock.forward(31 * 60)
        self.world.store.claim_job("client-a", "runner-1", 3600)
        self.world.checks()
        self.assertEqual([], self.failed_events(), "the stage has started work")
        self.assertEqual([], self.fixed_events())

    def test_the_stuck_step_events_are_only_for_the_tested_campaign(self):
        self.queue()
        self.world.clock.forward(31 * 60)
        self.world.checks()
        self.assertEqual(["run-a"], [event["run_id"] for event in self.world.step_events()])
        self.assertEqual("client-a", self.world.step_events()[0]["client_id"])


if __name__ == "__main__":
    unittest.main()
