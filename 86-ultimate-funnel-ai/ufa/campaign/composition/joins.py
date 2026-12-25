"""Where one feature's answer becomes the next one's question: counting, sources, reports and learning."""
from __future__ import annotations

import importlib.util
import sys
from datetime import timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Conflict, LostLease, NoClient, NotAvailable, Refusal
from ufa.experiments.backlog import Recommendations
from ufa.journeys.events.ledger import APPOINTMENT, EVENT
from ufa.journeys.forms import intake as form_intake, restrictions
from ufa.journeys.payments import ledger as payment_ledger
from ufa.measurement.metrics import BusinessMetrics
from ufa.measurement.reconcile import Reconciler
from ufa.measurement.reconcile.reconciler import NotConnected
from ufa.operations.scheduler import Scheduler
from ufa.operations.scheduler.scheduler import IMPORT
from ufa.reports.compose import ReportComposer, previous_week

LEDGER_FILE = ("shared-utils", "signature_launch", "design", "learning", "learning_ledger.py")
CONFIRMED = ("confirmed", "attended")
KINDS = ("sign_up", "payment", "booking", "attendance")
# A playbook's own word for the result that shows quality, and the counted record that proves it.
# A workshop is checked by proposals or paid engagements (REA 3): only the paid engagement is counted.
QUALITY_RECORD = {"purchase": "sale", "qualified_call": "attendance", "attended_tour": "attendance", "proposal": "sale"}
# The generic `quality_check` names no record of its own: it is each person who came or paid after signing up, counted once.
CAME_OR_PAID = ("attendance", "sale")
# The id each record carries from the account it came from: the same id twice is the same record.
OWN_ID = {"sign_up": "source_record_id", "payment": "event_id", "booking": "booking_record_id", "attendance": "source_record_id"}
HANDED_OVER = "convert_and_flow_records"  # the host's own reader of what Convert & Flow hands over, when it has one


