#!/usr/bin/env python3
# =============================================================================
# 58-PODCAST-PRODUCTION-ENGINE :: GUEST-WORDS-CHECK (feature F26)
# -----------------------------------------------------------------------------
# A guest's voice says only what that guest told us. Duo and Roundtable guests
# have no separate script approval step, so the engine checks its own work:
# before Step 11 (Audio), for every guest turn in the dialogue, this script
# asks the judge model whether that guest's own saved answers support what the
# turn says. It also confirms that outside research appears only in host turns.
#
# The judge model is resolved by model_router.py route at the qc_judge tier.
# No model name is written here, and nothing secret is printed.
#
# The dialogue is read from the job's dialogue.json in the job's folder, or
# from the job's final script artifact (Step 8, then Step 7, then Step 6).
# The guest's own saved answers are the guest's saved answers file
# (guest-answers/<invitation_id>.json beside the job database) plus, for the
# guest who submitted the survey, the survey answer fields of the job payload.
#
# It writes guest-words-report.json in the job's folder.
#
# USAGE:
#   python3 guest_words_check.py --job-id <id> [--db-path <db>] [--dialogue <file>]
#
# EXIT:
#   0  every guest turn is supported and outside research stays in host turns
#   6  a guest turn is not supported, or outside research appears in a guest turn
#   1  the check could not finish (missing job or dialogue, judge failure)
#   2  bad arguments
# =============================================================================
"""Guest words check for Duo and Roundtable dialogues."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR_STR = str(_SCRIPTS_DIR)
_SKILL_ROOT = _SCRIPTS_DIR.parent

# Conversation rules the cards set for guest products.
ROUNDTABLE_MIN_GUEST_TURNS = 4
# "No one speaks for more than about 45 seconds at a time" at the 140 words per
# minute pacing target is about 105 spoken words; 120 allows the "about".
TURN_WORD_LIMIT = 120
# "about 25 percent" (2 to 4 guests) and "about 20 percent" (5 to 8 guests)
# come from config/bands.json; the tolerance allows the word "about".
SHARE_TOLERANCE_POINTS = 10.0
DUO_HOST_SHARE_PERCENT = 40.0
_DIRECTION_RE = re.compile(r"\[[^\]]*\]")
_PAIRED_TAG_RE = re.compile(
    r"</?(?:whisper|emphasis|soft|fast|slow|stress|forceful)>", re.IGNORECASE)
_SPEAKER_TAG_RE = re.compile(r"<\|speaker:\d+\|>")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_UNSUPPORTED = 6

JUDGE_TIER = "qc_judge"
JUDGE_TIMEOUT_SECONDS = 900
MAX_RESEARCH_CHARS = 12000
REPORT_NAME = "guest-words-report.json"
# Survey answer fields on the intake payload. They are the guest's own words
# only for the guest who submitted the survey (checked by contact_id). The
# set matches the canonical source keys podcast_state.py reads
# (_SOURCE_ANSWER_KEYS); a value is read top-level or nested under "answers".
SURVEY_ANSWER_KEYS = tuple("q%d_answer" % i for i in range(1, 11)) + (
    "additional_info", "transcript", "interview_transcript", "raw_transcript",
)


class CheckError(Exception):
    """The check could not finish. Exit 1."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _state_dir(explicit: str | None = None) -> Path:
    if explicit:
        return Path(os.path.expanduser(explicit))
    env = os.environ.get("PODCAST_ENGINE_STATE_DIR")
    if env:
        return Path(os.path.expanduser(env))
    return Path.home() / ".openclaw" / "podcast-engine" / "state"


def _podcast_state():
    """Import the sibling state module (reads only)."""
    if _SCRIPTS_DIR_STR not in sys.path:
        sys.path.insert(0, _SCRIPTS_DIR_STR)
    import podcast_state  # noqa: PLC0415
    return podcast_state


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("1", "true", "yes", "y")


