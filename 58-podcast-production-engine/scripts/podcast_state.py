#!/usr/bin/env python3
# podcast_state.py
#
# THE SOLE WRITER of the Podcast Production Engine state database.
#
# Design source: design/dashboard-design.md Section 5 (the persistence layer)
# plus PRD Section 6.5 (the reconciliation note: the webhook file ledger and this
# SQLite database are complementary layers of one state system; this module bridges
# them and keeps them in lockstep, one writer).
#
# Contract (dashboard-design D3, D4, Section 5.4):
#   - This is the ONLY code that opens podcast-engine.db read/write. Every pipeline
#     step calls it. The Command Center dashboard opens the same file read-only.
#   - Database file: PODCAST_DB_PATH env override, else
#     ~/.openclaw/podcast-engine/podcast-engine.db (SQLite, WAL, foreign_keys ON).
#     File mode 0600, directory 0700, owned by the OpenClaw runtime user.
#   - The legal-transition matrix (Section 5.2) is enforced here; illegal
#     transitions raise and exit non-zero.
#   - Every state change appends a podcast_job_events row automatically and
#     maintains updated_at.
#   - Error strings and notes pass through a redaction filter that never lets a
#     secret value or PII shape reach storage (labels and locations only).
#   - The writer refuses to write when podcast_client_state.active = 0 (churn).
#
# Fleet rules honored by this file:
#   - No build-house model provider id of any kind anywhere: this is a pure state
#     writer; it calls no model at all, so the no-runtime-model-provider guard has
#     nothing to flag. Runtime content routing (the client's chosen model, or
#     their configured default model) lives in the pipeline modules, never here.
#   - No em dash characters. No triple backtick fences in any produced output.
#   - Never prints a stored secret value. The single intentional secret emission is
#     `token mint`, which returns a freshly generated raw token exactly once (per
#     dashboard-design Section 11.2) and never persists it (hash only is stored).
#   - Move in silence: zero client-facing messages. Operator/machine output only.
#
# Stdlib only (sqlite3, argparse, hashlib, json, os, re, secrets, sys, datetime).
# Keep the stage taxonomy, status enum, and label map STABLE: the dashboard slice
# depends on this schema and vocabulary.

# PEP 563 — REQUIRED, not cosmetic. This module annotates with PEP 604 unions
# (`str | None`), which are evaluated AT DEF TIME on Python 3.9 and raise
# "TypeError: unsupported operand type(s) for |: 'type' and 'NoneType'". macOS
# ships 3.9 at /usr/bin/python3, and a non-interactive shell resolves there
# before Homebrew, so without this line THE SOLE STATE WRITER cannot be imported
# on a stock Mac box. The failure is doubly costly because the step driver
# reports the resulting ImportError as "podcast_state.py ... is missing from the
# build", sending operators to reinstall a file that is present and intact.
# 19 of the 29 sibling scripts in this directory already carry this import.
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed

# ---------------------------------------------------------------------------
# Constants: paths
# ---------------------------------------------------------------------------

DEFAULT_DB_REL = os.path.join(".openclaw", "podcast-engine", "podcast-engine.db")
DEFAULT_LEDGER_REL = os.path.join(".openclaw", "state", "podcast-engine", "intake-ledger")
DEFAULT_JOBINDEX_REL = os.path.join(".openclaw", "state", "podcast-engine", "job-index")

# U035: key name for the integrity checksum embedded in each roster/ledger record.
# SHA-256 of the canonical JSON (sorted keys, no whitespace) excluding this field.
ROSTER_CHECKSUM_KEY = "_checksum"

QUEUE_HOLD_DAYS = 60          # credit-out queue maximum hold (SPEC credit_out_queue)
PII_TOMBSTONE_DAYS = 90       # scrub PII this long after the terminal event (Section 10.2)
# U039: bound the media-key -> URL resolution so a hung Podbean API can never
# stall the caller. Overridable via env for the test harness / canary only.
RESOLVE_MEDIA_KEY_TIMEOUT = int(os.environ.get("PODBEAN_RESOLVE_TIMEOUT", "30"))


def _home() -> str:
    return os.path.expanduser("~")


def resolve_db_path(explicit: str | None = None) -> str:
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(_home(), DEFAULT_DB_REL)


def resolve_ledger_dir(explicit: str | None = None) -> str:
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_LEDGER_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(_home(), DEFAULT_LEDGER_REL)


def resolve_jobindex_dir() -> str:
    env = os.environ.get("PODCAST_JOBINDEX_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(_home(), DEFAULT_JOBINDEX_REL)


# ---------------------------------------------------------------------------
# Stage taxonomy (BINDING, keep stable; dashboard-design Section 5.2 and 7.2)
# ---------------------------------------------------------------------------

# Linear forward pipeline order (received ... complete). Index position powers the
# dashboard progress meter (9 segments).
FORWARD_ORDER = [
    "received",
    "researching",
    "writing",
    "in_qc",
    "generating_art",
    "producing_audio",
    "publishing",
    "enrolling",
    "complete",
]

# Holding / terminal states outside the linear path.
HOLDING_STATES = {"queued_credit_out", "blocked_standing"}
TERMINAL_STATES = {"complete", "failed"}

STATUS_SET = set(FORWARD_ORDER) | HOLDING_STATES | {"failed"}

# Client-facing labels (dashboard-design Section 7.2). The dashboard renders these;
# duplicated here so the writer can emit friendly machine output and so the map has
# a single canonical home. Client view never sees the raw status.
CLIENT_LABEL = {
    "received": "Received",
    "researching": "Researching",
    "writing": "Writing",
    "in_qc": "Quality review",
    "generating_art": "Creating artwork",
    "producing_audio": "Producing audio",
    "publishing": "Publishing",
    "enrolling": "Finalizing",
    "complete": "Live",
    "queued_credit_out": "On hold",
    "blocked_standing": "On hold",
    "failed": "Needs attention",
}

# queue_state enum (Section 5.1)
QUEUE_STATES = {"none", "held", "resumed", "aged_out"}

# Services that can deplete mid-run and push a job to the credit-out queue.
QUEUE_SERVICES = {"kie_ai", "ollama_cloud", "openrouter", "fish_audio"}

# Reasons a job can be held before publishing. These are NOT credit-out holds:
# they never enter the credit-out queue, carry no service and never auto resume.
PUBLISH_HOLD_REASONS = (
    "publish_destination_missing",
    "publish_destination_ambiguous",
    "publish_outcome_unknown",
)

# F22: Podcast Duo and Roundtable vocabulary (SPEC wave 4 fixed names).
PRODUCTS = ("basic", "duo", "roundtable")
GATES = ("none", "waiting_voice", "waiting_review", "waiting_group")
SPEAKER_ROLES = ("host", "guest")
SPEAKER_ANSWERS_STATES = ("none", "saved", "finished")
SPEAKER_SAMPLE_STATES = ("none", "uploaded", "ready", "failed", "expired", "deleted")
INVITATION_PURPOSES = ("interview", "progress")
INVITATION_STATES = ("created", "sent", "opened", "finished", "expired", "replaced")
PERMISSION_STATES = ("active", "revoked", "used_up")
PERMISSION_USE_STATES = ("reserved", "used")
VOICE_SAMPLE_STATES = ("pending_upload", "stored", "expired", "delete_requested", "deleted")
GROUP_STATES = ("open", "started", "closed")

# F22: the voice, permission, sample, link and upload numbers live in ONE config
# file (SPEC section 3 timing table). No copy of them is typed into this script.
VOICE_RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "voice-rules.json"
)
_VOICE_RULES_CACHE = None


