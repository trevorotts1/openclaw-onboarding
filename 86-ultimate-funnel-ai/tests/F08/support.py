"""Fixtures and stand-ins for F08 tests: one run, the K06 stand-in as a spy, a host that refuses use.

No real process, network, browser or credential is used. Every run lives in a throwaway folder the
test owns; the store, stage reporter and work orders are F01's stand-ins, and OpenClawHostStandIn
answers anything the rollback code needs from the run folder.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parents[1]          # 86-ultimate-funnel-ai
REPO_ROOT = HERE.parents[2]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from ufa.core.contracts import contract_tests, records, tables  # noqa: E402
from ufa.core.contracts.stand_ins import (Clock, ModuleStandIn, OpenClawHostStandIn, StageReporterStandIn,  # noqa: E402
                                          StoreStandIn, WorkOrdersStandIn)
from ufa.campaign.handoffs.module import FullFunnel, FullFunnelGate  # noqa: E402

CLIENT, RUN, LOCATION, WORKSPACE = "client-a", "run-a", "location-a", "workspace-a"
SOP07_PATH = REPO_ROOT / "23-ai-workforce-blueprint" / "master-orchestrator-dept" / \
    "SOP-07-Full-Funnel-Build-Orchestration.md"


class ForbiddenHost:
    """A host that fails loudly if F08 touches it: this feature posts no card by itself."""

    name = "forbidden"

    def __getattr__(self, name):
        def call(*args, **kwargs):
            raise AssertionError(f"F08 called host.{name}; every card goes through K06 only")
        return call


class SpyWorkOrders(WorkOrdersStandIn):
    """K06's stand-in, recording every queue and post, and whether the job was in the store first."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calls = []
        self.in_store_at_post = []

    def queue_step(self, campaign, step, action, inputs, **more):
        job = super().queue_step(campaign, step, action, inputs, **more)
        self.calls.append({"call": "queue", "step": step, "job_id": job["job_id"],
                           "department": more.get("department"), "doer": more.get("doer")})
        return job

    def post_work_order(self, campaign, job):
        present = any(row["job_id"] == job["job_id"] for row in self.store.jobs(campaign["client_id"], campaign["run_id"]))
        self.in_store_at_post.append({"step": job["step"], "in_store": present})
        answer = super().post_work_order(campaign, job)
        self.calls.append({"call": "post", "step": job["step"], "job_id": job["job_id"],
                           "posted": answer["posted"], "card_ref": answer["card_ref"]})
        return answer


class World:
    """One prepared campaign run and its F08 module and gate."""

    def __init__(self, test_case=None, *, board="up", working_mode="do_it_for_me", seed_campaign=True,
                 intake="default", host=None, work_orders=None):
        self.clock = Clock()
        self.folder = Path(tempfile.mkdtemp(prefix="f08-"))
        if test_case is not None:
            test_case.addCleanup(shutil.rmtree, str(self.folder), True)
        self.host = host if host is not None else OpenClawHostStandIn(self.folder)
        self.store = StoreStandIn(host=self.host, now=self.clock)
        self.reporter = StageReporterStandIn()
        self.campaign = contract_tests.example("campaign", working_mode=working_mode)
        if seed_campaign:
            self.store.put("campaign", self.campaign)
        self.intake = ModuleStandIn("intake") if intake == "default" else (None if intake is False else intake)
        self.work_orders = work_orders if work_orders is not None else SpyWorkOrders(
            self.store, stage_reporter=self.reporter, now=self.clock, board=board)
        self.module = FullFunnel(self.store, self.work_orders, host=self.host, intake=self.intake, now=self.clock)
        self.gate = FullFunnelGate(self.store, now=self.clock)


def start_command(**changes):
    """A valid full_funnel.start Command for client-a / run-a, from the action's frozen example."""
    inputs = changes.pop("inputs", None)
    command = contract_tests.command("full_funnel.start", **changes)
    if inputs is not None:
        command["inputs"] = inputs
    return command


def advance(world):
    return world.module.advance(CLIENT, RUN)


def ceo_command(**changes):
    return start_command(principal={"kind": "agent", "id": "master-orchestrator"}, **changes)


def epic(world, client=CLIENT, run=RUN):
    return world.store.get(client, "funnel_epic", run)


def stages(world, client=CLIENT, run=RUN):
    record = epic(world, client, run)
    return {entry["stage"]: entry for entry in record["body"]["stages"]} if record else {}


def offer_record(*, revision=1, confirmed=True, record_id=None, client=CLIENT, run=RUN):
    """A stored F06 `offer` record for tests that plant one."""
    return records.new("stored_record", client_id=client, workspace_id=WORKSPACE, location_id=LOCATION,
                       run_id=run, kind="offer", record_id=record_id or f"{run}:offer", revision=revision,
                       body={**tables.examples()["shapes"]["offer"], "confirmed": confirmed})


def finish_oldest_job(world, *, state="done", client=CLIENT, run=RUN, runner="runner-1",
                      result_ref="auto"):
    """Claim the oldest queued job of the run and finish it. A done job gets a reachable result_ref."""
    job = world.store.claim_job(client, runner, 60, run_id=run)
    if job is None:
        raise AssertionError("no queued job to claim")
    if result_ref == "auto":
        slug = job["step"].replace(".", "-")
        result_ref = f"runs/{run}/results/{slug}.json" if state == "done" else None
    return world.store.finish_job(client, job["job_id"], runner, state, result_ref=result_ref)


def finish_stage(world, stage, *, status="done", result_ref="auto"):
    """Finish the queued job of `stage` and, for approved/verified, record the stage's status."""
    entry = stages(world)[stage]
    job = finish_oldest_job(world)
    if job["job_id"] != entry["job_id"]:
        raise AssertionError(f"expected the job of {stage}, claimed {job['step']}")
    if result_ref == "auto":
        result_ref = f"runs/{RUN}/results/{entry['slug']}.json"
    if status in ("approved", "verified"):
        world.module.mark_stage(CLIENT, RUN, stage, status, result_ref=result_ref)
    return job


def fail_stage(world, stage):
    """Finish the queued job of `stage` as failed."""
    entry = stages(world)[stage]
    job = finish_oldest_job(world, state="failed")
    if job["job_id"] != entry["job_id"]:
        raise AssertionError(f"expected the job of {stage}, claimed {job['step']}")
    return job
