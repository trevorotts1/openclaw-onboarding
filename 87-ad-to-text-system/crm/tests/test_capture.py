"""The record producer against a fake CRM and a fixture board. Invented data, no network."""
import contextlib
import io
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

# crm.templates is its own unit; these tests need both.
if importlib.util.find_spec("crm.templates") is None:
    raise unittest.SkipTest("crm.templates is not installed yet")

from crm import capture, principal_binding, registry, skill44, templates
from crm import plan as plan_module
from crm.managed import ManagedClient
from crm.journal import InstallationBlocked, digest
from crm.plan import FOLDER, identity, install_plan

LOC, PROVIDER = "locsample", "providersample"
ORIGIN = "https://app.gohighlevel.com"
PIN = "a" * 64
PROFILE = {
    "companyName": "Sample Studio", "locationName": "Sample Account", "ownerSubject": "owner@example.test",
    "ownerChatId": "1000", "domain": "site.example.test", "lines": ["+12025550126"], "calendars": [],
    "publicBase": "https://register.example.test/api/ad-to-text", "pilotOnly": True,
    "pilotContactIds": ["contactsample"], "commandOrigin": "https://board.example.test", "tenantId": "tenant",
    "companyId": "company", "installationId": "install", "locationId": LOC, "workspaceId": "desk",
    "permissionRevision": "grant-one",
}
CAMPAIGN = {
    "offer": "Free garden plan", "reply": "How can I help?", "voice": "warm", "objection": "gentle",
    "owner": "Jordan Lee", "backupOwner": "Sam Poe", "founder": "Jordan Lee",
    "facts": "A thirty minute visit to plan a small garden.", "goal": "guide", "nextStep": "Offer a visit.",
    "line": "+12025550126", "domain": "site.example.test", "path": "/garden",
}
ANSWERS = {"appOrigin": ORIGIN, "noOtherAutoReplies": True, "onlyRoute": True, "ownerUserId": "usersample",
           "workingHours": {"mon": ["09:00", "17:00"]}, "guardCredentialSha256": PIN}


