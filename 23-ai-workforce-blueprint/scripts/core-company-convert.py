#!/usr/bin/env python3
"""CORE-09 -- convert an existing box to the core company (7D.2 / Fable 13).

    core-company-convert.py [--root DIR] check                 # default, read-only
    core-company-convert.py [--root DIR] --apply --phase add
    core-company-convert.py [--root DIR] --apply --phase retire
    core-company-convert.py [--root DIR] --rollback [--remove-heads]
    core-company-convert.py [--root DIR] --status [--json]

The live roster is the truth. A second run adds nothing; a killed run resumes;
--rollback re-registers every receipt entry exactly. Nothing under the
departments tree or agents/ is ever deleted in any mode. Files a head owns are
written only when missing (CORE-05); with CORE-05 absent they are skipped.
Run as the node user; root refuses.

Operator rescue desk (D15): the agent ``dept-rescue-rangers``, everything under
``departments/quality-reliability/rescue-rangers/`` (including ``repair-desk/``)
and the jobs ``rr-repair-desk-*`` / ``rr-check-*`` / ``rr-wake-*`` are never
registered, renamed, rewritten, moved or retired.

Writes: openclaw.json (under the shared state lock), the build state marker,
the receipt ``workspace/.core-company-convert.receipt.json`` and head files
that were missing. Every other byte is left alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
layout = _opt("department_layout")
try:
    import workforce_state
except Exception:  # noqa: BLE001
    workforce_state = None

MARKER_KEY = "rosterModel"
MARKER = "core-v1"
PHASE_KEY = "coreCompanyPhase"
CEO_ID = "main"
GENERAL_ID = "dept-general-task"
KEPT_THREE = ("dept-presentations", "dept-podcast", "dept-master-orchestrator")
DESK_AGENT = "dept-rescue-rangers"
DESK_JOB_PREFIXES = ("rr-repair-desk-", "rr-check-", "rr-wake-")
DESK_REASON = "operator rescue desk"
SHARED_FILES = ("AGENTS.md", "TOOLS.md", "USER.md")
HEAD_FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "HEARTBEAT.md",
              "SOUL.md", "IDENTITY.md")
ADD_GUARD = set(KEPT_THREE) | {CEO_ID, DESK_AGENT}  # never registered by the converter
FORBIDDEN = ADD_GUARD | {GENERAL_ID}                 # never retired (7D.2 allow-list)
CC_MARKER = "DEPARTMENT_HEAD_FALLBACK"
P = "core-convert:"
BUILDING = ("building", "running", "in_progress")


class Box:
    def __init__(self, root):
        self.root = Path(root)
        self.config = self.root / "openclaw.json"
        self.agents = self.root / "agents"
        self.state = self.root / "workspace" / ".workforce-build-state.json"
        self.receipt = self.root / "workspace" / ".core-company-convert.receipt.json"

    def cfg(self):
        return _json(self.config)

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


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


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


def _desk_job(name):
    return str(name).startswith(DESK_JOB_PREFIXES)


def _config_write(box, mutate):
    def run():
        cfg = box.cfg()
        if mutate(cfg) is False:
            return False
        _write_json(box.config, cfg)
        return True

    if workforce_state is not None and hasattr(workforce_state, "lock"):
        with workforce_state.lock(box.config):
            return run()
    return run()


def _state_update(box, mutate):
    if workforce_state is not None:
        workforce_state.update(str(box.state), mutate)
        return
    state = box.st()
    mutate(state)
    _write_json(box.state, state)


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


def departments_root(box, state):
    cands = []
    company_root = state.get("companyRoot")
    if isinstance(company_root, str) and company_root:
        cands.append(Path(company_root) / "departments")
    slug = state.get("companySlug") or state.get("clientSlug") or ""
    for base in (Path.home() / "Downloads" / "openclaw-master-files" / "zero-human-company",
                 Path("/data/openclaw-master-files/zero-human-company"),
                 box.root / "workspace" / "zero-human-company"):
        if isinstance(slug, str) and slug and (base / slug / "departments").is_dir():
            cands.append(base / slug / "departments")
    cands.append(box.root / "workspace" / "departments")
    cands.append(box.root / "departments")
    for cand in cands:
        if cand.is_dir():
            return cand
    return cands[0] if cands else box.root / "departments"


def head_folder(depts_root, dept_id):
    folder = Path(depts_root) / dept_id
    if folder.is_dir():
        return folder
    if dept_id == "general":
        legacy = Path(depts_root) / "operations-delivery" / "general-task"
        if legacy.is_dir():
            return legacy
    return None


# ─── verdict and memory hashes ─────────────────────────────────────────────
def verdict(state):
    verification = state.get("completionVerification")
    verification = verification if isinstance(verification, dict) else {}
    return {
        "status": str(state.get("status") or ""),
        "verdict": str(verification.get("verdict") or ""),
        "finalized": bool(state.get("finalized")),
    }


def memory_hashes(depts_root, agents_dir):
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
def plan_add(box, state):
    """Heads to register: a kept department with a real folder and no entry."""
    cfg = box.cfg()
    rows = plan_roster(state, cfg)
    live_ids = {rid.lower() for rid in _live_ids(cfg)}
    depts_root = departments_root(box, state)
    adds = []
    for head in rows.get("heads", []) + rows.get("custom_heads", []):
        agent_id = str(head.get("id") or "")
        if not agent_id or agent_id.lower() in live_ids or agent_id in ADD_GUARD:
            continue
        folder = head_folder(depts_root, str(head.get("department") or ""))
        if folder is None:
            continue
        adds.append({
            "id": agent_id,
            "name": str(head.get("name") or agent_id),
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


def preconditions(box, state):
    if is_root():
        return "running as root"
    if state.get("interviewComplete") is not True:
        return "interview not complete"
    if str(state.get("status") or "").lower() in BUILDING:
        return "build running"
    depts_root = departments_root(box, state)
    if not Path(depts_root).is_dir():
        return "departments tree missing"
    known = _table().get("departments") or {}
    existing = [Path(depts_root) / d for d in known if (Path(depts_root) / d).is_dir()]
    if known and not any(_is_container(p) for p in existing):
        return "tree not in ten-department layout"
    return None


def head_entry(row):
    return {
        "name": row["name"],
        "workspace": row["workspace"],
        "agentDir": row["agentDir"],
        "subagents": {"allowAgents": ["*"]},
    }


def _ensure_ceo(cfg):
    """Item 9's CEO extension, on ROOT ``tools`` only (WS1-b).

    ``sessions`` and ``agentToAgent`` are ROOT ``tools`` keys: the per-agent
    ``tools`` schema is additionalProperties:false and rejects them
    (CHANGELOG v16.1.3: writing them per-agent skips the reload and takes the
    cron engine down). An existing ``agentToAgent`` is never touched — a
    client's own value stands. A missing one is written in the shape every
    installed write-site emits: ``{enabled: true, allow: ["*"]}``
    (``build-workforce.py``, ``apply-fleet-standards.sh``,
    ``apply-routing-fix.sh``; the live box reads back the same two keys).
    """
    entry = _entry(cfg, CEO_ID)
    if not isinstance(entry, dict):
        return False
    tools = cfg.get("tools") if isinstance(cfg.get("tools"), dict) else None
    if tools is None:
        tools = cfg["tools"] = {}
    sessions = tools.get("sessions") if isinstance(tools.get("sessions"), dict) else None
    if sessions is None:
        sessions = tools["sessions"] = {}
    sessions.setdefault("visibility", "all")
    tools.setdefault("agentToAgent", {"enabled": True, "allow": ["*"]})
    subagents = entry.get("subagents")
    if not isinstance(subagents, dict) or "allowAgents" not in subagents:
        entry["subagents"] = {"allowAgents": ["*"]}
    return True


# ─── proofs ────────────────────────────────────────────────────────────────
def _run(args, timeout=120):
    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)
    return proc.returncode, (proc.stdout or b"").decode(errors="replace") \
        + (proc.stderr or b"").decode(errors="replace")


def _openclaw():
    return shutil.which("openclaw")


def _validate():
    exe = _openclaw()
    if not exe:
        return True, "skipped (openclaw not installed)"
    code, out = _run([exe, "config", "validate"])
    return code == 0, (out or "config validate")[-300:]


def _proof_heads(box, state):
    """Every head is on the roster with its folder and byte-identical copies."""
    cfg = box.cfg()
    rows = plan_roster(state, cfg)
    heads = rows.get("heads", []) + rows.get("custom_heads", [])
    if not heads:
        return False, "no heads planned (roster empty)"
    canonical = box.agents / CEO_ID
    depts_root = departments_root(box, state)
    for head in heads:
        agent_id = str(head.get("id") or "")
        if head_folder(depts_root, str(head.get("department") or "")) is None                 and not isinstance(_entry(cfg, agent_id), dict):
            continue  # no folder and no entry: nothing to convert, nothing to prove
        entry = _entry(cfg, agent_id)
        if not isinstance(entry, dict):
            return False, "head missing on roster: %s" % agent_id
        workspace = Path(str(entry.get("workspace") or ""))
        agent_dir = Path(str(entry.get("agentDir") or box.agents / agent_id))
        if not workspace.is_dir() or not agent_dir.is_dir():
            return False, "head folder missing: %s" % agent_id
        for name in SHARED_FILES:
            mine = agent_dir / name
            if not mine.is_file() or not mine.read_bytes():
                return False, "shared copy missing for %s: %s" % (agent_id, name)
            theirs = canonical / name
            if theirs.is_file() and theirs.read_bytes() != mine.read_bytes():
                return False, "shared copy differs from the CEO's: %s/%s" % (agent_id, name)
    return True, "heads complete"


def _proof_gateway_health(box, state):
    exe = _openclaw()
    if not exe:
        return False, "openclaw-unavailable"
    code, out = _run([exe, "gateway", "call", "health"])
    return code == 0, (out or "gateway health")[-300:]


def _proof_cc_marker(box, state):
    marker = CC_MARKER
    cands = []
    for key in ("commandCenterRoot", "commandCenterPath"):
        value = state.get(key)
        if isinstance(value, str) and value:
            cands.append(Path(value))
    cands += [Path("/data/projects/command-center"),
              Path.home() / "projects" / "command-center",
              box.root.parent / "projects" / "command-center"]
    for cand in cands:
        source = Path(cand) / "src" / "lib" / "routing" / "executor-runtime.ts"
        try:
            if marker in source.read_text(encoding="utf-8", errors="replace"):
                return True, "command center marker present at %s" % cand
        except OSError:
            continue
    return False, "command center lacks CORE-01 marker %s" % marker


def _proof_agents_delete(box, state):
    exe = _openclaw()
    if not exe:
        return False, "unsupported: openclaw-unavailable"
    code, out = _run([exe, "gateway", "call", "agents.delete", "--params",
                      json.dumps({"id": "__core_convert_probe__", "deleteFiles": False})])
    low = (out or "").lower()
    if any(word in low for word in ("unrecognized", "unknown method", "not found: method",
                                    "unsupported", "no such method")):
        return False, "unsupported: %s" % out[-200:]
    return True, "agents.delete answered (%d)" % code


def _proof_no_active_session(box, state):
    exe = _openclaw()
    if not exe:
        return False, "openclaw-unavailable"
    code, out = _run([exe, "sessions", "list", "--json"])
    if code != 0:
        return False, "sessions-unreadable"
    try:
        rows = json.loads(out)
    except ValueError:
        return False, "sessions-unreadable"
    rows = rows if isinstance(rows, list) else rows.get("sessions") or []
    if rows:
        return False, "active sessions: %d" % len(rows)
    return True, "no active sessions"


def retire_proofs(box, state):
    proofs = {
        "heads-complete": _proof_heads(box, state),
        "gateway-health": _proof_gateway_health(box, state),
        "command-center-marker": _proof_cc_marker(box, state),
        "agents-delete": _proof_agents_delete(box, state),
        "no-active-session": _proof_no_active_session(box, state),
        "config-validate": _validate(),
    }
    return proofs


def gateway_delete(agent_id):
    exe = _openclaw()
    if not exe:
        return False, "openclaw-unavailable"
    code, out = _run([exe, "gateway", "call", "agents.delete", "--params",
                      json.dumps({"id": agent_id, "deleteFiles": False})])
    return code == 0, (out or "agents.delete")[-300:]


# ─── modes ─────────────────────────────────────────────────────────────────
def flush_receipt(box, receipt):
    _write_json(box.receipt, receipt)


def do_check(box, as_json=False):
    state = box.st()
    adds, info = plan_add(box, state)
    allow, _kept = _retire_candidates(box, state)
    result = {"mode": "check", "changes": 0, "would_add": [a["id"] for a in adds],
              "would_retire": allow, "marker": state.get(MARKER_KEY)}
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("%s checked -- would add %d head(s), allow-list %d, marker=%s"
              % (P, len(adds), len(allow), state.get(MARKER_KEY) or "none"))
        for row in adds:
            print("  add    %-30s %s" % (row["id"], row["name"]))
        for agent_id in allow:
            print("  retire %s" % agent_id)
    return 0


def _shared_template(box):
    """An existing agent folder's AGENTS/TOOLS/USER, the byte source for copies."""
    candidates = [box.agents / CEO_ID] + sorted(box.agents.glob("*"))
    for child in candidates:
        if child.is_dir() and all((child / name).is_file() for name in SHARED_FILES):
            return child
    return None


