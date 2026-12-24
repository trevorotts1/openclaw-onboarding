"""Call the single campaign eligibility transaction from a trusted inbound relay."""
from __future__ import annotations

import time
from urllib.request import HTTPRedirectHandler

from .journal import InstallationBlocked


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def claim_inbound(job, event):
    """Forward a verified provider event. Return a decision; never reply or assign here."""
    if event.get("locationId") != job.get("locationId"):
        raise InstallationBlocked("Inbound event does not belong to this CRM location")
    for name in ("messageId", "contactId", "conversationId", "to", "channel", "direction", "owner"):
        if not isinstance(event.get(name), str) or not event[name]:
            raise InstallationBlocked("Inbound event lacks trusted provider data")
    for name in ("replyPermitted", "suppressed", "optOut", "pilot"):
        if type(event.get(name)) is not bool:
            raise InstallationBlocked("Inbound event lacks trusted ownership or permission evidence")
    if not isinstance(event.get("body"), str) or (not event["body"] and not event["suppressed"]):
        raise InstallationBlocked("Inbound event lacks a body or verified suppression")
    from connection import post
    request = {**event, "campaignId": job["campaignId"], "revision": job["revision"]}
    result = {"decision": "review", "reason": "registration-pending"}
    deadline = time.monotonic() + 30
    while True:
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            result = post("events/inbound", request, signed=True, timeout=min(12, remaining))
        except Exception:
            raise InstallationBlocked("Eligibility transaction unavailable. Leave the message unassigned.") from None
        if time.monotonic() > deadline:
            raise InstallationBlocked("Eligibility window expired. Reconcile the claim before assignment.")
        if not isinstance(result, dict) or result.get("reason") != "registration-pending":
            break
        if result.get("decision") != "review":
            raise InstallationBlocked("Unexpected inbound registration-pending response")
        retry = result.get("retryAfter", 5)
        delay = min(max(retry, 1), 5) if type(retry) in (int, float) else 5
        if deadline - time.monotonic() <= delay:
            break
        time.sleep(delay)
    if not isinstance(result, dict) or result.get("decision") not in ("claimed", "ignore", "review", "record-only"):
        raise InstallationBlocked("Eligibility transaction returned an unknown decision")
    if result["decision"] == "claimed":
        stem = str(job["prefix"]).removesuffix("-") + "-"
        code = result.get("code")
        if (result.get("campaignId") != job["campaignId"] or result.get("revision") != job["revision"]
                or not isinstance(code, str) or not code.startswith(stem) or event["to"] != job["number"]
                or event["channel"] != "SMS" or event["direction"] != "inbound"
                or event["suppressed"] or event["optOut"] or not event["replyPermitted"]
                or not (event["owner"] == "none" or (event["owner"] == "native_ghl"
                    and event["pilot"] is True and job.get("pilot") is True
                    and result.get("pilotRestart") is True
                    and isinstance(event.get("activeAgentId"), str) and bool(event["activeAgentId"])
                    and result.get("restartAgentId") == event["activeAgentId"]))):
            raise InstallationBlocked("Claim does not match this campaign's receiving line or ownership policy")
    return result
