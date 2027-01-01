#!/usr/bin/env python3
# =============================================================================
# PODCAST PRODUCTION ENGINE (Skill 58) :: JOB EVENTS (F42)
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
# This script never messages a guest and never writes the database itself.
# It only runs the scripts named in HANDLERS. It refuses to run as root.
# Stdlib only: argparse, fcntl, json, os, re, subprocess, sys.
#
# EXIT CODES:
#   0  result produced (handle: handled, deferred, unknown, invalid, duplicate,
#      busy, or a failed attempt with tries recorded; sweep: finished)
#   2  payload outside the events folder, missing, or unreadable; argparse
#      usage errors
#   3  root refusal
# =============================================================================
"""Podcast Engine job event dispatcher (Skill 58, F42)."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys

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
    if not problems and name != event_id + ".json":
        problems.append("filename_event_id_mismatch")
    if problems:
        return None, problems
    return {
        "event": event_name,
        "event_id": event_id,
        "job_id": _opt_str(obj.get("job_id")),
        "contact_id": _opt_str(obj.get("contact_id")),
        "invitation_id": _opt_str(obj.get("invitation_id")),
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


def handle_file(events_dir, payload_arg):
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


def sweep(events_dir):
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
            res, _code = handle_file(events_real, os.path.join(events_real, name))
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
        description="Podcast Engine job event dispatcher (Skill 58, F42).")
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
        result, code = handle_file(events_dir, args.payload)
        print(json.dumps(result, sort_keys=True))
        return code
    result = sweep(events_dir)
    print(json.dumps(result, sort_keys=True))
    return EXIT_OK if result.get("ok") else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
