"""Durable pending scoped references for trusted outcome invocation.

Only the four trusted scope references plus timestamps, attempts, state and a
short result token are stored in the existing private source SQLite state. No
raw observations, provider payloads, keys, personal message bodies or secrets
are written here. All operations are local database work; no provider or
network calls are made.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import re
import time

import provider_feed

REQUEST_KEYS = frozenset(("campaignId", "revision", "contactId", "conversationId"))
MAX_SAFE_INTEGER = 2 ** 53 - 1
MAX_LIMIT = 10
RESULT_TOKEN = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
STATE_PENDING = "pending"

_TABLE = """CREATE TABLE IF NOT EXISTS outcome_pending(
    key TEXT PRIMARY KEY,
    campaignId TEXT NOT NULL,
    revision INTEGER NOT NULL,
    contactId TEXT NOT NULL,
    conversationId TEXT NOT NULL,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    next_attempt INTEGER NOT NULL,
    result TEXT)"""
_DUE_INDEX = """CREATE INDEX IF NOT EXISTS outcome_pending_due
    ON outcome_pending(state, next_attempt, created)"""


def _reference(value, label):
    if (not isinstance(value, str) or not (0 < len(value) < 256)
            or value != value.strip() or any(ord(c) < 32 for c in value)):
        raise ValueError(f"Outcome pending requires a valid {label}")
    return value


def _positive_int(value, label):
    if type(value) is not int or not (0 < value <= MAX_SAFE_INTEGER):
        raise ValueError(f"Outcome pending requires a valid {label}")
    return value


def _request(value):
    if not isinstance(value, dict) or set(value) != REQUEST_KEYS:
        raise ValueError("Only the four scoped outcome references are accepted")
    for key in ("campaignId", "contactId", "conversationId"):
        _reference(value[key], key)
    _positive_int(value["revision"], "revision")
    return {key: value[key] for key in ("campaignId", "revision", "contactId", "conversationId")}


def _result(value):
    if not isinstance(value, str) or RESULT_TOKEN.fullmatch(value) is None:
        raise ValueError("Outcome pending requires a short result token")
    return value


def _key(value):
    return _reference(value, "pending key")


def _clock(now):
    if now is None:
        return int(time.time())
    if type(now) is not int:
        raise ValueError("Outcome pending clock must be unix seconds")
    return now


def _schema(db):
    db.execute(_TABLE)
    db.execute(_DUE_INDEX)
    db.execute("CREATE INDEX IF NOT EXISTS outcome_pending_created ON outcome_pending(created)")


def _database():
    db = provider_feed.database(timeout=0.1)
    try:
        _schema(db)
        db.commit()
    except Exception:
        db.close()
        raise
    return db


def _key_for(request):
    encoded = json.dumps([provider_feed.installation(), request], sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def enqueue(request, *, now=None, restart=False):
    """Allow a fresh, verified pilot restart to reset its own observation only."""
    clean = _request(request)
    current = _clock(now)
    key = _key_for(clean)
    with closing(provider_feed.database(timeout=0.1)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return _write(db, clean, current, key, restart)


def enqueue_in_transaction(db, request, *, restart=False):
    """Commit with the receiver's webhook transition. Never open a second writer."""
    if not db.in_transaction:
        raise ValueError("An active receiver transaction is required")
    clean = _request(request)
    return _write(db, clean, _clock(None), _key_for(clean), restart)


def _write(db, clean, current, key, restart):
    _schema(db)
    existing = db.execute("SELECT 1 FROM outcome_pending WHERE key=?", (key,)).fetchone()
    if existing is not None:
        if restart:
            db.execute("""UPDATE outcome_pending SET state='pending', attempts=0,
                          created=?, updated=?, next_attempt=?, result=NULL WHERE key=?""",
                       (current, current, current, key))
        return bool(restart)
    db.execute("""INSERT INTO outcome_pending(
        key,campaignId,revision,contactId,conversationId,state,attempts,
        created,updated,next_attempt,result)
        VALUES(?,?,?,?,?,?,0,?,?,?,NULL)""",
        (key, clean["campaignId"], clean["revision"], clean["contactId"],
         clean["conversationId"], STATE_PENDING, current, current, current))
    return True


