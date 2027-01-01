#!/usr/bin/env bash
# run-full-install.sh — Skill 32 top-level orchestrator (v12.9.27).
#
# OQ-1 shell-first FLIP (v12.9.27): the LOCKED Command Center shell (BLOCK A —
# Phase 1 prereqs → lock-assert → Phase 6 dashboard deploy → Phase 6h tunnel) now
# deploys BEFORE the interview-complete gate, so the client immediately has a
# /interview surface. The REAL zero-human workforce (BLOCK B — Phase 3/4/5/6b-6f
# seeding, verification, ZHE gate) stays gated on interviewComplete. Safety rests on
# the LOCK-BEFORE-REACHABLE invariant documented in the BLOCK A header: the P0-5
# interview-mode middleware (command-center v4.60.0+) derives its lock purely from
# the build-state file (interviewComplete / buildCompletedAt) this installer already
# writes, so the shell serves LOCKED from its very first request — there is no
# unlocked-empty-board window. Do NOT reorder BLOCK A after the gate.
#
# Why this exists:
#   Skill 32 INSTALL.md describes an 8-phase Command Center activation
#   (prerequisites → Telegram → workspaces → agent config → topics →
#   dashboard deploy → tunnel → verification). For four versions running
#   (v10.14.16 → v10.14.19) that 8-phase doc was PROSE, not code. Skill 37's
#   STEP 1 — Command Center invoked only materialize-dept-agents.sh (Phase 4)
#   and then marked commandCenterStatus=done. Phases 6 (dashboard deploy on
#   :4000), 6b (n8n webhook + cloudflared tunnel), and 7 (verification) never
#   ran on any client. That's why no BlackCEO Command Center dashboard ever
#   came up + Trevor never got n8n notifications for completed builds.
#
# This script is the missing orchestrator. Skill 37 (run-closeout.sh) invokes
# it with client metadata pulled from .workforce-build-state.json. Each phase
# is idempotent (checks "already done" before re-running) and writes its
# result atomically back into the state file so the resume cron can pick up
# from the first un-completed step on any failure or retry.
#
# Usage:
#   bash run-full-install.sh [--update-only] [--send-interview-link] [--app-dir <path>] <client-slug> <company-name> <contact-email>
#
#   --app-dir <path>  Pin the Command Center checkout this run operates on.
#                  Overrides $CC_APP_DIR, which in turn overrides the default
#                  ${HOME}/projects/command-center. Use this on any box whose
#                  CC is not at the default path. In --update-only mode the
#                  resolved directory MUST validate as a real Command Center
#                  git checkout or the run FAILS (exit 1) — it is never
#                  silently skipped. $CC_PORT is honored the same way.
#
#   --update-only  Skip phases already done on a prior full install
#                  (prereqs, workspace folders, agent materialize, tunnel,
#                  Telegram topics). Only runs: git pull + npm ci +
#                  CC .env.local provisioning + freshness-gated `next build` +
#                  db:push + sync-departments-from-build-state.py + pm2 restart.
#                  Skips db:seed (protects client-customized rows).
#                  Does NOT re-embed the persona index (live index stays
#                  untouched; honors "client uses own keys").
#
#   In --update-only mode, <client-slug>/<company-name>/<contact-email> are
#   read from .workforce-build-state.json when not supplied on the command line.
#
# Exit codes:
#   0 — all phases succeeded (or were already done)
#   1 — fatal error in a phase that cannot be auto-resumed; state file is
#       updated with commandCenterStatus=failed and the failure reason.

set -u

# ---- flag parsing (--update-only, --app-dir, --send-interview-link) ----
# Must happen BEFORE positional args so $@ is clean for the slug/name/email
# assignments below.  Flags may appear in any position.
UPDATE_ONLY=false
RESUME_REQUESTED=false
SEND_INTERVIEW_LINK=false
APP_DIR_FLAG=""
APP_DIR_FLAG_SET=false
_POSITIONAL=()
_expect_app_dir=false
for _arg in "$@"; do
  if [[ "$_expect_app_dir" == "true" ]]; then
    APP_DIR_FLAG="$_arg"; APP_DIR_FLAG_SET=true; _expect_app_dir=false; continue
  fi
  case "$_arg" in
    --update-only) UPDATE_ONLY=true ;;
    --resume) UPDATE_ONLY=true; RESUME_REQUESTED=true ;;
    --send-interview-link) SEND_INTERVIEW_LINK=true ;;
    --app-dir) _expect_app_dir=true ;;
    --app-dir=*) APP_DIR_FLAG="${_arg#--app-dir=}"; APP_DIR_FLAG_SET=true ;;
    *) _POSITIONAL+=("$_arg") ;;
  esac
done
if [[ "$_expect_app_dir" == "true" ]]; then
  echo "run-full-install.sh: --app-dir requires a path argument" >&2; exit 2
fi
# Fail CLOSED on an explicitly-empty pin: `--app-dir ""` is an operator mistake,
# and silently falling through to the default is exactly how the wrong directory
# gets updated with a green receipt.
if [[ "$APP_DIR_FLAG_SET" == "true" && -z "$APP_DIR_FLAG" ]]; then
  echo "run-full-install.sh: --app-dir was given an empty path" >&2; exit 2
fi
set -- "${_POSITIONAL[@]+"${_POSITIONAL[@]}"}"

# B18 (QC4529 rounds 2-3): honour the round-2 send request name too. Both
# spellings mean "authorized delivery this run"; neither sends anything by
# default. No flag = mint/verify only, nothing reaches the owner.
if [[ "${CC_SEND_INTERVIEW_LINK:-}" == "1" ]]; then
  SEND_INTERVIEW_LINK=true
fi

CLIENT_SLUG="${1:-}"
COMPANY_NAME="${2:-}"
CONTACT_EMAIL="${3:-}"

# In full-install mode all three args are required.
# In --update-only mode they are read from the state file when absent.
if [[ "$UPDATE_ONLY" != "true" ]]; then
  if [[ -z "$CLIENT_SLUG" ]]; then
    echo "Usage: run-full-install.sh [--resume | --update-only] <client-slug> <company-name> <contact-email>" >&2; exit 1
  fi
  if [[ -z "$COMPANY_NAME" ]]; then
    echo "run-full-install.sh: missing company name" >&2; exit 1
  fi
  # Item 06: an ABSENT contact email is a PENDING state, not a usage error.
  # run-full-install no longer requires the third argument — the launch gate
  # classifies a placeholder/absent email as launch-pending (exit 8) before any
  # Access registration or invitation attempt, and register-access already
  # refuses to derive Access subjects from a pending+ placeholder. Never invent
  # a sign-in identity here.
  : "${CONTACT_EMAIL:=}"
fi

# Resolve the actual OS/topology and preserve the selected installation roots.
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_PLATFORM_COMMON="$SKILL_DIR/../platform/common.sh"
[[ -f "$_PLATFORM_COMMON" ]] || _PLATFORM_COMMON="$SKILL_DIR/../../platform/common.sh"
if [[ ! -f "$_PLATFORM_COMMON" ]]; then
  echo "[run-full-install] platform/common.sh missing; refresh the onboarding bundle" >&2; exit 8
fi
source "$_PLATFORM_COMMON" || exit 8
oc_set_platform_paths || exit 8

# resolve_build_state_workspace() — the ONE build-state path resolver.
_OC_ROOT_RESOLVER="$SKILL_DIR/../shared-utils/resolve-oc-root.sh"
[[ -f "$_OC_ROOT_RESOLVER" ]] || _OC_ROOT_RESOLVER="$SKILL_DIR/../../shared-utils/resolve-oc-root.sh"
# shellcheck source=/dev/null
[[ -f "$_OC_ROOT_RESOLVER" ]] && source "$_OC_ROOT_RESOLVER"

# Prefer the workspace that ACTUALLY holds the build state over the one
# openclaw.json configures. oc_set_platform_paths just set
# OPENCLAW_WORKSPACE_PATH from agents.defaults.workspace; on the operator
# operator box that is a legacy directory while the real file lives under
# ~/.openclaw/workspace, so --update-only found no state, the launch inspector
# returned requiresInitialization:true / companySlug:null, and the run exited 8
# demanding an interactive interview on a fully built box.
# When NO candidate has the file this falls back to the configured path, which
# is the correct WRITE target for a genuinely fresh install.
_BUILD_STATE_WS=""
if declare -F resolve_build_state_workspace >/dev/null 2>&1; then
  _BUILD_STATE_WS="$(resolve_build_state_workspace || true)"
fi
if [[ -n "$_BUILD_STATE_WS" ]]; then
  STATE_FILE="$_BUILD_STATE_WS/.workforce-build-state.json"
  [[ "$_BUILD_STATE_WS" == "${OPENCLAW_WORKSPACE_PATH:-}" ]] \
    || echo "[run-full-install] build state resolved to $_BUILD_STATE_WS (openclaw.json configures ${OPENCLAW_WORKSPACE_PATH:-unset}); searched: ${OC_BUILD_STATE_SEARCHED:-}"
else
  STATE_FILE="${OPENCLAW_WORKSPACE_PATH:-$OC_ROOT/workspace}/.workforce-build-state.json"
  [[ -z "${OC_BUILD_STATE_SEARCHED:-}" ]] \
    || echo "[run-full-install] no .workforce-build-state.json found; searched: $OC_BUILD_STATE_SEARCHED — treating this as a fresh install and writing to $STATE_FILE"
fi
LOG_FILE="$(dirname "$STATE_FILE")/.command-center-install.log"
mkdir -p "$(dirname "$STATE_FILE")"
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DASHBOARD_REPO="https://github.com/trevorotts1/blackceo-command-center.git"
# ---- Command Center install location (APPDIR-01) --------------------------
# This used to be an unconditional `DASHBOARD_DIR="${HOME}/projects/command-center"`
# with NO override of any kind. On the operator Mac that path exists as a
# non-git DATA directory (mission-control.db + backups) while the live install
# sits elsewhere, so --update-only hit the `.git not found` branch, logged a
# WARN, and EXITED 0 having deployed nothing — a green roll receipt for code
# that never shipped. Two halves of the fix: a real override here, and a
# fail-closed assertion at the --update-only gate (cc_assert_update_only_checkout).
#
# Precedence, highest first:
#   1. --app-dir <path>   explicit CLI pin (this run, this box)
#   2. $CC_APP_DIR        ambient env pin — the SAME variable name the Command
#                         Center's own update.sh honors, so one pin drives both
#   3. ${HOME}/projects/command-center   the historical default
# An explicitly-pinned value must survive all the way to the update.sh call
# site (see cc_route_update_through_canonical_path) — it is never re-derived
# or overwritten downstream.
# cc_discover_dashboard_dir - with no pin, find the REAL Command Center checkout:
# 1. the cwd of the running CC pm2 app (blackceo-command-center, mission-control,
#    command-center) when that cwd holds a package.json; 2. the known roots
#    ${HOME}/projects/command-center then ${HOME}/projects/mission-control when
#    one holds a package.json (a bare data directory does not count); 3. the
#    historical default. Never prints anything but the path.
cc_discover_dashboard_dir() {
  local cand cwd
  if command -v pm2 >/dev/null 2>&1; then
    cwd="$(pm2 jlist 2>/dev/null | python3 -c 'import json,sys
try:
    d=json.loads(sys.stdin.read())
except Exception:
    d=[]
for n in ("blackceo-command-center","mission-control","command-center"):
    for a in d:
        if a.get("name")==n:
            c=(a.get("pm2_env") or {}).get("pm_cwd")
            if c: print(c); sys.exit(0)' 2>/dev/null)"
    [[ -n "$cwd" && -f "$cwd/package.json" ]] && { printf '%s' "$cwd"; return 0; }
  fi
  for cand in "${HOME}/projects/command-center" "${HOME}/projects/mission-control"; do
    [[ -f "$cand/package.json" ]] && { printf '%s' "$cand"; return 0; }
  done
  printf '%s' "${HOME}/projects/command-center"
}
cc_resolve_dashboard_dir() {
  DASHBOARD_DIR_SOURCE="default"
  if [[ "${APP_DIR_FLAG_SET:-false}" == "true" ]]; then
    DASHBOARD_DIR="$APP_DIR_FLAG"
    DASHBOARD_DIR_SOURCE="--app-dir flag"
  elif [[ -n "${CC_APP_DIR:-}" ]]; then
    DASHBOARD_DIR="$CC_APP_DIR"
    DASHBOARD_DIR_SOURCE="CC_APP_DIR env"
  else
    DASHBOARD_DIR="$(cc_discover_dashboard_dir)"
  fi
  # true when the operator pinned the path — a bad pin is FATAL rather than
  # silently falling back, matching update.sh's "fix the pin" posture.
  DASHBOARD_DIR_PINNED=false
  [[ "$DASHBOARD_DIR_SOURCE" != "default" ]] && DASHBOARD_DIR_PINNED=true
  # Honor an ambient CC_PORT for the same reason: the update.sh call site below
  # used to hardcode-override whatever the operator had set.
  DASHBOARD_PORT="${CC_PORT:-4000}"
  return 0
}
cc_resolve_dashboard_dir
# Box-own OpenClaw config — the ONLY source for this box's gateway auth token
# (fix #2) and its own primary TEXT model (fix #3). Per-box + per-client: never a
# shared/operator value. Read-only here; the token value is never logged/printed.
OC_CONFIG="$OC_ROOT/openclaw.json"

log() {
  printf '%s [%-5s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" >> "$LOG_FILE"
  printf '%s [%-5s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2"
}

state_get() {
  jq -r "$1 // empty" "$STATE_FILE" 2>/dev/null
}

# commandCenterHosting=remote: the Command Center runs on the operator's server; never install or update one on this box.
if [[ "$(state_get '.commandCenterHosting')" == "remote" ]]; then
  log "INFO" "commandCenterHosting=remote in build-state: Command Center is hosted remotely - nothing to install here, exiting 0"
  exit 0
fi

source "$(cd "$(dirname "${BASH_SOURCE[0]}")/../../23-ai-workforce-blueprint/scripts" && pwd)/lib-workforce-state.sh" || exit 1

state_set() {
  workforce_state_set "$STATE_FILE" "$1"
}

# state_set_arg — write a jq program that references a single string VALUE passed
# safely via `--arg val` (P3-2). This is the ONLY sanctioned way to persist a
# free-form reason: the value is bound as data, never interpolated into the jq
# program string. Usage: state_set_arg '.field = $val | .other = "lit"' "$reason"
# No-op (returns 0) when the state file is absent, so callers stay simple.
state_set_arg() {
  workforce_state_set "$STATE_FILE" --arg val "$2" "$1"
}

now_iso() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# STD001 (Trevor 2026-10-08): true while the owner-ordered standard company placeholder is active.
standard_placeholder_active() { [[ "$(state_get '.companyMode')" == "standard-placeholder" && "$(state_get '.standardPlaceholder.status')" == "active" ]]; }

# interview_receipt_present — DONE-D. True when this box carries an interview
# completion receipt (DONE-A's scripts/interview_receipt.py). A receipt is the
# record written ONCE when completion was accepted, so it outranks re-judging the
# same old answers against today's rules. Read through a bounded python so the
# result is identical on every box, and treat any failure as "no receipt" — an
# unreadable receipt must fall back to today's behaviour, never invent a pass.
# The module is looked up where DONE-A ships it; a box that predates it (or an
# older install layout) simply has no receipt and keeps today's rules.
# Bounded with the repo's own deadline runner, NOT `timeout` (macOS has no
# coreutils timeout, and a missing binary would silently mean "no receipt").
dd_bounded() { # dd_bounded <seconds> <label> <command...>
  local secs="$1" label="$2"; shift 2
  local helper=""
  for _h in "$(dirname "$SKILL_DIR")/scripts/run-with-deadline.py" \
            "$HOME/.openclaw/scripts/run-with-deadline.py" \
            "/data/.openclaw/scripts/run-with-deadline.py"; do
    if [[ -f "$_h" ]]; then helper="$_h"; break; fi
  done
  if [[ -z "$helper" ]]; then
    # No deadline runner on this box: run it directly rather than answer "no
    # receipt" on a box that has one. Correctness beats the bound here, and the
    # gap is stated in the log instead of becoming a silent false negative.
    # ("$@" already begins with the interpreter — do not add another.)
    log "WARN" "dd_bounded: run-with-deadline.py not found — running the child unbounded"
    "$@"
    return $?
  fi
  python3 "$helper" --seconds "$secs" \
    --diagnostics "${OC_ROOT:-$HOME/.openclaw}/.onboarding-qc-diagnostics/bounded/$label" \
    --label qc-script -- "$@"
}

interview_receipt_present() {
  local _cand _found=""
  for _cand in \
    "$(dirname "$SKILL_DIR")/scripts/interview_receipt.py" \
    "$HOME/.openclaw/scripts/interview_receipt.py" \
    "/data/.openclaw/scripts/interview_receipt.py"; do
    if [[ -f "$_cand" ]]; then _found="$_cand"; break; fi
  done
  [[ -n "$_found" ]] || return 1
  # -c, not a heredoc: the deadline runner must not also own stdin.
  dd_bounded 30 receipt "$WORKFORCE_PYTHON" -c 'import importlib.util,sys; s=importlib.util.spec_from_file_location("interview_receipt",sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); sys.exit(0 if m.exists(state_path=sys.argv[2]) else 1)' \
    "$_found" "$STATE_FILE" >/dev/null 2>&1
}

# interview_heal_from_receipt — DONE-D. Repair the flag BEFORE anything reads it.
# DONE-C ships the backfill+heal (backfill-interview-receipt.py, which writes a
# receipt from any one kind of completion evidence, then sets interviewComplete
# true from a receipt). Called BY PATH and skipped when absent, so this unit and
# DONE-C never block each other. Never fatal: a heal that cannot run leaves the
# box exactly as today.
interview_heal_from_receipt() {
  local _cand _found=""
  for _cand in \
    "$(dirname "$SKILL_DIR")/23-ai-workforce-blueprint/scripts/backfill-interview-receipt.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/backfill-interview-receipt.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/backfill-interview-receipt.py"; do
    if [[ -f "$_cand" ]]; then _found="$_cand"; break; fi
  done
  if [[ -z "$_found" || ! -f "$STATE_FILE" ]]; then return 0; fi
  local _heal_rc=0
  # backfill-interview-receipt.py parses only --workspace --state --dry-run
  # --json --operator --reason: the plain --state call IS the heal call.
  dd_bounded 120 heal "$WORKFORCE_PYTHON" "$_found" --state "$STATE_FILE" >>"$LOG_FILE" 2>&1 || _heal_rc=$?
  if [[ "$_heal_rc" -ne 0 ]]; then
    log "WARN" "interview-gate: backfill/heal returned rc=$_heal_rc (non-fatal; continuing with the flag as it stands)"
  fi
  return 0
}

fail_install() {
  local reason="$1"
  log "ERROR" "marking commandCenterStatus failed: $reason"
  # P3-2: pass the reason via jq --arg (state_set_arg) instead of interpolating it
  # into the jq program — a reason with a quote/newline no longer corrupts state.
  state_set_arg '.commandCenterStatus = "failed" | .commandCenterFailureReason = $val' "$reason"
  exit 1
}

# ----------------------------------------------------------------------
# APPDIR-01 — Command Center checkout validation (fail CLOSED)
# ----------------------------------------------------------------------
# MIRRORS blackceo-command-center's update.sh `_cc_validate_checkout` (added by
# that repo's TRAP-2 fix). It cannot be REUSED across repos: this installer must
# resolve the directory BEFORE any Command Center checkout is guaranteed to
# exist, so it cannot source a file that only lives inside that checkout. The
# semantics are mirrored deliberately, check for check:
#   * the path exists and is readable
#   * it is the TOP LEVEL of a git worktree, not a path inside one. Using
#     `git rev-parse --show-toplevel` rather than a `.git` test also handles a
#     linked worktree, where `.git` is a FILE and not a directory — the old
#     `[[ -d "$DASHBOARD_DIR/.git" ]]` test failed closed-eyed on those.
#   * that worktree's `origin` resolves to the Command Center repo, compared by
#     normalized slug so https/ssh/with-or-without-.git all match
#   * the app structure is present and package.json names the CC app
#
# ONE DELIBERATE DIVERGENCE, stated plainly: update.sh's CC_REQUIRED_MARKERS
# also demands `ecosystem.config.cjs` and `scripts/atomic-deploy.sh`. Those are
# version-dependent — this installer's own tier-3 path in
# cc_route_update_through_canonical_path exists precisely to serve older boxes
# whose checkout has NEITHER update.sh NOR scripts/atomic-deploy.sh. Requiring
# them here would hard-fail boxes this installer is documented to support. The
# decoy the trap is about (a non-git data directory) and the wrong-repo /
# subdirectory cases are all caught by the git-toplevel + origin-slug +
# package.json-name checks above, which are mirrored exactly.
CC_PKG_NAME="mission-control"
CC_REQUIRED_MARKERS=("package.json" "next.config.mjs" "src")
CC_CANDIDATE_PATH=""
CC_CANDIDATE_REASON=""

# Normalize a git remote URL to its bare repo name: handles
# https://host/owner/repo.git, git@host:owner/repo.git, and trailing slashes.
cc_repo_slug() {
  local u="${1%/}"
  u="${u%.git}"
  u="${u##*/}"
  u="${u##*:}"
  printf '%s' "$u"
}

# Validate one candidate directory. Sets CC_CANDIDATE_PATH (physical path) on
# success, CC_CANDIDATE_REASON (why rejected) on failure. Returns 0/1. Globals
# on purpose: a command substitution would run this in a subshell and the
# rejection reason would be lost.
cc_validate_cc_checkout() {
  local cand="$1"
  local phys top top_phys origin_url slug marker expected
  CC_CANDIDATE_PATH=""
  CC_CANDIDATE_REASON=""
  expected="$(cc_repo_slug "$DASHBOARD_REPO")"

  if [[ -z "$cand" ]]; then
    CC_CANDIDATE_REASON="empty path"
    return 1
  fi
  if [[ ! -d "$cand" ]]; then
    CC_CANDIDATE_REASON="no such directory"
    return 1
  fi
  phys="$(cd "$cand" 2>/dev/null && pwd -P)" || phys=""
  if [[ -z "$phys" ]]; then
    CC_CANDIDATE_REASON="directory exists but is not readable"
    return 1
  fi
  if ! command -v git >/dev/null 2>&1; then
    CC_CANDIDATE_REASON="git is not installed on this box — cannot verify any checkout"
    return 1
  fi
  top="$(git -C "$phys" rev-parse --show-toplevel 2>/dev/null)" || top=""
  if [[ -z "$top" ]]; then
    CC_CANDIDATE_REASON="not a git checkout (plain directory or decoy)"
    return 1
  fi
  top_phys="$(cd "$top" 2>/dev/null && pwd -P)" || top_phys="$top"
  if [[ "$top_phys" != "$phys" ]]; then
    CC_CANDIDATE_REASON="not a checkout root — it is a subdirectory of the git repo at $top_phys"
    return 1
  fi
  origin_url="$(git -C "$phys" config --get remote.origin.url 2>/dev/null)" || origin_url=""
  if [[ -z "$origin_url" ]]; then
    CC_CANDIDATE_REASON="git repo has no 'origin' remote"
    return 1
  fi
  slug="$(cc_repo_slug "$origin_url")"
  if [[ "$slug" != "$expected" ]]; then
    # Never echo the remote URL raw — an https remote can carry embedded
    # credentials. The normalized slug is safe.
    CC_CANDIDATE_REASON="origin remote is a different repo (got '$slug', expected '$expected')"
    return 1
  fi
  for marker in "${CC_REQUIRED_MARKERS[@]}"; do
    if [[ ! -e "$phys/$marker" ]]; then
      CC_CANDIDATE_REASON="Command Center repo, but the app structure is incomplete — missing $marker"
      return 1
    fi
  done
  if ! grep -Eq "\"name\"[[:space:]]*:[[:space:]]*\"${CC_PKG_NAME}\"" "$phys/package.json" 2>/dev/null; then
    CC_CANDIDATE_REASON="package.json is not the Command Center app (expected \"name\": \"${CC_PKG_NAME}\")"
    return 1
  fi
  CC_CANDIDATE_PATH="$phys"
  return 0
}

# The --update-only entry gate. A refresh run has NOTHING to build if the
# resolved directory is not a real Command Center checkout — and reporting
# success in that state is the false-green this whole guard exists to kill.
# Never returns on failure: it fail_install()s (exit 1).
cc_assert_update_only_checkout() {
  if cc_validate_cc_checkout "$DASHBOARD_DIR"; then
    # Canonicalize onto the validated PHYSICAL path so every downstream cd/
    # git/npm call in phase 6 operates on the directory that was actually
    # verified, not on a symlink alias of it.
    DASHBOARD_DIR="$CC_CANDIDATE_PATH"
    log "INFO" "phase=6 dashboard-update: resolved Command Center checkout at $DASHBOARD_DIR (source: $DASHBOARD_DIR_SOURCE)"
    return 0
  fi
  local hint
  if [[ "$DASHBOARD_DIR_PINNED" == "true" ]]; then
    hint="The path was pinned via $DASHBOARD_DIR_SOURCE — fix the pin, or drop it to fall back to the default \${HOME}/projects/command-center."
  else
    hint="Nothing pinned this path — it is the built-in default. If this box's Command Center lives somewhere else, pin it: bash run-full-install.sh --update-only --app-dir /path/to/command-center (or export CC_APP_DIR=/path/to/command-center)."
  fi
  fail_install "phase=6 dashboard-update (--update-only): refusing to run against an unvalidated directory. Resolved DASHBOARD_DIR='$DASHBOARD_DIR' (source: $DASHBOARD_DIR_SOURCE); REJECTED because: ${CC_CANDIDATE_REASON}. ${hint} NOTHING WAS DEPLOYED — this run is a FAILURE, not a skip. (Previously this exited 0 with only a WARN, producing a green roll receipt for code that never shipped.)"
}

# ----------------------------------------------------------------------
# Command Center pm2 app-name contract (v16.1.7 — two-CC-on-:4000 root fix)
# ----------------------------------------------------------------------
# The Command Center MUST run under exactly ONE pm2 app name across the whole
# fleet. The fleet-canonical name is "blackceo-command-center" — what this
# installer starts, what every per-box dedup standardizes on, and what the CC
# repo now declares everywhere (ecosystem.config.cjs / scripts/deploy.sh /
# scripts/watchdog-cc.sh / the bootstrap templates, blackceo-command-center
# v4.55.4+). "mission-control" is a LEGACY alias earlier CC revisions used.
#
# Historically, if a box still ran the board under "mission-control" (or the
# older "command-center"), this installer's `pm2 restart blackceo-command-center`
# missed it and the fallback `pm2 start blackceo-command-center` left TWO pm2
# apps both binding :4000, whose `next start` children mutually killed each other
# through cc-start.sh's orphan-port killer — an endless restart loop (47k+
# restarts) that wedged the gateway on a client box.
#
# The fix: reconcile every legacy alias away BEFORE (re)starting, so exactly ONE
# canonical "blackceo-command-center" results regardless of which name the box
# currently runs.
CC_PM2_NAME="blackceo-command-center"
# Every NON-canonical alias the CC has shipped under historically. Deleted before
# each (re)start so a box can never keep a second competing CC on :4000.
CC_PM2_LEGACY_ALIASES="mission-control command-center"

# cc_reconcile_pm2_names — delete every non-canonical CC alias so at most ONE CC
# app (the canonical "$CC_PM2_NAME") can survive the (re)start below. Idempotent:
# a missing app makes `pm2 delete` a harmless no-op.
cc_reconcile_pm2_names() {
  local alias_name
  for alias_name in $CC_PM2_LEGACY_ALIASES; do
    if pm2 delete "$alias_name" >/dev/null 2>&1; then
      log "INFO" "phase=6: reconciled — deleted non-canonical CC pm2 app '$alias_name'"
    fi
  done
}

# cc_pm2_start_canonical — start the board under the canonical name THROUGH the
# canonical launch path (ecosystem.config.cjs), never `pm2 start npm -- start`.
#
# PORT-FIX-1 (port-4000 permanent fix): the legacy launch path
#   CC_PORT="$DASHBOARD_PORT" pm2 start npm --name "$CC_PM2_NAME" -- start
# bypassed ecosystem.config.cjs entirely — so it carried NONE of that config's
# guarantees (CC_PORT-only pin, env-bleed strip, circuit-breaker, canonical app
# name). It relied on npm start -> scripts/cc-start.sh for the port guard and
# named the app explicitly, but the pm2 dump stored THAT ad-hoc shape, and a
# `pm2 resurrect` (or an installer/dump that read ambient PORT) could relaunch
# off :4000. Every relaunch now goes through `pm2 start ecosystem.config.cjs` —
# the ONE config that reads only CC_PORT, pins 4000, uses the canonical app name
# blackceo-command-center, and carries the circuit-breaker.
#
# DB-PARITY (DATA-08): ecosystem.config.cjs resolves its DATABASE_PATH from the
# `DATABASE_PATH` env var at require-time, falling back to
# <INSTALL_DIR>/../data/mission-control.db. On boxes whose real DB lives
# elsewhere (e.g. the operator Mac: /Users/<you>/command-center/data/... while
# the checkout is .../command-center/app), that fallback would open a DECOY DB.
# So we forward the box's OWN DATABASE_PATH (from the .env.local that
# cc_write_env_local already provisioned) into the start environment, and the
# ecosystem passes it through verbatim. CC_INSTALL_DIR pins the cwd so the
# config's `cwd:` and relative `scripts/cc-start.sh` args resolve to THIS checkout.
# Returns the launcher's exit status.
cc_pm2_start_canonical() {
  # PREFERRED: launch through the canonical ecosystem.config.cjs. The committed
  # CC repo always ships it, so every box on the current CC tag takes this path.
  # FALLBACK: if the checkout predates it (the installer's own tier-3 comment at
  # CC_REQUIRED_MARKERS says ecosystem.config.cjs is NOT a hard marker), fall
  # back to the legacy `pm2 start npm --name ... -- start` — which still routes
  # through npm start -> scripts/cc-start.sh, so the env-bleed strip + port pin
  # still apply; only the ecosystem circuit-breaker is absent on such a box.
  local cc_db=""
  if [[ -f "$DASHBOARD_DIR/.env.local" ]]; then
    cc_db="$(cc_env_get "$DASHBOARD_DIR/.env.local" DATABASE_PATH)"
  fi
  if [[ -f "$DASHBOARD_DIR/ecosystem.config.cjs" ]]; then
    ( cd "$DASHBOARD_DIR" \
        && CC_PORT="$DASHBOARD_PORT" \
           DATABASE_PATH="${cc_db:-}" \
           CC_INSTALL_DIR="$DASHBOARD_DIR" \
           pm2 start "$DASHBOARD_DIR/ecosystem.config.cjs" >>"$LOG_FILE" 2>&1 )
  else
    ( cd "$DASHBOARD_DIR" && CC_PORT="$DASHBOARD_PORT" pm2 start npm --name "$CC_PM2_NAME" -- start >>"$LOG_FILE" 2>&1 )
  fi
}

# >>> CC-TOKEN-RELOAD-BEGIN (extracted verbatim by tests/unit/blocker-b7-cc-tenant-reload.test.py)
# cc_live_token_matches_env_local — true only when the RUNNING pm2 Command
# Center's MC_API_TOKEN equals .env.local's. Values compared in-process via
# hashes; neither token is ever logged. This is the measured final2 Mac cause
# (2026-12-12): loopback /api/auth/tenant-ready answered 401 and the receipt
# stamped done-degraded tenantReadiness on every pass while /api/health was
# 200 — the pm2 process held a rotated-away token because `pm2 restart
# --update-env` MERGES the caller shell env (no MC_API_TOKEN in it) and keeps
# the persisted process token, and the at-pin update-only path skips the
# deploy restart entirely. Same class as DATABASE_PATH pinning in
# atomic-deploy (1b'') — omitting a key never deletes it.
cc_live_token_matches_env_local() {
  local envf="$DASHBOARD_DIR/.env.local"
  [[ -f "$envf" ]] || return 1
  local want
  want="$(cc_env_get "$envf" MC_API_TOKEN)"
  [[ -n "$want" ]] || return 1
  command -v pm2 >/dev/null 2>&1 || return 1
  # Exported, not a pm2 prefix: the prefix reaches only pm2, never the python
  # matcher on the right of the pipe (B7 test caught exactly this).
  export CC_TOKEN_WANT="$want" CC_TOKEN_APP="$CC_PM2_NAME"
  pm2 jlist 2>/dev/null | python3 -c '
import hashlib,json,os,sys
try: procs=json.load(sys.stdin)
except Exception: sys.exit(1)
want=os.environ.get("CC_TOKEN_WANT","")
if not want: sys.exit(1)
wh=hashlib.sha256(want.encode()).hexdigest()
name=os.environ.get("CC_TOKEN_APP","")
for p in procs if isinstance(procs,list) else []:
    env=p.get("pm2_env") or {}
    if env.get("name")!=name: continue
    live=env.get("MC_API_TOKEN") or ""
    sys.exit(0 if live and hashlib.sha256(live.encode()).hexdigest()==wh else 1)
sys.exit(1)'
}

# cc_reload_live_token_from_env_local — reload the running CC process env
# from .env.local through the CANONICAL ecosystem start (pm2 delete + start),
# so ecosystem.config.cjs evaluates process.env.MC_API_TOKEN from the exported
# .env.local value and bakes it into the new child env. Next.js .env.local
# auto-load cannot shadow a pm2 child env token, and `pm2 restart
# --update-env` cannot fix a key the caller shell does not carry — this is
# the remediation verify-tenant-readiness.py names. Bounded: reloads ONLY on
# a proven hash mismatch; requires the process to answer /api/health 200
# after; any failure leaves the running process untouched and returns 1 so
# FINAL stamps tenantReadiness honestly. Never logs either token.
cc_reload_live_token_from_env_local() {
  cc_live_token_matches_env_local && return 0
  [[ -f "$DASHBOARD_DIR/ecosystem.config.cjs" ]] || return 1
  command -v pm2 >/dev/null 2>&1 || return 1
  local tok db
  tok="$(cc_env_get "$DASHBOARD_DIR/.env.local" MC_API_TOKEN)"
  db="$(cc_env_get "$DASHBOARD_DIR/.env.local" DATABASE_PATH)"
  [[ -n "$tok" ]] || return 1
  pm2 delete "$CC_PM2_NAME" >/dev/null 2>&1 || true
  ( cd "$DASHBOARD_DIR" \
      && CC_PORT="$DASHBOARD_PORT" \
         DATABASE_PATH="${db:-}" \
         CC_INSTALL_DIR="$DASHBOARD_DIR" \
         MC_API_TOKEN="$tok" \
         pm2 start "$DASHBOARD_DIR/ecosystem.config.cjs" --update-env >>"$LOG_FILE" 2>&1 ) || return 1
  tok=""
  local _i _ok=0
  for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if cc_live_health_ok; then _ok=1; break; fi
    sleep 2
  done
  [[ "$_ok" == "1" ]] || return 1
  cc_live_token_matches_env_local
}
# <<< CC-TOKEN-RELOAD-END

# _phase6_pm2_online — the CANONICAL app is online with a live pid.
# `pm2 start` returning zero proves only that pm2 accepted the command; the
# child may still be starting, may already have exited, or may never have bound.
_phase6_pm2_online() {
  pm2 jlist 2>/dev/null | CC_PHASE6_APP="$CC_PM2_NAME" python3 -c "
import json,os,sys
try: procs=json.load(sys.stdin)
except Exception: sys.exit(1)
name=os.environ['CC_PHASE6_APP']
for p in procs:
    if p.get('name')==name and p.get('pid') and p.get('pm2_env',{}).get('status')=='online':
        sys.exit(0)
sys.exit(1)"
}

# _phase6_manifest_verifies — the source-valid manifest exists AND the live
# source tree still vouches for the served artifact (PRES-046). Never written
# by hand; verified through CC's own library.
_phase6_manifest_verifies() {
  local inv="$DASHBOARD_DIR/.next/build-inventory.json"
  local lib="$DASHBOARD_DIR/scripts/lib/build-inventory.sh"
  [[ -f "$inv" && -f "$lib" ]] || return 1
  bash "$lib" --verify "$DASHBOARD_DIR" >/dev/null 2>&1
}

