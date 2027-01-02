#!/usr/bin/env python3
"""multi_voice_tts.py, Podcast Production Engine (Skill 58) Step 11 multi-voice render.

Input: the dialogue JSON file. Format: JSON with cast (index, name, role) and
turns (speaker, text), one speaker per turn. Speaker 0 is always the host and
uses the show's saved Fish Audio voice as reference_id. Every guest turn uses
that guest's own clip and its exact transcript in references, fetched fresh on
every request. No guest voice model is ever created or stored.

Usage:
  python3 multi_voice_tts.py <dialogue_json> <host_reference_id> <job_id>
      [output_mp3] [client_name] [episode_title]
      [--state-dir DIR] [--db-path PATH] [--model NAME]

Speaker 0 is the host and uses host_reference_id, the show's saved Fish Audio
voice ID. The output path is optional; with no path it follows the single-voice
naming (client first, then title).

Environment:
  FISH_AUDIO_API_KEY        required; also accepted as FISH_AUDIO_KEY or
                            FISH_API_KEY, resolved from env or the client
                            secret stores
  FISH_AUDIO_VOICE_ID       the approved host voice setting; also accepted as
                            FISH_AUDIO_REFERENCE_ID, FISHAUDIO_VOICE_ID,
                            FISH_REFERENCE_ID, FISH_AUDIO_REFERENCE,
                            FISH_AUDIO_REF, FISH_AUDIO_REF_ID or
                            PODCAST_FISH_REFERENCE_ID. host_reference_id must
                            equal it; a different or missing voice is refused.
  FISH_MAX_CONCURRENT       at most this many Fish Audio requests at once (default
                            comes from config/voice-rules.json plan value, 5)
  FISH_TTS_ATTEMPTS_MAX     tries per turn (default 2, at most 2)
  FISH_MP3_BITRATE          output bitrate in kbps (default 192)
  PODCAST_LUFS_TARGET       loudness target inside -16..-14 (default -15)
  PODCAST_MIN_DURATION      minimum seconds for the master (default 30)
  PODCAST_ENGINE_STATE_DIR  job folder root when --state-dir is not given
  PODCAST_DB_PATH           job database when --db-path is not given

Job folder files written: cast.json (once), audio-estimate.json,
audio-progress.json. On a guest sample problem the finished turns are kept in
<turns> under the job folder and a case is opened with journey.py case open.

Exit codes:
  0 success, master verified and permission use recorded
  1 a turn failed after its tries, or joining, mastering or verification failed
  2 bad arguments, model lock refusal, or cast lock mismatch
  3 a guest permission was refused
  4 a guest sample is missing, expired or unusable: case opened, finished turns kept
  5 cancelled: guest reservations released
  6 Fish Audio credit exhausted (HTTP 402): stopped at once, no retry,
    reservations released, spend recorded
  7 the cost ledger precheck blocked the render before any request
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK = 0
EXIT_RENDER = 1
EXIT_USAGE = 2
EXIT_PERMISSION = 3
EXIT_GUEST_SAMPLE = 4
EXIT_CANCELLED = 5
EXIT_CREDIT = 6
EXIT_BUDGET = 7

FISH_API_ENDPOINT = "https://api.fish.audio/v1/tts"
DEFAULT_MODEL = "drama-3"
MIN_VOICES = 2
MAX_VOICES = 9
SAMPLE_RATE = 44100
TURN_GAP_SECONDS = 0.5
LUFS_BAND_LOW = -16.0
LUFS_BAND_HIGH = -14.0
LUFS_VERIFY_LOW = -16.5
LUFS_VERIFY_HIGH = -13.5
CASE_KIND_GUEST_SAMPLE = "guest_sample_unusable"
VOICE_HANDOFF = 6

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
LOG = "[multi_voice_tts]"


def log(message):
    print("%s %s" % (LOG, message))


def warn(message):
    print("%s WARN %s" % (LOG, message), file=sys.stderr)


def err(message):
    print("%s ERR %s" % (LOG, message), file=sys.stderr)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value):
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def env_int(name, default, minimum=1):
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


class UsageError(Exception):
    pass


class CastLockError(Exception):
    pass


class PermissionRefused(Exception):
    pass


class GuestSampleUnusable(Exception):
    pass


class RenderError(Exception):
    pass


def _sibling(name):
    return SCRIPTS_DIR / name


def _repo_root():
    return SCRIPTS_DIR.parents[1]


# ---------------------------------------------------------------------------
# Model lock and price (no second copy of either value)
# ---------------------------------------------------------------------------

def allowed_models():
    fallback = ["drama-3", "s2.1-pro"]
    policy = _repo_root() / "30-fish-audio-api-reference" / "production-policy.json"
    if policy.is_file():
        try:
            data = json.loads(policy.read_text(encoding="utf-8"))
            models = data.get("allowed_models")
            if isinstance(models, list) and models and all(isinstance(m, str) and m for m in models):
                return models
        except (OSError, ValueError):
            pass
    return fallback


def check_model(model):
    """Model lock: a misspelled model header quietly picks another model."""
    lowered = model.lower()
    if lowered.endswith("free"):
        raise UsageError(
            "REFUSED: model '%s' is a free tier. The free tier carries no service "
            "level agreement and may train on inputs, so it is forbidden for client "
            "content. Nothing was sent to Fish Audio and nothing was billed." % model
        )
    allowed = allowed_models()
    if model not in allowed:
        raise UsageError(
            "REFUSED: model '%s' is not on the approved list (%s). Check the spelling; "
            "a misspelled model header quietly picks another model. Nothing was sent "
            "to Fish Audio and nothing was billed." % (model, " ".join(allowed))
        )


def voice_rules():
    """The voice numbers from config/voice-rules.json (single source, F22)."""
    path = SKILL_ROOT / "config" / "voice-rules.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rules = (data.get("podcast_engine") or {}).get("voice_rules") or {}
        return rules if isinstance(rules, dict) else {}
    except (OSError, ValueError):
        return {}


def default_max_concurrent():
    plans = voice_rules().get("voice_requests_at_once_by_plan")
    if isinstance(plans, dict):
        value = plans.get("pay_as_you_go")
        if isinstance(value, int) and value >= 1:
            return value
    return 5


def price_per_byte(model):
    rules = voice_rules()
    if model == DEFAULT_MODEL:
        value = rules.get("voice_price_usd_per_million_utf8_bytes")
        if isinstance(value, (int, float)) and value > 0:
            per_million = float(value)
            return per_million / 1000000.0, per_million, "config/voice-rules.json voice_price_usd_per_million_utf8_bytes"
    path = SKILL_ROOT / "config" / "cost-model.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        row = data["podcast_engine"]["cost_model"]["tts_fish_audio"]["fish-audio/" + model]
        per_byte = float(row["per_utf8_byte"])
        per_million = float(row.get("per_1m_utf8_bytes", per_byte * 1000000.0))
    except (OSError, ValueError, KeyError, TypeError):
        raise UsageError("no Fish Audio price row for model '%s' in config/cost-model.json" % model)
    if per_byte <= 0:
        raise UsageError("Fish Audio price row for model '%s' is invalid" % model)
    return per_byte, per_million, "config/cost-model.json tts_fish_audio fish-audio/%s" % model


# ---------------------------------------------------------------------------
# Fish Audio key resolution (the value is never printed)
# ---------------------------------------------------------------------------

SECRET_ENV_FILES = (
    "~/.openclaw/secrets/.env",
    "/data/.openclaw/secrets/.env",
    "~/clawd/secrets/.env",
    "~/.openclaw/.env",
)
OPENCLAW_CONFIG_FILES = (
    "~/.openclaw/openclaw.json",
    "/data/.openclaw/openclaw.json",
)

# Env setting names the credential gate already accepts (ghl_credential_gate.py)
# for the Fish Audio key and for the show's approved host voice setting.
FISH_KEY_KEYS = ("FISH_AUDIO_API_KEY", "FISH_AUDIO_KEY", "FISH_API_KEY")
HOST_VOICE_KEYS = (
    "FISH_AUDIO_REFERENCE_ID",
    "FISH_AUDIO_VOICE_ID",
    "FISHAUDIO_VOICE_ID",
    "FISH_REFERENCE_ID",
    "FISH_AUDIO_REFERENCE",
    "FISH_AUDIO_REF",
    "FISH_AUDIO_REF_ID",
    "PODCAST_FISH_REFERENCE_ID",
)


def _env_value_from_files(key_names):
    names = set(key_names)
    for raw in SECRET_ENV_FILES:
        path = os.path.expanduser(raw)
        if not os.path.isfile(path):
            continue
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            match = re.match(r"^\s*(?:export\s+)?([A-Z_][A-Z_0-9]*)\s*=\s*(.*?)\s*$", line)
            if not match or match.group(1) not in names:
                continue
            value = match.group(2)
            if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            if value.strip():
                return value.strip()
    return ""


def _env_value_from_openclaw_config(key_names):
    for raw in OPENCLAW_CONFIG_FILES:
        path = os.path.expanduser(raw)
        if not os.path.isfile(path):
            continue
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        env = data.get("env") if isinstance(data, dict) else None
        containers = []
        if isinstance(env, dict):
            containers.append(env.get("vars"))
            containers.append(env)
        for container in containers:
            if not isinstance(container, dict):
                continue
            for name in key_names:
                value = container.get(name)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return ""


def _resolve_env_alias(key_names):
    """Resolve one setting alias-major like the credential gate: each accepted
    env name in turn, live process env then secret stores then openclaw.json.
    Returns (value, source); never a value from another setting."""
    for name in key_names:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value, "env:" + name
        value = _env_value_from_files((name,))
        if value:
            return value.strip(), "secret-store:" + name
        value = _env_value_from_openclaw_config((name,))
        if value:
            return value, "openclaw.json:" + name
    return "", ""


def resolve_fish_key():
    value, _source = _resolve_env_alias(FISH_KEY_KEYS)
    return value


def approved_host_voice():
    return _resolve_env_alias(HOST_VOICE_KEYS)


def check_host_reference(host_ref):
    """The supplied host reference must equal the approved host voice setting.
    The setting is accepted under every env name the credential gate uses. It
    never falls back to another voice: a missing or different setting refuses."""
    approved, source = approved_host_voice()
    if not approved:
        raise UsageError(
            "REFUSED: no approved host voice setting was found (%s). Set the "
            "show's saved Fish Audio voice in one of those settings. The host "
            "voice is never switched to another voice. Nothing was sent to "
            "Fish Audio and nothing was billed." % ", ".join(HOST_VOICE_KEYS))
    if host_ref != approved:
        raise UsageError(
            "REFUSED: the supplied host reference does not match the approved "
            "host voice setting (%s). The host voice is never switched to "
            "another voice. Nothing was sent to Fish Audio and nothing was "
            "billed." % source)
    return source



def _safe_http():
    """A key never follows a redirect; shared-utils/safe_http.py when present."""
    import importlib.util
    import types

    roots = [
        *Path(globals().get("__file__") or "/").resolve().parents,
        Path(os.path.expanduser("~/.openclaw/skills")),
        Path("/data/.openclaw/skills"),
    ]
    for root in roots:
        helper = root / "shared-utils" / "safe_http.py"
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    return types.SimpleNamespace(open_keyed=open_keyed)


_open_keyed = _safe_http().open_keyed


# ---------------------------------------------------------------------------
# Minimal MessagePack encoder (stdlib only) for Fish Audio references
# ---------------------------------------------------------------------------

def _mp_write(obj, out):
    if obj is None:
        out.append(0xC0)
        return
    if obj is True:
        out.append(0xC3)
        return
    if obj is False:
        out.append(0xC2)
        return
    if isinstance(obj, int):
        if 0 <= obj <= 0x7F:
            out.append(obj)
        elif -32 <= obj < 0:
            out.append(0x100 + obj)
        elif 0 <= obj <= 0xFF:
            out.append(0xCC)
            out.append(obj)
        elif 0 <= obj <= 0xFFFF:
            out.append(0xCD)
            out.extend(struct.pack(">H", obj))
        elif 0 <= obj <= 0xFFFFFFFF:
            out.append(0xCE)
            out.extend(struct.pack(">I", obj))
        elif obj >= 0:
            out.append(0xCF)
            out.extend(struct.pack(">Q", obj))
        elif obj >= -0x80:
            out.append(0xD0)
            out.extend(struct.pack(">b", obj))
        elif obj >= -0x8000:
            out.append(0xD1)
            out.extend(struct.pack(">h", obj))
        elif obj >= -0x80000000:
            out.append(0xD2)
            out.extend(struct.pack(">i", obj))
        else:
            out.append(0xD3)
            out.extend(struct.pack(">q", obj))
        return
    if isinstance(obj, float):
        out.append(0xCB)
        out.extend(struct.pack(">d", obj))
        return
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        size = len(raw)
        if size <= 31:
            out.append(0xA0 | size)
        elif size <= 0xFF:
            out.append(0xD9)
            out.append(size)
        elif size <= 0xFFFF:
            out.append(0xDA)
            out.extend(struct.pack(">H", size))
        else:
            out.append(0xDB)
            out.extend(struct.pack(">I", size))
        out.extend(raw)
        return
    if isinstance(obj, (bytes, bytearray)):
        raw = bytes(obj)
        size = len(raw)
        if size <= 0xFF:
            out.append(0xC4)
            out.append(size)
        elif size <= 0xFFFF:
            out.append(0xC5)
            out.extend(struct.pack(">H", size))
        else:
            out.append(0xC6)
            out.extend(struct.pack(">I", size))
        out.extend(raw)
        return
    if isinstance(obj, (list, tuple)):
        size = len(obj)
        if size <= 15:
            out.append(0x90 | size)
        elif size <= 0xFFFF:
            out.append(0xDC)
            out.extend(struct.pack(">H", size))
        else:
            out.append(0xDD)
            out.extend(struct.pack(">I", size))
        for item in obj:
            _mp_write(item, out)
        return
    if isinstance(obj, dict):
        size = len(obj)
        if size <= 15:
            out.append(0x80 | size)
        elif size <= 0xFFFF:
            out.append(0xDE)
            out.extend(struct.pack(">H", size))
        else:
            out.append(0xDF)
            out.extend(struct.pack(">I", size))
        for key, value in obj.items():
            _mp_write(str(key), out)
            _mp_write(value, out)
        return
    raise TypeError("unsupported MessagePack value: %s" % type(obj).__name__)


def mp_pack(obj):
    out = bytearray()
    _mp_write(obj, out)
    return bytes(out)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def resolve_db_path(explicit):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "podcast-engine", "podcast-engine.db")


def resolve_state_dir(explicit):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "podcast-engine", "state")


def job_folder(state_dir, job_id):
    return os.path.join(state_dir, "jobs", job_id)


def atomic_json(path, obj):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Dialogue JSON
# ---------------------------------------------------------------------------

def _truthy(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def load_dialogue(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise UsageError("dialogue file cannot be read: %s" % exc)
    except ValueError as exc:
        raise UsageError("dialogue file is not valid JSON: %s" % exc)
    if not isinstance(data, dict):
        raise UsageError("dialogue JSON must be an object with cast and turns")
    cast_raw = data.get("cast")
    turns_raw = data.get("turns")
    if not isinstance(cast_raw, list) or not cast_raw:
        raise UsageError("dialogue JSON needs a non-empty cast list")
    if not isinstance(turns_raw, list) or not turns_raw:
        raise UsageError("dialogue JSON needs a non-empty turns list")

    cast = []
    seen = set()
    hosts = []
    for pos, entry in enumerate(cast_raw):
        if not isinstance(entry, dict):
            raise UsageError("cast entry %d is not an object" % pos)
        raw_index = entry.get("index")
        if isinstance(raw_index, bool) or raw_index is None:
            raise UsageError("cast entry %d needs an integer index" % pos)
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            raise UsageError("cast entry %d needs an integer index" % pos)
        if index in seen:
            raise UsageError("duplicate cast index %d" % index)
        role = str(entry.get("role") or "").strip().lower()
        if role not in ("host", "guest"):
            raise UsageError("cast entry %d role must be host or guest" % pos)
        name = str(entry.get("name") or "").strip()
        if not name:
            raise UsageError("cast entry %d needs a name" % pos)
        if role == "host":
            hosts.append(index)
        seen.add(index)
        cast.append({"index": index, "name": name, "role": role})

    voices = len(cast)
    if voices < MIN_VOICES:
        raise UsageError(
            "multi-voice needs 2 to 9 voices; got %d. One voice is generate_podcast_audio.sh's job." % voices
        )
    if voices > MAX_VOICES:
        raise UsageError("multi-voice allows at most 9 voices across the episode; got %d" % voices)
    if len(hosts) != 1 or hosts[0] != 0:
        raise UsageError("speaker 0 is always the host; exactly one host at index 0 is required")
    for item in cast:
        if item["role"] == "guest" and item["index"] == 0:
            raise UsageError("speaker 0 cannot be a guest")
    cast.sort(key=lambda item: item["index"])

    by_name = {}
    for item in cast:
        by_name.setdefault(item["name"], []).append(item["index"])

    turns = []
    for pos, entry in enumerate(turns_raw):
        if not isinstance(entry, dict):
            raise UsageError("turn %d is not an object" % pos)
        raw_speaker = entry.get("speaker")
        if isinstance(raw_speaker, bool) or raw_speaker is None:
            raise UsageError("turn %d needs a speaker" % pos)
        if isinstance(raw_speaker, int):
            index = raw_speaker
        else:
            text = str(raw_speaker).strip()
            if re.fullmatch(r"-?\d+", text):
                index = int(text)
            else:
                matches = by_name.get(text, [])
                if len(matches) != 1:
                    raise UsageError("turn %d speaker %r does not match exactly one cast name" % (pos, text))
                index = matches[0]
        if index not in seen:
            raise UsageError("turn %d speaker %r is not in the cast" % (pos, raw_speaker))
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            raise UsageError("turn %d has no text" % pos)
        turns.append({"number": pos + 1, "speaker": index, "text": text})

    speaking = {turn["speaker"] for turn in turns}
    silent = [item["index"] for item in cast if item["index"] not in speaking]
    if silent:
        raise UsageError("cast voice(s) %s have no turns in the dialogue" % ", ".join(str(x) for x in silent))
    return cast, turns


# ---------------------------------------------------------------------------
# Read-only job database lookups (podcast_state.py stays the sole writer)
# ---------------------------------------------------------------------------

def _ro_connect(db_path):
    if not os.path.isfile(db_path):
        raise UsageError("job database not found: %s" % db_path)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    # Reads only: podcast_state.py stays the sole writer of this database.
    conn.execute("PRAGMA query_only = ON")
    return conn


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def read_speakers(db_path, job_id):
    conn = _ro_connect(db_path)
    try:
        if not _table_exists(conn, "podcast_speakers"):
            raise UsageError("podcast_speakers table is missing in the job database")
        rows = conn.execute(
            "SELECT * FROM podcast_speakers WHERE job_id = ? ORDER BY speaker_index", (job_id,)
        ).fetchall()
        by_index = {}
        for row in rows:
            item = dict(row)
            try:
                idx = int(item.get("speaker_index"))
            except (TypeError, ValueError):
                continue
            by_index[idx] = item
        return by_index
    finally:
        conn.close()


def read_sample(db_path, sample_id):
    conn = _ro_connect(db_path)
    try:
        if not _table_exists(conn, "podcast_voice_samples"):
            return None
        row = conn.execute(
            "SELECT * FROM podcast_voice_samples WHERE sample_id = ?", (sample_id,)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def read_permission(db_path, permission_id):
    conn = _ro_connect(db_path)
    try:
        if not _table_exists(conn, "podcast_voice_permissions"):
            return None
        row = conn.execute(
            "SELECT * FROM podcast_voice_permissions WHERE permission_id = ?", (permission_id,)
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def read_job_client(db_path, job_id):
    """The job row's client_id, for cost-ledger attribution (read only)."""
    conn = _ro_connect(db_path)
    try:
        if not _table_exists(conn, "podcast_jobs"):
            return ""
        row = conn.execute(
            "SELECT client_id FROM podcast_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return str(row["client_id"] or "").strip() if row is not None else ""
    finally:
        conn.close()


def read_use_row(db_path, permission_id, job_id):
    conn = _ro_connect(db_path)
    try:
        if not _table_exists(conn, "podcast_permission_uses"):
            return None
        row = conn.execute(
            "SELECT * FROM podcast_permission_uses WHERE permission_id = ? AND job_id = ?",
            (permission_id, job_id),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def sample_problem(sample, now_dt):
    if sample is None:
        return "sample record not found"
    state = str(sample.get("state") or "").strip().lower()
    if state != "stored":
        return "sample state is %s, not stored" % (state or "empty")
    transcript = sample.get("transcript")
    if not isinstance(transcript, str) or not transcript.strip():
        return "sample has no exact transcript"
    raw_expiry = sample.get("expires_at")
    if raw_expiry not in (None, ""):
        expires = parse_iso(raw_expiry)
        if expires is None:
            return "sample expiry time cannot be read"
        if expires <= now_dt:
            return "sample expired at %s" % raw_expiry
    return ""


def build_cast_plan(cast, speakers, db_path):
    """Map every guest cast index to that guest's sample ID and permission ID."""
    now_dt = datetime.now(timezone.utc)
    guests = []
    problems = []
    used_samples = {}
    used_permissions = {}
    for item in cast:
        index = item["index"]
        if index == 0:
            continue
        row = speakers.get(index)
        if row is None:
            raise UsageError("cast guest %d (%s) has no speaker row on this job" % (index, item["name"]))
        role = str(row.get("role") or "").strip().lower()
        if role != "guest":
            raise UsageError("cast guest %d (%s) is not a guest speaker on this job" % (index, item["name"]))
        if not _truthy(row.get("included", 0)):
            raise UsageError("cast guest %d (%s) is not marked included on this job" % (index, item["name"]))
        contact_id = row.get("contact_id")
        sample_id = row.get("sample_id")
        if not sample_id:
            problems.append({
                "index": index, "name": item["name"], "sample_id": None,
                "contact_id": contact_id, "reason": "guest has no stored sample",
            })
            continue
        sample = read_sample(db_path, sample_id)
        if sample is None:
            problems.append({
                "index": index, "name": item["name"], "sample_id": sample_id,
                "contact_id": contact_id, "reason": "sample record not found",
            })
            continue
        contact_row = row.get("contact_id")
        contact_sample = sample.get("contact_id")
        if contact_row and contact_sample and str(contact_row) != str(contact_sample):
            raise UsageError("cast guest %d (%s): locked sample belongs to a different guest" % (index, item["name"]))
        permission_id = sample.get("permission_id")
        if not permission_id:
            problems.append({
                "index": index, "name": item["name"], "sample_id": sample_id,
                "contact_id": contact_id, "reason": "sample has no permission record",
            })
            continue
        reason = sample_problem(sample, now_dt)
        if reason:
            problems.append({
                "index": index, "name": item["name"], "sample_id": sample_id,
                "contact_id": contact_id, "reason": reason,
            })
            continue
        if sample_id in used_samples:
            raise UsageError("two guest voices map to the same sample")
        if permission_id in used_permissions:
            raise UsageError("two guest voices map to the same permission")
        used_samples[sample_id] = index
        used_permissions[permission_id] = index
        guests.append({
            "index": index,
            "name": item["name"],
            "sample_id": sample_id,
            "permission_id": permission_id,
            "contact_id": contact_row or sample.get("contact_id"),
        })
    return guests, problems


# ---------------------------------------------------------------------------
# Cast lock (cast.json, written once, checked before every request)
# ---------------------------------------------------------------------------

def lock_payload(job_id, host_ref, cast, guests):
    by_index = {guest["index"]: guest for guest in guests}
    speakers = []
    for item in sorted(cast, key=lambda entry: entry["index"]):
        if item["index"] == 0:
            speakers.append({
                "index": 0,
                "role": "host",
                "name": item["name"],
                "reference_id": host_ref,
            })
        else:
            guest = by_index.get(item["index"])
            if guest is None:
                raise UsageError("cast guest %d has no sample and permission mapping" % item["index"])
            speakers.append({
                "index": item["index"],
                "role": "guest",
                "name": item["name"],
                "sample_id": guest["sample_id"],
                "permission_id": guest["permission_id"],
            })
    return {"job_id": job_id, "speakers": speakers}


def _lock_fingerprint(payload):
    if not isinstance(payload, dict):
        return ""
    return json.dumps(
        {"job_id": payload.get("job_id"), "speakers": payload.get("speakers")},
        sort_keys=True,
        ensure_ascii=False,
    )


def write_or_check_cast_lock(folder, job_id, host_ref, cast, guests):
    path = os.path.join(folder, "cast.json")
    desired = lock_payload(job_id, host_ref, cast, guests)
    if os.path.isfile(path):
        try:
            existing = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise CastLockError("cast.json in the job folder cannot be read")
        if _lock_fingerprint(existing) != _lock_fingerprint(desired):
            raise CastLockError(
                "cast.json already exists for this job with a different cast lock; voices must never switch places"
            )
        return desired
    record = dict(desired)
    record["written_at"] = now_iso()
    atomic_json(path, record)
    return desired


def check_lock_before_request(folder, speaker_index):
    path = os.path.join(folder, "cast.json")
    try:
        lock = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise CastLockError("cast.json cannot be read before a request")
    speakers = lock.get("speakers") if isinstance(lock, dict) else None
    if not isinstance(speakers, list):
        raise CastLockError("cast.json is malformed before a request")
    entry = None
    for item in speakers:
        if isinstance(item, dict) and item.get("index") == speaker_index:
            entry = item
            break
    if entry is None:
        raise CastLockError("turn speaker %s does not match the cast lock" % speaker_index)
    role = entry.get("role")
    if speaker_index == 0:
        if role != "host" or not entry.get("reference_id"):
            raise CastLockError("cast lock: speaker 0 must be the host with the show's saved voice")
    else:
        if role != "guest" or not entry.get("sample_id") or not entry.get("permission_id"):
            raise CastLockError("cast lock: guest %s has no sample and permission mapping" % speaker_index)
    return entry


# ---------------------------------------------------------------------------
# podcast_state.py and journey.py calls
# ---------------------------------------------------------------------------

def run_state(db_path, *args):
    cmd = [sys.executable, str(_sibling("podcast_state.py")), "--db-path", db_path] + list(args)
    return subprocess.run(cmd, text=True, capture_output=True, check=False)


def cost_ledger(cli_args):
    """Run the engine's ONE cost ledger. Returns (exit_code, detail); 127 when
    the ledger script is missing."""
    ledger = _sibling("podcast-cost-ledger.py")
    if not ledger.is_file():
        return 127, "podcast-cost-ledger.py is missing"
    try:
        proc = subprocess.run(
            [sys.executable, str(ledger)] + list(cli_args),
            capture_output=True, text=True, check=False)
    except OSError as exc:
        return 126, str(exc)
    detail = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()
    return proc.returncode, detail


def tts_model_key(model):
    """The TTS row key in config/cost-model.json (fish-audio/<model>)."""
    return "fish-audio/" + str(model)


def _last_line(result):
    detail = ((result.stderr or "") + "\n" + (result.stdout or "")).strip()
    lines = [line for line in detail.splitlines() if line.strip()]
    return lines[-1] if lines else "refused"


def use_permissions(db_path, job_id, guests, precheck=None):
    """Turn every guest's reserved row into used. The optional precheck runs
    for every guest before any use call, so a refusal on a later guest can
    never leave an earlier guest already counted."""
    if precheck is not None and precheck() is not None:
        return False
    ok = True
    for guest in guests:
        result = run_state(
            db_path, "permission", "use",
            "--permission-id", guest["permission_id"], "--job-id", job_id,
        )
        if result.returncode != 0:
            err("permission use failed for guest %d (%s): %s" % (
                guest["index"], guest["name"], _last_line(result)))
            ok = False
    return ok


def release_permissions(db_path, job_id, guests):
    for guest in guests:
        result = run_state(
            db_path, "permission", "release",
            "--permission-id", guest["permission_id"], "--job-id", job_id,
        )
        if result.returncode != 0:
            warn("permission release failed for guest %d (%s): %s" % (
                guest["index"], guest["name"], _last_line(result)))


def open_guest_case(db_path, state_dir, job_id, problem):
    journey = _sibling("journey.py")
    if not journey.is_file():
        warn("journey.py is missing; case NOT opened for guest %d (%s): %s" % (
            problem["index"], problem["name"], problem["reason"]))
        return False
    evidence = json.dumps({
        "source": "multi_voice_tts.py",
        "guest_index": problem["index"],
        "guest_name": problem["name"],
        "sample_id": problem.get("sample_id"),
        "reason": problem["reason"],
    }, ensure_ascii=False)
    cmd = [
        sys.executable, str(journey), "--db-path", db_path, "--state-dir", state_dir,
        "case", "open", "--kind", CASE_KIND_GUEST_SAMPLE, "--job-id", job_id,
        "--handoff", str(VOICE_HANDOFF), "--evidence", evidence,
    ]
    if problem.get("contact_id"):
        cmd.extend(["--contact-id", str(problem["contact_id"])])
    result = subprocess.run(cmd, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        warn("case open failed for guest %d (%s): %s" % (
            problem["index"], problem["name"], _last_line(result)))
        return False
    return True


# ---------------------------------------------------------------------------
# Fish Audio request
# ---------------------------------------------------------------------------

def fish_post(api_key, model, payload, content_type):
    check_model(model)
    request = urllib.request.Request(FISH_API_ENDPOINT, data=payload, method="POST")
    request.add_header("Authorization", "Bearer " + api_key)
    request.add_header("Content-Type", content_type)
    request.add_header("model", model)
    try:
        with _open_keyed(request, timeout=180) as response:
            status = int(getattr(response, "status", 200) or 200)
            return status, response.read(), ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = (exc.read(300) or b"").decode("utf-8", "replace")
        except Exception:
            detail = ""
        return int(exc.code), b"", detail
    except Exception as exc:
        return 0, b"", type(exc).__name__


# ---------------------------------------------------------------------------
# Audio tools
# ---------------------------------------------------------------------------

def run_tool(args):
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )


def probe_duration(path):
    result = run_tool([
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path,
    ])
    if result.returncode != 0:
        return 0.0
    lines = (result.stdout or "").strip().splitlines()
    if not lines:
        return 0.0
    try:
        return float(lines[0].strip())
    except ValueError:
        return 0.0


def normalize_turn(raw_path, wav_path):
    result = run_tool([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", raw_path,
        "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", wav_path,
    ])
    if result.returncode != 0 or not os.path.isfile(wav_path) or os.path.getsize(wav_path) <= 0:
        return False
    return probe_duration(wav_path) > 0.0


def _concat_line(path):
    return "file '%s'\n" % path.replace("'", "'\\''")


def join_turns(wav_paths, work_dir):
    if not wav_paths:
        raise RenderError("no finished turns to join")
    pause = os.path.join(work_dir, "pause.wav")
    result = run_tool([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "anullsrc=r=%d:cl=mono" % SAMPLE_RATE,
        "-t", "%.3f" % TURN_GAP_SECONDS, "-c:a", "pcm_s16le", pause,
    ])
    if result.returncode != 0 or not os.path.isfile(pause):
        raise RenderError("could not build the even pause between turns")
    list_path = os.path.join(work_dir, "concat.txt")
    with open(list_path, "w", encoding="utf-8") as handle:
        for position, wav_path in enumerate(wav_paths):
            if position:
                handle.write(_concat_line(pause))
            handle.write(_concat_line(wav_path))
    joined = os.path.join(work_dir, "joined.wav")
    result = run_tool([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "0", "-i", list_path,
        "-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), joined,
    ])
    if result.returncode != 0 or not os.path.isfile(joined):
        raise RenderError("ffmpeg join of finished turns failed")
    return joined


def master_and_verify(joined, output_mp3, lufs_target, bitrate_kbps, min_duration):
    result = run_tool([
        "ffmpeg", "-hide_banner", "-loglevel", "info", "-i", joined,
        "-af", "loudnorm=I=%s:LRA=11:TP=-1.5:print_format=json" % lufs_target,
        "-f", "null", "-",
    ])
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", result.stderr or "", re.DOTALL)
    if result.returncode != 0 or not matches:
        raise RenderError("loudnorm measurement pass failed")
    try:
        measured = json.loads(matches[-1])
    except ValueError:
        raise RenderError("could not parse loudnorm measurement")
    needed = ("input_i", "input_lra", "input_tp", "input_thresh", "target_offset")
    if any(key not in measured for key in needed):
        raise RenderError("loudnorm measurement is incomplete")
    ln_filter = (
        "loudnorm=I=%s:LRA=11:TP=-1.5:"
        "measured_I=%s:measured_LRA=%s:measured_TP=%s:measured_thresh=%s:"
        "offset=%s:linear=true:print_format=summary"
        % (lufs_target, measured["input_i"], measured["input_lra"],
           measured["input_tp"], measured["input_thresh"], measured["target_offset"])
    )
    out_dir = os.path.dirname(os.path.abspath(output_mp3))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    result = run_tool([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", joined,
        "-af", ln_filter, "-c:a", "libmp3lame", "-b:a", "%dk" % bitrate_kbps,
        "-ar", str(SAMPLE_RATE), output_mp3,
    ])
    if result.returncode != 0:
        raise RenderError("loudnorm mastering pass failed")
    if not os.path.isfile(output_mp3) or os.path.getsize(output_mp3) <= 0:
        raise RenderError("master output is missing or empty")
    duration = probe_duration(output_mp3)
    if int(round(duration)) < min_duration:
        raise RenderError(
            "master duration %.1fs is below the minimum %ss; treating as a render failure"
            % (duration, min_duration)
        )
    verify = run_tool([
        "ffmpeg", "-hide_banner", "-nostats", "-i", output_mp3,
        "-af", "ebur128", "-f", "null", "-",
    ])
    if verify.returncode != 0:
        raise RenderError("loudness measurement failed; the master is UNMEASURED")
    values = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", verify.stderr or "")
    if not values:
        raise RenderError("could not parse an integrated-loudness summary; the master is UNMEASURED")
    lufs = float(values[-1])
    if not (LUFS_VERIFY_LOW <= lufs <= LUFS_VERIFY_HIGH):
        raise RenderError(
            "master integrated loudness %.1f LUFS is outside the doctrine band %.0f..%.0f"
            % (lufs, LUFS_BAND_LOW, LUFS_BAND_HIGH)
        )
    log("loudness verified: %.1f LUFS integrated (doctrine band %.0f..%.0f)"
        % (lufs, LUFS_BAND_LOW, LUFS_BAND_HIGH))
    return duration, lufs


def _clean_name(value):
    cleaned = re.sub(r"[^0-9A-Za-z()\- _]+", " ", value)
    return re.sub(r"\s+", " ", cleaned).strip()


def resolve_output_path(output_mp3, client_name, episode_title):
    if output_mp3:
        return output_mp3
    if client_name and episode_title:
        name = _clean_name(client_name)
        title = _clean_name(episode_title)
        if name and title:
            return "%s - %s.mp3" % (name, title)
    return "podcast_audio.mp3"


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

class MultiVoiceRun:
    def __init__(self, options):
        self.options = options
        self.dialogue_path = options["dialogue_path"]
        self.host_ref = options["host_ref"]
        self.job_id = options["job_id"]
        self.output_path = options["output_path"]
        self.state_dir = options["state_dir"]
        self.db_path = options["db_path"]
        self.job_dir = job_folder(self.state_dir, self.job_id)
        self.model = options["model"]
        self.api_key = options["api_key"]
        self.per_byte = options["per_byte"]
        self.per_million = options["per_million"]
        self.rate_source = options["rate_source"]
        self.lufs_target = options["lufs_target"]
        self.min_duration = options["min_duration"]
        self.bitrate = options["bitrate"]
        self.max_tries = options["max_tries"]
        self.max_concurrent = options["max_concurrent"]
        self.work_dir = options["work_dir"]
        self.turns_raw_dir = os.path.join(self.work_dir, "raw")
        self.turns_wav_dir = os.path.join(self.work_dir, "wav")
        self.cast = []
        self.turns = []
        self.guests = []
        self.guest_by_index = {}
        self.reserved_guests = []
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.stop_kind = None
        self.turns_done = 0
        self.retry_bytes = 0
        self.generating_started = False
        self.results = {}
        self.first_pass_bytes = 0
        self.bytes_sent = 0
        self.client_id = ""

    # -- stop / progress helpers -------------------------------------------
    def _tts_cost_model_path(self):
        """A cost-model override holding the real Fish Audio price per byte
        from voice-rules/cost-model, so the ledger counts TTS spend at that
        price whatever shape its own config reader expects."""
        path = os.path.join(self.work_dir, "tts-cost-model.json")
        row = tts_model_key(self.model)
        per_byte = float(self.per_byte)
        per_million = float(self.per_million)
        payload = {
            "usd_per_tts_char": {"default": per_byte, row: per_byte},
            "tts_fish_audio": {row: {"per_utf8_byte": per_byte,
                                     "per_1m_utf8_bytes": per_million}},
            "podcast_engine": {"cost_model": {"tts_fish_audio": {
                row: {"per_utf8_byte": per_byte,
                      "per_1m_utf8_bytes": per_million}}}},
        }
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True)
            return path
        except OSError as exc:
            warn("could not write TTS cost model override: %s" % exc)
            return None

    def _ledger_tts_precheck(self):
        """Ask the cost ledger before any Fish Audio request. Returns an exit
        code when the spend is refused, else None."""
        if not self.client_id:
            warn("job row has no client_id; Fish Audio cost precheck skipped")
            return None
        units = self.first_pass_bytes * self.max_tries
        args = []
        override = self._tts_cost_model_path()
        if override:
            args += ["--cost-model", override]
        args += [
            "precheck", "--client", self.client_id, "--episode-id", self.job_id,
            "--kind", "tts", "--units", str(units),
            "--model", tts_model_key(self.model),
        ]
        rc, detail = cost_ledger(args)
        if rc in (0, 2):
            return None
        if rc == 127:
            warn("podcast-cost-ledger.py is missing; Fish Audio cost precheck skipped")
            return None
        err("Fish Audio cost precheck refused this render (ledger exit %s): %s"
            % (rc, detail[-300:]))
        err("Nothing was sent to Fish Audio and nothing was billed.")
        return EXIT_BUDGET

    def _ledger_tts_record(self):
        """Record the Fish Audio bytes actually sent at the configured price."""
        if not self.client_id or self.bytes_sent <= 0:
            return
        args = []
        override = self._tts_cost_model_path()
        if override:
            args += ["--cost-model", override]
        args += [
            "record", "--client", self.client_id, "--episode-id", self.job_id,
            "--kind", "tts", "--units", str(self.bytes_sent),
            "--model", tts_model_key(self.model),
            "--note", "multi_voice_tts %d turn(s)" % len(self.turns),
        ]
        rc, detail = cost_ledger(args)
        if rc not in (0, 2):
            warn("podcast-cost-ledger.py record returned exit %s: %s"
                 % (rc, detail[-300:]))

    def _set_stop(self, kind):
        with self.lock:
            if self.stop_kind is None:
                self.stop_kind = kind
        self.stop.set()

    def _sleep(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            if self.cancel.is_set() or self.stop.is_set():
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.25, remaining))

    def _write_progress_unlocked(self, state, done):
        try:
            atomic_json(os.path.join(self.job_dir, "audio-progress.json"), {
                "state": state,
                "turns_done": done,
                "turns_total": len(self.turns),
                "last_progress": now_iso(),
            })
        except OSError as exc:
            warn("could not write audio-progress.json: %s" % exc)

    def _write_progress(self, state, done):
        with self.lock:
            self._write_progress_unlocked(state, done)

    def _mark_generating(self):
        with self.lock:
            if self.generating_started:
                return
            self.generating_started = True
            # Written under the lock so a faster turn cannot be overwritten by a
            # stale lower count.
            self._write_progress_unlocked("generating", self.turns_done)

    def _write_estimate(self):
        with self.lock:
            retry_bytes = self.retry_bytes
            total = self.first_pass_bytes + retry_bytes
            payload = {
                "job_id": self.job_id,
                "estimated_at": now_iso(),
                "turns_total": len(self.turns),
                "max_tries_per_turn": self.max_tries,
                "first_pass_bytes": self.first_pass_bytes,
                "retry_bytes": retry_bytes,
                "bytes": total,
                "rate_usd_per_million_bytes": self.per_million,
                "estimate_usd": round(total * self.per_byte, 6),
                "estimate_usd_first_pass": round(self.first_pass_bytes * self.per_byte, 6),
                "estimate_usd_retries": round(retry_bytes * self.per_byte, 6),
                "rate_source": self.rate_source,
            }
            try:
                atomic_json(os.path.join(self.job_dir, "audio-estimate.json"), payload)
            except OSError as exc:
                warn("could not write audio-estimate.json: %s" % exc)

    def _release(self):
        if self.reserved_guests:
            release_permissions(self.db_path, self.job_id, self.reserved_guests)
            log("released %d guest permission reservation(s)" % len(self.reserved_guests))
            self.reserved_guests = []

    # -- guest checks and fetch -------------------------------------------
    def _check_guest_ready(self, guest):
        permission = read_permission(self.db_path, guest["permission_id"])
        state = str((permission or {}).get("state") or "").strip().lower()
        if state == "used_up":
            # A re-render of an episode this job already holds a use row for is
            # allowed; the one row per permission and job never counts twice.
            if read_use_row(self.db_path, guest["permission_id"], self.job_id) is None:
                raise PermissionRefused(
                    "guest %d (%s) permission is used_up and this job holds no use row"
                    % (guest["index"], guest["name"])
                )
        elif state != "active":
            raise PermissionRefused(
                "guest %d (%s) permission is %s, not active"
                % (guest["index"], guest["name"], state or "missing")
            )
        sample = read_sample(self.db_path, guest["sample_id"])
        reason = sample_problem(sample, datetime.now(timezone.utc))
        if reason:
            raise GuestSampleUnusable(reason)
        return sample

    def _recheck_guests(self):
        """Recheck every guest's permission and sample again. Returns
        (exit_code, detail) for the first guest that is no longer ready, else
        None. Called right before the finished audio is joined and again
        before any permission use is recorded."""
        for guest in self.guests:
            try:
                self._check_guest_ready(guest)
            except PermissionRefused as exc:
                err(str(exc))
                return EXIT_PERMISSION, str(exc)
            except GuestSampleUnusable as exc:
                self._keep_finished_turns()
                open_guest_case(self.db_path, self.state_dir, self.job_id, {
                    "index": guest["index"], "name": guest["name"],
                    "sample_id": guest["sample_id"],
                    "contact_id": guest.get("contact_id"), "reason": str(exc),
                })
                err("guest %s (%s) sample is missing, expired or unusable: %s"
                    % (guest["index"], guest["name"], exc))
                return EXIT_GUEST_SAMPLE, str(exc)
            except sqlite3.Error as exc:
                err("could not read the job database: %s" % exc)
                return EXIT_RENDER, str(exc)
        return None

    def _fetch_clip(self, guest):
        script = _sibling("guest_sample_store.py")
        if not script.is_file():
            raise UsageError("guest_sample_store.py is missing; cannot fetch the guest sample")
        result = subprocess.run(
            [sys.executable, str(script), "fetch", "--sample-id", guest["sample_id"]],
            capture_output=True, check=False,
        )
        if result.returncode != 0:
            warn("guest_sample_store.py fetch failed for guest %d (%s) rc=%s"
                 % (guest["index"], guest["name"], result.returncode))
            return None
        data = result.stdout or b""
        if not data:
            return None
        stripped = data.lstrip()
        if stripped[:1] == b"{":
            try:
                obj = json.loads(stripped.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return data
            if isinstance(obj, dict):
                encoded = None
                for key in ("audio_base64", "clip_base64", "data_base64",
                            "audio", "clip", "data", "bytes", "base64"):
                    if isinstance(obj.get(key), str) and obj.get(key):
                        encoded = obj[key]
                        break
                if encoded:
                    try:
                        return base64.b64decode(encoded)
                    except Exception:
                        return None
                if obj.get("ok") is False:
                    return None
        return data

    # -- one request payload, built fresh for every try --------------------
    def _build_request(self, turn):
        entry = check_lock_before_request(self.job_dir, turn["speaker"])
        if entry.get("role") == "host":
            if entry.get("reference_id") != self.host_ref:
                raise CastLockError("cast lock host voice does not match the host reference id")
            payload = {
                "text": turn["text"],
                "reference_id": self.host_ref,
                "format": "wav",
                "sample_rate": SAMPLE_RATE,
                "latency": "normal",
                "normalize": True,
                "chunk_length": 300,
                "condition_on_previous_chunks": True,
            }
            return json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json"
        guest = self.guest_by_index.get(turn["speaker"])
        if guest is None or entry.get("sample_id") != guest["sample_id"] \
                or entry.get("permission_id") != guest["permission_id"]:
            raise CastLockError("cast lock guest mapping does not match the planned cast")
        sample = self._check_guest_ready(guest)
        clip = self._fetch_clip(guest)
        if not clip:
            raise GuestSampleUnusable("sample clip could not be fetched")
        payload = {
            "text": turn["text"],
            "references": [{"audio": clip, "text": sample["transcript"]}],
            "format": "wav",
            "sample_rate": SAMPLE_RATE,
            "latency": "normal",
            "normalize": True,
            "chunk_length": 300,
            "condition_on_previous_chunks": True,
        }
        return mp_pack(payload), "application/msgpack"

    # -- one turn, through the bounded queue --------------------------------
    def _run_turn(self, turn):
        number = turn["number"]
        turn_bytes = len(turn["text"].encode("utf-8"))
        if self.cancel.is_set() or self.stop.is_set():
            self.results[number] = {"status": "cancelled" if self.cancel.is_set() else "stopped"}
            return
        last_error = "turn %d was not attempted" % number
        for attempt in range(1, self.max_tries + 1):
            if self.cancel.is_set() or self.stop.is_set():
                self.results[number] = {"status": "cancelled" if self.cancel.is_set() else "stopped"}
                return
            try:
                payload_bytes, content_type = self._build_request(turn)
            except CastLockError as exc:
                self._set_stop("cast")
                self.results[number] = {"status": "failed", "reason": str(exc)}
                err(str(exc))
                return
            except PermissionRefused as exc:
                self._set_stop("permission")
                self.results[number] = {"status": "failed", "reason": str(exc)}
                err(str(exc))
                return
            except GuestSampleUnusable as exc:
                self._guest_unusable(turn, str(exc))
                return
            except UsageError as exc:
                self._set_stop("usage")
                self.results[number] = {"status": "failed", "reason": str(exc)}
                err(str(exc))
                return
            except (sqlite3.Error, OSError) as exc:
                self._set_stop("render")
                self.results[number] = {"status": "failed", "reason": "local error: %s" % exc}
                err("turn %d local error: %s" % (number, exc))
                return
            if attempt > 1:
                with self.lock:
                    self.retry_bytes += turn_bytes
                self._write_estimate()
            log("turn %d speaker %s attempt %d of %d"
                % (number, turn["speaker"], attempt, self.max_tries))
            if self.cancel.is_set() or self.stop.is_set():
                self.results[number] = {"status": "cancelled" if self.cancel.is_set() else "stopped"}
                return
            self._mark_generating()
            with self.lock:
                self.bytes_sent += turn_bytes
            try:
                code, audio, detail = fish_post(self.api_key, self.model, payload_bytes, content_type)
            except UsageError as exc:
                self._set_stop("usage")
                self.results[number] = {"status": "failed", "reason": str(exc)}
                err(str(exc))
                return
            if code == 200 and audio:
                raw_path = os.path.join(self.turns_raw_dir, "turn-%04d.audio" % number)
                wav_path = os.path.join(self.turns_wav_dir, "turn-%04d.wav" % number)
                with open(raw_path, "wb") as handle:
                    handle.write(audio)
                if normalize_turn(raw_path, wav_path):
                    self.results[number] = {"status": "ok", "wav": wav_path}
                    with self.lock:
                        self.turns_done += 1
                        self._write_progress_unlocked("generating", self.turns_done)
                    log("turn %d/%d done (speaker %s, attempt %d)"
                        % (number, len(self.turns), turn["speaker"], attempt))
                    return
                last_error = "turn %d: rendered audio could not be decoded" % number
                err("  " + last_error)
            else:
                last_error = "turn %d attempt %d: HTTP %s %s" % (
                    number, attempt, code, (detail or "").strip()[:200])
                err("  " + last_error)
                if code == 402:
                    err("  DIAGNOSIS: 402 Payment required. The client's Fish Audio wallet is out of credit.")
                    # Ran out of credit: stop at once, never retry or keep
                    # sending other turns. The run exits with its own code.
                    self._set_stop("credit_out")
                    self.results[number] = {
                        "status": "failed",
                        "reason": "Fish Audio credit exhausted (HTTP 402)",
                    }
                    return
                elif code == 429:
                    err("  DIAGNOSIS: 429 Rate limited. Waiting 15 seconds before retry.")
                elif code in (503, 504):
                    err("  DIAGNOSIS: %s. Fish Audio temporarily unavailable. Waiting 10 seconds." % code)
                elif code == 0:
                    err("  DIAGNOSIS: network error (HTTP 000). No connection to api.fish.audio.")
            if attempt < self.max_tries:
                wait_seconds = 15 if code == 429 else (10 if code in (503, 504) else 0)
                if wait_seconds and self._sleep(wait_seconds):
                    self.results[number] = {"status": "cancelled" if self.cancel.is_set() else "stopped"}
                    return
                if self._sleep(5):
                    self.results[number] = {"status": "cancelled" if self.cancel.is_set() else "stopped"}
                    return
        self._set_stop("render")
        self.results[number] = {"status": "failed", "reason": last_error}
        err("turn %d FAILED after %d tries. Last error: %s" % (number, self.max_tries, last_error))

    def _guest_unusable(self, turn, reason):
        guest = self.guest_by_index.get(turn["speaker"], {})
        self._set_stop("guest_sample")
        self.results[turn["number"]] = {
            "status": "guest_unusable",
            "guest_index": turn["speaker"],
            "guest_name": guest.get("name"),
            "sample_id": guest.get("sample_id"),
            "contact_id": guest.get("contact_id"),
            "reason": reason,
        }
        err("guest %s (%s) sample is missing, expired or unusable: %s"
            % (turn["speaker"], guest.get("name") or "?", reason))

    def _reserve_all(self):
        for guest in self.guests:
            if self.cancel.is_set():
                break
            try:
                result = run_state(
                    self.db_path, "permission", "reserve",
                    "--permission-id", guest["permission_id"], "--job-id", self.job_id,
                )
            except OSError as exc:
                err("could not run podcast_state.py permission reserve: %s" % exc)
                self._release()
                return False
            if result.returncode != 0:
                err("permission reserve refused for guest %d (%s): %s" % (
                    guest["index"], guest["name"], _last_line(result)))
                err("Nothing was sent to Fish Audio and nothing was billed.")
                self._release()
                return False
            self.reserved_guests.append(guest)
        return True

    def _keep_finished_turns(self):
        dest = os.path.join(self.job_dir, "turns")
        os.makedirs(dest, exist_ok=True)
        kept = []
        for turn in self.turns:
            result = self.results.get(turn["number"])
            if result and result.get("status") == "ok" and os.path.isfile(result["wav"]):
                target = os.path.join(dest, "turn-%04d.wav" % turn["number"])
                try:
                    shutil.copyfile(result["wav"], target)
                    kept.append(target)
                except OSError as exc:
                    warn("could not keep finished turn %d: %s" % (turn["number"], exc))
        log("kept %d finished turn(s) in %s" % (len(kept), dest))

    def _render_queue(self):
        # No external fish_audio request queue exists in Skill 58 (credit_queue.py
        # holds whole jobs on insufficient credits), so this is the fish_audio
        # request queue: at most FISH_MAX_CONCURRENT requests at once, and turns
        # that do not fit wait in dialogue order.
        workers = min(self.max_concurrent, len(self.turns))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(self._run_turn, turn) for turn in self.turns]
            for future in futures:
                try:
                    future.result()
                except Exception as exc:
                    warn("turn worker crashed: %s" % type(exc).__name__)

    # -- whole run ----------------------------------------------------------
    def run(self):
        try:
            self.cast, self.turns = load_dialogue(self.dialogue_path)
        except UsageError as exc:
            err(str(exc))
            return EXIT_USAGE
        self.first_pass_bytes = sum(len(turn["text"].encode("utf-8")) for turn in self.turns)
        log("Dialogue:      %s (%d voices, %d turns)"
            % (self.dialogue_path, len(self.cast), len(self.turns)))
        log("Host voice:    saved voice set")
        log("Model:         %s" % self.model)

        os.makedirs(self.turns_raw_dir, exist_ok=True)
        os.makedirs(self.turns_wav_dir, exist_ok=True)
        os.makedirs(self.job_dir, exist_ok=True)

        try:
            speakers = read_speakers(self.db_path, self.job_id)
        except sqlite3.Error as exc:
            err("could not read the job database: %s" % exc)
            return EXIT_RENDER
        host_row = speakers.get(0)
        if host_row is not None and str(host_row.get("role") or "").strip().lower() != "host":
            err("speaker 0 on this job is not the host; voices must never switch places")
            return EXIT_USAGE
        try:
            self.guests, problems = build_cast_plan(self.cast, speakers, self.db_path)
        except UsageError as exc:
            err(str(exc))
            return EXIT_USAGE
        except sqlite3.Error as exc:
            err("could not read the job database: %s" % exc)
            return EXIT_RENDER
        if problems:
            for problem in problems:
                open_guest_case(self.db_path, self.state_dir, self.job_id, problem)
            err("guest sample missing, expired or unusable; stopped before any request. Nothing was sent to Fish Audio and nothing was billed.")
            return EXIT_GUEST_SAMPLE
        self.guest_by_index = {guest["index"]: guest for guest in self.guests}
        try:
            write_or_check_cast_lock(self.job_dir, self.job_id, self.host_ref, self.cast, self.guests)
        except CastLockError as exc:
            err(str(exc))
            return EXIT_USAGE
        except OSError as exc:
            err("could not write cast.json: %s" % exc)
            return EXIT_RENDER
        log("Cast lock:     wrote or verified cast.json")
        try:
            self.client_id = read_job_client(self.db_path, self.job_id)
        except sqlite3.Error as exc:
            warn("could not read the job client for cost metering: %s" % exc)
        budget = self._ledger_tts_precheck()
        if budget is not None:
            return budget

        if not self._reserve_all():
            return EXIT_PERMISSION
        log("Permissions:   reserved for %d guest(s)" % len(self.reserved_guests))
        if self.cancel.is_set():
            self._release()
            return EXIT_CANCELLED

        self._write_estimate()
        self._write_progress("queued", 0)
        self._render_queue()
        self._write_estimate()
        self._ledger_tts_record()

        if self.stop_kind == "credit_out":
            self._release()
            err("Fish Audio credit is exhausted (HTTP 402); stopped at once, no retry.")
            return EXIT_CREDIT
        if self.cancel.is_set():
            self._release()
            return EXIT_CANCELLED
        if self.stop_kind == "usage" or self.stop_kind == "cast":
            return EXIT_USAGE
        if self.stop_kind == "permission":
            return EXIT_PERMISSION
        guest_problems = [r for r in self.results.values() if r.get("status") == "guest_unusable"]
        if self.stop_kind == "guest_sample" or guest_problems:
            self._keep_finished_turns()
            seen = set()
            for item in guest_problems:
                key = item.get("guest_index")
                if key in seen:
                    continue
                seen.add(key)
                open_guest_case(self.db_path, self.state_dir, self.job_id, {
                    "index": item.get("guest_index"),
                    "name": item.get("guest_name") or "guest",
                    "sample_id": item.get("sample_id"),
                    "contact_id": item.get("contact_id"),
                    "reason": item.get("reason") or "sample unusable",
                })
            return EXIT_GUEST_SAMPLE
        if self.stop_kind == "render" or any(
                r.get("status") == "failed" for r in self.results.values()):
            return EXIT_RENDER
        if len(self.results) < len(self.turns) or any(
                r.get("status") != "ok" for r in self.results.values()):
            err("not every turn finished; no audio is delivered")
            return EXIT_RENDER

        recheck = self._recheck_guests()
        if recheck is not None:
            err("guest recheck failed right before the audio join; no audio is delivered")
            return recheck[0]

        try:
            ordered = [self.results[turn["number"]]["wav"] for turn in self.turns]
            joined = join_turns(ordered, self.work_dir)
            duration, lufs = master_and_verify(
                joined, self.output_path, self.lufs_target, self.bitrate, self.min_duration
            )
        except RenderError as exc:
            if self.cancel.is_set():
                self._release()
                return EXIT_CANCELLED
            err(str(exc))
            return EXIT_RENDER
        if self.cancel.is_set():
            self._release()
            return EXIT_CANCELLED

        if not use_permissions(self.db_path, self.job_id, self.guests,
                               precheck=self._recheck_guests):
            err("master verified but permission use failed for at least one guest")
            return EXIT_RENDER
        self.reserved_guests = []
        with self.lock:
            done = self.turns_done
        self._write_progress("generating", done)
        log("SUCCESS, multi-voice master verified: %s" % self.output_path)
        log("  Model:     %s (paid tier, host saved voice and guest clips with permission)" % self.model)
        log("  Voices:    %d (1 host + %d guest)" % (len(self.cast), len(self.guests)))
        log("  Turns:     %d" % len(self.turns))
        log("  Duration:  %.1fs" % duration)
        log("  Loudness:  %.1f LUFS integrated" % lufs)
        log("  Bitrate:   %dk" % self.bitrate)
        return EXIT_OK