def _ensure_head_folder(box, row, shared_src):
    agent_dir = Path(row["agentDir"])
    agent_dir.mkdir(parents=True, exist_ok=True)
    if shared_src is None:
        return
    for name in SHARED_FILES:
        mine = agent_dir / name
        if not mine.exists():
            mine.write_bytes((shared_src / name).read_bytes())


def _head_own_files(box, row):
    """CORE-05's writer, only when it exists. Never overwrites anything."""
    if agent_files is None or not hasattr(agent_files, "write_head_files"):
        return []
    try:
        written = agent_files.write_head_files(
            agent_dir=Path(row["agentDir"]), name=row["name"],
            department=row["id"][5:] if row["id"].startswith("dept-") else row["id"])
    except Exception:  # noqa: BLE001
        return []
    return [str(p) for p in written or []]


def do_add(box):
    state = box.st()
    refusal = preconditions(box, state)
    if refusal:
        print("%s refused: %s" % (P, refusal))
        return 0
    adds, info = plan_add(box, state)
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
    pending = [row for row in adds if row["id"] not in recorded_ids]
    if receipt.get("added"):
        flush_receipt(box, receipt)
    if not pending and state.get(MARKER_KEY) == MARKER:
        print("%s already" % P)
        return 0
    before_verdict = verdict(state)
    depts_root = Path(info["depts_root"])
    mem_before = memory_hashes(depts_root, box.agents)
    config_sha = _sha(box.config) if box.config.is_file() else ""
    before_copy = box.receipt.with_suffix(".config.before.json")
    if box.config.is_file():
        before_copy.write_bytes(box.config.read_bytes())
    receipt.update({
        "version": 1, "phase": "add", "completed": False,
        "verdict_before": before_verdict,
        "memory_hashes_before": mem_before,
        "config_sha256_before": config_sha,
        "added": receipt.get("added") or [],
    })
    flush_receipt(box, receipt)
    added_ids = {r.get("id") for r in receipt["added"]}
    created_files = receipt.get("files") or []
    shared_src = _shared_template(box)
    for row in (adds if pending else []):
        _ensure_head_folder(box, row, shared_src)
        if row["id"] in added_ids:
            continue  # a killed run left it registered; resume past it
        created_files += _head_own_files(box, row)
        entry = head_entry(row)
        _config_write(box, lambda cfg, row=row, entry=entry: _put_entry(cfg, row["id"], entry))
        receipt["added"].append({"id": row["id"], "entry": entry})
        receipt["files"] = created_files
        flush_receipt(box, receipt)
    recorded = {r.get("id") for r in receipt["added"]}
    final_cfg = box.cfg()
    for row in adds:
        if row["id"] not in recorded and isinstance(_entry(final_cfg, row["id"]), dict):
            receipt["added"].append({"id": row["id"], "entry": _entry(final_cfg, row["id"])})
    _config_write(box, _ensure_ceo)
    _state_update(box, lambda st: st.update({MARKER_KEY: MARKER, PHASE_KEY: "added"}))
    mem_after = memory_hashes(depts_root, box.agents)
    ok_validate, detail = _validate()
    ok_verdict = verdict(box.st()) == before_verdict
    ok_memory = all(mem_after.get(key) == value for key, value in mem_before.items())
    receipt["memory_hashes_after"] = mem_after
    receipt["proofs"] = {"verdict": ok_verdict, "memory": ok_memory, "validate": detail}
    if not (ok_validate and ok_verdict and ok_memory):
        _restore_config(box, receipt)
        if not before_copy.is_file():
            print("%s warn: no config copy before add" % P)
        _state_update(box, lambda st: (st.pop(MARKER_KEY, None), st.pop(PHASE_KEY, None)))
        receipt["completed"] = False
        receipt["refused"] = detail if not ok_validate else (
            "completion verdict changed" if not ok_verdict else "memory hash changed")
        flush_receipt(box, receipt)
        print("%s refused: %s" % (P, receipt["refused"]))
        return 0
    receipt["completed"] = True
    receipt["finished_phase"] = "add"
    flush_receipt(box, receipt)
    print("%s added %d head(s)" % (P, len(receipt["added"])))
    return 0