def voice_rules() -> dict:
    """Read the voice-rules numbers from config/voice-rules.json (single source)."""
    global _VOICE_RULES_CACHE
    if _VOICE_RULES_CACHE is None:
        with open(VOICE_RULES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _VOICE_RULES_CACHE = (data.get("podcast_engine") or {}).get("voice_rules") or {}
    return _VOICE_RULES_CACHE

# SQLite status -> intake-ledger state vocabulary (webhook-design Section 3.2).
# The ledger uses short names for three stages (qc/art/audio); everything else
# matches. queue_state=aged_out overrides to the ledger 'aged_out' state.
STATUS_TO_LEDGER_STATE = {
    "received": "received",
    "researching": "researching",
    "writing": "writing",
    "in_qc": "qc",
    "generating_art": "art",
    "producing_audio": "audio",
    "publishing": "publishing",
    "enrolling": "enrolling",
    "complete": "complete",
    "queued_credit_out": "queued_credit_out",
    "blocked_standing": "blocked_standing",
    "failed": "failed",
}

# Output columns writable via the `output` subcommand (Section 5.1 outputs block).
# Whitelist: nothing else may be set through `output`. Values coerced by kind.
OUTPUT_COLUMNS = {
    "episode_title": "text",
    "episode_description": "text",
    "episode_number": "int",
    "podbean_permalink": "text",
    "episode_package_url": "text",
    "speech_script_url": "text",
    "book_teaser_url": "text",
    "mp3_media_url": "text",
    "cover_image_url": "text",
    # U039: the Podbean media keys are the DURABLE references. The *_media_url
    # columns above hold the temporary presigned/download URLs Podbean returns at
    # upload time; those expire. The keys never expire and can be re-resolved to
    # a fresh URL on demand via `resolve-media-key`. The key is the primary
    # reference; the URL is a derived, re-fetchable convenience.
    "mp3_media_key": "text",
    "cover_image_key": "text",
    "spoken_word_count": "int",
    "runtime_minutes": "real",
    "publish_timestamp": "text",
    "writing_model": "text",
    "research_tool": "text",
}

PII_COLUMNS = [
    "submitter_first_name",
    "submitter_last_name",
    "submitter_email",
    "submitter_phone",
]


class TransitionError(Exception):
    """Raised on an illegal state transition. Exit code 3."""


class MissingRequiredOutputError(TransitionError):
    """Raised (exit code 3, a blocked transition) when a forward advance would
    leave a producing stage whose required output artifact(s) were never set.
    A stage may not advance on a missing deliverable; the only escapes are to
    set the output first (via `output`) or to pass --force-waiver (audited)."""


class WriterRefused(Exception):
    """Raised when the client is deactivated (active = 0). Exit code 4."""


class UsageError(Exception):
    """Raised on bad arguments / missing rows. Exit code 2."""


# ---------------------------------------------------------------------------
# Time helpers (ISO 8601 UTC, matching datetime('now') SQLite text shape)
# ---------------------------------------------------------------------------

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    # 'YYYY-MM-DD HH:MM:SS' to match SQLite datetime('now') and enable text
    # comparison against queue_deadline and stored timestamps.
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_iso(s: str) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# ULID (Crockford base32, 26 chars, time-sortable). Stdlib only.
# ---------------------------------------------------------------------------

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def ulid() -> str:
    ts = int(time.time() * 1000) & ((1 << 48) - 1)
    rnd = secrets.randbits(80)
    value = (ts << 80) | rnd
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_job_id() -> str:
    return "pj_" + ulid()


def new_token_id() -> str:
    return "pdt_" + ulid()

def new_speaker_id() -> str:
    return "spk_" + ulid()

def new_invitation_id() -> str:
    return "inv_" + ulid()

def new_permission_id() -> str:
    return "perm_" + ulid()

def new_use_id() -> str:
    return "use_" + ulid()

def new_sample_id() -> str:
    return "smp_" + ulid()

def new_group_id() -> str:
    return "grp_" + ulid()

def _blank_to_none(value):
    """An optional CLI value of empty string clears the column to NULL."""
    if value is None or value == "":
        return None
    return value


# ---------------------------------------------------------------------------
# Redaction filter (Section 5.4). Never let a secret value or PII shape reach
# storage. Applied to every stored free-text field (last_error, event note).
# Order matters: most specific patterns first.
# ---------------------------------------------------------------------------

_REDACTIONS = [
    # Authorization / bearer headers
    (re.compile(r"(?i)\b(authorization|bearer)\b\s*[:=]?\s*\S+"), r"\1 [redacted]"),
    # Convert and Flow private integration token (pit- prefix, the PIT)
    (re.compile(r"\bpit-[A-Za-z0-9._\-]{8,}"), "[redacted-token]"),
    # Dashboard raw token: pdt_<slug>_<32 hex>. Leaves bare pdt_<ULID> token_ids alone.
    (re.compile(r"\bpdt_[a-z0-9][a-z0-9\-]*_[A-Fa-f0-9]{32}\b"), "[redacted-token]"),
    # Common provider key prefixes (OpenAI-style sk-, GitHub ghp_/pat, generic key_)
    (re.compile(r"(?i)\b(sk|rk|ghp|gho|pat|key|apikey|api_key)[-_][A-Za-z0-9]{12,}"), "[redacted-token]"),
    # key=value / key: value where the KEY looks secret
    (re.compile(r"(?i)\b(secret|token|password|passwd|api[_-]?key|client[_-]?secret|access[_-]?key)\b\s*[:=]\s*\S+"),
     r"\1=[redacted]"),
    # Email addresses (PII)
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[redacted-email]"),
    # Phone numbers: 10+ digits, allowing separators. Guarded so short cost/id
    # numbers are not swallowed.
    (re.compile(r"(?<!\w)\+?\d[\d\s().\-]{8,}\d(?!\w)"), "[redacted-phone]"),
    # Long hex runs (>= 32) are almost always hashes / keys.
    (re.compile(r"\b[A-Fa-f0-9]{32,}\b"), "[redacted-hex]"),
    # Long opaque token-like runs (>= 40 base64/url chars).
    (re.compile(r"\b[A-Za-z0-9_\-]{40,}\b"), "[redacted-secret]"),
]


def redact(text: str | None) -> str | None:
    if text is None:
        return None
    out = str(text)
    for pattern, repl in _REDACTIONS:
        out = pattern.sub(repl, out)
    return out


# ---------------------------------------------------------------------------
# Schema (dashboard-design Section 5.1, verbatim structure)
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS podcast_jobs (
  job_id            TEXT PRIMARY KEY,
  client_id         TEXT NOT NULL,
  location_id       TEXT NOT NULL,
  contact_id        TEXT NOT NULL,
  submission_fingerprint TEXT NOT NULL,
  invitation_id     TEXT,
  product           TEXT NOT NULL DEFAULT 'basic',
  gate              TEXT NOT NULL DEFAULT 'none',

  mode              TEXT NOT NULL CHECK (mode IN ('personal_podcast_style','interview_style_podcast')),
  style             TEXT NOT NULL CHECK (style IN ('counter_intuitive','vulnerable','provocative','passionate')),
  show_name         TEXT,
  host_name         TEXT,

  submitter_first_name TEXT,
  submitter_last_name  TEXT,
  submitter_email      TEXT,
  submitter_phone      TEXT,

  status            TEXT NOT NULL DEFAULT 'received' CHECK (status IN (
                      'received','researching','writing','in_qc','generating_art',
                      'producing_audio','publishing','enrolling','complete',
                      'failed','queued_credit_out','blocked_standing')),
  resume_stage      TEXT,
  hold_reason       TEXT,
  attempt_count     INTEGER NOT NULL DEFAULT 0,
  failed_step       TEXT,
  last_error        TEXT,

  queue_state       TEXT NOT NULL DEFAULT 'none' CHECK (queue_state IN
                      ('none','held','resumed','aged_out')),
  queued_at         TEXT,
  queued_service    TEXT,
  queue_deadline    TEXT,
  aged_out_at       TEXT,

  cost_accrued_usd  REAL NOT NULL DEFAULT 0,
  writing_model     TEXT,
  research_tool     TEXT,

  episode_title       TEXT,
  episode_description TEXT,
  episode_number      INTEGER,
  podbean_permalink   TEXT,
  episode_package_url TEXT,
  speech_script_url   TEXT,
  book_teaser_url     TEXT,
  mp3_media_url       TEXT,
  cover_image_url     TEXT,
  mp3_media_key       TEXT,
  cover_image_key     TEXT,
  spoken_word_count   INTEGER,
  runtime_minutes     REAL,
  publish_timestamp   TEXT,

  created_at        TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at        TEXT NOT NULL DEFAULT (datetime('now')),
  completed_at      TEXT,
  pii_scrubbed_at   TEXT,

  UNIQUE (client_id, submission_fingerprint)
);

CREATE INDEX IF NOT EXISTS idx_pj_client_status  ON podcast_jobs(client_id, status);
CREATE INDEX IF NOT EXISTS idx_pj_queue          ON podcast_jobs(queue_state, queue_deadline)
  WHERE queue_state = 'held';
CREATE INDEX IF NOT EXISTS idx_pj_contact        ON podcast_jobs(contact_id);
CREATE INDEX IF NOT EXISTS idx_pj_created        ON podcast_jobs(client_id, created_at DESC);

CREATE TABLE IF NOT EXISTS podcast_job_events (
  event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id      TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  at          TEXT NOT NULL DEFAULT (datetime('now')),
  from_status TEXT,
  to_status   TEXT,
  note        TEXT,
  cost_delta_usd REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_pje_job ON podcast_job_events(job_id, at);

CREATE TABLE IF NOT EXISTS podcast_job_payloads (
  job_id       TEXT PRIMARY KEY REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  payload_json TEXT NOT NULL,
  partial_state_json TEXT,
  stored_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- A durable, provider-neutral checkpoint for an individual runbook action.
-- The state writer, not an agent prompt or a second scheduler, owns these
-- claims.  A process that dies after `begin` retains the same idempotency key
-- on recovery; a completed action is never dispatched again.
CREATE TABLE IF NOT EXISTS podcast_step_receipts (
  job_id          TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  step            TEXT NOT NULL,
  action          TEXT NOT NULL,
  state           TEXT NOT NULL CHECK (state IN ('begun','complete')),
  idempotency_key TEXT NOT NULL,
  result_sha256   TEXT,
  provider_ref    TEXT,
  begun_at        TEXT NOT NULL DEFAULT (datetime('now')),
  completed_at    TEXT,
  PRIMARY KEY (job_id, step, action)
);
CREATE INDEX IF NOT EXISTS idx_psr_job ON podcast_step_receipts(job_id, begun_at);

-- Local evidence for worker-owned content and boundary actions.
-- Later steps need frozen research, blueprints and scripts after a restart.
-- The state writer owns the row; a new version of the same step and kind
-- supersedes the old one (revision + 1) and the old version is kept in
-- podcast_step_artifact_history so history is never lost.
CREATE TABLE IF NOT EXISTS podcast_step_artifacts (
  job_id          TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  step            TEXT NOT NULL,
  kind            TEXT NOT NULL,
  sha256          TEXT NOT NULL,
  content_json    TEXT NOT NULL,
  recorded_at     TEXT NOT NULL DEFAULT (datetime('now')),
  revision        INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (job_id, step, kind)
);
CREATE INDEX IF NOT EXISTS idx_psa_job ON podcast_step_artifacts(job_id, recorded_at);

-- Every superseded artifact version, kept so a replacement keeps its history.
CREATE TABLE IF NOT EXISTS podcast_step_artifact_history (
  job_id          TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  step            TEXT NOT NULL,
  kind            TEXT NOT NULL,
  revision        INTEGER NOT NULL,
  sha256          TEXT NOT NULL,
  content_json    TEXT NOT NULL,
  recorded_at     TEXT NOT NULL,
  superseded_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_psah_job
  ON podcast_step_artifact_history(job_id, step, kind, revision);

CREATE TABLE IF NOT EXISTS podcast_dashboard_tokens (
  token_id     TEXT PRIMARY KEY,
  client_id    TEXT NOT NULL,
  token_hash   TEXT NOT NULL UNIQUE,
  label        TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now')),
  last_used_at TEXT,
  revoked_at   TEXT,
  revoked_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_pdt_client ON podcast_dashboard_tokens(client_id);

CREATE TABLE IF NOT EXISTS podcast_client_state (
  client_id   TEXT PRIMARY KEY,
  active      INTEGER NOT NULL DEFAULT 1,
  deactivated_at TEXT,
  note        TEXT
);

-- F22: Podcast Duo and Roundtable tables (SPEC wave 4).
CREATE TABLE IF NOT EXISTS podcast_speakers (
  speaker_id         TEXT PRIMARY KEY,
  job_id             TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  contact_id         TEXT,
  speaker_index      INTEGER NOT NULL,
  role               TEXT NOT NULL CHECK (role IN ('host','guest')),
  display_name       TEXT,
  pronunciation_hint TEXT,
  sample_id          TEXT,
  answers_state      TEXT NOT NULL DEFAULT 'none' CHECK (answers_state IN ('none','saved','finished')),
  sample_state       TEXT NOT NULL DEFAULT 'none' CHECK (sample_state IN ('none','uploaded','ready','failed','expired','deleted')),
  included           INTEGER NOT NULL DEFAULT 1,
  created_at         TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at         TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_psp_job ON podcast_speakers(job_id, speaker_index);
CREATE INDEX IF NOT EXISTS idx_psp_contact ON podcast_speakers(contact_id);

CREATE TABLE IF NOT EXISTS podcast_invitations (
  invitation_id        TEXT PRIMARY KEY,
  job_id               TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  contact_id           TEXT NOT NULL,
  show_name            TEXT,
  product              TEXT NOT NULL DEFAULT 'basic',
  purpose              TEXT NOT NULL DEFAULT 'interview' CHECK (purpose IN ('interview','progress')),
  token_hash           TEXT NOT NULL UNIQUE,
  token_expires_at     TEXT NOT NULL,
  state                TEXT NOT NULL DEFAULT 'created' CHECK (state IN ('created','sent','opened','finished','expired','replaced')),
  question_set_version TEXT,
  reminder_count       INTEGER NOT NULL DEFAULT 0,
  last_sent_at         TEXT,
  created_at           TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at           TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_pinv_job ON podcast_invitations(job_id);
CREATE INDEX IF NOT EXISTS idx_pinv_contact ON podcast_invitations(contact_id);

CREATE TABLE IF NOT EXISTS podcast_voice_permissions (
  permission_id   TEXT PRIMARY KEY,
  client_id       TEXT NOT NULL,
  show_name       TEXT NOT NULL,
  contact_id      TEXT NOT NULL,
  wording_version TEXT NOT NULL,
  granted_at      TEXT NOT NULL DEFAULT (datetime('now')),
  scope           TEXT NOT NULL,
  max_episodes    INTEGER NOT NULL,
  state           TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active','revoked','used_up')),
  revoked_at      TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pvp_guest_show ON podcast_voice_permissions(client_id, show_name, contact_id);
CREATE INDEX IF NOT EXISTS idx_pvp_contact ON podcast_voice_permissions(contact_id);

CREATE TABLE IF NOT EXISTS podcast_permission_uses (
  use_id        TEXT PRIMARY KEY,
  permission_id TEXT NOT NULL REFERENCES podcast_voice_permissions(permission_id) ON DELETE CASCADE,
  job_id        TEXT NOT NULL,
  state         TEXT NOT NULL CHECK (state IN ('reserved','used')),
  at            TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (permission_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_ppu_permission ON podcast_permission_uses(permission_id, state);

CREATE TABLE IF NOT EXISTS podcast_voice_samples (
  sample_id          TEXT PRIMARY KEY,
  permission_id      TEXT NOT NULL REFERENCES podcast_voice_permissions(permission_id) ON DELETE CASCADE,
  contact_id         TEXT,
  store              TEXT,
  file_ref           TEXT,
  transcript         TEXT,
  sha256             TEXT,
  size_bytes         INTEGER,
  seconds            REAL,
  uploaded_at        TEXT NOT NULL DEFAULT (datetime('now')),
  first_published_at TEXT,
  expires_at         TEXT,
  state              TEXT NOT NULL DEFAULT 'pending_upload' CHECK (state IN ('pending_upload','stored','expired','delete_requested','deleted')),
  delete_due_at      TEXT,
  deleted_at         TEXT,
  delete_proof       TEXT
);
CREATE INDEX IF NOT EXISTS idx_pvs_permission ON podcast_voice_samples(permission_id, state);
CREATE INDEX IF NOT EXISTS idx_pvs_contact ON podcast_voice_samples(contact_id);

CREATE TABLE IF NOT EXISTS podcast_groups (
  group_id        TEXT PRIMARY KEY,
  job_id          TEXT NOT NULL REFERENCES podcast_jobs(job_id) ON DELETE CASCADE,
  topic           TEXT,
  main_question   TEXT,
  host_contact_id TEXT,
  deadline_at     TEXT,
  min_guests      INTEGER NOT NULL,
  max_guests      INTEGER NOT NULL,
  state           TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','started','closed')),
  cast_frozen_at  TEXT,
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_pg_job ON podcast_groups(job_id);
"""


# ---------------------------------------------------------------------------
# Database connection + schema bootstrap
# ---------------------------------------------------------------------------

def ensure_dirs(db_path: str) -> None:
    d = os.path.dirname(db_path)
    if d and not os.path.isdir(d):
        os.makedirs(d, mode=0o700, exist_ok=True)
    if d:
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that shipped after the database was first created.

    Idempotent: columns already present are left untouched.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(podcast_jobs)").fetchall()}
    if "invitation_id" not in cols:
        conn.execute("ALTER TABLE podcast_jobs ADD COLUMN invitation_id TEXT")
    if "hold_reason" not in cols:
        conn.execute("ALTER TABLE podcast_jobs ADD COLUMN hold_reason TEXT")
    if "product" not in cols:
        conn.execute("ALTER TABLE podcast_jobs ADD COLUMN product TEXT NOT NULL DEFAULT 'basic'")
    if "gate" not in cols:
        conn.execute("ALTER TABLE podcast_jobs ADD COLUMN gate TEXT NOT NULL DEFAULT 'none'")
    art_cols = {r["name"] for r in conn.execute(
        "PRAGMA table_info(podcast_step_artifacts)").fetchall()}
    if "revision" not in art_cols:
        conn.execute("ALTER TABLE podcast_step_artifacts ADD COLUMN "
                     "revision INTEGER NOT NULL DEFAULT 1")


def connect(db_path: str) -> sqlite3.Connection:
    ensure_dirs(db_path)
    fresh = not os.path.exists(db_path)
    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.executescript(SCHEMA)
    _migrate(conn)
    if fresh and os.path.exists(db_path):
        try:
            os.chmod(db_path, 0o600)
        except OSError:
            pass
    return conn


def _load_job(conn: sqlite3.Connection, job_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        raise UsageError(f"no such job_id: {job_id}")
    return row


def _client_active(conn: sqlite3.Connection, client_id: str) -> bool:
    row = conn.execute(
        "SELECT active FROM podcast_client_state WHERE client_id = ?", (client_id,)
    ).fetchone()
    if row is None:
        return True  # absent row = never deactivated = active by default
    return int(row["active"]) == 1


def _assert_active(conn: sqlite3.Connection, client_id: str) -> None:
    if not _client_active(conn, client_id):
        raise WriterRefused(
            f"client '{client_id}' is deactivated (podcast_client_state.active = 0); "
            "writer refuses new state changes"
        )


# ---------------------------------------------------------------------------
# Transition matrix (dashboard-design Section 5.2)
# ---------------------------------------------------------------------------

def _forward_next(status: str) -> str | None:
    try:
        i = FORWARD_ORDER.index(status)
    except ValueError:
        return None
    if i + 1 < len(FORWARD_ORDER):
        return FORWARD_ORDER[i + 1]
    return None


# ---------------------------------------------------------------------------
# Required-outputs gate (preset/mode-aware). A forward advance may not LEAVE a
# producing stage until the artifact that stage exists to create has been
# recorded, so a job can never reach 'complete' (or slip past publishing) with
# no stored audio and no Podbean permalink. The requirement set is resolved per
# job from its preset flags, so document-only presets (season_strategy) and
# non-publishing presets (episode_asset_pack) are never falsely blocked.
# ---------------------------------------------------------------------------

# The four output-type presets and the mode -> default-preset derivation
# (config/presets.json is authoritative; these mirror it so the gate is
# self-contained and hermetic when the config is not on the path).
PRESET_ENUM = ("interview", "solo", "season_strategy", "episode_asset_pack")
MODE_DEFAULT_PRESET = {
    "interview_style_podcast": "interview",
    "personal_podcast_style": "solo",
}

# Fallback preset flag table (mirrors config/presets.json flags). Only the flags
# the gate reads are load-bearing; config values win when the file is present.
BUILTIN_PRESET_FLAGS = {
    "interview": {"research_stage": True, "render_audio": True,
                  "publish_podbean": True, "book_teaser": True, "store_media": True},
    "solo": {"research_stage": True, "render_audio": True,
             "publish_podbean": True, "book_teaser": False, "store_media": True},
    "season_strategy": {"research_stage": True, "render_audio": False,
                        "publish_podbean": False, "book_teaser": False, "store_media": False},
    "episode_asset_pack": {"research_stage": False, "render_audio": False,
                           "publish_podbean": False,
                           "book_teaser": "conditional_interview_source",
                           "store_media": True},
}

# (from_status, to_status) -> [(output_column, gate)]. A requirement applies only
# when its GATE is satisfied by the job's preset flags, so the same map is correct
# for every preset. Gates:
#   produces_media  - any of render_audio/publish_podbean/store_media (a real
#                     producing run, i.e. NOT the document-only season_strategy)
#   store_media     - the stored media package is a deliverable of this preset
#   publish_podbean - this preset publishes to Podbean (so a permalink is owed)
#   book_teaser     - strictly True (the conditional string never HARD-requires it)
REQUIRED_OUTPUTS_BY_TRANSITION = {
    # Leaving art (Step 10 cover): the cover image must exist.
    ("generating_art", "producing_audio"): [
        ("cover_image_url", "produces_media"),
    ],
    # Leaving publishing (Steps 12-16: documents, show notes, media upload,
    # Podbean, link-back): the stored audio, the Podbean permalink, and the
    # drafted show notes (episode_description) must exist. The description is
    # produced by Step 12.5 (SHOW NOTES) and is a hard publish input -- the
    # silent title-substitution fallback must never satisfy this gate.
    ("publishing", "enrolling"): [
        ("mp3_media_url", "store_media"),
        ("episode_package_url", "store_media"),
        ("podbean_permalink", "publish_podbean"),
        ("episode_description", "publish_podbean"),
        ("book_teaser_url", "book_teaser"),
    ],
    # Terminal backstop: no job reaches 'complete' missing its core deliverables.
    ("enrolling", "complete"): [
        ("mp3_media_url", "store_media"),
        ("episode_package_url", "store_media"),
        ("podbean_permalink", "publish_podbean"),
        ("cover_image_url", "produces_media"),
        ("episode_title", "produces_media"),
        ("episode_description", "produces_media"),
    ],
}

_PRESET_FLAGS_CACHE = None


def _preset_flags_map() -> dict:
    """config/presets.json flags (authoritative) merged over the builtin fallback.
    Never raises; a missing/broken config quietly falls back to the builtin table."""
    global _PRESET_FLAGS_CACHE
    if _PRESET_FLAGS_CACHE is not None:
        return _PRESET_FLAGS_CACHE
    flags_map = {name: dict(fl) for name, fl in BUILTIN_PRESET_FLAGS.items()}
    try:
        skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cfg = os.path.join(skill_root, "config", "presets.json")
        with open(cfg, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for name, spec in (data.get("presets") or {}).items():
            fl = spec.get("flags")
            if isinstance(fl, dict):
                flags_map[name] = fl
    except Exception:
        pass
    _PRESET_FLAGS_CACHE = flags_map
    return flags_map


def preset_flags(preset: str | None) -> dict:
    if not preset:
        return {}
    return _preset_flags_map().get(preset, {})


def resolve_preset(conn: sqlite3.Connection | None, job_id: str, mode: str) -> str | None:
    """Resolve a job's preset: an explicit, in-enum preset from the stored intake
    payload wins; otherwise derive the default from the production mode. Never
    raises (a producing mode always resolves to a full-deliverable default).

    The intake mapper (scripts/webhook/mapper.py) normalizes an intake-supplied
    preset via enum_normalization.preset to one of PRESET_ENUM (OPTION A, rem-5),
    so a canonical payload carrying an explicit preset is honored here; a payload
    with no preset falls through to the mode-derived default, unchanged."""
    preset = None
    if conn is not None:
        try:
            r = conn.execute(
                "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if r and r[0]:
                payload = json.loads(r[0])
                cand = payload.get("preset") if isinstance(payload, dict) else None
                if cand in PRESET_ENUM:
                    preset = cand
        except Exception:
            preset = None
    if not preset:
        preset = MODE_DEFAULT_PRESET.get(mode)
    return preset


def _gate_satisfied(gate: str, flags: dict) -> bool:
    if gate == "produces_media":
        return any(bool(flags.get(k)) for k in
                   ("render_audio", "publish_podbean", "store_media"))
    if gate in ("store_media", "publish_podbean", "render_audio"):
        return flags.get(gate) is True
    if gate == "book_teaser":
        # Strict True only; a conditional string ("conditional_interview_source")
        # is decided per-run and must never HARD-block the pipeline.
        return flags.get("book_teaser") is True
    return False


def required_outputs_for(frm: str, to_status: str, flags: dict) -> list:
    reqs = REQUIRED_OUTPUTS_BY_TRANSITION.get((frm, to_status), [])
    return [col for (col, gate) in reqs if _gate_satisfied(gate, flags)]


# A produced episode description (Step 12.5 SHOW NOTES) must be substantial,
# not a one-line stub that merely mirrors the title. The publish floor is 200
# chars (matches PODBEAN_MIN_DESCRIPTION_LEN in podbean_publish.sh), so the
# silent title-substitution fallback can never satisfy the gate.
MIN_EPISODE_DESCRIPTION_LEN = 200


def missing_required_outputs(row: sqlite3.Row, frm: str, to_status: str,
                             flags: dict) -> list:
    """Output columns that this (frm -> to_status) transition requires for the
    resolved preset but that are unset (NULL or empty) on the row.

    The `episode_description` column additionally carries a minimum-length rule:
    a present-but-too-short value (< MIN_EPISODE_DESCRIPTION_LEN chars) is
    reported as missing so the title-fallback can never satisfy the gate."""
    cols = set(row.keys())
    missing = []
    for col in required_outputs_for(frm, to_status, flags):
        val = row[col] if col in cols else None
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(col)
        elif col == "episode_description" and isinstance(val, str) \
                and len(val) < MIN_EPISODE_DESCRIPTION_LEN:
            missing.append(col)
    return missing


# ---------------------------------------------------------------------------
# Force-waiver tightening (master-plan 1.6). The waiver escape exists so a
# genuinely broken job can still move, but a client-facing 'complete' must
# never be reached by silently waiving a publish-required deliverable.
# ---------------------------------------------------------------------------

# Env override for the operator to explicitly authorize a one-off waive-to-
# complete on a REAL (non-test) job. This is the ONLY way a non-test job may
# waive past a publish-required gate; anything else fails closed.
OPERATOR_WAIVE_TO_COMPLETE_ENV = "PODCAST_OPERATOR_WAIVE_TO_COMPLETE"


TEST_CONTACT_ENV = "PODCAST_TEST_CONTACT_ID"


def _is_test_job(conn: sqlite3.Connection, job_id: str) -> bool:
    """A job is a TEST job only when its stored intake payload carries the
    `_test` flag AND the job's contact is the designated test contact in
    PODCAST_TEST_CONTACT_ID -- the same rule the webhook's test gate uses. A
    stray `_test` on a real guest's payload is ignored, so it can never turn
    that job into a test run that is refused completion. With no designated
    test contact configured no job can prove a test run."""
    test_contact = (os.environ.get(TEST_CONTACT_ENV) or "").strip()
    if not test_contact:
        return False
    try:
        r = conn.execute(
            "SELECT p.payload_json, j.contact_id FROM podcast_job_payloads p "
            "JOIN podcast_jobs j ON j.job_id = p.job_id WHERE p.job_id = ?",
            (job_id,),
        ).fetchone()
        if r and r[0] and str(r[1] or "").strip() == test_contact:
            payload = json.loads(r[0])
            if isinstance(payload, dict):
                return bool(payload.get("_test"))
    except Exception:
        return False
    return False


def _waiver_count(conn: sqlite3.Connection, job_id: str) -> int:
    """Cumulative number of required-outputs waivers already recorded for this
    job (audit events the waiver path writes). A job that has ever waived is
    marked for operator review on the next waive-to-complete."""
    try:
        r = conn.execute(
            "SELECT count(*) FROM podcast_job_events "
            "WHERE job_id = ? AND note LIKE '%required-outputs WAIVED%'",
            (job_id,),
        ).fetchone()
        return int(r[0]) if r and r[0] else 0
    except Exception:
        return 0


def _is_publish_required_preset(preset: str | None) -> bool:
    """True when the resolved preset publishes to Podbean (publish_podbean True)
    or stores media (store_media True) -- i.e. a preset whose deliverables are
    the client-facing assets a waiver must never silently skip."""
    if not preset:
        return False
    flags = preset_flags(preset)
    return bool(flags.get("publish_podbean")) or bool(flags.get("store_media"))


# ---------------------------------------------------------------------------
# Client-safety release gates (duplicate guest / rescue-advanced / no source).
#
# The near-miss these close: a guest whose episode had ALREADY been published
# was queued a second time and sat one step from re-publishing to a live client
# feed. Three holes lined up.
#
#   1. The create-time duplicate guard compared ONLY `submission_fingerprint`,
#      and that column holds TWO DIFFERENT FORMATS -- the webhook's canonical
#      job_key when one is supplied, and the local content sha256 otherwise
#      (see cmd_create, SK2-14). The two hash different field sets and can
#      never be compared to each other, so the same guest stored one way was
#      invisible to a submission stored the other way. A guard that only
#      catches byte-identical fingerprints is not a guard. `contact_id` is the
#      guest's real identity and was never compared at all.
#   2. A rescue/activation proof advances a REAL job parked in `received`
#      (SOP-PODCAST-07 Section 3 names that the PREFERRED proof path) and left
#      no marker behind, so a job a test pushed into the live queue was
#      indistinguishable from one its own production run advanced.
#   3. A package with no source material could walk all the way to a publish
#      step without anything stopping it.
#
# All three now fail CLOSED and require a per-job human release. The release is
# deliberately NOT a boolean: PODCAST_OPERATOR_RELEASE names the job_id (or, at
# create time, the guest identity) being released, so a stray `=1` left in a
# shell profile cannot silently disarm every gate on every job forever.
# ---------------------------------------------------------------------------

OPERATOR_RELEASE_ENV = "PODCAST_OPERATOR_RELEASE"

#: Operator reconciliation token for a publish_outcome_unknown hold: names the
#: job a person has checked in the channel before its hold may be released.
OPERATOR_RECONCILE_ENV = "PODCAST_OPERATOR_RECONCILE"

#: Transitions that put client-facing content in front of an audience. These
#: are the only ones the gates below stop; earlier production stages stay free
#: to move so a blocked job can still be worked on.
PUBLISH_WARD_STATUSES = frozenset({"publishing", "enrolling", "complete"})


def canonical_guest_id(contact_id) -> str:
    """Canonical, comparable form of a contact identifier.

    Case and punctuation carry no identity: `MayaRandleGuest01`,
    `mayarandleguest01` and `maya-randle-guest-01` are ONE guest. Folding them
    together is what lets the duplicate guard match a guest across the two
    stored fingerprint formats, which it could never do by comparing the
    fingerprints themselves.

    This deliberately over-matches rather than under-matches: it feeds a BLOCK,
    and a false stop costs a human release while a false pass costs a client a
    duplicate episode on a live feed.
    """
    return re.sub(r"[^a-z0-9]+", "", str(contact_id or "").lower())


def _release_granted(token: str, env_var: str = OPERATOR_RELEASE_ENV) -> bool:
    """True when the operator explicitly released THIS job / guest.

    The env var holds a comma- or whitespace-separated list of job ids or guest
    ids. Matching is canonical so the operator never has to reproduce
    punctuation exactly, and an empty or unset value never releases anything.
    env_var selects the operator token variable (release gates by default).
    """
    raw = os.environ.get(env_var, "")
    if not raw.strip() or not token:
        return False
    wanted = canonical_guest_id(token)
    if not wanted:
        return False
    return any(canonical_guest_id(part) == wanted
               for part in re.split(r"[,\s]+", raw) if part)


def _invitation_key(value) -> str | None:
    """Trimmed invitation id, or None when none was supplied."""
    text = str(value or "").strip()
    return text or None


def _job_by_fingerprint(conn, client_id: str, fingerprint: str):
    """The job of this client that already holds this submission fingerprint."""
    return conn.execute(
        "SELECT job_id, invitation_id, status FROM podcast_jobs "
        "WHERE client_id = ? AND submission_fingerprint = ?",
        (client_id, fingerprint),
    ).fetchone()


RETRY_LEDGER_NOTE = "operator-sanctioned retry"


def _ledger_retry_requested(args) -> bool:
    """True when the intake ledger record for this --job-key carries the
    operator-sanctioned retry mark webhook/ledger.register_retry writes.

    The webhook handler resets the ledger record to received and appends that
    note before it calls create again; a plain duplicate redelivery leaves the
    record failed and carries no retry note."""
    job_key = (getattr(args, "job_key", None) or "").strip()
    if not job_key:
        return False
    path = os.path.join(resolve_ledger_dir(getattr(args, "ledger_dir", None)),
                        job_key + ".json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError):
        return False
    if not isinstance(record, dict):
        return False
    notes = record.get("notes")
    if not isinstance(notes, list):
        return False
    for entry in reversed(notes):
        if isinstance(entry, dict) and isinstance(entry.get("note"), str):
            return entry["note"] == RETRY_LEDGER_NOTE
    return False


def _invitation_scoped_fingerprint(base: str, invitation_id: str) -> str:
    """Idempotency fingerprint for the same answers under a different invitation.

    A new invitation is a new episode: the same answers resubmitted under it
    must not be swallowed as a duplicate of the earlier job, while a repeat of
    this same submission (same invitation) hashes the same and returns the job
    created for it.
    """
    blob = "%s\ninvitation_id=%s" % (base, invitation_id)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _job_holding_invitation(conn, client_id: str, invitation_id: str,
                            contact_id: str) -> str | None:
    """job_id of this guest's job that already holds this invitation.

    Invitation values can collide between guests (an invite timestamp minted for
    two Facebook leads in the same second), so the holder is scoped to the
    guest's canonical identity: another guest's job never blocks this guest and
    is never treated as holding this guest's invitation.
    """
    rows = conn.execute(
        "SELECT job_id, contact_id FROM podcast_jobs "
        "WHERE client_id = ? AND invitation_id = ?",
        (client_id, invitation_id),
    ).fetchall()
    wanted = canonical_guest_id(contact_id)
    if not wanted:
        return None
    for row in rows:
        if canonical_guest_id(row["contact_id"]) == wanted:
            return row["job_id"]
    return None


def published_jobs_for_guest(conn, client_id: str, contact_id: str,
                             exclude_job_id: str | None = None) -> list:
    """Jobs for the SAME client and the SAME canonical guest that already
    reached an audience: a publish timestamp, a Podbean permalink, or status
    `complete`. Any one of those means an episode for this guest is live.

    Interview mode only. In Personal mode every episode carries the client's
    own contact id, so an unfiltered match would refuse every Personal episode
    after the first one for that client. Personal duplicates are already caught
    by the per-submission fingerprint (job_key) idempotency check.

    The canonical fold happens in Python, not SQL: SQLite's LOWER() is
    ASCII-only and cannot strip punctuation. The candidate set is one client's
    already-published episodes, which is small and indexed (idx_pj_contact).
    """
    wanted = canonical_guest_id(contact_id)
    if not wanted:
        return []
    rows = conn.execute(
        "SELECT job_id, contact_id, episode_title, podbean_permalink, "
        "publish_timestamp, status, invitation_id FROM podcast_jobs WHERE client_id = ? AND mode = "
        "'interview_style_podcast' AND ("
        "publish_timestamp IS NOT NULL OR podbean_permalink IS NOT NULL "
        "OR status = 'complete')",
        (client_id,),
    ).fetchall()
    return [r for r in rows
            if r["job_id"] != exclude_job_id
            and canonical_guest_id(r["contact_id"]) == wanted]


#: Canonical marker `advance --rescue-proof` stamps on the job event log.
RESCUE_ADVANCE_MARKER = "FORCE-ADVANCED BY RESCUE/TEST PATH"

#: Free-text notes that MEAN the same thing but predate the marker. The rows
#: this fix exists for were labelled by hand, so detection has to read what was
#: actually written, not only what we stamp from now on. A forward-only
#: structured marker would leave every already-queued job unguarded.
_RESCUE_NOTE_PATTERNS = (
    RESCUE_ADVANCE_MARKER.lower(),
    "sop-podcast-07",
    "activation rescue",
    "rescue proof",
    "proof flow",
    "force-advanced",
    "force advanced",
)


def rescue_advance_notes(conn, job_id: str) -> list:
    """Event notes showing this job was advanced by a rescue or test path
    rather than by its own production run."""
    try:
        rows = conn.execute(
            "SELECT note FROM podcast_job_events WHERE job_id = ? AND note IS NOT NULL",
            (job_id,),
        ).fetchall()
    except sqlite3.Error:
        return []
    found = []
    for r in rows:
        low = str(r["note"]).lower()
        if any(p in low for p in _RESCUE_NOTE_PATTERNS):
            found.append(r["note"])
    return found


#: Payload keys carrying the guest's own words -- the source material an
#: episode is written FROM. q1..q10 mirror compute_fingerprint's canonical set.
_SOURCE_ANSWER_KEYS = tuple(f"q{i}_answer" for i in range(1, 11)) + (
    "additional_info", "transcript", "interview_transcript", "raw_transcript",
)

#: Phrases a research package uses to admit it had nothing to work from. A
#: package that says this about itself must never reach a publish step quietly.
_NO_SOURCE_ADMISSIONS = (
    "no raw interview transcript",
    "no interview transcript",
    "no transcript was provided",
    "no transcript provided",
    "transcript not provided",
    "no transcript available",
    "no source material",
    "without a transcript",
)


def source_material_verdict(conn, job_id: str) -> tuple:
    """(verdict, detail) for whether this job has source material to write from.

    verdict is "present", "absent" or "unknown".

    Only a POSITIVE admission blocks: a recorded research package (or the stored
    intake payload) that SAYS in so many words that no transcript / no source
    material was provided. Absence of answers is deliberately NOT treated as
    absence of source material -- the engine accepts minimal payloads, so a
    "nothing found, therefore nothing exists" rule would false-stop legitimate
    jobs. UNKNOWN is a real and correct answer here, and it does not block.
    """
    # 1. A recorded research package that admits it had no source material.
    try:
        rows = conn.execute(
            "SELECT kind, content_json FROM podcast_step_artifacts WHERE job_id = ?",
            (job_id,),
        ).fetchall()
    except sqlite3.Error:
        rows = []
    for r in rows:
        low = str(r["content_json"] or "").lower()
        for phrase in _NO_SOURCE_ADMISSIONS:
            if phrase in low:
                return ("absent",
                        "the recorded '%s' artifact states: \"%s\"" % (r["kind"], phrase))

    # 2. The same admission carried on the stored intake payload.
    try:
        r = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    except sqlite3.Error:
        return ("unknown", "payload table unreadable")
    if not r or not r[0]:
        return ("unknown", "no stored intake payload (scrubbed, or never stored)")
    raw_low = str(r[0]).lower()
    for phrase in _NO_SOURCE_ADMISSIONS:
        if phrase in raw_low:
            return ("absent", "the stored intake payload states: \"%s\"" % phrase)

    # 3. Positively confirm the guest's own words are present, when they are.
    try:
        payload = json.loads(r[0])
    except (TypeError, ValueError):
        return ("unknown", "intake payload is not readable JSON")
    if not isinstance(payload, dict):
        return ("unknown", "intake payload is not a JSON object")
    nested = payload.get("answers")
    answers = nested if isinstance(nested, dict) else {}
    for key in _SOURCE_ANSWER_KEYS:
        val = payload.get(key)
        if val is None:
            val = answers.get(key)
        if isinstance(val, str):
            if val.strip():
                return ("present", "payload carries %s" % key)
        elif val not in (None, "", [], {}):
            return ("present", "payload carries %s" % key)
    # ponytail: no answers found is UNKNOWN, never "absent". Tighten to a block
    # only if intake is ever guaranteed to carry answers for every preset.
    return ("unknown", "no answers found, but absence is not an admission")


def assert_release_gates(conn, job_id: str, row, to_status: str) -> list:
    """The ONE client-safety chokepoint every forward mover routes through.

    Called by `advance` AND by `resume` -- a held job resumes straight back to
    its recorded resume_stage, which can itself BE `publishing`, and that path
    previously had no gate of any kind.

    Returns the list of findings that an explicit operator release OVERRODE, so
    the caller can record them inside its own transaction (the audit note and
    the transition then commit together, or neither does). Raises WriterRefused
    when there is no release: these are hard stops, not warnings.
    """
    if to_status not in PUBLISH_WARD_STATUSES:
        return []

    blocks = []

    # Interview mode only: in Personal mode every episode carries the client's
    # own contact id, so an unfiltered match would block every episode after
    # the first. Personal duplicates are caught by the fingerprint check.
    prior = (published_jobs_for_guest(conn, row["client_id"], row["contact_id"],
                                      exclude_job_id=job_id)
             if row["mode"] == "interview_style_podcast" else [])
    # A returning guest's NEW invitation is a new episode: a prior published
    # episode for the guest does not block when this job carries a non-empty
    # invitation_id that is different from every prior published job's.
    this_invitation = _invitation_key(row["invitation_id"])
    prior_invitations = {_invitation_key(r["invitation_id"]) for r in prior}
    new_invitation = bool(this_invitation) and this_invitation not in prior_invitations
    if prior and not new_invitation:
        first = prior[0]
        where = (first["podbean_permalink"] or first["publish_timestamp"]
                 or "already marked complete")
        blocks.append(
            "an episode for this guest (contact %s) is ALREADY PUBLISHED as job "
            "%s (%s); publishing this job would duplicate it on a live client feed"
            % (row["contact_id"], first["job_id"], where)
        )

    rescue = rescue_advance_notes(conn, job_id)
    if rescue:
        blocks.append(
            "this job was FORCE-ADVANCED by a rescue/test path rather than by its "
            "own production run (%r); a job a test moved into the live queue is not "
            "publishable without a human saying so" % (rescue[0],)
        )

    verdict, detail = source_material_verdict(conn, job_id)
    if verdict == "absent":
        blocks.append(
            "this job has NO source material to write an episode from: %s" % detail
        )

    if not blocks:
        return []
    if _release_granted(job_id):
        return blocks
    raise WriterRefused(
        "advance to '%s' refused for %s -- %s.  These are hard stops, not "
        "warnings. Release requires a human: set %s=%s for THIS run."
        % (to_status, job_id, "; ".join(blocks), OPERATOR_RELEASE_ENV, job_id)
    )


def check_transition(row: sqlite3.Row, to_status: str, preset: str | None = None,
                     waiver: bool = False) -> None:
    """Raise TransitionError if row.status -> to_status is not legal.

    Legal set (Section 5.2):
      - Forward adjacency along FORWARD_ORDER.
      - QC loop: in_qc -> writing (revision) while attempt_count < 3.
      - Any non-terminal stage -> queued_credit_out.
      - queued_credit_out -> resume_stage (via `resume`) or -> failed (aged out / fail).
      - Any stage -> failed on unrecoverable error.

    A legal forward advance is ADDITIONALLY gated on the required-outputs map:
    the producing stage being left must have recorded its deliverable artifact(s)
    for the job's (preset-resolved) flags, unless `waiver` is set. `preset`
    defaults to the mode default when omitted; hold/resume/fail/QC-loop
    transitions never touch outputs (they take the early returns below)."""
    frm = row["status"]

    if to_status not in STATUS_SET:
        raise TransitionError(f"unknown target status: {to_status}")

    if frm in TERMINAL_STATES:
        raise TransitionError(
            f"'{frm}' is terminal; re-dispatch happens through the engine, not this writer"
        )

    # Any stage -> failed is always permitted (unrecoverable error / three-strike).
    if to_status == "failed":
        return

    # Any non-terminal stage -> queued_credit_out (hold). Use `hold`, not `advance`.
    if to_status == "queued_credit_out":
        if frm == "queued_credit_out":
            raise TransitionError("already held")
        return

    # Leaving the hold: only to the recorded resume_stage. Use `resume`, not `advance`.
    if frm == "queued_credit_out":
        target = row["resume_stage"]
        if not target:
            raise TransitionError("held job has no resume_stage recorded")
        if to_status != target:
            raise TransitionError(
                f"held job may only resume to its resume_stage '{target}', not '{to_status}'"
            )
        return

    # blocked_standing: reachable from received (standing gate refuses at ingest).
    # Resumable to received or researching when standing is restored. Use `advance`.
    if to_status == "blocked_standing":
        if frm == "blocked_standing":
            raise TransitionError("already blocked on standing")
        if frm not in ("received",):
            raise TransitionError(
                f"blocked_standing is only reachable from 'received', not '{frm}'"
            )
        return

    # Leaving blocked_standing: back to received or forward to researching.
    if frm == "blocked_standing":
        if to_status not in ("received", "researching"):
            raise TransitionError(
                f"blocked_standing may only resume to 'received' or 'researching', not '{to_status}'"
            )
        return

    # QC revision loop.
    if frm == "in_qc" and to_status == "writing":
        if int(row["attempt_count"]) >= 3:
            raise TransitionError(
                "three-strike cap reached (attempt_count >= 3); the only legal exit "
                "from in_qc is 'failed'"
            )
        return

    # Forward adjacency.
    if to_status == _forward_next(frm):
        if preset is None:
            preset = MODE_DEFAULT_PRESET.get(row["mode"])
        missing = missing_required_outputs(row, frm, to_status, preset_flags(preset))
        if missing and not waiver:
            raise MissingRequiredOutputError(
                f"cannot advance {frm} -> {to_status}: preset "
                f"'{preset}' requires output(s) not yet recorded: {', '.join(missing)}. "
                f"Set them with `output` first, or pass --force-waiver to override "
                f"(the waiver is written to the job event log)."
            )
        return

    raise TransitionError(f"illegal transition: {frm} -> {to_status}")


# ---------------------------------------------------------------------------
# Event append + ledger bridge
# ---------------------------------------------------------------------------

def _append_event(conn, job_id, from_status, to_status, note, cost_delta=0.0):
    conn.execute(
        "INSERT INTO podcast_job_events (job_id, at, from_status, to_status, note, cost_delta_usd) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, iso(now_utc()), from_status, to_status, redact(note), float(cost_delta or 0.0)),
    )


def _touch(conn, job_id):
    conn.execute("UPDATE podcast_jobs SET updated_at = ? WHERE job_id = ?", (iso(now_utc()), job_id))


def _jobindex_path(job_id: str) -> str:
    return os.path.join(resolve_jobindex_dir(), job_id + ".jobkey")


def _link_ledger(job_id: str, job_key: str, ledger_dir: str) -> None:
    """Record the job_id <-> job_key linkage so later mutations can find the ledger
    file to keep it in lockstep, without adding a column to the fixed schema."""
    idx_dir = resolve_jobindex_dir()
    os.makedirs(idx_dir, mode=0o700, exist_ok=True)
    payload = {"job_key": job_key, "ledger_dir": ledger_dir}
    _atomic_write(_jobindex_path(job_id), json.dumps(payload))


class LedgerLinkageError(Exception):
    """The job index EXISTS but its ledger linkage cannot be resolved.

    T0-22: this used to be indistinguishable from "no ledger is configured".
    Both returned None, `_sync_ledger` returned immediately, no warning was
    emitted, and the advance reported success -- while the intake ledger, which
    is the atomic-claim mechanism, was never updated. A job that never had an
    index is a legitimate no-op; a job whose index is present but malformed,
    unreadable, or missing its job_key is a BROKEN LINKAGE and must be loud."""


def _resolve_ledger_file(job_id: str) -> str | None:
    """Return the ledger path, or None when no ledger is configured for this job.

    Raises LedgerLinkageError when the linkage exists but is broken."""
    idx = _jobindex_path(job_id)
    if not os.path.exists(idx):
        # Not configured: this job never came through the webhook intake layer.
        return None
    try:
        with open(idx, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise LedgerLinkageError(
            f"job index {idx} exists but could not be read or parsed: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise LedgerLinkageError(
            f"job index {idx} exists but does not contain an object"
        )
    job_key = data.get("job_key")
    if not job_key:
        raise LedgerLinkageError(
            f"job index {idx} exists but carries no job_key; the ledger record "
            f"for this job cannot be located"
        )
    ledger_dir = data.get("ledger_dir") or resolve_ledger_dir()
    return os.path.join(ledger_dir, job_key + ".json")


def _atomic_write(path: str, text: str) -> None:
    """Write text to path atomically: temp file + fsync + rename.

    U043: fsync the temp file before rename so the data hits stable storage
    before the directory entry is updated. Also fsync the directory after
    rename so the rename itself is durable. A crash at any point leaves
    either the old file or the new file -- never a partial write."""
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = path + ".tmp." + secrets.token_hex(6)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    # fsync the directory so the rename is durable.
    if d:
        try:
            dir_fd = os.open(d, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def verify_checksum(raw: str) -> None:
    """U035: Verify the integrity checksum embedded in a roster/ledger record.
    Raises ValueError if the checksum is present and does not match.
    Pre-U035 records without a _checksum field pass silently.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("ledger record is not valid JSON")
    if not isinstance(data, dict):
        raise ValueError("ledger record is not a JSON object")
    cs = data.get(ROSTER_CHECKSUM_KEY)
    if cs is None:
        return
    obj = {k: v for k, v in data.items() if k != ROSTER_CHECKSUM_KEY}
    canonical = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    actual = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(cs, actual):
        raise ValueError(
            f"ledger checksum MISMATCH: expected {cs[:16]}... got {actual[:16]}..."
        )


def _sync_ledger(job_id: str, status: str, queue_state: str) -> str:
    """Mirror the SQLite status onto the intake-ledger record the webhook layer
    created. SQLite is the queryable source of truth; the ledger is the atomic-claim
    mechanism. Read-modify-write preserves fields the webhook layer owns.

    Returns one of:
      "not_configured" -- no job index for this job; nothing to mirror (a no-op the
                         skill documents, e.g. a job that never came through the
                         webhook intake layer);
      "synced"         --  the ledger record was written;
      "broken"         --  the linkage exists but could not be resolved or written.

    T0-22: every one of those three used to be an unconditional `return None`,
    so a broken linkage produced no update, no warning, and an advance that
    reported success. The caller now consumes this value."""
    try:
        ledger_file = _resolve_ledger_file(job_id)
    except LedgerLinkageError as exc:
        sys.stderr.write(f"warning: ledger linkage broken for {job_id}: {exc}\n")
        return "broken"
    if not ledger_file:
        return "not_configured"
    if queue_state == "aged_out":
        ledger_state = "aged_out"
    else:
        ledger_state = STATUS_TO_LEDGER_STATE.get(status, status)
    try:
        record = {}
        if os.path.exists(ledger_file):
            with open(ledger_file, "r", encoding="utf-8") as fh:
                raw = fh.read()
            # U035: verify the integrity checksum before trusting the record
            # contents. A corrupt or truncated file is detected here.
            record = json.loads(raw)
            if isinstance(record, dict) and ROSTER_CHECKSUM_KEY in record:
                verify_checksum(raw)
        # A designated test intake stays in the terminal ledger "test" state.
        if record.get("state") != "test":
            record["state"] = ledger_state
        record["updated_at"] = iso(now_utc())
        record["sqlite_job_id"] = job_id
        # U035: embed an integrity checksum so truncation / corruption is
        # detected on the next read. Drop a pre-existing _checksum so the
        # compute is of content only.
        record.pop(ROSTER_CHECKSUM_KEY, None)
        raw_for_checksum = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        record[ROSTER_CHECKSUM_KEY] = hashlib.sha256(raw_for_checksum.encode("utf-8")).hexdigest()
        _atomic_write(ledger_file, json.dumps(record, indent=2))
    except (OSError, ValueError) as exc:
        sys.stderr.write(
            f"warning: ledger sync FAILED for {job_id} at {ledger_file}: {exc}\n"
        )
        return "broken"
    return "synced"


# ---------------------------------------------------------------------------
# Fingerprint (Section 5.1: sha256 of contact_id + style + q1..qN answers)
# ---------------------------------------------------------------------------

def compute_fingerprint(contact_id: str, style: str, payload: dict) -> str:
    parts = [str(contact_id or ""), str(style or "")]
    # Canonical answer fields, in order. Missing answers contribute empty strings so
    # the same submission always hashes identically.
    for i in range(1, 11):
        key = f"q{i}_answer"
        val = payload.get(key)
        if val is None and "answers" in payload and isinstance(payload["answers"], dict):
            val = payload["answers"].get(key)
        parts.append(_norm(val))
    parts.append(_norm(payload.get("additional_info")))
    blob = "\n".join(parts)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _norm(v) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip().lower()


# ---------------------------------------------------------------------------
# Subcommand implementations
# ---------------------------------------------------------------------------

def cmd_create(conn, args):
    if not os.path.exists(args.payload_file):
        raise UsageError(f"payload file not found: {args.payload_file}")
    with open(args.payload_file, "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    _assert_active(conn, args.client_id)
    invitation_id = _invitation_key(args.invitation_id)

    # SK2-14: the webhook layer already computed the authoritative canonical
    # job_key over the SUPERSET of submission fields (webhook/job_key.HASH_FIELDS).
    # Key THIS SQLite dedup off that SAME job_key so the two idempotency layers can
    # never disagree. Previously this layer hashed a NARROWER field set
    # (contact_id + style + q1..q10 + additional_info), so a submission the webhook
    # treats as NEW (e.g. differs only in transparency_answer / show_name / target
    # runtime --  fields the webhook hashes but the local fingerprint ignored) would
    # be seen here as a duplicate and NO episode would ever be created. Keying off
    # the webhook job_key closes that never-create/drop hole. When no job_key is
    # supplied (standalone CLI use, no webhook) we fall back to the local content
    # fingerprint so create still works.
    job_key = (args.job_key or "").strip()
    fingerprint = job_key if job_key else compute_fingerprint(args.contact_id, args.style, payload)

    # Idempotency: same (client_id, submission_fingerprint) never runs twice.
    # A new invitation is a new episode: identical answers submitted under a
    # DIFFERENT invitation are not a repeat of the earlier submission, so they
    # take an invitation-scoped fingerprint instead of returning the old job.
    existing = _job_by_fingerprint(conn, args.client_id, fingerprint)
    if (existing and invitation_id
            and _invitation_key(existing["invitation_id"]) != invitation_id):
        fingerprint = _invitation_scoped_fingerprint(fingerprint, invitation_id)
        existing = _job_by_fingerprint(conn, args.client_id, fingerprint)
    if existing:
        job_id = existing["job_id"]
        # U043: wrap the idempotent no-op in a transaction so the event + touch
        # + ledger re-sync are atomic (a crash mid-way cannot leave a partial
        # duplicate-handling record).
        conn.execute("BEGIN IMMEDIATE")
        try:
            retry_reset = (existing["status"] == "failed"
                           and _ledger_retry_requested(args))
            if retry_reset:
                # Operator-sanctioned retry of a failed job: the file ledger
                # register_retry reset the record to received, so put the job
                # back at the start and restore its payload; the step driver
                # then resumes instead of leaving a terminal failed row.
                ts = iso(now_utc())
                conn.execute(
                    "UPDATE podcast_jobs SET status = 'received', failed_step = NULL, "
                    "last_error = NULL, attempt_count = 0, queue_state = 'none', "
                    "queued_at = NULL, queued_service = NULL, queue_deadline = NULL, "
                    "resume_stage = NULL, updated_at = ? WHERE job_id = ?",
                    (ts, job_id),
                )
                conn.execute(
                    "INSERT INTO podcast_job_payloads (job_id, payload_json, stored_at) "
                    "VALUES (?,?,?) ON CONFLICT(job_id) DO UPDATE SET "
                    "payload_json = excluded.payload_json, stored_at = excluded.stored_at",
                    (job_id, json.dumps(payload, ensure_ascii=False), ts),
                )
                _append_event(conn, job_id, "failed", "received",
                              "operator-sanctioned retry reset job to received")
            else:
                _append_event(conn, job_id, None, None, "duplicate submission (idempotent no-op)")
            _touch(conn, job_id)
            if args.job_key:
                _link_ledger(job_id, args.job_key, resolve_ledger_dir(args.ledger_dir))
                _sync_ledger(job_id, _load_job(conn, job_id)["status"], _load_job(conn, job_id)["queue_state"])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        _emit(args, {"job_id": job_id,
                     "status": "received" if retry_reset else "duplicate",
                     "fingerprint": fingerprint})
        # run-begin is idempotent; mirroring on the duplicate path heals a card
        # missed while the board was down during the original create.
        row = _load_job(conn, job_id)
        _board_mirror_create(row)
        return

    # Guest-identity duplicate guard (client safety). The fingerprint lookup
    # above compares BYTES, and submission_fingerprint holds two different hash
    # formats (the webhook job_key vs the local content sha256), so it cannot
    # see the same guest stored the other way. Compare the guest's real,
    # canonical identity instead. An ALREADY PUBLISHED episode for this guest is
    # a hard stop, not a warning the pipeline may walk past.
    # Interview mode only: in Personal mode contact_id is the client's own
    # contact, so this would refuse every Personal episode after the first.
    already = (published_jobs_for_guest(conn, args.client_id, args.contact_id)
               if args.mode == "interview_style_podcast" else [])
    # A new invitation is a new episode: when the guest already has a published
    # job, let this one through only when the invitation is non-empty and no
    # job of this guest already holds it. Every other case refuses as before.
    new_invitation = (args.mode == "interview_style_podcast" and bool(invitation_id)
                      and not _job_holding_invitation(conn, args.client_id,
                                                      invitation_id, args.contact_id))
    if already and not new_invitation and not _release_granted(args.contact_id):
        first = already[0]
        where = (first["podbean_permalink"] or first["publish_timestamp"]
                 or "already marked complete")
        raise WriterRefused(
            "create refused: an episode for guest '%s' is ALREADY PUBLISHED as job "
            "%s (%s). This submission's fingerprint differs from that job's, so the "
            "byte-comparison idempotency check could not see it -- the guest identity "
            "did. Release requires a human: set %s=%s for THIS run."
            % (args.contact_id, first["job_id"], where,
               OPERATOR_RELEASE_ENV, args.contact_id)
        )

    job_id = new_job_id()
    ts = iso(now_utc())
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Re-check the invitation inside the write lock so two concurrent
        # creates holding the same invitation cannot both pass the read above.
        if (args.mode == "interview_style_podcast" and invitation_id
                and not _release_granted(args.contact_id)):
            holder = _job_holding_invitation(conn, args.client_id, invitation_id,
                                             args.contact_id)
            if holder:
                raise WriterRefused(
                    "create refused: invitation '%s' is already held by job %s "
                    "for client '%s'; one invitation is one episode."
                    % (invitation_id, holder, args.client_id)
                )
        conn.execute(
            "INSERT INTO podcast_jobs ("
            "job_id, client_id, location_id, contact_id, submission_fingerprint, "
            "invitation_id, product, mode, style, show_name, host_name, "
            "submitter_first_name, submitter_last_name, submitter_email, submitter_phone, "
            "status, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?, ?,?,?,?,?,?,?,?, 'received', ?, ?)",
            (
                job_id, args.client_id, args.location_id, args.contact_id, fingerprint,
                invitation_id, args.product, args.mode, args.style, args.show_name, args.host_name,
                args.first_name, args.last_name, args.email, args.phone,
                ts, ts,
            ),
        )
        conn.execute(
            "INSERT INTO podcast_job_payloads (job_id, payload_json, stored_at) VALUES (?,?,?)",
            (job_id, json.dumps(payload, ensure_ascii=False), ts),
        )
        _append_event(conn, job_id, None, "received", "job created from intake payload")

        # U043: link the ledger and sync state INSIDE the transaction, BEFORE
        # COMMIT. A crash between the SQLite write and the ledger write can no
        # longer leave the roster with a job that has no ledger evidence. If the
        # ledger sync is broken, we ROLLBACK the job creation entirely.
        if args.job_key:
            _link_ledger(job_id, args.job_key, resolve_ledger_dir(args.ledger_dir))
        ledger_sync = _sync_ledger(job_id, "received", "none")
        if ledger_sync == "broken":
            raise LedgerLinkageError(
                f"job creation for {job_id} was rolled back because its intake-ledger "
                f"record could not be resolved or written. Repair the job index / "
                f"ledger, then re-run."
            )

        conn.execute("COMMIT")
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK")
        # Lost a race to a concurrent create with the same fingerprint: reconcile.
        existing = _job_by_fingerprint(conn, args.client_id, fingerprint)
        if not existing:
            raise
        job_id = existing["job_id"]
        _append_event(conn, job_id, None, None, "duplicate submission (idempotent no-op)")
        _touch(conn, job_id)
        _emit(args, {"job_id": job_id, "status": "duplicate", "fingerprint": fingerprint})
        row = _load_job(conn, job_id)
        _board_mirror_create(row)
        return
    except Exception:
        conn.execute("ROLLBACK")
        raise

    _emit(args, {"job_id": job_id, "status": "received", "fingerprint": fingerprint})
    row = _load_job(conn, job_id)
    _board_mirror_create(row)


def cmd_advance(conn, args):
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    to_status = args.to
    # advance is only for forward and QC-loop transitions. The queue and failure
    # bookkeeping (queued_at, queue_deadline, resume_stage, aged flags) is owned by
    # the dedicated subcommands so state never goes half-set.
    if to_status == "queued_credit_out":
        raise UsageError("use `hold` to move a job onto the credit-out queue")
    if to_status == "failed":
        raise UsageError("use `fail` to mark a job failed")
    if row["status"] == "queued_credit_out":
        raise UsageError("use `resume` to bring a held job back to its resume_stage")
    if row["hold_reason"]:
        raise UsageError(
            f"job is held with publish reason {row['hold_reason']}; release it with "
            f"`resume --job-id` after operator reconciliation"
        )

    # Required-outputs gate (preset/mode-aware): a producing stage may not be left
    # until its deliverable artifact(s) are recorded, unless explicitly waived.
    preset = resolve_preset(conn, args.job_id, row["mode"])
    # --force-waiver takes an OPTIONAL reason string (nargs="?"): absent -> None
    # (no waiver); bare -> the const sentinel; with a value -> the operator reason.
    waiver_reason = getattr(args, "force_waiver", None)
    waiver = waiver_reason is not None
    waived = (missing_required_outputs(row, row["status"], to_status, preset_flags(preset))
              if waiver else [])
    check_transition(row, to_status, preset=preset, waiver=waiver)

    # ------------------------------------------------------------------ #
    # Force-waiver tightening (master-plan 1.6): the waiver escape must
    # never silently complete a real episode on missing publish deliverables.
    # ------------------------------------------------------------------ #
    # (1) UNCONDITIONAL test-state rule: a test job may NOT advance to
    #     'complete' at all (its ledger 'test' state is terminal short of a
    #     real episode). This fires with OR without a waiver flag -- a
    #     _test-tagged job can never become a real episode. A test job
    #     advancing anywhere else stays allowed so the test can walk the
    #     pipeline.
    is_test = _is_test_job(conn, args.job_id)
    if is_test and to_status == "complete":
        raise UsageError(
            "advance refused: job is a TEST run and a test job must not "
            "advance to 'complete'. Test jobs live in the ledger 'test' "
            "state and are never published."
        )
    if waiver:
        cum_waivers = _waiver_count(conn, args.job_id)
        # (2) Cumulative waivers: >= 1 waiver already on a publish-required
        #     preset means this job has a history of missing deliverables.
        #     A further waive-to-'complete' then routes to 'failed' (operator
        #     review) unless the operator explicitly overrides for THIS run.
        #     Never a silent 'complete'.
        waiving_to_complete = to_status == "complete"
        publish_required = _is_publish_required_preset(preset)
        operator_override = (
            os.environ.get(OPERATOR_WAIVE_TO_COMPLETE_ENV, "").strip() == "1"
        )
        if waiving_to_complete and publish_required and cum_waivers >= 1:
            if not operator_override:
                raise UsageError(
                    "advance refused: job {job} has already recorded {n} "
                    "required-outputs waiver(s) on a publish-required preset "
                    "and a further waiver would silently complete it. Route the "
                    "job to 'failed' for review, or set {env}=1 to explicitly "
                    "override for THIS run.".format(
                        job=args.job_id, n=cum_waivers, env=OPERATOR_WAIVE_TO_COMPLETE_ENV
                    )
                )
        # (3) --force-waiver is gated to test jobs: the reason string
        #     "[reason: test-run]" is rejected unless the job is explicitly
        #     tagged test_run. A waiver on a REAL job requires the operator
        #     override env as well (non-test waive-to-complete is gated above;
        #     here we gate the flag itself for the test-run reason).
        reason_text = str(waiver_reason or "").lower()
        if "test-run" in reason_text and not is_test:
            raise UsageError(
                "advance refused: --force-waiver reason 'test-run' is only valid "
                "for jobs explicitly tagged test_run (job payload `_test`). This "
                "job is not a test job."
            )

    # Client-safety release gates (duplicate guest / rescue-advanced / no
    # source material). Hard stops on any publish-ward transition; an explicit
    # operator release returns the findings so they are audited below inside
    # the same transaction as the transition itself.
    overridden = assert_release_gates(conn, args.job_id, row, to_status)

    frm = row["status"]
    conn.execute("BEGIN IMMEDIATE")
    try:
        sets = ["status = ?", "updated_at = ?"]
        vals = [to_status, iso(now_utc())]

        # QC revision increments the attempt counter (three-strike counter).
        if frm == "in_qc" and to_status == "writing":
            sets.append("attempt_count = attempt_count + 1")
            # Going back to writing replaces the old script, quality and audio
            # results and never reuses them. Frozen research, sizing and
            # blueprint (steps 3-5) stay; the driver then re-emits draft,
            # improvement, read-aloud and a fresh quality check.
            sets.extend(["writing_model = NULL", "mp3_media_url = NULL",
                         "mp3_media_key = NULL"])

        # Reaching complete stamps completed_at and purges the held payload.
        if to_status == "complete":
            sets.append("completed_at = ?")
            vals.append(iso(now_utc()))

        vals.append(args.job_id)
        conn.execute(f"UPDATE podcast_jobs SET {', '.join(sets)} WHERE job_id = ?", vals)

        if frm == "in_qc" and to_status == "writing":
            for table in ("podcast_step_artifacts", "podcast_step_receipts"):
                conn.execute(
                    "DELETE FROM %s WHERE job_id = ? AND step IN ('6','7','8','9','11')"
                    % table, (args.job_id,))
            _append_event(conn, args.job_id, frm, to_status,
                          "revision cleared the old script, quality and audio results")

        if float(args.cost_delta or 0.0) != 0.0:
            conn.execute(
                "UPDATE podcast_jobs SET cost_accrued_usd = cost_accrued_usd + ? WHERE job_id = ?",
                (float(args.cost_delta), args.job_id),
            )

        _append_event(conn, args.job_id, frm, to_status, args.note, args.cost_delta)

        # Audit trail for a required-outputs override so a waived advance is never
        # silent (operator-only note; no client-facing surface reads it).
        if waived:
            _append_event(conn, args.job_id, frm, to_status,
                          "required-outputs WAIVED via --force-waiver [reason: %s]: %s"
                          % (waiver_reason, ", ".join(waived)))

        # A rescue/activation proof advances a REAL job (SOP-PODCAST-07 Section
        # 3). Stamp a durable marker so the job can never later reach a publish
        # step as though its own production run had moved it.
        if getattr(args, "rescue_proof", False):
            _append_event(conn, args.job_id, frm, to_status, RESCUE_ADVANCE_MARKER)

        # Audit an operator release so a gate lifted by hand is never silent.
        for finding in overridden:
            _append_event(conn, args.job_id, frm, to_status,
                          "release gate OVERRIDDEN via %s: %s"
                          % (OPERATOR_RELEASE_ENV, finding))

        if to_status == "complete":
            conn.execute("DELETE FROM podcast_job_payloads WHERE job_id = ?", (args.job_id,))

        # U043: sync the ledger INSIDE the transaction, BEFORE COMMIT. A crash
        # between the SQLite write and the ledger write can no longer leave the
        # roster advanced without ledger evidence: if the ledger sync is broken,
        # we ROLLBACK the SQLite transition and raise. If a crash occurs after
        # the ledger write but before COMMIT, SQLite WAL recovery rolls back the
        # uncommitted transition --  the ledger is ahead (recoverable on the next
        # advance), never behind.
        ledger_sync = _sync_ledger(args.job_id, to_status, row["queue_state"])
        if ledger_sync == "broken":
            raise LedgerLinkageError(
                f"the {frm} -> {to_status} transition for {args.job_id} was rolled back "
                f"because its intake-ledger record could not be resolved or written. "
                f"The atomic-claim record must be in lockstep with the state machine; "
                f"repair the job index / ledger, then re-run."
            )

        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

    _emit(args, {"job_id": args.job_id, "from": frm, "to": to_status,
                 "ledger_sync": ledger_sync})
    _board_mirror_advance(row, to_status)


def cmd_output(conn, args):
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    field = args.field
    if field not in OUTPUT_COLUMNS:
        raise UsageError(
            f"'{field}' is not a writable output column; allowed: {', '.join(sorted(OUTPUT_COLUMNS))}"
        )
    kind = OUTPUT_COLUMNS[field]
    value = _coerce(args.value, kind)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(f"UPDATE podcast_jobs SET {field} = ?, updated_at = ? WHERE job_id = ?",
                     (value, iso(now_utc()), args.job_id))
        _append_event(conn, args.job_id, row["status"], row["status"], f"output set: {field}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": args.job_id, "field": field, "set": True})
    # The card lands with a placeholder at create; the first save of the real
    # episode title replaces it. Later title edits leave the card alone.
    if (field == "episode_title" and not (row["episode_title"] or "").strip()
            and (value or "").strip()):
        _board_mirror_title(args.job_id, value, row["client_id"], row["show_name"])


_RECEIPT_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def _receipt_token(label: str, value: str) -> str:
    """Validate an opaque checkpoint component before it reaches SQLite.

    Provider response bodies, prompts, media URLs, and raw request payloads do
    not belong in the receipt table.  The caller supplies only a stable action
    label, idempotency key, and optionally an opaque provider-side reference.
    """
    if not value or not _RECEIPT_TOKEN_RE.fullmatch(value):
        raise UsageError(
            f"{label} must be an opaque 1-128 character token "
            "([A-Za-z0-9._:-]); do not put content, URLs, or secrets in a receipt"
        )
    return value


def _sha256_file(path: str) -> str:
    if not path or not os.path.isfile(path):
        raise UsageError("--result-file must name a readable local evidence file")
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while True:
                block = fh.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
    except OSError as exc:
        raise UsageError(f"could not read --result-file: {exc}") from exc
    return digest.hexdigest()


def cmd_receipt(conn, args):
    """Claim or complete one idempotent runbook action.

    This is intentionally a tiny state-writer primitive, not a worker daemon.
    A registered agent calls `begin` before an external action, performs the
    action using this stable key, then records only an evidence digest with
    `complete`. A live begun receipt is deliberately NON-RUNNABLE to every
    later invocation. We cannot distinguish a dead worker from one that is
    between a remote side effect and its receipt, so replay is unsafe; reconcile
    the provider's supported idempotency/readback result before completing it.
    """
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    step = _receipt_token("step", args.step)
    action = _receipt_token("action", args.action)
    key = _receipt_token("idempotency key", args.idempotency_key)
    provider_ref = (_receipt_token("provider ref", args.provider_ref)
                    if args.provider_ref else None)
    evidence_hash = _sha256_file(args.result_file) if args.result_file else None
    if args.receipt_action == "complete" and evidence_hash is None:
        raise UsageError("receipt complete requires --result-file (only its SHA-256 is stored)")
    if args.receipt_action == "begin" and (args.result_file or args.provider_ref):
        raise UsageError("receipt begin accepts no --result-file or --provider-ref")

    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT state, idempotency_key, result_sha256, provider_ref "
            "FROM podcast_step_receipts WHERE job_id = ? AND step = ? AND action = ?",
            (args.job_id, step, action),
        ).fetchone()
        if existing and existing["idempotency_key"] != key:
            raise TransitionError(
                "duplicate dispatch refused: existing receipt has a different idempotency key"
            )

        if args.receipt_action == "begin":
            if existing is None:
                conn.execute(
                    "INSERT INTO podcast_step_receipts "
                    "(job_id, step, action, state, idempotency_key, begun_at) "
                    "VALUES (?, ?, ?, 'begun', ?, ?)",
                    (args.job_id, step, action, key, iso(now_utc())),
                )
                disposition = "acquired"
                _append_event(conn, args.job_id, row["status"], row["status"],
                              f"receipt begun: step={step} action={action}")
            elif existing["state"] == "complete":
                disposition = "already_complete"
            else:
                disposition = "in_progress"
            conn.execute("COMMIT")
            _emit(args, {"job_id": args.job_id, "step": step, "action": action,
                         "disposition": disposition, "idempotency_key": key})
            return

        if existing is None:
            raise TransitionError("receipt complete refused: action was never begun")
        if existing["state"] == "complete":
            if existing["result_sha256"] != evidence_hash or existing["provider_ref"] != provider_ref:
                raise TransitionError("duplicate completion refused: receipt evidence differs")
            conn.execute("COMMIT")
            _emit(args, {"job_id": args.job_id, "step": step, "action": action,
                         "disposition": "already_complete", "idempotency_key": key})
            return
        conn.execute(
            "UPDATE podcast_step_receipts SET state = 'complete', result_sha256 = ?, "
            "provider_ref = ?, completed_at = ? WHERE job_id = ? AND step = ? AND action = ?",
            (evidence_hash, provider_ref, iso(now_utc()), args.job_id, step, action),
        )
        _append_event(conn, args.job_id, row["status"], row["status"],
                      f"receipt complete: step={step} action={action}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": args.job_id, "step": step, "action": action,
                 "disposition": "completed", "idempotency_key": key,
                 "result_sha256": evidence_hash})


def cmd_artifact(conn, args):
    """Record one local worker artifact as canonical JSON. A new version of the
    same step and kind replaces the old one and bumps its revision; the old
    version is kept in podcast_step_artifact_history."""
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    step = _receipt_token("step", args.step)
    kind = _receipt_token("artifact kind", args.kind)
    if not args.file or not os.path.isfile(args.file):
        raise UsageError("artifact record requires a readable --file")
    try:
        with open(args.file, "rb") as handle:
            parsed = json.loads(handle.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UsageError("artifact --file must contain UTF-8 JSON") from exc
    canonical = json.dumps(parsed, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    now_s = iso(now_utc())
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT sha256, content_json, recorded_at, revision FROM podcast_step_artifacts "
            "WHERE job_id = ? AND step = ? AND kind = ?",
            (args.job_id, step, kind),
        ).fetchone()
        revision = 1
        previous_sha = None
        if existing is None:
            conn.execute(
                "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
                "content_json, recorded_at, revision) VALUES (?, ?, ?, ?, ?, ?, 1)",
                (args.job_id, step, kind, digest, canonical, now_s),
            )
            _append_event(conn, args.job_id, row["status"], row["status"],
                          f"artifact recorded: step={step} kind={kind}")
            disposition = "recorded"
        elif existing["sha256"] == digest:
            revision = int(existing["revision"] or 1)
            disposition = "already_recorded"
        else:
            old_revision = int(existing["revision"] or 1)
            revision = old_revision + 1
            previous_sha = existing["sha256"]
            conn.execute(
                "INSERT INTO podcast_step_artifact_history (job_id, step, kind, "
                "revision, sha256, content_json, recorded_at, superseded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (args.job_id, step, kind, old_revision, existing["sha256"],
                 existing["content_json"], existing["recorded_at"], now_s),
            )
            conn.execute(
                "UPDATE podcast_step_artifacts SET sha256 = ?, content_json = ?, "
                "recorded_at = ?, revision = ? WHERE job_id = ? AND step = ? AND kind = ?",
                (digest, canonical, now_s, revision, args.job_id, step, kind),
            )
            _append_event(conn, args.job_id, row["status"], row["status"],
                          f"artifact superseded: step={step} kind={kind} revision={revision}")
            disposition = "superseded"
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = {"job_id": args.job_id, "step": step, "kind": kind,
           "sha256": digest, "revision": revision, "disposition": disposition}
    if previous_sha is not None:
        out["previous_sha256"] = previous_sha
    _emit(args, out)


def _coerce(value: str, kind: str):
    if value is None:
        return None
    if kind == "int":
        return int(value)
    if kind == "real":
        return float(value)
    return str(value)


def _hold_for_publish_reason(conn, row, args, reason):
    """Hold ONE job for a publish reason without touching the credit-out queue.

    The job moves to the existing holding status blocked_standing with the exact
    reason in hold_reason and the stage to return to in resume_stage. It is a
    durable, non-runnable hold: the step driver never advances a blocked job,
    advance refuses while the hold is set, no queue field is written, there is
    no deadline and no service, and nothing auto resumes it. Repeating the same
    reason is an idempotent no-op; a different reason or a different existing
    hold is refused, never silently replaced.
    """
    if reason not in PUBLISH_HOLD_REASONS:
        raise UsageError(
            f"unknown hold reason '{reason}'; allowed: {', '.join(PUBLISH_HOLD_REASONS)}")
    job_id = args.job_id
    held_from = row["status"]
    existing_reason = row["hold_reason"]
    if held_from == "blocked_standing" and existing_reason:
        if existing_reason == reason:
            _emit(args, {"job_id": job_id, "held": True, "reason": reason,
                         "resume_stage": row["resume_stage"],
                         "disposition": "already_held"})
            return
        raise TransitionError(
            f"job {job_id} is already held with publish reason {existing_reason}; "
            f"refusing to replace it with {reason}")
    if held_from == "queued_credit_out":
        raise TransitionError(f"job {job_id} is already held on the credit-out queue")
    if held_from == "blocked_standing":
        raise TransitionError(f"job {job_id} is already blocked standing")
    if held_from in TERMINAL_STATES or held_from not in FORWARD_ORDER:
        raise TransitionError(
            f"job {job_id} status '{held_from}' cannot take a publish hold")

    now_text = iso(now_utc())
    conn.execute("BEGIN IMMEDIATE")
    try:
        fresh = _load_job(conn, job_id)
        already = (fresh["status"] == "blocked_standing"
                   and fresh["hold_reason"] == reason)
        if not already:
            if fresh["status"] != held_from or fresh["hold_reason"] is not None:
                raise TransitionError(
                    f"job {job_id} changed while the publish hold was being recorded")
            conn.execute(
                "UPDATE podcast_jobs SET status = 'blocked_standing', hold_reason = ?, "
                "resume_stage = ?, updated_at = ? WHERE job_id = ?",
                (reason, held_from, now_text, job_id),
            )
            _append_event(conn, job_id, held_from, "blocked_standing",
                          f"publish hold recorded: reason={reason}; resume_stage={held_from}")
            # Same ledger lockstep as every other transition: a broken linkage
            # rolls the hold back and never reports held.
            ledger_sync = _sync_ledger(job_id, "blocked_standing", fresh["queue_state"])
            if ledger_sync == "broken":
                raise LedgerLinkageError(
                    f"the publish hold for {job_id} was rolled back because its "
                    f"intake-ledger record could not be resolved or written. Repair "
                    f"the job index / ledger, then re-run."
                )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": job_id, "held": True, "reason": reason,
                 "resume_stage": fresh["resume_stage"] if already else held_from,
                 "disposition": "already_held" if already else "held"})
    if not already:
        _board_mirror_publish_hold(row, reason)


def cmd_hold(conn, args):
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    service = getattr(args, "service", None)
    reason = getattr(args, "reason", None)
    if bool(service) == bool(reason):
        raise UsageError("hold needs exactly one of --service or --reason")
    if reason is not None:
        if getattr(args, "partial_state_file", None):
            raise UsageError("--partial-state-file is only valid with --service")
        _hold_for_publish_reason(conn, row, args, reason)
        return
    if row["hold_reason"]:
        raise TransitionError(
            f"job is held with publish reason {row['hold_reason']}; release requires "
            f"explicit operator reconciliation with `resume --job-id` first"
        )
    if args.service not in QUEUE_SERVICES:
        raise UsageError(f"unknown service '{args.service}'; allowed: {', '.join(sorted(QUEUE_SERVICES))}")
    check_transition(row, "queued_credit_out")

    frm = row["status"]
    queued_at = now_utc()
    deadline = queued_at + timedelta(days=QUEUE_HOLD_DAYS)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE podcast_jobs SET status = 'queued_credit_out', queue_state = 'held', "
            "resume_stage = ?, queued_at = ?, queued_service = ?, queue_deadline = ?, "
            "updated_at = ? WHERE job_id = ?",
            (frm, iso(queued_at), args.service, iso(deadline), iso(queued_at), args.job_id),
        )
        if args.partial_state_file and os.path.exists(args.partial_state_file):
            with open(args.partial_state_file, "r", encoding="utf-8") as fh:
                partial = fh.read()
            conn.execute(
                "UPDATE podcast_job_payloads SET partial_state_json = ? WHERE job_id = ?",
                (partial, args.job_id),
            )
        # Operator-only note; service name never reaches the client surface.
        _append_event(conn, args.job_id, frm, "queued_credit_out",
                      f"held on credit-out (service={args.service}); resume_stage={frm}")
        # U043: sync the ledger INSIDE the transaction, BEFORE COMMIT.
        ledger_sync = _sync_ledger(args.job_id, "queued_credit_out", "held")
        if ledger_sync == "broken":
            raise LedgerLinkageError(
                f"the hold for {args.job_id} was rolled back because its intake-ledger "
                f"record could not be resolved or written. Repair the job index / "
                f"ledger, then re-run."
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": args.job_id, "held": True, "resume_stage": frm,
                 "queue_deadline": iso(deadline)})
    _board_mirror_advance(row, "queued_credit_out")


def _release_publish_hold(conn, row, args):
    """Explicit operator release of a publish reason hold.

    Restores the job to the stage it was held from. A publish_outcome_unknown
    hold also requires the operator reconciliation token naming THIS job
    (PODCAST_OPERATOR_RECONCILE), so an uncertain publish is never resumed
    silently: a person checks the channel for the episode first.
    """
    job_id = row["job_id"]
    reason = row["hold_reason"]
    target = row["resume_stage"]
    if not target:
        raise TransitionError("held job has no resume_stage recorded")
    if target in TERMINAL_STATES or target not in FORWARD_ORDER:
        raise TransitionError(f"held job resume_stage '{target}' is not a forward stage")
    if reason == "publish_outcome_unknown" and not _release_granted(
            job_id, OPERATOR_RECONCILE_ENV):
        raise WriterRefused(
            "publish_outcome_unknown hold for %s requires explicit operator "
            "reconciliation: check the channel for the episode first, then release "
            "THIS job with %s=%s" % (job_id, OPERATOR_RECONCILE_ENV, job_id)
        )
    overridden = assert_release_gates(conn, job_id, row, target)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE podcast_jobs SET status = ?, hold_reason = NULL, updated_at = ? "
            "WHERE job_id = ?",
            (target, iso(now_utc()), job_id),
        )
        _append_event(conn, job_id, "blocked_standing", target,
                      "publish hold released: reason=%s; resumed to %s" % (reason, target))
        for finding in overridden:
            _append_event(conn, job_id, "blocked_standing", target,
                          "release gate OVERRIDDEN via %s: %s"
                          % (OPERATOR_RELEASE_ENV, finding))
        ledger_sync = _sync_ledger(job_id, target, row["queue_state"])
        if ledger_sync == "broken":
            raise LedgerLinkageError(
                f"the release for {job_id} was rolled back because its intake-ledger "
                f"record could not be resolved or written. Repair the job index / "
                f"ledger, then re-run."
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": job_id, "resumed_to": target, "released_reason": reason})
    _board_mirror_advance(row, target)


def cmd_resume(conn, args):
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    if row["status"] == "blocked_standing" and row["hold_reason"]:
        _release_publish_hold(conn, row, args)
        return
    if row["status"] != "queued_credit_out":
        raise UsageError(f"job is not held (status={row['status']})")
    target = row["resume_stage"]
    if not target:
        raise TransitionError("held job has no resume_stage recorded")
    # A held job resumes DIRECTLY to its recorded stage, which can itself be a
    # publish-ward stage. Same chokepoint as advance; this path had no gate.
    overridden = assert_release_gates(conn, args.job_id, row, target)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE podcast_jobs SET status = ?, queue_state = 'resumed', queued_service = NULL, "
            "updated_at = ? WHERE job_id = ?",
            (target, iso(now_utc()), args.job_id),
        )
        _append_event(conn, args.job_id, "queued_credit_out", target,
                      "credit restored; resumed from queue")
        for finding in overridden:
            _append_event(conn, args.job_id, "queued_credit_out", target,
                          "release gate OVERRIDDEN via %s: %s"
                          % (OPERATOR_RELEASE_ENV, finding))
        # U043: sync the ledger INSIDE the transaction, BEFORE COMMIT.
        ledger_sync = _sync_ledger(args.job_id, target, "resumed")
        if ledger_sync == "broken":
            raise LedgerLinkageError(
                f"the resume for {args.job_id} was rolled back because its intake-ledger "
                f"record could not be resolved or written. Repair the job index / "
                f"ledger, then re-run."
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": args.job_id, "resumed_to": target})
    _board_mirror_advance(row, target)


def cmd_fail(conn, args):
    row = _load_job(conn, args.job_id)
    _assert_active(conn, row["client_id"])
    if row["status"] == "complete":
        raise TransitionError("cannot fail a completed job")
    frm = row["status"]
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE podcast_jobs SET status = 'failed', failed_step = ?, last_error = ?, "
            "hold_reason = NULL, updated_at = ? WHERE job_id = ?",
            (redact(args.step), redact(args.error), iso(now_utc()), args.job_id),
        )
        _append_event(conn, args.job_id, frm, "failed", f"failed at step: {args.step}")
        # Payload deleted on failure after the engine's founder notification (Section 10.2).
        conn.execute("DELETE FROM podcast_job_payloads WHERE job_id = ?", (args.job_id,))
        # U043: sync the ledger INSIDE the transaction, BEFORE COMMIT.
        ledger_sync = _sync_ledger(args.job_id, "failed", row["queue_state"])
        if ledger_sync == "broken":
            raise LedgerLinkageError(
                f"the fail for {args.job_id} was rolled back because its intake-ledger "
                f"record could not be resolved or written. Repair the job index / "
                f"ledger, then re-run."
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": args.job_id, "status": "failed", "failed_step": args.step})
    _board_mirror_advance(row, "failed")


def cmd_sweep_aged_out(conn, args):
    cutoff = iso(now_utc())
    held = conn.execute(
        "SELECT job_id, status, queue_deadline FROM podcast_jobs "
        "WHERE queue_state = 'held' AND queue_deadline IS NOT NULL AND queue_deadline < ?",
        (cutoff,),
    ).fetchall()
    dropped = []
    for r in held:
        job_id = r["job_id"]
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "UPDATE podcast_jobs SET status = 'failed', queue_state = 'aged_out', "
                "aged_out_at = ?, failed_step = 'credit_out_age_out', "
                "last_error = ?, updated_at = ? WHERE job_id = ?",
                (iso(now_utc()),
                 f"credit-out hold exceeded {QUEUE_HOLD_DAYS}-day maximum",
                 iso(now_utc()), job_id),
            )
            _append_event(conn, job_id, "queued_credit_out", "failed",
                          f"aged out after {QUEUE_HOLD_DAYS}-day credit-out maximum")
            # Purge the held payload immediately at age-out (Section 10.3).
            conn.execute("DELETE FROM podcast_job_payloads WHERE job_id = ?", (job_id,))
            # U043: sync the ledger INSIDE the transaction, BEFORE COMMIT.
            ledger_sync = _sync_ledger(job_id, "failed", "aged_out")
            if ledger_sync == "broken":
                conn.execute("ROLLBACK")
                sys.stderr.write(
                    f"warning: age-out for {job_id} rolled back --  ledger linkage broken\n"
                )
                continue  # skip this job; it stays held for the next sweep
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        dropped.append(job_id)
        reason, ask = BOARD_BLOCKED_REASONS["aged_out"]
        _board_call(
            ["close", "--job-id", job_id, "--status", "blocked",
             "--reason", reason, "--blocked-on-human", "operator", "--note", ask],
            f"close blocked {job_id}",
        )
    # Founder notification is engine-side; emit a machine line the cron can act on.
    _emit(args, {"aged_out_count": len(dropped), "aged_out_jobs": dropped})


def _scrub_due(row, now):
    """The default scrub policy: a terminal row PII_TOMBSTONE_DAYS after its
    terminal event, not scrubbed yet. An in-flight row is never due."""
    if row["status"] not in TERMINAL_STATES:
        return False
    terminal_ts = parse_iso(row["aged_out_at"]) or parse_iso(row["completed_at"]) or parse_iso(row["updated_at"])
    if terminal_ts and (now - terminal_ts) < timedelta(days=PII_TOMBSTONE_DAYS):
        return False
    if row["pii_scrubbed_at"]:
        return False
    return True


def cmd_scrub_pii(conn, args):
    if args.due:
        if args.job_id or args.client_id or args.force:
            raise UsageError("scrub-pii --due runs alone (no --job-id, --client-id or --force)")
        rows = conn.execute("SELECT * FROM podcast_jobs ORDER BY job_id").fetchall()
    elif args.job_id or args.client_id:
        if args.job_id:
            rows = conn.execute("SELECT * FROM podcast_jobs WHERE job_id = ?", (args.job_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM podcast_jobs WHERE client_id = ?", (args.client_id,)).fetchall()
    else:
        raise UsageError("scrub-pii requires --due, --job-id or --client-id")

    scrubbed = []
    now = now_utc()
    for r in rows:
        # Default policy: only terminal rows, PII_TOMBSTONE_DAYS after the terminal
        # event, unless --force. Never scrub an in-flight job by default.
        if args.force:
            if r["pii_scrubbed_at"]:
                continue
        elif not _scrub_due(r, now):
            continue
        job_id = r["job_id"]
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "UPDATE podcast_jobs SET submitter_first_name = NULL, submitter_last_name = NULL, "
                "submitter_email = NULL, submitter_phone = NULL, pii_scrubbed_at = ?, "
                "updated_at = ? WHERE job_id = ?",
                (iso(now), iso(now), job_id),
            )
            # Clear event notes for that job (10.2): notes may carry incidental PII.
            conn.execute("UPDATE podcast_job_events SET note = NULL WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM podcast_job_payloads WHERE job_id = ?", (job_id,))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        scrubbed.append(job_id)
    _emit(args, {"scrubbed_count": len(scrubbed), "scrubbed_jobs": scrubbed})


def cmd_deactivate_client(conn, args):
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO podcast_client_state (client_id, active, deactivated_at, note) "
            "VALUES (?, 0, ?, ?) "
            "ON CONFLICT(client_id) DO UPDATE SET active = 0, deactivated_at = excluded.deactivated_at, "
            "note = excluded.note",
            (args.client_id, iso(now_utc()), redact(args.note)),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"client_id": args.client_id, "active": 0})


# --- token subcommands ------------------------------------------------------

def cmd_token(conn, args):
    if args.token_action == "mint":
        _token_mint(conn, args)
    elif args.token_action == "revoke":
        _token_revoke(conn, args)
    elif args.token_action == "list":
        _token_list(conn, args)
    else:
        raise UsageError("token action must be mint | revoke | list")


def _token_mint(conn, args):
    if not args.client_id:
        raise UsageError("token mint requires --client-id")
    # Format: pdt_<client_slug>_<32 random hex> (dashboard-design Section 11.2).
    slug = re.sub(r"[^a-z0-9\-]", "", args.client_id.lower())
    raw = f"pdt_{slug}_{secrets.token_hex(16)}"
    token_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    token_id = new_token_id()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO podcast_dashboard_tokens (token_id, client_id, token_hash, label, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (token_id, args.client_id, token_hash, args.label, iso(now_utc())),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    # SHOW-ONCE: this raw value is emitted exactly once, never stored, never logged.
    # This is the single sanctioned secret emission (per Section 11.2). Only the
    # sha256 hash lives in the database.
    _emit(args, {
        "token_id": token_id,
        "client_id": args.client_id,
        "label": args.label,
        "raw_token_shown_once": raw,
        "notice": "store this now; it is never shown again and is not recoverable",
    })


def _token_revoke(conn, args):
    reason = redact(args.reason) if args.reason else "revoked"
    ts = iso(now_utc())
    if args.token_id:
        cur = conn.execute(
            "UPDATE podcast_dashboard_tokens SET revoked_at = ?, revoked_reason = ? "
            "WHERE token_id = ? AND revoked_at IS NULL",
            (ts, reason, args.token_id),
        )
        _emit(args, {"revoked": cur.rowcount, "token_id": args.token_id, "revoked_at": ts})
    elif args.client_id and args.all:
        cur = conn.execute(
            "UPDATE podcast_dashboard_tokens SET revoked_at = ?, revoked_reason = ? "
            "WHERE client_id = ? AND revoked_at IS NULL",
            (ts, reason, args.client_id),
        )
        _emit(args, {"revoked": cur.rowcount, "client_id": args.client_id, "revoked_at": ts})
    else:
        raise UsageError("token revoke requires --token-id, or --client-id with --all")


def _token_list(conn, args):
    if not args.client_id:
        raise UsageError("token list requires --client-id")
    rows = conn.execute(
        "SELECT token_id, label, created_at, last_used_at, revoked_at, revoked_reason "
        "FROM podcast_dashboard_tokens WHERE client_id = ? ORDER BY created_at DESC",
        (args.client_id,),
    ).fetchall()
    # NEVER emit token_hash or any raw value. Metadata only.
    out = []
    for r in rows:
        out.append({
            "token_id": r["token_id"],
            "label": r["label"],
            "created_at": r["created_at"],
            "last_used_at": r["last_used_at"],
            "status": "revoked" if r["revoked_at"] else "active",
            "revoked_at": r["revoked_at"],
            "revoked_reason": r["revoked_reason"],
        })
    _emit(args, {"client_id": args.client_id, "tokens": out})

# --- F22: Podcast Duo and Roundtable subcommands -----------------------------

def _load_speaker(conn, speaker_id):
    row = conn.execute(
        "SELECT * FROM podcast_speakers WHERE speaker_id = ?", (speaker_id,)).fetchone()
    if row is None:
        raise UsageError(f"no such speaker_id: {speaker_id}")
    return row


def _load_invitation(conn, invitation_id):
    row = conn.execute(
        "SELECT * FROM podcast_invitations WHERE invitation_id = ?", (invitation_id,)).fetchone()
    if row is None:
        raise UsageError(f"no such invitation_id: {invitation_id}")
    return row


def _load_permission(conn, permission_id):
    row = conn.execute(
        "SELECT * FROM podcast_voice_permissions WHERE permission_id = ?",
        (permission_id,)).fetchone()
    if row is None:
        raise UsageError(f"no such permission_id: {permission_id}")
    return row


def _load_sample(conn, sample_id):
    row = conn.execute(
        "SELECT * FROM podcast_voice_samples WHERE sample_id = ?", (sample_id,)).fetchone()
    if row is None:
        raise UsageError(f"no such sample_id: {sample_id}")
    return row


def _load_group(conn, group_id):
    row = conn.execute(
        "SELECT * FROM podcast_groups WHERE group_id = ?", (group_id,)).fetchone()
    if row is None:
        raise UsageError(f"no such group_id: {group_id}")
    return row


# --- speaker: cast rows (speaker 0 is always the host) ----------------------

_SPEAKER_SET_FIELDS = (
    "contact_id", "speaker_index", "display_name", "pronunciation_hint",
    "sample_id", "answers_state", "sample_state", "included",
)


def cmd_speaker(conn, args):
    if args.speaker_action == "add":
        _speaker_add(conn, args)
    elif args.speaker_action == "set":
        _speaker_set(conn, args)
    elif args.speaker_action == "list":
        _speaker_list(conn, args)
    else:
        raise UsageError("speaker action must be add | set | list")


def _speaker_add(conn, args):
    if not args.job_id:
        raise UsageError("speaker add requires --job-id")
    if not args.role:
        raise UsageError("speaker add requires --role host or guest")
    _load_job(conn, args.job_id)
    if args.speaker_index is not None:
        idx = args.speaker_index
    elif args.role == "host":
        idx = 0
    else:
        row = conn.execute(
            "SELECT COALESCE(MAX(speaker_index), 0) AS m FROM podcast_speakers WHERE job_id = ?",
            (args.job_id,),
        ).fetchone()
        idx = int(row["m"]) + 1 if int(row["m"]) >= 1 else 1
    ts = iso(now_utc())
    speaker_id = new_speaker_id()
    contact_id = _blank_to_none(args.contact_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if args.role == "guest" and contact_id:
            # One guest speaker row per job and contact: two guest events can
            # arrive together, so a second add returns the row already there.
            existing = conn.execute(
                "SELECT * FROM podcast_speakers WHERE job_id = ? AND contact_id = ? "
                "AND role = 'guest' ORDER BY speaker_index, speaker_id LIMIT 1",
                (args.job_id, contact_id),
            ).fetchone()
            if existing is not None:
                conn.execute("COMMIT")
                _emit(args, dict(existing))
                return
        conn.execute(
            "INSERT INTO podcast_speakers ("
            "speaker_id, job_id, contact_id, speaker_index, role, display_name, "
            "pronunciation_hint, sample_id, answers_state, sample_state, included, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                speaker_id, args.job_id, contact_id, idx, args.role,
                _blank_to_none(args.display_name), _blank_to_none(args.pronunciation_hint),
                _blank_to_none(args.sample_id),
                args.answers_state or "none", args.sample_state or "none",
                1 if args.included is None else args.included,
                ts, ts,
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_speaker(conn, speaker_id)))


def _speaker_set(conn, args):
    if not args.speaker_id:
        raise UsageError("speaker set requires --speaker-id")
    _load_speaker(conn, args.speaker_id)
    sets, vals = [], []
    for field in _SPEAKER_SET_FIELDS:
        value = getattr(args, field)
        if value is None:
            continue
        if field in ("contact_id", "display_name", "pronunciation_hint", "sample_id"):
            value = _blank_to_none(value)
        sets.append(f"{field} = ?")
        vals.append(value)
    sets.append("updated_at = ?")
    vals.append(iso(now_utc()))
    vals.append(args.speaker_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            f"UPDATE podcast_speakers SET {', '.join(sets)} WHERE speaker_id = ?", vals)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_speaker(conn, args.speaker_id)))


def _speaker_list(conn, args):
    if not args.job_id:
        raise UsageError("speaker list requires --job-id")
    rows = conn.execute(
        "SELECT * FROM podcast_speakers WHERE job_id = ? ORDER BY speaker_index, speaker_id",
        (args.job_id,),
    ).fetchall()
    _emit(args, {"job_id": args.job_id, "speakers": [dict(r) for r in rows]})


# --- gate: pause a job while it waits on a person ---------------------------

def cmd_gate(conn, args):
    if args.gate_action == "set":
        if not args.job_id or not args.gate:
            raise UsageError("gate set requires --job-id and --gate")
        _load_job(conn, args.job_id)
        new_gate = args.gate
    elif args.gate_action == "clear":
        if not args.job_id:
            raise UsageError("gate clear requires --job-id")
        _load_job(conn, args.job_id)
        new_gate = "none"
    else:
        raise UsageError("gate action must be set | clear")
    ts = iso(now_utc())
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE podcast_jobs SET gate = ?, updated_at = ? WHERE job_id = ?",
            (new_gate, ts, args.job_id),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, {"job_id": args.job_id, "gate": new_gate, "updated_at": ts})


# --- invitation: private guest links (hash-only token storage) --------------

_INVITATION_SET_FIELDS = (
    "contact_id", "show_name", "product", "purpose", "state",
    "question_set_version", "reminder_count", "last_sent_at", "token_expires_at",
)


def cmd_invitation(conn, args):
    if args.invitation_action == "create":
        _invitation_create(conn, args)
    elif args.invitation_action == "set":
        _invitation_set(conn, args)
    elif args.invitation_action == "get":
        _invitation_get(conn, args)
    elif args.invitation_action == "replace":
        _invitation_replace(conn, args)
    else:
        raise UsageError("invitation action must be create | set | get | replace")


def _new_link_token() -> tuple:
    """Mint one raw link token and its sha256. The raw value is never stored."""
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _invitation_create(conn, args):
    if not args.job_id or not args.contact_id:
        raise UsageError("invitation create requires --job-id and --contact-id")
    job = _load_job(conn, args.job_id)
    purpose = args.purpose or "interview"
    show_name = args.show_name or job["show_name"]
    product = args.product or job["product"] or "basic"
    link_days = int(voice_rules()["private_link_valid_days"])
    now = now_utc()
    ts = iso(now)
    expires = iso(now + timedelta(days=link_days))
    raw, token_hash = _new_link_token()
    invitation_id = new_invitation_id()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO podcast_invitations ("
            "invitation_id, job_id, contact_id, show_name, product, purpose, token_hash, "
            "token_expires_at, state, question_set_version, reminder_count, last_sent_at, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (invitation_id, args.job_id, args.contact_id, show_name, product, purpose,
             token_hash, expires, "created", _blank_to_none(args.question_set_version),
             0, None, ts, ts),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = dict(_load_invitation(conn, invitation_id))
    # SHOW-ONCE (same contract as `token mint`): the raw link token is printed
    # once here and is never stored, logged or recoverable.
    out["raw_token_shown_once"] = raw
    out["notice"] = "store this now; it is never shown again and is not recoverable"
    _emit(args, out)


def _invitation_set(conn, args):
    if not args.invitation_id:
        raise UsageError("invitation set requires --invitation-id")
    _load_invitation(conn, args.invitation_id)
    sets, vals = [], []
    for field in _INVITATION_SET_FIELDS:
        value = getattr(args, field)
        if value is None:
            continue
        if field in ("show_name", "question_set_version", "last_sent_at", "token_expires_at"):
            value = _blank_to_none(value)
        if field == "reminder_count" and value < 0:
            raise UsageError("reminder_count cannot be negative")
        sets.append(f"{field} = ?")
        vals.append(value)
    sets.append("updated_at = ?")
    vals.append(iso(now_utc()))
    vals.append(args.invitation_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            f"UPDATE podcast_invitations SET {', '.join(sets)} WHERE invitation_id = ?", vals)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_invitation(conn, args.invitation_id)))


