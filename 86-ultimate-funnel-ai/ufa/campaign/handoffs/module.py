"""F08 full-funnel coordination: the `full_funnel` module and the `FullFunnelGate` interface.

The CEO-owned SOP-07 epic is one stored record of kind `funnel_epic` per campaign run. Its seven
stage cards are planned once; every due stage is first a job in F04's store through K06 (`WorkOrders`)
and only then a work order K06 posts under its stage card. This module never posts a card by itself.
A stage starts only when every stage it depends on is done, approved or verified. A terminal failure
halts dispatch, marks the parent failed (never finished or live) and runs the existing rollback code.
Going live always needs a separate owner LIVE permission; nothing here publishes anything.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import sys
import tempfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, Refusal

from . import sop07

EPIC_KIND = "funnel_epic"
START = "full_funnel.start"
GO_LINE = "Say go and I will do the next step."
ROLLBACK_FILE = "rollback/funnel_rollback.json"
# department-groups.json (ceo: id, agent, identities): the CEO agent ids that may create the epic.
CEO_AGENT_IDS = ("ceo", "main", "master-orchestrator", "ai-ceo")
LIVE_FIELDS = {"live_allowed": False, "live_permission": "separate owner LIVE instruction required"}
ROLLBACK_SOURCE = (Path(__file__).resolve().parents[4] / "23-ai-workforce-blueprint" /
                   "full-funnel-pipeline" / "funnel_rollback.py")


def _now_utc():
    return datetime.now(timezone.utc)


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _plain(text):
    """One plain line for a Result message or a stored reason: no line breaks, at most 300 characters."""
    return " ".join(str(text).split())[:300]


def _result_ref_ok(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/result_ref"}, "common.json")


def _stage_row(stage):
    try:
        return sop07.row(stage)
    except KeyError:
        raise Refusal(f"{stage!r} is not a SOP-07 stage") from None


def _epic_id(run_id):
    return f"epic:{run_id}"


def _child_key(epic_id, slug):
    """SOP-07 F6: each child key is sha256(parent_key + ':' + stage_slug)."""
    return hashlib.sha256(f"{epic_id}:{slug}".encode("utf-8")).hexdigest()


def _jobs_map(store, client_id, run_id):
    try:
        return {job["job_id"]: job for job in store.jobs(client_id, run_id)}
    except (AttributeError, Refusal):
        return {}


def stage_statuses(body, jobs):
    """The effective state of every stage: its stored state, or its job row when that is further along."""
    statuses = {}
    for entry in body["stages"]:
        status = entry["state"]
        job = jobs.get(entry.get("job_id"))
        if job is not None and status not in sop07.DONE_STATES + ("failed",):
            state = job["state"]
            if state == "failed":
                status = "failed"
            elif state == "done":
                status = "done" if _result_ref_ok(job.get("result_ref")) else "in_progress"
            elif state in ("running", "waiting"):
                status = "in_progress"
            elif state == "stopped":
                status = "stopped"
            elif state == "queued":
                status = "queued"
        statuses[entry["stage"]] = status
    return statuses


def _ceo_command(command):
    """Only the CEO creates the epic and its seven cards. The owner's own request runs the CEO path;
    no department agent or engine step is the CEO."""
    principal = command.get("principal") or {}
    return principal.get("kind") == "owner" or (
        principal.get("kind") == "agent" and principal.get("id") in CEO_AGENT_IDS)


def _stage_entry(stage):
    fixed = sop07.STAGE_ROWS[stage]
    return {
        "stage": stage, "slug": fixed["slug"], "department": fixed["department"],
        "artifact": fixed["artifact"], "depends_on": list(fixed["depends_on"]),
        "board_stage": fixed["board_stage"], "step": fixed["step"], "action": fixed["action"],
        "job_id": None, "card_ref": None, "posted": False,
        "state": "waiting_on_dependency", "result_ref": None, "reason": None,
    }


def _initial_body(run_id, campaign, offer_ref):
    return {
        "epic_id": _epic_id(run_id),
        "offer_revision": campaign["offer_revision"],
        "created_by": "ceo",
        "status": "running",
        "halted": False,
        **LIVE_FIELDS,
        "offer_ref": dict(offer_ref) if offer_ref else None,
        "stages": [_stage_entry(stage) for stage in sop07.STAGES],
    }


def _recompute(body):
    states = [entry["state"] for entry in body["stages"]]
    if "failed" in states:
        return "failed"
    if all(state in sop07.DONE_STATES for state in states):
        return "done"
    return "running"


@lru_cache(maxsize=None)
def _rollback_module():
    spec = importlib.util.spec_from_file_location("ufa_full_funnel_rollback", ROLLBACK_SOURCE)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {ROLLBACK_SOURCE.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


class FullFunnel:
    """The `full_funnel` module (interfaces.Module): `handle` carries out full_funnel.start."""

    module = "full_funnel"

    def __init__(self, store, work_orders, *, host=None, intake=None, now=None):
        self.store, self.work_orders = store, work_orders
        self.host, self.intake = host, intake
        self.now = now or _now_utc

    # ---- reading the epic -----------------------------------------------------------------------------
    def epic(self, client_id, run_id):
        """The stored `funnel_epic` record of this run, or None."""
        _named(client_id)
        return self.store.get(client_id, EPIC_KIND, run_id)

    # ---- the one action -------------------------------------------------------------------------------
    def handle(self, command):
        """The checked Result of one checked Command."""
        records.check("command", command)
        at = records.time_text(self.now())
        action = tables.actions().get(command["action"])
        if action is None or action["module"] != self.module or command["action"] != START:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        return self._start(command, at)

    def _refused(self, command, at, message, *, failure_code="invalid_input", retry="never", recovery_action):
        return records.result_for(command, "refused", _plain(message), at, failure_code=failure_code,
                                  retry=retry, recovery_action=_plain(recovery_action))

    def _reuse_offer(self, client_id, run_id, campaign):
        """The confirmed F06 offer's reference when its revision matches the campaign, else None."""
        if self.intake is None:
            return None
        try:
            found = self.intake.offer(client_id, run_id)
        except Exception:  # noqa: BLE001 — reuse is optional; P0 still verifies the offer
            return None
        if not isinstance(found, dict) or found.get("revision") != campaign.get("offer_revision"):
            return None
        record_id = found.get("record_id")
        body = found.get("body") if isinstance(found.get("body"), dict) else {}
        if not isinstance(record_id, str) or body.get("confirmed") is not True:
            return None
        return {"record_id": record_id, "revision": found["revision"], "name": body.get("name")}

    def _start(self, command, at):
        client_id, run_id, inputs = command["client_id"], command["run_id"], command["inputs"]
        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            return self._refused(command, at, "No campaign record is stored for this run.",
                                 failure_code="missing_prerequisite",
                                 recovery_action="Store the campaign before starting its full funnel.")
        target = command["target"]
        if target.get("kind") != "campaign" or target.get("id") != run_id:
            return self._refused(command, at, "The command's target must be this campaign.",
                                 recovery_action="Send full_funnel.start with the campaign as its target.")
        if (campaign["workspace_id"], campaign["location_id"]) != (command["workspace_id"], command["location_id"]):
            return self._refused(command, at, "The command's workspace and location do not match the campaign.",
                                 recovery_action="Send the command with the campaign's own workspace and location.")
        if campaign.get("offer_revision") != inputs["offer_revision"]:
            return self._refused(
                command, at,
                f"The campaign uses offer revision {campaign.get('offer_revision')}, not {inputs['offer_revision']}.",
                failure_code="stale_revision", retry="after_fresh_diff",
                recovery_action="Read the campaign's current offer revision and send the request again.")
        if not _ceo_command(command):
            return self._refused(command, at, "Only the CEO creates the full-funnel epic and its seven cards.",
                                 failure_code="not_authorized", retry="never",
                                 recovery_action="Ask the CEO agent to start the full funnel for this campaign.")
        existing = self.store.get(client_id, EPIC_KIND, run_id)
        if existing is None:
            body = _initial_body(run_id, campaign, self._reuse_offer(client_id, run_id, campaign))
            record = records.new("stored_record", **{key: command[key] for key in records.SCOPE},
                                 kind=EPIC_KIND, record_id=run_id, revision=1, body=body)
            self.store.put(EPIC_KIND, record)
        elif existing["body"].get("offer_revision") != inputs["offer_revision"]:
            return self._refused(
                command, at,
                f"This campaign already has a full-funnel epic for offer revision "
                f"{existing['body'].get('offer_revision')}.",
                failure_code="conflict", retry="after_fresh_diff",
                recovery_action="Keep the offer revision the epic was started for, or start a new campaign.")
        self.advance(client_id, run_id)
        fresh = self.store.get(client_id, EPIC_KIND, run_id)
        body = fresh["body"]
        if body.get("status") == "failed":
            failed = next((entry["stage"] for entry in body["stages"] if entry["state"] == "failed"), None) or "a stage"
            return records.result_for(
                command, "failed", _plain(f"The full-funnel epic stopped: {failed} failed."), at,
                failure_code="check_failed", retry="never",
                recovery_action="Read the rollback record; start a new campaign to try the full funnel again.",
                object_refs=[{"kind": "funnel", "id": body["epic_id"]}],
                observed_version=fresh["revision"])
        return records.result_for(
            command, "done",
            "Started the full funnel: P0 is queued through K06 and the other six stages wait on their gates.",
            at, details={"epic_id": body["epic_id"], "steps": list(sop07.STAGES)},
            object_refs=[{"kind": "campaign", "id": run_id, "revision": campaign["revision"]},
                         {"kind": "funnel", "id": body["epic_id"]}],
            observed_version=fresh["revision"])

    # ---- catching the run up from the store -------------------------------------------------------------
    def _save(self, record, body):
        updated = dict(record)
        updated["revision"] = record["revision"] + 1
        updated["body"] = body
        return self.store.put(EPIC_KIND, records.check("stored_record", updated))

    def _sync_jobs(self, body, jobs):
        """Bring stage states up to date from the job rows in F04's store."""
        changed, failed = False, None
        for entry in body["stages"]:
            if entry["state"] in sop07.DONE_STATES + ("failed",):
                continue
            job = jobs.get(entry.get("job_id"))
            if job is None:
                continue
            state = job["state"]
            if state == "failed":
                entry["state"] = "failed"
                if not entry.get("reason"):
                    entry["reason"] = _plain(f"The {entry['stage']} job failed.")
                changed, failed = True, failed or entry
            elif state == "done":
                if _result_ref_ok(job.get("result_ref")):
                    entry["state"], entry["result_ref"], entry["reason"] = "done", job["result_ref"], None
                    changed = True
                elif entry["state"] != "in_progress":
                    entry["state"] = "in_progress"
                    changed = True
            elif state in ("running", "waiting") and entry["state"] != "in_progress":
                entry["state"] = "in_progress"
                changed = True
            elif state == "stopped" and entry["state"] != "stopped":
                entry["state"] = "stopped"
                changed = True
        return changed, failed

    def _run_rollback(self, client_id, run_id, body, entry, failed_task_id, failure):
        fixed = sop07.STAGE_ROWS[entry["stage"]]
        try:
            rollback = _rollback_module()
            if self.host is not None:
                evidence_root = str(Path(self.host.run_folder(client_id, run_id)) / "rollback")
            else:
                evidence_root = tempfile.mkdtemp(prefix="ufa-f08-rollback-")
            inputs = rollback.FunnelRollbackInputs(
                parent_task_id=body["epic_id"],
                idempotency_key=_child_key(body["epic_id"], fixed["slug"]),
                triggered_by_stage=fixed["slug"], failed_task_id=failed_task_id,
                autosaved_pages=list(failure.get("autosaved_pages") or []),
                ecosystem_objects=list(failure.get("ecosystem_objects") or []),
                test_contact_id=failure.get("test_contact_id"),
            )
            rollback.run_funnel_rollback(inputs, evidence_root)
            return {"file": ROLLBACK_FILE}
        except Exception as exc:  # noqa: BLE001 — the parent still fails; the record says why no rollback file exists
            return {"error": _plain(f"{type(exc).__name__}: {exc}")}

    def _fail_epic(self, client_id, run_id, body, entry, failure=None):
        """Terminal failure: halt, never finish, and invoke the existing rollback once."""
        if body.get("status") == "failed":
            return False
        failure = dict(failure or {})
        fixed = sop07.STAGE_ROWS[entry["stage"]]
        body.update(status="failed", halted=True, live_allowed=False)
        entry["state"] = "failed"
        if not entry.get("reason"):
            entry["reason"] = _plain(failure.get("reason") or f"The {entry['stage']} job failed.")
        failed_task_id = entry.get("job_id") or f"{body['epic_id']}:{fixed['slug']}"
        summary = {
            "failed_stage": entry["stage"], "slug": fixed["slug"],
            "failed_task_id": failed_task_id, "triggered_by_stage": fixed["slug"],
            "idempotency_key": _child_key(body["epic_id"], fixed["slug"]),
        }
        summary.update(self._run_rollback(client_id, run_id, body, entry, failed_task_id, failure))
        body["rollback"] = summary
        if summary.get("file"):
            body["rollback_file"] = summary["file"]
        return True

    def _advance_stage(self, client_id, run_id, body, entry, campaign, jobs, origin):
        """Queue the stage's job when it is due and post its work order through K06.
        Returns (report entry, whether the epic record changed)."""
        stage = entry["stage"]
        fixed = sop07.STAGE_ROWS[stage]
        before = (entry["job_id"], entry["posted"], entry["card_ref"], entry["state"], entry["reason"])
        report = {"stage": stage, "queued": False, "posted": entry["posted"], "card_ref": entry["card_ref"],
                  "job_id": entry["job_id"], "state": entry["state"], "reason": entry["reason"]}

        def changed():
            return before != (entry["job_id"], entry["posted"], entry["card_ref"], entry["state"], entry["reason"])

        if body.get("status") == "failed" or body.get("halted"):
            failed = next((e["stage"] for e in body["stages"] if e["state"] == "failed"), None) or "a stage"
            report["reason"] = f"The full-funnel epic failed at {failed}; no later stage may start."
            return report, False
        if entry["state"] == "failed":
            report["reason"] = entry["reason"] or f"The {stage} job failed."
            return report, False
        if entry["state"] == "stopped":
            report["reason"] = entry["reason"] or f"The {stage} job was stopped."
            return report, False
        if entry["posted"]:
            report.update(posted=True, card_ref=entry["card_ref"], job_id=entry["job_id"],
                          state=entry["state"], reason=entry["reason"])
            return report, False
        if entry["state"] not in sop07.DONE_STATES:
            missing = sop07.missing_for(stage, stage_statuses(body, jobs))
            if missing:
                reason = _plain("Waiting on " + " ".join(missing))
                if entry["reason"] != reason:
                    entry["reason"] = reason
                if entry["job_id"] is None and entry["state"] != "waiting_on_dependency":
                    entry["state"] = "waiting_on_dependency"
                report.update(state=entry["state"], reason=entry["reason"])
                return report, changed()
        # The stage is due (or finished while the board was unreachable): job first, then its work order.
        job = jobs.get(entry.get("job_id"))
        if job is None and entry["job_id"] is not None:
            job = _jobs_map(self.store, client_id, run_id).get(entry["job_id"])
        if job is None:
            job = records.check("job", self.work_orders.queue_step(
                campaign, fixed["step"], fixed["action"],
                sop07.job_inputs(stage, campaign, body.get("offer_ref")),
                doer="agent", department=fixed["department"], origin=origin))
            jobs[job["job_id"]] = job
            entry["job_id"] = job["job_id"]
            if entry["state"] not in sop07.DONE_STATES:
                entry["state"] = "queued"
            report["queued"] = True
        answer = records.check_shape("work_order", self.work_orders.post_work_order(campaign, job))
        if answer["posted"]:
            entry["posted"], entry["card_ref"], entry["reason"] = True, answer["card_ref"], None
            if entry["state"] not in sop07.DONE_STATES:
                entry["state"] = "in_progress"
        else:
            entry["posted"], entry["card_ref"] = False, None
            entry["reason"] = _plain(answer.get("reason") or GO_LINE)
            if entry["state"] not in sop07.DONE_STATES:
                entry["state"] = "queued"
        report.update(queued=report["queued"], posted=entry["posted"], card_ref=entry["card_ref"],
                      job_id=entry["job_id"], state=entry["state"], reason=entry["reason"])
        return report, changed()

    def advance(self, client_id, run_id):
        """Catch the run up from the store: sync finished jobs, queue due stages and post/catch up cards
        in SOP order. With the board unreachable the jobs stay queued in the store and nothing is lost."""
        _named(client_id)
        record = self.store.get(client_id, EPIC_KIND, run_id)
        if record is None:
            return []
        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            raise Refusal(f"the campaign for run {run_id!r} is not stored")
        body = copy.deepcopy(record["body"])
        jobs = _jobs_map(self.store, client_id, run_id)
        changed, failed = self._sync_jobs(body, jobs)
        if failed is not None:
            changed = self._fail_epic(client_id, run_id, body, failed, {"reason": failed.get("reason")}) or changed
        report = []
        if body.get("status") == "failed":
            failed_stage = next((entry["stage"] for entry in body["stages"] if entry["state"] == "failed"), None) or "a stage"
            for entry in body["stages"]:
                report.append({"stage": entry["stage"], "queued": False, "posted": entry["posted"],
                               "card_ref": entry["card_ref"], "job_id": entry["job_id"], "state": entry["state"],
                               "reason": f"The full-funnel epic failed at {failed_stage}; no later stage may start."})
        else:
            for entry in body["stages"]:
                part, did = self._advance_stage(client_id, run_id, body, entry, campaign, jobs, campaign.get("origin"))
                changed, report = changed or did, report + [part]
        new_status = _recompute(body)
        if body.get("status") != "failed" and new_status != body.get("status"):
            body["status"] = new_status
            changed = True
        if changed:
            self._save(record, body)
        return report

    def post_stage(self, client_id, run_id, stage):
        """Try to post one SOP-07 stage's work order now. Dependencies not yet Done refuse it; a stage
        already posted returns its card; nothing is queued or posted twice."""
        _named(client_id)
        _stage_row(stage)
        record = self.store.get(client_id, EPIC_KIND, run_id)
        if record is None:
            raise Refusal("no full-funnel epic is stored for this run")
        campaign = self.store.get(client_id, "campaign", run_id)
        if campaign is None:
            raise Refusal(f"the campaign for run {run_id!r} is not stored")
        body = copy.deepcopy(record["body"])
        jobs = _jobs_map(self.store, client_id, run_id)
        changed, failed = self._sync_jobs(body, jobs)
        if failed is not None:
            changed = self._fail_epic(client_id, run_id, body, failed, {"reason": failed.get("reason")}) or changed
        entry = next(e for e in body["stages"] if e["stage"] == stage)
        part, did = self._advance_stage(client_id, run_id, body, entry, campaign, jobs, campaign.get("origin"))
        changed = changed or did
        new_status = _recompute(body)
        if body.get("status") != "failed" and new_status != body.get("status"):
            body["status"] = new_status
            changed = True
        if changed:
            self._save(record, body)
        return part

    def mark_stage(self, client_id, run_id, stage, status, *, result_ref=None, failure=None):
        """Record how one SOP-07 stage ended: done, approved, verified or failed.

        A finished stage needs a reachable result. A stage may not be marked finished before every
        stage it depends on is complete. A failure is terminal for the parent and runs the rollback."""
        _named(client_id)
        _stage_row(stage)
        if status not in ("done", "approved", "verified", "failed"):
            raise Refusal(f"a stage is marked done, approved, verified or failed, not {status!r}")
        record = self.store.get(client_id, EPIC_KIND, run_id)
        if record is None:
            raise Refusal("no full-funnel epic is stored for this run")
        body = copy.deepcopy(record["body"])
        if body.get("status") == "failed":
            return record
        entry = next(e for e in body["stages"] if e["stage"] == stage)
        if status == "failed":
            if entry["state"] == "failed":
                return record
            if result_ref is not None and not _result_ref_ok(result_ref):
                raise Refusal("result_ref must be a run file or an https address")
            failure = dict(failure or {})
            if failure.get("reason"):
                entry["reason"] = _plain(failure["reason"])
            if result_ref is not None:
                entry["result_ref"] = result_ref
            self._fail_epic(client_id, run_id, body, entry, failure)
            return self._save(record, body)
        if not _result_ref_ok(result_ref):
            raise Refusal("a finished stage needs a result file under the run folder or an https address")
        missing = sop07.missing_for(stage, stage_statuses(body, _jobs_map(self.store, client_id, run_id)))
        if missing:
            raise Refusal(f"{stage} cannot be marked {status}: " + " ".join(missing))
        if entry["state"] == status and entry["result_ref"] == result_ref:
            return record
        entry["state"], entry["result_ref"], entry["reason"] = status, result_ref, None
        body["status"] = _recompute(body)
        return self._save(record, body)