class Counting:
    """What a journey takes in becomes one line of F36's ledger, in the same transaction. The ledger drops a
    repeat by its business result, so a callback that comes twice is counted once.

    A line names the version whose form was filled and no experiment: Convert & Flow splits the visitors and
    keeps the visits, so the engine holds no assignment to join a page test's sign-up to."""

    def __init__(self, store, outcomes, experiments, payments, events, now):
        self.store, self.outcomes, self.experiments = store, outcomes, experiments
        self.payments, self.events, self.now = payments, events, now

    def _line(self, scope, kind, key, unit, *, at, status="confirmed", source="convert_and_flow", delivery=None,
              value=None, environment="live", **about):
        first = next((line for line in self.outcomes.lines(scope["client_id"], scope["location_id"], scope["run_id"]) or ()
                      if line["unit_id"] == unit and line["outcome_kind"] == "registration"), {})
        known = {name: first.get(name) for name in ("page_key", "arm", "audience_tag")}
        return self.outcomes.record(records.new(
            "assignment_outcome", **{name: scope[name] for name in records.SCOPE}, record_id=f"{kind}:{key}:{status}", record_type="outcome",
            unit_id=unit, experiment_id=None, assigned_at=None, consent=about.pop("consent", None) or first.get("consent") or "unknown", release_id=None,
            event_source=source, first_source=None, latest_source=None, provider_key=delivery, outcome_key=key, outcome_kind=kind,
            event_at=at, arrived_at=records.time_text(self.now()), status=status, value=value, environment=environment,
            **{**known, **about}))

    def sign_up(self, submission, *, entries):
        """Take in one start, abandonment or finished form (F27) and count a finished one once."""
        with self.store.transaction(submission["client_id"]):
            taken = form_intake.accept(self.store, submission, entries=entries, now=self.now)
            if taken["state"] == "registered":
                kept = self.store.get(submission["client_id"], form_intake.REGISTRATION, taken["registration_id"])["body"]
                self._line(submission, "registration", taken["registration_id"], kept["contact_id"], at=kept["registered_at"],
                           delivery=kept["source_record_id"], page_key=kept["page_key"], arm=kept["version"],
                           audience_tag=kept["audience_tag"], consent=submission.get("consent"))
        return taken

    def sign_ups(self, client_id, run_id):
        """Sign-ups for each version (F27); not counted until the owner has proven that the version mark arrives."""
        return form_intake.report_signups(self.store, client_id, run_id)

    def payment(self, event, **more):
        """Take in one payment, refund or opt-out webhook (F30) and count a verified sale or refund once."""
        taken = self.payments.accept_webhook(event, **more)
        change = taken.get("change")
        if change and not taken.get("synthetic"):
            sale = change["type"] == "sale"
            self._line(event, change["type"], taken["transaction_ref"] if sale else change["source_event_id"], taken["contact_ref"],
                       at=change["occurred_at"], status="confirmed" if sale else "refunded", source=event["source"], delivery=event["event_id"],
                       value={"amount_minor": change["amount_minor"], "currency": change["currency"]}, environment=event.get("environment", "live"))
        return taken

    def booking(self, booking):
        """Book one appointment (F29) and count it once. The first booking of a start brings that start with it:
        `event`, an object with its title, starts_at, zone and owner_id."""
        event = booking.get("event")
        if event is not None and not isinstance(event, dict):
            raise Refusal("the event of a booking is an object with its title, starts_at, zone and owner_id")
        with self.store.transaction(booking["client_id"]):
            if event and not self.store.get(booking["client_id"], EVENT, booking.get("event_id") or "none"):
                self.events.create_event({**event, **{name: booking.get(name) for name in (*records.SCOPE, "event_id")}})
            taken = self.events.book(booking)
            if taken["state"] in ("confirmed", "re_entry"):
                self._appointment(booking["client_id"], taken["appointment_id"], "booking", "confirmed", booking["booking_source"])
        return taken

    def attendance(self, mark):
        """Record who came (F29), from a source that is not the booking, and count it once. A mark may name the
        appointment by the account's own `booking_record_id`: the appointment's id is known to the engine alone."""
        with self.store.transaction(mark["client_id"]):
            if "appointment_id" not in mark and mark.get("booking_record_id"):
                mark = {**mark, "appointment_id": next((one["record_id"] for one in self.store.find(mark["client_id"], APPOINTMENT, run_id=mark["run_id"])
                                                        if one["body"]["booking_record_id"] == mark["booking_record_id"]), None)}
            taken = self.events.record_attendance(mark)
            if not taken["duplicate"]:
                self._appointment(mark["client_id"], taken["appointment_id"], "attendance", taken["state"], mark["attendance_source"])
        return taken

    def _appointment(self, client_id, appointment_id, kind, status, source):
        record = self.store.get(client_id, APPOINTMENT, appointment_id)
        body = record["body"]
        self._line(record, kind, appointment_id if kind == "booking" else f"{appointment_id}:attendance", body["contact_id"], status=status,
                   at=body["booked_at"] if kind == "booking" else body["attended_at"] or records.time_text(self.now()),
                   source=source, delivery=None, environment=body["environment"])

    def arms(self, experiment, numbers, *, mature_before):
        """The `outcome_counts` of A and B for F44: visits and sign-ups as Convert & Flow counted them (F42),
        and the results old enough to judge from the ledger."""
        page_key, metric = experiment["route"]["page_key"], experiment["outcome"]["metric"]
        lines = self.outcomes.lines(experiment["client_id"], experiment["location_id"], experiment["run_id"])
        counts = {}
        for row in numbers:
            mine = [line for line in lines or () if line["environment"] == "live" and (line["page_key"], line["arm"]) == (page_key, row["version"])]
            old = {line["unit_id"] for line in mine if line["event_at"] < mature_before}
            last = {line["outcome_key"]: line for line in sorted(mine, key=lambda line: line["event_at"])}
            mature = {}
            for line in last.values():
                if line["unit_id"] in old:
                    mature[line["outcome_kind"]] = mature.get(line["outcome_kind"], 0) + (line["status"] in CONFIRMED)
            quality = experiment["quality"]["metric"]
            for word, kind in ((metric, "registration"), (quality, QUALITY_RECORD.get(quality))):  # the sign-up is every page's own result
                if kind in mature:
                    mature[word] = mature[kind]
            if quality == "quality_check" and any(kind in mature for kind in CAME_OR_PAID):
                mature[quality] = len({line["unit_id"] for line in last.values() if line["unit_id"] in old
                                       and line["outcome_kind"] in CAME_OR_PAID and line["status"] in CONFIRMED})
            counts[row["version"]] = records.check_shape("outcome_counts", {
                "assigned": row["visits"], "by_kind": {metric: row["sign_ups"]}, "unattributed": 0,
                "mature_by_kind": mature if lines is not None else None})
        return counts["A"], counts["B"]