def _invitation_get(conn, args):
    if not args.invitation_id:
        raise UsageError("invitation get requires --invitation-id")
    _emit(args, dict(_load_invitation(conn, args.invitation_id)))


def _copy_guest_answers(old_id: str, new_id: str, db_path: str) -> None:
    """Keep the guest's saved answers when a replace mints a new invitation id.

    The Command Center writes answers to guest-answers/<invitation_id>.json
    beside the job database. The same bytes are copied for the new invitation
    so the guest resumes where they stopped. No answers file means nothing to
    copy.
    """
    folder = os.path.join(os.path.dirname(os.path.abspath(db_path)), "guest-answers")
    src = os.path.join(folder, "%s.json" % old_id)
    if not os.path.isfile(src):
        return
    with open(src, "r", encoding="utf-8") as fh:
        text = fh.read()
    _atomic_write(os.path.join(folder, "%s.json" % new_id), text)


def _invitation_replace(conn, args):
    # The old row keeps its token_hash and is marked `replaced`, so the old link
    # is refused as replaced. A new invitation row carries the fresh link token
    # for the same job, contact, show, product, purpose and question set version,
    # and always keeps the old row's reminder count and last reminder time so a
    # replace never restarts the reminder schedule or the minimum send gap; the
    # resend's send-gap check runs before this replace (guest_invite), never on
    # the fresh row.
    # The guest's progress rows (job, speakers, samples, permissions) are never
    # touched by a replace; the saved answers file is copied to the new id.
    if not args.invitation_id:
        raise UsageError("invitation replace requires --invitation-id")
    old = _load_invitation(conn, args.invitation_id)
    link_days = int(voice_rules()["private_link_valid_days"])
    now = now_utc()
    ts = iso(now)
    expires = iso(now + timedelta(days=link_days))
    raw, token_hash = _new_link_token()
    invitation_id = new_invitation_id()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE podcast_invitations SET state = 'replaced', updated_at = ? "
            "WHERE invitation_id = ?",
            (ts, old["invitation_id"]),
        )
        conn.execute(
            "INSERT INTO podcast_invitations ("
            "invitation_id, job_id, contact_id, show_name, product, purpose, token_hash, "
            "token_expires_at, state, question_set_version, reminder_count, last_sent_at, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (invitation_id, old["job_id"], old["contact_id"], old["show_name"], old["product"],
             old["purpose"], token_hash, expires, "created", old["question_set_version"],
             old["reminder_count"], old["last_sent_at"], ts, ts),
        )
        _copy_guest_answers(old["invitation_id"], invitation_id,
                            resolve_db_path(getattr(args, "db_path", None)))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = dict(_load_invitation(conn, invitation_id))
    out["replaced_invitation_id"] = old["invitation_id"]
    out["raw_token_shown_once"] = raw
    out["notice"] = "store this now; it is never shown again and is not recoverable"
    _emit(args, out)


