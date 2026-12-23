"""K06: work orders and the job queue - the contract test and rows K06-A1 to K06-A4."""
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.campaign.workorders import post_card  # noqa: E402
from ufa.campaign.workorders.work_orders import CARD_KIND, GO_LINE, WorkOrders  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import LostLease  # noqa: E402

example = contract_tests.example
Clock = stand_ins.Clock

CC_SETTINGS = {"MISSION_CONTROL_URL": "https://cc.example.test",
               "MC_API_TOKEN": "cc-token-not-real-8f2a",
               "WEBHOOK_SECRET": "whsec-not-real-31c7"}
CC_TOKEN = CC_SETTINGS["MC_API_TOKEN"]
CC_SECRET = CC_SETTINGS["WEBHOOK_SECRET"]


def child_for(board):
    """A stand-in child process that runs the real post_card logic against a fake board."""
    def child(argv, environment, folder, input_text, timeout_seconds):
        answer = post_card.execute(input_text, environment, request=board.request)
        return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}
    return child


class FakeCommandCenter:
    """GET /api/tasks for the campaign's cards and idempotent POST /api/tasks/ingest."""

    def __init__(self):
        self.tasks = []
        self.cards = {}
        self.requests = []
        self.down = False
        self.post_status = None

    def add_stage(self, title, card_id, run_id="run-a", source="funnel-campaign", **more):
        self.tasks.append({"id": card_id, "title": title, "source": source, "campaign_id": f"ufa-{run_id}", **more})
        return card_id

    def request(self, method, url, headers, body, timeout):
        if self.down:
            raise OSError("connection refused")
        parsed = json.loads(body) if body else None
        self.requests.append({"method": method, "url": url, "headers": dict(headers), "body": parsed, "raw": body})
        if method == "GET":
            return 200, [dict(task) for task in self.tasks]
        if self.post_status is not None:
            return self.post_status
        key = parsed["idempotency_key"]
        if key in self.cards:
            return 200, {"ok": True, "deduped": True, "task_id": self.cards[key]}
        card_id = f"card-{len(self.cards) + 1:04d}"
        self.cards[key] = card_id
        return 201, {"ok": True, "deduped": False, "task_id": card_id}

    @property
    def posts(self):
        return [entry for entry in self.requests if entry["method"] == "POST"]


class TestWorkOrdersContract(contract_tests.WorkOrdersContract, unittest.TestCase):
    """The frozen contract test every real work-order module must pass."""

    def make(self, *, store, stage_reporter, now, board):
        return WorkOrders(store, stage_reporter=stage_reporter, now=now, board=board)


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.store = stand_ins.StoreStandIn(now=self.clock)
        self.reporter = stand_ins.StageReporterStandIn()
        self.board = FakeCommandCenter()
        self.board.add_stage("Pages", "stage-card-pages")
        self.board.add_stage("Ads", "stage-card-ads")
        self.campaign = example("campaign")
        self.host = self.host_for(self.board)
        self.orders = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, host=self.host)

    def host_for(self, board, **settings):
        return stand_ins.OpenClawHostStandIn(".", settings={**CC_SETTINGS, **settings}, child=child_for(board))

    def queue(self, campaign=None, step="page.words", action="page.build", inputs=None, **more):
        fields = {"doer": "agent", "department": "web-development", "origin": {"door": "chat"}, **more}
        return self.orders.queue_step(campaign or self.campaign, step, action,
                                      {"page_key": "solo"} if inputs is None else inputs, **fields)


