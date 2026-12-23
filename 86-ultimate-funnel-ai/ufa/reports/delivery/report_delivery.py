"""F49 — client delivery and corrections.

The `report_delivery` module carries out the one action it owns, `report.send` (actions.json), and the
smaller steps around it: approving the client's one recipient and channel, opting a recipient out,
reconciling provider statuses, recording provider receipts and linking a corrected report to its
predecessor.

One report of a client goes to that client's approved recipient and channel only. Before anything leaves
the engine the rendered report file is copied into the delivery's own kept file, the owner's yes is
checked again at the moment of action (F03), and a `report_delivery` stored record is written holding the
permission, the frozen rendered copy and a durable provider request key. The channel is called with that
same key on every attempt, so a retry or a replay can never look like a second message.

What the provider said is what is recorded. A "sent" answer is never shown as delivered or read: only a
provider delivery receipt moves a delivery to `delivered`, and a read or opened receipt is refused and
never stored. A confirmed provider failure is retried once and, if it fails again, raised to the operator.
A send that gets no answer is left `unknown` and is never sent again before `reconcile` has asked the
provider; a delivery that stays unconfirmed is raised to the operator once.

The email provider itself is a port (`channel`), wired in by another adapter. No email provider is
documented in this repository, so the module ships switched off: `UnavailableChannel` says so plainly and
no send is attempted until a channel is connected.

The channel object answers two calls, and nothing here reaches a network by itself:

    channel.available -> bool
    channel.send(request) -> {"status": "sent"|"delivered"|"failed"|"timeout"|"unknown", "message_id": id|None, "line": str}
    channel.status(request_key, message_id) -> {"status": "sent"|"delivered"|"failed"|"not_received"|"unknown"|"unavailable", ...}

`request` is {"request_key", "report_id", "report_revision", "delivery_key", "recipient_ref", "channel",
"html", "label", "corrects_report_id"}. A receipt pushed by the provider is given to `record_receipt`.
"""
from __future__ import annotations

import hashlib

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, NotAuthorized, NotAvailable, Refusal

MODULE = "report_delivery"
ACTION = "report.send"
APPROVAL_KIND = "report_delivery"
CHANNELS = ("email", "telegram", "chat", "command_center")
PROFILE_KIND = "report_delivery_profile"
PROFILE_ID = "report-delivery-profile"
DELIVERY_KIND = "report_delivery"
OPT_OUT_KIND = "report_opt_out"
LINE = 300


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _one_line(text, limit=LINE):
    return " ".join(str(text).split())[:limit] or "No details."


def _id_problems(value, where):
    return validate.problems(value, {"$ref": "#/$defs/id"}, "common.json", where)


def _message_id(value):
    """A provider's message id when it is an opaque id, else None. A provider is never trusted blindly."""
    if isinstance(value, str) and not _id_problems(value, "provider_message_id"):
        return value
    return None


class UnavailableChannel:
    """The email port switched off: no proven provider is connected on this machine, and it says so."""

    name = "switched_off"
    available = False

    def send(self, request):
        return {"status": "unavailable", "message_id": None,
                "line": "No proven email channel is connected on this machine; delivery stays switched off."}

    def status(self, request_key, message_id=None):
        return {"status": "unavailable", "message_id": None,
                "line": "No proven email channel is connected on this machine; status cannot be read."}


