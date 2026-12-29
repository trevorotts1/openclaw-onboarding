"""Client-private Unix HTTP receiver. No public TCP bind or SMS writer."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import json
import os
from contextlib import closing
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import re
import socketserver
import outcome_changes
import stat
import threading
import time

from crm.inbound import (MissingDeliveryReadback, OutsideWindow, _timestamp, blocked, held_kind, inbound_sms_event,
                         note_claim, opted_out, record_hold, record_opt_out, release, resumes, screen, stop_event,
                         release_stop, start_note, stop_overdue, stop_source)
from crm.journal import digest
from ghl_ingress import IDENTITY, classify, identity_of, live_routes, lookup_event, process, routes_for_stop, stop_routes, verified_event
from provider_feed import (MAX_PAYLOAD, allowed_contact, database, pilot_contacts, parse, receive, reference, require, retention,
                           source_key, state_dir)
from isolation import private
from webhook_bridge import BridgeRefused, VerifiedKeyring, bridge_capture, capture_callback, capture_directory, capture_document, MAX_BODY

GUARD = set(IDENTITY) | {"campaignId", "revision", "pilot"}
ROUTE_REPORT_WAKE = threading.Event()
STOP_WAKE = threading.Event()


def sweep_journal(db, now):
    import skill38_dispatch
    keep = retention()
    skill38_dispatch.maintain(db, now, keep)
    db.execute("DELETE FROM snapshot WHERE sent<?", (now - 15,))
    # A hold never ends on its own, so neither does the owner's notice of it.
    db.execute("DELETE FROM inbound_issue WHERE observed<? AND reason!='stop-unclear'", ((now - keep)*1000,))
    db.execute("DELETE FROM webhook WHERE received<? AND state NOT IN ('processing','stop')", (now - keep,))


def expired_capture(directory, name, cutoff):
    """Only the capture writer's exact private format can expire."""
    if not re.fullmatch(r"webhook-[a-f0-9]{24}\.json", name):
        return False
    before = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
            or before.st_mode & 0o077 or before.st_nlink != 1
            or before.st_mtime >= cutoff or not 0 < before.st_size <= MAX_BODY * 2):
        return False
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        if not os.path.samestat(before, os.fstat(fd)):
            return False
        doc = parse(stream.read(MAX_BODY * 2 + 1))
    if (type(doc) is not dict or type(doc.get("rawLength")) is not int
            or type(doc.get("receivedAt")) is not int or not 0 < doc["receivedAt"] < cutoff):
        return False
    body = base64.b64decode(doc["rawBodyB64"], validate=True)
    expected = capture_document(body, doc["signature"], doc["kid"], now=doc["receivedAt"])
    if doc != expected or name != "webhook-" + expected["rawSha256"][:24] + ".json":
        return False
    event = parse(body)
    if (not isinstance(event, dict) or event.get("locationId") != os.environ["AD_TO_TEXT_LOCATION_ID"]
            or not allowed_contact(event)):
        return False
    after = os.stat(name, dir_fd=directory, follow_symlinks=False)
    return os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns


def sweep_captures(now):
    # An override outside the registered business volume has no proven owner.
    root = state_dir()
    folder = root / "webhook-captures"
    if capture_directory() != folder or not folder.exists():
        return
    cutoff = now - retention()
    try:
        private(folder, directory=True)
        directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (ValueError, OSError):
        return
    try:
        with os.scandir(directory) as files:
            for entry in files:
                try:
                    if expired_capture(directory, entry.name, cutoff):
                        os.unlink(entry.name, dir_fd=directory)
                except (ValueError, OSError, KeyError, TypeError, RecursionError):
                    continue  # Preserve malformed, replaced or inaccessible records.
    finally:
        os.close(directory)