# ---------------------------------------------------------------------------
# Database reads (through podcast_state's own database; read-only).
# ---------------------------------------------------------------------------
def _load_job(ps, db_path: str, job_id: str) -> dict | None:
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def _load_payload(ps, db_path: str, job_id: str) -> dict:
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    if row is None or not row[0]:
        return {}
    try:
        data = json.loads(row[0])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _speaker_rows(ps, db_path: str, job_id: str) -> list:
    conn = ps.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM podcast_speakers WHERE job_id = ? "
            "ORDER BY speaker_index", (job_id,)
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _invitation_rows(ps, db_path: str, job_id: str) -> list:
    conn = ps.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT invitation_id, contact_id, purpose, state "
            "FROM podcast_invitations WHERE job_id = ?", (job_id,)
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _artifact_content(ps, db_path: str, job_id: str, step: str, kind: str):
    conn = ps.connect(db_path)
    try:
        row = conn.execute(
            "SELECT content_json FROM podcast_step_artifacts "
            "WHERE job_id = ? AND step = ? AND kind = ?",
            (job_id, step, kind),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None or not row[0]:
        return None
    try:
        return json.loads(row[0])
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Dialogue loading.
# ---------------------------------------------------------------------------
def _dialogue_from_obj(obj):
    """Return a dialogue dict (JSON with cast and turns) from a decoded value."""
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except ValueError:
            return None
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("turns"), list):
        return obj
    text = obj.get("text")
    if isinstance(text, str):
        try:
            inner = json.loads(text)
        except ValueError:
            return None
        if isinstance(inner, dict) and isinstance(inner.get("turns"), list):
            return inner
    return None