class ReportDelivery:
    """Client delivery and corrections: the `report_delivery` module (F49)."""

    module = MODULE
    SEND_ANSWERS = ("sent", "delivered", "failed", "timeout", "unknown")
    STATUS_ANSWERS = ("sent", "delivered", "failed", "not_received", "unknown", "unavailable")
    RECEIPT_STATUSES = ("delivered", "failed")

    def __init__(self, *, host, store, authority, now, channel=None):
        self.host, self.store, self.authority, self.now = host, store, authority, now
        self.channel = channel if channel is not None else UnavailableChannel()

    def _at(self):
        return records.time_text(self.now())

    # ---- the approved recipient and channel, one per client ---------------------------------------------
    def approve_recipient(self, client_id, recipient_ref, *, workspace_id, location_id, channel="email",
                          delivery_enabled=False, approved_by=None):
        """Save this client's one approved recipient and channel; a change makes the next revision."""
        _named(client_id)
        problems = (_id_problems(recipient_ref, "recipient_ref") + _id_problems(workspace_id, "workspace_id")
                    + _id_problems(location_id, "location_id"))
        if approved_by is not None:
            problems += _id_problems(approved_by, "approved_by")
        if channel not in CHANNELS:
            problems.append(validate.Problem("channel", "not_allowed", f"{channel!r} is not one of {', '.join(CHANNELS)}"))
        if not isinstance(delivery_enabled, bool):
            problems.append(validate.Problem("delivery_enabled", "wrong_type", "must be boolean"))
        if problems:
            raise records.ContractError(PROFILE_KIND, problems)
        body = {"recipient_ref": recipient_ref, "channel": channel, "delivery_enabled": delivery_enabled,
                "approved_by": approved_by, "approved_at": self._at()}
        existing = self.store.get(client_id, PROFILE_KIND, PROFILE_ID)
        if existing is not None:
            old = {k: v for k, v in existing["body"].items() if k != "approved_at"}
            new = {k: v for k, v in body.items() if k != "approved_at"}
            if old == new:
                return existing
        revision = (existing["revision"] + 1) if existing is not None else 1
        record = records.new("stored_record", client_id=client_id, workspace_id=workspace_id, location_id=location_id,
                             run_id=None, kind=PROFILE_KIND, record_id=PROFILE_ID, revision=revision, body=body)
        return self.store.put(PROFILE_KIND, record)

    def note_opt_out(self, client_id, recipient_ref, *, workspace_id, location_id, reason=None):
        """Record that this recipient opted out; nothing goes to them again from this client."""
        _named(client_id)
        problems = (_id_problems(recipient_ref, "recipient_ref") + _id_problems(workspace_id, "workspace_id")
                    + _id_problems(location_id, "location_id"))
        if reason is not None:
            problems += validate.problems(reason, {"$ref": "#/$defs/line"}, "common.json", "reason")
        if problems:
            raise records.ContractError(OPT_OUT_KIND, problems)
        existing = self.store.get(client_id, OPT_OUT_KIND, recipient_ref)
        if existing is not None:
            return existing
        body = {"recipient_ref": recipient_ref, "reason": reason, "opted_out_at": self._at()}
        record = records.new("stored_record", client_id=client_id, workspace_id=workspace_id, location_id=location_id,
                             run_id=None, kind=OPT_OUT_KIND, record_id=recipient_ref, revision=1, body=body)
        return self.store.put(OPT_OUT_KIND, record)

    # ---- the one door for commands ---------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        at = self._at()
        action = tables.actions().get(command["action"])
        if not action or action["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        report_id = command["inputs"]["report_id"]
        target = command["target"]
        if target.get("kind") != "report" or target.get("id") != report_id:
            return self._refused(command, at, "invalid_input",
                                 "The command's target must name the same report as its inputs.",
                                 recovery="Name the report in the target and in the inputs.")
        try:
            report = self.store.get(command["client_id"], "report", report_id)
            if report is None:
                return self._refused(command, at, "missing_prerequisite",
                                     f"There is no report named {report_id} for this client, so nothing was sent.",
                                     recovery="Compose the report and store it first.")
            existing = self.store.get(command["client_id"], DELIVERY_KIND, report["delivery_key"])
            if existing is not None:
                answer = self._resume(command, at, report, existing)
                if answer is not None:
                    return answer
            return self._send(command, at, report, existing)
        except NotAuthorized as exc:
            return self._refused(command, at, "not_authorized", f"No current owner's yes covers this: {exc}",
                                 retry="after_owner", recovery="Ask the owner to approve sending this report.")
        except NotAvailable as exc:
            return self._refused(command, at, "unavailable", _one_line(exc), retry="after_owner",
                                 recovery="Make the missing thing available, then ask again.")
        except Refusal as exc:
            code = exc.code if exc.code in ("invalid_input", "stale_revision", "conflict", "not_authorized",
                                            "unavailable") else "invalid_input"
            return self._refused(command, at, code, _one_line(exc), retry="after_fresh_diff",
                                 recovery="Look at the present record and ask again.")

    def _refused(self, command, at, code, message, *, retry="never",
                 recovery="Look at the present record and ask again.", **more):
        return records.result_for(command, "refused", _one_line(message), at, failure_code=code, retry=retry,
                                  recovery_action=_one_line(recovery), **more)

    def _done(self, command, at, report, delivery):
        body = delivery["body"]
        return records.result_for(
            command, "done",
            "This is the same delivery, already sent; nothing was sent again. Sent is not proof of receipt or reading.",
            at, details={"report_id": body["report_id"], "provider_status": body["provider_status"],
                         "provider_message_id": body["provider_message_id"]},
            evidence=body["rendered_file"],
            object_refs=[{"kind": "report", "id": body["report_id"], "revision": report["revision"]}])

    def _channel_available(self):
        return bool(getattr(self.channel, "available", True))

    def _resume(self, command, at, report, existing):
        """The Result for a delivery key already stored, or None when only its one retry is left to do."""
        body = existing["body"]
        if (body["report_id"], body["recipient_ref"], body["channel"]) != (
                report["report_id"], report["recipient_ref"], report["channel"]):
            return self._refused(command, at, "conflict",
                                 "This delivery key already belongs to another report, recipient or channel.",
                                 retry="after_fresh_diff",
                                 recovery="Compose the report with the delivery key that belongs to it.")
        state = body["state"]
        if state in ("sent", "delivered"):
            return self._done(command, at, report, existing)
        if state in ("queued", "unknown"):
            return records.result_for(
                command, "unknown",
                "This delivery was begun and no answer came back. Reconcile with the provider before anything is sent again.",
                at, recovery_action="Run reconcile before anything is sent again.")
        if state == "failed" and body["attempts"] >= 2:
            return records.result_for(
                command, "failed",
                "The provider refused this report twice. Delivery is unresolved and the operator has been told.",
                at, failure_code="provider_refused", retry="after_owner",
                recovery_action="Check the approved recipient and channel, then compose a new report to try again.",
                object_refs=[{"kind": "report", "id": report["report_id"], "revision": report["revision"]}])
        return None

    def _send(self, command, at, report, existing):
        client_id = command["client_id"]
        grant = self.authority.check(command, APPROVAL_KIND, {"kind": "report", "id": report["report_id"]})
        if not self._channel_available():
            return self._refused(command, at, "unavailable",
                                 "No proven email channel is connected on this machine, so nothing was sent; delivery stays switched off.",
                                 retry="never", recovery="Connect an approved channel before sending again.")
        profile = self.store.get(client_id, PROFILE_KIND, PROFILE_ID)
        if profile is None:
            return self._refused(command, at, "missing_prerequisite",
                                 "No approved recipient and channel is saved for this client, so nothing was sent.",
                                 retry="after_owner", recovery="Save the approved recipient and channel first.")
        approved = profile["body"]
        if approved["recipient_ref"] != report["recipient_ref"]:
            return self._refused(command, at, "stale_revision",
                                 f"The approved recipient is now {approved['recipient_ref']}; this report names {report['recipient_ref']}.",
                                 retry="after_fresh_diff", recovery="Compose a fresh report for the approved recipient.")
        if approved["channel"] != report["channel"]:
            return self._refused(command, at, "stale_revision",
                                 f"The approved channel is {approved['channel']}; this report asks for {report['channel']}.",
                                 retry="after_fresh_diff", recovery="Compose a fresh report for the approved channel.")
        if not approved["delivery_enabled"]:
            return self._refused(command, at, "unavailable",
                                 "Delivery is not enabled for this client yet; the report stays a preview and nothing was sent.",
                                 retry="after_owner", recovery="Ask the owner to enable delivery for the approved recipient and channel.")
        if self.store.get(client_id, OPT_OUT_KIND, report["recipient_ref"]) is not None:
            return self._refused(command, at, "not_authorized",
                                 "This recipient opted out, so nothing was sent to them.",
                                 retry="after_owner",
                                 recovery="Do not send to this recipient. Ask the owner to approve another recipient.")
        correction, refusal = self._correction(client_id, at, command, report)
        if refusal is not None:
            return refusal

        content, run_id = None, None
        for candidate in report["run_ids"]:
            try:
                content = self.host.fetch_file(client_id, candidate, report["text_file"])
            except NotAvailable:
                continue
            run_id = candidate
            break
        if content is None:
            return self._refused(command, at, "missing_prerequisite",
                                 "The rendered report file is not in any run folder of this report, so nothing was sent.",
                                 retry="after_fresh_diff",
                                 recovery="Compose the report again so its rendered file is stored.")
        rendered_sha256 = hashlib.sha256(content).hexdigest()
        safe_key = report["delivery_key"].replace(":", "+")
        rendered_file = self.host.keep_file(client_id, run_id, f"reports/delivery/{safe_key}.html", content)

        delivery_key = report["delivery_key"]
        if existing is not None:
            body = dict(existing["body"])
            provider_request_key = body["provider_request_key"]  # durable: a retry keeps the same key
            attempts = body["attempts"]
            revision = existing["revision"] + 1
        else:
            provider_request_key = f"ufa-report:{client_id}:{delivery_key}"
            attempts = 0
            revision = 1
            body = {"report_id": report["report_id"], "delivery_key": delivery_key,
                    "provider_request_key": provider_request_key,
                    "recipient_ref": report["recipient_ref"], "channel": report["channel"],
                    "corrects_report_id": correction["corrects_report_id"],
                    "predecessor_delivery_key": correction["predecessor_delivery_key"],
                    "predecessor_message_id": correction["predecessor_message_id"],
                    "label": correction["label"],
                    "rendered_file": rendered_file, "rendered_sha256": rendered_sha256,
                    "provider_status": "not_sent", "provider_message_id": None,
                    "last_checked_at": None, "alerted": False, "created_at": at}
        body.update(rendered_file=rendered_file, rendered_sha256=rendered_sha256,
                    report_revision=report["revision"], run_ids=list(report["run_ids"]),
                    period=report["period"],
                    approval_id=grant.get("approval_id") or (command["approval_refs"] or [None])[0],
                    grant_id=grant.get("grant_id"), state="queued", attempts=attempts, updated_at=at)
        # The durable record, with the frozen rendered copy, the permission and the send key, is stored
        # before the channel is called: a crash after the provider accepted it still leaves the key.
        self._put_delivery(client_id, run_id, report, delivery_key, body, revision)

        request = {"request_key": provider_request_key, "report_id": report["report_id"],
                   "report_revision": report["revision"], "delivery_key": delivery_key,
                   "recipient_ref": report["recipient_ref"], "channel": report["channel"],
                   "html": content.decode("utf-8", errors="replace"),
                   "label": correction["label"], "corrects_report_id": correction["corrects_report_id"]}
        while True:
            answer = self._ask_channel(request)
            attempts += 1
            status, message_id = answer["status"], _message_id(answer.get("message_id"))
            if status in ("sent", "delivered"):
                break
            if status == "failed" and attempts < 2:  # a confirmed failure is retried once, same key
                continue
            break
        body["attempts"] = attempts
        next_revision = revision + 1
        if status in ("sent", "delivered"):
            body.update(state=status, provider_status=status, provider_message_id=message_id, updated_at=at)
            self._put_delivery(client_id, run_id, report, delivery_key, body, next_revision)
            updated_report = self._report_status(client_id, report["report_id"], status)
            message = ("The report was sent to the approved recipient. Sent is not proof of receipt or reading."
                       if status == "sent" else
                       "The provider confirmed delivery of the report. A read receipt is never recorded.")
            return records.result_for(
                command, "done", message, at,
                details={"report_id": report["report_id"], "provider_status": status,
                         "provider_message_id": message_id},
                evidence=rendered_file,
                object_refs=[{"kind": "report", "id": report["report_id"],
                              "revision": updated_report["revision"] if updated_report else report["revision"]}],
                prior_version=report["revision"],
                observed_version=updated_report["revision"] if updated_report else None)
        if status == "failed":
            alerted = body.get("alerted", False) or self._alert(client_id, body, "the provider refused it twice")
            body.update(state="failed", provider_status="failed", provider_message_id=message_id,
                        alerted=alerted, updated_at=at)
            self._put_delivery(client_id, run_id, report, delivery_key, body, next_revision)
            updated_report = self._report_status(client_id, report["report_id"], "failed")
            return records.result_for(
                command, "failed",
                "The provider refused the report twice. Delivery is unresolved and the operator has been told.",
                at, failure_code="provider_refused", retry="after_owner",
                recovery_action="Check the approved recipient and channel, then compose a new report to try again.",
                object_refs=[{"kind": "report", "id": report["report_id"],
                              "revision": updated_report["revision"] if updated_report else report["revision"]}],
                prior_version=report["revision"],
                observed_version=updated_report["revision"] if updated_report else None)
        # No answer, or an answer this engine cannot trust: unknown, never done, never resent blindly.
        body.update(state="unknown", provider_status="unknown", provider_message_id=message_id, updated_at=at)
        self._put_delivery(client_id, run_id, report, delivery_key, body, next_revision)
        updated_report = self._report_status(client_id, report["report_id"], "unknown")
        return records.result_for(
            command, "unknown",
            "The send got no answer. Read the provider (reconcile) before anything is sent again.",
            at,
            object_refs=[{"kind": "report", "id": report["report_id"],
                          "revision": updated_report["revision"] if updated_report else report["revision"]}],
            prior_version=report["revision"],
            observed_version=updated_report["revision"] if updated_report else None)

    def _correction(self, client_id, at, command, report):
        """(how this delivery links to its predecessor, or a refusal Result)."""
        corrects_id = report["corrects_report_id"]
        if corrects_id is None:
            return ({"corrects_report_id": None, "predecessor_delivery_key": None,
                     "predecessor_message_id": None, "label": "report"}, None)
        predecessor = self.store.get(client_id, "report", corrects_id)
        if predecessor is None:
            return None, self._refused(
                command, at, "missing_prerequisite",
                f"A correction must link to a stored report of the same client; there is none named {corrects_id}.",
                recovery="Compose the correction against a stored report of the same client.")
        pred_delivery = self.store.get(client_id, DELIVERY_KIND, predecessor["delivery_key"])
        return ({"corrects_report_id": corrects_id, "predecessor_delivery_key": predecessor["delivery_key"],
                 "predecessor_message_id": pred_delivery["body"]["provider_message_id"] if pred_delivery else None,
                 "label": "correction"}, None)

    def _put_delivery(self, client_id, run_id, report, delivery_key, body, revision):
        record = records.new("stored_record", client_id=client_id, workspace_id=report["workspace_id"],
                             location_id=report["location_id"], run_id=run_id, kind=DELIVERY_KIND,
                             record_id=delivery_key, revision=revision, body=body)
        return self.store.put(DELIVERY_KIND, record)

    def _next_revision(self, record, body):
        return self.store.put(record["kind"], dict(record, revision=record["revision"] + 1, body=body))

    def _report_status(self, client_id, report_id, status):
        """Record the provider status on the Report as its next revision; the earlier revisions stay."""
        current = self.store.get(client_id, "report", report_id)
        if current is None or current["provider_status"] == status:
            return current
        return self.store.put("report", dict(current, revision=current["revision"] + 1, provider_status=status))

    def _ask_channel(self, request):
        """One send call. Anything a provider throws or answers unexpectedly may have been sent: unknown."""
        try:
            answer = self.channel.send(dict(request))
        except Exception:
            return {"status": "unknown", "message_id": None}
        if not isinstance(answer, dict) or answer.get("status") not in self.SEND_ANSWERS:
            return {"status": "unknown", "message_id": None}
        return answer

    def _ask_status(self, body):
        try:
            answer = self.channel.status(body["provider_request_key"], body["provider_message_id"])
        except Exception:
            return {"status": "unknown", "message_id": None}
        if not isinstance(answer, dict) or answer.get("status") not in self.STATUS_ANSWERS:
            return {"status": "unknown", "message_id": None}
        return answer

    def _alert(self, client_id, body, why):
        """Raise an unresolved delivery to the operator once through the host's owner channel."""
        text = _one_line(
            f"Report delivery is unresolved: report {body['report_id']} to {body['recipient_ref']} by "
            f"{body['channel']} ({body['delivery_key']}) {why}. Check the delivery before anything is sent again.")
        key = "report-unresolved:" + hashlib.sha256(f"{client_id}:{body['delivery_key']}".encode("utf-8")).hexdigest()[:32]
        try:
            answer = self.host.message_owner(client_id, text, message_key=key)
        except Exception:
            return False
        return isinstance(answer, dict) and answer.get("state") == "sent"

    # ---- provider statuses: reconcile and receipts -------------------------------------------------------
    def reconcile(self, client_id, *, run_id=None):
        """Ask the provider about every delivery of this client that is not settled.

        A send that got no answer (queued or unknown) is resolved from the provider by its durable request
        key: delivered, sent, or confirmed failed. A confirmed failure with its one retry used up, and a
        delivery the provider still gives no answer for, are raised to the operator once. Returns the
        client's delivery records as they now stand.
        """
        _named(client_id)
        at = self._at()
        found = self.store.find(client_id, DELIVERY_KIND, run_id=run_id)
        for record in found:
            body = dict(record["body"])
            if body["state"] not in ("queued", "unknown", "sent") or not self._channel_available():
                continue
            answer = self._ask_status(body)
            status = answer["status"]
            if status == "delivered":
                body.update(state="delivered", provider_status="delivered",
                            attempts=max(body["attempts"], 1), last_checked_at=at, updated_at=at,
                            provider_message_id=_message_id(answer.get("message_id")) or body["provider_message_id"])
                self._next_revision(record, body)
                self._report_status(client_id, body["report_id"], "delivered")
            elif status == "sent":
                body.update(state="sent", provider_status="sent",
                            attempts=max(body["attempts"], 1), last_checked_at=at, updated_at=at,
                            provider_message_id=_message_id(answer.get("message_id")) or body["provider_message_id"])
                self._next_revision(record, body)
                if record["body"]["provider_status"] != "sent":
                    self._report_status(client_id, body["report_id"], "sent")
            elif status in ("failed", "not_received"):
                provider_status = "failed" if status == "failed" else "not_sent"
                attempts = max(body["attempts"], 1) if status == "failed" else body["attempts"]
                alerted = body.get("alerted", False)
                if status == "failed" and attempts >= 2 and not alerted:
                    alerted = self._alert(client_id, body, "the provider says the send failed and the one retry is used up")
                body.update(state="failed", provider_status=provider_status, attempts=attempts,
                            last_checked_at=at, updated_at=at, alerted=alerted)
                self._next_revision(record, body)
                self._report_status(client_id, body["report_id"], provider_status)
            elif status == "unknown":
                alerted = body.get("alerted", False) or self._alert(client_id, body, "the provider still gives no answer")
                if body["state"] == "queued":
                    body.update(state="unknown", provider_status="unknown")
                    self._report_status(client_id, body["report_id"], "unknown")
                body.update(last_checked_at=at, updated_at=at, alerted=alerted)
                self._next_revision(record, body)
            # unavailable or anything else: the provider said nothing; the delivery stays as it is.
        return self.store.find(client_id, DELIVERY_KIND, run_id=run_id)

    def record_receipt(self, client_id, provider_message_id, status, *, at=None):
        """Apply one provider receipt to the delivery it came from, within this client only.

        `delivered` and `failed` are provider facts; `read` and `opened` are refused and never stored:
        sent is not proof of receipt or reading.
        """
        _named(client_id)
        at_text = records.time_text(at) if at is not None else self._at()
        if status in ("read", "opened", "read_receipt", "opened_at"):
            raise Refusal("A read is never recorded: sent is not proof of receipt or reading.")
        if status not in self.RECEIPT_STATUSES:
            raise Refusal(f"{status!r} is not a provider receipt status this engine records.")
        if not isinstance(provider_message_id, str) or not provider_message_id:
            raise Refusal("a receipt names no provider message id")
        matches = [r for r in self.store.find(client_id, DELIVERY_KIND)
                   if r["body"].get("provider_message_id") == provider_message_id]
        if not matches:
            raise Refusal("no delivery of this client has that provider message id")
        record = matches[-1]
        body = dict(record["body"])
        if status == "delivered":
            if body["state"] == "delivered":
                return record
            body.update(state="delivered", provider_status="delivered", attempts=max(body["attempts"], 1),
                        last_checked_at=at_text, updated_at=at_text)
            updated = self._next_revision(record, body)
            self._report_status(client_id, body["report_id"], "delivered")
            return updated
        if body["state"] == "delivered":
            raise Refusal("this delivery was already confirmed delivered; a later failure does not undo it.")
        attempts = max(body["attempts"], 1)
        alerted = body.get("alerted", False)
        if attempts >= 2 and not alerted:
            alerted = self._alert(client_id, body, "the provider reported the delivery failed")
        body.update(state="failed", provider_status="failed", attempts=attempts,
                    last_checked_at=at_text, updated_at=at_text, alerted=alerted)
        updated = self._next_revision(record, body)
        self._report_status(client_id, body["report_id"], "failed")
        return updated
