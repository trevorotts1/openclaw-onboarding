#!/usr/bin/env python3
# =============================================================================
# PODCAST PRODUCTION ENGINE (Skill 58) :: JOB EVENTS (F42, F30)
# -----------------------------------------------------------------------------
# The event door's worker. An event is a JSON object made by a sender:
#   {"source": "podcast-event", "event_id": "...", "event": "delivery_sent",
#    "at": "ISO time", "job_id": "...", "contact_id": "...",
#    "invitation_id": "...", "data": {...}}
# The intake handler saves the event first as events/<event_id>.json in the
# events folder beside the job database (same folder this script resolves from
# podcast_state.resolve_db_path), then runs:
#   job_events.py handle --payload <that file>
# sweep handles every event file left in the events folder, oldest first.
#
# Lifecycle for one event file:
#   success            -> move to events/done/
#   handler failure    -> leave in place, tries + 1 beside it; on the 5th
#                         failure move to events/failed/ and open a case
#   unreadable json    -> one failed try, left in place: a half-written file
#                         finishes writing and a later sweep picks it up
#   script missing     -> leave in place untouched (a later run handles it)
#   unknown event name -> move to events/unknown/
#   invalid event      -> move to events/unknown/
#
# Concurrency and idempotency: a terminal copy in done/, failed/ or unknown/
# is the claim; nothing is handled twice for the same event_id. The event file
# is held under fcntl.flock LOCK_EX|LOCK_NB for the whole handling, so a
# concurrent sweep or a second handle call sees busy and does nothing. The
# kernel releases the lock when the process exits, so a crash leaves no stale
# claim file behind.
#
# Wave 4 guest events (F30), added in the same style as the wave 2 handlers:
#   voice_uploaded          guest_sample_store.py put --invitation-id <id>.
#                           A sound check failure sets the speaker's sample_state
#                           to failed and saves the guest message for the guest
#                           page. A cloud outage leaves the speaker uploaded and
#                           saves the upload_failed state for the guest page, so
#                           it can offer Retry upload. When every included guest
#                           on the job is ready, the gate waiting_voice is cleared.
#   answers_saved           sets the speaker's answers_state to saved.
#   interview_finished      sets the Convert and Flow contact field
#                           podcast_guest_voice_state to ready first (so the
#                           reminders stop), then sets answers_state and the
#                           invitation state to finished. A failed contact
#                           update records no finished state and retries.
#   voice_delete_requested  delete_guest_samples.py --request --contact-id <id>.
#                           A request that names a sample_id removes only that
#                           recording; a request asking for everything (all or
#                           scope all) or naming no sample removes all of the
#                           contact's recordings.
#   invite_resend_requested guest_invite.py resend --invitation-id <id>
#                           --guest-requested (the guest tapped Send it again:
#                           the 20 hour reminder gap is skipped; at most one
#                           guest-requested resend every 5 minutes).
#   mic_refused             guest phone refused the microphone. Records journey
#                           evidence with proof mic_permission_refused through
#                           journey.py record. The same guest, screen and day
#                           counts once; the episode state never changes.
#   group_* and guest_added group_record.py event --payload <file>, when that
#                           script exists; otherwise the event stays in place.
#   roundtable_start        group_record.py form --payload <file>: the host's
#                           Start a Roundtable form. While Roundtable is off the
#                           result is waiting and the event stays in place for
#                           the next sweep; nothing is sent.
# Every podcast database write goes through a podcast_state.py command (CLI,
# explicit --db-path). This file only reads the database, read-only, to resolve
# ids and to check the gate. Each event is still handled once by the F42 claim.
#
# This script never messages a guest and never writes the database itself.
# It runs the scripts named in HANDLERS, the wave 4 guest handlers, and the
# podcast_state.py commands. It refuses to run as root.
# Stdlib only: argparse, fcntl, json, os, re, sqlite3, subprocess, sys, time,
# urllib.
#
# EXIT CODES:
#   0  result produced (handle: handled, deferred, unknown, invalid, duplicate,
#      busy, or a failed attempt with tries recorded; sweep: finished)
#   2  payload outside the events folder, missing, or unreadable; argparse
#      usage errors
#   3  root refusal
# =============================================================================
"""Podcast Engine job event dispatcher (Skill 58, F42, F30)."""

import argparse
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS_DIR)
import podcast_state  # noqa: E402

EXIT_OK = 0
EXIT_ERROR = 2
EXIT_USAGE = 3

EVENT_SOURCE = "podcast-event"
EVENT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

TERMINAL_DIRS = ("done", "failed", "unknown")

# F42 card step 7: after five failed tries the event moves to events/failed/
# and a case is opened. The card names this number; it is not in the timing
# table, so it lives here as a named constant.
MAX_TRIES = 5
CASE_OPEN_KIND = "event_failed"

# Wave 2 handlers: (script in this scripts folder, argv tail, label).
# "{file}" is replaced with the event file path.
HANDLERS = {
    "delivery_sent": ("delivery_tracker.py", ["record", "--payload", "{file}"],
                      "delivery_tracker.py record"),
    "recover_requested": ("journey.py", ["recover", "--payload", "{file}"],
                          "journey.py recover"),
    "case_acknowledged": ("journey.py", ["case", "ack", "--payload", "{file}"],
                          "journey.py case ack"),
    "monitor_tick": ("podcast_monitor.py", ["run"], "podcast_monitor.py run"),
}


def _short(text, limit=240):
    """One clean line, bounded, for a result field."""
    return " ".join(str(text or "").split())[:limit]


def _tries_path(event_path):
    """The tries count is kept beside the event file."""
    return event_path + ".tries"


def _read_tries(event_path):
    try:
        with open(_tries_path(event_path), "r", encoding="utf-8") as f:
            value = f.read().strip()
        return max(0, int(value)) if value else 0
    except (OSError, ValueError):
        return 0


