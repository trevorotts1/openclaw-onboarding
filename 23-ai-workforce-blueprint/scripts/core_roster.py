#!/usr/bin/env python3
"""CORE-04: the one place that works out a box's roster and its names.

Reads the department table (``department-groups.json``), the build state
(kept departments, removed departments, custom departments, ``company.agentNames``),
the live roster (``openclaw.json`` ``agents.entries`` / ``agents.list``), the
gateway's scheduled jobs and the settings file's ``bindings`` and prints:

  * the CEO,
  * one head per kept department,
  * the three kept agents (presentations, podcast, the CEO's routing office),
  * custom heads with ``origin: client``,
  * the fold list: every live shipped specialty agent, whatever its model,
  * ``expected_agents``: the sorted ids the box must end with,
  * ``move_bindings`` / ``move_jobs``: what has to move to a head before a fold,
  * every kept agent with a reason from the fixed list: ``kept by name`` or
    ``operator rescue desk`` (check A3).

Dec 8 2026 orders (SPEC Part 3 WS1): a shipped specialty agent is folded into
its department head REGARDLESS of anything set on its entry — model, thinking
level, tools, skills, heartbeat, identity, prompt, params, description. Only
true custom departments, custom agents and agents whose id does not start
``dept-`` are never touched.

The name rule (plan section 4.3), one function::

    head_display_name("Marketing & Growth", None)  -> "Head Of Marketing & Growth"
    head_display_name("Marketing & Growth", "Tom") -> "Head Of Marketing & Growth - Tom"

A name the client set is never changed.

Operator rescue desk (D15): the agent ``dept-rescue-rangers`` and the jobs
``rr-repair-desk-*``, ``rr-check-*``, ``rr-wake-*`` are kept with the reason
"operator rescue desk" and are never renamed, moved, rebound or retired.

CLI::

    core_roster.py --json [--state PATH] [--config PATH] [--jobs PATH] [--bindings PATH]
    core_roster.py --expected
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
KEPT_BY_NAME = "kept by name"
KEPT_REASONS = (KEPT_BY_NAME, DESK_REASON)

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


def is_shipped_default_name(name, agent_id=""):
    """True when a live name is empty or one the build itself would write.

    A client-set name is anything else, and is never changed (order 12).
    """
    value = str(name or "").strip()
    if not value:
        return True
    if agent_id and value.lower() == str(agent_id).strip().lower():
        return True
    if value.startswith("Head Of "):
        return True
    if value.lower() in ("ceo", "main", "main agent", "general", "general task",
                         "dept-general-task"):
        return True
    return False


def shipped_slugs(table=None):
    """Every shipped specialty name, department id and alias, lower-cased.

    One list, used by the custom rule (item 1) and by ``shipped_agent_ids``.
    """
    table = table if table is not None else department_table()
    out = set()
    for dept_id, dept in (table.get("departments") or {}).items():
        out.add(str(dept_id).strip().lower())
        for key in SHIPPED_LISTS:
            for name in dept.get(key) or ():
                out.add(str(name).strip().lower())
    for key, value in (table.get("aliases") or {}).items():
        out.add(str(key).strip().lower())
        out.add(str(value).strip().lower())
    return out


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


def read_jobs_from_document(value):
    """Jobs from a ``cron list --json`` document (array, or {jobs: [...]}), or None.

    None means "could not be read": the planner then folds nobody (item 6).
    """
    if isinstance(value, list):
        return [j for j in value if isinstance(j, dict)]
    if isinstance(value, dict):
        jobs = value.get("jobs")
        if isinstance(jobs, list):
            return [j for j in jobs if isinstance(j, dict)]
    return None


def job_agent(job):
    """The agent a job runs as, whichever key this build uses."""
    if not isinstance(job, dict):
        return ""
    for key in ("agent", "agentId"):
        if job.get(key):
            return str(job[key])
    payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
    for key in ("agent", "agentId"):
        if payload.get(key):
            return str(payload[key])
    return ""


def job_name(job):
    return str(job.get("name") or job.get("id") or "") if isinstance(job, dict) else ""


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
    """Client departments (item 1): outside every shipped name, id and alias.

    A build-record department is custom ONLY when its slug, lower-cased, is not
    in the eleven department ids, any specialty/industry/library-only/
    compatibility name, or either side of an alias. Explicit
    ``customDepartments`` / ``customKeeps`` entries stay custom unless their
    slug is a shipped name.
    """
    known = shipped_slugs(table)
    out = {}
    for key in ("customDepartments", "customKeeps"):
        for item in state.get(key) or ():
            if isinstance(item, dict):
                slug = item.get("slug") or item.get("id")
                label = item.get("name") or item.get("label")
            else:
                slug, label = item, None
            slug = str(slug or "").strip()
            if slug and slug.lower() not in known:
                out[slug] = str(label).strip() if label else slug.replace("-", " ").title()
    for row in state.get("departments") or ():
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or row.get("id") or "").strip()
        if slug and slug.lower() not in known:
            out.setdefault(slug, str(row.get("name") or slug.replace("-", " ").title()))
    return out


def _live_name(live_by_id, agent_id):
    row = live_by_id.get(str(agent_id).lower())
    if not row:
        return ""
    entry = row[1]
    return str(entry.get("name") or "") if isinstance(entry, dict) else ""


def _effective_name(computed, live_name, agent_id):
    """The client's own name wins; a shipped default is replaced."""
    if is_shipped_default_name(live_name, agent_id):
        return computed
    return live_name