# --- permission: one permission per guest per show, limit in voice-rules ----

def _permission_counts(conn, permission_id) -> dict:
    perm = _load_permission(conn, permission_id)
    row = conn.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN state = 'used' THEN 1 ELSE 0 END), 0) AS used, "
        "COALESCE(SUM(CASE WHEN state = 'reserved' THEN 1 ELSE 0 END), 0) AS reserved "
        "FROM podcast_permission_uses WHERE permission_id = ?",
        (permission_id,),
    ).fetchone()
    used = int(row["used"])
    reserved = int(row["reserved"])
    max_episodes = int(perm["max_episodes"])
    return {
        "used": used,
        "reserved": reserved,
        "available": max(0, max_episodes - used - reserved),
        "max_episodes": max_episodes,
        "permission_state": perm["state"],
    }


def cmd_permission(conn, args):
    if args.permission_action == "grant":
        _permission_grant(conn, args)
    elif args.permission_action == "reserve":
        _permission_reserve(conn, args)
    elif args.permission_action == "use":
        _permission_use(conn, args)
    elif args.permission_action == "release":
        _permission_release(conn, args)
    elif args.permission_action == "revoke":
        _permission_revoke(conn, args)
    elif args.permission_action == "show":
        _permission_show(conn, args)
    else:
        raise UsageError(
            "permission action must be grant | reserve | use | release | revoke | show")