def _write_tries(event_path, count):
    path = _tries_path(event_path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("%d\n" % count)
    os.replace(tmp, path)


def _remove_tries(event_path):
    try:
        os.remove(_tries_path(event_path))
    except OSError:
        pass


def _terminal_location(events_dir, name):
    """Return done/failed/unknown when a terminal copy of name already exists."""
    for sub in TERMINAL_DIRS:
        if os.path.isfile(os.path.join(events_dir, sub, name)):
            return sub
    return None


def _move(events_dir, src, sub, name):
    """Move an event file into a terminal folder without overwriting.

    events_dir is already a real path; a symlinked terminal folder is refused
    so a move can never land outside the events folder.
    """
    dest_dir = os.path.join(events_dir, sub)
    try:
        os.makedirs(dest_dir, mode=0o700, exist_ok=True)
    except OSError:
        return None
    if os.path.realpath(dest_dir) != dest_dir:
        return None
    dest = os.path.join(dest_dir, name)
    if os.path.exists(dest):
        return None
    try:
        os.rename(src, dest)
    except OSError:
        return None
    return dest


def _classify(events_real, payload_arg):
    """Return (where, basename) for the payload path.

    where is root, a terminal folder name, or outside. Anything outside the
    events folder is refused, so a sender-made path can never escape it.
    """
    real = os.path.realpath(os.path.abspath(payload_arg))
    try:
        if os.path.commonpath([events_real, real]) != events_real:
            return "outside", None
    except ValueError:
        return "outside", None
    parts = os.path.relpath(real, events_real).split(os.sep)
    if len(parts) == 1:
        return "root", parts[0]
    if len(parts) == 2 and parts[0] in TERMINAL_DIRS:
        return parts[0], parts[1]
    return "outside", None


def _same_file(fd, path):
    try:
        st = os.stat(path)
    except OSError:
        return False
    fst = os.fstat(fd)
    return (st.st_dev, st.st_ino) == (fst.st_dev, fst.st_ino)


def _read_fd(fd):
    os.lseek(fd, 0, os.SEEK_SET)
    chunks = []
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _opt_str(value):
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _validate_event(obj, name):
    """Check the shared event shape. Returns (event, problems)."""
    if not isinstance(obj, dict):
        return None, ["not_object"]
    problems = []
    if obj.get("source") != EVENT_SOURCE:
        problems.append("source")
    event_id = obj.get("event_id")
    if not isinstance(event_id, str) or EVENT_ID_RE.fullmatch(event_id) is None:
        problems.append("event_id")
    event_name = obj.get("event")
    if not isinstance(event_name, str) or not event_name.strip():
        problems.append("event")
    at = obj.get("at")
    if not isinstance(at, str) or not at.strip():
        problems.append("at")
    if event_name == MIC_REFUSED:
        screen = obj.get("screen")
        if screen is None and isinstance(obj.get("data"), dict):
            screen = obj["data"].get("screen")
        if screen not in MIC_SCREENS:
            problems.append("screen")
    if not problems and name != event_id + ".json":
        problems.append("filename_event_id_mismatch")
    if problems:
        return None, problems
    return {
        "event": event_name,
        "event_id": event_id,
        "at": at,
        "job_id": _opt_str(obj.get("job_id")),
        "contact_id": _opt_str(obj.get("contact_id")),
        "invitation_id": _opt_str(obj.get("invitation_id")),
        "data": obj.get("data") if isinstance(obj.get("data"), dict) else {},
    }, []


def _open_case(event, tries, error):
    """Open a case for an event that used up its five tries."""
    journey = os.path.join(SCRIPTS_DIR, "journey.py")
    if not os.path.isfile(journey):
        return {"ok": False, "reason": "script_missing"}
    evidence = "event %s failed %d tries: %s" % (event["event"], tries,
                                                 error or "handler failed")
    argv = [sys.executable or "python3", journey, "case", "open",
            "--kind", CASE_OPEN_KIND]
    if event.get("job_id"):
        argv.extend(["--job-id", event["job_id"]])
    if event.get("contact_id"):
        argv.extend(["--contact-id", event["contact_id"]])
    argv.extend(["--evidence", _short(evidence, 300)])
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
    except OSError as exc:
        return {"ok": False, "reason": "spawn_failed", "error": _short(str(exc), 120)}
    return {"ok": proc.returncode == 0, "exit_code": proc.returncode}


def _run_handler(payload_path, event):
    """Run the wave 2 handler for this event. Returns (exit_code, error_text)."""
    script, tail, _label = HANDLERS[event["event"]]
    script_path = os.path.join(SCRIPTS_DIR, script)
    argv = [sys.executable or "python3", script_path]
    argv.extend(arg.replace("{file}", payload_path) for arg in tail)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
    except OSError as exc:
        return 127, str(exc)
    return proc.returncode, (proc.stderr or proc.stdout or "")


def _record_failure(events_real, path, name, event, result, err_text, rc=None):
    """Count one failed try; on the fifth try move to failed/ and open a case."""
    if rc is not None:
        result["exit_code"] = rc
    tries = _read_tries(path) + 1
    try:
        _write_tries(path, tries)
    except OSError as exc:
        err_text = "%s ; tries write failed: %s" % (err_text, exc)
    result.update(ok=False, status="failed", tries=tries,
                  error=_short(err_text, 240))
    if tries >= MAX_TRIES:
        moved = _move(events_real, path, "failed", name)
        if moved:
            result["moved_to"] = "failed"
            # Keep the tries count beside the event where it now lives.
            side = _tries_path(path)
            if os.path.isfile(side):
                try:
                    os.rename(side, _tries_path(os.path.join(events_real, "failed", name)))
                except OSError:
                    pass
            if event is None:
                event = {"event": name, "job_id": None, "contact_id": None}
            result["case_open"] = _open_case(event, tries, result["error"])
        else:
            result["error"] = _short(
                "%s ; move to events/failed failed" % result["error"], 240)
    return result, EXIT_OK


# ---------------------------------------------------------------------------
# Wave 4 guest handlers (F30)
# ---------------------------------------------------------------------------

# Fixed names from the wave 4 shared table (SPEC section 8, Wave 4).
VOICE_UPLOADED = "voice_uploaded"
ANSWERS_SAVED = "answers_saved"
INTERVIEW_FINISHED = "interview_finished"
VOICE_DELETE_REQUESTED = "voice_delete_requested"
INVITE_RESEND_REQUESTED = "invite_resend_requested"
GUEST_ADDED = "guest_added"
GROUP_EVENT_PREFIX = "group_"
ROUNDTABLE_START = "roundtable_start"
MIC_REFUSED = "mic_refused"

GATE_WAITING_VOICE = "waiting_voice"
GUEST_VOICE_STATUS_DIR = "guest-voice-status"

# mic_refused (audit fix): the guest phone refused the microphone on the
# voice page or an answer screen. The refusal is journey evidence only: no
# job, gate, speaker or invitation row changes. Handoff 6 is the guest voice
# and audio handoff; the waiting_on_person guest row adds no production time.
MIC_SCREENS = ("voice", "answer")
MIC_PROOF = "mic_permission_refused"
MIC_HANDOFF = 6
MIC_ROW_STATE = "waiting_on_person"
MIC_ROW_OWNER = "guest"
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")

# Guest handlers that run one sibling script, in the wave 2 handler style.
# "{contact_id}" and "{invitation_id}" are replaced from the event.
VOICE_UPLOADED_HANDLER = ("guest_sample_store.py",
                          ["put", "--invitation-id", "{invitation_id}"],
                          "guest_sample_store.py put")
GROUP_RECORD_HANDLER = ("group_record.py", ["event", "--payload", "{file}"],
                        "group_record.py event")
GUEST_SCRIPT_HANDLERS = {
    VOICE_DELETE_REQUESTED: ("delete_guest_samples.py",
                             ["--request", "--contact-id", "{contact_id}"],
                             "delete_guest_samples.py --request"),
    INVITE_RESEND_REQUESTED: ("guest_invite.py",
                              ["resend", "--invitation-id", "{invitation_id}",
                               "--guest-requested"],
                              "guest_invite.py resend"),
}

# Convert and Flow contact field that stops the reminder workflow.
GHL_BASE = "https://services.leadconnectorhq.com"
GHL_VERSION = "v3"
GHL_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
GHL_CONTACT_FIELD = "podcast_guest_voice_state"
GHL_CONTACT_FIELD_VALUE = "ready"


def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _event_data(event):
    data = event.get("data")
    return data if isinstance(data, dict) else {}


def _event_value(event, key):
    """Read one id from the event top level, then from its data object."""
    value = event.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    value = _event_data(event).get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _db_query(db_path, sql, params=()):
    """Read-only query on the job database. Returns [] when absent or unreadable."""
    if not db_path or not os.path.isfile(db_path):
        return []
    conn = None
    try:
        conn = sqlite3.connect(db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    finally:
        if conn is not None:
            conn.close()


def _invitation_row(db_path, invitation_id):
    if not invitation_id:
        return None
    rows = _db_query(
        db_path,
        "SELECT invitation_id, job_id, contact_id, state FROM podcast_invitations "
        "WHERE invitation_id = ?", (invitation_id,))
    return dict(rows[0]) if rows else None


def _job_row(db_path, job_id):
    if not job_id:
        return None
    rows = _db_query(
        db_path,
        "SELECT job_id, client_id, location_id, contact_id, invitation_id, gate, "
        "submission_fingerprint FROM podcast_jobs WHERE job_id = ?", (job_id,))
    return dict(rows[0]) if rows else None


def _speakers_for_job(db_path, job_id):
    """Read one job's speakers through the podcast_state.py command.
    Returns the speaker rows, or None when the command itself failed."""
    if not job_id:
        return None
    rc, out, _err = _state_cmd(db_path, ["speaker", "list", "--job-id", job_id])
    if rc != 0:
        return None
    for obj in _json_dicts(out):
        rows = obj.get("speakers")
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return None


def _guest_speaker(db_path, job_id, contact_id):
    """The guest speaker row for this job and contact, or None."""
    if not job_id or not contact_id:
        return None
    for row in _speakers_for_job(db_path, job_id) or []:
        if (_opt_str(row.get("contact_id")) == contact_id
                and row.get("role") == "guest"):
            return row
    return None


def _ensure_guest_speaker(db_path, job_id, contact_id):
    """Return (guest speaker row, error) for this job and contact.

    A Duo guest has no speaker row until their first guest event. When the row
    is missing and the contact belongs to the job (the job's own contact, or a
    contact the job holds an invitation for), the row is created once through
    podcast_state.py speaker add. A contact that does not belong to the job
    never gets one.
    """
    speakers = _speakers_for_job(db_path, job_id)
    if speakers is None:
        return None, "podcast_state.py speaker list failed"
    for row in speakers:
        if (_opt_str(row.get("contact_id")) == contact_id
                and row.get("role") == "guest"
                and _opt_str(row.get("speaker_id"))):
            return row, None
    job = _job_row(db_path, job_id)
    if job is None:
        return None, "job not found; no guest speaker row was created"
    if _opt_str(job.get("contact_id")) != contact_id:
        invited = _db_query(
            db_path,
            "SELECT invitation_id FROM podcast_invitations "
            "WHERE job_id = ? AND contact_id = ? LIMIT 1",
            (job_id, contact_id))
        if not invited:
            return None, ("contact does not belong to this job; no guest "
                          "speaker row was created")
    rc, out, err = _state_cmd(db_path, [
        "speaker", "add", "--job-id", job_id, "--contact-id", contact_id,
        "--role", "guest"])
    if rc != 0:
        return None, ("podcast_state.py speaker add failed (exit %s): %s"
                      % (rc, _short(err or out, 160)))
    for obj in _json_dicts(out):
        if _opt_str(obj.get("speaker_id")):
            return obj, None
    return None, "podcast_state.py speaker add returned no speaker_id"


def _resolve_ids(db_path, event):
    """(job_id, contact_id, invitation_id) for an event, filled from the
    invitation row when the sender left one out. Never invents a value."""
    job_id = _event_value(event, "job_id")
    contact_id = _event_value(event, "contact_id")
    invitation_id = _event_value(event, "invitation_id")
    inv = _invitation_row(db_path, invitation_id)
    if inv is not None:
        job_id = job_id or _opt_str(inv.get("job_id"))
        contact_id = contact_id or _opt_str(inv.get("contact_id"))
    if invitation_id is None and contact_id:
        if job_id:
            rows = _db_query(
                db_path,
                "SELECT invitation_id, job_id FROM podcast_invitations "
                "WHERE job_id = ? AND contact_id = ? "
                "ORDER BY created_at DESC, invitation_id DESC LIMIT 1",
                (job_id, contact_id))
        else:
            rows = _db_query(
                db_path,
                "SELECT invitation_id, job_id FROM podcast_invitations "
                "WHERE contact_id = ? "
                "ORDER BY created_at DESC, invitation_id DESC LIMIT 1",
                (contact_id,))
        if rows:
            invitation_id = _opt_str(rows[0]["invitation_id"])
            job_id = job_id or _opt_str(rows[0]["job_id"])
    return job_id, contact_id, invitation_id


def _fill_args(tail, values):
    out = []
    for arg in tail:
        for key, value in values.items():
            arg = arg.replace("{%s}" % key, value if value else "")
        out.append(arg)
    return out


def _delete_scope_args(event):
    """The recording a delete request was made for. A request that names a
    sample_id removes only that recording; a request that asks for everything
    (all, everything, or scope all) or names no sample keeps the contact-wide
    request."""
    sample_id = _event_value(event, "sample_id")
    if not sample_id:
        return []
    data = _event_data(event)
    if _truthy(data.get("all")) or _truthy(data.get("everything")):
        return []
    scope = data.get("scope")
    if isinstance(scope, str) and scope.strip().lower() in ("all", "everything"):
        return []
    return ["--sample-id", sample_id]


def _run_capture(script, args):
    """Run one sibling script. Returns (exit_code, stdout, stderr)."""
    script_path = os.path.join(SCRIPTS_DIR, script)
    argv = [sys.executable or "python3", script_path] + list(args)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
    except OSError as exc:
        return 127, "", str(exc)
    return proc.returncode, (proc.stdout or ""), (proc.stderr or "")


def _state_cmd(db_path, tail):
    """Run one podcast_state.py command with the explicit database path."""
    writer = os.path.join(SCRIPTS_DIR, "podcast_state.py")
    if not os.path.isfile(writer):
        return 127, "", "podcast_state.py is missing from the build"
    argv = [sys.executable or "python3", writer, "--db-path", db_path,
            "--json"] + list(tail)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
    except OSError as exc:
        return 127, "", str(exc)
    return proc.returncode, (proc.stdout or ""), (proc.stderr or "")


def _set_speaker_state(db_path, speaker_id, flag, value):
    return _state_cmd(db_path, ["speaker", "set", "--speaker-id", speaker_id,
                                flag, value])


def _set_invitation_state(db_path, invitation_id, state):
    return _state_cmd(db_path, ["invitation", "set", "--invitation-id",
                                invitation_id, "--state", state])


def _clear_gate(db_path, job_id):
    return _state_cmd(db_path, ["gate", "clear", "--job-id", job_id])


def _json_dicts(text):
    """Yield every JSON object found in text, in order."""
    text = text or ""
    decoder = json.JSONDecoder()
    index = 0
    while index < len(text):
        pos = text.find("{", index)
        if pos < 0:
            return
        try:
            obj, end = decoder.raw_decode(text, pos)
        except ValueError:
            index = pos + 1
            continue
        if isinstance(obj, dict):
            yield obj
        index = end


def _find_guest_message(node):
    """The voice_sound_check failure object, found at any depth, else None."""
    if isinstance(node, dict):
        message = node.get("guest_message")
        if isinstance(message, str) and message.strip():
            return node
        for value in node.values():
            found = _find_guest_message(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_guest_message(value)
            if found is not None:
                return found
    return None


def _sound_check_failure(text):
    """The voice_sound_check failure object when the output holds a guest
    message, else None."""
    for obj in _json_dicts(text):
        found = _find_guest_message(obj)
        if found is not None:
            return found
    return None


def _last_json_object(text):
    """The last JSON object printed by a sibling script, or None."""
    found = None
    for obj in _json_dicts(text):
        found = obj
    return found


def _save_voice_status(db_path, invitation_id, job_id, contact_id,
                       sample_state, reason, guest_message):
    """Save the latest voice outcome for the guest page beside the job
    database. Returns an error string or None."""
    if not invitation_id or EVENT_ID_RE.fullmatch(invitation_id) is None:
        return "invitation id cannot name a guest voice status file"
    folder = os.path.join(os.path.dirname(db_path), GUEST_VOICE_STATUS_DIR)
    path = os.path.join(folder, invitation_id + ".json")
    payload = {
        "invitation_id": invitation_id,
        "job_id": job_id,
        "contact_id": contact_id,
        "sample_state": sample_state,
        "reason": reason,
        "guest_message": guest_message,
        "at": _utc_now(),
    }
    tmp = path + ".tmp.%d" % os.getpid()
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return "cannot save guest voice status: %s" % _short(str(exc), 120)
    return None


def _truthy(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return False


def _clear_waiting_voice(db_path, job_id):
    """Clear the gate waiting_voice when every included guest on the job is
    ready. Returns an error string or None."""
    if not job_id:
        return "job_id missing; the waiting_voice gate was not checked"
    job = _job_row(db_path, job_id)
    if job is None:
        return "job row not found; the waiting_voice gate was not checked"
    if (job.get("gate") or "") != GATE_WAITING_VOICE:
        return None
    speakers = _speakers_for_job(db_path, job_id)
    if speakers is None:
        return "podcast_state.py speaker list failed; the waiting_voice gate was not checked"
    guests = [row for row in speakers if row.get("role") == "guest"]
    included = [row for row in guests if _truthy(row.get("included"))]
    if not included:
        return None
    if any((_opt_str(row.get("sample_state")) or "") != "ready"
           for row in included):
        return None
    rc, out, err = _clear_gate(db_path, job_id)
    if rc != 0:
        return "podcast_state.py gate clear failed (exit %s): %s" % (
            rc, _short(err or out, 160))
    return None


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
        raise RuntimeError(
            "Convert and Flow request failed: %s" % type(exc).__name__)
    try:
        return status, (json.loads(raw) if raw.strip() else {})
    except ValueError:
        return status, {}


def _custom_field_id(payload, key):
    fields = payload.get("customFields") if isinstance(payload, dict) else None
    if fields is None and isinstance(payload, dict):
        fields = payload.get("customField")
    if not isinstance(fields, list) and isinstance(payload, list):
        fields = payload
    for entry in fields or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("fieldKey") or entry.get("key") or entry.get("name")
        field_id = entry.get("id") or entry.get("_id")
        if isinstance(name, str) and field_id:
            bare = name[len("contact."):] if name.startswith("contact.") else name
            if bare == key:
                return str(field_id)
    return None


def _contact_body(payload):
    if isinstance(payload, dict):
        inner = payload.get("contact")
        if isinstance(inner, dict):
            return inner
        return payload
    return {}


def _contact_field_value(contact, field_id, key):
    entries = contact.get("customFields")
    if not isinstance(entries, list):
        entries = contact.get("customField")
    if not isinstance(entries, list):
        entries = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        entry_id = entry.get("id") or entry.get("fieldId")
        if entry_id is not None and str(entry_id) == str(field_id):
            return str(entry.get("value") or "").strip()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_key = entry.get("key") or entry.get("fieldKey")
        if isinstance(raw_key, str) and raw_key:
            bare = raw_key[len("contact."):] if raw_key.startswith("contact.") else raw_key
            if bare == key:
                return str(entry.get("value") or "").strip()
    return ""


def _set_contact_voice_state(db_path, job_id, contact_id):
    """Set the Convert and Flow contact field podcast_guest_voice_state to
    ready. The reminder workflow in Convert and Flow reads this field, so the
    guest's reminders stop once their part is finished. Returns an error string
    or None."""
    if not contact_id:
        return "contact_id missing; the contact field was not written"
    job = _job_row(db_path, job_id)
    if job is None:
        return "job row not found; the contact field was not written"
    location_id = str(job.get("location_id") or "").strip()
    if not location_id:
        return "job has no location_id; the Convert and Flow account cannot be resolved"
    try:
        from caf.field_layer.resolver import resolve_credentials
    except Exception:
        return "caf.field_layer.resolver is missing from the build"
    try:
        resolution = resolve_credentials(payload_location_id=location_id,
                                         run_sweep=False)
    except Exception as exc:
        return "Convert and Flow credential resolution failed: %s" % type(exc).__name__
    if resolution.payload_location_mismatch:
        return "Convert and Flow location isolation refusal"
    if not resolution.pit_found or not resolution.prefix_ok:
        return "Convert and Flow Location token not resolved"
    resolved = str(resolution.location_id or "").strip()
    if resolved != location_id:
        return "Convert and Flow location isolation refusal"
    pit = resolution.pit()
    if not pit:
        return "Convert and Flow Location token not resolved"
    try:
        code, payload = _ghl_call(
            "GET", "/locations/%s/customFields" % location_id, pit)
        if code < 200 or code >= 300:
            return "Convert and Flow custom field read failed (HTTP %s)" % code
        field_id = _custom_field_id(payload, GHL_CONTACT_FIELD)
        if not field_id:
            return ("contact field %s is missing from the Convert and Flow account"
                    % GHL_CONTACT_FIELD)
        code, _unused = _ghl_call(
            "PUT", "/contacts/%s" % contact_id, pit,
            body={"customFields": [{"id": field_id,
                                    "value": GHL_CONTACT_FIELD_VALUE}]})
        if code < 200 or code >= 300:
            return "Convert and Flow contact field write failed (HTTP %s)" % code
        code, payload = _ghl_call("GET", "/contacts/%s" % contact_id, pit)
    except RuntimeError as exc:
        return str(exc)
    if code < 200 or code >= 300:
        return "Convert and Flow contact read-back failed (HTTP %s)" % code
    contact = _contact_body(payload)
    location = contact.get("locationId")
    if location is not None and str(location) != location_id:
        return "contact belongs to another location; refusing"
    value = _contact_field_value(contact, field_id, GHL_CONTACT_FIELD)
    if value != GHL_CONTACT_FIELD_VALUE:
        return "contact field %s read-back did not match" % GHL_CONTACT_FIELD
    return None


def _is_guest_event(event_name):
    return (event_name in (VOICE_UPLOADED, ANSWERS_SAVED, INTERVIEW_FINISHED,
                           MIC_REFUSED)
            or event_name in GUEST_SCRIPT_HANDLERS
            or event_name == GUEST_ADDED
            or event_name == ROUNDTABLE_START
            or event_name.startswith(GROUP_EVENT_PREFIX))


def _mark_done(events_real, path, name, result, event):
    """Move a handled event file to events/done/."""
    moved = _move(events_real, path, "done", name)
    if moved:
        _remove_tries(path)
        result.update(ok=True, status="handled", moved_to="done")
        return result, EXIT_OK
    return _record_failure(events_real, path, name, event, result,
                           "move to events/done failed")


def _mark_invalid(events_real, path, name, result, reasons):
    """Move an event that can never run to events/unknown/."""
    moved = _move(events_real, path, "unknown", name)
    _remove_tries(path)
    result.update(ok=False, status="invalid",
                  moved_to="unknown" if moved else None, reasons=reasons)
    if not moved:
        result["error"] = "could not move invalid event to events/unknown"
    return result, EXIT_OK


def _handle_guest_script(events_real, path, name, event, result, handler,
                         args, missing):
    """Run one wave 4 script handler in the wave 2 style."""
    script, _tail, label = handler
    result["handler"] = label
    if missing:
        return _mark_invalid(events_real, path, name, result, missing)
    script_path = os.path.join(SCRIPTS_DIR, script)
    if not os.path.isfile(script_path):
        result.update(ok=True, status="deferred", reason="script_missing")
        return result, EXIT_OK
    rc, out, err = _run_capture(script, args)
    result["exit_code"] = rc
    if rc == 0:
        return _mark_done(events_real, path, name, result, event)
    return _record_failure(events_real, path, name, event, result,
                           err or out, rc=rc)


def _voice_uploaded(events_real, path, name, event, result, db_path,
                    job_id, contact_id, invitation_id):
    script, _tail, label = VOICE_UPLOADED_HANDLER
    result["handler"] = label
    if not invitation_id:
        return _mark_invalid(events_real, path, name, result, ["invitation_id"])
    script_path = os.path.join(SCRIPTS_DIR, script)
    if not os.path.isfile(script_path):
        result.update(ok=True, status="deferred", reason="script_missing")
        return result, EXIT_OK
    rc, out, err = _run_capture(script, ["put", "--invitation-id", invitation_id])
    result["exit_code"] = rc
    check = _sound_check_failure((out or "") + "\n" + (err or ""))
    if check is not None:
        # The sound check failed. The speaker is marked failed, the guest
        # message is saved for the guest page, and the event is finished: a
        # new recording is a new voice_uploaded event.
        guest_message = str(check.get("guest_message") or "").strip()
        reason = str(check.get("reason") or "").strip() or None
        result.update(sample_state="failed", reason=reason,
                      guest_message=_short(guest_message, 240))
        missing = []
        if not job_id:
            missing.append("job_id")
        if not contact_id:
            missing.append("contact_id")
        if missing:
            return _mark_invalid(events_real, path, name, result, missing)
        speaker = _guest_speaker(db_path, job_id, contact_id)
        speaker_id = _opt_str(speaker.get("speaker_id")) if speaker else None
        if not speaker_id:
            return _record_failure(
                events_real, path, name, event, result,
                "no guest speaker row for this job and contact; sample_state not set",
                rc=rc)
        rc_set, out_set, err_set = _set_speaker_state(
            db_path, speaker_id, "--sample-state", "failed")
        if rc_set != 0:
            return _record_failure(
                events_real, path, name, event, result,
                "podcast_state.py speaker set failed (exit %s): %s"
                % (rc_set, _short(err_set or out_set, 160)), rc=rc)
        save_error = _save_voice_status(db_path, invitation_id, job_id,
                                        contact_id, "failed", reason,
                                        guest_message)
        if save_error:
            return _record_failure(events_real, path, name, event, result,
                                   save_error, rc=rc)
        return _mark_done(events_real, path, name, result, event)
    payload = _last_json_object((out or "") + "\n" + (err or ""))
    if rc != 0 and isinstance(payload, dict) and payload.get("upload_failed") is True:
        # Cloud outage: the clip stays in its temp folder, the speaker stays
        # uploaded, and the guest page gets a clear upload_failed state so it
        # can offer Retry upload (a new voice_uploaded event on retry).
        missing = []
        if not job_id:
            missing.append("job_id")
        if not contact_id:
            missing.append("contact_id")
        if missing:
            return _mark_invalid(events_real, path, name, result, missing)
        reason = str(payload.get("reason") or "").strip() or None
        result.update(sample_state="upload_failed", reason=reason,
                      case_opened=payload.get("case_opened"),
                      case_id=payload.get("case_id"))
        save_error = _save_voice_status(db_path, invitation_id, job_id,
                                        contact_id, "upload_failed", reason, None)
        if save_error:
            return _record_failure(events_real, path, name, event, result,
                                   save_error, rc=rc)
        return _mark_done(events_real, path, name, result, event)
    if rc == 0:
        # The sample is stored; guest_sample_store.py put set the speaker
        # ready. Save the outcome for the guest page and check the gate.
        save_error = _save_voice_status(db_path, invitation_id, job_id,
                                        contact_id, "ready", None, None)
        if save_error:
            return _record_failure(events_real, path, name, event, result,
                                   save_error, rc=rc)
        gate_error = _clear_waiting_voice(db_path, job_id)
        if gate_error:
            return _record_failure(events_real, path, name, event, result,
                                   gate_error, rc=rc)
        return _mark_done(events_real, path, name, result, event)
    return _record_failure(events_real, path, name, event, result,
                           err or out, rc=rc)


def _answers_saved(events_real, path, name, event, result, db_path,
                   job_id, contact_id):
    result["handler"] = "podcast_state.py speaker set answers_state"
    missing = []
    if not job_id:
        missing.append("job_id")
    if not contact_id:
        missing.append("contact_id")
    if missing:
        return _mark_invalid(events_real, path, name, result, missing)
    speaker, error = _ensure_guest_speaker(db_path, job_id, contact_id)
    if error:
        return _record_failure(
            events_real, path, name, event, result,
            "%s; answers_state not set" % error, rc=1)
    speaker_id = _opt_str(speaker.get("speaker_id"))
    # The guest's "How do you say your name?" answer travels in the event data
    # and belongs on the guest's speaker record, the place the writer reads it.
    hint = _event_data(event).get("pronunciation_hint")
    hint = hint.strip() if isinstance(hint, str) else ""
    if hint and _opt_str(speaker.get("pronunciation_hint")) != hint:
        rc, out, err = _state_cmd(
            db_path, ["speaker", "set", "--speaker-id", speaker_id,
                      "--pronunciation-hint", hint])
        if rc != 0:
            return _record_failure(
                events_real, path, name, event, result,
                "podcast_state.py speaker set failed (exit %s): %s"
                % (rc, _short(err or out, 160)), rc=rc)
    current = _opt_str(speaker.get("answers_state"))
    if current == "finished":
        # A late answers_saved never downgrades a finished interview.
        return _mark_done(events_real, path, name, result, event)
    if current != "saved":
        rc, out, err = _set_speaker_state(
            db_path, speaker_id, "--answers-state", "saved")
        if rc != 0:
            return _record_failure(
                events_real, path, name, event, result,
                "podcast_state.py speaker set failed (exit %s): %s"
                % (rc, _short(err or out, 160)), rc=rc)
    return _mark_done(events_real, path, name, result, event)


def _interview_finished(events_real, path, name, event, result, db_path,
                        job_id, contact_id, invitation_id):
    result["handler"] = (
        "podcast_state.py speaker set + invitation set + contact field")
    missing = []
    if not job_id:
        missing.append("job_id")
    if not contact_id:
        missing.append("contact_id")
    if not invitation_id:
        missing.append("invitation_id")
    if missing:
        return _mark_invalid(events_real, path, name, result, missing)
    speaker, error = _ensure_guest_speaker(db_path, job_id, contact_id)
    if error:
        return _record_failure(
            events_real, path, name, event, result,
            "%s; answers_state not set" % error, rc=1)
    speaker_id = _opt_str(speaker.get("speaker_id"))
    # The Convert and Flow contact field is written FIRST so the reminders stop
    # before the finished state is recorded. A failed write records no finished
    # state, leaves the event in place and retries.
    error = _set_contact_voice_state(db_path, job_id, contact_id)
    if error:
        return _record_failure(events_real, path, name, event, result,
                               error, rc=1)
    if _opt_str(speaker.get("answers_state")) != "finished":
        rc, out, err = _set_speaker_state(
            db_path, speaker_id, "--answers-state", "finished")
        if rc != 0:
            return _record_failure(
                events_real, path, name, event, result,
                "podcast_state.py speaker set failed (exit %s): %s"
                % (rc, _short(err or out, 160)), rc=rc)
    inv = _invitation_row(db_path, invitation_id)
    state = _opt_str(inv.get("state")) if inv else None
    if state != "finished":
        rc, out, err = _set_invitation_state(db_path, invitation_id, "finished")
        if rc != 0:
            return _record_failure(
                events_real, path, name, event, result,
                "podcast_state.py invitation set failed (exit %s): %s"
                % (rc, _short(err or out, 160)), rc=rc)
    return _mark_done(events_real, path, name, result, event)


def _journey_id_for_job(job):
    """Same journey id rule as journey.py: the submission fingerprint when it
    is a pd- key, otherwise the job id."""
    fingerprint = _opt_str(job.get("submission_fingerprint")) or ""
    key = (fingerprint if fingerprint.startswith("pd-")
           else "job-" + (_opt_str(job.get("job_id")) or ""))
    return "jrn-" + key


def _evidence_object(text):
    if not isinstance(text, str) or not text.strip():
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _mic_refusal_row(db_path, journey_id):
    """The handoff 6 row of one journey, or None."""
    rows = _db_query(
        db_path,
        "SELECT state, evidence, owner FROM podcast_journey "
        "WHERE journey_id = ? AND handoff = ?",
        (journey_id, MIC_HANDOFF))
    return dict(rows[0]) if rows else None


def _mic_refusals(evidence):
    """The distinct (guest, screen, day) mic refusals saved so far, in order."""
    entries = evidence.get("refusals") if isinstance(evidence, dict) else None
    refusals = []
    seen = set()
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        guest = entry.get("contact_id")
        screen = entry.get("screen")
        day = entry.get("day")
        if (not isinstance(guest, str) or not guest.strip()
                or screen not in MIC_SCREENS
                or not isinstance(day, str) or not day.strip()):
            continue
        key = (guest.strip(), screen, day.strip())
        if key in seen:
            continue
        seen.add(key)
        refusals.append({"contact_id": guest.strip(), "screen": screen,
                         "day": day.strip()})
    return refusals


def _event_day(event):
    """The UTC day of the event: the date part of at, else today."""
    at = event.get("at")
    if isinstance(at, str) and DAY_RE.match(at[:10]):
        return at[:10]
    return _utc_now()[:10]


def _mic_refused(events_real, path, name, event, result, db_path, job_id,
                 contact_id, invitation_id):
    """Record one guest mic refusal as journey evidence through journey.py
    record. The same guest, screen and day counts once. The episode state never
    changes: only the handoff 6 evidence is written, and an existing row keeps
    its state, owner and timing."""
    result["handler"] = "journey.py record"
    screen = _event_value(event, "screen")
    if screen not in MIC_SCREENS:
        return _mark_invalid(events_real, path, name, result, ["screen"])
    if not job_id:
        return _mark_invalid(events_real, path, name, result, ["job_id"])
    if not contact_id:
        return _mark_invalid(events_real, path, name, result, ["contact_id"])
    job = _job_row(db_path, job_id)
    if job is None:
        return _mark_invalid(events_real, path, name, result, ["job_id"])
    day = _event_day(event)
    existing = _mic_refusal_row(db_path, _journey_id_for_job(job))
    existing_ev = _evidence_object(existing.get("evidence")) if existing else {}
    refusals = _mic_refusals(existing_ev)
    result["screen"] = screen
    result["day"] = day
    if any(entry["contact_id"] == contact_id and entry["screen"] == screen
           and entry["day"] == day for entry in refusals):
        result.update(counted=False, count=len(refusals))
        return _mark_done(events_real, path, name, result, event)
    refusals.append({"contact_id": contact_id, "screen": screen, "day": day})
    evidence = dict(existing_ev)
    evidence.update({
        "proof": MIC_PROOF,
        "mic_permission_refused": True,
        "contact_id": contact_id,
        "screen": screen,
        "day": day,
        "count": len(refusals),
        "refusals": refusals,
    })
    state = (_opt_str(existing.get("state")) if existing else None) or MIC_ROW_STATE
    owner = (_opt_str(existing.get("owner")) if existing else None) or MIC_ROW_OWNER
    args = ["--db-path", db_path, "record", "--job-id", job_id,
            "--handoff", str(MIC_HANDOFF), "--state", state, "--owner", owner,
            "--evidence", json.dumps(evidence, sort_keys=True)]
    rc, out, err = _run_capture("journey.py", args)
    result["exit_code"] = rc
    if rc != 0:
        return _record_failure(events_real, path, name, event, result,
                               err or out, rc=rc)
    result.update(counted=True, count=len(refusals))
    return _mark_done(events_real, path, name, result, event)


def _roundtable_start(events_real, path, name, event, result, db_path):
    """Handle one roundtable_start event (the host's Start a Roundtable form)
    with group_record.py form. A waiting result (Roundtable is off) leaves the
    event in place for the next sweep, with no failed try counted."""
    result["handler"] = "group_record.py form"
    script = os.path.join(SCRIPTS_DIR, "group_record.py")
    if not os.path.isfile(script):
        result.update(ok=True, status="deferred", reason="script_missing")
        return result, EXIT_OK
    rc, out, err = _run_capture("group_record.py", [
        "--db-path", db_path, "form", "--payload", path])
    result["exit_code"] = rc
    payload = _last_json_object((out or "") + "\n" + (err or ""))
    if rc == 0 and isinstance(payload, dict) and payload.get("status") == "waiting":
        result.update(ok=True, status="deferred", reason="roundtable_waiting",
                      roundtable_status="waiting",
                      waiting_reason=payload.get("reason"),
                      job_id=payload.get("job_id"),
                      group_id=payload.get("group_id"))
        return result, EXIT_OK
    if rc == 0:
        if isinstance(payload, dict):
            for key in ("action", "job_id", "group_id", "reasons"):
                if key in payload:
                    result[key] = payload[key]
            invited = payload.get("invited")
            if isinstance(invited, list):
                result["invited_count"] = len(invited)
                result["invited_sent"] = sum(
                    1 for entry in invited
                    if isinstance(entry, dict) and entry.get("sent_now"))
            if payload.get("status"):
                result["roundtable_status"] = payload["status"]
        return _mark_done(events_real, path, name, result, event)
    return _record_failure(events_real, path, name, event, result, err or out, rc=rc)


def _handle_guest_file(events_real, path, name, event, result, db_path):
    """Handle one wave 4 guest event. Same lifecycle as the wave 2 handlers."""
    db_path = podcast_state.resolve_db_path(db_path)
    event_name = event["event"]
    job_id, contact_id, invitation_id = _resolve_ids(db_path, event)
    if event_name == ROUNDTABLE_START:
        return _roundtable_start(events_real, path, name, event, result, db_path)
    if event_name == VOICE_UPLOADED:
        return _voice_uploaded(events_real, path, name, event, result,
                               db_path, job_id, contact_id, invitation_id)
    if event_name == ANSWERS_SAVED:
        return _answers_saved(events_real, path, name, event, result,
                              db_path, job_id, contact_id)
    if event_name == INTERVIEW_FINISHED:
        return _interview_finished(events_real, path, name, event, result,
                                   db_path, job_id, contact_id, invitation_id)
    if event_name == MIC_REFUSED:
        return _mic_refused(events_real, path, name, event, result, db_path,
                            job_id, contact_id, invitation_id)
    if event_name in GUEST_SCRIPT_HANDLERS:
        handler = GUEST_SCRIPT_HANDLERS[event_name]
        values = {"contact_id": contact_id, "invitation_id": invitation_id}
        if event_name == VOICE_DELETE_REQUESTED:
            missing = [] if contact_id else ["contact_id"]
        else:
            missing = [] if invitation_id else ["invitation_id"]
        args = _fill_args(handler[1], values)
        if event_name == VOICE_DELETE_REQUESTED:
            args += _delete_scope_args(event)
        return _handle_guest_script(events_real, path, name, event, result,
                                    handler, args, missing)
    # group_* and guest_added: group_record.py event --payload <file> when the
    # script exists; otherwise the event stays in place (deferred).
    args = _fill_args(GROUP_RECORD_HANDLER[1], {"file": path})
    return _handle_guest_script(events_real, path, name, event, result,
                                GROUP_RECORD_HANDLER, args, [])


def handle_file(events_dir, payload_arg, db_path=None):
    """Handle one event file. Returns (result, exit_code)."""
    events_real = os.path.realpath(events_dir)
    result = {
        "ok": False, "status": "error", "event": None, "event_id": None,
        "moved_to": None, "tries": None, "exit_code": None,
        "case_open": None, "error": None, "reasons": [],
    }
    where, name = _classify(events_real, payload_arg)
    if where in TERMINAL_DIRS:
        result.update(ok=True, status="duplicate", already_in=where)
        return result, EXIT_OK
    if where != "root":
        result.update(status="error", error="payload is outside the events folder")
        return result, EXIT_ERROR
    if not name.endswith(".json"):
        result.update(status="error", error="payload is not an event json file")
        return result, EXIT_ERROR

    path = os.path.join(events_real, name)
    # The terminal copy is the claim: a handled, failed or unknown event is
    # never handled a second time, even when a sender redelivers it.
    already = _terminal_location(events_real, name)
    if already:
        result.update(ok=True, status="duplicate", already_in=already)
        return result, EXIT_OK
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        already = _terminal_location(events_real, name)
        if already:
            result.update(ok=True, status="duplicate", already_in=already)
            return result, EXIT_OK
        result.update(status="error", error="payload file is missing")
        return result, EXIT_ERROR
    except OSError as exc:
        result.update(status="error",
                      error="payload is unreadable: %s" % _short(str(exc), 120))
        return result, EXIT_ERROR

    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            result.update(ok=True, status="busy")
            return result, EXIT_OK
        # Re-check under the claim: another worker may have finished this file
        # or replaced it between the listing and the lock.
        if not _same_file(fd, path):
            already = _terminal_location(events_real, name)
            if already:
                result.update(ok=True, status="duplicate", already_in=already)
            else:
                result.update(ok=True, status="busy")
            return result, EXIT_OK
        already = _terminal_location(events_real, name)
        if already:
            result.update(ok=True, status="duplicate", already_in=already)
            return result, EXIT_OK
        try:
            raw = _read_fd(fd)
        except OSError as exc:
            result.update(status="error",
                          error="payload is unreadable: %s" % _short(str(exc), 120))
            return result, EXIT_ERROR
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            # Not a dead letter: the sender may still be writing the file.
            # Count a failed try, leave it in place, parse it next time.
            return _record_failure(events_real, path, name, None, result,
                                   "invalid json: %s" % exc)
        event, problems = _validate_event(obj, name)
        if problems:
            moved = _move(events_real, path, "unknown", name)
            _remove_tries(path)
            result.update(ok=False, status="invalid",
                          moved_to="unknown" if moved else None, reasons=problems)
            if not moved:
                result["error"] = "could not move invalid event to events/unknown"
            return result, EXIT_OK
        result["event"] = event["event"]
        result["event_id"] = event["event_id"]

        handler = HANDLERS.get(event["event"])
        if handler is None and _is_guest_event(event["event"]):
            # Wave 4 guest events (F30): same lifecycle, own handlers.
            return _handle_guest_file(events_real, path, name, event,
                                      result, db_path)
        if handler is None:
            moved = _move(events_real, path, "unknown", name)
            _remove_tries(path)
            if moved:
                result.update(ok=True, status="unknown", moved_to="unknown")
            else:
                result.update(ok=False, status="error",
                              error="could not move unknown event to events/unknown")
            return result, EXIT_OK

        result["handler"] = handler[2]
        script_path = os.path.join(SCRIPTS_DIR, handler[0])
        if not os.path.isfile(script_path):
            # The script this event needs does not exist yet: leave the event
            # in place untouched so a later sweep handles it.
            result.update(ok=True, status="deferred", reason="script_missing")
            return result, EXIT_OK

        rc, err_text = _run_handler(path, event)
        result["exit_code"] = rc
        if rc == 0:
            moved = _move(events_real, path, "done", name)
            if moved:
                _remove_tries(path)
                result.update(ok=True, status="handled", moved_to="done")
                return result, EXIT_OK
            err_text = "move to events/done failed"
        return _record_failure(events_real, path, name, event, result, err_text, rc=rc)
    finally:
        os.close(fd)


def sweep(events_dir, db_path=None):
    """Handle every event file left in the events folder, oldest first."""
    events_real = os.path.realpath(events_dir)
    counts = {k: 0 for k in ("handled", "failed", "deferred", "unknown",
                             "invalid", "duplicate", "busy", "error")}
    results = []
    summary = {"ok": True, "status": "ok", "swept": 0, "counts": counts,
               "results": results}
    if not os.path.isdir(events_real):
        return summary
    candidates = []
    try:
        with os.scandir(events_real) as it:
            for entry in it:
                if not entry.name.endswith(".json"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    mtime = entry.stat(follow_symlinks=False).st_mtime_ns
                except OSError:
                    continue
                candidates.append((mtime, entry.name))
    except OSError as exc:
        summary.update(ok=False, status="error",
                       error="cannot list events folder: %s" % _short(str(exc), 160))
        return summary
    for _mtime, name in sorted(candidates):
        try:
            res, _code = handle_file(events_real, os.path.join(events_real, name),
                                     db_path)
        except Exception as exc:  # one bad event never stops the sweep
            res = {"ok": False, "status": "error", "event": None, "event_id": None,
                   "error": _short(str(exc), 160)}
        status = res.get("status", "error")
        counts[status] = counts.get(status, 0) + 1
        results.append(res)
    summary["swept"] = len(results)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Podcast Engine job event dispatcher (Skill 58, F42, F30).")
    sub = ap.add_subparsers(dest="cmd")
    p_handle = sub.add_parser("handle", help="handle one event file")
    p_handle.add_argument("--payload", required=True,
                          help="event JSON file inside the events folder")
    p_handle.add_argument("--db-path", dest="db_path", default=None,
                          help="job database path (default: podcast_state.resolve_db_path())")
    p_sweep = sub.add_parser(
        "sweep", help="handle every event left in the events folder, oldest first")
    p_sweep.add_argument("--db-path", dest="db_path", default=None,
                         help="job database path (default: podcast_state.resolve_db_path())")
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.error("a command is required (handle | sweep)")
    # State files belong to the runtime user; root-owned files freeze the gateway.
    try:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            sys.stderr.write(
                "job_events: refusing to run as root (euid 0). "
                "Run as the node user so the gateway user owns podcast state.\n")
            return EXIT_USAGE
    except Exception:
        pass
    db_path = podcast_state.resolve_db_path(args.db_path)
    events_dir = os.path.join(os.path.dirname(db_path), "events")
    if args.cmd == "handle":
        result, code = handle_file(events_dir, args.payload, db_path)
        print(json.dumps(result, sort_keys=True))
        return code
    result = sweep(events_dir, db_path)
    print(json.dumps(result, sort_keys=True))
    return EXIT_OK if result.get("ok") else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