def _restore_config(box, receipt):
    """Put the exact pre-add config bytes back; never delete a file."""
    sha = receipt.get("config_sha256_before") or ""
    backup = box.receipt.with_suffix(".config.before.json")
    if backup.is_file() and (not sha or _sha(backup) == sha):
        Path(box.config).write_bytes(backup.read_bytes())
        return

    def strip(cfg):
        for row in receipt.get("added") or []:
            _del_entry(cfg, str(row.get("id") or ""))
        return True

    _config_write(box, strip)


# ─── the planner: CORE-04 when present, the same rules inline when not ─────
GROUPS = HERE.parent / "department-groups.json"
SHIPPED_LISTS = ("specialties", "industry", "library_only", "compatibility")
BUILD_WRITTEN = frozenset({"workspace", "agentDir", "name", "subagents", "memory",
                           "companyId", "company_id", "skills"})
CLIENT_KEYS = ("model", "heartbeat", "identity", "tools", "skills", "prompt")


def _table():
    try:
        data = json.loads(GROUPS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"departments": {}, "aliases": {}}
    return data if isinstance(data, dict) else {"departments": {}, "aliases": {}}


def _names(state):
    company = state.get("company") if isinstance(state.get("company"), dict) else {}
    names = company.get("agentNames")
    if not isinstance(names, dict):
        names = state.get("agentNames")
    return names if isinstance(names, dict) else {}