def _permission_grant(conn, args):
    for flag, value in (("--client-id", args.client_id), ("--show-name", args.show_name),
                        ("--contact-id", args.contact_id),
                        ("--wording-version", args.wording_version), ("--scope", args.scope)):
        if not value:
            raise UsageError(f"permission grant requires {flag}")
    max_episodes = int(voice_rules()["permission_max_episodes"])
    ts = iso(now_utc())
    permission_id = None
    created = False
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT * FROM podcast_voice_permissions "
            "WHERE client_id = ? AND show_name = ? AND contact_id = ?",
            (args.client_id, args.show_name, args.contact_id),
        ).fetchone()
        if existing is not None:
            permission_id = existing["permission_id"]
        else:
            permission_id = new_permission_id()
            conn.execute(
                "INSERT INTO podcast_voice_permissions ("
                "permission_id, client_id, show_name, contact_id, wording_version, "
                "granted_at, scope, max_episodes, state, revoked_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (permission_id, args.client_id, args.show_name, args.contact_id,
                 args.wording_version, ts, args.scope, max_episodes, "active", None),
            )
            created = True
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = dict(_load_permission(conn, permission_id))
    out["created"] = created
    _emit(args, out)


def _show_name_key(value) -> str:
    """Show identity for comparison: case and spacing alone never make a new show."""
    return " ".join(str(value or "").split()).casefold()


