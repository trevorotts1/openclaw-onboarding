"""Read-only HighLevel SMS and authenticated private policy/history reads."""
from __future__ import annotations

import json
import os
import secrets
import time
from urllib.request import Request, ProxyHandler, build_opener

from connection import RefuseRedirect
from crm import owner_policy
from crm.highlevel import HighLevel, native_id
from crm.journal import InstallationBlocked, digest
from crm.inbound import APP_KIND, _timestamp, labeled_recipient, sms_kind
from crm.registered_lines import registered_number
from crm.plan import https
from provider_feed import MAX_PAYLOAD, allowed_contact, parse, pilot_contacts, require, scope_of, signed, take_snapshot, verified


def request_read(scope, operation, params):
    """Send only scoped lookup keys to the installed source. Never send GHL/CC credentials."""
    require(scope_of(scope) == scope)
    if operation == "page":
        if scope["pilot"]:
            params = {**params, "contactIds": pilot_contacts()}
    else:
        require(operation in ("policy", "snapshot") and allowed_contact(params))
    if operation in ("policy", "snapshot") and not os.environ.get("AD_TO_TEXT_READBACK_URL"):
        return take_snapshot(scope, operation, params)
    url = os.environ["AD_TO_TEXT_READBACK_URL"]
    origin = https(url)
    require(not origin.query and origin.path and "@" not in origin.netloc)
    payload = {**scope, "operation": operation, "lookup": params,
               "sentAt": int(time.time()), "nonce": secrets.token_hex(24)}
    request = Request(url, data=json.dumps(signed(payload)).encode(),
                      headers={"Content-Type": "application/json", "Accept": "application/json",
                               "User-Agent": "AdToText-Service/1.0"})
    with build_opener(ProxyHandler({}), RefuseRedirect()).open(request, timeout=12) as response:
        require(response.status == 200)
        raw = response.read(2 * MAX_PAYLOAD + 1)
    require(len(raw) <= 2 * MAX_PAYLOAD)
    answer = verified(parse(raw))
    require(scope_of(answer) == scope and answer["kind"] == operation
            and answer["requestNonce"] == payload["nonce"])
    return answer


def read_page(scope, cursor, overlap_seconds):
    return request_read(scope, "page", {"previous": cursor, "overlapSeconds": overlap_seconds,
                                      "throughMs": int(time.time() * 1000) - 180000, "limit": 250})


def evidence(label, raw, **projection):
    return {"evidenceRef": "ghl:" + label + ":" + digest(raw),
            "observedAtMs": int(time.time() * 1000), **projection}


def message_read(api, identity, method):
    # Only approved reads. Require one exact stable provider ID even if two
    # different people received identical text on the same line.
    require(allowed_contact(identity))
    mid = native_id(identity["messageId"])
    thread = native_id(identity["conversationId"])
    if method == "message":
        result = api.request("GET", "/conversations/messages/" + mid)
        record = result.get("message", result)
    elif method == "conversation":
        page = api.request("GET", "/conversations/" + thread + "/messages")
        rows = page["messages"]
        if isinstance(rows, dict):
            rows = rows["messages"]
        matches = [row for row in rows if row.get("id") == mid]
        require(len(matches) == 1)
        record = matches[0]
    else:
        raise ValueError("No approved message read")
    require(record["id"] == mid and record["conversationId"] == thread
            and record["contactId"] == identity["contactId"]
            and record["locationId"] == identity["locationId"] and record["to"] == identity["to"])
    require(sms_kind(record, webhook=False) is not None)
    # Preserve source evidence while keeping provider extras out of the local envelope.
    fields = ("id", "locationId", "contactId", "conversationId", "messageType", "direction",
              "from", "to", "dateAdded", "body", "status", "conversationProviderId",
              "messageTypeId", "messageTypeString", "type")
    return evidence("message", record, record={k: record[k] for k in fields if k in record})


