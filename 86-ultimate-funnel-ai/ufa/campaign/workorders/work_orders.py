"""K06: work orders and the job queue. One job per due step, one work order per stage.

Every due step of a "do it for me" run is written as a job in F04's store (`queue_step`), where any
runner can claim it once. When an agent of a department does the step, `post_work_order` posts one
work order card for that stage to Command Center's `POST /api/tasks/ingest`, tucked under the stage
card K01 made, with the department named and the fixed work-order text of F07's INSTRUCTIONS.md as
its body. The card's key is the run plus the stage, and its body is built from stored fields only
with no clock time in it, so a repeat returns the same card and is never refused.

One card per stage is kept as a stored record of kind `work_order_card`, keyed by the client, run
and stage, so the same stage never gets a second work order, even from another process.

Posting goes through the host (`host.run_child`) with Command Center's address and bearer named as
settings; the child is `post_card.py` in this folder, standard library only. Command Center
unreachable, absent, or the board switch `FUNNEL_BOARD_DISABLED=1` on: nothing is posted, the job
stays queued, and the returned reason carries "Say go and I will do the next step."
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from ufa.campaign.handoffs.sop07 import finished_by
from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NotAvailable, StaleRevision
from ufa.core.contracts.records import time_text

CARD_KIND = "work_order_card"
SOURCE = "funnel-work-order"
POST_CARD = Path(__file__).with_name("post_card.py")
GO_LINE = "Say go and I will do the next step."
# The child names these settings of the box: the address and the bearer F02's note asks for.
BOARD_SETTINGS = ("MISSION_CONTROL_URL", "MC_API_TOKEN")
OPTIONAL_SETTINGS = ("WEBHOOK_SECRET", "CC_WEBHOOK_SECRET", "FUNNEL_BOARD_DISABLED", "CC_BOARD_TIMEOUT")

# K01's stage card titles on the board (spec, "One campaign on the board").
STAGE_CARD_TITLES = {"plan": "Plan", "ads": "Ads", "pictures": "Pictures", "pages": "Pages",
                     "follow-up": "Follow-up and tracking"}
# What finished means for each stage: fixed words from stored facts, no clock time.
STAGE_FINISHED = {
    "plan": "The offer, the audiences and the page plan are confirmed and their result file is saved under the run folder.",
    "ads": "The approved ads are drafted and launched, and their result file is saved under the run folder.",
    "pictures": "Every ordered picture is made, checked and stored, and its result file is saved under the run folder.",
    "pages": "The pages are built, checked, looked at, installed and published, and their result file is saved under the run folder.",
    "follow-up": "The forms, fields, tags, tracking and follow-up are set up, and their result file is saved under the run folder.",
}
# The fixed work-order text of F07's INSTRUCTIONS.md, with the stored values filled in. The Exact command
# line is the run script's own line (INT1FU2-A4), filled with this order's client, run and action; the
# Inputs line holds the action's inputs for the inputs file it names. A credential never goes in either.
WORK_ORDER_TEXT = (
    "Work order for the next stage of this campaign.\n\n"
    "Department: {department}\n"
    "Campaign: {run_id}\n"
    "Stage: {stage}\n"
    "Job: {job_id}\n"
    "Exact command: python3 -m ufa.campaign.commands.run --client {client_id} --run {run_id} --action {action} --inputs-file inputs.json\n"
    "Inputs: {inputs}\n"
    "What finished means: {finished}\n"
    "Register the result file as this card's deliverable.\n"
    "This work order is tucked under its stage card and covers this stage once, never once per step."
)
REASONS = {
    "not_agent": "No agent of a department does this step.",
    "not_queued": "This step is not a job in the store yet.",
    "unreachable": "Command Center cannot be reached. " + GO_LINE,
    "absent": "Command Center is not set up on this machine. " + GO_LINE,
    "disabled": "The board is switched off. " + GO_LINE,
    "waiting": "The stage card is not on the board yet. " + GO_LINE,
    "refused": "Command Center refused this work order. " + GO_LINE,
}


def _utcnow():
    return datetime.now(timezone.utc)


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


class WorkOrders:
    """The real K06 module behind F01's WorkOrders interface."""

    def __init__(self, store, *, stage_reporter, now=None, host=None, board=None):
        """`store` is F04, `stage_reporter` is K03. With no `board` given, posting goes through the
        host; `board="up"` gives an in-process card and `board="down"` none (tests only)."""
        self.store = store
        self.reporter = stage_reporter
        self.now = now or _utcnow
        self.host = host
        self.board = board

    # ---- the queue: every due step is one job in the store -------------------------------------
    def queue_step(self, campaign, step, action, inputs, *, doer, department=None, origin=None):
        """Write the step into the store's queue once and return its job."""
        campaign = records.check("campaign", campaign)
        digest = hashlib.sha256(records.canonical(
            [campaign["client_id"], campaign["run_id"], step, action, inputs]).encode("utf-8")).hexdigest()[:24]
        job = records.new(
            "job", **{key: campaign[key] for key in records.SCOPE},
            job_id=f"job:{digest}", request_key=f"step:{digest}", step=step, action=action, inputs=inputs,
            doer=doer, department=department, state="queued", created_at=time_text(self.now()),
            runner=None, claimed_until=None, result_ref=None, **({"origin": origin} if origin else {}))
        return self.store.add_job(job)

    # ---- the work order: at most one per stage, posted from the job row ------------------------
    def post_work_order(self, campaign, job):
        """Post the stage's one work order card. Returns a `work_order` shape."""
        campaign = records.check("campaign", campaign)
        job = records.check("job", job)
        client_id, run_id = campaign["client_id"], campaign["run_id"]
        stage = self.reporter.stage_of(job["step"])
        refused = {"posted": False, "card_ref": None, "job_id": job["job_id"]}
        if (stage not in STAGE_FINISHED or not job["department"]
                or not self.reporter.work_order_allowed(campaign, job["doer"], job.get("origin"))):
            return self._answer(refused, REASONS["not_agent"])
        stored = next((row for row in self.store.jobs(client_id, run_id) if row["job_id"] == job["job_id"]), None)
        if stored is None:
            return self._answer(refused, REASONS["not_queued"])
        if not stored["department"] or not self.reporter.work_order_allowed(campaign, stored["doer"], stored.get("origin")):
            return self._answer(refused, REASONS["not_agent"])
        record_id = self._stage_record_id(campaign, stage)
        known = self.store.get(client_id, CARD_KIND, record_id)
        if known:
            return self._answer({**refused, "posted": True, "card_ref": known["body"]["card_ref"]}, None)
        if self.board == "down":
            return self._answer(refused, REASONS["unreachable"])
        if self.board == "up":
            card_ref = "card-" + record_id[len("wo-"):]
            the_ref = self._keep_card(campaign, stage, record_id, card_ref, stored)
            return self._answer({**refused, "posted": True, "card_ref": the_ref}, None)
        if self.host is None:
            return self._answer(refused, REASONS["unreachable"])
        answer = self._post(campaign, stage, stored)
        if answer.get("state") != "posted":
            return self._answer(refused, REASONS.get(answer.get("state"), REASONS["unreachable"]))
        if not _is_id(answer.get("card_id")):
            return self._answer(refused, REASONS["refused"])
        the_ref = self._keep_card(campaign, stage, record_id, answer["card_id"], stored)
        return self._answer({**refused, "posted": True, "card_ref": the_ref}, None)

    # ---- helpers -------------------------------------------------------------------------------
    @staticmethod
    def _answer(base, reason):
        return records.check_shape("work_order", {**base, "reason": reason})

    @staticmethod
    def _stage_record_id(campaign, stage):
        digest = hashlib.sha256(records.canonical(
            [campaign["client_id"], campaign["run_id"], stage]).encode("utf-8")).hexdigest()[:32]
        return f"wo-{digest}"

    @staticmethod
    def _idempotency_key(campaign, stage):
        """Its key is the run plus the stage, so a repeat is the same request."""
        return f"{campaign['run_id']}:{stage}"

    def _message(self, campaign, stage, job):
        asked = finished_by(job) or job
        description = WORK_ORDER_TEXT.format(
            department=job["department"], client_id=campaign["client_id"], run_id=campaign["run_id"], stage=stage,
            job_id=job["job_id"], action=asked["action"], inputs=records.canonical(asked["inputs"]),
            finished=STAGE_FINISHED[stage])
        return {
            "client_id": campaign["client_id"],
            "run_id": campaign["run_id"],
            "campaign_id": f"ufa-{campaign['run_id']}",
            "stage": stage,
            "stage_title": STAGE_CARD_TITLES[stage],
            "department": job["department"],
            "job_id": job["job_id"],
            "title": f"Work order for the {stage} stage, campaign {campaign['run_id']}",
            "description": description,
            "idempotency_key": self._idempotency_key(campaign, stage),
            "source": SOURCE,
        }

    def _post(self, campaign, stage, job):
        """Ask the host's child to post the card. Never raises for a board problem."""
        try:
            child = self.host.run_child(
                [sys.executable, str(POST_CARD)], settings=BOARD_SETTINGS, optional_settings=OPTIONAL_SETTINGS,
                input_text=records.canonical(self._message(campaign, stage, job)), timeout_seconds=60)
        except NotAvailable:
            return {"state": "unreachable"}
        if not isinstance(child, dict) or child.get("timed_out") or child.get("exit_code") != 0:
            return {"state": "unreachable"}
        lines = str(child.get("output") or "").strip().splitlines()
        try:
            answer = json.loads(lines[-1]) if lines else None
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            return {"state": "unreachable"}
        return answer

    def _keep_card(self, campaign, stage, record_id, card_ref, job):
        record = records.new(
            "stored_record", **{key: campaign[key] for key in records.SCOPE},
            kind=CARD_KIND, record_id=record_id, revision=1,
            body={"stage": stage, "department": job["department"], "job_id": job["job_id"], "card_ref": card_ref})
        try:
            self.store.put(CARD_KIND, record)
            return card_ref
        except StaleRevision:
            kept = self.store.get(campaign["client_id"], CARD_KIND, record_id)
            if kept is None:
                raise
            return kept["body"]["card_ref"]
