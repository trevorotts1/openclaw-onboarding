#!/usr/bin/env python3
"""CORE-09 -- convert an existing box to the core company (7D.2 / Fable 13).

    core-company-convert.py [--root DIR]                     # read-only plan
    core-company-convert.py [--root DIR] --check [--json]    # alias of the plan
    core-company-convert.py [--root DIR] --apply --phase convert
    core-company-convert.py [--root DIR] --apply --phase add
    core-company-convert.py [--root DIR] --apply --phase retire [--only ID]
    core-company-convert.py [--root DIR] --apply --phase repair   # idempotent: finish a half-converted box
    core-company-convert.py [--root DIR] --repair-due             # yes|no, read-only
    core-company-convert.py [--root DIR] --rollback [--only ID] [--remove-heads]
    core-company-convert.py [--root DIR] --status [--json]
    core-company-convert.py [--root DIR] --unarchive-retired-folders  # undo R1 folder moves
    # R1 retention: archived folders in agents-retired/ are deleted by a
    # later --apply run once their .moved-at stamp is >60 days old. Nothing
    # outside agents-retired/ is ever deleted by the sweep.
    core-company-convert.py [--root DIR] --apply --phase catchup-retired  # catch-up sweep

The last line of standard output, in every mode::

    core-convert: STATUS=<word> live=<n> expected=<n> added=<n> retired=<n> kept=<n> reason=<text or ->

Words and exit codes (spec 3.0): ``consolidated`` 0, ``not-applicable`` 0,
``work`` 1 (the plan would change something), ``refused`` 2,
``retire-pending`` 3, ``failed`` 4, and the canary phases ``added`` 0 and
``retired`` 0. The updater reads the word and nothing else. There are no
keep-model and no keep-binding switches.

Counts on that line: ``live`` is the roster now, ``expected`` the planner's
``expected_agents``, ``added`` every head this converter registered (from the
receipt), ``retired`` every folded agent the receipt records as done, ``kept``
the planner's kept agents. ``--status --json`` prints its JSON object first and
the same line last, and the object carries the line as ``statusLine``.

``--rollback`` is not a mode the updater calls; its word reports the box the
rollback left behind (``consolidated``, or ``work`` when the box needs
converting again) and its exit code follows that word.

The live roster is the truth. A second run adds nothing; a killed run resumes;
--rollback re-registers every receipt entry exactly (models included), puts
every recorded binding's ``agentId`` back and restores every job owner.
Nothing under the departments tree or agents/ is ever deleted in any mode.
The sole exception is the R1 retention sweep: folders inside
<root>/agents-retired/ carrying a valid .moved-at stamp older than
60 days are deleted on a later --apply run (see _sweep_retired_folders).
Files a head owns are written only when missing (CORE-05); with CORE-05 absent
they are skipped. Run as the node user; root refuses.

The planner is CORE-04 (``core_roster.py``) and only CORE-04: the second copy
that used to live in this file is gone. Without it every planning mode is
``refused reason=planner missing``.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _opt(name):
    try:
        return __import__(name)
    except Exception:  # noqa: BLE001 - a missing sibling degrades, never breaks
        return None


roster = _opt("core_roster")          # CORE-04
agent_files = _opt("core_agent_files")  # CORE-05
_core_files = _opt("core_files")        # machine-block spans (ROLE-CARD, SCOPE-IDENTITY)
layout = _opt("department_layout")
repair = _opt("core_ceo_repair")        # CEO role, names, delegation, memory carry, CC board
try:
    import workforce_state
except Exception:  # noqa: BLE001
    workforce_state = None

# Z22: ONE deployment-identity resolver for every consumer (shared-utils/cc_paths.py).
# Absent (an old box that has not rolled yet) degrades to the legacy local proof.
_CC_PATHS = None
for _su in (HERE.parent.parent / "shared-utils", HERE.parent / "shared-utils",
            Path(os.path.expanduser(os.environ.get("OPENCLAW_ROOT") or "~/.openclaw"))
            / "skills" / "shared-utils", Path("/data/.openclaw/skills/shared-utils")):
    if (_su / "cc_paths.py").is_file():
        if str(_su) not in sys.path:
            sys.path.insert(0, str(_su))
        try:
            import cc_paths as _CC_PATHS
        except Exception:  # noqa: BLE001
            _CC_PATHS = None
        if _CC_PATHS is not None:
            break
# U28: the one list of "this delete is still being processed" replies. Absent
# (shared-utils not rolled yet): a failed delete reads as unknown, never refused.
try:
    from gateway_delete_reply import delete_in_flight
except Exception:  # noqa: BLE001
    def delete_in_flight(_out):
        return True

MARKER_KEY = "rosterModel"
MARKER = "core-v1"
PHASE_KEY = "coreCompanyPhase"
# A20 (addendum WS20-a): the one sentence the client hears when the conversion
# first ends consolidated. Sent ONCE per box; the receipt's convertedNote
# marker stops a second send. A refused / check run never sends it.
CLIENT_REORG_SENTENCE = (
    "Your team was reorganized: a CEO and a leader for each department. "
    "Nothing was deleted. Everything they knew is still there.")
NOTE_KEY = "convertedNote"
CEO_ID = "main"
GENERAL_ID = "dept-general-task"
KEPT_THREE = ("dept-presentations", "dept-podcast", "dept-master-orchestrator")
DESK_AGENT = "dept-rescue-rangers"
DESK_JOB_PREFIXES = ("rr-repair-desk-", "rr-check-", "rr-wake-")
DESK_REASON = "operator rescue desk"
SHARED_FILES = ("AGENTS.md", "TOOLS.md", "USER.md")
# N3 (client B2): link-shared restamps moved shared copies to canonical
# workspace bytes (old bytes kept in <name>.bak-unify-* beside). Those
# basenames pass the moved-digest proof when equal to the canonical copy;
# every other basename keeps the strict recorded-digest proof.
SHARED_CORE_NAMES = frozenset(SHARED_FILES + ("ROSTER.md",))
HEAD_FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "HEARTBEAT.md",
              "SOUL.md", "IDENTITY.md")
# F3 (Fable Dec 21): the kept three are REGISTERED by plan_add when absent and
# their department folder exists (creative-media/podcast, creative-media/
# presentations, leadership-planning/master-orchestrator). They stay FORBIDDEN
# (never retired); only the CEO and the operator desk are never registered.
ADD_GUARD = {CEO_ID, DESK_AGENT}                     # never registered by the converter (_bind_ceo adds the live CEO)
FORBIDDEN = set(KEPT_THREE) | ADD_GUARD | {GENERAL_ID}  # never retired (7D.2 allow-list)
KEPT_FOLDERS = {
    "dept-podcast": ("creative-media", "podcast"),
    "dept-presentations": ("creative-media", "presentations"),
    "dept-master-orchestrator": ("leadership-planning", "master-orchestrator"),
}
KEPT_LABELS = {
    "dept-presentations": "Presentations Specialist (Creative & Media)",
    "dept-podcast": "Podcast Specialist (Creative & Media)",
    "dept-master-orchestrator": "Master Orchestrator Desk (Leadership & Planning)",
}
P = "core-convert:"
# L2: root refusal names how to run as the box user, including a container.
_ROOT_REFUSAL = ("running as root -- run as the box user, for a container: "
                 "docker exec -i -u node -e HOME=/data <container> python3 -I <root>/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py --root <root> --apply ... "
                 "(a root-owned config freezes the gateway)")
BUILDING = ("building", "running", "in_progress")
CC_STATE = "skills/.command-center-state"
# R1 retention (Trevor 2026-12-21: keep archives at least 60 days): an
# archived folder in agents-retired/ becomes ELIGIBLE after its .moved-at
# stamp is older than this. Age alone never deletes: the sweep also requires
# the Z01 obligation (below) to be resolved for that folder.
RETIRED_RETENTION_MIN_DAYS = 60


def _retention_seconds():
    # OPENCLAW_RETIRED_RETENTION_DAYS may lengthen retention, never shorten it below 60 days.
    try:
        days = int(os.environ.get("OPENCLAW_RETIRED_RETENTION_DAYS", ""))
    except ValueError:
        days = RETIRED_RETENTION_MIN_DAYS
    return max(days, RETIRED_RETENTION_MIN_DAYS) * 24 * 60 * 60


RETIRED_RETENTION_SECONDS = _retention_seconds()
# Item 6: whole-folder archive home before any sweep delete.
RETIRED_ARCHIVE_DIRNAME = ".retired-folder-archives"
RETIRED_STAMP_NAME = ".moved-at"
# Z01 B1: the immutable per-archive inventory. One row per agents-retired
# folder, frozen at the first sweep observation (owner, company, relative
# path, bytes, digest, type, access scope, intended head). age may delete a
# folder only when every row checks out against a copy that survives
# OUTSIDE agents-retired/ (B2) under the existing lock (B3).
RETIRED_OBLIGATIONS_KEY = "obligations"
SWEEP_LOCK_SUFFIX = ".sweep.lock"
ObligationUnresolved = "unresolved"
# States in which the obligation is settled and the bytes may be reclaimed.
OBLIGATION_RESOLVED_STATES = ("durable_copy", "proven_restore")
SHIPPED_LISTS = ("specialties", "industry", "library_only", "compatibility")
STATUS_LINE = ("core-convert: STATUS=%s live=%d expected=%d added=%d retired=%d "
               "kept=%d reason=%s")
EXIT = {"consolidated": 0, "not-applicable": 0, "work": 1, "refused": 2,
        "retire-pending": 3, "failed": 4, "added": 0, "retired": 0}


def _bind_ceo(box):
    """Bind CEO_ID to the agent the owner's channel reaches (never assume ``main``).

    Boxes bound this way have no ``main`` at all: Telegram is bound to
    dept-master-orchestrator. The planner's resolver is the one rule; every
    function below reads the module global at call time. ponytail: one
    process-wide id, resolved once per run before anything else reads it.
    """
    global CEO_ID
    if roster is None or not hasattr(roster, "resolve_ceo_id"):
        return CEO_ID
    try:
        CEO_ID = roster.resolve_ceo_id(box.maybe_cfg() or {})
    except Exception:  # noqa: BLE001 - an unreadable config keeps the legacy id
        pass
    ADD_GUARD.add(CEO_ID)
    FORBIDDEN.add(CEO_ID)
    if repair is not None:
        repair.HEAD_WS = lambda head_id: _head_workspace(box, head_id)
        repair.CEO_WS = lambda: _ceo_workspace(box)
    return CEO_ID


# Sections the running gateway (not this converter) writes: stamps, hooks,
# wizard markers. They never belong to the convert proof (a half-converted box: "settings
# section changed: meta" failed a correct convert and a stale copy was written
# back over the gateway's own write).
GATEWAY_STAMP_SECTIONS = ("meta", "hooks", "wizard")
OWNED_ROOT_KEYS = ("bindings", "tools")


def _restore_owned_sections(box, before_path, keep_out=()):
    """Put back ONLY what this converter owns (agents roster, bindings, tools).

    Never writes the stale copy over the file: every other section (the
    gateway's meta/hooks/wizard stamps included) stays as the live file has it.
    """
    before = load_config_strict(before_path)

    def mutate(cfg):
        b_agents = before.get("agents") if isinstance(before.get("agents"), dict) else {}
        c_agents = cfg.get("agents")
        if not isinstance(c_agents, dict):
            c_agents = cfg["agents"] = {}
        for key in ("entries", "list"):
            if key in b_agents:
                c_agents[key] = json.loads(json.dumps(b_agents[key]))
            else:
                c_agents.pop(key, None)
        # a folded agent whose folder already sits in agents-retired is never
        # registered again by a write-back
        gone = set(keep_out)
        if gone:
            if isinstance(c_agents.get("entries"), dict):
                for aid in gone:
                    c_agents["entries"].pop(aid, None)
            if isinstance(c_agents.get("list"), list):
                c_agents["list"] = [r for r in c_agents["list"]
                                    if not (isinstance(r, dict) and r.get("id") in gone)]
        for key in OWNED_ROOT_KEYS:
            if key in before:
                cfg[key] = json.loads(json.dumps(before[key]))
            else:
                cfg.pop(key, None)
        return True

    _config_write(box, mutate)


def _env_seconds(name, default, floor):
    try:
        return max(float(os.environ.get(name) or default), floor)
    except (TypeError, ValueError):
        return float(default)


DELETE_TIMEOUT_SECONDS = _env_seconds("OC_CONVERT_DELETE_TIMEOUT", 120, 0.05)
# U25: the CLI gives up after ~18s while the server-side delete can need ~89s
# or more, so a timed-out delete gets the full budget. A delete the gateway
# refused is not in flight and keeps the short one.
DELETE_POLL_SECONDS = _env_seconds("OC_CONVERT_DELETE_POLL_SECONDS", 300, 0.05)
DELETE_REFUSED_POLL_SECONDS = min(DELETE_POLL_SECONDS, 60.0)
DELETE_POLL_INTERVAL = _env_seconds("OC_CONVERT_DELETE_POLL_INTERVAL", 2, 0.05)
# G5 (roll-4 item 5): mid-restart the gateway answers nothing for minutes.
# Each agents-list CLI call can itself burn 30s, so the delete-poll budget
# above is consumed by 2 unreadable reads. Wait bounded for readability
# before folds and inside delete confirmation; fail honestly named after.
GATEWAY_WAIT_SECONDS = _env_seconds("OC_CONVERT_GATEWAY_WAIT_SECONDS", 300, 0.05)
GATEWAY_WAIT_INTERVAL = _env_seconds("OC_CONVERT_GATEWAY_WAIT_INTERVAL", 5, 0.05)


class Refused(Exception):
    """A precondition or a safety proof failed; nothing changed or all put back."""


class Failed(Exception):
    """An error, a partial fold, or a restore that could not be verified."""


class RetirePending(Exception):
    """Heads are in place; folding is waiting on a named proof."""


class Box:
    def __init__(self, root):
        self.root = Path(root)
        self.config = self.root / "openclaw.json"
        self.agents = self.root / "agents"
        self.state = self.root / "workspace" / ".workforce-build-state.json"
        self.receipt = self.root / "workspace" / ".core-company-convert.receipt.json"
        self.agents_retired = self.root / "agents-retired"
        self.retired_receipt = self.root / "workspace" / ".agents-retired-folders.receipt.json"

    def cfg(self):
        return load_config_strict(self.config)

    def maybe_cfg(self):
        try:
            return load_config_strict(self.config)
        except ValueError:
            return {}

    def st(self):
        return _json(self.state)

    def rc(self):
        return _json(self.receipt)


# ─── tiny io ────────────────────────────────────────────────────────────────
def _json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def load_config_strict(path):
    """Item 9: the settings file or a named failure. Never a silent empty dict."""
    path = Path(path)
    if not path.is_file():
        raise ValueError("openclaw.json missing")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError("openclaw.json unreadable: %s" % exc)
    if not raw.strip():
        raise ValueError("openclaw.json is not strict JSON (empty)")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError("openclaw.json carries a byte-order mark")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("openclaw.json is not strict JSON: %s" % exc)
    if not isinstance(value, dict):
        raise ValueError("openclaw.json is not a JSON object")
    return value


def _write_bytes_if_changed(path, data):
    """Write ``data`` only when it differs from disk; True when written.

    B3 (fleet blockers): a second --apply must be a no-op. Every
    unconditional rewrite moved mtimes (and, for receipts, could
    re-stamp identical content) on already-converged boxes, so the
    roll's pass-2 proof read churn where nothing had changed. An
    equal-content target is left byte- and mtime-identical.
    """
    path = Path(path)
    try:
        if path.is_file() and path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def _write_json(path, value, sort_keys=False):
    """Atomic write that keeps the file's own indent, mode and owner (item 9).

    A settings file is written with ``sort_keys=False`` by ``_config_write``;
    receipts and state keep their historical sorted form. Equal content
    (deep-equal value at the file's own indent/sort) skips the write
    entirely (B3 no-op rerun).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = path.read_bytes()
        indent = _indent_of(raw)
        mode = path.stat().st_mode & 0o7777
        uid, gid = path.stat().st_uid, path.stat().st_gid
    except OSError:
        indent, mode, uid, gid = 2, 0o600, os.getuid(), os.getgid()
        raw = None
    import io as _io
    _buf = _io.StringIO()
    json.dump(value, _buf, indent=indent, sort_keys=sort_keys, ensure_ascii=False)
    _buf.write("\n")
    if raw == _buf.getvalue().encode("utf-8"):
        return
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=indent, sort_keys=sort_keys,
                      ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        try:
            os.chown(tmp, uid, gid)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _indent_of(raw):
    for line in raw.splitlines()[1:]:
        stripped = line.lstrip(b" ")
        if stripped != line:
            return len(line) - len(stripped)
        if line.strip():
            return 0
    return 2


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _is_container(path):
    path = Path(path)
    if layout is not None and hasattr(layout, "is_department_container"):
        try:
            return bool(layout.is_department_container(path))
        except Exception:  # noqa: BLE001
            pass
    return (path / ".department-container").is_file()


# ─── roster-shaped access to openclaw.json (both shapes) ───────────────────
def _entries(cfg, create=False):
    agents = cfg.get("agents")
    if not isinstance(agents, dict):
        if not create:
            return None
        agents = cfg["agents"] = {}
    ent = agents.get("entries")
    if isinstance(ent, dict):
        return ent
    if create and "entries" not in agents and not isinstance(agents.get("list"), list):
        agents["entries"] = {}
        return agents["entries"]
    return None


def _entry(cfg, agent_id):
    ent = _entries(cfg)
    for key, row in (ent.items() if ent else ()):
        if str(key).lower() == agent_id.lower() and isinstance(row, dict):
            return row
    for row in (cfg.get("agents", {}).get("list") or []):
        if isinstance(row, dict) and str(row.get("id", "")).lower() == agent_id.lower():
            return row
    return None


def _put_entry(cfg, agent_id, entry):
    # G1 MERGE: an existing agent entry keeps every field the new entry does
    # not name (model chain, thinkingDefault, policies, unknown custom
    # fields). head_entry names only name/workspace/agentDir/subagents
    # (+memory), so a wholesale replace here stripped the model/thinking
    # fields a head already carried. New keys win; old keys survive.
    ent = _entries(cfg, create=True)
    if ent is not None:
        merged = dict(ent.get(agent_id) or {})
        merged.update(entry)
        ent[agent_id] = merged
        return True
    lst = cfg["agents"].setdefault("list", [])
    for row in lst:
        if isinstance(row, dict) and str(row.get("id", "")).lower() == agent_id.lower():
            row.update(entry)
            return True
    lst.append({"id": agent_id, **entry})
    return True


def _put_entry_exact(cfg, agent_id, entry):
    # Rollback contract is "exactly": the restored entry replaces the live
    # one wholesale, dropping conversion-added fields (e.g. _ensure_ceo's
    # subagents.allowAgents on main). Forward writes use _put_entry merge.
    ent = _entries(cfg, create=True)
    if ent is not None:
        ent[agent_id] = dict(entry)
        return True
    lst = cfg["agents"].setdefault("list", [])
    for row in lst:
        if isinstance(row, dict) and str(row.get("id", "")).lower() == agent_id.lower():
            row.clear()
            row.update({"id": agent_id, **entry})
            return True
    lst.append({"id": agent_id, **entry})
    return True


def _with_live_model(cfg, agent_id, entry):
    """``entry`` carrying the live agent's model: the converter never writes a
    live agent's model (an entry it removed comes back whole)."""
    entry, live = dict(entry), _entry(cfg, agent_id)
    if isinstance(live, dict):
        if "model" in live:
            entry["model"] = live["model"]
        else:
            entry.pop("model", None)
    return entry


def _del_entry(cfg, agent_id):
    ent = _entries(cfg)
    for key in list(ent or ()):
        if str(key).lower() == agent_id.lower():
            del ent[key]
            return True
    lst = cfg.get("agents", {}).get("list")
    for i, row in enumerate(lst or []):
        if isinstance(row, dict) and str(row.get("id", "")).lower() == agent_id.lower():
            del lst[i]
            return True
    return False


def _jobs(cfg):
    raw = cfg.get("cron")
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw
    if not isinstance(jobs, list):
        jobs = cfg.get("jobs") if isinstance(cfg.get("jobs"), list) else []
    return jobs


def _job_agent(job):
    for key in ("agent", "agentId"):
        if job.get(key):
            return str(job[key])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    return str(payload.get("agent") or payload.get("agentId") or "")


def _job_runs_as(job, default=""):
    """The agent the gateway runs a job as, as OpenClaw's tryResolveCronJobEffectiveAgentId
    does: its agent field, else the agent its session key names, else the box default
    (``default``). Item 43: deleting that agent deletes the job too. The gateway's own
    ``effectiveAgentId`` (cron list rows) wins over the config guess: it sees a retained
    legacy default the settings file does not show."""
    agent = _job_agent(job) or str(job.get("effectiveAgentId") or "").strip()
    if agent:
        return agent
    parts = str(job.get("sessionKey") or job.get("session_key") or "").split(":", 2)
    if len(parts) == 3 and parts[0] == "agent" and parts[1]:
        return parts[1]
    return default or ""


def _box_default_agent(box):
    try:
        return _default_agent(box.cfg())
    except ValueError:  # no readable settings file: no roster, the gateway's own default
        return "main"


def _default_agent(cfg):
    """The agent an agentless job runs as: agents.defaults.systemAgent.agentId when set
    (OpenClaw's ambient owner), else under explicit ownership the sole agent or none,
    else the roster row marked default, else the first row (older builds), else main."""
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    rows = [r for r in (agents.get("list") or []) if isinstance(r, dict) and r.get("id")]
    ent = agents.get("entries")
    if not rows and isinstance(ent, dict):
        rows = [dict(v, id=k) for k, v in ent.items() if isinstance(v, dict)]
    dflts = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
    system = dflts.get("systemAgent") if isinstance(dflts.get("systemAgent"), dict) else {}
    if str(system.get("agentId") or "").strip():
        return str(system["agentId"]).strip()
    if agents.get("ownership") == "explicit":
        return str(rows[0]["id"]) if len(rows) == 1 else ""
    marked = [r for r in rows if r.get("default") is True]
    return str((marked or rows or [{"id": "main"}])[0]["id"])


def _desk_job(name):
    return str(name).startswith(DESK_JOB_PREFIXES)


# The CEO id older builds wrote into jobs: the literal main, or the old dept-ceo.
LEGACY_CEO_IDS = ("main", "dept-ceo")


def _ceo_id(cfg):
    """The live CEO id for this config (core_roster.resolve_ceo_id, the one rule)."""
    if roster is not None and hasattr(roster, "resolve_ceo_id"):
        try:
            return str(roster.resolve_ceo_id(cfg or {}) or "")
        except Exception:  # noqa: BLE001 - an unreadable config keeps the legacy id
            pass
    return CEO_ID


def _job_ceo_redirect(owner, live_lower, ceo):
    """The CEO id a non-live legacy-CEO owner re-points to, or "" when none.

    A job whose agentId is the literal ``main`` (or the older ``dept-ceo``) on a
    box where that id is not live is owned by the CEO (the agent the owner's
    channel reaches). Only those literals are re-pointed, and only to a live
    CEO: a job owned by any other non-live id is never touched here.
    """
    if not owner or owner.lower() in live_lower:
        return ""
    if owner.lower() not in LEGACY_CEO_IDS:
        return ""
    if not ceo or ceo.lower() not in live_lower:
        return ""
    return ceo


def _repoint_ceo_jobs(box):
    """Idempotent repair pass: re-point jobs that run as a non-live CEO literal
    (main / dept-ceo) to the live CEO through the gateway's own ``cron edit``
    (``_cron_repoint``, the same command a fold moves jobs with). Never deletes a
    job, never flips its enabled bit; a job owned by any other non-live id is left
    alone (the proof reports it).

    Returns (moved, failed): moved = [{id, name, from, to}] (rollback re-points
    each ``from``); failed = [{id, name, from, to, error}].
    """
    moved, failed = [], []
    jobs, ok, _why = _cron_inventory(box)
    if not ok:
        return moved, failed
    cfg = box.maybe_cfg() or {}
    live_lower = _live_ids_lower(cfg)
    ceo = _ceo_id(cfg)
    dflt = _box_default_agent(box)
    before_enabled = {}
    for job in jobs:
        owner = _job_runs_as(job, dflt)
        target = _job_ceo_redirect(owner, live_lower, ceo)
        if not target:
            continue
        key = _job_key(job)
        name = str(job.get("name") or key)
        row = job
        if _cron_inference_binding(job) is None:
            store_row = _cron_store_job(box, key)  # H2: the row's own binding may live in the store
            if store_row is not None and isinstance(store_row.get("inferenceBinding"), dict):
                row = dict(job, inferenceBinding=store_row["inferenceBinding"])
        good, detail = _cron_repoint(key, target, box, job=row)
        if not good:
            failed.append({"id": key, "name": name, "from": owner, "to": target,
                           "error": str(detail).strip()})
            continue  # item 34: keep going so every job is tried in one pass
        before_enabled[key] = _job_enabled(job)
        moved.append({"id": key, "name": name, "from": owner, "to": target})
    if moved:
        jobs2, ok2, _why2 = _cron_inventory(box)
        if ok2:
            by_key = {_job_key(j): j for j in jobs2}
            for row in moved:
                now = by_key.get(row["id"])
                if now is None:
                    continue
                # H4: a move that flipped the enabled bit is re-applied to its before value.
                want, got = before_enabled.get(row["id"]), _job_enabled(now)
                if want is not None and got is not None and got != want:
                    _cron_set_enabled(row["id"], want, box)
    return moved, failed


def _config_write(box, mutate):
    """Every settings write: strict load, no re-sort, then a strict re-read.

    A write whose bytes do not read back as the object written is a failure,
    never a silent success (item 9).
    """
    def run():
        cfg = load_config_strict(box.config)
        before = json.loads(json.dumps(cfg))
        if mutate(cfg) is False:
            return False
        if cfg == before:
            return True  # B3: equal-content no-op; no rewrite, no mtime churn
        _write_json(box.config, cfg, sort_keys=False)
        try:
            after = load_config_strict(box.config)
        except ValueError as exc:
            _write_bytes_if_changed(box.config, json.dumps(before, indent=2).encode("utf-8"))
            raise Failed("settings write did not read back: %s" % exc)
        if after != cfg:
            _write_bytes_if_changed(box.config, json.dumps(before, indent=2).encode("utf-8"))
            raise Failed("settings write did not read back")
        # G1/G2: every converter config write ends reasoning-complete.
        # ponytail: in-process merge, no subprocess; upgrade = shell out to
        # scripts/ensure-reasoning.py when the converter runs standalone
        # away from the onboarding scripts tree.
        try:
            import importlib.util as _ilu
            _spec = _ilu.spec_from_file_location("_g1_ensure", Path(__file__).resolve().parents[2] / "scripts" / "ensure-reasoning.py")
            _er = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_er)
            _er.ensure_doc(_er._provider_block(cfg), {})
            _write_json(box.config, cfg, sort_keys=False)
        except Exception:
            pass  # reasoning guard is additive; the write above already proved
        return True

    if workforce_state is not None and hasattr(workforce_state, "lock"):
        with workforce_state.lock(box.config):
            return run()
    return run()


def _ceo_tools_only(before, after, successors=None):
    """True when the only root-``tools`` change is ``_ensure_ceo``'s extension.

    ``_ensure_ceo`` (WS1-b / addendum status A27) writes ROOT ``tools``:
    ``sessions.visibility`` and ``agentToAgent`` -- the two keys the per-agent
    schema rejects (CHANGELOG v16.1.3). WS1 item 9's whole-file proof must
    follow them there without becoming a hole: each key may only APPEAR (never
    change or vanish), in exactly the shape the installed build writes
    (``visibility`` = ``all``; ``agentToAgent`` = ``{enabled: true,
    allow: ["*"]}``), and every other key of ``tools`` must be deep-equal.

    Z11 B2: an existing ``agentToAgent`` may also differ by retiring one
    listed id to its approved successor — same keys, same ``enabled``, and
    ``allow`` equal once retired ids map forward. Nothing else moves.
    """
    b = before.get("tools") if isinstance(before.get("tools"), dict) else {}
    a = after.get("tools") if isinstance(after.get("tools"), dict) else {}
    if not isinstance(before.get("tools"), dict) and not isinstance(after.get("tools"), dict):
        return before.get("tools") == after.get("tools")
    for key in set(b) | set(a):
        if key not in ("sessions", "agentToAgent"):
            if b.get(key) != a.get(key):
                return False
    b_sess = b.get("sessions") if isinstance(b.get("sessions"), dict) else None
    a_sess = a.get("sessions") if isinstance(a.get("sessions"), dict) else None
    if b_sess is None and a_sess is not None:
        if a_sess != {"visibility": "all"}:
            return False
    elif b_sess is not None:
        if a_sess is None:
            return False
        for key in set(b_sess) | set(a_sess):
            if key == "visibility":
                continue
            if b_sess.get(key) != a_sess.get(key):
                return False
        # _ensure_ceo's setdefault only ADDS visibility, never changes one.
        if "visibility" in b_sess:
            if b_sess.get("visibility") != a_sess.get("visibility"):
                return False
        elif a_sess.get("visibility") != "all":
            return False
    b_a2a, a_a2a = b.get("agentToAgent"), a.get("agentToAgent")
    if b_a2a is not None and b_a2a != a_a2a:
        if not successors or not _retargeted_equal(b_a2a, a_a2a, successors):
            return False
    if b_a2a is None and a_a2a is not None:
        if a_a2a != {"enabled": True, "allow": ["*"]}:
            return False
    return True

def _additive_only(before, after):
    """True when ``after`` only ADDS keys/values to ``before``, never changes one.

    Recursive: dicts recurse key-by-key; lists must be deep-equal (no
    element added/removed/changed); scalars must be deep-equal. A key
    present before must survive with an equal (or recursively additive)
    value; a brand-new key may hold anything the gateway materialized.
    """
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before:
            if key not in after:
                return False
            if not _additive_only(before[key], after[key]):
                return False
        return True
    return before == after


def _gateway_channels_only(before, after):
    """True when the only ``channels`` change is the gateway's own materialization.

    F5 (a client, CANARY-RERUN-PROBLEMS item 6): the running gateway rewrites
    the channels section during a convert run (telegram account defaults
    materialize into openclaw.json), and the whole-file proof failed every
    run with ``settings section changed: channels`` — then the caller
    restored the before-bytes over the gateway's write.

    G5 (roll-4 item 5, live=55 expected=26): F5's proof allowed only
    top-level ``telegram.defaultAccount``/``mediaMaxMb``. The real gateway
    materializes the whole nested account shape instead (repo-proven in
    ``configure-operator-telegram.sh`` / ``diagnose-telegram-config.sh``):
    ``accounts.default.{botToken,allowFrom,dmPolicy,mediaMaxMb}`` copied
    from the legacy top-level telegram fields, ``defaultAccount``,
    ``mediaMaxMb``, ``streaming``/``network`` channel defaults. F5 rejected
    every ``accounts.*`` addition, so a client still failed identically.

    The gateway owns this section, so the proof is now: every value that
    existed before survives (deep-equal, or recursively additive inside a
    dict the gateway extended); the gateway may only ADD keys at any depth
    under ``channels``. A changed scalar (``enabled`` flip), a deleted key
    or section, or a changed list element is a real hand edit and still
    fails — F5's adversarial cases (section delete, enabled flip) preserved.
    ponytail: additive-only at any depth, no per-field allowlist; ceiling
    is a NEW top-level channel the gateway invents mid-run being accepted
    as churn — acceptable, the gateway is the section owner, and a hand
    edit that only adds a whole channel is indistinguishable from it.
    """
    b = before.get("channels") if isinstance(before.get("channels"), dict) else {}
    a = after.get("channels") if isinstance(after.get("channels"), dict) else {}
    if not isinstance(before.get("channels"), dict) and not isinstance(after.get("channels"), dict):
        return before.get("channels") == after.get("channels")
    if not isinstance(after.get("channels"), dict):
        return False
    return _additive_only(b, a)


def _custom_head_models_only(b_entry, a_entry, agent_id, custom_heads):
    """Kept custom head whose entry only GAINED per-agent ``models`` catalog keys
    from the gateway/updater (filed Dec 31: a kept custom head failed the
    settings proof at ``models.<id>`` while every agent carried that catalog
    entry). Mirrors _gateway_channels_only: every value that existed before
    survives (additive-only at any depth); a changed value, a removed key, or
    any model/modelPolicy/tools/subagents/workspace change still fails. Only a
    client custom head id is tolerated here; standard agents stay byte-strict."""
    if not custom_heads or str(agent_id).lower() not in custom_heads:
        return False
    if not (isinstance(b_entry, dict) and isinstance(a_entry, dict)) or b_entry == a_entry:
        return False
    bm, am = b_entry.get("models"), a_entry.get("models")
    if not isinstance(am, dict) or not isinstance(bm or {}, dict):
        return False
    if not _additive_only(bm or {}, am):
        return False
    b2 = {k: v for k, v in b_entry.items() if k != "models"}
    a2 = {k: v for k, v in a_entry.items() if k != "models"}
    return b2 == a2


# U4 (Dec 22): fields the updater/gateway legitimately change on an agent
# between the converter's before-copy and a later --apply: the updater's
# embeddings guard sets memory.search.enabled=false (then the gateway
# normalises the key away), and materialize-dept-agents refreshes the
# memory-search default block. Only these keys are tolerated; any other
# field change (model, subagents, tools, workspace, name, ...) still fails.
_UPDATER_MEMORY_KEYS = ("enabled", "extraPaths", "multimodal", "fallback")


def _kept_package_name(aid, be, ae):
    """True when ``ae`` carries the kept three's package label (U4).

    The package ships KEPT_LABELS for dept-podcast / dept-presentations /
    dept-master-orchestrator (materialize-dept-agents + core_roster). Any other
    name on a kept id (e.g. a client rename to "Boss Lady") is not the package.
    A shipped default name with an owner given name ("... - Ana") moves to the
    label with the suffix kept (roster._effective_name), which is still the
    package's name; a client-chosen name never moves.
    """
    label = KEPT_LABELS.get(aid)
    if not label or not isinstance(ae, dict):
        return False
    name = ae.get("name")
    if name == label:
        return True
    if roster is None or not isinstance(be, dict):
        return False
    try:
        return name == roster._effective_name(label, be.get("name"), aid)
    except Exception:  # noqa: BLE001 - no roster judgement, no tolerance
        return False


def _rebase_model_policy(row, lent):
    """Copy the live per-agent ``modelPolicy.allow`` list into the frozen copy
    row, the same way the model block is rebased in _rebase_unowned: the roll
    refreshes every agent's shared allow list between runs (filed Dec 31: the
    settings proof flagged ``modelPolicy.allow`` on an untouched agent). Only
    ``allow`` is updater-owned; any other modelPolicy key stays frozen so a
    client/foreign policy edit still fails the proof."""
    lpol = lent.get("modelPolicy") if isinstance(lent, dict) else None
    rpol = row.get("modelPolicy") if isinstance(row.get("modelPolicy"), dict) else None
    if isinstance(lpol, dict) and "allow" in lpol:
        if rpol is None:
            rpol = row["modelPolicy"] = {}
        rpol["allow"] = json.loads(json.dumps(lpol["allow"]))
        return
    if rpol is not None and "allow" in rpol:
        rpol.pop("allow", None)
        if not rpol:
            row.pop("modelPolicy", None)


def _rebase_updater_fields(row, lent, aid):
    """U4: copy the updater-owned fields of one agent entry from live into the
    frozen copy (called only by _rebase_unowned, before the settings proof).

    Owned by the updater/gateway: memory.search.{enabled,extraPaths,multimodal,
    fallback} (the embeddings guard + normaliser; a key absent live is dropped),
    modelPolicy.allow (the shared allow list refreshed between runs) and the
    kept three's package label name. Every other field stays frozen so a
    client/foreign edit is still judged by the proof.
    """
    lmem = lent.get("memory") if isinstance(lent.get("memory"), dict) else {}
    lsrch = lmem.get("search") if isinstance(lmem.get("search"), dict) else {}
    mem = row.get("memory") if isinstance(row.get("memory"), dict) else {}
    srch = mem.get("search") if isinstance(mem.get("search"), dict) else {}
    for k in _UPDATER_MEMORY_KEYS:
        if k in lsrch:
            srch[k] = json.loads(json.dumps(lsrch[k]))
        else:
            srch.pop(k, None)
    if srch:
        mem["search"] = srch
        row["memory"] = mem
    else:
        mem.pop("search", None)
        if mem:
            row["memory"] = mem
        else:
            row.pop("memory", None)
    if _kept_package_name(aid, row, lent):
        row["name"] = lent.get("name")
    _rebase_model_policy(row, lent)


def _memory_only_ids(before, after):
    """Ids whose before->after delta is ONLY updater-managed memory-or-kept-name fields.

    1) memory.search deltas the updater/gateway own: added extraPaths (E4 head
       refresh may have run in an earlier apply while this run's is a no-op),
       plus ANY shape of the known updater-managed keys (enabled, extraPaths,
       multimodal, fallback) - e.g. before has memory.search.enabled=false and
       after lacks it, or the guard adds/changes enabled/multimodal/fallback.
       A memory.search key NOT in that set (provider/model/remote) still fails.
    2) the kept three's package rename (KEPT_LABELS: dept-podcast, dept-
       presentations, dept-master-orchestrator): when before/after differ only
       in the agent's name and the after name is the package's label
       (KEPT_LABELS, optionally with an owner given name kept by
       roster._effective_name) - e.g. before "Podcast", after
       "Podcast Specialist (Creative & Media)". Any other rename (e.g.
       "Boss Lady") still fails.

    Any other field (model, subagents, tools, workspace, systemPrompt, ...) on
    the same agent still fails - the original entry must match after stripping
    these tolerated fields.
    """
    def _entries(cfg):
        a = (cfg or {}).get("agents") if isinstance(cfg, dict) else None
        e = a.get("entries") if isinstance(a, dict) else None
        return e if isinstance(e, dict) else {}

    b, a = _entries(before), _entries(after)
    out = set()
    for aid in set(b) | set(a):
        if aid not in b or aid not in a:
            continue
        be, ae = b[aid], a[aid]
        if be == ae or not isinstance(be, dict) or not isinstance(ae, dict):
            continue
        if _kept_package_name(aid, be, ae) and be.get("name") != ae.get("name"):
            be2, ae2 = dict(be), dict(ae)
            be2.pop("name", None)
            ae2.pop("name", None)
        else:
            be2, ae2 = be, ae
        def _strip(e):
            c = json.loads(json.dumps(e))
            mem = c.get("memory") if isinstance(c.get("memory"), dict) else {}
            srch = mem.get("search") if isinstance(mem.get("search"), dict) else {}
            for k in _UPDATER_MEMORY_KEYS:
                srch.pop(k, None)
            if not srch:
                mem.pop("search", None)
            if not mem:
                c.pop("memory", None)
            return c
        if _strip(be2) != _strip(ae2):
            continue
        # memory.search.extraPaths may only grow (a removed path is a real change)
        bpaths = (((be.get("memory") or {}).get("search") or {}).get("extraPaths") or []) if isinstance(be.get("memory"), dict) else []
        apaths = (((ae.get("memory") or {}).get("search") or {}).get("extraPaths") or []) if isinstance(ae.get("memory"), dict) else []
        if not (isinstance(bpaths, list) and isinstance(apaths, list) and all(p in apaths for p in bpaths)):
            continue
        out.add(aid)
    return out

def _diff_paths(a, b, prefix="", limit=6):
    """Dotted paths where two JSON values differ (for the settings proof message)."""
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            p = "%s.%s" % (prefix, k) if prefix else str(k)
            if k not in a or k not in b:
                out.append(p)
            else:
                out.extend(_diff_paths(a[k], b[k], p, limit))
            if len(out) >= limit:
                break
    elif a != b:
        out.append(prefix or "(value)")
    return out[:limit]


def _kept_repair_only(b_entry, a_entry, agent_id):
    """G2: a kept-three entry whose only delta is its package label and the
    memory-search guard toggle -- the two legitimate writes an update makes to
    a kept id (a client box: "settings changed an agent outside the plan:
    dept-podcast": name "Podcast" -> the kept label from the package, and
    memory.search.enabled=false from the updater's embeddings guard). Anything
    else (a client rename, a changed model, tools, subagents) still fails."""
    if agent_id not in KEPT_THREE or not isinstance(b_entry, dict) or not isinstance(a_entry, dict):
        return False
    if b_entry == a_entry:
        return False
    b = json.loads(json.dumps(b_entry))
    a = json.loads(json.dumps(a_entry))
    if b.get("name") != a.get("name"):
        valid = {KEPT_LABELS.get(agent_id)}
        if agent_id == "dept-master-orchestrator":
            valid.add("CEO / Master Orchestrator")
        if a.get("name") not in valid:
            return False
        b["name"] = a["name"]
    for row in (b, a):
        mem = row.get("memory") if isinstance(row.get("memory"), dict) else None
        if isinstance(mem, dict):
            srch = mem.get("search") if isinstance(mem.get("search"), dict) else None
            if isinstance(srch, dict):
                srch.pop("enabled", None)
                if not srch:
                    mem.pop("search", None)
            if not mem:
                row.pop("memory", None)
    return b == a


def _touched_ids(receipt, changed=()):
    """G2/4: ids this run itself added/registered, folded, restored, or repaired --
    the converter's own write touches. Same set the converter's settings proof
    always allowed (added / retired / folded heads / restored / CEO / repaired /
    memory-path ids). Real tamper (an agent nobody here touched) still fails;
    the kept-three repair fields are allowed separately by _kept_repair_only."""
    touched = set(changed or ())
    for row in (receipt or {}).get("added") or []:
        if isinstance(row, dict) and row.get("id"):
            touched.add(str(row["id"]))
    for row in (receipt or {}).get("retired") or []:
        if not isinstance(row, dict):
            continue
        if row.get("id"):
            touched.add(str(row["id"]))
        if row.get("done") and row.get("head"):
            touched.add(str(row["head"]))
        if row.get("restored") and row.get("id"):
            touched.add(str(row["id"]))
    touched.add(str(CEO_ID or ""))
    return {x for x in touched if x}


def _prove_settings(before, after, allowed_ids, successors=None, receipt=None, custom_heads=None):
    """Item 9's after-write proof, for the whole settings file.

    Every top-level key survives; every section other than ``agents``,
    ``bindings``, root ``tools`` (only through ``_ceo_tools_only``), root
    ``channels`` (only through ``_gateway_channels_only`` -- the running
    gateway owns that section and materializes its defaults mid-run) and a
    kept custom head's additive per-agent ``models`` catalog
    (``_custom_head_models_only``) is deep-equal; inside ``agents`` only the
    named ids differ; inside ``bindings`` only ``agentId`` values differ.
    Returns (ok, why). ``successors`` (Z11) allows a retired id in an allow
    list to read back as its approved successor and nothing else.
    ``custom_heads`` is the plan's kept client custom-head id set; only those
    ids get the additive ``models`` tolerance.
    """
    for key in before:
        if key not in after and key not in GATEWAY_STAMP_SECTIONS:
            return False, "settings lost top-level key %s" % key
    for key in set(before) | set(after):
        if key in ("agents", "bindings") or key in GATEWAY_STAMP_SECTIONS:
            continue
        if key == "tools":
            if not _ceo_tools_only(before, after, successors):
                return False, "settings section changed: tools"
            continue
        if key == "channels":
            if not _gateway_channels_only(before, after):
                return False, "settings section changed: channels"
            continue
        if key == "models":
            # A planned head added with no model key may add to this section; every
            # value that existed before must survive byte-identical.
            if not _additive_only(before.get(key), after.get(key)):
                return False, "settings section changed: models"
            continue
        if before.get(key) != after.get(key):
            return False, "settings section changed: %s" % key
    if before.get("agents") != after.get("agents"):
        b_agents = before.get("agents") if isinstance(before.get("agents"), dict) else {}
        a_agents = after.get("agents") if isinstance(after.get("agents"), dict) else {}
        for key in set(b_agents) | set(a_agents):
            if key == "entries":
                continue
            if b_agents.get(key) != a_agents.get(key):
                return False, "settings agents.%s changed" % key
        b_entries = b_agents.get("entries") if isinstance(b_agents.get("entries"), dict) else {}
        a_entries = a_agents.get("entries") if isinstance(a_agents.get("entries"), dict) else {}
        custom_head_ids = {str(x).lower() for x in (custom_heads or ())}
        for agent_id in set(b_entries) | set(a_entries):
            if b_entries.get(agent_id) == a_entries.get(agent_id):
                continue
            if _custom_head_models_only(b_entries.get(agent_id), a_entries.get(agent_id),
                                        agent_id, custom_head_ids):
                continue
            # A touched agent that already existed never has its model changed.
            if (isinstance(b_entries.get(agent_id), dict) and isinstance(a_entries.get(agent_id), dict)
                    and b_entries[agent_id].get("model") != a_entries[agent_id].get("model")):
                return False, "settings section changed: models"
            if agent_id in allowed_ids:
                continue
            # G2: the converter's own write this run (a kept id registered or
            # repaired, a head repaired) is never "outside the plan" -- only
            # when the delta is the repair's own fields (kept label off a
            # shipped placeholder / memory-search guard toggle). A client name
            # or any other field still fails.
            if agent_id in KEPT_THREE and _kept_repair_only(b_entries.get(agent_id), a_entries.get(agent_id), agent_id):
                continue
            # Z11 B2: a head outside the plan may differ only by a retired id
            # in subagents.allowAgents reading back as its approved successor.
            if successors and _retargeted_equal(
                    b_entries.get(agent_id), a_entries.get(agent_id), successors):
                continue
            _why = (", ".join(_diff_paths(b_entries.get(agent_id), a_entries.get(agent_id)))
                    if b_entries.get(agent_id) != a_entries.get(agent_id) else "")
            return False, "settings changed an agent outside the plan: %s%s" % (
                agent_id, " (%s)" % _why if _why else "")
        b_list = b_agents.get("list") if isinstance(b_agents.get("list"), list) else []
        a_list = a_agents.get("list") if isinstance(a_agents.get("list"), list) else []
        b_by = {r.get("id"): r for r in b_list if isinstance(r, dict)}
        a_by = {r.get("id"): r for r in a_list if isinstance(r, dict)}
        for agent_id in set(b_by) | set(a_by):
            if b_by.get(agent_id) == a_by.get(agent_id):
                continue
            if _custom_head_models_only(b_by.get(agent_id), a_by.get(agent_id),
                                        agent_id, custom_head_ids):
                continue
            if agent_id in allowed_ids:
                continue
            if agent_id in KEPT_THREE and _kept_repair_only(b_by.get(agent_id), a_by.get(agent_id), agent_id):
                continue
            if successors and _retargeted_equal(
                    b_by.get(agent_id), a_by.get(agent_id), successors):
                continue
            return False, "settings changed an agent outside the plan: %s%s" % (
                agent_id, (" (%s)" % ", ".join(_diff_paths(b_by.get(agent_id), a_by.get(agent_id)))
                           if b_by.get(agent_id) != a_by.get(agent_id) else ""))
    if before.get("bindings") != after.get("bindings"):
        b_rows = before.get("bindings") if isinstance(before.get("bindings"), list) else []
        a_rows = after.get("bindings") if isinstance(after.get("bindings"), list) else []
        # A2: compare by stable key (_binding_key), never by list position, so a
        # binding an owner or the operator moved or re-pointed is not a false
        # failure. Every before key must survive as many times as it existed
        # (multiset compare) OR be covered by a recorded bindings_moved row
        # (key, or match + from -> to when the agentId was re-pointed). A row
        # only in after is an owner addition (bindings_added_since), not a fail.
        if not all(isinstance(r, dict) for r in b_rows + a_rows):
            return False, "settings bindings changed shape"
        from collections import Counter as _Counter
        b_keys = _Counter(_binding_key(r) for r in b_rows)
        a_keys = _Counter(_binding_key(r) for r in a_rows)
        moved_keys = _Counter()
        moved_pairs = _Counter()
        for row in (receipt or {}).get("retired") or []:
            if not isinstance(row, dict):
                continue
            for m in row.get("bindings_moved") or []:
                if not isinstance(m, dict):
                    continue
                if m.get("key"):
                    moved_keys[str(m["key"])] += 1
                if m.get("from") and m.get("to") and m.get("match") is not None:
                    moved_pairs[(str(m.get("from")), str(m.get("to")))] += 1
        # match key -> list of (agentId, multiset count) in before / after
        b_by_match, a_by_match = {}, {}
        for r in b_rows:
            b_by_match.setdefault(json.dumps(r.get("match"), sort_keys=True), []).append(str(r.get("agentId") or ""))
        for r in a_rows:
            a_by_match.setdefault(json.dumps(r.get("match"), sort_keys=True), []).append(str(r.get("agentId") or ""))
        for key, n in b_keys.items():
            need = n - a_keys.get(key, 0)
            if need <= 0:
                continue
            covered = min(need, moved_keys.get(key, 0))
            if covered >= need:
                continue
            # a re-pointed row: its match is present in after under the new head
            try:
                _match = json.loads(key).get("match")
            except ValueError:
                _match = None
            _mt = json.dumps(_match, sort_keys=True)
            for aid in b_by_match.get(_mt, []):
                if covered >= need:
                    break
                for (frm, to), cnt in list(moved_pairs.items()):
                    if frm == aid and to in a_by_match.get(_mt, []) and cnt > 0:
                        moved_pairs[(frm, to)] -= 1
                        covered += 1
                        break
            if covered < need:
                return False, "settings binding changed beyond agentId"
        added_since = []
        for key, n in a_keys.items():
            extra = n - b_keys.get(key, 0)
            if extra > 0:
                added_since.extend([key] * extra)
        if added_since and isinstance(receipt, dict):
            receipt["bindings_added_since"] = added_since
    return True, "settings proved"


def _retire_settings_failure(receipt, reason):
    """A2: clear a stale settings_proof_failure into settings_proof_history.

    The proof is an after-write proof; its old failure must not survive on a
    run that wrote nothing (the consolidated verified finish re-evaluates it).
    """
    if not isinstance(receipt, dict):
        return False
    why = receipt.pop("settings_proof_failure", None)
    if not why:
        return False
    receipt.setdefault("settings_proof_history", []).append({
        "why": why,
        "cleared_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "reason": str(reason or ""),
    })
    return True


def _state_update(box, mutate):
    if workforce_state is not None:
        workforce_state.update(str(box.state), mutate)
        return
    state = box.st()
    before = json.loads(json.dumps(state))
    mutate(state)
    if state == before:
        return  # B3: marker already set; skip equal-content rewrite
    _write_json(box.state, state, sort_keys=True)


# ─── paths on the box ──────────────────────────────────────────────────────
def resolve_root(explicit):
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("OPENCLAW_ROOT") or ""
    if env:
        return Path(env).expanduser().resolve()
    if Path("/data/.openclaw").is_dir():
        return Path("/data/.openclaw")
    return (Path.home() / ".openclaw").resolve()


def _copy_root_pin():
    pin = os.environ.get("OPENCLAW_ROOT") or os.environ.get("OC_ROOT") or os.environ.get("OC_CONFIG") or ""
    return Path(pin).expanduser().resolve() if pin else None


def _inside_copy(cand, box):
    """Z23: in copy mode (explicit pin != live home roots) a candidate outside
    the pinned/box root is unsafe. Live runs (no pin) unchanged."""
    pin = _copy_root_pin()
    if pin is None:
        return True
    live = {(Path.home() / ".openclaw").resolve(), Path("/data/.openclaw")}
    root = Path(box.root).expanduser().resolve()
    if root in live and pin not in live:
        #Box root IS a live root while pin names a copy: only candidates under
        #the pin pass (line below); live-tree candidates are dropped, never
        #remapped. (Was a no-op branch implying a remap that never happened.)
        pass
    cand_r = Path(cand).expanduser()
    # resolve existing parent for new paths
    try:
        cand_r = cand_r.resolve()
    except Exception:
        return False
    return cand_r == root or root in cand_r.parents or cand_r == pin or pin in cand_r.parents


def _tree_candidates(box, state):
    cands = []
    company_root = state.get("companyRoot")
    if isinstance(company_root, str) and company_root:
        _cr = Path(company_root) / "departments"
        if _inside_copy(_cr, box):
            cands.append(_cr)
    slug = state.get("companySlug") or state.get("clientSlug") or ""
    for base in (Path.home() / "Downloads" / "openclaw-master-files" / "zero-human-company",
                 Path("/data/openclaw-master-files/zero-human-company"),
                 box.root / "workspace" / "zero-human-company"):
        if isinstance(slug, str) and slug and (base / slug / "departments").is_dir():
            cands.append(base / slug / "departments")
    cands.append(box.root / "workspace" / "departments")
    cands.append(box.root / "departments")
    return [cand for cand in cands if _inside_copy(cand, box)]

def departments_root(box, state):
    cands = _tree_candidates(box, state)
    for cand in cands:
        if cand.is_dir():
            return cand
    return cands[0] if cands else box.root / "departments"

_MIGRATE_MOD = None
def _load_mover():
    """The folder mover module, loaded beside this file. Degrades to None."""
    global _MIGRATE_MOD
    if _MIGRATE_MOD is not None:
        return _MIGRATE_MOD
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location("ccc_migrate", str(HERE / "migrate-departments-to-ten.py"))
    _mod = _ilu.module_from_spec(_spec)
    try:
        _spec.loader.exec_module(_mod)
    except Exception:  # noqa: BLE001 - a missing helper degrades to the local list
        return None
    _MIGRATE_MOD = _mod
    return _mod

def departments_trees(box, state):
    """Every departments tree for this box, first tree first.

    F1 (RC1, Dec 18): ``departments_root`` returns the first existing tree
    only, so a department that lives in a second tree (a client Mac:
    zero-human-company tree holds 7 shipped departments, workspace tree
    holds all 11) never got its head registered and its specialties never
    folded. Order: the converter's own candidates that exist, then every
    extra tree the mover's resolver finds (``resolve_departments_trees``,
    the shared resolver the folder mover uses), filtered the same way.
    Existing only; the first tree is always ``departments_root()``.
    """
    trees, seen = [], set()
    def _add(p):
        try:
            rp = Path(p).resolve()
        except OSError:
            return
        if str(rp) in seen or not rp.is_dir():
            return
        seen.add(str(rp))
        trees.append(Path(p))
    for cand in _tree_candidates(box, state):
        _add(cand)
    try:
        _mod = _load_mover()
        if _mod is not None:
            _rows, _s = _mod.resolve_departments_trees()
            for _row in _rows or ():
                if isinstance(_row, dict) and _row.get("path"):
                    _add(_row["path"])
    except Exception:  # noqa: BLE001 - a broken resolver degrades to the local list
        pass
    # Keep the first tree first: when the converter's own pick is missing
    # entirely (no tree exists), stay with the single legacy fallback so
    # callers see today's value instead of an empty list.
    if not trees:
        return [departments_root(box, state)]
    first = departments_root(box, state)
    try:
        _first_rp = first.resolve()
    except OSError:
        _first_rp = None
    if _first_rp is not None:
        for _i, _t in enumerate(trees):
            try:
                if _t.resolve() == _first_rp:
                    if _i:
                        trees.insert(0, trees.pop(_i))
                    break
            except OSError:
                continue
    return trees


def _folder_key(name):
    """Folder-name key, same decor rule as create_role_workspaces.norm_dept."""
    import re as _re
    value = _re.sub(r"^dept[-_]|[-_]dept$", "", str(name or "").strip().lower())
    return _re.sub(r"-{2,}", "-", value.replace("_", "-")).strip("-")


def _placeholder_slug(value):
    key = _folder_key(value)
    return key in ("no-custom-teams", "no-custom-team", "none", "n-a", "na",
                   "no-teams", "no-team", "no-custom")


def _kept_folder(trees, agent_id):
    """F3: the real folder for one kept-by-name agent, or None.

    creative-media/podcast, creative-media/presentations,
    leadership-planning/master-orchestrator (see KEPT_FOLDERS).
    """
    pair = KEPT_FOLDERS.get(str(agent_id))
    if not pair:
        return None
    for tree in trees or ():
        cand = Path(tree) / pair[0] / pair[1]
        if cand.is_dir():
            return cand
    return None


def head_folder(depts_root, dept_id):
    """Real folder for a department slug, or None. Never invents a folder.

    G8 (round 5): a custom slug like ``daily-briefings`` has no literal folder;
    the real folder on the operator Mac is ``daily-briefing-dept``. Resolve by
    scanned evidence only, in order: literal, ``<slug>-dept``, ``<slug minus
    trailing -s>-dept`` (only when that folder exists), then any top-level
    folder whose decor-stripped key equals the slug key or its singular.
    Placeholder slugs (``no-custom-teams``) never resolve.
    """
    if not dept_id or _placeholder_slug(dept_id):
        return None
    if isinstance(depts_root, (list, tuple)):
        for _tree in depts_root:
            _hit = head_folder(Path(_tree), dept_id)
            if _hit is not None:
                return _hit
        return None
    root = Path(depts_root)
    folder = root / dept_id
    if folder.is_dir():
        return folder
    if dept_id == "general":
        legacy = root / "operations-delivery" / "general-task"
        if legacy.is_dir():
            return legacy
    # NOTE: the general legacy is checked before the generic decor scan below.
    # F1 (RC1): ``depts_root`` may be a LIST of every departments tree on the
    # box (``departments_trees()``); resolve in the FIRST tree that holds the
    # folder, so a head is registered at the folder where it really is.
    key = _folder_key(dept_id)
    candidates = [root / ("%s-dept" % dept_id)]
    if key.endswith("s") and len(key) > 1:
        singular = key[:-1]
        candidates.append(root / ("%s-dept" % singular))
        candidates.append(root / singular)
    for cand in candidates:
        if cand.is_dir():
            return cand
    if not root.is_dir():
        return None
    targets = {key}
    if key.endswith("s") and len(key) > 1:
        targets.add(key[:-1])
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return None
    for entry in entries:
        try:
            if entry.is_dir() and _folder_key(entry.name) in targets:
                return entry
        except OSError:
            continue
    return None


def _valid_workspace(value):
    """A registrable workspace: a real path string, never ``None`` text/missing."""
    text = str(value or "").strip()
    return bool(text) and text.lower() not in ("none", "null", "undefined")


# ─── verdict and memory hashes ─────────────────────────────────────────────
def verdict(state):
    verification = state.get("completionVerification")
    verification = verification if isinstance(verification, dict) else {}
    return {
        "status": str(state.get("status") or ""),
        "verdict": str(verification.get("verdict") or ""),
        "finalized": bool(state.get("finalized")),
    }


def memory_hashes(depts_root, agents_dir, prefixes=None):
    _ = prefixes  # Fable F1: kept for callers; whole-tree guard deleted.
    out = {}
    for base in (depts_root, agents_dir):
        base = Path(base) if base else None
        if not base or not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(base)
            parts = rel.parts
            if path.name != "MEMORY.md" and "memory" not in parts[:-1]:
                continue
            # A head's own files at a department CONTAINER root are state
            # (CORE-07), not the client's memory.
            if (path.name in HEAD_FILES and len(parts) == 2
                    and _is_container(base / parts[0])):
                continue
            out[str(rel)] = _sha(path)
    return out


# ─── planning ──────────────────────────────────────────────────────────────
def plan_add(box, state, plan=None):
    """Heads to register: a kept department with a real folder and no entry."""
    cfg = box.cfg()
    rows = plan if plan is not None else plan_roster(state, cfg)
    if rows is None:
        return [], {"heads": [], "custom": [], "depts_root": str(departments_root(box, state))}
    live_ids = {rid.lower() for rid in _live_ids(cfg)}
    _journal_all = set(_journal_ids(box)[1])
    # D2: a converter-retired department never comes back, even when a caller
    # passes a stale plan. Compare bare and dept- forms.
    _retired = {str(x).lower() for x in (rows.get("removed_departments") or ())}
    _retired |= {"dept-%s" % x for x in list(_retired) if not x.startswith("dept-")}
    # F1 (RC1): resolve every department's folder across every tree; a head
    # whose folder lives only in a second tree registers at that folder.
    _trees = departments_trees(box, state)
    depts_root = _trees[0]
    adds = []
    for head in rows.get("heads", []) + rows.get("custom_heads", []):
        agent_id = str(head.get("id") or "")
        if _placeholder_slug(str(head.get("department") or "")) \
                or _placeholder_slug(str(head.get("label") or "")):
            continue
        # F1: never re-register retired id; pre-repair clears live rows, but
        # a row with no live entry here blocks the add until repair runs.
        if agent_id.lower() in _journal_all:
            continue
        if agent_id.lower() in _retired:
            continue
        if not agent_id or agent_id.lower() in live_ids or agent_id in ADD_GUARD:
            continue
        folder = head_folder(_trees, str(head.get("department") or ""))
        if folder is None:
            continue
        adds.append({
            "id": agent_id,
            "name": str(head.get("name") or agent_id),
            "workspace": str(folder),
            "agentDir": str(box.agents / agent_id),
        })
    # F3 (Fable Dec 21): the kept three are expected but were never registered;
    # allow them when absent and their department folder exists (creative-media/
    # podcast, creative-media/presentations, leadership-planning/master-
    # orchestrator). A missing folder prints why and plan_add skips it.
    for agent_id, (dept_id, sub) in sorted(KEPT_FOLDERS.items()):
        if agent_id in ADD_GUARD or agent_id.lower() in live_ids \
                or agent_id.lower() in _journal_all or agent_id.lower() in _retired:
            continue
        folder = None
        for tree in _trees:
            cand = Path(tree) / dept_id / sub
            if cand.is_dir():
                folder = cand
                break
        if folder is None:
            print("%s kept %s: no folder %s/%s, dropped from expected"
                  % (P, agent_id, dept_id, sub))
            continue
        adds.append({
            "id": agent_id,
            "name": KEPT_LABELS.get(agent_id, agent_id),
            "workspace": str(folder),
            "agentDir": str(box.agents / agent_id),
        })
    return adds, {"heads": rows.get("heads", []), "custom": rows.get("custom_heads", []),
                  "depts_root": str(depts_root)}


def _live_ids(cfg):
    rows = [str(k) for k in (_entries(cfg) or {})]
    rows += [str(row.get("id")) for row in (cfg.get("agents", {}).get("list") or [])
             if isinstance(row, dict) and row.get("id")]
    return rows


def _live_rows(cfg):
    """(id, live entry-dict) pairs for BOTH roster shapes.

    Z11-D2: ``agents.list[]`` is still supported (read below, _entry,
    _put_entry, _live_ids all handle it); helpers reading only
    ``agents.entries`` returned {} on a list-shaped box. Read via
    core_roster.read_live_roster when present (same union lookup), else the
    local _entries/_entry fallback. Entries are the live cfg dicts, so a
    caller mutating one mutates cfg exactly as the entries-dict path did.
    ponytail: entries win on a case-insensitive duplicate id, mirroring
    read_live_roster.
    """
    seen, rows = set(), []
    for aid, entry in roster.read_live_roster(cfg) if roster is not None else (
            (str(k), v) for k, v in (_entries(cfg) or {}).items()):
        key = str(aid).lower()
        if key not in seen:
            seen.add(key)
            rows.append((str(aid), entry))
    if roster is None:
        for row in (cfg.get("agents", {}).get("list") or []):
            if isinstance(row, dict) and row.get("id") \
                    and str(row["id"]).lower() not in seen:
                seen.add(str(row["id"]).lower())
                rows.append((str(row["id"]), row))
    return rows


def preconditions(box, state):
    if is_root():
        return _ROOT_REFUSAL
    if str(state.get("status") or "").lower() in BUILDING:
        return "build running"
    _trees = departments_trees(box, state)
    if not any(Path(_t).is_dir() for _t in _trees):
        return "departments tree missing"
    known = _table().get("departments") or {}
    if known:
        _ok = False
        for _t in _trees:
            for _d in known:
                _p = Path(_t) / _d
                if _p.is_dir() and _is_container(_p):
                    _ok = True
                    break
            if _ok:
                break
        if not _ok:
            return "tree not in ten-department layout"
    return None


def _refresh_head_memory_paths(box, state, plan):
    """BOX-HOTFIX E4 H3: re-run specialty memory cover for EXISTING heads.

    head_entry only runs when a head is added, so a head registered by an
    earlier run keeps a stale/empty extraPaths forever. Every apply
    (convert + add phases) now recomputes _specialty_memory_paths for each
    live head and merges missing paths (never removes client-added paths;
    settings proof already allows these ids via `added`/touched set).
    General shell folder departments/general is covered when it exists:
    dept-general-task workspace may be departments/general-task while its
    specialties also live under departments/general (Mac E4: 17 + 1).
    Returns list of head ids changed. No write when nothing missing.
    """
    if plan is None:
        return []
    _trees = departments_trees(box, state)
    depts_root = _trees[0]
    general_shell = Path(depts_root) / "general"
    changed = []
    for head in (plan.get("heads") or []) + (plan.get("custom_heads") or []):
        hid = str(head.get("id") or "")
        if not hid or _placeholder_slug(str(head.get("department") or "")) \
                or _placeholder_slug(str(head.get("label") or "")):
            continue
        entry = _entry(box.cfg(), hid)
        if not isinstance(entry, dict) or not _valid_workspace(entry.get("workspace")):
            continue
        # Contained workspace only (k9): an absolute workspace outside the
        # given root remaps by suffix (_contained_path) or is skipped --
        # _specialty_memory_paths there would walk/read the live tree and
        # register live paths into a copy's config. Live root==home is
        # identity, unchanged.
        _ws = _contained_path(box, entry.get("workspace"))
        if _ws is None or not _ws.is_dir():
            continue
        want_row = {"workspace": str(_ws)}
        want = _specialty_memory_paths(want_row)
        # B8 E4: proof E4 unions workspace + departments-tree/<dept> folder.
        # Cover the same union here or tree-only specialties stay uncovered
        # forever (refresh ran, proof still fails). General shell included.
        _dept_slug = str(head.get("department") or "")
        _roots = []
        for _t in _trees:
            _r = Path(_t) / _dept_slug
            if _r not in _roots:
                _roots.append(_r)
        if hid == "dept-general-task":
            _roots.append(general_shell)
        for _r in _roots:
            if _r.is_dir() and os.path.realpath(str(_r)) != os.path.realpath(str(entry.get("workspace") or "")):
                want = want + _specialty_memory_paths({"workspace": str(_r)})
        have = []
        mem = entry.get("memory") if isinstance(entry.get("memory"), dict) else {}
        search = mem.get("search") if isinstance(mem.get("search"), dict) else {}
        if isinstance(search.get("extraPaths"), list):
            have = [str(x) for x in search["extraPaths"]]
        missing = [p for p in dict.fromkeys(want) if p not in have]
        if not missing:
            continue
        def _merge(cfg, _hid=hid, _missing=missing):
            ent = _entry(cfg, _hid)
            if not isinstance(ent, dict):
                return False
            mem2 = ent.get("memory") if isinstance(ent.get("memory"), dict) else {}
            search2 = mem2.get("search") if isinstance(mem2.get("search"), dict) else {}
            cur = search2.get("extraPaths") if isinstance(search2.get("extraPaths"), list) else []
            merged = list(cur) + [p for p in _missing if p not in cur]
            search2 = dict(search2)
            search2["extraPaths"] = merged
            search2.setdefault("multimodal", {"enabled": False, "modalities": []})
            search2.setdefault("fallback", "openai")
            mem2 = dict(mem2); mem2["search"] = search2
            ent["memory"] = mem2
            return True
        _config_write(box, _merge)
        changed.append(hid)
    return changed

def head_entry(row):
    """A head's entry; item 13 writes each specialty's memory into its search.

    No model, thinkingDefault or provider value is ever put on a head.
    """
    entry = {
        "name": row["name"],
        "workspace": row["workspace"],
        "agentDir": row["agentDir"],
        "subagents": {"allowAgents": ["*"]},
    }
    extra = _specialty_memory_paths(row)
    if extra:
        entry["memory"] = {"search": {
            "extraPaths": extra,
            "multimodal": {"enabled": False, "modalities": []},
            "fallback": "openai",
        }}
    return entry


def _specialty_memory_paths(row):
    """Every specialty MEMORY.md and memory/ folder under the head's folder.

    Check E4 (row A21) reads "every MEMORY.md and memory/ folder under its
    department folder", so the walk is recursive: on a real box a specialty
    keeps its roles two or three folders down (``creative-media/video/
    02-video-editor/MEMORY.md``), and a direct-children scan found 112 of the
    989 memory objects on the operator Mac. A ``memory/`` folder ends that
    branch (its own nesting is the memory store, not more specialties), the
    head's own root MEMORY.md/memory/ are never listed, and a symbolic link is
    never followed -- an old-layout link would otherwise list the same file
    twice.
    """
    root = Path(str(row.get("workspace") or ""))
    if not root.is_dir():
        return []
    out = []
    stack = [root]
    while stack:
        for child in sorted(stack.pop().iterdir()):
            if child.is_symlink():
                continue
            if not child.is_dir():
                continue
            if child.name.startswith(".") or child.name in LEGACY_CARRY_DIR_NAMES or child.name == CARRY_HOME_NAME:
                continue  # carry store, never a specialty memory path
            if child.name == "memory":
                out.append(str(child))
                continue
            memory_md = child / "MEMORY.md"
            if memory_md.is_file():
                out.append(str(memory_md))
            stack.append(child)
    return out


def _rename_ceo(cfg, state):
    """Row A4: name the main agent the CEO when its name is a shipped default.

    Returns the name that was replaced ("" when nothing changed) so the receipt
    can put it back on --rollback. A name the client set is never changed
    (row A16): only ``is_shipped_default_name`` values are replaced.
    """
    if roster is None or not isinstance(state, dict):
        return ""
    shipped = getattr(roster, "is_shipped_default_name", None)
    if shipped is None:
        return ""
    entry = _entry(cfg, CEO_ID)
    if not isinstance(entry, dict):
        return ""
    old = str(entry.get("name") or "")
    if not shipped(old, CEO_ID):
        return ""
    # The same two keys core_roster._agent_names reads, without the private call.
    names = state.get("company", {}).get("agentNames") if isinstance(
        state.get("company"), dict) else None
    if not isinstance(names, dict):
        names = state.get("agentNames")
    new = roster.ceo_display_name((names or {}).get("ceo") if isinstance(names, dict) else None)
    # Z30/D2: a personalised shipped default keeps its owner suffix, mirroring
    # core_roster._effective_name; never invent one when none was carried.
    given_fn = getattr(roster, "owner_given_name", None)
    given = given_fn(old, CEO_ID) if given_fn else ""
    if given and new and not str(new).endswith(" - " + given):
        new = "%s - %s" % (str(new).split(" - ")[0], given)
    if not new or old == new:
        return ""
    entry["name"] = new
    return old


def _ceo_write(cfg, state, seen):
    """One settings write: the CEO's name (row A4) then its controls (item 9).

    ``seen`` is a one-item list that receives the replaced name, so the caller
    can record it once per conversion and --rollback can put it back.
    """
    if isinstance(seen, list) and not seen:
        seen.append(_rename_ceo(cfg, state))
    _ensure_ceo(cfg)
    return True


def _ensure_ceo(cfg, state=None):
    """Item 9's CEO extension, on ROOT ``tools`` only (WS1-b).

    ``sessions`` and ``agentToAgent`` are ROOT ``tools`` keys: the per-agent
    ``tools`` schema is additionalProperties:false and rejects them
    (CHANGELOG v16.1.3: writing them per-agent skips the reload and takes the
    cron engine down). An existing ``agentToAgent`` is never touched — a
    client's own value stands. A missing one is written in the shape every
    installed write-site emits: ``{enabled: true, allow: ["*"]}``
    (``build-workforce.py``, ``apply-fleet-standards.sh``,
    ``apply-routing-fix.sh``; the live box reads back the same two keys).

    B1/B4: missing is the only thing filled. An explicitly empty list, an
    explicit ``enabled: false``, a wrong-typed block and every key this
    migration does not own (``subagents.model``, a client's tool or account
    restrictions) are left exactly as they stand — the old wholesale replace
    of ``entry["subagents"]`` dropped a client-chosen subagent model on every
    rerun. Never widen a scope, never turn communication on against a choice.
    """
    entry = _entry(cfg, CEO_ID)
    if not isinstance(entry, dict):
        return False
    tools = cfg.get("tools")
    if tools is None:
        tools = cfg["tools"] = {}
    if isinstance(tools, dict):
        sessions = tools.get("sessions")
        if sessions is None:
            sessions = tools["sessions"] = {}
        if isinstance(sessions, dict):
            sessions.setdefault("visibility", "all")
        tools.setdefault("agentToAgent", {"enabled": True, "allow": ["*"]})
    subagents = entry.get("subagents")
    if subagents is None:
        entry["subagents"] = {"allowAgents": ["*"]}
    elif isinstance(subagents, dict) and "allowAgents" not in subagents:
        # Merge in the one key the migration owns; model and every other
        # subagent setting survive (B4: unrelated subagent settings).
        subagents["allowAgents"] = ["*"]
    return True


def _retarget_successors(receipt):
    """id -> the approved successor the receipt recorded for a folded agent."""
    out = {}
    for row in (receipt or {}).get("retired") or []:
        if not isinstance(row, dict):
            continue
        old = str(row.get("id") or "")
        new = str(row.get("head") or row.get("rerouted_to") or "")
        if old and new and old != new:
            out[old] = new
    return out


def _retarget_list(values, successors):
    """(list, changed): retired ids to their successor, order kept, deduped."""
    out, changed, seen = [], False, set()
    for value in values:
        text = str(value)
        if text in successors:
            text, changed = successors[text], True
        if text in seen:
            changed = True
            continue
        seen.add(text)
        out.append(text)
    return out, changed


def _retarget_delegation(cfg, successors, record=False):
    """Rewrite folded ids to their approved successor. Never widens a scope (B2).

    Only the two lists the migration owns: root ``tools.agentToAgent.allow``
    and each entry's ``subagents.allowAgents``. ``*``, a missing key and an
    explicitly empty list are left exactly as the client set them; no wildcard
    is ever introduced and ``enabled`` is never flipped.
    """
    changes = []
    if not successors:
        return changes
    tools = cfg.get("tools") if isinstance(cfg.get("tools"), dict) else {}
    a2a = tools.get("agentToAgent") if isinstance(tools.get("agentToAgent"), dict) else None
    if isinstance(a2a, dict) and isinstance(a2a.get("allow"), list):
        new, changed = _retarget_list(a2a["allow"], successors)
        if changed:
            rec = {"agent": CEO_ID, "path": "tools.agentToAgent.allow"}
            if record:
                rec["before"] = list(a2a["allow"])
                rec["after"] = new
            a2a["allow"] = new
            changes.append(rec)
    for aid, entry in _live_rows(cfg):
        sub = entry.get("subagents") if isinstance(entry, dict) else None
        if not isinstance(sub, dict) or not isinstance(sub.get("allowAgents"), list):
            continue
        new, changed = _retarget_list(sub["allowAgents"], successors)
        if changed:
            rec = {"agent": str(aid), "path": "subagents.allowAgents"}
            if record:
                rec["before"] = list(sub["allowAgents"])
                rec["after"] = new
            sub["allowAgents"] = new
            changes.append(rec)
    return changes


def _restore_delegation_refs(cfg, row):
    """Undo one fold's retarget exactly (--rollback restores, never widens)."""
    for rec in (row or {}).get("delegation_retargeted") or []:
        if not isinstance(rec, dict):
            continue
        if rec.get("path") == "tools.agentToAgent.allow":
            tools = cfg.get("tools") if isinstance(cfg.get("tools"), dict) else {}
            a2a = tools.get("agentToAgent") if isinstance(tools.get("agentToAgent"), dict) else None
            if isinstance(a2a, dict) and a2a.get("allow") == rec.get("after"):
                a2a["allow"] = list(rec.get("before") or [])
            continue
        entry = _entry(cfg, str(rec.get("agent") or ""))
        sub = entry.get("subagents") if isinstance(entry, dict) else None
        if isinstance(sub, dict) and sub.get("allowAgents") == rec.get("after"):
            sub["allowAgents"] = list(rec.get("before") or [])
    return True


def _retargeted_equal(before, after, successors):
    """Deep-equal once retired ids in an allow list become their successor."""
    if isinstance(before, dict) and isinstance(after, dict):
        if set(before) != set(after):
            return False
        return all(_retargeted_equal(before[k], after[k], successors) for k in before)
    if isinstance(before, list) and isinstance(after, list):
        retargeted = [str(x) for x in before]
        retargeted, _ = _retarget_list(retargeted, successors)
        return retargeted == after
    return before == after


def _delegation_capture(cfg):
    """What the delegation migration must never lose, per CEO and head (B1/B4).

    ``"missing"``, an explicitly empty list and a listed value stay
    distinguishable; model, tool restrictions and account restrictions are
    recorded so a rerun can be proved to have kept them.
    """
    rows = {}
    for aid, entry in _live_rows(cfg):
        if not isinstance(entry, dict):
            continue
        real = str(aid)
        if real.lower() != CEO_ID.lower() and not real.startswith("dept-"):
            continue
        sub = entry.get("subagents") if isinstance(entry.get("subagents"), dict) else {}
        tools = entry.get("tools") if isinstance(entry.get("tools"), dict) else {}
        rows[real] = {
            "model": entry.get("model"),
            "subagent_keys": sorted(k for k in sub if k != "allowAgents"),
            "allowAgents": sub.get("allowAgents", "missing"),
            "tools_allow": tools.get("allow") if isinstance(tools.get("allow"), list) else "missing",
            "tools_deny": tools.get("deny") if isinstance(tools.get("deny"), list) else "missing",
            "account_restricted": bool(entry.get("channels") or entry.get("accounts")),
        }
    return rows


def _reachability_report(cfg, successors=None):
    """Target-specific conflicts: CEO to each head, each head to its workers.

    Report only — a blocked or dead target keeps its original setting, and the
    receipt is where the conflict stays visible (B2/B3/B4).
    """
    successors = successors or {}
    entries = dict(_live_rows(cfg))
    live = {str(k).lower() for k in entries}
    tools = cfg.get("tools") if isinstance(cfg.get("tools"), dict) else {}
    a2a = tools.get("agentToAgent") if isinstance(tools.get("agentToAgent"), dict) else None
    enabled = bool(a2a and a2a.get("enabled") is True)
    allow = a2a.get("allow") if isinstance(a2a, dict) else None
    allow_ids = [str(x) for x in allow] if isinstance(allow, list) else None
    heads_only = [str(k) for k in entries
                  if str(k).lower() != CEO_ID.lower()
                  and (str(k).startswith("dept-") or str(k) in KEPT_THREE)]
    conflicts = []
    for other in sorted(heads_only):
        if not enabled:
            conflicts.append({"from": CEO_ID, "to": other, "state": "disabled",
                              "reason": "tools.agentToAgent.enabled is not true"})
        elif allow_ids is not None and "*" not in allow_ids and other not in allow_ids:
            conflicts.append({"from": CEO_ID, "to": other, "state": "restricted",
                              "reason": "not in tools.agentToAgent.allow"})
    heads = {}
    for aid, entry in entries.items():
        real = str(aid)
        if not isinstance(entry, dict):
            continue
        sub = entry.get("subagents") if isinstance(entry.get("subagents"), dict) else {}
        mine = sub.get("allowAgents", "missing")
        heads[real] = mine
        if not isinstance(mine, list):
            continue
        for target in (str(x) for x in mine):
            if target == "*" or target.lower() in live:
                continue
            conflicts.append({"from": real, "to": target, "state": "dead-target",
                              "successor": successors.get(target),
                              "reason": "listed worker is not a live agent"})
    return {
        "ceo": {"agentToAgent": "missing" if a2a is None else (
                    "enabled" if enabled else "disabled"),
                "allow": "missing" if allow_ids is None else allow_ids},
        "heads": heads,
        "conflicts": conflicts,
    }


# ─── proofs ────────────────────────────────────────────────────────────────
def _run(args, timeout=120, env_extra=None):
    """(rc, text): stdout verbatim; stderr appended only as a tail on failure.

    M1 (roll-5 a client, ``gateway list unreadable after 300s wait`` rc=4):
    on Docker the CLI wrapper prints ``openclaw: Retrying with "...cached
    OpenClaw runtime..."`` to STDERR before the JSON body on STDOUT.
    Merging stderr into stdout made every ``json.loads`` fail, so a healthy
    gateway read as unreadable for the full 300s wait and the convert
    aborted having folded nobody. JSON callers get clean stdout; text
    callers keep stderr in the tail when the command failed (the error
    lives there), and a short stderr note when stdout came back empty.
    """
    try:
        env = dict(os.environ)
        env.update(env_extra or {})
        proc = subprocess.run(args, capture_output=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    out = (proc.stdout or b"").decode(errors="replace")
    err = (proc.stderr or b"").decode(errors="replace")
    # BOX-HOTFIX 20261211 H3: drop the CLI retry notice even when stderr is
    # merged as the failure tail (a failed JSON call kept it and poisoned
    # json.loads). 2-tuple contract unchanged (M1).
    err = "\n".join(line for line in err.splitlines()
                     if not line.startswith("openclaw: Retrying with"))
    if err and (proc.returncode != 0 or not out):
        return proc.returncode, (out + err) if out else err
    return proc.returncode, out


def _openclaw():
    return shutil.which("openclaw")


def _cron_env(box=None):
    """The openclaw CLI env for cron/store calls on THIS box (F5).

    On a Docker /data box the CLI resolves its state (config, cron store)
    from OPENCLAW_STATE_DIR / OPENCLAW_CONFIG_PATH / OPENCLAW_HOME, not from
    the converter's cwd — and the converter runs from the updater with none
    of them set, so ``openclaw cron list --json`` read the wrong (empty)
    store and every run ended ``retire-pending: scheduled jobs unread``
    (a client, CANARY-RERUN-PROBLEMS item 6). Point the CLI at the box root
    it is converting, derived from ``--root`` (``resolve_root``: an explicit
    --root, OPENCLAW_ROOT, /data/.openclaw, else ~/.openclaw). An env value
    the caller already set wins — an explicit state dir is never overridden.
    """
    root = None
    if box is not None:
        root = Path(box.root)
    else:
        root = resolve_root(None)
    env = {}
    if root is not None:
        env.setdefault("OPENCLAW_STATE_DIR", str(root))
        cfg = root / "openclaw.json"
        if cfg.is_file():
            env.setdefault("OPENCLAW_CONFIG_PATH", str(cfg))
        env.setdefault("OPENCLAW_HOME", str(root.parent))
    for key in list(env):
        if os.environ.get(key):
            del env[key]
    return env


def _state_db_candidates(root):
    """The gateway state DBs under a box root, canonical order (oc-env-descriptor)."""
    if root is None:
        return []
    root = Path(root)
    return [root / "state" / "openclaw.sqlite",
            root / "state.sqlite",
            root / "data" / "openclaw.sqlite",
            root / "data" / "state.sqlite",
            root / "openclaw.sqlite"]


def _cron_jobs_from_db(root):
    """(jobs, ok): the cron store read straight from the state DB (fallback).

    Used only when the CLI itself cannot read its store (e.g. a gateway
    restarting mid-run on a /data box). Reads ``cron_jobs.job_json`` from the
    first state DB under the box root that carries the table; a DB without
    the table is not a readable store, never an empty one.
    """
    import sqlite3
    for cand in _state_db_candidates(root):
        if not cand.is_file() or not cand.stat().st_size:
            continue
        try:
            con = sqlite3.connect("file:%s?mode=ro" % cand, uri=True)
            try:
                rows = con.execute(
                    "select job_json from cron_jobs order by sort_order").fetchall()
            finally:
                con.close()
        except sqlite3.Error:
            continue
        jobs = []
        skipped = 0
        for (blob,) in rows:
            try:
                job = json.loads(blob)
            except ValueError:
                skipped += 1
                continue
            if isinstance(job, dict):
                jobs.append(job)
            else:
                skipped += 1
        if rows and not jobs:
            return [], False  # every selected row failed: unreadable, never zero
        return jobs, True
    return [], False


def _cron_list_from_db(box=None):
    root = Path(box.root) if box is not None else resolve_root(None)
    return _cron_jobs_from_db(root)


# ─── Z06: one whole schedule inventory, cross-checked against the store ────
# shared-utils/cron-lib.sh:oc_cron_list_json_flags' candidate list, in the same
# order: the installed build's own "show every status, not just enabled"
# switch. Never invented -- a build that lists none is queried bare.
CRON_FULL_VISIBILITY_FLAGS = ("--all", "--include-disabled", "--show-disabled",
                              "--status")
_CRON_FLAG_CACHE = {}


def _cron_full_visibility_flag(exe, env):
    """The advertised full-visibility switch for ``cron list``, or '' (Z06 B1)."""
    key = (exe, env.get("OPENCLAW_STATE_DIR", ""))
    if key in _CRON_FLAG_CACHE:
        return _CRON_FLAG_CACHE[key]
    code, text = _run([exe, "cron", "list", "--help"], timeout=30, env_extra=env)
    found = ""
    if code == 0:
        tokens = (text or "").split()
        for cand in CRON_FULL_VISIBILITY_FLAGS:
            if any(t == cand or t.startswith(cand + "=") for t in tokens):
                # --status takes a mode; every other candidate is a switch.
                found = "--status all" if cand == "--status" else cand
                break
    _CRON_FLAG_CACHE[key] = found
    return found


_CRON_FINGERPRINT_FIELDS = ("owner", "enabled", "tz", "schedule", "payload",
                            "delivery")


def _cron_fingerprint(job):
    """The B2 identity of one job, normalised so CLI and store shapes compare.

    Only fields a source actually carries are set; an absent value is None and
    never counts as a disagreement (shape drift is not a discrepancy).
    """
    sched = job.get("schedule") if isinstance(job.get("schedule"), dict) else {}
    delivery = job.get("delivery") if isinstance(job.get("delivery"), dict) else {}
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    enabled = job.get("enabled")
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() not in ("", "0", "false", "no", "off")
    body = payload or {k: job[k] for k in ("kind", "message", "command")
                       if job.get(k) is not None}
    target = {k: delivery[k] for k in ("mode", "channel", "to", "accountId")
              if delivery.get(k) is not None} or {
        k: job[k] for k in ("channel", "to") if job.get(k) is not None}
    return {
        "owner": _job_agent(job) or None,
        "enabled": bool(enabled) if enabled is not None else None,
        "tz": str(job.get("tz") or job.get("timezone") or sched.get("tz") or "") or None,
        "schedule": str(job.get("cron") or sched.get("expr") or "") or None,
        "payload": json.dumps(body, sort_keys=True, default=str) if body else None,
        "delivery": json.dumps(target, sort_keys=True, default=str) if target else None,
    }


def _cron_discrepancies(cli_jobs, store_jobs):
    """Every unexplained disagreement between the CLI view and the store (B2)."""
    cli = {_job_key(j): j for j in cli_jobs}
    store = {_job_key(j): j for j in store_jobs}
    out = []
    for key in sorted(set(cli) | set(store)):
        if key not in cli:
            out.append("job %s only in the store (list incomplete)" % key)
            continue
        if key not in store:
            out.append("job %s only in the CLI list (store missing it)" % key)
            continue
        a, b = _cron_fingerprint(cli[key]), _cron_fingerprint(store[key])
        for field in _CRON_FINGERPRINT_FIELDS:
            if a[field] is None or b[field] is None or a[field] == b[field]:
                continue
            out.append("job %s %s differs" % (key, field))
    return out


def _cron_inventory(box=None):
    """(jobs, ok, why): the whole inventory both sources agree on (B1 + B2).

    The state store is the authority (D1): ``_cron_list`` fills any store job
    the CLI list lacks (disabled rows, later pages) into the list. The store
    is read again here and the two are compared by job id, original owner,
    enabled bit, timezone, schedule, payload and delivery target. One readable
    source is a read (F5), but a field disagreement neither source explains,
    or no readable source, refuses migration: callers turn ``ok`` False into
    ``scheduled jobs unread`` and move or delete nothing.
    """
    jobs, ok = _cron_list(box)
    if not ok:
        return [], False, "cron store unreadable"
    store_jobs, store_ok = _cron_list_from_db(box)
    if not store_ok:
        exe = _openclaw()
        flagged = bool(exe and _cron_full_visibility_flag(exe, _cron_env(box)))
        if not flagged:
            return [], False, "no full-visibility switch and no readable store"
        return jobs, True, ""
    diffs = _cron_discrepancies(jobs, store_jobs)
    if diffs:
        return jobs, False, "cron list disagrees with the store: %s" % "; ".join(diffs[:3])
    return jobs, True, ""


def _validate():
    """Item 9: the settings file is proven offline. A live box is never asked."""
    return True, "offline proof only (no openclaw config validate)"


def _config_issues(box, cfg):
    """Set of schema issues ``openclaw config validate`` finds in ``cfg`` (empty =
    valid), or None when it cannot be asked (no CLI, no verdict). The candidate
    is checked from a private copy; the live file is never touched."""
    exe = _openclaw()
    if not exe:
        return None
    tmp = Path(tempfile.mkdtemp(prefix=".cfgcheck-", dir=str(box.root)))
    try:
        cand = tmp / "openclaw.json"
        cand.write_text(json.dumps(cfg), encoding="utf-8")
        cand.chmod(0o600)
        _rc, out = _run([exe, "config", "validate", "--json"], timeout=60,
                        env_extra=dict(_cron_env(box), OPENCLAW_CONFIG_PATH=str(cand)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for start in (i for i, ch in enumerate(out) if ch == "{"):
        try:
            doc = json.JSONDecoder().raw_decode(out[start:])[0]
        except ValueError:
            continue
        if isinstance(doc, dict) and isinstance(doc.get("valid"), bool):
            if doc["valid"]:
                return set()
            return {"%s: %s" % (i.get("path"), i.get("message")) for i in doc.get("issues") or ()
                    if isinstance(i, dict)} or {"invalid"}
    return None


def _config_still_valid(box, before, after):
    """(ok, why). A repair never writes a config the gateway's own validator
    rejects: refused when ``after`` has an issue ``before`` did not already have."""
    bad = _config_issues(box, after)
    if bad is None:
        # No validator verdict (no CLI, unreadable output): never fail open. The one
        # rule the gateway is known to reject is a default marker in agents.entries.
        def _marks(c):
            ents = (c.get("agents") or {}).get("entries")
            return {k for k, e in (ents.items() if isinstance(ents, dict) else ())
                    if isinstance(e, dict) and isinstance(e.get("default"), bool)}
        new = sorted(_marks(after) - _marks(before))
        return (False, "default marker in agents.entries for %s (validator unavailable)" % ", ".join(new)) if new else (True, "")
    if not bad:
        return True, ""
    old = _config_issues(box, before) or set()
    new = sorted(bad - old)
    return (False, "; ".join(new)) if new else (True, "")


def _ceo_workspace(box, cfg=None):
    """The CEO workspace the codebase already resolves, or None.

    Order mirrors ``oc_resolve_workspace_announced`` in update-skills.sh and
    ``core_files.workspace_of`` / ``canonical_shared``: the ``main`` entry's
    ``workspace`` (entries shape first, then list), then
    ``agents.defaults.workspace``, then the canonical ``<root>/workspace``
    default. No home-specific path is ever hardcoded.
    """
    try:
        cfg = cfg if cfg is not None else box.cfg()
    except Exception:  # noqa: BLE001 - a bad config simply yields no workspace
        return None
    if not isinstance(cfg, dict):
        return None
    entry = _entry(cfg, CEO_ID)
    if isinstance(entry, dict):
        for key in ("workspace", "agentDir"):
            raw = entry.get(key)
            if raw:
                return Path(os.path.expanduser(str(raw)))
    agents = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    defaults = agents.get("defaults") if isinstance(agents.get("defaults"), dict) else {}
    raw = defaults.get("workspace") if isinstance(defaults, dict) else None
    if raw:
        return Path(os.path.expanduser(str(raw)))
    return box.root / "workspace"


def _shared_template(box):
    """An existing agent folder's AGENTS/TOOLS/USER, the byte source for copies.

    Falls back to the CEO workspace (CANARY-RERUN R1): on boxes where the
    three shared files live in the CEO workspace (e.g. ``~/clawd`` via the
    main entry, or ``<root>/workspace``) and no agent folder under
    ``agents/`` holds all three, the old agent-only scan returned None, so
    nothing was copied and the heads proof failed every run. The CEO
    workspace is resolved from this box's own config -- never a hardcoded
    home path -- and only when it holds all three files.
    """
    candidates = [box.agents / CEO_ID] + sorted(box.agents.glob("*"))
    for child in candidates:
        if child.is_dir() and all((child / name).is_file() for name in SHARED_FILES):
            return child
    ceo_ws = _ceo_workspace(box)
    if ceo_ws is not None and ceo_ws.is_dir() and \
            all((ceo_ws / name).is_file() for name in SHARED_FILES):
        return ceo_ws
    return None


def _shared_reference(box):
    """The folder the heads proof compares against: the CEO workspace.

    CANARY-RERUN R1 made ``_shared_template`` fall back to the CEO workspace
    for the create-only copies, but the proof kept comparing against the
    first agent folder holding all three files -- on the canary Mac that is
    ``main/AGENTS.md`` (58,165 bytes) while the live core every head
    actually reads is the CEO workspace (``~/clawd``, 130,188 bytes). A kept
    head whose agentDir stub differs from that older template could never
    pass. The reference is the CEO workspace when it holds a shared file;
    per-file fallback keeps boxes with no CEO workspace on the old template.
    """
    ceo_ws = _ceo_workspace(box)
    template = _shared_template(box)
    return ceo_ws, template


def _custom_head_ids(rows):
    """Registered ids of roster custom heads (origin client), lower-cased.

    TOP1 (rerun5): a custom department's own files are never written by the
    converter or link-shared -- Trevor's rule. The roster is the evidence:
    ``custom_heads`` come from core_roster._custom_departments (build-state
    custom rows whose slug is outside every shipped name). Shipped heads
    (``heads``) are untouched by this guard.
    """
    out = set()
    for head in (rows or {}).get("custom_heads") or ():
        if isinstance(head, dict) and head.get("id"):
            out.add(str(head["id"]).lower())
    return out


def _ensure_custom_workspace_tree(box, state, plan=None):
    """B2: a custom department is always present in the workspace tree.

    Final2 (a client VPS): ``dept-fish-audio`` exists and its folder holds
    199 files under the master-files tree, but
    ``<root>/workspace/departments/fish-audio`` is absent -- the converter
    registers custom heads at their master folder and TOP1 then forbids
    every workspace write, so nothing ever links the folder into the
    workspace tree the proof (D2) and the client actually walk. The other
    custom departments were already present there because their agents
    were registered at workspace-tree folders from the start.

    Create-only, TOP1-safe: for each roster custom head whose real folder
    resolves under ``departments_root`` but NOT under the workspace tree
    (``<root>/workspace/departments``), copy the folder byte-for-byte into
    the workspace tree. An existing workspace folder (real dir or link)
    is never touched -- no file is created, overwritten or deleted inside
    it. Symlinks inside the source are recreated as symlinks; regular
    files are copied. Returns the agent ids linked.
    """
    rows = plan if plan is not None else plan_roster(state, box.cfg())
    if rows is None:
        return []
    ws_root = Path(box.root) / "workspace" / "departments"
    # F1 (RC1): every tree is a source. The first tree stays the legacy
    # source; later trees only add candidates.
    _trees = departments_trees(box, state)
    src_root = _trees[0]
    try:
        same_tree = ws_root.resolve() == src_root.resolve()
    except OSError:
        same_tree = False
    if same_tree or not src_root.is_dir():
        return []
    _src_roots = [Path(_t) for _t in _trees]
    _src_resolved = set()
    for _sr in _src_roots:
        try:
            _src_resolved.add(str(_sr.resolve()))
        except OSError:
            continue
    # C1R (final3): roster custom_heads alone missed a client. Her build
    # state carries no customDepartments row and no fish-audio department
    # row (m5 interview rows: 34 shipped-match slugs only), so
    # core_roster._custom_departments never yields dept-fish-audio even
    # though the live agent is registered at the master folder. The live
    # config is the evidence for an already-registered custom head: a
    # dept-<slug> entry outside every shipped id whose workspace resolves
    # under src_root but outside ws_root. Roster rows still win first;
    # live-only rows append below. Shipped heads are never candidates:
    # their workspace presence is the converter's own layout work, and
    # copying one here would duplicate a head folder TOP1 does not own.
    heads = [h for h in (rows.get("custom_heads") or ()) if isinstance(h, dict)]
    seen_ids = {str(h.get("id") or "").lower() for h in heads}
    shipped_ids = set()
    if roster is not None:
        try:
            shipped_ids = {str(x).lower()
                           for x in roster.shipped_agent_ids(_table())}
        except Exception:  # noqa: BLE001 - planner degraded: roster rows only
            shipped_ids = set()
    try:
        live_cfg = box.cfg()
    except Exception:  # noqa: BLE001 - unreadable config: roster rows only
        live_cfg = {}
    for live_id in _live_ids(live_cfg):
        if not live_id.startswith("dept-"):
            continue
        slug = live_id[5:]
        if not slug or _placeholder_slug(slug) or live_id.lower() in seen_ids \
                or live_id.lower() in shipped_ids:
            continue
        entry = _entry(live_cfg, live_id)
        if not isinstance(entry, dict):
            continue
        ws_text = str(entry.get("workspace") or "")
        if not ws_text:
            continue
        try:
            ws_path = Path(ws_text).expanduser().resolve()
            ws_resolved = ws_root.resolve()
        except OSError:
            continue
        if ws_path == ws_resolved or ws_resolved in ws_path.parents:
            continue  # already inside the workspace tree
        if str(ws_path.parent) not in _src_resolved:
            continue  # not a department folder directly under the master tree
        heads.append({"id": live_id, "department": slug})
        seen_ids.add(live_id.lower())
    linked = []
    for head in heads:
        slug = str(head.get("department") or "")
        if not slug or _placeholder_slug(slug):
            continue
        src = head_folder(_src_roots, slug)
        if src is None:
            continue
        try:
            if src.resolve() == ws_root.resolve() or ws_root.resolve() in src.resolve().parents:
                continue  # already inside the workspace tree
        except OSError:
            continue
        dst = ws_root / src.name
        if dst.exists() or dst.is_symlink():
            continue  # TOP1: existing custom folder content is never overwritten
        try:
            ws_root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(str(src), str(dst), symlinks=True)
        except OSError:
            continue
        linked.append(str(head.get("id") or "dept-%s" % slug))
    return linked


def _repair_phantom_heads(box, state, receipt):
    """Retire or repair already-registered phantom heads (C1F, round 6).

    G8 stopped NEW phantoms; a box that already registered them keeps
    workspace ``"None"`` entries forever: ``dept-no-custom-teams`` (the
    interview placeholder, never a department) and ``dept-daily-briefings``
    (a real custom department whose folder is ``daily-briefing-dept``).
    The heads proof then fails or skips forever and the converter ends
    retire-pending, so the box never consolidates (canary6 lines 42/535/635).

    TOP1 seam (REPAIR4): the TOP1 guard wins over C1F derived-row writes.
    A custom folder's own files are the client's and are never written,
    created, or healed over by the converter. So for a real custom
    phantom this repair only: (a) points the invalid workspace at the
    real folder, (b) fills converter-owned agentDir shared copies
    create-only via _ensure_head_folder, and (c) records the repair so
    _require_head_files treats the custom head as skipped-cleanly.
    Placeholder phantoms are retired outright, as in C1F.

    - Placeholder phantom (workspace invalid, slug is a placeholder):
      removed from the roster, recorded ``placeholder_phantom`` done.
    - Real custom phantom (workspace invalid, real folder resolves):
      workspace repaired to the real folder; no file in that folder is
      written. Recorded in receipt ``added`` once.
    Returns the ids repaired/retired. Never touches a valid entry.
    """
    cfg = box.cfg()
    rows = plan_roster(state, cfg)
    if rows is None:
        return []
    # F1 (RC1): a phantom's real folder may live in any tree on the box.
    _trees = departments_trees(box, state)
    done = []
    for _live_id in list(_live_ids(box.cfg())):
        if not _live_id.startswith("dept-") or not _placeholder_slug(_live_id[5:]):
            continue
        _ph_entry = _entry(box.cfg(), _live_id)
        if not isinstance(_ph_entry, dict) or _valid_workspace(_ph_entry.get("workspace")):
            continue
        _config_write(box, lambda c, a=_live_id: _del_entry(c, a))
        _row = {"id": _live_id, "done": True, "head": "",
                "placeholder_phantom": True, "entry": _ph_entry}
        _existing = [r for r in receipt.setdefault("retired", [])
                     if isinstance(r, dict) and r.get("id") == _live_id]
        if _existing:
            _existing[0].update(_row)
        else:
            receipt["retired"].append(_row)
        _agent_dir = Path(str(_ph_entry.get("agentDir") or box.agents / _live_id))
        if _agent_dir.is_dir():
            try:
                _agent_dir.rmdir()
            except OSError:
                pass
        done.append(_live_id)
    for head in rows.get("heads", []) + rows.get("custom_heads", []):
        agent_id = str(head.get("id") or "")
        entry = _entry(box.cfg(), agent_id)
        if not isinstance(entry, dict) or _valid_workspace(entry.get("workspace")):
            continue
        slug = str(head.get("department") or "")
        if not slug and agent_id.startswith("dept-"):
            slug = agent_id[5:]
        if _placeholder_slug(slug) or _placeholder_slug(str(head.get("label") or "")) \
                or _placeholder_slug(agent_id[5:] if agent_id.startswith("dept-") else ""):
            _config_write(box, lambda c, a=agent_id: _del_entry(c, a))
            row = {"id": agent_id, "done": True, "head": "",
                   "placeholder_phantom": True, "entry": entry}
            existing = [r for r in receipt.setdefault("retired", [])
                        if isinstance(r, dict) and r.get("id") == agent_id]
            if existing:
                existing[0].update(row)
            else:
                receipt["retired"].append(row)
            agent_dir = Path(str(entry.get("agentDir") or box.agents / agent_id))
            if agent_dir.is_dir():
                try:
                    agent_dir.rmdir()
                except OSError:
                    pass
            done.append(agent_id)
            continue
        folder = head_folder(_trees, slug)
        if folder is None:
            continue
        fix_ws = str(folder)

        def _repair_ws(c, _hid=agent_id, _ws=fix_ws):
            ent = _entry(c, _hid)
            if isinstance(ent, dict):
                ent["workspace"] = _ws
                return True
            return False

        _config_write(box, _repair_ws)
        repaired = _entry(box.cfg(), agent_id) or {}
        added_rows = receipt.setdefault("added", [])
        if agent_id not in {r.get("id") for r in added_rows if isinstance(r, dict)}:
            added_rows.append({"id": agent_id, "entry": repaired,
                               "repaired_workspace": fix_ws})
        # TOP1: _ensure_head_folder writes only the converter-owned
        # agentDir copies (create-only). The custom workspace folder
        # itself gets no write of any kind here.
        shared_src = _shared_template(box)
        if shared_src is not None:
            _ensure_head_folder(
                box, {"id": agent_id,
                      "agentDir": str(repaired.get("agentDir") or box.agents / agent_id)},
                shared_src)
        flush_receipt(box, receipt)
        print("%s phantom head repaired: %s workspace -> %s" % (P, agent_id, fix_ws))
        done.append(agent_id)
    if done:
        flush_receipt(box, receipt)
    return done


def _proof_heads(box, state, plan=None):
    """Every registered head reads the shared core (F2: resolved layout).

    The box really uses the shared-core layout: each entry's ``workspace``
    is a department folder (often behind a symlink) holding the shared
    AGENTS/TOOLS/USER, and the CEO workspace is the canonical core. A kept
    head therefore proves when the file it actually reads in its workspace
    resolves to the same content as the CEO core -- even when its
    ``agentDir`` copy is a stale stub the create-only converter never
    overwrites (rerun2 item 3: dept-general-task). A head pointing at
    different content still fails. When the workspace holds no copy, the
    agentDir copy is the fallback and must match, as before.
    """
    cfg = box.cfg()
    rows = plan if plan is not None else plan_roster(state, cfg)
    if rows is None:
        return False, "planner missing"
    heads = rows.get("heads", []) + rows.get("custom_heads", [])
    if not heads:
        return False, "no heads planned (roster empty)"
    ceo_ws, template = _shared_reference(box)
    canonical = template or (box.agents / CEO_ID)
    # F1 (RC1): a head's folder may live in any tree; a folder in a second
    # tree is a real folder, never "nothing to prove".
    _trees = departments_trees(box, state)
    depts_root = _trees[0]
    custom_ids = _custom_head_ids(rows)
    for head in heads:
        agent_id = str(head.get("id") or "")
        # TOP1: a custom head's own files are the client's, never compared
        # against the CEO core -- divergent custom content is correct, not
        # a proof failure, and must never be healed over (rerun5 overwrite).
        if agent_id.lower() in custom_ids:
            print("%s heads proof skip custom head (own files never touched): %s" % (P, agent_id))
            continue
        # G8: a placeholder head (no-custom-teams) or an entry with no valid
        # workspace is skipped with a note, never a proof failure. Divergent
        # content on a REAL head still fails below (F2/G2 kept).
        if _placeholder_slug(str(head.get("department") or "")) \
                or _placeholder_slug(str(head.get("label") or "")) \
                or (agent_id.startswith("dept-")
                    and _placeholder_slug(agent_id[5:])):
            print("%s heads proof skip placeholder head: %s" % (P, agent_id))
            continue
        has_folder = head_folder(_trees, str(head.get("department") or "")) is not None
        entry = _entry(cfg, agent_id)
        if not has_folder and not isinstance(entry, dict):
            continue  # no folder and no entry: nothing to convert, nothing to prove
        if not isinstance(entry, dict):
            # A folder with no registration is the add phase's job, not a
            # disagreement; it is complete only once the entry exists.
            return False, "head missing on roster: %s" % agent_id
        # G8 phantom guard: workspace "None"/missing means this entry never
        # had a folder (G1 sentinel registered it). Skip the proof for the
        # phantom; a real head failing here keeps the strict failure.
        if not _valid_workspace(entry.get("workspace")):
            print("%s heads proof skip no-workspace head: %s" % (P, agent_id))
            continue
        workspace = Path(str(entry.get("workspace") or ""))
        agent_dir = Path(str(entry.get("agentDir") or box.agents / agent_id))
        if not workspace.is_dir() or not agent_dir.is_dir():
            return False, "head folder missing: %s" % agent_id
        for name in SHARED_FILES:
            ref = _shared_ref_bytes(box, state, ceo_ws, canonical, name)
            if ref is None:
                continue  # no reference copy anywhere: nothing to compare
            effective = workspace / name
            if effective.is_file() and effective.read_bytes():
                mine = effective.read_bytes()
            else:
                mine_path = agent_dir / name
                if not mine_path.is_file() or not mine_path.read_bytes():
                    return False, "shared copy missing for %s: %s" % (agent_id, name)
                mine = mine_path.read_bytes()
            if mine != ref:
                return False, "shared copy differs from the CEO's: %s/%s" % (agent_id, name)
    return True, "heads complete"


import re as _re

# The updater's own transient UPDATE PENDING notice (update-skills.sh
# link-shared strip template, ONB-UNIFYORDER): a copy carrying yesterday's
# notice dates is the same shipped revision with a mid-file date change.
_UPDATE_PENDING_RE = _re.compile(
    r"(?m)^## UPDATE PENDING -- Skill Update to [^\n]*\n"
    r"(?:(?!^## UPDATE PENDING)[\s\S])*?"
    r"^### When the GATE passes\n"
    r"- This section is removed AUTOMATICALLY by the next update-skills\.sh run\. Leave it alone\.\n"
    r"- Optional: add one line to MEMORY\.md under \"## System Updates\":\n"
    r"  \"[^\n]* update applied on [^\n]*\. Verification gate PASSED\. Skills activated: [^\n]*\"(?:\n|\Z)")


def _strip_update_pending(raw):
    try:
        text = raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        return raw
    stripped = _UPDATE_PENDING_RE.sub("", text)
    return stripped.encode("utf-8") if stripped != text else raw


def _is_lagging_copy(mine, ref):
    """True when ``mine`` is an older revision of the shared core copy.

    A lagging copy is the canonical core truncated at an older point: a
    strict prefix of the CEO bytes, or the core minus trailing whitespace.
    A copy byte-equal to the CEO core once each side's transient UPDATE
    PENDING notice is stripped is the same shipped revision with a
    mid-file notice-date difference (canary6 dept-creative-media: the
    head copy differed from the CEO core only in the notice dates, so
    the prefix-only G2 heal missed it forever). Anything else is
    divergent custom content and is never healed over.
    """
    if not mine or mine == ref:
        return False
    if ref.startswith(mine):
        return True
    stripped = mine.rstrip()
    if bool(stripped) and ref.rstrip().startswith(stripped):
        return True
    return _strip_update_pending(mine) == _strip_update_pending(ref)


def _is_shared_canon(box, state, name, mine):
    """BOX-HOTFIX 20261211c H3: True when `mine` is byte-identical in 3+
    sibling department folders under the departments tree (the shipped
    shared-core older revision, not custom content). Custom folders are
    excluded by the caller; TOP1 guard composes (custom never healed in
    workspace, agentDir-only there). F1 (RC1): every tree is scanned."""
    if not mine:
        return False
    hits = 0
    for root in departments_trees(box, state):
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or not child.is_dir():
                continue
            cand = child / name
            if cand.is_symlink() or not cand.is_file():
                continue
            try:
                if cand.read_bytes() == mine:
                    hits += 1
                    if hits >= 3:
                        return True
            except OSError:
                continue
    return False


def _shared_ref_bytes(box, state, ceo_ws, canonical, name):
    """Reference bytes for one shared file (L3).

    Order: the CEO workspace, then the template folder. The template is an
    agentDir copy that can be an OLD stub while the updater has refreshed
    every department workspace from the box's canonical: when the CEO
    workspace holds no copy of ``name`` and the template copy lags behind a
    shipped shared canon (same bytes in 3+ sibling department folders) that
    is newer, the shared canon is the reference (e.g. a client box's
    dept-general-task/TOOLS.md). Anything else keeps the template.
    """
    ref = None
    source = None
    for cand in (ceo_ws, canonical):
        if cand is not None and (cand / name).is_file():
            ref = (cand / name).read_bytes()
            source = cand
            break
    if ref is None or source is ceo_ws:
        return ref
    try:
        for root in departments_trees(box, state):
            if not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                if child.is_symlink() or not child.is_dir():
                    continue
                cand = child / name
                if cand.is_symlink() or not cand.is_file():
                    continue
                data = cand.read_bytes()
                if data == ref:
                    continue
                newer = _is_lagging_copy(ref, data) or _newer_mtime(cand, source / name)
                if newer and _is_shared_canon(box, state, name, data):
                    return data
    except OSError:
        pass
    return ref

def _newer_mtime(a, b):
    """True when file a's mtime is later than b's (False on any error)."""
    try:
        return Path(a).stat().st_mtime > Path(b).stat().st_mtime
    except OSError:
        return False

def _heal_stale_shared_copies(box, state, plan=None):
    """Refresh lagging head shared copies from the CEO core (G2 self-heal).

    F2 (#4377) accepted a head whose ``workspace`` copy resolves to the CEO
    core while its ``agentDir`` stub lags. Roll 4 (Mac blackceomacmini)
    showed the remaining shape still blocking CONSOLIDATED forever:
    ``dept-creative-media/AGENTS.md`` -- the head's department-folder
    ``workspace`` copy itself is a lagging older revision of the core, so
    F2's workspace shortcut never fires and the proof reads the lagging
    workspace bytes. The create-only ``_ensure_head_folder`` only fills
    missing/empty ``agentDir`` copies, so nothing ever refreshed it.

    A lagging copy (see ``_is_lagging_copy``) in either the workspace or
    the agentDir is rewritten from the CEO/workspace core, the heal is
    recorded under ``heads_healed`` in the receipt (agent id, file, sha256
    of the refreshed bytes), and the refreshed path joins ``files_moved``
    accounting. Divergent custom content is never touched -- including a
    symlink to divergent content, which stays a proof failure (F2's
    adversarial property). Returns the list of healed rows.

    TOP1 (rerun5): a custom head's WORKSPACE copy is the client's own file
    and is never healed -- not even when it merely lags the CEO core,
    because a custom file that happens to be a prefix shape is still
    custom content. Only the converter-owned ``agentDir`` copy of a custom
    head is healed. Shipped heads keep both targets exactly as before.
    """
    cfg = box.cfg()
    rows = plan if plan is not None else plan_roster(state, cfg)
    if rows is None:
        return []
    heads = rows.get("heads", []) + rows.get("custom_heads", [])
    custom_ids = _custom_head_ids(rows)
    ceo_ws, template = _shared_reference(box)
    canonical = template or (box.agents / CEO_ID)
    _trees = departments_trees(box, state)
    depts_root = _trees[0]
    receipt = {}
    healed = []
    healed_by_id = {}
    try:
        receipt = box.rc()
    except Exception:  # noqa: BLE001 - heal still applies without a receipt
        receipt = {}
    moved_paths = []
    for head in heads:
        agent_id = str(head.get("id") or "")
        if _placeholder_slug(str(head.get("department") or "")) \
                or _placeholder_slug(str(head.get("label") or "")):
            continue
        entry = _entry(cfg, agent_id)
        if not isinstance(entry, dict):
            continue
        if not _valid_workspace(entry.get("workspace")):
            continue
        workspace = Path(str(entry.get("workspace") or ""))
        agent_dir = Path(str(entry.get("agentDir") or box.agents / agent_id))
        if not workspace.is_dir() or not agent_dir.is_dir():
            continue
        for name in SHARED_FILES:
            ref = _shared_ref_bytes(box, state, ceo_ws, canonical, name)
            if ref is None:
                continue
            targets = (agent_dir / name,) if agent_id.lower() in custom_ids else (workspace / name, agent_dir / name)
            for target in targets:
                if target.is_symlink():
                    continue
                if not target.is_file():
                    # L3: a head with NO copy at all (freshly added head whose
                    # workspace was never seeded) gets the reference bytes;
                    # the proof would otherwise fall back to the agentDir
                    # stub and fail (a box with 4 new heads). Fail closed
                    # when no shared source holds all three (R1 contract).
                    # Custom workspaces are not in `targets` at all (TOP1).
                    if template is None:
                        continue
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(ref)
                    except OSError:
                        continue
                    digest = hashlib.sha256(ref).hexdigest()
                    row = healed_by_id.get(agent_id)
                    if row is None:
                        row = {"id": agent_id, "files": {}}
                        healed_by_id[agent_id] = row
                        healed.append(row)
                    row["files"][name] = digest
                    moved_paths.append(str(target))
                    continue
                try:
                    mine = target.read_bytes()
                except OSError:
                    continue
                if mine == ref:
                    continue
                if not _is_lagging_copy(mine, ref) and not _is_shared_canon(box, state, name, mine):
                    continue
                # B3: equal-content guard -- a copy already holding the
                # canonical bytes (race with link-shared) is never
                # rewritten or counted as healed this run.
                try:
                    if target.read_bytes() == ref:
                        continue
                    target.write_bytes(ref)
                except OSError:
                    continue
                digest = hashlib.sha256(ref).hexdigest()
                row = healed_by_id.get(agent_id)
                if row is None:
                    row = {"id": agent_id, "files": {}}
                    healed_by_id[agent_id] = row
                    healed.append(row)
                row["files"][name] = digest
                moved_paths.append(str(target))
    if healed:
        existing = receipt.get("heads_healed")
        merged = {}
        if isinstance(existing, list):
            for row in existing:
                if isinstance(row, dict) and row.get("id"):
                    merged[str(row["id"])] = row
        for row in healed:
            prior = merged.get(str(row["id"]))
            if isinstance(prior, dict):
                files = prior.get("files") if isinstance(prior.get("files"), dict) else {}
                files.update(row["files"])
                prior["files"] = files
            else:
                merged[str(row["id"])] = row
        receipt["heads_healed"] = list(merged.values())
        if moved_paths:
            # B3: count only real changes -- de-dupe against paths this
            # receipt already recorded, so a heal that re-fires on an
            # unchanged copy cannot grow files_moved run over run.
            seen_moved = {str(p) for p in (receipt.get("files_moved") or [])}
            fresh = [p for p in moved_paths if str(p) not in seen_moved]
            if fresh:
                receipt.setdefault("files_moved", []).extend(
                    _record_moved(receipt, fresh, _trees, box.agents))
        try:
            flush_receipt(box, receipt)
        except Exception:  # noqa: BLE001 - recorded best-effort; proof decides
            pass
        for row in healed:
            print("%s heads heal: refreshed %s shared copy from CEO core: %s"
                  % (P, row["id"], ", ".join(sorted(row["files"]))))
    return healed


def _gateway_health_ok():
    """True when one ``gateway call health`` answers rc=0 (single probe)."""
    exe = _openclaw()
    if not exe:
        return False
    code, _out = _run([exe, "gateway", "call", "health"], timeout=30)
    return code == 0


def _gateway_list_ok():
    """True when one ``agents list`` read parses (single probe)."""
    return _gateway_agents() is not None


def _wait_gateway_ready(what="gateway"):
    """Poll until the gateway answers, bounded by GATEWAY_WAIT_SECONDS.

    C11 (rerun3 item 5, rerun4 item 3): the roll's own Docker restart (and
    any config-write reload mid-run) leaves the gateway unreadable for
    minutes while the converter lists agents. Ready means the health
    probe succeeds OR the list read succeeds (either proves the gateway
    is answering); both are polled each round so a slow list cannot hide
    a healthy gateway and a failed health call cannot hide a readable
    list. Callers wait BEFORE the first list and BEFORE every relist
    after a restart point (config writes, failed deletes); a gateway
    still unreadable after the budget fails honestly named by the
    caller, never folds blind. Budget/interval reuse the G5 constants
    (env ``OC_CONVERT_GATEWAY_WAIT_SECONDS`` / ``_INTERVAL``).
    """
    if not _openclaw():
        return False, "openclaw-unavailable"
    deadline = time.monotonic() + GATEWAY_WAIT_SECONDS
    while True:
        if _gateway_health_ok() or _gateway_list_ok():
            return True, ""
        if time.monotonic() >= deadline:
            return False, "gateway not ready after %ds wait" % int(GATEWAY_WAIT_SECONDS)
        time.sleep(min(GATEWAY_WAIT_INTERVAL,
                       max(deadline - time.monotonic(), 0.0)))


def _proof_gateway_health(box, state):
    exe = _openclaw()
    if not exe:
        return False, "openclaw-unavailable"
    code, out = _run([exe, "gateway", "call", "health"])
    return code == 0, (out or "gateway health")[-300:]


def _cc_dir(state):
    """Item 8: the ``dir=`` line of ``<root>/skills/.command-center-state`` first."""
    out = []
    for key in ("commandCenterRoot", "commandCenterPath"):
        value = state.get(key)
        if isinstance(value, str) and value:
            out.append(Path(value))
    return out


def _proof_cc_marker(box, state):
    """Z22 B2: the marker counts only on the checkout the ACTIVE SERVICE uses.

    The state file's ``dir=`` is the box's authoritative statement of which
    checkout runs (update-skills.sh writes it). A marker found in some other
    tree proves nothing: a first candidate hit, an old timestamp or a failed
    Git read is not a deployment. Deployed = the state-named checkout holds
    the marker AND that checkout is not behind the state file's ``head=``.

    Two outcomes, never a silent one:
      deployed        (True)   the active checkout carries the marker
      intentionally-absent (True) no state file and no checkout: the box
                      legitimately has no dashboard, so the fold is not blocked
      anything else   (False)  expected-but-missing, stale, or marker-less
    """
    marker = "DEPARTMENT_HEAD_FALLBACK"
    pointer = Path(box.root) / CC_STATE
    stated = ""
    head = ""
    try:
        for line in pointer.read_text(encoding="utf-8").splitlines():
            if line.startswith("dir=") and line[4:].strip() and not stated:
                stated = line[4:].strip()
            elif line.startswith("head=") and line[5:].strip() and not head:
                head = line[5:].strip()
    except OSError:
        stated = ""
    if not stated:
        if _CC_PATHS is not None:
            try:
                dep = _CC_PATHS.deployment(Path(box.root))
                if dep.get("status") == "not-installed":
                    return True, "intentionally absent: no Command Center on this box"
                return False, "no %s dir= line; deployment unproven (%s)" % (
                    CC_STATE, dep.get("reason") or dep.get("status"))
            except Exception:  # noqa: BLE001 - resolver absent/broken degrades
                pass
        return False, "no %s dir= line; a candidate tree cannot prove deployment" % CC_STATE
    checkout = Path(stated)
    if not checkout.is_dir():
        return False, "state names %s but that checkout does not exist" % checkout
    ok_head, why = _cc_head_ok(checkout, head)
    if not ok_head:
        return False, "state-named checkout is not what the service runs: %s" % why
    source = checkout / "src" / "lib" / "routing" / "executor-runtime.ts"
    try:
        present = marker in source.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False, "state-named checkout %s has no executor-runtime.ts" % checkout
    if present:
        return True, "command center marker present at %s%s" % (
            checkout, (" " + why) if why else "")
    return False, "command center lacks CORE-01 marker %s at %s" % (marker, checkout)


def _cc_head_ok(checkout, head):
    """The state file's head= is an ancestor-or-equal of the checkout's HEAD."""
    if not head:
        return True, ""
    git = shutil.which("git")
    if not git:
        return True, ""
    code, out = _run([git, "-C", str(checkout), "rev-parse", "HEAD"], timeout=30)
    if code != 0:
        return True, ""
    current = (out or "").strip()
    if not current or current == head or current.startswith(head[:12]):
        return True, ""
    code, _out = _run([git, "-C", str(checkout), "merge-base", "--is-ancestor",
                       head, current], timeout=30)
    if code == 0:
        return True, ""
    return False, "state head %s is not an ancestor of checkout %s" % (head[:12], current[:12])


def _proof_agents_delete(box, state):
    """Item 9: prove deletion support without touching any live agent.

    ``openclaw gateway call --help`` lists no method names on a real build
    (measured: OpenClaw 2026.12.5), so a help grep alone can never pass and
    every box would fold nobody. Three signals, in order:

    1. Probe ``agents.delete`` with EMPTY params: the real gateway answers
       ``invalid agents.delete params: must have required property 'agentId'``
       (the method exists, nothing is removed because the params are invalid).
    2. ``openclaw agents delete --help`` exits 0: the installed build ships
       the delete subcommand. Presence only: the converter never calls it,
       because its source sends ``deleteFiles: true``.
    3. ``openclaw gateway call --help`` names ``agents.delete``.

    ``unknown method`` means the build lacks it. Any other answer and every
    fold waits (``retire-pending reason=unsupported``). No probe id is ever
    sent to a live gateway.
    """
    exe = _openclaw()
    if not exe:
        return False, "unsupported: openclaw-unavailable"
    # C11: probe is a gateway round-trip; wait for readiness first so a
    # mid-restart gateway cannot masquerade as an unsupported build.
    # Not-ready keeps its own honest reason (no ``unsupported:`` prefix):
    # callers must not fold heads on an unreadable gateway.
    ready, why = _wait_gateway_ready()
    if not ready:
        return False, why
    code, out = _run([exe, "gateway", "call", "agents.delete", "--params", "{}"],
                     timeout=30)
    low = (out or "").lower()
    if "invalid agents.delete params" in low or "required property 'agentid'" in low:
        return True, "agents.delete offered by the installed build"
    if "unknown method" in low or "not found: method" in low:
        return False, "unsupported: installed build lists no agents.delete method"
    code, _out = _run([exe, "agents", "delete", "--help"], timeout=30)
    if code == 0:
        return True, "agents delete offered by the installed build"
    code, out = _run([exe, "gateway", "call", "--help"], timeout=30)
    text = (out or "").lower()
    if "agents.delete" in text:
        return True, "agents.delete offered by the installed build"
    return False, "unsupported: %s" % ((out or "").strip()[-200:] or "no answer")


SESSION_WINDOW_SECONDS = 15 * 60


def _epoch(value):
    import datetime
    try:
        if isinstance(value, (int, float)):
            return float(value) / (1000.0 if value > 1e11 else 1.0)
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return None


def _session_last_activity():
    """{agent id: epoch of its newest session}, or ``None`` when unreadable."""
    exe = _openclaw()
    if not exe:
        return None
    # C11: sessions list is a gateway read. Wait for readiness BEFORE
    # the first read and poll the read itself until it parses (bounded
    # by the same G5 budget): a restart window landing mid-fold must
    # never settle as unreadable/empty and fold a busy agent blind.
    # ``_wait_gateway_ready`` alone is not enough here — health/list
    # can answer while sessions still fails — so readiness for THIS
    # read means this read parses.
    deadline = time.monotonic() + GATEWAY_WAIT_SECONDS
    # OpenClaw 2026.12.x with several agents refuses a bare list (rc=1,
    # "Pass --agent or --all-agents"). Ask for every agent; if the installed
    # build predates the flag, drop it and read the bare list as before.
    list_args = [exe, "sessions", "list", "--json", "--all-agents"]
    while True:
        code, out = _run(list_args)
        if code != 0 and "--all-agents" in list_args and _re.search(
                r"unknown (option|argument|flag)|unrecognized", out or "", _re.I):
            list_args = [exe, "sessions", "list", "--json"]
            continue
        if code == 0:
            try:
                doc = json.loads(out)
            except ValueError:
                doc = None
            rows = doc if isinstance(doc, list) else (
                doc.get("sessions") if isinstance(doc, dict) else None)
            if isinstance(rows, list):
                break
        if time.monotonic() >= deadline:
            return None
        time.sleep(min(GATEWAY_WAIT_INTERVAL,
                       max(deadline - time.monotonic(), 0.0)))
    try:
        doc = json.loads(out)
    except ValueError:
        return None
    rows = doc if isinstance(doc, list) else (
        doc.get("sessions") if isinstance(doc, dict) else None)
    if not isinstance(rows, list):
        return None
    newest, oldest = {}, float("inf")
    for row in rows:
        if not isinstance(row, dict):
            continue
        agent = str(row.get("agentId") or row.get("agent") or "")
        if not agent:
            key = str(row.get("key") or row.get("sessionKey") or "")
            agent = key.split(":")[0] if key else ""
        if not agent:
            continue
        stamp = None
        for field in ("updatedAt", "lastActivityAt", "lastMessageAt", "createdAt"):
            stamp = _epoch(row.get(field))
            if stamp is not None:
                break
        if stamp is None:
            continue
        newest[agent] = max(newest.get(agent, 0), stamp)
        oldest = min(oldest, stamp)
    # The list is capped (default --limit 100, newest first). When it was cut
    # off inside the activity window, an agent missing from it may still be
    # busy: report unreadable (every agent deferred) instead of idle.
    if isinstance(doc, dict) and doc.get("hasMore") and (
            oldest >= time.time() - SESSION_WINDOW_SECONDS):
        return None
    return newest


def _active_recently(agent_ids):
    """(active_set, unreadable). ``None`` sessions = unreadable, never empty.

    C11-FIX1: unbounded/never-readable sessions must NOT map to nobody
    active. Callers treat unreadable as retire-pending for that agent.
    """
    newest = _session_last_activity()
    if newest is None:
        return set(agent_ids), True
    cutoff = time.time() - SESSION_WINDOW_SECONDS
    return {a for a in agent_ids if newest.get(a, 0) >= cutoff}, False


def retire_proofs(box, state):
    """Item 7: session activity is a per-agent deferral, never a global gate.

    A box with 100 old sessions and one agent busy 5 minutes ago folds every
    other agent; only that one agent is left as retire-pending.
    """
    # G2: refresh lagging head shared copies before proving, so a stale
    # revision never blocks the retire proofs forever. Divergent content
    # is untouched and still fails the proof below.
    _ensure_custom_workspace_tree(box, state)
    _heal_stale_shared_copies(box, state)
    proofs = {
        "heads-complete": _proof_heads(box, state),
        "gateway-health": _proof_gateway_health(box, state),
        "command-center-marker": _proof_cc_marker(box, state),
        "agents-delete": _proof_agents_delete(box, state),
        "config-validate": _validate(),
    }
    return proofs


def _journal_db(box):
    return Path(box.root) / "state" / "openclaw.sqlite"


def _journal_ids(box):
    """Configured live ids filtered against journal on this box, or ()."""
    import sqlite3
    db = _journal_db(box)
    if not db.is_file():
        return (), ()
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
        try:
            has = con.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name='agent_deletion_journal'").fetchone()[0]
            rows = [str(r[0]).strip().lower() for r in con.execute(
                "SELECT agent_id FROM agent_deletion_journal")] if has else []
        finally:
            con.close()
    except Exception:  # noqa: BLE001 - unreadable journal is no journal
        return (), ()
    live = {i.lower() for i in _live_ids(box.maybe_cfg())}
    return tuple(sorted(set(rows) & live)), tuple(sorted(set(rows)))


def _journal_clear(box, agent_ids):
    """Delete journal rows for ids. Returns cleared ids (lowercase)."""
    import sqlite3
    db = _journal_db(box)
    wanted = {str(a).strip().lower() for a in agent_ids if str(a).strip()}
    if not wanted or not db.is_file():
        return []
    con = sqlite3.connect(str(db), timeout=10)
    try:
        has = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='agent_deletion_journal'").fetchone()[0]
        if not has:
            return []
        found = {str(r[0]).strip().lower() for r in con.execute(
            "SELECT agent_id FROM agent_deletion_journal")}
        hit = sorted(wanted & found)
        if hit:
            con.execute("BEGIN IMMEDIATE")
            for agent_id in hit:
                con.execute(
                    "DELETE FROM agent_deletion_journal "
                    "WHERE lower(agent_id)=?", (agent_id,))
            con.commit()
        return hit
    except Exception:  # noqa: BLE001
        try:
            con.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        con.close()


def _scrub_retired_from_backups(box, agent_ids):
    """G4 (rerun3 items 4+7): drop retired ids from every restorable config copy.

    OpenClaw's size-drop recovery restores openclaw.json.bak over the live
    config when the live file shrinks vs openclaw.json.last-good, and the
    gateway then refuses to start while a restored entry names a deleted
    agent. The fold step must scrub the same ids from .bak and .last-good
    in the same transaction as the retirement. Absent/unparsable copies are
    left alone (nothing restorable to fix). Returns scrubbed ids.
    """
    wanted = {str(a).strip().lower() for a in agent_ids if str(a).strip()}
    if not wanted:
        return []
    scrubbed = []
    for suffix in (".bak", ".last-good"):
        path = Path(str(box.config) + suffix)
        if not path.is_file():
            continue
        try:
            cfg = load_config_strict(path)
        except ValueError:
            continue
        hit = [a for a in wanted if _entry(cfg, a) is not None]
        if not hit:
            continue
        for agent_id in hit:
            _del_entry(cfg, agent_id)
        _write_json(path, cfg, sort_keys=False)
        scrubbed.extend(hit)
    return sorted(set(scrubbed))


def _journal_finish_retirement(box, agent_id):
    """Finish retirement for one folded agent: drop its journal row."""
    hit = _journal_clear(box, [agent_id])
    return bool(hit), "journal row cleared for %s" % agent_id if hit else ""


# R1 (retired folders): a retired agent's folder is MOVED, never deleted, to
# <root>/agents-retired/<id>/ in the same fold step that takes the id out of
# every gateway view (openclaw.json via agents.delete, .bak/.last-good via
# _scrub_retired_from_backups, deletion journal via _journal_clear). The
# gateway re-registers agent_databases rows from disk at startup, so once the
# folder is out of agents/ the stale rows drop on the next start.
def _folder_shaped(path):
    """True only for a clearly agent-shaped folder: a real directory (never a
    symlink) holding an ``agent/`` subdir or an agent sqlite. Strays are left
    alone and warned about, never guessed at."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        return False
    return (path / "agent").is_dir() or (path / "openclaw-agent.sqlite").is_file()


# R1 QC defect 1: system agents the gateway always carries (facts file:
# roster = config entries + system agents openclaw/crestodian, not
# shown). A catch-up must never archive their folders.
SYSTEM_FOLDER_IDS = ("openclaw", "crestodian")


def _protected_folder_ids(box):
    live = {str(x).lower() for x in _live_ids(box.maybe_cfg())}
    return live | {str(x).lower() for x in
                   set(KEPT_THREE) | {CEO_ID, DESK_AGENT, GENERAL_ID}
                   | set(SYSTEM_FOLDER_IDS)}


def _receipt_retired_ids(box, receipt=None):
    """Ids the converter receipt itself retired. Catch-up may archive
    ONLY these (plus named stubs the receipt records as retired+added).
    A shaped folder the receipt never retired -- a custom agent, a
    system folder -- stays exactly where it is; the fleet never moves
    custom folders on its own (ORDER-RETIRED-AGENTS.md R2 rule)."""
    src = receipt if isinstance(receipt, dict) else None
    if src is None:
        try:
            src = box.rc()
        except Exception:  # noqa: BLE001
            src = {}
    ids = set()
    for row in (src.get("retired") or ()) if isinstance(src, dict) else ():
        if isinstance(row, dict) and row.get("id"):
            ids.add(str(row["id"]))
    return ids


PARITY_MARKER_NAME = ".openclaw-registry-parity-refused"

def _parity_lost_ids(marker_path):
    """Lost ids from a parity-refusal marker, or None when unparseable.

    _registry_parity_refuse writes ``detail=`` lines carrying ``pre ids=[...]``
    / ``post ids=[...]`` and/or ``IDENTITY LOSS: ... [$missing]``. Lost =
    pre minus post when both parse, else the IDENTITY LOSS bracket. A marker
    with no parseable lost set returns None (fail-closed, never stale).
    """
    try:
        text = Path(marker_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    def _ids(token):
        return {x.strip().lower() for x in token.split(",") if x.strip() and x.strip() != "<none>"}
    pre = _re.search(r"pre ids=\[([^\]]*)\]", text)
    post = _re.search(r"post ids=\[([^\]]*)\]", text)
    if pre and post:
        return _ids(pre.group(1)) - _ids(post.group(1))
    loss = _re.search(r"IDENTITY LOSS:[^\[]*\[([^\]]*)\]", text)
    if loss and loss.group(1).strip():
        return _ids(loss.group(1))
    return None

def _archive_stale_parity_marker(box, consolidated=False):
    """Archive a stale registry-parity marker; print the outcome line.

    N5 (client B1): the Dec 11 marker lost only dept-graphics, a
    receipt-retired id -- intended consolidation, not identity loss -- yet
    nothing ever cleared it, so the updater skipped the Docker restart
    proof forever. Stale when every lost id is receipt-retired, or when the
    caller just proved the box consolidated (consolidated_now / STATUS
    consolidated) and live == expected. Archive = MOVE to
    .retired/<name>.stale-archived-<stamp>; content is never deleted.
    Any unexplained or unparseable lost id: marker stands (fail-closed).
    Returns True when no marker blocks anymore (absent or archived).
    """
    marker = Path(box.root) / PARITY_MARKER_NAME
    if not marker.exists():
        print("%s parity-marker: none present" % P)
        return True
    lost = _parity_lost_ids(marker)
    if lost is None:
        print("%s parity-marker warn: marker lost ids unparseable (malformed) -- marker stands, proof skipped" % P)
        return False
    if not lost:
        print("%s parity-marker warn: marker lists no lost ids -- marker stands, proof skipped" % P)
        return False
    retired = {str(x).lower() for x in _receipt_retired_ids(box)}
    unexplained = sorted(lost - retired)
    if unexplained and not consolidated:
        print("%s parity-marker: marker stands -- lost id(s) not receipt-retired: [%s]"
              % (P, ",".join(unexplained)))
        return False
    if unexplained and consolidated:
        try:
            plan = _plan_for(box)
            live_ok = bool(plan) and len(_live_ids(box.maybe_cfg())) == len(plan.get("expected_agents") or []) \
                and set(_live_ids(box.maybe_cfg())) == set(plan.get("expected_agents") or [])
        except Exception:  # noqa: BLE001 - planner degraded: fail closed
            live_ok = False
        if not live_ok:
            print("%s parity-marker: marker stands -- lost id(s) unexplained [%s] and live != expected"
                  % (P, ",".join(unexplained)))
            return False
    dest_dir = Path(box.root) / ".retired"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    dest = dest_dir / ("%s.stale-archived-%s" % (PARITY_MARKER_NAME, stamp))
    n = 1
    while dest.exists():
        n += 1
        dest = dest_dir / ("%s.stale-archived-%s-%d" % (PARITY_MARKER_NAME, stamp, n))
    try:
        os.rename(str(marker), str(dest))
    except OSError:
        shutil.move(str(marker), str(dest))
    print("%s parity-marker stale-archived: lost [%s] receipt-retired/consolidated -- marker moved to %s"
          % (P, ",".join(sorted(lost)), dest))
    return True

def do_archive_stale_parity_marker(box):
    print("%s parity-marker stale check: consolidated=%s" % (P, consolidated_now(box)))
    return 0 if _archive_stale_parity_marker(box, consolidated=consolidated_now(box)) else 3

def _move_folder(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(str(src), str(dst))
    except OSError:  # cross-device (paranoia; same root is one volume)
        shutil.move(str(src), str(dst))


def _head_id_for_retired(box, agent_id, receipt=None):
    """Head id that absorbed *agent_id*, from receipt then _head_for table."""
    if isinstance(receipt, dict):
        for row in receipt.get("retired") or ():
            if isinstance(row, dict) and str(row.get("id") or "") == agent_id:
                if row.get("head"):
                    return str(row["head"])
                if row.get("junk"):
                    return ""  # junk retirement has no head fold (orphan carry)
    # receipt errors (passed as dict-like) handled by caller shape
    try:
        rc = box.rc()
    except Exception:  # noqa: BLE001
        rc = {}
    for row in (rc.get("retired") or ()) if isinstance(rc, dict) else ():
        if isinstance(row, dict) and str(row.get("id") or "") == agent_id:
            if row.get("head"):
                return str(row["head"])
            if row.get("junk"):
                return ""
    return _head_for(agent_id)


def _root_real(box):
    try:
        return Path(box.root).resolve()
    except OSError:
        return Path(box.root)


def _inside_root(box, path):
    """Resolved *path* is inside the given box root (root itself counts)."""
    try:
        real = Path(path).resolve()
        root_real = _root_real(box)
    except OSError:
        return False
    return real == root_real or root_real in real.parents


def _remap_under_root(box, path):
    """Remap a config absolute path outside *box.root* to the same suffix
    under the given root, or None when no suffix rule applies.

    Rooted run on a copy: the config still names the live home's absolute
    workspace (``…/.openclaw/workspace/departments/X``). Honouring it
    wrote the carry into the LIVE tree (testproof wf_5d097c1c-722). Live
    behaviour pinned: root == that home, so containment is identity and
    this remap never fires there. Suffix rules, in order: after the LAST
    ``.openclaw`` segment; after the first ``workspace/departments``
    pair (root/workspace/…); after ``departments`` (root/departments/…)
    or ``workspace`` (root/workspace/…). Bare basenames never remap --
    a carry target must never be guessed. ponytail: the last
    ``.openclaw`` segment wins, matching the live-home shape; upgrade
    only if a box nests that segment name legitimately.
    """
    parts = list(Path(path).parts)
    root = Path(box.root)
    suffix = None
    if ".openclaw" in parts:
        suffix = parts[len(parts) - 1 - parts[::-1].index(".openclaw") + 1:]
    if not suffix:
        for i in range(len(parts) - 1):
            if parts[i] == "workspace" and parts[i + 1] == "departments":
                suffix = ["workspace"] + parts[i + 1:]
                break
    if not suffix and "departments" in parts:
        suffix = ["departments"] + parts[parts.index("departments") + 1:]
    if not suffix and "workspace" in parts:
        suffix = ["workspace"] + parts[parts.index("workspace") + 1:]
    if not suffix:
        return None
    return root.joinpath(*suffix)


def _contained_path(box, raw):
    """Config path *raw* resolved strictly inside the given root, or None.

    Relative paths resolve under the root (existing behaviour); absolute
    paths inside the root keep their identity; absolute paths outside
    remap by suffix (see _remap_under_root). None means: never read or
    write that path under this root (caller refuses or skips-as-uncovered).
    """
    if raw is None:
        return None
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = Path(box.root) / path
    try:
        real = path.resolve()
    except OSError:
        return None
    if _inside_root(box, real):
        return real
    remapped = _remap_under_root(box, path)
    if remapped is None:
        return None
    try:
        remapped_real = remapped.resolve()
    except OSError:
        return None
    return remapped_real if _inside_root(box, remapped_real) else None


def _head_workspace(box, head_id, tree=False):
    """Workspace Path for head entry, or None. Never invents, never leaves
    the given root: an absolute workspace outside the root remaps by
    suffix (_remap_under_root) and is used only when that folder exists
    under the root; otherwise None (carry refuses loudly). ``tree=True``
    (item 61, carry and read-only proof callers only) also accepts a folder in
    the box's own departments tree outside the root; repair writes and the
    legacy-carry drains keep the strict default."""
    if not head_id:
        return None
    entry = _entry(box.maybe_cfg(), head_id)
    if not isinstance(entry, dict):
        return None
    ws = str(entry.get("workspace") or "")
    if not _valid_workspace(ws):
        return None
    path = _contained_path(box, ws)
    if path is not None and path.is_dir():
        return path
    return _tree_head_workspace(box, ws) if tree else None


def _tree_head_workspace(box, ws):
    """Item 61: a head workspace that lives inside one of THIS box's own
    departments trees (build-state companyRoot, ~/Downloads/openclaw-master-files/
    zero-human-company/<slug>/departments, ...) even though that tree is outside
    the box root. Only an existing folder under a tree departments_trees() names
    AND inside the home that owns the box root; anything else stays None.
    Not _inside_copy: update-skills.sh exports OPENCLAW_ROOT=<live root> on
    every live run, and _inside_copy treats any pin as a copy, which dropped
    the live Downloads tree (QC of PR 4719)."""
    path = Path(str(ws)).expanduser()
    if not path.is_absolute():
        return None
    try:
        home = _box_home(box.root)
        pin = _copy_root_pin()
        if pin is not None and _box_home(pin) != home:
            return None  # pin names another root than the box: stay strict
        real = path.resolve()
        if not real.is_dir():
            return None
        for tree in departments_trees(box, box.st()):
            tree_real = tree.resolve()
            if _under_dir(home, tree_real) and _under_dir(tree_real, real):
                return real
    except OSError:
        return None
    return None


def _box_home(root):
    """Home that owns an OpenClaw root: <home>/.openclaw -> <home>, any other
    root (a copy-test root) bounds at itself. Same rule as the folder mover's
    _bound_home (migrate-departments-to-ten.py)."""
    real = Path(root).expanduser().resolve()
    return real.parent if real.name == ".openclaw" else real


def _under_dir(base, path):
    """Resolved *path* is *base* or inside it."""
    return path == base or base in path.parents


def _head_covered_hashes(box, head_id, receipt=None):
    """sha256 set of files head-visible: head workspace tree + extraPaths files.

    Cover = real files only. A receipt hash (moved_hashes /
    memory_hashes_before/after) is a proof record that a file existed at
    receipt time, NOT proof the file is head-visible now -- unioning receipt
    hashes here made _carry_retired_memory skip every file (receipt contains
    all before-hashes), leaving receipt-only files with no head copy.
    Proof paths such as _moved_digests_ok legitimately use receipt hashes as
    proof records and are unchanged; only carry-cover semantics exclude them.
    ``receipt`` kept for caller compatibility, deliberately unused.
    ponytail: workspace walk is authoritative for live tree.
    Upgrade: resolve extraPaths symlinks."""
    hashes = set()
    ws = _head_workspace(box, head_id, tree=True)
    if ws is not None:
        for path in ws.rglob("*"):
            if path.is_file() and not path.is_symlink():
                try:
                    hashes.add(_sha(path))
                except OSError:
                    pass
    # P5: the carry home itself is head-visible cover (files there are
    # registered in extraPaths, but a file whose registration was lost
    # still counts as carried -- bytes present, never duplicated).
    if head_id:
        home = _carry_home(box, head_id)
        if home.is_dir():
            for path in home.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    try:
                        hashes.add(_sha(path))
                    except OSError:
                        pass
    entry = _entry(box.maybe_cfg(), head_id) if head_id else None
    if isinstance(entry, dict):
        mem = entry.get("memory") if isinstance(entry.get("memory"), dict) else {}
        search = mem.get("search") if isinstance(mem.get("search"), dict) else {}
        extras = search.get("extraPaths") if isinstance(search.get("extraPaths"), list) else []
        for raw in extras:
            # Contained cover only: an extraPath outside the given root
            # (absolute live path in a copy's config) must not make a
            # receipt-only file read as covered. Remap by suffix; a path
            # that cannot remap counts as uncovered, never read.
            ep = _contained_path(box, raw)
            if ep is None:
                continue
            try:
                if ep.is_file() and not ep.is_symlink():
                    hashes.add(_sha(ep))
                elif ep.is_dir() and not ep.is_symlink():
                    for path in ep.rglob("*"):
                        if path.is_file() and not path.is_symlink():
                            try:
                                hashes.add(_sha(path))
                            except OSError:
                                pass
            except OSError:
                pass
    return hashes


def _register_extra_path(box, head_id, dest):
    """Atomically add *dest* file path to head extraPaths (merged, deduped).

    Refuses (registration skipped, copy already proven under the root)
    when *dest* resolved is outside the given root -- a carry caller
    must never write a live absolute path into a copy's config.
    """
    try:
        dest_real = Path(dest).resolve()
    except OSError:
        return
    if not _inside_root(box, dest_real):
        print("%s carry: extraPath registration refused outside root: %s"
              % (P, dest_real))
        return
    dest_s = str(dest_real)
    def _merge(cfg, _hid=head_id, _dest=dest_s, _box=box):
        ent = _entry(cfg, _hid)
        if not isinstance(ent, dict):
            return False
        # Normalise an outside-root workspace entry to its remapped
        # in-root twin, so the copy's running config points at the tree
        # the carry actually wrote (landmine: the live absolute string
        # otherwise re-points the gateway at the live tree on restart).
        _ws_raw = ent.get("workspace")
        if _ws_raw and _valid_workspace(_ws_raw) \
                and not _inside_root(_box, Path(str(_ws_raw)).expanduser()):
            _ws = _contained_path(_box, _ws_raw)
            if _ws is not None and _ws.is_dir():
                ent["workspace"] = str(_ws)
        mem2 = ent.get("memory") if isinstance(ent.get("memory"), dict) else {}
        search2 = mem2.get("search") if isinstance(mem2.get("search"), dict) else {}
        cur = search2.get("extraPaths") if isinstance(search2.get("extraPaths"), list) else []
        if _dest in cur:
            return True
        search2 = dict(search2)
        search2["extraPaths"] = list(cur) + [_dest]
        search2.setdefault("multimodal", {"enabled": False, "modalities": []})
        search2.setdefault("fallback", "openai")
        mem2 = dict(mem2); mem2["search"] = search2
        ent["memory"] = mem2
        return True
    _config_write(box, _merge)


CARRY_DIR_NAME = ".r1-carry"
LEGACY_CARRY_DIR_NAMES = ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan")
CARRY_HOME_NAME = "r1-carry"
# ponytail: P5 home is <root>/workspace/memory/r1-carry/<head>/<id>/ --
# outside the departments tree, so no department enumerator ever sees it
# (layout yielded <head>/memory/r1-carry as a specialty; dot-dir was
# invisible to memory search). Ceiling: memory search reaches it only
# via per-file extraPaths registration, never a tree walk.
# Upgrade: register the home dir itself once search supports dir extraPaths.

def _carry_home(box, head_id=""):
    """P5 carry home for *head_id*: <root>/workspace/memory/r1-carry/<head>/
    (orphan store when no head). Outside the departments tree; never a
    specialty. Caller asserts containment before writing."""
    base = Path(box.root) / "workspace" / "memory" / CARRY_HOME_NAME
    return base / str(head_id) if head_id else base / "orphan"

def _carry_dst(box, head_id, agent_id, rel, orphan=False):
    """New-home destination for one carried file. Legacy visible and
    dot-dir sources both land here; the dot dir is drained, never written."""
    if orphan or not head_id:
        return _carry_home(box, "") / str(agent_id) / rel
    return _carry_home(box, head_id) / str(agent_id) / rel


def _carry_has_drainable(cand):
    """True when drain_tree will move something out of cand: a real file,
    never a symlink (Z10 D2: pending must match drain capability, else a
    symlink-only carry dir stays pending forever and the roll fails)."""
    try:
        return any(q.is_file() and not q.is_symlink() for q in cand.rglob("*"))
    except OSError:
        return False


def _carry_migration_pending(box):
    """Read-only: True when a legacy carry dir still sits under a live
    head workspace (r1-carry / r1-carry-orphan / .r1-carry / .r1-carry-orphan) or at the
    workspace root (orphan store). P5: the dot-dir drains into the new
    home like every other legacy name. Only drainable real files count
    (Z10 D2) -- a symlink-only remainder is left in place, never pending.
    Gates the updater skip and
    consolidated_now so migration runs instead of skipping."""
    cfg = box.maybe_cfg()
    seen_ws = []
    for hid in _live_ids(cfg):
        ws = _head_workspace(box, hid)
        if ws is None:
            continue
        seen_ws.append(ws)
        for name in LEGACY_CARRY_DIR_NAMES:
            cand = ws / name
            if cand.is_dir() and not cand.is_symlink() and _carry_has_drainable(cand):
                return True
    ws0 = Path(box.root) / "workspace"
    if ws0 not in seen_ws:
        for name in LEGACY_CARRY_DIR_NAMES:
            cand = ws0 / name
            if cand.is_dir() and not cand.is_symlink() and _carry_has_drainable(cand):
                return True
    link = Path(box.root) / "workspace" / "departments" / "r1-carry"
    if link.is_symlink() and not link.exists():
        return True
    # Z10: a REAL departments/r1-carry (or dot/orphan variant) is the same
    # carry store, not a department; it is drained like the workspace-root
    # leftovers. Only a real dir counts -- a live-target alias is kept.
    depts_root = Path(box.root) / "workspace" / "departments"
    for name in LEGACY_CARRY_DIR_NAMES:
        cand = depts_root / name
        if cand.is_dir() and not cand.is_symlink() and _carry_has_drainable(cand):
            return True
    return False


def _migrate_legacy_carry(box):
    """Move every legacy carry file into the P5 home
    <root>/workspace/memory/r1-carry/<head>/<rel> (orphan store when the
    head is unknown). Sources, in order: each live head workspace's
    r1-carry/**, r1-carry-orphan/**, .r1-carry/** and .r1-carry-orphan/**, then the
    workspace-root leftovers under the same names. Per file: copy,
    sha256-verify dest==src, register extraPath (headed sources only),
    then unlink src. Dirs rmdir only when empty after moves; symlinks
    and unhashable files stay and keep the legacy dir. Idempotent: a
    run with no legacy files returns []. Records {src,dst,sha256,head}.
    One file per digest per head: a legacy duplicate whose digest is
    already in the new home is unlinked without a second copy, and its
    record carries "deduped": True. Raises Refused on any hash
    mismatch/copy failure; remaining files stay put (zero loss)."""
    records = []
    cfg = box.maybe_cfg()
    live = list(_live_ids(cfg))
    # P5: also drain the dangling departments/r1-carry alias link (proof:
    # symlink whose target is absent). Done here so every catch-up run
    # that migrates carry also clears the link; logged in migrated_carry
    # records as {"src": link, "dst": "", "sha256": "", "head": hid,
    # "removed_dangling_symlink": target}. A live-target link is kept.
    def _drain_link(link, hid):
        try:
            target = os.readlink(str(link))
        except OSError:
            target = ""
        link.unlink()
        rec = {"src": str(link), "dst": "", "sha256": "", "head": hid,
               "removed_dangling_symlink": target}
        records.append(rec)
        print("%s removed dangling carry symlink %s -> %s" % (P, link, target))
        return rec
    def drain_tree(src_root, hid, register, orphan=False):
        done = []
        if src_root.is_symlink() or not src_root.is_dir():
            return done
        files = sorted(p for p in src_root.rglob("*")
                       if p.is_file() and not p.is_symlink())
        for src in files:
            rel = src.relative_to(src_root)
            # headed: home/<head>/<rel>; orphan names / no head: home/orphan/<rel>
            # K10 orphan convention: r1-carry-orphan/.r1-carry-orphan files were
            # carry for a head that no longer exists, so headed drain must not
            # re-home them under a live head; they land in the orphan store.
            if hid and not orphan:
                dst = _carry_home(box, hid) / rel
            else:
                dst = _carry_home(box, "") / rel
            if not _inside_root(box, dst):
                raise Refused("carry migration destination outside root %s -> %s" % (src, dst))
            try:
                digest = _sha(src)
            except OSError as exc:
                raise Refused("carry migration hash unreadable %s: %s" % (src, exc))
            deduped = False
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.is_file() and not dst.is_symlink():
                    if _sha(dst).lower() == digest.lower():
                        deduped = True
                    else:
                        raise Refused("carry migration destination conflict %s -> %s (different bytes); refusing" % (src, dst))
                else:
                    shutil.copyfile(str(src), str(dst))
                    if _sha(dst).lower() != digest.lower():
                        raise Refused("carry migration hash mismatch %s -> %s; refusing" % (src, dst))
            except Refused:
                raise
            except OSError as exc:
                raise Refused("carry migration copy failed %s -> %s: %s" % (src, dst, exc))
            if register:
                _register_extra_path(box, hid, dst)
            try:
                src.unlink()
            except OSError as exc:
                raise Refused("carry migration unlink failed %s: %s" % (src, exc))
            rec = {"src": str(src), "dst": str(dst), "sha256": digest, "head": hid}
            if deduped:
                rec["deduped"] = True
            done.append(rec)
            print("%s migrated legacy carry %s -> %s%s" % (P, src, dst, " (deduped)" if deduped else ""))
        for d in sorted((p for p in src_root.rglob("*") if p.is_dir() and not p.is_symlink()),
                        key=lambda p: len(str(p)), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
        try:
            src_root.rmdir()
        except OSError:
            pass
        return done
    handled_root_links = False
    for hid in live:
        ws = _head_workspace(box, hid)
        if ws is None:
            continue
        for legacy_name in LEGACY_CARRY_DIR_NAMES:
            is_orphan_name = legacy_name in ("r1-carry-orphan", ".r1-carry-orphan")
            records += drain_tree(ws / legacy_name, hid, not is_orphan_name, orphan=is_orphan_name)
        # departments/r1-carry alias link under this workspace when the
        # head workspace IS the departments tree root's child shape:
        # <workspace>/departments/r1-carry (live Mac: workspace/departments/
        # r1-carry -> technology-automation/r1-carry, target absent).
        depts = Path(box.root) / "workspace" / "departments"
        link = depts / "r1-carry"
        if link.is_symlink() and not link.exists() and not handled_root_links:
            records.append(_drain_link(link, hid))
            handled_root_links = True
    ws0 = Path(box.root) / "workspace"
    for legacy_name in LEGACY_CARRY_DIR_NAMES:
        records += drain_tree(ws0 / legacy_name, "", False, orphan=legacy_name in ("r1-carry-orphan", ".r1-carry-orphan"))
    # Z10: drain a REAL departments/<carry> dir too (head unknown there, so
    # the orphan store, never re-homed under a live head). A symlink is
    # handled above; drain_tree already ignores one.
    depts0 = ws0 / "departments"
    for legacy_name in LEGACY_CARRY_DIR_NAMES:
        records += drain_tree(depts0 / legacy_name, "", False, orphan=True)
    depts = Path(box.root) / "workspace" / "departments"
    link = depts / "r1-carry"
    if link.is_symlink() and not link.exists() and not handled_root_links:
        records.append(_drain_link(link, live[0] if live else ""))
    return records

def _carry_retired_memory(box, agent_id, head_id, receipt=None):
    """Zero-loss carry: copy every MEMORY.md / memory/** file in retired
    folder whose sha256 is NOT already head-visible
    into the P5 home <root>/workspace/memory/r1-carry/<head>/<agent_id>/<rel>,
    hash-verify, register extraPath. Outside the departments tree, so no
    enumerator reads it as a department; memory search reaches it via
    extraPaths. Returns list of records {src,dst,sha256}.
    Raises Refused on any mismatch/unwritable/no-head/no-workspace when
    uncarried files exist. Empty list = nothing uncarried."""
    src_root = Path(box.agents) / agent_id
    if not src_root.is_dir() or src_root.is_symlink():
        return []
    candidates = []
    for path in sorted(src_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(src_root)
        if path.name == "MEMORY.md" or "memory" in rel.parts[:-1]:
            candidates.append(path)
    if not candidates:
        return []
    covered = _head_covered_hashes(box, head_id, receipt)
    uncarried = []
    for path in candidates:
        try:
            digest = _sha(path)
        except OSError as exc:
            raise Refused("carry hash unreadable %s: %s" % (path, exc))
        if digest.lower() not in covered:
            uncarried.append((path, digest))
    if not uncarried:
        return []
    # No head (stub duplicates e.g. dept-no-custom-teams): bytes stay safe in
    # archived folder; carry copy goes to workspace/memory/r1-carry/orphan/<id>/
    # with NO extraPath registration (no head). Still hash-verified.
    orphan = not head_id
    ws = _head_workspace(box, head_id, tree=True) if head_id else (Path(box.root) / "workspace")
    if ws is None:
        raise Refused("zero-loss carry: head %s workspace missing for %s; "
                      "%d uncarried file(s), refusing move"
                      % (head_id, agent_id, len(uncarried)))
    carried = []
    for path, digest in uncarried:
        rel = path.relative_to(src_root)
        dst = _carry_dst(box, head_id, agent_id, rel, orphan=orphan)
        # Hard containment invariant: never write outside the given root,
        # even if a future _head_workspace change regresses. ws is already
        # contained today; this assert-shape check is the belt.
        if not _inside_root(box, dst):
            raise Refused("zero-loss carry: destination outside root %s -> %s; "
                          "refusing move" % (dst, box.root))
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(path), str(dst))
        except OSError as exc:
            raise Refused("zero-loss carry failed %s -> %s: %s; refusing move"
                          % (path, dst, exc))
        try:
            now = _sha(dst)
        except OSError as exc:
            raise Refused("zero-loss carry verify unreadable %s: %s; refusing move"
                          % (dst, exc))
        if now.lower() != digest.lower():
            raise Refused("zero-loss carry hash mismatch %s -> %s (%s != %s); "
                          "refusing move" % (path, dst, now, digest))
        if not orphan:
            _register_extra_path(box, head_id, dst)
        carried.append({"src": str(path), "dst": str(dst), "sha256": digest})
    return carried


CLIENT_SOP_SKIP_DIRS = ("agent", "sessions", "session-sqlite-import-archive",
                         "codex-home", "plugins")
CLIENT_SOP_DIRNAME = ".carried-client-sops"


def _carry_retired_client_sops(box, agent_id, head_id, receipt=None):
    """S3: copy a client's own SOP files out of a folded agent's folder first.

    A .md file in agents/<id>/ the repository never shipped (bytes and
    content_sha stamp match nothing in the role-library hash set) is copied,
    create-only and hash-verified, into the head's department folder under
    ``.carried-client-sops/<agent_id>/<rel>`` BEFORE the folder is renamed to
    agents-retired/. The dot folder is skipped by the specialty enumerators.
    An existing destination file is never overwritten. System subdirs, root
    identity files and memory files (the memory carry's own scope) are not
    candidates. Returns records {src,dst,sha256,kind}. Raises Refused on a
    copy/hash error or a head workspace that cannot be resolved, so the move
    never runs uncarried."""
    src_root = Path(box.agents) / agent_id
    if not src_root.is_dir() or src_root.is_symlink():
        return []
    if roster is None or not hasattr(roster, "_shipped_hashes") \
            or not hasattr(roster, "_is_shipped_file"):
        return []
    try:
        shipped = roster._shipped_hashes()
    except Exception:  # noqa: BLE001 - unreadable library: copy nothing, archive intact
        return []
    if not shipped:
        return []
    candidates = []
    for path in sorted(src_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(src_root)
        if path.suffix.lower() != ".md":
            continue
        if rel.parts and rel.parts[0] in CLIENT_SOP_SKIP_DIRS:
            continue
        if len(rel.parts) == 1 and path.name in HEAD_FILES:
            continue
        if path.name == "MEMORY.md" or "memory" in rel.parts[:-1]:
            continue
        try:
            if roster._is_shipped_file(path, shipped):
                continue
        except Exception:  # noqa: BLE001
            continue
        candidates.append(path)
    if not candidates:
        return []
    ws = _head_workspace(box, head_id, tree=True) if head_id else None
    if ws is None:
        if head_id:
            raise Refused("zero-loss client-sop carry: head %s workspace missing for %s; "
                          "%d uncarried file(s), refusing move"
                          % (head_id, agent_id, len(candidates)))
        return []
    carried = []
    for path in candidates:
        rel = path.relative_to(src_root)
        dst = ws / CLIENT_SOP_DIRNAME / str(agent_id) / rel
        if not (_inside_root(box, dst) or _under_dir(ws.resolve(), dst.resolve())):
            raise Refused("zero-loss client-sop carry: destination outside root %s -> %s; "
                          "refusing move" % (dst, box.root))
        if dst.exists() or dst.is_symlink():
            continue  # create-only: an existing file is never overwritten
        try:
            digest = _sha(path)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(path), str(dst))
        except OSError as exc:
            raise Refused("zero-loss client-sop carry failed %s -> %s: %s; refusing move"
                          % (path, dst, exc))
        try:
            now = _sha(dst)
        except OSError as exc:
            raise Refused("zero-loss client-sop carry verify unreadable %s: %s; refusing move"
                          % (dst, exc))
        if now.lower() != digest.lower():
            raise Refused("zero-loss client-sop carry hash mismatch %s -> %s (%s != %s); "
                          "refusing move" % (path, dst, now, digest))
        carried.append({"src": str(path), "dst": str(dst), "sha256": digest,
                        "kind": "client-sop"})
    return carried


def _folder_lease_live(box, agent_id):
    """True if agent_database_leases has a live row for id (state DB).
    Absent table/DB = no lease evidence (False). Unreadable DB = True (fail-closed)."""
    import sqlite3
    db = _journal_db(box)
    if not db.is_file():
        return False
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=10)
        try:
            has = con.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                              "AND name='agent_database_leases'").fetchone()[0]
            if not has:
                return False
            cols = [r[1] for r in con.execute("PRAGMA table_info(agent_database_leases)")]
            key = "agent_id" if "agent_id" in cols else (cols[0] if cols else None)
            if not key:
                return True
            row = con.execute(
                "SELECT COUNT(*) FROM agent_database_leases WHERE lower(%s)=?" % key,
                (str(agent_id).lower(),)).fetchone()
            return bool(row and row[0])
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return True


def _archive_precondition(box, agent_id):
    """(ok, reason). Fail-loud preconditions for a folder move."""
    aid = str(agent_id)
    if aid.lower() in {str(x).lower() for x in _live_ids(box.maybe_cfg())}:
        return False, "still on config roster: %s" % aid
    gw = _gateway_agents()
    if gw is not None and aid in gw:
        return False, "still on gateway agents.list: %s" % aid
    # gw None (unreadable): the config roster above already says the agent is
    # gone, and the lease and recent-session checks below still guard the move.
    if _folder_lease_live(box, aid):
        return False, "live agent_database_leases row: %s" % aid
    active, unreadable = _active_recently({aid})
    if unreadable:
        return False, "sessions unreadable; activity unknown: %s" % aid
    if aid in active:
        return False, "agent active in last 15 minutes: %s" % aid
    return True, ""


FOLD_MOVES_NAME = "department-fold-moves.json"


def _fold_move_rows(src, dest):
    """[{old_path,new_path,sha256}] for every real file of a folder about to move."""
    rows = []
    for dirpath, _dirs, names in os.walk(str(src), followlinks=False):
        for name in sorted(names):
            f = Path(dirpath, name)
            if f.is_symlink():
                continue
            try:
                digest = _sha(f)
            except OSError:
                continue
            rel = f.relative_to(src)
            rows.append({"old_path": str(f), "new_path": str(Path(dest) / rel), "sha256": digest})
    return rows


def _record_fold_moves(box, rows):
    """Append the fold's move record to <root>/state/department-fold-moves.json
    (read by scripts/ready-check.py so moved-with-identical-bytes is not a loss)."""
    if not rows:
        return
    path = Path(box.root) / "state" / FOLD_MOVES_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    moves = [r for r in (data.get("moves") if isinstance(data, dict) else None) or [] if isinstance(r, dict)]
    seen = {(r.get("old_path"), r.get("new_path"), r.get("sha256")) for r in moves}
    moves += [r for r in rows if (r["old_path"], r["new_path"], r["sha256"]) not in seen]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(path, {"moves": moves})
    except OSError as exc:
        print("fold-moves record not written (%s): %s" % (path, exc))


def _rewrite_moved_keys_for_archive(receipt, src, dest):
    """B2: a moved file key under the agent's folder follows the folder from
    agents/<id>/ to agents-retired/<id>[-N]/ so later proofs need no fallback."""
    if not isinstance(receipt, dict):
        return False
    src_s = str(src).rstrip("/")
    dest_s = str(dest).rstrip("/")
    aid = Path(src).name
    changed = False
    moved = receipt.get("moved_hashes")
    if isinstance(moved, dict):
        for key in list(moved):
            ks = str(key)
            if ks.startswith(src_s + "/"):
                moved[dest_s + ks[len(src_s):]] = moved.pop(key)
                changed = True
            elif ks.startswith(aid + "/"):
                moved[dest_s + ks[len(aid):]] = moved.pop(key)
                changed = True
    rows = receipt.get("files_moved")
    if isinstance(rows, list):
        for i, raw in enumerate(rows):
            rs = str(raw)
            if rs.startswith(src_s + "/"):
                rows[i] = dest_s + rs[len(src_s):]
                changed = True
    return changed



def _archive_agent_folder(box, agent_id, head_id=None, receipt=None):
    """MOVE agents/<id> -> agents-retired/<id> (rename only, bytes intact).

    Zero-loss carry runs BEFORE move. Preconditions fail loud (Refused).
    Returns {id, from, to, stamp, carried:[...]} or None when nothing
    shaped to move (absent/symlink/unshaped). Live/kept ids refused loudly.
    A taken destination gets numeric suffix; nothing overwritten/deleted.
    """
    aid = str(agent_id)
    if aid.lower() in _protected_folder_ids(box):
        raise Refused("archive refused, id is live/kept: %s" % aid)
    src = Path(box.agents) / aid
    if not _folder_shaped(src):
        return None
    ok, why = _archive_precondition(box, aid)
    if not ok:
        raise Refused("archive precondition failed for %s: %s" % (aid, why))
    head = head_id or _head_id_for_retired(box, aid, receipt)
    carried = _carry_retired_memory(box, aid, head, receipt)
    carried += _carry_retired_client_sops(box, aid, head, receipt)
    dest = Path(box.agents_retired) / aid
    suffix = 2
    while dest.exists() or dest.is_symlink():
        dest = Path(box.agents_retired) / ("%s-%d" % (aid, suffix))
        suffix += 1
    _now = time.time()
    _stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_now))
    # Z01 B1: freeze the original owner/company/path/bytes/digest/type/
    # access scope/head BEFORE the first move, so the first inventory is
    # the loss evidence and no later run can replace it with less.
    _obligation = _persist_obligation(box, dest.name, _freeze_obligation(box, src, dest.name, head_id=head, agent_id=aid))
    _fold_rows = _fold_move_rows(src, dest)
    _move_folder(src, dest)
    _record_fold_moves(box, _fold_rows)
    _rewrite_moved_keys_for_archive(receipt, src, dest)
    # R1 retention stamp: written into the folder that just landed in
    # agents-retired/, atomically (temp file + os.replace in same dir),
    # before this record is returned/receipted. A crash between rename and
    # stamp leaves no stamp -> the sweep keeps that folder forever.
    _stamp_path = dest / RETIRED_STAMP_NAME
    _tmp = dest / (".moved-at.tmp-%d" % os.getpid())
    try:
        _tmp.write_text("%s\n%d\n" % (_stamp, int(_now)), encoding="utf-8")
        os.replace(str(_tmp), str(_stamp_path))
    except OSError as exc:
        try:
            _tmp.unlink()
        except OSError:
            pass
        raise Refused("moved-at stamp write failed for %s: %s" % (dest, exc))
    return {"id": aid, "from": str(src), "to": str(dest),
            "stamp": _stamp, "moved_epoch": int(_now),
            "carried": carried, "obligation": _obligation}


def _restore_archived_folder(box, agent_id, archived_to):
    """Move an archived folder back to agents/<id> if that path is free.

    Contained: the source must resolve strictly inside the given root's
    agents-retired/ dir (receipt paths from another root -- e.g. a live
    absolute in a copy's receipt -- never move live folders)."""
    if not archived_to or str(agent_id).lower() in _protected_folder_ids(box):
        return False
    archived = Path(str(archived_to))
    try:
        retired_real = (Path(box.root) / "agents-retired").resolve()
        archived_real = archived.resolve()
    except OSError:
        return False
    if archived.is_symlink() or archived_real.parent != retired_real:
        return False
    archived = archived_real
    orig = Path(box.agents) / agent_id
    if archived.is_symlink() or not archived.is_dir() or orig.exists():
        return False
    _move_folder(archived, orig)
    _stamp_file = orig / RETIRED_STAMP_NAME
    if _stamp_file.is_file() and not _stamp_file.is_symlink():
        _stamp_file.unlink()
    return True


def _pending_retired_folders(box, receipt=None):
    """Receipt-retired shaped folders still sitting in agents/ (read-only).

    Gated on the receipt ``retired`` ids (QC defect 1): any other shaped
    folder -- custom-shaped, system (openclaw/crestodian), kept -- is
    never pending and never moved by catch-up."""
    protected = _protected_folder_ids(box)
    wanted = _receipt_retired_ids(box, receipt)
    if not wanted:
        return []
    by_lower = {}
    for aid in wanted:
        by_lower.setdefault(str(aid).lower(), str(aid))
    pending = []
    try:
        names = sorted(p.name for p in Path(box.agents).iterdir())
    except OSError:
        return pending
    for name in names:
        if name.lower() in by_lower and name.lower() not in protected \
                and _folder_shaped(Path(box.agents) / name):
            pending.append(name)
    return pending


def _annotate_archived(receipt, records):
    rows = {str(r.get("id")): r for r in (receipt.get("retired") or [])
            if isinstance(r, dict) and r.get("id")}
    for rec in records:
        row = rows.get(rec["id"])
        if row is not None:
            row["archived"] = rec["to"]
            row["archived_from"] = rec["from"]
            row["archived_to"] = rec["to"]
            row["archived_stamp"] = rec["stamp"]
            if rec.get("moved_epoch"):
                row["archived_moved_epoch"] = rec["moved_epoch"]
            if rec.get("carried"):
                row["archived_carried"] = rec["carried"]


def _parse_moved_at(text):
    """Parse a .moved-at stamp -> epoch seconds (float) or None.

    Accepted forms: "<epoch>" alone, or ISO8601-UTC line then epoch line
    (the form _archive_agent_folder writes). ISO8601 without an epoch line
    is also accepted. Anything else is malformed -> None (keep + warn)."""
    if text is None:
        return None
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if not lines:
        return None
    for ln in lines:  # epoch line wins when present (exact, no tz math)
        try:
            val = float(ln)
        except ValueError:
            continue
        if val > 0:
            return val
    iso = lines[0].replace("Z", "+00:00") if lines[0].endswith("Z") else lines[0]
    try:
        import datetime as _dt
        parsed = _dt.datetime.fromisoformat(iso)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed.timestamp()


def _retired_stamp_epoch(folder):
    """(epoch_or_None, stamp_text_or_None, reason). Never raises."""
    stamp_file = Path(folder) / RETIRED_STAMP_NAME
    if stamp_file.is_symlink() or not stamp_file.is_file():
        return None, None, "no-stamp"
    try:
        text = stamp_file.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeDecodeError):
        return None, None, "unreadable"
    epoch = _parse_moved_at(text)
    if epoch is None:
        return None, text.strip().splitlines()[0] if text.strip() else "", "malformed"
    return epoch, text.strip(), ""


def _whole_folder_archive(box, folder, aid):
    """Item 6: archive the ENTIRE retired folder before any sweep delete.

    Copies every file (sessions, agent sqlite, everything) except
    symlinks into <root>/workspace/.retired-folder-archives/<aid>/, hashes
    each copy, and verifies reopened bytes hash back to the source digest
    (hash manifest + reopen verify). Returns (archive_dir, manifest) with
    manifest rows [{rel, bytes, sha256}] + digest/count, or (None, reason)
    on any failure -- caller keeps the folder, deletes nothing.
    ponytail: plain copy under box root (durable, same disk); upgrade =
    off-box store. Symlink targets recorded, never followed/copied.
    """
    folder = Path(folder)
    dst_root = Path(box.root) / "workspace" / RETIRED_ARCHIVE_DIRNAME / str(aid)
    rows = []
    try:
        for path in sorted(folder.rglob("*")):
            rel = str(path.relative_to(folder))
            if path.is_symlink():
                try: target = os.readlink(str(path))
                except OSError: target = ""
                rows.append({"rel": rel, "type": "symlink", "target": target})
                continue
            if not path.is_file():
                continue
            digest = _sha(path); size = path.stat().st_size
            dst = dst_root / rel
            if not _inside_root(box, dst):
                return None, "archive destination outside root: %s" % rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(path), str(dst))
            if _sha(dst) != digest or dst.stat().st_size != size:
                return None, "archive verify failed (reopen hash): %s" % rel
            rows.append({"rel": rel, "type": "file", "bytes": size, "sha256": digest})
        files = [r for r in rows if r.get("type") == "file"]
        manifest = {"version": 1, "id": str(aid), "folder": str(folder),
                    "archive": str(dst_root), "file_count": len(files),
                    "total_bytes": sum(r["bytes"] for r in files),
                    "manifest_digest": hashlib.sha256("".join(
                        (r.get("sha256") or "") for r in files).encode()).hexdigest(),
                    "archived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "rows": rows}
        dst_root.mkdir(parents=True, exist_ok=True)
        _write_json(dst_root / "archive-manifest.json", manifest, sort_keys=True)
        return dst_root, manifest
    except (OSError, ValueError) as exc:
        return None, "whole-folder archive failed %s: %s" % (aid, exc)


# Z01 B1 inventory scope: the same learned-memory class the verifier counts
# (MEMORY.md + memory/**), never session logs or agent sqlite -- those are
# not the obligation Z01 protects and copying them is not required.
def _obligation_scope(path, rel):
    parts = [p for p in str(rel).replace("\\", "/").split("/") if p]
    if not parts or parts[-1] == RETIRED_STAMP_NAME:
        return False
    return parts[-1] == "MEMORY.md" or "memory" in parts[:-1]


def _retired_obligation_files(folder):
    """Z01 B1: [(rel, bytes, sha256, mode, type)] for one archived folder.

    Learned-memory scope only (MEMORY.md + memory/**). An inner symlink is
    recorded as its own typed row (target kept) so a link back into the
    archive can never read as a copy.
    """
    folder = Path(folder)
    rows = []
    for path in sorted(folder.rglob("*")):
        rel = str(path.relative_to(folder))
        if not _obligation_scope(path, rel):
            continue
        if path.is_symlink():
            try:
                target = os.readlink(str(path))
            except OSError:
                target = ""
            rows.append({"rel": rel, "type": "symlink", "target": target})
            continue
        if not path.is_file():
            continue
        try:
            digest = _sha(path)
            size = path.stat().st_size
            mode = path.stat().st_mode & 0o7777
        except OSError:
            rows.append({"rel": rel, "type": "unreadable"})
            continue
        rows.append({"rel": rel, "type": "file", "bytes": size,
                     "sha256": digest, "mode": mode})
    return rows


def _freeze_obligation(box, folder, name, prev_row=None, legacy=False, head_id=None, agent_id=None):
    """Z01 B1: the immutable inventory row for one archived folder.

    Frozen on first observation (owner, company, relative path, bytes,
    digest, type, access scope, intended head) and never rewritten: the
    first inventory is the loss evidence, so a later run with less on disk
    cannot replace it with an empty current inventory. A folder archived
    before this inventory existed is recorded as *legacy* and can never be
    deleted (B3: missing evidence means hold).
    """
    if isinstance(prev_row, dict) and prev_row.get("files") is not None:
        return prev_row
    head = str(head_id or "")
    if not head:
        try:
            head = str(_head_id_for_retired(box, agent_id or name) or "")
        except Exception:  # noqa: BLE001 - no head is a real state, not an error
            head = ""
    state = {}
    try:
        state = box.st()
    except Exception:  # noqa: BLE001
        state = {}
    try:
        st = Path(folder).stat()
    except OSError:
        st = None
    mode = 0o600 if st is None else st.st_mode & 0o7777
    _files = _retired_obligation_files(folder)
    row = {
        "version": 1,
        "id": str(name),
        "owner": str(name),
        "company": str(state.get("companySlug") or state.get("clientSlug") or ""),
        "intended_head": head,
        "access_scope": mode,
        "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "retention_seconds": RETIRED_RETENTION_SECONDS,
        "folder": str(folder),
        "agent_id": str(agent_id or name),
        "files": _files,
        "inventory_digest": hashlib.sha256(
            "".join((f.get("sha256") or "") for f in _files).encode()).hexdigest(),
        "legacy": bool(legacy),
    }
    if legacy:
        row["state"] = ObligationUnresolved
        row["held_reason"] = "legacy archive: no pre-move inventory"
    else:
        row["state"] = "archive"
    return row


def _persist_obligation(box, name, row):
    """Write one freshly frozen obligation row; a frozen row is never replaced."""
    prev = _json(Path(box.retired_receipt))
    rows = prev.get(RETIRED_OBLIGATIONS_KEY)
    rows = dict(rows) if isinstance(rows, dict) else {}
    if isinstance(rows.get(str(name)), dict) and rows[str(name)].get("files") is not None:
        return rows[str(name)]
    rows[str(name)] = row
    prev[RETIRED_OBLIGATIONS_KEY] = rows
    prev["version"] = 1
    prev.setdefault("stamp", row.get("frozen_at"))
    _write_json(Path(box.retired_receipt), prev, sort_keys=True)
    return row


def _drop_obligation(box, agent_id, archived_to=None):
    """A4: a folder restored from agents-retired/ is no longer an archive
    obligation. Drop the row keyed by its agent_id (and by the archive folder
    name when given). Returns the dropped keys."""
    path = Path(box.retired_receipt)
    prev = _json(path)
    rows = prev.get(RETIRED_OBLIGATIONS_KEY)
    if not isinstance(rows, dict):
        return []
    wanted = {str(agent_id or "")}
    if archived_to:
        wanted.add(Path(str(archived_to)).name)
    drop = sorted(k for k, v in rows.items()
                  if k in wanted or str(k) == str(agent_id or "")
                  or (isinstance(v, dict) and str(v.get("agent_id") or "") == str(agent_id or "")))
    if not drop:
        return []
    for k in drop:
        rows.pop(k, None)
    prev[RETIRED_OBLIGATIONS_KEY] = rows
    prev["version"] = 1
    prev["obligations_dropped"] = list(prev.get("obligations_dropped") or []) + [
        {"name": k, "reason": "restored by rollback", "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        for k in drop]
    _write_json(path, prev, sort_keys=True)
    return drop


def _record_obligation(box, folder, name, prev_row=None, legacy=False):
    """Freeze (once) and persist one obligation row. First inventory wins."""
    return _persist_obligation(
        box, name, _freeze_obligation(box, folder, name, prev_row=prev_row, legacy=legacy))



def _surviving_copy(box, row, digest):
    """Z01 B2: a distinct surviving file for *digest* outside the archive.

    Scope is the intended head's own trees (its workspace and its P5 carry
    home). The orphan carry store, agents-retired/ itself and any symlink
    that resolves into the archive never count: those stay outstanding.
    Returns {$path, head, sha256} or None.
    """
    head = str((row or {}).get("intended_head") or "")
    if not head:
        return None
    try:
        roots = [_head_workspace(box, head, tree=True), _carry_home(box, head)]
    except Exception:  # noqa: BLE001
        return None
    try:
        retired_real = (Path(box.root) / "agents-retired").resolve()
    except OSError:
        return None
    orphan = (Path(box.root) / "workspace" / "memory" / "r1-carry" / "orphan")
    for base in roots:
        if base is None or not Path(base).is_dir():
            continue
        for path in Path(base).rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                real = path.resolve()
            except OSError:
                continue
            if real == retired_real or retired_real in real.parents:
                continue
            if real == orphan or orphan in real.parents:
                continue
            try:
                if _sha(real) != digest:
                    continue
            except OSError:
                continue
            return {"path": str(real), "head": head, "sha256": digest}
    return None


def _restore_proof(box, folder, digest):
    """Z01 B2: prove the archived bytes are still restorable (copy + hash).

    Copies one archived file to a temp name inside the box root, hashes the
    copy and compares it with the frozen digest. Nothing is left behind.
    """
    base = Path(box.root) / "workspace" / "memory" / "r1-carry"
    tmp = None
    for path in Path(folder).rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            if _sha(path) != digest:
                continue
        except OSError:
            continue
        try:
            base.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix=".restore-proof-", dir=str(base)))
            dst = tmp / path.name
            shutil.copyfile(str(path), str(dst))
            ok = _sha(dst) == digest
        except OSError:
            return None
        finally:
            if tmp is not None:
                shutil.rmtree(str(tmp), ignore_errors=True)
        return {"sha256": digest,
                "verified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "method": "copy-hash"} if ok else None
    return None


def _classify_obligation(box, folder, name, row, now):
    """Z01 B2/B3: archive -> durable_copy -> proven_restore, else unresolved.

    Rewrites only the evidence fields of the frozen row; the inventory
    (files/digests/head/company/frozen_at) is never touched.
    """
    row = dict(row)
    row["archive"] = {"present": Path(folder).is_dir(),
                      "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}
    files = [f for f in (row.get("files") or []) if f.get("type") == "file"]
    typed_blockers = [f for f in (row.get("files") or []) if f.get("type") != "file"]
    copies, missing = {}, []
    for f in files:
        digest = f.get("sha256")
        hit = _surviving_copy(box, row, digest) if digest else None
        # Original proof: the archived bytes still hash to the frozen digest.
        try:
            live = _sha(Path(folder) / f["rel"])
        except (OSError, KeyError):
            live = ""
        if live != digest:
            missing.append("%s: archive-bytes-changed" % f.get("rel"))
            continue
        if hit is None:
            missing.append("%s: no-surviving-copy" % f.get("rel"))
            continue
        copies[digest] = hit
    row["copies"] = copies
    if typed_blockers:
        row["state"] = ObligationUnresolved
        row["held_reason"] = "non-file entries in archive (%d)" % len(typed_blockers)
        return row
    if not files:
        # B3: nothing in scope was frozen, so nothing proves the bytes about
        # to be removed. Keep them and name the reason.
        row["state"] = ObligationUnresolved
        row["held_reason"] = "no in-scope memory in frozen inventory"
        return row
    if missing:
        row["state"] = ObligationUnresolved
        row["held_reason"] = "; ".join(missing[:3])
        return row
    row["state"] = "durable_copy"
    restores, failed = [], []
    for f in files:
        proof = _restore_proof(box, folder, f["sha256"])
        if proof is None:
            failed.append(f.get("rel"))
        else:
            restores.append(proof)
    row["restores"] = restores
    if failed:
        row["state"] = ObligationUnresolved
        row["held_reason"] = "restore unproven: %s" % ", ".join(str(x) for x in failed[:3])
        return row
    row["state"] = "proven_restore"
    row["held_reason"] = ""
    return row


def _memory_uncarried(box):
    """Ids of retired folders whose memory is not yet in their head's MEMORY.md."""
    if repair is None:
        return []
    cfg = box.maybe_cfg() or {}
    try:
        # Only folders that CAN be carried count: a non-shipped id has no head and
        # an operator retirement (retire-receipt.json) is never folded, so counting
        # them kept repair-due at "yes" forever. The sweep gate stays strict.
        tbl = repair.table()
        return [aid for aid, folder in repair.retired_sources(box.root, cfg, None).items()
                if repair._head_for(aid, tbl) and not (Path(folder) / "retire-receipt.json").is_file()
                and not repair.memory_carried(box.root, cfg, aid, folder, tbl)]
    except Exception:  # noqa: BLE001 - unreadable: say nothing is proven carried
        return ["unreadable"]


_SWEEP_OK = False  # set only by do_convert once every proof passed in this run


def _receipt_allows_sweep(box, receipt):
    """The retention sweep never runs on a failed or partial conversion.

    It needs the marker (phase added or retired) and a receipt that is not
    refused or marked incomplete. Anything else keeps every archived folder.
    """
    try:
        state = box.st()
        rc = receipt if isinstance(receipt, dict) else box.rc()
    except Exception:  # noqa: BLE001
        return False
    if "refused" in rc:
        return False
    if _SWEEP_OK:
        return True
    if state.get(MARKER_KEY) != MARKER or str(state.get(PHASE_KEY) or "") not in ("added", "retired"):
        return False
    return rc.get("completed") is not False


def _pending_retention_sweep(box):
    """Read-only: [(id, epoch, age_seconds)] for agents-retired/ folders
    whose valid .moved-at stamp is >60 days old AND whose frozen obligation is
    already resolved or still 'archive' (unclassified; the converter
    classifies it at the sweep boundary). Containment is rechecked in
    _sweep_retired_folders before any delete; this only sizes the work so
    consolidated_now / do_check can report it (never deletes, never writes).
    A held folder (legacy, no copy, no restore) is outstanding, not work:
    it must not keep a box non-consolidated forever."""
    base = Path(box.agents_retired)
    try:
        entries = sorted(base.iterdir(), key=lambda q: q.name)
    except OSError:
        return []
    now = time.time()
    obligations = _json(Path(box.retired_receipt)).get(RETIRED_OBLIGATIONS_KEY) or {}
    due = []
    for path in entries:
        if path.is_symlink() or not path.is_dir():
            continue
        epoch, _text, _why = _retired_stamp_epoch(path)
        if epoch is None:
            continue
        age = now - epoch
        if age <= RETIRED_RETENTION_SECONDS:
            continue
        row = obligations.get(path.name) if isinstance(obligations, dict) else None
        if not (isinstance(row, dict) and row.get("files") is not None):
            continue  # legacy: no evidence, held, not work
        if str(row.get("state") or "") in OBLIGATION_RESOLVED_STATES + ("archive",):
            due.append((path.name, epoch, age))
    return due


def _sweep_failed(box, action, detail):
    # W3: merge into the existing receipt, never replace it. The old 4-key
    # rewrite dropped moved_this_run/sweep/migrated_carry/...; the sweep
    # re-read then rebuilt cumulative moved from the wiped file and lost
    # the certificate. Update-in-place by identity (action+detail+second).
    prev = _json(Path(box.retired_receipt))
    rows = list(prev.get("sweep_failed") or []) if isinstance(prev.get("sweep_failed"), list) else []
    row = {"stamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "action": action, "detail": str(detail)[:500]}
    if row not in rows:
        rows.append(row)
    prev["version"] = 1
    prev["sweep_failed"] = rows[-50:]
    _write_json(Path(box.retired_receipt), prev, sort_keys=True)


def _dedupe_rows(rows, key):
    """First-wins dedupe by identity key; non-dict/blank-key rows kept once."""
    seen, out = set(), []
    for r in rows or []:
        k = key(r) if isinstance(r, dict) else None
        if k:
            if k in seen:
                continue
            seen.add(k)
        out.append(r)
    return out


def _sweep_lock(box):
    """The existing receipt lock; a missing sibling degrades to no lock."""
    if workforce_state is not None and hasattr(workforce_state, "lock"):
        return workforce_state.lock(Path(box.retired_receipt))
    class _NoLock:
        def __enter__(self):
            return None

        def __exit__(self, *exc):
            return False
    return _NoLock()


def _obligation_ready_to_sweep(box, folder, aid, now, prev_row=None):
    """Z01 B3: the delete boundary. Re-read obligation and destination under
    the existing lock and demand original proof + verified copy + retrieval
    and restore evidence + elapsed retention. Anything less keeps the bytes.
    Returns (ok, reason, row)."""
    with _sweep_lock(box):
        on_disk = _json(Path(box.retired_receipt)).get(RETIRED_OBLIGATIONS_KEY) or {}
        row = on_disk.get(aid) if isinstance(on_disk, dict) else None
        legacy = not (isinstance(row, dict) and row.get("files") is not None)
        row = _record_obligation(box, folder, aid, prev_row=row, legacy=legacy)
        if row.get("legacy"):
            return False, "legacy archive: no pre-move inventory", row
        epoch, _text, _why = _retired_stamp_epoch(folder)
        if epoch is None or (now - epoch) <= max(
                int(row.get("retention_seconds") or 0), RETIRED_RETENTION_SECONDS):
            return False, "retention not elapsed", row
        if not Path(folder).is_dir() or Path(folder).is_symlink():
            return False, "destination unreadable at delete boundary", row
        if repair is not None and not repair.memory_carried(box.root, box.maybe_cfg() or {}, aid, folder):
            return False, "memory not carried into the head's MEMORY.md", row
        row = _classify_obligation(box, folder, aid, row, now)
        rows = _json(Path(box.retired_receipt)).get(RETIRED_OBLIGATIONS_KEY) or {}
        if isinstance(rows, dict):
            rows[aid] = row
            prev = _json(Path(box.retired_receipt))
            prev[RETIRED_OBLIGATIONS_KEY] = rows
            prev["version"] = 1
            _write_json(Path(box.retired_receipt), prev, sort_keys=True)
        if row.get("state") != "proven_restore":
            return False, str(row.get("held_reason") or "obligation unresolved"), row
        return True, "", row


def _sweep_retired_folders(box, receipt=None, now=None):
    """R1 retention sweep: delete agents-retired/<id> folders whose valid
    .moved-at stamp is >60 days old AND whose Z01 obligation is resolved.
    Called on --apply runs only (convert / add / retire success paths and
    the consolidated no-op path), never on check/status/rollback.

    Hard scope (all must hold, checked per folder immediately before the
    delete): entry is a real directory (never a symlink) directly inside
    <root>/agents-retired; realpath containment holds for both the base
    and the candidate (symlink escape refused); .moved-at present and
    parseable; age > 60 days; the frozen inventory (B1) resolves to a distinct
    surviving copy plus a proven restore (B2), re-checked under the lock
    (B3). No stamp -> keep forever. Malformed -> keep + warn. Age <=60 days ->
    keep. A folder archived before the inventory existed -> hold. An
    explicit operator retirement (retire-receipt.json, or a protected id)
    is never swept. Nothing outside agents-retired/ is touched; agents/
    live folders are never swept. Returns the deleted records
    [{id, stamp, age_seconds}] and mirrors them into the certificate
    receipt (sweep section, cumulative) + this run's receipt rows."""
    base = Path(box.agents_retired)
    now = float(time.time()) if now is None else float(now)
    deleted, kept, warnings = [], [], []
    if not _receipt_allows_sweep(box, receipt):
        print("%s retention sweep skipped: the conversion is not complete" % P)
        return deleted
    if repair is not None:
        # Carry first: a folder whose memory is not in its head's MEMORY.md is
        # never deleted (the gate below re-checks it per folder).
        try:
            repair.carry_memories(box.root, box.maybe_cfg() or {}, box.st(), receipt)
        except Exception as exc:  # noqa: BLE001
            print("%s retention sweep carry failed: %s" % (P, exc))
    try:
        entries = sorted(base.iterdir(), key=lambda q: q.name)
    except OSError:
        entries = []
    # ponytail: base realpath needs the base to exist; a missing base is
    # simply nothing to sweep (no mkdir here -- check runs stay clean).
    try:
        base_real = base.resolve()
        base_real_ok = base.is_dir() and not base.is_symlink() \
            and str(base_real) == str(Path(box.root).resolve() / "agents-retired")
    except OSError:
        base_real_ok = False
    for path in entries:
        aid = path.name
        if path.is_symlink():
            warnings.append({"id": aid, "reason": "symlink-kept"})
            print("%s retention sweep kept symlink in agents-retired/: %s" % (P, aid))
            continue
        if not path.is_dir():
            continue
        if not base_real_ok:
            warnings.append({"id": aid, "reason": "base-containment-unverified"})
            print("%s retention sweep kept %s: agents-retired containment unverified" % (P, aid))
            continue
        try:
            cand_real = path.resolve()
        except OSError:
            warnings.append({"id": aid, "reason": "resolve-failed"})
            continue
        if cand_real.parent != base_real or cand_real.name != aid:
            warnings.append({"id": aid, "reason": "containment-refused"})
            print("%s retention sweep refused (outside agents-retired): %s" % (P, aid))
            continue
        epoch, stamp_text, why = _retired_stamp_epoch(path)
        if epoch is None:
            if why == "malformed":
                warnings.append({"id": aid, "reason": "malformed-stamp", "stamp": stamp_text})
                print("%s retention sweep kept %s: malformed .moved-at stamp %r"
                      % (P, aid, stamp_text))
            else:
                kept.append({"id": aid, "reason": why or "no-stamp"})
            continue
        age = now - epoch
        if age <= RETIRED_RETENTION_SECONDS:
            kept.append({"id": aid, "reason": "within-retention", "age_seconds": int(age)})
            continue
        # Z01 B3: explicit operator retirements are never swept by the
        # converter, whatever their stamp says.
        if str(aid).lower() in _protected_folder_ids(box) \
                or (path / "retire-receipt.json").is_file():
            kept.append({"id": aid, "reason": "operator-retirement"})
            print("%s retention sweep kept operator retirement: %s" % (P, aid))
            continue
        ok, why, _row = _obligation_ready_to_sweep(box, path, aid, now)
        if not ok:
            kept.append({"id": aid, "reason": "obligation-unresolved", "detail": why})
            print("%s retention sweep kept %s: %s" % (P, aid, why))
            continue
        # Item 6: archive the ENTIRE folder + prove (hash manifest/reopen)
        # BEFORE deleting anything. Proof-fail keeps the folder intact.
        _arch_dir, _arch = _whole_folder_archive(box, path, aid)
        if _arch_dir is None:
            kept.append({"id": aid, "reason": "whole-folder-archive-failed", "detail": _arch})
            print("%s retention sweep kept %s: %s" % (P, aid, _arch))
            _sweep_failed(box, "whole-folder-archive-failed", "%s: %s" % (aid, _arch))
            continue
        try:
            shutil.rmtree(str(path))
        except OSError as exc:
            warnings.append({"id": aid, "reason": "delete-failed", "detail": str(exc)})
            print("%s retention sweep delete FAILED for %s: %s" % (P, aid, exc))
            _sweep_failed(box, "delete-failed", "%s: %s" % (aid, exc))
            continue
        stamp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))
        deleted.append({"id": aid, "stamp": stamp_iso,
                        "moved_epoch": int(epoch), "age_seconds": int(age),
                        "whole_folder_archive": str(_arch_dir),
                        "archive_file_count": _arch.get("file_count"),
                        "archive_digest": _arch.get("manifest_digest")})
        print("%s retention sweep deleted agents-retired/%s (stamp %s, age %ds, "
              "whole-folder archive %s files=%s digest=%s)"
              % (P, aid, stamp_iso, int(age), _arch_dir,
                 _arch.get("file_count"), (_arch.get("manifest_digest") or "")[:16]))
    # Certificate receipt: cumulative sweep + this run, cumulative moved
    # minus deleted folders (a swept folder is gone; --unarchive must not
    # resurrect it). Written even on a no-op sweep run when entries exist,
    # so the record survives; identical content is a no-op write.
    if entries or deleted:
        prev = _json(Path(box.retired_receipt))
        gone = {d["id"] for d in deleted}
        cum_moved = _dedupe_rows(
            [r for r in (prev.get("moved") or [])
             if isinstance(r, dict) and r.get("id") and str(r.get("id")) not in gone
             and Path(str(r.get("to") or "")).is_dir()],
            lambda r: str(r.get("id")))
        prev_sweep = prev.get("sweep") if isinstance(prev.get("sweep"), dict) else {}
        cum_deleted = [d for d in (prev_sweep.get("deleted") or []) if isinstance(d, dict)]
        have = {str(d.get("id")) for d in cum_deleted}
        cum_deleted += [d for d in deleted if d["id"] not in have]
        sweep_rec = {"deleted": cum_deleted, "deleted_this_run": deleted,
                     "kept_this_run": kept, "warnings_this_run": warnings,
                     "retention_seconds": RETIRED_RETENTION_SECONDS,
                     "swept_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}
        prev[RETIRED_OBLIGATIONS_KEY] = prev.get(RETIRED_OBLIGATIONS_KEY) or {}
        _write_json(Path(box.retired_receipt), {
            "version": 1,
            "stamp": prev.get("stamp") or sweep_rec["swept_at"],
            "moved": cum_moved,
            "moved_this_run": prev.get("moved_this_run") or [],
            "removed_dangling_symlinks": prev.get("removed_dangling_symlinks") or [],
            "removed_dangling_symlinks_this_run": prev.get("removed_dangling_symlinks_this_run") or [],
            "migrated_carry": prev.get("migrated_carry") or [],
            "migrated_carry_this_run": prev.get("migrated_carry_this_run") or [],
            "left_unshaped": prev.get("left_unshaped") or [],
            "sweep": sweep_rec,
            "sweep_failed": prev.get("sweep_failed") or [],
            RETIRED_OBLIGATIONS_KEY: prev.get(RETIRED_OBLIGATIONS_KEY) or {},
            "undo": prev.get("undo") or ("python3 core-company-convert.py --root %s "
                                          "--unarchive-retired-folders" % box.root),
            "note": prev.get("note") or ("Folder moves only; ids were already off "
                                          "the roster. Undo moves folders back; "
                                          "it does not restore config entries "
                                          "(use --rollback for entries/bindings/jobs).")},
            sort_keys=True)
        if isinstance(receipt, dict) and deleted:
            receipt["retention_swept"] = sweep_rec
    elif isinstance(receipt, dict) and deleted:
        receipt["retention_swept"] = {"deleted": deleted}
    return deleted


def _catchup_retired_folders(box, receipt=None):
    """One-time catch-up for already-converted boxes (R1).

    Scans agents/ against live roster; shaped non-roster folders: zero-loss
    carry, gateway-view scrub (.bak/.last-good + journal BEFORE any move),
    then whole-folder MOVE to agents-retired/<id>/. Dangling symlink
    agents/agents -> ~/.clawdbot (target absent) REMOVED (link only, named
    in receipt); live-target symlink left. Unshaped dirs left + named.
    Idempotent: second run moves 0. Raises Refused/Failed loud on refusal;
    no partial move for refused id. Runs the R1 retention sweep FIRST
    (folders stamped >60 days ago are deleted before any new move, so a
    same-id re-archive can never collide with a swept leftover with a
    suffix). Returns moved records."""
    _sweep_retired_folders(box, receipt)
    migrated_carry = _migrate_legacy_carry(box)
    pending = _pending_retired_folders(box, receipt)
    moved, left, removed_links, skipped = [], [], [], []
    protected = _protected_folder_ids(box)
    try:
        entries = sorted(Path(box.agents).iterdir(), key=lambda q: q.name)
    except OSError:
        entries = []
    pending_lower = {str(x).lower() for x in pending}
    for path in entries:
        if _folder_shaped(path):
            if path.name.lower() not in pending_lower:
                skipped.append(path.name)
            continue
        if path.name.lower() in protected:
            continue
        # dangling symlink: unlink link only when target absent, record it
        if path.is_symlink() and not path.exists():
            try:
                target = os.readlink(str(path))
            except OSError:
                target = ""
            path.unlink()
            removed_links.append({"link": str(path), "target": target,
                                  "note": "dangling symlink removed by R1 catch-up"})
            print("%s removed dangling symlink %s -> %s" % (P, path, target))
            continue
        left.append(path.name)
    if pending:
        _scrub_retired_from_backups(box, pending)
        _journal_clear(box, pending)
        for agent_id in pending:
            # per-id head from receipt row if present
            head = None
            src_receipt = receipt if isinstance(receipt, dict) else box.rc()
            for row in (src_receipt.get("retired") or []) if isinstance(src_receipt, dict) else ():
                if isinstance(row, dict) and str(row.get("id") or "") == agent_id:
                    head = str(row.get("head") or "") or None
                    break
            rec = _archive_agent_folder(box, agent_id, head_id=head, receipt=src_receipt)
            if rec:
                moved.append(rec)
                print("%s archived retired folder %s -> %s (%d carried)"
                      % (P, rec["from"], rec["to"], len(rec.get("carried") or ())))
        for name in skipped:
            print("%s left shaped folder in agents/ (not receipt-retired): %s"
                  % (P, name))
        for name in left:
            print("%s left non-agent folder in agents/: %s" % (P, name))
    if receipt is not None and moved:
        _annotate_archived(receipt, moved)
    _prev = _json(Path(box.retired_receipt))
    # Re-read AFTER the sweep above: swept folders are gone and must drop
    # out of the cumulative moved list (do not resurrect via undo).
    _cumulative = _dedupe_rows(
        [r for r in (_prev.get("moved") or [])
         if isinstance(r, dict) and r.get("id")
         and Path(str(r.get("to") or "")).is_dir()],
        lambda r: str(r.get("id")))
    _sweep_prev = _prev.get("sweep") if isinstance(_prev.get("sweep"), dict) else {}
    _known = {str(r.get("id")) for r in _cumulative}
    _cumulative += [r for r in moved if str(r["id"]) not in _known]
    _prev_links = _prev.get("removed_dangling_symlinks") or []
    stamp = moved[0]["stamp"] if moved else (
        _prev.get("stamp")
        or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    _cert = {
        "version": 1, "stamp": stamp, "moved": _cumulative,
        "moved_this_run": moved,
        "sweep": _sweep_prev or {"deleted": [], "deleted_this_run": [],
                                  "kept_this_run": [], "warnings_this_run": [],
                                  "retention_seconds": RETIRED_RETENTION_SECONDS},
        "sweep_failed": _prev.get("sweep_failed") or [],
        # Z01 B1: the frozen inventory is carried forward verbatim; a
        # catch-up rewrite must never drop the evidence it exists to keep.
        RETIRED_OBLIGATIONS_KEY: _prev.get(RETIRED_OBLIGATIONS_KEY) or {},
        "removed_dangling_symlinks": _dedupe_rows(
            list(_prev_links) + removed_links,
            lambda r: (str(r.get("link") or ""), str(r.get("target") or ""))),
        "removed_dangling_symlinks_this_run": removed_links,
        "migrated_carry": _dedupe_rows(
            list(_prev.get("migrated_carry") or []) + migrated_carry,
            lambda r: (str(r.get("src") or ""), str(r.get("dst") or ""),
                       str(r.get("sha256") or ""))),
        "migrated_carry_this_run": migrated_carry,
        "left_unshaped": left,
        "left_shaped_not_retired": skipped,
        "undo": "python3 core-company-convert.py --root %s "
                "--unarchive-retired-folders" % box.root,
        "note": "Folder moves only; ids were already off the roster. Undo "
                "moves folders back; it does not restore config entries "
                "(use --rollback for entries/bindings/jobs). Dangling "
                "symlink removal is link-only and not undone by "
                "--unarchive-retired-folders."}
    if not moved and not migrated_carry and not _prev.get("moved") and not _sweep_prev.get("deleted") \
            and not _prev.get("removed_dangling_symlinks") and not removed_links \
            and not left and not _prev.get("sweep_failed") and not _prev.get("migrated_carry"):
        # Stamp-on-change only: a no-op run on a box with no R1 state yet
        # must not mint an empty certificate (keeps no-op reruns clean).
        return moved
    _write_json(Path(box.retired_receipt), _cert, sort_keys=True)
    return moved

def do_unarchive_retired(box):
    """One-command undo for R1 folder moves: folders back, config untouched."""
    records = list(_json(Path(box.retired_receipt)).get("moved") or [])
    known = {str(r.get("id")) for r in records if isinstance(r, dict)}
    for row in box.rc().get("retired") or []:
        if isinstance(row, dict) and row.get("archived_to") \
                and str(row.get("id")) not in known:
            records.append({"id": row.get("id"), "from": row.get("archived_from"),
                            "to": row.get("archived_to")})
    restored = []
    for rec in records:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        _aid = str(rec["id"])
        if (Path(box.agents_retired) / _aid).exists() is False \
                and not Path(str(rec.get("to") or "")).is_dir():
            continue  # swept (or never archived): nothing to restore
        if _restore_archived_folder(box, _aid, rec.get("to")):
            restored.append(str(rec["id"]))
    for agent_id in restored:
        print("%s restored folder agents/%s from agents-retired/"
              % (P, agent_id))
    if restored:
        print("%s note: config entries were NOT restored; "
              "--rollback restores entries, bindings and jobs" % P)
    return _emit(box, "work", reason="retired folders restored: %d; "
                 "config entries unchanged (use --rollback)" % len(restored))


def _repair_retiring_for_live(box):
    """Clear journal rows for agents the plan keeps configured.

    A row for a RECORDED retired+done id whose config entry survives is a
    finished retirement whose config removal never landed: finish it by
    removing the config entry (via _config_write) in the same step, then
    clearing the row. A row for any other live id (kept heads dept-* in
    KEPT_THREE/desk/CEO, custom agents) is stale: clear row only.
    ponytail: receipt done-retired is the only authority for "finished";
    an agent with no such record is treated live, never deleted blind.
    """
    conflicts, _all = _journal_ids(box)
    if not conflicts:
        return [], []
    receipt = box.rc()
    done = {str(r.get("id") or "").lower() for r in (receipt.get("retired") or [])
            if isinstance(r, dict) and r.get("done") and r.get("id")}
    finish = [a for a in conflicts if a in done]
    clear_only = [a for a in conflicts if a not in done]
    removed = []
    if finish:
        def strip(cfg, ids=finish):
            for agent_id in ids:
                _del_entry(cfg, agent_id)
            return True
        _config_write(box, strip)
        # G4: same step -- restorable copies must not resurrect them either.
        _scrub_retired_from_backups(box, finish)
        removed = list(finish)
    cleared = _journal_clear(box, conflicts)
    return removed, cleared


def _wait_gateway_readable():
    """Poll ``agents list`` until readable or GATEWAY_WAIT_SECONDS elapses.

    G5 (roll-4 item 5): the second converter call in a run hit a gateway
    mid-restart (``OpenClaw took too long to respond``) and failed the fold
    at once. C11: readiness (health OR list) is waited for FIRST, so the
    list poll never starts during a restart window; the poll itself is
    the G5 bounded wait. Returns (agents_map_or_None, detail). None after
    the full bounded wait means honestly unreadable — callers fail named,
    never fold blind on a guess.
    """
    ready, _why = _wait_gateway_ready()
    if not ready:
        return None, "gateway list unreadable"
    deadline = time.monotonic() + GATEWAY_WAIT_SECONDS
    last = "gateway list unreadable"
    while True:
        agents = _gateway_agents()
        if agents is not None:
            return agents, ""
        if time.monotonic() >= deadline:
            return None, last
        time.sleep(min(GATEWAY_WAIT_INTERVAL,
                       max(deadline - time.monotonic(), 0.0)))


def gateway_delete(agent_id):
    """Remove one agent from the roster, never its files.

    ``agents.delete`` with ``deleteFiles: false`` keeps the agent's workspace,
    agentDir, memory and history on disk (check A4 reads them). The
    ``openclaw agents delete`` subcommand is deliberately NOT a fallback: its
    own source sends ``deleteFiles: true`` and prunes the folder, which the
    rules forbid. Its presence is used only as proof that the method exists.

    OpenClaw 2026.12.5 registers the gateway method but does not print it in
    ``gateway call --help``; that is why the proof reads the subcommand too.

    Canary problem 3: on a loaded box the gateway needs ~30s to answer, so the
    CLI call times out while the delete still completes server-side. A failed
    or timed-out call is therefore PENDING, not failed: poll ``agents list``
    for up to ``DELETE_POLL_SECONDS``. Gone from the list (or from the config
    roster, which the gateway rewrites on delete) proves the delete. Only a
    full poll budget with the id still present returns ``(False, ...)``.

    U25: when the call TIMED OUT the delete may still be running, so that
    case returns ``(None, ...)``: unknown, neither deleted nor refused.
    """
    exe = _openclaw()
    if not exe:
        return False, "openclaw-unavailable"
    # The real gateway schema is closedObject({agentId, deleteFiles?}) and
    # defaults deleteFiles to TRUE; "id" is rejected and files would be
    # purged. Always send agentId and deleteFiles:false (files are kept).
    code, out = _run([exe, "gateway", "call", "agents.delete", "--params",
                      json.dumps({"agentId": agent_id, "deleteFiles": False})],
                     timeout=DELETE_TIMEOUT_SECONDS)
    if code == 0:
        return True, (out or "agents.delete")[-300:]
    detail = (out or "agents.delete")[-300:]
    in_flight = delete_in_flight(out)
    not_gone = None if in_flight else False
    # G5: a mid-restart gateway burns the whole DELETE_POLL budget on
    # unreadable reads (each list call can take 30s). Wait bounded for
    # readability first; an unreadable-after-timeout fails honestly named.
    agents, wait_why = _wait_gateway_readable()
    if agents is None:
        return not_gone, "gateway list unreadable after %ds wait; last error: %s" % (
            int(GATEWAY_WAIT_SECONDS), detail)
    if agent_id not in agents:
        return True, "delete confirmed by agents list after %s" % detail
    deadline = time.monotonic() + (DELETE_POLL_SECONDS if in_flight else DELETE_REFUSED_POLL_SECONDS)
    last = "still on the gateway list; last error: %s" % detail
    while True:
        # C11: relist after the failed/timed-out delete (a restart point:
        # the delete may have landed while the gateway restarted). Wait
        # for readiness first; a still-unready gateway stays pending
        # inside the delete-poll budget, never a blind confirm.
        ready, _why = _wait_gateway_ready()
        agents = _gateway_agents() if ready else None
        if agents is not None:
            if agent_id not in agents:
                return True, "delete confirmed by agents list after %s" % detail
            last = "still on the gateway list; last error: %s" % detail
        else:
            last = "gateway list unreadable; last error: %s" % detail
        if time.monotonic() >= deadline:
            return not_gone, last
        time.sleep(min(DELETE_POLL_INTERVAL,
                       max(deadline - time.monotonic(), 0.0)))


def _gateway_agents():
    """{id: entry} from the gateway's own list, or None when it cannot be read."""
    exe = _openclaw()
    if not exe:
        return None
    code, out = _run([exe, "agents", "list", "--json"], timeout=60)
    if code != 0:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        # The CLI can print plugin notices on stdout before the JSON body.
        data = None
        for start in (i for i, ch in enumerate(out) if ch in "[{"):
            try:
                data = json.JSONDecoder().raw_decode(out[start:])[0]
                break
            except ValueError:
                continue
        if data is None:
            return None
    rows = data.get("agents") if isinstance(data, dict) else data
    if isinstance(rows, dict):
        return {str(k): v for k, v in rows.items() if isinstance(v, dict)}
    if not isinstance(rows, list):
        return None
    out_map = {}
    for row in rows:
        if isinstance(row, dict):
            agent_id = str(row.get("id") or row.get("agentId") or "")
            if agent_id:
                out_map[agent_id] = row
        elif isinstance(row, str) and row:
            out_map[row] = {}
    return out_map


# ─── settings safety helpers (items 5, 6, 10) ──────────────────────────────
def _table():
    try:
        data = json.loads((HERE.parent / "department-groups.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"departments": {}, "aliases": {}}
    return data if isinstance(data, dict) else {"departments": {}, "aliases": {}}


def _head_for(name, table=None):
    """The department head a shipped specialty folds into (one resolver).

    Calls core_roster.resolve_ours so the planner, the converter and the
    Command Center reconcile can never disagree (Fable Dec 21 E2)."""
    table = table if table is not None else _table()
    if roster is not None and hasattr(roster, "resolve_ours"):
        info = roster.resolve_ours(name, table)
        if info["kind"] == "junk":
            return GENERAL_ID
        if info["kind"] == "old" and info.get("group"):
            group = info["group"]
            if group == "general":
                return GENERAL_ID
            dept = (table.get("departments") or {}).get(group) or {}
            return str(dept.get("agent") or "dept-%s" % group)
        if info["kind"] == "standard":
            detail = roster.department_for_specialty(info["name"], table)
            if detail:
                return str(detail[1].get("agent") or "dept-%s" % detail[0])
            return None
        return None
    name = str(name or "").lower()
    for dept_id, dept in sorted((table.get("departments") or {}).items()):
        for key in SHIPPED_LISTS:
            if name in {str(x).lower() for x in (dept.get(key) or ())}:
                return str(dept.get("agent") or "dept-%s" % dept_id)
        if name == str(dept_id).lower():
            return str(dept.get("agent") or "dept-%s" % dept_id)
    for alias, target in (table.get("aliases") or {}).items():
        if str(alias).lower() == name:
            return _head_for(target, table)
    return None


def _cron_cli_jobs(box=None):
    """(jobs, ok): the CLI's own pages only, before the state-store merge (Z06 B1)."""
    exe = _openclaw()
    if not exe:
        return [], False
    env = _cron_env(box)
    full = _cron_full_visibility_flag(exe, env)
    flags = full.split() if full else []
    jobs, seen, offset, page = [], set(), 0, 0
    ok = True
    while page < 200 and ok:
        argv = [exe, "cron", "list", "--json"] + flags
        if offset:
            argv += ["--offset", str(offset)]
        # page 0 has no --offset: the installed build's first page is the default.
        code, out = _run(argv, timeout=30, env_extra=env)
        if code != 0:
            ok = False
            break
        try:
            data = json.loads(out)
        except ValueError:
            ok = False
            break
        rows = data.get("jobs") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            ok = False
            break
        keys = [_job_key(j) for j in rows if isinstance(j, dict)]
        if any(not k or k in seen for k in keys):
            ok = False  # duplicate id: two pages disagree about the store
            break
        seen.update(keys)
        jobs += [j for j in rows if isinstance(j, dict)]
        more = isinstance(data, dict) and data.get("hasMore") is True
        nxt = data.get("nextOffset") if isinstance(data, dict) else None
        if not more:
            break
        if not isinstance(nxt, int) or nxt <= offset:
            ok = False  # hasMore with a missing/repeated cursor
            break
        offset, page = nxt, page + 1
    return jobs, ok

def _cron_list(box=None):
    """(jobs, ok). ``ok`` False when the list cannot be read whole (item 6, Z06 B1).

    F5: the CLI is pointed at the box being converted (``_cron_env``), and
    when the CLI still cannot read its store the jobs are read from the
    state DB under the box root (``_cron_jobs_from_db``) — the /data store
    the gateway itself uses. Either source readable is a read; neither is
    ``scheduled jobs unread``.

    Z06 B1: the CLI is asked for the installed build's own full-visibility
    switch (``cron list --all`` and its siblings, feature-detected from
    ``--help``) so disabled jobs are in the list, and every page is followed.
    A page that reports ``hasMore`` with a missing, repeated or non-advancing
    ``nextOffset``, a malformed page, a duplicate job id or any read error is
    an INCOMPLETE inventory — ``ok`` False, never a short list that reads as
    zero jobs and licenses a delete.
    """
    jobs, ok = _cron_cli_jobs(box)
    if ok:
        # A build whose CLI list is short (disabled or later-page jobs left out, no
        # switch to ask for them) is completed from the store, the authority for
        # which jobs exist: retire/retarget must see every job, never a partial read.
        store_jobs, store_ok = _cron_list_from_db(box)
        if store_ok:
            have = {_job_key(j) for j in jobs}
            jobs += [j for j in store_jobs if _job_key(j) not in have]
        return jobs, True
    return _cron_list_from_db(box)


def _cron_session_key_for(job, head_id):
    """The job's session key moved to the new agent: ``agent:<old>:<rest>`` -> ``agent:<new>:<rest>``.

    The gateway refuses an agent change that leaves the key on the old agent, so
    agent and session go in one edit. None when the job has no such key.
    """
    key = str(job.get("sessionKey") or job.get("session_key") or "")
    parts = key.split(":", 2)
    if len(parts) == 3 and parts[0] == "agent" and parts[1]:
        return "agent:%s:%s" % (head_id, parts[2])
    return None


def _cron_session_target_for(job, head_id):
    """The job's agent-scoped session target moved to the new agent, or None.

    ``session:agent:<old>:<rest>`` -> ``session:agent:<new>:<rest>``. The gateway
    resolves a job's session from ``sessionTarget`` before ``sessionKey``, so a
    target left on the old agent is refused ("session key belongs to <old>")
    even when the key moved. ``main`` follows the agent; ``isolated`` and
    ``current`` name no agent and stay as-is, so they return None here too.
    """
    target = str(job.get("sessionTarget") or "")
    if not target.startswith("session:"):
        return None
    moved = _cron_session_key_for({"sessionKey": target[len("session:"):]}, head_id)
    return "session:" + moved if moved else None


def _cron_session_agents(job):
    """The agents the job's session key and session target name (agent-scoped ones only)."""
    target = str(job.get("sessionTarget") or "")
    keys = [str(job.get("sessionKey") or job.get("session_key") or ""),
            target[len("session:"):] if target.startswith("session:") else ""]
    parts = [k.split(":", 2) for k in keys]
    return {p[1] for p in parts if len(p) == 3 and p[0] == "agent" and p[1]}


_CRON_ACCOUNT_REFUSALS = (
    "cannot use this automation's account",
    "cannot use this automation account",
    "inference account was replaced",
    "explicitly select an authorized account again",
)


def _job_enabled(job):
    """A job row's enabled bit (CLI and store shapes), or None when it carries none."""
    enabled = job.get("enabled") if isinstance(job, dict) else None
    if enabled is None:
        return None
    if isinstance(enabled, str):
        return enabled.strip().lower() not in ("", "0", "false", "no", "off")
    return bool(enabled)


def _cron_account_refusal(text):
    low = str(text or "").lower()
    return any(needle in low for needle in _CRON_ACCOUNT_REFUSALS)


def _cron_inference_binding(job):
    """(provider, model, profileId) of the job's own stored inference binding, or None.

    Read only: the binding carries an authorization id that is never copied or
    printed, and only the three values the gateway's --model flag needs return.
    """
    if not isinstance(job, dict):
        return None
    binding = job.get("inferenceBinding")
    if not isinstance(binding, dict):
        return None
    provider = str(binding.get("provider") or "").strip()
    model = str(binding.get("model") or "").strip()
    profile_id = str(binding.get("profileId") or "").strip()
    if provider and model and profile_id:
        return provider, model, profile_id
    return None


def _cron_payload_model(job):
    payload = job.get("payload") if isinstance(job, dict) and isinstance(job.get("payload"), dict) else {}
    return str(payload.get("model") or "").strip()


def _cron_model_core(model):
    """The model part of a payload model ref: ``provider/model@profile`` -> ``provider/model``."""
    text = str(model or "").strip()
    slash = text.rfind("/")
    at = text.find("@", slash + 1) if slash >= 0 else -1
    return text[:at].strip() if at > 0 else text


_CRON_PROFILE_CACHE = {}


def _cron_head_has_profile(head_id, profile_id, box=None):
    """True when the head's own auth store holds ``profile_id``; None when unreadable.

    ``openclaw models auth list --agent <head> --json`` is the CLI's own view of
    the head's profile store. A head with no such profile must not be sent a
    --model naming it (the gateway would refuse the same edit again).
    """
    exe = _openclaw()
    if not exe:
        return None
    env = _cron_env(box) if getattr(box, "root", None) is not None else _cron_env(None)
    key = (exe, env.get("OPENCLAW_STATE_DIR", ""), str(head_id))
    if key not in _CRON_PROFILE_CACHE:
        code, out = _run([exe, "models", "auth", "list", "--agent", str(head_id), "--json"],
                         timeout=30, env_extra=env)
        data = None
        if code == 0:
            try:
                data = json.loads(out[out.index("{"):]) if "{" in out else None
            except ValueError:
                data = None
        rows = data.get("profiles") if isinstance(data, dict) else None
        _CRON_PROFILE_CACHE[key] = ({str(r.get("id") or "") for r in rows if isinstance(r, dict)}
                                   if isinstance(rows, list) else None)
    ids = _CRON_PROFILE_CACHE[key]
    return None if ids is None else (profile_id in ids)


def _cron_repoint_gateway(job_id, head_id, box=None, job=None, info=None):
    """Re-point one job through the gateway (``openclaw cron edit``), agent and session together.

    The flags are the ones ``openclaw cron edit --help`` literally lists. The
    job's session key and agent-scoped session target move to the new agent in
    the same edit; a build that cannot pass one the job needs is not asked to
    edit at all (the job stays whole on the old agent). H1: a job whose session
    key is agent-scoped but whose target is empty/``main`` also
    passes ``--session session:<moved key>`` so the gateway resolves the moved
    key. An ``isolated``/``current`` target stays as-is: only the key moves,
    never a ``--session`` flag (a re-point must not turn ``isolated`` into
    ``session:<key>``; two disabled client jobs proved that).
    Enabled state and schedule are never passed, so they stay as they are.
    H2: a refusal naming the automation's stored account retries once with the
    job's OWN inferenceBinding as ``--model <provider>/<model>@<profileId>``
    (no model is chosen here), followed by ``--clear-model`` when the job had
    no payload model. When the head lacks that profile the edit is not retried:
    ``info["operator_question"]`` is filled and the refusal comes back. ``job``
    is the row the caller already holds (a second list can miss it); without it
    the job is looked up. There is no direct state-DB write: a refusal comes
    back as ``(False, <gateway error>)`` and the store is left alone, so the
    gateway's view and the store cannot split.
    """
    exe = _openclaw()
    if not exe:
        return False, "openclaw CLI not found"
    env = _cron_env(box)
    code, helptext = _run([exe, "cron", "edit", "--help"], timeout=30, env_extra=env)
    text = helptext or ""
    flag = next((c for c in ("--agent", "--agent-id") if c in text), None)
    if code != 0 or flag is None:
        return False, "installed build has no cron edit agent flag"
    argv = [exe, "cron", "edit", str(job_id), flag, str(head_id)]
    if job is None:
        jobs, _ok = _cron_list(box)
        job = next((j for j in jobs if _job_key(j) == str(job_id)), None)
    tokens = text.split()
    moved_key = _cron_session_key_for(job, head_id) if job else None
    moved_target = _cron_session_target_for(job, head_id) if job else None
    session_pairs = [("--session-key", moved_key), ("--session", moved_target)]
    job_target = str((job or {}).get("sessionTarget") or "")
    if moved_key and not moved_target and job_target not in ("isolated", "current"):
        # UNDETERMINED on 2026.12.16: whether the gateway refuses a moved key
        # when the target is empty/main. When the build offers --session, also
        # pass session:<moved key>; a build without the flag is asked
        # --session-key alone, as before. An isolated/current target names no
        # agent and must stay as-is: the key moves, --session is never passed.
        if any(t == "--session" or t.startswith("--session=") for t in tokens):
            session_pairs[1] = ("--session", "session:" + moved_key)
    for opt, value in session_pairs:
        if not value:
            continue
        if not any(t == opt or t.startswith(opt + "=") for t in tokens):
            return False, "installed build has no cron edit %s flag; job left on its agent" % opt
        argv += [opt, value]
    code, out = _run(argv, timeout=30, env_extra=env)
    if code == 0:
        return True, (out or "cron edit")[-200:]
    refusal = (out or "cron edit")[-200:]
    if not _cron_account_refusal(out):
        return False, refusal
    binding = _cron_inference_binding(job) if job else None
    if binding is None:
        return False, refusal
    provider, model, profile_id = binding
    has_profile = _cron_head_has_profile(head_id, profile_id, box)
    if has_profile is not True:
        name = str((job or {}).get("name") or job_id)
        q = ("operator question: job %s (%s) needs auth profile %s but head %s does not hold it; "
             "job left on its agent, agent held: %s"
             % (name, job_id, profile_id, head_id, refusal))
        if isinstance(info, dict):
            info["operator_question"] = q
        return False, q
    if not any(t == "--model" or t.startswith("--model=") for t in tokens):
        return False, "installed build has no cron edit --model flag; job left on its agent"
    before_model = _cron_payload_model(job)
    before_binding = job.get("inferenceBinding") if isinstance(job.get("inferenceBinding"), dict) else {}
    retry = argv + ["--model", "%s/%s@%s" % (provider, model, profile_id)]
    code, out = _run(retry, timeout=30, env_extra=env)
    if code != 0:
        return False, (out or "cron edit")[-200:]
    if not before_model:
        if not any(t == "--clear-model" or t.startswith("--clear-model=") for t in tokens):
            return False, "installed build has no cron edit --clear-model flag; job left on its agent"
        code, out = _run([exe, "cron", "edit", str(job_id), "--clear-model"],
                         timeout=30, env_extra=env)
        if code != 0:
            return False, (out or "cron edit --clear-model")[-200:]
    after = _cron_store_job(box, job_id)
    if after is None:
        after = next((j for j in _cron_list(box)[0] if _job_key(j) == str(job_id)), None)
    if after is None:
        return False, "scheduled job %s unreadable after the account retry" % job_id
    if _job_agent(after) != head_id:
        return False, "account retry did not prove the owner: %s" % job_id
    after_binding = after.get("inferenceBinding") if isinstance(after.get("inferenceBinding"), dict) else {}
    if str(after_binding.get("profileId") or "") != str(before_binding.get("profileId") or "") \
            or str(after_binding.get("provider") or "") != str(before_binding.get("provider") or ""):
        return False, "account retry changed the binding profile: %s" % job_id
    if _cron_model_core(_cron_payload_model(after)) != _cron_model_core(before_model):
        return False, "account retry changed the payload model: %s" % job_id
    return True, (out or "cron edit")[-200:]

def _cron_store_only(box, job_id):
    """True when the job is in the state cron store but absent from the CLI list."""
    if box is None or getattr(box, "root", None) is None:
        return False
    try:
        store_jobs, store_ok = _cron_list_from_db(box)
    except (OSError, TypeError):
        return False
    jid = str(job_id)
    if not store_ok or not any(_job_key(j) == jid for j in store_jobs):
        return False
    cli_jobs, cli_ok = _cron_cli_jobs(box)
    if not cli_ok:
        return True
    return not any(_job_key(j) == jid for j in cli_jobs)

def _cron_store_repoint(box, job_id, head_id, old_owner=""):
    """Re-point one store-only job in the state cron store (job_json + agent_id).

    Used only when the job sits in the state store and the CLI list never
    returns it, so the gateway edit cannot reach it. Every other field --
    enabled, schedule, payload/model, an isolated sessionTarget -- stays
    byte-identical; only owner fields and an agent-scoped session key/target move.
    """
    root = getattr(box, "root", None)
    jid = str(job_id)
    if root is None or not jid:
        return False, "no box root/state store for the job"
    import sqlite3
    saw_table = False
    for cand in _state_db_candidates(root):
        if not cand.is_file() or not cand.stat().st_size:
            continue
        try:
            con = sqlite3.connect(str(cand), timeout=30)
        except sqlite3.Error:
            continue
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(cron_jobs)")}
            if "job_json" not in cols:
                continue
            saw_table = True
            has_agent = "agent_id" in cols
            rows = con.execute("SELECT rowid, job_json%s FROM cron_jobs" % (
                ", agent_id" if has_agent else "")).fetchall()
            matched, updated, stale = False, 0, False
            for row in rows:
                rid, blob = row[0], row[1]
                try:
                    job = json.loads(blob)
                except ValueError:
                    continue
                if not isinstance(job, dict) or _job_key(job) != jid:
                    continue
                owner_now = _job_agent(job) or str(job.get("effectiveAgentId") or "").strip()
                if old_owner and owner_now and owner_now.lower() != str(old_owner).lower():
                    continue
                matched = True
                new = json.loads(blob)
                for key in ("agent", "agentId"):
                    if new.get(key):
                        new[key] = str(head_id)
                if not _job_agent(new):
                    new["agentId"] = str(head_id)
                payload = new.get("payload") if isinstance(new.get("payload"), dict) else None
                if payload is not None:
                    for key in ("agent", "agentId"):
                        if payload.get(key):
                            payload[key] = str(head_id)
                if new.get("effectiveAgentId"):
                    new["effectiveAgentId"] = str(head_id)
                moved_key = _cron_session_key_for(job, head_id)
                if moved_key:
                    key_name = "sessionKey" if "sessionKey" in job else (
                        "session_key" if "session_key" in job else "")
                    if key_name:
                        new[key_name] = moved_key
                moved_target = _cron_session_target_for(job, head_id)
                if moved_target:
                    new["sessionTarget"] = moved_target
                if new == job:
                    continue
                blob2 = json.dumps(new)
                if has_agent:
                    cur = con.execute(
                        "UPDATE cron_jobs SET job_json=?, agent_id=? WHERE rowid=? AND job_json=?",
                        (blob2, str(head_id), rid, blob))
                else:
                    cur = con.execute(
                        "UPDATE cron_jobs SET job_json=? WHERE rowid=? AND job_json=?",
                        (blob2, rid, blob))
                if cur.rowcount:
                    updated += cur.rowcount
                else:
                    stale = True
            if matched:
                if updated:
                    con.commit()
                    return True, "state-store re-point"
                if stale:
                    con.rollback()
                    return False, "state cron store job changed under the re-point: %s" % jid
                return True, "already re-pointed in the state cron store"
            con.rollback()
        except sqlite3.Error as exc:
            try:
                con.rollback()
            except sqlite3.Error:
                pass
            return False, "state cron store write failed: %s" % exc
        finally:
            con.close()
    if saw_table:
        return False, "job %s not found in the state cron store" % jid
    return False, "state cron store unreadable"

def _cron_repoint(job_id, head_id, box=None, job=None, info=None):
    """Re-point one job through the gateway (``openclaw cron edit``); a job the
    CLI list never returns (store-only) is re-pointed in the state store instead."""
    ok, detail = _cron_repoint_gateway(job_id, head_id, box=box, job=job, info=info)
    if ok or box is None or not str(head_id or "").strip():
        return ok, detail
    if not _cron_store_only(box, job_id):
        return ok, detail
    row = job if isinstance(job, dict) else (_cron_store_job(box, job_id) or {})
    owner = _job_agent(row) or str(row.get("effectiveAgentId") or "").strip()
    done, why = _cron_store_repoint(box, job_id, head_id, old_owner=owner)
    if done:
        return True, why
    return ok, detail or why


def _job_key(job):
    return str(job.get("id") or job.get("uuid") or job.get("name") or "")


# ─── Z06 B3/B4: binding identity that survives a reorder ───────────────────
def _binding_key(binding):
    """The stable identity of one binding: its match, never its position.

    ``agentId`` is the value a move rewrites, so it is not part of the key.
    Keys are compared case-folded and whitespace-stripped (a normalised
    account/channel/peer/match composite); the row itself is never rewritten
    from the key, so no value is lost to normalisation.
    """
    if not isinstance(binding, dict):
        return ""
    match = binding.get("match") if isinstance(binding.get("match"), dict) else {}

    def norm(value):
        if isinstance(value, dict):
            return {str(k).strip(): norm(v) for k, v in sorted(value.items())}
        if isinstance(value, list):
            return [norm(v) for v in value]
        if value is None:
            return None
        return str(value).strip().casefold()

    body = {k: v for k, v in binding.items() if k != "agentId"}
    return json.dumps({"match": norm(match), "body": norm(body)},
                      sort_keys=True, separators=(",", ":"))


def _binding_owner(row):
    return str(row.get("agentId") or "") if isinstance(row, dict) else ""


def _binding_positions(bindings, key, wanted_occurrence=None, owners=None):
    """Indexes of the rows carrying ``key``, in precedence order.

    Multiplicity is explicit: two identical match keys are two rows, and the
    ``n``-th planned move addresses the ``n``-th row with that key among the
    rows a plan can own (``owners``, when given) — a shared or default row
    carrying the same match key never shifts the count (Z06-D1).
    """
    found = []
    seen = 0
    for index, row in enumerate(bindings or []):
        if _binding_key(row) != key:
            continue
        if owners is not None and _binding_owner(row) not in owners:
            continue
        if wanted_occurrence is None or seen == wanted_occurrence:
            found.append(index)
        seen += 1
    return found


def _binding_locate(bindings, record, owners=None):
    """(index, row) for one journal record, by key+occurrence, index as fallback.

    A receipt written before this build carries only ``index``; it is honoured
    as the old locator so an in-flight run still resumes. ``owners`` scopes the
    occurrence count to rows the plan can own; without it every row counts.
    """
    key = str(record.get("key") or "")
    if key:
        occurrence = record.get("occurrence")
        hits = _binding_positions(bindings, key, occurrence if isinstance(occurrence, int) else None,
                                   owners=owners)
        if hits:
            index = hits[0]
            return index, bindings[index]
        return None, None
    index = record.get("index")
    if isinstance(index, int) and 0 <= index < len(bindings or []):
        return index, bindings[index]
    return None, None


def _binding_plan(box, agent_id, head_id):
    """Every binding the plan moves for this agent, keyed for a safe undo."""
    cfg = box.cfg()
    rows, occurrences = [], {}
    head_counts = {}
    for b in cfg.get("bindings") or []:
        if not isinstance(b, dict) or str(b.get("agentId") or "") != head_id:
            continue
        k = _binding_key(b)
        head_counts[k] = head_counts.get(k, 0) + 1
    for index, b in enumerate(cfg.get("bindings") or []):
        if not isinstance(b, dict) or str(b.get("agentId") or "") != agent_id:
            continue
        key = _binding_key(b)
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        # Z06-D1: position among rows already naming the head at plan time,
        # so a pre-existing head twin never shifts the occurrence count.
        rows.append({"index": index, "key": key, "occurrence": occurrence,
                     "head_before": head_counts.get(key, 0),
                     "from": agent_id,
                     "match": json.loads(json.dumps(b.get("match"))),
                     "binding": json.loads(json.dumps(b)), "to": head_id})
    return rows


def _cap_check(box, agents):
    """Item 10: oc-sqlite-store-cap.py --check --json --agents <n> before the first head.

    Exit 10 is the tool saying the cap is BELOW the needed budget: that is the
    one refusal (``STATUS=refused reason=database limit``). Exit 0 is a pass.
    Any other code means the tool could not read this build (not found, unknown
    version); the cap itself is applied by that tool's own step, so the note is
    recorded and the conversion proceeds.
    """
    # Boundary (Z21-D2): unaffected boxes (peak need 2n+32 <= stock 64, i.e.
    # n <= 16) need no cap proof at all -- never refuse them for a missing
    # helper. Fail closed only when affected and the helper cannot prove it.
    if 2 * agents + 32 <= 64:
        return True, "not affected (peak %d <= 64)" % (2 * agents + 32)
    # Only the copy delivered TO the box is run: the checkout's own copy probes
    # the live build (npm prefix, gateway process) and must never be invoked
    # against a test box or from a test. A box without the tool records that
    # fact; the tool's own install step is what maintains the cap.
    for cand in (Path(box.root) / "scripts" / "oc-sqlite-store-cap.py",):
        if cand.is_file():
            code, out = _run([sys.executable, "-I", str(cand), "--check", "--json",
                              "--agents", str(agents)], timeout=180)
            if code == 0:
                return True, "cap covers %d" % agents
            return False, _cap_refusal("cap check code %d" % code, box)
    return False, _cap_refusal("cap check not bundled", box)

def _cap_refusal(why, box):
    """L1: name the supported command and what it does. Never run it here: the
    cap tool does one gateway restart, which is not the converter's call."""
    cmd = "python3 %s/scripts/oc-sqlite-store-cap.py --root %s" % (box.root, box.root)
    return ("database limit (%s); run the supported command: %s "
            "(raises the SQLite store cap and does one gateway restart; this converter does not run it)"
            % (why, cmd))


# ─── status reporting (spec 3.0) ───────────────────────────────────────────
def _plan_for(box, state=None, jobs=None, live=None):
    state = state if state is not None else box.st()
    cfg = box.maybe_cfg()
    # F3: the departments tree tells the planner which kept-by-name folders
    # exist (a missing folder drops that id from expected and says why).
    try:
        depts = departments_trees(box, state)
    except Exception:  # noqa: BLE001 - a degraded read keeps the legacy expected
        depts = None
    return plan_roster(state, cfg, jobs=jobs, live=live, departments_dir=depts)


def _counts(box, plan=None):
    cfg = box.maybe_cfg()
    receipt = box.rc()
    live = len(_live_ids(cfg))
    if plan is None:
        plan = _plan_for(box)
    plan = plan or {}
    expected = len(plan.get("expected_agents") or [])
    added = len({r.get("id") for r in (receipt.get("added") or []) if isinstance(r, dict)})
    retired = len([r for r in (receipt.get("retired") or []) if r.get("done")])
    kept = len([k for k in (plan.get("kept") or []) if k.get("kind", "agent") == "agent"])
    return live, expected, added, retired, kept


def client_note(box, receipt):
    """A20: print the reorganisation sentence once per box; return it or None.

    Called only on the path that just ended ``consolidated`` -- a refused,
    retire-pending or check run never reaches here, so it never sends. The
    receipt's ``convertedNote`` marker makes the second conversion print
    nothing, which is what stops the client hearing it twice.

    Item 6: "Nothing was deleted" is literally true only because every
    swept folder was whole-folder archived first; the marker records the
    archive proof (count+digest per swept folder from the sweep receipt).
    """
    note = receipt.get(NOTE_KEY)
    if isinstance(note, dict) and note.get("sent"):
        return None
    _sw = receipt.get("retention_swept") or {}
    _arch = [{"id": d.get("id"), "archive": d.get("whole_folder_archive"),
              "file_count": d.get("archive_file_count"),
              "manifest_digest": d.get("archive_digest")}
             for d in (_sw.get("deleted") or []) if isinstance(d, dict)]
    receipt[NOTE_KEY] = {"sent": True, "sentence": CLIENT_REORG_SENTENCE,
                         "whole_folder_archives": _arch}
    print("CLIENT-NOTE: %s" % CLIENT_REORG_SENTENCE)
    return CLIENT_REORG_SENTENCE


_RUN_FAILED = {}  # in-run failed steps; read by do_convert's handler (rule 9)
_OPERATOR_NOTES = []  # rule 9: loud lines that must reach the one operator status line


def _emit(box, status, reason="-", plan=None):
    if _OPERATOR_NOTES:
        reason = "; ".join(([reason] if reason and reason != "-" else []) + _OPERATOR_NOTES)
    try:
        live, expected, added, retired, kept = _counts(box, plan)
    except Exception:  # noqa: BLE001 - the last line must always print
        live = expected = added = retired = kept = 0
    line = STATUS_LINE % (status, live, expected, added, retired, kept, reason or "-")
    print(line)
    return EXIT.get(status, 4)


def _pending_custom_workspace_links(box, state, plan=None):
    """C1R: live custom heads whose folder is absent from the workspace tree.

    Read-only mirror of ``_ensure_custom_workspace_tree``'s candidate set
    (roster custom heads plus live-only dept-<slug> entries outside every
    shipped id, registered directly under the master departments root).
    The updater applies the converter only when the read-only check says
    ``work``; a box already marked retired therefore never reached the
    apply path that links the folder (final3: fish-audio stayed missing
    while the roll reported updated). ``consolidated_now`` and
    ``do_check`` consult this so a missing link reads as work, and a
    present link reads as done with no apply needed.
    """
    rows = plan if plan is not None else plan_roster(state, box.maybe_cfg())
    if rows is None:
        return []
    ws_root = Path(box.root) / "workspace" / "departments"
    # F1 (RC1): every tree is a source (mirrors the ensure above).
    _trees = departments_trees(box, state)
    src_root = _trees[0]
    try:
        if ws_root.resolve() == src_root.resolve() or not src_root.is_dir():
            return []
    except OSError:
        return []
    _src_roots = [Path(_t) for _t in _trees]
    _src_resolved = set()
    for _sr in _src_roots:
        try:
            _src_resolved.add(str(_sr.resolve()))
        except OSError:
            continue
    heads = [h for h in (rows.get("custom_heads") or ()) if isinstance(h, dict)]
    seen_ids = {str(h.get("id") or "").lower() for h in heads}
    shipped_ids = set()
    if roster is not None:
        try:
            shipped_ids = {str(x).lower()
                           for x in roster.shipped_agent_ids(_table())}
        except Exception:  # noqa: BLE001 - planner degraded: roster rows only
            shipped_ids = set()
    live_cfg = box.maybe_cfg()
    for live_id in _live_ids(live_cfg):
        if not live_id.startswith("dept-"):
            continue
        slug = live_id[5:]
        if not slug or _placeholder_slug(slug) or live_id.lower() in seen_ids \
                or live_id.lower() in shipped_ids:
            continue
        entry = _entry(live_cfg, live_id)
        if not isinstance(entry, dict):
            continue
        ws_text = str(entry.get("workspace") or "")
        if not ws_text:
            continue
        try:
            ws_path = Path(ws_text).expanduser().resolve()
            ws_resolved = ws_root.resolve()
        except OSError:
            continue
        if ws_path == ws_resolved or ws_resolved in ws_path.parents:
            continue
        if str(ws_path.parent) not in _src_resolved:
            continue
        heads.append({"id": live_id, "department": slug})
        seen_ids.add(live_id.lower())
    pending = []
    for head in heads:
        slug = str(head.get("department") or "")
        if not slug or _placeholder_slug(slug):
            continue
        src = head_folder(_src_roots, slug)
        if src is None:
            continue
        try:
            if src.resolve() == ws_root.resolve() or ws_root.resolve() in src.resolve().parents:
                continue
        except OSError:
            continue
        dst = ws_root / src.name
        if dst.exists() or dst.is_symlink():
            continue
        pending.append(str(head.get("id") or "dept-%s" % slug))
    return pending


def consolidated_now(box, plan=None):
    """A1 + A2: marker core-v1, phase retired, live list equals expected list."""
    state = box.st()
    if state.get(MARKER_KEY) != MARKER or str(state.get(PHASE_KEY) or "") != "retired":
        return False
    plan = plan if plan is not None else _plan_for(box)
    if not plan:
        return False
    expected = set(plan.get("expected_agents") or [])
    if not (bool(expected) and set(_live_ids(box.maybe_cfg())) == expected):
        return False
    # F2: an extra (a live ours-old/junk agent a fold could not take, e.g. jobs
    # unreadable) is never done, even when the live count happens to match.
    if plan.get("extras"):
        return False
    # C1R: a retired box still missing a custom folder in the workspace
    # tree is not done; the check must say work so the updater applies.
    if _pending_custom_workspace_links(box, state, plan=plan):
        return False
    # R1: leftover retired folders are pending work too, so the roll's
    # --apply runs the catch-up instead of skipping a "consolidated" box.
    if _pending_retired_folders(box):
        return False
    if _carry_migration_pending(box):
        return False
    if _repair_blockers(box) or _memory_uncarried(box):
        return False  # a converted box with defects is repaired by the next apply
    # R1 retention: a due sweep (>60 day stamps) is pending work for the same
    # reason -- the updater only applies when the check says work, and the
    # sweep runs inside --apply catch-up. Read-only; deletes nothing.
    return not _pending_retention_sweep(box)


def _receipt_unfinished(receipt):
    """G2/3: the receipt is NOT the finished convert receipt -- the same facts
    prove_consolidated condition 6 checks (completed True, finished_phase
    convert, no pending / step_failures / refused / rolledBackAt /
    settings_proof_failure). Returns [] when finished, else a reason list."""
    r6 = []
    if (receipt or {}).get("completed") is not True:
        r6.append("completed=%r" % (receipt or {}).get("completed"))
    if (receipt or {}).get("finished_phase") != "convert":
        r6.append("finished_phase=%r" % (receipt or {}).get("finished_phase"))
    for key in ("pending", "step_failures", "refused", "rolledBackAt", "settings_proof_failure"):
        if (receipt or {}).get(key):
            r6.append(key)
    return r6


def _check_word(box, state, plan, receipt):
    """G2/3: --check's STATUS word and --prove-consolidated agree.

    A box that looks consolidated from state (marker core-v1, phase retired,
    live == expected) is still ``work`` -- reason receipt-not-finished -- when
    its receipt is unfinished, exactly as prove condition 6 fails. The proof
    says "receipt finished" false for the same receipt; one fact, one answer.
    U26: the same holds for a Command Center board that fails condition 5 or 9.
    """
    if not consolidated_now(box, plan):
        return "not-applicable" if preconditions(box, state) == "departments tree missing" \
            else ("refused" if plan is None else "work")
    if _receipt_unfinished(receipt) or _board_gap(box) or _prove_gate(box):
        return "work"  # D1: the same prove --apply is gated on decides here too
    return "consolidated"


def _canonical_shared_digests(box):
    """N3: {basename: sha} for canonical copies in the CEO workspace.

    Bounded: at most the shared-core names, CEO workspace resolved via
    ``_ceo_workspace`` (config main entry, else defaults, else
    ``<root>/workspace``). No box / no workspace / missing files yield {}
    and the caller keeps the strict recorded-digest proof. Never walks
    the live memory tree.
    """
    if box is None:
        return {}
    try:
        ws = _ceo_workspace(box)
    except Exception:  # noqa: BLE001 - degraded: strict proof only
        return {}
    if ws is None:
        # No readable config: the documented default canonical
        # (<root>/workspace, e.g. /data/.openclaw/workspace) is still
        # the only bounded place to look; missing files stay strict.
        ws = Path(box.root) / "workspace"
    out = {}
    for name in sorted(SHARED_CORE_NAMES):
        cand = Path(ws) / name
        try:
            if cand.is_file():
                out[name] = _sha(cand)
        except OSError:
            continue
    return out


def _outside_digest(text):
    """sha256 of ``text`` minus machine-written spans, or None if markers look forged."""
    return None if _core_files is None else _core_files.outside_digest(text)


_EMPTY_SHA = hashlib.sha256(b"").hexdigest()
_BAD_KEY_HEADS = ("None", "null", "")


def _recorded_all_machine(box, digests):
    """True when the rewrite ledger (<root>/state/sop-transformations.json) proves
    a recorded digest was itself written by our writer with an empty outside."""
    if box is None or not digests:
        return False
    try:
        rows = _json(Path(box.root) / "state" / "sop-transformations.json").get("transformations") or []
    except Exception:  # noqa: BLE001 - unreadable ledger is no proof
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("new_file_sha256") in digests \
                and row.get("authority") in ("core-05", "core-files") \
                and row.get("new_outside_sha256") == _EMPTY_SHA:
            return True
    return False


def _moved_digests_ok(receipt, depts_root=None, agents_dir=None, box=None):
    """Every moved file still hashes to its recorded ``moved_hashes`` digest.

    Fable item 1: replaces the whole-tree live memory hash guard. Non-moved
    memory is live-agent territory; only converter-written files are proof.
    Returns (ok, reason); reason names the first missing/mismatched file.

    N3 (client B2): a moved shared-core file (AGENTS.md/TOOLS.md/USER.md/
    ROSTER.md) also passes when its live digest equals the canonical
    workspace copy (link-shared restamp; old bytes in .bak-unify beside).
    Requires ``box``; legacy callers without it keep the strict proof.
    Non-shared mismatches and non-canonical shared bytes still FAIL.

    Fable B: machine-only moved files re-baseline with a receipt row; archived
    agents' files are found under agents-retired/<id>[-N]; None/ keys drop;
    every mismatch is listed in moved_mismatches. Re-baselines are flushed
    when ``box`` is given.
    """
    if not isinstance(receipt, dict):
        return True, ""
    if box is not None and receipt.get("rewrite_in_progress"):
        try:
            _recover_rewrite_in_progress(box, receipt, depts_root, agents_dir)
        except Exception:  # noqa: BLE001 - recovery never weakens the proof
            pass
    moved_hashes = receipt.get("moved_hashes")
    if not isinstance(moved_hashes, dict) or not moved_hashes:
        return True, ""
    canonical = _canonical_shared_digests(box)
    outside = receipt.get("moved_hashes_outside")
    outside = outside if isinstance(outside, dict) else {}
    rebaseline = []
    dropped = []
    mismatches = []

    def _passes(path_text, now, digests):
        if now in digests:
            return True
        base = Path(str(path_text)).name
        if base in SHARED_CORE_NAMES and canonical.get(base) == now:
            return True
        # A difference that is ONLY a machine-written block (ROLE-CARD, other
        # CORE-FILES spans, SCOPE-IDENTITY) is not a client edit; any change
        # outside those spans still fails.
        if _core_files is not None:
            try:
                # bytes, not read_text: newline translation would hide a CRLF/LF edit
                text = Path(str(path_text)).read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                return False
            if _core_files.writer_reductions(text) & digests:
                return True
            # Updater regenerated machine spans (hand-offs line, ROLE-CARD + title)
            # after the digest was recorded: compare client text on BOTH sides.
            if _core_files.matches_archived_prior(path_text, text, digests):
                return True
            # B1: nothing outside our own blocks: pass only when the recorded
            # version was also all-machine (ledger row or empty outside digest).
            live_client = _core_files.client_text(text)
            if live_client is not None and not live_client.strip():
                recorded_empty = any(d in outside for d in digests) and all(
                    outside.get(d) == _EMPTY_SHA for d in digests if d in outside)
                if _recorded_all_machine(box, digests) or recorded_empty:
                    rebaseline.append((str(path_text), now, text, "machine-only file"))
                    return True
            # Changed only INSIDE a machine block after recording (CORE-05 SCOPE-SOUL/MEMORY).
            # Keyed by the full digest it was taken with, so a digest another writer
            # re-recorded never borrows a stale outside digest.
            want = {outside[d] for d in digests if d in outside}
            if not want:
                return False
            out_now = _outside_digest(text)
            if out_now is None:
                return False
            if out_now in want:
                return True
            # U20: an agent may APPEND its own notes to a moved file after the move.
            # Accept only an append-only change: the live text outside machine blocks
            # starts with a proper prefix whose outside digest was the recorded one.
            # Removing or editing any earlier client byte breaks the prefix -> fail.
            live_out = _outside_blocks(text)
            h = hashlib.sha256()
            for cut in range(len(live_out)):
                if h.hexdigest() in want and _outside_digest(live_out[:cut]) in want:
                    rebaseline.append((str(path_text), now, text, "append-only change"))
                    return True
                h.update(live_out[cut].encode("utf-8"))
            return False
        return False

    def _archived_hit(key, retired):
        """B2: resolve a moved-file path/key that now lives in agents-retired/<id>[-N]/."""
        k = str(key)
        if Path(k).is_absolute():
            try:
                k = str(Path(k).relative_to(Path(agents_dir))) if agents_dir else ""
            except (ValueError, TypeError):
                parts = Path(k).parts
                k = "/".join(parts[parts.index("agents") + 1:]) if "agents" in parts else ""
        if k.startswith("agents/"):
            k = k[len("agents/"):]
        head, _, rest = k.partition("/")
        if not rest or head not in retired:
            return None
        root = Path(agents_dir).parent if agents_dir else Path(box.root)
        for cand in [root / "agents-retired" / head / rest] + [
                root / "agents-retired" / ("%s-%d" % (head, n)) / rest for n in (2, 3)]:
            if cand.is_file():
                return cand
        return None

    retired = _receipt_retired_ids(box, receipt) if box is not None else set()
    covered = set()
    for raw in receipt.get("files_moved") or ():
        text = str(raw)
        head = text.split("/", 1)[0]
        if "/" in text and not Path(text).is_absolute() and head in _BAD_KEY_HEADS:
            dropped.append({"path": text, "why": "key has no workspace"})
            continue
        digests = {moved_hashes[k] for k in _rel_keys(text, depts_root, agents_dir)
                   if k in moved_hashes}
        if not digests:
            mismatches.append((text, "moved file digest missing: %s" % text))
            continue
        covered |= _rel_keys(text, depts_root, agents_dir)
        target = Path(text)
        try:
            now = _sha(target)
        except OSError:
            # B2: the agent's folder was archived; look under agents-retired/<id>[-N]/.
            hit = _archived_hit(text, retired)
            if hit is None:
                mismatches.append((text, "moved file missing: %s" % text))
                continue
            target = hit
            try:
                now = _sha(target)
            except OSError:
                mismatches.append((text, "moved file missing: %s" % text))
                continue
        if not _passes(target, now, digests):
            mismatches.append((text, "moved file digest mismatch: %s" % text))
    for key, digest in moved_hashes.items():
        if key in covered:
            continue
        head = str(key).split("/", 1)[0]
        if "/" in str(key) and not Path(str(key)).is_absolute() and head in _BAD_KEY_HEADS:
            dropped.append({"path": str(key), "why": "key has no workspace"})
            continue
        if Path(str(key)).is_absolute():
            candidates = [Path(key)]
        else:
            _bases = list(depts_root) if isinstance(depts_root, (list, tuple)) \
                else ([depts_root] if depts_root else [])
            _bases.append(agents_dir)
            candidates = [Path(base) / key for base in _bases if base]
        hit = next((p for p in candidates if p.is_file()), None)
        if hit is None:
            # B2: a moved file whose agent was folded lives under agents-retired/<id>[-N].
            hit = _archived_hit(key, retired)
        if hit is None:
            mismatches.append((str(key), "moved file missing: %s" % key))
            continue
        try:
            now = _sha(hit)
        except OSError:
            mismatches.append((str(key), "moved file missing: %s" % key))
            continue
        if not _passes(hit, now, {digest}):
            mismatches.append((str(key), "moved file digest mismatch: %s" % key))
    # B5: every mismatch is recorded (first is the returned reason).
    receipt["moved_mismatches"] = [
        {"path": path_text, "why": reason} for path_text, reason in mismatches]
    # B3: None/ keys dropped once.
    if dropped:
        seen = receipt.setdefault("moved_dropped", [])
        known = {str(r.get("path")) for r in seen if isinstance(r, dict)}
        for row in dropped:
            if row["path"] not in known:
                seen.append(row)
                known.add(row["path"])
    if mismatches:
        if dropped and box is not None and hasattr(box, "receipt"):
            try:
                flush_receipt(box, receipt)
            except Exception:  # noqa: BLE001 - a failed flush never weakens the proof
                pass
        return False, mismatches[0][1]
    # B1: proof holds -- commit the machine-only re-baselines and flush.
    if rebaseline:
        now_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        rows = receipt.setdefault("moved_rebaselined", [])
        for path_text, new, text, why in rebaseline:
            keys = _rel_keys(path_text, depts_root, agents_dir)
            old = {moved_hashes.get(k) for k in keys
                   if k in moved_hashes and moved_hashes.get(k) != new}
            for k in keys:
                moved_hashes[k] = new
            out_new = _outside_digest(text)
            if out_new:
                outside[new] = out_new
            rows.append({"path": path_text, "old": sorted(x for x in old if x),
                         "new": new, "why": why, "utc": now_utc})
        receipt["moved_hashes_outside"] = outside
    if (rebaseline or dropped) and box is not None and hasattr(box, "receipt"):
        try:
            flush_receipt(box, receipt)
        except Exception:  # noqa: BLE001 - a failed flush never weakens the proof
            pass
    return True, ""


# ─── modes ─────────────────────────────────────────────────────────────────
def _dedupe_added(receipt):
    """One row per head id in ``receipt["added"]`` (first row wins), in place.

    F5 (a client): a settings-proof failure restored the before-config while
    the receipt kept its ``added`` rows, so every retry re-registered the
    same heads and recorded them again — ``added=10, then 20, then 30``.
    The counter must be a set of heads, never a run log: dedupe on every
    flush so a rerun adds 0 already-added heads.
    """
    rows = receipt.get("added")
    if not isinstance(rows, list):
        return
    seen = set()
    unique = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        agent_id = row.get("id")
        if agent_id in seen:
            continue
        seen.add(agent_id)
        unique.append(row)
    receipt["added"] = unique


def flush_receipt(box, receipt):
    _dedupe_added(receipt)
    _write_json(box.receipt, receipt, sort_keys=True)


WORKSHEET_NAME = ".core-company-convert.reconciliation.md"


def _write_reconciliation_worksheet(box, receipt):
    """Z06 B4: the offline reconciliation worksheet, written only (never sent).

    One row per moved binding and job from the receipt's own before/after
    record, so a person can reconcile a box offline. No credential, token,
    chat id or payload body is copied — the match identity is a short hash.
    Returns the path, or None when the receipt recorded no move.
    """
    rows = [r for r in receipt.get("retired") or [] if isinstance(r, dict)]
    moved = [(r.get("id"), m) for r in rows for m in (r.get("bindings_moved") or [])]
    jobs = [(r.get("id"), m) for r in rows for m in (r.get("jobs_moved") or [])]
    if not moved and not jobs:
        return None
    lines = ["# Core-company conversion — offline reconciliation worksheet",
             "",
             "Read-only copy of what the conversion recorded. Do not edit the box.",
             "",
             "| from | binding key (sha256/16) | occurrence | to | undo |",
             "|---|---|---|---|---|"]
    for agent_id, m in moved:
        key = ""
        if isinstance(m, dict) and m.get("key"):
            key = hashlib.sha256(str(m["key"]).encode("utf-8")).hexdigest()[:16]
        lines.append("| %s | %s | %s | %s | %s |" % (
            agent_id, key, (m or {}).get("occurrence", ""),
            (m or {}).get("to", ""), (m or {}).get("undo", "planned")))
    lines += ["", "| from | job | job id | to |", "|---|---|---|---|"]
    for agent_id, m in jobs:
        m = m if isinstance(m, dict) else {}
        lines.append("| %s | %s | %s | %s |" % (
            agent_id, m.get("name", ""), m.get("id", ""), m.get("to", "")))
    target = box.receipt.with_name(WORKSHEET_NAME)
    try:
        _write_bytes_if_changed(target, ("\n".join(lines) + "\n").encode("utf-8"))
    except OSError:
        return None
    return str(target)


def do_check(box, as_json=False):
    state = box.st()
    refusal = preconditions(box, state)
    if refusal == "departments tree missing":
        return _emit(box, "not-applicable", reason=refusal)
    if refusal:
        return _emit(box, "refused", reason=refusal)
    jobs, jobs_ok = _cron_list(box)
    plan = _plan_for(box, state, jobs=jobs if jobs_ok else None)
    if plan is None:
        return _emit(box, "refused", reason="planner missing")
    adds, _info = plan_add(box, state, plan)
    allow = plan.get("retire_allow_list") or []
    receipt = box.rc()
    is_done = consolidated_now(box, plan)
    word = _check_word(box, state, plan, receipt)
    unknown_agents = plan.get("unknown_agents") or []
    extras = plan.get("extras") or []
    result = {"mode": "check", "changes": len(adds) + len(allow),
              "would_add": [a["id"] for a in adds],
              "would_retire": allow, "marker": state.get(MARKER_KEY),
              "held": plan.get("held") or [],
              "unknown_departments": plan.get("unknown_departments") or [],
              "expected": plan.get("expected_agents") or [],
              "unknown_agents": unknown_agents,
              "extras": extras,
              "kept_no_folder": plan.get("kept_no_folder") or [],
              "unknown": len(unknown_agents),
              "live": _live_ids(box.cfg())}
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("%s checked -- would add %d head(s), would fold %d, marker=%s unknown=%d"
              % (P, len(adds), len(allow), state.get(MARKER_KEY) or "none",
                 len(unknown_agents)))
        for row in adds:
            print("  add    %-30s %s" % (row["id"], row["name"]))
        for agent_id in allow:
            print("  fold   %s" % agent_id)
        for slug in plan.get("unknown_departments") or []:
            print("  unknown %s" % slug)
        # F5: what the planner could not classify, one line each (never blocks).
        # A kept id with no folder is printed by plan_add ("no folder ...").
        for row in unknown_agents:
            print("unknown %s %s" % (row.get("id"), row.get("reason") or ""))
        for row in extras:
            print("extra %s %s" % (row.get("id"), row.get("reason") or ""))
    unfinished = _receipt_unfinished(receipt)
    if not adds and not allow:
        if word == "consolidated":
            return _emit(box, "consolidated", reason=_absent_note(box), plan=plan)
        if is_done and unfinished:
            # G2/3: state looks consolidated, the receipt is not finished -- the
            # proof fails condition 6 for the same reason; say work, name the fact.
            return _emit(box, "work", reason="receipt-not-finished: %s" % "; ".join(unfinished), plan=plan)
        if is_done and word == "work":
            gap = _board_gap(box)[:300]
            return _emit(box, "work", reason="prove-consolidated failed: " + "; ".join(
                _prove_gate(box) + ([gap] if gap else [])), plan=plan)
    return _emit(box, "work" if word == "consolidated" else word, plan=plan)


def _ensure_head_folder(box, row, shared_src, custom=False):
    """Create-only shared copies in the converter-owned agentDir (never workspace)."""
    # TOP1: custom heads never get workspace writes from any path. This
    # helper only ever wrote agentDir copies; keep it that way explicitly
    # so a future workspace target cannot sneak in. `custom` is accepted
    # so callers stay honest about which heads they pass.
    _ = custom
    agent_dir = Path(row["agentDir"])
    agent_dir.mkdir(parents=True, exist_ok=True)
    if shared_src is None:
        return
    for name in SHARED_FILES:
        mine = agent_dir / name
        if not mine.exists() or not mine.read_bytes():
            _write_bytes_if_changed(mine, (shared_src / name).read_bytes())


_CUSTOM_HEAD_SKIPPED = ["<custom-head-skipped>"]


def _head_files_warn(agent_id, detail):
    """A head with no own files is named on stdout; the caller logs the run."""
    print("%s warn: %s head files not written: %s" % (P, agent_id, detail))


class HeadFilesFailed(Exception):
    """CORE-05 wrote none of a head's own files; registering it would orphan it."""


def _require_head_files(agent_id, written):
    # G1: the custom-head sentinel means "skipped cleanly" (no table row),
    # not a CORE-05 failure. Normalize to [] so callers proceed to register
    # the head without recording any moved files inside the custom folder.
    if written == _CUSTOM_HEAD_SKIPPED:
        return []
    if not written:
        raise HeadFilesFailed(
            "head files not written for %s: CORE-05 wrote none" % agent_id)
    return written


def _rel_keys(text, depts_root, agents_dir):
    """``memory_hashes`` keys for one absolute path: full text plus rel keys."""
    out = {text}
    path = Path(text)
    # F1 (RC1): ``depts_root`` may be every tree; a file outside the first
    # tree still gets its tree-relative key, else its digest is unprovable.
    _bases = []
    if isinstance(depts_root, (list, tuple)):
        _bases.extend(depts_root)
    elif depts_root:
        _bases.append(depts_root)
    _bases.append(agents_dir)
    for base in _bases:
        if not base:
            continue
        try:
            out.add(str(path.relative_to(Path(base))))
        except ValueError:
            continue
    return out


def _record_moved(receipt, written, depts_root, agents_dir):
    """Record each just-written file's hash at write time (QC C1 fix).

    ``moved_hashes`` maps the ``memory_hashes`` relative key to the sha256
    seen immediately after ``_head_own_files`` returned. The memory proof
    compares ``mem_after`` against this post-move hash, so a later outside
    overwrite of a moved file fails instead of being masked by path.
    Returns the list of absolute path strings (``files_moved`` entries).
    """
    moved_hashes = receipt.get("moved_hashes")
    if not isinstance(moved_hashes, dict):
        moved_hashes = {}
        receipt["moved_hashes"] = moved_hashes
    outside = receipt.setdefault("moved_hashes_outside", {})
    moved = []
    for raw in written or ():
        text = str(raw)
        for key in _rel_keys(text, depts_root, agents_dir):
            if Path(key).is_absolute() or "/" not in key:
                continue
            if key.split("/", 1)[0] in _BAD_KEY_HEADS:
                raise HeadFilesFailed("moved file key has no workspace: %s" % key)
        moved.append(text)
        try:
            data = Path(text).read_bytes()
        except OSError:
            continue
        digest = hashlib.sha256(data).hexdigest()
        try:
            out_digest = _outside_digest(data.decode("utf-8"))
        except UnicodeDecodeError:
            out_digest = None
        if out_digest:
            outside[digest] = out_digest  # keyed by the full digest it belongs to
        for key in _rel_keys(text, depts_root, agents_dir):
            moved_hashes[key] = digest
    return moved


# ─── P2: governing-personas.md per head (row P2, Both boxes) ───────────────
# The ten core heads shipped with no governing-personas.md: the generator
# (generate-governing-personas.sh) ran only in the Skill 23 build, never in
# the converter, so a converted box's heads could not read a department
# persona list from their own folder. The file is composed here from shipped
# role-library specialty files (the same composition the builder uses in
# create_role_workspaces.department_governing_personas_text), with the
# shell generator as fallback for a department with no shipped specialty
# file. Create-only when missing or stub; a valid existing file is never
# overwritten, so reruns are byte-idempotent.
_GOVERNING_NAME = "governing-personas.md"
# The governing-personas library folder names: VIEWS of the one alias map
# (23-ai-workforce-blueprint/department-aliases.json _tables), Fable Dec 21 E1.
_ALIAS_TABLES = {}
try:
    _ALIAS_DOC = json.loads((HERE.parent / "department-aliases.json").read_text(encoding="utf-8"))
    if isinstance(_ALIAS_DOC, dict):
        _ALIAS_TABLES = _ALIAS_DOC.get("_tables") or {}
except (OSError, ValueError):
    _ALIAS_TABLES = {}
_GOVERNING_ALIASES = dict(_ALIAS_TABLES.get("core-company-convert:_GOVERNING_ALIASES")
                          or {"billing-finance": "billing", "legal": "legal-compliance"})
_GOVERNING_SPEC_ALIASES = dict(_ALIAS_TABLES.get("core-company-convert:_GOVERNING_SPEC_ALIASES")
                               or _GOVERNING_ALIASES)


def _governing_valid(path):
    try:
        return Path(path).is_file() and "## Primary Persona" in Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _persona_categories_path(box):
    """persona-categories.json beside this converter (shipped catalog).

    The composed specialty files carry author names, not catalog ids, so
    this is only needed to pass PERSONA_CATEGORIES to the shell generator
    fallback. None when no catalog ships beside the converter.
    """
    cand = HERE.parent.parent / "22-book-to-persona-coaching-leadership-system/persona-categories.json"
    return cand if cand.is_file() else None


def _governing_composed_text(dept_id, dept):
    """Compose a head governing file from shipped specialty files.

    Mirrors create_role_workspaces.department_governing_personas_text:
    canonical <dept> copy first, else specialty files joined under one
    heading. ``billing-finance`` and ``legal`` resolve to the shipped
    ``billing`` / ``legal-compliance`` library folders (their specialty
    aliases, mirroring create_role_workspaces._LIBRARY_DEPT_ALIASES).
    Returns None when nothing ships.
    """
    label = str((dept or {}).get("label") or dept_id)
    library = HERE.parent / "templates" / "role-library"
    canon_slug = _GOVERNING_ALIASES.get(dept_id, dept_id)
    canon = library / canon_slug / _GOVERNING_NAME
    if canon.is_file():
        return canon.read_text(encoding="utf-8"), "canonical"
    parts = []
    for specialty in ((dept or {}).get("specialties") or []):
        spec_slug = _GOVERNING_SPEC_ALIASES.get(str(specialty), str(specialty))
        path = library / spec_slug / _GOVERNING_NAME
        if path.is_file():
            parts.append("## %s\n\n%s" % (specialty, path.read_text(encoding="utf-8").strip()))
    if not parts:
        return None
    head = ("# Governing Personas — %s\n\n"
            "Built from this department's specialties' own files, which stay "
            "where they are. A task routed to this department sees the same "
            "personas its specialties see; the selector still picks one per "
            "task.\n\n" % label)
    return head + "\n\n".join(parts) + "\n", "composed"


def _governing_generator_text(box, dept_id, dept_dir):
    """Fallback: run generate-governing-personas.sh for this one folder.

    The generator scans every folder under DEPARTMENTS_DIR and exits 1 if
    any folder lacks a valid file, so it must never be pointed at a whole
    box tree. Point it at a one-folder temp departments dir holding only
    this head folder (symlinked), read the result back. Returns None on
    any failure; the caller then writes a minimal valid file itself.
    """
    script = HERE / "generate-governing-personas.sh"
    if not script.is_file():
        return None
    dept_dir = Path(dept_dir)
    tmp = None
    try:
        tmp = Path(tempfile.mkdtemp(prefix=".p2govgen-", dir=str(dept_dir.parent)))
        link = tmp / dept_dir.name
        try:
            link.symlink_to(dept_dir, target_is_directory=True)
        except OSError:
            return None
        env = dict(os.environ)
        env["DEPARTMENTS_DIR"] = str(tmp)
        cat = _persona_categories_path(box)
        if cat is not None:
            env["PERSONA_CATEGORIES"] = str(cat)
        rc, _out = _run(["bash", str(script)], timeout=60, env_extra=env)
        # The generator hard-fails (exit 1) when any other folder is missing;
        # our one-folder tree has only this head, so rc 0 is expected, but a
        # written valid file is accepted even on rc 1 (other folders in a
        # real tree are out of scope here).
        written = dept_dir / _GOVERNING_NAME
        if _governing_valid(written):
            return written.read_text(encoding="utf-8")
        return None
    except Exception:  # noqa: BLE001
        return None
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def _ensure_governing_personas(box, dept_id, dept, dept_dir):
    """Create governing-personas.md in a head folder when missing/stub.

    Returns the path string when written, else None. Never overwrites a
    valid existing file (byte-idempotent rerun); a stub without
    ``## Primary Persona`` is replaced. Custom departments (no table row)
    never reach here.
    """
    dept_dir = Path(dept_dir)
    target = dept_dir / _GOVERNING_NAME
    if _governing_valid(target):
        return None
    dept_dir.mkdir(parents=True, exist_ok=True)
    composed = _governing_composed_text(dept_id, dept)
    if composed is not None:
        text, _kind = composed
        target.write_text(text, encoding="utf-8")
        return str(target)
    generated = _governing_generator_text(box, dept_id, dept_dir)
    if generated is not None and "## Primary Persona" in generated:
        target.write_text(generated, encoding="utf-8")
        return str(target)
    # Last resort: minimal valid file, so the head always has a readable
    # list. The selector still picks per task (full library fallback).
    # ponytail: composed specialty files cover all 11 shipped departments
    # today; this stub only fires if a future dept ships no specialty file.
    # Upgrade path: resolve its pool via persona-selector-v2 tags then.
    label = str((dept or {}).get("label") or dept_id)
    text = ("# Governing Personas — %s\n\n"
            "## Primary Persona\n"
            "- **Name:** (selected per task by persona-selector-v2.py)\n"
            "- **Why This Fits:** Pre-qualified for the %s department.\n\n"
            "## Available Persona Pool\n"
            "- *(no pre-qualified list shipped for this department; the selector falls back to the full library)*\n\n"
            "## Runtime Selection\n"
            "Run persona selection at task time:\n"
            "```bash\n"
            "python3 ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/persona-selector-v2.py \\\n"
            "    --task \"<describe the task here>\" \\\n"
            "    --department %s \\\n"
            "    --format json\n"
            "```\n" % (label, label, dept_id))
    target.write_text(text, encoding="utf-8")
    return str(target)


def _head_own_files(box, row):
    """CORE-05's writer, only when it exists. Never overwrites anything.

    ``write_head_files`` takes the department TABLE ROW (a dict with label,
    charter, specialties, soul ...), not the slug. Passing the slug raised
    AttributeError, which the blanket except swallowed, so every conversion
    shipped heads with no IDENTITY/SOUL/MEMORY and still printed
    ``STATUS=added`` -- exactly the A11 gap: heads that exist but are never
    told to work from their procedures, skills and personas. A failure is now
    printed and named, never silent.
    """
    if agent_files is None or not hasattr(agent_files, "write_head_files"):
        return []
    departments = _table().get("departments") or {}
    slug = str(row.get("department") or "")
    if not slug and row["id"].startswith("dept-"):
        slug = row["id"][5:]
    dept = departments.get(slug)
    if not isinstance(dept, dict):
        # The row's id can be the department's own agent (dept-general-task
        # -> the `general` department); resolve it that way before giving up.
        dept = next((d for d in departments.values()
                     if isinstance(d, dict) and str(d.get("agent") or "") == row["id"]), None)
        if isinstance(dept, dict):
            slug = str(dept.get("id") or slug)
    if not isinstance(dept, dict):
        # G1 (rerun3 item 1): a custom department has no row in
        # department-groups.json by design. Never fail the whole convert
        # for it: skip its head files with a named warning and return a
        # sentinel the caller treats as "skipped, not failed". Derived-row
        # writing would stamp shipped CORE-05 IDENTITY/SOUL/MEMORY into a
        # client-owned custom folder, so skip is the only no-touch option.
        # Shipped heads keep strict behaviour below (_require_head_files).
        # TOP1 guard wins over the C1F derived-row write (REPAIR4 seam):
        # a custom folder is never written, so no derived IDENTITY/SOUL/
        # MEMORY is created there. _require_head_files treats the sentinel
        # as skipped-cleanly and the head still registers.
        _head_files_warn(row["id"], "no department row for %r (custom head: own files never written)" % slug)
        return _CUSTOM_HEAD_SKIPPED
    try:
        written = agent_files.write_head_files(
            dept, Path(str(row["workspace"])), row["name"])
    except Exception as exc:  # noqa: BLE001 - named, never silent
        _head_files_warn(row["id"], exc)
        return []
    paths = [str(p) for p in written] if isinstance(written, dict) else [str(p) for p in written or []]
    # P2: the head's governing persona list lives beside its own files.
    # Policy mirrored from the row: convert after head files. A failure
    # here is named but never fails the convert (the head already has its
    # CORE-05 files; the selector falls back to the full library).
    try:
        gov = _ensure_governing_personas(box, slug, dept, Path(str(row["workspace"])))
    except Exception as exc:  # noqa: BLE001 - named, never silent
        _head_files_warn(row["id"], "governing-personas: %s" % exc)
        gov = None
    if gov:
        paths.append(gov)
    return paths


def _rebase_unowned(box, before_copy, receipt):
    """Keep the frozen copy's owned sections (roster, bindings, tools: what a
    rollback restores) but take every other section from the live file, so
    drift since the first run (agents.defaults, models, plugins) is not
    judged by the settings proof as if this converter had caused it."""
    try:
        frozen = load_config_strict(before_copy)
        live = load_config_strict(box.config)
    except Exception:
        return
    merged = json.loads(json.dumps(live))
    f_agents = frozen.get("agents") if isinstance(frozen.get("agents"), dict) else {}
    m_agents = merged.get("agents")
    if not isinstance(m_agents, dict):
        m_agents = merged["agents"] = {}
    for key in ("entries", "list"):
        if key in f_agents:
            m_agents[key] = json.loads(json.dumps(f_agents[key]))
        else:
            m_agents.pop(key, None)
    # The converter never writes an existing agent's model: take the live model
    # (primary and fallbacks) for every agent in both copies, so a model-id
    # update made by someone else since the first run is not judged as ours.
    # modelPolicy.allow drifts the same way (the roll refreshes every agent's
    # allow list); _rebase_model_policy takes it from live and nothing else.
    live_agents = live.get("agents") if isinstance(live.get("agents"), dict) else {}
    live_entries = live_agents.get("entries") if isinstance(live_agents.get("entries"), dict) else {}
    for aid, row in (m_agents.get("entries") or {}).items() if isinstance(m_agents.get("entries"), dict) else ():
        if isinstance(row, dict) and isinstance(live_entries.get(aid), dict):
            if "model" in live_entries[aid]:
                row["model"] = live_entries[aid]["model"]
            else:
                row.pop("model", None)
            # U4: the updater/gateway owns memory.search.{enabled,extraPaths,
            # multimodal,fallback}, modelPolicy.allow and the kept three's
            # package label; take them from live so a change the updater made
            # since the first run is not judged "changed an agent outside the
            # plan".
            _rebase_updater_fields(row, live_entries[aid], aid)
    live_rows = {r.get("id"): r for r in live_agents.get("list") or [] if isinstance(r, dict)}
    for row in m_agents.get("list") or ():
        if isinstance(row, dict) and row.get("id") in live_rows:
            if "model" in live_rows[row["id"]]:
                row["model"] = live_rows[row["id"]]["model"]
            else:
                row.pop("model", None)
            _rebase_model_policy(row, live_rows[row["id"]])
    for key in OWNED_ROOT_KEYS:
        if key in frozen:
            merged[key] = frozen[key]
        else:
            merged.pop(key, None)
    if merged == frozen:
        return
    _write_bytes_if_changed(before_copy, (json.dumps(merged, indent=2) + "\n").encode("utf-8"))
    receipt["config_sha256_before"] = _sha(before_copy)
    if isinstance(receipt, dict):
        receipt["before_rebased_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _before_copy(box, receipt):
    """Item 9: the byte copy is written ONCE per conversion, never overwritten.

    While a receipt with ``completed: false`` exists, the copy already on disk
    IS the before state (possibly proving that sha on the receipt) and is left
    byte-for-byte alone, so a killed-and-resumed run restores the same truth.
    """
    before_copy = box.receipt.with_suffix(".config.before.json")
    sha = receipt.get("config_sha256_before") or ""
    if before_copy.is_file():
        if sha and receipt.get("completed") is False and _sha(before_copy) != sha:
            raise Failed("before copy does not match the receipt; refusing to overwrite")
        if not sha:
            receipt["config_sha256_before"] = _sha(before_copy)
        _rebase_unowned(box, before_copy, receipt)
        return before_copy
    if box.config.is_file():
        _write_bytes_if_changed(before_copy, box.config.read_bytes())
        if not sha:
            receipt["config_sha256_before"] = _sha(box.config)
    return before_copy


def do_add(box):
    canary_refusal = _canary_gate(box)
    if canary_refusal:
        return _emit(box, "refused", reason=canary_refusal)
    try:
        _repair_retiring_for_live(box)
    except Exception as exc:  # noqa: BLE001
        return _emit(box, "failed", reason="journal repair failed: %s" % exc)
    state = box.st()
    refusal = preconditions(box, state)
    if refusal == "departments tree missing":
        return _emit(box, "not-applicable", reason=refusal)
    if refusal:
        return _emit(box, "refused", reason=refusal)
    # C1F: retire/repair already-registered phantoms in the add phase too,
    # before planning. See _repair_phantom_heads.
    try:
        _pre_receipt = box.rc()
        _pre_receipt.setdefault("version", 1)
        _pre_receipt.setdefault("added", [])
        _pre_receipt.setdefault("retired", [])
        _repaired = _repair_phantom_heads(box, state, _pre_receipt)
        if _repaired:
            print("%s phantom heads repaired/retired: %s"
                  % (P, ",".join(_repaired)))
    except Exception as exc:  # noqa: BLE001 - fail closed, never fold blind
        return _emit(box, "failed", reason="phantom repair failed: %s" % exc)
    jobs, jobs_ok = _cron_list(box)
    plan = _plan_for(box, state, jobs=jobs if jobs_ok else None)
    if plan is None:
        return _emit(box, "refused", reason="planner missing")
    # Fable F1 one-time: a consolidated box is done; --apply must not re-run.
    if consolidated_now(box, plan):
        _pre_add = box.rc()
        # A1: do_add calls the helper only to decide; it must NOT write
        # finished_phase = "convert" (the full run owns that phase).
        ok_fin, word_fin, why_fin = _finish_verified(box, _pre_add, plan, jobs_ok, write_finished=False)
        if not ok_fin:
            return _emit(box, word_fin, reason=why_fin, plan=plan)
        _pre_add.setdefault("version", 1)
        _pre_add.setdefault("added", [])
        _pre_add.setdefault("retired", [])
        try:
            _catchup_retired_folders(box, _pre_add)
        except Exception as exc:  # noqa: BLE001 - fail closed, never hide it
            return _emit(box, "failed",
                         reason="retired-folder catch-up failed: %s" % exc,
                         plan=plan)
        return _emit_consolidated(box, plan=plan)
    adds, info = plan_add(box, state, plan)
    _linked_custom = _ensure_custom_workspace_tree(box, state, plan=plan)
    if _linked_custom:
        print("%s custom department(s) linked into workspace tree: %s" % (P, ",".join(_linked_custom)))
    receipt = box.rc()
    recorded_ids = {row.get("id") for row in receipt.get("added") or []}
    # A killed run may have registered a head it never recorded: recover it.
    live_cfg = box.cfg()
    for head in info["heads"] + info["custom"]:
        agent_id = str(head.get("id") or "")
        entry = _entry(live_cfg, agent_id)
        if (agent_id and agent_id not in recorded_ids and isinstance(entry, dict)):
            receipt.setdefault("added", []).append({"id": agent_id, "entry": entry,
                                                    "recovered": True})
            recorded_ids.add(agent_id)
    # C12 (a client 54/10/1): the receipt alone never decides the work list.
    # A failed proof or a roll restart restores the pre-add config while the
    # receipt keeps its added rows, so receipt-listed heads can be missing
    # from the live registry. plan_add already yields exactly the heads with
    # no live entry; every one of them is pending work. Counting stays the
    # receipt's job (dedupe on flush), so re-registering a listed head adds
    # no row and a rerun adds none.
    pending = list(adds)
    if receipt.get("added"):
        flush_receipt(box, receipt)
    if not pending and state.get(MARKER_KEY) == MARKER:
        print("%s already" % P)
        try:
            _sweep_retired_folders(box, receipt)
        except Exception as exc:  # noqa: BLE001 - fail closed, never hide it
            return _emit(box, "failed",
                         reason="retention sweep failed: %s" % exc, plan=plan)
        return _emit(box, "added", reason="already", plan=plan)
    before_verdict = verdict(state)
    depts_root = Path(info["depts_root"])
    # F1 (RC1): a head added from a second tree records/proves against all.
    _trees = departments_trees(box, state)
    config_sha = _sha(box.config) if box.config.is_file() else ""
    _before_copy(box, receipt)
    receipt.update({
        "version": 1, "phase": "add", "completed": False,
        "verdict_before": before_verdict,
        "config_sha256_before": receipt.get("config_sha256_before") or config_sha,
        "added": receipt.get("added") or [],
    })
    flush_receipt(box, receipt)
    added_ids = {r.get("id") for r in receipt["added"]}
    created_files = list(receipt.get("files") or [])
    moved_files = list(receipt.get("files_moved") or [])
    shared_src = _shared_template(box)
    for row in (adds if pending else []):
        if not _valid_workspace(row.get("workspace")):
            receipt.setdefault("skipped_heads", []).append(
                {"id": row.get("id"), "reason": "no workspace (placeholder or folder missing)"})
            continue
        _ensure_head_folder(box, row, shared_src)
        if isinstance(_entry(box.cfg(), row["id"]), dict):
            continue  # live in the registry: genuinely registered, resume past it
        # R2: same gate as _add_head -- never register a head with no files.
        try:
            written = _require_head_files(row["id"], _head_own_files(box, row))
        except HeadFilesFailed as exc:
            receipt["completed"] = False
            receipt["refused"] = str(exc)
            flush_receipt(box, receipt)
            print("%s failed: %s" % (P, exc))
            return _emit(box, "failed", reason=str(exc), plan=plan)
        created_files += written
        moved_files += _record_moved(receipt, written, _trees, box.agents)
        entry = head_entry(row)
        _config_write(box, lambda cfg, row=row, entry=entry: _put_entry(cfg, row["id"], entry))
        if row["id"] not in added_ids:
            receipt["added"].append({"id": row["id"], "entry": entry})
            added_ids.add(row["id"])
        receipt["files"] = created_files
        receipt["files_moved"] = moved_files
        flush_receipt(box, receipt)
    recorded = {r.get("id") for r in receipt["added"]}
    final_cfg = box.cfg()
    for row in adds:
        if row["id"] not in recorded and isinstance(_entry(final_cfg, row["id"]), dict):
            receipt["added"].append({"id": row["id"], "entry": _entry(final_cfg, row["id"])})
    _mem_changed_add = _refresh_head_memory_paths(box, state, plan)
    if _mem_changed_add:
        print("%s memory paths refreshed for existing head(s): %s" % (P, ",".join(_mem_changed_add)))
    # Row A4: the CEO's name and its controls, in one write; the replaced name
    # is recorded once on the receipt so --rollback can put it back.
    ceo_seen = []
    receipt["ceo_name_before"] = receipt.get("ceo_name_before", "")
    receipt["delegation_before"] = receipt.get("delegation_before") or _delegation_capture(load_config_strict(box.config))
    _config_write(box, lambda cfg: _ceo_write(cfg, state, ceo_seen))
    if ceo_seen and ceo_seen[0]:
        receipt["ceo_name_before"] = receipt.get("ceo_name_before") or ceo_seen[0]
    s11 = _retarget_successors(receipt)
    receipt["delegation_reachability"] = _reachability_report(load_config_strict(box.config), s11)
    flush_receipt(box, receipt)
    before_copy = box.receipt.with_suffix(".config.before.json")
    if before_copy.is_file():
        allowed = _touched_ids(receipt, changed=set(receipt.get("repair_changed") or ())) | set(_mem_changed_add) | _memory_only_ids(load_config_strict(before_copy), load_config_strict(box.config))
        ok_settings, why = _prove_settings(load_config_strict(before_copy),
                                           load_config_strict(box.config), allowed, s11,
                                           receipt=receipt,
                                           custom_heads=_custom_head_ids(plan))
        if not ok_settings:
            # Never an automatic rollback: the heads that went in stay, the
            # marker stays off, the next run finishes (Trevor, Dec 15 2026).
            _state_update(box, lambda st: (st.pop(MARKER_KEY, None), st.pop(PHASE_KEY, None)))
            receipt["completed"] = False
            receipt["refused"] = why
            flush_receipt(box, receipt)
            print("%s failed: %s" % (P, why))
            return _emit(box, "failed", reason=why, plan=plan)
    _state_update(box, lambda st: st.update({MARKER_KEY: MARKER, PHASE_KEY: "added"}))
    ok_validate, detail = _validate()
    ok_verdict = verdict(box.st()) == before_verdict
    # Fable F1: moved digests only; no whole-tree live memory guard.
    ok_memory, why_memory = _moved_digests_ok(receipt, _trees, box.agents, box=box)
    receipt["proofs"] = {"verdict": ok_verdict, "memory": ok_memory, "validate": detail}
    if not (ok_validate and ok_verdict and ok_memory):
        _state_update(box, lambda st: (st.pop(MARKER_KEY, None), st.pop(PHASE_KEY, None)))
        receipt["completed"] = False
        receipt["refused"] = detail if not ok_validate else (
            "completion verdict changed" if not ok_verdict else why_memory)
        flush_receipt(box, receipt)
        print("%s refused: %s" % (P, receipt["refused"]))
        return _emit(box, "refused", reason=receipt["refused"], plan=plan)
    receipt["completed"] = True
    receipt["finished_phase"] = "add"
    try:
        _sweep_retired_folders(box, receipt)
    except Exception as exc:  # noqa: BLE001 - fail closed, never hide it
        receipt["completed"] = False
        flush_receipt(box, receipt)
        print("%s failed: retention sweep: %s" % (P, exc))
        return _emit(box, "failed", reason="retention sweep failed: %s" % exc,
                     plan=plan)
    flush_receipt(box, receipt)
    print("%s added %d head(s)" % (P, len(receipt["added"])))
    return _emit(box, "added", plan=plan)


# ─── the planner: CORE-04 and only CORE-04 (WS1 item 2) ────────────────────
GROUPS = HERE.parent / "department-groups.json"


def planner_missing():
    return roster is None or not hasattr(roster, "roster")


def plan_roster(state, cfg, jobs=None, live=None, departments_dir=None):
    """CORE-04's roster, or ``None`` with no planner. The second copy is gone."""
    if planner_missing():
        return None
    try:
        rows = roster.roster(state, live if live is not None else roster.read_live_roster(cfg),
                             cfg, jobs=jobs, departments_dir=departments_dir)
    except TypeError:
        # CORE-04 without the jobs parameter: the plan still binds, folding waits.
        rows = roster.roster(state, live if live is not None else roster.read_live_roster(cfg),
                             cfg)
        if jobs is None:
            rows = dict(rows)
            rows["retire_allow_list"] = []
    return {"heads": rows.get("heads", []), "custom_heads": rows.get("custom_heads", []),
            "retire_allow_list": rows.get("retire_allow_list", []),
            "kept": rows.get("kept", []),
            "expected_agents": rows.get("expected_agents", []),
            "fold": rows.get("fold", []),
            "held": rows.get("held", []),
            "client_owned": rows.get("client_owned", []),
            "move_bindings": rows.get("move_bindings", []),
            "move_jobs": rows.get("move_jobs", []),
            "removed_departments": rows.get("removed_departments", []),
            "unknown_departments": rows.get("unknown_departments", []),
            # F2/F3 (Fable Dec 21): the honest plan keys -- extras block
            # completion; unknown_agents are listed and reported; a kept-three
            # id with no folder is dropped from expected and says why.
            "extras": rows.get("extras", []),
            "unknown_agents": rows.get("unknown_agents", []),
            "kept_no_folder": rows.get("kept_no_folder", []),
            "departments_dir": str(departments_dir[0]) if isinstance(departments_dir, (list, tuple)) and departments_dir else (str(departments_dir) if departments_dir else "")}


def planner_name():
    return "core_roster" if not planner_missing() else "missing"


def _retire_candidates(box, state, plan=None):
    """(allow, kept) -- the fold list, every line enforced here as well."""
    cfg = box.cfg()
    rows = plan if plan is not None else plan_roster(state, cfg)
    if rows is None:
        return [], [{"id": "", "reason": "planner missing"}]
    # Item 6: a job owner is NOT kept for owning a job — its job moves to the
    # head first and then the agent folds. The only reasons a shipped agent is
    # kept are the two fixed ones (check A3).
    allow, kept = [], []
    owned = {str(a).lower() for a in (rows.get("client_owned") or [])}
    for agent_id in rows.get("retire_allow_list", []):
        # Z05 B3: the planner's disposition is the one that counts. An id it
        # proved to be the client's is never folded here, whatever this list
        # says — a stale or tampered allow-list cannot reclassify it.
        if str(agent_id).lower() in owned:
            kept.append({"id": agent_id, "kind": "agent",
                         "reason": "client-owned"})
            continue
        if agent_id in FORBIDDEN:
            kept.append({"id": agent_id, "kind": "agent", "reason": (
                DESK_REASON if agent_id == DESK_AGENT else "kept by name")})
            continue
        allow.append(agent_id)
    kept += [row for row in (rows.get("kept") or []) if row.get("id")]
    return allow, kept


# ─── convert: one phase, per department in id order (WS1 item 10) ──────────
def _depth(cfg):
    return len(_live_ids(cfg))


def _binding_owners(record, *extra):
    """Owner ids a journal record's occurrence count may address (Z06-D1)."""
    owners = {str(record.get("from") or record.get("agentId") or ""),
              str(record.get("to") or "")}
    owners.update(str(o) for o in extra if o)
    return owners


def _move_bindings(box, agent_id, head_id, journal=None):
    """Item 5: each binding names the head, written, then re-read and proven.

    Z06 B3: rows are located by their stable key (match + non-owner body) with
    multiplicity, never by array position alone, so a reordered settings file
    cannot make a move rewrite somebody else's binding. Only the rows the plan
    owns are rewritten — a shared account or an unrelated default keeps its
    own ``agentId`` — and array order is preserved (precedence is positional).

    Z06-D4: ``journal`` (a callable taking the planned rows) flushes the plan
    to the receipt BEFORE the settings write, so a kill between the write and
    the post-move flush still leaves every moved row rollbackable.
    """
    rows = _binding_plan(box, agent_id, head_id)
    if not rows:
        return True, "", []
    if journal is not None:
        journal(rows)
    # Z06-D1: locate by agent-owned occurrence only (+ ownerless default);
    # a head twin never counts. Sequential folds sharing a key stay disjoint
    # because each fold's plan counts only its own agent's rows.
    owners = {agent_id}  # ownerless default never counts (Z06-D1)

    def mutate(c):
        live = c.get("bindings") or []
        # Snapshot target indexes first (Z06-D1): flipping a row to the head
        # mid-loop would shift the agent-owned occurrence count for twins.
        targets = []
        for r in rows:
            index, row = _binding_locate(live, r, owners=owners)
            if index is None:
                raise Failed("binding %s vanished before the move" % r["key"][:80])
            if str(row.get("agentId") or "") != agent_id:
                raise Failed("binding %s is no longer owned by %s"
                             % (r["key"][:80], agent_id))
            targets.append((r, index))
        for r, index in targets:
            live[index]["agentId"] = head_id
            r["index"] = index
        return True

    _config_write(box, mutate)
    try:
        fresh = load_config_strict(box.config)
    except ValueError as exc:
        return False, "settings unreadable after the binding move: %s" % exc, rows
    bindings = fresh.get("bindings") or []
    # Z06-D1r verify: per-key head count grew by exactly the planned rows,
    # and every planned row now names the head with its recorded key.
    # (Positional head_before+occurrence equality assumed pre-existing head
    # rows sort before moved rows; a twin after the moved row broke that.)
    planned_by_key = {}
    for r in rows:
        planned_by_key[r["key"]] = planned_by_key.get(r["key"], 0) + 1
    for key, n in planned_by_key.items():
        have = len(_binding_positions(bindings, key, owners={head_id}))
        have_before = next(r["head_before"] for r in rows if r["key"] == key)
        if have != have_before + n:
            return False, "binding %s head count %d, expected %d" % (
                key[:80], have, have_before + n), rows
    for r in rows:
        idx = r.get("index")
        if not (isinstance(idx, int) and 0 <= idx < len(bindings)):
            return False, "binding %d does not name %s" % (idx, head_id), rows
        row = bindings[idx]
        if _binding_key(row) != r["key"] or \
                str(row.get("agentId") or "") != head_id:
            return False, "binding %d does not name %s" % (idx, head_id), rows
    if journal is not None:
        journal(rows)
    return True, "", rows


def _bindings_prove(box, head_id, moved):
    try:
        fresh = load_config_strict(box.config)
    except ValueError as exc:
        return False, str(exc)
    bindings = fresh.get("bindings") or []
    for r in moved:
        if not isinstance(r, dict):
            continue
        # Z06-D1: verify by exact index when the journal recorded one, else
        # by head_before + occurrence position (receipts predating head_before).
        idx = r.get("index")
        if isinstance(idx, int) and 0 <= idx < len(bindings) and \
                _binding_key(bindings[idx]) == str(r.get("key") or ""):
            if str(bindings[idx].get("agentId") or "") != head_id:
                return False, "binding lost"
            continue
        key = str(r.get("key") or "")
        hits = _binding_positions(bindings, key, owners={head_id}) if key else []
        pos = (r.get("head_before", 0) if isinstance(r.get("head_before"), int) else 0) \
            + (r.get("occurrence", 0) if isinstance(r.get("occurrence"), int) else 0)
        if pos >= len(hits):
            return False, "binding lost"
    return True, ""


def _bindings_undo(box, agent_id, moved):
    """Put back only the rows still owned by the fold; hold the rest (Z06 B4).

    An exact success (already ``agent_id``) is skipped. A row a later user edit
    re-pointed, changed or removed is left exactly as it is and reported, so an
    undo never overwrites a newer independent edit.
    """
    def back(c):
        live = c.get("bindings") or []
        for r in moved:
            if not isinstance(r, dict):
                continue
            # Z06-D1: undo only the exact journal index. A head twin or a
            # later edit at that index is held, never rewritten.
            idx = r.get("index")
            if not (isinstance(idx, int) and 0 <= idx < len(live)):
                r["undo"] = "row gone; left as found"
                continue
            row = live[idx]
            if _binding_key(row) != str(r.get("key") or ""):
                r["undo"] = "row changed since the move; left as found"
                continue
            owner = str(row.get("agentId") or "")
            if owner == agent_id:
                r["undo"] = "already restored"
                continue
            if owner != str(r.get("to") or ""):
                r["undo"] = "re-pointed by a later edit to %s; left as found" % owner
                continue
            row["agentId"] = agent_id
            r["undo"] = "restored"
        return True

    _config_write(box, back)


def _cron_set_enabled(job_id, want, box=None):
    """Enable or disable one job through the gateway's own ``cron enable``/``cron disable``."""
    exe = _openclaw()
    if not exe:
        return False, "openclaw CLI not found"
    verb = "enable" if want else "disable"
    env = _cron_env(box) if getattr(box, "root", None) is not None else {}
    code, out = _run([exe, "cron", verb, str(job_id)], timeout=30, env_extra=env)
    return code == 0, (out or "cron %s" % verb)[-200:]


def _cron_store_job(box, job_id):
    """The state-store row for a job (carries inferenceBinding and payload.model), or None."""
    root = getattr(box, "root", None)
    if root is None:
        return None
    try:
        store_jobs, ok = _cron_list_from_db(box)
    except (OSError, TypeError):
        return None
    if not ok:
        return None
    return next((j for j in store_jobs if _job_key(j) == str(job_id)), None)


def _cron_dup_fingerprint(job, mask=()):
    """Fingerprint for duplicate detection: _cron_fingerprint minus owner/enabled.

    The Agent id and name are masked out of the payload text; an ``every``
    schedule keeps its interval (anchors differ by creation time) so a 6-hour
    heartbeat never collides with an hourly one.
    """
    fp = _cron_fingerprint(job)
    for key in ("owner", "enabled"):
        fp.pop(key, None)
    sched = job.get("schedule") if isinstance(job.get("schedule"), dict) else {}
    if not fp.get("schedule") and sched:
        fp["schedule"] = json.dumps(
            {k: sched[k] for k in ("kind", "expr", "everyMs", "at", "tz")
             if sched.get(k) is not None}, sort_keys=True, default=str) or None
    payload = fp.get("payload") or ""
    for token in mask:
        if token:
            payload = payload.replace(str(token), "<masked>")
    fp["payload"] = payload or None
    if fp.get("schedule") is None and fp.get("payload") is None:
        return None  # nothing to compare: never a duplicate on missing data
    return json.dumps(fp, sort_keys=True, default=str)


def _cron_disable_duplicates(box, head_id, jobs, moved_ids, disabled=None):
    """H3: keep one enabled job per duplicate group on the head, disable the rest.

    Groups the head's enabled jobs by schedule+payload with agent id and name
    masked; a group of two or more that includes a moved job keeps one enabled
    (a pre-existing head job first, else the first moved) and disables every
    other member through ``openclaw cron disable``. Never deletes; each
    disabled row is recorded as ``{id, name}`` in ``disabled`` for rollback.
    Returns (ok, why).
    """
    dflt = _box_default_agent(box)
    moved_ids = {str(x) for x in moved_ids}
    heads = [j for j in jobs
             if _job_runs_as(j, dflt).lower() == head_id.lower()
             and _job_enabled(j) is True]
    mask_by_id = {}
    for j in heads:
        mask_by_id[_job_key(j)] = [head_id, _job_agent(j), j.get("name"), j.get("displayName")]
    groups = {}
    for j in heads:
        key = _cron_dup_fingerprint(j, mask_by_id.get(_job_key(j), ()))
        if key is None:
            continue  # nothing to compare: never a duplicate on missing data
        groups.setdefault(key, []).append(j)
    for members in groups.values():
        if len(members) < 2 or not any(_job_key(j) in moved_ids for j in members):
            continue
        keep = next((j for j in members if _job_key(j) not in moved_ids), members[0])
        for j in members:
            if j is keep:
                continue
            key = _job_key(j)
            good, detail = _cron_set_enabled(key, False, box)
            if not good:
                return False, "duplicate job not disabled: %s (%s)" % (
                    j.get("name") or key, str(detail).strip())
            if disabled is not None:
                disabled.append({"id": key, "name": str(j.get("name") or key)})
    return True, ""


def _move_jobs(box, agent_id, head_id, failed=None, disabled_duplicates=None):
    """Item 6: re-point each job with the installed build's own command, then prove it.

    Z06 B1/B2: the list is the whole cross-checked inventory (``_cron_inventory``),
    so disabled jobs are moved too and an unexplained CLI/store disagreement
    refuses the migration instead of moving from a short list. H4: a move that
    flips a job's enabled bit is re-applied to its before value and re-proven.
    H3: after the move, duplicate enabled jobs on the head (schedule + payload
    with agent id and name masked) are reduced to one, the rest disabled and
    recorded in ``disabled_duplicates``; nothing is ever deleted.
    """
    jobs, ok, why = _cron_inventory(box)
    if not ok:
        return False, "scheduled jobs unread: %s" % (why or "unreadable"), []
    dflt = _box_default_agent(box)
    owned = [j for j in jobs if _job_runs_as(j, dflt).lower() == agent_id.lower()]
    store_by_key = None
    if getattr(box, "root", None) is not None and any(
            _cron_inference_binding(j) is None for j in owned):
        try:
            srows, sok = _cron_list_from_db(box)
        except (OSError, TypeError):
            srows, sok = [], False
        if sok:
            store_by_key = {_job_key(j): j for j in srows}
    moved, first_bad, before_enabled = [], "", {}
    for job in owned:
        key = _job_key(job)
        name = str(job.get("name") or key)
        if store_by_key is not None and _cron_inference_binding(job) is None:
            store_row = store_by_key.get(key)
            if store_row is not None and isinstance(store_row.get("inferenceBinding"), dict):
                job = dict(job, inferenceBinding=store_row["inferenceBinding"])
        good, detail = _cron_repoint(key, head_id, box, job=job)
        if not good:
            if failed is not None:
                failed.append({"name": name, "id": key, "from": agent_id, "to": head_id,
                               "error": str(detail).strip()})
            # Item 34: keep going so every job is tried in one pass.
            first_bad = first_bad or "scheduled job not moved: %s (%s)" % (name, str(detail).strip())
            continue
        before_enabled[key] = _job_enabled(job)
        moved.append({"name": name, "id": key, "from": agent_id, "to": head_id})
    if first_bad:
        return False, first_bad, moved
    if moved:
        jobs2, ok2, why2 = _cron_inventory(box)
        if not ok2:
            return False, "scheduled jobs unread after the move: %s" % (why2 or "unreadable"), moved
        by_key = {_job_key(j): j for j in jobs2}
        reapplied = False
        for m in moved:
            now = by_key.get(m["id"])
            if now is None or _job_agent(now) != head_id \
                    or _cron_session_agents(now) - {head_id}:
                return False, "scheduled job not proven: %s" % m["name"], moved
            want = before_enabled.get(m["id"])
            got = _job_enabled(now)
            if want is not None and got is not None and got != want:
                good_e, detail_e = _cron_set_enabled(m["id"], want, box)
                if not good_e:
                    return False, "scheduled job enabled state not re-applied: %s (%s)" % (
                        m["name"], str(detail_e).strip()), moved
                reapplied = True
        if reapplied:
            jobs3, ok3, why3 = _cron_inventory(box)
            if not ok3:
                return False, "scheduled jobs unread after re-applying enabled: %s" % (
                    why3 or "unreadable"), moved
            by_key = {_job_key(j): j for j in jobs3}
            for m in moved:
                want = before_enabled.get(m["id"])
                got = _job_enabled(by_key.get(m["id"]))
                if want is not None and got is not None and got != want:
                    return False, "scheduled job enabled state not proven: %s" % m["name"], moved
        jobs_now = list(by_key.values()) if reapplied else jobs2
        dup = []
        ok_dup, why_dup = _cron_disable_duplicates(
            box, head_id, jobs_now, [m["id"] for m in moved], disabled=dup)
        if not ok_dup:
            return False, why_dup, moved
        if disabled_duplicates is not None:
            disabled_duplicates.extend(dup)
    return True, "", moved


def _job_target_for(owner, live, ceo):
    """G2: the live successor a job owned by a non-live id re-points to, or None.

    The alias map first (core_roster._head_for): dept-* specialties fold into
    their head, junk ids into dept-general-task. The legacy CEO ids (main /
    master-orchestrator when the box runs a different CEO) go to the live CEO
    only when the CEO is a resolved, different agent. Anything the alias map
    cannot place is left alone (a client's own job is never guessed at)."""
    owner_s = str(owner or "").strip()
    if not owner_s:
        return None
    low = owner_s.lower()
    if low in {str(x).lower() for x in live}:
        return None
    if low in ("main", "master-orchestrator", "dept-ceo") and ceo and str(ceo).lower() != low \
            and str(ceo).lower() in {str(x).lower() for x in live}:
        return str(ceo)
    if low in {str(x).lower() for x in KEPT_THREE}:
        return None  # a kept id that is not live has no auto-successor
    head = _head_for(owner_s[5:] if low.startswith("dept-") else owner_s, _table())
    if not head and roster is not None:
        try:
            info = roster.resolve_ours(owner_s, _table())
        except Exception:  # noqa: BLE001 - an unreadable resolver never guesses
            info = {}
        if info.get("kind") == "junk":
            head = GENERAL_ID
    if head and head.lower() in {str(x).lower() for x in live} and head.lower() != low:
        return head
    return None


def _repoint_dead_jobs(box, receipt):
    """G2: before the routing walk is judged, re-point every scheduled job whose
    owner is a non-live id to its live successor (alias map / live CEO). Never
    deletes. Reuses ``_move_jobs``' own proof (owner, session, enabled state,
    duplicates kept). Records each move in ``receipt['jobs_moved']``
    [{'id','name','from','to'}] for rollback. Returns moved count."""
    if repair is None:
        return 0
    jobs, ok, _why = _cron_inventory(box)
    if not ok:
        return 0
    cfg = box.maybe_cfg() or {}
    live = set(_live_ids(cfg))
    if not live:
        return 0
    ceo = ""
    try:
        ceo = roster.resolve_ceo_id(cfg) if roster is not None else ""
    except Exception:  # noqa: BLE001 - no CEO resolve, main jobs stay unless alias knows them
        ceo = ""
    dflt = _box_default_agent(box)
    by_owner = {}
    for job in jobs:
        owner = _job_runs_as(job, dflt)
        if owner and owner.lower() not in {x.lower() for x in live}:
            by_owner.setdefault(owner, []).append(job)
    moved_all = []
    for owner, _rows in sorted(by_owner.items()):
        target = _job_target_for(owner, live, ceo)
        if not target:
            continue
        good, _detail, moved = _move_jobs(box, owner, target)
        # record what actually moved even when a later proof failed: every moved
        # row needs its rollback record (from -> to).
        for m in moved:
            row = {"id": m.get("id"), "name": m.get("name"), "from": m.get("from"), "to": m.get("to")}
            if not any(isinstance(r, dict) and r.get("id") == row["id"] and r.get("to") == row["to"]
                       for r in receipt.get("jobs_moved") or ()):
                receipt.setdefault("jobs_moved", []).append(row)
        moved_all.extend(moved)
    if moved_all:
        flush_receipt(box, receipt)
    return len(moved_all)


def _repoint_dead_bindings(box, receipt):
    """U35: move every binding whose owner is not live to the live agent on record for it.

    A fold moves only the bindings of the agent it folds, so a binding left on an id
    that is already gone kept condition 4 red on every run. The target is the head this
    receipt folded the id into, else ``_job_target_for`` (legacy CEO id, alias map); an
    id with neither, or one the client owns, is left for the proof to name. The move is
    undone with its retired row, or by a full rollback when the id has none
    (``receipt['bindings_repointed']``). Never deletes a binding. Returns moved count."""
    cfg = box.maybe_cfg() or {}
    live = _live_ids_lower(cfg)
    moved = 0
    for owner in sorted({_binding_owner(b) for b in cfg.get("bindings") or []}):
        low = owner.lower()
        if not low or low in live or (
                roster is not None and roster._client_owned_ids(box.st(), {low: (owner, None)})):
            continue
        row = next((r for r in receipt.get("retired") or [] if isinstance(r, dict) and r.get("done")
                    and not r.get("restored") and str(r.get("id") or "").lower() == low), None)
        head = str((row or {}).get("head") or "")
        target = head if head.lower() in live else _job_target_for(owner, live, _ceo_id(cfg))
        if not target:
            continue
        store, key = (receipt, "bindings_repointed") if row is None else (row, "bindings_moved")
        kept = list(store.get(key) or [])

        def journal(planned):  # on disk before the settings write (Z06-D4); a retried move is one record
            again = {(r["key"], r["index"]) for r in planned}
            store[key] = [r for r in kept if (r.get("key"), r.get("index")) not in again] + planned
            flush_receipt(box, receipt)

        ok, why, rows = _move_bindings(box, owner, target, journal=journal)
        if not ok:
            raise Failed(why)
        moved += len(rows)
    return moved


def _board_path(box):
    """The Command Center board, or None when there is none or two boards cannot be told apart
    (the routing walk and the proof name them; nothing is written to either)."""
    if repair is None:
        return None
    try:
        return repair.find_cc_db(box.root, box.st())
    except repair.BoardUnproven:
        return None

def _board_tasks_for(box, agent_id, head_id):
    """A4 step 3 / G2: open Command Center task rows still assigned to the
    retiring agent, as [{task, from, to}]. Read-only; [] when no board.
    Only rows on the RETIRING id are recorded, so --rollback never touches a
    task that was already the head's."""
    if repair is None:
        return []
    # ponytail: minimal box stubs (unit tests) have no root; treat as no board.
    # upgrade: give the stub a root if a test needs real board rows.
    if not getattr(box, "root", None):
        return []
    db_path = _board_path(box)
    if not db_path:
        return []
    import sqlite3
    con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        if not {"id", "assigned_agent_id"} <= cols:
            return []
        status_q = (" AND lower(coalesce(t.status,'')) NOT IN ('done','cancelled','completed')"
                    if "status" in cols else "")
        rows = con.execute(
            "SELECT t.id FROM tasks t WHERE lower(coalesce(t.assigned_agent_id,'')) = ?" + status_q,
            (str(agent_id).lower(),)).fetchall()
        return [{"task": str(r[0]), "from": agent_id, "to": head_id} for r in rows if r and r[0]]
    except Exception:  # noqa: BLE001 - a board read never blocks a fold
        return []
    finally:
        con.close()


def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _mark_retired(state, agent_id, head_id=""):
    """D2: record a converter fold so the planner never re-adds a folded dept.

    Appends {"id", "slug", "head", "utc"} to state["convertRetired"] once per
    id. This is a machine list (not an owner decline), so the roster honours
    it for custom heads only, never for a standard head (D4).
    """
    rows = state.get("convertRetired")
    if not isinstance(rows, list):
        rows = []
    agent_id = str(agent_id or "").strip()
    if not agent_id:
        return
    slug = agent_id[5:] if agent_id.startswith("dept-") else agent_id
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or "") == agent_id:
            if head_id and not row.get("head"):
                row["head"] = head_id
            state["convertRetired"] = rows
            return
    rows.append({"id": agent_id, "slug": slug, "head": str(head_id or ""), "utc": _utc_now()})
    state["convertRetired"] = rows


def _unmark_retired(state, agent_id):
    """D2: a rolled-back fold leaves convertRetired (it is live again)."""
    agent_id = str(agent_id or "").strip().lower()
    slug = agent_id[5:] if agent_id.startswith("dept-") else agent_id
    rows = state.get("convertRetired")
    if not isinstance(rows, list):
        return
    keep = []
    for row in rows:
        if isinstance(row, dict):
            rid = str(row.get("id") or "").strip().lower()
            rslug = str(row.get("slug") or "").strip().lower()
            if rid in (agent_id, slug) or rslug in (agent_id, slug) \
                    or "dept-%s" % rslug in (agent_id, slug):
                continue
        elif str(row).strip().lower() in (agent_id, slug):
            continue
        keep.append(row)
    state["convertRetired"] = keep


def _keep_agent(state, agent_id, reason, by="operator"):
    """D3: record a named keep in state["keptAgents"] (no duplicates)."""
    rows = state.get("keptAgents")
    if not isinstance(rows, list):
        rows = []
    agent_id = str(agent_id or "").strip()
    if not agent_id:
        return
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or "") == agent_id:
            if reason:
                row["reason"] = str(reason)
            row.setdefault("by", by)
            row.setdefault("utc", _utc_now())
            state["keptAgents"] = rows
            return
    rows.append({"id": agent_id, "reason": str(reason or ""), "by": str(by or ""),
                 "utc": _utc_now()})
    state["keptAgents"] = rows


def _unkeep_agent(state, agent_id):
    """D3: drop a keptAgents row by id."""
    agent_id = str(agent_id or "").strip().lower()
    rows = state.get("keptAgents")
    if not isinstance(rows, list):
        return
    state["keptAgents"] = [
        row for row in rows
        if str((row.get("id") if isinstance(row, dict) else row) or "").strip().lower() != agent_id]


def _keep_command(box, agent_id, reason, unkeep=False):
    """D3: --keep ID --reason TEXT / --unkeep ID, on the live roster only."""
    agent_id = str(agent_id or "").strip()
    if not agent_id:
        return _emit(box, "refused", reason="--keep/--unkeep needs an id")
    live = {str(x).lower() for x in _live_ids(box.maybe_cfg())}
    if unkeep:
        def drop(st):
            _unkeep_agent(st, agent_id)
        _state_update(box, drop)
        print("%s unkept %s" % (P, agent_id))
        return 0
    if agent_id.lower() not in live:
        print("%s refused: --keep id is not live: %s" % (P, agent_id))
        return _emit(box, "refused", reason="keep id not live: %s" % agent_id)
    def keep(st):
        _keep_agent(st, agent_id, reason)
    _state_update(box, keep)
    print("%s kept %s (%s)" % (P, agent_id, reason or "no reason given"))
    return 0


def _finish_gone_rows(box, receipt, only=None):
    """Finish every not-done row whose agent already left the roster; return the ids.

    The row is flushed BEFORE the delete, so an agent that is gone while its row
    is not done was deleted by an earlier pass: a killed run (item 14), or a
    delete that landed after its poll budget (U25). Never issues a delete.
    """
    live = {str(x).lower() for x in _live_ids(box.cfg())}
    finished = []
    for row in receipt.get("retired") or []:
        agent_id = str(row.get("id") or "")
        if row.get("done") or not isinstance(row.get("entry"), dict) \
                or agent_id.lower() in live or (only and agent_id != only):
            continue
        head_id = str(row.get("head") or "")
        successor = head_id or (GENERAL_ID if row.get("junk") and GENERAL_ID.lower() in live else "")
        if successor and not row.get("delegation_retargeted"):
            moved_ref = []
            _config_write(box, lambda c: bool(moved_ref.extend(
                _retarget_delegation(c, {agent_id: successor}, record=True))) or True)
            if moved_ref:
                row["delegation_retargeted"] = moved_ref
                if not head_id:
                    row["rerouted_to"] = successor
        row["done"] = True
        row.pop("restored", None)
        row.pop("delete_pending", None)
        _state_update(box, lambda st: _mark_retired(st, agent_id, head_id))
        flush_receipt(box, receipt)
        _journal_finish_retirement(box, agent_id)
        _scrub_retired_from_backups(box, [agent_id])
        try:
            arc = _archive_agent_folder(box, agent_id, head_id=head_id, receipt=receipt)
        except Refused as exc:  # the catch-up archives it on a later pass
            row["archive_refused"] = str(exc)
        else:
            if arc:
                _annotate_archived(receipt, [arc])
        flush_receipt(box, receipt)
        print("%s retire %s: already deleted, finished without a new delete" % (P, agent_id), flush=True)
        finished.append(agent_id)
    return finished

def _fold_one(box, receipt, agent_id, head_id):
    """One agent: record, move bindings, move jobs, remove, prove. Never blind."""
    junk = not str(head_id or "").strip()  # U24: junk ids retire, never fold into a head
    # A4 step 3 / G2: record the open Command Center task owners moving off
    # this agent's cards (row tasks_moved) so --rollback --only puts them back.
    _tasks_before = [] if junk else _board_tasks_for(box, agent_id, head_id)
    active, unreadable = _active_recently({agent_id})
    if unreadable:
        return "retire-pending", "sessions unreadable; activity unknown, kept: %s" % agent_id
    if agent_id in active:
        return "retire-pending", "agent active in the last 15 minutes: %s" % agent_id
    cfg = box.cfg()
    conn_head = head_id
    if junk:
        live_now = {str(x).lower() for x in _live_ids(cfg)}
        conn_head = GENERAL_ID if str(GENERAL_ID).lower() in live_now else ""
    entry = _entry(cfg, agent_id)
    if not isinstance(entry, dict):
        # Z11-D1R resume sweep: a prior run deleted this agent but died (or
        # its archive refused) before the delegation retarget was recorded.
        # The entry is gone, so the fold below can never run; finish the
        # delegation part here from the receipt row instead of stranding
        # live allow lists naming a dead id forever. Idempotent: rows that
        # already recorded the retarget (or never had one to record) no-op.
        row = next((r for r in receipt.setdefault("retired", []) if r.get("id") == agent_id), None)
        if junk:
            if row is not None and row.get("done") is not True:
                row["done"] = True
                row.pop("restored", None)
                _state_update(box, lambda st: _mark_retired(st, agent_id, ""))
                flush_receipt(box, receipt)
            return "ok", "already gone"
        head = str((row or {}).get("head") or head_id or "")
        if row is not None and head and row.get("done") is not True \
                and not row.get("delegation_retargeted"):
            moved_ref = []
            _config_write(box, lambda c: bool(moved_ref.extend(
                _retarget_delegation(c, {agent_id: head}, record=True))) or True)
            if moved_ref:
                row["delegation_retargeted"] = moved_ref
            row["done"] = True
            _state_update(box, lambda st: _mark_retired(st, agent_id, head))
            flush_receipt(box, receipt)
        return "ok", "already gone"
    row = next((r for r in receipt.setdefault("retired", []) if r.get("id") == agent_id), None)
    if row is None:
        row = {"id": agent_id, "done": False}
        receipt["retired"].append(row)
    row["entry"] = json.loads(json.dumps(entry))
    row["old_model"] = entry.get("model")
    row["head"] = head_id
    if junk:
        row["junk"] = True
    if _tasks_before:
        known = {str(m.get("task")) for m in (row.get("tasks_moved") or []) if isinstance(m, dict)}
        row["tasks_moved"] = list(row.get("tasks_moved") or []) + [
            m for m in _tasks_before if str(m.get("task")) not in known]

    def _journal_bindings(planned):
        # Z06-D4: the planned rows hit the disk before the settings write.
        row["bindings_moved"] = planned
        flush_receipt(box, receipt)

    if conn_head:
        ok, detail, moved_b = _move_bindings(box, agent_id, conn_head, journal=_journal_bindings)
    else:
        ok, detail, moved_b = True, "", []
        if any(isinstance(b, dict) and str(b.get("agentId") or "") == agent_id
               for b in (cfg.get("bindings") or [])):
            row["done"] = False
            flush_receipt(box, receipt)
            return "retire-pending", "no live head for binding(s) of %s" % agent_id
    # Z06-D4: an empty plan on retry (kill after the settings write) must not
    # erase the pre-write journal; keep/merge the recorded rows instead.
    if moved_b or not row.get("bindings_moved"):
        row["bindings_moved"] = moved_b
    else:
        prev = {str(r.get("key") or "") + "#" + str(r.get("occurrence")): r
                for r in row["bindings_moved"] if isinstance(r, dict)}
        # Rows already naming the head prove the move landed; keep them
        # rollbackable. A plan that genuinely never existed stays empty.
        _cfg_bindings = box.cfg().get("bindings") or []
        keep = [r for r in row["bindings_moved"] if isinstance(r, dict)
                and isinstance(r.get("index"), int)
                and 0 <= r["index"] < len(_cfg_bindings)
                and str(_cfg_bindings[r["index"]].get("agentId") or "") == conn_head
                and _binding_key(_cfg_bindings[r["index"]]) == str(r.get("key") or "")]
        if keep:
            row["bindings_moved"] = keep
            moved_b = keep
        else:
            row["bindings_moved"] = []
    flush_receipt(box, receipt)  # receipt on disk BEFORE anything is removed
    if not ok:
        return "failed", detail
    not_moved = []
    dup_disabled = []
    if conn_head:
        ok, detail, moved_j = _move_jobs(box, agent_id, conn_head, failed=not_moved,
                                         disabled_duplicates=dup_disabled)
    else:
        ok, detail, moved_j = True, "", []
    if row.get("delete_pending"):
        # U25: jobs moved by the pass whose delete is still pending stay rollbackable.
        _again = {j.get("id") for j in moved_j}
        moved_j = [j for j in row.get("jobs_moved") or [] if j.get("id") not in _again] + moved_j
    row["jobs_moved"] = moved_j
    row["jobs_not_moved"] = not_moved
    if dup_disabled:
        row["jobs_disabled_duplicates"] = dup_disabled
    if "operator question:" in str(detail):
        if str(detail) not in _OPERATOR_NOTES:
            _OPERATOR_NOTES.append(str(detail))
        print("%s %s" % (P, detail), flush=True)
    if not ok and moved_b:
        _bindings_undo(box, agent_id, moved_b)
        # Z06 B4: keep the before/after record (with each row's undo verdict)
        # in the journal; clearing it would erase what was moved and undone.
        flush_receipt(box, receipt)
    else:
        flush_receipt(box, receipt)
    if not ok:
        row["done"] = False
        return "retire-pending", detail
    # Z11-D1: NO delegation write here. The retarget lands only after the
    # delete and _bindings_prove succeed (below, beside row["done"]=True), so
    # a deferral at any return before that keeps naming this still-live agent.
    # BOX-HOTFIX H3 (a client 38 lost): never delete an agent whose jobs are
    # not provably moved. _move_jobs proved the move; re-list now and refuse
    # the delete if any job still names this agent (a cascade delete would
    # take the jobs with it -- exactly the 38 lost on a client). Z06 B1/B2: the
    # re-list is the same cross-checked inventory, so a short or disagreeing
    # read can never prove "no job left" and license the delete.
    _jobs_now, _jobs_ok_now, _jobs_why_now = _cron_inventory(box)
    if not _jobs_ok_now:
        row["done"] = False
        flush_receipt(box, receipt)
        return "retire-pending", "scheduled jobs unread before delete: %s (%s)" % (
            agent_id, _jobs_why_now or "unreadable")
    _dflt = _box_default_agent(box)  # item 43: agentless jobs resolve to the default agent
    _still = [j for j in _jobs_now if _job_runs_as(j, _dflt).lower() == agent_id.lower()]
    if _still:
        row["done"] = False
        flush_receipt(box, receipt)
        return "retire-pending", "scheduled job not moved: %s" % str(_still[0].get("name") or _job_key(_still[0]))
    _t0 = time.monotonic()
    # U25: an earlier pass's timed-out delete may have landed since. Off the
    # gateway list means it did: drop the stale config entry, no second delete.
    _gw = _gateway_agents() if row.get("delete_pending") else None
    if _gw is not None and agent_id.lower() not in {str(a).lower() for a in _gw}:
        _config_write(box, lambda c: _del_entry(c, agent_id))
        good, detail = True, "already gone from the gateway list"
    else:
        good, detail = gateway_delete(agent_id)
    # Item 52: delete takes ~89 s/agent on some Docker boxes; one flushed line
    # per agent keeps outer watchers from judging the run stalled.
    print("%s retire %s: %s after %ds" % (
        P, agent_id, "deleted" if good else "delete pending" if good is None else "delete failed",
        int(time.monotonic() - _t0)), flush=True)
    if good is None:
        row["delete_pending"] = True
        flush_receipt(box, receipt)
        return "retire-pending", "%s: %s" % (agent_id, detail)
    if not good:
        return "failed", "%s: %s" % (agent_id, detail)
    if isinstance(_entry(box.cfg(), agent_id), dict):
        # The gateway list confirmed the delete but the config roster still
        # names the agent: it is pending there, never a blind success.
        row["delete_pending"] = True
        flush_receipt(box, receipt)
        return "retire-pending", "%s still on the roster after delete" % agent_id
    good, detail = _bindings_prove(box, conn_head or head_id, moved_b)
    if not good:
        # Item 5: a binding lost after the delete is restored and reported
        # failed — the agent's entry comes back, its bindings come back.
        _restore_fold(box, row, agent_id, moved_b, moved_j)
        return "failed", "%s %s (restored)" % (agent_id, detail)
    # Z11-D1R: the agent is deleted and proved gone. Retarget NOW, before the
    # F1/G4/R1 steps below: those steps can refuse (archive precondition,
    # stamp write) after the delete, and a Refused return must not strand
    # live allow lists naming a dead id with no resume or rollback path.
    # The write is recorded on this row, so --rollback restores the exact
    # before lists whether or not the archive later lands; a rerun that
    # finds the entry gone still completes the remaining fold steps via
    # the already-gone sweep, and the catch-up archives the folder.
    if conn_head:
        moved_ref = []
        _config_write(box, lambda c: bool(moved_ref.extend(
            _retarget_delegation(c, {agent_id: conn_head}, record=True))) or True)
        if moved_ref:
            row["delegation_retargeted"] = moved_ref
            if junk:
                row["rerouted_to"] = conn_head
    row["done"] = True
    row.pop("restored", None)  # a finished fold clears a stale restore flag
    row.pop("delete_pending", None)
    # D2: the department stays retired -- nothing re-adds it on a later run.
    _state_update(box, lambda st: _mark_retired(st, agent_id, head_id))
    flush_receipt(box, receipt)
    # F1 (rerun2 item 1): a successful delete leaves a 'retiring' journal row.
    # The gateway refuses to start while that row exists for a configured id;
    # the config entry is already gone, so finish the retirement by clearing
    # the row before marking done. Atomic unit = this fold step + receipt.
    _journal_finish_retirement(box, agent_id)
    # G4 (rerun3 items 4+7): same fold step, scrub the restorable copies so
    # a size-drop restore can never resurrect this deleted agent.
    _scrub_retired_from_backups(box, [agent_id])
    # R1: same atomic fold step -- move (never delete) the retired folder to
    # agents-retired/<id>/ so the app stops listing it, bytes intact.
    try:
        _arc = _archive_agent_folder(box, agent_id, head_id=head_id, receipt=receipt)
    except Refused as exc:
        # Z11-D1R: the fold is done (delete proved, delegation retargeted +
        # recorded above); only the folder move refused. Keep done=True so
        # --rollback can restore, and leave the shaped folder for the
        # _pending_retired_folders catch-up on the next apply. Never flip
        # done back: a done=False row whose entry is gone is unreachable by
        # resume ("already gone") and by _restore_fold, stranding the ids.
        row["archive_refused"] = str(exc)
        flush_receipt(box, receipt)
        return "failed", "%s archive refused: %s" % (agent_id, exc)
    if _arc:
        row["archived"] = _arc["to"]
        row["archived_from"] = _arc["from"]
        row["archived_to"] = _arc["to"]
        row["archived_stamp"] = _arc["stamp"]
        if _arc.get("moved_epoch"):
            row["archived_moved_epoch"] = _arc["moved_epoch"]
        if _arc.get("carried"):
            row["archived_carried"] = _arc["carried"]
        print("%s archived retired folder %s -> %s (%d carried)"
              % (P, _arc["from"], _arc["to"], len(_arc.get("carried") or ())))
    return "ok", ""


def _mark_row_restored(row, now=None):
    """A4 step 1: a restored row is no longer done and keeps its archive paths
    for audit (archived_history) instead of a dead archived_to."""
    now = now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    hist = list(row.get("archived_history") or [])
    arch = {k: row.pop(k) for k in list(row) if k.startswith("archived") and k != "archived_history"}
    if arch:
        arch["utc"] = now
        hist.append(arch)
    if hist:
        row["archived_history"] = hist
    row["done"] = False
    row.pop("delete_pending", None)
    row["restored"] = True
    row["restored_utc"] = now
    row.pop("archived_to", None)
    return row


def _reconcile_receipt_rows_with_live(box, receipt):
    """A4 step 6: any retired row whose id is live in openclaw.json AND whose
    folder is in agents/ is a rollback done before this fix; treat it like one.
    Returns the changed ids."""
    cfg = box.maybe_cfg() or {}
    live = {str(x).lower() for x in _live_ids(cfg)}
    changed = []
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for row in (receipt or {}).get("retired") or []:
        if not isinstance(row, dict) or not row.get("done"):
            continue
        aid = str(row.get("id") or "")
        if not aid or aid.lower() not in live:
            continue
        if _folder_shaped(Path(box.agents) / aid):
            archived_to = row.get("archived_to")
            _mark_row_restored(row, now)
            _drop_obligation(box, aid, archived_to)
            changed.append(aid)
    if changed:
        print("%s live again with its own folder since it was retired, receipt row marked restored: %s"
              % (P, ", ".join(changed)))
    return changed


def _rollback_cc(box, receipt, ids):
    """A4 step 3: put back the Command Center card binding and task owner the
    fold moved (receipt cc_rebound / row tasks_moved). One transaction, row
    counts asserted; returns the number of rows changed. 0 when no board.

    cc_rebound maps one card row id -> the runtime id it carried BEFORE the
    fold rebound it (repair.reconcile_cc's ``was``): each card whose old id is
    one of the restored ids gets that id back. Tasks a fold moved are recorded
    on the row as tasks_moved {task, from, to}: put each back only while it
    still names ``to``.
    """
    if repair is None or not ids:
        return 0
    db_path = _board_path(box)
    if not db_path:
        return 0
    rebound = receipt.get("cc_rebound") or {}
    moved_tasks = []
    for row in receipt.get("retired") or []:
        if isinstance(row, dict) and str(row.get("id") or "") in ids:
            moved_tasks += [m for m in row.get("tasks_moved") or [] if isinstance(m, dict)]
    changed = 0
    if rebound:
        for k, v in rebound.items():
            assert str(k) and str(v), "cc_rebound row %r is malformed" % (k,)
    import sqlite3
    db = sqlite3.connect(str(db_path))
    try:
        ag_cols = {r[1] for r in db.execute("PRAGMA table_info(agents)")}
        tk_cols = {r[1] for r in db.execute("PRAGMA table_info(tasks)")}
        with db:
            if "openclaw_agent_id" in ag_cols:
                for card_id, old in rebound.items():
                    if str(old) not in ids:
                        continue
                    cur = db.execute("SELECT openclaw_agent_id FROM agents WHERE id=?",
                                     (card_id,)).fetchone()
                    if cur is not None and str(cur[0] or "") != str(old):
                        changed += db.execute("UPDATE agents SET openclaw_agent_id=? WHERE id=?",
                                              (old, card_id)).rowcount
            if "assigned_agent_id" in tk_cols:
                for m in moved_tasks:
                    tid = m.get("task")
                    frm, to = m.get("from"), m.get("to")
                    if tid and frm and to:
                        changed += db.execute(
                            "UPDATE tasks SET assigned_agent_id=? WHERE id=? AND assigned_agent_id=?",
                            (frm, tid, to)).rowcount
    finally:
        db.close()
    return changed


def _restore_fold(box, row, agent_id, moved_b, moved_j):
    """Put a folded agent back: its entry, its bindings and its jobs.

    Z06 B4: bindings come back by their stable key through ``_bindings_undo``
    (exact successes skipped, only rows still owned restored, divergence held),
    never by replaying a stale array index.
    """
    entry = row.get("entry") or {}

    def back(cfg):
        if entry:
            _put_entry_exact(cfg, agent_id, entry)
        _restore_delegation_refs(cfg, row)
        return True

    # Folder first (same order as do_rollback): once the entry is live the
    # protected-id guard refuses to move the folder back out of agents-retired.
    _restore_archived_folder(box, agent_id, row.get("archived_to"))
    try:
        _config_write(box, back)
    except (Failed, ValueError):
        return
    try:
        _bindings_undo(box, agent_id, moved_b)
    except (Failed, ValueError):
        pass
    # F1: entry is live again; a leftover retiring row would crash-loop the
    # gateway on next start. Clear it (row-only) before jobs move back.
    try:
        _journal_clear(box, [agent_id])
    except Exception:  # noqa: BLE001 - restore proof below still reports
        pass
    for moved in moved_j or []:
        key = moved.get("id") if isinstance(moved, dict) else None
        if key:
            _cron_repoint(key, agent_id, box)
    # H3 rollback: duplicate jobs this fold disabled come back enabled.
    for dup in row.get("jobs_disabled_duplicates") or []:
        key = dup.get("id") if isinstance(dup, dict) else None
        if key:
            _cron_set_enabled(key, True, box)
    row["done"] = False
    row["restored"] = True
    # D2: the department is back, so a later --check must not suppress it.
    try:
        _state_update(box, lambda st: _unmark_retired(st, agent_id))
    except Exception:  # noqa: BLE001 - the entry is back; the state write is best-effort
        pass


def _undo_cc_board(box, receipt, only=None):
    """U26: put back exactly the board rows ``cc_board`` names (heads, companies, archive state, card
    links, task owners), each only while it still holds what the converter wrote."""
    if repair is None or not receipt.get("cc_board"):
        return 0
    db = repair.find_cc_db(box.root, box.st())
    if not db:
        return 0
    n, left = repair.undo_changes(db, receipt["cc_board"], box.cfg(), only)
    receipt["cc_board"] = left
    if not left:
        receipt.pop("cc_board")
    return n

def _restore_cc_tasks(box, receipt, ids):
    """A4 step 3: put back every task reconcile_cc moved off a restored agent's card
    (compare-and-set on the target the board move wrote). Returns rows restored."""
    want = {str(x) for x in (ids or ()) if x}
    if not want or not (receipt.get("cc_tasks_moved") or []):
        return 0
    db = repair.find_cc_db(box.root, box.st()) if repair is not None else None
    if not db:
        return 0
    import sqlite3
    con = sqlite3.connect(str(db))
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)")}
        if not {"id", "assigned_agent_id"} <= cols:
            return 0
        n = 0
        with con:
            for r in list(receipt.get("cc_tasks_moved") or []):
                if not isinstance(r, dict) or str(r.get("from") or "") not in want:
                    continue
                cur = con.execute("SELECT assigned_agent_id FROM tasks WHERE id=?", (r.get("task"),)).fetchone()
                if not cur or cur[0] != r.get("to"):
                    continue  # reassigned since: a later edit owns it
                if "assignment_version" in cols:
                    v = con.execute("SELECT COALESCE(assignment_version,0) FROM tasks WHERE id=?",
                                    (r["task"],)).fetchone()
                    sets, args = "assigned_agent_id=?, assignment_version=?", [r["from"], int((v or [0])[0] or 0) + 1]
                else:
                    sets, args = "assigned_agent_id=?", [r["from"]]
                if con.execute("UPDATE tasks SET " + sets + " WHERE id=? AND assigned_agent_id=?",
                               args + [r["task"], r["to"]]).rowcount:
                    n += 1
                    receipt["cc_tasks_moved"].remove(r)
        return n
    finally:
        con.close()


def _failure_kind(why, agent_id):
    """The reason with this agent's id and any numbers (request ids, ports) dropped, so
    the same refusal for two agents compares equal."""
    text = str(why).split(": ", 1)[-1].replace(str(agent_id), "")
    return _re.sub(r"[0-9a-f]{8,}|\d+", "#", text).strip().lower()


FOLD_TRIES = 3  # Trevor's decision (Dec 15 2026): a failed step retries up to 3 times in one run


def _fold_step(box, receipt, agent_id, head_id):
    """_fold_one, with a raised Failed/ValueError/OSError read as a returned 'failed'."""
    try:
        return _fold_one(box, receipt, agent_id, head_id)
    except (Failed, ValueError, OSError) as exc:
        return "failed", "%s: %s" % (agent_id, exc)


def _undo_failed_fold(box, receipt, agent_id):
    """Undo ONLY this one step: a still-live agent gets its bindings, jobs and
    folder back. A fold that already deleted the agent (done) is never undone."""
    row = next((r for r in receipt.get("retired") or [] if r.get("id") == agent_id), None)
    if not row or row.get("done") or not isinstance(_entry(box.cfg(), agent_id), dict):
        return
    _restore_fold(box, row, agent_id, row.get("bindings_moved") or [], row.get("jobs_moved") or [])
    flush_receipt(box, receipt)


def _note_step_failures(receipt, failed):
    """Count runs in a row each step failed; the third raises a loud flag."""
    prev = receipt.get("step_failures") if isinstance(receipt.get("step_failures"), dict) else {}
    now = {}
    for aid, why in sorted(failed.items()):
        n = int((prev.get(aid) or {}).get("runs") or 0) + 1
        now[aid] = {"runs": n, "why": str(why)}
        if n >= 3:
            print("%s FLAG FOR TREVOR: %s failed %d runs in a row: %s" % (P, aid, n, why))
            _OPERATOR_NOTES.append("FLAG FOR TREVOR: %s failed %d runs in a row" % (aid, n))
    receipt["step_failures"] = now


def _record_cc_tasks(receipt, res):
    """Record what reconcile_cc wrote, for rollback: the board task moves, {task, from, to}, and
    (U26) the before/after journal of every workspace, card and task row in ``cc_board``."""
    changes = (res or {}).pop("changes", None)
    if changes:
        receipt["cc_board"] = repair.merge_changes(receipt.get("cc_board") or {}, changes)
    for row in (res or {}).get("tasks_moved") or ():
        if isinstance(row, dict) and row.get("task") and row.get("from") and row.get("to"):
            key = (row["task"], row["from"], row["to"])
            if not any(isinstance(r, dict) and (r.get("task"), r.get("from"), r.get("to")) == key
                       for r in receipt.get("cc_tasks_moved") or ()):
                receipt.setdefault("cc_tasks_moved", []).append(dict(row))


def _board_line(choice):
    """One line: the board's path, the rule that chose it and every other board seen."""
    return "%s (%s)%s" % (choice.get("path"), choice.get("rule") or "given", "; not used: %s" % ", ".join(
        choice["also"]) if choice.get("also") else "")

def _note_board_gap(box):
    """A finished run whose board still fails the proof says so on its STATUS line."""
    gap = _board_gap(box)
    if gap and gap not in _OPERATOR_NOTES:
        print("%s %s" % (P, gap))
        _OPERATOR_NOTES.append(gap[:300])

def _reconcile_before_gate(box, receipt):
    """G2: the converter's own re-point BEFORE the consistency/routing gate.

    On a consolidated box the full convert's repair step never runs (the early
    exit goes straight to _finish_verified), so the G/H reconcile never fired
    and --apply stalled at retire-pending on dead cards / non-live job owners.
    Here, before the routing walk is read:
      * Command Center: reconcile_cc moves open tasks off inactive/unbound/
        dead-bound cards onto the active same-company head card, un-binds dead
        cards and settles the head rows (receipt cc_tasks_moved / cc_rebound);
      * scheduled jobs: every job owned by a non-live id is re-pointed to its
        live successor (alias map / live CEO) through _move_jobs' own proof
        (receipt jobs_moved);
      * bindings: every binding naming a non-live id follows its owner the same way
        (_repoint_dead_bindings).
    Never deletes a card, task, job or binding. Reconcile failures are named and left to
    the walk to report; they never raise out of the gate. Returns a summary
    dict (moved counts + errors)."""
    out = {"cc_tasks_moved": 0, "jobs_moved": 0, "bindings_moved": 0, "error": ""}
    try:
        out["bindings_moved"] = _repoint_dead_bindings(box, receipt)
        if out["bindings_moved"]:
            print("%s reconcile: re-pointed %d binding(s) off non-live ids"
                  % (P, out["bindings_moved"]))
    except Exception as exc:  # noqa: BLE001 - a binding write never raises out of the gate
        out["error"] = "binding repoint: %s" % exc
        print("%s warn: %s" % (P, out["error"]))
    if repair is None:
        return out
    try:
        db = repair.find_cc_db(box.root, box.st())
        if db:
            print("%s command center board: %s" % (P, _board_line(repair.board_choice(box.root) or {"path": db})))
            res = repair.reconcile_cc(db, box.cfg(), box.st(), receipt=receipt)
            for k, v in (res.get("was") or {}).items():
                receipt.setdefault("cc_rebound", {}).setdefault(k, v)
            _record_cc_tasks(receipt, res)
            out["cc_tasks_moved"] = len(res.get("tasks_moved") or ())
            if out["cc_tasks_moved"]:
                print("%s reconcile: moved %d open task(s) to live head cards"
                      % (P, out["cc_tasks_moved"]))
            if res.get("tasks_left"):
                print("%s reconcile: %d task(s) left on cards with no live head (no group)"
                      % (P, int(res.get("tasks_left") or 0)))
            flush_receipt(box, receipt)
    except Exception as exc:  # noqa: BLE001 - a board write never raises out of the gate
        out["error"] = (out["error"] + "; " if out["error"] else "") + "cc reconcile: %s" % exc
        print("%s warn: cc reconcile: %s" % (P, exc))
    try:
        out["jobs_moved"] = _repoint_dead_jobs(box, receipt)
        if out["jobs_moved"]:
            print("%s reconcile: re-pointed %d job(s) off non-live ids"
                  % (P, out["jobs_moved"]))
    except Exception as exc:  # noqa: BLE001 - a job write never raises out of the gate
        out["error"] = (out["error"] + "; " if out["error"] else "") + "job repoint: %s" % exc
        print("%s warn: job repoint: %s" % (P, exc))
    return out


_ROUTING_WHY = ""  # why the last routing walk failed (gaps and the board read error), for rule 9 and the STATUS line


def _routing_unresolved(box):
    """Walk every department: [slug] that no live agent answers (its new head
    or its still-live old agent). Empty means routing is whole."""
    global _ROUTING_WHY
    _ROUTING_WHY = ""
    cfg = box.maybe_cfg() or {}
    out = []
    live = set(_live_ids(cfg))
    tbl = _table()
    # Only departments this box had (a receipted old agent or its head): shipped ids it
    # never had must not hold the switch off. A department is whole when its head or
    # any of its agents is live; the board walk below adds the Command Center's groups.
    rows = [r for r in (box.rc().get("retired") or []) if isinstance(r, dict)]
    had = {str(r.get("id") or "") for r in rows} | {str(r.get("head") or "") for r in rows if r.get("head")}
    by_head = {}
    for spec in sorted(roster.shipped_agent_ids(tbl)):
        if spec in FORBIDDEN:
            continue
        by_head.setdefault(_head_for(spec[5:] if spec.startswith("dept-") else spec, tbl), []).append(spec)
    for head, specs in sorted(by_head.items()):
        if not (had & set(specs + [head])) or head in live or live & set(specs):
            continue
        mine = [x for x in specs if x in had and x != head]
        out += mine[:1] or [head]  # one live agent makes the department whole
    # U6 (Dec 22): a retired junk/old id is not a shipped specialty, so the
    # by_head walk above never sees it. A cron job still running as it is a gap:
    # the walk re-points the job to the live head, never restores the agent.
    live_lower = {x.lower() for x in live}
    cand = [r for r in rows
            if isinstance(r.get("entry"), dict) and r.get("done")
            and str(r.get("id") or "").lower() not in live_lower
            and _ours_kind(r.get("id"), tbl) in ("junk", "old")
            and str(r.get("head") or "").lower() in live_lower]
    if cand:
        jobs, ok = _cron_list(box)
        if ok:
            dflt = _box_default_agent(box)
            owners = {_job_runs_as(j, dflt).lower() for j in jobs if isinstance(j, dict)}
            for r in cand:
                rid = str(r.get("id") or "")
                if rid and rid.lower() in owners and rid not in out:
                    out.append(rid)
    if repair is not None:
        try:  # the CEO's own routing table must not still name a folded department (rule 6)
            out += ["ceo-routing:%s" % s for s in repair.routing_text(cfg, tbl, dry=True)]
        except Exception as exc:  # noqa: BLE001 - an unreadable table cannot be proven
            out.append("ceo-routing:unreadable")
            _ROUTING_WHY = "CEO routing table unreadable: %s" % exc
        try:
            db = repair.find_cc_db(box.root, box.st())
            if db:
                out += ["board:%s" % s for s in repair.board_unresolved(db, cfg, state=box.st())]
                if hasattr(repair, "cc_stale_refs"):
                    stale = repair.cc_stale_refs(db, cfg, state=box.st(), receipt=box.rc())
                    out += ["card:%s" % row[1] for row in stale.get("dead_bound") or ()]
                    out += ["task:%s" % row[1] for row in stale.get("tasks_on_dead_cards") or ()]
                    out += ["card:%s" % row[1] for row in (stale.get("live_id_on_two_cards") or ()) if isinstance(row, (list, tuple)) and len(row) > 1]
        except Exception as exc:  # noqa: BLE001 - a board that cannot be read cannot be proven
            print("%s routing walk: Command Center board unreadable: %s" % (P, exc))
            out.append("board:unreadable")
            _ROUTING_WHY = "board unreadable: %s" % exc
    return out


def _ours_kind(agent_id, tbl=None):
    """roster.resolve_ours kind for an id: 'junk', 'old', 'standard' or None.
    A leading ``task:``/``card:``/``board:`` prefix is a walk label, never an id."""
    name = str(agent_id or "").strip()
    if name.startswith(("task:", "card:", "board:", "ceo-routing:")):
        return None
    return (roster.resolve_ours(name, tbl or _table()) or {}).get("kind") if roster is not None else None


def _repoint_junk_job_gaps(box, receipt, gaps=None):
    """U6: re-point jobs still on a retired junk/old id to its live head (never
    restore). Returns True when any job moved."""
    tbl = _table()
    live = {x.lower() for x in _live_ids(box.maybe_cfg() or {})}
    changed = False
    for spec in (gaps if gaps is not None else _routing_unresolved(box)):
        if str(spec).startswith(("board:", "ceo-routing:", "task:", "card:")):
            continue
        if _ours_kind(spec, tbl) not in ("junk", "old"):
            continue
        head = _head_for(str(spec)[5:] if str(spec).startswith("dept-") else str(spec), tbl)
        if head and head.lower() in live and _fix_routing_link(box, receipt, spec) == "repointed":
            changed = True
    return changed


def _repoint_jobs_of(box, receipt, row, head):
    """Re-point every job that still runs as ``row['id']`` to the live ``head``
    with ``_move_jobs`` (never deletes; enabled state re-applied and proven).
    Records {id, name, from, to} in row["jobs_repointed"]. Returns (moved, ok, why)."""
    agent_id = str(row.get("id"))
    failed = []
    dup = []
    ok, why, moved = _move_jobs(box, agent_id, head, failed=failed, disabled_duplicates=dup)
    if moved or dup:
        rec = row.setdefault("jobs_repointed", [])
        known = {str(m.get("id")) for m in rec if isinstance(m, dict)}
        for m in moved:
            if str(m.get("id")) not in known:
                rec.append(m)
        if dup:
            drec = row.setdefault("jobs_disabled_duplicates", [])
            dknown = {str(m.get("id")) for m in drec if isinstance(m, dict)}
            drec.extend(m for m in dup if str(m.get("id")) not in dknown)
        flush_receipt(box, receipt)
    if moved:
        print("%s routing walk: re-pointed %d job(s) from retired %s to live %s" % (
            P, len(moved), agent_id, head))
    if not ok:
        print("%s routing walk: job(s) on retired %s not re-pointed: %s" % (
            P, agent_id, str(why).strip()))
    return moved, ok, why


def _fix_routing_link(box, receipt, spec):
    """Rule 6: bring ONE department back to a live agent. Restore its still-
    receipted old agent (done fold, entry kept); the head add is the caller's.

    U6 (Dec 22): a retired JUNK/OLD id whose head is live is never restored;
    jobs still naming it are re-pointed to that live head. A task:/card: walk
    label is never an id (a UUID holding 8 digits used to resolve to
    dept-general-task and restore the retired junk row under it).
    Returns "restored", "repointed" or None.
    """
    tbl = _table()
    if str(spec or "").startswith(("task:", "card:", "board:", "ceo-routing:")):
        return None
    head = _head_for(spec[5:] if spec.startswith("dept-") else spec, tbl)
    rows = [r for r in receipt.get("retired") or [] if isinstance(r, dict)
            and isinstance(r.get("entry"), dict) and r.get("done")
            and not isinstance(_entry(box.cfg(), r.get("id")), dict)]
    live = set(_live_ids(box.maybe_cfg() or {}))
    head_live = bool(head) and head in live
    row = next((r for r in rows if r.get("id") == spec), None)
    if row is None:
        if head_live:
            # Only junk/old rows may be matched by head: a head match on a real
            # specialty row is how a retired junk row was resurrected.
            row = next((r for r in rows if r.get("head") == head
                        and _ours_kind(r.get("id"), tbl) in ("junk", "old")), None)
        else:
            row = next((r for r in rows if r.get("head") == head), None)
    if row is None:
        return None
    kind = _ours_kind(row.get("id"), tbl)
    if kind == "junk":
        if head_live:
            _repoint_jobs_of(box, receipt, row, head)
        return "repointed" if head_live else None  # a junk id is never restored
    if kind == "old" and head_live:
        _repoint_jobs_of(box, receipt, row, head)
        return "repointed"  # the live head answers; never restore the old agent
    _restore_fold(box, row, row["id"], row.get("bindings_moved") or [], row.get("jobs_moved") or [])
    flush_receipt(box, receipt)
    return "restored"


def _fix_board_link(box, receipt, slug):
    """Rule 6 for a Command Center row: put its group's head back from the receipt
    (folder and own files must be there), else every folded old agent of the group.
    The group's own row is answered only by the head."""
    import sqlite3
    db = _board_path(box)
    if not db:
        return False
    con = sqlite3.connect(str(db))
    try:
        # An older Command Center board has no department_group: the row is its own group.
        has_group = any(r[1] == "department_group" for r in con.execute("PRAGMA table_info(workspaces)"))
        found = con.execute("SELECT department_group FROM workspaces WHERE slug = ?", (slug,)).fetchone() \
            if has_group else None
    finally:
        con.close()
    if not has_group:  # the department the specialty belongs to, as migration 182 fills it
        spec = roster.department_for_specialty(slug, repair.table())
        found = [spec[0]] if spec else None
    group = str((found or [None])[0] or slug)
    if str(slug).lower() == "ceo" or group.lower() == "ceo":
        # U2: the CEO row is answered by the live CEO card the reconcile binds (the
        # channel-bound agent, never the literal CEO_ID/main). Reconcile is the fix.
        res = repair.reconcile_cc(db, box.cfg(), box.st(), receipt=receipt)
        for k, v in (res.pop("was", None) or {}).items():
            receipt.setdefault("cc_rebound", {}).setdefault(k, v)
        _record_cc_tasks(receipt, res)
        if getattr(box, "receipt", None) is not None:
            flush_receipt(box, receipt)
        return bool(res.get("ceo_card") or res.get("rebound") or res.get("tasks_moved"))
    head = "dept-general-task" if group == "general" else "dept-%s" % group
    changed = False
    added = next((r for r in receipt.get("added") or [] if isinstance(r, dict) and r.get("id") == head
                  and isinstance(r.get("entry"), dict)), None)
    if added and not isinstance(_entry(box.cfg(), head), dict) and Path(str(added["entry"].get("workspace") or "")).is_dir():
        ent = added["entry"]
        try:
            _add_head(box, receipt, {"id": head, "name": ent.get("name") or head,
                                     "workspace": ent["workspace"], "agentDir": ent.get("agentDir") or str(box.agents / head)})
            changed = True
        except HeadFilesFailed as exc:
            print("%s routing walk: head %s files missing, restoring its old agents: %s" % (P, head, exc))
    if isinstance(_entry(box.cfg(), head), dict):
        if not repair.group_row_archived(db, group):
            # Rule 6: the head is live, so bind the board's rows to it (the repair step that
            # normally does this may not have been reached).
            res = repair.reconcile_cc(db, box.cfg(), box.st(), receipt=receipt)
            for k, v in (res.pop("was", None) or {}).items():
                receipt.setdefault("cc_rebound", {}).setdefault(k, v)
            _record_cc_tasks(receipt, res)
            flush_receipt(box, receipt)
            return changed or bool(res.get("rebound") or res.get("grouped") or res.get("head_rows")
                                   or res.get("tasks_moved"))
        # Rule 9: the group row was archived by someone else, so the head has no workspace to answer
        # from and nothing may be bound into an archived workspace. The old agents answer instead.
        msg = "board row %s: its group row is archived (not by the converter); old agents of %s kept live" % (slug, group)
        print("%s routing walk: %s" % (P, msg))
        if msg not in _OPERATOR_NOTES:
            _OPERATOR_NOTES.append(msg)
    tbl = _table()
    for row in [r for r in receipt.get("retired") or [] if isinstance(r, dict) and r.get("head") == head
                and isinstance(r.get("entry"), dict) and r.get("done")
                and not isinstance(_entry(box.cfg(), r.get("id")), dict)]:
        if _ours_kind(row.get("id"), tbl) == "junk":
            continue  # U6: a retired junk id is never restored for a board row
        _restore_fold(box, row, row["id"], row.get("bindings_moved") or [], row.get("jobs_moved") or [])
        flush_receipt(box, receipt)
        changed = True
    # The head stays gone: undo this group's board step too, so every row answers from its old agent.
    if repair.release_group(db, box.cfg(), group, head, receipt.get("cc_rebound") or {}):
        changed = True
    return changed


def _group_held(box, head_id):
    """True when the Command Center group row of this head's department is archived (an
    operator's call or a dedupe): its old agents are left alone, never folded."""
    db = _board_path(box)
    if not db:
        return False
    try:
        return bool(repair.group_row_archived(db, "general" if head_id == "dept-general-task" else head_id[5:]))
    except Exception:  # noqa: BLE001 - an unreadable board holds nothing
        return False


def _routing_walk_and_switch(box, receipt, phase="added"):
    """Rule 6, run at every exit after the folds: walk every department; fix a
    failing department's link; switch routing on when the walk is empty."""
    global _ROUTING_WHY
    gap = _routing_unresolved(box)
    if any(g.startswith("ceo-routing:") for g in gap):
        try:
            print("%s routing walk: CEO routing table rewritten: %s" % (P, repair.routing_text(box.cfg(), _table())))
        except Exception as exc:  # noqa: BLE001 - named, the re-walk decides
            print("%s routing walk: could not rewrite the CEO routing table: %s" % (P, exc))
    for spec in [g for g in gap if not g.startswith(("board:", "ceo-routing:"))]:
        try:
            fixed = _fix_routing_link(box, receipt, spec)
            if fixed == "restored":
                print("%s routing walk: restored the old agent for %s" % (P, spec))
            elif fixed == "repointed":
                print("%s routing walk: %s re-pointed to its live head" % (P, spec))
        except Exception as exc:  # noqa: BLE001 - named, the re-walk decides
            print("%s routing walk: could not restore %s: %s" % (P, spec, exc))
    gap = _routing_unresolved(box) if gap else gap
    for slug in [g[6:].split(":")[0] for g in gap if g.startswith("board:")]:
        try:
            if _fix_board_link(box, receipt, slug):
                print("%s routing walk: restored a live agent for board row %s" % (P, slug))
        except Exception as exc:  # noqa: BLE001 - named, the re-walk decides
            print("%s routing walk: could not fix board row %s: %s" % (P, slug, exc))
    gap = _routing_unresolved(box) if gap else gap
    if gap:
        print("%s routing walk: no live agent for %s" % (P, ", ".join(gap)))
        _ROUTING_WHY = "; ".join(gap) + ("; " + _ROUTING_WHY if _ROUTING_WHY else "")
        return False
    _state_update(box, lambda st: st.update({MARKER_KEY: MARKER, PHASE_KEY: st.get(PHASE_KEY) or phase}))
    return True


def _add_head(box, receipt, row, depts_root=None):
    # G8: never register a head with no real workspace (placeholder rows and
    # folder-miss rows carry workspace "None" text). Skip with a receipt note;
    # the convert proceeds. Shipped strict CORE-05 failure below is unchanged.
    if not _valid_workspace(row.get("workspace")):
        receipt.setdefault("skipped_heads", []).append(
            {"id": row.get("id"), "reason": "no workspace (placeholder or folder missing)"})
        flush_receipt(box, receipt)
        print("%s skip head %s: no workspace" % (P, row.get("id")))
        return
    shared_src = _shared_template(box)
    _ensure_head_folder(box, row, shared_src)
    # R2: files before registration. A head registered with no own files is
    # an orphan a later failure leaves behind; raise before any config write.
    moved = _require_head_files(row["id"], _head_own_files(box, row))
    if moved:
        # F1 (RC1): a head registered in a second tree records its digest
        # against that tree, else the moved proof can never find its key.
        _ws = row.get("workspace")
        root = Path(str(_ws)).parent if _ws else depts_root
        receipt.setdefault("files_moved", []).extend(
            _record_moved(receipt, moved, root, box.agents))
    entry = head_entry(row)
    _config_write(box, lambda cfg, row=row, entry=entry: _put_entry(cfg, row["id"], entry))
    added_rows = receipt.setdefault("added", [])
    if row["id"] not in {r.get("id") for r in added_rows if isinstance(r, dict)}:
        added_rows.append({"id": row["id"], "entry": entry})
    flush_receipt(box, receipt)


def _canary_gate(box):
    """ROW A19: no client box converts before the operator box's five proofs.

    Off unless the roll sets OC_CORE_CANARY=require (WS9 installs it after the
    canary), so every existing fixture and every un-updated box is unchanged.
    With it on, only the operator box itself, or a release that ships a valid
    ``canary-approval.json``, may convert. Returns None or a refusal reason.
    """
    if str(os.environ.get("OC_CORE_CANARY") or "") != "require":
        return None
    canary = _opt("core_canary")
    if canary is None:
        return "canary module missing"
    decision, why = canary.release_gate(box.root)
    if decision in ("operator", "approved"):
        return None
    return "canary not proven: %s" % why


def _recover_rewrite_in_progress(box, receipt, dr, ad):
    """B4: a kill between repair.finish and _record_moved leaves a permanent
    mismatch. When the receipt says a rewrite was in progress, re-record every
    listed file whose client text equals the client text of its recorded version."""
    rows = receipt.pop("rewrite_in_progress", None)
    client_map = receipt.pop("rewrite_in_progress_client", None)
    if not rows or _core_files is None:
        return False
    client_map = client_map if isinstance(client_map, dict) else {}
    changed = False
    moved = receipt.get("moved_hashes") if isinstance(receipt.get("moved_hashes"), dict) else {}
    outside = receipt.get("moved_hashes_outside") if isinstance(receipt.get("moved_hashes_outside"), dict) else {}
    for raw in rows:
        text = str(raw)
        p = Path(text)
        if not p.is_file():
            continue
        try:
            live_text = p.read_bytes().decode("utf-8")
            live_client = _core_files.client_text(live_text)
        except (OSError, UnicodeDecodeError):
            continue
        if live_client is None:
            continue
        digests = {moved[k] for k in _rel_keys(text, dr, ad) if k in moved}
        if not digests:
            continue
        if _sha(text) in digests:
            continue
        want_client = client_map.get(text)
        if want_client is not None:
            if hashlib.sha256(live_client.encode("utf-8")).hexdigest() != want_client:
                continue
        elif not live_client.strip() and (
                _recorded_all_machine(box, digests)
                or (digests & set(outside)) and all(outside.get(d) == _EMPTY_SHA for d in digests if d in outside)):
            pass  # all-machine recording: empty client text matches empty client text
        else:
            continue
        new = hashlib.sha256(p.read_bytes()).hexdigest()
        for k in _rel_keys(text, dr, ad):
            if k in moved:
                moved[k] = new
        out_new = _outside_digest(live_text)
        if out_new:
            outside[new] = out_new
        changed = True
    if changed:
        receipt["moved_hashes_outside"] = outside
        flush_receipt(box, receipt)
    return changed


def _repair_step(box, state, receipt):
    """The idempotent repair of a converted or half-converted box.

    CEO named, one display name per agent, allowAgents for every head (one
    locked settings write), then folded memories carried into the right head's
    MEMORY.md, per-head and CEO files regenerated, the Command Center board
    reconciled. Never registers a retired agent, never deletes a folder.
    Returns the ids the settings write changed (the settings proof allows them).
    """
    if repair is None:
        return []
    changed = []
    refused = []

    def _mutate(cfg):
        before = json.loads(json.dumps(cfg))
        changed.extend(repair.repair_cfg(cfg, state))
        ok, why = _config_still_valid(box, before, cfg)
        if ok:
            return True
        cfg.clear()
        cfg.update(before)      # nothing of the candidate survives
        del changed[:]
        refused.append(why)
        return False

    _config_write(box, _mutate)
    if not refused:
        receipt.pop("repair_config_refused", None)   # a later clean run reports no old refusal
    if refused:
        receipt["repair_config_refused"] = refused[0]
        _RUN_FAILED["repair-config"] = refused[0]    # counts toward the 3-run flag
        print("%s warn: repair settings change refused, openclaw config validate rejects it: %s" % (P, refused[0]))
    # Files an earlier run recorded and nobody has touched since: our own
    # rewrite below may change them, and only those get a fresh digest. A file
    # already altered by someone else keeps its old digest and still fails.
    clean = []
    # F1 (RC1): the repair runs over every tree (its homes/sop_gap move
    # client SOPs into the right department wherever that folder lives),
    # and the clean scan reads moved digests from every tree too.
    _trees = departments_trees(box, box.st())
    dr, ad = _trees, box.agents
    try:
        _recover_rewrite_in_progress(box, receipt, dr, ad)
    except Exception:  # noqa: BLE001 - recovery is best-effort, never blocks repair
        pass
    try:
        recorded = receipt.get("moved_hashes") if isinstance(receipt.get("moved_hashes"), dict) else {}
        for raw in receipt.get("files_moved") or ():
            text = str(raw)
            wanted = {recorded[k] for k in _rel_keys(text, dr, ad) if k in recorded}
            if Path(text).is_file() and _sha(text) in wanted:
                clean.append(text)
    except Exception:  # noqa: BLE001 - nothing provable: re-baseline nothing
        clean = []
    if clean:
        cmap = {}
        for _t in clean:
            try:
                _ct = _core_files.client_text(Path(_t).read_bytes().decode("utf-8")) if _core_files is not None else None
            except (OSError, UnicodeDecodeError):
                _ct = None
            if _ct is not None:
                cmap[_t] = hashlib.sha256(_ct.encode("utf-8")).hexdigest()
        receipt["rewrite_in_progress"] = list(clean)
        if cmap:
            receipt["rewrite_in_progress_client"] = cmap
        flush_receipt(box, receipt)
    try:
        report = repair.finish(box.root, box.cfg(), state, receipt,
                               depts_root=_trees)
    except Exception as exc:  # noqa: BLE001 - named in the receipt, never silent
        report = {"error": str(exc)}
        print("%s warn: repair step failed: %s" % (P, exc))
    for k, v in ((report.get("cc") or {}).pop("was", None) or {}).items():
        receipt.setdefault("cc_rebound", {}).setdefault(k, v)  # what the board step moved, for rule 6
    _record_cc_tasks(receipt, report.get("cc") or {})
    # U2: jobs older builds left on the non-live CEO literal (main / dept-ceo)
    # run as the live CEO. Idempotent; recorded on the receipt for rollback.
    try:
        _moved_jobs, _failed_jobs = _repoint_ceo_jobs(box)
        if _moved_jobs:
            for row in _moved_jobs:
                if not any(isinstance(r, dict) and r.get("id") == row["id"]
                           for r in receipt.get("jobs_repointed") or ()):
                    receipt.setdefault("jobs_repointed", []).append(dict(row))
            print("%s re-pointed %d CEO job(s): %s" % (
                P, len(_moved_jobs), ", ".join(r["id"] for r in _moved_jobs)))
        if _failed_jobs:
            receipt["repair_jobs_failed"] = _failed_jobs
    except Exception as exc:  # noqa: BLE001 - a job re-point error is named, never a crash
        report["jobs_error"] = str(exc)
        print("%s warn: CEO job re-point failed: %s" % (P, exc))
    receipt["repair_changed"] = sorted(set(receipt.get("repair_changed") or ()) | set(changed))
    receipt["repair"] = {"changed": sorted(set(changed)),
                         "carried": [c.get("id") for c in report.get("carried") or ()],
                         "routing_text": report.get("routing"), "config_refused": receipt.get("repair_config_refused"), "shared_unified": report.get("shared"), "shared_mode": report.get("shared_mode"), "shared_drift": report.get("shared_drift"), "homes_merged": report.get("homes"),
                         "cc": report.get("cc"), "error": report.get("error"),
                         "jobs_error": report.get("jobs_error"),
                         "reindex": report.get("reindex"), "sop_gap": report.get("sop_gap"),
                         "persona_context": report.get("persona_context"),
                         "dangling_links": report.get("dangling_links")}
    for _link, _to in report.get("dangling_links") or ():
        print("%s warn: dangling department link %s -> %s" % (P, _link, _to))
    if clean:
        _record_moved(receipt, clean, dr, ad)
        receipt.pop("rewrite_in_progress", None)
        receipt.pop("rewrite_in_progress_client", None)
        flush_receipt(box, receipt)
    return list(receipt["repair_changed"])


def _finish_repair(box, receipt):
    """The idempotent repair a consolidated early exit runs before judging the
    box: the U2 CEO job re-point (main / dept-ceo -> the live CEO) and the
    Command Center reconcile (which re-points the CEO card and clears dead
    bindings). Never raises: an error is recorded in receipt["repair"] and
    reported, the proof then decides. Returns (jobs_moved, cc_result)."""
    jobs_moved, cc_result = [], None
    before = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    try:
        moved, failed = _repoint_ceo_jobs(box)
        jobs_moved = moved
        for row in moved:
            if not any(isinstance(r, dict) and r.get("id") == row["id"]
                       for r in receipt.get("jobs_repointed") or ()):
                receipt.setdefault("jobs_repointed", []).append(dict(row))
        if failed:
            receipt["repair_jobs_failed"] = failed
    except Exception as exc:  # noqa: BLE001 - named in the receipt, never silent
        receipt.setdefault("repair", {})["jobs_error"] = str(exc)
        print("%s warn: CEO job re-point failed: %s" % (P, exc))
    if repair is not None:
        try:
            db = repair.find_cc_db(box.root, box.st())
            if db:
                cc_result = repair.reconcile_cc(db, box.cfg(), box.st(), receipt=receipt)
                done = ("grouped", "head_rows", "rebound", "ceo_card", "headed", "rehomed", "cards_made",
                        "cards_retired", "tasks_assigned")
                cc_changed = bool(cc_result.get("tasks_moved") or any(cc_result.get(k) for k in done))
                for k, v in (cc_result.pop("was", None) or {}).items():
                    receipt.setdefault("cc_rebound", {}).setdefault(k, v)
                _record_cc_tasks(receipt, cc_result)
                if cc_changed:
                    receipt.setdefault("repair", {})["cc"] = {
                        k: cc_result.get(k) for k in done + ("tasks_left", "tenant", "company_note")}
        except Exception as exc:  # noqa: BLE001 - named in the receipt, never silent
            receipt.setdefault("repair", {})["cc_error"] = str(exc)
            print("%s warn: Command Center reconcile failed: %s" % (P, exc))
    after = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    if after != before:
        flush_receipt(box, receipt)
    return jobs_moved, cc_result


def _repair_blockers(box):
    """What keeps the marker off: unnamed CEO, shipped-name duplicates, missing delegation."""
    if repair is None:
        return []
    cfg = box.maybe_cfg() or {}
    out = []
    for item in repair.problems(cfg, box.st()):
        if item.startswith("completion-path") and "owner-channel binding" not in item:
            continue  # a client's own restriction; recorded, never blocks
        out.append(item)
    try:
        out += ["routing-text:%s" % d for d in repair.routing_text(cfg, dry=True)]
        out += ["shared-drift:%s" % d for d in repair.shared_drift(box.root, cfg, box.st())]
    except Exception:  # noqa: BLE001 - a read error never blocks; the repair run reports it
        pass
    return out


def _finish_verified(box, receipt, plan, jobs_ok, write_finished=True):
    """A consolidated box with nothing left to change: prove everything the full
    run proves at the final consolidated branch, then write the same finished
    receipt. Returns (ok, reason).

    ``write_finished`` False (do_add's early exit) decides only: never stamps
    finished_phase = "convert" -- the full run owns that phase.

    Returns (ok, word, reason): ``word`` is the exit the caller emits on
    failure. A moved-file digest failure is proof of tamper, not pending
    work, so it keeps the legacy ``failed`` exit (base lines 6956/5958-5959 /
    test_wfc_c3); every later gap is work left to do -> ``retire-pending``.
    The moved reason is returned verbatim (no prefix), exactly as the early
    exits printed it before this helper existed.
    """
    state = box.st()
    trees = departments_trees(box, state)
    _heal_stale_shared_copies(box, state, plan=plan)
    receipt = box.rc()
    _before_bytes = json.dumps(receipt, sort_keys=True, separators=(",", ":")) \
        if box.receipt.is_file() else None
    # U2: the consolidated early exit is the only path a finished box takes, so
    # the CEO job re-point and the board reconcile run here too (idempotent; an
    # error is recorded, never a crash) before the routing walk judges anything.
    _finish_repair(box, receipt)
    ok_moved, why = _moved_digests_ok(receipt, trees, box.agents, box=box)
    if not ok_moved:
        return False, "failed", why
    ok_heads, why_heads = _proof_heads(box, state)
    if not ok_heads:
        return False, "retire-pending", "heads proof: %s" % why_heads
    if not jobs_ok:
        return False, "retire-pending", "scheduled jobs unread"
    # G2: the converter's own re-point runs BEFORE the routing walk is read as
    # a failure -- dead-card tasks and non-live job owners are fixed, never
    # left for the operator to fix by hand (never delete; receipt recorded).
    _reconcile_before_gate(box, receipt)
    gaps = _routing_unresolved(box)
    if _repoint_junk_job_gaps(box, receipt, gaps):
        gaps = _routing_unresolved(box)
    if gaps:
        return False, "retire-pending", "routing walk: %s" % (_ROUTING_WHY or ", ".join(gaps)[:200])
    blockers = _repair_blockers(box)
    if blockers:
        return False, "retire-pending", "consistency: %s" % blockers[0]
    _already_finished = (receipt.get("completed") is True
                         and receipt.get("finished_phase") == "convert"
                         and not receipt.get("pending") and not receipt.get("step_failures")
                         and "settings_proof_failure" not in receipt
                         and "rolledBackAt" not in receipt
                         and "refused" not in receipt)
    _reconcile_receipt_rows_with_live(box, receipt)
    _note_board_gap(box)
    if not write_finished:
        return True, "", ""
    receipt["completed"] = True
    receipt["finished_phase"] = "convert"
    receipt["phase"] = "convert"
    receipt["pending"] = {}
    receipt["step_failures"] = {}
    receipt.pop("refused", None)
    receipt.pop("retirePartial", None)
    _retire_settings_failure(receipt, "no converter write in a verified-consolidated run")
    if receipt.pop("rolledBackAt", None):
        receipt.setdefault("history", []).append({"event": "rolled-back flag cleared by verified finish",
                                                  "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    if not _already_finished:
        receipt["verified_finish_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    client_note(box, receipt)
    # A1 acceptance: a second --apply on an already-finished receipt is
    # byte-identical (no timestamp churn, no flush when nothing changed).
    _after_bytes = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    if _before_bytes is not None and _after_bytes == _before_bytes:
        return True, "", ""
    flush_receipt(box, receipt)
    print("%s verified finish: consolidated box proved complete" % P)
    return True, "", ""


def _migrate_convert_retired(box, receipt):
    """D2 one-time: every receipt row done and not restored gets a convertRetired entry.

    Older boxes folded departments before convertRetired existed. This reads
    the receipt (done, not restored) and ensures the state entry exists; entries
    the lanes wrote into removedDepartments stay where they are.
    """
    rows = [r for r in (receipt or {}).get("retired") or []
            if isinstance(r, dict) and r.get("done") and not r.get("restored")
            and r.get("id")]
    if not rows:
        return
    def mutate(st):
        for row in rows:
            _mark_retired(st, str(row.get("id")), str(row.get("head") or ""))
    try:
        _state_update(box, mutate)
    except Exception:  # noqa: BLE001 - the migration is best-effort
        pass


def _do_convert(box):
    canary_refusal = _canary_gate(box)
    if canary_refusal:
        return _emit(box, "refused", reason=canary_refusal)
    state = box.st()
    refusal = preconditions(box, state)
    if refusal == "departments tree missing":
        return _emit(box, "not-applicable", reason=refusal)
    if refusal:
        return _emit(box, "refused", reason=refusal)
    # F1: repair split journal/config state before any fold/add touches the
    # roster, so a gateway restart mid-run never sees retiring+configured.
    try:
        _removed, _cleared = _repair_retiring_for_live(box)
        if _cleared:
            print("%s journal repair: cleared retiring row(s) for configured agent(s): %s"
                  % (P, ",".join(_cleared)))
    except Exception as exc:  # noqa: BLE001 - fail closed, never fold blind
        return _emit(box, "failed", reason="journal repair failed: %s" % exc)
    # C1F: retire/repair already-registered phantoms before planning, so
    # expected_agents and the folds below see the repaired box. Runs on
    # every convert, independent of gateway delete support.
    try:
        _pre_receipt = box.rc()
        _pre_receipt.setdefault("version", 1)
        _pre_receipt.setdefault("added", [])
        _pre_receipt.setdefault("retired", [])
        _repaired = _repair_phantom_heads(box, state, _pre_receipt)
        if _repaired:
            print("%s phantom heads repaired/retired: %s"
                  % (P, ",".join(_repaired)))
    except Exception as exc:  # noqa: BLE001 - fail closed, never fold blind
        return _emit(box, "failed", reason="phantom repair failed: %s" % exc)
    cfg = box.cfg()
    jobs, jobs_ok = _cron_list(box)
    plan = _plan_for(box, state, jobs=jobs if jobs_ok else None)
    if plan is None:
        return _emit(box, "refused", reason="planner missing")
    # Fable F1 one-time: --status consolidated means --apply is a no-op.
    if consolidated_now(box, plan):
        # Item 14: a kill between delete and receipt flush leaves a folded
        # row done=false; prove it before exiting, else rollback skips it.
        _pre = box.rc()
        _live_ids_now = set(_live_ids(box.maybe_cfg()))
        _flipped = False
        for _row in _pre.get("retired") or []:
            if (not _row.get("done") and isinstance(_row.get("entry"), dict)
                    and _row.get("id") not in _live_ids_now):
                _row["done"] = True
                _flipped = True
        if _flipped:
            _pre.setdefault("version", 1)
            _pre.setdefault("added", [])
            _pre.setdefault("retired", [])
            flush_receipt(box, _pre)
        _migrate_convert_retired(box, _pre)  # D2 one-time
        # A1: prove everything the full run proves, then write the same finished
        # receipt (finished_phase convert, pending/step_failures cleared).
        ok_fin, word_fin, why_fin = _finish_verified(box, _pre, plan, jobs_ok)
        if not ok_fin:
            if word_fin == "retire-pending":
                _pre = box.rc()
                _pre.setdefault("version", 1)
                _pre.setdefault("added", [])
                _pre.setdefault("retired", [])
                _pre["completed"] = False
                _pre["pending"] = {"left": why_fin}
                flush_receipt(box, _pre)
            return _emit(box, word_fin, reason=why_fin, plan=plan)
        _pre.setdefault("version", 1)
        _pre.setdefault("added", [])
        _pre.setdefault("retired", [])
        # R1 catch-up: consolidated_now refuses while shaped retired folders
        # remain, so reaching here with leftovers means the roster check
        # passed some other way (e.g. a direct apply); sweep them now.
        try:
            _swept = _catchup_retired_folders(box, _pre)
            if _swept:
                flush_receipt(box, _pre)
        except Exception as exc:  # noqa: BLE001 - fail closed, never hide it
            return _emit(box, "failed",
                         reason="retired-folder catch-up failed: %s" % exc,
                         plan=plan)
        _archive_stale_parity_marker(box, consolidated=True)  # N5: stale marker never blocks proof forever
        return _emit_consolidated(box, plan=plan)
    if not jobs_ok:
        # Item 6: an unreadable job list folds NOBODY; heads may still go in.
        print("%s retire-pending: scheduled jobs unread" % P)
    ok_delete, why_delete = _proof_agents_delete(box, state)
    fold_supported = ok_delete
    if not ok_delete:
        # C11: a never-ready gateway (wait burned) fails honestly named
        # before ANY head is added or agent folded. A genuinely
        # unsupported build keeps the historical retire-pending path
        # (heads may still go in; folds wait).
        if not str(why_delete).startswith("unsupported"):
            return _emit(box, "failed",
                         reason="gateway list unreadable after %ds wait" % int(GATEWAY_WAIT_SECONDS),
                         plan=plan)
        print("%s retire-pending: %s" % (P, why_delete))
    # G5: before ANY fold (and before the second converter call's folds),
    # wait bounded for the gateway to be readable. Mid-restart reads burn
    # 30s each; without this the first fold fails "gateway list
    # unreadable ... took too long" even though the gateway recovers
    # seconds later. Unreadable after the wait fails honestly named.
    if fold_supported and (plan.get("retire_allow_list") or []):
        _gw, gw_why = _wait_gateway_readable()
        if _gw is None:
            return _emit(box, "failed",
                         reason="gateway list unreadable after %ds wait" % int(GATEWAY_WAIT_SECONDS),
                         plan=plan)
    expected = plan.get("expected_agents") or []
    if not expected:
        return _emit(box, "refused", reason="planner has no expected_agents", plan=plan)
    if _openclaw() is None:
        return _emit(box, "refused", reason="openclaw-unavailable", plan=plan)
    live_start = _depth(cfg)
    limit = max(live_start, len(expected)) + 1
    ok, detail = _cap_check(box, limit)
    if not ok:
        return _emit(box, "refused", reason=detail, plan=plan)

    # F1 (RC1): every tree; depts_root stays the first (legacy) tree.
    _trees = departments_trees(box, state)
    depts_root = _trees[0]
    receipt = box.rc()
    receipt.setdefault("version", 1)
    receipt.setdefault("added", [])
    receipt.setdefault("retired", [])
    receipt["phase"] = "convert"
    _was_completed = receipt.get("completed") is True
    receipt["completed"] = False
    # A17: the kept agents (the three kept by name, the operator desk) are a
    # fact about this conversion, not about the retire phase, so the one phase
    # the updater runs must record them. Check A3 reads exactly this field.
    receipt["kept"] = [row for row in (plan.get("kept") or []) if row.get("id")]
    # Canary problem 4: a receipt written by an earlier killed run carries a
    # stale before-proof. Reusing it made every later run fail "memory hash
    # changed" even on a no-op plan (live == expected). Only a resumable
    # receipt (heads added or agents folded) keeps its before-proofs; a fresh
    # run recomputes them and starts files_moved empty, so only files THIS
    # run moves are accounted.
    # C3R: a completed receipt is finished, never resumable. Reusing its
    # before-proof made a client's second --apply fail "memory hash changed"
    # whenever this run was not a pure no-op (a fold deferral kept the stale
    # baseline, and drift since the finished run read as tamper). A finished
    # box re-baselines at run start; in-run tamper still fails against it.
    # ponytail: completed=True only; an incomplete killed run keeps its
    # original before-proof for resume/rollback continuity.
    resumable = bool(receipt.get("added") or receipt.get("retired")) \
        and not _was_completed
    if not resumable:
        receipt["verdict_before"] = verdict(state)
        receipt["files_moved"] = []
        receipt["moved_hashes"] = {}
        receipt["moved_hashes_outside"] = {}
        receipt.pop("refused", None)
    before_verdict = receipt.get("verdict_before") or verdict(state)
    receipt["verdict_before"] = before_verdict
    _before_copy(box, receipt)
    # Z11 B1: capture delegation settings before anything is folded, so the
    # record is the client's own values, not a half-converted state.
    receipt["delegation_before"] = _delegation_capture(box.cfg())
    # A killed run removes an agent AFTER flushing its receipt row, so a row
    # whose entry is gone from the roster but still says done: false was folded.
    # Prove it here, or --rollback skips it (item 14) and the client's agent
    # never comes back. Any other not-done row is left exactly as it was.
    _finish_gone_rows(box, receipt)
    flush_receipt(box, receipt)

    table = _table()
    heads_by_dept = {}
    for head in plan.get("heads", []) + plan.get("custom_heads", []):
        # G8: placeholder heads never enter the convert order.
        if _placeholder_slug(str(head.get("department") or "")) \
                or _placeholder_slug(str(head.get("label") or "")):
            receipt.setdefault("skipped_heads", []).append(
                {"id": head.get("id"), "reason": "placeholder department"})
            continue
        heads_by_dept[str(head.get("department") or "")] = head
    folds_by_dept = {}
    held_detail = []
    for agent_id in (plan.get("retire_allow_list") or []) if fold_supported else []:
        name = agent_id[5:] if agent_id.lower().startswith("dept-") else agent_id
        # G8: live placeholder phantom (workspace "None") folds into nothing;
        # its head must not block, and expected already excludes it.
        _ph_entry = _entry(box.cfg(), agent_id)
        if _placeholder_slug(name) and isinstance(_ph_entry, dict) \
                and not _valid_workspace(_ph_entry.get("workspace")):
            folds_by_dept.setdefault("__placeholder__", []).append(agent_id)
            continue
        if _ours_kind(agent_id, table) == "junk":
            # U24: a junk id has no department meaning; it is retired to
            # agents-retired with no head fold, never silently skipped.
            folds_by_dept.setdefault("__junk__", []).append(agent_id)
            continue
        head_id = _head_for(name, table)
        if not head_id or head_id in FORBIDDEN:
            continue  # no head to fold into: the agent stays, never folded blind
        if _group_held(box, head_id):
            # Rule 8: an operator-archived group row holds its old agents live; folding them
            # each run only for the walk to bring them back is churn that never converges.
            held_detail.append((agent_id, "group row archived by someone else: held, old agent stays live"))
            continue
        for dept_id, head in heads_by_dept.items():
            if str(head.get("id")) == head_id:
                folds_by_dept.setdefault(dept_id, []).append(agent_id)
                break
    order = sorted(set(heads_by_dept) | set(folds_by_dept))
    peak = live_start
    added = 0
    folded = 0
    pending = None
    failure = None
    deferred_heads = []
    pending_detail = []
    step_failed = _RUN_FAILED  # shared with do_convert so a raise after the folds still counts them
    pending_detail.extend(held_detail)
    if held_detail and not pending:
        pending = held_detail[0][1]
    fold_stop = []  # set once the failure is the same for every fold: next run finishes

    def add_head_now(dept_id, head):
        """Register one head when the budget allows; defer it otherwise (item 10)."""
        nonlocal peak, added
        head_id = str(head.get("id") or "")
        folder = head_folder(_trees, dept_id)
        # G8: a live phantom entry (real folder exists, workspace "None")
        # is re-registered once with the real folder; never left as None.
        _live_entry = _entry(box.cfg(), head_id)
        if isinstance(_live_entry, dict) and not _valid_workspace(_live_entry.get("workspace")) \
                and folder is not None:
            _fix_ws = str(folder)
            def _repair_ws(cfg, _hid=head_id, _ws=_fix_ws):
                ent = _entry(cfg, _hid)
                if isinstance(ent, dict):
                    ent["workspace"] = _ws
                    return True
                return False
            _config_write(box, _repair_ws)
            # C12: same guard as _add_head -- a repaired head already on the
            # receipt is never recorded twice.
            if head_id not in {r.get("id") for r in receipt.get("added") or []
                               if isinstance(r, dict)}:
                receipt.setdefault("added", []).append(
                    {"id": head_id, "entry": _entry(box.cfg(), head_id),
                     "repaired_workspace": _fix_ws})
            receipt.setdefault("skipped_heads", []).append(
                {"id": head_id, "reason": "repaired workspace None -> %s" % _fix_ws})
            flush_receipt(box, receipt)
            _live_entry = _entry(box.cfg(), head_id)
        if isinstance(_entry(box.cfg(), head_id), dict):
            # The entry stands (never rewritten, never re-recorded), but its
            # shared copies may be missing (canary problem 4, the
            # dept-creative-media case). Create only what is missing or
            # empty from the CEO's folder; existing copies are never touched.
            if folder is not None:
                entry = _entry(box.cfg(), head_id) or {}
                agent_dir = Path(str(entry.get("agentDir") or box.agents / head_id))
                _ensure_head_folder(
                    box,
                    {"id": head_id, "agentDir": str(agent_dir)},
                    _shared_template(box))
                # TOP1: a kept custom head's own files are never written
                # here either (C1F derived-row write removed at the seam).
            return "exists"
        if _depth(box.cfg()) + 1 > limit:
            return "no budget"
        if folder is None:
            receipt.setdefault("skipped_heads", []).append(
                {"id": head_id, "reason": "no department folder for %s" % dept_id})
            return "exists"
        row = {"id": head_id, "name": str(head.get("name") or head_id),
               "workspace": str(folder), "agentDir": str(box.agents / head_id)}
        if isinstance(_entry(box.cfg(), head_id), dict):
            # Already registered (a repeated or resumed run): never rewrite a
            # live head's entry and never record it twice. A rerun that rebuilt
            # the entry erased whatever had been set on the head since the first
            # conversion (heartbeat, description) and doubled `added`.
            return "ok"
        for _try in range(FOLD_TRIES):  # rule 5: a failed step retries up to 3 times in one run
            try:
                _add_head(box, receipt, row, _trees)
                break
            except HeadFilesFailed as exc:
                return str(exc)
            except (Failed, ValueError, OSError) as exc:  # a raised step is a failed step, not an end of run
                if _try == FOLD_TRIES - 1:
                    return "head add failed: %s" % exc
        added += 1
        peak = max(peak, _depth(box.cfg()))
        return "ok"

    def fold_dept(dept_id):
        """Fold this department's specialties one at a time, in the given order."""
        nonlocal folded, pending, failure
        head_id = str((heads_by_dept.get(dept_id) or {}).get("id") or "")
        for agent_id in folds_by_dept.get(dept_id, []):
            if dept_id == "__placeholder__":
                # G8 phantom: drop the placeholder entry itself; no head,
                # no bindings/jobs move (entry never had a folder).
                _ph = _entry(box.cfg(), agent_id)
                if isinstance(_ph, dict):
                    _config_write(box, lambda cfg, a=agent_id: _del_entry(cfg, a))
                    row = {"id": agent_id, "done": True, "head": "",
                           "placeholder_phantom": True, "entry": _ph}
                    existing = [r for r in receipt.setdefault("retired", [])
                                if r.get("id") == agent_id]
                    if existing:
                        existing[0].update(row)
                    else:
                        receipt["retired"].append(row)
                    flush_receipt(box, receipt)
                    folded += 1
                continue
            if dept_id != "__junk__" and not isinstance(_entry(box.cfg(), head_id), dict):
                break
            if fold_stop:
                pending = pending or fold_stop[0]
                pending_detail.append((agent_id, "not tried: " + fold_stop[0]))
                continue
            _f0 = time.monotonic()
            word, why = _fold_step(box, receipt, agent_id, head_id)
            tries = 1
            while word == "failed" and tries < FOLD_TRIES:
                _undo_failed_fold(box, receipt, agent_id)
                tries += 1
                word, why = _fold_step(box, receipt, agent_id, head_id)
            # Item 52 (L2): one flushed progress line per agent during folds,
            # same as the per-agent delete line, so a 70-minute run is not silent.
            if head_id:
                print("%s fold %s -> %s: %s after %ds" % (
                    P, agent_id, head_id, word, int(time.monotonic() - _f0)), flush=True)
            else:
                print("%s retire junk %s: %s after %ds" % (
                    P, agent_id, word, int(time.monotonic() - _f0)), flush=True)
            in_flight = word == "retire-pending" and any(
                r.get("id") == agent_id and r.get("delete_pending") for r in receipt["retired"])
            if word == "ok":
                folded += 1
            elif word == "retire-pending" and not in_flight:
                pending = pending or why
                pending_detail.append((agent_id, why))
            else:
                # Decision 5: after the retries, undo only THIS step; every
                # other department stays converted and the run goes on.
                # U25: a delete still in flight is not undone: when it lands it
                # would take the put-back connections and jobs with it.
                if not in_flight:
                    _undo_failed_fold(box, receipt, agent_id)
                pending = pending or why
                pending_detail.append((agent_id, why))
                step_failed[agent_id] = why
                # Same refusal for a second agent, or an unreadable gateway:
                # more tries cost hours; stop and let the next run finish (rule 8).
                _same = [w for a, w in step_failed.items() if a != agent_id
                         and _failure_kind(w, a) == _failure_kind(why, agent_id)]
                if _same or "unreadable" in str(why):
                    fold_stop.append(str(why))

    # Pass 1, id order: departments that fold agents, each head registered then
    # its specialties folded one at a time, so the count never rises past
    # max(start, expected) + 1. A head-only department needs a free slot and has
    # no fold to free it, so all of them wait for pass 2.
    deferred_heads = [d for d in order if not folds_by_dept.get(d)]
    for dept_id in [d for d in order if folds_by_dept.get(d) and d != "__junk__"]:
        head = heads_by_dept.get(dept_id)
        head_id = str(head.get("id")) if head else ""
        if head and head_id not in ADD_GUARD and not isinstance(_entry(box.cfg(), head_id), dict):
            word = add_head_now(dept_id, head)
            if word not in ("ok", "exists", "no budget", "folder missing"):
                pending = pending or word
                pending_detail.append((head_id, word))
                step_failed[head_id] = word
                continue
            if word == "folder missing":
                pending = pending or "department folder missing: %s" % dept_id
                continue
            if word == "no budget":
                deferred_heads.append(dept_id)
                continue
        fold_dept(dept_id)
    # Pass 2: the head-only departments, in id order, after the folds freed room.
    for dept_id in sorted(deferred_heads):
        word = add_head_now(dept_id, heads_by_dept[dept_id])
        if word not in ("ok", "exists"):
            if word != "no budget":
                pending = pending or word
                pending_detail.append((str(heads_by_dept[dept_id].get("id")), word))
                step_failed[str(heads_by_dept[dept_id].get("id"))] = word
            else:
                pending = pending or "count would rise past %d: %s" % (limit, dept_id)
            continue
        fold_dept(dept_id)
    # Pass 3: junk ids (no department head) retire to agents-retired after the
    # heads are registered, so their connections can follow the live general head.
    if folds_by_dept.get("__junk__"):
        fold_dept("__junk__")

    # F3 (Fable Dec 21): register the three kept-by-name agents when they are
    # absent and their department folder exists (creative-media/podcast,
    # creative-media/presentations, leadership-planning/master-orchestrator).
    # They are never folded (FORBIDDEN); a missing folder says why and skips.
    for agent_id in KEPT_THREE:
        if agent_id.lower() in {str(x).lower() for x in _live_ids(box.cfg())}:
            continue
        folder = _kept_folder(_trees, agent_id)
        if folder is None:
            print("%s kept %s: no folder, dropped from expected" % (P, agent_id))
            continue
        if _depth(box.cfg()) + 1 > limit:
            print("%s kept %s: no budget (count would rise past %d)" % (P, agent_id, limit))
            continue
        row = {"id": agent_id, "name": KEPT_LABELS.get(agent_id, agent_id),
               "workspace": str(folder), "agentDir": str(box.agents / agent_id)}
        for _try in range(FOLD_TRIES):
            try:
                _add_head(box, receipt, row, _trees)
                added += 1
                peak = max(peak, _depth(box.cfg()))
                break
            except HeadFilesFailed as exc:
                pending = pending or str(exc)
                pending_detail.append((agent_id, str(exc)))
                step_failed[agent_id] = str(exc)
                break
            except (Failed, ValueError, OSError) as exc:
                if _try == FOLD_TRIES - 1:
                    pending = pending or "kept add failed: %s" % exc
                    pending_detail.append((agent_id, str(exc)))
                    step_failed[agent_id] = str(exc)

    # Canary problem 4: a head registered by an earlier killed run may hold no
    # shared copies; pass 1 never calls add_head_now for it, so the heads
    # proof failed forever. Heal every registered head's missing shared
    # copies here (create-only; existing bytes are never touched).
    shared_src = _shared_template(box)
    if shared_src is not None:
        for head in plan.get("heads", []) + plan.get("custom_heads", []):
            head_id = str(head.get("id") or "")
            entry = _entry(box.cfg(), head_id)
            if not isinstance(entry, dict):
                continue
            agent_dir = Path(str(entry.get("agentDir") or box.agents / head_id))
            _ensure_head_folder(box, {"id": head_id, "agentDir": str(agent_dir)},
                                shared_src)

    # P2 backfill: a head registered by an earlier run already holds its
    # CORE-05 files, so add_head_now never reaches _head_own_files for it
    # and it would keep lacking governing-personas.md forever. Create the
    # missing/stub file for every registered shipped head here, before the
    # memory proof, and record it as moved this run. Custom heads (no
    # table row) are untouched; valid files are untouched (idempotent).
    _gov_table = _table().get("departments") or {}
    for head in plan.get("heads", []) + plan.get("custom_heads", []):
        head_id = str(head.get("id") or "")
        dept_id = str(head.get("department") or "")
        if _placeholder_slug(dept_id) or _placeholder_slug(str(head.get("label") or "")):
            continue
        dept_row = _gov_table.get(dept_id)
        if not isinstance(dept_row, dict):
            dept_row = next((d for d in _gov_table.values()
                             if isinstance(d, dict) and str(d.get("agent") or "") == head_id), None)
            if isinstance(dept_row, dict):
                dept_id = str(dept_row.get("id") or dept_id)
        if not isinstance(dept_row, dict):
            continue  # custom department: client-owned folder, never stamped
        entry = _entry(box.cfg(), head_id)
        if not isinstance(entry, dict) or not _valid_workspace(entry.get("workspace")):
            continue
        folder = head_folder(_trees, dept_id)
        if folder is None:
            continue
        try:
            _gov_path = _ensure_governing_personas(box, dept_id, dept_row, folder)
        except Exception as exc:  # noqa: BLE001 - named, never silent
            _head_files_warn(head_id, "governing-personas: %s" % exc)
            continue
        if _gov_path:
            receipt.setdefault("files_moved", []).extend(
                _record_moved(receipt, [_gov_path], _trees, box.agents))
            flush_receipt(box, receipt)

    _mem_changed = _refresh_head_memory_paths(box, state, plan)
    if _mem_changed:
        print("%s memory paths refreshed for existing head(s): %s" % (P, ",".join(_mem_changed)))
    # Row A4: the CEO's name and its controls, in one write; the replaced name
    # is recorded once on the receipt so --rollback can put it back.
    ceo_seen = []
    receipt["ceo_name_before"] = receipt.get("ceo_name_before", "")
    receipt["delegation_before"] = receipt.get("delegation_before") or _delegation_capture(load_config_strict(box.config))
    _config_write(box, lambda cfg: _ceo_write(cfg, state, ceo_seen))
    if ceo_seen and ceo_seen[0]:
        receipt["ceo_name_before"] = receipt.get("ceo_name_before") or ceo_seen[0]
    _repair_changed = _repair_step(box, state, receipt)
    s11 = _retarget_successors(receipt)
    receipt["delegation_reachability"] = _reachability_report(load_config_strict(box.config), s11)
    flush_receipt(box, receipt)
    proof_before = load_config_strict(box.receipt.with_suffix(".config.before.json")) \
        if box.receipt.with_suffix(".config.before.json").is_file() else None
    _settings_failed_here = False
    if proof_before is not None:
        # A2/G2: a pre-existing head that received folds now also differs (its own
        # entry change) -- the touched set names every id this run added,
        # folded, restored, or repaired this run (kept three included), so
        # the converter's own write is never "outside the plan".
        touched = _touched_ids(receipt, changed=set(_repair_changed)) | set(_mem_changed) \
            | _memory_only_ids(proof_before, load_config_strict(box.config))
        ok_settings, why = _prove_settings(proof_before, load_config_strict(box.config), touched, s11,
                                           receipt=receipt, custom_heads=_custom_head_ids(plan))
        if not ok_settings:
            # Decision: never write a saved copy back and never roll back. A
            # section the converter does not own changed; record it, finish,
            # tell the operator (the receipt carries it).
            _settings_failed_here = True
            receipt["settings_proof_failure"] = why
            print("%s settings proof failure recorded, nothing written back: %s" % (P, why))
            _OPERATOR_NOTES.append("settings proof failure recorded: %s" % why)
        else:
            _retire_settings_failure(receipt, "settings proof passed in this run")
        # F2 (rerun2 item 3b): a refusal from an earlier run must not survive
        # a run whose fresh settings proof passes against the live config.
        # The stale "settings agents.defaults changed" value kept printing
        # on boxes whose live value was byte-equal all along, hiding the
        # real blocker. Clear it here, before any later failure path.
        if "refused" in receipt:
            receipt.pop("refused", None)
    receipt["peak_live"] = peak
    # No-op plan (live already equals expected, nothing folded or added this
    # run): recompute the before proofs so a finished box reaches
    # consolidated instead of failing forever on a stale receipt (problem 4).
    plan_now = _plan_for(box, box.st(), jobs=jobs if jobs_ok else None)
    noop = (not failure and not pending and added == 0 and folded == 0
            and set(_live_ids(box.cfg()))
            == set((plan_now or {}).get("expected_agents") or []))
    if noop:
        before_verdict = verdict(box.st())
        receipt["verdict_before"] = before_verdict
        receipt.pop("refused", None)
    ok_verdict = verdict(box.st()) == before_verdict
    # G2 self-heal (roll-4 dept-creative-media): a lagging head shared copy
    # is refreshed from the CEO core and recorded before the proof, so it
    # never blocks CONSOLIDATED forever. Divergent content stays a failure.
    _linked_custom = _ensure_custom_workspace_tree(box, box.st(), plan=plan)
    if _linked_custom:
        _linked_rows = receipt.setdefault("custom_workspace_linked", [])
        for _lid in _linked_custom:
            if _lid not in _linked_rows:
                _linked_rows.append(_lid)
        flush_receipt(box, receipt)
        print("%s custom department(s) linked into workspace tree: %s" % (P, ",".join(_linked_custom)))
    healed_rows = _heal_stale_shared_copies(box, box.st(), plan=plan)
    if healed_rows:
        receipt = box.rc()
    # Fable F1: moved digests only; no whole-tree live memory guard.
    ok_memory, why_memory = _moved_digests_ok(receipt, _trees, box.agents, box=box)
    ok_heads, why_heads = _proof_heads(box, box.st())
    if not ok_heads:
        print("%s heads proof: %s" % (P, why_heads))
    # G2: before the walk reads the board and jobs, the converter re-points
    # dead-card tasks and non-live job owners itself (repair.finish also
    # reconciles the board; this also runs when the repair could not).
    _reconcile_before_gate(box, receipt)
    _routing_ok = _routing_walk_and_switch(box, receipt)
    if not _routing_ok:
        step_failed["routing-walk"] = _ROUTING_WHY  # rule 9: a walk that fails every run raises the flag
    plan2 = _plan_for(box, box.st(), jobs=jobs if jobs_ok else None)
    live_now = _live_ids(box.cfg())
    expected_now = set((plan2 or {}).get("expected_agents") or [])
    _blockers = _repair_blockers(box)
    if _blockers:
        print("%s consistency: %s" % (P, "; ".join(_blockers)))
    done = (not failure and not pending and ok_memory and ok_verdict and jobs_ok
            and fold_supported and ok_heads and bool(expected_now)
            and set(live_now) == expected_now and not _blockers and _routing_ok)
    if done:
        global _SWEEP_OK
        _SWEEP_OK = True
        try:
            _catchup_retired_folders(box, receipt)
        except Exception as exc:  # noqa: BLE001 - fail closed, never hide it
            receipt["completed"] = False
            flush_receipt(box, receipt)
            return _emit(box, "failed",
                         reason="retired-folder catch-up failed: %s" % exc,
                         plan=plan2)
        _state_update(box, lambda st: st.update({MARKER_KEY: MARKER, PHASE_KEY: "retired"}))
        # U35: live == expected holds here, so a done row that is live names an agent put back since: it
        # stays, exactly as in _finish_verified, or proof check 3 refuses this run and only the next one ends.
        _reconcile_receipt_rows_with_live(box, receipt)
        _migrate_convert_retired(box, receipt)  # D2 one-time
        receipt["completed"] = True
        receipt["pending"] = {}  # BOX-HOTFIX 20261211e H3
        receipt["step_failures"] = {}
        receipt["finished_phase"] = "convert"
        if noop and not _settings_failed_here:
            # A stale settings_proof_failure from an earlier run retires on a
            # no-write done run, as _finish_verified retires it on the
            # consolidated path; a failure this run's proof recorded stays and
            # still blocks prove condition 6.
            _retire_settings_failure(receipt, "no converter write in a verified-done run")
        client_note(box, receipt)
        flush_receipt(box, receipt)
        print("%s converted: added %d head(s), folded %d, peak_live=%d"
              % (P, added, folded, peak))
        _archive_stale_parity_marker(box, consolidated=True)  # N5
        _note_board_gap(box)
        return _emit_consolidated(box, plan=plan2)  # D1: prove decides the word
    receipt["completed"] = False
    _note_step_failures(receipt, step_failed)
    if _routing_ok and pending:
        print("%s routing switch on with work left: %s" % (P, "; ".join(
            "%s (%s)" % (a, w) for a, w in pending_detail) or pending))
    if failure or not ok_memory or not ok_verdict:
        if not ok_memory:
            receipt["refused"] = why_memory or "memory hash changed during convert"
        elif not ok_verdict:
            receipt["refused"] = "completion verdict changed"
        flush_receipt(box, receipt)
        reason = receipt.get("refused") or failure
        print("%s failed: %s" % (P, reason))
        return _emit(box, "failed", reason=reason, plan=plan2)
    if not fold_supported:
        reason = why_delete
    elif not jobs_ok:
        reason = "scheduled jobs unread"
    elif pending:
        # REPAIR4 seam (C11 x C3): a fold deferral (sessions unreadable /
        # agent active) is the actionable blocker and must name the head
        # reason first. The heads proof still blocked `done` above and is
        # printed on its own line; C3's marker naming applies when no
        # fold is pending.
        reason = pending
    elif not ok_heads:
        # FINAL C3: name the heads proof that blocked the marker. The old
        # fallthrough printed only "N live, N expected", hiding why a
        # finished roster never consolidated (canary6 lines 326-328).
        reason = "heads proof: %s" % (why_heads or "failed")
    elif not expected_now:
        reason = "planner has no expected_agents"
    elif _blockers:
        reason = "consistency: %s" % _blockers[0]
    elif not _routing_ok:
        reason = "routing walk: a department or board row is not proven to reach a live agent (%s)" % _ROUTING_WHY
    else:
        reason = "%d live, %d expected" % (len(live_now), len(expected_now))
    pending_rows = {}
    for agent_id, why in pending_detail:
        if agent_id:
            pending_rows[agent_id] = why
    receipt["pending"] = pending_rows or {"left": reason}
    flush_receipt(box, receipt)
    print("%s retire-pending: %s" % (P, reason))
    return _emit(box, "retire-pending", reason=reason, plan=plan2)


def do_convert(box):
    """Rule 6, however it ends: an exception after the first fold or head add still gets the
    routing walk and switch, so no department is left pointing at a deleted agent.
    Accepted exception to rule 1 (older than this PR): the journal and phantom-head repairs at
    the top of _do_convert write before the gateway, openclaw and cap checks; they only touch
    workspace-'None' phantom entries and retiring rows for agents already configured."""
    _RUN_FAILED.clear()
    try:
        prev_sf = (box.rc().get("step_failures") or {}) if isinstance(box.rc().get("step_failures"), dict) else {}
    except Exception:  # noqa: BLE001 - an unreadable receipt counts nothing
        prev_sf = {}
    try:
        return _do_convert(box)
    except Exception as exc:  # noqa: BLE001 - rule 6 and 9: any error type takes the walk, count and STATUS path
        failed = dict(_RUN_FAILED)
        failed["convert:%s" % type(exc).__name__] = str(exc)
        try:
            receipt = box.rc()
            # Rule 9: a step that raises every run still counts; restore the count first so a
            # note already made this run is not added twice.
            receipt["step_failures"] = dict(prev_sf)
            try:
                if (receipt.get("added") or receipt.get("retired")) and not _routing_walk_and_switch(box, receipt):
                    failed["routing-walk"] = _ROUTING_WHY
            except Exception as walk_exc:  # noqa: BLE001 - a walk that raises still counts as a failed step
                failed["routing-walk"] = "routing walk raised: %s" % walk_exc
            _note_step_failures(receipt, failed)
            flush_receipt(box, receipt)
        except Exception as walk_exc:  # noqa: BLE001 - named, the failure below still reports
            print("%s routing walk after failure: %s" % (P, walk_exc))
        print("%s failed: %s" % (P, exc))
        extra = [k for k in failed if not k.startswith("convert:")]
        return _emit(box, "failed", reason=str(exc) + ("; steps failed: %s" % ", ".join(sorted(extra)) if extra else ""))


def do_retire(box, only=None):
    canary_refusal = _canary_gate(box)
    if canary_refusal:
        return _emit(box, "refused", reason=canary_refusal)
    state = box.st()
    if state.get(MARKER_KEY) != MARKER:
        print("%s retire-pending: add phase has not run (%s != %s)"
              % (P, MARKER_KEY, MARKER))
        return _emit(box, "retire-pending", reason="add phase has not run")
    try:
        _repair_retiring_for_live(box)
    except Exception as exc:  # noqa: BLE001
        return _emit(box, "failed", reason="journal repair failed: %s" % exc)
    proofs = retire_proofs(box, state)
    # G5: gateway-health proof can fail mid-restart; wait bounded for a
    # readable list once before declaring the proof failed.
    if not proofs.get("gateway-health", (True,))[0]:
        _gw, _gw_why = _wait_gateway_readable()
        if _gw is not None:
            proofs["gateway-health"] = (True, "gateway readable after wait")
    failed = {key: detail for key, (ok, detail) in proofs.items() if not ok}
    receipt = box.rc()
    receipt.setdefault("version", 1)
    receipt.setdefault("added", [])
    receipt.setdefault("retired", [])
    if failed:
        receipt["phase"] = "retire"
        receipt["pending"] = failed
        receipt["completed"] = False
        flush_receipt(box, receipt)
        unsupported = any(str(detail).startswith("unsupported")
                          for detail in failed.values())
        word = "retire-pending"
        print("%s %s: %s" % (P, word, "unsupported" if unsupported
                             else ", ".join(sorted(failed))))
        for key in sorted(failed):
            print("  proof %-24s %s" % (key, failed[key]))
        return _emit(box, word, reason="unsupported" if unsupported
                     else ", ".join(sorted(failed)))
    cfg = box.cfg()
    # F1 (RC1): moved digests prove against every tree.
    depts_root = departments_trees(box, state)
    receipt.update({"phase": "retire", "completed": False, "pending": {}})
    flush_receipt(box, receipt)
    # A5: the retire phase plans against the job list (core_roster marks every
    # candidate "scheduled jobs unread" with jobs=None -> empty fold list).
    jobs, jobs_ok = _cron_list(box)
    if not jobs_ok:
        print("%s retire-pending: scheduled jobs unread" % P)
        return _emit(box, "retire-pending", reason="scheduled jobs unread")
    finished = _finish_gone_rows(box, receipt, only)
    plan = _plan_for(box, state, jobs=jobs)
    allow, kept = _retire_candidates(box, state, plan)
    if only:
        allow = [a for a in allow if a == only]
        if not allow and not finished:
            print("%s refused: %s is not on the fold list" % (P, only))
            return _emit(box, "refused", reason="not on the fold list: %s" % only)
    receipt["kept"] = kept
    receipt["delegation_before"] = receipt.get("delegation_before") or _delegation_capture(cfg)
    flush_receipt(box, receipt)
    done = {row.get("id") for row in receipt["retired"] if row.get("done")}
    live_now = set(_live_ids(box.cfg()))
    retired = len(finished)
    for agent_id in allow:
        if agent_id in done and agent_id not in live_now:
            continue
        row = next((r for r in receipt["retired"] if r.get("id") == agent_id), None)
        if row is not None and agent_id in done and agent_id in live_now:
            # A5: a done row whose id came back live (a restore outside
            # --rollback) folds again; keep the old archive path for audit.
            hist = list(row.get("archived_history") or [])
            if row.get("archived_to") or row.get("archived"):
                hist.append({k: row.pop(k) for k in list(row)
                             if k.startswith("archived") and k != "archived_history"})
            row["archived_history"] = hist
            row["done"] = False
            row.pop("restored", None)
            done.discard(agent_id)
            flush_receipt(box, receipt)
        if row is None:
            row = {"id": agent_id, "done": False}
            receipt["retired"].append(row)
        junk = _ours_kind(agent_id) == "junk"
        entry = _entry(box.cfg(), agent_id)
        if not isinstance(entry, dict):
            # Z11-D1R: gone but not done (archive refused / killed between
            # delete and retarget): route through _fold_one so its
            # already-gone sweep completes the delegation retarget.
            head_id = "" if junk else str(row.get("head") or _head_for(
                agent_id[5:] if agent_id.startswith("dept-") else agent_id) or "")
            if junk or head_id:
                if head_id:
                    row["head"] = head_id
                _fold_one(box, receipt, agent_id, head_id)
            continue
        row["entry"] = json.loads(json.dumps(entry))
        row["old_model"] = entry.get("model")
        head_id = "" if junk else _head_for(agent_id[5:] if agent_id.startswith("dept-") else agent_id)
        if not head_id and not junk:
            receipt.setdefault("pending", {})[agent_id] = "fold target unresolved: %s" % agent_id
            flush_receipt(box, receipt)
            continue
        row["head"] = head_id
        flush_receipt(box, receipt)  # receipt on disk BEFORE anything is removed
        word, why = _fold_one(box, receipt, agent_id, head_id)
        if word == "retire-pending":
            receipt.setdefault("pending", {})[agent_id] = why
            flush_receipt(box, receipt)
            print("%s retire-pending: %s" % (P, why))
            continue
        if word != "ok":
            receipt["retirePartial"] = "%s: %s" % (agent_id, why)
            flush_receipt(box, receipt)
            print("%s failed: %s" % (P, why))
            return _emit(box, "failed", reason=why)
        retired += 1
    # Z11 B3: the effective reachability, and every target-specific conflict,
    # stays visible with the setting each one kept.
    receipt["delegation_reachability"] = _reachability_report(
        box.cfg(), _retarget_successors(receipt))
    if receipt.get("pending"):
        receipt["completed"] = False
        flush_receipt(box, receipt)
        reason = "; ".join(sorted(receipt["pending"].values()))[:200]
        return _emit(box, "retire-pending", reason=reason)
    _state_update(box, lambda st: st.update({PHASE_KEY: "retired"}))
    receipt["completed"] = True
    receipt["finished_phase"] = "retire"
    # Fable F1: moved digests only; no whole-tree live memory guard.
    ok_retire_memory, why_retire_memory = _moved_digests_ok(
        receipt, depts_root, box.agents, box=box)
    if not ok_retire_memory:
        receipt["completed"] = False
        receipt["refused"] = why_retire_memory
        flush_receipt(box, receipt)
        print("%s refused: %s" % (P, why_retire_memory))
        return _emit(box, "refused", reason=why_retire_memory)
    try:
        _sweep_retired_folders(box, receipt)
    except Exception as exc:  # noqa: BLE001 - fail closed, never hide it
        receipt["completed"] = False
        flush_receipt(box, receipt)
        print("%s failed: retention sweep: %s" % (P, exc))
        return _emit(box, "failed", reason="retention sweep failed: %s" % exc)
    flush_receipt(box, receipt)
    worksheet = _write_reconciliation_worksheet(box, receipt)
    if worksheet:
        print("%s reconciliation worksheet: %s" % (P, worksheet))
    print("%s retired %d agent(s)" % (P, retired))
    # A3: with no --only, a retire that leaves the box consolidated finishes the
    # receipt at finished_phase=convert in the same run. With --only one agent is
    # not a finished conversion: leave retire and point at --apply.
    if only is None:
        try:
            _is_cons = consolidated_now(box)
        except Exception as exc:  # noqa: BLE001 - a pending sweep/read never hides the retire result
            print("%s note: consolidated check after retire: %s" % (P, exc))
            _is_cons = False
        if _is_cons:
            ok_fin, word_fin, why_fin = _finish_verified(box, receipt, _plan_for(box, state), jobs_ok)
            if ok_fin:
                return _emit_consolidated(box)  # D1: prove decides the word
            if word_fin == "retire-pending":
                receipt = box.rc()
                receipt["completed"] = False
                receipt["pending"] = {"left": why_fin}
                flush_receipt(box, receipt)
            print("%s %s: %s" % (P, word_fin, why_fin))
            return _emit(box, word_fin, reason=why_fin)
    if only is not None:
        print("%s next: run --apply to verify and finish" % P)
    return _emit(box, "retired")


def do_rollback(box, remove_heads=False, only=None):
    receipt = box.rc()
    restored = removed = 0
    # Z11-D1: a retarget recorded on a row that never finished (pre-D1 boxes:
    # the write preceded a deferral) must still put the original ids back.
    # The agent is live on those rows (never deleted), so restoring the pair
    # of lists is the whole undo; entry/bindings/jobs stay untouched.
    _pending_ids = [
        (str(r.get("id") or ""), r) for r in (receipt.get("retired") or [])
        if isinstance(r, dict) and not r.get("done")
        and r.get("delegation_retargeted")]
    if _pending_ids and (
            not only or any(aid == only for aid, _ in _pending_ids)):
        def _put_pending(cfg, _rows=_pending_ids, _only=only):
            for aid, r in _rows:
                if _only and aid != _only:
                    continue
                _restore_delegation_refs(cfg, r)
            return True
        _config_write(box, _put_pending)
    for row in reversed(receipt.get("retired") or []):
        # U25: a pending delete already moved the agent's connections and jobs.
        if not (row.get("done") or row.get("delete_pending")):
            continue
        agent_id = row.get("id")
        if only and agent_id != only:
            continue
        entry = row.get("entry") or {}
        moved = row.get("bindings_moved") or []

        def put(cfg, agent_id=agent_id, entry=entry, jobs=row.get("jobs") or [],
                moved=moved, row=row):
            _put_entry_exact(cfg, agent_id, entry)
            _restore_delegation_refs(cfg, row)
            known = {_job_key(job) for job in _jobs(cfg)}
            for job in jobs:
                if _job_key(job) and _job_key(job) not in known and not _desk_job(
                        str(job.get("name") or "")):
                    cfg.setdefault("cron", {}).setdefault("jobs", []).append(job)
            return True

        # Folder first: once the entry is live again the protected-id guard would refuse it.
        archived_to = row.get("archived_to")
        _restore_archived_folder(box, agent_id, archived_to)
        _config_write(box, put)
        # Z06 B4: every original id comes back at most once, by key, skipping
        # exact successes and holding a row a later edit owns.
        try:
            _bindings_undo(box, agent_id, moved)
        except (Failed, ValueError):
            pass
        for moved in row.get("jobs_moved") or []:
            key = moved.get("id") if isinstance(moved, dict) else None
            if key and _openclaw() is not None:
                _cron_repoint(key, agent_id, box)  # proven by _prove_rollback below
        # H3 rollback: duplicate jobs this fold disabled come back enabled.
        for dup in row.get("jobs_disabled_duplicates") or []:
            key = dup.get("id") if isinstance(dup, dict) else None
            if key and _openclaw() is not None:
                _cron_set_enabled(key, True, box)
        # A4 steps 1/4: the row is no longer done (restored, archived paths kept
        # in history) and its archive obligation is dropped only when the folder
        # is actually back in agents/ (it may have been swept already).
        _mark_row_restored(row)
        if _folder_shaped(Path(box.agents) / str(agent_id)):
            _drop_obligation(box, agent_id, archived_to)
        restored += 1
        # D2: the rolled-back department is live again and must not stay
        # suppressed as converter-retired.
        try:
            _state_update(box, lambda st, _aid=agent_id: _unmark_retired(st, _aid))
        except Exception:  # noqa: BLE001 - the entry is back; state write best-effort
            pass
        # D3 (A4 step 5): a rollback of one fold keeps that agent kept, so no
        # later run folds it again.
        if only:
            try:
                _state_update(box, lambda st, _aid=agent_id: _keep_agent(
                    st, _aid, "restored by rollback --only"))
            except Exception:  # noqa: BLE001
                pass
    # A4 step 3: put the Command Center card binding and moved task owners back.
    if restored:
        _restore_ids = [str(r.get("id")) for r in receipt.get("retired") or []
                        if isinstance(r, dict) and r.get("restored") and r.get("restored_utc")
                        and (not only or str(r.get("id")) == only)]
        try:
            _rollback_cc(box, receipt, _restore_ids)
        except Exception as exc:  # noqa: BLE001 - the gateway proof still decides
            print("%s warn: Command Center rollback: %s" % (P, exc))

    if remove_heads:
        for row in receipt.get("added") or []:
            agent_id = row.get("id")
            if not agent_id:
                continue
            if only and agent_id != only:
                continue
            _config_write(box, lambda cfg, agent_id=agent_id: _del_entry(cfg, agent_id))
            removed += 1
        # The converter also widened the CEO entry (_ensure_ceo) and refreshed
        # existing-head memory paths (H3 _refresh_head_memory_paths); put every
        # pre-existing entry back deep-equal from the before copy, or a refreshed
        # head that was never retired/added keeps its new memory.search forever.
        before_copy = box.receipt.with_suffix(".config.before.json")
        if before_copy.is_file():
            try:
                before_cfg = load_config_strict(before_copy)
            except (Failed, ValueError):
                before_cfg = None
            if isinstance(before_cfg, dict):
                added_ids = {str(r.get("id") or "") for r in receipt.get("added") or []}
                def _restore_existing(cfg, _before=before_cfg, _added=added_ids, _only=only):
                    for aid, bent in (_entries(_before) or {}).items():
                        if str(aid) in _added or (_only and str(aid) != _only):
                            continue
                        if isinstance(bent, dict):
                            _put_entry_exact(cfg, str(aid), _with_live_model(cfg, str(aid), bent))
                    return True
                _config_write(box, _restore_existing)

        def clear(st):
            st.pop(MARKER_KEY, None)
            st.pop(PHASE_KEY, None)

        _state_update(box, clear)
    # A4 step 3: every task the board move reassigned for a restored agent goes back to it.
    try:
        _tasks_back = _restore_cc_tasks(box, receipt, [only] if only else None)
        if _tasks_back:
            print("%s rolled-back: %d task(s) returned to their restored card" % (P, _tasks_back))
        _board_back = _undo_cc_board(box, receipt, only)
        if _board_back:
            print("%s rolled-back: %d Command Center row(s) put back" % (P, _board_back))
    except Exception as exc:  # noqa: BLE001 - named, never silent
        print("%s warn: task restore failed: %s" % (P, exc))
    # Row A4: put the CEO's old name back when this conversion replaced it --
    # only on a full rollback (A4: --only restores one agent, not the CEO).
    old_name = str(receipt.get("ceo_name_before") or "")
    if only is None and old_name:
        def unname(cfg, old_name=old_name):
            entry = _entry(cfg, CEO_ID)
            if isinstance(entry, dict):
                entry["name"] = old_name
            return True

        _config_write(box, unname)
    if only is None:
        receipt["rolledBackAt"] = True
        # U2: put the jobs the repair re-pointed off "main"/"dept-ceo" back on their
        # recorded owner (full rollback only; a --only rollback restores one agent).
        for moved_job in receipt.get("jobs_repointed") or []:
            if not isinstance(moved_job, dict):
                continue
            jkey, old_owner = moved_job.get("id"), moved_job.get("from")
            if jkey and old_owner and _openclaw() is not None:
                _cron_repoint(jkey, old_owner, box)
        receipt.pop("jobs_repointed", None)
        try:  # U35: the same for bindings
            for moved_b in receipt.get("bindings_repointed") or []:
                _bindings_undo(box, moved_b["from"], [moved_b])
            receipt.pop("bindings_repointed", None)
        except (Failed, ValueError) as exc:  # the record stays for a retry
            print("%s warn: binding restore failed: %s" % (P, exc))
    flush_receipt(box, receipt)
    print("%s rolled-back restored=%d removed=%d" % (P, restored, removed))
    ok_gw, why = _prove_rollback(box, receipt, only)
    if not ok_gw:
        print("%s failed: %s" % (P, why))
        return _emit(box, "failed", reason=why)
    plan = _plan_for(box)
    if consolidated_now(box, plan):
        return _emit_consolidated(box, plan=plan)  # D1: prove decides the word, here too
    return _emit(box, "work", reason="rolled-back", plan=plan)


def _prove_rollback(box, receipt, only=None):
    """Item 14: the gateway's own list shows every restored id, binding and job."""
    # C11: rollback restores config (a restart point); wait ready first.
    ready, _why = _wait_gateway_ready()
    agents = _gateway_agents() if ready else None
    if agents is None:
        return False, "gateway does not show restored agents (list unreadable)"
    ids = list(agents)
    cfg = box.maybe_cfg()
    gateway_jobs, ok_jobs = _cron_list(box)
    job_source = gateway_jobs if ok_jobs else _jobs(cfg)
    owners = {_job_key(job): _job_agent(job) for job in job_source}
    for row in receipt.get("retired") or []:
        if not row.get("done"):
            continue
        agent_id = row.get("id")
        if only and agent_id != only:
            continue
        if agent_id not in ids:
            return False, "gateway does not show restored agents: %s" % agent_id
        live_entry = agents.get(agent_id) or {}
        old_entry = row.get("entry") or {}
        for key in ("name", "workspace", "agentDir"):
            if key in old_entry and key in live_entry and old_entry[key] != live_entry[key]:
                return False, "gateway entry differs for %s: %s" % (agent_id, key)
        bindings = cfg.get("bindings") or []
        for moved in row.get("bindings_moved") or []:
            if not isinstance(moved, dict):
                continue
            # Z06 B4: prove by key+occurrence, index only for a pre-Z06 record.
            if moved.get("undo") in ("row gone; left as found",) or \
                    str(moved.get("undo") or "").startswith("re-pointed by a later edit"):
                continue  # an undo that correctly held a newer edit is not a loss
            index, live_row = _binding_locate(bindings, moved,
                                              owners=_binding_owners(moved, agent_id))
            if index is None or str(live_row.get("agentId") or "") != agent_id:
                return False, "binding not restored: %s" % agent_id
        for moved in row.get("jobs_moved") or []:
            key = moved.get("id") if isinstance(moved, dict) else None
            if key and owners.get(key) != agent_id:
                return False, "job not restored: %s" % (moved.get("name") or key)
    return True, "gateway shows every restored agent"


def head_counts(live, plan):
    """(live core heads, sorted live custom team head ids): a client's own team
    is never one of the eleven, so the two are counted apart."""
    live = {str(x) for x in live}
    core = {str(h.get("id")) for h in (plan or {}).get("heads") or []}
    custom = {str(h.get("id")) for h in (plan or {}).get("custom_heads") or []}
    return len(live & core), sorted(live & custom)


def do_status(box, as_json=False):
    state = box.st()
    receipt = box.rc()
    _dedupe_added(receipt)
    jobs, jobs_ok = _cron_list(box)
    plan = _plan_for(box, state, jobs=jobs if jobs_ok else None)
    adds, _info = plan_add(box, state, plan)
    live = _live_ids(box.maybe_cfg())
    expected = (plan or {}).get("expected_agents") or []
    word = _check_word(box, state, plan, receipt)
    line = STATUS_LINE % (word, len(live), len(expected), len(receipt.get("added") or []),
                          len([r for r in (receipt.get("retired") or []) if r.get("done")]),
                          len([k for k in (plan or {}).get("kept") or []
                               if k.get("kind", "agent") == "agent"]), "-")
    unknown_agents = (plan or {}).get("unknown_agents") or []
    extras = (plan or {}).get("extras") or []
    result = {
        "root": str(box.root),
        "marker": state.get(MARKER_KEY),
        "phase": state.get(PHASE_KEY),
        "live_agents": list(live),
        "live_count": len(live),
        "planner": planner_name(),
        "expected_agents": expected,
        # The eleven core heads and a client's own team heads are counted apart.
        "core_heads": head_counts(live, plan)[0],
        "custom_team_heads": head_counts(live, plan)[1],
        "would_add": [row["id"] for row in (adds or [])],
        "would_fold": (plan or {}).get("retire_allow_list") or [],
        "held": (plan or {}).get("held") or [],
        "unknown_agents": unknown_agents,
        "extras": extras,
        "unknown": len(unknown_agents),
        "kept_no_folder": (plan or {}).get("kept_no_folder") or [],
        "receipt_phase": receipt.get("phase"),
        "receipt_completed": receipt.get("completed"),
        "added": [row.get("id") for row in receipt.get("added") or []],
        "retired": [row.get("id") for row in receipt.get("retired") or [] if row.get("done")],
        "retire_partial": receipt.get("retirePartial"),
        "pending": receipt.get("pending") or {},
        "peak_live": receipt.get("peak_live"),
        "status": word,
        "statusLine": line,
    }
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("%s status marker=%s phase=%s live=%d expected=%d unknown=%d"
              % (P, result["marker"] or "none", result["phase"] or "none",
                 len(live), len(expected), len(unknown_agents)))
        print("  heads: %d core + %d custom team head(s)"
              % (result["core_heads"], len(result["custom_team_heads"])))
        for key in ("added", "retired"):
            if result[key]:
                print("  %s: %s" % (key, ", ".join(result[key])))
        if result["pending"]:
            print("  pending: %s" % ", ".join(sorted(result["pending"])))
        if result["retire_partial"]:
            print("  retire-partial: %s" % result["retire_partial"])
        for row in unknown_agents:
            print("unknown %s %s" % (row.get("id"), row.get("reason") or ""))
        for row in extras:
            print("extra %s %s" % (row.get("id"), row.get("reason") or ""))
    print(line)
    return EXIT.get(word, 0)


def _live_ids_lower(cfg):
    return {str(x).lower() for x in _live_ids(cfg)}


def _prove_board(box):
    """F4 conditions 5 and 9: Command Center stale refs and board_unresolved, and
    (U26) where the board does not match the live roster.

    Returns {"checked": bool, "dead_bound": [...], "tasks_on_dead_cards": [...],
    "live_id_on_two_cards": [...], "board_unresolved": [...], "gaps": {...},
    "board": "path (rule)", "why": "", "case", "looked", "empty"}. ``checked`` False when no
    board was read: ``case`` (``cc_presence``) is then ``none`` when this box is proven to have
    no Command Center, else ``unproven``, which the caller fails and never counts as zero.
    """
    out = {"checked": False, "dead_bound": [], "tasks_on_dead_cards": [],
           "live_id_on_two_cards": [], "board_unresolved": [], "gaps": {}, "board": "", "why": "",
           "case": "unproven", "looked": "", "empty": []}
    if repair is None:
        out["why"] = "core_ceo_repair missing"
        return out
    try:
        found = repair.cc_presence(box.root)
    except Exception as exc:  # noqa: BLE001 - a lookup that failed proves nothing
        out["why"] = "Command Center lookup failed: %s" % exc
        return out
    out.update({k: found[k] for k in ("case", "why", "looked", "empty")})
    choice = found["choice"]
    if not choice:
        return out
    db, out["board"] = choice["path"], _board_line(choice)
    cfg = box.maybe_cfg() or {}
    try:
        if hasattr(repair, "cc_stale_refs"):
            stale = repair.cc_stale_refs(db, cfg, state=box.st(), receipt=box.rc()) or {}
            out["dead_bound"] = list(stale.get("dead_bound") or [])
            out["tasks_on_dead_cards"] = list(stale.get("tasks_on_dead_cards") or [])
            out["live_id_on_two_cards"] = list(stale.get("live_id_on_two_cards") or [])
        out["board_unresolved"] = list(repair.board_unresolved(db, cfg, state=box.st()) or [])
        out["gaps"] = repair.cc_head_gaps(db, cfg, receipt=box.rc())
        out["checked"] = True
    except Exception as exc:  # noqa: BLE001 - an unreadable board cannot be proven
        out["case"], out["why"] = "unproven", "board unread: %s [%s]" % (exc, out["board"])
    return out

_NO_CC = "no Command Center on this box"

def _case_line(board):
    """Prove's own line: which of the three cases this box is in, and what says so."""
    if board["case"] == "none":
        return "none on this box (looked at: %s)%s" % (board["looked"], "".join(
            "; 0-byte file, not a database: %s" % p for p in board["empty"]))
    return "board %s" % board["board"] if board["checked"] else "present but unproven: %s" % (board["why"] or "board unread")

def _absent_note(box, reason="-"):
    """``reason`` for a consolidated STATUS line: a box with no Command Center says so there."""
    if _prove_board(box)["case"] != "none":
        return reason
    return _NO_CC + ("; " + reason if reason != "-" else "")

def _board_verdict(board):
    """(condition 5 ok, condition 9 ok, condition 9 detail) for a board _prove_board read.
    Condition 5, plan F4: zero dead-bound cards, zero open tasks on dead/unbound/inactive cards,
    board_unresolved []; live_id_on_two_cards is printed too (reported, not part of it)."""
    ok5 = (not board["dead_bound"] and not board["tasks_on_dead_cards"]
           and not board["board_unresolved"])
    gaps = board["gaps"]
    said = ["%s [%s]: %s" % tuple(g) for g in gaps["heads"]] + ["%s: %s" % tuple(g) for g in gaps["no_card"]] \
        + ["%s on two cards: %s" % (a, ", ".join(ids)) for a, ids in gaps["two_cards"]] \
        + ["active card with no live agent: %s" % c for c in gaps["retire"]]
    tw = gaps.get("two_workspace_cards") or []
    tw_said = ["%s headed by two workspaces: %s" % (agent, ", ".join(
        "%s [%s] card=%s active=%d" % tuple(e) for e in entries)) for agent, entries in tw]
    detail = "workspaces=%d cards=%d agents=%d companies=%d wrong_heads=%d no_card=%d two_cards=%d two_workspace_cards=%d stale_cards=%d board=%s%s%s%s" % (
        gaps["workspaces"], gaps["cards"], gaps["agents"], gaps["companies"], len(gaps["heads"]), len(gaps["no_card"]),
        len(gaps["two_cards"]), len(tw), len(gaps["retire"]), board["board"],
        " note=" + gaps["note"] if gaps["note"] else "", " | " + "; ".join(said) if said else "",
        " | " + "; ".join(tw_said) if tw_said else "")
    return ok5, not said, detail

def _board_gap(box):
    """Why this box's board fails the proof, or "". A box proven to have no Command Center has no
    board to fail; the STATUS word is decided by _prove_gate."""
    board = _prove_board(box)
    if not board["checked"]:
        return "" if repair is None or board["case"] == "none" else "command center unproven: %s" % board["why"]
    ok5, ok9, detail = _board_verdict(board)
    return "" if ok5 and ok9 else "command center does not match the roster: %s" % (
        detail if not ok9 else "stale card links, see --prove-consolidated condition 5")


def _prove_retired_rows(box):
    """F4 condition 3: every receipt row done and not restored has a folder
    under agents-retired/ and no entry in openclaw.json. Returns (bad, total)."""
    rc = box.rc()
    cfg = box.maybe_cfg() or {}
    live = _live_ids_lower(cfg)
    retired = Path(box.agents_retired)
    swept = {str(d.get("id")) for d in
             ((_json(Path(box.retired_receipt)).get("sweep") or {}).get("deleted") or [])
             if isinstance(d, dict)}
    bad, total = [], 0
    for row in rc.get("retired") or []:
        if not isinstance(row, dict) or not row.get("done") or row.get("restored"):
            continue
        aid = str(row.get("id") or "")
        if not aid:
            continue
        total += 1
        has_folder = False
        arch = row.get("archived_to") or row.get("archived") or ""
        if arch and Path(str(arch)).is_dir():
            has_folder = True
        if not has_folder:
            # a swept folder is legitimate only when a sweep row records it
            if aid in swept:
                has_folder = True
            elif any(retired.glob(aid)) or any(retired.glob(aid + "-*")):
                has_folder = True
        if not has_folder:
            where = str(arch).strip() or "agents-retired/%s" % aid
            bad.append({"id": aid,
                        "why": "archived folder missing at %s; sweep receipt holds no record" % where})
        if aid.lower() in live:
            bad.append({"id": aid, "why": "entry still in openclaw.json"})
    return bad, total


def _prove_bindings_and_jobs(box):
    """F4 condition 4: no binding names a non-live id; no enabled scheduled job
    (read with the full-visibility flag, _cron_inventory) runs as a non-live id.
    A job whose own enabled flag is false is not running and does not fail."""
    cfg = box.maybe_cfg() or {}
    live = _live_ids_lower(cfg)
    bad = []
    for row in cfg.get("bindings") or []:
        if not isinstance(row, dict):
            continue
        aid = str(row.get("agentId") or "")
        if aid and aid.lower() not in live:
            bad.append({"kind": "binding", "id": aid, "why": "binding names a non-live id"})
    jobs, ok, why = _cron_inventory(box)
    if not ok:
        bad.append({"kind": "jobs", "id": "", "why": "scheduled jobs unread: %s" % (why or "unreadable")})
    else:
        default = _box_default_agent(box)
        for job in jobs or []:
            if _job_enabled(job) is False:
                continue  # disabled job: it does not run
            owner = _job_runs_as(job, default)
            if owner and owner.lower() not in live:
                bad.append({"kind": "job", "id": str(job.get("name") or job.get("id") or ""),
                            "agent": owner, "why": "job runs as a non-live id"})
    return bad, len(jobs or [])


def _prove_checks(box):
    """F4: read-only proof that a box is consolidated; exit 0 only when ALL hold.

    Returns (passed, checks, result, board). --prove-consolidated prints this;
    --apply's STATUS word is gated on it too (D1), so one function decides.

    Nine conditions (Fable Dec 21-22 F4, U26), each printed with its number:
      1 live ids == expected ids (F2), with live and target counts;
      2 extras empty;
      3 every receipt row done and not restored has a folder under agents-retired/
        and no entry in openclaw.json;
      4 no binding names a non-live id; no enabled scheduled job runs as a non-live id;
      5 Command Center cc_stale_refs zero dead-bound cards and zero open tasks on
        dead/unbound/inactive cards; board_unresolved [];
      6 receipt completed True, finished_phase convert, no pending / step_failures
        / refused / rolledBackAt;
      7 --check would add 0 and fold 0;
      8 unknown_agents listed (does not fail);
      9 Command Center matches the roster, EVERY company counted: each live
        workspace is headed by an active card bound to a live agent, each live
        agent has exactly one active card, and no active card of ours the app itself
        would retire is left. The board's path and the rule that chose it are printed.
        A card nothing proves ours (U35) fails neither 5 nor 9: it is printed as a warning.

    On a box PROVEN to have no Command Center (cc_presence "none") 5 and 9 do not apply: they
    carry ok None, are counted as not applicable and never as passed, and are left out of the
    returned checks, so the gate reads only conditions that can fail. An app, a service, a
    leftover database or a record of an install without a readable board is not that case: it
    fails both, named.
    """
    state = box.st()
    receipt = box.rc()
    jobs, jobs_ok = _cron_list(box)
    plan = _plan_for(box, state, jobs=jobs if jobs_ok else None)
    live = _live_ids(box.maybe_cfg())
    live_lower = {x.lower() for x in live}
    expected = list((plan or {}).get("expected_agents") or [])
    exp_lower = {str(x).lower() for x in expected}
    extras = list((plan or {}).get("extras") or [])
    unknown_agents = list((plan or {}).get("unknown_agents") or [])
    adds, _info = plan_add(box, state, plan) if plan is not None else ([], {})
    allow = list((plan or {}).get("retire_allow_list") or [])

    checks = []

    def add(num, name, ok, detail=""):
        checks.append({"n": num, "name": name, "ok": None if ok is None else bool(ok), "detail": str(detail)})
        return ok

    # 1 live ids == expected ids
    missing = sorted(exp_lower - live_lower)
    extra_ids = sorted(live_lower - exp_lower)
    add(1, "live == expected",
        bool(expected) and not missing and not extra_ids and len(live) == len(expected),
        "live=%d target=%d%s%s" % (
            len(live), len(expected),
            (" missing=" + ",".join(missing[:8])) if missing else "",
            (" extra=" + ",".join(extra_ids[:8])) if extra_ids else ""))
    # 2 extras empty
    add(2, "extras empty", not extras,
        "extras=%d%s" % (len(extras),
                         (" " + ",".join(str(e.get("id")) for e in extras[:8])) if extras else ""))
    # 3 retired rows archived and off the config
    bad_rows, total_rows = _prove_retired_rows(box)
    add(3, "retired rows archived", not bad_rows,
        "rows=%d bad=%d%s" % (total_rows, len(bad_rows),
                              (" " + "; ".join("%s: %s" % (b["id"], b["why"]) for b in bad_rows[:6]))
                              if bad_rows else ""))
    # 4 bindings and jobs name only live ids
    bad_refs, job_count = _prove_bindings_and_jobs(box)
    add(4, "bindings and jobs live", not bad_refs,
        "jobs=%d bad=%d%s" % (job_count, len(bad_refs),
                              (" " + "; ".join("%s %s" % (b["kind"], b["why"]) for b in bad_refs[:6]))
                              if bad_refs else ""))
    # 5 Command Center
    board = _prove_board(box)
    absent = board["case"] == "none"
    if not board["checked"]:
        add(5, "command center clean", None if absent else False,
            _NO_CC if absent else "unproven: %s" % (board["why"] or "board unread"))
    else:
        ok5, ok9, matches = _board_verdict(board)
        add(5, "command center clean", ok5,
            "dead_bound=%d tasks_on_dead_cards=%d live_id_on_two_cards=%d board_unresolved=%d%s"
            % (len(board["dead_bound"]), len(board["tasks_on_dead_cards"]),
               len(board["live_id_on_two_cards"]), len(board["board_unresolved"]),
               (" unresolved=" + ",".join(str(x) for x in board["board_unresolved"][:8]))
               if board["board_unresolved"] else ""))
    # 6 receipt is the finished convert receipt
    r6 = []
    if receipt.get("completed") is not True:
        r6.append("completed=%r" % receipt.get("completed"))
    if receipt.get("finished_phase") != "convert":
        r6.append("finished_phase=%r" % receipt.get("finished_phase"))
    for key in ("pending", "step_failures", "refused", "rolledBackAt", "settings_proof_failure"):
        if receipt.get(key):
            r6.append(key)
    add(6, "receipt finished", not r6, "; ".join(r6) if r6 else "completed convert, nothing pending")
    # 7 --check would add 0 and fold 0
    add(7, "check would add 0 fold 0", not adds and not allow,
        "would_add=%d would_fold=%d" % (len(adds), len(allow)))
    # 8 unknown_agents listed (does not fail)
    add(8, "unknown agents listed", True,
        "unknown=%d%s" % (len(unknown_agents),
                          (" " + ",".join(str(u.get("id")) for u in unknown_agents[:12]))
                          if unknown_agents else ""))
    # 9 the Command Center matches the roster
    if board["checked"]:
        add(9, "command center matches roster", ok9, matches)
    else:
        add(9, "command center matches roster", None if absent else False,
            _NO_CC if absent else "unproven: %s" % (board["why"] or "board unread"))
    applicable = [c for c in checks if c["ok"] is not None]
    passed = all(c["ok"] for c in applicable)
    result = {"mode": "prove-consolidated", "ok": passed, "checks": checks,
              "live": len(live), "expected": len(expected), "unknown": len(unknown_agents),
              "unknown_agents": unknown_agents, "extras": extras,
              "board": board["board"], "board_gaps": board["gaps"],
              "two_workspace_cards": board["gaps"].get("two_workspace_cards") or [],
              "not_applicable": [c["n"] for c in checks if c["ok"] is None] + (["two_workspace_cards"] if absent else []),
              "command_center": {k: board[k] for k in ("case", "board", "why", "looked", "empty")}}
    return passed, applicable, result, board


def prove_consolidated(box, as_json=False):
    """Print _prove_checks; exit 0 only when every condition passes.

    Always prints the two-workspace-cards line of its own: live workspaces naming
    two different cards of one agent (the app keeps one card per agent active, so
    one workspace ends with an inactive head). It changes no verdict by itself --
    condition 9 already fails on the inactive head or the duplicate -- so a roll
    can flag the limit per box even while the count is the only signal.
    Always prints which case applied too: no Command Center on this box, the board
    and the rule that chose it, or present but unproven and why.
    With a board it also prints the cards of unknown origin (U35): a warning, never a verdict."""
    passed, applicable, result, board = _prove_checks(box)
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for c in result["checks"]:
            print("%d. %s %s: %s" % (c["n"], "N/A" if c["ok"] is None else "PASS" if c["ok"] else "FAIL",
                                     c["name"], c["detail"]))
        print("command-center: %s" % _case_line(board))
        tw = result.get("two_workspace_cards") or []
        if board["checked"]:
            unknown = board["gaps"]["unknown_cards"]
            print("unknown-cards: %d%s" % (len(unknown), " WARNING: no live agent answers these and nothing proves "
                  "they are ours, so they were left as they are: %s" % ", ".join(unknown) if unknown else ""))
            print("two-workspace-cards: %d%s" % (len(tw), (" " + "; ".join(
                "%s: %s" % (agent, ", ".join("%s [%s] card=%s active=%d" % tuple(e) for e in entries))
                for agent, entries in tw)) if tw else ""))
        elif board["case"] == "none":
            print("two-workspace-cards: not applicable (%s)" % _NO_CC)
        else:
            print("two-workspace-cards: unproven (%s)" % (board["why"] or "board unread"))
        skipped = len(result["checks"]) - len(applicable)
        print("PROVE-CONSOLIDATED: %s (%d/%d%s)" % (
            "PASS" if passed else "FAIL", sum(1 for c in applicable if c["ok"]), len(applicable),
            "; %d not applicable" % skipped if skipped else ""))
    return 0 if passed else 1


def _prove_gate(box):
    """Failing prove conditions as labels, [] only when prove passes outright (D1).

    No exemptions: condition 3 (a folded agent whose folder was never shaped),
    conditions 5/9 on an installed, unreadable or unidentifiable Command Center,
    and condition 6 carrying only a recorded settings_proof_failure all block
    STATUS=consolidated exactly as --prove-consolidated fails them. The word
    means the proof passed; anything else is unfinished, named in reason=.
    On a box proven to have no Command Center prove itself says 5/9 do not
    apply; nothing is skipped here."""
    import contextlib
    import io
    try:  # silent: the planner's own lines must not double in --apply/--check output
        with contextlib.redirect_stdout(io.StringIO()):
            _passed, checks, _result, _board = _prove_checks(box)
    except Exception as exc:  # noqa: BLE001 - an unreadable proof is unproven, never consolidated
        return ["prove unreadable: %s" % exc]
    return ["%d %s: %s" % (c["n"], c["name"], " ".join(str(c["detail"]).split())[:400])
            for c in checks if not c["ok"]]


def _emit_consolidated(box, plan=None, reason="-"):
    """D1: STATUS=consolidated only when _prove_gate passes on the final state.

    A failing or unproven condition downgrades to retire-pending (exit 3):
    update-skills.sh records that as failed for this run and the roll
    continues; the next run re-proves from scratch, so an unrepairable gap
    (a second real client company) reports unfinished every run without
    latching state. --check's _check_word vetoes on the same gate (work)."""
    fails = _prove_gate(box)
    if fails:
        why = "prove-consolidated failed: " + "; ".join(fails)
        return _emit(box, "retire-pending", reason=why + ("; " + reason if reason != "-" else ""), plan=plan)
    return _emit(box, "consolidated", reason=_absent_note(box, reason), plan=plan)


def _proof_condition_1(box, cfg):
    """Condition 1 for one config: (ok, missing, extra). Shared by the proof
    and its known-bad selftest."""
    live = _live_ids(cfg)
    live_lower = {str(x).lower() for x in live}
    depts = departments_trees(box, box.st())
    plan = plan_roster(box.st(), cfg, jobs=[], departments_dir=depts)
    expected = list((plan or {}).get("expected_agents") or [])
    exp_lower = {str(x).lower() for x in expected}
    missing = sorted(exp_lower - live_lower)
    extra_ids = sorted(live_lower - exp_lower)
    ok = bool(expected) and not missing and not extra_ids and len(live) == len(expected)
    return ok, missing, extra_ids


def prove_consolidated_selftest(box):
    """F4 known-bad control: an in-memory copy with one bare `marketing` agent
    added and one head removed must return non-zero for BOTH; else the
    instrument is broken and this exits 4."""
    import copy

    base = copy.deepcopy(box.maybe_cfg() or {})

    def _entries(cfg):
        agents = cfg.setdefault("agents", {})
        ent = agents.get("entries")
        if not isinstance(ent, dict):
            ent = agents["entries"] = {}
        return ent

    added = copy.deepcopy(base)
    _entries(added)["marketing"] = {"name": "marketing"}
    ok_add, miss_add, extra_add = _proof_condition_1(box, added)

    removed = copy.deepcopy(base)
    ent = _entries(removed)
    head = next((str((d or {}).get("agent") or "dept-%s" % k)
                 for k, d in sorted((_table().get("departments") or {}).items())
                 if str((d or {}).get("agent") or "dept-%s" % k) in ent), "")
    if head:
        del ent[head]
    ok_rm, miss_rm, extra_rm = _proof_condition_1(box, removed)

    if not ok_add and not ok_rm:
        print("PROOF INSTRUMENT OK: bare marketing caught (%s); head removed caught (%s)"
              % (extra_add or miss_add, miss_rm or extra_rm))
        return 0
    print("PROOF INSTRUMENT BROKEN: add_marketing_caught=%s head_removed_caught=%s"
          % (not ok_add, not ok_rm))
    return 4


def do_catchup_retired(box):
    """R1 catch-up entry: carry+move leftover retired folders, link removal."""
    try:
        receipt = box.rc()
        moved = _catchup_retired_folders(box, receipt if receipt else None)
        if receipt and moved:
            flush_receipt(box, receipt)
    except Refused as exc:
        return _emit(box, "failed", reason="retired-folder catch-up refused: %s" % exc)
    _mig = (_json(Path(box.retired_receipt)).get("migrated_carry_this_run") or [])
    if not _pending_retired_folders(box, receipt) and not _carry_migration_pending(box):
        _archive_stale_parity_marker(box, consolidated=True)  # N5 catch-up success
    if _pending_retired_folders(box, receipt) or _carry_migration_pending(box):
        return _emit(box, "work",
                     reason="retired folders archived: %d, carry migrated: %d" % (len(moved), len(_mig)))
    return _emit_consolidated(box, reason="retired folders archived: %d, carry migrated: %d" % (len(moved), len(_mig)))


def _outside_blocks(text):
    """Text with every machine-written block cut out (what a client may edit)."""
    out, last = [], 0
    for start, stop in _core_files.generated_spans(text):
        if start >= last:
            out.append(text[last:start])
            last = stop
    out.append(text[last:])
    return "".join(out)


def do_rerecord_moved(box, path, reason, prior_bytes):
    """Re-record one moved file's digest after an authorized edit. Never edits the file.

    Redaction canary: Trevor ordered a name removed from text inside converter-
    written blocks; the recorded digest then mismatched forever. Proof the
    operator must give: the exact earlier text (``prior_bytes``). It must hash to
    the recorded digest, equal the live file once machine blocks are cut out, and
    the live file must be that text with characters only removed (the ordered edit).
    """
    if not str(reason or "").strip():
        return _emit(box, "refused", reason="--reason is required")
    if _core_files is None:
        return _emit(box, "refused", reason="core_files missing")
    live = Path(path)
    receipt = box.rc()
    hashes = receipt.get("moved_hashes")
    keys = {k for k in _rel_keys(str(live), departments_trees(box, box.st()), box.agents)
            if isinstance(hashes, dict) and k in hashes}
    if not keys:
        return _emit(box, "refused", reason="not a recorded moved file: %s" % live)
    try:
        live_bytes = live.read_bytes()
        live_text, prior_text = live_bytes.decode("utf-8"), prior_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _emit(box, "refused", reason="unreadable: %s" % exc)
    old = {hashes[k] for k in keys}
    if hashlib.sha256(prior_bytes).hexdigest() not in old:
        return _emit(box, "refused", reason="earlier text does not hash to the recorded digest")
    if _outside_blocks(prior_text) != _outside_blocks(live_text):
        return _emit(box, "refused", reason="difference lies outside machine blocks")
    _rest = iter(prior_text)  # the ordered edit is a removal: live must be prior with characters only taken out
    if not all(ch in _rest for ch in live_text):
        return _emit(box, "refused", reason="the edit is not a pure removal (text was added or changed)")
    new = hashlib.sha256(live_bytes).hexdigest()
    for k in keys:
        hashes[k] = new
    out_map = receipt.get("moved_hashes_outside")
    out_new = _outside_digest(live_text)
    if isinstance(out_map, dict) and out_new:
        out_map[new] = out_new
    receipt.setdefault("moved_rerecorded", []).append({
        "path": str(live), "old": sorted(old)[0], "new": new, "reason": reason,
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    flush_receipt(box, receipt)
    print("%s re-recorded %s %s -> %s" % (P, live.name, sorted(old)[0][:8], new[:8]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="CORE-09 core company converter")
    parser.add_argument("--root", help="OpenClaw root (default: /data/.openclaw or ~/.openclaw)")
    parser.add_argument("--apply", action="store_true", help="write; without it, plan only")
    parser.add_argument("--check", action="store_true", help="alias of the read-only plan")
    parser.add_argument("--phase", choices=("convert", "add", "retire", "catchup-retired", "repair"), default="convert")
    parser.add_argument("--only", help="with --phase retire or --rollback: one agent id")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--remove-heads", action="store_true",
                        help="with --rollback: also take the added heads off (their files stay)")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--prove-consolidated", action="store_true",
                        help="F4 read-only proof: exit 0 only when all nine conditions hold (5 and 9 do "
                             "not apply on a box proven to have no Command Center); "
                             "with --selftest run the known-bad control")
    parser.add_argument("--selftest", action="store_true",
                        help="with --prove-consolidated: known-bad control (bare marketing added, one head removed)")
    parser.add_argument("--repair-due", action="store_true",
                        help="print yes/no: a converted box still has CEO, label, delegation or carry defects")
    parser.add_argument("--archive-stale-parity-marker", action="store_true", help="archive a stale registry-parity refusal marker (N5); rc0 when clear, rc3 when stands")
    parser.add_argument("--unarchive-retired-folders", action="store_true",
                        help="undo R1 folder moves (folders back; config untouched)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--rerecord-moved", metavar="PATH",
                        help="re-record one moved file's digest; needs --prior-bytes - and --reason")
    parser.add_argument("--prior-bytes", choices=("-",),
                        help="read the file's earlier text from stdin (never written to disk)")
    parser.add_argument("--reason", help="why the digest changed (audit row)")
    parser.add_argument("--keep", metavar="ID",
                        help="record a named keep in build-state keptAgents (with --reason)")
    parser.add_argument("--unkeep", metavar="ID",
                        help="drop an id from build-state keptAgents")
    args = parser.parse_args(argv)
    box = Box(resolve_root(args.root))
    if not box.config.is_file():
        print("%s refused: no openclaw.json at %s" % (P, box.config))
        return _emit(box, "refused", reason="no openclaw.json")
    if (args.apply or args.rollback or args.rerecord_moved) and is_root():
        msg = _ROOT_REFUSAL
        print("%s refused: %s" % (P, msg))
        return _emit(box, "refused", reason=msg)
    try:
        load_config_strict(box.config)
    except ValueError as exc:
        print("%s refused: %s" % (P, exc))
        return _emit(box, "refused", reason="openclaw.json is not strict JSON")
    _bind_ceo(box)
    try:
        if args.keep or args.unkeep:
            if is_root():
                print("%s refused: running as root" % P)
                return _emit(box, "refused", reason="running as root")
            if args.unkeep:
                return _keep_command(box, args.unkeep, args.reason, unkeep=True)
            return _keep_command(box, args.keep, args.reason)
        if args.rerecord_moved:
            if args.prior_bytes != "-":
                return _emit(box, "refused", reason="--prior-bytes - is required")
            return do_rerecord_moved(box, args.rerecord_moved, args.reason,
                                     sys.stdin.buffer.read())
        if args.rollback:
            return do_rollback(box, args.remove_heads, args.only)
        if args.archive_stale_parity_marker:
            return do_archive_stale_parity_marker(box)
        if args.unarchive_retired_folders:
            return do_unarchive_retired(box)
        if args.repair_due:
            due = bool(_repair_blockers(box) or _memory_uncarried(box)) and \
                box.st().get(MARKER_KEY) == MARKER
            print("yes" if due else "no")
            return 0
        if args.status:
            return do_status(box, args.json)
        if args.prove_consolidated:
            if args.selftest:
                return prove_consolidated_selftest(box)
            return prove_consolidated(box, args.json)
        if not args.apply:
            return do_check(box, args.json)
        if args.phase == "catchup-retired":
            return do_catchup_retired(box)
        if args.phase == "add":
            return do_add(box)
        if args.phase == "retire":
            return do_retire(box, args.only)
        return do_convert(box)
    except Refused as exc:
        print("%s refused: %s" % (P, exc))
        return _emit(box, "refused", reason=str(exc))
    except RetirePending as exc:
        print("%s retire-pending: %s" % (P, exc))
        return _emit(box, "retire-pending", reason=str(exc))
    except Failed as exc:
        print("%s failed: %s" % (P, exc))
        return _emit(box, "failed", reason=str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