class TestWorkOrderRows(Base):
    """K06-A1 and K06-A2: the card, its parent, its repeat and when it is not posted."""

    def test_a1_body_is_the_same_on_every_repeat_and_holds_no_clock_time(self):
        boards, raws, answers, jobs = [], [], [], []
        for board, when in ((FakeCommandCenter(), Clock()),
                            (FakeCommandCenter(), Clock(start=datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)))):
            board.add_stage("Pages", "stage-card-pages")
            store = stand_ins.StoreStandIn(now=when)
            orders = WorkOrders(store, stage_reporter=self.reporter, now=when, host=self.host_for(board))
            job = orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                    doer="agent", department="web-development", origin={"door": "chat"})
            answers.append(orders.post_work_order(self.campaign, job))
            raws.append(board.posts[0]["raw"])
            jobs.append(job)
            boards.append(board)
        self.assertEqual(raws[0], raws[1], "the body holds no clock time")
        self.assertEqual(jobs[0]["job_id"], jobs[1]["job_id"])
        description = boards[0].posts[0]["body"]["description"]
        for line in ("Work order for the next stage of this campaign.",
                     "Department: web-development", "Campaign: run-a", "Stage: pages",
                     f"Job: {jobs[0]['job_id']}",
                     "Exact command: python3 -m ufa.campaign.commands.run --client client-a --run run-a "
                     "--action page.build --inputs-file inputs.json",
                     'Inputs: {"page_key":"solo"}',
                     "What finished means: ", "Register the result file as this card's deliverable.",
                     "This work order is tucked under its stage card and covers this stage once, never once per step."):
            self.assertIn(line, description)
        self.assertNotIn("2026", description)
        self.assertNotIn("Task ID", description)
        self.assertNotIn("requester", description.lower())
        for answer in answers:
            records.check_shape("work_order", answer)

    def test_a1_a_repeat_returns_the_same_card_and_is_never_refused(self):
        job = self.queue()
        first = self.orders.post_work_order(self.campaign, job)
        # Another engine process has the same due step queued and no local card record yet.
        other_store = stand_ins.StoreStandIn(now=Clock(start=datetime(2026, 12, 23, 8, 0, tzinfo=timezone.utc)))
        other_orders = WorkOrders(other_store, stage_reporter=self.reporter, now=other_store.now,
                                  host=self.host_for(self.board))
        other_job = other_orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                            doer="agent", department="web-development", origin={"door": "chat"})
        second = other_orders.post_work_order(self.campaign, other_job)
        self.assertTrue(first["posted"], first)
        self.assertTrue(second["posted"], second)
        self.assertEqual(first["card_ref"], second["card_ref"])
        self.assertEqual(2, len(self.board.posts))
        self.assertEqual(self.board.posts[0]["raw"], self.board.posts[1]["raw"])
        self.assertEqual(1, len(self.board.cards), "one card exists on the board")

    def test_a1_names_department_has_stage_card_as_parent_and_no_requester_address(self):
        job = self.queue()
        answer = self.orders.post_work_order(self.campaign, job)
        self.assertEqual({"posted": True, "card_ref": "card-0001", "job_id": job["job_id"], "reason": None}, answer)
        get, post = self.board.requests
        self.assertEqual("GET", get["method"])
        self.assertEqual("https://cc.example.test/api/tasks?campaign_id=ufa-run-a", get["url"])
        self.assertEqual(f"Bearer {CC_TOKEN}", get["headers"]["Authorization"])
        body = post["body"]
        self.assertEqual({"title", "description", "source", "department_slug", "parent_task_id", "idempotency_key"},
                         set(body))
        self.assertEqual("web-development", body["department_slug"])
        self.assertEqual("stage-card-pages", body["parent_task_id"])
        self.assertEqual("run-a:pages", body["idempotency_key"])
        self.assertNotIn("requester", json.dumps(body))
        self.assertNotIn("external_session_id", body)
        self.assertNotIn("target_agent", body)
        settings = self.host.children[-1]["settings"]
        self.assertIn("MISSION_CONTROL_URL", settings)
        self.assertIn("MC_API_TOKEN", settings)
        self.assertEqual(sys.executable, self.host.children[-1]["argv"][0])
        self.assertTrue(self.host.children[-1]["argv"][1].endswith("post_card.py"))
        blob = json.dumps(answer) + json.dumps(body)
        self.assertNotIn(CC_TOKEN, blob)
        self.assertNotIn(CC_SECRET, blob)

    def test_a1_one_card_is_kept_for_the_stage_and_reused(self):
        job = self.queue()
        first = self.orders.post_work_order(self.campaign, job)
        again = self.orders.post_work_order(self.campaign, job)
        self.assertEqual(first, again)
        self.assertEqual(1, len(self.board.posts), "the stored card is reused without a second post")
        kept = self.store.find("client-a", CARD_KIND, run_id="run-a")
        self.assertEqual(1, len(kept))
        self.assertEqual(CARD_KIND, records.check("stored_record", kept[0])["kind"])
        self.assertEqual({"stage": "pages", "department": "web-development", "job_id": job["job_id"],
                          "card_ref": "card-0001"}, kept[0]["body"])

    def test_a2_one_work_order_per_stage_however_many_steps(self):
        jobs = [self.queue(step=step) for step in ("page.words", "page.design", "page.check", "page.look")]
        answers = [self.orders.post_work_order(self.campaign, job) for job in jobs]
        self.assertTrue(all(answer["posted"] for answer in answers))
        self.assertEqual(1, len({answer["card_ref"] for answer in answers}))
        self.assertEqual([job["job_id"] for job in jobs], [answer["job_id"] for answer in answers])
        self.assertEqual(1, len(self.board.posts), "one card is posted for the stage")
        self.assertEqual(1, len(self.store.find("client-a", CARD_KIND, run_id="run-a")))
        self.assertEqual(4, len(self.store.jobs("client-a", "run-a")), "every due step is one job")
        self.assertIn(f"Job: {jobs[0]['job_id']}", self.board.posts[0]["body"]["description"])

    def test_a2_a_second_stage_gets_its_own_card_under_its_own_parent(self):
        pages = self.queue()
        ads = self.queue(step="ads.launch", action="ads.launch", inputs={"draft_ref": "draft-1"},
                         department="paid-advertisement")
        one = self.orders.post_work_order(self.campaign, pages)
        two = self.orders.post_work_order(self.campaign, ads)
        self.assertTrue(one["posted"] and two["posted"])
        self.assertNotEqual(one["card_ref"], two["card_ref"])
        self.assertEqual(2, len(self.board.posts))
        self.assertEqual("stage-card-ads", self.board.posts[1]["body"]["parent_task_id"])
        self.assertEqual("paid-advertisement", self.board.posts[1]["body"]["department_slug"])
        self.assertEqual("run-a:ads", self.board.posts[1]["body"]["idempotency_key"])
        self.assertEqual(2, len(self.store.find("client-a", CARD_KIND, run_id="run-a")))

    def test_a2_no_work_order_for_the_app_claude_nine_drive_it_myself_or_no_model(self):
        scenarios = [
            ("app door", example("campaign"), {"origin": {"door": "app"}}, "agent"),
            ("claude-nine door", example("campaign"), {"origin": {"door": "claude-nine"}}, "agent"),
            ("campaign came through claude-nine", example("campaign", origin={"door": "claude-nine"}), {"origin": None}, "agent"),
            ("drive it myself", example("campaign", working_mode="drive_it_myself"), {}, "agent"),
            ("no model step", example("campaign"), {}, "no_model"),
        ]
        for name, campaign, more, doer in scenarios:
            with self.subTest(name):
                board = FakeCommandCenter()
                board.add_stage("Pages", "stage-card-pages")
                store = stand_ins.StoreStandIn(now=self.clock)
                orders = WorkOrders(store, stage_reporter=self.reporter, now=self.clock, host=self.host_for(board))
                fields = {"doer": doer, "department": "web-development", "origin": {"door": "chat"}, **more}
                if fields.get("origin") is None:
                    fields.pop("origin")
                job = orders.queue_step(campaign, "page.words", "page.build", {"page_key": "solo"}, **fields)
                answer = orders.post_work_order(campaign, job)
                self.assertFalse(answer["posted"])
                self.assertIsNone(answer["card_ref"])
                self.assertTrue(answer["reason"])
                self.assertEqual([], board.posts)
                self.assertEqual([], board.requests)
                self.assertEqual([], store.find("client-a", CARD_KIND))
                self.assertEqual("queued", store.jobs("client-a", "run-a")[0]["state"])

    def test_a2_agent_steps_through_chat_and_schedule_are_allowed(self):
        for door in ("chat", "schedule"):
            with self.subTest(door):
                board = FakeCommandCenter()
                board.add_stage("Pages", "stage-card-pages")
                store = stand_ins.StoreStandIn(now=self.clock)
                orders = WorkOrders(store, stage_reporter=self.reporter, now=self.clock, host=self.host_for(board))
                job = orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                        doer="agent", department="web-development", origin={"door": door})
                answer = orders.post_work_order(self.campaign, job)
                self.assertTrue(answer["posted"], answer)
                self.assertEqual(1, len(board.posts))

    def test_a2_two_clients_never_share_a_record_or_a_card(self):
        orders = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, board="up")
        other = example("campaign", client_id="client-b")
        job_a = orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                  doer="agent", department="web-development", origin={"door": "chat"})
        job_b = orders.queue_step(other, "page.words", "page.build", {"page_key": "solo"},
                                  doer="agent", department="web-development", origin={"door": "chat"})
        answer_a = orders.post_work_order(self.campaign, job_a)
        answer_b = orders.post_work_order(other, job_b)
        self.assertTrue(answer_a["posted"] and answer_b["posted"])
        self.assertNotEqual(answer_a["card_ref"], answer_b["card_ref"])
        self.assertEqual(1, len(self.store.find("client-a", CARD_KIND)))
        self.assertEqual(1, len(self.store.find("client-b", CARD_KIND)))
        self.assertNotEqual(self.store.find("client-a", CARD_KIND)[0]["record_id"],
                            self.store.find("client-b", CARD_KIND)[0]["record_id"])


