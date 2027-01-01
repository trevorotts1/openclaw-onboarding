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
                     [--departments DIR]
    core_roster.py --expected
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
ALIASES_JSON = SKILL / "department-aliases.json"

STATE_CANDIDATES = (
    "/data/.openclaw/workspace/.workforce-build-state.json",
    "~/.openclaw/workspace/.workforce-build-state.json",
)
CONFIG_CANDIDATES = ("/data/.openclaw/openclaw.json", "~/.openclaw/openclaw.json")

# The three agents kept for one release: code in both repositories calls them
# by name (plan section 4.1, row 13). They are never retired and never renamed.
KEPT_THREE = ("dept-presentations", "dept-podcast", "dept-master-orchestrator")
CEO_ID = "main"  # the legacy default; the live CEO is resolve_ceo_id()
CEO_DISPLAY_NAME = "CEO / Master Orchestrator"
GENERAL_ID = "dept-general-task"
# Agents an owner's channel may be bound to and still be the CEO (never a head).
CEO_CAPABLE_DEPT_IDS = ("dept-master-orchestrator", "dept-ceo")
# Kept specialists get their own label under their group, never the head's
# "Head Of <group>" (two agents on one display name was defect C).
KEPT_LABELS = {
    "dept-presentations": "Presentations Specialist (Creative & Media)",
    "dept-podcast": "Podcast Specialist (Creative & Media)",
    "dept-master-orchestrator": "Master Orchestrator Desk (Leadership & Planning)",
}
# F3 (Fable Dec 21): the department folder each kept id is registered from. A
# kept id with no folder on the box is dropped from expected (printed why).
KEPT_FOLDERS = {
    "dept-podcast": ("creative-media", "podcast"),
    "dept-presentations": ("creative-media", "presentations"),
    "dept-master-orchestrator": ("leadership-planning", "master-orchestrator"),
}

# D15, operator rescue desk.
DESK_AGENT = "dept-rescue-rangers"
DESK_JOB_PREFIXES = ("rr-repair-desk-", "rr-check-", "rr-wake-")
DESK_REASON = "operator rescue desk"
KEPT_BY_NAME = "kept by name"
KEPT_REASONS = (KEPT_BY_NAME, DESK_REASON)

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


# G8 (round 5): the interview's "I removed every custom team" answer, slugified
# by older builds into state (``customDepartments`` row ``no-custom-teams`` /
# ``No custom teams``). Same meaning as answers_to_config.CUSTOM_NONE_ANSWERS.
# A placeholder is never a department, never a head.
PLACEHOLDER_SLUGS = frozenset({
    "no-custom-teams", "no-custom-team", "none", "n-a", "na",
    "no-teams", "no-team", "no-custom",
})


def is_placeholder_department(slug_or_label):
    value = _normalise_department(slug_or_label)
    return value in PLACEHOLDER_SLUGS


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


def _shipped_hashes():
    """Every hash the repository itself ships: manifest shas plus raw bytes.

    Read from the role-library manifest (``content_sha``/``hash``) and from a
    flat hash of every file shipped under ``templates/role-library``. Missing
    files mean an empty set, and every built file then reads as not shipped.
    Memoised: the library is read once per process.
    """
    global _SHIPPED_CACHE
    if _SHIPPED_CACHE is not None:
        return _SHIPPED_CACHE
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
    """The build record's folder on the box, both layouts, or None.

    ``departments_dir`` may be one tree or a list of trees (every tree on the
    box, first hit wins).
    """
    if not departments_dir:
        return None
    if isinstance(departments_dir, (list, tuple)):
        for tree in departments_dir:
            hit = _department_folder(tree, slug)
            if hit is not None:
                return hit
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
    """The CEO head's display name: exactly CEO_DISPLAY_NAME, never "Head Of ...".

    Trevor's correction: there is no "Head Of CEO" -- the department and its
    head are both simply "CEO / Master Orchestrator". A client-given name
    appends as "CEO / Master Orchestrator - <given>", mirroring the other
    heads' "Head Of <label> - <given>" form without the prefix.
    """
    given = _normalise_given_name(given_name)
    return "%s - %s" % (CEO_DISPLAY_NAME, given) if given else CEO_DISPLAY_NAME


def kept_display_name(agent_id):
    """The distinct specialist label of a kept agent, or "" when it has none."""
    return KEPT_LABELS.get(str(agent_id), "")


