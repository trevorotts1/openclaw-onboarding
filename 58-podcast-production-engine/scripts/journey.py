#!/usr/bin/env python3
# =============================================================================
# 58-PODCAST-PRODUCTION-ENGINE :: JOURNEY RECORD, CASES AND STAGE DEADLINES (F43)
# -----------------------------------------------------------------------------
# One record of each guest's trip through the nine handoffs, started at the
# survey before any episode exists, and one list of open cases that stay open
# until they have an outcome. Never writes podcast_jobs (reads only).
#
# Tables created in the job database with CREATE TABLE IF NOT EXISTS:
#   podcast_journey     one row per handoff (1 to 9) a guest has reached
#   podcast_cases       open, acknowledged and resolved cases with an outcome
#   podcast_deliveries  delivery proof rows (sms or email), written by delivery
#                       record and read by sweep
#
# Commands (each prints one JSON object on stdout):
#   record          record or update one handoff row (direct args or --payload)
#   sweep           build and update journeys from intake ledger, job rows,
#                   intake-reconcile.json, intake-open-cases.json,
#                   destination.json, step receipts and delivery rows
#   sweep --with-leads  also read Convert and Flow contacts for handoffs 1 and 2
#   case open       open a case (never duplicates an open case for the same
#                   journey and handoff)
#   case ack        acknowledge a case (event case_acknowledged or direct args)
#   case resolve    close a case with an outcome (a case never closes by age)
#   case list       list cases
#   delivery record save a delivery proof row (delivery_sent payload or args)
#   delivery list   list delivery rows
#   recover         redo only the one missing step (recover_requested payload
#                   or direct args); publishing is never a recover action
#
# Database path: --db-path else PODCAST_DB_PATH else
#   ~/.openclaw/podcast-engine/podcast-engine.db (settings as podcast_state.py
#   connect: WAL, foreign_keys ON, busy_timeout 30s, file mode 0600).
# Intake ledger: --ledger-dir else PODCAST_LEDGER_DIR else
#   ~/.openclaw/state/podcast-engine/intake-ledger.
# Job folders: --state-dir else PODCAST_ENGINE_STATE_DIR else
#   ~/.openclaw/podcast-engine/state (jobs/<job_id>/...).
# Deadlines: config/journey-deadlines.json only; no timing value is typed here.
#
# The route_alert reference was read: cases are durable DB rows here and the
# alert grouping and dedup belong to the monitor (F46); this file never sends
# a message and never prints a secret.
#
# Stdlib only. Python 3.9+ (from __future__ import annotations). No em dashes.
# =============================================================================
"""Journey record, cases and stage deadlines for the Podcast Production Engine."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sqlite3
import statistics
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_ROOT = 3
EXIT_REFUSED = 4

HANDOFFS = (1, 2, 3, 4, 5, 6, 7, 8, 9)
JOURNEY_STATES = ("ok", "waiting_on_person", "late", "failed", "unknown")
CASE_STATES = ("open", "acknowledged", "resolved")
CASE_OPEN_STATES = ("open", "acknowledged")
DELIVERY_CHANNELS = ("sms", "email")
DELIVERY_STATES = ("sent", "delivered", "failed", "unconfirmed")
RECOVER_ACTIONS = ("refresh_link", "resend_delivery", "resume_upload")
# Recovery actions map to the one owed step they may redo. Step 15 (Publish to
# Podbean) is never a target here: publishing is never a recover action.
#   refresh_link    -> step 16 Link back (the step driver link-back executor)
#   resume_upload   -> step 14 Store media (the missing asset only)
#   resend_delivery -> step 17 per-contact workflow enrollment for the one
#                      failed or unconfirmed guest; never the step 18 operator
#                      delivery report
RECOVER_TARGETS = {
    "refresh_link": ("16",),
    "resend_delivery": ("17",),
    "resume_upload": ("14",),
}
# Receipt action labels mirror podcast_step_driver._checkpoint so recover uses
# the existing receipt/idempotency rows. Step 15 publish is deliberately absent.
RECEIPT_ACTIONS = {
    "14": "store-media", "16": "link-back", "17": "trigger-and-enroll",
}
# Step 14 asset key -> job output column that proves the asset was stored.
MEDIA_ASSET_URL_FIELDS = {
    "cover": "cover_image_url", "mp3": "mp3_media_url",
    "teaser": "book_teaser_url",
}
# Step 14 asset key -> upload_media.py job file path key.
MEDIA_ASSET_PATH_KEYS = {
    "cover": "cover_path", "mp3": "mp3_path", "teaser": "teaser_path",
}
MEDIA_ASSET_EXTENSIONS = {
    "cover": (".jpg", ".jpeg", ".png"), "mp3": (".mp3",), "teaser": (".pdf",),
}
# Evidence kinds a sweep may close again when its proof is later confirmed ok.
# Cases opened outside this set stay open until a person resolves them.
AUTO_RECOVER_KINDS = ("late", "failed", "missing", "ambiguous", "no_job", "link_mismatch")
# Mic-permission refusal keys recorded on handoff 6 by job_events.py
# _mic_refused. Every sweep rewrites the handoff 6 row, so these keys are
# carried into every handoff 6 evidence the sweep writes (each branch keeps
# its own proof and fields), the way handoff 8 keeps its recorded evidence.
MIC_CARRY_KEYS = (
    "mic_permission_refused", "refusals", "count", "screen", "day", "contact_id",
)

OWNER_BY_HANDOFF = {
    1: "operator", 2: "operator", 3: "operator", 4: "engine", 5: "engine",
    6: "engine", 7: "operator", 8: "operator", 9: "operator",
}
NEXT_BY_HANDOFF = {
    1: "handoff 2 lead to survey", 2: "handoff 3 survey to OpenClaw",
    3: "handoff 4 intake to job", 4: "handoff 5 writing and artwork",
    5: "handoff 6 voice and audio", 6: "handoff 7 publishing",
    7: "handoff 8 link back", 8: "handoff 9 delivery", 9: "reached",
}

# Canonical step order and names (mirrors podcast_step_driver.py).
STEP_NAMES = {
    "1": "Ingest", "2": "Select engines", "3": "Research assistant stage",
    "4": "Size", "5": "Blueprint", "6": "Draft", "7": "Improvement pass",
    "8": "Read-aloud pass", "9": "Quality control (episode gate)",
    "10": "Cover art", "11": "Audio", "12": "Documents", "12.5": "Show notes",
    "13": "Book teaser", "14": "Store media", "15": "Publish to Podbean",
    "16": "Link back", "17": "Trigger and enroll", "18": "Deliver",
}
WRITING_STEPS = ("3", "4", "5", "6", "7", "8")
WRITING_REQUIRED = ("4", "5", "6", "7", "8")

STAGE_RANK = {
    "received": 0, "researching": 1, "writing": 2, "in_qc": 3,
    "generating_art": 4, "producing_audio": 5, "publishing": 6,
    "enrolling": 7, "complete": 8,
}
HELD_STATUSES = ("blocked_standing", "queued_credit_out")

REF_KEYS = (
    "invitation_id", "invitationId", "submission_id", "submissionId",
    "submission_ref", "submissionRef", "survey_submission_id",
    "surveySubmissionId",
)
# A lead's source id is the proof; a label like an ad name is fallback only.
LEAD_SOURCE_ID_KEYS = ("sourceId", "source_id", "attributionSourceId")
LEAD_SOURCE_KEYS = (
    "sourceId", "source_id", "attributionSourceId", "source", "leadSource",
    "lead_source", "attributionSource", "lastAttributionSource",
)
JOB_COLUMNS = (
    "job_id", "client_id", "location_id", "contact_id",
    "submission_fingerprint", "invitation_id", "show_name", "host_name",
    "submitter_first_name", "submitter_last_name", "episode_description",
    "episode_package_url", "speech_script_url", "book_teaser_url",
    "mode", "style", "status", "resume_stage", "hold_reason", "gate",
    "attempt_count", "failed_step", "last_error", "queue_state",
    "created_at", "updated_at", "completed_at", "publish_timestamp",
    "podbean_permalink", "episode_title", "episode_number",
    "mp3_media_url", "mp3_media_key", "cover_image_url",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS podcast_journey (
  journey_id     TEXT NOT NULL,
  client_id      TEXT,
  show_name      TEXT,
  contact_id     TEXT,
  submission_ref TEXT,
  invitation_id  TEXT,
  job_id         TEXT,
  handoff        INTEGER NOT NULL CHECK (handoff BETWEEN 1 AND 9),
  state          TEXT NOT NULL CHECK (state IN ('ok','waiting_on_person','late','failed','unknown')),
  evidence       TEXT,
  happened_at    TEXT,
  expected_next  TEXT,
  deadline_at    TEXT,
  owner          TEXT,
  updated_at     TEXT NOT NULL,
  PRIMARY KEY (journey_id, handoff)
);
CREATE INDEX IF NOT EXISTS idx_pjourney_job ON podcast_journey(job_id);
CREATE INDEX IF NOT EXISTS idx_pjourney_contact ON podcast_journey(contact_id);
CREATE INDEX IF NOT EXISTS idx_pjourney_state ON podcast_journey(state);

CREATE TABLE IF NOT EXISTS podcast_cases (
  case_id           TEXT PRIMARY KEY,
  journey_id        TEXT,
  client_id         TEXT,
  show_name         TEXT,
  contact_id        TEXT,
  job_id            TEXT,
  handoff           INTEGER CHECK (handoff IS NULL OR handoff BETWEEN 1 AND 9),
  kind              TEXT NOT NULL,
  state             TEXT NOT NULL CHECK (state IN ('open','acknowledged','resolved')),
  owner             TEXT,
  opened_at         TEXT NOT NULL,
  acknowledged_by   TEXT,
  acknowledged_at   TEXT,
  last_checked_at   TEXT,
  last_action       TEXT,
  last_action_by    TEXT,
  last_action_at    TEXT,
  outcome           TEXT,
  resolved_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_pcases_state ON podcast_cases(state, opened_at);
CREATE INDEX IF NOT EXISTS idx_pcases_job ON podcast_cases(job_id);
CREATE INDEX IF NOT EXISTS idx_pcases_journey ON podcast_cases(journey_id);

CREATE TABLE IF NOT EXISTS podcast_deliveries (
  delivery_id TEXT PRIMARY KEY,
  job_id      TEXT NOT NULL,
  contact_id  TEXT,
  channel     TEXT NOT NULL CHECK (channel IN ('sms','email')),
  message_ref TEXT,
  state       TEXT NOT NULL CHECK (state IN ('sent','delivered','failed','unconfirmed')),
  at          TEXT,
  checked_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_pdeliveries_job ON podcast_deliveries(job_id, contact_id);
"""


class _UsageError(Exception):
    """Bad arguments or bad payload. Exit code 2."""


class _Refused(Exception):
    """A rule refused the action. Exit code 4."""


class _ConfigError(Exception):
    """journey-deadlines.json is missing or invalid. Fail closed."""


class _RecoverRefused(Exception):
    """Recover refused with a JSON payload that must be printed."""

    def __init__(self, payload):
        Exception.__init__(self, payload.get("outcome") or "recover refused")
        self.payload = payload


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError(message)


# ---------------------------------------------------------------------------
# Time helpers (UTC Z strings everywhere this file writes)
# ---------------------------------------------------------------------------

def _now_dt():
    return datetime.now(timezone.utc)


def _fmt(dt):
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(value):
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    dt = None
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _max_ts(a, b):
    ta = _parse_ts(a)
    tb = _parse_ts(b)
    if ta is None:
        return b if isinstance(b, str) else (a if isinstance(a, str) else None)
    if tb is None:
        return a
    return a if ta >= tb else b


def _norm_ts_arg(value, label):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _UsageError(label + " must be an ISO timestamp string")
    dt = _parse_ts(value)
    if dt is None:
        raise _UsageError(label + " is not a readable timestamp")
    return _fmt(dt)


def _text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return ""


# ---------------------------------------------------------------------------
# Config: config/journey-deadlines.json only
# ---------------------------------------------------------------------------

def _config_path():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "config", "journey-deadlines.json")


def _load_cfg():
    path = _config_path()
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise _ConfigError("journey-deadlines.json unreadable: %s" % exc)
    block = None
    if isinstance(data, dict) and isinstance(data.get("podcast_engine"), dict):
        block = data["podcast_engine"].get("journey_deadlines")
    if not isinstance(block, dict):
        raise _ConfigError("journey-deadlines.json lacks podcast_engine.journey_deadlines")
    return block


def _cfg_num(block, key):
    value = block.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise _ConfigError("journey-deadlines.json lacks numeric " + str(key))
    return float(value)


def _stage_rule(block, name):
    rule = block.get(name)
    if not isinstance(rule, dict):
        raise _ConfigError("journey-deadlines.json lacks stage rule " + name)
    return {
        "sample_size": int(_cfg_num(rule, "sample_size")),
        "multiplier": _cfg_num(rule, "multiplier"),
        "minimum_finished_jobs": int(_cfg_num(rule, "minimum_finished_jobs")),
        "fallback_minutes": _cfg_num(rule, "fallback_minutes"),
    }


def _recover_overlap_minutes(block):
    value = block.get("recover_overlap_minutes")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        # The 2 minute guard is a feature-card value (step 13), not a timing
        # table value. It is read from the config when the key is present.
        return 2.0
    return float(value)


# ---------------------------------------------------------------------------
# Path and connection helpers (same settings as podcast_state.py connect)
# ---------------------------------------------------------------------------

def _resolve_db_path(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "podcast-engine",
                        "podcast-engine.db")


def _resolve_ledger_dir(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_LEDGER_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "state",
                        "podcast-engine", "intake-ledger")


def _resolve_state_dir(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "podcast-engine",
                        "state")


def _connect(db_path):
    directory = os.path.dirname(os.path.abspath(db_path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, mode=0o700, exist_ok=True)
    fresh = not os.path.exists(db_path)
    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.executescript(SCHEMA)
    if fresh and os.path.exists(db_path):
        try:
            os.chmod(db_path, 0o600)
        except OSError:
            pass
    return conn


@contextmanager
def _immediate(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------

def _ev(obj):
    if isinstance(obj, str):
        return obj[:8000]
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))[:8000]


