"""Follow-up assignment and exposure (F43-A2, F43-A3): one splitter, one stable assignment per unit.

For native follow-up a test uses either a verified Convert & Flow workflow split or one persisted contact
assignment; a second splitter on the same follow-up is suppressed, and a fresh split is used for a fresh
experiment. An assignment is a stable choice from the unit's opaque reference, stored once in F36's
outcome ledger as an `assignment_outcome` line of record type `assignment`. A retry, an exposure or a
late call never moves it to another arm and never counts it twice; no visitor, owner or reviewer is
treated differently, and every read and write stays inside one client and location.
"""
from __future__ import annotations

import hashlib

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import Refusal

ARMS = ("A", "B")
METHODS = ("workflow_split", "persisted_contact_assignment")
ENROLLING_STATES = ("planned", "collecting")
EVENT_SOURCE = "ufa_assignment"


def _unit_ok(unit_id):
    if not isinstance(unit_id, str) or validate.problems(unit_id, {"$ref": "#/$defs/id"}, "common.json"):
        raise Refusal(f"{unit_id!r} is not an opaque unit reference")


def _digest(*parts):
    return hashlib.sha256(records.canonical(list(parts)).encode("utf-8")).hexdigest()


def arm_for(experiment, unit_id):
    """The one stable arm of `unit_id` in this experiment: A or B, the same every time it is asked."""
    records.check("experiment", experiment)
    _unit_ok(unit_id)
    digest = _digest(experiment["client_id"], experiment["location_id"], experiment["run_id"],
                     experiment["experiment_id"], unit_id)
    return ARMS[int(digest[:2], 16) % len(ARMS)]


def _record_id(prefix, experiment, unit_id):
    return prefix + _digest(experiment["client_id"], experiment["location_id"], experiment["run_id"],
                            experiment["experiment_id"], unit_id)[:40]


def _line(experiment, unit_id, arm, at, *, record_type, record_id, consent, audience_tag, release_id,
          environment, assigned_at):
    return records.new(
        "assignment_outcome", **{key: experiment[key] for key in records.SCOPE},
        record_id=record_id, record_type=record_type, unit_id=unit_id, experiment_id=experiment["experiment_id"],
        arm=arm, assigned_at=assigned_at, consent=consent, release_id=release_id,
        page_key=experiment["route"]["page_key"], audience_tag=audience_tag, event_source=EVENT_SOURCE,
        first_source=None, latest_source=None, provider_key=None, outcome_key=None, outcome_kind=None,
        event_at=at, arrived_at=at, status="received", value=None, environment=environment)


def follow_up_splitter(*, existing=None, workflow_split_verified=False):
    """Which one splitter a native follow-up uses; a second splitter on the same follow-up is suppressed.

    `existing` is the method already recorded for this follow-up, if any. A verified Convert & Flow
    workflow split is preferred; without one, one persisted contact assignment is used. Once a method
    is recorded it stays for this follow-up, even when a workflow split is proven later: a fresh split
    belongs to a fresh experiment, so existing contacts are never silently moved to another splitter.
    """
    if existing is not None and existing not in METHODS:
        raise Refusal(f"{existing!r} is not a follow-up splitter; use workflow_split or persisted_contact_assignment")
    if existing is not None:
        return {"method": existing, "second_splitter_suppressed": True,
                "reason": f"The follow-up already uses {existing}; a second splitter on the same follow-up is suppressed."}
    if workflow_split_verified:
        return {"method": "workflow_split", "second_splitter_suppressed": False,
                "reason": "A verified Convert & Flow workflow split is the one splitter for this follow-up."}
    return {"method": "persisted_contact_assignment", "second_splitter_suppressed": False,
            "reason": "No verified Convert & Flow workflow split exists, so one persisted contact assignment is the one splitter."}


