#!/usr/bin/env python3
# =============================================================================
# 58-PODCAST-PRODUCTION-ENGINE :: PODCAST-STEP-DRIVER (orchestrator ghost fix)
# -----------------------------------------------------------------------------
# THE DETERMINISTIC STEP DRIVER. Master-plan unit 1.2.1. This file closes the
# "orchestrator ghost": there was no executable that sequenced the 18-step
# pipeline, so a bound department agent improvised from prose and jobs parked
# in `received` forever. This driver is the deterministic replacement.
#
# NO-DAEMON DOCTRINE (binding). This is NOT a controller daemon, NOT a scheduler
# daemon, and NOT a queue poller (webhook-design.md Section 7; SKILL.md
# NO-DAEMON DESIGN). It is a TOOL the podcast department agent calls inside its
# OWN tool-bearing turn: the controllerId runbook invokes
#     python3 scripts/podcast_step_driver.py next --job-id <id>
# and the driver emits the EXACT next command for Steps 2-18. The agent runs
# that command, records the stage change through podcast_state.py advance (the
# SOLE writer), then calls `next` again. No resident process, no cron, no poller.
# The only recurring podcast cron in the design remains the daily smoke test
# (podcast-smoke-test.py via openclaw cron), and this driver never arms one.
#
# WHAT `next` EMITS
#   - DETERMINISTIC steps call the production script DIRECTLY:
#       Step 10  generate_cover.sh
#       Step 11  generate_podcast_audio.sh
#       Step 12  render_documents.py
#       Step 13  render_book_teaser.py
#       Step 14  upload_media.py store
#       Step 15  podbean_publish.sh
#       Step 18  delivery_report.py
#   - CONTENT steps emit the model_router.py route (the model-resolver invocation)
#     the department agent fills with the runbook prompt and runs in its own turn:
#       Steps 2, 4, 5, 6, 7, 8  model_router.py route  (content tier)
#       Step 9  qc-tier1-mechanical.py + model_router.py route (qc_judge tier)
#       Step 17 (personal)  personal_spreadsheet.py append
#   - Steps with no dedicated production script (Step 16 LINK BACK, Step 17
#     interview-mode enroll) emit an explicit deterministic runbook directive.
#
# STEP DETERMINATION. The driver reads the job row through podcast_state.py's
# OWN database (connect + resolve_db_path + FORWARD_ORDER + resolve_preset +
# preset_flags + required outputs gate). It derives the current pipeline step
# from the job's recorded status and the already-recorded output columns, then
# emits the command for the next step the runbook must execute. It NEVER writes
# engine state: podcast_state.py remains the SOLE writer.
#
# VERIFICATION AFTER EACH STEP (1.2.1). The `verify` subcommand runs the
# required-outputs gate for the CURRENT status -> next status transition and
# fails loud (exit 3, the same code podcast_state uses for a blocked
# transition) naming every missing output. The driver also verifies the
# previous command's exit code via the caller (the agent's own turn), and
# `verify` re-checks the required outputs the step was supposed to produce.
#
# SECRECY: like podcast_state.py, nothing secret is ever printed. Commands
# reference credential-bearing environment variables and secret stores by
# LABEL and LOCATION only; values are resolved at execution time by the script
# being called. The driver itself holds no secret value.
#
# USAGE:
#   python3 podcast_step_driver.py next --job-id <id> [--json]
#   python3 podcast_step_driver.py verify --job-id <id> [--json]
#   python3 podcast_step_driver.py list-steps [--job-id <id>]
#   python3 podcast_step_driver.py self-test
#
# PYTHON VERSION (honest, verified). This file itself uses `from __future__
# import annotations`, so its own PEP 604 (`int | None`) annotations are strings
# at runtime and the FILE imports on 3.9+. BUT `next`, `verify`, and
# `list-steps --job-id <id>` all import the sibling podcast_state.py, which has
# NO future-annotations import and writes `str | None` unions that are evaluated
# at def time -- so podcast_state.py, and therefore those three subcommand forms,
# REQUIRE Python 3.10+. Only `--help`, `self-test`, and bare `list-steps` (the
# static step table; no sibling import) run on 3.9. Boxes on 3.9 can list the
# step table and read help but cannot drive a job.
#
# EXIT: 0 ok / 2 usage / 3 blocked transition (missing required outputs)
#       / 4 no such job or writer refused / 1 error.
# =============================================================================
"""Deterministic, no-daemon step driver for the Podcast Production Engine."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# The driver's sibling module podcast_state.py is the engine's SOLE writer and
# the canonical home of the stage taxonomy (FORWARD_ORDER), the preset resolver,
# and the required-outputs gate. This driver READS job state through that module
# (connect / resolve_db_path / resolve_preset / preset_flags /
# missing_required_outputs), exactly like cc_board.py imports FORWARD_ORDER from
# the same module. The driver never writes engine state.
_SCRIPTS_DIR = Path(__file__).resolve().parent
_SKILL_ROOT = _SCRIPTS_DIR.parent

# Imported lazily inside handlers so `--help` and `list-steps` work even on a
# stripped deploy where the sibling state module is absent (mirrors cc_board.py's
# fail-soft import posture). The import is REQUIRED for `next` / `verify`.
_ps = None


def _podcast_state():
    """Import podcast_state once. Raises a typed error if it is missing."""
    global _ps
    if _ps is None:
        sys.path.insert(0, str(_SCRIPTS_DIR))
        try:
            import podcast_state  # noqa: PLC0415
        except Exception as exc:  # noqa: BLE001
            raise StepDriverError(
                "podcast_state.py (the SOLE state writer) is missing from the "
                "build; the step driver cannot read job state. install the "
                "58-podcast-production-engine scripts directory first."
            ) from exc
        _ps = podcast_state
    return _ps


# ---------------------------------------------------------------------------
# Exit codes (mirror podcast_state.py's vocabulary so callers can branch).
# ---------------------------------------------------------------------------
EXIT_OK = 0
EXIT_USAGE = 2
EXIT_TRANSITION = 3
EXIT_REFUSED = 4
EXIT_ERROR = 1


class StepDriverError(Exception):
    """Raised on a driver-level failure (missing state module, missing job)."""


class UsageError(StepDriverError):
    """Raised on bad arguments. Exit code 2."""


class BlockedTransitionError(StepDriverError):
    """Raised when a step's required outputs are not yet recorded. Exit 3."""


# ---------------------------------------------------------------------------
# Step -> status mapping (BINDING, mirrors SKILL.md Step ownership + wiring.json
# kanban stage mapping). The driver reads the job's CURRENT status and the
# outputs already recorded to decide which step the runbook is on.
# ---------------------------------------------------------------------------
STATUS_BY_STEP = {
    1: "received",
    2: "writing",
    3: "researching",
    4: "writing",
    5: "writing",
    6: "writing",
    7: "writing",
    8: "writing",
    9: "in_qc",
    10: "generating_art",
    11: "producing_audio",
    12: "publishing",
    "12.5": "publishing",
    13: "publishing",
    14: "publishing",
    15: "publishing",
    16: "publishing",
    17: "enrolling",
    18: "complete",
}

# Steps in run order per status (wiring.json kanban `steps` arrays).
STEPS_BY_STATUS = {
    "received": [1],
    "researching": [3],
    "writing": [2, 4, 5, 6, 7, 8],
    "in_qc": [9],
    "generating_art": [10],
    "producing_audio": [11],
    "publishing": [12, "12.5", 13, 14, 15, 16],
    "enrolling": [17],
    "complete": [18],
}

# The canonical 18-step names (SKILL.md "The canonical 18-step pipeline").
STEP_NAMES = {
    1: "Ingest",
    2: "Select engines",
    3: "Research assistant stage",
    4: "Size",
    5: "Blueprint",
    6: "Draft",
    7: "Improvement pass",
    8: "Read-aloud pass",
    9: "Quality control (episode gate)",
    10: "Cover art",
    11: "Audio",
    12: "Documents",
    "12.5": "Show notes",
    13: "Book teaser",
    14: "Store media",
    15: "Publish to Podbean",
    16: "Link back",
    17: "Trigger and enroll",
    18: "Deliver",
}

# Steps whose command is a CONTENT step: the driver emits the model_router.py
# route for the tier (content or qc_judge); the department agent fills the
# runbook prompt and executes the route in its OWN tool-bearing turn. Step 2
# (select engines) is deterministic (blend_voice_governance.py) and is NOT
# content; Step 9 QC is both deterministic (Tier-1 mechanical) and content
# (judge tier), so it is listed for the judge-route emission.
CONTENT_STEPS = {3, 4, 5, 6, 7, 8, 9, "12.5"}

# These are executable model-turn instructions, not markers for an operator to
# replace. The tool-bearing department agent supplies the already-persisted
# intake/research artifacts from its job workspace and saves the response as
# local evidence before completing the checkpoint returned by `next --json`.
CONTENT_INSTRUCTIONS = {
    3: "Create a frozen research package. Preserve respondent intent; extract three power statements in their voice, takeaways, findings, and at most three verified case studies. Name sources/tool honestly. Return JSON with research_package and sources only.",
    4: "Choose a seven to fifteen minute runtime at 140 spoken words per minute; default to about ten minutes unless material is thin. Return JSON with runtime_minutes, target_word_count, and rationale. Never pad material.",
    5: "Create the internal blueprint: immutable compelling title, one-sentence thesis, verbatim style signature, arc beats with word budgets summing to target, transparency placement, case-study/power-statement placement, opening and final lines. Return JSON only.",
    6: "Write the complete speakable Final Draft script from the frozen research and approved blueprint. Spell out numbers/symbols; include valid Fish Audio square-bracket delivery tags at pivots. Return the script only.",
    7: "Improve the supplied draft for clarity, disruption, and emotional pull without changing title, thesis, transparency beat, verified facts, or word target. Return the revised script only.",
    8: "Perform a read-aloud pass on the supplied draft. Fix awkward spoken phrasing while preserving title, thesis, facts, transparency, and valid tags. Return the final script only.",
    9: "Perform independent semantic QC: fabrication, mode perspective, pronouns, all ten rubric dimensions at least eight, and targeted repair instructions. Return JSON with pass boolean, rubric, and issues. Do not draft the episode.",
}


# ---------------------------------------------------------------------------
# Script path helpers (relative to this file's directory).
# ---------------------------------------------------------------------------
def _script(*parts: str) -> str:
    return str(_SCRIPTS_DIR.joinpath(*parts))


def _model_router() -> str:
    return _script("model_router.py")


def _state_writer() -> str:
    return _script("podcast_state.py")


def _checkpoint(job_id: str, step) -> dict:
    """Build the durable action claim the registered worker must use.

    The receipt is deliberately stored by podcast_state.py.  This driver only
    hands the worker exact, stable commands; it never becomes a second writer
    or scheduler.  The stable key is safe to reuse after a process crash and is
    also the key that provider-facing scripts must use for their own idempotency.
    """
    label = STEP_NAMES.get(step, "step").lower().replace(" ", "-")
    # Receipt tokens are intentionally opaque and portable across the SQLite
    # writer and provider adapters.  Canonical display names include punctuation
    # (notably Step 9's parenthetical), so normalize rather than emitting an
    # unusable action key.
    label = re.sub(r"[^a-z0-9._:-]+", "-", label).strip("-")
    action = "show-notes" if step == "12.5" else label
    key = "podcast:%s:%s:%s" % (job_id, step, action)
    base = "%s --json receipt" % shlex.quote(_state_writer())
    shared = ("--job-id %s --step %s --action %s --idempotency-key %s" % (
        shlex.quote(job_id), shlex.quote(str(step)), shlex.quote(action),
        shlex.quote(key)))
    return {
        "step": str(step), "action": action, "idempotency_key": key,
        "begin_command": "%s begin %s" % (base, shared),
        "complete_command": "%s complete %s --result-file <local-evidence-file>"
                            % (base, shared),
        "recovery_rule": (
            "begin disposition acquired: execute once; in_progress: do not dispatch "
            "or replay, reconcile provider readback/idempotency evidence then complete; "
            "already_complete: do not dispatch"
        ),
    }


# ---------------------------------------------------------------------------
# Job-state reads (through podcast_state's own database; read-only).
# ---------------------------------------------------------------------------
def _load_job_row(ps, db_path, job_id):
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise StepDriverError(f"no such job_id: {job_id}")
    return dict(row)


def _load_payload(ps, db_path, job_id) -> dict:
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None or not row[0]:
        return {}
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _next_status(ps, status: str):
    try:
        i = ps.FORWARD_ORDER.index(status)
    except ValueError:
        return None
    if i + 1 < len(ps.FORWARD_ORDER):
        return ps.FORWARD_ORDER[i + 1]
    return None


def _resolve_preset(ps, db_path, job_id, row):
    """Resolve the job's preset EXACTLY the way podcast_state.cmd_advance does
    (podcast_state.py:1068): through a LIVE connection, so an explicit in-enum
    preset stored in the intake payload wins over the mode-derived default.
    Passing conn=None here silently dropped the payload preset and mis-gated
    the verify (a season_strategy job in interview mode demanded media outputs
    the writer never required)."""
    conn = ps.connect(db_path)
    try:
        return ps.resolve_preset(conn, job_id, row.get("mode") or "")
    finally:
        conn.close()


def _resolve_preset_flags(ps, db_path, job_id, row) -> dict:
    return ps.preset_flags(_resolve_preset(ps, db_path, job_id, row))


def _artifact_exists(ps, db_path: str, job_id: str, step, kind: str) -> bool:
    conn = ps.connect(db_path)
    try:
        return conn.execute(
            "SELECT 1 FROM podcast_step_artifacts WHERE job_id = ? AND step = ? AND kind = ?",
            (job_id, str(step), kind),
        ).fetchone() is not None
    finally:
        conn.close()


def _receipt_complete(ps, db_path: str, job_id: str, step) -> bool:
    checkpoint = _checkpoint(job_id, step)
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT state FROM podcast_step_receipts WHERE job_id = ? AND step = ? AND action = ?",
            (job_id, str(step), checkpoint["action"]),
        ).fetchone()
        return row is not None and row["state"] == "complete"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# F26: Duo and Roundtable gates, mode module choice and the guest words check
# ---------------------------------------------------------------------------
# A job row's gate pauses it while it waits on a person or a guest. A duo or
# roundtable job waits at waiting_voice until every included guest has a ready
# voice sample, and at waiting_review when the judge finds a guest turn the
# guest's own saved answers do not support. Basic jobs never enter these
# branches: every branch below is behind a product check.
_PRODUCTS_WITH_GUESTS = ("duo", "roundtable")
_PRODUCTS = ("basic",) + _PRODUCTS_WITH_GUESTS
_GATE_NONE = "none"
_GATE_WAITING_VOICE = "waiting_voice"
_GATE_WAITING_REVIEW = "waiting_review"
# The voice sample is still needed up to the end of Step 11. After that the
# sample's normal expiry or deletion never pauses the job again.
_VOICE_GATE_STATUSES = {"received", "researching", "writing", "in_qc",
                        "generating_art", "producing_audio"}
_GUEST_WORDS_REVIEW_EXIT = 6
_GUEST_WORDS_CASE_KIND = "guest_words_review"


def _job_product(row: dict) -> str:
    """The job's product: duo, roundtable, or basic when absent or unknown."""
    product = str((row or {}).get("product") or "basic").strip().lower()
    return product if product in _PRODUCTS else "basic"


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes", "y")