def count_record(counting, store, kind, record, *, scope=None):
    """Count one record a live account handed over, once, by the record's own id.

    `scope` fills what the record leaves out (the command's client and campaign); a record that names
    another client, campaign, location or workspace is refused and nothing of it is counted. A record
    with no id of its own is refused by that field's name and nothing of it is counted. Returns the
    counting module's own outcome for the record."""
    if kind not in KINDS:
        raise Refusal(f"{kind!r} is not a kind of record that is counted")
    if not isinstance(record, dict):
        raise Refusal("a handed-over record must be a JSON object")
    own = record.get(OWN_ID[kind])
    if not isinstance(own, str) or not own.strip():
        raise Refusal(f"this {kind} record has no {OWN_ID[kind]}, so nothing of it was counted")
    for name, value in (scope or {}).items():
        if name in record and record[name] != value:
            raise Refusal(f"the record is for another {name}, so nothing of it was counted")
    record = {**(scope or {}), **record}
    if kind == "sign_up":
        copies = store.find(record["client_id"], "form_copy", run_id=record["run_id"])
        return counting.sign_up(record, entries=restrictions.entries(copies))
    if kind == "payment":
        return counting.payment(record)
    if kind == "booking":
        return counting.booking(record)
    return counting.attendance(record)


def split_reading(result):
    """F42's read of Convert & Flow's own count of one test, as F37 checks a source; None when nothing was counted."""
    details = result["details"]
    if result["state"] != "done" or details["source"] == "not_counted":
        return None
    counted = [line["sign_ups"] for line in details["numbers"]]
    return {"read_at": details["read_at"], "total": None if None in counted else sum(counted), "spend": None, "ids": [],
            "given_by_owner": details["source"] == "given_by_owner"}


class Sources:
    """F37's daily check, with the sources a campaign really uses: Convert & Flow until a live reader
    exists (not connected: no count from it, and never the engine's own ledger read back as its answer;
    a test's decision hands in the count of its own split, which was read from Convert & Flow),
    payments once it has taken one, and Meta when an ad channel of its binding is Meta. A source it does
    not use would stay missing and hold back every decision."""

    def __init__(self, store, outcomes, meta, now):
        self.store, self.outcomes, self.meta, self.now = store, outcomes, meta, now
        self._more, self._made = {}, {}

    def register_source(self, name, read, **kind):
        """One more source for every campaign, such as a channel the owner has connected (F35)."""
        if name in self._more or name in ("convert_and_flow", "payments", "meta"):
            raise Conflict(f"the source {name!r} is already registered")
        self._more[name] = (read, kind)
        self._made.clear()

    def reconcile(self, client_id, run_id, period, *, convert_and_flow=None):
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        campaign = self.store.get(client_id, "campaign", run_id)
        channels = {b["channel"] for b in self.store.find(client_id, "binding") if campaign and b["location_id"] == campaign["location_id"]}
        used = (bool(self.store.find(client_id, payment_ledger.KIND_TRANSACTION, run_id=run_id)), "meta" in channels)
        if convert_and_flow:
            return self._reconciler(*used, convert_and_flow=convert_and_flow).reconcile(client_id, run_id, period)
        if used not in self._made:
            self._made[used] = self._reconciler(*used)
        return self._made[used].reconcile(client_id, run_id, period)

    def _reconciler(self, payments, meta, convert_and_flow=None):
        made = Reconciler(now=self.now, store=self.store)
        made.register_source("convert_and_flow", (lambda *_: convert_and_flow) if convert_and_flow else self._not_connected, authoritative=True)
        if payments:  # the payment processor is the system of record for sales, as Convert & Flow is for sign-ups
            payment_ledger.register_source(SimpleNamespace(register_source=partial(made.register_source, authoritative=True)),
                                           self.store, now=self.now)
        if meta:
            self.meta.register_source(made)
        for name, (read, kind) in self._more.items():
            made.register_source(name, read, **kind)
        return made

    @staticmethod
    def _not_connected(client_id, run_id, period):
        """No live Convert & Flow reader exists yet: the source is not connected and has no count."""
        raise NotConnected("convert_and_flow is not connected")


