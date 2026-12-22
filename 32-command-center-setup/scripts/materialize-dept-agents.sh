#!/usr/bin/env bash
# materialize-dept-agents.sh — turn workspace department folders into REAL agents.
#
# The bug this fixes (introduced and lived in for weeks):
#   Skill 23 "AI Workforce Blueprint" wrote role-definition.md files into
#   $OC_ROOT/workspace/departments/<slug>/ and flipped the dept's
#   .workforce-build-state.json status to "done" purely based on file
#   presence. The OpenClaw runtime never knew about any of these
#   "departments" — the gateway, dashboard, and Telegram bots all saw a
#   single agent (the default "main").
#
#   Skill 32 INSTALL.md Phase 4 documented "the agent adds an entry to
#   agents.list[]" — but no script in 32-command-center-setup/scripts/
#   actually performed that mutation. It was prose, not code. So every
#   client onboarded under v10.14.12–v10.14.18 ended up with a Telegram
#   celebration claiming N-department, M-role workforce LIVE while the
#   runtime saw exactly one agent.
#
# What this script does:
#   - Auto-detects the OpenClaw root ($OC_ROOT — VPS: /data/.openclaw, Mac: $HOME/.openclaw)
#   - Scans the canonical master-files ZHC departments/ tree, workspaces/command-center/,
#     and legacy workspace/departments/ for dept folders — canonical wins on slug collision
#     (see the "ONE TRUE RULE" comment above DEPT_SCAN_ROOTS for the full priority order)
#   - For each dept, adds (or updates) an entry in openclaw.json's CANONICAL
#     agents.entries{} roster (keyed by agent id), falling back to the legacy
#     agents.list[] array ONLY on a genuinely pre-migration config that already
#     carries it. It NEVER creates agents.list on a config that lacks it: the
#     modern schema is strict and that one key invalidates the whole config
#     ("agents: Unrecognized key: \"list\"").
#   - Atomic write (tmp file + rename); timestamped backup before mutation
#   - Idempotent — re-running adds zero duplicates; updates existing entries
#     in-place if workspace path or pretty name changes
#   - Hard-fails loud if anything goes wrong
#
# All JSON mutation happens in a Python heredoc (Python is on every VPS/Mac).
# Bash quoting on nested JSON was the previous trap — we deliberately avoid jq.
#
# Usage:
#   bash 32-command-center-setup/scripts/materialize-dept-agents.sh
#   bash 32-command-center-setup/scripts/materialize-dept-agents.sh --dry-run
#
# Exit codes:
#   0 — success (zero or more agents added/updated)
#   1 — fatal error (missing openclaw.json, malformed JSON, python missing, etc.)

set -euo pipefail

# ─── Root guard (config writes as the node user, NEVER root) ─────────────────
# This script mutates openclaw.json (agents.list[]). Root writes to that file
# freeze the gateway / leave a root-owned config the node user can no longer
# write (EACCES on client boxes thereafter). Mirrors add-department.sh:87-90 and
# check_root_guard() in 59-anthology-engine/scripts/provision-anthology-client.sh.
if [[ "$(id -u)" == "0" ]]; then
  echo "[materialize-dept-agents] FATAL: refusing to run as root -- config writes must be the node user (root writes freeze the gateway / EACCES on client boxes). Re-run as the node user, e.g. sudo -u node bash materialize-dept-agents.sh ..." >&2
  exit 1
fi

# ─── Platform detection — via the shared resolver (false-negative #3 fix) ─────
# Centralized /data-else-HOME .openclaw detection; identical inline fallback if
# the shared file is absent. See shared-utils/resolve-oc-root.sh.
_OC_ROOT_RESOLVER="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/../../shared-utils/resolve-oc-root.sh"
# shellcheck source=/dev/null
[[ -f "$_OC_ROOT_RESOLVER" ]] && source "$_OC_ROOT_RESOLVER"
if declare -F resolve_oc_root >/dev/null 2>&1; then
  if _oc_root_resolved="$(resolve_oc_root)"; then
    OC_ROOT="$_oc_root_resolved"
  else
    echo "[materialize-dept-agents] FATAL: no OpenClaw root found at /data/.openclaw or \$HOME/.openclaw" >&2
    exit 1
  fi
elif [[ -d /data/.openclaw ]]; then
  OC_ROOT="/data/.openclaw"
elif [[ -d "$HOME/.openclaw" ]]; then
  OC_ROOT="$HOME/.openclaw"
else
  echo "[materialize-dept-agents] FATAL: no OpenClaw root found at /data/.openclaw or \$HOME/.openclaw" >&2
  exit 1
fi

CONFIG_FILE="$OC_ROOT/openclaw.json"
BACKUP_DIR="$OC_ROOT/backups"

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
fi

if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "[materialize-dept-agents] FATAL: openclaw.json not found at $CONFIG_FILE" >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "[materialize-dept-agents] FATAL: python3 not on PATH — required for JSON mutation" >&2
  exit 1
fi

# ─── INTERVIEW-COMPLETE PRECONDITION (binding) ────────────────────────────────
# Do NOT materialize department agents into agents.list[] before the owner's AI
# Workforce interview is COMPLETE. Materializing a default/empty department floor
# pre-interview is exactly the "rogue/default board" failure. REPORT and exit 0
# (not an error) so callers/crons see "interview not completed yet", not a crash.
# --dry-run is exempt (it mutates nothing and is used for inspection).
# Same resolution as run-full-install.sh: the workspace that ACTUALLY holds the
# file wins over the one openclaw.json configures (resolve-oc-root.sh is
# already sourced above).
if declare -F resolve_build_state_workspace >/dev/null 2>&1 \
   && _MATERIALIZE_WS="$(resolve_build_state_workspace)"; then
  _MATERIALIZE_STATE_FILE="$_MATERIALIZE_WS/.workforce-build-state.json"
else
  _MATERIALIZE_STATE_FILE="$OC_ROOT/workspace/.workforce-build-state.json"
fi
if [[ $DRY_RUN -eq 0 ]]; then
  if [[ ! -f "$_MATERIALIZE_STATE_FILE" ]] || \
     [[ "$(python3 -c "import json,sys; sys.stdout.write('true' if json.load(open('$_MATERIALIZE_STATE_FILE')).get('interviewComplete') is True else 'false')" 2>/dev/null || echo false)" != "true" ]]; then
    echo "[materialize-dept-agents] INTERVIEW_NOT_COMPLETE: AI Workforce interview not completed yet (interviewComplete != true in $_MATERIALIZE_STATE_FILE) — refusing to materialize department agents. No config mutation performed." >&2
    exit 0
  fi
fi

# ─── Resolve THIS box's own company slug (multi-company glob hazard fix) ─────
# Root 1 below (the canonical master-files ZHC tree) used to glob EVERY
# company subdirectory under zero-human-company/ — "for _company_dir in
# "$_mf_root"/*/" — with no scoping at all. On an operator/demo box that hosts
# more than one client's ZHC build side by side, that registered ALL of their
# departments into THIS box's single openclaw.json agents.list[], not just the
# box's own. Resolve the box's own company slug the SAME way
# run-full-install.sh / seed-workspaces.py / sync-departments-from-build-state.py
# already do — an explicit $COMPANY_SLUG override, else
# .workforce-build-state.json's companySlug (falling back to the legacy
# clientSlug alias) — and scope root 1 to ONLY that company's directory. When
# no slug can be resolved (older build-state, or a genuinely un-branded box),
# fall back to the old glob-all behavior with a loud warning so a real
# multi-company leak is at least visible in the log, not silent.
_MATERIALIZE_COMPANY_SLUG="${COMPANY_SLUG:-}"
if [[ -z "$_MATERIALIZE_COMPANY_SLUG" && -f "$_MATERIALIZE_STATE_FILE" ]]; then
  _MATERIALIZE_COMPANY_SLUG="$(python3 -c "
import json, sys
try:
    d = json.load(open('$_MATERIALIZE_STATE_FILE'))
except (OSError, json.JSONDecodeError):
    sys.exit(0)
slug = (d.get('companySlug') or d.get('clientSlug') or '').strip()
sys.stdout.write(slug)
" 2>/dev/null || true)"
fi
if [[ -n "$_MATERIALIZE_COMPANY_SLUG" ]]; then
  echo "[materialize-dept-agents] scoping the canonical ZHC dept scan to this box's own company: $_MATERIALIZE_COMPANY_SLUG"
else
  echo "[materialize-dept-agents] WARN: could not resolve this box's own company slug (no \$COMPANY_SLUG, no companySlug/clientSlug in $_MATERIALIZE_STATE_FILE) — falling back to scanning EVERY company directory under the canonical ZHC roots. On a box that hosts more than one client's build, this can register a FOREIGN client's departments into this box's agents.list[]. Set COMPANY_SLUG to fix." >&2
fi

# ─── Backup the config first (mirror Skill 32 INSTALL.md Phase 4.1) ──────────
if [[ $DRY_RUN -eq 0 ]]; then
  mkdir -p "$BACKUP_DIR"
  BACKUP_FILE="$BACKUP_DIR/openclaw-backup-$(date -u +%Y%m%dT%H%M%SZ)-pre-materialize.json"
  cp "$CONFIG_FILE" "$BACKUP_FILE"
  echo "[materialize-dept-agents] backed up config → $BACKUP_FILE"
fi

# ─── Discover dept folders ───────────────────────────────────────────────────
# ONE TRUE RULE: DEPT_SCAN_ROOTS is ordered MOST-AUTHORITATIVE FIRST. The
# Python scanner below dedups with discovered.setdefault(slug, path) — i.e.
# FIRST DISCOVERY WINS — so whichever root is listed first for a given slug
# is the one that "shadows" every later root that happens to produce the
# same slug. Keep this list ordered from most-authoritative (canonical build
# output) down to least (legacy/deprecated paths), or a stale legacy folder
# will silently shadow the real one.
#
#   1. <openclaw-master-files>/zero-human-company/<company>/departments/<dept-slug>/
#      Canonical Skill 23 output path (v9.6.0+, PRD 1.9) — MOST AUTHORITATIVE.
#      build-workforce.py (resolve_company_paths) writes ALL new departments
#      here, NOT into $OC_ROOT. Glob-expanded for every company slug found on
#      disk. Scanned FIRST so it wins any slug collision.
#      Mac: ~/Downloads/openclaw-master-files/zero-human-company/
#      VPS: /data/openclaw-master-files/zero-human-company/
#
#   2. $OC_ROOT/workspaces/command-center/<dept-slug>/
#      Skill 32 alt path (per INSTALL.md Phase 3). Wins over (3) when both
#      contain the same slug; loses to (1).
#
#   3. $OC_ROOT/workspace/departments/<dept-slug>/
#      Legacy Skill 23 path (pre-v9.6.0). Still present on some installs but
#      DEPRECATED — scanned LAST so it never shadows (1) or (2) for the same
#      slug.
#
# PATH-MISMATCH FIX (v14.22.3): an earlier version only scanned roots (2) and
# (3), which live under $OC_ROOT. build-workforce.py writes to root (1), a
# completely separate tree. This caused materialize-dept-agents.sh to find
# ZERO department folders and register ZERO agents even after a successful
# build — every client onboarded under v9.6.0–v14.22.2 was silently broken.
#
# DEDUP-PRIORITY FIX (P2-4): an earlier version scanned the legacy root (3)
# FIRST and the canonical root (1) LAST while using first-wins setdefault()
# semantics in the Python scanner. That meant a stale leftover folder under
# the legacy path could silently shadow the current, correct build output
# for the same slug — exactly backwards from the intent. Roots are now
# built most-authoritative-first so first-wins setdefault() actually picks
# the canonical copy.
DEPT_SCAN_ROOTS=()

