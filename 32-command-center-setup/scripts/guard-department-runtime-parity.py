#!/usr/bin/env python3
"""
guard-department-runtime-parity.py — Skill 32 per-department runtime reconciliation guard.

THE GAP THIS CLOSES:
  run-full-install.sh Phase 4's only safety check was a blunt TOTAL COUNT floor
  (`AGENT_COUNT -lt 2`) against openclaw.json's agents.list[]. That check passes
  as long as *some* two agents exist anywhere in agents.list[] — it never
  verifies that EVERY individual department seeded onto the Command Center
  board (a `workspaces` row in mission-control.db, written by seed-workspaces.py
  / seed-dashboard-content.py) has ITS OWN matching runtime entry.

  materialize-dept-agents.sh (folder-scan of 3 hardcoded roots) and
  seed-workspaces.py (departments.json, with its own independent folder-scan
  fallback) are two INDEPENDENT department-discovery mechanisms with NO
  cross-check between them today. If N-2 departments wire correctly and 2
  silently don't, the blunt total-count floor still passes — those 2
  departments get a full board row (Kanban column, a "<Name> Lead" agent row,
  a starter task) and ZERO working OpenClaw runtime behind them. That is
  exactly the `no_specialist_runtime` failure class documented in
  blackceo-command-center's resolveSpecialistSessionKey()
  (src/lib/task-dispatcher.ts): a task assigned to that department's dashboard
  agent can never resolve a runtime session key and is held "routed but not
  dispatched" forever — invisible until a client notices nothing happens for
  that one department.

WHAT THIS SCRIPT DOES:
  For every workspace (department) row in mission-control.db, computes the
  SAME candidate runtime-id variants blackceo-command-center's
  resolveSpecialistSessionKey() tries, in the same order, and checks whether
  ANY of them has a matching `id` in openclaw.json's agents.list[]:

    1. dept-<workspace-slug>          Attempt 1  — dept-prefixed runtime dir
    2. <workspace-slug>               Attempt 1  — bare runtime dir
    3. dept-<canonical-alias-slug>    Attempt 1b — canonical, dept-prefixed
    4. <canonical-alias-slug>         Attempt 1b — canonical, bare
    5. dept-<role-slug>               Attempt 2  — derived from agents.role
    6. <name-slug>                    Attempt 3  — derived from agents.name
                                                    (NOT dept-prefixed)

  canonical-alias-slug is computed with shared-utils/canonical_slug.py — the
  Python mirror of blackceo-command-center's src/lib/routing/canonical-slug.ts
  (both sides are contractually required to stay in sync; importing it
  directly here means this guard can never drift from that mapping on its
  own). role-slug / name-slug come from the dashboard's OWN `agents` table
  (the "<Dept> Lead" / "<Dept> Department Head" rows seed-dashboard-content.py
  writes, persona=`dept-<slug>`), joined on workspace_id — the exact Agent row
  resolveSpecialistSessionKey() receives.

  A department with NO variant present in agents.list[] is reported BY NAME
  and the script exits non-zero (fail-closed).

WHAT IS *NOT* A FAILURE:
  - mission-control.db not found, or its `workspaces` table missing/empty:
    nothing has been seeded onto the board yet, so there is nothing to
    reconcile. Mirrors the WARN-and-continue convention every other Phase-6x
    sub-script in run-full-install.sh already uses for a not-yet-provisioned
    dependency.
  - the STRUCTURAL `default` workspace row. It is not a department and never
    was: blackceo-command-center's own seed (src/lib/db/seed.ts) inserts it
    with the comment "carries no client/demo content -- it is the schema's own
    DEFAULT target, not a department", solely so that
    `agents.workspace_id TEXT DEFAULT 'default' REFERENCES workspaces(id)`
    (src/lib/db/schema.ts) has a FOREIGN KEY target on a fresh database. It has
    no directory on disk and appears in no floor manifest. Counting it as a
    department made this gate FAIL every box on this schema (see the
    STRUCTURAL-ROW EXCLUSION note on load_departments()).
  - SOFT-ARCHIVED departments (`workspaces.archived_at IS NOT NULL`, migration
    095). An archived row is off the board by design -- its runtime is
    legitimately absent, so demanding one is a false failure.
  Both exclusions are REPORTED BY NAME on every run. A skipped row is never
  silently folded into the pass count.

WHAT *IS* A HARD FAILURE:
  - one or more departments have a board row but no matching runtime entry
    under any of the 6 variants above (exit 1).
  - mission-control.db has workspaces rows but openclaw.json is missing,
    unreadable, or malformed (exit 2) — we cannot vouch for ANY department's
    runtime in that state, so we refuse to silently pass.

USAGE:
  python3 guard-department-runtime-parity.py
  python3 guard-department-runtime-parity.py --db /path/to/mission-control.db \\
      --config /path/to/openclaw.json
  python3 guard-department-runtime-parity.py --state /path/to/.workforce-build-state.json
  python3 guard-department-runtime-parity.py --json
  python3 guard-department-runtime-parity.py --quiet

CORE-06 (rosterModel == "core-v1"): when the build state carries the marker,
a workspaces row also PASSES when its `workspaces.department_group` leads to
a registered department head (``dept-<department_group>``; ``general``
resolves to ``dept-general-task``). A row with no department_group, or one
outside the shipped eleven, is a custom row and still needs its own agent.
The two passes are counted separately ("N by own agent, M by department
head"). With no marker every line of the behaviour below is unchanged.

CANARY R3 (F3, 2026-12-11): the marker is stamped only when the converter
reaches CONSOLIDATED, which a half-converted box never does — so the head
pass stayed off on exactly the boxes consolidation already reshaped, and
live head-covered departments failed parity forever. Retirement evidence
(convert receipt `retired` rows and/or the gateway deletion journal — the
same sources load_retired_ids() already trusts) proves consolidation
happened, so it enables the same head pass. The head must still be a
REGISTERED runtime id; custom rows still need their own agent. No evidence
of either kind -> behaviour unchanged.

EXIT CODES:
  0 — every department (workspaces row) has a matching runtime entry, or
      there were zero departments to check (DB/table absent or empty).
  1 — one or more departments have a board row but NO matching runtime entry
      under any of the 6 slug variants above ("no_specialist_runtime" class).
  2 — mission-control.db has workspaces rows but openclaw.json is missing,
      unreadable, or malformed — cannot verify ANY department (fail-closed).

WF-12 (SUP-1796414607): this guard reads workspaces rows and openclaw.json,
never the departments folder, so the old and the new departments layouts are
read identically.
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

TAG = "[guard-department-runtime-parity]"

EX_OK = 0
EX_MISMATCH = 1
EX_CONFIG_UNREADABLE = 2

# ── STRUCTURAL-ROW IDENTITY ──────────────────────────────────────────────────
# The literal id/slug the Command Center schema reserves for its own FOREIGN KEY
# DEFAULT target. This is the LOAD-BEARING signal, and the reason it is the one
# we key on: `agents.workspace_id TEXT DEFAULT 'default' REFERENCES
# workspaces(id)` and `tasks.workspace_id TEXT DEFAULT 'default' REFERENCES
# workspaces(id)` (blackceo-command-center src/lib/db/schema.ts) make the string
# 'default' part of the schema itself -- a workspaces row with that id MUST
# exist or the very first agent INSERT dies with SQLITE_CONSTRAINT_FOREIGNKEY.
# seed.ts creates exactly that row (`INSERT OR IGNORE INTO workspaces (id, name,
# slug, ...) VALUES ('default', 'General', 'default', ...)`) and documents it as
# "the schema's own DEFAULT target, not a department".
STRUCTURAL_WORKSPACE_ID = "default"

# The sort_order sentinel seed.ts stamps on that same row (50000, vs the
# schema DEFAULT of 1000 every real department carries) is CORROBORATING
# evidence only -- it is reported when present but is deliberately NOT the
# decision key: sort_order is a display-ordering column that any board reorder,
# drag-and-drop, or future seed tweak may legitimately rewrite, whereas the id
# cannot change without breaking the FOREIGN KEY the schema declares.
STRUCTURAL_SORT_ORDER_SENTINEL = 50000

# PRD 1.3 / 1.5: import the SAME shared DB resolver + canonical slug mapper
# every other Skill 32 script uses, so this guard can never see a different
# reality than seed-workspaces.py / materialize-dept-agents.sh do.
_SHARED_UTILS = Path(__file__).resolve().parent.parent.parent / "shared-utils"
sys.path.insert(0, str(_SHARED_UTILS))
try:
    from resolve_db import find_dashboard_db as _shared_find_dashboard_db, is_db_found  # type: ignore
    _HAS_SHARED_RESOLVER = True
except ImportError:
    _HAS_SHARED_RESOLVER = False

try:
    from canonical_slug import canonical_dept_slug  # type: ignore
except ImportError:
    # Inline fallback mirroring seed-workspaces.py's own fallback, so this
    # script still works standalone before shared-utils is on the box.
    def canonical_dept_slug(raw: str) -> str:  # type: ignore
        if not raw or not isinstance(raw, str):
            return ""
        s = raw.strip().lower()
        if s.startswith("dept-"):
            s = s[5:]
        if s.endswith("-dept"):
            s = s[:-5]
        s = s.replace(" ", "-").replace("_", "-")
        s = re.sub(r"-{2,}", "-", s)
        return s.strip("-")


def _detect_oc_root():
    """Mirror materialize-dept-agents.sh platform detection: VPS first, Mac fallback."""
    if os.path.isdir("/data/.openclaw"):
        return "/data/.openclaw"
    home_oc = os.path.join(os.path.expanduser("~"), ".openclaw")
    if os.path.isdir(home_oc):
        return home_oc
    return None


def _resolve_db_path(explicit):
    if explicit:
        return explicit
    if _HAS_SHARED_RESOLVER:
        p = _shared_find_dashboard_db()
        return str(p) if is_db_found(p) else None
    return None


def _resolve_config_path(explicit, oc_root_override):
    if explicit:
        return explicit
    oc_root = oc_root_override or _detect_oc_root()
    return os.path.join(oc_root, "openclaw.json") if oc_root else None


def _slugify(raw):
    """Mirror resolveSpecialistSessionKey's inline slug derivation exactly:
    `.toLowerCase().replace(/\\s+/g, '-').replace(/[^a-z0-9-]/g, '')`
    """
    if not raw:
        return ""
    s = str(raw).lower()
    s = re.sub(r"\s+", "-", s)
    s = re.sub(r"[^a-z0-9-]", "", s)
    return s


# ── CORE-06: the core-v1 roster marker and its department-head map ───────────
# Shipped next to this guard in both the repository and an installed skills
# tree. Read-only: a missing/unreadable table is NOT an error, it just means no
# row can ever pass "by department head" (fail-closed, never a widened hole).
_GROUPS_JSON = Path(__file__).resolve().parent.parent.parent / "23-ai-workforce-blueprint" / "department-groups.json"

# The build state candidate list mirrors materialize-dept-agents.sh /
# department-floor.py: the fs-vs-config workspace resolution both use.
_BUILD_STATE_NAME = ".workforce-build-state.json"
_BUILD_STATE_CANDIDATES = (
    "/data/.openclaw/workspace/" + _BUILD_STATE_NAME,
    "~/.openclaw/workspace/" + _BUILD_STATE_NAME,
)

def read_build_state(explicit=None, config_path=None):
    """The parsed .workforce-build-state.json, or {} when there is none.

    ``explicit`` comes from --state. With no file the caller sees no marker and
    every existing code path behaves exactly as before. Search order: the
    explicit path, then <dirname(config)>/workspace/.workforce-build-state.json
    (so a non-standard OC_ROOT whose config the caller already handed us is
    covered), then the two platform defaults.
    """
    if explicit:
        candidates = (explicit,)
    else:
        from_config = (os.path.join(os.path.dirname(os.path.abspath(config_path)),
                                    "workspace", _BUILD_STATE_NAME)
                       if config_path else None)
        candidates = tuple(c for c in (from_config,) + _BUILD_STATE_CANDIDATES if c)
    for cand in candidates:
        path = os.path.expanduser(cand) if isinstance(cand, str) else cand
        if path and os.path.isfile(path):
            try:
                with open(path) as f:
                    data = json.load(f)
                return data if isinstance(data, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}
    return {}

def is_core_v1(build_state):
    """CORE-06: True only when the build state carries rosterModel == 'core-v1'."""
    return isinstance(build_state, dict) and build_state.get("rosterModel") == "core-v1"

# CANARY C3 (2026-12-10): retired-agent evidence. A specialty the converter
# retired (receipt `retired` rows) or the gateway deleted (state DB
# `agent_deletion_journal`) correctly has NO runtime on a consolidated box.
# The canary box carried no rosterModel marker yet (half-converted), so the
# CORE-06 head pass never fired and this guard failed 42 retired specialties
# as no_specialist_runtime -- demanding materialize re-create exactly the
# agents the journal refuses at boot. Both sources are read-only and
# tolerant: absent/unreadable yields an empty set, never a widened pass
# beyond ids a retirement record actually names.
_RECEIPT_NAME = ".core-company-convert.receipt.json"


def _receipt_candidates(config_path):
    dirs = []
    if config_path:
        dirs.append(os.path.join(os.path.dirname(os.path.abspath(config_path)), "workspace"))
    dirs.extend(("/data/.openclaw/workspace", "~/.openclaw/workspace"))
    seen, out = set(), []
    for d in dirs:
        p = os.path.join(os.path.expanduser(d), _RECEIPT_NAME)
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def load_retired_ids(config_path=None, receipt_path=None):
    """Lowercased agent ids retired per the convert receipt + deletion journal."""
    retired = set()
    candidates = (receipt_path,) if receipt_path else _receipt_candidates(config_path)
    for cand in candidates:
        path = os.path.expanduser(cand) if isinstance(cand, str) else cand
        if path and os.path.isfile(path):
            try:
                data = json.loads(Path(path).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError):
                data = {}
            if isinstance(data, dict):
                for row in data.get("retired") or ():
                    if isinstance(row, dict) and row.get("id"):
                        retired.add(str(row["id"]).strip().lower())
            break
    oc_root = os.path.dirname(os.path.abspath(config_path)) if config_path else _detect_oc_root()
    if oc_root:
        state_db = os.path.join(oc_root, "state", "openclaw.sqlite")
        if os.path.isfile(state_db):
            try:
                con = sqlite3.connect("file:%s?mode=ro" % state_db, uri=True)
                try:
                    for (aid,) in con.execute("SELECT agent_id FROM agent_deletion_journal"):
                        if aid:
                            retired.add(str(aid).strip().lower())
                finally:
                    con.close()
            except sqlite3.Error:
                pass
    return retired

def load_core_head_map(groups_json=None):
    """department -> head agent id for the shipped eleven, or {} when unreadable.

    Keyed on the department id AND on every spelling of its label a Command
    Center row may carry in ``workspaces.department_group`` (raw label and its
    canonical slug), so 'Marketing & Growth', 'Marketing and Growth'-style
    variants and the bare id all resolve to the same head. ``general`` resolves
    to ``dept-general-task`` through the table itself, with the literal
    fallback below covering a table that is missing.
    """
    path = Path(groups_json) if groups_json else _GROUPS_JSON
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    depts = table.get("departments") if isinstance(table, dict) else None
    if not isinstance(depts, dict):
        return {}
    heads = {}
    for dept_id, row in depts.items():
        if not isinstance(row, dict):
            continue
        head = str(row.get("agent") or "dept-%s" % dept_id).strip().lower()
        if not head:
            continue
        heads[str(dept_id).strip().lower()] = head
        label = str(row.get("label") or "").strip()
        if label:
            heads.setdefault(label.lower(), head)
            canon = canonical_dept_slug(label)
            if canon:
                heads.setdefault(canon, head)
        canon_id = canonical_dept_slug(dept_id)
        if canon_id:
            heads.setdefault(canon_id, head)
    heads.setdefault("general", "dept-general-task")
    return heads

def head_agent_for_group(department_group, head_map):
    """The registered head id a ``department_group`` resolves to, or None.

    None means the row is CUSTOM (empty group, or a group outside the shipped
    eleven) and therefore still needs its own agent -- the gate is never
    widened for a client's own department.
    """
    group = str(department_group or "").strip().lower()
    if not group:
        return None
    return head_map.get(group) or head_map.get(canonical_dept_slug(group))

def candidate_variants(workspace_slug, agent_name=None, agent_role=None):
    """Ordered candidate runtime ids for one department, exactly mirroring the
    6 attempts blackceo-command-center's resolveSpecialistSessionKey() tries
    (src/lib/task-dispatcher.ts). Order preserved for readability/debugging;
    the guard treats ANY match as a pass, so order is not itself load-bearing.
    """
    variants = []
    ws = (workspace_slug or "").strip().lower()
    if ws:
        variants.append(f"dept-{ws}")           # Attempt 1  — dept-prefixed
        variants.append(ws)                     # Attempt 1  — bare
        canon = canonical_dept_slug(ws)
        if canon and canon != ws:
            variants.append(f"dept-{canon}")    # Attempt 1b — canonical, dept-prefixed
            variants.append(canon)              # Attempt 1b — canonical, bare

    role_slug = _slugify(agent_role)
    if role_slug:
        variants.append(f"dept-{role_slug}")    # Attempt 2  — from agents.role

    name_slug = _slugify(agent_name)
    if name_slug:
        variants.append(name_slug)              # Attempt 3  — from agents.name (no prefix)

    # De-dup, preserve first-seen order.
    seen = set()
    out = []
    for v in variants:
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def load_agent_ids(config_path):
    """Returns (ok, ids_lowercased_set_or_None, error_message_or_None)."""
    if not config_path or not os.path.isfile(config_path):
        return False, None, f"openclaw.json not found at {config_path!r}"
    try:
        with open(config_path) as f:
            cfg = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        return False, None, f"openclaw.json unreadable/malformed ({config_path}): {e}"

    agents = cfg.get("agents") or {}
    ids = set()

    # agents.entries is the MODERN roster: an object keyed by agent id. Reading
    # only agents.list saw ZERO agents on every entries-mode box, so the guard
    # reported EVERY department as missing its runtime and failed the roll --
    # measured on a client box carrying 100 entries, 66 of them dept-prefixed.
    entries = agents.get("entries")
    if isinstance(entries, dict):
        for key, rec in entries.items():
            if key:
                ids.add(str(key).strip().lower())
            if isinstance(rec, dict) and rec.get("id"):
                ids.add(str(rec["id"]).strip().lower())

    agent_list = agents.get("list") or []
    if not isinstance(agent_list, list):
        if not isinstance(entries, dict):
            return False, None, f"openclaw.json agents.list is not a list ({config_path})"
        agent_list = []
    for a in agent_list:
        if isinstance(a, dict) and a.get("id"):
            ids.add(str(a["id"]).strip().lower())

    if not isinstance(entries, dict) and not agents.get("list"):
        # Neither roster shape present: report the shapes checked, not a bare zero.
        return True, ids, None
    return True, ids, None


def is_structural_default_row(row_id, slug):
    """True when this workspaces row is the schema's own FOREIGN KEY DEFAULT
    target rather than a department.

    See STRUCTURAL_WORKSPACE_ID above for why `id` (with `slug` accepted as the
    equivalent signal, since seed.ts writes both as 'default' and the column is
    UNIQUE) is the robust discriminator and sort_order is not.

    Deliberately NARROW: it matches the one reserved identifier the schema
    itself declares, so a genuine department can never be swallowed by it --
    seed-workspaces.py derives every department slug from departments.json /
    the on-disk department folder name, and 'default' is not a department in
    any floor manifest.
    """
    rid = str(row_id).strip().lower() if row_id is not None else ""
    sl = str(slug).strip().lower() if slug is not None else ""
    return rid == STRUCTURAL_WORKSPACE_ID or sl == STRUCTURAL_WORKSPACE_ID


def load_departments(db_path):
    """
    Returns (found: bool, departments: list[dict], note: str | None,
             excluded: list[dict]).

    found=False   -- mission-control.db itself does not exist (nothing to check).
    found=True, departments=[]  -- DB exists but `workspaces` table is missing/
                                    empty (nothing seeded onto the board yet).
    found=True, departments=[...]  -- one dict per department to reconcile:
        {"id": workspace id, "slug": workspace slug, "name": display name,
         "agents": [{"name": ..., "role": ...}, ...]}  (agents list may be
        empty when the dashboard `agents` table doesn't exist / has no rows
        for this workspace yet -- role/name variants are simply skipped then).
    excluded  -- every workspaces row that is NOT a department, with the reason.
                 Always reported by the caller; never silently dropped.

    STRUCTURAL-ROW EXCLUSION (the false-fail this closes):
      This function previously excluded non-department rows with
      `if has_type and row['type'] in ('main', 'system')`. The Command Center
      `workspaces` table has NO `type` column -- not in src/lib/db/schema.ts and
      not added by any migration (the only ALTER TABLE workspaces migrations add
      user_md, company_id, sort_order, head_agent_id, original_slug, description,
      archived_at, archived_reason). `has_type` was therefore False on every real
      box and the whole exclusion was dead code, so the structural 'default' row
      seed.ts creates to satisfy `agents.workspace_id DEFAULT 'default'`'s
      FOREIGN KEY was counted as a department with no runtime -- failing this
      gate, which run-full-install.sh Phase 6e2 treats as install-blocking, on
      EVERY box on this schema. The dead `type` branch is gone; the structural
      row is excluded by the identifier the schema actually reserves.

    ARCHIVED EXCLUSION: `workspaces.archived_at IS NOT NULL` (migration 095) is
      the soft-archive marker for a department that is off the board. Its runtime
      is legitimately absent, so it is excluded here (schema-tolerantly: DBs
      predating migration 095 have no such column and are unaffected).
    """
    if not db_path or not os.path.isfile(db_path):
        return False, [], f"mission-control.db not found (checked: {db_path or '<none>'})", []

    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        ws_cols = [r[1] for r in conn.execute("PRAGMA table_info(workspaces)")]
        if not ws_cols:
            conn.close()
            return True, [], "workspaces table not found in mission-control.db (nothing seeded yet)", []

        has_archived = "archived_at" in ws_cols
        has_sort_order = "sort_order" in ws_cols
        # CORE-06: the Command Center's ten-department grouping column (present
        # on every current schema; absent on an old DB -> every row is treated
        # as custom, exactly today's behaviour).
        has_group = "department_group" in ws_cols
        select_cols = (["id", "name", "slug"]
                       + (["archived_at"] if has_archived else [])
                       + (["sort_order"] if has_sort_order else [])
                       + (["department_group"] if has_group else []))
        rows = conn.execute(f"SELECT {', '.join(select_cols)} FROM workspaces").fetchall()

        # Schema-tolerant join to the DASHBOARD's `agents` table (NOT openclaw.json
        # agents.list[] -- a same-named but unrelated table) to pick up the
        # per-department Agent row's name/role for variants 5 and 6. Missing
        # table/columns degrades gracefully: those two variants are simply
        # unavailable for departments with no linked agent row yet.
        ag_cols = [r[1] for r in conn.execute("PRAGMA table_info(agents)")]
        agents_by_ws = {}
        if ag_cols and "workspace_id" in ag_cols:
            has_name = "name" in ag_cols
            has_role = "role" in ag_cols
            sel = ["workspace_id"] + (["name"] if has_name else []) + (["role"] if has_role else [])
            if len(sel) > 1:
                for arow in conn.execute(f"SELECT {', '.join(sel)} FROM agents"):
                    ws_id = arow["workspace_id"]
                    if ws_id is None:
                        continue
                    agents_by_ws.setdefault(ws_id, []).append({
                        "name": arow["name"] if has_name else None,
                        "role": arow["role"] if has_role else None,
                    })
        conn.close()
    except sqlite3.Error as e:
        return False, [], f"mission-control.db read error: {e}", []

    departments = []
    excluded = []
    for row in rows:
        ws_id = row["id"]
        slug = row["slug"] or ""
        name = row["name"] or slug or ws_id
        sort_order = row["sort_order"] if has_sort_order else None

        if is_structural_default_row(ws_id, slug):
            detail = ("schema FOREIGN KEY DEFAULT target "
                      "(agents.workspace_id DEFAULT 'default'), created by "
                      "blackceo-command-center src/lib/db/seed.ts -- not a department")
            if sort_order == STRUCTURAL_SORT_ORDER_SENTINEL:
                detail += f"; sort_order sentinel {STRUCTURAL_SORT_ORDER_SENTINEL} confirms it"
            excluded.append({"id": ws_id, "slug": slug, "name": name,
                             "reason": "structural-default-workspace", "detail": detail})
            continue

        archived_at = row["archived_at"] if has_archived else None
        if archived_at is not None and str(archived_at).strip() != "":
            excluded.append({"id": ws_id, "slug": slug, "name": name,
                             "reason": "archived",
                             "detail": f"workspaces.archived_at={archived_at!r} "
                                       f"(soft-archived, off the board)"})
            continue

        departments.append({
            "id": ws_id,
            "slug": slug,
            "name": name,
            "agents": agents_by_ws.get(ws_id, []),
            "department_group": (row["department_group"] if has_group else None),
        })
    return True, departments, None, excluded


def canonical_agent_ids(agent_ids):
    """Canonical dept slug of every registered runtime id (SHR002).

    Variants 1-6 only try ids derived FROM the board slug. A registered agent
    named by an ALIAS of that slug (dept-legal-compliance for the board's
    `legal` row) never matched. Folding the registered ids through the same
    canonical_dept_slug()/ALIAS_MAP the board slug goes through closes every
    present and future alias pair, with no per-department list here.
    """
    return {c for c in (canonical_dept_slug(i) for i in agent_ids) if c}


def check_parity(departments, agent_ids, core_head_map=None, retired_ids=None):
    """Returns (checked_count, mismatches: list[dict]).

    ``core_head_map`` is CORE-06's department -> head id map, and is ONLY
    non-None when the build state says rosterModel == 'core-v1'. In that mode a
    row also passes when its ``department_group`` resolves to a registered
    department head; that outcome is recorded on the department dict as
    ``_match = "department-head:<id>"`` (``"own-agent"`` otherwise), so main()
    can report the two counts separately. With None (no marker -- every box
    today) the returned mismatches and every printed line are unchanged.
    """
    canon_ids = canonical_agent_ids(agent_ids)
    checked = 0
    mismatches = []
    for d in departments:
        checked += 1
        agent_rows = d["agents"] or [{"name": None, "role": None}]
        matched = False
        variants_tried = []
        for a in agent_rows:
            variants = candidate_variants(d["slug"], a.get("name"), a.get("role"))
            variants_tried = variants
            if any(v in agent_ids for v in variants):
                matched = True
                break
        if not matched and canonical_dept_slug(d["slug"]) in canon_ids:
            matched = True  # SHR002: registered id is an alias of the board slug
        if matched:
            d["_match"] = "own-agent"
            continue
        if core_head_map:
            head = head_agent_for_group(d.get("department_group"), core_head_map)
            head_canon = canonical_dept_slug(head) if head else ""
            if head and (head in agent_ids or (head_canon and head_canon in canon_ids)):
                d["_match"] = "department-head:%s" % head
                continue
        if retired_ids:
            # CANARY C3: this row's own slug (dept-prefixed, plus its canonical
            # alias) is retired, so its absence is correct. Role/name variants
            # are deliberately NOT retired evidence -- a retired role-slug
            # agent must never excuse a different live department row.
            ws = str(d["slug"] or "").strip().lower()
            spellings = set()
            for base in (ws, canonical_dept_slug(ws)):
                if base:
                    spellings.add(base)
                    spellings.add("dept-" + base.removeprefix("dept-"))
            if spellings & retired_ids:
                d["_match"] = "retired"
                continue
        d["_match"] = None
        row = {
            "id": d["id"],
            "slug": d["slug"],
            "name": d["name"],
            "variants_tried": variants_tried,
        }
        if core_head_map:
            # CORE-06 mode only: name the grouping the row could not satisfy.
            row["department_group"] = d.get("department_group")
        mismatches.append(row)
    return checked, mismatches


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Per-department runtime reconciliation guard (Skill 32). Verifies "
                    "EVERY department seeded onto the Command Center board (a workspaces "
                    "row in mission-control.db) has a matching runtime entry in "
                    "openclaw.json agents.list[], using the same slug variants "
                    "blackceo-command-center's resolveSpecialistSessionKey() tries.")
    ap.add_argument("--db", help="path to mission-control.db "
                                 "(default: auto-resolve via shared-utils find_dashboard_db())")
    ap.add_argument("--config", help="path to openclaw.json "
                                     "(default: auto-detect OC_ROOT/openclaw.json)")
    ap.add_argument("--oc-root", help="override OC_ROOT for --config auto-detection")
    ap.add_argument("--state", help="path to .workforce-build-state.json "
                                     "(default: /data/.openclaw/workspace/ then ~/.openclaw/workspace/). "
                                     "CORE-06: rosterModel == 'core-v1' enables the department-head pass")
    ap.add_argument("--groups-json", help="path to department-groups.json "
                                          "(default: this guard's sibling 23-ai-workforce-blueprint copy)")
    ap.add_argument("--receipt", help="path to .core-company-convert.receipt.json "
                                      "(default: beside the config's workspace, then platform defaults). "
                                      "CANARY C3: retired ids pass as correct")
    ap.add_argument("--quiet", action="store_true", help="one-line PASS summary instead of the full report")
    ap.add_argument("--json", action="store_true", help="emit a machine-readable report to stdout")
    args = ap.parse_args(argv)

    db_path = _resolve_db_path(args.db)
    config_path = _resolve_config_path(args.config, args.oc_root)

    found_db, departments, db_note, excluded = load_departments(db_path)

    # --json is the contract run-full-install.sh Phase 6e2 parses. Every exit
    # path must emit parseable JSON under it -- a plain-text line here reaches
    # that caller as "<unparseable guard output>".
    core_counts = {}
    def _emit_json(checked, mismatches, note=None):
        payload = {
            "checked": checked,
            "mismatches": mismatches,
            "excluded": excluded,
            "ok": not mismatches,
        }
        if note:
            payload["note"] = note
        payload.update(core_counts)
        print(json.dumps(payload, indent=2))

    if not found_db:
        if args.json:
            _emit_json(0, [], note=db_note)
        else:
            print(f"{TAG} SKIP: {db_note} -- nothing to reconcile yet (not a failure)")
        return EX_OK

    # Report every excluded row BY NAME before any verdict. An excluded row is
    # never folded into the pass count and is never silent -- a reader must be
    # able to see exactly which rows this guard declined to check, and why.
    if excluded and not args.json:
        for x in excluded:
            print(f"{TAG} EXCLUDED (not a department): {x['name']} "
                  f"(id={x['id']!r}, slug={x['slug']!r}) -- {x['reason']}: {x['detail']}")
        # stdout is block-buffered when piped; the verdict below goes to stderr.
        # Flush so the exclusions always read BEFORE the verdict they precede.
        sys.stdout.flush()

    if not departments:
        if args.json:
            _emit_json(0, [], note=db_note or "0 departments seeded onto the board yet")
        else:
            print(f"{TAG} PASS: {db_note or '0 departments seeded onto the board yet'} -- nothing to reconcile")
        return EX_OK

    # CORE-06: the roster marker decides whether a row may pass through its
    # department head.
    build_state = read_build_state(args.state, config_path)
    core_v1 = is_core_v1(build_state)
    core_head_map = load_core_head_map(args.groups_json) if core_v1 else None

    ok, agent_ids, cfg_err = load_agent_ids(config_path)
    if not ok:
        print(f"{TAG} FAIL: {len(departments)} department(s) are seeded on the board but "
              f"openclaw.json could not be read ({cfg_err}) -- cannot verify ANY department's "
              f"runtime.", file=sys.stderr)
        for d in departments:
            print(f"  ! {d['name']}  (slug={d['slug']!r}) -- unverifiable (no readable openclaw.json)",
                  file=sys.stderr)
        return EX_CONFIG_UNREADABLE

    retired_ids = load_retired_ids(config_path, args.receipt)
    # CANARY R3 (F3): no rosterModel marker, but retirement evidence proves
    # consolidation already reshaped this box — enable the same head pass
    # (head must still be registered; see check_parity). Reported honestly
    # as its own roster_model below, never as the stamped marker.
    receipt_head_pass = bool(retired_ids) and core_head_map is None
    if receipt_head_pass:
        core_head_map = load_core_head_map(args.groups_json)
        core_v1 = True
    checked, mismatches = check_parity(departments, agent_ids, core_head_map=core_head_map,
                                       retired_ids=retired_ids)

    by_own = sum(1 for d in departments if d.get("_match") == "own-agent")
    by_head = sum(1 for d in departments
                  if str(d.get("_match") or "").startswith("department-head:"))
    head_rows = [{"department": d["name"],
                  "head": str(d["_match"]).split(":", 1)[1]}
                 for d in departments
                 if str(d.get("_match") or "").startswith("department-head:")]
    if core_v1:
        core_counts.update({
            "roster_model": "consolidation-receipt" if receipt_head_pass else "core-v1",
            "by_own_agent": by_own,
            "by_department_head": by_head,
            "department_head_matches": head_rows,
        })

    if args.json:
        _emit_json(checked, mismatches)
    elif mismatches:
        print(f"{TAG} FAIL: {len(mismatches)}/{checked} department(s) have a board row but NO "
              f"matching OpenClaw runtime entry (no_specialist_runtime class):", file=sys.stderr)
        for m in mismatches:
            tried = ", ".join(m["variants_tried"]) or "(no candidate slug could be derived)"
            group = (f", department {m['department_group']!r}"
                     if core_v1 and "department_group" in m else "")
            print(f"  ! {m['name']}  (workspace slug={m['slug']!r}, id={m['id']!r}{group})",
                  file=sys.stderr)
            print(f"      tried: {tried}", file=sys.stderr)
        print(f"{TAG} Add a dept-<slug> entry to openclaw.json agents.list[] for each department "
              f"above (re-run materialize-dept-agents.sh) before this box is fully wired.",
              file=sys.stderr)
    else:
        if args.quiet:
            print(f"{TAG} PASS ({checked}/{checked})")
        elif core_v1:
            print(f"{TAG} PASS: {checked}/{checked} department(s) covered -- "
                  f"{by_own} by own agent, {by_head} by department head "
                  f"(core-v1 roster)")
        else:
            print(f"{TAG} PASS: {checked}/{checked} department(s) have a matching OpenClaw runtime entry")

    return EX_MISMATCH if mismatches else EX_OK


if __name__ == "__main__":
    sys.exit(main())