def _removed(state):
    out = set()
    for key in ("removedDepartments", "declinedDepartments"):
        for item in state.get(key) or ():
            out.add(str(item).strip())
    recon = state.get("canonicalReconciliation")
    for dept_id, verdict in ((recon or {}).get("decisions") or {}).items():
        if str(verdict).lower() in ("no", "removed", "declined"):
            out.add(str(dept_id).strip())
    for row in state.get("departments") or ():
        if isinstance(row, dict) and str(row.get("status", "")).lower() == "removed":
            out.add(str(row.get("slug") or row.get("id") or "").strip())
    out.discard("")
    return out


def _custom(state, table):
    known = set((table.get("departments") or {}))
    out = {}
    for key in ("customDepartments", "customKeeps"):
        for item in state.get(key) or ():
            if isinstance(item, dict):
                slug = item.get("slug") or item.get("id")
                label = item.get("name") or item.get("label")
            else:
                slug, label = item, None
            slug = str(slug or "").strip()
            if slug and slug not in known:
                out[slug] = str(label).strip() if label else slug.replace("-", " ").title()
    for row in state.get("departments") or ():
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or row.get("id") or "").strip()
        if slug and slug not in known:
            out.setdefault(slug, str(row.get("name") or slug.replace("-", " ").title()))
    return out


