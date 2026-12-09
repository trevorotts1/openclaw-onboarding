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

WS1-a (addendum, status rows A3 and A11): every department read from the build
record carries ``matched`` — how its name matched the shipped table: one of
``ten-id``, ``specialty``, ``industry``, ``library_only``, ``compatibility``,
``alias``, ``client``. A name that matches ONLY through ``industry``,
``library_only`` or ``compatibility`` AND whose folder on the box holds at least
one file whose hash is not a shipped hash prints::

    REVIEW <name>: shipped name, client files inside

Those rows are listed first. They are STILL folded under the spec's rule 1: this
field is information for the plan Trevor reads at canary step 1, never a reason
to keep or skip anything.

CLI::

    core_roster.py --json [--state PATH] [--config PATH] [--departments DIR]
    core_roster.py --name-set <department> <name> [--state PATH]
"""
import argparse
import hashlib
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

# WS1-a: the three shipped lists whose match alone is "shipped name, client files
# inside" when the box's folder holds a file the repository never shipped.
REVIEW_LISTS = ("industry", "library_only", "compatibility")
MATCH_WORDS = ("ten-id", "specialty") + REVIEW_LISTS + ("alias", "client")
ROLE_LIBRARY = SKILL / "templates" / "role-library"
PROVENANCE_RE = re.compile(r"content_sha=(sha256:[0-9a-f]{64})")
REVIEW_PREFIX = "REVIEW "
_DEPT_NORM_RE = re.compile(r"^dept[-_]|[-_]dept$")
_SHIPPED_CACHE = None


def _normalise_department(name):
    """Same normalisation ``create_role_workspaces.norm_dept`` uses."""
    value = _DEPT_NORM_RE.sub("", str(name or "").strip().lower())
    value = value.replace("_", "-")
    return re.sub(r"-{2,}", "-", value).strip("-")


def match_word(department, table=None):
    """How one build-record department name matched the shipped table (WS1-a).

    ``ten-id`` -> a department id; ``specialty``/``industry``/``library_only``/
    ``compatibility`` -> which shipped list named it; ``alias`` -> either side
    of ``aliases``; ``client`` -> none of them. Never returns anything else.
    """
    table = table if table is not None else department_table()
    name = _normalise_department(department)
    if not name:
        return "client"
    aliases = {str(k).strip().lower(): str(v).strip().lower()
               for k, v in (table.get("aliases") or {}).items()}
    if name in {str(k).strip().lower() for k in (table.get("departments") or {})}:
        return "ten-id"
    for dept_id, dept in (table.get("departments") or {}).items():
        for key in SHIPPED_LISTS:
            for candidate in dept.get(key) or ():
                if str(candidate).strip().lower() == name:
                    return "specialty" if key == "specialties" else key
        if str(dept_id).strip().lower() == name:
            return "ten-id"
    if name in aliases or name in set(aliases.values()):
        return "alias"
    return "client"


def _shipped_hashes(table=None):
    """Every hash the repository itself ships: manifest shas plus raw bytes.

    Read from the role-library manifest (``content_sha``/``hash``) and from a
    flat hash of every file shipped under ``templates/role-library``. Missing
    files mean an empty set, and every built file then reads as not shipped.
    Memoised: the library is read once per process.
    """
    global _SHIPPED_CACHE
    if _SHIPPED_CACHE is not None:
        return _SHIPPED_CACHE
    table = table if table is not None else department_table()  # shape check only
    out = set()
    index = ROLE_LIBRARY / "_index.json"
    try:
        manifest = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    for key in ("roles", "sops", "personas", "templates"):
        for row in manifest.get(key) or []:
            if not isinstance(row, dict):
                continue
            for field in ("content_sha", "hash"):
                if row.get(field):
                    out.add(str(row[field]))
    for dept in (manifest.get("departments") or {}).values():
        if isinstance(dept, dict) and dept.get("content_sha"):
            out.add(str(dept["content_sha"]))
    for path in ROLE_LIBRARY.rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                out.add("sha256:" + hashlib.sha256(path.read_bytes()).hexdigest())
            except OSError:
                continue
    _SHIPPED_CACHE = out
    return out


def _is_shipped_file(path, shipped):
    """True when one built file's bytes are something the repository shipped."""
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    match = PROVENANCE_RE.search(raw[:400].decode("utf-8", "replace"))
    if match and match.group(1) in shipped:
        return True
    return "sha256:" + hashlib.sha256(raw).hexdigest() in shipped


