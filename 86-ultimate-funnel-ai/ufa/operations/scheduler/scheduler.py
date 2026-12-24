"""F50: the product scheduler. It has nothing to do with the loop that builds this product.

`tick(client_id)` does what is due for one client, once, with no model:

* health check   every 15 minutes: F46's checks for each campaign; each alert that changed is sent as an event
* daily import   each morning: F37's reconciliation of the day before, kept as a `daily_reconciliation` record,
                 and the six stored days before it re-reconciled so a late correction reaches the owner
* weekly report  Monday morning: F48 composes it, the owner is asked for a yes for that one report, and
                 F49 sends it on the first tick after the yes

One worker at a time, by F04's lease. The lease is taken again before each job and before anything is
sent; a worker that was replaced stops there and saves nothing. The schedule is one stored record for
each client, holding every job's next due time and the heartbeat of its last run.
"""
from __future__ import annotations

import copy
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import LostLease, NoClient, NotAvailable, Refusal
from ufa.core.contracts.records import time_text

from . import times

TABLE = json.loads(Path(__file__).with_name("schedule.json").read_text(encoding="utf-8"))
HEALTH, IMPORT, REPORT = JOBS = ("health_check", "daily_import", "weekly_report")
KIND = "schedule"
LEASE = "ufa-scheduler"
MOST_DAYS = 31  # shortcut: a machine off for longer leaves older days unreconciled; raise it if one ever is
REREAD_DAYS = 6  # plus the day imported makes seven days re-read per run
NO_VIEW = "Command Center view unavailable. The checks go on, and what they find is kept until it can be shown."

ID, TIME = {"$ref": "#/$defs/id"}, {"$ref": "#/$defs/time"}
CLOCK = {"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"}