def _display(label, given):
    label = str(label or "").strip()
    clean = "".join(ch for ch in str(given or "") if ch.isalnum() or ch in " '-").strip()[:24].strip()
    return "Head Of %s - %s" % (label, clean) if clean else "Head Of %s" % label


def builtin_plan(state, cfg):
    """7D.2's roster from the department table, when CORE-04 is not installed."""
    table = _table()
    names, removed, custom = _names(state), _removed(state), _custom(state, table)
    live = [(str(rid), row) for rid, row in _entries(cfg).items()] if _entries(cfg) else []
    live += [(str(row.get("id")), row) for row in (cfg.get("agents", {}).get("list") or [])
             if isinstance(row, dict) and row.get("id")]
    live_ids = {rid.lower() for rid, _row in live}
    heads, custom_heads = [], []
    for dept_id, dept in sorted((table.get("departments") or {}).items()):
        agent_id = str(dept.get("agent") or "dept-%s" % dept_id)
        if dept_id in removed or agent_id in removed:
            continue
        label = str(dept.get("label") or dept_id)
        heads.append({"id": agent_id, "department": dept_id, "label": label,
                      "name": _display(label, names.get(dept_id)), "origin": "standard"})
    for slug, label in sorted(custom.items()):
        if slug in removed:
            continue
        custom_heads.append({"id": "dept-%s" % slug, "department": slug, "label": label,
                             "name": _display(label, names.get("custom:%s" % slug) or names.get(slug)),
                             "origin": "client"})
    head_ids = {h["id"] for h in heads} | {h["id"] for h in custom_heads}
    shipped = {str(dept.get("agent") or "dept-%s" % dept_id)
               for dept_id, dept in (table.get("departments") or {}).items()}
    for dept in (table.get("departments") or {}).values():
        for key in SHIPPED_LISTS:
            for name in dept.get(key) or ():
                shipped.add("dept-%s" % name)
    for alias in (table.get("aliases") or {}):
        shipped.add("dept-%s" % alias)
    shipped.add(GENERAL_ID)
    allow, kept = [], []
    for rid, entry in live:
        if rid in FORBIDDEN or rid in head_ids:
            continue
        if rid not in shipped:
            kept.append({"id": rid, "reason": "not shipped by the repository"})
            continue
        reason = next((("client-chosen %s" % key) for key in CLIENT_KEYS if key in entry), None)
        extra = sorted(set(entry) - BUILD_WRITTEN - set(CLIENT_KEYS) - {"id"})
        reason = reason or ("client-customized (%s)" % ", ".join(extra) if extra else None)
        if reason:
            kept.append({"id": rid, "reason": reason})
        else:
            allow.append(rid)
    return {"heads": heads, "custom_heads": custom_heads, "retire_allow_list": sorted(allow),
            "kept": kept, "live_ids": live_ids}


