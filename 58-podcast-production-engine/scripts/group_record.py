#!/usr/bin/env python3
# =============================================================================
# PODCAST PRODUCTION ENGINE (Skill 58) :: ROUNDTABLE GROUP RULES (F32)
# -----------------------------------------------------------------------------
# A group show must know when enough guests are in, when to start, and who is
# in the recording, so a late reply cannot move voices around or hold up the
# show.
#
# Commands:
#   event --payload <file>   handle one group event file saved by the event
#                            door (F42, F30): group_start, group_extend,
#                            group_close and guest_added
#   check --job-id <id>      apply the start rules for one job
#   check --waiting          apply the start rules for every waiting roundtable
#                            (group open, cast not frozen); the five-minute
#                            monitor runs this on every pass
#   preview --job-id <id>    print who would be included and who would miss the
#                            recording, so the host sees it before pressing
#
# Start rules (card steps 2 to 5):
#   - every guest has finished answers and a ready sample: start
#   - at the deadline with at least min_guests ready: start with the ready
#     guests
#   - at the deadline with fewer than min_guests ready: do not start; open a
#     case for the host with three choices: extend the deadline, invite
#     another guest, or close the roundtable
#   - group_start is the host's Start now: only when at least two guests
#     (the group's min_guests) are ready
# Starting freezes the cast: cast_frozen_at is set, the ready guests are
# marked included with speaker_index 1 to N in the order they finished, the
# group state becomes started, and the gate waiting_group is cleared. After
# the cast is frozen a late reply changes nothing. A guest left out is marked
# not included; the F31 clean-up (delete_guest_samples.py --due) reads
# cast_frozen_at and included and deletes that guest's unused sample.
#
# Every database write goes through podcast_state.py commands (the sole state
# writer); the database is read here read-only. group_extend moves the
# deadline: an explicit deadline_at or extend_hours in the event data, else
# one roundtable_deadline_hours step taken from config/voice-rules.json.
# guest_added from the Command Center roster carries a name and an email or a
# mobile number, so the guest's Convert and Flow contact is upserted through
# the job location's own Private Integration Token (the caf field-layer
# resolver, as F30 and F54 do), then the speaker row is added and
# guest_invite.py create makes the invitation.
#
# The stored product value stays roundtable (SPEC wave 4 table). The one
# display name is PRODUCT_DISPLAY_NAME below; change it there only.
#
# EXIT CODES:
#   0  result produced (event handled, including a plain refusal)
#   1  error (missing job or group, state writer failure, Convert and Flow)
#   2  bad input (usage, unreadable payload, unknown event, bad field)
#   3  root refusal
#   4  config/voice-rules.json missing or unreadable
# =============================================================================
"""Roundtable group rules for the Podcast Production Engine (SPEC F32)."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(SCRIPTS_DIR)
VOICE_RULES_PATH = os.path.join(SKILL_ROOT, "config", "voice-rules.json")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_ROOT = 3
EXIT_CONFIG = 4

DEFAULT_DB_REL = os.path.join(".openclaw", "podcast-engine", "podcast-engine.db")

# Stored product value fixed by the SPEC wave 4 table. The display name lives
# here and nowhere else, so it is one edit to change.
PRODUCT = "roundtable"
PRODUCT_DISPLAY_NAME = "Podcast Roundtable"

GROUP_EVENTS = ("group_start", "group_extend", "group_close", "guest_added")

GATE_NONE = "none"
GATE_WAITING_GROUP = "waiting_group"
GATE_WAITING_VOICE = "waiting_voice"

STATE_OPEN = "open"
STATE_STARTED = "started"
STATE_CLOSED = "closed"

# Host-choice case opened through journey.py case open. Handoff 6 is voice and
# audio, where a roundtable waits on guest samples; the host owns the choice.
CASE_KIND = "roundtable_not_enough_guests"
CASE_HANDOFF = 6
CASE_OWNER = "host"

GUEST_ADDED_PURPOSE = "interview"

# Convert and Flow contacts write (29-ghl-convert-and-flow contacts reference:
# generic add/save routes to POST /contacts/upsert at Version v3, then the
# record is read back with GET /contacts/{contactId}).
GHL_BASE = "https://services.leadconnectorhq.com"
GHL_VERSION = "v3"
GHL_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PHONE_RE = re.compile(r"^\+?[0-9]{7,15}$")


class GroupError(Exception):
    """The group rules could not finish."""


class UsageError(Exception):
    """Bad arguments or a malformed event payload."""


class ConfigError(Exception):
    """config/voice-rules.json is missing or unreadable."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")


def _clean(value):
    if value is None:
        return ""
    return str(value).strip()


def _short(text, limit=300):
    s = " ".join(str(text or "").split())
    if len(s) <= limit:
        return s
    return s[: limit - 3].rstrip() + "..."


