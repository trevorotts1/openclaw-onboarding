"""SOP-07 full-funnel coordination (F08): the fixed stage table and its dependency gates.

The slugs, departments, artifacts and depends-on edges come from
23-ai-workforce-blueprint/master-orchestrator-dept/SOP-07-Full-Funnel-Build-Orchestration.md
(Steps 2, 3 and 5) and the spec's seven-card note. Each stage uses one fixed step name so K03 places
its work order under the right stage card (P0 and P1 Plan, P2 and P2e Ads, P3 Pictures, P4 Pages,
P5 Follow-up and tracking), and each job carries a real action from the frozen actions table.
"""
from __future__ import annotations

# The seven SOP-07 stages, in the order a campaign walks them.
STAGES = ("P0", "P1", "P2", "P2e", "P3", "P4", "P5")

# A stage in any of these states counts as complete for a dependent.
DONE_STATES = ("done", "approved", "verified")

# Which recorded states satisfy a "done" dependency. SOP-07 Step 4: done, APPROVED or verified.
SATISFIES = {
    "done": ("done", "approved", "verified"),
    "approved": ("approved",),
    "verified": ("verified",),
}

# SOP-07 Step 3 table: slug, department and Depends on, plus the card mapping and work-order step.
# "requires" is the depends-on cell in its strict form: (stage, state that must be recorded).
STAGE_ROWS = {
    "P0": {
        "slug": "p0-offer-spec", "department": "sales", "artifact": "offer-spec.json",
        "depends_on": (), "requires": (),
        "board_stage": "plan", "step": "offer.confirm", "action": "offer.read_profile",
    },
    "P1": {
        "slug": "p1-funnel-spec", "department": "marketing", "artifact": "funnel-spec.json",
        "depends_on": ("P0",), "requires": (("P0", "done"),),
        "board_stage": "plan", "step": "pages.plan", "action": "destination.save",
    },
    "P2": {
        "slug": "p2-copy", "department": "marketing", "artifact": "copy.json",
        "depends_on": ("P1",), "requires": (("P1", "done"),),
        "board_stage": "ads", "step": "ads.write", "action": "page.build",
    },
    "P2e": {
        "slug": "p2e-email-copy", "department": "marketing", "artifact": "email-sequence.json",
        "depends_on": ("P1",), "requires": (("P1", "done"),),
        "board_stage": "ads", "step": "ads.draft", "action": "follow_up.write",
    },
    "P3": {
        "slug": "p3-assets", "department": "graphics", "artifact": "assets-manifest.json",
        "depends_on": ("P2",), "requires": (("P2", "approved"),),
        "board_stage": "pictures", "step": "pictures.make", "action": "picture.make",
    },
    "P4": {
        "slug": "p4-build", "department": "web-development", "artifact": "pages-manifest.json",
        "depends_on": ("P2", "P3"), "requires": (("P2", "approved"), ("P3", "done")),
        "board_stage": "pages", "step": "page.assemble", "action": "page_set.build",
    },
    "P5": {
        "slug": "p5-automation", "department": "crm", "artifact": "workflow-receipts.json",
        "depends_on": ("P2e", "P4"), "requires": (("P2e", "approved"), ("P4", "verified")),
        "board_stage": "follow-up", "step": "follow_up.draft", "action": "follow_up.draft",
    },
}

# The departments a work order may go to. Never the main agent (the CEO) as the worker.
MAIN_AGENT_NAMES = ("master-orchestrator", "ceo", "ai-ceo", "dept-ceo", "main")


def row(stage):
    """The fixed table row of one SOP-07 stage."""
    if stage not in STAGE_ROWS:
        raise KeyError(stage)
    return STAGE_ROWS[stage]


def dependency_names(stage):
    """The SOP-07 stages this stage depends on, as the table's Depends on column lists them."""
    return STAGE_ROWS[stage]["depends_on"]


def missing_for(stage, statuses):
    """One plain line for every dependency not yet met, or an empty list when the stage may start."""
    missing = []
    for dep, need in STAGE_ROWS[stage]["requires"]:
        got = statuses.get(dep)
        if got not in SATISFIES[need]:
            missing.append(f"{dep} is not {need} yet.")
    return missing


def needed_status(stage):
    """The state a finished stage has to be marked with before the stages that wait for it may start."""
    return next((need for fixed in STAGE_ROWS.values() for dep, need in fixed["requires"] if dep == stage), "done")


def finished_by(job):
    """What closes a stage's job: the stage is a department's own work, so its row's action does not take the job's inputs.
    None for a job that is one command."""
    stage = job["inputs"].get("stage")
    if stage not in STAGE_ROWS or job["inputs"].get("slug") != STAGE_ROWS[stage]["slug"]:
        return None
    return {"action": "full_funnel.mark", "inputs": {"stage": stage, "status": needed_status(stage), "result_ref": STAGE_ROWS[stage]["artifact"]}}


def job_inputs(stage, campaign, offer_ref=None):
    """The inputs a stage's job carries: what stage it is, its artifact and the offer it builds for.

    P0 and P1 also carry the reference of the verified F06 offer when one is on record, so the
    departments reuse confirmed work instead of asking for the same facts again.
    """
    fixed = STAGE_ROWS[stage]
    inputs = {
        "stage": stage,
        "slug": fixed["slug"],
        "artifact": fixed["artifact"],
        "offer_revision": campaign["offer_revision"],
    }
    if stage in ("P0", "P1") and offer_ref:
        inputs["reuse_offer"] = dict(offer_ref)
    return inputs