# cc_phase6_serving_proof — phase 6 is DONE only when the box is proven serving.
# Item 03: a zero exit from `pm2 start` used to set commandCenterPhase6Done=true
# while the child was still starting — the install log showed pm2 start at line
# 1228 and `phase=6 done` one second later at 1240, with zero health probes in
# between, and the child then exited 78 (missing build-inventory.json).
#
# Three independent checks, all required:
#   (a) canonical process online on two probes `wait_s` apart (an unrelated or
#       short-lived listener fails this),
#   (b) local /api/health answers the EXACT payload (status=ok, no pending
#       migrations, no gap) via cc_live_health_ok,
#   (c) the content manifest exists and verifies against the live source tree.
#
# A CURRENT PRES-046 refusal receipt (exit 78) is classified as rebuild /
# config-repair required and returns 2 — never a blind restart loop.
# Timeout returns 1; the caller must keep pending state, never stamp done.
cc_phase6_serving_proof() {
  local attempts="${1:-30}" wait_s="${2:-2}" attempt=0 rc=0
  local refused="$DASHBOARD_DIR/.cc-state/cc-start-refused.json"
  while (( attempt < attempts )); do
    attempt=$((attempt+1))
    if _phase6_pm2_online && sleep "$wait_s" && _phase6_pm2_online && cc_live_health_ok && _phase6_manifest_verifies; then
      log "INFO" "phase=6 serving proof passed: canonical process online, local health exact, manifest verifies (attempt $attempt)"
      return 0
    fi
    # Deterministic refusal: a fresh receipt means cc-start exited 78 for a
    # content reason. Restarting cannot fix it, so stop and classify.
    if [[ -f "$refused" ]]; then
      local _rstat _rmtime
      _rmtime=$(stat -f %m "$refused" 2>/dev/null) || _rmtime=$(stat -c %Y "$refused" 2>/dev/null) || _rmtime=0
      local ref_age=$(( $(date +%s) - ${_rmtime:-0} ))
      if (( ref_age < 300 )); then
        log "ERROR" "phase=6 serving proof: cc-start refused deterministically (PRES-046 exit 78) — rebuild/config-repair required, NOT a restart loop. Receipt: $refused"
        return 2
      fi
    fi
    log "WARN" "phase=6 serving proof: not proven serving yet (attempt $attempt/$attempts)"
    sleep "$wait_s"
  done
  log "ERROR" "phase=6 serving proof timed out after $attempts probes — phase stays pending; this is NOT a done state"
  return 1
}

# ======================================================================
# CC CONVERGE DURABLE GUARDS — Kanban-dead recurrence fix (v12.9.31)
# ======================================================================
# ROOT CAUSE (proven on a client box): Phase 6 pulled fresh CC source and ran
# `npm install` — whose `postinstall` only `npm rebuild`s the better-sqlite3
# native addon — then restarted pm2. It NEVER ran `next build`. `npm start` ->
# scripts/cc-start.sh -> `next start` serves the pre-existing `.next` bundle,
# which predates the pulled source. The Next.js instrumentation hook
# (src/instrumentation.ts -> registerCronJobs) that registers the
# intake-advance + backlog-redispatch sweeps is compiled INTO `.next`; a stale
# bundle omits them, so nothing polls the backlog and cards stick in Backlog
# (dispatch_attempts stays 0). Three runtime env vars were also never
# provisioned, so even a fresh build fails closed:
#   * OPENCLAW_GATEWAY_TOKEN empty  -> the Bridge cannot auth to the local
#     gateway (auth.mode=token boxes).
#   * SOVEREIGN_DEFAULT_MODEL unset -> AF-MODEL-SOVEREIGNTY blocks every text
#     dispatch when nothing else resolves a model (null model_id root cause).
#   * MC_API_TOKEN / WEBHOOK_SECRET unset -> newer CC middleware REJECTS the
#     ingest + agent-completion webhooks (fail-closed) unless
#     ALLOW_INSECURE_OPEN_API=true.
#
#   * ROLE_LIBRARY_PATH unset -> converge(scope=sops) imports ZERO role-library
#     rows on any box whose role library lives under $OC_ROOT/workspace (i.e.
#     every Mac). See (5) below — this is the C2 root cause.
#
# The two guards below make a converge self-healing + idempotent:
#   (1) cc_ensure_fresh_build  — rebuild `.next` IFF it is stale vs source.
#   (2)+(3)+(4)+(5)+(6) cc_write_env_local — additively provision the five env families
#       into CC .env.local (0600) from the box's OWN gateway token + primary TEXT
#       model + on-disk role library. Existing operator values are ALWAYS
#       preserved; generated secrets are written once and reused (never rotated).
#       Secret VALUES are never logged/printed — only the key name + a
#       SET/preserved/skipped label.
# ----------------------------------------------------------------------

# _cc_mtime — epoch mtime of a file, portable across BSD (Mac) and GNU (Linux).
# GNU form FIRST: on Linux, `stat -f` means FILESYSTEM status and prints six
# lines to stdout before failing over, and under `set -u` the callers' `-gt`
# comparison then dies on "File: unbound variable" (every VPS box, run silently
# ending after "update.sh reported success"). BSD rejects `-c` with no stdout.
# Always prints a plain integer.
_cc_mtime() {
  local m
  m="$(stat -c %Y "$1" 2>/dev/null || stat -f %m "$1" 2>/dev/null)"
  [[ "$m" =~ ^[0-9]+$ ]] && echo "$m" || echo 0
}

# _cc_gen_secret — a strong random hex secret (openssl -> python3 -> urandom).
_cc_gen_secret() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex 32 2>/dev/null && return 0; fi
  if command -v python3 >/dev/null 2>&1; then python3 -c 'import secrets;print(secrets.token_hex(32))' 2>/dev/null && return 0; fi
  head -c 32 /dev/urandom 2>/dev/null | od -An -tx1 | tr -d ' \n'
}

# _cc_model_is_sovereign — exit 0 when the model id is a valid sovereign DEFAULT
# for a TEXT task: non-empty and NOT a free default (no vendor is forbidden).
# Mirrors the CC model-selector rules (`:free`/openrouter free) so the value we write is actually HONOURED by resolveSovereignDefault
# rather than silently dropped. Case-insensitive.
_cc_model_is_sovereign() {
  local m
  m="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  [[ -n "$m" ]] || return 1
  case "$m" in
    openrouter/free|*:free) return 1 ;;                # free default — forbidden
  esac
  return 0
}

# _cc_is_retired_ollama_flash — exit 0 when the id is one of the Ollama Cloud
# deepseek-v4-flash ids RETIRED on 2026-09-25 (HTTP 410): deepseek-v4-flash,
# :cloud, :0731, :0731-cloud, bare or behind an ollama/ or ollama-cloud/ prefix.
# DeepSeek DIRECT ids (ds/, deepseek/ provider) and OpenRouter ids are LIVE and
# never match. Case-insensitive.
_cc_is_retired_ollama_flash() {
  local m re='^(ollama(-cloud)?/)?deepseek-v4-flash(:cloud|:0731(-cloud)?)?$'
  m="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  [[ "$m" =~ $re ]]
}

