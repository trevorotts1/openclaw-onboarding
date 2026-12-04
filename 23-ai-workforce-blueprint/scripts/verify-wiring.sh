#!/usr/bin/env bash

# ─── Durable jq resolution (2026-08-17) ──────────────────────────────────────
# The OpenClaw container image does not ship jq, and a jq installed with the
# distro package manager VANISHES on container recreate — the documented
# failure that silently killed owner nudges (fix/jq-hard-dep) and, under
# `set -euo pipefail`, aborts this script outright with rc 127.
#
# ~/.openclaw is a persistent bind mount on container boxes, so a static jq
# kept at ~/.openclaw/bin/jq survives recreate. Prefer PATH's jq when present;
# otherwise fall back to the persistent copy. Prepending a PATH entry cannot
# change any filter's semantics, which is why this is done here rather than by
# hand-translating ~80 jq expressions.
if ! command -v jq >/dev/null 2>&1; then
  for _oc_jq_dir in "${HOME:-/root}/.openclaw/bin" /data/.openclaw/bin; do
    if [ -x "$_oc_jq_dir/jq" ]; then
      PATH="$_oc_jq_dir:$PATH"
      export PATH
      break
    fi
  done
  unset _oc_jq_dir
fi
# ─────────────────────────────────────────────────────────────────────────────

# verify-wiring.sh — v1.0.7 (WIRING GATE: materialized + registered[+runtime-dir] + reachable + connected)
# v1.0.7  2026-08-03  fix(stub-marker false positive + fail-open hole): the MATERIALIZED
#                     check tested the bare substring "[PENDING", which is not a stub
#                     signature — it is a substring of AUTHORED PROSE. Nine canonical
#                     role-library templates ship that prose (the qc-specialist auto-fail
#                     battery line "`[PENDING]` markers in live content", the presentations
#                     slide-copy failure mode, the graphics pricing-gap action), so
#                     fully-instantiated 12-71 KB how-to.md files were failed as unfilled
#                     stubs and the gate blocked completed builds. It ALSO missed a real
#                     stub: a how-to.md carrying only the "how-to.md (stub)" title has no
#                     "[PENDING" at all and passed. Now tests STUB_MARKERS — the two
#                     signatures the stub writers emit — which is the same predicate
#                     build-workforce.py:6541 uses for PENDING-SOPS.md. Both directions
#                     are proven in test-wiring-gate-role-dir-walk.sh section E.
# v1.0.6  2026-08-03  fix(two unpassable assertions): (1) MATERIALIZED counted every
#                     department subdirectory as a role, including the runtime dirs our
#                     OWN builder creates for EVERY department — memory/ and
#                     devils-advocate/ (build-workforce.create_department_workspace),
#                     plus scripts/ and conversational-logs/. None has a how-to.md, so
#                     every department failed rc=2 and, since only a passing wiring gate
#                     may mark a department or the build done, no build could complete.
#                     New is_non_role_dir() filters them BEFORE the walk (exact
#                     case-insensitive basename match, so 16-devils-advocate-marketing/
#                     and 19-sop-writer/ are still checked as real roles), and ROLE_COUNT
#                     now reflects real roles only. (2) REACHABLE demanded a
#                     Director/Head/Lead/Architect/Chief role folder from two canonical
#                     departments whose OWN canonical roster defines none —
#                     master-orchestrator ("Single Occupant — No Sub-Roles") and bugs
#                     (3 flat specialists). dept_entry_point_override() names the
#                     roster's declared entry point for exactly those two; the folder
#                     must exist on disk, so it is a rename and never a bypass. Every
#                     other department without a director-class role still FAILS.
# v1.0.5  2026-06-26  fix(Gap E): REGISTERED check now also asserts the per-dept RUNTIME
#                     agent dir $OC_ROOT/agents/dept-<slug>/ exists — the directory the
#                     gateway dispatcher keys task routing on. Verified on a live box
#                     (2026-06-26): state .id "coaching" -> runtime dir
#                     $HOME/.openclaw/agents/dept-coaching/ (holds sessions/); the dir
#                     name is the agent id "dept-<slug>". When that dir is ABSENT the
#                     dispatcher SILENTLY falls back to agent:main (the CEO), so a dept
#                     could pass openclaw.json registration yet have every task misroute
#                     to the CEO. The new sub-assertion FAILS LOUD (exit 3, registration
#                     category) so a dept can never pass wiring while still misrouting. It
#                     runs independent of openclaw.json presence (the dispatcher reads the
#                     dir, not the config, at routing time) and has a case-insensitive
#                     fallback for mixed-case slugs (e.g. AI-Workforce-Build-Office) on a
#                     case-sensitive filesystem.
# v1.0.4  2026-06-25  feat: connection-point resolver now (a) honors an optional
#                     "cfg_key_aliases" array on a hook — a required hook PASSES when the
#                     canonical cfg_key OR any alias resolves (mirrors the GHL upload tool
#                     ghl_media.py, which reads GOHIGHLEVEL_API_KEY then the legacy GHL_API_KEY,
#                     and GOHIGHLEVEL_LOCATION_ID then GHL_LOCATION_ID), so renaming the manifest
#                     to the canonical names never breaks a working upload that set the legacy
#                     alias; and (b) honors an optional "assert_contains_dept": true on a hook —
#                     after the hook's cfg_key resolves to a JSON file path, the resolved file
#                     must exist AND contain an entry for THIS dept's slug (Command Center
#                     departments.json board-entry assertion). The dept slug is passed to the
#                     python checker as a third arg.
# v1.0.3  2026-06-20  fix: materialization walker no longer mis-classifies a NAMED-SET
#                     `sops/` SOP-library container (graphics/presentations/quality-control/
#                     openclaw-maintenance) as an unmaterialized role. Such a `sops/` dir
#                     holds 40+ real SOP--*.md / SOP-DIU-*.md docs + a small [PENDING] stub
#                     how-to.md; the old walker returned rc=2 (`<dept>/sops:stub-NNNNB`),
#                     blocking ZHC closeout for every client with named-set SOP depts even
#                     though the SOP content is fully substantive (prove-floor PASSES). New
#                     is_sops_library_dir() recognizes and SKIPS the library container.
# v1.0.2  2026-06-15  fix: .departments[].slug -> .id (runtime state uses .id, not .slug);
#                     add guard: ALL_DEPTS empty when state HAS departments = HARD FAIL not
#                     a vacuous pass; fix state-write jq ($d.slug -> $d.id) so wiringStatus
#                     is actually written back to the correct department entry.
# v1.0.1  2026-06-15  fix: replace mapfile (bash 4+ only) with portable while-read loop so
#                     the script runs correctly when invoked from a zsh parent on Mac clients.
#
# HARD POST-INSTALL GATE for every department added to a live workforce.
#
# WHAT THIS ENFORCES:
#   A department is NOT done until ALL of the following are true for every
#   materialized role inside it:
#     (a) MATERIALIZED  — the role folder exists with a real how-to.md
#                          (>= 3KB, no unfilled-stub marker, library-filled flag set)
#     (b) REGISTERED    — the department agent is present in openclaw.json
#                          agents.list AND its workspace path resolves on disk
#                          AND its RUNTIME agent dir $OC_ROOT/agents/dept-<slug>/
#                          exists (the dir the dispatcher keys routing on — when
#                          absent the gateway silently falls back to the CEO)
#     (c) REACHABLE     — the department has a Director-class entry point role
#                          (a folder whose slug contains "director", "head",
#                           "lead", or "architect" if no director exists)
#     (d) CONNECTION POINTS — each dept has a connection-manifest.json listing
#                          the external hooks it needs (e.g. Kie API path,
#                          GHL media hook, delivery destinations); every listed
#                          key that is marked "required" must resolve to a
#                          non-empty value in openclaw.json or the manifest
#                          itself.
#
# FAIL-LOUD CONTRACT:
#   Exits non-zero on ANY failure. Prints exactly which dept + role + assertion
#   failed. NEVER silently passes a stub. Writes wiringStatus per-dept to
#   .workforce-build-state.json (atomic).
#
# EXIT CODES:
#   0  — ALL depts pass (materialized + registered + reachable + connected)
#   2  — one or more roles NOT materialized (stub / empty how-to.md)
#   3  — one or more depts NOT registered (agent missing from openclaw.json,
#         workspace path missing on disk, or RUNTIME agent dir
#         $OC_ROOT/agents/dept-<slug>/ missing — would misroute to the CEO)
#   4  — one or more depts NOT reachable (no Director / head / lead entry point)
#   5  — one or more connection-point assertions FAILED
#   6  — mixed failures (multiple categories)
#   9  — fatal precondition (jq/python3 missing, no state file, no config)
#
# USAGE:
#   bash verify-wiring.sh                    # check all depts
#   bash verify-wiring.sh --all              # same as above
#   bash verify-wiring.sh --dept graphics    # check a single dept
#   bash verify-wiring.sh --dept graphics --dept presentations
#
# WIRING in the add/resume path:
#   - add-role.sh     — calls this at the end (single dept)
#   - resume-workforce-build.sh — calls this on all depts; fires [WIRING-RESUME]
#                        self-ping while any dept wiringStatus != done
#   - build-workforce.py — calls this before writing buildCompletedAt
#
# PRD: REPORT.md §PART 2 — enforce "department added = materialized + registered
#      + reachable + connection-points-verified; ONLY a passing wiring gate may
#      mark a dept done."
#
# v1.0.0  2026-06-14  Initial implementation; fleet-wide stub-dept fix.
# v1.0.1  2026-06-15  fix/gate-scripts-bash-portability: replace mapfile with while-read.
# v1.0.2  2026-06-15  fix/gate-and-resume-correctness: .id field fix + ALL_DEPTS empty guard.
# v1.0.3  2026-06-20  fix/named-set-sops-library-walker: skip `sops/` SOP-library containers.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# ---- Platform detection -------------------------------------------------------
if [[ -d /data/.openclaw ]]; then
  OC_ROOT=/data/.openclaw
