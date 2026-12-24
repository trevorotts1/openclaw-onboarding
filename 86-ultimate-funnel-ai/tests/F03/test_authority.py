"""F03 authority and interruption: the frozen contract, the typed grants, and every refusal."""
import copy
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.authority import APPROVAL_KINDS, Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAuthorized  # noqa: E402
from ufa.core.contracts.stand_ins import Clock  # noqa: E402


class TestAuthority(contract_tests.AuthorityContract, unittest.TestCase):
    """F03-A1, F03-A2: the same contract tests the stand-in passes."""

    def make(self, *, approvals, store, now):
        return Authority(approvals=approvals, store=store, now=now)


class TestGrants(unittest.TestCase):
    """The typed grants, the refusals, and the interruption."""

    # One owner yes of each frozen kind: which action asks for it, on what object, for what amount.
    AT_WORK = (
        ("plan_build", "page_set.build", {"kind": "funnel", "id": "run-a:class", "revision": 1}, None),
        ("paid_asset_budget", "picture.make", {"kind": "creative", "id": "creative-1", "revision": 1},
         {"amount_minor": 50, "currency": "USD"}),
        ("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1}, None),
        ("automation_write", "records.write", {"kind": "field", "id": "run-a:audience", "revision": 1}, None),
        ("traffic_routing", "split.start", {"kind": "experiment", "id": "experiment-1", "revision": 1}, None),
        ("paid_launch", "ads.launch", {"kind": "ad_set", "id": "ads-1", "revision": 1},
         {"amount_minor": 5000, "currency": "USD"}),
        ("report_delivery", "report.send", {"kind": "report", "id": "report-1", "revision": 1}, None),
    )

    def setUp(self):
        self.now = Clock()
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.authority = Authority(approvals=self.approvals, store=self.store, now=self.now)

    def plant_yes(self, approval_id="approval-1", **request):
        approval = contract_tests.shape(
            "approval", approval_id=approval_id,
            request={**contract_tests.shape("approval_request"), **request})
        self.approvals.plant(approval)
        return approval

    def reading(self, record):
        """An approvals adapter that only answers reads, holding one record."""
        class OneRecord:
            def read(self, client_id, approval_id):
                return copy.deepcopy(record)
        return Authority(approvals=OneRecord(), store=self.store, now=self.now)

    # F03-A1: every mutation traces to a typed grant binding actor, scope, version, amount,
    # expiry and recovery, and the check is asked again at execution.
    def test_every_kind_of_owner_yes_gives_a_typed_grant(self):
        self.assertEqual(set(APPROVAL_KINDS), {row[0] for row in self.AT_WORK},
                         "every frozen approval kind is exercised")
        for number, (kind, action, obj, amount) in enumerate(self.AT_WORK, 1):
            approval_id = f"approval-{number}"
            planted = self.plant_yes(approval_id, kind=kind, action=action, object=obj, amount=amount)
            asked = contract_tests.command(action, approval_refs=[approval_id])
            grant = records.check_shape("grant", self.authority.check(asked, kind, obj, amount=amount))
            self.assertEqual(kind, grant["kind"])
            self.assertEqual(
                (approval_id, "owner-1", action, "client-a", "location-a"),
                (grant["approval_id"], grant["actor"], grant["action"], grant["client_id"], grant["location_id"]))
            self.assertEqual((obj, amount, planted["request"]["expires_at"], planted["request"]["undo"]),
                             (grant["object"], grant["amount"], grant["expires_at"], grant["recovery"]))
            self.assertEqual(f"grant:{approval_id}", grant["grant_id"])

    def test_a_grant_is_asked_again_at_execution_and_dies_with_its_yes(self):
        obj = {"kind": "page", "id": "run-a:solo:A", "revision": 1}
        self.plant_yes(kind="publish", action="page.publish", object=obj)
        asked = contract_tests.command("page.publish", approval_refs=["approval-1"])
        grant = self.authority.check(asked, "publish", obj)
        self.assertEqual(grant, self.authority.check(asked, "publish", obj),
                         "the same current yes gives the same grant")
        with self.assertRaises(NotAuthorized):  # the page was edited after the yes
            self.authority.check(asked, "publish", dict(obj, revision=2))
        approval = self.approvals.read("client-a", "approval-1")
        self.approvals.plant({**approval, "status": "revoked"})
        with self.assertRaises(NotAuthorized):  # a retry after the yes was taken back
            self.authority.check(asked, "publish", obj)
        self.approvals.plant(approval)
        self.assertEqual(grant, self.authority.check(asked, "publish", obj), "it holds again while the yes does")
        self.now.forward(int((datetime(2027, 1, 1, tzinfo=timezone.utc) - self.now()).total_seconds()))
        with self.assertRaises(NotAuthorized):  # a retry after the yes ran out
            self.authority.check(asked, "publish", obj)

    # F03-A2: a prompt, silence and a grant the worker wrote for itself grant nothing.
    def test_silence_a_prompt_and_a_workers_own_word_grant_nothing(self):
        obj = {"kind": "page", "id": "run-a:solo:A", "revision": 1}
        asked = contract_tests.command("page.publish", approval_refs=["approval-1"])
        with self.assertRaises(NotAuthorized):  # silence: nobody was ever asked
            self.authority.check(asked, "publish", obj)
        self.approvals.plant(contract_tests.shape(
            "approval", status="pending",
            request={**contract_tests.shape("approval_request"), "object": obj}))
        self.assertEqual("pending", self.approvals.read("client-a", "approval-1")["status"])
        with self.assertRaises(NotAuthorized):  # silence: the owner has not answered
            self.authority.check(asked, "publish", obj)
        prompt = contract_tests.command("page.publish", approval_refs=["the-owner-said-yes-in-chat"])
        with self.assertRaises(NotAuthorized):  # a prompt is not an approval id
            self.authority.check(prompt, "publish", obj)
        for decider in ({"kind": "agent", "id": "worker-1"}, {"kind": "engine", "id": "owner-1"}):
            self.approvals.plant(contract_tests.shape(
                "approval", decided_by=decider,
                request={**contract_tests.shape("approval_request"), "object": obj}))
            with self.assertRaises(NotAuthorized):  # a grant the worker wrote for itself
                self.authority.check(asked, "publish", obj)
        with self.assertRaises(NoClient):
            self.authority.check(contract_tests.command("page.publish", approval_refs=["approval-1"], client_id=""),
                                 "publish", obj)

    def test_a_forged_or_foreign_approval_record_is_refused(self):
        obj = {"kind": "page", "id": "run-a:solo:A", "revision": 1}
        asked = contract_tests.command("page.publish", approval_refs=["approval-1"])
        good = contract_tests.shape("approval", request={**contract_tests.shape("approval_request"), "object": obj})
        for record in (dict(good, client_id="client-b"), dict(good, approval_id="approval-9"),
                       dict(good, location_id="location-b"), {k: good[k] for k in ("approval_id", "client_id")}, None):
            with self.assertRaises(NotAuthorized):
                self.reading(record).check(asked, "publish", obj)
        handed_in = contract_tests.command("page.publish", approval_refs=[good])
        with self.assertRaises(NotAuthorized):  # an approval handed in whole is not a stored one
            self.reading(good).check(handed_in, "publish", obj)
        self.assertEqual("approval-1", self.reading(good).check(asked, "publish", obj)["approval_id"],
                         "one that only answers reads is enough: nothing is written")

    def test_the_engine_checks_grants_and_never_makes_one(self):
        self.assertEqual(["check", "interrupt"], sorted(name for name in dir(Authority) if not name.startswith("_")))
        obj = {"kind": "page", "id": "run-a:solo:A", "revision": 1}
        pending = contract_tests.shape(
            "approval", status="pending", request={**contract_tests.shape("approval_request"), "object": obj})
        self.approvals.plant(pending)
        with self.assertRaises(NotAuthorized):
            self.authority.check(contract_tests.command("page.publish", approval_refs=["approval-1"]), "publish", obj)
        self.assertEqual(pending, self.approvals.read("client-a", "approval-1"), "a check writes nothing to the approval")
        self.assertIsNone(self.approvals.read("client-a", "approval-2"), "no approval is created")

    # The interruption: unsent work is stopped, open writes are set aside, nothing else is touched.
    def test_interrupt_stops_unsent_work_and_sets_unanswered_writes_aside(self):
        store, now = self.store, self.now
        for number in (1, 2, 3):
            store.add_job(contract_tests.example("job", job_id=f"job-{number}", request_key=f"key-{number}"))
        store.claim_job("client-a", "runner-1", 600)
        store.finish_job("client-a", "job-1", "runner-1", "waiting")
        unanswered = contract_tests.command("report.send", approval_refs=["approval-1"], command_id="command-7")
        store.begin_command(unanswered)
        sent = contract_tests.command("report.send", approval_refs=["approval-1"], command_id="command-9", request_key="request-9")
        store.begin_command(sent)
        store.finish_command(records.result_for(sent, "unknown", "No answer came back.", records.time_text(now())))
        done = contract_tests.command("campaign.set_mode", command_id="command-8", request_key="request-8")
        store.begin_command(done)
        store.finish_command(records.result_for(done, "done", "You are driving now.", records.time_text(now()),
                                                details={"working_mode": "drive_it_myself"}))
        answer = records.check_shape("interruption", self.authority.interrupt("client-a", "run-a"))
        self.assertEqual(["job-1", "job-2", "job-3"], answer["stopped_jobs"])
        self.assertEqual(["command-7", "command-9"], answer["to_reconcile"])
        self.assertEqual(["stopped"] * 3, [job["state"] for job in store.jobs("client-a", "run-a")])
        again = records.check_shape("interruption", self.authority.interrupt("client-a", "run-a"))
        self.assertEqual([], again["stopped_jobs"], "a repeat stops nothing twice")
        self.assertEqual(["command-7", "command-9"], again["to_reconcile"], "unanswered writes stay set aside")

    def test_interrupt_touches_only_this_clients_run_and_never_stops_running_work(self):
        store = self.store
        store.add_job(contract_tests.example("job", job_id="job-a", request_key="key-a"))
        store.add_job(contract_tests.example("job", job_id="job-b", request_key="key-b", client_id="client-b", run_id="run-b"))
        store.add_job(contract_tests.example("job", job_id="job-c", request_key="key-c", run_id="run-b"))
        store.claim_job("client-a", "runner-1", 600)
        store.begin_command(contract_tests.command("report.send", approval_refs=["approval-1"], command_id="command-b",
                                                    client_id="client-b"))
        answer = records.check_shape("interruption", self.authority.interrupt("client-a", "run-a"))
        self.assertEqual({"stopped_jobs": [], "to_reconcile": []}, answer)
        self.assertEqual("running", store.jobs("client-a", "run-a")[0]["state"], "a running job is left alone")
        self.assertEqual("queued", store.jobs("client-a", "run-b")[0]["state"])
        self.assertEqual("queued", store.jobs("client-b", "run-b")[0]["state"])
        with self.assertRaises(NoClient):
            self.authority.interrupt("", "run-a")


if __name__ == "__main__":
    unittest.main()
