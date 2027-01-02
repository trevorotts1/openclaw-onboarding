#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: FIVE-MINUTE MONITOR (F46)
# -----------------------------------------------------------------------------
# Runs the ordered tasks in config/monitor-tasks.json, then the Roundtable
# start check for every waiting roundtable (group_record.py check --waiting),
# once a day runs journey.py sweep --with-leads and compares the day's totals,
# then groups unhandled cases by client, show and cause and sends alerts
# through alert-dedup.py. Writes monitor-status.json beside the job database,
# and alert-undelivered.json beside the job database when a send fails.
#
# No scheduled job is created here. F47 turns the trigger on.
# Stdlib only. Never messages a guest. Refuses to run as root.
# =============================================================================
"""Five-minute monitor for the Podcast Production Engine (SPEC F46)."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

EXIT_OK = 0
# The status is saved before this exit: any required task that did not pass, or
# a daily sweep that did not pass, makes the run exit nonzero.
EXIT_TASK_FAILED = 1
EXIT_USAGE = 3

STATUS_FILENAME = "monitor-status.json"
UNDELIVERED_FILENAME = "alert-undelivered.json"

# Mirrors the alert-dedup subprocess timeout already used by
# podcast-smoke-test.py route_alert.
ALERT_DEDUP_TIMEOUT_SECONDS = 30
# Fallback only when monitor-tasks.json has no journey task to borrow from.
DEFAULT_SWEEP_TIMEOUT_SECONDS = 120
REASON_MAX_CHARS = 200

# The Roundtable start check runs for every waiting roundtable after the
# configured tasks. It is wired here, not in monitor-tasks.json: the F47
# check-in allows only its listed scripts to appear in that file.
ROUNDTABLE_CHECK_NAME = "roundtable_start_check"
ROUNDTABLE_CHECK_ARGV = ("group_record.py", "check", "--waiting")
ROUNDTABLE_CHECK_TIMEOUT_SECONDS = 120

DEFAULT_DB_REL = os.path.join(".openclaw", "podcast-engine", "podcast-engine.db")

_HANDLED_STATES = ("acknowledged", "resolved")

_TOKEN_PATTERNS = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1[redacted]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-.]*"), "[redacted]"),
    (re.compile(r"sk-[A-Za-z0-9]{10,}"), "[redacted]"),
    (re.compile(r"[A-Fa-f0-9]{32,}"), "[redacted]"),
)


# ---------------------------------------------------------------------------
# paths, time, small IO helpers
# ---------------------------------------------------------------------------
def _script_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _skill_root():
    return os.path.dirname(_script_dir())


def _default_state_dir():
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.expanduser("~/.openclaw/podcast-engine/state")


def _resolve_db_path(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), DEFAULT_DB_REL)


def _is_root():
    try:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    except Exception:
        return False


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


def _zone_from_config(cfg):
    """Client time zone from a skill config dict (top level or podcast_engine)."""
    if not isinstance(cfg, dict):
        return ""
    nodes = [cfg]
    if isinstance(cfg.get("podcast_engine"), dict):
        nodes.append(cfg["podcast_engine"])
    for node in nodes:
        holders = [node]
        if isinstance(node.get("client"), dict):
            holders.append(node["client"])
        for holder in holders:
            for key in ("time_zone", "timezone"):
                value = holder.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return ""


def _client_settings_zone():
    """Client's IANA zone from client settings, else "" when none is recorded.

    Sources: the skill config client.time_zone, then the provision ledger
    facts.timezone for this box's PODCAST_CLIENT_SLUG.
    """
    path = (os.environ.get("PODCAST_ENGINE_CONFIG") or "").strip()
    if not path:
        for name in ("podcast-engine.yaml", "podcast-engine.yml",
                     "podcast-engine.json", "config.yaml", "config.json"):
            candidate = os.path.join(_skill_root(), "config", name)
            if os.path.exists(candidate):
                path = candidate
                break
    if path and os.path.exists(path):
        if path.lower().endswith((".yaml", ".yml")):
            try:
                import yaml
                with open(path, "r", encoding="utf-8") as fh:
                    cfg = yaml.safe_load(fh)
            except Exception:
                cfg = None
        else:
            cfg = _read_json(path, None)
        zone = _zone_from_config(cfg)
        if zone:
            return zone
    slug = (os.environ.get("PODCAST_CLIENT_SLUG") or "").strip()
    ledger_dir = (os.environ.get("PODCAST_PROVISION_LEDGER_DIR")
                  or os.environ.get("PODCAST_LEDGER_DIR")
                  or "/tmp/podcast-provision")
    if slug and "/" not in slug and "\\" not in slug and slug not in (".", ".."):
        ledger = _read_json(os.path.join(ledger_dir, slug + ".json"), {})
        facts = ledger.get("facts") if isinstance(ledger, dict) else None
        if isinstance(facts, dict) and isinstance(facts.get("timezone"), str):
            return facts["timezone"].strip()
    return ""


def _client_timezone():
    """The client's own IANA time zone from client settings, or None (box local)."""
    name = (os.environ.get("PODCAST_CLIENT_TZ") or "").strip() or _client_settings_zone()
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        sys.stderr.write(
            "podcast_monitor: client time zone %r is not a known IANA zone; "
            "using the box local day\n" % name
        )
        return None


