#!/usr/bin/env bash
# retire-confirmed-decline.sh — the CONFIRMED-DECLINE UN-BUILD path of the AI
# Workforce standard-first redesign (master plan 2026-08-04, PHASE 3 item 4 +
# section 2.3).
#
# Under standard-first the interview EDITS an already-prebuilt company, so a
# confirmed decline must UN-BUILD, not just skip-at-creation. For each
# PROVENANCED decline this script performs the four steps of the master plan:
#
#   1. Deregister the dept-<slug> agent from openclaw.json — from
#      agents.entries (OpenClaw 2026.9.x, keyed by id) and/or the legacy
#      agents.list[] — only when one was lazily registered (backup first;
#      config safety protocol).
#   2. ARCHIVE the department tree: departments/<slug> ->
#      company_dir/.retired/<slug>-<ts>/  (the master plan's rename-to-archive
#      step; NEVER delete — APFS snapshot doctrine; `mv` keeps the APFS
#      snapshots pinning the history). When the workspace departments dir
#      (<oc-root>/workspace/departments/<slug> — the tree the phase-3b
#      vertical-derivation gate reads) holds a SEPARATE folder rather than a
#      link to the company tree, that folder is archived too, to
#      <oc-root>/workspace/.retired/<slug>-<ts>/.
#   3. Remove the board lane + Command Center workspaces row via the Command
#      Center's EXISTING DELETE surface — src/lib/workspaces/department-optout.ts
#      archiveDepartment() (PHASE 6): a SOFT archive (workspaces.archived_at +
#      archived_reason='retired'; the row is PRESERVED, never deleted). This
#      step mirrors that function's exact SQL in sqlite3 against the EXPLICIT
#      database only (--db / $DASHBOARD_DB_PATH / $DATABASE_PATH — the same
#      explicit-signal-only discipline seed-workspaces.py + the prebuild driver
#      use; never ambient discovery). Absent db or absent archived_at column
#      (migration 095 not applied) -> step SKIPPED + recorded, never faked.
#      A missing database does NOT refuse the retirement (BU-56): the script
#      sets CC_LANE_PENDING=1, prints the NOT-APPLICABLE line for step 3 and
#      writes `ccLanePending: true` into the settle receipt.
#   4. Append the removed-with-provenance record to the chosen artifact
#      (company_dir/departments.json): the entry is dropped from the chosen
#      list and the full provenanced decline is appended to a
#      `retiredDepartments` audit array.
#
# ORDER (BU-56): step 1 (agent roster) runs BEFORE step 2 (archive), because it
# is the only step that can fail on a concurrent change; a step-1 failure exits
# 1 with every tree still in place.
#
# GATE (binding): this script must NEVER run without a provenanced decline
# object. The provenance reader is the SAME shared module every other decline
# consumer uses — 23-ai-workforce-blueprint/scripts/canonical_decline.py
# (build-workforce.py's _shared_canonical_decline_set, master plan PHASE 3
# item 4) — so a bare decline (no decision/source/decidedAt/decidedBy, no
# ownerDeclineConfirmed, incomplete dict triple) is REJECTED here exactly as
# it is rejected at build time (fail-safe to the LARGER floor: nothing is
# retired and the script exits 2 without ANY mutation).
#
# ARCHIVE ONLY — this script NEVER deletes anything. Trees are moved into
# .retired/, CC rows are soft-stamped, the chosen artifact is rewritten
# atomically (tmp + rename) with a .bak copy first. A wrong decline is always
# recoverable from the archive + the provenance record.
#
# EXEMPT (never retired): the orchestrator column ceo / dept-ceo /
# master-orchestrator — mirrored from the Command Center retire path's own
# orchestrator exemption.
#
# USAGE
#   bash retire-confirmed-decline.sh --dept <slug> [...] [options]
#
#   --dept <slug>            department to retire; may repeat. The sentinel
#                            __declined__ retires EVERY provenanced decline in
#                            the shared build-state (the apply-diff build's
#                            invocation form). REQUIRED.
#   --build-state-file <f>   explicit build-state JSON (scratch isolation;
#                            default: ~/.openclaw/workspace/ or
#                            /data/.openclaw/workspace/ live state)
#   --company-dir <dir>      ZHC company dir holding departments/ (default:
#                            resolved from the live companySlug / clientSlug;
#                            with neither, the ONE company dir under the
#                            zero-human-company roots — never a guess between
#                            several)
#   --workspace-departments-dir <dir>
#                            the workspace departments tree to also archive
#                            from (default: <oc-root>/workspace/departments,
#                            but only for a LIVE build-state — a scratch run
#                            never touches the live workspace)
#   --oc-config <path>       explicit openclaw.json for the agent
#                            deregistration (default: the box's own live
#                            config — but with a SCRATCH --build-state-file the
#                            step is SKIPPED unless this is passed explicitly;
#                            scratch runs must never touch a live config)
#   --db <mission-control.db>  explicit Command Center database for the lane
#                            archive (or $DASHBOARD_DB_PATH / $DATABASE_PATH)
#   --skip-cc                skip the Command Center lane archive entirely
#   --dry-run                report only; mutate nothing
#
# EXIT CODES
#   0  all requested retirements complete (or nothing to retire)
#   1  a retirement step failed (archive failed / chosen-artifact write failed)
#   2  gate refusal: no provenanced decline for the requested dept(s)
#   3  usage error
#
# NO-CO-MINGLING (binding — SKILL.md:41-43, NO-COMINGLING-RULE.md): this
# script operates ONLY on the target box's own tree + state; it never reads
# or writes another client's tree and never sources content from anywhere but
# what is already on this box.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# The retire script is CO-LOCATED with build-workforce.py + canonical_decline.py
# inside the Skill 23 scripts dir (23-ai-workforce-blueprint/scripts/ in the
# checkout; ~/.openclaw/skills/23-ai-workforce-blueprint/scripts/ on a deployed
# box). It MUST ship inside the skill — placing it at the repo root's scripts/
# dir meant it never deployed with the skill, so build-workforce.py's
# apply-standard-edits path and update-interview-state.sh's [WORKFORCE-RESUME]
# kick dispatched to a NONEXISTENT entry point on every fleet box (QC finding).
# SCRIPT_DIR itself is therefore the first candidate (the co-located case); the
# repo-root relative path and the two live deploy paths remain as fallbacks for
# any legacy invocation that still resolves to a different copy.
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SKILL23_CANDIDATES=(
  "$SCRIPT_DIR"
  "$REPO_ROOT/23-ai-workforce-blueprint/scripts"
  "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts"
  "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts"
)
SKILL23_SCRIPTS=""
for _c in "${SKILL23_CANDIDATES[@]}"; do
  if [[ -f "$_c/canonical_decline.py" && -f "$_c/build-workforce.py" ]]; then
    SKILL23_SCRIPTS="$_c"
    break
  fi
