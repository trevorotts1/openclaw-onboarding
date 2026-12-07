#!/usr/bin/env python3
"""CORE-04: the one place that works out a box's roster and its names.

Reads the department table (``department-groups.json``), the build state
(kept departments, removed departments, custom departments, ``company.agentNames``)
and the live roster (``openclaw.json`` ``agents.entries`` / ``agents.list``)
and prints:

  * the CEO,
  * one head per kept department,
  * the three kept agents (presentations, podcast, the CEO's routing office),
  * custom heads with ``origin: client``,
  * the retire allow-list (section 13.4) — shipped ids only,
  * every kept agent with the reason it is kept.

The name rule (plan section 4.3), one function::

    head_display_name("Marketing & Growth", None)  -> "Head Of Marketing & Growth"
    head_display_name("Marketing & Growth", "Tom") -> "Head Of Marketing & Growth - Tom"

Operator rescue desk (D15): the agent ``dept-rescue-rangers`` and the jobs
``rr-repair-desk-*``, ``rr-check-*``, ``rr-wake-*`` are kept with the reason
"operator rescue desk" and are never renamed, moved, rebound or retired.

CLI::

    core_roster.py --json [--state PATH] [--config PATH]
    core_roster.py --name-set <department> <name> [--state PATH]
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
GROUPS_JSON = SKILL / "department-groups.json"

STATE_CANDIDATES = (
    "/data/.openclaw/workspace/.workforce-build-state.json",
    "~/.openclaw/workspace/.workforce-build-state.json",
)
CONFIG_CANDIDATES = ("/data/.openclaw/openclaw.json", "~/.openclaw/openclaw.json")

# The three agents kept for one release: code in both repositories calls them
# by name (plan section 4.1, row 13). They are never retired and never renamed.
KEPT_THREE = ("dept-presentations", "dept-podcast", "dept-master-orchestrator")
CEO_ID = "main"
GENERAL_ID = "dept-general-task"

# D15, operator rescue desk.
DESK_AGENT = "dept-rescue-rangers"
DESK_JOB_PREFIXES = ("rr-repair-desk-", "rr-check-", "rr-wake-")
DESK_REASON = "operator rescue desk"

# Roster rows the build itself writes; anything else on an entry is the client's
# (plan 13.4 line 5). A shipped agent carrying any of these is kept.
BUILD_WRITTEN_KEYS = frozenset({
    "workspace", "agentDir", "name", "subagents", "memory", "companyId",
    "company_id", "skills",
})
CLIENT_KEYS = ("model", "heartbeat", "identity", "tools", "skills", "prompt")

_NAME_CLEAN = re.compile(r"[^A-Za-z0-9 '\-]")
SHIPPED_LISTS = ("specialties", "industry", "library_only", "compatibility")


def department_table():
    """The committed department table: id -> fragment (label, agent, specialties)."""
    return json.loads(GROUPS_JSON.read_text(encoding="utf-8"))


def _normalise_given_name(given_name):
    if not given_name:
        return ""
    return _NAME_CLEAN.sub("", str(given_name)).strip()[:24].strip()


def head_display_name(label, given_name=None):
    """ "Head Of <label>" or "Head Of <label> - <given name>" (plan 4.3)."""
    label = str(label or "").strip()
    given = _normalise_given_name(given_name)
    return "Head Of %s - %s" % (label, given) if given else "Head Of %s" % label


def ceo_display_name(given_name=None):
    given = _normalise_given_name(given_name)
    return "CEO - %s" % given if given else "CEO"


def shipped_agent_ids(table=None):
    """Every agent id the repository itself ships (plan 13.4 line 1).

    ``dept-`` plus a name in any department's specialty/industry/library-only/
    compatibility list, plus every department's own head and the two aliases.
    An id outside this set is a client's and can never be retired.
    """
    table = table if table is not None else department_table()
    ids = set()
    for dept_id, dept in table.get("departments", {}).items():
        ids.add(str(dept.get("agent") or "dept-%s" % dept_id))
        for key in SHIPPED_LISTS:
            for name in dept.get(key) or ():
                ids.add("dept-%s" % name)
    for alias in (table.get("aliases") or {}):
        ids.add("dept-%s" % alias)
    ids.add(GENERAL_ID)
    return ids


def is_operator_desk(agent_id, job_name=None):
    """D15: the rescue desk agent and its jobs are the operator's, always kept."""
    if job_name is not None:
        return str(job_name).startswith(DESK_JOB_PREFIXES)
    return str(agent_id) == DESK_AGENT