def _or_null(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def _object(**properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


BODY = _object(
    binding_id=ID, import_time=CLOCK, report_weekday={"enum": list(times.WEEKDAYS)}, report_time=CLOCK,
    opt_outs={"type": "array", "items": {"enum": list(JOBS)}, "uniqueItems": True},
    jobs=_object(**{job: _object(next_due_at=TIME, heartbeat_at=_or_null(TIME), worker=_or_null(ID),
                                 last_result=_or_null({"enum": ["ok", "failed"]})) for job in JOBS}),
    awaiting_yes={"type": "array", "items": _object(report_id=ID, approval_id=_or_null(ID), expires_at=TIME)},
    told_no_view_at=_or_null(TIME))


def _id(text):
    """The text as an id; one that is too long keeps its start and ends in a digest."""
    return text if len(text) <= 128 else f"{text[:80]}:{hashlib.sha256(text.encode()).hexdigest()[:32]}"


def _line(text):
    return " ".join(text.split())[:300]


def _same_day(old, found):
    """Same counters and findings; a later read_at or this run's corrections list alone is no change."""
    def bare(body):
        rows = [{key: value for key, value in row.items() if key != "read_at"} for row in body["sources"]]
        return {**{key: value for key, value in body.items() if key != "corrections"}, "sources": rows}
    return bare(old) == bare(found)


class Scheduler:
    """`recovery`, `reconciliation`, `reports`, `approvals` and `report_delivery` are the modules of F46,
    F37, F48, F53 and F49 behind their frozen interfaces."""

    def __init__(self, *, host, store, recovery, reconciliation, reports, approvals, report_delivery, now=None, lease_seconds=300,
                 move=None):
        self.host, self.store, self.recovery, self.reconciliation = host, store, recovery, reconciliation
        self.reports, self.approvals, self.report_delivery = reports, approvals, report_delivery
        self.now, self.lease_seconds, self.move = now or (lambda: datetime.now(timezone.utc)), lease_seconds, move
        self.worker = f"tick-{uuid.uuid4().hex[:12]}"  # never a process id: two containers can share one

    # ---- the schedule ------------------------------------------------------------------------------------
    def schedule(self, client_id):
        """The client's stored schedule, or None."""
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        record = self.store.get(client_id, KIND, KIND)
        return record and self._checked(record)

    @staticmethod
    def _checked(record):
        problems = validate.problems(record["body"], BODY, "common.json", "body")
        if problems:
            raise records.ContractError(KIND, problems)
        return record

    def configure(self, client_id, **changes):
        """Set `binding_id`, `import_time`, `report_weekday`, `report_time` or `opt_outs`; what is not named
        stays as it is, so an opt-out is only ever ended by naming `opt_outs`. The first call starts from
        schedule.json, and from the client's Binding when there is just one."""
        unknown = set(changes) - {"binding_id", "import_time", "report_weekday", "report_time", "opt_outs"}
        if unknown:
            raise Refusal(f"a schedule has no {', '.join(sorted(unknown))}")
        self.schedule(client_id)
        with self.store.transaction(client_id):
            record = self.schedule(client_id)
            old = record["body"] if record else None
            body = copy.deepcopy(old) or {
                "binding_id": None, **{key: TABLE[key] for key in ("import_time", "report_weekday", "report_time")}, "opt_outs": [],
                "jobs": {job: {"next_due_at": time_text(self.now()), "heartbeat_at": None, "worker": None, "last_result": None} for job in JOBS},
                "awaiting_yes": [], "told_no_view_at": None}
            body.update(copy.deepcopy(changes))
            if body["binding_id"] is None:
                bindings = self.store.find(client_id, "binding")
                if len(bindings) != 1:
                    raise Refusal(f"this client has {len(bindings)} bindings; name the one the schedule is for")
                body["binding_id"] = bindings[0]["binding_id"]
            self._checked({"body": body})
            for job in JOBS:
                back = old and job in old["opt_outs"] and job not in body["opt_outs"]
                if not old or back or self._rule(client_id, body, job) != self._rule(client_id, old, job):
                    body["jobs"][job]["next_due_at"] = time_text(times.next_slot(self.now(), **self._rule(client_id, body, job)))
            if REPORT in body["opt_outs"]:
                body["awaiting_yes"] = []
            return self._save(client_id, record, body)

    def _save(self, client_id, record, body):
        if record and record["body"] == body:
            return record
        binding = self._binding(client_id, body)
        return self.store.put(KIND, self._checked(records.new(
            "stored_record", **{key: binding[key] for key in ("client_id", "workspace_id", "location_id")}, run_id=None, kind=KIND,
            record_id=KIND, revision=record["revision"] + 1 if record else 1, body=body)))

    def _binding(self, client_id, body):
        binding = self.store.get(client_id, "binding", body["binding_id"])
        if binding is None:
            raise Refusal(f"the binding {body['binding_id']!r} is not stored for this client")
        return binding

    def _zone(self, client_id, body):
        return times.zone(self._binding(client_id, body)["timezone"])

    def _rule(self, client_id, body, job):
        if job == HEALTH:
            return {"every_minutes": TABLE["health_check_minutes"]}
        rule = {"tz": self._zone(client_id, body), "at": body["import_time" if job == IMPORT else "report_time"]}
        return rule if job == IMPORT else {**rule, "weekday": body["report_weekday"]}

    # ---- one tick ------------------------------------------------------------------------------------------
    def tick(self, client_id):
        """A `tick_summary` shape, or None for a client with no schedule and no binding to start one from."""
        if self.schedule(client_id) is None:
            if not self.store.find(client_id, "binding"):
                return None
            self.configure(client_id)
        lease = self.store.take_lease(client_id, LEASE, self.worker, self.lease_seconds)
        run = SimpleNamespace(client_id=client_id, lease=lease, now=self.now(), ran=[], missed=[], results={}, days=[], awaiting=[])
        if lease:
            try:
                self._run_due(run)
                self._save_run(run)
                self._deliver(run)
            except LostLease:
                run.ran, run.missed = [], []  # another worker has taken over, and its record is the one that counts
            finally:
                self.store.give_back(run.lease)
        return records.check_shape("tick_summary", {"ran": run.ran, "missed": run.missed, "next_due_at": self._next_due(client_id)})

    def _next_due(self, client_id):
        body = self.schedule(client_id)["body"]
        return min((entry["next_due_at"] for job, entry in body["jobs"].items() if job not in body["opt_outs"]), default=None)

    def _hold(self, run):
        """Take the lease again. An epoch more than one higher says another worker had it in between."""
        lease, before = self.store.take_lease(run.client_id, LEASE, self.worker, self.lease_seconds), run.lease["epoch"]
        run.lease = lease or run.lease
        if lease is None or lease["epoch"] > before + 1:
            raise LostLease("another worker has taken over")

    def _run_due(self, run):
        body = self.schedule(run.client_id)["body"]
        run.awaiting = copy.deepcopy(body["awaiting_yes"])
        for job, work in ((HEALTH, self._health_check), (IMPORT, self._daily_import), (REPORT, self._weekly_report)):
            if job in body["opt_outs"]:
                continue
            slots = times.due_slots(times.parse(body["jobs"][job]["next_due_at"]), run.now, **self._rule(run.client_id, body, job))
            if not slots:
                continue
            self._hold(run)
            run.results[job] = "ok"
            if len(slots) > 1:
                run.missed.append(f"{job}: {len(slots) - 1} missed since {time_text(slots[0])}, caught up once.")
            self._guard(run, job, "", lambda: work(run, body, slots))
        for entry in list(run.awaiting):
            self._guard(run, REPORT, f" {entry['report_id']}", lambda: self._send_when_approved(run, entry))

    def _guard(self, run, job, what, work):
        """A job that fails says so and holds up no other one. The exception's own text may carry an address
        or a key, so only its kind is told."""
        try:
            work()
        except LostLease:
            raise
        except Exception as exc:
            run.results[job] = "failed"
            run.ran.append(_line(f"{job}{what}: failed ({type(exc).__name__})."))

    def _save_run(self, run):
        """Everything the run found out, written together and only while the lease is still held. The schedule
        is read again first, so what the owner changed meanwhile stands."""
        self._hold(run)
        at = time_text(run.now)
        with self.store.transaction(run.client_id, lease=run.lease):
            record = self.schedule(run.client_id)
            body = copy.deepcopy(record["body"])
            for job, entry in body["jobs"].items():
                rule = self._rule(run.client_id, body, job)
                following = times.next_slot(run.now, **rule)
                if job in run.results:
                    entry.update(next_due_at=time_text(following), heartbeat_at=at, worker=self.worker, last_result=run.results[job])
                elif times.parse(entry["next_due_at"]) > times.next_slot(following, **rule):
                    entry["next_due_at"] = time_text(following)  # stored by a clock that was far ahead and was put right
            body["awaiting_yes"] = [] if REPORT in body["opt_outs"] else run.awaiting
            self._save(run.client_id, record, body)
            for day in run.days:
                known = self.store.get(run.client_id, day["kind"], day["record_id"])
                if not known or known["body"] != day["body"]:
                    self.store.put(day["kind"], {**day, "revision": known["revision"] + 1 if known else 1})
            if run.results:
                for campaign in self.store.find(run.client_id, "campaign"):
                    if self._writable(run, campaign):
                        self._emit(campaign, f"check_in:{campaign['run_id']}:{at}", "check_in", at,
                                   {"worker": self.worker, "next_due_at": self._next_due(run.client_id)})

    def _writable(self, run, campaign):
        """Timed work never writes a campaign that has left this side."""
        return self.move is None or self.move.is_writable(run.client_id, campaign["run_id"])

    def _report_stays(self, run, report):
        """No campaign the report names has left this side."""
        return all(self._writable(run, {"run_id": run_id}) for run_id in report["run_ids"])

    def _emit(self, scope, event_id, event_type, at, body):
        self.store.emit(records.new("named_event", **{key: scope[key] for key in records.SCOPE}, event_id=_id(event_id),
                                    occurred_at=at, event_type=event_type, body=body))

    def _deliver(self, run):
        """Send what is queued, also when every job is opted out. A view that cannot take it is told of once."""
        answer = self.store.deliver(run.client_id)["last_answer"]
        body = self.schedule(run.client_id)["body"]
        if answer in (None, "sent") or body["told_no_view_at"] or len(body["opt_outs"]) == len(JOBS):
            return
        if self.host.message_owner(run.client_id, NO_VIEW, message_key="ufa-scheduler:no-view")["state"] == "unavailable":
            return  # not said, so the next tick tries again
        self._hold(run)
        with self.store.transaction(run.client_id, lease=run.lease):
            record = self.schedule(run.client_id)
            self._save(run.client_id, record, {**record["body"], "told_no_view_at": time_text(run.now)})

    # ---- the three jobs --------------------------------------------------------------------------------------
    def _health_check(self, run, body, slots):
        for campaign in self.store.find(run.client_id, "campaign"):
            if self._writable(run, campaign):
                self._guard(run, HEALTH, f" {campaign['run_id']}", lambda: self._check_campaign(run, campaign))

    def _check_campaign(self, run, campaign):
        changed = self.recovery.run_checks(run.client_id, campaign["run_id"]) or []
        if changed:
            # Sent at once and not with the rest: the next check does not name a change again. One that F46
            # has already sent itself is left alone.
            told = [event["body"]["alert"] for event in self.store.events(run.client_id, campaign["run_id"]) if event["event_type"] == "alert"]
            for alert in changed:
                if alert["body"] not in told:
                    self._emit(alert, f"alert:{alert['record_id']}:{alert['revision']}", "alert", time_text(run.now), {"alert": alert["body"]})
        run.ran.append(_line(f"{HEALTH} {campaign['run_id']}: {len(changed)} alerts changed."))

    def _daily_import(self, run, body, slots):
        tz = self._zone(run.client_id, body)
        for campaign in self.store.find(run.client_id, "campaign"):
            if not self._writable(run, campaign):
                continue
            for slot in slots[-MOST_DAYS:]:
                self._guard(run, IMPORT, f" {campaign['run_id']}", lambda: self._import_day(run, campaign, *times.day_before(slot, tz)))

    def _import_day(self, run, campaign, day, period):
        found = records.check_shape("reconciliation", self.reconciliation.reconcile(run.client_id, campaign["run_id"], period))
        run.days.append(records.new("stored_record", **{key: campaign[key] for key in records.SCOPE}, kind="daily_reconciliation",
                                    record_id=_id(f"{day}:{campaign['run_id']}"), revision=1, body=found))
        run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {day}: {'trusted' if found['trusted'] else 'not trusted yet'}, "
                             f"{len(found['gaps'])} gaps, {len(found['unmatched'])} unmatched."))
        self._reread_earlier(run, campaign, day)

    def _reread_earlier(self, run, campaign, day):
        """Re-reconcile the stored days of the six days before `day`; anything else is skipped in plain words."""
        for earlier in (day - timedelta(days=back) for back in range(REREAD_DAYS, 0, -1)):
            record_id = _id(f"{earlier}:{campaign['run_id']}")
            try:
                record = self._pending_day(run, record_id) or self.store.get(run.client_id, "daily_reconciliation", record_id)
            except Exception as exc:
                run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {earlier}: skipped, the stored day could not be read ({type(exc).__name__})."))
                continue
            if record is None:
                run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {earlier}: skipped, no stored day."))
                continue
            try:
                if record.get("run_id") != campaign["run_id"]:
                    raise records.ContractError("stored_record", ["the stored day belongs to another run"])
                old = records.check_shape("reconciliation", record["body"])
            except Exception as exc:
                run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {earlier}: skipped, the stored day could not be read ({type(exc).__name__})."))
                continue
            try:
                found = records.check_shape("reconciliation", self.reconciliation.reconcile(run.client_id, campaign["run_id"], old["period"]))
            except LostLease:
                raise
            except Exception as exc:
                run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {earlier}: skipped, it could not be re-reconciled ({type(exc).__name__})."))
                continue
            if _same_day(old, found):
                continue
            run.days.append(records.new("stored_record", **{key: campaign[key] for key in records.SCOPE}, kind="daily_reconciliation",
                                        record_id=record_id, revision=1, body=found))
            if found["corrections"]:
                for correction in found["corrections"]:
                    run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {earlier}: correction: {correction}"))
            else:
                run.ran.append(_line(f"{IMPORT} {campaign['run_id']} {earlier}: re-reconciled, the stored day changed."))

    @staticmethod
    def _pending_day(run, record_id):
        return next((record for record in reversed(run.days) if record["record_id"] == record_id), None)

    def _weekly_report(self, run, body, slots):
        week, month = times.report_periods(slots[-1], self._zone(run.client_id, body))
        report = self._compose(run, week)
        if report is None:
            run.ran.append(f"{REPORT}: there is nothing to report on.")
        elif report["provider_status"] == "not_sent" and report["report_id"] not in [entry["report_id"] for entry in run.awaiting]:
            run.awaiting.append({"report_id": report["report_id"], "approval_id": None, "expires_at": time_text(slots[-1] + timedelta(days=7))})
        if month and self._compose(run, month):
            run.ran.append(f"{REPORT}: last month's review is stored. It is no second message.")

    def _compose(self, run, period):
        report = self.reports.compose(run.client_id, period)
        if report is None:
            return None
        if report["client_id"] != run.client_id:
            raise Refusal("the report is another client's")
        if not self._report_stays(run, report):
            return None
        return self.store.get(run.client_id, "report", report["report_id"]) or self.store.put("report", report)

    # ---- the owner's yes, and the one send -------------------------------------------------------------------
    def _send_when_approved(self, run, entry):
        """Ask once, wait, and send on the yes. The entry leaves the list when nothing more can come of it."""
        body = self.schedule(run.client_id)["body"]
        report = self.store.get(run.client_id, "report", entry["report_id"])

        def finish(text=None, result="ok"):
            run.awaiting.remove(entry)
            run.results[REPORT] = "failed" if run.results.get(REPORT) == "failed" else result
            if text:
                run.ran.append(_line(f"{REPORT} {entry['report_id']}: {text}"))
        if REPORT in body["opt_outs"] or report is None or report["provider_status"] != "not_sent":
            return finish()
        if not self._report_stays(run, report):
            return finish("a campaign in it has left this side, so it was not sent.")
        if entry["expires_at"] <= time_text(run.now):
            return finish("no yes came in time, so it was not sent.")
        if entry["approval_id"] is None:
            asked = self.approvals.handle(self._command(body, report, "approval.ask", {"request": self._request(report, entry)}))
            if asked["state"] != "done":
                raise Refusal("the owner could not be asked")
            entry["approval_id"] = asked["details"]["approval_id"]
            run.results.setdefault(REPORT, "ok")
            run.ran.append(_line(f"{REPORT} {entry['report_id']}: the owner is asked for a yes to send it."))
        try:
            approval = self.approvals.read(run.client_id, entry["approval_id"])
        except NotAvailable:
            run.results[REPORT] = "failed"
            run.ran.append(_line(f"{REPORT} {entry['report_id']}: the owner's answer could not be read; it is read again at the next run."))
            return None
        if approval is None or approval["status"] == "pending":
            return None
        if approval["status"] != "approved":
            return finish(f"the yes is {approval['status'].replace('_', ' ')}, so it was not sent.")
        self._hold(run)
        command = self._command(body, report, "report.send", {"report_id": report["report_id"]}, entry["approval_id"])
        result = self.store.begin_command(command) or self.store.finish_command(self.report_delivery.handle(command))
        return finish(f"{result['state']}. {result['message']}", "ok" if result["state"] == "done" else "failed")

    @staticmethod
    def _request(report, entry):
        return {"kind": "report_delivery", "action": "report.send", "object": {"kind": "report", "id": report["report_id"]},
                "plan": f"Send the report for {report['period']['start'][:10]} to {report['period']['end'][:10]} by {report['channel']}.",
                "audience": f"The approved recipient, {report['recipient_ref']}", "amount": None, "expires_at": entry["expires_at"],
                "undo": "A report that was sent cannot be taken back; a correction can follow it."}

    def _command(self, body, report, action, inputs, approval_id=None):
        """The key names the report's revision and the yes, so the same send is begun once, whoever begins it."""
        if not report["run_ids"]:
            raise Refusal("the report names no campaign")
        key = _id(f"schedule:{action}:{report['report_id']}:{report['revision']}:{approval_id}")
        return records.new("command", **{k: report[k] for k in ("client_id", "workspace_id", "location_id")}, run_id=report["run_ids"][0],
                           command_id=key, request_key=key, source_channel="schedule", principal={"kind": "engine", "id": self.worker},
                           binding_id=body["binding_id"], action=action, target={"kind": "report", "id": report["report_id"]},
                           expected_revision=report["revision"], inputs=inputs, approval_refs=[approval_id] if approval_id else [])
