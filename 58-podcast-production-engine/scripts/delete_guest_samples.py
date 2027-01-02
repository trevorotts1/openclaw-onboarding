#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: GUEST RECORDING CLEAN-UP (F31)
# -----------------------------------------------------------------------------
# A guest's recording is kept for a short, stated time, and a stalled job must
# never turn into permanent storage. No guest voice model is ever saved, so the
# only things to remove are the recording and its copies.
#
# Modes:
#   (no flag)                  first pass only: for each sample used by an
#                              episode Podbean has published, set
#                              first_published_at and expires_at
#   --due                      first pass, then delete every due sample, retry
#                              failed deletes and early-delete unused samples
#   --request --contact-id ID [--sample-id SID]
#                              a guest's removal request: revoke the permission
#                              at once, set the delete due time, hold and
#                              release queued jobs, throw away a late voice
#                              take, print a receipt with the due time. With
#                              --sample-id only that one recording (and its
#                              permission) is removed; without it every
#                              recording for the contact is removed.
#
# Numbers come from config/voice-rules.json (F22); none is typed here. Every
# state write goes through podcast_state.py (the sole state writer). The cloud
# clip is removed by guest_sample_store.py delete. An escalation opens a case
# through journey.py case open. The host's saved voice and published Podbean
# episodes are never touched. Stdlib only. Refuses to run as root.
# =============================================================================
"""Guest recording clean-up for the Podcast Production Engine (SPEC F31)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_ROOT = 3
EXIT_CONFIG = 4

DEFAULT_DB_REL = os.path.join(".openclaw", "podcast-engine", "podcast-engine.db")

# The places a guest recording can live. Each place has its own proof line in
# podcast_voice_samples.delete_proof: {"ok": bool, "at": iso, "detail": text}.
PLACES = ("source_clip", "transcript", "converted_clip", "rendered_turns", "temp_upload")

# Card step 4: a delete still not done this long before its deadline opens an
# escalated case. Feature-card value; the timing table has no row for it.
ESCALATE_BEFORE_HOURS = 2

# Fixed names from the wave 4 table in the SPEC.
TEMP_DIR_NAME = "guest-voice-tmp"          # guest-voice-tmp/<invitation_id>/ beside the job database
CONVERTED_DIR_NAME = "guest-voice-converted"
COMPLETION_KEY = "completion_note"
HOST_ROLE = "host"
DELETED_STATE = "deleted"
DELETE_REQUESTED_STATE = "delete_requested"
EXPIRED_STATE = "expired"
STORED_STATE = "stored"


class ConfigError(Exception):
    pass


class StateReadError(Exception):
    pass


# ---------------------------------------------------------------------------
# paths and small helpers
# ---------------------------------------------------------------------------
def _script_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _skill_root():
    return os.path.dirname(_script_dir())


def _config_path():
    return os.path.join(_skill_root(), "config", "voice-rules.json")


def _resolve_db_path(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_DB_PATH")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), DEFAULT_DB_REL)


def _resolve_state_dir(explicit=None):
    if explicit:
        return os.path.abspath(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.expanduser("~"), ".openclaw", "podcast-engine", "state")


def _now_dt():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(value):
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    iso_text = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(iso_text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _short(text, max_chars=200):
    s = " ".join(str(text or "").split())
    if len(s) > max_chars:
        s = s[: max_chars - 3].rstrip() + "..."
    return s


# ---------------------------------------------------------------------------
# numbers: config/voice-rules.json only (F22)
# ---------------------------------------------------------------------------
def _load_voice_rules():
    path = _config_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ConfigError("voice-rules.json unreadable: %s" % exc)
    block = None
    if isinstance(data, dict):
        pe = data.get("podcast_engine")
        if isinstance(pe, dict) and isinstance(pe.get("voice_rules"), dict):
            block = pe["voice_rules"]
        elif isinstance(data.get("voice_rules"), dict):
            block = data["voice_rules"]
    if not isinstance(block, dict):
        raise ConfigError("voice-rules.json lacks podcast_engine.voice_rules")
    return block


def _rule_number(block, key, label):
    value = block.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError("voice-rules.json lacks numeric %s (%s)" % (key, label))
    return float(value)


def _voice_rule_numbers():
    block = _load_voice_rules()
    return {
        "keep_days_after_publish": _rule_number(
            block, "sample_keep_after_first_publish_days",
            "days a guest recording is kept after first publication"),
        "unpublished_days": _rule_number(
            block, "sample_keep_never_published_days",
            "days a never published recording is kept after upload"),
        "removal_hours": _rule_number(
            block, "removal_request_delete_within_hours",
            "hours allowed to delete after a removal request"),
    }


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


def _table_names(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {r["name"] for r in rows}


def _load_state(db_path):
    """Read the tables the clean-up needs. A missing database or missing wave 4
    tables is an empty state, not an error: nothing can be due yet."""
    state = {"samples": [], "speakers": [], "permissions": {}, "uses": [],
             "jobs": {}, "invitations": [], "groups": {}}
    conn = _connect_ro(db_path)
    if conn is None:
        return state
    try:
        tables = _table_names(conn)
        if "podcast_voice_samples" in tables:
            state["samples"] = [dict(r) for r in conn.execute(
                "SELECT * FROM podcast_voice_samples ORDER BY uploaded_at, sample_id").fetchall()]
        if "podcast_speakers" in tables:
            state["speakers"] = [dict(r) for r in conn.execute(
                "SELECT * FROM podcast_speakers ORDER BY job_id, speaker_index").fetchall()]
        if "podcast_voice_permissions" in tables:
            for r in conn.execute("SELECT * FROM podcast_voice_permissions").fetchall():
                state["permissions"][r["permission_id"]] = dict(r)
        if "podcast_permission_uses" in tables:
            state["uses"] = [dict(r) for r in conn.execute(
                "SELECT * FROM podcast_permission_uses ORDER BY at, use_id").fetchall()]
        if "podcast_jobs" in tables:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(podcast_jobs)").fetchall()}
            wanted = [c for c in ("job_id", "client_id", "show_name", "status",
                                  "publish_timestamp", "completed_at", "podbean_permalink")
                      if c in cols]
            for r in conn.execute(
                    "SELECT %s FROM podcast_jobs" % ", ".join(wanted)).fetchall():
                state["jobs"][r["job_id"]] = dict(r)
        if "podcast_invitations" in tables:
            state["invitations"] = [dict(r) for r in conn.execute(
                "SELECT * FROM podcast_invitations").fetchall()]
        if "podcast_groups" in tables:
            for r in conn.execute("SELECT * FROM podcast_groups").fetchall():
                state["groups"][r["job_id"]] = dict(r)
    except sqlite3.Error as exc:
        raise StateReadError("state database unreadable: %s" % exc)
    finally:
        conn.close()
    return state


# ---------------------------------------------------------------------------
# run the sibling scripts (podcast_state.py, guest_sample_store.py, journey.py)
# ---------------------------------------------------------------------------
def _run_script(script_name, args, timeout=120):
    path = os.path.join(_script_dir(), script_name)
    if not os.path.isfile(path):
        return 127, None, "%s is missing" % script_name
    try:
        proc = subprocess.run([sys.executable, path] + list(args),
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, None, "%s timed out" % script_name
    except OSError as exc:
        return 126, None, "%s could not start: %s" % (script_name, exc)
    payload = None
    text = (proc.stdout or "").strip()
    if text:
        try:
            payload = json.loads(text.splitlines()[-1])
        except ValueError:
            payload = None
    detail = ""
    if proc.returncode != 0:
        lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
        detail = lines[-1] if lines else "exit %d" % proc.returncode
    return proc.returncode, payload, detail


def _state_call(args):
    return _run_script("podcast_state.py", ["--json"] + list(args))


# ---------------------------------------------------------------------------
# speaker and job helpers; the host guard lives here
# ---------------------------------------------------------------------------
def _is_host_speaker(speaker):
    """Host guard: the host keeps one saved Fish Audio voice and is never a
    guest sample. Skip every host speaker row (role host, or speaker 0)."""
    if (speaker.get("role") or "").strip().lower() == HOST_ROLE:
        return True
    idx = speaker.get("speaker_index")
    try:
        return idx is not None and int(idx) == 0
    except (TypeError, ValueError):
        return False


def _host_bound(sample_id, speakers):
    """True when the host row references this sample: never touch the host."""
    return any(sp.get("sample_id") == sample_id and _is_host_speaker(sp)
               for sp in speakers)


def _guest_uses(sample_id, speakers):
    return [sp for sp in speakers
            if sp.get("sample_id") == sample_id and not _is_host_speaker(sp)]


def _speaker_included(speaker):
    value = speaker.get("included")
    if value is None:
        return True
    try:
        return int(value) != 0
    except (TypeError, ValueError):
        return bool(value)


def _left_out_of_roundtable(speaker, state):
    """True when a Roundtable took its cast and left this guest out, or the
    group closed without a recording."""
    group = state["groups"].get(speaker.get("job_id"))
    if not group:
        return False
    cast_frozen = bool((group.get("cast_frozen_at") or "").strip())
    if cast_frozen and not _speaker_included(speaker):
        return True
    if (group.get("state") or "") == "closed" and not cast_frozen:
        return True
    return False


def _approved_use(speaker, state):
    """An approved episode still uses the sample: the job is not cancelled
    (failed) and the guest was not left out of the cast."""
    job = state["jobs"].get(speaker.get("job_id"))
    if not job:
        return False
    if (job.get("status") or "") == "failed":
        return False
    if _left_out_of_roundtable(speaker, state):
        return False
    return True


def _is_published_job(job, now_dt=None):
    """True only when the episode is really live: the recorded Podbean episode
    link (podbean_permalink) AND a confirmed publish_timestamp at or before
    now. A time without the episode link (a planned release whose publish
    never happened) is not live, and a future scheduled time is not live yet."""
    if not job or not (job.get("podbean_permalink") or "").strip():
        return False
    now_dt = now_dt or _now_dt()
    ts = _parse_ts(job.get("publish_timestamp"))
    return ts is not None and ts <= now_dt


def _publish_time(job, now_dt=None):
    """The real publish time: the confirmed publish_timestamp, only when the
    episode link is recorded too and the time is at or before now. Never
    completed_at and never a future scheduled date."""
    if not _is_published_job(job, now_dt):
        return None
    return _parse_ts(job.get("publish_timestamp"))


def _deadline(sample, rules=None):
    """When the sample must be gone: expires_at or delete_due_at, whichever is
    sooner. If neither is set, the dates come from voice-rules.json: N days
    after the first publication, or N days after upload when never published."""
    values = []
    for key in ("expires_at", "delete_due_at"):
        dt = _parse_ts(sample.get(key))
        if dt is not None:
            values.append(dt)
    if not values and rules:
        first_pub = _parse_ts(sample.get("first_published_at"))
        uploaded = _parse_ts(sample.get("uploaded_at"))
        if first_pub is not None:
            values.append(first_pub + timedelta(days=rules["keep_days_after_publish"]))
        elif uploaded is not None:
            values.append(uploaded + timedelta(days=rules["unpublished_days"]))
    return min(values) if values else None


def _parse_proof(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    return {}


def _place_ok(proof, place):
    return isinstance(proof.get(place), dict) and proof[place].get("ok") is True


def _unfinished_places(sample):
    """Places without an ok proof line yet. A sample is finished only when
    every place has its own ok proof."""
    proof = _parse_proof(sample.get("delete_proof"))
    return [p for p in PLACES if not _place_ok(proof, p)]


def _delete_finished(sample):
    return not _unfinished_places(sample)


def _delete_retry_needed(sample):
    """A delete was attempted and some place still has no ok proof. The sample
    is tried again on the next run even after the source clip is gone."""
    proof = _parse_proof(sample.get("delete_proof"))
    attempted = any(isinstance(proof.get(p), dict) for p in PLACES)
    return attempted and not _delete_finished(sample)


# ---------------------------------------------------------------------------
# first pass: record first_published_at and expires_at from the real publish time
# ---------------------------------------------------------------------------
def _first_pass(state, now_dt=None):
    now_dt = now_dt or _now_dt()
    updated = []
    errors = []
    for sample in state["samples"]:
        sid = sample["sample_id"]
        if (sample.get("first_published_at") or "").strip():
            continue
        if sample.get("state") == DELETED_STATE:
            continue
        if _host_bound(sid, state["speakers"]):
            continue
        times = []
        for sp in _guest_uses(sid, state["speakers"]):
            if _left_out_of_roundtable(sp, state):
                continue
            job = state["jobs"].get(sp.get("job_id"))
            if _is_published_job(job, now_dt):
                dt = _publish_time(job, now_dt)
                if dt is not None:
                    times.append(dt)
        if not times:
            continue
        first = min(times)
        # podcast_state.py sample set sets first_published_at once and moves
        # expires_at to N days after it, reading N from voice-rules.json.
        rc, payload, detail = _state_call(
            ["sample", "set", "--sample-id", sid,
             "--first-published-at", _iso(first)])
        if rc == 0:
            sample["first_published_at"] = payload.get("first_published_at") if isinstance(payload, dict) else _iso(first)
            if isinstance(payload, dict) and payload.get("expires_at"):
                sample["expires_at"] = payload["expires_at"]
            updated.append({
                "sample_id": sid,
                "first_published_at": sample.get("first_published_at"),
                "expires_at": sample.get("expires_at"),
            })
        else:
            errors.append({"sample_id": sid, "detail": _short(detail or "sample set failed")})
    return {"updated": updated, "errors": errors}


# ---------------------------------------------------------------------------
# deletion: every place a recording can live, each with its own proof line
# ---------------------------------------------------------------------------
def _contained(path, root):
    if not root:
        return False
    real_root = os.path.realpath(root)
    real = os.path.realpath(path)
    return real == real_root or real.startswith(real_root + os.sep)


def _temp_root(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), TEMP_DIR_NAME)


def _sample_invitation_ids(sample, state):
    """The sample's own invitations: every invitation of the job whose guest
    speaker row carries this sample for the same contact."""
    job_ids = {sp.get("job_id")
               for sp in _guest_uses(sample.get("sample_id"), state["speakers"])
               if sp.get("job_id")}
    return {i.get("invitation_id") for i in state["invitations"]
            if i.get("invitation_id") and i.get("job_id") in job_ids
            and i.get("contact_id") == sample.get("contact_id")}


def _sample_temp_dirs(sample, state, db_path):
    """Temp upload folders for this sample's own invitations in guest-voice-tmp/:
    matched by invitation id, or by the sha256 in its meta.json. A folder whose
    meta sha256 names a different take than this sample is never touched."""
    root = _temp_root(db_path)
    if not os.path.isdir(root):
        return []
    inv_ids = _sample_invitation_ids(sample, state)
    sha = (sample.get("sha256") or "").strip().lower()
    found = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    for name in names:
        path = os.path.join(root, name)
        if not os.path.isdir(path) or not _contained(path, root):
            continue
        meta = _read_json(os.path.join(path, "meta.json"))
        meta_sha = ""
        meta_inv = ""
        if isinstance(meta, dict):
            meta_sha = str(meta.get("sha256") or "").strip().lower()
            meta_inv = str(meta.get("invitation_id") or "").strip()
        if sha and meta_sha and meta_sha != sha:
            # The meta sha256 ties the folder to ONE take, never a newer upload.
            continue
        if sha and meta_sha == sha:
            found.append(path)
        elif name in inv_ids or (meta_inv and meta_inv in inv_ids):
            found.append(path)
    return found


def _converted_candidates(sample, state, db_path, state_dir, temp_dirs):
    """Any converted clip left for this sample: converted files inside a temp
    upload folder, a guest-voice-converted/<invitation_id> folder beside the
    job database, or a *converted* file in a job folder."""
    paths = []
    temp_root = _temp_root(db_path)
    for d in temp_dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            names = []
        for name in names:
            if "convert" not in name.lower():
                continue
            p = os.path.join(d, name)
            if _contained(p, temp_root):
                paths.append(p)
    db_dir = os.path.dirname(os.path.abspath(db_path))
    inv_ids = _sample_invitation_ids(sample, state)
    if _newer_stored_sample(sample, state["samples"]) is None:
        for inv in inv_ids:
            cand = os.path.join(db_dir, CONVERTED_DIR_NAME, inv)
            if os.path.exists(cand) and _contained(cand, db_dir):
                paths.append(cand)
    if state_dir:
        for sp in _guest_uses(sample["sample_id"], state["speakers"]):
            job_dir = os.path.join(state_dir, "jobs", sp.get("job_id") or "")
            if not os.path.isdir(job_dir):
                continue
            try:
                names = sorted(os.listdir(job_dir))
            except OSError:
                names = []
            for name in names:
                if "convert" in name.lower():
                    p = os.path.join(job_dir, name)
                    if _contained(p, state_dir):
                        paths.append(p)
    return paths


def _rendered_turn_candidates(sample, state, state_dir):
    """Rendered turns kept for jobs that used this sample: turn-*.wav files in
    <state_dir>/jobs/<job_id>/turns/ (multi_voice_tts.py keeps them when a
    guest sample problem stopped the render)."""
    if not state_dir:
        return []
    paths = []
    for sp in _guest_uses(sample["sample_id"], state["speakers"]):
        job_id = sp.get("job_id") or ""
        if not job_id:
            continue
        turns_dir = os.path.join(state_dir, "jobs", job_id, "turns")
        if not os.path.isdir(turns_dir) or not _contained(turns_dir, state_dir):
            continue
        try:
            names = sorted(os.listdir(turns_dir))
        except OSError:
            names = []
        for name in names:
            if not name.startswith("turn-") or not name.lower().endswith(".wav"):
                continue
            path = os.path.join(turns_dir, name)
            if _contained(path, state_dir):
                paths.append(path)
    return paths


def _temp_dirs_for_invitations(inv_ids, db_path):
    """Temp upload folders in guest-voice-tmp/ for the given invitation ids:
    matched by the invitation id in meta.json or by the folder name."""
    root = _temp_root(db_path)
    if not os.path.isdir(root) or not inv_ids:
        return []
    found = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    for name in names:
        path = os.path.join(root, name)
        if not os.path.isdir(path) or not _contained(path, root):
            continue
        meta = _read_json(os.path.join(path, "meta.json"))
        meta_inv = ""
        if isinstance(meta, dict):
            meta_inv = str(meta.get("invitation_id") or "").strip()
        if meta_inv:
            if meta_inv in inv_ids:
                found.append(path)
        elif name in inv_ids:
            found.append(path)
    return found


def _contact_temp_dirs(contact_id, state, db_path):
    """Temp upload folders for a contact's invitations in guest-voice-tmp/,
    including a clip that never reached a sample row."""
    inv_ids = {i.get("invitation_id") for i in state["invitations"]
               if i.get("invitation_id") and i.get("contact_id") == contact_id}
    return _temp_dirs_for_invitations(inv_ids, db_path)


def _remove_path_under(path, roots):
    """Remove one file or folder only when it is inside a known root. Never a
    loose path, never a symlink escape."""
    if not any(_contained(path, r) for r in roots if r):
        return False
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            if os.path.realpath(path) in {os.path.realpath(r) for r in roots if r}:
                return False
            shutil.rmtree(path)
        else:
            os.unlink(path)
        return True
    except OSError:
        return False


def _delete_source_clip(sample, now_dt):
    stamp = _iso(now_dt)
    if not (sample.get("file_ref") or "").strip() and not (sample.get("store") or "").strip():
        return {"ok": True, "at": stamp, "detail": "no stored clip"}
    rc, payload, detail = _run_script(
        "guest_sample_store.py", ["delete", "--sample-id", sample["sample_id"]])
    ok = rc == 0
    if ok and isinstance(payload, dict):
        if payload.get("ok") is False:
            ok = False
        for key in ("deleted", "removed", "gone"):
            if key in payload and payload[key] is False:
                ok = False
    if ok:
        return {"ok": True, "at": stamp, "detail": "source clip deleted"}
    reason = detail
    if not reason and isinstance(payload, dict):
        reason = str(payload.get("reason") or payload.get("detail") or "")
    return {"ok": False, "at": stamp,
            "detail": _short(reason or "guest_sample_store delete failed")}


def _delete_transcript(sample, now_dt):
    stamp = _iso(now_dt)
    if not (sample.get("transcript") or "").strip():
        return {"ok": True, "at": stamp, "detail": "no saved transcript"}
    # An empty --transcript clears the column to NULL in podcast_state.py.
    rc, payload, detail = _state_call(
        ["sample", "set", "--sample-id", sample["sample_id"], "--transcript", ""])
    if rc == 0:
        return {"ok": True, "at": stamp, "detail": "transcript cleared"}
    return {"ok": False, "at": stamp,
            "detail": _short(detail or "transcript clear failed")}


def _delete_converted_clips(sample, state, db_path, state_dir, temp_dirs, now_dt):
    stamp = _iso(now_dt)
    targets = _converted_candidates(sample, state, db_path, state_dir, temp_dirs)
    if not targets:
        return {"ok": True, "at": stamp, "detail": "none found"}
    db_dir = os.path.dirname(os.path.abspath(db_path))
    roots = (db_dir, state_dir, _temp_root(db_path))
    removed, failed = 0, 0
    for path in targets:
        if _remove_path_under(path, roots):
            removed += 1
        else:
            failed += 1
    ok = failed == 0
    detail = "removed %d converted clip(s)" % removed
    if failed:
        detail += ", %d failed" % failed
    return {"ok": ok, "at": stamp, "detail": detail}


def _delete_rendered_turns(sample, state, state_dir, now_dt):
    stamp = _iso(now_dt)
    targets = _rendered_turn_candidates(sample, state, state_dir)
    if not targets:
        return {"ok": True, "at": stamp, "detail": "none found"}
    removed, failed = 0, 0
    turns_dirs = set()
    for path in targets:
        if _remove_path_under(path, (state_dir,)):
            removed += 1
            turns_dirs.add(os.path.dirname(path))
        else:
            failed += 1
    for turns_dir in turns_dirs:
        try:
            if os.path.isdir(turns_dir) and not os.listdir(turns_dir):
                os.rmdir(turns_dir)
        except OSError:
            pass
    ok = failed == 0
    detail = "removed %d rendered turn(s)" % removed
    if failed:
        detail += ", %d failed" % failed
    return {"ok": ok, "at": stamp, "detail": detail}


def _delete_temp_uploads(sample, state, db_path, temp_dirs, now_dt):
    stamp = _iso(now_dt)
    if not temp_dirs:
        return {"ok": True, "at": stamp, "detail": "none found"}
    temp_root = _temp_root(db_path)
    removed, failed = 0, 0
    for path in temp_dirs:
        if _remove_path_under(path, (temp_root,)):
            removed += 1
        else:
            failed += 1
    ok = failed == 0
    detail = "removed %d temp upload folder(s)" % removed
    if failed:
        detail += ", %d failed" % failed
    return {"ok": ok, "at": stamp, "detail": detail}


def _delete_sample(sample, state, db_path, state_dir, now_dt, rules):
    """Remove every place and save the result and the time of each place in the
    sample's delete_proof. A place already ok is not touched again, so a failed
    delete is retried on the next run."""
    sid = sample["sample_id"]
    proof = _parse_proof(sample.get("delete_proof"))
    temp_dirs = _sample_temp_dirs(sample, state, db_path)
    if not _place_ok(proof, "source_clip"):
        proof["source_clip"] = _delete_source_clip(sample, now_dt)
    if not _place_ok(proof, "transcript"):
        proof["transcript"] = _delete_transcript(sample, now_dt)
    if not _place_ok(proof, "converted_clip"):
        proof["converted_clip"] = _delete_converted_clips(
            sample, state, db_path, state_dir, temp_dirs, now_dt)
    if not _place_ok(proof, "rendered_turns"):
        proof["rendered_turns"] = _delete_rendered_turns(
            sample, state, state_dir, now_dt)
    if not _place_ok(proof, "temp_upload"):
        proof["temp_upload"] = _delete_temp_uploads(sample, state, db_path, temp_dirs, now_dt)

    all_ok = all(_place_ok(proof, p) for p in PLACES)
    stamp = _iso(now_dt)
    args = ["sample", "set", "--sample-id", sid]
    if all_ok:
        note = "Deleted on %s" % stamp
        proof[COMPLETION_KEY] = {"text": note, "at": stamp}
        proof["record"] = {
            "sample_id": sid,
            "permission_id": sample.get("permission_id"),
            "contact_id": sample.get("contact_id"),
            "deleted_at": stamp,
        }
        args += ["--state", DELETED_STATE, "--deleted-at", stamp]
    else:
        deadline = _deadline(sample, rules)
        if sample.get("state") == STORED_STATE and deadline is not None and now_dt >= deadline:
            args += ["--state", EXPIRED_STATE]
    args += ["--delete-proof", json.dumps(proof, ensure_ascii=False, sort_keys=True)]
    rc, payload, detail = _state_call(args)
    out = {
        "sample_id": sid,
        "deleted": all_ok,
        "places": {p: proof.get(p) for p in PLACES},
        "state_saved": rc == 0,
    }
    if all_ok and isinstance(payload, dict) and payload.get("deleted_at"):
        out["deleted_at"] = payload["deleted_at"]
    if rc != 0:
        out["error"] = _short(detail or "sample set failed")
    return out


# ---------------------------------------------------------------------------
# --due: which samples are due, delete them, escalate what stays undone
# ---------------------------------------------------------------------------
def _newer_stored_sample(sample, samples):
    """A later recording on the same permission is safely stored: the older take
    is a rejected take."""
    uploaded = _parse_ts(sample.get("uploaded_at"))
    newer = None
    for other in samples:
        if other.get("sample_id") == sample.get("sample_id"):
            continue
        if other.get("permission_id") != sample.get("permission_id"):
            continue
        if other.get("state") != STORED_STATE:
            continue
        other_up = _parse_ts(other.get("uploaded_at"))
        if other_up is None:
            continue
        if uploaded is not None and other_up <= uploaded:
            continue
        if newer is None or other_up > newer:
            newer = other_up
    return newer


def _due_reasons(sample, state, now_dt, rules):
    """Every reason this sample is due for deletion right now."""
    sid = sample["sample_id"]
    reasons = []
    deadline = _deadline(sample, rules)
    if deadline is not None and now_dt >= deadline:
        reasons.append("deadline_passed")
    perm = state["permissions"].get(sample.get("permission_id")) or {}
    if perm.get("state") == "revoked" or perm.get("revoked_at"):
        # A removal request revokes the permission at once; also throws away a
        # voice take that comes back after the request.
        reasons.append("permission_revoked")
    if _delete_retry_needed(sample):
        # A place failed or has no proof from an earlier attempt (the source
        # clip may already be gone): try the sample again on this run.
        reasons.append("delete_incomplete")
    uses = _guest_uses(sid, state["speakers"])
    early = []
    if _newer_stored_sample(sample, state["samples"]) is not None:
        early.append("rejected_take")
    if uses and not any(_approved_use(sp, state) for sp in uses):
        early.append("unused_sample")
    if early and any(_approved_use(sp, state) for sp in uses):
        # Another approved episode still uses the sample: keep it until its own
        # deadline or an earlier removal request.
        early = []
    reasons.extend(early)
    return reasons


def _run_due(state, rules, db_path, state_dir, now_dt):
    deleted, failed, skipped_host = [], [], []
    for sample in state["samples"]:
        sid = sample["sample_id"]
        if sample.get("state") == DELETED_STATE and _delete_finished(sample):
            continue
        if _host_bound(sid, state["speakers"]):
            skipped_host.append(sid)
            continue
        reasons = _due_reasons(sample, state, now_dt, rules)
        if not reasons:
            continue
        outcome = _delete_sample(sample, state, db_path, state_dir, now_dt, rules)
        outcome["reasons"] = reasons
        if outcome.get("deleted"):
            deleted.append(outcome)
        else:
            failed.append(outcome)
    escalated = _escalate(db_path, now_dt, rules)
    return {"deleted": deleted, "failed": failed, "escalated": escalated,
            "skipped_host": skipped_host}


def _escalate(db_path, now_dt, rules):
    """When a delete is still not done 2 hours before its deadline (a place in
    delete_proof has no ok line after a delete was attempted), open a case
    marked as escalated."""
    state = _load_state(db_path)
    opened = []
    for sample in state["samples"]:
        sid = sample["sample_id"]
        if sample.get("state") == DELETED_STATE and _delete_finished(sample):
            continue
        if _host_bound(sid, state["speakers"]):
            continue
        if not _delete_retry_needed(sample):
            continue
        failed_places = _unfinished_places(sample)
        deadline = _deadline(sample, rules)
        if deadline is None:
            continue
        if now_dt < deadline - timedelta(hours=ESCALATE_BEFORE_HOURS):
            continue
        perm = state["permissions"].get(sample.get("permission_id")) or {}
        evidence = json.dumps({
            "escalated": True,
            "kind": "voice_delete_overdue",
            "sample_id": sid,
            "deadline": _iso(deadline),
            "failed_places": failed_places,
            "message": "Guest recording delete is still not done 2 hours before its deadline.",
        }, ensure_ascii=False, sort_keys=True)
        args = ["case", "open", "--kind", "voice_delete_overdue", "--owner", "operator",
                "--evidence", evidence]
        for sp in _guest_uses(sid, state["speakers"]):
            if sp.get("job_id"):
                args += ["--job-id", sp["job_id"]]
                break
        if sample.get("contact_id"):
            args += ["--contact-id", sample["contact_id"]]
        if perm.get("client_id"):
            args += ["--client-id", perm["client_id"]]
        if perm.get("show_name"):
            args += ["--show-name", perm["show_name"]]
        rc, payload, detail = _run_script("journey.py", args)
        item = {"sample_id": sid, "deadline": _iso(deadline), "failed_places": failed_places,
                "case_opened": rc == 0}
        if rc == 0 and isinstance(payload, dict):
            item["case_id"] = payload.get("case_id")
            item["case_created"] = payload.get("created")
        else:
            item["detail"] = _short(detail or "journey.py case open failed")
        opened.append(item)
    return opened


# ---------------------------------------------------------------------------
# --request: a guest's removal request
# ---------------------------------------------------------------------------
def _request_deadline(sample, rules, now_dt):
    """24 hours from now, or the existing deadline if that comes first."""
    candidates = [now_dt + timedelta(hours=rules["removal_hours"])]
    existing = _deadline(sample, rules)
    if existing is not None:
        candidates.append(existing)
    return min(candidates)


def _run_request(contact_id, state, rules, db_path, state_dir, now_dt, sample_id=None):
    scoped_sample_id = (sample_id or "").strip() or None
    if scoped_sample_id:
        target_samples = [s for s in state["samples"]
                          if s.get("sample_id") == scoped_sample_id
                          and s.get("contact_id") == contact_id]
        if not target_samples:
            return {
                "ok": True, "mode": "request", "contact_id": contact_id,
                "requested_at": _iso(now_dt),
                "receipt": {
                    "due_at": None,
                    "message": "No guest recording is on file for this contact.",
                    "samples": [], "permissions_revoked": [],
                    "jobs_held": [], "reservations_released": [],
                },
            }
        permission_ids = {s["permission_id"] for s in target_samples
                          if s.get("permission_id")}
    else:
        permission_ids = {p["permission_id"] for p in state["permissions"].values()
                          if p.get("contact_id") == contact_id}
    revoked = []
    for perm in state["permissions"].values():
        if perm.get("contact_id") != contact_id:
            continue
        if perm["permission_id"] not in permission_ids:
            continue
        pid = perm["permission_id"]
        if perm.get("state") == "revoked" or perm.get("revoked_at"):
            revoked.append({"permission_id": pid, "changed": False, "state": "revoked"})
            continue
        # Revoke first, at once: new uses and retries are refused from now on.
        rc, payload, detail = _state_call(["permission", "revoke", "--permission-id", pid])
        revoked.append({
            "permission_id": pid,
            "changed": bool(payload.get("changed")) if (rc == 0 and isinstance(payload, dict)) else False,
            "ok": rc == 0,
        })
        if rc == 0 and isinstance(payload, dict):
            perm["state"] = payload.get("state") or "revoked"
            perm["revoked_at"] = payload.get("revoked_at")

    # A sample is finished only when every place has its ok proof, so a row
    # already marked deleted but still missing a place stays on the request.
    if scoped_sample_id:
        samples = [s for s in target_samples if not _delete_finished(s)]
    else:
        samples = [s for s in state["samples"]
                   if s.get("contact_id") == contact_id and not _delete_finished(s)]

    # Temp upload folders this request covers, gathered before any sample
    # deletion removes its own: a request with --sample-id covers only the
    # folders of that sample's own invitation; a contact-wide request covers
    # every folder of the contact, including a clip with no sample row (Drive
    # failed or upload never finished). The receipt lists exactly what went.
    if scoped_sample_id:
        temp_paths = []
    else:
        temp_paths = list(_contact_temp_dirs(contact_id, state, db_path))
    for sample in (target_samples if scoped_sample_id else samples):
        for path in _sample_temp_dirs(sample, state, db_path):
            if path not in temp_paths:
                temp_paths.append(path)

    # Hold any queued job that was going to use the sample and release its
    # reservation.
    held, released = [], []
    for use in state["uses"]:
        if use.get("state") != "reserved" or use.get("permission_id") not in permission_ids:
            continue
        job_id = use.get("job_id")
        pid = use.get("permission_id")
        grc, gpayload, gdetail = _state_call(
            ["gate", "set", "--job-id", job_id, "--gate", "waiting_review"])
        held.append({"job_id": job_id, "ok": grc == 0,
                     "detail": _short(gdetail) if grc != 0 else "gate waiting_review"})
        rrc, rpayload, rdetail = _state_call(
            ["permission", "release", "--permission-id", pid, "--job-id", job_id])
        released.append({"job_id": job_id, "permission_id": pid, "ok": rrc == 0,
                         "detail": _short(rdetail) if rrc != 0 else "reservation released"})

    sample_receipts = []
    due_times = []
    for sample in samples:
        sid = sample["sample_id"]
        if _host_bound(sid, state["speakers"]):
            continue
        due = _request_deadline(sample, rules, now_dt)
        due_times.append(due)
        rc, payload, detail = _state_call([
            "sample", "set", "--sample-id", sid,
            "--state", DELETE_REQUESTED_STATE,
            "--delete-due-at", _iso(due)])
        if isinstance(payload, dict):
            sample["state"] = payload.get("state") or DELETE_REQUESTED_STATE
            sample["delete_due_at"] = payload.get("delete_due_at") or _iso(due)
        # Throw away the voice take now: the guest asked for deletion.
        outcome = _delete_sample(sample, state, db_path, state_dir, now_dt, rules)
        sample_receipts.append({
            "sample_id": sid,
            "due_at": _iso(due),
            "due_set": rc == 0,
            "deleted": outcome.get("deleted", False),
            "deleted_at": outcome.get("deleted_at"),
        })

    # Remove what the sample deletions left and list every folder this request
    # removed, each with its own proof line.
    temp_receipts = []
    temp_root = _temp_root(db_path)
    for path in temp_paths:
        ok = True if not os.path.exists(path) else _remove_path_under(path, (temp_root,))
        temp_receipts.append({
            "invitation_id": os.path.basename(path),
            "ok": ok,
            "at": _iso(now_dt),
            "detail": "removed temp upload folder" if ok
                      else "temp upload folder could not be removed",
        })

    due_at = _iso(min(due_times)) if due_times else None
    if due_at:
        message = "Deletion is due by %s" % due_at
    elif temp_receipts:
        message = ("Removed %d temporary upload folder(s) for this contact."
                   % len(temp_receipts))
    else:
        message = "No guest recording is on file for this contact."
    return {
        "ok": True,
        "mode": "request",
        "contact_id": contact_id,
        "requested_at": _iso(now_dt),
        "receipt": {
            "due_at": due_at,
            "message": message,
            "samples": sample_receipts,
            "permissions_revoked": revoked,
            "jobs_held": held,
            "reservations_released": released,
            "temp_uploads": temp_receipts,
        },
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _build_parser():
    parser = argparse.ArgumentParser(
        prog="delete_guest_samples.py",
        description="Guest recording clean-up for the Podcast Production Engine (SPEC F31).")
    parser.add_argument("--due", action="store_true",
                        help="delete every due sample, retry failed deletes, open escalated cases")
    parser.add_argument("--request", action="store_true",
                        help="handle a guest's removal request and print a receipt")
    parser.add_argument("--contact-id", dest="contact_id", default=None)
    parser.add_argument("--sample-id", dest="sample_id", default=None,
                        help="with --request: remove only this one recording")
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    parser.add_argument("--state-dir", default=None,
                        help="override PODCAST_ENGINE_STATE_DIR (job folders)")
    return parser


def main(argv=None):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.stderr.write("refused: delete_guest_samples.py never runs as root\n")
        return EXIT_ROOT
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.due and args.request:
        parser.error("choose one of --due or --request")
    if args.request and not args.contact_id:
        parser.error("--request needs --contact-id")
    if args.sample_id and not args.request:
        parser.error("--sample-id needs --request")
    if not args.due and not args.request and (args.contact_id or args.state_dir):
        parser.error("--contact-id needs --request; --state-dir needs --due or --request")
    try:
        rules = _voice_rule_numbers()
    except ConfigError as exc:
        sys.stderr.write("config error: %s\n" % exc)
        return EXIT_CONFIG
    db_path = _resolve_db_path(args.db_path)
    state_dir = _resolve_state_dir(args.state_dir)
    now_dt = _now_dt()
    try:
        state = _load_state(db_path)
    except StateReadError as exc:
        sys.stderr.write("state error: %s\n" % exc)
        return EXIT_ERROR
    first = _first_pass(state, now_dt)
    if args.request:
        out = _run_request(args.contact_id, state, rules, db_path, state_dir, now_dt,
                           sample_id=args.sample_id)
    elif args.due:
        out = _run_due(state, rules, db_path, state_dir, now_dt)
        out["mode"] = "due"
    else:
        out = {"ok": True, "mode": "first_pass"}
    out["first_pass"] = first
    out["now"] = _iso(now_dt)
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return EXIT_OK if out.get("ok", True) else EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