# _cc_box_default_model: echo THIS box's configured default TEXT model id
# (agents.defaults.model.primary, or the plain-string agents.defaults.model),
# or empty when the box has none. Read from the box's own openclaw.json:
# never a hardcoded model name.
_cc_box_default_model() {
  [[ -n "${OC_CONFIG:-}" && -f "${OC_CONFIG:-}" ]] || { printf ''; return 0; }
  command -v jq >/dev/null 2>&1 || { printf ''; return 0; }
  jq -r '
    (if (.agents.defaults.model | type) == "object"
     then (.agents.defaults.model.primary? // "")
     else (.agents.defaults.model? // "") end)
    | select(type == "string")
  ' "${OC_CONFIG:-}" 2>/dev/null | head -n 1
}

# _cc_live_model_id: echo the id unchanged when it is live. When the id is a
# RETIRED Ollama deepseek-v4-flash id, no successor is prescribed by name:
# resolve instead to THIS box's configured default model. Echoes empty when
# the box has no usable configured default, so callers skip the dead id.
_cc_live_model_id() {
  if _cc_is_retired_ollama_flash "${1:-}"; then
    local def
    def="$(_cc_box_default_model)"
    if [[ -n "$def" ]] && ! _cc_is_retired_ollama_flash "$def"; then
      printf '%s' "$def"
    fi
  else
    printf '%s' "${1:-}"
  fi
}

# cc_resolve_sovereign_model — echo the box's OWN primary TEXT model id (or empty
# when none qualifies). Precedence, first sovereign candidate wins:
#   1. CC_SOVEREIGN_DEFAULT_MODEL env  (explicit operator override, per client)
#   2. .agents.defaults.model.primary  (box-wide default text model)
#   3. main/head agent .model.primary  (list entry named Main/main, else list[0])
#   4. .agents.defaults.model.fallbacks[]  (first sovereign fallback)
#   5. .agents.defaults.model            (plain-string form, if used)
# NEVER a hardcoded shared model — everything is read from THIS box's config.
cc_resolve_sovereign_model() {
  if [[ -n "${CC_SOVEREIGN_DEFAULT_MODEL:-}" ]] && _cc_model_is_sovereign "$CC_SOVEREIGN_DEFAULT_MODEL"; then
    local env_live
    env_live="$(_cc_live_model_id "$CC_SOVEREIGN_DEFAULT_MODEL")"
    if [[ -n "$env_live" ]]; then printf '%s' "$env_live"; return 0; fi
    # The operator override names a RETIRED id and the box's configured
    # default cannot stand in for it: fall through to the config candidates.
  fi
  [[ -f "$OC_CONFIG" ]] || { printf ''; return 0; }
  command -v jq >/dev/null 2>&1 || { printf ''; return 0; }
  local candidates cand
  candidates="$(jq -r '
    [ .agents.defaults.model.primary?,
      .agents.entries.main.model.primary?,
      ( (.agents.list // []) | map(select(.name=="Main" or .name=="main")) | .[0].model.primary? ),
      ( [(.agents.entries // {})[]] | .[0].model.primary? ),
      .agents.list[0].model.primary?,
      ( (.agents.defaults.model.fallbacks? // [])[] ),
      .agents.defaults.model?
    ] | map(select(type=="string" and . != "")) | .[]
  ' "$OC_CONFIG" 2>/dev/null)"
  while IFS= read -r cand; do
    [[ -z "$cand" ]] && continue
    cand="$(_cc_live_model_id "$cand")"
    if _cc_model_is_sovereign "$cand"; then printf '%s' "$cand"; return 0; fi
  done <<< "$candidates"
  printf ''
}

# _cc_model_is_ollama_cloud — exit 0 when the id targets the client's Ollama
# Cloud provider (the ONLY sanctioned QC-judge provider). Mirrors the CC
# qc-scorer isOllamaCloudModel(): the registry form ollama-cloud/<m>, the legacy
# ollama/<m>:cloud shape, and a bare <m>:cloud tag (the ':cloud' suffix is
# authoritative). Case-insensitive.
_cc_model_is_ollama_cloud() {
  local m
  m="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  [[ -n "$m" ]] || return 1
  case "$m" in
    ollama-cloud/*) return 0 ;;
  esac
  [[ "$m" == *":cloud"* ]] && return 0
  return 1
}

# _cc_model_is_reasoning_judge — exit 0 when the id is an ELIGIBLE QC judge:
# a client-owned Ollama Cloud model (above) from a strong GENERAL-REASONING
# family and NOT a code model. QC-08 operator decision (Trevor): the judge must
# be a strong general reasoner — deepseek / glm / qwen3 / gpt-oss / mistral — and
# NEVER a *-code / *-coder model (rejected outright), nor an embedding model.
# Case-insensitive.
_cc_model_is_reasoning_judge() {
  local m
  m="$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')"
  _cc_model_is_ollama_cloud "$m" || return 1
  case "$m" in
    *coder*|*-code*|*code-*|*:code*|*embed*) return 1 ;;   # never a code/embedding model
  esac
  case "$m" in
    *deepseek*|*glm*|*qwen3*|*gpt-oss*|*mistral*|*ministral*|*mixtral*) return 0 ;;
  esac
  return 1
}

# _cc_normalize_judge_id — return the QC_JUDGE_MODEL value from a client model id,
# PRESERVING the client's own naming (the ':cloud' tag) and stripping only a
# leading provider prefix (ollama/ or ollama-cloud/). The CC qc-scorer accepts
# the bare '<m>:cloud' form directly (isOllamaCloudModel matches ':cloud') and
# sends it VERBATIM to the box's Ollama Cloud endpoint — so the judge uses the
# SAME model naming the client's own agents already route through (whatever that
# endpoint is). We deliberately do NOT rewrite '<m>:cloud' -> 'ollama-cloud/<m>':
# that would strip the ':cloud' tag some endpoints require (verified on the
# operator's own box — the local Ollama proxy 404s on the bare id, 200s on <m>:cloud).
_cc_normalize_judge_id() {
  local id="${1:-}"
  id="${id#ollama-cloud/}"
  id="${id#ollama/}"
  printf '%s' "$id"
}

# cc_resolve_judge_model — echo a client-owned Ollama Cloud GENERAL-REASONING
# model id to use as the Command Center QC judge (QC-08), or empty when the
# client has none eligible.
#
# ⛔ Sovereignty: the judge MUST be one of THIS client's OWN models — never a
# hardcoded fleet default that could point at another client's key. Source is the
# box's OWN openclaw.json (the same store cc_resolve_sovereign_model reads): the
# ollama / ollama-cloud provider model lists plus the agent model
# defaults/fallbacks. When the client has NO eligible general-reasoning cloud
# model we return EMPTY and the caller leaves QC_JUDGE_MODEL UNSET (fail-closed is
# correct — the CC scorer holds tasks for human review) and logs a clear "judge
# not provisioned — needs a client model" line. We never guess or borrow.
#
# Family precedence (Trevor's decision): deepseek > glm > qwen3 > gpt-oss >
# mistral/ministral. A *-code model is never eligible. An explicit per-client
# operator override (CC_QC_JUDGE_MODEL) still must be a client-owned reasoning
# cloud model.
cc_resolve_judge_model() {
  if [[ -n "${CC_QC_JUDGE_MODEL:-}" ]] && _cc_model_is_reasoning_judge "$(_cc_live_model_id "$CC_QC_JUDGE_MODEL")"; then
    _cc_normalize_judge_id "$(_cc_live_model_id "$CC_QC_JUDGE_MODEL")"; return 0
  fi
  [[ -f "$OC_CONFIG" ]] || { printf ''; return 0; }
  command -v jq >/dev/null 2>&1 || { printf ''; return 0; }
  local ids
  ids="$(jq -r '
    [ (.models.providers["ollama-cloud"].models[]?.id),
      (.models.providers["ollama"].models[]?.id),
      (.agents.defaults.model.primary?),
      ((.agents.defaults.model.fallbacks? // [])[]),
      ((.agents.list // []) + [(.agents.entries // {})[]] | map(.model.primary?) | .[]),
      ((.agents.list // []) + [(.agents.entries // {})[]] | map(.model.fallbacks? // []) | add // [] | .[])
    ] | map(select(type=="string" and . != "")) | unique | .[]
  ' "$OC_CONFIG" 2>/dev/null)"
  local fam id lid
  for fam in deepseek glm qwen3 gpt-oss mistral ministral; do
    while IFS= read -r id; do
      [[ -z "$id" ]] && continue
      id="$(_cc_live_model_id "$id")"
      _cc_model_is_reasoning_judge "$id" || continue
      lid="$(printf '%s' "$id" | tr '[:upper:]' '[:lower:]')"
      case "$lid" in
        *"$fam"*) _cc_normalize_judge_id "$id"; return 0 ;;
      esac
    done <<< "$ids"
  done
  printf ''
}

# cc_env_has_nonempty — exit 0 when KEY exists in the env file with a non-empty
# value. (KEY is [A-Z_]+ here, so it carries no regex metacharacters.)
cc_env_has_nonempty() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 1
  if [[ "$file" == "${DASHBOARD_DIR:-}/.env.local" ]]; then
    python3 - "$SKILL_DIR/../shared-utils" "$file" "$key" <<'PYPRESENT'
import sys
sys.path.insert(0, sys.argv[1])
from service_env import read_env
try: values = read_env(sys.argv[2])
except (ValueError, OSError): raise SystemExit(2)
raise SystemExit(0 if values.get(sys.argv[3]) else 1)
PYPRESENT
    return $?
  fi
  # `export KEY=v` is present too; missing it would append a second, competing line.
  grep -qE "^[[:space:]]*(export[[:space:]]+)?${key}=[^[:space:]]" "$file" 2>/dev/null
}

# cc_env_set_if_absent — additive + idempotent env writer. Sets KEY=VALUE only
# when KEY is absent or empty; a pre-existing non-empty value is PRESERVED (never
# overwrite an operator's setting, never rotate a secret). Atomic (temp+mv),
# 0600. The VALUE is never echoed to a log. Returns 0=newly set, 2=preserved,
# 1=write error.
cc_env_set_if_absent() {
  local file="$1" key="$2" val="$3" tmp assignment
  if cc_env_has_nonempty "$file" "$key"; then
    return 2
  else
    [[ "$?" == 1 ]] || return 1
  fi
  if [[ "$file" == "${DASHBOARD_DIR:-}/.env.local" ]]; then
    # The value goes in on stdin (printf is a builtin): never argv, never the environment.
    assignment=$(printf '%s' "$val" | python3 -c 'import sys
sys.path.insert(0, sys.argv[1])
from service_env import encode_assignment
try: print(encode_assignment(sys.argv[2], sys.stdin.read()))
except ValueError: raise SystemExit("Service configuration value cannot be written losslessly")' \
      "$SKILL_DIR/../shared-utils" "$key") || return 1
  else
    # Agent secret files keep their existing consumer contract.
    assignment="$key=$val"
  fi
  tmp="$(mktemp "${file}.tmp.XXXXXX")" || return 1
  if [[ -f "$file" ]]; then
    # Drop any empty or commented placeholder for KEY; keep every other line.
    grep -vE "^[[:space:]]*#?[[:space:]]*${key}=" "$file" > "$tmp" 2>/dev/null || true
  fi
  printf '%s\n' "$assignment" >> "$tmp"
  if mv "$tmp" "$file"; then
    chmod 600 "$file" 2>/dev/null || true
    return 0
  fi
  rm -f "$tmp" 2>/dev/null || true
  return 1
}

# cc_env_correct_retired: when KEY holds a RETIRED Ollama deepseek-v4-flash id,
# replace it with THIS box's configured default model (agents.defaults.model
# in the box's own openclaw.json): no successor model is prescribed by name.
# When the box has no usable configured default, the retired value is left
# untouched and the echo says so, so the operator can ask the client to choose
# a model. Any other value is left untouched. Echoes "corrected(<old> -> <new>)",
# "retired-unresolved(<old>)", or nothing. Returns 0 either way.
cc_env_correct_retired() {
  local file="$1" key="$2" cur new tmp
  cur="$(cc_env_get "$file" "$key" 2>/dev/null || true)"
  [[ -n "$cur" ]] || return 0
  _cc_is_retired_ollama_flash "$cur" || return 0
  new="$(_cc_live_model_id "$cur")"
  if [[ -z "$new" || "$new" == "$cur" ]]; then
    printf 'retired-unresolved(%s)' "$cur"
    return 0
  fi
  tmp="$(mktemp "${file}.tmp.XXXXXX")" || return 0
  grep -vE "^[[:space:]]*#?[[:space:]]*${key}=" "$file" > "$tmp" 2>/dev/null || true
  if mv "$tmp" "$file"; then
    chmod 600 "$file" 2>/dev/null || true
    cc_env_set_if_absent "$file" "$key" "$new" >/dev/null && printf 'corrected(%s -> %s)' "$cur" "$new"
  else
    rm -f "$tmp" 2>/dev/null || true
  fi
  return 0
}

# cc_env_get — echo KEY's value from an env file (empty when absent). Reads the
# literal service assignment using the shared Next-compatible format. The value is returned on stdout for capture
# only — NEVER logged. (KEY is [A-Z_]+ here, so it carries no regex metacharacters.)
cc_env_get() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 0
  python3 - "$SKILL_DIR/../shared-utils" "$file" "$key" <<'PYENV'
import sys
sys.path.insert(0, sys.argv[1])
from service_env import read_env
print(read_env(sys.argv[2]).get(sys.argv[3], ''), end='')
PYENV
}

# cc_mirror_api_auth_to_agent_secrets — WRITE-BACK-401 durable fix.
#
# A dispatched DEPARTMENT agent writes its result back to the Command Center task
# API (POST /api/tasks/:id/activities, /deliverables, PATCH :id status). Those
# calls must present `Authorization: Bearer $MC_API_TOKEN` (and, for the signed
# ingest/status routes, an HMAC over WEBHOOK_SECRET) or the fail-closed middleware
# rejects them 401 and the finished task freezes in_progress. But dept agents read
# those secrets from their OpenClaw RUNTIME env ($OC_ROOT/secrets/.env — the same
# file the GHL keys live in), NOT from the CC server's .env.local that
# cc_write_env_local provisions. This mirrors the SAME values into the agent
# secrets env so `$MC_API_TOKEN` actually resolves agent-side and the write-back
# authenticates instead of 401ing.
#
# This function only fills what is missing; cc_realign_agent_secrets (below) then
# corrects a value that differs from .env.local. The secret VALUE is never echoed
# to a log, and the file is 0600.
cc_mirror_api_auth_to_agent_secrets() {
  local envf="$1" secrets_dir secrets_env tok whs t_status w_status
  secrets_dir="$OC_ROOT/secrets"
  secrets_env="$secrets_dir/.env"
  [[ -d "$secrets_dir" ]] || ( umask 077; mkdir -p "$secrets_dir" ) 2>/dev/null || true
  if [[ ! -d "$secrets_dir" ]]; then
    log "WARN" "cc-env: $secrets_dir missing — dept-agent MC_API_TOKEN mirror skipped (write-backs may 401)"
    return 0
  fi
  if [[ ! -f "$secrets_env" ]]; then ( umask 177; : > "$secrets_env" ) 2>/dev/null || true; fi
  chmod 600 "$secrets_env" 2>/dev/null || true

  tok="$(cc_env_get "$envf" MC_API_TOKEN)"
  whs="$(cc_env_get "$envf" WEBHOOK_SECRET)"

  t_status="skipped(no-token-in-.env.local; insecure-open posture?)"
  w_status="skipped(no-secret-in-.env.local)"
  if [[ -n "$tok" ]]; then
    if cc_env_has_nonempty "$secrets_env" MC_API_TOKEN; then
      t_status="preserved(existing-agent-value)"
    elif cc_env_set_if_absent "$secrets_env" MC_API_TOKEN "$tok" >/dev/null; then
      t_status="mirrored(from-cc-.env.local)"
    fi
  fi
  if [[ -n "$whs" ]]; then
    if cc_env_has_nonempty "$secrets_env" WEBHOOK_SECRET; then
      w_status="preserved(existing-agent-value)"
    elif cc_env_set_if_absent "$secrets_env" WEBHOOK_SECRET "$whs" >/dev/null; then
      w_status="mirrored(from-cc-.env.local)"
    fi
  fi
  tok=""; whs=""   # scrub from shell memory promptly
  chmod 600 "$secrets_env" 2>/dev/null || true
  log "INFO" "cc-env: dept-agent secrets MC_API_TOKEN ${t_status}; WEBHOOK_SECRET ${w_status} (dept agents can now auth CC task write-backs)"
  return 0
}

# cc_realign_agent_secrets — .env.local is the source: the middleware accepts only
# its value. Replaces a differing value on an existing agent-side line, adds no line,
# creates no code. Runs on full AND --update-only; preflight-credential-guard.sh
# accepts exactly this change.
cc_realign_agent_secrets() {
  local out
  if ! out="$(python3 -I "$SKILL_DIR/../shared-utils/cc_token_align.py" realign "$1" \
                "$OC_ROOT/secrets/.env" "$OC_ROOT/secrets/secrets.env" 2>&1)"; then
    log "ERROR" "cc-env: agent secrets realign failed: ${out}"
    return 0
  fi
  if [[ -n "$out" ]]; then log "INFO" "cc-env: agent secrets: ${out//$'\n'/; }"; fi
  if [[ "$out" == *"realigned(to-cc-.env.local)"* ]]; then
    log "WARN" "cc-env: GATEWAY RESTART NEEDED (once) — skills that read only their running environment keep the old value until then; this installer does not restart it"
  fi

  # Present is not enough: a DIFFERENT value 401s exactly like a missing one.
  local split_out parity split_rc=0
  split_out="$(python3 -I "$SKILL_DIR/../shared-utils/cc_token_align.py" split "$1" \
                 "$OC_ROOT/secrets/.env" "$OC_ROOT/secrets/secrets.env" 2>&1)" || split_rc=$?
  if [[ "$split_rc" -ne 0 ]]; then
    log "ERROR" "cc-env: POST-CONDITION FAILED — agent-side values differ from CC .env.local (or could not be compared): ${split_out}"
  fi
  parity="$SKILL_DIR/../scripts/check-cc-token-parity.py"
  [[ -f "$parity" ]] || parity="$OC_ROOT/scripts/check-cc-token-parity.py"
  if [[ -f "$parity" ]]; then
    split_rc=0
    split_out="$(env -u MC_API_TOKEN python3 -I "$parity" --oc-root "$OC_ROOT" --cc-env "$1" 2>&1)" || split_rc=$?
    if [[ "$split_rc" -eq 1 ]]; then
      log "ERROR" "cc-env: POST-CONDITION FAILED — ${split_out//$'\n'/; }"
    fi
  fi
  return 0
}

# cc_write_env_local — fixes (2)+(3)+(4)+(5)+(6). Provisions CC .env.local from the
# box's own config so a rebuild/reboot can never silently fail closed. Idempotent
# + additive; safe to re-run on every install/update/resume.
cc_write_env_local() {
  local dir="${DASHBOARD_DIR}" envf
  envf="${dir}/.env.local"
  if [[ ! -d "$dir" ]]; then
    log "WARN" "cc-env: $dir missing — skipping .env.local provisioning"
    return 0
  fi
  # Create the file with tight perms BEFORE any secret is written into it.
  if [[ ! -f "$envf" ]]; then ( umask 177; : > "$envf" ) 2>/dev/null || true; fi
  chmod 600 "$envf" 2>/dev/null || true

  # ---- (2) OPENCLAW_GATEWAY_TOKEN — box gateway token when auth.mode=token ----
  local gw_status="skipped" gw_mode gw_tok
  if cc_env_has_nonempty "$envf" OPENCLAW_GATEWAY_TOKEN; then
    gw_status="preserved(existing)"
  elif [[ -f "$OC_CONFIG" ]] && command -v jq >/dev/null 2>&1; then
    gw_mode="$(jq -r '.gateway.auth.mode // empty' "$OC_CONFIG" 2>/dev/null)"
    if [[ "$gw_mode" == "token" ]]; then
      gw_tok="$(jq -r '.gateway.auth.token // empty' "$OC_CONFIG" 2>/dev/null)"
      if [[ -n "$gw_tok" ]]; then
        if cc_env_set_if_absent "$envf" OPENCLAW_GATEWAY_TOKEN "$gw_tok" >/dev/null; then
          gw_status="set(from-box-gateway)"
        fi
        gw_tok=""   # scrub from shell memory promptly
      else
        gw_status="skipped(no-token-in-config)"
      fi
    else
      gw_status="skipped(auth.mode=${gw_mode:-unset})"
    fi
  else
    gw_status="skipped(no-openclaw-config-or-jq)"
  fi
  log "INFO" "cc-env: OPENCLAW_GATEWAY_TOKEN ${gw_status}"

  # ---- (3) SOVEREIGN_DEFAULT_MODEL — box's OWN primary TEXT model ----
  local sm_status model_id
  if cc_env_has_nonempty "$envf" SOVEREIGN_DEFAULT_MODEL; then
    sm_status="$(cc_env_correct_retired "$envf" SOVEREIGN_DEFAULT_MODEL)"
    sm_status="${sm_status:-preserved(existing)}"
  else
    model_id="$(cc_resolve_sovereign_model)"
    if [[ -n "$model_id" ]]; then
      cc_env_set_if_absent "$envf" SOVEREIGN_DEFAULT_MODEL "$model_id" >/dev/null \
        && sm_status="set(${model_id})"
    else
      sm_status="skipped(no-sovereign-text-model-in-box-config)"
    fi
  fi
  log "INFO" "cc-env: SOVEREIGN_DEFAULT_MODEL ${sm_status}"

  # ---- (3b) QC_JUDGE_MODEL — client-owned Ollama Cloud GENERAL-REASONING judge --
  # QC-08 (operator decision): the Command Center quality-review JUDGE runs on the
  # CLIENT's OWN Ollama Cloud model — NEVER an operator/shared paid key, and NEVER
  # a *-code model. Root cause this fixes: with NO QC_JUDGE_MODEL (and no dept-QC-
  # agent model column) the CC qc-scorer's resolveClientJudgeModel() returns null
  # and every review fails CLOSED to heuristic 'no-key' — the task sits in `review`
  # forever and the board silently completes NOTHING. We provision a general-
  # reasoning judge from THIS box's own models so review can actually pass.
  #
  # JUDGE != WRITER design note: the CC scorer only enforces judge!=writer when the
  # WRITER model is known (input.writerModel). Today every agents.model column is
  # blank fleet-wide (verified on the operator's own box: 0 of 290 agents carry a
  # model), so writerModel is null and the equality guard is SKIPPED — therefore
  # ANY eligible client-owned reasoning model is a safe judge. When agent models
  # are later populated, cc_resolve_judge_model's family precedence still picks a
  # deepseek/glm/qwen3 judge that will differ from a kimi/other writer in practice.
  #
  # Idempotent: an operator-set QC_JUDGE_MODEL is PRESERVED, never overwritten.
  # NOTE (endpoint dependency, flagged separately): scoring ALSO requires the box's
  # Ollama Cloud connector to reach a working endpoint with the client's key. On
  # the operator's own box the default https://ollama.com returned 401 for every
  # stored key and the working sovereign path was the box's local Ollama proxy
  # (OLLAMA_CLOUD_BASE_URL). Provisioning that endpoint is intentionally OUT OF
  # SCOPE here (per-box; never guess another box's endpoint) — this block sets
  # only the judge NAME, from the client's own models.
  local jm_status judge_id
  if cc_env_has_nonempty "$envf" QC_JUDGE_MODEL; then
    jm_status="$(cc_env_correct_retired "$envf" QC_JUDGE_MODEL)"
    jm_status="${jm_status:-preserved(existing)}"
  else
    judge_id="$(cc_resolve_judge_model)"
    if [[ -n "$judge_id" ]]; then
      cc_env_set_if_absent "$envf" QC_JUDGE_MODEL "$judge_id" >/dev/null \
        && jm_status="set(${judge_id})"
    else
      jm_status="UNSET — judge not provisioned: this box's openclaw.json has no eligible client general-reasoning Ollama Cloud model (deepseek/glm/qwen3/gpt-oss/mistral, non-code). QC fail-closes to human review until one exists. (never guess/borrow a shared key)"
    fi
  fi
  log "INFO" "cc-env: QC_JUDGE_MODEL ${jm_status}"

  # ---- (4) API-auth posture — never leave the middleware silently fail-closed --
  # Preserve any posture already chosen. Otherwise DEFAULT to provisioning real
  # secrets (secure — webhooks authenticate). A Cloudflare-Access box may opt into
  # the legacy open posture (matching the proven CF-Access remediation) by setting
  # CC_ALLOW_INSECURE_OPEN_API=true (or CC_API_AUTH_MODE=insecure).
  local api_status
  if cc_env_has_nonempty "$envf" ALLOW_INSECURE_OPEN_API \
     || { cc_env_has_nonempty "$envf" MC_API_TOKEN && cc_env_has_nonempty "$envf" WEBHOOK_SECRET; }; then
    api_status="preserved(existing-posture)"
  elif [[ "${CC_ALLOW_INSECURE_OPEN_API:-}" == "true" || "${CC_API_AUTH_MODE:-}" == "insecure" ]]; then
    cc_env_set_if_absent "$envf" ALLOW_INSECURE_OPEN_API "true" >/dev/null
    api_status="set(ALLOW_INSECURE_OPEN_API=true; CF-Access box)"
  else
    # Adopt what the agents already hold; generate only when no copy exists anywhere.
    local adopt_out ws
    ws="$(jq -r '.agents.defaults.workspace // empty' "$OC_CONFIG" 2>/dev/null || true)"
    ws="${ws/#\~/$HOME}"
    if adopt_out="$(python3 -I "$SKILL_DIR/../shared-utils/cc_token_align.py" adopt "$envf" \
         "$OC_ROOT/secrets/.env" "$OC_ROOT/secrets/secrets.env" "$OC_ROOT/.env" \
         "$OC_ROOT/workspace/.env" "${ws:-$OC_ROOT/workspace}/.env" "$HOME/clawd/secrets/.env" \
         "$OC_ROOT"/service-env/*.env 2>&1)"; then
      if [[ -n "$adopt_out" ]]; then log "INFO" "cc-env: ${adopt_out//$'\n'/; }"; fi
      cc_env_has_nonempty "$envf" MC_API_TOKEN   || cc_env_set_if_absent "$envf" MC_API_TOKEN   "$(_cc_gen_secret)" >/dev/null
      cc_env_has_nonempty "$envf" WEBHOOK_SECRET || cc_env_set_if_absent "$envf" WEBHOOK_SECRET "$(_cc_gen_secret)" >/dev/null
      api_status="set(MC_API_TOKEN+WEBHOOK_SECRET provisioned)"
    else
      log "ERROR" "cc-env: no Command Center code was created or copied — ${adopt_out//$'\n'/; }"
      api_status="NOT provisioned (see the error above)"
    fi
  fi
  log "INFO" "cc-env: API-auth ${api_status}"

  # ---- (5) ROLE_LIBRARY_PATH — WHERE THE ROLE LIBRARY ACTUALLY LIVES ---------
  # THE C2 ROOT CAUSE, and the reason converge(scope=sops) has always imported
  # ZERO role-library rows on this fleet. Established by a supervised converge
  # against a throwaway CC (isolated DB + port), NOT by reading code:
  #
  #   converge/route.ts   -> departmentsPath = resolveDepartmentsTreePath() ?? undefined
  #   migrations.ts       -> resolveDepartmentsTreePath() searches ONLY the ZHC
  #                          company roots: $ZERO_HUMAN_COMPANY_DIR, the sibling of
  #                          a resolved departments.json, and newestZhcChild()
  #                          (~/Downloads/openclaw-master-files/zero-human-company,
  #                          /data/openclaw-master-files/..., ~/clawd/zero-human-company)
  #   role-library-import -> when that returns null, falls back to ROLE_LIBRARY_PATH,
  #                          else <OPENCLAW_WORKSPACE_PATH>/departments, whose default
  #                          is the DOCKER-ONLY '/data/.openclaw/workspace'.
  #
  # So the box's REAL role library — $OC_ROOT/workspace/departments — is invisible
  # to the Command Center on any Mac: no ZHC company tree exists on a client box,
  # and /data/.openclaw/workspace does not exist outside Docker. discoverRoleHowTos()
  # then does `if (!isDir(departmentsPath)) return []` — it does NOT throw — so the
  # import silently scans NOTHING, converge returns HTTP 200 {"ok":true,
  # "sops":{"imported":0,"updated":0}}, and 0 role-library rows land. Forever.
  # (Measured on a throwaway CC pointed at a departments-less HOME: 0 role rows.
  # Same CC, same DB, ROLE_LIBRARY_PATH pinned: 690 rows across 70 departments.)
  #
  # ROLE_LIBRARY_PATH is the CC's OWN documented highest-precedence override, and
  # it is honoured EXACTLY in the broken case: converge passes an explicit
  # departmentsPath only when it FOUND a ZHC tree (which already imports fine), and
  # falls through to this env var when it did not. Pinning it therefore repairs the
  # broken shape without overriding the working one.
  #
  # Written BEFORE the CC is started/restarted (Phase 6 order: cc_write_env_local ->
  # db:push -> pm2 start|restart), so the board boots already knowing where its role
  # library is. No extra restart, and Phase 6i's converge just works.
  local rl_status rl_dir rl_howtos
  rl_dir="$OC_ROOT/workspace/departments"
  if cc_env_has_nonempty "$envf" ROLE_LIBRARY_PATH; then
    # Operator override wins, as everywhere else in this function. If it points at
    # nothing, Phase 6i's row gate fails the install LOUDLY (naming this key) rather
    # than importing 0 rows behind a green check.
    rl_status="preserved(existing)"
  elif [[ -d "$rl_dir" ]]; then
    rl_howtos="$(find -L "$rl_dir" -name how-to.md -type f 2>/dev/null | wc -l | tr -d ' ')"
    if [[ "${rl_howtos:-0}" -ge 1 ]]; then
      cc_env_set_if_absent "$envf" ROLE_LIBRARY_PATH "$rl_dir" >/dev/null
      rl_status="set($rl_dir; $rl_howtos role how-to.md)"
    else
      # Directory exists but holds no role how-tos — pinning it would tell the CC to
      # import from an empty tree. Leave unset so the CC's own ZHC resolution still
      # gets its chance; Phase 6i decides on EVIDENCE (rows), not on this guess.
      rl_status="skipped(no how-to.md under $rl_dir)"
    fi
  else
    rl_status="skipped($rl_dir not present)"
  fi
  log "INFO" "cc-env: ROLE_LIBRARY_PATH ${rl_status}"

  # WRITE-BACK-401 durable fix: mirror MC_API_TOKEN + WEBHOOK_SECRET into the
  # dept-agent OpenClaw runtime secrets env so a dispatched agent's $MC_API_TOKEN
  # resolves and its task write-backs authenticate (else they 401 and finished
  # work freezes in_progress). Idempotent; preserves any existing agent value.
  #
  # D6 credential-drift guard: first-time PROVISIONING (adding or filling a line in
  # the guarded store) runs on a FULL install only; --update-only never adds one, or
  # preflight-credential-guard.sh reverts the whole box. Realigning a DIFFERING value
  # to .env.local runs in both modes: it is the one change that guard accepts.
  if [[ "$UPDATE_ONLY" == "true" ]]; then
    log "INFO" "cc-env: --update-only — no missing agent-side line is added (full install does that); differing values are realigned"
  else
    cc_mirror_api_auth_to_agent_secrets "$envf"
  fi
  cc_realign_agent_secrets "$envf"

  # STALE-CHECKOUT POST-CONDITION (loud): a box running an OLD on-box installer
  # (predating cc_mirror_api_auth_to_agent_secrets, Skill-32 v12.9.31) writes the
  # token to CC .env.local but never mirrors it to $OC_ROOT/secrets/.env — the
  # server is half-provisioned and dispatched dept agents 401 on write-back, so
  # the board silently stalls. This installer HAS the mirror, but we still assert
  # the post-condition so any future regression (or a bypassed mirror) screams
  # instead of failing silently. If .env.local carries a token but the agent
  # secrets env does not, say so LOUDLY and name the remedy.
  if cc_env_has_nonempty "$envf" MC_API_TOKEN \
     && ! cc_env_has_nonempty "$OC_ROOT/secrets/.env" MC_API_TOKEN; then
    log "ERROR" "cc-env: POST-CONDITION FAILED — MC_API_TOKEN is in CC .env.local but was NOT mirrored to $OC_ROOT/secrets/.env. Dept-agent write-backs will 401 and finished tasks freeze in_progress. Likely a STALE on-box Skill-32 checkout: update Skill 32 to current (>= v12.9.31) and re-run this installer."
  fi

  # ---- (6) OPENCLAW_PLATFORM for the Command Center boundary ----
  # The Command Center's platform.ts reads ONLY 'mac-mini' | 'vps-docker'
  # (plus a /data/.openclaw marker fallback). Onboarding speaks 'mac' | 'vps'
  # and must never rename its own consumers, so translate at this boundary:
  # vps -> vps-docker, mac -> mac-mini. Additive + idempotent like every other
  # family here (an operator-set value is preserved, never overwritten), so a
  # Docker install can never boot a Mac-shaped server and vice versa.
  local plat_status plat_value
  plat_value=""
  case "${OPENCLAW_PLATFORM:-}" in
    vps) plat_value="vps-docker" ;;
    mac) plat_value="mac-mini" ;;
  esac
  if cc_env_has_nonempty "$envf" OPENCLAW_PLATFORM; then
    plat_status="preserved(existing)"
  elif [[ -n "$plat_value" ]] && cc_env_set_if_absent "$envf" OPENCLAW_PLATFORM "$plat_value" >/dev/null; then
    plat_status="set($plat_value)"
  else
    plat_status="skipped(no-platform-detected)"
  fi
  log "INFO" "cc-env: OPENCLAW_PLATFORM ${plat_status}"

  # ---- (7) OPENCLAW_OWNER_CHAT_ID — the owner's own record, never allowFrom order ----
  # The Command Center resolves the owner ONLY from an explicit record (it once
  # guessed allowFrom[0] and sent a client's stop-cards to her spouse). Carry
  # the box's record into .env.local: the env, openclaw.json env.vars,
  # secrets/.env, then the build state's ownerChat. No record -> nothing written.
  local own_status own_id
  own_id="${OPENCLAW_OWNER_CHAT_ID:-}"
  if [[ -z "$own_id" && -f "$OC_CONFIG" ]] && command -v jq >/dev/null 2>&1; then
    own_id="$(jq -r '.env.vars.OPENCLAW_OWNER_CHAT_ID // empty' "$OC_CONFIG" 2>/dev/null)"
  fi
  [[ -z "$own_id" ]] && own_id="$(cc_env_get "$OC_ROOT/secrets/.env" OPENCLAW_OWNER_CHAT_ID 2>/dev/null || true)"
  if [[ -z "$own_id" && -f "$STATE_FILE" ]] && command -v jq >/dev/null 2>&1; then
    own_id="$(jq -r '.ownerChat // empty | select(. != 0 and . != "0") | tostring' "$STATE_FILE" 2>/dev/null)"
  fi
  [[ "$own_id" =~ ^-?[0-9]{6,20}$ ]] || own_id=""
  if cc_env_has_nonempty "$envf" OPENCLAW_OWNER_CHAT_ID; then
    own_status="preserved(existing)"
  elif [[ -n "$own_id" ]] && cc_env_set_if_absent "$envf" OPENCLAW_OWNER_CHAT_ID "$own_id" >/dev/null; then
    own_status="set(from-owner-record)"
  else
    own_status="skipped(no-owner-record)"
  fi
  log "INFO" "cc-env: OPENCLAW_OWNER_CHAT_ID ${own_status}"

  chmod 600 "$envf" 2>/dev/null || true
  [[ -f "$STATE_FILE" ]] && state_set '.commandCenterEnvLocalProvisioned = true' 2>/dev/null || true
  return 0
}

# cc_ensure_fresh_build — fix (1). Guarantee the served `.next` bundle matches the
# checked-out source, so `next start` runs the code that registers the
# intake-advance + backlog-redispatch sweeps. Idempotent: rebuilds ONLY when
# `.next/BUILD_ID` is missing or older than a build input; a no-change re-run does
# not rebuild. Returns 0=fresh bundle present, 1=build failed but a prior (stale)
# .next remains, 2=build failed and NO usable .next bundle exists.
cc_ensure_fresh_build() {
  local dir="${DASHBOARD_DIR}" nextid
  nextid="${dir}/.next/BUILD_ID"
  if [[ ! -d "$dir" ]]; then
    log "WARN" "cc-build: $dir missing — cannot build"
    return 2
  fi
  # Build inputs whose change must invalidate the bundle. Must stay in agreement
  # with the Command Center's _CCBI_TOPLEVEL_INPUTS (scripts/lib/build-inventory.sh);
  # CC's tests/unit/pres046-content-inventory.test.sh T12b asserts that agreement.
  #
  # `config/` is DELIBERATELY ABSENT (2026-09-11, paired with CC v7.3.2). It is
  # runtime data, not a compile input: nothing under the dashboard's src/ imports
  # a config/ file. It IS rewritten in normal operation — by the app itself (logo
  # save, company config, department edits) and by THIS script's own phase=6c
  # department sync, which runs AFTER the build/deploy phase. While config/ counted
  # as a build input, that post-deploy sync made the served bundle look stale to
  # every later check, and the CC's boot-time freshness guard then refused to start
  # the dashboard on its next pm2 restart. Keep runtime data out of this list.
  local inputs=( src public next.config.mjs next.config.js next.config.ts \
                 package.json package-lock.json tsconfig.json tailwind.config.ts \
                 postcss.config.mjs middleware.ts )
  local present=() p
  for p in "${inputs[@]}"; do [[ -e "$dir/$p" ]] && present+=("$dir/$p"); done

  local need_build=0
  if [[ ! -f "$nextid" ]]; then
    need_build=1
    log "INFO" "cc-build: no .next/BUILD_ID present — production build required"
  elif [[ ${#present[@]} -gt 0 ]] \
       && [[ -n "$(find "${present[@]}" -newer "$nextid" 2>/dev/null | head -n1)" ]]; then
    need_build=1
    log "INFO" "cc-build: source newer than .next/BUILD_ID — stale bundle, rebuild required"
  fi

  if [[ "$need_build" -eq 0 ]]; then
    log "INFO" "cc-build: .next bundle is fresh vs source — skipping rebuild (idempotent)"
    # Item 02: this function no longer stamps commandCenterBuildFresh. An mtime
    # says nothing about whether build-inventory.json exists or matches the
    # source; every routing path stamps the key from `build-inventory.sh
    # --verify` (the content oracle) instead.
    return 0
  fi

  local build_start; build_start="$(date +%s)"
  log "INFO" "cc-build: running 'npm run build' (next build) in $dir"
  if ( cd "$dir" && cc_with_node npm run build >>"$LOG_FILE" 2>&1 ); then
    # Verify a FRESH BUILD_ID landed (mtime >= build start) — guards against a
    # build that exits 0 yet produced no new output.
    if [[ -f "$nextid" ]] && [[ "$(_cc_mtime "$nextid")" -ge "$build_start" ]]; then
      log "INFO" "cc-build: next build done — fresh .next/BUILD_ID landed (return-code signal only; commandCenterBuildFresh is stamped from content verification, never from this timestamp)"
      return 0
    fi
    log "WARN" "cc-build: npm run build exited 0 but .next/BUILD_ID is missing/stale"
  else
    log "WARN" "cc-build: npm run build FAILED (see $LOG_FILE)"
  fi
  if [[ -f "$nextid" ]]; then return 1; else return 2; fi
}

# cc_fresh_deploy_atomic — FRESH-INSTALL DEPLOY (hardening plan item 02).
#
# The old fresh path ran a bare `npm run build` and treated a fresh .next/BUILD_ID
# mtime as proof of success. cc-start.sh's content gate (PRES-046) demands
# .next/build-inventory.json, which a bare build never writes — so a fresh box
# could finish "built" and still exit 78 on first boot. A green build followed
# by a deterministic startup refusal.
#
# This routes the fresh deploy through CC's OWN atomic-deploy path instead:
# private candidate build, frozen-source proof, IMMUTABLE manifest written by
# scripts/lib/build-inventory.sh (never hand-written, never skipped), atomic
# promotion, pm2 switch with --update-env (this shell's already-provisioned
# env), health check, auto-rollback on failure. Same Node runtime (atomic
# resolves scripts/lib/node-runtime.sh itself) and same port (--port below).
#
# Reached ONLY after service env, migrations and canonical company binding —
# the exact point where the old bare build used to run. There is no legacy
# `npm run build` fallback here: an un-inventoriable checkout must fail loudly.
#
# Returns 0 only when atomic-deploy reports GREEN (its own exit contract:
# 0 green, 1 rolled back to the prior release, 2 pre-flight/build/manifest
# failure with nothing promoted, 3 new build live but health indeterminate).
# Any non-zero is a real failure for the caller to fail_install — never a
# timestamp-only success, never a blind restart loop.
cc_fresh_deploy_atomic() {
  local atomic="$DASHBOARD_DIR/scripts/atomic-deploy.sh" bash4 rc
  if [[ ! -f "$atomic" ]]; then
    log "ERROR" "phase=6 (fresh): $atomic missing — this checkout cannot be inventoried-atomically deployed, and item 02 forbids the bare 'npm run build' fallback (it produces no manifest, so cc-start would exit 78 on first boot)."
    return 1
  fi
  # ponytail: declare -F guard — several unit harnesses extract this function
  # WITHOUT _cc_ensure_bash4; fall back to the plain resolver there. In the
  # shipped script _cc_ensure_bash4 is always defined (same file, below).
  if declare -F _cc_ensure_bash4 >/dev/null 2>&1; then
    bash4="$(_cc_ensure_bash4)" || bash4=""
  else
    bash4="$(_cc_resolve_bash4)" || bash4=""
  fi
  if [[ -z "$bash4" ]]; then
    log "ERROR" "phase=6 (fresh): no bash 4+ available to run $atomic — refusing the un-inventoried legacy build path (item 02). Remedy: brew install bash (already attempted above when Homebrew is present and CC_BASH_SKIP_BREW is unset)."
    return 1
  fi
  cc_reconcile_pm2_names
  log "INFO" "phase=6 (fresh): inventoried atomic deployment — $bash4 $atomic --app-dir $DASHBOARD_DIR --pm2-app $CC_PM2_NAME --port $DASHBOARD_PORT"
  "$bash4" "$atomic" --app-dir "$DASHBOARD_DIR" --pm2-app "$CC_PM2_NAME" --port "$DASHBOARD_PORT" >>"$LOG_FILE" 2>&1
  rc=$?
  case "$rc" in
    0) log "INFO" "phase=6 (fresh): atomic-deploy GREEN — immutable manifest written, service health-verified, nothing half-deployed"; return 0 ;;
    1) log "ERROR" "phase=6 (fresh): atomic-deploy rolled back — the prior release was restored and verified green instead (a degraded old build, NOT a fresh deployment); see $LOG_FILE"; return 1 ;;
    2) log "ERROR" "phase=6 (fresh): atomic-deploy pre-flight/build/manifest failure — candidate discarded, live release untouched; see $LOG_FILE"; return 1 ;;
    3) log "ERROR" "phase=6 (fresh): atomic-deploy new build live but health INDETERMINATE — not a success; see $LOG_FILE"; return 1 ;;
    *) log "ERROR" "phase=6 (fresh): atomic-deploy unexpected exit $rc; see $LOG_FILE"; return 1 ;;
  esac
}

# cc_verify_db_parity — DATA-08 decoy-DB guard, wired into deploy.
#
# shared-utils/resolve_db.py's find_dashboard_db() candidate list is what EVERY
# Skill 32 Python script (seed-workspaces.py, guard-department-runtime-parity.py,
# move-task.py, sync-md-content-to-db.py, ...) uses to locate mission-control.db.
# The Command Center APP resolves the SAME file independently, in TypeScript,
# via src/lib/db/index.ts: DATABASE_PATH env override, else
# process.cwd()/mission-control.db (cwd = $DASHBOARD_DIR under pm2 — see
# cc_pm2_start_canonical). If those two resolutions ever diverge — a stray
# DATABASE_PATH left in the shell env, a decoy DB from an old install layout,
# a script invoked from the wrong cwd — every Skill 32 script silently
# reads/writes a DIFFERENT file than the one the app actually serves. That is
# the DATA-08 decoy-DB class of bug: workspace edits, dept seeding, and
# persona-selector writes all land somewhere the board never shows.
#
# Runs resolve_db.py --verify-parity FROM the app's OWN cwd ($DASHBOARD_DIR) so
# its cwd-based default resolution is mirrored exactly — the same DATABASE_PATH
# (or absence of it) that both the app process and this shell inherit. Returns
# 0 on parity, non-zero (2, per resolve_db.py's argparse contract) on a genuine
# mismatch or an unresolvable script-side DB. Fail-CLOSED by design: the caller
# is expected to fail_install() on a non-zero return, exactly like the
# department-runtime-parity guard (Phase 6e2) it is modeled on — this is a
# regression class in the same family (silent per-box DB divergence), not a
# best-effort warning.
cc_verify_db_parity() {
  local script="$SKILL_DIR/../shared-utils/resolve_db.py"
  if [[ ! -f "$script" ]]; then
    log "WARN" "phase=6 db-parity (DATA-08): $script not found -- skipping (onboarding not at the version that ships resolve_db.py --verify-parity)"
    return 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    log "WARN" "phase=6 db-parity (DATA-08): python3 not found -- skipping"
    return 0
  fi
  local out rc
  out="$(cd "$DASHBOARD_DIR" && python3 "$script" --verify-parity 2>&1)"; rc=$?
  printf '%s\n' "$out" >> "$LOG_FILE"
  if [[ "$rc" -eq 0 ]]; then
    log "INFO" "phase=6 db-parity (DATA-08): PASS -- $out"
    [[ -f "$STATE_FILE" ]] && state_set '.commandCenterDbPathParity = true' 2>/dev/null || true
    return 0
  fi
  log "ERROR" "phase=6 db-parity (DATA-08): FAIL (rc=$rc) -- $out"
  [[ -f "$STATE_FILE" ]] && state_set '.commandCenterDbPathParity = false' 2>/dev/null || true
  return "$rc"
}

# cc_hq_capability_check — Headquarters availability flag after capability checks.
#
# SPEC S10: "Feature availability flag proposed HEADQUARTERS_ENABLED=1 after
# capability checks; default enabled in tested updated cohort, disabled if
# schema unavailable with descriptive setup status. Flag is operational
# fallback, not customer activation approval." and "Startup schema failure
# returns failed health and blocks Headquarters writes, not a deceptive empty
# office."
#
# Two capabilities are proved, read-only, against the database this box's Command
# Center ACTUALLY serves ($DASHBOARD_DIR/mission-control.db — the path Phase 6
# just migrated, and the one cc_verify_db_parity proved the app resolves):
#   (1) SCHEMA — the additive HQ tables of SPEC S6 are present. Absent tables
#       mean Headquarters cannot write, so the flag is written 0 WITH the missing
#       names and a remedy, never silently 1.
#   (2) IDENTITY — MC_COMPANY_ID is present. Without it the producer envelope's
#       company binding cannot be proven, so capture would be unattributable.
#
# ADDITIVE: an existing HEADQUARTERS_ENABLED is preserved (cc_env_set_if_absent
# returns 2 and writes nothing), so an operator's deliberate 0 is never rotated
# back on by a routine update. Non-fatal by design: a missing python3 or an
# unreadable database logs a WARN and returns 0 — the install continues, and the
# flag stays UNSET rather than being written on a guess.
#
# Test seam: HQ_CAPABILITY_DB override, so
# tests/unit/hq/B32/headquarters-docker.test.sh drives the REAL function
# against a temp database.
cc_hq_capability_check() {
  local envf="$DASHBOARD_DIR/.env.local"
  local db="${HQ_CAPABILITY_DB:-$DASHBOARD_DIR/mission-control.db}"
  if [[ -f "$envf" ]] && cc_env_has_nonempty "$envf" HEADQUARTERS_ENABLED; then
    log "INFO" "phase=6k hq-capability: HEADQUARTERS_ENABLED preserved(existing) — operator value wins"
    return 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    log "WARN" "phase=6k hq-capability: python3 not found — flag left UNSET (unproven, never guessed)"
    return 0
  fi
  local out rc
  out="$(python3 - "$db" <<'PYHQ' 2>&1
import sqlite3, sys
REQUIRED = ("hq_activity", "hq_activity_state", "hq_activity_receipts",
            "hq_run_bindings", "hq_chat_sessions", "hq_chat_turns",
            "hq_owner_login_uses")
try:
    con = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True)
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
except sqlite3.Error as exc:
    print("UNREADABLE:%s" % exc)
    raise SystemExit(0)
missing = [t for t in REQUIRED if t not in have]
print("OK" if not missing else "MISSING:" + ",".join(missing))
PYHQ
)"; rc=$?
  if [[ "$rc" -ne 0 ]]; then
    log "WARN" "phase=6k hq-capability: schema probe could not run (rc=$rc) — flag left UNSET"
    return 0
  fi
  local company
  company="$(cc_env_get "$envf" MC_COMPANY_ID)"
  case "$out" in
    OK)
      if [[ -z "$company" ]]; then
        cc_env_set_if_absent "$envf" HEADQUARTERS_ENABLED "0" >/dev/null
        log "WARN" "phase=6k hq-capability: schema present but MC_COMPANY_ID is unset — HEADQUARTERS_ENABLED=0 (capture would be unattributable; complete tenant configuration, then re-run)"
        [[ -f "$STATE_FILE" ]] && state_set '.commandCenterHqEnabled = false | .commandCenterHqStatus = "company-unbound"' 2>/dev/null || true
      else
        cc_env_set_if_absent "$envf" HEADQUARTERS_ENABLED "1" >/dev/null
        log "INFO" "phase=6k hq-capability: schema present + company bound — HEADQUARTERS_ENABLED=1 (operational fallback, not customer activation approval)"
        [[ -f "$STATE_FILE" ]] && state_set '.commandCenterHqEnabled = true | .commandCenterHqStatus = "capable"' 2>/dev/null || true
      fi
      ;;
    MISSING:*)
      cc_env_set_if_absent "$envf" HEADQUARTERS_ENABLED "0" >/dev/null
      log "WARN" "phase=6k hq-capability: HQ schema unavailable (missing ${out#MISSING:}) — HEADQUARTERS_ENABLED=0. Run the Command Center migration (scripts/repair-command-center.sh) then re-run this installer."
      [[ -f "$STATE_FILE" ]] && state_set_arg '.commandCenterHqEnabled = false | .commandCenterHqStatus = ("schema-unavailable: " + $val)' "${out#MISSING:}" 2>/dev/null || true
      ;;
    *)
      log "WARN" "phase=6k hq-capability: $out — flag left UNSET (descriptive setup status; not a claim of capability)"
      ;;
  esac
  return 0
}

# ---- P1-07: single canonical CC update path ----
#
# Problem this closes (P1-07 / BUILD-05 tail): the old --update-only path built
# the CC bundle itself via a bare `cc_ensure_fresh_build` (plain `npm run
# build`) with NO health check and NO rollback wired to it — a build that
# compiled broken code shipped straight to `pm2 restart` with nobody checking.
# CC's OWN `update.sh` (which routes through `scripts/atomic-deploy.sh`)
# already owns the real contract: build into a temp dir, gate on a FRESH
# `.next/BUILD_ID` (mtime newer than build start), atomic swap, pm2 restart,
# health-check, and AUTO-ROLLBACK to the prior build on a failed health check.
# Route through it instead of re-implementing a weaker copy here — ONE
# canonical CC update path, owned by the CC repo, per P1-07 (c)2.
#
# _cc_resolve_bash4 — atomic-deploy.sh requires bash 4+ (macOS system bash is
# 3.2). Mirrors the exact resolution update.sh itself uses so this function
# behaves identically whether invoked via update.sh or (fallback) directly.
# Candidate list overridable via _CC_BASH4_CANDIDATES (space-separated) —
# tests pin it to a hermetic sandbox.
_cc_resolve_bash4() {
  local _cand
  for _cand in ${_CC_BASH4_CANDIDATES:-/opt/homebrew/bin/bash /usr/local/bin/bash bash}; do
    if command -v "$_cand" >/dev/null 2>&1 \
       && [[ "$("$_cand" -c 'echo "${BASH_VERSINFO[0]:-0}"' 2>/dev/null || echo 0)" -ge 4 ]]; then
      printf '%s' "$_cand"; return 0
    fi
  done
  return 1
}

# _cc_brew_install_bash — FRESH-MAC B11 (13 Dec 2026): install bash 4+ via
# Homebrew when none exists. Measured on a client's fresh Mac: only /bin/bash
# 3.2 was present, nothing in the install path ever installed a newer bash,
# and phase 6 died with "no bash 4+ available to run atomic-deploy.sh".
# Homebrew is already present by Step 15c (Step 6.5 used it). Honors
# CC_BASH_SKIP_BREW=1 (never auto-install). Brew binary overridable via
# _CC_BREW for tests. Returns 0 only when a bash 4+ resolves afterwards.
_cc_brew_install_bash() {
  local _brew="${_CC_BREW:-brew}"
  [[ "${CC_BASH_SKIP_BREW:-0}" != "1" ]] || return 1
  command -v "$_brew" >/dev/null 2>&1 || return 1
  # Real log() writes to stdout too — stdout here is captured as $bash4 by
  # callers, so this notice MUST go to stderr (+ log file), never stdout.
  log "WARN" "phase=6: no bash 4+ found — installing bash via Homebrew ('$_brew install bash'); atomic-deploy.sh requires bash 4+ (macOS ships only bash 3.2)" >&2
  "$_brew" install bash >>"$LOG_FILE" 2>&1 || return 1
  local _now=""; _now="$(_cc_resolve_bash4)" || return 1
  [[ -n "$_now" ]]
}

# _cc_ensure_bash4 — resolve bash 4+; if absent, install it via Homebrew and
# retry. Prints the resolved path on stdout; returns 1 when still unusable
# (caller logs its own loud, remedy-naming failure — never a silent fallback).
_cc_ensure_bash4() {
  local _got=""; _got="$(_cc_resolve_bash4)" || _got=""
  [[ -n "$_got" ]] && { printf '%s' "$_got"; return 0; }
  _cc_brew_install_bash || return 1
  _got="$(_cc_resolve_bash4)" || return 1
  [[ -n "$_got" ]] && { printf '%s' "$_got"; return 0; }
  return 1
}

# cc_git_sync_to_default_branch <repo_dir> — converge every checkout onto the
# origin default branch, including detached HEADs and boxes left on a feature
# branch. BOTH paths preserve the box's local commits and patches:
#   • .env.local / *.db are gitignored — no git op ever touches them.
#   • a feature branch remains as a reference, while its commits are merged into
#     local main before main is checked out.
#   • a divergent local main is merged too; any conflict refuses the update.
# Deliberately NEVER `git reset --hard` / `checkout -f` / `git clean`.
# cc_leave_non_default_branch <repo_dir> <default_branch> <current_branch> —
# a checkout sitting on a feature branch (e.g. an unmerged old pull request) is
# moved back to the default branch BEFORE any merge, so the update never merges
# origin/<default> into that branch and stalls on its conflicts.
#   • every commit on the branch already in origin/<default> (git cherry shows
#     no "+" line) -> switch to the default branch; the branch stays as a ref.
#   • the branch has unique commits -> they are NEVER discarded: the branch is
#     kept, tracked uncommitted edits are stashed under a tagged, recoverable
#     stash (unless CC_BRANCH_STASH=0), the default branch is checked out, and a
#     plain operator note naming the branch and its commits is written to
#     <git-dir>/onboarding-cc-branch-note.txt and exported as CC_BRANCH_NOTE.
# Never reset --hard / checkout -f / clean. Returns 1 (nothing moved) if the
# switch cannot be done safely.
cc_leave_non_default_branch() {
  local dir="$1" branch="$2" current="$3" tgt unique n gd note stashed=0 tag
  tgt="origin/$branch"
  git -C "$dir" rev-parse --verify --quiet "$tgt" >/dev/null 2>&1 || return 1
  unique="$(git -C "$dir" cherry "$tgt" HEAD 2>/dev/null | sed -n 's/^+ //p')"
  n=0
  [[ -z "$unique" ]] || n="$(printf '%s\n' "$unique" | wc -l | tr -d '[:space:]')"
  gd="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  note="$gd/onboarding-cc-branch-note.txt"
  tag="onboarding-updater: leaving $current for $branch $(date -u +%Y%m%dT%H%M%SZ)"

  if [[ "$n" -gt 0 ]] && [[ "${CC_BRANCH_STASH:-1}" != "0" ]] \
     && [[ -n "$(git -C "$dir" status --porcelain --untracked-files=no 2>/dev/null)" ]]; then
    git -C "$dir" -c user.name="Command Center Updater" -c user.email="updater@localhost" \
      stash push -m "$tag" >>"$LOG_FILE" 2>&1 || return 1
    stashed=1
  fi

  if git -C "$dir" show-ref --verify --quiet "refs/heads/$branch"; then
    git -C "$dir" checkout "$branch" >>"$LOG_FILE" 2>&1 || {
      [[ "$stashed" -eq 0 ]] || git -C "$dir" stash pop --quiet >>"$LOG_FILE" 2>&1 || true
      return 1
    }
  else
    git -C "$dir" checkout -b "$branch" --track "$tgt" >>"$LOG_FILE" 2>&1 || {
      [[ "$stashed" -eq 0 ]] || git -C "$dir" stash pop --quiet >>"$LOG_FILE" 2>&1 || true
      return 1
    }
  fi

  if [[ "$n" -eq 0 ]]; then
    CC_BRANCH_NOTE="Command Center checkout was on branch '$current' (not $branch); every commit on it is already in $tgt, so it was switched to $branch. The branch '$current' was kept."
  else
    CC_BRANCH_NOTE="Command Center checkout was on branch '$current' (not $branch) with $n commit(s) not in $tgt. Nothing was discarded: the branch '$current' was kept and the checkout was switched to $branch."
    [[ "$stashed" -eq 0 ]] || CC_BRANCH_NOTE="$CC_BRANCH_NOTE Uncommitted edits were saved in a git stash named '$tag' (git stash list; git stash pop)."
    CC_BRANCH_NOTE="$CC_BRANCH_NOTE Commits only on '$current':"
    while IFS= read -r _c; do
      CC_BRANCH_NOTE="$CC_BRANCH_NOTE
  $(git -C "$dir" log -1 --format='%h %s' "$_c" 2>/dev/null)"
    done <<<"$unique"
  fi
  printf '%s\n' "$CC_BRANCH_NOTE" >"$note" 2>/dev/null || true
  export CC_BRANCH_NOTE
  log "WARN" "phase=6: $CC_BRANCH_NOTE"
  return 0
}

# The operator note belongs to ONE run. Every update path (already-current,
# zero-downtime, sync) clears it first; only a switch made by THIS run writes it.
cc_clear_branch_note() {
  local _gd; _gd="$(git -C "$1" rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  rm -f "${_gd:?}/onboarding-cc-branch-note.txt" "${_gd:?}/onboarding-cc-leftover-note.txt" 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# ONB-CCLEFTOVERS — two leftovers a client Command Center checkout can carry.
#
#  1. An interrupted earlier update (a stash pop or merge that stopped on a
#     conflict) leaves an unmerged index, MERGE_HEAD, a rebase or a cherry-pick
#     in progress. cc_recover_interrupted_state copies every affected file into
#     <checkout>/.client-preserved/leftover-<UTC stamp>/, commits the client's
#     edits to a tagged rescue branch (cc-rescue/<UTC stamp>), and returns the
#     checkout to a clean tree at its previous HEAD so the normal update goes on.
#     Stashes are never dropped or popped.
#  2. A file the client edited that Command Center main deleted (modify/delete
#     conflict, e.g. cron-prompt.txt removed in v8.0.1). cc_merge_keep_client_edits
#     keeps the client's copy at <checkout>/.client-preserved/<file>.<UTC stamp>,
#     takes the upstream deletion and completes the merge.
# Both write one plain operator line to <git-dir>/onboarding-cc-leftover-note.txt
# (update-skills.sh prints it). Never reset --hard / checkout -f / clean / stash drop.
# ---------------------------------------------------------------------------
# ONB-CCLEFTOVERS: the leftover helpers (cc_leftover_note_add, cc_preserve_dir_ignore,
# cc_recover_interrupted_state, cc_merge_keep_client_edits) live in cc-leftover-lib.sh so that
# update-skills.sh can run the same recovery BEFORE its dirty-checkout gate.
source "$(dirname "${BASH_SOURCE[0]}")/cc-leftover-lib.sh" || exit 1

cc_git_sync_to_default_branch() {
  local dir="$1" branch current
  branch="$(git -C "$dir" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null | sed 's|^origin/||')"
  [[ -n "$branch" ]] || branch="main"
  # Explicit refspec: a tag-only clone's `fetch origin <branch>` never moves origin/<branch>.
  git -C "$dir" fetch --quiet origin "+refs/heads/$branch:refs/remotes/origin/$branch" >>"$LOG_FILE" 2>&1 || return 1

  current="$(git -C "$dir" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  # A note from an earlier run must not be re-reported as this run's result.
  rm -f "$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)/onboarding-cc-branch-note.txt" 2>/dev/null || true
  if [[ -n "$current" && "$current" != "$branch" ]]; then
    cc_leave_non_default_branch "$dir" "$branch" "$current" || return 1
    current="$branch"
  fi
  local tgt="${CC_UPDATE_TARGET:-origin/$branch}"
  cc_merge_keep_client_edits "$dir" "$tgt" 2 || return 1

  if [[ "$current" != "$branch" ]]; then
    # Preserve any commits reachable only from an existing local main before
    # repointing it at the fully-merged current tip.
    if git -C "$dir" show-ref --verify --quiet "refs/heads/$branch" \
       && ! git -C "$dir" merge-base --is-ancestor "refs/heads/$branch" HEAD; then
      cc_merge_keep_client_edits "$dir" "refs/heads/$branch" 3 || return 1
    fi
    git -C "$dir" branch -f "$branch" HEAD >>"$LOG_FILE" 2>&1 || return 1
    git -C "$dir" checkout "$branch" >>"$LOG_FILE" 2>&1 || return 1
  fi

  [[ "$(git -C "$dir" symbolic-ref --quiet --short HEAD 2>/dev/null || true)" == "$branch" ]] \
    && git -C "$dir" merge-base --is-ancestor "$tgt" HEAD
}

# cc_zero_downtime_ready <repo_dir> — 0 when this update can leave the LIVE
# checkout, its node_modules and its build untouched until CC's own update.sh
# promotes the new release: the fetched origin/main is a fast-forward of a
# clean tracked tree (no local main of its own), and origin/main's update.sh
# carries the zero-downtime path. Merging into the live tree and running npm ci
# there before the build made every restart during the build refuse to start
# (content guard, exit 78): a client's Command Center was dark for ~35 minutes
# on 2026-09-28. Anything else takes the merge path (cc_git_sync_to_default_branch).
cc_zero_downtime_ready() {
  local dir="$1" tgt="${CC_UPDATE_TARGET:-origin/main}"
  git -C "$dir" fetch --quiet origin +refs/heads/main:refs/remotes/origin/main >>"$LOG_FILE" 2>&1 || return 1
  local _zd_cur; _zd_cur="$(git -C "$dir" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  [[ -z "$_zd_cur" || "$_zd_cur" == "main" ]] || return 1
  git -C "$dir" merge-base --is-ancestor HEAD "$tgt" 2>/dev/null || return 1
  [[ -z "$(git -C "$dir" status --porcelain --untracked-files=no 2>/dev/null)" ]] || return 1
  if git -C "$dir" show-ref --verify --quiet refs/heads/main; then
    git -C "$dir" merge-base --is-ancestor refs/heads/main "$tgt" 2>/dev/null || return 1
  fi
  git -C "$dir" show "$tgt:update.sh" 2>/dev/null | grep -q 'Zero-downtime path'
}

# The Command Center release this onboarding pins: cc-compat.json pinnedTag,
# resolved to its commit and exported as CC_UPDATE_TARGET, the variable the
# Command Center's own update.sh deploys. A fleet roll resolves it before this
# runs (and exports it); a standalone update resolves it here. Unresolvable =
# nothing is deployed: an update never falls back to origin/main.
cc_resolve_pinned_target() {
  [[ -n "${CC_UPDATE_TARGET:-}" ]] && return 0
  local compat tag sha
  compat="$(cd "$SKILL_DIR/.." 2>/dev/null && pwd)/cc-compat.json"
  tag="$(python3 -c 'import json,sys; print((json.load(open(sys.argv[1])).get("commandCenter") or {}).get("pinnedTag") or "")' "$compat" 2>/dev/null)"
  [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
  git -C "$DASHBOARD_DIR" fetch --quiet origin "+refs/tags/$tag:refs/tags/$tag" >>"$LOG_FILE" 2>&1 || return 1
  sha="$(git -C "$DASHBOARD_DIR" rev-parse "$tag^{commit}" 2>/dev/null)" || return 1
  export CC_UPDATE_TARGET="$sha"
  log "INFO" "phase=6: Command Center target is the pinned release $tag (${sha:0:12})"
}

# cc_route_update_through_canonical_path — the D5 update-only build+restart step.
# Three tiers, each strictly safer than a bare `npm run build` + `pm2 restart`:
#   1. $DASHBOARD_DIR/update.sh (freshly pulled — the canonical, fully-owned
#      CC update path: backup + pull + deps + atomic-deploy + AGENTS.md flag).
#   2. $DASHBOARD_DIR/scripts/atomic-deploy.sh directly (same atomic
#      build/swap/health/rollback contract, for a box whose checkout has
#      atomic-deploy.sh but is missing/predates update.sh).
#   3. Legacy fallback (oldest boxes with neither file): the original bare
#      build, but now with this function's OWN BUILD_ID + health assertion
#      and an OWN manual revert (snapshot .next before building, restore it
#      on a failed post-check) — so even the last-resort tier never leaves a
#      half-updated CC standing.
# Sets state keys .commandCenterLastUpdateVerified AND .commandCenterBuildFresh
# (true/false) either way -- tiers 1/2 never run cc_ensure_fresh_build (they stamp
# commandCenterBuildFresh from build-inventory --verify), and the
# FINAL degraded check requires commandCenterBuildFresh.
# Returns 0 if the RUNNING CC ends the call healthy (/api/health 200, status ok,
# migrations current) — a failed rebuild in this call is then a WARNING, not a
# failure; commandCenterBuildFresh records whether the served build is current.
# Returns 1 only when the running CC is unhealthy.
cc_route_update_through_canonical_path() {
  local pull_ts build_id_file build_id_mtime health_code tier
  local update_sh="$DASHBOARD_DIR/update.sh"
  local atomic_deploy="$DASHBOARD_DIR/scripts/atomic-deploy.sh"
  if [[ "${CC_AT_PIN:-0}" == "1" ]]; then
    # The checkout HEAD being current is NOT proof the served build is. The code
    # may have been pulled earlier (a prior step or run) without a rebuild, so
    # the running .next / pm2 process stays on the OLD build. Skip the deploy
    # only when the served .next verifies against this checkout (the same live
    # content oracle every other path uses: build-inventory.sh --verify);
    # otherwise fall through and rebuild through the canonical path below.
    if cc_served_build_current; then
      # ponytail: at-pin skip must still reconcile the live token — .env.local
      # can rotate without a code change, and skipping the deploy restart kept
      # the stale pm2 token forever (final2: tenantReadiness every pass).
      if cc_reload_live_token_from_env_local; then
        log "INFO" "phase=6 (update-only): no Command Center deploy (build VERIFIED); live MC_API_TOKEN verified/reloaded from .env.local"
      else
        log "WARN" "phase=6 (update-only): no Command Center deploy (build VERIFIED) but the live MC_API_TOKEN does not match .env.local and reload did not verify — tenantReadiness will stamp degraded honestly"
      fi
      [[ -f "$STATE_FILE" ]] && state_set '.commandCenterBuildFresh = true' 2>/dev/null || true
      return 0
    fi
    log "WARN" "phase=6 (update-only): the checkout is current but the served .next does NOT verify against $DASHBOARD_DIR (missing/mismatched/obsolete build) - the code changed without a rebuild, so rebuilding through the canonical path now"
    [[ -f "$STATE_FILE" ]] && state_set '.commandCenterBuildFresh = false' 2>/dev/null || true
  fi
  if [[ "${CC_ZERO_DOWNTIME:-0}" == "1" ]]; then
    # The live tree is still the running release: run the TARGET's updater,
    # which fetches, builds beside the live release and promotes it.
    update_sh="$(mktemp "${TMPDIR:-/tmp}/cc-update-target.XXXXXX")"
    git -C "$DASHBOARD_DIR" show "${CC_UPDATE_TARGET:-origin/main}:update.sh" > "$update_sh" 2>>"$LOG_FILE" \
      || update_sh="$DASHBOARD_DIR/update.sh"
  fi
  build_id_file="$DASHBOARD_DIR/.next/BUILD_ID"
  pull_ts="$(date +%s)"

  if [[ -f "$update_sh" ]]; then
    tier=1
    log "INFO" "phase=6 (update-only): tier 1 — routing through CC's own update.sh (freshly pulled, owns atomic-deploy.sh)"
    # APPDIR-01: these two exports no longer CLOBBER an operator-provided value.
    # DASHBOARD_DIR/DASHBOARD_PORT are now DERIVED from --app-dir / $CC_APP_DIR /
    # $CC_PORT at the top of this script, so an explicit pin propagates into
    # update.sh unchanged instead of being overwritten with the hardcoded
    # default. Passing them explicitly is still required: update.sh would
    # otherwise autodetect, and this run has already validated the exact path.
    if CC_APP_DIR="$DASHBOARD_DIR" CC_PORT="$DASHBOARD_PORT" bash "$update_sh" >>"$LOG_FILE" 2>&1; then
      log "INFO" "phase=6 (update-only): update.sh reported success"
    else
      log "WARN" "phase=6 (update-only): update.sh exited non-zero — atomic-deploy.sh already rolled back internally on failure (never a half-updated CC from this tier); see $LOG_FILE"
    fi
  elif [[ -f "$atomic_deploy" ]]; then
    tier=2
    log "WARN" "phase=6 (update-only): update.sh not found in the freshly-pulled checkout — tier 2: invoking scripts/atomic-deploy.sh directly (still atomic build/swap/health/rollback)"
    local bash4
    if declare -F _cc_ensure_bash4 >/dev/null 2>&1; then
      bash4="$(_cc_ensure_bash4)" || bash4=""
    else
      bash4="$(_cc_resolve_bash4)" || bash4=""
    fi
    if [[ -n "$bash4" ]]; then
      "$bash4" "$atomic_deploy" --app-dir "$DASHBOARD_DIR" --pm2-app "$CC_PM2_NAME" --port "$DASHBOARD_PORT" >>"$LOG_FILE" 2>&1
      local _adrc=$?
      case "$_adrc" in
        0) log "INFO" "phase=6 (update-only): atomic-deploy.sh GREEN (tier 2)" ;;
        1) log "WARN" "phase=6 (update-only): atomic-deploy.sh rolled back to the prior build (tier 2) — server verified green on the OLD build" ;;
        2) log "WARN" "phase=6 (update-only): atomic-deploy.sh pre-flight failure (tier 2) — old build untouched" ;;
        3) log "WARN" "phase=6 (update-only): atomic-deploy.sh UNKNOWN health (tier 2) — new build live, health indeterminate" ;;
        *) log "WARN" "phase=6 (update-only): atomic-deploy.sh unexpected exit $_adrc (tier 2)" ;;
      esac
    else
      log "WARN" "phase=6 (update-only): no bash 4+ available for atomic-deploy.sh (brew install bash attempted above when Homebrew present; CC_BASH_SKIP_BREW=1 disables it) — falling through to tier 3"
      tier=3
    fi
  else
    tier=3
  fi

  if [[ "$tier" -eq 3 ]]; then
    log "WARN" "phase=6 (update-only): tier 3 — neither update.sh nor scripts/atomic-deploy.sh present; legacy build path with a manual snapshot/revert (this box predates P1-07; it will self-heal to tier 1 once this very update lands update.sh)"
    local snapshot_dir="" snapshotted=0
    if [[ -d "$DASHBOARD_DIR/.next" ]]; then
      snapshot_dir="$DASHBOARD_DIR/.next.p107-snapshot.$$"
      cp -r "$DASHBOARD_DIR/.next" "$snapshot_dir" 2>/dev/null && snapshotted=1
    fi
    cc_ensure_fresh_build; local _bfrc=$?
    if [[ "$_bfrc" -eq 0 ]]; then
      if pm2 restart "$CC_PM2_NAME" >>"$LOG_FILE" 2>&1; then
        log "INFO" "phase=6 (update-only): pm2 restart $CC_PM2_NAME done (tier 3)"
      else
        pm2 delete "$CC_PM2_NAME" >/dev/null 2>&1 || true
        cc_pm2_start_canonical || log "WARN" "phase=6 (update-only): pm2 start $CC_PM2_NAME failed (tier 3) — check: pm2 logs $CC_PM2_NAME"
      fi
      pm2 save >>"$LOG_FILE" 2>&1 || true
    else
      log "WARN" "phase=6 (update-only): tier-3 build not fresh (rc=$_bfrc) — leaving the currently-running build in place, no restart"
    fi
    # Post-check + manual revert (tier 3 only — tiers 1/2 already health-check +
    # auto-rollback internally via atomic-deploy.sh).
    build_id_mtime=0; [[ -f "$build_id_file" ]] && build_id_mtime="$(_cc_mtime "$build_id_file")"
    health_code="$(curl -fsS -o /dev/null -w '%{http_code}' "$(cc_health_url)" 2>/dev/null || echo "000")"
    log "INFO" "phase=6 (update-only): health read $(cc_health_url) -> $health_code"
    # Item 02: a fresh BUILD_ID timestamp is NOT deploy proof. Require the served
    # content to verify against this tree (the oracle cc-start.sh enforces).
    if cc_served_build_current && [[ "$build_id_mtime" -gt "$pull_ts" && "$health_code" == "200" ]]; then
      [[ -f "$STATE_FILE" ]] && state_set '.commandCenterBuildFresh = true' 2>/dev/null || true
      [[ "$snapshotted" -eq 1 ]] && rm -rf "$snapshot_dir" 2>/dev/null || true
    else
      log "ERROR" "phase=6 (update-only): tier-3 post-update assertion FAILED (content-verify + BUILD_ID mtime=$build_id_mtime pull_ts=$pull_ts health=$health_code) — reverting via manual snapshot restore (no atomic-deploy.sh available on this box)"
      [[ -f "$STATE_FILE" ]] && state_set '.commandCenterBuildFresh = false' 2>/dev/null || true
      if [[ "$snapshotted" -eq 1 ]]; then
        rm -rf "$DASHBOARD_DIR/.next" 2>/dev/null || true
        mv "$snapshot_dir" "$DASHBOARD_DIR/.next" 2>/dev/null \
          && log "INFO" "phase=6 (update-only): reverted .next to the pre-update snapshot" \
          || log "ERROR" "phase=6 (update-only): CRITICAL — revert copy failed; $DASHBOARD_DIR/.next may be missing. Manual intervention required."
        pm2 restart "$CC_PM2_NAME" >>"$LOG_FILE" 2>&1 || true
      else
        log "ERROR" "phase=6 (update-only): CRITICAL — no pre-update snapshot existed (first deploy on this box); cannot revert. Manual intervention required."
      fi
    fi
  fi

  # ---- Item 02: content, not timestamp. The served bundle must verify against
  # this tree (build-inventory.sh --verify — the same oracle cc-start.sh's
  # PRES-046 gate runs). This is what stamps commandCenterBuildFresh now that
  # cc_ensure_fresh_build no longer stamps it. The early CC_AT_PIN pass returns
  # before this line and stamps the same key itself from the same oracle.
  if cc_served_build_current; then
    log "INFO" "phase=6 (update-only): content verification PASSED — served .next verifies against $DASHBOARD_DIR (build-inventory VERIFIED)"
    [[ -f "$STATE_FILE" ]] && state_set '.commandCenterBuildFresh = true' 2>/dev/null || true
  else
    log "WARN" "phase=6 (update-only): content verification FAILED — served .next does not verify against $DASHBOARD_DIR (missing/mismatched/obsolete manifest) — commandCenterBuildFresh=false"
    [[ -f "$STATE_FILE" ]] && state_set '.commandCenterBuildFresh = false' 2>/dev/null || true
  fi

  # ---- Final assertion (belt-and-suspenders for ALL tiers): BUILD_ID must be
  # fresher than the pull timestamp AND the app must answer healthy on
  # DASHBOARD_PORT. Tiers 1/2 already enforced + rolled back this internally;
  # this is D5's OWN independent check so the invariant never depends solely
  # on trusting a sub-agent's exit code (session-survival doctrine 2.8.6).
  #
  # BOTH conditions are REQUIRED for commandCenterLastUpdateVerified=true —
  # this stamp is documented (UPDATE-PLAYBOOK.md / DEPLOYMENT.md) as "the
  # single source of truth for whether Sunday's CC update actually took
  # effect". Health alone is NOT that proof: a box that rolled back to the
  # prior build (tiers 1/2 auto-rollback, or a tier-3 revert that itself
  # leaves BUILD_ID older than the pull) is legitimately healthy but did
  # NOT take the update — it must stamp false, not true, or the stamp lies
  # about the one thing it exists to answer.
  build_id_mtime=0; [[ -f "$build_id_file" ]] && build_id_mtime="$(_cc_mtime "$build_id_file")"
  health_code="$(curl -fsS -o /dev/null -w '%{http_code}' "$(cc_health_url)" 2>/dev/null || echo "000")"
  log "INFO" "phase=6 (update-only): health read $(cc_health_url) -> $health_code"
  # Item 02: the timestamp+HTTP verdict alone can no longer declare a fresh build
  # — the content must verify too (a fresh BUILD_ID beside a mismatched or
  # hand-written manifest is exactly the item-02 failure).
  if cc_served_build_current && [[ "$build_id_mtime" -gt "$pull_ts" && "$health_code" == "200" ]]; then
    log "INFO" "phase=6 (update-only): post-update assertion — tier=$tier content VERIFIED + BUILD_ID_mtime=$build_id_mtime pull_ts=$pull_ts health=200 (FRESH build, verified GREEN — the update took effect)"
    [[ -f "$STATE_FILE" ]] && state_set '.commandCenterLastUpdateVerified = true | .commandCenterBuildFresh = true' 2>/dev/null || true
    return 0
  fi
  # No fresh BUILD_ID from THIS call's rebuild. That rebuild is not the verdict:
  # when the CC was already deployed at this revision, it is a spare rebuild,
  # and it can fail for reasons unrelated to the running app (e.g. a build-time
  # font fetch) and roll back safely. commandCenterStatus comes from the CC that
  # is ACTUALLY RUNNING: /api/health 200 with status=ok and no pending
  # migrations. Only an unhealthy running CC returns 1 (-> fail_install).
  if cc_live_health_ok; then
    if cc_served_build_current; then
      log "WARN" "phase=6 (update-only): this run's rebuild produced no fresh BUILD_ID (tier=$tier; see $LOG_FILE) - WARNING only: the RUNNING Command Center is healthy, migrations current, and its served build verifies against the current checkout (build-inventory VERIFIED). The update is in effect."
      [[ -f "$STATE_FILE" ]] && state_set '.commandCenterLastUpdateVerified = true | .commandCenterBuildFresh = true' 2>/dev/null || true
      return 0
    fi
    # Healthy but still on a build that does not match the checkout: the rebuild
    # failed (or never ran). That is a FAILED update, never a quiet done-degraded.
    log "ERROR" "phase=6 (update-only): the Command Center rebuild FAILED - the running CC is healthy but its served build does NOT verify against the current checkout $DASHBOARD_DIR (tier=$tier; see $LOG_FILE). The update did not take effect; failing the run."
    [[ -f "$STATE_FILE" ]] && state_set '.commandCenterLastUpdateVerified = false | .commandCenterBuildFresh = false' 2>/dev/null || true
    return 1
  fi
  log "ERROR" "phase=6 (update-only): POST-UPDATE ASSERTION FAILED — tier=$tier BUILD_ID_mtime=$build_id_mtime pull_ts=$pull_ts health=$health_code; the RUNNING Command Center is not healthy (needs /api/health 200, status=ok, no pending migrations). This box needs operator attention (see $LOG_FILE)."
  [[ -f "$STATE_FILE" ]] && state_set '.commandCenterLastUpdateVerified = false | .commandCenterBuildFresh = false' 2>/dev/null || true
  return 1
}

# cc_health_url — the ONE local health address every installer health read uses.
# Always the numeric loopback on the Command Center port (4000 on Docker, where
# the container port is 4000): `localhost` can resolve to ::1 first on some
# boxes, and the public name/hostname reaches the same app through the
# Cloudflare Access / tenant gate, which answers 403 to a box-local probe while
# loopback answers 200 — a bare status code with no address named made that
# failure undiagnosable (canary 2026-12-10: roll recorded cc_health=403 while
# an independent loopback read returned 200). Every caller logs the exact
# address it read and the status it got.
cc_health_url() {
  printf 'http://127.0.0.1:%s/api/health' "${DASHBOARD_PORT:-4000}"
}

# cc_live_health_ok — the RUNNING CC answers the repo's existing /api/health
# with HTTP 200 (curl -f), status "ok", and zero pending migrations (the route
# reports status=ok only when migrations.pending is empty; 503 on a failed one).
cc_live_health_ok() {
  curl -fsS --max-time 10 "$(cc_health_url)" 2>/dev/null \
    | python3 -c 'import json,sys
d=json.load(sys.stdin); m=d.get("migrations") or {}
sys.exit(0 if d.get("status")=="ok" and m.get("gap")==0 and not m.get("pending") else 1)' 2>/dev/null
}

# cc_served_build_current — the CC's own content oracle (scripts/lib/
# build-inventory.sh --verify, shared with atomic-deploy/cc-start/health) says
# the served .next was built from the current checkout. Absent script = unproven.
cc_served_build_current() {
  local inv="$DASHBOARD_DIR/scripts/lib/build-inventory.sh" bash4
  [[ -f "$inv" ]] || return 1
  bash4="$(_cc_resolve_bash4)" || bash4=bash
  "$bash4" "$inv" --verify "$DASHBOARD_DIR" >>"$LOG_FILE" 2>&1
}

# Shared fail-closed runtime gate: both fresh and update-only installs stop
# before package installs, checkout convergence, migrations or process changes.
cc_security_preflight() {
  local helper="$SKILL_DIR/../shared-utils/cc_runtime_preflight.py"
  [[ -f "$helper" ]] || fail_install "CC compatibility preflight helper missing: $helper"
  python3 "$helper" "$@" >>"$LOG_FILE" 2>&1 || \
    fail_install "CC compatibility preflight failed; requires Node ^20.19.0 || ^22.13.0 || >=24 and checkout >=v7.1.0. See $LOG_FILE."
}

# D18/D24: run a Command Center npm/node step with the node the Command Center
# RUNS on (its own scripts/lib/node-runtime.sh), not whatever node is first on this
# shell's PATH. better-sqlite3 is a native addon: npm ci builds it for one node ABI
# and db:push/db:seed/build load it, so EVERY such step must use the same node (a
# Hostinger box's /data/.npm-global node 26 vs the server's node 24 gave
# ERR_DLOPEN_FAILED NODE_MODULE_VERSION 137 vs 147 and "db:push failed").
# Only `node` is overridden: a one-entry temp dir holding a symlink to the resolved
# node leads PATH. The node's own directory is NEVER put on PATH, because
# /usr/local/bin also holds the image's old `openclaw`, which must not shadow the
# box's openclaw. No resolver (older checkout) or a resolver failure keeps the
# ambient node, with a WARN. Usage: ( cd "$DASHBOARD_DIR" && cc_with_node npm run db:push )
cc_with_node() {
  local bin="" shim="" rc
  if [[ -f "$DASHBOARD_DIR/scripts/lib/node-runtime.sh" ]]; then
    bin="$(bash "$DASHBOARD_DIR/scripts/lib/node-runtime.sh" 2>>"$LOG_FILE")" || bin=""
  fi
  if [[ -n "$bin" && -x "$bin" ]] && shim="$(mktemp -d "${TMPDIR:-/tmp}/cc-node.XXXXXX" 2>/dev/null)" \
     && ln -s "$bin" "$shim/node"; then
    log "INFO" "cc-node: '$*' uses the Command Center node $bin"
    PATH="$shim:$PATH" "$@"; rc=$?
    rm -rf "$shim"
    return "$rc"
  fi
  [[ -n "$shim" ]] && rm -rf "$shim"
  log "WARN" "cc-node: Command Center node-runtime.sh unavailable; '$*' uses the node on PATH"
  "$@"
}

# A user npm config with ignore-scripts=true makes `npm ci` skip better-sqlite3's
# install script, so its native binding is never built and every later db:push /
# db:seed / build dies with "migration incomplete". After the install, load the
# binding with the exact node the Command Center runs on (cc_with_node). If it
# does not load, rebuild ONLY that package for this one command with
# --ignore-scripts=false (a per-command flag: the user's npm config, global or
# project, is never changed) and load it again. A checkout without better-sqlite3
# in node_modules has nothing to repair. Still broken after the rebuild is fatal:
# db:push would fail on it anyway, so stop here with the real reason.
cc_ensure_sqlite_binding() {
  local probe='new (require("better-sqlite3"))(":memory:").close()'
  [[ -d "$DASHBOARD_DIR/node_modules/better-sqlite3" ]] || return 0
  ( cd "$DASHBOARD_DIR" && cc_with_node node -e "$probe" >>"$LOG_FILE" 2>&1 ) && return 0
  log "WARN" "phase=6: better-sqlite3 native binding does not load with the Command Center node (npm ignore-scripts=true skips its build) - rebuilding that one package with --ignore-scripts=false"
  ( cd "$DASHBOARD_DIR" && cc_with_node npm rebuild better-sqlite3 --ignore-scripts=false >>"$LOG_FILE" 2>&1 ) \
    || log "WARN" "phase=6: npm rebuild better-sqlite3 exited non-zero; testing the binding anyway"
  ( cd "$DASHBOARD_DIR" && cc_with_node node -e "$probe" >>"$LOG_FILE" 2>&1 ) \
    || fail_install "phase=6: better-sqlite3 native binding still does not load with the Command Center node after npm rebuild; refusing migrations/deployment. See $LOG_FILE."
  log "INFO" "phase=6: better-sqlite3 native binding rebuilt and loads with the Command Center node"
}

# CC >=7.1.0 ships an audited lockfile. Never resolve a replacement graph,
# including after a failed clean install; failure must stop before migrations.
cc_install_locked_dependencies() {
  [[ -f "$DASHBOARD_DIR/package-lock.json" ]] || \
    fail_install "phase=6: package-lock.json missing; CC >=v7.1.0 requires its reviewed dependency lock"
  log "INFO" "phase=6: npm ci from reviewed package-lock.json in $DASHBOARD_DIR"
  if ! ( cd "$DASHBOARD_DIR" && cc_with_node npm ci --engine-strict --no-audit --no-fund >>"$LOG_FILE" 2>&1 ); then
    fail_install "phase=6: npm ci failed; dependencies were not installed successfully; refusing migrations/deployment"
  fi
  cc_ensure_sqlite_binding
}

cc_load_launch_environment() {
  # Carry the SAME client-owned paths/IDs into the existing seed and sync tools.
  # Values are parsed as data; never source/eval a service environment file.
  local key value
  for key in MC_COMPANY_ID MC_TENANT_ID MC_INSTALLATION_ID ZERO_HUMAN_COMPANY_DIR DATABASE_PATH OPENCLAW_WORKSPACE_ROOT OPENCLAW_WORKSPACE_PATH MC_TENANT_PUBLIC_URL MC_API_TOKEN MC_TENANT_REGISTRY_JSON MC_PERSONA_COMPANY_CONTEXTS_JSON MC_TENANT_SESSION_SECRET; do
    value="$(cc_env_get "$DASHBOARD_DIR/.env.local" "$key")" || fail_install "Invalid client service environment; startup stopped"
    [[ -n "$value" ]] && export "$key=$value"
  done
  cc_check_company_id_against_board
}

# ── Does the mirrored company id match the company that owns the board? ──────
# Measured on a client box: this mirror wrote MC_COMPANY_ID=default while the
# CC DB's live workspaces sat 31 under one real company id and 9 under
# 'default'. The Command Center's ingest is company-scoped, so the catch-all
# `general-task` became unresolvable and every routed task landed unrouted. The
# catch-all's owner is the authority; absent a catch-all, the company owning the
# most live workspaces is.
#
# TWO CORRECTIONS, BOTH MEASURED ON A LATER BOX, BOTH IN cc_repair_company_id:
#
#   1. THE REPAIRED COPY WAS NOT THE COPY THAT GETS READ. This function rewrote
#      MC_COMPANY_ID and nothing else. But the Command Center resolves a
#      request's tenant through tenantRegistration(), which reads the per-host
#      `companyId` inside MC_TENANT_REGISTRY_JSON — NOT the env scalar. Six
#      hosts on that box all still carried `companyId: default` after an install
#      that reported success, because interview-launch.py stamps the registry
#      once from the launch state and then refuses to rebind a registered host.
#      So the value that was repaired was not the value in use, and the board
#      stayed blank. Both copies are now repaired together, in one atomic write.
#
#   2. --update-only USED TO WARN AND CHANGE NOTHING. The reasoning was sound —
#      rewriting a client's tenant id during a routine code roll is a surprise.
#      It was outweighed: the state it declined to repair is a client sitting
#      logged in at a board showing zero of their 40 departments, and a code roll
#      is frequently the only thing that ever runs on that box again. A surprise
#      that restores a client's own data beats a silence that leaves it hidden.
#      The repair now runs on EVERY install path. It only ever moves the id to
#      the company that demonstrably owns the rows in that box's own database,
#      it is a no-op when they already agree, and it is logged and stamped on
#      the state file either way.
cc_check_company_id_against_board() {
  local db="${DATABASE_PATH:-$DASHBOARD_DIR/mission-control.db}" owner split env_id
  [[ -f "$db" ]] || return 0
  env_id="${MC_COMPANY_ID:-}"
  [[ -n "$env_id" ]] || return 0
  local out
  out="$(python3 - "$db" <<'PYCID'
import sqlite3, sys
try:
    con = sqlite3.connect(sys.argv[1])
    cols = [r[1] for r in con.execute("PRAGMA table_info(workspaces)")]
    if "company_id" not in cols:
        raise SystemExit(0)
    where = " WHERE archived_at IS NULL" if "archived_at" in cols else ""
    rows = con.execute(
        "SELECT company_id, COUNT(*) FROM workspaces" + where + " GROUP BY 1 ORDER BY 2 DESC"
    ).fetchall()
    if not rows:
        raise SystemExit(0)
    owner = None
    hit = con.execute(
        "SELECT company_id FROM workspaces WHERE slug IN ('general-task','dept-general-task','general') "
        "OR id IN ('general-task','dept-general-task','general') LIMIT 1"
    ).fetchone()
    if hit:
        owner = hit[0]
    if owner is None:
        owner = rows[0][0]
    print(owner or "")
    print(", ".join(f"{c or 'NULL'}={n}" for c, n in rows))
except sqlite3.Error:
    raise SystemExit(0)
PYCID
)" || return 0
  owner="$(printf '%s\n' "$out" | sed -n '1p')"
  split="$(printf '%s\n' "$out" | sed -n '2p')"
  [[ -n "$owner" ]] || return 0
  # Item 59: a board owned by a template placeholder (default/my-company/your-company) is an identity
  # decision; never copy the placeholder into .env.local and never treat it as a match. Report only.
  if python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from company_identity_guard import is_placeholder_company_id as p; sys.exit(0 if p(sys.argv[2]) else 1)' "$SKILL_DIR/../shared-utils" "$owner"; then
    echo "[company-identity] REFUSED: board owner '$owner' is a template placeholder (env MC_COMPANY_ID=$env_id, split: $split); nothing rewritten, an operator must pick the real company" >&2
    log "ERROR" "[company-identity] REFUSED: board owner '$owner' is a template placeholder (env MC_COMPANY_ID=$env_id, split: $split); nothing rewritten"
    [[ -f "$STATE_FILE" ]] && state_set ".commandCenterCompanyIdMismatch = \"placeholder owner=$owner env=$env_id\""
    return 0
  fi
  if [[ "$owner" == "$env_id" ]]; then
    log "INFO" "[cc-env] MC_COMPANY_ID=$env_id matches the company owning the board (split: $split)"
    return 0
  fi
  echo "[cc-env] MC_COMPANY_ID MISMATCH: env=$env_id but workspaces/catch-all belong to $owner (split: $split)" >&2
  log "WARN" "[cc-env] MC_COMPANY_ID MISMATCH: env=$env_id but workspaces/catch-all belong to $owner (split: $split)"
  [[ -f "$STATE_FILE" ]] && state_set ".commandCenterCompanyIdMismatch = \"env=$env_id owner=$owner\""
  cc_repair_company_id "$DASHBOARD_DIR/.env.local" "$owner" "$env_id"
}

# cc_repair_company_id — point BOTH copies of the company id at the company that
# owns the board, in ONE atomic write of .env.local.
#
#   • MC_COMPANY_ID                — the env scalar (what this function used to
#                                    repair, alone).
#   • MC_TENANT_REGISTRY_JSON      — the per-host `companyId` on EVERY
#                                    registration. This is the copy
#                                    tenantRegistration() actually reads, and
#                                    repairing the scalar without it is what made
#                                    a "successful" install leave a blank board.
#
# Values are re-encoded through the shared service_env writer (the same encoder
# interview-launch.py and cc_env_set_if_absent use), so a value carrying a
# newline, a `$` or a `#` survives losslessly. Every other assignment in the file
# is carried through untouched and NOTHING is echoed — the file holds the client's
# API token and session secret.
#
# Idempotent: already-correct copies produce no write at all. Prints one status
# line naming only the key(s) changed and the host COUNT, never a host, never a
# value other than the company ids already being logged by the caller.
cc_repair_company_id() {
  local envf="$1" owner="$2" env_id="$3" result
  if [[ ! -f "$envf" ]]; then
    log "WARN" "[cc-env] company-id repair skipped: $envf is absent; env still says $env_id"
    return 0
  fi
  result="$(python3 - "$SKILL_DIR/../shared-utils" "$envf" "$owner" <<'PYCOMPANYID'
import json, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
from service_env import read_env, encode_assignment

path, owner = sys.argv[2], sys.argv[3]
values = read_env(path)
updates = {}

if values.get('MC_COMPANY_ID', '') != owner:
    updates['MC_COMPANY_ID'] = owner

# The registry is the copy tenantRegistration() reads. Repair every registration
# that names a different company: this box serves ONE tenant, so a host on it
# registered to another company is the defect, not a second customer.
try:
    registry = json.loads(values.get('MC_TENANT_REGISTRY_JSON') or '{}')
except ValueError:
    registry = None
hosts = 0
if isinstance(registry, dict):
    for host, registration in registry.items():
        if isinstance(registration, dict) and registration.get('companyId') != owner:
            registration['companyId'] = owner
            hosts += 1
    if hosts:
        updates['MC_TENANT_REGISTRY_JSON'] = json.dumps(registry, separators=(',', ':'))
elif registry is None:
    print('registry-unparseable 0')
    raise SystemExit(0)

if not updates:
    print('already-correct 0')
    raise SystemExit(0)

text = open(path, encoding='utf-8').read()
lines = [line for line in text.splitlines() if line.split('=', 1)[0].strip() not in updates]
lines.extend(encode_assignment(key, value) for key, value in updates.items())
handle_fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path) or '.', prefix='.cc-company-id-')
with os.fdopen(handle_fd, 'w', encoding='utf-8') as handle:
    handle.write('\n'.join(lines) + '\n')
    handle.flush()
    os.fsync(handle.fileno())
os.replace(temporary, path)
os.chmod(path, 0o600)
print('%s %d' % ('+'.join(sorted(updates)), hosts))
PYCOMPANYID
)" || {
    log "WARN" "[cc-env] company-id repair FAILED; env still says $env_id and the registry is unchanged"
    return 0
  }
  case "$result" in
    already-correct*)
      log "INFO" "[cc-env] company-id repair: both copies already name $owner (no write)" ;;
    registry-unparseable*)
      log "WARN" "[cc-env] company-id repair: MC_TENANT_REGISTRY_JSON is not parseable JSON; NOTHING was rewritten (env still says $env_id). Operator action required." ;;
    *)
      export MC_COMPANY_ID="$owner"
      log "INFO" "[cc-env] company-id repaired to $owner on ${UPDATE_ONLY:-false}-update path (rewrote: $result registry host(s))" ;;
  esac
}

cc_prepare_database_environment() {
  local configured ambient="${DATABASE_PATH:-}"
  configured="$(cc_env_get "$DASHBOARD_DIR/.env.local" DATABASE_PATH)" || fail_install "Invalid client service environment; migrations not run"
  configured="${configured:-$DASHBOARD_DIR/mission-control.db}"
  DATABASE_PATH=$(python3 - "$DASHBOARD_DIR" "$configured" "$ambient" <<'PYDB'
import pathlib,sys
app=pathlib.Path(sys.argv[1]); configured=pathlib.Path(sys.argv[2])
if not configured.is_absolute(): configured=app/configured
configured=configured.resolve()
if sys.argv[3]:
    ambient=pathlib.Path(sys.argv[3])
    if not ambient.is_absolute(): ambient=app/ambient
    if ambient.resolve()!=configured: raise SystemExit('DATABASE_PATH conflicts with the selected client service file')
print(configured)
PYDB
) || fail_install "Client database path conflict; migrations not run"
  export DATABASE_PATH
  mkdir -p "$(dirname "$DATABASE_PATH")" || fail_install "Client database directory could not be prepared"
}

cc_launch_stage() {
  # B18: the invite stage only DELIVERS a client message under the explicit
  # --send-interview-link flag; every other run mints/verifies without sending.
  # B18 (QC4529 round 2/3): forward EVERY argument ("$@") to the launcher, not
  # just $1 — the general gate asserts the shipped body carries the "$@" form.
  if [[ "$1" == "invite" && "$SEND_INTERVIEW_LINK" == "true" ]]; then
    shift
    python3 "$SKILL_DIR/scripts/interview-launch.py" invite --state "$STATE_FILE" \
      --app "$DASHBOARD_DIR" --root "$OC_ROOT" --send-interview-link "$@" >>"$LOG_FILE" 2>&1
  else
    python3 "$SKILL_DIR/scripts/interview-launch.py" "$@" --state "$STATE_FILE" \
      --app "$DASHBOARD_DIR" --root "$OC_ROOT" >>"$LOG_FILE" 2>&1
  fi
}

# ----------------------------------------------------------------------
# ISSUE-04 - schedule the Command Center self-heal watchdog (cc-watchdog)
# ----------------------------------------------------------------------
# THE DEFECT THIS CLOSES. The Command Center repo ships scripts/watchdog-cc.sh:
# a */5 self-heal for pm2 crash loops, EADDRINUSE, duplicate/legacy app-name
# zombies, cc-start.sh stale-build refusal receipts, and (from the companion CC
# change) a scheduler-stalled class that does one pm2 restart. This installer's
# own pm2 app-name contract block has NAMED that file since v16.1.7 - but no
# installer in this repo ever SCHEDULED it on any box. mac-mini-bootstrap.sh
# registers only the pm2 launchd job. So the watchdog shipped to every client
# and fired on none of them: on a live client Mac the board read "healthy" for
# 41 hours with no card moving, until an operator ran pm2 restart by hand.
# A self-heal that nothing schedules is the same as no self-heal.
#
# WHERE IT RUNS. Registered in BLOCK A immediately after Phase 6, so it lands on
# BOTH a full install and an --update-only refresh, on every box, regardless of
# interview state. Existing boxes therefore pick it up on the next fleet roll
# without a separate remediation pass.
#
# FAIL-SOFT ON PURPOSE, matching install.sh's own cron registrars
# (install_workforce_resume_cron / install_watchdog_loop_cron): no openclaw CLI
# means a LOUD PENDING log and a continuing install, because a box with a
# working board and no watchdog is strictly better than a box with neither.
CC_WATCHDOG_CRON_NAME="cc-watchdog"
CC_WATCHDOG_CRON_DECL="skill32-cc-watchdog"
CC_WATCHDOG_CRON_EXPR="*/5 * * * *"
CC_WATCHDOG_SCRIPT=""
CC_WATCHDOG_WRAPPER=""

# Durable-tombstone awareness so an operator who deliberately removed this cron
# is never overridden by the next roll. Sourced from the shared lib when the
# bundle carries it; when it does not, the inline stub fails OPEN (never
# tombstoned) rather than block all registration, mirroring
# 38-conversational-ai-system/scripts/04-register-crons.sh.
_CC_CRON_LIB="$SKILL_DIR/../shared-utils/cron-lib.sh"
[[ -f "$_CC_CRON_LIB" ]] || _CC_CRON_LIB="$SKILL_DIR/../../shared-utils/cron-lib.sh"
if [[ -f "$_CC_CRON_LIB" ]]; then
  # shellcheck source=/dev/null
  source "$_CC_CRON_LIB" || true
fi
command -v oc_cron_tombstoned >/dev/null 2>&1 || oc_cron_tombstoned() { return 1; }

# cc_cron_add_supports <flag> - feature-probe `openclaw cron add --help` ONCE
# for a flag this repo cannot assume every installed CLI carries. Same probe
# shape install.sh uses for --command (_wbr_has_command). Never invents a flag
# the help text does not literally advertise.
cc_cron_add_supports() {
  local flag="$1"
  if [[ -z "${CC_CRON_ADD_HELP+x}" ]]; then
    CC_CRON_ADD_HELP="$(openclaw cron add --help 2>&1 || true)"
  fi
  printf '%s' "$CC_CRON_ADD_HELP" | grep -qE -- "(^|[[:space:]])${flag}([[:space:]=<]|\$)"
}

# cc_watchdog_cron_lookup - print "<id>|<enabled>" for the cc-watchdog job, or
# return 1 when it is absent / the listing is unreadable. JSON exact-name match
# only: `cron list`'s TEXT table truncates names past ~22 chars, which is the
# documented root cause of the 6x-duplicate-cron incident (see
# shared-utils/cron-lib.sh). `--all` is feature-detected because DISABLED jobs
# are omitted from the default listing on the CLI builds that have it, and a
# disabled job is exactly the case this lookup has to see.
cc_watchdog_cron_lookup() {
  local raw list_flags=""
  if openclaw cron list --help 2>&1 | grep -qE -- '(^|[[:space:]])--all([[:space:]=<]|$)'; then
    list_flags="--all"
  fi
  raw=$(openclaw cron list --json $list_flags 2>/dev/null) || raw=""
  [[ -n "$raw" ]] || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  python3 - "$CC_WATCHDOG_CRON_NAME" 3<<<"$raw" 2>/dev/null <<'PYWD'
import json, os, sys
name = sys.argv[1]
try:
    data = json.loads(os.fdopen(3, encoding="utf-8").read())
except Exception:
    sys.exit(1)
jobs = data if isinstance(data, list) else data.get("jobs", [])
for job in jobs:
    if isinstance(job, dict) and job.get("name") == name:
        enabled = job.get("enabled", True)
        print("%s|%s" % (job.get("id", ""), "true" if enabled else "false"))
        sys.exit(0)
sys.exit(1)
PYWD
}

# cc_watchdog_write_wrapper - env carrier for a CLI with no --command-env.
# The cron payload contract is ONE plain command string: no `;`, no `||`, no
# `VAR=x cmd` prefix (the gateway runs it through `sh -lc`, and an inline
# assignment prefix is exactly the shape that silently becomes part of the
# argv on the --command-argv path). So on an older CLI the environment moves
# into a tiny generated wrapper instead. Values are quoted with printf %q, so a
# path containing spaces survives verbatim.
cc_watchdog_write_wrapper() {
  local wrapper_dir="$OC_ROOT/scripts"
  CC_WATCHDOG_WRAPPER="$wrapper_dir/cc-watchdog-run.sh"
  mkdir -p "$wrapper_dir" 2>/dev/null || return 1
  {
    printf '%s\n' '#!/usr/bin/env bash'
    printf '%s\n' '# GENERATED by 32-command-center-setup/scripts/run-full-install.sh (ISSUE-04).'
    printf '%s\n' '# Env carrier for the cc-watchdog cron on an openclaw CLI without --command-env.'
    printf '%s\n' '# Regenerated on every install/update run. Do not hand-edit.'
    printf '%s\n' 'set -u'
    printf 'export WATCHDOG_SELF_HEAL=1\n'
    printf 'export WATCHDOG_PORT=%q\n' "$DASHBOARD_PORT"
    printf 'export WATCHDOG_CANONICAL_DIR=%q\n' "$DASHBOARD_DIR"
    printf 'exec bash %q\n' "$CC_WATCHDOG_SCRIPT"
  } > "$CC_WATCHDOG_WRAPPER" || return 1
  chmod +x "$CC_WATCHDOG_WRAPPER" 2>/dev/null || true
  return 0
}

# cc_register_watchdog_cron - idempotent registration of the */5 self-heal cron.
#
# ENV CONTRACT. watchdog-cc.sh reads WATCHDOG_SELF_HEAL, WATCHDOG_PORT and
# WATCHDOG_CANONICAL_DIR (plus optional WATCHDOG_ALERT_LOG / WATCHDOG_ALERT_HOOK
# / WATCHDOG_STATE_DIR, all of which have working defaults). It does NOT read a
# pm2-app-name variable: the canonical name is compiled into both repos
# ("blackceo-command-center", $CC_PM2_NAME here), so passing one would be dead
# weight the watchdog ignores. Only the three variables it actually reads are
# passed.
#
# IDEMPOTENCY. `openclaw cron add` has no dedupe-by-name guard of its own - that
# is how one box accumulated nine copies of the same tick. --declaration-key is
# the CLI's add-or-converge identity: it updates the ONE job carrying that key
# when anything differs, no-ops when nothing does, and creates exactly one job
# the first time. On a CLI without the flag this falls back to an explicit
# remove-then-add by resolved job id, which reaches the same single-job end
# state. Never both.
cc_register_watchdog_cron() {
  CC_WATCHDOG_SCRIPT="$DASHBOARD_DIR/scripts/watchdog-cc.sh"

  if [[ ! -f "$CC_WATCHDOG_SCRIPT" ]]; then
    log "WARN" "phase=6j cc-watchdog: SKIPPED - $CC_WATCHDOG_SCRIPT is not present in this Command Center checkout (older pin). No cron registered; this box self-heals nothing until the checkout carries scripts/watchdog-cc.sh, at which point the next install/update run registers it."
    return 0
  fi
  chmod +x "$CC_WATCHDOG_SCRIPT" 2>/dev/null || true

  local manual_hint
  manual_hint="openclaw cron add --name $CC_WATCHDOG_CRON_NAME --cron '$CC_WATCHDOG_CRON_EXPR' --declaration-key $CC_WATCHDOG_CRON_DECL --no-deliver --command-env WATCHDOG_SELF_HEAL=1 --command-env WATCHDOG_PORT=$DASHBOARD_PORT --command-env WATCHDOG_CANONICAL_DIR=$DASHBOARD_DIR --command 'bash $CC_WATCHDOG_SCRIPT'"

  if ! command -v openclaw >/dev/null 2>&1; then
    log "WARN" "phase=6j cc-watchdog: PENDING - the openclaw CLI is not on PATH, so the */5 self-heal cron was NOT registered. This box can sit wedged (crash loop, EADDRINUSE, stale-build refusal, stalled scheduler) with nothing to restart it. Register it by hand once the CLI is available: $manual_hint"
    return 0
  fi

  if oc_cron_tombstoned "$CC_WATCHDOG_CRON_NAME"; then
    log "WARN" "phase=6j cc-watchdog: TOMBSTONED (deliberately removed by an operator) - NOT re-registering. Un-tombstone with: bash scripts/tombstone-cron.sh --remove $CC_WATCHDOG_CRON_NAME"
    return 0
  fi

  local -a add_args
  add_args=( --name "$CC_WATCHDOG_CRON_NAME" --cron "$CC_WATCHDOG_CRON_EXPR" --no-deliver )

  local idem_mode
  if cc_cron_add_supports --declaration-key; then
    add_args+=( --declaration-key "$CC_WATCHDOG_CRON_DECL" )
    idem_mode="declaration-key converge ($CC_WATCHDOG_CRON_DECL)"
  else
    idem_mode="remove-then-add by name (CLI has no --declaration-key)"
    local prior prior_id
    if prior="$(cc_watchdog_cron_lookup)"; then
      prior_id="${prior%%|*}"
      if [[ -n "$prior_id" ]] && openclaw cron rm "$prior_id" >/dev/null 2>&1; then
        log "INFO" "phase=6j cc-watchdog: removed the prior '$CC_WATCHDOG_CRON_NAME' job (id=$prior_id) before re-adding - no --declaration-key on this CLI"
      fi
    fi
  fi

  # A box with agents.ownership=explicit has no default agent, and `cron add` is
  # refused without one. Pass the agent the owner's channel reaches.
  if cc_cron_add_supports --agent; then
    local cron_agent
    cron_agent="$(PYTHONDONTWRITEBYTECODE=1 python3 -c 'import json,sys
sys.path.insert(0,sys.argv[1])
from core_roster import resolve_ceo_id
print(resolve_ceo_id(json.load(open(sys.argv[2]))))' "$SKILL_DIR/../23-ai-workforce-blueprint/scripts" "$OC_ROOT/openclaw.json" 2>>"$LOG_FILE")" || cron_agent=""
    [[ -n "$cron_agent" ]] && add_args+=( --agent "$cron_agent" )
  fi

  local env_mode
  if cc_cron_add_supports --command-env; then
    env_mode="--command-env"
    add_args+=( --command-env "WATCHDOG_SELF_HEAL=1" \
                --command-env "WATCHDOG_PORT=$DASHBOARD_PORT" \
                --command-env "WATCHDOG_CANONICAL_DIR=$DASHBOARD_DIR" \
                --command "bash $CC_WATCHDOG_SCRIPT" )
  else
    if ! cc_watchdog_write_wrapper; then
      log "WARN" "phase=6j cc-watchdog: PENDING - this CLI has no --command-env and the wrapper at $OC_ROOT/scripts/cc-watchdog-run.sh could not be written, so the */5 self-heal cron was NOT registered and this box self-heals nothing. Fix the permissions on $OC_ROOT/scripts and re-run the installer. (Do NOT copy the --command-env remedy logged elsewhere in this phase: this CLI does not support that flag.)"
      return 0
    fi
    env_mode="generated wrapper $CC_WATCHDOG_WRAPPER"
    add_args+=( --command "bash $CC_WATCHDOG_WRAPPER" )
  fi

  if openclaw cron add "${add_args[@]}" >>"$LOG_FILE" 2>&1; then
    log "INFO" "phase=6j cc-watchdog: registered - $CC_WATCHDOG_CRON_EXPR, self-heal ON, port=$DASHBOARD_PORT, dir=$DASHBOARD_DIR, env via $env_mode, idempotency via $idem_mode"
  else
    log "WARN" "phase=6j cc-watchdog: PENDING - 'openclaw cron add' FAILED (gateway down or unauthenticated?), so the */5 self-heal cron is NOT registered and this box self-heals nothing. See $LOG_FILE, then register by hand: $manual_hint"
    return 0
  fi

  # ENABLE-IF-DISABLED. A converge writes the job's fields but does not flip a
  # previously disabled job back on, and a disabled watchdog is indistinguishable
  # from an absent one at 3am. An operator's DELIBERATE off-switch is the
  # tombstone checked above, not a bare disable, so re-enabling here cannot
  # override an intentional removal.
  local state state_id state_enabled
  if state="$(cc_watchdog_cron_lookup)"; then
    state_id="${state%%|*}"
    state_enabled="${state##*|}"
    if [[ "$state_enabled" != "true" ]]; then
      if [[ -n "$state_id" ]] && openclaw cron enable "$state_id" >>"$LOG_FILE" 2>&1; then
        log "INFO" "phase=6j cc-watchdog: the job was DISABLED - re-enabled (id=$state_id)"
      else
        log "WARN" "phase=6j cc-watchdog: the job exists but is DISABLED and could not be re-enabled (id=${state_id:-unresolved}). It will never fire. Enable it by hand: openclaw cron enable ${state_id:-<id>}"
      fi
    fi
  else
    log "WARN" "phase=6j cc-watchdog: 'openclaw cron add' reported success but the job is not readable back from 'openclaw cron list --json'. Treating registration as UNPROVEN - verify with: openclaw cron list --all --json"
  fi
  return 0
}

# ---- preflight ----
# --resume is the single recovery entry: preserve a valid existing checkout,
# bootstrap an absent one, and never adopt an unrelated directory.
if [[ "$RESUME_REQUESTED" == "true" ]]; then
  if cc_validate_cc_checkout "$DASHBOARD_DIR"; then
    UPDATE_ONLY=true; DASHBOARD_DIR="$CC_CANDIDATE_PATH"
  elif [[ ! -e "$DASHBOARD_DIR" ]]; then
    UPDATE_ONLY=false
  else
    fail_install "Resume target is not a validated Command Center checkout: $DASHBOARD_DIR"
  fi
fi
if [[ "$UPDATE_ONLY" == "true" ]]; then
  # Validate a refresh target before inspecting its database or allocating any
  # onboarding identity. A bad pin must not alter this client's saved state.
  if ! cc_validate_cc_checkout "$DASHBOARD_DIR"; then
    log "ERROR" "preflight (--update-only): refusing to run against an unvalidated directory: $DASHBOARD_DIR (source: $DASHBOARD_DIR_SOURCE; reason: $CC_CANDIDATE_REASON). Fix --app-dir or CC_APP_DIR; existing client state is unchanged."
    exit 1
  fi
  DASHBOARD_DIR="$CC_CANDIDATE_PATH"
fi
_LAUNCH_INSPECTION=$(python3 "$SKILL_DIR/scripts/interview-launch.py" inspect --state "$STATE_FILE" --app "$DASHBOARD_DIR") || {
  log "ERROR" "Installation identity/database inspection refused; existing files preserved"
  exit 8
}
LAUNCH_INIT_REQUIRED=$(printf '%s' "$_LAUNCH_INSPECTION" | python3 -c 'import json,sys; print("true" if json.load(sys.stdin)["requiresInitialization"] else "false")')
if [[ "$UPDATE_ONLY" != "true" || "$LAUNCH_INIT_REQUIRED" == "true" ]]; then
  _identity_helper="$SKILL_DIR/../scripts/onboarding-identity.py"
  [[ -f "$_identity_helper" ]] || _identity_helper="$SKILL_DIR/../../scripts/onboarding-identity.py"
  [[ -f "$_identity_helper" ]] || _identity_helper="$OC_ROOT/scripts/onboarding-identity.py"
  _identity_result=$(python3 "$_identity_helper" --root "$OC_ROOT" --workspace "$(dirname "$STATE_FILE")" --company-name "$COMPANY_NAME" --company-slug "$CLIENT_SLUG" --interactive) || {
    printf '%s\n' "$_identity_result" >&2
    log "ERROR" "Client/owner and company names required before new onboarding; existing identity preserved"
    exit 8
  }
  OPENCLAW_OWNER_NAME=$(printf '%s' "$_identity_result" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("ownerName", ""))')
  CLIENT_SLUG=$(printf '%s' "$_identity_result" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("companySlug", ""))')
  COMPANY_NAME=$(printf '%s' "$_identity_result" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("companyName", ""))')
  CONTACT_EMAIL="${CONTACT_EMAIL:-$(state_get '.contactEmail')}"
  CONTACT_EMAIL="${CONTACT_EMAIL:-pending+${CLIENT_SLUG}@zerohumanworkforce.com}"
  export OPENCLAW_OWNER_NAME
  python3 "$SKILL_DIR/scripts/interview-launch.py" initialize --state "$STATE_FILE" \
    --app "$DASHBOARD_DIR" --slug "$CLIENT_SLUG" --name "$COMPANY_NAME" --email "$CONTACT_EMAIL" \
    >>"$LOG_FILE" 2>&1 || {
      log "ERROR" "launch identity pending; inspect $LOG_FILE (existing state preserved; no shell or foreign company selected)"
      exit 8
    }
fi

cc_security_preflight
for cmd in jq curl git npm python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    if [[ "$UPDATE_ONLY" == "true" ]]; then
      log "WARN" "preflight: missing $cmd — update-only continuing (some steps may fail)"
    else
      fail_install "preflight: missing required command: $cmd"
    fi
  fi
done

# ---- --update-only: read client metadata from state file when not passed on CLI ----
if [[ "$UPDATE_ONLY" == "true" ]] && [[ -z "$CLIENT_SLUG" ]] && [[ -f "$STATE_FILE" ]]; then
  # P1-3: read companySlug (canonical, written by build-workforce.py) with a
  # transition fallback to the legacy clientSlug alias. state_get appends `// empty`,
  # so this resolves companySlug → clientSlug → empty across both state generations.
  CLIENT_SLUG=$(state_get '.companySlug // .clientSlug // .slug')
  COMPANY_NAME=$(state_get '.companyName')
  CONTACT_EMAIL=$(state_get '.contactEmail')
  [[ -n "$CLIENT_SLUG" ]] && log "INFO" "update-only: read client slug from state file: $CLIENT_SLUG"
fi

# Item 59: refuse a placeholder company id, and report (never repair) a board that belongs to another company.
python3 "$SKILL_DIR/../shared-utils/company_identity_guard.py" --state "$STATE_FILE" --env-file "$DASHBOARD_DIR/.env.local" --slug "$CLIENT_SLUG" >>"$LOG_FILE" 2> >(tee -a "$LOG_FILE" >&2) || {
  log "ERROR" "company identity refused (placeholder id or company split); nothing was changed. See [company-identity] lines above."
  exit 8
}

log "INFO" "run-full-install starting: update_only=$UPDATE_ONLY slug=${CLIENT_SLUG:-?} company=${COMPANY_NAME:-?} email=${CONTACT_EMAIL:-?}"
if [[ -f "$STATE_FILE" ]]; then
  state_set '.commandCenterStatus = "building"'
fi

# ==============================================================================
# BLOCK A - LOCKED CC SHELL (deploys FIRST; OQ-1 shell-first flip, v12.9.27)
# ==============================================================================
# ORDERING INVARIANT - LOCK BEFORE REACHABLE (read this before reordering anything):
#   The Command Center shell is now deployed BEFORE the interview-complete gate so
#   the client immediately has a /interview surface to use. Safety is guaranteed by
#   the P0-5 interview-mode middleware (command-center v4.60.0+), which derives its
#   lock PURELY from the canonical build-state file this installer already writes
#   ($STATE_FILE == $OC_ROOT/workspace/.workforce-build-state.json):
#     * interviewComplete != true          -> 302 every non-/interview, non-/onboarding
#                                             request to /interview   (LOCKED)
#     * buildCompletedAt set (at closeout) -> full dashboard revealed  (UNLOCKED)
#   There is NO separate CC "unlock" env var; provisioning must not invent one.
#
#   Because a fresh / in-progress interview has interviewComplete=false and
#   buildCompletedAt unset, the lock signal is ALREADY on disk (at the path the
#   middleware reads) before Phase 6 binds :4000 and before Phase 6h exposes the
#   tunnel - so the very first request the shell ever serves is already redirected
#   to /interview. There is NO window in which an empty, unlocked board is
#   browsable. lock_assert (below) FAILS CLOSED in full-install mode when that lock
#   signal is absent, rather than start a shell the middleware cannot lock. Only the
#   REAL-workforce materialization in BLOCK B stays gated on interviewComplete.
#
# STANDARD-FIRST ONBOARDING (buildType == "standard-first"): this BLOCK A is
# what makes the DAY-ONE interview link possible. Standard-first sequence
# (operator runbook; see also the send-interview-link.sh header in
# 23-ai-workforce-blueprint/scripts/):
#   1. onboard the box
#   2. run-full-install.sh deploys the LOCKED CC shell + tunnel (this BLOCK A;
#      the installer ordering already supports shell-first — no code change
#      needed here for standard-first, only this documented ordering)
#   3. prebuild-standard-workforce.sh (EXPLICIT OPERATOR CONSENT) materializes
#      the standard canonical-floor department foundation from
#      templates/role-library/ (NEVER from another client's tree —
#      no-co-mingling is binding) and records build-state
#      standardPrebuild.status = "done". The floor count is read live from the
#      canonical naming map — never hardcoded here.
#   4. prove-zhe STANDARD_READY pass
#   5. OPENCLAW_DASHBOARD_URL confirmed in the box env
#   6. bash send-interview-link.sh -> the owner receives the interview link on
#      DAY ONE, before answering a single question
#   Under standard-first the lock invariant above is UNCHANGED: the shell still
#   302s every non-/interview, non-/onboarding request to /interview until
#   interviewComplete (the Command Center middleware additionally exempts a
#   read-only /preview surface under the ratified Option L1 amendment; the lock
#   itself is never loosened). The standard-first prebuild is an
#   operator-triggered, library-sourced materialization — it is NOT the BLOCK B
#   real-workforce seeding, which stays gated on interviewComplete below. Do
#   not reorder, loosen, or "unlock" anything in this block for standard-first.

# ----------------------------------------------------------------------
# PHASE 1 — Prerequisites (pm2 + openclaw doctor --fix)
# ----------------------------------------------------------------------
log "INFO" "phase=1 prereqs: starting"
if [[ "$UPDATE_ONLY" == "true" && "$LAUNCH_INIT_REQUIRED" != "true" ]]; then
  log "INFO" "phase=1 prereqs: --update-only mode — skipping (pm2 already installed on prior run)"
elif [[ "$(state_get '.commandCenterPhase1Done')" == "true" ]]; then
  log "INFO" "phase=1 prereqs: already done — skipping"
else
  if ! command -v pm2 >/dev/null 2>&1; then
    log "INFO" "phase=1 prereqs: installing pm2 globally"
    if ! npm install -g pm2 >>"$LOG_FILE" 2>&1; then
      fail_install "phase=1: npm install -g pm2 failed"
    fi
  fi
  # Heal config before any gateway interaction (defends against the
  # telegram/whatsapp plugin deprecated-field crash observed on a client VPS).
  if command -v openclaw >/dev/null 2>&1; then
    openclaw doctor --fix >>"$LOG_FILE" 2>&1 || log "WARN" "phase=1: openclaw doctor --fix returned non-zero (continuing)"
  fi
  state_set '.commandCenterPhase1Done = true'
  log "INFO" "phase=1 prereqs: done"
fi

# ---- lock-assert: guarantee the P0-5 lock signal exists BEFORE the shell binds ----
# See the BLOCK A ordering-invariant comment. Full-install mode FAILS CLOSED when the
# build-state (the middleware's only lock source) is missing - never start a shell the
# middleware cannot lock. --update-only refreshes an already-tracked CC, so it is exempt.
#
# DONE-D (order I4): the lock is the FIRST place an install reads the flag, so the
# receipt heal must run before it, not only before the interview gate far below.
# A finished client whose flag was rewritten is otherwise logged as "will serve
# LOCKED" and served locked while the shell deploys. Same heal call, same
# non-fatal contract; only the flag is written, never a setting.
if [[ -f "$STATE_FILE" ]]; then interview_heal_from_receipt; fi
if [[ "$UPDATE_ONLY" == "true" ]]; then
  log "INFO" "lock-assert: --update-only - refreshing an already-locked/unlocked CC; skipping fresh-deploy lock gate"
else
  if [[ ! -f "$STATE_FILE" ]]; then
    fail_install "lock-assert: no build-state at $STATE_FILE - refusing to deploy the CC shell (the P0-5 middleware would have no lock signal, risking an unlocked empty board). Complete the AI Workforce interview (Skill 23) first."
  fi
  _lock_ic="$(state_get '.interviewComplete')"
  _lock_bc="$(state_get '.buildCompletedAt')"
  if [[ -n "$_lock_bc" && "$_lock_bc" != "null" ]]; then
    log "INFO" "lock-assert: buildCompletedAt=$_lock_bc present - completed box; CC serves UNLOCKED (real workforce already built). Proceeding."
  elif [[ "$_lock_ic" == "true" ]]; then
    log "INFO" "lock-assert: interviewComplete=true, buildCompletedAt unset - build in progress; CC serves LOCKED until closeout. Proceeding."
  else
    log "INFO" "lock-assert: interviewComplete=${_lock_ic:-<unset>}, buildCompletedAt unset - CC will serve LOCKED (P0-5 302s to /interview). Deploying the locked shell first. Proceeding."
  fi
fi

# ----------------------------------------------------------------------
# PHASE 6e0 -- CC runtime branding (B19): write the known company identity
# into config/company-config.json so the config name matches the DB owner
# name bound in BLOCK A (cc_launch_stage bind-database). Without this, a
# fresh install ships the CC template placeholder "Your Company" while
# companies.name already holds the real owner name, and cc-health-check
# reports company_branding DEGRADED. Must run in BLOCK A, BEFORE the
# interview gate (~:3184 exit 0): fresh installs have interviewComplete
# != true, so a BLOCK B (phase 6e1) call alone never runs on that path.
# The reconciler replaces ONLY the exact placeholder and treats
# unresolved departments as rc=2 (advisory): identity still applies.
# Runs unconditionally (idempotent): healthy boxes get a no-op rc=0.
cc_apply_company_branding() {
  log "INFO" "phase=6e0 cc-runtime-branding: reconciling company-config identity"
  local _cc_reconcile_py=""
  local _cc_cand
  for _cc_cand in \
    "$(dirname "$SKILL_DIR")/shared-utils/reconcile_command_center_runtime.py" \
    "$OC_ROOT/skills/shared-utils/reconcile_command_center_runtime.py" \
    "$HOME/.openclaw/skills/shared-utils/reconcile_command_center_runtime.py"; do
    if [[ -f "$_cc_cand" ]]; then _cc_reconcile_py="$_cc_cand"; break; fi
  done
  if [[ -n "$_cc_reconcile_py" ]] && command -v python3 >/dev/null 2>&1; then
    local _cc_rc=0
    python3 "$_cc_reconcile_py" --workspace "$(dirname "$STATE_FILE")" --command-center-dir "$DASHBOARD_DIR" >>"$LOG_FILE" 2>&1 || _cc_rc=$?
    if [[ "$_cc_rc" -eq 0 || "$_cc_rc" -eq 2 ]]; then
      log "INFO" "phase=6e0 cc-runtime-branding: reconciler exit $_cc_rc (0=reconciled, 2=departments unprovisioned; identity applied either way)"
      if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterBranding = true'; fi
    else
      log "WARN" "phase=6e0 cc-runtime-branding: reconciler exited $_cc_rc — see $LOG_FILE"
      if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterBranding = false'; fi
    fi
  else
    log "WARN" "phase=6e0 cc-runtime-branding: reconciler not found — company-config branding stays at template (see update-skills U6d)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterBranding = "script-missing"'; fi
  fi
}

# PHASE 6 — Dashboard deploy / update
# ----------------------------------------------------------------------
log "INFO" "phase=6 dashboard-deploy: starting"
if [[ "$UPDATE_ONLY" == "true" ]]; then
  # --update-only: sync latest main + locked npm ci + db:push + canonical update.
  # Skips db:seed (protects client-customized rows).
  # Skips git-clone: a refresh must never CREATE a checkout. The gate below
  # proves one already exists (and is the right repo) or fails the run.
  log "INFO" "phase=6 dashboard-update: --update-only — git pull + npm ci + .env.local + db:push + CC's own update.sh (atomic-deploy, single canonical path, P1-07) (no db:seed)"
  # APPDIR-01: fail CLOSED. This used to be `[[ ! -d "$DASHBOARD_DIR/.git" ]]`
  # -> WARN -> fall through the whole phase -> exit 0. Two defects in one line:
  # the `-d` test is wrong for a linked git worktree (where .git is a FILE), and
  # "not a checkout" was treated as a benign skip rather than the hard failure
  # it is. cc_assert_update_only_checkout() validates repo IDENTITY (not merely
  # the presence of a .git) and fail_install()s with the resolved path, the
  # rejection reason, and the --app-dir remedy.
  # Never returns if the resolved directory is not a validated CC checkout.
  cc_assert_update_only_checkout
  # A note from an earlier run must not be re-reported as this run's result, on
  # ANY path below (already-current and zero-downtime never reach the sync helper).
  cc_clear_branch_note "$DASHBOARD_DIR"
  # ONB-CCLEFTOVERS: an unmerged index, in-progress merge or leftover stash-pop conflict
  # from an earlier run is preserved on a rescue branch and cleared BEFORE the update.
  cc_recover_interrupted_state "$DASHBOARD_DIR" \
    || fail_install "phase=6 (update-only): the checkout still carries an unfinished earlier git operation that could not be cleared safely. Nothing was deployed and no client edit was lost (the leftover marker onboarding-cc-leftover-unresolved in the git directory keeps every later update from refreshing it until a recovery succeeds). See $LOG_FILE."
  cc_resolve_pinned_target \
    || fail_install "phase=6 (update-only): the pinned Command Center release (cc-compat.json pinnedTag) could not be resolved in $DASHBOARD_DIR. Nothing was deployed; an update never falls back to origin/main."
  CC_ZERO_DOWNTIME=0
  CC_AT_PIN=0
  if git -C "$DASHBOARD_DIR" merge-base --is-ancestor "$CC_UPDATE_TARGET" HEAD 2>/dev/null; then
    # The pin is a FLOOR, never proof of currency. CC main moves past the pin
    # mid-roll (v7.6.112 -> origin/main 933f1993d) while cc-compat.json's
    # pinnedTag lags. Treating "contains the pin" as "current" made this branch
    # exit 0 on a checkout still behind origin/main, and update-skills.sh then
    # printed "FATAL ... not current on origin/main" (exit 2) and skipped the CC
    # steps below it. Currency is decided by the LIVE default branch, not the pin.
    _cc_default="$(git -C "$DASHBOARD_DIR" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null | sed 's|^origin/||')"
    [[ -n "$_cc_default" ]] || _cc_default="main"
    git -C "$DASHBOARD_DIR" fetch --quiet origin "+refs/heads/$_cc_default:refs/remotes/origin/$_cc_default" >>"$LOG_FILE" 2>&1 || true
    _cc_cur_branch="$(git -C "$DASHBOARD_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
    # A checkout attached to a non-default branch is never "current": it must be
    # moved back to the default branch (cc_leave_non_default_branch) first.
    if git -C "$DASHBOARD_DIR" merge-base --is-ancestor "origin/$_cc_default" HEAD 2>/dev/null \
       && { [[ -z "$_cc_cur_branch" ]] || [[ "$_cc_cur_branch" == "$_cc_default" ]]; }; then
      CC_AT_PIN=1
      log "INFO" "phase=6: the checkout is current on origin/$_cc_default and contains the pinned release; the Command Center code is not changed"
    elif CC_UPDATE_TARGET="" cc_git_sync_to_default_branch "$DASHBOARD_DIR"; then
      # Converge FORWARD onto origin/$_cc_default (the emptied target makes the
      # real state-preserving helper merge the live default branch, never below
      # the pin, never a reset/stash/discard). Retarget the deploy to the
      # converged tip too, or a pin-targeted update.sh below would revert HEAD
      # to the pin and re-break the updater's currency check. CC_AT_PIN stays 0
      # so the canonical deploy below rebuilds and health-verifies the checkout.
      export CC_UPDATE_TARGET="$(git -C "$DASHBOARD_DIR" rev-parse "origin/$_cc_default")"
      log "INFO" "phase=6: the checkout contained the pinned release but was behind origin/$_cc_default; converged forward (local commits preserved)"
    else
      fail_install "phase=6: the checkout contains the pinned release but is behind origin/$_cc_default and could not be converged without discarding local work. Existing checkout was not deployed. Resolve the git conflict and re-run."
    fi
  elif cc_zero_downtime_ready "$DASHBOARD_DIR"; then
    CC_ZERO_DOWNTIME=1
    log "INFO" "phase=6: zero-downtime update: the live checkout, node_modules and build stay untouched until CC's update.sh promotes the new release"
  elif cc_git_sync_to_default_branch "$DASHBOARD_DIR"; then
    log "INFO" "phase=6: checkout is on the origin default branch and contains latest origin/main (local commits preserved)"
  else
    fail_install "phase=6: could not converge Command Center checkout onto the latest origin default branch without discarding local work. Existing checkout was not deployed. Resolve the git conflict and re-run."
  fi
  cc_security_preflight --checkout "$DASHBOARD_DIR"
  # Zero-downtime: the candidate installs its own dependencies beside the live ones.
  [[ "$CC_ZERO_DOWNTIME" == "1" ]] || cc_install_locked_dependencies
  # (2)+(3)+(4) provision CC .env.local BEFORE the build so both the fresh build
  # AND the fresh boot see the gateway token / sovereign model / API-auth posture.
  cc_write_env_local
  if [[ -n "$(state_get '.launchBootstrap')" ]]; then
    cc_launch_stage provision || fail_install "client tenant configuration pending; see $LOG_FILE"
    cc_load_launch_environment
  fi
  cc_prepare_database_environment
  if ! ( cd "$DASHBOARD_DIR" && cc_with_node npm run db:push >>"$LOG_FILE" 2>&1 ); then
    fail_install "phase=6: db:push failed; migration incomplete, deployment stopped"
  fi
  log "INFO" "phase=6: db:push done (runs migrations via getDb(); no demo seeding on client boxes)"
  # DATA-08 decoy-DB guard — hard, deploy-blocking gate. db:push has just
  # created/migrated the real mission-control.db, so this is the earliest
  # point the app-side and scripts-side resolutions can be compared for real.
  if ! cc_verify_db_parity; then
    fail_install "phase=6 (update-only): DATA-08 decoy-DB guard failed -- shared-utils/resolve_db.py resolves a DIFFERENT mission-control.db than the app (see $LOG_FILE). Set/clear DATABASE_PATH so scripts and app agree, then re-run."
  fi
  # IDEMPOTENT + RECONCILING (v16.1.7): delete every non-canonical CC alias
  # (mission-control, command-center) BEFORE the atomic deploy restarts the
  # canonical process, so it is never fighting a duplicate alias for :4000.
  if [[ -n "$(state_get '.launchBootstrap')" ]]; then
    cc_launch_stage bind-database || fail_install "client company binding failed; refusing service startup"
    cc_apply_company_branding
  fi
  cc_reconcile_pm2_names
  # (1) P1-07: build + restart now route through CC's OWN canonical update
  # path (update.sh -> atomic-deploy.sh: fresh-.next/BUILD_ID gate, atomic
  # swap, health-check, auto-rollback on failure) instead of a hand-rolled
  # `npm run build` + bare `pm2 restart` with no rollback. This is the
  # Kanban-dead fix (BUILD-05) AND the "broken build shipped anyway" gap —
  # a pull-without-a-verified-rebuild is now structurally impossible.
  cc_route_update_through_canonical_path || \
    fail_install "phase=6 (update-only): the running Command Center is not healthy after the update (/api/health not 200/ok, or migrations pending). See the post-update assertion and $LOG_FILE."
elif [[ "$(state_get '.commandCenterPhase6Done')" == "true" ]]; then
  cc_security_preflight --checkout "$DASHBOARD_DIR"
  log "INFO" "phase=6 dashboard-deploy: already done — skipping"
  # This branch never writes .env.local, but the agent-side copies can still be stale.
  cc_realign_agent_secrets "$DASHBOARD_DIR/.env.local"
  # Item 02: commandCenterBuildFresh used to be stamped only by the build helper,
  # which this branch never calls - so an already-done box could not be re-proved
  # content-valid. The content oracle answers it directly.
  if cc_served_build_current; then
    state_set '.commandCenterBuildFresh = true'
  else
    state_set '.commandCenterBuildFresh = false'
    log "WARN" "phase=6: already-done box does not verify its served content (manifest missing/mismatched/obsolete) - commandCenterBuildFresh=false"
  fi
  # Item 03: re-verify on every skip. A box whose serving proof later fails
  # (exit 78, health gone) must not keep reporting done forever.
  if ! cc_phase6_serving_proof 3 2; then
    state_set '.commandCenterPhase6Pending = "serving-proof-pending"'
    log "ERROR" "phase=6: previously-done box no longer passes serving proof - pending state recorded"
  fi
else
  mkdir -p "$(dirname "$DASHBOARD_DIR")"
  if [[ ! -d "$DASHBOARD_DIR/.git" ]]; then
    log "INFO" "phase=6: cloning $DASHBOARD_REPO → $DASHBOARD_DIR"
    if ! git clone "$DASHBOARD_REPO" "$DASHBOARD_DIR" >>"$LOG_FILE" 2>&1; then
      fail_install "phase=6: git clone failed"
    fi
  else
    log "INFO" "phase=6: dashboard repo already cloned — pulling latest"
    cc_git_sync_to_default_branch "$DASHBOARD_DIR" || log "WARN" "phase=6: git sync non-clean (continuing with existing checkout)"
  fi

  cc_security_preflight --checkout "$DASHBOARD_DIR"
  cc_install_locked_dependencies

  # (2)+(3)+(4) provision CC .env.local BEFORE build/boot (gateway token +
  # sovereign text model + API-auth posture), from THIS box's own config.
  cc_write_env_local
  if [[ -n "$(state_get '.launchBootstrap')" ]]; then
    cc_launch_stage provision || fail_install "client tenant configuration pending; see $LOG_FILE"
    cc_load_launch_environment
  fi
  cc_prepare_database_environment
  # (1) FRESH DEPLOY — item 02. Build + manifest + promotion + pm2 switch now go
  # through CC's own atomic-deploy path (which also registers the intake-advance
  # + backlog-redispatch sweeps, compiled INTO .next). It runs AFTER service env,
  # migrations and canonical company binding, so its health check proves a box
  # that is actually startable, not merely built.
  # The bare `npm run build` + BUILD_ID-timestamp proof is gone: a bare build
  # writes no build-inventory.json, so cc-start's PRES-046 content gate refused
  # the very deploy the installer had just called successful.
  if ! cc_fresh_deploy_atomic; then
    fail_install "phase=6: inventoried atomic deployment failed — the fresh Command Center was not deployed green (no manifest / rolled back / health indeterminate). This is NOT a fresh deployment; see $LOG_FILE. Not retried by a restart loop."
  fi

  log "INFO" "phase=6: npm run db:push (runs migrations via getDb())"
  if ! ( cd "$DASHBOARD_DIR" && cc_with_node npm run db:push >>"$LOG_FILE" 2>&1 ); then
    fail_install "phase=6: npm run db:push failed"
  fi

  # db:seed initializes structural rows only; demo seeding is disabled by default
  # (DEMO_SEED is left unset, so seed.ts uses the no-demo default on client boxes)
  log "INFO" "phase=6: npm run db:seed (no demo content injected)"
  if ! ( cd "$DASHBOARD_DIR" && cc_with_node npm run db:seed >>"$LOG_FILE" 2>&1 ); then
    log "WARN" "phase=6: npm run db:seed failed — dashboard will still start but workspace selector may be empty"
  fi

  # DATA-08 decoy-DB guard — hard, deploy-blocking gate. db:push/db:seed have
  # just created/migrated the real mission-control.db, so this is the earliest
  # point the app-side and scripts-side resolutions can be compared for real.
  # A genuine mismatch here means every Skill 32 Python script (seeders,
  # dept-runtime-parity, persona-selector) would silently read/write a
  # DIFFERENT file than the one pm2 is about to start serving — fail BEFORE
  # that happens, not after a client reports "my edits vanished".
  if ! cc_verify_db_parity; then
    fail_install "phase=6: DATA-08 decoy-DB guard failed -- shared-utils/resolve_db.py resolves a DIFFERENT mission-control.db than the app (see $LOG_FILE). Set/clear DATABASE_PATH so scripts and app agree, then re-run."
  fi

  # Pin CC_PORT so the bind is deterministic on :4000 — cc-start.sh (npm start ->
  # bash scripts/cc-start.sh) strips any ambient/leaked PORT and binds CC_PORT.
  # Matches Phase 6.6 of INSTALL.md.
  #
  # IDEMPOTENT + RECONCILING (v16.1.7): delete every non-canonical CC alias
  # (mission-control, command-center) AND any stale canonical app, then start
  # exactly ONE canonical "blackceo-command-center". A box can never end up with
  # two CCs fighting over :4000.
  log "INFO" "phase=6: starting dashboard via pm2 as '$CC_PM2_NAME' on CC_PORT=$DASHBOARD_PORT"
  if [[ -n "$(state_get '.launchBootstrap')" ]]; then
    cc_launch_stage bind-database || fail_install "client company binding failed; refusing service startup"
    cc_apply_company_branding
  fi
  cc_reconcile_pm2_names
  pm2 delete "$CC_PM2_NAME" >/dev/null 2>&1 || true
  if ! cc_pm2_start_canonical; then
    fail_install "phase=6: pm2 start failed"
  fi
  pm2 save >>"$LOG_FILE" 2>&1 || true

  # Item 03: `pm2 start` returning zero is NOT serving proof. Require the
  # canonical process online, the exact local health payload and a source-valid
  # manifest before the phase may be stamped done.
  if cc_phase6_serving_proof 30 2; then
    state_set '.commandCenterPhase6Done = true'
    state_set '.commandCenterPhase6Pending = null'
    log "INFO" "phase=6 dashboard-deploy: done (serving proof passed)"
  else
    _sp_rc=$?
    if [[ "$_sp_rc" -eq 2 ]]; then
      state_set '.commandCenterPhase6Pending = "rebuild-required"'
      fail_install "phase=6: cc-start refused deterministically (PRES-046 exit 78) — rebuild/config-repair required. The receipt at $DASHBOARD_DIR/.cc-state/cc-start-refused.json names the reason. Restarting cannot fix it; commandCenterPhase6Done was NOT set."
    fi
    state_set '.commandCenterPhase6Pending = "serving-proof-pending"'
    log "ERROR" "phase=6: serving proof did not pass (child start/health/manifest) — commandCenterPhase6Done stays unset. Re-run the installer once the box serves /api/health."
  fi
fi

# ----------------------------------------------------------------------
# PHASE 6k — Headquarters availability flag (capability checks)
# ----------------------------------------------------------------------
# DELIBERATELY OUTSIDE the phase-6 if/elif/else above, like 6j: every path
# (--update-only, already-done skip, full install) converges here, because the
# flag must describe the box that EXISTS NOW, not the box a first install left.
# Additive: an operator-set HEADQUARTERS_ENABLED is preserved, never rotated.
log "INFO" "phase=6k hq-capability: starting"
cc_hq_capability_check

# ----------------------------------------------------------------------
# PHASE 6j - Command Center self-heal watchdog cron (ISSUE-04)
# ----------------------------------------------------------------------
# DELIBERATELY OUTSIDE the phase-6 if/elif/else above: all three of its branches
# (--update-only refresh, already-done skip, fresh full install) converge here,
# so the watchdog gets scheduled on every run in every mode. It is also ABOVE
# the interview-complete gate, because a wedged board needs restarting whether
# or not the client has finished their interview.
#
# NOT state-gated either. There is no commandCenterPhase6jDone flag on purpose:
# the registration is a converge, so re-running it is a no-op, and a box whose
# cron store was wiped (gateway re-provision, openclaw doctor --fix, a manual
# cron rm) must be able to heal itself on the next roll rather than be skipped
# forever by a stale "done" bit.
log "INFO" "phase=6j cc-watchdog: starting"
cc_register_watchdog_cron
log "INFO" "phase=6j cc-watchdog: done"

# ----------------------------------------------------------------------
# PHASE 6h — Tunnel (n8n webhook + cloudflared)
# ----------------------------------------------------------------------
# P3-2: this tunnel phase was previously mislabeled "PHASE 6b", colliding with the
# workspace-seed phase (also "6b"). Renamed to the next free letter (6b–6g are taken
# by seed/sync/md-sync/dashboard-content/kpi/ghl-preflight) so the log stream is
# unambiguous. The STATE FIELD is renamed commandCenterPhase6bStatus →
# commandCenterPhase6hStatus, but the READ falls back to the old key so the
# duplicate-CC re-POST guard keeps working on boxes whose state predates this rename.
# cc_interview_email_pending — item 06: a placeholder or absent contactEmail
# means the CONFIRMED intake owner email was never collected. That is launch
# pending, never a sign-in identity: register-access refuses to build Cloudflare
# Access subjects from it (pending+ guard at the register-access stage) and the
# invitation can never be minted until a real address lands.
cc_interview_email_pending() {
  case "$(state_get '.contactEmail')" in
    pending+*|"") return 0 ;;
    *) return 1 ;;
  esac
}

log "INFO" "phase=6h tunnel: starting"
if [[ "$UPDATE_ONLY" == "true" && -z "$(state_get '.launchBootstrap')" ]]; then
  log "INFO" "phase=6h tunnel: --update-only mode — skipping (tunnel already established on prior run)"
else
  existing_url=$(state_get '.commandCenterUrl')
  # Backward-compat read: prefer the new key, fall back to the legacy 6b key.
  phase6h_status=$(state_get '.commandCenterPhase6hStatus // .commandCenterPhase6bStatus')
  # A "requested" stamp is ambiguous (interrupted run, or the request was sent
  # with no answer). After CC_TUNNEL_REQUEST_TIMEOUT_SEC it reconciles through
  # the authenticated readiness probe: verified -> done (the probe records it);
  # not verified -> retry-pending, re-sent once with the SAME installation-scoped
  # Idempotency-Key. A stamp without a time predates this rule and counts as stale.
  if [[ "$phase6h_status" == "requested" ]]; then
    _6h_req_at=$(state_get '.commandCenterPhase6hRequestedAt')
    if [[ ! "$_6h_req_at" =~ ^[0-9]+$ ]] || (( $(date +%s) - _6h_req_at >= ${CC_TUNNEL_REQUEST_TIMEOUT_SEC:-3600} )); then
      if python3 "$SKILL_DIR/scripts/verify-tenant-readiness.py" "$STATE_FILE" --interview --env-file "$DASHBOARD_DIR/.env.local" >>"$LOG_FILE" 2>&1; then
        log "INFO" "phase=6h tunnel: stale request reconciled — authenticated readiness verified"
      else
        log "WARN" "phase=6h tunnel: stale request not verified by authenticated readiness — retrying registration with the same idempotency key"
        state_set '.commandCenterPhase6hStatus = "retry-pending"'
      fi
      phase6h_status=$(state_get '.commandCenterPhase6hStatus // .commandCenterPhase6bStatus')
    fi
  fi
  # Re-POST guard: once we have registered (success OR a webhook failure that may
  # have already created a tunnel/notified Trevor), NEVER POST to the n8n
  # registration webhook again on resume. The webhook is the duplicate-CC source;
  # a failed POST can still have fired the Telegram/sheet side effects, so any
  # terminal phase status blocks re-POST. Operators clear
  # .commandCenterPhase6hStatus (or the legacy .commandCenterPhase6bStatus) to force
  # a fresh registration.
  if [[ "$phase6h_status" == "failed-webhook" || "$phase6h_status" == "done" \
     || "$phase6h_status" == "done-no-subdomain-recorded" \
     || "$phase6h_status" == "requested" || "$phase6h_status" == "created" ]]; then
    log "INFO" "phase=6h tunnel: prior registration attempt recorded (status=$phase6h_status) — NOT re-POSTing webhook (duplicate-CC guard)"
  elif [[ "$(state_get '.commandCenterPublicOrigin.verified')" == "true" ]]; then
    log "INFO" "phase=6h tunnel: verified receipt present — reconciling with authenticated readiness below"
  else
    TUNNEL_SCRIPT="$SKILL_DIR/scripts/create-tunnel.sh"
    if [[ ! -x "$TUNNEL_SCRIPT" ]]; then
      log "WARN" "phase=6h: create-tunnel.sh not executable at $TUNNEL_SCRIPT — marking tunnel as todo"
      state_set '.commandCenterPhase6hStatus = "skipped-script-missing"'
    else
      # Item 06: decide BEFORE the request stamp. Never mark "requested" and
      # never POST a pending+ placeholder as the client's contactEmail — that
      # status is terminal for the re-POST guard, so a skipped run must record
      # "email-pending" instead and converge on the run where the confirmed
      # address exists. No invented sign-in identity anywhere.
      if cc_interview_email_pending; then
        state_set '.commandCenterPhase6hStatus = "email-pending"'
        log "WARN" "phase=6h: contactEmail is a pending+ placeholder or empty — NOT registering the tunnel (no invented contact identity); re-run once the confirmed owner email exists"
      else
      # The request carries the validated state address, never a raw argument.
      CONTACT_EMAIL=$(state_get '.contactEmail')
      log "INFO" "phase=6h: invoking create-tunnel.sh $CLIENT_SLUG $COMPANY_NAME $CONTACT_EMAIL"
      # Record the request before the external effect. Interrupted/ambiguous calls
      # reconcile via the authenticated readiness probe; never blindly re-POST.
      state_set '.commandCenterPhase6hStatus = "requested" | .commandCenterPhase6hRequestedAt = (now | floor)'
      export CC_TUNNEL_IDEMPOTENCY_KEY="$(state_get '.installationId')-command-center"
      # commandCenterUrl absent (a state initialized before it was seeded on every
      # path): seed the same slug default interview-launch.py uses, so the tunnel
      # host is never empty (create-tunnel.sh aborts on an empty one, pre-POST).
      if [[ -z "$(state_get '.commandCenterUrl')" ]] && [[ "$CLIENT_SLUG" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]]; then
        state_set ".commandCenterUrl = (.commandCenterUrl // \"https://${CLIENT_SLUG}.zerohumanworkforce.com\")"
        log "INFO" "phase=6h: commandCenterUrl was absent -- seeded the slug default https://${CLIENT_SLUG}.zerohumanworkforce.com"
      fi
      export CC_TUNNEL_EXPECTED_HOST="$(python3 -c 'import sys,urllib.parse;print(urllib.parse.urlsplit(sys.argv[1]).hostname or "")' "$(state_get '.commandCenterUrl')")"
      _6h_rc=0
      OPENCLAW_ROOT="$OC_ROOT" bash "$TUNNEL_SCRIPT" "$CLIENT_SLUG" "$COMPANY_NAME" "$CONTACT_EMAIL" >>"$LOG_FILE" 2>&1 || _6h_rc=$?
      case "$_6h_rc" in
        0)
          # A successful webhook is creation evidence, not authenticated readiness.
          # The requested URL was scoped before deployment; no .env-exists guessing.
          state_set '.commandCenterPhase6hStatus = "created"'
          log "INFO" "phase=6h tunnel: created; awaiting authenticated public verification"
          ;;
        75)
          # Nothing was sent (prerequisite missing, n8n unreachable): retryable.
          state_set '.commandCenterPhase6hStatus = "retry-pending"'
          log "WARN" "phase=6h: create-tunnel.sh stopped BEFORE the registration request was sent — retry-pending; the next pass retries"
          ;;
        3)
          # The webhook answered with a non-success body: the only terminal outcome.
          log "WARN" "phase=6h: registration webhook returned a non-success body — leaving commandCenterUrl unset, dashboard still reachable locally"
          state_set '.commandCenterPhase6hStatus = "failed-webhook"'
          ;;
        *)
          # Sent but ambiguous (no answer, or a failure after acceptance): stays
          # "requested" and reconciles via authenticated readiness after the timeout.
          log "WARN" "phase=6h: create-tunnel.sh exited $_6h_rc after the request may have been sent — status stays requested; reconciles via authenticated readiness"
          ;;
      esac
      fi
    fi
  fi
fi

# Persist the final saved process list, including a newly created tunnel, before
# any early interview-pending exit. Topology comes from platform/common.sh.
if [[ "$OC_PLATFORM" == "vps" && "$OPENCLAW_RUNTIME_TOPOLOGY" == "native" ]]; then
  if python3 "$SKILL_DIR/scripts/ensure-pm2-boot.py" --require-native >>"$LOG_FILE" 2>&1; then
    state_set '.commandCenterBootPersistence = "systemd-enabled"'
    log "INFO" "Native Linux PM2 reboot restoration is registered and enabled"
  else
    state_set '.commandCenterBootPersistence = "pending"'
    fail_install "Native Linux PM2 boot persistence is pending; see $LOG_FILE for init/privilege or existing-unit remediation. No reboot-ready completion is claimed."
  fi
else
  # Mac launchd and Docker entrypoint/host restart policies remain owned by
  # their existing platform setup; never install host systemd inside Docker.
  log "INFO" "PM2 boot policy remains owned by the selected $OC_PLATFORM/$OPENCLAW_RUNTIME_TOPOLOGY runtime"
fi

# ==============================================================================
# INTERVIEW-COMPLETE GATE (protects REAL-workforce materialization ONLY)
# ==============================================================================
# The LOCKED CC shell + tunnel (BLOCK A) are already up by this point, so every exit
# below leaves the client with a usable /interview surface - it just does NOT
# materialize/seed the REAL zero-human workforce until the interview is genuinely
# complete (corroborated). "interview not completed yet" here means "real workforce
# deferred", never "no Command Center".
# ─── INTERVIEW-COMPLETE PRECONDITION (binding) ────────────────────────────────
# RULE: a client's REAL zero-human company (departments, roles, step-by-step
# instructions) is materialized ONLY after their AI Workforce interview is COMPLETE.
# If it is not, REPORT "interview not completed yet" and EXIT CLEAN — do NOT seed
# workspaces, materialize agents, or scaffold the default department floor onto a
# 'default' company. (See SKILL.md "Interview-Complete Precondition + Locked
# Interview-Mode" + PREREQS.json interview-complete entry.)
#
# ★ LOCKED INTERVIEW-MODE IS BY DESIGN (ratified 2026-07-03, OQ-1). ★
# This gate protects the REAL-WORKFORCE SEEDING below — NOT the CC shell itself.
# By the time control reaches here the LOCKED CC shell + tunnel (BLOCK A) are ALREADY
# deployed, so every exit below leaves the client a usable /interview surface; it only
# defers the REAL zero-human workforce. Under OQ-1 the CC ships FIRST but LOCKED to the
# /interview surface: the CC
# middleware (P0-5) 302s every non-/interview, non-/onboarding page to /interview
# while build-state `interviewComplete` is false, and reveals the full dashboard
# once `buildCompletedAt` is set at closeout. The lock is STATE-DRIVEN off the
# canonical build-state fields (interviewComplete / buildCompletedAt) that this
# installer already reads/writes — there is NO separate CC "unlock" env var to set,
# and provisioning must NOT invent one. A future reader: the interview-only CC view
# in front of an empty board pre-closeout is the intended experience, NOT a bug —
# do not remove this gate or "unlock" the shell to make the board show early.
# STD001 EXCEPTION (Trevor 2026-10-08): the owner-ordered standard placeholder
# (companyMode="standard-placeholder") bypasses this gate; real-interview gating is
# otherwise unchanged.
# STANDARD-FIRST NOTE (buildType == "standard-first"): the day-one interview
# link is delivered THROUGH this lock, never around it — the locked shell is
# exactly what the link opens, and the read-only company preview is an
# additive Command Center middleware exemption (Option L1), not a loosening of
# this gate. Everything this gate protects below (REAL-workforce seeding) is
# still gated on interviewComplete in both lanes.
#
# --update-only is EXEMPT: it only refreshes an ALREADY-built CC (git pull / npm /
# db:push) and must keep working for provisioned boxes whose flag predates this gate.
SP_ACTIVE=false; standard_placeholder_active && SP_ACTIVE=true
# DONE-D: heal first, before ANY read of the flag below (this `if` is the first
# place an update reads it). A finished client whose flag was rewritten or lost
# is repaired from their receipt here, so they never enter the launch gate and
# are never sent a fresh invitation. Runs only when the state file exists — the
# missing-state branch below is a different case (a receipt with no state is
# COMPLETE to every reader, and the gate's own "no state" exit is unchanged).
if [[ -f "$STATE_FILE" ]]; then interview_heal_from_receipt; fi
if [[ "$SP_ACTIVE" != "true" && ( "$UPDATE_ONLY" != "true" || ( -n "$(state_get '.launchBootstrap')" && "$(state_get '.interviewComplete')" != "true" ) ) ]]; then
  if [[ ! -f "$STATE_FILE" ]]; then
    log "INFO" "interview-gate: no .workforce-build-state.json — interview not started; REPORTING not-completed and exiting clean (real workforce not seeded)."
    echo "INTERVIEW_NOT_COMPLETE: no workforce-build state on this box — AI Workforce interview not completed yet. The locked CC shell is already deployed (client can use /interview now); real workforce NOT materialized (the CC stays in locked interview-mode by design until closeout)." >&2
    exit 0
  fi
  # FAST PRE-CHECK: the bare flag. Necessary but NOT sufficient (SKILL.md demands
  # multi-signal corroboration — the flag alone is set even on the fabricating path).
  INTERVIEW_COMPLETE=$(state_get '.interviewComplete')
  if [[ "$INTERVIEW_COMPLETE" != "true" ]]; then
    # Item 06: placeholder/absent owner email is decided FIRST — before any
    # Access registration, readiness probe or invitation attempt, which would
    # all fail anyway. Completed interviews are untouched by this branch.
    if cc_interview_email_pending; then
      state_set '.commandCenterStatus = "launch-pending" | .interviewLaunch.status = "owner-email-pending"'
      log "WARN" "Interview launch pending: the confirmed intake owner email is absent (contactEmail is a pending+ placeholder or empty) — no Access identity can be registered and no invitation may be claimed. Collect the owner's real email, then re-run run-full-install.sh with it as the third argument."
      echo "INTERVIEW_LAUNCH_PENDING: owner email not confirmed — AI Workforce interview has NOT started and is NOT complete. No invitation exists." >&2
      exit 8
    fi
    if ! cc_launch_stage prebuild; then
      state_set '.commandCenterStatus = "launch-pending" | .interviewLaunch.status = "foundation-pending"'
      log "WARN" "Interview launch pending: explicit lane/consent or foundation verification missing; see $LOG_FILE"
      exit 8
    fi
    # The Command Center refuses every interview sign-in (409 access_identity_unregistered)
    # until the public host's registry entry names its Cloudflare Access issuer, audience and
    # the owner's email. Fill them from the live Access login before any invitation is sent.
    cc_launch_stage register-access; _ra_rc=$?
    if [[ "$_ra_rc" -eq 3 ]]; then
      # Registry is read at boot only; restart the same way the fresh install starts it.
      export MC_TENANT_REGISTRY_JSON="$(cc_env_get "$DASHBOARD_DIR/.env.local" MC_TENANT_REGISTRY_JSON)"
      pm2 delete "$CC_PM2_NAME" >/dev/null 2>&1 || true
      cc_pm2_start_canonical || fail_install "Command Center restart after Access registration failed"
      pm2 save >>"$LOG_FILE" 2>&1 || true
      _ra_health="000"
      for _ in $(seq 1 60); do
        _ra_health="$(curl -fsS -o /dev/null -w '%{http_code}' "$(cc_health_url)" 2>/dev/null || echo "000")"
        log "INFO" "health read $(cc_health_url) -> $_ra_health"
        [[ "$_ra_health" == "200" ]] && break
        sleep 2
      done
      [[ "$_ra_health" == "200" ]] || fail_install "Command Center not healthy after Access registration restart (health=$_ra_health)"
      log "INFO" "Interview Access identity registered; Command Center restarted"
    elif [[ "$_ra_rc" -ne 0 ]]; then
      # DONE-D (installer half of LINK-1): a missing Cloudflare dashboard login is
      # RECORDED, not an exit. It only blocks the invitation, which the owner can
      # still be given later; it must never stop the Command Center install.
      state_set '.commandCenterStatus = "launch-pending" | .interviewLaunch.status = "access-registration-pending" | .dashboardLogin = "pending-operator"'
      log "WARN" "Interview launch pending: public /interview is not behind a Cloudflare Access login, or the owner's contact email is missing — recorded dashboardLogin=pending-operator; the Command Center install CONTINUES (not an exit)."
      _interview_launch_blocked=true
    fi
    if [[ "${_interview_launch_blocked:-false}" != "true" ]]; then
    if ! dd_bounded 120 readiness python3 "$SKILL_DIR/scripts/verify-tenant-readiness.py" "$STATE_FILE" --interview --env-file "$DASHBOARD_DIR/.env.local" >>"$LOG_FILE" 2>&1; then
      state_set '.commandCenterStatus = "launch-pending" | .interviewLaunch.status = "readiness-pending"'
      log "WARN" "Interview launch pending: authenticated public identity/runtime readiness not verified; no invitation may be claimed"
      exit 8
    fi
    if [[ "$SEND_INTERVIEW_LINK" == "true" ]]; then
      if ! cc_launch_stage invite; then
        state_set '.commandCenterStatus = "launch-pending"'
        log "WARN" "Interview invitation pending: no acknowledged delivery; see the scoped invitation receipt and install log"
        exit 8
      fi
      _invite_delivery_note="invitation delivered to the owner (interviewLaunch.invitation-accepted; see company-discovery/.interview-link-sends.log.receipt.json)"
    else
      if ! cc_launch_stage invite; then
        state_set '.commandCenterStatus = "launch-pending"'
        log "WARN" "Interview invitation pending: mint-only proof failed and nothing was sent; see the install log"
        exit 8
      fi
      _invite_delivery_note="invitation minted and ticket discarded (nothing sent -- no --send-interview-link flag)"
    fi
    # Startability gate (item 04): a successful invitation stage used to be the
    # end of the proof, and the guide could sign off with the Command Center
    # down. This re-checks the CURRENT state — canonical process online,
    # exact local health, authenticated public readiness with a registered
    # Access identity, and a real minted invitation — instead of trusting a
    # historic ledger flag. It mints nothing new here beyond the mint-only
    # smoke (ticket discarded) and it sends nothing: --no-send is mandatory.
    if ! python3 "$SKILL_DIR/scripts/verify-tenant-readiness.py" "$STATE_FILE" --startability --no-send \
        --app-dir "$DASHBOARD_DIR" --pm2-app "$CC_PM2_NAME" --port "$DASHBOARD_PORT" >>"$LOG_FILE" 2>&1; then
      state_set '.commandCenterStatus = "launch-pending" | .interviewLaunch.status = "startability-pending"'
      log "WARN" "Interview startability pending: online process, local health, authenticated public readiness or a real invitation proof failed; see $LOG_FILE"
      exit 8
    fi
    log "INFO" "startability gate: canonical process online, local health exact, authenticated public readiness with registered Access identity, ${_invite_delivery_note}"
    fi  # DONE-D: end of the invitation-only block skipped when the dashboard login is pending
    log "INFO" "interview-gate: interviewComplete=${INTERVIEW_COMPLETE:-<unset>} — REPORTING 'interview not completed yet' and exiting clean. NOT seeding/scaffolding the real workforce."
    state_set '.commandCenterStatus = "interview-pending" | .commandCenterGateReason = "AI Workforce interview not completed (interviewComplete != true) — real-workforce materialization is gated until the owner finishes their interview. The CC stays in locked interview-mode (P0-5 middleware 302s to /interview) by design until buildCompletedAt at closeout."'
    echo "INTERVIEW_NOT_COMPLETE: interviewComplete != true — AI Workforce interview is NOT complete (never claim completion from this state). Real workforce NOT materialized (expected, not an error). The authenticated public interview prerequisites passed; provider liveness remains separately unverified. The shell remains in locked interview-mode by design until closeout." >&2
    exit 0
  fi
  log "INFO" "interview-gate: fast pre-check passed (interviewComplete=true) — now CORROBORATING with qc-interview-completion.py (multi-signal, per SKILL.md)."

  # DONE-D: A RECEIPT REPLACES THE RE-CHECK. The quality check judges today's
  # rules against the answers that were accepted when the interview finished.
  # That verdict was already reached, once, at completion (and is carried on the
  # receipt); re-running it months later only lets newer rules un-finish an old
  # client. So a receipt means skip — the check still runs once, at completion.
  if interview_receipt_present; then
    log "INFO" "interview-gate: completion receipt present — skipping the interview quality re-check (judged once, at completion). Proceeding with Command Center install."
    INTERVIEW_COMPLETE=true
  else

  # ── MULTI-SIGNAL CORROBORATION (binding, P2-7) ──────────────────────────────
  # SKILL.md requires the interview to be corroborated by MORE than the bare flag.
  # qc-interview-completion.py implements the real gate (question count, forbidden
  # jargon, mandatory fields, nudge wiring, no-fabrication). We refuse to scaffold a
  # whole zero-human company unless it returns PASS. Its exit codes:
  #   0 = PASS   1 = error/unreadable   2 = needs-review (soft)   3 = hard-fail.
  # A MISSING qc script fails CLOSED with an explicit error — never a silent pass.
  QC_INTERVIEW=""
  for _qc_cand in \
    "$(dirname "$SKILL_DIR")/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/qc-interview-completion.py"; do
    if [[ -f "$_qc_cand" ]]; then QC_INTERVIEW="$_qc_cand"; break; fi
  done
  if [[ -z "$QC_INTERVIEW" ]]; then
    # FAIL CLOSED: cannot corroborate the flag ⇒ refuse to scaffold on a bare flag.
    log "ERROR" "interview-gate: qc-interview-completion.py NOT FOUND in any skill-23 location — failing CLOSED (refusing to scaffold on an un-corroborated interviewComplete flag)."
    state_set_arg '.commandCenterStatus = "interview-qc-unverified" | .commandCenterGateReason = $val' \
      "qc-interview-completion.py missing in every skill-23 location — the interviewComplete flag could not be corroborated; Command Center scaffolding refused (fail-closed). Repair the Skill 23 install."
    echo "INTERVIEW_QC_UNVERIFIED: qc-interview-completion.py not found — cannot corroborate the interviewComplete flag. Locked CC shell is up, but the REAL workforce is NOT materialized (fail-closed; fix the Skill 23 install)." >&2
    exit 1
  fi
  # Prefer the answers-file transcript build-workforce.py recorded (its default path
  # differs); fall back to the qc script's own auto-resolution when unrecorded.
  QC_ARGS=(--state "$STATE_FILE" --format human)
  _qc_transcript=$(state_get '.interviewProgress.answersFilePath')
  if [[ -n "$_qc_transcript" && -f "$_qc_transcript" ]]; then
    QC_ARGS+=(--transcript "$_qc_transcript")
  fi
  QC_OUT="$("$WORKFORCE_PYTHON" "$QC_INTERVIEW" "${QC_ARGS[@]}" 2>&1)"; QC_RC=$?
  printf '%s\n' "$QC_OUT" >> "$LOG_FILE"
  if ! workforce_interview_eligible rc "$QC_RC"; then
    # Flag says complete but QC disagrees ⇒ NOT corroborated. Gate the CC (do NOT
    # scaffold); this is the expected "interview not genuinely done yet" hold, so we
    # exit clean and let the interview resume/nudge loop drive it to PASS. The QC
    # summary is carried via jq --arg (P3-2) — never interpolated into the program.
    _qc_summary="$(printf '%s\n' "$QC_OUT" | grep -E 'Summary:|\[HARD\]|\[SOFT\]|Question count' | head -4 | tr '\n' ' ')"
    log "ERROR" "interview-gate: qc-interview-completion.py rc=$QC_RC (not PASS) — interview NOT corroborated. Gating Command Center. ${_qc_summary}"
    state_set_arg '.commandCenterStatus = "interview-pending" | .commandCenterGateReason = $val' \
      "interviewComplete flag is set but qc-interview-completion.py returned rc=${QC_RC} (not PASS) — interview not corroborated complete; Command Center gated until it passes QC. ${_qc_summary}"
    echo "INTERVIEW_PENDING: interviewComplete=true but qc-interview-completion.py rc=$QC_RC (not PASS) — interview not corroborated complete. Locked CC shell is up; REAL workforce NOT materialized (gated; expected until QC passes)." >&2
    exit 0
  fi
  log "INFO" "interview-gate: qc-interview-completion.py eligible (rc=$QC_RC; advisory notes retained) — interview corroborated. Proceeding with Command Center install."
  fi  # DONE-D: end of the no-receipt corroboration branch
fi

# ==============================================================================
# BLOCK B - REAL ZERO-HUMAN WORKFORCE (gated on interviewComplete, above)
# ==============================================================================
# Everything below only runs once the interview is corroborated complete: it
# materializes the client's REAL departments/roles/agents and seeds the board's
# real content. Building any of it pre-interview would produce the DEFAULT floor
# under company 'default' - a false deliverable - which is exactly why it stays
# behind the gate while the shell (BLOCK A) does not.
# STANDARD-FIRST NOTE (buildType == "standard-first"): this block's gating is
# UNCHANGED. The standard-first prebuild is a SEPARATE operator-triggered
# pipeline (scripts/prebuild-standard-workforce.sh (onboarding repository root),
# explicit operator consent, sourced EXCLUSIVELY from templates/role-library/);
# it is NOT this installer's BLOCK B seeding and it never runs from here. At
# interviewComplete the standard-first lane applies the owner's diff (deprovision
# confirmed declines, materialize custom additions, personalize the kept
# departments) — again NOT via this block. Do not route any pre-interview
# materialization through this installer.
# STD001 EXCEPTION: the owner-ordered standard placeholder (companyMode =
# "standard-placeholder", status "active") IS built here (see BLOCK_B_UPDATE_ONLY below);
# real-interview gating is otherwise unchanged.

# STD001 STANDARD PLACEHOLDER (owner-ordered exception, Trevor 2026-10-08): an active
# companyMode="standard-placeholder" (interview incomplete 14+ days) skips the interview
# gate above and builds BLOCK B for the standard company named after the client. No
# interview answers are used, interviewComplete is NOT changed, and /interview stays open.
# Real-interview gating is otherwise unchanged.
if [[ "$SP_ACTIVE" == "true" && "$(state_get '.interviewComplete')" != "true" ]]; then
  log "INFO" "interview-gate: STANDARD PLACEHOLDER active (applied $(state_get '.standardPlaceholder.appliedAt')) - building the standard company named '$(state_get '.companyName')'. No interview answers are used; the owner can finish the interview at /interview at any time."
  state_set_arg '.commandCenterGateReason = $val' "standard-placeholder: AI Workforce interview incomplete for ${STANDARD_PLACEHOLDER_AFTER_DAYS:-14}+ days; standard company built (companyMode=standard-placeholder). Interview remains open."
fi
# BLOCK B treats an --update-only refresh as a FULL install until the Command Center has been
# provisioned once for the placeholder (standardPlaceholder.ccProvisionedAt).
BLOCK_B_UPDATE_ONLY="$UPDATE_ONLY"
if [[ "$SP_ACTIVE" == "true" && -z "$(state_get '.standardPlaceholder.ccProvisionedAt')" ]]; then BLOCK_B_UPDATE_ONLY=false; fi

# ----------------------------------------------------------------------
# PHASE 3 — Workspace department folders
# ----------------------------------------------------------------------
log "INFO" "phase=3 workspace-folders: starting"
# >>> PHASE3-BEGIN
# ONE resolver for where a company's departments live (BU-103, WF-124).
# _qc_paths.py answers with the tree the department agents actually run from
# (the roster first, then the build state's own trees), so the installer no
# longer assumes <OC_ROOT>/workspace/departments. The command prints nothing
# when no such folder exists; the historical workspace tree is then the
# fallback and the "folder existed" test below fails loudly instead of
# stamping the phase done over an empty tree.
_PHASE3_QC_PATHS="$(dirname "${SKILL_DIR:-.}")/23-ai-workforce-blueprint/scripts/_qc_paths.py"
DEPT_SRC=""
if [[ -f "$_PHASE3_QC_PATHS" ]]; then
  DEPT_SRC="$(WORKFORCE_BUILD_STATE_FILE="${STATE_FILE:-}" python3 "$_PHASE3_QC_PATHS" --print-live-departments-dir 2>>"${LOG_FILE:-/dev/null}")"
fi
[[ -n "$DEPT_SRC" ]] || DEPT_SRC="$OC_ROOT/workspace/departments"
if [[ "$BLOCK_B_UPDATE_ONLY" == "true" ]]; then
  log "INFO" "phase=3 workspace-folders: --update-only mode — skipping (already done on prior run)"
elif [[ "$(state_get '.commandCenterPhase3Done')" == "true" ]]; then
  log "INFO" "phase=3 workspace-folders: already done — skipping"
elif [[ -d "$DEPT_SRC" ]]; then
  CC_BASE="$OC_ROOT/workspaces/command-center"
  mkdir -p "$CC_BASE"
  while IFS= read -r dept_path; do
    [[ -z "$dept_path" ]] && continue
    dept_slug="$(basename "$dept_path")"
    target="$CC_BASE/$dept_slug"
    mkdir -p "$target/memory"
    log "INFO" "phase=3: ensured $target/"
  done < <(find "$DEPT_SRC" -mindepth 1 -maxdepth 1 -type d 2>/dev/null)
  state_set '.commandCenterPhase3Done = true'
  log "INFO" "phase=3 workspace-folders: done"
else
  log "WARN" "phase=3: $DEPT_SRC missing — no departments to materialize folders for"
fi
# <<< PHASE3-END

# ----------------------------------------------------------------------
# PHASE 3b — Vertical-derivation guard (U107, E5-2/G2a): a vertical is NEVER
# force-added to a client who is not that vertical.
# ----------------------------------------------------------------------
# Independently audits the departments just materialized in Phase 3
# ($DEPT_SRC, the same live tree Phase 3 resolved, on disk — never trusts a
# JSON self-report)
# against the verticals the interview DECLARED (build-workforce.py's
# verticalPacks.detectedPacks record in $STATE_FILE). Asserts provisioned
# (subset) declared for every vertical-specific department (universal-primary
# depts, e.g. saas/engineering, are excluded by design — they ship to every
# client). On a healthy install this NEVER fires (apply_vertical_packs already
# only adds a pack department when its keywords matched the interview), so
# this is defense-in-depth, not a behavior change for correct installs — it
# only blocks the exact defect this unit exists to catch.
log "INFO" "phase=3b vertical-derivation-guard: starting"
if [[ "$(state_get '.commandCenterPhase3bDone')" == "true" ]]; then
  log "INFO" "phase=3b vertical-derivation-guard: already done — skipping"
else
  VERTICAL_GUARD=""
  for _vg_cand in \
    "$(dirname "$SKILL_DIR")/23-ai-workforce-blueprint/scripts/vertical-derivation-guard.py" \
    "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/vertical-derivation-guard.py" \
    "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/vertical-derivation-guard.py"; do
    if [[ -f "$_vg_cand" ]]; then VERTICAL_GUARD="$_vg_cand"; break; fi
  done
  if [[ -z "$VERTICAL_GUARD" ]]; then
    log "WARN" "phase=3b vertical-derivation-guard: script not found in any skill-23 location — skipping (update the Skill 23 install to a version that ships U107)"
  elif [[ ! -d "$DEPT_SRC" ]]; then
    log "WARN" "phase=3b vertical-derivation-guard: $DEPT_SRC missing — nothing to audit yet, skipping"
  else
    # Update mode: a department already on disk warns and is kept (never fails
    # the update, never removed); a full install / new provisioning stays fatal.
    VG_MODE_ARG=""; [[ "$BLOCK_B_UPDATE_ONLY" == "true" ]] && VG_MODE_ARG="--update-mode"
    VG_OUT="$(python3 "$VERTICAL_GUARD" --departments-dir "$DEPT_SRC" $VG_MODE_ARG \
      --build-state "$STATE_FILE" \
      --out "$OC_ROOT/workspace/provisioning/vertical-derivation.json" --json 2>>"$LOG_FILE")"
    VG_RC=$?
    printf '%s\n' "$VG_OUT" >> "$LOG_FILE"
    VG_VERDICT="$(printf '%s' "$VG_OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("verdict",""))' 2>/dev/null)"
    if [[ "$VG_RC" -eq 0 && "$VG_VERDICT" == "WARN" ]]; then
      # Not marked done: the audit re-runs (and re-warns) on every update until the owner decides.
      log "WARN" "phase=3b vertical-derivation-guard: WARN — undeclared vertical department(s) already on disk are KEPT; update continues (receipt: $OC_ROOT/workspace/provisioning/vertical-derivation.json)"
    elif [[ "$VG_RC" -eq 0 ]]; then
      state_set '.commandCenterPhase3bDone = true'
      log "INFO" "phase=3b vertical-derivation-guard: PASS — provisioned vertical-specific departments all declared by the interview (receipt: $OC_ROOT/workspace/provisioning/vertical-derivation.json)"
    fi
    if [[ "$VG_RC" -eq 0 ]]; then
      # A PASS is not automatically a clean bill of health. The guard reports
      # (a) departments grandfathered as pre-reclassification residue — legitimate
      # when they landed, still residue now — and (b) a MISSING declaration record.
      # Both are surfaced here at WARN so they land in the install log, not only in
      # the receipt: downgrading a FATAL to silence is the failure mode this guard
      # exists to avoid.
      VG_RESIDUE="$(printf '%s' "$VG_OUT" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except (json.JSONDecodeError, ValueError):
    sys.exit(0)
for g in d.get("grandfatheredDepartments") or []:
    w = g.get("witness") or {}
    print("GRANDFATHERED|%s (pack %s) — universal floor until %s (commit %s); evidence: %s = %s [%s]"
          % (g.get("id"), g.get("pack"), g.get("demotedAt"), (g.get("demotedByCommit") or "")[:8],
             w.get("source"), w.get("value"), w.get("strength")))
for warn in d.get("warnings") or []:
    print("WARN|%s" % warn)
' 2>/dev/null)"
      if [[ -n "$VG_RESIDUE" ]]; then
        while IFS= read -r _vg_line; do
          [[ -z "$_vg_line" ]] && continue
          log "WARN" "phase=3b vertical-derivation-guard: ${_vg_line#*|}"
        done <<< "$VG_RESIDUE"
        log "WARN" "phase=3b vertical-derivation-guard: the above is REPORTED, NOT REMEDIATED — no department was added or removed. Cleanup is an owner decision and can be driven from $OC_ROOT/workspace/provisioning/vertical-derivation.json (residueSummary)."
      fi
    elif [[ "$VG_RC" -eq 3 ]]; then
      VG_REASON="$(printf '%s' "$VG_OUT" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("; ".join(v["reason"] for v in d.get("violations", [])) or "unknown violation")' 2>/dev/null)"
      fail_install "phase=3b: vertical-derivation-guard found a vertical-specific department provisioned without a matching interview declaration — ${VG_REASON:-see $LOG_FILE}"
    else
      log "WARN" "phase=3b vertical-derivation-guard: rc=$VG_RC (unresolved departments dir / non-fatal) — see $LOG_FILE"
    fi
  fi
fi

# ----------------------------------------------------------------------
# PHASE 4 — Materialize dept agents into agents.list[] (v10.14.19)
# ----------------------------------------------------------------------
log "INFO" "phase=4 materialize-agents: starting"
if [[ "$BLOCK_B_UPDATE_ONLY" == "true" ]]; then
  log "INFO" "phase=4 materialize-agents: --update-only mode — skipping (update-skills.sh already ran WIRING-ASSERT)"
elif [[ "$(state_get '.commandCenterPhase4Done')" == "true" ]]; then
  log "INFO" "phase=4 materialize-agents: already done — skipping"
else
  SKILL32_MATERIALIZE="$SKILL_DIR/scripts/materialize-dept-agents.sh"
  if [[ ! -x "$SKILL32_MATERIALIZE" ]]; then
    fail_install "phase=4: materialize-dept-agents.sh not executable at $SKILL32_MATERIALIZE"
  fi
  if ! bash "$SKILL32_MATERIALIZE" >>"$LOG_FILE" 2>&1; then
    fail_install "phase=4: materialize-dept-agents.sh exited non-zero (see $LOG_FILE)"
  fi
  # Count BOTH roster shapes: agents.entries (OpenClaw 2026.9.x, keyed by id)
  # and legacy agents.list[]. Reading only ["agents"]["list"] raised KeyError on
  # an entries box, counted 0 and failed every fresh install there.
  AGENT_COUNT=$(python3 -c 'import json,sys; a=json.load(open(sys.argv[1])).get("agents") or {}; e=a.get("entries"); l=a.get("list"); sys.stdout.write(str(len(e if isinstance(e, dict) else {}) + len(l if isinstance(l, list) else [])))' "$OC_ROOT/openclaw.json" 2>>"$LOG_FILE" || echo "0")
  if [[ -z "$AGENT_COUNT" || "$AGENT_COUNT" -lt 2 ]]; then
    fail_install "phase=4: the agent roster has only ${AGENT_COUNT:-0} entries after materialize"
  fi
  state_set ".agentsMaterializedCount = $AGENT_COUNT | .commandCenterPhase4Done = true"
  log "INFO" "phase=4 materialize-agents: done (${AGENT_COUNT} agents in the roster)"
fi

# ----------------------------------------------------------------------
# PHASE 5 — Telegram topic creation (MANUAL — requires owner's phone)
# ----------------------------------------------------------------------
log "INFO" "phase=5 telegram-topics: SKIPPED (manual step required)"
log "INFO" "phase=5 TODO: owner must create topics in supergroup per INSTALL.md Phase 5, then bind each topic to its dept agent in openclaw.json (bindings[] array)"
if [[ -f "$STATE_FILE" ]]; then
  state_set '.commandCenterPhase5Status = "manual-todo"'
fi

# ----------------------------------------------------------------------
# PHASE 6b -- Seed the workspaces table from the client's REAL ZHC departments
# ----------------------------------------------------------------------
# F3 fix (CC board ships dead / prove-zhe check (c) RED): run-full-install
# previously relied ONLY on `npm run db:seed` (full path only; seeds from the
# dashboard's config/departments.json which ships EMPTY on purpose -> 0 rows)
# and Phase 6c's sync script (which lives INSIDE the external dashboard checkout
# and is WARN-only when missing). In --update-only mode db:seed is skipped
# entirely, so a missing sync script left the board with ZERO workspace rows.
# seed-workspaces.py is the AUTHORITATIVE seeder: it reads the client's real ZHC
# departments.json, resolves the SAME dashboard DB the dashboard/seeder use via
# resolve_db.find_dashboard_db(), and inserts with a pre-loop existing-set +
# INSERT OR IGNORE. It runs in BOTH the full and --update-only branches, AFTER
# Phase 6 db:push (DB guaranteed to exist) and BEFORE Phase 6c. Box-user,
# additive, idempotent — safe to re-run on every install/update/resume. This
# makes the board independent of the dashboard's empty config/departments.json
# and of whether the external sync-departments script shipped.
log "INFO" "phase=6b-seed: seeding workspaces table from client ZHC departments.json"
SEED_WS="$SKILL_DIR/scripts/seed-workspaces.py"
if [[ -f "$SEED_WS" ]] && command -v python3 >/dev/null 2>&1; then
  if COMPANY_SLUG="${CLIENT_SLUG:-}" COMPANY_NAME="${COMPANY_NAME:-}" \
       python3 "$SEED_WS" >>"$LOG_FILE" 2>&1; then
    log "INFO" "phase=6b-seed: workspaces seeded from ZHC departments.json (idempotent INSERT OR IGNORE)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterWorkspacesSeeded = true'; fi
  else
    log "WARN" "phase=6b-seed: seed-workspaces.py exited non-zero — board may be empty (check $LOG_FILE)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterWorkspacesSeeded = false'; fi
  fi
else
  log "WARN" "phase=6b-seed: seed-workspaces.py not found at $SEED_WS (or python3 missing) — skipping (board may be empty)"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterWorkspacesSeeded = "script-missing"'; fi
fi

# ----------------------------------------------------------------------
# PHASE 6c -- Sync dashboard departments from the client's build-state
# ----------------------------------------------------------------------
# config/departments.json ships EMPTY on purpose so the stale 17-row template
# can never win. This phase regenerates it from the client's REAL ZHC
# departments.json + .workforce-build-state.json and re-seeds the workspaces
# table, so the dashboard always reflects what THIS client actually built.
# Idempotent -- safe to re-run on every install/resume/update.
# In --update-only mode this is the #109 fix: demo departments can never
# resurrect because the real build-state always wins.
# ── CONTRACT CHECK ──────────────────────────────────────────────────────────
# The CC ships scripts/openclaw-contract-check.mjs, proving the config/runtime
# contract the installer just built against. FATAL on a FULL install (a fresh
# box must not ship against a contract it fails); WARN on --update-only, which
# is a code-only roll and must not be blocked by it.
CC_CONTRACT_CHECK="$DASHBOARD_DIR/scripts/openclaw-contract-check.mjs"
if [[ -f "$CC_CONTRACT_CHECK" ]] && command -v node >/dev/null 2>&1; then
  if ( cd "$DASHBOARD_DIR" && cc_with_node bash "$(dirname "${BASH_SOURCE[0]}")/run-bounded.sh" 120 node "$CC_CONTRACT_CHECK" >>"$LOG_FILE" 2>&1 ); then
    log "INFO" "contract-check: PASS"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterContractCheck = true'; fi
  else
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterContractCheck = false'; fi
    if [[ "${BLOCK_B_UPDATE_ONLY:-false}" == "true" ]]; then
      log "WARN" "contract-check: FAILED on an update roll -- reported, not fatal (see $LOG_FILE)"
      echo "  ⚠ CC contract check reported issues (WARN on an update roll; see $LOG_FILE)." >&2
    else
      fail_install "contract-check: $CC_CONTRACT_CHECK failed on a FULL install; refusing to ship a box that fails its own config/runtime contract (see $LOG_FILE)"
    fi
  fi
elif [[ -f "$CC_CONTRACT_CHECK" ]]; then
  log "WARN" "contract-check: node not on PATH -- skipped (not a failure)"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterContractCheck = "node-missing"'; fi
else
  log "INFO" "contract-check: $CC_CONTRACT_CHECK not present in this CC version -- skipping"
fi

log "INFO" "phase=6c sync-departments: starting"
SYNC_SCRIPT="$DASHBOARD_DIR/scripts/sync-departments-from-build-state.py"
if [[ -f "$SYNC_SCRIPT" ]]; then
  if ( cd "$DASHBOARD_DIR" && COMPANY_SLUG="${CLIENT_SLUG:-}" COMPANY_NAME="${COMPANY_NAME:-}" \
        python3 "$SYNC_SCRIPT" --company-slug "${CLIENT_SLUG:-}" >>"$LOG_FILE" 2>&1 ); then
    log "INFO" "phase=6c sync-departments: done -- dashboard synced from build-state (closes #109 on existing boxes)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDepartmentsSynced = true'; fi
  else
    log "WARN" "phase=6c sync-departments: sync exited non-zero (dashboard will auto-seed from config/departments.json on next boot)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDepartmentsSynced = false'; fi
  fi
else
  log "WARN" "phase=6c sync-departments: $SYNC_SCRIPT not found -- skipping (update the dashboard repo)"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDepartmentsSynced = "script-missing"'; fi
fi

# ----------------------------------------------------------------------
# PHASE 6d -- Populate agents.*_md columns from on-disk role folders
# v10.15.6 / v10.16.6 -- closes the NULL-columns gap (DB has NULLs for
# identity_md/soul_md/memory_md/how_to_md/heartbeat_md). Fallback for
# when the dashboard repo's own sync did not seed content columns.
# Idempotent via content_hash. Safe to re-run on every install/resume/update.
# ----------------------------------------------------------------------
log "INFO" "phase=6d sync-md-content: starting"
SYNC_MD_SCRIPT="$SKILL_DIR/scripts/sync-md-content-to-db.py"
if [[ -f "$SYNC_MD_SCRIPT" ]]; then
  if python3 "$SYNC_MD_SCRIPT" >>"$LOG_FILE" 2>&1; then
    log "INFO" "phase=6d sync-md-content: done -- agents.*_md columns populated from disk"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterMdContentSynced = true'; fi
  else
    log "WARN" "phase=6d sync-md-content: exited non-zero (see $LOG_FILE) -- dashboard will keep showing NULLs"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterMdContentSynced = false'; fi
  fi
else
  log "WARN" "phase=6d sync-md-content: $SYNC_MD_SCRIPT not found -- skipping (skill 32 not at v10.15.6/v10.16.6+)"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterMdContentSynced = "script-missing"'; fi
fi

# ----------------------------------------------------------------------
# PHASE 6e -- Seed dashboard content (companies + head-agent row + starter task)
# ----------------------------------------------------------------------
# Wires the previously-orphaned seed-dashboard-content.py so the Kanban renders
# real cards on first load. The bug it fixes: every client board rendered five
# EMPTY columns because nothing wrote the companies/agents/tasks rows. Runs AFTER
# Phase 6b-seed (workspaces exist) in BOTH full and --update-only. Idempotent:
# only inserts agents/tasks for workspaces that have none yet, so a built box is
# never duplicated. WARN-only + state-recorded.
#
# STARTER TASKS ARE FULL-INSTALL ONLY. The seeder's per-workspace guard is "this
# workspace has zero tasks", which on a MATURE board is true of every department
# the client has simply never used. An --update-only code roll therefore dropped
# fresh "Welcome to <dept>" cards into a live backlog months after install, and
# the Command Center's grooming loop spawned failing "Author SOP: Welcome to X"
# follow-on work off them. So --update-only passes --no-starter-tasks: companies
# and dept-head agent rows are still ensured (idempotent identity/runtime rows),
# but no content card is ever written into a board the client is already using.
log "INFO" "phase=6e seed-dashboard-content: starting"
SEED_DASH="$SKILL_DIR/scripts/seed-dashboard-content.py"
SEED_DASH_ARGS=()
# >>> STARTER-TASKS-GATE-BEGIN (extracted by tests/unit/test_starter_tasks_gate.sh)
# starter_tasks_allowed: "Welcome to <dept>" cards are seeded ONLY on a full
# install whose workforce build has CLOSED OUT (closeoutStatus done). The
# Command Center's intake sweep auto-dispatches every seeded card, and the
# notifier then messages the owner's chat -- before closeout that is an
# unrequested owner message. Update-only rolls never seed them (a live backlog).
starter_tasks_allowed() {
  [[ "$BLOCK_B_UPDATE_ONLY" == "true" ]] && return 1
  [[ "$(state_get '.closeoutStatus' 2>/dev/null)" == "done" ]]
}
# <<< STARTER-TASKS-GATE-END
if ! starter_tasks_allowed; then
  SEED_DASH_ARGS+=(--no-starter-tasks)
  log "INFO" "phase=6e seed-dashboard-content: starter tasks SKIPPED -- update-only roll or build not closed out (companies + head agents still ensured; no auto-dispatching welcome cards before closeout)"
fi
if [[ -f "$SEED_DASH" ]] && command -v python3 >/dev/null 2>&1; then
  if COMPANY_NAME="${COMPANY_NAME:-}" python3 "$SEED_DASH" ${SEED_DASH_ARGS+"${SEED_DASH_ARGS[@]}"} >>"$LOG_FILE" 2>&1; then
    if ! starter_tasks_allowed; then
      log "INFO" "phase=6e seed-dashboard-content: done -- companies + head agents ensured (starter tasks skipped: update-only or not closed out)"
    else
      log "INFO" "phase=6e seed-dashboard-content: done -- companies + head agents + starter tasks seeded (Kanban non-empty)"
    fi
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDashboardContentSeeded = true'; fi
  else
    log "WARN" "phase=6e seed-dashboard-content: exited non-zero (see $LOG_FILE) -- board may render empty columns"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDashboardContentSeeded = false'; fi
  fi
else
  log "WARN" "phase=6e seed-dashboard-content: $SEED_DASH not found (or python3 missing) -- skipping (board may be empty)"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDashboardContentSeeded = "script-missing"'; fi
fi

# ----------------------------------------------------------------------
# PHASE 6e1 -- CC runtime branding (B19): BLOCK A (phase 6e0) already ran
# cc_apply_company_branding right after bind-database, before the
# interview gate. Repeat here as belt-and-braces for the full lane
# (idempotent; reconciler replaces only the exact placeholder).
# ----------------------------------------------------------------------
cc_apply_company_branding

# ----------------------------------------------------------------------
# PHASE 6e2 -- Department runtime parity guard (per-department reconciliation)
# ----------------------------------------------------------------------
# THE GAP THIS CLOSES: Phase 4's AGENT_COUNT check above is a blunt TOTAL COUNT
# floor over agents.list[] -- it passes as long as *some* two agents exist
# anywhere in agents.list[], and NEVER verifies that EVERY individual
# department seeded onto the board by 6b/6e (a `workspaces` row in
# mission-control.db) has ITS OWN matching runtime entry.
# materialize-dept-agents.sh (folder-scan of 3 hardcoded roots) and
# seed-workspaces.py (departments.json + its own separate folder-scan
# fallback) are two INDEPENDENT department-discovery mechanisms with NO
# cross-check between them. If N-2 departments wire correctly and 2 silently
# don't, the total-count floor still passes -- those 2 departments get a full
# board row (Kanban column, "<Name> Lead" agent row, starter task) and ZERO
# working OpenClaw runtime. That is exactly the `no_specialist_runtime`
# failure class blackceo-command-center's resolveSpecialistSessionKey()
# (src/lib/task-dispatcher.ts) documents: a task assigned to that
# department's dashboard agent can never resolve a runtime session key and is
# held "routed but not dispatched" forever -- invisible until a client
# notices nothing happens for that one department.
#
# Runs AFTER 6b (workspaces seeded) and 6e (dashboard agent rows exist) so
# every department this box currently knows about gets checked. Unlike
# 6b-6f (WARN-only), this IS a hard, install-blocking gate (fail-closed) --
# a genuine per-department mismatch calls fail_install, listing exactly which
# department(s) failed. A missing/empty mission-control.db (nothing seeded
# yet) is NOT a failure -- there is nothing to reconcile.
log "INFO" "phase=6e2 department-runtime-parity: starting"
DEPT_PARITY_GUARD="$SKILL_DIR/scripts/guard-department-runtime-parity.py"
if [[ -f "$DEPT_PARITY_GUARD" ]] && command -v python3 >/dev/null 2>&1; then
  DEPT_PARITY_OUT="$(python3 "$DEPT_PARITY_GUARD" --config "$OC_ROOT/openclaw.json" --json 2>&1)"; DEPT_PARITY_RC=$?
  printf '%s\n' "$DEPT_PARITY_OUT" >> "$LOG_FILE"
  if [[ "$DEPT_PARITY_RC" -eq 0 ]]; then
    DEPT_PARITY_CHECKED=$(printf '%s' "$DEPT_PARITY_OUT" | python3 -c "import json,sys; sys.stdout.write(str(json.load(sys.stdin).get('checked',0)))" 2>/dev/null || echo "0")
    log "INFO" "phase=6e2 department-runtime-parity: PASS (${DEPT_PARITY_CHECKED} department(s) checked, all have a matching runtime)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDeptRuntimeParity = true'; fi
  else
    DEPT_PARITY_NAMES="$(printf '%s' "$DEPT_PARITY_OUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
    names = [m.get('name', '?') for m in d.get('mismatches', [])]
    sys.stdout.write(', '.join(names) if names else '<unparseable guard output -- see log>')
except Exception:
    sys.stdout.write('<unparseable guard output -- see log>')
" 2>/dev/null || echo "<unparseable guard output -- see log>")"
    DEPT_PARITY_N="$(printf '%s' "$DEPT_PARITY_OUT" | python3 -c "
import json, sys
try:
    sys.stdout.write(str(len(json.load(sys.stdin).get('mismatches', []))))
except Exception:
    sys.stdout.write('?')
" 2>/dev/null || echo "?")"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDeptRuntimeParity = false'; fi
    # A parity finding is NOT a failed refresh. On an --update-only roll the
    # pull, build and restart all succeeded; reporting that as "Command Center
    # refresh failed or rolled back" told the operator the app was broken when
    # only the runtime roster disagreed with the board. Measured on a client
    # box, where every department was reported missing because the guard could
    # not read agents.entries at all. Warn, record, and let the roll finish; a
    # FULL install still refuses, because a fresh box must not ship a board
    # whose departments have no runtime.
    if [[ "${BLOCK_B_UPDATE_ONLY:-false}" == "true" ]]; then
      log "WARN" "phase=6e2 department-runtime-parity: WARN (rc=$DEPT_PARITY_RC) -- ${DEPT_PARITY_N} department(s) with no matching runtime: $DEPT_PARITY_NAMES. The Command Center itself refreshed successfully; run materialize-dept-agents.sh to reconcile."
      echo "  ⚠ parity guard WARN: ${DEPT_PARITY_N} department(s) have a board row but no matching runtime entry (${DEPT_PARITY_NAMES}). CC refresh itself SUCCEEDED." >&2
    else
      log "ERROR" "phase=6e2 department-runtime-parity: FAIL (rc=$DEPT_PARITY_RC) -- department(s) with no matching runtime: $DEPT_PARITY_NAMES"
      fail_install "phase=6e2: department-runtime-parity guard found department(s) with a board row but NO matching OpenClaw runtime entry: ${DEPT_PARITY_NAMES} (rc=$DEPT_PARITY_RC; see $LOG_FILE for full detail; run materialize-dept-agents.sh then re-run install)"
    fi
  fi
else
  log "WARN" "phase=6e2 department-runtime-parity: $DEPT_PARITY_GUARD not found (or python3 missing) -- skipping (Skill 32 not at the version that ships this guard)"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterDeptRuntimeParity = "script-missing"'; fi
fi

# ----------------------------------------------------------------------
# PHASE 6f -- CEO Performance Board KPI rollup (kpi-rollup.json)
# ----------------------------------------------------------------------
# Wires the previously-orphaned generate-kpi-rollup.py so the CEO Performance
# Board artifact (kpi-rollup.json) is written from the client's ZHC company +
# department configs. Non-fatal: exit 1 (no company config) / 2 (no dept configs)
# are expected on minimal boxes and recorded as WARN, never a hard fail. Runs in
# BOTH full and --update-only. WARN-only + state-recorded.
log "INFO" "phase=6f kpi-rollup: starting"
KPI_ROLLUP="$SKILL_DIR/scripts/generate-kpi-rollup.py"
if [[ -f "$KPI_ROLLUP" ]] && command -v python3 >/dev/null 2>&1; then
  _kpi_rc=0
  if [[ -n "${CLIENT_SLUG:-}" ]]; then
    python3 "$KPI_ROLLUP" --company-slug "$CLIENT_SLUG" >>"$LOG_FILE" 2>&1 || _kpi_rc=$?
  else
    python3 "$KPI_ROLLUP" >>"$LOG_FILE" 2>&1 || _kpi_rc=$?
  fi
  if [[ "$_kpi_rc" -eq 0 ]]; then
    log "INFO" "phase=6f kpi-rollup: done -- kpi-rollup.json written (CEO Performance Board)"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterKpiRollupWritten = true'; fi
  else
    log "WARN" "phase=6f kpi-rollup: no ZHC company/department config to roll up yet (rc=$_kpi_rc, see $LOG_FILE) -- CEO board artifact deferred"
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterKpiRollupWritten = false'; fi
  fi
else
  log "WARN" "phase=6f kpi-rollup: $KPI_ROLLUP not found (or python3 missing) -- skipping"
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterKpiRollupWritten = "script-missing"'; fi
fi

# ----------------------------------------------------------------------
# PHASE 6g -- GHL credential preflight (operator-facing, NON-BLOCKING)
# ----------------------------------------------------------------------
# Skill 32 ingests GHL funnel/automation templates + stamps crm_platform, but it
# wires NO GHL credential (Skill 36/44 do). This preflight tells the OPERATOR
# (never the client -- WE MOVE IN SILENCE) when the GHL PIT is missing, so a CC
# whose GHL templates are discoverable-yet-unusable is never silent. Presence
# only -- the secret value is never read or printed. NEVER blocks the install
# (the board is valuable without GHL); NEVER silently no-ops.
log "INFO" "phase=6g ghl-preflight: starting"
GHL_SECRETS_ENV="$OC_ROOT/secrets/.env"
_ghl_pit=false; _ghl_loc=false
if [[ -f "$GHL_SECRETS_ENV" ]]; then
  grep -qE '^[[:space:]]*GOHIGHLEVEL_API_KEY=[^[:space:]]' "$GHL_SECRETS_ENV" 2>/dev/null && _ghl_pit=true
  grep -qE '^[[:space:]]*GOHIGHLEVEL_LOCATION_ID=[^[:space:]]' "$GHL_SECRETS_ENV" 2>/dev/null && _ghl_loc=true
fi
if [[ "$_ghl_pit" == "true" && "$_ghl_loc" == "true" ]]; then
  log "INFO" "phase=6g ghl-preflight: GOHIGHLEVEL_API_KEY (PIT) + GOHIGHLEVEL_LOCATION_ID present in secrets/.env -- department agents can act on GHL"
  [[ -f "$STATE_FILE" ]] && state_set '.commandCenterGhlCredPreflight = "present"'
else
  _ghl_missing=""
  [[ "$_ghl_pit" != "true" ]] && _ghl_missing="GOHIGHLEVEL_API_KEY (PIT)"
  [[ "$_ghl_loc" != "true" ]] && _ghl_missing="${_ghl_missing:+$_ghl_missing + }GOHIGHLEVEL_LOCATION_ID"
  log "WARN" "phase=6g ghl-preflight: MISSING $_ghl_missing in $GHL_SECRETS_ENV -- GHL funnel/automation templates are ingested but department agents CANNOT act on GHL until Skill 36 wires GOHIGHLEVEL_API_KEY (PIT) + GOHIGHLEVEL_LOCATION_ID into ~/.openclaw/secrets/.env. (Operator-only; CC + Kanban remain fully functional.)"
  # P3-2: carry the free-form missing-cred string via jq --arg, not interpolation.
  [[ -f "$STATE_FILE" ]] && state_set_arg '.commandCenterGhlCredPreflight = "missing" | .commandCenterGhlCredMissing = $val' "$_ghl_missing"
fi

# ----------------------------------------------------------------------
# PHASE 6i -- SOP V2 Library Ingestion (C2 fix: closes the CC SOP-library
# ghost)
# ----------------------------------------------------------------------
# THE GAP THIS CLOSES (finding C2): INSTALL.md has documented a "Phase 6c:
# SOP V2 Library Ingestion" step since v10.13.29 ("Agent Does This
# Automatically") but `run-full-install.sh` never actually called
# ingest-sop-library.sh -- confirmed live: `grep -c ingest-sop-library
# run-full-install.sh` == 0 before this phase existed. (Named 6i here, not
# 6c, because this file's Phase 6c is already the unrelated
# sync-departments-from-build-state step -- INSTALL.md's duplicate "Phase
# 6c" heading is renumbered to match.) Every install therefore ran on
# whatever CC's own autoSeedStarterSOPs boot-seed happened to write --
# observed live as 54 rows (30 test-dept residue + 24 stale legacy-alias
# rows) instead of the real ~2,555-row V2 library, silently starving
# dispatch_rules.sop_id matching + Triad routing. Two writers populate the
# SAME `sops` table and both are wired here: (1) ingest-sop-library.sh does
# the direct JSONL-asset upsert (its rows carry source NULL); (2) the CC
# converge(scope=sops) HTTP call runs importRoleLibrary() -- the on-disk
# departments/ role-library ingest that "never succeeded here" per the live
# evidence (rows carry source='role-library').
#
# BOTH are asserted, INDEPENDENTLY, by assert-sop-library-populated.py:
# --min-total (all rows) AND --min-role-library (source='role-library' rows).
# A single COUNT(*) conflates the two writers -- a perfect 2,555-row JSONL
# ingest with a FAILED converge yields ZERO role-library rows and sails
# through a bare count. That is precisely the live C2 shape, so it gets its
# own floor.
#
# WHY converge(scope=sops) had ALWAYS imported zero role-library rows -- the C2
# open question ("never invoked vs importRoleLibrary erroring?"), settled by a
# supervised converge against a throwaway Command Center (isolated DB + port,
# never the live board): NEITHER. It IS invoked and it does NOT error. It
# resolves its departments tree from ZERO_HUMAN_COMPANY_DIR / a ZHC company tree
# / ROLE_LIBRARY_PATH / <OPENCLAW_WORKSPACE_PATH>/departments -- and that last
# default is the DOCKER-ONLY '/data/.openclaw/workspace'. On a Mac there is no
# ZHC company tree and no /data, so the path resolves to something that does not
# exist; discoverRoleHowTos() returns [] for a missing dir WITHOUT throwing, and
# converge answers HTTP 200 {"ok":true,"sops":{"imported":0,"updated":0}} having
# written nothing. The box's real library ($OC_ROOT/workspace/departments) was
# never in its search path. cc_write_env_local (5) now PINS ROLE_LIBRARY_PATH at
# it before the board boots. Measured on the throwaway CC: 0 role-library rows
# unpinned -> 690 rows across 70 departments pinned, same DB, same code.
#
# The whole phase is FAIL-CLOSED: a failed ingest, an unparseable download
# count, a missing gate script, or ANY non-zero gate rc is a fail_install --
# never a degrade to a permissive floor. The CC boot-seed guarantees `sops`
# is non-empty by Phase 6, so every "just check it's not empty" fallback is a
# rubber stamp for the ghost. A gate that fails open is not a gate.
#
# Idempotent (both writers are upsert-only) -- safe to re-run on every
# install/resume/update, so it runs in BOTH full and --update-only mode
# (matching 6b/6c/6d/6e/6f/6g).
log "INFO" "phase=6i sop-library-ingestion: starting"
INGEST_SOP_SH="$SKILL_DIR/scripts/ingest-sop-library.sh"
ASSERT_SOP_PY="$SKILL_DIR/scripts/assert-sop-library-populated.py"

# NOTE ON THE STATE CONTRACT: .commandCenterSopLibraryIngested is a BOOLEAN.
# It was briefly a string on the skip paths ("script-missing" / "no-client-slug"),
# which is a fail-open in disguise: a non-empty string is TRUTHY, so every
# consumer doing `if (state.commandCenterSopLibraryIngested)` read a SKIPPED
# ingest as a SUCCESSFUL one -- the same "a state field actively asserts health
# it does not have" defect this whole phase exists to kill. Skips now write
# `false` and put the reason in .commandCenterSopLibrarySkipReason.
if [[ ! -f "$INGEST_SOP_SH" ]]; then
  # The ingester ships in THIS skill dir, next to this very script -- if it is
  # missing, the Skill 32 install is corrupt/partial. Fatal, exactly like the
  # missing row-count gate below: a Command Center whose SOP library was never
  # even attempted is the C2 ghost, and it must never ship with a green check.
  if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterSopLibraryIngested = false | .commandCenterSopLibrarySkipReason = "ingest-script-missing"'; fi
  fail_install "phase=6i: $INGEST_SOP_SH not found -- the SOP V2 library ingester is missing from this Skill 32 install, so the library would never be ingested and the Command Center would ship the boot-seed ghost. Re-run update-skills.sh to repair the skill dir, then re-run install."
else
  # ---- (1) direct JSONL-asset ingest -> `sops` table -------------------
  # FAIL-CLOSED. ingest-sop-library.sh runs under `set -euo pipefail` and only
  # prints its "downloaded N SOP records" line AFTER curl+gunzip both succeed.
  # So on ANY network failure / GitHub outage / rate-limit / asset removal /
  # gunzip error it aborts BEFORE that line: rc != 0 and NO count to parse.
  # The first cut of this phase then dropped --expected AND --min-total from
  # the gate below and let it fall back to its old floor of 1 -- but the CC
  # boot-seed (autoSeedStarterSOPs) has ALREADY filled `sops` by Phase 6, so
  # the table is never empty and the gate returned "healthy: 54 row(s) >= floor
  # 1" over the exact ghost it exists to catch, then stamped
  # commandCenterSopLibraryIngested=true. A gate that fails open is not a gate.
  # A failed ingest, or an ingest whose count we cannot read, means we have NO
  # trustworthy floor -- so we do not guess one, we FAIL THE INSTALL. Both
  # writers are idempotent upserts, so the operator just re-runs once the
  # asset/network is reachable again.
  #
  # NO SLUG IS NOT A SKIP. The client slug only scopes the ingester's
  # client_template_vars rows -- the SOP rows, the converge(scope=sops) role
  # import and the gates below need none. This used to be an `elif` that skipped
  # the WHOLE phase (ingest + converge + gate) whenever no slug resolved, which
  # measured live 2026-09-23 on two Mac boxes whose build state carries no
  # companySlug/clientSlug: every run logged "no CLIENT_SLUG resolved -- SKIPPING"
  # and the role library never reached the board. Fall back exactly like
  # update-skills.sh Step U6c does.
  SOP_INGEST_SLUG="${CLIENT_SLUG:-default}"
  if [[ -z "${CLIENT_SLUG:-}" ]]; then
    log "WARN" "phase=6i sop-library-ingestion: no CLIENT_SLUG resolved -- ingesting with slug 'default' (it only scopes client_template_vars; the SOP rows, converge and gates run as normal)"
  fi
  SOP_INGEST_OUT="$(bash "$INGEST_SOP_SH" "$SOP_INGEST_SLUG" 2>&1)"; SOP_INGEST_RC=$?
  printf '%s\n' "$SOP_INGEST_OUT" >> "$LOG_FILE"
  SOP_INGEST_TAIL="$(printf '%s' "$SOP_INGEST_OUT" | tail -n 3 | tr '\n' ' ')"

  if [[ "$SOP_INGEST_RC" -ne 0 ]]; then
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterSopLibraryIngested = false | .commandCenterSopConvergeStatus = "not-reached"'; fi
    fail_install "phase=6i: ingest-sop-library.sh FAILED (rc=$SOP_INGEST_RC) -- the SOP V2 library was NOT downloaded/ingested. Refusing to degrade to a not-empty floor: the CC boot-seed already populated \`sops\`, so any relaxed gate would rubber-stamp a ghost library. Fix the ingest (network/GitHub release asset/DB path), then re-run install (the ingest is an idempotent upsert). Last output: ${SOP_INGEST_TAIL} -- full log: $LOG_FILE"
  fi
  log "INFO" "phase=6i sop-library-ingestion: ingest-sop-library.sh completed (rc=0)"

  # The script's own "[sop-library] downloaded N SOP records" line is the ONLY
  # trustworthy floor for this run (never a hardcoded 2555, which would rot as
  # the library grows/shrinks across releases). No count parsed => no floor =>
  # FAIL, never a silent degrade.
  SOP_DOWNLOADED_COUNT="$(printf '%s' "$SOP_INGEST_OUT" | grep -oE 'downloaded [0-9]+ SOP records' | grep -oE '[0-9]+' | head -n1 || true)"
  # ALREADY-POPULATED SKIP (every already-rolled box). The ingester verified the
  # box holds >= its canonical population and prints "downloaded 0 SOP records
  # (skipped — already populated)". That 0 is NOT an empty asset: take the
  # canonical count it verified as this run's floor. Reading it as empty used to
  # fail_install here, BEFORE step (2), so converge(scope=sops) ->
  # importRoleLibrary() never ran on any existing box and the fleet held ZERO
  # source='role-library' rows. No canonical count parsed => stays 0 => FAIL below.
  if [[ "$SOP_DOWNLOADED_COUNT" == "0" ]] \
     && printf '%s' "$SOP_INGEST_OUT" | grep -q 'downloaded 0 SOP records (skipped'; then
    SOP_DOWNLOADED_COUNT="$(printf '%s' "$SOP_INGEST_OUT" | grep -oE '>= canonical [0-9]+' | grep -oE '[0-9]+' | head -n1 || true)"
    SOP_DOWNLOADED_COUNT="${SOP_DOWNLOADED_COUNT:-0}"
    log "INFO" "phase=6i sop-library-ingestion: ingest skipped (box already at canonical population $SOP_DOWNLOADED_COUNT) -- proceeding to converge(scope=sops)"
  fi
  if [[ -z "$SOP_DOWNLOADED_COUNT" ]]; then
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterSopLibraryIngested = false | .commandCenterSopConvergeStatus = "not-reached"'; fi
    fail_install "phase=6i: ingest-sop-library.sh exited 0 but printed NO 'downloaded N SOP records' line -- there is no trustworthy row floor for this run, and a relaxed gate would rubber-stamp the CC boot-seed ghost as a healthy library. This means the ingester changed its output contract or half-completed. See $LOG_FILE, then re-run install. Last output: ${SOP_INGEST_TAIL}"
  fi
  if [[ "$SOP_DOWNLOADED_COUNT" -lt 1 ]]; then
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterSopLibraryIngested = false | .commandCenterSopConvergeStatus = "not-reached"'; fi
    fail_install "phase=6i: ingest-sop-library.sh reported 'downloaded 0 SOP records' -- the release asset is empty or gunzip produced an empty file. The SOP V2 library would ship as a ghost. See $LOG_FILE, then re-run install."
  fi
  log "INFO" "phase=6i sop-library-ingestion: ingest reported $SOP_DOWNLOADED_COUNT SOP record(s) downloaded"

  # ---- (2) CC converge(scope=sops) -> importRoleLibrary() role rows ----
  # MC_API_TOKEN is provisioned into $DASHBOARD_DIR/.env.local by
  # cc_write_env_local (Phase 6, above) and CC is already running locally on
  # $DASHBOARD_PORT by this point in the sequence. Mirrors sync-extensions.sh's
  # existing converge call (same route, same scope contract).
  #
  # THIS GATE READS THE RESPONSE BODY, NOT THE HTTP STATUS. `curl -sf` alone is
  # the SAME fail-open class this phase exists to kill, and it was measured, not
  # theorised: a CC whose departments tree does not resolve returns
  #     HTTP 200  {"ok":true,"sops":{"imported":0,"updated":0}}
  # -- rc=0, zero rows written. The old code logged "converge succeeded
  # (role-library rows imported)" and stamped .commandCenterSopConvergeStatus=ok
  # over a library that had imported NOTHING. The CC's own C2 guard cannot save
  # us either: it 500s only when `sops` is ENTIRELY empty (activeSopCount===0),
  # and the boot-seed + step (1)'s JSONL ingest guarantee it never is.
  #
  # WRITTEN = imported + updated, and it MUST be both:
  #   * `imported` is INSERTS ONLY. This phase is idempotent and re-runs on every
  #     install/resume/--update-only, so on the 2nd+ run a PERFECTLY HEALTHY
  #     library reports imported=0, updated=912. Gating on imported>0 alone would
  #     brick every re-run. (Measured: run 1 -> {690,222}; run 2 -> {0,912}.)
  #   * `updated`-only still means the importer read the tree and refreshed rows.
  # Rows written is the honest signal; the row-count gate in step (3) is the proof.
  SOP_CONVERGE_STATUS="skipped"
  SOP_CONVERGE_WRITTEN=-1        # -1 = no trustworthy number parsed from the body
  if [[ -f "$DASHBOARD_DIR/.env.local" ]]; then
    SOP_MC_TOKEN="$(cc_env_get "$DASHBOARD_DIR/.env.local" MC_API_TOKEN)"
    # An ALLOW_INSECURE_OPEN_API (CF-Access) box legitimately has NO MC_API_TOKEN;
    # CC's checkAuth() then disables bearer auth entirely. Send the header only when
    # we actually have a token, so an insecure-posture box converges instead of
    # being failed for a token it is not supposed to have.
    SOP_CONVERGE_ARGS=(-sS -X POST "http://127.0.0.1:$DASHBOARD_PORT/api/system/converge"
                       -H "Content-Type: application/json" -d '{"scope":"sops"}' --max-time 120)
    if [[ -n "$SOP_MC_TOKEN" ]]; then
      SOP_CONVERGE_ARGS+=(-H "Authorization: Bearer $SOP_MC_TOKEN")
    fi
    # A registry without a loopback entry 403s (unverified_tenant_registration) any
    # call whose Host is 127.0.0.1 before the route runs. Send the public tenant Host
    # on the loopback socket -- same contract as verify-tenant-readiness.py.
    SOP_LOOPBACK_HOST="$(python3 -I "$SKILL_DIR/../shared-utils/cc_loopback_host.py" "$DASHBOARD_DIR/.env.local" 2>/dev/null || true)"
    if [[ -n "$SOP_LOOPBACK_HOST" ]]; then
      SOP_CONVERGE_ARGS+=(-H "Host: $SOP_LOOPBACK_HOST")
    fi
    SOP_CONVERGE_BODY="$(curl "${SOP_CONVERGE_ARGS[@]}" -w $'\n%{http_code}' 2>&1)"; SOP_CONVERGE_CURL_RC=$?
    SOP_MC_TOKEN=""; SOP_CONVERGE_ARGS=()   # scrub the token from shell memory promptly
    SOP_CONVERGE_CODE="$(printf '%s' "$SOP_CONVERGE_BODY" | tail -n1)"
    SOP_CONVERGE_JSON="$(printf '%s' "$SOP_CONVERGE_BODY" | sed '$d')"
    printf 'phase=6i converge http=%s rc=%s body=%s\n' \
      "$SOP_CONVERGE_CODE" "$SOP_CONVERGE_CURL_RC" "$SOP_CONVERGE_JSON" >> "$LOG_FILE"

    if [[ "$SOP_CONVERGE_CURL_RC" -ne 0 ]]; then
      SOP_CONVERGE_STATUS="unreachable"
      log "WARN" "phase=6i sop-library-ingestion: CC converge(scope=sops) could not be reached (curl rc=$SOP_CONVERGE_CURL_RC) -- NO role-library rows were imported by this run; the row gate below decides on evidence"
    elif [[ ! "$SOP_CONVERGE_CODE" =~ ^2 ]]; then
      # Includes CC's own C2 guard (500 on an entirely empty `sops` table).
      SOP_CONVERGE_STATUS="http-$SOP_CONVERGE_CODE"
      log "WARN" "phase=6i sop-library-ingestion: CC converge(scope=sops) returned HTTP $SOP_CONVERGE_CODE -- NO role-library rows were imported by this run; see $LOG_FILE"
    else
      # HTTP 2xx is NOT success. Parse ok + sops.imported + sops.updated. A body we
      # cannot parse, an ok:false, or a missing `sops` object all mean we have NO
      # evidence rows were written -- and no evidence is never a pass.
      SOP_CONVERGE_WRITTEN="$(printf '%s' "$SOP_CONVERGE_JSON" | python3 -c '
import json,sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.stdout.write("-1"); sys.exit(0)
if not d.get("ok") or not isinstance(d.get("sops"), dict):
    sys.stdout.write("-1"); sys.exit(0)
s = d["sops"]
try:
    sys.stdout.write(str(int(s.get("imported", 0)) + int(s.get("updated", 0))))
except Exception:
    sys.stdout.write("-1")
' 2>/dev/null || echo "-1")"
      case "$SOP_CONVERGE_WRITTEN" in ''|*[!0-9-]*) SOP_CONVERGE_WRITTEN=-1 ;; esac

      if [[ "$SOP_CONVERGE_WRITTEN" -lt 0 ]]; then
        SOP_CONVERGE_STATUS="bad-response"
        log "WARN" "phase=6i sop-library-ingestion: CC converge(scope=sops) returned HTTP $SOP_CONVERGE_CODE but the body was not a parseable {ok:true, sops:{imported,updated}} -- treating as NO rows written; see $LOG_FILE"
      elif [[ "$SOP_CONVERGE_WRITTEN" -eq 0 ]]; then
        # THE C2 GHOST, caught. 200 + ok:true + zero rows written.
        SOP_CONVERGE_STATUS="zero-imported"
        log "WARN" "phase=6i sop-library-ingestion: CC converge(scope=sops) returned ok:true but wrote ZERO role-library rows (imported+updated=0) -- the departments tree did not resolve inside the Command Center. NOTHING was imported."
      else
        SOP_CONVERGE_STATUS="ok"
        log "INFO" "phase=6i sop-library-ingestion: CC converge(scope=sops) wrote $SOP_CONVERGE_WRITTEN role-library row(s) (imported+updated)"
      fi
    fi
  else
    SOP_CONVERGE_STATUS="no-env-local"
    log "WARN" "phase=6i sop-library-ingestion: $DASHBOARD_DIR/.env.local not found -- cannot call CC converge(scope=sops); the role-library assert below decides on evidence"
  fi
  # Durably record the converge outcome BEFORE the gate runs, so the state file
  # carries the reason even when the gate then fail_install()s on it.
  state_set_arg '.commandCenterSopConvergeStatus = $val' "$SOP_CONVERGE_STATUS"

  # ---- (2b) central vectors for the rows the converge just wrote ---------
  # importRoleLibrary() writes role-library rows with NO embedding (CC #416: a
  # per-box embed bills the client's key); their vectors ship centrally in the
  # SOP-embeddings asset (role_library_embeddings, matched by exact slug). The
  # provisioning inside ingest-sop-library.sh ran BEFORE this converge, and
  # update-skills U6c2 runs before the whole CC refresh -- so without this call
  # the new role rows stay unembedded. Additive: never fails the install.
  SOP_EMBED_DIR="$SKILL_DIR/../shared-utils/sop-embed-once"
  if [[ -f "$SOP_EMBED_DIR/provision_sop_embeddings.py" ]]; then
    SOP_PROV_DB="$(python3 - "$SKILL_DIR/../shared-utils" <<'PYDB' 2>/dev/null || true
import sys
sys.path.insert(0, sys.argv[1])
from resolve_db import find_dashboard_db, is_db_found
p = find_dashboard_db()
print(p if is_db_found(p) else "")
PYDB
)"
    if [[ -n "$SOP_PROV_DB" ]]; then
      SOP_PROV_OUT="$(python3 "$SOP_EMBED_DIR/provision_sop_embeddings.py" \
          "$SOP_EMBED_DIR/SOP-EMBEDDINGS-MANIFEST.json" "$SOP_PROV_DB" 2>&1 | tail -n 1)"
      log "INFO" "phase=6i sop-library-ingestion: post-converge vectors: ${SOP_PROV_OUT:-no output}"
    fi
  fi

  # ---- (3) fail-loud row-count gate (BOTH writers, independently) -------
  # The gate script itself is now fail-closed (--min-total has no default: it
  # exits 3 rather than assume a floor). Belt AND braces: this phase must never
  # invoke it without a floor, and treats EVERY non-zero rc as a hard failure --
  # there is deliberately no "WARN + degrade" branch left for any rc, because
  # every such branch is a way for a ghost library to ship with a green check.
  if [[ ! -f "$ASSERT_SOP_PY" ]] || ! command -v python3 >/dev/null 2>&1; then
    if [[ -f "$STATE_FILE" ]]; then state_set '.commandCenterSopLibraryIngested = false'; fi
    fail_install "phase=6i: row-count gate unavailable ($ASSERT_SOP_PY missing, or python3 not on PATH) -- the SOP V2 library cannot be verified, and an unverified library is exactly the C2 ghost. Install python3 / update Skill 32 to the version shipping assert-sop-library-populated.py, then re-run install."
  fi

  # Floor scales with what THIS run's asset actually reported downloading
  # (>=1 guaranteed above). Half the downloaded count tolerates the upsert
  # errors / legacy-slug overlap the ingester itself reports, while still
  # sitting far above any boot-seed ghost (the live ghost was 54 rows vs a
  # ~1,277 floor for a 2,555-record asset).
  SOP_MIN_TOTAL=$(( SOP_DOWNLOADED_COUNT / 2 ))
  if [[ "$SOP_MIN_TOTAL" -lt 1 ]]; then SOP_MIN_TOTAL=1; fi

  # ROLE-LIBRARY FLOOR — decided on EVIDENCE, never on a guess. This is the
  # difference between "converge correctly imported nothing because this box has
  # nothing to import" and "converge silently failed" -- and a gate that cannot
  # tell them apart either bricks healthy installs or rubber-stamps ghosts.
  #
  # The discriminating fact is the on-disk role-library SOURCE: how many role
  # how-to.md files exist under a tree the CC could import from. It is decidable,
  # local, and cheap.
  #
  #   converge wrote > 0 rows                  -> floor 1 (rows landed; the DB must show them)
  #   wrote 0 BUT >=1 how-to.md on disk        -> floor 1 => HARD FAIL. We pointed the
  #                                               CC at a real library and it imported
  #                                               NOTHING. That is the C2 ghost.
  #   wrote 0 AND 0 how-to.md on disk          -> floor 0. There is genuinely nothing to
  #                                               import (and CC found no ZHC company tree
  #                                               either, or it would have written rows).
  #                                               Zero is the CORRECT answer -- do not brick
  #                                               a healthy install over an absent library.
  #   any converge we could not evaluate       -> floor 1. No evidence is never a pass.
  #
  # THE SOURCE COUNT IS A UNION, not a single dir. The floor-0 "nothing to import"
  # verdict is only honest when the box has NO role library ANYWHERE it could
  # import from. Counting how-to.md under the pinned ROLE_LIBRARY_PATH alone
  # re-opens the exact fail-open cc_write_env_local (5) promises to fail LOUDLY on:
  # a PRESERVED-but-empty/mis-pointed ROLE_LIBRARY_PATH (an operator override, or a
  # prior pin against a tree since moved/regenerated) would count 0 how-tos there,
  # drop the floor to 0, and let a REAL library under the box default ship as a
  # GHOST behind a green check. So we count BOTH the pinned dir AND the box default
  # ($OC_ROOT/workspace/departments): a real library under EITHER forces floor 1,
  # turning a mis-pointed ROLE_LIBRARY_PATH into a LOUD rc=4 (naming the key) rather
  # than a silent pass -- which is precisely what the contract promises.
  SOP_ROLE_SRC_DIR=""
  if [[ -f "$DASHBOARD_DIR/.env.local" ]]; then
    SOP_ROLE_SRC_DIR="$(cc_env_get "$DASHBOARD_DIR/.env.local" ROLE_LIBRARY_PATH)"
  fi
  SOP_ROLE_DEFAULT_DIR="$OC_ROOT/workspace/departments"
  [[ -z "$SOP_ROLE_SRC_DIR" ]] && SOP_ROLE_SRC_DIR="$SOP_ROLE_DEFAULT_DIR"
  SOP_ROLE_SRC_COUNT=0
  if [[ -d "$SOP_ROLE_SRC_DIR" ]]; then
    SOP_ROLE_SRC_COUNT="$(find -L "$SOP_ROLE_SRC_DIR" -name how-to.md -type f 2>/dev/null | wc -l | tr -d ' ')"
  fi
  SOP_ROLE_DEFAULT_COUNT=0
  if [[ "$SOP_ROLE_SRC_DIR" != "$SOP_ROLE_DEFAULT_DIR" && -d "$SOP_ROLE_DEFAULT_DIR" ]]; then
    SOP_ROLE_DEFAULT_COUNT="$(find -L "$SOP_ROLE_DEFAULT_DIR" -name how-to.md -type f 2>/dev/null | wc -l | tr -d ' ')"
    SOP_ROLE_SRC_COUNT=$(( SOP_ROLE_SRC_COUNT + SOP_ROLE_DEFAULT_COUNT ))
  fi

  SOP_MIN_ROLE_LIBRARY=1
  if [[ "$SOP_CONVERGE_STATUS" == "zero-imported" && "${SOP_ROLE_SRC_COUNT:-0}" -eq 0 ]]; then
    SOP_MIN_ROLE_LIBRARY=0
    log "WARN" "phase=6i sop-library-ingestion: no role-library source on this box (0 how-to.md under $SOP_ROLE_SRC_DIR or the box default $SOP_ROLE_DEFAULT_DIR) and the CC resolved no ZHC company tree -- zero role-library rows is the CORRECT outcome here, so the role floor is 0 for this run. The role library is NOT verified; it is recorded as absent, not as healthy."
  fi
  state_set_arg '.commandCenterSopRoleLibrarySource = $val' "$SOP_ROLE_SRC_DIR"
  state_set_arg '.commandCenterSopRoleLibraryExpected = $val' "$([[ "$SOP_MIN_ROLE_LIBRARY" -ge 1 ]] && echo true || echo false)"

  SOP_ASSERT_OUT="$(python3 "$ASSERT_SOP_PY" --json \
      --expected "$SOP_DOWNLOADED_COUNT" \
      --min-total "$SOP_MIN_TOTAL" \
      --min-role-library "$SOP_MIN_ROLE_LIBRARY" 2>&1)"; SOP_ASSERT_RC=$?
  printf '%s\n' "$SOP_ASSERT_OUT" >> "$LOG_FILE"
  SOP_TOTAL="$(printf '%s' "$SOP_ASSERT_OUT" | python3 -c "import json,sys; sys.stdout.write(str(json.load(sys.stdin).get('total',0)))" 2>/dev/null || echo "0")"
  SOP_ROLE_TOTAL="$(printf '%s' "$SOP_ASSERT_OUT" | python3 -c "import json,sys; sys.stdout.write(str(json.load(sys.stdin).get('role_library_total',0)))" 2>/dev/null || echo "0")"
  SOP_MISMATCH="$(printf '%s' "$SOP_ASSERT_OUT" | python3 -c "import json,sys; sys.stdout.write('true' if json.load(sys.stdin).get('row_count_mismatch') else 'false')" 2>/dev/null || echo "false")"
  SOP_ASSERT_REASON="$(printf '%s' "$SOP_ASSERT_OUT" | python3 -c "import json,sys; sys.stdout.write(str(json.load(sys.stdin).get('reason','')))" 2>/dev/null || echo "$SOP_ASSERT_OUT")"

  if [[ "$SOP_ASSERT_RC" -eq 0 ]]; then
    if [[ "$SOP_MIN_ROLE_LIBRARY" -eq 0 && "${SOP_ROLE_TOTAL:-0}" -eq 0 ]]; then
      # Honest by construction: this run did NOT verify a role library, it verified
      # that this box has none to import. Never log it as a healthy role library.
      log "INFO" "phase=6i sop-library-ingestion: PASS (JSONL library only) -- sops table has $SOP_TOTAL row(s) >= floor $SOP_MIN_TOTAL. ZERO role-library rows, and that is CORRECT: no role-library source exists on this box (0 how-to.md under $SOP_ROLE_SRC_DIR). Triad role routing stays unpopulated until a departments tree is built."
    else
      log "INFO" "phase=6i sop-library-ingestion: PASS -- sops table has $SOP_TOTAL row(s) incl. $SOP_ROLE_TOTAL role-library row(s) (floors: total=$SOP_MIN_TOTAL role=$SOP_MIN_ROLE_LIBRARY, converge=$SOP_CONVERGE_STATUS wrote=$SOP_CONVERGE_WRITTEN)"
    fi
    if [[ -f "$STATE_FILE" ]]; then state_set ".commandCenterSopLibraryIngested = true | .commandCenterSopLibraryTotal = $SOP_TOTAL | .commandCenterSopLibraryRoleLibraryTotal = $SOP_ROLE_TOTAL"; fi
    if [[ "$SOP_MISMATCH" == "true" ]]; then
      # fail-WARN per the C2 spec (row-count != downloaded count is NOT a
      # ghost by itself -- upsert errors / legacy overlap are expected).
      log "WARN" "phase=6i sop-library-ingestion: row-count mismatch vs downloaded count ($SOP_DOWNLOADED_COUNT) -- non-blocking, see $LOG_FILE"
    fi
  else
    # ANY non-zero rc is a hard failure: 1=GHOST (total below floor / no table),
    # 2=no mission-control.db, 3=NO FLOOR (gate invoked without --min-total --
    # unreachable from here, kept fatal so it can never regress into a rubber
    # stamp), 4=NO ROLE LIBRARY (converge/importRoleLibrary never landed a
    # single source='role-library' row: the JSONL ingest can be perfectly
    # healthy and the role library still be a ghost -- the live C2 shape).
    # C2 is P0 precisely because a fresh install silently claiming success over
    # a ghost SOP library is the bug. FAIL LOUD -- never a silent degrade.
    if [[ -f "$STATE_FILE" ]]; then state_set ".commandCenterSopLibraryIngested = false | .commandCenterSopLibraryTotal = $SOP_TOTAL | .commandCenterSopLibraryRoleLibraryTotal = $SOP_ROLE_TOTAL"; fi
    # rc=4 (NO ROLE LIBRARY) has ONE overwhelmingly likely cause, and the operator
    # should not have to rediscover it: the Command Center could not resolve the
    # departments tree, so importRoleLibrary() scanned nothing and returned 0 without
    # erroring. Name the key and the tree so the fix is mechanical.
    SOP_FAIL_HINT=""
    if [[ "$SOP_ASSERT_RC" -eq 4 && "$SOP_CONVERGE_STATUS" == "http-403" ]] && printf '%s' "${SOP_CONVERGE_JSON:-}" | grep -q 'unverified_tenant_registration'; then
      SOP_FAIL_HINT=" -- ROOT CAUSE: converge was refused (HTTP 403 unverified_tenant_registration): the loopback Host is not registered in MC_TENANT_REGISTRY_JSON, so converge never reached importRoleLibrary(). This is NOT a ROLE_LIBRARY_PATH problem. Re-run so the converge carries the public tenant Host. Do NOT run a bare pm2 restart (it can trip the cc-start.sh content-freshness guard, exit 78); load env changes with scripts/atomic-deploy.sh."
    elif [[ "$SOP_ASSERT_RC" -eq 4 ]]; then
      # Name the mis-pointed key when the box's real library is at the default but
      # ROLE_LIBRARY_PATH points elsewhere (0 how-tos under the pin, but the union
      # counted the default's) -- the fix is then to correct the pin, not to build a
      # tree that already exists.
      SOP_ROLE_DIR_HINT="the tree the CC actually read ($SOP_ROLE_SRC_DIR)"
      if [[ "$SOP_ROLE_SRC_DIR" != "$SOP_ROLE_DEFAULT_DIR" && "${SOP_ROLE_DEFAULT_COUNT:-0}" -ge 1 ]]; then
        SOP_ROLE_DIR_HINT="ROLE_LIBRARY_PATH=$SOP_ROLE_SRC_DIR (0 role how-to.md there) while the box default $SOP_ROLE_DEFAULT_DIR holds $SOP_ROLE_DEFAULT_COUNT role how-to.md -- ROLE_LIBRARY_PATH is MIS-POINTED"
      fi
      SOP_FAIL_HINT=" -- ROOT CAUSE: the CC imported NO role-library rows; $SOP_ROLE_DIR_HINT ($SOP_ROLE_SRC_COUNT role how-to.md file(s) on disk across the pinned + default trees). converge(scope=sops) resolves its departments tree from ZERO_HUMAN_COMPANY_DIR / a ZHC company tree / ROLE_LIBRARY_PATH / <OPENCLAW_WORKSPACE_PATH>/departments (whose built-in default is the DOCKER-ONLY /data/.openclaw/workspace) -- and it does NOT error when that path is missing, it silently imports nothing. Set ROLE_LIBRARY_PATH to the tree that actually holds the role how-to.md in $DASHBOARD_DIR/.env.local, reload the board with scripts/atomic-deploy.sh (not a bare pm2 restart, which can trip the cc-start.sh freshness guard) so it reloads the env, then re-run install."
    fi
    fail_install "phase=6i: SOP V2 library gate FAILED (rc=$SOP_ASSERT_RC) after ingest-sop-library.sh (downloaded=$SOP_DOWNLOADED_COUNT) + CC converge(scope=sops) (status=$SOP_CONVERGE_STATUS, rows_written=$SOP_CONVERGE_WRITTEN): ${SOP_ASSERT_REASON}${SOP_FAIL_HINT} -- the Command Center SOP library would ship as a ghost (dispatch_rules.sop_id matching + Triad routing starved). See $LOG_FILE for the ingest/converge/assert output, then re-run install."
  fi
fi

# ----------------------------------------------------------------------
# PHASE 7 — Verification (local :4000 + subdomain)
# ----------------------------------------------------------------------
log "INFO" "phase=7 verification: starting"
LOCAL_OK=0
REMOTE_OK=0

if [[ "$UPDATE_ONLY" == "true" ]]; then
  # Quick health check: the app's own health JSON decides (exit 0 = answering,
  # 1 = not answering, 2 = the check itself could not run), never a status code
  # fished out of a response with grep (CC-005). The verdict JSON is kept, not
  # discarded: its evidence names the exact address read and the HTTP status
  # answered (empty evidence on a dead port), so the log line below can name
  # both instead of a bare port.
  _cc_truth_rc=0
  _cc_truth_out="$(python3 "$SKILL_DIR/scripts/cc_truth_check.py" http --port "$DASHBOARD_PORT" --host 127.0.0.1 2>/dev/null)" || _cc_truth_rc=$?
  _cc_truth_json="$(printf '%s' "$_cc_truth_out" | tail -1)"
  case "$_cc_truth_rc" in
    0) LOCAL_OK=1
       log "INFO" "phase=7 (update-only): dashboard answering at $(cc_health_url) — $_cc_truth_json" ;;
    1) log "WARN" "phase=7 (update-only): dashboard not answering at $(cc_health_url) — $_cc_truth_json; check: pm2 logs blackceo-command-center" ;;
    *) log "WARN" "phase=7 (update-only): could not check the dashboard at $(cc_health_url) — $_cc_truth_json; run: python3 $SKILL_DIR/scripts/cc_truth_check.py http --port $DASHBOARD_PORT" ;;
  esac
