"""Original HighLevel proof and route resolution. The public edge cannot supply a decision."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from urllib.error import HTTPError

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from crm.inbound import (E164, MissingDeliveryReadback, confirm_delivery, held_kind,
                         inbound_sms_event, labeled_recipient, sms_kind, stop_event, _fresh, _timestamp)
from crm.journal import InstallationBlocked
from provider_feed import allowed_contact, installation, parse, private_file, receive, reference, require, scope_of, scopes, signed
from source_reader import snapshot

IDENTITY = ("locationId", "messageId", "conversationId", "contactId", "to")
DEPLOYMENT = ("campaignId", "revision", "number", "prefix", "locationId", "pilot")
SIGNED_INBOUND_ACTION = "events/inbound"


def verified_event(raw, signature, kid):
    require(isinstance(raw, bytes) and 0 < len(raw) <= 65536)
    require(isinstance(kid, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", kid))
    keyring = private_file(os.environ["AD_TO_TEXT_GHL_KEYRING"])
    record = keyring["keys"][kid]
    require(record["kid"] == kid and record["algorithm"] == "Ed25519"
            and record["active"] is True and record["expiresAt"] > time.time())
    key = serialization.load_pem_public_key(record["publicKey"].encode("ascii"))
    require(isinstance(key, Ed25519PublicKey))
    key.verify(base64.b64decode(signature, validate=True), raw)
    event = parse(raw.decode("utf-8"))
    require(event["locationId"] == os.environ["AD_TO_TEXT_LOCATION_ID"])
    return event, "ghl:" + kid + ":" + hashlib.sha256(raw).hexdigest()


def _route_file():
    config = private_file(os.environ["AD_TO_TEXT_GHL_ROUTES"])
    require(config["scope"] == installation() and os.environ["AD_TO_TEXT_PROVIDER"] == "ghl")
    return config["campaigns"], scopes()


def _checked(route, approved, campaigns, prefixes):
    """The shape every entry needs, live or not. Claims the entry's campaign and prefix."""
    campaign = reference(route["campaignId"])
    prefix = route["prefix"].removesuffix("-")
    require(scope_of({**route, "provider": "ghl"}) in approved
            and route["messageRead"] in ("message", "conversation", "managed")
            and type(route["revision"]) is int and route["revision"] > 0
            and E164.fullmatch(route["number"]) and re.fullmatch("[A-Z0-9]{4}", prefix)
            and campaign not in campaigns and prefix not in prefixes
            and reference(route["evidenceRef"]))
    campaigns.add(campaign)
    prefixes.add(prefix)
    return {**route, "prefix": prefix}


def live_routes():
    entries, approved = _route_file()
    campaigns, prefixes, routes = set(), set(), []
    for route in entries:
        if route["enabled"] is not True or route["expiresAt"] <= time.time():
            continue
        route = _checked(route, approved, campaigns, prefixes)
        require(type(route["observedAt"]) is int and 0 <= time.time() - route["observedAt"] < 86400)
        if not (isinstance(route.get("adText"), str) and route["adText"].strip()):
            # Without it the ad's own first text is held as an unknown wording.
            raise InstallationBlocked(f"Route for campaign {route['campaignId']} has no approved ad message (adText). "
                                      "Switch it on with route_on.py, which copies it from Command Center.")
        routes.append(route)
    return routes


def stop_routes():
    """Every well-formed entry, on or off, however old: enough to record a STOP, never to claim.

    A bad entry is left out rather than failing the list. Switched-on entries win a duplicate."""
    entries, approved = _route_file()
    campaigns, prefixes, routes = set(), set(), []
    for route in sorted(entries, key=lambda r: not (isinstance(r, dict) and r.get("enabled") is True)):
        try:
            routes.append(_checked(route, approved, campaigns, prefixes))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return routes


def routes_for_stop(event):
    """The live routes when one is on this text's line, so an old entry cannot make a live line ambiguous."""
    try:
        live = live_routes()
        if any(r["number"] == lookup_event(event, live).get("to") for r in live):
            return live
    except (KeyError, ValueError, RuntimeError, TypeError):
        pass
    return stop_routes()


def under_a_name(event):
    """The signed recipient is a name, or a texting app's copy gives none at all."""
    to = event.get("to")
    return labeled_recipient(to) or to in (None, "") and sms_kind(event, webhook=True) == 20