elif [[ -d "$HOME/.openclaw" ]]; then
  OC_ROOT="$HOME/.openclaw"
else
  echo "[verify-wiring] FATAL: no OpenClaw root at /data/.openclaw or \$HOME/.openclaw" >&2
  exit 9
fi

# One rule for the state file: WORKFORCE_BUILD_STATE_FILE, then ZHC_STATE_FILE,
# then WORKFORCE_BUILD_STATE_PATH, then this script's own default.
STATE_FILE="${WORKFORCE_BUILD_STATE_FILE:-${ZHC_STATE_FILE:-${WORKFORCE_BUILD_STATE_PATH:-$OC_ROOT/workspace/.workforce-build-state.json}}}"
OPENCLAW_CFG="$OC_ROOT/openclaw.json"

# B3: default — missing config is a HARD FAIL (not advisory)
ALLOW_MISSING_CONFIG="${ALLOW_MISSING_CONFIG:-0}"

# ---- Args --------------------------------------------------------------------
FILTER_DEPTS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dept)   FILTER_DEPTS+=("${2:-}"); shift 2 ;;
    --all)    shift ;;
    --allow-missing-config) ALLOW_MISSING_CONFIG=1; shift ;;
    -h|--help)
      sed -n '2,50p' "$0"
      exit 0
      ;;
    *)
      echo "[verify-wiring] WARN: unknown arg '$1' (ignored)" >&2
      shift
      ;;
  esac
done

# ---- Preconditions -----------------------------------------------------------
if ! command -v jq >/dev/null 2>&1; then
  echo "[verify-wiring] FATAL: jq not installed" >&2; exit 9
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "[verify-wiring] FATAL: python3 not installed" >&2; exit 9
fi
if [[ ! -f "$STATE_FILE" ]]; then
  echo "[verify-wiring] FATAL: no state file at $STATE_FILE" >&2; exit 9
fi
if [[ ! -f "$OPENCLAW_CFG" ]]; then
  echo "[verify-wiring] WARN: openclaw.json not found at $OPENCLAW_CFG — registration checks will be advisory" >&2
fi

now_iso() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# ---- Collect dept list from state --------------------------------------------
# Portable replacement for `mapfile -t ALL_DEPTS < <(...)` (mapfile is bash 4+ only;
# Mac ships bash 3.2 and callers may be zsh-parented). while-read works in bash 3.2+.
#
# BUG FIX (v1.0.2): runtime .workforce-build-state.json stores departments with field
# "id" not "slug" (the schema name). Using .slug produced an always-empty ALL_DEPTS,
# causing the gate to WARN and exit 0 vacuously — a false pass.  Use .id instead.
# BU-51: accept either field — `.id // .slug` — because a department entry may be
# keyed by slug only; a slug-only state file used to hard-fail here.
ALL_DEPTS=()
while IFS= read -r _dept_line; do
  [[ -n "$_dept_line" ]] && ALL_DEPTS+=("$_dept_line")
done < <(jq -r '.departments[]? | (.id // .slug // empty)' "$STATE_FILE" 2>/dev/null || true)

