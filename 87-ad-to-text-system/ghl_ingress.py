"""Original HighLevel proof and route resolution. The public edge cannot supply a decision."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from crm.inbound import E164, STOP, inbound_sms_event, sms_kind, _fresh, _timestamp
from crm.journal import InstallationBlocked
from provider_feed import allowed_contact, installation, parse, private_file, receive, reference, require, scope_of, scopes, signed
from source_reader import snapshot

IDENTITY = ("locationId", "messageId", "conversationId", "contactId", "to")
DEPLOYMENT = ("campaignId", "revision", "number", "prefix", "locationId", "pilot")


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


def live_routes():
    config = private_file(os.environ["AD_TO_TEXT_GHL_ROUTES"])
    require(config["scope"] == installation() and os.environ["AD_TO_TEXT_PROVIDER"] == "ghl")
    approved = scopes()
    campaigns, prefixes, routes = set(), set(), []
    for route in config["campaigns"]:
        if route["enabled"] is not True or route["expiresAt"] <= time.time():
            continue
        campaign = reference(route["campaignId"])
        prefix = route["prefix"].removesuffix("-")
        require(scope_of({**route, "provider": "ghl"}) in approved
                and route["messageRead"] in ("message", "conversation", "managed")
                and type(route["revision"]) is int and route["revision"] > 0
                and E164.fullmatch(route["number"]) and re.fullmatch("[A-Z0-9]{4}", prefix)
                and campaign not in campaigns and prefix not in prefixes
                and type(route["observedAt"]) is int and 0 <= time.time() - route["observedAt"] < 86400
                and reference(route["evidenceRef"]))
        routes.append({**route, "prefix": prefix})
        campaigns.add(campaign)
        prefixes.add(prefix)
    return routes


def labeled_recipient(value):
    # A phone number in an unexpected format is not a text label.
    return (isinstance(value, str) and value == value.strip() and 0 < len(value) < 256
            and value.isprintable() and any(c.isalpha() for c in value)
            and not any(c.isnumeric() or c == "+" for c in value))


def lookup_event(event, routes):
    """Pick a lookup destination only. It cannot authorize the workflow."""
    if not labeled_recipient(event.get("to")):
        return event
    require(sms_kind(event, webhook=True) in (20, "SMS") and reference(event["conversationProviderId"]))
    numbers = {r["number"] for r in routes if r["locationId"] == event["locationId"]}
    require(len(numbers) == 1 and all(r["messageRead"] == "managed" for r in routes))
    return {**event, "to": next(iter(numbers))}


class MissingDeliveryReadback(InstallationBlocked):
    """The independent per-message destination proof was not supplied."""


def confirm_delivery(original, candidate, observed, route):
    """Preserve both signed originals. Resolve a label only from a message-specific receipt."""
    record = observed["message"]["record"]
    target = candidate["to"]
    parties = (original["to"], record["to"])
    if parties == (target, target):
        return observed
    require(route["messageRead"] == "managed" and target == route["number"]
            and E164.fullmatch(target) and sms_kind(record, webhook=False) == 20
            and sms_kind(original, webhook=True) in (20, "SMS"))
    labels = {v for v in parties if v != target}
    require(len(labels) == 1 and labeled_recipient(next(iter(labels))))
    at = _timestamp(original["dateAdded"])
    if observed.get("delivery") is None:
        raise MissingDeliveryReadback("Independent inbound delivery readback is missing")
    delivery = _fresh(observed.get("delivery"), "SMS delivery", int(time.time()*1000), at)
    require(delivery["kind"] == "inbound-sms-destination" and delivery["to"] == target
            and delivery["recipientLabel"] in labels and delivery["direction"] == "inbound"
            and delivery["evidenceRef"] != observed["line"]["evidenceRef"]
            and abs(_timestamp(delivery["dateAdded"]) - at) <= 1000)
    for key in ("locationId", "messageId", "conversationId", "contactId", "from", "conversationProviderId"):
        require(delivery[key] == reference(original[key]))
    return {**observed, "message": {**observed["message"], "record": {**record, "to": target}}}


def identity_of(event):
    return {key: reference(event[key]) for key in IDENTITY}


def select_route(event, campaign_id):
    entries = [item for item in live_routes() if item["locationId"] == event["locationId"]
               and item["campaignId"] == campaign_id and item["number"] == event["to"]]
    require(len(entries) == 1)
    return entries[0]


def classify(event, routes):
    """Route prefix-free turns to observation only. Shared lines never choose a writer."""
    body = event.get("body", "")
    require(isinstance(body, str))
    lines = [r for r in routes if r["number"] == event["to"]]
    if not lines:
        return "unrouted", None
    if STOP.match(body) or event.get("status") == "opt_out":
        return "observe", lines[0]
    matched = [r for r in lines if r["prefix"] + "-" in body.upper()]
    if not matched:
        return "observe", lines[0]
    if len(matched) > 1:
        return "ambiguous", None
    return "waiting", matched[0]


def process(raw, signature, kid, campaign_id, read_snapshot=None, *, expected=None, observe=False):
    event, evidence = verified_event(raw, signature, kid)
    if not inbound_sms_event(event):
        return {"decision": "ignore"}
    require(allowed_contact(event))
    original = event
    event = lookup_event(original, live_routes())
    route = select_route(event, campaign_id)
    identity = identity_of(event)
    if expected is not None:
        require(identity == {k: expected[k] for k in IDENTITY}
                and expected["pilot"] is route["pilot"] and type(expected["revision"]) is int
                and expected["revision"] == route["revision"])
    if not observe:
        require(route["prefix"] + "-" in event.get("body", "").upper())
    observed = read_snapshot(identity) if read_snapshot else snapshot(identity, route)
    observed = confirm_delivery(original, event, observed, route)
    readback = {key: observed[key] for key in ("message", "contact", "line", "permission", "ownership")}
    readback.update(schema="ats.ghl.inbound-readback.v1", providerWebhookVerified=True, webhookEvidenceRef=evidence)
    require(lookup_event(original, live_routes()) == event and select_route(event, campaign_id) == route)
    payload = {key: route[key] for key in DEPLOYMENT}
    payload.update(sentAt=int(time.time()), verified=True, provider="ghl", kind="inbound",
                   evidenceRef=evidence, event=event, readback=readback, observationOnly=observe)
    return receive(signed(payload), allow_inbound=True)