# Root 0: the build state's own companyRoot -- the build knows where it wrote
# (build-workforce.py resolve_company_paths records it). Covers layouts the
# fixed roots below do not, e.g. <workspace>/zero-human-company on a Contabo
# /home/node box. Skipped when it names a different company than the slug.
if [[ -f "$_MATERIALIZE_STATE_FILE" ]]; then
  _state_company_root="$(python3 -c '
import json, os, sys
try:
    r = json.load(open(sys.argv[1])).get("companyRoot") or ""
except (OSError, ValueError, AttributeError):
    r = ""
sys.stdout.write(r if isinstance(r, str) and os.path.isabs(r) else "")
' "$_MATERIALIZE_STATE_FILE" 2>/dev/null || true)"
  if [[ -n "$_state_company_root" && -d "$_state_company_root/departments" ]] && \
     [[ -z "$_MATERIALIZE_COMPANY_SLUG" || "$(basename "$_state_company_root")" == "$_MATERIALIZE_COMPANY_SLUG" ]]; then
    DEPT_SCAN_ROOTS+=("$_state_company_root/departments")
    echo "[materialize-dept-agents] including build-state companyRoot dept path: $_state_company_root/departments"
  fi
fi

# Expand the canonical master-files ZHC tree (root 1) FIRST — it is the most
# authoritative source and must win any slug collision under setdefault().
# Scoped to THIS BOX'S OWN company (_MATERIALIZE_COMPANY_SLUG, resolved
# above) when known — pushing only that company's departments/ subdir into
# DEPT_SCAN_ROOTS. Falls back to iterating every company directory ONLY when
# the box's own slug could not be resolved (already warned above).
for _mf_root in \
    "$HOME/Downloads/openclaw-master-files/zero-human-company" \
    "/data/openclaw-master-files/zero-human-company" \
    "$OC_ROOT/workspace/zero-human-company"; do
  [[ -d "$_mf_root" ]] || continue
  if [[ -n "$_MATERIALIZE_COMPANY_SLUG" ]]; then
    _dept_d="$_mf_root/$_MATERIALIZE_COMPANY_SLUG/departments"
    if [[ -d "$_dept_d" ]]; then
      DEPT_SCAN_ROOTS+=("$_dept_d")
      echo "[materialize-dept-agents] including ZHC dept path: $_dept_d"
    fi
    continue
  fi
  for _company_dir in "$_mf_root"/*/; do
    [[ -d "$_company_dir" ]] || continue
    _dept_d="${_company_dir%/}/departments"
    if [[ -d "$_dept_d" ]]; then
      DEPT_SCAN_ROOTS+=("$_dept_d")
      echo "[materialize-dept-agents] including ZHC dept path: $_dept_d"
    fi
  done
done

# Then the Skill 32 alt path (root 2), then the legacy Skill 23 path (root 3)
# LAST — least authoritative, scanned last so it can never shadow (1) or (2).
DEPT_SCAN_ROOTS+=(
  "$OC_ROOT/workspaces/command-center"
  "$OC_ROOT/workspace/departments"
)

# ─── Run the mutation in Python (no bash JSON acrobatics) ────────────────────
export OC_CONFIG_FILE="$CONFIG_FILE"
export OC_ROOT_PATH="$OC_ROOT"
export OC_DRY_RUN="$DRY_RUN"
# U-24 repair: DEPT_SCAN_ROOTS is a real bash array whose members may contain
# spaces (the swarm drive itself is "/Volumes/mac mini m4/..."). Join on
# newlines, not spaces, so a spaced HOME does not split one root into many.
export OC_DEPT_ROOTS
OC_DEPT_ROOTS="$(printf '%s\n' "${DEPT_SCAN_ROOTS[@]}")"
# The Command Center DB, resolved ONCE by the shared resolver
# (shared-utils/resolve_db.py: env/.env.local first, 0-byte decoys skipped,
# layout candidates only with a `workspaces` table). Empty when unresolvable;
# both Python blocks below then fall back to their own candidate lists.
_RESOLVE_DB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../shared-utils/resolve_db.py"
OC_CC_DB=""
[[ -f "$_RESOLVE_DB" ]] && OC_CC_DB="$(python3 "$_RESOLVE_DB" --path 2>/dev/null || true)"
export OC_CC_DB
# The workforce state lock (BU-75 change 2): openclaw.json is shared state — other
# workforce writers mutate it — so the read-modify-write below runs under
# workforce_state.lock(CONFIG_FILE). Resolve the module from this skill's sibling
# (repo / installed skills tree) and REFUSE to write unlocked if it is absent.
OC_WORKFORCE_STATE_PY=""
for _ws_cand in \
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../23-ai-workforce-blueprint/scripts/workforce_state.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/workforce_state.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/workforce_state.py"; do
  if [[ -f "$_ws_cand" ]]; then
    OC_WORKFORCE_STATE_PY="$_ws_cand"
    break
  fi
done
if [[ -z "$OC_WORKFORCE_STATE_PY" ]]; then
  echo "[materialize-dept-agents] FATAL: workforce_state.py not found (looked in this skill's sibling 23-ai-workforce-blueprint, \$HOME/.openclaw/skills and /data/.openclaw/skills) — refusing to rewrite openclaw.json without the shared state lock." >&2
  exit 1
fi
export OC_WORKFORCE_STATE_PY
unset _ws_cand
# CORE-06: the build state and CORE-04's roster module. Both are read ONLY when
# the state carries the marker rosterModel == "core-v1"; with no marker the
# mutation below is byte-for-byte today's behaviour.
export OC_BUILD_STATE_FILE="$_MATERIALIZE_STATE_FILE"
OC_CORE_ROSTER_PY=""
for _cr_cand in \
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../23-ai-workforce-blueprint/scripts/core_roster.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/core_roster.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/core_roster.py"; do
  if [[ -f "$_cr_cand" ]]; then
    OC_CORE_ROSTER_PY="$_cr_cand"
    break
  fi
done
export OC_CORE_ROSTER_PY
unset _cr_cand
# Fable Dec 21 unit J (E1 file): Skill 23's one alias map. Its junk_names are
# skipped on every path so a folder called departments/company/memory never
# becomes a dept-<name> agent. Resolved beside core_roster.py; the Python
# below falls back to the plan's exact list until the file ships.
OC_DEPT_ALIASES_JSON=""
for _da_cand in \
    "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../23-ai-workforce-blueprint/department-aliases.json" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/department-aliases.json" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/department-aliases.json"; do
  if [[ -f "$_da_cand" ]]; then
    OC_DEPT_ALIASES_JSON="$_da_cand"
    break
  fi
done
export OC_DEPT_ALIASES_JSON
unset _da_cand
# WS3/m1: the converter's receipt. An id it lists as retired is never
# registered again from a department folder still on disk -- not while the
# heads are being added, not in the window between head registration and the
# marker reaching `retired`, never. Read tolerantly: an absent or unreadable
# receipt must not change today's behaviour. Candidate paths, one per line:
# the canonical <root>/workspace one the converter writes, plus a receipt
# beside the build state when that state lives in a different workspace.
OC_RECEIPT_FILE=""
for _rc_cand in \
    "$OC_ROOT/workspace/.core-company-convert.receipt.json" \
    "$(dirname "$_MATERIALIZE_STATE_FILE")/.core-company-convert.receipt.json"; do
  if [[ -f "$_rc_cand" ]]; then
    OC_RECEIPT_FILE="$_rc_cand"
    break
  fi
done
[[ -n "$OC_RECEIPT_FILE" ]] || OC_RECEIPT_FILE="$OC_ROOT/workspace/.core-company-convert.receipt.json"
export OC_RECEIPT_FILE
unset _rc_cand
# CANARY C3 (2026-12-10): the gateway deletion journal. An id the journal
# marks deleted is refused by the gateway at boot ("agent database is
# unavailable while agent dept-x is deleted"), so this script must never
# register it -- even when a stale config copy put it back in the live
# roster, and even when no convert receipt exists. Read-only; an absent
# or unreadable journal (pre-2026.12 builds) changes nothing.
export OC_STATE_DB_FILE="$OC_ROOT/state/openclaw.sqlite"

_MUTATE_ATTEMPT=0
RC=0
while :; do
  _MUTATE_ATTEMPT=$((_MUTATE_ATTEMPT + 1))
  RC=0
  python3 <<'PYEOF' || RC=$?
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path

CONFIG_FILE = os.environ["OC_CONFIG_FILE"]
OC_ROOT = os.environ["OC_ROOT_PATH"]
DRY_RUN = os.environ.get("OC_DRY_RUN", "0") == "1"
DEPT_ROOTS = os.environ["OC_DEPT_ROOTS"].splitlines()
SCRIPTS_DIR = os.environ.get("OC_SCRIPTS_DIR", "")

# Shared state lock (BU-75 change 2). Loaded by path: this script lives in Skill
# 32 while workforce_state.py is Skill 23's, and both are installed side by side.
_ws_spec = importlib.util.spec_from_file_location(
    "workforce_state_for_materialize", os.environ["OC_WORKFORCE_STATE_PY"])
workforce_state = importlib.util.module_from_spec(_ws_spec)
_ws_spec.loader.exec_module(workforce_state)

# Exit code that means "another writer changed openclaw.json; run me again".
RESTART_RC = 75

# STRIP A DEPT AFFIX, nothing else.
#
# A department FOLDER can be named "<name>-dept" (the same key-vs-folder shape
# that produced "-dept" slugs in phase 6c). This block keys the registry on
# f"dept-{slug}", so that folder became "dept-app-development-dept" -- 22 such
# rows on a client box, none of which the parity guard could match to its
# workspace.
#
# Deliberately NOT canonical_dept_slug(): every OTHER normalisation (case,
# spaces, "&", collision detection) is already done downstream where the
# entries key is built, and doing it here instead drops folders that step
# knows how to rescue. Affix only.
def _strip_dept_affix(raw):
    t = (raw or "").strip()
    if t.lower().startswith("dept-"):
        t = t[5:]
    if t.lower().endswith("-dept"):
        t = t[:-5]
    return t.strip("-") or (raw or "")

# FIX-A6 (order A6): every department head is "Head Of <Department>" (capital
# O) on EVERY box. The core-v1 path already gets that name from core_roster;
# the non-converted path below now ships the same spelling instead of the old
# C-suite titles, so an unconverted box never sits on "Chief Marketing
# Officer" / "Head of Web Development" while a converted one says "Head Of".
# TEN_LABELS is the ten-department table (department-groups.json labels);
# SPECIALTY_HOME maps each shipped specialty slug to its ten id, so a folder
# still named for a specialty gets its head's title. A slug in neither map is
# a client-custom department: "Head Of <Titlecase>" -- its own name as the
# label, never a shipped department's.
TEN_LABELS = {
    "creative-media":       "Creative & Media",
    "customer-success":     "Customer Success",
    "finance-legal":        "Finance & Legal",
    "general":              "General",
    "leadership-planning":  "Leadership & Planning",
    "marketing-growth":     "Marketing & Growth",
    "operations-delivery":  "Operations & Delivery",
    "personal-assistance":  "Personal Assistance",
    "quality-reliability":  "Quality & Reliability",
    "sales-partnerships":   "Sales & Partnerships",
    "technology-automation": "Technology & Automation",
}
SPECIALTY_HOME = {
    "graphics": "creative-media", "video": "creative-media",
    "audio": "creative-media", "presentations": "creative-media",
    "podcast": "creative-media",
    "customer-support": "customer-success",
    "account-management": "customer-success",
    "billing-finance": "finance-legal", "billing": "finance-legal",
    "legal": "finance-legal", "legal-compliance": "finance-legal",
    "general-task": "general",
    "research": "leadership-planning",
    "project-architecture-office": "leadership-planning",
    "master-orchestrator": "leadership-planning",
    "marketing": "marketing-growth", "communications": "marketing-growth",
    "social-media": "marketing-growth", "paid-advertisement": "marketing-growth",
    "scheduling-dispatch": "operations-delivery",
    "logistics-fulfillment": "operations-delivery",
    "personal-assistant": "personal-assistance",
    "openclaw-maintenance": "quality-reliability", "bugs": "quality-reliability",
    "healer": "quality-reliability", "quality-control": "quality-reliability",
    "sales": "sales-partnerships",
    "web-development": "technology-automation", "funnels": "technology-automation",
    "app-development": "technology-automation", "crm": "technology-automation",
    "engineering": "technology-automation",
}
# The titles earlier releases of THIS script wrote for these folders. A name
# in this set is still a shipped default (ours), so the A16 guard below may
# refresh it to today's "Head Of ..." title. Anything else is the client's.
SHIPPED_TITLES = {
    "Chief Marketing Officer", "Chief Revenue Officer",
    "Chief Financial Officer", "Director of Customer Success",
    "Head of Web Development", "Head of App Development",
    "Creative Director — Graphics", "Creative Director — Video",
    "Creative Director — Audio", "Director of Research",
    "Director of Communications", "Head of CRM",
    "OpenClaw Maintenance Lead", "General Counsel",
    "Head of Social Media", "Head of Paid Advertising",
    "Head of Software Development / Engineering",
    "CEO / Master Orchestrator", "Master Orchestrator (CEO Agent)",
}

# Slugs main shipped with a PRETTY_NAMES table title. For these slugs main
# never wrote the bare titlecase, so a bare titlecase there (e.g. "Sales")
# is the client's and is kept. For every other slug main DID ship the bare
# titlecase (e.g. "Branding", "Vertical Pack"), so that form is ours and
# refreshes to today's "Head Of ..." title.
OLD_PRETTY_SLUGS = {
    "marketing", "sales", "billing-finance", "customer-support",
    "web-development", "app-development", "graphics", "video", "audio",
    "research", "communications", "crm", "openclaw-maintenance",
    "legal-compliance", "social-media", "paid-advertising",
    "master-orchestrator", "engineering",
}

# Slugs we deliberately skip — these aren't agent-worthy folders.
SKIP_SLUGS = {
    ".git", ".cache", ".workforce-build-state.json",
    "templates", "shared", "_archive", "node_modules",
}

# Fable Dec 21 unit J (J1): folder names that are NOT departments (a parsed
# heading, a data dir, a count file). Read from Skill 23's one alias map
# (department-aliases.json, unit E) and skipped on every path -- legacy and
# core-v1 alike -- so `departments/company` never becomes dept-company.
# Fallback is the plan's exact list when the file is absent (E not merged yet).
_JUNK_FALLBACK = (
    "departments", "company", "total-departments", "total-roles",
    "memory", "identity-archive", "no-custom-teams", "runs",
)

_ALIASES_DOC = {}
_aliases_path = os.environ.get("OC_DEPT_ALIASES_JSON", "")
if _aliases_path and os.path.isfile(_aliases_path):
    try:
        _ALIASES_DOC = json.load(open(_aliases_path, encoding="utf-8"))
    except (OSError, ValueError):
        _ALIASES_DOC = {}
if not isinstance(_ALIASES_DOC, dict):
    _ALIASES_DOC = {}

def _load_junk_names():
    names = _ALIASES_DOC.get("junk_names")
    if isinstance(names, list) and names:
        return {str(n).strip().lower() for n in names if str(n).strip()}
    return {n.lower() for n in _JUNK_FALLBACK}

JUNK_NAMES = _load_junk_names()
_JUNK_ID_PATTERNS = tuple(
    _ALIASES_DOC.get("junk_id_patterns") or
    ("-bak(-|$)", "-backup(-|$)", "-copy(-|$)", "-old$", "-v[0-9]+$", "[0-9]{8}"))
_OURS_PREFIXES = tuple(
    str(p).lower() for p in (_ALIASES_DOC.get("strip_prefixes") or
                             ("dept-", "cc-", "healer-", "brainstorming-buddy-")))
_OURS_STANDARD = frozenset({
    "main", "dept-ceo", "dept-rescue-rangers", "remote-rescue",
    "dept-presentations", "dept-podcast", "dept-master-orchestrator",
})

# Fable Dec 21 unit J (J2): refuse an id that is ours-old or junk on a core-v1
# box. Call E's core_roster.resolve_ours when it is shipped; until then the
# same rule (PLAN E2) is applied from the one alias map and department table.
def _ours_kind(agent_id):
    mod = CORE_ROSTER_MOD
    fn = getattr(mod, "resolve_ours", None) if mod is not None else None
    raw = str(agent_id or "").strip().lower()
    if not raw:
        return None, None
    # Peel stacked affixes (dept-healer-x, cc-dept-x), a -dept suffix and a
    # trailing number once; the same normalised name feeds the local rule and
    # E's resolve_ours (which strips ONE prefix, so dept-healer-x needs this).
    name = raw
    for _i in range(4):
        for p in _OURS_PREFIXES:
            if name.startswith(p):
                name = name[len(p):]
                break
        else:
            break
    if name.endswith("-dept"):
        name = name[:-5]
    name = re.sub(r"-\d+$", "", name).strip("-")
    if callable(fn):
        seen = []
        for cand in (raw, _strip_dept_affix(raw).lower(), name):
            if cand and cand not in seen:
                seen.append(cand)
        for cand in seen:
            try:
                info = fn(cand) or {}
            except Exception:
                info = {}
            if isinstance(info, dict) and info.get("kind"):
                return info.get("kind"), info.get("group")
        return None, None
    for pat in _JUNK_ID_PATTERNS:
        if re.search(pat, raw):
            return "junk", None
    if not name or name in JUNK_NAMES:
        return "junk", None
    table = {}
    if mod is not None and hasattr(mod, "department_table"):
        try:
            table = mod.department_table()
        except Exception:
            table = {}
    standard = set(_OURS_STANDARD)
    for did, row in (table.get("departments") or {}).items():
        standard.add("dept-%s" % str(did).lower())
        if isinstance(row, dict) and row.get("agent"):
            standard.add(str(row["agent"]).lower())
    if raw in standard or name in standard or ("dept-%s" % name) in standard:
        return "standard", None
    detail = None
    if mod is not None and hasattr(mod, "department_for_specialty"):
        try:
            detail = mod.department_for_specialty(name, table)
        except Exception:
            detail = None
    if detail:
        return "old", detail[0]
    aliases = {str(k).lower(): str(v).lower()
               for k, v in (table.get("aliases") or {}).items()}
    if name in aliases:
        return "old", aliases[name]
    return None, None

# Kept specialists carry their OWN label under their group, never the head's
# "Head Of <group>" (presentations + podcast + the head were three agents on
# one name). Same strings as core_roster.KEPT_LABELS.
KEPT_LABELS = {
    "presentations": "Presentations Specialist (Creative & Media)",
    "podcast": "Podcast Specialist (Creative & Media)",
    "master-orchestrator": "Master Orchestrator Desk (Leadership & Planning)",
}
# True when the owner's channel is bound to (or only defaults to)
# dept-master-orchestrator: then that agent IS the CEO. Set after config load.
CEO_IS_MASTER_ORCHESTRATOR = False


def pretty_name(slug: str) -> str:
    # FIX-A6: "Head Of <Department>" for the ten departments, General, and
    # any shipped specialty folder (its head's department). Client-custom
    # folders keep their own words as the label.
    # Trevor D1 correction: the CEO department has NO "Head Of" prefix --
    # department and head are both exactly "CEO / Master Orchestrator".
    # (This is also the D2 duplicate source: master-orchestrator maps home
    # to leadership-planning, so it used to get "Head Of Leadership &
    # Planning", the same name as dept-leadership-planning itself.)
    if slug in ("ceo", "dept-ceo") or (slug == "master-orchestrator" and CEO_IS_MASTER_ORCHESTRATOR):
        return "CEO / Master Orchestrator"
    if slug in KEPT_LABELS:
        return KEPT_LABELS[slug]
    home = SPECIALTY_HOME.get(slug, slug)
    if home in TEN_LABELS:
        return "Head Of " + TEN_LABELS[home]
    return "Head Of " + slug.replace("-", " ").title()


def name_is_ours(slug: str, current) -> bool:
    """True only when <current> is empty/absent or a title THIS script shipped.

    FIX-A16: the guard runs on every box. A name the client set (the audit
    found "Tom") is never overwritten; only an absent name is created and a
    shipped default (today's title or an old C-suite title in SHIPPED_TITLES)
    may move forward to today's title. The bare titlecase splits by slug:
    for slugs outside OLD_PRETTY_SLUGS, main shipped that titlecase (e.g.
    "Branding"), so it is ours and refreshes; for slugs inside OLD_PRETTY_SLUGS,
    main shipped a table title instead (e.g. "Sales" for sales shipped
    "Chief Revenue Officer"), so a bare titlecase there is the client's
    and is kept.
    """
    cur = ("" if current is None else str(current)).strip()
    if not cur:
        return True
    return (cur == pretty_name(slug) or cur in SHIPPED_TITLES
            or (slug not in OLD_PRETTY_SLUGS
                and cur == slug.replace("-", " ").title()))

def is_valid_dept_dir(p: Path) -> bool:
    if not p.is_dir():
        return False
    name = p.name
    if name.startswith(".") or name.startswith("_"):
        return False
    if name in SKIP_SLUGS or name.lower() in JUNK_NAMES \
            or _strip_dept_affix(name).lower() in JUNK_NAMES:
        return False
    if name in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan"):
        return False
    return True

# ─── Discover dept slugs (dedup, most-authoritative root wins) ─────────────
# ONE TRUE RULE: DEPT_ROOTS (built in bash above) is ordered
# most-authoritative first. setdefault() below is FIRST-WINS, so for any
# slug that shows up under more than one root, whichever root we reach
# first — canonical master-files ZHC build output, then the command-center
# workspace root, then the legacy workspace/departments root last — is the
# one that sticks. Do not reorder DEPT_ROOTS without keeping this rule true.
def _live_workspace_slugs():
    """Canonical slugs of workspaces that are on the board, or None if unknown.

    None means "could not determine" -- the caller then writes every discovered
    department, i.e. exactly the pre-v25.1.69 behaviour. Never fail closed here:
    a missing DB must not silently empty a client's runtime roster.
    """
    import sqlite3
    for cand in (os.environ.get("OC_CC_DB"),
                 os.environ.get("DASHBOARD_DB_PATH"), os.environ.get("DATABASE_PATH"),
                 "/data/projects/command-center/mission-control.db",
                 "~/projects/command-center/mission-control.db"):
        cand = os.path.expanduser(cand.strip()) if cand else ""
        if not cand or not os.path.isfile(cand) or os.path.getsize(cand) == 0:
            continue
        try:
            con = sqlite3.connect(cand)
            cols = [r[1] for r in con.execute("PRAGMA table_info(workspaces)")]
            if not cols:
                con.close()
                continue
            where = " WHERE archived_at IS NULL" if "archived_at" in cols else ""
            rows = con.execute("SELECT slug, id FROM workspaces" + where).fetchall()
            con.close()
        except sqlite3.Error:
            continue
        out = set()
        for slug, wid in rows:
            for v in (slug, wid):
                c = _strip_dept_affix(v).lower() if isinstance(v, str) else ""
                if c:
                    out.add(c)
        return out or None
    return None


discovered = {}  # slug → absolute workspace path
for root in DEPT_ROOTS:
    rp = Path(root)
    if not rp.is_dir():
        continue
    for child in sorted(rp.iterdir()):
        if not is_valid_dept_dir(child):
            continue
        # Canonical slug, never the raw folder name: a "<name>-dept" folder
        # must not become the agent id "dept-<name>-dept".
        discovered.setdefault(_strip_dept_affix(child.name), str(child.resolve()))

if not discovered:
    print(f"[materialize-dept-agents] WARN: no department folders found under {DEPT_ROOTS} — nothing to materialize")
    print("added 0 agents, updated 0 agents, total in roster: <unchanged>")
    sys.exit(0)

# ─── Load openclaw.json ─────────────────────────────────────────────────────
# The exact bytes are kept: the write below re-reads the file INSIDE the state
# lock and compares against this snapshot, so a concurrent writer's change is
# never overwritten with this run's stale roster (BU-75 change 2).
try:
    with open(CONFIG_FILE, "rb") as f:
        FIRST_READ_BYTES = f.read()
    cfg = json.loads(FIRST_READ_BYTES.decode("utf-8"))
except json.JSONDecodeError as e:
    print(f"[materialize-dept-agents] FATAL: openclaw.json is malformed JSON: {e}", file=sys.stderr)
    sys.exit(1)

def _ceo_is_master_orchestrator(config):
    """Mirror of core_roster.resolve_ceo_id, answering one question: is the
    agent the owner's channel reaches dept-master-orchestrator?"""
    agents = config.get("agents") if isinstance(config.get("agents"), dict) else {}
    ents = agents.get("entries") if isinstance(agents.get("entries"), dict) else {}
    ids = set(ents) | {r.get("id") for r in (agents.get("list") or []) if isinstance(r, dict)}
    ranked = []
    for i, b in enumerate(config.get("bindings") or []):
        m = b.get("match") if isinstance(b, dict) and isinstance(b.get("match"), dict) else None
        if m is None or m.get("peer"):
            continue
        ranked.append((0 if str(m.get("channel") or "").lower() == "telegram" else 1, i, b.get("agentId")))
    for _r, _i, aid in sorted(ranked, key=lambda x: (x[0], x[1])):
        if aid in ids and (aid in ("main", "dept-master-orchestrator", "dept-ceo") or not str(aid).startswith("dept-")):
            return aid == "dept-master-orchestrator"
    if "main" in ids:
        return False
    return "dept-master-orchestrator" in ids


CEO_IS_MASTER_ORCHESTRATOR = _ceo_is_master_orchestrator(cfg)

# ─── Resolve the roster shape: agents.entries (canonical) vs agents.list ────
# THE BUG THIS FIXES (2026-09-04): this block used to create
# cfg["agents"]["list"] UNCONDITIONALLY. A schema-valid modern OpenClaw config
# CANNOT CONTAIN agents.list -- AgentsSchema is .strict() with exactly
# {ownership, defaults, entries} -- so that single key invalidates the whole
# config:
#     x openclaw.json:2 - agents: Unrecognized key: "list"
# On a migrated box (agents.entries) every routine `update-skills.sh` run
# therefore INVALIDATED the client's config: the gateway could no longer reload,
# and the remedy the validator prints (`openclaw doctor --fix`) has been
# observed on this fleet to restore an older last-known-good and silently DROP
# departments. Reproduced end-to-end on 2026-09-04: a modern fixture validated
# rc=0 before this script and rc=1 (`Unrecognized key: "list"`) after it.
#
# The rules below were each verified against openclaw 2026.9.1's own zod schema
# (dist/zod-schema-*.js) AND with `openclaw config validate` on fixtures:
#   * entries WINS when both shapes are present -- the same precedence the
#     gateway applies at boot ("Removed agents.list because canonical
#     agents.entries is already set").
#   * legacy agents.list is written ONLY when the config ALREADY carries it and
#     has NO entries. We NEVER create agents.list on a config that lacks it.
#   * in entries mode the agent id is the KEY. An "id" key INSIDE an entry is
#     rejected -- AgentEntryConfigSchema is AgentEntrySchema.omit({id}).strict():
#       x agents.entries.main: Unrecognized key: "id"
#   * in entries mode the memory-search block lives at entry.memory.search.
#     A top-level "memorySearch" key is rejected the same way:
#       x agents.entries.main: Unrecognized key: "memorySearch"
#   * entries KEYS must match ^[a-z0-9_][a-z0-9_-]{0,63}$ (case-INSENSITIVE),
#     and any two keys that normalize to the same agent id are a hard schema
#     error ("resolve to the same agent id ...; rename one key"). This is not
#     theoretical: the fleet's Presentations department folder is capitalized
#     ("departments/Presentations") while its migrated entries key is lowercase
#     ("dept-presentations"), so a naive f"dept-{slug}" key would collide.
ENTRIES_KEY_RE = re.compile(r"^[a-z0-9_][a-z0-9_-]{0,63}$", re.IGNORECASE)
_RUNTIME_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$", re.IGNORECASE)
_INVALID_ID_CHARS_RE = re.compile(r"[^a-z0-9_-]+")


def normalize_agent_id(value: str) -> str:
    """Mirror of OpenClaw's normalizeAgentIdStrict()
    (packages/normalization-core/src/agent-id.ts): trim, lowercase, replace runs
    of invalid characters with '-', strip leading/trailing '-', cap at 64 chars.
    Returns "" when the id is unrepresentable. Writing THIS as the entries key
    means the key we write is exactly the id the gateway resolves at runtime.
    """
    trimmed = (value or "").strip()
    lowered = trimmed.lower()
    if _RUNTIME_ID_RE.match(trimmed):
        return lowered
    return _INVALID_ID_CHARS_RE.sub("-", lowered).lstrip("-").rstrip("-")[:64]


agents_cfg = cfg.get("agents")
if not isinstance(agents_cfg, dict):
    agents_cfg = {}
    cfg["agents"] = agents_cfg

_cfg_entries = agents_cfg.get("entries")
_cfg_list = agents_cfg.get("list")

if isinstance(_cfg_entries, dict) and _cfg_entries:
    ROSTER_MODE = "entries"
elif isinstance(_cfg_list, list):
    ROSTER_MODE = "list"
else:
    # Neither shape present (or entries is an empty dict, which is itself
    # schema-invalid: "agents.entries must contain at least one configured
    # agent"). Modern is the default -- we never invent agents.list.
    ROSTER_MODE = "entries"

if ROSTER_MODE == "entries":
    if not isinstance(agents_cfg.get("entries"), dict):
        agents_cfg["entries"] = {}
    roster = agents_cfg["entries"]  # LIVE dict inside cfg -- never a copy
    ROSTER_LABEL = "agents.entries"
    if isinstance(_cfg_list, list):
        print(
            "[materialize-dept-agents] WARN: this config carries BOTH agents.entries "
            f"({len(roster)} entries) and a legacy agents.list ({len(_cfg_list)} items). "
            "Registering into agents.entries (the canonical roster the gateway keeps). "
            "The stale agents.list is left EXACTLY as found -- this script never deletes "
            "a key it did not create -- but that key makes the config fail "
            '`openclaw config validate` (agents: Unrecognized key: "list"). '
            "Clear it with the atomic migration: update-skills.sh --agents-list-migrate",
            file=sys.stderr,
        )
else:
    roster = agents_cfg["list"]  # LIVE list inside cfg -- never a copy
    ROSTER_LABEL = "agents.list"
    print(
        "[materialize-dept-agents] legacy pre-migration config detected "
        "(agents.list present, no agents.entries) -- registering into agents.list[] "
        "and NOT creating agents.entries."
    )

# by_id maps ROSTER KEY -> the LIVE entry dict inside cfg (mutating one of these
# mutates cfg, which is what gets written back). key_by_norm lets a
# differently-cased existing key be UPDATED instead of colliding with a new one.
if ROSTER_MODE == "entries":
    by_id = {k: v for k, v in roster.items() if isinstance(v, dict)}
    key_by_norm = {}
    for _k in by_id:
        key_by_norm.setdefault(normalize_agent_id(_k), _k)
else:
    by_id = {a.get("id"): a for a in roster if isinstance(a, dict) and a.get("id")}
    key_by_norm = {}

claimed_norms = {}  # entries mode: normalized id -> dept slug that claimed it


def default_memory_search():
    """A fresh (never shared) default memory-search block."""
    return {
        "extraPaths": [],
        "multimodal": {"enabled": False, "modalities": []},
        "fallback": "openai",
    }


def memory_search_of(entry):
    """The entry's LIVE memory-search dict, or None. Never returns a copy --
    a copy here would make every migration below mutate a throwaway and still
    print success."""
    if ROSTER_MODE == "entries":
        mem = entry.get("memory")
        if isinstance(mem, dict) and isinstance(mem.get("search"), dict):
            return mem["search"]
        return None
    ms = entry.get("memorySearch")
    return ms if isinstance(ms, dict) else None


def install_memory_search(entry, block):
    """Attach a memory-search block where THIS roster shape expects it:
    entry.memory.search for agents.entries, entry.memorySearch for agents.list."""
    if ROSTER_MODE == "entries":
        mem = entry.get("memory")
        if not isinstance(mem, dict):
            mem = {}
            entry["memory"] = mem
        mem["search"] = block
    else:
        entry["memorySearch"] = block

added = 0
updated = 0

manifest_rows = []  # (roster_key, pretty name, workspace path, dept slug)

# ── CORE-06: the roster model ────────────────────────────────────────────────
# On a box whose build state says rosterModel == "core-v1" this run registers
# ONLY CORE-04's roster heads (core_roster.py, imported never copied): a folder
# that is not a roster head is skipped, so a retired agent is never re-created,
# and an existing entry's name is never overwritten (the client's name stays).
# The operator rescue desk (D15) is not a roster head, so it is never
# registered, renamed or re-created here. No marker: CORE_HEADS stays None and
# every line of the loop below runs exactly as it does today.
CORE_HEADS = None   # dept slug -> (roster agent id, roster name)
CORE_ROSTER_MOD = None  # loaded core_roster module on a core-v1 box (unit J2 reads resolve_ours)
RETIRED_IDS = set()  # ids the converter's receipt lists as retired -- never re-created
_receipt_file = os.environ.get("OC_RECEIPT_FILE", "")
if _receipt_file and os.path.isfile(_receipt_file):
    try:
        _receipt = json.load(open(_receipt_file))
    except (OSError, json.JSONDecodeError):
        _receipt = {}
    if isinstance(_receipt, dict):
        for _row in _receipt.get("retired") or ():
            if isinstance(_row, dict) and _row.get("id"):
                RETIRED_IDS.add(str(_row["id"]).strip().lower())

# CANARY C3: union in the gateway deletion journal. The receipt proves the
# converter retired an id; the journal proves the gateway deleted it. Either
# record is enough to refuse registration. Read-only (mode=ro): a locked,
# missing or pre-journal database yields an empty set, never an error path.
try:
    import sqlite3 as _sqlite3
    _state_db = os.environ.get("OC_STATE_DB_FILE", "")
    if _state_db and os.path.isfile(_state_db):
        _con = _sqlite3.connect("file:%s?mode=ro" % _state_db, uri=True)
        try:
            for (_aid,) in _con.execute("SELECT agent_id FROM agent_deletion_journal"):
                if _aid:
                    RETIRED_IDS.add(str(_aid).strip().lower())
        finally:
            _con.close()
except Exception:
    pass


def _read_jobs():
    """``openclaw cron list --json`` as the planner wants it, or None.

    None means the jobs could not be read; the planner then keeps every agent
    (it never retires on an unread). Jobs are NOT read from openclaw.json:
    they are not stored there (only ``cron.sessionRetention`` is). The list is
    followed to the end through ``hasMore`` / ``nextOffset`` -- a partial page
    presented as the whole list is an unread in disguise. ``OC_CRON_JSON``
    names a saved ``cron list --json`` output to use instead of the gateway
    (fixtures, reviewers, a box whose gateway is down).
    """
    import subprocess
    override = os.environ.get("OC_CRON_JSON", "")
    if override:
        try:
            with open(override) as fh:
                payload = json.load(fh)
        except (OSError, ValueError):
            return None
        pages = [payload]
    else:
        # Read the installed help, never guess: the fleet carries more than one
        # openclaw build, and `--offset` exists on some and not others (measured
        # 2026.12.5: no --offset, page limit 200). With no way to page, a first
        # page that says hasMore is an UNREAD, never a complete list.
        try:
            help_out = subprocess.run(["openclaw", "cron", "list", "--help"],
                                      capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        can_page = help_out.returncode == 0 and "--offset" in help_out.stdout
        pages, offset = [], 0
        for _page in range(50):  # bounded: 50 x the gateway's page limit
            cmd = ["openclaw", "cron", "list", "--json", "--all"]
            if offset:
                cmd += ["--offset", str(offset)]
            try:
                out = subprocess.run(cmd, capture_output=True, text=True,
                                     timeout=30)
            except (OSError, subprocess.SubprocessError):
                return None
            if out.returncode != 0:
                return None
            try:
                payload = json.loads(out.stdout)
            except (TypeError, ValueError):
                return None
            pages.append(payload)
            if not isinstance(payload, dict) or not payload.get("hasMore"):
                break
            if not can_page:
                return None  # there is more and this build cannot show it
            offset = payload.get("nextOffset")
            if not isinstance(offset, int) or offset <= 0:
                return None
    jobs, seen = [], set()
    for payload in pages:
        if isinstance(payload, dict):
            payload = next((payload[k] for k in ("jobs", "items", "data")
                            if isinstance(payload.get(k), list)), None)
        if not isinstance(payload, list):
            return None
        for job in payload:
            if not isinstance(job, dict):
                continue
            jid = job.get("id") or job.get("name")
            if jid is not None and jid in seen:
                continue  # a page overlap, not a second job
            if jid is not None:
                seen.add(jid)
            jobs.append(job)
    return jobs


_core_state_file = os.environ.get("OC_BUILD_STATE_FILE", "")
_core_roster_py = os.environ.get("OC_CORE_ROSTER_PY", "")
if _core_state_file and _core_roster_py and os.path.isfile(_core_state_file):
    try:
        _core_state = json.load(open(_core_state_file))
    except (OSError, json.JSONDecodeError):
        _core_state = {}
    if isinstance(_core_state, dict) and _core_state.get("rosterModel") == "core-v1":
        _cr_spec = importlib.util.spec_from_file_location(
            "core_roster_for_materialize", _core_roster_py)
        core_roster = importlib.util.module_from_spec(_cr_spec)
        _cr_spec.loader.exec_module(core_roster)
        CORE_ROSTER_MOD = core_roster
        CORE_HEADS = {}
        # WS3/1: the planner gets what it plans from -- the live config, the
        # gateway's jobs and the config's bindings -- so the head list is the
        # same list WS1's converter acts on. The call is built for BOTH
        # interfaces: before WS1 the planner takes (state, live, config,
        # table); after it also takes jobs/bindings and returns
        # expected_agents. The parameter names are read from the planner's own
        # signature, so a keyword the installed copy does not know is never
        # passed. list() is passed rather than a name a subclass may shadow.
        import inspect
        _cr_params = set(list(inspect.signature(core_roster.roster).parameters))
        _cr_kwargs = {"config": cfg}
        if "jobs" in _cr_params:
            _cr_kwargs["jobs"] = _read_jobs()
        if "bindings" in _cr_params:
            _b = cfg.get("bindings")
            _cr_kwargs["bindings"] = _b if isinstance(_b, list) else []
        _cr = core_roster.roster(_core_state, **_cr_kwargs)
        for _row in _cr["heads"] + _cr["custom_heads"]:
            _slug = str(_row.get("department") or "").strip()
            if _slug:
                CORE_HEADS[_slug] = (_row["id"], _row.get("name") or "")
        print(f"[materialize-dept-agents] core-v1 roster: {len(CORE_HEADS)} department heads "
              "expected; only those are registered and no existing name is rewritten")

# A department with no LIVE workspace row gets no runtime entry. Measured on a
# client box: entries were written for departments whose workspace was archived
# or absent, and two of them were attributed to the `default` workspace. Absent
# or unreadable DB => write everything, exactly as before: the folder scan is
# the primary source and this is an extra guard, never a new dependency.
_live = _live_workspace_slugs()
for slug, workspace_path in sorted(discovered.items()):
    if _live is not None and slug not in _live:
        print(f"[materialize-dept-agents] SKIP {slug}: no ACTIVE workspace row on the board -- no runtime entry written (archived, or never seeded)")
        continue
    agent_id = f"dept-{slug}"
    name = pretty_name(slug)

    # ── Roster key ──────────────────────────────────────────────────────────
    # list mode: the id lives INSIDE the record, unchanged from before.
    # entries mode: the KEY is the id, and it must satisfy the schema pattern.
    #   * reuse an existing key that normalizes to the same agent id (e.g. an
    #     already-migrated lowercase "dept-presentations" for the capitalized
    #     "Presentations" folder) so we UPDATE it instead of adding a second key
    #     that the schema rejects as a duplicate agent id;
    #   * a slug that cannot be represented at all is FATAL, never a silent drop.
    if ROSTER_MODE == "entries":
        norm_id = normalize_agent_id(agent_id)
        if not norm_id or not ENTRIES_KEY_RE.match(norm_id):
            print(
                f"[materialize-dept-agents] FATAL: department folder '{slug}' yields agent id "
                f"'{agent_id}', which cannot be represented as an agents.entries key "
                f"(schema pattern ^[a-z0-9_][a-z0-9_-]{{0,63}}$). Rename the department folder "
                f"to a slug made of letters, digits, '_' and '-'. REFUSING to continue -- a "
                f"department is never silently dropped from the roster.",
                file=sys.stderr,
            )
            sys.exit(1)
        prior_slug = claimed_norms.get(norm_id)
        if prior_slug is not None and prior_slug != slug:
            print(
                f"[materialize-dept-agents] FATAL: department folders '{prior_slug}' and "
                f"'{slug}' both normalize to the agent id '{norm_id}'. OpenClaw rejects two "
                f"agents.entries keys that resolve to the same agent id. Rename one of the "
                f"department folders. REFUSING to continue -- a department is never silently "
                f"dropped from the roster.",
                file=sys.stderr,
            )
            sys.exit(1)
        claimed_norms[norm_id] = slug
        roster_key = key_by_norm.get(norm_id, norm_id)
    else:
        roster_key = agent_id
    # WS3/m1: an id the receipt lists as retired is NEVER re-created, in any
    # phase. The core-v1 branch below only knows the heads of the CURRENT
    # marker; a converted box that lost its marker, or the window inside
    # `--phase convert` before the marker is written, would otherwise register
    # a retired specialty agent again from its folder, which is still on disk
    # by design. The receipt is the record of what already left.
    # ONLY the create path is blocked: an entry that is already live (a
    # rollback put it back) still gets the normal repairs below -- skipping it
    # there would silently stop maintaining a client's restored agent.
    # ponytail: materialize never REMOVES a live retired entry (the converter
    # owns removal; the updater gate owns refusal). Upgrade path: if a stale
    # writer keeps restoring the 70-entry config, C1/C2 must fix that writer.
    if RETIRED_IDS and roster_key not in by_id:
        _gone = {roster_key.lower(), agent_id.lower()}
        if ROSTER_MODE == "entries":
            _gone.add(normalize_agent_id(agent_id).lower())
        if _gone & RETIRED_IDS:
            print(f"  = skipped {roster_key:40s} (retired by the converter's receipt; never re-created)")
            continue
    # CORE-06: core-v1 registers the roster and nothing else. A folder that is
    # not a roster head is left exactly as found (a retired agent is never
    # re-created), and the head's name comes from CORE-04's one name function.
    if CORE_HEADS is not None:
        # Fable Dec 21 unit J (J2): on a core-v1 box an id classed ours-old or
        # junk is refused before any roster lookup -- a role folder like
        # healer-marketing never becomes dept-healer-marketing. One line each.
        _kind, _group = _ours_kind(agent_id)
        if _kind in ("old", "junk"):
            _why = "junk id" if _kind == "junk" else ("ours-old id -> dept-%s" % _group)
            print(f"  = refused {roster_key:40s} (core-v1: {_why})")
            continue
        _head = CORE_HEADS.get(slug)
        if _head is None:
            print(f"  = skipped {roster_key:40s} (not a core-v1 roster head; never re-created)")
            continue
        roster_key, name = _head[0], (_head[1] or name)
    # FIX (v12.9.12): derive agentDir from OC_ROOT/agents/<agent-id> so the
    # routing agent can resolve this dept agent at runtime. Without agentDir
    # the gateway cannot locate the agent's state directory and the routing
    # handoff silently fails.
    # It is keyed on roster_key, NOT on the raw f"dept-{slug}": in entries mode
    # those differ for a capitalized dept folder, and an agentDir naming a
    # different id than the roster key is incoherent on a case-sensitive
    # filesystem (the scaffolder, the manifest and agentDir must all follow the
    # one id the gateway actually resolves). In legacy list mode roster_key IS
    # agent_id, so this is a no-op there.
    agent_dir = os.path.join(OC_ROOT, "agents", roster_key)

    # BUG FIX (v12.9.4): multimodal.enabled MUST be false when the configured
    # embedding provider is text-only (openai-compatible / text-embedding-3-small).
    # Enabling it caused memory-core to throw "memorySearch.multimodal requires a
    # provider adapter that supports multimodal embeddings" on EVERY message, and
    # fallback:"none" silently dropped all memory access.  Safe defaults: multimodal
    # disabled, fallback "openai" (matches the text embedding provider).
    # NOTE: "wiki" is NOT a valid agent-entry key in the strict OpenClaw config
    # schema (both agents.list entries and agents.entries values are strict). It
    # was here previously and caused "Unrecognized key: wiki" on every dept
    # agent, breaking openclaw gateway status / openclaw agents list. Removed.
    # Per-agent doc/wiki-search capability is expressed via the memory-search
    # block instead.
    #
    # In entries mode the id is DELIBERATELY absent from the record: the key IS
    # the id, and an "id" key inside an entry fails validation with
    # `agents.entries.<id>: Unrecognized key: "id"`. The memory-search block
    # likewise moves to entry.memory.search, because a top-level "memorySearch"
    # key fails the same way.
    if ROSTER_MODE == "entries":
        desired_entry = {
            "name": name,
            "workspace": workspace_path,
            "agentDir": agent_dir,
            "memory": {"search": default_memory_search()},
        }
    else:
        desired_entry = {
            "id": agent_id,
            "name": name,
            "workspace": workspace_path,
            "agentDir": agent_dir,
            "memorySearch": default_memory_search(),
        }

    existing = by_id.get(roster_key)
    if existing is None:
        # Already registered under ANOTHER key that serves this same workspace?
        # That entry IS this department's registration: never add a duplicate
        # beside it, and never touch it (its model/name stay the owner's).
        _ws_real = os.path.realpath(workspace_path)
        _other = next((k for k, v in by_id.items() if isinstance(v, dict) and v.get("workspace")
                       and os.path.realpath(os.path.expanduser(v["workspace"])) == _ws_real), None)
        if _other is not None:
            print(f"  = kept    {_other:40s} (already serves {workspace_path}; no duplicate {roster_key})")
            continue

    else:
        # An agent already running from a workspace that still exists stays there.
        # A rebuild that wrote a second, sparse company tree (scanned first as the
        # most authoritative root) re-pointed every department agent to it and the
        # workforce lost its SOPs. Only an entry whose workspace is gone moves.
        _cur_ws = existing.get("workspace")
        if _cur_ws and _cur_ws != workspace_path and os.path.isdir(os.path.expanduser(_cur_ws)):
            print(f"  = kept    {roster_key:40s} (runs from {_cur_ws}; not re-pointed to {workspace_path})")
            workspace_path = _cur_ws

    manifest_rows.append((roster_key, name, workspace_path, slug))

    if existing is None:
        if ROSTER_MODE == "entries":
            roster[roster_key] = desired_entry
            key_by_norm.setdefault(norm_id, roster_key)
        else:
            roster.append(desired_entry)
        by_id[roster_key] = desired_entry
        # Ensure agentDir exists on disk so the gateway can resolve it at startup.
        os.makedirs(agent_dir, exist_ok=True)
        added += 1
        print(f"  + added   {roster_key:40s} → {workspace_path}")
    else:
        # Older builders registered the canonical agentDir without creating it.
        # Repair only our canonical runtime location; preserve custom owner paths.
        if existing.get("agentDir") == agent_dir:
            os.makedirs(agent_dir, exist_ok=True)
        # Preserve any operator-curated fields on the existing entry that we
        # don't override (e.g. custom memorySearch.extraPaths, telegram bot
        # binding). Only update fields where we're authoritative.
        changed = False
        # FIX-A16: the name guard is UNCONDITIONAL -- on converted and
        # unconverted boxes alike, a name already set is never overwritten
        # and only an absent/empty name is created. The one exception is a
        # shipped default title of ours (name_is_ours: today's title or an
        # old C-suite title), which may move forward to
        # today's "Head Of ..." title. A client-set name such as "Tom" or
        # "Head Of Sales & Partnerships - Ana" always survives.
        if name and existing.get("name") != name:
            if name_is_ours(slug, existing.get("name")):
                existing["name"] = name
                changed = True
            elif existing.get("name"):
                print(f"  = kept name {roster_key:40s} ({existing['name']!r} is the client's; not rewritten)")
        if existing.get("workspace") != workspace_path:
            existing["workspace"] = workspace_path
            changed = True
        # IDEMPOTENT MIGRATION (2026-09-04): in entries mode a top-level
        # "memorySearch" key is a HARD schema error
        # (`agents.entries.<id>: Unrecognized key: "memorySearch"`). Earlier
        # versions of THIS script wrote exactly that key, so move it to its
        # canonical home at entry.memory.search rather than leaving the entry
        # invalid. Existing memory.search fields win; nothing is discarded.
        if ROSTER_MODE == "entries" and isinstance(existing.get("memorySearch"), dict):
            legacy_ms = existing.pop("memorySearch")
            mem = existing.get("memory")
            if not isinstance(mem, dict):
                mem = {}
                existing["memory"] = mem
            if isinstance(mem.get("search"), dict):
                for _lk, _lv in legacy_ms.items():
                    mem["search"].setdefault(_lk, _lv)
            else:
                mem["search"] = legacy_ms
            changed = True
        # Ensure the memory-search block exists (don't overwrite curated extras).
        # NOTE: "wiki" backfill deliberately removed -- "wiki" is not a valid
        # agent-entry key in the strict OpenClaw schema and causes
        # "Unrecognized key: wiki" / Invalid input on every dept agent.
        # Also strip any stale "wiki" key left by earlier runs so existing
        # boxes become schema-valid after the next materialize run.
        #
        # memory_search_of() hands back the LIVE dict inside `existing` (which is
        # itself the LIVE record inside cfg), so every migration below mutates
        # the object that actually gets written. Returning copies here is the
        # classic silent no-op: the migrations "succeed", the file is rewritten
        # unchanged, and the run still reports success.
        existing_ms = memory_search_of(existing)
        if existing_ms is None:
            existing_ms = default_memory_search()
            install_memory_search(existing, existing_ms)
            changed = True
        # IDEMPOTENT MIGRATION (v12.9.4): force multimodal.enabled=false on any
        # existing agent where it was previously set to true -- that was the broken
        # default that caused fleet-wide memory failures.  Re-running materialize
        # corrects all existing boxes without a separate migration step.
        existing_mm = existing_ms.get("multimodal")
        if isinstance(existing_mm, dict) and existing_mm.get("enabled") is True:
            existing_ms["multimodal"] = {"enabled": False, "modalities": []}
            changed = True
        elif "multimodal" not in existing_ms:
            existing_ms["multimodal"] = {"enabled": False, "modalities": []}
            changed = True
        # IDEMPOTENT MIGRATION (v12.9.4): force fallback to "openai" if currently
        # "none" or absent -- "none" silently drops all memory access on search errors.
        if existing_ms.get("fallback") in (None, "none"):
            existing_ms["fallback"] = "openai"
            changed = True
        if "extraPaths" not in existing_ms:
            existing_ms["extraPaths"] = []
            changed = True
        if "wiki" in existing:
            del existing["wiki"]
            changed = True
        # entries mode: the key IS the id, so an "id" key inside the record is a
        # hard schema error (`agents.entries.<id>: Unrecognized key: "id"`).
        # Strip one left by an older version of this script.
        if ROSTER_MODE == "entries" and "id" in existing:
            del existing["id"]
            changed = True
        # IDEMPOTENT MIGRATION (v12.9.12): back-fill agentDir on entries written
        # before this version so existing boxes self-heal on the next materialize run.
        if not existing.get("agentDir"):
            existing["agentDir"] = agent_dir
            os.makedirs(agent_dir, exist_ok=True)
            changed = True
        if changed:
            updated += 1
            print(f"  ~ updated {roster_key:40s} → {workspace_path}")
        else:
            print(f"  = no-op   {roster_key:40s} (already in sync)")

# agents.ownership: the schema rejects a multi-agent roster that has neither
# ownership="explicit" nor exactly one legacy default=true marker ("multi-agent
# rosters require agents.ownership=\"explicit\" or one legacy default=true
# marker"). Registering department agents is precisely what turns a single-agent
# config into a multi-agent one, so set the key when -- and ONLY when -- our own
# write would otherwise leave the config invalid. An ownership value that is
# already present is never overwritten.
if ROSTER_MODE == "entries" and len(roster) > 1 and "ownership" not in agents_cfg:
    _marked = [k for k, v in roster.items() if isinstance(v, dict) and v.get("default") is True]
    if not _marked:
        agents_cfg["ownership"] = "explicit"
        print(
            '[materialize-dept-agents] set agents.ownership="explicit" -- the schema requires '
            "it for a multi-agent roster and this run made the roster multi-agent. No existing "
            "ownership value was overwritten."
        )

total = len(roster)

if DRY_RUN:
    print(f"[materialize-dept-agents] DRY RUN — no write performed")
    print(f"added {added} agents, updated {updated} agents, total in {ROSTER_LABEL}: {total}")
    sys.exit(0)

# ─── Re-read inside the lock, then atomic write (tmp + rename) ──────────────
# BU-75 change 2: workforce_state.lock(CONFIG_FILE) is held across the
# read-modify-write. Re-reading INSIDE the lock detects a writer that changed
# the file while this run built its roster; the bash wrapper then starts this
# run again ONCE on the fresh file instead of overwriting that writer's change.
# A lock timeout raises StateConflict, which is a fatal error here: better to
# write nothing than to write unlocked.
try:
    with workforce_state.lock(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "rb") as f:
                locked_bytes = f.read()
        except OSError as e:
            print(f"[materialize-dept-agents] FATAL: openclaw.json became unreadable under the lock: {e}", file=sys.stderr)
            sys.exit(1)
        if locked_bytes != FIRST_READ_BYTES:
            print(
                "[materialize-dept-agents] openclaw.json changed while this run's roster was "
                "built — re-reading and starting again once",
                file=sys.stderr,
            )
            sys.exit(RESTART_RC)
        cfg_dir = os.path.dirname(CONFIG_FILE)
        fd, tmp_path = tempfile.mkstemp(prefix=".openclaw.", suffix=".json.tmp", dir=cfg_dir)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(cfg, f, indent=2)
                f.write("\n")
            os.replace(tmp_path, CONFIG_FILE)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
except Exception as e:
    print(f"[materialize-dept-agents] FATAL: atomic write failed: {e}", file=sys.stderr)
    sys.exit(1)

print(f"added {added} agents, updated {updated} agents, total in {ROSTER_LABEL}: {total}")

# ─── Emit a machine-readable manifest of discovered agents so the bash
#     wrapper can call scaffold-agent-files.sh for each one. ────────────────
manifest_path = os.path.join(os.path.dirname(CONFIG_FILE), ".materialize-dept-agents.manifest")
try:
    with open(manifest_path, "w") as f:
        # manifest_rows carries the roster key ACTUALLY registered above -- not a
        # recomputed f"dept-{slug}". In entries mode those differ whenever the
        # dept folder is capitalized (departments/Presentations -> the migrated
        # key dept-presentations), and the scaffolder + agentDir must follow the
        # key that is really in the config, not a second, phantom id.
        for roster_key, name, workspace_path, slug in manifest_rows:
            # Tab-separated: agent_id<TAB>name<TAB>workspace_path<TAB>dept_slug
            f.write(f"{roster_key}\t{name}\t{workspace_path}\t{slug}\n")
    print(f"[materialize-dept-agents] wrote scaffolder manifest → {manifest_path}")
except OSError as e:
    print(f"[materialize-dept-agents] WARN: could not write scaffolder manifest: {e}", file=sys.stderr)
PYEOF
  # BU-75 change 2: 75 means a concurrent writer changed openclaw.json while this
  # run built its roster. Start again ONCE on the fresh file (the first attempt
  # wrote nothing, so this is not a double write); a second change is left to
  # the next run rather than restarted forever.
  if [[ $RC -eq 75 && $_MUTATE_ATTEMPT -lt 2 ]]; then
    echo "[materialize-dept-agents] retrying once on the re-read openclaw.json" >&2
    continue
  fi
  break
done

if [[ $RC -ne 0 ]]; then
  echo "[materialize-dept-agents] FATAL: python mutation failed (rc=$RC)" >&2
  exit $RC
fi

# ─── Phase 2: scaffold per-agent IDENTITY/SOUL/MEMORY/HEARTBEAT + shared copies ─
# Trevor's agent-file architecture (v10.14.29):
#   - SHARED across all agents: USER.md, AGENTS.md, TOOLS.md (canonical at
#     $OC_ROOT/workspace/, each dept-head agent holds a REAL-FILE copy -- N29)
#   - PER-AGENT (each agent has its own): IDENTITY.md, SOUL.md, MEMORY.md,
#     HEARTBEAT.md (in the agent's workspace folder)
#   - Sub-agents (role folders inside a dept) are EXCLUDED — they have their
#     own scaffolder in 23-ai-workforce-blueprint/scripts/post-build-role-workspaces.py
#
# This script delegates the actual file writes to scaffold-agent-files.sh so
# the same code-path also runs from add-department.sh and from inside
# build-workforce.py.
SCAFFOLDER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/scaffold-agent-files.sh"
MANIFEST="$OC_ROOT/.materialize-dept-agents.manifest"

if [[ $DRY_RUN -eq 0 && -f "$MANIFEST" && -x "$SCAFFOLDER" ]]; then
  echo "[materialize-dept-agents] scaffolding per-agent files for each dept…"
  scaffold_ok=0
  scaffold_fail=0
  while IFS=$'\t' read -r agent_id agent_name workspace_path dept_slug; do
    [[ -z "$agent_id" ]] && continue
    # Strip "dept-" prefix from agent_id to get the slug for --agent-slug
    agent_slug="${agent_id#dept-}"
    if bash "$SCAFFOLDER" \
        --agent-slug "$agent_slug" \
        --agent-name "$agent_name" \
        --department "$dept_slug" \
        --workspace-dir "$workspace_path" \
        --shared-root "$OC_ROOT/workspace" >/dev/null 2>&1; then
      scaffold_ok=$((scaffold_ok+1))
    else
      scaffold_fail=$((scaffold_fail+1))
      echo "  ! scaffold-agent-files failed for $agent_id (continuing)" >&2
    fi
  done < "$MANIFEST"
  echo "[materialize-dept-agents] scaffolded $scaffold_ok agents ($scaffold_fail failures)"
  # U-24: the manifest is DELIBERATELY left in place here. Phase 3 below reads
  # it to know which departments to seed; deleting it at the end of Phase 2 made
  # Phase 3 always fall back to a `type`-column query the `workspaces` table does
  # not have, so the whole trio/quad step silently never ran. Phase 3 removes it
  # once it has been used.
elif [[ ! -x "$SCAFFOLDER" ]]; then
  echo "[materialize-dept-agents] WARN: scaffold-agent-files.sh not executable at $SCAFFOLDER -- skipping per-agent file scaffolding" >&2
fi

# ---- Phase 3: trio/quad DB-row pass (idempotent, skip on dry-run) -----------
# Inserts QC / Deep-Research / Devil's Advocate / Healer rows for each dept
# that is missing them. Delegates to lib-trio-quad-rows.py for the same logic
# that add-department.sh uses (single source of truth).
# Safe to re-run: every insert is WHERE NOT EXISTS for that workspace+role_type.
# If no mission-control.db is found, logs a WARN and continues (some boxes
# legitimately have no CC DB yet during the initial install pass).
if [[ $DRY_RUN -eq 0 ]]; then
  SCRIPTS_DIR_PHASE3="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  export OC_SCRIPTS_DIR="$SCRIPTS_DIR_PHASE3"
  python3 <<'PHASE3EOF'
import os, sys, sqlite3, json
from pathlib import Path

OC_ROOT = os.environ.get("OC_ROOT_PATH", "")
SCRIPTS_DIR = os.environ.get("OC_SCRIPTS_DIR", "")
DRY_RUN = os.environ.get("OC_DRY_RUN", "0") == "1"

# Import lib-trio-quad-rows
try:
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lib_trio_quad_rows",
        os.path.join(SCRIPTS_DIR, "lib-trio-quad-rows.py")
    )
    lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lib)
    ensure_trio_quad_rows = lib.ensure_trio_quad_rows
except Exception as e:
    print(f"[materialize] WARN: could not load lib-trio-quad-rows.py: {e}", file=sys.stderr)
    sys.exit(0)

# Resolve mission-control.db via the single shared resolver (PRD 1.3) so the
# trio/quad rows land in the SAME db the dashboard + add-department.sh write to
# (Mac ~/projects/command-center first, then VPS /data/projects/command-center).
# The previous $OC_ROOT/workspaces/command-center candidate list was WRONG: the
# dashboard never creates the DB there, so install-time DA/QC/Healer rows were
# silently skipped. Falls back to add-department.sh's actual candidate list if
# the shared resolver cannot be imported.
db_path = None
try:
    _shared = os.path.join(SCRIPTS_DIR, "..", "..", "shared-utils")
    if _shared not in sys.path:
        sys.path.insert(0, _shared)
    from resolve_db import find_dashboard_db, is_db_found  # type: ignore
    _p = find_dashboard_db()
    if is_db_found(_p):
        db_path = str(_p)
except Exception as e:
    print(f"[materialize] WARN: shared resolve_db import failed ({e}); using fallback list", file=sys.stderr)

if not db_path:
    # Fallback mirrors add-department.sh:115-126 (Mac first), the db this skill writes to.
    for c in [
        os.path.join(os.path.expanduser("~"), "projects", "command-center", "mission-control.db"),
        os.path.join(os.path.expanduser("~"), "projects", "mission-control", "mission-control.db"),
        "/opt/mission-control/mission-control.db",
        "/app/mission-control.db",
        "/data/projects/command-center/mission-control.db",
    ]:
        # Never a 0-byte decoy (a stray `touch` shadowing the live board).
        if os.path.isfile(c) and os.path.getsize(c) > 0:
            db_path = c
            break

if not db_path:
    print("[materialize] WARN: mission-control.db not found - skipping trio/quad row pass")
    sys.exit(0)

# Read manifest written by Phase 1
def _ws_has_archived_at(conn):
    try:
        return any(r[1] == "archived_at" for r in conn.execute("PRAGMA table_info(workspaces)"))
    except Exception:
        return False


manifest_path = os.path.join(OC_ROOT, ".materialize-dept-agents.manifest")
if not os.path.isfile(manifest_path):
    # Roster file absent (Phase 1 found no department folders, or its write
    # failed) -- fall back to the workspaces table.
    #
    # The workspaces table has NO kind/type/role column (src/lib/db/schema.ts:
    # id, name, slug, description, icon, company_id, user_md, sort_order,
    # head_agent_id, original_slug, archived_at, archived_reason, created_at,
    # updated_at). The rows that are NOT departments are the ones the Command
    # Center seeds under fixed identities, so this filter names exactly those
    # identities on the two columns that exist:
    #   'default'                              seed.ts:138 structural default row
    #   'general-task','dept-general-task'     migrations.ts 166/167 no-fit catch-all
    #   '<company>-general'                    readiness/setup.ts:748 setup General lane
    #   'podcast','anthology','presentations'  migrations.ts 113/114 (ENGINE_WORKSPACE_SLUGS)
    #   'smoke-test-dept','no-script-dept'     test-residue.ts fixture residue
    # Everything else the seeding code writes IS a department (departments.json
    # rows, /api/departments rows, 'funnels', 'master-orchestrator') and keeps
    # its rows. This is an exclusion list: a NEW structural row class needs a
    # term here. The upgrade path is a real workspaces.kind column.
    _NON_DEPARTMENT = (
        "'default', 'general-task', 'dept-general-task',"
        " 'podcast', 'anthology', 'presentations',"
        " 'smoke-test-dept', 'no-script-dept'"
    )
    try:
        db = sqlite3.connect(db_path)
        _where = (
            f" WHERE lower(id) NOT IN ({_NON_DEPARTMENT})"
            f" AND lower(COALESCE(slug, '')) NOT IN ({_NON_DEPARTMENT})"
            " AND lower(id) NOT LIKE '%-general'"
            " AND lower(COALESCE(slug, '')) NOT LIKE '%-general'"
            + (" AND archived_at IS NULL" if _ws_has_archived_at(db) else "")
        )
        cur = db.execute("SELECT id, name, slug FROM workspaces" + _where)
        rows = cur.fetchall()
        db.close()
        entries = [(ws_id, name, slug or name.lower().replace(" ", "-")) for ws_id, name, slug in rows]
    except Exception as e:
        print(f"[materialize] WARN: could not read workspaces table: {e}", file=sys.stderr)
        # U-24: an unreadable roster is a FAILURE, not a silent success. The
        # shell runs under `set -e`, so this status becomes the script's exit
        # code instead of the old exit 0.
        sys.exit(3)
else:
    entries = []
    with open(manifest_path) as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 4:
                # agent_id, name, workspace_path, dept_slug
                entries.append((None, parts[1], parts[3]))

db = sqlite3.connect(db_path)
total_healer = 0
total_qc = 0
total_research = 0
total_da = 0
skipped_archived = 0

# archived_at is absent on older schemas; probe once rather than per workspace.
try:
    _HAS_ARCHIVED_AT = any(
        r[1] == "archived_at" for r in db.execute("PRAGMA table_info(workspaces)")
    )
except Exception:
    _HAS_ARCHIVED_AT = False

for ws_id_or_none, dept_name, dept_slug in entries:
    if not dept_name:
        continue
    # Resolve ws_id if not directly available
    if not ws_id_or_none:
        cur = db.execute(
            "SELECT id FROM workspaces WHERE slug=? LIMIT 1", (dept_slug,)
        )
        row = cur.fetchone()
        if not row:
            print(f"  [materialize] SKIP {dept_slug}: no workspace row found")
            continue
        ws_id = row[0]
    else:
        ws_id = ws_id_or_none

    # An ARCHIVED workspace gets nothing. Measured on a client box during a
    # roll: 48 head/qc/research/devils-advocate rows were re-seeded into 12
    # workspaces whose archived_at was set, because neither the workspaces
    # query above nor the manifest path filtered on it. Archiving is the
    # client's decision; re-populating an archived department silently undoes
    # it. This guard sits AFTER ws_id resolution on purpose, so it covers both
    # entry paths (workspaces table and manifest) with one check, and it never
    # writes archived_at -- nothing here un-archives anything.
    if _HAS_ARCHIVED_AT:
        try:
            arow = db.execute(
                "SELECT archived_at FROM workspaces WHERE id=? LIMIT 1", (ws_id,)
            ).fetchone()
        except Exception:
            arow = None
        if arow and arow[0]:
            skipped_archived += 1
            print(f"  [materialize] SKIP {dept_slug}: workspace is archived (archived_at={arow[0]}) -- no agents, no head link")
            continue

    try:
        counts = ensure_trio_quad_rows(db, ws_id, dept_name, dept_slug, "")
        total_healer += counts.get("healer", 0)
        total_qc += counts.get("qc", 0)
        total_research += counts.get("deep-research", 0)
        total_da += counts.get("devils-advocate", 0)
    except Exception as e:
        print(f"  [materialize] WARN: trio/quad insert failed for {dept_slug}: {e}", file=sys.stderr)

db.commit()
db.close()

print(
    f"[materialize] trio/quad rows:"
    f" +{total_healer} healer,"
    f" +{total_qc} qc,"
    f" +{total_research} research,"
    f" +{total_da} da"
    f" (idempotent)"
    + (f"; {skipped_archived} archived workspace(s) skipped" if skipped_archived else "")
)
PHASE3EOF
  # U-24: remove the roster file only AFTER Phase 3 has finished reading it, on
  # every path that reaches the end of Phase 3. Phase 2 no longer deletes it.
  rm -f "$MANIFEST"
fi

# ---- Phase 4: role-file materialization (write healer-<dept>.md if missing) -
# Ensures the per-dept Healer role FILE exists in the box's installed role library.
# Source: <skills>/23-ai-workforce-blueprint/templates/role-library/healer/dept-healer-template.md
# Target: <role-library>/<dept>/healer-<dept>.md
# Write only if missing; fills {{DEPARTMENT_NAME}} with the pretty dept name.
# Other {{TOKENS}} are filled by the WS-2 instantiation path.
if [[ $DRY_RUN -eq 0 ]]; then
  python3 <<'PHASE4EOF'
import os, sys

OC_ROOT = os.environ.get("OC_ROOT_PATH", "")
SCRIPTS_DIR = os.environ.get("OC_SCRIPTS_DIR", "")

# Find skills dir
SKILLS_CANDIDATES = [
    os.path.join(OC_ROOT, "workspace", ".openclaw-skills"),
    os.path.join(OC_ROOT, ".openclaw-skills"),
    os.path.join(os.path.expanduser("~"), ".openclaw", "workspace", ".openclaw-skills"),
    "/data/skills",
    os.path.join(os.path.expanduser("~"), "skills"),
]
skills_dir = ""
for c in SKILLS_CANDIDATES:
    if os.path.isdir(c):
        skills_dir = c
        break

if not skills_dir:
    print("[materialize] Phase 4: skills dir not found -- skipping role-file materialization")
    sys.exit(0)

healer_template = os.path.join(
    skills_dir,
    "23-ai-workforce-blueprint",
    "templates",
    "role-library",
    "healer",
    "dept-healer-template.md",
)
if not os.path.isfile(healer_template):
    print(f"[materialize] Phase 4: healer template not found at {healer_template} -- skipping")
    sys.exit(0)

role_lib = os.path.join(
    skills_dir,
    "23-ai-workforce-blueprint",
    "templates",
    "role-library",
)

written = 0
skipped = 0

if not os.path.isdir(role_lib):
    print(f"[materialize] Phase 4: role-library not found at {role_lib} -- skipping")
    sys.exit(0)

# A3-SAFETY GUARD (v16.2.11, blast-radius item 2): NEVER materialize generated
# healer-<dept>.md files into the A3-gated CANONICAL skill tree
# (~/.openclaw/skills or /data/.openclaw/skills). Those healer files are shipped,
# content-manifest-tracked TEMPLATE content; writing generated copies (or new
# custom-dept healer files) there would diverge Skill 23's installed (DEST) digest
# from the pristine-source (SRC) digest and block the fleet update-skills A3 gate.
# By design this script targets the workspace ".openclaw-skills" mirror only (its
# SKILLS_CANDIDATES never include the canonical hashed dir), so this guard is pure
# defense-in-depth: it does not change current behaviour, it only makes the "never
# write into the hashed skill dir" invariant explicit and enforced.
#
# A3-GATE CANARY FIX (8aaf0c1a): the two roots above are only the DEFAULT
# spellings of the canonical tree. update-skills.sh hashes
# discover_skills_dir() = ${OC_SKILLS_DIR:-${OPENCLAW_ROOT:-${OC_CONFIG:-$HOME/.openclaw}}}/skills,
# so on any box whose canonical tree lives anywhere else (copy/staged root,
# container root, OC_SKILLS_DIR override) a ".openclaw-skills" candidate that
# symlinks into that tree sailed past this guard: Phase 4 wrote
# healer-<dept>.md (47 files on the canary proof) into the hashed tree AFTER
# the A2.5 early gate passed and BEFORE A3, so DEST != SRC and the stamp was
# withheld on both passes. Mirror discover_skills_dir()'s env chain here so
# the guard covers the exact tree the updater hashes, whatever its spelling.
_canon_roots = [
    os.path.realpath(os.path.join(os.path.expanduser("~"), ".openclaw", "skills")),
    os.path.realpath(os.path.join("/data", ".openclaw", "skills")),
]
for _env_root in (os.environ.get("OC_SKILLS_DIR", ""),
                  os.environ.get("OPENCLAW_ROOT", ""),
                  os.environ.get("OC_ROOT", ""),
                  os.environ.get("OC_CONFIG", ""),
                  os.environ.get("OC_ROOT_PATH", "")):
    if _env_root:
        _canon_roots.append(os.path.realpath(
            _env_root if _env_root.endswith(os.sep + "skills") or os.path.basename(_env_root) == "skills"
            else os.path.join(_env_root, "skills")))
_role_lib_real = os.path.realpath(role_lib)
if any(_role_lib_real == r or _role_lib_real.startswith(r + os.sep) for r in _canon_roots):
    print("[materialize] Phase 4: role-library resolves under the A3-gated canonical "
          "skills tree -- skipping healer materialization (A3 safety; use the "
          "workspace .openclaw-skills mirror instead)")
    sys.exit(0)

with open(healer_template) as f:
    template_content = f.read()

for dept_slug in sorted(os.listdir(role_lib)):
    dept_dir = os.path.join(role_lib, dept_slug)
    if not os.path.isdir(dept_dir) or dept_slug.startswith("_") or dept_slug.startswith(".") or dept_slug in ("r1-carry", "r1-carry-orphan", ".r1-carry", ".r1-carry-orphan") or dept_slug == "healer":
        continue
    target = os.path.join(dept_dir, f"healer-{dept_slug}.md")
    if os.path.isfile(target):
        skipped += 1
        continue
    dept_name = dept_slug.replace("-", " ").title()
    content = template_content.replace("{{DEPARTMENT_NAME}}", dept_name)
    try:
        with open(target, "w") as f:
            f.write(content)
        written += 1
    except Exception as e:
        print(f"  [materialize] WARN: could not write {target}: {e}", file=sys.stderr)

print(f"[materialize] Phase 4: role files written={written} already_present={skipped}")
PHASE4EOF
fi

exit 0