class TestExactCommandRows(Base):
    """INT1FU2-A4: Exact command is the run line filled with this order's own client, run and action."""

    def test_a4_exact_command_is_the_run_line_with_this_orders_own_client_run_and_action(self):
        other = example("campaign", client_id="client-b", workspace_id="workspace-b", run_id="run-b")
        board = FakeCommandCenter()
        board.add_stage("Ads", "stage-card-ads")
        orders = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, host=self.host_for(board))
        job = orders.queue_step(other, "ads.launch", "ads.launch", {"draft_ref": "draft-1"}, doer="agent",
                                department="paid-advertisement", origin={"door": "chat"})
        answer = orders.post_work_order(other, job)
        self.assertTrue(answer["posted"], answer)
        description = board.posts[0]["body"]["description"]
        line = ("Exact command: python3 -m ufa.campaign.commands.run --client client-b --run run-b "
                "--action ads.launch --inputs-file inputs.json")
        self.assertIn(line, description.splitlines())
        self.assertIn('Inputs: {"draft_ref":"draft-1"}', description.splitlines())
        # another campaign's job never borrows this one's client or run
        own = self.queue()
        self.orders.post_work_order(self.campaign, own)
        own_line = [ln for ln in self.board.posts[0]["body"]["description"].splitlines() if ln.startswith("Exact command:")]
        self.assertEqual(["Exact command: python3 -m ufa.campaign.commands.run --client client-a --run run-a "
                          "--action page.build --inputs-file inputs.json"], own_line)

    def test_a4_a_work_order_never_carries_a_credential(self):
        # a job that would carry a credential is refused before it is queued
        for inputs in ({"api_key": "not-a-real-key-123"}, {"page_key": "solo", "note": "Bearer not-a-real-token"},
                       {"page_key": "solo", "access_token": "not-a-real-token"}):
            with self.assertRaises(records.ContractError, msg=inputs):
                self.queue(inputs=inputs)
        self.assertEqual([], self.store.jobs("client-a", "run-a"))
        job = self.queue()
        self.assertTrue(self.orders.post_work_order(self.campaign, job)["posted"])
        body = self.board.posts[0]["body"]
        blob = body["description"] + json.dumps(body)
        for forbidden in (CC_TOKEN, CC_SECRET, "Bearer ", "Authorization", "not-a-real"):
            self.assertNotIn(forbidden, blob)