if [[ ${#ALL_DEPTS[@]} -eq 0 ]]; then
  # Guard: if the state file has a non-empty departments array but we got no IDs,
  # that is a BUG (wrong field name or unreadable state) — hard-fail, not a vacuous pass.
  _raw_dept_count=$(jq -r '(.departments // []) | length' "$STATE_FILE" 2>/dev/null || echo 0)
  if (( _raw_dept_count > 0 )); then
    echo "[verify-wiring] FATAL: state file has ${_raw_dept_count} department(s) but neither .id nor .slug was present on them — schema mismatch or corrupted state. Aborting to prevent a vacuous false pass." >&2
    exit 9
  fi
  echo "[verify-wiring] WARN: no departments found in state file — nothing to check" >&2
  exit 0
fi

# Apply filter if --dept provided
DEPTS_TO_CHECK=()
if [[ ${#FILTER_DEPTS[@]} -gt 0 ]]; then
  for wanted in "${FILTER_DEPTS[@]}"; do
    for d in "${ALL_DEPTS[@]}"; do
      [[ "$d" == "$wanted" ]] && DEPTS_TO_CHECK+=("$d")
    done
  done
  if [[ ${#DEPTS_TO_CHECK[@]} -eq 0 ]]; then
    echo "[verify-wiring] FATAL: none of the requested depts found in state: ${FILTER_DEPTS[*]}" >&2
    exit 9
  fi
else
  DEPTS_TO_CHECK=("${ALL_DEPTS[@]}")
fi

# ---- Resolve the departments tree (v1.0.6) -----------------------------------
# BUG (pre-v1.0.6): this was a single unvalidated guess —
#     WORKSPACE_ROOT = state.workspaceRoot, else dirname(STATE_FILE)
#     DEPTS_DIR      = $WORKSPACE_ROOT/departments
# `workspaceRoot` is NOT written into build-state on every path, so the fallback
# fired routinely and pinned the tree to $OC_ROOT/workspace/departments. On a box
# whose workforce lives in a company-shaped tree (clawd/zero-human-company/<slug>/
# departments) the gate then measured a tree the client's agents never use and
# reported every department "dept dir does not exist" — a confident verdict about
# the wrong directory. Because wiringStatus feeds refresh-build-state-from-index.py
# (references/DONE-IS-GATED.md), a wrong-tree measurement propagates into the
# per-department status write.
#
# Now the tree is DETECTED from evidence and the choice is PROVEN before use: each
# candidate is scored by how many of the departments named in build-state actually
# resolve to a directory inside it, and the best-scoring candidate wins. If NO
# candidate contains a single named department we abort with the precondition exit
# (9) instead of emitting a confident wrong answer. That is the important property:
# this can turn a wrong measurement into a loud "cannot measure", never a failing
# department into a passing one.
#
# UPSTREAM COMPANION FIX (outside this file, flagged deliberately): `workspaceRoot`
# should be written into .workforce-build-state.json at interview time. While it is
# absent, detection is the only honest option available to this gate.
#
# Candidate order is preference, not authority — the score decides:
#   0. the LIVE departments tree                (BU-58: the folder _qc_paths
#                                                resolves, printed first here)
#   1. state.workspaceRoot/departments          (explicit, when present)
#   2. $OC_ROOT/workspace/departments           (the tree the floor-fill repair
#                                                pipeline maintains — see
#                                                _qc_paths.live_departments_dir)
#   3. <root>/clawd/zero-human-company/<slug>/departments  for the company slug
#                                                recorded in build-state
#   4. any clawd/zero-human-company/*/departments found on disk
DEPT_TREE_CANDIDATES=()
_add_candidate() {
  local c="$1" existing
  [[ -z "$c" || "$c" == "null" ]] && return 0
  [[ -d "$c" ]] || return 0
  for existing in ${DEPT_TREE_CANDIDATES[@]+"${DEPT_TREE_CANDIDATES[@]}"}; do
    [[ "$existing" == "$c" ]] && return 0
  done
  DEPT_TREE_CANDIDATES+=("$c")
}

# BU-58: the live tree goes FIRST. _qc_paths.resolve_live_departments_dir() is the
# ONE definition of "which departments tree is live" (BU-103); its CLI prints that
# folder only when it resolves to an existing directory and prints nothing
# otherwise, so the candidates below stay exactly as they were when it cannot
# answer. The score still decides — this only puts the live tree in the race first.
_LIVE_DEPTS_DIR="$(python3 -B "$SCRIPT_DIR/_qc_paths.py" --print-live-departments-dir 2>/dev/null || true)"
_add_candidate "$_LIVE_DEPTS_DIR"

_STATE_WS_ROOT=$(jq -r '.workspaceRoot // empty' "$STATE_FILE" 2>/dev/null || true)
_add_candidate "$_STATE_WS_ROOT/departments"
_add_candidate "$OC_ROOT/workspace/departments"

_COMPANY_SLUG=$(jq -r '.companySlug // .company.slug // .company // empty' \
  "$STATE_FILE" 2>/dev/null || true)
for _zhc_root in "$HOME/clawd/zero-human-company" "/data/clawd/zero-human-company"; do
  [[ -d "$_zhc_root" ]] || continue
  [[ -n "$_COMPANY_SLUG" && "$_COMPANY_SLUG" != "null" ]] \
    && _add_candidate "$_zhc_root/$_COMPANY_SLUG/departments"
  for _c in "$_zhc_root"/*/departments; do
    _add_candidate "$_c"
  done
done
# Last resort, and only as a candidate to be SCORED like any other.
_add_candidate "$(dirname "$STATE_FILE")/departments"

# resolve_one_dept <depts_dir> <slug> — echo the department's actual directory, or
# nothing. Mirrors create_role_workspaces.resolve_dept_dir() precedence so this
# gate and the builders agree about which directory a slug means:
#   1. the bare id            <root>/<slug>
#   2. the "-dept" suffixed   <root>/<slug>-dept     (a real layout on live boxes)
#   3. a normalized scan      case + separator drift (matters on case-SENSITIVE
#                             Linux boxes, where an exact probe misses `Sales/`)
# Without step 2 a slug like `trading-operations` silently measured ZERO roles on
# a box that stores it as `trading-operations-dept/`.
_norm_dept_key() {
  printf '%s' "$1" \
    | tr '[:upper:]' '[:lower:]' \
    | sed -e 's/^dept[-_]//' -e 's/[-_]dept$//' -e 's/_/-/g' \
          -e 's/--*/-/g' -e 's/^-//' -e 's/-$//'
}
# WF-11: ONE reader for both layouts. department_layout.py already knows the
# flat tree (departments/<specialty>) and the migrated tree
# (departments/<department>/<specialty>), so a specialty resolves to the folder
# its files actually live in either way. Flat probes stay so a "-dept" suffixed
# directory keeps resolving exactly as before.
dept_layout_path() {  # <departments_dir> <specialty> -> real path or nothing
  local root="$1" slug="$2" layout
  layout="$SCRIPT_DIR/department_layout.py"
  [[ -f "$layout" && -d "$root" ]] || return 0
  python3 -B "$layout" --list "$root" 2>/dev/null \
    | awk -F'\t' -v s="$slug" '$2==s {print $3; exit}'
}
resolve_one_dept() {
  local root="$1" slug="$2" target d
  [[ -d "$root" ]] || return 0
  [[ -d "$root/$slug-dept" ]] && { printf '%s' "$root/$slug-dept"; return 0; }
  # The layout path is the REAL folder. Returning the old-path link instead makes
  # `find -type d` see a symlink (find does not follow it from the start point) and
  # read zero role dirs, so the link must never win over the real folder.
  local _layout_path
  _layout_path="$(dept_layout_path "$root" "$slug")"
  [[ -n "$_layout_path" ]] && { printf '%s' "$_layout_path"; return 0; }
  [[ -d "$root/$slug" ]]      && { printf '%s' "$root/$slug"; return 0; }
  target="$(_norm_dept_key "$slug")"
  [[ -z "$target" ]] && return 0
  for d in "$root"/*/; do
    [[ -d "$d" ]] || continue
    if [[ "$(_norm_dept_key "$(basename "$d")")" == "$target" ]]; then
      printf '%s' "${d%/}"
      return 0
    fi
  done
  return 0
}

# real_path <path> — the path with symlinks and "." / ".." resolved, or nothing
# when it does not resolve. Used for the roster-vs-folder comparison below: two
# names for one folder must compare equal, and a path that does not exist must
# never match anything.
real_path() {
  (cd "$1" 2>/dev/null && pwd -P)
}

DEPTS_DIR=""
_BEST_SCORE=-1
for _cand in ${DEPT_TREE_CANDIDATES[@]+"${DEPT_TREE_CANDIDATES[@]}"}; do
  _score=0
  for _d in "${DEPTS_TO_CHECK[@]}"; do
    [[ -n "$(resolve_one_dept "$_cand" "$_d")" ]] && _score=$((_score + 1))
  done
  echo "[verify-wiring] candidate tree: $_cand — resolves $_score/${#DEPTS_TO_CHECK[@]} dept(s)"
  if (( _score > _BEST_SCORE )); then
    _BEST_SCORE=$_score
    DEPTS_DIR="$_cand"
  fi
done

if [[ -z "$DEPTS_DIR" || $_BEST_SCORE -le 0 ]]; then
  echo "[verify-wiring] FATAL: could not resolve a departments tree containing ANY of the" >&2
  echo "                departments named in $STATE_FILE." >&2
  echo "                Departments in state: ${DEPTS_TO_CHECK[*]}" >&2
  if [[ ${#DEPT_TREE_CANDIDATES[@]} -eq 0 ]]; then
    echo "                Candidates probed: (none existed on disk)" >&2
  else
    echo "                Candidates probed:" >&2
    for _cand in "${DEPT_TREE_CANDIDATES[@]}"; do echo "                  - $_cand" >&2; done
  fi
  echo "                Refusing to report a verdict about a tree that does not hold this" >&2
  echo "                workforce — a confident wrong answer here propagates into the" >&2
  echo "                per-department status write (references/DONE-IS-GATED.md)." >&2
  echo "                FIX: set .workspaceRoot in the build-state to the workspace whose" >&2
  echo "                departments/ holds this workforce, then re-run." >&2
  exit 9
fi

WORKSPACE_ROOT="$(dirname "$DEPTS_DIR")"
echo "[verify-wiring] Checking ${#DEPTS_TO_CHECK[@]} dept(s): ${DEPTS_TO_CHECK[*]}"
echo "[verify-wiring] Workspace: $WORKSPACE_ROOT"
echo "[verify-wiring] Departments tree: $DEPTS_DIR (resolved $_BEST_SCORE/${#DEPTS_TO_CHECK[@]} named dept(s))"
echo ""

# ---- Constants ---------------------------------------------------------------
HOW_TO_MIN_BYTES=3072        # 3 KB minimum for a non-stub how-to.md
DIRECTOR_SLUGS=("director" "head" "lead" "architect" "chief")

# ---- Unfilled-stub signatures (v1.0.7) ---------------------------------------
# WHY THIS CHANGED: the old marker was the bare substring "[PENDING", which is not a
# stub signature at all — it is a substring of AUTHORED PROSE. Canonical role-library
# templates legitimately discuss PENDING markers as subject matter:
#   * qc-specialist templates ship the auto-fail battery line
#     "... missing required fields, broken integrations, `[PENDING]` markers in live
#     content, unresolved errors in outputs."
#   * presentations templates ship "has [PENDING] placeholders in more than 10% of
#     slides" and "Document the gap in PRICING.md as a `[PENDING]` entry".
# Nine shipped templates carry that prose, so fully-instantiated 12–71 KB how-to.md
# files were failed as "stubs" and the wiring gate blocked completed builds.
#
# The stub WRITERS in this repo emit exactly two signatures; every real unfilled stub
# carries at least one of them:
#
#   "FILL FROM LIBRARY" — the dash-free tail shared by all three PENDING headers:
#       build-workforce.py:5637        "[PENDING - FILL FROM LIBRARY]"      (hyphen)
#       create_role_workspaces.py:259  "[PENDING — FILL FROM LIBRARY]"      (em dash)
#       add-role.sh:198,377            "[PENDING — FILL FROM LIBRARY]"      (em dash)
#       build-workforce.py:2801        "[PENDING - OWNER-REQUESTED CUSTOM ROLE
#                                       - FILL FROM LIBRARY]"       (owner-requested)
#     Matching the tail catches all three WITHOUT enumerating dash variants — which is
#     what a dash-specific patch misses on the OWNER-REQUESTED form.
#   "how-to.md (stub)" — shared-utils/create-role-workspaces.py:145,
#       23-ai-workforce-blueprint/scripts/create_role_workspaces.py:259,
#       add-role.sh:198,377
#
# This is the SAME predicate build-workforce.py:6541 already uses to build
# PENDING-SOPS.md, so the wiring gate and the pending manifest now agree on what a
# stub is. NO WEAKENING: every stub form this repo can write still FAILS below; only
# authored prose stops false-failing. Matched with grep -F (literal), so the
# unbalanced-bracket class of bug cannot return.
STUB_MARKERS=("FILL FROM LIBRARY" "how-to.md (stub)")

# ---- NON-ROLE department subdirectories (v1.0.6) ------------------------------
# A department directory contains RUNTIME and ARTIFACT subdirectories alongside
# its role folders. None of them is a role, none of them has (or should have) a
# role how-to.md, and every one of them is created by our own code:
#
#   memory/            build-workforce.create_department_workspace() creates it for
#                      EVERY department (it is the dreaming substrate — the
#                      repo-consistency gate asserts its creation, see
#                      qc-assert-repo-consistency.py DREAMING check).
#   devils-advocate/   build-workforce.create_department_workspace() creates it for
#                      EVERY department, holding SOUL.md + SOP.md and no how-to.md.
#   scripts/           dept-level build scripts (the Presentations department ships
#                      one; this gate itself resolves $DEPT_DIR/scripts elsewhere).
#   sops/ / _sops/     NAMED-SET SOP-library containers (also matched structurally
#                      by is_sops_library_dir below, which stays as the tighter test).
#   roles/             flat custom-shape role container (<dept>/roles/*.md), measured
#                      in its own shape by qc-completeness.sh.
#   conversational-logs/  per-contact conversation memory (Skill 38).
#   artifacts/ templates/ assets/ logs/  dept-level output/input containers.
#   intake/            refresh-dept-intake.py mkdirs it in every dept whose library
#                      entry ships one (today: presentations) and mirrors the intake
#                      question bank into it; deck-intake-driver.py reads it.
#   runs/              presentation_job/launcher.py resolve_runs_root(): per-deck run
#                      dirs, <dept>/scripts/../runs.
#   fish-audio/        presentations' Fish Audio tag library, read at
#                      <dept>/fish-audio by scripts/speech_fish_tag.py.
#   release-matrix/    presentations library sibling of scripts/.
#   contract/          rescue-rangers library contract dir.
#
# WHY THIS IS A FIX AND NOT A LOOSENING: before this, the walker below treated
# EVERY subdirectory as a role and failed any without a >=3KB how-to.md. Because
# memory/ and devils-advocate/ are created for every department on every client,
# the MATERIALIZED assertion could never pass for ANY department — and only a
# passing wiring gate may mark a department (or the build) done. Counting a
# runtime directory as an unmaterialized role is a false FAILURE, and a gate that
# cannot pass protects nothing. Real role folders are unaffected: a genuine role
# whose how-to.md is missing, thin, or stub-marked still FAILS exactly as before.
#
# The list is an EXACT (case-insensitive) basename match, so real roster roles
# whose folder name merely CONTAINS one of these words are untouched — e.g.
# 16-devils-advocate-marketing/ and 19-sop-writer/ are still checked as roles.
# Aligned with create_role_workspaces.augment_all_existing_role_folders SKIP_NAMES
# and qc-completeness.sh NONROLE_DIR_NAMES so the three walkers cannot drift.
NON_ROLE_DIR_NAMES=(
  "memory" "devils-advocate" "scripts" "sops" "_sops" "roles"
  "conversational-logs" "artifacts" "templates" "assets" "logs"
  "intake" "runs" "fish-audio" "release-matrix" "contract"
)

# is_non_role_dir <path> — 0 (true) when the directory is NOT a role folder.
# Matches: dot-prefixed, underscore-prefixed, and the exact names above.
is_non_role_dir() {
  local _base _base_lc _n
  _base="$(basename "$1")"
  case "$_base" in
    .*|_*) return 0 ;;
  esac
  _base_lc="$(printf '%s' "$_base" | tr '[:upper:]' '[:lower:]')"
  for _n in "${NON_ROLE_DIR_NAMES[@]}"; do
    [[ "$_base_lc" == "$_n" ]] && return 0
  done
  return 1
}

# ---- Department entry-point overrides (v1.0.6) --------------------------------
# The REACHABLE assertion looks for a Director/Head/Lead/Architect/Chief role
# folder. Two canonical departments DELIBERATELY define no such role in their
# own canonical roster (suggested-roles/), so they could never satisfy a check
# that demands a role their roster omits:
#
#   master-orchestrator — roster: "### Master Orchestrator (Single Occupant —
#                         No Sub-Roles)". The Master Orchestrator IS the top-level
#                         entry point; there is no Director above the CEO.
#   bugs                — roster: 3 flat specialists (bug-intake-clerk,
#                         triage-dedup-analyst, bug-librarian). The Bug Intake
#                         Clerk (Registrar) is the department's single intake point.
#
# This names the roster's DECLARED entry-point role for those departments. It is
# a RENAME, never a bypass: the named role folder must actually EXIST on disk or
# REACHABLE still FAILS. Any OTHER department without a director-class role still
# fails loudly — which is correct, because somebody has to decide its entry point.
dept_entry_point_override() {
  case "$1" in
    master-orchestrator) echo "master-orchestrator" ;;
    bugs)                echo "bug-intake-clerk" ;;
    *)                   echo "" ;;
  esac
}

# ---- Named-set SOP-library detection -----------------------------------------
# v1.0.3 (2026-06-20): NAMED-SET SOP-library departments (graphics, presentations,
# quality-control, openclaw-maintenance) keep their SOP LIBRARY in a `sops/`
# subdirectory holding 40+ real SOP--*.md / SOP-DIU-*.md (and *-sops.md) files plus,
# at most, a small `[PENDING — FILL FROM LIBRARY]` stub how-to.md. The materialization
# walker below iterates EVERY dept subdir as a "role" and fails any whose how-to.md is
# < 3072B. That mis-classified the `sops/` LIBRARY container as an unmaterialized role
# and returned rc=2 (e.g. `graphics/sops:stub-2015B`), blocking ZHC closeout for every
# client with named-set SOP depts — even though the SOP content is fully substantive
# (prove-floor PASSES). This helper recognizes a `sops/` container so it is SKIPPED by
# the role-count / how-to-size check. It is NOT a role and was never meant to be one.
#
# A directory qualifies as a SOP-library container (NOT a role) when BOTH hold:
#   1. its basename is exactly "sops" (case-insensitive), AND
#   2. it contains >= 1 real SOP-library doc — a *.md file whose name (case-insensitive)
#      starts with "SOP-" (covers SOP--*, SOP-DIU-*, SOP-PITCH-*, SOP-IMG-*, sop-*)
#      OR ends with "-sops.md" (the role-suffixed library docs).
# This is deliberately tight: it never skips a real role folder (real roles are never
# named "sops"), and it never skips an empty `sops/` shell (which has no SOP docs).
is_sops_library_dir() {
  local _d="$1"
  local _base
  _base="$(basename "$_d")"
  # case-insensitive exact match on the folder name "sops"
  case "$(printf '%s' "$_base" | tr '[:upper:]' '[:lower:]')" in
    sops) : ;;
    *) return 1 ;;
  esac
  # must contain at least one real SOP-library doc to count as a library
  local _f _fn _fnl
  for _f in "$_d"/*.md; do
    [[ -e "$_f" ]] || continue
    _fn="$(basename "$_f")"
    _fnl="$(printf '%s' "$_fn" | tr '[:upper:]' '[:lower:]')"
    if [[ "$_fnl" == sop-* || "$_fnl" == *-sops.md ]]; then
      return 0
    fi
  done
  return 1
}

# ---- Aggregate failure tracking ----------------------------------------------
FAIL_MATERIALIZED=()
FAIL_REGISTERED=()
FAIL_REACHABLE=()
FAIL_CONNECTION=()

# ---- Per-dept results (JSON) for state update ---------------------------------
DEPT_RESULTS_JSON="{}"

# ==============================================================================
# MAIN LOOP — iterate over departments
# ==============================================================================
for DEPT_SLUG in "${DEPTS_TO_CHECK[@]}"; do

  # v1.0.6: suffix/case/separator-tolerant, mirroring
  # create_role_workspaces.resolve_dept_dir(). A slug stored on disk as
  # `<slug>-dept/` used to resolve to a non-existent bare path and measure ZERO
  # roles, which then tripped the materialization gate for a department that was
  # fully built. Falls back to the bare path so the "dept dir does not exist"
  # diagnostic below still names the path an operator would expect.
  DEPT_DIR="$(resolve_one_dept "$DEPTS_DIR" "$DEPT_SLUG")"
  [[ -z "$DEPT_DIR" ]] && DEPT_DIR="$DEPTS_DIR/$DEPT_SLUG"
  DEPT_FAIL=0
  DEPT_WIRING_FAIL_REASONS=()

  echo "--- dept: $DEPT_SLUG ---"

  # --------------------------------------------------------------------------
  # (a) MATERIALIZATION CHECK
  # Every role folder under the dept must have a real how-to.md.
  # "Real" = exists + >= HOW_TO_MIN_BYTES + no unfilled-stub marker (STUB_MARKERS).
  # --------------------------------------------------------------------------
  MAT_PASS=1
  MAT_GAPS=()

  if [[ ! -d "$DEPT_DIR" ]]; then
    echo "  [MATERIALIZED] FAIL: dept dir does not exist at $DEPT_DIR" >&2
    MAT_PASS=0
    MAT_GAPS+=("dept dir missing")
    FAIL_MATERIALIZED+=("$DEPT_SLUG:dept-dir-missing")
  else
    # Collect the department's ROLE folders. v1.0.6: RUNTIME/ARTIFACT subdirectories
    # (memory/, devils-advocate/, scripts/, conversational-logs/, ...) are filtered
    # out HERE rather than mid-loop, so ROLE_COUNT is the real role count and the
    # "zero role dirs" assertion below cannot be satisfied by runtime dirs alone.
    ROLE_DIRS=()
    SKIPPED_NON_ROLE=()
    while IFS= read -r -d '' rd; do
      if is_non_role_dir "$rd"; then
        SKIPPED_NON_ROLE+=("$(basename "$rd")")
        continue
      fi
      # v1.0.3: a NAMED-SET `sops/` SOP-library container is NOT a role. Skip it so
      # its (legitimately small / [PENDING]) stub how-to.md never trips the role
      # materialization gate. The SOP content lives in the SOP--*.md / SOP-DIU-*.md
      # files inside it, which prove-floor verifies separately.
      if is_sops_library_dir "$rd"; then
        _sop_lib_count=$(find "$rd" -maxdepth 1 -name '*.md' -type f 2>/dev/null | wc -l | tr -d ' ')
        SKIPPED_NON_ROLE+=("$(basename "$rd")(${_sop_lib_count} SOP docs)")
        continue
      fi
      ROLE_DIRS+=("$rd")
    done < <(find "$DEPT_DIR" -maxdepth 1 -mindepth 1 -type d -print0 2>/dev/null | sort -z)

    ROLE_COUNT=${#ROLE_DIRS[@]}
    echo "  [MATERIALIZED] dept dir exists. Role dirs found: $ROLE_COUNT"
    if [[ ${#SKIPPED_NON_ROLE[@]} -gt 0 ]]; then
      echo "  [MATERIALIZED] SKIP (not roles, no how-to.md expected): ${SKIPPED_NON_ROLE[*]}"
    fi

    # ponytail: bash-3.2-safe empty-array expansion (set -u treats "${A[@]}" on an
    # empty array as unbound); upgrade path is dropping bash 3.2 / older macOS shells.
    for ROLE_DIR in ${ROLE_DIRS[@]+"${ROLE_DIRS[@]}"}; do
      ROLE_SLUG="$(basename "$ROLE_DIR")"
      HOW_TO="$ROLE_DIR/how-to.md"
      if [[ ! -f "$HOW_TO" ]]; then
        echo "  [MATERIALIZED] FAIL: $ROLE_SLUG — how-to.md missing" >&2
        MAT_PASS=0
        MAT_GAPS+=("$ROLE_SLUG:no-how-to-md")
        FAIL_MATERIALIZED+=("$DEPT_SLUG/$ROLE_SLUG:no-how-to-md")
        continue
      fi
      FILE_SIZE=$(wc -c < "$HOW_TO" 2>/dev/null || echo 0)
      if (( FILE_SIZE < HOW_TO_MIN_BYTES )); then
        echo "  [MATERIALIZED] FAIL: $ROLE_SLUG — how-to.md too small (${FILE_SIZE}B < ${HOW_TO_MIN_BYTES}B stub threshold)" >&2
        MAT_PASS=0
        MAT_GAPS+=("$ROLE_SLUG:stub-${FILE_SIZE}B")
        FAIL_MATERIALIZED+=("$DEPT_SLUG/$ROLE_SLUG:stub-${FILE_SIZE}B")
        continue
      fi
      # v1.0.6 fix (kept): match with grep -F. As a basic regex a leading "[" opens an
      # UNBALANCED bracket expression, so `grep -q` errored (rc=2) instead of matching,
      # the `if` read that as false, and this assertion NEVER fired — a fail-OPEN hole.
      # -F makes every marker a literal-string match.
      # v1.0.7 fix: test the REAL stub signatures (STUB_MARKERS) instead of the bare
      # "[PENDING" substring, which also matched authored prose. See STUB_MARKERS above.
      _STUB_HIT=""
      for _SM in "${STUB_MARKERS[@]}"; do
        if grep -qF -- "$_SM" "$HOW_TO" 2>/dev/null; then _STUB_HIT="$_SM"; break; fi
      done
      if [[ -n "$_STUB_HIT" ]]; then
        echo "  [MATERIALIZED] FAIL: $ROLE_SLUG — how-to.md carries the unfilled-stub marker \"$_STUB_HIT\"" >&2
        MAT_PASS=0
        MAT_GAPS+=("$ROLE_SLUG:pending-placeholder")
        FAIL_MATERIALIZED+=("$DEPT_SLUG/$ROLE_SLUG:pending-placeholder")
        continue
      fi
      echo "  [MATERIALIZED] OK:   $ROLE_SLUG (${FILE_SIZE}B)"
    done

    if [[ $ROLE_COUNT -eq 0 ]]; then
      echo "  [MATERIALIZED] FAIL: zero role dirs in $DEPT_DIR" >&2
      MAT_PASS=0
      MAT_GAPS+=("no-role-dirs")
      FAIL_MATERIALIZED+=("$DEPT_SLUG:no-role-dirs")
    fi
  fi

  [[ $MAT_PASS -eq 0 ]] && DEPT_FAIL=1 && DEPT_WIRING_FAIL_REASONS+=("materialized:${MAT_GAPS[*]}")

  # --------------------------------------------------------------------------
  # (b) REGISTRATION CHECK
  # The dept's agent must appear in openclaw.json agents.list AND the
  # registered workspace path must resolve to a real directory on disk.
  # --------------------------------------------------------------------------
  REG_PASS=1
  REG_GAPS=()

  if [[ -f "$OPENCLAW_CFG" ]]; then
    # Both roster shapes: agents.entries keys (OpenClaw 2026.9.x) + agents.list[].id
    AGENT_IDS_IN_CFG=$(jq -r '((.agents.entries // {}) | keys[]), (.agents.list[]?.id // empty)' "$OPENCLAW_CFG" 2>/dev/null || true)
    # The dept agent id is typically "dept-<slug>"
    EXPECTED_AGENT_ID="dept-${DEPT_SLUG}"
    # BU-75 (WF-093, WF-089): the roster id is not always "dept-<slug>". A box
    # may register the department under an owner-chosen id ("marketing-lead")
    # whose workspace IS the department folder. That entry is this department's
    # registration: measuring it as "agent-not-in-config" failed a department
    # that was wired correctly, and the runtime-dir check then failed too.
    # Only when the canonical id is ABSENT do we match on workspace identity;
    # a canonical "dept-<slug>" entry always wins so the existing behaviour is
    # unchanged wherever it already worked.
    EFFECTIVE_AGENT_ID="$EXPECTED_AGENT_ID"
    if ! echo "$AGENT_IDS_IN_CFG" | grep -qx "$EXPECTED_AGENT_ID"; then
      _DEPT_DIR_REAL="$(real_path "$DEPT_DIR")"
      if [[ -n "$_DEPT_DIR_REAL" ]]; then
        while IFS=$'\t' read -r _roster_id _roster_ws; do
          [[ -n "$_roster_id" ]] || continue
          [[ -n "$_roster_ws" && "$_roster_ws" != "null" ]] || continue
          _roster_ws_real="$(real_path "$_roster_ws")"
          if [[ -n "$_roster_ws_real" && "$_roster_ws_real" == "$_DEPT_DIR_REAL" ]]; then
            EFFECTIVE_AGENT_ID="$_roster_id"
            echo "  [REGISTERED]   OK:   registered as $_roster_id (its workspace is this department folder; $EXPECTED_AGENT_ID is not in the roster)"
            break
          fi
        done < <(jq -r '((.agents.entries // {}) | to_entries[] | [.key, (.value.workspace // "")] | @tsv),
                        (.agents.list[]? | [(.id // ""), (.workspace // "")] | @tsv)' \
                 "$OPENCLAW_CFG" 2>/dev/null || true)
      fi
    fi
    if echo "$AGENT_IDS_IN_CFG" | grep -qx "$EFFECTIVE_AGENT_ID"; then
      # Also verify workspace path resolves
      REG_WORKSPACE=$(jq -r --arg aid "$EFFECTIVE_AGENT_ID" \
        '(.agents.entries[$aid].workspace? // ([.agents.list[]? | select(.id==$aid) | .workspace][0])) // empty' \
        "$OPENCLAW_CFG" 2>/dev/null || true)
      if [[ -n "$REG_WORKSPACE" && "$REG_WORKSPACE" != "null" ]]; then
        if [[ -d "$REG_WORKSPACE" ]]; then
          echo "  [REGISTERED]   OK:   agent $EFFECTIVE_AGENT_ID → workspace $REG_WORKSPACE"
        else
          echo "  [REGISTERED]   FAIL: agent $EFFECTIVE_AGENT_ID registered but workspace path does not exist: $REG_WORKSPACE" >&2
          REG_PASS=0
          REG_GAPS+=("workspace-path-missing:$REG_WORKSPACE")
          FAIL_REGISTERED+=("$DEPT_SLUG:workspace-path-missing")
        fi
      else
        echo "  [REGISTERED]   FAIL: agent $EFFECTIVE_AGENT_ID registered but has no workspace path" >&2
        REG_PASS=0
        REG_GAPS+=("no-workspace-path")
        FAIL_REGISTERED+=("$DEPT_SLUG:no-workspace-path")
      fi
    else
      echo "  [REGISTERED]   FAIL: agent '$EXPECTED_AGENT_ID' not found in openclaw.json agents.entries / agents.list" >&2
      REG_PASS=0
      REG_GAPS+=("agent-not-in-config")
      FAIL_REGISTERED+=("$DEPT_SLUG:agent-not-in-config")
    fi
  else
    # B3: Missing config is a HARD FAIL by default (unless --allow-missing-config)
    if [[ "${ALLOW_MISSING_CONFIG:-0}" == "1" ]]; then
      echo "  [REGISTERED]   SKIP: openclaw.json not found (--allow-missing-config set)" >&2
    else
      echo "  [REGISTERED]   FAIL: openclaw.json not found at $OPENCLAW_CFG — registration cannot be verified (HARD FAIL). Pass --allow-missing-config to skip in config-less contexts." >&2
      REG_PASS=0
      REG_GAPS+=("openclaw-json-missing")
      FAIL_REGISTERED+=("$DEPT_SLUG:openclaw-json-missing")
      DEPT_FAIL=1
    fi
  fi

  # --------------------------------------------------------------------------
  # (b2) RUNTIME-DIR CHECK (Gap E) — part of REGISTERED
  # The gateway dispatcher keys per-task routing on the RUNTIME agent dir
  #   $OC_ROOT/agents/<agent-id>/   where <agent-id> == dept-<slug>
  # (verified on a live box 2026-06-26: state .id "coaching" ->
  #  $HOME/.openclaw/agents/dept-coaching/, which holds sessions/). If that dir
  # is ABSENT the dispatcher SILENTLY falls back to agent:main (the CEO): the
  # dept passes openclaw.json registration + workspace-path checks yet every
  # task routed to it lands on the CEO. This assertion makes that impossible —
  # a missing runtime dir is a REGISTERED failure (exit 3). It runs regardless
  # of openclaw.json presence because the dispatcher reads the dir, not the
  # config, at routing time. A case-insensitive fallback covers mixed-case
  # slugs (e.g. AI-Workforce-Build-Office) on a case-sensitive filesystem.
  # BU-75: the dispatcher keys on the id the department is REGISTERED under, so
  # when the roster serves this folder under another id (matched by workspace
  # above) the runtime dir is $OC_ROOT/agents/<that id>/, not dept-<slug>.
  RUNTIME_AGENT_ID="${EFFECTIVE_AGENT_ID:-dept-${DEPT_SLUG}}"
  RUNTIME_DIR="$OC_ROOT/agents/$RUNTIME_AGENT_ID"
  if [[ -d "$RUNTIME_DIR" ]]; then
    echo "  [RUNTIME-DIR]  OK:   $RUNTIME_DIR exists (dispatcher entry point)"
  else
    RUNTIME_DIR_CI=""
    if [[ -d "$OC_ROOT/agents" ]]; then
      _want_lc="$(printf '%s' "$RUNTIME_AGENT_ID" | tr '[:upper:]' '[:lower:]')"
      while IFS= read -r _cand; do
        [[ -d "$_cand" ]] || continue
        if [[ "$(printf '%s' "$(basename "$_cand")" | tr '[:upper:]' '[:lower:]')" == "$_want_lc" ]]; then
          RUNTIME_DIR_CI="$_cand"; break
        fi
      done < <(find "$OC_ROOT/agents" -maxdepth 1 -mindepth 1 -type d 2>/dev/null)
    fi
    if [[ -n "$RUNTIME_DIR_CI" ]]; then
      echo "  [RUNTIME-DIR]  OK:   $RUNTIME_DIR_CI exists (case-insensitive match for $RUNTIME_AGENT_ID)"
    else
      echo "  [RUNTIME-DIR]  FAIL: no runtime agent dir at $RUNTIME_DIR — the gateway dispatcher will SILENTLY fall back to agent:main (the CEO) for every task routed to '$DEPT_SLUG'. This dept is NOT wired." >&2
      echo "                       FIX: re-run build-workforce.py (or add-role.sh) so the agent registers and its runtime dir materializes, then re-check." >&2
      REG_PASS=0
      REG_GAPS+=("runtime-agent-dir-missing:$RUNTIME_DIR")
      FAIL_REGISTERED+=("$DEPT_SLUG:runtime-agent-dir-missing")
    fi
  fi

  [[ $REG_PASS -eq 0 ]] && DEPT_FAIL=1 && DEPT_WIRING_FAIL_REASONS+=("registered:${REG_GAPS[*]}")

  # --------------------------------------------------------------------------
  # (c) REACHABILITY CHECK
  # The dept must have at least one Director/Head/Lead/Architect role — the
  # entry-point role that the orchestrator dispatches tasks to first.
  # --------------------------------------------------------------------------
  REACH_PASS=0
  REACH_ENTRY=""

  if [[ -d "$DEPT_DIR" ]]; then
    for rd in "$DEPT_DIR"/*/; do
      [[ -d "$rd" ]] || continue
      rslug="$(basename "$rd")"
      # v1.0.6: runtime/artifact dirs are not roles and can never be an entry point.
      is_non_role_dir "$rd" && continue
      for entry_kw in "${DIRECTOR_SLUGS[@]}"; do
        if [[ "$rslug" == *"$entry_kw"* ]]; then
          REACH_PASS=1
          REACH_ENTRY="$rslug"
          break 2
        fi
      done
    done

    # v1.0.6: no director-class role — fall back to the department's DECLARED
    # entry-point role for the two canonical departments whose own roster defines
    # none (see dept_entry_point_override). The named folder must EXIST on disk,
    # so this can never turn a genuinely unreachable department into a pass.
    if [[ $REACH_PASS -eq 0 ]]; then
      REACH_OVERRIDE="$(dept_entry_point_override "$DEPT_SLUG")"
      if [[ -n "$REACH_OVERRIDE" ]]; then
        for rd in "$DEPT_DIR"/*/; do
          [[ -d "$rd" ]] || continue
          rslug="$(basename "$rd")"
          is_non_role_dir "$rd" && continue
          # Compare on the slug with any canonical NN- role-number prefix stripped.
          rslug_bare="${rslug#[0-9][0-9]-}"
          if [[ "$rslug_bare" == "$REACH_OVERRIDE" || "$rslug" == "$REACH_OVERRIDE" ]]; then
            REACH_PASS=1
            REACH_ENTRY="$rslug (declared entry point for '$DEPT_SLUG'; roster defines no Director-class role)"
            break
          fi
        done
        if [[ $REACH_PASS -eq 0 ]]; then
          echo "  [REACHABLE]    note: '$DEPT_SLUG' declares '$REACH_OVERRIDE' as its entry point but that role folder is not on disk" >&2
        fi
      fi
    fi

    if [[ $REACH_PASS -eq 1 ]]; then
      echo "  [REACHABLE]    OK:   entry point role = $REACH_ENTRY"
    else
      echo "  [REACHABLE]    FAIL: no Director/Head/Lead/Architect role found in $DEPT_DIR" >&2
      echo "                       The orchestrator has no entry point into this department." >&2
      FAIL_REACHABLE+=("$DEPT_SLUG:no-entry-point-role")
      DEPT_FAIL=1
      DEPT_WIRING_FAIL_REASONS+=("reachable:no-entry-point-role")
    fi
  else
    echo "  [REACHABLE]    SKIP: dept dir missing (already failed materialization)" >&2
  fi

  # --------------------------------------------------------------------------
  # (d) CONNECTION POINTS CHECK
  # Look for connection-manifest.json in the dept's template source directory
  # (templates/role-library/<dept>/connection-manifest.json).
  # If present, assert every required key resolves to a non-empty string in
  # openclaw.json or in the manifest itself (env var expansion supported).
  # If absent, the dept is advisory-only (not all depts have external hooks).
  # --------------------------------------------------------------------------
  CONN_PASS=1
  CONN_GAPS=()
  MANIFEST_DIR="$SKILL_DIR/templates/role-library/$DEPT_SLUG"
  MANIFEST_FILE="$MANIFEST_DIR/connection-manifest.json"

  if [[ -f "$MANIFEST_FILE" ]]; then
    echo "  [CONNECTION]   manifest found: $MANIFEST_FILE"
    # Python does the heavy lifting: parse manifest, check each required hook
    CONN_RESULT=$(python3 - "$MANIFEST_FILE" "$OPENCLAW_CFG" "$DEPT_SLUG" <<'PYEOF' 2>&1
import json, os, sys
from pathlib import Path

manifest_path = sys.argv[1]
cfg_path = sys.argv[2] if len(sys.argv) > 2 else ""
dept_slug = sys.argv[3] if len(sys.argv) > 3 else ""

try:
    manifest = json.loads(Path(manifest_path).read_text())
except Exception as e:
    print(json.dumps({"error": str(e), "gaps": [], "pass": False}))
    sys.exit(0)

# Load openclaw.json for key lookups
cfg = {}
if cfg_path and Path(cfg_path).exists():
    try:
        cfg = json.loads(Path(cfg_path).read_text())
    except Exception:
        pass

def _load_dotenv(path: str) -> dict:
    """Parse a KEY=VALUE .env file into a dict; missing/unreadable file -> {}."""
    vals = {}
    try:
        for line in Path(path).read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k:
                vals[k] = v.strip().strip("'\"")
    except OSError:
        pass
    return vals


# FIX 21: the client secret stores resolve_value falls back to. The old first
# attempt turned `env.vars.X` into `ENV_VARS_X`, a name that never exists — the
# env fallback was dead. Now: os.environ["X"] (the last path segment), then
# ~/.openclaw/secrets/.env and ~/.openclaw/.env, matching the stores the engine
# itself reads (check_agent_env.DEFAULT_STORES).
_FIX21_STORES = (
    os.path.expanduser("~/.openclaw/secrets/.env"),
    os.path.expanduser("~/.openclaw/.env"),
)
_FIX21_DOTENV = {}
for _store in _FIX21_STORES:
    _FIX21_DOTENV.update(_load_dotenv(_store))


def _is_placeholder_inline(value) -> bool:
    """FIX 21: True when the value is a placeholder/empty/trivially
    low-information. Uses shared-utils/secret_helper.is_placeholder when the
    helper is reachable from the manifest path; otherwise the same minimal
    inline gate kie_generate.py carries (FIX 67)."""
    try:
        import importlib.util as _ilu
        repo_root = None
        for anc in (Path(manifest_path).resolve(),
                    *Path(manifest_path).resolve().parents):
            if (anc / "shared-utils" / "secret_helper.py").is_file():
                repo_root = anc
                break
        if repo_root is not None:
            _p = repo_root / "shared-utils" / "secret_helper.py"
            _spec = _ilu.spec_from_file_location("secret_helper_s51", str(_p))
            _mod = _ilu.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
            return bool(_mod.is_placeholder(value))
    except Exception:  # noqa: BLE001 -- broken helper degrades to the inline gate
        pass
    if not value:
        return True
    low = str(value).strip().lower()
    if len(low) < 10:
        return True
    for sub in ("paste_real_token", "your_key_here", "change_me", "changeme",
                "<todo>", "[replace]", "{{", "placeholder", "example_key",
                "todo:", "xxx"):
        if sub in low:
            return True
    if low.startswith("<") and low.endswith(">"):
        return True
    if low.startswith("[") and low.endswith("]"):
        return True
    return False


def resolve_value(key_path: str) -> str:
    """Resolve a dot-path against cfg, or as an env var / secret store, or ''.

    Placeholder values are treated as unresolved at every layer."""
    leaf = (key_path or "").split(".")[-1].strip()
    if leaf:
        for name in (leaf, leaf.upper()):
            env_val = os.environ.get(name, "")
            if env_val and not _is_placeholder_inline(env_val):
                return env_val
        for name in (leaf, leaf.upper()):
            store_val = _FIX21_DOTENV.get(name, "")
            if store_val and not _is_placeholder_inline(store_val):
                return store_val
    # Try dot-path in cfg
    parts = key_path.split(".")
    node = cfg
    for p in parts:
        if isinstance(node, dict) and p in node:
            node = node[p]
        else:
            node = None
            break
    if isinstance(node, str) and node.strip() and not _is_placeholder_inline(node):
        return node
    if isinstance(node, (int, float, bool)):
        return str(node)
    return ""

def resolve_any(keys) -> tuple:
    """Resolve the first non-empty value across an ordered list of dot-path keys.
    Returns (value, key_that_resolved) or ('', '')."""
    for k in keys:
        if not k:
            continue
        v = resolve_value(k)
        if v:
            return v, k
    return "", ""

def dept_in_departments_json(path: str, slug: str) -> bool:
    """True iff the JSON file at `path` exists and carries an entry for this dept slug.
    Tolerant of common shapes: a top-level list, or a dict with a 'departments' list,
    where each entry is either a string slug or an object with id/slug/name/dept."""
    try:
        data = json.loads(Path(os.path.expanduser(path)).read_text())
    except Exception:
        return False
    want = (slug or "").strip().lower()
    if not want:
        return False
    entries = []
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        for container_key in ("departments", "depts", "items", "list"):
            if isinstance(data.get(container_key), list):
                entries = data[container_key]
                break
        else:
            # dict keyed by slug
            if want in {str(k).strip().lower() for k in data.keys()}:
                return True
    for e in entries:
        if isinstance(e, str) and e.strip().lower() == want:
            return True
        if isinstance(e, dict):
            for field in ("id", "slug", "name", "dept", "key"):
                val = e.get(field)
                if isinstance(val, str) and val.strip().lower() == want:
                    return True
    return False

def _alias_source_keys(alias_source, cfg_key):
    """A hook may name its alias canon by REFERENCE (alias_source, e.g.
    shared-utils/secret_names.json) instead of restating cfg_key_aliases. Expand
    the cfg_key's leaf name into env.vars.<ALIAS> keys from that one canon file
    (FIX 67 secret-name canon). Canon file missing/unreadable -> [] (the canonical
    key is still checked, so a required hook stays fail-closed)."""
    if not alias_source:
        return []
    leaf = (cfg_key or "").split(".")[-1].strip()
    roots = [*Path(manifest_path).resolve().parents,
             Path(os.path.expanduser("~/.openclaw/skills")),
             Path("/data/.openclaw/skills")]
    for anc in roots:
        f = anc / alias_source
        try:
            if f.is_file():
                names = json.loads(f.read_text()).get("canonical_names", {}).get(leaf, [])
                return ["env.vars." + n for n in names if n and n != leaf]
        except Exception:  # noqa: BLE001 -- unreadable canon degrades to canonical key only
            return []
    return []


hooks = manifest.get("connection_points", [])
gaps = []
all_pass = True

for hook in hooks:
    name = hook.get("name", "unnamed")
    required = hook.get("required", False)
    cfg_key = hook.get("cfg_key", "")
    aliases = list(hook.get("cfg_key_aliases", []) or [])
    aliases += [k for k in _alias_source_keys(hook.get("alias_source"), cfg_key) if k not in aliases]
    assert_contains_dept = hook.get("assert_contains_dept", False)
    description = hook.get("description", "")

    if not required:
        continue  # optional hooks are advisory

    # Canonical key first, then any aliases (mirrors the upload tool's read order).
    resolved, resolved_key = resolve_any([cfg_key] + list(aliases))

    if not resolved:
        all_pass = False
        keylist = "/".join([k for k in [cfg_key] + list(aliases) if k]) or "no-cfg-key"
        gaps.append(f"{name}:{keylist}")
        print(f"  connection FAIL: {name} — {description} (keys tried: {keylist}) not resolved", file=sys.stderr)
        continue

    via = "" if resolved_key == cfg_key else f" via alias {resolved_key}"
    print(f"  connection OK:   {name} ({cfg_key}{via}) = resolved")

    # Optional: the resolved value is a path to a departments.json that must list this dept.
    if assert_contains_dept:
        if dept_in_departments_json(resolved, dept_slug):
            print(f"  connection OK:   {name} — dept '{dept_slug}' present in {resolved}")
        else:
            all_pass = False
            gaps.append(f"{name}:dept-not-in-departments-json")
            print(f"  connection FAIL: {name} — dept '{dept_slug}' is NOT seeded in the Command Center departments.json at {resolved!r} (file missing or no matching entry). Seed an entry for '{dept_slug}' so the client can monitor this dept from the dashboard.", file=sys.stderr)

print(json.dumps({"pass": all_pass, "gaps": gaps}))
PYEOF
    )
    CONN_JSON="$(printf '%s\n' "$CONN_RESULT" | grep '^{' | tail -1)"
    CONN_TEXT="$(printf '%s\n' "$CONN_RESULT" | grep -v '^{')"
    printf '%s\n' "$CONN_TEXT" | sed 's/^/  /'
    if [[ -n "$CONN_JSON" ]]; then
      CONN_PASS=$(printf '%s' "$CONN_JSON" | jq -r '.pass // true' 2>/dev/null || echo true)
      CONN_GAP_LIST=$(printf '%s' "$CONN_JSON" | jq -r '(.gaps // []) | join(", ")' 2>/dev/null || echo "")
      if [[ "$CONN_PASS" == "false" ]]; then
        echo "  [CONNECTION]   FAIL: missing required hooks: $CONN_GAP_LIST" >&2
        CONN_GAPS+=("$CONN_GAP_LIST")
        FAIL_CONNECTION+=("$DEPT_SLUG:$CONN_GAP_LIST")
        DEPT_FAIL=1
        DEPT_WIRING_FAIL_REASONS+=("connection:$CONN_GAP_LIST")
      else
        echo "  [CONNECTION]   OK:   all required hooks resolved"
      fi
    fi
  else
    echo "  [CONNECTION]   OK:   no connection-manifest.json for $DEPT_SLUG (no required external hooks defined)"
  fi

  # --------------------------------------------------------------------------
  # (e) PRESENTATIONS-SPECIFIC WIRING ASSERTIONS
  # For the presentations dept, assert the sanctioned front door is in place:
  #   1. presentation-canonical-entry.sh is present AND executable in the dept
  #      scripts dir (the ONE sanctioned build entry point; U025 retired
  #      deck-build-guard.sh and relocated its intake-ledger check into the door).
  #   2. run_signature_deck.py + build_deck.py each contain the front-door
  #      front-door guard (grep for _verify_entry_nonce()).
  # Fail the dept check if any assertion is missing (fail-closed, not advisory).
  # --------------------------------------------------------------------------
  if [[ "$DEPT_SLUG" == "presentations" ]]; then
    PRES_SCRIPTS_TEMPLATE="$SKILL_DIR/templates/role-library/presentations/scripts"
    # BU-75: the scripts folder belongs to the department folder THIS RUN
    # RESOLVED — the same one the materialization check measured. The old fixed
    # "$HOME/departments/Presentations/scripts" guess missed every box whose
    # workforce lives in a company-shaped tree, so the front-door assertions
    # checked (or skipped) a directory the client never uses.
    PRES_SCRIPTS_DEPLOYED="$DEPT_DIR/scripts"
    # Prefer the template source (repo context), which ships the full runner
    # suite; fall back to the resolved department folder. The deployed folder
    # is a RUNTIME directory the builders create empty beside the roles — an
    # empty dir must not win over the populated source, or the front-door and
    # process-integrity assertions check an empty room and fail a wired dept.
    if [[ -d "$PRES_SCRIPTS_TEMPLATE" ]]; then
      _PRES_SCRIPTS="$PRES_SCRIPTS_TEMPLATE"
    elif [[ -d "$PRES_SCRIPTS_DEPLOYED" ]]; then
      _PRES_SCRIPTS="$PRES_SCRIPTS_DEPLOYED"
    else
      _PRES_SCRIPTS=""
    fi
    _CANONICAL_ENTRY="$SCRIPT_DIR/presentation-canonical-entry.sh"
    PRES_FAIL=0

    echo "  [PRESENTATIONS]  front-door wiring assertions:"

    # (e1) presentation-canonical-entry.sh present and executable
    if [[ -f "$_CANONICAL_ENTRY" && -x "$_CANONICAL_ENTRY" ]]; then
      echo "  [PRESENTATIONS]  OK:   presentation-canonical-entry.sh present and executable at $_CANONICAL_ENTRY"
    elif [[ -f "$_CANONICAL_ENTRY" ]]; then
      echo "  [PRESENTATIONS]  FAIL: presentation-canonical-entry.sh found at $_CANONICAL_ENTRY but is NOT executable (chmod +x required)" >&2
      PRES_FAIL=1
      FAIL_CONNECTION+=("$DEPT_SLUG:canonical-entry-not-executable")
      DEPT_WIRING_FAIL_REASONS+=("presentations:canonical-entry-not-executable")
    else
      # Also check in the presentations scripts dir (deployed or template)
      _ENTRY_ALT=""
      [[ -n "$_PRES_SCRIPTS" ]] && _ENTRY_ALT="$_PRES_SCRIPTS/presentation-canonical-entry.sh"
      if [[ -n "$_ENTRY_ALT" && -f "$_ENTRY_ALT" && -x "$_ENTRY_ALT" ]]; then
        echo "  [PRESENTATIONS]  OK:   presentation-canonical-entry.sh present and executable at $_ENTRY_ALT"
      else
        echo "  [PRESENTATIONS]  FAIL: presentation-canonical-entry.sh not found (checked $_CANONICAL_ENTRY and ${_ENTRY_ALT:-<pres scripts not found>}). The sanctioned front door is missing — presentations builds are ungoverned." >&2
        PRES_FAIL=1
        FAIL_CONNECTION+=("$DEPT_SLUG:canonical-entry-missing")
        DEPT_WIRING_FAIL_REASONS+=("presentations:canonical-entry-missing")
      fi
    fi

    # (e2) run_signature_deck.py and build_deck.py wire the _verify_entry_nonce front-door guard
    if [[ -n "$_PRES_SCRIPTS" ]]; then
      for _runner_file in "run_signature_deck.py" "build_deck.py"; do
        _runner_path="$_PRES_SCRIPTS/$_runner_file"
        if [[ ! -f "$_runner_path" ]]; then
          echo "  [PRESENTATIONS]  WARN: $_runner_file not found at $_runner_path (skipping marker check)" >&2
        elif grep -q "_verify_entry_nonce(" "$_runner_path" 2>/dev/null; then
          echo "  [PRESENTATIONS]  OK:   $_runner_file wires the _verify_entry_nonce front-door entry guard"
        else
          echo "  [PRESENTATIONS]  FAIL: $_runner_file does NOT contain _verify_entry_nonce — direct python3 invocations will not be blocked by the front-door entry guard." >&2
          PRES_FAIL=1
          FAIL_CONNECTION+=("$DEPT_SLUG:${_runner_file}-missing-entry-guard")
          DEPT_WIRING_FAIL_REASONS+=("presentations:${_runner_file}-missing-_verify_entry_nonce")
        fi
      done
    else
      echo "  [PRESENTATIONS]  WARN: presentations scripts dir not found (checked $PRES_SCRIPTS_DEPLOYED and $PRES_SCRIPTS_TEMPLATE) — skipping _verify_entry_nonce front-door guard checks" >&2
    fi

    # (e3) PROCESS-INTEGRITY lockstep suite scripts present
    # The 2026-06-29 PROCESS-INTEGRITY core ships these runner-side scripts that
    # must be present alongside build_deck.py to enable prove-deck + cc_board wiring.
    if [[ -n "$_PRES_SCRIPTS" ]]; then
      for _pi_file in "prove-deck.py" "cc_board.py" "phase_verifiers.py" \
                      "runner_gate_integrity_check.py"; do
        _pi_path="$_PRES_SCRIPTS/$_pi_file"
        if [[ -f "$_pi_path" ]]; then
          echo "  [PRESENTATIONS]  OK:   process-integrity script present: $_pi_file"
        else
          echo "  [PRESENTATIONS]  FAIL: process-integrity script MISSING: $_pi_file (expected at $_pi_path). PROCESS-INTEGRITY enforcement is incomplete." >&2
          PRES_FAIL=1
          FAIL_CONNECTION+=("$DEPT_SLUG:process-integrity-${_pi_file}-missing")
          DEPT_WIRING_FAIL_REASONS+=("presentations:process-integrity-${_pi_file}-missing")
        fi
      done
    else
      echo "  [PRESENTATIONS]  WARN: presentations scripts dir not found — skipping process-integrity script checks" >&2
    fi

    # (e4) SKILL-48 canonical GHL-media dependency (the presentations media path SHARES it).
    # templates/role-library/presentations/scripts/ghl_media.py RE-EXPORTS
    # 48-facebook-ad-generator/tools/ghl_media.py (the single, verified-working source of the
    # GHL media folder-create + upload REST calls) and raises FileNotFoundError at import time
    # if the sibling skill is absent. Surface that dependency HERE, at wiring/QC time, so a
    # missing Skill 48 is caught before a live deck upload instead of mid-deck. Advisory
    # (does not fail the dept): the dept can be scaffolded without the sibling, but media
    # upload cannot run until Skill 48 is installed.
    _GHL_CANON_FOUND=""
    _anc="$SKILL_DIR"
    while [[ -n "$_anc" && "$_anc" != "/" ]]; do
      _anc="$(dirname "$_anc")"
      if [[ -f "$_anc/48-facebook-ad-generator/tools/ghl_media.py" ]]; then
        _GHL_CANON_FOUND="$_anc/48-facebook-ad-generator/tools/ghl_media.py"
        break
      fi
    done
    if [[ -n "$_GHL_CANON_FOUND" ]]; then
      echo "  [PRESENTATIONS]  OK:   Skill-48 canonical ghl_media.py present ($_GHL_CANON_FOUND) — presentations media re-export will resolve"
    else
      echo "  [PRESENTATIONS]  WARN: Skill-48 canonical module 48-facebook-ad-generator/tools/ghl_media.py NOT found in any ancestor of $SKILL_DIR. The presentations media tool (templates/role-library/presentations/scripts/ghl_media.py) RE-EXPORTS it and will raise FileNotFoundError at import — GHL media upload (slide PNGs + deck) will fail mid-deck. Install Skill 48 (48-facebook-ad-generator) before running a Presentations media/delivery job." >&2
    fi

    if [[ $PRES_FAIL -eq 1 ]]; then
      DEPT_FAIL=1
    fi
  fi

  # --------------------------------------------------------------------------
  # Update per-dept wiringStatus in state file
  # --------------------------------------------------------------------------
  DEPT_WIRING_STATUS="done"
  if [[ $DEPT_FAIL -eq 1 ]]; then
    DEPT_WIRING_STATUS="failed"
    FAIL_DETAIL="${DEPT_WIRING_FAIL_REASONS[*]}"
    echo ""
    echo "  [WIRING] RESULT: FAIL for dept '$DEPT_SLUG' — $FAIL_DETAIL"
  else
    echo ""
    echo "  [WIRING] RESULT: PASS for dept '$DEPT_SLUG'"
  fi

  # Accumulate JSON for state write
  TS_NOW="$(now_iso)"
  DEPT_RESULTS_JSON=$(python3 - "$DEPT_RESULTS_JSON" "$DEPT_SLUG" "$DEPT_WIRING_STATUS" "$TS_NOW" \
    "${DEPT_WIRING_FAIL_REASONS[*]:-}" <<'PYEOF'
import json, sys
acc = json.loads(sys.argv[1])
dept = sys.argv[2]
status = sys.argv[3]
ts = sys.argv[4]
reasons = sys.argv[5] if len(sys.argv) > 5 else ""
acc[dept] = {"wiringStatus": status, "wiringCheckedAt": ts, "wiringFailReasons": reasons}
print(json.dumps(acc))
PYEOF
  )

  echo ""
done

# ==============================================================================
# Write wiringStatus per-dept into build-state.json (atomic)
# ==============================================================================
if [[ -f "$STATE_FILE" ]]; then
  # Through the shared state protocol: it holds the state lock across
  # read/filter/replace, so a reminder stamp or a department decision landing
  # at the same moment is merged instead of overwritten.
  # shellcheck source=/dev/null
  source "$SCRIPT_DIR/lib-workforce-state.sh"
  workforce_state_set "$STATE_FILE" \
    --argjson perdept "$DEPT_RESULTS_JSON" \
    '
      .departments = ((.departments // []) | map(
        . as $d
        | ($perdept[($d.id // $d.slug // "")] // {}) as $pd
        | $d
        + (if ($pd | has("wiringStatus"))    then {wiringStatus: $pd.wiringStatus}       else {} end)
        + (if ($pd | has("wiringCheckedAt")) then {wiringCheckedAt: $pd.wiringCheckedAt} else {} end)
        + (if ($pd | has("wiringFailReasons")) then {wiringFailReasons: $pd.wiringFailReasons} else {} end)
      ))
    ' \
    || echo "[verify-wiring] WARN: could not update state file (reporting only)" >&2
fi

# ==============================================================================
# Final verdict
# ==============================================================================
HAS_MAT=$(( ${#FAIL_MATERIALIZED[@]} > 0 ))
HAS_REG=$(( ${#FAIL_REGISTERED[@]} > 0 ))
HAS_REA=$(( ${#FAIL_REACHABLE[@]} > 0 ))
HAS_CON=$(( ${#FAIL_CONNECTION[@]} > 0 ))
TOTAL_FAILS=$(( HAS_MAT + HAS_REG + HAS_REA + HAS_CON ))

echo "============================================================"
echo "[verify-wiring] SUMMARY"
echo "  Depts checked: ${#DEPTS_TO_CHECK[@]}"
echo "  Materialized failures : ${#FAIL_MATERIALIZED[@]}"
echo "  Registered failures   : ${#FAIL_REGISTERED[@]}"
echo "  Reachable failures    : ${#FAIL_REACHABLE[@]}"
echo "  Connection failures   : ${#FAIL_CONNECTION[@]}"

if [[ $TOTAL_FAILS -eq 0 ]]; then
  echo "  VERDICT: ALL PASS — department(s) wired correctly"
  echo "  (materialized + registered + reachable + connection-points-verified)"
  exit 0
fi

echo ""
echo "  VERDICT: FAIL — departments are NOT fully wired"
echo ""
[[ ${#FAIL_MATERIALIZED[@]} -gt 0 ]] && echo "  MATERIALIZED gaps: ${FAIL_MATERIALIZED[*]}"
[[ ${#FAIL_REGISTERED[@]} -gt 0 ]]   && echo "  REGISTERED gaps:   ${FAIL_REGISTERED[*]}"
[[ ${#FAIL_REACHABLE[@]} -gt 0 ]]    && echo "  REACHABLE gaps:    ${FAIL_REACHABLE[*]}"
[[ ${#FAIL_CONNECTION[@]} -gt 0 ]]   && echo "  CONNECTION gaps:   ${FAIL_CONNECTION[*]}"
echo ""
echo "  REMEDIATION:"
echo "    Materialized  -> run: python3 scripts/post-build-role-workspaces.py --dept <slug>"
echo "    Registered    -> check openclaw.json agents.list; re-run build-workforce.py or add-role.sh"
echo "    Reachable     -> ensure a Director/Head/Lead/Architect role exists in the dept folder"
echo "    Connection    -> fill required cfg_key values in openclaw.json per connection-manifest.json"
echo "    Re-run:       bash scripts/verify-wiring.sh --dept <slug>"
echo "    Then re-run:  bash scripts/verify-library-gate.sh"
echo "============================================================"

# Exit code hierarchy: 6 = mixed, else single category
if [[ $TOTAL_FAILS -gt 1 ]]; then
  exit 6
elif [[ $HAS_MAT -eq 1 ]]; then
  exit 2
elif [[ $HAS_REG -eq 1 ]]; then
  exit 3
elif [[ $HAS_REA -eq 1 ]]; then
  exit 4
else
  exit 5
fi