def plan_roster(state, cfg):
    if roster is not None and hasattr(roster, "roster"):
        rows = roster.roster(state, roster.read_live_roster(cfg), cfg)
        return {"heads": rows.get("heads", []), "custom_heads": rows.get("custom_heads", []),
                "retire_allow_list": rows.get("retire_allow_list", []),
                "kept": rows.get("kept", [])}
    return builtin_plan(state, cfg)


def planner_name():
    return "core_roster" if roster is not None and hasattr(roster, "roster") else "builtin"


def _retire_candidates(box, state):
    """(allow, kept) -- 7D.2's retire allow-list, every line enforced here.

    CORE-04 supplies shipped ids and client-customized detection; job and desk
    ownership are enforced in this file so the conversion never depends on a
    reader that might change.
    """
    cfg = box.cfg()
    rows = plan_roster(state, cfg)
    job_owners = {_job_agent(job) for job in _jobs(cfg) if _job_agent(job)}
    job_names = [str(job.get("name") or job.get("id") or "") for job in _jobs(cfg)]
    allow, kept = [], []
    for agent_id in rows.get("retire_allow_list", []):
        if agent_id in FORBIDDEN:
            kept.append({"id": agent_id, "reason": DESK_REASON
                         if agent_id == DESK_AGENT else "protected id"})
            continue
        if agent_id in job_owners:
            kept.append({"id": agent_id, "reason": "scheduled job belongs to it"})
            continue
        if any(_desk_job(name) and _job_agent(job) == agent_id
               for job, name in zip(_jobs(cfg), job_names)):
            kept.append({"id": agent_id, "reason": DESK_REASON})
            continue
        allow.append(agent_id)
    return allow, kept


