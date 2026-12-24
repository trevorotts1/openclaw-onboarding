"""K03: the stage reporter. One fixed table gives every step of the fixed list its stage.

F04's one emitter calls `StageReporter.add_stage` for every step event; no feature works a stage out
for itself. A step with no stage gets none and makes no card. A stage that runs long with no step event
is picked up by the board's stuck check, so every step that can run longer than two hours sends a step
event at least that often (the step scripts promise it; this module works nothing out from a clock).
"""
from __future__ import annotations

from ufa.core.contracts import records, validate

STAGES = ("plan", "ads", "pictures", "pages", "follow-up")

# A stage is done only when this step is done and its result exists.
LAST_STEP = {"plan": "pages.plan", "ads": "ads.launch", "pictures": "pictures.store",
             "pages": "page.publish", "follow-up": "follow_up.turn_on"}

# Steps whose work is being checked (the look of a page, the measured checks of a page or picture).
CHECK_STEPS = ("pictures.check", "page.check", "page.look")

# Every step name of F01's fixed list, in the list's order. on_board false: None (no stage, no card).
STAGE_OF = {
    # plan
    "campaign.start": "plan",
    "campaign.cancel": "plan",
    "access.check": "plan",
    "site.scan": "plan",
    "offer.confirm": "plan",
    "audiences.propose": "plan",
    "audiences.confirm": "plan",
    "pages.plan": "plan",
    # ads
    "ads.propose": "ads",
    "ads.choose": "ads",
    "ads.write": "ads",
    "ads.draft": "ads",
    "ads.launch": "ads",
    # pictures
    "pictures.order": "pictures",
    "pictures.make": "pictures",
    "pictures.check": "pictures",
    "pictures.store": "pictures",
    # pages
    "page.brief": "pages",
    "page.words": "pages",
    "page.design": "pages",
    "page.section": "pages",
    "page.assemble": "pages",
    "page.check": "pages",
    "page.look": "pages",
    "page.repair": "pages",
    "page.version_b": "pages",
    "page.change": "pages",
    "page.approve": "pages",
    "page.install": "pages",
    "page.publish": "pages",
    "page.undo": "pages",
    # follow-up
    "form.fields": "follow-up",
    "form.build": "follow-up",
    "follow_up.write": "follow-up",
    "follow_up.draft": "follow-up",
    "follow_up.turn_on": "follow-up",
    "tracking.set_up": "follow-up",
    "journey.set_up": "follow-up",
    # off the board: each listed as having no stage
    "test.register": None,
    "test.start": None,
    "test.read": None,
    "test.decide": None,
    "test.finish": None,
    "numbers.import": None,
    "health.check": None,
    "campaign.restore": None,
    "report.write": None,
    "report.send": None,
    "command.run": None,
}

WORK_ORDER_DOORS = ("chat", "schedule")


def _has_result(ref):
    """A result is a path under the workspace folder or an https address, as the contract checks it."""
    return ref is not None and not validate.problems(ref, {"$ref": "#/$defs/result_ref"}, "common.json")


class StageReporter:
    """The real stage reporter behind F01's StageReporter interface (`ufa.core.contracts.interfaces`)."""

    def stage_of(self, step):
        return STAGE_OF.get(step)

    def add_stage(self, event, campaign, earlier_events):
        """The same step event with stage, stage_state and origin added; nothing the step said is changed.

        A pure function of this event and the campaign: the same stored steps replayed always give the
        same stages and the same stage states.
        """
        event = dict(records.check("step_event", event))
        stage = STAGE_OF.get(event["step"])
        if "origin" not in event and campaign and "origin" in campaign:
            event["origin"] = dict(campaign["origin"])
        if stage is not None:
            state = event["state"]
            if state == "failed":
                stage_state = "failed"
            elif state == "waiting" and "approval_id" in event:
                stage_state = "waiting_on_owner"
            elif state == "done" and event["step"] == "campaign.cancel":
                stage_state = "cancelled"
            elif (state == "done" and event["step"] == LAST_STEP[stage]
                  and _has_result(event.get("result_ref"))):
                stage_state = "done"
            else:
                stage_state = "checking" if event["step"] in CHECK_STEPS else "working"
            event.update(stage=stage, stage_state=stage_state)
        return records.check("step_event", event)

    def work_order_allowed(self, campaign, doer, origin):
        """Only an agent's step, in do_it_for_me, through the chat or schedule door."""
        door = ((origin or campaign.get("origin")) or {"door": "chat"})["door"]
        return (doer == "agent" and campaign["working_mode"] == "do_it_for_me"
                and door in WORK_ORDER_DOORS)