def _load_bands_config() -> dict:
    """config/bands.json (the shared length bands and pacing), or {} when unreadable."""
    try:
        data = json.loads((_SKILL_ROOT / "config" / "bands.json")
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _band_pacing() -> int:
    """The shared words-per-minute pacing target (140 when unreadable)."""
    bands = _load_bands_config().get("bands") or {}
    wpm = (bands.get("words_per_minute_target") or {}).get("exact", 140)
    return int(wpm) if isinstance(wpm, (int, float)) and wpm > 0 else 140


def _length_band_words(product: str, cast_size=None) -> tuple:
    """(min_words, max_words) for a product and cast size from config/bands.json.

    Roundtable is keyed by guest count (cast size is the host plus the guests).
    Basic reads the shared episode word band. Falls back to the shipped values
    only when config/bands.json cannot be read.
    """
    prod = product if product in _PRODUCTS else "basic"
    bands = _load_bands_config()
    wpm = _band_pacing()
    if prod == "basic":
        words = (bands.get("bands") or {}).get("episode_spoken_words") or {}
        lo, hi = words.get("min"), words.get("max")
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            return (int(round(lo)), int(round(hi)))
        return (int(round(7 * wpm)), int(round(15 * wpm)))
    by_product = bands.get("length_bands_by_product") or {}
    if prod == "duo":
        entry = by_product.get("duo") or {}
        lo_minutes, hi_minutes = entry.get("min_minutes", 10), entry.get("max_minutes", 15)
    else:
        rows = (by_product.get("roundtable") or {}).get("by_guests") or []
        chosen = None
        guests = None
        if cast_size is not None:
            try:
                guests = int(cast_size) - 1
            except (TypeError, ValueError):
                guests = None
        if rows and guests is not None:
            for row in rows:
                if row.get("guests_min") <= guests <= row.get("guests_max"):
                    chosen = row
                    break
            if chosen is None:
                chosen = rows[0] if guests < rows[0].get("guests_min", 0) else rows[-1]
        elif rows:
            chosen = rows[0]
        if chosen:
            lo_minutes, hi_minutes = chosen.get("min_minutes", 15), chosen.get("max_minutes", 20)
        else:
            lo_minutes, hi_minutes = 15, 20
    return (int(round(lo_minutes * wpm)), int(round(hi_minutes * wpm)))


def _fmt_minutes(minutes: float) -> str:
    return str(int(minutes)) if float(minutes).is_integer() else ("%.1f" % minutes)


# The survey's publish_timestamp forms (mapper _TS_FORMATS) plus ISO 8601.
_RELEASE_DATE_FORMATS = (
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M", "%Y-%m-%d", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%d/%m/%Y",
)


def _parse_publish_time(value):
    """A publish_timestamp as an aware UTC datetime, or None."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.isdigit():
            return datetime.fromtimestamp(int(text), tz=timezone.utc)
        iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            dt = None
            for fmt in _RELEASE_DATE_FORMATS:
                try:
                    dt = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    dt = None
            if dt is None:
                return None
        if dt.tzinfo is None:
            dt = dt.astimezone()  # a naive release time is box local, like the publish shell
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _release_date_arg(value) -> str:
    """The --release-date value for podbean_publish.sh, or '' when absent."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.isdigit():
        return text
    parsed = _parse_publish_time(text)
    if parsed is not None:
        return parsed.isoformat(timespec="seconds")
    return text


def _scheduled_live_at(row: dict, payload: dict | None = None):
    """UTC datetime a scheduled episode goes live when that time is still ahead."""
    candidates = [row.get("publish_timestamp")]
    if payload:
        candidates.append(payload.get("publish_timestamp"))
    for value in candidates:
        dt = _parse_publish_time(value)
        if dt is not None and dt > datetime.now(timezone.utc):
            return dt
    return None


def _speaker_rows(ps, db_path: str, job_id: str) -> list:
    """podcast_speakers rows for the job, or [] when the table is absent."""
    if ps is None or not db_path:
        return []
    conn = ps.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT speaker_id, contact_id, speaker_index, role, sample_state, included "
            "FROM podcast_speakers WHERE job_id = ?", (job_id,)
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _load_voice_rules() -> dict:
    """config/voice-rules.json voice_rules numbers, or {} when unreadable."""
    try:
        data = json.loads((_SKILL_ROOT / "config" / "voice-rules.json")
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    block = data.get("podcast_engine", {}).get("voice_rules", {}) if isinstance(data, dict) else {}
    return block if isinstance(block, dict) else {}


def _roundtable_min_guests() -> int:
    value = _load_voice_rules().get("roundtable_min_guests")
    return value if isinstance(value, int) and value > 0 else 2


def _roundtable_required_guests(ps, db_path: str, job_id: str) -> int:
    """Roundtable launch floor, raised by the group's own min_guests when higher."""
    need = _roundtable_min_guests()
    if ps is None or not db_path or not job_id:
        return need
    try:
        conn = ps.connect(db_path)
        try:
            row = conn.execute(
                "SELECT min_guests FROM podcast_groups WHERE job_id = ? "
                "ORDER BY created_at DESC LIMIT 1", (job_id,)).fetchone()
        except sqlite3.Error:
            row = None
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - fall back to the shared launch floor
        row = None
    if row is not None and row["min_guests"] is not None:
        try:
            need = max(need, int(row["min_guests"]))
        except (TypeError, ValueError):
            pass
    return need


def _required_guest_count(product: str, ps=None, db_path: str = "",
                          job_id: str = "") -> int:
    """Included guests a guest product needs: Duo one, Roundtable its launch floor."""
    if product == "duo":
        return 1
    if product == "roundtable":
        return _roundtable_required_guests(ps, db_path, job_id)
    return 0


def _required_cast_size(product: str, ps=None, db_path: str = "",
                        job_id: str = "") -> int:
    """Host plus the required included guests."""
    return 1 + _required_guest_count(product, ps, db_path, job_id)


def _included_guest_rows(ps, db_path: str, job_id: str) -> list:
    """Speaker rows for included guests on the job."""
    return [speaker for speaker in _speaker_rows(ps, db_path, job_id)
            if str(speaker.get("role") or "").strip().lower() == "guest"
            and _truthy(speaker.get("included"))]


def _cast_size(ps, db_path: str, job_id: str, row: dict) -> int:
    """Cast size is the host plus every included guest speaker, or 1 for basic."""
    product = _job_product(row)
    if product == "basic":
        return 1
    if ps is None or not db_path:
        return 0
    return 1 + len(_included_guest_rows(ps, db_path, job_id))


def _cast_gate_problem(ps, db_path: str, job_id: str, product: str) -> str:
    """A plain reason a guest-product cast cannot render yet, or '' when ready."""
    if product not in _PRODUCTS_WITH_GUESTS:
        return ""
    guests = _included_guest_rows(ps, db_path, job_id)
    need = _required_guest_count(product, ps, db_path, job_id)
    if len(guests) < need:
        return (
            "%s needs the host and at least %d included guest speaker%s before "
            "audio; only %d included guest speaker row%s exist, so the episode "
            "would render with one voice"
            % (product, need, "" if need == 1 else "s", len(guests),
               "" if len(guests) == 1 else "s"))
    waiting = [g for g in guests
               if str(g.get("sample_state") or "none").strip().lower() != "ready"]
    if waiting:
        return ("%d of %d included guest voice sample%s not ready"
                % (len(waiting), len(guests), "" if len(waiting) == 1 else "s"))
    return ""


def _included_guest_not_ready(ps, db_path: str, job_id: str, product: str = "") -> bool:
    """True when any needed included guest on the job has no ready voice sample."""
    if product and product in _PRODUCTS_WITH_GUESTS:
        return bool(_cast_gate_problem(ps, db_path, job_id, product))
    for speaker in _speaker_rows(ps, db_path, job_id):
        if str(speaker.get("role") or "").strip().lower() != "guest":
            continue
        if not _truthy(speaker.get("included")):
            continue
        if str(speaker.get("sample_state") or "none").strip().lower() != "ready":
            return True
    return False


def _set_job_gate(ps, db_path: str, job_id: str, gate: str) -> dict:
    """Set the job's gate through the sole state writer and verify the readback."""
    cmd = [sys.executable, _state_writer(), "--db-path", db_path, "--json",
           "gate", "set", "--job-id", job_id, "--gate", gate]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed, never a false gate
        return {"recorded": False, "detail": "gate set could not run: %s" % exc}
    if proc.returncode != EXIT_OK:
        return {"recorded": False,
                "detail": (proc.stderr or proc.stdout or "").strip()[:300]
                          or "gate set exited %s" % proc.returncode}
    try:
        current = _load_job_row(ps, db_path, job_id)
    except Exception as exc:  # noqa: BLE001
        return {"recorded": False, "detail": "gate readback failed: %s" % exc}
    if str(current.get("gate") or "") != gate:
        return {"recorded": False,
                "detail": "podcast_jobs.gate did not read back as %s" % gate}
    return {"recorded": True}


def _gate_state(ps, db_path: str, job_id: str, row: dict, product: str) -> dict:
    """The job's gate after the duo/roundtable voice gate check."""
    gate = str(row.get("gate") or _GATE_NONE).strip() or _GATE_NONE
    note = ""
    if (product in _PRODUCTS_WITH_GUESTS
            and str(row.get("status") or "") in _VOICE_GATE_STATUSES):
        problem = _cast_gate_problem(ps, db_path, job_id, product)
        if gate == _GATE_NONE and problem:
            recorded = _set_job_gate(ps, db_path, job_id, _GATE_WAITING_VOICE)
            gate = _GATE_WAITING_VOICE
            note = problem
            if not recorded.get("recorded"):
                note = ("%s; gate waiting_voice could not be recorded: %s"
                        % (problem, recorded.get("detail") or "unknown"))
        elif gate == _GATE_WAITING_VOICE and problem:
            note = problem
    return {"gate": gate, "note": note}


def _gate_status_out(job_id: str, row: dict, gate: str, note: str = "") -> dict:
    """Short JSON status for a job paused at a gate. No step is emitted."""
    text = ("job waits at gate %s; no step is emitted until the gate is "
            "cleared" % gate)
    if note:
        text = "%s: %s" % (text, note)
    out = {
        "job_id": job_id,
        "status": row.get("status"),
        "gate": gate,
        "step": None,
        "done": False,
        "command": None,
        "note": text,
    }
    if note:
        out["gate_note"] = note
    return out


def _run_guest_words_check(job_id: str, db_path: str) -> dict:
    """Run the sibling guest_words_check.py for this job and report its outcome."""
    script = _script("guest_words_check.py")
    if not os.path.isfile(script):
        return {"returncode": None, "detail": "guest_words_check.py is absent"}
    cmd = [sys.executable, script, "--job-id", job_id, "--db-path", db_path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed, never skip the check
        return {"returncode": None,
                "detail": "guest_words_check.py could not run: %s" % exc}
    return {"returncode": proc.returncode,
            "detail": (proc.stderr or proc.stdout or "").strip()[:300]}


def _open_review_case(db_path: str, job_id: str) -> dict:
    """Open the operator review case for unsupported guest words (journey.py)."""
    script = _script("journey.py")
    if not os.path.isfile(script):
        return {"opened": False, "detail": "journey.py is absent"}
    evidence = ("guest_words_check found a guest turn its own saved answers do "
                "not support, or outside research in a guest turn; see "
                "guest-words-report.json in the job's folder")
    cmd = [sys.executable, script, "--db-path", db_path, "case", "open",
           "--kind", _GUEST_WORDS_CASE_KIND, "--job-id", job_id,
           "--handoff", "5", "--evidence", evidence]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - report failure, never hide it
        return {"opened": False, "detail": "journey.py could not run: %s" % exc}
    public = None
    if proc.stdout:
        try:
            public = json.loads(proc.stdout)
        except ValueError:
            public = None
    if (proc.returncode == EXIT_OK and isinstance(public, dict)
            and public.get("ok") is True):
        return {"opened": True, "case_id": public.get("case_id"),
                "created": public.get("created")}
    return {"opened": False, "returncode": proc.returncode,
            "detail": (proc.stderr or proc.stdout or "").strip()[:300]}


def _mode_module_for(product: str, mode: str) -> str:
    """The mode module the content instruction names for this product."""
    if product in _PRODUCTS_WITH_GUESTS:
        return "modes/%s.md" % product
    if mode == "interview_style_podcast":
        return "modes/interview.md"
    return "modes/personal.md"


# ---------------------------------------------------------------------------
# Step 2 blend directive: the chosen persona blend governs the writing steps.
# The Step 2 command resolves and records the directive; steps 5 to 8 carry the
# directive text in the writing prompt.
# ---------------------------------------------------------------------------
_BLEND_PROMPT_STEPS = (5, 6, 7, 8)
_BLEND_ARTIFACT_STEP = "2"
_BLEND_ARTIFACT_KIND = "blend-directive"
_BLEND_GUARDRAIL_MARK = "STYLE-INSPIRED, NEVER IMPERSONATION"


def _client_name(row: dict) -> str:
    return " ".join(
        x for x in (row.get("submitter_first_name"), row.get("submitter_last_name"))
        if x
    ) or "<client-name>"


def _resolve_blend_directive(row: dict) -> dict:
    """Resolve the governing blend directive for this job's selected style."""
    style = str(row.get("style") or "").strip()
    if style not in ("counter_intuitive", "vulnerable", "provocative", "passionate"):
        raise StepDriverError(
            "governing blend directive cannot be resolved: job style %r is not one "
            "of the four style engines" % style)
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    try:
        import blend_voice_governance as bvg  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        raise StepDriverError(
            "blend_voice_governance.py is missing from the build: %s" % exc) from exc
    try:
        bundle = bvg.governed_script_voice(style, _client_name(row))
    except Exception as exc:  # noqa: BLE001
        raise StepDriverError(
            "governing blend directive could not be resolved for style %s: %s"
            % (style, exc)) from exc
    directive = bundle.get("blend_directive") if isinstance(bundle, dict) else None
    guard = getattr(bvg, "GUARDRAIL_MARK", _BLEND_GUARDRAIL_MARK)
    if (not isinstance(directive, str) or not directive.strip()
            or guard not in directive):
        raise StepDriverError(
            "governing blend directive for style %s is missing or lacks the "
            "mandatory guardrail" % style)
    return {
        "style_engine": style,
        "persona_id": bundle.get("persona_id") if isinstance(bundle, dict) else None,
        "persona_name": bundle.get("persona_name") if isinstance(bundle, dict) else None,
        "blend_directive": directive.strip(),
    }


def _blend_directive_artifact(ps, db_path: str, job_id: str):
    """The recorded Step 2 blend directive artifact, or None."""
    try:
        conn = ps.connect(db_path)
        try:
            row = conn.execute(
                "SELECT content_json FROM podcast_step_artifacts "
                "WHERE job_id = ? AND step = ? AND kind = ?",
                (job_id, _BLEND_ARTIFACT_STEP, _BLEND_ARTIFACT_KIND),
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if row is None or not row["content_json"]:
        return None
    try:
        data = json.loads(row["content_json"])
    except (TypeError, ValueError):
        return None
    if (not isinstance(data, dict)
            or not isinstance(data.get("blend_directive"), str)
            or _BLEND_GUARDRAIL_MARK not in data["blend_directive"]):
        return None
    return data


def _record_blend_directive(db_path: str, job_id: str, resolved: dict) -> dict:
    """Store the resolved blend directive as the immutable Step 2 artifact."""
    work_dir = _engine_state_dir() / "jobs" / job_id
    work_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = work_dir / "step-2-blend-directive.json"
    artifact_path.write_text(json.dumps(resolved, ensure_ascii=False),
                             encoding="utf-8")
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json",
         "artifact", "--job-id", job_id, "--step", _BLEND_ARTIFACT_STEP,
         "--kind", _BLEND_ARTIFACT_KIND, "--file", str(artifact_path)],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("Step 2 blend directive artifact was refused: %s"
                              % (result.stderr.strip() or "unknown error"))
    return json.loads(result.stdout or "{}")


def _ensure_blend_directive(ps, db_path: str, job_id: str, row: dict) -> dict:
    """The job's recorded blend directive, resolving and recording it if absent."""
    recorded = _blend_directive_artifact(ps, db_path, job_id)
    if recorded is not None:
        return recorded
    resolved = _resolve_blend_directive(row)
    _record_blend_directive(db_path, job_id, resolved)
    return resolved


# ---------------------------------------------------------------------------
# Step resolution: which step is the runbook on, and what is next?
# ---------------------------------------------------------------------------
def _produces_media(flags: dict) -> bool:
    """True when the preset produces media artifacts, mirroring the writer's
    podcast_state._gate_satisfied('produces_media') predicate EXACTLY: any of
    render_audio / publish_podbean / store_media. Used to gate Step 10 (cover)
    so the driver orders a cover exactly when the transition gate requires
    cover_image_url, and never otherwise."""
    return any(bool(flags.get(k)) for k in
               ("render_audio", "publish_podbean", "store_media"))


def _current_step(ps, db_path, job_id, row, flags=None) -> int | str | None:
    """Derive the CURRENT pipeline step from the job's recorded status + outputs
    + PRESET FLAGS (config/presets.json, resolved exactly like the writer).

    A status may host several steps (writing hosts 2,4,5,6,7,8; publishing hosts
    12,13,14,15,16). The step is derived from which output columns are already
    recorded, using the run order within the status:

      writing  (2,4,5,6,7,8): a recorded title means blueprint (5) is done; a
               recorded writing_model means draft (6) is done; otherwise the
               runbook is at the top of the writing block (2 select engines).
      publishing (12..16): documents done => 12 recorded; show notes (12.5)
               are persisted before any teaser/media/publish action; teaser done => 13
               recorded (interview only); media URLs recorded => 14 done;
               permalink recorded => 15 done; otherwise 16 (link back) is next.

    PRESET GATING (N1 fix). Every media/emission step is emitted ONLY when the
    job's preset flags require it, so `next` never orders work that the writer's
    required-outputs gate (`verify`) does not owe, and never WITHHOLDS work the
    gate demands:
      - Step 10 (generating_art, cover) requires produces_media (render_audio
        OR publish_podbean OR store_media -- the SAME helper the writer's gate
        uses for cover_image_url, podcast_state.py _gate_satisfied); a preset
        that stores media (episode_asset_pack) still owes the cover even though
        it never re-renders audio;
      - Step 11 (producing_audio, audio) requires render_audio; a preset that
        never re-renders audio (episode_asset_pack hard-refuses audio re-render)
        owes no audio step, and the writer's next gate requires no output;
      - Step 14 (store media) requires store_media;
      - Step 15 (Podbean publish) requires publish_podbean;
      - Step 16 (link back) requires link_back;
      - Step 17 (enroll / spreadsheet) requires workflow_enrollment OR
        running_spreadsheet_update (the preset's terminal action).
    A preset that skips a step returns None for it: a document-only preset
    (season_strategy) at `publishing` with its documents rendered carries NO
    runbook step (its deliverable is the document); the writer advances it to
    enrolling with zero media, and the driver now says exactly that. An empty
    flags dict (unresolvable preset) FAILS CLOSED: nothing is emitted."""

    flags = flags or {}
    status = row.get("status")
    steps = STEPS_BY_STATUS.get(status, [])
    if not steps:
        return None

    # Terminal / single-step statuses: the step is the status's only step.
    # Step 1 (INGEST) is the deterministic first step already executed by
    # webhook/intake_handler.py, so the step driver's domain is Steps 2-18:
    # a job at `received` is past ingest and its next step is Step 2.
    if status == "received":
        return 2
    if status == "researching":
        return 3
    if status == "in_qc":
        return 9
    if status == "generating_art":
        # Step 10 (cover) is owed exactly when the writer's transition gate
        # requires cover_image_url, i.e. produces_media. Use the SAME predicate
        # the writer uses (render_audio OR publish_podbean OR store_media) so the
        # driver never withholds a cover the gate demands (episode_asset_pack
        # stores media => owes the cover) nor orders one the gate never owed.
        if not _produces_media(flags):
            return None
        return 10
    if status == "producing_audio":
        # Step 11 (audio) is owed only when the preset re-renders audio. A preset
        # that hard-refuses audio re-render (episode_asset_pack) owes no step at
        # producing_audio; the writer's next transition requires no output there.
        if flags.get("render_audio") is not True:
            return None
        return 11
    if status == "enrolling":
        # Step 17's two flavors are the preset's TERMINAL ACTION: interview
        # enrolls workflows, solo appends the running spreadsheet. A preset with
        # neither (season_strategy, episode_asset_pack) skips Step 17 entirely;
        # the writer advances enrolling -> complete with no enrollment owed.
        if not (flags.get("workflow_enrollment") is True
                or flags.get("running_spreadsheet_update") is True):
            return None
        return 17
    if status == "complete":
        return 18

    if status == "writing":
        # Each content pass has durable, immutable evidence.  The old
        # title/model heuristic skipped sizing, blueprint, improvement and the
        # read-aloud pass after a restart; use the writer-owned artifact rows as
        # the actual checkpoint sequence.
        # Static self-test calls this pure resolver without a state module;
        # retain its legacy row-only expectation there.  Real next calls always
        # pass podcast_state and therefore use durable artifacts.
        if ps is None:
            if row.get("writing_model") or row.get("episode_title"):
                return 6
            return 2
        if not _artifact_exists(ps, db_path, job_id, 4, "sizing"):
            return 4
        if not _artifact_exists(ps, db_path, job_id, 5, "blueprint"):
            return 5
        if not _artifact_exists(ps, db_path, job_id, 6, "draft"):
            return 6
        if not _artifact_exists(ps, db_path, job_id, 7, "improvement"):
            return 7
        if not _artifact_exists(ps, db_path, job_id, 8, "read-aloud"):
            return 8
        return None

    if status == "publishing":
        # book_teaser is interview-only: a preset whose book_teaser flag is not
        # strictly True never requires Step 13 (mirrors the state machine's
        # required-outputs gate for book_teaser_url, gate "book_teaser").
        teaser_required = bool(flags.get("book_teaser") is True)
        if not row.get("episode_package_url"):
            return 12  # documents not yet rendered
        # Step 12.5 is an actual publish input, not a documentation note.  The
        # state writer refuses a media-producing job at its terminal gate without
        # it, so emit it before every later publishing action and make recovery
        # deterministic from the stored output.
        if _produces_media(flags) and not row.get("episode_description"):
            return "12.5"
        if teaser_required and not row.get("book_teaser_url"):
            return 13  # book teaser pending (interview preset)
        # Steps 14/15/16 are preset-gated (N1): a document-only preset owes no
        # media store, no Podbean publish, and no link-back, so none is emitted.
        if flags.get("store_media") is True and (
                not row.get("mp3_media_url") or not row.get("cover_image_url")):
            return 14  # store media not yet done
        if flags.get("publish_podbean") is True and not row.get("podbean_permalink"):
            payload = (_load_payload(ps, db_path, job_id)
                       if ps is not None and db_path else None)
            if (_scheduled_live_at(row, payload) is not None
                    and ps is not None
                    and _receipt_complete(ps, db_path, job_id, 15)):
                return None  # scheduled publish accepted; not live until its time
            return 15  # publish not yet done
        if flags.get("publish_podbean") is True:
            payload = (_load_payload(ps, db_path, job_id)
                       if ps is not None and db_path else None)
            if _scheduled_live_at(row, payload) is not None:
                return None  # scheduled release: steps 16 onward wait for its time
        if flags.get("link_back") is True and (ps is None or not _receipt_complete(ps, db_path, job_id, 16)):
            return 16  # everything else done -> link back
        return None  # preset requires no further publishing-block step

    return steps[0]


def _next_step(ps, db_path, job_id, row, current: int | str | None) -> int | str | None:
    """Return the next step the runbook must execute, or None when no step
    applies (an unknown status). If the current status still has runbook work,
    next == current (the driver re-emits the SAME step's command, idempotently,
    until the agent records progress and advances status). At `complete` the
    next step is 18 DELIVER: the delivery report is a real runbook step owned
    by the complete status, so the driver emits it (the plan requires the
    EXACT command for Steps 2-18, and Step 18 must be reachable)."""
    if current is None:
        return None
    status = row.get("status")
    if status == "complete":
        return 18
    if status == "writing":
        if current is None:
            return None
        if current == 2:
            return 2
        return current
    if status == "publishing":
        if current is None:
            # The preset requires no further publishing-block step (N1): do NOT
            # fall back to Step 12; the runbook's move is a writer advance.
            return None
        steps = STEPS_BY_STATUS.get("publishing", [])
        if current in steps:
            return current
        return steps[0]
    # Single-step statuses: next is the same step until the status advances.
    return current


# ---------------------------------------------------------------------------
# Command emission
# ---------------------------------------------------------------------------
def _content_payload(step, job_id: str, row: dict,
                     cast_size: int | None = None,
                     blend_directive: str | None = None) -> dict:
    """Build the model_router payload (tier, prompt, context) for a content step."""
    tier = "qc_judge" if step == 9 else "content"
    product = _job_product(row)
    if cast_size is None:
        cast_size = 1 if product == "basic" else 0
    context = {
        "job_id": job_id,
        # The cost ledger's pre/post meters and the credit-out hold read the
        # client from the context; without it every paid step is unmetered.
        "client": row.get("client_id") or "",
        "client_id": row.get("client_id") or "",
        "mode": row.get("mode") or "",
        "style": row.get("style") or "",
        "product": product,
        "cast_size": int(cast_size),
    }
    if step == "12.5":
        prompt = (
            "Draft 800-2500 character podcast show notes from the frozen research "
            "package and approved blueprint for this job. Include thesis, power "
            "statements, takeaways, and case studies. Return only the show notes: "
            "no em dashes and no triple-backtick/code-fence markers. This output is "
            "the sole Podbean description and must be saved before publishing."
        )
    else:
        prompt = CONTENT_INSTRUCTIONS.get(step)
        if prompt is None:
            raise StepDriverError("no executable content contract for step %s" % step)
        if step == 4:
            wpm = _band_pacing()
            lo_words, hi_words = _length_band_words(
                product, int(cast_size) if cast_size is not None else 1)
            prompt = (
                "Choose a runtime between %s and %s minutes at %d spoken words per "
                "minute for this %s episode; default to about %s minutes unless "
                "material is thin. Return JSON with runtime_minutes, "
                "target_word_count, and rationale. Never pad material."
                % (_fmt_minutes(lo_words / float(wpm)),
                   _fmt_minutes(hi_words / float(wpm)), wpm, product,
                   _fmt_minutes((lo_words + hi_words) / (2.0 * wpm))))
    # F26: duo and roundtable name their own mode module in place of the
    # interview or personal mode file.
    prompt = ("%s Follow the production mode rules in "
              "58-podcast-production-engine/%s."
              % (prompt, _mode_module_for(product, row.get("mode") or "")))
    if step in _BLEND_PROMPT_STEPS:
        directive = blend_directive
        if not directive and isinstance(row.get("blend_directive"), str):
            directive = row.get("blend_directive")
        if directive:
            prompt = ("%s\n\nGoverning blend directive chosen at Step 2 "
                      "(mandatory, non-removable voice authority): %s"
                      % (prompt, directive))
            context["blend_directive"] = directive
    return {
        "tier": tier,
        "messages": [
            {
                "role": "user",
                "content": prompt,
            }
        ],
        "context": context,
    }


def _emit_content_command(step, job_id: str, row: dict,
                          cast_size: int | None = None,
                          blend_directive: str | None = None) -> str:
    """Emit the model_router.py route for a content step. The department agent
    fills the runbook prompt and executes the route in its OWN turn."""
    payload = _content_payload(step, job_id, row, cast_size, blend_directive)
    route = "%s route" % _model_router()
    if step in _CONTENT_ARTIFACT_KIND:
        # A content result is not an operator note: save the exact public router
        # result and atomically hand it back to the driver for artifact/state
        # persistence.  PODCAST_JOB_WORK_DIR is intentionally per-job, supplied
        # by the registered worker, never a shared scratch directory; when no
        # worker exported it, fall back to the client-owned per-job work path so
        # the command still runs instead of aborting on an unset parameter.
        work_dir = "${PODCAST_JOB_WORK_DIR:-$HOME/.openclaw/podcast-engine/work/%s}" % job_id
        result_file = "%s/step-%s-model.json" % (work_dir, step)
        return (
            "set -e\nmkdir -p \"%s\"\n"
            "%s > \"%s\" <<'JSON'\n%s\nJSON\n"
            "%s record-content --job-id %s --step %s --file \"%s\""
            % (work_dir, route, result_file, json.dumps(payload, ensure_ascii=False),
               Path(__file__).resolve(), shlex.quote(job_id), step, result_file)
        )
    return "%s <<'JSON'\n%s\nJSON" % (route, json.dumps(payload, ensure_ascii=False))


def _emit_step_command(step: int | str, job_id: str, row: dict, payload: dict,
                       flags: dict, cast_size: int | None = None,
                       db_path: str | None = None,
                       blend_directive: str | None = None,
                       required_cast_size: int | None = None) -> str:
    """Emit the EXACT next command for a deterministic step."""
    title = row.get("episode_title") or "<episode-title>"
    client_name = _client_name(row)

    if step == 2:
        # Select engines: resolve the governing blend directive for the chosen
        # style through blend_voice_governance.py and record it as the Step 2
        # artifact so steps 5 to 8 carry the directive in their writing prompt.
        db_arg = (" --db-path %s" % shlex.quote(db_path)) if db_path else ""
        return (
            "%s%s record-blend --job-id %s"
            % (Path(__file__).resolve(), db_arg, shlex.quote(job_id))
        )

    if step in (3, 4, 5, 6, 7, 8):
        return _emit_content_command(step, job_id, row, cast_size, blend_directive)

    if step == 9:
        # Step 9 QC: the deterministic Tier-1 mechanical checks run first at
        # zero model cost; the semantic checks (fabrication, mode perspective,
        # pronoun correctness) and the rubric run on the DISTINCT judge tier via
        # the model_router qc_judge route (SKILL.md Step 9). The length band
        # comes from the shared product and cast settings in config/bands.json.
        product = _job_product(row)
        size = int(cast_size) if cast_size is not None else (
            1 if product == "basic" else 0)
        lo_words, hi_words = _length_band_words(product, size)
        mechanical = (
            "%s <deliverable.json> --style %s --mode %s --product %s "
            "--cast-size %d --target-min %d --target-max %d --json"
            % (_script("qc-tier1-mechanical.py"),
               row.get("style") or "",
               ("interview" if row.get("mode") == "interview_style_podcast" else "personal"),
               product, size, lo_words, hi_words)
        )
        judge_payload = _content_payload(step, job_id, row, cast_size,
                                         blend_directive)  # tier qc_judge
        work_dir = "${PODCAST_JOB_WORK_DIR:-$HOME/.openclaw/podcast-engine/work/%s}" % job_id
        mechanical_file = "%s/step-9-mechanical.json" % work_dir
        judge_file = "%s/step-9-judge.json" % work_dir
        return (
            "set -e\nmkdir -p \"%s\"\n"
            "%s > \"%s\" || true\n"
            "%s route > \"%s\" <<'JSON'\n%s\nJSON\n"
            "%s record-qc --job-id %s --mechanical \"%s\" --judge \"%s\""
            % (work_dir, mechanical, mechanical_file, _model_router(), judge_file,
               json.dumps(judge_payload, ensure_ascii=False),
               Path(__file__).resolve(), shlex.quote(job_id), mechanical_file,
               judge_file)
        )

    if step == 10:
        # The survey's cover-art answer is already in the stored payload, so hand
        # the agent the prompt itself rather than a placeholder file it must invent.
        visual = (payload or {}).get("visual_description")
        prompt_arg = (
            "--prompt %s" % shlex.quote(visual) if visual
            else "--prompt-file <visual_desc.txt>"
        )
        return (
            "bash %s %s --title \"%s\" --client \"%s\" "
            "--out <cover.jpg> --receipt <cover-receipt.json>"
            % (_script("generate_cover.sh"), prompt_arg, title, client_name)
        )

    if step == 11:
        product = _job_product(row)
        if product in _PRODUCTS_WITH_GUESTS:
            need = (required_cast_size if required_cast_size is not None
                    else _required_cast_size(product))
            size = int(cast_size) if cast_size is not None else 0
            if size < need:
                raise StepDriverError(
                    "refusing to render a %s episode with one voice: needs the "
                    "host and at least %d included guest speaker%s (%d speaker%s), "
                    "only %d available. Add the missing included guest speaker "
                    "row(s) and ready voice sample(s); no paid audio was requested."
                    % (product, need - 1, "" if need == 2 else "s", need,
                       "" if need == 2 else "s", size))
            # F26: a two or more voice episode renders each turn in its own
            # voice. The multi voice wrapper takes the dialogue file, the
            # host's saved voice id for speaker 0, then the job id.
            return (
                "bash %s <dialogue.json> <reference_id> %s <out.mp3> \"%s\" \"%s\""
                % (_script("generate_podcast_audio_multi.sh"),
                   shlex.quote(job_id), client_name, title)
            )
        return (
            "bash %s <script_file> <reference_id> drama-3 <out.mp3> \"%s\" \"%s\""
            % (_script("generate_podcast_audio.sh"), client_name, title)
        )

    if step == 12:
        return (
            "%s render --manifest <episode-manifest.json> --out-dir <out>"
            % (_script("render_documents.py"))
        )

    if step == "12.5":
        route = _emit_content_command(step, job_id, row, cast_size, blend_directive)
        record = (
            "%s record-show-notes --job-id %s --file <show-notes.txt>"
            % (Path(__file__).resolve(), job_id)
        )
        return "%s\n\n# Persist the exact response after saving it to a local file:\n%s" % (route, record)

    if step == 13:
        return (
            "%s --content <teaser.json> --out <teaser.pdf> --episode-title \"%s\""
            % (_script("render_book_teaser.py"), title)
        )

    if step == 14:
        return (
            "%s store --job <job.json>"
            % (_script("caf", "media_upload", "upload_media.py"))
        )

    if step == 15:
        mode = row.get("mode") or "personal_podcast_style"
        pl = payload or {}
        show = pl.get("show_name") or row.get("show_name") or ""
        base = "bash %s" % _script("podbean_publish.sh")
        show_arg = ""
        if mode == "interview_style_podcast":
            # Interview titles append "Inspired by <speaker>" (SKILL.md Step 15
            # title convention) and publish to the interview show's channel. The
            # guest name is survey data the mapper never guesses, so the agent
            # fills this placeholder when the payload carries no first_name.
            # Personal mode carries no speaker and no show selection.
            speaker = (
                " --speaker %s" % shlex.quote(pl["first_name"])
                if pl.get("first_name")
                else " --speaker \"<guest_first_name>\""
            )
            show_arg = " --show-name %s" % shlex.quote(show)
        else:
            speaker = ""
        extra = ""
        release_date = _release_date_arg(pl.get("publish_timestamp"))
        if release_date:
            extra += " --release-date %s" % shlex.quote(release_date)
        episode_type = str(pl.get("episode_type") or "").strip().lower()
        if episode_type in ("full", "trailer", "bonus"):
            extra += " --episode-type %s" % shlex.quote(episode_type)
        # The content rating reaches the publish command only when it differs
        # from the clean default podbean_publish.sh already assumes.
        # shortcut: the publish script in this base has no --explicit option and
        # defaults clean; add the matching --explicit option in podbean_publish.sh
        # so explicit surveys publish instead of being refused.
        explicit = str(pl.get("explicit") or "").strip().lower()
        if explicit == "explicit":
            extra += " --explicit %s" % shlex.quote(explicit)
        return (
            "%s --title \"%s\" --audio-url \"<mp3_media_url>\" "
            "--image-url \"<cover_image_url>\" --description \"<episode_description>\"%s%s "
            "--job-id %s --mode %s%s"
            % (base, title, speaker, extra, job_id, shlex.quote(mode), show_arg)
        )

    if step == 16:
        return (
            "%s link-back --job-id %s --state-dir "
            "\"${PODCAST_ENGINE_STATE_DIR:-$HOME/.openclaw/podcast-engine/state}\""
            % (Path(__file__).resolve(), shlex.quote(job_id))
        )

    if step == 17:
        mode = row.get("mode") or "personal_podcast_style"
        if mode == "personal_podcast_style":
            return (
                "%s terminal-action --job-id %s --state-dir "
                "\"${PODCAST_ENGINE_STATE_DIR:-$HOME/.openclaw/podcast-engine/state}\""
                % (Path(__file__).resolve(), shlex.quote(job_id))
            )
        return (
            "%s terminal-action --job-id %s --state-dir "
            "\"${PODCAST_ENGINE_STATE_DIR:-$HOME/.openclaw/podcast-engine/state}\""
            % (Path(__file__).resolve(), shlex.quote(job_id))
        )

    if step == 18:
        return (
            "%s --record-file <episode-record.json> --destination operator --json"
            % (_script("delivery_report.py"))
        )

    raise StepDriverError(f"no command defined for step {step}")


# ---------------------------------------------------------------------------
# F41: Step 15 publish destination proof and uncertain-publish guard
# ---------------------------------------------------------------------------
# Every client's shows publish under one host Podbean account, so the channel
# id is the only thing that picks the show. Right before Step 15 is emitted the
# driver runs the sibling publish_destination.py --job-id and refuses to emit
# the publish command when the destination is not proven. It never publishes
# and never calls Podbean. A Step 15 receipt that exists while no episode link
# is recorded means the publish was already tried and the outcome is unknown
# (timeout or error with no episode link), so it is never sent again.
# Each hold is recorded through the sole state writer's supported command
# `podcast_state.py hold --job-id <id> --reason <reason>` (F40 stage 1
# interface) and its receipt is verified; a missing or failed receipt never
# turns into a held success, and Step 15 is refused either way.
_DESTINATION_HELD_EXIT = 4
_DESTINATION_NOT_OK_REASONS = {
    "missing": "publish_destination_missing",
    "ambiguous": "publish_destination_ambiguous",
}


def _engine_state_dir() -> Path:
    """The engine state dir the state writer and the daily check use."""
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return Path(os.path.expanduser(env))
    return Path.home() / ".openclaw" / "podcast-engine" / "state"


def _destination_status(job_id: str, stdout: str) -> str:
    """Destination status from destination.json in the job's folder, or from
    the publish_destination.py stdout line when the file is not readable."""
    try:
        record = json.loads(
            (_engine_state_dir() / "jobs" / job_id / "destination.json")
            .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    status = record.get("status") if isinstance(record, dict) else None
    if status in _DESTINATION_NOT_OK_REASONS:
        return status
    match = re.search(r"publish destination (missing|ambiguous)", stdout or "")
    return match.group(1) if match else ""


def _step15_receipt_state(ps, db_path: str, job_id: str):
    """State of a completed Step 15 publish receipt, else None.

    A receipt in state begun is a live claim, not an answer: the state
    writer's receipt begin already returns in_progress and refuses a second
    dispatch, so the driver keeps emitting the same idempotent checkpoint
    until the claim is completed. A complete receipt while no episode link is
    recorded means the publish was tried and its answer was a timeout or an
    error with no episode link; that outcome is uncertain and never re-sent."""
    checkpoint = _checkpoint(job_id, 15)
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT state FROM podcast_step_receipts "
            "WHERE job_id = ? AND step = ? AND action = ?",
            (job_id, "15", checkpoint["action"]),
        ).fetchone()
    finally:
        conn.close()
    if row is not None and row["state"] == "complete":
        return row["state"]
    return None


_PUBLISH_HOLD_REASONS = (
    "publish_destination_missing",
    "publish_destination_ambiguous",
    "publish_outcome_unknown",
)


def _hold_outcome_text(hold: dict) -> str:
    """Plain outcome text for the driver note; never claims a hold unrecorded."""
    if hold.get("recorded"):
        return "recorded (%s)" % hold.get("disposition")
    return "not recorded: %s" % (hold.get("detail") or hold.get("gap") or "unknown")


def _publish_hold_record(db_path: str, job_id: str, reason: str) -> dict:
    """Record a durable per-job publish hold through the supported
    podcast_state.py hold --reason interface and verify the receipt.

    recorded is True only when the sole state writer exited 0 and reported
    held true for this exact job and reason. Any refusal, write failure or
    unreadable receipt leaves recorded False; the caller still refuses Step 15
    and keeps the exact alert and reason (fail closed, no false held success)."""
    if reason not in _PUBLISH_HOLD_REASONS:
        return {"recorded": False, "job_id": job_id, "reason": reason,
                "detail": "unsupported publish hold reason"}
    cmd = [sys.executable, _state_writer(), "--db-path", db_path, "--json",
           "hold", "--job-id", job_id, "--reason", reason]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed
        return {"recorded": False, "job_id": job_id, "reason": reason,
                "detail": "podcast_state.py hold could not run: %s" % exc}
    receipt = None
    if proc.stdout:
        try:
            receipt = json.loads(proc.stdout)
        except ValueError:
            receipt = None
    if (proc.returncode == EXIT_OK and isinstance(receipt, dict)
            and receipt.get("job_id") == job_id
            and receipt.get("held") is True
            and receipt.get("reason") == reason
            and receipt.get("disposition") in ("held", "already_held")):
        return {
            "recorded": True,
            "job_id": job_id,
            "reason": reason,
            "disposition": receipt.get("disposition"),
            "resume_stage": receipt.get("resume_stage"),
        }
    return {
        "recorded": False,
        "job_id": job_id,
        "reason": reason,
        "returncode": proc.returncode,
        "detail": (proc.stderr or proc.stdout or "").strip()[:300],
    }


def _raise_operator_alert(job_id: str, client_id: str, failure_class: str,
                          message: str) -> dict:
    """Raise an operator alert through the alert path the daily check uses.

    Mirrors podcast-smoke-test.py _dedup_argv: alert-dedup.py raise with the
    same pinned --state-dir, decision severity (always send, per-episode dedup)
    and one --episode for the affected job. Best effort: an alert that cannot
    be raised never hides the fail-closed refusal."""
    dedup = _script("alert-dedup.py")
    if not os.path.exists(dedup):
        return {"raised": False, "detail": "alert-dedup.py is absent"}
    cmd = [sys.executable, dedup, "raise",
           "--state-dir", str(_engine_state_dir()),
           "--client", client_id, "--service", "podbean",
           "--failure-class", failure_class,
           "--message", message,
           "--severity", "decision", "--episode", job_id]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - alert is best effort
        return {"raised": False, "detail": str(exc)}
    return {"raised": proc.returncode == 0, "returncode": proc.returncode,
            "detail": (proc.stderr or proc.stdout or "").strip()[:200]}


def _publish_guard(ps, db_path: str, job_id: str, row: dict):
    """Guard Step 15 right before it is emitted. Returns None to emit the
    publish command, or a blocked report dict when the publish must not run."""
    # Uncertain publish: a completed Step 15 receipt while no episode link is
    # recorded means Step 15 was already tried and the answer was a timeout or
    # an error with no episode link. Never send it again; hold the job with
    # reason publish_outcome_unknown. A begun receipt is a live claim: the
    # state writer's receipt begin already returns in_progress and refuses a
    # second dispatch, so the same idempotent checkpoint keeps its single claim.
    receipt_state = _step15_receipt_state(ps, db_path, job_id)
    if receipt_state is not None:
        hold = _publish_hold_record(db_path, job_id, "publish_outcome_unknown")
        return {
            "hold_reason": "publish_outcome_unknown",
            "hold": hold,
            "alert": None,
            "note": (
                "Step 15 was already tried for job %s (publish receipt state %s) "
                "and no episode link is recorded; the publish outcome is unknown, "
                "so the driver does not send it again. A person looks for the "
                "episode in the channel first. Hold reason publish_outcome_unknown "
                "%s" % (job_id, receipt_state, _hold_outcome_text(hold))),
        }
    # Destination proof: run publish_destination.py --job-id right before the
    # Step 15 command is emitted.
    try:
        proc = subprocess.run(
            [sys.executable, _script("publish_destination.py"),
             "--job-id", job_id, "--db-path", db_path],
            capture_output=True, text=True, timeout=60, check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed, never publish
        return {
            "hold_reason": "",
            "hold": {"recorded": False, "job_id": job_id, "reason": "",
                     "detail": "publish_destination.py could not run: %s" % exc},
            "alert": None,
            "note": ("publish_destination.py could not run (%s); Step 15 is not "
                     "emitted for job %s" % (exc, job_id)),
        }
    if proc.returncode == EXIT_OK:
        return None
    if proc.returncode == _DESTINATION_HELD_EXIT:
        status = _destination_status(job_id, proc.stdout)
        reason = _DESTINATION_NOT_OK_REASONS.get(status, "")
        if reason:
            hold = _publish_hold_record(db_path, job_id, reason)
        else:
            hold = {"recorded": False, "job_id": job_id, "reason": "",
                    "detail": "destination status not legible"}
        alert = _raise_operator_alert(
            job_id, str(row.get("client_id") or ""),
            reason or "publish_destination_not_ok",
            "Podcast job %s is held before Step 15: publish destination is %s "
            "for show %s; the channel for this episode is not confirmed. Fix the "
            "channel setup, then run the step driver again."
            % (job_id, status or "not legible", row.get("show_name") or "?"))
        return {
            "hold_reason": reason,
            "hold": hold,
            "alert": alert,
            "note": (
                "publish_destination.py exited 4 (destination %s); Step 15 is "
                "not emitted for job %s. Hold reason %s %s"
                % (status or "not legible", job_id, reason or "(status unknown)",
                   _hold_outcome_text(hold))),
        }
    # Any other failure (unreadable job or database): fail closed too.
    detail = (proc.stderr or proc.stdout or "").strip()[:300]
    return {
        "hold_reason": "",
        "hold": {"recorded": False, "job_id": job_id, "reason": "",
                 "detail": "publish_destination.py rc=%s" % proc.returncode},
        "alert": None,
        "note": ("publish_destination.py failed rc=%s; Step 15 is not emitted "
                 "for job %s: %s" % (proc.returncode, job_id, detail)),
    }


# ---------------------------------------------------------------------------
# Step 1 standing pre-check: before any Step 2-plus work is emitted the driver
# asks the operator's existing podcast-standing-check endpoint whether the
# client is in good standing (SKILL.md STEP 1). Not in good standing moves the
# job to blocked_standing and spends nothing. Endpoint unreachable here is
# fail-OPEN (proceed and log); Step 15's publish gate stays fail-CLOSED.
# ---------------------------------------------------------------------------
_STANDING_HEADER = "X-Podcast-Publish-Token"
_STANDING_TIMEOUT = 15


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # never replay the shared token to another location


def _standing_check_url() -> str:
    explicit = os.environ.get("PODBEAN_STANDING_CHECK_URL", "").strip()
    if explicit:
        return explicit
    hook = os.environ.get("PODBEAN_PUBLISH_WEBHOOK_URL", "").strip()
    suffix = "/webhook/podbean-publish"
    if hook.endswith(suffix):
        return hook[:-len(suffix)] + "/webhook/podcast-standing-check"
    return ""


def _standing_check(row: dict, payload: dict) -> dict:
    """Ask the existing standing-check endpoint about this client.

    Returns {"verdict": "good_standing" | "not_in_good_standing" | "unreachable",
    "detail": ...}. Never prints the shared token value.
    """
    token = os.environ.get("PODBEAN_PUBLISH_TOKEN", "").strip()
    url = _standing_check_url()
    if not token or not url:
        return {"verdict": "unreachable",
                "detail": "standing-check endpoint or shared token is not configured"}
    pl = payload or {}
    last_name = str(row.get("submitter_last_name") or pl.get("last_name")
                    or pl.get("client_last_name") or "").strip()
    email = str(row.get("submitter_email") or pl.get("email")
                or pl.get("client_email") or "").strip()
    if not last_name or not email:
        return {"verdict": "unreachable",
                "detail": "client_last_name or client_email is missing from the job"}
    body = {"client_last_name": last_name, "client_email": email}
    podcast_id = os.environ.get("PODBEAN_PODCAST_ID", "").strip()
    if podcast_id:
        body["podcast_id"] = podcast_id
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", _STANDING_HEADER: token},
        method="POST")
    code = None
    raw = b""
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(request, timeout=_STANDING_TIMEOUT) as response:
            code = getattr(response, "status", 200)
            raw = response.read()
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001 - body is optional
            raw = b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"verdict": "unreachable",
                "detail": "standing-check request failed: %s" % type(exc).__name__}
    data = None
    try:
        data = json.loads(raw.decode("utf-8", "replace")) if raw else None
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    if data.get("good_standing") is False or data.get("reason") == "not_in_good_standing":
        return {"verdict": "not_in_good_standing",
                "detail": str(data.get("reason") or "not_in_good_standing")}
    if code is not None and 200 <= code < 300 and data.get("good_standing") is True:
        return {"verdict": "good_standing", "detail": ""}
    return {"verdict": "unreachable",
            "detail": "standing-check HTTP %s without a boolean good_standing"
                      % (code if code is not None else "?")}


def _block_job_standing(db_path: str, job_id: str) -> dict:
    """Move a received job to blocked_standing through the sole state writer."""
    cmd = [sys.executable, _state_writer(), "--db-path", db_path, "--json",
           "advance", "--job-id", job_id, "--to", "blocked_standing"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed
        return {"recorded": False, "detail": "advance could not run: %s" % exc}
    detail = (proc.stderr or proc.stdout or "").strip()[:300]
    if proc.returncode != EXIT_OK:
        return {"recorded": False, "detail": detail or "advance exited %s" % proc.returncode}
    try:
        current = _load_job_row(_podcast_state(), db_path, job_id)
    except Exception as exc:  # noqa: BLE001
        return {"recorded": False, "detail": "readback failed: %s" % exc}
    if str(current.get("status") or "") != "blocked_standing":
        return {"recorded": False, "detail": "status did not read back as blocked_standing"}
    return {"recorded": True}


# ---------------------------------------------------------------------------
# Step 9 quality verdict: the mechanical result plus the judge reply become ONE
# recorded verdict artifact. A step after QC moves on only when that verdict
# passed: mechanical clean, judge pass true, and every one of the ten rubric
# dimensions at 8 or higher with no averaging.
# ---------------------------------------------------------------------------
_QC_RUBRIC_DIMENSIONS = (
    "authorial_voice_fidelity", "arc_execution", "persuasion_mechanics",
    "opening_power", "closing_power", "captivation_throughout",
    "fidelity_to_respondent", "research_integration_quality",
    "delivery_craft", "audio_direction_quality",
)
_QC_PASS_MIN_SCORE = 8
_QC_POST_STATUSES = ("generating_art", "producing_audio", "publishing",
                     "enrolling", "complete")
_QC_VERDICT_KINDS = "qc-verdict"


def _norm_rubric_dimension(name) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    key = re.sub(r"^[0-9]+_", "", key)
    if key == "fidelity_to_the_respondent":
        key = "fidelity_to_respondent"
    return key


def _rubric_scores(rubric) -> dict:
    """Normalise the judge rubric (mapping or list) to the ten canonical keys."""
    if isinstance(rubric, dict) and isinstance(rubric.get("dimensions"), (dict, list)):
        rubric = rubric["dimensions"]
    scores = {}
    entries = []
    if isinstance(rubric, dict):
        entries = list(rubric.items())
    elif isinstance(rubric, list):
        for item in rubric:
            if isinstance(item, dict):
                name = item.get("dimension") or item.get("name") or item.get("key")
                score = item.get("score", item.get("value"))
                entries.append((name, score))
    for raw_name, raw_value in entries:
        key = _norm_rubric_dimension(raw_name)
        if key not in _QC_RUBRIC_DIMENSIONS:
            continue
        value = raw_value
        if isinstance(raw_value, dict):
            value = raw_value.get("score", raw_value.get("value"))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            scores[key] = float(value)
        else:
            scores[key] = None
    return scores


def _build_qc_verdict(mechanical: dict, judge_response: dict) -> dict:
    """Combine the Tier 1 mechanical JSON and the judge reply into one verdict."""
    if not isinstance(mechanical, dict) or not isinstance(mechanical.get("pass"), bool):
        raise UsageError("mechanical result must be qc-tier1-mechanical JSON with a pass boolean")
    failures = mechanical.get("failures")
    if failures is None:
        failures = []
    if not isinstance(failures, list):
        raise UsageError("mechanical result failures must be a list")
    tier1_checks = []
    for failure in failures:
        if isinstance(failure, dict):
            check = failure.get("check")
            tier1_checks.append(check if isinstance(check, int) else failure.get("code"))
        elif isinstance(failure, int):
            tier1_checks.append(failure)
        else:
            tier1_checks.append(str(failure))
    judge = judge_response
    judge_model = ""
    if isinstance(judge_response, dict) and "text" in judge_response:
        judge_model = str(judge_response.get("model") or "")
        text = judge_response.get("text")
        if not isinstance(text, str) or not text.strip():
            raise UsageError("judge response text is empty")
        judge = _json_text(text, "judge response")
    if not isinstance(judge, dict):
        raise UsageError("judge response must be a JSON object")
    judge_pass = judge.get("pass") is True
    scores = _rubric_scores(judge.get("rubric"))
    rubric_failures = []
    for key in _QC_RUBRIC_DIMENSIONS:
        score = scores.get(key)
        if score is None:
            rubric_failures.append({"dimension": key, "score": None,
                                    "reason": "missing"})
        elif score < _QC_PASS_MIN_SCORE:
            rubric_failures.append({"dimension": key, "score": score})
    fabrication_failed = judge.get("fabrication_failed") is True
    overall_pass = (mechanical["pass"] is True and not tier1_checks
                    and judge_pass and not rubric_failures and not fabrication_failed)
    return {
        "step": 9,
        "kind": _QC_VERDICT_KINDS,
        "pass": overall_pass,
        "mechanical_pass": mechanical["pass"] is True,
        "judge_pass": judge_pass,
        "judge_model": judge_model,
        "tier1_failures": tier1_checks,
        "mechanical_failures": failures,
        "rubric": scores,
        "rubric_failures": rubric_failures,
        "fabrication_failed": fabrication_failed,
        "issues": judge.get("issues") if isinstance(judge.get("issues"), list) else [],
        "draft_ref": judge.get("draft_ref"),
        "draft_score": judge.get("draft_score"),
        "mechanical": {
            "pass": mechanical["pass"] is True,
            "true_spoken_word_count": mechanical.get("true_spoken_word_count"),
            "target_words": mechanical.get("target_words"),
        },
    }


def _run_qc_attempt_gate(db_path: str, job_id: str, verdict: dict,
                         work_dir: Path) -> dict:
    """Record the attempt with qc-attempt-gate.py and return its decision."""
    script = _script("qc-attempt-gate.py")
    if not os.path.isfile(script):
        return {"action": None, "detail": "qc-attempt-gate.py is absent"}
    rubric_failures = list(verdict.get("rubric_failures") or [])
    if not verdict.get("judge_pass") and not rubric_failures:
        rubric_failures.append({"dimension": "judge_pass", "score": 0})
    gate_result = {
        # qc-attempt-gate ACCEPT needs pass true and the ten rubric scores too.
        "pass": verdict.get("pass") is True,
        "rubric": verdict.get("rubric"),
        "tier1_failures": list(verdict.get("tier1_failures") or []),
        "rubric_failures": rubric_failures,
        "fabrication_failed": bool(verdict.get("fabrication_failed")),
        "draft_ref": verdict.get("draft_ref"),
        "draft_score": verdict.get("draft_score"),
    }
    gate_file = work_dir / "step-9-qc-attempt.json"
    gate_file.write_text(json.dumps(gate_result, ensure_ascii=False), encoding="utf-8")
    ledger_dir = _engine_state_dir() / "qc-attempts"
    cmd = [sys.executable, script, "record", "--episode", job_id,
           "--result", str(gate_file), "--ledger-dir", str(ledger_dir), "--json"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed elsewhere
        return {"action": None, "detail": "qc-attempt-gate.py could not run: %s" % type(exc).__name__}
    payload = None
    if proc.stdout:
        try:
            payload = json.loads(proc.stdout)
        except ValueError:
            payload = None
    if isinstance(payload, dict):
        return {"action": payload.get("action"),
                "attempt": payload.get("attempt"),
                "attempts_max": payload.get("attempts_max"),
                "boundary_scope": payload.get("authorized_scope")}
    return {"action": None,
            "detail": (proc.stderr or proc.stdout or "").strip()[:300]
                      or "qc-attempt-gate.py exited %s" % proc.returncode}


def _qc_verdict_kind_count(ps, db_path: str, job_id: str) -> int:
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM podcast_step_artifacts "
            "WHERE job_id = ? AND step = '9' AND kind LIKE ?",
            (job_id, _QC_VERDICT_KINDS + "%"),
        ).fetchone()
    finally:
        conn.close()
    return int(row["n"]) if row is not None else 0


def _latest_qc_verdict(ps, db_path: str, job_id: str):
    """The most recently recorded Step 9 QC verdict artifact, or None."""
    try:
        conn = ps.connect(db_path)
        try:
            rows = conn.execute(
                "SELECT kind, content_json FROM podcast_step_artifacts "
                "WHERE job_id = ? AND step = '9' ORDER BY recorded_at DESC, rowid DESC",
                (job_id,),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    for row in rows:
        kind = str(row["kind"] or "")
        if not kind.startswith(_QC_VERDICT_KINDS):
            continue
        try:
            verdict = json.loads(row["content_json"])
        except (TypeError, ValueError):
            return None
        return verdict if isinstance(verdict, dict) else None
    return None


def _qc_verdict_passed(verdict) -> bool:
    if (not isinstance(verdict, dict) or verdict.get("pass") is not True
            or verdict.get("mechanical_pass") is not True
            or verdict.get("judge_pass") is not True
            or verdict.get("tier1_failures")
            or verdict.get("rubric_failures")
            or verdict.get("fabrication_failed")):
        return False
    rubric = verdict.get("rubric")
    if not isinstance(rubric, dict):
        return False
    for key in _QC_RUBRIC_DIMENSIONS:
        value = rubric.get(key)
        try:
            if value is None or float(value) < _QC_PASS_MIN_SCORE:
                return False
        except (TypeError, ValueError):
            return False
    return True


def _current_attempt_verdict(verdict, row: dict):
    """The verdict only when it belongs to the job's current QC attempt."""
    if not isinstance(verdict, dict):
        return None
    attempt = verdict.get("attempt")
    if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt > 0:
        try:
            expected = int(row.get("attempt_count") or 0) + 1
        except (TypeError, ValueError):
            expected = 1
        if attempt != expected:
            return None
    return verdict


def _qc_blocked_note(verdict) -> str:
    if verdict is None:
        return "Step 9 quality verdict has not been recorded yet"
    if _qc_verdict_passed(verdict):
        return ""
    parts = []
    if verdict.get("tier1_failures"):
        parts.append("Tier 1 checks failed: %s" % verdict["tier1_failures"])
    dims = [f.get("dimension") for f in verdict.get("rubric_failures") or []
            if isinstance(f, dict)]
    if dims:
        parts.append("rubric dimensions below %d or missing: %s"
                     % (_QC_PASS_MIN_SCORE, ", ".join(str(x) for x in dims)))
    if verdict.get("judge_pass") is not True:
        parts.append("judge pass is not true")
    if verdict.get("fabrication_failed"):
        parts.append("fabrication failure")
    return "; ".join(parts) or "Step 9 quality verdict did not pass"


# ---------------------------------------------------------------------------
# Off-pipeline statuses (held / blocked / failed): the driver must report the
# REAL state, never claim the run is done. These statuses are outside the linear
# FORWARD_ORDER step table, so step resolution returns nothing for them; the
# handlers below translate that nothing into an honest, non-zero report.
# ---------------------------------------------------------------------------
def _off_pipeline_report(row) -> tuple:
    """Return (message, done_flag) for a job NOT on the forward pipeline, or
    None when the status is a normal pipeline status. `complete` is handled by
    the caller (it is the legitimate terminal edge, not an off-pipeline state)."""
    status = row.get("status")
    if status == "queued_credit_out":
        return (
            "job is HELD on the credit-out queue (service: %s; resume_stage: %s). "
            "The step driver never advances a held job. Restore credits and run "
            "`podcast_state.py resume --job-id <id>`; the driver then picks up at "
            "the recorded resume_stage." % (
                row.get("queued_service") or "?",
                row.get("resume_stage") or "?"),
            False,
        )
    if status == "blocked_standing":
        return (
            "job is BLOCKED on the client's standing (the Step 1 standing "
            "pre-check refused it). Nothing is produced or deleted. When standing "
            "returns to YES the same idempotency_key resumes cleanly; until then "
            "the step driver emits no command.",
            False,
        )
    if status == "failed":
        return (
            "job is FAILED (terminal). failed_step: %s; last_error: %s. The step "
            "driver emits no command for a failed job; the runbook's failure "
            "handling (founder alert via alert-dedup.py) owns it from here." % (
                row.get("failed_step") or "?",
                (row.get("last_error") or "?")[:120]),
            False,
        )
    return None


# ---------------------------------------------------------------------------
# Required-outputs gate (verify)
# ---------------------------------------------------------------------------
def _verify_outputs(ps, db_path, job_id, row):
    """Run the required-outputs gate for the current status -> next status
    transition. Raises BlockedTransitionError (exit 3) naming every missing
    output. Mirrors podcast_state.check_transition's gate semantics, including
    the writer's preset resolution (live-connection payload lookup)."""
    status = row.get("status")
    off = _off_pipeline_report(row)
    if off is not None:
        # Held / blocked / failed: there is no forward edge to verify. Fail
        # loud with the REAL state instead of a silent VERIFY PASS.
        raise BlockedTransitionError(off[0])
    if status == "in_qc" or status in _QC_POST_STATUSES:
        verdict = _current_attempt_verdict(
            _latest_qc_verdict(ps, db_path, job_id), dict(row))
        if not _qc_verdict_passed(verdict):
            raise BlockedTransitionError(
                "cannot advance %s -> %s: Step 9 quality verdict has not passed (%s)"
                % (status, _next_status(ps, status) or "?",
                   _qc_blocked_note(verdict)))
    to_status = _next_status(ps, status)
    if to_status is None:
        return []  # terminal edge (complete): nothing owed forward
    preset = _resolve_preset(ps, db_path, job_id, row)
    flags = ps.preset_flags(preset)
    conn = ps.connect(db_path)
    try:
        db_row = conn.execute(
            "SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    finally:
        conn.close()
    missing = ps.missing_required_outputs(db_row, status, to_status, flags)
    if missing:
        raise BlockedTransitionError(
            "cannot advance %s -> %s: preset '%s' requires output(s) not yet "
            "recorded: %s. Set them with `podcast_state.py output`, or pass "
            "--force-waiver (audited) only for a test run."
            % (status, to_status, preset or "?", ", ".join(missing))
        )
    return missing


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------
def cmd_record_show_notes(args) -> int:
    """Persist Step 12.5 output and close its previously acquired receipt.

    The agent saves the model response locally, then this command validates the
    SOP contract, delegates the actual state mutation to podcast_state.py, and
    hashes that same file as the completion evidence.  Re-running after an
    interruption is safe: identical stored notes are retained; conflicting
    notes are refused instead of silently changing a pending publish.
    """
    path = Path(args.file)
    if not path.is_file():
        raise UsageError("--file must name the local show-notes response")
    try:
        notes = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise UsageError("could not read --file: %s" % exc) from exc
    if not 800 <= len(notes) <= 2500:
        raise UsageError("show notes must be 800-2500 characters")
    if "\u2014" in notes or "```" in notes:
        raise UsageError("show notes may not contain em dashes or code-fence markers")

    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    row = _load_job_row(ps, db_path, args.job_id)
    existing = (row.get("episode_description") or "").strip()
    if existing and existing != notes:
        raise StepDriverError(
            "show notes already persisted with different content; refusing to replace "
            "the pending publish description"
        )
    if not existing:
        result = subprocess.run(
            [sys.executable, _state_writer(), "--db-path", db_path, "output",
             "--job-id", args.job_id, "--field", "episode_description", "--value", notes],
            text=True, capture_output=True, check=False,
        )
        if result.returncode != 0:
            raise StepDriverError("podcast_state rejected show-notes output: %s" %
                                  (result.stderr.strip() or "unknown error"))

    checkpoint = _checkpoint(args.job_id, "12.5")
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json", "receipt",
         "complete", "--job-id", args.job_id, "--step", "12.5", "--action",
         checkpoint["action"], "--idempotency-key", checkpoint["idempotency_key"],
         "--result-file", str(path)],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("show-notes receipt was not completed: %s" %
                              (result.stderr.strip() or "unknown error"))
    out = {"job_id": args.job_id, "step": "12.5", "recorded": True,
           "receipt": json.loads(result.stdout or "{}")}
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("SHOW NOTES RECORDED: %s (Step 12.5 receipt complete)" % args.job_id)
    return EXIT_OK


_CONTENT_ARTIFACT_KIND = {
    3: "research-package", 4: "sizing", 5: "blueprint", 6: "draft",
    7: "improvement", 8: "read-aloud",
}


def _result_text(data: object) -> tuple[str, str]:
    """Extract the public model-router response without trusting its shape."""
    if isinstance(data, dict):
        text = data.get("text")
        model = data.get("model") or ""
        if isinstance(text, str) and text.strip():
            return text.strip(), str(model)
    if isinstance(data, str) and data.strip():
        return data.strip(), ""
    raise UsageError("content result must be a model_router JSON response with non-empty text")


def _json_text(text: str, label: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UsageError("%s must be JSON" % label) from exc
    if not isinstance(value, dict):
        raise UsageError("%s must be a JSON object" % label)
    return value


def _set_output_once(ps, db_path: str, job_id: str, field: str, value) -> None:
    """Use the sole writer and refuse a conflicting recovery result."""
    row = _load_job_row(ps, db_path, job_id)
    current = row.get(field)
    wanted = str(value)
    if current not in (None, ""):
        if str(current) != wanted:
            raise StepDriverError(
                "refusing to replace already-recorded %s during content recovery" % field
            )
        return
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "output",
         "--job-id", job_id, "--field", field, "--value", wanted],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("podcast_state rejected %s: %s" %
                              (field, result.stderr.strip() or "unknown error"))


def cmd_record_content(args) -> int:
    """Persist a content turn, its derived state, and its claimed receipt.

    The caller supplies the unmodified public JSON emitted by model_router.  A
    receipt must already be acquired, which means a resumed worker can never
    invoke a model again just to reconstruct local state.
    """
    try:
        step = int(args.step)
    except ValueError as exc:
        raise UsageError("--step must be an integer content step") from exc
    if step not in _CONTENT_ARTIFACT_KIND:
        raise UsageError("record-content supports only Steps 3 through 8")
    path = Path(args.file)
    if not path.is_file():
        raise UsageError("--file must name the saved model_router response")
    try:
        result_data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError("--file must contain model_router JSON") from exc
    text_value, model = _result_text(result_data)
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    checkpoint = _checkpoint(args.job_id, step)
    conn = ps.connect(db_path)
    try:
        receipt = conn.execute(
            "SELECT state FROM podcast_step_receipts WHERE job_id = ? AND step = ? AND action = ?",
            (args.job_id, str(step), checkpoint["action"]),
        ).fetchone()
    finally:
        conn.close()
    if receipt is None:
        raise StepDriverError("record-content requires the step receipt to be begun first")
    if receipt["state"] == "complete":
        out = {"job_id": args.job_id, "step": step, "disposition": "already_complete"}
        print(json.dumps(out, ensure_ascii=False) if args.json else "CONTENT ALREADY RECORDED")
        return EXIT_OK

    derived = {}
    if step == 3:
        package = _json_text(text_value, "research package")
        if not package.get("research_package"):
            raise UsageError("research package must contain research_package")
        derived["research_tool"] = "model_router:" + (model or "content")
    elif step == 4:
        sizing = _json_text(text_value, "sizing result")
        runtime = sizing.get("runtime_minutes")
        row = _load_job_row(ps, db_path, args.job_id)
        product = _job_product(row)
        lo_words, hi_words = _length_band_words(
            product, _cast_size(ps, db_path, args.job_id, row))
        wpm = _band_pacing()
        if (not isinstance(runtime, (int, float)) or isinstance(runtime, bool)
                or not lo_words <= float(runtime) * wpm <= hi_words):
            raise UsageError(
                "sizing result runtime_minutes must be between %s and %s minutes "
                "for %s (the band in config/bands.json)"
                % (_fmt_minutes(lo_words / float(wpm)),
                   _fmt_minutes(hi_words / float(wpm)), product))
        derived["runtime_minutes"] = runtime
    elif step == 5:
        blueprint = _json_text(text_value, "blueprint")
        title = blueprint.get("title") or blueprint.get("episode_title")
        if not isinstance(title, str) or not title.strip():
            raise UsageError("blueprint must contain a non-empty title")
        derived["episode_title"] = title.strip()
    elif step == 6:
        if len(text_value) < 40:
            raise UsageError("draft is too short to persist")
        derived["writing_model"] = model or "model_router:content"
    elif len(text_value) < 40:
        raise UsageError("content pass is too short to persist")

    artifact = {"step": step, "kind": _CONTENT_ARTIFACT_KIND[step],
                "text": text_value, "model": model}
    artifact_path = path.with_suffix(path.suffix + ".artifact.json")
    artifact_path.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json", "artifact",
         "--job-id", args.job_id, "--step", str(step), "--kind",
         _CONTENT_ARTIFACT_KIND[step], "--file", str(artifact_path)],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("artifact persistence refused: %s" %
                              (result.stderr.strip() or "unknown error"))
    for field, value in derived.items():
        _set_output_once(ps, db_path, args.job_id, field, value)
    completed = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json", "receipt",
         "complete", "--job-id", args.job_id, "--step", str(step), "--action",
         checkpoint["action"], "--idempotency-key", checkpoint["idempotency_key"],
         "--result-file", str(path)], text=True, capture_output=True, check=False,
    )
    if completed.returncode != 0:
        raise StepDriverError("content receipt was not completed: %s" %
                              (completed.stderr.strip() or "unknown error"))
    out = {"job_id": args.job_id, "step": step, "recorded": True,
           "derived": derived, "artifact": json.loads(result.stdout or "{}"),
           "receipt": json.loads(completed.stdout or "{}")}
    print(json.dumps(out, ensure_ascii=False) if args.json else "CONTENT RECORDED")
    return EXIT_OK


def _claim_is_runnable(ps, db_path: str, job_id: str, step) -> bool:
    checkpoint = _checkpoint(job_id, step)
    conn = ps.connect(db_path)
    try:
        receipt = conn.execute(
            "SELECT state FROM podcast_step_receipts WHERE job_id = ? AND step = ? AND action = ?",
            (job_id, str(step), checkpoint["action"]),
        ).fetchone()
    finally:
        conn.close()
    if receipt is None:
        raise StepDriverError("Step %s requires its receipt to be begun first" % step)
    return receipt["state"] != "complete"


def _complete_checkpoint(db_path: str, job_id: str, step, evidence: Path) -> dict:
    checkpoint = _checkpoint(job_id, step)
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json", "receipt",
         "complete", "--job-id", job_id, "--step", str(step), "--action",
         checkpoint["action"], "--idempotency-key", checkpoint["idempotency_key"],
         "--result-file", str(evidence)], text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("Step %s receipt was not completed: %s" %
                              (step, result.stderr.strip() or "unknown error"))
    return json.loads(result.stdout or "{}")