def resolve_ceo_id(config, live=None):
    """The agent the owner's channel reaches: bound first, then default, then main.

    1. a wildcard/default-account (no peer filter, not route-type) binding, Telegram first, whose agent is
       CEO capable: ``main``, ``dept-master-orchestrator``, ``dept-ceo`` or any
       agent that is not a ``dept-`` specialty/head;
    2. the live entry carrying ``default: true`` (same capability test);
    3. ``main`` when live; 4. ``dept-master-orchestrator`` / ``dept-ceo`` when live;
    5. the legacy id ``main``.
    The CEO is a role above the eleven departments, not the literal id ``main``.
    """
    config = config if isinstance(config, dict) else {}
    rows = live if live is not None else read_live_roster(config)
    by_id = {str(rid).lower(): (str(rid), entry) for rid, entry in rows}

    def capable(agent_id):
        low = str(agent_id).lower()
        if low not in by_id:
            return ""
        real = by_id[low][0]
        if real.lower() == "main" or real.lower() in CEO_CAPABLE_DEPT_IDS:
            return real
        if is_operator_desk(real):
            return ""
        return "" if real.lower().startswith("dept-") else real

    ranked = []
    for index, binding in enumerate(config.get("bindings") or ()):
        match = binding.get("match") if isinstance(binding, dict) and isinstance(binding.get("match"), dict) else None
        if match is None or match.get("peer") or match.get("guildId") or match.get("teamId"):
            continue
        # A route-type or named-account binding is a side channel (a rescue or
        # local-model bot), never the owner's: only the wildcard/default one counts.
        if binding.get("type") == "route" or str(match.get("accountId") or "*").lower() not in ("*", "default"):
            continue
        ranked.append((0 if str(match.get("channel") or "").lower() == "telegram" else 1,
                       index, binding.get("agentId")))
    for _rank, _index, agent_id in sorted(ranked, key=lambda r: (r[0], r[1])):
        real = capable(agent_id)
        if real:
            return real
    for rid, entry in rows:
        if isinstance(entry, dict) and entry.get("default") is True:
            real = capable(rid)
            if real:
                return real
    for candidate in ("main",) + CEO_CAPABLE_DEPT_IDS:
        if candidate in by_id:
            return by_id[candidate][0]
    return CEO_ID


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
    if value in KEPT_LABELS.values():
        return True
    if value.lower() == CEO_DISPLAY_NAME.lower() or value.lower().startswith(
            CEO_DISPLAY_NAME.lower() + " - "):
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

    F1 (Fable Dec 21): kept as a thin view for its callers -- the fold list
    itself now reads ``resolve_ours``. ``dept-`` plus a name in any
    department's specialty/industry/library-only/compatibility list, plus every
    department's own head and the aliases. An id outside this set is a
    client's and can never be retired.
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


def _convert_retired_ids(state):
    """Departments a converter fold retired: ids and slugs in ``convertRetired``.

    D2: this is a machine list, not an owner statement -- a fold must never
    remove a standard head (D4), so callers read it separately from the
    owner-provenanced removals below.
    """
    out = set()
    for entry in state.get("convertRetired") or ():
        if isinstance(entry, dict):
            for key in ("id", "slug"):
                value = str(entry.get(key) or "").strip()
                if value:
                    out.add(value)
                    out.add("dept-%s" % value if not value.startswith("dept-") else value)
        elif entry:
            out.add(str(entry).strip())
    out.discard("")
    return out


def _removed_departments(state, include_retired=True):
    """Departments the owner removed (plus converter-retired unless told not to).

    D4: at the standard-head loop honour ONLY owner-provenanced removals
    (``removedDepartments``, ``declinedDepartments``, reconciliation decisions,
    removed-status rows), so a fold of an old alias can never remove a
    standard head. Everywhere else a retired department also has no head.
    """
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
    if include_retired:
        removed |= _convert_retired_ids(state)
    removed.discard("")
    return removed


# The evidence a client's own creation can leave on a live entry. An entry
# carrying any of these was made by the client or by an AI at the client's
# request, whatever its id looks like -- and the display name is never evidence.
CLIENT_CREATION_KEYS = ("clientCreated", "customCreated", "createdByClient",
                        "aiCreated", "createdByAgent")
CLIENT_CREATION_VALUES = ("client", "custom", "ai", "agent", "owner", "operator")


def _entry_provenance(entry):
    """(explicit client creation, positive shipped provenance) for one entry.

    B1/B2: neither answer is inferred from the id, the slug, the display name or
    activity. Only a stated value counts, and a stated client value wins.
    """
    entry = entry if isinstance(entry, dict) else {}
    made_by_client = False
    for key in CLIENT_CREATION_KEYS:
        if entry.get(key) is True:
            return True, False
    for key in ("provenance", "origin", "createdBy", "created_by", "source"):
        value = entry.get(key)
        if isinstance(value, dict):
            value = value.get("origin") or value.get("by") or value.get("source")
        text = str(value or "").strip().lower()
        if not text:
            continue
        if text in CLIENT_CREATION_VALUES:
            made_by_client = True
        elif text in ("shipped", "repository", "repo", "standard", "build",
                      "installer", "onboarding"):
            return made_by_client, not made_by_client
    return made_by_client, False