def _client_date(now_dt):
    """The calendar date of now_dt in the client's own time zone when one is set."""
    return now_dt.astimezone(_client_timezone()).date().isoformat()


def _fmt_number(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(f)) if f.is_integer() else str(f)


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


def _redact(text):
    s = str(text)
    for pattern, replacement in _TOKEN_PATTERNS:
        s = pattern.sub(replacement, s)
    return s


def _short_reason(text, max_chars=REASON_MAX_CHARS):
    s = _redact(text or "")
    s = " ".join(s.split())
    if len(s) > max_chars:
        s = s[: max_chars - 3].rstrip() + "..."
    return s


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
def _load_deadlines():
    """Read config/journey-deadlines.json (F43). Missing file returns {}."""
    path = os.path.join(_skill_root(), "config", "journey-deadlines.json")
    data = _read_json(path, {})
    if isinstance(data, dict):
        pe = data.get("podcast_engine")
        if isinstance(pe, dict):
            jd = pe.get("journey_deadlines")
            if isinstance(jd, dict):
                return jd
    return {}


def _load_tasks(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list) or not data:
        raise ValueError("monitor tasks must be a non-empty JSON list")
    tasks = []
    seen = set()
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError("task %d is not an object" % i)
        name = item.get("name")
        command = item.get("command")
        timeout = item.get("timeout_seconds")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("task %d has no name" % i)
        name = name.strip()
        if name in seen:
            raise ValueError("duplicate task name: %s" % name)
        if not isinstance(command, str) or not command.strip():
            raise ValueError("task %s has no command" % name)
        if (
            not isinstance(timeout, (int, float))
            or isinstance(timeout, bool)
            or timeout <= 0
        ):
            raise ValueError("task %s has an invalid timeout_seconds" % name)
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            raise ValueError("task %s command cannot be parsed: %s" % (name, exc))
        if not argv:
            raise ValueError("task %s has an empty command" % name)
        tasks.append(
            {
                "name": name,
                "command": command,
                "argv": argv,
                "timeout_seconds": timeout,
            }
        )
        seen.add(name)
    return tasks


# ---------------------------------------------------------------------------
# lookback window: start where the last good run ended, look back a little
# ---------------------------------------------------------------------------
def _monitor_overlap_minutes(deadlines):
    mon = deadlines.get("monitor") if isinstance(deadlines, dict) else None
    if isinstance(mon, dict):
        value = mon.get("every_minutes")
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and value > 0
        ):
            return float(value)
    return None


def _compute_lookback(previous_last_good, deadlines):
    previous = _parse_iso(previous_last_good)
    if previous is None:
        return None, None
    overlap = _monitor_overlap_minutes(deadlines)
    if overlap is None:
        return previous, None
    return previous - timedelta(minutes=overlap), overlap