def do_retire(box):
    state = box.st()
    if state.get(MARKER_KEY) != MARKER:
        print("%s retire-pending: add phase has not run (%s != %s)"
              % (P, MARKER_KEY, MARKER))
        return 0
    proofs = retire_proofs(box, state)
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
        print("%s retire-pending: %s" % (P, "unsupported" if unsupported
                                         else ", ".join(sorted(failed))))
        for key in sorted(failed):
            print("  proof %-24s %s" % (key, failed[key]))
        return 0
    cfg = box.cfg()
    depts_root = departments_root(box, state)
    mem_before = memory_hashes(depts_root, box.agents)
    receipt.update({"phase": "retire", "completed": False,
                    "memory_hashes_before_retire": mem_before,
                    "pending": {}})
    flush_receipt(box, receipt)
    allow, kept = _retire_candidates(box, state)
    receipt["kept"] = kept
    flush_receipt(box, receipt)
    done = {row.get("id") for row in receipt["retired"] if row.get("done")}
    retired = 0
    for agent_id in allow:
        if agent_id in done:
            continue
        fresh = box.cfg()
        entry = _entry(fresh, agent_id)
        if not isinstance(entry, dict):
            continue
        jobs = [job for job in _jobs(fresh) if _job_agent(job) == agent_id]
        if not any(row.get("id") == agent_id for row in receipt["retired"]):
            receipt["retired"].append({"id": agent_id, "entry": entry, "jobs": jobs,
                                       "done": False})
        else:
            for row in receipt["retired"]:
                if row.get("id") == agent_id:
                    row["entry"], row["jobs"], row["done"] = entry, jobs, False
        flush_receipt(box, receipt)  # receipt on disk BEFORE anything is removed
        ok, detail = gateway_delete(agent_id)
        if not ok:
            receipt["retirePartial"] = "%s: %s" % (agent_id, detail)
            flush_receipt(box, receipt)
            print("%s retire-partial: %s %s" % (P, agent_id, detail))
            return 0
        if isinstance(_entry(box.cfg(), agent_id), dict):
            receipt["retirePartial"] = "%s: still on the roster" % agent_id
            flush_receipt(box, receipt)
            print("%s retire-partial: %s still on the roster" % (P, agent_id))
            return 0
        for row in receipt["retired"]:
            if row.get("id") == agent_id:
                row["done"] = True
        flush_receipt(box, receipt)
        retired += 1
    _state_update(box, lambda st: st.update({PHASE_KEY: "retired"}))
    receipt["completed"] = True
    receipt["finished_phase"] = "retire"
    receipt["memory_hashes_after_retire"] = memory_hashes(depts_root, box.agents)
    if receipt["memory_hashes_after_retire"] != mem_before:
        receipt["completed"] = False
        receipt["refused"] = "memory hash changed during retire"
        flush_receipt(box, receipt)
        print("%s refused: memory hash changed during retire" % P)
        return 0
    flush_receipt(box, receipt)
    print("%s retired %d agent(s)" % (P, retired))
    return 0


