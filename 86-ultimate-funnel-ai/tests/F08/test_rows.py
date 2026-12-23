"""F08-A1 to F08-A5: full-funnel coordination, its SOP-07 dependencies, gates, K06 work orders and
the store-backed run when Command Center is unreachable."""
import copy
import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))

import support  # noqa: E402
from ufa.core.contracts import contract_tests, records, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402
from ufa.core.contracts.stand_ins import StageReporterStandIn  # noqa: E402
from ufa.campaign.handoffs import sop07  # noqa: E402
from ufa.campaign.handoffs.module import CEO_AGENT_IDS, ROLLBACK_FILE, _recompute  # noqa: E402

CLIENT, RUN = support.CLIENT, support.RUN
STAGE_ROW_LINE = re.compile(r"^\|\s*(P2e|P[0-5])\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*$")
REQUIRES_TOKEN = re.compile(r"\b(P2e|P[0-5])\s+(APPROVED|verified|done)\b")
BOARD_STAGE = {"P0": "plan", "P1": "plan", "P2": "ads", "P2e": "ads", "P3": "pictures", "P4": "pages",
               "P5": "follow-up"}


def parse_sop07_table():
    """{stage: {slug, department, artifact, depends}} from SOP-07 Step 3's table, in its order."""
    found = {}
    for line in support.SOP07_PATH.read_text(encoding="utf-8").splitlines():
        match = STAGE_ROW_LINE.match(line.strip())
        if match:
            stage, slug, department, artifact, depends = match.groups()
            found[stage] = {"slug": slug, "department": department, "artifact": artifact.strip(),
                            "depends": depends.strip()}
    return found


def complete_all(w):
    """Walk all seven stages to done/approved/verified with the board reachable."""
    support.advance(w)
    support.finish_stage(w, "P0")
    support.advance(w)
    support.finish_stage(w, "P1")
    support.advance(w)
    support.finish_stage(w, "P2")
    support.finish_stage(w, "P2e")
    w.module.mark_stage(CLIENT, RUN, "P2", "approved", result_ref=f"runs/{RUN}/results/p2-approved.json")
    w.module.mark_stage(CLIENT, RUN, "P2e", "approved", result_ref=f"runs/{RUN}/results/p2e-approved.json")
    support.advance(w)
    support.finish_stage(w, "P3")
    support.advance(w)
    support.finish_stage(w, "P4")
    w.module.mark_stage(CLIENT, RUN, "P4", "verified", result_ref=f"runs/{RUN}/results/p4-verified.json")
    support.advance(w)
    support.finish_stage(w, "P5")
    support.advance(w)


def plant_state(w, stage, state):
    """Store one stage's state by hand, as a damaged or older epic could hold it: no public call leaves it so."""
    record = support.epic(w)
    next(entry for entry in record["body"]["stages"] if entry["stage"] == stage)["state"] = state
    w.store.put("funnel_epic", {**record, "revision": record["revision"] + 1})


class TestRowA1Dependencies(unittest.TestCase):
    """F08-A1: compare each dependency with SOP-07."""

    def test_each_stage_slug_department_and_dependency_matches_sop07(self):
        parsed = parse_sop07_table()
        self.assertEqual(list(sop07.STAGES), list(parsed), "the seven stages and their order match SOP-07")
        for stage in sop07.STAGES:
            fixed, doc = sop07.STAGE_ROWS[stage], parsed[stage]
            self.assertEqual(fixed["slug"], doc["slug"], stage)
            self.assertEqual(fixed["department"], doc["department"], stage)
            if stage == "P0":
                self.assertIn("none", doc["depends"].lower())
                self.assertEqual((), fixed["requires"])
                self.assertEqual((), fixed["depends_on"])
                continue
            pairs = tuple((name, state.lower()) for name, state in REQUIRES_TOKEN.findall(doc["depends"]))
            self.assertEqual(pairs, fixed["requires"], stage)
            self.assertEqual(tuple(name for name, _ in pairs), fixed["depends_on"], stage)
        self.assertEqual((("P2e", "approved"), ("P4", "verified")), sop07.STAGE_ROWS["P5"]["requires"])

    def test_each_stage_uses_a_frozen_step_action_and_the_specified_board_stage(self):
        reporter = StageReporterStandIn()
        action_table = tables.actions()
        for stage in sop07.STAGES:
            fixed = sop07.STAGE_ROWS[stage]
            self.assertIn(fixed["step"], tables.steps(), stage)
            self.assertTrue(tables.steps()[fixed["step"]]["on_board"], stage)
            self.assertIn(fixed["action"], action_table, stage)
            self.assertEqual(BOARD_STAGE[stage], reporter.stage_of(fixed["step"]), stage)
            self.assertEqual(BOARD_STAGE[stage], fixed["board_stage"], stage)
            self.assertNotIn(fixed["department"], sop07.MAIN_AGENT_NAMES)

    def test_existing_rollback_code_is_the_one_reused(self):
        source = support.REPO_ROOT / "23-ai-workforce-blueprint" / "full-funnel-pipeline" / "funnel_rollback.py"
        self.assertTrue(source.is_file(), "the rollback module F08 reuses exists")

    def test_the_frozen_action_and_which_skill_row_are_used_as_written(self):
        action = tables.actions()["full_funnel.start"]
        self.assertEqual(("full_funnel", "F08", None, ["whole_funnel"]),
                         (action["module"], action["owner"], action["approval"], action["jobs"]))
        from ufa.campaign.handoffs.module import FullFunnel  # noqa: PLC0415
        self.assertEqual("full_funnel", FullFunnel.module)
        row = tables.skill_for("whole_funnel")
        self.assertTrue((support.REPO_ROOT / row["folder"]).is_dir())
        self.assertEqual(23, row["skill"])