def read_live_roster(config):
    """(id, entry) for every registered agent, both roster shapes.

    ``agents.entries`` (OpenClaw 2026.9.x, keyed by id) and legacy
    ``agents.list[]``; same union every other reader in this repo uses.
    """
    agents = config.get("agents") if isinstance(config, dict) else None
    if not isinstance(agents, dict):
        return []
    out, seen = [], set()
    entries = agents.get("entries")
    for key, row in (entries.items() if isinstance(entries, dict) else ()):
        if isinstance(row, dict) and str(key).lower() not in seen:
            out.append((str(key), row))
            seen.add(str(key).lower())
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id") and str(row["id"]).lower() not in seen:
            out.append((str(row["id"]), row))
            seen.add(str(row["id"]).lower())
    return out


def read_jobs(config):
    """The gateway's scheduled jobs from either config shape."""
    if not isinstance(config, dict):
        return []
    raw = config.get("cron")
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw
    if not isinstance(jobs, list):
        jobs = config.get("jobs") if isinstance(config.get("jobs"), list) else []
    return [j for j in jobs if isinstance(j, dict)]


def _agent_names(state):
    names = state.get("company", {}).get("agentNames") if isinstance(state.get("company"), dict) else None
    if not isinstance(names, dict):
        names = state.get("agentNames")
    return names if isinstance(names, dict) else {}


def _removed_departments(state):
    """Departments the owner removed: no head is printed for any of them."""
    removed = set()
    recon = state.get("canonicalReconciliation") if isinstance(state.get("canonicalReconciliation"), dict) else {}
    for key in ("removedDepartments", "declinedDepartments"):
        for item in state.get(key) or ():
            removed.add(str(item).strip())
    for dept_id, verdict in (recon.get("decisions") or {}).items():
        if str(verdict).lower() in ("no", "removed", "declined"):
            removed.add(str(dept_id).strip())
    for row in state.get("departments") or ():
        if isinstance(row, dict) and str(row.get("status", "")).lower() == "removed":
            removed.add(str(row.get("slug") or row.get("id") or "").strip())
    removed.discard("")
    return removed


def _custom_departments(state, table):
    """Client departments: recorded ones plus any state department outside the table."""
    known = set(table.get("departments", {}))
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


def _entry_reason(entry):
    """Why a live shipped entry is kept rather than retired (13.4 line 5)."""
    for key in CLIENT_KEYS:
        if key in entry:
            return "client-chosen %s" % key
    extra = sorted(set(entry) - BUILD_WRITTEN_KEYS - set(CLIENT_KEYS))
    if extra:
        return "client-customized (%s)" % ", ".join(extra)
    return None