def do_rollback(box, remove_heads=False):
    receipt = box.rc()
    restored = removed = 0
    for row in reversed(receipt.get("retired") or []):
        if not row.get("done"):
            continue
        agent_id = row.get("id")
        entry = row.get("entry") or {}

        def put(cfg, agent_id=agent_id, entry=entry, jobs=row.get("jobs") or []):
            _put_entry(cfg, agent_id, entry)
            known = {str(job.get("name") or job.get("id") or "") for job in _jobs(cfg)}
            for job in jobs:
                name = str(job.get("name") or job.get("id") or "")
                if name and name not in known and not _desk_job(name):
                    cfg.setdefault("cron", {}).setdefault("jobs", []).append(job)
            return True

        _config_write(box, put)
        restored += 1
    if remove_heads:
        for row in receipt.get("added") or []:
            agent_id = row.get("id")
            if not agent_id:
                continue
            _config_write(box, lambda cfg, agent_id=agent_id: _del_entry(cfg, agent_id))
            removed += 1

        def clear(st):
            st.pop(MARKER_KEY, None)
            st.pop(PHASE_KEY, None)

        _state_update(box, clear)
    receipt["rolledBackAt"] = True
    flush_receipt(box, receipt)
    print("%s rolled-back restored=%d removed=%d" % (P, restored, removed))
    return 0


def do_status(box, as_json=False):
    state = box.st()
    receipt = box.rc()
    adds, _info = plan_add(box, state)
    live = _live_ids(box.cfg())
    result = {
        "root": str(box.root),
        "marker": state.get(MARKER_KEY),
        "phase": state.get(PHASE_KEY),
        "live_agents": len(live),
        "planner": planner_name(),
        "would_add": [row["id"] for row in (adds or [])],
        "receipt_phase": receipt.get("phase"),
        "receipt_completed": receipt.get("completed"),
        "added": [row.get("id") for row in receipt.get("added") or []],
        "retired": [row.get("id") for row in receipt.get("retired") or [] if row.get("done")],
        "retire_partial": receipt.get("retirePartial"),
        "pending": receipt.get("pending") or {},
    }
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("%s status marker=%s phase=%s live=%d"
              % (P, result["marker"] or "none", result["phase"] or "none", result["live_agents"]))
        for key in ("added", "retired"):
            if result[key]:
                print("  %s: %s" % (key, ", ".join(result[key])))
        if result["pending"]:
            print("  pending: %s" % ", ".join(sorted(result["pending"])))
        if result["retire_partial"]:
            print("  retire-partial: %s" % result["retire_partial"])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="CORE-09 core company converter")
    parser.add_argument("--root", help="OpenClaw root (default: /data/.openclaw or ~/.openclaw)")
    parser.add_argument("--apply", action="store_true", help="write; without it, check only")
    parser.add_argument("--phase", choices=("add", "retire"), default="add")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--remove-heads", action="store_true",
                        help="with --rollback: also take the added heads off (their files stay)")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    box = Box(resolve_root(args.root))
    if not box.config.is_file() and not args.status:
        print("%s refused: no openclaw.json at %s" % (P, box.config))
        return 0
    if (args.apply or args.rollback) and is_root():
        print("%s refused: running as root" % P)
        return 0
    if args.rollback:
        return do_rollback(box, args.remove_heads)
    if args.status:
        return do_status(box, args.json)
    if not args.apply:
        return do_check(box, args.json)
    if args.phase == "add":
        return do_add(box)
    return do_retire(box)


if __name__ == "__main__":
    raise SystemExit(main())
