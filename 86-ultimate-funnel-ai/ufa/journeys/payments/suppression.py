"""F30 follow-up suppression: opt-out first, then F20's suppression answer, then a completed payment.

The order is fixed and tested: a recorded opt-out outranks everything, including a completed payment;
F20's suppression answer (asked through the frozen `suppression` interface) comes next; an unknown
consent stops every send; only when none of those excludes the contact does a completed payment
suppress the follow-up. A completed live payment marks the contact through Skill 44
(`records.write`, `contact_tag`) under the owner's `automation_write` approval, checked again at the
moment of the write. A synthetic or test contact is never written to and never messaged; an opted-out
contact is not touched again.
"""
from __future__ import annotations

from ufa.core.contracts import interfaces, records

from . import common

KIND_FOLLOWUP = "payment_followup"
KIND_OPT_OUT = "payment_opt_out"
AUTOMATION_KIND = "automation_write"


def _opt_out(store, client_id, location_id, contact_id):
    record = store.get(client_id, KIND_OPT_OUT, common.opt_out_record_id(client_id, location_id, contact_id))
    if record is None:
        return None
    return record["body"]


def decide_follow_up(store, suppression, *, client_id, location_id, contact_id, complete):
    """What to do with the follow-up for one contact. Returns excluded/stop_sending/priority/reason.

    `customer_contact_allowed` is False whenever no message may go to the contact at all (opt-out,
    excluded by F20, or unknown consent); it stays True for a completed payment, whose follow-up is
    suppressed while the owner's own result may still be reported.
    """
    common.named(client_id)
    common.require_id(location_id, "location_id")
    common.require_id(contact_id, "contact_id")
    if _opt_out(store, client_id, location_id, contact_id) is not None:
        return {"excluded": True, "stop_sending": True, "priority": "opt_out", "customer_contact_allowed": False,
                "reason": "the contact opted out; opt-out outranks a completed payment and every other signal"}
    answer = None
    if suppression is not None:
        try:
            answer = suppression.check(client_id, contact_id, common.PURPOSE)
        except Exception:  # noqa: BLE001 — a suppression answer that cannot be read is unknown consent
            answer = None
        if answer is not None and (not isinstance(answer, dict) or records.shape_problems("suppression", answer)):
            answer = None
    if answer is None or answer.get("excluded") is None:
        return {"excluded": None, "stop_sending": True, "priority": "unknown_consent", "customer_contact_allowed": False,
                "reason": "consent is unknown, so nothing is sent"}
    if answer["excluded"] is True:
        return {"excluded": True, "stop_sending": True, "priority": "suppression", "customer_contact_allowed": False,
                "reason": answer.get("reason") or "the contact is suppressed for follow-up"}
    if complete:
        return {"excluded": True, "stop_sending": True, "priority": "complete", "customer_contact_allowed": True,
                "reason": "the payment is complete, so the follow-up is suppressed"}
    return {"excluded": False, "stop_sending": False, "priority": "none", "customer_contact_allowed": True,
            "reason": "no suppression signal"}


def grant_for_command(authority, command, run_id):
    """The owner's current yes for this campaign's payment automation, checked at the moment it acts."""
    if authority is None:
        return "no owner's automation_write approval is held for this campaign's payment automation"
    try:
        records.check_shape("grant", authority.check(command, AUTOMATION_KIND, {"kind": "campaign", "id": run_id}))
        return None
    except (interfaces.NotAuthorized, interfaces.Refusal) as exc:
        return str(exc) or "no owner's yes covers this action now"