# ---------------------------------------------------------------------------
# Argument parsing and entry
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="multi_voice_tts.py",
        description="Skill 58 Step 11 multi-voice render (2 to 9 voices).",
    )
    parser.add_argument("dialogue", help="dialogue JSON file with cast and turns")
    parser.add_argument("host_reference_id", help="the host's saved Fish Audio voice ID (speaker 0)")
    parser.add_argument("job_id", help="job id")
    parser.add_argument("output_mp3", nargs="?", default=None, help="output mp3 path")
    parser.add_argument("client_name", nargs="?", default=None, help="client name for the default file name")
    parser.add_argument("episode_title", nargs="?", default=None, help="episode title for the default file name")
    parser.add_argument("--state-dir", default=None, help="override PODCAST_ENGINE_STATE_DIR")
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Fish Audio model header (default drama-3)")
    return parser


def execute(args):
    dialogue_path = args.dialogue
    if not os.path.isfile(dialogue_path):
        raise UsageError("dialogue file not found: %s" % dialogue_path)
    host_ref = (args.host_reference_id or "").strip()
    if not host_ref:
        raise UsageError(
            "host_reference_id is required (the show's saved Fish Audio voice ID). "
            "Nothing was sent to Fish Audio and nothing was billed."
        )
    check_host_reference(host_ref)
    job_id = (args.job_id or "").strip()
    if not job_id:
        raise UsageError("job_id is required")
    model = (args.model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    check_model(model)
    per_byte, per_million, rate_source = price_per_byte(model)

    lufs_target = (os.environ.get("PODCAST_LUFS_TARGET") or "-15").strip()
    try:
        lufs_value = float(lufs_target)
    except ValueError:
        raise UsageError("PODCAST_LUFS_TARGET '%s' is not a number" % lufs_target)
    if not (LUFS_BAND_LOW <= lufs_value <= LUFS_BAND_HIGH):
        raise UsageError(
            "PODCAST_LUFS_TARGET '%s' is outside the doctrine band %.0f..%.0f LUFS."
            % (lufs_target, LUFS_BAND_LOW, LUFS_BAND_HIGH)
        )
    min_duration = env_int("PODCAST_MIN_DURATION", 30, 1)
    bitrate = env_int("FISH_MP3_BITRATE", 192, 32)
    # Card F27 step 6: allow 2 tries per turn at most.
    max_tries = min(env_int("FISH_TTS_ATTEMPTS_MAX", 2, 1), 2)
    max_concurrent = env_int("FISH_MAX_CONCURRENT", default_max_concurrent(), 1)

    api_key = resolve_fish_key()
    if not api_key:
        raise UsageError(
            "FISH_AUDIO_API_KEY: NOT SET. Set it in a client secret store or export it "
            "before calling this script. Nothing was sent to Fish Audio and nothing was billed."
        )
    log("FISH_AUDIO_API_KEY: SET")

    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise UsageError("%s not installed" % tool)
    if not _sibling("podcast_state.py").is_file():
        raise UsageError("podcast_state.py is missing from the scripts folder")

    db_path = resolve_db_path(args.db_path)
    if args.db_path:
        os.environ["PODCAST_DB_PATH"] = db_path
    state_dir = resolve_state_dir(args.state_dir)
    if args.state_dir:
        os.environ["PODCAST_ENGINE_STATE_DIR"] = state_dir

    output_path = resolve_output_path(args.output_mp3, args.client_name, args.episode_title)
    work_dir = tempfile.mkdtemp(prefix="podcast-multi-tts-")
    try:
        run = MultiVoiceRun({
            "dialogue_path": dialogue_path,
            "host_ref": host_ref,
            "job_id": job_id,
            "output_path": output_path,
            "state_dir": state_dir,
            "db_path": db_path,
            "model": model,
            "api_key": api_key,
            "per_byte": per_byte,
            "per_million": per_million,
            "rate_source": rate_source,
            "lufs_target": lufs_target,
            "min_duration": min_duration,
            "bitrate": bitrate,
            "max_tries": max_tries,
            "max_concurrent": max_concurrent,
            "work_dir": work_dir,
        })

        def _handle_signal(signum, frame):
            run.cancel.set()
            run.stop.set()

        for name in ("SIGINT", "SIGTERM"):
            if hasattr(signal, name):
                try:
                    signal.signal(getattr(signal, name), _handle_signal)
                except (ValueError, OSError):
                    pass
        return run.run()
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return execute(args)
    except UsageError as exc:
        err(str(exc))
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