def _slugify(text):
    """A display name as a department slug: "Grant Writing" -> "grant-writing".

    ``_normalise_department`` is not this: it only strips a leading/trailing
    ``dept`` marker and keeps spaces, so it cannot turn a declared name into an
    id. ``record-dept-decision.sh`` compares the same way (punctuation dropped).
    """
    value = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower())
    return re.sub(r"-{2,}", "-", value).strip("-")


def _declared_slug(item):
    """The stable id an explicit declaration stands for, or "".

    The interview writes ``{"name": "Video", "sentence": "..."}`` -- a display
    name is all it has, so the slug is that name slugified. A row that carries
    its own slug keeps it.
    """
    if isinstance(item, dict):
        raw = item.get("slug") or item.get("id")
        if raw:
            return _slugify(raw)
        raw = item.get("name") or item.get("label")
    else:
        raw = item
    return _slugify(raw)


def _explicit_custom(state):
    """(slug -> label, slug -> row) for explicitly declared client departments.

    Declared means written down as the client's own: a top-level
    ``customDepartments``/``customKeeps`` row, or the interview's
    ``canonicalReconciliation.customDepartments``. A declaration is positive
    client evidence and B1 says it is read BEFORE any shipped subtraction, so a
    client team that happens to be called Video or Billing survives here.
    """
    declared, rows = {}, {}
    recon = state.get("canonicalReconciliation") \
        if isinstance(state.get("canonicalReconciliation"), dict) else {}
    for source in (state, recon):
        for key in ("customDepartments", "customKeeps"):
            for item in source.get(key) or ():
                slug = _declared_slug(item)
                label = (item.get("name") or item.get("label")) \
                    if isinstance(item, dict) else None
                if not slug or is_placeholder_department(slug) \
                        or is_placeholder_department(label):
                    continue
                declared.setdefault(slug, str(label).strip() if label else
                                    slug.replace("-", " ").title())
                if isinstance(item, dict):
                    rows.setdefault(slug, item)
    return declared, rows


def _custom_departments(state, table, unknown=None):
    """Client departments: ONLY rows the client declared (D1).

    B1/B2: an explicit ``customDepartments``/``customKeeps`` declaration is the
    client's own creation, so a declared name outside the shipped set is a
    department whatever else the record says. A declared name that IS shipped
    ("Video", "billing") has no entity of its own to protect -- the declaration
    may duplicate a shipped head -- so it becomes a live client head only when
    the box actually runs that agent; ``_client_owned_ids`` reads that from the
    live entry, never from this slug.

    D1: a row in ``state["departments"]`` or ``clientCustoms`` is a machine
    list our own build wrote, NEVER the client's voice. A slug there that is
    neither shipped nor declared goes to ``unknown`` (the plan's
    ``unknown_departments``), never a custom head. ``offFloorSelections`` is
    the renamed machine list (clientCustoms kept as an alias for one release).
    """
    known = shipped_slugs(table)
    out, _rows = _explicit_custom(state)
    out = {slug: label for slug, label in out.items() if slug.lower() not in known}
    if unknown is not None:
        recon = state.get("canonicalReconciliation") \
            if isinstance(state.get("canonicalReconciliation"), dict) else {}
        machine = []
        for row in state.get("departments") or ():
            if isinstance(row, dict):
                slug = str(row.get("slug") or row.get("id") or "").strip()
                if slug:
                    machine.append(slug)
        for source in (state, recon):
            for key in ("offFloorSelections", "clientCustoms"):
                for item in (source.get(key) or ()):
                    if isinstance(item, dict):
                        slug = str(item.get("slug") or item.get("id") or item.get("name") or "").strip()
                    else:
                        slug = str(item or "").strip()
                    if slug:
                        machine.append(slug)
        seen = set()
        for slug in machine:
            key = slug.lower()
            if key in known or key in {s.lower() for s in out} or key in seen \
                    or is_placeholder_department(slug):
                continue
            seen.add(key)
            unknown.append(slug)
    return out


def _kept_agent_ids(state):
    """id -> reason for build-state ``keptAgents`` rows (D3).

    A named keep (person lines, client DM carve-outs) is written by the
    converter's ``--keep`` or by a rollback of one fold. The id is returned in
    its stored form and also with/without the ``dept-`` prefix, so a bare id
    and a dept- id both resolve.
    """
    out = {}
    for row in state.get("keptAgents") or ():
        if isinstance(row, dict) and str(row.get("id") or "").strip():
            agent_id = str(row["id"]).strip()
            out[agent_id] = str(row.get("reason") or "").strip() or "recorded keep"
        elif isinstance(row, str) and row.strip():
            out[row.strip()] = "recorded keep"
    return out