def roster(state, live=None, config=None, table=None, jobs=None, bindings=None):
    """The box's roster, its fold list and the moves that precede every fold.

    ``live`` is ``read_live_roster``'s output; ``config`` is the parsed
    ``openclaw.json`` (used for live, bindings and jobs when not given);
    ``jobs`` is the list from ``openclaw cron list --json`` and ``None`` means
    "could not be read" — then nobody is folded (item 6); ``bindings`` is the
    settings file's ``bindings`` list.
    """
    state = state if isinstance(state, dict) else {}
    table = table if table is not None else department_table()
    config = config if isinstance(config, dict) else {}
    if live is None:
        live = read_live_roster(config)
    if bindings is None:
        bindings = config.get("bindings") if isinstance(config.get("bindings"), list) else []
    bindings = [b for b in (bindings or []) if isinstance(b, dict)]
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
        computed = head_display_name(label, names.get(dept_id))
        heads.append({
            "id": agent_id,
            "department": dept_id,
            "label": label,
            "name": _effective_name(computed, _live_name(live_by_id, agent_id), agent_id),
            "origin": "standard",
        })
    for slug, label in sorted(custom.items()):
        if slug in removed:
            continue
        agent_id = "dept-%s" % slug
        computed = head_display_name(label, names.get("custom:%s" % slug) or names.get(slug))
        custom_heads.append({
            "id": agent_id,
            "department": slug,
            "label": label,
            "name": _effective_name(computed, _live_name(live_by_id, agent_id), agent_id),
            "origin": "client",
        })

    head_ids = {h["id"] for h in heads + custom_heads}
    custom_agent_ids = {h["id"] for h in custom_heads}
    kept, kept_ids = [], set()
    for agent_id in KEPT_THREE:
        kept.append({"id": agent_id, "kind": "agent", "reason": KEPT_BY_NAME})
        kept_ids.add(agent_id)
    # D15 is operator-only: the desk is kept where it lives, never added. The
    # build registers every agent on `kept_agents`, so a desk listed on a client
    # box would create one there (check A2/A3).
    if DESK_AGENT.lower() in live_ids and is_operator_desk(DESK_AGENT):
        kept.append({"id": DESK_AGENT, "kind": "agent", "reason": DESK_REASON})
        kept_ids.add(DESK_AGENT)
    for job in (jobs or []):
        name = job_name(job)
        if name and is_operator_desk(None, name):
            kept.append({"id": name, "kind": "job", "reason": DESK_REASON})

    # The fold list (item 3): every live shipped dept- agent that is not a head,
    # not one of the kept agents and not a client's own; its settings, model and
    # connections are recorded, never a reason to keep it.
    fold_rows, unshipped = [], []
    for agent_id in sorted(live_ids):
        real_id, entry = live_by_id[agent_id]
        if real_id in (CEO_ID, GENERAL_ID) or real_id in head_ids or real_id in kept_ids:
            continue
        if is_operator_desk(real_id):
            continue
        if not real_id.startswith("dept-"):
            continue  # every non-dept- agent is the client's, never touched
        if real_id in custom_agent_ids:
            continue
        if real_id not in shipped:
            unshipped.append({"id": real_id, "reason": "not shipped by the repository"})
            continue
        if jobs is None:
            unshipped.append({"id": real_id, "reason": "scheduled jobs unread"})
            continue
        owner_jobs = [job for job in (jobs or []) if job_agent(job) == real_id]
        fold_rows.append({
            "id": real_id,
            "head": _head_for(table, custom, real_id, head_ids),
            "entry": entry,
            "old_model": (entry or {}).get("model") if isinstance(entry, dict) else None,
            "jobs": owner_jobs,
        })

    fold_ids = {row["id"] for row in fold_rows}
    move_bindings = []
    for row in fold_rows:
        head = row["head"]
        if not head:
            continue
        for index, binding in enumerate(bindings):
            if str(binding.get("agentId") or "") != row["id"]:
                continue
            move_bindings.append({
                "agent": row["id"],
                "head": head,
                "index": index,
                "match": binding.get("match"),
            })
    move_jobs = []
    for row in fold_rows:
        if not row["head"]:
            continue
        for job in row["jobs"]:
            move_jobs.append({"agent": row["id"], "head": row["head"],
                              "name": job_name(job), "job": job})

    # expected_agents is exactly what the box must END with: every live id that
    # is not folded, every standard head, the CEO, and a kept agent only when it
    # is live (a kept-by-name id that was never registered is not expected).
    # A custom head joins only once it is live: it is the client's, "exactly as
    # it is" (rule 4), so a build-record row whose department has no agent yet
    # never inflates the count (operator Mac: 34, not 35).
    expected = {CEO_ID}
    for agent_id in live_ids:
        real_id = live_by_id[agent_id][0]
        if real_id not in fold_ids:
            expected.add(real_id)
    expected |= {h["id"] for h in heads}
    # The three kept-by-name ids are part of the roster the box must end with
    # (spec: "a normal client box ends at 15"), whether or not an older build
    # still has them registered; CORE-06's floor test pins that count at 15.
    expected |= {row["id"] for row in kept if row.get("kind") == "agent"}

    return {
        "ceo": {"id": CEO_ID,
                "name": _effective_name(ceo_display_name(names.get("ceo")),
                                        _live_name(live_by_id, CEO_ID), CEO_ID)},
        "heads": heads,
        "kept": kept,
        "custom_heads": custom_heads,
        "retire_allow_list": sorted(fold_ids),
        "fold": fold_rows,
        "kept_agents": kept,
        "expected_agents": sorted(expected),
        "move_bindings": move_bindings,
        "move_jobs": move_jobs,
        "removed_departments": sorted(removed),
        "unshipped": unshipped,
    }