done
if [[ -z "$SKILL23_SCRIPTS" ]]; then
  echo "[retire-confirmed-decline] FATAL: Skill 23 scripts dir (canonical_decline.py) not found; checked: ${SKILL23_CANDIDATES[*]}" >&2
  exit 3
fi

DEPTS=()
STATE_FILE=""
COMPANY_DIR=""
OC_CONFIG_OVERRIDE=""
WS_DEPTS_OVERRIDE=""
DB_PATH="${DASHBOARD_DB_PATH:-${DATABASE_PATH:-}}"
SKIP_CC=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dept)              DEPTS+=("$2"); shift 2 ;;
    --build-state-file)  STATE_FILE="$2"; shift 2 ;;
    --company-dir)       COMPANY_DIR="$2"; shift 2 ;;
    --oc-config)         OC_CONFIG_OVERRIDE="$2"; shift 2 ;;
    --workspace-departments-dir) WS_DEPTS_OVERRIDE="$2"; shift 2 ;;
    --db)                DB_PATH="$2"; shift 2 ;;
    --skip-cc)           SKIP_CC=1; shift ;;
    --dry-run)           DRY_RUN=1; shift ;;
    -h|--help)           grep '^#' "$0" | head -60; exit 0 ;;
    *) echo "[retire-confirmed-decline] unknown argument: $1" >&2; exit 3 ;;
  esac
done

