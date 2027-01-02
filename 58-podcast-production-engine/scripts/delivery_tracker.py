#!/usr/bin/env python3
"""Delivery record and link read-back for the Podcast Production Engine (Skill 58).

F44. Commands:
  verify-link --job-id <id>  compare the episode link saved on the guest's Convert and Flow
                             record with the job's Podbean link. On a match, record handoff 8
                             as ok with journey.py record and set podcast_delivery_hold to no.
                             On a mismatch or an empty field, set podcast_delivery_hold to yes
                             and open a case of kind link_mismatch (exits 4 when held).
  record --payload <file>    handle a delivery_sent event: find the newest outbound message to
                             that contact on that channel from the 10 minutes before the event
                             that carries this episode's link, and save its reference and state
                             with journey.py delivery record.
  refresh                    re-read the state of every delivery that is sent or unconfirmed
                             and less than 48 hours old.
  summary --job-id <id>      print one JSON object: guests_total, guests_reached, failed.

verify_link(job_id) is the verify-link check as a callable function returning one result
dict (status ok or held, matched True or False, hold no or yes); the step driver can call
it just before delivery.

Proof only: provider answers map to sent, delivered or failed; with no proof the state is
unconfirmed. It never messages anyone. The only Convert and Flow write is the
podcast_delivery_hold contact field. It refuses to run as root.

Source notes:
  - Convert and Flow reads use the Location Private Integration Token on the public rail
    services.leadconnectorhq.com (Skill 29 REST, same as Skill 44 operations), never the
    Firebase workflow rail. Credentials come from the existing caf.field_layer.resolver.
  - Version headers are per operation, from the Skill 29 detail blocks and the Skill 44
    operations table: contacts get/update, custom fields list, conversations search and
    messages list are v3.
  - The HTTP opener refuses redirects (a key never follows a redirect) and sends an explicit
    non-default User-Agent because Cloudflare blocks the bare urllib User-Agent.
  - Python 3.9 compatible, stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_ROOT = os.path.dirname(_SCRIPTS_DIR)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

GHL_BASE = "https://services.leadconnectorhq.com"
V_CONTACTS = "v3"          # contacts.get, contacts.update
V_CUSTOM_FIELDS = "v3"     # custom_fields.list
V_CONVERSATIONS = "v3"     # conversations.search, conversations.messages.list
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

HOLD_FIELD = "podcast_delivery_hold"
EPISODE_URL_FIELD = "podcast_survey_episode_url"
ALLOWED_CHANNELS = ("sms", "email")
CHANNEL_MESSAGE_TYPE = {"sms": "SMS", "email": "EMAIL"}
REFRESH_MAX_AGE_HOURS = 48  # F44 card step 4; not a value in the timing table
DELIVERED_PROVIDER_WORDS = ("delivered",)
SENT_PROVIDER_WORDS = ("sent",)
FAILED_PROVIDER_WORDS = ("failed", "bounced", "undelivered", "rejected")

class TrackerError(Exception):
    """A delivery_tracker operation was refused or could not be proven."""

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None

def _utcnow():
    return datetime.now(timezone.utc)

def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _clean(value):
    if value is None:
        return ""
    return str(value).strip()

def _parse_iso(value):
    text = _clean(value)
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _emit(obj):
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")

def _find_key(node, wanted):
    if isinstance(node, dict):
        if wanted in node:
            return node[wanted]
        for value in node.values():
            found = _find_key(value, wanted)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_key(value, wanted)
            if found is not None:
                return found
    return None

def _message_lookback():
    """Lookback before an event, read from the timing config (SPEC timing table: 10 minutes)."""
    path = os.path.join(_SKILL_ROOT, "config", "journey-deadlines.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = _find_key(json.load(handle), "live_episode_link_to_delivery_minutes")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            return timedelta(minutes=float(raw))
    except (OSError, ValueError):
        pass
    # journey-deadlines.json lands with F43 in the same wave; provisional local trees before
    # that use the card step 3 value, which equals the SPEC timing table value.
    return timedelta(minutes=10)

# ---------------------------------------------------------------------------
# Convert and Flow client (Location PIT public rail)
# ---------------------------------------------------------------------------

class GhlClient:
    def __init__(self, location_id, pit):
        self.location_id = str(location_id)
        self._pit = pit
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _scrub(self, text):
        out = str(text)
        if self._pit and self._pit in out:
            out = out.replace(self._pit, "[REDACTED]")
        return out

    def _request(self, method, path, version, query=None, body=None):
        url = GHL_BASE + path
        if query:
            params = {k: v for k, v in query.items() if v is not None and v != ""}
            if params:
                url += "?" + urllib.parse.urlencode(params)
        headers = {
            "Authorization": "Bearer " + self._pit,
            "Version": version,
            "Accept": "application/json",
            "User-Agent": UA,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as exc:
            try:
                exc.read()
            except Exception:
                pass
            return exc.code, ""
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TrackerError(self._scrub("Convert and Flow request failed: %s" % type(exc).__name__))

    def get(self, path, version, query=None):
        code, payload = self._request("GET", path, version, query=query)
        if code == 429:
            raise TrackerError("Convert and Flow rate limited (HTTP 429)")
        if code < 200 or code >= 300:
            raise TrackerError(self._scrub("Convert and Flow read failed (HTTP %s) at %s" % (code, path)))
        return payload

    def put(self, path, version, body):
        code, payload = self._request("PUT", path, version, body=body)
        if code == 429:
            raise TrackerError("Convert and Flow rate limited (HTTP 429)")
        if code < 200 or code >= 300:
            raise TrackerError(self._scrub("Convert and Flow write failed (HTTP %s) at %s" % (code, path)))
        return payload

def _make_client(job_location_id):
    job_location_id = _clean(job_location_id)
    if not job_location_id:
        raise TrackerError("job has no location_id; the Convert and Flow account cannot be resolved")
    try:
        from caf.field_layer.resolver import resolve_credentials
    except Exception:
        raise TrackerError("caf.field_layer.resolver is missing from the build")
    resolution = resolve_credentials(payload_location_id=job_location_id, run_sweep=False)
    if resolution.payload_location_mismatch:
        raise TrackerError("Convert and Flow location isolation refusal: job location differs from the resolved location")
    if not resolution.pit_found or not resolution.prefix_ok:
        raise TrackerError("Convert and Flow Location token not resolved")
    resolved_location = _clean(resolution.location_id)
    if not resolved_location:
        raise TrackerError("Convert and Flow location id not resolved")
    if resolved_location != job_location_id:
        raise TrackerError("Convert and Flow location isolation refusal: job location differs from the resolved location")
    return GhlClient(resolved_location, resolution.pit())

def _custom_field_ids(client):
    payload = client.get("/locations/%s/customFields" % client.location_id, V_CUSTOM_FIELDS)
    fields = []
    if isinstance(payload, dict):
        raw = payload.get("customFields")
        if raw is None:
            raw = payload.get("customField")
        if isinstance(raw, list):
            fields = raw
    elif isinstance(payload, list):
        fields = payload
    index = {}
    for entry in fields:
        if not isinstance(entry, dict):
            continue
        key = entry.get("fieldKey") or entry.get("key") or entry.get("name")
        fid = entry.get("id") or entry.get("_id")
        if isinstance(key, str) and key and fid:
            bare = key[len("contact."):] if key.startswith("contact.") else key
            index.setdefault(bare, str(fid))
    return index

def _get_contact(client, contact_id):
    payload = client.get("/contacts/%s" % contact_id, V_CONTACTS)
    contact = {}
    if isinstance(payload, dict):
        inner = payload.get("contact")
        contact = inner if isinstance(inner, dict) else payload
    if not contact:
        raise TrackerError("contact record not found or unreadable")
    cid = contact.get("id")
    if cid is not None and str(cid) != contact_id:
        raise TrackerError("contact record identity mismatch")
    loc = contact.get("locationId")
    if loc is not None and str(loc) != client.location_id:
        raise TrackerError("contact record belongs to another location; refusing")
    return contact

def _contact_custom_entries(contact):
    raw = contact.get("customFields")
    if not isinstance(raw, list):
        raw = contact.get("customField")
    if not isinstance(raw, list):
        return []
    return [entry for entry in raw if isinstance(entry, dict)]

def _contact_field_value(contact, field_id, key):
    entries = _contact_custom_entries(contact)
    if field_id:
        for entry in entries:
            eid = entry.get("id") or entry.get("fieldId")
            if eid is not None and str(eid) == str(field_id):
                return _clean(entry.get("value"))
    for entry in entries:
        raw_key = entry.get("key") or entry.get("fieldKey")
        if isinstance(raw_key, str) and raw_key:
            bare = raw_key[len("contact."):] if raw_key.startswith("contact.") else raw_key
            if bare == key:
                return _clean(entry.get("value"))
    return ""

def _set_hold(client, contact_id, hold_field_id, value):
    body = {"customFields": [{"id": hold_field_id, "value": value}]}
    client.put("/contacts/%s" % contact_id, V_CONTACTS, body)
    # Read-back verify; a succeeded write with a failed read-back is reported, never re-fired.
    contact = _get_contact(client, contact_id)
    if _contact_field_value(contact, hold_field_id, HOLD_FIELD) != value:
        raise TrackerError("podcast_delivery_hold read-back did not match the written value; verification incomplete")

# ---------------------------------------------------------------------------
# Convert and Flow message reads
# ---------------------------------------------------------------------------

def _extract_messages(payload):
    if isinstance(payload, dict):
        for key in ("messages", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return [m for m in value if isinstance(m, dict)]
            if isinstance(value, dict):
                inner = value.get("messages")
                if isinstance(inner, list):
                    return [m for m in inner if isinstance(m, dict)]
    elif isinstance(payload, list):
        return [m for m in payload if isinstance(m, dict)]
    return []

def _conversations_for_contact(client, contact_id):
    payload = client.get(
        "/conversations/search",
        V_CONVERSATIONS,
        query={"locationId": client.location_id, "contactId": contact_id, "limit": 50},
    )
    rows = []
    if isinstance(payload, dict):
        for key in ("conversations", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                rows = value
                break
            if isinstance(value, dict) and isinstance(value.get("conversations"), list):
                rows = value["conversations"]
                break
    elif isinstance(payload, list):
        rows = payload
    out = []
    for conv in rows:
        if not isinstance(conv, dict):
            continue
        cid = _clean(conv.get("id"))
        if not cid:
            continue
        conv_contact = conv.get("contactId")
        if conv_contact is not None and _clean(conv_contact) != contact_id:
            continue
        out.append((cid, _clean(conv_contact)))
    return out

def _contact_messages(client, contact_id):
    messages = []
    for conversation_id, conv_contact in _conversations_for_contact(client, contact_id):
        payload = client.get(
            "/conversations/%s/messages" % conversation_id,
            V_CONVERSATIONS,
            query={"limit": 100},
        )
        for message in _extract_messages(payload):
            messages.append((message, conv_contact))
    return messages

def _message_id(message):
    return _clean(message.get("id") or message.get("messageId"))

def _message_contact(message, conv_contact):
    raw = message.get("contactId")
    if raw is not None:
        return _clean(raw)
    return conv_contact

def _message_belongs_to_channel(message, channel):
    raw = message.get("messageType") or message.get("type")
    if not isinstance(raw, str) or not raw.strip():
        return False
    norm = raw.strip().upper()
    if norm.startswith("TYPE_"):
        norm = norm[len("TYPE_"):]
    return norm == CHANNEL_MESSAGE_TYPE[channel]

def _message_time(message):
    raw = message.get("dateAdded")
    if not isinstance(raw, str):
        return None
    return _parse_iso(raw)

def _message_text(message):
    """The text the guest received: the body fields the provider returns."""
    parts = []
    for key in ("body", "message", "text", "html"):
        value = message.get(key)
        if isinstance(value, str) and value:
            parts.append(value)
    return "\n".join(parts)

def _message_carries_link(message, link):
    """True only when the sent message itself carries this episode's link."""
    link = _clean(link)
    if not link:
        return False
    return link in _message_text(message)