def _load_dialogue(ps, db_path: str, job_id: str, job_dir: Path,
                   explicit: str | None):
    """Return (dialogue dict, source label) or (None, detail)."""
    candidates = []
    if explicit:
        candidates.append(Path(os.path.expanduser(explicit)))
    candidates.append(job_dir / "dialogue.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return None, "dialogue file %s is unreadable: %s" % (path, exc)
        dialogue = _dialogue_from_obj(data)
        if dialogue is None:
            return None, ("dialogue file %s is not the dialogue format (JSON "
                          "with cast and turns)" % path)
        return dialogue, str(path)
    # No dialogue file: the final script artifact is the dialogue.
    for step, kind in (("8", "read-aloud"), ("7", "improvement"), ("6", "draft")):
        content = _artifact_content(ps, db_path, job_id, step, kind)
        if content is None:
            continue
        dialogue = _dialogue_from_obj(content)
        if dialogue is not None:
            return dialogue, "artifact step %s (%s)" % (step, kind)
    return None, ("no dialogue found: %s/dialogue.json is missing and no "
                  "dialogue-shaped script artifact was recorded"
                  % job_dir)


# ---------------------------------------------------------------------------
# Cast and turns.
# ---------------------------------------------------------------------------
def _normalise_cast(cast_raw) -> list:
    cast = []
    for position, entry in enumerate(cast_raw or []):
        if not isinstance(entry, dict):
            continue
        index = entry.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            try:
                index = int(str(index).strip())
            except (TypeError, ValueError):
                index = position
        cast.append({
            "index": index,
            "name": str(entry.get("name") or "").strip(),
            "role": str(entry.get("role") or "").strip().lower(),
        })
    return cast


def _resolve_speaker(speaker, by_index: dict, by_name: dict):
    if isinstance(speaker, bool) or speaker is None:
        return None
    if isinstance(speaker, int):
        return by_index.get(speaker)
    text = str(speaker).strip()
    if text.isdigit():
        entry = by_index.get(int(text))
        if entry is not None:
            return entry
    entry = by_name.get(text.lower())
    if entry is not None:
        return entry
    return None


def _spoken_words(text):
    """Spoken word count of one turn: Drama 3 directions and word tags are
    never spoken and are excluded, so only the actual answer words count."""
    stripped = _DIRECTION_RE.sub(" ", text or "")
    stripped = _PAIRED_TAG_RE.sub(" ", stripped)
    stripped = _SPEAKER_TAG_RE.sub(" ", stripped)
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", stripped))


def _map_turns(dialogue: dict):
    """Return (guest cast entries, guest turns by index, every mapped turn,
    violations)."""
    cast = _normalise_cast(dialogue.get("cast"))
    by_index = {}
    by_name = {}
    for entry in cast:
        by_index.setdefault(entry["index"], entry)
        if entry["name"]:
            by_name.setdefault(entry["name"].lower(), entry)
    guests = [entry for entry in cast if entry["role"] == "guest"]
    guest_by_index = {entry["index"]: entry for entry in guests}
    turns = dialogue.get("turns") or []
    guest_turns = {entry["index"]: [] for entry in guests}
    mapped_turns = []
    violations = []
    for position, turn in enumerate(turns):
        if not isinstance(turn, dict):
            violations.append({"turn": position, "speaker": None,
                               "reason": "turn is not a dialogue turn object"})
            continue
        entry = _resolve_speaker(turn.get("speaker"), by_index, by_name)
        text = turn.get("text")
        text = text.strip() if isinstance(text, str) else ""
        if entry is None:
            violations.append({
                "turn": position, "speaker": turn.get("speaker"),
                "reason": "speaker is not in the cast",
            })
            continue
        if entry["role"] == "host" or entry["index"] == 0:
            mapped_turns.append({
                "turn": position, "role": "host", "index": entry["index"],
                "name": entry["name"], "words": _spoken_words(text),
            })
            continue
        guest = guest_by_index.get(entry["index"])
        if guest is None:
            violations.append({
                "turn": position, "speaker": entry["name"],
                "reason": "speaker is neither the host nor a guest",
            })
            continue
        guest_turns[guest["index"]].append(
            {"turn": position, "text": text[:4000]})
        mapped_turns.append({
            "turn": position, "role": "guest", "index": guest["index"],
            "name": guest["name"], "words": _spoken_words(text),
        })
    return guests, guest_turns, mapped_turns, violations


def _load_length_bands():
    """length_bands_by_product from config/bands.json (empty when unreadable)."""
    try:
        data = json.loads((_SKILL_ROOT / "config" / "bands.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    bands = data.get("length_bands_by_product")
    return bands if isinstance(bands, dict) else {}


def _host_share_target(product, guest_count):
    """The host's approximate share of spoken words the cards set."""
    if product == "duo":
        return DUO_HOST_SHARE_PERCENT
    rows = (_load_length_bands().get("roundtable") or {}).get("by_guests") or []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            lo = int(row["guests_min"])
            hi = int(row["guests_max"])
            share = float(row["host_share_percent"])
        except (KeyError, TypeError, ValueError):
            continue
        if lo <= guest_count <= hi:
            return share
    if 2 <= guest_count <= 4:
        return 25.0
    if 5 <= guest_count <= 8:
        return 20.0
    return None


def _conversation_violations(product, guests, guest_turns, mapped_turns):
    """Structural rules for guest products: enough turns, turn length, and
    fair shares of the spoken words."""
    violations = []
    if product == "roundtable":
        for guest in guests:
            count = len(guest_turns.get(guest["index"], []))
            if count < ROUNDTABLE_MIN_GUEST_TURNS:
                violations.append({
                    "turn": None, "speaker": guest["name"],
                    "rule": "roundtable_min_guest_turns",
                    "reason": ("guest has %d turn(s); every Roundtable guest "
                               "needs at least %d turns"
                               % (count, ROUNDTABLE_MIN_GUEST_TURNS)),
                })
    if product not in ("duo", "roundtable"):
        return violations
    for turn in mapped_turns:
        if turn["words"] > TURN_WORD_LIMIT:
            violations.append({
                "turn": turn["turn"], "speaker": turn["name"],
                "rule": "turn_too_long",
                "reason": ("turn has %d spoken words, over the about 45 "
                           "second limit (%d words)"
                           % (turn["words"], TURN_WORD_LIMIT)),
            })
    total = sum(turn["words"] for turn in mapped_turns)
    if total <= 0:
        return violations
    host_words = sum(turn["words"] for turn in mapped_turns
                     if turn["role"] == "host")
    target = _host_share_target(product, len(guests))
    if target is not None:
        share = host_words * 100.0 / total
        if abs(share - target) > SHARE_TOLERANCE_POINTS:
            violations.append({
                "turn": None, "speaker": "host", "rule": "host_share",
                "reason": ("the host speaks %.1f percent of the spoken words; "
                           "the card target is about %.0f percent"
                           % (share, target)),
            })
        if product == "roundtable" and guests:
            fair_guest_share = (100.0 - target) / len(guests)
            for guest in guests:
                words = sum(turn["words"] for turn in mapped_turns
                            if turn["role"] == "guest"
                            and turn["index"] == guest["index"])
                share = words * 100.0 / total
                if share < fair_guest_share / 2.0:
                    violations.append({
                        "turn": None, "speaker": guest["name"],
                        "rule": "guest_fair_share",
                        "reason": ("guest has %.1f percent of the spoken "
                                   "words, under half of the fair guest share "
                                   "(%.1f percent)"
                                   % (share, fair_guest_share)),
                    })
    return violations


# ---------------------------------------------------------------------------
# The guest's own saved answers.
# ---------------------------------------------------------------------------
def _answer_strings(value, out: list) -> None:
    if isinstance(value, str):
        if value.strip():
            out.append(value.strip())
    elif isinstance(value, list):
        for item in value:
            _answer_strings(item, out)
    elif isinstance(value, dict):
        for item in value.values():
            _answer_strings(item, out)


def _answers_file_text(data) -> list:
    """Only the guest's actual answer values and pronunciation hint from one
    answers file. Question wording, ids, version numbers and timestamps are
    metadata and are never fed to the judge as evidence."""
    parts = []
    if not isinstance(data, dict):
        return parts
    answers = data.get("answers")
    if isinstance(answers, list):
        for entry in answers:
            if isinstance(entry, dict):
                _answer_strings(entry.get("answer"), parts)
            else:
                _answer_strings(entry, parts)
    elif isinstance(answers, dict):
        _answer_strings(answers, parts)
    hint = data.get("pronunciation_hint")
    if isinstance(hint, str) and hint.strip():
        parts.append(hint.strip())
    return parts


def _guest_answers_text(job: dict, speaker_row: dict | None,
                        invitations: list, payload: dict, answers_dir: Path,
                        single_guest: bool) -> str:
    """The guest's own saved answers as one text block (empty when none)."""
    parts = []
    contact = str((speaker_row or {}).get("contact_id") or "")
    if contact:
        invitation_ids = [inv.get("invitation_id") for inv in invitations
                          if str(inv.get("contact_id") or "") == contact]
    else:
        # A speaker row without a contact_id may use the job's invitation
        # answers only when the job has one guest and every invitation
        # belongs to that one guest contact. An unmatched guest never reads
        # another guest's answers file; empty evidence fails closed below.
        guest_contacts = {str(inv.get("contact_id") or "").strip()
                          for inv in invitations}
        guest_contacts.discard("")
        invitation_ids = ([inv.get("invitation_id") for inv in invitations]
                          if single_guest and len(guest_contacts) == 1 else [])
    for invitation_id in invitation_ids:
        if not invitation_id:
            continue
        path = answers_dir / ("%s.json" % invitation_id)
        if not path.is_file():
            continue
        try:
            parts.extend(_answers_file_text(
                json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    hint = (speaker_row or {}).get("pronunciation_hint")
    if isinstance(hint, str) and hint.strip():
        parts.append(hint.strip())
    job_contact = str(job.get("contact_id") or "")
    owns_survey = (contact and contact == job_contact) or (
        not contact and single_guest)
    if owns_survey and isinstance(payload, dict):
        nested = payload.get("answers")
        nested = nested if isinstance(nested, dict) else {}
        for key in SURVEY_ANSWER_KEYS:
            value = payload.get(key)
            if not (isinstance(value, str) and value.strip()):
                value = nested.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
    return "\n\n".join(parts).strip()


def _research_text(ps, db_path: str, job_id: str) -> str:
    content = _artifact_content(ps, db_path, job_id, "3", "research-package")
    text = ""
    if isinstance(content, dict):
        value = content.get("text")
        if isinstance(value, str):
            text = value.strip()
    return text[:MAX_RESEARCH_CHARS]


# ---------------------------------------------------------------------------
# The judge model (model_router.py, qc_judge tier).
# ---------------------------------------------------------------------------
def _judge_messages(guest_name: str, answers_text: str, turns: list,
                    research_text: str) -> list:
    lines = [
        "You are checking a podcast dialogue before its audio is made.",
        "Rule: a guest's voice may only say what that guest told us in the "
        "guest's own saved answers. Outside research may appear only in the "
        "host's turns, never in a guest's turn.",
        "",
        "Guest: %s" % (guest_name or "guest"),
        "",
        "The guest's own saved answers:",
        answers_text or "(no saved answers were found for this guest)",
        "",
        "The guest's turns in the dialogue (turn is the turn number in the "
        "dialogue's turns list):",
        json.dumps(turns, ensure_ascii=False),
        "",
        "The research package for this episode (outside research, allowed only "
        "in host turns):",
        research_text or "(no research package was recorded)",
        "",
        "For each guest turn, decide whether the guest's own saved answers "
        "support what the turn says. Natural performance and paraphrase are "
        "fine. New facts, new stories, new claims, or outside research in a "
        "guest turn are not supported.",
        "Also say whether any guest turn uses outside research.",
        "Answer with one JSON object only: "
        "{\"turns\": [{\"turn\": <int>, \"supported\": true or false, "
        "\"reason\": \"<short reason>\"}], "
        "\"outside_research_in_guest_turns\": true or false}",
    ]
    return [{"role": "user", "content": "\n".join(lines)}]


def _extract_json(text: str):
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            value = json.loads(text[start:end + 1])
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
    return None


def _ask_judge(messages: list, context: dict):
    """Return (verdict dict, model_used). Raises CheckError on failure."""
    router = _SCRIPTS_DIR / "model_router.py"
    if not router.is_file():
        raise CheckError("model_router.py is missing from the scripts folder")
    payload = {"tier": JUDGE_TIER, "messages": messages, "context": context}
    try:
        proc = subprocess.run(
            [sys.executable, str(router), "route"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True, text=True,
            timeout=JUDGE_TIMEOUT_SECONDS, check=False,
        )
    except Exception as exc:  # noqa: BLE001 - report, never pass silently
        raise CheckError("model_router.py route could not run: %s" % exc)
    if proc.returncode != 0:
        raise CheckError(
            "model_router.py route exited %s: %s"
            % (proc.returncode, (proc.stderr or proc.stdout or "").strip()[:300]))
    try:
        response = json.loads(proc.stdout or "{}")
    except ValueError:
        raise CheckError("model_router.py route returned non-JSON output")
    text = response.get("text") if isinstance(response, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise CheckError("model_router.py route returned no text")
    verdict = _extract_json(text)
    if verdict is None:
        raise CheckError("the judge model did not return a JSON verdict")
    model_used = str(response.get("model_used") or response.get("model") or "")
    return verdict, model_used


# ---------------------------------------------------------------------------
# The check itself.
# ---------------------------------------------------------------------------
def run_check(job_id: str, db_path: str, state_dir: Path, explicit_dialogue):
    ps = _podcast_state()
    job = _load_job(ps, db_path, job_id)
    if job is None:
        raise CheckError("no such job_id: %s" % job_id)
    job_dir = state_dir / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "job_id": job_id,
        "product": str(job.get("product") or "basic"),
        "checked_at": _now(),
        "dialogue_source": None,
        "judge_tier": JUDGE_TIER,
        "judge_models_used": [],
        "guest_turns_total": 0,
        "guest_turns_supported": 0,
        "guest_turns_unsupported": [],
        "outside_research_in_guest_turns": False,
        "violations": [],
        "ok": False,
        "verdict": "error",
    }
    dialogue, source = _load_dialogue(ps, db_path, job_id, job_dir,
                                      explicit_dialogue)
    if dialogue is None:
        report["error"] = source
        report["checked_at"] = _now()
        _write_report(job_dir, report)
        raise CheckError(source)
    report["dialogue_source"] = source

    payload = _load_payload(ps, db_path, job_id)
    speaker_rows = _speaker_rows(ps, db_path, job_id)
    invitations = _invitation_rows(ps, db_path, job_id)
    answers_dir = Path(os.path.dirname(os.path.abspath(db_path))) / "guest-answers"
    research_text = _research_text(ps, db_path, job_id)

    guests, guest_turns, mapped_turns, violations = _map_turns(dialogue)
    violations = list(violations)
    violations.extend(_conversation_violations(
        report["product"], guests, guest_turns, mapped_turns))
    single_guest = len(guests) == 1
    context = {
        "job_id": job_id,
        "client_id": job.get("client_id") or "",
        "client": job.get("client_id") or "",
        "product": report["product"],
        "show_name": job.get("show_name") or "",
    }

    report["violations"] = violations
    total = 0
    supported_total = 0
    outside_any = False
    for guest in guests:
        turns = guest_turns.get(guest["index"], [])
        total += len(turns)
        if not turns:
            continue
        speaker_row = None
        for row in speaker_rows:
            if str(row.get("role") or "").strip().lower() != "guest":
                continue
            row_index = row.get("speaker_index")
            try:
                row_index = int(row_index) if row_index is not None else None
            except (TypeError, ValueError):
                row_index = None
            if row_index == guest["index"] or (
                    guest["name"] and str(row.get("display_name") or "").strip().lower()
                    == guest["name"].lower()):
                speaker_row = row
                break
        answers_text = _guest_answers_text(
            job, speaker_row, invitations, payload, answers_dir, single_guest)
        if not answers_text:
            for turn in turns:
                report["guest_turns_unsupported"].append({
                    "turn": turn["turn"], "speaker": guest["name"],
                    "reason": "no saved answers were found for this guest",
                })
            continue
        messages = _judge_messages(guest["name"], answers_text, turns,
                                   research_text)
        verdict, model_used = _ask_judge(messages, context)
        if model_used and model_used not in report["judge_models_used"]:
            report["judge_models_used"].append(model_used)
        if _truthy(verdict.get("outside_research_in_guest_turns")):
            outside_any = True
        by_turn = {}
        for item in (verdict.get("turns") or []):
            if not isinstance(item, dict):
                continue
            try:
                by_turn[int(str(item.get("turn")).strip())] = item
            except (TypeError, ValueError):
                continue
        for turn in turns:
            item = by_turn.get(turn["turn"])
            if item is None:
                report["guest_turns_unsupported"].append({
                    "turn": turn["turn"], "speaker": guest["name"],
                    "reason": "the judge returned no verdict for this turn",
                })
                continue
            if _truthy(item.get("outside_research")):
                outside_any = True
            if _truthy(item.get("supported")):
                supported_total += 1
            else:
                report["guest_turns_unsupported"].append({
                    "turn": turn["turn"], "speaker": guest["name"],
                    "reason": str(item.get("reason") or "not supported by the "
                                  "guest's own saved answers")[:300],
                })

    report["guest_turns_total"] = total
    report["guest_turns_supported"] = supported_total
    report["outside_research_in_guest_turns"] = outside_any
    ok = (not report["guest_turns_unsupported"] and not violations
          and not outside_any)
    report["ok"] = ok
    report["verdict"] = "pass" if ok else "review"
    report["checked_at"] = _now()
    _write_report(job_dir, report)
    return report, job_dir


def _write_report(job_dir: Path, report: dict) -> Path:
    path = job_dir / REPORT_NAME
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Parser + main
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="guest_words_check.py",
        description="Check that every guest turn is supported by that guest's "
                    "own saved answers, and that outside research stays in host "
                    "turns (Skill 58, F26).",
    )
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--db-path", default=None, help="override PODCAST_DB_PATH")
    parser.add_argument("--state-dir", default=None,
                        help="override PODCAST_ENGINE_STATE_DIR")
    parser.add_argument("--dialogue", default=None,
                        help="explicit dialogue JSON file (default: dialogue.json "
                             "in the job's folder)")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        ps = _podcast_state()
    except Exception as exc:  # noqa: BLE001 - report, never pass silently
        print(json.dumps({"job_id": args.job_id, "ok": False,
                          "verdict": "error",
                          "error": "podcast_state.py is unavailable: %s" % exc},
                         ensure_ascii=False))
        return EXIT_ERROR
    db_path = args.db_path or ps.resolve_db_path()
    state_dir = _state_dir(args.state_dir)
    try:
        report, job_dir = run_check(args.job_id, db_path, state_dir,
                                    args.dialogue)
    except CheckError as exc:
        print(json.dumps({"job_id": args.job_id, "ok": False,
                          "verdict": "error", "error": str(exc)},
                         ensure_ascii=False))
        return EXIT_ERROR
    summary = {
        "job_id": args.job_id,
        "ok": report["ok"],
        "verdict": report["verdict"],
        "guest_turns_total": report["guest_turns_total"],
        "guest_turns_supported": report["guest_turns_supported"],
        "guest_turns_unsupported": len(report["guest_turns_unsupported"]),
        "outside_research_in_guest_turns":
            report["outside_research_in_guest_turns"],
        "report": str(job_dir / REPORT_NAME),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return EXIT_OK if report["ok"] else EXIT_UNSUPPORTED


if __name__ == "__main__":
    raise SystemExit(main())