def _augment_lookback_days(argv, lookback_since, now_dt):
    """Widen a task's --days window to cover a long gap since the last good run.

    A normal five-minute gap never changes the configured command. When the
    monitor was down for days, --days is raised so the gap plus the overlap is
    still scanned and no late event is missed."""
    if lookback_since is None:
        return list(argv)
    out = list(argv)
    for i in range(len(out) - 1):
        if out[i] == "--days":
            raw = out[i + 1]
            if raw.isdigit() and int(raw) > 0:
                gap_seconds = max(0.0, (now_dt - lookback_since).total_seconds())
                gap_days = int(math.ceil(gap_seconds / 86400.0))
                if gap_days > int(raw):
                    out[i + 1] = str(gap_days)
            break
    return out


# ---------------------------------------------------------------------------
# task runner
# ---------------------------------------------------------------------------
def _task_outcome(rc, stdout, stderr):
    if rc == 0:
        return True, "ok"
    detail = ""
    for stream in (stderr, stdout):
        if isinstance(stream, str):
            lines = [ln.strip() for ln in stream.splitlines() if ln.strip()]
            if lines:
                detail = lines[-1]
                break
    reason = "exit %d" % rc
    if detail:
        reason += ": " + detail
    return False, _short_reason(reason)


def _run_one_task(task, script_dir, env, now_dt, lookback_since):
    argv = task["argv"]
    script_token = argv[0]
    if os.path.isabs(script_token):
        script_path = script_token
    else:
        script_path = os.path.join(script_dir, script_token)
    if not os.path.isfile(script_path):
        # A task whose script is absent is off: ok is null (neither good nor
        # failed), and it never counts toward a good run (_overall_good).
        return {"ok": None, "reason": "script missing, skipped"}
    args = _augment_lookback_days(argv[1:], lookback_since, now_dt)
    cmd = [sys.executable, script_path] + args
    timeout = task["timeout_seconds"]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, env=env
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "timeout after %ss" % _fmt_number(timeout)}
    except OSError as exc:
        return {"ok": False, "reason": _short_reason("could not start: %s" % exc)}
    ok, reason = _task_outcome(proc.returncode, proc.stdout, proc.stderr)
    return {"ok": ok, "reason": reason}


# ---------------------------------------------------------------------------
# job database reads (read only)
# ---------------------------------------------------------------------------
def _connect_readonly(db_path):
    if not os.path.isfile(db_path):
        return None, "job database missing"
    try:
        uri = "file:%s?mode=ro" % urllib.parse.quote(db_path, safe="/")
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.execute("PRAGMA query_only = ON")
    except sqlite3.Error as exc:
        return None, _short_reason(str(exc))
    return conn, None


def _read_cases(db_path):
    conn, err = _connect_readonly(db_path)
    if conn is None:
        return None, err
    try:
        rows = conn.execute(
            "SELECT case_id, journey_id, client_id, show_name, contact_id, job_id, "
            "handoff, kind, state, owner, opened_at FROM podcast_cases"
        ).fetchall()
    except sqlite3.Error as exc:
        return None, _short_reason(str(exc))
    finally:
        conn.close()
    cases = []
    for row in rows:
        cases.append(
            {
                "case_id": row[0],
                "journey_id": row[1],
                "client_id": row[2],
                "show_name": row[3],
                "contact_id": row[4],
                "job_id": row[5],
                "handoff": row[6],
                "kind": row[7],
                "state": row[8],
                "owner": row[9],
                "opened_at": row[10],
            }
        )
    return cases, None


def _db_totals(db_path):
    conn, err = _connect_readonly(db_path)
    if conn is None:
        return None
    queries = {
        "journeys": "SELECT COUNT(*) FROM podcast_journey",
        "cases_open": "SELECT COUNT(*) FROM podcast_cases "
        "WHERE state IN ('open','acknowledged')",
        "cases_unacknowledged": "SELECT COUNT(*) FROM podcast_cases "
        "WHERE state = 'open'",
        "deliveries": "SELECT COUNT(*) FROM podcast_deliveries",
    }
    totals = {}
    try:
        for key, query in queries.items():
            try:
                totals[key] = conn.execute(query).fetchone()[0]
            except sqlite3.Error:
                totals[key] = None
    finally:
        conn.close()
    return totals


# ---------------------------------------------------------------------------
# case grouping helpers
# ---------------------------------------------------------------------------
def _is_unhandled(case):
    return str(case.get("state") or "open") not in _HANDLED_STATES


def _label(value, fallback="unknown"):
    s = str(value).strip() if value is not None else ""
    return s or fallback