def _candidate_messages(messages, contact_id, channel, start, end, link):
    """Outbound messages to this contact on this channel that carry this episode's link."""
    out = []
    for message, conv_contact in messages:
        if _clean(message.get("direction")).lower() != "outbound":
            continue
        if _message_contact(message, conv_contact) != contact_id:
            continue
        if not _message_belongs_to_channel(message, channel):
            continue
        mid = _message_id(message)
        if not mid:
            continue
        ts = _message_time(message)
        if ts is None or ts < start or ts > end:
            continue
        if not _message_carries_link(message, link):
            continue
        out.append((ts, mid, message))
    return out

def _newest_outbound(client, contact_id, channel, start, end, link):
    candidates = _candidate_messages(_contact_messages(client, contact_id), contact_id,
                                     channel, start, end, link)
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[-1]

def _map_provider_state(message):
    """Map an exact provider status word to a proof state; anything else is unconfirmed."""
    raw = message.get("status") if isinstance(message, dict) else None
    word = raw.strip().lower() if isinstance(raw, str) else ""
    if word in DELIVERED_PROVIDER_WORDS:
        return "delivered", ""
    if word in SENT_PROVIDER_WORDS:
        return "sent", ""
    if word in FAILED_PROVIDER_WORDS:
        return "failed", word
    return "unconfirmed", ""