def initialize():
    import skill38_dispatch
    now = int(time.time())
    with closing(database()) as db, db:
        skill38_dispatch.initialize(db)
        db.execute("""CREATE TABLE IF NOT EXISTS webhook(
            key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
            received INTEGER NOT NULL, expires INTEGER NOT NULL,
            raw BLOB, kid TEXT, signature TEXT, request TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS webhook_work ON webhook(state,received)")
        db.execute("""CREATE TABLE IF NOT EXISTS inbound_issue(
            campaign TEXT NOT NULL, revision INTEGER NOT NULL, reason TEXT NOT NULL,
            observed INTEGER NOT NULL, PRIMARY KEY(campaign, revision, reason))""")
        # A crash or lost reply cannot establish that no claim was made.
        db.execute("UPDATE webhook SET state='uncertain' WHERE state='processing'")
        sweep_journal(db, now)
    sweep_captures(now)


def event_key(event):
    return digest(["ghl", event["locationId"], reference(event["messageId"])])


def _resume(event):
    """The contact's own START or UNSTOP queues the release of a hold or of their own stop.

    It stays blocked until the CRM switch reads off. That one text is not dispatched.
    """
    body, contact = event.get("body"), event.get("contactId")
    if not (isinstance(contact, str) and isinstance(body, str) and resumes(body)) or event.get("status") == "opt_out":
        return False
    try:
        key, sent = event_key(event), _timestamp(event["dateAdded"])
    except (KeyError, ValueError, TypeError):
        return False
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        # A replayed or late START must not lift a newer hold.
        if (sent < (time.time() - 120) * 1000 or stop_source(db, event["locationId"], contact) == "person"
                or db.execute("SELECT 1 FROM webhook WHERE key=?", (key,)).fetchone()):
            return False
        start = {name: event.get(name) for name in ("messageId", "conversationId", "to")}
        return (blocked(db, event["locationId"], contact)
                and release_stop(db, event["locationId"], contact, sent // 1000, start))


def _entries_on_line(event):
    """Route entries on this text's line, even off or run out, so the owner's notice can name the campaign."""
    try:
        known = stop_routes()  # naming only: every entry on the line, live or off, so a shared line names the off campaign too.
        number = lookup_event(event, known).get("to")
        return [r for r in known if r["number"] == number]
    except Exception:
        return []  # the hold is recorded either way


def _screen(event, routes):
    """Record a stop, or hold the contact and tell the owner, before anything can be dispatched."""
    body, contact = event.get("body"), event.get("contactId")
    lines = [r for r in routes if r["number"] == event.get("to")]
    if not isinstance(contact, str):
        return
    kind = ("stop" if event.get("status") == "opt_out"
            else held_kind(body, lines) if isinstance(body, str) else "ordinary")
    if kind == "ordinary":
        return
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        # Only the contact's own words count as theirs; a bare provider flag never changes a stored source.
        texted = kind != "stop" or isinstance(body, str) and held_kind(body, lines) == "stop"
        # A text on no known line still reaches the owner, under every live campaign.
        screen(db, event["locationId"], contact, kind, body, _entries_on_line(event) or lines or routes,
               "customer" if texted else "flag")
    STOP_WAKE.set()


def enqueue(raw, signature, kid):
    event, _ = verified_event(raw, signature, kid)
    if not inbound_sms_event(event):
        return
    if not allowed_contact(event):
        # The business may receive unrelated real SMS on the same account.
        # Acknowledge generically without storing any part of those deliveries.
        return
    resumed = _resume(event)
    routes = []
    original = event
    recipient_resolved = True
    try:
        try:  # a STOP is stored even when its route is off or run out
            routes = routes_for_stop(original)
            stopped = stop_event(original, routes=routes)
        except (OSError, KeyError, ValueError, RuntimeError, TypeError):
            stopped = False
        if not stopped:
            routes = live_routes()
        try:
            event = lookup_event(original, routes)
        except (KeyError, ValueError, RuntimeError, TypeError):
            # A signed inbound SMS whose opaque recipient label has no unique
            # managed lookup is kept for operator review, never discarded and
            # never treated as a route. Its destination is still unverified.
            recipient_resolved = False
            event = original
    finally:
        # A stop or a hold is recorded even when the route work fails.
        if not resumed:
            _screen(event, routes)
    if recipient_resolved and pilot_contacts() and not any(route["number"] == event.get("to") for route in routes):
        return
    now = int(time.time())
    fingerprint = digest({key: original.get(key) for key in
                          (*IDENTITY, "from", "body", "dateAdded", "conversationProviderId", "status",
                           "messageType", "messageTypeId", "messageTypeString")})
    request = None
    expires = now
    if not recipient_resolved:
        try:
            key = event_key(event)
        except (KeyError, ValueError):
            key = "unresolved-" + hashlib.sha256(raw).hexdigest()
        state = "destination-unresolved"
    else:
        try:
            key = event_key(event)
        except (KeyError, ValueError):
            key = "unresolved-" + hashlib.sha256(raw).hexdigest()
            state = "missing-id"
        else:
            try:
                identity = identity_of(event)
                at = _timestamp(event["dateAdded"])
                expires = at // 1000 + 120
                state, route = classify(event, routes)
                # For 'stop' and 'late' rows, expires is the time of the next attempt.
                if route and (stopped or stop_event(original, routes=[route])):
                    state, expires = "stop", now
                elif route and expires <= now:
                    state, expires = "late", now  # one look in the CRM for an opt-out; never claimed
                elif not now < expires <= now + 125:
                    state, route = "outside-window", None
                if route:
                    request = json.dumps({**identity, "campaignId": route["campaignId"],
                                          "revision": route["revision"], "pilot": route["pilot"]})
            except (ValueError, KeyError, TypeError, RuntimeError):
                state = "malformed"
    if resumed:
        state, request = "record-only", None
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT fingerprint FROM webhook WHERE key=?", (key,)).fetchone()
        if row:
            if row[0] == fingerprint:
                return
            # A pending stop is never dropped, and a stop that reuses an id gets its own row.
            db.execute("UPDATE webhook SET state='conflict' WHERE key=? AND state!='stop'", (key,))
            if state != "stop":
                return
            key = "stop-" + fingerprint
        db.execute("INSERT OR IGNORE INTO webhook VALUES(?,?,?,?,?,?,?,?,?)",
                   (key, fingerprint, state, now, expires, raw, kid, signature, request))


def accept_webhook(raw, signature, kid):
    """Capture before verify, discover the exact key, then use the receiver queue.

    This is the actual /v1/webhook runtime entry.  capture_callback() writes the
    exact callback first (so an unknown kid is not lost); bridge_capture() adds
    the verification key only after the signature verifies and then invokes the
    existing receiver.enqueue().  It never calls a provider or /v1/guard.
    """
    capture = capture_callback(capture_directory(), raw, signature, kid)
    result = bridge_capture(capture, os.environ["AD_TO_TEXT_GHL_KEYRING"],
                            api_key=os.environ.get("GOHIGHLEVEL_API_KEY"), enqueue=enqueue)
    ROUTE_REPORT_WAKE.set()
    return result


def _external():
    from crm.responder import load_installation_binding
    from provider_feed import installation
    root=state_dir()
    if not os.path.lexists(root/"installation-responder.json"):
        return None  # Existing installations without an external enrollment retain their guard.
    owner=load_installation_binding(root,installation()).get("conversationResponder")
    return owner if owner in ("openclaw","crm_sender_pro") else None


def _given(request):
    """The CRM leaves {{message.id}} and {{conversation.id}} empty or unfilled: neither is a condition."""
    blank = {"messageId": (None, "", "{{message.id}}"), "conversationId": (None, "", "{{conversation.id}}")}
    return {k: v for k, v in request.items() if v not in blank.get(k, ())}


def _validate_request(request):
    require(set(request) == GUARD and type(request["revision"]) is int and request["pilot"] is bool(pilot_contacts())
            and allowed_contact(request)
            and request["locationId"] == os.environ["AD_TO_TEXT_LOCATION_ID"])
    identity_of({"messageId": "blank", "conversationId": "blank", **_given(request)})
    reference(request["campaignId"])


def guard_response(request):
    """External workflows only observe. They cannot race or consume a signed inbound."""
    _validate_request(request)
    if _external():
        require(any(r["number"]==request["to"] and r["campaignId"]==request["campaignId"]
                    and r["revision"]==request["revision"] and r["pilot"] is request["pilot"]
                    and r["locationId"]==request["locationId"] for r in live_routes()))
        return {"decision":"record-only"}
    return dispatch(request)


def dispatch(request, *, continuing=False):
    _validate_request(request)
    given = _given(request)
    key = event_key(given) if "messageId" in given else None
    expected_state = "continuation" if continuing else "waiting"
    deadline = time.monotonic() + 5
    while True:
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            columns = "SELECT state,request,expires,raw,kid,signature,key FROM webhook WHERE "
            if key:
                row = db.execute(columns + "key=?", (key,)).fetchone()
            else:  # no message id: the oldest live signed copy for exactly everything else
                rows = db.execute(columns + "state=? AND expires>? ORDER BY received,rowid",
                                  (expected_state, time.time())).fetchall()  # an open cursor keeps the lock
                row = next((r for r in rows if given.items() <= parse(r[1]).items()), None)
            if row:
                if row[0] != expected_state or row[2] <= time.time():
                    return {"decision": "review", "reason": "not-claimable"}
                stored = parse(row[1])
                require(given.items() <= stored.items())
                request, key = stored, row[6]  # from here on, the ids of the signed copy
                if blocked(db, request["locationId"], request["contactId"]):
                    # Held: no provider read, no claim, no handoff.
                    db.execute("""UPDATE webhook SET state='record-only',raw=NULL,kid=NULL,signature=NULL,
                                  request=NULL WHERE key=?""", (key,))
                    return {"decision": "record-only"}
                db.execute("UPDATE webhook SET state='processing' WHERE key=?", (key,))
                break
        if time.monotonic() >= deadline:
            return {"decision": "review", "reason": "missing-provider-proof"}
        time.sleep(0.2)
    found = []
    try:
        result = process(row[3], row[5], row[4], request["campaignId"], expected=request,
                         continuing=continuing, defer_outcome=True, found=found)
        decision = result["decision"]
        require(decision in ("ignore", "review", "record-only", "claimed", "handoff"))
        if decision == "claimed":
            require(not continuing and not _external() and result["campaignId"] == request["campaignId"]
                    and not result.get("duplicate") and type(result["revision"]) is int
                    and result["revision"] == request["revision"]
                    and (result.get("pilotRestart") is not True or request["pilot"] is True))
            response = {key: str(result[key]) if key == "revision" else result[key] for key in ("decision", "campaignId", "revision", "code", "variant")}  # text, like the yes/no step
        elif decision == "handoff":
            require(result["continuing"] is continuing and _external()=="openclaw")
            # Preserve the no-assignment branch of the existing native workflow.
            response = {"decision": "record-only"}
        else:
            response = {"decision": decision}
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if decision in ("claimed", "handoff"):
                note_claim(db, request["locationId"], request["contactId"])
            # An opt-out can arrive while this text is being checked; it wins.
            if decision in ("claimed", "handoff") and (
                    blocked(db, request["locationId"], request["contactId"])
                    # A stop the CRM has not confirmed pauses every handoff to the outside responder.
                    or decision == "handoff" and stop_overdue(db, request["locationId"], time.time())):
                decision, response = "record-only", {"decision": "record-only"}
            if decision == "claimed":
                import outcome_pending
                queued = outcome_pending.enqueue_in_transaction(
                    db, {field: request[field] for field in outcome_pending.REQUEST_KEYS},
                    restart=result.get("pilotRestart") is True)
            elif decision == "handoff":
                from skill38_dispatch import enqueue as queue_turn
                queue_turn(db, key, result)
            if found and decision == "review":  # an opt-out Command Center has not confirmed
                done = db.execute("UPDATE webhook SET state='stop',expires=? WHERE key=? AND state='processing'",
                                  (int(time.time()) + 5, key))
            else:
                done = db.execute("""UPDATE webhook SET state=?,raw=NULL,kid=NULL,signature=NULL,request=NULL
                                     WHERE key=? AND state='processing'""", (decision, key))
            require(done.rowcount == 1)
        if decision == "claimed" and queued:
            outcome_changes.wake()
        return response
    except Exception as error:
        with closing(database()) as db, db:
            db.execute("UPDATE webhook SET state=?,expires=? WHERE key=? AND state='processing'",
                       ("stop" if found else "uncertain", int(time.time()) + 5, key))
            _note_missing_delivery(db, request, error)
        raise


def _note_missing_delivery(db, request, error):
    if isinstance(error, MissingDeliveryReadback):
        db.execute("INSERT OR REPLACE INTO inbound_issue VALUES(?,?,?,?)",
                   (request["campaignId"], request["revision"], "delivery_readback_missing", int(time.time()*1000)))


def hand_on(key, state, request, raw, kid, signature, received):
    """Observation only, so nothing here can claim. The row keeps its state meanwhile: a restart retries it."""
    found = []
    request = parse(request)
    update = "UPDATE webhook SET state=?,raw=NULL,kid=NULL,signature=NULL,request=NULL WHERE key=? AND state=?"
    try:
        # A new revision or campaign on the same line still records a stop.
        stopped = state == "stop"
        routes = routes_for_stop(request) if stopped else live_routes()
        lines = [r for r in routes if r["number"] == request["to"]]
        campaign = min(lines, key=lambda r: r["campaignId"] != request["campaignId"])["campaignId"]
        decision = process(raw, signature, kid, campaign, observe=True, found=found, stopped=stopped)["decision"]
        confirmed = ("ignore", "record-only")
        require(decision in confirmed or decision == "review" and state != "stop" and not found)
    except Exception as error:
        now = int(time.time())
        with closing(database()) as db, db:
            if isinstance(error, OutsideWindow) and state != "stop" and not found:
                db.execute(update, ("missed", key, state))  # ordinary text, no opt-out in the CRM
                return
            retry = "stop" if state == "stop" or found else "late"
            # The wait grows with age: a stop at least every five minutes, a late look every six hours.
            wait = min(max(now - received, 5), 300 if retry == "stop" else 21600)
            db.execute("UPDATE webhook SET state=?,expires=? WHERE key=? AND state=?", (retry, now + wait, key, state))
            _note_missing_delivery(db, request, error)
        raise
    with closing(database()) as db, db:
        db.execute(update, (decision, key, state))


def maintain():
    now = int(time.time())
    with closing(database()) as db, db:
        sweep_journal(db, now)
        # Too late to claim. It is still read once for a CRM opt-out, then marked missed.
        db.execute("UPDATE webhook SET state='late' WHERE state IN ('waiting','observe','continuation') AND expires<=?", (now,))
        # Keep a digest and the result, never the conversation, past the short live window.
        db.execute("""UPDATE webhook SET raw=NULL,signature=NULL,kid=NULL,request=NULL
                      WHERE received<=? AND raw IS NOT NULL AND state NOT IN ('processing','stop','late')""",
                   (now - 180,))
        # Native messages remain available only to the authenticated workflow guard.
        row = db.execute("""SELECT key,state,request,raw,kid,signature,received FROM webhook
                            WHERE state IN ('observe','continuation') OR (state='waiting' AND ?)
                               OR (state IN ('stop','late') AND expires<=?)
                            ORDER BY CASE state WHEN 'stop' THEN 0 WHEN 'late' THEN 2 ELSE 1 END,
                                     received,rowid LIMIT 1""",(bool(_external()), now)).fetchone()
    if row:
        if row[1] in ("waiting", "continuation"):
            dispatch(parse(row[2]), continuing=row[1]=="continuation")
        else:
            hand_on(*row)
    return bool(row)


def observe_loop():
    next_sweep = time.monotonic() + 300
    while True:
        try:
            outcome_changes.wake()  # Coalesce work. Provider reads never run on this loop.
            if maintain():
                continue
            if time.monotonic() >= next_sweep:
                next_sweep = time.monotonic() + 300
                sweep_captures(int(time.time()))
        except Exception:
            # Keep this queue isolated from new intake. The private health
            # endpoint reports ambiguous and unconfirmed records for review.
            time.sleep(2)
        time.sleep(1)


def tell_command_center(location, contact):
    """Command Center keeps its own permanent opt-out; a signed opt-in lifts it. False: it did not."""
    from provider_feed import post
    with closing(database()) as db:
        start = start_note(db, location, contact)
    routes = live_routes()
    require(routes)
    replies = [post("events/outcomes", {
        "locationId": location, "provider": "ghl", "campaignId": r["campaignId"], "pilot": r["pilot"],
        "stream": "outcome", "kind": "opted-in", "confirmed": True,
        "eventId": f'opted-in:{r["campaignId"]}:{start["messageId"]}', "objectId": contact,
        "contactId": contact, "conversationId": start["conversationId"], "atMs": start["atMs"]}, True)
        for r in [r for r in routes if r["number"] == start["to"]] or routes]
    return any(reply.get("accepted") or reply.get("duplicate") for reply in replies)


# Which rows keep each owner issue open.
STOP_ISSUES = (("stop-not-enforced", "state='pending' AND error IS NOT NULL"),
               ("start-not-released", "state='stuck' OR state IN ('release','optin') AND error IS NOT NULL"))


def stop_once(now=None):
    """Carry queued stops and releases to the CRM. A row is done only after a read-back."""
    STOP_WAKE.clear()  # before the rows are read, so a stop that comes later is never missed
    from crm import dnd
    from crm.highlevel import HighLevel
    now = int(time.time()) if now is None else now
    with closing(database()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='stop_enforce'").fetchone():
            return
        rows = db.execute("""SELECT location,contact,state,tries,at FROM stop_enforce
                             WHERE state IN ('pending','release','optin') AND due<=?
                             ORDER BY state!='pending', at DESC""", (now,)).fetchall()
    for location, contact, state, tries, at in rows:
        if STOP_WAKE.is_set():
            break  # a new stop goes first: stop_loop starts again at once
        # Match state and time: a newer stop that arrived meanwhile stays pending.
        same = (location, contact, state, at)
        where = " WHERE location=? AND contact=? AND state=? AND at=?"
        with closing(database()) as db, db:
            # Counted before the call, so tries=0 means the CRM was never asked.
            if not db.execute("UPDATE stop_enforce SET tries=?" + where, (tries + 1, *same)).rowcount:
                continue
        error, refused = None, False
        try:
            if state == "pending":
                dnd.enforce(HighLevel(location), contact)
            elif state == "release":
                # "left-on": somebody else set the switch, or it is permanent. The hold stays.
                refused = dnd.release(HighLevel(location), contact) == "left-on"
            else:
                refused = not tell_command_center(location, contact)
        except Exception as failure:
            error = str(getattr(failure, "status", "") or type(failure).__name__)  # never a response body
        try:
            campaigns = [(r["campaignId"], r["revision"]) for r in live_routes()] if error or refused else []
        except Exception:
            campaigns = []
        with closing(database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if error:
                db.execute("UPDATE stop_enforce SET due=?,error=?" + where,
                           (now + min(300, 5 * 2 ** min(tries + 1, 6)), error, *same))
            elif refused:
                db.execute("UPDATE stop_enforce SET state='stuck',error=?" + where,
                           ("left-on" if state == "release" else "command-center", *same))
            elif state == "pending":
                db.execute("UPDATE stop_enforce SET state='done',error=NULL" + where, same)
            elif state == "optin" or not opted_out(db, location, contact):
                # Command Center has been told, or the contact was only held and it has nothing to lift.
                if db.execute("DELETE FROM stop_enforce" + where, same).rowcount and state == "release":
                    release(db, location, contact)
            elif db.execute("UPDATE stop_enforce SET state='optin',due=0,error=NULL" + where, same).rowcount:
                # Switch read off: lift the hold, then tell Command Center with a time that survives retries.
                release(db, location, contact)
                start_note(db, location, contact,
                           {**start_note(db, location, contact), "atMs": int(time.time() * 1000)})
            reason = "stop-not-enforced" if state == "pending" else "start-not-released"
            for campaign, revision in campaigns:
                db.execute("INSERT OR REPLACE INTO inbound_issue VALUES(?,?,?,?)",
                           (campaign, revision, reason, int(time.time() * 1000)))
        ROUTE_REPORT_WAKE.set()
    with closing(database()) as db, db:  # every pass, so a person's clear closes the issue too
        for reason, open_rows in STOP_ISSUES:
            if not db.execute("SELECT 1 FROM stop_enforce WHERE " + open_rows).fetchone():
                db.execute("DELETE FROM inbound_issue WHERE reason=?", (reason,))


def stop_loop():
    while True:
        try:
            stop_once()
        except Exception:
            pass  # the rows stay pending and are tried again
        STOP_WAKE.wait(5)


def status():
    with closing(database()) as db:
        counts = dict(db.execute("SELECT state,count(*) FROM webhook GROUP BY state"))
        turns = dict(db.execute("SELECT state,count(*) FROM skill87_skill38_queue GROUP BY state"))
        holds = (db.execute("SELECT count(*) FROM maybe_stop").fetchone()[0]
                 if db.execute("SELECT 1 FROM sqlite_master WHERE name='maybe_stop'").fetchone() else 0)
        stops = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='stop_enforce'").fetchone():
            stops = db.execute("SELECT at,error FROM stop_enforce WHERE state!='done' ORDER BY at").fetchall()
    return {"activeRoutes": len(live_routes()), "states": counts, **({"skill38": turns} if turns else {}),
            **({"held": holds} if holds else {}),
            **({"stops": {"pending": len(stops), "oldestAt": stops[0][0],
                          "lastError": next((e for _, e in reversed(stops) if e), None)}} if stops else {})}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *args):
        pass

    def reply(self, code, value):
        body = json.dumps(value, separators=(",", ":")).encode()
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def only(self, name):
        values = self.headers.get_all(name, [])
        require(len(values) == 1 and "\n" not in values[0] and "\r" not in values[0])
        return values[0]

    def authorize(self):
        expected = "Bearer " + os.environ["AD_TO_TEXT_GUARD_SECRET"]
        require(hmac.compare_digest(self.only("Authorization"), expected))

    def do_POST(self):
        try:
            require(self.path in ("/v1/webhook", "/v1/guard", "/v1/source", "/v1/status")
                    and self.requestline.split()[1] == self.path and not self.headers.defects
                    and "Transfer-Encoding" not in self.headers and "Content-Encoding" not in self.headers)
            require(self.only("Content-Type").split(";")[0].strip().lower() == "application/json")
            size = self.only("Content-Length")
            maximum = 2 * MAX_PAYLOAD if self.path == "/v1/source" else 65536
            require(re.fullmatch("[0-9]{1,8}", size) and 0 < int(size) <= maximum)
            if self.path in ("/v1/guard", "/v1/status"):
                self.authorize()
            raw = self.rfile.read(int(size))
            require(len(raw) == int(size))
            if self.path == "/v1/webhook":
                accept_webhook(raw, self.only("X-GHL-Signature"), self.only("X-GHL-Signature-Kid"))
                response = {"received": True}
            elif self.path == "/v1/guard":
                response = guard_response(parse(raw))
            elif self.path == "/v1/source":
                response = receive(parse(raw))
            else:
                require(parse(raw) == {})
                response = status()
        except (ValueError, TypeError, KeyError) as error:
            # A temporary storage or key lookup outage needs redelivery. Never
            # acknowledge an unverified callback or disclose the upstream error.
            if isinstance(error, BridgeRefused) and (
                    str(error) in ("verification-key-lookup-unavailable", "private-state-volume-unavailable")
                    or re.fullmatch(r"verification-key-lookup-http-(?:408|425|429|5[0-9]{2})", str(error))):
                self.reply(503, {"decision": "review", "reason": "source-unavailable"})
                return
            self.reply(400, {"decision": "review", "reason": "invalid-proof"})
            return
        except Exception:
            self.reply(503, {"decision": "review", "reason": "source-unavailable"})
            return
        self.reply(200, response)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    request_queue_size = 32

    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(*args)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        pass


def route_reports():
    from connection import post
    from provider_feed import private_file
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    refreshed = {}
    while True:
        try:
            VerifiedKeyring(os.environ["AD_TO_TEXT_GHL_KEYRING"],
                            api_key=os.environ.get("GOHIGHLEVEL_API_KEY")).refresh(refreshed)
        except Exception:
            pass  # The report below still runs with the keys as they are.
        try:
            keys = private_file(os.environ["AD_TO_TEXT_GHL_KEYRING"])["keys"]
            now = time.time()
            active = []
            for kid, record in keys.items():
                if record.get("active") is not True or record["expiresAt"] <= now or record["kid"] != kid:
                    continue
                if (record["algorithm"]=="Ed25519" and
                        isinstance(serialization.load_pem_public_key(record["publicKey"].encode("ascii")),Ed25519PublicKey)):
                    active.append(record["expiresAt"])
            contacts = sorted(pilot_contacts())
            routes = []
            for route in live_routes() if active else []:
                expiry = min(max(active),route["expiresAt"],route["observedAt"]+86400)
                routes.append({**{k:route[k] for k in ("campaignId","revision","number","prefix")},
                               "expires":int(expiry*1000)})
            live = {r["campaignId"]: r["revision"] for r in routes}
            told = {}  # one per campaign and reason: Command Center refuses a report that repeats one
            held = {}  # each hold under its own campaign, for the board to show in any state
            with closing(database()) as db:
                for c, rev, reason, at in db.execute("SELECT campaign,revision,reason,observed FROM inbound_issue"):
                    if at > int(now*1000):
                        continue
                    # A person stays held when their campaign is paused or approved again, so that
                    # notice moves to what is live: the same campaign, or else every one.
                    if reason == "stop-unclear":
                        held[c] = max(at, held.get(c, 0))
                        shown = [c] if c in live else live
                    else:
                        shown = [c] if live.get(c) == rev else []
                    for campaign in shown:
                        told[campaign, reason] = max(at, told.get((campaign, reason), 0))
            issues = [{"campaignId": c, "revision": live[c], "reason": reason, "observed": at}
                      for (c, reason), at in told.items()]
            post("receiver-status",{"observed":int(now*1000),"pilot":bool(contacts),"inboundIssues":issues,
                                    "held":[{"campaignId":c or "no campaign is live on that line","observed":at} for c, at in held.items()],
                                    "contactDigest":hashlib.sha256(json.dumps(contacts,separators=(",",":")).encode()).hexdigest(),
                                    "routes":routes},timeout=10)
        except Exception:
            # Stale reports automatically close publication. A reporting issue
            # must not interfere with opt-out processing on existing routes.
            pass
        ROUTE_REPORT_WAKE.wait(25)
        ROUTE_REPORT_WAKE.clear()


def main():
    from skill38_installation import receiver_binding
    path = Path(os.environ["AD_TO_TEXT_RECEIVER_SOCKET"])
    guard = os.environ["AD_TO_TEXT_GUARD_SECRET"].encode("ascii")
    require(len(guard) >= 32 and guard not in (source_key(), os.environ["AD_TO_TEXT_EVENT_SECRET"].encode()))
    require(path.is_absolute() and path.parent == state_dir() and not path.is_symlink())
    retention()
    live_routes()
    with (state_dir() / "receiver.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.exists():
            require(path.is_socket() and path.stat().st_uid == os.getuid())
            path.unlink()
        initialize()
        with Server(str(path), Handler) as server, receiver_binding() as skill38:
            path.chmod(0o600)
            if skill38 is not None:
                from skill38_dispatch import run_worker
                threading.Thread(target=run_worker, args=(skill38,), daemon=True).start()
            threading.Thread(target=outcome_changes.run_worker, daemon=True).start()
            threading.Thread(target=observe_loop, daemon=True).start()
            threading.Thread(target=route_reports, daemon=True).start()
            threading.Thread(target=stop_loop, daemon=True).start()
            server.serve_forever()


if __name__ == "__main__":
    main()