def _truthy(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return _clean(value).lower() in ("1", "true", "yes")


def _int_or(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _positive_int(value):
    n = _int_or(value, 0)
    return n if n > 0 else 0


def _running_as_root():
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid and geteuid() == 0)


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    # Same text form as podcast_state.py iso(): UTC 'YYYY-MM-DD HH:MM:SS'.
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_ts(value):
    text = _clean(value)
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_db_path(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), DEFAULT_DB_REL)


def _load_voice_rules():
    try:
        with open(VOICE_RULES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ConfigError("config/voice-rules.json is unreadable: %s" % exc)
    block = None
    if isinstance(data, dict):
        pe = data.get("podcast_engine")
        if isinstance(pe, dict) and isinstance(pe.get("voice_rules"), dict):
            block = pe["voice_rules"]
        elif isinstance(data.get("voice_rules"), dict):
            block = data["voice_rules"]
    if not isinstance(block, dict):
        raise ConfigError("config/voice-rules.json lacks podcast_engine.voice_rules")
    return block


def _roundtable_deadline_hours():
    """One extension step, from config/voice-rules.json (the single source)."""
    block = _load_voice_rules()
    value = block.get("roundtable_deadline_hours")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError("config/voice-rules.json lacks roundtable_deadline_hours")
    return float(value)


def _roundtable_min_guests():
    """The launch floor for a roundtable, from config/voice-rules.json."""
    block = _load_voice_rules()
    value = block.get("roundtable_min_guests")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError("config/voice-rules.json lacks roundtable_min_guests")
    return int(value)


def _required_ready_guests(group):
    """A group never starts with fewer than the launch minimum (2) ready
    guests, and never below the group's own min_guests when that is higher."""
    return max(_positive_int(group.get("min_guests")), _roundtable_min_guests())


# ---------------------------------------------------------------------------
# read the state database (read only; podcast_state.py is the sole writer)
# ---------------------------------------------------------------------------

def _connect_ro(db_path):
    if not os.path.exists(db_path):
        return None
    uri = "file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(db_path))
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


def _rows(db_path, sql, params=()):
    conn = _connect_ro(db_path)
    if conn is None:
        return []
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.Error as exc:
        raise GroupError("state database unreadable: %s" % exc)
    finally:
        conn.close()


def _read_job(db_path, job_id):
    rows = _rows(db_path, "SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,))
    return rows[0] if rows else None


def _read_group(db_path, job_id):
    rows = _rows(
        db_path,
        "SELECT * FROM podcast_groups WHERE job_id = ? "
        "ORDER BY created_at DESC, group_id DESC LIMIT 1",
        (job_id,),
    )
    return rows[0] if rows else None


def _read_speakers(db_path, job_id):
    return _rows(
        db_path,
        "SELECT * FROM podcast_speakers WHERE job_id = ? "
        "ORDER BY speaker_index ASC, created_at ASC, speaker_id ASC",
        (job_id,),
    )


def _read_invitations(db_path, job_id):
    return _rows(
        db_path,
        "SELECT * FROM podcast_invitations WHERE job_id = ? AND purpose = 'interview' "
        "ORDER BY created_at DESC, invitation_id DESC",
        (job_id,),
    )


def _reserved_permission_ids(db_path, job_id):
    rows = _rows(
        db_path,
        "SELECT DISTINCT permission_id FROM podcast_permission_uses "
        "WHERE job_id = ? AND state = 'reserved' ORDER BY permission_id",
        (job_id,),
    )
    return [_clean(r.get("permission_id")) for r in rows if _clean(r.get("permission_id"))]


# ---------------------------------------------------------------------------
# sibling scripts: podcast_state.py (sole writer), journey.py, guest_invite.py
# ---------------------------------------------------------------------------

def _json_from(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def _run_script(script_name, args, timeout=180, env=None):
    """Run one sibling script. Returns (exit_code, parsed JSON or None, detail)."""
    path = os.path.join(SCRIPTS_DIR, script_name)
    if not os.path.isfile(path):
        return 127, None, "%s is missing" % script_name
    cmd = [sys.executable or "python3", path] + [str(a) for a in args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, None, "%s timed out" % script_name
    except OSError as exc:
        return 126, None, "%s could not start: %s" % (script_name, type(exc).__name__)
    payload = _json_from(proc.stdout)
    detail = ""
    if proc.returncode != 0:
        lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        if lines:
            detail = lines[-1]
        else:
            text = _clean(proc.stdout)
            detail = text.splitlines()[-1] if text else "exit %d" % proc.returncode
        if isinstance(payload, dict):
            detail = _clean(payload.get("error")) or _clean(payload.get("reason")) or detail
    return proc.returncode, payload, _short(detail)


def _state_call(db_path, tail):
    return _run_script("podcast_state.py",
                       ["--db-path", db_path, "--json"] + list(tail))


def _write_state(db_path, tail, label):
    rc, payload, detail = _state_call(db_path, tail)
    if rc != 0:
        raise GroupError("%s failed: %s" % (label, detail or "exit %d" % rc))
    return payload if isinstance(payload, dict) else {}


# ---------------------------------------------------------------------------
# guests, readiness and the order they finished
# ---------------------------------------------------------------------------

def _is_guest_speaker(speaker):
    if _clean(speaker.get("role")).lower() != "guest":
        return False
    return _int_or(speaker.get("speaker_index"), 1) != 0


def _guest_speakers(db_path, job_id):
    return [sp for sp in _read_speakers(db_path, job_id) if _is_guest_speaker(sp)]


def _is_ready(speaker):
    """Ready means finished answers and a ready voice sample (card step 2)."""
    return (_clean(speaker.get("answers_state")) == "finished"
            and _clean(speaker.get("sample_state")) == "ready")


def _finished_times(invitations):
    """When each guest finished, keyed by contact_id: the moment their
    invitation was marked finished (the interview_finished event). The
    earliest finished row wins when a contact has more than one."""
    out = {}
    for inv in invitations:
        if _clean(inv.get("state")) != "finished":
            continue
        contact_id = _clean(inv.get("contact_id"))
        ts = _clean(inv.get("updated_at"))
        if not contact_id or not ts:
            continue
        if contact_id not in out or ts < out[contact_id]:
            out[contact_id] = ts
    return out


def _order_key(speaker, finished):
    ts = finished.get(_clean(speaker.get("contact_id")))
    speaker_id = _clean(speaker.get("speaker_id"))
    if ts:
        return (0, ts, speaker_id)
    # No finished invitation row: fall back to the speaker row's last update.
    return (1, _clean(speaker.get("updated_at")), speaker_id)


def _plan_cast(guests, invitations):
    """Split guests into the ready cast (in the order they finished) and the
    guests left out."""
    finished = _finished_times(invitations)
    ready = [sp for sp in guests if _is_ready(sp)]
    missed = [sp for sp in guests if not _is_ready(sp)]
    ready.sort(key=lambda sp: _order_key(sp, finished))
    missed.sort(key=lambda sp: (_int_or(sp.get("speaker_index"), 0),
                                _clean(sp.get("speaker_id"))))
    return ready, missed, finished


def _miss_reason(speaker):
    answers = _clean(speaker.get("answers_state")) or "none"
    sample = _clean(speaker.get("sample_state")) or "none"
    if answers != "finished" and sample != "ready":
        return "answers not finished and no ready voice sample"
    if answers != "finished":
        return "answers not finished"
    return "voice sample is %s, not ready" % sample


def _cast_entry(index, speaker, finished):
    return {
        "speaker_index": index,
        "speaker_id": _clean(speaker.get("speaker_id")),
        "contact_id": _clean(speaker.get("contact_id")) or None,
        "display_name": _clean(speaker.get("display_name")) or None,
        "finished_at": finished.get(_clean(speaker.get("contact_id"))) or None,
    }


def _missed_entry(speaker, reason=None):
    return {
        "speaker_id": _clean(speaker.get("speaker_id")),
        "contact_id": _clean(speaker.get("contact_id")) or None,
        "display_name": _clean(speaker.get("display_name")) or None,
        "answers_state": _clean(speaker.get("answers_state")) or "none",
        "sample_state": _clean(speaker.get("sample_state")) or "none",
        "reason": reason or _miss_reason(speaker),
    }


# ---------------------------------------------------------------------------
# starting: freeze the cast (card step 5)
# ---------------------------------------------------------------------------

def _start_group(db_path, job, group, guests, invitations, now, reason):
    job_id = _clean(group.get("job_id"))
    group_id = _clean(group.get("group_id"))
    fresh = _read_group(db_path, job_id)
    if fresh is None:
        raise GroupError("the roundtable group disappeared while starting")
    if (_clean(fresh.get("state")) or STATE_OPEN) != STATE_OPEN or _clean(fresh.get("cast_frozen_at")):
        return {"started": False, "action": "already_started",
                "group_state": _clean(fresh.get("state")) or None,
                "cast_frozen_at": _clean(fresh.get("cast_frozen_at")) or None}
    ready, missed, finished = _plan_cast(guests, invitations)
    # Belt and braces for the card invariant: never start with fewer ready
    # guests than the launch minimum, whichever path called this.
    required = _required_ready_guests(group)
    if len(ready) < required:
        return {"started": False, "action": "refused", "ready_count": len(ready),
                "min_guests": required,
                "reason": "a roundtable starts only when at least %d guests are ready; %d ready"
                          % (required, len(ready))}
    stamp = _iso(now)
    # The ready guests take speaker_index 1 to N in the order they finished.
    for index, speaker in enumerate(ready, start=1):
        _write_state(db_path, [
            "speaker", "set",
            "--speaker-id", _clean(speaker.get("speaker_id")),
            "--included", "1",
            "--speaker-index", str(index),
        ], "speaker set")
    # A guest left out is marked not included and indexed after the cast, so
    # speaker_index stays unique for the cast lock (F27 maps a guest by index).
    for offset, speaker in enumerate(missed):
        _write_state(db_path, [
            "speaker", "set",
            "--speaker-id", _clean(speaker.get("speaker_id")),
            "--included", "0",
            "--speaker-index", str(len(ready) + 1 + offset),
        ], "speaker set")
    _write_state(db_path, [
        "group", "set",
        "--group-id", group_id,
        "--state", STATE_STARTED,
        "--cast-frozen-at", stamp,
    ], "group set")
    # Clear the waiting_group gate. A stale waiting_voice gate goes too: every
    # included guest is ready by construction now, so nothing is waiting.
    gate = _clean(job.get("gate")) or GATE_NONE
    gate_after = gate
    if gate in (GATE_WAITING_GROUP, GATE_WAITING_VOICE):
        _write_state(db_path, ["gate", "clear", "--job-id", job_id], "gate clear")
        gate_after = GATE_NONE
    return {
        "started": True,
        "action": "started",
        "reason": reason,
        "cast_frozen_at": stamp,
        "group_state": STATE_STARTED,
        "gate_before": gate,
        "gate_after": gate_after,
        "included": [_cast_entry(i, sp, finished) for i, sp in enumerate(ready, start=1)],
        "missed": [_missed_entry(sp) for sp in missed],
    }


def _open_host_case(db_path, job, ready_count, guest_count, min_guests):
    """Open the host-choice case through journey.py case open (F43). The open
    case is reused on later checks, so repeated checks never duplicate it."""
    evidence = ("%s deadline passed with %d of %d guests ready and min_guests %d. "
                "Host choices: extend the deadline, invite another guest, "
                "close the roundtable."
                % (PRODUCT_DISPLAY_NAME, ready_count, guest_count, min_guests))
    argv = [
        "--db-path", db_path,
        "case", "open",
        "--kind", CASE_KIND,
        "--handoff", str(CASE_HANDOFF),
        "--owner", CASE_OWNER,
        "--job-id", _clean(job.get("job_id")),
        "--evidence", evidence,
    ]
    rc, payload, detail = _run_script("journey.py", argv)
    if rc != 0:
        return {"opened": False, "kind": CASE_KIND, "owner": CASE_OWNER,
                "evidence": evidence,
                "error": "journey.py case open failed: %s" % (detail or "exit %d" % rc)}
    payload = payload if isinstance(payload, dict) else {}
    return {"opened": True, "case_id": payload.get("case_id"),
            "created": payload.get("created"), "kind": CASE_KIND,
            "owner": CASE_OWNER, "handoff": CASE_HANDOFF, "evidence": evidence}


# ---------------------------------------------------------------------------
# Convert and Flow contact for guest_added (upsert, then read back)
# ---------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _ghl_call(method, path, pit, body=None):
    """One Convert and Flow REST call. Returns (status, parsed body or {})."""
    headers = {
        "Authorization": "Bearer " + pit,
        "Version": GHL_VERSION,
        "Accept": "application/json",
        "User-Agent": GHL_UA,
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(GHL_BASE + path, data=data, headers=headers,
                                 method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=30) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            exc.read()
        except Exception:
            pass
        return exc.code, {}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GroupError("Convert and Flow request failed: %s" % type(exc).__name__)
    try:
        return status, (json.loads(raw) if raw.strip() else {})
    except ValueError:
        return status, {}


def _location_token(location_id):
    """Resolve the location's own Private Integration Token (same rail as F30
    and F54). Returns (pit, resolved location id). Never prints the token."""
    try:
        from caf.field_layer.resolver import resolve_credentials
    except Exception:
        raise GroupError("caf.field_layer.resolver is missing from the build")
    try:
        resolution = resolve_credentials(payload_location_id=location_id,
                                         run_sweep=False)
    except Exception as exc:
        raise GroupError("Convert and Flow credential resolution failed: %s"
                         % type(exc).__name__)
    if resolution.payload_location_mismatch:
        raise GroupError("Convert and Flow location isolation refusal")
    if not resolution.pit_found or not resolution.prefix_ok:
        raise GroupError("Convert and Flow Location token not resolved")
    resolved = _clean(resolution.location_id)
    if resolved != location_id:
        raise GroupError("Convert and Flow location isolation refusal")
    pit = resolution.pit()
    if not pit:
        raise GroupError("Convert and Flow Location token not resolved")
    return pit, resolved


def _upsert_contact(job, display_name, email, phone):
    """Upsert the guest's contact from the supplied fields and read it back.
    Returns the contact id."""
    location_id = _clean(job.get("location_id"))
    if not location_id:
        raise GroupError("job has no location_id; the Convert and Flow account cannot be resolved")
    pit, resolved_location = _location_token(location_id)
    body = {"locationId": resolved_location, "name": display_name}
    if email:
        body["email"] = email
    if phone:
        body["phone"] = phone
    code, payload = _ghl_call("POST", "/contacts/upsert", pit, body)
    if code < 200 or code >= 300:
        raise GroupError("Convert and Flow contact upsert failed (HTTP %s)" % code)
    contact = payload.get("contact") if isinstance(payload, dict) else None
    if not isinstance(contact, dict):
        contact = payload if isinstance(payload, dict) else {}
    contact_id = _clean(contact.get("id") or contact.get("_id"))
    if not contact_id:
        raise GroupError("Convert and Flow contact upsert returned no contact id")
    # Read the record back after the write (contacts reference binding). A
    # failed read-back is reported and never re-fired as a second write; the
    # event retry upserts the same email or phone and lands on the same row.
    code, payload = _ghl_call("GET", "/contacts/%s" % contact_id, pit)
    if code < 200 or code >= 300:
        raise GroupError("Convert and Flow contact read-back failed (HTTP %s) for %s"
                         % (code, contact_id))
    back = payload.get("contact") if isinstance(payload, dict) else None
    if not isinstance(back, dict):
        back = payload if isinstance(payload, dict) else {}
    returned_id = _clean(back.get("id") or back.get("_id"))
    if returned_id != contact_id:
        raise GroupError("Convert and Flow contact read-back did not match %s" % contact_id)
    returned_location = _clean(back.get("locationId"))
    if returned_location and returned_location != resolved_location:
        raise GroupError("the contact belongs to another location; refusing")
    return contact_id


# ---------------------------------------------------------------------------
# event handlers (card steps 1, 4, 8)
# ---------------------------------------------------------------------------

def _handle_group_start(db_path, job, group, now):
    state = _clean(group.get("state")) or STATE_OPEN
    if state == STATE_STARTED or _clean(group.get("cast_frozen_at")):
        return {"action": "already_started", "started": False, "group_state": state,
                "cast_frozen_at": _clean(group.get("cast_frozen_at")) or None}
    if state != STATE_OPEN:
        return {"action": "refused", "started": False, "group_state": state,
                "reason": "the roundtable group is %s" % state}
    job_id = _clean(group.get("job_id"))
    guests = _guest_speakers(db_path, job_id)
    invitations = _read_invitations(db_path, job_id)
    ready, _missed, _finished = _plan_cast(guests, invitations)
    required = _required_ready_guests(group)
    if len(ready) < required:
        return {"action": "refused", "started": False, "ready_count": len(ready),
                "min_guests": required,
                "reason": "Start now needs at least %d ready guests; %d ready"
                          % (required, len(ready))}
    return _start_group(db_path, job, group, guests, invitations, now, "host_start_now")


def _handle_group_extend(db_path, group, payload, now):
    state = _clean(group.get("state")) or STATE_OPEN
    if state != STATE_OPEN:
        return {"action": "refused", "extended": False,
                "reason": "the roundtable group is %s and its deadline cannot be extended" % state}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    current = _parse_ts(group.get("deadline_at"))
    raw_deadline = _clean(data.get("deadline_at") or data.get("deadline"))
    raw_hours = data.get("extend_hours", data.get("hours"))
    extended_hours = None
    if raw_deadline:
        new_deadline = _parse_ts(raw_deadline)
        if new_deadline is None:
            raise UsageError("group_extend deadline is not a valid UTC timestamp")
        if new_deadline <= now:
            raise UsageError("group_extend deadline must be in the future")
        if current is not None and new_deadline <= current:
            raise UsageError("group_extend deadline must move later than %s" % _iso(current))
    else:
        if raw_hours is None:
            hours = _roundtable_deadline_hours()
        else:
            try:
                hours = float(raw_hours)
            except (TypeError, ValueError):
                raise UsageError("group_extend extend_hours is not a number")
            if not math.isfinite(hours) or hours <= 0:
                raise UsageError("group_extend extend_hours must be greater than zero")
        base = current if (current is not None and current > now) else now
        new_deadline = base + timedelta(hours=hours)
        extended_hours = hours
    _write_state(db_path, [
        "group", "set",
        "--group-id", _clean(group.get("group_id")),
        "--deadline-at", _iso(new_deadline),
    ], "group set")
    return {
        "action": "extended",
        "extended": True,
        "group_state": state,
        "old_deadline_at": _clean(group.get("deadline_at")) or None,
        "new_deadline_at": _iso(new_deadline),
        "extended_hours": extended_hours,
    }


def _handle_group_close(db_path, group, now):
    group_id = _clean(group.get("group_id"))
    job_id = _clean(group.get("job_id"))
    state = _clean(group.get("state")) or STATE_OPEN
    if state == STATE_CLOSED:
        return {"action": "already_closed", "closed": False, "group_state": STATE_CLOSED,
                "released_reservations": 0}
    permission_ids = _reserved_permission_ids(db_path, job_id)
    released = 0
    for permission_id in permission_ids:
        out = _write_state(db_path, [
            "permission", "release",
            "--permission-id", permission_id,
            "--job-id", job_id,
        ], "permission release")
        released += _int_or(out.get("released"), 0)
    _write_state(db_path, [
        "group", "set",
        "--group-id", group_id,
        "--state", STATE_CLOSED,
    ], "group set")
    return {"action": "closed", "closed": True, "group_state": STATE_CLOSED,
            "closed_at": _iso(now),
            "released_reservations": released,
            "permission_ids_released": permission_ids}


def _normalize_phone(value):
    text = _clean(value)
    if not text:
        return ""
    return re.sub(r"[\s().\-]", "", text)


def _invite_guest(db_path, job_id, contact_id):
    """Make the invitation for one guest with guest_invite.py create. When an
    earlier try already made an invitation row but never delivered it, resend
    sends that invitation again (guest_invite.py resend)."""
    invitations = [inv for inv in _read_invitations(db_path, job_id)
                   if _clean(inv.get("contact_id")) == contact_id]
    latest = invitations[0] if invitations else None
    latest_state = _clean(latest.get("state")) if latest else ""
    if latest is not None and latest_state in ("sent", "opened", "finished"):
        return {"invitation_id": _clean(latest.get("invitation_id")),
                "state": latest_state, "sent_now": False, "refusal": ""}
    if latest is not None and latest_state == "created":
        argv = ["resend", "--invitation-id", _clean(latest.get("invitation_id"))]
    else:
        argv = ["create", "--job-id", job_id, "--contact-id", contact_id,
                "--purpose", GUEST_ADDED_PURPOSE]
    env = dict(os.environ)
    env["PODCAST_DB_PATH"] = db_path
    rc, payload, detail = _run_script("guest_invite.py", argv, env=env)
    payload = payload if isinstance(payload, dict) else {}
    if rc == 0:
        return {"invitation_id": _clean(payload.get("invitation_id")),
                "state": _clean(payload.get("status")) or "sent",
                "sent_now": True, "refusal": ""}
    if rc == 2:
        refusal = _clean(payload.get("reason")) or detail or "refused by a pre-send check"
        return {"invitation_id": "", "state": "refused", "sent_now": False,
                "refusal": refusal}
    raise GroupError("guest_invite.py %s failed: %s"
                     % (argv[0], detail or "exit %d" % rc))


def _handle_guest_added(db_path, job, group, payload):
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    display_name = _clean(data.get("display_name") or data.get("name"))
    email = _clean(data.get("email"))
    phone = _normalize_phone(data.get("phone"))
    contact_id = _clean(data.get("contact_id") or payload.get("contact_id"))
    if not display_name:
        raise UsageError("guest_added needs the guest display name")
    if len(display_name) > 120:
        raise UsageError("guest_added display name is too long")
    if email and not EMAIL_RE.match(email):
        raise UsageError("guest_added email is not valid")
    if phone and not PHONE_RE.match(phone):
        raise UsageError("guest_added mobile number is not valid")
    if not contact_id and not email and not phone:
        raise UsageError("guest_added needs the guest email or mobile number")
    job_id = _clean(group.get("job_id"))
    state = _clean(group.get("state")) or STATE_OPEN
    if state != STATE_OPEN:
        return {"action": "refused", "guest_added": False,
                "reason": "the roundtable group is %s" % state}
    guests = _guest_speakers(db_path, job_id)
    max_guests = _positive_int(group.get("max_guests"))
    existing = None
    for speaker in guests:
        if contact_id and _clean(speaker.get("contact_id")) == contact_id:
            existing = speaker
            break
    if existing is None and max_guests and len(guests) >= max_guests:
        # The full-table refusal happens before the Convert and Flow contact
        # write, so a refused guest never leaves an orphan contact behind.
        return {"action": "refused", "guest_added": False,
                "contact_id": contact_id or None, "max_guests": max_guests,
                "reason": "the roundtable already holds the most guests it can have (%d)"
                          % max_guests}
    if not contact_id:
        contact_id = _upsert_contact(job, display_name, email, phone)
        for speaker in guests:
            if _clean(speaker.get("contact_id")) == contact_id:
                existing = speaker
                break
    speaker_id = _clean(existing.get("speaker_id")) if existing else ""
    if not speaker_id:
        out = _write_state(db_path, [
            "speaker", "add",
            "--job-id", job_id,
            "--contact-id", contact_id,
            "--role", "guest",
            "--display-name", display_name,
        ], "speaker add")
        speaker_id = _clean(out.get("speaker_id"))
        if not speaker_id:
            raise GroupError("podcast_state.py speaker add returned no speaker_id")
    invite = _invite_guest(db_path, job_id, contact_id)
    if invite.get("refusal"):
        return {"action": "refused", "guest_added": False, "contact_id": contact_id,
                "speaker_id": speaker_id,
                "reason": "guest_invite.py refused: %s" % invite["refusal"]}
    return {
        "action": "guest_added" if invite.get("sent_now") else "already_invited",
        "guest_added": invite.get("sent_now") is True,
        "speaker_id": speaker_id,
        "contact_id": contact_id,
        "display_name": display_name,
        "invitation_id": invite.get("invitation_id"),
        "invitation_state": invite.get("state"),
    }


def _load_payload(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
    except OSError as exc:
        raise UsageError("event payload unreadable: %s" % type(exc).__name__)
    except ValueError:
        raise UsageError("event payload is not JSON")
    if not isinstance(obj, dict):
        raise UsageError("event payload is not a JSON object")
    return obj


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def cmd_event(args):
    payload = _load_payload(args.payload)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    event_name = _clean(payload.get("event"))
    if event_name not in GROUP_EVENTS:
        raise UsageError("unknown group event: %s" % (event_name or "missing"))
    job_id = _clean(payload.get("job_id") or data.get("job_id"))
    if not job_id:
        raise UsageError("group event has no job_id")
    db_path = _resolve_db_path(args.db_path)
    job = _read_job(db_path, job_id)
    if job is None:
        raise GroupError("job not found: %s" % job_id)
    group = _read_group(db_path, job_id)
    if group is None:
        raise GroupError("no roundtable group for job %s" % job_id)
    now = _now()
    if event_name == "group_start":
        extra = _handle_group_start(db_path, job, group, now)
    elif event_name == "group_extend":
        extra = _handle_group_extend(db_path, group, payload, now)
    elif event_name == "group_close":
        extra = _handle_group_close(db_path, group, now)
    else:
        extra = _handle_guest_added(db_path, job, group, payload)
    out = {"ok": True, "event": event_name, "job_id": job_id,
           "group_id": _clean(group.get("group_id")), "now": _iso(now)}
    out.update(extra)
    _emit(out)
    return EXIT_OK


def _check_one(db_path, job_id, now):
    """Apply the start rules for one job. Returns (exit code, result object)."""
    job = _read_job(db_path, job_id)
    if job is None:
        raise GroupError("job not found: %s" % job_id)
    group = _read_group(db_path, job_id)
    if group is None:
        raise GroupError("no roundtable group for job %s" % job_id)
    state = _clean(group.get("state")) or STATE_OPEN
    out = {"ok": True, "job_id": _clean(job.get("job_id")),
           "group_id": _clean(group.get("group_id")), "now": _iso(now),
           "group_state": state}
    if state == STATE_STARTED or _clean(group.get("cast_frozen_at")):
        out.update(status="started", started=False, action="already_started",
                   cast_frozen_at=_clean(group.get("cast_frozen_at")) or None)
        return EXIT_OK, out
    if state == STATE_CLOSED:
        out.update(status="closed", started=False, action="already_closed")
        return EXIT_OK, out
    guests = _guest_speakers(db_path, job_id)
    invitations = _read_invitations(db_path, job_id)
    ready, missed, finished = _plan_cast(guests, invitations)
    min_guests = _required_ready_guests(group)
    deadline = _parse_ts(group.get("deadline_at"))
    deadline_passed = deadline is not None and deadline <= now
    all_ready = bool(guests) and len(ready) == len(guests)
    out.update(
        min_guests=min_guests,
        max_guests=_positive_int(group.get("max_guests")),
        deadline_at=_clean(group.get("deadline_at")) or None,
        deadline_passed=deadline_passed,
        guest_count=len(guests),
        ready_count=len(ready),
        included=[_cast_entry(i, sp, finished) for i, sp in enumerate(ready, start=1)],
        missed=[_missed_entry(sp) for sp in missed],
    )
    if len(ready) >= min_guests and (all_ready or deadline_passed):
        reason = "all_guests_ready" if all_ready else "deadline_reached_with_min_guests_ready"
        started = _start_group(db_path, job, group, guests, invitations, now, reason)
        out.update(started)
        started_ok = bool(started.get("started")) or started.get("action") == "already_started"
        out["status"] = STATE_STARTED if started_ok else "waiting"
        return (EXIT_OK if started_ok else EXIT_ERROR), out
    if deadline_passed:
        case = _open_host_case(db_path, job, len(ready), len(guests), min_guests)
        out.update(status="host_choice_needed", started=False,
                   action="case_opened" if case.get("opened") else "case_failed",
                   case=case)
        return (EXIT_OK if case.get("opened") else EXIT_ERROR), out
    out.update(status="waiting", started=False, action="waiting")
    return EXIT_OK, out


def _waiting_job_ids(db_path):
    """Every job that holds a roundtable group, in job id order."""
    try:
        rows = _rows(db_path, "SELECT DISTINCT job_id FROM podcast_groups ORDER BY job_id")
    except GroupError as exc:
        # An older database without the groups table has no waiting Roundtable.
        if "no such table" in str(exc):
            return []
        raise
    return [_clean(r.get("job_id")) for r in rows if _clean(r.get("job_id"))]


def _check_waiting(db_path, now):
    """Check every waiting Roundtable (group open, cast not frozen). Safe to
    repeat: a started group is skipped on the next pass, and journey.py case
    open reuses the open host-choice case instead of opening another one."""
    results, failed = [], []
    for job_id in _waiting_job_ids(db_path):
        group = _read_group(db_path, job_id)
        if group is None:
            continue
        state = _clean(group.get("state")) or STATE_OPEN
        if state != STATE_OPEN or _clean(group.get("cast_frozen_at")):
            continue
        try:
            rc, result = _check_one(db_path, job_id, now)
        except GroupError as exc:
            failed.append({"job_id": job_id, "error": _short(str(exc))})
            continue
        results.append(result)
        if rc != EXIT_OK:
            failed.append({
                "job_id": job_id,
                "error": _short(result.get("reason") or result.get("action")
                                or "check failed"),
            })
    out = {"ok": not failed, "command": "check_waiting", "now": _iso(now),
           "waiting_count": len(results), "failed_count": len(failed),
           "checked": results, "failed": failed}
    _emit(out)
    return EXIT_OK if not failed else EXIT_ERROR


def cmd_check(args):
    db_path = _resolve_db_path(args.db_path)
    now = _now()
    if args.waiting:
        if args.job_id:
            raise UsageError("choose one of --job-id or --waiting")
        return _check_waiting(db_path, now)
    if not args.job_id:
        raise UsageError("check needs --job-id or --waiting")
    rc, out = _check_one(db_path, args.job_id, now)
    _emit(out)
    return rc


def cmd_preview(args):
    db_path = _resolve_db_path(args.db_path)
    job = _read_job(db_path, args.job_id)
    if job is None:
        raise GroupError("job not found: %s" % args.job_id)
    group = _read_group(db_path, args.job_id)
    if group is None:
        raise GroupError("no roundtable group for job %s" % args.job_id)
    now = _now()
    state = _clean(group.get("state")) or STATE_OPEN
    guests = _guest_speakers(db_path, args.job_id)
    invitations = _read_invitations(db_path, args.job_id)
    ready, missed, finished = _plan_cast(guests, invitations)
    frozen = state == STATE_STARTED or bool(_clean(group.get("cast_frozen_at")))
    if frozen:
        included_rows = sorted(
            [sp for sp in guests if _truthy(sp.get("included"))],
            key=lambda sp: (_int_or(sp.get("speaker_index"), 0),
                            _clean(sp.get("speaker_id"))),
        )
        missed_rows = [sp for sp in guests if not _truthy(sp.get("included"))]
        included = [_cast_entry(_int_or(sp.get("speaker_index"), 0), sp, finished)
                    for sp in included_rows]
        missed_out = [_missed_entry(sp, "not in the frozen cast") for sp in missed_rows]
    else:
        included = [_cast_entry(i, sp, finished) for i, sp in enumerate(ready, start=1)]
        missed_out = [_missed_entry(sp) for sp in missed]
    min_guests = _required_ready_guests(group)
    deadline = _parse_ts(group.get("deadline_at"))
    out = {
        "ok": True,
        "job_id": _clean(job.get("job_id")),
        "group_id": _clean(group.get("group_id")),
        "product": _clean(job.get("product")) or PRODUCT,
        "product_display_name": PRODUCT_DISPLAY_NAME,
        "group_state": state,
        "cast_frozen_at": _clean(group.get("cast_frozen_at")) or None,
        "deadline_at": _clean(group.get("deadline_at")) or None,
        "deadline_passed": deadline is not None and deadline <= now,
        "min_guests": min_guests,
        "max_guests": _positive_int(group.get("max_guests")),
        "guest_count": len(guests),
        "ready_count": len(ready),
        "can_start": (state == STATE_OPEN and not frozen
                      and len(ready) >= min_guests),
        "included": included,
        "missed": missed_out,
        "now": _iso(now),
    }
    _emit(out)
    return EXIT_OK


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser():
    parser = argparse.ArgumentParser(
        prog="group_record.py",
        description="Roundtable group rules for the Podcast Production Engine (SPEC F32).")
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("event", help="handle one group event file")
    ev.add_argument("--payload", required=True, help="group event JSON file")
    ev.set_defaults(func=cmd_event)
    ck = sub.add_parser("check", help="apply the Roundtable start rules for one job")
    ck.add_argument("--job-id", default=None)
    ck.add_argument("--waiting", action="store_true",
                    help="check every waiting roundtable group (open, cast not frozen)")
    ck.set_defaults(func=cmd_check)
    pv = sub.add_parser("preview", help="show who would be included and who would miss the recording")
    pv.add_argument("--job-id", required=True)
    pv.set_defaults(func=cmd_preview)
    return parser


def main(argv=None):
    if _running_as_root():
        _emit({"ok": False, "error": "refuses to run as root"})
        return EXIT_ROOT
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except UsageError as exc:
        _emit({"ok": False, "error": _short(str(exc))})
        return EXIT_USAGE
    except ConfigError as exc:
        _emit({"ok": False, "error": _short(str(exc))})
        return EXIT_CONFIG
    except GroupError as exc:
        _emit({"ok": False, "error": _short(str(exc))})
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