class TestGate(unittest.TestCase):
    """The full-funnel gate F26 and F08 call: only SOP-07 epics are gated."""

    def test_unknown_run_is_none_and_a_non_funnel_run_is_allowed(self):
        w = support.World(self)
        for stage in sop07.STAGES:
            self.assertEqual({"allowed": True, "missing": []}, w.gate.may_start(CLIENT, RUN, stage))
        self.assertIsNone(w.gate.may_start(CLIENT, "run-unknown", "P5"))
        self.assertIsNone(w.gate.may_start("client-b", RUN, "P5"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                w.gate.may_start(blank, RUN, "P5")
        with self.assertRaises(Refusal):
            w.gate.may_start(CLIENT, RUN, "P9")

    def test_the_gate_reads_and_never_writes(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        before = copy.deepcopy(w.store._state)
        for stage in sop07.STAGES:
            w.gate.may_start(CLIENT, RUN, stage)
        self.assertEqual(before, w.store._state)

    def test_p5_is_refused_before_p2e_is_approved_and_p4_is_verified(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        answer = records.check_shape("gate_answer", w.gate.may_start(CLIENT, RUN, "P5"))
        self.assertFalse(answer["allowed"])
        self.assertEqual(["P2e is not approved yet.", "P4 is not verified yet."], answer["missing"])

    def test_the_skill44_handoff_gate_allows_p5_only_when_both_p2e_and_p4_gates_pass(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        support.finish_stage(w, "P0")
        support.advance(w)
        support.finish_stage(w, "P1")
        support.advance(w)
        support.finish_stage(w, "P2")
        support.finish_stage(w, "P2e")
        w.module.mark_stage(CLIENT, RUN, "P2", "approved", result_ref=f"runs/{RUN}/results/p2-approved.json")
        support.advance(w)
        support.finish_stage(w, "P3")
        support.advance(w)
        support.finish_stage(w, "P4")
        w.module.mark_stage(CLIENT, RUN, "P4", "verified", result_ref=f"runs/{RUN}/results/p4-verified.json")
        self.assertEqual(["P2e is not approved yet."], w.gate.may_start(CLIENT, RUN, "P5")["missing"],
                         "P2e done is not P2e approved")
        w.module.mark_stage(CLIENT, RUN, "P2e", "approved", result_ref=f"runs/{RUN}/results/p2e-approved.json")
        self.assertEqual({"allowed": True, "missing": []}, w.gate.may_start(CLIENT, RUN, "P5"))


class TestRowA2OnlyCeo(unittest.TestCase):
    """F08-A2: only CEO creates seven cards."""

    def test_other_principals_are_refused_and_create_nothing(self):
        w = support.World(self)
        principals = [
            {"kind": "agent", "id": "marketing-agent"},
            {"kind": "agent", "id": "dept-marketing-growth"},
            {"kind": "agent", "id": "web-development"},
            {"kind": "agent", "id": "worker-1"},
            {"kind": "engine", "id": "tick"},
        ]
        for number, principal in enumerate(principals):
            result = w.module.handle(support.start_command(
                principal=principal, command_id=f"command-{number + 2}", request_key=f"request-{number + 2}"))
            self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), principal)
            self.assertIsNone(support.epic(w), principal)
            self.assertEqual([], w.store.jobs(CLIENT, RUN))
            self.assertEqual({}, w.work_orders.cards)

    def test_the_owner_and_each_ceo_agent_create_one_epic_with_seven_cards(self):
        w = support.World(self)
        result = records.check("result", w.module.handle(support.start_command()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual({"epic_id": "epic:run-a", "steps": list(sop07.STAGES)}, result["details"])
        body = support.epic(w)["body"]
        self.assertEqual("ceo", body["created_by"])
        self.assertEqual(list(sop07.STAGES), [entry["stage"] for entry in body["stages"]])
        self.assertEqual([sop07.STAGE_ROWS[s]["slug"] for s in sop07.STAGES],
                         [entry["slug"] for entry in body["stages"]])
        self.assertEqual(7, len(body["stages"]))
        self.assertEqual(1, len(w.store.jobs(CLIENT, RUN)), "only P0 is due yet")
        self.assertEqual(1, len(w.work_orders.cards))
        for ceo_id in CEO_AGENT_IDS:
            other = support.World(self)
            answer = other.module.handle(support.start_command(principal={"kind": "agent", "id": ceo_id}))
            self.assertEqual("done", answer["state"], ceo_id)
            self.assertEqual(7, len(support.epic(other)["body"]["stages"]), ceo_id)

    def test_no_other_path_creates_an_epic_or_a_card(self):
        w = support.World(self)
        with self.assertRaises(Refusal):
            w.module.post_stage(CLIENT, RUN, "P0")
        with self.assertRaises(Refusal):
            w.module.mark_stage(CLIENT, RUN, "P0", "done", result_ref=f"runs/{RUN}/results/p0.json")
        self.assertIsNone(support.epic(w))
        self.assertEqual([], w.store.jobs(CLIENT, RUN))
        self.assertEqual({}, w.work_orders.cards)
        self.assertEqual([], w.work_orders.calls)


class TestRowA3GatesDuplicatesAndFailure(unittest.TestCase):
    """F08-A3: no early P5, no duplicate stage, no finished parent on a terminal failure."""

    def test_the_gates_and_parallel_p2_p2e_follow_sop07(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        self.assertTrue(w.gate.may_start(CLIENT, RUN, "P0")["allowed"])
        self.assertEqual(["P0 is not done yet."], w.gate.may_start(CLIENT, RUN, "P1")["missing"])

        support.finish_stage(w, "P0")
        support.advance(w)
        self.assertTrue(w.gate.may_start(CLIENT, RUN, "P1")["allowed"])
        self.assertEqual(["P1 is not done yet."], w.gate.may_start(CLIENT, RUN, "P2e")["missing"])

        support.finish_stage(w, "P1")
        support.advance(w)
        entries = support.stages(w)
        self.assertTrue(entries["P2"]["posted"] and entries["P2e"]["posted"], "P2 and P2e run in parallel after P1")
        self.assertTrue(w.gate.may_start(CLIENT, RUN, "P2")["allowed"])
        self.assertTrue(w.gate.may_start(CLIENT, RUN, "P2e")["allowed"])
        self.assertEqual(["P2 is not approved yet."], w.gate.may_start(CLIENT, RUN, "P3")["missing"])
        self.assertEqual(["P2 is not approved yet.", "P3 is not done yet."],
                         w.gate.may_start(CLIENT, RUN, "P4")["missing"])

        support.finish_stage(w, "P2")  # done, not yet APPROVED
        support.advance(w)
        self.assertEqual(["P2 is not approved yet."], w.gate.may_start(CLIENT, RUN, "P3")["missing"])
        self.assertIsNone(support.stages(w)["P3"]["job_id"], "P3 waits for P2 approved")
        w.module.mark_stage(CLIENT, RUN, "P2", "approved", result_ref=f"runs/{RUN}/results/p2-approved.json")
        support.advance(w)
        self.assertTrue(support.stages(w)["P3"]["posted"])
        self.assertEqual(["P3 is not done yet."], w.gate.may_start(CLIENT, RUN, "P4")["missing"])

        support.finish_stage(w, "P2e")  # done, not yet APPROVED
        support.advance(w)
        self.assertEqual(["P2e is not approved yet.", "P4 is not verified yet."],
                         w.gate.may_start(CLIENT, RUN, "P5")["missing"])
        self.assertIsNone(support.stages(w)["P5"]["job_id"], "P5 waits for P2e approved and P4 verified")
        w.module.mark_stage(CLIENT, RUN, "P2e", "approved", result_ref=f"runs/{RUN}/results/p2e-approved.json")
        self.assertEqual(["P4 is not verified yet."], w.gate.may_start(CLIENT, RUN, "P5")["missing"])

        support.finish_stage(w, "P3")
        support.advance(w)
        self.assertTrue(support.stages(w)["P4"]["posted"], "P4 runs after P2 approved and P3 done")
        support.finish_stage(w, "P4")  # done, not yet verified
        support.advance(w)
        self.assertEqual(["P4 is not verified yet."], w.gate.may_start(CLIENT, RUN, "P5")["missing"])
        self.assertIsNone(support.stages(w)["P5"]["job_id"], "a done P4 does not satisfy P5")
        w.module.mark_stage(CLIENT, RUN, "P4", "verified", result_ref=f"runs/{RUN}/results/p4-verified.json")
        self.assertTrue(w.gate.may_start(CLIENT, RUN, "P5")["allowed"])
        support.advance(w)
        self.assertTrue(support.stages(w)["P5"]["posted"])

    def test_a_stage_cannot_be_marked_finished_early_or_without_a_result(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        with self.assertRaises(Refusal):
            w.module.mark_stage(CLIENT, RUN, "P0", "done")  # no result_ref
        with self.assertRaises(Refusal):
            w.module.mark_stage(CLIENT, RUN, "P0", "done", result_ref="../escape.json")
        with self.assertRaises(Refusal):
            w.module.mark_stage(CLIENT, RUN, "P5", "verified", result_ref=f"runs/{RUN}/results/p5.json")
        with self.assertRaises(Refusal):
            w.module.mark_stage(CLIENT, RUN, "P9", "done", result_ref=f"runs/{RUN}/results/p9.json")
        with self.assertRaises(NoClient):
            w.module.mark_stage("", RUN, "P0", "done", result_ref=f"runs/{RUN}/results/p0.json")
        self.assertEqual("running", support.epic(w)["body"]["status"])
        self.assertEqual("waiting_on_dependency", support.stages(w)["P5"]["state"])
        done = w.module.mark_stage(CLIENT, RUN, "P0", "done", result_ref=f"runs/{RUN}/results/p0.json")
        self.assertEqual("done", done["body"]["stages"][0]["state"])
        same = w.module.mark_stage(CLIENT, RUN, "P0", "done", result_ref=f"runs/{RUN}/results/p0.json")
        self.assertEqual(done["revision"], same["revision"], "a repeated outcome writes nothing")

    def test_duplicate_stage_and_repeated_requests_make_no_second_job_or_card(self):
        w = support.World(self)
        first = w.module.handle(support.start_command())
        second = w.module.handle(support.start_command())
        self.assertEqual(first["details"], second["details"])
        self.assertEqual([("queue", "offer.confirm"), ("post", "offer.confirm")],
                         [(c["call"], c["step"]) for c in w.work_orders.calls])
        complete_all(w)
        self.assertEqual("done", support.epic(w)["body"]["status"])
        queue_calls = [c for c in w.work_orders.calls if c["call"] == "queue"]
        post_calls = [c for c in w.work_orders.calls if c["call"] == "post"]
        self.assertEqual([sop07.STAGE_ROWS[s]["step"] for s in sop07.STAGES], [c["step"] for c in queue_calls])
        self.assertEqual([sop07.STAGE_ROWS[s]["step"] for s in sop07.STAGES], [c["step"] for c in post_calls])
        self.assertEqual(7, len(queue_calls))
        self.assertEqual(7, len(post_calls))
        self.assertEqual(7, len(w.store.jobs(CLIENT, RUN)))
        entries = support.stages(w)
        self.assertEqual(7, len(entries))
        self.assertEqual(7, len({entry["slug"] for entry in entries.values()}))
        revision, calls, card_ref = support.epic(w)["revision"], len(w.work_orders.calls), entries["P2"]["card_ref"]
        again = w.module.handle(support.start_command())
        self.assertEqual("done", again["state"])
        support.advance(w)
        self.assertTrue(w.module.post_stage(CLIENT, RUN, "P2")["posted"])
        self.assertEqual(card_ref, support.stages(w)["P2"]["card_ref"])
        self.assertEqual(calls, len(w.work_orders.calls), "no stage is queued or posted twice")
        self.assertEqual(revision, support.epic(w)["revision"], "a repeated request writes nothing")

    def _reach_p4(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        support.finish_stage(w, "P0")
        support.advance(w)
        support.finish_stage(w, "P1")
        support.advance(w)
        support.finish_stage(w, "P2")
        support.finish_stage(w, "P2e")
        w.module.mark_stage(CLIENT, RUN, "P2", "approved", result_ref=f"runs/{RUN}/results/p2-approved.json")
        w.module.mark_stage(CLIENT, RUN, "P2e", "approved", result_ref=f"runs/{RUN}/results/p2e-approved.json")
        support.advance(w)
        support.finish_stage(w, "P3")
        support.advance(w)
        return w

    def test_terminal_job_failure_stops_the_parent_and_never_finishes_it(self):
        w = self._reach_p4()
        p4_job = support.stages(w)["P4"]["job_id"]
        failed_job = support.fail_stage(w, "P4")
        self.assertEqual(p4_job, failed_job["job_id"])
        calls_before = len(w.work_orders.calls)
        support.advance(w)
        record = support.epic(w)
        body = record["body"]
        self.assertEqual("failed", body["status"])
        self.assertTrue(body["halted"])
        self.assertFalse(body["live_allowed"])
        self.assertEqual(ROLLBACK_FILE, body["rollback_file"])
        self.assertEqual("P4", body["rollback"]["failed_stage"])
        self.assertEqual("p4-build", body["rollback"]["triggered_by_stage"])
        self.assertEqual(p4_job, body["rollback"]["failed_task_id"])
        expected_key = hashlib.sha256(f"epic:run-a:p4-build".encode("utf-8")).hexdigest()
        self.assertEqual(expected_key, body["rollback"]["idempotency_key"])
        entries = support.stages(w)
        self.assertIsNone(entries["P5"]["job_id"], "P5 is never queued after a terminal failure")
        self.assertFalse(entries["P5"]["posted"])
        self.assertEqual(calls_before, len(w.work_orders.calls), "no downstream job or card is posted")
        self.assertFalse(w.gate.may_start(CLIENT, RUN, "P5")["allowed"])
        rollback_doc = json.loads(w.host.fetch_file(CLIENT, RUN, ROLLBACK_FILE))
        self.assertEqual("p4-build", rollback_doc["triggered_by_stage"])
        self.assertEqual(p4_job, rollback_doc["failed_task_id"])
        self.assertEqual("epic:run-a", rollback_doc["parent_task_id"])
        self.assertEqual(expected_key, rollback_doc["idempotency_key"])

        revision, raw = record["revision"], w.host.fetch_file(CLIENT, RUN, ROLLBACK_FILE)
        again = w.module.handle(support.start_command())
        self.assertEqual(("failed", "check_failed", "never"), (again["state"], again["failure_code"], again["retry"]))
        self.assertTrue(again["recovery_action"])
        self.assertEqual(calls_before, len(w.work_orders.calls))
        self.assertEqual(revision, support.epic(w)["revision"])
        self.assertEqual(raw, w.host.fetch_file(CLIENT, RUN, ROLLBACK_FILE))
        marked = w.module.mark_stage(CLIENT, RUN, "P5", "done", result_ref=f"runs/{RUN}/results/p5.json")
        self.assertEqual("failed", marked["body"]["status"], "a failed parent never finishes")
        self.assertNotEqual("done", support.stages(w)["P5"]["state"])
        blocked = w.module.post_stage(CLIENT, RUN, "P5")
        self.assertFalse(blocked["posted"])
        self.assertIn("failed", blocked["reason"])
        self.assertEqual(calls_before, len(w.work_orders.calls))

    def test_mark_stage_failure_runs_the_existing_rollback_once(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        p0_job = support.stages(w)["P0"]["job_id"]
        failure = {
            "reason": "P0 could not confirm the offer facts.",
            "autosaved_pages": [{"funnel_id": "funnel-1", "page_id": "page-1", "baseline": {"a": 1},
                                 "current_version": 2}],
            "ecosystem_objects": [{"type": "calendar", "id": "cal-1", "qc_passed": False},
                                  {"type": "workflow", "id": "wf-1", "qc_passed": True}],
            "test_contact_id": "contact-1",
        }
        saved = w.module.mark_stage(CLIENT, RUN, "P0", "failed", failure=failure)
        body = saved["body"]
        self.assertEqual("failed", body["status"])
        self.assertEqual("failed", body["stages"][0]["state"])
        self.assertEqual("P0 could not confirm the offer facts.", body["stages"][0]["reason"])
        self.assertEqual("p0-offer-spec", body["rollback"]["triggered_by_stage"])
        self.assertEqual(p0_job, body["rollback"]["failed_task_id"])
        expected_key = hashlib.sha256(b"epic:run-a:p0-offer-spec").hexdigest()
        self.assertEqual(expected_key, body["rollback"]["idempotency_key"])
        doc = json.loads(w.host.fetch_file(CLIENT, RUN, ROLLBACK_FILE))
        self.assertEqual("p0-offer-spec", doc["triggered_by_stage"])
        self.assertEqual(p0_job, doc["failed_task_id"])
        self.assertEqual("epic:run-a", doc["parent_task_id"])
        self.assertEqual(expected_key, doc["idempotency_key"])
        self.assertTrue(doc["test_contact_deleted"])
        self.assertEqual([{"type": "calendar", "id": "cal-1", "already_done": False}], doc["objects_deleted"])
        actions = doc["actions_taken"]
        self.assertIn({"action": "keep_verified_object", "type": "workflow", "id": "wf-1"}, actions)
        self.assertIn({"action": "revert_page", "page_id": "page-1", "skipped": "no_reverter"}, actions)
        self.assertEqual([], doc["baseline_md5_confirmed"])
        revision, raw, calls = saved["revision"], w.host.fetch_file(CLIENT, RUN, ROLLBACK_FILE), len(w.work_orders.calls)
        again = w.module.mark_stage(CLIENT, RUN, "P0", "failed", failure=failure)
        self.assertEqual(revision, again["revision"])
        support.advance(w)
        self.assertEqual(revision, support.epic(w)["revision"])
        self.assertEqual(raw, w.host.fetch_file(CLIENT, RUN, ROLLBACK_FILE))
        self.assertEqual(calls, len(w.work_orders.calls))
        self.assertIsNone(support.stages(w)["P1"]["job_id"])

    def test_advancing_a_stage_updates_the_parent_status(self):
        w = self._reach_p4()
        support.finish_stage(w, "P4", status="verified")
        support.advance(w)
        support.finish_stage(w, "P5")
        self.assertEqual("running", support.epic(w)["body"]["status"])
        w.module.post_stage(CLIENT, RUN, "P5")  # reads P5's finished job, the last one
        body = support.epic(w)["body"]
        self.assertEqual("done", _recompute(body))
        self.assertEqual(_recompute(body), body["status"])

    def test_a_failed_parent_stays_failed_when_a_later_stage_is_advanced(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        w.module.mark_stage(CLIENT, RUN, "P0", "failed")
        w.module.post_stage(CLIENT, RUN, "P1")
        self.assertEqual("failed", support.epic(w)["body"]["status"])
        # With no stage left saying failed, only the stored parent status keeps the funnel failed.
        plant_state(w, "P0", "queued")
        w.module.post_stage(CLIENT, RUN, "P1")
        self.assertEqual("failed", support.epic(w)["body"]["status"])

    def test_a_failed_stage_keeps_its_result_ref(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        self.assertEqual("waiting_on_dependency", support.stages(w)["P1"]["state"])
        # A new stage already waits, so only a stage stored otherwise shows that advance puts it back to waiting.
        plant_state(w, "P1", "queued")
        support.advance(w)
        self.assertEqual("waiting_on_dependency", support.stages(w)["P1"]["state"])
        run_file = f"runs/{RUN}/results/p0-failed.json"
        w.module.mark_stage(CLIENT, RUN, "P0", "failed", result_ref=run_file)
        self.assertEqual(("failed", run_file),
                         (support.stages(w)["P0"]["state"], support.stages(w)["P0"]["result_ref"]))

    def test_a_complete_funnel_is_done_but_never_live(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        complete_all(w)
        body = support.epic(w)["body"]
        self.assertEqual("done", body["status"])
        self.assertFalse(body["halted"])
        self.assertFalse(body["live_allowed"], "a separate owner LIVE permission is required")
        self.assertIn("LIVE", body["live_permission"])
        campaign = w.store.get(CLIENT, "campaign", RUN)
        self.assertEqual(("draft", "absent"), (campaign["build_state"], campaign["provider_delivery_state"]))
        self.assertEqual([], w.host.children)
        self.assertEqual([], w.host.sent)
        self.assertEqual({}, w.host.messages)


class TestRowA4A5WorkOrdersAndStore(unittest.TestCase):
    """F08-A4 and F08-A5: K06 work orders, six cards at most, jobs before cards, store catches up."""

    def test_every_stage_is_a_job_before_k06_posts_its_card_and_six_cards_at_most(self):
        w = support.World(self, host=support.ForbiddenHost())  # any host use fails the test
        w.module.handle(support.start_command())
        complete_all(w)
        calls = w.work_orders.calls
        queue_steps = [c["step"] for c in calls if c["call"] == "queue"]
        post_steps = [c["step"] for c in calls if c["call"] == "post"]
        expected = [sop07.STAGE_ROWS[s]["step"] for s in sop07.STAGES]
        self.assertEqual(expected, queue_steps)
        self.assertEqual(expected, post_steps)
        self.assertTrue(all(row["in_store"] for row in w.work_orders.in_store_at_post),
                        "every card is posted only after its job is in the store")
        for stage, fixed in ((s, sop07.STAGE_ROWS[s]) for s in sop07.STAGES):
            before = next(i for i, c in enumerate(calls) if c["call"] == "queue" and c["step"] == fixed["step"])
            after = next(i for i, c in enumerate(calls) if c["call"] == "post" and c["step"] == fixed["step"])
            self.assertLess(before, after, stage)
        jobs = {job["step"]: job for job in w.store.jobs(CLIENT, RUN)}
        self.assertEqual(7, len(jobs))
        for stage in sop07.STAGES:
            fixed = sop07.STAGE_ROWS[stage]
            job = jobs[fixed["step"]]
            self.assertEqual(stage, job["inputs"]["stage"])
            self.assertEqual(fixed["slug"], job["inputs"]["slug"])
            self.assertEqual(fixed["artifact"], job["inputs"]["artifact"])
            self.assertEqual(fixed["action"], job["action"])
            self.assertEqual("agent", job["doer"])
            self.assertEqual(fixed["department"], job["department"])
            self.assertNotIn(job["department"], sop07.MAIN_AGENT_NAMES,
                             "a SOP-07 card is never given to the main agent as the worker")
            self.assertEqual(BOARD_STAGE[stage], w.reporter.stage_of(job["step"]))
        entries = support.stages(w)
        self.assertTrue(all(entry["posted"] and entry["card_ref"] for entry in entries.values()))
        unique_cards = {entry["card_ref"] for entry in entries.values()}
        self.assertEqual(5, len(unique_cards), "five stage cards hold the seven work orders")
        self.assertLessEqual(1 + len(unique_cards), 6, "main card plus stage cards: six at most")
        self.assertEqual({(CLIENT, RUN, BOARD_STAGE[stage]) for stage in sop07.STAGES},
                         set(w.work_orders.cards), "each work order is tucked under its stage card")
        self.assertEqual({"sales", "marketing", "graphics", "web-development", "crm"},
                         {job["department"] for job in jobs.values()})
        self.assertEqual(7, len(w.work_orders.in_store_at_post))

    def test_posting_all_seven_at_once_fails_for_the_six_not_due(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        answers = {stage: w.module.post_stage(CLIENT, RUN, stage) for stage in sop07.STAGES}
        self.assertTrue(answers["P0"]["posted"])
        for stage in sop07.STAGES[1:]:
            self.assertFalse(answers[stage]["posted"], stage)
            self.assertTrue(answers[stage]["reason"], stage)
        self.assertIn("P0 is not done yet.", answers["P1"]["reason"])
        self.assertIn("P1 is not done yet.", answers["P2"]["reason"])
        self.assertIn("P1 is not done yet.", answers["P2e"]["reason"])
        self.assertIn("P2 is not approved yet.", answers["P3"]["reason"])
        self.assertIn("P2 is not approved yet.", answers["P4"]["reason"])
        self.assertIn("P3 is not done yet.", answers["P4"]["reason"])
        self.assertIn("P2e is not approved yet.", answers["P5"]["reason"])
        self.assertIn("P4 is not verified yet.", answers["P5"]["reason"])
        self.assertEqual(1, len(w.store.jobs(CLIENT, RUN)))
        self.assertEqual(1, len(w.work_orders.cards))

    def test_board_unreachable_carries_on_from_the_store_and_cards_catch_up_in_order(self):
        w = support.World(self, board="down")
        result = w.module.handle(support.start_command())
        self.assertEqual("done", result["state"], "the run starts from the store with the board down")
        self.assertEqual(1, len(w.store.jobs(CLIENT, RUN)))
        self.assertEqual({}, w.work_orders.cards)
        entries = support.stages(w)
        self.assertFalse(entries["P0"]["posted"])
        self.assertEqual("queued", entries["P0"]["state"])

        job0 = support.finish_oldest_job(w)
        self.assertEqual("offer.confirm", job0["step"])
        support.advance(w)
        job1 = support.finish_oldest_job(w)
        self.assertEqual("pages.plan", job1["step"])
        support.advance(w)
        job2 = support.finish_oldest_job(w)
        job2e = support.finish_oldest_job(w)
        self.assertEqual(["ads.write", "ads.draft"], [job2["step"], job2e["step"]])
        w.module.mark_stage(CLIENT, RUN, "P2", "approved", result_ref=f"runs/{RUN}/results/p2-approved.json")
        w.module.mark_stage(CLIENT, RUN, "P2e", "approved", result_ref=f"runs/{RUN}/results/p2e-approved.json")
        support.advance(w)
        job3 = support.finish_oldest_job(w)
        self.assertEqual("pictures.make", job3["step"])
        support.advance(w)
        job4 = support.finish_oldest_job(w)
        self.assertEqual("page.assemble", job4["step"])
        w.module.mark_stage(CLIENT, RUN, "P4", "verified", result_ref=f"runs/{RUN}/results/p4-verified.json")
        support.advance(w)
        job5 = support.finish_oldest_job(w)
        self.assertEqual("follow_up.draft", job5["step"])
        support.advance(w)
        self.assertEqual("done", support.epic(w)["body"]["status"])
        jobs = w.store.jobs(CLIENT, RUN)
        self.assertEqual(7, len(jobs))
        self.assertTrue(all(job["state"] == "done" for job in jobs))
        self.assertEqual({}, w.work_orders.cards, "no card was posted while the board was down")
        self.assertTrue(all(not entry["posted"] for entry in support.stages(w).values()))

        before = len(w.work_orders.calls)
        w.work_orders.board = "up"
        support.advance(w)
        posted_now = [c for c in w.work_orders.calls[before:] if c["call"] == "post" and c["posted"]]
        self.assertEqual([sop07.STAGE_ROWS[s]["step"] for s in sop07.STAGES],
                         [c["step"] for c in posted_now], "the cards catch up in SOP order")
        entries = support.stages(w)
        self.assertTrue(all(entry["posted"] and entry["card_ref"] for entry in entries.values()))
        self.assertEqual(5, len({entry["card_ref"] for entry in entries.values()}))
        self.assertLessEqual(1 + len({entry["card_ref"] for entry in entries.values()}), 6)
        self.assertEqual("done", support.epic(w)["body"]["status"])
        self.assertTrue(all(job["state"] == "done" for job in w.store.jobs(CLIENT, RUN)))

    def test_drive_it_myself_keeps_the_job_in_the_store_and_posts_no_card(self):
        w = support.World(self, working_mode="drive_it_myself")
        result = w.module.handle(support.start_command())
        self.assertEqual("done", result["state"])
        jobs = w.store.jobs(CLIENT, RUN)
        self.assertEqual(1, len(jobs))
        self.assertEqual("queued", jobs[0]["state"])
        entries = support.stages(w)
        self.assertFalse(entries["P0"]["posted"])
        self.assertEqual({}, w.work_orders.cards)
        self.assertTrue(entries["P0"]["reason"])


class TestStartAndReuse(unittest.TestCase):
    """The full_funnel.start action's refusals and the reuse of verified F06 offer facts."""

    def test_missing_campaign_wrong_target_wrong_scope_and_offer_mismatch_are_refused(self):
        empty = support.World(self, seed_campaign=False)
        answer = empty.module.handle(support.start_command())
        self.assertEqual(("refused", "missing_prerequisite"), (answer["state"], answer["failure_code"]))
        self.assertIsNone(support.epic(empty))

        w = support.World(self)
        wrong_target = support.start_command()
        wrong_target["target"] = {"kind": "funnel", "id": RUN}
        self.assertEqual("invalid_input", w.module.handle(wrong_target)["failure_code"])
        self.assertEqual("invalid_input", w.module.handle(support.start_command(location_id="location-b"))["failure_code"])
        stale = w.module.handle(support.start_command(inputs={"offer_revision": 2}))
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                         (stale["state"], stale["failure_code"], stale["retry"]))
        self.assertIsNone(support.epic(w))

    def test_repeat_start_is_idempotent_and_a_changed_offer_conflicts(self):
        w = support.World(self)
        first = w.module.handle(support.start_command())
        revision = support.epic(w)["revision"]
        second = w.module.handle(support.start_command())
        self.assertEqual("done", second["state"])
        self.assertEqual(first["details"], second["details"])
        self.assertEqual(revision, support.epic(w)["revision"])
        self.assertEqual(1, len(w.store.jobs(CLIENT, RUN)))
        w.store.put("campaign", contract_tests.example("campaign", revision=2, offer_revision=2))
        changed = w.module.handle(support.start_command(inputs={"offer_revision": 2}))
        self.assertEqual(("refused", "conflict", "after_fresh_diff"),
                         (changed["state"], changed["failure_code"], changed["retry"]))
        self.assertEqual(1, support.epic(w)["body"]["offer_revision"])

    def test_verified_offer_is_reused_only_when_confirmed_and_at_the_same_revision(self):
        w = support.World(self)
        w.module.handle(support.start_command())
        expected = {"record_id": "run-a", "revision": 1, "name": "Evening class"}
        self.assertEqual(expected, support.epic(w)["body"]["offer_ref"])
        p0 = next(job for job in w.store.jobs(CLIENT, RUN) if job["step"] == "offer.confirm")
        self.assertEqual(expected, p0["inputs"]["reuse_offer"])
        support.finish_stage(w, "P0")
        support.advance(w)
        p1 = next(job for job in w.store.jobs(CLIENT, RUN) if job["step"] == "pages.plan")
        self.assertEqual(expected, p1["inputs"]["reuse_offer"])

        none = support.World(self, intake=False)
        none.module.handle(support.start_command())
        self.assertIsNone(support.epic(none)["body"]["offer_ref"])
        job = next(j for j in none.store.jobs(CLIENT, RUN) if j["step"] == "offer.confirm")
        self.assertNotIn("reuse_offer", job["inputs"])

        for case in (support.offer_record(revision=2), support.offer_record(confirmed=False)):
            other = support.World(self, intake=support.ModuleStandIn("intake", answers={"offer": case}))
            other.module.handle(support.start_command())
            self.assertIsNone(support.epic(other)["body"]["offer_ref"], case["body"]["confirmed"])
            job = next(j for j in other.store.jobs(CLIENT, RUN) if j["step"] == "offer.confirm")
            self.assertNotIn("reuse_offer", job["inputs"])


if __name__ == "__main__":
    unittest.main()