def _job_show_name(conn, job, guest_contact_id) -> str:
    """A job's show name, learned the way the rest of the engine learns it.

    The stored intake payload wins over the job row (podcast_step_driver,
    publish_destination). When both are empty, the show on this guest's own
    invitation is what guest_sample_store wrote the permission from."""
    try:
        row = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job["job_id"],)).fetchone()
        payload = json.loads(row[0]) if row and row[0] else None
    except (sqlite3.Error, TypeError, ValueError):
        payload = None
    candidates = [payload.get("show_name") if isinstance(payload, dict) else None,
                  job["show_name"]]
    guest = canonical_guest_id(guest_contact_id)
    if guest:
        for inv in conn.execute(
                "SELECT contact_id, show_name FROM podcast_invitations "
                "WHERE job_id = ? ORDER BY created_at DESC, invitation_id DESC",
                (job["job_id"],)).fetchall():
            if canonical_guest_id(inv["contact_id"]) == guest:
                candidates.append(inv["show_name"])
    for candidate in candidates:
        text = str(candidate or "").strip()
        if text:
            return text
    return ""


def _permission_scope_mismatch(conn, perm, job) -> str:
    """Reason a permission may not be used on the job, or "".

    A voice permission may be used only by the same client, the same show and
    the same guest: the job's contact, or a guest speaker row on that job (Duo
    and Roundtable jobs carry each invited guest as a speaker row)."""
    if str(perm["client_id"] or "").strip() != str(job["client_id"] or "").strip():
        return "was granted for a different client than job %s" % job["job_id"]
    job_show = _job_show_name(conn, job, perm["contact_id"])
    if not job_show:
        return ("cannot be matched to job %s: the job has no show name in its "
                "stored payload, job row or guest invitation" % job["job_id"])
    p_show = _show_name_key(perm["show_name"])
    if not p_show or p_show != _show_name_key(job_show):
        return "was granted for a different show than job %s" % job["job_id"]
    p_guest = canonical_guest_id(perm["contact_id"])
    guests = {canonical_guest_id(job["contact_id"])}
    for row in conn.execute(
            "SELECT contact_id FROM podcast_speakers WHERE job_id = ? AND role = 'guest'",
            (job["job_id"],)).fetchall():
        guests.add(canonical_guest_id(row["contact_id"]))
    guests.discard("")
    if not p_guest or p_guest not in guests:
        return "was granted for a different guest than job %s" % job["job_id"]
    return ""


def _permission_reserve(conn, args):
    if not args.permission_id or not args.job_id:
        raise UsageError("permission reserve requires --permission-id and --job-id")
    job = _load_job(conn, args.job_id)
    ts = iso(now_utc())
    conn.execute("BEGIN IMMEDIATE")
    try:
        perm = conn.execute(
            "SELECT * FROM podcast_voice_permissions WHERE permission_id = ?",
            (args.permission_id,)).fetchone()
        if perm is None:
            raise UsageError(f"no such permission_id: {args.permission_id}")
        if perm["state"] == "revoked":
            raise WriterRefused(
                "permission %s is revoked; reserve refused" % args.permission_id)
        mismatch = _permission_scope_mismatch(conn, perm, job)
        if mismatch:
            raise WriterRefused(
                "permission %s %s; reserve refused" % (args.permission_id, mismatch))
        use_row = conn.execute(
            "SELECT * FROM podcast_permission_uses WHERE permission_id = ? AND job_id = ?",
            (args.permission_id, args.job_id),
        ).fetchone()
        # One row per permission and job: a retry or re-render of the same job
        # reuses its existing row and never passes the limit twice.
        if use_row is None:
            if perm["state"] != "active":
                raise WriterRefused(
                    "permission %s is %s; reserve refused"
                    % (args.permission_id, perm["state"]))
            counts = conn.execute(
                "SELECT "
                "COALESCE(SUM(CASE WHEN state = 'used' THEN 1 ELSE 0 END), 0) AS used, "
                "COALESCE(SUM(CASE WHEN state = 'reserved' THEN 1 ELSE 0 END), 0) AS reserved "
                "FROM podcast_permission_uses WHERE permission_id = ?",
                (args.permission_id,),
            ).fetchone()
            used = int(counts["used"])
            reserved = int(counts["reserved"])
            max_episodes = int(perm["max_episodes"])
            if used + reserved >= max_episodes:
                raise WriterRefused(
                    "permission %s has no episodes left: %d used + %d reserved of %d"
                    % (args.permission_id, used, reserved, max_episodes))
            sample = conn.execute(
                "SELECT sample_id FROM podcast_voice_samples "
                "WHERE permission_id = ? AND state = 'stored' "
                "AND (expires_at IS NULL OR expires_at > ?) "
                "ORDER BY uploaded_at DESC, sample_id DESC LIMIT 1",
                (args.permission_id, ts),
            ).fetchone()
            if sample is None:
                raise WriterRefused(
                    "permission %s has no stored sample that has not expired; reserve refused"
                    % args.permission_id)
            use_id = new_use_id()
            conn.execute(
                "INSERT INTO podcast_permission_uses (use_id, permission_id, job_id, state, at) "
                "VALUES (?,?,?,?,?)",
                (use_id, args.permission_id, args.job_id, "reserved", ts),
            )
            use_row = conn.execute(
                "SELECT * FROM podcast_permission_uses WHERE use_id = ?", (use_id,)).fetchone()
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = dict(use_row)
    out.update(_permission_counts(conn, args.permission_id))
    _emit(args, out)