def _department_has_client_files(folder, shipped):
    """True when ``folder`` holds at least one file whose hash was never shipped."""
    folder = Path(folder) if folder else None
    if folder is None or not folder.is_dir():
        return False
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        if not _is_shipped_file(path, shipped):
            return True
    return False


def _department_folder(departments_dir, slug):
    """The build record's folder on the box, both layouts, or None."""
    if not departments_dir:
        return None
    root = Path(departments_dir)
    if not root.is_dir():
        return None
    name = _normalise_department(slug)
    for candidate in (root / str(slug), root / name, root / ("%s-dept" % name)):
        if candidate.is_dir():
            return candidate
    for container in sorted(root.iterdir()):
        try:
            nested = container / str(slug)
            if container.is_dir() and nested.is_dir():
                return nested
            nested = container / name
            if container.is_dir() and nested.is_dir():
                return nested
        except OSError:
            continue
    return None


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


def reviewed_departments(state, table=None, departments_dir=None, shipped=None):
    """WS1-a: every build-record department with its ``matched`` word (in order).

    A row whose name matches only through ``industry``/``library_only``/
    ``compatibility`` AND whose folder on the box holds at least one file whose
    hash is not a shipped hash gains ``review: "REVIEW <name>: shipped name,
    client files inside"``. Rows carrying ``review`` are sorted first.
    """
    table = table if table is not None else department_table()
    rows = []
    shipped = None
    for row in (state.get("departments") or []) if isinstance(state, dict) else []:
        if not isinstance(row, dict):
            continue
        slug = str(row.get("slug") or row.get("id") or "").strip()
        if not slug:
            continue
        word = match_word(slug, table)
        entry = {"name": slug, "matched": word}
        if word in REVIEW_LISTS:
            if shipped is None:
                shipped = _shipped_hashes(table)
            folder = _department_folder(departments_dir, slug)
            if _department_has_client_files(folder, shipped):
                entry["review"] = "%s%s: shipped name, client files inside" % (REVIEW_PREFIX, slug)
        rows.append(entry)
    rows.sort(key=lambda r: (0 if r.get("review") else 1, r["name"]))
    return rows


def _entry_reason(entry):
    """Why a live shipped entry is kept rather than retired (13.4 line 5)."""
    for key in CLIENT_KEYS:
        if key in entry:
            return "client-chosen %s" % key
    extra = sorted(set(entry) - BUILD_WRITTEN_KEYS - set(CLIENT_KEYS))
    if extra:
        return "client-customized (%s)" % ", ".join(extra)
    return None


def roster(state, live=None, config=None, table=None, departments_dir=None):
    """The box's roster: CEO, heads, kept three, custom heads, retire list, kept.

    ``live`` is ``read_live_roster``'s output; ``config`` is the parsed
    ``openclaw.json`` (used for jobs when ``live`` is not given);
    ``departments_dir`` is the box's departments tree, read for WS1-a's REVIEW
    rows only (``None`` skips the folder check and no row is reviewed).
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
        "departments": reviewed_departments(state, table, departments_dir),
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


def _departments_path(explicit):
    """The box's departments tree: ``--departments``, else beside the state file."""
    if explicit:
        return Path(explicit)
    for candidate in STATE_CANDIDATES:
        path = Path(candidate.replace("~", str(Path.home())))
        if path.is_file():
            return path.parent / "departments"
    return Path.home() / ".openclaw" / "workspace" / "departments"


def main(argv=None):
    parser = argparse.ArgumentParser(description="The one roster and name function (CORE-04).")
    parser.add_argument("--json", action="store_true", help="print the roster as JSON")
    parser.add_argument("--state", help="build-state path")
    parser.add_argument("--config", help="openclaw.json path")
    parser.add_argument("--departments", help="the box's departments tree (WS1-a REVIEW rows)")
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
    result = roster(state, config=config,
                    departments_dir=_departments_path(args.departments))
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    for row in result["departments"]:
        if row.get("review"):
            print(row["review"])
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