def _head_for(table, custom, agent_id, head_ids=None):
    """The department head a shipped specialty agent folds into."""
    specialty = agent_id[5:] if agent_id.startswith("dept-") else agent_id
    detail = department_for_specialty(specialty, table)
    if detail:
        dept_id, dept = detail
        return str(dept.get("agent") or "dept-%s" % dept_id)
    for slug in custom:
        if agent_id == "dept-%s" % slug:
            return agent_id
    return ""


def department_for_specialty(specialty, table=None):
    """(department id, fragment) for a specialty name, aliases applied, or None."""
    table = table if table is not None else department_table()
    name = str(specialty or "").strip().lower()
    aliases = {str(k).lower(): str(v).lower() for k, v in (table.get("aliases") or {}).items()}
    name = aliases.get(name, name)
    for dept_id, dept in (table.get("departments") or {}).items():
        for key in SHIPPED_LISTS:
            for candidate in dept.get(key) or ():
                if str(candidate).lower() == name:
                    return dept_id, dept
        if str(dept_id).lower() == name:
            return dept_id, dept
    return None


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


def _read_jobs_file(path):
    try:
        return read_jobs_from_document(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="The one roster and name function (CORE-04).")
    parser.add_argument("--json", action="store_true", help="print the roster as JSON")
    parser.add_argument("--expected", action="store_true",
                        help="print expected_agents, one id per line")
    parser.add_argument("--state", help="build-state path")
    parser.add_argument("--config", help="openclaw.json path")
    parser.add_argument("--jobs", help="a saved `openclaw cron list --json` document")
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
    if args.jobs:
        jobs = _read_jobs_file(args.jobs)
    else:
        jobs = read_jobs_from_document(config.get("cron")) if isinstance(config.get("cron"), list) else None
        if jobs is None:
            jobs = read_jobs_from_document(config.get("cron"))
        if jobs is None:
            jobs = read_jobs_from_document(config.get("jobs"))
    result = roster(state, config=config, jobs=jobs,
                    bindings=config.get("bindings") if isinstance(config.get("bindings"), list) else [])
    if args.expected:
        for agent_id in result["expected_agents"]:
            print(agent_id)
        return 0
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    print(result["ceo"]["name"])
    for head in result["heads"] + result["custom_heads"]:
        print("%-28s %s" % (head["id"], head["name"]))
    for row in result["kept"]:
        print("kept  %-28s %s" % (row["id"], row["reason"]))
    for row in result["fold"]:
        print("fold  %-28s -> %s" % (row["id"], row["head"]))
    for row in result["unshipped"]:
        print("kept  %-28s %s" % (row["id"], row["reason"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