def _permission_use(conn, args):
    if not args.permission_id or not args.job_id:
        raise UsageError("permission use requires --permission-id and --job-id")
    ts = iso(now_utc())
    changed = False
    conn.execute("BEGIN IMMEDIATE")
    try:
        perm = conn.execute(
            "SELECT * FROM podcast_voice_permissions WHERE permission_id = ?",
            (args.permission_id,)).fetchone()
        if perm is None:
            raise UsageError(f"no such permission_id: {args.permission_id}")
        if perm["state"] == "revoked":
            raise WriterRefused("permission %s is revoked; use refused" % args.permission_id)
        use_row = conn.execute(
            "SELECT * FROM podcast_permission_uses WHERE permission_id = ? AND job_id = ?",
            (args.permission_id, args.job_id),
        ).fetchone()
        if use_row is None:
            raise UsageError(
                "no reserved row for permission %s and job %s; run permission reserve first"
                % (args.permission_id, args.job_id))
        if use_row["state"] == "reserved":
            conn.execute(
                "UPDATE podcast_permission_uses SET state = 'used', at = ? WHERE use_id = ?",
                (ts, use_row["use_id"]),
            )
            changed = True
        used_now = int(conn.execute(
            "SELECT COUNT(*) AS n FROM podcast_permission_uses "
            "WHERE permission_id = ? AND state = 'used'",
            (args.permission_id,),
        ).fetchone()["n"])
        if used_now >= int(perm["max_episodes"]) and perm["state"] == "active":
            conn.execute(
                "UPDATE podcast_voice_permissions SET state = 'used_up' WHERE permission_id = ?",
                (args.permission_id,),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    use_row = conn.execute(
        "SELECT * FROM podcast_permission_uses WHERE permission_id = ? AND job_id = ?",
        (args.permission_id, args.job_id),
    ).fetchone()
    out = dict(use_row)
    out["changed"] = changed
    out.update(_permission_counts(conn, args.permission_id))
    _emit(args, out)


def _permission_release(conn, args):
    if not args.permission_id or not args.job_id:
        raise UsageError("permission release requires --permission-id and --job-id")
    released = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        perm = conn.execute(
            "SELECT * FROM podcast_voice_permissions WHERE permission_id = ?",
            (args.permission_id,)).fetchone()
        if perm is None:
            raise UsageError(f"no such permission_id: {args.permission_id}")
        use_row = conn.execute(
            "SELECT * FROM podcast_permission_uses WHERE permission_id = ? AND job_id = ?",
            (args.permission_id, args.job_id),
        ).fetchone()
        if use_row is not None:
            if use_row["state"] != "reserved":
                raise WriterRefused(
                    "permission use for job %s is already used and cannot be released"
                    % args.job_id)
            conn.execute(
                "DELETE FROM podcast_permission_uses WHERE use_id = ?", (use_row["use_id"],))
            released = 1
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = {"permission_id": args.permission_id, "job_id": args.job_id, "released": released}
    out.update(_permission_counts(conn, args.permission_id))
    _emit(args, out)


def _permission_revoke(conn, args):
    if not args.permission_id:
        raise UsageError("permission revoke requires --permission-id")
    ts = iso(now_utc())
    changed = False
    conn.execute("BEGIN IMMEDIATE")
    try:
        perm = conn.execute(
            "SELECT * FROM podcast_voice_permissions WHERE permission_id = ?",
            (args.permission_id,)).fetchone()
        if perm is None:
            raise UsageError(f"no such permission_id: {args.permission_id}")
        if perm["state"] != "revoked":
            conn.execute(
                "UPDATE podcast_voice_permissions SET state = 'revoked', revoked_at = ? "
                "WHERE permission_id = ?",
                (ts, args.permission_id),
            )
            changed = True
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    out = dict(_load_permission(conn, args.permission_id))
    out["changed"] = changed
    _emit(args, out)


def _permission_show(conn, args):
    if not args.permission_id:
        raise UsageError("permission show requires --permission-id")
    counts = _permission_counts(conn, args.permission_id)
    line = "%d of %d used · %d reserved · %d available" % (
        counts["used"], counts["max_episodes"], counts["reserved"], counts["available"])
    sys.stdout.write(line + "\n")


# --- sample: guest voice recordings and their deletion dates ----------------

def cmd_sample(conn, args):
    if args.sample_action == "add":
        _sample_add(conn, args)
    elif args.sample_action == "set":
        _sample_set(conn, args)
    elif args.sample_action == "list":
        _sample_list(conn, args)
    elif args.sample_action == "due":
        _sample_due(conn, args)
    else:
        raise UsageError("sample action must be add | set | list | due")


def _sample_add(conn, args):
    if not args.permission_id:
        raise UsageError("sample add requires --permission-id")
    perm = _load_permission(conn, args.permission_id)
    now = now_utc()
    uploaded_at = now if not args.uploaded_at else parse_iso(args.uploaded_at)
    if uploaded_at is None:
        raise UsageError("sample add --uploaded-at is not a valid UTC timestamp")
    # A new sample expires after the never-published keep window unless an
    # episode is published first; the number comes from voice-rules.json.
    keep_days = int(voice_rules()["sample_keep_never_published_days"])
    expires_at = iso(uploaded_at + timedelta(days=keep_days))
    state = args.state or "pending_upload"
    contact_id = args.contact_id or perm["contact_id"]
    sample_id = new_sample_id()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO podcast_voice_samples ("
            "sample_id, permission_id, contact_id, store, file_ref, transcript, sha256, "
            "size_bytes, seconds, uploaded_at, first_published_at, expires_at, state, "
            "delete_due_at, deleted_at, delete_proof) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sample_id, args.permission_id, contact_id, _blank_to_none(args.store),
             _blank_to_none(args.file_ref), args.transcript, _blank_to_none(args.sha256),
             args.size_bytes, args.seconds, iso(uploaded_at), None, expires_at, state,
             None, None, None),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_sample(conn, sample_id)))


_SAMPLE_SET_FIELDS = (
    "store", "file_ref", "transcript", "sha256", "size_bytes", "seconds",
    "state", "delete_due_at", "deleted_at", "delete_proof",
)


def _sample_set(conn, args):
    if not args.sample_id:
        raise UsageError("sample set requires --sample-id")
    row = _load_sample(conn, args.sample_id)
    sets, vals = [], []
    for field in _SAMPLE_SET_FIELDS:
        value = getattr(args, field)
        if value is None:
            continue
        if field in ("store", "file_ref", "transcript", "sha256", "delete_due_at",
                     "deleted_at", "delete_proof"):
            value = _blank_to_none(value)
        sets.append(f"{field} = ?")
        vals.append(value)
    # Sample dates (F22 step 14): first publish sets first_published_at ONCE and
    # moves expires_at to the first-publish keep window from voice-rules.json;
    # afterwards that date is never moved later by a later episode or call.
    keep_days = int(voice_rules()["sample_keep_after_first_publish_days"])
    if args.first_published_at:
        fp = parse_iso(args.first_published_at)
        if fp is None:
            raise UsageError("--first-published-at is not a valid UTC timestamp")
        if not row["first_published_at"]:
            sets.append("first_published_at = ?")
            vals.append(iso(fp))
            sets.append("expires_at = ?")
            vals.append(iso(fp + timedelta(days=keep_days)))
    elif args.expires_at:
        exp = parse_iso(args.expires_at)
        if exp is None:
            raise UsageError("--expires-at is not a valid UTC timestamp")
        if row["expires_at"]:
            cur = parse_iso(row["expires_at"])
            if cur is not None and exp > cur:
                raise WriterRefused(
                    "sample %s expires_at never moves later (%s to %s)"
                    % (args.sample_id, row["expires_at"], iso(exp)))
        sets.append("expires_at = ?")
        vals.append(iso(exp))
    if not sets:
        if args.first_published_at and row["first_published_at"]:
            _emit(args, dict(row))
            return
        raise UsageError("sample set needs at least one field to change")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            f"UPDATE podcast_voice_samples SET {', '.join(sets)} WHERE sample_id = ?",
            vals + [args.sample_id],
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_sample(conn, args.sample_id)))


def _sample_list(conn, args):
    clauses, vals = [], []
    if args.permission_id:
        clauses.append("permission_id = ?")
        vals.append(args.permission_id)
    if args.contact_id:
        clauses.append("contact_id = ?")
        vals.append(args.contact_id)
    if args.state:
        clauses.append("state = ?")
        vals.append(args.state)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        "SELECT * FROM podcast_voice_samples" + where + " ORDER BY uploaded_at, sample_id",
        vals,
    ).fetchall()
    _emit(args, {"samples": [dict(r) for r in rows]})


def _sample_due(conn, args):
    ts = iso(now_utc())
    rows = conn.execute(
        "SELECT * FROM podcast_voice_samples WHERE state != 'deleted' AND ("
        "(expires_at IS NOT NULL AND expires_at <= ?) OR "
        "(delete_due_at IS NOT NULL AND delete_due_at <= ?)) "
        "ORDER BY COALESCE(delete_due_at, expires_at), sample_id",
        (ts, ts),
    ).fetchall()
    _emit(args, {"now": ts, "samples": [dict(r) for r in rows]})


# --- group: Roundtable group records ----------------------------------------

def cmd_group(conn, args):
    if args.group_action == "create":
        _group_create(conn, args)
    elif args.group_action == "set":
        _group_set(conn, args)
    elif args.group_action == "get":
        _group_get(conn, args)
    else:
        raise UsageError("group action must be create | set | get")


def _group_create(conn, args):
    if not args.job_id:
        raise UsageError("group create requires --job-id")
    _load_job(conn, args.job_id)
    rules = voice_rules()
    now = now_utc()
    ts = iso(now)
    deadline_at = None
    if args.deadline_at:
        deadline_at = parse_iso(args.deadline_at)
        if deadline_at is None:
            raise UsageError("--deadline-at is not a valid UTC timestamp")
    if deadline_at is None:
        deadline_at = now + timedelta(hours=int(rules["roundtable_deadline_hours"]))
    min_guests = (args.min_guests if args.min_guests is not None
                  else int(rules["roundtable_min_guests"]))
    max_guests = (args.max_guests if args.max_guests is not None
                  else int(rules["roundtable_max_guests"]))
    if min_guests < 1 or max_guests < min_guests:
        raise UsageError("group create needs 1 <= --min-guests <= --max-guests")
    group_id = new_group_id()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "INSERT INTO podcast_groups ("
            "group_id, job_id, topic, main_question, host_contact_id, deadline_at, "
            "min_guests, max_guests, state, cast_frozen_at, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (group_id, args.job_id, _blank_to_none(args.topic), args.main_question,
             _blank_to_none(args.host_contact_id), iso(deadline_at), min_guests,
             max_guests, "open", None, ts, ts),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_group(conn, group_id)))


_GROUP_SET_FIELDS = (
    "topic", "main_question", "host_contact_id", "deadline_at", "min_guests",
    "max_guests", "state", "cast_frozen_at",
)


def _group_set(conn, args):
    if not args.group_id:
        raise UsageError("group set requires --group-id")
    _load_group(conn, args.group_id)
    sets, vals = [], []
    for field in _GROUP_SET_FIELDS:
        value = getattr(args, field)
        if value is None:
            continue
        if field in ("topic", "main_question", "host_contact_id", "deadline_at", "cast_frozen_at"):
            value = _blank_to_none(value)
        if field in ("deadline_at", "cast_frozen_at") and value is not None:
            parsed = parse_iso(value)
            if parsed is None:
                raise UsageError(
                    "--%s is not a valid UTC timestamp" % field.replace("_", "-"))
            value = iso(parsed)
        sets.append(f"{field} = ?")
        vals.append(value)
    sets.append("updated_at = ?")
    vals.append(iso(now_utc()))
    vals.append(args.group_id)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            f"UPDATE podcast_groups SET {', '.join(sets)} WHERE group_id = ?", vals)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    _emit(args, dict(_load_group(conn, args.group_id)))


def _group_get(conn, args):
    if args.group_id:
        row = _load_group(conn, args.group_id)
    elif args.job_id:
        row = conn.execute(
            "SELECT * FROM podcast_groups WHERE job_id = ? "
            "ORDER BY created_at DESC, group_id DESC LIMIT 1",
            (args.job_id,),
        ).fetchone()
        if row is None:
            raise UsageError(f"no group for job_id: {args.job_id}")
    else:
        raise UsageError("group get requires --group-id or --job-id")
    _emit(args, dict(row))


# --- read helper (convenience; reads are allowed from anywhere) --------------

def cmd_get(conn, args):
    row = _load_job(conn, args.job_id)
    data = {k: row[k] for k in row.keys()}
    events = conn.execute(
        "SELECT event_id, at, from_status, to_status, note, cost_delta_usd "
        "FROM podcast_job_events WHERE job_id = ? ORDER BY at, event_id", (args.job_id,)
    ).fetchall()
    data["events"] = [dict(e) for e in events]
    data["client_label"] = CLIENT_LABEL.get(row["status"], row["status"])
    _emit(args, data, force_json=True)


def cmd_init(conn, args):
    # Schema is already ensured by connect(); this is an explicit no-op entry point
    # so provisioning scripts can create the DB deterministically.
    _emit(args, {"db_path": args.db_path or resolve_db_path(), "schema": "ready"})


# ---------------------------------------------------------------------------
# U039: media-key -> fresh-URL resolution
# ---------------------------------------------------------------------------
# Podbean media URLs are EPHEMERAL: the presigned/download URL returned at upload
# time expires. The durable reference is the media KEY (the file_key from
# uploadAuthorize, echoed back as the episode's media_key). This resolves a key
# to a FRESH URL on demand, so a stale/expired URL in the roster can always be
# re-fetched without re-uploading. The lookup is BOUNDED (RESOLVE_MEDIA_KEY_TIMEOUT)
# so a hung API can never stall the caller.

def resolve_media_key(media_key: str, access_token: str,
                      api_base: str | None = None,
                      timeout: int | None = None) -> str:
    """Resolve a Podbean media key to a fresh download/stream URL.

    Calls GET {api_base}/files?key=<media_key>&access_token=<token> and returns
    the URL from the response body (probing the documented field names in order).
    The request is bounded by `timeout` (default RESOLVE_MEDIA_KEY_TIMEOUT) so a
    hung API raises rather than blocking forever. Raises on any failure
    (network, non-2xx, missing URL) so the caller can decide the fallback; the
    access token is passed as a query param (the documented Podbean shape) and is
    never logged.
    """
    base = (api_base or os.environ.get("PODBEAN_API_BASE")
            or "https://api.podbean.com/v1").rstrip("/")
    qs = urllib.parse.urlencode({"key": media_key, "access_token": access_token})
    url = f"{base}/files?{qs}"
    req = urllib.request.Request(url, method="GET")
    with _open_keyed(req, timeout=timeout or RESOLVE_MEDIA_KEY_TIMEOUT) as resp:
        status = getattr(resp, "status", 200)
        if not (200 <= status < 300):
            raise RuntimeError(f"podbean files lookup returned HTTP {status}")
        data = json.loads(resp.read().decode("utf-8"))
    # Probe the documented response shapes for the URL field.
    for field in ("url", "download_url", "media_url", "file_url", "presigned_url"):
        val = data.get(field) if isinstance(data, dict) else None
        if isinstance(val, str) and val:
            return val
    nested = data.get("file") if isinstance(data, dict) else None
    if isinstance(nested, dict):
        for field in ("url", "download_url", "media_url"):
            val = nested.get(field)
            if isinstance(val, str) and val:
                return val
    raise RuntimeError("podbean files lookup returned no resolvable URL for the media key")


def cmd_resolve_media_key(conn, args):
    row = _load_job(conn, args.job_id)
    field = args.field
    key_col = {"mp3": "mp3_media_key", "cover": "cover_image_key"}.get(field)
    if not key_col:
        raise UsageError("--field must be 'mp3' or 'cover'")
    media_key = row[key_col] if key_col in row.keys() else None
    if not media_key:
        raise UsageError(
            f"job {args.job_id} has no {key_col} recorded; record it first via "
            f"`output --field {key_col} --value <key>`"
        )
    if not args.access_token:
        raise UsageError("--access-token is required to resolve a media key (value never logged)")
    try:
        fresh_url = resolve_media_key(media_key, args.access_token, api_base=args.api_base)
    except Exception as exc:  # noqa: BLE001 - surface a sanitized, non-zero failure
        raise UsageError(f"could not resolve {field} media key to a fresh URL: {redact(str(exc))}")
    _emit(args, {"job_id": args.job_id, "field": field, "media_key": media_key,
                 "fresh_url": fresh_url})


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

# --------------------------------------------------------------------------- #
# Kanban mirror (onb-20 producer binding). podcast_state.py is the SOLE state
# writer, so it is the ONLY place the board mirror can be enforced: every
# create/advance/hold/resume/fail path --  whether driven by the intake bridge,
# the deterministic step driver, or a manual operator command --  lands the same
# card lifecycle with zero caller wiring. The board is a CONVENIENCE, never a
# gate: every call here is a fire-and-forget subprocess AFTER the COMMIT,
# bounded by cc_board.py's own 5s timeout, and any failure is logged to stderr
# with the run unaffected. CC_BASE_URL unset => cc_board.py itself no-ops.
# Card lifecycle: create -> run-begin; forward advance -> patch-phase (to
# 'complete' -> close --status done with the Podbean permalink when recorded);
# hold / fail / aged-out -> close --status blocked; resume -> patch-phase back
# to the resume stage.
# --------------------------------------------------------------------------- #

CC_BOARD_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cc_board.py")

# Episode title does not exist at create time (podcast_jobs.episode_title is
# nullable and produced later via `output`); the card lands with a placeholder
# that names the show and the format, and patch-title replaces it when the real
# title is first saved.
CC_BOARD_PLACEHOLDER_TITLE = "{show_name}, {format}, title coming"

# Format word shown in the placeholder. Interview and Personal come from the
# mode; Duo and Roundtable come from the product column when a job row has one.
CC_BOARD_FORMAT_BY_MODE = {
    "interview_style_podcast": "Interview",
    "personal_podcast_style": "Personal",
}
CC_BOARD_FORMAT_BY_PRODUCT = {"duo": "Duo", "roundtable": "Roundtable"}


def _board_placeholder_title(row) -> str:
    keys = row.keys() if hasattr(row, "keys") else ()
    product = (row["product"] if "product" in keys else "") or ""
    fmt = CC_BOARD_FORMAT_BY_PRODUCT.get(str(product).strip().lower())
    if fmt is None:
        fmt = CC_BOARD_FORMAT_BY_MODE.get(row["mode"], "Podcast")
    show_name = (row["show_name"] or "").strip() or "Podcast"
    return CC_BOARD_PLACEHOLDER_TITLE.format(show_name=show_name, format=fmt)

# Board mirror for statuses that leave the nine-phase forward path. Every
# failure reason is enumerated (the CC blocked-column gate rejects anything
# else); the operator/agent reads the ask and acts in its own turn.
BOARD_BLOCKED_REASONS = {
    "hold": ("approval", "Podcast episode run held on credit-out - restore credits or resume the job"),
    "fail": ("approval", "Podcast episode run failed - operator review needed"),
    "aged_out": ("approval", "Podcast episode run aged out of the credit-out queue"),
}


def _board_call(cmd: list[str], ctx: str) -> None:
    """Mirror a state transition onto the CC kanban board. FAIL-SOFT: never
    raises, never returns a value the state machine depends on. Absent
    CC_BASE_URL makes cc_board.py no-op on its own, but we skip the subprocess
    entirely to keep every transition zero-cost on unconfigured boxes."""
    if not os.environ.get("CC_BASE_URL"):
        return
    try:
        proc = subprocess.run(
            [sys.executable, CC_BOARD_SCRIPT] + cmd,
            capture_output=True,
            text=True,
            timeout=10.0,
        )
        if proc.stdout.strip():
            sys.stderr.write(f"[cc_board] {proc.stdout.strip()}\n")
        if proc.returncode != 0 or proc.stderr.strip():
            sys.stderr.write(
                f"[cc_board] {ctx} rc={proc.returncode}: "
                f"{(proc.stderr or proc.stdout).strip()[:400]}\n"
            )
    except Exception as exc:  # noqa: BLE001 - the board can never break the run
        sys.stderr.write(f"[cc_board] {ctx} call failed: {exc}\n")


