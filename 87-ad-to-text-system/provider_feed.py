"""Authenticated private event transport and durable, per-location source pages."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing

from connection import post
from isolation import private, scope as service_scope, state
from crm.guard import claim_inbound
from crm.inbound import blocked, held_kind, highlevel_sms, note_claim, screen
from crm.outcome_evidence import FRESH_MS, FUTURE_MS, validate_evidence

SCOPE = ("campaignId", "locationId", "provider", "pilot")
DAY = 86400
MAX_PAYLOAD = 1024 * 1024
os.umask(0o077)


def require(condition):
    if not condition:
        raise ValueError("Source evidence missing or conflicting")


def unique(fields):
    result = {}
    for key, value in fields:
        require(key not in result)
        result[key] = value
    return result


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: require(False))


def private_file(path):
    path = private(path)
    require(path.stat().st_size <= MAX_PAYLOAD)
    return parse(path.read_bytes())


def reference(value):
    require(isinstance(value, str) and 0 < len(value) < 256 and value == value.strip()
            and all(ord(c) >= 32 for c in value))
    return value


def pilot_contacts():
    mode = os.environ["AD_TO_TEXT_PILOT_ONLY"]
    contacts = parse(os.environ["AD_TO_TEXT_PILOT_CONTACT_IDS"])
    require(mode in ("0", "1") and isinstance(contacts, list)
            and all(isinstance(c, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,160}", c) for c in contacts)
            and len(set(contacts)) == len(contacts) and bool(contacts) == (mode == "1"))
    return contacts


def allowed_contact(record):
    approved = pilot_contacts()
    return not approved or record.get("contactId") in approved


def scope_of(data):
    scope = {key: data[key] for key in SCOPE}
    require(reference(scope["locationId"]) == os.environ["AD_TO_TEXT_LOCATION_ID"]
            and scope["pilot"] is bool(pilot_contacts()) and re.fullmatch("[a-z][a-z0-9_-]{0,31}", scope["provider"]))
    reference(scope["campaignId"])
    return scope


def scopes():
    pilot_contacts()
    configured = private_file(os.environ["AD_TO_TEXT_SYNC_SCOPES"])
    require(isinstance(configured, list))
    approved = []
    for scope in configured:
        require(set(scope) == set(SCOPE) and scope_of(scope) not in approved)
        approved.append(scope)
    return approved


def source_key():
    key = os.environ["AD_TO_TEXT_SOURCE_SECRET"].encode()
    require(len(key) >= 32 and all(key != os.environ.get(name, "").encode() for name in (
        "AD_TO_TEXT_EVENT_SECRET", "AD_TO_TEXT_HISTORY_SECRET", "AD_TO_TEXT_GUARD_SECRET")))
    return key


def installation():
    return service_scope(os.environ)


def signed(payload):
    payload = {**payload, "serviceScope": installation()}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return {"payload": raw, "signature": hmac.new(source_key(), raw.encode(), hashlib.sha256).hexdigest()}


def verified(envelope):
    require(set(envelope) == {"payload", "signature"} and isinstance(envelope["payload"], str)
            and isinstance(envelope["signature"], str))
    raw = envelope["payload"].encode()
    require(0 < len(raw) <= MAX_PAYLOAD and hmac.compare_digest(
        hmac.new(source_key(), raw, hashlib.sha256).hexdigest(), envelope["signature"]))
    data = parse(raw)
    require(type(data["sentAt"]) is int and abs(int(time.time()) - data["sentAt"]) <= 120
            and data["verified"] is True and data["serviceScope"] == installation()
            and scope_of(data) in scopes())
    reference(data["evidenceRef"])
    return data


def check_outcome_evidence(scope, event, *, live):
    if event["kind"] not in ("qualified", "assisted"):
        return
    if not live:
        # Preserve the page and cursor. Unknown new entries go to CC review.
        return
    try:
        validate_evidence(
            event["evidence"],
            company_id=installation()["companyId"],
            location_id=scope["locationId"],
            campaign_id=scope["campaignId"],
            revision=event.get("revision"),
            conversation_id=event["conversationId"],
            contact_id=event["contactId"],
            event_id=event["eventId"],
            source=scope["provider"],
            kind=event["kind"],
            at_ms=event["atMs"],
        )
    except ValueError:
        raise ValueError("Source outcome evidence is missing or conflicting") from None
    if live:
        now = int(time.time() * 1000)
        require(event["atMs"] >= now - FRESH_MS and event["atMs"] <= now + FUTURE_MS)


def check_event(scope, event, stream, *, live_outcome=False):
    require(isinstance(event, dict) and allowed_contact(event)
            and scope_of(event) == scope and event["stream"] == stream)
    for field in ("contactId", "conversationId"):
        reference(event[field])
    stamp = event["atMs"]
    require(type(stamp) is int and 0 < stamp <= int(time.time() * 1000) + 5000)
    if stream == "inbound":
        reference(event["messageId"])
        require(type(event["revision"]) is int and event["revision"] >= 1
                and event["channel"] == "SMS" and event["direction"] == "inbound"
                and isinstance(event["body"], str) and len(event["body"]) < 16000
                and re.fullmatch(r"\+[1-9][0-9]{7,14}", event["to"])
                and all(type(event[k]) is bool for k in ("suppressed", "optOut", "replyPermitted")))
    else:
        require(stream == "outcome" and event["confirmed"] is True)
        for field in ("kind", "objectId", "eventId"):
            reference(event[field])
        if event["kind"] in ("handoff", "handoff-accepted", "handoff-resolved", "released", "opted-in", "closed"):
            require(scope["provider"] == "ghl")
        if event["kind"] in ("paid", "refunded"):
            require(type(event["amount"]) is int and event["amount"] > 0
                    and re.fullmatch("[A-Z]{3}", event["currency"]))
        if event["kind"] == "refunded":
            reference(event["relatedObjectId"])
        check_outcome_evidence(scope, event, live=live_outcome)


def receive(envelope, *, allow_inbound=False):
    data = verified(envelope)
    scope = scope_of(data)

    def notify_changes():
        # A wake-up hook must never alter an already verified source response.
        try:
            import outcome_changes
            outcome_changes.on_source_record(data)
        except Exception:
            pass

    if data["kind"] in ("policy", "snapshot"):
        result = store_snapshot(scope, data, envelope)
        notify_changes()
        return result
    if data["kind"] == "page":
        result = store_page(scope, data)
        notify_changes()
        return result
    if data["kind"] == "settlement-read":
        require(scope["provider"] == "ghl")
        keys = {"campaignId", "revision", "contactId", "conversationId", "transactionId", "orderId"}
        require(set(data) == keys | set(SCOPE) | {"kind", "sentAt", "serviceScope", "verified", "evidenceRef"})
        from settlement import handle_settlement
        return handle_settlement({k: data[k] for k in keys})
    if data["kind"] == "outcome-read":
        require(scope["provider"] == "ghl")
        from outcome_bridge import handle_request
        return handle_request({"campaignId":scope["campaignId"], "revision":data["revision"],
                               "contactId":data["contactId"], "conversationId":data["conversationId"]})
    if data["kind"] == "outcome":
        event = {**scope, "stream": "outcome", **data["event"]}
        if event["kind"] in ("qualified", "assisted", "paid", "refunded"):
            # Legacy signed assertions are review-only. Never trust or post an
            # asserted qualified/assisted outcome; only the authoritative read
            # and owner-approved plan binding in outcome_bridge may produce it.
            check_event(scope, event, "outcome", live_outcome=False)
            return {"review": True}
        check_event(scope, event, "outcome", live_outcome=True)
        result = post("events/outcomes", event, True)
        require(any(result.get(flag) is True for flag in ("accepted", "duplicate", "review")))
        if result.get("accepted") is True:
            notify_changes()
        return result

    # Only the original webhook verifier may enter the live branch.
    require(allow_inbound and data["kind"] == "inbound" and scope["provider"] == "ghl"
            and os.environ["AD_TO_TEXT_PROVIDER"] == "ghl"
            and type(data["revision"]) is int and data["revision"] >= 1)
    require(allowed_contact(data["event"]))
    job = {**scope, **{k: data[k] for k in ("number", "prefix", "revision")}, "adText": data.get("adText")}
    event = highlevel_sms(job, data["event"], data["readback"])
    if event is None:
        return {"decision": "ignore"}
    event["revision"] = job["revision"]
    if data.get("observationOnly") is True:
        event["observationOnly"] = True
        event["replyPermitted"] = False
    # A held or stopped contact gets no reply on any later text either, until released.
    with closing(database()) as db, db:
        kind = held_kind(event["body"], [job])
        # An observed copy of a stop was recorded when it arrived; recording it again would undo a release.
        if (kind in ("asked", "unsure") and not event["optOut"]
                or kind == "stop" and data.get("observationOnly") is not True):
            screen(db, event["locationId"], event["contactId"], kind, event["body"], [job])
        if blocked(db, event["locationId"], event["contactId"]):
            event["replyPermitted"] = False
    result = claim_inbound(job, event)
    if result["decision"] == "claimed":
        require(result["campaignId"] == job["campaignId"] and result["revision"] == job["revision"]
                and not event.get("observationOnly"))
        with closing(database()) as db, db:
            note_claim(db, event["locationId"], event["contactId"])
    return result


def retention():
    days = int(os.environ["AD_TO_TEXT_SOURCE_RETENTION_DAYS"])
    require(days >= 1)
    return days * DAY


def state_dir():
    return state(os.environ)


def database(*, timeout=5):
    path = state_dir() / "source.sqlite"
    require(not path.is_symlink())
    if path.exists():
        require(path.is_file() and path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o077)
    db = sqlite3.connect(path, timeout=timeout)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA secure_delete=ON")
    db.execute("""CREATE TABLE IF NOT EXISTS pages(
      seq INTEGER PRIMARY KEY,scope TEXT,previous TEXT,next TEXT,body TEXT,received INTEGER,
      UNIQUE(scope,previous),UNIQUE(scope,next))""")
    db.execute("""CREATE TABLE IF NOT EXISTS consumed(
      scope TEXT, cursor TEXT, PRIMARY KEY(scope,cursor))""")
    db.execute("""CREATE TABLE IF NOT EXISTS snapshot(
      lookup TEXT PRIMARY KEY, envelope TEXT NOT NULL, sent INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS qualification_baseline(
      binding TEXT PRIMARY KEY, negative INTEGER NOT NULL, positive INTEGER NOT NULL, seen INTEGER NOT NULL)""")
    return db


def snapshot_key(scope, kind, lookup):
    require(allowed_contact(lookup) and set(lookup) == {"locationId", "contactId", "conversationId", "messageId", "to", "revision"}
            and lookup["locationId"] == scope["locationId"] and scope["provider"] == "ghl"
            and type(lookup["revision"]) is int and lookup["revision"] > 0)
    for field in ("contactId", "conversationId", "messageId", "to"):
        reference(lookup[field])
    return hashlib.sha256(json.dumps([installation(), scope, kind, lookup], sort_keys=True).encode()).hexdigest()


def store_snapshot(scope, data, envelope):
    key = snapshot_key(scope, data["kind"], data["lookup"])
    require(abs(time.time() - data["sentAt"]) <= 15 and "requestNonce" not in data)
    required = {"permission", "ownership"}
    if data["kind"] == "snapshot":
        required |= {"message", "contact", "line"}
    require(required <= set(data["readback"]))
    if scope["pilot"]:
        # Reject mixed evidence before even a short-lived private queue write.
        expected = data["lookup"]["contactId"]
        if "delivery" in data["readback"]:
            delivery = data["readback"]["delivery"]
            require(data["kind"] == "snapshot" and all(delivery[k] == data["lookup"][k]
                    for k in ("contactId", "conversationId", "messageId", "locationId", "to")))
        for name in required - {"line"}:
            item = data["readback"][name]
            if name == "message":
                item = item["record"]
            require(item["contactId"] == expected)
    with closing(database()) as db, db:
        db.execute("""INSERT INTO snapshot VALUES(?,?,?) ON CONFLICT(lookup) DO UPDATE SET
                      envelope=excluded.envelope, sent=excluded.sent WHERE excluded.sent>snapshot.sent""",
                   (key, json.dumps(envelope), data["sentAt"]))
        row = db.execute("SELECT envelope FROM snapshot WHERE lookup=?", (key,)).fetchone()
        require(parse(row[0]) == envelope)
    return {"stored": True}


def take_snapshot(scope, kind, lookup):
    key = snapshot_key(scope, kind, lookup)
    deadline = time.monotonic() + 5
    while True:
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT envelope FROM snapshot WHERE lookup=? AND sent>=?",
                             (key, time.time() - 15)).fetchone()
            if row:
                data = verified(parse(row[0]))
                require(data["kind"] == kind and scope_of(data) == scope and data["lookup"] == lookup)
                db.execute("DELETE FROM snapshot WHERE lookup=?", (key,))
                return data
        if time.monotonic() >= deadline:
            raise ValueError("Current independent policy required")
        time.sleep(0.2)


def scope_id(scope):
    return hashlib.sha256(json.dumps([installation(), scope], sort_keys=True).encode()).hexdigest()


def check_page(scope, data, cursor, overlap_seconds=DAY):
    require(scope_of(data) == scope and data["complete"] is True
            and type(data["overlapSeconds"]) is int and data["overlapSeconds"] >= max(DAY, overlap_seconds)
            and data["previous"] == cursor and reference(data["next"]) != cursor
            and len(data["next"]) <= 240 and type(data.get("hasMore", False)) is bool)
    if cursor is not None:
        reference(cursor)
    reference(data["evidenceRef"])
    require(isinstance(data["events"], list) and len(data["events"]) <= 250)
    for event in data["events"]:
        check_event(scope, event, event["stream"])


def history_event(event):
    # Historical goal assertions are review-only. Keep the checked identity
    # and cursor inputs, never copied field values, bodies or live evidence.
    if event["stream"] == "outcome" and event["kind"] in ("paid", "refunded"):
        # History must not carry a caller-supplied settlement readback.
        return {k: v for k, v in event.items() if k != "settlement"}
    if event["stream"] != "outcome" or event["kind"] not in ("qualified", "assisted"):
        return event
    fields = (*SCOPE, "stream", "kind", "eventId", "objectId", "contactId",
              "conversationId", "confirmed", "atMs")
    clean = {key: event[key] for key in fields}
    for key, minimum in (("revision", 1), ("eventVersion", 0)):
        value = event.get(key)
        if type(value) is int and minimum <= value < 2**53:
            clean[key] = value
    return clean


def store_page(scope, data):
    check_page(scope, data, data["previous"])
    previous = data["previous"] or ""
    key = scope_id(scope)
    page = {**scope, "serviceScope": installation(), **{k: data[k] for k in ("previous", "next", "overlapSeconds", "events", "evidenceRef")},
            "complete": True, "hasMore": data.get("hasMore", False)}
    page["events"] = [history_event(event) for event in page["events"]]
    body = json.dumps(page, sort_keys=True, ensure_ascii=False)
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        saved = db.execute("SELECT body FROM pages WHERE scope=? AND previous=?", (key, previous)).fetchone()
        if saved:
            if saved[0] != body:
                # A duplicate from before minimization may carry extra fields.
                previous_page = parse(saved[0])
                check_page(scope, previous_page, data["previous"])
                previous_page["events"] = [history_event(e) for e in previous_page["events"]]
                require(json.dumps(previous_page, sort_keys=True, ensure_ascii=False) == body)
        else:
            require(not db.execute("SELECT 1 FROM consumed WHERE scope=? AND cursor=?", (key, page["next"])).fetchone())
            # A new successor cannot point into an existing chain.
            require(not db.execute("SELECT 1 FROM pages WHERE scope=? AND previous=?", (key, page["next"])).fetchone())
            db.execute("INSERT INTO pages(scope,previous,next,body,received) VALUES(?,?,?,?,?)",
                       (key, previous, page["next"], body, int(time.time())))
    return {"stored": True}


def read_changes(scope, cursor, overlap_seconds, *, contact_ids=None):
    require(scope_of(scope) == scope)
    if scope["pilot"]:
        require(contact_ids == pilot_contacts())
    key = scope_id(scope)
    seen = set()
    while True:
        require(cursor not in seen and len(seen) < 10000)
        seen.add(cursor)
        with closing(database()) as db:
            row = db.execute("SELECT body,received FROM pages WHERE scope=? AND previous=?", (key, cursor or "")).fetchone()
        if not row:
            if os.environ.get("AD_TO_TEXT_READBACK_URL"):
                from source_reader import read_page
                page = read_page(scope, cursor, overlap_seconds)
                store_page(scope, page)
            else:
                return
        else:
            page = parse(row[0])
            require(page["serviceScope"] == installation())
            page["stale"] = row[1] < time.time() - DAY
        check_page(scope, page, cursor, overlap_seconds)
        # Also minimize older rows and direct readback pages before replay.
        yield {**page, "events": [history_event(event) for event in page["events"]]}
        cursor = page["next"]
        if not page.get("hasMore"):
            with closing(database()) as db:
                if not db.execute("SELECT 1 FROM pages WHERE scope=? AND previous=?", (key, cursor)).fetchone():
                    return


def acknowledge(scope, cursor):
    if cursor is None:
        return
    key = scope_id(scope)
    with closing(database()) as db, db:
        db.execute("INSERT OR IGNORE INTO consumed VALUES(?,?)", (key, cursor))


def purge_pages():
    # The source must be able to reproduce expired pages from the last server
    # cursor. Expiry can never manufacture an acknowledgement.
    with closing(database()) as db, db:
        db.execute("DELETE FROM pages WHERE received<?", (int(time.time()) - retention(),))
        db.execute("DELETE FROM qualification_baseline WHERE seen<?", (int(time.time()) - retention(),))


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(2 * MAX_PAYLOAD + 1)
        require(len(raw) <= 2 * MAX_PAYLOAD)
        print(json.dumps(receive(parse(raw))))
    except Exception as error:
        print(json.dumps({"decision": "review", "reason": type(error).__name__}))
        sys.exit(1)