class TestJobQueueRows(Base):
    """K06-A3: every due step is a job before any card, claimed once by whichever runner comes."""

    def test_a3_a_step_must_be_a_job_in_the_store_before_any_card_is_posted(self):
        job = records.new("job", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
                          run_id="run-a", job_id="job:not-queued", request_key="step:not-queued", step="page.words",
                          action="page.build", inputs={"page_key": "solo"}, doer="agent",
                          department="web-development", state="queued", created_at="2026-12-22T14:30:00Z",
                          runner=None, claimed_until=None, result_ref=None, origin={"door": "chat"})
        answer = self.orders.post_work_order(self.campaign, job)
        self.assertEqual({"posted": False, "card_ref": None, "job_id": "job:not-queued",
                          "reason": "This step is not a job in the store yet."}, answer)
        self.assertEqual([], self.board.requests)
        self.assertEqual([], self.store.find("client-a", CARD_KIND))

    def test_a3_queue_step_writes_one_job_per_due_step(self):
        first, again, other = self.queue(), self.queue(), self.queue(step="page.design")
        self.assertEqual(first, again)
        self.assertEqual([first, other], self.store.jobs("client-a", "run-a"))
        self.assertEqual(("page.words", "page.build", {"page_key": "solo"}, "agent", "web-development", "queued"),
                         (first["step"], first["action"], first["inputs"], first["doer"], first["department"],
                          first["state"]))
        self.assertEqual("2026-12-22T14:30:00Z", first["created_at"])
        self.assertEqual({"door": "chat"}, first["origin"])

    def test_a3_a_job_is_done_once_whichever_runner_claims_it(self):
        store = stand_ins.StoreStandIn(now=self.clock)
        orders = WorkOrders(store, stage_reporter=self.reporter, now=self.clock, board="down")
        no_model_job = orders.queue_step(self.campaign, "campaign.start", "campaign.set_mode",
                                         {"working_mode": "do_it_for_me"}, doer="no_model", origin={"door": "chat"})
        agent_job = orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                      doer="agent", department="web-development", origin={"door": "chat"})
        # The pending-commands script takes the no-model step and nothing else.
        taken = store.claim_job("client-a", "pending-commands", 60, doer="no_model")
        self.assertEqual(no_model_job["job_id"], taken["job_id"])
        self.assertIsNone(store.claim_job("client-a", "pending-commands", 60, doer="no_model"))
        # The agent and claude-nine race for the agent step; exactly one of them wins it.
        winner = store.claim_job("client-a", "agent", 60, doer="agent")
        self.assertEqual(agent_job["job_id"], winner["job_id"])
        self.assertEqual("running", winner["state"])
        self.assertIsNone(store.claim_job("client-a", "claude-nine", 60, doer="agent"))
        with self.assertRaises(LostLease):
            store.finish_job("client-a", winner["job_id"], "claude-nine", "done")
        done = store.finish_job("client-a", winner["job_id"], "agent", "done",
                                result_ref="runs/run-a/receipts/page-words.json")
        self.assertEqual("done", done["state"])
        self.assertEqual("done", store.finish_job("client-a", no_model_job["job_id"], "pending-commands", "done",
                                                  result_ref="runs/run-a/receipts/campaign-start.json")["state"])
        self.clock.forward(3600)
        self.assertIsNone(store.claim_job("client-a", "claude-nine", 60), "a finished job is never run again")
        self.assertEqual("done", store.add_job(no_model_job)["state"], "the same step stays done once")

    def test_a3_a_posted_work_order_names_its_job(self):
        job = self.queue()
        answer = self.orders.post_work_order(self.campaign, job)
        self.assertEqual(job["job_id"], answer["job_id"])
        self.assertIn(f"Job: {job['job_id']}", self.board.posts[0]["body"]["description"])
        kept = self.store.find("client-a", CARD_KIND, run_id="run-a")[0]
        self.assertEqual(job["job_id"], kept["body"]["job_id"])

    def test_a3_a_stand_in_runner_reads_job_rows_only_from_first_step_to_the_end(self):
        plan = [
            ("campaign.start", "campaign.set_mode", {"working_mode": "do_it_for_me"}, "no_model", None),
            ("offer.confirm", "offer.read_profile", {}, "agent", "marketing"),
            ("ads.launch", "ads.launch", {"draft_ref": "draft-1"}, "agent", "paid-advertisement"),
            ("page.words", "page.build", {"page_key": "solo"}, "agent", "web-development"),
            ("form.build", "form.build", {"page_key": "solo", "version": "A",
                                          "plan_file": "runs/run-a/routing/form-dependency-plan.json"}, "agent", "crm"),
        ]
        store = stand_ins.StoreStandIn(now=self.clock)
        orders = WorkOrders(store, stage_reporter=self.reporter, now=self.clock, board="down")
        self.assertIsNone(orders.host)

        def queue_next(index):
            step, action, inputs, doer, department = plan[index]
            job = orders.queue_step(self.campaign, step, action, inputs, doer=doer,
                                    department=department, origin={"door": "chat"})
            self.assertIn(job["job_id"], [row["job_id"] for row in store.jobs("client-a", "run-a")],
                          "the job is in the store before any card is posted")
            answer = orders.post_work_order(self.campaign, job)
            self.assertFalse(answer["posted"])
            self.assertTrue(answer["reason"])
            if doer == "agent":
                self.assertIn(GO_LINE, answer["reason"])
            self.assertEqual("queued", next(row for row in store.jobs("client-a", "run-a")
                                            if row["job_id"] == job["job_id"])["state"])
            return job

        queue_next(0)
        seen = []
        for index, (step, *_) in enumerate(plan):
            claimed = store.claim_job("client-a", "stand-in-runner", 60, run_id="run-a")
            self.assertIsNotNone(claimed, step)
            self.assertEqual(step, claimed["step"])
            seen.append(step)
            done = store.finish_job("client-a", claimed["job_id"], "stand-in-runner", "done",
                                    result_ref=f"runs/run-a/receipts/{step.replace('.', '-')}.json")
            self.assertEqual("done", done["state"])
            if index + 1 < len(plan):
                queue_next(index + 1)
        self.assertEqual([step for step, *_ in plan], seen, "the run went from its first step to its end")
        self.assertEqual(["done"] * len(plan), [row["state"] for row in store.jobs("client-a", "run-a")])
        self.assertIsNone(store.claim_job("client-a", "stand-in-runner", 60, run_id="run-a"))
        self.assertEqual([], store.find("client-a", CARD_KIND), "no board and no agent, so no work order card")