def _board_patch_phase(job_id: str, phase: str, lane_status: str,
                       permalink: str | None = None) -> None:
    status = lane_status
    deliverable_url = None
    if status == "review":
        # The CC review gate needs a registered reachable deliverable, so send
        # the job's real script or package link as deliverable_url; a job with
        # no link yet keeps its card in progress (never a refused review move).
        link = (permalink or "").strip()
        if not link.lower().startswith(("http://", "https://")):
            link = ""
        if not link:
            try:
                db_path = resolve_db_path()
                if os.path.exists(db_path):
                    conn = sqlite3.connect(
                        "file:%s?mode=ro" % urllib.request.pathname2url(db_path),
                        uri=True, timeout=30.0,
                    )
                    try:
                        row = conn.execute(
                            "SELECT speech_script_url, episode_package_url FROM podcast_jobs WHERE job_id = ?",
                            (job_id,),
                        ).fetchone()
                    finally:
                        conn.close()
                else:
                    row = None
            except (sqlite3.Error, OSError):
                row = None
            for value in (row if row is not None else ()):
                link = (value or "").strip()
                if link.lower().startswith(("http://", "https://")):
                    break
                link = ""
        if link:
            deliverable_url = link
        else:
            status = "in_progress"
    cmd = ["patch-phase", "--job-id", job_id, "--phase", phase, "--status", status]
    if deliverable_url:
        cmd += ["--deliverable-url", deliverable_url]
    elif permalink:
        cmd += ["--permalink", permalink]
    _board_call(cmd, f"patch-phase {job_id} {phase}/{status}")


def _board_mirror_create(row) -> None:
    job_id = row["job_id"]
    _board_call(
        [
            "run-begin",
            "--job-id", job_id,
            "--client-label", row["client_id"] or "",
            "--episode-title", _board_placeholder_title(row),
            "--show-name", row["show_name"] or "",
            "--department", "podcast",
        ],
        f"run-begin {job_id}",
    )


def _board_mirror_title(job_id: str, episode_title: str, client_id: str,
                        show_name: str) -> None:
    _board_call(
        [
            "patch-title",
            "--job-id", job_id,
            "--episode-title", episode_title,
            "--client-label", client_id or "",
            "--show-name", show_name or "",
        ],
        f"patch-title {job_id}",
    )


def _board_mirror_publish_hold(row, reason: str) -> None:
    """Mirror a publish reason hold as a blocked card awaiting an operator."""
    _board_call(
        ["close", "--job-id", row["job_id"], "--status", "blocked",
         "--reason", "approval", "--blocked-on-human", "operator",
         "--note", "Podcast episode run held before publishing (%s) - operator reconciliation needed" % reason],
        f"close blocked publish hold {row['job_id']}",
    )


def _board_mirror_advance(row, to_status: str) -> None:
    job_id = row["job_id"]
    if to_status == "complete":
        _board_call(
            ["close", "--job-id", job_id, "--status", "done",
             "--permalink", row["podbean_permalink"] or ""] if row["podbean_permalink"]
            else ["close", "--job-id", job_id, "--status", "done"],
            f"close done {job_id}",
        )
        return
    if to_status == "failed":
        reason, ask = BOARD_BLOCKED_REASONS["fail"]
        _board_call(
            ["close", "--job-id", job_id, "--status", "blocked",
             "--reason", reason, "--blocked-on-human", "operator", "--note", ask],
            f"close blocked {job_id}",
        )
        return
    if to_status == "queued_credit_out":
        reason, ask = BOARD_BLOCKED_REASONS["hold"]
        _board_call(
            ["close", "--job-id", job_id, "--status", "blocked",
             "--reason", reason, "--blocked-on-human", "owner", "--note", ask],
            f"close blocked {job_id}",
        )
        return
    _board_patch_phase(job_id, to_status,
                       "review" if to_status == "in_qc" else "in_progress")


def _emit(args, obj, force_json=False):
    if getattr(args, "json", False) or force_json:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    else:
        # Compact human line; never includes stored secrets.
        parts = []
        for k, v in obj.items():
            parts.append(f"{k}={v}")
        sys.stdout.write("  ".join(parts) + "\n")


# ---------------------------------------------------------------------------
# Episode roster --  atomic write + timestamped backups (U046)
# ---------------------------------------------------------------------------

class RosterWriteError(Exception):
    """Raised when the roster cannot be written atomically (e.g. disk full).
    The original roster is never corrupted: the write goes to a temp file that
    is fsynced and renamed over the target only on success."""


def _rotate_roster_backups(roster_path: str, keep: int = 5) -> None:
    """Keep the last `keep` timestamped backups of the roster, newest first.

    Backups are named `<roster>.bak.<epoch>.json`. After adding a new backup,
    any beyond `keep` are removed (oldest first). Never raises --  a backup
    rotation failure must not block the write."""
    bak_dir = os.path.dirname(roster_path) or "."
    base = os.path.basename(roster_path)
    try:
        backups = sorted(
            (f for f in os.listdir(bak_dir)
             if f.startswith(base + ".bak.") and f.endswith(".json")),
            reverse=True,  # newest (highest epoch) first
        )
        for old in backups[keep:]:
            try:
                os.remove(os.path.join(bak_dir, old))
            except OSError:
                pass  # best-effort cleanup
    except OSError:
        pass  # listdir failed --  skip rotation entirely


def write_roster(roster_path: str, entries: list, *, keep_backups: int = 5) -> None:
    """Write the episode roster atomically with a timestamped backup.

    F46: the roster was previously written in-place, so a write interrupted
    mid-stream (crash, disk full) corrupted it with no recovery path. This:
      1. backs up the EXISTING roster (if any) to `<roster>.bak.<epoch>.json`,
         keeping the last `keep_backups` (default 5) for manual recovery;
      2. writes the new content to a temp file in the SAME directory;
      3. fsyncs the temp file (bytes durable before the rename);
      4. atomically renames it over the target (POSIX rename is atomic).

    An interrupted write can never corrupt the roster: either the rename
    happened (new content, old backed up) or it did not (old content intact).
    Raises RosterWriteError on failure; the original is never left torn.
    """
    # 1. Back up the existing roster before overwriting.
    if os.path.exists(roster_path):
        epoch = int(time.time())
        backup = f"{roster_path}.bak.{epoch}.json"
        try:
            with open(roster_path, "rb") as src, open(backup, "wb") as dst:
                dst.write(src.read())
                dst.flush()
                os.fsync(dst.fileno())
            _rotate_roster_backups(roster_path, keep=keep_backups)
        except OSError:
            pass  # backup is best-effort; the atomic write below is the guarantee

    # 2-4. Atomic write: temp file → fsync → rename.
    tmp = f"{roster_path}.tmp.{secrets.token_hex(6)}"
    try:
        payload = json.dumps({"entries": entries}, indent=2)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
            os.fsync(fd)  # AC: bytes durable before the rename
        finally:
            os.close(fd)
        os.replace(tmp, roster_path)  # atomic on POSIX
    except OSError as exc:
        # Clean up the temp file on failure; the original is untouched.
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RosterWriteError(f"could not write roster {roster_path}: {exc}") from exc


def read_roster(roster_path: str) -> list:
    """Read the episode roster. Returns the entries list.

    Raises FileNotFoundError if the roster does not exist, or
    json.JSONDecodeError / RosterWriteError if it is corrupt. Callers decide
    how to handle those (the backup copies written by write_roster are the
    manual-recovery path)."""
    with open(roster_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "entries" not in data:
        raise RosterWriteError(f"roster {roster_path} is not a valid roster object")
    entries = data["entries"]
    if not isinstance(entries, list):
        raise RosterWriteError(f"roster {roster_path} 'entries' is not a list")
    return entries


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="podcast_state.py",
        description="Sole writer of the Podcast Production Engine state database.",
    )
    p.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    p.add_argument("--json", action="store_true", help="machine-readable JSON output")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("create", help="create a job from an intake payload (idempotent)")
    c.add_argument("--client-id", required=True)
    c.add_argument("--location-id", required=True)
    c.add_argument("--contact-id", required=True)
    c.add_argument("--mode", required=True, choices=["personal_podcast_style", "interview_style_podcast"])
    c.add_argument("--style", required=True,
                   choices=["counter_intuitive", "vulnerable", "provocative", "passionate"])
    c.add_argument("--payload-file", required=True)
    c.add_argument("--show-name", dest="show_name", default=None)
    c.add_argument("--host-name", dest="host_name", default=None)
    c.add_argument("--first-name", dest="first_name", default=None)
    c.add_argument("--last-name", dest="last_name", default=None)
    c.add_argument("--email", default=None)
    c.add_argument("--phone", default=None)
    c.add_argument("--job-key", dest="job_key", default=None,
                   help="intake ledger job_key to bridge (keeps ledger in lockstep)")
    c.add_argument("--ledger-dir", dest="ledger_dir", default=None)
    c.add_argument("--invitation-id", dest="invitation_id", default=None,
                   help="invitation that authorizes a new episode for a returning guest")
    c.add_argument("--product", choices=list(PRODUCTS), default="basic",
                   help="podcast product: basic, duo or roundtable")
    c.set_defaults(func=cmd_create)

    a = sub.add_parser("advance", help="advance a job to the next legal status")
    a.add_argument("--job-id", required=True)
    a.add_argument("--to", required=True, choices=sorted(STATUS_SET))
    a.add_argument("--note", default=None)
    a.add_argument("--cost-delta", dest="cost_delta", type=float, default=0.0)
    a.add_argument("--force-waiver", dest="force_waiver", nargs="?",
                   const="(no reason provided)", default=None, metavar="REASON",
                   help="advance even if the stage's required outputs are unset, "
                        "optionally with an operator REASON string "
                        "(`--force-waiver \"<reason>\"`); the waiver and its reason "
                        "are recorded to the job event log (audited)")
    a.add_argument("--rescue-proof", dest="rescue_proof", action="store_true",
                   help="this advance is a rescue/activation PROOF on a real job "
                        "(SOP-PODCAST-07 Section 3), not a production step; stamps a "
                        "durable marker so the job can never reach a publish step "
                        "without an explicit human release")
    a.set_defaults(func=cmd_advance)

    o = sub.add_parser("output", help="set an output column")
    o.add_argument("--job-id", required=True)
    o.add_argument("--field", required=True, choices=sorted(OUTPUT_COLUMNS))
    o.add_argument("--value", required=True)
    o.set_defaults(func=cmd_output)

    rc = sub.add_parser("receipt", help="claim or complete one idempotent runbook action")
    rc.add_argument("receipt_action", choices=["begin", "complete"])
    rc.add_argument("--job-id", required=True)
    rc.add_argument("--step", required=True,
                    help="runbook step label, for example 12.5")
    rc.add_argument("--action", required=True,
                    help="opaque action label, for example show-notes")
    rc.add_argument("--idempotency-key", required=True,
                    help="stable key reused after interruption")
    rc.add_argument("--result-file", default=None,
                    help="local evidence file; complete stores only its SHA-256")
    rc.add_argument("--provider-ref", default=None,
                    help="optional opaque provider-side reference, never a URL or content")
    rc.set_defaults(func=cmd_receipt)

    ar = sub.add_parser("artifact", help="record immutable local worker evidence")
    ar.add_argument("--job-id", required=True)
    ar.add_argument("--step", required=True)
    ar.add_argument("--kind", required=True,
                    help="opaque artifact kind, for example research-package")
    ar.add_argument("--file", required=True,
                    help="UTF-8 JSON evidence file; canonical JSON and SHA-256 are stored")
    ar.set_defaults(func=cmd_artifact)

    h = sub.add_parser("hold", help="hold a job on the credit-out queue or for a publish reason")
    h.add_argument("--job-id", required=True)
    hold_mode = h.add_mutually_exclusive_group(required=True)
    hold_mode.add_argument("--service", choices=sorted(QUEUE_SERVICES))
    hold_mode.add_argument("--reason", choices=list(PUBLISH_HOLD_REASONS))
    h.add_argument("--partial-state-file", dest="partial_state_file", default=None)
    h.set_defaults(func=cmd_hold)

    r = sub.add_parser("resume", help="resume a held job to its resume_stage")
    r.add_argument("--job-id", required=True)
    r.set_defaults(func=cmd_resume)

    f = sub.add_parser("fail", help="mark a job failed (terminal)")
    f.add_argument("--job-id", required=True)
    f.add_argument("--step", required=True)
    f.add_argument("--error", required=True)
    f.set_defaults(func=cmd_fail)

    s = sub.add_parser("sweep-aged-out", help="drop holds past the 60-day maximum")
    s.set_defaults(func=cmd_sweep_aged_out)

    sc = sub.add_parser("scrub-pii", help="null PII columns on terminal rows (90-day tombstone)")
    sc.add_argument("--due", action="store_true",
                    help="scrub every job due by the 90-day tombstone rule (safe to repeat)")
    sc.add_argument("--job-id", default=None)
    sc.add_argument("--client-id", default=None)
    sc.add_argument("--force", action="store_true", help="scrub now, ignore the tombstone window")
    sc.set_defaults(func=cmd_scrub_pii)

    d = sub.add_parser("deactivate-client", help="churn: writer fails closed for this client")
    d.add_argument("--client-id", required=True)
    d.add_argument("--note", default=None)
    d.set_defaults(func=cmd_deactivate_client)

    t = sub.add_parser("token", help="dashboard access tokens (hash-only storage)")
    t.add_argument("token_action", choices=["mint", "revoke", "list"])
    t.add_argument("--client-id", default=None)
    t.add_argument("--token-id", dest="token_id", default=None)
    t.add_argument("--label", default=None)
    t.add_argument("--reason", default=None)
    t.add_argument("--all", action="store_true", help="revoke all tokens for --client-id")
    t.set_defaults(func=cmd_token)

    spk = sub.add_parser("speaker", help="cast speakers for a job (host and guests)")
    spk.add_argument("speaker_action", choices=["add", "set", "list"])
    spk.add_argument("--speaker-id", dest="speaker_id", default=None)
    spk.add_argument("--job-id", dest="job_id", default=None)
    spk.add_argument("--contact-id", dest="contact_id", default=None)
    spk.add_argument("--speaker-index", dest="speaker_index", type=int, default=None)
    spk.add_argument("--role", choices=list(SPEAKER_ROLES), default=None)
    spk.add_argument("--display-name", dest="display_name", default=None)
    spk.add_argument("--pronunciation-hint", dest="pronunciation_hint", default=None)
    spk.add_argument("--sample-id", dest="sample_id", default=None)
    spk.add_argument("--answers-state", dest="answers_state",
                     choices=list(SPEAKER_ANSWERS_STATES), default=None)
    spk.add_argument("--sample-state", dest="sample_state",
                     choices=list(SPEAKER_SAMPLE_STATES), default=None)
    spk.add_argument("--included", type=int, choices=[0, 1], default=None)
    spk.set_defaults(func=cmd_speaker)

    gt = sub.add_parser("gate", help="set or clear the job's waiting gate")
    gt.add_argument("gate_action", choices=["set", "clear"])
    gt.add_argument("--job-id", dest="job_id", default=None)
    gt.add_argument("--gate", choices=list(GATES), default=None)
    gt.set_defaults(func=cmd_gate)

    inv = sub.add_parser("invitation", help="guest invitations and private link tokens")
    inv.add_argument("invitation_action", choices=["create", "set", "get", "replace"])
    inv.add_argument("--invitation-id", dest="invitation_id", default=None)
    inv.add_argument("--job-id", dest="job_id", default=None)
    inv.add_argument("--contact-id", dest="contact_id", default=None)
    inv.add_argument("--show-name", dest="show_name", default=None)
    inv.add_argument("--product", choices=list(PRODUCTS), default=None)
    inv.add_argument("--purpose", choices=list(INVITATION_PURPOSES), default=None)
    inv.add_argument("--state", choices=list(INVITATION_STATES), default=None)
    inv.add_argument("--question-set-version", dest="question_set_version", default=None)
    inv.add_argument("--reminder-count", dest="reminder_count", type=int, default=None)
    inv.add_argument("--last-sent-at", dest="last_sent_at", default=None)
    inv.add_argument("--token-expires-at", dest="token_expires_at", default=None)
    inv.set_defaults(func=cmd_invitation)

    pm = sub.add_parser("permission", help="guest voice permissions and episode use records")
    pm.add_argument("permission_action",
                    choices=["grant", "reserve", "use", "release", "revoke", "show"])
    pm.add_argument("--permission-id", dest="permission_id", default=None)
    pm.add_argument("--job-id", dest="job_id", default=None)
    pm.add_argument("--client-id", dest="client_id", default=None)
    pm.add_argument("--show-name", dest="show_name", default=None)
    pm.add_argument("--contact-id", dest="contact_id", default=None)
    pm.add_argument("--wording-version", dest="wording_version", default=None)
    pm.add_argument("--scope", default=None)
    pm.set_defaults(func=cmd_permission)

    smp = sub.add_parser("sample", help="guest voice samples and their deletion dates")
    smp.add_argument("sample_action", choices=["add", "set", "list", "due"])
    smp.add_argument("--sample-id", dest="sample_id", default=None)
    smp.add_argument("--permission-id", dest="permission_id", default=None)
    smp.add_argument("--contact-id", dest="contact_id", default=None)
    smp.add_argument("--store", default=None)
    smp.add_argument("--file-ref", dest="file_ref", default=None)
    smp.add_argument("--transcript", default=None)
    smp.add_argument("--sha256", default=None)
    smp.add_argument("--size-bytes", dest="size_bytes", type=int, default=None)
    smp.add_argument("--seconds", type=float, default=None)
    smp.add_argument("--uploaded-at", dest="uploaded_at", default=None)
    smp.add_argument("--first-published-at", dest="first_published_at", default=None)
    smp.add_argument("--expires-at", dest="expires_at", default=None)
    smp.add_argument("--state", choices=list(VOICE_SAMPLE_STATES), default=None)
    smp.add_argument("--delete-due-at", dest="delete_due_at", default=None)
    smp.add_argument("--deleted-at", dest="deleted_at", default=None)
    smp.add_argument("--delete-proof", dest="delete_proof", default=None)
    smp.set_defaults(func=cmd_sample)

    grp = sub.add_parser("group", help="roundtable group records")
    grp.add_argument("group_action", choices=["create", "set", "get"])
    grp.add_argument("--group-id", dest="group_id", default=None)
    grp.add_argument("--job-id", dest="job_id", default=None)
    grp.add_argument("--topic", default=None)
    grp.add_argument("--main-question", dest="main_question", default=None)
    grp.add_argument("--host-contact-id", dest="host_contact_id", default=None)
    grp.add_argument("--deadline-at", dest="deadline_at", default=None)
    grp.add_argument("--min-guests", dest="min_guests", type=int, default=None)
    grp.add_argument("--max-guests", dest="max_guests", type=int, default=None)
    grp.add_argument("--state", choices=list(GROUP_STATES), default=None)
    grp.add_argument("--cast-frozen-at", dest="cast_frozen_at", default=None)
    grp.set_defaults(func=cmd_group)

    g = sub.add_parser("get", help="read a job and its events (read-only)")
    g.add_argument("--job-id", required=True)
    g.set_defaults(func=cmd_get)

    i = sub.add_parser("init", help="ensure the schema exists")
    i.set_defaults(func=cmd_init)

    r = sub.add_parser("resolve-media-key", help="resolve a media key to a fresh URL (U039)")
    r.add_argument("--job-id", required=True)
    r.add_argument("--field", required=True, choices=["mp3", "cover"],
                   help="which media key to resolve: mp3 (audio) or cover (image)")
    r.add_argument("--access-token", required=True,
                   help="Podbean access token (value never logged)")
    r.add_argument("--api-base", default=None,
                   help="override PODBEAN_API_BASE (default: env or https://api.podbean.com/v1)")
    r.set_defaults(func=cmd_resolve_media_key)

    return p


EXIT_OK = 0
EXIT_USAGE = 2
EXIT_TRANSITION = 3
EXIT_REFUSED = 4
EXIT_ERROR = 1


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = resolve_db_path(args.db_path)
    conn = connect(db_path)
    try:
        args.func(conn, args)
    except WriterRefused as exc:
        sys.stderr.write(f"refused: {exc}\n")
        return EXIT_REFUSED
    except TransitionError as exc:
        sys.stderr.write(f"illegal transition: {exc}\n")
        return EXIT_TRANSITION
    except UsageError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return EXIT_USAGE
    except Exception as exc:  # noqa: BLE001 - surface a sanitized message, non-zero exit
        sys.stderr.write(f"error: {redact(str(exc))}\n")
        return EXIT_ERROR
    finally:
        conn.close()
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