else
  # Local check (Next.js dev/start server on :4000)
  _cc_truth_rc=0
  _cc_truth_out="$(python3 "$SKILL_DIR/scripts/cc_truth_check.py" http --port "$DASHBOARD_PORT" --host 127.0.0.1 2>/dev/null)" || _cc_truth_rc=$?
  _cc_truth_json="$(printf '%s' "$_cc_truth_out" | tail -1)"
  case "$_cc_truth_rc" in
    0) LOCAL_OK=1
       log "INFO" "phase=7: local dashboard answering at $(cc_health_url) — $_cc_truth_json" ;;
    1) log "WARN" "phase=7: local dashboard not answering at $(cc_health_url) — $_cc_truth_json; check pm2 logs blackceo-command-center" ;;
    *) log "WARN" "phase=7: could not check the local dashboard at $(cc_health_url) — $_cc_truth_json; run: python3 $SKILL_DIR/scripts/cc_truth_check.py http --port $DASHBOARD_PORT" ;;
  esac

  # Remote check (cloudflared tunnel subdomain). 2xx, 302 and 403 all count as
  # "answering": a 403 is a locked dashboard behind Cloudflare Access, which is
  # up, not down. INFORMATIONAL only — a 403 here (the public name behind the
  # Access/tenant gate) must never override the loopback verdict above: the
  # local read is the health decision, and both addresses are named in the log
  # so a public-name 403 is diagnosable instead of a bare status code.
  REMOTE_URL=$(state_get '.commandCenterUrl')
  if [[ -n "$REMOTE_URL" && "$REMOTE_URL" != "null" && "$REMOTE_URL" != "http://127.0.0.1:4000/" ]]; then
    REMOTE_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$REMOTE_URL" 2>/dev/null || echo "000")
    log "INFO" "phase=7: health read remote $REMOTE_URL -> $REMOTE_CODE (local $(cc_health_url) is the health decision)"
    if [[ "$REMOTE_CODE" =~ ^2 || "$REMOTE_CODE" == "302" || "$REMOTE_CODE" == "403" ]]; then
      REMOTE_OK=1
      log "INFO" "phase=7: remote dashboard responding $REMOTE_CODE at $REMOTE_URL"
    else
      log "WARN" "phase=7: remote dashboard returned $REMOTE_CODE at $REMOTE_URL — cloudflared still warming up?"
    fi
  fi