def conversation_read(api, identity):
    """Independent exact conversation read for the item-7 signed inbound join.

    The CC signed-inbound contract requires an ExactObservation<CrmConversationRecord>
    whose record id/locationId/contactId bind the signed original and whose
    evidenceRef is distinct from the message evidence.  Never derive it from the
    message or permission record: this is a separate GET /conversations/{id}.
    """
    require(allowed_contact(identity))
    thread = native_id(identity["conversationId"])
    answer = api.request("GET", "/conversations/" + thread)
    wrapper = answer.get("conversation") if isinstance(answer, dict) else None
    record = wrapper if isinstance(wrapper, dict) else answer
    require(isinstance(record, dict) and record.get("id") == thread
            and record.get("locationId") == identity["locationId"]
            and record.get("contactId") == identity["contactId"]
            and record.get("deleted") is not True)
    return evidence("conversation", record,
                    record={k: record[k] for k in ("id", "locationId", "contactId") if k in record})


def _checked_conversation(identity, observation):
    require(isinstance(observation, dict)
            and isinstance(observation.get("evidenceRef"), str)
            and bool(observation["evidenceRef"].strip())
            and type(observation.get("observedAtMs")) is int
            and isinstance(observation.get("record"), dict))
    record = observation["record"]
    require(record.get("id") == identity["conversationId"]
            and record.get("locationId") == identity["locationId"]
            and record.get("contactId") == identity["contactId"]
            and record.get("deleted") is not True)
    return observation


def contact_record(api, location, contact_id):
    raw = api.request("GET", "/contacts/" + contact_id)["contact"]
    require(raw["id"] == contact_id and raw["locationId"] == location)
    return raw


def contact_suppression(raw, permission):
    """The contact's DND can only add suppression to the policy source's answer."""
    permission = dict(permission)
    require(type(raw["dnd"]) is bool and type(permission["globalDnd"]) is bool)
    permission["globalDnd"] = raw["dnd"] or permission["globalDnd"]
    settings = raw.get("dndSettings", {})
    require(isinstance(settings, dict))
    # The published v3 contact read says "sms"; other records say "SMS". Either one blocks.
    for key in ("sms", "SMS"):
        if key in settings:
            require(isinstance(settings[key], dict) and type(permission["smsDnd"]) is bool)
            status = settings[key].get("status")
            require(status in ("active", "permanent", "inactive"))
            permission["smsDnd"] = status != "inactive" or permission["smsDnd"]
    return permission


def app_text(api, identity):
    """Both reads of a text the CRM records under a name; None for a text to a number."""
    answer = api.request("GET", "/conversations/messages/" + native_id(identity["messageId"]))
    name = answer.get("message", answer)["to"]
    if not labeled_recipient(name):
        return None
    require(pilot_contacts() == [identity["contactId"]])
    named = {**identity, "to": name}
    message, second = message_read(api, named, "message"), message_read(api, named, "conversation")
    record, listed = message["record"], second["record"]
    require(record["direction"] == "inbound" and sms_kind(record, webhook=False) == 20
            and sms_kind(listed, webhook=False) == 20
            and all(record.get(k) == listed.get(k) for k in ("direction", "from", "body", "conversationProviderId"))
            and abs(_timestamp(record["dateAdded"]) - _timestamp(listed["dateAdded"])) <= 1000)
    return message, second