def lookup_event(event, routes):
    """Pick a lookup destination only. It cannot authorize the workflow."""
    if not under_a_name(event):
        return event
    require(sms_kind(event, webhook=True) in (20, "SMS") and reference(event["conversationProviderId"]))
    numbers = {r["number"] for r in routes if r["locationId"] == event["locationId"]}
    require(len(numbers) == 1 and all(r["messageRead"] == "managed" for r in routes))
    # campaign line, not proof of the receiving number
    return {**event, "to": next(iter(numbers))}


def identity_of(event):
    return {key: reference(event[key]) for key in IDENTITY}


def select_route(event, campaign_id, routes):
    entries = [item for item in routes if item["locationId"] == event["locationId"]
               and item["campaignId"] == campaign_id and item["number"] == event["to"]]
    require(len(entries) == 1)
    return entries[0]


def classify(event, routes):
    """An unregistered thread needs a Priority Code. Never infer ownership from a shared line."""
    body = event.get("body", "")
    require(isinstance(body, str))
    lines = [r for r in routes if r["number"] == event["to"]]
    if not lines:
        return "unrouted", None
    if held_kind(body, lines) != "ordinary" or event.get("status") == "opt_out":
        return "observe", lines[0]
    matched = [r for r in lines if r["prefix"] + "-" in body.upper()]
    if not matched:
        from skill38_dispatch import continuation_route
        route = continuation_route(event, lines) if body.strip() else None
        return ("continuation", route) if route else ("observe", lines[0])
    if len(matched) > 1:
        return "ambiguous", None
    return "waiting", matched[0]


def process(raw, signature, kid, campaign_id, read_snapshot=None, *, expected=None, observe=False, continuing=False,
            defer_outcome=False, found=None, stopped=False):
    """found: a list that gets True when the CRM answer shows an opt-out, so the caller keeps retrying it.

    stopped: a stored STOP being handed on. It may use a route that is off or run out, to observe only."""
    require(not defer_outcome or expected is not None)
    require(observe or not stopped)  # nothing but an observation may use a route that is not live
    event, evidence = verified_event(raw, signature, kid)
    if not inbound_sms_event(event):
        return {"decision": "ignore"}
    require(allowed_contact(event))
    original = event
    routes = (lambda: routes_for_stop(original)) if stopped else live_routes
    event = lookup_event(original, routes())
    route = select_route(event, campaign_id, routes())
    identity = identity_of(event)
    if expected is not None:
        require(identity == {k: expected[k] for k in IDENTITY}
                and expected["pilot"] is route["pilot"] and type(expected["revision"]) is int
                and expected["revision"] == route["revision"])
    if continuing:
        require(not observe and classify(event, live_routes()) == ("continuation",route))
    elif not observe:
        require(route["prefix"] + "-" in event.get("body", "").upper())
    # Recording a stop needs no permission to reply. A text under a name has no readback without the owner's
    # statement, so its stop is stored from the signed copy alone and cannot be lost with the statement.
    # A texting app's copy ("Custom") is stored that way even with a private source configured.
    body = event.get("body", "")
    if (observe and (original.get("messageType") == "Custom"
                     or under_a_name(original) and not os.environ.get("AD_TO_TEXT_READBACK_URL"))
            and (held_kind(body, [route]) == "stop" or event.get("status") == "opt_out")):
        from crm.guard import claim_inbound
        return claim_inbound(route, {**identity, "to": event["to"], "body": body, "atMs": _timestamp(event["dateAdded"]),
                                     "channel": "SMS", "direction": "inbound", "pilot": route["pilot"],
                                     "provider": "ghl", "owner": "suppressed", "replyPermitted": False,
                                     "suppressed": True, "optOut": True, "revision": route["revision"],
                                     "observationOnly": True})
    observed = read_snapshot(identity) if read_snapshot else snapshot(identity, route)
    if found is not None and stop_event(original, (observed.get("message") or {}).get("record"),
                                        observed.get("permission"), [route]):
        found.append(True)
    observed = confirm_delivery(original, event, observed, route)
    require(lookup_event(original, routes()) == event
            and select_route(event, campaign_id, routes()) == route)
    if observe:
        # Observation-only never claims. Keep its old path: the new CC signed
        # inbound route has no observationOnly flag (the joined event would
        # otherwise be an ordinary claimable message).
        # A "Custom" copy names no sender; the confirmed record does. A signed one is still compared as given.
        if original.get("messageType") == "Custom":
            event = {**event, "from": event.get("from") or observed["message"]["record"]["from"]}
        readback = {key: observed[key] for key in ("message", "contact", "line", "permission", "ownership")}
        readback.update(schema="ats.ghl.inbound-readback.v1", providerWebhookVerified=True,
                        webhookEvidenceRef=evidence)
        payload = {key: route[key] for key in DEPLOYMENT}
        payload.update({"adText": route["adText"]} if "adText" in route else {})
        payload.update(sentAt=int(time.time()), verified=True, provider="ghl", kind="inbound",
                       evidenceRef=evidence, event=event, readback=readback, observationOnly=True)
        return receive(signed(payload), allow_inbound=True)
    # Normal claim path: post the strict marked envelope to the already-authorized
    # EVENT /api/ad-to-text/events/inbound action (never a signed-inbound URL).
    # The route is NOT sent: CC resolves it from its current ats_routes report.
    from webhook_bridge import (capture_callback, capture_directory, join_handoff,
                                signed_inbound_envelope, signed_inbound_payload)
    capture = capture_callback(capture_directory(), raw, signature, kid)
    handoff = join_handoff(capture, os.environ["AD_TO_TEXT_GHL_KEYRING"],
                           api_key=os.environ.get("GOHIGHLEVEL_API_KEY"))
    # Do NOT send nowMs: CC must use server time so queued/retried delivery cannot freeze freshness.
    owner = observed["ownership"]
    if owner.get("owner")=="none":
        require(owner.get("activeAgentId") is None)
    body = signed_inbound_payload(handoff, observed, original=original)
    result = submit_signed_inbound(signed_inbound_envelope(body))
    if result.get("decision") == "handoff":
        # Only this verified route has seen the original callback, sender and managed line.
        from skill38_dispatch import redeem
        return redeem(result, event, route, continuing=continuing)
    if continuing:
        require(result.get("decision")!="claimed")
    elif (not defer_outcome and result.get("decision") == "claimed"
          and not result.get("duplicate") and result.get("campaignId") == route["campaignId"]
          and type(result.get("revision")) is int and result["revision"] == route["revision"]):
        # Standalone callers own persistence. The receiver commits with its webhook instead.
        import outcome_pending
        import outcome_changes
        request = {
            "campaignId": reference(route["campaignId"]),
            "revision": route["revision"],
            "contactId": reference(event["contactId"]),
            "conversationId": reference(event["conversationId"]),
        }
        if outcome_pending.enqueue(request, restart=result.get("pilotRestart") is True and route["pilot"] is True):
            outcome_changes.wake()
    return result