fi

if [[ -f "$STATE_FILE" ]]; then
  state_set ".commandCenterVerification = { local: ${LOCAL_OK}, remote: ${REMOTE_OK}, checkedAt: \"$(now_iso)\" }"
fi

# ----------------------------------------------------------------------
# PHASE 7z — ZERO HUMAN EXPERIENCE acceptance gate (ZHE_SEQUENCE_V1 / plan W1.2)
# ----------------------------------------------------------------------
# The single post-interview acceptance gate. After the full provisioning above
# (dept agents registered, personas section-tagged, CC board + Kanban, AGENTS.md
# stamped), prove-zhe.py asserts the WHOLE Zero Human Experience landed for THIS
# box, with a receipt. Doctrine: 23-ai-workforce-blueprint/ZERO-HUMAN-EXPERIENCE.md.
#
# An interview that did NOT complete is EXEMPT (prover passes, exit 0). A missing
# prover is a WARN (recorded, never silently green).
#
# BLOCKING BY DEFAULT (Issue #6, v17.0.11): the RED-first precondition has landed
# (apply-fleet-standards.sh stamps the persona-reflex / full-context-handoff /
# reporting / platform-facts markers into AGENTS.md), so this gate now HARD-FAILS
# the install by default when the prover reports FAIL. The default is safe for
# fresh builds because an interview that did NOT complete is EXEMPT (prover exits
# 0). An explicit ZHE_ENFORCE=0 escape hatch is retained to unblock a box while a
# genuine prover regression is triaged. A hard fail marks the install failed so the
# resume cron re-proves on the next update (auto-repair).
# zhe_conversion_pending: true while core-company-convert has not finished on this box (same test as
# update-skills.sh _oc_already_converted: core-v1 + retired marker AND receipt completed=true).
zhe_conversion_pending() {
  local _receipt="$(dirname "$STATE_FILE")/.core-company-convert.receipt.json"
  [[ "$(jq -r '(.rosterModel // "") + "/" + (.coreCompanyPhase // "")' "$STATE_FILE" 2>/dev/null)" == "core-v1/retired" \
     && "$(jq -r '.completed // empty' "$_receipt" 2>/dev/null)" == "true" ]] && return 1
  return 0
}
# zhe_only_board_fails: true when every [FAIL] line of ZHE_OUT is the Command Center board check or its
# join, the two the converter's re-head repairs (U35). Any other failing line, however shaped, is not.
zhe_only_board_fails() {
  local _names
  _names="$(printf '%s\n' "$ZHE_OUT" | sed -n 's/^ *\[FAIL\] *\([^:]*\).*/\1/p')"
  [[ -n "$_names" ]] && ! grep -qvxE 'command_center_board(_join)?' <<<"$_names"
}
log "INFO" "phase=7z zhe-gate: starting"
ZHE_PROVER=""
for _cand in \
  "$(dirname "$SKILL_DIR")/23-ai-workforce-blueprint/scripts/prove-zhe.py" \
  "$HOME/.openclaw/skills/23-ai-workforce-blueprint/scripts/prove-zhe.py" \
  "/data/.openclaw/skills/23-ai-workforce-blueprint/scripts/prove-zhe.py"; do
  if [[ -f "$_cand" ]]; then ZHE_PROVER="$_cand"; break; fi
