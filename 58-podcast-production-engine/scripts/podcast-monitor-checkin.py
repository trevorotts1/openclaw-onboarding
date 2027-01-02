#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: FLEET ALARM CHECK-IN (F47)
# -----------------------------------------------------------------------------
# The one restricted command the outside five-minute alarm runs on an enrolled
# box, as the normal user, over that box's verified per-box transport:
#
#   podcast-monitor-checkin.py tick --box-key <box_key> --tick <tick_id> \
#       --budget-seconds <n>
#
# It runs podcast_monitor.py run at most once per monitor interval, then reads
# monitor-status.json and alert-undelivered.json beside the job database and
# prints ONE small JSON answer. It is a non-agent path: no OpenClaw hook
# mapping, no intake hook, no agent turn and no model call.
#
# What it refuses (see FLEET-ALARM.md):
#   * root (euid 0)
#   * a tick or box key that is not the enrolled identity (wrong identity)
#   * a tick id already handled (replay)
#   * a second tick while one is running (overlap)
#   * a monitor task script outside the deterministic allowlist (possible
#     model path; activation is blocked and the task is named)
# It accepts no command argument and never runs anything from its caller.
#
# Files it reads or writes, all beside the job database
# ($PODCAST_DB_PATH or ~/.openclaw/podcast-engine/podcast-engine.db):
#   monitor-status.json            written by podcast_monitor.py (read)
#   alert-undelivered.json         written by podcast_monitor.py (read)
#   fleet-alarm-enrollment.json    private box identity, mode 0600 (read)
#   monitor-checkin-state.json     tick ledger and last interval, mode 0600
#   monitor-checkin.lock           overlap lock, mode 0600
#
# EXIT CODES:
#   0  tick answered: one JSON answer was printed. Read status and ok, not the
#      exit code. status is ok, unhealthy, wrong_identity, replayed,
#      overlapping, blocked_model_path, config_invalid, invalid_request or
#      error. verify: enrollment, config and the task allowlist are fine.
#   2  usage error (argparse)
#   3  root refusal
#      verify only (never a tick answer): 5 wrong identity, 8 blocked task
#      script, 9 config invalid.
# =============================================================================
"""Restricted fleet alarm check-in for the Podcast Production Engine (SPEC F47)."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import shlex
import stat
import subprocess
import sys
from datetime import datetime, timezone

SCHEMA = "podcast-monitor-checkin/1"

EXIT_OK = 0
EXIT_ROOT = 3
EXIT_WRONG_IDENTITY = 5
EXIT_BLOCKED = 8
EXIT_CONFIG = 9

STATUS_FILENAME = "monitor-status.json"
UNDELIVERED_FILENAME = "alert-undelivered.json"
CHECKIN_STATE_FILENAME = "monitor-checkin-state.json"
LOCK_FILENAME = "monitor-checkin.lock"
ENROLLMENT_FILENAME = "fleet-alarm-enrollment.json"

DEFAULT_DB_REL = os.path.join(".openclaw", "podcast-engine", "podcast-engine.db")

BOX_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TICK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")

MAX_TICK_MEMORY = 64
MAX_PENDING_ALERTS = 50
REASON_MAX_CHARS = 200
MESSAGE_MAX_CHARS = 400
# podcast_monitor.py runs its configured tasks one after another, then the
# daily with-leads sweep, then alert processing. The default check-in budget
# covers that whole run so no task is killed mid-run by the budget. The two
# allowance numbers mirror podcast_monitor.py's own timeouts.
ALERT_DEDUP_ALLOWANCE_SECONDS = 30
DAILY_SWEEP_FALLBACK_SECONDS = 120
# podcast_monitor.py also runs its in-code roundtable start check, outside
# monitor-tasks.json, with the same 120-second timeout.
ROUNDTABLE_CHECK_ALLOWANCE_SECONDS = 120
DEFAULT_MAX_BUDGET_SECONDS = 3600

# The only monitor task scripts this check-in will let podcast_monitor.py run.
# They are deterministic: no model call, no agent turn. A task configured in
# monitor-tasks.json outside this list blocks activation and is named back.
ALLOWED_TASK_SCRIPTS = frozenset(
    (
        "intake_reconcile.py",
        "journey.py",
        "job_events.py",
        "delivery_tracker.py",
        "board_sync.py",
        "delete_guest_samples.py",
        "guest_sample_store.py",
        "podcast_state.py",
        "ledger.py",
    )
)

_TOKEN_PATTERNS = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1[redacted]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-.]*"), "[redacted]"),
    (re.compile(r"sk-[A-Za-z0-9]{10,}"), "[redacted]"),
    (re.compile(r"[A-Fa-f0-9]{32,}"), "[redacted]"),
    (re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+"), "[redacted]"),
    (re.compile(r"\+\d{7,15}\b"), "[redacted]"),
    (re.compile(r"(?<!\d)(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)"), "[redacted]"),
)


# ---------------------------------------------------------------------------
# paths, time, small IO helpers
# ---------------------------------------------------------------------------
def _script_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _skill_root():
    return os.path.dirname(_script_dir())


def _is_root():
    try:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    except Exception:
        return False


def _resolve_db_path():
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), DEFAULT_DB_REL)


def _now_utc():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value):
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _atomic_write_json(path, obj, mode=0o600):
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _pos_int(value):
    s = str(value).strip() if isinstance(value, (str, int, float)) else ""
    if not s.isdigit():
        return None
    n = int(s)
    return n if n > 0 else None


def _int_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _sanitize_text(value, max_chars=REASON_MAX_CHARS):
    if value is None:
        text = ""
    else:
        text = str(value)
    for pattern, replacement in _TOKEN_PATTERNS:
        text = pattern.sub(replacement, text)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = " ".join(text.split())
    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
    return text


# ---------------------------------------------------------------------------
# private box enrollment and config
# ---------------------------------------------------------------------------
def _load_enrollment(db_dir):
    path = os.path.join(db_dir, ENROLLMENT_FILENAME)
    if os.path.islink(path):
        return None, "enrollment file is a link"
    try:
        st = os.stat(path)
    except OSError:
        return None, "enrollment file missing"
    if not stat.S_ISREG(st.st_mode):
        return None, "enrollment file is not a regular file"
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        return None, "enrollment file owner mismatch"
    if st.st_mode & 0o077:
        return None, "enrollment file permissions are too open"
    data = _read_json(path, None)
    if not isinstance(data, dict):
        return None, "enrollment file unreadable"
    box_key = data.get("box_key")
    client_key = data.get("client_key")
    if not isinstance(box_key, str) or not BOX_KEY_RE.match(box_key):
        return None, "enrollment box_key missing or invalid"
    if not isinstance(client_key, str) or not BOX_KEY_RE.match(client_key):
        return None, "enrollment client_key missing or invalid"
    return {"box_key": box_key, "client_key": client_key}, None


def _load_monitor_config():
    path = os.path.join(_skill_root(), "config", "journey-deadlines.json")
    data = _read_json(path, None)
    if not isinstance(data, dict):
        return None, "journey-deadlines.json unreadable"
    pe = data.get("podcast_engine")
    jd = pe.get("journey_deadlines") if isinstance(pe, dict) else None
    mon = jd.get("monitor") if isinstance(jd, dict) else None
    if not isinstance(mon, dict):
        return None, "journey-deadlines.json has no monitor block"
    every = _pos_int(mon.get("every_minutes"))
    warn = _pos_int(mon.get("warn_after_missed_checkins"))
    esc = _pos_int(mon.get("escalate_after_missed_checkins"))
    if every is None or warn is None or esc is None:
        return None, "journey-deadlines.json monitor numbers invalid"
    if warn >= esc:
        return None, "journey-deadlines.json monitor thresholds are out of order"
    return {
        "every_minutes": every,
        "warn_after_missed_checkins": warn,
        "escalate_after_missed_checkins": esc,
    }, None


def _load_monitor_tasks():
    path = os.path.join(_skill_root(), "config", "monitor-tasks.json")
    data = _read_json(path, None)
    if not isinstance(data, list) or not data:
        return None, "monitor-tasks.json unreadable or empty"
    names = []
    blocked = []
    total_timeout = 0.0
    journey_timeout = None
    for item in data:
        if not isinstance(item, dict):
            return None, "monitor-tasks.json has a non-object entry"
        name = item.get("name")
        command = item.get("command")
        timeout = item.get("timeout_seconds")
        if not isinstance(name, str) or not name.strip():
            return None, "monitor-tasks.json has a task with no name"
        if not isinstance(command, str) or not command.strip():
            return None, "monitor-tasks.json task %s has no command" % name
        if (not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
                or timeout <= 0):
            return None, ("monitor-tasks.json task %s has an invalid timeout_seconds"
                          % name)
        try:
            argv = shlex.split(command)
        except ValueError:
            return None, "monitor-tasks.json task %s has an unreadable command" % name
        if not argv:
            return None, "monitor-tasks.json task %s has an empty command" % name
        script = os.path.basename(argv[0])
        names.append(name.strip())
        total_timeout += float(timeout)
        if script == "journey.py" and journey_timeout is None:
            journey_timeout = float(timeout)
        if script not in ALLOWED_TASK_SCRIPTS:
            blocked.append({"task": _sanitize_text(name, 64), "script": _sanitize_text(script, 80)})
    if not names:
        return None, "monitor-tasks.json has no tasks"
    daily = (journey_timeout if journey_timeout is not None
             else float(DAILY_SWEEP_FALLBACK_SECONDS))
    task_budget = int(math.ceil(
        total_timeout + daily + ROUNDTABLE_CHECK_ALLOWANCE_SECONDS
        + ALERT_DEDUP_ALLOWANCE_SECONDS)) + 1
    return {"names": names, "blocked": blocked,
            "task_budget_seconds": task_budget}, None


# ---------------------------------------------------------------------------
# check-in state and the monitor child
# ---------------------------------------------------------------------------
def _load_checkin_state(db_dir):
    path = os.path.join(db_dir, CHECKIN_STATE_FILENAME)
    data = _read_json(path, None)
    state = {"tick_ids": [], "last_interval": "", "last_interval_tick": "", "updated_at": ""}
    if not isinstance(data, dict):
        return state
    ids = data.get("tick_ids")
    if isinstance(ids, list):
        state["tick_ids"] = [str(x) for x in ids if isinstance(x, str)][-MAX_TICK_MEMORY:]
    if isinstance(data.get("last_interval"), str):
        state["last_interval"] = data["last_interval"]
    if isinstance(data.get("last_interval_tick"), str):
        state["last_interval_tick"] = data["last_interval_tick"]
    if isinstance(data.get("updated_at"), str):
        state["updated_at"] = data["updated_at"]
    return state


def _write_checkin_state(db_dir, state):
    _atomic_write_json(os.path.join(db_dir, CHECKIN_STATE_FILENAME), state, mode=0o600)


def _run_monitor(db_dir, budget_seconds):
    monitor = os.path.join(_script_dir(), "podcast_monitor.py")
    if not os.path.isfile(monitor):
        return None, "monitor_script_missing"
    db_path = os.path.join(db_dir, os.path.basename(_resolve_db_path()))
    env = os.environ.copy()
    env["PODCAST_DB_PATH"] = db_path
    child_timeout = max(2, int(budget_seconds) - 1)
    try:
        proc = subprocess.run(
            [sys.executable, monitor, "run"],
            capture_output=True,
            text=True,
            timeout=child_timeout,
            env=env,
        )
        return proc.returncode, "ran"
    except subprocess.TimeoutExpired:
        return None, "monitor_timeout"
    except OSError:
        return None, "monitor_start_failed"


# ---------------------------------------------------------------------------
# answers
# ---------------------------------------------------------------------------
def _emit(answer, exit_code):
    sys.stdout.write(json.dumps(answer, separators=(",", ":")) + "\n")
    return exit_code


def _reject(status, tick, box_key, reason):
    answer = {
        "schema": SCHEMA,
        "status": status,
        "ok": False,
        "tick": _sanitize_text(tick, 128) if isinstance(tick, str) else "",
        "box_key": box_key,
        "reason": _sanitize_text(reason, REASON_MAX_CHARS),
        "checked_at": _iso(_now_utc()),
    }
    # Every tick answer, including a rejection, exits 0 and carries its verdict
    # in status and ok. The alarm reads the JSON answer, never the exit code.
    return _emit(answer, EXIT_OK)


def _alert_identifier(entry):
    episodes = entry.get("episodes")
    if not isinstance(episodes, list):
        episodes = []
    parts = [
        str(entry.get("at") or ""),
        str(entry.get("client") or ""),
        str(entry.get("service") or ""),
        str(entry.get("failure_class") or ""),
        str(entry.get("severity") or ""),
        "1" if entry.get("escalated") else "0",
        ",".join(str(e) for e in episodes),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _sanitize_pending_alerts(items):
    alerts = []
    for entry in items[-MAX_PENDING_ALERTS:]:
        if not isinstance(entry, dict):
            continue
        episodes = entry.get("episodes")
        if not isinstance(episodes, list):
            episodes = []
        alerts.append(
            {
                "id": _alert_identifier(entry),
                "at": _sanitize_text(entry.get("at"), 40),
                "client": _sanitize_text(entry.get("client"), 64),
                "service": _sanitize_text(entry.get("service"), 64),
                "failure_class": _sanitize_text(entry.get("failure_class"), 64),
                "severity": _sanitize_text(entry.get("severity"), 32),
                "message": _sanitize_text(entry.get("message"), MESSAGE_MAX_CHARS),
                "episodes": [_sanitize_text(e, 64) for e in episodes[:20]],
                "owner": _sanitize_text(entry.get("owner"), 64),
                "affected_guests": _int_or_none(entry.get("affected_guests")),
                "oldest_wait_minutes": _int_or_none(entry.get("oldest_wait_minutes")),
                "escalated": bool(entry.get("escalated")),
                "rc_or_error": _sanitize_text(entry.get("rc_or_error"), REASON_MAX_CHARS),
            }
        )
    return alerts


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def cmd_tick(args):
    tick = args.tick.strip()
    box_key_arg = args.box_key.strip()
    if not TICK_RE.match(tick) or not BOX_KEY_RE.match(box_key_arg):
        return _reject("invalid_request", tick, None, "tick or box key has an invalid shape")

    db_path = _resolve_db_path()
    db_dir = os.path.dirname(db_path) or "."

    enrollment, err = _load_enrollment(db_dir)
    if enrollment is None:
        return _reject("wrong_identity", tick, None, err or "enrollment not usable")
    if not hmac.compare_digest(enrollment["box_key"], box_key_arg):
        return _reject("wrong_identity", tick, None, "box key does not match enrollment")

    mon_cfg, cfg_err = _load_monitor_config()
    if mon_cfg is None:
        return _reject("config_invalid", tick, enrollment["box_key"], cfg_err)

    tasks_cfg, tasks_err = _load_monitor_tasks()
    if tasks_cfg is None:
        return _reject("config_invalid", tick, enrollment["box_key"], tasks_err)

    if tasks_cfg["blocked"]:
        details = "; ".join("%s=%s" % (b["task"], b["script"]) for b in tasks_cfg["blocked"][:5])
        answer = {
            "schema": SCHEMA,
            "status": "blocked_model_path",
            "ok": False,
            "tick": tick,
            "box_key": enrollment["box_key"],
            "reason": _sanitize_text("monitor task outside the deterministic list: " + details, REASON_MAX_CHARS),
            "blocked_tasks": tasks_cfg["blocked"][:5],
            "checked_at": _iso(_now_utc()),
        }
        return _emit(answer, EXIT_OK)

    every = mon_cfg["every_minutes"]
    default_budget = max(5, tasks_cfg["task_budget_seconds"])
    max_budget = max(DEFAULT_MAX_BUDGET_SECONDS, default_budget)
    budget = args.budget_seconds if args.budget_seconds is not None else default_budget
    if (not isinstance(budget, int) or isinstance(budget, bool)
            or budget < 5 or budget > max_budget):
        return _reject("invalid_request", tick, enrollment["box_key"],
                       "budget_seconds must be 5 to %d" % max_budget)

    try:
        os.makedirs(db_dir, exist_ok=True)
    except OSError as exc:
        return _reject("error", tick, enrollment["box_key"], "state dir unusable: %s" % exc)

    lock_path = os.path.join(db_dir, LOCK_FILENAME)
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        return _reject("error", tick, enrollment["box_key"], "lock unusable: %s" % exc)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return _reject("overlapping", tick, enrollment["box_key"], "another tick is running")

        now = _now_utc()
        state = _load_checkin_state(db_dir)
        if tick in state["tick_ids"]:
            return _reject("replayed", tick, enrollment["box_key"], "tick already handled")

        interval_id = int(now.timestamp() // (every * 60))
        interval_key = str(interval_id)
        interval_start = datetime.fromtimestamp(interval_id * every * 60, tz=timezone.utc)

        ran = False
        run_note = ""
        monitor_exit = None
        if state["last_interval"] == interval_key:
            # Once per interval: the monitor already ran in this interval.
            run_note = "interval_already_ran"
            state["tick_ids"] = (state["tick_ids"] + [tick])[-MAX_TICK_MEMORY:]
            state["updated_at"] = _iso(now)
            _write_checkin_state(db_dir, state)
        else:
            # Record the interval before running so a crash cannot run twice.
            state["last_interval"] = interval_key
            state["last_interval_tick"] = tick
            state["tick_ids"] = (state["tick_ids"] + [tick])[-MAX_TICK_MEMORY:]
            state["updated_at"] = _iso(now)
            _write_checkin_state(db_dir, state)
            ran = True
            monitor_exit, run_note = _run_monitor(db_dir, budget)

        status_path = os.path.join(db_dir, STATUS_FILENAME)
        undelivered_path = os.path.join(db_dir, UNDELIVERED_FILENAME)
        raw = _read_json(status_path, None)
        status_ok = isinstance(raw, dict)
        last_run = raw.get("last_run") if status_ok else None
        last_run_dt = _parse_iso(last_run)
        fresh = bool(last_run_dt is not None and last_run_dt >= interval_start)

        status_tasks = raw.get("tasks") if status_ok and isinstance(raw.get("tasks"), dict) else {}
        tasks_out = {}
        missing_tasks = []
        failed_tasks = []
        # The monitor also reports its in-code roundtable check; keep every
        # task it reports so a failed one can never read as healthy.
        reported_names = list(tasks_cfg["names"])
        for extra in status_tasks:
            if isinstance(extra, str) and extra not in reported_names:
                reported_names.append(extra)
        for name in reported_names:
            entry = status_tasks.get(name)
            if not isinstance(entry, dict):
                missing_tasks.append(name)
                tasks_out[name] = {
                    "ok": None,
                    "last_success": None,
                    "reason": "task missing from monitor-status.json",
                }
                continue
            ok = entry.get("ok")
            if ok is True:
                ok = True
            elif ok is False:
                ok = False
            else:
                ok = None
            last_success = entry.get("last_success")
            if not isinstance(last_success, str) or _parse_iso(last_success) is None:
                last_success = None
            reason = entry.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                reason = "ok" if ok is True else "no reason given"
            tasks_out[name] = {
                "ok": ok,
                "last_success": last_success,
                "reason": _sanitize_text(reason, REASON_MAX_CHARS),
            }
            if ok is not True:
                failed_tasks.append(name)

        daily = raw.get("daily") if status_ok else None
        daily_ok = (not isinstance(daily, dict)) or daily.get("ok") is True
        healthy = bool(
            status_ok and fresh and daily_ok and tasks_cfg["names"]
            and not missing_tasks and not failed_tasks
        )

        undelivered_raw = _read_json(undelivered_path, [])
        if isinstance(undelivered_raw, list):
            undelivered_items = undelivered_raw
        elif isinstance(undelivered_raw, dict) and isinstance(undelivered_raw.get("alerts"), list):
            undelivered_items = undelivered_raw["alerts"]
        else:
            undelivered_items = []
        pending_alerts = _sanitize_pending_alerts(undelivered_items)

        answer = {
            "schema": SCHEMA,
            "status": "ok" if healthy else "unhealthy",
            "ok": healthy,
            "tick": tick,
            "box_key": enrollment["box_key"],
            "ran_monitor": ran,
            "run_note": run_note,
            "monitor_exit": monitor_exit,
            "last_run": _sanitize_text(last_run, 40) if isinstance(last_run, str) else None,
            "fresh": fresh,
            "last_good_run": _sanitize_text(raw.get("last_good_run"), 40)
            if status_ok and isinstance(raw.get("last_good_run"), str)
            else None,
            "tasks": tasks_out,
            "missing_tasks": missing_tasks,
            "failed_tasks": failed_tasks,
            "config": mon_cfg,
            "pending_alerts": pending_alerts,
            "pending_alerts_total": len(undelivered_items),
            "checked_at": _iso(now),
        }
        return _emit(answer, EXIT_OK)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(lock_fd)
        except OSError:
            pass


def cmd_verify(args):
    db_path = _resolve_db_path()
    db_dir = os.path.dirname(db_path) or "."
    enrollment, err = _load_enrollment(db_dir)
    mon_cfg, cfg_err = _load_monitor_config()
    tasks_cfg, tasks_err = _load_monitor_tasks()
    monitor_script = os.path.isfile(os.path.join(_script_dir(), "podcast_monitor.py"))
    problems = []
    if enrollment is None:
        problems.append(err or "enrollment not usable")
    if mon_cfg is None:
        problems.append(cfg_err or "config invalid")
    if tasks_cfg is None:
        problems.append(tasks_err or "monitor tasks invalid")
    elif tasks_cfg["blocked"]:
        problems.append("monitor tasks outside deterministic list")
    if not monitor_script:
        problems.append("monitor script missing")
    ok = not problems
    answer = {
        "schema": SCHEMA,
        "status": "ok" if ok else "blocked",
        "ok": ok,
        "box_key": enrollment["box_key"] if enrollment else None,
        "client_key": enrollment["client_key"] if enrollment else None,
        "monitor_script": monitor_script,
        "monitor_tasks_blocked": tasks_cfg["blocked"] if tasks_cfg else [],
        "config": mon_cfg,
        "problems": [_sanitize_text(p, REASON_MAX_CHARS) for p in problems],
        "checked_at": _iso(_now_utc()),
    }
    if ok:
        return _emit(answer, EXIT_OK)
    if enrollment is None:
        return _emit(answer, EXIT_WRONG_IDENTITY)
    if tasks_cfg and tasks_cfg["blocked"]:
        return _emit(answer, EXIT_BLOCKED)
    return _emit(answer, EXIT_CONFIG)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _build_parser():
    parser = argparse.ArgumentParser(
        prog="podcast-monitor-checkin.py",
        description=(
            "Restricted fleet alarm check-in for the Podcast Production Engine (SPEC F47). "
            "Runs podcast_monitor.py run at most once per interval and prints one JSON answer."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    tick = sub.add_parser("tick", help="run the monitor once per interval and answer one tick")
    tick.add_argument("--box-key", required=True, help="this box's enrolled box key")
    tick.add_argument("--tick", required=True, help="the alarm's tick id for this interval")
    tick.add_argument(
        "--budget-seconds",
        type=int,
        default=None,
        help="overall answer budget in seconds (default: the monitor task allowance)",
    )
    tick.set_defaults(func=cmd_tick)
    verify = sub.add_parser("verify", help="read-only enrollment and config check")
    verify.set_defaults(func=cmd_verify)
    return parser


def main(argv=None):
    if _is_root():
        sys.stderr.write(
            "podcast-monitor-checkin: refusing to run as root (euid 0). Run as the normal user.\n"
        )
        return EXIT_ROOT
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