class DailyImport(Scheduler):
    """F50's scheduler, whose daily import first counts what Convert & Flow handed over for the day.

    The host hands records over with `convert_and_flow_records(client_id, run_id, period)`, a list of
    `{"kind": sign_up|payment|booking|attendance, "record": {...}}`; a host without that method has
    handed over nothing. Each record is counted once by its own id through the one `Counting`, then the
    day is reconciled as F50 does. When nothing is handed over the job says so and counts nothing."""

    def __init__(self, *, counting, **more):
        super().__init__(**more)
        self.counting = counting

    def _import_day(self, run, campaign, day, period):
        self._count_handed_over(run, campaign, day, period)
        super()._import_day(run, campaign, day, period)

    def _say(self, run, text):
        run.ran.append(" ".join(str(text).split())[:300])

    def _count_handed_over(self, run, campaign, day, period):
        client_id, run_id = campaign["client_id"], campaign["run_id"]
        reader = getattr(self.host, HANDED_OVER, None)
        try:
            held = reader(client_id, run_id, dict(period)) if callable(reader) else None
            if held is not None and not isinstance(held, (list, tuple)):
                raise TypeError("the handed-over records are a list")
            items = list(held or ())
        except LostLease:
            raise
        except Exception as exc:  # noqa: BLE001 - the day is still reconciled; an exception's text may hold a secret
            self._say(run, f"{IMPORT} {run_id} {day}: the handed-over records could not be read ({type(exc).__name__}); nothing was counted.")
            return
        scope = {name: campaign[name] for name in records.SCOPE}
        counted = repeated = 0
        refused = []
        for item in items:
            kind = item.get("kind") if isinstance(item, dict) else None
            if kind not in KINDS:
                refused.append("a handed-over record names no kind of sign_up, payment, booking or attendance")
                continue
            before = len(self.store.find(client_id, "assignment_outcome", run_id=run_id))
            try:
                count_record(self.counting, self.store, kind, item.get("record"), scope=scope)
            except (Refusal, ValueError) as why:
                refused.append(" ".join(str(why).split())[:200])
                continue
            if len(self.store.find(client_id, "assignment_outcome", run_id=run_id)) > before:
                counted += 1
            else:
                repeated += 1
        said = (f"{IMPORT} {run_id} {day}: the host handed over no Convert & Flow records; nothing was counted."
                if not items else
                f"{IMPORT} {run_id} {day}: {len(items)} handed over, {counted} counted, {repeated} already counted"
                + (f", {len(refused)} refused." if refused else "."))
        try:
            sentence = self._sign_ups_sentence(client_id, run_id)
        except Exception as exc:  # noqa: BLE001 - the day is still reconciled; only its kind is said
            sentence = f"Sign-ups by version were not read ({type(exc).__name__})."
        self._say(run, f"{said} {sentence}")
        for why in refused:
            self._say(run, f"{IMPORT} {run_id} {day}: refused: {why}")

    def _sign_ups_sentence(self, client_id, run_id):
        found = self.counting.sign_ups(client_id, run_id)
        by_version = found.get("by_version")
        if by_version is None:
            return "Sign-ups by version: not counted (the version mark has not been proven)."
        return "Sign-ups by version: " + ", ".join(f"{version} {by_version[version]}" for version in sorted(by_version)) + "."