done
if [[ -z "$ZHE_PROVER" ]]; then
  log "WARN" "phase=7z zhe-gate: prove-zhe.py not found in any skill-23 location — skipping ZHE acceptance gate"
  [[ -f "$STATE_FILE" ]] && state_set ".zheGateStatus = \"prover-missing\" | .zheGateCheckedAt = \"$(now_iso)\""
else
  ZHE_OUT="$(python3 "$ZHE_PROVER" --local "$OC_ROOT" 2>&1)"; ZHE_RC=$?
  # The install log ($LOG_FILE) always carries the FULL prover output. The roll
  # job log does not — on failure only the [FAIL]/OVERALL grep below reaches it,
  # so a prover that dies before its summary (traceback, no [FAIL] line) leaves
  # the roll log with a bare "prove-zhe rc 1" and no named check (canary
  # 2026-12-10 VPS phase 7z). The failure branch mirrors the full output.
  printf '%s\n' "$ZHE_OUT" >> "$LOG_FILE"
  if [[ "$ZHE_RC" -eq 0 ]]; then
    log "INFO" "phase=7z zhe-gate: PASS — full ZERO HUMAN EXPERIENCE landed (or box exempt)"
    [[ -f "$STATE_FILE" ]] && state_set ".zheGateStatus = \"pass\" | .zheGateCheckedAt = \"$(now_iso)\""
  else
    log "ERROR" "phase=7z zhe-gate: FAIL — a ZHE step did not land (prove-zhe rc=$ZHE_RC)"
    printf '%s\n' "$ZHE_OUT"
    printf '%s\n' "$ZHE_OUT" | grep -E '\[FAIL\]|OVERALL' | sed 's/^/  [zhe] /' || true
    [[ -f "$STATE_FILE" ]] && state_set ".zheGateStatus = \"failed\" | .zheGateRc = $ZHE_RC | .zheGateCheckedAt = \"$(now_iso)\""
    # Blocking BY DEFAULT (Issue #6): ZHE_ENFORCE unset behaves as =1. The only way
    # to reach the FINAL block with a failed ZHE gate is the explicit ZHE_ENFORCE=0
    # escape hatch — the FINAL fail-closed stamp then surfaces it as done-degraded.
    if [[ "$UPDATE_ONLY" == "true" && "${OC_CONVERT_RUNS_NEXT:-0}" == "1" ]] && { zhe_conversion_pending || zhe_only_board_fails; }; then
      # Item 45: the updater refreshes the Command Center BEFORE core-company-convert, and the
      # core heads this gate demands exist only after it. Defer ONLY for the updater (it sets
      # OC_CONVERT_RUNS_NEXT=1 and re-runs this prover right after its converter, exit 2 on FAIL).
      # U35: a converted box whose board lost its heads is the same case: failing here kept the
      # converter that re-heads the board from ever running.
      log "WARN" "phase=7z zhe-gate: DEFERRED -- box not consolidated yet, or only its board checks fail; the updater converter runs next"
      [[ -f "$STATE_FILE" ]] && state_set ".zheGateStatus = \"deferred-until-conversion\""
    elif [[ "${ZHE_ENFORCE:-1}" == "1" ]]; then
      fail_install "phase=7z: ZERO HUMAN EXPERIENCE acceptance gate failed (ZHE_ENFORCE=1 default, prove-zhe rc=$ZHE_RC)"
    else
      log "WARN" "phase=7z zhe-gate: NOT blocking install (ZHE_ENFORCE=0 escape hatch); resume cron re-proves on next update"
    fi
  fi