def roster(state, live=None, config=None, table=None):
    """The box's roster: CEO, heads, kept three, custom heads, retire list, kept.

    ``live`` is ``read_live_roster``'s output; ``config`` is the parsed
    ``openclaw.json`` (used for jobs when ``live`` is not given).
    """
    table = table if table is not None else department_table()
    if live is None:
        live = read_live_roster(config or {})
    jobs = read_jobs(config or {})
    names = _agent_names(state)
    removed = _removed_departments(state)
    custom = _custom_departments(state, table)
    shipped = shipped_agent_ids(table)
    live_ids = {rid.lower() for rid, _ in live}
    live_by_id = {rid.lower(): (rid, entry) for rid, entry in live}

    heads, custom_heads = [], []
    for dept_id, dept in sorted(table.get("departments", {}).items()):
        if dept_id in removed or dept.get("agent", "dept-%s" % dept_id) in removed:
            continue
        agent_id = str(dept.get("agent") or "dept-%s" % dept_id)
        label = str(dept.get("label") or dept_id)
        heads.append({
            "id": agent_id,
            "department": dept_id,
            "label": label,
            "name": head_display_name(label, names.get(dept_id)),
            "origin": "standard",
        })
    for slug, label in sorted(custom.items()):
        if slug in removed:
            continue
        custom_heads.append({
            "id": "dept-%s" % slug,
            "department": slug,
            "label": label,
            "name": head_display_name(label, names.get("custom:%s" % slug) or names.get(slug)),
            "origin": "client",
        })

    head_ids = {h["id"] for h in heads} | {h["id"] for h in custom_heads}
    kept, kept_ids = [], set()
    for agent_id in KEPT_THREE:
        kept.append({"id": agent_id, "kind": "agent",
                     "reason": "kept for one release: code calls it by name"})
        kept_ids.add(agent_id)
    if DESK_AGENT in live_ids and is_operator_desk(DESK_AGENT):
        kept.append({"id": DESK_AGENT, "kind": "agent", "reason": DESK_REASON})
        kept_ids.add(DESK_AGENT)
    for job in jobs:
        name = job.get("name") or job.get("id") or ""
        if is_operator_desk(None, name):
            kept.append({"id": name, "kind": "job", "reason": DESK_REASON})

    retire, blocked = [], []
    for agent_id in sorted(live_ids):
        real_id, entry = live_by_id[agent_id]
        if real_id in (CEO_ID, GENERAL_ID) or real_id in head_ids or real_id in kept_ids:
            continue
        if is_operator_desk(real_id):
            continue
        if real_id not in shipped:
            blocked.append({"id": real_id, "reason": "not shipped by the repository"})
            continue
        reason = _entry_reason(entry)
        if reason:
            blocked.append({"id": real_id, "reason": reason})
            continue
        retire.append(real_id)
    # A shipped id that is not live is not retired either; the allow-list is
    # what MAY be retired, so only live shipped entries appear above.
    for row in blocked:
        kept.append(dict(row, kind="agent"))

    return {
        "ceo": {"id": CEO_ID, "name": ceo_display_name(names.get("ceo"))},
        "heads": heads,
        "kept": kept,
        "custom_heads": custom_heads,
        "retire_allow_list": sorted(retire),
        "kept_agents": kept,
        "removed_departments": sorted(removed),
    }


def _state_path(explicit):
    if explicit:
        return Path(explicit)
    for candidate in STATE_CANDIDATES:
        path = Path(candidate.replace("~", str(Path.home())))
        if path.is_file():
            return path
    return Path.home() / ".openclaw" / "workspace" / ".workforce-build-state.json"


def _config_path(explicit):
    if explicit:
        return Path(explicit)
    for candidate in CONFIG_CANDIDATES:
        path = Path(candidate.replace("~", str(Path.home())))
        if path.is_file():
            return path
    return Path.home() / ".openclaw" / "openclaw.json"


def name_set(department, given_name, state_path):
    """Record ``company.agentNames[department]`` = name; print the new title."""
    sys.path.insert(0, str(HERE))
    import workforce_state  # noqa: E402  (sibling module, serialized writer)

    def mutate(state):
        company = state.get("company") if isinstance(state.get("company"), dict) else {}
        names = dict(company.get("agentNames") or {})
        names[department] = _normalise_given_name(given_name)
        company["agentNames"] = names
        state["company"] = company

    workforce_state.update(str(state_path), mutate)
    table = department_table()
    dept = table.get("departments", {}).get(department)
    label = dept.get("label") if dept else str(department).replace("-", " ").title()
    return head_display_name(label, given_name)


def main(argv=None):
    parser = argparse.ArgumentParser(description="The one roster and name function (CORE-04).")
    parser.add_argument("--json", action="store_true", help="print the roster as JSON")
    parser.add_argument("--state", help="build-state path")
    parser.add_argument("--config", help="openclaw.json path")
    parser.add_argument("--name-set", nargs=2, metavar=("DEPARTMENT", "NAME"),
                        help="record a given name for one department's head")
    args = parser.parse_args(argv)
    state_path = _state_path(args.state)
    if args.name_set:
        department, given = args.name_set
        print(name_set(department, given, state_path))
        return 0
    state = {}
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
    config = {}
    config_path = _config_path(args.config)
    if config_path.is_file():
        config = json.loads(config_path.read_text(encoding="utf-8"))
    result = roster(state, config=config)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    print(result["ceo"]["name"])
    for head in result["heads"] + result["custom_heads"]:
        print("%-28s %s" % (head["id"], head["name"]))
    for row in result["kept"]:
        print("kept  %-28s %s" % (row["id"], row["reason"]))
    for agent_id in result["retire_allow_list"]:
        print("retire %s" % agent_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