class AudienceMetrics(BusinessMetrics):
    """F38's figures, and one more for each audience of the campaign's pages, so a report has a line for each."""

    def figures(self, client_id, run_id, period):
        found = super().figures(client_id, run_id, period)
        if found is None:
            return None
        pages = {page["page_key"]: page["rules"]["audience_tag"] for destination in self.store.find(client_id, "destination", run_id=run_id)
                 for page in destination["pages"] if (page["rules"] or {}).get("audience_tag")}
        campaign = self.store.get(client_id, "campaign", run_id)
        lines = [line for line in self.outcomes.lines(client_id, campaign["location_id"], run_id, period=period) or ()
                 if line["environment"] == "live" and line["outcome_kind"] == "registration" and line["status"] in CONFIRMED] if campaign else []
        for page_key, tag in pages.items():
            mine = [line["arm"] for line in lines if line["page_key"] == page_key]
            found.append(records.check_shape("figure", {
                "name": f"sign_ups_from_{tag}", "value": len(mine), "count": len(mine), "denominator": None, "currency": None,
                "source": "outcome ledger (F36)", "note": f"version A: {mine.count('A')}, version B: {mine.count('B')}"}))
        return found


class LiveRecommendations(Recommendations):
    """F41 with the week that has just ended; on its own it reads one fixed example week."""

    def next_change(self, client_id, run_id):
        bindings = self.store.find(client_id, "binding")
        self.period = previous_week(self.now(), bindings[0]["timezone"] if len(bindings) == 1 else "UTC")
        return super().next_change(client_id, run_id)


class Reports:
    """F48's composer for whichever client is asked for, in that client's own time zone and currency."""

    def __init__(self, store, metrics, reconciliation, recommendations, host, now, move):
        self.store, self.now = store, now
        self._make = partial(ReportComposer, store, metrics, reconciliation, recommendations, host, now=now, move=move)

    def _of(self, client_id):
        bindings = self.store.find(client_id, "binding")
        schedule = self.store.get(client_id, "schedule", "schedule")
        named = schedule and schedule["body"]["binding_id"]
        mine = [b for b in bindings if named in (None, b["binding_id"])]
        if len(mine) > 1:
            raise Refusal(f"this client has {len(mine)} bindings; name the one its schedule is for")
        return self._make(binding=mine[0] if mine else None)

    def compose(self, client_id, period, **more):
        return self._of(client_id).compose(client_id, period, **more)

    def scheduled_summary(self, client_id, **more):
        return self._of(client_id).scheduled_summary(client_id, **more)


class Learning:
    """D15's learning ledger, one file for each client in that client's own folder of the workspace. A finished
    test's decision also lives in the shared store, so a computer with an empty folder still knows it."""

    def __init__(self, host, store=None):
        self.host, self.store = host, store

    def _of(self, client_id):
        path = Path(__file__).resolve().parents[4].joinpath(*LEDGER_FILE)
        module = sys.modules.get("ufa_learning_ledger")
        if module is None:
            if not path.is_file():
                raise NotAvailable("the shared learning ledger is not on this machine")
            spec = importlib.util.spec_from_file_location("ufa_learning_ledger", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            sys.modules["ufa_learning_ledger"] = module
        ledger = module.LearningLedger(self.host.run_folder(client_id, "learning-ledger"))
        for finish in self.store.find(client_id, "test_finish") if self.store is not None else ():
            body = finish["body"]
            decision = self.store.get(client_id, "decision", body["decision_id"]) if body.get("ledger_written") is True else None
            if decision is not None:
                ledger.add(decision)
        return ledger

    def next_idea(self, client_id, page_kind, visitor_temperature, *, not_possible=()):
        return self._of(client_id).next_idea(client_id, page_kind, visitor_temperature, not_possible=not_possible)

    def add(self, decision):
        return self._of(decision["client_id"]).add(decision)


def quality_cutoff(experiment, now):
    """A first result earlier than this is old enough to judge its quality."""
    return records.time_text(now - timedelta(days=experiment["quality"]["window_days"]))