def _group_key(case):
    return (
        _label(case.get("client_id")),
        _label(case.get("show_name")),
        _label(case.get("kind")),
    )


def _guest_key(case):
    for key in ("contact_id", "journey_id", "case_id"):
        value = case.get(key)
        if value is not None and str(value).strip():
            return (key, str(value).strip())
    return ("row", id(case))


def _owner_label(cases):
    owners = sorted(
        {
            str(c.get("owner")).strip()
            for c in cases
            if c.get("owner") is not None and str(c.get("owner")).strip()
        }
    )
    return ", ".join(owners) if owners else "operator"


def _oldest_wait_minutes(cases, now_dt):
    oldest = None
    for c in cases:
        dt = _parse_iso(c.get("opened_at"))
        if dt is not None and (oldest is None or dt < oldest):
            oldest = dt
    if oldest is None:
        return None
    return max(0, int((now_dt - oldest).total_seconds() // 60))


def _wait_minutes_since(opened_at, now_dt):
    dt = _parse_iso(opened_at)
    if dt is None:
        return None
    return max(0, int((now_dt - dt).total_seconds() // 60))


def _format_wait(minutes):
    return "unknown" if minutes is None else str(minutes)


# ---------------------------------------------------------------------------
# alert-dedup calls and the undelivered file
# ---------------------------------------------------------------------------
def _run_dedup(script_dir, argv_tail):
    dedup_path = os.path.join(script_dir, "alert-dedup.py")
    if not os.path.isfile(dedup_path):
        return None, "alert-dedup.py missing"
    cmd = [sys.executable, dedup_path] + argv_tail
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=ALERT_DEDUP_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return None, "alert-dedup timeout after %ss" % ALERT_DEDUP_TIMEOUT_SECONDS
    except OSError as exc:
        return None, _short_reason("alert-dedup could not start: %s" % exc)
    if proc.returncode == 0:
        return 0, ""
    detail = ""
    for stream in (proc.stderr, proc.stdout):
        if isinstance(stream, str) and stream.strip():
            lines = [ln.strip() for ln in stream.splitlines() if ln.strip()]
            if lines:
                detail = lines[-1]
                break
    msg = "rc=%d" % proc.returncode
    if detail:
        msg += " " + detail
    return proc.returncode, _short_reason(msg, 120)


def _load_undelivered(path):
    data = _read_json(path, [])
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("alerts"), list):
        return data["alerts"]
    return []


def _record_undelivered(path, entry):
    items = _load_undelivered(path)
    items.append(entry)
    try:
        _atomic_write_json(path, items, mode=0o600)
    except OSError as exc:
        sys.stderr.write("podcast_monitor: could not write %s (%s)\n" % (path, exc))


def _undelivered_entry(
    now_dt,
    client,
    service,
    failure_class,
    severity,
    message,
    episodes,
    owner,
    guests,
    oldest_wait,
    escalated,
    rc_or_error,
):
    return {
        "at": _iso(now_dt),
        "client": client,
        "service": service,
        "failure_class": failure_class,
        "severity": severity,
        "message": message,
        "episodes": list(episodes or []),
        "owner": owner,
        "affected_guests": guests,
        "oldest_wait_minutes": oldest_wait,
        "escalated": bool(escalated),
        "rc_or_error": rc_or_error,
    }


def _alert_group(key, cases, now_dt, script_dir, state_dir, undelivered_path):
    client, show, cause = key
    guests = len({_guest_key(c) for c in cases})
    oldest = _oldest_wait_minutes(cases, now_dt)
    owner = _owner_label(cases)
    message = (
        "Open cases for client %s, show %s, cause %s: %d guest(s) affected, "
        "oldest wait %s minutes, owner %s."
        % (client, show, cause, guests, _format_wait(oldest), owner)
    )
    argv_tail = [
        "raise",
        "--state-dir",
        state_dir,
        "--client",
        client,
        "--service",
        show,
        "--failure-class",
        cause,
        "--severity",
        "status",
        "--message",
        message,
        "--queued-count",
        str(guests),
    ]
    rc, detail = _run_dedup(script_dir, argv_tail)
    if rc != 0:
        entry = _undelivered_entry(
            now_dt,
            client,
            show,
            cause,
            "status",
            message,
            [],
            owner,
            guests,
            oldest,
            False,
            detail or "alert-dedup failed",
        )
        _record_undelivered(undelivered_path, entry)


def _alert_escalated(
    case, group_cases, wait_minutes, now_dt, script_dir, state_dir, undelivered_path
):
    client, show, cause = _group_key(case)
    case_id = _label(case.get("case_id"), "unknown-case")
    guests = len({_guest_key(c) for c in group_cases})
    oldest = _oldest_wait_minutes(group_cases, now_dt)
    owner = _owner_label(group_cases)
    message = (
        "ESCALATED: case %s has been unacknowledged for %d minutes. "
        "Client %s, show %s, cause %s: %d guest(s) affected, "
        "oldest wait %s minutes, owner %s."
        % (
            case_id,
            wait_minutes,
            client,
            show,
            cause,
            guests,
            _format_wait(oldest),
            owner,
        )
    )
    episode = "%s:escalated" % case_id
    argv_tail = [
        "raise",
        "--state-dir",
        state_dir,
        "--client",
        client,
        "--service",
        show,
        "--failure-class",
        cause,
        "--severity",
        "decision",
        "--episode",
        episode,
        "--message",
        message,
    ]
    rc, detail = _run_dedup(script_dir, argv_tail)
    if rc != 0:
        entry = _undelivered_entry(
            now_dt,
            client,
            show,
            cause,
            "decision",
            message,
            [episode],
            owner,
            guests,
            oldest,
            True,
            detail or "alert-dedup failed",
        )
        _record_undelivered(undelivered_path, entry)


def _recover_group(key, now_dt, script_dir, state_dir, undelivered_path):
    client, show, cause = key
    message = "No open cases remain for client %s, show %s, cause %s." % (
        client,
        show,
        cause,
    )
    argv_tail = [
        "recover",
        "--state-dir",
        state_dir,
        "--client",
        client,
        "--service",
        show,
        "--failure-class",
        cause,
        "--message",
        message,
    ]
    rc, detail = _run_dedup(script_dir, argv_tail)
    if rc != 0:
        entry = _undelivered_entry(
            now_dt,
            client,
            show,
            cause,
            "recovery",
            message,
            [],
            None,
            0,
            None,
            False,
            detail or "alert-dedup failed",
        )
        _record_undelivered(undelivered_path, entry)


def _escalation_threshold_minutes(deadlines):
    value = deadlines.get("case_unacknowledged_alert_again_minutes")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return None


def _process_alerts(
    db_path, state_dir, script_dir, undelivered_path, deadlines, checks_ok
):
    cases, err = _read_cases(db_path)
    if err:
        sys.stderr.write("podcast_monitor: alerts skipped (%s)\n" % err)
        return
    now_dt = _now_utc()
    open_groups = {}
    all_groups = {}
    for case in cases:
        key = _group_key(case)
        all_groups.setdefault(key, []).append(case)
        if _is_unhandled(case):
            open_groups.setdefault(key, []).append(case)

    # One status alert per group of unhandled cases. alert-dedup keeps repeats
    # and storm bursts quiet, and a handled group is never raised again.
    for key in sorted(open_groups):
        _alert_group(
            key, open_groups[key], now_dt, script_dir, state_dir, undelivered_path
        )

    # A case nobody acknowledged after the F43 deadline is sent again, marked
    # escalated. Decision severity bypasses the status dedup window, deduped
    # once per case through the episode key.
    threshold = _escalation_threshold_minutes(deadlines)
    if threshold is None:
        sys.stderr.write(
            "podcast_monitor: escalation skipped "
            "(journey-deadlines.json case_unacknowledged_alert_again_minutes missing)\n"
        )
    else:
        for key in sorted(open_groups):
            group_cases = open_groups[key]
            for case in sorted(group_cases, key=lambda x: str(x.get("case_id") or "")):
                if str(case.get("state") or "open") != "open":
                    continue
                wait = _wait_minutes_since(case.get("opened_at"), now_dt)
                if wait is not None and wait >= threshold:
                    _alert_escalated(
                        case,
                        group_cases,
                        wait,
                        now_dt,
                        script_dir,
                        state_dir,
                        undelivered_path,
                    )

    # Recovery: a group that had cases but none unhandled any more sends one
    # recovery notice, only after a run in which every required task and the
    # daily sweep really passed.
    if checks_ok:
        for key in sorted(set(all_groups) - set(open_groups)):
            _recover_group(key, now_dt, script_dir, state_dir, undelivered_path)


# ---------------------------------------------------------------------------
# daily sweep and day totals comparison
# ---------------------------------------------------------------------------
def _daily_timeout_seconds(tasks):
    for task in tasks:
        if os.path.basename(task["argv"][0]) == "journey.py":
            return task["timeout_seconds"]
    return DEFAULT_SWEEP_TIMEOUT_SECONDS


def _prior_day_totals(previous_daily, today):
    if not isinstance(previous_daily, dict):
        return None
    day = previous_daily.get("date")
    if day and day != today:
        totals = previous_daily.get("totals")
        return totals if isinstance(totals, dict) else None
    if not day and isinstance(previous_daily.get("previous_totals"), dict):
        return previous_daily.get("previous_totals")
    return None


def _daily_sweep(db_path, tasks, script_dir, env, previous_daily, now_dt):
    today = _client_date(now_dt)
    if (
        isinstance(previous_daily, dict)
        and previous_daily.get("date") == today
        and previous_daily.get("ok") is True
    ):
        return previous_daily
    carried = _prior_day_totals(previous_daily, today)
    script_path = os.path.join(script_dir, "journey.py")
    if not os.path.isfile(script_path):
        return {
            "date": None,
            "ok": None,
            "reason": "journey.py missing, skipped",
            "previous_totals": carried,
        }
    timeout = _daily_timeout_seconds(tasks)
    try:
        proc = subprocess.run(
            [sys.executable, script_path, "sweep", "--with-leads"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return {
            "date": None,
            "ok": False,
            "reason": "timeout after %ss" % _fmt_number(timeout),
            "previous_totals": carried,
        }
    except OSError as exc:
        return {
            "date": None,
            "ok": False,
            "reason": _short_reason("could not start: %s" % exc),
            "previous_totals": carried,
        }
    ok, reason = _task_outcome(proc.returncode, proc.stdout, proc.stderr)
    if not ok:
        return {
            "date": None,
            "ok": False,
            "reason": reason,
            "previous_totals": carried,
        }
    totals = _db_totals(db_path)
    delta = {}
    compared = "first_day"
    if isinstance(totals, dict) and isinstance(carried, dict):
        for key, value in totals.items():
            prior = carried.get(key)
            if isinstance(value, int) and isinstance(prior, int):
                delta[key] = value - prior
        if delta:
            compared = "decreased" if any(v < 0 for v in delta.values()) else "ok"
    return {
        "date": today,
        "ok": True,
        "reason": "ok",
        "totals": totals,
        "previous_totals": carried,
        "delta": delta,
        "compared": compared,
    }


# ---------------------------------------------------------------------------
# run command
# ---------------------------------------------------------------------------
def _overall_good(results, daily):
    """Good only when every required task really passed and the daily sweep did.

    A skipped task (ok null, its script absent), a task with no result, or a
    daily sweep whose ok is not true never counts as good.
    """
    if not results:
        return False
    if not all(task.get("ok") is True for task in results.values()):
        return False
    return isinstance(daily, dict) and daily.get("ok") is True


def cmd_run(args):
    tasks_path = args.tasks or os.path.join(
        _skill_root(), "config", "monitor-tasks.json"
    )
    try:
        tasks = _load_tasks(tasks_path)
    except (OSError, ValueError) as exc:
        sys.stderr.write(
            "podcast_monitor: could not load tasks from %s (%s)\n"
            % (tasks_path, exc)
        )
        return EXIT_USAGE

    db_path = _resolve_db_path(args.db_path)
    db_dir = os.path.dirname(db_path) or "."
    try:
        os.makedirs(db_dir, exist_ok=True)
    except OSError as exc:
        sys.stderr.write("podcast_monitor: could not create %s (%s)\n" % (db_dir, exc))
        return EXIT_USAGE

    status_path = os.path.join(db_dir, STATUS_FILENAME)
    undelivered_path = os.path.join(db_dir, UNDELIVERED_FILENAME)
    state_dir = (
        os.path.abspath(os.path.expanduser(args.state_dir))
        if args.state_dir
        else _default_state_dir()
    )
    script_dir = _script_dir()
    deadlines = _load_deadlines()

    previous = _read_json(status_path, {})
    if not isinstance(previous, dict):
        previous = {}
    previous_tasks = (
        previous.get("tasks") if isinstance(previous.get("tasks"), dict) else {}
    )

    run_start = _now_utc()
    lookback_since, overlap = _compute_lookback(
        previous.get("last_good_run"), deadlines
    )
    env = os.environ.copy()
    env["PODCAST_MONITOR_RUN_AT"] = _iso(run_start)
    if args.db_path:
        env["PODCAST_DB_PATH"] = db_path
    if previous.get("last_good_run"):
        env["PODCAST_MONITOR_LAST_SUCCESS"] = str(previous.get("last_good_run"))
    if lookback_since is not None:
        env["PODCAST_MONITOR_LOOKBACK_SINCE"] = _iso(lookback_since)
        env["PODCAST_MONITOR_LOOKBACK_MINUTES"] = _fmt_number(overlap or 0)

    results = {}
    run_tasks = list(tasks) + [{
        "name": ROUNDTABLE_CHECK_NAME,
        "command": " ".join(ROUNDTABLE_CHECK_ARGV),
        "argv": list(ROUNDTABLE_CHECK_ARGV),
        "timeout_seconds": ROUNDTABLE_CHECK_TIMEOUT_SECONDS,
    }]
    for task in run_tasks:
        outcome = _run_one_task(task, script_dir, env, run_start, lookback_since)
        prior = previous_tasks.get(task["name"])
        last_success = prior.get("last_success") if isinstance(prior, dict) else None
        if outcome["ok"] is True:
            last_success = _iso(_now_utc())
        results[task["name"]] = {
            "ok": outcome["ok"],
            "last_success": last_success,
            "reason": outcome["reason"],
        }

    daily = _daily_sweep(
        db_path, tasks, script_dir, env, previous.get("daily"), _now_utc()
    )
    all_ok = _overall_good(results, daily)
    checks_ok = all_ok
    _process_alerts(
        db_path, state_dir, script_dir, undelivered_path, deadlines, checks_ok
    )

    run_end = _now_utc()
    last_good = _iso(run_end) if all_ok else previous.get("last_good_run")
    status = {
        "last_run": _iso(run_end),
        "last_good_run": last_good,
        "lookback_since": _iso(lookback_since) if lookback_since is not None else None,
        "tasks": results,
        "daily": daily,
    }
    serialized = json.dumps(status, indent=2) + "\n"
    try:
        _atomic_write_json(status_path, status, mode=0o600)
    except OSError as exc:
        sys.stderr.write("podcast_monitor: could not write %s (%s)\n" % (status_path, exc))
        return EXIT_USAGE
    sys.stdout.write(serialized)
    return EXIT_OK if all_ok else EXIT_TASK_FAILED


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _build_parser():
    parser = argparse.ArgumentParser(
        prog="podcast_monitor.py",
        description=(
            "Five-minute monitor for the Podcast Production Engine (SPEC F46). "
            "Runs configured tasks, groups open cases and alerts through "
            "alert-dedup.py. Creates no scheduled job."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run every configured task once")
    run.add_argument(
        "--tasks",
        help="override path to monitor-tasks.json "
        "(default 58-podcast-production-engine/config/monitor-tasks.json)",
    )
    run.add_argument(
        "--db-path",
        help="override the job database path "
        "(default $PODCAST_DB_PATH or ~/.openclaw/podcast-engine/podcast-engine.db)",
    )
    run.add_argument(
        "--state-dir",
        help="override alert-dedup state dir "
        "(default $PODCAST_ENGINE_STATE_DIR or ~/.openclaw/podcast-engine/state)",
    )
    run.set_defaults(func=cmd_run)
    return parser


def main(argv=None):
    if _is_root():
        sys.stderr.write(
            "podcast_monitor: refusing to run as root (euid 0). Run as the node "
            "user so the gateway user owns podcast state.\n"
        )
        return EXIT_USAGE
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