# ---------------------------------------------------------------------------
# Job database (read-only) and journey.py calls
# ---------------------------------------------------------------------------

def _open_db():
    try:
        from podcast_state import resolve_db_path
    except Exception:
        raise TrackerError("podcast_state.py is missing from the build")
    path = resolve_db_path()
    if not os.path.isfile(path):
        raise TrackerError("job database not found")
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn

def _job_row(conn, job_id, columns):
    sql = "SELECT %s FROM podcast_jobs WHERE job_id = ?" % columns
    try:
        row = conn.execute(sql, (job_id,)).fetchone()
    except sqlite3.OperationalError:
        raise TrackerError("job database is missing podcast_jobs")
    if row is None:
        raise TrackerError("job not found: %s" % job_id)
    return dict(row)

def _run_journey(args):
    script = os.path.join(_SCRIPTS_DIR, "journey.py")
    if not os.path.isfile(script):
        raise TrackerError("journey.py is not present beside delivery_tracker.py")
    cmd = [sys.executable, script] + list(args)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TrackerError("journey.py could not run: %s" % type(exc).__name__)
    if res.returncode != 0:
        lines = (res.stderr or res.stdout or "").strip().splitlines()
        short = lines[-1][:200] if lines else ("exit %s" % res.returncode)
        raise TrackerError("journey.py %s failed (rc=%s): %s" % (args[0] if args else "", res.returncode, short))
    text = res.stdout.strip()
    try:
        obj = json.loads(text) if text else {}
    except ValueError:
        raise TrackerError("journey.py %s did not print one JSON object" % (args[0] if args else ""))
    return obj