def pending(limit=1, *, now=None):
    """Return eligible due pending rows in bounded work order."""
    if type(limit) is not int or not (1 <= limit <= MAX_LIMIT):
        raise ValueError("Outcome pending limit must be between 1 and 10")
    current = _clock(now)
    keep = provider_feed.retention()
    with closing(_database()) as db:
        rows = db.execute("""SELECT key,campaignId,revision,contactId,conversationId,
                                    attempts,next_attempt
                             FROM outcome_pending
                             WHERE state='pending' AND next_attempt<=? AND created>?
                             ORDER BY next_attempt,created,key LIMIT ?""",
                          (current, current - keep, limit)).fetchall()
    return [{"key": row[0], "request": {
        "campaignId": row[1], "revision": row[2],
        "contactId": row[3], "conversationId": row[4]},
        "attempts": row[5], "next_attempt": row[6]} for row in rows]


def attempt(key, *, now=None, lease_seconds=60):
    """Atomically claim one due pending row and lease it for retry recovery."""
    key = _key(key)
    current = _clock(now)
    if type(lease_seconds) is not int or lease_seconds <= 0:
        raise ValueError("Outcome pending lease must be positive seconds")
    keep = provider_feed.retention()
    with closing(_database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT campaignId,revision,contactId,conversationId,attempts
                            FROM outcome_pending
                            WHERE key=? AND state='pending'
                              AND next_attempt<=? AND created>?""",
                         (key, current, current - keep)).fetchone()
        if row is None:
            return None
        request = dict(zip(("campaignId", "revision", "contactId", "conversationId"), row[:4]))
        if _key_for(request) != key:
            db.execute("""UPDATE outcome_pending SET state='rejected',result='binding-changed',updated=?
                          WHERE key=? AND state='pending'""", (current, key))
            return None
        attempts = row[4] + 1
        changed = db.execute("""UPDATE outcome_pending
                                SET attempts=?,updated=?,next_attempt=?
                                WHERE key=? AND state='pending'""",
                             (attempts, current, current + lease_seconds, key))
        if changed.rowcount != 1:
            return None
        return {"key": key, "request": request, "attempts": attempts}


def settle(claim, state, result, *, delay=0, now=None):
    """Never overwrite a release, fresh pilot restart or newer attempt."""
    if state not in ("acked", "pending", "rejected"):
        raise ValueError("Invalid pending state")
    current = _clock(now)
    with closing(_database()) as db, db:
        changed = db.execute("""UPDATE outcome_pending SET state=?,result=?,updated=?,next_attempt=COALESCE(?,next_attempt)
                                WHERE key=? AND state='pending' AND attempts=?""",
                             (state, _result(result), current, current + delay if delay else None,
                              _key(claim["key"]), _positive_int(claim["attempts"], "attempt")))
        return changed.rowcount == 1


def changed(campaign_id, records, releases, *, now=None):
    """Touch only current, matching bindings. An older replay cannot close a new claim."""
    current = _clock(now)
    touched = False
    with closing(_database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for record in records:
            revision = record.get("revision")
            if type(revision) is not int or revision <= 0:
                continue
            request = {"campaignId": campaign_id, "revision": revision,
                       "contactId": record["contactId"], "conversationId": record["conversationId"]}
            key = _key_for(_request(request))
            if record.get("kind") in releases:
                if type(record.get("atMs")) is int:
                    db.execute("""UPDATE outcome_pending SET state='rejected',result='released',updated=?
                                  WHERE key=? AND state='pending' AND created*1000<=?""",
                               (current, key, record["atMs"]))
            else:
                count = db.execute("""UPDATE outcome_pending SET next_attempt=?
                                      WHERE key=? AND state='pending' AND next_attempt>?""",
                                   (current, key, current)).rowcount
                touched |= bool(count)
    return touched


def purge(*, now=None):
    """Delete every state expired by the existing private retention policy."""
    current = _clock(now)
    cutoff = current - provider_feed.retention()
    with closing(_database()) as db, db:
        deleted = db.execute("""DELETE FROM outcome_pending WHERE key IN
                                (SELECT key FROM outcome_pending WHERE created<=? LIMIT 250)""", (cutoff,))
        return deleted.rowcount