class FollowUpAssignment:
    """The one persisted contact assignment of a follow-up, kept in F36's outcome ledger."""

    def __init__(self, outcomes, *, now):
        self.outcomes, self.now = outcomes, now

    def _lines(self, experiment):
        return list(self.outcomes.lines(experiment["client_id"], experiment["location_id"], experiment["run_id"]) or [])

    def _assignment_of(self, lines, experiment, unit_id):
        for line in lines:
            if (line["record_type"] == "assignment" and line["experiment_id"] == experiment["experiment_id"]
                    and line["unit_id"] == unit_id):
                return line
        return None

    def assignment_of(self, experiment, unit_id):
        """The stored assignment of this unit in this experiment, or None. Never creates one."""
        records.check("experiment", experiment)
        _unit_ok(unit_id)
        return self._assignment_of(self._lines(experiment), experiment, unit_id)

    def assign(self, experiment, unit_id, *, consent="unknown", audience_tag=None, release_id=None, environment="live"):
        """Assign `unit_id` once: the same arm on every retry, one line in the outcome ledger."""
        records.check("experiment", experiment)
        _unit_ok(unit_id)
        if consent not in ("granted", "denied", "unknown"):
            raise Refusal(f"consent must be granted, denied or unknown, not {consent!r}")
        if environment not in ("live", "test"):
            raise Refusal(f"environment must be live or test, not {environment!r}")
        lines = self._lines(experiment)
        existing = self._assignment_of(lines, experiment, unit_id)
        if existing is not None:
            return {"assignment": existing, "arm": existing["arm"], "created": False}
        if experiment["state"] not in ENROLLING_STATES:
            raise Refusal(f"The test is {experiment['state']}, so no new contact is assigned to it.")
        at = records.time_text(self.now())
        arm = arm_for(experiment, unit_id)
        line = _line(experiment, unit_id, arm, at, record_type="assignment",
                     record_id=_record_id("asg-", experiment, unit_id), consent=consent, audience_tag=audience_tag,
                     release_id=release_id, environment=environment, assigned_at=at)
        created = bool(self.outcomes.record(line))
        if not created:
            existing = self._assignment_of(self._lines(experiment), experiment, unit_id)
            if existing is not None:
                return {"assignment": existing, "arm": existing["arm"], "created": False}
        return {"assignment": line, "arm": arm, "created": created}

    def expose(self, assignment, *, exposed_at=None, environment=None):
        """Record the exposure of a stored assignment once; a retry never reassigns or counts it twice."""
        records.check("assignment_outcome", assignment)
        if assignment["record_type"] != "assignment":
            raise Refusal("An exposure is recorded only from a stored assignment line.")
        if environment is not None and environment not in ("live", "test"):
            raise Refusal(f"environment must be live or test, not {environment!r}")
        at = records.time_text(exposed_at or self.now())
        scope = {key: assignment[key] for key in records.SCOPE}
        record_id = _record_id("exp-", {**scope, "experiment_id": assignment["experiment_id"]}, assignment["unit_id"])
        lines = list(self.outcomes.lines(assignment["client_id"], assignment["location_id"], assignment["run_id"]) or [])
        stored = next((line for line in lines if line["record_type"] == "assignment"
                       and line["experiment_id"] == assignment["experiment_id"] and line["unit_id"] == assignment["unit_id"]), None)
        if stored is None or stored["record_id"] != assignment["record_id"] or stored["arm"] != assignment["arm"]:
            raise Refusal("An exposure is recorded only from the stored assignment line of this unit; a retry never reassigns it.")
        existing = next((line for line in lines if line["record_id"] == record_id), None)
        if existing is not None:
            return {"exposure": existing, "arm": existing["arm"], "created": False}
        line = records.new(
            "assignment_outcome", **scope, record_id=record_id, record_type="exposure",
            unit_id=assignment["unit_id"], experiment_id=assignment["experiment_id"], arm=assignment["arm"],
            assigned_at=assignment["assigned_at"], consent=assignment["consent"], release_id=assignment["release_id"],
            page_key=assignment["page_key"], audience_tag=assignment["audience_tag"], event_source=EVENT_SOURCE,
            first_source=None, latest_source=None, provider_key=None, outcome_key=None, outcome_kind=None,
            event_at=at, arrived_at=at, status="received", value=None,
            environment=environment or assignment["environment"])
        created = bool(self.outcomes.record(line))
        if not created:
            lines = list(self.outcomes.lines(assignment["client_id"], assignment["location_id"], assignment["run_id"]) or [])
            existing = next((old for old in lines if old["record_id"] == record_id), None)
            return {"exposure": existing or line, "arm": assignment["arm"], "created": False}
        return {"exposure": line, "arm": assignment["arm"], "created": True}

    def assign_for(self, experiment, unit_id, *, workflow_split_verified=False, existing_method=None, **more):
        """Use the follow-up's one splitter: a verified workflow split makes no persisted assignment."""
        plan = follow_up_splitter(existing=existing_method, workflow_split_verified=workflow_split_verified)
        if plan["method"] != "persisted_contact_assignment":
            return {"plan": plan, "assignment": None, "arm": None, "created": False}
        return {"plan": plan, **self.assign(experiment, unit_id, **more)}