def _delivery_rows(listing):
    if isinstance(listing, list):
        return [row for row in listing if isinstance(row, dict)]
    if isinstance(listing, dict):
        for key in ("deliveries", "rows", "items", "records", "data"):
            value = listing.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
            if isinstance(value, dict):
                for inner_key in ("deliveries", "rows", "items"):
                    inner = value.get(inner_key)
                    if isinstance(inner, list):
                        return [row for row in inner if isinstance(row, dict)]
        if "delivery_id" in listing:
            return [listing]
        if not listing:
            return []
    raise TrackerError("journey.py delivery list returned an unexpected shape")

# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def verify_link(job_id):
    """Compare the episode link saved on the guest's Convert and Flow record with
    the job's Podbean link, and hold delivery when they do not match.

    Callable on its own so the step driver can run it just before delivery.
    Returns one result dict with a clear outcome:
      status "ok"    -> matched True, hold "no", handoff 8 recorded ok
      status "held"  -> matched False, hold "yes", reason set, link_mismatch case opened
    Raises TrackerError when the check itself could not run.
    """
    if _running_as_root():
        raise TrackerError("refuses to run as root")
    job_id = _clean(job_id)
    conn = _open_db()
    try:
        job = _job_row(conn, job_id, "job_id, contact_id, location_id, podbean_permalink")
    finally:
        conn.close()
    job_id = _clean(job.get("job_id"))
    contact_id = _clean(job.get("contact_id"))
    if not contact_id:
        raise TrackerError("job has no contact_id; the guest Convert and Flow record cannot be read")
    client = _make_client(job.get("location_id"))
    field_ids = _custom_field_ids(client)
    hold_id = field_ids.get(HOLD_FIELD)
    if not hold_id:
        raise TrackerError("custom field podcast_delivery_hold is missing from the Convert and Flow account")
    episode_id = field_ids.get(EPISODE_URL_FIELD)
    contact = _get_contact(client, contact_id)
    contact_link = _contact_field_value(contact, episode_id, EPISODE_URL_FIELD)
    job_link = _clean(job.get("podbean_permalink"))
    if job_link and contact_link == job_link:
        recorded = _run_journey([
            "record", "--job-id", job_id, "--handoff", "8", "--state", "ok",
            "--evidence", "episode link on contact record matches the job Podbean link",
        ])
        _set_hold(client, contact_id, hold_id, "no")
        return {
            "status": "ok", "job_id": job_id, "handoff": 8, "state": "ok",
            "matched": True, "hold": "no", "journey": recorded,
        }
    if not job_link:
        detail = "job has no Podbean link"
    elif not contact_link:
        detail = "episode link field podcast_survey_episode_url is empty on the contact record"
    else:
        detail = "episode link on the contact record does not match the job Podbean link"
    _set_hold(client, contact_id, hold_id, "yes")
    case = _run_journey([
        "case", "open", "--kind", "link_mismatch", "--job-id", job_id,
        "--contact-id", contact_id, "--handoff", "8", "--evidence", detail,
    ])
    return {
        "status": "held", "job_id": job_id, "handoff": 8, "state": "link_mismatch",
        "matched": False, "hold": "yes", "reason": detail, "case": case,
    }