def apply_follow_up(store, decision, *, client_id, workspace_id, location_id, run_id, contact_id, transaction_ref,
                    authority, skill44, approval_refs, now):
    """Record the suppression decision and, for a completed live payment, tag the contact through Skill 44.

    Returns the follow-up outcome. A decision reached without a completed payment records the state and
    touches nothing else. Synthetic contacts never reach here (the caller keeps them out), and an
    opted-out, excluded or unknown-consent contact is never written to or messaged.
    """
    common.named(client_id)
    common.require_id(contact_id, "contact_id")
    common.guard_customer_message(contact_id)
    at = common.at(now)
    outcome = {"suppressed": bool(decision["excluded"] is True or decision["stop_sending"]),
               "priority": decision["priority"], "excluded": decision["excluded"], "stop_sending": decision["stop_sending"],
               "customer_contact_allowed": decision["customer_contact_allowed"], "reason": decision["reason"],
               "applied": False, "application": None, "tag": None}
    skill_result = None
    if decision["priority"] == "complete":
        outcome["tag"] = common.SUPPRESSION_TAG
        command = common.records_write_command(client_id=client_id, workspace_id=workspace_id, location_id=location_id,
                                               run_id=run_id, contact_id=contact_id, approval_refs=approval_refs)
        refusal = grant_for_command(authority, command, run_id)
        if skill44 is None:
            outcome["application"] = "no_skill44"
        elif refusal is not None:
            outcome["application"] = "not_authorized"
            outcome["reason"] = f"{outcome['reason']}; {refusal}"
        else:
            try:
                result = records.check("result", skill44.handle(command))
                skill_result = {"state": result["state"], "failure_code": result["failure_code"]}
                if result["state"] == "done":
                    outcome["applied"], outcome["application"] = True, "tagged"
                else:
                    outcome["application"] = result["failure_code"] or result["state"]
                    outcome["reason"] = f"{outcome['reason']}; Skill 44 {result['state']}: {result['message']}"
            except Exception as exc:  # noqa: BLE001 — a handler that cannot answer leaves the tag unapplied
                outcome["application"] = "failed"
                outcome["reason"] = f"{outcome['reason']}; Skill 44 did not answer ({type(exc).__name__})"
    else:
        outcome["application"] = {"opt_out": "already_opted_out", "suppression": "already_suppressed",
                                  "unknown_consent": "do_not_send", "none": "not_needed"}.get(
            decision["priority"], decision["priority"])
    body = {"contact_ref": contact_id, "run_id": run_id, "transaction_ref": transaction_ref,
            "suppressed": outcome["suppressed"], "priority": outcome["priority"], "excluded": outcome["excluded"],
            "stop_sending": outcome["stop_sending"], "customer_contact_allowed": outcome["customer_contact_allowed"],
            "applied": outcome["applied"], "application": outcome["application"], "tag": outcome["tag"],
            "reason": outcome["reason"], "decided_at": at, "skill44": skill_result}
    record_id = common.follow_up_record_id(client_id, location_id, run_id, contact_id)
    existing = store.get(client_id, KIND_FOLLOWUP, record_id)
    revision = 1 if existing is None else existing["revision"] + 1
    store.put(KIND_FOLLOWUP, common.stored_record(
        client_id=client_id, workspace_id=workspace_id, location_id=location_id, run_id=run_id,
        kind=KIND_FOLLOWUP, record_id=record_id, revision=revision, body=body))
    return outcome


def follow_up_state(store, client_id, location_id, run_id, contact_id):
    """The stored follow-up suppression record for one contact, or None."""
    common.named(client_id)
    record = store.get(client_id, KIND_FOLLOWUP, common.follow_up_record_id(client_id, location_id, run_id, contact_id))
    return None if record is None else dict(record["body"])


def as_outcome(decision, stored):
    """What a later (refund) change reports: the fresh decision, with whether the tag was applied before."""
    stored = stored or {}
    return {"suppressed": bool(stored.get("suppressed", decision["excluded"] is True or decision["stop_sending"])),
            "priority": decision["priority"], "excluded": decision["excluded"], "stop_sending": decision["stop_sending"],
            "customer_contact_allowed": decision["customer_contact_allowed"], "reason": decision["reason"],
            "applied": bool(stored.get("applied")), "application": stored.get("application") or "not_applied",
            "tag": common.SUPPRESSION_TAG}