def _record_boundary_artifact(db_path: str, job_id: str, step, kind: str,
                              evidence: Path) -> dict:
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json", "artifact",
         "--job-id", job_id, "--step", str(step), "--kind", kind, "--file", str(evidence)],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("Step %s artifact was refused: %s" %
                              (step, result.stderr.strip() or "unknown error"))
    return json.loads(result.stdout or "{}")


def _job_record(ps, db_path: str, job_id: str, *, link_back_verified: bool = False) -> dict:
    row = _load_job_row(ps, db_path, job_id)
    return {key: value for key, value in row.items() if value is not None} | {
        "job_id": job_id,
        "field_writeback_verified": link_back_verified,
    }


def cmd_record_blend(args) -> int:
    """Resolve and record the Step 2 governing blend directive artifact."""
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    row = _load_job_row(ps, db_path, args.job_id)
    resolved = _ensure_blend_directive(ps, db_path, args.job_id, row)
    out = {
        "job_id": args.job_id,
        "step": 2,
        "kind": _BLEND_ARTIFACT_KIND,
        "style_engine": resolved.get("style_engine"),
        "persona_id": resolved.get("persona_id"),
        "blend_directive": resolved.get("blend_directive"),
        "recorded": True,
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("BLEND DIRECTIVE RECORDED: %s" % args.job_id)
    return EXIT_OK


def cmd_record_qc(args) -> int:
    """Combine the Tier 1 mechanical result and the judge reply into the Step 9
    quality verdict artifact, and record the attempt with qc-attempt-gate.py."""
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    row = _load_job_row(ps, db_path, args.job_id)
    mech_path = Path(args.mechanical)
    judge_path = Path(args.judge)
    if not mech_path.is_file():
        raise UsageError("--mechanical must name the saved Tier 1 mechanical JSON")
    if not judge_path.is_file():
        raise UsageError("--judge must name the saved model_router judge response")
    try:
        mechanical = json.loads(mech_path.read_text(encoding="utf-8"))
        judge_response = json.loads(judge_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError("cannot read the QC inputs: %s" % exc) from exc
    verdict = _build_qc_verdict(mechanical, judge_response)
    work_dir = Path(args.work_dir or (_engine_state_dir() / "jobs" / args.job_id))
    work_dir.mkdir(parents=True, exist_ok=True)
    verdict["style"] = row.get("style")
    verdict["product"] = _job_product(row)
    gate = _run_qc_attempt_gate(db_path, args.job_id, verdict, work_dir)
    verdict["gate_action"] = gate.get("action")
    verdict["attempt"] = gate.get("attempt")
    if gate.get("action") is not None:
        expected = "ACCEPT" if verdict["pass"] else None
        if verdict["pass"] and gate.get("action") != expected:
            verdict["pass"] = False
            verdict["gate_mismatch"] = "attempt gate did not ACCEPT a passing verdict"
        if not verdict["pass"] and gate.get("action") == "ACCEPT":
            verdict["pass"] = False
            verdict["gate_mismatch"] = "attempt gate ACCEPTED a failing verdict"
    verdict["recorded_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    existing = _qc_verdict_kind_count(ps, db_path, args.job_id)
    if not isinstance(verdict.get("attempt"), int) or verdict.get("attempt") < 1:
        verdict["attempt"] = existing + 1
    kind = _QC_VERDICT_KINDS if existing == 0 else "%s-%d" % (_QC_VERDICT_KINDS, existing + 1)
    verdict_path = work_dir / "step-9-qc-verdict.json"
    verdict_path.write_text(json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, _state_writer(), "--db-path", db_path, "--json",
         "artifact", "--job-id", args.job_id, "--step", "9", "--kind", kind,
         "--file", str(verdict_path)],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise StepDriverError("QC verdict artifact was refused: %s"
                              % (result.stderr.strip() or "unknown error"))
    out = {
        "job_id": args.job_id,
        "step": 9,
        "kind": kind,
        "pass": verdict["pass"],
        "gate_action": verdict.get("gate_action"),
        "attempt": verdict.get("attempt"),
        "blocked_reason": _qc_blocked_note(verdict) if not verdict["pass"] else "",
        "verdict_file": str(verdict_path),
        "artifact": json.loads(result.stdout or "{}"),
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("QC VERDICT %s: %s" % ("PASS" if verdict["pass"] else "FAIL", args.job_id))
    return EXIT_OK


def _boundary_command(env_name: str, default: list[str]) -> list[str]:
    """Client-owned executable override used only for controlled harnesses.

    Production leaves these variables unset and reaches the canonical CAF /
    enrollment modules.  The override makes a hermetic acceptance harness test
    the driver's real work-order and receipt paths without provider calls.
    """
    configured = os.environ.get(env_name, "").strip()
    return shlex.split(configured) if configured else default


def _link_back_contacts(ps, db_path: str, job_id: str, row: dict) -> list:
    """The job contact plus every included guest contact, deduped in order."""
    contacts = []
    job_contact = str(row.get("contact_id") or "").strip()
    if job_contact:
        contacts.append(job_contact)
    for speaker in _included_guest_rows(ps, db_path, job_id):
        contact_id = str(speaker.get("contact_id") or "").strip()
        if contact_id and contact_id not in contacts:
            contacts.append(contact_id)
    if not contacts:
        raise StepDriverError("Step 16 has no contact record to link back to")
    return contacts


def _run_delivery_link_check(db_path: str, job_id: str, work_dir: Path) -> dict:
    """Run delivery_tracker.py verify-link --job-id just before delivery.

    The tracker reads the job database through PODCAST_DB_PATH, so the driver
    passes its own database path in the child environment.
    """
    command = _boundary_command(
        "PODCAST_DELIVERY_CHECK_CMD",
        [sys.executable, _script("delivery_tracker.py"), "verify-link"]) + [
        "--job-id", job_id]
    env = dict(os.environ)
    env["PODCAST_DB_PATH"] = db_path
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              timeout=300, check=False, env=env)
    except Exception as exc:  # noqa: BLE001 - fail closed before delivery
        return {"ok": False, "returncode": None,
                "detail": "delivery link check could not run: %s" % exc}
    public = None
    if proc.stdout:
        try:
            public = json.loads(proc.stdout)
        except ValueError:
            public = None
    detail = (proc.stderr or proc.stdout or "").strip()[:300]
    out = {"ok": proc.returncode == EXIT_OK, "returncode": proc.returncode,
           "detail": detail}
    if isinstance(public, dict):
        out["status"] = public.get("status")
        out["state"] = public.get("state")
        out["matched"] = public.get("matched")
        if public.get("reason"):
            out["reason"] = public.get("reason")
        if public.get("error"):
            out["error"] = public.get("error")
    evidence = work_dir / "step-17-delivery-link-check.json"
    try:
        evidence.write_text(json.dumps({"returncode": proc.returncode,
                                        "output": public}, ensure_ascii=False),
                            encoding="utf-8")
    except OSError:
        pass
    return out


def cmd_link_back(args) -> int:
    """Execute the established CAF field-layer Step 16, with no prose shim."""
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    if not _claim_is_runnable(ps, db_path, args.job_id, 16):
        print(json.dumps({"job_id": args.job_id, "step": 16,
                          "disposition": "already_complete"}))
        return EXIT_OK
    row = _load_job_row(ps, db_path, args.job_id)
    required = ("episode_title", "episode_description", "episode_package_url",
                "speech_script_url", "podbean_permalink")
    missing = [field for field in required if not row.get(field)]
    if missing:
        raise StepDriverError("Step 16 cannot build link-back values; missing: " + ", ".join(missing))
    values = {
        "contact.podcast_survey_episode_title": row["episode_title"],
        "contact.podcast_survey_episode_description": row["episode_description"],
        "contact.finish_podcast_google_doc_link": row["episode_package_url"],
        "contact.podcast_transcript_link": row["speech_script_url"],
        "contact.podcast_survey_episode_url": row["podbean_permalink"],
    }
    if row.get("book_teaser_url"):
        values["contact.book_teaser"] = row["book_teaser_url"]
    work_dir = Path(args.work_dir or (Path(args.state_dir) / "jobs" / args.job_id))
    work_dir.mkdir(parents=True, exist_ok=True)
    contacts = _link_back_contacts(ps, db_path, args.job_id, row)
    results = []
    for position, contact_id in enumerate(contacts):
        suffix = "" if len(contacts) == 1 else "-%d" % (position + 1)
        values_file = work_dir / ("step-16-link-back-values%s.json" % suffix)
        values_file.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
        command = _boundary_command("PODCAST_FIELD_LAYER_CMD",
                                    [sys.executable, "-m", "caf.field_layer.cli"]) + ["--json", "--state-dir",
                   args.state_dir, "--payload-location-id", row["location_id"], "write-back",
                   "--contact-id", contact_id, "--values-file", str(values_file)]
        result = subprocess.run(command, cwd=str(_SCRIPTS_DIR), text=True,
                                capture_output=True, check=False)
        try:
            public = json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            public = {}
        if (result.returncode != 0 or public.get("status") != "ok"
                or public.get("read_back_pass") is not True):
            raise StepDriverError(
                "Step 16 field write/read-back failed for contact %s: %s"
                % (contact_id,
                   result.stderr.strip() or result.stdout.strip() or "unknown error"))
        results.append({"contact_id": contact_id, **public})
    evidence_payload = results[0] if len(results) == 1 else {"contacts": results}
    evidence = work_dir / "step-16-link-back-result.json"
    evidence.write_text(json.dumps(evidence_payload, ensure_ascii=False),
                        encoding="utf-8")
    artifact = _record_boundary_artifact(db_path, args.job_id, 16, "link-back", evidence)
    receipt = _complete_checkpoint(db_path, args.job_id, 16, evidence)
    out = {"job_id": args.job_id, "step": 16, "link_back_verified": True,
           "contacts": contacts, "artifact": artifact, "receipt": receipt}
    print(json.dumps(out, ensure_ascii=False) if args.json else "LINK-BACK RECORDED")
    return EXIT_OK


def cmd_terminal_action(args) -> int:
    """Run Step 17's mode-owned terminal action from durable job state."""
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    if not _claim_is_runnable(ps, db_path, args.job_id, 17):
        print(json.dumps({"job_id": args.job_id, "step": 17,
                          "disposition": "already_complete"}))
        return EXIT_OK
    row = _load_job_row(ps, db_path, args.job_id)
    work_dir = Path(args.work_dir or (Path(args.state_dir) / "jobs" / args.job_id))
    work_dir.mkdir(parents=True, exist_ok=True)
    if row.get("mode") == "personal_podcast_style":
        record_file = work_dir / "step-17-episode-record.json"
        record_file.write_text(json.dumps(_job_record(ps, db_path, args.job_id), ensure_ascii=False),
                               encoding="utf-8")
        # personal_spreadsheet.py defines --json on its subcommands, so it
        # must follow the append subcommand or argparse exits 2.
        command = _boundary_command("PODCAST_PERSONAL_SPREADSHEET_CMD",
                                    [sys.executable, _script("personal_spreadsheet.py")]) + [
                   "--state-dir", args.state_dir, "append", "--json",
                   "--client-id", row["client_id"], "--record-file", str(record_file),
                   "--mode", "personal_podcast_style"]
        kind = "running-spreadsheet"
    else:
        conn = ps.connect(db_path)
        try:
            proof = conn.execute(
                "SELECT 1 FROM podcast_step_artifacts WHERE job_id = ? AND step = '16' AND kind = 'link-back'",
                (args.job_id,),
            ).fetchone()
        finally:
            conn.close()
        if proof is None:
            raise StepDriverError("Step 17 enrollment refused: no verified Step 16 link-back artifact")
        # The delivery link check runs here, after link-back and just before
        # the enrollment that triggers guest delivery: a mismatch holds delivery.
        delivery_check = _run_delivery_link_check(db_path, args.job_id, work_dir)
        if not delivery_check.get("ok"):
            raise StepDriverError(
                "Step 17 delivery link check did not pass (exit %s): %s. Delivery "
                "is held; fix the episode link and run again."
                % (delivery_check.get("returncode"),
                   delivery_check.get("reason") or delivery_check.get("error")
                   or delivery_check.get("detail") or "link not matched"))
        job_file = work_dir / "step-17-enrollment-job.json"
        job_file.write_text(json.dumps(_job_record(ps, db_path, args.job_id,
                                                   link_back_verified=True), ensure_ascii=False),
                            encoding="utf-8")
        command = _boundary_command("PODCAST_ENROLLMENT_CMD",
                                    [sys.executable, _script("caf", "enrollment", "enroll.py")]) + ["enroll",
                   "--job", str(job_file), "--state", str(Path(args.state_dir) / "ghl-state.json")]
        kind = "workflow-enrollment"
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise StepDriverError("Step 17 terminal action failed: " +
                              (result.stderr.strip() or result.stdout.strip() or "unknown error"))
    evidence = work_dir / "step-17-terminal-result.json"
    try:
        public = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise StepDriverError("Step 17 returned non-JSON evidence") from exc
    if row.get("mode") == "interview_style_podcast" and public.get("verified") is not True:
        raise StepDriverError("Step 17 enrollment returned without verified evidence")
    evidence.write_text(json.dumps(public, ensure_ascii=False), encoding="utf-8")
    artifact = _record_boundary_artifact(db_path, args.job_id, 17, kind, evidence)
    receipt = _complete_checkpoint(db_path, args.job_id, 17, evidence)
    out = {"job_id": args.job_id, "step": 17, "kind": kind,
           "artifact": artifact, "receipt": receipt}
    if row.get("mode") != "personal_podcast_style":
        out["delivery_link_check"] = delivery_check
    print(json.dumps(out, ensure_ascii=False) if args.json else "TERMINAL ACTION RECORDED")
    return EXIT_OK


def _record_publish_timestamp(db_path: str, job_id: str, value: str) -> dict:
    """Record a scheduled release time once so later steps know it is not live yet."""
    cmd = [sys.executable, _state_writer(), "--db-path", db_path, "--json",
           "output", "--job-id", job_id, "--field", "publish_timestamp",
           "--value", value]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                              check=False)
    except Exception as exc:  # noqa: BLE001 - fail closed
        return {"recorded": False, "detail": "output could not run: %s" % exc}
    if proc.returncode != EXIT_OK:
        return {"recorded": False,
                "detail": (proc.stderr or proc.stdout or "").strip()[:300]
                          or "output exited %s" % proc.returncode}
    try:
        current = _load_job_row(_podcast_state(), db_path, job_id)
    except Exception as exc:  # noqa: BLE001
        return {"recorded": False, "detail": "readback failed: %s" % exc}
    if str(current.get("publish_timestamp") or "") != value:
        return {"recorded": False, "detail": "publish_timestamp did not read back"}
    return {"recorded": True}


def _run_share_kit(job_id: str, db_path: str) -> dict:
    """Best-effort share kit after an episode is live; never blocks delivery."""
    command = _boundary_command(
        "PODCAST_SHARE_KIT_CMD",
        [sys.executable, _script("share_kit.py")]) + [
        "--job-id", job_id, "--db-path", db_path, "--json"]
    try:
        proc = subprocess.run(command, capture_output=True, text=True,
                              timeout=600, check=False)
    except Exception as exc:  # noqa: BLE001 - a kit failure never blocks delivery
        return {"ok": False, "detail": "share kit could not run: %s" % exc}
    public = None
    if proc.stdout:
        try:
            public = json.loads(proc.stdout)
        except ValueError:
            public = None
    out = {"ok": proc.returncode == EXIT_OK, "returncode": proc.returncode}
    if isinstance(public, dict):
        out["status"] = public.get("status")
        out["disposition"] = public.get("disposition")
        if public.get("contacts"):
            out["contacts"] = public.get("contacts")
        if public.get("error"):
            out["error"] = public.get("error")
    if not out["ok"]:
        out["detail"] = (proc.stderr or proc.stdout or "").strip()[:300]
    return out


def cmd_next(args) -> int:
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    row = _load_job_row(ps, db_path, args.job_id)
    payload = _load_payload(ps, db_path, args.job_id)
    flags = _resolve_preset_flags(ps, db_path, args.job_id, row)

    # STEP 1 standing pre-check: before any Step 2-plus work (and any spend)
    # ask the existing standing-check endpoint. Not in good standing blocks the
    # job; an unreachable endpoint is fail-OPEN here and noted.
    standing_note = ""
    if str(row.get("status") or "") == "received":
        standing = _standing_check(row, payload)
        if standing.get("verdict") == "not_in_good_standing":
            recorded = _block_job_standing(db_path, args.job_id)
            note = ("you are not in good standing: nothing is produced or spent. "
                    "The job is held in blocked_standing until standing returns "
                    "to YES; blocked_standing %s"
                    % ("recorded" if recorded.get("recorded") else
                       "not recorded: %s" % (recorded.get("detail") or "unknown")))
            out = {
                "job_id": args.job_id,
                "status": "blocked_standing" if recorded.get("recorded") else row.get("status"),
                "step": None,
                "name": None,
                "done": False,
                "command": None,
                "standing": "not_in_good_standing",
                "blocked_standing": recorded,
                "note": note,
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO NEXT STEP (job %s is not in good standing)" % args.job_id)
                print("  %s" % note)
            return EXIT_REFUSED
        if standing.get("verdict") == "unreachable":
            standing_note = ("standing pre-check unreachable (fail-open): %s"
                             % (standing.get("detail") or "unknown"))

    # F26: a job paused at a gate emits no step. For duo and roundtable, an
    # included guest without a ready voice sample sets waiting_voice here.
    product = _job_product(row)
    cast_size = _cast_size(ps, db_path, args.job_id, row)
    gate = _gate_state(ps, db_path, args.job_id, row, product)
    if gate["gate"] != _GATE_NONE:
        gate_out = _gate_status_out(args.job_id, row, gate["gate"], gate["note"])
        if standing_note:
            gate_out["standing_check"] = standing_note
        print(json.dumps(gate_out, ensure_ascii=False))
        return EXIT_OK

    status = str(row.get("status") or "")
    if status == "in_qc":
        verdict = _current_attempt_verdict(
            _latest_qc_verdict(ps, db_path, args.job_id), row)
        if verdict is not None:
            if _qc_verdict_passed(verdict):
                note = (
                    "Step 9 quality verdict passed for job %s; run "
                    "`podcast_state.py advance --job-id %s --to generating_art` "
                    "and call next again." % (args.job_id, args.job_id))
                out = {
                    "job_id": args.job_id,
                    "status": status,
                    "step": None,
                    "name": None,
                    "done": False,
                    "command": None,
                    "qc_verdict": "pass",
                    "advance_to": "generating_art",
                    "note": note,
                }
                if args.json:
                    print(json.dumps(out, ensure_ascii=False))
                else:
                    print("NO RUNBOOK STEP OWED (job %s at %s)" % (args.job_id, status))
                    print("  %s" % note)
                return EXIT_OK
            decision = verdict.get("gate_action")
            advance_to = None if decision == "STOP_NOTIFY_FOUNDER" else "writing"
            note = (
                "Step 9 quality verdict FAILED for job %s: %s. Step 10 and later "
                "are not emitted while the verdict has not passed.%s"
                % (args.job_id, _qc_blocked_note(verdict),
                   " Targeted revision: run `podcast_state.py advance --job-id %s "
                   "--to writing` and call next again." % args.job_id
                   if advance_to else
                   " Three-strike cap reached: mark the job failed and notify the "
                   "founder through alert-dedup.py."))
            out = {
                "job_id": args.job_id,
                "status": status,
                "step": None,
                "name": None,
                "done": False,
                "command": None,
                "qc_verdict": "fail",
                "decision": decision,
                "advance_to": advance_to,
                "note": note,
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO NEXT STEP (job %s failed Step 9 quality control)" % args.job_id)
                print("  %s" % note)
            return EXIT_OK if advance_to else EXIT_REFUSED
    if status in _QC_POST_STATUSES:
        verdict = _current_attempt_verdict(
            _latest_qc_verdict(ps, db_path, args.job_id), row)
        if not _qc_verdict_passed(verdict):
            note = (
                "Step 9 quality verdict has not passed for job %s: %s. No Step 10 "
                "or later command is emitted until a passing verdict is recorded."
                % (args.job_id, _qc_blocked_note(verdict)))
            out = {
                "job_id": args.job_id,
                "status": status,
                "step": None,
                "name": None,
                "done": False,
                "command": None,
                "qc_verdict": "missing" if verdict is None else "fail",
                "note": note,
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO NEXT STEP (job %s has no passing Step 9 verdict)" % args.job_id)
                print("  %s" % note)
            return EXIT_TRANSITION

    current = _current_step(ps, db_path, args.job_id, row, flags)
    step = _next_step(ps, db_path, args.job_id, row, current)

    scheduled_at = (_scheduled_live_at(row, payload)
                    if flags.get("publish_podbean") is True else None)
    if scheduled_at is not None and status in ("publishing", "enrolling", "complete"):
        if status != "publishing" or step not in (12, "12.5", 13, 14, 15):
            goes_live = scheduled_at.isoformat(timespec="seconds")
            note = (
                "job %s has a scheduled release that goes live at %s; it is not "
                "treated as live until then, so no link-back, delivery or share "
                "kit step is emitted before its time."
                % (args.job_id, goes_live))
            out = {
                "job_id": args.job_id,
                "status": status,
                "step": None,
                "name": None,
                "done": False,
                "command": None,
                "scheduled": True,
                "goes_live_at": goes_live,
                "note": note,
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO NEXT STEP (job %s is scheduled for %s)" % (args.job_id, goes_live))
                print("  %s" % note)
            return EXIT_OK

    if step is None:
        # A held, blocked-on-standing, or failed job carries NO step: report the
        # REAL state with a non-zero exit. Never claim such a job is complete.
        off = _off_pipeline_report(row)
        if off is not None:
            out = {
                "job_id": args.job_id,
                "status": row.get("status"),
                "step": None,
                "name": None,
                "done": False,
                "command": None,
                "note": off[0],
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO NEXT STEP (job %s is %s)"
                      % (args.job_id, row.get("status")))
                print("  %s" % off[0])
            return EXIT_REFUSED
        # A PIPELINE status with no step owed: the job's preset flags skip the
        # remaining work of this status (N1). This is NOT an error and NOT a
        # terminal edge: the writer's gate is already satisfied, so the runbook
        # move is a plain `podcast_state.py advance`, then call `next` again.
        status = row.get("status")
        if status in STEPS_BY_STATUS:
            preset_name = _resolve_preset(ps, db_path, args.job_id, row) or "?"
            advance_to = _next_status(ps, status)
            note = (
                "no runbook step is owed at status '%s' for preset '%s': the "
                "preset's flags skip the remaining work of this status (a "
                "document-only preset orders no cover, audio, media store, "
                "publish, or link-back). The writer's required-outputs gate for "
                "this transition is already satisfied; run `podcast_state.py "
                "advance --job-id %s --to %s` and call next again."
                % (status, preset_name, args.job_id, advance_to or "?")
            )
            out = {
                "job_id": args.job_id,
                "status": status,
                "step": None,
                "name": None,
                "done": False,
                "command": None,
                "note": note,
                "advance_to": advance_to,
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO RUNBOOK STEP OWED (job %s at %s, preset %s)"
                      % (args.job_id, status, preset_name))
                print("  %s" % note)
            return EXIT_OK
        raise StepDriverError(
            "job %s has status '%s', which is not a pipeline status the step "
            "driver can sequence" % (args.job_id, row.get("status"))
        )

    if step == 15:
        # F41: prove the publish destination, and never re-send an uncertain
        # publish, right before the Step 15 command is emitted.
        blocked = _publish_guard(ps, db_path, args.job_id, row)
        if blocked is not None:
            out = {
                "job_id": args.job_id,
                "status": row.get("status"),
                "step": 15,
                "name": STEP_NAMES.get(15, ""),
                "done": False,
                "command": None,
                "held": True,
                "hold_reason": blocked["hold_reason"],
                "hold": blocked["hold"],
                "alert": blocked["alert"],
                "note": blocked["note"],
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False))
            else:
                print("NO NEXT STEP (job %s held before Step 15)" % args.job_id)
                print("  %s" % blocked["note"])
            return EXIT_REFUSED
        # Remember a future release time on the job row so later steps still
        # know the episode is scheduled (the payload is purged at complete).
        if not row.get("publish_timestamp"):
            planned = _release_date_arg((payload or {}).get("publish_timestamp"))
            planned_at = _parse_publish_time(planned)
            if planned and planned_at is not None and planned_at > datetime.now(timezone.utc):
                recorded_at = _record_publish_timestamp(db_path, args.job_id, planned)
                if not recorded_at.get("recorded"):
                    raise StepDriverError(
                        "could not record the scheduled release time for job %s: %s"
                        % (args.job_id, recorded_at.get("detail") or "unknown"))

    if step == 11 and product in _PRODUCTS_WITH_GUESTS:
        # F26: the guest's voice may only say what that guest told us. After
        # the script's quality check passed and before Step 11, the engine
        # checks every guest turn itself; the guest has nothing more to do.
        checked = _run_guest_words_check(args.job_id, db_path)
        if checked.get("returncode") == _GUEST_WORDS_REVIEW_EXIT:
            recorded = _set_job_gate(ps, db_path, args.job_id,
                                     _GATE_WAITING_REVIEW)
            case = _open_review_case(db_path, args.job_id)
            note = ("guest words check exited 6; gate waiting_review %s; review "
                    "case %s"
                    % ("recorded" if recorded.get("recorded") else
                       "not recorded: %s" % (recorded.get("detail") or "unknown"),
                       "opened" if case.get("opened") else
                       "not opened: %s" % (case.get("detail") or "unknown")))
            out = _gate_status_out(args.job_id, row, _GATE_WAITING_REVIEW, note)
            out["case"] = case
            print(json.dumps(out, ensure_ascii=False))
            return EXIT_OK
        if checked.get("returncode") != EXIT_OK:
            raise StepDriverError(
                "guest_words_check.py did not pass before Step 11 (exit %s): %s"
                % (checked.get("returncode"),
                   checked.get("detail") or "unknown error"))

    blend_directive = None
    if step in _BLEND_PROMPT_STEPS:
        blend_directive = _ensure_blend_directive(
            ps, db_path, args.job_id, row).get("blend_directive")
    share_kit_result = None
    if step == 18:
        # The finished link and share kit go out once the episode is live
        # (status complete, past any scheduled release). A share kit failure is
        # reported and never blocks delivery.
        share_kit_result = _run_share_kit(args.job_id, db_path)
    required_cast = None
    if product in _PRODUCTS_WITH_GUESTS:
        required_cast = _required_cast_size(product, ps, db_path, args.job_id)
    command = _emit_step_command(step, args.job_id, row, payload, flags,
                                 cast_size, db_path=args.db_path,
                                 blend_directive=blend_directive,
                                 required_cast_size=required_cast)
    step_status = STATUS_BY_STEP.get(step, row.get("status"))
    name = STEP_NAMES.get(step, "")
    out = {
        "job_id": args.job_id,
        "status": row.get("status"),
        "step": step,
        "name": name,
        "step_status": step_status,
        "command": command,
        "content_step": step in CONTENT_STEPS,
        "checkpoint": _checkpoint(args.job_id, step),
    }
    if standing_note:
        out["standing_check"] = standing_note
    if share_kit_result is not None:
        out["share_kit"] = share_kit_result
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        kind = "CONTENT" if step in CONTENT_STEPS else "DETERMINISTIC"
        # Show the JOB's own status (the state machine's truth); the step's
        # owning status rides along in the JSON as step_status.
        line = "STEP %s %s [%s | job status %s" % (
            step, name.upper(), kind, row.get("status"))
        if step_status != row.get("status"):
            line += ", step %s's status %s" % (step, step_status)
        print(line + "]")
        print("  %s" % command)
        if step in CONTENT_STEPS:
            print("  (content step: fill the model_router route payload from the runbook)")
    return EXIT_OK


def cmd_verify(args) -> int:
    ps = _podcast_state()
    db_path = args.db_path or ps.resolve_db_path()
    row = _load_job_row(ps, db_path, args.job_id)
    try:
        missing = _verify_outputs(ps, db_path, args.job_id, row)
    except BlockedTransitionError as exc:
        if args.json:
            print(json.dumps({"job_id": args.job_id, "ok": False,
                              "error": "missing_required_outputs",
                              "detail": str(exc)}, ensure_ascii=False))
        else:
            print("VERIFY FAIL: %s" % exc)
        return EXIT_TRANSITION
    if args.json:
        print(json.dumps({"job_id": args.job_id, "ok": True,
                          "missing": missing}, ensure_ascii=False))
    else:
        print("VERIFY PASS: %s outputs are recorded for the next transition"
              % args.job_id)
    return EXIT_OK


def cmd_list_steps(args) -> int:
    rows = []
    if args.job_id:
        ps = _podcast_state()  # job-position mode REQUIRES the sibling module
        db_path = args.db_path or ps.resolve_db_path()
        row = _load_job_row(ps, db_path, args.job_id)
        flags = _resolve_preset_flags(ps, db_path, args.job_id, row)
        current = _current_step(ps, db_path, args.job_id, row, flags)
        next_step = _next_step(ps, db_path, args.job_id, row, current)
        rows.append({
            "job_id": args.job_id,
            "status": row.get("status"),
            "current_step": current,
            "next_step": next_step,
        })
    else:
        for step in list(range(1, 13)) + ["12.5"] + list(range(13, 19)):
            rows.append({
                "step": step,
                "name": STEP_NAMES.get(step, ""),
                "status": STATUS_BY_STEP.get(step, ""),
                "content": step in CONTENT_STEPS,
            })
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    else:
        if args.job_id:
            r = rows[0]
            print("job %s status=%s current_step=%s next_step=%s"
                  % (r["job_id"], r["status"], r["current_step"], r["next_step"]))
        else:
            for r in rows:
                kind = "content" if r["content"] else "deterministic"
                print("  Step %4s  %-38s  %-16s  %s"
                      % (r["step"], r["name"], r["status"], kind))
    return EXIT_OK


def cmd_self_test(args) -> int:
    """Hermetic offline battery. No network, no live DB. Verifies the step
    table, the step resolution, and the emitted-command shapes."""
    ok = True

    def check(label: str, cond: bool) -> None:
        nonlocal ok
        ok = ok and bool(cond)
        print("  [%s] %s" % ("PASS" if cond else "FAIL", label))

    check("18 canonical steps plus persisted Step 12.5", \
          len([s for s in STEP_NAMES if isinstance(s, int)]) == 18
          and "12.5" in STEP_NAMES)
    check("status mapping covers 2..18",
          all(n in STATUS_BY_STEP for n in range(2, 19)))
    check("writing hosts the content block",
          STEPS_BY_STATUS["writing"] == [2, 4, 5, 6, 7, 8])
    check("publishing hosts 12, 12.5, and 13..16",
          STEPS_BY_STATUS["publishing"] == [12, "12.5", 13, 14, 15, 16])

    # Step resolution against a fake row (no DB).
    fake = {
        "status": "writing", "mode": "personal_podcast_style",
        "style": "vulnerable", "episode_title": None, "writing_model": None,
        "episode_package_url": None, "book_teaser_url": None,
        "mp3_media_url": None, "cover_image_url": None, "podbean_permalink": None,
        "episode_description": None,
    }
    check("writing starts at step 2", _current_step(None, "", "", fake) == 2)
    fake2 = dict(fake, episode_title="A title", writing_model="kimi-2.6")
    check("writing after draft stays in writing block",
          _current_step(None, "", "", fake2) == 6)

    pub = {
        "status": "publishing", "mode": "personal_podcast_style",
        "style": "vulnerable", "episode_package_url": None, "book_teaser_url": None,
        "mp3_media_url": None, "cover_image_url": None, "podbean_permalink": None,
    }
    check("publishing starts at step 12", _current_step(None, "", "", pub) == 12)
    pub2 = dict(pub, episode_package_url="https://x/pkg",
                mp3_media_url="https://x/a.mp3", cover_image_url="https://x/c.jpg")
    # Preset-gated step emission (N1): the full-producing flag set (solo) keeps
    # the media ordering; the step table below asserts every skip.
    SOLO = {"render_audio": True, "publish_podbean": True, "book_teaser": False,
            "store_media": True, "link_back": True,
            "workflow_enrollment": False, "running_spreadsheet_update": True}
    check("publishing with documents but no show notes -> 12.5",
          _current_step(None, "", "", pub2, SOLO) == "12.5")
    pub3 = dict(pub2, episode_description="x" * 800)
    check("publishing with media and show notes but no permalink -> 15",
          _current_step(None, "", "", pub3, SOLO) == 15)
    SEASON = {"render_audio": False, "publish_podbean": False,
              "book_teaser": False, "store_media": False, "link_back": False,
              "workflow_enrollment": False, "running_spreadsheet_update": False}
    ASSET = {"render_audio": False, "publish_podbean": False,
             "book_teaser": "conditional_interview_source", "store_media": True,
             "link_back": True, "workflow_enrollment": False,
             "running_spreadsheet_update": False}
    check("N1: empty flags fail closed (no step emitted)",
          _current_step(None, "", "", pub2, {}) is None)
    check("N1: season_strategy docs-only publishing owes NO step",
          _current_step(None, "", "", pub2, SEASON) is None)
    check("N1: season_strategy without docs still renders them (12)",
          _current_step(None, "", "", dict(pub), SEASON) == 12)
    check("N1: episode_asset_pack skips publish, still links back (16)",
          _current_step(None, "", "", dict(pub2, episode_description="x" * 800), ASSET) == 16)
    check("N1: episode_asset_pack still stores regenerated media (14)",
          _current_step(None, "", "", dict(pub, episode_package_url="https://x/p",
                                              episode_description="x" * 800),
                        ASSET) == 14)
    art_off = dict(pub, status="generating_art")
    audio_off = dict(pub, status="producing_audio")
    check("N1: generating_art with no media flags owes no step",
          _current_step(None, "", "", art_off, SEASON) is None)
    check("N1: generating_art with render_audio True emits 10",
          _current_step(None, "", "", art_off, SOLO) == 10)
    # Step 10 is gated on produces_media (mirrors the writer's cover gate), so
    # a preset that STORES media but never renders audio (episode_asset_pack)
    # still owes the cover the writer's transition gate demands.
    check("N1: generating_art with store_media only still emits 10",
          _current_step(None, "", "", art_off, ASSET) == 10)
    check("N1: producing_audio with render_audio False owes no step",
          _current_step(None, "", "", audio_off, SEASON) is None
          and _current_step(None, "", "", audio_off, ASSET) is None)
    check("N1: producing_audio with render_audio True emits 11",
          _current_step(None, "", "", audio_off, SOLO) == 11)
    enr = dict(pub, status="enrolling")
    check("N1: enrolling with no terminal action owes no step",
          _current_step(None, "", "", enr, SEASON) is None
          and _current_step(None, "", "", enr, ASSET) is None)
    check("N1: enrolling emits 17 for workflow and spreadsheet presets",
          _current_step(None, "", "", enr, dict(SOLO)) == 17
          and _current_step(None, "", "", enr, {"workflow_enrollment": True}) == 17)
    check("N1: _next_step honors None (no 12 fallback)",
          _next_step(None, "", "", pub2, None) is None)

    # Command shapes for deterministic steps (no import of podcast_state needed).
    row = dict(fake, status="generating_art", episode_title="T",
               submitter_first_name="A", submitter_last_name="B")
    for step in (10, 11, 12, 14, 15, 18):
        cmd = _emit_step_command(step, "pj_1", row, {}, {})
        check("step %d emits a command" % step, bool(cmd) and "\n" not in cmd)
    check("step 10 calls generate_cover.sh",
          "generate_cover.sh" in _emit_step_command(10, "j", row, {}, {}))
    check("step 11 calls generate_podcast_audio.sh",
          "generate_podcast_audio.sh" in _emit_step_command(11, "j", row, {}, {}))
    check("step 14 calls upload_media.py",
          "upload_media.py" in _emit_step_command(14, "j", row, {}, {}))
    check("step 15 calls podbean_publish.sh",
          "podbean_publish.sh" in _emit_step_command(15, "j", row, {}, {}))
    check("step 2 records the governing blend directive",
          "record-blend" in _emit_step_command(2, "j", row, {}, {}))
    check("content step emits model_router route",
          "model_router.py route" in _emit_content_command(5, "j", row))
    check("content steps carry concrete contracts, not fill-in placeholders",
          all("fill from the runbook" not in _emit_content_command(step, "j", row)
              for step in (3, 4, 5, 6, 7, 8, 9)))
    show_notes = _emit_step_command("12.5", "j", row, {}, {})
    check("Step 12.5 emits content route and executable persistence command",
          "model_router.py route" in show_notes and "record-show-notes" in show_notes)
    cp = _checkpoint("pj_1", "12.5")
    check("Step 12.5 checkpoint has a stable idempotency key",
          cp["idempotency_key"] == "podcast:pj_1:12.5:show-notes")
    check("step 9 emits judge route",
          "model_router.py route" in _emit_step_command(9, "j", row, {}, {})
          and "qc_judge" in _emit_step_command(9, "j", row, {}, {}))

    # Off-pipeline honesty: held / blocked / failed must NEVER read "complete".
    held = dict(fake, status="queued_credit_out", queued_service="kie_ai",
                resume_stage="writing")
    off = _off_pipeline_report(held)
    check("held job reports HELD, not complete",
          off is not None and "HELD" in off[0] and "resume" in off[0])
    failed = dict(fake, status="failed", failed_step="10",
                  last_error="kie refused")
    off_f = _off_pipeline_report(failed)
    check("failed job reports FAILED, not complete",
          off_f is not None and "FAILED" in off_f[0])
    check("pipeline status yields no off-pipeline report",
          _off_pipeline_report(fake) is None)

    # Step 18 is reachable: a complete job's next step is 18 DELIVER, and its
    # command is the delivery report.
    done = dict(fake, status="complete")
    check("complete -> next step is 18 (delivery report reachable)",
          _next_step(None, "", "", done, _current_step(None, "", "", done)) == 18)
    check("step 18 emits delivery_report.py",
          "delivery_report.py" in _emit_step_command(18, "j", row, {}, {}))

    # Step 15 speaker wiring: interview carries --speaker, personal does not.
    iv = dict(row, status="publishing", mode="interview_style_podcast")
    check("step 15 interview carries --speaker",
          "--speaker" in _emit_step_command(15, "j", iv, {}, {}))
    pv = dict(row, status="publishing", mode="personal_podcast_style")
    check("step 15 personal has no --speaker",
          "--speaker" not in _emit_step_command(15, "j", pv, {}, {}))

    print("RESULT:", "PASS" if ok else "FAIL")
    return EXIT_OK if ok else EXIT_ERROR


# ---------------------------------------------------------------------------
# Parser + main
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="podcast_step_driver.py",
        description="Deterministic, no-daemon step driver for the Podcast "
                    "Production Engine (Steps 2-18).",
    )
    p.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    p.add_argument("--json", action="store_true", help="machine-readable JSON output")
    sub = p.add_subparsers(dest="command", required=True)

    n = sub.add_parser("next", help="emit the EXACT next command for the job")
    n.add_argument("--job-id", required=True)
    n.set_defaults(func=cmd_next)

    v = sub.add_parser("verify", help="check the required-outputs gate for the "
                                      "next transition (fail loud, exit 3)")
    v.add_argument("--job-id", required=True)
    v.set_defaults(func=cmd_verify)

    sn = sub.add_parser("record-show-notes", help="validate and persist Step 12.5 notes, then complete its receipt")
    sn.add_argument("--job-id", required=True)
    sn.add_argument("--file", required=True, help="local 800-2500 character show-notes text file")
    sn.set_defaults(func=cmd_record_show_notes)

    blend = sub.add_parser("record-blend", help="resolve and record the Step 2 governing blend directive artifact")
    blend.add_argument("--job-id", required=True)
    blend.set_defaults(func=cmd_record_blend)

    qc = sub.add_parser("record-qc", help="record the Step 9 quality verdict artifact from the mechanical and judge results")
    qc.add_argument("--job-id", required=True)
    qc.add_argument("--mechanical", required=True, help="saved qc-tier1-mechanical JSON")
    qc.add_argument("--judge", required=True, help="saved model_router judge response JSON")
    qc.add_argument("--work-dir", default=None, help="per-job local evidence directory")
    qc.set_defaults(func=cmd_record_qc)

    content = sub.add_parser("record-content", help="persist Steps 3-8 model evidence and derived state")
    content.add_argument("--job-id", required=True)
    content.add_argument("--step", required=True, choices=[str(n) for n in range(3, 9)])
    content.add_argument("--file", required=True, help="saved public JSON emitted by model_router")
    content.set_defaults(func=cmd_record_content)

    lb = sub.add_parser("link-back", help="execute and verify the Step 16 CAF field write")
    lb.add_argument("--job-id", required=True)
    lb.add_argument("--state-dir", required=True, help="client-owned field-layer state directory")
    lb.add_argument("--work-dir", default=None, help="per-job local evidence directory")
    lb.set_defaults(func=cmd_link_back)

    terminal = sub.add_parser("terminal-action", help="execute Step 17 enrollment or personal spreadsheet action")
    terminal.add_argument("--job-id", required=True)
    terminal.add_argument("--state-dir", required=True, help="client-owned enrollment/spreadsheet state directory")
    terminal.add_argument("--work-dir", default=None, help="per-job local evidence directory")
    terminal.set_defaults(func=cmd_terminal_action)

    l = sub.add_parser("list-steps", help="show the step table or a job's position")
    l.add_argument("--job-id", default=None)
    l.set_defaults(func=cmd_list_steps)

    s = sub.add_parser("self-test", help="hermetic offline battery")
    s.set_defaults(func=cmd_self_test)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except BlockedTransitionError as exc:
        sys.stderr.write("illegal transition: %s\n" % exc)
        return EXIT_TRANSITION
    except UsageError as exc:
        sys.stderr.write("error: %s\n" % exc)
        return EXIT_USAGE
    except StepDriverError as exc:
        sys.stderr.write("error: %s\n" % exc)
        return EXIT_REFUSED
    except Exception as exc:  # noqa: BLE001 - sanitized, non-zero
        red = _podcast_state_quiet()
        msg = red.redact(str(exc)) if red is not None else str(exc)
        sys.stderr.write("error: %s\n" % msg)
        return EXIT_ERROR


def _podcast_state_quiet():
    """Best-effort podcast_state reference for redaction; never raises."""
    try:
        return _podcast_state()
    except Exception:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