class Crm:
    """Both CRM doors: the location key (public) and the signed-in session (managed)."""

    def __init__(self):
        self.calls, self.fail, self.session_down = [], {}, False
        self.tags = [{"name": "ats-priority-ab1u"}]
        self.calendar = {}  # changes to the calendar reply
        self.fields = [{"id": "fieldsample", "name": "Garden size", "fieldKey": "contact.garden_size"}]
        self.sample = [{"id": "sampleflow", "name": capture.SAMPLE, "locationId": LOC, "deleted": False}]

    # public
    def open(self, request, timeout=None):
        url = urlsplit(request.full_url)
        self.calls.append((request.get_method(), url.path))
        for part, status in self.fail.items():
            if part in url.path:
                raise HTTPError(request.full_url, status, "failed", {}, io.BytesIO(b""))
        if url.path == f"/locations/{LOC}":
            body = {"location": {"id": LOC, "name": "Sample Account", "companyId": PROVIDER,
                                 "timezone": "America/New_York"}}
        elif url.path.endswith("/tags"):
            body = {"tags": self.tags}
        elif url.path.endswith("/customFields"):
            body = {"customFields": self.fields}
        elif url.path == "/opportunities/pipelines":
            body = {"pipelines": [{"name": "Sales", "stages": [{"name": "Interested"}]}]}
        elif url.path == "/calendars/calsample":
            body = {"calendar": {"id": "calsample", "locationId": LOC, "isActive": True,
                                 "widgetSlug": "garden", "slotDuration": 30,
                                 **self.calendar}}
        else:
            raise AssertionError("unexpected path " + url.path)
        return contextlib.closing(io.BytesIO(json.dumps(body).encode()))

    # managed
    def request(self, method, path, body=None):
        self.calls.append((method, path))
        url = urlsplit(path)
        if self.session_down:
            return {"_error": True}
        if url.path.endswith("/trigger"):
            return [{"workflow_id": "sampleflow", "location_id": LOC, "masterType": "highlevel",
                     "type": "customer_reply", "active": False, "deleted": False,
                     "actions": [{"workflow_id": "sampleflow", "type": "add_to_workflow"}],
                     "conditions": [skill44.TRIGGER["conditions"][0],
                                    dict(skill44.TRIGGER["conditions"][1], value=["garden"])]}]
        kind = parse_qs(url.query)["type"][0]
        rows = self.sample if kind == "workflow" else [
            {"id": "foldersample", "name": FOLDER, "locationId": LOC, "type": "directory", "deleted": False}]
        return {"rows": rows, "count": len(rows)}

    def engine(self):
        transport = SimpleNamespace(request=self.request, get_token=lambda: "none")

        def refuse(*_a, **_k):
            raise AssertionError("a managed write method was reached")

        row = {"id": "sampleflow", "locationId": LOC, "companyId": PROVIDER, "status": "draft", "deleted": False,
               "version": 1, "workflowData": {"templates": [{
                   "type": "update_conversation_ai_status", "workflowsActionType": "INTERNAL",
                   "attributes": {"assignedEmployeeId": "botsample", "status": "active",
                                  "type": "update_conversation_ai_status", "__customInputs__": {}}}]}}
        operator = SimpleNamespace(transport=transport, create_folder=refuse, put_workflow=refuse,
                                   create_trigger=refuse, create_workflow=refuse,
                                   get_workflow=lambda _id: SimpleNamespace(ok=True, data=row))
        paths = SimpleNamespace(folder=lambda loc: f"/workflow/{loc}",
                                trigger_create=lambda loc: f"/workflow/{loc}/trigger")
        return (SimpleNamespace(InternalAdapter=lambda _loc: operator), paths, None, None, None, None, None)


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.registry = self.directory("registry")
        self.registration = self.directory("registration")
        self.profile = dict(PROFILE)
        self.campaign = dict(CAMPAIGN)
        self.answers = dict(ANSWERS)
        self.crm = Crm()
        self.grant = 7200
        self.private("registration/provision-fields.json", {
            "ownerEvidenceDir": str(self.directory("evidence")), "pilotBoardDir": str(self.directory("pilot"))})
        env = {"GOHIGHLEVEL_LOCATION_ID": LOC, "GOHIGHLEVEL_API_KEY": "sample-only",
               "AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard",
               "AD_TO_TEXT_CRM_PERMISSION_REVISION": "grant-one",
               "AD_TO_TEXT_SKILL44_ROOT": str(Path(__file__).resolve().parents[3] / "44-convert-and-flow-operator")}
        engine = self.crm.engine()
        self.addCleanup(patch.stopall)
        for patcher in (
                patch.dict(os.environ, env),
                patch("crm.highlevel.build_opener", lambda *_: self.crm),
                patch.object(capture, "load_engine", lambda: engine),
                patch.object(skill44, "load_engine", lambda: engine),
                patch.object(capture, "verify_host", lambda *_: None),
                patch.object(capture, "from_reviewed",
                             lambda *_: {"schema": "sample-binding", "expiresAt": time.time() + self.grant}),
                patch.object(capture, "reviewed_operator", lambda *_: contextlib.nullcontext()),
                patch.object(principal_binding, "bind_transport", lambda transport, *_a, **_k: transport)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def directory(self, name):
        path = self.root / name
        path.mkdir(mode=0o700)
        return path

    def private(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        return path

    def board(self, campaigns=1):
        path = self.root / "board.db"
        path.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE ats_campaign(id, company, workspace, location, prefix, revision, answers)")
            for number in range(campaigns):
                db.execute("INSERT INTO ats_campaign VALUES (?,?,?,?,?,?,?)",
                           (f"campaign{number}", "company", "desk", LOC, "AB1U", 1, json.dumps(self.campaign)))
        return path

    def run_tool(self, *extra, campaigns=1):
        out = io.StringIO()
        argv = ["--board", str(self.board(campaigns)), "--profile",
                str(self.private("registration/profile-fields.json", self.profile)), "--registry", str(self.registry),
                "--answers", str(self.private("answers.json", self.answers)), *extra]
        with contextlib.redirect_stdout(out):
            code = capture.main(argv)
        return code, out.getvalue()

    def code_for(self, *extra):
        code, text = self.run_tool(*extra)
        self.assertEqual(code, 2, text)
        return text.rsplit("--approve ", 1)[1].strip()

    def records(self):
        return {p.name: p.read_bytes() for p in self.registry.glob("*.json")}

    def saved(self):
        [path] = [p for p in self.registry.glob("*.json") if not p.name.endswith(".approval.json")]
        return registry.private_read(path)["entries"]

    def profile_of(self):
        scope = {"companyId": "company", "workspaceId": "desk", "locationId": LOC, "campaignId": "campaign0",
                 "revision": 1}
        return registry.profile(self.registry, scope, "grant-one")[0]


class FullRunTests(Base):
    def test_full_run_saves_records_and_compiles(self):
        code = self.code_for()
        self.assertEqual(self.records(), {}, "nothing is saved before approval")
        result, text = self.run_tool("--approve", code)
        self.assertEqual(result, 0, text)
        self.assertIn("Still needed before the build", text)
        result, text = self.run_tool("--session")
        self.assertEqual(result, 0, text)
        self.assertIn("COMPILED:", text)
        self.assertIn("(6 steps)", text)
        saved = self.profile_of()
        missing = registry.missing_inputs(saved, goal="guide", phase="publish")
        self.assertEqual([m for m in missing if not m.startswith("pageOperations/")],
                         ["nativeOperations/workflow-published"])  # no click recipe for it ships yet
        self.assertEqual(saved["skill44"]["workflowFolderId"], "foldersample")
        self.assertEqual(saved["guard"]["credentialSha256"], PIN)
        self.assertFalse(saved["guard"]["competingResponder"])
        self.assertTrue(saved["target"]["setupApprovalRef"].startswith("owner-approval:"))

        # A later run without --session keeps the signed-in reads.
        result, text = self.run_tool()
        self.assertEqual(result, 0, text)
        self.assertIn("COMPILED:", text)

    def test_summary_is_plain_and_complete(self):
        _, text = self.run_tool()
        for part in ("Sample Studio", "Sample Account", "https://site.example.test/garden", "+12025550126",
                     "Code word: AB1U", "Approved facts: A thirty minute visit", "Hand over to Jordan Lee",
                     "mon 09:00-17:00", "ats-priority-ab1u", "not researched", "Nothing else auto-replies",
                     "sends nothing and publishes nothing"):
            self.assertIn(part, text)
        for jargon in ("digest", "registry", "schema", "$ATS", PIN):
            self.assertNotIn(jargon, text)
        self.assertIn("assigned to CRM user usersample", text)
        self.assertIn("Attaching the domain makes the saved page reachable at its address", text)
        del self.answers["ownerUserId"]
        _, text = self.run_tool()
        self.assertIn("not assigned to a CRM user", text)

    def test_keywords_are_labelled_by_where_they_came_from(self):
        for given, label, source in (
                (None, "from your campaign wording, not researched", "words from the approved campaign wording"),
                (["garden plan", "small garden", "visit"], "the ones you supplied", "phrases the owner supplied")):
            self.answers["seoKeywords"] = given
            job = capture.job_from_board(self.board(), self.profile)
            plan = install_plan(job, "scope only")
            seo = capture._seo(plan, job, self.answers)
            _, text = self.run_tool()
            with self.subTest(given=given):
                self.assertTrue(seo["keyword_source"].startswith(source))
                self.assertIn(f"Page keywords ({label}", text)

    def test_a_literal_end_step_id_keeps_records_and_refuses(self):
        real = templates._load

        def load(name):
            value = real(name)
            if name == "workflow":
                value["nodes"]["claimedEnd"]["attributes"]["workflow_id"] = ["sample"]
            return value
        with patch.object(templates, "_load", load):
            code = self.code_for()
            result, text = self.run_tool("--approve", code, "--session")
        self.assertEqual(result, 1, text)
        self.assertIn("REFUSED:", text)
        self.assertIn("this workflow only", text)
        self.assertIn("workflowCapture", self.profile_of())

    def test_external_responder_compiles(self):
        self.profile["conversationResponder"] = "openclaw"
        state = self.directory("state")
        installed = {"origin": PROFILE["commandOrigin"], "tenantId": "tenant", "companyId": "company",
                     "installationId": "install", "workspaceId": "desk", "locationId": LOC}
        self.private("state/identity.json", installed)
        self.private("state/installation-responder.json", {
            "schema": "ats.responder-binding.v1", "conversationResponder": "openclaw", "scope": installed})
        del self.answers["guardCredentialSha256"]
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_STATE_DIR": str(state)}):
            code = self.code_for()
            result, text = self.run_tool("--approve", code, "--session")
        self.assertEqual(result, 0, text)
        self.assertIn("(2 steps)", text)
        self.assertNotIn("agentActionCapture", self.profile_of())


class ApprovalTests(Base):
    def test_wrong_code_saves_nothing(self):
        result, text = self.run_tool("--approve", "000000000000")
        self.assertEqual(result, 2)
        self.assertIn("What you approved is not what would be saved", text)
        self.assertEqual(self.records(), {})

    def test_identical_rerun_refreshes_and_a_changed_value_blocks(self):
        code = self.code_for()
        with patch("time.time", return_value=1_000_000.0):
            self.assertEqual(self.run_tool("--approve", code)[0], 0)
        first = self.saved()
        with patch("time.time", return_value=1_000_600.0):
            result, text = self.run_tool()
        self.assertEqual(result, 0, text)
        second = self.saved()
        self.assertEqual({k: v["value"] for k, v in first.items()}, {k: v["value"] for k, v in second.items()})
        self.assertEqual({v["observedAt"] for v in second.values()}, {1_000_600.0})

        before = self.records()
        self.campaign["facts"] += "!"
        result, text = self.run_tool()
        self.assertEqual(result, 2)
        self.assertIn("These changed since you approved:", text)
        self.assertIn("what the assistant says or may do", text)
        self.assertEqual(self.records(), before)
        result, text = self.run_tool("--approve", code)
        self.assertIn("What you approved is not what would be saved", text)
        self.assertEqual(self.records(), before)

        fresh = text.rsplit("--approve ", 1)[1].strip()
        self.assertEqual(self.run_tool("--approve", fresh)[0], 0)
        self.assertIn("visit to plan a small garden.!", self.profile_of()["skill44"]["reviewedPlaybook"]["content"])


class ClockTests(Base):
    """A saved read keeps the time it was really made."""
    START = 1_000_000.0

    def setUp(self):
        super().setUp()
        self.clock = self.START
        patcher = patch("time.time", lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sitting(self):
        code = self.code_for()
        result, text = self.run_tool("--approve", code, "--session")
        self.assertEqual(result, 0, text)

    def at(self, seconds):
        self.clock = self.START + seconds
        result, text = self.run_tool()
        return result, text, self.saved()

    def test_a_rerun_never_makes_an_old_read_look_new(self):
        self.grant = 10 * 86400  # so that only the 24 hour limit is in play
        self.sitting()
        for later in (600, 86_000):
            result, text, saved = self.at(later)
            self.assertEqual(result, 0, text)
            self.assertEqual(saved["install/skill44/-"]["observedAt"], self.START)
            self.assertEqual(saved["install/locationName/-"]["observedAt"], self.clock)  # read again, so new
        result, text, saved = self.at(90_000)
        self.assertEqual(result, 1, text)
        self.assertIn("REFUSED: The workflow folder and sample workflow were last read more than 24 hours ago", text)
        self.assertIn("--session", text)
        for key in capture.SESSION_FIELDS:
            self.assertNotIn(key, saved["install/skill44/-"]["value"])
        result, text = self.run_tool("--session")
        self.assertEqual(result, 0, text)
        self.assertEqual(self.saved()["install/skill44/-"]["observedAt"], self.clock)

    def test_an_expired_signed_in_approval_is_refused(self):
        self.sitting()
        self.assertEqual(self.at(7_199)[0], 0)
        result, text, saved = self.at(7_201)
        self.assertEqual(result, 1, text)
        self.assertIn("The signed-in approval has expired", text)
        self.assertNotIn("workflowFolderId", saved["install/skill44/-"]["value"])

    def test_saved_times_are_when_reading_began(self):
        real = self.crm.open

        def slow(*args, **options):
            self.clock += 100
            return real(*args, **options)

        code = self.code_for()
        self.crm.open, self.clock = slow, self.START
        self.assertEqual(self.run_tool("--approve", code)[0], 0)
        self.assertGreater(self.clock, self.START)
        self.assertEqual({entry["observedAt"] for entry in self.saved().values()}, {self.START})

    def test_an_identical_rerun_keeps_the_approval_time(self):
        code = self.code_for()
        self.assertEqual(self.run_tool("--approve", code)[0], 0)
        self.clock += 600
        self.assertEqual(self.run_tool()[0], 0)
        [approval] = self.registry.glob("*.approval.json")
        self.assertEqual(registry.private_read(approval)["approvedAt"], self.START)


class RefusalTests(Base):
    def refused(self, message, *extra, **options):
        result, text = self.run_tool(*extra, **options)
        self.assertEqual(result, 1, text)
        self.assertIn(message, text)
        self.assertEqual(self.records(), {})

    def test_read_errors_are_never_not_there(self):
        for part, what in ((f"/locations/{LOC}", "the account"), ("/tags", "tags")):
            for status in (404, 500):
                self.crm.fail = {part: status}
                with self.subTest(what=what, status=status):
                    self.refused(f"Could not read {what} from the CRM (status {status}). Nothing was saved.")

    def test_missing_tag(self):
        self.crm.tags = []
        self.refused('The workflow needs tag "ats-priority-ab1u". Create it in the CRM, then run again.')

    def test_a_tag_that_is_deleted_or_from_another_account_is_refused(self):
        name = "ats-priority-ab1u"
        for row in ({"name": name, "locationId": "otherloc"}, {"name": name, "deleted": True},
                    {"name": "another tag", "id": name}):
            self.crm.tags = [row]
            with self.subTest(row=row):
                self.refused(f'The workflow needs tag "{name}".')

    def test_a_bad_calendar_value_is_refused_by_name(self):
        self.campaign.update(goal="book", timeZone="America/New_York", calendarId="calsample",
                             bookingLink="https://book.example.test/widget/bookings/garden")
        for change, message in (({"deleted": True}, "calendar is deleted"),
                                ({"slotDuration": 0}, "appointment length (slotDuration)"),
                                ({"slotDuration": -5}, "appointment length (slotDuration)"),
                                ({"timezone": "America/Chicago"}, "calendar's time zone (America/Chicago)")):
            self.crm.calendar = change
            with self.subTest(change=change):
                self.refused(message)

    def test_session_failures_save_nothing(self):
        code = self.code_for()
        self.crm.session_down = True
        self.refused("Could not read the workflow folder from the CRM", "--approve", code, "--session")
        self.crm.session_down = False
        self.crm.sample = []
        self.refused('Make one switched-off workflow named "ZHC Ad to Text sample"', "--approve", code, "--session")

    def test_grant_revision_mismatch(self):
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_PERMISSION_REVISION": "grant-two"}):
            self.refused("permission grant in this terminal differs")

    def test_more_than_one_campaign(self):
        self.refused("No single saved campaign on this board.", campaigns=2)
        self.refused("No single saved campaign on this board.", campaigns=0)

    def test_guard_credential_and_owner_statements_are_never_filled_in(self):
        self.answers["guardCredentialSha256"] = "pasted-by-mistake"
        _, text = self.run_tool()
        self.assertNotIn("pasted-by-mistake", text)
        self.refused("Never put the password itself there")
        self.answers = dict(ANSWERS, noOtherAutoReplies="yes")
        self.refused("Answer 'noOtherAutoReplies'")
        self.answers = dict(ANSWERS, onlyRoute=False)
        self.refused("Answer 'onlyRoute'")

    def test_missing_guard_digest_shows_the_summary_then_refuses(self):
        del self.answers["guardCredentialSha256"]
        for extra in ((), ("--approve", "000000000000")):
            result, text = self.run_tool(*extra)
            self.assertEqual(result, 1, text)
            for part in ("Please check what will be saved.", "Nothing was saved. Still needed:",
                         "guardCredentialSha256", "authorization.data.token", "LT1, step 8",
                         "filed by permission revision", "after a new grant, run and approve again"):
                self.assertIn(part, text)
            self.assertNotIn("Approve with", text)
            self.assertEqual(self.records(), {})

    def test_everything_missing_is_listed_in_one_run(self):
        self.answers, self.crm.tags, self.crm.sample = {}, [], []
        result, text = self.run_tool("--session")
        self.assertEqual(result, 1, text)
        for part in ("Working hours: not given yet", '"ats-priority-ab1u"', "'appOrigin'", "'noOtherAutoReplies'",
                     "'onlyRoute'", "'workingHours'", "'guardCredentialSha256'", "ZHC Ad to Text sample"):
            self.assertIn(part, text)
        self.assertEqual(self.records(), {})

    def test_lifecycle_records_have_no_recipe_yet(self):
        self.refused("No reviewed click recipe for handoff-active", "--command", "pause", "--command-revision", "2")


class GoalTests(Base):
    """Each goal's records pass the same action check the build runs (inside build)."""

    def records_for(self, **campaign):
        self.campaign.update(campaign)
        job = capture.job_from_board(self.board(), self.profile)
        plan = install_plan(job, "scope only")
        self.missing = []
        facts = capture.crm_facts(capture.ReadOnlyHighLevel(LOC), plan, self.missing)
        return capture.build(job, plan, facts, self.answers, self.missing)

    def test_book(self):
        self.answers.update(calendarRequiredFieldsKnown=True, calendarDepositRulesKnown=True,
                            calendarStaffRoutingKnown=True)
        goal = dict(goal="book", timeZone="America/New_York", calendarId="calsample",
                    bookingLink="https://book.example.test/widget/bookings/garden")
        records = self.records_for(**goal)
        self.assertEqual((records["calendar"]["slotDuration"], self.missing), (30, []))
        del self.answers["calendarDepositRulesKnown"]
        self.records_for(**goal)
        self.assertIn("calendarDepositRulesKnown", " ".join(self.missing))

    def test_qualify_by_field_name_and_id(self):
        goal = dict(goal="qualify", question="How big is it?", qualifyingAnswer="Small", stage="Interested")
        for field, path in (("Garden size", "description"), ("fieldsample", "contactFieldId")):
            records = self.records_for(crmField=field, **goal)
            self.assertEqual(records["agentActionCapture"]["actionBindings"]["fieldPath"], [path])
            self.assertIn(field, records["skill44"]["dependencyManifest"]["custom_fields"])
        self.records_for(crmField="Colour", **goal)
        self.assertIn('The workflow needs field "Colour"', " ".join(self.missing))
        self.records_for(crmField="Garden size", **dict(goal, stage="Gone"))
        self.assertIn('The workflow needs stage "Gone"', " ".join(self.missing))
        self.records_for(crmField="Garden size", **dict(goal, stage="Sales"))  # a pipeline, not a stage
        self.assertIn('The workflow needs stage "Sales"', " ".join(self.missing))
        self.crm.fields = [{**self.crm.fields[0], "locationId": "otherloc"}]
        self.records_for(crmField="Garden size", **goal)
        self.assertIn('The workflow needs field "Garden size"', " ".join(self.missing))

    def test_close_needs_the_owner_workflow(self):
        goal = dict(goal="close", price="10", terms="once", paymentSource="invoice", successEvent="paid")
        self.records_for(**goal)
        self.assertIn("outcomeWorkflowId", " ".join(self.missing))
        self.answers.update(outcomeWorkflowId="paidflow", outcomeWorkflowSendsNothing=True)
        records = self.records_for(**goal)
        self.assertTrue(records["agentActionCapture"]["actionBindings"]["silentOutcome"])
        plan = install_plan(capture.job_from_board(self.board(), self.profile), "scope only")
        self.assertIn("workflow paidflow.", capture.summary(records, plan, self.profile, "0" * 64))


class Reads(dict):
    """A job that remembers which fields were asked for."""

    def __init__(self, *args):
        super().__init__(*args)
        self.seen = set()

    def get(self, key, default=None):
        self.seen.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.seen.add(key)
        return super().__getitem__(key)


class BuildJoinTests(Base):
    """What is captured must be what the install computes and accepts."""

    def build_job(self):
        """The job as Command Center's jobs.ts sends it: the business name, and no leftover answers."""
        keys = ("tenantId", "commandOrigin", "installationId", "permissionRevision", "pilotOnly", "companyName",
                "companyId", "workspaceId", "locationId", "publicBase")
        answers = {k: v for k, v in self.campaign.items() if k not in ("custom", "crmField", "quote")}
        return {**{k: self.profile[k] for k in keys}, "version": "ad-to-text.v1", "campaignId": "campaign0",
                "revision": 1, "prefix": "AB1U", "goal": answers["goal"], "number": answers["line"],
                "answers": answers, "visitScope": "a" * 48, "runId": "run",
                "approvals": {"plan": True, "nativeTranslation": True, "crmWrites": True, "publish": True}}

    def test_prompt_matches_the_build_with_and_without_a_business_name(self):
        self.campaign.update(custom="unused", crmField="unused", quote="unused")
        captured = capture.job_from_board(self.board(), self.profile)
        for named in (True, False):
            build = self.build_job()
            if not named:
                del build["companyName"], captured["companyName"]
            ours, theirs = install_plan(captured, "x"), install_plan(build, "x")
            for key in ("prompt", "knowledgeVersion", "goalFields", "owner", "offer", "prefix"):
                self.assertEqual(digest(ours[key]), digest(theirs[key]), (named, key))

    def test_every_job_field_the_plan_reads_is_captured(self):
        captured = capture.job_from_board(self.board(), self.profile)
        self.assertEqual(captured["companyName"], "Sample Studio")
        build = Reads(self.build_job())
        install_plan(build, "x")
        self.assertEqual({key for key in build.seen if key in build.keys()} - set(captured), set())

    def test_stop_wording_is_what_activation_accepts(self):
        wording = (capture.STOP["stopBotTriggerCondition"], capture.STOP["finalMessage"])
        self.assertEqual(wording, ("The customer refuses, asks to stop or not be texted, says wrong number or wrong "
                                   "person, or writes anything that is not clearly a normal reply about the offer. "
                                   "If unsure, stop and say nothing.", "Got it. I'll stop replying here."))
        self.assertLessEqual({"stop", "not interested", "please stop texting me", "leave me alone", "wrong number",
                              "take me off this list", "opt me out"}, set(capture.STOP["stopBotExamples"]))
        if hasattr(plan_module, "STOP_TRIGGER"):
            self.assertEqual(wording, (plan_module.STOP_TRIGGER, plan_module.CLOSING_MESSAGE))

    def test_saved_setup_passes_the_build_preflight(self):
        code = self.code_for()
        self.assertEqual(self.run_tool("--approve", code, "--session")[0], 0)
        plan = install_plan(self.build_job(), "x")
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_STATE_DIR": str(self.directory("installed"))}):
            client = ManagedClient(identity(plan), self.profile_of())
        client.api.active_number = lambda number, pilot: {"phoneNumber": number}
        client.sms_primary = lambda _plan: "primary"
        self.assertTrue(client.preflight(plan)["goalReady"])
        stop = [a for a in client.profile["agentActionCapture"]["actions"] if a["type"] == "stopBot"]
        self.assertEqual([a["details"]["enabled"] for a in stop], [True])


class ReadOnlyTests(Base):
    def test_only_get_reaches_the_crm(self):
        code = self.code_for()
        self.assertEqual(self.run_tool("--approve", code, "--session")[0], 0)
        self.assertGreater(len(self.crm.calls), 5)
        self.assertEqual({method for method, _ in self.crm.calls}, {"GET"})

    def test_no_write_method_can_be_reached(self):
        api = capture.ReadOnlyHighLevel(LOC)
        for write in (lambda: api.request("POST", "/conversation-ai/agents", body={}),
                      lambda: api.request("DELETE", "/workflows/a"),
                      lambda: api.workflow_status("flow", "published"),
                      lambda: api.workflow("PUT", "/workflows/a", {})):
            with self.assertRaisesRegex(InstallationBlocked, "only reads"):
                write()
        operator = capture._ReadOperator(self.crm.engine()[0].InternalAdapter(LOC))
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            with self.assertRaisesRegex(InstallationBlocked, "only reads"):
                operator.transport.request(method, "/workflow/" + LOC, {})
        for name in ("create_folder", "put_workflow", "create_trigger", "create_workflow"):
            self.assertFalse(hasattr(operator, name))
        self.assertEqual(self.crm.calls, [])


class OwnerTabPublishTests(unittest.TestCase):
    """Row 8: owner-tab mode refuses the automation Publish click with the card; reads unchanged."""

    EMPTY = SimpleNamespace(_section=lambda _: {"nativeOperations": {}})

    def test_owner_tab_refuses_the_automation_publish_click(self):
        from crm.captured import run_capture
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}):
            with self.assertRaisesRegex(InstallationBlocked, "press Publish on the automation"):
                run_capture(SimpleNamespace(), "workflow-published", {"name": "Sample SMS"}, {},
                            mutate=True)
            with self.assertRaisesRegex(InstallationBlocked, "press Publish on the automation"):
                ManagedClient.__new__(ManagedClient).mutate(
                    "workflow-published", {"name": "Sample SMS", "publish": True},
                    {"workflowId": "saved"}, "key")
            # Publication approval is still required before the click card.
            with self.assertRaisesRegex(InstallationBlocked, "publication approval"):
                ManagedClient.__new__(ManagedClient).mutate(
                    "workflow-published", {"name": "Sample SMS"},
                    {"workflowId": "saved"}, "key")
            # Reads keep their own path: the click card belongs only to the click.
            with self.assertRaisesRegex(InstallationBlocked, "Missing independently readable scoped capture"):
                run_capture(self.EMPTY, "workflow-published", {"name": "Sample SMS"}, {})
            with self.assertRaisesRegex(InstallationBlocked, "Missing independently readable scoped capture"):
                run_capture(self.EMPTY, "workflow-draft", {"name": "Sample SMS"}, {}, mutate=True)

    def test_other_setting_keeps_capture_paths_unchanged(self):
        from crm.captured import run_capture
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "other"}):
            with self.assertRaisesRegex(InstallationBlocked, "Missing independently readable scoped capture"):
                run_capture(self.EMPTY, "workflow-published", {"name": "Sample SMS"}, {},
                            mutate=True)
            with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
                ManagedClient.__new__(ManagedClient).mutate(
                    "workflow-published", {"name": "Sample SMS", "publish": True},
                    {"workflowId": "saved"}, "key")


if __name__ == "__main__":
    unittest.main()