def snapshot(identity, route, *, include_first_name=False):
    scope = scope_of({**route, "provider": "ghl"})
    require(allowed_contact(identity) and identity["locationId"] == scope["locationId"] and identity["to"] == route["number"])
    registration = registered_number(scope["locationId"], identity["to"], pilot=route["pilot"])
    request = {**identity, "revision": route["revision"]}
    mode = route["messageRead"]
    # A configured private source wins. Without one, the owner's statement may apply.
    statement = (None if os.environ.get("AD_TO_TEXT_READBACK_URL")
                 else owner_policy.load(scope["locationId"], route, native_id(identity["contactId"])))
    app = app_text(HighLevel(scope["locationId"]), identity) if mode == "managed" and statement else None
    if mode == "managed" and app is None:
        # Official MCP or a client-owned authorized readback service may
        # supply the full set if the v3 response omits a required field.
        answer = request_read(scope, "snapshot", request)
        require(answer["lookup"] == request)
        readback = answer["readback"]
        require(isinstance(readback, dict))
        if "conversation" in readback:
            _checked_conversation(identity, readback["conversation"])
        elif os.environ.get("GOHIGHLEVEL_API_KEY") or os.environ.get("CAF_API_KEY"):
            # A v3 exact read is allowed only when it really binds the same
            # conversation; otherwise no claim. Never fabricate the observation.
            readback = {**readback,
                        "conversation": conversation_read(HighLevel(scope["locationId"]), identity)}
        else:
            raise InstallationBlocked(
                "Managed snapshot lacks an exact conversation observation; no claim")
        if os.environ.get("GOHIGHLEVEL_API_KEY") or os.environ.get("CAF_API_KEY"):
            # An opaque recipient label forces this mode. It must not lose the
            # contact's own do-not-disturb, which the other modes read.
            raw = contact_record(HighLevel(scope["locationId"]), scope["locationId"],
                                 native_id(identity["contactId"]))
            readback = {**readback, "permission": contact_suppression(raw, readback["permission"])}
        return readback

    contact_id = native_id(identity["contactId"])
    api = HighLevel(scope["locationId"])
    if app is None:
        message = message_read(api, identity, mode)
    else:
        message, second = app
        require(registration is not None)  # the owner's signed line is the campaign line
    number = registration or api.active_number(route["number"], pilot=route["pilot"])
    require(number["phoneNumber"] == route["number"])
    line_source = number
    if app is not None:
        line_source = {"registration": number["registrationDigest"], "sms": message["evidenceRef"]}
    elif registration is not None:
        # Owner designation binds the number. This independently fetched SMS
        # confirms actual delivery to it. Webhook and record must still match.
        record = message["record"]
        require(number["locationId"] == scope["locationId"] and record["to"] == number["phoneNumber"]
                and record["direction"] == "inbound" and sms_kind(record, webhook=False) is not None)
        line_source = {"registration": number["registrationDigest"], "sms": message["evidenceRef"]}
    else:
        require(number["capabilities"]["sms"] is True)
    line = evidence("line", line_source, locationId=scope["locationId"], phoneNumber=number["phoneNumber"],
                    active=True, smsCapable=True)
    raw = contact_record(api, scope["locationId"], contact_id)
    if app is not None:
        require(message["record"]["from"] == raw["phone"])  # the signed copy may name no sender
    contact = evidence("contact", raw, locationId=raw["locationId"], contactId=raw["id"],
                       verifiedSender=raw["phone"])
    # Only a mapped Skill 38 reply needs the optional contact name. Keep it
    # out of the normal signed event projection and the stored event queue.
    if include_first_name and isinstance(raw.get("firstName"), str):
        contact["firstName"] = raw["firstName"]
    # With neither a private source nor a statement, a pushed policy is still required.
    if statement:
        dnd = contact_suppression(raw, {"globalDnd": False, "smsDnd": False})
        answer = {"lookup": request,
                  "readback": owner_policy.read(api, statement, identity, raw, message["record"], dnd)}
    else:
        answer = request_read(scope, "policy", request)
    require(answer["lookup"] == request)
    # Consent, location suppression and live human/bot ownership need more than
    # this contact read: the private source, or full reads plus the owner's word.
    permission = contact_suppression(raw, answer["readback"]["permission"])
    conversation = conversation_read(api, identity)
    result = {"message": message, "line": line, "contact": contact, "permission": permission,
              "ownership": answer["readback"]["ownership"], "conversation": conversation}
    if app is not None:
        listed = second["record"]
        result["delivery"] = {
            **evidence("delivery", listed, kind=APP_KIND, channel="SMS", direction="inbound",
                       recipientLabel=listed["to"], messageId=listed["id"],
                       **{k: listed[k] for k in ("locationId", "contactId", "conversationId", "from",
                                                 "conversationProviderId", "dateAdded")}),
            "observedAtMs": second["observedAtMs"]}
    return result