class FullFunnelGate:
    """The `full_funnel_gate` interface (F08): may_start(client_id, run_id, step) -> gate_answer or None.

    A run with no stored campaign is unknown (None, so nothing starts). A known run that is not a
    whole funnel has no SOP-07 gates and is always allowed. Inside an SOP-07 epic every dependency
    is checked against the store; a failed epic allows no later stage."""

    def __init__(self, store, *, now=None):
        self.store, self.now = store, now

    def may_start(self, client_id, run_id, step):
        _named(client_id)
        _stage_row(step)
        if not isinstance(run_id, str) or not run_id.strip():
            return None
        if self.store.get(client_id, "campaign", run_id) is None:
            return None
        record = self.store.get(client_id, EPIC_KIND, run_id)
        if record is None:
            return records.check_shape("gate_answer", {"allowed": True, "missing": []})
        body = record["body"]
        statuses = stage_statuses(body, _jobs_map(self.store, client_id, run_id))
        if body.get("status") == "failed" or "failed" in statuses.values():
            failed = next((entry["stage"] for entry in body["stages"] if statuses.get(entry["stage"]) == "failed"),
                          None) or "a stage"
            return records.check_shape("gate_answer", {"allowed": False, "missing": [
                f"The full-funnel epic failed at {failed}; no later stage may start."]})
        missing = sop07.missing_for(step, statuses)
        return records.check_shape("gate_answer", {"allowed": not missing, "missing": missing})
