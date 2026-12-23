"""F34: Conversions API sends through the client's Convert & Flow server workflow.

A server workflow carries the eligible downstream outcomes: Lead, registration, bookings and paid
outcomes. This module plans and records one send for one confirmed outcome line of the outcome
ledger (F36), records what the workflow reports, and registers Meta with daily reconciliation
(F37) as a claims source.

What it refuses, with nothing written and nothing sent:

  * a send without authorization: the authority (F03) is asked again at the moment of action for an
    unexpired owner's yes to publish this client's binding (kind `publish`, action `meta.send`);
  * a send without consent: the outcome line's consent must be granted, and a consent state that
    is given must say granted for ad_user_data and ad_personalization; denied or unknown is never
    sent;
  * a test event sent as a production conversion: a test-environment outcome needs Meta's test
    events code, and a test purchase is never sent without it;
  * an outcome that is not verified: only a confirmed or attended outcome line that the ledger
    holds, and is still the latest word for its business result, is eligible;
  * a refund or an attendance, which are not Meta conversion actions (a refund stays separate from
    the sale);
  * a sender plan in which no Conversions API workflow owns the action, or where owners overlap or
    identifiers mismatch (matrix.plan_senders).

Workflow delivery is distinct from attribution. A delivery record says only that the workflow
sent or delivered the event to Meta; it never writes the outcome ledger, never claims a conversion
and never adds anything to a CRM total. Meta's claims are recorded apart and registered with F37
as a claims source: their ids are checked against the authoritative ledger and their count is
never added to it. A successful workflow send does not prove ad attribution.

Offline only: nothing here calls Meta, Convert & Flow or any provider.
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from ufa.core.contracts import interfaces, records, validate

from .matrix import (
    CAPI_CONSENT_KEYS, META_EVENT, SOURCE_NAME, MetaRefusal, Problem, _is_id, _named, checked_binding,
    plan_senders,
)

SEND_ACTION = "meta.send"
SEND_KIND = "publish"
SEND_KIND_NAME = "meta_capi_send"
DELIVERY_KIND = "meta_delivery"
CLAIM_KIND = "meta_claim"
OUTCOME_ACTION = {"gift": "Lead", "contact": "Lead", "registration": "registration", "booking": "bookings", "sale": "paid_outcomes"}
NOT_CONVERSION = {"attendance": "attendance is not one of the seven Meta conversion actions",
                  "refund": "a refund is kept separate from the sale and is never sent as another purchase"}
CONFIRMED = ("confirmed", "attended")
CONSENT_STATES = ("granted", "denied", "unknown")
DELIVERY_STATES = ("sent", "delivered", "failed", "unknown")
FROZEN = ("delivered",)
TEST_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
PERIOD_SCHEMA, PERIOD_FILE = validate.resolve("#/$defs/period", "common.json")
MONEY_SCHEMA, MONEY_FILE = validate.resolve("#/$defs/money", "common.json")
TIME_SCHEMA, TIME_FILE = validate.resolve("#/$defs/time", "common.json")
RESULT_REF_SCHEMA, RESULT_REF_FILE = validate.resolve("#/$defs/result_ref", "common.json")


def _key(prefix: str, *parts: Any) -> str:
    return prefix + hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:32]


def _send_key(client_id, location_id, run_id, action, event_id, environment) -> str:
    return _key("ms-", client_id, location_id, run_id, action, event_id, environment)


def _delivery_key(client_id, location_id, run_id, action, event_id, environment) -> str:
    return _key("md-", client_id, location_id, run_id, action, event_id, environment)


def _claim_key(client_id, run_id, period) -> str:
    return _key("mc-", client_id, run_id, period["start"], period["end"])


def _checked_period(period: Any) -> Dict[str, str]:
    if not isinstance(period, dict):
        raise MetaRefusal("a period with start and end is required", problems=[Problem("period", "wrong_type", "must be an object")])
    found = validate.problems(period, PERIOD_SCHEMA, PERIOD_FILE, "period")
    if found:
        raise MetaRefusal("the period is not a fixed period", code="invalid_input",
                          problems=[Problem(p.where, p.code, p.message) for p in found])
    if period["start"] >= period["end"]:
        raise MetaRefusal("the period must end after it starts", problems=[Problem("period", "not_allowed", "start must be before end")])
    return {"start": period["start"], "end": period["end"]}


class MetaCapi:
    """F34's Conversions API side: plan a send, record the workflow delivery, register the F37 source.

    `store` is F04's store; `outcomes` is F36's outcomes interface (asked whether the ledger holds
    and still confirms the outcome; the store is read when it is absent); `authority` is F03's
    authority, asked again at the moment of each send. `now` returns the present UTC datetime.
    """

    def __init__(self, *, store: Any, outcomes: Any = None, authority: Any = None,
                 now: Optional[Callable[[], datetime]] = None) -> None:
        self.store, self.outcomes, self.authority = store, outcomes, authority
        self.now = now or (lambda: datetime.now(timezone.utc))

    # ---- the ledger check -------------------------------------------------------------------------
    def _ledger_lines(self, outcome: Dict[str, Any]) -> List[Dict[str, Any]]:
        client_id, location_id, run_id = outcome["client_id"], outcome["location_id"], outcome["run_id"]
        if self.outcomes is not None:
            return list(self.outcomes.lines(client_id, location_id, run_id) or [])
        found = self.store.find(client_id, "assignment_outcome", run_id=run_id)
        return [line for line in found if (line["location_id"], line["client_id"]) == (location_id, client_id)]

    def _verified_outcome(self, outcome: Dict[str, Any]) -> Optional[Problem]:
        """None when the ledger holds this exact outcome line and it is still confirmed; otherwise the problem."""
        lines = self._ledger_lines(outcome)
        matching = [line for line in lines if line["record_id"] == outcome["record_id"]]
        if not matching:
            return Problem("outcome.record_id", "missing_prerequisite", "the outcome ledger holds no such line; only a recorded outcome is sent")
        if records.canonical(matching[0]) != records.canonical(outcome):
            return Problem("outcome", "mismatched_outcome", "the line handed in is not the line the outcome ledger holds")
        latest = {}
        for line in lines:
            if line.get("outcome_key") == outcome["outcome_key"] and line["record_type"] in ("outcome", "status_change"):
                key = (line["event_at"], line["arrived_at"])
                if outcome["outcome_key"] not in latest or key >= latest[outcome["outcome_key"]][0]:
                    latest[outcome["outcome_key"]] = (key, line)
        if outcome["outcome_key"] in latest and latest[outcome["outcome_key"]][1]["status"] not in CONFIRMED:
            return Problem("outcome.status", "missing_prerequisite",
                           f"the latest word on this outcome is {latest[outcome['outcome_key']][1]['status']!r}; nothing is sent")
        return None

    # ---- the send ---------------------------------------------------------------------------------
    def plan_send(self, command: Dict[str, Any], *, outcome: Dict[str, Any], binding: Dict[str, Any],
                  declarations: List[Dict[str, Any]], consent: Optional[Dict[str, str]] = None,
                  test_event_code: Optional[str] = None) -> Dict[str, Any]:
        """The checked Conversions API event for one confirmed outcome, and the grant that allows it.

        Writes nothing. Raises MetaRefusal (or a contract error) when the send is blocked.
        """
        command = records.check("command", command)
        outcome = records.check("assignment_outcome", outcome)
        binding = checked_binding(binding)
        if command["action"] != SEND_ACTION:
            raise MetaRefusal("this part carries out only meta.send", code="unsupported",
                              problems=[Problem("command.action", "not_supported", f"must be {SEND_ACTION}")])
        for field in ("client_id", "workspace_id", "location_id"):
            if not (outcome[field] == command[field] == binding[field]):
                raise MetaRefusal("the command, the binding and the outcome name different accounts", code="not_authorized",
                                  problems=[Problem(field, "not_authorized", "does not match the command's scope")])
        if not command["run_id"] == outcome["run_id"]:
            raise MetaRefusal("the command and the outcome name different campaigns", code="not_authorized",
                              problems=[Problem("run_id", "not_authorized", "does not match the command's scope")])
        if command["binding_id"] != binding["binding_id"]:
            raise MetaRefusal("the command names another binding", code="not_authorized",
                              problems=[Problem("binding_id", "not_authorized", "does not name this client's binding")])
        kind = outcome["outcome_kind"]
        if kind in NOT_CONVERSION:
            raise MetaRefusal(NOT_CONVERSION[kind], code="unsupported",
                              problems=[Problem("outcome.outcome_kind", "not_supported", NOT_CONVERSION[kind])])
        action = OUTCOME_ACTION.get(kind)
        if action is None or outcome["record_type"] != "outcome" or outcome["status"] not in CONFIRMED:
            raise MetaRefusal("only a confirmed lead, registration, booking or sale outcome is sent to Meta", code="invalid_input",
                              problems=[Problem("outcome", "not_supported", "not a verified Meta outcome")])

        if outcome["consent"] != "granted":
            raise MetaRefusal("the person's consent is not granted; nothing is sent", code="not_authorized",
                              problems=[Problem("outcome.consent", f"consent_{outcome['consent']}", "consent is not granted")])
        if consent is not None:
            if not isinstance(consent, dict):
                raise MetaRefusal("consent must map consent keys to granted, denied or unknown", code="invalid_input",
                                  problems=[Problem("consent", "wrong_type", "must be an object")])
            for key in CAPI_CONSENT_KEYS:
                state = consent.get(key, "unknown")
                if state not in CONSENT_STATES:
                    raise MetaRefusal(f"consent for {key} is not a consent state", code="invalid_input",
                                      problems=[Problem(f"consent.{key}", "not_allowed", "granted, denied or unknown")])
                if state != "granted":
                    raise MetaRefusal(f"consent for {key} is {state}; nothing is sent", code="not_authorized",
                                      problems=[Problem(f"consent.{key}", "consent_denied" if state == "denied" else "consent_unknown",
                                                        "not granted")])

        object_ref = {"kind": "binding", "id": binding["binding_id"], "revision": binding["revision"]}
        if self.authority is None:
            raise MetaRefusal("no authority is wired; nothing is sent without the owner's yes", code="not_authorized",
                              problems=[Problem("authority", "not_authorized", "an owner's current yes is needed at the moment of the send")])
        try:
            grant = records.check_shape("grant", self.authority.check(command, SEND_KIND, object_ref))
        except interfaces.NotAuthorized as exc:
            raise MetaRefusal("this send has no current owner's yes", code="not_authorized",
                              problems=[Problem("approval_refs", "not_authorized", str(exc))]) from None

        verified = self._verified_outcome(outcome)
        if verified is not None:
            raise MetaRefusal("the outcome is not verified by the outcome ledger", code="missing_prerequisite", problems=[verified])

        page_key = outcome.get("page_key")
        plan = plan_senders(binding, declarations, page_key=page_key)
        action_plan = plan["actions"][action]
        capi_row = action_plan["senders"]["capi"]
        if capi_row["declaration"] is None or capi_row["role"] not in ("owner", "dual"):
            raise MetaRefusal(f"no Conversions API workflow owns {action} for this outcome", code="missing_prerequisite",
                              problems=[Problem(action, "missing_prerequisite", "the sender plan has no Conversions API workflow for this action")])
        capi, dual = capi_row["declaration"], action_plan["dual"]
        source = capi.get("event_id_source") or "outcome_key"
        event_id = outcome["outcome_key"] if source == "outcome_key" else outcome["unit_id"]
        if not _is_id(event_id):
            raise MetaRefusal("the outcome carries no stable event ID for the Conversions API send", code="invalid_input",
                              problems=[Problem("outcome.outcome_key", "bad_form", "a stable event ID is needed")])

        event_environment = outcome["environment"]
        if event_environment == "test":
            if not isinstance(test_event_code, str) or not TEST_CODE_RE.match(test_event_code):
                raise MetaRefusal("a test event is sent only in Meta's test events mode with its test code; "
                                  "a test purchase is never sent as a production conversion", code="invalid_input",
                                  problems=[Problem("test_event_code", "test_as_production",
                                                    "needed for a test-environment outcome")])
        elif test_event_code is not None:
            raise MetaRefusal("a production conversion is never sent in test events mode", code="invalid_input",
                              problems=[Problem("test_event_code", "not_allowed", "only a test-environment outcome carries a test code")])

        custom_data: Dict[str, Any] = {}
        if action == "paid_outcomes":
            value = outcome["value"]
            if not isinstance(value, dict) or value.get("amount_minor") is None or not value.get("currency"):
                raise MetaRefusal("a paid outcome needs its exact value and currency; null is never nought", code="invalid_input",
                                  problems=[Problem("outcome.value", "missing", "a purchase needs value and currency")])
            custom_data = {"value_minor": value["amount_minor"], "currency": value["currency"],
                           "transaction_id": outcome["outcome_key"]}

        event = {
            "action": action, "meta_event": META_EVENT[action], "dataset_id": binding["dataset_id"],
            "event_id": event_id, "event_id_source": source, "event_time": outcome["event_at"],
            "action_source": "website" if capi.get("site", "website") == "website" else "system_generated",
            "user_data": {"unit_ref": outcome["unit_id"]}, "custom_data": custom_data,
            "workflow_id": capi["workflow_id"], "environment": event_environment,
            "test_event_code": test_event_code if event_environment == "test" else None,
            "dedupe": ({"browser": dual["browser"], "server": "capi", "dataset_id": dual["dataset_id"],
                        "event_name": dual["event_name"], "event_id_source": dual["event_id_source"]} if dual else None),
            "outcome": {"record_id": outcome["record_id"], "outcome_key": outcome["outcome_key"],
                        "outcome_kind": kind, "provider_key": outcome["provider_key"]},
            "approved_by": grant["approval_id"],
            "matching": "platform-supported, consented matching only; secrets stay server-side",
        }
        return {"command": command, "outcome": outcome, "binding": binding, "grant": grant, "action": action,
                "owner": capi_row["role"], "dual": dual, "event": event}

    def send(self, command: Dict[str, Any], *, outcome: Dict[str, Any], binding: Dict[str, Any],
             declarations: List[Dict[str, Any]], consent: Optional[Dict[str, str]] = None,
             test_event_code: Optional[str] = None) -> Dict[str, Any]:
        """Record one authorized Conversions API send for the client's server workflow and return its Result.

        The same outcome sent again is the same event: the same send record comes back and no second
        one is made. Nothing is sent by this process; the workflow carries the event.
        """
        prepared = self.plan_send(command, outcome=outcome, binding=binding, declarations=declarations,
                                   consent=consent, test_event_code=test_event_code)
        command, event, binding = prepared["command"], prepared["event"], prepared["binding"]
        record_id = _send_key(command["client_id"], command["location_id"], command["run_id"],
                              event["action"], event["event_id"], event["environment"])
        with self.store.transaction(command["client_id"]):
            existing = self.store.get(command["client_id"], SEND_KIND_NAME, record_id)
            if existing is not None:
                if existing["body"] != event:
                    raise interfaces.Conflict("this event ID already carries another Meta event")
                record = existing
            else:
                record = records.new("stored_record", **{field: command[field] for field in records.SCOPE},
                                     kind=SEND_KIND_NAME, record_id=record_id, revision=1, body=event)
                self.store.put(SEND_KIND_NAME, record)
        at = records.time_text(self.now())
        details = {"send_id": record_id, "event_id": event["event_id"], "event_name": event["meta_event"],
                   "dataset_id": event["dataset_id"], "action": event["action"], "workflow_id": event["workflow_id"],
                   "environment": event["environment"], "dual": event["dedupe"]}
        return records.result_for(command, "done",
                                  f"Prepared {event['meta_event']} for the Conversions API workflow; its delivery is recorded apart from attribution.",
                                  at, details=details,
                                  object_refs=[{"kind": "binding", "id": binding["binding_id"], "revision": binding["revision"]}],
                                  prior_version=binding["revision"], observed_version=binding["revision"])

    def sends(self, client_id: str, run_id: str) -> List[Dict[str, Any]]:
        """The run's planned Conversions API sends, oldest first."""
        return self.store.find(_named(client_id), SEND_KIND_NAME, run_id=run_id)

    # ---- workflow delivery, apart from attribution --------------------------------------------------
    def record_delivery(self, client_id: str, run_id: str, *, event_id: str, state: str,
                        receipt: Optional[str] = None, read_at: Optional[str] = None) -> Dict[str, Any]:
        """Record what the server workflow reports for one planned send: sent, delivered, failed or unknown.

        Only the workflow's delivery is recorded. `attribution` stays null, no outcome line and no
        Meta claim is written: a delivered event is not a conversion and proves no ad attribution.
        A delivered event stays delivered; the same state again returns the record as it stands.
        """
        client_id = _named(client_id)
        if state not in DELIVERY_STATES:
            raise MetaRefusal("a delivery state is sent, delivered, failed or unknown", code="invalid_input",
                              problems=[Problem("state", "not_allowed", f"must be one of {', '.join(DELIVERY_STATES)}")])
        if receipt is not None:
            broken = validate.problems(receipt, RESULT_REF_SCHEMA, RESULT_REF_FILE, "receipt")
            if broken:
                raise MetaRefusal("the receipt is not a workspace path or an https address", code="invalid_input",
                                  problems=[Problem(p.where, p.code, p.message) for p in broken])
        at = read_at or records.time_text(self.now())
        broken = validate.problems(at, TIME_SCHEMA, TIME_FILE, "read_at")
        if broken:
            raise MetaRefusal("read_at is not a UTC time", code="invalid_input",
                              problems=[Problem(p.where, p.code, p.message) for p in broken])
        sends = [record for record in self.sends(client_id, run_id) if record["body"]["event_id"] == event_id]
        if len(sends) != 1:
            raise MetaRefusal("there is no planned Conversions API send for this event", code="missing_prerequisite",
                              problems=[Problem("event_id", "missing_prerequisite", "plan and send the event first")])
        sent, event = sends[0], sends[0]["body"]
        record_id = _delivery_key(client_id, sent["location_id"], run_id, event["action"], event_id, event["environment"])
        body = {"send_id": sent["record_id"], "event_id": event_id, "event_name": event["meta_event"],
                "dataset_id": event["dataset_id"], "workflow_id": event["workflow_id"], "environment": event["environment"],
                "action": event["action"], "state": state, "read_at": at, "receipt": receipt,
                "attribution": None, "note": "Workflow delivery only: not a conversion and no proof of ad attribution."}
        with self.store.transaction(client_id):
            existing = self.store.get(client_id, DELIVERY_KIND, record_id)
            if existing is not None:
                if existing["body"]["state"] == state:
                    return existing
                if existing["body"]["state"] in FROZEN:
                    raise interfaces.Conflict("this event was already delivered; a delivery receipt is never rewritten")
                revision = existing["revision"] + 1
            else:
                revision = 1
            record = records.new("stored_record", client_id=client_id, workspace_id=sent["workspace_id"],
                                 location_id=sent["location_id"], run_id=run_id, kind=DELIVERY_KIND,
                                 record_id=record_id, revision=revision, body=body)
            self.store.put(DELIVERY_KIND, record)
            return record

    def delivery(self, client_id: str, run_id: str, event_id: str) -> Optional[Dict[str, Any]]:
        """The latest delivery record of one event, or None when the workflow has not reported."""
        for record in self.store.find(_named(client_id), DELIVERY_KIND, run_id=run_id):
            if record["body"]["event_id"] == event_id:
                return record
        return None

    def deliveries(self, client_id: str, run_id: str) -> List[Dict[str, Any]]:
        """The run's workflow delivery records, oldest first."""
        return self.store.find(_named(client_id), DELIVERY_KIND, run_id=run_id)

    # ---- Meta's claims, apart from CRM totals (F37) --------------------------------------------------
    def record_claims(self, client_id: str, workspace_id: str, location_id: str, run_id: str, period: Dict[str, str], *,
                      claim_ids: List[str], spend: Optional[Dict[str, Any]] = None, read_at: Optional[str] = None,
                      given_by_owner: bool = False) -> Dict[str, Any]:
        """Record what Meta reports as attributed conversions for one fixed period.

        These are the platform's claims, never a CRM count: the reading registered with F37 carries
        them as a claims source, checked by id against the authoritative ledger and never added to
        it. An empty list is a claim of nought; a period never reported is None (missing), not zero.
        """
        client_id = _named(client_id)
        for name, value in (("workspace_id", workspace_id), ("location_id", location_id), ("run_id", run_id)):
            if not _is_id(value):
                raise MetaRefusal(f"{name} must be an opaque id", code="invalid_input",
                                  problems=[Problem(name, "bad_form", "must be an opaque id")])
        period = _checked_period(period)
        if not isinstance(claim_ids, list) or any(not _is_id(item) for item in claim_ids):
            raise MetaRefusal("claim_ids must be a list of opaque ids", code="invalid_input",
                              problems=[Problem("claim_ids", "bad_form", "a list of ids")])
        if spend is not None and validate.problems(spend, MONEY_SCHEMA, MONEY_FILE, "spend"):
            raise MetaRefusal("spend must be whole minor units with a currency", code="invalid_input",
                              problems=[Problem(p.where, p.code, p.message) for p in validate.problems(spend, MONEY_SCHEMA, MONEY_FILE, "spend")])
        if not isinstance(given_by_owner, bool):
            raise MetaRefusal("given_by_owner must be true or false", code="invalid_input",
                              problems=[Problem("given_by_owner", "wrong_type", "must be true or false")])
        at = read_at or records.time_text(self.now())
        if validate.problems(at, TIME_SCHEMA, TIME_FILE, "read_at"):
            raise MetaRefusal("read_at is not a UTC time", code="invalid_input",
                              problems=[Problem("read_at", "bad_form", "a UTC time")])
        body = {"source": SOURCE_NAME, "period": period, "total": len(claim_ids), "ids": list(claim_ids),
                "spend": copy.deepcopy(spend), "read_at": at, "given_by_owner": given_by_owner}
        record_id = _claim_key(client_id, run_id, period)
        with self.store.transaction(client_id):
            existing = self.store.get(client_id, CLAIM_KIND, record_id)
            if existing is not None and existing["body"] == body:
                return existing
            revision = existing["revision"] + 1 if existing else 1
            record = records.new("stored_record", client_id=client_id, workspace_id=workspace_id,
                                 location_id=location_id, run_id=run_id, kind=CLAIM_KIND, record_id=record_id,
                                 revision=revision, body=body)
            self.store.put(CLAIM_KIND, record)
            return record

    def read(self, client_id: str, run_id: str, period: Dict[str, str]) -> Optional[Dict[str, Any]]:
        """The `source_reading` Meta reports for this client, run and period, or None when nothing was reported."""
        client_id = _named(client_id)
        if not _is_id(run_id):
            raise MetaRefusal("run_id must be an opaque id", code="invalid_input",
                              problems=[Problem("run_id", "bad_form", "must be an opaque id")])
        period = _checked_period(period)
        record = self.store.get(client_id, CLAIM_KIND, _claim_key(client_id, run_id, period))
        if record is None:
            return None
        body = record["body"]
        return records.check_shape("source_reading", {
            "read_at": body["read_at"], "total": body["total"], "spend": copy.deepcopy(body["spend"]),
            "ids": list(body["ids"]), "given_by_owner": body["given_by_owner"]})

    def register_source(self, reconciler: Any) -> Any:
        """Register Meta with daily reconciliation (F37) as a claims source.

        Its ids are checked against the authoritative ledger's ids; its total and spend are never
        summed into CRM conversions. Returns the reconciler."""
        reconciler.register_source(SOURCE_NAME, self.read, claims=True)
        return reconciler