fi

# ----------------------------------------------------------------------
# FINAL — Mark commandCenterStatus (FAIL-CLOSED: done only when the board built)
# ----------------------------------------------------------------------
# Issue #6 fail-closed stamping: a remote-verification miss is still "done"
# (dashboard is locally up; the cron resume layer retries the tunnel). BUT a box
# whose REQUIRED board-provisioning sub-phases did not land must NOT report "done"
# — that is the "no false done" violation. Required sub-phases each record
# true | false | "script-missing":
#   6b .commandCenterWorkspacesSeeded       (empty board otherwise)
#   6c .commandCenterDepartmentsSynced      (dashboard shows stale/empty depts)
#   6d .commandCenterMdContentSynced        (agents.*_md columns stay NULL)
#   6e .commandCenterDashboardContentSeeded (Kanban renders empty columns)
# 6f (kpi rollup) is DELIBERATELY EXCLUDED: rc 1/2 is EXPECTED on minimal boxes
# (WARN-only by design), so it must never withhold "done". We also fold in a
# FAILED ZHE acceptance gate (only reachable here via the ZHE_ENFORCE=0 escape
# hatch — the default hard-fails at Phase 7z). When any required sub-phase did not
# reach true we stamp commandCenterStatus="done-degraded" (never a hard install
# fail — exit 0, board is locally up) so the resume cron revisits it: run-closeout
# step 1 only skips when status == "done", so done-degraded re-invokes
# run-full-install on the next pass (idempotent auto-repair) instead of falsely
# reporting done.
FINAL_STATUS="done"
if [[ -f "$STATE_FILE" ]]; then
  if [[ -z "$(state_get '.commandCenterUrl')" || "$(state_get '.commandCenterUrl')" == "null" ]]; then
    state_set ".commandCenterUrl = \"http://127.0.0.1:$DASHBOARD_PORT/\""
  fi
  # FAIL-CLOSED: a required sub-phase counts as degraded unless its key is
  # exactly `true` -- false, "script-missing" AND an absent key all withhold
  # "done" (tests/unit/cc-done-degraded-retry-gate.test.sh pins this). So every
  # install path must WRITE each key: the update-only path stamps
  # commandCenterBuildFresh in cc_route_update_through_canonical_path, because
  # its update.sh / atomic-deploy.sh tiers never run cc_ensure_fresh_build.
  # jq's `//` collapses false→empty, so this membership test is done in one jq
  # pass rather than via state_get.
  # --port: when the public host sits behind Cloudflare Access (302 to its login) the probe asks the Command
  # Center on this box (127.0.0.1:$DASHBOARD_PORT) with the public Host header instead of failing on the redirect.
  # --env-file: the client's own MC_* identity and token, parsed as data from the same .env.local the interview
  # calls pass, so this probe sees them whether or not this run loaded the launch environment.
  if ! "$WORKFORCE_PYTHON" "$SKILL_DIR/scripts/verify-tenant-readiness.py" "$STATE_FILE" --port "$DASHBOARD_PORT" --env-file "$DASHBOARD_DIR/.env.local" >>"$LOG_FILE" 2>&1; then
    # ponytail: one bounded reload+reprobe here covers every path that reached
    # FINAL without a token-matching restart (at-pin skip handled in phase 6;
    # tier-1/2 atomic restart merges caller env and keeps the stale token).
    # Upgrade path: fold the token into atomic-deploy's 1b'' pinning so the
    # deploy itself exports MC_API_TOKEN from .env.local like DATABASE_PATH.
    if cc_reload_live_token_from_env_local \
       && "$WORKFORCE_PYTHON" "$SKILL_DIR/scripts/verify-tenant-readiness.py" "$STATE_FILE" --port "$DASHBOARD_PORT" --env-file "$DASHBOARD_DIR/.env.local" >>"$LOG_FILE" 2>&1; then
      log "INFO" "Tenant readiness: live MC_API_TOKEN reloaded from .env.local and re-probe passed"
    else
      log "WARN" "Tenant readiness pending. Configure this client's own IDs and enrollment per TENANT-CONFIGURATION.md; recovery remains enabled."
      state_set '.commandCenterTenantReady = false'
    fi
  fi
  # C17-BEGIN (extracted verbatim by tests/unit/final-c17-cc-restamp.test.py)
  # Every roll that reaches FINAL restamps each required phase with this
  # roll's identity and timestamp, so a stamp can never again outlive the
  # roll that should have re-proven it (roll-5 Mac: Dec 10 pre-F3 stamps
  # reported degraded on Dec 11 because no roll re-ran the phases). A phase
  # that genuinely failed keeps its false/"script-missing" value here and
  # still degrades below — the stamp records WHAT this roll measured.
  _CC_ROLL_TS="$(now_iso)"
  _CC_ROLL_ID="${ONBOARDING_VERSION:-}"
  if [[ -z "$_CC_ROLL_ID" ]]; then
    _CC_ROLL_ID="$(jq -r '.info.onboardingVersion // .onboardingVersion // ""' "$STATE_FILE" 2>/dev/null || echo "")"
  fi
  if [[ -n "$_CC_ROLL_ID" ]]; then
    _CC_STAMPS_JSON="$(jq -n --arg ts "$_CC_ROLL_TS" --arg roll "$_CC_ROLL_ID" '
      { commandCenterBuildFresh:            {value: $STATE.commandCenterBuildFresh,            checkedAt: $ts, rollId: $roll},
        commandCenterWorkspacesSeeded:      {value: $STATE.commandCenterWorkspacesSeeded,      checkedAt: $ts, rollId: $roll},
        commandCenterDepartmentsSynced:     {value: $STATE.commandCenterDepartmentsSynced,     checkedAt: $ts, rollId: $roll},
        commandCenterMdContentSynced:       {value: $STATE.commandCenterMdContentSynced,       checkedAt: $ts, rollId: $roll},
        commandCenterDashboardContentSeeded:{value: $STATE.commandCenterDashboardContentSeeded,checkedAt: $ts, rollId: $roll},
        commandCenterDeptRuntimeParity:     {value: $STATE.commandCenterDeptRuntimeParity,     checkedAt: $ts, rollId: $roll},
        commandCenterTenantReady:           {value: $STATE.commandCenterTenantReady,           checkedAt: $ts, rollId: $roll} }' \
      --argjson STATE "$(cat "$STATE_FILE")" 2>/dev/null || echo "")"
    if [[ -n "$_CC_STAMPS_JSON" ]]; then
      _CC_STAMPS_PAYLOAD="$(printf '%s' "$_CC_STAMPS_JSON" | jq -c --arg ts "$_CC_ROLL_TS" --arg roll "$_CC_ROLL_ID" '{stamps:., ts:$ts, roll:$roll}' 2>/dev/null || echo "")"
      if [[ -n "$_CC_STAMPS_PAYLOAD" ]]; then
        jq --argjson payload "$_CC_STAMPS_PAYLOAD" \
          '.commandCenterStamps = $payload.stamps | .info.rollId = $payload.roll | .info.stampedAt = $payload.ts' \
          "$STATE_FILE" > "$STATE_FILE.tmp" 2>/dev/null \
          && mv "$STATE_FILE.tmp" "$STATE_FILE" || true
      fi
    fi
  fi
  # C17-END
  DEGRADED_PHASES="$(jq -r '
    [ {k:"ccBuildFresh(6)",            v:.commandCenterBuildFresh},
      {k:"workspacesSeeded(6b)",       v:.commandCenterWorkspacesSeeded},
      {k:"departmentsSynced(6c)",      v:.commandCenterDepartmentsSynced},
      {k:"mdContentSynced(6d)",        v:.commandCenterMdContentSynced},
      {k:"dashboardContentSeeded(6e)", v:.commandCenterDashboardContentSeeded},
      {k:"deptRuntimeParity(6e2)",     v:.commandCenterDeptRuntimeParity},
      {k:"tenantReadiness",             v:.commandCenterTenantReady} ]
    | map(select(.v != true) | .k) | join(", ")
  ' "$STATE_FILE" 2>/dev/null || echo "")"
  if [[ "$(state_get '.zheGateStatus')" == "failed" ]]; then
    DEGRADED_PHASES="${DEGRADED_PHASES:+$DEGRADED_PHASES, }zheGate(failed)"
  fi

  if [[ -n "$DEGRADED_PHASES" ]]; then
    FINAL_STATUS="done-degraded"
    # Operator-only surface (WE MOVE IN SILENCE — never client). The board is up but
    # incomplete; do not claim done.
    log "WARN" "FINAL: Command Center provisioning DEGRADED — withholding 'done'. Incomplete/failed required sub-phases: $DEGRADED_PHASES. Stamping commandCenterStatus=done-degraded so the resume cron revisits (dashboard is locally up on :$DASHBOARD_PORT)."
    # now_iso() is a fixed-format literal (safe to interpolate); the free-form phase
    # list is bound via --arg (state_set_arg) so it can never corrupt/inject state.
    state_set_arg ".commandCenterStatus = \"done-degraded\" | .commandCenterDegradedPhases = \$val | .commandCenterCompletedAt = \"$(now_iso)\"" "$DEGRADED_PHASES"
  else
    state_set ".commandCenterStatus = \"done\" | .commandCenterDegradedPhases = null | .commandCenterCompletedAt = \"$(now_iso)\""
    [[ "$SP_ACTIVE" == "true" ]] && state_set ".standardPlaceholder.ccProvisionedAt = \"$(now_iso)\""
  fi
fi
log "INFO" "run-full-install complete: update_only=$UPDATE_ONLY commandCenterStatus=$FINAL_STATUS local=$LOCAL_OK remote=$REMOTE_OK"
exit 0