if [[ ${#DEPTS[@]} -eq 0 ]]; then
  echo "[retire-confirmed-decline] FATAL: at least one --dept <slug> (or --dept __declined__) is REQUIRED" >&2
  exit 3
fi

# BU-56: the Command Center database is OPTIONAL, exactly as the header contract
# says ("Absent db ... -> step SKIPPED + recorded, never faked"). Without one and
# without --skip-cc the retirement still runs: the lane step is recorded as
# pending in the settle receipt instead of refusing the whole un-build.
CC_LANE_PENDING=0
if [[ "$SKIP_CC" -ne 1 && ( -z "$DB_PATH" || ! -f "$DB_PATH" ) ]]; then
  CC_LANE_PENDING=1
fi

# ── resolve the build-state file (explicit scratch file wins; never guess) ──
# One rule for the state file: WORKFORCE_BUILD_STATE_FILE, then ZHC_STATE_FILE,
# then WORKFORCE_BUILD_STATE_PATH, then this script's own default (the box's
# live file). A scratch path passed through any of them is still a scratch path.
if [[ -z "$STATE_FILE" ]]; then
  _default_state_file=""
  if [[ -f "/data/.openclaw/workspace/.workforce-build-state.json" ]]; then
    _default_state_file="/data/.openclaw/workspace/.workforce-build-state.json"
  elif [[ -f "$HOME/.openclaw/workspace/.workforce-build-state.json" ]]; then
    _default_state_file="$HOME/.openclaw/workspace/.workforce-build-state.json"
  fi
  STATE_FILE="${WORKFORCE_BUILD_STATE_FILE:-${ZHC_STATE_FILE:-${WORKFORCE_BUILD_STATE_PATH:-$_default_state_file}}}"
  if [[ -z "$STATE_FILE" ]]; then
    echo "[retire-confirmed-decline] FATAL: no live build-state found and no --build-state-file given (refusing to guess)" >&2
    exit 3
  fi
fi
if [[ ! -f "$STATE_FILE" ]]; then
  echo "[retire-confirmed-decline] FATAL: build-state file not found: $STATE_FILE" >&2
  exit 2
fi

# ── resolve the company dir (explicit wins; else live state companySlug) ────
if [[ -z "$COMPANY_DIR" ]]; then
  _SLUG="$(python3 -c "
import json, sys
try:
    d = json.load(open('$STATE_FILE'))
except (OSError, ValueError):
    sys.exit(0)
sys.stdout.write((d.get('companySlug') or d.get('clientSlug') or '').strip())
" 2>/dev/null || true)"
  _ZHC_ROOTS=("$HOME/Downloads/openclaw-master-files/zero-human-company"
              "/data/openclaw-master-files/zero-human-company"
              "$HOME/clawd/zero-human-company")
  if [[ -n "$_SLUG" ]]; then
    for _root in "${_ZHC_ROOTS[@]}"; do
      if [[ -d "$_root/$_SLUG" ]]; then COMPANY_DIR="$_root/$_SLUG"; break; fi
    done
  else
    # Build state without companySlug/clientSlug (older interview states):
    # take the company dir only when exactly ONE exists — never guess between
    # several. The identity check below still verifies it.
    _found=()
    for _root in "${_ZHC_ROOTS[@]}"; do
      for _d in "$_root"/*/; do
        [[ -d "${_d}departments" ]] && _found+=("${_d%/}")
      done
    done
    if [[ ${#_found[@]} -eq 1 ]]; then
      COMPANY_DIR="${_found[0]}"
    elif [[ ${#_found[@]} -gt 1 ]]; then
      echo "[retire-confirmed-decline] build-state has no companySlug and ${#_found[@]} company dirs exist (${_found[*]}) — pass --company-dir" >&2
    fi
  fi
fi

MODE="DRY-RUN"
[[ "$DRY_RUN" -eq 0 ]] && MODE="APPLY"
echo "[retire-confirmed-decline] $MODE: state=$STATE_FILE company=${COMPANY_DIR:-<unresolved>} db=${DB_PATH:-<none>} depts=${DEPTS[*]}" >&2

# ══ THE GATE: canonical_decline.py's shared reader must classify every ══
# requested department PROVENANCED before ANY mutation. Exits 2 (fail-closed,
# nothing touched) when a requested dept has no honored decline.
python3 - "$SKILL23_SCRIPTS" "$STATE_FILE" "${DEPTS[@]}" <<'PY' >/dev/null || exit 2
import json, sys
sys.path.insert(0, sys.argv[1])
import canonical_decline as cd  # the ONE shared reader (master plan PHASE 3 gate)
state_path, requested = sys.argv[2], sys.argv[3:]
try:
    state = json.load(open(state_path, encoding="utf-8"))
except (OSError, ValueError) as exc:
    print(f"[retire-gate] REFUSED: cannot read build-state: {exc}", file=sys.stderr)
    sys.exit(2)
view = cd.analyze(state, quiet=False)
declined, rejections = view["declined"], view["rejections"]
if "__declined__" in requested:
    targets = sorted(declined)
else:
    targets = sorted({cd.norm(d) for d in requested if d and d != "__declined__"})
unprovenanced = [t for t in targets if t not in declined]
if not targets:
    print("[retire-gate] no provenanced declines to retire — nothing to do", file=sys.stderr)
    sys.exit(0)
if unprovenanced or rejections:
    for u in unprovenanced:
        print(f"[retire-gate] REFUSED: '{u}' has NO provenanced decline record "
              f"(canonical_decline.py did not honor it) — nothing retired (fail-safe "
              f"to the larger floor).", file=sys.stderr)
    for r in rejections:
        print(f"[retire-gate] rejected decline on record: {r.get('id')} [{r.get('reason')}]",
              file=sys.stderr)
    sys.exit(2)
sys.exit(0)
PY
GATE_RC=$?
if [[ $GATE_RC -eq 0 ]]; then :; elif [[ $GATE_RC -eq 2 ]]; then exit 2; else exit 1; fi

TARGETS_JSON="$(python3 - "$SKILL23_SCRIPTS" "$STATE_FILE" "${DEPTS[@]}" <<'PY'
import json, sys
sys.path.insert(0, sys.argv[1])
import canonical_decline as cd
state = json.load(open(sys.argv[2], encoding="utf-8"))
view = cd.analyze(state, quiet=True)
declined = view["declined"]
requested = sys.argv[3:]
targets = sorted(declined) if "__declined__" in requested else \
    sorted({cd.norm(d) for d in requested if d and d != "__declined__"})
prebuilt = (state.get("standardPrebuild") or {}).get("prebuiltDepartments") or []
raws, known = [], set()
for slug in prebuilt:
    if cd.norm(slug) in targets and slug not in raws:
        raws.append(slug); known.add(cd.norm(slug))
for t in targets:
    if t not in known:
        raws.append(t)
print(json.dumps(raws))
PY
)"
if [[ "$TARGETS_JSON" == "[]" ]]; then
  echo "[retire-confirmed-decline] no provenanced declines to retire — nothing to do" >&2
  exit 0
fi

echo "[retire-confirmed-decline] provenance gate PASSED — retiring: $TARGETS_JSON" >&2

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "[retire-confirmed-decline] DRY-RUN complete: would retire $TARGETS_JSON (no mutation performed)" >&2
  exit 0
fi

FAILURES=0

# Resolve identity and validate every DB scope BEFORE filesystem/config mutation.
COMPANY_ID="$(python3 - "$STATE_FILE" "$COMPANY_DIR" "$DB_PATH" "$SKIP_CC" <<'PYIDENTITY'
import json, pathlib, re, sys, sqlite3
state=json.loads(pathlib.Path(sys.argv[1]).read_text())
folder=pathlib.Path(sys.argv[2])
config=folder/'company-config.json'
data=json.loads(config.read_text()) if sys.argv[2] and config.is_file() else {}
# A build state without companySlug/clientSlug falls back to the slug in
# company-config.json, then the company folder name; every check below still
# applies. (No apostrophes in this heredoc: bash 3.2 mis-parses them in $(...).)
slug=state.get('companySlug') or state.get('clientSlug') or data.get('slug') or (folder.name if sys.argv[2] else None)
if not isinstance(slug,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*',slug):
    raise SystemExit('retirement requires canonical company identity')
if not sys.argv[2] or folder.name != slug:
    raise SystemExit('retirement company directory/state mismatch')
company_id=state.get('companyId')
if config.is_file():
    if data.get('slug') and data['slug'] != slug:
        raise SystemExit('retirement company config/state mismatch')
    ids={str(data[k]) for k in ('companyId','company_id','id') if data.get(k)}
    if len(ids)>1 or (company_id and ids and company_id not in ids):
        raise SystemExit('retirement company state/config identity mismatch')
    company_id=company_id or next(iter(ids),None)
if sys.argv[4] != '1' and sys.argv[3] and pathlib.Path(sys.argv[3]).is_file():
    dbpath=pathlib.Path(sys.argv[3])
    with sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro',uri=True) as db:
        cols={r[1] for r in db.execute('PRAGMA table_info(companies)')}
        if not {'id','slug'} <= cols:raise SystemExit('Retirement pending: canonical companies registry required')
        rows=db.execute('SELECT id FROM companies WHERE slug=?',(slug,)).fetchall()
        if len(rows)!=1:raise SystemExit('Retirement pending: company slug missing or ambiguous')
        actual=rows[0][0]
        if company_id and company_id!=actual:raise SystemExit('Retirement pending: company registry identity mismatch')
        company_id=actual
print(company_id or '')
PYIDENTITY
)" || exit 2
if [[ "$SKIP_CC" -ne 1 && "$CC_LANE_PENDING" -ne 1 ]]; then
  python3 - "$DB_PATH" "$COMPANY_ID" <<'PYSCOPE'
import sqlite3,sys
with sqlite3.connect(sys.argv[1]) as db:
    cols={r[1] for r in db.execute('PRAGMA table_info(workspaces)')}
    if not {'company_id','archived_at','archived_reason','updated_at'} <= cols:
        raise SystemExit('Retirement pending: company/archive migration required')
    if not db.execute('SELECT 1 FROM workspaces WHERE company_id=? LIMIT 1',(sys.argv[2],)).fetchone():
        raise SystemExit('Retirement pending: company has no registered workspaces')
PYSCOPE
  [[ "$?" -eq 0 ]] || exit 3
fi

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-workforce-state.sh" || exit 1

if [[ -n "$COMPANY_ID" ]]; then
  # BU-56: stamp the identity through workforce_state.update (the same pattern as
  # the settle block below) instead of the jq-filter helper — no jq on the path.
  "$WORKFORCE_PYTHON" - "$STATE_FILE" "$COMPANY_ID" <<'PYIDENTITYSET'
import sys
from workforce_state import update
path, company_id = sys.argv[1], sys.argv[2]
def stamp(state):
    state['companyId'] = company_id
update(path, stamp)
PYIDENTITYSET
  [[ "$?" -eq 0 ]] || exit 1
fi

# SCRATCH ISOLATION (explicit-signal-only, same doctrine as the prebuild
# driver): a build-state file that is NOT one of the box's two live locations
# is a scratch run — it never touches the live config (step 1) or the live
# workspace tree (step 2b) unless the path is passed explicitly.
_SCRATCH_STATE=1
if [[ "$STATE_FILE" == "/data/.openclaw/workspace/.workforce-build-state.json" \
   || "$STATE_FILE" == "$HOME/.openclaw/workspace/.workforce-build-state.json" ]]; then
  _SCRATCH_STATE=0
fi

# ── STEP 1: deregister dept agents (only if lazily registered) ─────────────
# BU-56 ORDER: this runs BEFORE the archive step. It is the only step that can
# fail on a concurrent change (openclaw.json rewritten underneath us), so it
# runs while nothing has moved yet; a failure exits 1 with every tree still in
# place. SCRATCH ISOLATION (see above): with a scratch build-state the
# deregistration is SKIPPED unless an explicit --oc-config was passed — a
# scratch run must never touch the live config (a scratch test once
# deregistered a live box's dept row for exactly this reason; the guard is the
# fix).
OC_CONFIG=""
if [[ -n "$OC_CONFIG_OVERRIDE" ]]; then
  OC_CONFIG="$OC_CONFIG_OVERRIDE"
elif [[ "$_SCRATCH_STATE" -eq 0 ]]; then
  for _c in "/data/.openclaw/openclaw.json" "$HOME/.openclaw/openclaw.json"; do
    [[ -f "$_c" ]] && OC_CONFIG="$_c" && break
  done
fi
if [[ -z "$OC_CONFIG" && "$_SCRATCH_STATE" -eq 1 ]]; then
  echo "[retire-confirmed-decline] step 1 SKIPPED: scratch build-state without an explicit --oc-config (live config never touched by a scratch run)" >&2
elif [[ -n "$OC_CONFIG" && -f "$OC_CONFIG" ]]; then
  if ! "$WORKFORCE_PYTHON" - "$OC_CONFIG" "$TARGETS_JSON" "$COMPANY_DIR" "$COMPANY_ID" <<'PY'
import json, os, shutil, sys, datetime
config_path, targets, company_dir, company_id = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3], sys.argv[4]
from pathlib import Path
from workforce_state import read, lock, atomic_write
norm = lambda s: "".join(c for c in str(s).lower() if c.isalnum())
keys = {norm(f"dept-{t}") for t in targets} | {norm(t) for t in targets}
try:
    cfg = read(config_path)
except (OSError, ValueError) as exc:
    print(f"[retire-confirmed-decline] step 1 FAILED: cannot read openclaw.json: {exc}", file=sys.stderr)
    sys.exit(1)
# Both roster shapes: agents.entries (OpenClaw 2026.9.x — the id is the KEY,
# never a field) and legacy agents.list[]. Same union as update-skills.sh
# _registry_snapshot(); each shape is rewritten in place, never converted.
agents_cfg = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
entries = agents_cfg.get("entries") if isinstance(agents_cfg.get("entries"), dict) else None
agents = agents_cfg.get("list") if isinstance(agents_cfg.get("list"), list) else None
rows = [(k, v) for k, v in (entries or {}).items()] + [(r.get("id", "") if isinstance(r, dict) else "", r) for r in (agents or [])]
keep, removed, removed_keys = [], [], set()
for rid, row in rows:
    if isinstance(row, dict) and norm(rid) in keys:
        workspace=row.get('workspace')
        declared=row.get('companyId') or row.get('company_id')
        scoped=False
        if declared:
            scoped=declared == company_id
        elif workspace:
            try:Path(workspace).resolve().relative_to(Path(company_dir).resolve());scoped=True
            except ValueError:pass
        else:
            raise SystemExit('Retirement pending: agent company ownership is unverified')
        if scoped:removed.append(rid);removed_keys.add(id(row))
        else:keep.append(row)
    else:
        keep.append(row)
if not removed:
    print("[retire-confirmed-decline] step 1: no dept agents were lazily registered — nothing to deregister", file=sys.stderr)
    sys.exit(0)
# Backup FIRST (config safety protocol; mirrors the build's backup discipline).
bak_dir = os.path.join(os.path.dirname(config_path), "backups")
os.makedirs(bak_dir, exist_ok=True)
bak = os.path.join(bak_dir, f"openclaw-backup-{datetime.datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}-pre-retire.json")
shutil.copy2(config_path, bak)
if entries is not None:
    agents_cfg["entries"] = {k: v for k, v in entries.items() if id(v) not in removed_keys}
if agents is not None:
    agents_cfg["list"] = [r for r in agents if id(r) not in removed_keys]
# NOT workforce_state.commit(): that is the BUILD-STATE writer and stamps a root
# "stateRevision", which openclaw.json's schema rejects (config validate fails,
# the gateway will not restart). Same lock, compare-and-swap, plain atomic write.
with lock(config_path):
    if read(config_path) != cfg.base:
        print("[retire-confirmed-decline] step 1 FAILED: openclaw.json changed during retirement; re-run", file=sys.stderr)
        sys.exit(1)
    atomic_write(config_path, dict(cfg))
print(f"[retire-confirmed-decline] step 1: deregistered {removed} from the agent roster (backup: {bak})", file=sys.stderr)
PY
  then
    echo "[retire-confirmed-decline] step 1 FAILED (agent deregistration)" >&2
    exit 1
  fi
else
  echo "[retire-confirmed-decline] step 1 SKIPPED: no openclaw.json found (nothing registered)" >&2
fi

# ── STEP 2: ARCHIVE each department tree to company_dir/.retired/<slug>-<ts>/ ──
# NEVER delete. Runs AFTER step 1 (BU-56) so nothing is moved before the one
# step that can fail on a concurrent change has succeeded.
TS="$(date +%Y%m%d-%H%M%S)"
WS_DEPTS="$WS_DEPTS_OVERRIDE"
if [[ -z "$WS_DEPTS" && "$_SCRATCH_STATE" -eq 0 ]]; then
  WS_DEPTS="$(dirname "$STATE_FILE")/departments"
fi
if [[ -n "$COMPANY_DIR" && -d "$COMPANY_DIR/departments" ]]; then
  _LAYOUT_PY="$SCRIPT_DIR/department_layout.py"
  [[ -f "$_LAYOUT_PY" ]] || _LAYOUT_PY="$REPO_ROOT/23-ai-workforce-blueprint/scripts/department_layout.py"
  while IFS= read -r SLUG; do
    [[ -z "$SLUG" ]] && continue
    SRC="$COMPANY_DIR/departments/$SLUG"
    # One reader for every layout: on a migrated box departments/<slug> is a
    # link into departments/<department>/<slug>; archiving the link would leave
    # the real folder (and the declined department) in place. Resolve first.
    if [[ -f "$_LAYOUT_PY" ]]; then
      _real="$(python3 "$_LAYOUT_PY" --list "$COMPANY_DIR/departments" 2>/dev/null \
               | awk -F'\t' -v s="$SLUG" '$2==s {print $3; exit}')"
      [[ -n "$_real" && -d "$_real" ]] && SRC="$_real"
    fi
    if [[ ! -d "$SRC" ]]; then
      echo "[retire-confirmed-decline] step 2: '$SLUG' — no tree at $SRC (nothing to archive; continuing)" >&2
      continue
    fi
    DEST="$COMPANY_DIR/.retired/$SLUG-$TS"
    mkdir -p "$COMPANY_DIR/.retired"
    if mv "$SRC" "$DEST"; then
      echo "[retire-confirmed-decline] step 2: archived $SRC -> $DEST (NEVER deleted)" >&2
    else
      echo "[retire-confirmed-decline] step 2 FAILED for '$SLUG': could not move $SRC -> $DEST" >&2
      FAILURES=$((FAILURES + 1))
    fi
  done < <(echo "$TARGETS_JSON" | python3 -c "import json,sys; [print(s) for s in json.load(sys.stdin)]")
else
  echo "[retire-confirmed-decline] step 2 SKIPPED: no company dir with departments/ resolvable ($COMPANY_DIR)" >&2
fi

# ── STEP 2b: the workspace departments tree the vertical-derivation gate reads ──
# run-full-install.sh phase 3b audits <oc-root>/workspace/departments. On boxes
# where that is a SEPARATE folder (not a link into the company tree), archiving
# only the company copy left the declined department on disk there, so the gate
# kept counting it. Archive it the same way (mv, never delete). A symlink or a
# path that resolves into the company tree is the company copy — already moved.
if [[ -n "$WS_DEPTS" && -d "$WS_DEPTS" ]]; then
  _company_real=""
  [[ -n "$COMPANY_DIR" ]] && _company_real="$(cd "$COMPANY_DIR" 2>/dev/null && pwd -P)"
  while IFS= read -r SLUG; do
    [[ -z "$SLUG" ]] && continue
    WSRC="$WS_DEPTS/$SLUG"
    if [[ -L "$WSRC" || ! -d "$WSRC" ]]; then
      continue
    fi
    _wreal="$(cd "$WSRC" 2>/dev/null && pwd -P)"
    if [[ -n "$_company_real" && "$_wreal" == "$_company_real"/* ]]; then
      continue
    fi
    WDEST="$(dirname "$WS_DEPTS")/.retired/$SLUG-$TS"
    mkdir -p "$(dirname "$WDEST")"
    if mv "$WSRC" "$WDEST"; then
      echo "[retire-confirmed-decline] step 2b: archived workspace copy $WSRC -> $WDEST (NEVER deleted)" >&2
    else
      echo "[retire-confirmed-decline] step 2b FAILED for '$SLUG': could not move $WSRC -> $WDEST" >&2
      FAILURES=$((FAILURES + 1))
    fi
  done < <(echo "$TARGETS_JSON" | python3 -c "import json,sys; [print(s) for s in json.load(sys.stdin)]")
elif [[ -z "$WS_DEPTS" ]]; then
  echo "[retire-confirmed-decline] step 2b SKIPPED: scratch build-state without an explicit --workspace-departments-dir (live workspace never touched by a scratch run)" >&2
fi

# ── STEP 3: Command Center lane removal via the existing delete surface ──────
# Mirrors src/lib/workspaces/department-optout.ts archiveDepartment() (PHASE 6
# of the master plan): soft archive (archived_at + archived_reason='retired'),
# NEVER a hard delete; idempotent; orchestrator column exempt. Explicit db only.
if [[ "$SKIP_CC" -eq 1 ]]; then
  echo "[retire-confirmed-decline] step 3 SKIPPED (--skip-cc)" >&2
elif [[ -z "$DB_PATH" || ! -f "$DB_PATH" ]]; then
  echo "[retire-confirmed-decline] step 3 NOT-APPLICABLE: no explicit Command Center database (--db / DASHBOARD_DB_PATH / DATABASE_PATH) — recorded as skipped, never faked" >&2
else
  if ! python3 - "$DB_PATH" "$TARGETS_JSON" "$COMPANY_ID" <<'PY'
import json, sqlite3, sys
db_path, targets, company_id = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
norm = lambda s: "".join(c for c in str(s).lower() if c.isalnum())
# EXEMPT mirrors archiveDepartment()'s isDepartmentOptoutExempt() EXACTLY (src/
# lib/workspaces/department-optout.ts DEPARTMENT_OPTOUT_EXEMPT_IDS = ['ceo',
# 'master-orchestrator'], normalized). The spurious 'deptceo' was removed so
# the retire path's CC archive and its tree archive (step 2) agree on every
# slug — a divergence left a 'dept-ceo' tree archived but its CC lane live
# (ghost column), the exact bug department-optout.ts exists to prevent.
EXEMPT = {"ceo", "masterorchestrator"}  # orchestrator column exempt (only)
conn = sqlite3.connect(db_path)
cols = {r[1] for r in conn.execute("PRAGMA table_info(workspaces)")}
if "workspaces" not in {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}:
    print("[retire-confirmed-decline] step 3: no workspaces table — SKIPPED", file=sys.stderr)
    sys.exit(0)
if "archived_at" not in cols:
    print("[retire-confirmed-decline] step 3: workspaces.archived_at absent (migration 095 not applied) — SKIPPED, lane archive deferred to the Command Center web surface", file=sys.stderr)
    sys.exit(0)
rows = conn.execute("SELECT id, slug FROM workspaces WHERE company_id = ?", (company_id,)).fetchall()
archived, already, refused = [], [], []
for t in targets:
    key = norm(t)
    if key in EXEMPT:
        refused.append(t)
        continue
    for wid, wslug in rows:
        if norm(wid) != key and norm(wslug or "") != key:
            continue
        cur = conn.execute(
            "UPDATE workspaces SET archived_at = COALESCE(archived_at, datetime('now')), "
            "archived_reason = COALESCE(archived_reason, 'retired'), "
            "updated_at = datetime('now') WHERE id = ? AND company_id = ? AND archived_at IS NULL", (wid, company_id))
        (archived if cur.rowcount else already).append(wid)
conn.commit()
conn.close()
print(f"[retire-confirmed-decline] step 3: archived lanes {archived} (already archived: {already}; orchestrator-exempt refused: {refused}) — soft archive, rows PRESERVED", file=sys.stderr)
PY
  then
    echo "[retire-confirmed-decline] step 3 FAILED (Command Center lane archive)" >&2
    FAILURES=$((FAILURES + 1))
  fi
fi

# ── STEP 4: chosen artifact — removed-with-provenance append ─────────────────
if [[ -n "$COMPANY_DIR" ]]; then
  if ! python3 - "$COMPANY_DIR" "$TARGETS_JSON" "$STATE_FILE" <<'PY'
import json, os, sys, datetime
company_dir, targets, state_path = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(state_path))))
artifact = os.path.join(company_dir, "departments.json")
try:
    state = json.load(open(state_path, encoding="utf-8"))
except (OSError, ValueError):
    state = {}
try:
    entries = json.load(open(artifact, encoding="utf-8"))
    previous_records = entries.get("removedWithProvenance", []) if isinstance(entries, dict) else []
    if isinstance(entries, dict): entries = entries.get("departments", [])
    if not isinstance(entries, list):
        entries = []
except (OSError, ValueError):
    entries = []
    previous_records = []
norm = lambda s: "".join(c for c in str(s).lower() if c.isalnum())
keys = {norm(t) for t in targets}
kept_entries, removed_slugs = [], []
for e in entries:
    slug = e.get("slug") or e.get("id") if isinstance(e, dict) else e
    if norm(slug or "") in keys:
        removed_slugs.append(slug)
    else:
        kept_entries.append(e)
# Reconstruct the provenance records for exactly the retired slugs.
records = []
try:
    recon = state.get("canonicalReconciliation") or {}
    decisions = recon.get("decisions") or {}
    for did, dec in decisions.items():
        if norm(did) in keys:
            rec = {"slug": did, "retiredAt": datetime.datetime.now().isoformat(),
                   "source": "retire-confirmed-decline.sh"}
            rec.update(dec if isinstance(dec, dict) else {"decision": str(dec)})
            records.append(rec)
    for entry in (recon.get("declinedDepartments") or []) + (state.get("declinedDepartments") or []):
        if isinstance(entry, dict) and norm(entry.get("id", "")) in keys:
            rec = {"retiredAt": datetime.datetime.now().isoformat(),
                   "source": "retire-confirmed-decline.sh"}
            rec.update(entry)
            if rec.get("slug") is None:
                rec["slug"] = entry.get("id")
            records.append(rec)
except Exception:
    pass
payload = {"removedWithProvenance": previous_records + [rec for rec in records if not any(old.get("slug") == rec.get("slug") for old in previous_records)], "departments": kept_entries}
# .bak first, then atomic tmp+rename (a crash mid-write never truncates the artifact).
if os.path.isfile(artifact):
    import shutil
    shutil.copy2(artifact, artifact + ".bak")
tmp = artifact + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(payload, f, indent=2)
os.replace(tmp, artifact)
print(f"[retire-confirmed-decline] step 4: chosen artifact rewritten — removed {removed_slugs}, "
      f"appended {len(records)} removed-with-provenance record(s) to retiredDepartments", file=sys.stderr)
PY
  then
    echo "[retire-confirmed-decline] step 4 FAILED (chosen-artifact rewrite)" >&2
    FAILURES=$((FAILURES + 1))
  fi
else
  echo "[retire-confirmed-decline] step 4 SKIPPED: no company dir resolvable" >&2
fi

if [[ "$FAILURES" -eq 0 ]]; then
  source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-workforce-state.sh" || exit 1
  "$WORKFORCE_PYTHON" - "$STATE_FILE" "$TARGETS_JSON" "$COMPANY_ID" "$CC_LANE_PENDING" <<'PYSETTLE'
import sys,json
from datetime import datetime,timezone
from workforce_state import update
path,targets,company_id,cc_pending=sys.argv[1:];targets=json.loads(targets)
cc_lane_pending = cc_pending == '1'
norm=lambda s:''.join(c for c in str(s).lower() if c.isalnum())
keys={norm(t) for t in targets}
def settle(state):
    state['departments']=[d for d in state.get('departments',[]) if norm(d.get('slug') or d.get('id')) not in keys]
    state.setdefault('departmentRetirementReceipts',[]).append({'targets':targets,'companyId':company_id,'buildId':state.get('buildId'),'status':'verified','ccLanePending':cc_lane_pending,'verifiedAt':datetime.now(timezone.utc).isoformat()})
update(path,settle)
PYSETTLE
  [[ "$?" -eq 0 ]] || exit 1
fi

echo "[retire-confirmed-decline] DONE: $TARGETS_JSON retired (archive-only; failures=$FAILURES)" >&2
[[ "$FAILURES" -eq 0 ]] && exit 0 || exit 1