def _client_owned_ids(state, live_by_id):
    """agent id -> reason, for live ids that are the client's whatever their name.

    B1: company plus stable agent identity, never display name, slug or
    activity. Evidence read here: a live entry that states client/AI creation,
    an explicit declaration of the same stable id (or its slug), and a
    recorded ``keptAgents`` row (D3). Each is positive; their absence is not
    proof of shipped origin.
    """
    declared, _rows = _explicit_custom(state)
    kept = _kept_agent_ids(state)
    owned = {}
    declared_slugs = set(declared) | {_slugify(slug) for slug in declared}
    # D3: named keeps recorded in build state (keptAgents) are the client's,
    # whatever their name; a kept id is never folded again. (PLAN A4 step 5:
    # --rollback --only records the restored id here; the planner must honour
    # it or the next --apply folds the agent straight back.)
    kept_rows = state.get("keptAgents") if isinstance(state, dict) else None
    kept_reason = {}
    for row in kept_rows or []:
        if isinstance(row, dict) and row.get("id"):
            kept_reason[str(row["id"]).lower()] = str(row.get("reason") or "named keep")
    for agent_id in live_by_id:
        real_id, entry = live_by_id[agent_id]
        made_by_client, _shipped = _entry_provenance(entry)
        if made_by_client:
            owned[real_id] = "client-created entry"
            continue
        slug = real_id[5:] if real_id.startswith("dept-") else real_id
        # A declaration that slugifies onto a shipped name ("Video") is still a
        # declaration of THIS agent; it is what makes the id the client's.
        if real_id in declared_slugs or slug in declared_slugs \
                or _slugify(slug) in declared_slugs:
            owned[real_id] = "explicit custom declaration"
            continue
        # D3: a recorded keep names this id (or its bare/dept- form);
        # case-insensitive id match (kept_reason) also honours a keep row
        # written in a different case than the live id.
        keep_id = None
        for candidate in (real_id, slug, "dept-%s" % slug, real_id[5:] if real_id.startswith("dept-") else "dept-%s" % real_id):
            if candidate in kept:
                keep_id = candidate
                break
        if keep_id is not None:
            owned[real_id] = "recorded keep: %s" % kept[keep_id]
        elif str(real_id).lower() in kept_reason:
            owned[real_id] = "recorded keep: %s" % kept_reason[str(real_id).lower()]
    return owned


def _live_name(live_by_id, agent_id):
    row = live_by_id.get(str(agent_id).lower())
    if not row:
        return ""
    entry = row[1]
    return str(entry.get("name") or "") if isinstance(entry, dict) else ""


def _effective_name(computed, live_name, agent_id):
    """The client's own name wins; a shipped default is replaced.

    Z30: a shipped default that the owner personalised ("Head Of Sales &
    Partnerships - Ana") is still shipped-shaped, so the title moves forward
    and the owner's suffix is carried, exactly as the repair script's
    name_is_ours guard does. Only that suffix is the owner's; anything else
    is not a shipped default at all.
    """
    if not is_shipped_default_name(live_name, agent_id):
        return live_name
    given = owner_given_name(live_name, agent_id)
    if given and computed:
        base = computed.split(" - ")[0]
        return "%s - %s" % (base, given)
    return computed


def owner_given_name(live_name, agent_id=""):
    """The owner's given name after a shipped default's " - ", else "".

    "Head Of <style> - Ana" and "CEO / Master Orchestrator - Ava" (the two
    forms head_display_name/ceo_display_name emit) carry a given name; the
    bare default carries none. The style is the same literal
    is_shipped_default_name already admits, so this adds no new accepted shape.
    """
    value = str(live_name or "").strip()
    if not value or not is_shipped_default_name(value, agent_id):
        return ""
    styles = ("Head Of ", CEO_DISPLAY_NAME + " - ")
    for style in styles:
        if value.startswith(style) and " - " in value[len(style):]:
            return value.rsplit(" - ", 1)[1].strip()
    if value.startswith(CEO_DISPLAY_NAME + " - "):
        return value[len(CEO_DISPLAY_NAME) + 3:].strip()
    return ""


def reviewed_departments(state, table=None, departments_dir=None):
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
                shipped = _shipped_hashes()
            folder = _department_folder(departments_dir, slug)
            if _department_has_client_files(folder, shipped):
                entry["review"] = "%s%s: shipped name, client files inside" % (REVIEW_PREFIX, slug)
        rows.append(entry)
    rows.sort(key=lambda r: (0 if r.get("review") else 1, r["name"]))
    return rows