def cmd_verify_link(args):
    result = verify_link(args.job_id)
    _emit(result)
    return 0 if result.get("matched") is True else 4

def _event_get(event, name):
    if name in event and event.get(name) not in (None, ""):
        return event.get(name)
    data = event.get("data")
    if isinstance(data, dict) and data.get(name) not in (None, ""):
        return data.get(name)
    return None

def _event_link(event):
    for key in ("episode_link", "episode_url", "podbean_permalink", "podbean_link", "permalink", "link", "url"):
        value = _event_get(event, key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""

def _load_event(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            event = json.load(handle)
    except (OSError, ValueError):
        raise TrackerError("delivery_sent event payload could not be read as JSON")
    if not isinstance(event, dict):
        raise TrackerError("delivery_sent event payload must be a JSON object")
    if _clean(event.get("source")) != "podcast-event":
        raise TrackerError("event source must be podcast-event")
    if _clean(event.get("event")) != "delivery_sent":
        raise TrackerError("event name must be delivery_sent")
    if not _clean(event.get("event_id")):
        raise TrackerError("event_id is required")
    at = _parse_iso(_clean(event.get("at")))
    if at is None:
        raise TrackerError("event at is missing or not an ISO time")
    contact_id = _clean(_event_get(event, "contact_id"))
    if not contact_id:
        raise TrackerError("event contact_id is required")
    return event, contact_id, at

def _resolve_record_job(conn, event, contact_id, link, invitation_id, location_hint):
    job_id = _clean(_event_get(event, "job_id"))
    columns = "job_id, client_id, location_id, contact_id, invitation_id, podbean_permalink"
    if job_id:
        job = _job_row(conn, job_id, columns)
        if _clean(job.get("contact_id")) != contact_id:
            raise TrackerError("delivery_sent event contact does not match the job contact; refusing")
        job_link = _clean(job.get("podbean_permalink"))
        if link and job_link != link:
            raise TrackerError("delivery_sent event episode link does not match the job Podbean link; refusing wrong-episode proof")
        job_inv = _clean(job.get("invitation_id"))
        if invitation_id and job_inv and job_inv != invitation_id:
            raise TrackerError("delivery_sent event invitation does not match the job invitation; refusing")
        job_loc = _clean(job.get("location_id"))
        if location_hint and job_loc and job_loc != location_hint:
            raise TrackerError("delivery_sent event location does not match the job location; refusing")
        return job
    if not link:
        raise TrackerError("delivery_sent event carries neither job_id nor an episode link; cannot prove the exact job")
    try:
        rows = conn.execute(
            "SELECT %s FROM podcast_jobs WHERE contact_id = ?" % columns,
            (contact_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        raise TrackerError("job database is missing podcast_jobs")
    matched = [dict(row) for row in rows if _clean(row["podbean_permalink"]) == link]
    if not matched:
        raise TrackerError("delivery_sent event matches no job for that contact and episode link")
    if len(matched) > 1:
        raise TrackerError("delivery_sent event matches more than one job for that contact and episode link; refusing to guess")
    job = matched[0]
    job_inv = _clean(job.get("invitation_id"))
    if invitation_id and job_inv and job_inv != invitation_id:
        raise TrackerError("delivery_sent event invitation does not match the job invitation; refusing")
    job_loc = _clean(job.get("location_id"))
    if location_hint and job_loc and job_loc != location_hint:
        raise TrackerError("delivery_sent event location does not match the job location; refusing")
    return job

def cmd_record(args):
    event, contact_id, at = _load_event(args.payload)
    channel = _clean(_event_get(event, "channel")).lower()
    if channel not in ALLOWED_CHANNELS:
        raise TrackerError("delivery_sent event channel is not a permitted channel (sms or email)")
    link = _event_link(event)
    invitation_id = _clean(_event_get(event, "invitation_id"))
    location_hint = _clean(_event_get(event, "location_id"))
    conn = _open_db()
    try:
        job = _resolve_record_job(conn, event, contact_id, link, invitation_id, location_hint)
    finally:
        conn.close()
    job_id = _clean(job.get("job_id"))
    job_link = _clean(job.get("podbean_permalink"))
    client = _make_client(job.get("location_id"))
    lookback = _message_lookback()
    found = _newest_outbound(client, contact_id, channel, at - lookback, at, job_link)
    checked_at = _utcnow()
    if found is None:
        message_ref = ""
        state = "unconfirmed"
        reason = ""
    else:
        message_ref = found[1]
        state, reason = _map_provider_state(found[2])
    recorded = _run_journey([
        "delivery", "record",
        "--job-id", job_id, "--contact-id", contact_id, "--channel", channel,
        "--message-ref", message_ref, "--state", state,
        "--at", _iso(at), "--checked-at", _iso(checked_at),
    ])
    _emit({
        "status": "ok", "event_id": _clean(event.get("event_id")), "job_id": job_id,
        "contact_id": contact_id, "channel": channel, "message_ref": message_ref,
        "state": state, "reason": reason, "at": _iso(at), "checked_at": _iso(checked_at),
        "journey": recorded,
    })
    return 0

def cmd_refresh(args):
    listing = _run_journey(["delivery", "list"])
    rows = _delivery_rows(listing)
    now = _utcnow()
    lookback = _message_lookback()
    max_age = timedelta(hours=REFRESH_MAX_AGE_HOURS)
    checked = 0
    changed = 0
    results = []
    errors = []
    job_cache = {}
    client_cache = {}
    for row in rows:
        old_state = _clean(row.get("state")).lower()
        if old_state not in ("sent", "unconfirmed"):
            continue
        at = _parse_iso(_clean(row.get("at")))
        if at is None:
            continue
        if (now - at) >= max_age:
            continue
        job_id = _clean(row.get("job_id"))
        contact_id = _clean(row.get("contact_id"))
        channel = _clean(row.get("channel")).lower()
        old_ref = _clean(row.get("message_ref"))
        if channel not in ALLOWED_CHANNELS:
            continue
        try:
            if job_id not in job_cache:
                conn = _open_db()
                try:
                    job_cache[job_id] = _job_row(
                        conn, job_id, "job_id, location_id, podbean_permalink")
                except TrackerError:
                    job_cache[job_id] = None
                finally:
                    conn.close()
            job = job_cache.get(job_id)
            if job is None:
                raise TrackerError("job not found for delivery")
            location_id = _clean(job.get("location_id"))
            episode_link = _clean(job.get("podbean_permalink"))
            if location_id not in client_cache:
                client_cache[location_id] = _make_client(location_id)
            client = client_cache[location_id]
            messages = _contact_messages(client, contact_id)
            new_ref = old_ref
            if old_ref:
                found = None
                for message, conv_contact in messages:
                    if _message_id(message) == old_ref and _message_contact(message, conv_contact) == contact_id:
                        found = message
                        break
                if found is None or not _message_carries_link(found, episode_link):
                    new_state = "unconfirmed"
                    new_reason = ""
                else:
                    new_state, new_reason = _map_provider_state(found)
            else:
                candidates = _candidate_messages(messages, contact_id, channel,
                                                 at - lookback, at, episode_link)
                if candidates:
                    candidates.sort(key=lambda item: (item[0], item[1]))
                    newest = candidates[-1]
                    new_ref = newest[1]
                    new_state, new_reason = _map_provider_state(newest[2])
                else:
                    new_ref = ""
                    new_state = "unconfirmed"
                    new_reason = ""
            checked += 1
            if new_state != old_state or new_ref != old_ref:
                changed += 1
            original_at = _clean(row.get("at")) or _iso(at)
            _run_journey([
                "delivery", "record",
                "--job-id", job_id, "--contact-id", contact_id, "--channel", channel,
                "--message-ref", new_ref, "--state", new_state,
                "--at", original_at, "--checked-at", _iso(now),
            ])
            results.append({
                "delivery_id": _clean(row.get("delivery_id")), "job_id": job_id,
                "contact_id": contact_id, "channel": channel, "message_ref": new_ref,
                "state": new_state, "reason": new_reason,
            })
        except TrackerError as exc:
            errors.append({
                "job_id": job_id, "contact_id": contact_id, "channel": channel,
                "error": str(exc),
            })
    _emit({
        "status": "ok" if not errors else "partial",
        "checked": checked, "changed": changed, "results": results, "errors": errors,
    })
    return 0 if not errors else 1

def _guest_contacts_for_job(conn, job):
    guests = set()
    try:
        has_speakers = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'podcast_speakers'"
        ).fetchone()
    except sqlite3.OperationalError:
        has_speakers = None
    if has_speakers:
        try:
            for row in conn.execute(
                "SELECT DISTINCT contact_id FROM podcast_speakers WHERE job_id = ? "
                "AND lower(role) = 'guest' AND COALESCE(CAST(included AS INTEGER), 1) <> 0",
                (_clean(job.get("job_id")),),
            ):
                cid = _clean(row["contact_id"])
                if cid:
                    guests.add(cid)
        except sqlite3.OperationalError:
            pass
    if not guests:
        cid = _clean(job.get("contact_id"))
        if cid:
            guests.add(cid)
    return guests

def cmd_summary(args):
    job_id = _clean(args.job_id)
    conn = _open_db()
    try:
        job = _job_row(conn, job_id, "job_id, contact_id, location_id")
        guests = _guest_contacts_for_job(conn, job)
    finally:
        conn.close()
    listing = _run_journey(["delivery", "list", "--job-id", job_id])
    rows = [row for row in _delivery_rows(listing) if _clean(row.get("job_id")) == job_id]
    for row in rows:
        cid = _clean(row.get("contact_id"))
        if cid:
            guests.add(cid)
    reached = set()
    for row in rows:
        channel = _clean(row.get("channel")).lower()
        state = _clean(row.get("state")).lower()
        if channel in ALLOWED_CHANNELS and state == "delivered":
            cid = _clean(row.get("contact_id"))
            if cid:
                reached.add(cid)
    failed = []
    client = None
    for row in rows:
        if _clean(row.get("state")).lower() != "failed":
            continue
        channel = _clean(row.get("channel")).lower()
        if channel not in ALLOWED_CHANNELS:
            continue
        contact_id = _clean(row.get("contact_id"))
        reason = "failed"
        message_ref = _clean(row.get("message_ref"))
        if message_ref:
            try:
                if client is None:
                    client = _make_client(job.get("location_id"))
                for message, conv_contact in _contact_messages(client, contact_id):
                    if _message_id(message) == message_ref and _message_contact(message, conv_contact) == contact_id:
                        state, why = _map_provider_state(message)
                        if state == "failed" and why:
                            reason = why
                        break
            except TrackerError:
                reason = "failed"
        failed.append({"contact_id": contact_id, "channel": channel, "reason": reason})
    failed.sort(key=lambda item: (item["contact_id"], item["channel"]))
    guest_list = [g for g in guests if g]
    _emit({
        "guests_total": len(guest_list),
        "guests_reached": len([g for g in guest_list if g in reached]),
        "failed": failed,
    })
    return 0

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _running_as_root():
    getuid = getattr(os, "geteuid", None)
    return bool(getuid and getuid() == 0)

def _build_parser():
    parser = argparse.ArgumentParser(
        prog="delivery_tracker.py",
        description="Podcast delivery record and link read-back (Skill 58, F44)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_verify = sub.add_parser("verify-link", help="verify the guest Convert and Flow episode link")
    p_verify.add_argument("--job-id", required=True)
    p_verify.set_defaults(func=cmd_verify_link)
    p_record = sub.add_parser("record", help="record a delivery_sent event")
    p_record.add_argument("--payload", required=True, help="path to the saved event JSON")
    p_record.set_defaults(func=cmd_record)
    p_refresh = sub.add_parser("refresh", help="re-read sent or unconfirmed deliveries under 48 hours old")
    p_refresh.set_defaults(func=cmd_refresh)
    p_summary = sub.add_parser("summary", help="per-job delivery summary JSON")
    p_summary.add_argument("--job-id", required=True)
    p_summary.set_defaults(func=cmd_summary)
    return parser

def main(argv=None):
    if _running_as_root():
        _emit({"status": "error", "error": "refuses to run as root"})
        return 3
    args = _build_parser().parse_args(argv)
    try:
        return args.func(args)
    except TrackerError as exc:
        _emit({"status": "error", "error": str(exc)})
        return 1
    except Exception as exc:  # noqa: BLE001
        _emit({"status": "error", "error": "unexpected error: %s: %s" % (type(exc).__name__, str(exc)[:200])})
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