class TestBoardOutRows(Base):
    """K06-A4: with the board unreachable or switched off the job stays queued and waits for go."""

    def test_a4_unreachable_keeps_the_job_and_nothing_is_lost_when_the_board_comes_back(self):
        job = self.queue()
        self.board.down = True
        first = self.orders.post_work_order(self.campaign, job)
        self.assertFalse(first["posted"])
        self.assertIsNone(first["card_ref"])
        self.assertIn(GO_LINE, first["reason"])
        self.assertEqual("queued", self.store.jobs("client-a", "run-a")[0]["state"])
        self.assertEqual([], self.board.posts)
        self.board.down = False
        second = self.orders.post_work_order(self.campaign, job)
        self.assertTrue(second["posted"], second)
        self.assertEqual("card-0001", second["card_ref"])
        self.assertEqual(1, len(self.board.posts))
        self.assertEqual("queued", self.store.jobs("client-a", "run-a")[0]["state"],
                         "the job that waited is the one carried on")

    def test_a4_board_switch_off_keeps_the_job_until_the_switch_is_off_again(self):
        host_off = self.host_for(self.board, FUNNEL_BOARD_DISABLED="1")
        orders_off = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, host=host_off)
        job = orders_off.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                    doer="agent", department="web-development", origin={"door": "chat"})
        answer = orders_off.post_work_order(self.campaign, job)
        self.assertFalse(answer["posted"])
        self.assertIsNone(answer["card_ref"])
        self.assertIn("switch", answer["reason"])
        self.assertIn(GO_LINE, answer["reason"])
        self.assertEqual([], self.board.requests, "nothing was sent while the switch was off")
        self.assertEqual("queued", self.store.jobs("client-a", "run-a")[0]["state"])
        orders_on = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock,
                               host=self.host_for(self.board))
        again = orders_on.post_work_order(self.campaign, job)
        self.assertTrue(again["posted"], again)
        self.assertEqual(1, len(self.board.posts))

    def test_a4_missing_settings_or_a_failed_child_is_unreachable_and_keeps_the_job(self):
        job = self.queue()
        quiet = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock,
                           host=stand_ins.OpenClawHostStandIn(".", settings={}, child=child_for(self.board)))
        answer = quiet.post_work_order(self.campaign, job)
        self.assertFalse(answer["posted"])
        self.assertIn(GO_LINE, answer["reason"])
        self.assertEqual([], self.board.requests)
        bad_children = [
            lambda argv, env, folder, text, timeout: {"exit_code": 1, "output": "", "error_output": "boom", "timed_out": False},
            lambda argv, env, folder, text, timeout: {"exit_code": 0, "output": "", "error_output": "", "timed_out": True},
            lambda argv, env, folder, text, timeout: {"exit_code": 0, "output": "not json", "error_output": "", "timed_out": False},
            lambda argv, env, folder, text, timeout: {"exit_code": 0, "output": "{}", "error_output": "", "timed_out": False},
        ]
        for bad in bad_children:
            orders = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock,
                                host=stand_ins.OpenClawHostStandIn(".", settings=CC_SETTINGS, child=bad))
            answer = orders.post_work_order(self.campaign, job)
            self.assertFalse(answer["posted"])
            self.assertIn(GO_LINE, answer["reason"])
        self.assertEqual("queued", self.store.jobs("client-a", "run-a")[0]["state"])
        self.assertTrue(self.orders.post_work_order(self.campaign, job)["posted"], "the job is still there to post")

    def test_a4_a_missing_stage_card_waits_and_posts_when_the_card_appears(self):
        board = FakeCommandCenter()
        board.add_stage("Ads", "stage-card-ads")
        orders = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, host=self.host_for(board))
        job = orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                doer="agent", department="web-development", origin={"door": "chat"})
        first = orders.post_work_order(self.campaign, job)
        self.assertFalse(first["posted"])
        self.assertIn(GO_LINE, first["reason"])
        self.assertEqual([], board.posts)
        self.assertEqual("queued", self.store.jobs("client-a", "run-a")[0]["state"])
        board.add_stage("Pages", "stage-card-pages")
        second = orders.post_work_order(self.campaign, job)
        self.assertTrue(second["posted"], second)
        self.assertEqual("stage-card-pages", board.posts[0]["body"]["parent_task_id"])

    def test_a4_board_parameter_down_then_up_keeps_the_job(self):
        down = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, board="down")
        job = down.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                              doer="agent", department="web-development", origin={"door": "chat"})
        first = down.post_work_order(self.campaign, job)
        self.assertFalse(first["posted"])
        self.assertIn(GO_LINE, first["reason"])
        up = WorkOrders(self.store, stage_reporter=self.reporter, now=self.clock, board="up")
        second = up.post_work_order(self.campaign, job)
        self.assertTrue(second["posted"], second)
        self.assertTrue(second["card_ref"].startswith("card-"))
        self.assertEqual(second, up.post_work_order(self.campaign, job))

    def test_a4_a_refused_or_unusable_answer_posts_nothing_and_keeps_the_job(self):
        cases = [("conflict", (409, {"error": "idempotency_conflict"})),
                 ("bad request", (400, {})),
                 ("server error", (500, {})),
                 ("no task id", (201, {"ok": True})),
                 ("bad task id", (201, {"ok": True, "task_id": "not an id"}))]
        for name, post_status in cases:
            with self.subTest(name):
                board = FakeCommandCenter()
                board.add_stage("Pages", "stage-card-pages")
                board.post_status = post_status
                store = stand_ins.StoreStandIn(now=self.clock)
                orders = WorkOrders(store, stage_reporter=self.reporter, now=self.clock, host=self.host_for(board))
                job = orders.queue_step(self.campaign, "page.words", "page.build", {"page_key": "solo"},
                                        doer="agent", department="web-development", origin={"door": "chat"})
                answer = orders.post_work_order(self.campaign, job)
                self.assertFalse(answer["posted"])
                self.assertIsNone(answer["card_ref"])
                self.assertIn(GO_LINE, answer["reason"])
                self.assertEqual("queued", store.jobs("client-a", "run-a")[0]["state"])
                self.assertEqual([], store.find("client-a", CARD_KIND))


if __name__ == "__main__":
    unittest.main()