def duplicate_display_names(result):
    """[(lowercased name, [ids])] shared by 2+ roster rows, sorted. Empty = unique.

    The CEO row, every standard head and every custom head must each carry a
    distinct display name (D2). Client-set names count too: a collision is a
    collision whoever set it, so the converter can surface it instead of
    silently shipping two agents under one name.
    """
    seen = {}
    rows = []
    ceo = result.get("ceo") if isinstance(result, dict) else None
    if isinstance(ceo, dict) and ceo.get("name"):
        rows.append((str(ceo.get("id") or CEO_ID), str(ceo["name"]).strip()))
    for head in list(result.get("heads") or ()) + list(result.get("custom_heads") or ()):
        if isinstance(head, dict) and head.get("name"):
            rows.append((str(head.get("id") or ""), str(head["name"]).strip()))
    for agent_id, name in rows:
        if name:
            seen.setdefault(name.lower(), []).append(agent_id)
    return sorted((name, ids) for name, ids in seen.items() if len(ids) > 1)


def roster(state, live=None, config=None, table=None, jobs=None, bindings=None,
           departments_dir=None):
    """The box's roster, its fold list and the moves that precede every fold.

    ``live`` is ``read_live_roster``'s output; ``config`` is the parsed
    ``openclaw.json`` (used for live, bindings and jobs when not given);
    ``jobs`` is the list from ``openclaw cron list --json`` and ``None`` means
    "could not be read" — then nobody is folded (item 6); ``bindings`` is the
    settings file's ``bindings`` list; ``departments_dir`` is the box's
    departments tree, read for WS1-a's REVIEW rows only (``None`` skips
    the folder check and no row is reviewed).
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
    unknown = []
    custom = _custom_departments(state, table, unknown=unknown)
    shipped = shipped_agent_ids(table)
    ceo_id = resolve_ceo_id(config, live)
    live_ids = {rid.lower() for rid, _ in live}
    live_by_id = {rid.lower(): (rid, entry) for rid, entry in live}
    client_owned = _client_owned_ids(state, live_by_id)

    # D4: a standard head is dropped only by an owner-provenanced removal --
    # never by convertRetired (a machine list a fold writes).
    owner_removed = _removed_departments(state, include_retired=False)
    heads, custom_heads = [], []
    for dept_id, dept in sorted(table.get("departments", {}).items()):
        if dept_id in owner_removed or dept.get("agent", "dept-%s" % dept_id) in owner_removed:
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
    # B1/B2: a live id the client owns that a shipped head would otherwise
    # swallow keeps its own head row. The id is unchanged -- only a plan row is
    # added -- so whatever materializes or retires from this plan sees one head.
    for agent_id in sorted(client_owned):
        if agent_id in {h["id"] for h in heads + custom_heads}:
            continue
        if agent_id.lower() in (ceo_id.lower(), GENERAL_ID.lower()) or is_operator_desk(agent_id):
            continue
        slug = agent_id[5:] if agent_id.lower().startswith("dept-") else agent_id
        if slug in removed or is_placeholder_department(slug):
            continue
        label = slug.replace("-", " ").title()
        custom_heads.append({
            "id": agent_id,
            "department": slug,
            "label": label,
            "name": _effective_name(head_display_name(label, names.get("custom:%s" % slug)),
                                    _live_name(live_by_id, agent_id), agent_id),
            "origin": "client",
            "kept_reason": client_owned[agent_id],
        })
    custom_heads.sort(key=lambda row: row["department"])

    head_ids = {h["id"] for h in heads + custom_heads}
    custom_agent_ids = {h["id"] for h in custom_heads}
    kept, kept_ids = [], set()
    for agent_id in KEPT_THREE:
        if agent_id == ceo_id:
            continue  # the CEO is the top-level role, not a kept specialist
        kept.append({"id": agent_id, "kind": "agent", "reason": KEPT_BY_NAME,
                     "label": kept_display_name(agent_id)})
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

    # The fold list (F1, Fable Dec 21): every live agent resolve_ours names
    # ours-old or junk that is not a head, not one of the kept agents and not a
    # client's own; its settings, model and connections are recorded, never a
    # reason to keep it. A bare id (marketing), cc-/healer-/brainstorming-buddy-
    # old, a -dept twin, or a junk id is no longer skipped for lacking dept-.
    fold_rows, unshipped, held, unknown_agents, extras = [], [], [], [], []
    for agent_id in sorted(live_ids):
        real_id, entry = live_by_id[agent_id]
        # B1/B2/B3: positive client evidence keeps the agent where it is. A live
        # entry that states client creation while the repository also ships the
        # id is a CONFLICT -- retained, never folded, and named for review. This
        # is decided before the head/kept skips so the conflict is recorded for
        # an id that is also a head.
        if real_id in client_owned:
            if real_id in shipped:
                held.append({"id": real_id, "reason": "shipped and client evidence",
                             "kept_reason": client_owned[real_id]})
            continue
        if real_id in (ceo_id, GENERAL_ID) or real_id in head_ids or real_id in kept_ids:
            continue
        if is_operator_desk(real_id):
            continue
        if real_id in custom_agent_ids:
            continue
        # G8: a live phantom entry (dept-no-custom-teams, workspace "None")
        # is a placeholder registration from the G1 sentinel path. It folds
        # to nowhere; exclude it from expected via the placeholder check in
        # its head/id form so the box can reach consolidated without ever
        # registering it again. Real custom ids are untouched above.
        if real_id.startswith("dept-") and is_placeholder_department(real_id[5:]):
            entry_ws = str((entry or {}).get("workspace") or "").strip().lower() \
                if isinstance(entry, dict) else ""
            if entry_ws in ("", "none", "null"):
                fold_rows.append({
                    "id": real_id, "head": "",
                    "entry": entry,
                    "old_model": (entry or {}).get("model") if isinstance(entry, dict) else None,
                    "jobs": [],
                    "placeholder_phantom": True,
                })
                continue
        info = resolve_ours(real_id, table)
        # F1: a -dept twin of a declared custom department is not a second
        # custom department: it folds into the client's one custom head
        # (a client box: dept-trading-operations-dept -> dept-trading-operations).
        twin_head = ""
        if info["kind"] is None and custom:
            stripped = re.sub(r"^dept-|[-_]dept$", "", real_id.lower())
            for slug in custom:
                if stripped == slug.lower() and ("dept-%s" % slug) in head_ids:
                    twin_head = "dept-%s" % slug
                    break
        if not twin_head and info["kind"] == "standard":
            continue
        if not twin_head and info["kind"] not in ("old", "junk"):
            # None: not resolvable as ours. Recorded keeps and client-owned ids
            # were already skipped at the top; anything else is an unknown
            # agent -- reported, never folded (F1).
            unknown_agents.append({"id": real_id,
                                   "reason": "not ours and not a recorded keep"})
            continue
        if jobs is None:
            # item 6: an unreadable job list folds nobody. The agent is live,
            # ours, and not folded -- an extra (F2), so consolidated_now stays
            # False until the next readable read folds it.
            extras.append({"id": real_id, "reason": "scheduled jobs unread"})
            continue
        owner_jobs = [job for job in (jobs or []) if job_agent(job) == real_id]
        fold_rows.append({
            "id": real_id,
            "head": twin_head or _head_for(table, custom, real_id, head_ids),
            "entry": entry,
            "old_model": (entry or {}).get("model") if isinstance(entry, dict) else None,
            "jobs": owner_jobs,
        })
    # B4: every fold row states why it folds and where its identity goes, so a
    # retry re-reads the plan instead of re-deciding. An unresolved destination
    # is not a fold: the converter skips a row with no head, and saying so here
    # keeps the reason on the row instead of in a later filter.
    for row in fold_rows:
        if row.get("placeholder_phantom"):
            row.update({"reason": "placeholder phantom, no head",
                        "destination": "", "disposition": "fold"})
            continue
        info = resolve_ours(row["id"], table)
        head_id = row.get("head") or ""
        if not head_id:
            head_id = _head_for(table, custom, row["id"], head_ids) or ""
            row["head"] = head_id
        row.update({
            "reason": "junk id" if info["kind"] == "junk" else "shipped id, no client evidence",
            "destination": head_id,
            "disposition": "fold" if head_id else "hold",
        })
    # F2: a fold row with no destination is held, not folded: the id stays
    # live and is an extra (normally empty; non-empty only when a fold is held
    # or the job list could not be read).
    for row in fold_rows:
        if row.get("disposition") == "hold" and row["id"].lower() not in {e["id"].lower() for e in extras}:
            extras.append({"id": row["id"], "reason": "fold held: no head"})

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

    # F2 (Fable Dec 21): expected_agents is what the box MUST END WITH, built
    # from the roster -- never "every live id that is not folded" (that passed
    # by construction). An ours-old/junk id a fold could not take is an extra
    # (blocks completion); an id the roster cannot classify is an unknown_agent
    # (reported, does not block).
    #   expected = {ceo} | standard heads (not owner-removed)
    #              | standard ids that are live
    #              | kept agents that are live | declared custom heads that are live
    #              | keptAgents ids that are live | client_owned ids
    #              | unknown_agents (they stay live and do not block)
    expected = {ceo_id}
    expected |= {h["id"] for h in heads}
    for agent_id in sorted(live_ids):
        real_id = live_by_id[agent_id][0]
        if resolve_ours(real_id, table)["kind"] == "standard":
            expected.add(real_id)
    expected |= {row["id"] for row in kept
                 if row.get("kind") == "agent"
                 and row["id"].lower() in live_ids}
    expected |= {h["id"] for h in custom_heads if h["id"].lower() in live_ids}
    for agent_id in kept_ids:
        if agent_id.lower() in live_ids:
            expected.add(agent_id)
    expected |= set(client_owned)
    # F3: the three kept-by-name ids are part of the roster the box must end
    # with (spec: "a normal client box ends at 15"), whether or not an older
    # build still has them registered. When the box's departments tree is
    # known (departments_dir), a kept id whose folder is missing is dropped
    # from expected and named in kept_no_folder (printed by --check/--status),
    # so a box that never had the folder reaches consolidated (13/13) instead
    # of reading 13 live / 16 expected forever.
    kept_no_folder = []
    for agent_id in KEPT_THREE:
        if agent_id == ceo_id:
            continue
        pair = KEPT_FOLDERS.get(agent_id)
        have_folder = bool(pair and departments_dir
                           and _department_folder(departments_dir, pair[1]) is not None)
        if departments_dir and pair and not have_folder:
            kept_no_folder.append({"id": agent_id,
                                   "reason": "no folder: %s/%s" % pair})
            continue
        expected.add(agent_id)
    # Unknown agents stay live and are listed; they are EXPECTED in the count
    # (never folded, never blocking completion) and named in unknown_agents
    # (F2). An extra (ours-old or junk not folded) is never expected.
    for row in unknown_agents:
        expected.add(row["id"])
    extras = sorted(extras, key=lambda r: r["id"])

    _result = {
        "ceo": {"id": ceo_id,
                "default": True,
                "routes_to": sorted(h["id"] for h in heads + custom_heads),
                "name": _effective_name(ceo_display_name(names.get("ceo")),
                                        _live_name(live_by_id, ceo_id), ceo_id)},
        "heads": heads,
        "kept": kept,
        "custom_heads": custom_heads,
        "retire_allow_list": sorted(fold_ids),
        "fold": fold_rows,
        "held": held,
        "client_owned": sorted(client_owned),
        "kept_agents": kept,
        "expected_agents": sorted(expected),
        "extras": extras,
        "unknown_agents": sorted(unknown_agents, key=lambda r: r["id"]),
        "kept_no_folder": kept_no_folder,
        "move_bindings": move_bindings,
        "move_jobs": move_jobs,
        "removed_departments": sorted(removed),
        "unknown_departments": sorted(unknown),
        "unshipped": unshipped,
        "departments": reviewed_departments(state, table, departments_dir),
    }
    duplicates = duplicate_display_names(_result)
    if duplicates:
        raise ValueError(
            "duplicate roster display names (D2: no two agents may share a "
            "display name): %s" % "; ".join(
                "%r (%s)" % (name, ", ".join(ids)) for name, ids in duplicates))
    return _result


def department_aliases():
    """The one alias map (department-aliases.json), or {} when absent."""
    try:
        data = json.loads(ALIASES_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _standard_names(table):
    """The standard set in normalised-name space: name -> group id or None.

    The CEO (``main`` / ``ceo``), the 11 heads, KEPT_THREE, the rescue desk and
    ``remote-rescue``. Names are compared AFTER one prefix/suffix/number strip.
    """
    table = table if table is not None else department_table()
    out = {"main": None, "ceo": None, "remote-rescue": None}

    def add_agent(agent_id, group):
        agent_id = str(agent_id or "").strip().lower()
        if not agent_id:
            return
        name = agent_id
        for prefix in ("dept-",):
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        out[name] = group

    for dept_id, dept in (table.get("departments") or {}).items():
        out[str(dept_id).lower()] = dept_id
        add_agent(dept.get("agent") or "dept-%s" % dept_id, dept_id)
    for kept in KEPT_THREE:
        detail = department_for_specialty(kept[5:] if kept.startswith("dept-") else kept, table)
        add_agent(kept, detail[0] if detail else None)
    detail = department_for_specialty("rescue-rangers", table)
    add_agent(DESK_AGENT, detail[0] if detail else None)
    return out


def resolve_ours(agent_id, table=None, aliases=None):
    """Classify an agent id as ours-standard, ours-old, junk, or None (client's).

    Steps (Fable Dec 21 E2): lower-case; junk pattern or junk name -> junk
    (head dept-general-task); strip one prefix, one suffix, a trailing -<number>;
    exact standard set -> standard; then department_for_specialty on the name;
    then the alias map. Returns {"kind", "group", "name"}.
    """
    table = table if table is not None else department_table()
    amap = aliases if aliases is not None else department_aliases()
    raw = str(agent_id or "").strip().lower()
    junk_names = {str(n).strip().lower() for n in (amap.get("junk_names") or ())}
    if raw in junk_names:
        return {"kind": "junk", "group": "general", "name": raw}
    for pattern in amap.get("junk_id_patterns") or ():
        try:
            if re.search(pattern, raw):
                return {"kind": "junk", "group": "general", "name": raw}
        except re.error:
            continue
    name = raw
    for prefix in amap.get("strip_prefixes") or ():
        if name.startswith(prefix.lower()):
            name = name[len(prefix):]
            break
    for suffix in amap.get("strip_suffixes") or ():
        if name.endswith(suffix.lower()):
            name = name[: -len(suffix)]
            break
    if amap.get("strip_trailing_number", True):
        name = re.sub(r"-\d+$", "", name)
    name = name.strip("-")
    if not name:
        return {"kind": None, "group": None, "name": name}
    if name in junk_names:
        return {"kind": "junk", "group": "general", "name": name}
    standard = _standard_names(table)
    if name in standard:
        return {"kind": "standard", "group": None, "name": name}
    detail = department_for_specialty(name, table)
    if detail:
        return {"kind": "old", "group": detail[0], "name": name}
    target = (amap.get("aliases") or {}).get(name)
    if target:
        target = str(target).strip().lower()
        detail = department_for_specialty(target, table)
        if detail:
            return {"kind": "old", "group": detail[0], "name": name}
        for dept_id, dept in (table.get("departments") or {}).items():
            if str(dept_id).lower() == target:
                return {"kind": "old", "group": dept_id, "name": name}
    return {"kind": None, "group": None, "name": name}


def _head_for(table, custom, agent_id, head_ids=None):
    """The department head a shipped specialty agent folds into."""
    info = resolve_ours(agent_id, table)
    if info["kind"] == "junk":
        return GENERAL_ID
    if info["kind"] == "old" and info["group"]:
        group = info["group"]
        if group == "general":
            return GENERAL_ID
        dept = (table.get("departments") or {}).get(group) or {}
        return str(dept.get("agent") or "dept-%s" % group)
    # standard or unresolved: the table lookup first, so existing callers keep
    # their answers (dept-presentations -> dept-creative-media above).
    specialty = agent_id[5:] if str(agent_id).lower().startswith("dept-") else agent_id
    detail = department_for_specialty(specialty, table)
    if detail:
        dept_id, dept = detail
        return str(dept.get("agent") or "dept-%s" % dept_id)
    for slug in custom:
        if agent_id == "dept-%s" % slug:
            return agent_id
        # F1: a -dept twin of a declared custom department folds into the
        # client's one custom head (dept-<slug>-dept -> dept-<slug>).
        if re.sub(r"^dept-|[-_]dept$", "", str(agent_id).lower()) == str(slug).lower():
            return "dept-%s" % slug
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


def specialty_folder_home(folder, table, physical_home):
    """The group a ``<group>/<folder>`` specialty folder belongs under, or None
    when it names no shipped specialty. consolidate_homes and sop_files_home
    both ask here, so one step never undoes the other. Client spellings
    (``social_media``, ``dept-sales``, ``Presentations``) answer like the map
    spelling, as department_groups.normalise_identity resolves them."""
    key = _normalise_department(folder)
    aliases = {_normalise_department(k): _normalise_department(v)
               for k, v in (table.get("aliases") or {}).items()}
    name = aliases.get(key, key)
    departments = {_normalise_department(k) for k in (table.get("departments") or {})}
    found = department_for_specialty(name, table)
    if not found or not key or name in departments:
        return None
    homes = {_normalise_department(k): v for k, v in (physical_home or {}).items()}
    return homes.get(name, found[0])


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
    parser.add_argument("--expected", action="store_true",
                        help="print expected_agents, one id per line")
    parser.add_argument("--state", help="build-state path")
    parser.add_argument("--config", help="openclaw.json path")
    parser.add_argument("--jobs", help="a saved `openclaw cron list --json` document")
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
    if args.jobs:
        jobs = _read_jobs_file(args.jobs)
    else:
        jobs = read_jobs_from_document(config.get("cron")) if isinstance(config.get("cron"), list) else None
        if jobs is None:
            jobs = read_jobs_from_document(config.get("cron"))
        if jobs is None:
            jobs = read_jobs_from_document(config.get("jobs"))
    result = roster(state, config=config, jobs=jobs,
                    bindings=config.get("bindings") if isinstance(config.get("bindings"), list) else [],
                    departments_dir=_departments_path(args.departments))
    if args.expected:
        for agent_id in result["expected_agents"]:
            print(agent_id)
        return 0
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    for __row in result["departments"]:
        if __row.get("review"):
            print(__row["review"])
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