def _signed_inbound_error_detail(error):
    try:
        body = error.read(65536)
        if isinstance(body, bytes):
            body = body.decode("utf-8", "replace")
        parsed = json.loads(body)
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
            return parsed["error"]
    except Exception:
        pass
    finally:
        try:
            error.close()
        except Exception:
            pass
    return ""


def submit_signed_inbound(envelope, *, timeout=30, sleep=time.sleep, post=None):
    """POST the marked envelope via EVENT action events/inbound, with bounded retry.

    Mirrors crm.guard.claim_inbound's behavior: retry registration-pending
    (each connection.post gets a fresh nonce) and wait briefly for the fresh
    ats_routes report after first key discovery. A 403/other refusal is
    fail-closed. No caller-supplied route is sent.
    """
    if post is None:
        from connection import post
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InstallationBlocked("Signed inbound eligibility window expired. Reconcile the claim before assignment.")
        try:
            result = post(SIGNED_INBOUND_ACTION, envelope, timeout=min(12, remaining))
        except HTTPError as error:
            detail = _signed_inbound_error_detail(error)
            if error.code == 409 and "Waiting for a current private receiver" in detail:
                sleeping = min(1.0, max(0.0, deadline - time.monotonic()))
                if sleeping <= 0:
                    raise InstallationBlocked("Signed inbound route is not current; no claim was made.") from None
                sleep(sleeping)
                continue
            raise InstallationBlocked("Signed inbound request refused: " + (detail or str(error.code))) from None
        except InstallationBlocked:
            raise
        except Exception:
            raise InstallationBlocked("Signed inbound request unavailable. Leave the message unassigned.") from None
        if not isinstance(result, dict):
            raise InstallationBlocked("Signed inbound returned an unknown outcome")
        if result.get("decision") == "review" and result.get("reason") == "registration-pending":
            if time.monotonic() >= deadline:
                break
            retry = result.get("retryAfter", 5)
            delay = min(max(retry, 1), 5) if type(retry) in (int, float) else 5
            if deadline - time.monotonic() <= delay:
                break
            sleep(delay)
            continue
        break
    if not isinstance(result, dict) or result.get("decision") not in ("claimed", "handoff", "ignore", "review", "record-only"):
        raise InstallationBlocked("Signed inbound returned an unknown decision")
    return result