def _ev_obj(text):
    if not isinstance(text, str) or not text.strip():
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _read_json_quiet(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _collect_refs(obj, out=None, depth=0):
    out = set() if out is None else out
    if depth > 4:
        return out
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key) in REF_KEYS and isinstance(value, (str, int)) and not isinstance(value, bool):
                if str(value).strip():
                    out.add(str(value).strip())
            elif isinstance(value, (dict, list)):
                _collect_refs(value, out, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _collect_refs(item, out, depth + 1)
    return out


# ---------------------------------------------------------------------------
# Job database reads (READ ONLY: SELECT from podcast_jobs, never a write)
# ---------------------------------------------------------------------------

def _read_jobs(conn):
    if not _table_exists(conn, "podcast_jobs"):
        return []
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(podcast_jobs)").fetchall()]
    wanted = [c for c in (("product",) + JOB_COLUMNS) if c in cols]
    if not wanted:
        return []
    rows = conn.execute("SELECT %s FROM podcast_jobs" % ", ".join(wanted)).fetchall()
    return [dict(r) for r in rows]


def _read_job(conn, job_id):
    if not job_id:
        return None
    if not _table_exists(conn, "podcast_jobs"):
        return None
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(podcast_jobs)").fetchall()]
    wanted = [c for c in (("product",) + JOB_COLUMNS) if c in cols]
    if "job_id" not in wanted:
        return None
    row = conn.execute(
        "SELECT %s FROM podcast_jobs WHERE job_id = ?" % ", ".join(wanted), (job_id,)
    ).fetchone()
    return dict(row) if row is not None else None


def _job_receipts(conn, job_id):
    complete = set()
    latest = {}
    begun = {}
    if not _table_exists(conn, "podcast_step_receipts"):
        return {"complete": complete, "latest": latest, "begun": begun}
    rows = conn.execute(
        "SELECT step, action, state, begun_at, completed_at "
        "FROM podcast_step_receipts WHERE job_id = ?", (job_id,)
    ).fetchall()
    for row in rows:
        if (row["state"] or "") != "complete":
            continue
        step = str(row["step"])
        complete.add(step)
        stamp = row["completed_at"] or row["begun_at"]
        if stamp:
            latest[step] = _max_ts(latest.get(step), stamp)
        started = _parse_ts(row["begun_at"])
        if started is not None:
            prev_started = _parse_ts(begun.get(step))
            if prev_started is None or started < prev_started:
                begun[step] = row["begun_at"]
    return {"complete": complete, "latest": latest, "begun": begun}


def _job_artifacts(conn, job_id):
    out = {}
    if not _table_exists(conn, "podcast_step_artifacts"):
        return out
    rows = conn.execute(
        "SELECT step, kind, sha256, recorded_at FROM podcast_step_artifacts "
        "WHERE job_id = ?", (job_id,)
    ).fetchall()
    for row in rows:
        step = str(row["step"])
        out.setdefault(step, []).append({
            "kind": _text(row["kind"]), "sha256": _text(row["sha256"]),
            "recorded_at": row["recorded_at"],
        })
    return out


def _judge_artifact_content(conn, job_id):
    if not _table_exists(conn, "podcast_step_artifacts"):
        return None
    row = conn.execute(
        "SELECT content_json FROM podcast_step_artifacts "
        "WHERE job_id = ? AND step = '9' ORDER BY recorded_at DESC LIMIT 1", (job_id,)
    ).fetchone()
    if row is None or not row["content_json"]:
        return None
    try:
        data = json.loads(row["content_json"])
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


def _guest_readiness(conn, job_id):
    """Guest sample readiness from the wave 4 tables when they exist."""
    if not _table_exists(conn, "podcast_speakers"):
        return None
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(podcast_speakers)").fetchall()}
    if "sample_state" not in cols or "role" not in cols:
        return None
    select = ["speaker_index", "role", "included", "sample_state"]
    if "answers_state" in cols:
        select.append("answers_state")
    rows = conn.execute(
        "SELECT %s FROM podcast_speakers WHERE job_id = ?" % ", ".join(select), (job_id,)
    ).fetchall()
    guests = []
    for row in rows:
        if (row["role"] or "") != "guest":
            continue
        inc = row["included"]
        if inc is not None and int(inc) == 0:
            continue
        guests.append(row)
    if not guests:
        return None
    waiting = 0
    for row in guests:
        ready = (row["sample_state"] or "") == "ready"
        if ready and "answers_state" in row.keys():
            state = row["answers_state"]
            if state is not None and str(state) not in ("", "finished"):
                ready = False
        if not ready:
            waiting += 1
    return {"guests": len(guests), "ready": len(guests) - waiting, "waiting": waiting}


# ---------------------------------------------------------------------------
# Intake ledger, reconcile files, job folders, deliveries
# ---------------------------------------------------------------------------

def _payload_meta(payload):
    meta = {}
    if not isinstance(payload, dict):
        return meta
    inv = payload.get("invitation_id") or payload.get("invitationId") or payload.get("podcast_invitation_id")
    if isinstance(inv, (str, int)) and not isinstance(inv, bool) and str(inv).strip():
        meta["invitation_id"] = str(inv).strip()
    sub = ""
    for key in ("submission_ref", "submissionRef", "submission_id", "submissionId",
                "survey_submission_id", "surveySubmissionId"):
        value = payload.get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
            sub = str(value).strip()
            break
    if sub:
        meta["submission_ref"] = sub
    for key in ("show_name", "mode", "style", "episode_type"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            meta[key] = value.strip()
    meta["refs"] = sorted(_collect_refs(payload))
    return meta


def _read_ledger(ledger_dir):
    out = []
    try:
        names = sorted(os.listdir(ledger_dir))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json") or name.endswith(".payload.json"):
            continue
        if name.startswith(".") or ".tmp-" in name:
            continue
        path = os.path.join(ledger_dir, name)
        rec = _read_json_quiet(path)
        fallback_key = name[:-5]
        if not isinstance(rec, dict):
            out.append({"job_key": fallback_key, "error": "unreadable record",
                        "record": {}, "meta": {}, "contact_id": "", "location_id": "",
                        "state": "", "received_at": None, "updated_at": None})
            continue
        job_key = _text(rec.get("job_key")) or fallback_key
        pname = rec.get("canonical_payload_path")
        if not isinstance(pname, str) or not pname or os.path.basename(pname) != pname:
            pname = job_key + ".payload.json"
        payload = _read_json_quiet(os.path.join(ledger_dir, pname))
        out.append({
            "job_key": job_key,
            "record": rec,
            "meta": _payload_meta(payload),
            "contact_id": _text(rec.get("contact_id")),
            "location_id": _text(rec.get("location_id")),
            "state": _text(rec.get("state")),
            "received_at": rec.get("received_at"),
            "updated_at": rec.get("updated_at"),
        })
    return out


def _read_intake_cases(path):
    if not os.path.isfile(path):
        return [], ""
    data = _read_json_quiet(path)
    if data is None:
        return None, "intake open cases unreadable"
    if isinstance(data, dict):
        data = data.get("cases")
    if not isinstance(data, list):
        return None, "intake open cases unreadable"
    return [x for x in data if isinstance(x, dict)], ""


def _read_destination(state_dir, job_id):
    path = os.path.join(state_dir, "jobs", job_id, "destination.json")
    data = _read_json_quiet(path)
    if not isinstance(data, dict):
        return {"status": "unknown", "reason": "destination.json missing or unreadable"}
    status = data.get("status")
    if status not in ("ok", "missing", "ambiguous"):
        status = "unknown"
    return {
        "status": status,
        "channel_present": bool(_text(data.get("channel_id"))),
        "checked_at": data.get("checked_at"),
    }


def _job_folder_facts(state_dir, job_id):
    job_dir = os.path.join(state_dir, "jobs", job_id)
    facts = {"cover_receipt": False, "audio_progress": None}
    cover = _read_json_quiet(os.path.join(job_dir, "cover-receipt.json"))
    if isinstance(cover, dict) and _text(cover.get("cover_path")):
        facts["cover_receipt"] = True
    progress = _read_json_quiet(os.path.join(job_dir, "audio-progress.json"))
    if isinstance(progress, dict):
        facts["audio_progress"] = {
            "state": progress.get("state"),
            "turns_done": progress.get("turns_done"),
            "turns_total": progress.get("turns_total"),
            "last_progress": progress.get("last_progress"),
        }
    facts["cast_present"] = os.path.isfile(os.path.join(job_dir, "cast.json"))
    facts["guest_words_present"] = os.path.isfile(os.path.join(job_dir, "guest-words-report.json"))
    return facts


def _read_deliveries(conn, job_id=None, contact_id=None, channel=None):
    clauses = []
    params = []
    if job_id:
        clauses.append("job_id = ?")
        params.append(job_id)
    if contact_id:
        clauses.append("contact_id = ?")
        params.append(contact_id)
    if channel:
        clauses.append("channel = ?")
        params.append(channel)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        "SELECT delivery_id, job_id, contact_id, channel, message_ref, state, at, checked_at "
        "FROM podcast_deliveries" + where + " ORDER BY job_id, contact_id, channel, at, delivery_id",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def _read_all_journey(conn):
    out = {}
    for row in conn.execute("SELECT * FROM podcast_journey").fetchall():
        d = dict(row)
        out.setdefault(d["journey_id"], {})[int(d["handoff"])] = d
    return out


def _read_journey_rows(conn, journey_id=None, job_id=None):
    clauses = []
    params = []
    if journey_id:
        clauses.append("journey_id = ?")
        params.append(journey_id)
    if job_id:
        clauses.append("job_id = ?")
        params.append(job_id)
    if not clauses:
        return []
    rows = conn.execute(
        "SELECT * FROM podcast_journey WHERE " + " OR ".join(clauses) +
        " ORDER BY journey_id, handoff", params
    ).fetchall()
    return [dict(r) for r in rows]


def _read_case(conn, case_id):
    row = conn.execute("SELECT * FROM podcast_cases WHERE case_id = ?", (case_id,)).fetchone()
    return dict(row) if row is not None else None


# ---------------------------------------------------------------------------
# Stage duration rule: twice the middle finish time of the last sample,
# or the fallback until enough finished jobs of that product exist.
# ---------------------------------------------------------------------------

def _product_of(job):
    product = _text(job.get("product"))
    if product:
        return product
    return _text(job.get("mode")) or "basic"


def _writing_finish(arts, latest):
    """Step-own finish time of the writing and artwork stage."""
    done_at = None
    for step in WRITING_STEPS + ("9", "10"):
        if step in latest:
            done_at = _max_ts(done_at, latest[step])
    for step in ("9", "10"):
        for item in arts.get(step) or []:
            done_at = _max_ts(done_at, item.get("recorded_at"))
    return done_at


def _audio_finish(latest):
    """Step-own finish time of the voice and audio stage."""
    done_at = None
    for step in ("11", "14"):
        if step in latest:
            done_at = _max_ts(done_at, latest[step])
    return done_at


def _finished_durations(conn, jobs):
    """Per-stage durations from each step's own begun and completed times."""
    groups = {}
    for job in jobs:
        if (job.get("status") or "") != "complete":
            continue
        job_id = _text(job.get("job_id"))
        if not job_id:
            continue
        receipts = _job_receipts(conn, job_id)
        latest = receipts["latest"]
        begun = receipts["begun"]
        arts = _job_artifacts(conn, job_id)
        product = _product_of(job)
        starts = [_parse_ts(begun.get(step)) for step in WRITING_STEPS]
        starts = [t for t in starts if t is not None]
        finish = _parse_ts(_writing_finish(arts, latest))
        if starts and finish is not None:
            minutes = (finish - min(starts)).total_seconds() / 60.0
            if minutes >= 0:
                groups.setdefault(product, {}).setdefault("writing", []).append(
                    (finish, minutes))
        audio_start = _parse_ts(begun.get("11"))
        audio_finish = _parse_ts(_audio_finish(latest))
        if audio_start is not None and audio_finish is not None:
            minutes = (audio_finish - audio_start).total_seconds() / 60.0
            if minutes >= 0:
                groups.setdefault(product, {}).setdefault("audio", []).append(
                    (audio_finish, minutes))
    out = {}
    for product, stages in groups.items():
        for stage, items in stages.items():
            items.sort(key=lambda pair: pair[0])
            out.setdefault(stage, {})[product] = [minutes for _done, minutes in items]
    return out


def _stage_durations(conn, jobs, cfg):
    groups = _finished_durations(conn, jobs)
    rules = {
        "writing": _stage_rule(cfg, "writing"),
        "audio": _stage_rule(cfg, "audio"),
    }
    result = {}
    for stage, rule in rules.items():
        per_product = {}
        for product, durations in (groups.get(stage) or {}).items():
            if len(durations) < rule["minimum_finished_jobs"]:
                per_product[product] = rule["fallback_minutes"]
                continue
            sample = durations[-rule["sample_size"]:] if rule["sample_size"] > 0 else durations
            per_product[product] = statistics.median(sample) * rule["multiplier"]
        result[stage] = per_product
    return result


def _stage_minutes(durations, stage, job, cfg):
    rule = _stage_rule(cfg, stage)
    per_product = durations.get(stage) or {}
    return per_product.get(_product_of(job), rule["fallback_minutes"])


# ---------------------------------------------------------------------------
# Journey identity
# ---------------------------------------------------------------------------

def _journey_id_for_job(job):
    fp = _text(job.get("submission_fingerprint"))
    key = fp if fp.startswith("pd-") else ("job-" + _text(job.get("job_id")))
    return "jrn-" + key


def _merge_journey_id(conn, old_id, new_id):
    if not old_id or not new_id or old_id == new_id:
        return
    rows = conn.execute(
        "SELECT handoff FROM podcast_journey WHERE journey_id = ?", (old_id,)
    ).fetchall()
    for row in rows:
        exists = conn.execute(
            "SELECT 1 FROM podcast_journey WHERE journey_id = ? AND handoff = ?",
            (new_id, row["handoff"]),
        ).fetchone()
        if exists:
            conn.execute(
                "DELETE FROM podcast_journey WHERE journey_id = ? AND handoff = ?",
                (old_id, row["handoff"]),
            )
        else:
            conn.execute(
                "UPDATE podcast_journey SET journey_id = ? WHERE journey_id = ? AND handoff = ?",
                (new_id, old_id, row["handoff"]),
            )
    conn.execute(
        "UPDATE podcast_cases SET journey_id = ? WHERE journey_id = ?", (new_id, old_id)
    )


def _match_intake_case_to_ledger(case, ledger_recs):
    contact_id = _text(case.get("contact_id"))
    if not contact_id:
        return None
    refs = set()
    raw_refs = case.get("refs")
    if isinstance(raw_refs, list):
        for item in raw_refs:
            if isinstance(item, (str, int)) and not isinstance(item, bool) and str(item).strip():
                refs.add(str(item).strip())
    for key in ("submission_id", "invitation_id"):
        value = _text(case.get(key))
        if value:
            refs.add(value)
    submitted = _parse_ts(case.get("submitted_at") or case.get("first_seen_at"))
    ref_match = None
    time_candidates = []
    for rec in ledger_recs:
        if rec.get("error") or not rec.get("job_key"):
            continue
        if rec.get("contact_id") != contact_id:
            continue
        meta = rec.get("meta") or {}
        if refs and refs.intersection(meta.get("refs") or []):
            if ref_match is None:
                ref_match = rec
            continue
        received = _parse_ts(rec.get("received_at"))
        if submitted is not None and received is not None:
            low = submitted - timedelta(hours=1)
            high = submitted + timedelta(hours=24)
            if low <= received <= high:
                time_candidates.append((abs((received - submitted).total_seconds()), rec))
    if ref_match is not None:
        return ref_match
    if time_candidates:
        time_candidates.sort(key=lambda pair: (pair[0], pair[1].get("job_key") or ""))
        return time_candidates[0][1]
    return None


# ---------------------------------------------------------------------------
# Lead reads (only sweep --with-leads, once a day; read only, fail closed)
# ---------------------------------------------------------------------------

def _safe_http():
    import importlib.util
    import pathlib
    import types
    roots = [
        *pathlib.Path(__file__).resolve().parents,
        pathlib.Path(os.path.expanduser("~/.openclaw/skills")),
        pathlib.Path("/data/.openclaw/skills"),
    ]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            try:
                spec = importlib.util.spec_from_file_location("safe_http", helper)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                pass
    import urllib.request

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    return types.SimpleNamespace(open_keyed=open_keyed)


def _source_env_names(names):
    missing = [n for n in names if not os.environ.get(n, "").strip()]
    if not missing:
        return
    path = os.environ.get("SECRETS_ENV") or os.path.expanduser("~/.openclaw/secrets/.env")
    if not os.path.isfile(path):
        return
    wanted = set(missing)
    loaded = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key in wanted and key not in loaded:
                    loaded[key] = value.strip().strip('"').strip("'")
    except OSError:
        return
    for key, value in loaded.items():
        if value and not os.environ.get(key, "").strip():
            os.environ[key] = value


def _public_engine_root():
    from pathlib import Path
    here = Path(__file__).resolve()
    candidates = []
    env = os.environ.get("GHL_PUBLIC_ENGINE_PATH", "").strip()
    if env:
        candidates.append(Path(env).expanduser())
    candidates.append(here.parents[2] / "44-convert-and-flow-operator" / "tools" / "engine")
    candidates.append(Path.home() / ".openclaw" / "skills" / "44-convert-and-flow-operator" / "tools" / "engine")
    for root in candidates:
        if (root / "cli_anything" / "gohighlevel" / "public" / "__init__.py").is_file():
            return root
    return None


def _ghl_ctx(location):
    root = _public_engine_root()
    if root is None:
        return None, "public adapter package not found"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from cli_anything.gohighlevel.public import PublicGhlAdapter
        from cli_anything.gohighlevel.public.auth import (
            AuthKind, LOCATION_PIT_ALIASES, TenantBinding, resolve_auth,
        )
        from cli_anything.gohighlevel.public.capability import load_capability_record
        from cli_anything.gohighlevel.public.transport import RequestsTransport
        from cli_anything.gohighlevel.public.workflow_v4 import RecordingTransport
    except Exception:
        return None, "public adapter import failed"
    _source_env_names(list(LOCATION_PIT_ALIASES) + ["GHL_LOCATION_PIT_FILE"])
    try:
        auth = resolve_auth(kind=AuthKind.location_pit, location_id=location,
                            prefer_engine_tenant=True)
    except Exception as exc:
        rule = getattr(exc, "rule", "")
        if rule == "credential_missing":
            return None, "location credential missing"
        return None, "credential resolution failed"
    open_keyed = _safe_http().open_keyed

    def opener(request, timeout=None):
        request.add_header("User-Agent", "Mozilla/5.0")
        return open_keyed(request, timeout=timeout)

    try:
        gate = load_capability_record(tenant=location)
        recorder = RecordingTransport(RequestsTransport(opener=opener))
        adapter = PublicGhlAdapter(auth=auth, transport=recorder, capability=gate,
                                   default_timeout_s=15.0)
        tenant = TenantBinding(location_id=location, source="cli:journey")
    except Exception:
        return None, "public adapter setup failed"
    return (adapter, recorder, tenant, time.monotonic() + 45.0), ""


def _ghl_get_contact(ctx, contact_id):
    adapter, recorder, tenant, deadline = ctx
    remaining = deadline - time.monotonic()
    if remaining <= 0.5:
        return None, "time budget exceeded"
    mark = len(recorder.records)
    try:
        result = adapter.call(operation_id="contacts.get", tenant=tenant,
                              path_params={"contactId": contact_id},
                              timeout_s=min(20.0, remaining))
    except Exception as exc:
        rule = getattr(exc, "rule", "")
        if rule:
            return None, "contacts.get refused: %s" % rule
        return None, "contacts.get call failed"
    status = getattr(result.status, "value", str(result.status))
    if status != "ok":
        http_status = getattr(result, "http_status", None)
        if http_status == 404:
            return None, "contact not found"
        if http_status:
            return None, "contacts.get http %s" % http_status
        error = dict(getattr(result, "error", None) or {})
        return None, "contacts.get refused: %s" % (error.get("rule") or status)
    if mark >= len(recorder.records):
        return None, "contacts.get returned no response"
    record = recorder.records[mark]
    if record.error_kind != "none" or record.status != 200 or not record.body:
        return None, "contacts.get response unreadable"
    try:
        body = json.loads(record.body.decode("utf-8"))
    except Exception:
        return None, "contacts.get response was not JSON"
    if isinstance(body, dict) and isinstance(body.get("contact"), dict):
        return body["contact"], ""
    return (body if isinstance(body, dict) else {}), ""


def _lead_source_detail(contact):
    for key in LEAD_SOURCE_KEYS:
        if key not in contact:
            continue
        value = contact.get(key)
        if isinstance(value, dict):
            for sub in ("id", "sourceId", "source_id", "attributionSourceId",
                        "name", "value"):
                text = _text(value.get(sub))
                if text:
                    is_id = sub in ("id", "sourceId", "source_id",
                                    "attributionSourceId")
                    return {"text": text[:120], "is_id": is_id, "key": key}
        elif isinstance(value, (str, int)) and not isinstance(value, bool):
            text = str(value).strip()
            if text:
                return {"text": text[:120],
                        "is_id": key in LEAD_SOURCE_ID_KEYS, "key": key}
    return {"text": "", "is_id": False, "key": ""}


def _lead_source_of(contact):
    return _lead_source_detail(contact)["text"]


def _collect_contact_targets(jobs, ledger, cases):
    targets = {}
    for job in jobs:
        cid = _text(job.get("contact_id"))
        if cid:
            targets.setdefault(cid, _text(job.get("location_id")))
    for rec in ledger:
        if rec.get("error"):
            continue
        cid = rec.get("contact_id")
        if cid:
            targets.setdefault(cid, rec.get("location_id") or "")
    for case in cases or []:
        cid = _text(case.get("contact_id"))
        if cid:
            targets.setdefault(cid, "")
    return targets


def _leads_lookup(targets):
    results = {}
    ctx_cache = {}
    for cid in sorted(targets):
        location = targets.get(cid) or ""
        if not location:
            results[cid] = {"status": "unknown", "reason": "location unknown"}
            continue
        try:
            if location not in ctx_cache:
                ctx_cache[location] = _ghl_ctx(location)
            ctx, why = ctx_cache[location]
            if ctx is None:
                results[cid] = {"status": "unknown", "reason": why}
                continue
            contact, why = _ghl_get_contact(ctx, cid)
        except Exception:
            results[cid] = {"status": "unknown", "reason": "contact read failed"}
            continue
        if contact is None:
            results[cid] = {"status": "unknown", "reason": why}
            continue
        detail = _lead_source_detail(contact)
        source = detail["text"]
        results[cid] = {"status": "ok", "contact_found": True,
                        "lead_source": source, "lead_source_present": bool(source),
                        "lead_source_is_id": bool(detail["is_id"])}
    return results


# ---------------------------------------------------------------------------
# Case helpers
# ---------------------------------------------------------------------------

def _case_id_for(journey_id, handoff, kind, salt=""):
    raw = "|".join([journey_id or "", str(handoff), kind, salt])
    return "case-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _find_open_case(conn, journey_id=None, job_id=None, handoff=None):
    clauses = []
    params = []
    if journey_id:
        clauses.append("journey_id = ?")
        params.append(journey_id)
    if job_id:
        clauses.append("job_id = ?")
        params.append(job_id)
    if not clauses:
        return None
    query = ("SELECT * FROM podcast_cases WHERE state IN ('open','acknowledged') AND ("
             + " OR ".join(clauses) + ") AND (handoff IS ? OR (kind = 'link_mismatch' AND ? = 8))")
    params.extend([handoff, handoff])
    query += " ORDER BY opened_at, case_id LIMIT 1"
    row = conn.execute(query, params).fetchone()
    return dict(row) if row is not None else None


def _insert_case(conn, fields):
    cols = ("case_id", "journey_id", "client_id", "show_name", "contact_id",
            "job_id", "handoff", "kind", "state", "owner", "opened_at",
            "acknowledged_by", "acknowledged_at", "last_checked_at",
            "last_action", "last_action_by", "last_action_at", "outcome",
            "resolved_at")
    values = [fields.get(c) for c in cols]
    conn.execute(
        "INSERT INTO podcast_cases (%s) VALUES (%s)" % (
            ", ".join(cols), ", ".join(["?"] * len(cols))), values
    )
    return _read_case(conn, fields["case_id"])


def _resolve_case_row(conn, case_id, outcome, by, now_s):
    conn.execute(
        "UPDATE podcast_cases SET state = 'resolved', outcome = ?, resolved_at = ?, "
        "last_action = 'resolved', last_action_by = ?, last_action_at = ?, "
        "last_checked_at = ? WHERE case_id = ? AND state != 'resolved'",
        (outcome, now_s, by, now_s, now_s, case_id),
    )


# ---------------------------------------------------------------------------
# Sweep row builder and handoff derivation
# ---------------------------------------------------------------------------

def _rank(job):
    return STAGE_RANK.get(_text(job.get("status")), -1)


def _step_float(value):
    text = _text(value)
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _next_action(job):
    status = _text(job.get("status"))
    resume = _text(job.get("resume_stage"))
    failed = _text(job.get("failed_step"))
    mapping = {
        "received": "step 1 Ingest",
        "researching": "step 3 Research assistant stage",
        "writing": "writing steps " + (resume or "4-8"),
        "in_qc": "step 9 Quality control (episode gate)",
        "generating_art": "step 10 Cover art",
        "producing_audio": "step 11 Audio",
        "publishing": "publishing steps 12-16",
        "enrolling": "step 17 Trigger and enroll",
        "complete": "complete",
    }
    if status in mapping:
        return mapping[status]
    if status == "failed":
        return "repair failed step " + (failed or "unknown") + " then resume"
    if status in HELD_STATUSES:
        return "operator release from " + (_text(job.get("hold_reason")) or status)
    return "unknown"


def _judge_result(conn, job_id, steps, arts, rank_value):
    # A reached artwork/audio rank does not prove the judge passed: the step 9
    # artifact must carry an explicit passing verdict.
    if rank_value >= STAGE_RANK["generating_art"] or "9" in steps or arts.get("9"):
        content = _judge_artifact_content(conn, job_id)
        if isinstance(content, dict):
            for key in ("pass", "passed", "ok"):
                if key in content and isinstance(content[key], bool):
                    return "pass" if content[key] else "fail"
            verdict = content.get("verdict")
            if isinstance(verdict, str):
                word = verdict.strip().lower()
                if word in ("pass", "passed", "ok"):
                    return "pass"
                if word in ("fail", "failed", "blocked"):
                    return "fail"
        if "9" in steps or arts.get("9"):
            return "recorded"
    return "pending"


class _RowBuilder(object):
    def __init__(self, entity, now_dt, now_s):
        self.entity = entity
        self.now_dt = now_dt
        self.now_s = now_s
        self.rows = {}

    def add(self, handoff, state, evidence, happened_at, expected_next,
            deadline_at, owner, case_required=False, case_id_hint=None,
            case_kind_hint=None):
        e = self.entity
        self.rows[handoff] = {
            "journey_id": e["journey_id"],
            "client_id": e.get("client_id"),
            "show_name": e.get("show_name"),
            "contact_id": e.get("contact_id"),
            "submission_ref": e.get("submission_ref"),
            "invitation_id": e.get("invitation_id"),
            "job_id": e.get("job_id"),
            "handoff": handoff,
            "state": state,
            "evidence": evidence,
            "happened_at": happened_at,
            "expected_next": expected_next,
            "deadline_at": deadline_at,
            "owner": owner,
            "updated_at": self.now_s,
            "_case_required": case_required,
            "_case_id_hint": case_id_hint,
            "_case_kind_hint": case_kind_hint,
        }

    def mark_deadline(self, handoff, deadline_at, paused=False, prev=None,
                      ev_dict=None, production=False):
        row = self.rows.get(handoff)
        if row is None:
            return
        state = row["state"]
        if production and state not in ("ok", "failed"):
            prev_ev = _ev_obj(prev.get("evidence")) if prev else {}
            prev_raw = prev_ev.get("paused_since") if isinstance(prev_ev.get("paused_since"), str) else None
            prev_paused = _parse_ts(prev_raw)
            total = prev_ev.get("paused_total_seconds")
            total = float(total) if isinstance(total, (int, float)) and not isinstance(total, bool) and total >= 0 else 0.0
            base = _parse_ts(deadline_at)
            row_ev = _ev_obj(row.get("evidence"))
            if paused:
                if prev_paused is None:
                    prev_raw = self.now_s
                row_ev["paused_since"] = prev_raw
                if total > 0:
                    row_ev["paused_total_seconds"] = total
                if base is None and prev is not None:
                    base = _parse_ts(prev.get("deadline_at"))
                frozen = base + timedelta(seconds=total) if base is not None else None
                row["deadline_at"] = _fmt(frozen) if frozen else None
                row["evidence"] = _ev(row_ev)
                return
            if prev_paused is not None:
                total += max(0.0, (self.now_dt - prev_paused).total_seconds())
            final = base + timedelta(seconds=total) if base is not None else None
            row_ev.pop("paused_since", None)
            if total > 0:
                row_ev["paused_total_seconds"] = total
            row["deadline_at"] = _fmt(final) if final else None
            row["evidence"] = _ev(row_ev)
            if state == "unknown" and final is not None and self.now_dt > final:
                row["state"] = "late"
            return
        if ev_dict:
            row["evidence"] = _ev(ev_dict)
        row["deadline_at"] = _fmt(_parse_ts(deadline_at)) if deadline_at else None
        if state == "unknown" and deadline_at is not None:
            dt = _parse_ts(deadline_at)
            if dt is not None and self.now_dt > dt:
                row["state"] = "late"


def _derive_rows(conn, entity, ctx, prev_rows):
    now_dt = ctx["now_dt"]
    now_s = ctx["now_s"]
    cfg = ctx["cfg"]
    survey_minutes = _cfg_num(cfg, "survey_to_job_minutes")
    live_minutes = _cfg_num(cfg, "live_episode_link_to_delivery_minutes")

    b = _RowBuilder(entity, now_dt, now_s)
    rec = entity.get("ledger")
    case = entity.get("intake_case")
    job = entity.get("job")
    h3_time = None

    # Handoff 3: survey to OpenClaw, proof is a saved intake receipt.
    if rec:
        h3_time = rec.get("received_at") or rec.get("updated_at")
        ledger_state = rec.get("state") or "received"
        ev = {"proof": "intake_receipt", "job_key": rec.get("job_key"),
              "ledger_state": ledger_state, "received_at": h3_time}
        if ledger_state == "needs_input":
            b.add(3, "waiting_on_person", _ev(ev), h3_time,
                  "guest completes the required survey fields", None, "guest")
        else:
            b.add(3, "ok", _ev(ev), h3_time, NEXT_BY_HANDOFF[3], None, "engine")
    elif case:
        h3_time = case.get("submitted_at") or case.get("first_seen_at")
        kind = _text(case.get("kind")) or "missing"
        ev = {"proof": "none", "source": "intake_open_cases", "kind": kind,
              "submitted_at": case.get("submitted_at"),
              "first_seen_at": case.get("first_seen_at"),
              "last_seen_at": case.get("last_seen_at")}
        if isinstance(case.get("observed_job_ids"), list):
            ev["observed_job_ids"] = [str(x) for x in case.get("observed_job_ids")[:20]]
        b.add(3, "failed", _ev(ev), h3_time, "saved intake receipt", None,
              "operator", case_required=True,
              case_id_hint=_text(case.get("case_id")), case_kind_hint=kind)
    elif job:
        b.add(3, "unknown", _ev({"proof": "none", "reason": "no_intake_ledger_record_found"}),
              job.get("created_at"), "intake ledger receipt", None, "operator")

    # Handoff 4: intake to job.
    if job:
        created = job.get("created_at")
        ev = {"proof": "job_row", "job_id": job.get("job_id"),
              "status": job.get("status"), "resume_stage": job.get("resume_stage"),
              "started_at": created, "next_action": _next_action(job)}
        b.add(4, "ok", _ev(ev), created, _next_action(job), None, "engine")
    elif rec and rec.get("state") != "needs_input":
        h3_dt = _parse_ts(h3_time)
        deadline = _fmt(h3_dt + timedelta(minutes=survey_minutes)) if h3_dt else None
        kind_hint = (_text(case.get("kind")) if case else "") or "no_job"
        id_hint = _text(case.get("case_id")) if case else ""
        ev = {"proof": "no_job", "job_key": rec.get("job_key"),
              "ledger_state": rec.get("state"), "accepted_at": rec.get("received_at"),
              "deadline_at": deadline}
        b.add(4, "unknown", _ev(ev), h3_time, "job created from accepted intake",
              deadline, "engine", case_required=True,
              case_id_hint=id_hint or None, case_kind_hint=kind_hint)
        b.mark_deadline(4, deadline)

    if job:
        _derive_job_rows(conn, b, entity, ctx, prev_rows, live_minutes)

    # Handoffs 1 and 2 are read only on sweep --with-leads, once a day.
    if ctx.get("with_leads"):
        _derive_lead_rows(b, entity, ctx, h3_time)
    return b.rows


def _derive_lead_rows(b, entity, ctx, h3_time):
    now_s = ctx["now_s"]
    cid = entity.get("contact_id")
    leads = ctx.get("leads") or {}
    lead = leads.get(cid) if cid else None
    if not cid:
        b.add(1, "unknown", _ev({"proof": "convert_and_flow_contact",
                                 "reason": "no contact_id on journey"}),
              None, "lead record", None, "operator")
    elif lead and lead.get("status") == "ok":
        source = lead.get("lead_source") or ""
        source_is_id = bool(lead.get("lead_source_is_id"))
        ev = {"proof": "convert_and_flow_contact", "contact_id": cid,
              "lead_source_present": bool(source),
              "lead_source_is_id": source_is_id,
              "lead_source": source or None, "checked_at": now_s}
        if source and source_is_id:
            b.add(1, "ok", _ev(ev), now_s, NEXT_BY_HANDOFF[1], None, "engine")
        elif source:
            ev["proof"] = "lead_source_label_only"
            b.add(1, "unknown", _ev(ev), None, "lead source id on the contact",
                  None, "operator")
        else:
            b.add(1, "unknown", _ev(ev), None, "lead source id on the contact",
                  None, "operator")
    else:
        reason = (lead or {}).get("reason") or "convert and flow contact not read"
        b.add(1, "unknown", _ev({"proof": "convert_and_flow_contact",
                                 "contact_id": cid, "reason": reason,
                                 "checked_at": now_s}),
              None, "convert and flow contact read", None, "operator")

    contact_read = (lead or {}).get("status") or "unknown"
    rec = entity.get("ledger")
    case = entity.get("intake_case")
    invitation_present = bool(entity.get("invitation_id"))
    if rec:
        # Only a saved final intake receipt proves the survey arrived; an open
        # intake case alone is a stop, never arrival proof.
        ev = {"proof": "survey_submitted",
              "submission_ref": entity.get("submission_ref"),
              "invitation_id_present": invitation_present,
              "contact_read": contact_read}
        b.add(2, "ok", _ev(ev), h3_time, NEXT_BY_HANDOFF[2], None, "engine")
    elif case:
        b.add(2, "unknown", _ev({"proof": "intake_case_only",
                                 "kind": _text(case.get("kind")) or None,
                                 "submission_ref": entity.get("submission_ref"),
                                 "invitation_id_present": invitation_present,
                                 "contact_read": contact_read}),
              h3_time, "saved intake receipt", None, "operator")
    elif invitation_present:
        # Holding an invitation id is not proof a message was sent; the send
        # receipt or the survey submission is the missing proof.
        b.add(2, "unknown", _ev({"proof": "invitation_id_present",
                                 "invitation_id_present": True,
                                 "contact_read": contact_read}),
              None, "invitation delivery receipt or survey submission", None, "operator")
    else:
        b.add(2, "unknown", _ev({"proof": "no_survey_evidence",
                                 "contact_read": contact_read}),
              None, "invitation or survey submission", None, "operator")


def _derive_job_rows(conn, b, entity, ctx, prev_rows, live_minutes):
    now_dt = ctx["now_dt"]
    now_s = ctx["now_s"]
    cfg = ctx["cfg"]
    state_dir = ctx["state_dir"]
    durations = ctx["durations"]
    job = entity.get("job")
    job_id = _text(job.get("job_id"))
    status = _text(job.get("status"))
    gate = _text(job.get("gate")) or "none"
    rank = _rank(job)
    fs = _step_float(job.get("failed_step"))
    held = ((job.get("queue_state") == "held") or status in HELD_STATUSES
            or bool(_text(job.get("hold_reason"))))
    pt = _parse_ts(job.get("publish_timestamp"))
    scheduled_later = bool(pt is not None and pt > now_dt)

    receipts = _job_receipts(conn, job_id)
    steps = receipts["complete"]
    latest = receipts["latest"]
    arts = _job_artifacts(conn, job_id)
    folder = _job_folder_facts(state_dir, job_id)
    created_dt = _parse_ts(job.get("created_at"))

    past_writing = status == "failed" and fs is not None and fs > 10
    writing_done = (rank >= STAGE_RANK["in_qc"]
                    or all(s in steps for s in WRITING_REQUIRED) or past_writing)
    last_writing = ""
    for step in WRITING_STEPS:
        if step in steps and (not last_writing or float(step) >= float(last_writing)):
            last_writing = step
    if not last_writing and writing_done:
        last_writing = "8"
    judge = _judge_result(conn, job_id, steps, arts,
                          STAGE_RANK["in_qc"] if past_writing else rank)
    cover_done = (rank >= STAGE_RANK["producing_audio"] or "10" in steps
                  or bool(_text(job.get("cover_image_url"))) or folder["cover_receipt"]
                  or past_writing)
    cover_status = "ready" if cover_done else "pending"
    audio_done = (rank >= STAGE_RANK["publishing"] or "11" in steps
                  or bool(_text(job.get("mp3_media_url")))
                  or bool(_text(job.get("mp3_media_key")))
                  or (fs is not None and fs > 11))
    destination = _read_destination(state_dir, job_id)
    dest_status = destination.get("status")
    live_rank = (rank >= STAGE_RANK["publishing"]
                 or (status == "failed" and fs is not None and fs > 15))
    publish_live = (bool(_text(job.get("podbean_permalink"))) and not scheduled_later
                    and live_rank
                    and (pt is None or pt <= now_dt or rank >= STAGE_RANK["enrolling"]))

    # Handoff 5: writing and artwork.
    prev5 = prev_rows.get(5)
    writing_deadline = None
    if created_dt is not None:
        writing_deadline = _fmt(created_dt + timedelta(
            minutes=_stage_minutes(durations, "writing", job, cfg)))
    writing_ev = {
        "proof": "writing_artwork",
        "last_finished_writing_step": last_writing or None,
        "last_finished_writing_step_name": STEP_NAMES.get(last_writing) if last_writing else None,
        "judge_result": judge, "cover_status": cover_status,
    }
    writing_ok = writing_done and judge == "pass" and cover_done
    if status == "failed" and (fs is None or fs <= 10):
        ev = {"proof": "job_failed", "failed_step": job.get("failed_step"),
              "attempt_count": job.get("attempt_count"),
              "last_error_present": bool(_text(job.get("last_error")))}
        b.add(5, "failed", _ev(ev), job.get("updated_at"),
              "repair failed step and resume writing or artwork",
              writing_deadline, "operator")
    elif writing_ok:
        done_at = _writing_finish(arts, latest)
        done_at = done_at or job.get("updated_at") or now_s
        b.add(5, "ok", _ev(writing_ev), done_at, NEXT_BY_HANDOFF[5],
              writing_deadline, "engine")
    elif held:
        ev = {"proof": "held", "hold_reason": job.get("hold_reason"),
              "queue_state": job.get("queue_state"), "judge_result": judge,
              "cover_status": cover_status}
        b.add(5, "waiting_on_person", _ev(ev), job.get("updated_at"),
              "operator releases the hold", writing_deadline, "operator")
    elif gate != "none":
        ev = {"proof": "gate", "gate": gate, "status": status,
              "judge_result": judge, "cover_status": cover_status}
        b.add(5, "waiting_on_person", _ev(ev), job.get("updated_at"),
              "gate %s is cleared" % gate, writing_deadline,
              "guest" if gate == "waiting_voice" else "operator")
    else:
        if status == "received":
            expected = "step 1 Ingest"
        elif status == "researching":
            expected = "step 3 Research assistant stage"
        elif not writing_done:
            next_step = "4"
            for step in WRITING_STEPS:
                if step == "3":
                    continue
                if step not in steps:
                    next_step = step
                    break
            expected = "step %s %s" % (next_step, STEP_NAMES.get(next_step, ""))
        elif judge == "fail":
            expected = "repair writing after quality control (step 9)"
        elif judge != "pass":
            expected = "step 9 Quality control (episode gate)"
        else:
            expected = "step 10 Cover art"
        ev = dict(writing_ev)
        ev["proof"] = "in_progress"
        b.add(5, "unknown", _ev(ev), None, expected.strip(), writing_deadline, "engine")
    if 5 in b.rows:
        paused5 = (b.rows[5]["state"] == "waiting_on_person") or scheduled_later
        b.mark_deadline(5, writing_deadline, paused=paused5, prev=prev5, production=True)
    if b.rows.get(5, {}).get("state") in ("late", "failed"):
        b.rows[5]["_case_required"] = True
    h5_state = b.rows[5]["state"] if 5 in b.rows else "unknown"

    # Handoff 6: voice and audio.
    audio_fail = status == "failed" and fs == 11
    reached6 = h5_state == "ok" or rank >= STAGE_RANK["producing_audio"] or audio_fail
    if reached6:
        prev6 = prev_rows.get(6)
        prev6_ev = _ev_obj(prev6.get("evidence")) if prev6 else {}
        mic_carry = {k: prev6_ev[k] for k in MIC_CARRY_KEYS if k in prev6_ev}

        def ev6(obj):
            # Carry the recorded mic-refusal keys; the branch's own fields win.
            merged = dict(mic_carry)
            merged.update(obj)
            return _ev(merged)

        base6 = None
        if 5 in b.rows and h5_state == "ok":
            base6 = _parse_ts(b.rows[5].get("happened_at"))
        if base6 is None:
            base6 = created_dt
        audio_deadline = None
        if base6 is not None:
            audio_deadline = _fmt(base6 + timedelta(
                minutes=_stage_minutes(durations, "audio", job, cfg)))
        guest = _guest_readiness(conn, job_id)
        progress = folder["audio_progress"]
        audio_ev = {"proof": "audio_output",
                    "audio_saved": bool(_text(job.get("mp3_media_url"))
                                        or _text(job.get("mp3_media_key"))),
                    "audio_progress": progress, "cast_present": folder["cast_present"],
                    "guest_words_present": folder["guest_words_present"]}
        if guest:
            audio_ev["guests"] = guest
        if guest and guest["waiting"] > 0:
            b.add(6, "waiting_on_person", ev6({"proof": "guest_pending", "guests": guest}),
                  None, "guest finishes the voice sample", audio_deadline, "guest")
        elif audio_fail:
            ev = {"proof": "job_failed", "failed_step": job.get("failed_step"),
                  "attempt_count": job.get("attempt_count")}
            b.add(6, "failed", ev6(ev), job.get("updated_at"),
                  "repair failed step 11 Audio and resume", audio_deadline, "operator")
        elif gate != "none":
            ev = {"proof": "gate", "gate": gate, "status": status,
                  "audio_progress": progress}
            b.add(6, "waiting_on_person", ev6(ev), job.get("updated_at"),
                  "gate %s is cleared" % gate, audio_deadline,
                  "guest" if gate == "waiting_voice" else "operator")
        elif audio_done:
            done_at = _audio_finish(latest)
            done_at = done_at or job.get("updated_at") or now_s
            b.add(6, "ok", ev6(audio_ev), done_at, NEXT_BY_HANDOFF[6],
                  audio_deadline, "engine")
        elif held:
            ev = {"proof": "held", "hold_reason": job.get("hold_reason"),
                  "queue_state": job.get("queue_state"), "audio_progress": progress}
            b.add(6, "waiting_on_person", ev6(ev), job.get("updated_at"),
                  "operator releases the hold", audio_deadline, "operator")
        else:
            if "11" in steps and "14" not in steps:
                expected = "step 14 Store media"
            else:
                expected = "step 11 Audio"
            ev = dict(audio_ev)
            ev["proof"] = "in_progress"
            b.add(6, "unknown", ev6(ev), None, expected, audio_deadline, "engine")
        if 6 in b.rows:
            paused6 = (b.rows[6]["state"] == "waiting_on_person") or scheduled_later
            b.mark_deadline(6, audio_deadline, paused=paused6, prev=prev6, production=True)
        if b.rows.get(6, {}).get("state") in ("late", "failed"):
            b.rows[6]["_case_required"] = True
    h6_state = b.rows[6]["state"] if 6 in b.rows else "unknown"

    # Handoff 7: publishing.
    publish_fail = status == "failed" and fs in (12, 12.5, 13, 14, 15)
    reached7 = (h6_state == "ok" or rank >= STAGE_RANK["publishing"] or scheduled_later
                or publish_live or publish_fail)
    if reached7:
        prev7 = prev_rows.get(7)
        if publish_fail:
            ev = {"proof": "job_failed", "failed_step": job.get("failed_step"),
                  "destination_status": dest_status}
            b.add(7, "failed", _ev(ev), job.get("updated_at"),
                  "repair failed publish step and resume",
                  _fmt(pt) if pt else None, "operator")
        elif held:
            ev = {"proof": "held", "hold_reason": job.get("hold_reason"),
                  "destination_status": dest_status}
            b.add(7, "waiting_on_person", _ev(ev), job.get("updated_at"),
                  "operator reconciles the publish hold", None, "operator")
        elif dest_status in ("missing", "ambiguous"):
            ev = {"proof": "destination", "destination_status": dest_status,
                  "channel_present": destination.get("channel_present"),
                  "checked_at": destination.get("checked_at")}
            b.add(7, "waiting_on_person", _ev(ev), destination.get("checked_at"),
                  "operator confirms the show channel", None, "operator")
        elif dest_status == "unknown":
            ev = {"proof": "destination_unknown", "destination_status": "unknown",
                  "reason": destination.get("reason") or "destination not readable"}
            b.add(7, "unknown", _ev(ev), None,
                  "publish destination proof (publish_destination.py)", None, "operator")
        elif scheduled_later:
            ev = {"proof": "scheduled", "publish_state": status,
                  "publish_timestamp": job.get("publish_timestamp"),
                  "destination_status": dest_status}
            b.add(7, "waiting_on_person", _ev(ev), job.get("publish_timestamp"),
                  "scheduled release goes live", _fmt(pt), "engine")
        elif publish_live:
            ev = {"proof": "publishing_live", "destination_status": dest_status,
                  "channel_present": destination.get("channel_present"),
                  "podbean_permalink_present": True, "publish_state": status,
                  "publish_timestamp": job.get("publish_timestamp"),
                  "episode_number": job.get("episode_number")}
            happened = (job.get("publish_timestamp") or latest.get("15")
                        or job.get("updated_at"))
            b.add(7, "ok", _ev(ev), happened or now_s, NEXT_BY_HANDOFF[7], None, "engine")
        elif pt is not None and pt <= now_dt and not publish_live:
            ev = {"proof": "publish_overdue", "publish_state": status,
                  "publish_timestamp": job.get("publish_timestamp"),
                  "destination_status": dest_status}
            b.add(7, "late", _ev(ev), job.get("publish_timestamp"),
                  "episode is live on Podbean", _fmt(pt), "operator")
        elif rank >= STAGE_RANK["publishing"]:
            ev = {"proof": "in_publishing", "publish_state": status,
                  "destination_status": dest_status}
            b.add(7, "unknown", _ev(ev), None, "step 15 Publish to Podbean", None, "engine")
        else:
            ev = {"proof": "in_progress", "publish_state": status,
                  "destination_status": dest_status}
            b.add(7, "unknown", _ev(ev), None, "publish steps 12-16", None, "engine")
        if 7 in b.rows:
            row7 = b.rows[7]
            if (prev7 is not None and row7["state"] == prev7.get("state")
                    and row7.get("deadline_at") is None):
                row7["deadline_at"] = prev7.get("deadline_at")
            if row7["state"] in ("late", "failed"):
                row7["_case_required"] = True
    h7_state = b.rows[7]["state"] if 7 in b.rows else "unknown"

    # Handoff 8: link back.
    existing8 = prev_rows.get(8) if prev_rows else None
    existing8_ok = bool(existing8 and existing8.get("state") == "ok")
    prev8_unproven = False
    if existing8_ok:
        prev8_ev = _ev_obj(existing8.get("evidence"))
        if isinstance(prev8_ev, dict) and prev8_ev.get("proof") == "link_back_artifact":
            # An ok copied from a link-back artifact alone is not verify-link proof.
            existing8_ok = False
            prev8_unproven = True
    mismatch_row = conn.execute(
        "SELECT * FROM podcast_cases WHERE kind = 'link_mismatch' "
        "AND state IN ('open','acknowledged') AND (journey_id = ? OR job_id = ?) "
        "ORDER BY opened_at LIMIT 1", (entity["journey_id"], job_id),
    ).fetchone()
    mismatch = dict(mismatch_row) if mismatch_row is not None else None
    if mismatch is not None and existing8_ok:
        # A record ok written after the mismatch case opened is the verified
        # later match; a newer mismatch case still wins and holds delivery.
        ex_dt = _parse_ts(existing8.get("updated_at"))
        op_dt = _parse_ts(mismatch.get("opened_at"))
        if ex_dt is not None and op_dt is not None and ex_dt > op_dt:
            mismatch = None
    art16 = [a for a in (arts.get("16") or []) if (a.get("kind") or "") == "link-back"]
    link_fail = status == "failed" and fs == 16
    reached8 = (existing8_ok or prev8_unproven or mismatch is not None or bool(art16)
                or h7_state == "ok" or rank >= STAGE_RANK["enrolling"] or link_fail)
    if reached8:
        if mismatch is not None:
            ev = {"proof": "link_mismatch", "case_id": mismatch.get("case_id"),
                  "case_state": mismatch.get("state")}
            b.add(8, "failed", _ev(ev), mismatch.get("opened_at"),
                  "recover refresh_link (redo link back only)", None, "operator")
            b.rows[8]["_case_required"] = True
        elif existing8_ok:
            existing_evidence = existing8.get("evidence") or _ev({"proof": "recorded"})
            b.add(8, "ok", existing_evidence, existing8.get("happened_at"),
                  NEXT_BY_HANDOFF[8], existing8.get("deadline_at"),
                  existing8.get("owner") or "operator")
        elif link_fail:
            ev = {"proof": "job_failed", "failed_step": job.get("failed_step")}
            b.add(8, "failed", _ev(ev), job.get("updated_at"),
                  "repair failed step 16 Link back", None, "operator")
            b.rows[8]["_case_required"] = True
        elif art16:
            # The link-back artifact proves step 16 ran, not that the contact
            # link matches the job permalink: the recorded verify-link ok is
            # the only proof that closes handoff 8.
            art = art16[-1]
            ev = {"proof": "link_back_artifact_only", "sha256": art.get("sha256"),
                  "recorded_at": art.get("recorded_at")}
            b.add(8, "unknown", _ev(ev), art.get("recorded_at"),
                  "verify the episode link in Convert and Flow", None, "operator")
        else:
            b.add(8, "unknown", _ev({"proof": "published_no_link_readback"}), None,
                  "verify the episode link in Convert and Flow", None, "operator")
    h8_state = b.rows[8]["state"] if 8 in b.rows else "unknown"

    # Handoff 9: delivery.
    contact_id = entity.get("contact_id")
    job_deliveries = [
        d for d in ctx["deliveries"]
        if d.get("job_id") == job_id
        and (not contact_id or not d.get("contact_id") or d.get("contact_id") == contact_id)
    ]
    delivery_fail = status == "failed" and fs in (17, 18)
    reached9 = h8_state == "ok" or bool(job_deliveries) or delivery_fail
    if reached9:
        # The delivery clock starts when the live episode link exists (handoff
        # 7), not when link-back drew its receipt, so a late write-back never
        # resets it.
        live_time = None
        row7 = b.rows.get(7)
        if row7 is not None and row7.get("state") == "ok":
            live_time = _parse_ts(row7.get("happened_at"))
        elif pt is not None and pt <= now_dt:
            live_time = pt
        delivery_deadline = None
        if live_time is not None:
            delivery_deadline = _fmt(live_time + timedelta(minutes=live_minutes))
        channels = {}
        latest_at = None
        for channel in DELIVERY_CHANNELS:
            rows_ch = [d for d in job_deliveries if d.get("channel") == channel]
            if not rows_ch:
                continue
            epoch = datetime.min.replace(tzinfo=timezone.utc)
            rows_ch.sort(key=lambda d: (
                _parse_ts(d.get("checked_at")) or _parse_ts(d.get("at")) or epoch,
                d.get("delivery_id") or ""))
            last = rows_ch[-1]
            channels[channel] = {"state": last.get("state"),
                                 "message_ref": last.get("message_ref"),
                                 "at": last.get("at"), "checked_at": last.get("checked_at")}
            latest_at = _max_ts(latest_at, last.get("checked_at") or last.get("at"))
        states = [c["state"] for c in channels.values()]
        ev_base = {"proof": "delivery_rows", "channels": channels}
        if delivery_fail:
            ev = {"proof": "job_failed", "failed_step": job.get("failed_step"),
                  "channels": channels}
            b.add(9, "failed", _ev(ev), job.get("updated_at"),
                  "repair failed delivery step", delivery_deadline, "operator")
        elif h8_state == "failed":
            b.add(9, "waiting_on_person",
                  _ev({"proof": "delivery_held", "reason": "link_mismatch_or_link_not_verified",
                       "channels": channels}),
                  None, "refresh the link (handoff 8)", None, "operator")
        elif "delivered" in states:
            ev = dict(ev_base)
            ev["proof"] = "delivered"
            b.add(9, "ok", _ev(ev), latest_at or now_s, NEXT_BY_HANDOFF[9],
                  delivery_deadline, "engine")
        elif "failed" in states and not any(s in ("sent", "unconfirmed") for s in states):
            ev = dict(ev_base)
            ev["proof"] = "delivery_failed"
            b.add(9, "failed", _ev(ev), latest_at,
                  "resend delivery or fix the channel", delivery_deadline, "operator")
        elif job_deliveries:
            ev = dict(ev_base)
            ev["proof"] = "delivery_unconfirmed"
            b.add(9, "unknown", _ev(ev), None,
                  "delivery proof (sent or unconfirmed)", delivery_deadline, "operator")
        else:
            b.add(9, "unknown", _ev({"proof": "no_delivery_yet", "channels": {}}), None,
                  "delivery message to the guest", delivery_deadline, "operator")
        if 9 in b.rows:
            b.mark_deadline(9, delivery_deadline)
            if b.rows[9]["state"] in ("late", "failed"):
                b.rows[9]["_case_required"] = True


def _upsert_journey(conn, row):
    conn.execute(
        "INSERT INTO podcast_journey ("
        "journey_id, client_id, show_name, contact_id, submission_ref, invitation_id, "
        "job_id, handoff, state, evidence, happened_at, expected_next, deadline_at, "
        "owner, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(journey_id, handoff) DO UPDATE SET "
        "client_id=excluded.client_id, show_name=excluded.show_name, "
        "contact_id=excluded.contact_id, submission_ref=excluded.submission_ref, "
        "invitation_id=excluded.invitation_id, job_id=excluded.job_id, "
        "state=excluded.state, evidence=excluded.evidence, "
        "happened_at=excluded.happened_at, expected_next=excluded.expected_next, "
        "deadline_at=excluded.deadline_at, owner=excluded.owner, "
        "updated_at=excluded.updated_at",
        (row["journey_id"], row.get("client_id"), row.get("show_name"),
         row.get("contact_id"), row.get("submission_ref"), row.get("invitation_id"),
         row.get("job_id"), int(row["handoff"]), row["state"], row.get("evidence"),
         row.get("happened_at"), row.get("expected_next"), row.get("deadline_at"),
         row.get("owner"), row.get("updated_at")),
    )


def _build_entities(conn, jobs, ledger, cases_list):
    entities = {}

    def ent(jid):
        if jid not in entities:
            entities[jid] = {"journey_id": jid, "ledger": None, "job": None,
                             "intake_case": None}
        return entities[jid]

    jobs_by_fp = {}
    for job in jobs:
        fp = _text(job.get("submission_fingerprint"))
        if fp:
            jobs_by_fp.setdefault(fp, job)
    ledger_ok = [rec for rec in ledger if not rec.get("error") and rec.get("job_key")]

    for rec in ledger_ok:
        e = ent("jrn-" + rec["job_key"])
        e["ledger"] = rec
        job = jobs_by_fp.get(rec["job_key"])
        if job is None:
            inv = (rec.get("meta") or {}).get("invitation_id")
            if inv:
                for cand in jobs:
                    if _text(cand.get("invitation_id")) == inv and (
                            not rec.get("contact_id")
                            or _text(cand.get("contact_id")) == rec.get("contact_id")):
                        job = cand
                        break
        if job is not None:
            e["job"] = job

    matched_jobs = set(e["job"]["job_id"] for e in entities.values() if e.get("job"))
    for job in jobs:
        if job["job_id"] in matched_jobs:
            continue
        fp = _text(job.get("submission_fingerprint"))
        key = fp if fp.startswith("pd-") else ("job-" + _text(job.get("job_id")))
        ent("jrn-" + key)["job"] = job

    rekeys = []
    for case in cases_list:
        cid = _text(case.get("case_id"))
        if not cid:
            continue
        target = _match_intake_case_to_ledger(case, ledger_ok)
        if target is not None:
            jid = "jrn-" + target["job_key"]
            old = "jrn-" + cid
            if old != jid:
                rekeys.append((old, jid))
            e = ent(jid)
            if e["ledger"] is None:
                e["ledger"] = target
            if e["job"] is None:
                e["job"] = jobs_by_fp.get(target["job_key"])
            e["intake_case"] = case
        else:
            ent("jrn-" + cid)["intake_case"] = case
    for old, new in rekeys:
        _merge_journey_id(conn, old, new)

    for e in entities.values():
        job = e.get("job")
        rec = e.get("ledger")
        case = e.get("intake_case")
        meta = (rec or {}).get("meta") or {}
        e["client_id"] = job.get("client_id") if job else None
        e["show_name"] = (job.get("show_name") if job else None) or meta.get("show_name") or None
        e["contact_id"] = ((job.get("contact_id") if job else None)
                           or (rec or {}).get("contact_id")
                           or _text((case or {}).get("contact_id")) or None)
        e["invitation_id"] = ((job.get("invitation_id") if job else None)
                              or meta.get("invitation_id")
                              or _text((case or {}).get("invitation_id")) or None)
        e["job_id"] = job.get("job_id") if job else None
        e["submission_ref"] = (_text((case or {}).get("submission_id"))
                               or meta.get("submission_ref")
                               or (rec or {}).get("job_key") or None)
    return entities


def _sweep(conn, args, ctx):
    now_s = ctx["now_s"]
    db_dir = os.path.dirname(os.path.abspath(ctx["db_path"]))
    reconcile = _read_json_quiet(os.path.join(db_dir, "intake-reconcile.json"))
    reconcile_status = "unknown"
    if isinstance(reconcile, dict):
        reconcile_status = _text(reconcile.get("status")) or "unknown"
        if reconcile.get("checked") is not True or reconcile_status not in ("healthy", "needs_attention"):
            reconcile_status = "unknown"
        if _text(reconcile.get("coverage")) == "partial":
            reconcile_status = "unknown"
    intake_cases, intake_error = _read_intake_cases(os.path.join(db_dir, "intake-open-cases.json"))

    with _immediate(conn):
        jobs = _read_jobs(conn)
        ledger = _read_ledger(ctx["ledger_dir"])
        deliveries = _read_deliveries(conn)
        cases_list = intake_cases or []
        entities = _build_entities(conn, jobs, ledger, cases_list)
        prev_all = _read_all_journey(conn)
        ctx["durations"] = _stage_durations(conn, jobs, ctx["cfg"])
        ctx["deliveries"] = deliveries

        rows_written = 0
        opened = 0
        resolved = 0
        state_counts = {}
        for jid in sorted(entities):
            entity = entities[jid]
            prev_rows = prev_all.get(jid) or {}
            built = _derive_rows(conn, entity, ctx, prev_rows)
            for handoff in sorted(built):
                row = built[handoff]
                _upsert_journey(conn, row)
                rows_written += 1
                state_counts[row["state"]] = state_counts.get(row["state"], 0) + 1

            # Recovered cases close only on confirmed proof, never by age.
            for handoff in sorted(built):
                row = built[handoff]
                if row["state"] != "ok":
                    continue
                open_rows = conn.execute(
                    "SELECT * FROM podcast_cases WHERE state IN ('open','acknowledged') "
                    "AND (journey_id = ? OR job_id = ?) ORDER BY opened_at",
                    (jid, row.get("job_id")),
                ).fetchall()
                ev_obj = _ev_obj(row.get("evidence"))
                proof_word = _text(ev_obj.get("proof")) if isinstance(ev_obj, dict) else ""
                for case in open_rows:
                    c = dict(case)
                    kind = c.get("kind") or ""
                    if kind not in AUTO_RECOVER_KINDS:
                        continue
                    same_place = (c.get("handoff") == handoff)
                    link_at_8 = (kind == "link_mismatch" and handoff == 8)
                    if not (same_place or link_at_8):
                        continue
                    outcome = "handoff %d confirmed ok (%s)" % (handoff, proof_word or "proof")
                    _resolve_case_row(conn, c["case_id"], outcome, "journey.py sweep", now_s)
                    resolved += 1

            # Open a case for late, failed or required stops unless one is open.
            for handoff in sorted(built):
                row = built[handoff]
                if row["state"] not in ("late", "failed") and not row.get("_case_required"):
                    continue
                existing = _find_open_case(conn, jid, row.get("job_id"), handoff)
                if existing is not None:
                    conn.execute(
                        "UPDATE podcast_cases SET last_checked_at = ? WHERE case_id = ?",
                        (now_s, existing["case_id"]),
                    )
                    continue
                kind = row.get("_case_kind_hint") or ("late" if row["state"] == "late" else "failed")
                hint_id = row.get("_case_id_hint")
                case_id = hint_id if (hint_id and _read_case(conn, hint_id) is None) else None
                if not case_id:
                    case_id = _case_id_for(jid, handoff, kind)
                    if _read_case(conn, case_id) is not None:
                        case_id = _case_id_for(jid, handoff, kind, now_s)
                fields = {
                    "case_id": case_id, "journey_id": jid,
                    "client_id": row.get("client_id"), "show_name": row.get("show_name"),
                    "contact_id": row.get("contact_id"), "job_id": row.get("job_id"),
                    "handoff": handoff, "kind": kind, "state": "open",
                    "owner": row.get("owner") or OWNER_BY_HANDOFF.get(handoff),
                    "opened_at": now_s, "last_checked_at": now_s, "outcome": None,
                }
                _insert_case(conn, fields)
                opened += 1

        # Intake cases dropped from intake-open-cases.json close only on proof
        # that a job now exists for that submission, never by age.
        if intake_cases is not None:
            current_ids = set(_text(c.get("case_id")) for c in cases_list if _text(c.get("case_id")))
            open_intake = conn.execute(
                "SELECT * FROM podcast_cases WHERE kind IN ('missing','ambiguous') "
                "AND state IN ('open','acknowledged') ORDER BY opened_at"
            ).fetchall()
            job_by_contact = {}
            for job in jobs:
                job_by_contact.setdefault(_text(job.get("contact_id")), []).append(job)
            for case in open_intake:
                c = dict(case)
                if c["case_id"] in current_ids:
                    continue
                saved = conn.execute(
                    "SELECT evidence FROM podcast_journey WHERE journey_id = ? AND handoff = 3",
                    (c.get("journey_id"),),
                ).fetchone()
                ev = _ev_obj(saved["evidence"]) if saved is not None else {}
                observed = ev.get("observed_job_ids") if isinstance(ev, dict) else None
                found_job = None
                if isinstance(observed, list) and observed:
                    ids = set(str(x) for x in observed)
                    for job in jobs:
                        if job.get("job_id") in ids:
                            found_job = job
                            break
                if found_job is None:
                    submitted = _parse_ts(ev.get("submitted_at") if isinstance(ev, dict) else None)
                    if submitted is not None:
                        for job in job_by_contact.get(_text(c.get("contact_id")), []):
                            created = _parse_ts(job.get("created_at"))
                            if created is not None and \
                                    submitted - timedelta(hours=1) <= created <= submitted + timedelta(hours=24):
                                found_job = job
                                break
                if found_job is not None:
                    _resolve_case_row(conn, c["case_id"],
                                      "submission matched to job %s" % found_job.get("job_id"),
                                      "journey.py sweep", now_s)
                    resolved += 1

        open_count = conn.execute(
            "SELECT COUNT(*) AS n FROM podcast_cases WHERE state IN ('open','acknowledged')"
        ).fetchone()["n"]
        unreadable_ledger = sum(1 for rec in ledger if rec.get("error"))

    rejected_quarantined = 0
    ledger_dir = ctx["ledger_dir"]
    if os.path.basename(os.path.normpath(ledger_dir)) == "intake-ledger":
        quarantine = os.path.join(os.path.dirname(os.path.normpath(ledger_dir)), "quarantine")
        try:
            rejected_quarantined = sum(
                1 for name in os.listdir(quarantine)
                if name.endswith(".json") and not name.startswith("."))
        except OSError:
            rejected_quarantined = 0

    lead_results = ctx.get("leads") or {}
    leads_summary = {
        "attempted": len(lead_results),
        "read": sum(1 for v in lead_results.values() if v.get("status") == "ok"),
        "unknown": sum(1 for v in lead_results.values() if v.get("status") != "ok"),
    }
    return {
        "ok": True, "command": "sweep", "at": now_s,
        "with_leads": bool(args.with_leads),
        "journeys": len(entities), "rows": rows_written,
        "states": state_counts,
        "cases_opened": opened, "cases_resolved": resolved,
        "open_cases": open_count, "deliveries": len(deliveries),
        "reconcile_status": reconcile_status,
        "intake_cases_error": intake_error or None,
        "ledger_unreadable": unreadable_ledger,
        "rejected_quarantined": rejected_quarantined,
        "leads": leads_summary if args.with_leads else None,
    }


# ---------------------------------------------------------------------------
# Event payload helpers (shared event contract, SPEC line 571)
# ---------------------------------------------------------------------------

def _load_payload(path):
    try:
        with open(path, encoding="utf-8") as fh:
            obj = json.load(fh)
    except (OSError, ValueError) as exc:
        raise _UsageError("payload unreadable: %s" % exc)
    if not isinstance(obj, dict):
        raise _UsageError("payload must be a JSON object")
    data = obj.get("data")
    flat = dict(data) if isinstance(data, dict) else {}
    for key, value in obj.items():
        if key == "data":
            continue
        if key not in flat:
            flat[key] = value
    return obj, flat


def _check_event(obj, expected_event):
    if "source" in obj and obj.get("source") != "podcast-event":
        raise _UsageError("payload source must be podcast-event")
    if "event" in obj and expected_event and obj.get("event") != expected_event:
        raise _UsageError("payload event must be " + expected_event)


def _case_id_from_flat(flat):
    for name in ("case_id", "caseId"):
        value = flat.get(name)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
            return str(value).strip()
    case = flat.get("case")
    if isinstance(case, str) and case.strip():
        return case.strip()
    if isinstance(case, dict):
        for name in ("case_id", "caseId", "id"):
            value = case.get(name)
            if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
                return str(value).strip()
    return ""


def _pick(flat, names):
    for name in names:
        value = flat.get(name)
        if isinstance(value, bool):
            continue
        if isinstance(value, (str, int, float)):
            text = str(value).strip()
            if text:
                return text
        elif isinstance(value, (dict, list)):
            return _ev(value)
    return ""


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _journey_row_out(row):
    out = {k: row.get(k) for k in (
        "journey_id", "client_id", "show_name", "contact_id", "submission_ref",
        "invitation_id", "job_id", "handoff", "state", "evidence", "happened_at",
        "expected_next", "deadline_at", "owner", "updated_at")}
    out["ok"] = True
    return out


def cmd_record(conn, args):
    now_s = _fmt(_now_dt())
    served = {}
    if args.payload:
        _obj, served = _load_payload(args.payload)
    fields = {
        "job_id": args.job_id or _pick(served, ("job_id",)),
        "journey_id": args.journey_id or _pick(served, ("journey_id",)),
        "handoff": args.handoff if args.handoff is not None else _pick(served, ("handoff",)),
        "state": args.state or _pick(served, ("state",)),
        "evidence": args.evidence if args.evidence is not None else _pick(served, ("evidence", "message", "note")),
        "expected_next": args.expected_next or _pick(served, ("expected_next",)),
        "deadline_at": args.deadline_at or _pick(served, ("deadline_at",)),
        "owner": args.owner or _pick(served, ("owner",)),
        "happened_at": args.happened_at or _pick(served, ("happened_at", "at")),
        "client_id": args.client_id or _pick(served, ("client_id",)),
        "show_name": args.show_name or _pick(served, ("show_name",)),
        "contact_id": args.contact_id or _pick(served, ("contact_id",)),
        "submission_ref": args.submission_ref or _pick(served, ("submission_ref",)),
        "invitation_id": args.invitation_id or _pick(served, ("invitation_id",)),
    }
    try:
        handoff = int(str(fields["handoff"]).strip()) if fields["handoff"] not in (None, "") else None
    except ValueError:
        raise _UsageError("handoff must be an integer 1 to 9")
    if handoff is None or handoff not in HANDOFFS:
        raise _UsageError("handoff must be 1 to 9")
    state = fields["state"]
    if state not in JOURNEY_STATES:
        raise _UsageError("state must be one of " + ", ".join(JOURNEY_STATES))

    job_id = fields["job_id"] or None
    job = _read_job(conn, job_id) if job_id else None
    journey_id = fields["journey_id"] or (_journey_id_for_job(job) if job else None)
    if not journey_id:
        raise _UsageError("record needs --job-id (with a known job) or --journey-id")
    row = conn.execute(
        "SELECT * FROM podcast_journey WHERE journey_id = ? AND handoff = ?",
        (journey_id, handoff),
    ).fetchone()
    existing = dict(row) if row is not None else None
    if job is None and existing and existing.get("job_id"):
        job = _read_job(conn, existing["job_id"]) or None

    def choose(value, old_key, job_key):
        if value not in (None, ""):
            return value
        if existing and existing.get(old_key) not in (None, ""):
            return existing.get(old_key)
        if job is not None and job_key:
            return job.get(job_key)
        return None

    happened_at = _norm_ts_arg(fields["happened_at"], "happened_at") if fields["happened_at"] else None
    deadline_at = _norm_ts_arg(fields["deadline_at"], "deadline_at") if fields["deadline_at"] else None
    evidence = fields["evidence"]
    if evidence is None:
        evidence = existing.get("evidence") if existing else None
    elif isinstance(evidence, str) and evidence.strip():
        try:
            parsed = json.loads(evidence)
            if isinstance(parsed, (dict, list)):
                evidence = _ev(parsed)
            else:
                evidence = evidence[:8000]
        except ValueError:
            evidence = evidence[:8000]
    out = {
        "journey_id": journey_id,
        "client_id": choose(fields["client_id"], "client_id", "client_id"),
        "show_name": choose(fields["show_name"], "show_name", "show_name"),
        "contact_id": choose(fields["contact_id"], "contact_id", "contact_id"),
        "submission_ref": choose(fields["submission_ref"], "submission_ref", "submission_fingerprint"),
        "invitation_id": choose(fields["invitation_id"], "invitation_id", "invitation_id"),
        "job_id": choose(job_id, "job_id", "job_id"),
        "handoff": handoff,
        "state": state,
        "evidence": evidence,
        "happened_at": happened_at or (existing.get("happened_at") if existing else None) or now_s,
        "expected_next": fields["expected_next"] or (existing.get("expected_next") if existing else None) or NEXT_BY_HANDOFF[handoff],
        "deadline_at": deadline_at or (existing.get("deadline_at") if existing else None),
        "owner": fields["owner"] or (existing.get("owner") if existing else None) or OWNER_BY_HANDOFF[handoff],
        "updated_at": now_s,
    }
    with _immediate(conn):
        _upsert_journey(conn, out)
        saved = conn.execute(
            "SELECT * FROM podcast_journey WHERE journey_id = ? AND handoff = ?",
            (journey_id, handoff),
        ).fetchone()
    return _journey_row_out(dict(saved))


def cmd_sweep(conn, args, base_ctx):
    ctx = dict(base_ctx)
    ctx["cfg"] = _load_cfg()
    ctx["now_dt"] = _now_dt()
    ctx["now_s"] = _fmt(ctx["now_dt"])
    if args.with_leads:
        jobs = _read_jobs(conn)
        ledger = _read_ledger(ctx["ledger_dir"])
        cases, _why = _read_intake_cases(os.path.join(ctx["db_dir"], "intake-open-cases.json"))
        targets = _collect_contact_targets(jobs, ledger, cases)
        ctx["leads"] = _leads_lookup(targets)
    else:
        ctx["leads"] = None
    ctx["with_leads"] = bool(args.with_leads)
    return _sweep(conn, args, ctx)


def _derive_journey_fields(conn, journey_id, job):
    fields = {"client_id": None, "show_name": None, "contact_id": None, "job_id": None}
    if journey_id:
        row = conn.execute(
            "SELECT * FROM podcast_journey WHERE journey_id = ? ORDER BY handoff LIMIT 1",
            (journey_id,),
        ).fetchone()
        if row is not None:
            for key in ("client_id", "show_name", "contact_id", "job_id"):
                fields[key] = row[key]
    if job is not None:
        fields["job_id"] = fields["job_id"] or job.get("job_id")
        fields["client_id"] = fields["client_id"] or job.get("client_id")
        fields["show_name"] = fields["show_name"] or job.get("show_name")
        fields["contact_id"] = fields["contact_id"] or job.get("contact_id")
    return fields


def cmd_case_open(conn, args):
    now_s = _fmt(_now_dt())
    served = {}
    if args.payload:
        _obj, served = _load_payload(args.payload)
    kind = args.kind or _pick(served, ("kind", "cause"))
    if not kind:
        raise _UsageError("case open needs --kind")
    job_id = args.job_id or _pick(served, ("job_id",)) or None
    journey_id = args.journey_id or _pick(served, ("journey_id",)) or None
    contact_id = args.contact_id or _pick(served, ("contact_id",)) or None
    handoff_raw = args.handoff if args.handoff is not None else _pick(served, ("handoff",))
    handoff = None
    if handoff_raw not in (None, ""):
        try:
            handoff = int(str(handoff_raw).strip())
        except ValueError:
            raise _UsageError("handoff must be an integer 1 to 9")
        if handoff not in HANDOFFS:
            raise _UsageError("handoff must be 1 to 9")
    if handoff is None and kind == "link_mismatch":
        handoff = 8
    owner = args.owner or _pick(served, ("owner",)) or None
    evidence = args.evidence if args.evidence is not None else _pick(served, ("evidence", "message", "note"))
    if isinstance(evidence, str) and evidence.strip():
        try:
            parsed = json.loads(evidence)
            if isinstance(parsed, (dict, list)):
                evidence = _ev(parsed)
        except ValueError:
            pass
    job = _read_job(conn, job_id) if job_id else None
    with _immediate(conn):
        if not journey_id:
            if job is not None:
                journey_id = _journey_id_for_job(job)
            elif job_id:
                jrow = conn.execute(
                    "SELECT journey_id FROM podcast_journey WHERE job_id = ? "
                    "ORDER BY updated_at DESC LIMIT 1", (job_id,)
                ).fetchone()
                if jrow is not None:
                    journey_id = jrow["journey_id"]
        base_id = _case_id_for(journey_id, handoff, kind)
        existing = _find_open_case(conn, journey_id, job_id, handoff)
        if existing is None:
            prior = _read_case(conn, base_id)
            if prior is not None and prior["state"] in CASE_OPEN_STATES:
                existing = prior
        if existing is not None:
            out = dict(existing)
            out["ok"] = True
            out["created"] = False
            return out
        derived = _derive_journey_fields(conn, journey_id, job)
        case_id = base_id
        if _read_case(conn, case_id) is not None:
            case_id = _case_id_for(journey_id, handoff, kind, now_s)
        fields = {
            "case_id": case_id, "journey_id": journey_id,
            "job_id": job_id or derived.get("job_id"),
            "client_id": args.client_id or derived.get("client_id"),
            "show_name": args.show_name or derived.get("show_name"),
            "contact_id": contact_id or derived.get("contact_id"),
            "handoff": handoff, "kind": kind, "state": "open",
            "owner": owner or OWNER_BY_HANDOFF.get(handoff),
            "opened_at": now_s, "acknowledged_by": None, "acknowledged_at": None,
            "last_checked_at": now_s, "last_action": None, "last_action_by": None,
            "last_action_at": None, "outcome": evidence, "resolved_at": None,
        }
        row = _insert_case(conn, fields)
    out = dict(row)
    out["ok"] = True
    out["created"] = True
    return out


def cmd_case_ack(conn, args):
    now_s = _fmt(_now_dt())
    served = {}
    at = args.at
    if args.payload:
        obj, flat = _load_payload(args.payload)
        _check_event(obj, "case_acknowledged")
        served = flat
        at = at or _pick(flat, ("at", "acknowledged_at"))
    case_id = args.case_id or _case_id_from_flat(served)
    by = args.by or _pick(served, ("by", "who", "viewer", "viewer_name", "name",
                                   "acknowledged_by", "actor", "requested_by"))
    if not case_id:
        raise _UsageError("case ack needs --case-id or a payload with case_id")
    if not by:
        raise _UsageError("case ack needs --by or a payload with the viewer name")
    ack_at = _norm_ts_arg(at, "at") if at else now_s
    with _immediate(conn):
        case = _read_case(conn, case_id)
        if case is None:
            raise _Refused("no such case_id: " + case_id)
        if case["state"] == "resolved":
            out = dict(case)
            out["ok"] = True
            out["already_resolved"] = True
            return out
        if case["state"] == "acknowledged":
            out = dict(case)
            out["ok"] = True
            out["already_acknowledged"] = True
            return out
        pending_recover = (case.get("last_action") in RECOVER_ACTIONS
                           and case.get("outcome") == "pending")
        if pending_recover:
            conn.execute(
                "UPDATE podcast_cases SET state = 'acknowledged', acknowledged_by = ?, "
                "acknowledged_at = ?, last_checked_at = ? WHERE case_id = ?",
                (by, ack_at, now_s, case_id),
            )
        else:
            conn.execute(
                "UPDATE podcast_cases SET state = 'acknowledged', acknowledged_by = ?, "
                "acknowledged_at = ?, last_checked_at = ?, last_action = 'acknowledged', "
                "last_action_by = ?, last_action_at = ? WHERE case_id = ?",
                (by, ack_at, now_s, by, now_s, case_id),
            )
        row = _read_case(conn, case_id)
    out = dict(row)
    out["ok"] = True
    return out


def cmd_case_resolve(conn, args):
    now_s = _fmt(_now_dt())
    served = {}
    outcome = args.outcome
    by = args.by
    if args.payload:
        _obj, flat = _load_payload(args.payload)
        served = flat
        outcome = outcome or _pick(flat, ("outcome", "resolution"))
        by = by or _pick(flat, ("by", "who", "actor"))
    case_id = args.case_id or _case_id_from_flat(served)
    if not case_id:
        raise _UsageError("case resolve needs --case-id")
    if not outcome or not str(outcome).strip():
        raise _UsageError("case resolve needs a non-empty outcome: a case closes only with an outcome")
    by = by or "operator"
    with _immediate(conn):
        case = _read_case(conn, case_id)
        if case is None:
            raise _Refused("no such case_id: " + case_id)
        if case["state"] == "resolved":
            out = dict(case)
            out["ok"] = True
            out["already_resolved"] = True
            return out
        _resolve_case_row(conn, case_id, str(outcome).strip()[:2000], by, now_s)
        row = _read_case(conn, case_id)
    out = dict(row)
    out["ok"] = True
    return out


def cmd_case_list(conn, args):
    clauses = []
    params = []
    if args.state:
        if args.state not in CASE_STATES:
            raise _UsageError("state must be one of " + ", ".join(CASE_STATES))
        clauses.append("state = ?")
        params.append(args.state)
    if args.job_id:
        clauses.append("job_id = ?")
        params.append(args.job_id)
    if args.journey_id:
        clauses.append("journey_id = ?")
        params.append(args.journey_id)
    if args.client_id:
        clauses.append("client_id = ?")
        params.append(args.client_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        "SELECT * FROM podcast_cases" + where + " ORDER BY opened_at, case_id", params
    ).fetchall()
    return {"ok": True, "cases": [dict(r) for r in rows], "count": len(rows)}


def _delivery_id_for(job_id, contact_id, channel, message_ref, at=None):
    if message_ref:
        # Proven message ids keep the original key exactly.
        raw = "|".join([job_id or "", contact_id or "", channel or "", message_ref])
    else:
        # No-proof (unconfirmed) rows have no provider message id. Scope the
        # identity to the observation time so distinct no-proof observations
        # stay apart while an identical repeat stays one row. The extra empty
        # segment keeps this key disjoint from every proven message_ref key.
        raw = "|".join([job_id or "", contact_id or "", channel or "", "",
                        "at=" + (at or "")])
    return "dlv-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def cmd_delivery_record(conn, args):
    now_s = _fmt(_now_dt())
    served = {}
    if args.payload:
        _obj, served = _load_payload(args.payload)
    job_id = args.job_id or _pick(served, ("job_id",))
    contact_id = args.contact_id or _pick(served, ("contact_id",)) or None
    channel = args.channel or _pick(served, ("channel",))
    message_ref = args.message_ref or _pick(served, ("message_ref", "messageRef", "ref"))
    if isinstance(message_ref, str):
        message_ref = message_ref.strip()
    state = args.state or _pick(served, ("state", "delivery_state"))
    at_raw = args.at or _pick(served, ("at", "sent_at"))
    checked_raw = args.checked_at or _pick(served, ("checked_at",))
    if not state and served.get("event") == "delivery_sent":
        state = "sent"
    if not job_id:
        raise _UsageError("delivery record needs --job-id")
    if channel not in DELIVERY_CHANNELS:
        raise _UsageError("channel must be sms or email")
    if state not in DELIVERY_STATES:
        raise _UsageError("state must be one of " + ", ".join(DELIVERY_STATES))
    if not message_ref and state != "unconfirmed":
        # No proof is recorded as unconfirmed; every other state needs the
        # provider message reference from proof.
        raise _UsageError("delivery record needs --message-ref from proof "
                          "(only state unconfirmed may omit it)")
    at = _norm_ts_arg(at_raw, "at") if at_raw else now_s
    checked_at = _norm_ts_arg(checked_raw, "checked_at") if checked_raw else now_s
    stored_ref = message_ref or None
    delivery_id = _delivery_id_for(job_id, contact_id, channel, stored_ref, at)
    with _immediate(conn):
        prior = conn.execute(
            "SELECT state FROM podcast_deliveries WHERE delivery_id = ?", (delivery_id,)
        ).fetchone()
        if prior is not None and prior["state"] == "delivered" and state in ("sent", "unconfirmed"):
            # A delivered proof is never downgraded by a weaker later reading.
            state = "delivered"
        conn.execute(
            "INSERT INTO podcast_deliveries (delivery_id, job_id, contact_id, channel, "
            "message_ref, state, at, checked_at) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(delivery_id) DO UPDATE SET job_id=excluded.job_id, "
            "contact_id=excluded.contact_id, channel=excluded.channel, "
            "message_ref=excluded.message_ref, state=excluded.state, "
            "at=excluded.at, checked_at=excluded.checked_at",
            (delivery_id, job_id, contact_id, channel, stored_ref, state, at, checked_at),
        )
        if stored_ref:
            # One true record per handoff: a proven row with a provider message
            # id replaces the earlier no-proof unconfirmed row for the same job,
            # contact and channel.
            conn.execute(
                "DELETE FROM podcast_deliveries WHERE delivery_id != ? AND job_id = ? "
                "AND contact_id IS ? AND channel = ? AND COALESCE(message_ref, '') = ''",
                (delivery_id, job_id, contact_id, channel),
            )
        row = conn.execute(
            "SELECT * FROM podcast_deliveries WHERE delivery_id = ?", (delivery_id,)
        ).fetchone()
    out = dict(row)
    out["ok"] = True
    return out


def cmd_delivery_list(conn, args):
    if args.channel and args.channel not in DELIVERY_CHANNELS:
        raise _UsageError("channel must be sms or email")
    rows = _read_deliveries(conn, job_id=args.job_id, contact_id=args.contact_id,
                            channel=args.channel)
    return {"ok": True, "deliveries": rows, "count": len(rows)}


def _recover_result(status, outcome, step=None, name=None, exit_code=None,
                    read_back=None):
    return {
        "ok": status in ("completed", "already_complete"),
        "status": status, "step": step, "name": name,
        "exit_code": exit_code, "read_back": read_back, "outcome": outcome,
    }


def _short_text(text, limit=200):
    return " ".join(str(text or "").split())[:limit]


def _parse_json_out(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return None


def _run_cmd(argv, cwd=None, timeout=180):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return None, "", "", "timed out after %d seconds" % timeout
    except OSError as exc:
        return None, "", "", "could not start: %s" % type(exc).__name__
    return proc.returncode, proc.stdout or "", proc.stderr or "", ""


def _scripts_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _receipt_key(job_id, step):
    return "podcast:%s:%s:%s" % (job_id, step, RECEIPT_ACTIONS[step])


def _receipt_state(conn, job_id, step):
    if not _table_exists(conn, "podcast_step_receipts"):
        return None
    row = conn.execute(
        "SELECT state FROM podcast_step_receipts WHERE job_id = ? AND step = ? AND action = ?",
        (job_id, str(step), RECEIPT_ACTIONS[step]),
    ).fetchone()
    return row["state"] if row is not None else None


def _has_artifact(conn, job_id, step, kind):
    if not _table_exists(conn, "podcast_step_artifacts"):
        return False
    row = conn.execute(
        "SELECT 1 FROM podcast_step_artifacts WHERE job_id = ? AND step = ? AND kind = ?",
        (job_id, str(step), kind),
    ).fetchone()
    return row is not None


def _state_writer_call(db_path, tail):
    """Call the existing sole state writer (podcast_state.py) CLI with explicit
    arguments for step receipts and step outputs. journey.py itself issues no
    podcast_jobs write; every write goes through the sole writer."""
    writer = os.path.join(_scripts_dir(), "podcast_state.py")
    if not os.path.isfile(writer):
        return None, None, "podcast_state.py missing"
    argv = [sys.executable, writer, "--db-path", db_path, "--json"] + list(tail)
    rc, out, err, why = _run_cmd(argv)
    if rc is None:
        return None, None, why
    return rc, _parse_json_out(out), _short_text(err or out)


def _begin_receipt(db_path, job_id, step):
    """Acquire the step receipt claim. Returns (failure_status, detail)."""
    rc, obj, detail = _state_writer_call(db_path, [
        "receipt", "begin", "--job-id", job_id, "--step", str(step),
        "--action", RECEIPT_ACTIONS[step],
        "--idempotency-key", _receipt_key(job_id, step)])
    if rc is None:
        return "uncertain", "receipt begin for step %s could not run: %s" % (step, detail)
    if rc != 0:
        status = "refused" if rc in (2, 3, 4) else "uncertain"
        return status, "receipt begin for step %s exited %s: %s" % (step, rc, detail)
    disposition = _text((obj or {}).get("disposition"))
    if disposition not in ("acquired", "already_complete", "in_progress"):
        return "uncertain", "receipt begin for step %s returned no readable disposition" % step
    return "", ""


def _recover_refresh_link(conn, case, job, db_path, state_dir):
    step = RECOVER_TARGETS["refresh_link"][0]
    name = STEP_NAMES[step]
    job_id = _text(job.get("job_id"))
    handoff = case.get("handoff")
    kind = _text(case.get("kind"))
    failed_step = _text(job.get("failed_step"))
    if not (handoff in (7, 8) or kind in ("link_mismatch", "refresh_link")
            or failed_step == step):
        return _recover_result(
            "refused", "refused: case does not owe step 16 link back; nothing redone",
            step=step, name=name)
    case_contact = _text(case.get("contact_id"))
    job_contact = _text(job.get("contact_id"))
    if case_contact and job_contact and case_contact != job_contact:
        return _recover_result(
            "refused", "refused: case contact does not match the job guest; nothing redone",
            step=step, name=name)
    required = ("episode_title", "episode_description", "episode_package_url",
                "speech_script_url", "podbean_permalink", "contact_id", "location_id")
    missing = [f for f in required if not _text(job.get(f))]
    if missing:
        return _recover_result(
            "refused",
            "refused: cannot build step 16 link-back values; missing: " + ", ".join(missing),
            step=step, name=name)
    driver = os.path.join(_scripts_dir(), "podcast_step_driver.py")
    if not os.path.isfile(driver):
        return _recover_result("refused", "refused: step driver missing; nothing redone",
                               step=step, name=name)
    if kind in ("link_mismatch", "refresh_link"):
        # The recorded link is wrong: reopen the completed step 16 claim and
        # drop its stale link-back artifact so the driver link-back runs again
        # instead of returning already_complete as a no-op.
        with _immediate(conn):
            if _table_exists(conn, "podcast_step_receipts"):
                conn.execute(
                    "UPDATE podcast_step_receipts SET state = 'begun', "
                    "result_sha256 = NULL, provider_ref = NULL, completed_at = NULL "
                    "WHERE job_id = ? AND step = ? AND action = ? AND state = 'complete'",
                    (job_id, step, RECEIPT_ACTIONS[step]),
                )
            if _table_exists(conn, "podcast_step_artifacts"):
                conn.execute(
                    "DELETE FROM podcast_step_artifacts WHERE job_id = ? AND step = ? "
                    "AND kind = 'link-back'",
                    (job_id, step),
                )
    if _receipt_state(conn, job_id, step) is None:
        status, detail = _begin_receipt(db_path, job_id, step)
        if status:
            return _recover_result(status, status + ": " + detail, step=step, name=name)
    # Existing safe executor: the step driver runs the one Step 16 field
    # write-back with read-back, artifact and receipt completion. A non-mismatch
    # case with a complete receipt still returns already_complete (no-op).
    argv = [sys.executable, driver, "--db-path", db_path, "--json", "link-back",
            "--job-id", job_id, "--state-dir", state_dir]
    rc, out, err, why = _run_cmd(argv)
    obj = _parse_json_out(out)
    if rc is None:
        return _recover_result("uncertain",
                               "uncertain: step 16 link-back could not run: " + why,
                               step=step, name=name)
    if rc == 0 and isinstance(obj, dict) and obj.get("disposition") == "already_complete":
        return _recover_result(
            "already_complete",
            "already complete: step 16 link-back receipt is complete; nothing redone "
            "and no contact field rewritten", step=step, name=name, exit_code=0,
            read_back={"receipt_state": "complete"})
    if rc == 0 and isinstance(obj, dict) and obj.get("link_back_verified") is True:
        receipt_after = _receipt_state(conn, job_id, step)
        artifact_after = _has_artifact(conn, job_id, step, "link-back")
        if receipt_after != "complete" or not artifact_after:
            return _recover_result(
                "uncertain",
                "uncertain: step 16 link-back exited 0 but read-back is receipt=%s artifact=%s"
                % (receipt_after, artifact_after),
                step=step, name=name, exit_code=0,
                read_back={"receipt_state": receipt_after, "artifact": artifact_after})
        return _recover_result(
            "completed",
            "completed: executed step 16 link-back for %s; field write-back verified "
            "with read-back, artifact recorded, receipt complete, exit 0" % job_id,
            step=step, name=name, exit_code=0,
            read_back={"link_back_verified": True, "receipt_state": "complete",
                       "artifact": True})
    detail = _short_text(err or out)
    if rc == 4 and "read-back" not in detail.lower():
        status = "refused"
    else:
        status = "uncertain"
    return _recover_result(
        status,
        "%s: step 16 link-back exited %s%s"
        % (status, rc, (": " + detail) if detail else ""),
        step=step, name=name, exit_code=rc)


def _job_preset(conn, job):
    preset = None
    if _table_exists(conn, "podcast_job_payloads"):
        row = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (_text(job.get("job_id")),),
        ).fetchone()
        if row is not None and row["payload_json"]:
            try:
                payload = json.loads(row["payload_json"])
            except ValueError:
                payload = None
            if isinstance(payload, dict) and payload.get("preset") in (
                    "interview", "solo", "season_strategy", "episode_asset_pack"):
                preset = payload.get("preset")
    if preset:
        return preset
    if _text(job.get("mode")) == "interview_style_podcast":
        return "interview"
    return "solo"


def _required_media_assets(conn, job):
    preset = _job_preset(conn, job)
    required = ["cover", "mp3"]
    if preset == "interview":
        required.append("teaser")
    return preset, required


def _local_asset_path(job_dir, asset):
    """Bounded local lookup for one missing Step 14 asset. Fails closed."""
    if asset == "cover":
        receipt = _read_json_quiet(os.path.join(job_dir, "cover-receipt.json"))
        if isinstance(receipt, dict):
            raw = _text(receipt.get("cover_path"))
            if raw:
                path = raw if os.path.isabs(raw) else os.path.join(job_dir, raw)
                if os.path.isfile(path):
                    return os.path.abspath(path), ""
    try:
        names = sorted(os.listdir(job_dir))
    except OSError:
        names = []
    exts = MEDIA_ASSET_EXTENSIONS[asset]
    candidates = [n for n in names
                  if not n.startswith(".") and n.lower().endswith(exts)
                  and os.path.isfile(os.path.join(job_dir, n))]
    if len(candidates) != 1:
        keyword = {"cover": "cover", "teaser": "teaser"}.get(asset)
        if keyword:
            narrowed = [n for n in candidates if keyword in n.lower()]
            if len(narrowed) == 1:
                candidates = narrowed
    if len(candidates) == 1:
        return os.path.abspath(os.path.join(job_dir, candidates[0])), ""
    if not candidates:
        return None, "no local %s file in the job folder" % asset
    return None, "more than one local %s file in the job folder" % asset


def _recover_resume_upload(conn, case, job, db_path, state_dir):
    step = RECOVER_TARGETS["resume_upload"][0]
    name = STEP_NAMES[step]
    job_id = _text(job.get("job_id"))
    handoff = case.get("handoff")
    kind = _text(case.get("kind"))
    failed_step = _text(job.get("failed_step"))
    if not (handoff in (6, 7) or kind == "resume_upload" or failed_step == step):
        return _recover_result(
            "refused", "refused: case does not owe step 14 Store media; nothing redone",
            step=step, name=name)
    case_contact = _text(case.get("contact_id"))
    job_contact = _text(job.get("contact_id"))
    if case_contact and job_contact and case_contact != job_contact:
        return _recover_result(
            "refused", "refused: case contact does not match the job guest; nothing redone",
            step=step, name=name)
    preset, required = _required_media_assets(conn, job)
    missing = [a for a in required if not _text(job.get(MEDIA_ASSET_URL_FIELDS[a]))]
    if not missing:
        return _recover_result(
            "already_complete",
            "already complete: all required media outputs are recorded for %s; "
            "nothing redone" % job_id, step=step, name=name,
            read_back={"required": required})
    job_dir = os.path.join(state_dir, "jobs", job_id)
    paths = {}
    for asset in missing:
        path, why = _local_asset_path(job_dir, asset)
        if path is None:
            return _recover_result(
                "refused",
                "refused: cannot locate the missing %s asset for step 14: %s; "
                "nothing uploaded" % (asset, why), step=step, name=name)
        paths[asset] = path
    client_name = " ".join(
        p for p in (_text(job.get("submitter_first_name")),
                    _text(job.get("submitter_last_name"))) if p)
    title = _text(job.get("episode_title"))
    location_id = _text(job.get("location_id"))
    mode = _text(job.get("mode"))
    if not client_name or not title or not location_id or not mode:
        return _recover_result(
            "refused",
            "refused: cannot build the step 14 upload job file; missing client name, "
            "episode title, location or mode", step=step, name=name)
    upload_script = os.path.join(_scripts_dir(), "caf", "media_upload", "upload_media.py")
    if not os.path.isfile(upload_script):
        return _recover_result("refused", "refused: media upload script missing; "
                               "nothing redone", step=step, name=name)
    receipt_before = _receipt_state(conn, job_id, step)
    if receipt_before is None:
        status, detail = _begin_receipt(db_path, job_id, step)
        if status:
            return _recover_result(status, status + ": " + detail, step=step, name=name)
        receipt_before = _receipt_state(conn, job_id, step)
    upload_job = {
        "job_id": job_id, "mode": mode, "preset": preset,
        "client_name": client_name, "episode_title": title,
        "location_id": location_id,
    }
    for asset in missing:
        upload_job[MEDIA_ASSET_PATH_KEYS[asset]] = paths[asset]
    job_file = os.path.join(job_dir, "step-14-resume-upload-job.json")
    try:
        os.makedirs(job_dir, exist_ok=True)
        with open(job_file, "w", encoding="utf-8") as fh:
            json.dump(upload_job, fh, ensure_ascii=False, sort_keys=True)
    except OSError as exc:
        return _recover_result(
            "refused", "refused: cannot write the single-asset step 14 job file: %s"
            % type(exc).__name__, step=step, name=name)
    argv = [sys.executable, upload_script, "store", "--job", job_file,
            "--required", ",".join(missing)]
    rc, out, err, why = _run_cmd(argv, cwd=_scripts_dir())
    obj = _parse_json_out(out)
    if rc is None:
        return _recover_result("uncertain",
                               "uncertain: step 14 media store could not run: " + why,
                               step=step, name=name)
    if rc != 0:
        detail = _short_text(err or out)
        if isinstance(obj, dict):
            pieces = [_text(obj.get("error")), _text(obj.get("detail"))[:160]]
            detail = _short_text(": ".join(p for p in pieces if p)) or detail
        status = "refused" if rc in (1, 2, 3) else "uncertain"
        return _recover_result(
            status,
            "%s: step 14 media store exited %s%s"
            % (status, rc, (": " + detail) if detail else ""),
            step=step, name=name, exit_code=rc)
    assets = obj.get("assets") if isinstance(obj, dict) else None
    uploaded = {}
    if isinstance(assets, dict):
        for asset in missing:
            info = assets.get(asset)
            if isinstance(info, dict) and _text(info.get("url")) \
                    and info.get("reachable") is True:
                uploaded[asset] = _text(info.get("url"))
    if set(uploaded) != set(missing):
        return _recover_result(
            "uncertain",
            "uncertain: step 14 media store exited 0 without a verified URL for: %s"
            % ", ".join(a for a in missing if a not in uploaded),
            step=step, name=name, exit_code=0,
            read_back={"uploaded": sorted(uploaded)})
    for asset in missing:
        field = MEDIA_ASSET_URL_FIELDS[asset]
        rc2, _obj2, detail2 = _state_writer_call(db_path, [
            "output", "--job-id", job_id, "--field", field,
            "--value", uploaded[asset]])
        if rc2 is None or rc2 != 0:
            return _recover_result(
                "uncertain",
                "uncertain: step 14 upload succeeded but output %s was not recorded: %s"
                % (field, detail2), step=step, name=name, exit_code=rc,
                read_back={"uploaded": sorted(uploaded)})
    evidence_path = os.path.join(job_dir, "step-14-resume-upload-result.json")
    try:
        with open(evidence_path, "w", encoding="utf-8") as fh:
            json.dump({"job_id": job_id, "step": step, "exit_code": rc,
                       "required": missing, "assets": assets},
                      fh, ensure_ascii=False, sort_keys=True)
    except OSError as exc:
        return _recover_result(
            "uncertain",
            "uncertain: step 14 upload succeeded but evidence file write failed: %s"
            % type(exc).__name__, step=step, name=name, exit_code=rc)
    if receipt_before != "complete":
        rc3, _obj3, detail3 = _state_writer_call(db_path, [
            "receipt", "complete", "--job-id", job_id, "--step", step,
            "--action", RECEIPT_ACTIONS[step],
            "--idempotency-key", _receipt_key(job_id, step),
            "--result-file", evidence_path])
        if rc3 is None or rc3 != 0:
            return _recover_result(
                "uncertain",
                "uncertain: step 14 upload and outputs succeeded but receipt "
                "completion failed: %s" % detail3, step=step, name=name, exit_code=rc,
                read_back={"uploaded": sorted(uploaded)})
    fresh = _read_job(conn, job_id) or {}
    mismatched = [a for a in missing
                  if _text(fresh.get(MEDIA_ASSET_URL_FIELDS[a])) != uploaded[a]]
    if mismatched:
        return _recover_result(
            "uncertain",
            "uncertain: step 14 upload exited 0 but job output read-back differs for: %s"
            % ", ".join(mismatched), step=step, name=name, exit_code=rc,
            read_back={"uploaded": sorted(uploaded)})
    receipt_after = _receipt_state(conn, job_id, step)
    if receipt_after != "complete":
        return _recover_result(
            "uncertain",
            "uncertain: step 14 upload finished but receipt read-back is %s" % receipt_after,
            step=step, name=name, exit_code=rc,
            read_back={"uploaded": sorted(uploaded), "receipt_state": receipt_after})
    note = "" if receipt_before != "complete" else " (receipt was already complete)"
    return _recover_result(
        "completed",
        "completed: executed step 14 Store media for missing asset(s) %s of %s; "
        "uploaded and verified, outputs recorded and read back, receipt complete%s, exit 0"
        % (", ".join(missing), job_id, note),
        step=step, name=name, exit_code=0,
        read_back={"assets": sorted(uploaded), "receipt_state": "complete"})


def _guest_contacts(conn, job):
    guests = set()
    job_id = _text(job.get("job_id"))
    if _table_exists(conn, "podcast_speakers"):
        try:
            rows = conn.execute(
                "SELECT DISTINCT contact_id FROM podcast_speakers WHERE job_id = ? "
                "AND lower(role) = 'guest' AND COALESCE(CAST(included AS INTEGER), 1) <> 0",
                (job_id,),
            ).fetchall()
            for row in rows:
                cid = _text(row["contact_id"])
                if cid:
                    guests.add(cid)
        except sqlite3.OperationalError:
            pass
    cid = _text(job.get("contact_id"))
    if cid:
        guests.add(cid)
    return guests


def _recover_resend_delivery(conn, case, job, db_path, state_dir):
    step = RECOVER_TARGETS["resend_delivery"][0]
    name = STEP_NAMES[step]
    job_id = _text(job.get("job_id"))
    handoff = case.get("handoff")
    kind = _text(case.get("kind"))
    failed_step = _text(job.get("failed_step"))
    # Authorization is the operator recover request (by is required in
    # cmd_recover) on an unresolved case; the delivery rows, mode, guest
    # identity and step 16 proof below are the safety evidence.
    if not (handoff == 9 or kind in ("resend_delivery", "delivery_failed")
            or failed_step in ("17", "18")):
        return _recover_result(
            "refused", "refused: case does not owe a guest delivery resend; nothing redone",
            step=step, name=name)
    if _text(job.get("mode")) != "interview_style_podcast":
        return _recover_result(
            "refused",
            "refused: no safe per-contact sender for this job: workflow enrollment "
            "applies to Interview mode only", step=step, name=name)
    rows = _read_deliveries(conn, job_id=job_id)
    failed_guests = sorted(set(
        _text(r.get("contact_id")) for r in rows
        if _text(r.get("state")) in ("failed", "unconfirmed")
        and _text(r.get("contact_id"))))
    # A guest who already has a delivered row on any channel is reached; never
    # resend to them.
    delivered_guests = set(
        _text(r.get("contact_id")) for r in rows
        if _text(r.get("state")) == "delivered" and _text(r.get("contact_id")))
    failed_guests = [g for g in failed_guests if g not in delivered_guests]
    if not failed_guests:
        return _recover_result(
            "refused",
            "refused: no failed or unconfirmed guest without a delivered channel "
            "for %s; nothing sent" % job_id, step=step, name=name)
    if len(failed_guests) > 1:
        return _recover_result(
            "refused",
            "refused: more than one guest has a failed or unconfirmed delivery; "
            "refusing to guess a recipient", step=step, name=name)
    guest = failed_guests[0]
    if guest not in _guest_contacts(conn, job):
        return _recover_result(
            "refused",
            "refused: the failed or unconfirmed contact is not a guest on this job; "
            "nothing sent", step=step, name=name)
    permalink = _text(job.get("podbean_permalink"))
    if not permalink:
        return _recover_result(
            "refused", "refused: enrollment gate not met: no Podbean permalink",
            step=step, name=name)
    if not _has_artifact(conn, job_id, "16", "link-back"):
        return _recover_result(
            "refused",
            "refused: enrollment gate not met: no verified step 16 link-back artifact",
            step=step, name=name)
    enroll_script = os.path.join(_scripts_dir(), "caf", "enrollment", "enroll.py")
    if not os.path.isfile(enroll_script):
        return _recover_result("refused", "refused: enrollment script missing; nothing sent",
                               step=step, name=name)
    job_dir = os.path.join(state_dir, "jobs", job_id)
    job_file = os.path.join(job_dir, "step-17-resend-enrollment-job.json")
    enroll_job = {
        "job_id": job_id, "mode": "interview_style_podcast",
        "contact_id": guest, "location_id": _text(job.get("location_id")),
        "podbean_permalink": permalink, "field_writeback_verified": True,
    }
    try:
        os.makedirs(job_dir, exist_ok=True)
        with open(job_file, "w", encoding="utf-8") as fh:
            json.dump(enroll_job, fh, ensure_ascii=False, sort_keys=True)
    except OSError as exc:
        return _recover_result(
            "refused",
            "refused: cannot write the per-contact enrollment job file: %s"
            % type(exc).__name__, step=step, name=name)
    state_file = os.path.join(state_dir, "ghl-state.json")
    argv = [sys.executable, enroll_script, "enroll", "--job", job_file,
            "--state", state_file]
    rc, out, err, why = _run_cmd(argv)
    obj = _parse_json_out(out)
    if rc is None:
        return _recover_result("uncertain",
                               "uncertain: per-contact enrollment could not run: " + why,
                               step=step, name=name)
    if rc == 0 and isinstance(obj, dict) and obj.get("enrolled") is True \
            and obj.get("verified") is True:
        workflows = obj.get("workflows") if isinstance(obj.get("workflows"), dict) else {}
        actions = [_text(info.get("action")) for info in workflows.values()
                   if isinstance(info, dict)]
        if any(a in ("enroll", "apply_tag") for a in actions):
            return _recover_result(
                "completed",
                "completed: executed resend_delivery for the single failed or "
                "unconfirmed guest via the per-contact workflow enrollment path; "
                "exit 0, enrollment verified by read-back",
                step=step, name=name, exit_code=0,
                read_back={"enrolled": True, "verified": True, "actions": actions})
        return _recover_result(
            "already_complete",
            "already complete: the guest already has the workflow enrollment tag "
            "(double-enrollment guard); no duplicate sent; exit 0",
            step=step, name=name, exit_code=0,
            read_back={"enrolled": True, "verified": True, "actions": actions})
    detail = ""
    if isinstance(obj, dict):
        detail = _short_text(": ".join(
            x for x in (_text(obj.get("error")), _text(obj.get("detail"))[:160]) if x))
    if not detail:
        detail = _short_text(err or out)
    if rc in (2, 4, 7):
        return _recover_result(
            "refused",
            "refused: per-contact enrollment exited %s%s"
            % (rc, (": " + detail) if detail else ""),
            step=step, name=name, exit_code=rc)
    return _recover_result(
        "uncertain",
        "uncertain: per-contact enrollment exited %s%s"
        % (rc, (": " + detail) if detail else ""),
        step=step, name=name, exit_code=rc)


def _recover_dispatch(conn, action, case, db_path, state_dir):
    job_id = _text(case.get("job_id"))
    if not job_id:
        return _recover_result("refused", "refused: case has no job bound; nothing redone")
    job = _read_job(conn, job_id)
    if job is None:
        return _recover_result("refused",
                               "refused: case job %s not found; nothing redone" % job_id)
    if action not in RECOVER_TARGETS:
        return _recover_result("refused", "refused: unknown recover action; nothing redone")
    if action == "refresh_link":
        return _recover_refresh_link(conn, case, job, db_path, state_dir)
    if action == "resume_upload":
        return _recover_resume_upload(conn, case, job, db_path, state_dir)
    return _recover_resend_delivery(conn, case, job, db_path, state_dir)


def _recover_job_lock(db_dir, job_id):
    """Non-blocking exclusive lock for one job's recover action.

    Held from the claim until the outcome is saved so two recover runs can
    never work on the same job at once; the OS releases it if the worker dies.
    Returns (fd, why): why is "" on success, busy or error otherwise.
    """
    if not job_id:
        return None, ""
    key = hashlib.sha256(job_id.encode("utf-8")).hexdigest()[:24]
    path = os.path.join(db_dir, ".recover-%s.lock" % key)
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None, "error"
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None, "busy"
    return fd, ""


def cmd_recover(conn, args):
    now_dt = _now_dt()
    now_s = _fmt(now_dt)
    cfg = _load_cfg()
    overlap_minutes = _recover_overlap_minutes(cfg)
    served = {}
    if args.payload:
        obj, flat = _load_payload(args.payload)
        _check_event(obj, "recover_requested")
        served = flat
    case_id = args.case_id or _case_id_from_flat(served)
    action = args.action or _pick(served, ("action", "recover_action"))
    by = args.by or _pick(served, ("by", "who", "requested_by", "requestedBy",
                                   "asked_by", "requester", "actor", "viewer", "name"))
    if not case_id:
        raise _UsageError("recover needs --case-id or a payload with case_id")
    if not action:
        raise _UsageError("recover needs --action")
    if action not in RECOVER_ACTIONS:
        if "publish" in str(action).lower():
            raise _Refused("publishing is never a recover action: " + str(action))
        raise _Refused("recover action must be one of " + ", ".join(RECOVER_ACTIONS))
    if not by:
        raise _UsageError("recover needs --by (who acted)")

    db_path = _resolve_db_path(args.db_path)
    state_dir = _resolve_state_dir(args.state_dir)
    db_dir = os.path.dirname(os.path.abspath(db_path)) or "."
    stamp = now_s
    lock_fd = None
    try:
        with _immediate(conn):
            case = _read_case(conn, case_id)
            if case is None:
                raise _Refused("no such case_id: " + case_id)
            if case["state"] == "resolved":
                raise _Refused("case is resolved; nothing to recover: " + case_id)
            last_action = case.get("last_action")
            started = _parse_ts(case.get("last_action_at"))
            outcome_prev = case.get("outcome")
            pending = (outcome_prev is None or outcome_prev == ""
                       or (isinstance(outcome_prev, str) and outcome_prev == "pending"))
            if last_action in RECOVER_ACTIONS and started is not None and pending:
                elapsed = (now_dt - started).total_seconds() / 60.0
                if elapsed < overlap_minutes:
                    raise _Refused(
                        "another recover action on case %s started %d seconds ago and has no result yet"
                        % (case_id, int(elapsed * 60)))
            lock_job = _text(case.get("job_id"))
            lock_fd, lock_why = _recover_job_lock(db_dir, lock_job)
            if lock_why == "busy":
                raise _Refused(
                    "another recover action is already working on job %s; nothing redone"
                    % lock_job)
            if lock_why:
                raise _Refused(
                    "cannot take the recover lock for job %s; nothing redone" % lock_job)
            conn.execute(
                "UPDATE podcast_cases SET last_action = ?, last_action_by = ?, "
                "last_action_at = ?, outcome = 'pending', last_checked_at = ? WHERE case_id = ?",
                (action, by, stamp, now_s, case_id),
            )
            claimed = _read_case(conn, case_id)

        result = _recover_dispatch(conn, action, claimed, db_path, state_dir)

        with _immediate(conn):
            current = _read_case(conn, case_id)
            if (current is not None and current.get("last_action") == action
                    and current.get("last_action_at") == stamp):
                conn.execute(
                    "UPDATE podcast_cases SET outcome = ?, last_checked_at = ? WHERE case_id = ?",
                    (result["outcome"][:2000], now_s, case_id),
                )
            final = _read_case(conn, case_id)
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass
    out = {
        "ok": bool(result["ok"]), "command": "recover", "case_id": case_id,
        "action": action, "by": by, "status": result.get("status"),
        "step": result.get("step"), "name": result.get("name"),
        "exit_code": result.get("exit_code"),
        "read_back": result.get("read_back"),
        "outcome": result["outcome"], "case": final,
    }
    if not result["ok"]:
        raise _RecoverRefused(out)
    return out


# ---------------------------------------------------------------------------
# Argument parser + dispatch
# ---------------------------------------------------------------------------

def build_parser():
    parser = _Parser(
        prog="journey.py",
        description="Journey record, cases and stage deadlines (Skill 58, F43).",
    )
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    parser.add_argument("--ledger-dir", default=None, help="override PODCAST_LEDGER_DIR")
    parser.add_argument("--state-dir", default=None, help="override PODCAST_ENGINE_STATE_DIR")
    sub = parser.add_subparsers(dest="command", required=True)

    r = sub.add_parser("record", help="record or update one handoff row")
    r.add_argument("--job-id", default=None)
    r.add_argument("--journey-id", default=None)
    r.add_argument("--handoff", type=int, default=None)
    r.add_argument("--state", default=None, choices=list(JOURNEY_STATES))
    r.add_argument("--evidence", default=None)
    r.add_argument("--expected-next", default=None)
    r.add_argument("--deadline-at", default=None)
    r.add_argument("--owner", default=None)
    r.add_argument("--happened-at", default=None)
    r.add_argument("--client-id", default=None)
    r.add_argument("--show-name", default=None)
    r.add_argument("--contact-id", default=None)
    r.add_argument("--submission-ref", default=None)
    r.add_argument("--invitation-id", default=None)
    r.add_argument("--payload", default=None, help="event JSON with fields or data")
    r.set_defaults(func=cmd_record)

    sw = sub.add_parser("sweep", help="build and update journeys from what exists")
    sw.add_argument("--with-leads", action="store_true",
                    help="also read Convert and Flow contacts for handoffs 1 and 2")
    sw.set_defaults(func=cmd_sweep)

    cs = sub.add_parser("case", help="case commands")
    csub = cs.add_subparsers(dest="case_command", required=True)
    co = csub.add_parser("open", help="open a case")
    co.add_argument("--kind", default=None)
    co.add_argument("--journey-id", default=None)
    co.add_argument("--job-id", default=None)
    co.add_argument("--contact-id", default=None)
    co.add_argument("--handoff", type=int, default=None)
    co.add_argument("--owner", default=None)
    co.add_argument("--evidence", default=None)
    co.add_argument("--client-id", default=None)
    co.add_argument("--show-name", default=None)
    co.add_argument("--payload", default=None)
    co.set_defaults(func=cmd_case_open)
    ca = csub.add_parser("ack", help="acknowledge a case")
    ca.add_argument("--case-id", default=None)
    ca.add_argument("--by", default=None)
    ca.add_argument("--at", default=None)
    ca.add_argument("--payload", default=None)
    ca.set_defaults(func=cmd_case_ack)
    cr = csub.add_parser("resolve", help="resolve a case with an outcome")
    cr.add_argument("--case-id", default=None)
    cr.add_argument("--outcome", default=None)
    cr.add_argument("--by", default=None)
    cr.add_argument("--payload", default=None)
    cr.set_defaults(func=cmd_case_resolve)
    cl = csub.add_parser("list", help="list cases")
    cl.add_argument("--state", default=None)
    cl.add_argument("--job-id", default=None)
    cl.add_argument("--journey-id", default=None)
    cl.add_argument("--client-id", default=None)
    cl.set_defaults(func=cmd_case_list)

    ds = sub.add_parser("delivery", help="delivery commands")
    dsub = ds.add_subparsers(dest="delivery_command", required=True)
    dr = dsub.add_parser("record", help="save a delivery proof row")
    dr.add_argument("--job-id", default=None)
    dr.add_argument("--contact-id", default=None)
    dr.add_argument("--channel", default=None)
    dr.add_argument("--message-ref", default=None)
    dr.add_argument("--state", default=None)
    dr.add_argument("--at", default=None)
    dr.add_argument("--checked-at", default=None)
    dr.add_argument("--payload", default=None)
    dr.set_defaults(func=cmd_delivery_record)
    dl = dsub.add_parser("list", help="list delivery rows")
    dl.add_argument("--job-id", default=None)
    dl.add_argument("--contact-id", default=None)
    dl.add_argument("--channel", default=None)
    dl.set_defaults(func=cmd_delivery_list)

    rv = sub.add_parser("recover", help="redo only the one missing step from receipts")
    rv.add_argument("--case-id", default=None)
    rv.add_argument("--action", default=None)
    rv.add_argument("--by", default=None)
    rv.add_argument("--payload", default=None)
    rv.set_defaults(func=cmd_recover)
    return parser


def _dispatch(args):
    db_path = _resolve_db_path(args.db_path)
    base_ctx = {
        "db_path": db_path,
        "db_dir": os.path.dirname(os.path.abspath(db_path)),
        "ledger_dir": _resolve_ledger_dir(args.ledger_dir),
        "state_dir": _resolve_state_dir(args.state_dir),
    }
    conn = _connect(db_path)
    try:
        if args.command == "sweep":
            return EXIT_OK, cmd_sweep(conn, args, base_ctx)
        if args.command == "record":
            return EXIT_OK, cmd_record(conn, args)
        if args.command == "recover":
            return EXIT_OK, cmd_recover(conn, args)
        if args.command == "case":
            if args.case_command == "open":
                return EXIT_OK, cmd_case_open(conn, args)
            if args.case_command == "ack":
                return EXIT_OK, cmd_case_ack(conn, args)
            if args.case_command == "resolve":
                return EXIT_OK, cmd_case_resolve(conn, args)
            return EXIT_OK, cmd_case_list(conn, args)
        if args.command == "delivery":
            if args.delivery_command == "record":
                return EXIT_OK, cmd_delivery_record(conn, args)
            return EXIT_OK, cmd_delivery_list(conn, args)
        raise _UsageError("unknown command")
    finally:
        try:
            conn.close()
        except Exception:
            pass


def main(argv=None):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print(json.dumps({"ok": False, "error": "refused: run as the node user, never root"}))
        return EXIT_ROOT
    try:
        args = build_parser().parse_args(argv)
    except _UsageError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return EXIT_USAGE
    try:
        code, out = _dispatch(args)
        print(json.dumps(out, ensure_ascii=False, default=str))
        return code
    except _RecoverRefused as exc:
        print(json.dumps(exc.payload, ensure_ascii=False, default=str))
        return EXIT_REFUSED
    except _Refused as exc:
        print(json.dumps({"ok": False, "refused": True, "error": str(exc)}))
        return EXIT_REFUSED
    except _UsageError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return EXIT_USAGE
    except _ConfigError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return EXIT_ERROR
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:300]}))
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())

