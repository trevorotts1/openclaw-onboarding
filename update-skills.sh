#!/usr/bin/env bash
#  PRD 2.1 -- unified repo (trevorotts1/openclaw-onboarding)
#
#  NOTE: this script REQUIRES bash (uses process substitution `< <(...)`, `[[ ]]`,
#  and bash arrays). Without the shebang above `./update-skills.sh` was executed by
#  the caller's login shell (sh/zsh on some boxes), where `< <(...)` is a syntax
#  error, forcing agents to fall back to `bash update-skills.sh`. The shebang makes
#  a direct `./update-skills.sh` invocation always run under bash. (v16.2.12)
#
#  Platform auto-detected via OPENCLAW_PLATFORM env var or presence of /data/.openclaw.
#  VPS: sources platform/vps/bootstrap.sh for container re-exec + path setup.
#  Mac: sources platform/mac/bootstrap.sh for Homebrew prereqs + path setup.
# ============================================================

# Platform detection + bootstrap (MUST run before set -euo pipefail -- VPS container
# re-exec uses conditional commands that may fail intentionally).
ONBOARDING_VERSION="v28.0.4"
_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)"
_PLATFORM_COMMON="$_SCRIPT_DIR/platform/common.sh"
_PLATFORM_COMMON_TEMP=""
if [ ! -f "$_PLATFORM_COMMON" ]; then
    _PLATFORM_COMMON_TEMP="$(mktemp)" || exit 1
    curl -fsSL "https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${ONBOARDING_VERSION}/platform/common.sh" -o "$_PLATFORM_COMMON_TEMP" || { rm -f "$_PLATFORM_COMMON_TEMP"; exit 1; }
    _PLATFORM_COMMON="$_PLATFORM_COMMON_TEMP"
fi
source "$_PLATFORM_COMMON" || exit 1
[ -z "$_PLATFORM_COMMON_TEMP" ] || rm -f "$_PLATFORM_COMMON_TEMP"
_DETECT_PLATFORM="$(oc_detect_platform)" || exit 1
if [ -n "${OPENCLAW_PLATFORM:-}" ] && [ "$OPENCLAW_PLATFORM" != "$_DETECT_PLATFORM" ]; then
    echo "OPENCLAW_PLATFORM conflicts with the actual operating system." >&2; exit 1
fi
export OPENCLAW_PLATFORM="$_DETECT_PLATFORM"

# ----------------------------------------------------------
# PRE-BOOTSTRAP SELF-SYNC GUARD
# ----------------------------------------------------------
# This must stay above the platform bootstrap. The Mac bootstrap owns the
# power-resilience check; an old checkout used to reach that check (and exit
# 78) before it had any chance to fetch the update that made routine updates
# advisory. Keeping self-sync bootstrap-independent lets an auto-syncing stale
# checkout refresh and re-exec first. No platform variables or prerequisites
# beyond git are used here.
self_sync_guard() {
  if [ "${RELEASE_REF:-main}" != "main" ]; then
    echo "  [self-sync] pinned approved release ${RELEASE_REF} — skipping origin/main self-sync (content is fetched from the pinned ref)"
    return 0
  fi
  [ "${OPENCLAW_UPDATE_SKIP_SELF_SYNC:-0}" = "1" ] && { echo "  [self-sync] skipped (OPENCLAW_UPDATE_SKIP_SELF_SYNC=1)"; return 0; }
  [ "${OPENCLAW_UPDATE_SELF_SYNCED:-0}" = "1" ] && { echo "  [self-sync] already re-exec'd from origin/main — proceeding"; return 0; }

  local src="${BASH_SOURCE[0]:-}"
  case "$src" in
    ""|bash|sh|-bash|-sh) echo "  [self-sync] running via pipe (no local checkout) — fresh by definition, skipping"; return 0 ;;
  esac
  [ -f "$src" ] || { echo "  [self-sync] script path not a regular file — skipping"; return 0; }
  command -v git >/dev/null 2>&1 || { echo "  [self-sync] git not available — skipping (cannot verify checkout currency)"; return 0; }

  local repo_root origin dirty="" behind="" local_sha remote_sha
  repo_root="$(cd "$_SCRIPT_DIR" && git rev-parse --show-toplevel 2>/dev/null || true)"
  [ -n "$repo_root" ] || { echo "  [self-sync] not a git checkout — skipping (likely a copied script)"; return 0; }
  origin="$(git -C "$repo_root" remote get-url origin 2>/dev/null || true)"
  case "$origin" in
    *trevorotts1/openclaw-onboarding*) : ;;
    *) echo "  [self-sync] checkout origin is not the onboarding repo — skipping self-sync"; return 0 ;;
  esac

  [ -n "$(git -C "$repo_root" status --porcelain 2>/dev/null)" ] && dirty=1
  # Explicit refspec: a clone whose configured refspec names only a tag leaves
  # origin/main stale on `fetch origin main` -- and this would then "sync" to it.
  git -C "$repo_root" fetch --quiet origin +refs/heads/main:refs/remotes/origin/main 2>/dev/null || echo "  [self-sync] WARN: git fetch failed — currency check may be stale"
  local_sha="$(git -C "$repo_root" rev-parse HEAD 2>/dev/null || true)"
  remote_sha="$(git -C "$repo_root" rev-parse origin/main 2>/dev/null || true)"
  [ -n "$remote_sha" ] && [ "$local_sha" != "$remote_sha" ] && behind=1

  if [ -z "$dirty" ] && [ -z "$behind" ]; then
    echo "  [self-sync] local checkout is clean and current with origin/main — proceeding"
    return 0
  fi

  if [ "${OPENCLAW_UPDATE_AUTO_SYNC:-0}" = "1" ]; then
    echo "  [self-sync] checkout is $( [ -n "$dirty" ] && printf 'DIRTY ' )$( [ -n "$behind" ] && printf 'BEHIND ' )— OPENCLAW_UPDATE_AUTO_SYNC=1: hard-syncing to origin/main"
    git -C "$repo_root" fetch origin +refs/heads/main:refs/remotes/origin/main
    git -C "$repo_root" reset --hard origin/main
    echo "  [self-sync] re-syncing complete — re-exec'ing the intended version before platform bootstrap"
    OPENCLAW_UPDATE_SELF_SYNCED=1 exec bash "$src" "${SELF_SYNC_ARGS[@]+"${SELF_SYNC_ARGS[@]}"}"
  fi

  echo "" >&2
  echo "ERROR (self-sync): refusing to wire from a $( [ -n "$dirty" ] && printf 'DIRTY ' )$( [ -n "$behind" ] && printf 'STALE/BEHIND ' )local checkout." >&2
  echo "  Checkout: $repo_root" >&2
  echo "  Local HEAD:  ${local_sha:-unknown}" >&2
  echo "  origin/main: ${remote_sha:-unknown}" >&2
  echo "" >&2
  echo "  Wiring from a stale checkout installs the OLD version. Resolve, then re-run:" >&2
  echo "    git -C \"$repo_root\" fetch origin main && git -C \"$repo_root\" reset --hard origin/main" >&2
  echo "  OR run the curl path (always fresh):" >&2
  echo "    curl -fsSL https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/update-skills.sh | bash" >&2
  echo "  OR re-run with auto-sync (destructive — discards local changes):" >&2
  echo "    OPENCLAW_UPDATE_AUTO_SYNC=1 bash \"$src\"" >&2
  exit 1
}

# Capture argv before anything capable of aborting, then self-sync before the
# platform bootstrap (including the FileVault/power-resilience check).
# >>> RELEASE-PIN BEGIN (approved immutable release identity) >>>
# One approved, immutable release identity governs the whole update path.
# Resolution order: OPENCLAW_APPROVED_RELEASE env, then the pin file's
# approved_ref. Mode: OPENCLAW_RELEASE_PIN_MODE env, then the pin file's mode,
# then "enforce" if a pin is configured, else "off" (follow latest main).
#   enforce  -> no valid pin => REFUSE with a named reason code (exit 78)
#   advisory -> no valid pin => follow main with a loud warning
#   off      -> legacy behaviour (follow main)
# A pin is a 40-hex commit id or a tag name. Branch names that move
# (main/master/HEAD/origin/*) are refused as pins.
RELEASE_REF=""
OC_RELEASE_PIN_REASON=""
_release_pin_root() {
  if [ -n "${OPENCLAW_ROOT:-}" ]; then printf '%s' "$OPENCLAW_ROOT"
  elif [ -d /data/.openclaw ]; then printf '%s' /data/.openclaw
  else printf '%s/.openclaw' "$HOME"; fi
}
_release_pin_file() {
  printf '%s' "${OPENCLAW_RELEASE_PIN_FILE:-$(_release_pin_root)/fleet-refresh/release-pin.json}"
}
_release_pin_read() {
  local f; f="$(_release_pin_file)"
  [ -f "$f" ] || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -I -c 'import json,sys
try:
    d=json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
v=d.get(sys.argv[2])
if v is None:
    sys.exit(1)
print(v)' "$f" "$1" 2>/dev/null
}
_release_pin_mode() {
  local m="${OPENCLAW_RELEASE_PIN_MODE:-}"
  [ -n "$m" ] || m="$(_release_pin_read mode 2>/dev/null || true)"
  # No mode set anywhere: enforce only when a pin was actually configured;
  # otherwise follow the latest release (main) exactly as before the gate.
  # Same rule as oc-atomic-upgrade.sh _npm_pin_mode. Defaulting to enforce
  # with no pin on any box froze every Sunday update (RELEASE_PIN_UNCONFIGURED).
  [ -n "$m" ] || { if [ -n "$(_release_pin_ref)" ]; then m="enforce"; else m="off"; fi; }
  printf '%s' "$m"
}
_release_pin_ref() {
  local r="${OPENCLAW_APPROVED_RELEASE:-}"
  [ -n "$r" ] || r="$(_release_pin_read approved_ref 2>/dev/null || true)"
  printf '%s' "$r"
}
_release_is_sha() { case "${1:-}" in ""|*[!0-9a-f]*) return 1 ;; esac; [ "${#1}" -eq 40 ]; }
_release_pin_validate() {
  local r="$1" m
  m="$(_release_pin_mode)"
  case "$m" in enforce|advisory|off) ;; *) OC_RELEASE_PIN_REASON="RELEASE_PIN_MODE_INVALID"; return 1 ;; esac
  [ -n "$r" ] || { OC_RELEASE_PIN_REASON="RELEASE_PIN_UNCONFIGURED"; return 1; }
  case "$r" in main|master|HEAD|origin/*|refs/*) OC_RELEASE_PIN_REASON="RELEASE_PIN_INVALID"; return 1 ;; esac
  case "$r" in *[!A-Za-z0-9._/-]*) OC_RELEASE_PIN_REASON="RELEASE_PIN_INVALID"; return 1 ;; esac
  return 0
}
# 0 = proceed. 78 = refuse (enforce + no usable pin). Sets RELEASE_REF.
_release_pin_require() {
  local m r
  m="$(_release_pin_mode)"; r="$(_release_pin_ref)"
  RELEASE_REF=""
  if _release_pin_validate "$r"; then RELEASE_REF="$r"; return 0; fi
  if [ "$m" = "enforce" ] || [ "$OC_RELEASE_PIN_REASON" = "RELEASE_PIN_MODE_INVALID" ]; then
    printf '%s\n' "$OC_RELEASE_PIN_REASON"
    return 78
  fi
  RELEASE_REF="main"
  if [ "$m" = "advisory" ]; then
    printf '[release-pin] %s (advisory: following moving main)\n' "$OC_RELEASE_PIN_REASON" >&2
  else
    # No pin requested at all: keep the legacy "follow latest" behaviour exactly,
    # but never silently. An unpinned run is not reproducible; say so every pass.
    printf '[release-pin] NO PIN REQUESTED (%s) -- following the MOVING default branch; this run is unpinned\n' "$OC_RELEASE_PIN_REASON" >&2
  fi
  return 0
}
_release_clone_source() {
  local dest="$1" url="${2:-https://github.com/trevorotts1/openclaw-onboarding.git}"
  if _release_is_sha "$RELEASE_REF"; then
    git clone --depth 1 "$url" "$dest" || return 1
    git -C "$dest" fetch --depth 1 origin "$RELEASE_REF" || return 1
    git -C "$dest" checkout --detach "$RELEASE_REF" || return 1
  else
    git clone --depth 1 --branch "$RELEASE_REF" "$url" "$dest" || return 1
  fi
}
# Resolve the platform bootstrap FROM THE APPROVED RELEASE and refuse to run an
# unapproved one. Sets _PLATFORM_BOOTSTRAP (path) and _PLATFORM_BOOTSTRAP_TEMP
# (non-empty only when we fetched into a temp file). Returns 0, or 78 with
# OC_RELEASE_PIN_REASON set.
#   no pin  -> legacy resolution (local bundle if present, else fetch at
#              ONBOARDING_VERSION). LOUD: that is the moving default branch.
#   pinned  -> the local bundle is used ONLY when its HEAD is provably the
#              pinned commit; otherwise the file is fetched AT THE PIN. A fetch
#              that fails REFUSES -- it never falls back to moving main.
_release_bootstrap_resolve() {
  local rel="platform/${OPENCLAW_PLATFORM}/bootstrap.sh"
  local local_file="${_SCRIPT_DIR}/${rel}" want have
  _PLATFORM_BOOTSTRAP=""
  _PLATFORM_BOOTSTRAP_TEMP=""
  if [ "$RELEASE_REF" = "main" ]; then
    printf '[release-pin] platform bootstrap: UNPINNED (legacy resolution at %s)\n' "$ONBOARDING_VERSION" >&2
    if [ -f "$local_file" ]; then _PLATFORM_BOOTSTRAP="$local_file"; return 0; fi
    _PLATFORM_BOOTSTRAP_TEMP="$(mktemp)" || { OC_RELEASE_PIN_REASON="RELEASE_BOOTSTRAP_TEMP_UNAVAILABLE"; return 78; }
    if ! curl -fsSL "https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${ONBOARDING_VERSION}/${rel}" -o "$_PLATFORM_BOOTSTRAP_TEMP" 2>/dev/null; then
      rm -f "$_PLATFORM_BOOTSTRAP_TEMP"; _PLATFORM_BOOTSTRAP_TEMP=""
      OC_RELEASE_PIN_REASON="RELEASE_BOOTSTRAP_UNAVAILABLE"; return 78
    fi
    _PLATFORM_BOOTSTRAP="$_PLATFORM_BOOTSTRAP_TEMP"
    return 0
  fi
  printf '[release-pin] platform bootstrap: pinned to %s\n' "$RELEASE_REF" >&2
  if [ -f "$local_file" ] && command -v git >/dev/null 2>&1; then
    want="$(git -C "$_SCRIPT_DIR" rev-parse --verify --quiet "${RELEASE_REF}^{commit}" 2>/dev/null || true)"
    have="$(git -C "$_SCRIPT_DIR" rev-parse --verify --quiet "HEAD^{commit}" 2>/dev/null || true)"
    if [ -n "$want" ] && [ "$want" = "$have" ]; then _PLATFORM_BOOTSTRAP="$local_file"; return 0; fi
  fi
  _PLATFORM_BOOTSTRAP_TEMP="$(mktemp)" || { OC_RELEASE_PIN_REASON="RELEASE_BOOTSTRAP_TEMP_UNAVAILABLE"; return 78; }
  if ! curl -fsSL "https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF}/${rel}" -o "$_PLATFORM_BOOTSTRAP_TEMP" 2>/dev/null; then
    rm -f "$_PLATFORM_BOOTSTRAP_TEMP"; _PLATFORM_BOOTSTRAP_TEMP=""
    OC_RELEASE_PIN_REASON="RELEASE_BOOTSTRAP_UNAVAILABLE"; return 78
  fi
  _PLATFORM_BOOTSTRAP="$_PLATFORM_BOOTSTRAP_TEMP"
  return 0
}
# <<< RELEASE-PIN END <<<

# CON-13: `update-skills.sh --check` (alias --prereqs-check) is a STANDALONE, read-only
# prerequisite inspection. It runs BEFORE the release pin, self-sync, set -u, the fleet
# gates and the update lock so a read-only check can never be swallowed by them.
# Exit 0 = present, 2 = flagged missing/too old, 1 = cannot check.
case " ${*:-} " in
  *" --check "*|*" --prereqs-check "*)
    if [ -f "$_SCRIPT_DIR/lib-onboarding-state.sh" ]; then
      # shellcheck source=/dev/null
      source "$_SCRIPT_DIR/lib-onboarding-state.sh" || true
    fi
    if command -v oc_ensure_jsonschema >/dev/null 2>&1; then
      _oc_pc_rc=0; oc_ensure_jsonschema --check || _oc_pc_rc=$?; exit "$_oc_pc_rc"
    fi
    echo "update-skills.sh --check: lib-onboarding-state.sh with oc_ensure_jsonschema was not found next to this script; prerequisites NOT checked" >&2
    exit 1 ;;
esac

# --help/-h performs no side effects; do not require a release identity to print usage.
_oc_help_only=0
for _oc_arg in "$@"; do
  case "$_oc_arg" in --help|-h) _oc_help_only=1 ;; esac
done
if [ "$_oc_help_only" -eq 1 ]; then
  RELEASE_REF="main"
else
  _release_pin_require
  _RELEASE_PIN_RC=$?
  if [ "$_RELEASE_PIN_RC" -ne 0 ]; then
    echo "update-skills.sh: REFUSED — ${OC_RELEASE_PIN_REASON}: no approved immutable release identity is configured; refusing to follow the moving default branch. Nothing was changed." >&2
    exit 78
  fi
fi

SELF_SYNC_ARGS=("$@")
self_sync_guard

# DEFECT 3 (v13.1.3) — PLATFORM unbound-variable guard.
# A stale/dirty checkout of this script (pre-fix) referenced a bare $PLATFORM in
# the stale-artifact detection block (~line 1431 of that version) that was never
# assigned; under `set -euo pipefail` (active below) the first reference aborted
# with "PLATFORM: unbound variable" and the .onboarding-version stamp never wrote.
# Initialize PLATFORM here (aliased to the canonical OPENCLAW_PLATFORM) BEFORE any
# possible use so the script is robust even if any code path references the bare
# name. The canonical variable remains OPENCLAW_PLATFORM.
PLATFORM="${PLATFORM:-$OPENCLAW_PLATFORM}"
export PLATFORM

# This is the ROUTINE-UPDATE entrypoint, not first-time provisioning. Tell the
# platform bootstrap so its power-outage pre-flight only ADVISES (never aborts)
# on a FileVault-on / no-auto-login box: a live update over an existing
# connection does not require the box to survive a power cut, so that physical-
# security posture must not block the update. install.sh (provisioning) leaves
# this unset and keeps the hard gate. Exported so it survives the self-sync
# re-exec below. (Mac power-resilience gate scoping.)
export OPENCLAW_BOOTSTRAP_MODE=update

_PLATFORM_BOOTSTRAP=""
_PLATFORM_BOOTSTRAP_TEMP=""
_oc_bstrap_rc=0
_release_bootstrap_resolve || _oc_bstrap_rc=$?
if [ "$_oc_bstrap_rc" -ne 0 ] || [ -z "$_PLATFORM_BOOTSTRAP" ]; then
    echo "update-skills.sh: REFUSED — ${OC_RELEASE_PIN_REASON:-RELEASE_BOOTSTRAP_UNAVAILABLE}: the ${OPENCLAW_PLATFORM} platform bootstrap could not be resolved from the approved release (${RELEASE_REF}). Nothing was changed." >&2
    exit 78
fi
source "$_PLATFORM_BOOTSTRAP" || exit 1
[ -z "$_PLATFORM_BOOTSTRAP_TEMP" ] || rm -f "$_PLATFORM_BOOTSTRAP_TEMP"

set -euo pipefail

# ----------------------------------------------------------
# NO BYTECODE, ANYWHERE THIS UPDATER REACHES.
#
# WHY (measured 2026-09-17, controlled reproduction on a Hostinger VPS): a
# __pycache__ directory created by a python that ran as ROOT inside the
# container cannot be removed by the node user this updater runs as, and the
# skill install loop's removal step then fails. Exporting this here covers the
# updater's own embedded python programs AND every per-skill installer it
# invokes, because they inherit this environment. The updater must never be
# the thing that lays that trap for its own next run.
#
# THIS IS NOT THE WHOLE FIX, and must not be read as one. Python run as root
# ELSEWHERE on the box -- Command Center scripts, cron jobs, an operator's own
# docker exec -- still creates root-owned bytecode this variable cannot reach.
# The write pre-flight's skill-tree removability scan is the backstop for
# those. This only stops the updater from adding to the problem.
# ----------------------------------------------------------
export PYTHONDONTWRITEBYTECODE=1


LOG_FILE="/tmp/openclaw-update-$(date +%Y%m%d-%H%M%S).log"

#=== BEGIN FLEET-STANDING-GATE-V1 ===
# ============================================================
#  FLEET STANDING GATE -- the single chokepoint for entitlement.
#
#  WHY HERE: a client box can be updated three different ways --
#    1. the Sunday `openclaw cron` job (client-facing, cron-prompt.txt)
#    2. the legacy silent shell cron (.update-restart-if-needed)
#    3. the operator's fleet-roll SSH push
#  ALL THREE ultimately execute THIS script. Gating each caller
#  separately means three patches and three chances to miss one; a
#  single early exit here covers every path at once.
#
#  FAIL OPEN -- READ THIS BEFORE CHANGING ANYTHING:
#  Only an EXPLICIT `blocked` verdict stops an update. Unreachable
#  gate, HTTP error, malformed reply, missing config, unknown box --
#  every one of those PROCEEDS with the update. The reason is
#  asymmetric blast radius: wrongly blocking freezes updates across
#  the entire fleet the moment n8n hiccups, while wrongly allowing
#  costs one update cycle for one delinquent box. Never "harden"
#  this into fail-closed.
#
#  A box that has never been provisioned with the gate env vars is
#  therefore unaffected -- this change is backward compatible and
#  inert until FLEET_STANDING_GATE_URL is seeded.
#
#  Escape hatches:
#    FLEET_STANDING_GATE_BYPASS=1   skip the gate entirely (operator)
#    FLEET_STANDING_GATE_BYPASS_ACK="<who>"  record WHO authorised that bypass
#    FLEET_STANDING_GATE_SHADOW=1   report the verdict, never block
#
#  STRICT STATES (inside a roll, or FLEET_STANDING_GATE_STRICT=1):
#  the weekly policy above is unchanged, but a roll must never skip the gate
#  silently, so the states become explicit --
#    allowed       -> proceed
#    held          -> stop as FLEET-STANDING-HELD   (deliberate, not a failure)
#    unknown/error -> stop as FLEET-STANDING-UNDETERMINED (blind HTTP error,
#                     unresolvable slug, unmatched box, unreadable reply)
#
#  NEVER prints the header secret.
# ============================================================

# ============================================================
#  WHAT "DIRTY" MEANS FOR A COMMAND CENTER CHECKOUT WE REFUSE TO TOUCH
#
#  A checkout is dirty when TRACKED files are modified or staged. Untracked
#  files are NOT dirt. `git status --porcelain` lists both, and three separate
#  Command Center gates below each spelled the test as "porcelain is non-empty"
#  -- so a box carrying ten stray `??` files (old DB safety copies, a leftover
#  script, a scratch markdown) reported state=dirty and NEVER received a
#  Command Center refresh through this updater. Measured on a client Mac: zero
#  modified tracked files, ten untracked, refresh skipped every run, while the
#  Command Center's own update.sh pulled that same tree five times the same day.
#
#  Untracked files cannot block what these gates protect against: a
#  fast-forward does not touch them, `reset --hard` does not touch them, and a
#  pull refuses only when it would overwrite one by name. The refusal for
#  genuinely modified TRACKED files stands unchanged -- uncommitted client work
#  is load-bearing.
#
#  THE CANONICAL SPELLING, used verbatim at all three gates:
#
#      git -C "$DIR" status --porcelain 2>/dev/null | grep -v '^??' || true
#
#  It is written INLINE at each gate rather than factored into a function on
#  purpose. All three gates live inside marker-delimited blocks that
#  scripts/test-updater-traps-1-and-3.sh and
#  tests/unit/content-recheck-convergence-probes.test.sh extract VERBATIM and
#  source STANDALONE; a call to a top-level helper is an undefined command
#  there, which silently evaluates to "clean" and lets the gate through. That
#  was measured, not guessed: routing them through a helper failed 13
#  assertions in one suite and 5 in the other.
#
#  tests/unit/cc-currency-untracked-is-not-dirty.test.sh is what keeps the
#  three copies honest -- it asserts each gate carries this exact rule and that
#  no gate assigns unfiltered porcelain.
#
#  `|| true` is load-bearing: grep exits 1 when nothing matches, and under
#  `set -o pipefail` that would sink the whole command substitution.
#
#  DIRTY BUT SAFE: tracked local edits only block a refresh when upstream
#  changed the SAME files. cc_dirty_overlap (below) fetches and intersects the
#  two sets; the three gates call it ONLY after their inline dirty test fires,
#  and treat an undefined helper (standalone-extracted block) as "overlap",
#  i.e. today's skip. Never stashes, resets, checks out, or cleans.
# ============================================================

# cc_dirty_overlap <repo_dir>
#   stdout: tracked files modified locally (staged or not) that ALSO differ
#           between HEAD and origin/<default>, one per line.
#   rc 0 = no overlap (a fast-forward merge keeps every local edit)
#   rc 1 = overlap (stdout names the blocking files)
#   rc 2 = cannot tell (fetch failed / origin ref missing) -- caller treats as blocked
cc_dirty_overlap() {
  local d="$1" def local_f up_f
  git -C "$d" fetch --quiet --no-tags origin 2>/dev/null || return 2
  def="$(git -C "$d" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || true)"
  def="${def#origin/}"; [ -n "$def" ] || def="main"
  git -C "$d" rev-parse --verify --quiet "origin/$def" >/dev/null 2>&1 || return 2
  local_f="$(git -C "$d" diff --name-only HEAD 2>/dev/null | sort -u)" || return 2
  up_f="$(git -C "$d" diff --name-only HEAD "origin/$def" 2>/dev/null | sort -u)" || return 2
  local ov
  ov="$(comm -12 <(printf '%s\n' "$local_f") <(printf '%s\n' "$up_f") | sed '/^$/d')"
  [ -z "$ov" ] && return 0
  printf '%s\n' "$ov"
  return 1
}

FLEET_PREFLIGHT_ENFORCE_FROM="2026-11-05"   # UTC; standing and provider checks pause the update from this day

fleet_standing_resolve_slug() {
    # 1. explicit env  2. openclaw.json env.vars  3. hostname
    if [ -n "${FLEET_STANDING_BOX_SLUG:-}" ]; then
        printf '%s' "$FLEET_STANDING_BOX_SLUG"; return 0
    fi
    local json="${OC_JSON:-}"
    if [ -n "$json" ] && [ -f "$json" ] && command -v python3 >/dev/null 2>&1; then
        local from_json
        from_json="$(python3 -c "
import json,sys
try:
    d=json.load(open(sys.argv[1]))
    print(((d.get('env') or {}).get('vars') or {}).get('FLEET_STANDING_BOX_SLUG','') or '')
except Exception:
    print('')
" "$json" 2>/dev/null || printf '')"
        if [ -n "$from_json" ]; then printf '%s' "$from_json"; return 0; fi
    fi
    hostname -s 2>/dev/null || printf ''
}

# Remove the "## Update held -- account not current" notice this gate appends on a
# `blocked` verdict, once the account is current again. Fenced by
# <!-- OPENCLAW_UPDATE_HELD_BILLING:<ts> --> … <!-- OPENCLAW_UPDATE_HELD_BILLING_END -->
# so ONLY that block is removed; every other line of AGENTS.md is preserved
# byte-for-byte, and a file with no notice is left completely untouched (no
# rewrite, no backup). Never fails the run.
fleet_standing_clear_held_notice() {
    local agents_md="${OC_CONFIG:-$HOME/.openclaw}/AGENTS.md"
    [ -f "$agents_md" ] || return 0
    grep -qF "OPENCLAW_UPDATE_HELD_BILLING" "$agents_md" 2>/dev/null || return 0
    command -v python3 >/dev/null 2>&1 || return 0
    AGENTS_MD="$agents_md" python3 - <<'PYEOF' 2>/dev/null || true
import os, re, time

p = os.environ["AGENTS_MD"]
try:
    with open(p, encoding="utf-8", errors="surrogateescape") as fh:
        original = fh.read()
except Exception:
    raise SystemExit(0)

pattern = re.compile(
    r'\n*<!--\s*OPENCLAW_UPDATE_HELD_BILLING:[^\n]*-->\n'
    r'(?:(?!<!--\s*OPENCLAW_UPDATE_HELD_BILLING_END\s*-->).*\n?)*'
    r'<!--\s*OPENCLAW_UPDATE_HELD_BILLING_END\s*-->\n?'
)
new = pattern.sub("\n", original)
if new == original:
    raise SystemExit(0)
# Only the fenced block may disappear. Anything larger is a bug -- refuse.
if len(original) - len(new) > 2000:
    raise SystemExit(0)
backup = os.path.realpath(p) + ".bak-standing-" + time.strftime("%Y%m%d-%H%M%S")
try:
    with open(backup, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(original)
    with open(p, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(new)
except Exception:
    raise SystemExit(0)
print("  [standing-gate] removed the stale 'update held -- account not current' notice from " + p)
PYEOF
    return 0
}

# PREFLIGHT-FROM-RELEASE: the roll downloads ONLY update-skills.sh, so there is no sibling
# shared-utils/ and the lookups below used to find the box's OLD installed fleet_preflight.py,
# which then blocked installing the fixed one. When no sibling copy exists and a release is
# known (RELEASE_REF / OPENCLAW_APPROVED_RELEASE), fetch the preflight and every local module
# it imports from THAT release into a private temp dir and run it from there. A failed fetch or
# check falls back to the installed copy, with a printed note. The preflight itself is untouched.
FLEET_PF_RELEASE_FILES="fleet_preflight.py embedding_health.py interview_invitation.py interview_completion.py resolve_db.py service_env.py"
FLEET_PF_RELEASE_DIR=""
fleet_preflight_release_dir() {
    [ -n "$FLEET_PF_RELEASE_DIR" ] && return 0
    [ -f "$(dirname "${BASH_SOURCE[0]:-$0}")/shared-utils/fleet_preflight.py" ] && return 1
    [ "${FLEET_PREFLIGHT_NO_RELEASE_FETCH:-0}" = "1" ] && return 1
    local _ref="${RELEASE_REF:-}"
    [ -n "$_ref" ] || _ref="${OPENCLAW_APPROVED_RELEASE:-}"
    [ -n "$_ref" ] || return 1
    if ! command -v curl >/dev/null 2>&1 || ! command -v python3 >/dev/null 2>&1; then
        echo "  [preflight] curl or python3 missing -- using the installed pre-flight copy"; return 1
    fi
    local _root _tmp _f _base
    _root="$(_release_pin_root)/fleet-preflight"
    _base="${FLEET_PREFLIGHT_RELEASE_BASE_URL:-https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding}"
    mkdir -p "$_root" 2>/dev/null && _tmp="$(mktemp -d "$_root/release-copy.XXXXXX" 2>/dev/null)" || {
        echo "  [preflight] could not make a work dir -- using the installed pre-flight copy"; return 1; }
    for _f in $FLEET_PF_RELEASE_FILES; do
        if ! curl -fsSL --max-time 20 "${_base}/${_ref}/shared-utils/${_f}" -o "$_tmp/$_f" 2>/dev/null \
           || [ ! -s "$_tmp/$_f" ] || ! python3 -I -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' "$_tmp/$_f" 2>/dev/null; then
            echo "  [preflight] could not fetch a valid ${_f} at release ${_ref} -- using the installed pre-flight copy"
            rm -rf "$_tmp"; return 1
        fi
    done
    FLEET_PF_RELEASE_DIR="$_tmp"
    echo "  [preflight] running the pre-flight from release ${_ref} (no sibling shared-utils beside this updater)"
    return 0
}
fleet_preflight_release_cleanup() {
    [ -n "$FLEET_PF_RELEASE_DIR" ] && rm -rf "$FLEET_PF_RELEASE_DIR"
    FLEET_PF_RELEASE_DIR=""
}

fleet_standing_gate() {
    if [ "${FLEET_STANDING_GATE_BYPASS:-0}" = "1" ]; then
        # Deliberate escape hatch -- never anonymous. Name who authorised it, or
        # say plainly that nobody did. The bypass is a decision, not a default.
        local _by="${FLEET_STANDING_GATE_BYPASS_ACK:-}"
        if [ -z "$_by" ]; then
            echo "  [standing-gate] BYPASSED via FLEET_STANDING_GATE_BYPASS=1 — authorisation UNATTRIBUTED (set FLEET_STANDING_GATE_BYPASS_ACK to record who authorised it)"
        else
            echo "  [standing-gate] BYPASSED via FLEET_STANDING_GATE_BYPASS=1 — authorised by: ${_by}"
        fi
        return 0
    fi

    # Inside a roll the gate must never silently skip: the roll owns the box and
    # can be told the truth. Outside a roll (the Sunday cron, a client box) the
    # documented FAIL-OPEN policy below is UNCHANGED -- see the block header.
    # The roll signal is the same one scripts/self-update.sh exports for
    # _oc_under_roll further down this file.
    _fleet_standing_strict() {
        [ "${FLEET_STANDING_GATE_STRICT:-0}" = "1" ] && return 0
        [ -n "${SELF_UPDATE_ROLL_ID:-}" ] && return 0
        case "${SELF_UPDATE_RUN_ID:-}" in ap-*) return 0 ;; esac
        return 1
    }
    # Stop with an EXPLICIT state. HELD is a legitimate verdict, never a defect;
    # UNDETERMINED means standing could not be established. Exit 0 is deliberate:
    # it is the same documented "nothing changed" shape as PAUSED-PREFLIGHT, so a
    # caller can never mistake a hold for a broken install. The state line is the
    # machine-readable contract (FLEET-STANDING-HELD / FLEET-STANDING-UNDETERMINED).
    _fleet_standing_stop() {
        echo ""
        echo "============================================================"
        echo "  FLEET-STANDING-${1}: ${2}"
        echo "  ${3}"
        echo "  Nothing on this system has been changed and everything keeps"
        echo "  running as it is. This is a deliberate stop -- NOT an installer"
        echo "  failure, and NOT a fixable fault to retry blindly."
        echo "============================================================"
        echo ""
        exit 0
    }

    local url="${FLEET_STANDING_GATE_URL:-}"
    local hdr_name="${FLEET_STANDING_GATE_HEADER:-X-Fleet-Standing-Secret}"
    local hdr_val="${FLEET_STANDING_GATE_SECRET:-}"

    if [ -z "$url" ] || [ -z "$hdr_val" ]; then
        # Gate not deployed on this box. That is a deployment fact, not an
        # unknown standing: the block header promises such boxes are inert.
        echo "  [standing-gate] not configured on this box -- proceeding (fail open)"
        return 0
    fi

    local slug; slug="$(fleet_standing_resolve_slug)"
    if [ -z "$slug" ]; then
        if _fleet_standing_strict; then
            _fleet_standing_stop "UNDETERMINED" "BOX_SLUG_UNRESOLVED" "This box's slug could not be resolved, so the gate was never even asked."
        fi
        echo "  [standing-gate] could not resolve box slug -- proceeding (fail open)"
        return 0
    fi

    local body resp code
    body="{\"boxName\":\"${slug}\",\"action\":\"update\",\"source\":\"update-skills.sh\"}"

    # Two attempts, short timeouts. Never let curl's exit code trip set -e.
    local attempt
    for attempt in 1 2; do
        resp="$(curl -s -m 15 --connect-timeout 8 \
                 -w $'\n%{http_code}' \
                 -X POST "$url" \
                 -H "Content-Type: application/json" \
                 -H "${hdr_name}: ${hdr_val}" \
                 -d "$body" 2>/dev/null || printf '\n000')"
        code="$(printf '%s' "$resp" | tail -n1)"
        [ "$code" = "200" ] && break
        [ "$attempt" = "1" ] && sleep 3
    done

    if [ "$code" != "200" ]; then
        if _fleet_standing_strict; then
            _fleet_standing_stop "UNDETERMINED" "GATE_UNREACHABLE" "The gate is configured but did not answer (HTTP ${code:-000}), so this box's standing is UNKNOWN."
        fi
        echo "  [standing-gate] gate unreachable (HTTP ${code:-000}) -- proceeding (fail open)"
        return 0
    fi

    local payload verdict
    payload="$(printf '%s' "$resp" | sed '$d')"
    # NOTE the `|| printf ''`: under `set -euo pipefail` a non-matching grep
    # exits 1, which would kill this command substitution and abort the whole
    # update -- i.e. a malformed gate reply would silently fail CLOSED across
    # the fleet. Swallowing the failure is what keeps the "unrecognised reply
    # -> proceed" branch below reachable. tests/unit/fleet-standing-gate.test.sh
    # covers this exact regression.
    verdict="$(printf '%s' "$payload" \
                | grep -o '"verdict"[[:space:]]*:[[:space:]]*"[a-z_]*"' \
                | head -n1 | sed 's/.*"\([a-z_]*\)"$/\1/' 2>/dev/null || printf '')"

    case "$verdict" in
        blocked) : ;;                                   # the only stop condition
        allowed)
            echo "  [standing-gate] account current -- proceeding"
            # A previously-blocked box carries an "## Update held -- account not
            # current" notice appended below. NOTHING ever removed it, so once the
            # account was brought current the box kept telling its agent (on every
            # single turn, AGENTS.md is re-billed) that its updates were frozen.
            # A writer owns removing what it wrote: clear it now that the gate says
            # allowed. Marker-fenced, so only this block is touched.
            fleet_standing_clear_held_notice
            return 0 ;;
        unmatched)
            # "not on the roster" / "lookup failed" is UNKNOWN standing, not good
            # standing. Inside a roll that must stop; outside a roll the legacy
            # fail-open policy is unchanged.
            if _fleet_standing_strict; then
                _fleet_standing_stop "UNDETERMINED" "GATE_VERDICT_UNMATCHED" "The gate answered 'unmatched': this box could not be found in the roster, so its standing is UNKNOWN."
            fi
            echo "  [standing-gate] verdict '${verdict}' (box not on roster or lookup failed) -- proceeding (fail open)"
            return 0 ;;
        held)
            # A HELD verdict is a DELIBERATE hold, not a defect and not a failure.
            if _fleet_standing_strict; then
                _fleet_standing_stop "HELD" "GATE_VERDICT_HELD" "The gate answered 'held' -- a deliberate hold on this box."
            fi
            echo "  [standing-gate] verdict '${verdict}' (deliberate hold) -- proceeding (fail open; legacy policy outside a roll)"
            return 0 ;;
        *)
            if _fleet_standing_strict; then
                _fleet_standing_stop "UNDETERMINED" "GATE_REPLY_UNRECOGNISED" "The gate's reply could not be understood, so this box's standing is UNKNOWN."
            fi
            echo "  [standing-gate] unrecognised reply -- proceeding (fail open)"
            return 0 ;;
    esac

    if [ "${FLEET_STANDING_GATE_SHADOW:-0}" = "1" ]; then
        echo "  [standing-gate] SHADOW MODE: would have BLOCKED this update (${slug}) -- proceeding anyway"
        return 0
    fi

    # FIRST-WEEK GRACE (FLEET-PREFLIGHT). Until FLEET_PREFLIGHT_ENFORCE_FROM (UTC) a
    # blocked verdict is warn-and-notify only: the update is NOT held. From that
    # date it holds exactly as before. One plain note per week goes to the client
    # through shared-utils/fleet_preflight.py (best effort, never fails the run).
    # The date is mirrored in that file; tests/unit/fleet-preflight.test.py pins them equal.
    local _pf_today="${FLEET_PREFLIGHT_NOW:-$(date -u +%Y-%m-%d)}"
    _pf_today="${_pf_today%%T*}"
    local _pf_py="" _pf_d
    if declare -F fleet_preflight_release_dir >/dev/null && fleet_preflight_release_dir; then _pf_py="$FLEET_PF_RELEASE_DIR/fleet_preflight.py"; fi
    [ -n "$_pf_py" ] || for _pf_d in "$(dirname "${BASH_SOURCE[0]:-$0}")/shared-utils" "${OPENCLAW_ROOT:-/nonexistent}/skills/shared-utils" \
                 "${OPENCLAW_ROOT:-/nonexistent}/fleet-refresh/onboarding/shared-utils" /data/.openclaw/skills/shared-utils \
                 "$HOME/.openclaw/skills/shared-utils"; do
        [ -f "$_pf_d/fleet_preflight.py" ] && { _pf_py="$_pf_d/fleet_preflight.py"; break; }
    done
    if [ -n "$_pf_py" ] && command -v python3 >/dev/null 2>&1; then
        python3 "$_pf_py" --phase standing --standing blocked --root "${OC_CONFIG:-}" >/dev/null 2>&1 || true
    fi
    ! declare -F fleet_preflight_release_cleanup >/dev/null || fleet_preflight_release_cleanup
    if [[ "$_pf_today" < "$FLEET_PREFLIGHT_ENFORCE_FROM" ]]; then
        echo "  [standing-gate] account not current, but this is the first-week grace (until ${FLEET_PREFLIGHT_ENFORCE_FROM}, UTC): warning only -- proceeding"
        return 0
    fi

    # ---- blocked ----
    local agents_md="${OC_CONFIG:-$HOME/.openclaw}/AGENTS.md"
    local stamp; stamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    if [ -f "$agents_md" ] && ! grep -qF "OPENCLAW_UPDATE_HELD_BILLING" "$agents_md" 2>/dev/null; then
        {
            echo ""
            echo "<!-- OPENCLAW_UPDATE_HELD_BILLING:${stamp} -->"
            echo "## Update held -- account not current"
            echo "An update was available on ${stamp} but was not applied because this"
            echo "account is not current on payments. Nothing on this system was changed;"
            echo "everything continues running as it is. The update will apply automatically"
            echo "once the account is brought up to date."
            echo "<!-- OPENCLAW_UPDATE_HELD_BILLING_END -->"
        } >> "$agents_md" 2>/dev/null || true
    fi

    echo ""
    echo "============================================================"
    echo "  Update held -- account not current on payments."
    echo ""
    echo "  Nothing on this system has been changed and everything"
    echo "  keeps running as it is. As soon as the account is up to"
    echo "  date the latest version will install on the next check."
    echo "============================================================"
    echo ""
    echo "FLEET-STANDING-HELD: ${slug}"
    echo "  (deliberate hold -- NOT an installer failure; nothing was verified because nothing was installed)"
    exit 0
}

# --help/-h performs no side effects: skip the gates so a paused box still
# documents its flags (OCT4 #10 T7 asserts --help names --onboarding-only).
if [ "${_oc_help_only:-0}" != "1" ]; then
  fleet_standing_gate
fi
#=== END FLEET-STANDING-GATE-V1 ===

#=== BEGIN FLEET-PREFLIGHT-V1 ===
# ============================================================
#  WEEKLY-UPDATE PRE-FLIGHT, after the account standing gate above and before any
#  install step: (b) provider standing, (c) free storage, (d) memory pressure.
#  The checks live in shared-utils/fleet_preflight.py (one place, one set of named
#  constants, one notice mechanism). Any enforced failure = NO install this run:
#  the run ends with the documented status PAUSED-PREFLIGHT, printed as the line
#  "FLEET-PREFLIGHT-PAUSED: <reasons>", exit 75 (EX_TEMPFAIL: nothing changed,
#  nothing broken, nothing installed, so never exit 0; callers treat 75 as "paused,
#  retry next time"). Provider standing is warn-only until
#  FLEET_PREFLIGHT_ENFORCE_FROM; storage and memory pressure are enforced now.
#  A missing helper or python3, or any internal error, PROCEEDS (fail open).
#  FLEET_PREFLIGHT_BYPASS=1 skips it (operator).
#  SCOPE (BFX-010): --onboarding-only / ONBOARDING_ONLY=1 is a repo-only run, and --only
#  "<skills>" is judged by the providers those skills use (PROVIDER_SKILLS in the helper): a
#  provider billing failure that the run cannot touch never pauses it. FLEET_PREFLIGHT_NO_NOTIFY=1
#  sends no client note.
# ============================================================
fleet_preflight_checks() {
    if [ "${FLEET_PREFLIGHT_BYPASS:-0}" = "1" ]; then
        echo "  [preflight] bypassed (FLEET_PREFLIGHT_BYPASS=1)"; return 0
    fi
    local _py="" _d _out _rc
    if declare -F fleet_preflight_release_dir >/dev/null && fleet_preflight_release_dir; then _py="$FLEET_PF_RELEASE_DIR/fleet_preflight.py"; fi
    [ -n "$_py" ] || for _d in "$(dirname "${BASH_SOURCE[0]:-$0}")/shared-utils" "${OPENCLAW_ROOT:-/nonexistent}/skills/shared-utils" \
              "${OPENCLAW_ROOT:-/nonexistent}/fleet-refresh/onboarding/shared-utils" /data/.openclaw/skills/shared-utils \
              "$HOME/.openclaw/skills/shared-utils"; do
        [ -f "$_d/fleet_preflight.py" ] && { _py="$_d/fleet_preflight.py"; break; }
    done
    if [ -z "$_py" ] || ! command -v python3 >/dev/null 2>&1; then
        echo "  [preflight] helper or python3 not available on this box -- proceeding (fail open)"; return 0
    fi
    # BFX-010 scope: a repo-only run (--onboarding-only / ONBOARDING_ONLY=1) and an --only run
    # of provider-unrelated skills skip the provider-billing gates; storage and memory still
    # apply. This block runs before main() parses its arguments, so read the saved ones here.
    local _scope="" _only="" _a _next=0
    [ "${ONBOARDING_ONLY:-0}" = "1" ] && _scope="repo-only"
    for _a in ${SELF_SYNC_ARGS[@]+"${SELF_SYNC_ARGS[@]}"}; do
        if [ "$_next" = "1" ]; then _only="$_a"; _next=0; continue; fi
        case "$_a" in
            --onboarding-only) _scope="repo-only" ;;
            --only) _next=1 ;;
            --only=*) _only="${_a#--only=}" ;;
        esac
    done
    local _scope_args=()
    [ -n "$_scope" ] && _scope_args+=(--scope "$_scope")
    [ -n "$_only" ] && _scope_args+=(--only "$_only")
    _rc=0
    _out="$(python3 "$_py" --phase checks --root "${OC_CONFIG:-}" ${_scope_args[@]+"${_scope_args[@]}"} 2>&1)" || _rc=$?
    printf '%s\n' "$_out" | sed 's/^/  /'
    ! declare -F fleet_preflight_release_cleanup >/dev/null || fleet_preflight_release_cleanup
    if [ "$_rc" = "10" ]; then
        echo ""
        echo "============================================================"
        echo "  Update paused (pre-flight check). Nothing on this system has"
        echo "  been changed and everything keeps running as it is. The"
        echo "  update installs on the next scheduled run once it clears."
        echo "============================================================"
        echo ""
        # Exit 75 (EX_TEMPFAIL), never 0: a paused run installed NOTHING, and a caller
        # that sees 0 believes the update happened. Callers read 75 as "paused, retry
        # next time" (not a failure, no client alert).
        echo "Update paused (pre-flight check): nothing was installed; it will retry on the next scheduled run."
        exit 75
    fi
    return 0
}
# Match the standing gate above: --help/-h prints usage without side effects.
if [ "${_oc_help_only:-0}" != "1" ]; then
  fleet_preflight_checks
fi

#=== BEGIN BOUNDED-CHILD-V1 ===
# ----------------------------------------------------------
#  BOUND EVERY CHILD THE ROLL CAN HANG ON -- ONE MECHANISM.
#
#  scripts/run-with-deadline.py is the repo's ONLY deadline runner; the QC gate
#  (scripts/onboarding-state.sh) already uses it for `skills-info` and
#  `qc-script`. Three children in THIS updater were previously unbounded and are
#  the per-pass time sink: the stamp-pin re-stamp, the post-copy verify.sh, and
#  the general per-skill installer (the one that actually spun). One wrapper, so
#  there is one mechanism, not three.
#
#  On timeout the helper SIGTERMs then SIGKILLs the whole process group, so the
#  child AND its descendants die. The files already copied stay installed, the
#  skill is recorded UNVERIFIED, and the roll CONTINUES. A timeout is NEVER
#  converted into a success.
#
#  rc: 0 = passed | 124 = killed at the deadline | 125 = runner could not run
#      anything else = the child's own exit status.
# ----------------------------------------------------------
oc_bounded_deadline_helper() {
  local d
  for d in "${ONBOARDING_DIR:-}" "${_SCRIPT_DIR:-}" "${OC_CONFIG:-}" "${OPENCLAW_ROOT:-}" "$HOME/.openclaw"; do
    [ -n "$d" ] || continue
    if [ -f "$d/scripts/run-with-deadline.py" ]; then printf '%s' "$d/scripts/run-with-deadline.py"; return 0; fi
    if [ -f "$d/run-with-deadline.py" ]; then printf '%s' "$d/run-with-deadline.py"; return 0; fi
  done
  return 1
}
# Clamp an override into the helper's accepted 1..3600 range, so a bad value can
# never turn into rc 125 (which would look like a failed child).
oc_bounded_seconds() {
  local v="${1:-}" d="${2:-180}"
  case "$v" in ''|*[!0-9]*) v="$d" ;; esac
  [ "$v" -ge 1 ] 2>/dev/null || v="$d"
  [ "$v" -le 3600 ] || v=3600
  printf '%s' "$v"
}
# oc_bounded_run <seconds> <kind> <command...>
# `kind` names the diagnostics subfolder (stamp-pin | verify | installer).
# The helper's --label vocabulary is fixed (skills-info|qc-script); the KIND is
# carried by the diagnostics path instead, so no second runner is needed.
oc_bounded_run() {
  local secs="$1" kind="$2" helper diag
  shift 2
  helper="$(oc_bounded_deadline_helper 2>/dev/null || true)"
  if [ -z "$helper" ] || ! command -v python3 >/dev/null 2>&1; then
    # Never pretend this is bounded. Run it exactly as before, loudly, so the
    # gap is visible in the log instead of silent.
    echo "    [bounded] WARN: deadline helper unavailable (scripts/run-with-deadline.py or python3 missing) -- this child runs UNBOUNDED; install a full bundle" >&2
    "$@"
    return $?
  fi
  diag="${OC_CONFIG:-${OPENCLAW_ROOT:-$HOME/.openclaw}}/.onboarding-qc-diagnostics/bounded/$kind"
  # --stdout: the helper keeps the child's output in private diagnostics AND
  # replays it to our stdout/stderr. Every caller already redirects that into
  # the roll log and prints its "cause (last 12 lines)" from it; without the
  # replay those cause lines were always EMPTY ("Installer cause:" then
  # nothing), which hid the real reason an installer or verify.sh failed.
  python3 "$helper" --seconds "$secs" --diagnostics "$diag" --label qc-script --stdout -- "$@"
}
#=== END BOUNDED-CHILD-V1 ===

# A numbered skill folder is the repo's only when the bundle being installed ships a folder of
# that name (or its -ARCHIVED tombstone). Anything else is the CLIENT's own (for example a
# skill the client built): it is never deleted, moved, wired, verified or stamped by this
# updater, and it is counted apart as skills_client_extra. Updater-made backup copies
# (.bak / .pre / .rollback / .orig) are not client skills and keep today's handling.
oc_skill_is_client_made() {
    local _n="${1:-}"
    [ -n "$_n" ] && [ -n "${EXTRACTED_DIR:-}" ] && [ -d "$EXTRACTED_DIR" ] || return 1
    case "$_n" in *.bak*|*.pre*|*.rollback*|*.orig*|*-ARCHIVED*) return 1 ;; esac
    [ -d "$EXTRACTED_DIR/$_n" ] && return 1
    [ -d "$EXTRACTED_DIR/$_n-ARCHIVED" ] && return 1
    return 0
}
oc_count_client_skills() {
    local _c=0 _x
    for _x in "${1:-/nonexistent}"/[0-9]*/; do
        [ -d "$_x" ] || continue
        oc_skill_is_client_made "$(basename "$_x")" && _c=$((_c + 1))
    done
    echo "$_c"
}
#=== END FLEET-PREFLIGHT-V1 ===

#=== BEGIN OPENCLAW-BACKUP-RETENTION-V1 ===
# ============================================================
#  Backup retention + disk pre-check -- ONE policy, every site.
#
#  WHY: every update/fix path on every box took a backup and NOTHING
#  ever removed one. Boxes accumulated GB-scale piles. Because a FAILED
#  backup now correctly aborts that box, a box that is tight on disk
#  fails the roll -- turning a storage problem into a roll failure.
#  These helpers close that permanently:
#    oc_backup_precheck_disk  fails LOUD and EARLY, before a byte is
#                             copied, when free space cannot hold it
#    oc_backup_prune          keeps the newest N, deletes older ones,
#                             and is only ever called AFTER a new
#                             backup has already succeeded
#
#  POLICY: keep the newest N. Default 3 = the backup this run just
#  wrote, the previous run's, and one older as safety margin. Two is
#  enough to undo one bad update; the third covers a bad update that
#  was only noticed one run later. Override per run with
#  OPENCLAW_BACKUP_KEEP (integer >= 1; anything else falls back to 3).
#
#  SAFETY RULES -- do not relax:
#    1. Prune runs AFTER a successful new backup, never before. The
#       only good backup is never deleted to make room for one that
#       then fails.
#    2. The current run's backup is never deleted, even when the keep
#       count would otherwise reach it.
#    3. Matching is against the tool's OWN literal name prefix followed
#       by a 4-digit year, one directory deep, and nothing else. A
#       prefix that is empty, shorter than 4 characters, contains a path
#       separator, or contains a glob metacharacter is REFUSED, and a
#       sibling that shares the prefix but is not timestamped is never
#       matched at all. A retention bug that deletes the wrong thing is
#       far worse than the disk it reclaims.
#    4. Every kept and every pruned entry is printed. Never silent.
#
#  This block is duplicated BYTE-FOR-BYTE into update-skills.sh, which
#  is curl-piped and so cannot source this file.
#  tests/unit/backup-retention.test.sh FAILS if the copies drift.
# ============================================================

# How many backups to keep. Never returns less than 1.
oc_backup_keep() {
  local n="${OPENCLAW_BACKUP_KEEP:-3}"
  case "$n" in
    ''|*[!0-9]*) n=3 ;;
  esac
  [ "$n" -lt 1 ] && n=1
  printf '%s' "$n"
}

# Size of a file or directory in KB. Prints 0 when it cannot be read.
oc_backup_size_kb() {
  local p="$1" kb=""
  [ -e "$p" ] || { printf '0'; return 0; }
  kb="$(du -sk "$p" 2>/dev/null | awk 'NR==1 {print $1}')"
  case "$kb" in
    ''|*[!0-9]*) kb=0 ;;
  esac
  printf '%s' "$kb"
}

# oc_backup_precheck_disk <dest_path> <needed_kb> [label]
#
# Verifies the filesystem holding <dest_path> can hold a backup of
# <needed_kb>, plus 20% headroom, plus a 10 MB floor. Walks up to the
# nearest existing parent so it works before mkdir.
#
# Returns 0 when there is room (or when free space genuinely cannot be
# read -- an unreadable df is not evidence of a full disk, so it warns
# and proceeds). Returns 1 LOUDLY, naming the path and the exact
# shortfall, when there is not.
oc_backup_precheck_disk() {
  local dest="$1" need_kb="$2" label="${3:-backup}"
  case "$need_kb" in
    ''|*[!0-9]*) need_kb=0 ;;
  esac

  local probe="$dest"
  while [ -n "$probe" ] && [ "$probe" != "/" ] && [ ! -d "$probe" ]; do
    probe="$(dirname "$probe")"
  done
  [ -d "$probe" ] || probe="/"

  local free_kb
  free_kb="$(df -Pk "$probe" 2>/dev/null | awk 'NR==2 {print $4}')"
  case "$free_kb" in
    ''|*[!0-9]*)
      echo "  [backup-precheck] WARN: cannot read free space for $probe -- proceeding with $label"
      return 0
      ;;
  esac

  # 20% headroom over the measured size, and never less than 10 MB free.
  local want_kb=$(( need_kb + need_kb / 5 + 10240 ))
  if [ "$free_kb" -lt "$want_kb" ]; then
    local short_kb=$(( want_kb - free_kb ))
    echo "" >&2
    echo "  ############################################################" >&2
    echo "  ## BACKUP ABORTED -- NOT ENOUGH FREE DISK" >&2
    echo "  ##   what      : $label" >&2
    echo "  ##   target    : $dest" >&2
    echo "  ##   filesystem: $probe" >&2
    echo "  ##   need      : ${want_kb} KB (${need_kb} KB of data + 20% headroom + 10 MB floor)" >&2
    echo "  ##   free      : ${free_kb} KB" >&2
    echo "  ##   short by  : ${short_kb} KB" >&2
    echo "  ## Refusing to start a backup that would die halfway and" >&2
    echo "  ## leave a corrupt archive. Free space on $probe, then re-run." >&2
    echo "  ############################################################" >&2
    echo "" >&2
    return 1
  fi

  echo "  [backup-precheck] OK: $label needs ~${want_kb} KB, ${free_kb} KB free on $probe"
  return 0
}

# oc_backup_prune <parent_dir> <literal_name_prefix> [current_backup_path]
#
# Keeps the newest N entries in <parent_dir> whose basename is
# <literal_name_prefix> followed immediately by a 4-digit year, deletes
# the rest, and prints every decision. Newest is decided by reverse
# lexical sort of the name, which is exactly newest-first for the
# YYYYmmdd-HHMMSS / YYYY-mm-dd-HHMMSS / YYYYmmddTHHMMSSZ stamps every
# caller here embeds. Requiring the year means an untimestamped sibling
# that happens to share the prefix is never matched and never counted.
#
# CALL THIS ONLY AFTER THE NEW BACKUP SUCCEEDED.
#
# Returns 1 without deleting anything if the prefix is not safely specific.
oc_backup_prune() {
  local parent="$1" prefix="$2" current="${3:-}"

  [ -d "$parent" ] || return 0

  case "$prefix" in
    ''|.|..)          echo "  [backup-prune] REFUSING: empty or dot prefix" >&2; return 1 ;;
    */*)              echo "  [backup-prune] REFUSING: prefix contains a path separator: $prefix" >&2; return 1 ;;
    *'*'*|*'?'*|*'['*|*']'*)
                      echo "  [backup-prune] REFUSING: prefix contains a glob metacharacter: $prefix" >&2; return 1 ;;
  esac
  if [ "${#prefix}" -lt 4 ]; then
    echo "  [backup-prune] REFUSING: prefix too short to be specific: $prefix" >&2
    return 1
  fi

  local keep_n current_base=""
  keep_n="$(oc_backup_keep)"
  [ -n "$current" ] && current_base="$(basename "$current")"

  local seen=0 pruned=0 entry base
  while IFS= read -r entry; do
    [ -n "$entry" ] || continue
    base="$(basename "$entry")"
    seen=$(( seen + 1 ))

    if [ "$seen" -le "$keep_n" ]; then
      echo "  [backup-prune] KEEP  ($seen/$keep_n): $entry"
      continue
    fi
    if [ -n "$current_base" ] && [ "$base" = "$current_base" ]; then
      echo "  [backup-prune] KEEP  (current run -- never pruned): $entry"
      continue
    fi
    if rm -rf -- "$entry" 2>/dev/null; then
      pruned=$(( pruned + 1 ))
      echo "  [backup-prune] PRUNE: $entry"
    else
      echo "  [backup-prune] WARN: could not remove $entry" >&2
    fi
  done <<EOF
$(find "$parent" -mindepth 1 -maxdepth 1 -name "${prefix}[0-9][0-9][0-9][0-9]*" 2>/dev/null | LC_ALL=C sort -r)
EOF

  echo "  [backup-prune] $parent/${prefix}<timestamp>* -- kept $(( seen - pruned )), pruned $pruned (keep=$keep_n)"
  return 0
}
#=== END OPENCLAW-BACKUP-RETENTION-V1 ===

# ----------------------------------------------------------
# Update-result notification — OPERATOR-ROUTED, NEVER the client chat.
# ----------------------------------------------------------
# SILENT-OPERATOR-CRON RULE (chore/silent-operator-crons): a skill-UPDATE result
# is INTERNAL maintenance traffic. The agent-facing push is the UPDATE PENDING
# flag written into AGENTS.md (write_update_pending_flag) — the agent picks it
# up on its next session and surfaces an owner-facing summary itself, on its own
# terms. The Terminal backup block (printed unconditionally below) covers the
# human running the updater by hand.
#
# The OLD form sent the raw "update applied / partial" result via
# `message send --target allowFrom[0]`, which on most boxes is the CLIENT's own
# chat (and on operator-first boxes, blindly the operator). Either way it
# AUTO-PUSHED internal update chatter to a chat. Per OPERATOR-MAINTENANCE.md
# (FIX 2 / v12.4.0): maintenance notifications use the OPERATOR session key /
# operator escalation chat — NEVER the client default — and NO-OP when no
# operator escalation chat is configured (no hardcoded default chat).
#
# Resolution: env.vars.OPERATOR_ESCALATION_CHAT_ID (written by
# configure-operator-telegram.sh) → operator account/session. If unset, we
# LOG-ONLY (no send) rather than fall back to any owner/allowFrom chat.
TELEGRAM_LAST_RESULT=""

# BIG FLEET ROLL 2026-10 (open item 10): under a roll the roll's WATCHER fixes a broken
# box and Rescue Rangers is not involved, yet OPERATOR_ESCALATION_CHAT_ID can be the
# Rescue Rangers group, so this note would wake a paid agent. scripts/self-update.sh
# exports SELF_UPDATE_ROLL_ID and SELF_UPDATE_RUN_ID (ap-*) to everything it runs; when
# either is set the note is HELD, never sent.
_oc_under_roll() {
  [ -n "${SELF_UPDATE_ROLL_ID:-}" ] && return 0
  case "${SELF_UPDATE_RUN_ID:-}" in ap-*) return 0 ;; esac
  return 1
}

send_telegram_progress() {
  local message="$1"
  local OCJSON="$HOME/.openclaw/openclaw.json"
  [ -d "/data/.openclaw" ] && OCJSON="/data/.openclaw/openclaw.json"
  local OPERATOR_CHAT=""
  TELEGRAM_LAST_RESULT="skipped"

  # Under a roll: send NOTHING to any chat. Write the note where self-update.sh
  # surfaces it (the status file's error_tail / stuck_reason) and to the log, so the
  # watcher sees it instead.
  if _oc_under_roll; then
    local _held="${SELF_UPDATE_ESCALATION_FILE:-}"
    if [ -n "$_held" ]; then
      ( umask 077; printf '%s\n' "$message" > "$_held" ) 2>/dev/null || _held=""
    fi
    {
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] update-result notification HELD under roll ${SELF_UPDATE_ROLL_ID:-$SELF_UPDATE_RUN_ID} -- NOT sent to the operator escalation chat or any other chat; the roll watcher reads it from the status file${_held:+ ($_held)}:"
      printf '%s\n' "$message"
    } >> "$LOG_FILE" 2>&1
    TELEGRAM_LAST_RESULT="held-for-roll-watcher"
    return 0
  fi

  if ! command -v openclaw >/dev/null 2>&1; then
    TELEGRAM_LAST_RESULT="no-openclaw-cli"
    return 0
  fi

  # Resolve the OPERATOR escalation chat only — never the client default chat.
  if [ -f "$OCJSON" ] && command -v python3 >/dev/null 2>&1; then
    OPERATOR_CHAT=$(OC_JSON="$OCJSON" python3 - <<'PYEOF' 2>/dev/null
import json, os
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
except Exception:
    cfg = {}
env = (cfg.get("env", {}) or {}).get("vars", {}) or {}
for k in ("OPERATOR_ESCALATION_CHAT_ID", "OPERATOR_HELP_CHAT_ID"):
    v = str(env.get(k, "") or "").strip()
    if v:
        print(v); raise SystemExit(0)
print("")
PYEOF
)
  fi

  if [ -z "$OPERATOR_CHAT" ]; then
    # No operator escalation chat configured → LOG-ONLY (the AGENTS.md UPDATE
    # PENDING flag + the Terminal backup block already cover the agent + human).
    # We deliberately do NOT fall back to allowFrom[0] / the client chat.
    {
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] update-result notification (operator escalation chat not configured — LOG-ONLY, NOT sent to any client chat):"
      printf '%s\n' "$message"
    } >> "$LOG_FILE" 2>&1
    TELEGRAM_LAST_RESULT="logged-no-operator-chat"
    return 0
  fi

  # Send on the OPERATOR session key, reply out the operator account — mirrors
  # the OPERATOR-MAINTENANCE.md operator-drive contract.
  if openclaw message send \
      --channel telegram \
      --account operator \
      --session-key agent:main:operator \
      --target "$OPERATOR_CHAT" \
      --message "$message" >> "$LOG_FILE" 2>&1; then
    TELEGRAM_LAST_RESULT="sent-operator:$OPERATOR_CHAT"
  else
    # Operator send failed (e.g. operator account has no token yet). Do NOT fall
    # back to the client chat — LOG-ONLY.
    {
      echo "[$(date '+%Y-%m-%d %H:%M:%S')] update-result operator send FAILED (operator account likely missing token) — LOG-ONLY, NOT routed to any client chat:"
      printf '%s\n' "$message"
    } >> "$LOG_FILE" 2>&1
    TELEGRAM_LAST_RESULT="failed-operator:see-$LOG_FILE"
  fi
}

# ----------------------------------------------------------
# WORKSPACE RESOLVER -- ONE implementation, LOUD, never guesses (v21.3.1)
# ----------------------------------------------------------
# WHY THIS EXISTS (a live AGENTS.md was clobbered by the old shape):
# three call sites each resolved the agent workspace as
#     command -v obs_resolve_workspace >/dev/null && ws="$(obs_resolve_workspace)"
#     [ -z "$ws" ] && ws=<HARDCODED GUESS>
# obs_resolve_workspace is only defined if scripts/onboarding-state.sh was
# present in the pulled bundle and got SOURCED (it is sourced CONDITIONALLY).
# When that file was absent the call produced an empty string and each site
# SILENTLY substituted a DIFFERENT hardcoded path -- one site chose
# <oc-root>/workspace, another preferred $HOME/clawd. On a box whose
# openclaw.json names a workspace, BOTH guesses can be wrong, and the write
# lands on a file nobody intended. Guessing a path IS the defect.
#
# CONTRACT:
#   * Sets OC_WS_RESOLVED (path) and OC_WS_SOURCE (how it was resolved).
#   * ANNOUNCES the chosen path AND the reason it was chosen on EVERY call,
#     BEFORE the caller writes anything.
#   * Returns 1 -- with an exact statement of what could not be resolved -- when
#     the workspace cannot be determined by the intended means. There is NO
#     hardcoded last-resort guess. Callers MUST treat a non-zero return as
#     fatal and write NOTHING.
#
# RESOLUTION ORDER (identical to obs_resolve_workspace / install.sh Step 10):
#   1. obs_resolve_workspace, when the shim really did define it
#   2. THIS box's openclaw.json -> agents.entries.main.workspace   (NEW schema)
#   3. THIS box's openclaw.json -> agents.list[id=main].workspace  (LEGACY schema)
#   4. THIS box's openclaw.json -> agents.defaults.workspace
#   5. the canonical <oc-root>/workspace default -- ONLY when a readable,
#      parseable openclaw.json exists and simply declares no workspace at all
#      (that is the documented default, not a guess) -- still announced, with
#      its reason, on every run.
#
# ⚠️ WHY STEP 2 EXISTS AND WHY IT COMES FIRST. The schema migration renames
# `agents.list` (array) to `agents.entries` (object keyed by agent id). Before
# this resolver understood `entries`, a migrated box fell straight through to
# `agents.defaults.workspace` — so on any box that declared its workspace ONLY
# inside the legacy array, the migration silently RELOCATED the resolved
# workspace. That path is CANON_DIR, the symlink TARGET for the box's shared
# AGENTS.md / TOOLS.md / USER.md, so the effect would have been to re-point
# those files: a loud crash-loop traded for a silent outage. Reading the new
# shape FIRST makes this function return the SAME answer either side of a
# migration, which is exactly the invariant scripts/oc-atomic-upgrade.sh
# asserts before it will commit one. Keep the two reads in this order.
# ----------------------------------------------------------
oc_resolve_workspace_announced() {
  local _ctx="${1:-workspace}"
  OC_WS_RESOLVED=""
  OC_WS_SOURCE=""

  # K3: retarget a resolved workspace under a GIVEN box root when it escapes
  # the bound root (mac3: copied config named live clawd). Prints the retargeted
  # path or nothing; caller decides. Inlined: this function is extracted verbatim
  # by tests, so it must stay self-contained.
  _oc_ws_pin_retarget() {
    local _p="${1%/}" _r="${2:-}" _given="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
    _given="${_given%/}"
    [ -n "$_given" ] || { printf '%s' "$_p"; return 0; }
    local _bound="$_given"
    case "$_given" in */.openclaw) _bound="${_given%/.openclaw}" ;; esac
    case "$_p" in "$_given"|"$_given"/*) printf '%s' "$_p"; return 0 ;; esac
    local _home_c _bound_c _ws_c
    _home_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" || _home_c="$HOME"
    _bound_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_bound" 2>/dev/null)" || _bound_c="$_bound"
    _ws_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_p" 2>/dev/null)" || _ws_c="$_p"
    case "$_ws_c" in
      "$_bound_c"|"$_bound_c"/*)
        [ "$_bound_c" = "$_home_c" ] && { printf '%s' "$_p"; return 0; }
        ;;
    esac
    local _base _cand _best="" _bs=-1 _s _tail=""
    _base="$(basename "$_p")"
    case "$_p" in */departments/*) _tail="departments/${_p##*/departments/}" ;; esac
    for _cand in "$_given/$_base" "$_bound/$_base" "$_given/workspace" "$_bound/.openclaw/workspace"; do
      [ -d "$_cand" ] || continue
      _s=0; [ -f "$_cand/AGENTS.md" ] && _s=1
      if [ "$_s" -gt "$_bs" ]; then _best="$_cand"; _bs="$_s"; fi
    done
    if [ -n "$_tail" ]; then
      for _cand in "$_given/$_tail" "$_bound/$_tail" "$_given/clawd/$_tail" "$_bound/clawd/$_tail"; do
        [ -d "$_cand" ] || continue
        _s=0; [ -f "$_cand/AGENTS.md" ] && _s=1
        if [ "$_s" -gt "$_bs" ]; then _best="$_cand"; _bs="$_s"; fi
      done
    fi
    [ -n "$_best" ] || return 1
    printf '%s' "$_best"
  }

  # K3: honour a GIVEN box root for the config read too — the pinned copy's
  # openclaw.json, never $HOME/.openclaw/openclaw.json (the live config).
  local _ws_given="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  local _ws_ocroot
  if [ -n "$_ws_given" ]; then
    case "$_ws_given" in */.openclaw) _ws_ocroot="${_ws_given%/}" ;; *) _ws_ocroot="$_ws_given" ;; esac
    # A given root that is itself the config dir (ends .openclaw) already
    # points at the root; a copy root (no .openclaw suffix) may nest the
    # config under <root>/.openclaw/openclaw.json — platform/common.sh and
    # the shim both treat the given root as the .openclaw dir itself, so
    # only fall back when the direct file is absent.
    if [ ! -f "$_ws_ocroot/openclaw.json" ] && [ -f "$_ws_ocroot/.openclaw/openclaw.json" ]; then
      _ws_ocroot="$_ws_ocroot/.openclaw"
    fi
  else
    _ws_ocroot="$HOME/.openclaw"
    [ -d "/data/.openclaw" ] && _ws_ocroot="/data/.openclaw"
  fi
  local _ws_ocjson="$_ws_ocroot/openclaw.json"

  # (1) the intended resolver, when the conditionally-sourced shim defined it.
  local _ws_have_resolver="no"
  if command -v obs_resolve_workspace >/dev/null 2>&1; then
    _ws_have_resolver="yes"
    # Guarded: a non-zero must not abort the updater under `set -euo pipefail`.
    OC_WS_RESOLVED="$(obs_resolve_workspace 2>/dev/null || true)"
    [ -n "$OC_WS_RESOLVED" ] && OC_WS_SOURCE="obs_resolve_workspace() from the onboarding-state.sh shim"
  fi

  # (2)+(3)+(4) read THIS box's own config directly. This is the SAME intended
  # means (the config), not a guess -- so it is a legitimate fallback, and it is
  # announced below with the reason the primary resolver was unavailable.
  # Reads BOTH schema shapes, new one first, so the answer is invariant across a
  # migration (see the RESOLUTION ORDER note above).
  if [ -z "$OC_WS_RESOLVED" ] && [ -f "$_ws_ocjson" ] && command -v python3 >/dev/null 2>&1; then
    OC_WS_RESOLVED="$(OC_JSON="$_ws_ocjson" python3 - <<'PYEOF' 2>/dev/null || true
import json, os
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
    agents = cfg.get("agents") or {}
    if not isinstance(agents, dict):
        agents = {}
    ws = None
    # (2) NEW schema: agents.entries is a dict keyed by agent id.
    entries = agents.get("entries")
    if isinstance(entries, dict):
        main = entries.get("main")
        if isinstance(main, dict) and main.get("workspace"):
            ws = main["workspace"]
    # (3) LEGACY schema: agents.list is an array whose entries carry their own id.
    if not ws:
        for ag in (agents.get("list") or []):
            if isinstance(ag, dict) and ag.get("id") == "main" and ag.get("workspace"):
                ws = ag["workspace"]
                break
    # (4) the shared default.
    if not ws:
        defaults = agents.get("defaults") or {}
        if isinstance(defaults, dict):
            ws = defaults.get("workspace")
    if ws:
        print(os.path.expanduser(ws))
except Exception:
    pass
PYEOF
)"
    if [ -n "$OC_WS_RESOLVED" ]; then
      OC_WS_SOURCE="this box's own openclaw.json ($_ws_ocjson) -- FALLBACK USED because obs_resolve_workspace() is NOT defined (scripts/onboarding-state.sh was not sourced: absent from this bundle)"
    fi
  fi

  # (5) config is readable+parseable but declares no workspace anywhere.
  if [ -z "$OC_WS_RESOLVED" ] && [ -f "$_ws_ocjson" ] && [ -r "$_ws_ocjson" ] \
     && command -v python3 >/dev/null 2>&1 \
     && OC_JSON="$_ws_ocjson" python3 -c 'import json,os; json.load(open(os.environ["OC_JSON"]))' 2>/dev/null; then
    OC_WS_RESOLVED="$_ws_ocroot/workspace"
    OC_WS_SOURCE="canonical default -- FALLBACK USED because $_ws_ocjson parses but declares NO agents.entries.main.workspace, NO agents.list[id=main].workspace and NO agents.defaults.workspace"
  fi

  # K3 pin containment: a resolved path outside the bound root retargets to
  # its copy equivalent under the pin, or the step refuses loudly. Unpinned:
  # _oc_ws_pin_retarget prints the path unchanged.
  if [ -n "$OC_WS_RESOLVED" ]; then
    local _ws_before="$_ws_ocroot"
    _ws_before="$OC_WS_RESOLVED"
    local _ws_retargeted=""
    _ws_retargeted="$(_oc_ws_pin_retarget "$OC_WS_RESOLVED" "$_ws_given" 2>/dev/null)" || _ws_retargeted=""
    if [ -z "$_ws_retargeted" ]; then
      echo "  ✗ WORKSPACE UNRESOLVED -- refusing to write ($_ctx): pinned workspace $OC_WS_RESOLVED is outside the bound home with no copy equivalent under ${_ws_given:-<none>}; step skipped loudly (K3 pin containment)." >&2
      OC_WS_RESOLVED=""
    elif [ "$_ws_retargeted" != "$OC_WS_RESOLVED" ]; then
      echo "  [workspace] pinned workspace retarget: $OC_WS_RESOLVED -> $_ws_retargeted (box root pin $_ws_given; bound home differs from HOME $HOME)"
      OC_WS_RESOLVED="$_ws_retargeted"
      OC_WS_SOURCE="${OC_WS_SOURCE:+$OC_WS_SOURCE; }K3 pin retarget under given box root"
    fi
    unset _ws_before _ws_retargeted
  fi

  if [ -z "$OC_WS_RESOLVED" ]; then
    local _ws_why_resolver _ws_why_json _ws_why_py
    if [ "$_ws_have_resolver" = "yes" ]; then
      _ws_why_resolver="DEFINED but returned an empty path"
    else
      _ws_why_resolver="NOT DEFINED -- scripts/onboarding-state.sh was not sourced (missing from the pulled bundle)"
    fi
    if [ ! -f "$_ws_ocjson" ]; then
      _ws_why_json="ABSENT"
    elif [ ! -r "$_ws_ocjson" ]; then
      _ws_why_json="present but NOT READABLE"
    else
      _ws_why_json="present but did NOT parse as JSON"
    fi
    if command -v python3 >/dev/null 2>&1; then _ws_why_py="present"; else _ws_why_py="ABSENT"; fi
    {
      echo "  ✗ WORKSPACE UNRESOLVED -- refusing to write ($_ctx)."
      echo "    Could not determine the agent workspace by ANY intended means:"
      echo "      - obs_resolve_workspace(): $_ws_why_resolver"
      echo "      - config file $_ws_ocjson: $_ws_why_json"
      echo "      - python3: $_ws_why_py"
      echo "    NOT falling back to a hardcoded path. A silent guess is exactly what"
      echo "    overwrote a live AGENTS.md. Restore the bundle/config and re-run."
    } >&2
    return 1
  fi

  echo "  [workspace] $_ctx -> $OC_WS_RESOLVED"
  echo "  [workspace] resolved via: $OC_WS_SOURCE"
  return 0
}

# ----------------------------------------------------------
# Size of a file in BYTES, without reading it. (v21.3.2)
# ----------------------------------------------------------
# WHY NOT `wc -c < "$f"`: that redirect needs READ permission. On a file the
# updater may write but may not read, the redirect fails, and under
# `set -euo pipefail` the failure aborted the whole run at the size probe --
# BEFORE the AGENTS.md guards below could report anything. The file survived by
# luck rather than by design, and the operator saw a bare "Permission denied"
# with no explanation. `stat` needs only the directory entry, so an unreadable
# file still reports its true size and the shrink guard keeps working.
# Prints 0 when the file is absent or the size cannot be read. Never fails.
# Handles both stat flavours: -f is the Mac form, -c the VPS form.
oc_file_size_bytes() {
  local _p="${1:-}" _sz=""
  [ -n "$_p" ] && [ -e "$_p" ] || { echo 0; return 0; }
  # -L FOLLOWS the link. Without it stat reports the size of the link itself
  # (the length of the path it stores), so on the shared-AGENTS.md setup every
  # size would come back as a constant ~100 bytes and the shrink check below
  # could never fire -- dead exactly where the file matters most.
  #
  # The VPS form is tried FIRST and every answer is checked to be a plain
  # integer. Both details matter. The Mac form given to the VPS stat prints a
  # whole FILE SYSTEM report on stdout and THEN exits non-zero, so a chain that
  # trusted exit status alone glued that report onto the real number and the
  # result parsed as 0 -- a size guard that silently read zero on every VPS box.
  # The VPS form given to the Mac stat is rejected outright with nothing usable
  # on stdout, so this order falls through cleanly in the other direction.
  _sz="$(stat -L -c '%s' "$_p" 2>/dev/null | head -1 || true)"
  case "$_sz" in '' | *[!0-9]*) _sz="" ;; esac
  if [ -z "$_sz" ]; then
    _sz="$(stat -L -f '%z' "$_p" 2>/dev/null | head -1 || true)"
    case "$_sz" in '' | *[!0-9]*) _sz="" ;; esac
  fi
  [ -n "$_sz" ] || _sz=0
  echo "$_sz"
  return 0
}

# ----------------------------------------------------------
# WRITE PRE-FLIGHT: prove every path this updater must write is writable BY
# THIS USER, before any content step runs.
# ----------------------------------------------------------
# THE DEFECT THIS KILLS (measured 2026-09-17, nine Hostinger VPS boxes). Inside
# each openclaw container, /data/.openclaw/workspace/AGENTS.md was root:root
# 0644 while /data/.openclaw and /data/.openclaw/workspace are node:node 0700
# and the updater runs as uid 1000 (node). AGENTS.md was therefore READABLE and
# NOT WRITABLE, so every read-side gate passed, the content gate PASSED, and
# then the CORE_UPDATES merge, hundreds of lines into an embedded python
# program, opened AGENTS.md for append and died with
#   PermissionError: [Errno 13] Permission denied: .../workspace/AGENTS.md
# The run exited 1 halfway through, the version stamp was WITHHELD, and the
# operator got a python traceback buried in the middle of a very long log with
# a green content gate printed above it. Nine boxes sat STALE.
#
# The analogous root-owned $OC_ROOT/scripts directory was already handled by
# deliver_canonical_scripts_tree. This closes the same class for the workspace
# content files, which is where it actually bit.
#
# HOW IT PROVES A NEGATIVE. A permission claim made from `-w` alone is a claim,
# not a fact: it is wrong under ACLs, read-only mounts and container user
# mapping. Every verdict here comes from a REAL WRITE ATTEMPT that changes no
# content: an existing file is opened for APPEND and given zero bytes, a
# directory gets a probe file created and immediately removed.
#
# WHAT IT DOES per path: probe, then try to self-heal (chmod u+w when we
# already own it, chown to the runtime owner when we are root), then, if it
# still cannot write, print ONE actionable PERMISSION BLOCK line naming the
# owner, the user and the exact remedy, and exit 1 BEFORE any content is
# touched, so the failure is the FIRST thing in the log rather than a traceback
# in the middle of it.
#
# SCOPE NOTE, DELIBERATE: $OC_ROOT/scripts, $OC_ROOT/config and
# $OC_ROOT/onboarding are REPORTED but NOT hard-blocked.
# deliver_canonical_scripts_tree already DEGRADES on those (return 2) so an
# ownership quirk cannot withhold the version stamp. Hard-failing them here
# would silently reverse that decision. The workspace content files have no
# such degrade path: an unwritable AGENTS.md aborts the run either way, so
# blocking early is strictly better than crashing late.
# ----------------------------------------------------------

# >>> WRITE-PREFLIGHT-BEGIN  (extracted verbatim by tests/unit/updater-write-preflight-permission-block.test.sh)
# owner as "user:group" for a path, both stat flavours (VPS form first, then
# the Mac form), validated so the BSD stat filesystem report can never be
# mistaken for an answer. Prints "unknown" rather than failing. Never aborts.
_ocwp_owner() {
  local _p="${1:-}" _o=""
  { [ -n "$_p" ] && [ -e "$_p" ]; } || { printf '%s' "unknown"; return 0; }
  _o="$(stat -L -c '%U:%G' "$_p" 2>/dev/null | head -1 || true)"
  case "$_o" in '' | *' '* | *"$(printf '\t')"*) _o="" ;; *:*) : ;; *) _o="" ;; esac
  if [ -z "$_o" ]; then
    _o="$(stat -L -f '%Su:%Sg' "$_p" 2>/dev/null | head -1 || true)"
    case "$_o" in '' | *' '* | *"$(printf '\t')"*) _o="" ;; *:*) : ;; *) _o="" ;; esac
  fi
  [ -n "$_o" ] || _o="unknown"
  printf '%s' "$_o"
  return 0
}

# numeric owner uid for a path, or empty when it cannot be read. Never aborts.
_ocwp_owner_uid() {
  local _p="${1:-}" _u=""
  { [ -n "$_p" ] && [ -e "$_p" ]; } || { printf '%s' ""; return 0; }
  _u="$(stat -L -c '%u' "$_p" 2>/dev/null | head -1 || true)"
  case "$_u" in '' | *[!0-9]*) _u="" ;; esac
  if [ -z "$_u" ]; then
    _u="$(stat -L -f '%u' "$_p" 2>/dev/null | head -1 || true)"
    case "$_u" in '' | *[!0-9]*) _u="" ;; esac
  fi
  printf '%s' "$_u"
  return 0
}

# REAL write probe. Returns 0 when this user can actually write the path.
# Non-destructive by construction: `: >> file` opens for append and writes
# nothing (it does NOT truncate, which `>` would), and the directory probe
# removes its own file. A path that does not exist yet defers to its parent,
# because that is what the updater will have to create it in.
_ocwp_can_write() {
  local _p="${1:-}" _probe="" _parent=""
  [ -n "$_p" ] || return 0
  if [ -d "$_p" ]; then
    _probe="$_p/.oc-write-preflight.$$"
    if ( : > "$_probe" ) 2>/dev/null; then
      rm -f "$_probe" 2>/dev/null || true
      return 0
    fi
    return 1
  fi
  if [ -e "$_p" ]; then
    if ( : >> "$_p" ) 2>/dev/null; then
      return 0
    fi
    return 1
  fi
  _parent="$(dirname "$_p")"
  # Parent absent too: a later `mkdir -p` owns that case, and judging it here
  # would be a guess. UNDETERMINED is reported as "not blocked".
  [ -d "$_parent" ] || return 0
  _ocwp_can_write "$_parent"
}

# Check one path. $2 is "hard" (blocks the run) or "soft" (reported only).
# Returns 1 ONLY for a hard path that is still unwritable after self-heal.
_ocwp_check_one() {
  local _p="${1:-}" _mode="${2:-hard}"
  local _owner _owner_uid _fixed=0 _label="PERMISSION BLOCK"
  # Every shared value is read through a default. This whole function exists to
  # stop the run aborting on a permission problem; it must not become the thing
  # that aborts it, and under `set -u` a single unset name would do exactly
  # that. Its caller always sets these, so the defaults are belt, not braces.
  local _me="${_OCWP_ME:-$(id -un 2>/dev/null || printf '%s' unknown)}"
  local _me_uid="${_OCWP_ME_UID:-none}"
  local _run_owner="${_OCWP_RUN_OWNER:-node:node}"
  local _container="${_OCWP_CONTAINER:-<container>}"
  [ -n "$_p" ] || return 0
  if _ocwp_can_write "$_p"; then
    return 0
  fi
  _owner="$(_ocwp_owner "$_p")"
  _owner_uid="$(_ocwp_owner_uid "$_p")"

  # SELF-HEAL, in the only two shapes that can honestly work.
  if [ -n "$_owner_uid" ] && [ "$_owner_uid" = "$_me_uid" ]; then
    # We own it; only the write bit is missing.
    chmod u+w "$_p" 2>/dev/null || true
    if _ocwp_can_write "$_p"; then _fixed=1; fi
  elif [ "$_me_uid" = "0" ]; then
    # Running as root on a bare box: take ownership back to the runtime user.
    chown "$_run_owner" "$_p" 2>/dev/null || true
    chmod u+w "$_p" 2>/dev/null || true
    if _ocwp_can_write "$_p"; then _fixed=1; fi
  fi
  if [ "$_fixed" = "1" ]; then
    echo "  FIXED: $_p ownership (was $_owner, now writable by $_me)"
    return 0
  fi

  [ "$_mode" = "soft" ] && _label="PERMISSION DEFERRED"
  echo "  $_label: $_p is owned by $_owner but the updater runs as $_me; on a Docker box run: docker exec $_container chown $_run_owner $_p" >&2
  if [ "$_mode" = "soft" ]; then
    echo "    (advisory only: this path has a degrade path and does NOT block the run or the version stamp)" >&2
    return 0
  fi
  echo "    (already inside the container: chown $_run_owner $_p)" >&2
  return 1
}

# ----------------------------------------------------------
# GUARDED TREE REMOVAL. Added 2026-09-17 after a controlled reproduction on a
# Hostinger VPS.
#
# THE DEFECT. The skill install loop removed the old copy of each skill with a
# bare `rm -rf "$SKILLS_DIR/$SKILL_NAME"`. This script runs under
# `set -euo pipefail`. When ONE path in that tree cannot be unlinked, rm
# deletes everything else it can, THEN returns 1, and `set -e` exits the whole
# updater on the spot with no message of any kind. On the measured box python
# had run as root inside the container and left root:root __pycache__
# directories under skills/23-ai-workforce-blueprint/scripts/ and
# skills/shared-utils/. The run died mid-loop, skill 23 was left holding 3 of
# its 1934 files, no version stamp was written, and the log carried no error
# text at all. A gutted skill is strictly worse than an untouched one.
#
# MECHANISM, stated precisely, because the obvious reading is wrong: on POSIX
# the permission to unlink a file comes from write+execute on its PARENT
# DIRECTORY. The file's own owner and mode are irrelevant. A root-owned .pyc
# is therefore not itself the blocker; the root-owned __pycache__ DIRECTORY
# holding it is. So the scan below probes DIRECTORIES, using the same REAL
# write attempt the write pre-flight uses (create a probe file, remove it),
# never `-w` and never ownership alone. Ownership is read only because it is
# what the operator's chown remedy has to name.
#
# THE RULE: scan the tree BEFORE removing anything. A tree that cannot be
# fully removed is refused whole and untouched, with one actionable line. It
# is never half-deleted first.
# ----------------------------------------------------------

# How many blocked paths one report names before it summarises the rest.
_OCWP_REPORT_CAP=10

# Scan a tree for directories whose contents this user cannot unlink.
# Sets _OCWP_BLOCKED_LIST (newline separated, capped at _OCWP_REPORT_CAP) and
# _OCWP_BLOCKED_COUNT (the true total, uncapped).
# Returns 0 when the whole tree is removable, 1 when it is not.
# Never aborts: this function exists to PREVENT an abort, so it must not
# become one. Paths containing a newline are not representable here and are
# out of scope; no skill tree in this repo has ever contained one.
#
# PYTHON BYTECODE CACHES ARE SELF-HEALED, NOT BLOCKS (2026-09-29, a Hostinger
# box whose pm2 ran as root: its Command Center ran python skills as root and
# every update after that refused on root-owned __pycache__). An unremovable
# __pycache__ directory is counted in _OCWP_BYTECODE_LIST / _OCWP_BYTECODE_COUNT
# instead. The removal then deletes everything around it and leaves the cache
# in place: python checks each .pyc against its source's mtime and size and
# never imports a .pyc whose source is gone, so a stale cache is inert. The
# node user cannot chown or delete a root-owned directory, so leaving it is
# the only self-heal that does not need root.
_ocwp_scan_removable() {
  local _dir="${1:-}" _d="" _uid=""
  _OCWP_BLOCKED_LIST=""
  _OCWP_BLOCKED_COUNT=0
  _OCWP_BYTECODE_LIST=""
  _OCWP_BYTECODE_COUNT=0
  { [ -n "$_dir" ] && [ -d "$_dir" ]; } || return 0
  # uid 0 bypasses every DAC check and can unlink regardless of owner, so an
  # ownership mismatch is NOT a block for root. Reporting one would refuse a
  # run that would in fact have succeeded, and a false negative is still a lie.
  _uid="$(id -u 2>/dev/null || printf '%s' "")"
  if [ "$_uid" = "0" ]; then
    return 0
  fi
  while IFS= read -r _d; do
    [ -n "$_d" ] || continue
    if ! _ocwp_can_write "$_d"; then
      case "$_d" in
        */__pycache__ | */__pycache__/*)
          _OCWP_BYTECODE_COUNT=$((_OCWP_BYTECODE_COUNT + 1))
          _OCWP_BYTECODE_LIST="${_OCWP_BYTECODE_LIST}${_d}
"
          continue ;;
      esac
      _OCWP_BLOCKED_COUNT=$((_OCWP_BLOCKED_COUNT + 1))
      if [ "$_OCWP_BLOCKED_COUNT" -le "$_OCWP_REPORT_CAP" ]; then
        _OCWP_BLOCKED_LIST="${_OCWP_BLOCKED_LIST}${_d}
"
      fi
    fi
  done <<EOF
$(find "$_dir" -type d 2>/dev/null || true)
EOF
  [ "$_OCWP_BLOCKED_COUNT" -eq 0 ]
}

# ONE actionable line, in exactly the shape _ocwp_check_one prints, for a TREE
# rather than a single file. The remedy is recursive because what is blocked is
# a directory whose contents cannot be unlinked, and chowning the named
# directory alone would leave its siblings blocked on the next run.
# $1 = the blocked path to name. $2 = the tree root the remedy must repair.
_ocwp_print_tree_block() {
  local _p="${1:-}" _root="${2:-}" _owner="" _me="" _run_owner="" _container=""
  [ -n "$_root" ] || _root="$_p"
  _owner="$(_ocwp_owner "$_p")"
  _me="${_OCWP_ME:-$(id -un 2>/dev/null || printf '%s' unknown)}"
  _run_owner="${_OCWP_RUN_OWNER:-node:node}"
  _container="${_OCWP_CONTAINER:-<container>}"
  echo "  PERMISSION BLOCK: $_p is owned by $_owner but the updater runs as $_me; on a Docker box run: docker exec $_container chown -R $_run_owner $_root" >&2
  echo "    (already inside the container: chown -R $_run_owner $_root)" >&2
  return 0
}

# Name the blocked paths beyond the first, which the PERMISSION BLOCK line
# already named. Plain indented lines, deliberately NOT more PERMISSION BLOCK
# lines: the operator gets exactly ONE line to act on per refusal, which is the
# whole point of the format PR 1187 established.
_ocwp_print_blocked_rest() {
  local _first="${1:-}" _d=""
  while IFS= read -r _d; do
    [ -n "$_d" ] || continue
    if [ "$_d" != "$_first" ]; then
      echo "    also not removable: $_d" >&2
    fi
  done <<EOF
$_OCWP_BLOCKED_LIST
EOF
  if [ "${_OCWP_BLOCKED_COUNT:-0}" -gt "$_OCWP_REPORT_CAP" ]; then
    echo "    ... and $((_OCWP_BLOCKED_COUNT - _OCWP_REPORT_CAP)) more (report capped at $_OCWP_REPORT_CAP)" >&2
  fi
  return 0
}

# Remove a tree this updater is about to replace, or REFUSE THE RUN.
# $1 = directory. $2 = human label used in the message.
# This never returns non-zero: it either removed the tree or exited 1 loudly.
oc_remove_tree_guarded() {
  local _dir="${1:-}" _what="${2:-tree}" _first=""
  [ -n "$_dir" ] || return 0
  [ -e "$_dir" ] || return 0

  # PRE-SCAN. Nothing is deleted until the whole tree is proven removable, so
  # a blocked tree is refused INTACT rather than gutted and then reported.
  if ! _ocwp_scan_removable "$_dir"; then
    _first="$(printf '%s' "$_OCWP_BLOCKED_LIST" | head -1)"
    [ -n "$_first" ] || _first="$_dir"
    echo "" >&2
    _ocwp_print_tree_block "$_first" "$_dir"
    _ocwp_print_blocked_rest "$_first"
    {
      echo "  UPDATE REFUSED BEFORE ANYTHING WAS DELETED."
      echo "  The $_what at $_dir is INTACT: every file it had is still there."
      echo "  Removing it would have deleted everything removable and then"
      echo "  failed, leaving a gutted $_what with no version stamp and, before"
      echo "  this guard existed, no error text at all. Fix the ownership named"
      echo "  above and re-run."
      echo ""
    } >&2
    exit 1
  fi

  if rm -rf "$_dir" 2>/dev/null; then
    return 0
  fi

  # What rm could not delete is only python bytecode caches this user cannot
  # remove, plus the directories that hold them. Self-healed: the copy that
  # follows merges into that skeleton (see _ocwp_scan_removable).
  if [ "${_OCWP_BYTECODE_COUNT:-0}" -gt 0 ] && _ocwp_scan_removable "$_dir" \
     && [ -z "$(find "$_dir" ! -type d ! -path '*/__pycache__/*' 2>/dev/null | head -1)" ]; then
    echo "  SELF-HEALED: left $_OCWP_BYTECODE_COUNT python bytecode cache dir(s) in $_dir that $(id -un 2>/dev/null || echo this user) cannot remove (owned by $(_ocwp_owner "$(printf '%s' "$_OCWP_BYTECODE_LIST" | head -1)")); python ignores a stale cache"
    return 0
  fi

  # The scan passed and the removal still failed, so the tree changed
  # underneath this run. The measured cause is python running as ROOT
  # elsewhere on the box writing new bytecode mid-roll. This tree IS now
  # partly deleted and that cannot be undone, so say so plainly and stop.
  # Continuing into the copy is exactly what the bare `rm -rf` did silently.
  _ocwp_scan_removable "$_dir" || true
  _first="$(printf '%s' "$_OCWP_BLOCKED_LIST" | head -1)"
  [ -n "$_first" ] || _first="$_dir"
  echo "" >&2
  _ocwp_print_tree_block "$_first" "$_dir"
  _ocwp_print_blocked_rest "$_first"
  {
    echo "  UPDATE REFUSED AFTER A PARTIAL REMOVAL of the $_what at $_dir."
    echo "  The pre-scan passed and the removal still failed, which means a"
    echo "  path appeared underneath this run. This $_what is INCOMPLETE on"
    echo "  disk right now. Fix the ownership named above and re-run: the"
    echo "  re-run reinstalls it whole."
    echo ""
  } >&2
  exit 1
}

# ----------------------------------------------------------
# SKILL BOX STATE. Added 2026-09-23.
#
# THE DEFECT. The skill install loop replaces every numbered skill WHOLESALE:
# oc_remove_tree_guarded, then cp -r from the release. Skill 59 keeps its
# per-box resolved tier map, INCLUDING the owner's owner_pins, at
# 59-anthology-engine/model-map.json, inside that wiped folder. Every update
# deleted the pins, the wiring pass then re-resolved with no pins, HEAVY-WRITER
# and JUDGE fell to the same model, and the re-resolve FAILED CLOSED
# (AF-AE-JUDGE-INDEPENDENCE). preflight.sh carries owner_pins forward across
# rolls, but only out of a map that still exists when it runs.
#
# THE RULE. An explicit allow-list of box-local files, relative to the skill
# folder, is copied out before the wipe and put back after the copy. The
# wiring pass then re-runs the skill's own re-resolve (preflight.sh), which
# honors the pins and refreshes every non-pinned tier. A path the new release
# SHIPS is never overwritten: a shipped default always beats stale box state --
# except for the paths listed by oc_skill_box_state_overrides_shipped.
# ----------------------------------------------------------
# >>> SKILL-BOX-STATE-BEGIN  (extracted verbatim by tests/unit/updater-preserves-skill-box-state.test.sh)
# One relative path per line. Consumers read it line by line, so a path may
# contain spaces.
oc_skill_box_state_paths() {
  case "${1:-}" in
    59-anthology-engine) printf '%s\n' "model-map.json" "config/field-map.json" ;;
    # Skill 75 writes an interrupted run's resume state INSIDE its own folder:
    # the pending-checkpoint marker at the skill root and the half-written
    # state_store.py.part beside the canonical module. Both are absent from the
    # clean source tree, so the wholesale remove+copy destroyed them on every
    # roll and an interrupted run could not resume across an update. These are
    # the exact two paths tests/w10-canary/upgrade_canary.py seeds and asserts
    # survive ("interrupted-run state preserved"). A shipped copy would still
    # win: neither path is in oc_skill_box_state_overrides_shipped.
    # assets/face_landmarker.task is the third path (S75-046). It is the
    # sha256-pinned mediapipe face model both lip-sync gates read, downloaded
    # once per box INTO the skill folder, and the release ships no copy of it.
    # Without this entry the wholesale remove+copy deleted the only copy on
    # disk on every roll, and the gates -- which are fail-closed on purpose --
    # then refused every lip-sync job until the box downloaded it again. Same
    # default rule as the two above: a shipped copy would win, and there is
    # none, so the box copy is put back.
    75-drama-song-ad-factory) printf '%s\n' ".checkpoint-pending" "scripts/core/state_store.py.part" "assets/face_landmarker.task" ;;
  esac
  return 0
}

# Subset of the allow-list whose box copy wins over a file the release SHIPS.
# 59's config/field-map.json is the provisioner's stamp target:
# anthology_registry.py provision-fields writes field_key / field_id /
# verified_at / location_masked into it in place, and verify-fields exits 1 on
# a template-state file. The repo ships the pristine template, so the default
# "shipped beats stale box state" rule re-templated every stamped box on every
# roll (the recurring 2026-10 wound). For these paths only, the saved box copy
# is put back OVER the shipped file; every other path keeps the default rule.
oc_skill_box_state_overrides_shipped() {
  case "${1:-}" in
    59-anthology-engine) echo "config/field-map.json" ;;
  esac
  return 0
}

# Copy skill $1's allow-listed state out of live dir $2. Sets
# _OC_BOXSTATE_STASH to the stash dir, or empty when there was nothing to keep,
# and remembers $1/$2 so oc_skill_box_state_on_exit can finish the job if the
# run dies before oc_skill_box_state_restore is reached.
oc_skill_box_state_save() {
  local _name="${1:-}" _live="${2:-}" _rel
  _OC_BOXSTATE_STASH=""
  _OC_BOXSTATE_NAME="$_name"
  _OC_BOXSTATE_LIVE="$_live"
  while IFS= read -r _rel; do
    [ -n "$_rel" ] || continue
    [ -f "$_live/$_rel" ] || continue
    if [ -z "$_OC_BOXSTATE_STASH" ]; then
      _OC_BOXSTATE_STASH="$(mktemp -d "${TMPDIR:-/tmp}/oc-skill-box-state.XXXXXX" 2>/dev/null || true)"
      if [ -z "$_OC_BOXSTATE_STASH" ]; then
        echo "    ! box state NOT saved (mktemp failed): $_name/$_rel -- it will be lost by this update" >&2
        return 0
      fi
    fi
    mkdir -p "$_OC_BOXSTATE_STASH/$(dirname "$_rel")" 2>/dev/null || true
    cp -p "$_live/$_rel" "$_OC_BOXSTATE_STASH/$_rel" \
      || echo "    ! box state NOT saved (copy failed): $_name/$_rel -- it will be lost by this update" >&2
  done <<EOF
$(oc_skill_box_state_paths "$_name")
EOF
  return 0
}

# Put the stash back into skill dir $2 wherever the file is missing, then drop
# the stash. An existing file is never overwritten: after a normal copy it is
# one the release ships; after a refused removal it is the untouched original.
# EXCEPTION: a path listed by oc_skill_box_state_overrides_shipped is restored
# OVER the shipped file (see that function for why).
# The stash is kept ONLY when a copy back failed, because it is then the last
# copy of the owner's state, and the log names where it is.
oc_skill_box_state_restore() {
  local _name="${1:-}" _live="${2:-}" _rel _keep=0
  [ -n "${_OC_BOXSTATE_STASH:-}" ] || return 0
  while IFS= read -r _rel; do
    [ -n "$_rel" ] || continue
    [ -f "$_OC_BOXSTATE_STASH/$_rel" ] || continue
    if [ -e "$_live/$_rel" ]; then
      if oc_skill_box_state_overrides_shipped "$_name" | grep -qxF "$_rel"; then
        if cp -p "$_OC_BOXSTATE_STASH/$_rel" "$_live/$_rel" 2>/dev/null; then
          echo "    box state preserved over the shipped template: $_name/$_rel"
        else
          echo "    ! box state NOT restored (copy failed): $_name/$_rel -- saved copy kept at $_OC_BOXSTATE_STASH/$_rel" >&2
          _keep=1
        fi
        continue
      fi
      echo "    box state NOT restored over an existing file: $_name/$_rel"
      continue
    fi
    mkdir -p "$_live/$(dirname "$_rel")" 2>/dev/null || true
    if cp -p "$_OC_BOXSTATE_STASH/$_rel" "$_live/$_rel" 2>/dev/null; then
      echo "    box state preserved across update: $_name/$_rel"
    else
      echo "    ! box state NOT restored (copy failed): $_name/$_rel -- saved copy kept at $_OC_BOXSTATE_STASH/$_rel" >&2
      _keep=1
    fi
  done <<EOF
$(oc_skill_box_state_paths "$_name")
EOF
  if [ "$_keep" != 1 ]; then
    rm -rf "$_OC_BOXSTATE_STASH" 2>/dev/null \
      || echo "    ! box state stash cleanup failed, left at $_OC_BOXSTATE_STASH" >&2
  fi
  _OC_BOXSTATE_STASH=""
  return 0
}

# EXIT-trap hook, called guarded by oc_update_exit_trap. If the run dies
# between save and restore -- oc_remove_tree_guarded refusing with exit 1, or
# cp -r failing under set -e --
# put back whatever the partial removal took and drop the stash, so neither
# the owner's pins nor a temp dir is left behind. A no-op on a normal run.
oc_skill_box_state_on_exit() {
  [ -n "${_OC_BOXSTATE_STASH:-}" ] || return 0
  oc_skill_box_state_restore "${_OC_BOXSTATE_NAME:-}" "${_OC_BOXSTATE_LIVE:-}" >&2 || true
  return 0
}
# <<< SKILL-BOX-STATE-END

oc_assert_write_preflight() {
  _OCWP_ME="$(id -un 2>/dev/null || printf '%s' "${USER:-unknown}")"
  _OCWP_ME_UID="$(id -u 2>/dev/null || printf '%s' "none")"

  local _root="$HOME/.openclaw"
  [ -d "/data/.openclaw" ] && _root="/data/.openclaw"

  # The user the runtime actually runs as, READ FROM the OpenClaw root rather
  # than hardcoded, so this says "node:node" in a container and the login user
  # on a Mac without knowing which it is.
  _OCWP_RUN_OWNER="$(_ocwp_owner "$_root")"
  [ "$_OCWP_RUN_OWNER" = "unknown" ] && _OCWP_RUN_OWNER="node:node"

  # Container name for the remedy line. The compose name is not knowable from
  # inside, so name the shape instead of guessing a slug.
  _OCWP_CONTAINER="${OPENCLAW_CONTAINER_NAME:-<container>}"
  if [ "$_OCWP_CONTAINER" = "<container>" ] && { [ -f /.dockerenv ] || [ -d /data/.openclaw ]; }; then
    _OCWP_CONTAINER="<slug>-openclaw-1"
  fi

  echo ""
  echo "  [write-preflight] proving every path this run must write is writable by $_OCWP_ME (uid $_OCWP_ME_UID)"

  local _hard=() _soft=() _p _f _blocked=0

  # The workspace content files. THIS is the class that bit: no degrade path,
  # and the writer is hundreds of lines inside an embedded python program.
  if oc_resolve_workspace_announced "write pre-flight"; then
    _hard+=("$OC_WS_RESOLVED")
    for _f in AGENTS.md TOOLS.md MEMORY.md SOUL.md IDENTITY.md USER.md; do
      _hard+=("$OC_WS_RESOLVED/$_f")
    done
  else
    echo "  [write-preflight] workspace UNRESOLVED (reason above). Skipping the workspace file probes; every writer below refuses on its own rather than guessing a path." >&2
  fi
  _hard+=("$_root" "$_root/AGENTS.md")
  [ -n "${SKILLS_DIR:-}" ] && _hard+=("$SKILLS_DIR")
  _soft+=("$_root/scripts" "$_root/config" "$_root/onboarding")

  for _p in ${_hard[@]+"${_hard[@]}"}; do
    _ocwp_check_one "$_p" hard || _blocked=$((_blocked + 1))
  done
  for _p in ${_soft[@]+"${_soft[@]}"}; do
    _ocwp_check_one "$_p" soft || true
  done

  # THE SKILL TREES. The updater REMOVES each installed skill directory before
  # copying the new version, and removal is a DIFFERENT permission from
  # writing: $SKILLS_DIR can probe perfectly writable while a file inside a
  # root-owned subdirectory of one skill cannot be unlinked at all. That exact
  # case killed a roll on 2026-09-17 and left a skill holding 3 of its 1934
  # files. Prove removability HERE, up front, so a box that cannot be updated
  # says so before the first skill is touched. shared-utils/ and
  # universal-sops/ are included because the same removal path covers them.
  local _tree="" _tblocked=0 _tfirst="" _tbytecode=0
  if [ -n "${SKILLS_DIR:-}" ] && [ -d "$SKILLS_DIR" ]; then
    while IFS= read -r _tree; do
      [ -n "$_tree" ] || continue
      if _ocwp_scan_removable "$_tree"; then
        _tbytecode=$((_tbytecode + _OCWP_BYTECODE_COUNT))
      else
        _tblocked=$((_tblocked + 1))
        if [ "$_tblocked" -le "$_OCWP_REPORT_CAP" ]; then
          _tfirst="$(printf '%s' "$_OCWP_BLOCKED_LIST" | head -1)"
          [ -n "$_tfirst" ] || _tfirst="$_tree"
          _ocwp_print_tree_block "$_tfirst" "$_tree"
        fi
      fi
    done <<EOF
$(find "$SKILLS_DIR" -mindepth 1 -maxdepth 1 -type d 2>/dev/null || true)
EOF
    if [ "$_tblocked" -gt "$_OCWP_REPORT_CAP" ]; then
      echo "    ... and $((_tblocked - _OCWP_REPORT_CAP)) more blocked skill tree(s) (report capped at $_OCWP_REPORT_CAP)" >&2
    fi
    if [ "$_tbytecode" -gt 0 ]; then
      echo "  [write-preflight] SELF-HEAL: $_tbytecode python bytecode cache dir(s) under $SKILLS_DIR are not removable by $_OCWP_ME (python ran as another user). Not a block: the update leaves them in place and python ignores a stale cache."
    fi
    if [ "$_tblocked" -gt 0 ]; then
      _blocked=$((_blocked + _tblocked))
    else
      echo "  [write-preflight] OK: every installed skill tree can be removed and replaced."
    fi
  fi

  if [ "$_blocked" -gt 0 ]; then
    {
      echo ""
      echo "  =============================================================="
      echo "  UPDATE REFUSED BEFORE ANY CONTENT WAS TOUCHED."
      echo "  $_blocked path(s) this updater MUST write are not writable by $_OCWP_ME."
      echo "  Nothing was installed, nothing was modified, and NO version stamp"
      echo "  was written. Fix the ownership named above and re-run. The run"
      echo "  then completes instead of crashing halfway through the"
      echo "  CORE_UPDATES merge with a permission traceback."
      echo "  =============================================================="
      echo ""
    } >&2
    exit 1
  fi
  echo "  [write-preflight] OK: every required path is writable."
  echo ""
  return 0
}
# <<< WRITE-PREFLIGHT-END

# ----------------------------------------------------------
# _update_pending_strip_pattern -- THE ONE definition of the "## ... UPDATE
# PENDING ..." / "## ... ONBOARDING PENDING ..." section pattern (two python
# raw-string lines, concatenated by the caller). Used by
# _strip_update_pending_sections and _update_pending_flag_unchanged. install.sh
# keeps a line-identical copy; tests/unit/update-pending-strip-keeps-markers.test.sh checks that.
# ----------------------------------------------------------
_update_pending_strip_pattern() {
  cat <<'PATEOF'
    r'(?m)^##[^\n]*(?:UPDATE PENDING|ONBOARDING PENDING)[^\n]*\n'
    r'(?:(?!^##\s)(?!^[ \t]*<!--\s*(?:BEGIN|END)\b).*\n?)*',
PATEOF
}

# ----------------------------------------------------------
# _strip_update_pending_sections <AGENTS_FILE>
#
# Removes EVERY "## … UPDATE PENDING …" / "## … ONBOARDING PENDING …" section
# (header through the next top-level "## " heading, or EOF) from AGENTS.md, in
# place, behind five guards. Shared by BOTH callers so the sweep and the rewrite
# can never drift apart:
#   * write_update_pending_flag() — strip the old flag, then append a fresh one
#   * clear_update_pending_flag() — strip and append NOTHING (the gate passed)
#
# Returns 0 when the file now carries no PENDING section (written, or already
# clean). Returns non-zero when the rewrite was REFUSED — in which case the file
# is byte-for-byte untouched and the caller must NOT append anything, because the
# previous flag could not be removed and appending would stack a duplicate.
# ----------------------------------------------------------
_strip_update_pending_sections() {
  local AGENTS_FILE="$1"
  local rc=0
  # NOTE the command form: no `2>/dev/null`, no `|| true`. The real error has to
  # reach the operator, and a refusal has to be detectable by the caller.
  AGENTS_FILE="$AGENTS_FILE" PEND_PAT="$(_update_pending_strip_pattern)" python3 - <<'PYEOF' || rc=$?
import errno, os, re, sys, time

p = os.environ["AGENTS_FILE"]


def permission_block(path):
    """The SAME one-line contract the shell write pre-flight prints, so an
    operator greps for one string and finds every permission refusal in the
    log regardless of which step hit it."""
    def pair(q):
        try:
            st = os.stat(q)
        except Exception:
            return "unknown"
        try:
            import pwd, grp
            return pwd.getpwuid(st.st_uid).pw_name + ":" + grp.getgrgid(st.st_gid).gr_name
        except Exception:
            return str(st.st_uid) + ":" + str(st.st_gid)
    try:
        import pwd
        me = pwd.getpwuid(os.geteuid()).pw_name
    except Exception:
        me = str(os.geteuid())
    run_owner = pair(os.path.dirname(path) or ".")
    if run_owner == "unknown":
        run_owner = "node:node"
    sys.stderr.write("PERMISSION BLOCK: " + path + " is owned by " + pair(path)
                     + " but the updater runs as " + me
                     + "; on a Docker box run: docker exec <container> chown "
                     + run_owner + " " + path + "\n")


def is_permission_error(exc):
    return getattr(exc, "errno", None) in (errno.EACCES, errno.EPERM, errno.EROFS)


def die(msg):
    """Refuse to write. The file is left exactly as it was."""
    sys.stderr.write("  REFUSING to rewrite " + p + "\n")
    for line in msg.splitlines():
        sys.stderr.write("    " + line + "\n")
    raise SystemExit(1)


# --- guard 4: symlink transparency. Writing through the link is intended;
# --- say so out loud, and name the file that actually receives the bytes.
was_link = os.path.islink(p)
real = os.path.realpath(p)
if was_link:
    print("  [agents-flag] " + p)
    print("  [agents-flag]   is a SYMLINK -> " + real)
    print("  [agents-flag]   writing THROUGH the link, in place, onto that shared file.")
    print("  [agents-flag]   (intended: many agents share one AGENTS.md. The link is preserved.)")
else:
    print("  [agents-flag] target is a regular file: " + real)

# A file that does not exist yet is a known, safe state -- there is nothing to
# preserve, so we create it. A file that EXISTS but cannot be read is an ERROR
# and must never be treated as empty. That distinction is the whole fix.
exists = os.path.exists(p)
disk_before = os.path.getsize(p) if exists else 0

if not exists:
    if was_link:
        print("  [agents-flag] link target does not exist yet -- creating it through the link.")
    else:
        print("  [agents-flag] no existing AGENTS.md -- creating a fresh one (nothing to preserve).")
    original = ""
else:
    # --- guard 1: a read failure ABORTS, loudly, with the real error.
    # surrogateescape (not "replace") round-trips bytes that are not valid
    # UTF-8 exactly as they were, so a rewrite can never mangle them.
    try:
        with open(p, encoding="utf-8", errors="surrogateescape") as fh:
            original = fh.read()
    except Exception as exc:
        die("could not READ the existing file: " + repr(exc) + "\n"
            "This file is " + str(disk_before) + " bytes on disk and its contents are\n"
            "therefore UNKNOWN to this script. Rewriting it now would destroy it.\n"
            "Nothing was written. Fix the read error and re-run the updater.")

# Remove any "## ... UPDATE PENDING ..." or "## ... ONBOARDING PENDING ..."
# The body ALSO stops at any '<!-- BEGIN ... -->' / '<!-- END ... -->' marker
# comment (fixed 2026-11-13): the notice is appended at EOF, and a block a
# skill installer re-renders at EOF (Skill 38's SKILL38_RUNTIME_INVARIANTS)
# lands directly after it. The old body pattern ran to the next '## ' line,
# which is the block's OWN heading, so it deleted the BEGIN marker on every
# run (BEGIN=0 / END=1) and the block re-broke after every repair.
# section: from its "## " header up to (but not including) the next top-level
# "## " heading, or EOF. Non-greedy, multiline. This sweeps EVERY such section,
# including stale ones left by earlier waves, not just the newest.
pattern = re.compile(eval("(" + os.environ["PEND_PAT"].strip().rstrip(",") + ")"))   # the one shared pattern
# Measured in BYTES, because it is compared against byte sizes below. Counting
# CHARACTERS here under-counted every non-ASCII character in a removed section
# (the flag text contains a few), so on a file carrying several stacked old
# flags the guard saw a bigger shrink than it could explain and REFUSED a
# perfectly good rewrite -- and, because the stale sections then stayed put, it
# refused again on every later run too.
removed_len = sum(len(m.group(0).encode("utf-8", "surrogateescape"))
                  for m in pattern.finditer(original))

if exists and removed_len == 0:
    # Already clean. Do NOT rewrite, do NOT take a backup -- a no-op run must be
    # byte-identical and must not leave another .bak- file behind on every roll.
    print("  [agents-flag] no UPDATE PENDING / ONBOARDING PENDING section present -- nothing to strip")
    raise SystemExit(0)

# --- guard 2: back up first, then READ THE BACKUP BACK and compare.
# A backup nobody has read is not a backup.
backup = ""
if original != "":
    backup = real + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
    try:
        with open(backup, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(original)
    except Exception as exc:
        if is_permission_error(exc):
            permission_block(backup)
        die("could not WRITE the backup " + backup + ": " + repr(exc) + "\n"
            "Refusing to rewrite the file with no backup in hand. Nothing was written.")
    try:
        with open(backup, encoding="utf-8", errors="surrogateescape") as fh:
            readback = fh.read()
    except Exception as exc:
        die("could not READ BACK the backup " + backup + ": " + repr(exc) + "\n"
            "An unverified backup is not a backup. Nothing was written.")
    if readback != original:
        die("the backup " + backup + " does not match what was read from the file.\n"
            "Nothing was written.")
    print("  [agents-flag] backup verified: " + backup)
    print("  [agents-flag]   " + str(len(original.encode("utf-8", "surrogateescape")))
          + " bytes written, read back, and compared byte for byte.")

stripped = pattern.sub("", original)
new = stripped
# Collapse >2 blank lines left behind.
new = re.sub(r'\n{3,}', '\n\n', new)

# BYTE-STABLE ENDING (ONB-UNIFYORDER round 3). Removing a section that sat at
# the end of the file leaves it ending in blank lines ('-->\n\n'). Skill 38
# renders a notice-free file ending in exactly ONE newline, so the next update
# rewrote the canonical file (and every department copy) to drop the extra
# blank line. Whenever this strip removed something, end the file with exactly
# one newline, so the clear path, the replace path and the write path all leave
# the same bytes. Trailing blank lines only; the check below proves it.
if new.strip():
    new = new.rstrip("\n") + "\n"

# The collapse above is allowed to touch blank lines and nothing else.
if "".join(new.split()) != "".join(stripped.split()):
    die("internal check failed: collapsing blank lines changed real content.\n"
        "Nothing was written.")

# --- guard 3: SIZE SANITY. Stripping the previous flag section is the ONLY
# legitimate way this can shrink. Compare against the size ON DISK rather than
# against the text we read, so this still fires even if guard 1 were somehow
# defeated and `original` came back empty on a file full of content.
new_bytes = len(new.encode("utf-8", "surrogateescape"))
allowed_shrink = removed_len + 64   # +64 covers collapsed blank lines
if new_bytes < disk_before - allowed_shrink:
    die("the result would SHRINK this file by far more than removing the old\n"
        "flag can explain, so something has gone wrong:\n"
        "  on disk now      : " + str(disk_before) + " bytes\n"
        "  would be written : " + str(new_bytes) + " bytes\n"
        "  old flag sections: " + str(removed_len) + " bytes (the only allowed shrink)\n"
        "Nothing was written." + (("\nThe verified backup is at " + backup) if backup else ""))

# In place, through the link. NOT a temp file and a rename -- see the long
# comment in write_update_pending_flag. This truncates the target and keeps the
# link itself.
try:
    with open(p, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(new)
except Exception as exc:
    # A permission refusal gets the SAME one-line remedy the write pre-flight
    # prints, ahead of the refusal banner, so the operator reads the fix first.
    if is_permission_error(exc):
        permission_block(p)
    die("the write itself FAILED: " + repr(exc)
        + (("\nThe verified backup is at " + backup) if backup else ""))

# --- guard 5: the link must have survived the write.
if was_link and not os.path.islink(p):
    die("after writing, " + p + " is NO LONGER A SYMLINK.\n"
        "The shared-file design has been broken -- restore from " + backup)

print("  [agents-flag] rewrote " + real + ": " + str(disk_before) + " -> "
      + str(new_bytes) + " bytes (removed " + str(removed_len)
      + " bytes of previous flag)")
PYEOF
  return "$rc"
}

# ----------------------------------------------------------
# clear_update_pending_flag
#
# THE ZOMBIE THIS KILLS. write_update_pending_flag() appended a section that
# literally instructed the reader: "Remove this entire UPDATE PENDING section from
# AGENTS.md when the gate passes." NOTHING executed that instruction. The updater
# wrote the flag on EVERY run — including runs where the verification gate had
# already passed and there was nothing pending — and never removed it afterwards,
# so a stale "UPDATE PENDING -- Skill Update to vX" block sat in a box's AGENTS.md
# indefinitely (measured: two weeks), re-billed to the model on every turn and
# telling the agent to activate skills that were already qc-passed.
#
# A script that writes a block owns removing it. This is the remover, and it also
# SWEEPS any stale section left by an earlier wave (the shared strip above matches
# every UPDATE PENDING / ONBOARDING PENDING section, not just the newest).
# ----------------------------------------------------------
clear_update_pending_flag() {
  if ! oc_resolve_workspace_announced "UPDATE PENDING flag removal target"; then
    echo "  ⚠ Could not resolve the workspace to clear the UPDATE PENDING flag (see above) — leaving AGENTS.md untouched." >&2
    return 0
  fi
  local AGENTS_FILE="$OC_WS_RESOLVED/AGENTS.md"
  if [ ! -f "$AGENTS_FILE" ]; then
    echo "  ℹ No AGENTS.md at $AGENTS_FILE — nothing to clear."
    return 0
  fi
  local SIZE_BEFORE SIZE_AFTER rc=0
  SIZE_BEFORE="$(oc_file_size_bytes "$AGENTS_FILE")"
  _strip_update_pending_sections "$AGENTS_FILE" || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "  ⚠ UPDATE PENDING removal was REFUSED (see the error above) — AGENTS.md is UNCHANGED. Re-run the updater after fixing it." >&2
    return 0
  fi
  SIZE_AFTER="$(oc_file_size_bytes "$AGENTS_FILE")"
  if [ "$SIZE_AFTER" -lt "$SIZE_BEFORE" ]; then
    echo "  ✓ UPDATE PENDING section REMOVED from $AGENTS_FILE (${SIZE_BEFORE} -> ${SIZE_AFTER} bytes) — the gate passed and nothing is pending."
  else
    echo "  ✓ No UPDATE PENDING section to remove — $AGENTS_FILE is already clean."
  fi
  return 0
}

# ----------------------------------------------------------
# ----------------------------------------------------------
# _update_pending_flag_unchanged <AGENTS_FILE> <NEW_FLAG_FILE>
#
# ONB-UNIFYORDER. Exit 0 when running write_update_pending_flag() would leave
# AGENTS.md saying exactly what it says now, so the caller can skip the strip,
# the backup and the append altogether. Without this, every roll stripped the
# notice and appended a fresh copy, which rewrote the canonical file (new date
# in the text) and sent every department copy back out of step with it.
#
# The comparison is the real thing, not a guess: strip every PENDING section the
# way _strip_update_pending_sections() does (same pattern, same blank-line
# collapse), append the notice that would be written, and compare with the file
# on disk. The only thing ignored is the calendar date inside the notice's two
# "applied ... on YYYY-MM-DD" sentences: a notice about the same version, the
# same skills and the same summary is the same notice a day later, and keeping
# the date it was first written is true ("applied on" = when it was applied).
# Exit 1 = it would change (or anything could not be read): the caller writes.
# ----------------------------------------------------------
_update_pending_flag_unchanged() {
  AGENTS_FILE="$1" NEW_FLAG_FILE="$2" PEND_PAT="$(_update_pending_strip_pattern)" python3 -I - <<'PYEOF'
import os, re, sys
p = os.environ["AGENTS_FILE"]
try:
    original = open(p, encoding="utf-8", errors="surrogateescape").read()
    flag = open(os.environ["NEW_FLAG_FILE"], encoding="utf-8", errors="surrogateescape").read()
except Exception:
    sys.exit(1)
pattern = re.compile(eval("(" + os.environ["PEND_PAT"].strip().rstrip(",") + ")"))   # the one shared pattern
if not pattern.search(original):
    sys.exit(1)
candidate = re.sub(r'\n{3,}', '\n\n', pattern.sub("", original)) + flag
date = re.compile(r'((?:update-skills\.sh|update applied) on )\d{4}-\d{2}-\d{2}')
# canary-r4 G6: the "What changed" block is pass-volatile at the SAME version.
# Pass 1 (previous version -> new) stamps the releases-since list, the changed
# skills and the new-skills csv; pass 2 (stamp already current, old==new)
# stamps none of them. Treating that as a change rewrote canonical AGENTS.md
# and sent every department copy back out for BACKUP+COPY (Monique pass 2).
# Ignore the skills csv value, the whole summary block between that line and
# the next "### How to process" heading, and the trailing "Skills activated:"
# list. The version itself (heading + "- Onboarding version:") still counts,
# so a real version change still reports changed.
_skills_line = re.compile(r'(?m)^(- New skills installed \(require ACTIVATION \+ GATE\):)[^\n]*')
_summary_blk = re.compile(r'(?m)^(- New skills installed[^\n]*\n)(?:.*\n)*?(?=\n### How to process)')
_activated = re.compile(r'(Skills activated: )[^.\n]*(\.)')
def norm(t):
    t = date.sub(r'\1DATE', t)
    t = _skills_line.sub(r'\1X', t)
    t = _summary_blk.sub(r'\1', t)
    t = _activated.sub(r'\1X\2', t)
    return re.sub(r'\n{3,}', '\n\n', t)
sys.exit(0 if norm(candidate) == norm(original) else 1)
PYEOF
}

# Write UPDATE PENDING flag to AGENTS.md
# ----------------------------------------------------------
write_update_pending_flag() {
  local version="$1"
  local new_skills="$2"

  # v10.15.48: resolve the canonical workspace the agent ACTUALLY reads from
  # (per-agent override -> defaults -> canonical default).
  # v21.3.1: the old code here was
  #     [ -z "$WORKSPACE_DIR" ] && WORKSPACE_DIR="$HOME/.openclaw/workspace"
  # i.e. when obs_resolve_workspace was undefined (its shim is sourced
  # CONDITIONALLY) this SILENTLY wrote the flag into a hardcoded path that the
  # box's own openclaw.json may not name at all. That is how a live AGENTS.md
  # got clobbered. Now: one announced resolver, and an unresolvable workspace is
  # a LOUD REFUSAL -- we never guess a target for a write.
  local WORKSPACE_DIR=""
  if ! oc_resolve_workspace_announced "UPDATE PENDING flag target"; then
    echo "  ✗ Refusing to write the UPDATE PENDING flag -- workspace unresolved (see above)." >&2
    return 1
  fi
  WORKSPACE_DIR="$OC_WS_RESOLVED"
  mkdir -p "$WORKSPACE_DIR"
  local AGENTS_FILE="$WORKSPACE_DIR/AGENTS.md"
  # Report the exact write target BEFORE touching it.
  echo "  [workspace] about to write: $AGENTS_FILE"

  # ------------------------------------------------------------------
  # SAFE IN-PLACE REWRITE of AGENTS.md.
  #
  # WHAT WENT WRONG BEFORE (this is a repaired wipe, not a hypothetical):
  # the old block read the file as
  #     try:    text = open(p).read()
  #     except Exception: text = ""
  # and then wrote it back with a TRUNCATING open(p, "w"). So ANY read
  # failure -- a permission problem, an I/O error, a link that could not be
  # followed -- silently turned the existing content into an empty string,
  # and the truncating write then destroyed the file. The only survivor was
  # the flag appended just below, which is why a live AGENTS.md came back as
  # a short stub containing nothing but an UPDATE PENDING notice. The read
  # error was invisible on top of that, because the old command ended in
  # `2>/dev/null || true` -- stderr thrown away, exit status ignored.
  #
  # WHY THIS STILL WRITES IN PLACE, and must NEVER become
  # write-a-temp-file-then-rename: agents deliberately share ONE AGENTS.md
  # through symlinks. A rename REPLACES the link with a regular file, so the
  # shared file silently becomes an unshared private copy and every other
  # agent stops seeing updates. `open(p, "w")` truncates the TARGET the link
  # points at and leaves the link itself in place, which is what we want.
  # Writing through the link is INTENDED -- the guards below only make it
  # visible, they never refuse it.
  #
  # THE GUARDS, in order:
  #   1. a read failure ABORTS with the real error -- never an empty string
  #   2. a timestamped backup is written AND read back and compared first
  #   3. the result is size-checked against the file ON DISK, so an
  #      unexpected shrink is refused even if guard 1 were ever defeated
  #   4. a symlink is detected and the real path being written is reported
  #   5. the link must still be a link afterwards -- asserted below
  # ------------------------------------------------------------------
  # Pre-write facts recorded in the SHELL so they outlive the python step and
  # can be asserted again after the flag is appended.
  local AGENTS_WAS_LINK=0
  if [ -L "$AGENTS_FILE" ]; then
    AGENTS_WAS_LINK=1
  fi
  # Size probe that does NOT need read permission and can never abort the run
  # (see oc_file_size_bytes above -- the old `wc -c <` form did both).
  local AGENTS_SIZE_BEFORE
  AGENTS_SIZE_BEFORE="$(oc_file_size_bytes "$AGENTS_FILE")"

  # FULLY strip ALL prior UPDATE PENDING / ONBOARDING PENDING SECTIONS
  # (header -> next "## " heading or EOF) before appending a fresh one. The old
  # `grep -v "UPDATE PENDING"` only removed the single header LINE, leaving the
  # multi-line body behind and STACKING a fresh full flag on every run.
  # The strip itself now lives in _strip_update_pending_sections() so the REMOVER
  # (clear_update_pending_flag) runs byte-identical logic behind the same guards.
  local DATE_STAMP
  DATE_STAMP=$(date +%Y-%m-%d)
  local _FLAG_NEW
  _FLAG_NEW="$(mktemp "${TMPDIR:-/tmp}/update-pending-flag.XXXXXX")"
  cat > "$_FLAG_NEW" <<FLAGCONTENT

## UPDATE PENDING -- Skill Update to ${version}

A skill update was applied via update-skills.sh on ${DATE_STAMP}. Activate each new skill below
and run the verification gate.

**You do NOT need to delete this section.** update-skills.sh owns it: the next run REMOVES it
automatically once the verification gate passes and no new skills are outstanding, and it sweeps
any stale copy left by an earlier wave. (Earlier versions told the reader to remove it by hand
and nothing ever did, so a stale flag sat in AGENTS.md for weeks.)

### 🔴 THE GATE IS THE TRUTH -- NOT THIS PROSE, NOT YOUR OWN "done"
This update is **NOT complete** until the VERIFICATION GATE passes. Files on disk = DOWNLOADED, not installed. Source the gate and check state:
- State file: \`~/.openclaw/workspace/.onboarding-state.json\` (per-skill: pending → downloaded → wired → qc-passed | qc-failed)
- Gate library: \`~/.openclaw/scripts/onboarding-state.sh\` (or the onboarding repo's \`scripts/\`)
- Run: source the library, then \`obs_gate_summary\`. A skill counts INSTALLED only when (a) \`openclaw skills info <name>\` shows it, (b) its CORE_UPDATES sentinel is present (if it ships CORE_UPDATES.md), and (c) its \`qc-*.sh\` exits 0 (if it ships one).
- **NEVER tell the owner "installed / done / onboarded" for any skill that is not \`qc-passed\` (or an explicit INTERVIEW_PENDING park).**

### What changed in this update
- Onboarding version: ${version}
- New skills installed (require ACTIVATION + GATE): ${new_skills:-none -- updates only}
${UPDATE_SUMMARY_TEXT:-}

### How to process each skill that is NOT yet qc-passed
For each such skill folder under \`~/.openclaw/skills/\`:
1. READ all files (Teach Yourself Protocol): SKILL.md, INSTALL.md, CORE_UPDATES.md, QC.md, plus any \`references/*.md\` files
2. CHECK prerequisites and search ALL standard credential locations (canonical: \`~/.openclaw/secrets/.env\` on Mac, \`/data/.openclaw/secrets/.env\` on VPS, plus \`openclaw.json\` env.vars). Skip asking the owner if values already exist.
3. EXECUTE the activation steps in INSTALL.md (read ≠ execute)
4. APPLY CORE_UPDATES.md surgically -- add to AGENTS.md / TOOLS.md / MEMORY.md / SOUL.md only the sections explicitly labeled in that file
5. RUN the gate (\`obs_verify_skill <folder>\`); loop activate→verify until it returns \`qc-passed\`. Skills that legitimately await owner input may be parked \`interview-pending\` (re-ping the owner; do NOT treat as terminal "done").
6. REPORT to owner ONLY what is verified-installed, plus what remains gated.

### Discipline (binding)
- Skills 22-23: MAIN ORCHESTRATOR ONLY, never delegate
- Tier order in any tiered skill (e.g. skill 36 GHL MCP): try Tier N before Tier N+1, no skipping
- Disclosure headers (e.g. \`[GHL tier used: N -- tool_name]\`) required per any skill's SOUL-level rules
- No destructive shortcuts: no \`--force\`, no \`--no-verify\`, no \`--break-system-packages\` unless explicitly instructed

### When the GATE passes
- This section is removed AUTOMATICALLY by the next update-skills.sh run. Leave it alone.
- Optional: add one line to MEMORY.md under "## System Updates":
  "${version} update applied on ${DATE_STAMP}. Verification gate PASSED. Skills activated: ${new_skills:-none}."

FLAGCONTENT

  local _FLAG_UNCHANGED=0
  if _update_pending_flag_unchanged "$AGENTS_FILE" "$_FLAG_NEW"; then
    _FLAG_UNCHANGED=1
    rm -f "$_FLAG_NEW"
    echo "  ✓ UPDATE PENDING flag already says exactly this in $AGENTS_FILE -- no rewrite, no backup"
  fi

  if [ "$_FLAG_UNCHANGED" = "0" ]; then
  local FLAG_STRIP_RC=0
  _strip_update_pending_sections "$AGENTS_FILE" || FLAG_STRIP_RC=$?

  if [ "$FLAG_STRIP_RC" -ne 0 ]; then
    # The rewrite was REFUSED. The file is untouched. Do not append the flag
    # either: the previous flag could not be stripped, so appending would
    # stack a duplicate on top of it. Say so as loudly as possible, in the
    # Terminal and in the log, and leave the file alone.
    {
      echo ""
      echo "  =============================================================="
      echo "  AGENTS.md WAS NOT MODIFIED -- the rewrite was refused above."
      echo "  The file was NOT truncated and NOT emptied. No flag appended."
      echo "  The rest of this update already completed; only the agent's"
      echo "  UPDATE PENDING notice is missing. Fix the error printed above"
      echo "  and re-run the updater to write it."
      echo "  =============================================================="
      echo ""
    } 2>&1 | tee -a "${LOG_FILE:-/dev/null}" >&2
    rm -f "$_FLAG_NEW"
    return 0
  fi

  # Size AFTER the dedupe rewrite but BEFORE the append below. The rewrite is
  # ALLOWED to shrink the file -- removing stale flag sections is exactly what
  # it is for, and it has already size-checked itself against what it read.
  # The APPEND is the step that can only ever grow the file, so that is what
  # the assertion further down compares against. Comparing the final size to
  # the size before the dedupe instead cried wolf on every box carrying more
  # than one stale flag: a correct run printed "this file lost content,
  # restore it from backup". A wipe alarm that fires on good runs is an alarm
  # the operator learns to ignore.
  # BYTE-STABLE JOIN: the strip leaves the file ending in a blank line, and the
  # notice begins with its own blank line, so a replaced notice used to sit
  # behind TWO blank lines while a first-time notice sat behind one. Skill 38
  # renders exactly one, so it rewrote the canonical file (and every department
  # copy) on the next update just to remove a blank line. Trim the trailing
  # newlines down to one so the notice is always behind exactly one blank line.
  # In place through the link (r+), same as the strip; blank lines only.
  AGENTS_FILE="$AGENTS_FILE" python3 - <<'TRIMEOF' || true
import os
p = os.environ["AGENTS_FILE"]
try:
    with open(p, "rb") as fh:
        data = fh.read()
    trimmed = data.rstrip(b"\n")
    if trimmed:
        trimmed += b"\n"
    if trimmed != data and trimmed:
        with open(p, "r+b") as fh:
            fh.write(trimmed)
            fh.truncate()
except Exception as exc:
    import sys
    sys.stderr.write("  [agents-flag] trailing-blank trim skipped: " + repr(exc) + "\n")
TRIMEOF

  local AGENTS_SIZE_STRIPPED
  AGENTS_SIZE_STRIPPED="$(oc_file_size_bytes "$AGENTS_FILE")"

  cat "$_FLAG_NEW" >> "$AGENTS_FILE"
  rm -f "$_FLAG_NEW"

  # ------------------------------------------------------------------
  # POST-WRITE ASSERTIONS. Appending a flag can only make the file BIGGER,
  # and a shared file must still be shared afterwards. Both are checked
  # against the facts recorded before the write, and both are loud.
  # ------------------------------------------------------------------
  local AGENTS_SIZE_AFTER
  AGENTS_SIZE_AFTER="$(oc_file_size_bytes "$AGENTS_FILE")"
  if [ "$AGENTS_WAS_LINK" = "1" ] && [ ! -L "$AGENTS_FILE" ]; then
    echo "  ✗ ERROR: $AGENTS_FILE was a SYMLINK before this write and is a regular file now." >&2
    echo "    The shared core-file design has been broken -- other agents no longer see this file." >&2
    echo "    Restore the link from the timestamped backup reported above." >&2
  fi
  if [ "$AGENTS_SIZE_AFTER" -lt "$AGENTS_SIZE_STRIPPED" ]; then
    echo "  ✗ ERROR: $AGENTS_FILE SHRANK across the append: ${AGENTS_SIZE_STRIPPED} -> ${AGENTS_SIZE_AFTER} bytes." >&2
    echo "    Appending a flag can only grow a file, so this file lost content." >&2
    echo "    Restore it from the timestamped backup reported above." >&2
  fi
  echo "  ✓ UPDATE PENDING flag written (deduped) to $AGENTS_FILE"
  echo "    ${AGENTS_SIZE_BEFORE} bytes -> ${AGENTS_SIZE_STRIPPED} after removing stale flag sections -> ${AGENTS_SIZE_AFTER} with the new flag"
  if [ "$AGENTS_WAS_LINK" = "1" ]; then
    echo "    (written through a symlink onto the shared file; the link is intact)"
  fi
  fi  # _FLAG_UNCHANGED

  # Seed Core.md terminology into MEMORY.md (idempotent)
  local MEMORY_FILE="$WORKSPACE_DIR/MEMORY.md"
  touch "$MEMORY_FILE"
  if ! grep -q "## Terminology -- Core.md Files" "$MEMORY_FILE" 2>/dev/null; then
    cat >> "$MEMORY_FILE" << 'COREMDEOF'

## Terminology -- Core.md Files

When the owner says **"Core.md files"** they mean the OpenClaw bootstrap files loaded every session -- not a literal file called `core.md`. The Core.md files are:

- **IDENTITY.md** -- the role the agent is playing. It contains the **experiences and the skills they need to embody** that role. Not just surface metadata (name / vibe / emoji) -- the lived background and capability set of the character being played.
- **SOUL.md** -- the **personality** of the agent, its **true mission**, its **beliefs**, its **rules**, its **goals**, its **belief systems**, its **principles**. Who the agent IS, not who they are playing. First file injected each session.
- **AGENTS.md** -- operating procedures, protocols, workflows, memory rules. *What the agent does and how*
- **USER.md** -- the human being helped (name, timezone, preferences, communication style)
- **TOOLS.md** -- local tool notes and conventions (camera names, SSH aliases, environment-specific specifics) -- NOT a permissions registry
- **MEMORY.md** -- curated long-term durable facts, decisions, preferences. Loaded in main private sessions; paired with daily logs at `memory/YYYY-MM-DD.md`

When the owner says "update the Core.md files" or "this needs to live in the Core.md files," choose the right one of these six based on its purpose:
- Personality / principle → SOUL.md
- Procedure / workflow → AGENTS.md
- Tool note → TOOLS.md
- Durable fact / decision → MEMORY.md
- User info → USER.md
- Identity metadata → IDENTITY.md

Never interpret "Core.md" as a literal filename.

COREMDEOF
    echo "  ✓ Core.md terminology seeded into MEMORY.md"
  fi
}

# ----------------------------------------------------------
# SKILLS DIRECTORY SECTION -- Active-dir-first detection
# ----------------------------------------------------------
# Platform detection:
#   VPS  (Hostinger Docker) → active dir is /data/.openclaw/skills
#   Mac                     → active dir is ~/.openclaw/skills
# We ALWAYS prefer the directory the running agent actually loads,
# falling back to ~/Downloads/openclaw-master-files only when the
# active dir doesn't exist.  Updating a stale Downloads copy while
# the active dir is untouched is a silent no-op (the classic bug).
# ----------------------------------------------------------

# ----------------------------------------------------------
# Discover skills directory -- active dir first
# ----------------------------------------------------------
discover_skills_dir() {
  # The selected client root is authoritative on Mac, native Linux and Docker.
  # Downloads/legacy copies are source archives, never an alternate live client.
  local active="${OC_SKILLS_DIR:-${OPENCLAW_ROOT:-${OC_CONFIG:-$HOME/.openclaw}}/skills}"
  printf '%s\n' "$active"
}

# ----------------------------------------------------------
# UPDATE PENDING flag handling -- search correct locations
# ----------------------------------------------------------
check_update_pending() {
  # Search Mac primary location first, then secondary
  local PENDING_PATHS=(
    "$HOME/Downloads/openclaw-master-files/.pending-setup.md"
    "$HOME/.openclaw/skills/.pending-setup.md"
    "$HOME/.openclaw/onboarding/.pending-setup.md"
  )

  for PENDING in "${PENDING_PATHS[@]}"; do
    if [ -f "$PENDING" ]; then
      echo "$PENDING"
      return
    fi
  done

  # Return empty if not found
  echo ""
}

# ----------------------------------------------------------
# Check .onboarding-version -- search multiple paths
# Priority MUST match discover_skills_dir() (active dir first, legacy second)
# so the version we READ is the same location we WRITE to. If the legacy
# Downloads path is checked first the script sees the old stale marker even
# after a successful update → perpetual "needs update" false-positive (Bug B).
# ----------------------------------------------------------
get_current_version() {
  # Active dir first (mirrors discover_skills_dir priority). SKILLS_DIR is
  # resolved by discover_skills_dir() (VPS/Contabo -> /data/.openclaw/skills,
  # Mac -> $HOME/.openclaw/skills) and is already set by the time this is
  # called (main() sets it before the version gate). Bug A: this list used to
  # check only $HOME paths, so on every VPS/Contabo box the active version
  # file at /data/.openclaw/skills/.onboarding-version was never checked --
  # get_current_version() returned empty even on a fully up-to-date box.
  local VERSION_PATHS=(
    "${SKILLS_DIR:+$SKILLS_DIR/.onboarding-version}"
    "$HOME/.openclaw/skills/.onboarding-version"
    "$HOME/Downloads/openclaw-master-files/.onboarding-version"
    "$HOME/.openclaw/onboarding/.onboarding-version"
  )

  for VERSION_FILE in "${VERSION_PATHS[@]}"; do
    [ -n "$VERSION_FILE" ] || continue
    if [ -f "$VERSION_FILE" ]; then
      cat "$VERSION_FILE" 2>/dev/null | tr -d '[:space:]'
      return
    fi
  done

  # Return empty if not found
  echo ""
}

# --- BEGIN REAP-DEAD-SKILL-MANIFEST ---
# ----------------------------------------------------------
# reap_dead_skill_manifest  (v20.0.74)
#
# WHAT: deletes ~/.openclaw/skills/.skill-manifest.json and the orphaned
# regenerator ~/.openclaw/scripts/generate-manifest.sh from this box.
#
# WHY: .skill-manifest.json is a VERSION-STRING inventory written exactly
# once -- by install.sh Step 11, during a FULL install -- and regenerated
# by nothing. No updater has ever rewritten it. It therefore freezes at
# the version of the last full install while the skills underneath keep
# moving, and reports that stale version forever. Observed on the
# operator box: manifest onboardingVersion=v20.0.10 against a
# .onboarding-version stamp of v20.0.68. It manufactures phantom
# "stale skill" findings that have already burned two audits.
#
# NOTHING READS IT. `git grep skill-manifest` over openclaw-onboarding
# returns 4 hits: its two writers (install.sh:5414,
# scripts/generate-manifest.sh:6) and two documentation lines
# (VERSION-ARCHITECTURE.md:26,33). blackceo-command-center returns zero.
# The live drift gate reads a DIFFERENT, content-hashed file --
# .onboarding-content-manifest.json, written at the end of this script
# and consumed by check-updates.sh (A4). So deletion has no functional
# blast radius; its job is already done correctly, by content, elsewhere.
#
# WHY DELETE AND NOT RESTAMP: restamping preserves a version-string
# oracle, and version strings are precisely what lied -- trees carry a
# version identical to canonical while their contents differ. A
# perfectly restamped .skill-manifest.json would have reported every one
# of those drifted trees as healthy. Restamping costs the same effort as
# deleting, adds a maintenance obligation on every update path, and
# converts a noisy-but-noticed red light into a silent green one.
#
# WHY HERE: deleting from the repo alone leaves the lying copy armed on
# every already-provisioned box. The reap runs from main() BEFORE every
# exit path -- including the "already up to date" non-interactive no-op
# -- so a box is cleaned even on a run that syncs nothing.
#
# SAFETY: idempotent, never fails the run, and matches only these two
# exact basenames. .onboarding-version and
# .onboarding-content-manifest.json live in the same directory, are
# load-bearing, and are never touched.
# ----------------------------------------------------------
reap_dead_skill_manifest() {
  local _rdsm_count=0
  local _rdsm_path

  for _rdsm_path in \
      "${SKILLS_DIR:-$HOME/.openclaw/skills}/.skill-manifest.json" \
      "$HOME/.openclaw/skills/.skill-manifest.json" \
      "/data/.openclaw/skills/.skill-manifest.json" \
      "$HOME/Downloads/openclaw-master-files/.skill-manifest.json" \
      "$HOME/.openclaw/onboarding/.skill-manifest.json" \
      "$HOME/.openclaw/scripts/generate-manifest.sh" \
      "/data/.openclaw/scripts/generate-manifest.sh"; do
    if [ -f "$_rdsm_path" ] && rm -f "$_rdsm_path" 2>/dev/null; then
      _rdsm_count=$((_rdsm_count + 1))
    fi
  done

  if [ "$_rdsm_count" -gt 0 ]; then
    echo "  🧹 Reaped $_rdsm_count dead .skill-manifest.json artifact(s)"
    echo "      (superseded by .onboarding-content-manifest.json -- content-hashed, not version-string)"
  fi

  return 0
}
# --- END REAP-DEAD-SKILL-MANIFEST ---

# ----------------------------------------------------------
# v28.0.4 - safe_json_edit
# Harden any direct write to openclaw.json: back up, apply the
# python3 transform, validate with `openclaw config validate`,
# and ROLL BACK from the backup on failure so one bad key can
# never abort the updater under set -euo pipefail.
#
# The root-cause bug that aborted a multi-client update was
# skills.path written into openclaw.json on VPS (2026.5.x rejects
# the key with "skills Unrecognized key path / skills Invalid input").
# This helper ensures any future json edits are validated before they
# can corrupt the config and kill the run.
#
# Usage:
#   safe_json_edit OCJSON_PATH DESCRIPTION python3_transform_func
# where python3_transform_func is a bash function that:
#   - receives OCJSON_PATH as $1
#   - edits the file in-place
#   - exits 0 on success, non-zero on failure
#
# Note: the Mac updater has NO direct json.dump writes today --
# GHL MCP wiring uses `openclaw mcp set` which validates its own
# input. This helper is provided here as a forward-defense guard
# so future changes are forced to go through validation + rollback.
#
# The validation NEVER touches the live state dir (Big Fleet Roll error #25,
# same family as #18): see oc_validate_isolated() just below.
# ----------------------------------------------------------

# Validate a candidate openclaw.json WITHOUT contending with a live gateway.
#
# Big Fleet Roll error #25: on OpenClaw 2026.10.x `openclaw config validate`
# takes the sqlite maintenance lease on the state database even though it only
# reads. Run against a box whose gateway is serving, it left the gateway alive
# (pid up) but unanswering (healthz 000) until a restart; run while launchd
# KeepAlive is about to respawn the gateway, it produces the #18 crash loop
# ("state ... is undergoing offline maintenance; retry when it finishes"). So
# "the gateway is not serving right now" is NOT a safe moment either -- the
# check is ALWAYS isolated: a throwaway COPY of the config, with home, state
# and config path all pointed at a scratch dir, so the lease it takes is on a
# database nobody else owns. The schema check itself is unchanged.
#
# ponytail: a plugin installed only under the live state dir is invisible to
# the scratch dir, so a config that references one can validate stricter than
# it would live. That fails in the safe direction (the edit is rolled back),
# never as a gateway outage. Revisit only if a real edit is wrongly rolled back.
#
# rc 0 = valid; non-zero = invalid OR the isolated check could not be set up
# (fail closed: an unvalidated edit is never kept).
oc_validate_isolated() {
  local cfg="$1" scratch rc=0
  scratch="$(mktemp -d "${TMPDIR:-/tmp}/oc-validate.XXXXXX")" || return 1
  if ! cp -f "$cfg" "$scratch/openclaw.json"; then
    rm -rf "$scratch"
    return 1
  fi
  OPENCLAW_HOME="$scratch" OPENCLAW_STATE_DIR="$scratch" \
    OPENCLAW_CONFIG_PATH="$scratch/openclaw.json" OPENCLAW_SKIP_UPDATE_CHECK=1 \
    openclaw config validate >> "$LOG_FILE" 2>&1 || rc=$?
  rm -rf "$scratch"
  return "$rc"
}

safe_json_edit() {
  local OCJSON="$1"
  local DESCRIPTION="${2:-openclaw.json edit}"
  local EDIT_FUNC="$3"

  if [ ! -f "$OCJSON" ]; then
    echo "  [safe_json_edit] $OCJSON not found -- skipping $DESCRIPTION"
    return 0
  fi

  local BACKUP="${OCJSON}.bak-$(date +%Y%m%d-%H%M%S)"
  cp -f "$OCJSON" "$BACKUP" 2>/dev/null || {
    echo "  [safe_json_edit] WARN: could not create backup -- skipping $DESCRIPTION"
    return 0
  }

  # Run the edit function
  if ! "$EDIT_FUNC" "$OCJSON"; then
    echo "  [safe_json_edit] WARN: edit function failed -- rolling back $DESCRIPTION"
    cp -f "$BACKUP" "$OCJSON" 2>/dev/null || true
    rm -f "$BACKUP" 2>/dev/null || true
    return 0
  fi

  # Validate with the CLI if available -- isolated, never against the live
  # state dir (see oc_validate_isolated).
  if command -v openclaw >/dev/null 2>&1; then
    if ! oc_validate_isolated "$OCJSON"; then
      echo "  [safe_json_edit] WARN: openclaw config validate FAILED after $DESCRIPTION -- rolling back"
      cp -f "$BACKUP" "$OCJSON" 2>/dev/null || true
      rm -f "$BACKUP" 2>/dev/null || true
      return 0
    fi
  fi

  rm -f "$BACKUP" 2>/dev/null || true
  echo "  [safe_json_edit] $DESCRIPTION applied and validated OK"
}

# ----------------------------------------------------------
# v10.15.51 -- link_shared_core_files
# AMENDED (N29, authorized by Trevor 2026-07-31): copy-on-run, not symlink.
# ----------------------------------------------------------
# Zero-Human-Workforce file model: on EVERY box, ALL of that account's agents
# + sub-agents SHARE the box's ONE canonical AGENTS.md / TOOLS.md / USER.md
# CONTENT, via a real file copy. Per-agent files (IDENTITY.md, SOUL.md,
# MEMORY.md, HEARTBEAT.md) stay each agent's OWN real files -- never touched
# here (except additive content preservation into IDENTITY.md, see below).
#
# WHY A COPY AND NOT A SYMLINK (this function used to symlink -- do not
# "restore" that): the OpenClaw runtime enforces a workspace-root boundary
# guard (applyResolvedSymlinkHop, reached via readWorkspaceFileWithGuards) that
# REJECTS any symlink whose realpath resolves outside the reading agent's own
# workspace. A rejected symlink is reported missing:true and a ~107-char
# [MISSING] stub is injected in its place -- the agent then runs with
# essentially no instructions, silently, with no error anywhere. Proven live:
# a client's dept-master-orchestrator reported rawChars:0 / injectedChars:107 /
# missing:true while its 335KB AGENTS.md sat intact on disk, and answered that
# it had no defined CEO routing/escalation procedure. No config key, env var,
# or flag reaches that call site, and the guard is unchanged between OpenClaw
# 2026.6.11 and 2026.7.1-2 (newer is stricter). A real file copy is invisible
# to that guard, so it is now the ONLY correct mechanism here.
#
# CANON_DIR = the box's DEFAULT AGENT WORKSPACE (agents.defaults.workspace, with
# the same resolver as obs_resolve_workspace / install.sh Step 10). The canonical
# AGENTS.md/TOOLS.md/USER.md live there. The copy source is ALWAYS this LOCAL
# box's own canonical -- NEVER a hardcoded path and NEVER a cross-box/cross-account
# path. The client is the USER; a client box copies from the CLIENT's own files
# only. This is the co-mingling guard (N0): we read THIS box's openclaw.json and
# resolve THIS box's workspace -- we never write a foreign path's content into a
# client's copy.
#
# NESTED WORKFLOW AGENT EXEMPTION: any workspace path matching */workflows/*/agents/*
# is an internal workflow micro-agent and is NEVER touched.
#
# Idempotent: if an agent's copy already byte-matches canonical, it is a no-op
# -- no rewrite, no backup churn. A pre-existing SYMLINK (relic of the
# pre-amendment behavior) is MIGRATED to a real copy, unconditionally -- the
# runtime guard rejects it regardless of what it points to. A real file that
# DIFFERS from canonical is backed up (never deleted), its unique content
# preserved additively into IDENTITY.md, then overwritten with canonical
# content.
#
# ONE RULEBOOK (owner-approved 2026-10-29): every REGISTERED agent workspace --
# agents.entries{} (current config shape), agents.list[] (legacy shape) and
# agents.defaults.workspace -- is refreshed exactly alike, and a REGISTERED
# workspace whose AGENTS.md / TOOLS.md / USER.md is missing gets the master copy
# created. An unregistered folder found only by the scan keeps "absent stays
# absent". A department ROLE folder (departments/<dept>/<role>) never gets an
# AGENTS.md (U053 disposition); it still gets TOOLS.md + USER.md. The scan skips
# backup trees (*.bak*, *.backup*, .floor-backups, every hidden dir,
# departments-archive), node_modules, and vendored skill / onboarding /
# template trees, so no copy of a file that belongs to something else is ever
# rewritten. Department-specific content belongs in that department's
# IDENTITY.md, never in AGENTS/TOOLS/USER (it is preserved there on first sync).
#
# FAIL-OPEN (regression guard for 5e181ceb, which once emptied a shared
# AGENTS.md when the updater could not read it): if the canonical source
# itself is unreadable or empty, EVERY agent's existing copy of that file is
# left EXACTLY as-is and a loud warning is printed to stderr. This function
# must never write an empty or truncated core file. Every write is verified by
# content hash (read back + compare) before being counted as a success; a
# verify failure is logged loudly and the pre-existing file/backup is left
# intact. File mode/ownership are preserved across the rewrite. Every action
# is logged with the [link-shared] prefix.
# ----------------------------------------------------------
# ----------------------------------------------------------
# v25.1.74 — reclaim_unify_backups (end-of-roll global .bak-unify reclaim)
#
# WHY THIS EXISTS ON TOP OF _lsc_prune_baks. The per-target pruner added in
# v25.1.72/73 only ever reaches a path the unify scan ENUMERATED. That scan
# builds its list from $OC_ROOT/workspaces, <workspace>/agents and
# <workspace>/departments, keeping only dirs that still carry a live
# AGENTS.md / IDENTITY.md / SOUL.md. Three populations are therefore never
# reclaimed — all three measured on client boxes 2026-09-22:
#
#   1. ORPHANS — a role folder whose live core files were deleted or moved
#      still holds its .bak-unify backlog but fails the scan filter, so
#      nothing ever reaches it. Hidden archive dot-dirs (for example a
#      .billing-LEGACY-DUPLICATE-ARCHIVED folder) are the same shape.
#   2. OUT OF TREE — <workspace>/zero-human-company/<co>/departments/... and
#      ~/clawd/zero-human-company/<co>/departments/... sit under neither
#      agents/ nor departments/, so the scan never descends into them.
#   3. AN EARLY EXIT — a roll whose unify step refuses (workspace unresolved),
#      is skipped, or filters a workspace out bounds nothing at all.
#
# Fleet total when this was written: 71,805 *.bak-unify-* files / ~8.4 GB
# across 6 client boxes, oldest 2026-06-07, still growing.
#
# WHAT IT DOES. ONE pass at the end of every roll over the resolved OpenClaw
# root(s), the resolved workspace and ~/clawd: group every backup by its
# target prefix and keep only the newest $UNIFY_BAK_KEEP (default 3 — the same
# single knob _lsc_prune_baks and the python writer already honour). Reports
# the count reclaimed. ALWAYS returns 0: a reclaim must never be the thing
# that fails a roll. The per-target prune is unchanged and still runs first.
#
# SAFETY. A file is deletable ONLY when its basename matches
#     <target>.bak-unify-<8 digits>-<6 digits>[-<n>]
# exactly — the -<n> tail being the python writer's same-second de-dupe
# suffix. A live AGENTS.md / TOOLS.md / USER.md cannot match that pattern, and
# neither can a hand-made .bak-manual or an AGENTS.md.bak-unify-notatimestamp
# decoy. Symlinks and non-regular files are never unlinked.
#
# UNIFY_BAK_KEEP=0 keeps none. That is the meaning it ALREADY carries in both
# shipped pruners and in docs/SHARED-CORE-FILES.md, so this pass does not give
# the one knob a second meaning. It is safe because the pattern above makes a
# live core file unmatchable: 0 can empty the backup set, never the tree.
#
# python3 is already a hard dependency of the unify step (_lsc_sha256 and the
# content-preservation pass both use it); if it is absent the reclaim reports
# a skip and the per-target prune still applies. bash 3.2 / BSD-safe: no
# associative arrays, no mapfile, no `find -printf`, no `head -n -N`.
# ----------------------------------------------------------
reclaim_unify_backups() {
  local _keep="${UNIFY_BAK_KEEP:-3}"
  case "$_keep" in ''|*[!0-9]*) _keep=3 ;; esac

  if ! command -v python3 >/dev/null 2>&1; then
    echo "  [unify-reclaim] SKIP: no python3 on PATH (the per-target prune still applied)"
    return 0
  fi

  # Every root this box could hold a .bak-unify population under. Missing ones
  # are dropped here; the pass below de-dupes what is left by realpath, so a
  # symlinked workspace is never walked twice.
  local _oc_root=""
  if declare -F resolve_oc_root >/dev/null 2>&1; then
    _oc_root="$(resolve_oc_root 2>/dev/null || echo '')"
  fi
  if [ -z "$_oc_root" ]; then
    _oc_root="$HOME/.openclaw"
    [ -d "/data/.openclaw" ] && _oc_root="/data/.openclaw"
  fi

  # $HOME/.openclaw covers the Docker /home/node layout (HOME is /home/node
  # there) and _oc_root covers the VPS /data layout, so neither is listed as a
  # literal -- every root below is derived from THIS box's own resolution.
  # ~/clawd and ~/.clawdbot are both LIVE workspace roots on real boxes (see
  # the TRAP 1 pre-clear note: one box's ~/.openclaw/workspace is a symlink
  # INTO ~/.clawdbot/workspace), and both hold measured .bak-unify populations.
  # K3: under a GIVEN pin whose bound home differs from $HOME, only roots
  # under the bound root are scanned — $HOME/clawd etc. are the LIVE homes and
  # must never be reclaimed by a copy run. Unpinned: unchanged.
  local _k3_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  local _k3_bound=""
  if [ -n "$_k3_pin" ]; then
    _k3_bound="${_k3_pin%/}"
    case "$_k3_pin" in */.openclaw) _k3_bound="${_k3_pin%/.openclaw}" ;; esac
    local _k3_bound_c _k3_home_c
    _k3_bound_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_k3_bound" 2>/dev/null)" || _k3_bound_c="$_k3_bound"
    _k3_home_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" || _k3_home_c="$HOME"
    [ "$_k3_bound_c" = "$_k3_home_c" ] && _k3_pin=""
  fi
  local _roots="" _r
  for _r in \
      "$_oc_root" \
      "$HOME/.openclaw" \
      "$HOME/clawd" \
      "$HOME/.clawdbot" \
      "${OC_WS_RESOLVED:-}" \
      "${WORKSPACE_DIR:-}"; do
    [ -n "$_r" ] || continue
    [ -d "$_r" ] || continue
    if [ -n "$_k3_pin" ]; then
      local _r_c
      _r_c="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_r" 2>/dev/null)" || _r_c="$_r"
      case "$_r_c" in
        "$_k3_bound_c"|"$_k3_bound_c"/*) : ;;
        *) echo "  [unify-reclaim] K3 pin: skipping root outside bound home $_k3_bound: $_r" >&2; continue ;;
      esac
    fi
    _roots="${_roots}${_r}
"
  done

  if [ -z "$_roots" ]; then
    echo "  [unify-reclaim] no existing root to scan -- nothing to do"
    return 0
  fi

  local _n=""
  _n="$(UNIFY_RECLAIM_KEEP="$_keep" UNIFY_RECLAIM_ROOTS="$_roots" python3 - 2>/dev/null <<'PYEOF' || echo ''
import os, re

keep  = int(os.environ.get("UNIFY_RECLAIM_KEEP", "3"))
roots = [r for r in os.environ.get("UNIFY_RECLAIM_ROOTS", "").split("\n") if r]

# The ONLY deletable shape. A live core file cannot match it.
PAT  = re.compile(r"^(?P<target>.+)\.bak-unify-\d{8}-\d{6}(?:-\d+)?$")
SKIP = (".git", "node_modules", ".venv", "venv", "__pycache__")

# Roots nest (the workspace usually lives INSIDE the OpenClaw root), so the
# same subtree is walked more than once. Collecting each group as a SET keyed
# on the real directory makes a second visit a no-op instead of doubling the
# list and over-deleting.
groups = {}
for root in roots:
    try:
        real = os.path.realpath(root)
    except OSError:
        continue
    if not os.path.isdir(real):
        continue
    for dirpath, dirnames, filenames in os.walk(real, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP]
        try:
            realdir = os.path.realpath(dirpath)
        except OSError:
            realdir = dirpath
        for fn in filenames:
            m = PAT.match(fn)
            if m:
                groups.setdefault((realdir, m.group("target")), set()).add(fn)

deleted = 0
for (parent, _target), nameset in groups.items():
    if keep and len(nameset) <= keep:
        continue
    names = sorted(nameset)         # %Y%m%d-%H%M%S sorts chronologically
    doomed = names if keep == 0 else names[:-keep]
    for n in doomed:
        p = os.path.join(parent, n)
        if not PAT.match(os.path.basename(p)):      # belt and braces
            continue
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        try:
            os.unlink(p)
            deleted += 1
        except OSError:
            pass
print(deleted)
PYEOF
)"
  case "$_n" in ''|*[!0-9]*) _n=0 ;; esac
  if [ "$_n" -gt 0 ]; then
    echo "  [unify-reclaim] RECLAIMED $_n orphaned/out-of-tree .bak-unify backup(s) (keep=$_keep)"
  else
    echo "  [unify-reclaim] nothing to reclaim (keep=$_keep)"
  fi
  return 0
}

# ----------------------------------------------------------
# BACKUPS-OUT-OF-DEPARTMENTS (2026-10-29). Repair tools used to leave their backup FOLDERS
# inside the live department tree (<dept>.bak-<tool>-<stamp>/ beside the real departments,
# <workspace>/.floor-backups/<stamp>/, <workspace>/departments-archive/<stamp>/): months old,
# hundreds of duplicate AGENTS.md / TOOLS.md copies that every scanner and refresher walked.
# Every roll, OUTSIDE the per-version .wired-<version> sentinel (and from the content-current
# exit, which skips the wiring loop), shared-utils/central_backup.py MOVES such folders (never
# deletes in the move; one atomic rename, so a move that cannot finish leaves the folder
# where it was) into the box's ONE central backup folder, <OpenClaw root>/backups on every
# platform (never ~/Downloads), outside every workspace, and keeps the newest
# $OPENCLAW_BACKUP_KEEP (default 3) runs per tool there. Idempotent: a second run finds nothing. A real department folder is
# never moved. The tool refuses to run as root (a root-owned folder on the node-owned volume
# blocks the next prune), so on a Docker box the roll must run as the box user, as it already
# does. ALWAYS returns 0: this must never be the thing that fails a roll.
# ----------------------------------------------------------
migrate_backups_out_of_departments() {
  local _cb="" _c
  for _c in "${SKILLS_DIR:-}/shared-utils/central_backup.py" \
            "${EXTRACTED_DIR:-}/shared-utils/central_backup.py" \
            "${_SCRIPT_DIR:-}/shared-utils/central_backup.py"; do
    if [ -f "$_c" ]; then _cb="$_c"; break; fi
  done
  if [ -z "$_cb" ]; then
    echo "  [backups-out] SKIP: shared-utils/central_backup.py not found"
    return 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    echo "  [backups-out] SKIP: no python3 on PATH"
    return 0
  fi
  # Same root rule as the rest of the roll when it is available; otherwise the tool applies
  # its own copy of that rule ($OPENCLAW_ROOT, /data/.openclaw, ~/.openclaw).
  local _oc_root="" _args=() _w
  if declare -F resolve_oc_root >/dev/null 2>&1; then
    _oc_root="$(resolve_oc_root 2>/dev/null || echo '')"
  fi
  [ -z "$_oc_root" ] || _args=(--root "$_oc_root")
  # K3: under a given pin, $HOME/clawd is the LIVE workspace — never migrate
  # backups out of it. The copy's clawd equivalent arrives via OC_WS_RESOLVED
  # (already retargeted) or the pinned root's clawd dir when present.
  local _bk_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  local _bk_clawd="$HOME/clawd"
  if [ -n "$_bk_pin" ]; then
    local _bk_bound="${_bk_pin%/}"
    case "$_bk_pin" in */.openclaw) _bk_bound="${_bk_pin%/.openclaw}" ;; esac
    local _bk_bc _bk_hc
    _bk_bc="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_bk_bound" 2>/dev/null)" || _bk_bc="$_bk_bound"
    _bk_hc="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" || _bk_hc="$HOME"
    if [ "$_bk_bc" != "$_bk_hc" ]; then
      _bk_clawd="$_bk_bound/clawd"
      [ -d "$_bk_clawd" ] || _bk_clawd=""
    fi
  fi
  for _w in "${OC_WS_RESOLVED:-}" "${WORKSPACE_DIR:-}" "$_bk_clawd"; do
    if [ -n "$_w" ] && [ -d "$_w" ]; then _args=(${_args[@]+"${_args[@]}"} --workspace "$_w"); fi
  done
  local _rc=0
  python3 "$_cb" migrate ${_args[@]+"${_args[@]}"} || _rc=$?
  case "$_rc" in
    0) ;;
    4) echo "  [backups-out] REFUSED: the updater is running as root. Nothing was moved; run it as the box user (docker exec -u node <container> ... on a Docker box)." ;;
    *) echo "  [backups-out] WARN: finished with rc=$_rc (see the lines above); the roll continues" ;;
  esac
  return 0
}

link_shared_core_files() {
  local CANON_DIR="${1:-}"

  # OC_ROOT resolver (false-negative #3 fix): reuse the SHARED /data-else-HOME
  # .openclaw detector so this orchestrator resolves the SAME root as the ZHC/
  # dept scripts. Located from the freshly-extracted / installed tree; every use
  # below keeps its identical inline fallback if the shared file is unavailable
  # in this context (so behavior is unchanged either way).
  local _cand _OC_ROOT_RESOLVER=""
  for _cand in \
    "${EXTRACTED_DIR:-}/shared-utils/resolve-oc-root.sh" \
    "${SKILLS_DIR:-}/shared-utils/resolve-oc-root.sh"; do
    if [ -n "$_cand" ] && [ -f "$_cand" ]; then _OC_ROOT_RESOLVER="$_cand"; break; fi
  done
  # shellcheck source=/dev/null
  [ -n "$_OC_ROOT_RESOLVER" ] && source "$_OC_ROOT_RESOLVER"

  # --- Resolve CANON_DIR (box's own default agent workspace) ---------------
  # Precedence mirrors obs_resolve_workspace / install.sh Step 10:
  #   per-agent main override -> agents.defaults.workspace -> ~/.openclaw/workspace.
  # We ALWAYS read THIS box's openclaw.json -- never a foreign/hardcoded path.
  # K3: under a GIVEN pin the config is the pinned copy's, not $HOME's live
  # config (the same root the announced resolver reads above).
  local OCJSON="$HOME/.openclaw/openclaw.json"
  [ -f "/data/.openclaw/openclaw.json" ] && OCJSON="/data/.openclaw/openclaw.json"
  local _lsc_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  if [ -n "$_lsc_pin" ]; then
    if [ -f "$_lsc_pin/openclaw.json" ]; then
      OCJSON="$_lsc_pin/openclaw.json"
    elif [ -f "$_lsc_pin/.openclaw/openclaw.json" ]; then
      OCJSON="$_lsc_pin/.openclaw/openclaw.json"
    fi
  fi
  # v21.3.1: this used to (a) call obs_resolve_workspace UNGUARDED -- a non-zero
  # aborts the whole updater under `set -euo pipefail` -- and (b) fall through to
  # a SILENT hardcoded <oc-root>/workspace when nothing resolved. CANON_DIR is
  # the symlink TARGET for the box's shared AGENTS.md/TOOLS.md/USER.md, so a
  # wrong guess here re-points real files at a path nobody named. Now: the one
  # announced resolver, and an unresolvable workspace REFUSES the whole
  # link-shared step (the caller already reports a warning + trips the step gate)
  # instead of linking into a guessed directory.
  if [ -z "$CANON_DIR" ]; then
    if ! oc_resolve_workspace_announced "link-shared CANON_DIR (symlink target for shared core files)"; then
      echo "  ✗ [link-shared] REFUSING to unify core files -- workspace unresolved (see above). No symlink was created or re-pointed." >&2
      return 1
    fi
    CANON_DIR="$OC_WS_RESOLVED"
  else
    echo "  [link-shared] CANON_DIR supplied by caller (explicit argument): $CANON_DIR"
  fi

  echo "  [link-shared] Zero-Human-Workforce file unification"
  echo "  [link-shared] CANON_DIR (this box's own canonical) = $CANON_DIR"
  mkdir -p "$CANON_DIR" 2>/dev/null || true

  # The canonical files must exist before we can link to them. touch ensures a
  # symlink target is always present (empty is fine; later wiring fills them).
  local f
  for f in AGENTS.md TOOLS.md USER.md; do
    [ -e "$CANON_DIR/$f" ] || { touch "$CANON_DIR/$f" 2>/dev/null || true; }
  done

  # Resolve CANON_DIR to an absolute, symlink-free real path so comparisons and
  # link targets are stable + correct.
  local CANON_REAL
  CANON_REAL="$(cd "$CANON_DIR" 2>/dev/null && pwd -P || echo "$CANON_DIR")"

  local TS
  TS="$(date +%Y%m%d-%H%M%S)"

  # ---- content-hash + stat helpers (N29 amendment: copy semantics) --------
  # _lsc_sha256 PATH -> sha256 hex digest on stdout, or empty if PATH is
  # missing/unreadable. PATH travels via an env var (never interpolated into
  # the python source) so paths with spaces/quotes are safe.
  _lsc_sha256() {
    # ONB-UNIFYORDER (per-file cost): starting python3 for every hash was most of the
    # ~1.2 s a department copy cost on a 16-core box (three starts per file: the
    # current copy, the canonical, the result). sha256sum / shasum give the
    # identical digest in a few milliseconds; python stays as the fallback and as
    # the answer whenever the fast tools print anything that is not a digest.
    local _fp="$1" _fh=""
    if [ -f "$_fp" ] && [ -r "$_fp" ]; then
      if command -v sha256sum >/dev/null 2>&1; then
        _fh="$(sha256sum -- "$_fp" 2>/dev/null)" || _fh=""
      elif command -v shasum >/dev/null 2>&1; then
        _fh="$(shasum -a 256 -- "$_fp" 2>/dev/null)" || _fh=""
      fi
      _fh="${_fh%% *}"
      if [[ "$_fh" =~ ^[0-9a-f]{64}$ ]]; then
        printf '%s' "$_fh"
        return 0
      fi
    fi
    LSC_HASH_PATH="$1" python3 -c '
import hashlib, os, sys
p = os.environ.get("LSC_HASH_PATH", "")
try:
    with open(p, "rb") as fh:
        data = fh.read()
    sys.stdout.write(hashlib.sha256(data).hexdigest())
except Exception:
    pass
' 2>/dev/null
  }

  # _lsc_mode_owner PATH -> "<mode>|<uid>:<gid>" for an existing file, or ""
  # if PATH doesn't exist. Tries BSD stat(1) syntax (Mac) then GNU stat(1)
  # syntax (Linux/VPS/Docker) -- the same fallback pattern already used
  # elsewhere in this file (see the INSTALL_FLAG age check above).
  _lsc_mode_owner() {
    local _p="$1" _m="" _o=""
    [ -e "$_p" ] || return 0
    # GNU first: GNU reads `-f FMT` as filesystem status and prints it before
    # failing (multi-line junk on Linux); BSD rejects -c with no stdout.
    _m="$(stat -c '%a' "$_p" 2>/dev/null || stat -f '%OLp' "$_p" 2>/dev/null)"
    [[ "$_m" =~ ^[0-7]+$ ]] || _m=""
    _o="$(stat -c '%u:%g' "$_p" 2>/dev/null || stat -f '%u:%g' "$_p" 2>/dev/null)"
    [[ "$_o" =~ ^[0-9]+:[0-9]+$ ]] || _o=""
    printf '%s|%s' "$_m" "$_o"
  }

  # _lsc_write_copy SRC DEST MODE OWNER [SRC_SHA256] -> atomically copy SRC's bytes to DEST
  # (same-directory temp file + rename, so a mid-write crash can never leave
  # DEST truncated), apply MODE/OWNER if given, then verify by hash. Prints
  # "OK" on a verified match, "FAIL" otherwise. Every step is guarded so this
  # never raises under `set -euo pipefail`.
  _lsc_write_copy() {
    local _src="$1" _dest="$2" _mode="$3" _owner="$4" _srchash="${5:-}"
    local _tmp="$_dest.tmp-unify-$$"
    if ! cp -f "$_src" "$_tmp" 2>/dev/null; then
      echo "FAIL"; return 0
    fi
    [ -n "$_mode" ] && chmod "$_mode" "$_tmp" 2>/dev/null
    [ -n "$_owner" ] && chown "$_owner" "$_tmp" 2>/dev/null
    local _tmphash
    _tmphash="$(_lsc_sha256 "$_tmp")"
    if ! mv -f "$_tmp" "$_dest" 2>/dev/null; then
      rm -f "$_tmp" 2>/dev/null
      echo "FAIL"; return 0
    fi
    # W4: callers pass the already-precomputed canonical digest (CANON_HASH_*)
    # as $5; hash SRC only when none was supplied. A stale/mismatched digest
    # still fails the verify below, exactly as a fresh hash mismatch did.
    [ -n "$_srchash" ] || _srchash="$(_lsc_sha256 "$_src")"
    if [ -n "$_tmphash" ] && [ "$_tmphash" = "$_srchash" ]; then
      echo "OK"
    else
      echo "FAIL"
    fi
  }

  # _lsc_prune_baks PATH -> echoes the number of old backups it deleted.
  # Keeps only the $UNIFY_BAK_KEEP newest <PATH>.bak-unify-<ts> siblings
  # (default 3; 0 keeps none), deleting oldest-first. The unify backup used to
  # be UNBOUNDED: a canonical file that differs between rolls leaves one
  # FULL-SIZE backup per agent per roll, forever. Measured live on a client Mac
  # Mini 2026-09-21: 25,604 AGENTS.md.bak-unify-* files / 4.3 GB across the
  # department tree, written daily since 2026-06-23, disk at 95%. Only this
  # target's OWN timestamped unify backups are ever touched -- nothing else is
  # deleted, and the newest $UNIFY_BAK_KEEP are always kept, so the
  # "never deleted" promise becomes "the last N are never deleted".
  # Timestamps are %Y%m%d-%H%M%S, so a lexicographic sort is chronological.
  # bash 3.2 / BSD-safe: no `head -n -N`, no associative arrays.
  _lsc_prune_baks() {
    local _p="$1" _keep="${UNIFY_BAK_KEEP:-3}" _pruned=0
    case "$_keep" in ''|*[!0-9]*) _keep=3 ;; esac
    # C5R: glob (shell-sorted lexicographic = chronological for %Y%m%d-%H%M%S stamps)
    # instead of ls|sort|wc|sed forks for every file on every roll.
    local _cands=() _g
    for _g in "$_p".bak-unify-*; do
      [ -e "$_g" ] || continue
      _cands+=("$_g")
    done
    local _cut=$(( ${#_cands[@]} - _keep )) _i=0
    if [ "$_cut" -le 0 ]; then echo 0; return 0; fi
    while [ "$_i" -lt "$_cut" ]; do
      if rm -f "${_cands[_i]}" 2>/dev/null; then _pruned=$((_pruned+1)); fi
      _i=$((_i+1))
    done
    echo "$_pruned"
    return 0
  }


  # Precompute each canonical file's hash ONCE (not per-workspace; this repo
  # targets bash 3.2 on Mac, so no associative arrays -- three scalars).
  # FAIL-OPEN: a canonical file that is missing/unreadable/EMPTY skips every
  # workspace for that filename entirely. Nothing is ever overwritten with
  # emptiness.
  local CANON_HASH_AGENTS="" CANON_HASH_TOOLS="" CANON_HASH_USER=""
  for f in AGENTS.md TOOLS.md USER.md; do
    local _ch=""
    if [ -s "$CANON_REAL/$f" ]; then
      _ch="$(_lsc_sha256 "$CANON_REAL/$f")"
    fi
    if [ -z "$_ch" ]; then
      echo "  ⛔ [link-shared] WARN: canonical $f is empty or unreadable at $CANON_REAL/$f -- leaving EVERY agent's existing copy of $f untouched (fail-open, no overwrite, no truncation)" >&2
    fi
    case "$f" in
      AGENTS.md) CANON_HASH_AGENTS="$_ch" ;;
      TOOLS.md)  CANON_HASH_TOOLS="$_ch" ;;
      USER.md)   CANON_HASH_USER="$_ch" ;;
    esac
  done

  # OC_ROOT: where $OC_ROOT/workspaces (command-center/<dept> ...) lives.
  # K3: under a GIVEN pin the shared resolver already honours it (explicit
  # operator pin wins); keep that. The bash-level candidate filter below
  # drops any registered workspace outside the bound home before the write
  # loop, so no edit to the byte-identical synced python is needed.
  local OC_ROOT
  if declare -F resolve_oc_root >/dev/null 2>&1 && OC_ROOT="$(resolve_oc_root)"; then
    :
  else
    OC_ROOT="$HOME/.openclaw"
    [ -d "/data/.openclaw" ] && OC_ROOT="/data/.openclaw"
  fi
  if [ -n "${_lsc_pin:-}" ]; then
    OC_ROOT="$_lsc_pin"
    export OC_ROOT
  fi
  local _LSC_OCJSON="$OCJSON"
  # >>> LSC-CANDIDATES-BEGIN (byte-identical in install.sh and update-skills.sh;
  # tests/unit/shared-core-entries-sync.test.sh compares the two copies, and the
  # python function inside against QC check 9.9)
  # Candidate workspaces = (a) every REGISTERED workspace: agents.entries{}
  # (current config shape, keyed by agent id), agents.list[] (legacy shape) and
  # agents.defaults.workspace, plus (b) a scan for agent-shaped folders under
  # <oc-root>/workspaces, <workspace>/agents, <workspace>/departments and THIS
  # box's own company tree. A registered workspace is a real agent: it is
  # refreshed like any other AND a missing core file is created for it. A folder
  # found only by the scan is refreshed when it already holds a core file; it
  # never gains one. The scan is python (os.walk), so a symlinked scan root is
  # walked and the skip rules can look at the parent folder; QC check 9.9 runs
  # the identical function.
  local WS_LIST_FILE REG_LIST_FILE REG_REAL_FILE
  WS_LIST_FILE="$(mktemp 2>/dev/null || echo "/tmp/link-shared-ws-$$.txt")"
  : > "$WS_LIST_FILE"
  REG_LIST_FILE="$(mktemp 2>/dev/null || echo "/tmp/link-shared-reg-$$.txt")"
  : > "$REG_LIST_FILE"
  REG_REAL_FILE="$(mktemp 2>/dev/null || echo "/tmp/link-shared-regreal-$$.txt")"
  : > "$REG_REAL_FILE"
  if command -v python3 >/dev/null 2>&1; then
    OC_JSON="$_LSC_OCJSON" LSC_CANON="$CANON_REAL" LSC_OC_ROOT="$OC_ROOT" \
      LSC_REG_OUT="$REG_LIST_FILE" LSC_WS_OUT="$WS_LIST_FILE" \
      python3 -I - <<'PYEOF' || echo "  WARN: [link-shared] the candidate scan failed (python error above); no workspace is synced this run" >&2
import fnmatch, json, os, re
# >>> LSC-PY-BEGIN (identical in install.sh, update-skills.sh and QC check 9.9;
# tests/unit/shared-core-entries-sync.test.sh compares the three copies)
# Skipped while scanning, at any depth: backup trees, hidden dirs, archives, vendored packages.
SKIP_ANY = (".*", "*.bak*", "*.backup*", "node_modules", "departments-archive")
# Skipped only INSIDE an agent workspace (the parent holds IDENTITY.md or SOUL.md):
# its own vendored skills, templates and tool checkouts. A real department that is
# merely NAMED like one of these (workspaces/command-center/templates) is kept.
SKIP_IN_AGENT = ("skills", "templates", "onboarding", "fleet-refresh", "codex-home")
# Skipped at depth 1 of <oc-root>/workspaces, where the roll keeps its own trees.
SKIP_TOP = ("onboarding", "fleet-refresh", "codex-home")


def _lsc_match(name, globs):
    return any(fnmatch.fnmatchcase(name, g) for g in globs)


def _lsc_is_agent(d):
    return os.path.exists(os.path.join(d, "IDENTITY.md")) or os.path.exists(os.path.join(d, "SOUL.md"))


def lsc_scan(root, workspaces_root=False):
    """Agent-shaped folders (they hold AGENTS.md, IDENTITY.md or SOUL.md) under root.
    os.walk starts from root even when root is itself a symlink."""
    found = []
    if not os.path.isdir(root):
        return found
    for cur, dirs, files in os.walk(root):
        agent = _lsc_is_agent(cur)
        keep = []
        for d in dirs:
            if _lsc_match(d, SKIP_ANY):
                continue
            if agent and _lsc_match(d, SKIP_IN_AGENT):
                continue
            if workspaces_root and cur == root and _lsc_match(d, SKIP_TOP):
                continue
            keep.append(d)
        dirs[:] = keep
        if not os.path.islink(cur) and any(os.path.exists(os.path.join(cur, f)) for f in ("AGENTS.md", "IDENTITY.md", "SOUL.md")):
            found.append(cur)
    return found


def lsc_candidates(cfg, canon_real, oc_root, env):
    """-> (registered workspaces, scan-found folders) for THIS box only.
    Registered = agents.entries{} (current shape), agents.list[] (legacy), agents.defaults.workspace.
    Scanned = <oc-root>/workspaces (incl. command-center/<dept>), <canon>/agents, <canon>/departments,
    and THIS box's own company tree(s) <company>/departments/<dept>/<role>, found the way
    materialize-dept-agents.sh finds them: the build state's companyRoot, then
    <master-files>/zero-human-company/<this box's slug>/departments. A company tree is scanned only
    when the box's own slug is known; another company's tree is never read (co-mingling guard)."""
    ag = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    ent = ag.get("entries") if isinstance(ag.get("entries"), dict) else {}
    lst = ag.get("list") if isinstance(ag.get("list"), list) else []
    dfl = ag.get("defaults") if isinstance(ag.get("defaults"), dict) else {}
    reg = []
    for e in list(ent.values()) + lst + [dfl]:
        ws = e.get("workspace") if isinstance(e, dict) else None
        if isinstance(ws, str) and ws.strip():
            reg.append(os.path.expanduser(ws.strip()))
    state = {}
    for d in (canon_real, env.get("OPENCLAW_WORKSPACE_PATH", ""), os.path.join(oc_root, "workspace"),
              os.path.expanduser("~/.openclaw/workspace"), "/data/.openclaw/workspace"):
        p = os.path.join(d, ".workforce-build-state.json") if d else ""
        if p and os.path.isfile(p):
            try:
                state = json.load(open(p))
            except (OSError, ValueError):
                state = {}
            break
    if not isinstance(state, dict):
        state = {}
    slug = env.get("COMPANY_SLUG") or state.get("companySlug") or state.get("clientSlug") or ""
    slug = slug.strip() if isinstance(slug, str) else ""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
        slug = ""
    roots = [(os.path.join(oc_root, "workspaces"), True),
             (os.path.join(canon_real, "agents"), False),
             (os.path.join(canon_real, "departments"), False)]
    croot = state.get("companyRoot")
    if isinstance(croot, str) and os.path.isabs(croot) and (not slug or os.path.basename(croot.rstrip("/")) == slug):
        roots.append((os.path.join(croot, "departments"), False))
    if slug:
        for mf in (env.get("MASTER_FILES_DIR", ""), env.get("OPENCLAW_MASTER_FILES_DIR", ""),
                   os.path.expanduser("~/Downloads/openclaw-master-files"), "/data/openclaw-master-files",
                   os.path.join(oc_root, "workspace"), canon_real):
            if mf:
                roots.append((os.path.join(mf, "zero-human-company", slug, "departments"), False))
    found, seen = [], set()
    for root, top in roots:
        key = os.path.realpath(root)
        if key not in seen:
            seen.add(key)
            found.extend(lsc_scan(root, top))
    return reg, found
# <<< LSC-PY-END
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
except Exception:
    cfg = {}
reg, found = lsc_candidates(cfg if isinstance(cfg, dict) else {}, os.environ["LSC_CANON"],
                            os.environ["LSC_OC_ROOT"], os.environ)
with open(os.environ["LSC_REG_OUT"], "a") as fh:
    fh.write("".join(p + "\n" for p in reg))
with open(os.environ["LSC_WS_OUT"], "a") as fh:
    fh.write("".join(p + "\n" for p in reg + found))
PYEOF
  fi
  # The registered set as real paths: the loop below tests membership against it.
  local _rw
  while IFS= read -r _rw; do
    _rw="$(printf '%s' "$_rw" | sed 's:/*$::')"
    if [ -n "$_rw" ] && [ -d "$_rw" ]; then
      (cd "$_rw" 2>/dev/null && pwd -P) >> "$REG_REAL_FILE" || true
    fi
  done < "$REG_LIST_FILE"
  # TOP1 (rerun5): a CUSTOM department folder is never a link-shared + HOTFIX-H2 at/under loop skip
  # candidate -- its own files are the client's and are never written
  # (backup, copy, migrate, create, prune all skipped). Detection is
  # evidence-conservative and NARROW: only folders that resolve from an
  # explicit build-state custom row (customDepartments / customKeeps /
  # departments rows whose slug is outside the shipped pool read from
  # department-groups.json) are excluded. Resolution mirrors the roster:
  # literal, <slug>-dept, singular-dept, then a decor-stripped key match --
  # at a departments root AND one level below it (the Mac shape
  # leadership-planning/daily-briefing-dept). Shipped folders, shipped
  # specialty role folders and unregistered legacy folders are untouched
  # by this guard and keep prior sync behavior exactly. When the shipped
  # table cannot be read, no folder is excluded here (fail-open; the
  # converter roster guard still protects custom heads).
  local CUSTOM_LIST_FILE
  CUSTOM_LIST_FILE="$(mktemp 2>/dev/null || echo "/tmp/link-shared-custom-$$.txt")"
  : > "$CUSTOM_LIST_FILE"
  if command -v python3 >/dev/null 2>&1; then
    LSC_CUSTOM_OUT="$CUSTOM_LIST_FILE" LSC_CANON="$CANON_REAL" LSC_OC_ROOT="$OC_ROOT" \
    LSC_SKILLS_DIR="${SKILLS_DIR:-}" \
    python3 -I - <<'PYEOF' || true
import json, os, re
def _key(name):
    v = re.sub(r"^dept[-_]|[-_]dept$", "", str(name or "").strip().lower())
    return re.sub(r"-{2,}", "-", v.replace("_", "-")).strip("-")
def _load_table():
    cands = []
    skills = os.environ.get("LSC_SKILLS_DIR", "")
    if skills:
        cands.append(os.path.join(skills, "23-ai-workforce-blueprint", "department-groups.json"))
    oc_root = os.environ.get("LSC_OC_ROOT", "")
    if oc_root:
        cands.append(os.path.join(oc_root, "skills", "23-ai-workforce-blueprint", "department-groups.json"))
    cands.append(os.path.expanduser("~/.openclaw/skills/23-ai-workforce-blueprint/department-groups.json"))
    cands.append("/data/.openclaw/skills/23-ai-workforce-blueprint/department-groups.json")
    for p in cands:
        try:
            data = json.load(open(p))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("departments"), dict):
            return data
    return None
def _shipped_pool(table):
    pool = set()
    for dept_id, dept in (table.get("departments") or {}).items():
        pool.add(_key(dept_id))
        for k in ("specialties", "industry", "library_only", "compatibility"):
            for n in dept.get(k) or ():
                pool.add(_key(n))
    for a, b in (table.get("aliases") or {}).items():
        pool.add(_key(a)); pool.add(_key(b))
    pool.discard("")
    return pool
PLACEHOLDER = {"no-custom-teams", "no-custom-team", "none", "n-a", "na", "no-teams", "no-team", "no-custom"}
def _load_state():
    canon = os.environ.get("LSC_CANON", "")
    oc_root = os.environ.get("LSC_OC_ROOT", "")
    for d in (canon, os.path.join(oc_root, "workspace") if oc_root else "", os.path.expanduser("~/.openclaw/workspace"), "/data/.openclaw/workspace"):
        p = os.path.join(d, ".workforce-build-state.json") if d else ""
        if p and os.path.isfile(p):
            try:
                data = json.load(open(p))
            except (OSError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}
    return {}
def _custom_slugs(state, pool):
    out = set()
    for key in ("customDepartments", "customKeeps"):
        for item in state.get(key) or ():
            slug = (item.get("slug") or item.get("id")) if isinstance(item, dict) else item
            slug = str(slug or "").strip()
            if slug and _key(slug) not in pool and _key(slug) not in PLACEHOLDER:
                out.add(slug)
    for row in state.get("departments") or ():
        if not isinstance(row, dict):
            continue
        if str(row.get("status", "")).lower() == "removed":
            continue
        slug = str(row.get("slug") or row.get("id") or "").strip()
        if slug and _key(slug) not in pool and _key(slug) not in PLACEHOLDER:
            out.add(slug)
    return out
def _resolve_folder(tree, slug):
    if not slug or _key(slug) in PLACEHOLDER:
        return None
    literal = os.path.join(tree, slug)
    if os.path.isdir(literal):
        return literal
    key = _key(slug)
    cands = [os.path.join(tree, slug + "-dept")]
    if key.endswith("s") and len(key) > 1:
        cands.append(os.path.join(tree, key[:-1] + "-dept"))
        cands.append(os.path.join(tree, key[:-1]))
    for c in cands:
        if os.path.isdir(c):
            return c
    targets = {key}
    if key.endswith("s") and len(key) > 1:
        targets.add(key[:-1])
    try:
        entries = sorted(os.listdir(tree))
    except OSError:
        return None
    for entry in entries:
        if _key(entry) in targets:
            cand = os.path.join(tree, entry)
            if os.path.isdir(cand):
                return cand
    return None
table = _load_table()
if table is not None:
    pool = _shipped_pool(table)
    state = _load_state()
    custom = set()
    roots = []
    canon = os.environ.get("LSC_CANON", "")
    oc_root = os.environ.get("LSC_OC_ROOT", "")
    for cand in (os.path.join(canon, "departments") if canon else "",
                 os.path.join(oc_root, "workspace", "departments") if oc_root else "",
                 os.path.join(oc_root, "departments") if oc_root else ""):
        if cand and os.path.isdir(cand) and cand not in roots:
            roots.append(cand)
    croot = state.get("companyRoot")
    if isinstance(croot, str) and os.path.isabs(croot):
        cand = os.path.join(croot, "departments")
        if os.path.isdir(cand) and cand not in roots:
            roots.append(cand)
    slug_env = os.environ.get("COMPANY_SLUG", "")
    if slug_env:
        for mf in (os.environ.get("MASTER_FILES_DIR", ""), os.path.expanduser("~/Downloads/openclaw-master-files"), "/data/openclaw-master-files"):
            if mf:
                cand = os.path.join(mf, "zero-human-company", slug_env, "departments")
                if os.path.isdir(cand) and cand not in roots:
                    roots.append(cand)
    for slug in _custom_slugs(state, pool):
        for root in roots:
            hit = _resolve_folder(root, slug)
            if hit:
                custom.add(os.path.realpath(hit))
            try:
                children = sorted(os.listdir(root))
            except OSError:
                children = []
            for child in children:
                parent = os.path.join(root, child)
                if os.path.isdir(parent):
                    hit2 = _resolve_folder(parent, slug)
                    if hit2:
                        custom.add(os.path.realpath(hit2))
    with open(os.environ["LSC_CUSTOM_OUT"], "a") as fh:
        fh.write("".join(p + "\n" for p in sorted(custom)))
PYEOF
  fi
  # <<< LSC-CANDIDATES-END

  local COPIED=0 MIGRATED=0 BACKED_UP=0 PRESERVED=0 SKIPPED_ANT=0 NOOP=0 FAILED=0 PRUNED=0 CREATED=0 CREATE_FAILED=0
  local _LSC_PRESERVE_LIST=""
  _LSC_PRESERVE_LIST="$(mktemp 2>/dev/null || echo "/tmp/link-shared-preserve-$$.txt")"
  : > "$_LSC_PRESERVE_LIST"

  # Dedup workspace list, then process each.
  # K3 pin containment (bash level; the synced python above is byte-identical
  # across install.sh/QC and stays untouched): under a GIVEN pin whose bound
  # home differs from $HOME, a candidate workspace outside the bound root
  # retargets to its copy equivalent or is skipped loudly — never written.
  local W
  while IFS= read -r W; do
    [ -n "$W" ] || continue
    W="$(printf '%s' "$W" | sed 's:/*$::')"   # strip trailing slashes
    [ -d "$W" ] || continue
    if [ -n "${_lsc_pin:-}" ]; then
      local _lsc_ret=""
      _lsc_ret="$W"
      if command -v _oc_ws_pin_retarget >/dev/null 2>&1; then
        _lsc_ret="$(_oc_ws_pin_retarget "$W" "$_lsc_pin" 2>/dev/null)" || _lsc_ret=""
      fi
      if [ -z "$_lsc_ret" ]; then
        echo "  [link-shared] K3 pin: skipping candidate workspace outside bound home: $W" >&2
        continue
      elif [ "$_lsc_ret" != "$W" ]; then
        echo "  [link-shared] K3 pinned workspace retarget: $W -> $_lsc_ret"
        W="$_lsc_ret"
        [ -d "$W" ] || continue
      fi
    fi

    # Resolve to absolute real path for a correct CANON comparison.
    local W_REAL
    W_REAL="$(cd "$W" 2>/dev/null && pwd -P || echo "$W")"

    # Skip the canonical workspace itself -- it OWNS the real files.
    if [ "$W_REAL" = "$CANON_REAL" ]; then
      continue
    fi

    # NESTED WORKFLOW AGENT EXEMPTION: never touch */workflows/*/agents/* micro-agents.
    case "$W_REAL/" in
      */workflows/*/agents/*)
        echo "  [link-shared] SKIP (nested workflow agent exempt): $W_REAL"
        SKIPPED_ANT=$((SKIPPED_ANT + 1))
        continue
        ;;
    esac

    # HOTFIX-H2/TOP1: never write into a custom department folder (skip at or under it).
    if [ -s "$CUSTOM_LIST_FILE" ]; then
      local _lsc_c
      while IFS= read -r _lsc_c; do
        [ -n "$_lsc_c" ] || continue
        case "$W_REAL/" in "$_lsc_c"/*) echo "  [link-shared] SKIP (custom department, own files never touched): $W_REAL" >&2; SKIPPED_ANT=$((SKIPPED_ANT + 1)); continue 2 ;; esac
      done < "$CUSTOM_LIST_FILE"
    fi

    # Registered (agents.entries / agents.list / agents.defaults) workspaces are
    # the box's real agents. A department ROLE folder (departments/<dept>/<role>)
    # follows the U053 disposition: no AGENTS.md there, ever.
    local W_IS_REG="no" W_IS_ROLE="no"
    if grep -Fxq -- "$W_REAL" "$REG_REAL_FILE" 2>/dev/null; then W_IS_REG="yes"; fi
    case "$W" in */departments/*/*) W_IS_ROLE="yes" ;; esac
    case "$W_REAL" in */departments/*/*) W_IS_ROLE="yes" ;; esac

    for f in AGENTS.md TOOLS.md USER.md; do
      local TARGET="$CANON_REAL/$f"
      local LINKPATH="$W_REAL/$f"

      # Resolve this file's precomputed canonical hash (no associative arrays
      # -- see the bash-3.2 note above). Empty means canonical was bad; the
      # fail-open warning already fired once above, so skip silently here.
      local TARGET_HASH=""
      case "$f" in
        AGENTS.md) TARGET_HASH="$CANON_HASH_AGENTS" ;;
        TOOLS.md)  TARGET_HASH="$CANON_HASH_TOOLS" ;;
        USER.md)   TARGET_HASH="$CANON_HASH_USER" ;;
      esac
      if [ -z "$TARGET_HASH" ]; then
        continue
      fi

      # canary-r4 G6: identical real files skip ENTIRELY -- no prune, no
      # backup, no copy. The backlog prune below still runs for every
      # non-identical branch (symlink, divergent, absent): a role folder
      # whose AGENTS.md was deleted (U053) still carries thousands of
      # backups and takes the absent path, so it must still be bounded.
      # A backup written further down prunes again, so a divergent set
      # still lands on exactly $UNIFY_BAK_KEEP.
      if [ -f "$LINKPATH" ] && [ ! -L "$LINKPATH" ]; then
        local _CUR_HASH_EARLY
        _CUR_HASH_EARLY="$(_lsc_sha256 "$LINKPATH")"
        if [ -n "$_CUR_HASH_EARLY" ] && [ "$_CUR_HASH_EARLY" = "$TARGET_HASH" ]; then
          NOOP=$((NOOP + 1))
          continue
        fi
        # C5R: cmp only when the hash tool gave no digest (C2d fallback); a non-empty
        # mismatching hash already proved divergence -- a second full read proved nothing.
        if [ -z "$_CUR_HASH_EARLY" ] && cmp -s "$LINKPATH" "$TARGET" 2>/dev/null; then
          NOOP=$((NOOP + 1))
          continue
        fi
      fi

      # BACKLOG PRUNE. Bound this target's existing .bak-unify set on EVERY
      # run, before deciding what to do with the file itself. Pruning only
      # after writing a NEW backup would never reach the case that actually
      # holds the fleet's 4.3 GB: a role folder whose AGENTS.md was since
      # deleted (U053 disposition) still carries thousands of backups and
      # takes the "absent -> leave absent" path below, so a roll would walk
      # straight past them forever. Here it covers every branch -- symlink,
      # identical, divergent and absent. A backup written further down prunes
      # again, so the set still lands on exactly $UNIFY_BAK_KEEP.
      local _NBACKLOG
      _NBACKLOG="$(_lsc_prune_baks "$LINKPATH")"
      case "$_NBACKLOG" in ''|*[!0-9]*) _NBACKLOG=0 ;; esac
      if [ "$_NBACKLOG" -gt 0 ]; then
        echo "  [link-shared] PRUNE $_NBACKLOG stale .bak-unify backup(s) for $LINKPATH (keep=${UNIFY_BAK_KEEP:-3})"
        PRUNED=$((PRUNED + _NBACKLOG))
      fi

      if [ -L "$LINKPATH" ]; then
        # MIGRATION: a symlink is a relic of the pre-amendment behavior, and
        # the runtime boundary guard rejects it at read time regardless of
        # what it points to. Replace with a verified real copy, always.
        local CUR
        CUR="$(readlink "$LINKPATH" 2>/dev/null || echo '')"
        local MODE_OWNER
        MODE_OWNER="$(_lsc_mode_owner "$TARGET")"   # no real prior file to inherit mode from -- mirror canonical's own
        local M_MODE="${MODE_OWNER%%|*}" M_OWNER="${MODE_OWNER#*|}"
        rm -f "$LINKPATH" 2>/dev/null
        if [ "$(_lsc_write_copy "$TARGET" "$LINKPATH" "$M_MODE" "$M_OWNER" "$TARGET_HASH")" = "OK" ]; then
          echo "  [link-shared] MIGRATE (symlink -> copy) $LINKPATH (was -> $CUR)"
          MIGRATED=$((MIGRATED + 1))
        else
          echo "  ✗ [link-shared] WARN: verified copy FAILED for $LINKPATH (was a symlink -> $CUR) -- see above" >&2
          FAILED=$((FAILED + 1))
        fi

      elif [ -f "$LINKPATH" ]; then
        # A REAL file. Idempotent fast path: already byte-identical to
        # canonical -> no-op. No rewrite, no backup churn.
        # C5R: identical-or-divergent already proven by the early hash above (one read).

        # DIVERGENT: back it up (NEVER delete), preserve unique content into
        # this agent's OWN IDENTITY.md (additive only), then overwrite with
        # canonical content -- as a real file, not a symlink.
        local BAK="$LINKPATH.bak-unify-$TS"
        if cp -p "$LINKPATH" "$BAK" 2>/dev/null; then
          echo "  [link-shared] BACKUP $LINKPATH -> $BAK"
          BACKED_UP=$((BACKED_UP + 1))
          # Bound the backup set for THIS target (see _lsc_prune_baks).
          local _NPRUNED
          _NPRUNED="$(_lsc_prune_baks "$LINKPATH")"
          case "$_NPRUNED" in ''|*[!0-9]*) _NPRUNED=0 ;; esac
          if [ "$_NPRUNED" -gt 0 ]; then
            echo "  [link-shared] PRUNE $_NPRUNED stale .bak-unify backup(s) for $LINKPATH (keep=${UNIFY_BAK_KEEP:-3})"
            PRUNED=$((PRUNED + _NPRUNED))
          fi
        else
          echo "  [link-shared] WARN: backup failed for $LINKPATH -- leaving file untouched"
          continue
        fi

        # C5R: preserve deferred to ONE batched python pass after the loops (below).
        # The .bak-unify copy just written holds the divergent bytes verbatim.
        local AGENT_NAME
        AGENT_NAME="$(basename "$W_REAL")"
        local ARCHFILE="$W_REAL/identity-archive/PRESERVED.$TS.md"
        printf '%s\t%s\t%s\t%s\n' "$BAK" "$ARCHFILE" "$AGENT_NAME" "$f" >> "$_LSC_PRESERVE_LIST"

        # Overwrite with a verified real copy of canonical content, preserving
        # this agent's existing mode/ownership (captured BEFORE the rewrite).
        local MODE_OWNER
        MODE_OWNER="$(_lsc_mode_owner "$LINKPATH")"
        local M_MODE="${MODE_OWNER%%|*}" M_OWNER="${MODE_OWNER#*|}"
        if [ "$(_lsc_write_copy "$TARGET" "$LINKPATH" "$M_MODE" "$M_OWNER" "$TARGET_HASH")" = "OK" ]; then
          echo "  [link-shared] COPY $LINKPATH <- $TARGET (canonical)"
          COPIED=$((COPIED + 1))
        else
          echo "  ✗ [link-shared] WARN: verified copy FAILED for $LINKPATH -- original is safe in $BAK" >&2
          FAILED=$((FAILED + 1))
        fi

      else
        # ABSENT. A REGISTERED agent workspace gets the master copy (one rulebook
        # for every agent). A folder found only by the scan stays absent (no
        # churn). A department ROLE folder never gets an AGENTS.md (U053).
        if [ "$W_IS_REG" = "yes" ] && [ ! -e "$LINKPATH" ] \
           && { [ "$f" != "AGENTS.md" ] || [ "$W_IS_ROLE" != "yes" ]; }; then
          local CMO CM_MODE CM_OWNER
          CMO="$(_lsc_mode_owner "$TARGET")"
          CM_MODE="${CMO%%|*}"; CM_OWNER="${CMO#*|}"
          if [ "$(_lsc_write_copy "$TARGET" "$LINKPATH" "$CM_MODE" "$CM_OWNER" "$TARGET_HASH")" = "OK" ]; then
            echo "  [link-shared] CREATE $LINKPATH <- $TARGET (registered agent had none)"
            CREATED=$((CREATED + 1))
          else
            echo "  ✗ [link-shared] WARN: verified create FAILED for $LINKPATH (this workspace never had the file, so the roll is not blocked; fix its permissions and re-run)" >&2
            CREATE_FAILED=$((CREATE_FAILED + 1))
          fi
        fi
      fi
    done
  done < <(sort -u "$WS_LIST_FILE")

  # C5R batch preserve: one python pass over every divergent backup.
  if [ -s "$_LSC_PRESERVE_LIST" ] && command -v python3 >/dev/null 2>&1; then
    local _plines=""
    _plines="$(LSC_PRESERVE_LIST="$_LSC_PRESERVE_LIST" CANON_DIR="$CANON_REAL" TS="$TS" python3 -I - <<'PYEOF' 2>/dev/null || true
import glob, hashlib, os, re, sys
# C5R: one pass over all divergent backups this run (was one python3 spawn per file).
lst = os.environ["LSC_PRESERVE_LIST"]; canon_dir = os.environ["CANON_DIR"]; ts = os.environ["TS"]
shared_parts = []
for _n in ("AGENTS.md", "TOOLS.md", "USER.md"):
    try: shared_parts.append(open(os.path.join(canon_dir, _n), encoding="utf-8", errors="replace").read())
    except Exception: pass
shared_text = "\n\n".join(shared_parts)
_NOTICE = re.compile(
    r'(?m)^## UPDATE PENDING -- Skill Update to [^\n]*\n'
    r'(?:(?!^## UPDATE PENDING)[\s\S])*?'
    r'^### When the GATE passes\n'
    r'- This section is removed AUTOMATICALLY by the next update-skills\.sh run\. Leave it alone\.\n'
    r'- Optional: add one line to MEMORY\.md under "## System Updates":\n'
    r'  "[^\n]* update applied on [^\n]*\. Verification gate PASSED\. Skills activated: [^\n]*"(?:\n|\Z)')
for line in open(lst, encoding="utf-8", errors="replace").read().splitlines():
    if not line.strip(): continue
    bak, archf, agent, fname = line.split("\t")
    try: src_text = open(bak, encoding="utf-8", errors="replace").read()
    except Exception: continue
    src_text = _NOTICE.sub("", src_text)
    blocks, cur = [], []
    for _l in src_text.splitlines():
        if _l.strip() == "":
            if cur: blocks.append("\n".join(cur)); cur = []
        else: cur.append(_l)
    if cur: blocks.append("\n".join(cur))
    unique = [b for b in blocks if b.strip() and b.strip() not in shared_text]
    if "rr-operator-support:v1" in src_text: unique = []
    done = set()
    _marker = re.compile(r"<!-- PRESERVED FROM " + re.escape(agent) + " " + re.escape(fname) + r" \(unification [^)]*\)(?: blocks=([0-9a-f,]+))? -->")
    idf = os.path.join(os.path.dirname(os.path.dirname(archf)), "IDENTITY.md")
    _texts = []
    if os.path.isfile(idf):
        try: _texts.append(open(idf, encoding="utf-8", errors="replace").read())
        except Exception: pass
    for _p in sorted(glob.glob(os.path.join(os.path.dirname(archf), "PRESERVED.*.md"))):
        try: _texts.append(open(_p, encoding="utf-8", errors="replace").read())
        except Exception: pass
    for _text in _texts:
        for m in _marker.finditer(_text):
            if m.group(1): done.update(m.group(1).split(","))
    fresh = []
    for b in unique:
        h = hashlib.sha256(b.strip().encode("utf-8")).hexdigest()[:16]
        if h not in done: fresh.append((h, b))
    if fresh:
        os.makedirs(os.path.dirname(archf), exist_ok=True)
        _first = not os.path.exists(archf)
        with open(archf, "a", encoding="utf-8") as fh:
            if not _first: fh.write("\n")
            fh.write("<!-- PRESERVED FROM %s %s (unification %s) blocks=%s -->\n" % (agent, fname, ts, ",".join(h for h, _ in fresh)) + "\n\n".join(b for _, b in fresh) + "\n")
        sys.stdout.write("PRESERVE\t" + archf + "\t" + agent + "\t" + fname + "\n")
PYEOF
)"
    if [ -n "$_plines" ]; then
      while IFS="$(printf '\t')" read -r _pk _parch _pagent _pf; do
        [ "$_pk" = "PRESERVE" ] || continue
        echo "  [link-shared] PRESERVE unique $_pf content -> $_parch (never IDENTITY.md)"
        PRESERVED=$((PRESERVED + 1))
      done <<EOF
$_plines
EOF
    fi
  fi
  rm -f "$_LSC_PRESERVE_LIST" 2>/dev/null || true

  rm -f "$WS_LIST_FILE" "$REG_LIST_FILE" "$REG_REAL_FILE" "$CUSTOM_LIST_FILE" 2>/dev/null || true

  echo "  [link-shared] done: copied=$COPIED migrated=$MIGRATED backed-up=$BACKED_UP preserved=$PRESERVED workflow-agent-skipped=$SKIPPED_ANT pruned=$PRUNED created=$CREATED create-failed=$CREATE_FAILED already-ok=$NOOP failed=$FAILED"
  echo "  [link-shared] IDENTITY/SOUL/MEMORY/HEARTBEAT left as each agent's OWN files (per-agent, not shared)."

  if [ "$FAILED" -gt 0 ]; then
    echo "  ✗ [link-shared] WARN: $FAILED verified-write failure(s) -- see WARN lines above; every original is preserved (backup or left untouched)" >&2
    return 1
  fi
  return 0
}

# >>> TRAP1-PRECLEAR-BEGIN  (extracted verbatim by scripts/test-updater-traps-1-and-3.sh)
# ----------------------------------------------------------
# TRAP 1 (canary 2026-07-19) -- SAFE .clawdbot relic pre-clear
# ----------------------------------------------------------
# BACKGROUND. OpenClaw 2026.7.1 tightened its startup-migration gate: it fatally
# refuses to start the gateway when a box carries a stale
# <ocroot>/plugins/installs.json or a leftover ~/.clawdbot directory. The
# documented remedy was a hand-typed pre-clear -- literally
#   mv ~/.clawdbot ~/.clawdbot.bak-pre-2026.7.1
# run on every box "before any fleet-wide roll", on the ASSUMPTION that
# ~/.clawdbot is always a dead relic of the clawdbot->OpenClaw rename.
#
# THAT ASSUMPTION IS FALSE ON AT LEAST ONE REAL BOX. A live canary run found a
# box where ~/.openclaw/workspace is a SYMLINK pointing INTO ~/.clawdbot/workspace,
# making ~/.clawdbot the box's LIVE workspace root (agent workspaces declared in
# openclaw.json, the departments tree, heartbeat state, files written the same
# day). Running the documented `mv` there would have dangled the symlink and
# taken the box down. The pre-clear must therefore NEVER be a blind move.
#
# TWO CHANGES ARE MADE HERE:
#
#  1) DETECT BEFORE MOVING, AND FAIL CLOSED. Nothing is renamed until this box
#     has been proven NOT to depend on .clawdbot. Any live signal -- a symlink
#     resolving into it, an openclaw.json path referencing it, a non-empty
#     workspace/ inside it, a file written in the last 30 days, or simply an
#     inability to check -- refuses the pre-clear loudly and exits non-zero.
#     Ambiguity counts as LIVE. We would rather halt a roll than dangle a box.
#
#  2) IT DOES NOT RUN BY DEFAULT. The pre-clear exists to survive an OpenClaw
#     BINARY version bump to 2026.7.1. This updater performs no such bump: it
#     contains no `npm install -g openclaw`, no `openclaw@<version>`, no
#     `openclaw update/upgrade`, no docker pull, and neither platform bootstrap
#     (platform/mac/bootstrap.sh, platform/vps/bootstrap.sh) installs the binary
#     either. A normal `update-skills.sh` run therefore cannot trigger the
#     2026.7.1 gate, so running a destructive pre-clear on every update would be
#     pure downside. It is opt-in only:
#         bash update-skills.sh --preclear-check        # report only, never moves
#         bash update-skills.sh --preclear-2026-7-1     # move, only if provably safe
#         OPENCLAW_PRECLEAR_2026_7_1=1 bash update-skills.sh   # same as above
#
# Exit codes for the pre-clear modes: 0 = clean (or nothing to do), 3 = REFUSED
# (a live signal was found, or liveness could not be determined). 3 is distinct
# so a fleet driver can tell "this box is fine" from "this box needs a human".
#
# Both layouts are covered: Mac ($HOME/.openclaw) and VPS/Docker, where the
# OpenClaw home may be /data/.openclaw or /home/node/.openclaw. No single path
# is assumed -- every candidate root that exists is inspected.
# ----------------------------------------------------------

# Absolute, symlink-resolved path. Portable: macOS has no `readlink -f` and may
# have no `realpath`, so python3 first, then a cd/pwd -P fallback.
_pc_realpath() {
  local p="${1:-}" out="" d b
  [ -n "$p" ] || return 0
  if command -v python3 >/dev/null 2>&1; then
    out="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$p" 2>/dev/null || true)"
  fi
  if [ -z "$out" ] && [ -d "$p" ]; then
    out="$( cd "$p" 2>/dev/null && pwd -P || true )"
  fi
  if [ -z "$out" ]; then
    d="$(dirname "$p")"; b="$(basename "$p")"
    if [ -d "$d" ]; then
      out="$( cd "$d" 2>/dev/null && pwd -P || true )"
      [ -n "$out" ] && out="$out/$b"
    fi
  fi
  printf '%s\n' "$out"
}

# Every OpenClaw home this box could be using, deduped, existing dirs only.
# Mac: $HOME/.openclaw. VPS/Docker: /data/.openclaw or /home/node/.openclaw
# (container images differ) -- we never assume which.
_pc_openclaw_homes() {
  local h seen=""
  # K3: under a GIVEN pin whose bound home differs from $HOME, only the pinned
  # home is probed — the live $HOME/.openclaw must not be read as the copy's.
  local _pc_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  if [ -n "$_pc_pin" ]; then
    local _pc_bound="${_pc_pin%/}"
    case "$_pc_pin" in */.openclaw) _pc_bound="${_pc_pin%/.openclaw}" ;; esac
    local _pc_bc _pc_hc
    _pc_bc="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$_pc_bound" 2>/dev/null)" || _pc_bc="$_pc_bound"
    _pc_hc="$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" || _pc_hc="$HOME"
    if [ "$_pc_bc" != "$_pc_hc" ] && [ -d "$_pc_pin" ]; then
      printf '%s\n' "$_pc_pin"
      return 0
    fi
  fi
  for h in "${OC_CONFIG:-}" "$HOME/.openclaw" /data/.openclaw /home/node/.openclaw /root/.openclaw; do
    [ -n "$h" ] || continue
    [ -d "$h" ] || continue
    case " $seen " in *" $h "*) continue ;; esac
    seen="$seen $h"
    printf '%s\n' "$h"
  done
}

# Every .clawdbot root this box could be carrying: the sibling of each OpenClaw
# home, plus $HOME/.clawdbot. Existing paths only.
_pc_clawdbot_roots() {
  local h c seen=""
  { _pc_openclaw_homes | while IFS= read -r h; do dirname "$h"; done; printf '%s\n' "$HOME"; } 2>/dev/null \
  | while IFS= read -r c; do
      [ -n "$c" ] || continue
      printf '%s/.clawdbot\n' "$c"
    done \
  | while IFS= read -r c; do
      [ -e "$c" ] || continue
      case " $seen " in *" $c "*) continue ;; esac
      seen="$seen $c"
      printf '%s\n' "$c"
    done
}

# Liveness verdict for ONE .clawdbot root.
#   prints one "  - <reason>" line per live signal found
#   returns 0 = LIVE (do not touch), 1 = no live signal found
# Fails CLOSED: if a check cannot be performed, that is itself a live signal.
_pc_clawdbot_is_live() {
  local root="${1:-}" live=1 root_real="" home ocjson link target n

  [ -n "$root" ] || { echo "  - empty path passed to liveness check (cannot verify)"; return 0; }

  # F. The root is itself a symlink -> renaming it moves a link, not the data,
  # and the data it points at may be live. Never guess.
  if [ -L "$root" ]; then
    echo "  - $root is itself a SYMLINK (target not inspected) -- refusing to move a link"
    live=0
  fi

  root_real="$(_pc_realpath "$root")"
  if [ -z "$root_real" ]; then
    echo "  - could not resolve a real path for $root (cannot verify it is dead)"
    return 0
  fi

  # E. Unreadable -> cannot verify -> treat as live.
  if [ ! -r "$root" ]; then
    echo "  - $root is not readable by this user (cannot verify it is dead)"
    live=0
  fi

  # A. Any symlink under any OpenClaw home that resolves INTO .clawdbot.
  #    This is exactly the operator-Mac case: ~/.openclaw/workspace -> ~/.clawdbot/workspace.
  while IFS= read -r home; do
    [ -n "$home" ] || continue
    while IFS= read -r link; do
      [ -n "$link" ] || continue
      target="$(_pc_realpath "$link")"
      [ -n "$target" ] || continue
      case "$target" in
        "$root_real"|"$root_real"/*)
          echo "  - $link is a symlink resolving into $root_real (moving it would DANGLE this link)"
          live=0
          ;;
      esac
    done < <(find "$home" -maxdepth 2 -type l -print 2>/dev/null || true)
  done < <(_pc_openclaw_homes)

  # B. openclaw.json referencing paths under .clawdbot (declared agent
  #    workspaces, skills.path, scripts, secrets...). COUNT ONLY is printed --
  #    openclaw.json holds credentials under env.vars and is never dumped.
  while IFS= read -r home; do
    ocjson="$home/openclaw.json"
    [ -f "$ocjson" ] || continue
    n=""
    if command -v python3 >/dev/null 2>&1; then
      n="$(OCJ="$ocjson" ROOTR="$root_real" python3 - <<'PYEOF' 2>/dev/null || true
import json, os
hits = 0
root = os.environ["ROOTR"]
def walk(node):
    global hits
    if isinstance(node, str):
        if "/.clawdbot" in node or node == root or node.startswith(root + "/"):
            hits += 1
    elif isinstance(node, dict):
        for v in node.values():
            walk(v)
    elif isinstance(node, list):
        for v in node:
            walk(v)
try:
    walk(json.load(open(os.environ["OCJ"])))
    print(hits)
except Exception:
    print("ERR")
PYEOF
)"
    else
      # No python3: count matching LINES only. Never print the matched text.
      n="$(grep -c -F -- '.clawdbot' "$ocjson" 2>/dev/null || echo 0)"
    fi
    if [ "$n" = "ERR" ] || [ -z "$n" ]; then
      echo "  - could not parse $ocjson to check for .clawdbot references (cannot verify it is dead)"
      live=0
    elif [ "$n" -gt 0 ] 2>/dev/null; then
      echo "  - $ocjson contains $n path reference(s) under .clawdbot (values withheld)"
      live=0
    fi
  done < <(_pc_openclaw_homes)

  # C. A non-empty workspace/ inside .clawdbot -- structural evidence this root
  #    is being used as a workspace root, not a config relic.
  if [ -d "$root/workspace" ]; then
    n="$(find "$root/workspace" -maxdepth 1 -mindepth 1 -print 2>/dev/null | head -n 20 | wc -l | tr -d ' ' || true)"
    if [ -n "$n" ] && [ "$n" -gt 0 ] 2>/dev/null; then
      echo "  - $root/workspace exists and is NOT empty ($n+ entries) -- this looks like a live workspace root"
      live=0
    fi
  fi

  # D. Anything written in the last 30 days. A true relic is cold.
  #    maxdepth caps runtime on trees with dozens of agent workspaces; live
  #    boxes write near the top (heartbeat state, session files) well inside it.
  n="$(find "$root" -maxdepth 6 -type f -mtime -30 -print 2>/dev/null | head -n 1 || true)"
  if [ -n "$n" ]; then
    echo "  - $root contains file(s) modified in the last 30 days (e.g. $n) -- not a cold relic"
    live=0
  fi

  return $live
}

# mode: "check" (report only, never mutates) | "apply" (rename, only if proven safe)
preclear_2026_7_1() {
  local mode="${1:-check}"
  local refused=0 found=0 root home reasons ts is_live
  ts="$(date +%Y%m%d-%H%M%S)"

  echo ""
  echo "============================================"
  echo "   OpenClaw 2026.7.1 relic pre-clear (${mode})"
  echo "============================================"
  echo "  NOTE: this updater performs NO OpenClaw binary upgrade, so a normal"
  echo "        update run never trips the 2026.7.1 startup gate. This step is"
  echo "        opt-in and is only needed immediately before a version roll."
  echo ""

  # ---- PASS 1: detect only. Nothing is mutated until every root is cleared. ----
  while IFS= read -r root; do
    [ -n "$root" ] || continue
    found=1
    echo "  [preclear] inspecting $root"
    # ONE call: capture the evidence lines and the verdict together.
    # _pc_clawdbot_is_live returns 0 = LIVE, 1 = no live signal.
    is_live=0
    reasons="$(_pc_clawdbot_is_live "$root")" || is_live=1
    if [ "$is_live" = "0" ]; then
      refused=1
      echo ""
      echo "  ################################################################"
      echo "  ##  PRE-CLEAR REFUSED -- .clawdbot IS LIVE ON THIS BOX         ##"
      echo "  ################################################################"
      echo "  ##  Path : $root"
      echo "  ##  This box uses .clawdbot as a LIVE workspace/state root."
      echo "  ##  The documented 'mv ~/.clawdbot ~/.clawdbot.bak' pre-clear"
      echo "  ##  WAS NOT RUN. Running it would dangle live symlinks and/or"
      echo "  ##  orphan declared agent workspaces and take this box down."
      echo "  ##"
      echo "  ##  Evidence:"
      printf '%s\n' "$reasons" | sed 's/^/  ##  /'
      echo "  ##"
      echo "  ##  DO NOT roll this box to OpenClaw 2026.7.1 yet. A human must"
      echo "  ##  first migrate the live data OFF .clawdbot (relocate the"
      echo "  ##  workspace and repoint openclaw.json + symlinks at the real"
      echo "  ##  OpenClaw home), then re-run --preclear-check."
      echo "  ################################################################"
      echo ""
    else
      echo "  [preclear] no live signal found for $root"
    fi
  done < <(_pc_clawdbot_roots)

  # A stale plugins/installs.json is the OTHER half of the 2026.7.1 gate. It is
  # only ever renamed (never deleted) and only when the .clawdbot half cleared,
  # so a refused run leaves the box in exactly the state it started in.
  while IFS= read -r home; do
    [ -f "$home/plugins/installs.json" ] && { found=1; echo "  [preclear] found stale relic: $home/plugins/installs.json"; }
  done < <(_pc_openclaw_homes)

  if [ "$found" = "0" ]; then
    echo "  [preclear] no 2026.7.1 relics on this box -- nothing to do."
    return 0
  fi

  if [ "$refused" = "1" ]; then
    echo "  [preclear] RESULT: REFUSED (exit 3). Nothing was moved."
    return 3
  fi

  if [ "$mode" != "apply" ]; then
    echo "  [preclear] RESULT: SAFE to pre-clear. Re-run with --preclear-2026-7-1 to apply."
    return 0
  fi

  # ---- PASS 2: apply. Only reached when every root cleared detection. ----
  while IFS= read -r root; do
    [ -n "$root" ] || continue
    if mv "$root" "${root}.bak-pre-2026.7.1-${ts}" 2>/dev/null; then
      echo "  [preclear] renamed $root -> ${root}.bak-pre-2026.7.1-${ts}"
    else
      echo "  [preclear] ERROR: failed to rename $root -- leaving it in place" >&2
      refused=1
    fi
  done < <(_pc_clawdbot_roots)

  while IFS= read -r home; do
    [ -f "$home/plugins/installs.json" ] || continue
    if mv "$home/plugins/installs.json" "$home/plugins/installs.json.bak-pre-2026.7.1-${ts}" 2>/dev/null; then
      echo "  [preclear] renamed $home/plugins/installs.json -> installs.json.bak-pre-2026.7.1-${ts}"
    else
      echo "  [preclear] ERROR: failed to rename $home/plugins/installs.json" >&2
      refused=1
    fi
  done < <(_pc_openclaw_homes)

  if [ "$refused" = "1" ]; then
    echo "  [preclear] RESULT: INCOMPLETE (exit 3). Do not roll this box." >&2
    return 3
  fi
  echo "  [preclear] RESULT: pre-clear complete. Relics renamed, not deleted."
  return 0
}
# <<< TRAP1-PRECLEAR-END

# ----------------------------------------------------------
# LEGACY `agents.list` SCHEMA DETECTOR  (v22.0.8)
# ----------------------------------------------------------
# WHAT: reports whether this box's openclaw.json still carries the legacy
# `agents.list` array, and routes a migration request to the one procedure that
# can actually perform it (scripts/oc-atomic-upgrade.sh). It is a DETECTOR and a
# DISPATCHER — it never migrates a config itself, and on the roll path it never
# blocks. Both of those are deliberate; see the two numbered points below.
#
# THE LANDMINE. The 2026.7.2-beta line REJECTS that key outright:
#
#     Gateway failed to start: Invalid config at ~/.openclaw/openclaw.json:
#     agents: Unrecognized key: "list"
#
# The gateway exits 78 (EX_CONFIG) about 0.4s after launch. The shipped
# LaunchAgent sets KeepAlive with ThrottleInterval=10, so launchd respawns it
# every ~11s, forever. One affected box booted 701 times in 10 days before the
# crash-loop breaker latched channel auto-start OFF — at which point the box was
# COMPLETELY DARK: nothing in, nothing out, and 24 queued deliveries permanently
# lost.
#
# AND IT WAS SILENT. That LaunchAgent wrote StandardErrorPath = /dev/null, so
# the startup exception was DISCARDED — it survived only in
# /tmp/openclaw/openclaw-<date>.log. Ten days of investigation walked straight
# past the actual error for exactly that reason. (The plist defect is fixed
# separately, but a box provisioned before that fix still throws its startup
# errors away, so this gate must never depend on reading a gateway log.)
#
# WHY A *PRE*-UPGRADE GATE AND NOT A HEALTH CHECK. The key is harmless on
# 2026.7.1-2 — a box carrying it runs fine and looks completely healthy right up
# to the moment a version change moves it onto the beta line. By the time a
# health check could see the crash-loop, the client is already dark. The only
# useful place to look is BEFORE the box moves. At least one live box still
# carries this key today, safe only because of the line it happens to be on.
#
# WHY HERE (placement is load-bearing, same reason as heal_weekly_cron_updater
# and reap_dead_skill_manifest above): every exit path below the UPDATE-PENDING
# prompt and the version gate is an `exit 0`. A box carrying `agents.list` is
# precisely an ALREADY-POISONED box, i.e. exactly the box that reaches those
# early exits and would otherwise never be inspected. This call must stay above
# both of them.
#
# ⚠️ THIS GATE DOES NOT MIGRATE, AND IT NO LONGER BLOCKS THE ROLL. Both of
# those are corrections of a defect this gate shipped with, and the reasons are
# the whole point of this comment.
#
# (a) `openclaw doctor --fix` CANNOT PERFORM THIS MIGRATION. The first version
#     of this gate called it, because the gateway's own error text prescribes
#     it. Measured on 12 boxes: the config's SHA-256 was BYTE-IDENTICAL before
#     and after. `openclaw config schema` on 2026.7.1 / 2026.7.1-2 reports the
#     `agents` properties as exactly ["defaults","list"] — there is no `entries`
#     for it to migrate TO. It also has a measured SIDE EFFECT: on one box it
#     silently rewrote `agents.defaults.models` pins. So the old migrate path
#     could only ever fail its own re-validation, and it risked model pins to do
#     it. It is gone.
#
# (b) A SKILL ROLL IS NOT A VERSION CHANGE, SO REFUSING ONE PROTECTS NOTHING.
#     This updater installs no binary: it contains no `npm install -g openclaw`,
#     no `openclaw@<version>`, no `openclaw update/upgrade`, no docker pull (see
#     the note above preclear_2026_7_1, which says the same thing for the same
#     reason). The legacy key is harmless on the line these boxes are on. But
#     the earlier gate exited 78 on detection — which froze the roll on 35 of 38
#     boxes, AND the roll is the very thing that delivers scripts/ to a box
#     (deliver_canonical_scripts_tree, below this call). The gate was therefore
#     blocking the only delivery vehicle for its own fix: a deadlock in which
#     the tool that repairs the fleet can never reach the fleet.
#
#     So on a legacy box this gate now WARNS LOUDLY, records a marker, and lets
#     the roll proceed. Blocking is reserved for the paths that actually change
#     the version — the weekly `npm update -g openclaw` cron and the F1
#     remediations — which fail closed unless the atomic procedure runs.
#
# THE REAL MIGRATION lives in scripts/oc-atomic-upgrade.sh and is only valid
# INSIDE an upgrade window: gateway stopped and PROVEN stopped, new binary
# installed, config rewritten to `agents.entries`, verified lossless against the
# NEW schema, gateway started and proven to STAY up. It cannot be done earlier,
# because `additionalProperties:false` is set on `agents` in BOTH versions (no
# config is valid on both), the deployed runtime has NO `entries` reader (an
# early migration enumerates ZERO agents — a silent total outage), and a live
# gateway re-serializes openclaw.json about once a minute from an in-memory
# model that only knows `agents.list`, silently reverting anything written while
# it runs.
#
# THE WORKSPACE TRAP IS HANDLED UPSTREAM NOW. oc_resolve_workspace_announced()
# above reads `agents.entries.main.workspace` BEFORE the legacy array, so the
# resolved workspace — CANON_DIR, the symlink target for this box's shared
# AGENTS.md/TOOLS.md/USER.md — is invariant across the migration by
# construction. oc-atomic-upgrade.sh asserts that invariant before committing.
#
# WHY WE NEVER HAND-DELETE THE KEY. The legacy array holds agent definitions.
# Deleting it is not a migration; it is agent loss. The transform is `list` ->
# `entries` keyed by each agent's `id`, and nothing here improvises it.
#
# MODES (OPENCLAW_AGENTS_LIST_MODE, or the mode argument):
#   report   (default, used by the roll) detect and report. Never mutates.
#            Returns 0 even on a legacy box — see (b) — after writing the
#            marker file and printing the banner.
#   check    detect and report only, and RETURN 3 when the legacy key is
#            present. This is the pre-flight a fleet driver runs before it moves
#            any box onto a new build. Never mutates anything.
#   migrate  delegates to scripts/oc-atomic-upgrade.sh --upgrade if that tool is
#            on this box, and REFUSES if it is not. This gate never migrates by
#            itself: outside an upgrade window there is no correct migration.
#
# RETURNS: 0 = clear, or legacy-but-reported (report mode). 3 = REFUSED /
# needs a human, matching preclear_2026_7_1's contract.
#
# SELF-CONTAINED ON PURPOSE: this runs on the `curl ... | bash` path, BEFORE the
# repo is cloned, so it cannot source scripts/qc-assert-legacy-agents-list.sh.
# That script is the standalone/CI counterpart and asserts the same invariant.
# ----------------------------------------------------------
agents_list_gate() {
  # DEFAULT IS 'report', NOT 'migrate'. The roll changes no binary version, so
  # it has nothing to migrate for and everything to lose by refusing -- see (b)
  # in the block comment above.
  local mode="${1:-${OPENCLAW_AGENTS_LIST_MODE:-report}}"
  local ocjson verdict detail box marker atomic _al_rc

  box="$(hostname 2>/dev/null || uname -n 2>/dev/null || echo 'unknown-box')"
  # K3: under a GIVEN pin, read the pinned copy's config -- and write the
  # legacy marker / delegate to the atomic script under the pin -- never
  # $HOME's live config. Mirrors oc_resolve_workspace_announced above.
  # Unpinned: unchanged ($HOME, then /data override).
  local _al_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  if [ -n "$_al_pin" ]; then
    if [ -f "$_al_pin/openclaw.json" ]; then
      ocjson="$_al_pin/openclaw.json"
    elif [ -f "$_al_pin/.openclaw/openclaw.json" ]; then
      ocjson="$_al_pin/.openclaw/openclaw.json"
    else
      ocjson="$_al_pin/openclaw.json"
    fi
  else
    ocjson="$HOME/.openclaw/openclaw.json"
    [ -f "/data/.openclaw/openclaw.json" ] && ocjson="/data/.openclaw/openclaw.json"
  fi

  if [ ! -f "$ocjson" ]; then
    echo "  [agents-list] no config at $ocjson (fresh box) -- nothing to inspect."
    return 0
  fi

  if ! command -v python3 >/dev/null 2>&1; then
    # We cannot READ the config, so we cannot prove the key is absent. An
    # unprovable absence is not an absence (see the negative-result contract in
    # this repo's other gates): refuse rather than assume clean.
    _agents_list_refuse_banner "$box" "$ocjson" \
      "python3 is NOT AVAILABLE on this box, so the config could not be parsed at all." \
      "The legacy \`agents.list\` key was NOT ruled out -- it was never looked for."
    return 3
  fi

  verdict="$(_agents_list_detect "$ocjson")"
  detail="${verdict#*|}"
  verdict="${verdict%%|*}"

  case "$verdict" in
    ABSENT)
      echo "  [agents-list] $ocjson carries no legacy \`agents.list\` key -- safe to proceed. ($detail)"
      return 0
      ;;
    UNDETERMINED)
      _agents_list_refuse_banner "$box" "$ocjson" \
        "The config could not be inspected: $detail" \
        "An unreadable config is NOT a clean config. Nothing was changed."
      return 3
      ;;
    PRESENT)
      : # fall through to the refuse/migrate decision below
      ;;
    *)
      _agents_list_refuse_banner "$box" "$ocjson" \
        "The detector returned an unrecognised verdict (${verdict:-<empty>})." \
        "Refusing to treat an unrecognised verdict as clean. Nothing was changed."
      return 3
      ;;
  esac

  echo ""
  echo "  [agents-list] LEGACY SCHEMA DETECTED on $box: $detail"

  # Record it where a human and the next sweep will both trip over it. A line in
  # a log nobody reads is how this fault stayed invisible for ten days.
  marker="$(dirname "$ocjson")/.openclaw-agents-list-legacy"
  {
    printf 'detected=%s\n' "$(date '+%Y-%m-%dT%H:%M:%S')"
    printf 'config=%s\n' "$ocjson"
    printf 'detail=%s\n' "$detail"
    printf 'remedy=bash %s/scripts/oc-atomic-upgrade.sh --upgrade\n' "$(dirname "$ocjson")"
  } > "$marker" 2>/dev/null || true

  # The atomic procedure, if this box has taken a roll that delivered it.
  atomic="$(dirname "$ocjson")/scripts/oc-atomic-upgrade.sh"

  if [ "$mode" = "check" ]; then
    # Pre-flight mode: a fleet driver asking "is this box safe to move?". The
    # answer is no, and it must be a non-zero one.
    _agents_list_refuse_banner "$box" "$ocjson" \
      "The legacy \`agents.list\` key IS PRESENT ($detail). This box MUST NOT be moved onto a new OpenClaw build as-is." \
      "Mode is 'check' -- detection only. Nothing was changed. Migrate it with: bash $atomic --upgrade"
    return 3
  fi

  if [ "$mode" = "migrate" ]; then
    # Delegate. This gate performs no migration itself, because outside an
    # upgrade window there is no correct one: the deployed runtime has no
    # `entries` reader, so writing the new shape here would enumerate ZERO
    # agents, and a live gateway would re-serialize the old shape back within
    # about a minute anyway.
    if [ ! -f "$atomic" ]; then
      _agents_list_refuse_banner "$box" "$ocjson" \
        "The legacy \`agents.list\` key IS PRESENT ($detail), and the atomic upgrade tool is NOT on this box (looked for $atomic)." \
        "Nothing was changed. Run a normal update-skills.sh roll first -- it delivers scripts/ to this box -- then re-run with --agents-list-migrate."
      return 3
    fi
    # Z21: positive store-cap gate. Affected iff peak need (2*stores+32)
    # exceeds stock 64 -- true well below 64 stores (17 stores need 66).
    # Proceed only on rc=0 AND read-back effective cap >= needed. Unknown,
    # helper failure, or short cap blocks before any delegation.
    _cap_root="$(dirname "$ocjson")"
    _cap_rc=0
    _OC_CAP_BEFORE="$(_oc_apply_store_cap_inline "$_cap_root" 2>&1 | tee -a "${LOG_FILE:-/dev/null}")" || _cap_rc=$?
    _OC_CAP_RC="$_cap_rc"
    _cap_stores=""
    _cap_stores="$(_oc_agent_db_count "$_cap_root")" || _cap_rc=2
    _OC_AGENT_DB_COUNT="$_cap_stores"
    _cap_dbs="$_cap_stores"
    _cap_needed="$(_oc_store_needed "${_cap_dbs:-0}")"
    _cap_eff="$(printf '%s' "$_OC_CAP_BEFORE" | sed -n 's/.*values_after=\[\([0-9, ]*\)\].*/\1/p' | tr -d ' ' | tr ',' '\n' | sort -n | head -1)"
    _cap_raised_ok=1
    if [ "$_cap_rc" -ne 0 ] || ! _oc_store_fit_ok "${_cap_eff:-}" "$_cap_needed"; then _cap_raised_ok=0; fi
    if [ "$_cap_raised_ok" != "1" ]; then
      _OC_UPGRADE_REFUSED=1
      _agents_list_refuse_banner "$box" "$ocjson" \
        "REFUSING OpenClaw upgrade: store cap not proven for this box (protected stores=${_cap_dbs:-unknown}, peak need=${_cap_needed}, effective cap=${_cap_eff:-unknown}, patcher rc=${_cap_rc:-}). A fresh install resets the cap to stock 64. Raise/verify the cap first; nothing was changed." \
        "Detail: ${_OC_CAP_BEFORE:-<no cap output>}"
      return 3
    fi
    echo "  [agents-list] delegating to the atomic upgrade procedure: $atomic --upgrade"
    _al_rc=0
    bash "$atomic" --upgrade || _al_rc=$?
    # Z21: re-apply + read-back on the NEW dist. Success text alone never
    # counts: rc=0 and effective cap >= needed, else the upgrade is refused.
    _cap_rc2=0
    _cap_after="$(_oc_apply_store_cap_inline "$_cap_root" 2>&1 | tee -a "${LOG_FILE:-/dev/null}")" || _cap_rc2=$?
    _cap_eff2="$(printf '%s' "$_cap_after" | sed -n 's/.*values_after=\[\([0-9, ]*\)\].*/\1/p' | tr -d ' ' | tr ',' '\n' | sort -n | head -1)"
    if [ "$_cap_rc2" -ne 0 ] || ! _oc_store_fit_ok "${_cap_eff2:-}" "$_cap_needed"; then
      _agents_list_refuse_banner "$box" "$ocjson" \
        "REFUSING adoption: post-upgrade store cap not proven (effective cap=${_cap_eff2:-unknown}, peak need=${_cap_needed}, patcher rc=${_cap_rc2}). The new install must not be adopted at stock cap." \
        "Detail: ${_cap_after:-<no cap output>}"
      return 3
    fi
    if [ "$_al_rc" -eq 0 ]; then
      echo "  [agents-list] atomic upgrade COMPLETED -- this box is migrated and running."
      rm -f "$marker" 2>/dev/null || true
      return 0
    fi
    _agents_list_refuse_banner "$box" "$ocjson" \
      "The atomic upgrade procedure exited $_al_rc (78 = refused and rolled back, 70 = ROLLBACK FAILED and this box needs a human NOW, 3 = undetermined)." \
      "See its output above for the exact step that failed."
    return 3
  fi

  # ── DEFAULT ('report'): warn loudly, then LET THE ROLL PROCEED. ─────────────
  # This updater changes no OpenClaw binary, so it cannot trigger the landmine;
  # and it is the mechanism that delivers scripts/oc-atomic-upgrade.sh to this
  # box. Refusing here would block the only delivery vehicle for the fix on
  # every affected box -- a deadlock. Blocking belongs on the paths that DO
  # change the version: the weekly `npm update -g openclaw` cron and the F1
  # remediations, both of which fail closed without the atomic procedure.
  echo "  ################################################################"
  echo "  ##  LEGACY \`agents.list\` SCHEMA ON THIS BOX  --  NOT YET FATAL  ##"
  echo "  ################################################################"
  echo "  ##  Box    : $box"
  echo "  ##  Config : $ocjson"
  echo "  ##  Detail : $detail"
  echo "  ##"
  echo "  ##  This roll is CONTINUING on purpose: it installs no OpenClaw"
  echo "  ##  binary, so it cannot move this box onto the line that rejects"
  echo "  ##  the key -- and it is what delivers the fix below to this box."
  echo "  ##"
  echo "  ##  BUT THIS BOX IS NOT SAFE TO UPGRADE. The 2026.7.2-beta line"
  echo "  ##  rejects \`agents.list\` outright, the gateway exits 78 ~0.4s"
  echo "  ##  after start, launchd respawns it every ~11s, and the crash-loop"
  echo "  ##  breaker latches channels OFF until the box is COMPLETELY DARK."
  echo "  ##"
  echo "  ##  MIGRATE IT (stops the gateway, installs the new build, rewrites"
  echo "  ##  the config, verifies, restarts -- rolling back on any failure):"
  echo "  ##    bash $atomic --upgrade"
  echo "  ##  Inspect first, changing nothing:"
  echo "  ##    bash $atomic --detect"
  echo "  ##"
  echo "  ##  ⚠️  \`openclaw doctor --fix\` DOES NOT DO THIS. Measured on 12"
  echo "  ##  boxes: config SHA-256 identical before and after. It also"
  echo "  ##  silently rewrote agents.defaults.models pins on one box."
  echo "  ##"
  echo "  ##  Marker written: $marker"
  echo "  ################################################################"
  echo ""
  return 0
}

# Detect the legacy key in a config. Prints "<VERDICT>|<detail>" where VERDICT is
# ABSENT, PRESENT or UNDETERMINED. Never fails, never writes.
_agents_list_detect() {
  local cfg="$1" py out rc
  # The python source goes to a temp FILE and is then run as a plain
  # `python3 "$file"` command substitution -- never a heredoc directly inside
  # `$(...)`. bash 3.2.57 (stock macOS /bin/bash, which is what the fleet's Macs
  # run) has a parser bug where a multi-line `(` inside a heredoc BODY nested in
  # `$(...)` breaks its paren matching for the OUTER command substitution and
  # aborts at PARSE time. Dev boxes running Homebrew bash 5.x never see it, so
  # the heredoc form can look perfectly fine while being dead on every client
  # box. Same two-step, same reason, as scripts/qc-assert-config-write-chown.sh.
  # R0 (2026-08-11): NO literal suffix after the X's. BSD/macOS `mktemp` (every
  # Mac in the fleet) only substitutes a TRAILING run of X's -- a template
  # with anything after them (".py" here) is treated as a literal filename,
  # not a pattern: the first call "succeeds" by creating that exact
  # unrandomized file, and every call after it (or any concurrent run) fails
  # with "mkstemp failed ...: File exists" until that stale file is removed.
  # Proven via mutation test: `mktemp .../foo.XXXXXX.py` called twice in a row
  # fails the second time on this exact bash 3.2.57 / macOS mktemp; dropping
  # the suffix (`mktemp .../foo.XXXXXX`) succeeds every time. `python3 "$file"`
  # runs a script with no extension identically to one with `.py` -- the
  # suffix was cosmetic, never functional.
  py="$(mktemp "${TMPDIR:-/tmp}/agents-list-detect.XXXXXX")" || {
    printf 'UNDETERMINED|could not create a temp file to run the detector\n'; return 0; }
  cat > "$py" <<'PYEOF'
import json
import sys

try:
    with open(sys.argv[1], encoding='utf-8') as fh:
        cfg = json.load(fh)
except Exception as e:
    print('UNDETERMINED|cannot parse as JSON: %s' % e)
    raise SystemExit(0)

if not isinstance(cfg, dict):
    print('UNDETERMINED|top level is not a JSON object')
    raise SystemExit(0)

agents = cfg.get('agents')
if agents is None:
    print('ABSENT|no `agents` block at all')
    raise SystemExit(0)
if not isinstance(agents, dict):
    print('UNDETERMINED|`agents` is a %s, not an object' % type(agents).__name__)
    raise SystemExit(0)
if 'list' not in agents:
    print('ABSENT|`agents` block has %d key(s), none of them `list`' % len(agents))
    raise SystemExit(0)

val = agents['list']
if isinstance(val, list):
    shape = '%d entr(y/ies)' % len(val)
elif val is None:
    shape = 'null'
else:
    shape = 'a %s' % type(val).__name__
print('PRESENT|legacy `agents.list` key holds %s' % shape)
PYEOF
  rc=0
  out="$(python3 "$py" "$cfg" 2>&1)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ]; then
    printf 'UNDETERMINED|detector exited %s: %s\n' "$rc" "${out:-<no output>}"
    return 0
  fi
  if [ -z "$out" ]; then
    printf 'UNDETERMINED|detector produced no output\n'
    return 0
  fi
  printf '%s\n' "$out"
  return 0
}

# Print the workspace this config resolves to, using the SAME precedence as
# oc_resolve_workspace_announced(): agents.list[id=main].workspace first, then
# agents.defaults.workspace. Prints empty when neither is declared. Never fails,
# never writes. Used to prove a migration did not move the workspace.
_agents_list_workspace() {
  local cfg="$1" py out
  # R0 (2026-08-11): no literal suffix after the X's -- see the mktemp note in
  # _agents_list_detect() above (BSD/macOS mktemp does not randomize a
  # template with a trailing ".py"; the second call ever made to this exact
  # template fails "File exists" on every Mac in the fleet).
  py="$(mktemp "${TMPDIR:-/tmp}/agents-list-workspace.XXXXXX")" || { printf ''; return 0; }
  cat > "$py" <<'PYEOF'
import json
import os
import sys

try:
    with open(sys.argv[1], encoding='utf-8') as fh:
        cfg = json.load(fh)
    agents = cfg.get('agents') or {}
    if not isinstance(agents, dict):
        agents = {}
    for ag in (agents.get('list') or []):
        if isinstance(ag, dict) and ag.get('id') == 'main' and ag.get('workspace'):
            print(os.path.expanduser(ag['workspace']))
            raise SystemExit(0)
    defaults = agents.get('defaults') or {}
    ws = defaults.get('workspace') if isinstance(defaults, dict) else None
    if ws:
        print(os.path.expanduser(ws))
except SystemExit:
    raise
except Exception:
    pass
PYEOF
  out="$(python3 "$py" "$cfg" 2>/dev/null || true)"
  rm -f "$py"
  # K3: under a given pin the proof value must be the retargeted path, so a
  # pinned run comparing before/after proves the copy workspace did not move.
  # Inline the retarget (same shape as _oc_ws_pin_retarget) so this function
  # stays correct when extracted alone: with no helper defined it must fail
  # closed (empty) rather than return the live path under a pin.
  if [ -n "$out" ]; then
    local _al_given="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
    if [ -n "$_al_given" ]; then
      local _al_ret=""
      if command -v _oc_ws_pin_retarget >/dev/null 2>&1; then
        _al_ret="$(_oc_ws_pin_retarget "$out" "$_al_given" 2>/dev/null)" || _al_ret=""
      else
        local _al_p="${out%/}" _al_bound="$_al_given"
        case "$_al_given" in */.openclaw) _al_bound="${_al_given%/.openclaw}" ;; esac
        case "$_al_p" in "$_al_given"|"$_al_given"/*) _al_ret="$_al_p" ;; esac
        if [ -z "$_al_ret" ]; then
          local _al_base _al_cand
          _al_base="$(basename "$_al_p")"
          for _al_cand in "$_al_given/$_al_base" "$_al_bound/$_al_base" "$_al_given/workspace" "$_al_bound/.openclaw/workspace"; do
            if [ -d "$_al_cand" ]; then _al_ret="$_al_cand"; break; fi
          done
        fi
      fi
      out="$_al_ret"
    fi
  fi
  printf '%s' "$out"
  return 0
}

# Roll a config back from its backup. Uses `cat >` rather than `cp`/`mv` so the
# ORIGINAL inode, owner and mode survive: on a root-run updater a `cp` would
# leave openclaw.json owned root:root, the gateway (a non-root uid) would get
# EACCES on reload, and every config-touching feature would go dark while the
# gateway still reported healthy -- the exact fault
# scripts/qc-assert-config-write-chown.sh exists to catch.
_agents_list_restore() {
  local cfg="$1" backup="$2"
  # QC-ALLOW-NO-CHOWN: `cat >` writes THROUGH the existing inode, so the file's
  # owner, group and mode are unchanged by construction -- there is no ownership
  # to restore. A cp/mv here is what would need a chown; that is exactly why
  # this is a redirect.
  if cat "$backup" > "$cfg" 2>/dev/null; then
    echo "  [agents-list] config RESTORED from $backup (original inode/owner/mode preserved)" >&2
  else
    echo "  [agents-list] ✗ RESTORE FAILED -- the backup is still at $backup; restore it by hand before starting the gateway." >&2
  fi
}

# The one loud refusal banner, so every refusal path names the box, the config,
# the reason and the fix in the same shape. Matches preclear_2026_7_1's banner.
_agents_list_refuse_banner() {
  local box="$1" cfg="$2" reason="$3" state="$4"
  echo ""
  echo "  ################################################################"
  echo "  ##  ROLL REFUSED -- LEGACY \`agents.list\` SCHEMA GATE           ##"
  echo "  ################################################################"
  echo "  ##  Box    : $box"
  echo "  ##  Config : $cfg"
  echo "  ##"
  echo "  ##  $reason"
  echo "  ##  $state"
  echo "  ##"
  echo "  ##  WHY THIS BLOCKS THE ROLL:"
  echo "  ##    The 2026.7.2-beta line rejects that key outright --"
  echo "  ##      agents: Unrecognized key: \"list\""
  echo "  ##    -- and exits 78 (EX_CONFIG) ~0.4s after start. launchd's"
  echo "  ##    KeepAlive + ThrottleInterval=10 then respawns it every ~11s"
  echo "  ##    (701 boots in 10 days on the box this was measured on) until"
  echo "  ##    the crash-loop breaker latches channel auto-start OFF and the"
  echo "  ##    box goes COMPLETELY DARK. 24 queued deliveries were lost."
  echo "  ##"
  echo "  ##  IT IS SILENT: LaunchAgents provisioned before the plist fix set"
  echo "  ##  StandardErrorPath = /dev/null, so the startup exception is"
  echo "  ##  DISCARDED. Look in /tmp/openclaw/openclaw-<date>.log, NOT in the"
  echo "  ##  LaunchAgent's stderr -- there is none."
  echo "  ##"
  echo "  ##  THE FIX (run on the box, then re-run this):"
  echo "  ##    bash <oc-root>/scripts/oc-atomic-upgrade.sh --upgrade"
  echo "  ##"
  echo "  ##  ⚠️  NOT \`openclaw doctor --fix\`. It CANNOT do this: measured on"
  echo "  ##  12 boxes, the config SHA-256 was IDENTICAL before and after, and"
  echo "  ##  \`openclaw config schema\` on this line lists the agents keys as"
  echo "  ##  exactly [defaults, list] -- there is no \`entries\` to migrate to."
  echo "  ##  It also silently rewrote agents.defaults.models pins on one box."
  echo "  ##"
  echo "  ##  Verify it took (exit 0 = clean, 1 = still legacy, 3 = unreadable):"
  echo "  ##    bash scripts/qc-assert-legacy-agents-list.sh"
  echo "  ##"
  echo "  ##  DO NOT hand-delete the key, and DO NOT write \`entries\` early."
  echo "  ##  The array holds agent definitions, and the CURRENTLY INSTALLED"
  echo "  ##  runtime has no \`entries\` reader -- migrating before the binary"
  echo "  ##  changes enumerates ZERO agents: a silent total outage, worse"
  echo "  ##  than the crash-loop. The migration belongs INSIDE the upgrade"
  echo "  ##  window, which is what oc-atomic-upgrade.sh exists to provide."
  echo "  ##"
  echo "  ##  ⚠️  AFTER ANY plist CHANGE: \`launchctl kickstart -k\` does NOT"
  echo "  ##  reload a plist -- it only restarts the running process, and the"
  echo "  ##  OLD plist stays loaded. Activation needs bootout + bootstrap:"
  echo "  ##    launchctl bootout gui/\$(id -u)/<label> 2>/dev/null || true"
  echo "  ##    launchctl bootstrap gui/\$(id -u) <plist-path>"
  echo "  ################################################################"
  echo ""
}

# ----------------------------------------------------------
# R0 REGISTRY-PARITY GATE  (2026-08-11, post registry-strip incident)
# ----------------------------------------------------------
# WHAT HAPPENED THAT THIS GATE EXISTS TO CATCH: on 2026-08-11, 16 boxes had
# their `agents` registry reduced to `main`-only (every department
# de-registered) while a raw writer (source UNDETERMINED) raced a fleet roll.
# `config validate` returned valid (rc=0) on every one of them -- a config
# with zero departments is a perfectly valid config, so VALIDITY IS NOT
# HEALTH. Worse: THIS updater's own agents_list_gate() read the resulting
# near-empty/ABSENT registry as "safe to proceed" on every box it reached,
# because that gate checks SCHEMA SHAPE (does the legacy key exist), never
# COUNT. A roll that walks past a just-emptied registry calling it clean is
# exactly the failure this gate exists to close.
#
# ⚠️ NEVER TRUST `openclaw config validate` (or the ABSENT verdict from
# agents_list_gate) as a substitute for this check. This gate never calls
# validate and never treats ABSENT as automatically safe.
#
# TWO INDEPENDENT CHECKS. Either one alone REFUSES the run (exit 78):
#
#   (1) ABSOLUTE FLOOR (runs on 'pre' AND 'post'): the registry declares <= 1
#       agent while this box's own `<oc-root>/agents/` directory tree still
#       holds > 2 per-agent subdirectories. Those directories are created and
#       gate-tested elsewhere in this repo as a 1:1 mapping to
#       `agents.list[].id` / `agents.entries` keys (see
#       23-ai-workforce-blueprint/scripts/verify-wiring.sh, which already
#       fails loud when that pairing breaks) -- so a registry that has
#       collapsed while the directories it is supposed to describe are still
#       there is exactly the strip signature, not a coincidence. This check
#       alone would have refused every one of the 15 reached boxes in the
#       2026-08-11 incident.
#   (2) REGRESSION (runs on 'post' only, against the 'pre' snapshot captured
#       earlier in THIS SAME RUN): the registry's entry COUNT dropped, or any
#       agent id present at 'pre' is MISSING at 'post' -- even if the total
#       count happens to match (a drop-one/add-one swap can hide a real loss
#       behind a matching total; identity is checked, not just count). This
#       catches partial loss below the absolute floor, and loss with no
#       surviving directory evidence at all.
#
# NEVER AUTO-RESTORES. A parity violation could be an intentional, human-
# driven roster change (a real department retirement) -- indistinguishable
# from damage by this gate alone. On violation it writes a marker, prints a
# banner designed to be impossible to miss, best-effort escalates to Rescue
# Rangers (a documented no-op when the webhook env vars are not set -- most
# boxes today -- in which case the marker + banner ARE the escalation
# record), and REFUSES. A human, or the box's own standing sentinel, makes
# the call on whether the change was intended.
#
# PLACEMENT IS LOAD-BEARING, same reason as agents_list_gate's placement
# above it: 'pre' must run before ANY write this updater makes; 'post' must
# run after EVERY write this updater makes, immediately before the final
# return -- see the two call sites (search REGISTRY-PARITY-CALL).
#
# SCHEMA-AGNOSTIC ON PURPOSE. Reads BOTH `agents.list` (array, current fleet
# schema -- confirmed zero `agents.entries` readers anywhere in this repo as
# of this commit) and `agents.entries` (object, the post-migration schema),
# taking the union of ids if a config somehow briefly carries both. A box
# migrated by the atomic upgrade procedure is measured the same way as one
# still on the legacy schema.
# ----------------------------------------------------------
_REGISTRY_PARITY_PRE_VERDICT=""
_REGISTRY_PARITY_PRE_COUNT=""
_REGISTRY_PARITY_PRE_IDS=""
_REGISTRY_PARITY_PRE_DIRCOUNT=""
# C2: converter-retired + journal-deleted ids are EXPECTED absences at the
# 'post' gate and must never be written back into agents.entries. Both lists
# are comma-separated, lower-case-normalised, captured at 'pre' (the journal
# list re-read at the registration guard, so a deletion this run also counts).
_REGISTRY_PARITY_PRE_RETIRED=""
_OC_JOURNAL_DELETED_IDS=""
_OC_HALF_CONVERTED=""
_OC_GUARD_CFG=""
_OC_GUARD_CONVERTER_RAN=""
_OC_GW_START_FAILS=""
_OC_GW_CONFIG_WROTE=""
_OC_CONFIG_HASH_AFTER=""
_OC_CAP_BEFORE=""
_OC_CAP_RC=""
_OC_AGENT_DB_COUNT=""
_OC_UPGRADE_REFUSED=""

# K4 (Dec 12 mac4): capture a GIVEN box-root pin at load, before any step
# exports a RESOLVED root into OPENCLAW_ROOT/OC_ROOT/OC_CONFIG (oc_root_pin
# does exactly that, even unpinned). Reading the env at call time would
# widen an unpinned live run into "pin" behaviour (e.g. the GHL check below
# skipping its live CLI read). _OC_GIVEN_BOX_PIN is empty on every unpinned
# run; the env fallback only serves extracted-function test harnesses.
_OC_GIVEN_BOX_PIN="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"

# _oc_bound_pin: the given pin (load-time capture, env fallback for tests).
_oc_bound_pin() {
  printf '%s' "${_OC_GIVEN_BOX_PIN:-${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}}"
}

# K4: honour a GIVEN pin exactly like agents_list_gate (~4425) and
# link-shared (~3194): <pin>/openclaw.json first, then
# <pin>/.openclaw/openclaw.json. First-existing wins on purpose -- sniffing
# content for a registry-bearing file could mask a genuine registry strip
# (the incident this gate exists to catch) behind a stale second file.
# Unpinned: unchanged ($HOME/.openclaw, /data override).
_registry_parity_ocjson() {
  local _pin p
  _pin="$(_oc_bound_pin)"
  if [ -n "$_pin" ]; then
    if [ -f "$_pin/openclaw.json" ]; then p="$_pin/openclaw.json"
    elif [ -f "$_pin/.openclaw/openclaw.json" ]; then p="$_pin/.openclaw/openclaw.json"
    else p="$_pin/openclaw.json"; fi
    printf '%s' "$p"; return 0
  fi
  p="$HOME/.openclaw/openclaw.json"
  [ -f "/data/.openclaw/openclaw.json" ] && p="/data/.openclaw/openclaw.json"
  printf '%s' "$p"
}

_registry_parity_agentsdir() {
  local _pin p
  _pin="$(_oc_bound_pin)"
  if [ -n "$_pin" ]; then
    if [ -d "$_pin/agents" ]; then p="$_pin/agents"
    elif [ -d "$_pin/.openclaw/agents" ]; then p="$_pin/.openclaw/agents"
    else p="$_pin/agents"; fi
    printf '%s' "$p"; return 0
  fi
  p="$HOME/.openclaw/agents"
  [ -d "/data/.openclaw/agents" ] && p="/data/.openclaw/agents"
  printf '%s' "$p"
}

# Prints "<verdict>|<count>|<comma-separated-sorted-ids>" for the agents
# registry in $1 (an openclaw.json path). verdict is OK, ABSENT or
# UNDETERMINED. Never fails, never writes to $1.
_registry_snapshot() {
  local cfg="$1" py out rc
  if [ ! -f "$cfg" ]; then
    printf 'NO-CONFIG|0|\n'
    return 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    printf 'UNDETERMINED|0|python3 not on PATH\n'
    return 0
  fi
  # Same bash-3.2.57-heredoc-in-$()-parser workaround as _agents_list_detect
  # above: write the python source to a temp FILE and run it as a plain
  # command substitution, never a heredoc directly inside $(...). No literal
  # suffix after the X's -- see the mktemp note in _agents_list_detect():
  # BSD/macOS mktemp does not randomize ".XXXXXX.py"; found by this gate's
  # OWN test suite failing "File exists" on the second call.
  py="$(mktemp "${TMPDIR:-/tmp}/registry-snapshot.XXXXXX")" || {
    printf 'UNDETERMINED|0|could not create a temp file to run the detector\n'; return 0; }
  cat > "$py" <<'PYEOF'
import json
import sys

try:
    with open(sys.argv[1], encoding='utf-8') as fh:
        cfg = json.load(fh)
except Exception as e:
    print('UNDETERMINED|0|cannot parse as JSON: %s' % e)
    raise SystemExit(0)

if not isinstance(cfg, dict):
    print('UNDETERMINED|0|top level is not a JSON object')
    raise SystemExit(0)

agents = cfg.get('agents')
if agents is None:
    print('ABSENT|0|no `agents` block at all')
    raise SystemExit(0)
if not isinstance(agents, dict):
    print('UNDETERMINED|0|`agents` is not an object')
    raise SystemExit(0)

has_entries = isinstance(agents.get('entries'), dict)
has_list = isinstance(agents.get('list'), list)

if not has_entries and not has_list:
    print('ABSENT|0|no `agents.list` or `agents.entries` key present')
    raise SystemExit(0)

ids = set()
if has_entries:
    for k in agents['entries'].keys():
        ids.add(str(k))
if has_list:
    for item in agents['list']:
        if isinstance(item, dict) and item.get('id'):
            ids.add(str(item['id']))

ids_sorted = sorted(ids)
print('OK|%d|%s' % (len(ids_sorted), ','.join(ids_sorted)))
PYEOF
  rc=0
  out="$(python3 "$py" "$cfg" 2>&1)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ]; then
    printf 'UNDETERMINED|0|detector exited %s: %s\n' "$rc" "${out:-<no output>}"
    return 0
  fi
  if [ -z "$out" ]; then
    printf 'UNDETERMINED|0|detector produced no output\n'
    return 0
  fi
  printf '%s\n' "$out"
  return 0
}

_oc_root_dir() {
  # K4: under a GIVEN pin the parity gate's receipt/journal readers must look
  # under the pin (same root _registry_parity_* resolve), never $HOME's live
  # tree. Unpinned: unchanged (/data wins, else $HOME/.openclaw).
  local _pin _j p
  _pin="$(_oc_bound_pin)"
  if [ -n "$_pin" ]; then
    _j="$(_registry_parity_ocjson)"
    case "$_j" in
      "$_pin"/.openclaw/openclaw.json) printf '%s' "$_pin/.openclaw" ;;
      *) printf '%s' "$_pin" ;;
    esac
    return 0
  fi
  p="$HOME/.openclaw"
  [ -d "/data/.openclaw" ] && p="/data/.openclaw"
  printf '%s' "$p"
}

# _oc_receipt_path: the converter's receipt (core-company-convert.py writes
# <root>/workspace/.core-company-convert.receipt.json).
_oc_receipt_path() {
  printf '%s/workspace/.core-company-convert.receipt.json' "$(_oc_root_dir)"
}

# _oc_retired_ids: ids the convert receipt records as planned retirements.
# _fold_one flushes the row ({"id","entry","head"}) BEFORE removing the agent
# and flips done=true only after the delete proves out, so a run killed or
# failed mid-fold (phase=convert, completed=false -- Monique roll-4) leaves
# already-gone agents as done=false rows. A done=true-only gate counted
# those converter folds as IDENTITY LOSS (rc=78) on Docker. A row excuses a
# loss only when it records the planned fold (entry+head present) and was
# not restored (_restore_fold sets restored=true and puts the entry back);
# a bare id-only row is not evidence. gone-but-live-now rows healed done=true
# by a later convert run qualify the same way. Prints a comma list, or
# nothing when there is no receipt / no python3.
_oc_retired_ids() {
  local _rc_file py out rc
  _rc_file="$(_oc_receipt_path)"
  [ -f "$_rc_file" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  py="$(mktemp "${TMPDIR:-/tmp}/oc-retired-ids.XXXXXX")" || return 0
  cat > "$py" <<'PYEOF'
import json, sys
try:
    with open(sys.argv[1], encoding='utf-8') as fh:
        rec = json.load(fh)
except Exception:
    raise SystemExit(0)
ids = set()
rows = rec.get('retired') if isinstance(rec, dict) else None
if isinstance(rows, list):
    for row in rows:
        if not isinstance(row, dict) or not row.get('id'):
            continue
        if row.get('restored'):
            continue
        if row.get('done'):
            ids.add(str(row['id']).strip().lower())
        elif isinstance(row.get('entry'), dict) and row.get('head'):
            ids.add(str(row['id']).strip().lower())
print(','.join(sorted(ids)))
PYEOF
  rc=0
  out="$(python3 "$py" "$_rc_file" 2>/dev/null)" || rc=$?
  rm -f "$py"
  [ "$rc" -eq 0 ] && printf '%s' "$out"
  return 0
}

# _oc_journal_deleted_ids: agent ids in state/openclaw.sqlite table
# agent_deletion_journal (agent_id PRIMARY KEY; measured live 2026-12-10).
# A row there means OpenClaw deleted that agent: writing the id back into
# agents.entries makes the gateway fail every boot ("agent database is
# unavailable while agent <id> is deleted"). Read-only (mode=ro). Prints a
# comma list, or nothing when the table/file is absent.
_oc_journal_deleted_ids() {
  local _db py out rc
  _db="$(_oc_root_dir)/state/openclaw.sqlite"
  [ -f "$_db" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  py="$(mktemp "${TMPDIR:-/tmp}/oc-journal-ids.XXXXXX")" || return 0
  cat > "$py" <<'PYEOF'
import sqlite3, sys
db = sys.argv[1]
try:
    con = sqlite3.connect('file:%s?mode=ro' % db, uri=True, timeout=10)
    try:
        has = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='agent_deletion_journal'").fetchone()[0]
        ids = []
        if has:
            ids = [str(r[0]).strip().lower() for r in
                   con.execute('SELECT agent_id FROM agent_deletion_journal')]
    finally:
        con.close()
except Exception:
    ids = []
print(','.join(sorted(set(x for x in ids if x))))
PYEOF
  rc=0
  out="$(python3 "$py" "$_db" 2>/dev/null)" || rc=$?
  rm -f "$py"
  [ "$rc" -eq 0 ] && printf '%s' "$out"
  return 0
}

# _oc_half_converted: "yes" when a convert receipt exists but the build state
# is not consolidated (marker rosterModel=core-v1 + coreCompanyPhase=retired
# -- the converter's own consolidated_now test). Prints "no" otherwise.
_oc_half_converted() {
  local _rc_file py out rc
  _rc_file="$(_oc_receipt_path)"
  [ -f "$_rc_file" ] || { printf 'no'; return 0; }
  command -v python3 >/dev/null 2>&1 || { printf 'unknown'; return 0; }
  py="$(mktemp "${TMPDIR:-/tmp}/oc-half-converted.XXXXXX")" || { printf 'unknown'; return 0; }
  cat > "$py" <<'PYEOF'
import json, os, sys
root = sys.argv[1]
def load(p):
    try:
        with open(p, encoding='utf-8') as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}
rec = load(os.path.join(root, 'workspace', '.core-company-convert.receipt.json'))
if not rec:
    print('no'); raise SystemExit(0)
st = load(os.path.join(root, 'workspace', '.workforce-build-state.json'))
print('no' if (st.get('rosterModel') == 'core-v1'
               and str(st.get('coreCompanyPhase') or '') == 'retired') else 'yes')
PYEOF
  rc=0
  out="$(_OC_ROOT_DIR="$(_oc_root_dir)" python3 "$py" "$(_oc_root_dir)" 2>/dev/null)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ] || [ -z "$out" ]; then printf 'unknown'; return 0; fi
  printf '%s' "$out"
  return 0
}

# _oc_already_converted: "yes" when the converter already finished on this
# box -- build-state marker rosterModel=core-v1 + coreCompanyPhase=retired
# AND receipt completed=true (both written by the converter itself at the
# end of a successful convert; no new marker invented here). Prints "no"
# otherwise, "unknown" when the state cannot be read. Fable F2 (plan item
# 2): consolidation is a one-time migration; on a converted box every
# later run skips the converter entirely, so pass 2 on a converted box
# changes nothing (no re-plan, no snapshot, no heal writes).
_oc_already_converted() {
  local py out rc
  command -v python3 >/dev/null 2>&1 || { printf 'unknown'; return 0; }
  py="$(mktemp "${TMPDIR:-/tmp}/oc-already-converted.XXXXXX")" || { printf 'unknown'; return 0; }
  cat > "$py" <<'PYEOF'
import json, os, sys
root = sys.argv[1]
def load(p):
    try:
        with open(p, encoding='utf-8') as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}
rec = load(os.path.join(root, 'workspace', '.core-company-convert.receipt.json'))
st = load(os.path.join(root, 'workspace', '.workforce-build-state.json'))
done = (st.get('rosterModel') == 'core-v1'
        and str(st.get('coreCompanyPhase') or '') == 'retired'
        and rec.get('completed') is True)
print('yes' if done else 'no')
PYEOF
  rc=0
  out="$(_OC_ROOT_DIR="$(_oc_root_dir)" python3 "$py" "$(_oc_root_dir)" 2>/dev/null)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ] || [ -z "$out" ]; then printf 'unknown'; return 0; fi
  printf '%s' "$out"
  return 0
}

# _oc_retired_sweep_due: "yes" when <root>/agents-retired/ holds a folder
# whose .moved-at stamp is parseable and >48h old (R1 retention). Read-only
# cheap scan for the already-converted skip gates below: a due sweep must
# NOT skip, so the converter --apply runs and its retention sweep deletes.
# Containment/parse authority is the converter's _sweep_retired_folders;
# this only sizes the work (mirrors it: real dirs only, epoch or ISO stamp,
# age > 48h). No stamp / malformed stamp -> not due -> skip stays.
_oc_retired_sweep_due() {
  local py out rc
  command -v python3 >/dev/null 2>&1 || { printf 'no'; return 0; }
  py="$(mktemp "${TMPDIR:-/tmp}/oc-retired-sweep-due.XXXXXX")" || { printf 'no'; return 0; }
  cat > "$py" <<'PYEOF'
import os, sys, time
root = sys.argv[1]
base = os.path.join(root, "agents-retired")
due = "no"
try:
    names = sorted(os.listdir(base))
except OSError:
    names = []
now = time.time()
for name in names:
    folder = os.path.join(base, name)
    if os.path.islink(folder) or not os.path.isdir(folder):
        continue
    stamp_file = os.path.join(folder, ".moved-at")
    if os.path.islink(stamp_file) or not os.path.isfile(stamp_file):
        continue
    try:
        text = open(stamp_file, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        continue
    epoch = None
    for ln in [x.strip() for x in text.splitlines() if x.strip()]:
        try:
            v = float(ln)
        except ValueError:
            continue
        if v > 0:
            epoch = v
            break
    if epoch is None:
        lines = [x.strip() for x in text.splitlines() if x.strip()]
        if lines:
            try:
                import datetime as _dt
                iso = lines[0][:-1] + "+00:00" if lines[0].endswith("Z") else lines[0]
                parsed = _dt.datetime.fromisoformat(iso)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=_dt.timezone.utc)
                epoch = parsed.timestamp()
            except ValueError:
                epoch = None
    if epoch is not None and now - epoch > 48 * 3600:
        due = "yes"
        break
print(due)
PYEOF
  rc=0
  out="$(_OC_ROOT_DIR="$(_oc_root_dir)" python3 "$py" "$(_oc_root_dir)" 2>/dev/null)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ] || [ -z "$out" ]; then printf 'no'; return 0; fi
  printf '%s' "$out"
  return 0
}

# _oc_retired_catchup_due: "yes" when receipt-retired shaped folders still
# sit in <root>/agents/ (R1 catch-up pending). Read-only cheap probe for the
# already-converted skip gates below: pending catch-up must NOT skip, so the
# converter runs and its catch-up archives the folders. Authority is the
# converter's own _pending_retired_folders (receipt retired ids, shaped =
# agent/ subdir or agent sqlite, protected/live excluded) -- imported, never
# duplicated here, so the probe can never disagree with the mover. Any
# failure (converter missing/unimportable) reads "no": the skip stays and
# the box is no worse than before this probe existed.
_oc_retired_catchup_due() {
  local py out rc root
  command -v python3 >/dev/null 2>&1 || { printf 'no'; return 0; }
  root="$(_oc_root_dir)"
  py="$(mktemp "${TMPDIR:-/tmp}/oc-retired-catchup-due.XXXXXX")" || { printf 'no'; return 0; }
  cat > "$py" <<'PYEOF'
import importlib.util, os, sys
root = sys.argv[1]
conv = os.environ.get("OC_CONVERTER_PY") or ""
try:
    spec = importlib.util.spec_from_file_location("core_company_convert", conv)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    pending = mod._pending_retired_folders(mod.Box(root))
    if not pending:
        try:
            pending = ["carry"] if mod._carry_migration_pending(mod.Box(root)) else []
        except Exception:
            pending = []
except Exception:
    print("no")
    raise SystemExit(0)
print("yes" if pending else "no")
PYEOF
  rc=0
  out="$(_OC_ROOT_DIR="$root" OC_CONVERTER_PY="${OC_CONVERTER_PY:-}" python3 "$py" "$root" 2>/dev/null)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ] || [ -z "$out" ]; then printf 'no'; return 0; fi
  printf '%s' "$out"
  return 0
}

# _oc_catchup_pending_with_retired_marker: "yes" when catch-up is due AND
# the build-state marker already reads core-v1/retired, regardless of the
# receipt completed flag. Receipt-GATE dead zone (k7): a Monique-shaped
# receipt (completed=false, refused -- memory hash changed) beside a
# retired marker reads _oc_already_converted=no AND _oc_half_converted=no,
# so the k6 yields (already-converted AND catchup-due) never fired -- and
# do_catchup_retired itself needs no completed flag, only receipt-retired
# ids plus shaped folders. This probe mirrors consolidated_now's marker
# test (deliberately no live/expected comparison: roster drift is the
# full convert's job, and this branch runs ONLY catchup-retired). Any
# read failure prints "no" (skip stays exactly as before).
_oc_catchup_pending_with_retired_marker() {
  local py out rc root
  command -v python3 >/dev/null 2>&1 || { printf 'no'; return 0; }
  root="$(_oc_root_dir)"
  [ -f "$root/workspace/.workforce-build-state.json" ] || { printf 'no'; return 0; }
  py="$(mktemp "${TMPDIR:-/tmp}/oc-catchup-marker.XXXXXX")" || { printf 'no'; return 0; }
  cat > "$py" <<'PYEOF'
import json, os, sys
root = sys.argv[1]
try:
    with open(os.path.join(root, 'workspace', '.workforce-build-state.json'), encoding='utf-8') as fh:
        st = json.load(fh)
except Exception:
    print('no'); raise SystemExit(0)
print('yes' if (isinstance(st, dict) and st.get('rosterModel') == 'core-v1'
                and str(st.get('coreCompanyPhase') or '') == 'retired') else 'no')
PYEOF
  rc=0
  out="$(python3 "$py" "$root" 2>/dev/null)" || rc=$?
  rm -f "$py"
  if [ "$rc" -ne 0 ] || [ "$out" != "yes" ]; then printf 'no'; return 0; fi
  declare -F _oc_retired_catchup_due >/dev/null 2>&1 || { printf 'no'; return 0; }
  printf '%s' "$(_oc_retired_catchup_due)"
  return 0
}

# _oc_run_retired_catchup <converter-py>: run ONLY --apply --phase
# catchup-retired (archive receipt-retired shaped folders; never a
# re-convert). Records the outcome like oc_convert_core_company's catch-up
# branch (STATUS word -> _OC_CC_STATUS, loud warn + "recorded failed" on
# any non-consolidated word) but NEVER fails the caller -- every caller
# keeps its own exit-code semantics (k7 order fix: _content_current_exit
# still exits per the GHL fatal latch; the full pass latches
# _CC_CONVERT_FATAL from _OC_CC_STATUS at its existing site).
_oc_run_retired_catchup() {
  local py="$1" out rc=0 word
  [ -n "$py" ] && [ -f "$py" ] && command -v python3 >/dev/null 2>&1 || return 0
  out="$(python3 "$py" --apply --phase catchup-retired 2>&1)" || rc=$?
  word="$(_oc_cc_field "$out" word)"
  [ -n "$word" ] || word="failed"
  _OC_CC_STATUS="$word"
  _OC_CC_LIVE="$(_oc_cc_field "$out" live)"
  _OC_CC_EXPECTED="$(_oc_cc_field "$out" expected)"
  printf '%s\n' "$out" | sed 's/^/    /' >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  case "$word" in
    consolidated)
      if [ "$rc" -ne 0 ]; then
        oc_run_warn core-company "failed" "catchup-retired STATUS=$word but exit rc=$rc (expects 0): $(printf '%s\n' "$out" | tail -1)"
        echo "  ⚠ [core-company] catchup-retired reported STATUS=$word with rc=$rc -- recorded failed; roll continues" >&2
        printf '%s\n' "$out" | sed 's/^/    /' >&2
        _OC_CC_STATUS="failed"
        return 0
      fi
      echo "  [core-company] catchup-retired: consolidated (live=${_OC_CC_LIVE:-?} expected=${_OC_CC_EXPECTED:-?})" ;;
    *)
      oc_run_warn core-company "failed" "catchup-retired STATUS=$word rc=$rc: $(printf '%s\n' "$out" | tail -1)"
      echo "  ⚠ [core-company] catchup-retired reported STATUS=$word rc=$rc -- roll continues" >&2
      printf '%s\n' "$out" | sed 's/^/    /' >&2
      _OC_CC_STATUS="failed" ;;
  esac
  return 0
}

# _oc_strip_journal_deleted <openclaw.json>: remove any agents.entries key /
# agents.list id the deletion journal marks deleted (C2 (b)). NEVER re-adds.
# Atomic same-dir write, mode preserved, backup kept next to the config.
# Prints the stripped ids (comma list) or nothing. No-op when nothing matches.
_oc_strip_journal_deleted() {
  local _cfg="$1" py out rc
  [ -n "$_cfg" ] && [ -f "$_cfg" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  py="$(mktemp "${TMPDIR:-/tmp}/oc-strip-journal.XXXXXX")" || return 0
  cat > "$py" <<'PYEOF'
import json, os, shutil, sqlite3, sys, tempfile, time
cfg_path = sys.argv[1]
root = os.path.dirname(cfg_path)
db = os.path.join(root, 'state', 'openclaw.sqlite')
deleted = set()
try:
    con = sqlite3.connect('file:%s?mode=ro' % db, uri=True, timeout=10)
    try:
        has = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='agent_deletion_journal'").fetchone()[0]
        if has:
            deleted = set(str(r[0]).strip().lower() for r in
                          con.execute('SELECT agent_id FROM agent_deletion_journal')
                          if str(r[0]).strip())
    finally:
        con.close()
except Exception:
    deleted = set()
if not deleted:
    raise SystemExit(0)
try:
    with open(cfg_path, encoding='utf-8') as fh:
        cfg = json.load(fh)
except Exception:
    raise SystemExit(0)
if not isinstance(cfg, dict):
    raise SystemExit(0)
agents = cfg.get('agents')
if not isinstance(agents, dict):
    raise SystemExit(0)
stripped = []
entries = agents.get('entries')
if isinstance(entries, dict):
    for k in list(entries.keys()):
        if str(k).strip().lower() in deleted:
            stripped.append(str(k)); del entries[k]
lst = agents.get('list')
if isinstance(lst, list):
    keep = []
    for item in lst:
        if isinstance(item, dict) and str(item.get('id') or '').strip().lower() in deleted:
            stripped.append(str(item.get('id')))
        else:
            keep.append(item)
    agents['list'] = keep
if not stripped:
    raise SystemExit(0)
mode = 0o600
try:
    mode = os.stat(cfg_path).st_mode & 0o7777
except OSError:
    pass
bak = '%s.bak-journal-strip-%s' % (cfg_path, time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))
shutil.copy2(cfg_path, bak)
fd, tmp = tempfile.mkstemp(prefix='.openclaw-journal-strip-', dir=root)
try:
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write('\n'); fh.flush(); os.fsync(fh.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, cfg_path)
except BaseException:
    try: os.unlink(tmp)
    except OSError: pass
    raise
print(','.join(sorted(set(stripped))))
PYEOF
  rc=0
  out="$(python3 -I "$py" "$_cfg" 2>/dev/null)" || rc=$?
  rm -f "$py"
  [ "$rc" -eq 0 ] && printf '%s' "$out"
  return 0
}

# _oc_repair_retiring_conflicts <openclaw.json>: F1 rerun2 item 1 self-heal.
# Split state = id in agents registry AND a row in agent_deletion_journal:
# gateway refuses every boot ("agent database is unavailable while agent
# <id> is deleted"). Receipt authority (same as converter): id retired+done
# in convert receipt -> finish retirement (strip config entry, keep row
# until strip lands, then clear row); any other live id -> stale row only
# (clear row, keep config). One python unit: config write (atomic replace,
# backup kept) happens before the journal DELETE, never the reverse window
# where a restart sees row-without-config for a live agent. Prints cleared
# ids. No-op (no output) when no conflict / no journal.
_oc_repair_retiring_conflicts() {
  local _cfg="$1" py out rc
  [ -n "$_cfg" ] && [ -f "$_cfg" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  py="$(mktemp "${TMPDIR:-/tmp}/oc-repair-retiring.XXXXXX")" || return 0
  cat > "$py" <<'PYEOF'
import json, os, shutil, sqlite3, sys, tempfile, time
cfg_path = sys.argv[1]
root = os.path.dirname(cfg_path)
db = os.path.join(root, 'state', 'openclaw.sqlite')
receipt_path = os.path.join(root, 'workspace', '.core-company-convert.receipt.json')
done_retired = set()
try:
    with open(receipt_path, encoding='utf-8') as fh:
        rec = json.load(fh)
    if isinstance(rec, dict):
        for row in rec.get('retired') or []:
            if isinstance(row, dict) and row.get('id') and row.get('done'):
                done_retired.add(str(row['id']).strip().lower())
except Exception:
    done_retired = set()
deleted = set()
try:
    con = sqlite3.connect('file:%s?mode=ro' % db, uri=True, timeout=10)
    try:
        has = con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
            "AND name='agent_deletion_journal'").fetchone()[0]
        if has:
            deleted = set(str(r[0]).strip().lower() for r in
                          con.execute('SELECT agent_id FROM agent_deletion_journal')
                          if str(r[0]).strip())
    finally:
        con.close()
except Exception:
    deleted = set()
if not deleted:
    raise SystemExit(0)
try:
    with open(cfg_path, encoding='utf-8') as fh:
        cfg = json.load(fh)
except Exception:
    raise SystemExit(0)
if not isinstance(cfg, dict):
    raise SystemExit(0)
agents = cfg.get('agents')
if not isinstance(agents, dict):
    raise SystemExit(0)
finish = set(i for i in deleted if i in done_retired)
clear_only = set(i for i in deleted if i not in done_retired)
stripped = []
entries = agents.get('entries')
if isinstance(entries, dict):
    for k in list(entries.keys()):
        if str(k).strip().lower() in finish:
            stripped.append(str(k)); del entries[k]
lst = agents.get('list')
if isinstance(lst, list):
    keep = []
    for item in lst:
        if isinstance(item, dict) and str(item.get('id') or '').strip().lower() in finish:
            stripped.append(str(item.get('id')))
        else:
            keep.append(item)
    agents['list'] = keep
live = set()
if isinstance(entries, dict):
    live = set(str(k).strip().lower() for k in entries)
for item in (agents.get('list') or []):
    if isinstance(item, dict) and item.get('id'):
        live.add(str(item['id']).strip().lower())
conflicts = set(i for i in deleted if i in live or i in finish)
if not conflicts:
    raise SystemExit(0)
if stripped:
    mode = 0o600
    try:
        mode = os.stat(cfg_path).st_mode & 0o7777
    except OSError:
        pass
    bak = '%s.bak-journal-repair-%s' % (cfg_path, time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))
    shutil.copy2(cfg_path, bak)
    fd, tmp = tempfile.mkstemp(prefix='.openclaw-journal-repair-', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
            fh.write('\n'); fh.flush(); os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, cfg_path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise
cleared = []
try:
    con = sqlite3.connect(db, timeout=10)
    try:
        con.execute('BEGIN IMMEDIATE')
        for agent_id in sorted(conflicts):
            cur = con.execute(
                'DELETE FROM agent_deletion_journal WHERE lower(agent_id)=?',
                (agent_id,))
            if cur.rowcount:
                cleared.append(agent_id)
        con.commit()
    except BaseException:
        con.rollback(); raise
    finally:
        con.close()
except Exception:
    cleared = []
print(','.join(sorted(set(cleared))))
PYEOF
  rc=0
  out="$(python3 -I "$py" "$_cfg" 2>/dev/null)" || rc=$?
  rm -f "$py"
  [ "$rc" -eq 0 ] && printf '%s' "$out"
  return 0
}

# _oc_parity_refused_marker <openclaw.json>: true when the registry-parity
# refusal marker written by _registry_parity_refuse is present next to the
# config AND still blocks. N5: before honoring it, delegate the stale check
# to the converter (sole owner of receipt-retired / consolidated semantics):
# `core-company-convert.py --archive-stale-parity-marker` archives a stale
# marker (every lost id receipt-retired, or consolidated + live==expected)
# by MOVE to .retired/<name>.stale-archived-<stamp>, never deleting content.
# Unexplained/unparseable lost ids: marker stands, proof stays skipped
# (fail-closed). No converter python found: marker stands (no shell re-parse).
# G4 (rerun3 items 4+7): the updater must not run the Docker
# recreate/restart proof into a known-bad registry.
_oc_parity_refused_marker() {
  local _cfg="$1" _root _py _cand
  [ -n "$_cfg" ] || return 1
  [ -f "$(dirname "$_cfg")/.openclaw-registry-parity-refused" ] || return 1
  _root="$(dirname "$_cfg")"
  _py=""
  for _cand in \
    "${SKILLS_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${EXTRACTED_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${ONBOARDING_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${_root}/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${_root}/23-ai-workforce-blueprint/scripts/core-company-convert.py"; do
    [ -n "$_cand" ] && [ -f "$_cand" ] && { _py="$_cand"; break; }
  done
  if [ -n "$_py" ] && command -v python3 >/dev/null 2>&1; then
    python3 -I "$_py" --root "$_root" --archive-stale-parity-marker >/dev/null 2>&1 || true
  fi
  [ -f "${_root}/.openclaw-registry-parity-refused" ]
}

# _oc_guard_before_registration: C2 (b) guard run immediately BEFORE any step
# that writes agents.entries. (1) Half-converted box (receipt exists, not
# consolidated): finish the converter FIRST; when it still is not
# consolidated, refuse the registration pass (return 1) so a second pass can
# never re-register retired ids. (2) Strip journal-deleted ids the step may
# have just written. $1 = openclaw.json path. Fail-open only when no receipt
# exists at all (ordinary pre-consolidation box: unchanged behaviour).
_oc_guard_before_registration() {
  local _cfg="$1" _stripped=""
  _OC_GUARD_CFG="$_cfg"
  _OC_GUARD_CONVERTER_RAN=""
  [ -n "$_cfg" ] && [ -f "$_cfg" ] || return 0
  _OC_JOURNAL_DELETED_IDS="$(_oc_journal_deleted_ids)"
  _OC_HALF_CONVERTED="$(_oc_half_converted)"
  if [ "$_OC_HALF_CONVERTED" = "yes" ]; then
    echo "  [consolidation-guard] half-converted box (convert receipt present, not consolidated) -- finishing the converter before any agents.entries write"
    _OC_GUARD_CONVERTER_RAN=1
    oc_convert_core_company convert || true
    _OC_HALF_CONVERTED="$(_oc_half_converted)"
    if [ "$_OC_HALF_CONVERTED" = "yes" ]; then
      echo "  [consolidation-guard] REFUSING registration pass: box is still half-converted after the converter ran -- a second registration pass must not re-add retired agents" >&2
      return 1
    fi
  fi
  _stripped="$(_oc_strip_journal_deleted "$_cfg")"
  if [ -n "$_stripped" ]; then
    echo "  [consolidation-guard] removed journal-deleted id(s) from agents registry (never re-added): [${_stripped}]"
  fi
  return 0
}

# _oc_apply_store_cap_inline <root>: C2 (e) minimal inline replica of C5's
# script semantics (scripts/oc-sqlite-store-cap.py is C5-owned; do not edit
# it here). Raises 64 -> 200 by exact pattern on the LIVE install dist:
# MAX_STORES=<n>;, maxStores:<n>}, reserveSqliteWorkerClient(...,<n>, ,
# maxPendingOpens:<n>}, plus the minified alias form (one numeric binding
# used at those sites, e.g. yF=64 -> yF=200, C5 ALIAS_DEF semantics) --
# including the 2026.12.6+ maxStores:64 site in
# shared-worker-host-sqlite-worker-store-*.mjs. Live-install candidates in
# order: $OC_SQLITECAP_PREFIX, running-gateway prefix (ps), ~/.npm-global,
# /home/node/.openclaw/npm-global, /data/.npm-global, ~/.openclaw/git-install/
# openclaw (dist at <prefix>/lib/node_modules/openclaw/dist OR
# <prefix>/dist for git installs). All-or-none per file scan: a file with an
# unaccounted form is left untouched and reported. Z21: returns 0 only on
# positive proof -- dist found, no refusal, read-back values_after min>=200.
# No install / empty scan / unknown = 2 refused. Callers gate on rc, never text.
_oc_apply_store_cap_inline() {
  local _root="$1" py out rc
  command -v python3 >/dev/null 2>&1 || return 2
  py="$(mktemp "${TMPDIR:-/tmp}/oc-store-cap-inline.XXXXXX")" || return 2
  cat > "$py" <<'PYEOF'
import glob, os, re, sys
root = sys.argv[1]
STOCK, TARGET = 64, 200
pats = [
    re.compile(r"(?<![\w$])MAX_STORES\s*=\s*(\d+)\s*;"),
    re.compile(r"maxStores:\s*(\d+)\s*\}"),
    re.compile(r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),\s*(\d+)\s*,"),
    re.compile(r"maxPendingOpens:\s*(\d+)\s*\}"),
]
_VAL = r"(?:\d+|MAX_STORES|[A-Za-z_$][\w$]*)"
# FORM patterns mirror C5 count_sites: every cap mention must be accounted
# for (number, MAX_STORES ref, or alias ref whose single binding is in-file).
# A schema declaration (maxStores:z.number()...) is not a form: the brace /
# comma close after the value excludes it.
FORMS = [
    re.compile(r"maxStores\s*:\s*" + _VAL + r"\s*[},]"),
    re.compile(r"(?<!function )reserveSqliteWorkerClient\(\s*this\.clients\s*,\s*this\.stores\.values\(\)\s*,\s*" + _VAL + r"\s*,"),
    re.compile(r"maxPendingOpens\s*:\s*" + _VAL + r"\s*[},]"),
]
ALIAS_PATTERNS = [
    re.compile(r"maxStores:\s*([A-Za-z_$][\w$]*)\s*\}"),
    re.compile(r"reserveSqliteWorkerClient\(this\.clients,\s*this\.stores\.values\(\),\s*([A-Za-z_$][\w$]*)\s*,"),
    re.compile(r"maxPendingOpens:\s*([A-Za-z_$][\w$]*)\s*\}"),
]
ALIAS_DEF = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*=\s*(\d+)\b")
def dists():
    cands = []
    env = os.environ.get("OC_SQLITECAP_PREFIX") or os.environ.get("OPENCLAW_NPM_PREFIX")
    # Explicit env prefix wins outright (test + operator override); running
    # gateway next; known prefixes last. Order == C5 resolve_prefix.
    prefixes = []
    if env: prefixes.append(env)
    home = os.path.expanduser("~")
    # C5/C2 order: explicit env first, then the RUNNING gateway's prefix
    # (ps line-match like C5 resolve_prefix), then known prefixes. The
    # running prefix must NOT be shadowed by a stale ~/.npm-global install.
    try:
        import subprocess
        _ps = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True, timeout=10).stdout or ""
        for _line in _ps.splitlines():
            if "gateway" in _line and "openclaw" in _line:
                _m = re.search(r"(/\S*?)/lib/node_modules/openclaw/", _line)
                if _m and _m.group(1) not in prefixes: prefixes.append(_m.group(1))
    except Exception:
        pass
    prefixes += [os.path.join(home, ".npm-global"), "/home/node/.openclaw/npm-global",
                 "/data/.npm-global", os.path.join(home, ".openclaw", "git-install"),
                 "/data/.openclaw/git-install"]
    for p in prefixes:
        for d in (os.path.join(p, "lib", "node_modules", "openclaw", "dist"),
                  os.path.join(p, "openclaw", "dist"), os.path.join(p, "dist")):
            if os.path.isdir(d) and os.path.isfile(os.path.join(d, "..", "package.json")) or \
               os.path.isdir(d) and glob.glob(os.path.join(d, "shared-worker-host-sqlite-worker-store-*.mjs")):
                if d not in cands: cands.append(d)
        # git-install layout: <root>/git-install/openclaw/dist
        for d in glob.glob(os.path.join(p, "openclaw", "dist")):
            if d not in cands: cands.append(d)
    # explicit root git-install
    for base in (os.path.join(root, "git-install", "openclaw", "dist"),
                 os.path.join(root, "git-install", "dist")):
        if os.path.isdir(base) and base not in cands: cands.insert(0, base)
    return cands
found = dists()
if not found:
    print("sqlitecap-inline: REFUSED no live OpenClaw dist found")
    raise SystemExit(2)
_vals = set(); _changed = 0; _refused = []
for dist in found[:1]:
    files = glob.glob(os.path.join(dist, "*.mjs")) + glob.glob(os.path.join(dist, "*.js")) + \
            glob.glob(os.path.join(dist, "**", "*.mjs"), recursive=True) + \
            glob.glob(os.path.join(dist, "**", "*.js"), recursive=True)
    files = sorted(set(files))
    for path in files:
        # ponytail: dist lives under lib/node_modules/openclaw/dist -- a
        # node_modules component skip would kill every real file. Only skip
        # nested node_modules BELOW dist.
        _rel = os.path.relpath(path, dist)
        if "node_modules" in _rel.split(os.sep): continue
        try:
            with open(path, encoding="utf-8", errors="surrogateescape") as fh:
                text = fh.read()
        except OSError:
            continue
        if "maxStores" not in text and "MAX_STORES" not in text and "reserveSqliteWorkerClient" not in text:
            continue
        # Closure accounting (C5 count_sites semantics): forms must equal
        # numeric + MAX_STORES-ref + alias-ref, and each alias identifier
        # must have exactly one numeric binding in this file. Any miss is
        # REFUSED with the file untouched (all-or-none per file).
        # C5 count_sites: const def counted separately, never in FORMS;
        # excluding pats[0] here keeps const-only/refs/guard shapes green.
        # _vals still records it and the rewrite loop below still raises it.
        accounted = 0
        for _i, rx in enumerate(pats):
            for m in rx.finditer(text):
                if _i: accounted += 1
                _vals.add(int(m.group(1)))
        for rx in (re.compile(r"maxStores:\s*MAX_STORES\b"),
                   re.compile(r"this\.stores\.values\(\),\s*MAX_STORES\b"),
                   re.compile(r"maxPendingOpens:\s*MAX_STORES\b")):
            accounted += len(rx.findall(text))
        alias_uses = {}
        for rx in ALIAS_PATTERNS:
            for m in rx.finditer(text):
                if m.group(1) == "MAX_STORES": continue
                accounted += 1
                alias_uses[m.group(1)] = alias_uses.get(m.group(1), 0) + 1
        forms = sum(len(rx.findall(text)) for rx in FORMS)
        _bad = "accounted %d forms but %d expected" % (accounted, forms) if accounted != forms else None
        idents = sorted(alias_uses)
        for ident in idents:
            defs = [m for m in ALIAS_DEF.finditer(text) if m.group(1) == ident]
            if len(defs) != 1:
                _bad = "alias %s has %d numeric bindings" % (ident, len(defs)); break
            _vals.add(int(defs[0].group(2)))
        if _bad:
            _refused.append("%s (%s)" % (os.path.basename(path), _bad))
            continue
        new = text; nfile = 0
        for rx in pats:
            def _repl(m):
                global_vals = int(m.group(1))
                if global_vals > STOCK: return m.group(0)
                return m.group(0)[:m.start(1)-m.start()] + str(TARGET) + m.group(0)[m.end(1)-m.start():]
            new2 = rx.sub(_repl, new)
            if new2 != new: nfile += 1; new = new2
        for ident in idents:
            defs = [m for m in ALIAS_DEF.finditer(new) if m.group(1) == ident]
            m = defs[0]
            if int(m.group(2)) > STOCK: continue
            new = new[:m.start(2)] + str(TARGET) + new[m.end(2):]; nfile += 1
        banned = False
        for rx in pats:
            for m in rx.finditer(new):
                if int(m.group(1)) == STOCK: banned = True
        for ident in idents:
            defs = [m for m in ALIAS_DEF.finditer(new) if m.group(1) == ident]
            if len(defs) != 1 or int(defs[0].group(2)) == STOCK: banned = True
        if banned:
            _refused.append(os.path.basename(path)); continue
        if nfile and new != text:
            try:
                tmp = path + ".sqlitecap-tmp"
                with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as fh: fh.write(new)
                os.replace(tmp, path); _changed += 1
            except OSError as e:
                _refused.append("%s (%s)" % (os.path.basename(path), e))
# Z21 read-back: re-scan written files; success only if every numeric site >=TARGET.
_after = set()
for _dist in found[:1]:
    for _path in sorted(set(glob.glob(os.path.join(_dist, "**", "*.mjs"), recursive=True) +
                          glob.glob(os.path.join(_dist, "**", "*.js"), recursive=True))):
        if "node_modules" in os.path.relpath(_path, _dist).split(os.sep):
            continue
        try:
            with open(_path, encoding="utf-8", errors="surrogateescape") as _fh:
                _txt = _fh.read()
        except OSError:
            continue
        if "maxStores" not in _txt and "MAX_STORES" not in _txt and "reserveSqliteWorkerClient" not in _txt:
            continue
        for _rx in pats:
            for _m in _rx.finditer(_txt):
                _after.add(int(_m.group(1)))
        for _ident in set(re.findall(r"maxStores:\s*([A-Za-z_$][\w$]*)\s*\}", _txt)):
            _defs = [m for m in re.finditer(r"(?<![\w$.])" + re.escape(_ident) + r"\s*=\s*(\d+)\b", _txt)]
            if len(_defs) == 1:
                _after.add(int(_defs[0].group(1)))
print("sqlitecap-inline: dist=%s changed_files=%d values_before=%s values_after=%s"
      % (found[0], _changed, sorted(_vals), sorted(_after)))
if _refused:
    print("sqlitecap-inline: REFUSED in: %s" % ", ".join(sorted(set(_refused))[:4]))
    raise SystemExit(2)
if not _after or min(_after) < TARGET:
    print("sqlitecap-inline: REFUSED read-back values_after=%s below %d" % (sorted(_after), TARGET))
    raise SystemExit(2)
raise SystemExit(0)
PYEOF
  rc=0
  out="$(_OC_CAP_ROOT="$_root" python3 -I "$py" "$_root" 2>&1)" || rc=$?
  rm -f "$py"
  printf '%s\n' "$out"
  return "$rc"
}

# _oc_agent_db_count <root>: Z21 protected-store count. Distinct ids in
# agents.entries union agents.list union agents/<id>/agent/openclaw-agent.sqlite
# (agents-retired/ excluded). Prints count; rc 2 when root/config unreadable
# (caller must fail closed, never treat 0 as safe).
_oc_agent_db_count() {
  local _root="$1" py out rc=0
  command -v python3 >/dev/null 2>&1 || return 2
  py="$(mktemp "${TMPDIR:-/tmp}/oc-store-count.XXXXXX")" || return 2
  cat > "$py" <<'PYEOF'
import json, os, sys
root = sys.argv[1]
ids = set()
try:
    with open(os.path.join(root, "openclaw.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
except Exception:
    raise SystemExit(2)
ag = cfg.get("agents") or {}
ent = ag.get("entries")
if isinstance(ent, dict):
    ids.update(str(k) for k in ent)
lst = ag.get("list")
if isinstance(lst, list):
    ids.update(str(r.get("id")) for r in lst if isinstance(r, dict) and r.get("id"))
try:
    names = os.listdir(os.path.join(root, "agents"))
except OSError:
    names = []
for name in names:
    if name.startswith("."):
        continue
    if os.path.isfile(os.path.join(root, "agents", name, "agent", "openclaw-agent.sqlite")):
        ids.add(name)
print(len(ids))
PYEOF
  out="$(python3 -I "$py" "$_root" 2>/dev/null)" || rc=$?
  rm -f "$py"
  [ "$rc" -eq 0 ] || return 2
  printf '%s' "$out"
  return 0
}

# _oc_store_needed <stores>: peak open stores on a full reload (2 per agent
# database while the old generation holds handles + 32 shared stores).
_oc_store_needed() { printf '%s' "$(( 2 * ${1:-0} + 32 ))"; }
# _oc_store_fit_ok <effective-cap> <needed>: cap>=needed (guard is size>=cap).
_oc_store_fit_ok() {
  [ -n "${1:-}" ] && [ -n "${2:-}" ] || return 1
  [ "$1" -ge "$2" ] 2>/dev/null
}

# Prints "<count>|<sorted-comma-list>" of subdirectories under $1. "0|" when
# the directory does not exist (fresh/unprovisioned box -- not a fault, just
# no baseline to compare against).
_registry_agent_dirs() {
  local dir="$1" n=0 f b names=""
  if [ ! -d "$dir" ]; then
    printf '0|\n'
    return 0
  fi
  for f in "$dir"/*/; do
    [ -d "$f" ] || continue
    b="$(basename "$f")"
    n=$((n + 1))
    if [ -z "$names" ]; then names="$b"; else names="$names,$b"; fi
  done
  if [ "$n" -gt 0 ]; then
    names="$(printf '%s' "$names" | tr ',' '\n' | sort | tr '\n' ',' | sed 's/,$//')"
  fi
  printf '%s|%s\n' "$n" "$names"
  return 0
}

# The one loud refusal banner for a parity violation, plus the marker file
# and the best-effort RR escalation. Matches the shape of
# _agents_list_refuse_banner above so every gate in this file refuses the
# same way.
_registry_parity_refuse() {
  local box="$1" cfg="$2" phase="$3" reason="$4" detail="$5" marker
  marker="$(dirname "$cfg")/.openclaw-registry-parity-refused"
  {
    printf 'refused_at=%s\n' "$(date '+%Y-%m-%dT%H:%M:%S')"
    printf 'phase=%s\n' "$phase"
    printf 'box=%s\n' "$box"
    printf 'config=%s\n' "$cfg"
    printf 'reason=%s\n' "$reason"
    printf 'detail=%s\n' "$detail"
  } > "$marker" 2>/dev/null || true

  echo ""
  echo "  ################################################################"
  echo "  ##  ROLL REFUSED -- REGISTRY-PARITY GATE ($phase)"
  echo "  ################################################################"
  echo "  ##  Box    : $box"
  echo "  ##  Config : $cfg"
  echo "  ##"
  echo "  ##  $reason"
  echo "  ##  $detail"
  echo "  ##"
  echo "  ##  \`openclaw config validate\` WOULD PASS on this box right now --"
  echo "  ##  a config with zero (or fewer) departments is a perfectly valid"
  echo "  ##  config. Validity is not health. Do not use it to override this."
  echo "  ##"
  echo "  ##  THIS GATE NEVER AUTO-RESTORES. A parity violation could be an"
  echo "  ##  intended roster change; only a human (or this box's own"
  echo "  ##  standing sentinel) can tell the difference. Marker written:"
  echo "  ##    $marker"
  echo "  ##"
  echo "  ##  RECOVERY: look for a pre-incident backup BEFORE restoring"
  echo "  ##  anything -- verify its agent count first:"
  echo "  ##    ${cfg}.bak-pre-agents-list-migration-*"
  echo "  ##    ${cfg}.last-good  (⚠ can be poisoned by the same writer that"
  echo "  ##                       caused the loss -- verify its count too)"
  echo "  ##  Copy whichever backup verifies clean to a path no updater or"
  echo "  ##  migration touches BEFORE restoring it."
  echo "  ################################################################"
  echo ""

  _registry_parity_escalate "$box" "$cfg" "$phase" "$reason" "$detail"
}

# Best-effort Rescue Rangers escalation. NEVER fails the gate: on most boxes
# today RESCUE_RANGERS_WEBHOOK_URL is not set, and that is a documented,
# silent no-op -- the marker file and banner above are the escalation record
# in that case. When it IS set, POSTs the same nine-field payload shape the
# agent-side escalation template uses (rescue-escalation-section.md.tpl).
_registry_parity_escalate() {
  local box="$1" cfg="$2" phase="$3" reason="$4" detail="$5" payload rc
  if [ -z "${RESCUE_RANGERS_WEBHOOK_URL:-}" ]; then
    echo "  [registry-parity] RESCUE_RANGERS_WEBHOOK_URL not set on this box -- skipping the live escalation POST. The marker file and banner above ARE the escalation record." >&2
    return 0
  fi
  if ! command -v curl >/dev/null 2>&1 || ! command -v python3 >/dev/null 2>&1; then
    echo "  [registry-parity] curl or python3 not on PATH -- skipping the live escalation POST." >&2
    return 0
  fi
  # No literal suffix after the X's -- see the mktemp note in
  # _agents_list_detect() above.
  payload="$(mktemp "${TMPDIR:-/tmp}/registry-parity-escalation.XXXXXX")" || return 0
  RPG_BOX="${FLEET_STANDING_BOX_SLUG:-$box}" RPG_PHASE="$phase" RPG_REASON="$reason" RPG_DETAIL="$detail" RPG_CFG="$cfg" \
    python3 -c '
import json, os
print(json.dumps({
    "action": "escalate",
    "person": "update-skills.sh registry-parity gate (automated)",
    "clientName": "a box",
    "agentName": "registry-parity-gate",
    "boxName": os.environ.get("RPG_BOX", "unknown-box"),
    "boxType": "unknown",
    "openclawVersion": "unknown",
    "problem": "REGISTRY-STRIP (%s): %s" % (os.environ.get("RPG_PHASE", ""), os.environ.get("RPG_REASON", "")),
    "alreadyTried": "registry-parity gate refused the roll (exit 78) and wrote a marker next to %s; no restore attempted. %s" % (os.environ.get("RPG_CFG", ""), os.environ.get("RPG_DETAIL", "")),
    "returnTo": "repo-gate",
}))
' > "$payload" 2>/dev/null

  # NOT a bash array here on purpose. `"${arr[@]}"` on a ZERO-LENGTH array
  # under `set -u` (this script runs `set -euo pipefail`) throws "unbound
  # variable" on stock bash 3.2.57 and would ABORT the whole updater at
  # exactly the moment it is trying to report a registry-parity refusal --
  # the CLAUDE.md negative-result contract names this exact trap ("bash 3.2
  # `set -u` on an empty array"). Two explicit curl invocations instead of
  # one array-built one: more lines, zero cleverness, nothing to trip on.
  rc=0
  if [ -n "${RESCUE_RANGERS_WEBHOOK_SECRET:-}" ]; then
    curl -s -m 10 -X POST "$RESCUE_RANGERS_WEBHOOK_URL" \
      -H "Content-Type: application/json" \
      -H "X-Rescue-Secret: ${RESCUE_RANGERS_WEBHOOK_SECRET}" \
      --data-binary "@$payload" >/dev/null 2>&1 || rc=$?
  else
    curl -s -m 10 -X POST "$RESCUE_RANGERS_WEBHOOK_URL" \
      -H "Content-Type: application/json" \
      --data-binary "@$payload" >/dev/null 2>&1 || rc=$?
  fi
  rm -f "$payload" 2>/dev/null || true
  if [ "$rc" -ne 0 ]; then
    echo "  [registry-parity] escalation POST failed/unavailable (rc=$rc, non-fatal) -- marker + banner remain the record." >&2
  else
    echo "  [registry-parity] escalation POSTed to Rescue Rangers." >&2
  fi
  return 0
}

# The gate itself. $1 = "pre" or "post". Returns 0 = clear, 78 = REFUSED (a
# parity violation was found -- the caller must exit 78 immediately, matching
# the same EX_CONFIG contract agents_list_gate uses).
registry_parity_gate() {
  local phase="$1" ocjson agentsdir box
  local snap sverdict scount sids dirsnap dircount dirnames

  box="$(hostname 2>/dev/null || uname -n 2>/dev/null || echo 'unknown-box')"
  ocjson="$(_registry_parity_ocjson)"
  agentsdir="$(_registry_parity_agentsdir)"

  if [ ! -f "$ocjson" ]; then
    echo "  [registry-parity:$phase] no config at $ocjson (fresh box) -- nothing to check."
    [ "$phase" = "pre" ] && _REGISTRY_PARITY_PRE_VERDICT="NO-CONFIG"
    return 0
  fi

  snap="$(_registry_snapshot "$ocjson")"
  sverdict="${snap%%|*}"
  scount="$(printf '%s' "$snap" | cut -d'|' -f2)"
  sids="$(printf '%s' "$snap" | cut -d'|' -f3-)"

  dirsnap="$(_registry_agent_dirs "$agentsdir")"
  dircount="${dirsnap%%|*}"
  dirnames="${dirsnap#*|}"

  echo "  [registry-parity:$phase] registry=$sverdict count=$scount ids=[${sids:-<none>}] | agents-dir($agentsdir) count=$dircount"

  if [ "$sverdict" = "UNDETERMINED" ]; then
    echo "  [registry-parity:$phase] ⚠ config could not be read/parsed -- an unreadable config is NOT proof of a healthy registry. Count checks SKIPPED this phase (not silently passed)."
    [ "$phase" = "pre" ] && _REGISTRY_PARITY_PRE_VERDICT="UNDETERMINED"
    return 0
  fi

  # Normalize ABSENT/NO-CONFIG to a zero count for the arithmetic below.
  case "$sverdict" in ABSENT|NO-CONFIG) scount=0 ;; esac

  # ---- CHECK 1: ABSOLUTE FLOOR (every phase) ----
  # C2 (a): converter-retired dirs stay on disk by design. Count live dirs.
  local _floor_dirs="$dircount"
  if [ "$phase" = "post" ]; then
    local _fr_ids="" _fr_id _fr_ifs _fr_live_n=0
    _fr_ids="$(_oc_retired_ids)"
    local _fr_journal=""
    _fr_journal="$(_oc_journal_deleted_ids)"
    if [ -n "$_fr_journal" ]; then
      if [ -z "$_fr_ids" ]; then _fr_ids="$_fr_journal";
      else _fr_ids="$_fr_ids,$_fr_journal"; fi
    fi
    if [ -n "${_REGISTRY_PARITY_PRE_RETIRED:-}" ]; then
      if [ -z "$_fr_ids" ]; then _fr_ids="$_REGISTRY_PARITY_PRE_RETIRED";
      else _fr_ids="$_fr_ids,$_REGISTRY_PARITY_PRE_RETIRED"; fi
    fi
    if [ -n "${_OC_JOURNAL_DELETED_IDS:-}" ]; then
      if [ -z "$_fr_ids" ]; then _fr_ids="$_OC_JOURNAL_DELETED_IDS";
      else _fr_ids="$_fr_ids,$_OC_JOURNAL_DELETED_IDS"; fi
    fi
    _fr_ifs="$IFS"; IFS=','
    for _fr_id in $dirnames; do
      IFS="$_fr_ifs"; [ -z "$_fr_id" ] && continue
      case ",${_fr_ids}," in
        *",$(printf '%s' "$_fr_id" | tr '[:upper:]' '[:lower:]'),"*) : ;;
        *) _fr_live_n=$((_fr_live_n + 1)) ;;
      esac
      IFS=','
    done
    IFS="$_fr_ifs"
    _floor_dirs="$_fr_live_n"
  fi
  if [ "$phase" = "post" ]; then dircount="$_floor_dirs"; fi
  if [ "$scount" -le 1 ] && [ "$dircount" -gt 2 ]; then
    _registry_parity_refuse "$box" "$ocjson" "$phase" \
      "ABSOLUTE FLOOR: the registry declares only $scount agent(s) (ids=[${sids:-<none>}]) while $agentsdir holds $dircount agent subdirectories (names=[${dirnames:-<none>}])." \
      "This is the exact signature of the 2026-08-11 registry-strip incident: the on-disk agent identities survived; only the registry pointing to them was emptied."
    return 78
  fi

  if [ "$phase" = "pre" ]; then
    _REGISTRY_PARITY_PRE_VERDICT="$sverdict"
    _REGISTRY_PARITY_PRE_COUNT="$scount"
    _REGISTRY_PARITY_PRE_IDS="$sids"
    _REGISTRY_PARITY_PRE_DIRCOUNT="$dircount"
    _REGISTRY_PARITY_PRE_RETIRED="$(_oc_retired_ids)"
    _OC_JOURNAL_DELETED_IDS="$(_oc_journal_deleted_ids)"
    _OC_HALF_CONVERTED="$(_oc_half_converted)"
    return 0
  fi

  # ---- CHECK 2: REGRESSION (post only, vs this run's own pre snapshot) ----
  if [ -z "$_REGISTRY_PARITY_PRE_VERDICT" ] || [ "$_REGISTRY_PARITY_PRE_VERDICT" = "UNDETERMINED" ] || [ "$_REGISTRY_PARITY_PRE_VERDICT" = "NO-CONFIG" ]; then
    echo "  [registry-parity:post] no usable 'pre' snapshot from this run (was: ${_REGISTRY_PARITY_PRE_VERDICT:-<never captured>}) -- regression check skipped; the absolute-floor check above still ran."
    return 0
  fi

  # C2/G3: ids the converter recorded as planned retirements (receipt rows
  # with entry+head, done or not-yet-done mid-fold) and ids the deletion
  # journal records are expected absences -- re-read at 'post' so
  # retirements DURING this run count too. Count check compares against
  # the pre count minus those expected retirements.
  local _expected_gone=""
  _expected_gone="$(_oc_retired_ids)"
  local _journal_gone=""
  _journal_gone="$(_oc_journal_deleted_ids)"
  if [ -n "$_journal_gone" ]; then
    if [ -z "$_expected_gone" ]; then _expected_gone="$_journal_gone";
    else _expected_gone="$_expected_gone,$_journal_gone"; fi
  fi
  local _OcExpectedCount="$_REGISTRY_PARITY_PRE_COUNT"
  if [ -n "${_REGISTRY_PARITY_PRE_RETIRED:-}" ]; then
    if [ -z "$_expected_gone" ]; then _expected_gone="$_REGISTRY_PARITY_PRE_RETIRED";
    else _expected_gone="$_expected_gone,$_REGISTRY_PARITY_PRE_RETIRED"; fi
  fi
  if [ -n "${_OC_JOURNAL_DELETED_IDS:-}" ]; then
    if [ -z "$_expected_gone" ]; then _expected_gone="$_OC_JOURNAL_DELETED_IDS";
    else _expected_gone="$_expected_gone,$_OC_JOURNAL_DELETED_IDS"; fi
  fi
  if [ -n "$_expected_gone" ]; then
    local _eg_pre_n=0 _eg_id _eg_save_ifs
    _eg_save_ifs="$IFS"; IFS=','
    for _eg_id in $_REGISTRY_PARITY_PRE_IDS; do
      IFS="$_eg_save_ifs"
      [ -z "$_eg_id" ] && continue
      case ",${_expected_gone}," in
        *",$(printf '%s' "$_eg_id" | tr '[:upper:]' '[:lower:]'),"*) _eg_pre_n=$((_eg_pre_n + 1)) ;;
      esac
      IFS=','
    done
    IFS="$_eg_save_ifs"
    _OcExpectedCount=$((_REGISTRY_PARITY_PRE_COUNT - _eg_pre_n))
    [ "$_OcExpectedCount" -lt 0 ] && _OcExpectedCount=0
    echo "  [registry-parity:post] converter-retired ids are expected absences (not IDENTITY LOSS): [${_expected_gone}]"
  fi

  if [ "$scount" -lt "$_OcExpectedCount" ]; then
    _registry_parity_refuse "$box" "$ocjson" "post" \
      "REGRESSION: the registry held $_REGISTRY_PARITY_PRE_COUNT agent(s) at the START of this run and holds only $scount now." \
      "pre ids=[${_REGISTRY_PARITY_PRE_IDS:-<none>}]  post ids=[${sids:-<none>}]. This run's own writes are not trusted; nothing after this point in the run proceeds."
    return 78
  fi

  # Identity check: every id present at 'pre' must still be present at
  # 'post', even if the count happens to match -- a drop-one/add-one swap is
  # not a loss by count, but it IS a loss of that specific agent.
  # C2: an id recorded retired in the convert receipt is an expected absence.
  local missing="" id_pre save_ifs
  save_ifs="$IFS"
  IFS=','
  for id_pre in $_REGISTRY_PARITY_PRE_IDS; do
    IFS="$save_ifs"
    [ -z "$id_pre" ] && continue
    local _id_lc
    _id_lc="$(printf '%s' "$id_pre" | tr '[:upper:]' '[:lower:]')"
    case ",${_expected_gone}," in
      *",${_id_lc},"*) continue ;;
    esac
    case ",${sids}," in
      *",${id_pre},"*) : ;;
      *)
        if [ -z "$missing" ]; then missing="$id_pre"; else missing="$missing,$id_pre"; fi
        ;;
    esac
    IFS=','
  done
  IFS="$save_ifs"

  if [ -n "$missing" ]; then
    _registry_parity_refuse "$box" "$ocjson" "post" \
      "IDENTITY LOSS: agent id(s) present at the START of this run are GONE from the registry now: [$missing]." \
      "pre ids=[${_REGISTRY_PARITY_PRE_IDS:-<none>}]  post ids=[${sids:-<none>}]. Count alone did not catch this -- a swap can hide a real loss behind a matching total."
    return 78
  fi

  echo "  [registry-parity:post] ✓ no loss: pre=$_REGISTRY_PARITY_PRE_COUNT post=$scount, all pre ids still present."
  return 0
}

# ----------------------------------------------------------
# SELF-HEAL: weekly-cron updater URL
# ----------------------------------------------------------
# THE BUG THIS REPAIRS
# Two updaters used to live in this repo under the same filename. THIS one
# (repo root update-skills.sh) is the canonical one: it carries the wiring,
# state-machine, A3 content-gate and manifest/stamp pipeline.
# scripts/update-skills.sh was a much smaller, independently-maintained
# script that only copied skills and never received any of the fixes below
# it -- a real 3-box pilot ran it (via a stale cron/doc reference) and
# produced a byte-identical AGENTS.md every week while its own version stamp
# climbed: a hollow update reported as a success. It is now RETIRED to a
# loud-failing shim (see scripts/update-skills.sh's own header) that exits
# non-zero unconditionally, so a wrong invocation can never again silently
# "succeed". This self-heal still exists to repoint any box whose weekly
# cron script still names that path -- pointing at the shim is loudly wrong
# in its own right now, but repointing it to the real URL is strictly better
# than leaving a box's cron broken.
#
# Every box runs $HOME/.openclaw/skills/.update-restart-if-needed from a Sunday
# 03:00 cron. scripts/setup-weekly-update.sh was corrected on 2026-06-27
# (6a881c8a) to install the ROOT url, but NOTHING rewrote the copy already on
# disk -- so every box provisioned BEFORE that date runs the LEGACY path
# every week, forever (and now gets a loud failure instead of a hollow
# success). This function repoints those boxes.
#
# HISTORY -- READ THIS BEFORE DELETING THE SELF-HEAL (updated at the PR #670 /
# PR #671 merge, so the comment does not outlive the facts it describes)
# When #670 was written, scripts/update-skills.sh was VERSION-GATED: a skill
# whose local skill-version.txt matched the staged string was SKIPPED without
# its contents ever being examined, shared-utils/ and universal-sops/ were not
# referenced anywhere in the file, and the version stamp was written ANYWAY.
# It therefore stamped boxes as current that were not, and that poisoned stamp
# then made THIS script's "Already up to date" gate exit 0 without copying
# anything -- a fleet roll read a matching stamp and silently no-oped while
# reporting success.
#
# BOTH halves of that were fixed in the same merge as this comment originally
# landed:
#   * scripts/update-skills.sh (at the time) started deciding per skill on
#     CONTENT, delivering shared-utils/ and universal-sops/, and WITHHOLDING
#     the stamp (exit 1) when a source file was still absent after the copy.
#   * this script's same-version non-interactive branch no longer blind-exits;
#     it runs a CONTENT RECHECK before deciding (see _SAME_VERSION_RECHECK).
# So a poisoned stamp is no longer produced, and an existing one no longer
# blinds this script. scripts/update-skills.sh has since been retired
# entirely (see above) -- the fleet-wide fix is no longer "make the legacy
# script safer", it is "there is only one updater, and the other name fails
# loudly". The self-heal below is still correct and still wanted -- it
# repoints a box's weekly cron to the URL that is actually canonical. Boxes
# still on the legacy URL re-fetch that file from main on every run, so they
# hit the loud shim failure immediately regardless of whether this heal fires
# -- the heal just gets them back to a WORKING weekly update sooner.
#
# PLACEMENT IS LOAD-BEARING
# The call site sits BEFORE the UPDATE-PENDING prompt and BEFORE the version
# gate -- both of which `exit 0`. A self-heal placed after either one would
# never execute on precisely the boxes that are already poisoned, i.e. the only
# boxes it exists to rescue. Do not move this call below the version gate.
#
# SAFETY
# The edit is surgical (the URL line only), always takes a timestamped backup
# first, and rewrites through a temp file + `cat >` so the original inode and
# its 0700 permissions are preserved. It never CREATES the cron script and
# never touches crontab -- installing a cron remains setup-weekly-update.sh's
# job. On a box that is already correct it is a silent no-op.
#
# PATH NOTE: this targets $HOME/.openclaw/skills explicitly rather than
# $SKILLS_DIR. discover_skills_dir() resolves to /data/.openclaw/skills on VPS
# platforms, but setup-weekly-update.sh hardcodes the $HOME path when it writes
# the cron script -- so $HOME is where the file to repair actually lives. Both
# are checked anyway (deduplicated) in case a box differs.
# ----------------------------------------------------------
CANONICAL_UPDATER_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF:-main}/update-skills.sh"
# The moving-branch spelling stays recognisable so a box already healed to it is
# never mistaken for a custom updater URL once an approved release is pinned.
CANONICAL_UPDATER_URL_MAIN="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/update-skills.sh"
LEGACY_UPDATER_PATH_FRAGMENT="main/scripts/update-skills.sh"
# Since the fleet-refresh roll-safety release the weekly cron runs the SAME
# full path as the operator's roll (onboarding + 999 + Command Center + health
# gate + rollback) via scripts/weekly-full-update.sh, which itself runs this
# updater. Both older URLs are repointed there.
WEEKLY_FULL_UPDATE_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF:-main}/scripts/weekly-full-update.sh"
WEEKLY_FULL_UPDATE_URL_MAIN="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/scripts/weekly-full-update.sh"

heal_one_weekly_cron_updater() {
  local cron_script="$1"

  # Never CREATE the cron script here -- only repair one already on disk.
  [ -f "$cron_script" ] || return 0

  # Pin-gate default repair. A Sunday script written by setup-weekly-update.sh
  # from 2026-11-01 carries a release-pin gate defaulting to "enforce", so on a
  # box with no release-pin.json it refuses (RELEASE_PIN_UNCONFIGURED) BEFORE it
  # downloads anything -- a repo fix can never reach it. Rewrite that one line to
  # the fixed rule (enforce only when a pin is configured). Literal replace via
  # python3 (the gate itself needs python3); inode/mode kept by `cat >`.
  if grep -qF '[ -n "$m" ] || m="enforce"' "$cron_script" 2>/dev/null; then
    local pin_tmp
    pin_tmp="$(mktemp "${TMPDIR:-/tmp}/cron-heal-pin-XXXXXX" 2>/dev/null)" || pin_tmp=""
    if [ -n "$pin_tmp" ] && cp -p "$cron_script" "${cron_script}.bak.pin-$(date +%Y%m%d-%H%M%S)" 2>/dev/null \
       && python3 -I -c 'import sys
s=open(sys.argv[1]).read()
o="[ -n \"$m\" ] || m=\"enforce\""
n="[ -n \"$m\" ] || { if [ -n \"$(_release_pin_ref)\" ]; then m=\"enforce\"; else m=\"off\"; fi; }"
assert s.count(o)==1
open(sys.argv[2],"w").write(s.replace(o,n))' "$cron_script" "$pin_tmp" 2>/dev/null \
       && [ -s "$pin_tmp" ] && bash -n "$pin_tmp" 2>/dev/null; then
      cat "$pin_tmp" > "$cron_script"
      echo "  [cron-heal] release-pin gate default repaired (no pin => follow latest): $cron_script"
    else
      echo "  [cron-heal] WARN: release-pin gate repair failed -- $cron_script left untouched"
    fi
    [ -n "$pin_tmp" ] && rm -f "$pin_tmp"
  fi

  if grep -qF "$WEEKLY_FULL_UPDATE_URL" "$cron_script" 2>/dev/null \
     || { [ "${RELEASE_REF:-main}" = "main" ] && grep -qF "$WEEKLY_FULL_UPDATE_URL_MAIN" "$cron_script" 2>/dev/null; }; then
    echo "  [cron-heal] OK -- already runs the full weekly update: $cron_script"
    return 0
  fi
  if ! grep -q "$LEGACY_UPDATER_PATH_FRAGMENT" "$cron_script" 2>/dev/null \
     && ! grep -qF "$CANONICAL_UPDATER_URL" "$cron_script" 2>/dev/null \
     && ! grep -qF "$CANONICAL_UPDATER_URL_MAIN" "$cron_script" 2>/dev/null; then
    echo "  [cron-heal] OK -- custom updater URL, left alone: $cron_script"
    return 0
  fi

  echo "  [cron-heal] onboarding-only updater URL detected in $cron_script"

  local backup="${cron_script}.bak.$(date +%Y%m%d-%H%M%S)"
  # Disk pre-check before the copy: a cron script is tiny, but a box with no
  # room left must say so here rather than write a truncated backup and then
  # edit the original against it.
  if ! oc_backup_precheck_disk "$backup" "$(oc_backup_size_kb "$cron_script")" "cron-heal backup of $cron_script"; then
    echo "  [cron-heal] WARN: no disk headroom for a backup -- refusing to edit $cron_script"
    return 0
  fi
  if ! cp -p "$cron_script" "$backup" 2>/dev/null; then
    echo "  [cron-heal] WARN: could not write a backup -- refusing to edit $cron_script"
    return 0
  fi
  # RETENTION: prune sibling .bak.<ts> copies of THIS cron script only, and
  # only now that this run's backup is on disk. Every self-heal run used to
  # leave another .bak.<ts> behind forever.
  oc_backup_prune "$(dirname "$cron_script")" "$(basename "$cron_script").bak." "$backup"

  local tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/cron-heal-XXXXXX" 2>/dev/null)" || {
    echo "  [cron-heal] WARN: mktemp failed -- leaving $cron_script untouched"
    return 0
  }

  # Portable in-place edit: BSD sed (-i '') and GNU sed (-i) disagree on the
  # backup-suffix argument, so write to a temp file and copy it back instead of
  # using sed -i at all. `cat > "$cron_script"` (not mv) preserves the original
  # inode, owner and 0700 mode -- an mv would install the temp file's 0600.
  if sed -e "s|${LEGACY_UPDATER_PATH_FRAGMENT}|main/update-skills.sh|g" \
         -e "s|${CANONICAL_UPDATER_URL_MAIN}|${WEEKLY_FULL_UPDATE_URL}|g" \
         -e "s|${CANONICAL_UPDATER_URL}|${WEEKLY_FULL_UPDATE_URL}|g" "$cron_script" > "$tmp" 2>/dev/null \
     && [ -s "$tmp" ] \
     && grep -qF "$WEEKLY_FULL_UPDATE_URL" "$tmp" \
     && ! grep -q "$LEGACY_UPDATER_PATH_FRAGMENT" "$tmp"; then
    cat "$tmp" > "$cron_script"
    rm -f "$tmp"
    echo "  [cron-heal] REPOINTED -> full weekly update (scripts/weekly-full-update.sh)"
    echo "               script: $cron_script"
    echo "               backup: $backup"
  else
    rm -f "$tmp"
    echo "  [cron-heal] WARN: rewrite produced unexpected content -- original left untouched"
  fi
}

heal_weekly_cron_updater() {
  local seen=""
  local candidate
  for candidate in "$HOME/.openclaw/skills/.update-restart-if-needed" \
                   "${SKILLS_DIR:-}/.update-restart-if-needed"; do
    case "$candidate" in
      /.update-restart-if-needed|"") continue ;;   # empty SKILLS_DIR guard
    esac
    case " $seen " in
      *" $candidate "*) continue ;;               # already healed this path
    esac
    seen="$seen $candidate"
    heal_one_weekly_cron_updater "$candidate"
  done
}

# >>> CANONICAL-SCRIPTS-DELIVERY-BEGIN
# Deliver the complete canonical scripts/ tree additively. Canonical paths are
# authoritative for their own content and modes, while box-local paths absent
# from the repo are deliberately retained. This matches install.sh's existing
# merge/add behavior and avoids deleting legitimate local operator tooling.
# $3 (optional) is a display label only — the delivery logic is identical for
# scripts/ and for config/ (v21.6.0 reuses it verbatim for config/ so the pin
# file gets the SAME completeness receipt: byte-compare + exec-bit + symlink
# verification, not a bare `cp` exit code).
deliver_canonical_scripts_tree() {
  local src_root="$1" dest_root="$2" label="${3:-scripts/}"
  local src_path rel dest_path failures=0 files=0

  if [ ! -d "$src_root" ]; then
    # A MISSING SOURCE is a real content failure (nothing to deliver): fatal.
    echo "FATAL: canonical $label tree is missing: $src_root" >&2
    return 1
  fi

  # A ROOT-OWNED / otherwise-unwritable destination is an OWNERSHIP quirk (≈6 VPS
  # boxes carry $OC_ROOT/scripts owned root:root, so the node-user cp fails
  # "Permission denied"), NOT a content mismatch. Pre-fix this returned 1 and the
  # caller exited BEFORE the content/version-stamp write — the "optional/env step
  # aborts the updater before the stamp" bug class. It must instead: try to
  # self-heal the perms, and if it genuinely cannot write, DEGRADE with a LOUD,
  # ACTIONABLE chown instruction (return 2) so the run proceeds to the stamp.
  # A cp failure on a WRITABLE dest stays fatal (return 1) — that is a real
  # delivery failure, not an ownership quirk.
  local _owner_hint
  _owner_hint="$(id -un 2>/dev/null || printf '%s' "${USER:-node}")"
  _scripts_perms_degrade() {
    echo "WARN: canonical $label could not be written to: $dest_root" >&2
    echo "WARN: this is an OWNERSHIP quirk (destination not writable by $_owner_hint — likely owned root:root), NOT a content failure." >&2
    echo "WARN: the updater will PROCEED so an ownership quirk cannot block skills content + the version stamp; $label delivery is DEFERRED." >&2
    echo "WARN: ACTION REQUIRED on this box:  sudo chown -R $_owner_hint \"$dest_root\"   then re-run the updater to complete $label delivery." >&2
  }

  if ! mkdir -p "$dest_root" 2>/dev/null; then
    # Best-effort self-heal of the parent, then retry once.
    chmod u+rwx "$(dirname "$dest_root")" 2>/dev/null || true
    if ! mkdir -p "$dest_root" 2>/dev/null; then
      _scripts_perms_degrade
      return 2
    fi
  fi
  # -f: a single file owned by another user (e.g. a root-owned mc-route.sh left
  # by a root docker exec) cannot be opened for writing, but the writable dest
  # dir lets cp unlink and recreate it. Without -f that one file was a FATAL.
  if ! cp -Rpf "$src_root/." "$dest_root/" 2>/dev/null; then
    # Best-effort self-heal (only succeeds if we own the tree), then retry.
    chmod -R u+rwx "$dest_root" 2>/dev/null || true
    if ! cp -Rpf "$src_root/." "$dest_root/" 2>/dev/null; then
      if [ ! -w "$dest_root" ]; then
        _scripts_perms_degrade
        return 2
      fi
      echo "FATAL: recursive canonical $label delivery failed: $src_root -> $dest_root" >&2
      return 1
    fi
  fi

  # A successful cp exit alone is not a completeness receipt. Re-read every
  # canonical entry and prove structure, bytes/symlink targets, and executable
  # status at the destination before the updater can reach its success stamp.
  while IFS= read -r -d '' src_path; do
    rel="${src_path#"$src_root"/}"
    dest_path="$dest_root/$rel"
    if [ -L "$src_path" ]; then
      if [ ! -L "$dest_path" ] || [ "$(readlink "$src_path" 2>/dev/null || true)" != "$(readlink "$dest_path" 2>/dev/null || true)" ]; then
        echo "FATAL: $label delivery symlink mismatch: $rel" >&2
        failures=$((failures + 1))
      fi
    elif [ -d "$src_path" ]; then
      if [ ! -d "$dest_path" ]; then
        echo "FATAL: $label delivery directory missing: $rel" >&2
        failures=$((failures + 1))
      fi
    elif [ -f "$src_path" ]; then
      files=$((files + 1))
      if [ ! -f "$dest_path" ] || ! cmp -s "$src_path" "$dest_path"; then
        echo "FATAL: $label delivery file missing or changed: $rel" >&2
        failures=$((failures + 1))
      elif { [ -x "$src_path" ] && [ ! -x "$dest_path" ]; } \
        || { [ ! -x "$src_path" ] && [ -x "$dest_path" ]; }; then
        echo "FATAL: $label delivery executable-bit mismatch: $rel" >&2
        failures=$((failures + 1))
      fi
    else
      echo "FATAL: unsupported canonical $label entry type: $rel" >&2
      failures=$((failures + 1))
    fi
  done < <(find "$src_root" -mindepth 1 -print0)

  if [ "$failures" -ne 0 ]; then
    echo "FATAL: canonical $label delivery incomplete ($failures mismatch(es)); success stamp withheld" >&2
    return 1
  fi
  echo "  ✓ Full canonical $label tree delivered and verified ($files files; additive, local-only files retained)"
}
# <<< CANONICAL-SCRIPTS-DELIVERY-END
# >>> GHL-MCP-RETIREMENT-PRUNE-BEGIN
# W07 / GU-019 + GHL-101 (defect B2): mirror of install.sh's post-copy prune
# (:GHL-MCP-RETIREMENT-SCRIPTS). The GHL community MCP is RETIRED.
# deliver_canonical_scripts_tree and the platform copy above are ADDITIVE
# ("remove after, not exclude" — cp cannot delete a stale file), so every roll
# re-delivers the RESURRECTION surfaces that the retirement transaction just took
# off the box. This prunes those from the DESTINATION immediately after each
# delivery.
#
# RETAINED — the retirement tool and every dependency it sources or executes:
#   ghl-mcp-autostart.sh             --status / --retire (the transaction itself)
#   lib/ghl-mcp-paths.sh             sourced by the tool (hard dependency)
#   ghl-mcp-pin-digest.sh            executed by the tool's pin gate
# This updater deletes its source checkout ($TEMP_EXTRACT) at the end of the
# roll. Pruning these left the box with no `--retire` afterwards, which is
# exactly GHL-101 / B2. They are NOT resurrection surfaces: the tool refuses to
# start, and the library and digest primitive only compute paths and hashes.
#
# The pruned set is EXPLICIT, not a glob. A glob over ghl-mcp-*.sh cannot express
# "keep the retirement tool" without naming it in updater CODE, and a content
# test would make the prune depend on the very file it is pruning. A NEW
# resurrection surface must be added to _retired below (and to install.sh's
# _OC_GHL_MCP_RETIRED_SCRIPTS, which Step 14a scans from).
#
# Idempotent: already-absent files count as nothing, rc is always 0 — a prune
# can never fail the roll. One log line names what was removed.
# Do not re-add a caller for a retired service.
prune_retired_ghl_mcp_surfaces() {
  local scripts_root="$1" platform_root="$2" removed=0 _rel _names=""
  local _retired="ghl-mcp-probe.sh ghl-mcp-assert-runtime.sh ghl-mcp-check-pin-digest.sh ghl-mcp-vet-pin.sh qc-assert-ghl-mcp-supervised.sh"
  local _name
  for _name in $_retired; do
    _rel="$scripts_root/$_name"
    [ -e "$_rel" ] || [ -L "$_rel" ] || continue
    rm -f "$_rel" 2>/dev/null || true
    if [ -e "$_rel" ] || [ -L "$_rel" ]; then
      echo "  ⚠ retired box: could NOT remove re-delivered $_rel — check permissions." >&2
      continue
    fi
    removed=$((removed + 1))
    _names="$_names $_name"
  done
  for _rel in "$platform_root"/vps/36-ghl-mcp-setup-scripts/*ghl-mcp*.sh; do
    [ -e "$_rel" ] || [ -L "$_rel" ] || continue
    rm -f "$_rel" 2>/dev/null || true
    if [ -e "$_rel" ] || [ -L "$_rel" ]; then
      echo "  ⚠ retired box: could NOT remove re-delivered $_rel — check permissions." >&2
      continue
    fi
    removed=$((removed + 1))
    _names="$_names $_rel"
  done
  if [ "$removed" -gt 0 ]; then
    echo "  ✓ Community GHL MCP retired — pruned $removed resurrection file(s):$_names (retirement tool + path library + digest primitive RETAINED)"
  else
    echo "  ✓ Community GHL MCP retired — nothing to prune in $scripts_root (already absent; retirement tool retained)"
  fi
  return 0
}
# <<< GHL-MCP-RETIREMENT-PRUNE-END

# >>> GHL-MCP-RETIREMENT-GATE-BEGIN  (B3: same check on every path, once)
# ---- Helper: RETIRE skill 36's community GHL MCP (Tier 2) — GU-019/020/021 --
# OPERATOR DECISION: the community MCP is RETIRED. This function used to
# (re)start it and assert its runtime conformance on EVERY roll — the single
# strongest re-installation surface in the fleet. It now drives the ordered
# retirement transaction in ghl-mcp-autostart.sh --retire:
#
#   1 INVENTORY / 6 VERIFY / 7 RECEIPT   inside the tool (--status / --retire)
#   2 STAGE                              HERE, before anything is stopped:
#                                        the replacement surfaces must exist
#                                        (skill 44 CLI, skills 06 and 38, and
#                                        the OFFICIAL ghl-mcp registration).
#                                        Missing -> MIGRATION_FAILED and the
#                                        service is left running.
#   3,4,5                                archive, disable resurrection, stop
#                                        only the matched service.
#
# NON-FATAL to the roll (exactly as the old runtime assert was) but LOUD and
# LATCHED into the existing exit-2 "content current, infrastructure needs
# attention" contract. Idempotent: an already-retired box reports
# RETIRED_VERIFIED_OFF and changes nothing.
wire_ghl_mcp() {
  local SKILL_FOLDER="$1"
  [ "$SKILL_FOLDER" = "36-ghl-mcp-setup" ] || return 0

  # B3: EXACTLY ONCE per process. The content-current early exits call this
  # directly and then exit, and the full pass reaches it from the wiring loop;
  # those paths are mutually exclusive today. This latch makes that invariant
  # explicit so a future call site can never run the retirement transaction (or
  # its side effects) a second time in one roll.
  if [ "${_GHL_MCP_RETIREMENT_CHECKED:-0}" = "1" ]; then
    echo "    ✓ GHL MCP: retirement/convergence already checked in this run — skipping repeat"
    return 0
  fi
  _GHL_MCP_RETIREMENT_CHECKED=1

  # ponytail: R14 reap reads /tmp/ghl-mcp-autostart.log at end of main. The
  # VERIFIED_OFF branch below never rewrote it, so a stale MIGRATION_FAILED
  # from a prior roll survived and reap re-reported it (canary6 Mac line 563:
  # wire ✓ VERIFIED_OFF, reap ✗ stale replacement-incomplete). Truncate at
  # entry so reap can only report THIS run; every branch that decides state
  # writes its STATUS below. Upgrade path: reap reads GHL_MCP_RUNTIME_DETAIL.
  : > /tmp/ghl-mcp-autostart.log 2>/dev/null || true

  # Locate the DELIVERED retirement tool (same resolver order as before).
  local AUTOSTART="" _as_cand
  for _as_cand in \
      "${OC_PERSISTENT_SCRIPTS_DIR:-}/ghl-mcp-autostart.sh" \
      "$HOME/.openclaw/scripts/ghl-mcp-autostart.sh" \
      "/data/.openclaw/scripts/ghl-mcp-autostart.sh" \
      "$ONBOARDING_DIR/scripts/ghl-mcp-autostart.sh"; do
    case "$_as_cand" in "/ghl-mcp-autostart.sh"|"") continue ;; esac
    [ -f "$_as_cand" ] && { AUTOSTART="$_as_cand"; break; }
  done
  unset _as_cand
  if [ -z "$AUTOSTART" ]; then
    echo "    ⚠ GHL MCP: ghl-mcp-autostart.sh not found (delivered scripts dir or pulled bundle) — the community MCP was NOT retired on this box." >&2
    GHL_MCP_RUNTIME_FATAL="yes"
    GHL_MCP_RUNTIME_DETAIL="ghl-mcp-autostart.sh missing — cannot run the retirement transaction"
    return 0
  fi

  # --status is the retirement-aware assertion and the inventory.
  local _ST="" _RET_OUT="" _RET_RC=0 _VER_OUT="" _VER_RC=0
  _ST="$(bash "$AUTOSTART" --status 2>&1)" || true

  # _RET_KIND: "" = nothing to run; "retire" = the full transaction; "finalise"
  # = every surface is already off but an earlier run never wrote the
  # VERIFIED_OFF receipt (FR5, Monique Tucker roll 2026-12-06: the stale
  # MIGRATION_FAILED receipt kept every later roll at exit 2, and this function
  # used to skip --retire because --status already read off).
  local _RET_KIND="" _CALLERS=""
  case "$_ST" in
    *"=RETIRED_VERIFIED_OFF"*)
      echo "    ✓ GHL MCP: community MCP already RETIRED (VERIFIED_OFF) — nothing changed"
      printf '%s\n' "$_ST" > /tmp/ghl-mcp-autostart.log 2>/dev/null || true
      ;;
    *"=RETIRE_RECEIPT_PENDING"*)
      # Nothing is running, so no caller can lose Tier 2: stage 2 does not
      # apply. Finish the transaction so the receipt matches the box.
      echo "    GHL MCP: every community surface is already off, but an earlier retirement never finished — finishing it (archive -> verify -> receipt)"
      _RET_KIND="finalise"
      ;;
    *)
      # ── STAGE 2: replacement surfaces, BEFORE anything is stopped ────────
      local _MISSING="" _sd _have44=0 _have06=0 _have38=0
      for _sd in "$SKILLS_DIR"/44-*; do [ -d "$_sd" ] && _have44=1; done
      for _sd in "$SKILLS_DIR"/06-*; do [ -d "$_sd" ] && _have06=1; done
      for _sd in "$SKILLS_DIR"/38-*; do [ -d "$_sd" ] && _have38=1; done
      unset _sd
      [ "$_have44" = "1" ] || _MISSING="$_MISSING skill-44-convert-and-flow-cli"
      [ "$_have06" = "1" ] || _MISSING="$_MISSING skill-06-ghl-install-pages"
      [ "$_have38" = "1" ] || _MISSING="$_MISSING skill-38-conversational-ai"
      # The official GHL MCP (Tier 1) registration must survive retirement.
      # "ghl-community-mcp" does NOT contain the token "ghl-mcp", so this
      # check can never pass on the retired entry alone.
      # K4 (Dec 12 mac4): under a GIVEN pin the copy's config is the subject,
      # exactly like _registry_parity_ocjson -- `openclaw mcp list` reads the
      # LIVE registry, so evaluating it under a pin answered for the wrong
      # box (retirement blocked on a copy whose pin config HAS the
      # registration only because the live CLI lacked it, or vice versa).
      # So: pin present -> grep the pin config (redacted copy values still
      # pass: the check is the registration NAME token, not a secret value;
      # a redacted pin file that lost the mcpServers.ghl-mcp key itself
      # still fails closed, never a silent pass). Unpinned: unchanged --
      # CLI read first, file fallback, missing config fails closed.
      local _OCROOT_FOR_MCP=""
      if [ -n "$(_oc_bound_pin)" ]; then
        _OCROOT_FOR_MCP="$(_registry_parity_ocjson)"
        grep -q '"ghl-mcp"' "$_OCROOT_FOR_MCP" 2>/dev/null || \
          _MISSING="$_MISSING official-ghl-mcp-registration"
      else
        _OCROOT_FOR_MCP="${OC_PERSISTENT_CONFIG_DIR:-${OC_CONFIG:-$HOME/.openclaw}}"
        if command -v openclaw >/dev/null 2>&1; then
          openclaw mcp list 2>/dev/null | grep -q 'ghl-mcp' || \
            _MISSING="$_MISSING official-ghl-mcp-registration"
        elif [ -f "$_OCROOT_FOR_MCP/openclaw.json" ]; then
          grep -q '"ghl-mcp"' "$_OCROOT_FOR_MCP/openclaw.json" 2>/dev/null || \
            _MISSING="$_MISSING official-ghl-mcp-registration"
        else
          _MISSING="$_MISSING official-ghl-mcp-registration"
        fi
      fi
      unset _OCROOT_FOR_MCP

      if [ -n "$_MISSING" ]; then
        {
          echo ""
          echo "  ############################################################"
          echo "  ## GHL MCP RETIREMENT: MIGRATION_FAILED (replacement-incomplete)"
          echo "  ## Prerequisite(s) missing:$_MISSING"
          echo "  ## The community service was NOT stopped — a caller that still"
          echo "  ## needs Tier 2 must never be retired out from under it."
          echo "  ## FIX: deliver the missing surface(s), then re-run the updater."
          echo "  ############################################################"
          echo ""
        } >&2
        printf '%s\n' "STATUS: ghl-mcp-autostart=MIGRATION_FAILED (stage=replacement-incomplete missing=$_MISSING; service left untouched)" > /tmp/ghl-mcp-autostart.log 2>/dev/null || true
        GHL_MCP_RUNTIME_FATAL="yes"
        GHL_MCP_RUNTIME_DETAIL="retirement blocked: replacement-incomplete ($_MISSING)"
        return 0
      fi

      _CALLERS="skill-44-convert-and-flow-cli
skill-06-ghl-install-pages
skill-38-conversational-ai
official-ghl-mcp-registration"
      echo "    GHL MCP: retiring the community MCP (archive -> disable resurrection -> stop -> verify -> receipt)"
      _RET_KIND="retire"
      ;;
  esac

  if [ -n "$_RET_KIND" ]; then
      _RET_RC=0
      _RET_OUT="$(GHL_MCP_RECEIPT_TO_RELEASE="${ONBOARDING_VERSION:-unknown}" \
                  GHL_MCP_RECEIPT_CALLERS="$_CALLERS" \
                  bash "$AUTOSTART" --retire 2>&1)" || _RET_RC=$?
      printf '%s\n' "$_RET_OUT" >> "$LOG_FILE" 2>/dev/null || true
      printf '%s\n' "$_RET_OUT" > /tmp/ghl-mcp-autostart.log 2>/dev/null || true
      case "$_RET_OUT" in
        *"=RETIRED_VERIFIED_OFF"*)
          echo "    ✓ GHL MCP: community MCP RETIRED and VERIFIED_OFF (archive + receipt written)"
          ;;
        *)
          {
            echo ""
            echo "  ############################################################"
            echo "  ## GHL MCP RETIREMENT: MIGRATION_FAILED (rc=$_RET_RC)"
            echo "  ## The community MCP could NOT be proven retired on this box."
            echo "  ## Residual state is in the receipt under"
            echo "  ##   ${OC_PERSISTENT_CONFIG_DIR:-$HOME/.openclaw}/.retired/"
            printf '%s\n' "$_RET_OUT" | grep -E '^(STATUS:|  \[ghl-mcp-autostart\] MIGRATION_FAILED|  \[ghl-mcp-autostart\] residual)' | sed 's/^/  ##   /' || true
            echo "  ## FIX: read the migration-failed receipt, clear the named"
            echo "  ##      surface, then re-run: bash $AUTOSTART --retire"
            echo "  ############################################################"
            echo ""
          } >&2
          GHL_MCP_RUNTIME_FATAL="yes"
          GHL_MCP_RUNTIME_DETAIL="$(printf '%s\n' "$_RET_OUT" | grep -E '^(STATUS:|  \[ghl-mcp-autostart\] MIGRATION_FAILED)' | tr '\n' ' ' || true)"
          return 0
          ;;
      esac
  fi

  # RETIREMENT-AWARE ASSERTION. This replaces the old gate call, which
  # treated an absent service as FATAL and therefore could not tell
  # retirement from breakage. The shipped verifier now reports four states:
  #   0 RETIRED_OK       absence is a PASS
  #   1 STILL_RUNNING    a matched identity was FOUND (names it)
  #   2 NOT_APPLICABLE   fresh box, no history — a SKIP, never a failure
  #   3 MISCONFIGURED    nothing running, but the retirement state cannot be
  #                      verified (residual artifacts, bad MIGRATION_FAILED
  #                      receipt, unreadable archive, unreadable config)
  # Non-fatal to the roll, but latched into the exit-2 contract.
  local RUNTIME_ASSERT="" _rt_cand
  for _rt_cand in \
      "${OC_PERSISTENT_SCRIPTS_DIR:-}/ghl-mcp-assert-runtime.sh" \
      "$HOME/.openclaw/scripts/ghl-mcp-assert-runtime.sh" \
      "/data/.openclaw/scripts/ghl-mcp-assert-runtime.sh" \
      "$ONBOARDING_DIR/scripts/ghl-mcp-assert-runtime.sh"; do
    case "$_rt_cand" in "/ghl-mcp-assert-runtime.sh"|"") continue ;; esac
    [ -f "$_rt_cand" ] && { RUNTIME_ASSERT="$_rt_cand"; break; }
  done
  unset _rt_cand

  if [ -n "$RUNTIME_ASSERT" ]; then
    _VER_RC=0
    _VER_OUT="$(bash "$RUNTIME_ASSERT" --quiet 2>&1)" || _VER_RC=$?
    printf '%s\n' "$_VER_OUT" >> "$LOG_FILE" 2>/dev/null || true
    case "$_VER_RC" in
      0) echo "    ✓ GHL MCP runtime conformance: RETIRED_OK (every community surface provably absent)" ;;
      2) echo "    ✓ GHL MCP runtime conformance: NOT_APPLICABLE (fresh box: the community MCP was never installed)" ;;
      *)
        GHL_MCP_RUNTIME_FATAL="yes"
        GHL_MCP_RUNTIME_DETAIL="$(printf '%s\n' "$_VER_OUT" | grep -E '^\[ghl-mcp-runtime\] (FAIL|VERDICT)' | tr '\n' ' ' || true)"
        {
          echo ""
          echo "  ############################################################"
          echo "  ## GHL MCP RETIREMENT ASSERTION FAILED (verify rc=$_VER_RC)"
          echo "  ## The community MCP is still observable, or its retirement"
          echo "  ## state cannot be verified on this box. This run exits 2"
          echo "  ## (content current, infrastructure needs attention), never 0."
          printf '%s\n' "$_VER_OUT" | grep -E '^\[ghl-mcp-runtime\] (FAIL|VERDICT)' | sed 's/^/  ##   /' || true
          echo "  ## FIX: bash $AUTOSTART --retire   (idempotent; prints the residual surface)"
          echo "  ############################################################"
          echo ""
        } >&2
        ;;
    esac
  else
    # No verifier delivered (fresh box / minimal bundle): the retirement
    # tool's own read-only status is still a truthful assertion.
    _VER_RC=0
    _VER_OUT="$(bash "$AUTOSTART" --status 2>&1)" || _VER_RC=$?
    printf '%s\n' "$_VER_OUT" >> "$LOG_FILE" 2>/dev/null || true
    case "$_VER_OUT" in
      *"=RETIRED_VERIFIED_OFF"*)
        echo "    ✓ GHL MCP runtime conformance: RETIRED_VERIFIED_OFF (no live surface, none undetermined)" ;;
      *)
        GHL_MCP_RUNTIME_FATAL="yes"
        GHL_MCP_RUNTIME_DETAIL="$(printf '%s\n' "$_VER_OUT" | grep -E '^STATUS:' | tr '\n' ' ' || true)"
        {
          echo ""
          echo "  ############################################################"
          echo "  ## GHL MCP RETIREMENT ASSERTION FAILED (status rc=$_VER_RC)"
          echo "  ## The community MCP is still observable on this box — retirement"
          echo "  ## is not complete. This run exits 2 (content current,"
          echo "  ## infrastructure needs attention), never 0."
          printf '%s\n' "$_VER_OUT" | grep -E '^STATUS:' | sed 's/^/  ##   /' || true
          echo "  ## FIX: bash $AUTOSTART --retire   (idempotent; prints the residual surface)"
          echo "  ############################################################"
          echo ""
        } >&2
        ;;
    esac
  fi
}

# M5 marker sweep (rerun4 item 3): clear a needs_host_restart marker older
# than this run's start (debt from an earlier pass); keep and name a marker
# stamped during THIS run; never clear on doubt. Caller must have reached a
# proof-green point first: the full pass calls this only after the post
# registry-parity gate; _content_current_exit calls it on the clean-rerun
# path, where content currency (A3 digest match, no convergence triggers)
# is the equivalent "nothing owed" proof. ponytail: one shared sweep fn --
# the full pass previously inlined this block, so the content-current early
# exit (clean rerun4 scenario) bypassed it and the stale marker survived.
_m5_marker_sweep() {
  local _M5_MARKER="${OC_ROOT:-$HOME/.openclaw}/fleet-refresh/needs_host_restart"
  local _M5_RUN_START="${_OC_RUN_RECORD_STARTED_AT:-${STARTED:-}}"
  [ -f "$_M5_MARKER" ] && [ -n "$_M5_RUN_START" ] || return 0
  local _M5_STAMPED
  _M5_STAMPED="$(sed -n 's/^stamped=//p' "$_M5_MARKER" 2>/dev/null | head -1)"
  case "$_M5_STAMPED" in
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z)
      if [ "$_M5_STAMPED" \< "$_M5_RUN_START" ]; then
        rm -f "$_M5_MARKER" 2>/dev/null || true
        echo "  [needs-host-restart] cleared stale marker (stamped $_M5_STAMPED, before this run started $_M5_RUN_START); registry-parity post proof passed this run -- no restart owed"
      else
        echo "  [needs-host-restart] marker present and stamped this run ($_M5_STAMPED) -- a real pending host restart; left in place for the host"
      fi
      ;;
    "")
      # Legacy marker shape (self-update.sh stamps a bare reason line, no
      # stamped= field): fall back to file mtime vs this run's start. TZ=UTC
      # is load-bearing: BSD date -j otherwise reads the UTC stamp as local
      # time and inflates the epoch by the zone offset (+18000s on EST),
      # falsely clearing a marker written during this run.
      local _M5_START_EPOCH _M5_MARKER_EPOCH
      _M5_START_EPOCH="$(TZ=UTC date -j -f '%Y-%m-%dT%H:%M:%SZ' "$_M5_RUN_START" +%s 2>/dev/null || date -d "$_M5_RUN_START" +%s 2>/dev/null || echo 0)"
      _M5_MARKER_EPOCH="$(stat -c %Y "$_M5_MARKER" 2>/dev/null || stat -f %m "$_M5_MARKER" 2>/dev/null || echo 0)"
      case "$_M5_START_EPOCH" in ''|*[!0-9]*) _M5_START_EPOCH=0 ;; esac
      case "$_M5_MARKER_EPOCH" in ''|*[!0-9]*) _M5_MARKER_EPOCH=0 ;; esac
      if [ "$_M5_START_EPOCH" -gt 0 ] && [ "$_M5_MARKER_EPOCH" -lt "$_M5_START_EPOCH" ]; then
        rm -f "$_M5_MARKER" 2>/dev/null || true
        echo "  [needs-host-restart] cleared stale marker (mtime predates this run $_M5_RUN_START); registry-parity post proof passed this run -- no restart owed"
      elif [ "$_M5_START_EPOCH" -gt 0 ]; then
        echo "  [needs-host-restart] marker present from this run -- a real pending host restart; left in place for the host"
      else
        echo "  [needs-host-restart] marker present but run-start time unreadable ($_M5_RUN_START) -- left in place (never clear on doubt)"
      fi
      ;;
    *)
      echo "  [needs-host-restart] marker present with unparsable stamp '$_M5_STAMPED' -- left in place (never clear on doubt)"
      ;;
  esac
}

# B3: THE single content-current exit. BOTH early-exit paths in the content
# recheck (plain clean rerun, and the convergence fast path) and the normal
# full pass reach the SAME retirement/convergence check — wire_ghl_mcp, NOT a
# copy of it. It must run BEFORE the temp tree is removed: the delivered
# surfaces are pruned from the scripts dir, so the check resolves the tool
# from the pulled bundle ($ONBOARDING_DIR) as its last candidate.
# Exit 2 (loud, non-zero) when the check latches GHL_MCP_RUNTIME_FATAL.
# _oc_catchup_before_ghl_exit: the k7 catch-up block factored out so
# guards can extract it verbatim with its two probe/runner helpers.
# Same contract as its old inline body: catch-up ONLY, never a full
# convert; failure recorded loud, caller exit code untouched.
_oc_catchup_before_ghl_exit() {
  declare -F _oc_catchup_pending_with_retired_marker >/dev/null 2>&1 || return 0
  declare -F _oc_run_retired_catchup >/dev/null 2>&1 || return 0
  [ "${OC_CORE_COMPANY:-full}" != "off" ] || return 0
  local _ce_py="" _ce_cand
  for _ce_cand in \
    "${SKILLS_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${EXTRACTED_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${ONBOARDING_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py"; do
    [ -n "$_ce_cand" ] && [ -f "$_ce_cand" ] && { _ce_py="$_ce_cand"; break; }
  done
  [ -n "$_ce_py" ] || return 0
  if [ "$(OC_CONVERTER_PY="$_ce_py" _oc_catchup_pending_with_retired_marker)" = "yes" ]; then
    echo "  [core-company] retired-folder catch-up pending on the content-current path -- running --apply --phase catchup-retired before the GHL gate"
    _oc_run_retired_catchup "$_ce_py" || true
  fi
  return 0
}
_content_current_exit() {
  # k7 ORDER: pending retired-folder catch-up runs here, BEFORE
  # wire_ghl_mcp decides the exit code. The stamp-current fast path used
  # to exit (0, or 2 on a GHL fatal) without ever reaching
  # _c8_convert_before_gate_exit / the full-pass convert, so shaped
  # receipt-retired folders were never archived on exactly the boxes
  # that take this exit. Catch-up ONLY (never a full convert -- the full
  # pass owns re-converts; routing here is the single coherent mechanism,
  # NOT a new convergence probe: a probe would force a multi-minute full
  # sync for folder moves the catch-up phase does alone). Failure is
  # recorded loud (warn + _OC_CC_STATUS=failed) and never masks the GHL
  # verdict below: exit stays 2 iff GHL_MCP_RUNTIME_FATAL, else the
  # frontdoor verdict / 0 -- mirroring the full pass, where a failed
  # catch-up surfaces as a recorded warning, not an exit-code change.
  # ponytail: no _CC_CONVERT_FATAL latch on this path (there is no final
  # verdict to latch into -- this function IS the verdict); the warn +
  # receipt remain the record. Upgrade: latch exit 2 on catch-up failure
  # when a fleet driver starts reading the record for this path.
  if declare -F _oc_catchup_before_ghl_exit >/dev/null 2>&1; then
    _oc_catchup_before_ghl_exit || true
  fi
  # A roll with nothing new to install still moves backup folders out of the department tree.
  migrate_backups_out_of_departments || true
  # M5: a clean rerun must not leave a stale needs_host_restart marker behind
  # (rerun4 item 3) -- content currency here is the "nothing owed" proof the
  # full-pass sweep gates on registry-parity for.
  _m5_marker_sweep || true
  wire_ghl_mcp "36-ghl-mcp-setup"
  rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
  if [ "${GHL_MCP_RUNTIME_FATAL:-no}" = "yes" ]; then
    echo "  → [CONTENT RECHECK] skills content is current, but the GHL MCP retirement/convergence check FAILED — exiting 2, never 0." >&2
    exit 2
  fi
  if declare -F frontdoor_final_verdict >/dev/null 2>&1; then frontdoor_final_verdict || exit $?; fi
  exit 0
}
# <<< GHL-MCP-RETIREMENT-GATE-END
# ----------------------------------------------------------
# U006 — Co-locate the canonical presentation entry script + its guard
# into the materialized Presentations department scripts/ directory.
# ----------------------------------------------------------
colocate_presentation_entry() {
  if ! oc_resolve_workspace_announced "presentation entry co-location"; then
    echo "  [U006] presentation entry co-location SKIPPED (workspace not resolvable)" >&2
    return 0
  fi
  WORKSPACE_DIR="$OC_WS_RESOLVED"
  local dept_scripts="$WORKSPACE_DIR/departments/Presentations/scripts"
  if [ ! -d "$dept_scripts" ]; then
    echo "  [U006] presentation entry co-location SKIPPED (department not materialized at $dept_scripts)" >&2
    return 0
  fi
  local src_dir="$SKILLS_DIR/23-ai-workforce-blueprint/scripts"
  local copied=0
  for f in presentation-canonical-entry.sh; do
    if [ -f "$src_dir/$f" ]; then
      cp "$src_dir/$f" "$dept_scripts/$f" && chmod +x "$dept_scripts/$f" && copied=$((copied + 1))
    fi
  done
  # UPF002/U2: deck-build-guard.sh was retired in U025 (check lives in the entry script's GATE 0).
  if [ "$copied" -eq 1 ]; then
    echo "  [U006] co-located presentation-canonical-entry.sh -> $dept_scripts/"
  else
    echo "  [U006] presentation entry co-location partial (copied $copied of 1 files -> $dept_scripts/)" >&2
  fi
}
# <<< U006-COLOCATE-PRESENTATION-ENTRY-END

# ----------------------------------------------------------
# U001 — Dual Sunday cron mutex + legacy crontab retirement
#
# Two Sunday update mechanisms can fire at the same instant on
# Eastern-timezone boxes: the OpenClaw cron `weekly-onboarding-update`
# (0 3 * * 0 America/New_York) and a legacy Unix crontab entry
# (0 3 * * 0, system-local timezone). With no mutual exclusion, two
# concurrent update-skills.sh processes race. acquire_update_lock is
# the FIRST action in main(): a second concurrent invocation exits
# immediately with a distinct "LOCK HELD" result instead of running
# the update. retire_legacy_sunday_crontab removes the colliding
# crontab entry (with backup + owner notification) so both mechanisms
# cannot stay silently active.
# ----------------------------------------------------------
UPDATE_LOCK_PATH="${OPENCLAW_UPDATE_LEASE:-/tmp/openclaw-update.lock}"
UPDATE_LOCK_FD=""
UPDATE_LOCK_PID_FILE=""

# ── Shared installation lease (one box, ONE update owner) ────────────────────
# mac.MAC-1 / consistency.C1: every writer that can stop, rewrite or migrate
# this installation takes the SAME lease at the SAME path — this script,
# scripts/self-update.sh, scripts/oc-atomic-upgrade.sh, the weekly content
# update and the Saturday cron. The record carries pid + process start
# identity + run id, so a lease is live only while that EXACT process is alive.
# Liveness is decided by the RECORD: never by the file's mere existence, and
# never by its age (mac.MAC-13). scripts/box-update-lock.sh is the helper; a
# box that predates it takes the identical record shape inline, so a
# helper-present writer and this copy still see each other.
#
# NESTED writers run INSIDE the holder's process tree (self-update →
# weekly-full-update → fleet-refresh → update-skills → oc-atomic) and INHERIT
# the lease: they neither rewrite the record nor release it. Refusing them is
# the defect that closed PR #2612 — the box's own update chain refused itself.
_ulock_impl=""
_ulock_state=""          # "" | owned | inherited
_ulock_fd=""

# NOTE: every reader below ends `|| true` / `return 0` on purpose — this script
# runs under `set -euo pipefail`, and a plain `_p="$(_ulock_rpid)"` would abort
# the whole roll when the lease file is simply absent.
_ulock_start() { ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ *//;s/ *$//' || true; }
_ulock_ppid()  { ps -o ppid= -p "$1" 2>/dev/null | tr -d ' ' || true; }
_ulock_rpid() {
  if [ -d "$UPDATE_LOCK_PATH" ]; then
    head -1 "$UPDATE_LOCK_PATH/pid" 2>/dev/null || true
  else
    sed -n 's/^pid=\([0-9][0-9]*\).*/\1/p' "$UPDATE_LOCK_PATH" 2>/dev/null | head -1 || true
    true
  fi
  return 0
}
_ulock_rstart() { sed -n 's/^start=//p' "$UPDATE_LOCK_PATH" 2>/dev/null | head -1 || true; return 0; }

# 0 = the recorded owner is the same live process (pid alive AND start identity
# matches, so a recycled pid is NOT an owner).
_ulock_owner_live() {
  local _p _s
  if [ -d "$UPDATE_LOCK_PATH" ]; then
    # Legacy mkdir lease (pre-helper boxes): pid only — that format never
    # recorded a start identity. Never reclaimed by age.
    _p="$(_ulock_rpid)"
    [ -n "$_p" ] || return 1
    kill -0 "$_p" 2>/dev/null || return 1
    return 0
  fi
  [ -f "$UPDATE_LOCK_PATH" ] || return 1
  _p="$(_ulock_rpid)"; [ -n "$_p" ] || return 1
  kill -0 "$_p" 2>/dev/null || return 1
  _s="$(_ulock_rstart)"
  if [ -n "$_s" ]; then [ "$(_ulock_start "$_p")" = "$_s" ] || return 1; fi
  return 0
}

# 0 = this process is the holder or one of its DESCENDANTS.
# Only the shared RECORD (pid + start identity) can prove a process tree: a
# legacy mkdir lease carries no start identity, so it is never inherited. It is
# still honoured as a live foreign holder and still refused.
_ulock_in_owner_tree() {
  [ -d "$UPDATE_LOCK_PATH" ] && return 1
  _ulock_owner_live || return 1
  local _p _cur _n
  _p="$(_ulock_rpid)"; _cur="$$"; _n=0
  while [ -n "$_cur" ] && [ "$_cur" -gt 1 ] 2>/dev/null && [ "$_n" -lt 64 ]; do
    [ "$_cur" = "$_p" ] && return 0
    _cur="$(_ulock_ppid "$_cur")"
    _n=$((_n + 1))
  done
  return 1
}

_ulock_write_own() {  # run_id role install_path
  printf 'pid=%s\nstart=%s\nrun_id=%s\nrole=%s\ninstall_path=%s\nutc=%s\n' \
    "$$" "$(_ulock_start "$$")" "${1:-}" "${2:-}" "${3:-}" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$UPDATE_LOCK_PATH" 2>/dev/null
}

# Prefer the shared helper when the box has it (one implementation, one
# contract); the inline path below is the same contract for boxes without it.
_ulock_load_helper() {
  local _h _d
  _d="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd)"
  for _h in "$_d/box-update-lock.sh" \
            "${OPENCLAW_ROOT:-$HOME/.openclaw}/scripts/box-update-lock.sh" \
            "${OPENCLAW_ROOT:-$HOME/.openclaw}/fleet-refresh/onboarding/scripts/box-update-lock.sh"; do
    if [ -f "$_h" ]; then
      # shellcheck source=/dev/null
      . "$_h" || continue
      declare -F box_update_lock_acquire >/dev/null 2>&1 && return 0
    fi
  done
  return 1
}

# Acquire the global update lock; MUST be the first call in main().
# Returns 0 with the lock held (owned or inherited); exits 1 on a live foreign
# holder (distinct "LOCK HELD" message, never a double-execute) or a fatal path.
acquire_update_lock() {
  _ulock_impl="inline"
  if _ulock_load_helper; then _ulock_impl="helper"; fi

  # A nested writer already holds the lease through its ancestor.
  if _ulock_in_owner_tree; then
    _ulock_state="inherited"
    # Export the helper's own identity keys as well: a DESCENDANT of ours may
    # take the helper path, and the helper proves inheritance from these.
    BFX_LOCK_RUN_ID="$(sed -n 's/^run_id=//p' "$UPDATE_LOCK_PATH" 2>/dev/null | head -1 || true)"
    BFX_LOCK_OWNER_PID="$(_ulock_rpid)"
    export BFX_LOCK_RUN_ID BFX_LOCK_OWNER_PID
    echo "  [lock] inherited $UPDATE_LOCK_PATH from pid $(_ulock_rpid) (nested writer in the holder's process tree)"
    return 0
  fi

  # A non-regular object at the lease path is a crashed run, never a lease.
  if [ -e "$UPDATE_LOCK_PATH" ] && [ ! -f "$UPDATE_LOCK_PATH" ]; then
    if _ulock_owner_live; then
      echo "LOCK HELD: another update-skills.sh instance is already running (pid $(_ulock_rpid), lock: $UPDATE_LOCK_PATH)" >&2
      exit 1
    fi
    rm -rf "$UPDATE_LOCK_PATH" 2>/dev/null || {
      echo "FATAL: cannot create lock at $UPDATE_LOCK_PATH (cannot clear a crashed lease — path/permission error)" >&2; exit 1; }
  fi

  if [ "$_ulock_impl" = helper ]; then
    box_update_lock_acquire "$UPDATE_LOCK_PATH" "${OC_LEASE_RUN_ID:-update-skills-$$}" \
      "update-skills" "${OC_ROOT:-$HOME/.openclaw}"
    case "$?" in
      0) _ulock_state="owned"
         echo "  [lock] acquired $UPDATE_LOCK_PATH (shared lease, run ${OC_LEASE_RUN_ID:-update-skills-$$})"
         return 0 ;;
      3) echo "LOCK HELD: another updater holds $UPDATE_LOCK_PATH — no retry, no second writer" >&2
         exit 1 ;;
      *) echo "FATAL: cannot acquire the shared lease at $UPDATE_LOCK_PATH" >&2; exit 1 ;;
    esac
  fi

  # flock(1) is an extra guard, never the authority: the record is re-read
  # under it, so an inline/hookless writer is still honoured.
  if command -v flock >/dev/null 2>&1; then
    UPDATE_LOCK_FD=9
    exec 9<>"$UPDATE_LOCK_PATH" 2>/dev/null || {
      UPDATE_LOCK_FD=""
      echo "FATAL: cannot open lock file $UPDATE_LOCK_PATH" >&2
      exit 1
    }
    if ! flock -n "$UPDATE_LOCK_FD" 2>/dev/null; then
      flock -u "$UPDATE_LOCK_FD" 2>/dev/null || true
      exec 9>&- 2>/dev/null || true
      UPDATE_LOCK_FD=""
      echo "LOCK HELD: another update-skills.sh instance is already running (lock: $UPDATE_LOCK_PATH)" >&2
      exit 1
    fi
    if _ulock_owner_live; then
      flock -u "$UPDATE_LOCK_FD" 2>/dev/null || true
      exec 9>&- 2>/dev/null || true
      UPDATE_LOCK_FD=""
      echo "LOCK HELD: another updater owns $UPDATE_LOCK_PATH (pid $(_ulock_rpid)) — no second writer" >&2
      exit 1
    fi
    _ulock_write_own "${OC_LEASE_RUN_ID:-update-skills-$$}" "update-skills" "${OC_ROOT:-$HOME/.openclaw}" || {
      echo "FATAL: cannot write the lease record at $UPDATE_LOCK_PATH" >&2; exit 1; }
    _ulock_state="owned"
    echo "  [lock] acquired $UPDATE_LOCK_PATH (flock + record, pid $$)"
    return 0
  fi

  # Portable fallback: atomic exclusive create, same record shape.
  if _ulock_owner_live; then
    echo "LOCK HELD: another updater owns $UPDATE_LOCK_PATH (pid $(_ulock_rpid)) — no second writer" >&2
    exit 1
  fi
  if [ -e "$UPDATE_LOCK_PATH" ]; then
    rm -f "$UPDATE_LOCK_PATH" 2>/dev/null || {
      echo "FATAL: cannot create lock at $UPDATE_LOCK_PATH (cannot clear a dead owner's lease — path/permission error)" >&2; exit 1; }
  fi
  if ( set -o noclobber; : > "$UPDATE_LOCK_PATH" ) 2>/dev/null; then
    _ulock_write_own "${OC_LEASE_RUN_ID:-update-skills-$$}" "update-skills" "${OC_ROOT:-$HOME/.openclaw}" || {
      echo "FATAL: cannot write the lease record at $UPDATE_LOCK_PATH" >&2; exit 1; }
    _ulock_state="owned"
    echo "  [lock] acquired $UPDATE_LOCK_PATH (exclusive create, pid $$)"
    return 0
  fi
  echo "LOCK HELD: another update-skills.sh instance won the race for $UPDATE_LOCK_PATH" >&2
  exit 1
}

# Release the update lock on exit (wired via trap in main). Only the OWNER
# releases: an inherited lease belongs to the ancestor.
release_update_lock() {
  if [ "$_ulock_state" = "owned" ]; then
    if [ "$_ulock_impl" = "helper" ]; then
      box_update_lock_release
    elif _ulock_owner_live && [ "$(_ulock_rpid)" = "$$" ]; then
      rm -rf "$UPDATE_LOCK_PATH" 2>/dev/null || true
    fi
  fi
  if [ -n "$UPDATE_LOCK_FD" ]; then
    flock -u "$UPDATE_LOCK_FD" 2>/dev/null || true
    exec 9>&- 2>/dev/null || true
    UPDATE_LOCK_FD=""
  fi
  _ulock_state=""
  return 0
}

# main()'s EXIT trap. The box-state hook runs GUARDED, so nothing inside it
# can abort the trap under set -e and skip the lock release; the lock is then
# ALWAYS released; and the script exits with the status it was already
# exiting with, never the hook's.
oc_update_exit_trap() {
  local _rc=$?
  oc_skill_box_state_on_exit || true
  oc_run_record_write finished "$_rc" || true
  release_update_lock || true
  exit "$_rc"
}

# A signal-stopped run must exit with the conventional 128+N code so the EXIT
# trap above records the true status ($? after a signal is the last command's).
oc_install_signal_traps() {
  trap 'exit 143' TERM
  trap 'exit 129' HUP
  trap 'exit 130' INT
}

# ONB-RUNRECORD: a true end-of-run record, additive and independent of the
# .onboarding-version stamp (which can be written mid-run). State "running" is
# written once the skills directory is known; the EXIT trap replaces it with
# state "finished" and the real exit code (0, 2, 75 or other). A run killed
# without an EXIT trap (SIGKILL, power loss) leaves state "running" behind, so
# a reader can tell "did not finish" from "finished". Never fails the run.
#=== BEGIN ONB-RUNRECORD ===
_OC_RUN_RECORD_STARTED_AT=""
_OC_RUN_RECORD_ARMED=""
# CORE-10 / WS2: the conversion's last-line STATUS= word and its live/expected
# counts, kept only for the end-of-run record. Empty = the conversion never
# reported one, which the record states as "not-run", never as a pass.
_OC_CC_STATUS=""
_OC_CC_LIVE=""
_OC_CC_EXPECTED=""
# WS20-a / A20: the one reorganisation sentence the converter printed on the run
# that just ended `consolidated`. Empty on every other run. Carried into the
# update's own completion note (see _TG_HEADLINE) and printed in the terminal.
_OC_CC_CLIENT_NOTE=""
oc_run_record_path() {
  [ -n "${SKILLS_DIR:-}" ] || return 1
  printf '%s/.onboarding-last-run.json' "$SKILLS_DIR"
}
# WS2: every "the roll continues" warning becomes one line in the run record,
# so a refused departments tree or a refused conversion is never hidden behind
# exit 0. Appends step<TAB>word<TAB>detail; never prints a value; never fails.
oc_run_warn() {
  # $1 = step (departments | core-company) ; $2 = status word ; $3 = detail
  local _d
  _d="${OC_CONFIG:-$HOME/.openclaw}/logs"
  mkdir -p "$_d" 2>/dev/null || return 0
  printf '%s\t%s\t%s\n' "${1:-}" "${2:-}" \
    "$(printf '%s' "${3:-}" | tr '\n\r\t' '   ' | cut -c1-400)" \
    >> "$_d/.update-warnings-$$" 2>/dev/null || true
  return 0
}
oc_run_record_write() {
  # $1 = running | finished ; $2 = exit code (finished only)
  local _state="$1" _rc="${2:-}" _path _tmp
  _path="$(oc_run_record_path)" || return 0
  [ -d "$SKILLS_DIR" ] || return 0
  if [ "$_state" = "finished" ] && [ -z "$_OC_RUN_RECORD_ARMED" ]; then return 0; fi
  command -v python3 >/dev/null 2>&1 || return 0
  _tmp="${_path}.tmp.$$"
  OC_RR_STATE="$_state" OC_RR_RC="$_rc" OC_RR_STARTED="$_OC_RUN_RECORD_STARTED_AT" \
  OC_RR_PIN="${RELEASE_REF:-}" OC_RR_VERSION="${ONBOARDING_VERSION:-}" OC_RR_PID="$$" \
  OC_RR_WARN_FILE="${OC_CONFIG:-$HOME/.openclaw}/logs/.update-warnings-$$" \
  OC_RR_STEP_FILE="${OC_CONFIG:-$HOME/.openclaw}/logs/.dec8-steps-$$" \
  OC_RR_CC_STATUS="$_OC_CC_STATUS" OC_RR_CC_LIVE="$_OC_CC_LIVE" \
  OC_RR_CC_EXPECTED="$_OC_CC_EXPECTED" \
  python3 -I -c 'import json,os,sys,datetime
e=os.environ
now=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
rc=e.get("OC_RR_RC","")
def lines(path, n):
  out=[]
  try:
    with open(path,encoding="utf-8",errors="replace") as fh:
      for line in fh:
        line=line.rstrip("\n")
        if not line: continue
        p=line.split("\t",n-1)
        p+=[""]*(n-len(p))
        out.append(p)
  except OSError:
    pass
  return out
w=[{"step":p[0],"word":p[1],"detail":p[2]} for p in lines(e.get("OC_RR_WARN_FILE",""),3)]
steps=lines(e.get("OC_RR_STEP_FILE",""),4)
def num(v):
  try: return int(v)
  except (TypeError,ValueError): return None
d={"state":e["OC_RR_STATE"],"pinned_sha":e.get("OC_RR_PIN",""),"version":e.get("OC_RR_VERSION",""),
 "pid":int(e["OC_RR_PID"]),"started_at":e.get("OC_RR_STARTED",""),
 "finished_at":now if e["OC_RR_STATE"]=="finished" else None,
 "exit_code":int(rc) if rc!="" else None,
 "warnings":w,
 "stepOrder":[p[1] for p in steps],
 "stepRanks":[int(p[0]) if p[0].isdigit() else 0 for p in steps],
 "steps":{p[1]:p[2] for p in steps},
 "coreCompany":{"status":e.get("OC_RR_CC_STATUS") or "not-run",
  "live":num(e.get("OC_RR_CC_LIVE")),"expected":num(e.get("OC_RR_CC_EXPECTED"))}}
json.dump(d,open(sys.argv[1],"w"),indent=2)' "$_tmp" 2>/dev/null \
    && { mv -f "$_tmp" "$_path" 2>/dev/null || rm -f "$_tmp" 2>/dev/null; } \
    || rm -f "$_tmp" 2>/dev/null || true
  if [ "$_state" = "finished" ]; then
    rm -f "${OC_CONFIG:-$HOME/.openclaw}/logs/.update-warnings-$$" 2>/dev/null || true
  fi
  if [ "$_state" = "finished" ]; then
    rm -f "${OC_CONFIG:-$HOME/.openclaw}/logs/.dec8-steps-$$" 2>/dev/null || true
  fi
  return 0
}
#=== END ONB-RUNRECORD ===

#=== BEGIN DEC8-UPDATE-ORDER-V1 (WS20) ===
# The update runs every new step, in one fixed order, each step CHECK FIRST,
# apply only when there is work, ONE status word into the end-of-run record, and
# it NEVER stops the roll. A step whose script is not yet on this box is one
# warning naming the missing step ("WS2 contract": run it when it exists,
# otherwise record the gap and continue) -- this is what lets WS20 land before
# its dependencies without pretending they ran.
#
# Order (spec WS20): 1 limit | 2 departments | 3 sop-files | 4 shared-files |
# 5 command-center | 6 core-company | 7 core-files | 8 personas |
# 9 embeddings | 10 count-check. Steps 1, 4, 5 and 8 already exist in main()'s
# own flow at their natural places; this block records their names in the same
# order log and runs the parts WS20 adds (WS20-a..f).
_OC_DEC8_STEP_FILE="${OC_CONFIG:-$HOME/.openclaw}/logs/.dec8-steps-$$"
_OC_DEC8_CC_SENTINEL=".core-company-client-notice.sent"
oc_dec8_order_num() {
  # The ten-step order (spec WS20). Numbering is by NAME, so the record states
  # the order even where main() physically runs a step in another section.
  case "${1:-}" in
    agent-limit) echo 1 ;; departments) echo 2 ;; sop-files) echo 3 ;;
    shared-files) echo 4 ;; command-center) echo 5 ;; core-company) echo 6 ;;
    core-files) echo 7 ;; personas|personas-stamp) echo 8 ;;
    embeddings) echo 9 ;; count-check) echo 10 ;; *) echo 0 ;;
  esac
}
oc_dec8_step() {
  # $1 = step name ; $2 = word ; $3 = detail. Records "N<TAB>name<TAB>word",
  # appended in call order; a word that is not ok/already/done also becomes one
  # run-record warning. Never stops the roll.
  local _d _n
  _d="${OC_CONFIG:-$HOME/.openclaw}/logs"
  _n="$(oc_dec8_order_num "${1:-}")"
  mkdir -p "$_d" 2>/dev/null || return 0
  printf '%s\t%s\t%s\t%s\n' "$_n" "${1:-}" "${2:-}" \
    "$(printf '%s' "${3:-}" | tr '\n\r\t' '   ' | cut -c1-400)" \
    >> "$_OC_DEC8_STEP_FILE" 2>/dev/null || true
  case "${2:-}" in
    ok|already|done|skipped-no-tree|retired-ok|retired-quarantined) : ;;
    *) oc_run_warn "${1:-}" "${2:-}" "${3:-}" ;;
  esac
  return 0
}
oc_dec8_gateway_up() {
  # 0 = the gateway answered, 1 = it did not (or could not be asked). A step
  # that WRITES box state never runs while the gateway is stopped: its check is
  # recorded as "gateway-stopped" and the roll continues.
  command -v openclaw >/dev/null 2>&1 || return 1
  openclaw gateway call health >/dev/null 2>&1 || return 1
  return 0
}
oc_dec8_guard() {
  # WS2 contract fallback: 0 when the helper exists AND is callable, 1 otherwise.
  # A missing helper is the step's own "did not run" -- recorded once, never hidden.
  local _fn="$1"
  declare -F "$_fn" >/dev/null 2>&1
}
oc_dec8_script() {
  # $1 = path relative to the skill tree ; prints the first existing copy
  local _rel="$1" _c
  for _c in "${SKILLS_DIR:-}/${_rel}" "${EXTRACTED_DIR:-}/${_rel}" "${ONBOARDING_DIR:-}/${_rel}"; do
    [ -n "$_c" ] && [ -f "$_c" ] && { printf '%s' "$_c"; return 0; }
  done
  return 1
}
oc_dec8_departments_trees() {
  # Prints "<tree>\t<source>" per tree exactly as the migration resolves them.
  local _py
  _py="$(oc_dec8_script 23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py)" || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  python3 "$_py" --resolve 2>/dev/null
}

# -- step 3: procedure files (sop_files_home.py, WS12) -----------------------
oc_dec8_sop_files_step() {
  local _py _tree _rc _out _moved=0 _unknown=0 _trees
  _py="$(oc_dec8_script 23-ai-workforce-blueprint/scripts/sop_files_home.py)" || {
    oc_dec8_step sop-files missing "sop_files_home.py not on this box (WS12 not merged yet); nothing moved"
    return 0
  }
  if ! oc_dec8_gateway_up; then
    oc_dec8_step sop-files gateway-stopped "gateway not answering; no file moved"
    return 0
  fi
  _trees="$(oc_dec8_departments_trees)" || _trees=""
  if [ -z "$_trees" ]; then
    oc_dec8_step sop-files skipped-no-tree "no departments tree resolved"
    return 0
  fi
  while IFS=$'\t' read -r _tree _src; do
    [ -n "$_tree" ] && [ -d "$_tree" ] || continue
    _rc=0
    _out="$(python3 "$_py" --check --departments "$_tree" 2>&1)" || _rc=$?
    if [ "$_rc" -eq 0 ]; then
      oc_dec8_step sop-files already "$_tree"
      continue
    fi
    if [ "$_rc" -ne 1 ]; then
      # A refusal (exit 2) or usage error: record it and run the next tree.
      oc_dec8_step sop-files refused "check rc=$_rc $_tree"
      continue
    fi
    # exit 1 = stragglers pending; a straggler with no decidable home is left
    # alone and stays in the warning, never guessed.
    _rc=0
    _out="$(python3 "$_py" --apply --departments "$_tree" 2>&1)" || _rc=$?
    printf '%s\n' "$_out" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
    if [ "$_rc" -eq 0 ]; then
      oc_dec8_step sop-files ok "moved on $_tree"
    elif [ "$_rc" -eq 1 ]; then
      oc_dec8_step sop-files unknown-home "$(printf '%s\n' "$_out" | grep -m1 '^SOP-FILES:' || echo 'unknown_home>0') $_tree"
    else
      oc_dec8_step sop-files refused "apply rc=$_rc $_tree (every move of this run put back)"
    fi
  done <<< "$_trees"
  return 0
}

# -- step 6: conversion + WS20-a (the client hears once) ---------------------
oc_dec8_core_company_step() {
  local _py _rc=0 _out _word _live _expected _st
  _py="$(oc_dec8_script 23-ai-workforce-blueprint/scripts/core-company-convert.py)"
  if [ -z "$_py" ]; then
    oc_dec8_step core-company missing "core-company-convert.py not on this box"
    return 0
  fi
  command -v python3 >/dev/null 2>&1 || { oc_dec8_step core-company missing "no python3"; return 0; }
  # Fable F2: converted marker + completed receipt = consolidation done;
  # skip before the gateway probe and the plan run alike (zero writes).
  # R1 retention exception: a due agents-retired sweep (>48h stamps) must
  # still run, so the skip yields and the plan/apply below reaches the
  # converter, whose --apply retention sweep deletes. Quick scan only.
  # R1 catch-up exception (k6): receipt-retired shaped folders still in
  # agents/ are pending too -- probe (converter's own pending list) must
  # yield the same way, or the catch-up below never runs.
  # k7 RECEIPT-GATE: same dead zone as oc_convert_core_company -- a
  # completed=false receipt beside a retired marker must still yield
  # (catch-up needs no completed flag).
  local _d8_catchup_due="no" _d8_marker_due="no"
  if declare -F _oc_retired_catchup_due >/dev/null 2>&1; then
    _d8_catchup_due="$(OC_CONVERTER_PY="$_py" _oc_retired_catchup_due)"
  fi
  if [ "$_d8_catchup_due" != "yes" ] \
     && declare -F _oc_catchup_pending_with_retired_marker >/dev/null 2>&1; then
    _d8_marker_due="$(OC_CONVERTER_PY="$_py" _oc_catchup_pending_with_retired_marker)"
    [ "$_d8_marker_due" = "yes" ] && _d8_catchup_due="yes"
  fi
  if declare -F _oc_already_converted >/dev/null 2>&1 \
     && [ "$(_oc_already_converted)" = "yes" ] \
     && { ! declare -F _oc_retired_sweep_due >/dev/null 2>&1 \
          || [ "$(_oc_retired_sweep_due)" != "yes" ]; } \
     && [ "$_d8_catchup_due" != "yes" ]; then
    _OC_CC_STATUS="consolidated"
    oc_dec8_step core-company consolidated "already converted (marker core-v1/retired + receipt completed); skipped"
    oc_dec8_core_company_notice_once
    return 0
  fi
  # k7: catch-up-due boxes (incl. the completed=false dead zone) run ONLY
  # --phase catchup-retired here -- never the plan/convert below. This
  # deletes the dead seam where the apply site only knew add|retire|
  # convert and relied on the plan reading "work" to reach a catch-up
  # that site could not name. Routing through _oc_run_retired_catchup
  # (the one runner _content_current_exit + oc_convert_core_company
  # share) keeps one catch-up implementation. Gateway probe still
  # applies: do_catchup_retired scrubs gateway-view backups + journal,
  # so a stopped gateway defers exactly like the convert path. (do_
  # catchup_retired itself needs no completed flag / gateway answer --
  # the probe above is read-only either way.)
  if [ "$_d8_catchup_due" = "yes" ]; then
    if ! oc_dec8_gateway_up; then
      oc_dec8_step core-company gateway-stopped "gateway not answering; catch-up deferred, nothing changed"
      return 0
    fi
    if declare -F _oc_run_retired_catchup >/dev/null 2>&1; then
      _oc_run_retired_catchup "$_py" || true
    else
      _rc=0
      _out="$(python3 "$_py" --apply --phase catchup-retired 2>&1)" || _rc=$?
      _word="$(_oc_cc_field "$_out" word)"
      [ -n "$_word" ] || _word="failed"
      [ "$_word" = "consolidated" ] && [ "$_rc" -eq 0 ] || _word="failed"
      _OC_CC_STATUS="$_word"
    fi
    oc_dec8_step core-company "${_OC_CC_STATUS:-failed}" "catchup-retired (receipt-retired shaped folders pending; completed flag not required)"
    [ "${_OC_CC_STATUS:-}" = "consolidated" ] && oc_dec8_core_company_notice_once
    return 0
  fi
  if ! oc_dec8_gateway_up; then
    oc_dec8_step core-company gateway-stopped "gateway not answering; nothing changed"
    return 0
  fi
  # The converter on main accepts no --check flag: no flag is the plan.
  _out="$(python3 "$_py" 2>&1)" || _rc=$?
  _word="$(printf '%s\n' "$_out" | sed -n 's/.*STATUS=\([a-z-]*\).*/\1/p' | tail -1)"
  if [ -z "$_word" ]; then
    # WS2 not merged: the tool prints no STATUS= line yet. NEVER infer from the
    # exit code (main's plan always exits 0, even with work pending -- that
    # would be a false green). Ask the tool's own status JSON instead.
    _st="$(python3 "$_py" --status --json 2>/dev/null || true)"
    _word="$(printf '%s' "$_st" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print("unknown"); raise SystemExit(0)
if d.get("marker")=="core-v1" and d.get("phase")=="retired":
    print("consolidated")
elif d.get("marker") is None and not (d.get("would_add") or []):
    print("not-applicable")
else:
    print("work")' 2>/dev/null || echo unknown)"
    _live="$(printf '%s' "$_st" | python3 -I -c 'import json,sys
try: print(json.load(sys.stdin).get("live_agents") or "")
except Exception: print("")' 2>/dev/null || true)"
    [ -n "$_live" ] && _OC_CC_LIVE="$_live"
  fi
  _live="$(printf '%s\n' "$_out" | sed -n 's/.*live=\([0-9]*\).*/\1/p' | tail -1)"
  _expected="$(printf '%s\n' "$_out" | sed -n 's/.*expected=\([0-9]*\).*/\1/p' | tail -1)"
  [ -n "$_live" ] && _OC_CC_LIVE="$_live"
  [ -n "$_expected" ] && _OC_CC_EXPECTED="$_expected"
  case "$_word" in
    consolidated|not-applicable)
      _OC_CC_STATUS="$_word"
      oc_dec8_step core-company "$_word" "check said $_word (rc=$_rc)"
      oc_dec8_core_company_notice_once
      return 0 ;;
    work) : ;;
    refused|retire-pending|failed)
      _OC_CC_STATUS="$_word"
      oc_dec8_step core-company "$_word" "check rc=$_rc: $(printf '%s\n' "$_out" | tail -1)"
      return 0 ;;
    *)  _OC_CC_STATUS="failed"
      oc_dec8_step core-company failed "unknown word '$_word' rc=$_rc"
      return 0 ;;
  esac
  # BC1: the proof before-state, taken BEFORE --apply (see
  # _oc_proof_snapshot_before_convert). A snapshot failure blocks this
  # convert and names itself in the record; the roll never stops.
  if declare -F _oc_proof_snapshot_before_convert >/dev/null 2>&1; then
    if ! _oc_proof_snapshot_before_convert; then
      _OC_CC_STATUS="proof-snapshot-failed"
      oc_dec8_step core-company proof-snapshot-failed "consolidation-proof snapshot before convert failed; convert NOT applied (verify would stay UNREAD)"
      return 0
    fi
  fi
  # work: apply the single phase. main's converter takes --apply --phase add|retire;
  # the 3.0 contract's `convert` is used when the box's copy accepts it.
  # (k7: catchup-retired is handled by the dedicated branch above, before
  # the plan -- this seam keeps only convert/add|retire.)
  _rc=0
  if python3 "$_py" --help 2>/dev/null | grep -q -- '--phase {add,retire,convert}'; then
    _out="$(python3 "$_py" --apply --phase convert 2>&1)" || _rc=$?
  else
    _out="$(python3 "$_py" --apply --phase add 2>&1)" || _rc=$?
    if [ "$_rc" -eq 0 ]; then
      local _out2 _rc2=0
      _out2="$(python3 "$_py" --apply --phase retire 2>&1)" || _rc2=$?
      _out="$_out
$_out2"; [ "$_rc2" -ne 0 ] && _rc="$_rc2"
    fi
  fi
  printf '%s\n' "$_out" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  _word="$(printf '%s\n' "$_out" | sed -n 's/.*STATUS=\([a-z-]*\).*/\1/p' | tail -1)"
  if [ -z "$_word" ]; then
    # No STATUS= (WS2 not merged). If the apply failed, that is failed. If it
    # succeeded, ask the tool's own status -- never assume consolidated.
    if [ "$_rc" -ne 0 ]; then
      _word=failed
    else
      _st="$(python3 "$_py" --status --json 2>/dev/null || true)"
      _word="$(printf '%s' "$_st" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print("unknown"); raise SystemExit(0)
print("consolidated" if (d.get("marker")=="core-v1" and d.get("phase")=="retired") else "retire-pending")' 2>/dev/null || echo unknown)"
    fi
  fi
  _OC_CC_STATUS="$_word"
  _live="$(printf '%s\n' "$_out" | sed -n 's/.*live=\([0-9]*\).*/\1/p' | tail -1)"
  _expected="$(printf '%s\n' "$_out" | sed -n 's/.*expected=\([0-9]*\).*/\1/p' | tail -1)"
  [ -n "$_live" ] && _OC_CC_LIVE="$_live"
  [ -n "$_expected" ] && _OC_CC_EXPECTED="$_expected"
  oc_dec8_step core-company "$_word" "apply rc=$_rc"
  [ "$_word" = "consolidated" ] && oc_dec8_core_company_notice_once
  return 0
}
oc_dec8_record_cc_from_call() {
  # Step 6 record after the single `oc_convert_core_company convert` call: the
  # converter already wrote its own warning for any non-success word, so this
  # only appends the order-log line (no second warning) and, on a success
  # word, carries the one-time client sentence. Empty word = never ran.
  local _w="${_OC_CC_STATUS:-not-run}" _d
  _d="${OC_CONFIG:-$HOME/.openclaw}/logs"
  mkdir -p "$_d" 2>/dev/null || return 0
  # QC2 fix: the converter already warns on refusal/failure; surface the
  # remaining non-success words here so the record never hides them.
  case "$_w" in
    consolidated|not-applicable|added|retired|work|not-run) : ;;
    *) oc_run_warn core-company "$_w" "single convert call (live=${_OC_CC_LIVE:-?} expected=${_OC_CC_EXPECTED:-?})" ;;
  esac
  case "$_w" in
    consolidated) oc_dec8_core_company_notice_once ;;
  esac
  printf '%s\t%s\t%s\t%s\n' "$(oc_dec8_order_num core-company)" core-company "$_w" \
    "single convert call (live=${_OC_CC_LIVE:-?} expected=${_OC_CC_EXPECTED:-?})" \
    >> "$_OC_DEC8_STEP_FILE" 2>/dev/null || true
  return 0
}
oc_dec8_core_company_notice_once() {
  # WS20-a: exactly one sentence, on the FIRST converting run, never twice.
  # The marker lives in the converter's own receipt (next to completed/phase)
  # and in $OC_CONFIG/logs as a fallback when the receipt cannot be written.
  local _receipt
  _receipt="${OC_WORKSPACE_DEFAULT:-$HOME/.openclaw/workspace}/.core-company-convert.receipt.json"
  local _state="${OC_CONFIG:-$HOME/.openclaw}/logs/$_OC_DEC8_CC_SENTINEL"
  # QC2 fix: the record already carries core-company=consolidated; do not add
  # a second confusing warning for a missing receipt. The sentence is simply
  # not carried this run and the next run retries.
  [ -f "$_receipt" ] || return 0
  if [ -f "$_state" ]; then return 0; fi
  command -v python3 >/dev/null 2>&1 || return 0
  local _first
  _first="$(_receipt="$_receipt" python3 -I -c 'import json,os,sys
try:
    d=json.load(open(os.environ["_receipt"]))
except Exception:
    sys.exit(1)
print("yes" if d.get("clientNoticeSent") is True else "no")' 2>/dev/null || echo no)"
  [ "$_first" = "yes" ] && { : > "$_state"; return 0; }
  # First time: carry the sentence in the completion note AND mark the receipt.
  _OC_DEC8_CLIENT_NOTICE="Your team was reorganized: a CEO and a leader for each department. Nothing was deleted. Everything they knew is still there."
  if _receipt="$_receipt" python3 -I -c 'import json,os,sys
p=os.environ["_receipt"]
d=json.load(open(p))
d["clientNoticeSent"]=True
json.dump(d,open(p,"w"),indent=2)' 2>/dev/null; then
    : > "$_state" 2>/dev/null || true
    oc_run_warn core-company sent "first conversion: client sentence carried once"
  else
    oc_run_warn core-company unmarked "receipt not writable; sentence NOT carried"
    _OC_DEC8_CLIENT_NOTICE=""
  fi
  return 0
}

# -- step 7: own files (core_files.py, WS19) ---------------------------------
oc_dec8_core_files_step() {
  local _py _rc=0 _out
  _py="$(oc_dec8_script 23-ai-workforce-blueprint/scripts/core_files.py)" || {
    oc_dec8_step core-files missing "core_files.py not on this box (WS19 not merged yet)"
    return 0
  }
  command -v python3 >/dev/null 2>&1 || { oc_dec8_step core-files missing "no python3"; return 0; }
  if ! oc_dec8_gateway_up; then
    oc_dec8_step core-files gateway-stopped "gateway not answering; nothing changed"
    return 0
  fi
  _out="$(python3 "$_py" --check 2>&1)" || _rc=$?
  case "$_rc" in
    0) oc_dec8_step core-files already "$(printf '%s\n' "$_out" | grep -m1 '^CORE-FILES:' || true)"; return 0 ;;
    1|2) : ;;
    *) oc_dec8_step core-files failed "check rc=$_rc"; return 0 ;;
  esac
  _rc=0
  _out="$(python3 "$_py" --apply 2>&1)" || _rc=$?
  printf '%s\n' "$_out" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  if [ "$_rc" -eq 0 ]; then
    oc_dec8_step core-files ok "$(printf '%s\n' "$_out" | grep -m1 '^CORE-FILES:' || true)"
  else
    oc_dec8_step core-files failed "apply rc=$_rc: $(printf '%s\n' "$_out" | grep -m1 '^CORE-FILES:' || true)"
  fi
  return 0
}

# -- step 9: embeddings (WS14 order: re-import, backfill missing, re-index,
#            then the health verdict; a non-pass is a WARNING with the reason)
# H7 (2026-12-11): SOP gap -> run the CC checkout's own
# scripts/backfill-sop-embeddings.ts (missing-only by its own contract: a
# normal run skips rows already on the active model; --force is never passed).
# Mac canary had 1 SOP without a vector, Monique 688; the step used to only
# report that gap. Detection reads the health JSON's cc_sop index
# (live_sops_without_vector / missing_ids + cc_db_path/cc_db_state from the
# one resolver); a stale/unread DB is named, never backfilled. Invocation is
# bounded (run-bounded.sh) and runs from the resolved CC checkout with
# DATABASE_PATH pinned to the health-resolved DB (the CC scripts refuse to
# guess a DB). Failure is named once and never stops the roll.
# ROUND C C4 (2026-12-12): final3 Mac pass1 hung 30min on one open HTTPS socket
# in this same call (outer 1800s bound killed it, 601 left). Compose with CC
# per-request timeout/retry/deadline flags when CC script advertises them
# (--timeout-ms in file); older CC checkouts keep the plain invocation.
oc_dec8_sop_backfill_step() {
  # $1 = health JSON already read by the caller. Prints one outcome word:
  #   ok | sop-backfill-failed | sop-backfill-unavailable
  local _json="$1" _sop_gap _cc_db _cc_state _cc_dir _bf _bounded _sprc=0 _keys
  _sop_gap="$(printf '%s' "$_json" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print(""); raise SystemExit(0)
v=((d.get("indexes") or {}).get("cc_sop") or {})
m=v.get("live_sops_without_vector")
if isinstance(m,int): print(m)
elif isinstance(v.get("missing_ids"),list): print(len(v["missing_ids"]))
else: print("")' 2>/dev/null || echo "")"
  case "$_sop_gap" in ''|0|*[!0-9]*) printf 'ok'; return 0 ;; esac
  _cc_db="$(printf '%s' "$_json" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print(""); raise SystemExit(0)
v=((d.get("indexes") or {}).get("cc_sop") or {})
print(v.get("cc_db_path") or d.get("cc_db_path") or "")' 2>/dev/null || echo "")"
  _cc_state="$(printf '%s' "$_json" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print(""); raise SystemExit(0)
v=((d.get("indexes") or {}).get("cc_sop") or {})
print(v.get("cc_db_state") or d.get("cc_db_state") or "")' 2>/dev/null || echo "")"
  case "$_cc_state" in
    stale|unread)
      oc_run_warn embeddings sop-backfill-failed "SOP gap $_sop_gap but the resolved CC database is $_cc_state; nothing backfilled"
      printf 'sop-backfill-failed'; return 0 ;;
  esac
  [ -n "$_cc_db" ] && [ -f "$_cc_db" ] || {
    oc_run_warn embeddings sop-backfill-unavailable "SOP gap $_sop_gap but no resolved CC database path in the health report"
    printf 'sop-backfill-unavailable'; return 0
  }
  _cc_dir=""
  for _p in "${CC_APP_DIR:-}" "${BLACKCEO_COMMAND_CENTER_ROOT:-}" \
            "${SKILLS_DIR:-}/.command-center-state" "$(dirname "$_cc_db")" \
            "$HOME/projects/command-center" "/data/projects/command-center" \
            "$HOME/projects/mission-control" "$HOME/blackceo-command-center" \
            "${OC_CONFIG:-$HOME/.openclaw}/command-center" "/opt/mission-control" "/app"; do
    case "$_p" in */.command-center-state)
      [ -f "$_p" ] && _p="$(sed -n 's/^dir=//p' "$_p" | head -1)" ;;
    "$(dirname "$_cc_db")") : ;;
    esac
    [ -n "$_p" ] && [ -f "$_p/scripts/backfill-sop-embeddings.ts" ] && { _cc_dir="$_p"; break; }
  done
  if [ -z "$_cc_dir" ]; then
    oc_run_warn embeddings sop-backfill-unavailable "SOP gap $_sop_gap; no Command Center checkout with scripts/backfill-sop-embeddings.ts on this box"
    printf 'sop-backfill-unavailable'; return 0
  fi
  _bounded="$(oc_dec8_script 32-command-center-setup/scripts/run-bounded.sh 2>/dev/null || true)"
  # Keys reach the CC script through its own process env only (never logged):
  # inherit what is already exported, else read presence from this box's
  # openclaw.json env.vars / gateway env file into THIS shell's env. The CC
  # script itself also hydrates Google keys from the OpenClaw secret stores.
  for _k in GOOGLE_API_KEY GEMINI_API_KEY GOOGLE_AI_STUDIO_API_KEY OPENAI_API_KEY SOP_EMBEDDING_PROVIDER; do
    eval "[ -n \"\${$_k:-}\" ]" && continue
    _keys="${OC_JSON:-${OC_CONFIG:-$HOME/.openclaw}/openclaw.json}"
    [ -f "$_keys" ] && _v="$(OC_KEYS="$_keys" OC_K="$_k" python3 -I -c 'import json,os
try:
    d=json.load(open(os.environ["OC_KEYS"]))
    v=((d.get("env") or {}).get("vars") or {}).get(os.environ["OC_K"],"")
except Exception:
    v=""
print(v if isinstance(v,str) else "")' 2>/dev/null || echo "")" && [ -n "$_v" ] && export "$_k=$_v" && continue
    for _f in "${OC_CONFIG:-$HOME/.openclaw}/service-env/ai.openclaw.gateway.env" "/data/.openclaw/service-env/ai.openclaw.gateway.env"; do
      [ -f "$_f" ] || continue
      _v="$(sed -n "s/^export ${_k}=//p; s/^${_k}=//p" "$_f" | head -1 | tr -d '\"'"'"'')"
      [ -n "$_v" ] && export "$_k=$_v" && break
    done
  done
  _sprc=0; _bf_extra=""
  grep -q -- '--timeout-ms=' "$_cc_dir/scripts/backfill-sop-embeddings.ts" 2>/dev/null && _bf_extra=" --timeout-ms=${OC_SOP_EMBED_TIMEOUT_MS:-30000} --retries=${OC_SOP_EMBED_RETRIES:-2} --deadline-ms=${OC_SOP_EMBED_DEADLINE_MS:-1740000}"
  # shellcheck disable=SC2086
  if [ -n "$_bounded" ] && [ -f "$_bounded" ]; then
    ( cd "$_cc_dir" && DATABASE_PATH="$_cc_db" bash "$_bounded" 1800 node --import tsx ./scripts/backfill-sop-embeddings.ts $_bf_extra ) >>"${LOG_FILE:-/dev/null}" 2>&1 || _sprc=$?
  elif command -v timeout >/dev/null 2>&1; then
    ( cd "$_cc_dir" && DATABASE_PATH="$_cc_db" timeout 1800 node --import tsx ./scripts/backfill-sop-embeddings.ts $_bf_extra ) >>"${LOG_FILE:-/dev/null}" 2>&1 || _sprc=$?
  elif command -v perl >/dev/null 2>&1; then
    ( cd "$_cc_dir" && DATABASE_PATH="$_cc_db" perl -e 'alarm shift; exec @ARGV or exit 127' 1800 node --import tsx ./scripts/backfill-sop-embeddings.ts $_bf_extra ) >>"${LOG_FILE:-/dev/null}" 2>&1 || _sprc=$?
  else
    ( cd "$_cc_dir" && DATABASE_PATH="$_cc_db" node --import tsx ./scripts/backfill-sop-embeddings.ts $_bf_extra ) >>"${LOG_FILE:-/dev/null}" 2>&1 || _sprc=$?
  fi
  if [ "$_sprc" -eq 0 ]; then
    printf 'ok'
  else
    oc_run_warn embeddings sop-backfill-failed "SOP gap $_sop_gap; backfill-sop-embeddings.ts rc=$_sprc (see log; rerun fills the rest)"
    printf 'sop-backfill-failed'
  fi
  return 0
}
oc_dec8_embeddings_step() {
  local _health _rc=0 _out _overall _gap _engine _gap_word="" _gap_detail="" _sop_word="" _sop_detail=""
  _health="$(oc_dec8_script shared-utils/embedding_health.py)" || {
    oc_dec8_step embeddings missing "embedding_health.py not on this box"
    return 0
  }
  command -v python3 >/dev/null 2>&1 || { oc_dec8_step embeddings missing "no python3"; return 0; }
  # WS20-e: persona gap -> re-embed ONLY the missing ids, never a full re-embed.
  _engine="$(oc_dec8_script shared-utils/embedding_engine.py)"
  if [ -n "$_engine" ]; then
    _out="$(python3 "$_health" --json 2>/dev/null)" || true
    _gap="$(printf '%s' "$_out" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print(""); raise SystemExit(0)
v=d.get("persona_coverage") or {}
m=v.get("missing") if isinstance(v,dict) else None
if isinstance(m,int): print(m)
elif isinstance(v,dict) and isinstance(v.get("missing_ids"),list): print(len(v["missing_ids"]))
else: print("")' 2>/dev/null || echo "")"
    case "$_gap" in ''|0|*[!0-9]*) : ;; *)
      # --reembed-local is resumable and skips rows already on the local model,
      # so it IS the "missing ids only" path on a box using the local engine.
      # QC2 fix: hold the word; exactly one embeddings line is recorded below.
      if python3 "$_engine" --reembed-local >/dev/null 2>&1; then
        _gap_detail="persona gap $_gap filled from the local engine"
      else
        _gap_word="persona-gap"; _gap_detail="persona gap $_gap; local re-embed did not finish (rerun fills the rest)"
      fi ;;
    esac
  fi
  # H7: SOP vectors missing -> backfill missing only (bounded, idempotent),
  # then re-read the verdict below so ok means the gap actually closed.
  _out="$(python3 "$_health" --json 2>/dev/null)" || true
  case "$(oc_dec8_sop_backfill_step "$_out")" in
    ok) : ;;
    *) _sop_word="sop-backfill-failed"; _sop_detail="SOP backfill did not complete (see warnings; rerun fills the rest)" ;;
  esac
  _rc=0
  # H10: --json writes JSON to stdout and diagnostics to stderr (embedding_health.py).
  # Merging 2>&1 made the record parse fail (overall=unread) on every box.
  _out="$(python3 "$_health" --json 2>>"${LOG_FILE:-/dev/null}")" || _rc=$?
  printf '%s\n' "$_out" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  _overall="$(printf '%s\n' "$_out" | python3 -I -c 'import json,sys
try:
    print(json.load(sys.stdin).get("overall",""))
except Exception:
    print("")' 2>/dev/null || echo "")"
  # QC2 fix: a persona gap that failed to fill outranks a later pass line.
  if [ -n "$_gap_word" ]; then
    oc_dec8_step embeddings "$_gap_word" "${_gap_detail}${_sop_detail:+; $_sop_detail}"
    return 0
  fi
  if [ -n "$_sop_word" ] && [ "$_overall" != "pass" ]; then
    oc_dec8_step embeddings "$_sop_word" "$_sop_detail"
    return 0
  fi
  if [ "$_overall" = "pass" ] && [ "$_rc" -eq 0 ]; then
    oc_dec8_step embeddings ok "overall=pass${_gap_detail:+; $_gap_detail}${_sop_word:+; $_sop_detail}"
  else
    # Never hidden: the verdict and its first cause go into the record.
    oc_dec8_step embeddings "not-pass" "overall=${_overall:-unread} rc=$_rc: $(printf '%s\n' "$_out" | python3 -I -c 'import json,sys
try:
    d=json.load(sys.stdin)
except Exception:
    print(""); raise SystemExit(0)
r=d.get("reasons") or d.get("errors") or []
if isinstance(r,list) and r:
    f=r[0]
    print(f.get("reason") or f.get("detail") or str(f) if isinstance(f,dict) else str(f))
else:
    print(d.get("reason") or "")' 2>/dev/null || echo "")"
  fi
  return 0
}

# -- step 8: personas. The box-side wiring is the existing idempotent
#            ensure_persona_contexts call the CC section already makes; WS13
#            only changes what the selector maps READ. Guarded so a box without
#            the helper records one warning instead of silently doing nothing.
oc_dec8_personas_step() {
  local _py _rc=0 _out
  _py="$(oc_dec8_script shared-utils/ensure_persona_contexts.py)" || {
    oc_dec8_step personas missing "ensure_persona_contexts.py not on this box"
    return 0
  }
  [ -n "${_CC_DIR:-}" ] && [ -d "${_CC_DIR:-}" ] || {
    oc_dec8_step personas missing "no Command Center checkout on this box"
    return 0
  }
  command -v python3 >/dev/null 2>&1 || { oc_dec8_step personas missing "no python3"; return 0; }
  _out="$(python3 "$_py" --app "$_CC_DIR" 2>&1)" || _rc=$?
  if [ "$_rc" -eq 0 ]; then
    oc_dec8_step personas ok "persona contexts current$(printf '%s' "$_out" | grep -m1 'persona-contexts:' | sed 's/^/: /')"
  else
    oc_dec8_step personas "not-ok" "ensure_persona_contexts rc=$_rc (see log)"
  fi
  return 0
}

# -- WS20-b: the plain-stop doctrine stamp sits beside the fleet-standards stamps
oc_dec8_plain_stop_stamp() {
  local _sh _agents
  _sh="$(oc_dec8_script shared-utils/agents-doctrine-blocks.sh)" || {
    oc_dec8_step personas-stamp missing "agents-doctrine-blocks.sh not on this box (WS21-e not merged)"
    return 0
  }
  _agents="${OC_WORKSPACE_DEFAULT:-$HOME/.openclaw/workspace}/AGENTS.md"
  [ -f "$_agents" ] || { oc_dec8_step personas-stamp missing "no canonical AGENTS.md"; return 0; }
  if grep -q '^## PLAIN_STOP_MESSAGE_V1' "$_agents" 2>/dev/null || grep -qF '<!-- PLAIN_STOP_MESSAGE_V1 -->' "$_agents" 2>/dev/null; then
    oc_dec8_step personas-stamp already "PLAIN_STOP_MESSAGE_V1 present"
    return 0
  fi
  if ( . "$_sh"; declare -F stamp_plain_stop_message >/dev/null 2>&1 && stamp_plain_stop_message "$_agents" ) >/dev/null 2>&1; then
    oc_dec8_step personas-stamp ok "PLAIN_STOP_MESSAGE_V1 stamped"
  else
    oc_dec8_step personas-stamp missing "stamper stamp_plain_stop_message not shipped yet (WS21-e); nothing written"
  fi
  return 0
}

# -- WS20-c: retired shipped files really set aside; changed files left;
#            stale copies REPORTED, never touched.
oc_dec8_retired_files_step() {
  local _tool _rc=0 _out _apply_args=""
  # QC2 fix (WS20-c): gate --apply on this box's own bundle proof. The version
  # stamp alone is not proof (it is written mid-roll, line ~12166 gates it on
  # _STEP_GATE_FAILS). The reconciler's own ledger+sha test is the real gate
  # (it only moves an unmodified shipped file); require the content gate to
  # be clean at THIS point too: _STEP_GATE_FAILS is only latched later, so
  # also require the shared-utils + universal-sops tree compares of this run
  # to have found nothing missing. Otherwise dry-run only.
  if [ -z "${_SU_MISSING:-missing}" ] && [ -z "${_OC_TREE_MISSING:-missing}" ] && [ -z "${_STEP_GATE_FAILS:-}" ]; then
    _apply_args="--apply"
  fi
  _tool="$(oc_dec8_script 23-ai-workforce-blueprint/scripts/reconcile-orphan-library-files.py)"
  if [ -n "$_tool" ] && command -v python3 >/dev/null 2>&1; then
    _rc=0
    _out="$(python3 "$_tool" --root "${SKILLS_DIR:-}" --root "$(dirname "${SKILLS_DIR:-/x}")/onboarding" $_apply_args 2>&1)" || _rc=$?
    printf '%s\n' "$_out" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
    # The tool acts ONLY on a path+sha recorded in the retired ledger (an
    # unmodified shipped file); a locally modified file is CONFLICT (rc 4) and
    # is reported and left. rc 4 is therefore a normal, safe outcome.
    # QC2 fix: never claim retired-ok when the tool quarantined files; the
    # word names what happened. rc 10 with --apply means conflicts blocked
    # the clean exit, not "apply did not run".
    case "$_rc" in
      0)
        if [ -n "$_apply_args" ] && printf '%s' "$_out" | grep -q 'quarantined=[1-9]'; then
          oc_dec8_step shared-files retired-quarantined "retired shipped files set aside (see log)"
        elif [ -n "$_apply_args" ]; then
          oc_dec8_step shared-files retired-ok "no retired orphans left to set aside"
        else
          oc_dec8_step shared-files retired-ok "dry-run clean (apply gated off; see log)"
        fi ;;
      4) oc_dec8_step shared-files retired-conflict "modified retired files reported and left (see log)" ;;
      10) oc_dec8_step shared-files retired-pending "orphans found (apply did not run)" ;;
      *) oc_dec8_step shared-files retired-failed "reconcile rc=$_rc (see log); nothing deleted" ;;
    esac
    # Second tool (WS20-c names both): shared-utils orphans, same gate.
    local _tool2 _rc2=0 _out2
    _tool2="$(oc_dec8_script shared-utils/reconcile-orphan-shared-utils.py)"
    if [ -n "$_tool2" ] && [ -d "${EXTRACTED_DIR:-}/shared-utils" ] && [ -d "${SKILLS_DIR:-}/shared-utils" ]; then
      _out2="$(python3 "$_tool2" --src "${EXTRACTED_DIR:-}/shared-utils" --dest "${SKILLS_DIR:-}/shared-utils" --quarantine-root "${SKILLS_DIR:-}" $_apply_args 2>&1)" || _rc2=$?
      printf '%s\n' "$_out2" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
      case "$_rc2" in
        0)
          if [ -n "$_apply_args" ] && printf '%s' "$_out2" | grep -q 'quarantined=[1-9]'; then
            oc_dec8_step shared-files retired-quarantined "shared-utils orphans set aside (see log)"
          elif [ -n "$_apply_args" ]; then
            oc_dec8_step shared-files retired-ok "shared-utils orphans none"
          else
            oc_dec8_step shared-files retired-ok "shared-utils dry-run clean (apply gated off; see log)"
          fi ;;
        10) oc_dec8_step shared-files retired-pending "shared-utils orphans found (apply did not run)" ;;
        4) oc_dec8_step shared-files retired-conflict "shared-utils conflicts reported and left (see log)" ;;
        *) oc_dec8_step shared-files retired-failed "shared-utils reconcile rc=$_rc2 (see log); nothing deleted" ;;
      esac
    else
      oc_dec8_step shared-files retired-skipped "reconcile-orphan-shared-utils.py not on this box"
    fi
  else
    oc_dec8_step shared-files retired-skipped "reconcile-orphan-library-files.py not on this box"
  fi
  # Report-only: a staging copy older than the live tree is never modified.
  local _live _stale="" _c
  _live="${SKILLS_DIR:-$HOME/.openclaw/skills}/.onboarding-version"
  for _c in "$HOME/.openclaw/onboarding/.onboarding-version" "$HOME/.openclaw/version"; do
    [ -f "$_c" ] || continue
    if [ -f "$_live" ] && ! cmp -s "$_c" "$_live"; then _stale="${_stale} ${_c}"; fi
  done
  [ -n "$_stale" ] && echo "  ! [WS20-c] older updater copy(ies) beside the live tree (NOT touched, report only):${_stale}" >&2
  return 0
}

# -- step 10: the count check and the parity guard (WS2/WS3), WS20's record line
oc_dec8_count_check_step() {
  # Step 10 RECORDS the verdict the two wiring-assert count checks (D5 and the
  # post-materialize check, both WS2) already computed from department-floor.py;
  # it does not read the floor a third time. Empty = those checks did not run.
  local _expected="" _live=""
  _expected="${_D5_EXPECTED_COUNT:-${_AGENT_MIN:-}}"
  _live="${_D5_AGENT_COUNT:-${_AGENT_COUNT:-}}"
  if [ -z "$_expected" ]; then
    oc_dec8_step count-check skipped "no expected count from department-floor.py (not a pass)"
  elif [ -n "$_live" ] && [ "$_live" -gt "$_expected" ] 2>/dev/null; then
    oc_dec8_step count-check too-many "live=$_live expected=$_expected (WS2 names the extra ids)"
  elif [ -n "$_live" ] && [ "$_live" -lt "$_expected" ] 2>/dev/null; then
    oc_dec8_step count-check too-few "live=$_live expected=$_expected"
  else
    oc_dec8_step count-check ok "live=${_live:-?} expected=$_expected"
  fi
  return 0
}

# -- the order runner. Steps 1, 4, 5 and 8 keep their existing main() sites;
#            this records them in the order log where they already run.
oc_dec8_record_existing_step() {
  # $1 = step name ; $2 = word ; $3 = detail
  oc_dec8_step "$@"
}
#=== END DEC8-UPDATE-ORDER-V1 ===

# Detect a legacy Unix crontab entry `0 3 * * 0` (system-local timezone)
# that collides with the OpenClaw cron weekly-onboarding-update
# (0 3 * * 0 America/New_York). Returns 0 when at least one such entry
# exists, 1 otherwise.
detect_legacy_sunday_crontab() {
  crontab -l 2>/dev/null | grep -Eq '^[[:space:]]*0[[:space:]]+3[[:space:]]+\*[[:space:]]+\*[[:space:]]+(0|7|0,6)([[:space:]]|$)'
}

# Retire the legacy Sunday crontab entry that collides with the OpenClaw
# weekly-onboarding-update cron: backs up the current crontab, removes
# every `0 3 * * 0` line, reinstalls the filtered crontab, and prints an
# owner notification. The OpenClaw cron (America/New_York) remains the
# sole Sunday update mechanism.
retire_legacy_sunday_crontab() {
  if ! command -v crontab >/dev/null 2>&1; then
    return 0
  fi
  if ! detect_legacy_sunday_crontab; then
    echo "  [crontab] no legacy Sunday '0 3 * * 0' crontab entry found — nothing to retire"
    return 0
  fi
  local backup tmp
  backup="${HOME}/.crontab.bak-dual-sunday-$(date +%Y%m%d-%H%M%S)"
  tmp="$(mktemp "${TMPDIR:-/tmp}/crontab-u001.XXXXXX" 2>/dev/null)" || {
    echo "  [crontab] WARNING: mktemp failed — legacy Sunday crontab entry NOT retired; both update mechanisms may fire at 3:00 AM" >&2
    return 0
  }
  if ! crontab -l > "$backup" 2>/dev/null; then
    echo "  [crontab] WARNING: could not back up crontab to $backup — legacy entry NOT retired" >&2
    rm -f "$tmp" 2>/dev/null || true
    return 0
  fi
  grep -Ev '^[[:space:]]*0[[:space:]]+3[[:space:]]+\*[[:space:]]+\*[[:space:]]+(0|7|0,6)([[:space:]]|$)' "$backup" > "$tmp" || true
  if crontab "$tmp" 2>/dev/null; then
    echo "  [crontab] RETIRED legacy Sunday '0 3 * * 0' crontab entry (backup: $backup)"
    echo "  [crontab] OWNER NOTICE: the system crontab Sunday update was removed to prevent a"
    echo "  [crontab] double-run with the OpenClaw weekly-onboarding-update cron (0 3 * * 0 America/New_York)."
    echo "  [crontab] The OpenClaw cron is now the sole Sunday update mechanism. Restore from the"
    echo "  [crontab] backup with 'crontab $backup' if you intentionally ran both."
  else
    echo "  [crontab] WARNING: failed to reinstall filtered crontab — original left intact (backup: $backup)" >&2
  fi
  rm -f "$tmp" 2>/dev/null || true
}

# ----------------------------------------------------------
# Main update logic
# ----------------------------------------------------------
# CAN006: the front-door verdict that decides this run's exit code. The early
# tail in main() only latches (_FD_EARLY_RC); once the install + manifest/stamp
# are done, a failed early verdict is re-judged against the freshly installed
# tree. Returns 0 (clean now) or the early rc (still failing: 2 gate, 1 no stage).
# Callers: _content_current_exit and the end of main(), before registry-parity.
frontdoor_final_verdict() {
  [ "${_FD_EARLY_RC:-0}" -ne 0 ] || return 0
  if [ -n "${_FRONTDOOR_STAGE_PY:-}" ] && declare -F frontdoor_run_stage >/dev/null 2>&1; then
    echo "  ℹ [FRONT DOOR] re-running the shared stage against the freshly installed tree..."
    if frontdoor_run_stage "${_FRONTDOOR_STAGE_PY}"; then
      echo "  ✓ [FRONT DOOR] repairs + health gate clean after the install ($FRONTDOOR_STATUS)"
      echo "${FRONTDOOR_JSON:-{\"frontdoor\":{\"status\":\"$FRONTDOOR_STATUS\"}}}" \
        > "${OC_ROOT:-$HOME/.openclaw}/fleet-refresh/.frontdoor-last.json" 2>/dev/null || true
      return 0
    fi
    rm -f "${OC_ROOT:-$HOME/.openclaw}/fleet-refresh/.frontdoor-last.json" 2>/dev/null || true
  fi
  echo "  ✗ [FRONT DOOR] still failing after the install -- content is current (stamp written); exiting ${_FD_EARLY_RC} = infrastructure needs attention" >&2
  return "$_FD_EARLY_RC"
}

# WF-12 (Fable plan, SUP-1796414607): read the OLD departments layout and the
# NEW ten-department layout, and apply the move ONLY inside this roll. Check
# mode first; --apply only when the check reports pending moves. Never blocks a
# roll: a missing helper or company tree is a logged no-op.
oc_departments_status() {
  # F-05: one status word per tree, written to the roll's status output and the
  # box stamp. The roll still continues; the outcome stops hiding behind exit 0.
  local word="$1" root="$2" stamp_dir
  echo "  [departments] ${word} ${root}"
  stamp_dir="${OC_CONFIG:-$HOME/.openclaw}"
  mkdir -p "$stamp_dir" 2>/dev/null || true
  printf '%s\t%s\t%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$word" "$root" \
    >> "$stamp_dir/departments-migration.status" 2>/dev/null || true
}

oc_departments_progress_running() {
  # F-05 step 3: a build writing its own progress owns the tree right now.
  local py="$1"
  python3 - "$py" <<'PY' 2>/dev/null
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
try:
    import workforce_completion as wc
except Exception:
    sys.exit(1)
for base in (os.environ.get("WORKFORCE_BUILD_STATE_FILE", ""),):
    pass
state_file = os.environ.get("WORKFORCE_BUILD_STATE_FILE", "").strip()
if not state_file:
    # K1: honour the given box root (OPENCLAW_ROOT/OC_ROOT/OC_CONFIG, in
    # that order) before falling back to the real home. A copy run must
    # read the copy's build state, never the live one.
    _oc_root = next((os.environ.get(k, "").strip() for k in
                     ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG") if os.environ.get(k, "").strip()), "")
    if _oc_root:
        state_file = os.path.join(_oc_root, "workspace", ".workforce-build-state.json")
    else:
        state_file = os.path.join(os.path.expanduser("~"), ".openclaw", "workspace", ".workforce-build-state.json")
try:
    state = json.loads(open(state_file, encoding="utf-8").read())
except Exception:
    sys.exit(1)
progress_file = os.path.join(os.path.dirname(state_file), "build-progress.json")
root = (state.get("buildArtifactVerification") or {}).get("root")
if root:
    progress_file = os.path.join(os.path.dirname(root), "build-progress.json")
try:
    progress = json.loads(open(progress_file, encoding="utf-8").read())
except Exception:
    sys.exit(1)
sys.exit(0 if wc.progress_is_running(progress, state.get("buildId")) else 1)
PY
}

oc_migrate_departments_to_ten() {
  # K1 single resolution point: pin the given box root into the env names
  # every substep reads, BEFORE deriving any path. Precedence mirrors
  # platform/common.sh: OPENCLAW_ROOT, then OC_ROOT, then OC_CONFIG, then
  # $HOME/.openclaw (+ /data on Linux). Exported so python substeps inherit.
  oc_root_pin() {
    local _r="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
    [ -n "$_r" ] || _r="$HOME/.openclaw"
    if [ "$(uname -s 2>/dev/null)" = "Linux" ] && [ -z "${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}" ] && [ -d /data/.openclaw ]; then
      _r=/data/.openclaw
    fi
    OC_CONFIG="$_r"; OC_ROOT="$_r"; OPENCLAW_ROOT="$_r"
    export OC_CONFIG OC_ROOT OPENCLAW_ROOT
  }
  oc_root_pin
  # H10: snapshot the status-file length so the run-record word below only
  # ever describes THIS run. The status file is append-only history (rows
  # from Dec 6 refused/failed trees read as this run's failure forever).
  _OC_D8_DEPT_STATUS_FROM=0
  [ -f "${OC_CONFIG:-$HOME/.openclaw}/departments-migration.status" ] && \
    _OC_D8_DEPT_STATUS_FROM=$(wc -l < "${OC_CONFIG:-$HOME/.openclaw}/departments-migration.status" 2>/dev/null | tr -d ' ') || _OC_D8_DEPT_STATUS_FROM=0
  local py dept_root cand out rc trees tree source extra atomic
  # A roll may name the re-index / health commands for its box (a client whose
  # embedding helper lives elsewhere). Defaults are the migration's own.
  extra=()
  [ -n "${OC_MIGRATE_REINDEX_CMD:-}" ] && extra+=(--reindex-cmd "$OC_MIGRATE_REINDEX_CMD")
  [ -n "${OC_MIGRATE_HEALTH_CMD:-}" ] && extra+=(--embedding-health-cmd "$OC_MIGRATE_HEALTH_CMD")
  # OpenClaw 2026.12.x keeps each agent workspace's records under the real path
  # it was set up in; a moved department folder is "repointed" and its agent
  # refuses every message until doctor rebinds it. The migration runs this ONCE
  # when OpenClaw holds records for a moved folder: the verified plain-folder-move
  # check, then `openclaw doctor --fix --force --non-interactive` with the gateway
  # stopped (scripts/oc-atomic-upgrade.sh --rebind-workspaces). Without it, or
  # when it fails, the migration exits 6 (workspaceRebindPending), never success.
  atomic=""
  for cand in \
    "${OC_CONFIG:-$HOME/.openclaw}/scripts/oc-atomic-upgrade.sh" \
    "${ONBOARDING_DIR:-}/scripts/oc-atomic-upgrade.sh" \
    "${EXTRACTED_DIR:-}/scripts/oc-atomic-upgrade.sh"; do
    if [ -f "$cand" ] && [ -f "$(dirname "$cand")/oc-schema-migrate.py" ]; then atomic="$cand"; break; fi
  done
  if [ -n "${OC_MIGRATE_REBIND_CMD:-}" ]; then
    extra+=(--rebind-cmd "$OC_MIGRATE_REBIND_CMD")
  elif [ -n "$atomic" ]; then
    extra+=(--rebind-cmd "bash $(printf '%q' "$atomic") --rebind-workspaces")
  fi
  py=""
  for cand in \
    "${SKILLS_DIR:-}/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py" \
    "${EXTRACTED_DIR:-}/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py" \
    "${ONBOARDING_DIR:-}/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py"; do
    if [ -f "$cand" ]; then py="$cand"; break; fi
  done
  if [ -z "$py" ]; then
    echo "  [departments] migrate-departments-to-ten.py not found -- nothing to do"
    return 0
  fi
  command -v python3 >/dev/null 2>&1 || { echo "  [departments] python3 unavailable -- skipped"; return 0; }

  # F-05 (I-02): ask the migration itself for EVERY distinct tree. The old
  # four-root loop stopped at the first hit and silently left the others
  # unmigrated; a box with two companies only ever had one of them moved.
  trees="$(python3 "$py" --resolve 2>/dev/null)" || trees=""
  if [ -z "$trees" ]; then
    oc_departments_status "skipped-no-tree" "(none)"
    echo "  [departments] places searched:" >&2
    python3 "$py" --resolve 2>&1 | sed 's/^/    /' >&2 || true
    return 0
  fi

  # loop over EVERY tree (no break)
  while IFS=$'\t' read -r tree source; do
    [ -n "$tree" ] || continue
    [ -d "$tree" ] || continue
    # K1 containment: never migrate a tree outside the bound home, even if
    # a helper resolved one (a copied build state naming live paths). The
    # bound is the pinned root's home when the root is <home>/.openclaw
    # (company trees legitimately live beside it: Downloads master-files,
    # clawd, $ZERO_HUMAN_COMPANY_DIR), else the pinned root itself. Env
    # overrides the roll/test named explicitly always pass. Realpath
    # comparison follows symlinks so shim spellings compare equal.
    case "$source" in
      *ZERO_HUMAN_COMPANY_DIR*|known_company_roots) : ;;
      *)
        _k1_tree_r="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$tree" 2>/dev/null)"
        _k1_bound_r="$(python3 -c 'import os,sys; p=sys.argv[1]; print(os.path.realpath(os.path.dirname(p) if os.path.basename(os.path.normpath(p))==".openclaw" else p))' "${OC_CONFIG:-$HOME/.openclaw}" 2>/dev/null)"
        case "$_k1_tree_r" in
          "${_k1_bound_r}"|"${_k1_bound_r}"/*) : ;;
          *) echo "  [departments] skipped tree outside given root: $tree" >&2; continue ;;
        esac
        ;;
    esac
    if oc_departments_progress_running "$py"; then
      oc_departments_status "skipped-build-running" "$tree"
      continue
    fi

    rc=0
    # WS20-d one-time adoption: a box updated before this fix kept one shared
    # receipt in the logs folder. When it records THIS tree and this tree has no
    # receipt yet, copy it in, so the pending job it names is retried on this
    # very update instead of waiting for the next apply. Only a completed APPLY
    # receipt is adopted (a refused run moved nothing and needs no receipt).
    _r6_legacy="${OC_CONFIG:-$HOME/.openclaw}/logs/migrate-departments-to-ten.receipt"
    if [ ! -f "$tree/.migrate-departments-to-ten.receipt" ] && [ -f "$_r6_legacy" ]; then
      python3 - "$_r6_legacy" "$tree/.migrate-departments-to-ten.receipt" "$tree" <<'PY' 2>/dev/null || true
import json, os, shutil, sys
src, dst, tree = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    data = json.loads(open(src, encoding="utf-8").read())
except (OSError, ValueError):
    raise SystemExit(0)
if not isinstance(data, dict) or data.get("mode") != "apply" or data.get("refused"):
    raise SystemExit(0)
if os.path.realpath(str(data.get("departmentsRoot") or "")) != os.path.realpath(tree):
    raise SystemExit(0)
shutil.copyfile(src, dst)
PY
    fi
    out="$(python3 "$py" --check --merge-differing --departments "$tree" 2>&1)" || rc=$?
    case "$rc" in
      0) oc_departments_status "already" "$tree"; continue ;;
      1|4|6) : ;;  # moves pending, a re-index left pending, or OpenClaw workspace records left repointed
      *) oc_departments_status "failed" "$tree"
         oc_run_warn departments "failed" "check rc=$rc $tree"
         printf '%s\n' "$out" | sed 's/^/    /' >&2
         continue ;;
    esac

    echo "  [departments] applying the ten-department layout to $tree"
    rc=0
    # WS20-d (WS4-a): pass NO --receipt. Check and apply then read and write the
    # SAME per-tree file (<tree>/.migrate-departments-to-ten.receipt), so two
    # trees on one box keep two receipts and neither overwrites the other. The
    # old shared path under $OC_CONFIG/logs made every tree share one receipt;
    # one tree's rollback was overwritten 9 seconds later by the second tree.
    out="$(python3 "$py" --merge-differing --apply --departments "$tree" "${extra[@]}" 2>&1)" || rc=$?
    printf '%s\n' "$out" | sed 's/^/    /' >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
    case "$rc" in
      0) oc_departments_status "migrated" "$tree" ;;
      4) oc_departments_status "reindex-pending" "$tree"
         oc_run_warn departments "reindex-pending" "apply rc=4 $tree" ;;
      6) oc_departments_status "workspace-rebind-pending" "$tree"
         oc_run_warn departments "workspace-rebind-pending" "apply rc=6 $tree"
         echo "  ✗ [departments] the folders moved, but OpenClaw's workspace records were NOT rebound: the moved department agents refuse messages until they are." >&2
         printf '%s\n' "$out" | grep -E 'workspace still repointed|rebind' | sed 's/^/    /' >&2 || true
         echo "    Fix: bash ${atomic:-<oc-root>/scripts/oc-atomic-upgrade.sh} --rebind-workspaces   (receipts: ${tree}/.migrate-departments-to-ten.receipt*). Roll continues." >&2
         # v1.7.0: inside a Docker/VPS container the rebind needs the host watchdog paused by the roll's
         # host relay (bfr-roll.py) or by the operator (OC_ATOMIC_HOST_WATCHDOG=operator-paused).
         if [ -f /.dockerenv ] || [ -f /run/.containerenv ]; then
           echo "    In this container: run it from the Big Fleet Roll (its host relay pauses the host gateway watchdog), or pause that watchdog on the host and add OC_ATOMIC_HOST_WATCHDOG=operator-paused." >&2
         fi ;;
      2) oc_departments_status "refused" "$tree"
         oc_run_warn departments "refused" "apply rc=2 $tree" ;;
      *) oc_departments_status "failed" "$tree"
         oc_run_warn departments "failed" "apply rc=$rc $tree"
         echo "  ⚠ [departments] migration returned rc=$rc (see receipt). Roll continues." >&2 ;;
    esac
  done <<< "$trees"
  return 0
}

# CORE-10 (2026-12-06), WS2 (2026-12-08): the roll runs the core-company
# conversion ONCE, at the single call site in main() AFTER the Command Center
# refresh (add and retire in one phase, so the live agent count never rises
# between them -- defect 10).
#
# The contract is the tool's own last-line STATUS= word, never its exit code
# (the tool returns 0 on a refusal). Words (DEC8 spec 3.0):
#   consolidated | not-applicable  -> nothing to do; return
#   work                          -> --apply --phase convert (mode full)
#                                    --apply --phase add     (mode add)
#   anything else / no word / an unexplained non-zero exit -> one warning line
#                                    in the run record, and the roll continues
# A tool that is missing, or a box with no python3, is a silent no-op exactly
# as before. Never stops the roll. OC_CORE_COMPANY = full (default) | add |
# check | off.
# The contract line, and only it: spec 3.0 freezes the shape as
#   core-convert: STATUS=<word> live=<n> expected=<n> ...
# EVERY field is read anchored to that prefix and position, never by scanning
# the whole line. reason= is free text and carries a client-chosen job name
# ("scheduled job not moved: <name>"), so a job called `STATUS=consolidated`
# would otherwise BE the status word and the record would claim a box is
# consolidated while the converter said retire-pending. A line that does not
# match the frozen shape yields nothing, and nothing is `failed` -- never a pass.
_oc_cc_field() {  # $1 = converter output ; $2 = word|live|expected
  local _line
  _line="$(printf '%s\n' "$1" | sed -n '/^core-convert: STATUS=/p' | tail -1)"
  [ -n "$_line" ] || return 0
  case "$2" in
    word)     printf '%s' "$_line" | sed -n 's/^core-convert: STATUS=\([A-Za-z-]*\).*/\1/p' ;;
    live)     printf '%s' "$_line" | sed -n 's/^core-convert: STATUS=[A-Za-z-]* live=\([0-9][0-9]*\).*/\1/p' ;;
    expected) printf '%s' "$_line" | sed -n 's/^core-convert: STATUS=[A-Za-z-]* live=[0-9][0-9]* expected=\([0-9][0-9]*\).*/\1/p' ;;
  esac
}
# BC1: the proof before-state, taken BEFORE the converter applies.
# consolidation-proof.py verify consumes --before and reads UNREAD (rc 2)
# forever when that file is missing or not a proof snapshot, so converting
# first loses the proof permanently (Monique 2026-12-11: the snapshot had to
# be hand-written to /data/.openclaw/state-snapshots/monique-before-20261211.json
# because the roll never took one). Writes the same shape under the box root:
# <root>/state-snapshots/updater-before-<yyyymmddTHHMMSSZ>.json (N1O: updater-
# owned name ONLY -- consolidation-before-* belongs to the roll tool, whose
# ready-check snapshot the updater must never overwrite; naming the snapshot
# tool consolidation-proof into the roll file erased tool=ready-check and
# ready-check verify read NOT READY forever, CANARY5 item 8).
# Idempotent: an existing VALID snapshot for today is kept and reused, never
# overwritten mid-run; an invalid file (incl. pre-H1 cc ok with no db_path pin,
# B4) is replaced by a fresh snapshot that records cc.db_path.
# Returns 1 when no valid snapshot exists afterwards (proof script missing,
# snapshot rc!=0, written file not a proof snapshot); the caller then does
# NOT apply the convert and records proof-snapshot-failed -- fail, not warn,
# because verify can never pass without --before, while a blocked convert
# can be retried next roll once the snapshot takes. The roll itself never
# stops. Call sites guard with declare -F so extracted test harnesses that
# source oc_convert_core_company alone keep working; in this file the helper
# is always defined before main() runs.
_oc_proof_valid() { # $1 = file ; 0 = valid proof snapshot
  [ -f "$1" ] || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  python3 -I - "$1" <<'PYEOF'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding='utf-8'))
except Exception:
    raise SystemExit(1)
cc = d.get('cc') if isinstance(d.get('cc'), dict) else {}
ok = isinstance(d, dict) and d.get('tool') == 'consolidation-proof' and d.get('mode') == 'snapshot' and (cc.get('status') != 'ok' or bool(cc.get('db_path')))
raise SystemExit(0 if ok else 1)
PYEOF
}
_oc_proof_snapshot_before_convert() {
  local _root _dir _out _tag _py="" _cand _rc=0
  if [ -n "${OC_CONFIG:-}" ] && [ -d "${OC_CONFIG:-}" ]; then _root="$OC_CONFIG"
  elif [ -d /data/.openclaw ]; then _root="/data/.openclaw"
  else _root="$HOME/.openclaw"; fi
  _dir="$_root/state-snapshots"
  # N1O: updater snapshot name is updater-owned, NEVER consolidation-before-*.
  # The roll keys its ready-check snapshot consolidation-before-<rolltag>.json
  # and refuses reuse; the updater writing consolidation-proof there destroyed
  # it (tool mismatch on verify). BFR_ROLL_TAG still scopes the updater name
  # (updater-before-<tag>.json) so one roll is findable without colliding.
  # A roll snapshot path handed via BFR_SNAPSHOT_FILE / BFR_BEFORE_SNAPSHOT is
  # respected read-only: never opened for writing, never a fallback --out.
  # ponytail: reuse validity scoped to the updater file only (same-tag reruns
  # reuse it); a second updater run same tag keeps it -- upgrade to per-run
  # timestamp when mid-run re-snapshot semantics need it.
  # Upgrade: pass roll tag as an updater argument when env wiring breaks.
  local _roll_snap="${BFR_SNAPSHOT_FILE:-${BFR_BEFORE_SNAPSHOT:-}}"
  case "${BFR_ROLL_TAG:-}" in ""|*[!A-Za-z0-9._-]*) _tag="$(date -u +%Y%m%dT%H%M%SZ)" ;; *) _tag="$BFR_ROLL_TAG" ;; esac
  _out="$_dir/updater-before-${_tag}.json"
  [ -n "$_roll_snap" ] && [ -n "$_out" ] && [ "$_roll_snap" = "$_out" ] && return 1
  _oc_proof_valid "$_out" && return 0
  command -v python3 >/dev/null 2>&1 || return 1
  for _cand in "$_root/scripts/consolidation-proof.py" \
               "${SKILLS_DIR:-}/scripts/consolidation-proof.py" \
               "${EXTRACTED_DIR:-}/scripts/consolidation-proof.py" \
               "${ONBOARDING_DIR:-}/scripts/consolidation-proof.py"; do
    [ -n "$_cand" ] && [ -f "$_cand" ] && { _py="$_cand"; break; }
  done
  [ -n "$_py" ] || return 1
  mkdir -p "$_dir" 2>/dev/null || return 1
  _rc=0
  OC_CONFIG="$_root" python3 -I "$_py" snapshot --out "$_out" >>"${LOG_FILE:-/dev/null}" 2>&1 || _rc=$?
  [ "$_rc" -eq 0 ] || return 1
  _oc_proof_valid "$_out" || return 1
  # W3: bound updater-before-* accumulation. Untagged runs stamp a new file
  # every run and nothing pruned them (tagged runs reuse one file). Keep
  # newest 3 updater snapshots BY NAME (lexical = chronological for the
  # timestamp form; a roll tag sorts by tag, never deleted mid-roll because
  # this file is the newest write). Roll-owned consolidation-before-* and
  # consolidation-proof-* are never touched. Best-effort, never fails.
  if [ -d "$_dir" ]; then
    _snap_keep=0
    while IFS= read -r -d '' _snap; do
      _snap_keep=$((_snap_keep + 1))
      [ "$_snap_keep" -le 3 ] && continue
      [ "$_snap" = "$_out" ] && continue
      rm -f -- "$_snap" 2>/dev/null || true
      echo "  [proof-snapshot] pruned stale updater snapshot $_snap (keep newest 3)"
    done < <(find "$_dir" -mindepth 1 -maxdepth 1 -type f -name 'updater-before-*.json' -print0 2>/dev/null | LC_ALL=C sort -rz)
  fi
  return 0
}
oc_convert_core_company() {
  local step="${1:-convert}" mode py cand out rc=0 word phase
  mode="${OC_CORE_COMPANY:-full}"
  [ "$mode" = "off" ] && return 0
  py=""
  for cand in \
    "${SKILLS_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${EXTRACTED_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py" \
    "${ONBOARDING_DIR:-}/23-ai-workforce-blueprint/scripts/core-company-convert.py"; do
    [ -n "$cand" ] && [ -f "$cand" ] && { py="$cand"; break; }
  done
  [ -n "$py" ] && command -v python3 >/dev/null 2>&1 || return 0

  # Fable F2: already-converted boxes skip consolidation entirely -- no
  # plan run, no snapshot, no convert. The marker is the converter's own
  # (core-v1/retired + receipt completed). check mode still plans, so a
  # human asking for the plan gets the plan.
  # k6: probe pending retired-folder catch-up ONCE (only on an already-
  # converted box); the skip gate and the catch-up branch share the answer.
  _cc_catchup_due="no"
  if [ "$mode" != "check" ] && declare -F _oc_already_converted >/dev/null 2>&1 \
     && [ "$(_oc_already_converted)" = "yes" ] \
     && declare -F _oc_retired_catchup_due >/dev/null 2>&1; then
    _cc_catchup_due="$(OC_CONVERTER_PY="$py" _oc_retired_catchup_due)"
  fi
  # k7 RECEIPT-GATE: a completed=false receipt beside a retired marker
  # (Monique: refused -- memory hash changed, marker done) reads
  # already=no AND half=no -- the dead zone the AND-gate above misses.
  # Catch-up needs no completed flag, so a retired marker + pending
  # shaped folders yields here too. _oc_already_converted itself is
  # UNCHANGED (other callers keep its strict meaning).
  _cc_marker_catchup_due="no"
  if [ "$mode" != "check" ] && [ "$_cc_catchup_due" != "yes" ] \
     && declare -F _oc_catchup_pending_with_retired_marker >/dev/null 2>&1; then
    _cc_marker_catchup_due="$(OC_CONVERTER_PY="$py" _oc_catchup_pending_with_retired_marker)"
    [ "$_cc_marker_catchup_due" = "yes" ] && _cc_catchup_due="yes"
  fi
  if [ "$mode" != "check" ] && declare -F _oc_already_converted >/dev/null 2>&1 \
     && [ "$(_oc_already_converted)" = "yes" ] \
     && { ! declare -F _oc_retired_sweep_due >/dev/null 2>&1 \
          || [ "$(_oc_retired_sweep_due)" != "yes" ]; } \
     && [ "$_cc_catchup_due" != "yes" ]; then
    _OC_CC_STATUS="consolidated"
    echo "  [core-company] already consolidated (converter marker + completed receipt) -- consolidation skipped"
    return 0
  fi
  # R1 retention: already-converted + due sweep falls through: the plan
  # below reads work (consolidated_now counts a due sweep), so --apply
  # runs and the converter sweep deletes >48h stamped folders.
  # R1 catch-up (k6): already-converted + pending shaped retired folders
  # falls through the same way (consolidated_now refuses while pending, so
  # the plan reads work). The catch-up branch below then runs ONLY the
  # retired-folder catch-up -- never a re-convert -- and records its word.
  if [ "$mode" != "check" ] && [ "$_cc_catchup_due" = "yes" ]; then
    # k7: same runner _content_current_exit uses (one catch-up
    # implementation). It records via _OC_CC_STATUS + oc_run_warn exactly
    # as the inline branch did; the full pass then latches
    # _CC_CONVERT_FATAL from that word at the WS20 site, unchanged.
    [ "$_cc_marker_catchup_due" = "yes" ] \
      && echo "  [core-company] retired marker + pending catch-up (receipt completed is not required) -- running catchup-retired only"
    _oc_run_retired_catchup "$py" || true
    return 0
  fi

  # The plan: no flag. Read the contract line's STATUS= word (see _oc_cc_field);
  # a line the tool does not print is "failed" (a missing word is never a pass).
  out="$(python3 "$py" 2>&1)" || rc=$?
  word="$(_oc_cc_field "$out" word)"
  # A word the tool does not print is `failed` (spec 3.0: never a pass). The
  # pre-contract tool (WS1 not merged yet) prints none, so every box is
  # correctly `failed` for a missing word rather than silently "already".
  [ -n "$word" ] || word="failed"
  _OC_CC_STATUS="$word"
  _OC_CC_LIVE="$(_oc_cc_field "$out" live)"
  _OC_CC_EXPECTED="$(_oc_cc_field "$out" expected)"

  if [ "$mode" = "check" ]; then
    echo "  [core-company] plan (check mode, nothing changed):"
    printf '%s\n' "$out" | sed 's/^/    /'
    return 0
  fi
  case "$word" in
    consolidated|not-applicable|added|retired)
      # Nothing to do (or a canary phase already did its job). A non-zero exit
      # that this word does not explain is recorded failed (spec 3.0: word/exit
      # disagree -> failed), mirroring the apply branch below; the status word
      # is remapped so the CANARY-R6-M3 latch at the call site can see it.
      if [ "$rc" -ne 0 ]; then
        oc_run_warn core-company "failed" "plan STATUS=$word but exit rc=$rc (expects 0): $(printf '%s\n' "$out" | tail -1)"
        echo "  ⚠ [core-company] plan said STATUS=$word but exited rc=$rc -- recorded failed; roll continues" >&2
        _OC_CC_STATUS="failed"
      else
        # C2R: already consolidated still needs a before snapshot taken
        # before any convert (N1O: updater-owned updater-before-* file;
        # the roll ready-check snapshot consolidation-before-<tag>.json is
        # the roll tool's own and is never written by the updater).
        # ponytail: snapshot only, no convert. Upgrade: drop when roll START
        # snapshot is proven to always land (installed-tool lag guard).
        if declare -F _oc_proof_snapshot_before_convert >/dev/null 2>&1; then
          if ! _oc_proof_snapshot_before_convert; then
            oc_run_warn core-company "proof-snapshot-failed" "consolidation-proof snapshot before convert failed; convert NOT applied (verify would stay UNREAD)"
          fi
        fi
        echo "  [core-company] ${word}"
      fi
      return 0 ;;
    work)
      if [ "$rc" -ne 0 ] && [ "$rc" -ne 1 ]; then
        oc_run_warn core-company "$word" "plan exit rc=$rc (word expects 1)"
        echo "  ⚠ [core-company] plan rc=$rc with STATUS=work -- nothing applied; roll continues" >&2
        return 0
      fi ;;
    refused|retire-pending|failed)
      # Contract words that mean "a proof or a precondition did not pass".
      # Nothing to apply here; one warning line, roll continues.
      oc_run_warn core-company "$word" "plan $(printf '%s\n' "$out" | tail -1)"
      echo "  ⚠ [core-company] plan reported STATUS=$word rc=$rc -- nothing applied; roll continues" >&2
      printf '%s\n' "$out" | sed 's/^/    /' >&2
      return 0 ;;
    *)
      # Spec 3.0: "A missing or unknown word is failed." The unknown word is
      # named in the detail; the recorded word is the contract's word. Remap
      # _OC_CC_STATUS too (CANARY-R6-M3): the literal unknown word must never
      # survive as the recorded status, even though the latch is default-deny.
      oc_run_warn core-company "failed" "unknown word '$word' rc=$rc: $(printf '%s\n' "$out" | tail -1)"
      echo "  ⚠ [core-company] plan reported STATUS=$word rc=$rc -- nothing applied; roll continues" >&2
      printf '%s\n' "$out" | sed 's/^/    /' >&2
      _OC_CC_STATUS="failed"
      return 0 ;;
  esac

  # BC1: the proof before-state, taken BEFORE --apply. A missing/invalid
  # snapshot blocks the convert (verify stays UNREAD forever) but never
  # stops the roll; the reason is named in the record, never silent.
  if declare -F _oc_proof_snapshot_before_convert >/dev/null 2>&1; then
    if ! _oc_proof_snapshot_before_convert; then
      _OC_CC_STATUS="proof-snapshot-failed"
      oc_run_warn core-company "proof-snapshot-failed" "consolidation-proof snapshot before convert failed; convert NOT applied (verify would stay UNREAD)"
      echo "  ⚠ [core-company] proof snapshot before convert failed -- convert NOT applied; roll continues" >&2
      return 0
    fi
  fi
  if [ "$mode" = "add" ]; then phase="add"; else phase="convert"; fi
  rc=0
  out="$(python3 "$py" --apply --phase "$phase" 2>&1)" || rc=$?
  word="$(_oc_cc_field "$out" word)"
  [ -n "$word" ] || word="failed"
  _OC_CC_STATUS="$word"
  _OC_CC_LIVE="$(_oc_cc_field "$out" live)"
  _OC_CC_EXPECTED="$(_oc_cc_field "$out" expected)"
  printf '%s\n' "$out" | sed 's/^/    /' >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  # A success word is only a success when the converter also exited 0. A
  # non-zero exit with STATUS=consolidated/added/retired is recorded failed
  # (never a clean-looking record).
  case "$word" in
    consolidated|added|retired)
      if [ "$rc" -ne 0 ]; then
        oc_run_warn core-company "failed" "apply STATUS=$word but exit rc=$rc (expects 0): $(printf '%s\n' "$out" | tail -1)"
        echo "  ⚠ [core-company] ${phase} reported STATUS=$word with rc=$rc -- recorded failed; roll continues" >&2
        printf '%s\n' "$out" | sed 's/^/    /' >&2
        _OC_CC_STATUS="failed"
        return 0
      fi ;;
  esac
  case "$word" in
    consolidated)
      # WS20-a: relay the converter's CLIENT-NOTE line (printed only on a first
      # consolidated run; refused / failed / second runs never print it) into
      # this update's completion note. Only after a clean exit 0.
      _OC_CC_CLIENT_NOTE="$(printf '%s\n' "$out" | sed -n 's/^CLIENT-NOTE: //p' | head -1)"
      echo "  [core-company] ${phase}: consolidated (live=${_OC_CC_LIVE:-?} expected=${_OC_CC_EXPECTED:-?})" ;;
    added)
      echo "  [core-company] ${phase}: added heads (live=${_OC_CC_LIVE:-?})" ;;
    retired)
      echo "  [core-company] ${phase}: retired (live=${_OC_CC_LIVE:-?})" ;;
    *)
      # Unknown apply word (or a known failure word): recorded failed, and the
      # status remapped like the plan branch (CANARY-R6-M3).
      oc_run_warn core-company "failed" "apply STATUS=$word rc=$rc: $(printf '%s\n' "$out" | tail -1)"
      echo "  ⚠ [core-company] ${phase} reported STATUS=$word rc=$rc -- roll continues" >&2
      printf '%s\n' "$out" | sed 's/^/    /' >&2
      _OC_CC_STATUS="failed" ;;
  esac
  return 0
}

# FINAL-C8 (Mac): run the single conversion once before a pre-convert skill
# gate exit, so the converter's completion marker (its receipt) never depends
# on a later content gate. The normal path is unchanged: gates pass, the call
# at the WS20 step-6 site after the Command Center refresh runs the converter
# exactly once. A gate that fails first exits 1 as before; this helper only
# moves the convert ahead of that exit (once-guarded, never twice). It never
# changes the gate verdict or its exit code, and it never un-writes a marker
# a successful convert already wrote.
_C8_CONVERT_DONE=0
_c8_convert_before_gate_exit() {
  [ "${_C8_CONVERT_DONE:-0}" = "1" ] && return 0
  _C8_CONVERT_DONE=1
  oc_convert_core_company convert || true
  oc_dec8_record_cc_from_call || true
  return 0
}

# ROW-A15 (WS19-c / WS20-f): the own-files step, after the conversion. WS19's
# core_files.py keeps each agent's IDENTITY.md at most 1,200 characters (head
# SOUL 1,800, CEO SOUL 3,000, a new head's MEMORY 1,500) so the bootstrap loads
# quickly, and sets the CEO's control settings and the seven subagent tools.
# Same contract as every other step: check first, apply only when there is
# work, one status word into the run record, never stops the roll. The cause of
# the 380,000-character files (the shared-files step appending a copy of the
# shared AGENTS.md into IDENTITY.md on every roll) is fixed in the step above;
# this step shrinks what earlier rolls already grew.
oc_core_files() {
  local py="" cand out rc=0 word
  for cand in \
    "${SKILLS_DIR:-}/23-ai-workforce-blueprint/scripts/core_files.py" \
    "${EXTRACTED_DIR:-}/23-ai-workforce-blueprint/scripts/core_files.py" \
    "${ONBOARDING_DIR:-}/23-ai-workforce-blueprint/scripts/core_files.py"; do
    [ -n "$cand" ] && [ -f "$cand" ] && { py="$cand"; break; }
  done
  [ -n "$py" ] && command -v python3 >/dev/null 2>&1 || return 0

  out="$(python3 "$py" --check 2>&1)" || rc=$?
  word="$(printf '%s\n' "$out" | grep '^CORE-FILES: over=' | tail -1)"
  if [ "$rc" -eq 0 ]; then
    echo "  [core-files] nothing to change (${word:-no counter line})"
    return 0
  fi
  if [ "$rc" -ne 1 ]; then
    oc_run_warn core-files "failed" "check rc=$rc ${word:-}"
    echo "  ⚠ [core-files] check rc=$rc -- recorded failed; roll continues" >&2
    return 0
  fi
  printf '%s\n' "$out" | sed 's/^/    /' >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true

  rc=0
  out="$(python3 "$py" --apply 2>&1)" || rc=$?
  word="$(printf '%s\n' "$out" | grep '^CORE-FILES: over=' | tail -1)"
  printf '%s\n' "$out" | sed 's/^/    /' >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  case "$rc" in
    0) echo "  [core-files] applied (${word:-no counter line})" ;;
    2) oc_run_warn core-files "refused" "${word:-}"
       echo "  ⚠ [core-files] refused (a safety proof failed, nothing changed) -- roll continues" >&2 ;;
    4) oc_run_warn core-files "failed" "${word:-}"
       echo "  ⚠ [core-files] failed (a write could not be verified) -- roll continues" >&2 ;;
    *) oc_run_warn core-files "failed" "apply rc=$rc ${word:-}"
       echo "  ⚠ [core-files] apply rc=$rc -- recorded failed; roll continues" >&2 ;;
  esac
  return 0
}

# FR2 (2026-12-06, Trevor: "number 2 yes do it") -- oc_restore_dept_tools_md
# OpenClaw's `doctor --fix` (any run: oc-atomic-upgrade.sh --upgrade or
# --rebind-workspaces, or a hand-run doctor) merges every agent's TOOLS.md into
# its AGENTS.md under "### Local notes (migrated from TOOLS.md)", archives the
# original to <state-dir>/backups/tools-md-migration/<agentId>-<sha256>.md and
# usually deletes TOOLS.md. On a department that pastes the ~30 KB shared
# TOOLS.md into AGENTS.md (operator Mac mini 2026-12-06: 137 KB -> 168 KB; a
# Docker client box lost TOOLS.md in 10 folders). scripts/restore-dept-tools-md.py
# undoes it for DEPARTMENT agents only: TOOLS.md back as its own file from the
# sha-verified archive copy whose exact text is found under that heading, and
# AGENTS.md back to the box's canonical template (or, when anything other than
# template text is left, to exactly what it was before doctor; link_shared_core_files
# below then rebuilds it under its own rulebook). Never the main/canonical
# workspace, never a non-department agent. Idempotent. Runs right after the
# ten-department step (where a roll's doctor runs) and before the shared-core
# unification; non-fatal, the roll continues.
oc_restore_dept_tools_md() {
  local py cand rc=0 out canon_args=()
  py=""
  for cand in \
    "${EXTRACTED_DIR:-}/scripts/restore-dept-tools-md.py" \
    "${ONBOARDING_DIR:-}/scripts/restore-dept-tools-md.py" \
    "${OC_CONFIG:-$HOME/.openclaw}/scripts/restore-dept-tools-md.py"; do
    if [ -n "$cand" ] && [ -f "$cand" ]; then py="$cand"; break; fi
  done
  if [ -z "$py" ]; then
    echo "  [tools-md-restore] restore-dept-tools-md.py not found -- skipped"
    return 0
  fi
  command -v python3 >/dev/null 2>&1 || { echo "  [tools-md-restore] python3 unavailable -- skipped"; return 0; }
  if ! oc_resolve_workspace_announced "tools-md-restore canonical AGENTS.md/TOOLS.md"; then
    echo "  [tools-md-restore] canonical workspace unresolved -- skipped (nothing written)" >&2
    return 0
  fi
  # K1: pin the given box root explicitly; restore-dept-tools-md.py
  # otherwise falls back to /data or ~/.openclaw (real home).
  canon_args=(--canon-dir "$OC_WS_RESOLVED" --oc-root "${OC_CONFIG:-$HOME/.openclaw}")
  out="$(python3 -I "$py" --apply "${canon_args[@]}" 2>&1)" || rc=$?
  printf '%s\n' "$out"
  printf '%s\n' "$out" >> "${LOG_FILE:-/dev/null}" 2>/dev/null || true
  case "$rc" in
    0) : ;;
    3) echo "  ⚠ [tools-md-restore] some department workspaces were left as they were (conflict or write failure, named above). Roll continues." >&2 ;;
    *) echo "  ⚠ [tools-md-restore] returned rc=$rc (see above). Roll continues." >&2 ;;
  esac
  return 0
}

oc_assert_no_dangling_skill_links() {
  # F-05 step 5: after the per-skill copy, the installed skills tree must have
  # ZERO dangling links. A dangling link is a skill file the agent will fail to
  # open; it must fail the step, not pass silently.
  local skills="${SKILLS_DIR:-${OC_ROOT:-$HOME/.openclaw}/skills}"
  [ -d "$skills" ] || return 0
  local dangling
  dangling="$(find "$skills" -type l ! -exec test -e {} \; -print 2>/dev/null || true)"
  if [ -n "$dangling" ]; then
    echo "  ✗ [skills] dangling links in the installed skills tree:" >&2
    printf '%s\n' "$dangling" | sed 's/^/    /' >&2
    return 1
  fi
  echo "  ✓ [skills] no dangling links in $skills"
  return 0
}

main() {
  # ----------------------------------------------------------
  # U001 — MUTEX (MUST stay the first action in main): take the global
  # update lock before anything else runs, then retire any legacy
  # Sunday crontab entry that would double-fire with the OpenClaw cron.
  # ----------------------------------------------------------
  acquire_update_lock
  trap oc_update_exit_trap EXIT
  oc_install_signal_traps
  retire_legacy_sunday_crontab

  # ----------------------------------------------------------
  # SECURITY/PRIVACY (v20.0.9) — MAINTENANCE-SILENT for the WHOLE roll. A fleet
  # ----------------------------------------------------------
  # SECURITY/PRIVACY (v20.0.9) — MAINTENANCE-SILENT for the WHOLE roll. A fleet
  # roll / skill update is inherently MAINTENANCE: no step may push an internal
  # notification to a client chat. Export OPENCLAW_MAINTENANCE_SILENT=1 for the
  # entire duration of this run so EVERY subprocess it spawns inherits it —
  # migrate-existing-workforce.sh (which runs qc-completeness.sh at its Step 5)
  # AND the embedded qc-completeness.sh call later in this function.
  # qc-completeness.sh treats this as a HARD send-suppression gate that is
  # INDEPENDENT of any box's chat/account config, so a box whose operator-
  # escalation chat is mis-pointed at the client still cannot leak the QC gap
  # table during a roll. It gates NOTIFICATION only, never what QC computes.
  # ----------------------------------------------------------
  export OPENCLAW_MAINTENANCE_SILENT=1

  # ----------------------------------------------------------
  # Parse CLI args: --only "05,06,35" installs only those skill folders
  # (number prefix matches skill folder name prefix)
  # ----------------------------------------------------------
  ONLY_SKILLS=""
  # OCT4 issue #10: default FULL path (shared tail runs); --onboarding-only
  # narrows to onboarding alone (see the flag's help entry below).
  ONBOARDING_ONLY="${ONBOARDING_ONLY:-0}"
  # TRAP 1: the 2026.7.1 relic pre-clear is OPT-IN ONLY (see preclear_2026_7_1
  # above for why: this updater performs no OpenClaw binary upgrade).
  PRECLEAR_MODE=""
  if [ "${OPENCLAW_PRECLEAR_2026_7_1:-0}" = "1" ]; then
    PRECLEAR_MODE="apply"
  fi
  # Standalone legacy-`agents.list` run (--agents-list-check/--agents-list-migrate).
  # Empty = not standalone; the gate still runs automatically inside the roll.
  AGENTS_LIST_STANDALONE=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --only)
        shift
        ONLY_SKILLS="${1:-}"
        ;;
      --only=*)
        ONLY_SKILLS="${1#--only=}"
        ;;
      --preclear-check)
        PRECLEAR_MODE="check"
        ;;
      --preclear-2026-7-1)
        PRECLEAR_MODE="apply"
        ;;
      # Legacy `agents.list` gate, run standalone. The gate ALSO runs
      # automatically on every roll (see the call in main() below) -- these
      # flags exist to inspect or migrate a box on its own, before a version
      # change, without performing a skill update.
      --agents-list-check)
        AGENTS_LIST_STANDALONE="check"
        ;;
      --agents-list-migrate)
        AGENTS_LIST_STANDALONE="migrate"
        ;;
      # OCT4 issue #10: run ONLY the onboarding part of this updater and skip
      # the shared tail (repair runner + health gate). The narrow case: a roll
      # driver that runs the repairs as its own explicit stage, or an operator
      # debugging one layer. The DEFAULT (no flag) is the FULL path — every
      # route (this updater run on its own, force-update.sh, the Sunday update,
      # the operator roll) runs onboarding -> 999-setup (if installed) ->
      # Command Center at its pinned tag -> repair runner -> health gate, so a
      # one-front-door update can never quietly skip a stage again.
      --onboarding-only)
        ONBOARDING_ONLY=1
        ;;
      --help|-h)
        echo "Usage: update-skills.sh [--only \"05,06,35\"] [--preclear-check | --preclear-2026-7-1]"
        echo "                        [--agents-list-check | --agents-list-migrate] [--check]"
        echo "  --check       (alias --prereqs-check) Report whether python3 can import jsonschema (needed by"
        echo "                Skills 49, 71, 78-83, 44, 38). Installs nothing. Exit 0 = present, 2 = flagged."
        echo "  --only LIST   Install only skill folders whose number prefix matches LIST (comma-separated)"
        echo "                Example: --only \"05,06,36\" installs only skills 05-ghl-setup, 06-ghl-install-pages, 36-ghl-mcp-setup"
        echo "  (no flag)     Install/update all skills"
        echo ""
        echo "  --preclear-check       Report whether this box carries OpenClaw 2026.7.1 startup-gate"
        echo "                         relics (~/.clawdbot, plugins/installs.json) and whether they are"
        echo "                         SAFE to move. Never moves anything. Exit 3 = live, needs a human."
        echo ""
        echo "  --agents-list-check    Report whether this box's openclaw.json still carries the LEGACY"
        echo "                         \`agents.list\` array. Never changes anything. Exit 3 = present."
        echo "                         This is the pre-flight to run against every box BEFORE moving any"
        echo "                         of them onto a new OpenClaw build."
        echo "  --agents-list-migrate  Delegates to scripts/oc-atomic-upgrade.sh --upgrade, which is the"
        echo "                         only procedure that can do this safely: it STOPS the gateway (and"
        echo "                         proves it stopped), installs the new build, rewrites the config"
        echo "                         from \`agents.list\` to \`agents.entries\`, verifies the rewrite is"
        echo "                         lossless against the NEW schema, restarts, and proves the gateway"
        echo "                         STAYS up -- rolling back binary AND config on any failure."
        echo "                         NOTE: \`openclaw doctor --fix\` does NOT perform this migration."
        echo "                         Measured on 12 boxes: config SHA-256 identical before and after."
        echo "                         (The detector also runs automatically on every normal update run,"
        echo "                         where it reports and does not block.)"
        echo ""
        echo "  --onboarding-only      Run ONLY the onboarding stage: skip the shared tail this"
        echo "                         updater runs by default after onboarding converges (999-setup"
        echo "                         refresh if installed, the repair runner, the library-standard"
        echo "                         health gate). The rare narrow case for a roll driver that runs"
        echo "                         those stages itself. The DEFAULT runs the FULL path."
        echo ""
        echo "  --preclear-2026-7-1    Same detection, then rename the relics (never deletes) -- but ONLY"
        echo "                         if nothing on this box still depends on .clawdbot. Exit 3 = refused."
        echo "                         Needed only immediately before an OpenClaw binary roll to 2026.7.1;"
        echo "                         a normal update run performs no binary upgrade and does not need it."
        exit 0
        ;;
    esac
    shift || true
  done

  # TRAP 1: pre-clear runs standalone and exits -- it is a pre-roll maintenance
  # action, not part of a skill update. Exit 3 propagates "REFUSED / needs a
  # human" to whatever fleet driver invoked it, so a roll halts loudly instead
  # of proceeding to a version bump that would down the box.
  if [ -n "$PRECLEAR_MODE" ]; then
    local _pc_rc=0
    preclear_2026_7_1 "$PRECLEAR_MODE" || _pc_rc=$?
    exit "$_pc_rc"
  fi

  # Standalone legacy-`agents.list` run: inspect (or migrate) this box and exit
  # WITHOUT performing a skill update. This is the pre-flight a fleet driver runs
  # against every box BEFORE it moves any of them onto a new OpenClaw build.
  # Exit 3 = REFUSED / needs a human (same contract as the pre-clear above).
  if [ -n "$AGENTS_LIST_STANDALONE" ]; then
    local _al_rc=0
    agents_list_gate "$AGENTS_LIST_STANDALONE" || _al_rc=$?
    exit "$_al_rc"
  fi

  # ============================================================
  # OCT4 issue #10 — ONE FRONT DOOR: the shared tail. Every route runs
  # onboarding (this script) -> 999-setup (if installed) -> Command Center at
  # its pinned tag -> repair runner -> health gate. The Command Center refresh
  # below (run-full-install.sh --update-only / bootstrap, per cc-compat.json)
  # already runs inside this updater; the stage this file ADDS is the shared
  # repair-runner + health-gate tail from shared-utils/lib-frontdoor.sh, which
  # runs AFTER everything above has converged (content current, stamp written,
  # latches settled). --onboarding-only skips exactly that tail.
  # Failure semantics: the tail is reported on the updater's own exit codes —
  #   health-gate FAIL       -> exit 2 (content current, infrastructure needs
  #                             attention: the box was updated; the operator
  #                             sees the gate verdict in the roll summary and
  #                             the route's snapshot/rollback is the Sunday +
  #                             operator rolls' own machinery)
  #   tail could not RUN at  -> exit 1 (the front door itself is broken; never
  #                             report a half-gated run as success)
  #   incomplete-gaps /      -> exit 0 (reported loudly in the log; the callee
  #   ran-with-notes            scripts simply are not on this box yet — the
  #                             release that ships them lands through THIS
  #                             same updater)
  # ============================================================
  # SKILLS_DIR must exist before the front-door block expands it: under
  # `set -u` an unassigned SKILLS_DIR aborted every run right after
  # "[lock] acquired" (v25.3.17). Re-resolved below once the front door has
  # exported OPENCLAW_ROOT, exactly as before.
  SKILLS_DIR=$(discover_skills_dir)
  if [ "${ONBOARDING_ONLY:-0}" = "1" ]; then
    echo "  [--onboarding-only] skipping the shared tail (repair runner + health gate)"
    fd_rc=0
  else
    _FRONTDOOR_LIB=""
    for _fd_cand in "$_SCRIPT_DIR/shared-utils/lib-frontdoor.sh" \
                    "$SKILLS_DIR/shared-utils/lib-frontdoor.sh"; do
      if [ -f "$_fd_cand" ]; then _FRONTDOOR_LIB="$_fd_cand"; break; fi
    done
    _FRONTDOOR_STAGE_PY=""
    for _fd_cand in "$_SCRIPT_DIR/shared-utils/oct4_frontdoor.py" \
                    "$SKILLS_DIR/shared-utils/oct4_frontdoor.py"; do
      if [ -f "$_fd_cand" ]; then _FRONTDOOR_STAGE_PY="$_fd_cand"; break; fi
    done
    # agent-pull-fix: R2 — a MISSING or OLD shared stage is REFRESHED from main,
    # never an immediate fatal exit: the library health gate must never block the
    # very download that fixes it. "Old" = the pair carries no fetch stamp for
    # this updater's ONBOARDING_VERSION, or no longer exposes the API called
    # below (an older copy predates it).
    _FD_STAMP=""
    for _fd_cand in "$SKILLS_DIR/shared-utils/.frontdoor-fetched-version" \
                    "$_SCRIPT_DIR/shared-utils/.frontdoor-fetched-version"; do
      if [ -f "$_fd_cand" ]; then _FD_STAMP="$_fd_cand"; break; fi
    done
    _fd_need_fetch=0
    { [ -n "$_FRONTDOOR_LIB" ] && [ -n "$_FRONTDOOR_STAGE_PY" ]; } || _fd_need_fetch=1
    [ "$(cat "${_FD_STAMP:-/nonexistent}" 2>/dev/null || true)" = "$ONBOARDING_VERSION" ] || _fd_need_fetch=1
    { [ -n "$_FRONTDOOR_LIB" ] && grep -q 'frontdoor_run_stage' "$_FRONTDOOR_LIB" 2>/dev/null; } || _fd_need_fetch=1
    { [ -n "$_FRONTDOOR_STAGE_PY" ] && grep -q 'run_full_stage' "$_FRONTDOOR_STAGE_PY" 2>/dev/null; } || _fd_need_fetch=1
    if [ "$_fd_need_fetch" = "1" ]; then
      _fd_dest="$SKILLS_DIR/shared-utils"
      if ! { mkdir -p "$_fd_dest" 2>/dev/null && [ -w "$_fd_dest" ]; }; then
        _fd_dest="$_SCRIPT_DIR/shared-utils"
        mkdir -p "$_fd_dest" 2>/dev/null || true
      fi
      echo "  ℹ [FRONT DOOR] shared stage missing or stale — fetching lib-frontdoor.sh + oct4_frontdoor.py from ${RELEASE_REF:-main}..."
      _fd_fetch_ok=1
      for _fd_name in lib-frontdoor.sh oct4_frontdoor.py; do
        _fd_tmp="$_fd_dest/.${_fd_name}.tmp.$$"
        if curl -fsSL --max-time 30 \
             "https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF:-main}/shared-utils/${_fd_name}" \
             -o "$_fd_tmp" 2>/dev/null && [ -s "$_fd_tmp" ]; then
          mv -f "$_fd_tmp" "$_fd_dest/$_fd_name" 2>/dev/null || _fd_fetch_ok=0
        else
          rm -f "$_fd_tmp" 2>/dev/null || true
          _fd_fetch_ok=0
        fi
      done
      if [ "$_fd_fetch_ok" = "1" ]; then
        printf '%s\n' "$ONBOARDING_VERSION" > "$_fd_dest/.frontdoor-fetched-version" 2>/dev/null || true
        [ -f "$_fd_dest/lib-frontdoor.sh" ] && _FRONTDOOR_LIB="$_fd_dest/lib-frontdoor.sh"
        [ -f "$_fd_dest/oct4_frontdoor.py" ] && _FRONTDOOR_STAGE_PY="$_fd_dest/oct4_frontdoor.py"
      else
        echo "  ⚠ [FRONT DOOR] could not fetch the shared stage from main (offline or rate-limited)." >&2
      fi
    fi
    if [ -z "$_FRONTDOOR_LIB" ] || [ -z "$_FRONTDOOR_STAGE_PY" ]; then
      echo "FATAL: the one-front-door shared stage is missing from this checkout" >&2
      echo "       (looked for shared-utils/lib-frontdoor.sh + shared-utils/oct4_frontdoor.py" >&2
      echo "       beside this script and in $SKILLS_DIR/shared-utils)." >&2
      echo "       Refusing to report an ungated update as success. Re-run from a complete" >&2
      echo "       release bundle (curl -fsSL <main>/update-skills.sh | bash)." >&2
      fd_rc=1
    else
      # OpenClaw root for the callee scripts' platform resolution: the SAME
      # shared /data-else-HOME resolver the other repo scripts reuse (sourced
      # from the freshly-installed tree when available), with the identical
      # inline fallback so behavior is unchanged either way.
      for _fd_cand in "$_SCRIPT_DIR/shared-utils/resolve-oc-root.sh" \
                      "$SKILLS_DIR/shared-utils/resolve-oc-root.sh"; do
        if [ -f "$_fd_cand" ]; then source "$_fd_cand"; break; fi
      done
      # K1: capture a caller GIVEN pin BEFORE the resolver runs. The resolver
      # only honours an existing-directory pin; a pin naming a copy root that
      # is not a dir yet, or OC_CONFIG-only, must not silently widen to the
      # live $HOME/.openclaw for the 999/frontdoor steps below.
      _FD_GIVEN_PIN="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
      declare -F resolve_oc_root >/dev/null 2>&1 && OC_ROOT="$(resolve_oc_root)" || true
      OC_ROOT="${OC_ROOT:-$HOME/.openclaw}"; [ -d "/data/.openclaw" ] && OC_ROOT="/data/.openclaw"
      export OPENCLAW_ROOT="$OC_ROOT"
      [ -n "${_FD_GIVEN_PIN:-}" ] && export OPENCLAW_ROOT="$_FD_GIVEN_PIN" OC_ROOT="$_FD_GIVEN_PIN" OC_CONFIG="$_FD_GIVEN_PIN"
      source "$_FRONTDOOR_LIB"
      # 999-setup first where it is already installed: the same guard-fenced
      # refresh the roll's runner performs (pull --ff-only in a checkout whose
      # origin is trevorotts1/999-setup, local changes never overwritten), then
      # its skill links. Never installs 999 on a box that does not have it.
      _FD_999_NOTE=""
      if declare -F frontdoor_update_999 >/dev/null 2>&1; then
        frontdoor_update_999 || _FD_999_NOTE=" (999 refresh reported a failure — see above)"
      fi
      # FULL-READ GUARD, Claude Code / claude-nine side (Trevor's order 2026-11-12): right after the
      # 999 checkout is refreshed, run its narrow installer so the PreToolUse hook reaches
      # ~/.claude-nine on this roll. Mac boxes only. A missing script, checkout or ~/.claude-nine is a
      # logged no-op; nothing here can fail the roll. One PASS/FAIL line is printed.
      if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
        # K1: bound home for the 999 full-read-guard block. When a box root
        # pin was given and its bound home differs from $HOME (including a
        # HOME retarget by frontdoor_update_999 above), search + --root
        # follow the bound home, never the live $HOME/.claude-nine.
        _FRG_HOME="$HOME"
        _FRG_PIN="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
        if [ -n "$_FRG_PIN" ]; then
          case "$_FRG_PIN" in
            */.openclaw) _FRG_HOME="$(dirname "$_FRG_PIN")" ;;
            *) _FRG_HOME="$_FRG_PIN" ;;
          esac
          _FRG_HOME_R="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$_FRG_HOME" 2>/dev/null)" \
            && [ -n "$_FRG_HOME_R" ] || _FRG_HOME_R="$_FRG_HOME"
          _FRG_PROC_R="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" \
            && [ -n "$_FRG_PROC_R" ] || _FRG_PROC_R="$HOME"
          if [ "$_FRG_HOME_R" != "$_FRG_PROC_R" ]; then
            echo "full-read-guard (999): box root pin $_FRG_PIN (bound home $_FRG_HOME) — targeting $_FRG_HOME/.claude-nine, not live $HOME/.claude-nine"
          else
            _FRG_HOME="$HOME"
          fi
        fi
        _FRG_999_SCRIPT=""
        for _frg_c in "$_FRG_HOME/999-setup" "$_FRG_HOME/Documents/999-setup" "$_FRG_HOME/999-setup-clean" "$_FRG_HOME/.claude-nine/../999-setup"; do
          if [ -f "$_frg_c/.claude/skills/hook-skill/scripts/macos/install.sh" ]; then
            _FRG_999_SCRIPT="$_frg_c/.claude/skills/hook-skill/scripts/macos/install.sh"; break
          fi
        done
        if [ -z "$_FRG_999_SCRIPT" ]; then
          echo "full-read-guard (999): no-op, 999 checkout has no hook-skill/scripts/macos/install.sh"
        elif [ ! -d "$_FRG_HOME/.claude-nine" ]; then
          echo "full-read-guard (999): no-op, $_FRG_HOME/.claude-nine does not exist on this box"
        elif bash "$_FRG_999_SCRIPT" --only full-read-guard --root "$_FRG_HOME/.claude-nine" >>"$LOG_FILE" 2>&1; then
          echo "full-read-guard (999): PASS installed into $_FRG_HOME/.claude-nine"
        else
          echo "full-read-guard (999): FAIL installer returned non-zero (advisory, roll continues; see $LOG_FILE)"
        fi
        unset _FRG_999_SCRIPT _frg_c _FRG_HOME _FRG_PIN _FRG_HOME_R _FRG_PROC_R
      fi
      if frontdoor_run_stage "$_FRONTDOOR_STAGE_PY"; then
        case "$FRONTDOOR_STATUS" in
          ok)          echo "  ✓ [FRONT DOOR] repairs + health gate: clean" ;;
          ran-with-notes) echo "  ⚠ [FRONT DOOR] repairs + health gate: ran with notes (see above)" ;;
          incomplete-gaps) echo "  ℹ [FRONT DOOR] stage scripts not installed on this box yet (known gap, reported — not a failure)" ;;
        esac
        echo "${FRONTDOOR_JSON:-{\"frontdoor\":{\"status\":\"$FRONTDOOR_STATUS\"}}}" \
          > "${OC_ROOT:-$HOME/.openclaw}/fleet-refresh/.frontdoor-last.json" 2>/dev/null || true
        fd_rc=0
      else
        case "$FRONTDOOR_STATUS" in
          gate-failed)
            echo "" >&2
            echo "  ============================================================" >&2
            echo "  FRONT DOOR: THE HEALTH GATE FAILED on this box." >&2
            echo "  Onboarding skills content IS current (the stamp stands); the" >&2
            echo "  box does NOT meet the library standard yet. Per-item verdicts" >&2
            echo "  are printed above. Nothing here was auto-rolled back: the" >&2
            echo "  Sunday and operator routes hold the snapshot/rollback machinery" >&2
            echo "  for this route; a manual route repairs by hand." >&2
            echo "  Exiting 2 = content current, infrastructure needs attention." >&2
            echo "  ============================================================" >&2
            echo "" >&2
            ;;
          gate-undetermined)
            echo "  ✗ [FRONT DOOR] the health gate could not decide this box (undetermined) — never read as a pass" >&2
            ;;
          failed)
            echo "  ✗ [FRONT DOOR] the shared stage itself failed to run — refusing to report success" >&2
            ;;
        esac
        rm -f "${OC_ROOT:-$HOME/.openclaw}/fleet-refresh/.frontdoor-last.json" 2>/dev/null || true
        fd_rc=2
      fi
    fi
  fi
  # CAN006 (fleet roll 20261019): this tail runs BEFORE the content install and
  # the manifest/stamp write below, so it judges the box's PREVIOUS tree. It used
  # to `exit` here -- a gate failure on the old tree (e.g. a department without a
  # director) aborted the update that ships the repair, leaving the stamp and
  # .onboarding-content-manifest.json at the old version (the roll then failed
  # role-library: "content manifest is for v27.1.29, not v27.1.36"). Latch the
  # verdict instead and re-run the stage after the install: frontdoor_final_verdict.
  _FD_EARLY_RC="$fd_rc"
  if [ "$fd_rc" -ne 0 ]; then
    echo "  ℹ [FRONT DOOR] verdict on the PRE-update tree was rc=$fd_rc -- continuing the install, the stage re-runs against the new tree before exit" >&2
  fi

  echo "============================================"
  echo "   OpenClaw Skills Updater (Mac)"
  echo "   Version: ${ONBOARDING_VERSION}"
  if [ -n "$ONLY_SKILLS" ]; then
    echo "   Mode: SELECTIVE -- only [$ONLY_SKILLS]"
  fi
  echo "============================================"
  echo ""

  # Discover skills directory
  SKILLS_DIR=$(discover_skills_dir)
  export SKILLS_DIR
  echo "  📂 Skills directory: $SKILLS_DIR"
  _OC_RUN_RECORD_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  _OC_RUN_RECORD_ARMED=1
  oc_run_record_write running "" || true

  # MERGE NOTE (PR #670 + PR #671): both of these landed at this exact spot,
  # independently, and for the SAME structural reason — every exit path below
  # this line is an `exit 0`, so anything that must reach an already-poisoned
  # or already-stamped box has to run here. Both are kept. Neither may be moved
  # below the UPDATE-PENDING prompt or the version gate.

  # SELF-HEAL the weekly cron's updater URL. See heal_weekly_cron_updater above
  # for the full rationale. This MUST stay above the UPDATE-PENDING prompt and
  # the version gate below -- both of them `exit 0`, and a box already poisoned
  # by the legacy updater is exactly the box that hits those early exits.
  heal_weekly_cron_updater

  # Reap the dead version-string manifest BEFORE any exit path below (the
  # pending-flag decline at "Update cancelled" and the already-up-to-date
  # no-op both exit 0 without reaching the sync). A box must be cleaned even
  # on a run that copies nothing. See reap_dead_skill_manifest() for why this
  # file is deleted rather than restamped.
  reap_dead_skill_manifest

  # LEGACY `agents.list` SCHEMA DETECTOR. See agents_list_gate() above for the
  # full rationale. Placement is load-bearing for the SAME reason as the two
  # calls immediately above: every exit path below this line is an `exit 0`, and
  # a box carrying `agents.list` is exactly an already-poisoned box that would
  # otherwise reach one of those early exits and never be inspected.
  #
  # ⚠️ A LEGACY CONFIG NO LONGER BLOCKS THIS ROLL, AND THAT IS THE FIX, NOT A
  # RELAXATION. The previous version exited 78 here on detection. Because this
  # updater installs no OpenClaw binary, that refusal prevented no crash — while
  # freezing the roll on 35 of 38 boxes, including the roll that delivers
  # scripts/oc-atomic-upgrade.sh (deliver_canonical_scripts_tree, below). The
  # gate was blocking the only delivery vehicle for its own remedy. In 'report'
  # mode the detector now warns loudly, writes a marker, and returns 0.
  #
  # WHAT STILL BLOCKS: a return of 3, which the detector reserves for the
  # genuinely UNKNOWN — an unparseable config, or no python3 to read it with. An
  # absence that cannot be proven is not an absence, and a box whose config does
  # not parse is not a box to keep writing to. That population is disjoint from
  # the 35: their configs parse fine, they simply carry the old key.
  #
  # The version-changing paths are where the real block lives now, and they fail
  # closed without the atomic procedure: the weekly `npm update -g openclaw`
  # cron (scripts/setup-weekly-update.sh) and the F1 remediations
  # (scripts/fleet-audit-remediate.sh, scripts/u126-remediate.sh).
  _AGENTS_LIST_RC=0
  agents_list_gate || _AGENTS_LIST_RC=$?
  if [ "$_AGENTS_LIST_RC" -ne 0 ]; then
    echo "FATAL: the \`agents.list\` schema detector could NOT READ this box's config (exit 78 / EX_CONFIG)." >&2
    echo "       This is the fail-closed path for an UNKNOWN, not for a known-legacy box." >&2
    echo "       Nothing was installed and no version stamp was written." >&2
    exit 78
  fi

  # REGISTRY-PARITY-CALL (pre). See registry_parity_gate() above for the full
  # rationale. Placement is load-bearing for the SAME reason as
  # agents_list_gate immediately above: this must run before ANY write this
  # updater makes, so the baseline snapshot reflects the box exactly as it
  # was found, not as this run has already started changing it. It ALSO
  # catches a box that arrives here ALREADY stripped (the absolute-floor
  # check does not need a 'post' phase to fire) -- a state the schema gate
  # above cannot see, because ABSENT is exactly what that gate calls "safe to
  # proceed."
  _REGISTRY_PARITY_RC=0
  registry_parity_gate pre || _REGISTRY_PARITY_RC=$?
  if [ "$_REGISTRY_PARITY_RC" -ne 0 ]; then
    echo "FATAL: registry-parity gate REFUSED this roll (exit 78 / EX_CONFIG) -- see the banner above." >&2
    echo "       Nothing was installed and no version stamp was written." >&2
    exit 78
  fi

  # WRITE PRE-FLIGHT. Placement is load-bearing: AFTER the two read-only gates
  # above (so their baseline still sees the box exactly as it was found) and
  # BEFORE every content step, every early exit and the version gate. A path
  # this run must write but cannot is a failure that belongs at the TOP of the
  # log, not as a python traceback in the middle of the CORE_UPDATES merge with
  # a passing content gate printed above it. See oc_assert_write_preflight.
  oc_assert_write_preflight

  # ----------------------------------------------------------
  # Catchup check: if last weekly cron check is older than 7 days,
  # surface a note so the user knows the Sunday cron may have missed.
  # ----------------------------------------------------------
  if [ -f "$SKILLS_DIR/.last-update-check" ]; then
    LAST_CHECK_TS=$(date -j -f "%Y-%m-%dT%H:%M:%SZ" "$(cat "$SKILLS_DIR/.last-update-check")" +%s 2>/dev/null || \
                    date -d "$(cat "$SKILLS_DIR/.last-update-check")" +%s 2>/dev/null || echo 0)
    NOW_TS=$(date +%s)
    if [ "$LAST_CHECK_TS" -gt 0 ]; then
      DAYS_SINCE=$(( (NOW_TS - LAST_CHECK_TS) / 86400 ))
      if [ "$DAYS_SINCE" -gt 7 ]; then
        echo "  ℹ️  Weekly Sunday check last ran ${DAYS_SINCE} days ago -- your machine may have been asleep."
        echo "      This manual run will catch up."
      fi
    fi
  fi

  # Check for UPDATE PENDING flag
  PENDING_FILE=$(check_update_pending)
  if [ -n "$PENDING_FILE" ]; then
    echo "  ⚠️  UPDATE PENDING flag found at: $PENDING_FILE"
    echo "      Review this file before updating: cat $PENDING_FILE"
    echo ""
    # TTY GUARD (v17.0.18): only prompt when stdin is an interactive terminal.
    # Non-interactive (cron / curl|bash / SSH pipe): auto-decline so the updater
    # can never hang on stdin during a re-roll. Interactive behaviour is unchanged.
    _PENDING_NONINTERACTIVE=0
    if [ -t 0 ]; then
      read -p "Continue with update? (y/N) " -n 1 -r
      echo
    else
      echo "  (non-interactive: no TTY — auto-declining the pending-flag prompt)"
      REPLY="N"
      _PENDING_NONINTERACTIVE=1
    fi
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
      echo "  Update cancelled."
      # agent-pull-fix: R3 — a non-interactive cancel exits with a DISTINCT code
      # (5) so cron/watchers can tell "declined for lack of a terminal" apart
      # from a successful no-op roll. An interactive "N" still exits 0.
      if [ "$_PENDING_NONINTERACTIVE" = "1" ]; then
        exit 5
      fi
      exit 0
    fi
  fi

  # Check current version
  CURRENT_VERSION=$(get_current_version)
  if [ -n "$CURRENT_VERSION" ]; then
    echo "  Current version: $CURRENT_VERSION"
    echo "  Latest version:  $ONBOARDING_VERSION"
    if [ "$CURRENT_VERSION" = "$ONBOARDING_VERSION" ]; then
      echo ""
      # TTY GUARD (v17.0.18): a re-roll at the SAME version always reaches this
      # prompt. Only prompt on an interactive terminal; non-interactively
      # auto-decline the force-reinstall and exit 0 (already up to date — a clean,
      # idempotent no-op) instead of hanging on stdin.
      if [ -t 0 ]; then
        read -p "Already up to date. Force re-install? (y/N) " -n 1 -r
        echo
      else
        # CONTENT-AWARE EXIT (fleet fix). A matching stamp is NOT evidence that
        # the installed content matches canonical. ONE string governs every
        # numbered skill tree (69 today, archived included) plus shared-utils/
        # and universal-sops/ — and neither of those two carries a version file
        # at all. Exiting here meant an arbitrarily
        # drifted box was never compared, never repaired, and still reported
        # success: the fleet-wide false-success path. We now continue far enough
        # to PULL the source and diff it against the box (see CONTENT RECHECK
        # below). If the content genuinely matches we exit 0 seconds later,
        # BEFORE anything is copied, wired, or restarted — the same clean
        # idempotent no-op as before, only now it is earned rather than assumed.
        echo "  (non-interactive: no TTY — stamp is current; verifying CONTENT before deciding)"
        _SAME_VERSION_RECHECK=1
        REPLY="Y"
      fi
      if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "  Update cancelled."
        exit 0
      fi
    fi
  else
    echo "  No previous version found -- fresh install"
  fi

  echo ""
  echo "  Downloading latest skills from GitHub..."

  # v10.15.18: clone instead of curl|unzip. Info-ZIP's `unzip` MANGLES UTF-8
  # filenames (the role-library has em-dash filenames like
  # `qc-specialist----sales.md` and `deep-research-role----openclaw-maintenance.md`)
  # and silently partial-writes them, so a zip-based update would drop or
  # corrupt those role docs. `git clone` preserves every filename byte-for-byte.
  TEMP_ZIP="/tmp/openclaw-onboarding-update.zip"
  TEMP_EXTRACT="/tmp/openclaw-onboarding-update"
  rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
  EXTRACTED_DIR=""

  if command -v git >/dev/null 2>&1; then
    if _release_clone_source "$TEMP_EXTRACT" 2>/dev/null; then
      # HARD verify the remote is exactly the intended repo (no leftover-clone mix-up)
      # ponytail: read stored remote.origin.url from clone .git/config directly, not `remote get-url` (which applies insteadOf rewrites and refuses offline-mirror clones whose stored origin is https); impostor stored origins still refused. Ceiling: cannot detect insteadOf redirection of transport - add get-url cross-check when offline proof no longer needs mirror.
      _origin="$(git config -f "$TEMP_EXTRACT/.git/config" --get remote.origin.url 2>/dev/null)"
      case "$_origin" in
        https://github.com/trevorotts1/openclaw-onboarding.git|https://github.com/trevorotts1/openclaw-onboarding)
          EXTRACTED_DIR="$TEMP_EXTRACT"
          # A2: capture source git SHA for content-manifest
          SRC_GIT_SHA="$(git -C "$TEMP_EXTRACT" rev-parse HEAD 2>/dev/null || echo "")"
          SRC_FROM_ZIP=0 ;;
        *)
          echo "ERROR: cloned remote ($_origin) is NOT trevorotts1/openclaw-onboarding -- refusing to use it."
          rm -rf "$TEMP_EXTRACT"; EXTRACTED_DIR="" ;;
      esac
    fi
  fi

  # Fallback ONLY if git is unavailable or the clone failed: zip + Mac-native
  # `ditto` (NOT Info-ZIP unzip) which handles UTF-8 filenames correctly.
  if [ -z "$EXTRACTED_DIR" ]; then
    echo "  (git clone unavailable/failed -- falling back to zip + ditto)"
    _release_zip_url="https://github.com/trevorotts1/openclaw-onboarding/archive/refs/heads/main.zip"
    if _release_is_sha "${RELEASE_REF:-main}"; then
      _release_zip_url="https://github.com/trevorotts1/openclaw-onboarding/archive/${RELEASE_REF}.zip"
    elif [ "${RELEASE_REF:-main}" != "main" ]; then
      _release_zip_url="https://github.com/trevorotts1/openclaw-onboarding/archive/refs/tags/${RELEASE_REF}.zip"
    fi
    curl -fSL --progress-bar "$_release_zip_url" -o "$TEMP_ZIP"
    rm -rf "$TEMP_EXTRACT"; mkdir -p "$TEMP_EXTRACT"
    if command -v ditto >/dev/null 2>&1; then
      ditto -x -k "$TEMP_ZIP" "$TEMP_EXTRACT" 2>/dev/null || true
    else
      unzip -qo "$TEMP_ZIP" -d "$TEMP_EXTRACT" 2>/dev/null || true
    fi
    if [ -d "$TEMP_EXTRACT/openclaw-onboarding-main" ]; then
      EXTRACTED_DIR="$TEMP_EXTRACT/openclaw-onboarding-main"
    else
      # v16.2.13: `| head -1` closes the pipe early → `find` can die with SIGPIPE
      # (rc 141) which `pipefail` promotes to the pipeline status; `|| true` keeps
      # the plain assignment from aborting the updater under `set -e` (the first
      # dir is still captured before the SIGPIPE).
      EXTRACTED_DIR=$(find "$TEMP_EXTRACT" -maxdepth 1 -mindepth 1 -type d | head -1 || true)
    fi
    # A2: zip fallback — no git SHA available; content-set hash still works
    SRC_GIT_SHA="zip-fallback-$(date -u +%Y%m%dT%H%M%SZ)"
    SRC_FROM_ZIP=1
  fi

  if [ -z "$EXTRACTED_DIR" ] || [ ! -d "$EXTRACTED_DIR" ]; then
    echo "ERROR: Could not obtain the latest skills (git clone + zip fallback both failed)"
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi

  # v10.15.48: canonical onboarding dir for the freshly-pulled repo. Root-level
  # scripts/ (apply-fleet-standards.sh, ghl-mcp-autostart.sh, the new
  # resume-onboarding wiring) live here. Previously $ONBOARDING_DIR was
  # referenced (fleet-standards call) but never set under `set -u` -- a latent
  # bug. Define it once here so every downstream script reference resolves.
  ONBOARDING_DIR="$EXTRACTED_DIR"
  export ONBOARDING_DIR

  # MOVE RETIRED "NN-name-ARCHIVED" SKILL FOLDERS OUT OF THIS BOX'S SKILLS FOLDER, ON EVERY ROLL.
  # OpenClaw rescans the skills folder constantly and logs an error for each folder
  # it cannot load (a retired skill's SKILL.md has no description: 234 errors per
  # folder in 13 hours on one client box). The repo no longer ships them; this
  # moves the copies older rolls left behind to <root>/retired-skills/ (the same
  # destination and naming as the retire block below; never deleted, never
  # overwritten). It sits HERE, before the CONTENT RECHECK early exit and outside
  # the per-version .wired-<version> sentinel, so a content-current re-roll moves
  # them too. Only exact ^[0-9]+-.*-ARCHIVED$ directories inside $SKILLS_DIR are
  # touched; non-fatal; idempotent.
  # Mac ~/.openclaw/skills, VPS /data/.openclaw/skills, Contabo /home/node/.openclaw/skills
  # all arrive here through discover_skills_dir -> $SKILLS_DIR.
  if [ -f "$EXTRACTED_DIR/scripts/remove-archived-skills.sh" ]; then
    bash "$EXTRACTED_DIR/scripts/remove-archived-skills.sh" "$SKILLS_DIR" \
      || echo "  ⚠ retired-skill folder cleanup incomplete (non-fatal); see the lines above" >&2
  else
    echo "  ⚠ scripts/remove-archived-skills.sh not in this bundle; retired skill folders not cleaned (non-fatal)" >&2
  fi

  # Skill 75 lip-sync prerequisites (mediapipe/opencv/numpy + face_landmarker.task).
  # Same shared module install.sh sources, so a fresh box and every fleet roll
  # run IDENTICAL ensure logic. Sourced here (inside main, after the extracted
  # tree is on disk) so ensure_lipsync_deps is defined for the post-stamp
  # convergence section below. Best-effort: a missing module is warned about at
  # the call site, never fatal.
  if [ "${OPENCLAW_LIPSYNC_DEPS_SOURCED:-0}" != "1" ] && [ -f "$ONBOARDING_DIR/shared-utils/lipsync-deps.sh" ]; then
    # shellcheck source=/dev/null
    LIPSYNC_DEPS_LIB_ONLY=1 source "$ONBOARDING_DIR/shared-utils/lipsync-deps.sh"
    export OPENCLAW_LIPSYNC_DEPS_SOURCED=1
  fi

  # scripts/ is outside SKILLS_DIR and therefore outside the numbered-skill
  # content manifest below. Deliver and verify it BEFORE the same-version
  # content-clean early exit; otherwise a box with current skills but a legacy
  # 22-file scripts allowlist would incorrectly no-op forever.
  _OC_SCRIPTS_DEST="$OC_CONFIG/scripts"
  # rc 0 = delivered+verified; rc 1 = real fatal (missing source / genuine
  # delivery failure on a writable dest); rc 2 = OWNERSHIP quirk (dest not
  # writable). Only rc 1 withholds the stamp. rc 2 DEGRADES: a root-owned
  # scripts dir must not fatal-abort the whole run one step before content +
  # stamp — the chown is surfaced loudly and applied box-side in the Reroll.
  _SCRIPTS_RC=0
  deliver_canonical_scripts_tree "$ONBOARDING_DIR/scripts" "$_OC_SCRIPTS_DEST" || _SCRIPTS_RC=$?
  if [ "$_SCRIPTS_RC" -eq 1 ]; then
    echo "FATAL: updater cannot continue with a partial scripts directory; success stamp withheld" >&2
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  elif [ "$_SCRIPTS_RC" -eq 2 ]; then
    export OC_SCRIPTS_DELIVERY_DEFERRED=1
    echo "  ⚠ scripts/ delivery DEFERRED (destination not writable — see the chown ACTION above). Continuing so an ownership quirk does not block skills content or the version stamp." >&2
  fi
  export OC_PERSISTENT_SCRIPTS_DIR="$_OC_SCRIPTS_DEST"
  # Retire-by-prune: the canonical delivery above is additive and re-delivers
  # the retired community-MCP resurrection scripts on EVERY roll (including
  # content-current re-rolls, which exit 0 before the wiring loop's retirement
  # transaction). Prune them from the destination NOW, after the copy. The
  # retirement tool and its path library/digest primitive stay (GHL-101 / B2):
  # the source checkout is deleted below, so --retire must survive without it.
  prune_retired_ghl_mcp_surfaces "$_OC_SCRIPTS_DEST" "$SKILLS_DIR/../platform"

  # UPF002/U1: stage extensions/ BEFORE the "# Cleanup" rm -rf "$TEMP_EXTRACT"
  # (the clone is gone by the time the plugin installers run near the end).
  _OC_EXT_STAGE="$OC_CONFIG/.extensions-stage"
  rm -rf "$_OC_EXT_STAGE"
  if [ -d "$ONBOARDING_DIR/extensions" ]; then
    mkdir -p "$_OC_EXT_STAGE" && cp -R "$ONBOARDING_DIR/extensions/." "$_OC_EXT_STAGE/" 2>/dev/null || true
  fi

  # FULL-READ GUARD (Trevor's order 2026-11-12): install + enable the full-read-guard plugin
  # on THIS roll. Runs HERE -- right after the extensions stage copy and ABOVE the
  # content-recheck `exit 0` -- so a content-current re-roll still picks it up. Uses the
  # RESOLVED OpenClaw root ($OC_CONFIG), never a hard-coded $HOME/.openclaw. Idempotent,
  # advisory-only (it can never fail this update), and a logged no-op when the plugin folder
  # is not in this release. Its "full-read-guard:" line goes to the roll log.
  _FRG_INSTALLER="$ONBOARDING_DIR/scripts/install-full-read-guard.sh"
  [ -f "$_FRG_INSTALLER" ] || _FRG_INSTALLER="$_OC_SCRIPTS_DEST/install-full-read-guard.sh"
  if [ -f "$_FRG_INSTALLER" ]; then
    bash "$_FRG_INSTALLER" --install --root "$OC_CONFIG" --source "$_OC_EXT_STAGE" 2>&1 | tee -a "$LOG_FILE" || true
  else
    echo "full-read-guard: ADVISORY install-full-read-guard.sh not in bundle -- skipped"
  fi

  # BURN GUARD: keep OpenClaw's weekly system-owned skill-collection-review crons OFF
  # (skills.workshop.autonomous.mode = propose where the build accepts it, else off; unset/auto are set, an explicit value the build accepts is kept; a stale propose is migrated).
  # Runs HERE — right after scripts/ is delivered and BEFORE the content-recheck
  # `exit 0` — so it runs on EVERY roll, including content-current re-rolls that
  # never reach the steps near the end of this file. Hot reload, backup only on
  # write, ADVISORY-only on any failure: it can never fail this update. Its
  # "burn-guard:" line is lifted into the fleet summary by fleet_refresh_runner.py.
  _BURN_GUARD="$_OC_SCRIPTS_DEST/ensure-burn-guard.sh"
  [ -f "$_BURN_GUARD" ] || _BURN_GUARD="$ONBOARDING_DIR/scripts/ensure-burn-guard.sh"
  if [ -f "$_BURN_GUARD" ]; then
    bash "$_BURN_GUARD" 2>>"$LOG_FILE" || true
  else
    echo "burn-guard: ADVISORY ensure-burn-guard.sh not in bundle — skipped"
  fi

  # SQLITE STORE CAP (FLEETFIX ONB-SQLITECAP): OpenClaw hard-codes 64 open SQLite stores in its
  # worker broker; every agent holds one, so a box with more than ~30 agents fails opens with
  # "SQLite worker store capacity reached" whenever the runtime reloads. This raises the cap in
  # the installed OpenClaw (the npm prefix the RUNNING gateway uses) by exact pattern match, or
  # sets database.sqlite.maxStores when the installed OpenClaw supports it. Refuses and changes
  # nothing when the installed files are not exactly what this version is known to carry. A
  # changed cap gets ONE gateway restart (healthz 200 within 5 minutes, else the files go back).
  # Runs on EVERY roll (before the content-recheck exit) and is ADVISORY: it never fails the
  # update. scripts/oc-atomic-upgrade.sh re-applies it after every OpenClaw upgrade it performs.
  # Report only: python3 oc-sqlite-store-cap.py --check
  _SQLITE_CAP="$_OC_SCRIPTS_DEST/oc-sqlite-store-cap.py"
  [ -f "$_SQLITE_CAP" ] || _SQLITE_CAP="$ONBOARDING_DIR/scripts/oc-sqlite-store-cap.py"
  # C2 (e): APPLY (not report-only). Prefer C5's script when present; always
  # run the inline replica too so a box whose bundled script predates
  # 2026.12.6 still gets maxStores:64 -> 200 on the live install. Before AND
  # after any OpenClaw upgrade this roll performs (the atomic path re-applies
  # after install; this roll applies before delegating and after return).
  _SQLITE_CAP_RC=0
  _oc_apply_store_cap_inline "${OC_CONFIG:-$HOME/.openclaw}" 2>&1 | tee -a "$LOG_FILE" || _SQLITE_CAP_RC=$?
  if [ -f "$_SQLITE_CAP" ] && command -v python3 >/dev/null 2>&1; then
    python3 "$_SQLITE_CAP" --root "$OC_CONFIG" 2>&1 | tee -a "$LOG_FILE" || _SQLITE_CAP_RC=$?
  else
    # Z21: inline success alone does not prove the live dist. Record rc=2 so
    # the atomic gate (which reruns the patcher) is the only adoption proof.
    echo "sqlitecap: WARNING C5 script not in bundle (or no python3); inline-only result is NOT adoption proof" >&2
    _SQLITE_CAP_RC=2
  fi
  [ "$_SQLITE_CAP_RC" -ne 0 ] && echo "sqlitecap: WARNING cap not positively proven (rc=$_SQLITE_CAP_RC) -- see lines above; an affected OpenClaw upgrade will be refused" >&2
  # WS20 step 1 record: the 200 limit step has now run (it is the first step).
  # QC2 fix: the advisory check above is "ran, outcome in log", never a proof
  # the cap is raised; the 200-store work is the atomic-upgrade step's.
  oc_dec8_record_existing_step agent-limit ok "sqlite store cap check ran (advisory; raise is oc-atomic-upgrade)"

  # QWEN SKILL COLLISION (VPS FIX 5, spec item 5): the three upstream qwen-mm
  # plugins all ship their skill in a folder named "skill", so OpenClaw keys
  # them all as skill "skill" and silently drops two. fix-qwen-skill-collision
  # .sh renames the video folders to the ONE canonical convention
  # (skill-video-edit / skill-video-memory; core keeps "skill") and repoints
  # the plugin manifests. Runs HERE -- before the content-recheck `exit 0` --
  # so every roll re-applies it after any plugin install or doctor-driven
  # re-clone this roll performed. LIMIT (stated honestly): a STANDALONE
  # `openclaw update repair` run by hand is the external OpenClaw binary -
  # no repo hook exists on it, this repo vendors no qwen plugin source to
  # pre-rename, and no repo script invokes it; the collision returns until
  # the NEXT roll re-renames. Idempotent (a clean tree is a no-op) and
  # ADVISORY-only: it can never fail this update. Resolved root ($OC_CONFIG)
  # only, never a hard-coded $HOME/.openclaw. Its "qwen-fix:" line is the
  # fleet-summary marker.
  _QWEN_FIX="$_OC_SCRIPTS_DEST/fix-qwen-skill-collision.sh"
  [ -f "$_QWEN_FIX" ] || _QWEN_FIX="$ONBOARDING_DIR/scripts/fix-qwen-skill-collision.sh"
  if [ -f "$_QWEN_FIX" ]; then
    OPENCLAW_ROOT="$OC_CONFIG" QWEN_FIX_SKIP_CONSENT=1 bash "$_QWEN_FIX" "$OC_CONFIG/extensions" >>"$LOG_FILE" 2>&1 && echo "qwen-fix: OK (skill-video-edit / skill-video-memory canonical; no-op when plugins absent)" || echo "qwen-fix: ADVISORY fix-qwen-skill-collision.sh reported a failure (see roll log) — update continues"
  else
    echo "qwen-fix: ADVISORY fix-qwen-skill-collision.sh not in bundle — skipped"
  fi

  # DELIVER THE CANONICAL LIBRARY BESIDE THE SCRIPTS TREE.
  #
  # deliver_canonical_scripts_tree above copies repo scripts/ to
  # $OC_CONFIG/scripts. lib-onboarding-state.sh lives at the REPO ROOT, not in
  # scripts/, so nothing on this path ever delivered it. Box-side, the shim
  # scripts/onboarding-state.sh and watchdog-onboarding-loop.sh looked for it at
  # "$SELF_DIR/.." -- i.e. $OC_CONFIG/lib-onboarding-state.sh -- which no step
  # has ever written. Result: the shim warned on every source and defined no
  # oc_* at all, and the watchdog found no wave-goal functions.
  #
  # ~/.openclaw/onboarding does hold a full repo copy, but install.sh writes it
  # ONCE at install and no later roll refreshes it, so it cannot be the delivery
  # path for a fix that has to reach boxes already in the field.
  #
  # Copying it NEXT TO the delivered scripts makes the "./lib-onboarding-state.sh"
  # candidate resolve on every box after the next roll. NON-FATAL by design: a
  # missing or unwritable copy degrades the onboarding gate, it must not abort a
  # roll that has already delivered skills.
  if [ -f "$ONBOARDING_DIR/lib-onboarding-state.sh" ]; then
    if cp -p "$ONBOARDING_DIR/lib-onboarding-state.sh" "$_OC_SCRIPTS_DEST/lib-onboarding-state.sh" 2>/dev/null; then
      echo "  ✓ lib-onboarding-state.sh delivered to $_OC_SCRIPTS_DEST"
      # RETIRE-BY-REFRESH the stale parent copy. Old installs left a Jun-11
      # ~/.openclaw/lib-onboarding-state.sh (OC_CONFIG default /data/.openclaw);
      # a "../lib" lookup from ~/.openclaw/scripts would land on it. Overwrite it
      # ONLY if it already exists (never create a new file there) so it can
      # never again differ from the delivered copy.
      _OC_PARENT_LIB="$(dirname "$_OC_SCRIPTS_DEST")/lib-onboarding-state.sh"
      if [ -f "$_OC_PARENT_LIB" ] && ! cmp -s "$_OC_PARENT_LIB" "$_OC_SCRIPTS_DEST/lib-onboarding-state.sh"; then
        cp -p "$_OC_SCRIPTS_DEST/lib-onboarding-state.sh" "$_OC_PARENT_LIB" 2>/dev/null \
          && echo "  ✓ refreshed stale $_OC_PARENT_LIB" \
          || echo "  ⚠ could not refresh stale $_OC_PARENT_LIB (beside-copy still wins)" >&2
      fi
    else
      echo "  ⚠ could not deliver lib-onboarding-state.sh to $_OC_SCRIPTS_DEST -- the onboarding gate will fall back to its other candidates (~/.openclaw/onboarding, ~/.openclaw/skills)." >&2
    fi
  else
    echo "  ⚠ lib-onboarding-state.sh absent from the pulled bundle ($ONBOARDING_DIR) -- onboarding gate oc_* functions will be unavailable box-side unless an older copy is still present." >&2
  fi

# The prune helper must exist before any delivery that can re-ship a retired
# surface. This assert sits OUTSIDE the block the portable-bootstrap test
# extracts, so deleting the helper fails a real roll loudly instead of being
# swallowed by the slice guard below.
if ! declare -F prune_retired_ghl_mcp_surfaces >/dev/null 2>&1; then
    echo "FATAL: community-MCP retirement prune helper is missing; refusing to deliver scripts that could resurrect it" >&2
    exit 9
fi

# Platform helpers are runtime dependencies of the delivered Skill32 resume command.
if [ -d "$ONBOARDING_DIR/platform" ]; then
    mkdir -p "$SKILLS_DIR/../platform"
    cp -Rp "$ONBOARDING_DIR/platform/." "$SKILLS_DIR/../platform/"
    # Retire-by-prune: the platform copy re-delivers the retired VPS start
    # script above. Prune it from the destination immediately after the copy.
    # Guarded for callers that source only this delivery slice (tests extract
    # the block between the platform-helpers marker and the config-delivery
    # marker, where the helper is not defined). In a real roll the function is
    # always present; retire_prune_helper_asserted() below proves that.
    if declare -F prune_retired_ghl_mcp_surfaces >/dev/null 2>&1; then
        prune_retired_ghl_mcp_surfaces "$_OC_SCRIPTS_DEST" "$SKILLS_DIR/../platform"
    fi
fi
if [ ! -r "$SKILLS_DIR/../platform/common.sh" ]; then
    echo "FATAL: portable platform helper was not delivered; Command Center launch cannot run" >&2
    exit 8
fi
# lib-shared.sh is sourced by skill QC scripts as "$SKILL_DIR/../lib-shared.sh"
# (= $SKILLS_DIR/lib-shared.sh). Nothing delivered it, so boxes kept a stale copy
# without BACKUP_DIR_DEFAULT that breaks Skill 02 under `set -u`. Refresh it every
# roll (non-fatal: a failure only degrades the skills that source it).
if [ -f "$ONBOARDING_DIR/lib-shared.sh" ]; then
    mkdir -p "$SKILLS_DIR" && cp -p "$ONBOARDING_DIR/lib-shared.sh" "$SKILLS_DIR/lib-shared.sh" 2>/dev/null \
      && echo "  ✓ lib-shared.sh delivered to $SKILLS_DIR" \
      || echo "  ⚠ could not deliver lib-shared.sh to $SKILLS_DIR" >&2
fi
# ONE-PYTHON (v27.1.80): record the canonical interpreter in <root>/.oc-python
# (platform/common.sh oc_python_record_stamp). A changed answer (the image moved
# its Python) is printed loudly. Guarded: a test that sources only this delivery
# slice has no resolver loaded.
if declare -F oc_python_record_stamp >/dev/null 2>&1; then
    oc_python_record_stamp || echo "  ⚠ one-python: canonical interpreter not recorded (see the line above)" >&2
fi

  # >>> CANONICAL-CONFIG-DELIVERY-BEGIN  (v21.6.0 / R1)
  # config/ is a SIBLING of scripts/ and, until now, was delivered by NOTHING on
  # this path. update-skills.sh cloned the repo to a temp dir, copied scripts/
  # out of it, and DELETED the clone — so config/ghl-mcp-pin.env, the file
  # v21.5.0 called "the single source of truth for every launch surface", never
  # reached a single box. Every weekly-updated box fell through to the hardcoded
  # fallback constants inside ghl-mcp-autostart.sh, a pin bump propagated
  # nowhere, and the box-side QC gate hard-failed (proven: box layout rc=1, repo
  # layout rc=0 — CI was green only because CI runs in the one layout where the
  # file exists).
  #
  # The destination is the SIBLING of scripts/, so the consumers' first resolver
  # candidate ("$SELF_DIR/../config/…") hits it directly.
  OC_CANONICAL_CONFIG_DEST="$(dirname "$_OC_SCRIPTS_DEST")/config"
  _CONFIG_RC=0
  deliver_canonical_scripts_tree "$ONBOARDING_DIR/config" "$OC_CANONICAL_CONFIG_DEST" "config/" || _CONFIG_RC=$?
  # DEGRADE, never abort. scripts/ is fatal on rc=1 because every skill depends
  # on it; config/ currently carries the GHL Tier 2 pin and cron.d, so aborting
  # a whole fleet update over it would be disproportionate — and unnecessary,
  # because the consequence is already fail-closed and self-announcing: every
  # launch surface reports PIN_UNVERIFIED and refuses to build or start rather
  # than falling back to a stale constant. Loud, not fatal.
  if [ "$_CONFIG_RC" -ne 0 ]; then
    export OC_CONFIG_DELIVERY_DEFERRED=1
    echo "  ⚠ config/ delivery DEGRADED (rc=$_CONFIG_RC) — continuing so a config/ problem cannot block skills content or the version stamp." >&2
  fi

  # ASSERT-ON-LAND. A cp that exited 0 is not a receipt. This is the exact
  # invariant whose absence made v21.5.0 a repo-only release, so it is checked
  # explicitly and LOUDLY rather than inferred from the delivery function's rc.
  # It is deliberately NOT fatal: a box that fails here still gets its skills
  # and its version stamp, and every launch surface now refuses fail-closed
  # (STATUS: PIN_UNVERIFIED) rather than silently building an unvetted tree —
  # so the failure is impossible to miss and impossible to act on unsafely.
  # W07 / GU-019: config/ghl-mcp-pin.env belongs to the RETIRED community MCP.
  # install.sh already never ships it and deletes the copy an earlier release
  # left behind (install.sh, same CANONICAL-CONFIG-DELIVERY-END marker); this
  # roll now does exactly the same, on every run and regardless of whether the
  # box carries a retirement receipt. ABSENCE is the asserted state: a box with
  # no receipt and no pin is CORRECT, not a delivery failure — the pin is what a
  # start path needs, and a surviving pin is an active resurrection trigger for
  # a service that is gone.
  rm -f "$OC_CANONICAL_CONFIG_DEST/ghl-mcp-pin.env" 2>/dev/null || true
  if [ -d "$OC_CANONICAL_CONFIG_DEST" ] && [ ! -e "$OC_CANONICAL_CONFIG_DEST/ghl-mcp-pin.env" ]; then
    echo "  ✓ config/ delivered to $OC_CANONICAL_CONFIG_DEST — ghl-mcp-pin.env deliberately NOT delivered (community MCP RETIRED)"
  else
    echo "  ⚠ config/ delivery could NOT be verified at $OC_CANONICAL_CONFIG_DEST, or a stale ghl-mcp-pin.env survived the removal." >&2
    echo "    CONSEQUENCE: a surviving pin is an active resurrection trigger for the RETIRED community MCP." >&2
    echo "    ACTION: check ownership/permissions on $OC_CANONICAL_CONFIG_DEST, delete ghl-mcp-pin.env, and re-run this updater." >&2
    export OC_PIN_DELIVERY_FAILED=1
  fi
  export OC_PERSISTENT_CONFIG_DIR="$OC_CANONICAL_CONFIG_DEST"
  # <<< CANONICAL-CONFIG-DELIVERY-END

  # A2: Compute SOURCE manifest from the pulled tree BEFORE the copy loop.
  # This is what the destination must match after install (A3 gate).
  _CONTENT_HASH_SCRIPT="$EXTRACTED_DIR/scripts/skill-content-hash.sh"
  SRC_MANIFEST=""
  if [ -f "$_CONTENT_HASH_SCRIPT" ]; then
    SRC_MANIFEST=$(bash "$_CONTENT_HASH_SCRIPT" "$EXTRACTED_DIR" 2>/dev/null || true)
    printf '%s\n' "$SRC_MANIFEST" > /tmp/openclaw-update-src-manifest.txt
    echo "  [A2] Source content manifest computed ($(echo "$SRC_MANIFEST" | wc -l | tr -d ' ') lines)"
  else
    echo "  [A2] skill-content-hash.sh not found in source — content verification unavailable (non-fatal for this install)"
    SRC_MANIFEST=""
  fi

# ────────────────────────────────────────────────────────────────────────────
# CONTENT COMPARISON — the sync signal. Version strings are NOT.
#
# WHY: canonical routinely edits a skill tree's contents WITHOUT bumping that
# tree's skill-version.txt (23 of 62 versioned trees were in that state at
# origin/main 2d7bb304). A sync that decides on version-string equality
# therefore reports "unchanged" for trees whose bytes differ, and shared-utils/
# and universal-sops/ carry no version file at all, so a version gate has
# nothing to evaluate for them. Decisions below are made on CONTENT.
#
# DIRECTIONAL ON PURPOSE: `_OC_TREE_MISSING` = a SOURCE file that is absent on
# the box (or an entire absent tree). `_OC_TREE_DIFFERS` = a source file present
# on the box with different bytes. Destination-only extras (__pycache__, *.bak,
# runtime logs, per-box resolved artifacts) are NOT drift and must never force a
# re-copy or fail a gate — the copy semantics are an additive merge, so
# "source ⊆ dest, byte-for-byte" is the correct and complete health assertion.
#
# FAIL-CLOSED: if `diff` is unavailable we report drift, so the caller re-syncs
# rather than silently skipping.
#
# NOTE: the `case` patterns below interpolate directory paths. Glob metacharacters
# in a skills-dir path would widen the match; all real paths are $HOME/... or
# /tmp/... so this is safe in practice, and a widened match can only cause an
# extra (harmless) re-sync, never a skipped one.
# ────────────────────────────────────────────────────────────────────────────
_OC_TREE_MISSING=""
_OC_TREE_DIFFERS=""
_ocs_tree_compare() {
  local _src="${1%/}" _dst="${2%/}" _out _line
  _OC_TREE_MISSING=""
  _OC_TREE_DIFFERS=""
  [ -d "$_src" ] || return 0
  if ! command -v diff >/dev/null 2>&1; then
    _OC_TREE_MISSING=" (diff unavailable — assuming drift)"
    return 0
  fi
  if [ ! -d "$_dst" ]; then
    _OC_TREE_MISSING=" (entire tree absent: $_dst)"
    return 0
  fi
  _out="$(diff -rq \
            -x '.git' -x '__pycache__' -x '*.pyc' -x '*.pyo' -x '.DS_Store' \
            -x '*.bak' -x '*.bak-*' -x '.wired-*' -x '.needs-client-input' \
            "$_src" "$_dst" 2>/dev/null || true)"
  [ -n "$_out" ] || return 0
  while IFS= read -r _line; do
    case "$_line" in
      "Only in $_src"*)   _OC_TREE_MISSING="${_OC_TREE_MISSING} ${_line#Only in }" ;;
      "Files "*" differ") _OC_TREE_DIFFERS="${_OC_TREE_DIFFERS} ${_line}" ;;
    esac
  done < <(printf '%s\n' "$_out")
  return 0
}

# _ocs_tree_in_sync <src> <dst>
#   rc 0 = every source file is present on the box with identical bytes
#   rc 1 = at least one source file is absent OR differs
_ocs_tree_in_sync() {
  _ocs_tree_compare "$1" "$2"
  [ -z "$_OC_TREE_MISSING" ] && [ -z "$_OC_TREE_DIFFERS" ]
}

# U007: u007_missing_departments_warning <workspace-dir>
#   Emit an explicit warning when <workspace>/departments is ABSENT but
#   <workspace>/.workforce-build-state.json has interviewComplete=true. The
#   role-staleness drain checks role docs against the departments/ tree; with no
#   departments/ it silently skips, so a completed-interview box that lost its
#   departments/ directory (usually an accidental deletion) would be invisible.
#   This makes the anomaly loud. Advisory only — never fails, never returns
#   non-zero, never withholds the stamp. When departments/ IS present (or the
#   interview is not complete, or there is no state file) this is a silent no-op,
#   so the staleness result and exit code are unchanged (AC#3).
u007_missing_departments_warning() {
  local _ws="${1:-$HOME/.openclaw/workspace}"
  local _depts="$_ws/departments"
  local _state="$_ws/.workforce-build-state.json"
  local _iv_done
  [ -d "$_depts" ] && return 0          # departments present -> nothing to warn about
  [ -f "$_state" ] || return 0          # no build state -> interview never ran here
  _iv_done="$(jq -r '.interviewComplete // false' "$_state" 2>/dev/null || echo false)"
  [ "$_iv_done" = "true" ] || return 0  # interview not complete -> absence is expected
  echo ""
  echo "  ! WARNING (U007): departments/ directory is MISSING at $_depts"
  echo "    but .workforce-build-state.json has interviewComplete=true. Role"
  echo "    staleness could NOT be checked (no departments to check against) — the"
  echo "    drain above skipped silently. This usually means departments/ was"
  echo "    accidentally deleted on a box whose interview is already complete."
  echo "    Restore the departments/ tree (re-run onboarding/wiring) so role"
  echo "    staleness can be verified. Advisory only — does not withhold the stamp."
}

# U008: u008_preflight_spend_check
#   Pre-flight budget guard run BEFORE the paid-API steps (persona embedding,
#   QC gates, floor-fill). The updater previously never checked whether the
#   operator's org had enough spend budget left, so a fleet-wide roll could
#   burn through a depleted budget mid-run with no warning.
#
#   Configuration (env vars):
#     OPENCLAW_ORG_SPEND_LIMIT      the minimum budget (USD) the org should have
#                                   before running paid steps. Default 100.
#     OPENCLAW_ORG_SPEND_REMAINING  the org's current remaining budget (USD), if
#                                   known. When unset/empty the check is a no-op
#                                   (a box with no budget tracking is not falsely
#                                   flagged — the updater cannot query the org's
#                                   balance itself).
#     OPENCLAW_SPEND_GATE           "1" to GATE (return 1 so the caller can abort
#                                   the paid steps) when below the limit; any
#                                   other value (default) only WARNS and returns 0
#                                   so a low budget never bricks an update.
#
#   Return: 0 = proceed (budget ok, unknown, or warn-only); 1 = below limit AND
#   OPENCLAW_SPEND_GATE=1 (caller should skip the paid steps). Never crashes.
u008_preflight_spend_check() {
  local _limit="${OPENCLAW_ORG_SPEND_LIMIT:-100}"
  local _remaining="${OPENCLAW_ORG_SPEND_REMAINING:-}"
  local _gate="${OPENCLAW_SPEND_GATE:-0}"

  # No budget figure to check against -> nothing to guard (not a failure).
  [ -n "$_remaining" ] || return 0

  # Both values must be numeric (optionally fractional) to compare. A
  # non-numeric value is treated as "unknown" -> no-op, never a crash and never a
  # false warning (awk would coerce "abc" to 0 and falsely fire).
  case "$_remaining" in *[!0-9.]*|"") return 0 ;; esac
  case "$_limit" in *[!0-9.]*|"") return 0 ;; esac

  # Compare remaining < limit numerically (bc for fractional USD; fall back to
  # awk if bc is absent).
  local _below=""
  if command -v bc >/dev/null 2>&1; then
    _below="$(printf '%s < %s\n' "$_remaining" "$_limit" 2>/dev/null | bc 2>/dev/null || echo "")"
  fi
  if [ -z "$_below" ]; then
    _below="$(awk -v r="$_remaining" -v l="$_limit" 'BEGIN{print (r<l)?1:0}' 2>/dev/null || echo "")"
  fi
  [ "$_below" = "1" ] || return 0   # budget is at/above the limit -> proceed silently

  echo ""
  echo "  ⚠️  PRE-FLIGHT SPEND CHECK (U008): remaining org budget \$${_remaining} is BELOW"
  echo "    the configured threshold \$${_limit} (OPENCLAW_ORG_SPEND_LIMIT). Paid steps"
  echo "    (persona embedding, QC gates, floor-fill) may trigger API spend."
  if [ "$_gate" = "1" ]; then
    echo "    OPENCLAW_SPEND_GATE=1 — GATING: paid-API steps will be SKIPPED this run."
    echo "    Raise OPENCLAW_ORG_SPEND_LIMIT or top up the budget, then re-run."
    return 1
  fi
  echo "    Advisory only (set OPENCLAW_SPEND_GATE=1 to gate). Proceeding — especially"
  echo "    review before any fleet-wide roll."
  return 0
}

# U004: u004_assert_doctrine_provenance
#   Run assert-dept-doctrine-provenance.py (warn-mode) against the materialized
#   Presentations department. Reports four disjoint buckets (identical, fork,
#   orphan, broken-symlink) into the log file.  Guarded on the department
#   existing; non-fatal; resolves the workspace through the same helper the
#   surrounding blocks use (oc_resolve_workspace_announced, fallback
#   $HOME/.openclaw/workspace).  Never prints file contents.  Never dumps an
#   environment.  Exits 0 always (warn-mode -- Rule 3.5).
u004_assert_doctrine_provenance() {
  if ! oc_resolve_workspace_announced "U004 doctrine-provenance assertion" 2>/dev/null; then
    echo "  [U004] doctrine-provenance assertion SKIPPED (workspace not resolvable)" >&2
    return 0
  fi
  local _dept_dir="$OC_WS_RESOLVED/departments/Presentations"
  if [ ! -d "$_dept_dir" ]; then
    echo "  [U004] doctrine-provenance assertion SKIPPED (department not materialized at $_dept_dir)" >&2
    return 0
  fi
  local _assert="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/assert-dept-doctrine-provenance.py"
  if [ ! -f "$_assert" ]; then
    echo "  [U004] assert-dept-doctrine-provenance.py not found at $_assert - skipping (older onboarding bundle?)" >&2
    return 0
  fi
  # SIBLING-AUDIT FIX (found while investigating the U6c set -e abort above):
  # this block is documented "warn-mode" -- meant to log and never abort -- but
  # the bare `python3 "$_assert" ... 2>&1` below is a plain mid-sequence
  # statement, not the tested condition of an if/&&/||. Under `set -euo
  # pipefail` (active at L128; this function is called UNGUARDED at L5753 --
  # `u004_assert_doctrine_provenance` with no `if`/`||` around it) a non-zero
  # exit from assert-dept-doctrine-provenance.py (it can and does `sys.exit(3)`
  # on a real provenance problem) would abort the ENTIRE updater right here,
  # never reaching the "assertion completed" line, "warn-mode" or not -- the
  # exact set -e disease class as the U6c bug just above, just without a
  # command-substitution assignment. `|| true` on the tested command keeps this
  # step genuinely non-fatal, matching what "warn-mode" already claimed.
  local _u004_assert_rc=0
  {
    echo "  [U004] doctrine-provenance assertion (warn-mode) - dept at $_dept_dir"
    _u004_assert_rc=0
    python3 "$_assert" --dept-dir "$_dept_dir" --source-root "$SKILLS_DIR" 2>&1 || _u004_assert_rc=$?
    echo "  [U004] assertion completed (exit $_u004_assert_rc)"
  } >> "${LOG_FILE:-/dev/null}" 2>&1
  echo "  [U004] doctrine-provenance assertion logged (warn-mode)"
}

# U009: u009_presentations_sync_check
#   FIX 36(1) deploy preflight -- SOP-SLIDE-06 Section 3 gate 3 ("EVERY
#   ONBOARDING UPDATE: the skills-updater runs sync_check.py as a deploy
#   preflight ... A drifted stack is never deployed -- the updater aborts with
#   the drift report, so a half-updated stack never reaches a client box").
#   Until this function nothing in the updater ever ran sync_check.py; the
#   claim was doc-only (CI ran it, but a drifted stack still SHIPPED when the
#   roll started from a box whose checkout predated the CI wiring).
#
#   Runs sync_check.py FROM THE SKILLS DIR the updater is about to deploy from
#   (not from some other checkout), so it measures exactly the stack this run
#   would materialize. Exit 0 = in sync (deploy proceeds); exit 4 = lockstep
#   drift (ABORTS the update -- the half-updated stack never reaches a box);
#   exit 2 = sync_check could not run (missing input -- also an abort, per the
#   SOP). OPENCLAW_SYNC_CHECK_GATE=0 turns the gate into warn-mode (logged,
#   non-fatal) -- the documented rollback, never a silent skip.
u009_presentations_sync_check() {
  local _sync_check="$SKILLS_DIR/23-ai-workforce-blueprint/templates/role-library/presentations/scripts/sync_check.py"
  if [ ! -f "$_sync_check" ]; then
    echo "  [U009] presentations sync_check SKIPPED (sync_check.py not found at $_sync_check)" >&2
    return 0
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    echo "  [U009] presentations sync_check SKIPPED (python3 unavailable)" >&2
    return 0
  fi
  echo "  [U009] presentations sync_check (SOP-SLIDE-06 deploy preflight)..."
  local _sync_rc=0
  python3 "$_sync_check" || _sync_rc=$?
  if [ "$_sync_rc" -eq 0 ]; then
    echo "  [U009] sync_check: in sync -- renderer, ruleset, manifest, roles, and SOPs agree."
    return 0
  fi
  if [ "${OPENCLAW_SYNC_CHECK_GATE:-1}" = "1" ]; then
    echo "" >&2
    echo "  [U009] FATAL: presentations lockstep drift (sync_check exit $_sync_rc) -- UPDATE ABORTED." >&2
    echo "         A half-updated Presentations stack is never deployed (SOP-SLIDE-06 §3 gate 3)." >&2
    echo "         Fix the drift named above, then re-run the updater. Set OPENCLAW_SYNC_CHECK_GATE=0 to downgrade to warn-mode." >&2
    return 1
  fi
  echo "  [U009] WARN: sync_check drift (exit $_sync_rc) ignored (OPENCLAW_SYNC_CHECK_GATE=0) -- deploying anyway" >&2
  return 0
}

  # ── CC CURRENCY PROBE ────────────────────────────────────────────────────
  # WHY THIS EXISTS. The CONTENT RECHECK below `exit 0`s whenever the skills
  # stamp AND skills content are current -- roughly 3,100 lines BEFORE the
  # Command Center refresh (`run-full-install.sh --update-only`). But CC
  # currency is INDEPENDENT of skills-content currency, so every box with
  # current skills silently never converged its Command Center checkout.
  # Observed in the field: a client box sat 97 commits behind origin/main on
  # Command Center while every post-roll check reported green -- because
  # verification reads the .onboarding-version stamp, and that stamp was
  # legitimately current. A stamp is not a CC signal.
  #
  # Deliberately SELF-CONTAINED: cc_is_valid_checkout() and U6d's candidate
  # list are both defined LATER in this file and are not callable from here.
  # The list below is the union of the vps and mac candidates so the probe
  # does not depend on OPENCLAW_PLATFORM being set this early.
  #
  # CONTRACT: returns 1 ONLY when a full pass would actually repair something
  # -- i.e. the checkout is CLEAN but behind origin. Returns 0 for absent,
  # dirty, unknown, or already-current, because a full sync cannot fix those
  # and forcing one would burn a rebuild for no repair. NEVER mutates the
  # checkout: no stash, no reset, no checkout, no clean. Emits a greppable
  # `[CC CURRENCY] state=...` line and writes a marker file so post-roll
  # verification can check CC currency directly instead of trusting the stamp.
  _cc_write_marker() {
    local _f="$1" _mstate="$2" _mdir="$3" _mhead="$4" _mbranch="$5" _ts
    _ts="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || echo unknown)"
    mkdir -p "$(dirname "$_f")" 2>/dev/null || return 0
    {
      printf 'state=%s\n'       "$_mstate"
      printf 'dir=%s\n'         "$_mdir"
      printf 'head=%s\n'        "$_mhead"
      printf 'branch=%s\n'      "$_mbranch"
      printf 'checked_utc=%s\n' "$_ts"
    } > "$_f" 2>/dev/null || true
    return 0
  }

  _cc_currency_probe() {
    local _p _d="" _remote="" _dirty="" _preserved="" _ov="" _ov_rc=2 _def="" _head="" _marker _fetch_rc
    # Bug A: this used to hardcode ${HOME}/.openclaw/skills, which does not
    # exist on VPS/Contabo (active skills dir is /data/.openclaw/skills there
    # -- see discover_skills_dir()). Verification reads the SKILLS_DIR-resolved
    # path, so the marker was written to a location nothing ever checks on
    # those boxes -- reported MISSING on all of them. SKILLS_DIR is exported
    # by main() before this function can be reached.
    _marker="${SKILLS_DIR}/.command-center-state"

    # agent-pull-fix: R4 — also recognize the Command Center deployed under the
    # OpenClaw root (<root>/command-center).
    for _p in "${CC_APP_DIR:-}" "${BLACKCEO_COMMAND_CENTER_ROOT:-}" \
              "$HOME/projects/command-center" "/data/projects/command-center" \
              "$HOME/projects/blackceo-command-center" \
              "/data/projects/blackceo-command-center" \
              "$HOME/projects/mission-control" "$HOME/blackceo-command-center" \
              "${OC_ROOT:-$HOME/.openclaw}/command-center" \
              "/opt/mission-control" "/app"; do
      [ -n "$_p" ] || continue
      if [ -d "$_p/.git" ]; then _d="$_p"; break; fi
    done

    if [ -z "$_d" ]; then
      echo "  — [CC CURRENCY] state=absent — no Command Center checkout on this box (informational, not a failure)."
      _cc_write_marker "$_marker" "absent" "" "" ""
      return 0
    fi

    if _remote="$(git -C "$_d" remote get-url origin 2>/dev/null)"; then :; else _remote=""; fi
    case "$_remote" in
      *command-center*) : ;;
      *)
        echo "  — [CC CURRENCY] state=absent — $_d is not a Command Center checkout (remote mismatch) — SKIP."
        _cc_write_marker "$_marker" "absent" "$_d" "" ""
        return 0
        ;;
    esac

    if _head="$(git -C "$_d" rev-parse --short HEAD 2>/dev/null)"; then :; else _head=""; fi
    # TRACKED changes only — the canonical spelling, inline because this block
    # must stay self-contained (see the header comment near the top of this
    # file). Untracked files are reported and never make a checkout dirty.
    _dirty="$(git -C "$_d" status --porcelain 2>/dev/null | grep -v '^??' || true)"
    _untracked="$(git -C "$_d" status --porcelain 2>/dev/null | grep -c '^??' || true)"
    _untracked="$(printf '%s' "${_untracked:-0}" | tr -d '[:space:]')"

    _preserved=""
    # ONB-CCLEFTOVERS: an interrupted earlier git operation (merge/rebase/cherry-pick/revert in
    # progress, unmerged index) is WORK TO DO, not a state to wave through: the refresh gate
    # clears it (client edits kept on a cc-rescue branch) and the refresh then proceeds. Return 1
    # so a re-roll on a box already stamped current does not exit before that gate runs.
    _lo_gd="$(git -C "$_d" rev-parse --absolute-git-dir 2>/dev/null || true)"
    if [ -n "$_lo_gd" ] && { [ -e "$_lo_gd/MERGE_HEAD" ] || [ -d "$_lo_gd/rebase-merge" ] || [ -d "$_lo_gd/rebase-apply" ] \
         || [ -e "$_lo_gd/CHERRY_PICK_HEAD" ] || [ -e "$_lo_gd/REVERT_HEAD" ] \
         || [ -e "$_lo_gd/onboarding-cc-leftover-unresolved" ] \
         || [ -n "$(git -C "$_d" ls-files -u 2>/dev/null | head -n 1)" ]; }; then
      _lo_op_live=0
      if [ -e "$_lo_gd/MERGE_HEAD" ] || [ -d "$_lo_gd/rebase-merge" ] || [ -d "$_lo_gd/rebase-apply" ] \
         || [ -e "$_lo_gd/CHERRY_PICK_HEAD" ] || [ -e "$_lo_gd/REVERT_HEAD" ] \
         || [ -n "$(git -C "$_d" ls-files -u 2>/dev/null | head -n 1)" ]; then _lo_op_live=1; fi
      if [ -e "$_lo_gd/onboarding-cc-leftover-unresolved" ] && [ "$_lo_op_live" = 0 ]; then
        echo "  ✗ [CC CURRENCY] state=dirty head=${_head:-unknown} dir=$_d — no unfinished git operation is left in the checkout any more, but a marker from an earlier FAILED recovery is still there (marker onboarding-cc-leftover-unresolved); the refresh clears that stale marker in this roll and then continues."
      elif [ -e "$_lo_gd/onboarding-cc-leftover-unresolved" ]; then
        echo "  ✗ [CC CURRENCY] state=dirty head=${_head:-unknown} dir=$_d — an unfinished earlier git operation is left in the checkout and an earlier recovery of it FAILED (marker onboarding-cc-leftover-unresolved); the refresh retries the recovery in this roll and does NOT refresh Command Center until it succeeds."
      else
        echo "  ✗ [CC CURRENCY] state=dirty head=${_head:-unknown} dir=$_d — an unfinished earlier git operation is left in the checkout; the refresh tries to clear it in this roll (the client's edits are saved on a rescue branch first). If that recovery cannot finish, Command Center is NOT refreshed and the next roll retries it."
      fi
      _cc_write_marker "$_marker" "dirty" "$_d" "$_head" ""
      return 1
    fi
    if [ -n "$_dirty" ]; then
      # Local edits only block when upstream touched the same files.
      _ov=""; _ov_rc=2
      if declare -F cc_dirty_overlap >/dev/null 2>&1; then
        if _ov="$(cc_dirty_overlap "$_d")"; then _ov_rc=0; else _ov_rc=$?; fi
      fi
      if [ "$_ov_rc" = "0" ]; then
        _preserved="$(printf '%s\n' "$_dirty" | wc -l | tr -d '[:space:]')"
        echo "  — [CC CURRENCY] info: $_preserved locally modified tracked file(s), none changed upstream — fast-forward keeps them (local-edits-preserved=$_preserved)."
      else
        echo "  ✗ [CC CURRENCY] state=dirty head=${_head:-unknown} dir=$_d"
        echo "    Command Center has UNCOMMITTED changes to TRACKED files, so it cannot fast-forward and will NOT be refreshed."
        echo "    Nothing is stashed, reset, or discarded here — uncommitted work on a client box is load-bearing."
        printf '%s\n' "$_dirty" | head -n 10 | sed 's/^/      /'
        if [ -n "$_ov" ]; then
          echo "    BLOCKED BY (modified locally AND changed upstream):"
          printf '%s\n' "$_ov" | head -n 20 | sed 's/^/      /'
        fi
        _cc_write_marker "$_marker" "dirty" "$_d" "$_head" ""
        return 0
      fi
    fi
    if [ "${_untracked:-0}" != "0" ]; then
      echo "  — [CC CURRENCY] info: $_untracked untracked file(s) in $_d — not dirt, refresh proceeds."
    fi

    # Bug C: `git fetch ... || true` swallowed a fetch failure (offline box,
    # DNS hiccup, transient GitHub outage) and fell straight through to the
    # ancestor check below against the last-known-good, possibly-stale local
    # origin/<default> ref -- which can report state=current for a box that is
    # genuinely behind. Capture the real exit code (safe idiom under
    # set -euo pipefail: `if ! cmd; then rc=$?; fi`, never `cmd; rc=$?`) and
    # bail to state=unknown -- same as an unresolvable ref below -- which
    # already returns 0 and does not force a pass.
    _fetch_rc=0
    if ! git -C "$_d" fetch --quiet origin 2>/dev/null; then
      _fetch_rc=$?
    fi
    if [ "$_fetch_rc" -ne 0 ]; then
      echo "  — [CC CURRENCY] state=unknown head=${_head:-unknown} — git fetch failed (rc=$_fetch_rc, offline?) — not forcing a pass."
      _cc_write_marker "$_marker" "unknown" "$_d" "$_head" ""
      return 0
    fi

    if _def="$(git -C "$_d" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null)"; then
      _def="${_def#origin/}"
    else
      _def=""
    fi
    [ -n "$_def" ] || _def="main"

    if git -C "$_d" rev-parse --verify --quiet "origin/$_def" >/dev/null 2>&1; then
      if git -C "$_d" merge-base --is-ancestor "origin/$_def" HEAD 2>/dev/null; then
        echo "  ✓ [CC CURRENCY] state=current head=${_head:-unknown} branch=$_def${_preserved:+ local-edits-preserved=$_preserved}"
        _cc_write_marker "$_marker" "current" "$_d" "$_head" "$_def"
        return 0
      fi
      echo "  ✗ [CC CURRENCY] state=behind head=${_head:-unknown} branch=$_def${_preserved:+ local-edits-preserved=$_preserved} — Command Center is NOT current with origin/$_def."
      _cc_write_marker "$_marker" "behind" "$_d" "$_head" "$_def"
      return 1
    fi

    echo "  — [CC CURRENCY] state=unknown head=${_head:-unknown} — could not resolve origin/$_def (offline?) — not forcing a pass."
    _cc_write_marker "$_marker" "unknown" "$_d" "$_head" "$_def"
    return 0
  }

  # >>> CONTENT-RECHECK-CONVERGENCE-PROBES-BEGIN (extracted verbatim by
  #     tests/unit/content-recheck-convergence-probes.test.sh)
  # ── FLEET-ROLL COVERAGE AUDIT GAP #8: RUNTIME/DB CONVERGENCE PROBES ──────
  # WHY THIS EXISTS. _cc_currency_probe above (audit gap fix, v21.4.38) closed
  # ONE of several convergence steps that live BELOW the CONTENT RECHECK
  # `exit 0` and are therefore never reached on a content-current re-roll:
  # U6b (persona-index provisioning), U6c/U6c2 (SOP library + SOP-embeddings
  # row-count ingest), weekly-onboarding-update cron registration, and
  # apply-fleet-standards.sh's AGENTS.md dedup / orphan-END repair. A box
  # whose skills content and version stamp are both current can sit forever
  # behind on ALL FOUR of these -- exactly the same "stamp is not a signal
  # for this" defect _cc_currency_probe fixed for Command Center, just not
  # yet extended to the rest of the list. These four probes extend that same
  # proven pattern to every remaining convergence step named in that audit.
  #
  # Each probe below mirrors _cc_currency_probe's contract EXACTLY (see its
  # header comment above): read-only, returns 1 ONLY when a full pass would
  # ACTUALLY repair something on THIS box, 0 for absent / unknown / already-
  # current / any read error. None of them ever writes, deletes, or invokes
  # a mutating CLI subcommand (no `cron create/edit/delete`, no SQL INSERT/
  # UPDATE/DELETE, no file write) -- every read is a plain query, a read-only
  # sqlite `?mode=ro` connection, a `cat`, or a `cron list`.
  #
  # SELF-CONTAINED BY DESIGN, same reason _cc_currency_probe gives for not
  # calling cc_is_valid_checkout()/U6d's candidate list: the real U6b/U6c/
  # U6c2 logic and shared-utils/cron-lib.sh's oc_cron_present/oc_cron_tombstoned
  # are inline code or functions that either do not exist as callable units or
  # live thousands of lines BELOW this point (and, for cron-lib.sh, carry a
  # DIFFERENT error-handling contract than a probe is allowed -- see the cron
  # probe's own header). Each probe below instead calls the SAME underlying
  # resolvers those steps call (resolve_db.find_dashboard_db(), the identical
  # manifest JSON reads) rather than reimplementing DB/manifest discovery, so
  # a probe and the real step it stands in for can never disagree about which
  # DB or manifest is the one that matters.

  # ── SOP LIBRARY / SOP-EMBEDDINGS CURRENCY PROBE ─────────────────────────
  # WHY THIS EXISTS. U6c (SOP V2 library ingest -- `sops` row count vs
  # SOP-LIBRARY-MANIFEST.json's canonical_sop_count) and U6c2 (SOP-embeddings
  # -- `sop_embeddings` row count vs SOP-EMBEDDINGS-MANIFEST.json's sop_count)
  # both live ~600 lines BELOW this exit and are gated on non-overlapping
  # under-population signals of their own. A content-current box can sit
  # under-populated on either forever. This probe reads both SAME signals via
  # the SAME DB resolution U6c/U6c2 use -- resolve_db.find_dashboard_db(),
  # called directly, not reimplemented -- so it can never disagree with them
  # about which mission-control.db is the one that matters.
  #
  # CONTRACT: returns 1 ONLY when a mission-control.db resolves AND is
  # genuinely under either canonical count. No DB on this box, no manifest,
  # missing python3/sqlite3, or any read error -> 0 (advisory, never forces a
  # pass). READ-ONLY: every query opens the DB `?mode=ro` -- this probe can
  # never write to mission-control.db.
  _sop_library_currency_probe() {
    if ! command -v python3 >/dev/null 2>&1 || ! command -v sqlite3 >/dev/null 2>&1; then
      echo "  — [SOP LIBRARY] state=unknown — python3 or sqlite3 missing — not forcing a pass."
      return 0
    fi

    local _slp_db=""
    _slp_db="$(python3 -c '
import sys
from pathlib import Path
su = Path(sys.argv[1])
sys.path.insert(0, str(su))
try:
    from resolve_db import find_dashboard_db, is_db_found
    p = find_dashboard_db()
    print(str(p) if is_db_found(p) else "")
except Exception:
    print("")' "$SKILLS_DIR/shared-utils" 2>/dev/null || true)"

    if [ -z "$_slp_db" ] || [ ! -f "$_slp_db" ]; then
      echo "  — [SOP LIBRARY] state=absent — no mission-control.db resolved on this box — not forcing a pass."
      return 0
    fi

    local _slp_lib_manifest="$SKILLS_DIR/shared-utils/sop-library/SOP-LIBRARY-MANIFEST.json"
    [ -f "$_slp_lib_manifest" ] || _slp_lib_manifest="$EXTRACTED_DIR/shared-utils/sop-library/SOP-LIBRARY-MANIFEST.json"
    local _slp_canon=2555
    if [ -f "$_slp_lib_manifest" ]; then
      _slp_canon="$(python3 -c 'import json,sys
try:
    print(int(json.load(open(sys.argv[1])).get("canonical_sop_count") or 2555))
except Exception:
    print(2555)' "$_slp_lib_manifest" 2>/dev/null || echo 2555)"
    fi

    local _slp_rows=0
    _slp_rows="$(sqlite3 "file:${_slp_db}?mode=ro" "SELECT COUNT(*) FROM sops;" 2>/dev/null || echo 0)"
    if [ "${_slp_rows:-0}" -lt "${_slp_canon:-2555}" ] 2>/dev/null; then
      echo "  ✗ [SOP LIBRARY] state=under-populated rows=$_slp_rows canonical=$_slp_canon db=$_slp_db"
      return 1
    fi

    local _slp_emb_manifest="$SKILLS_DIR/shared-utils/sop-embed-once/SOP-EMBEDDINGS-MANIFEST.json"
    [ -f "$_slp_emb_manifest" ] || _slp_emb_manifest="$EXTRACTED_DIR/shared-utils/sop-embed-once/SOP-EMBEDDINGS-MANIFEST.json"
    if [ -f "$_slp_emb_manifest" ]; then
      local _slp_emb_count=0
      _slp_emb_count="$(python3 -c 'import json,sys
try:
    print(int(json.load(open(sys.argv[1])).get("sop_count") or 0))
except Exception:
    print(0)' "$_slp_emb_manifest" 2>/dev/null || echo 0)"
      if [ "${_slp_emb_count:-0}" -gt 0 ] 2>/dev/null; then
        local _slp_emb_table=0 _slp_emb_rows=0
        _slp_emb_table="$(sqlite3 "file:${_slp_db}?mode=ro" "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='sop_embeddings';" 2>/dev/null || echo 0)"
        if [ "${_slp_emb_table:-0}" = "1" ]; then
          # COVERAGE, not raw rows -- an all-orphan embeddings table must not read as "current".
          _slp_emb_rows="$(sqlite3 "file:${_slp_db}?mode=ro" "SELECT COUNT(*) FROM sops s WHERE EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id = s.id);" 2>/dev/null || echo 0)"
        fi
        if [ "${_slp_emb_rows:-0}" -lt "${_slp_emb_count:-0}" ] 2>/dev/null; then
          echo "  ✗ [SOP LIBRARY] state=embeddings-under-populated rows=$_slp_emb_rows manifest_count=$_slp_emb_count db=$_slp_db"
          return 1
        fi
      fi
    fi

    echo "  ✓ [SOP LIBRARY] state=current sops=${_slp_rows}/${_slp_canon} db=$_slp_db"
    return 0
  }

  # ── PERSONA-INDEX CURRENCY PROBE ────────────────────────────────────────
  # WHY THIS EXISTS. U6b's own D3 completion re-assertion (which this probe
  # mirrors) compares the on-disk `.prebuilt-index-version` sentinel against
  # the PULLED manifest's release_tag; a mismatch (or a missing sentinel --
  # never provisioned) means U6b has real work to do. U6b lives ~500 lines
  # BELOW this exit, so that comparison cannot be CALLED from here -- it runs
  # inline, after sourcing provision-persona-index.sh, both far below this
  # point. This probe re-reads the SAME two files with the SAME comparison.
  #
  # CONTRACT: returns 1 ONLY when the manifest resolves (so a real release_tag
  # exists to compare against) AND the sentinel is missing or stale. Manifest
  # unreadable/absent, or python3 missing -> 0 (advisory). READ-ONLY: reads
  # two files, writes nothing.
  _persona_index_currency_probe() {
    if ! command -v python3 >/dev/null 2>&1; then
      echo "  — [PERSONA INDEX] state=unknown — python3 missing — not forcing a pass."
      return 0
    fi

    local _pip_manifest="$SKILLS_DIR/shared-utils/prebuilt-index/INDEX-MANIFEST.json"
    [ -f "$_pip_manifest" ] || _pip_manifest="$EXTRACTED_DIR/shared-utils/prebuilt-index/INDEX-MANIFEST.json"
    if [ ! -f "$_pip_manifest" ]; then
      echo "  — [PERSONA INDEX] state=absent — no INDEX-MANIFEST.json resolved — not forcing a pass."
      return 0
    fi

    local _pip_release_tag=""
    _pip_release_tag="$(python3 -c 'import json,sys
try:
    print(json.load(open(sys.argv[1])).get("release_tag",""))
except Exception:
    print("")' "$_pip_manifest" 2>/dev/null || true)"
    if [ -z "$_pip_release_tag" ]; then
      echo "  — [PERSONA INDEX] state=unknown — manifest has no release_tag — not forcing a pass."
      return 0
    fi

    local _pip_db_dir="$HOME/.openclaw/workspace/data/coaching-personas"
    [ -d "/data/.openclaw" ] && _pip_db_dir="/data/.openclaw/workspace/data/coaching-personas"
    # CAN013: a local-Ollama-mode index (provider='ollama' rows) is deliberately
    # NOT the Gemini asset, so its sentinel never equals release_tag; U6b keeps it
    # by design. Reporting it stale would force a full pass on every roll forever.
    local _pip_local=0
    _pip_local="$(python3 -c 'import sqlite3,sys
try:
    c=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True); print(c.execute("SELECT COUNT(*) FROM embeddings WHERE provider = \"ollama\"").fetchone()[0]); c.close()
except Exception:
    print(0)' "$_pip_db_dir/gemini-index.sqlite" 2>/dev/null || echo 0)"
    if [ "${_pip_local:-0}" -gt 0 ] 2>/dev/null; then
      echo "  ✓ [PERSONA INDEX] state=local-mode ($_pip_local provider=ollama rows) — sentinel not applicable"
      return 0
    fi
    local _pip_sentinel=""
    _pip_sentinel="$(cat "$_pip_db_dir/.prebuilt-index-version" 2>/dev/null | tr -d '[:space:]' || true)"

    if [ "$_pip_sentinel" = "$_pip_release_tag" ]; then
      echo "  ✓ [PERSONA INDEX] state=current sentinel==release_tag ($_pip_release_tag)"
      return 0
    fi

    echo "  ✗ [PERSONA INDEX] state=stale sentinel=${_pip_sentinel:-<missing>} release_tag=$_pip_release_tag"
    return 1
  }

  # ── WEEKLY-CRON REGISTRATION PROBE ──────────────────────────────────────
  # WHY THIS EXISTS. weekly-onboarding-update registration lives ~2,400 lines
  # BELOW this exit and is SKIPPED ENTIRELY on a content-current box -- a box
  # that never got the cron (pre-v9.2.0, or one where it was removed
  # out-of-band without a tombstone) never gets it from a same-version
  # re-roll.
  #
  # SELF-CONTAINED BY DESIGN -- NOT a call into shared-utils/cron-lib.sh's
  # oc_cron_present/oc_cron_tombstoned:
  #   * oc_cron_present returns 2 (UNKNOWN, D10) on an unreadable
  #     `cron list --json`, so its registrars skip rather than add a duplicate.
  #     THIS probe's asymmetry is different: forcing a full
  #     pass on a transient CLI hiccup means a full pass on every one of 38
  #     boxes on a bad network day. So a genuine parse failure here is
  #     advisory (return 0), never "treat as absent".
  #   * the tombstone check below is a pure file-existence READ. It
  #     deliberately does NOT source cron-lib.sh's oc_cron_tombstone_dir(),
  #     which mkdir -p's its marker directory as a side effect -- a probe
  #     must never write anything, even a directory. It mirrors that
  #     function's OWN path formula (the job name has no characters
  #     oc_cron_tombstone_path's sanitizer would change) as a plain
  #     `[ -f ... ]` instead.
  #
  # CONTRACT: returns 1 ONLY when `openclaw cron list --json` returns a
  # PARSEABLE answer AND that answer definitively shows the job absent AND it
  # is not tombstoned. openclaw missing, the call failing, or unparseable
  # output -> 0 (advisory, never forces a pass on a CLI/gateway hiccup).
  # READ-ONLY: only ever runs `cron list`, never `cron create`/`edit`/`delete`.
  _weekly_cron_currency_probe() {
    if ! command -v openclaw >/dev/null 2>&1; then
      echo "  — [WEEKLY CRON] state=unknown — openclaw CLI not found — not forcing a pass."
      return 0
    fi

    local _wcp_root="$HOME/.openclaw"
    [ -d "/data/.openclaw" ] && _wcp_root="/data/.openclaw"
    local _wcp_tomb="$_wcp_root/workspace/.cron-tombstones/weekly-onboarding-update"
    if [ -f "$_wcp_tomb" ]; then
      echo "  ✓ [WEEKLY CRON] state=tombstoned — deliberately removed; not treated as outstanding work."
      return 0
    fi

    local _wcp_raw="" _wcp_rc=0
    if ! _wcp_raw="$(openclaw cron list --json 2>/dev/null)"; then
      _wcp_rc=$?
    fi
    if [ -z "$_wcp_raw" ]; then
      echo "  — [WEEKLY CRON] state=unknown — 'openclaw cron list --json' returned nothing (rc=$_wcp_rc) — not forcing a pass."
      return 0
    fi

    local _wcp_present=""
    if command -v jq >/dev/null 2>&1; then
      local _wcp_jq_rc=0
      if printf '%s' "$_wcp_raw" | jq -e '
          ( if type=="array" then . else .jobs // [] end)
          | map(select(.name=="weekly-onboarding-update"))
          | length > 0
        ' >/dev/null 2>&1; then
        _wcp_jq_rc=0
      else
        _wcp_jq_rc=$?
      fi
      case "$_wcp_jq_rc" in
        0) _wcp_present=1 ;;
        1) _wcp_present=0 ;;
        *) echo "  — [WEEKLY CRON] state=unknown — jq could not parse cron list JSON (rc=$_wcp_jq_rc) — not forcing a pass."; return 0 ;;
      esac
    elif command -v python3 >/dev/null 2>&1; then
      local _wcp_py_rc=0
      if OC_CRON_RAW="$_wcp_raw" python3 -c '
import json, os, sys
try:
    data = json.loads(os.environ.get("OC_CRON_RAW", ""))
except Exception:
    sys.exit(2)
jobs = data if isinstance(data, list) else data.get("jobs", [])
sys.exit(0 if any(j.get("name") == "weekly-onboarding-update" for j in jobs) else 1)
' 2>/dev/null; then
        _wcp_py_rc=0
      else
        _wcp_py_rc=$?
      fi
      case "$_wcp_py_rc" in
        0) _wcp_present=1 ;;
        1) _wcp_present=0 ;;
        *) echo "  — [WEEKLY CRON] state=unknown — could not parse cron list JSON (rc=$_wcp_py_rc) — not forcing a pass."; return 0 ;;
      esac
    else
      echo "  — [WEEKLY CRON] state=unknown — jq and python3 both unavailable — not forcing a pass."
      return 0
    fi

    if [ "$_wcp_present" = "1" ]; then
      echo "  ✓ [WEEKLY CRON] state=registered"
      return 0
    fi
    echo "  ✗ [WEEKLY CRON] state=absent — weekly-onboarding-update is NOT registered and NOT tombstoned."
    return 1
  }

  # ── AGENTS.md HYGIENE PROBE ─────────────────────────────────────────────
  # WHY THIS EXISTS. apply-fleet-standards.sh's AGENTS.md dedup (5a-DEDUP,
  # scripts/dedup-agents-md.py) and update-skills.sh's own orphan-END
  # self-heal (CORE_UPDATES merge, ~1,700 lines BELOW this exit) both only
  # run as part of a full pass. A box already carrying duplicate marker-
  # guarded blocks or an orphan BEGIN/END pair (measured on the fleet: 3 of 4
  # sampled boxes carried the same orphan) keeps carrying them forever once
  # content is current.
  #
  # SIGNAL CHOSEN (deliberately CHEAP, not a dedup dry-run). Even
  # dedup-agents-md.py's own default dry-run mode means fully parsing the
  # file into heading-delimited blocks on every one of 38 boxes, every roll.
  # Just as reliable for what a full pass would actually DO differently here:
  #   (a) any single-token `<!-- MARKER -->` stamp line repeated more than
  #       once -- these are exactly the tokens apply-fleet-standards.sh's own
  #       idempotency guards stamp ONCE each (e.g. <!-- ROLE_DISCIPLINE_V1 -->),
  #       so a second copy of the SAME token is the exact re-append defect
  #       dedup exists to clean up. Near-zero false-positive rate, unlike a
  #       bare heading-count: two different blocks can legitimately share a
  #       heading like "## Notes"; they cannot legitimately share the same
  #       singleton marker token.
  #   (b) any `<!-- BEGIN skill:X:Y -->` / `<!-- END skill:X:Y -->` pair that
  #       is not 1:1 -- the orphan the CORE_UPDATES merge self-heals.
  # Both are a single regex pass over one file already capped at ~400,000
  # chars by the size guard elsewhere in this pipeline -- negligible cost.
  #
  # CONTRACT: returns 1 ONLY when the workspace resolves, AGENTS.md exists,
  # AND at least one of the two signals above is found. Unresolvable
  # workspace, missing file, or any read/parse error -> 0 (advisory).
  # READ-ONLY: opens AGENTS.md for reading only.
  _agents_md_hygiene_probe() {
    if ! command -v python3 >/dev/null 2>&1; then
      echo "  — [AGENTS.MD HYGIENE] state=unknown — python3 missing — not forcing a pass."
      return 0
    fi
    if ! oc_resolve_workspace_announced "AGENTS.md hygiene probe" 2>/dev/null; then
      echo "  — [AGENTS.MD HYGIENE] state=unknown — workspace not resolvable — not forcing a pass."
      return 0
    fi
    local _amh_file="$OC_WS_RESOLVED/AGENTS.md"
    if [ ! -f "$_amh_file" ]; then
      echo "  — [AGENTS.MD HYGIENE] state=absent — no AGENTS.md at $_amh_file — not forcing a pass."
      return 0
    fi

    # Fable F3 (3c): ONE shared detector+fixer. scripts/dedup-agents-md.py
    # --hygiene-check is the detector; its --apply (hygiene_fix) is the fixer.
    # ponytail: no inline regex copy here; if the checker is absent on an old
    # bundle the probe stays advisory (state=unknown, return 0).
    local _amh_py="" _amh_cand
    for _amh_cand in "${EXTRACTED_DIR:-}/scripts/dedup-agents-md.py" \
                     "${SKILLS_DIR:-$HOME/.openclaw/skills}/../scripts/dedup-agents-md.py" \
                     "$HOME/.openclaw/scripts/dedup-agents-md.py"; do
      [ -n "$_amh_cand" ] && [ -f "$_amh_cand" ] && { _amh_py="$_amh_cand"; break; }
    done
    if [ -z "$_amh_py" ]; then
      echo "  — [AGENTS.MD HYGIENE] state=unknown — dedup-agents-md.py not found — not forcing a pass."
      return 0
    fi
    local _amh_report="" _amh_rc=0
    if _amh_report="$(python3 "$_amh_py" --hygiene-check --file "$_amh_file" 2>/dev/null)"; then
      _amh_rc=0
    else
      _amh_rc=$?
    fi
    if [ "$_amh_rc" -eq 1 ]; then
      echo "  ✗ [AGENTS.MD HYGIENE] $_amh_report"
      return 1
    fi
    if [ "$_amh_rc" -ne 0 ] || [ -z "$_amh_report" ] || [ "$_amh_report" = "error" ]; then
      echo "  — [AGENTS.MD HYGIENE] state=unknown — could not parse $_amh_file — not forcing a pass."
      return 0
    fi
    echo "  ✓ [AGENTS.MD HYGIENE] $_amh_report"
    return 0
  }

  # ── UPDATE PENDING FLAG CURRENCY PROBE ──────────────────────────────────
  # WHY THIS EXISTS. write_update_pending_flag() / clear_update_pending_flag()
  # (defined far above, the shared PENDING-lifecycle pair) are dispatched from
  # the Post-update "UPDATE PENDING flag LIFECYCLE" step near the end of this
  # function, gated on _RESUME_NEEDED -- which was computed SOLELY from
  # ONBOARDING_GATE_OK (the per-skill qc gate) and NEW_SKILLS_CSV (brand-new
  # skill FOLDERS). Neither signal knows whether a "## UPDATE PENDING --
  # Skill Update to vX" section from a PRIOR run is still sitting in
  # AGENTS.md: an EXISTING skill can receive a genuine CONTENT update (a
  # script rewrite inside its own folder, not a new folder) while its qc
  # sentinel stays stamped from the PREVIOUS pass, so the gate reads "yes",
  # NEW_SKILLS_CSV stays empty, and clear_update_pending_flag() runs instead
  # of write_update_pending_flag() -- sweeping the stale block (if it even
  # matches) without ever re-announcing the work or arming the resume cron
  # that would drive an agent to re-process it. A live 3-box pilot reproduced
  # this on 3 of 3 boxes: exit 0, stamp advanced, skills genuinely updated on
  # disk, and AGENTS.md/MEMORY.md came out byte-identical -- the pointer/
  # self-heal pass the fresh flag exists to trigger never ran.
  #
  # THE FIX: a PENDING block's mere PRESENCE proves nothing about whether it
  # was handled -- only its VERSION does. This reads every "## ... UPDATE
  # PENDING ..." / "## ... ONBOARDING PENDING ..." header line currently in
  # AGENTS.md and extracts the version each one names ("Skill Update to
  # ${version}"). If ANY of them names a version other than the CURRENT
  # ONBOARDING_VERSION -- or a version this cannot parse at all (covers the
  # older "ONBOARDING PENDING" / "UPDATE PENDING - EXECUTE IMMEDIATELY"
  # wordings predating this lifecycle, per Start Here.md) -- the block is
  # STALE: outstanding work exists that the standard qc gate cannot see,
  # because that gate tracks per-skill activation state, not "did THIS
  # specific flag's work happen". Multiple stacked stale copies (measured on
  # a real box: three) all count as ONE outstanding finding here;
  # _strip_update_pending_sections (the shared remover both
  # write_update_pending_flag and clear_update_pending_flag already call, and
  # the ONLY mechanism that ever mutates the file) sweeps every one of them in
  # a single pass regardless of how many this probe reports.
  #
  # CONTRACT, identical to every sibling probe above: returns 1 ONLY when a
  # full pass would ACTUALLY repair something (a stale/unparsable block is
  # present). Absent workspace, absent AGENTS.md, absent python3, or a block
  # whose EVERY header already names the current version -> 0 (advisory,
  # never forces a pass on a box that genuinely has nothing to do). READ-ONLY:
  # opens AGENTS.md for reading only; never writes and never calls
  # write_update_pending_flag/clear_update_pending_flag itself -- it only
  # REPORTS, the existing lifecycle functions still own every write.
  _pending_flag_currency_probe() {
    if ! command -v python3 >/dev/null 2>&1; then
      echo "  — [UPDATE PENDING FLAG] state=unknown — python3 missing — not forcing a pass."
      return 0
    fi
    if ! oc_resolve_workspace_announced "UPDATE PENDING flag currency probe" >/dev/null 2>&1; then
      echo "  — [UPDATE PENDING FLAG] state=unknown — workspace not resolvable — not forcing a pass."
      return 0
    fi
    local _pfc_file="$OC_WS_RESOLVED/AGENTS.md"
    if [ ! -f "$_pfc_file" ]; then
      echo "  — [UPDATE PENDING FLAG] state=absent — no AGENTS.md at $_pfc_file — not forcing a pass."
      return 0
    fi

    local _pfc_report="" _pfc_rc=0
    if _pfc_report="$(python3 -c '
import re, sys
path, current = sys.argv[1], sys.argv[2]
try:
    text = open(path, encoding="utf-8", errors="replace").read()
except Exception:
    print("error")
    sys.exit(0)
header_re = re.compile(r"(?m)^##[^\n]*(?:UPDATE PENDING|ONBOARDING PENDING)[^\n]*$")
version_re = re.compile(r"Skill Update to\s+(\S+)")
headers = header_re.findall(text)
if not headers:
    print("clean 0")
    sys.exit(0)
stale = 0
for h in headers:
    m = version_re.search(h)
    if not m or not current or m.group(1).rstrip(".,:;)") != current:
        stale += 1
state = "stale" if stale else "current"
print(state + " " + str(len(headers)))
' "$_pfc_file" "${ONBOARDING_VERSION:-}" 2>/dev/null)"; then
      :
    else
      _pfc_rc=$?
    fi

    if [ "$_pfc_rc" -ne 0 ] || [ -z "$_pfc_report" ] || [ "$_pfc_report" = "error" ]; then
      echo "  — [UPDATE PENDING FLAG] state=unknown — could not parse $_pfc_file — not forcing a pass."
      return 0
    fi

    local _pfc_state _pfc_count
    _pfc_state="$(printf '%s' "$_pfc_report" | awk '{print $1}')"
    _pfc_count="$(printf '%s' "$_pfc_report" | awk '{print $2}')"

    if [ "$_pfc_state" = "stale" ]; then
      echo "  ✗ [UPDATE PENDING FLAG] state=stale sections=${_pfc_count} current-version=${ONBOARDING_VERSION:-<unset>} file=$_pfc_file — a PRIOR-VERSION (or unparsable) UPDATE PENDING section is still sitting in AGENTS.md; its presence is not proof the work was done."
      return 1
    fi
    echo "  ✓ [UPDATE PENDING FLAG] state=${_pfc_state} sections=${_pfc_count} file=$_pfc_file"
    return 0
  }

  # ── COMMAND CENTER INTERVIEW FLAG PROBE ────────────────────────────────
  # WHY THIS EXISTS. The mirror that copies build-state interviewComplete into
  # the Command Center's is_self row (shared-utils/ensure_cc_interview_flag.py)
  # is repaired by the full pass far below, but a box whose skills content is
  # already current exits before that step — so a finished interview could sit
  # with clients.interview_complete=0 forever, parking every task in General
  # Task. This probe asks the helper itself, in --check mode, with the folder
  # and state file the updater uses: exit 3 is a PROVEN mismatch and the only
  # trigger. Exit 0 (build-state and database agree, or interview not
  # complete) and exit 4 (no build-state, no database, no own row) are not.
  #
  # CONTRACT: returns 1 ONLY on helper exit 3. Missing python3, missing
  # helper, missing build-state, no accepted app folder, any other exit -> 0.
  # READ-ONLY: --check opens the database `?mode=ro`; the probe never writes.
  _cc_interview_flag_probe() {
    if ! command -v python3 >/dev/null 2>&1; then
      echo "  — [CC INTERVIEW FLAG] state=unknown — python3 missing — not forcing a pass."
      return 0
    fi
    local _cif_helper="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/ensure_cc_interview_flag.py"
    if [ ! -f "$_cif_helper" ]; then
      echo "  — [CC INTERVIEW FLAG] state=absent — helper not found at $_cif_helper — not forcing a pass."
      return 0
    fi
    local _cif_state="${OC_WORKSPACE_DEFAULT:-${OC_CONFIG:-$HOME/.openclaw}/workspace}/.workforce-build-state.json"
    if [ ! -f "$_cif_state" ]; then
      echo "  — [CC INTERVIEW FLAG] state=absent — no build-state at $_cif_state — not forcing a pass."
      return 0
    fi
    # Resolve the app folder exactly as _cc_currency_probe does (deliberately
    # self-contained: the updater's cc_is_valid_checkout is defined far below).
    local _cif_dir="" _cif_cand _cif_remote
    for _cif_cand in "${CC_APP_DIR:-}" "${BLACKCEO_COMMAND_CENTER_ROOT:-}" \
                    "$HOME/projects/command-center" "/data/projects/command-center" \
                    "$HOME/projects/blackceo-command-center" \
                    "/data/projects/blackceo-command-center" \
                    "$HOME/projects/mission-control" "$HOME/blackceo-command-center" \
                    "${OC_ROOT:-$HOME/.openclaw}/command-center" \
                    "/opt/mission-control" "/app"; do
      [ -n "$_cif_cand" ] || continue
      [ -d "$_cif_cand/.git" ] || continue
      _cif_remote="$(git -C "$_cif_cand" remote get-url origin 2>/dev/null || true)"
      case "$_cif_remote" in *blackceo-command-center*) _cif_dir="$_cif_cand"; break ;; esac
    done
    if [ -z "$_cif_dir" ]; then
      echo "  — [CC INTERVIEW FLAG] state=absent — no accepted Command Center checkout — not forcing a pass."
      return 0
    fi
    local _cif_rc=0
    if python3 "$_cif_helper" --check --app "$_cif_dir" --state "$_cif_state" >/dev/null 2>&1; then
      _cif_rc=0
    else
      _cif_rc=$?
    fi
    if [ "$_cif_rc" -eq 3 ]; then
      echo "  ✗ [CC INTERVIEW FLAG] state=mismatch dir=$_cif_dir — build-state interviewComplete=true but clients.interview_complete is 0; the full pass mirrors it."
      return 1
    fi
    if [ "$_cif_rc" -eq 0 ]; then
      echo "  ✓ [CC INTERVIEW FLAG] state=current dir=$_cif_dir"
    else
      echo "  — [CC INTERVIEW FLAG] state=not-applicable rc=$_cif_rc dir=$_cif_dir — not forcing a pass."
    fi
    return 0
  }

  # >>> CC-STAMP-PROBE-BEGIN (extracted verbatim by tests/unit/final-c17-cc-restamp.test.py)
  # ── CC PROVISIONING STAMP PROBE (C17) ─────────────────────────────────
  # WHY THIS EXISTS. The content recheck exits 0 on skills-content currency
  # alone, ~3,000 lines before the D5 installer refresh that re-runs CC
  # phases 6d/6e2/tenant. _cc_currency_probe only judges the git checkout,
  # so stale degraded stamps (roll-5 Mac: Dec 10 pre-F3 6d/6e2 stamps read
  # degraded forever) never forced the phases to rerun. This probe reads
  # the build-state stamps the installer FINAL block writes: any required
  # phase not exactly true, any stamp from a prior roll (info.rollId or a
  # per-phase rollId older than this roll), or a missing stamp set is
  # outstanding work a full pass repairs by re-running the installer.
  # CONTRACT: return 1 only on positive evidence of stale/degraded stamps.
  # Absent state file, absent python3/jq, unparsable JSON -> 0 (not forced).
  _cc_stamp_probe() {
    local _csp_state="${OC_WORKSPACE_DEFAULT:-${OC_CONFIG:-$HOME/.openclaw}/workspace}/.workforce-build-state.json"
    if [ ! -f "$_csp_state" ]; then
      echo "  — [CC STAMPS] state=absent — no build-state at $_csp_state — not forcing a pass."
      return 0
    fi
    if ! command -v python3 >/dev/null 2>&1; then
      echo "  — [CC STAMPS] state=unknown — python3 missing — not forcing a pass."
      return 0
    fi
    local _csp_report=""
    _csp_report="$(python3 - "$_csp_state" "${ONBOARDING_VERSION:-}" <<'PYEOF'
import json, sys
path, roll = sys.argv[1], sys.argv[2]
try:
    d = json.load(open(path))
except Exception:
    print("unknown")
    sys.exit(0)
req = {
    "commandCenterBuildFresh": "ccBuildFresh(6)",
    "commandCenterWorkspacesSeeded": "workspacesSeeded(6b)",
    "commandCenterDepartmentsSynced": "departmentsSynced(6c)",
    "commandCenterMdContentSynced": "mdContentSynced(6d)",
    "commandCenterDashboardContentSeeded": "dashboardContentSeeded(6e)",
    "commandCenterDeptRuntimeParity": "deptRuntimeParity(6e2)",
    "commandCenterTenantReady": "tenantReadiness",
}
stamps = d.get("commandCenterStamps") if isinstance(d.get("commandCenterStamps"), dict) else {}
info = d.get("info") if isinstance(d.get("info"), dict) else {}
bad = []
for key, label in req.items():
    stamp = stamps.get(key) if isinstance(stamps.get(key), dict) else {}
    stamp_roll = stamp.get("rollId") or info.get("rollId") or ""
    if d.get(key) is not True or stamp.get("value") is not True:
        bad.append(label)
    elif roll and stamp_roll and stamp_roll != roll:
        bad.append("%s(rollId=%s!=%s)" % (label, stamp_roll, roll))
    elif not stamps:
        bad.append("%s(no-stamp)" % label)
if bad:
    print("stale " + ", ".join(bad))
else:
    print("current")
PYEOF
)"
    case "$_csp_report" in
      stale*)
        echo "  ✗ [CC STAMPS] state=stale file=$_csp_state — Command Center provisioning stamps need a rerun (full pass re-runs the installer phases and restamps): ${_csp_report#stale }"
        return 1
        ;;
      current)
        echo "  ✓ [CC STAMPS] state=current rollId=${ONBOARDING_VERSION:-<unset>} file=$_csp_state"
        return 0
        ;;
      *)
        echo "  — [CC STAMPS] state=unknown — could not read stamps in $_csp_state — not forcing a pass."
        return 0
        ;;
    esac
  }
  # <<< CC-STAMP-PROBE-END
  # <<< CONTENT-RECHECK-CONVERGENCE-PROBES-END

  # ── CONTENT RECHECK (stamp already current, non-interactive run) ─────────
  # Reached only via the same-version branch above. Decide on CONTENT:
  #   (1) every numbered skill, via the A3 digest manifest (SRC vs the box);
  #   (2) shared-utils/ and universal-sops/, which skill-content-hash.sh does
  #       NOT enumerate (it globs '[0-9]*' only) and which have no version file.
  # Only a genuine match exits 0. Any drift falls through to the normal full
  # sync, which is unconditional (rm -rf + cp -r per skill), so it repairs
  # absent files, silently-edited files, and unbumped content alike. The cost
  # of a false "drift" verdict is one extra sync; the cost of a false "clean"
  # verdict is a broken box reporting success — so this errs toward syncing.
  _RC_UNCHANGED_SKILLS=" "
  _RC_COPIED_COUNT=0
  _RC_SENTINEL_ONLY=0
  # ONB-FASTUPDATE: true only when <dest> carries exactly the shipped files the content hash
  # EXCLUDES (so the digest cannot see them), byte for byte, and no extra ones.
  _rc_shipped_excluded_same() {
    local _s="$1" _d="$2" _f _n_src=0 _n_dst=0
    while IFS= read -r _f; do
      [ -n "$_f" ] || continue
      _n_src=$((_n_src + 1))
      cmp -s "$_f" "$_d/${_f#"$_s"/}" || return 1
    done < <(find "$_s" -type f \( -name skill-version.txt -o -name _index.json -o -name how-to-use-this-department.md -o -name _qc-summary.md \) 2>/dev/null)
    _n_dst="$(find "$_d" -type f \( -name skill-version.txt -o -name _index.json -o -name how-to-use-this-department.md -o -name _qc-summary.md \) 2>/dev/null | wc -l | tr -d ' ')"
    [ "$_n_src" -eq "$_n_dst" ]
  }
  # M6 (canary-r6 duration): true only when both trees carry the same symlinks
  # (same relative path -> same target). The v1 content digest ignores links
  # entirely, so v1-equal + links-equal proves the v2 digest equal (v2 lines =
  # the v1 file lines plus one "<rel> -> <target>" line per link) WITHOUT two
  # extra whole-tree hash passes. A link whose target changed, a link present
  # on one side only, or a file/link type swap all fail this check (a swap
  # also fails the v1 compare) and fall back to the full copy, exactly as a
  # v2 mismatch did before.
  _oc_links_same() {
    local _s="$1" _d="$2" _l _rel _lt
    _l="$(cd "$_s" 2>/dev/null && find . -type l -print 2>/dev/null | LC_ALL=C sort)"
    _lt="$(cd "$_d" 2>/dev/null && find . -type l -print 2>/dev/null | LC_ALL=C sort)"
    [ "$_l" = "$_lt" ] || return 1
    [ -n "$_l" ] || return 0
    while IFS= read -r _rel; do
      [ -n "$_rel" ] || continue
      [ "$(readlink "$_s/$_rel" 2>/dev/null)" = "$(readlink "$_d/$_rel" 2>/dev/null)" ] || return 1
    done <<EOF
$_l
EOF
    return 0
  }
  if [ "${_SAME_VERSION_RECHECK:-0}" -eq 1 ]; then
    _RECHECK_DRIFT=""
    if [ -n "$SRC_MANIFEST" ] && [ -f "$_CONTENT_HASH_SCRIPT" ]; then
      _RC_DEST_MANIFEST="$(bash "$_CONTENT_HASH_SCRIPT" "$SKILLS_DIR" 2>/dev/null || true)"
      while IFS='|' read -r _rc_name _rc_src_digest; do
        [ -n "$_rc_name" ] || continue
        case "$_rc_name" in __TREE_SHA__) continue ;; esac
        _rc_dest_digest="$(printf '%s\n' "$_RC_DEST_MANIFEST" \
                           | awk -F'|' -v n="$_rc_name" '$1==n {print $2; exit}')"
        if [ "$_rc_dest_digest" != "$_rc_src_digest" ]; then
          _RECHECK_DRIFT="${_RECHECK_DRIFT} ${_rc_name}"
        elif [ -d "$SKILLS_DIR/$_rc_name" ]; then
          # ONB-FASTUPDATE: the v1 digest is NOT proof of identity -- it ignores symbolic
          # links and the hash-excluded shipped files (skill-version.txt, _index.json,
          # how-to-use-this-department.md, _qc-summary.md). A skill is "unchanged" (left
          # alone, .wired sentinel kept) ONLY when every link matches (which, with the
          # v1 digest already equal above, proves the hash-version-2 digest equal --
          # see _oc_links_same) AND every excluded shipped file is byte-identical.
          # Anything else is drift and gets the full copy, exactly as before this PR.
          # M6: this replaces two whole-tree --hash-version 2 passes (source +
          # destination re-read every byte) with a find of links only.
          if _oc_links_same "$EXTRACTED_DIR/$_rc_name" "$SKILLS_DIR/$_rc_name" \
             && _rc_shipped_excluded_same "$EXTRACTED_DIR/$_rc_name" "$SKILLS_DIR/$_rc_name"; then
            _RC_UNCHANGED_SKILLS="${_RC_UNCHANGED_SKILLS}${_rc_name} "
          else
            _RECHECK_DRIFT="${_RECHECK_DRIFT} ${_rc_name}"
          fi
        fi
      done < <(printf '%s\n' "$SRC_MANIFEST")
      # ONB-FASTUPDATE: skill 39's wire.sh step 05 writes a file INTO skill 38. Re-copying 38
      # deletes it while 39 would keep its .wired sentinel and never re-run. So whenever 38 is
      # re-copied, 39 is re-copied too (its sentinel goes, its wiring re-runs).
      case "$_RC_UNCHANGED_SKILLS" in
        *" 39-real-estate-playbook "*)
          case "$_RC_UNCHANGED_SKILLS" in
            *" 38-conversational-ai-system "*) ;;
            *) _RC_UNCHANGED_SKILLS="${_RC_UNCHANGED_SKILLS/ 39-real-estate-playbook / }" ;;
          esac ;;
      esac
      # M6: the unchanged set is proven. The copy loop and the wiring loop
      # consume it even when this run is NOT a same-version recheck (see the
      # pre-copy computation below, which sets the same flag on that path).
      _RC_UNCHANGED_READY=1
    else
      # No manifest = no proof of health. Fail toward syncing, never toward exit 0.
      _RECHECK_DRIFT="${_RECHECK_DRIFT} (content-manifest-unavailable)"
    fi
    for _rc_tree in shared-utils universal-sops; do
      [ -d "$EXTRACTED_DIR/$_rc_tree" ] || continue
      if ! _ocs_tree_in_sync "$EXTRACTED_DIR/$_rc_tree" "$SKILLS_DIR/$_rc_tree"; then
        _RECHECK_DRIFT="${_RECHECK_DRIFT} ${_rc_tree}"
      fi
    done
    # WIRED-SENTINEL GATE (v22.0.67 fix): the wiring loop below is the ONLY
    # code that writes .wired-<version> sentinels, so a content-current box
    # can still be UNWIRED (content synced without a completed wiring pass).
    # Exiting 0 here would skip the wiring loop forever. Count every numbered
    # skill dir the wiring loop would wire; if ANY lacks its
    # .wired-${ONBOARDING_VERSION} sentinel, force the full pass so the wiring
    # loop runs (idempotent -- it fast-skips already-sentinel'd skills).
    _MISSING_WIRED_SENTINELS=0
    for _wskill_dir in "$SKILLS_DIR"/[0-9]*/; do
      [ -d "$_wskill_dir" ] || continue
      case "$(basename "$_wskill_dir")" in *ARCHIVED*) continue ;; esac
      oc_skill_is_client_made "$(basename "$_wskill_dir")" && continue   # the client's own skill: never touched
      [ -f "$_wskill_dir/.wired-${ONBOARDING_VERSION}" ] || _MISSING_WIRED_SENTINELS=$((_MISSING_WIRED_SENTINELS + 1))
    done
    if [ "$_MISSING_WIRED_SENTINELS" -gt 0 ]; then
      echo "  ! [CONTENT RECHECK] content current but ${_MISSING_WIRED_SENTINELS} sentinels missing — falling through to wiring"
      _RECHECK_DRIFT="${_RECHECK_DRIFT} (wired-sentinels-incomplete:${_MISSING_WIRED_SENTINELS})"
    fi
    # ONB-FASTUPDATE: a missing sentinel is a WIRING gap, not a content gap. When it is
    # the ONLY drift, nothing is re-copied: the copy loop below skips every digest-equal
    # skill (keeping its .wired sentinel) and the wiring loop runs only the unwired ones.
    # (Before this, one skill whose installer can never finish -- 47-movie-producer in a
    # container -- forced a full 104-minute sync and re-wired all 78 skills every roll.)
    case "$(echo $_RECHECK_DRIFT)" in
      "(wired-sentinels-incomplete:"[0-9]*")") _RC_SENTINEL_ONLY=1 ;;
    esac
    if [ -z "$_RECHECK_DRIFT" ]; then
      # Skills content is current. But CONTENT currency and RUNTIME/DB
      # convergence are SEPARATE questions that must be answered BEFORE we
      # are allowed to exit -- a clean-but-behind Command Center, an
      # under-populated SOP library/embeddings table, a stale persona-index
      # sentinel, a never-registered weekly cron, or a duplicated/orphaned
      # AGENTS.md are each a case where falling through actually repairs
      # something, because the full pass reaches every one of those steps
      # further below (see CONTENT-RECHECK-CONVERGENCE-PROBES above for why
      # each probe is self-contained and what signal it reads). Every probe
      # runs regardless of what an earlier one found, so the log always shows
      # the FULL set of outstanding items, not just the first.
      # >>> CONTENT-RECHECK-CONVERGENCE-GATE-BEGIN (extracted verbatim by
      #     tests/unit/content-recheck-convergence-probes.test.sh)
      _CONVERGENCE_TRIGGERS=""
      _cc_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }Command Center currency"
      _sop_library_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }SOP library/embeddings population"
      _persona_index_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }persona-index sentinel"
      _weekly_cron_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }weekly-onboarding-update cron registration"
      _agents_md_hygiene_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }AGENTS.md dedup/orphan hygiene"
      _pending_flag_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }UPDATE PENDING flag currency"
      _cc_interview_flag_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }Command Center interview flag"
      _cc_stamp_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }Command Center provisioning stamps"

      if [ -z "$_CONVERGENCE_TRIGGERS" ]; then
        echo "  ✓ [CONTENT RECHECK] stamp current AND installed content matches source — nothing to do."
        # B3: content-current is NOT a licence to exit before the retirement
        # convergence check — run the SAME check the full pass uses, then exit.
        _content_current_exit
      fi
      echo "  ✗ [CONTENT RECHECK] skills content is current, but these convergence step(s) are OUTSTANDING: ${_CONVERGENCE_TRIGGERS}"
      echo "    Trying the FAST convergence-only sub-pass before committing to a full content sync..."
      # >>> CONVERGENCE-FAST-PATH-BEGIN (2026-08-10)
      # WHEN THIS RUNS: content is current (A3 digest match) but at least one
      # convergence probe fired. The old behavior fell through to the FULL
      # sync, which re-copies every numbered skill (rm -rf + cp -r per skill)
      # and re-runs the ~77s skill-content-hash.sh per skill on a ~450MB /
      # 16,789-file tree — a multi-minute hang on every already-current re-roll
      # (observed live: all 10 VPS boxes, deterministic). The convergence steps
      # the probes stand in for are SMALL, idempotent repairs; this sub-pass
      # runs exactly those, then re-probes. Only if a probe still fires after
      # the fast pass (or content genuinely drifted) do we fall through to the
      # full sync — the full pass remains the never-weaker backstop.
      # GUARDS: never deletes a healthy skill; never touches a dirty CC
      # checkout with uncommitted client work; every repair is idempotent and
      # reverts to the full pass on any uncertainty.
      _FAST_CONVERGED=1
      if [ -n "${_RECHECK_DRIFT:-}" ]; then
        # Content genuinely drifted — the full sync is required. Do not run
        # the fast path; fall straight through below.
        _FAST_CONVERGED=0
      else
        # --- CC currency (state=behind or state=dirty on a CC checkout) ----
        # Repair: fetch + fast-forward (merge --ff-only) to origin/main — but ONLY when
        # the checkout is clean (no uncommitted client work). A dirty checkout
        # is load-bearing (the probe's own comment: "uncommitted work on a
        # client box is load-bearing") — do NOT reset it; report and let the
        # full pass (which also refuses to touch it) surface the same state.
        # >>> CC-FASTPATH-BEGIN  (extracted verbatim by scripts/test-cc-update-leftovers.sh)
        for _fast_p in "${CC_APP_DIR:-}" "${BLACKCEO_COMMAND_CENTER_ROOT:-}" \
                      "$HOME/projects/command-center" "/data/projects/command-center" \
                      "$HOME/projects/blackceo-command-center" \
                      "/data/projects/blackceo-command-center" \
                      "$HOME/projects/mission-control" "$HOME/blackceo-command-center" \
                      "/opt/mission-control" "/app"; do
          [ -n "$_fast_p" ] || continue
          [ -d "$_fast_p/.git" ] || continue
          _fast_remote="$(git -C "$_fast_p" remote get-url origin 2>/dev/null || true)"
          case "$_fast_remote" in *command-center*) : ;; *) continue ;; esac
          # ONB-CCLEFTOVERS: an unfinished earlier git operation, or a marker left by a recovery that
          # failed, means the checkout is NOT fast-forwarded here (the full pass retries the recovery).
          _fast_gd="$(git -C "$_fast_p" rev-parse --absolute-git-dir 2>/dev/null || true)"
          if [ -n "$_fast_gd" ] && { [ -e "$_fast_gd/onboarding-cc-leftover-unresolved" ] \
               || [ -e "$_fast_gd/MERGE_HEAD" ] || [ -d "$_fast_gd/rebase-merge" ] || [ -d "$_fast_gd/rebase-apply" ] \
               || [ -e "$_fast_gd/CHERRY_PICK_HEAD" ] || [ -e "$_fast_gd/REVERT_HEAD" ] \
               || [ -n "$(git -C "$_fast_p" ls-files -u 2>/dev/null | head -n 1)" ]; }; then
            echo "    [fast-path] CC checkout $_fast_p has an unfinished earlier git operation (or a failed-recovery marker) — NOT fast-forwarded; the full pass retries the recovery."
            break
          fi
          # TRACKED changes only — the canonical spelling, inline because this
          # block is extracted verbatim and sourced standalone by
          # tests/unit/content-recheck-convergence-probes.test.sh.
          # `reset --hard` does not touch untracked files, so stray `??`
          # entries are no reason to refuse the repair.
          _fast_dirty="$(git -C "$_fast_p" status --porcelain 2>/dev/null | grep -v '^??' || true)"
          # ALWAYS fast-forward only. `reset --hard origin/main` threw away local
          # commits on a diverged checkout (D01: 14 and 8 commits on two boxes);
          # `merge --ff-only` is identical when HEAD is behind origin/main and
          # refuses when it is diverged, so the full pass handles that case.
          _fast_sync="merge --ff-only"
          if [ -n "$_fast_dirty" ]; then
            # Dirty is fine when upstream did not touch the edited files:
            # merge --ff-only keeps them. Never reset a dirty tree.
            _fast_ov=""; _fast_ov_rc=2
            if declare -F cc_dirty_overlap >/dev/null 2>&1; then
              if _fast_ov="$(cc_dirty_overlap "$_fast_p")"; then _fast_ov_rc=0; else _fast_ov_rc=$?; fi
            fi
            if [ "$_fast_ov_rc" != "0" ]; then
              echo "    [fast-path] CC checkout $_fast_p has uncommitted changes to TRACKED files (load-bearing) — NOT reset; full pass will surface the same state."
              [ -z "$_fast_ov" ] || { echo "    [fast-path] blocked by (modified locally AND changed upstream):"; printf '%s\n' "$_fast_ov" | head -n 20 | sed 's/^/      /'; }
              continue
            fi
            _fast_sync="merge --ff-only"
          fi
          if git -C "$_fast_p" fetch --quiet origin 2>/dev/null \
             && git -C "$_fast_p" $_fast_sync origin/main >/dev/null 2>&1; then
            echo "    [fast-path] CC checkout $_fast_p fast-forwarded to origin/main${_fast_dirty:+ (local-edits-preserved=$(printf '%s\n' "$_fast_dirty" | wc -l | tr -d '[:space:]'))}."
          else
            echo "    [fast-path] CC checkout $_fast_p could not be refreshed (offline? locked?) — full pass will retry."
          fi
          break
        done
        # <<< CC-FASTPATH-END
        # --- the Command Center DB both SOP repairs below read ---------------
        # The shared resolver (shared-utils/resolve_db.py) is the DB the running
        # CC uses: env/.env.local first, 0-byte decoys skipped, layout candidates
        # only with a `workspaces` table. The old "first existing file" pick
        # took a 0-byte decoy over the live board. Fallback (resolver absent):
        # the legacy pair, non-empty files only.
        _fast_cc_db=""
        _fast_resolve_db="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/resolve_db.py"
        [ -f "$_fast_resolve_db" ] || _fast_resolve_db="${EXTRACTED_DIR:-}/shared-utils/resolve_db.py"
        if [ -f "$_fast_resolve_db" ]; then
          _fast_cc_db="$(python3 "$_fast_resolve_db" --path 2>/dev/null || true)"
        fi
        if [ -z "$_fast_cc_db" ]; then
          for _fast_c in "/data/projects/command-center/mission-control.db" "$HOME/projects/command-center/mission-control.db"; do
            if [ -s "$_fast_c" ]; then _fast_cc_db="$_fast_c"; break; fi
          done
        fi
        # --- SOP library under-populated (U6c) ------------------------------
        if [ -n "${_U6C_SOPLIB_FAIL:-}" ]; then : # probe reported missing ingester / no reader — full pass handles it
        else
          _fast_sop_db="$_fast_cc_db"
          if [ -n "$_fast_sop_db" ] && [ -f "$_fast_sop_db" ]; then
            _fast_sop_canon="${_U6C_CANON:-2555}"
            _fast_sop_rows="$([ -n "$(command -v sqlite3 2>/dev/null)" ] && sqlite3 "$_fast_sop_db" "SELECT COUNT(*) FROM sops;" 2>/dev/null || echo 0)"
            _fast_sop_rows="${_fast_sop_rows:-0}"
            if [ "${_fast_sop_rows:-0}" -lt "${_fast_sop_canon}" ] 2>/dev/null; then
              _fast_ingest="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/sop-library/ingest-sop-library.sh"
              [ -f "$_fast_ingest" ] || _fast_ingest="${EXTRACTED_DIR:-}/shared-utils/sop-library/ingest-sop-library.sh"
              if [ -f "$_fast_ingest" ]; then
                echo "    [fast-path] SOP library under-populated (${_fast_sop_rows} < ${_fast_sop_canon}) — running ingest..."
                bash "$_fast_ingest" >/dev/null 2>&1 && echo "    [fast-path] SOP library ingest completed." || echo "    [fast-path] SOP library ingest failed (rc=$?) — full pass will retry."
              else
                echo "    [fast-path] ingest-sop-library.sh not found — full pass handles it."
              fi
            fi
          fi
        fi
        # --- SOP-embeddings under-populated (U6c2) --------------------------
        _fast_emb_db="$_fast_cc_db"
        if [ -n "$_fast_emb_db" ] && [ -f "$_fast_emb_db" ]; then
          _fast_emb_canon="${_U6C_EMB_CANON:-0}"
          if [ "${_fast_emb_canon:-0}" -gt 0 ] 2>/dev/null; then
            # COVERAGE, not raw rows (see U6c2).
            _fast_emb_rows="$([ -n "$(command -v sqlite3 2>/dev/null)" ] && sqlite3 "$_fast_emb_db" "SELECT COUNT(*) FROM sops s WHERE EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id = s.id);" 2>/dev/null || echo 0)"
            _fast_emb_rows="${_fast_emb_rows:-0}"
            if [ "${_fast_emb_rows:-0}" -lt "${_fast_emb_canon}" ] 2>/dev/null; then
              _fast_emb_ingest="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/sop-embed-once/embed-sops.sh"
              [ -f "$_fast_emb_ingest" ] || _fast_emb_ingest="${EXTRACTED_DIR:-}/shared-utils/sop-embed-once/embed-sops.sh"
              if [ -f "$_fast_emb_ingest" ]; then
                echo "    [fast-path] SOP-embeddings under-populated (${_fast_emb_rows} < ${_fast_emb_canon}) — running embedder..."
                bash "$_fast_emb_ingest" >/dev/null 2>&1 && echo "    [fast-path] SOP-embeddings ingest completed." || echo "    [fast-path] SOP-embeddings ingest failed (rc=$?) — full pass will retry."
              else
                echo "    [fast-path] embed-sops.sh not found — full pass handles it."
              fi
            fi
          fi
        fi
        # --- persona-index provisioner (U6b) --------------------------------
        _fast_pidx="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/provision-persona-index.sh"
        [ -f "$_fast_pidx" ] || _fast_pidx="${EXTRACTED_DIR:-}/shared-utils/provision-persona-index.sh"
        if [ -f "$_fast_pidx" ]; then
          echo "    [fast-path] provisioning persona index..."
          bash "$_fast_pidx" >/dev/null 2>&1 && echo "    [fast-path] persona index provisioned." || echo "    [fast-path] persona-index provisioning failed (rc=$?) — full pass will retry."
        fi
        # --- weekly-onboarding-update cron (U6c-adjacent) -------------------
        if command -v install_onboarding_resume_cron >/dev/null 2>&1; then
          echo "    [fast-path] registering weekly onboarding-update cron..."
          install_onboarding_resume_cron >/dev/null 2>&1 && echo "    [fast-path] weekly cron registered." || echo "    [fast-path] weekly cron registration failed (rc=$?) — full pass will retry."
        fi
        # --- AGENTS.md dedup / orphan hygiene -------------------------------
        if [ -f "${EXTRACTED_DIR:-}/scripts/apply-fleet-standards.sh" ]; then
          echo "    [fast-path] running AGENTS.md hygiene..."
          bash "${EXTRACTED_DIR:-}/scripts/apply-fleet-standards.sh" >/dev/null 2>&1 && echo "    [fast-path] AGENTS.md hygiene complete." || echo "    [fast-path] AGENTS.md hygiene reported non-zero (rc=$?) — full pass will retry."
        fi
        # --- PENDING flag ----------------------------------------------------
        for _fast_pending in "${PENDING_PATHS[@]:-}"; do
          [ -n "$_fast_pending" ] || continue
          if [ -f "$_fast_pending" ]; then
            rm -f "$_fast_pending" 2>/dev/null && echo "    [fast-path] cleared UPDATE PENDING flag at $_fast_pending."
          fi
        done
      fi
      if [ "$_FAST_CONVERGED" -eq 1 ]; then
        # Re-probe once. If clean now, we are done WITHOUT the expensive sync.
        _CONVERGENCE_TRIGGERS=""
        _cc_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }Command Center currency"
        _sop_library_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }SOP library/embeddings population"
        _persona_index_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }persona-index sentinel"
        _weekly_cron_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }weekly-onboarding-update cron registration"
        _agents_md_hygiene_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }AGENTS.md dedup/orphan hygiene"
        _pending_flag_currency_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }UPDATE PENDING flag currency"
        _cc_interview_flag_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }Command Center interview flag"
        _cc_stamp_probe || _CONVERGENCE_TRIGGERS="${_CONVERGENCE_TRIGGERS}${_CONVERGENCE_TRIGGERS:+; }Command Center provisioning stamps"
        if [ -z "$_CONVERGENCE_TRIGGERS" ]; then
          echo "  ✓ [CONVERGENCE FAST PATH] all outstanding convergence steps repaired without a content sync — nothing to do."
          # B3: same content-current gate as the plain recheck exit above.
          _content_current_exit
        fi
        echo "  ✗ [CONVERGENCE FAST PATH] still outstanding after the fast pass: ${_CONVERGENCE_TRIGGERS}"
        echo "    Proceeding with a full pass so they run — the fast path is exhausted, the full pass is the backstop."
      fi
      # <<< CONVERGENCE-FAST-PATH-END
      echo "  ✗ [CONTENT RECHECK] skills content is current, but these convergence step(s) are OUTSTANDING: ${_CONVERGENCE_TRIGGERS}"
      echo "    Proceeding with a full pass so they run — the version/content stamp is not a signal for any of them."
      # <<< CONTENT-RECHECK-CONVERGENCE-GATE-END
    fi
    # Fable F3 (3b): empty drift list triggers NOTHING — but ONLY when no
    # convergence trigger is still outstanding. Content is current (drift
    # computed empty above) and the fast path already ran; falling through
    # here printed a bare "DRIFTED:" then full-synced + recorded a rollback
    # for no reason (Mac pass2 final4). Empty/whitespace-only drift exits via
    # the single content-current gate instead. Genuine drift and sentinel-only
    # drift are non-empty strings and still fall through, and empty drift with
    # outstanding _CONVERGENCE_TRIGGERS still falls through too: the full pass
    # is the backstop that repairs them, exiting 0 here would cancel it.
    if [ -z "$(printf '%s' "${_RECHECK_DRIFT:-}" | tr -d '[:space:]')" ] && [ -z "${_CONVERGENCE_TRIGGERS:-}" ]; then
      echo "  ✓ [CONTENT RECHECK] stamp current, no trees drifted — nothing to do (empty drift list triggers no sync)."
      _content_current_exit
    fi
    echo "  ✗ [CONTENT RECHECK] stamp is current but these trees DRIFTED:${_RECHECK_DRIFT}"
    if [ "$_RC_SENTINEL_ONLY" = "1" ]; then
      echo "    Content is identical to source: NO skill is re-copied. Only the skill(s) missing a .wired sentinel are wired."
    else
      echo "    Proceeding with a content sync of the drifted skills only — digest-equal skills keep their files and .wired sentinels."
    fi
  fi

  # v10.15.48 (FIX 1): source the onboarding STATE MACHINE + verification GATE.
  # Seed the state file with every non-archived skill at "pending" from the
  # freshly-pulled source. Statuses then advance downloaded -> wired -> qc-passed
  # as the run progresses; the "complete" report is GATED on these (below).
  # v17.0.19 FIX: resolve + source the onboarding-state shim ROBUSTLY by absolute
  # path — prefer the freshly-pulled tree ($ONBOARDING_DIR), fall back to this
  # updater's own dir ($_SCRIPT_DIR) so the obs_* API stays reachable even if
  # $ONBOARDING_DIR is somehow unset. The shim DEFINES the obs_* honesty
  # state-machine + verification GATE (obs_seed_state / obs_verify_skill /
  # obs_gate_summary / ...); sourcing the canonical oc_* lib ALONE does NOT define
  # obs_*, which is why the seed printed "obs_seed_state: command not found" and the
  # verification gate (command -v obs_verify_skill) degraded to file-sync-only on
  # every roll. After sourcing we SELF-VERIFY obs_seed_state is actually defined
  # before invoking it, so a bundle mismatch degrades LOUDLY (clear message)
  # instead of emitting a raw "command not found".
  _OBS_SHIM=""
  for _obs_cand in "$ONBOARDING_DIR/scripts/onboarding-state.sh" "${_SCRIPT_DIR:-}/scripts/onboarding-state.sh"; do
    if [ -n "$_obs_cand" ] && [ -f "$_obs_cand" ]; then _OBS_SHIM="$_obs_cand"; break; fi
  done
  if [ -n "$_OBS_SHIM" ]; then
    # shellcheck disable=SC1090
    source "$_OBS_SHIM"
    # v17.0.21: source the SHARED onboarding-resume cron installer (repo-root lib)
    # so the roll/hot-patch path can install the SAME SILENT, bounded, self-removing
    # resume cron install.sh registers — no copy-paste drift. Sourced NOW (before the
    # temp-clone cleanup below) so the function persists in-shell; the prompt file it
    # reads is persisted to $OC_PERSISTENT_SCRIPTS_DIR just below.
    for _rc_lib in "$ONBOARDING_DIR/lib-onboarding-resume-cron.sh" "${_SCRIPT_DIR:-}/lib-onboarding-resume-cron.sh"; do
      if [ -n "$_rc_lib" ] && [ -f "$_rc_lib" ]; then
        # shellcheck disable=SC1090
        source "$_rc_lib"; break
      fi
    done
    # v21.3.1: same conditional-source shape as the workspace resolver -- if the
    # lib was absent the loop above sourced NOTHING and this line replaced the
    # installer with a SILENT no-op, so the roll reported success while the
    # self-healing resume cron was never registered. Announce the degradation.
    if ! command -v install_onboarding_resume_cron >/dev/null 2>&1; then
      echo "  ⚠ lib-onboarding-resume-cron.sh not found (looked in \$ONBOARDING_DIR and \${_SCRIPT_DIR}) -- install_onboarding_resume_cron() is a NO-OP for this run: the self-healing onboarding-resume cron will NOT be registered."
      install_onboarding_resume_cron() { :; }
    fi
    if command -v obs_seed_state >/dev/null 2>&1; then
      obs_seed_state "$ONBOARDING_VERSION" "$EXTRACTED_DIR" || echo "  ⚠ onboarding-state seed reported an issue (continuing)"
    else
      echo "  ⚠ onboarding-state.sh sourced ($_OBS_SHIM) but obs_seed_state is UNDEFINED -- honesty gate disabled for this run (bundle mismatch)."
    fi
  else
    echo "  ⚠ onboarding-state.sh not found in pulled repo -- honesty gate disabled for this run (older bundle?)"
    # v21.3.1: say the SECOND consequence out loud. This same file defines
    # obs_resolve_workspace(); without it every workspace lookup this run falls
    # back to reading openclaw.json directly (announced per call by
    # oc_resolve_workspace_announced), and if that also fails the run REFUSES to
    # write rather than guessing a path.
    echo "  ⚠ obs_resolve_workspace() is therefore UNDEFINED for this run -- workspace lookups will use the announced openclaw.json fallback, and will REFUSE to write if that fails."
  fi

  # A way back from this update, WITHOUT copying the skills folder.
  # NO-SKILLS-BACKUP-COPY-V1: this used to write a full skills-backup-<ts> copy of
  # $SKILLS_DIR (hundreds of MB) on every run. The repo-owned folders are files from one
  # commit of the onboarding repo, recorded in the content manifest, so the previous state
  # is that commit plus a small patch of this box's own changes. scripts/skills-rollback.sh
  # records exactly that (restore: `skills-rollback.sh restore <dir>`). Only a box with no
  # recorded commit at all (exit 3: fresh or pre-manifest install) or a failed record falls
  # back to the old one-time copy, so an update is never left with no way back.
  # D04: on Contabo $HOME is the throwaway container layer; the backups live on the volume.
  if _SKILLS_BACKUP_ROOT="$(oc_persist_root 2>/dev/null)"; then
    _SKILLS_BACKUP_ROOT="$_SKILLS_BACKUP_ROOT/backups"
  else
    _SKILLS_BACKUP_ROOT="$HOME/Downloads/openclaw-backups"
  fi
  if [ -d "$SKILLS_DIR" ] && [ "$(ls -A "$SKILLS_DIR" 2>/dev/null)" ]; then
    ROLLBACK_DIR="$_SKILLS_BACKUP_ROOT/skills-rollback-$(date +%Y%m%d-%H%M%S)"
    _RB_GITDIR=""; [ -d "$EXTRACTED_DIR/.git" ] && _RB_GITDIR="$EXTRACTED_DIR/.git"
    _rb_rc=0
    bash "$EXTRACTED_DIR/scripts/skills-rollback.sh" snapshot "$SKILLS_DIR" "$ROLLBACK_DIR" "$_RB_GITDIR" || _rb_rc=$?
    if [ "$_rb_rc" -eq 0 ]; then
      oc_backup_prune "$_SKILLS_BACKUP_ROOT" "skills-rollback-" "$ROLLBACK_DIR"
    else
      if [ "$_rb_rc" -eq 3 ]; then
        echo "  No previous commit is recorded on this box yet -- one-time full skills backup."
      else
        echo "  ⚠ Could not record the no-copy rollback (rc=$_rb_rc) -- falling back to a full skills backup."
      fi
      rm -rf "$ROLLBACK_DIR" 2>/dev/null || true
      # RETENTION (OPENCLAW-BACKUP-RETENTION-V1): pre-check disk BEFORE copying a byte (a
      # half-written backup is worse than none), prune to the newest N only AFTER this
      # run's copy has landed.
      BACKUP_DIR="$_SKILLS_BACKUP_ROOT/skills-backup-$(date +%Y%m%d-%H%M%S)"
      _SKILLS_BACKUP_KB="$(oc_backup_size_kb "$SKILLS_DIR")"
      if ! oc_backup_precheck_disk "$BACKUP_DIR" "$_SKILLS_BACKUP_KB" "skills backup of $SKILLS_DIR"; then
        echo "  ✗ Refusing to update skills without a way back. Free disk and re-run."
        exit 1
      fi
      echo "  Creating backup: $BACKUP_DIR"
      mkdir -p "$BACKUP_DIR"
      # -R preserves the old-SOP-path symlinks so a rollback restores the move,
      # not a de-linked copy (BSD cp -r dereferences them).
      cp -R "$SKILLS_DIR"/* "$BACKUP_DIR/" 2>/dev/null || true
      # Prune ONLY after the new backup exists — never delete the only good one.
      if [ -d "$BACKUP_DIR" ]; then
        oc_backup_prune "$_SKILLS_BACKUP_ROOT" "skills-backup-" "$BACKUP_DIR"
      else
        echo "  [backup-prune] SKIPPED: this run's backup dir was not created — nothing pruned"
      fi
    fi
  fi
  # END NO-SKILLS-BACKUP-COPY-V1

  # Ensure skills directory exists
  mkdir -p "$SKILLS_DIR"

  # RETIRE ARCHIVED SKILLS' OLD LIVE COPIES. The copy loop below skips *-ARCHIVED
  # folders, so a skill archived on main (11-superdesign, 21-tavily-search, ...)
  # kept its old LIVE folder on every box forever. The authority is
  # docs/archived-skill-tombstones.json: each key "NN-name-ARCHIVED" retires the
  # live "NN-name" folder. It is MOVED (not deleted) to <root>/retired-skills/,
  # outside the skills dir, so nothing scans it and it can be put back by hand.
  # Symlinks and any live folder that is not a plain directory are left alone.
  # Non-fatal: a failure here never aborts the roll.
  _TOMB_JSON="$EXTRACTED_DIR/docs/archived-skill-tombstones.json"
  if [ -f "$_TOMB_JSON" ] && command -v python3 >/dev/null 2>&1; then
    _RETIRE_DEST="$(dirname "$SKILLS_DIR")/retired-skills"
    python3 - "$_TOMB_JSON" "$SKILLS_DIR" "$_RETIRE_DEST" <<'PYEOF' || echo "  ⚠ archived-skill retirement skipped (non-fatal)" >&2
import json, os, shutil, sys, time
tomb, skills, dest = sys.argv[1:4]
for key in sorted(json.load(open(tomb)).get("archived", {})):
    if not key.endswith("-ARCHIVED"):
        continue
    live = os.path.join(skills, key[:-len("-ARCHIVED")])
    if os.path.islink(live) or not os.path.isdir(live):
        continue
    os.makedirs(dest, exist_ok=True)
    target = os.path.join(dest, os.path.basename(live))
    if os.path.exists(target):
        target += "-" + time.strftime("%Y%m%d%H%M%S")
    shutil.move(live, target)
    print("  ✓ retired archived skill %s -> %s" % (os.path.basename(live), target))
PYEOF
  fi

  # PLAIN-WORDS "WHAT CHANGED" for the UPDATE PENDING flag. Computed HERE because
  # the copy loop below overwrites the live skill-version.txt files and the temp
  # bundle (with its CHANGELOG) is deleted long before the flag is written.
  # scripts/update-summary.py never fails; empty output just means no extra lines.
  UPDATE_SUMMARY_TEXT=""
  if [ -f "$EXTRACTED_DIR/scripts/update-summary.py" ] && command -v python3 >/dev/null 2>&1; then
    UPDATE_SUMMARY_TEXT="$(python3 "$EXTRACTED_DIR/scripts/update-summary.py" "${CURRENT_VERSION:-}" "$ONBOARDING_VERSION" "$EXTRACTED_DIR/CHANGELOG.md" "$EXTRACTED_DIR" "$SKILLS_DIR" 2>/dev/null || true)"
  fi

  # M6 (canary-r6 duration): prove per-skill "unchanged" on EVERY path, not
  # only the same-version recheck. On a version-bump roll the copy loop used
  # to rm -rf + cp -R every skill even when its bytes were identical to the
  # source (the source manifest is already computed at A2). One destination
  # hash pass here marks each skill whose v1 digest matches, whose links
  # match, and whose hash-excluded shipped files match -- the same proof the
  # recheck uses -- and the copy loop below skips exactly those skills.
  # Outputs are identical: a skipped skill keeps its folder, its .wired
  # sentinel and its box-state files, which is precisely what the recheck
  # path already guarantees. Any doubt (no manifest, no dest tree, unreadable
  # digest) leaves the skill unmarked and it is copied as before.
  if [ -z "${_RC_UNCHANGED_READY:-}" ] && [ -n "$SRC_MANIFEST" ] \
     && [ -f "$_CONTENT_HASH_SCRIPT" ] && [ -d "$SKILLS_DIR" ]; then
    _OC_PRE_COPY_MANIFEST="$(bash "$_CONTENT_HASH_SCRIPT" "$SKILLS_DIR" 2>/dev/null || true)"
    if [ -n "$_OC_PRE_COPY_MANIFEST" ]; then
      while IFS='|' read -r _pc_name _pc_src_digest; do
        [ -n "$_pc_name" ] || continue
        case "$_pc_name" in __TREE_SHA__|*ARCHIVED*) continue ;; esac
        [ -d "$SKILLS_DIR/$_pc_name" ] || continue
        _pc_dest_digest="$(printf '%s\n' "$_OC_PRE_COPY_MANIFEST" \
                           | awk -F'|' -v n="$_pc_name" '$1==n {print $2; exit}')"
        if [ -n "$_pc_dest_digest" ] && [ "$_pc_dest_digest" = "$_pc_src_digest" ] \
           && _oc_links_same "$EXTRACTED_DIR/$_pc_name" "$SKILLS_DIR/$_pc_name" \
           && _rc_shipped_excluded_same "$EXTRACTED_DIR/$_pc_name" "$SKILLS_DIR/$_pc_name"; then
          _RC_UNCHANGED_SKILLS="${_RC_UNCHANGED_SKILLS}${_pc_name} "
        fi
      done < <(printf '%s\n' "$SRC_MANIFEST")
      # Same 38/39 coupling as the recheck: re-copying 38 deletes the file
      # skill 39's wire.sh wrote into it, so 39 must not stay marked when 38
      # is copied.
      case "$_RC_UNCHANGED_SKILLS" in
        *" 39-real-estate-playbook "*)
          case "$_RC_UNCHANGED_SKILLS" in
            *" 38-conversational-ai-system "*) ;;
            *) _RC_UNCHANGED_SKILLS="${_RC_UNCHANGED_SKILLS/ 39-real-estate-playbook / }" ;;
          esac ;;
      esac
      _RC_UNCHANGED_READY=1
      echo "  [M6] pre-copy content proof: $(echo $_RC_UNCHANGED_SKILLS | wc -w) skill(s) byte-identical to source -- copy skipped for those, copied for the rest"
    fi
  fi

  # Copy new skills
  echo "  Installing skills to $SKILLS_DIR..."
  NEW_SKILLS_CSV=""
  SKIPPED_COUNT=0
  # ponytail: legacy nested skill folders (repo skills/<NN>-*) ship beside the
  # top-level ones. Promote them into the extracted root so the [0-9]*/ copy
  # loop, the content hash and oc_skill_is_client_made all see one layout.
  # Upgrade path: delete this block once no skills/<NN>-* folder remains.
  if [ -d "$EXTRACTED_DIR/skills" ]; then
    for _nested_skill in "$EXTRACTED_DIR/skills"/[0-9]*/; do
      [ -d "$_nested_skill" ] || continue
      _nested_name="$(basename "$_nested_skill")"
      case "$_nested_name" in *ARCHIVED*) continue ;; esac
      if [ ! -e "$EXTRACTED_DIR/$_nested_name" ]; then
        cp -R "${_nested_skill%/}" "$EXTRACTED_DIR/" 2>/dev/null || true
      fi
    done
    unset _nested_skill _nested_name
  fi
  for SKILL_DIR in "$EXTRACTED_DIR"/[0-9]*/; do
    [ -d "$SKILL_DIR" ] || continue
    SKILL_NAME=$(basename "$SKILL_DIR")

    # Skip archived skills
    case "$SKILL_NAME" in *ARCHIVED*) continue ;; esac

    # --only filter: if ONLY_SKILLS is set, install only matching prefixes
    if [ -n "$ONLY_SKILLS" ]; then
      SKILL_PREFIX=$(echo "$SKILL_NAME" | cut -d'-' -f1)
      MATCH="false"
      OIFS=$IFS; IFS=','
      for want in $ONLY_SKILLS; do
        want_trimmed=$(echo "$want" | tr -d '[:space:]')
        if [ "$SKILL_PREFIX" = "$want_trimmed" ]; then
          MATCH="true"
          break
        fi
      done
      IFS=$OIFS
      if [ "$MATCH" != "true" ]; then
        SKIPPED_COUNT=$((SKIPPED_COUNT + 1))
        continue
      fi
    fi

    # Check if this is a NEW skill (doesn't exist in current install)
    if [ ! -d "$SKILLS_DIR/$SKILL_NAME" ]; then
      # Track for flag + Telegram
      if [ -z "$NEW_SKILLS_CSV" ]; then
        NEW_SKILLS_CSV="$SKILL_NAME"
      else
        NEW_SKILLS_CSV="$NEW_SKILLS_CSV, $SKILL_NAME"
      fi
      echo ""
      echo "  🆕 NEW SKILL DETECTED: $SKILL_NAME"
      echo "  ============================================"
      echo "  This skill requires ACTIVATION after install."
      echo "  The agent MUST follow these steps:"
      echo ""
      echo "  a. READ all files (Teach Yourself Protocol)"
      echo "     → SKILL.md, INSTALL.md, CORE_UPDATES.md, QC.md"
      echo "     → Plus any references/*.md files"
      echo ""
      echo "  b. CHECK prerequisites, search .env files"
      echo "     → Verify API keys, credentials, software"
      echo "     → Check ~/.openclaw/skills/ for dependencies"
      echo ""
      echo "  c. EXECUTE setup (different from reading!)"
      echo "     → Follow INSTALL.md activation steps"
      echo "     → Copy scripts, create files, run commands"
      echo "     → 'Teach Yourself' means READ. 'Activate' means EXECUTE."
      echo ""
      echo "  d. APPLY CORE_UPDATES.md surgically"
      echo "     → Add to AGENTS.md, TOOLS.md, MEMORY.md"
      echo "     → Update HEARTBEAT.md if needed"
      echo ""
      echo "  e. RUN QC.md checks"
      echo "     → Verify all components work"
      echo "     → Test API connections"
      echo ""
      echo "  f. TELL client what was set up"
      echo "     → List activated features"
      echo "     → Note any pending items"
      echo ""
      echo "  ============================================"
    fi

    # ONB-FASTUPDATE: same-version recheck proved this skill's content digest equals the
    # source, so there is nothing to copy. Leave the folder (and its .wired-<version>
    # sentinel, which is NOT on the box-state keep-list) exactly as it is.
    if [ "${_RC_UNCHANGED_READY:-0}" = "1" ] && [ -d "$SKILLS_DIR/$SKILL_NAME" ]; then
      case "${_RC_UNCHANGED_SKILLS:- }" in
        *" $SKILL_NAME "*)
          echo "    Unchanged: $SKILL_NAME (content digest matches source; not re-copied, .wired sentinel kept)"
          command -v obs_set_status >/dev/null 2>&1 && obs_set_status "$SKILL_NAME" "downloaded"
          continue
          ;;
      esac
    fi

    # Remove old version if exists.
    # GUARDED (2026-09-17). A bare `rm -rf` here deleted everything it could,
    # returned 1 on the one path it could not, and `set -e` then killed the
    # updater silently with the skill already gutted. oc_remove_tree_guarded
    # proves the tree is removable BEFORE it removes anything, so a blocked
    # skill stays whole and the operator gets one actionable line.
    # Box-local state on the allow-list (owner pins) is saved first and put
    # back after the copy; see oc_skill_box_state_paths.
    # >>> X11-GATE-BEGIN (S75-X11 release gate; extracted verbatim by tests/test_x11_install_gate.py)
    # Skill 75 only. rc 0 = gate allowed. rc 20 = refuse mode said no: skill 75
    # is left untouched. Anything else (10 = no s75.x11.backup-authorization/v1
    # record = DEFAULT) = warn-and-preserve: log it, never fail the roll, and
    # keep the files the reviewed manifest targets (stashed here, put back below
    # only where the release does not ship them). No manifest = empty list =
    # the update behaves exactly as before, so existing installs are not broken.
    # This block only sets _x11_skip; the `continue` that skips this skill's
    # remaining steps sits on the first line after the end marker below, so the
    # marked text stays runnable on its own and the test can prove the skip.
    _x11_rc=0
    _x11_keep=""
    _x11_keep_list=""
    _x11_skip=0
    if [ "$SKILL_NAME" = "75-drama-song-ad-factory" ]; then
      _x11_out="$(bash "$SKILL_DIR/scripts/core/x11_install_gate.sh" 2>&1)" || _x11_rc=$?
      echo "$_x11_out"
    fi
    if [ "$_x11_rc" = "20" ]; then
      echo "  ✗ [x11-gate] skill $SKILL_NAME NOT updated (refuse mode); existing copy left intact"
      _x11_skip=1
    elif [ "$_x11_rc" != "0" ]; then
      _x11_keep_list="$(bash "$SKILL_DIR/scripts/core/x11_install_gate.sh" preserve-list 2>/dev/null || true)"
      if [ -n "$_x11_keep_list" ]; then
        _x11_keep="$(mktemp -d "${TMPDIR:-/tmp}/oc-x11-keep.XXXXXX" 2>/dev/null || true)"
        if [ -z "$_x11_keep" ]; then
          echo "  ✗ [x11-gate] could not make a keep folder - skill 75 left untouched this roll"
          _x11_skip=1
        else
          while IFS= read -r _x11_rel; do
            [ -n "$_x11_rel" ] || continue
            [ -f "$SKILLS_DIR/$SKILL_NAME/$_x11_rel" ] || continue
            mkdir -p "$_x11_keep/$(dirname "$_x11_rel")" \
              && cp -p "$SKILLS_DIR/$SKILL_NAME/$_x11_rel" "$_x11_keep/$_x11_rel" \
              || echo "  ⚠ [x11-gate] could not set aside $_x11_rel"
          done <<X11EOF
$_x11_keep_list
X11EOF
        fi
      fi
    fi
    if [ "$_x11_skip" = "0" ]; then
    oc_skill_box_state_save "$SKILL_NAME" "$SKILLS_DIR/$SKILL_NAME" || true
    oc_remove_tree_guarded "$SKILLS_DIR/$SKILL_NAME" "skill"

    # Copy new version.
    # IMPORTANT: strip the trailing slash from SKILL_DIR before passing to cp.
    # The glob pattern [0-9]*/ always appends a trailing slash.
    # `cp -r "path/01-skill/" dest/` copies the CONTENTS of 01-skill/ flat
    # into dest/ (the dir itself is not created) -- this is the root cause of
    # the "132 loose files dumped into ~/.openclaw/skills/" flatten bug.
    # `cp -r "path/01-skill" dest/` (no trailing slash) copies the dir as a
    # named subdirectory, producing dest/01-skill/ as intended.
    # Skill 23 department-groups.json and department-groups.d/ ship inside this wholesale per-skill copy.
    cp -R "${SKILL_DIR%/}" "$SKILLS_DIR/"
    _RC_COPIED_COUNT=$((${_RC_COPIED_COUNT:-0} + 1))
    oc_skill_box_state_restore "$SKILL_NAME" "$SKILLS_DIR/$SKILL_NAME" || true
      if [ -n "$_x11_keep" ]; then
        (cd "$_x11_keep" && find . -type f) | while IFS= read -r _x11_rel; do
          if [ -e "$SKILLS_DIR/$SKILL_NAME/$_x11_rel" ]; then continue; fi
          mkdir -p "$SKILLS_DIR/$SKILL_NAME/$(dirname "$_x11_rel")" \
            && cp -p "$_x11_keep/$_x11_rel" "$SKILLS_DIR/$SKILL_NAME/$_x11_rel" \
            && echo "  [x11-gate] kept manifest-targeted file the release does not ship: $_x11_rel"
        done
        rm -rf "$_x11_keep"
      fi
    fi
    # <<< X11-GATE-END
    [ "${_x11_skip:-0}" = 1 ] && continue

    # >>> X11-GATE-TAIL-BEGIN (S75-X11 gate tail: pin, verify, Updated; extracted verbatim by tests/test_x11_install_gate.py)
    # ENGINE-PIN RE-STAMP (2026-10-13). Skill 59's `verify.sh stamp-pin`
    # recomputes ENGINE-PIN.sha256 over its enforcement set (the entry script,
    # ENGINE-MANIFEST.json and the four guard scripts), and the entry's own
    # GATE 3 (AF-AE-HASH-PIN) refuses to dispatch on a stale pin. So a freshly
    # copied skill whose manifest changed would otherwise land DEAD on the box
    # until somebody remembered to restamp by hand. Restamp right here, inside
    # the copy loop, for any skill that ships both a verify.sh and a pin file.
    # FAIL-SAFE: a stamp that fails WARNs and the roll continues -- a pin this
    # updater could not write must never take down the whole update.
    if [ -f "$SKILLS_DIR/$SKILL_NAME/verify.sh" ] \
       && [ -f "$SKILLS_DIR/$SKILL_NAME/ENGINE-PIN.sha256" ]; then
      # BOUNDED (BOUNDED-CHILD-V1). This child used to be unbounded. A stamp that
      # cannot finish is UNVERIFIED, never a pass, and never takes down the roll.
      _sp_secs="$(oc_bounded_seconds "${OPENCLAW_STAMP_PIN_TIMEOUT_SECONDS:-120}" 120)"
      _sp_rc=0
      oc_bounded_run "$_sp_secs" stamp-pin bash "$SKILLS_DIR/$SKILL_NAME/verify.sh" stamp-pin >>"${LOG_FILE:-/dev/null}" 2>&1 || _sp_rc=$?
      if [ "$_sp_rc" = "124" ]; then
        echo "    [stamp-pin] UNVERIFIED: $SKILL_NAME ENGINE-PIN.sha256 re-stamp TIMED OUT after ${_sp_secs}s -- child and descendants killed, files kept, roll continues (pin may be stale; run '$SKILLS_DIR/$SKILL_NAME/verify.sh stamp-pin' by hand)"
      elif [ "$_sp_rc" != "0" ]; then
        echo "    [stamp-pin] WARN: $SKILL_NAME ENGINE-PIN.sha256 re-stamp FAILED (rc=$_sp_rc) -- continuing (the pin may be stale; run '$SKILLS_DIR/$SKILL_NAME/verify.sh stamp-pin' by hand)"
      fi
    fi

    # VERIFY AFTER COPY (Fix 11.3). Sits AFTER the stamp-pin block on purpose:
    # a skill whose pin was just restamped must be verified against the new
    # pin, not the stale one. FAIL-SAFE: warn and continue, matching the
    # stamp-pin rule above — one skill's check never takes down the roll.
    if [ -f "$SKILLS_DIR/$SKILL_NAME/verify.sh" ]; then
      # BOUNDED (BOUNDED-CHILD-V1). THIS is the child that actually spun: a
      # verify.sh with no deadline hung the whole roll. It is killed at the
      # deadline, the skill stays UNVERIFIED, and the next skill is attempted.
      _vf_secs="$(oc_bounded_seconds "${OPENCLAW_VERIFY_TIMEOUT_SECONDS:-180}" 180)"
      _vf_rc=0
      _vf_out="$(mktemp "${TMPDIR:-/tmp}/oc-verify-out.XXXXXX" 2>/dev/null || echo /dev/null)"
      oc_bounded_run "$_vf_secs" verify bash "$SKILLS_DIR/$SKILL_NAME/verify.sh" >"$_vf_out" 2>&1 || _vf_rc=$?
      cat "$_vf_out" >>"${LOG_FILE:-/dev/null}" 2>/dev/null || true
      # E6: a FAILED line always carries its cause (last lines of the script's own output).
      if [ "$_vf_rc" != "0" ] && [ "$_vf_rc" != "124" ] && [ "$_vf_out" != "/dev/null" ]; then
        echo "    [verify] cause (last 12 lines of $SKILL_NAME verify.sh output):"
        tail -n 12 "$_vf_out" 2>/dev/null | sed 's/^/        | /'
      fi
      [ "$_vf_out" = "/dev/null" ] || rm -f "$_vf_out"
      if [ "$_vf_rc" = "124" ]; then
        echo "    [verify] UNVERIFIED: $SKILL_NAME post-copy verify.sh TIMED OUT after ${_vf_secs}s -- child and descendants killed, files kept, roll continues (run 'bash $SKILLS_DIR/$SKILL_NAME/verify.sh' by hand)"
      elif [ "$_vf_rc" != "0" ]; then
        echo "    [verify] WARN: $SKILL_NAME post-copy verify.sh FAILED (rc=$_vf_rc) -- continuing (run 'bash $SKILLS_DIR/$SKILL_NAME/verify.sh' by hand)"
      fi
    fi

    echo "    Updated: $SKILL_NAME"
    # FIX 1: state transition -- files are on disk = DOWNLOADED (NOT installed).
    command -v obs_set_status >/dev/null 2>&1 && obs_set_status "$SKILL_NAME" "downloaded"
    # <<< X11-GATE-TAIL-END
  done

  # ----------------------------------------------------------
  # SKILL-NUMBER COLLISION NOTE (2026-10-05, made report-only 2026-10-29). /def
  # (diagnose-explain-fix) was hand-installed at slot 70, which belongs to
  # 70-lean-core-file-system, and now ships as 73-diagnose-explain-fix. This step
  # used to REMOVE the old 70-diagnose-explain-fix folder. It no longer does: that
  # folder is not shipped by this repo, so it is the box owner's (a hand-installed
  # copy, possibly edited) and the standing rule is that the update never deletes,
  # moves or modifies a skill folder the repo does not ship. It is only reported.
  # ----------------------------------------------------------
  _STRAY_DEF="$SKILLS_DIR/70-diagnose-explain-fix"
  if [ -d "$_STRAY_DEF" ] && [ -f "$SKILLS_DIR/73-diagnose-explain-fix/SKILL.md" ] \
     && grep -q '^name: diagnose-explain-fix' "$_STRAY_DEF/SKILL.md" 2>/dev/null; then
    echo "    Note: 70-diagnose-explain-fix is an older hand-installed copy of 73-diagnose-explain-fix; left in place (never deleted -- remove it by hand if you no longer want it)"
  fi
  unset _STRAY_DEF

  # ----------------------------------------------------------
  # v14.24.0: Refresh shared-utils/ on every update so PR-delivered helpers
  # (adaptive_weights.py, prebuilt-index manifest) reach update-only boxes.
  # Mirrors install.sh:2876-2882.
  # ----------------------------------------------------------
  _SHAREDUTILS_STATUS="ok"
  if [ -d "$EXTRACTED_DIR/shared-utils" ]; then
    mkdir -p "$SKILLS_DIR/shared-utils"
    cp -R "$EXTRACTED_DIR/shared-utils/." "$SKILLS_DIR/shared-utils/"
    chmod +x "$SKILLS_DIR/shared-utils/"*.sh "$SKILLS_DIR/shared-utils/"*.py 2>/dev/null || true
    # v20.0.11: VERIFY the refresh actually landed every source top-level entry.
    # shared-utils/ (incl. sop-embed-once/) is NOT covered by the A3 numbered-skill
    # content-gate (skill-content-hash.sh enumerates only [0-9]* dirs), so a silently
    # partial cp here previously left boxes missing entire helper trees while still
    # getting stamped (observed: a box missing the whole sop-embed-once/ dir). We assert
    # source ⊆ dest (missing source entries only — dest supersets are fine) and gate the
    # stamp on it via _STEP_GATE_FAILS below.
    # v20.0.74: the original assertion iterated "$EXTRACTED_DIR/shared-utils/"*
    # and tested `[ -e ]` on the BASENAME only — top-level existence, one level
    # deep, no content comparison. A file drifted or absent INSIDE
    # prebuilt-index/, sop-embed-once/ or tone-writing-core/ was invisible to
    # it, and a top-level file present-but-stale passed. Recurse, and compare
    # bytes. Absence still gates the stamp (below); byte differences are
    # reported but deliberately NOT gated, so a file legitimately rewritten at
    # install time cannot withhold the stamp fleet-wide.
    _ocs_tree_compare "$EXTRACTED_DIR/shared-utils" "$SKILLS_DIR/shared-utils"
    _SU_MISSING="$_OC_TREE_MISSING"
    [ -n "$_OC_TREE_DIFFERS" ] && echo "  ! shared-utils content differences:${_OC_TREE_DIFFERS}" || true
    # JEV-027 D27 (ss 12.1/17.1, A43/A54): mixed-version guard for the
    # canonical decision core. _ocs_tree_compare above asserts full-tree
    # source ⊆ dest; this names the decision-core subset explicitly so a
    # partial copy that drops exactly the new core (old box + new bundle,
    # or truncated cp) withholds the stamp with an actionable line instead
    # of shipping a box whose routing code and decision core disagree.
    # Additive check only — it never deletes or rewrites box files.
    _D27_CORE_MISSING=""
    for _D27_REL in \
        "decision_engine/contracts/schema.py" \
        "decision_engine/policies/question_pack.json" \
        "decision_engine/policies/task_pack.json" \
        "decision_engine/policies/mixed_pack.json" \
        "decision_engine/policies/control_pack.json" \
        "decision_engine/ladder/ladder.py" \
        "decision_engine/evaluators/five_layer.py" \
        "decision_engine/personas/collapse_policy.py" \
        "decision_engine/personas/evidence_profiles.py" \
        "decision_engine/personas/voice_match.py" \
        "decision_engine/parts/__init__.py" \
        "decision_engine/modes/__init__.py" \
        "decision_engine/modes/modes.py" \
        "decision_engine/modes/cohort.py" \
        "decision_engine/providers/typesafe_direct.py" \
        "decision_engine/providers/openrouter_decisions.py" \
        "decision_engine/providers/credential_resolver.py" \
        "adaptive_weights.py" \
        "semantic_task_fit.py" \
        "embedding_engine.py" \
        "ceo_execution_policy.py" \
        "secret_helper.py" \
        "decision-engine.py"; do
      [ -f "$SKILLS_DIR/shared-utils/$_D27_REL" ] || _D27_CORE_MISSING="${_D27_CORE_MISSING} ${_D27_REL}"
    done
    if [ -n "$_D27_CORE_MISSING" ]; then
      _SU_MISSING="${_SU_MISSING}${_D27_CORE_MISSING}"
    fi
    unset _D27_CORE_MISSING _D27_REL
    if [ -n "$_SU_MISSING" ]; then
      _SHAREDUTILS_STATUS="fail"
      echo "  ✗ shared-utils refresh INCOMPLETE — source entries missing from box:${_SU_MISSING}"
    else
      echo "  ✓ shared-utils refreshed in $SKILLS_DIR/shared-utils"
    fi
    # WS20 step 4 record: the shared files refresh has now run.
    oc_dec8_record_existing_step shared-files "$([ "$_SHAREDUTILS_STATUS" = "ok" ] && echo ok || echo failed)" "shared-utils refresh (missing:${_SU_MISSING:-none})"

    # U006: RETIRED SHIPPED FILES ARE SET ASIDE (N6 DEC9). The merge-copy above is
    # ADDITIVE (trailing "/."): it creates/overwrites but never deletes, so a file
    # canonical has RETIRED stays on the box forever (the _ocs_tree_compare check
    # above only asserts src ⊆ dest and treats dest supersets as fine).
    #
    # DEC9: this step now RUNS THE RECONCILER IN APPLY MODE, because "would
    # quarantine" was the audit's own finding (N6: the removed pick-up helper
    # still on the Mac). The safety that made
    # apply unsafe before is now in the tool: a file is quarantined ONLY when its
    # relative path AND its bytes both match shared-utils/_retired-shared-utils.json
    # (generated from canonical history). A box-authored file fails the path key;
    # a client-edited dead file fails the sha key and is reported CONFLICT, kept.
    # Quarantine MOVES under <skills-dir>/.orphan-shared-utils-quarantine/<ts>/,
    # restorable with --restore. Non-fatal: never withholds the stamp.
    _SU_ORPHAN_TOOL="$EXTRACTED_DIR/shared-utils/reconcile-orphan-shared-utils.py"
    if [ -f "$_SU_ORPHAN_TOOL" ]; then
      if python3 "$_SU_ORPHAN_TOOL" \
           --src "$EXTRACTED_DIR/shared-utils" \
           --dest "$SKILLS_DIR/shared-utils" \
           --ledger "$EXTRACTED_DIR/shared-utils/_retired-shared-utils.json" \
           --quarantine-root "$SKILLS_DIR" \
           --apply >&2; then
        : # clean (no retired files) — nothing to report
      else
        _SU_ORPHAN_RC=$?
        # rc 4 = a modified dead file / symlink reported and kept; rc 2/5 = tool
        # or move problem. All advisory here — never fail the update on it.
        if [ "$_SU_ORPHAN_RC" -eq 4 ]; then
          echo "  ! shared-utils has a RETIRED file this box modified (kept, see report above)"
        elif [ "$_SU_ORPHAN_RC" -eq 2 ]; then
          echo "  ! shared-utils retire step had no usable ledger (advisory; update continues)"
        else
          echo "  ! shared-utils retire reconciler exited ${_SU_ORPHAN_RC} (advisory; update continues)"
        fi
      fi
    fi
  fi

  # >>> DECISION-MODE-PRESERVE-BEGIN  (A62 clause 4)
  # A62: "Explicit modes survive install/update." The store is
  # $OC_CONFIG/decision-engine-mode.conf (one word: auto|shadow|legacy|off).
  # NOTHING on this path writes it — the wholesale config/ delivery above
  # carries only the repo's own files, and this step never touches the store.
  # That absence IS the preservation guarantee: there is no release-default
  # write for an explicit value to lose to. What was missing is the RECEIPT.
  # This runs AFTER the shared-utils refresh closes, so the receipt describes
  # the tree that actually landed on the box, and it asks the SAME authority
  # the decision core uses (decision_engine.modes) instead of re-implementing
  # the merge. An explicit off/legacy/shadow is named, and a CORRUPT value is
  # never rewritten and never silently absorbed by the release default.
  # NON-FATAL (rc 1 is a WARN): a mode-store typo must not withhold the version
  # stamp for a whole box. An unprovable receipt (rc 2) is also never a pass.
  if [ -f "$EXTRACTED_DIR/scripts/decision-engine-mode.py" ]; then
    _DEM_RC=0
    python3 "$EXTRACTED_DIR/scripts/decision-engine-mode.py" \
        --shared-utils "$SKILLS_DIR/shared-utils" \
        --oc-config "$OC_CONFIG" --assert-preserved || _DEM_RC=$?
    case "$_DEM_RC" in
      0) : ;;
      1) echo "  ✗ decision-engine mode store is CORRUPT — see the ACTION above. No file was written; the box keeps running the stored value until it is fixed." >&2 ;;
      *) echo "  ⚠ decision-engine mode receipt could not be produced (rc=$_DEM_RC) — the canonical modes module was not loadable from $SKILLS_DIR/shared-utils. An UNPROVEN receipt is not a pass." >&2 ;;
    esac
    unset _DEM_RC
  fi
  # <<< DECISION-MODE-PRESERVE-END

  # v14.24.0: Deliver universal-sops/ SOP cluster (Skills 47/48 source tree).
  # Neither install nor update copied this before; Skills 47/48 wiring FAILed
  # with a FATAL looking for funnel/presentation/video/ad SOPs.
  _UNIVERSALSOPS_STATUS="ok"
  if [ -d "$EXTRACTED_DIR/universal-sops" ]; then
    # GUARDED: same class as the per-skill removal above, and this tree has no
    # degrade path either. A partial removal leaves the box with FEWER SOPs
    # than it started with, which is how the "✓ universal-sops refreshed" line
    # below came to be printed over a truncated tree.
    oc_remove_tree_guarded "$SKILLS_DIR/universal-sops" "SOP tree"
    if ! cp -R "$EXTRACTED_DIR/universal-sops" "$SKILLS_DIR/"; then
      _UNIVERSALSOPS_STATUS="fail"
    fi
    # PARITY WITH shared-utils (v20.0.11). This tree is rm -rf'd first, so a
    # partial cp leaves the box with FEWER SOPs than it started with — and the
    # old code printed "✓ universal-sops refreshed" UNCONDITIONALLY, with no
    # status latch anywhere in this file, so a truncated copy was silent AND
    # still stamped. universal-sops/ is not covered by the A3 numbered-skill
    # gate either (skill-content-hash.sh enumerates only [0-9]* dirs), so this
    # was the last unverified write in the run. Assert source ⊆ dest.
    _ocs_tree_compare "$EXTRACTED_DIR/universal-sops" "$SKILLS_DIR/universal-sops"
    if [ -n "$_OC_TREE_MISSING" ]; then
      _UNIVERSALSOPS_STATUS="fail"
      echo "  ✗ universal-sops refresh INCOMPLETE — source SOPs missing from box:${_OC_TREE_MISSING}"
    else
      echo "  ✓ universal-sops refreshed in $SKILLS_DIR/universal-sops"
    fi
    # Byte differences are surfaced but do NOT withhold the stamp: a file
    # legitimately rewritten later in the run must not block the fleet.
    [ -n "$_OC_TREE_DIFFERS" ] && echo "  ! universal-sops content differences:${_OC_TREE_DIFFERS}" || true
  fi

  # WF-12: read the old layout and the new ten-department layout, and apply the
  # move HERE — only after the skills tree and universal-sops have landed, and
  # never in a standalone --check. Non-fatal by construction.
  oc_migrate_departments_to_ten
  # WS20 step 2 record (QC2 fix): the WORST per-tree word this run wrote is
  # the step's word; a clean last tree must never hide a refused first tree.
  # Words today: already|migrated|failed|refused|reindex-pending|
  # workspace-rebind-pending|skipped-no-tree|skipped-build-running.
  _OC_D8_DEPT_FILE="${OC_CONFIG:-$HOME/.openclaw}/departments-migration.status"
  _OC_D8_DEPT_WORD="unknown"; _OC_D8_DEPT_DETAIL=""
  if [ -f "$_OC_D8_DEPT_FILE" ]; then
    # H10: only rows THIS run appended (see oc_migrate_departments_to_ten).
    _OC_D8_DEPT_DETAIL="$(tail -n +$((_OC_D8_DEPT_STATUS_FROM + 1)) "$_OC_D8_DEPT_FILE" 2>/dev/null | cut -f2 | paste -sd, -)"
    if printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'failed'; then _OC_D8_DEPT_WORD="failed"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'refused'; then _OC_D8_DEPT_WORD="refused"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'workspace-rebind-pending'; then _OC_D8_DEPT_WORD="workspace-rebind-pending"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'reindex-pending'; then _OC_D8_DEPT_WORD="reindex-pending"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'skipped-build-running'; then _OC_D8_DEPT_WORD="skipped-build-running"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'migrated'; then _OC_D8_DEPT_WORD="migrated"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'already'; then _OC_D8_DEPT_WORD="already"
    elif printf '%s\n' "$_OC_D8_DEPT_DETAIL" | grep -q 'skipped-no-tree'; then _OC_D8_DEPT_WORD="skipped-no-tree"
    fi
  fi
  oc_dec8_step departments "$_OC_D8_DEPT_WORD" "per-tree words: ${_OC_D8_DEPT_DETAIL:-none}"
  # WS20 step 3: procedure files into their department homes (WS12, guarded).
  oc_dec8_sop_files_step
  # FR2: undo doctor's TOOLS.md -> AGENTS.md merge in department agents (doctor
  # runs inside the step above, or ran before this roll). Before link_shared_core_files.
  oc_restore_dept_tools_md
  # WS2 (2026-12-08): the core-company conversion has exactly ONE call site and
  # it is NOT here. It runs in the post-stamp section AFTER the Command Center
  # refresh, as `--apply --phase convert` (heads and retires in one phase), so
  # the live agent count never rises between an early add and a late retire
  # (defect 10). An add call here -- the old `oc_convert_core_company add` --
  # pushed the count up before anything retired and left it up whenever retire
  # was pending. Do not re-add one. Ordering is asserted by
  # tests/unit/core-company-updater-contract.test.sh.
  # F-05: zero dangling links in the installed skills tree, or the step fails.
  oc_assert_no_dangling_skill_links || OC_DANGLING_LINKS=1

  # ----------------------------------------------------------
  # A2.5: EARLY CONTENT-GATE — assert the copy landed, RIGHT HERE.
  #
  # This is an ORDERING fix, not a new kind of check. The authoritative A3 gate
  # lives ~2000 lines below, immediately before the version stamp. Everything
  # between here and there — QC, workforce provisioning, department floors,
  # wiring, activation — can terminate the run first. When it does, the copy is
  # NEVER verified, and the box is left silently truncated with no signal on any
  # surface.
  #
  # Observed in the field: a run copied part of the tree, exited rc=3 on a QC
  # department-floor failure, and never reached A3. That box then sat for days
  # missing 17 skill directories and ~43% of one skill's files while every
  # status surface reported healthy — because the one check that would have
  # caught it never executed. The gate was sound; it just ran too late to run
  # at all.
  #
  # So the copy is asserted HERE, the moment it finishes, while a failure is
  # still attributable to the copy that caused it. A3 below is UNCHANGED and
  # remains authoritative for the stamp; this is a fail-fast tripwire in front
  # of it, deliberately duplicating that logic rather than moving it.
  # ----------------------------------------------------------
  if [ -n "$SRC_MANIFEST" ] && [ -f "$_CONTENT_HASH_SCRIPT" ]; then
    echo ""
    echo "  [A2.5] Early content-gate: verifying the copy landed before continuing..."
    if [ "${_RC_COPIED_COUNT:-0}" -eq 0 ] && [ -n "${_RC_DEST_MANIFEST:-}" ]; then
      # ONB-FASTUPDATE: nothing was copied since the recheck measured the destination, so
      # that manifest IS the destination now. Measured once, reused here; A3 below still
      # re-measures after wiring (installers may write into skill trees).
      echo "  [A2.5] no skill was copied this run -- reusing the destination manifest the content recheck just measured."
      _EARLY_DEST_MANIFEST="$_RC_DEST_MANIFEST"
    else
      _EARLY_DEST_MANIFEST=$(bash "$_CONTENT_HASH_SCRIPT" "$SKILLS_DIR" 2>/dev/null || true)
    fi
    _EARLY_FAIL=0
    _EARLY_DETAIL=""
    if [ -z "$_EARLY_DEST_MANIFEST" ]; then
      # Could not measure. That is NOT a pass and NOT a failure — defer to A3
      # rather than inventing a verdict from a broken instrument.
      echo "  [A2.5] destination manifest unavailable — no early verdict; deferring to the A3 gate" >&2
    else
      while IFS='|' read -r _e_skill _e_src; do
        [ -z "$_e_skill" ] && continue
        [ "$_e_skill" = "__TREE_SHA__" ] && continue
        case "$_e_skill" in *ARCHIVED*) continue ;; esac

        # Mirror A3's --only scoping so a deliberately narrow run is not failed
        # by drift in a skill this run never intended to copy.
        if [ -n "${ONLY_SKILLS:-}" ]; then
          _e_prefix=$(echo "$_e_skill" | cut -d'-' -f1)
          _e_want=0
          _e_oifs=$IFS; IFS=','
          for _e_o in $ONLY_SKILLS; do
            [ "$_e_prefix" = "$(echo "$_e_o" | tr -d '[:space:]')" ] && _e_want=1
          done
          IFS=$_e_oifs
          [ "$_e_want" -eq 1 ] || continue
        fi

        _e_dest=$(printf '%s\n' "$_EARLY_DEST_MANIFEST" | grep "^${_e_skill}|" | cut -d'|' -f2 | head -1)
        if [ -z "$_e_dest" ]; then
          _EARLY_DETAIL="${_EARLY_DETAIL}  ${_e_skill}: expected=${_e_src} found=<missing>\n"
          _EARLY_FAIL=1
        elif [ "$_e_dest" != "$_e_src" ]; then
          _EARLY_DETAIL="${_EARLY_DETAIL}  ${_e_skill}: expected=${_e_src} found=${_e_dest}\n"
          _EARLY_FAIL=1
        fi
      done <<< "$SRC_MANIFEST"
    fi

    if [ "$_EARLY_FAIL" -eq 1 ]; then
      echo ""
      echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
      echo "  A2.5 EARLY CONTENT-GATE FAILED — the copy did not land completely."
      echo ""
      echo "  Stopping HERE, at the copy site, rather than continuing into QC"
      echo "  and risking an exit that never reaches the A3 verification below."
      echo "  The following skills do not match the source tree:"
      printf '%b' "$_EARLY_DETAIL"
      echo "  No version stamp has been written."
      echo "  Re-run this updater from a current checkout to retry the install."
      echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
      _c8_convert_before_gate_exit
      rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP" 2>/dev/null || true
      exit 1
    fi
    echo "  [A2.5] Early content-gate PASSED — copy verified at the copy site."
  fi

  # SK1-63 (fleet-installer wiring, update path): mirror the same runtime-dir
  # manifest placement install.sh's install_skill_47_movie_producer() does on
  # fresh installs. executive_producer.py's load_manifest() resolves the
  # manifest via a repo-root walk-up (finds universal-sops/ as a sibling of
  # 47-movie-producer/ under $SKILLS_DIR, refreshed just above) BEFORE it ever
  # reaches this runtime-dir copy, so this is defense-in-depth — not the only
  # path — but it is the one Skill 47's OWN install.sh documents as canonical
  # and the fleet installer must not depend solely on the walk-up continuing to
  # work. Only runs when Skill 47 is actually installed on this box (opt-in
  # skill — never install OpenMontage or touch the network here, pure local
  # file copy). Non-fatal: never fails the update over an optional video skill.
  if [ -d "$SKILLS_DIR/47-movie-producer" ]; then
    S47_MANIFEST_SRC="$SKILLS_DIR/universal-sops/video-pipeline-craft/VIDEO-PIPELINE-MANIFEST.json"
    S47_OPENMONTAGE_DIR="${OPENCLAW_OPENMONTAGE_DIR:-$HOME/.openclaw/openmontage-runtime/OpenMontage}"
    S47_MANIFEST_DEST="$(dirname "$S47_OPENMONTAGE_DIR")/VIDEO-PIPELINE-MANIFEST.json"
    if [ -f "$S47_MANIFEST_SRC" ]; then
      mkdir -p "$(dirname "$S47_MANIFEST_DEST")" 2>/dev/null
      if cp "$S47_MANIFEST_SRC" "$S47_MANIFEST_DEST" 2>>"$LOG_FILE" && \
         python3 -c "import json,sys; json.load(open(sys.argv[1]))" "$S47_MANIFEST_DEST" 2>>"$LOG_FILE"; then
        echo "  ✓ Skill 47: VIDEO-PIPELINE-MANIFEST.json refreshed at $S47_MANIFEST_DEST (fleet-installer path)"
      else
        echo "  ⚠ Skill 47: could not refresh VIDEO-PIPELINE-MANIFEST.json at $S47_MANIFEST_DEST (see $LOG_FILE) — load_manifest() falls back to the universal-sops sibling walk-up"
      fi
    fi
  fi

  # ----------------------------------------------------------
  # U001 -- Presentations manifest+ruleset placement (canonical-home wiring)
  #
  # Copy the cluster-canonical PIPELINE-MANIFEST.json and
  # MASTER-QC-AUTOFAIL-RULESET.md into the materialized Presentations department's
  # sops/ directory so manifests_source.py's resolve_manifest() / resolve_ruleset()
  # find the installed copy FIRST (provenance "installed"), before falling back to
  # the cluster walk-up or legacy paths.  Also write MANIFEST-SOURCE.txt with the
  # content_sha256 so the checker can refuse on mismatch instead of silently
  # reading a stale manifest.  Guarded on the department existing; non-fatal.
  #
  # WORKSPACE-RESOLUTION FIX (WI-01, 2026-08-10): the prior shape resolved the
  # department dir ONLY as "$OC_WS_RESOLVED/departments/Presentations", where
  # OC_WS_RESOLVED comes from agents.list[id=main].workspace /
  # agents.defaults.workspace. On a box whose main agent's workspace is
  # $HOME/clawd (the operator box is exactly this), U001 targeted
  # ~/clawd/departments/Presentations and SKIPPED because the materialized
  # department lives at <oc-root>/workspace/departments/Presentations (the
  # dept-Presentations agent's own declared workspace) — so future fleet rolls
  # never landed the canonical manifest on the live department. The fix
  # enumerates candidate department homes in priority order — (1) this box's
  # openclaw.json dept-Presentations agent's OWN workspace, (2) the announced
  # workspace, (3) the canonical <oc-root>/workspace — and picks the first one
  # that EXISTS and is materialized (sops/ + scripts/build_deck.py present).
  # Announced loud; a miss names every candidate probed, never a bare skip.
  # ----------------------------------------------------------
  _u001_presentations_manifest_placement() {
    # Announced resolution of the GENERAL workspace stays (candidate 2 below),
    # but it is never the only candidate: the main agent's workspace can point
    # at $HOME/clawd on this box while the materialized department lives under
    # <oc-root>/workspace.
    oc_resolve_workspace_announced "U001 presentations manifest placement" 2>/dev/null || true
    local _oc_root="$HOME/.openclaw"
    [ -d "/data/.openclaw" ] && _oc_root="/data/.openclaw"
    # K3: under a GIVEN pin the dept workspace probe reads the pinned copy's
    # config and every candidate retargets under the bound root (below).
    local _u001_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
    if [ -n "$_u001_pin" ]; then
      if [ -f "$_u001_pin/openclaw.json" ]; then _oc_root="$_u001_pin"
      elif [ -f "$_u001_pin/.openclaw/openclaw.json" ]; then _oc_root="$_u001_pin/.openclaw"
      else _oc_root="$_u001_pin"; fi
    fi
    local _oc_json="$_oc_root/openclaw.json"
    local _dept_ws_from_config=""
    if [ -f "$_oc_json" ] && command -v python3 >/dev/null 2>&1; then
      _dept_ws_from_config="$(OC_JSON="$_oc_json" python3 - <<'PYEOF' 2>/dev/null || true
import json, os
try:
    cfg = json.load(open(os.environ["OC_JSON"]))
    for ag in cfg.get("agents", {}).get("list", []) or []:
        if isinstance(ag, dict) and str(ag.get("id", "")).lower() == "dept-presentations" and ag.get("workspace"):
            print(os.path.expanduser(ag["workspace"]))
            break
except Exception:
    pass
PYEOF
)"
    fi
    local _dept_dir=""
    local _probed=""
    local _c
    for _c in \
      ${_dept_ws_from_config:+"$_dept_ws_from_config"} \
      ${OC_WS_RESOLVED:+"$OC_WS_RESOLVED/departments/Presentations"} \
      "$_oc_root/workspace/departments/Presentations"; do
      # K3: candidates outside the bound root retarget or drop out loudly.
      if [ -n "${_u001_pin:-}" ] && [ -n "$_c" ]; then
        local _u001_ret=""
        _u001_ret="$_c"
        if command -v _oc_ws_pin_retarget >/dev/null 2>&1; then
          _u001_ret="$(_oc_ws_pin_retarget "$_c" "$_u001_pin" 2>/dev/null)" || _u001_ret=""
        fi
        if [ -z "$_u001_ret" ]; then
          echo "  [U001] K3 pin: skipping candidate outside bound home: $_c" >&2
          _probed="${_probed:+$_probed | }$_c (outside pin)"
          continue
        elif [ "$_u001_ret" != "$_c" ]; then
          echo "  [U001] K3 pinned workspace retarget: $_c -> $_u001_ret"
          _c="$_u001_ret"
        fi
      fi
      _probed="${_probed:+$_probed | }$_c"
      if [ -n "$_c" ] && [ -d "$_c" ] && [ -d "$_c/sops" ] && [ -f "$_c/scripts/build_deck.py" ]; then
        _dept_dir="$_c"
        break
      fi
    done
    if [ -z "$_dept_dir" ]; then
      echo "  [U001] presentations manifest placement SKIPPED (no materialized Presentations department; probed: $_probed)" >&2
      return 0
    fi
    echo "  [U001] presentations workspace -> $_dept_dir"
    echo "  [U001] resolved via: candidates probed in order [dept-Presentations agent workspace from $_oc_json, announced workspace, canonical $_oc_root/workspace]; first EXISTING materialized directory (sops/ + scripts/build_deck.py) wins"
    local _sops_dir="$_dept_dir/sops"
    mkdir -p "$_sops_dir" 2>/dev/null
    local _manifest_src="$SKILLS_DIR/universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json"
    local _ruleset_src="$SKILLS_DIR/universal-sops/presentation-slide-craft/MASTER-QC-AUTOFAIL-RULESET.md"
    local _manifest_dest="$_sops_dir/PIPELINE-MANIFEST.json"
    local _ruleset_dest="$_sops_dir/MASTER-QC-AUTOFAIL-RULESET.md"
    local _source_txt="$_sops_dir/MANIFEST-SOURCE.txt"
    if [ ! -f "$_manifest_src" ]; then
      echo "  ⚠ U001: cluster manifest not found at $_manifest_src — placement skipped"
      return 0
    fi
    if ! cp "$_manifest_src" "$_manifest_dest" 2>>"$LOG_FILE" || \
       ! python3 -c "import json,sys; json.load(open(sys.argv[1]))" "$_manifest_dest" 2>>"$LOG_FILE"; then
      echo "  ⚠ U001: could not validate PIPELINE-MANIFEST.json at $_manifest_dest (see $LOG_FILE)"
      return 0
    fi
    if [ -f "$_ruleset_src" ]; then
      cp "$_ruleset_src" "$_ruleset_dest" 2>>"$LOG_FILE" || true
    fi
    local _git_sha=""
    if git -C "$SKILLS_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      _git_sha="$(git -C "$SKILLS_DIR" log -1 --format=%H -- universal-sops/presentation-slide-craft/PIPELINE-MANIFEST.json 2>/dev/null || true)"
    fi
    local _content_sha256
    _content_sha256="$(python3 -c "import hashlib; print(hashlib.sha256(open('$_manifest_dest','rb').read()).hexdigest())" 2>/dev/null || true)"
    # k6: identical source+sha already recorded -> skip the rewrite. The
    # old shape re-stamped installed_at=$(date) every pass, flipping the
    # file (hash + mtime) on boxes where nothing changed. installed_at is
    # preserved from the existing file, so it stays the truthful first-
    # install time for this exact content.
    local _prev_source="" _prev_sha=""
    if [ -f "$_source_txt" ]; then
      _prev_source="$(sed -n 's/^source_path=//p' "$_source_txt" 2>/dev/null | head -1)"
      _prev_sha="$(sed -n 's/^content_sha256=//p' "$_source_txt" 2>/dev/null | head -1)"
    fi
    if [ -n "$_prev_sha" ] && [ "$_prev_source" = "$_manifest_src" ] \
       && [ "$_prev_sha" = "$_content_sha256" ]; then
      echo "  ✓ U001: MANIFEST-SOURCE.txt unchanged at $_sops_dir (source + content_sha256 identical; installed_at preserved)"
    else
      {
        printf 'source_path=%s\n' "$_manifest_src"
        printf 'git_sha=%s\n' "$_git_sha"
        printf 'content_sha256=%s\n' "$_content_sha256"
        printf 'installed_at=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
      } > "$_source_txt"
    fi
    echo "  ✓ U001: PIPELINE-MANIFEST.json + MASTER-QC-AUTOFAIL-RULESET.md placed at $_sops_dir"
  }
  _u001_presentations_manifest_placement

  # ----------------------------------------------------------
  # UNIFIED COMPLETENESS-GATE LATCHES (D3/D4/D5 convergence). Initialized here,
  # BEFORE Step U6b, so every latch is set -u safe no matter which branch below
  # runs. PASS values by default (0 / "ok" / 1) -- flipped to FAIL only on a
  # genuine completeness-critical miss. The single stamp gate inserted between
  # the A3 content-gate and the version-stamp write reads all of these; see
  # that block for the consolidated pass/fail contract. Universal convention:
  # PASS == fully completed OR a benign/legitimate skip (idempotent no-op,
  # already-current, pre-interview no-op, nothing-to-do, out-of-scope); FAIL
  # ONLY when a completeness-critical action genuinely did not happen.
  # ----------------------------------------------------------
  # CONTENT-integrity latches (each GATES the .onboarding-version stamp -- a fail
  # WITHHOLDS the stamp because the skills CONTENT is not verifiably current):
  _U6B_PERSONA_FAIL=0            # persona-index CONTENT wiring (sentinel != pinned release_tag, triad-divergent library, or helper did not run)
  _D2_REFRESH_STATUS="ok"       # in-scope role/SOP CONTENT refresh (refresh-stale-roles.py rc 3 -- new library content that SHOULD have re-applied to an EXISTING artifact did not)
  _D2_DEPTSCRIPTS_STATUS="ok"   # UNCONDITIONAL dept scripts/ mirror (refresh-dept-scripts.py rc 3 -- a materialized department's canonical scripts/ file missing/diverged from the library AFTER the copy step; runs every roll, independent of any gap map -- fixes delivery causes 2/3)
  _D2_DEPTINTAKE_STATUS="ok"    # UNCONDITIONAL dept intake/ mirror (refresh-dept-intake.py rc 3 -- FAULT-11/F20: a materialized department's intake/ tree (question banks + interview-app source) missing/diverged from the library AFTER the copy step; runs every roll, independent of any gap map)
  _SHAREDCORE_STATUS="ok"       # shared-core-file wiring step (link_shared_core_files)
  # WORKFORCE-provisioning latches (v20.0.10: DECOUPLED from the content stamp --
  # they describe "is the client's workforce fully built", NOT "is the skills
  # content current". A miss is surfaced as an advisory and driven to completion
  # by the POST-stamp qc-completeness run + the onboarding-resume cron; it NEVER
  # withholds the skills-version stamp):
  _D2_MIGRATE_STATUS="ok"       # workforce floor-fill / workforce QC (migrate-existing-workforce.sh: empty depts for an interview-incomplete client, or a dept below the 95% floor)
  _D5_ACTIVATION_PASS=1         # dept-agent activation (materialize-dept-agents.sh: agent roster -- agents.entries, else legacy agents.list -- below this box's computed department floor)
  _D5_NOTLIVE_DETAIL=""
  _D5_AGENT_COUNT=0
  _D5_DEPT_STATE="skipped"
  _STEP_GATE_FAILS=""
  _WORKFORCE_INCOMPLETE_NOTES=""  # workforce-provisioning advisories -- surfaced, NEVER stamp-gating
  # GHL MCP Tier-2 RUNTIME conformance latch (DEFECT 2). Declared here, with the
  # other latches, so it is `set -u` safe on every path — including the ones that
  # never reach the wiring loop. It is INFRASTRUCTURE, not skills content: it
  # never withholds the version stamp, but it DOES make this run exit 2 instead
  # of 0, because a roll that leaves the MCP misconfigured is not a success.
  GHL_MCP_RUNTIME_FATAL="no"
  GHL_MCP_RUNTIME_DETAIL=""
  GHL_MCP_AUTOSTART_RAN="not-run"
  # Command Center runtime-config (U6d) FINAL-VERDICT latch (U6D-CC-RUNTIME
  # fix, 2026-08-04 -- NOT the "DEFECT 2" GHL-MCP-runtime latch just above;
  # a separate fix, same pattern). Declared here alongside GHL_MCP_RUNTIME_FATAL, which it
  # mirrors exactly: a genuine reconcile_command_center_runtime.py failure
  # (invalid/corrupt existing CC runtime data the reconciler correctly
  # refuses to clobber, or an I/O error) is CC-side runtime configuration,
  # not skills content -- it must never withhold the version stamp, but a
  # roll that leaves it unreconciled is not a clean success either, so it
  # makes this run's FINAL exit code 2 instead of 0 (see the U6D-CC-RUNTIME
  # final verdict block near the end of main()). The genuinely-unprovisioned case
  # (this box's workforce interview hasn't completed yet) is a SEPARATE,
  # fully benign outcome -- see the interview-completion-aware WARNING
  # appended to _WORKFORCE_INCOMPLETE_NOTES at the U6d call site itself; it
  # never touches this latch.
  _U6D_CC_RUNTIME_FATAL="no"
  _U6D_CC_RUNTIME_DETAIL=""
  # CANARY-R6-M3: core-company conversion latch. A failed/refused/retire-pending
  # convert means the box is NOT consolidated; the run must never exit 0 (the
  # roll reads updater_rc and reports `updated` only on 0). Success words
  # (consolidated|not-applicable|added|retired) and never-ran (not-run/off/
  # missing converter) do not latch. Set from _OC_CC_STATUS at the convert
  # call site; consumed at the final verdict (return 2, same family as the
  # latches above: content current, consolidation needs attention).
  _CC_CONVERT_FATAL="no"
  _CC_CONVERT_DETAIL=""

  # ----------------------------------------------------------
  # U008: PRE-FLIGHT SPEND CHECK. Runs BEFORE the first paid-API step (U6b
  # persona embedding, and the QC gates / floor-fill that follow). Warns (or,
  # with OPENCLAW_SPEND_GATE=1, gates) when the org's remaining budget is below
  # OPENCLAW_ORG_SPEND_LIMIT, so a depleted budget is never burned through
  # silently — especially important for fleet-wide rolls. When no budget figure
  # is configured the check is a no-op (AC#3: runs with sufficient/unknown budget
  # proceed unchanged, no new warning, same exit code).
  _U008_SKIP_PAID_STEPS=0
  if ! u008_preflight_spend_check; then
    _U008_SKIP_PAID_STEPS=1
  fi

  # ----------------------------------------------------------
  # Step U6b: Provision prebuilt persona index + wire GHL funnel catalog
  # (v14.25.0) — mirrors install.sh Step 6b so update-only boxes receive
  # the section-tagged canonical persona DB and catalog path vars identically to a
  # fresh install.  Uses shared-utils/provision-persona-index.sh (copied
  # above by the shared-utils refresh block).
  #
  # F2.1: reconcile_persona_assets now UNION-merges persona-categories.json
  # (client-local personas preserved, not clobbered) and provision_persona_index
  # treats a client canonical+local-delta index as canonical (superset) instead
  # of re-downloading over it. A genuine re-download preserves origin:local rows;
  # any it cannot preserve are queued in .persona-local-reembed-queue, surfaced
  # to the operator below.
  #
  # COACHING_DB_DIR: OC_WORKSPACE is defined later (line 1677+) so we
  # resolve the coaching DB dir inline using the same platform detection
  # already set at the top of this script (OC_CONFIG).
  # ----------------------------------------------------------
  _U6B_MANIFEST="$SKILLS_DIR/shared-utils/prebuilt-index/INDEX-MANIFEST.json"
  [ -f "$_U6B_MANIFEST" ] || _U6B_MANIFEST="$EXTRACTED_DIR/shared-utils/prebuilt-index/INDEX-MANIFEST.json"

  _U6B_COACHING_DB_DIR="$HOME/.openclaw/workspace/data/coaching-personas"
  [ -d "/data/.openclaw" ] && _U6B_COACHING_DB_DIR="/data/.openclaw/workspace/data/coaching-personas"

  _U6B_OC_JSON="$HOME/.openclaw/openclaw.json"
  [ -f "/data/.openclaw/openclaw.json" ] && _U6B_OC_JSON="/data/.openclaw/openclaw.json"
  _U6B_OC_SECRETS_ENV="$HOME/.openclaw/secrets/.env"
  [ -d "/data/.openclaw" ] && _U6B_OC_SECRETS_ENV="/data/.openclaw/secrets/.env"
  # Defensive 0600 on the secrets file before anything is handed its path.
  #
  # The credential WRITES live in shared-utils/provision-persona-index.sh, which
  # already chmod 600s correctly (on touch, and again after each append). This
  # line is not duplicating that -- it tightens a file that may ALREADY exist
  # with loose permissions from an older install, which nothing on this code
  # path previously did.
  #
  # It also un-freezes this file. .githooks/pre-commit rule 4 blocks any .sh that
  # references secrets/.env without containing a `chmod 600`; that check is
  # per-file and cannot see the delegation above, so it had blocked every commit
  # touching this script -- which is why ONBOARDING_VERSION sat at v21.4.2 while
  # /version and install.sh moved to v21.4.16. The rule is a reasonable heuristic
  # and this satisfies it truthfully rather than working around it.
  [ -f "$_U6B_OC_SECRETS_ENV" ] && chmod 600 "$_U6B_OC_SECRETS_ENV" 2>/dev/null || true

  _U6B_HELPER="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/provision-persona-index.sh"
  [ -f "$_U6B_HELPER" ] || _U6B_HELPER="${EXTRACTED_DIR:-}/shared-utils/provision-persona-index.sh"

  # Workspace + Skill-22 source for the persona reconcile (v14.27.2).
  _U6B_WS="$HOME/.openclaw/workspace"
  [ -d "/data/.openclaw" ] && _U6B_WS="/data/.openclaw/workspace"
  _U6B_SK22="$SKILLS_DIR/22-book-to-persona-coaching-leadership-system"

  if [ "$_U008_SKIP_PAID_STEPS" = "1" ]; then
    # U008 budget GATE (OPENCLAW_SPEND_GATE=1 + remaining budget below the
    # limit): skip the paid persona-embedding step. This is a legitimate
    # budget-driven skip, NOT a content failure, so _U6B_PERSONA_FAIL is NOT set
    # and the content stamp is NOT withheld. The onboarding-resume cron re-runs
    # this once the budget is restored.
    _PIDX_SKIP_WARNINGS="${_PIDX_SKIP_WARNINGS:+$_PIDX_SKIP_WARNINGS; }persona-index provisioning SKIPPED by the U008 pre-flight spend gate (remaining budget below OPENCLAW_ORG_SPEND_LIMIT)"
    echo "  ⚠️  Persona-index provisioning SKIPPED by the U008 pre-flight spend gate (paid step deferred until budget is restored)"
  elif [ -f "$_U6B_MANIFEST" ] && [ -f "$_U6B_HELPER" ]; then
    # shellcheck source=/dev/null
    source "$_U6B_HELPER"
    # PRE-ROLL PERSONA-SET TRIAD (fail-closed backstop). Before shipping the
    # pulled persona library to this box, the N38 count triad — blueprint dirs ==
    # persona-categories.json keys == INDEX-MANIFEST persona_count == canonical —
    # MUST agree. CI enforces this at the PR boundary; this is the roll-side
    # backstop so a roll off a non-main / dirty / mid-catch-up checkout REFUSES to
    # provision a stale/divergent persona set instead of silently shipping the OLD
    # count. On divergence we SKIP persona provisioning (keep the box's current
    # set) and surface a loud operator warning, rather than shipping a broken set.
    _U6B_TRIAD_GUARD="$_U6B_SK22/pipeline/assert-personas-published.sh"
    _U6B_TRIAD_OK=1
    if [ -f "$_U6B_TRIAD_GUARD" ]; then
      if ! bash "$_U6B_TRIAD_GUARD" --repo "$SKILLS_DIR" --repo-only >/dev/null 2>&1; then
        _U6B_TRIAD_OK=0
      fi
    fi
    # ASSET-FRESHNESS PRE-ROLL (FDN-7 / F1.3 gate 2). A manifest carrying
    # asset_rebuild_required:true was count-synced by a --no-asset staging bump:
    # the four SET counts agree (so the triad guard above passes) but the
    # published gemini-index.sqlite.gz still lacks vectors for the newest
    # persona(s). Provisioning from it would ship a counted-but-vector-less
    # library (Layer-5 degrades to keyword for those personas). REFUSE and KEEP
    # the box's current index until a real build-and-publish.sh clears the flag.
    # Coordinates with the FDN-6 triad pre-roll above — BOTH must pass to
    # provision. Fail-open on a read error (never block a roll on a parse hiccup).
    _U6B_ASSET_OK=1
    if command -v python3 >/dev/null 2>&1; then
      _U6B_ASSET_REBUILD="$(python3 -c 'import json,sys
try:
    print("true" if json.load(open(sys.argv[1])).get("asset_rebuild_required") is True else "false")
except Exception:
    print("false")' "$_U6B_MANIFEST" 2>/dev/null || echo false)"
      [ "$_U6B_ASSET_REBUILD" = "true" ] && _U6B_ASSET_OK=0
    fi
    if [ "$_U6B_TRIAD_OK" != "1" ]; then
      _PIDX_SKIP_WARNINGS="${_PIDX_SKIP_WARNINGS:+$_PIDX_SKIP_WARNINGS; }persona-set triad DIVERGENT in the pulled repo (blueprint dirs / categories keys / INDEX-MANIFEST persona_count disagree) — persona provisioning SKIPPED (refused to ship a stale library). Run 22-…/pipeline/publish-personas-to-fleet.sh, merge, and re-roll."
      _U6B_PERSONA_FAIL=1  # D3: triad-divergent skip is completeness-critical, not benign
      echo "  ✗ PRE-ROLL persona-set triad DIVERGENT — REFUSING to provision a stale/divergent persona library on this box."
      echo "     Fix the repo with 22-book-to-persona-coaching-leadership-system/pipeline/publish-personas-to-fleet.sh and re-roll."
    elif [ "$_U6B_ASSET_OK" != "1" ]; then
      _PIDX_SKIP_WARNINGS="${_PIDX_SKIP_WARNINGS:+$_PIDX_SKIP_WARNINGS; }INDEX-MANIFEST asset_rebuild_required:true (a --no-asset staging manifest — the published asset lacks vectors for the newest persona(s)) — persona index provisioning SKIPPED (kept the box's current index). Rebuild+publish the asset via shared-utils/prebuilt-index/build-and-publish.sh, merge, and re-roll."
      _U6B_PERSONA_FAIL=1  # D3: asset-rebuild-required skip is completeness-critical, not benign
      echo "  ✗ PRE-ROLL asset_rebuild_required:true — REFUSING to (re)provision from a staged --no-asset manifest (would ship a counted-but-vector-less library). Keeping the box's current persona index."
      echo "     Rebuild+publish the real asset with shared-utils/prebuilt-index/build-and-publish.sh and re-roll."
    else
      # Reconcile categories + blueprints to the workspace FIRST so the index
      # gate sees the persona dirs (furnace-safe), then provision the index.
      reconcile_persona_assets "$_U6B_SK22" "$_U6B_COACHING_DB_DIR" "$_U6B_WS"
      provision_persona_index "$_U6B_MANIFEST" "$_U6B_COACHING_DB_DIR"

      # ----------------------------------------------------------
      # D3 (C4): COMPLETION RE-ASSERTION. reconcile_persona_assets /
      # provision_persona_index both always `return 0` (so a bare caller under
      # set -euo pipefail never aborts mid-provision) -- truth is carried
      # out-of-band via the exported _RECONCILE_OK (0/1) plus the on-disk
      # .prebuilt-index-version sentinel. Re-check BOTH here so a reconcile
      # failure or a sentinel that never reached the manifest's release_tag
      # flips the completeness-gate latch instead of silently passing.
      # ----------------------------------------------------------
      _U6B_RELEASE_TAG="$(python3 -c 'import json,sys
try:
    print(json.load(open(sys.argv[1])).get("release_tag",""))
except Exception:
    print("")' "$_U6B_MANIFEST" 2>/dev/null || true)"
      _U6B_SENTINEL_VAL="$(cat "$_U6B_COACHING_DB_DIR/.prebuilt-index-version" 2>/dev/null | tr -d '[:space:]' || true)"
      # CAN013: a local-Ollama-mode box (provision_persona_index sets
      # _PIDX_LOCAL_MODE=1) KEEPS its own index by design, so its sentinel can
      # never reach the Gemini release_tag. That is not an incomplete provision.
      _U6B_SENTINEL_NA=0
      [ "${_PIDX_LOCAL_MODE:-0}" = "1" ] && _U6B_SENTINEL_NA=1
      if [ "${_RECONCILE_OK:-1}" = "0" ] || [ -z "$_U6B_RELEASE_TAG" ] || { [ "$_U6B_SENTINEL_NA" != "1" ] && [ "$_U6B_SENTINEL_VAL" != "$_U6B_RELEASE_TAG" ]; }; then
        _U6B_PERSONA_FAIL=1
        _PIDX_SKIP_WARNINGS="${_PIDX_SKIP_WARNINGS:+$_PIDX_SKIP_WARNINGS; }persona-index completion re-assertion FAILED (reconcile_ok=${_RECONCILE_OK:-unset}, sentinel=${_U6B_SENTINEL_VAL:-<missing>}, manifest release_tag=${_U6B_RELEASE_TAG:-<unknown>}) — persona provisioning incomplete on this box"
        echo "  ✗ [D3] U6b completion re-assertion FAILED — sentinel(${_U6B_SENTINEL_VAL:-<missing>}) != release_tag(${_U6B_RELEASE_TAG:-<unknown>}) or reconcile not ok(${_RECONCILE_OK:-unset})"
      else
        if [ "$_U6B_SENTINEL_NA" = "1" ]; then
          echo "  ✓ [D3] U6b completion re-assertion PASSED (local Ollama mode: own index kept by design, sentinel n/a, reconcile ok)"
        else
          echo "  ✓ [D3] U6b completion re-assertion PASSED (sentinel == manifest release_tag, reconcile ok)"
        fi
      fi

      # F2.1: if a re-download could not preserve some client-local persona
      # rows, provision_persona_index leaves a .persona-local-reembed-queue
      # marker. Surface it in the operator completion report (never client-
      # visible) so the operator re-embeds those personas with the CLIENT's own
      # key — their blueprints remain on disk, so this is a delta re-embed.
      _U6B_REEMBED_QUEUE="$_U6B_COACHING_DB_DIR/.persona-local-reembed-queue"
      if [ -s "$_U6B_REEMBED_QUEUE" ]; then
        _U6B_QN="$(grep -c . "$_U6B_REEMBED_QUEUE" 2>/dev/null || echo '?')"
        _PIDX_SKIP_WARNINGS="${_PIDX_SKIP_WARNINGS:+$_PIDX_SKIP_WARNINGS; }${_U6B_QN} client-local persona(s) need a delta re-embed with the client's own key (see $_U6B_REEMBED_QUEUE) — index re-download could not carry their vectors over"
        echo "  ⚠️  ${_U6B_QN} client-local persona(s) queued for delta re-embed (client's OWN key) — $_U6B_REEMBED_QUEUE"
      fi
      # qmd provisioning removed 2026-07-23.  The qmd tool (better-sqlite3 backed)
      # was replaced by Google/OpenAI embeddings. Runs AFTER reconcile + provision so the
      # canonical dir holds the current blueprints.
      # reconcile_qmd_persona_index call removed — inventory answers from persona-categories.json per N16.
      # FIX 4 (cascade): if reconcile_persona_assets detected the SET grew
      # (_SET_CHANGED=1), re-wire matching + Command Center + the dept persona
      # reflex (governing-personas.md refresh + stickiness bust). Static/idempotent.
      if [ "${_SET_CHANGED:-0}" = "1" ]; then
        echo "  → persona SET changed — re-wiring governing-personas.md + busting stickiness"
        rewire_on_persona_set_change "$SKILLS_DIR" "$_U6B_WS"
      fi
      wire_ghl_funnel_catalog "$SKILLS_DIR" "$_U6B_OC_SECRETS_ENV" "$_U6B_OC_JSON"
    fi
  else
    # P11-1: this is the "helper/bundle missing" skip at the CALLER level (the
    # file itself is absent, so provision-persona-index.sh's own
    # _pidx_skip_warn accumulator was never sourced). Feed the same
    # _PIDX_SKIP_WARNINGS accumulator directly so this box's completion report
    # (built below from ONBOARDING_GATE_SUMMARY/QC_STATUS_LINE) surfaces it
    # too, instead of a plain log line an operator would never see.
    _PIDX_SKIP_WARNINGS="${_PIDX_SKIP_WARNINGS:+$_PIDX_SKIP_WARNINGS; }persona-index manifest or provision helper not found — Step U6b did not run"
    _U6B_PERSONA_FAIL=1  # D3: manifest/helper missing means U6b genuinely did not run -- completeness-critical, not benign
    echo "  ⚠️  Persona-index provisioning SKIPPED: manifest or provision helper not found — Step U6b did not run"
  fi

  # ----------------------------------------------------------
  # >>> U6C-SOP-LIBRARY-BEGIN  (extracted verbatim by tests/unit/update-skills-u6c-set-e-continuation.test.sh)
  # Step U6c: SOP V2 LIBRARY INGESTION (v20.1.0).
  #
  # THE DEFECT THIS CLOSES. The updater synced FILES but never populated the
  # SOP DATABASE. Proven live across two boxes: a box that ran the update,
  # received every file and reported a green "update complete" still held 24
  # `sops` rows -- 23 of them the CC boot-seed demo fixture (autoSeedStarterSOPs
  # / STARTER_SOPS) plus 1 manual, with `SELECT COUNT(*) FROM sops WHERE source
  # IS NOT NULL` = 0, i.e. NOTHING was ever ingested from any file. A correctly
  # populated box holds 2578 (2555 library + 23 starters). 24/2578 means
  # semantic SOP search covered 0.9% of the corpus while the box reported pass.
  #
  # WHY THE EXISTING WIRING DID NOT COVER IT. run-full-install.sh phase 6i DOES
  # ingest, and DOES run in --update-only mode, and update-skills.sh DOES invoke
  # it further down. But that invocation is
  #     if bash "$_CC_RUN_INSTALL" --update-only ... ; then ✓ else ⚠ fi
  # -- a phase-6i fail_install is swallowed into an advisory "⚠ reported errors"
  # line that neither latches a gate, nor withholds the stamp, nor fails the
  # run. Phase 6i additionally SKIPPED itself entirely (exit 0) when no CLIENT_SLUG
  # resolved (until 2026-09-23; it now falls back to 'default' like U6c), and is a documented NO-OP whenever this box's CC checkout is not at
  # the installer's hardcoded DASHBOARD_DIR. Three independent silent paths to
  # "green with an empty library". This step is the fail-CLOSED backstop.
  #
  # CONTRACT:
  #   - IDEMPOTENT + NEVER CLOBBERS A HEALTHY BOX. ingest-sop-library.sh's
  #     already-populated gate exits 0 without downloading, backing up, or
  #     writing ANYTHING once the box is at/above the manifest's canonical
  #     population. A box already carrying the full library (and any
  #     client-authored SOPs on top) is left byte-for-byte alone. The ingester
  #     itself is upsert-only (INSERT OR REPLACE on a deterministic
  #     `sop_<slug>` primary key, INSERT OR IGNORE elsewhere) and DELETES
  #     nothing, so even a forced re-run cannot duplicate a row or drop a
  #     client SOP.
  #   - STARTER SEED PRESERVED. The 23 CC starters and the 2555 library rows
  #     occupy disjoint id-spaces (verified: 0 collisions), which is exactly why
  #     a populated box reads 2578 and not 2555.
  #   - SLUG IS NOT A BLOCKER. The client slug only scopes `client_template_vars`
  #     rows; the SOP rows themselves are global. So unlike phase 6i, a box with
  #     no resolvable slug still gets its library -- it falls back rather than
  #     skipping the ingest and calling that success.
  #   - ZERO EMBEDDING COST. This step ingests CONTENT ONLY. It makes no
  #     embedding API call and cannot bill the client's Gemini key. See the
  #     operator note the ingester prints about the resulting unembedded rows.
  #   - FAILS LOUD. Any genuine failure latches _U6C_SOPLIB_FAIL, which withholds
  #     the version stamp and exits 1 via the content-completeness gate below.
  #     "No Command Center DB on this box" is NOT a failure (the CC is simply not
  #     installed here) -- that is an informational skip.
  # ----------------------------------------------------------
  _U6C_SOPLIB_FAIL=0
  _U6C_SOPLIB_NOTE=""
  _U6C_INGEST_SH="$SKILLS_DIR/32-command-center-setup/scripts/ingest-sop-library.sh"
  [ -f "$_U6C_INGEST_SH" ] || _U6C_INGEST_SH="$EXTRACTED_DIR/32-command-center-setup/scripts/ingest-sop-library.sh"
  _U6C_ASSERT_PY="$SKILLS_DIR/32-command-center-setup/scripts/assert-sop-library-populated.py"
  [ -f "$_U6C_ASSERT_PY" ] || _U6C_ASSERT_PY="$EXTRACTED_DIR/32-command-center-setup/scripts/assert-sop-library-populated.py"
  _U6C_MANIFEST="$SKILLS_DIR/shared-utils/sop-library/SOP-LIBRARY-MANIFEST.json"
  [ -f "$_U6C_MANIFEST" ] || _U6C_MANIFEST="$EXTRACTED_DIR/shared-utils/sop-library/SOP-LIBRARY-MANIFEST.json"

  # ----------------------------------------------------------------------
  # SQLITE ACCESS (DEFECT FIX, sibling of ingest-sop-library.sh's own fix,
  # same live 2026-08 Hostinger VPS finding). U6c and U6c2 below re-read
  # `sops` / `sop_embeddings` row counts via a raw `sqlite3` CLI call with a
  # `2>/dev/null || echo 0` fallback -- on the shared Hostinger base image
  # (which ships libsqlite3-0 but NOT the sqlite3 CLI binary) that silently
  # turns "the CLI does not exist" into a FALSE ZERO. That false zero then
  # trips `_U6C_AFTER < _U6C_CANON` at the post-ingest re-check below EVEN
  # WHEN ingest-sop-library.sh (fixed the same night, now python3-stdlib
  # primary) just correctly reported success with the TRUE row count -- i.e.
  # fixing ingest-sop-library.sh alone is not sufficient; this updater's own
  # redundant re-verification carried the identical false-0 trap one layer
  # up. python3's stdlib sqlite3 (already a hard dependency of this exact
  # block's own DB resolution just below) is the primary path; the CLI is
  # kept only as a fallback. True "neither tool available" prints the
  # distinguishable, non-numeric sentinel SQLITE_UNAVAILABLE -- NEVER a
  # number -- so a caller that forgets to check it fails a `-lt`/`-ge`
  # integer test loudly instead of silently comparing against 0.
  # ----------------------------------------------------------------------
  _U6C_HAVE_PY3_SQLITE=0
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sqlite3' >/dev/null 2>&1; then
    _U6C_HAVE_PY3_SQLITE=1
  fi
  _U6C_HAVE_SQLITE3_CLI=0
  command -v sqlite3 >/dev/null 2>&1 && _U6C_HAVE_SQLITE3_CLI=1
  _sqlite_count() {  # _sqlite_count <db> <sql>
    local _scdb="$1" _scsql="$2"
    if [ "$_U6C_HAVE_PY3_SQLITE" = "1" ]; then
      SQLITE_COUNT_DB="$_scdb" SQLITE_COUNT_SQL="$_scsql" python3 -c '
import os, sqlite3
db = os.environ["SQLITE_COUNT_DB"]
sql = os.environ["SQLITE_COUNT_SQL"]
try:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    row = conn.execute(sql).fetchone()
    conn.close()
    print(int(row[0]) if row and row[0] is not None else 0)
except Exception:
    print(0)
' 2>/dev/null || echo 0
    elif [ "$_U6C_HAVE_SQLITE3_CLI" = "1" ]; then
      sqlite3 "file:${_scdb}?mode=ro" "$_scsql" 2>/dev/null || echo 0
    else
      echo "SQLITE_UNAVAILABLE"
    fi
  }

  # Canonical population from the manifest (single source of truth shared with
  # the ingester and embedding_health.py's coverage leg).
  _U6C_CANON=2555
  if [ -f "$_U6C_MANIFEST" ] && command -v python3 >/dev/null 2>&1; then
    _U6C_CANON="$(python3 -c 'import json,sys
try:
    print(int(json.load(open(sys.argv[1])).get("canonical_sop_count") or 2555))
except Exception:
    print(2555)' "$_U6C_MANIFEST" 2>/dev/null || echo 2555)"
  fi

  # Resolve the SAME mission-control.db every other Skill-32 script resolves,
  # via the shared resolver (honors $DASHBOARD_DB_PATH / $DATABASE_PATH first).
  _U6C_DB=""
  if command -v python3 >/dev/null 2>&1; then
    _U6C_DB="$(python3 -c '
import sys
from pathlib import Path
su = Path(sys.argv[1])
sys.path.insert(0, str(su))
try:
    from resolve_db import find_dashboard_db, is_db_found
    p = find_dashboard_db()
    print(str(p) if is_db_found(p) else "")
except Exception:
    print("")' "$SKILLS_DIR/shared-utils" 2>/dev/null || true)"
  fi

  echo ""
  echo "  Step U6c: SOP V2 library population check..."
  if [ ! -f "$_U6C_INGEST_SH" ]; then
    _U6C_SOPLIB_FAIL=1
    _U6C_SOPLIB_NOTE="ingest-sop-library.sh not found on this box (Skill 32 install is partial) — the SOP library could never be ingested"
    echo "  ✗ SOP library: ingester MISSING ($_U6C_INGEST_SH) — cannot populate the SOP database."
  elif [ -z "$_U6C_DB" ] || [ ! -f "$_U6C_DB" ]; then
    # No Command Center on this box: legitimately nothing to populate.
    echo "  — SOP library: no mission-control.db resolved on this box (Command Center not installed) — SKIP (informational, not a failure)."
  elif [ "$_U6C_HAVE_PY3_SQLITE" != "1" ] && [ "$_U6C_HAVE_SQLITE3_CLI" != "1" ]; then
    # Neither reader is available -- an honest, distinguishable FAIL, never a
    # false "0 rows". Latches like any other genuine U6c failure (see the
    # FAILS LOUD contract above) rather than guessing at a population number
    # that was never actually read.
    _U6C_SOPLIB_FAIL=1
    _U6C_SOPLIB_NOTE="cannot verify SOP library population -- neither python3's stdlib sqlite3 module nor a sqlite3 CLI binary is available on this box"
    echo "  ✗ SOP library: cannot verify population (neither python3's stdlib sqlite3 module nor a sqlite3 CLI binary is available) — refusing to guess."
  else
    _U6C_BEFORE="$(_sqlite_count "$_U6C_DB" "SELECT COUNT(*) FROM sops;")"
    echo "  → SOP library: db=$_U6C_DB  rows=$_U6C_BEFORE  canonical=$_U6C_CANON"
    if [ "${_U6C_BEFORE:-0}" -ge "${_U6C_CANON:-2555}" ] 2>/dev/null; then
      # Healthy box (e.g. an already-rolled client at 2578). Touch NOTHING.
      echo "  ✓ SOP library already at/above canonical population ($_U6C_BEFORE >= $_U6C_CANON) — no download, no write, DB untouched."
    else
      # Slug scopes client_template_vars only; the SOP rows are global, so a
      # missing slug must NOT skip the ingest (that is phase 6i's silent hole).
      _U6C_SLUG=""
      _U6C_STATE="$OC_WORKSPACE_DEFAULT/.workforce-build-state.json"
      if [ -f "$_U6C_STATE" ]; then
        _U6C_SLUG=$(jq -r '.companySlug // .clientSlug // .slug // ""' "$_U6C_STATE" 2>/dev/null || echo "")
      fi
      [ -n "$_U6C_SLUG" ] || _U6C_SLUG="default"
      echo "  → Ingesting SOP V2 library (box is under-populated: $_U6C_BEFORE < $_U6C_CANON)..."
      # DEFECT FIX (live 2026-08 Hostinger VPS finding): the previous form,
      # `_U6C_OUT="$(...)"; _U6C_RC=$?`, is a command-substitution ASSIGNMENT
      # followed by a SEPARATE statement (`;`). Under `set -euo pipefail`
      # (active at L128) a failing assignment aborts the script the instant
      # the substitution returns non-zero -- `_U6C_RC=$?` is never even
      # reached, so a genuine ingest-sop-library.sh failure killed the WHOLE
      # updater before Step U6c's own "FAILS LOUD... latches _U6C_SOPLIB_FAIL,
      # continues to the end" design (see the comment block above) ever got a
      # chance to run, and every phase after U6c (skill-38, MCP, pm2, the
      # stamp write) never executed. The `if VAR="$(...)"; then RC=0; else
      # RC=$?; fi` idiom below is set -e SAFE (the assignment is the tested
      # condition of an `if`, which `set -e` never aborts on) and is the exact
      # pattern this file already ships for the sibling U6c2 capture just
      # below and the R4 runtime-conformance verdict (~L5340).
      if _U6C_OUT="$(MISSION_CONTROL_DB="$_U6C_DB" bash "$_U6C_INGEST_SH" "$_U6C_SLUG" 2>&1)"; then
        _U6C_RC=0
      else
        _U6C_RC=$?
      fi
      printf '%s\n' "$_U6C_OUT" >> "$LOG_FILE"
      _U6C_TAIL="$(printf '%s' "$_U6C_OUT" | tail -n 3 | tr '\n' ' ')"
      if [ "$_U6C_RC" -ne 0 ]; then
        _U6C_SOPLIB_FAIL=1
        _U6C_SOPLIB_NOTE="ingest-sop-library.sh FAILED (rc=$_U6C_RC) — SOP library NOT populated (was $_U6C_BEFORE rows, canonical $_U6C_CANON). Last output: ${_U6C_TAIL}"
        echo "  ✗ SOP library ingest FAILED (rc=$_U6C_RC) — see $LOG_FILE"
      else
        _U6C_AFTER="$(_sqlite_count "$_U6C_DB" "SELECT COUNT(*) FROM sops;")"
        # Independent re-assert with the fail-CLOSED row-count gate (the same
        # one run-full-install.sh phase 6i uses). rc 0 from the ingester is not
        # accepted as proof on its own.
        _U6C_ASSERT_RC=0
        if [ -f "$_U6C_ASSERT_PY" ] && command -v python3 >/dev/null 2>&1; then
          python3 "$_U6C_ASSERT_PY" --db "$_U6C_DB" --min-total "$_U6C_CANON" --min-role-library 0 >>"$LOG_FILE" 2>&1 || _U6C_ASSERT_RC=$?
        fi
        if [ "${_U6C_AFTER:-0}" -lt "${_U6C_CANON:-2555}" ] 2>/dev/null || [ "$_U6C_ASSERT_RC" -ne 0 ]; then
          _U6C_SOPLIB_FAIL=1
          _U6C_SOPLIB_NOTE="SOP library ingest reported success but the table is STILL under-populated ($_U6C_AFTER rows < canonical $_U6C_CANON, row-count gate rc=$_U6C_ASSERT_RC) — refusing to call this update complete"
          echo "  ✗ SOP library STILL under-populated after ingest ($_U6C_AFTER < $_U6C_CANON, gate rc=$_U6C_ASSERT_RC)"
        else
          echo "  ✓ SOP library populated: $_U6C_BEFORE → $_U6C_AFTER rows (canonical $_U6C_CANON, row-count gate PASS)"
          printf '%s\n' "$_U6C_OUT" | grep -E '^\[sop-library\] (NOTE|  )' || true
        fi
      fi
    fi
  fi
  # <<< U6C-SOP-LIBRARY-END

  # ----------------------------------------------------------
  # Step U6c1b: universal-sops CRAFT-CLUSTER SOP ingest (ISSUE-12).
  #
  # WHY THIS IS SEPARATE FROM U6c ABOVE, and why it must run unconditionally.
  # An engine whose operating SOPs live in universal-sops/<cluster>/ as markdown
  # is in NEITHER source U6c knows about: not the shared sops.jsonl release
  # asset, and not 23-ai-workforce-blueprint/templates/role-library/<dept>/sops/.
  # The podcast engine is exactly that case (seven SOP-PODCAST-0*.md files,
  # department 'podcast', and role-library/podcast/ ships roles but no sops/
  # directory at all), so its entire runbook was invisible to the Command Center
  # SOP library and to semantic SOP search on every box in the fleet.
  #
  # U6c cannot carry this: a box at or above canonical population takes its
  # "touch NOTHING" branch and never invokes the ingester, and that is precisely
  # the box that has been missing these rows the longest. This step reads its own
  # signal and calls the ingester's --craft-clusters mode directly.
  #
  # Cost and safety: a local sqlite upsert keyed by slug. No download, no
  # network, ZERO embedding API calls (so zero cost on the client's own key),
  # no delete, and re-running is free. Additive: a non-zero exit is reported and
  # never latches a U6c failure, because the shared library is unaffected by it.
  #
  # The DEPARTMENT itself needs no new wiring here: 'podcast' is
  # universal_primary=true in department-naming-map.json's content-creator pack,
  # so it is already on the 30-department universal floor that
  # migrate-existing-workforce.sh's floor-fill and materialize-dept-agents.sh
  # materialize on every box. The SOPs were the missing half, not the department.
  # ----------------------------------------------------------
  _U6C_CRAFT_PY="$SKILLS_DIR/32-command-center-setup/scripts/ingest-sop-library.py"
  [ -f "$_U6C_CRAFT_PY" ] || _U6C_CRAFT_PY="$EXTRACTED_DIR/32-command-center-setup/scripts/ingest-sop-library.py"
  echo ""
  echo "  Step U6c1b: universal-sops craft-cluster SOP ingest..."
  if [ -z "$_U6C_DB" ] || [ ! -f "$_U6C_DB" ]; then
    echo "  - craft-cluster SOPs: no mission-control.db on this box (Command Center not installed); SKIP (informational)."
  elif [ ! -f "$_U6C_CRAFT_PY" ]; then
    echo "  - craft-cluster SOPs: ingest-sop-library.py not found on this box; SKIP (Skill 32 install is partial)."
  elif ! command -v python3 >/dev/null 2>&1; then
    echo "  - craft-cluster SOPs: python3 unavailable; SKIP."
  else
    if python3 "$_U6C_CRAFT_PY" --craft-clusters --db "$_U6C_DB" >>"$LOG_FILE" 2>&1; then
      _U6C_CRAFT_N="$(_sqlite_count "$_U6C_DB" "SELECT COUNT(*) FROM sops WHERE department='podcast';")"
      echo "  ✓ craft-cluster SOPs ingested (podcast department rows now: ${_U6C_CRAFT_N:-0}); see $LOG_FILE"
    else
      echo "  ⚠ craft-cluster SOP ingest returned non-zero (additive; the shared library is unaffected); see $LOG_FILE"
    fi
  fi
  unset _U6C_CRAFT_PY _U6C_CRAFT_N

  # ----------------------------------------------------------
  # >>> U6C2-SOP-EMBEDDINGS-BEGIN  (extracted verbatim by tests/unit/sop-embeddings-independent-gate.test.sh)
  # Step U6c2: SOP-embeddings population check (Bug D).
  #
  # WHY THIS IS SEPARATE FROM U6c ABOVE. U6c's gate is CONTENT row-count (the
  # `sops` table) vs the SOP-LIBRARY manifest's canonical_sop_count. A box
  # already at/above that threshold takes the "touch nothing" branch above
  # and ingest-sop-library.sh is NEVER INVOKED AT ALL from this updater -- so
  # the SOP-embeddings asset (a separate, free, sha256-pinned download that
  # makes ZERO embedding API calls) never reaches an already-populated box:
  # semantic SOP search stays keyword-only on that box forever. This step
  # reads its OWN signal -- `sop_embeddings` row count vs
  # SOP-EMBEDDINGS-MANIFEST.json's sop_count -- and provisions directly via
  # provision_sop_embeddings.py, independent of whatever U6c decided above.
  # provision_sop_embeddings.py carries its own idempotency gate (marker
  # table + row count vs manifest), so calling it here is safe even on the
  # under-populated path above, where U6c's own ingest already called it too.
  #
  # ADVISORY ONLY: never fails the roll, never withholds the version stamp,
  # never latches _U6C_SOPLIB_FAIL or any other stamp-gating flag. No client
  # key is ever billed -- this is a sha256-verified download + sqlite
  # ATTACH/INSERT, never an embedding API call.
  #
  # SELF-CONTAINED sqlite reader (DEFECT FIX, same live 2026-08 Hostinger VPS
  # finding as U6c above): this block is INDEPENDENT of U6c by design (see
  # test (4) below) and tests/unit/sop-embeddings-independent-gate.test.sh
  # extracts and sources it IN ISOLATION -- it must never depend on a helper
  # function U6c happens to define. python3's stdlib sqlite3 is the primary
  # path (a sqlite3 CLI is not guaranteed on every box, see U6c's comment);
  # the CLI is a fallback. Deliberately does NOT introduce a hard-fail branch
  # here (unlike U6c's gate) -- this step is advisory-only by contract, so
  # "cannot verify" degrades to the existing "under-populated" provisioning
  # attempt rather than a new failure mode.
  # ----------------------------------------------------------
  _u6c2_sqlite_count() {  # _u6c2_sqlite_count <db> <sql>
    local _u6c2scdb="$1" _u6c2scsql="$2"
    if command -v python3 >/dev/null 2>&1 && python3 -c 'import sqlite3' >/dev/null 2>&1; then
      SQLITE_COUNT_DB="$_u6c2scdb" SQLITE_COUNT_SQL="$_u6c2scsql" python3 -c '
import os, sqlite3
db = os.environ["SQLITE_COUNT_DB"]
sql = os.environ["SQLITE_COUNT_SQL"]
try:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    row = conn.execute(sql).fetchone()
    conn.close()
    print(int(row[0]) if row and row[0] is not None else 0)
except Exception:
    print(0)
' 2>/dev/null || echo 0
    elif command -v sqlite3 >/dev/null 2>&1; then
      sqlite3 "file:${_u6c2scdb}?mode=ro" "$_u6c2scsql" 2>/dev/null || echo 0
    else
      echo 0
    fi
  }
  _U6C2_EMBED_DIR="$SKILLS_DIR/shared-utils/sop-embed-once"
  [ -d "$_U6C2_EMBED_DIR" ] || _U6C2_EMBED_DIR="$EXTRACTED_DIR/shared-utils/sop-embed-once"
  _U6C2_MANIFEST="$_U6C2_EMBED_DIR/SOP-EMBEDDINGS-MANIFEST.json"
  _U6C2_PROVISION_PY="$_U6C2_EMBED_DIR/provision_sop_embeddings.py"

  echo ""
  echo "  Step U6c2: SOP-embeddings population check (independent of U6c content gate)..."
  if [ -z "$_U6C_DB" ] || [ ! -f "$_U6C_DB" ]; then
    echo "  — SOP embeddings: no mission-control.db resolved on this box — SKIP (informational, not a failure)."
  elif [ ! -f "$_U6C2_MANIFEST" ] || [ ! -f "$_U6C2_PROVISION_PY" ]; then
    echo "  — SOP embeddings: manifest or provisioner not found on this box — SKIP (informational, not a failure)."
  elif ! command -v python3 >/dev/null 2>&1; then
    echo "  — SOP embeddings: python3 MISSING — SKIP (informational, not a failure)."
  else
    _U6C2_SOP_COUNT=0
    if _U6C2_SOP_COUNT_RAW="$(python3 -c 'import json,sys
try:
    print(int(json.load(open(sys.argv[1])).get("sop_count") or 0))
except Exception:
    print(0)' "$_U6C2_MANIFEST" 2>/dev/null)"; then
      _U6C2_SOP_COUNT="$_U6C2_SOP_COUNT_RAW"
    fi
    _U6C2_EMB_TABLE="$(_u6c2_sqlite_count "$_U6C_DB" "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='sop_embeddings';")"
    _U6C2_EMB_ROWS=0
    if [ "${_U6C2_EMB_TABLE:-0}" = "1" ]; then
      # COVERAGE, not raw rows. A box whose sops.id is a content hash can hold a
      # FULL 2555-row sop_embeddings table in which every row is an ORPHAN keyed
      # to the asset's slug-derived ids -- nothing joins. Counting rows, that box
      # reads 2555 >= 2555 and this gate SKIPs it on every roll, forever. Counting
      # coverage it correctly reads 0 and gets provisioned. Fleet sweep 2026-09-12
      # found 6 boxes permanently stuck this way.
      _U6C2_EMB_ROWS="$(_u6c2_sqlite_count "$_U6C_DB" "SELECT COUNT(*) FROM sops s WHERE EXISTS (SELECT 1 FROM sop_embeddings e WHERE e.sop_id = s.id);")"
    fi
    echo "  → SOP embeddings: db=$_U6C_DB  rows=$_U6C2_EMB_ROWS  manifest sop_count=$_U6C2_SOP_COUNT"
    if [ "${_U6C2_SOP_COUNT:-0}" -le 0 ] 2>/dev/null; then
      echo "  — SOP embeddings: manifest sop_count missing/zero — SKIP (informational, no trustworthy count)."
    elif [ "${_U6C2_EMB_ROWS:-0}" -lt "${_U6C2_SOP_COUNT:-0}" ] 2>/dev/null; then
      echo "  → SOP embeddings under-populated ($_U6C2_EMB_ROWS < $_U6C2_SOP_COUNT) — provisioning shipped asset (download + sqlite ATTACH/INSERT only, ZERO embedding API calls)..."
      _U6C2_OUT=""
      if _U6C2_OUT="$(python3 "$_U6C2_PROVISION_PY" "$_U6C2_MANIFEST" "$_U6C_DB" 2>&1)"; then
        _U6C2_RC=0
      else
        _U6C2_RC=$?
      fi
      printf '%s\n' "$_U6C2_OUT" >> "$LOG_FILE"
      echo "  $(printf '%s' "$_U6C2_OUT" | tail -n 1)"
      if [ "$_U6C2_RC" -ne 0 ]; then
        echo "  ⚠ SOP-embeddings provisioning returned non-zero (rc=$_U6C2_RC) — ADVISORY, does not fail the roll or withhold the version stamp."
      fi
    else
      echo "  ✓ SOP embeddings already at/above manifest sop_count ($_U6C2_EMB_ROWS >= $_U6C2_SOP_COUNT) — SKIP, nothing to provision."
    fi
  fi
  # <<< U6C2-SOP-EMBEDDINGS-END

  # ----------------------------------------------------------
  # Step U6d: Command Center runtime configuration reconciliation.
  #
  # Mirrors U6c's update-path backstop for the two other runtime stores that
  # file sync alone cannot populate. The Command Center deliberately ships
  # config/departments.json as [] and company-config.json with the exact
  # template companyName "Your Company". Skill 32's later --update-only call
  # tries to populate departments, but both that phase and the outer caller
  # historically converted failures into WARN-only success. No update path
  # applied the build-state/ZHC identity to company-config or logo-config.
  #
  # CONTRACT:
  #   - source departments ONLY from this client's durable Skill-23 ZHC
  #     departments.json (exact build-state slug; no most-recent cross-client
  #     fallback);
  #   - source branding ONLY from .workforce-build-state.json and the matching
  #     ZHC company-config.json; never invent a company name;
  #   - replace ONLY the exact shipped companyName "Your Company", populate
  #     ONLY an empty departments array / empty logo URL, and preserve every
  #     already-correct value byte-for-byte;
  #   - independently re-assert all three files after the helper returns; a
  #     failed post-reconcile assertion, a missing python3, or a missing
  #     reconciler script withholds the version stamp through
  #     _U6D_CC_CONFIG_FAIL below (unchanged from before this fix).
  #
  # U6D-CC-RUNTIME FIX (2026-08-04 -- NOT the "DEFECT 2" GHL-MCP-runtime fix
  # elsewhere in this file; a separate fix, same pattern): the reconciler's
  # own non-zero exit used to be ONE undifferentiated "_U6D_CC_CONFIG_FAIL=1"
  # outcome regardless of WHY it failed, withholding the skills-content stamp
  # for a CC-side runtime-config
  # gap that has nothing to do with skills content — SKILL38 and the GHL MCP
  # converged perfectly on the boxes this blocked; only the stamp was
  # withheld, with no path back to green. reconcile_command_center_runtime.py
  # now distinguishes (see its own module docstring / main() contract):
  #   rc=2  UNPROVISIONED — this box's workforce interview has not completed,
  #         so no ZHC department/identity artifact exists yet. A KNOWN, VALID
  #         state: degrades to a plain advisory (_WORKFORCE_INCOMPLETE_NOTES,
  #         same bucket _D2_MIGRATE_STATUS already uses) — never touches
  #         _U6D_CC_CONFIG_FAIL, never withholds the stamp.
  #   rc=1  a genuine reconciliation failure (invalid/corrupt existing CC
  #         runtime data it correctly refuses to clobber — its own FATAL
  #         message states the exact remediation command — or an I/O error).
  #         Real, but CC-side, not skills-content: latches
  #         _U6D_CC_RUNTIME_FATAL (mirrors GHL_MCP_RUNTIME_FATAL) instead of
  #         _U6D_CC_CONFIG_FAIL, so the roll CONTINUES, the stamp still WRITES,
  #         and this run's FINAL exit code is 2 (not 0) — latch, continue,
  #         report, exit non-zero, the same pattern this file already ships
  #         for the GHL MCP runtime-conformance verdict and the dirty-Command-
  #         Center-checkout skip.
  # ----------------------------------------------------------
  _U6D_CC_CONFIG_FAIL=0
  _U6D_CC_CONFIG_NOTE=""
  _U6D_RECONCILE_PY="$SKILLS_DIR/shared-utils/reconcile_command_center_runtime.py"
  [ -f "$_U6D_RECONCILE_PY" ] || _U6D_RECONCILE_PY="$EXTRACTED_DIR/shared-utils/reconcile_command_center_runtime.py"
  _U6D_CC_DIR=""

  # Resolve an EXISTING Command Center only. No directory is created here; the
  # later D5/F10 branch owns first-time bootstrap. Explicit per-box overrides
  # win, followed by the platform's canonical path and legacy read paths.
  if [ "$OPENCLAW_PLATFORM" = "vps" ]; then
    _U6D_CC_CANDIDATES=(
      "${CC_APP_DIR:-}" "${BLACKCEO_COMMAND_CENTER_ROOT:-}"
      "/data/projects/command-center" "$HOME/projects/command-center"
      "/data/projects/blackceo-command-center"
      "$HOME/projects/blackceo-command-center"
      "$HOME/projects/mission-control" "$HOME/blackceo-command-center"
      "/opt/mission-control" "/app"
    )
  else
    _U6D_CC_CANDIDATES=(
      "${CC_APP_DIR:-}" "${BLACKCEO_COMMAND_CENTER_ROOT:-}"
      "$HOME/projects/command-center" "/data/projects/command-center"
      "$HOME/projects/blackceo-command-center"
      "/data/projects/blackceo-command-center"
      "$HOME/projects/mission-control" "$HOME/blackceo-command-center"
      "/opt/mission-control" "/app"
    )
  fi
  for _U6D_CANDIDATE in "${_U6D_CC_CANDIDATES[@]}"; do
    [ -n "$_U6D_CANDIDATE" ] || continue
    _U6D_REMOTE="$(git -C "$_U6D_CANDIDATE" remote get-url origin 2>/dev/null || echo "")"
    if [ -d "$_U6D_CANDIDATE/config" ] && [ -d "$_U6D_CANDIDATE/.git" ] && \
       [ -f "$_U6D_CANDIDATE/package.json" ] && \
       printf '%s' "$_U6D_REMOTE" | grep -q 'blackceo-command-center'; then
      _U6D_CC_DIR="$_U6D_CANDIDATE"
      break
    fi
  done
  unset _U6D_CANDIDATE _U6D_CC_CANDIDATES _U6D_REMOTE

  echo ""
  echo "  Step U6d: Command Center departments + branding population check..."
  if [ -z "$_U6D_CC_DIR" ]; then
    echo "  — Command Center runtime config: no installed Command Center checkout — SKIP (informational)."
  elif ! command -v python3 >/dev/null 2>&1; then
    _U6D_CC_CONFIG_FAIL=1
    _U6D_CC_CONFIG_NOTE="python3 is unavailable — departments/branding could not be reconciled or verified"
    echo "  ✗ Command Center runtime config: python3 MISSING — cannot populate or verify."
  elif [ ! -f "$_U6D_RECONCILE_PY" ]; then
    _U6D_CC_CONFIG_FAIL=1
    _U6D_CC_CONFIG_NOTE="reconcile_command_center_runtime.py is missing — the update cannot populate departments/branding"
    echo "  ✗ Command Center runtime config: reconciler MISSING ($_U6D_RECONCILE_PY)."
  else
    _U6D_OUT=""
    _U6D_RC=0
    if _U6D_OUT="$(python3 "$_U6D_RECONCILE_PY" \
        --workspace "$OC_WORKSPACE_DEFAULT" \
        --command-center-dir "$_U6D_CC_DIR" 2>&1)"; then
      printf '%s\n' "$_U6D_OUT" >> "$LOG_FILE"
    else
      _U6D_RC=$?
      printf '%s\n' "$_U6D_OUT" >> "$LOG_FILE"
    fi
    if [ "$_U6D_RC" -eq 2 ]; then
      # UNPROVISIONED (case a): a KNOWN, VALID state -- this box's workforce
      # interview has not completed, so there is no legitimate ZHC artifact
      # to source departments/identity from yet. Route to the SAME advisory
      # bucket _D2_MIGRATE_STATUS already uses below, worded the same
      # interview-completion-aware way (never implying an interview is
      # unfinished when the box's own state records it complete). Does NOT
      # touch _U6D_CC_CONFIG_FAIL and does NOT withhold the stamp.
      _U6D_TAIL="$(printf '%s' "$_U6D_OUT" | tail -n 3 | tr '\n' ' ')"
      _U6D_IV_STATE_FILE="$OC_WORKSPACE_DEFAULT/.workforce-build-state.json"
      _U6D_IV_DONE="$(jq -r '.interviewComplete // false' "$_U6D_IV_STATE_FILE" 2>/dev/null || echo false)"
      if [ "$_U6D_IV_DONE" = "true" ]; then
        _WORKFORCE_INCOMPLETE_NOTES="${_WORKFORCE_INCOMPLETE_NOTES}  - Command Center runtime config (U6d, reconcile_command_center_runtime.py): interview COMPLETE (respected) — no ZHC department/identity artifact resolved yet for this client; advisory only, does NOT withhold the stamp — ${_U6D_TAIL}\n"
      else
        _WORKFORCE_INCOMPLETE_NOTES="${_WORKFORCE_INCOMPLETE_NOTES}  - Command Center runtime config (U6d, reconcile_command_center_runtime.py): workforce interview not yet complete for this box — dashboard departments/branding stay unpopulated until it is; advisory only, does NOT withhold the stamp — ${_U6D_TAIL}\n"
      fi
      echo "  ⚠ Command Center runtime config: box not yet provisioned (workforce interview incomplete) — ADVISORY, NOT blocking the version stamp."
    elif [ "$_U6D_RC" -ne 0 ]; then
      # Genuine reconciliation failure (case b): CC-side runtime-config data
      # problem, not skills content. Latch the FINAL-verdict flag (mirrors
      # GHL_MCP_RUNTIME_FATAL) instead of the stamp-gating _U6D_CC_CONFIG_FAIL
      # -- the roll continues and the stamp still writes; this run's exit
      # code becomes 2 at the very end (see the U6D-CC-RUNTIME final verdict block).
      _U6D_CC_RUNTIME_FATAL="yes"
      _U6D_TAIL="$(printf '%s' "$_U6D_OUT" | tail -n 6 | tr '\n' ' ')"
      _U6D_CC_RUNTIME_DETAIL="reconcile_command_center_runtime.py FAILED (rc=$_U6D_RC): ${_U6D_TAIL}"
      echo "  ✗ Command Center departments/branding reconciliation FAILED (rc=$_U6D_RC) — see $LOG_FILE"
      echo "    (skills content stays current and the version stamp still writes; this run will exit 2 — see the final summary for the exact remediation)"
    elif ! python3 -c 'import json,sys
cc=sys.argv[1]
deps=json.load(open(cc+"/config/departments.json"))
company=json.load(open(cc+"/config/company-config.json"))
# CONTENT-integrity assertions ONLY: departments must be populated and the
# exact "Your Company" placeholder must be gone. The logo is intentionally NOT
# asserted here — an empty logoUrl is a BRANDING gap, not a content failure,
# and must never withhold the version stamp (the "optional step aborts the
# updater before the stamp" bug class). Logo is checked advisory-only below.
assert isinstance(deps,list) and len(deps)>0
assert company.get("companyName") != "Your Company"' \
        "$_U6D_CC_DIR" >>"$LOG_FILE" 2>&1; then
      _U6D_CC_CONFIG_FAIL=1
      _U6D_CC_CONFIG_NOTE="reconciler returned success but independent assertion found empty departments or the exact placeholder companyName"
      echo "  ✗ Command Center runtime config STILL incomplete after reconciliation — refusing update success."
    elif python3 -c 'import json,sys
cc=sys.argv[1]
logo=json.load(open(cc+"/public/logo-config.json"))
sys.exit(0 if (isinstance(logo.get("logoUrl"),str) and logo["logoUrl"].strip()) else 1)' \
        "$_U6D_CC_DIR" >>"$LOG_FILE" 2>&1; then
      echo "  ✓ Command Center runtime config populated and verified (departments non-empty; branding non-placeholder; logo present)."
    else
      echo "  ⚠ Command Center runtime config verified (departments non-empty; branding non-placeholder); logoUrl is empty — ADVISORY branding gap, NOT blocking the version stamp."
    fi
  fi

  # ----------------------------------------------------------
  # v10.15.47: WIRING PHASE -- per-skill executed steps (not prose).
  # For every installed skill folder, this phase:
  #   1. Runs the skill's own installer (wire.sh > install.sh > setup-*.sh) if present, idempotent.
  #   2. Idempotently merges CORE_UPDATES.md into workspace AGENTS/TOOLS/MEMORY/SOUL files.
  #   3. Installs OS prereqs (imagemagick/ffmpeg) via brew (Mac) idempotently.
  #   4. Wires skill 36's GHL MCP under nested mcp.servers via `openclaw mcp set`.
  #
  # State guard: each skill writes a sentinel file $SKILLS_DIR/<skill>/.wired-<version>
  # so the loop is safe to re-run -- it skips already-wired skills.
  #
  # Scope: additive only. Never edits IDENTITY.md, never rebuilds workforce,
  # never clobbers existing AGENTS.md sections -- only appends new ones.
  # ----------------------------------------------------------

  # Resolve workspace directory (2026.x-aware; mirrors write_update_pending_flag).
  # v14.3.15 2026.x agent-dir fix: the old heuristic checked $HOME/clawd first — on VPS
  # boxes that still carry a legacy /data/clawd/ (or symlink at $HOME/clawd) the
  # sentinels and core-update blocks were written to that dead path while the
  # running agent read from the 2026.x agent dir, not the legacy workspace. The gate
  # then reported core-sentinel-missing even when the wiring ran cleanly.
  # FIX: use obs_resolve_workspace (which honours openclaw.json agents[].workspace)
  # as the primary resolver.  Then ALSO detect the active 2026.x agent dir and
  # dual-write sentinels there so both the legacy-workspace path AND the agent-dir
  # path are covered — whichever path the running agent reads from will see the
  # sentinel.
  #
  # v21.3.1: the "legacy heuristic" fallback that used to live here was
  #     WIRE_WORKSPACE_DIR="$HOME/clawd"
  #     [ ! -d "$WIRE_WORKSPACE_DIR" ] && WIRE_WORKSPACE_DIR="$HOME/.openclaw/workspace"
  # -- a SILENT guess, and a guess that DISAGREED with the equally silent guess in
  # write_update_pending_flag ($HOME/.openclaw/workspace). So the same run could
  # write core-update blocks into one AGENTS.md and the UPDATE PENDING flag into a
  # DIFFERENT one, purely because scripts/onboarding-state.sh is sourced
  # CONDITIONALLY. "A directory exists" is not evidence that it is the workspace.
  # Now: the one announced resolver, and an unresolvable workspace STOPS the run
  # before a single core file is touched.
  WIRE_WORKSPACE_DIR=""
  if ! oc_resolve_workspace_announced "core-update wiring target (AGENTS/TOOLS/MEMORY/SOUL/IDENTITY/USER)"; then
    echo "  ✗ Refusing to wire CORE_UPDATES -- workspace unresolved (see above). No core file was touched." >&2
    exit 1
  fi
  WIRE_WORKSPACE_DIR="$OC_WS_RESOLVED"
  mkdir -p "$WIRE_WORKSPACE_DIR"

  # Detect the active 2026.x agent dir for dual-write.
  # On VPS the agent reads from /data/.openclaw/agents/<name>/AGENTS.md;
  # on Mac from $HOME/.openclaw/agents/<name>/AGENTS.md.  Prefer /data prefix.
  _OC_AGENTS_ROOT="$HOME/.openclaw/agents"
  [ -d "/data/.openclaw/agents" ] && _OC_AGENTS_ROOT="/data/.openclaw/agents"
  WIRE_AGENT_DIR=""
  if [ -d "$_OC_AGENTS_ROOT/main" ]; then
    WIRE_AGENT_DIR="$_OC_AGENTS_ROOT/main"
  else
    for _oa in "$_OC_AGENTS_ROOT"/*/; do
      [ -d "${_oa%/}" ] && { WIRE_AGENT_DIR="${_oa%/}"; break; }
    done
    unset _oa
  fi
  unset _OC_AGENTS_ROOT

  # Brew path (Mac only; VPS branch kept out, VPS uses update-skills-vps.sh)
  BREW_CMD="$(command -v brew 2>/dev/null || echo '')"

  # ---- Helper: idempotent CORE_UPDATES.md merger (v12.3.11 format-robust) ----
  # Recognises ALL 14 header conventions found in the repo (em-dash, bracket h2/h3,
  # bold-bracket, plain h3, Add-to, (append), Addition, Update, bare filename h2).
  # Adds IDENTITY and USER to target_map. Wraps appended blocks in BEGIN/END markers
  # for future in-place updates. Stamps sentinel even when 0 mergeable sections found.
  # Emits UNRECOGNIZED HEADER warnings; exits non-zero under CORE_UPDATES_STRICT=1.
  wire_core_updates() {
    local SKILL_FOLDER="$1"   # e.g. "36-ghl-mcp-setup"
    local CU_FILE="$SKILLS_DIR/$SKILL_FOLDER/CORE_UPDATES.md"
    [ -f "$CU_FILE" ] || return 0

    # Map section headers to workspace target files
    local AGENTS_FILE="$WIRE_WORKSPACE_DIR/AGENTS.md"
    local TOOLS_FILE="$WIRE_WORKSPACE_DIR/TOOLS.md"
    local MEMORY_FILE="$WIRE_WORKSPACE_DIR/MEMORY.md"
    local SOUL_FILE="$WIRE_WORKSPACE_DIR/SOUL.md"
    local IDENTITY_FILE="$WIRE_WORKSPACE_DIR/IDENTITY.md"
    local USER_FILE="$WIRE_WORKSPACE_DIR/USER.md"
    touch "$AGENTS_FILE" "$TOOLS_FILE" "$MEMORY_FILE" "$SOUL_FILE" \
          "$IDENTITY_FILE" "$USER_FILE" 2>/dev/null || true

    # Sentinel: skip if this skill's core updates are already merged IN THE
    # WORKSPACE TARGETS the verification gate reads.
    # v14.3.15 added an extra leg reading the 2026.x agent-dir AGENTS.md stub
    # ($WIRE_AGENT_DIR/AGENTS.md) so a box previously wired via the agent-dir
    # path would not be re-wired. That leg was WRONG: the gate
    # (scripts/onboarding-state.sh:456-465, lib-onboarding-state.sh
    # oc_core_sentinel_present) reads ONLY the workspace core files, and the
    # dual-write at the bottom of this function stamps the stub unconditionally.
    # A stale stub sentinel therefore short-circuited the merge FOREVER while
    # the gate kept reporting core-updates:sentinel-missing for 01/02/03/69/
    # 71/72. The skip-check must judge the same files the gate does.
    #
    # ORPHAN-SENTINEL leg. The sentinel alone is NOT evidence that the payload
    # landed: the merge stamps it UNCONDITIONALLY (see the SENTINEL block at the
    # bottom of the python below), so a box whose payload write was interrupted
    # or later pruned carries the stamp with no content. Keying the skip on the
    # stamp alone made that orphan permanent — the merge returned 0 forever,
    # skill 36's QC Section E/H asserts (Tier Escalation Protocol, canonical
    # state block, GHL_COMMUNITY_MCP_URL, TOOLS.md/MEMORY.md records, tier table)
    # failed on every pass, and the onboarding-resume cron looped.
    # The skip now ALSO requires the payload's own BEGIN marker in a target file
    # — the same evidence the python's idempotency guard uses. A genuinely wired
    # skill still short-circuits; an orphan re-merges (the merge is idempotent
    # per target via that BEGIN guard, so a re-merge cannot duplicate a block).
    local SENTINEL="<!-- skill:${SKILL_FOLDER}:core-update-applied -->"
    local _cu_proot="" CU_MASTER_FILES_DIR="${OPENCLAW_MASTER_FILES_DIR:-${MASTER_FILES_DIR:-}}"
    if [ -z "$CU_MASTER_FILES_DIR" ]; then
      if [ -f /data/.openclaw/openclaw.json ]; then
        CU_MASTER_FILES_DIR="/data/.openclaw/master-files"
      elif _cu_proot="$(oc_persist_root 2>/dev/null)"; then
        CU_MASTER_FILES_DIR="$_cu_proot/openclaw-master-files"
      else
        CU_MASTER_FILES_DIR="$HOME/Downloads/openclaw-master-files"
      fi
    fi
    # DANGLING-POINTER leg (canary6 skill 36): a BEGIN pointer whose REF zone
    # is missing from the bootstrap-references file is short-circuited forever
    # by the check below, and the sweep likewise skips already-pointer blocks,
    # so the payload text is reachable nowhere. Detect that state here: any
    # BEGIN skill:<folder>: pointer block naming a ref file with no matching
    # REF zone forces a re-merge (BEGIN guard below stays idempotent per
    # target once the pointer is expanded by the sweep from the fresh text).
    local _dangling=0 _wsf _reftxt=""
    for _wsf in "$AGENTS_FILE" "$TOOLS_FILE" "$MEMORY_FILE" "$SOUL_FILE"; do
      [ -f "$_wsf" ] || continue
      grep -qF "<!-- BEGIN skill:${SKILL_FOLDER}:" "$_wsf" 2>/dev/null || continue
      grep -qF '**Full text:**' "$_wsf" 2>/dev/null || continue
      _reftxt="$(grep -oE 'bootstrap-references/(AGENTS|TOOLS|MEMORY|SOUL)\.md' "$_wsf" 2>/dev/null | head -1)"
      [ -n "$_reftxt" ] || continue
      local _refpath="${CU_MASTER_FILES_DIR:-}/$_reftxt"
      if [ ! -f "$_refpath" ] || ! grep -qF "<!-- BEGIN REF skill:${SKILL_FOLDER}:" "$_refpath" 2>/dev/null; then
        _dangling=1; break
      fi
    done
    unset _wsf _reftxt _refpath
    if [ "$_dangling" = "0" ] && { grep -qF "$SENTINEL" "$AGENTS_FILE" 2>/dev/null || \
         grep -qF "$SENTINEL" "$TOOLS_FILE" 2>/dev/null || \
         grep -qF "$SENTINEL" "$MEMORY_FILE" 2>/dev/null || \
         grep -qF "$SENTINEL" "$SOUL_FILE" 2>/dev/null; } && \
       grep -qF "<!-- BEGIN skill:${SKILL_FOLDER}:" \
         "$AGENTS_FILE" "$TOOLS_FILE" "$MEMORY_FILE" "$SOUL_FILE" \
         "$IDENTITY_FILE" "$USER_FILE" 2>/dev/null; then
      return 0
    fi
    if [ "$_dangling" = "1" ]; then
      echo "    [CORE_UPDATES] $SKILL_FOLDER pointers dangle (no REF zone) — re-merging payload"
    fi

    # Parse CORE_UPDATES.md with the format-robust normalising parser.
    # Recognises ALL header conventions across all 14 formats in the repo:
    #   FORMAT 1/3: ## X.md - UPDATE REQUIRED  (ASCII / en-dash h2)
    #   FORMAT 2:   ## X.md — UPDATE REQUIRED  (em-dash h2)
    #   FORMAT 4:   ## [ADD TO X.md]           (bracket h2, optional trailing note)
    #   FORMAT 5:   ### [ADD TO X.md]          (bracket h3)
    #   FORMAT 6:   **[ADD TO X.md]**          (bold-bracket inline)
    #   FORMAT 7:   ### X.md                   (plain h3, under Suggested snippets)
    #   FORMAT 8/9: ## Add to X.md             (verb-first h2)
    #   FORMAT 10:  ## X.md (append)           (paren suffix h2)
    #   FORMAT 11:  ## X.md append             (bare suffix word h2)
    #   FORMAT 12:  ## X.md Addition/Update    (mixed suffix h2)
    #   FORMAT 13:  ## X.md                    (bare filename h2, where:+fenced)
    # python3 is a hard dependency on Mac (already noted in the existing comment).
    # Resolve THIS box's master-files root so `[MASTER_FILES_FOLDER]`-style
    # template variables in a CORE_UPDATES.md payload are FILLED before the block
    # is written. An unfilled variable shipped to a live box as the literal text
    # `[MASTER_FILES_FOLDER]/64-agnes-video/agnes-video-full.md` — a pointer to a
    # path that exists nowhere. Same platform rule the skill installers use.

    python3 - \
        "$CU_FILE" "$AGENTS_FILE" "$TOOLS_FILE" "$MEMORY_FILE" \
        "$SOUL_FILE" "$IDENTITY_FILE" "$USER_FILE" \
        "$SENTINEL" "$SKILL_FOLDER" \
        "${CORE_UPDATES_STRICT:-0}" "$CU_MASTER_FILES_DIR" <<'PYEOF'
import sys, re, os, errno  # >>> CORE-UPDATES-PY-BEGIN (extracted verbatim by tests/unit/updater-write-preflight-permission-block.test.sh)


def _oc_owner_pair(path):
    """"user:group" for a path, falling back to numeric ids, then to unknown."""
    try:
        st = os.stat(path)
    except Exception:
        return 'unknown'
    try:
        import pwd, grp
        return pwd.getpwuid(st.st_uid).pw_name + ':' + grp.getgrgid(st.st_gid).gr_name
    except Exception:
        return str(st.st_uid) + ':' + str(st.st_gid)


def _oc_me():
    try:
        import pwd
        return pwd.getpwuid(os.geteuid()).pw_name
    except Exception:
        return str(os.geteuid())


def _oc_write_failed(path, exc):
    """ONE actionable line instead of a traceback, then a clean exit 1.

    THE DEFECT THIS REPLACES. On nine VPS boxes the append below hit a
    root-owned workspace/AGENTS.md and raised
      PermissionError: [Errno 13] Permission denied: .../workspace/AGENTS.md
    as a bare traceback in the middle of a multi-thousand-line log, hundreds of
    lines into this program, with a PASSING content gate printed above it. The
    run exited 1 and the version stamp was withheld. The fix that matters is
    the shell WRITE PRE-FLIGHT in update-skills.sh, which now refuses at the top
    of the log. This is the belt to that braces: if a path somehow becomes
    unwritable after the pre-flight passed, the operator still gets a sentence
    naming the owner, the user and the remedy, not a stack trace.
    """
    if getattr(exc, 'errno', None) in (errno.EACCES, errno.EPERM, errno.EROFS):
        run_owner = _oc_owner_pair(os.path.dirname(path) or '.')
        if run_owner == 'unknown':
            run_owner = 'node:node'
        print('PERMISSION BLOCK: ' + path + ' is owned by ' + _oc_owner_pair(path)
              + ' but the updater runs as ' + _oc_me()
              + '; on a Docker box run: docker exec <container> chown '
              + run_owner + ' ' + path, file=sys.stderr)
    else:
        print('[CORE_UPDATES] FATAL: could not write ' + path + ': ' + repr(exc),
              file=sys.stderr)
    print('[CORE_UPDATES] nothing further was written and NO version stamp follows. '
          'Fix the cause above and re-run.', file=sys.stderr)
    raise SystemExit(1)

(cu_path, agents_f, tools_f, memory_f, soul_f,
 identity_f, user_f, sentinel, skill_folder, strict_mode,
 master_files_dir) = sys.argv[1:]
strict = (strict_mode == "1")

target_map = {
    'agents':   agents_f,
    'tools':    tools_f,
    'memory':   memory_f,
    'soul':     soul_f,
    'identity': identity_f,
    'user':     user_f,
}

try:
    text = open(cu_path, encoding='utf-8', errors='replace').read()
except Exception:
    sys.exit(0)

# ---------------------------------------------------------------------------
# HEADER RECOGNITION
# A "core section header" is a line that:
#   (a) starts with ## or ### (h2/h3), OR is a **[ADD TO X.md]** bold-bracket,
#   (b) AND contains exactly one of the six target filenames.
#
# The regex captures:
#   group(hashes)  — ## or ### (or None for bold-bracket)
#   group(target)  — AGENTS|TOOLS|MEMORY|SOUL|IDENTITY|USER (case-insensitive)
#   group(rest)    — remainder of the line after ".md" (for directive parsing)
#
# We build a single pattern that handles all known formats.
# The "no update" / "no change" signals come from the full line text (rest).
# ---------------------------------------------------------------------------

TARGETS = r'(AGENTS|TOOLS|MEMORY|SOUL|IDENTITY|USER)'

# Structural headers that must NOT be treated as target sections even though
# they contain one of the target names (e.g. "## Relevant (update allowed)")
STRUCTURAL_PREFIXES = (
    'rule', 'relevant', 'optional', 'non-relevant', 'what not',
    'where to', 'purpose', 'quick reference', 'core .md', 'what to add',
    'suggested snippets', 'verification', 'placement decision',
    'credential storage', 'add this', 'paste these', 'check if running',
)

def is_structural(line_text):
    """Return True if the heading looks like a structural/meta header."""
    # Strip leading #, *, [, whitespace
    stripped = re.sub(r'^[#*\[\s]+', '', line_text).strip().lower()
    return any(stripped.startswith(p) for p in STRUCTURAL_PREFIXES)

def classify_directive(rest_text):
    """
    Given the text AFTER '<TARGET>.md' on a header line, decide:
      'skip'   — this section is a no-op (no-update / no-change / do-not-edit)
      'merge'  — real content section
    """
    t = rest_text.lower()
    # Explicit skip signals
    skip_signals = ('no update', 'no change', 'do not edit', 'not relevant',
                    'no update needed', 'no update required')
    for sig in skip_signals:
        if sig in t:
            return 'skip'
    return 'merge'

# Build the master header recognition regex.
# It matches lines in these forms:
#   1. ^(#{2,3})\s+  ... TARGET\.md ...   (h2/h3 with target anywhere on line)
#   2. ^\*\*\[ADD TO TARGET\.md\]\*\*     (bold-bracket)
#
# We use MULTILINE so ^ matches start-of-line.
# We capture the target name and the full line text so we can classify it.

HEADER_PATTERN = re.compile(
    r'^(?:'
    # h2/h3: optional leading [, optional ADD/APPEND TO, target, optional rest
    r'(#{2,3})\s+(?:\[?(?:ADD\s+TO|APPEND\s+TO|ADD|APPEND|UPDATE)?\s*)?'
    + TARGETS + r'\.md(.*?)'
    r'|'
    # bold-bracket: **[ADD TO TARGET.md]** (optional trailing text)
    r'\*\*\[(?:ADD\s+TO|APPEND\s+TO)?\s*' + TARGETS + r'\.md\]?\*\*(.*?)'
    r')$',
    re.IGNORECASE | re.MULTILINE
)

def extract_target_and_directive(m):
    """
    From a regex match, return (target_key, directive) where
      target_key  — lowercase 'agents'|'tools'|'memory'|'soul'|'identity'|'user'
      directive   — 'merge' or 'skip'
    """
    # Group layout: (hashes, target_h2, rest_h2, target_bold, rest_bold)
    # group(1)=hashes, group(2)=target for h2/h3, group(3)=rest for h2/h3
    # group(4)=target for bold, group(5)=rest for bold
    target = (m.group(2) or m.group(4) or '').lower()
    rest   = (m.group(3) or m.group(5) or '')
    directive = classify_directive(rest)
    return target, directive

# ---------------------------------------------------------------------------
# STRUCTURAL HEADER DETECTION (for section boundary purposes)
# Any h2 that does NOT match a target name stops the current section.
# ---------------------------------------------------------------------------
ANY_H2_RE = re.compile(r'^#{1,3}\s+\S', re.MULTILINE)

# ---------------------------------------------------------------------------
# SCAN: collect all section matches with their positions
# ---------------------------------------------------------------------------
all_matches = list(HEADER_PATTERN.finditer(text))

# Filter out structural headers
real_sections = []
for m in all_matches:
    full_line = m.group(0)
    if is_structural(full_line):
        continue
    target, directive = extract_target_and_directive(m)
    if not target or target not in target_map:
        continue
    real_sections.append((m, target, directive))

# ---------------------------------------------------------------------------
# UNRECOGNIZED HEADER detection
# Any line that contains "TARGET.md" in a heading/bold context but was NOT
# captured by our regex is potentially an unrecognized format.
# ---------------------------------------------------------------------------
LOOSE_RE = re.compile(
    r'^(?:#{2,3}|\*\*\[)[^\n]*' + TARGETS + r'\.md[^\n]*$',
    re.IGNORECASE | re.MULTILINE
)
all_loose = set(m.group(0).strip() for m in LOOSE_RE.finditer(text))
recognized_lines = set(m[0].group(0).strip() for m in real_sections)
# Also count structural headers as recognized (they are intentionally not merged)
structural_lines = set()
for m in all_matches:
    if is_structural(m.group(0)):
        structural_lines.add(m.group(0).strip())

unrecognized = []
for line in all_loose:
    if line not in recognized_lines and line not in structural_lines:
        unrecognized.append(line)

if unrecognized:
    for u in unrecognized:
        print(f'[CORE_UPDATES] UNRECOGNIZED HEADER in {skill_folder}: {u}', file=sys.stderr)
    if strict:
        sys.exit(1)

# ---------------------------------------------------------------------------
# MERGE PHASE
# For each real non-skip section, extract content up to the next section header
# (of any kind) and append it wrapped in BEGIN/END markers.
# ---------------------------------------------------------------------------

# Fenced-code spans: headings INSIDE a ``` ... ``` fence are payload text, not
# section boundaries. CORE_UPDATES.md puts the real "exact text to add" inside a
# fenced block whose FIRST line is often itself an h2 (e.g. the skill-22 AGENTS.md
# payload starts with "## Book-to-Persona Skill (Installed)"). Without this guard
# the boundary scan cut the section at that in-fence heading, so the actual
# payload (the Persona Reflex / Task-Mode body) never merged while the sentinel
# was still stamped — a marker with no body. Excluding in-fence heading positions
# lets the WHOLE fenced payload transfer.
def _fenced_spans(s):
    spans = []
    start = None
    for fm in re.finditer(r'^[ \t]*```', s, re.MULTILINE):
        if start is None:
            start = fm.start()
        else:
            spans.append((start, fm.end()))
            start = None
    return spans

_FENCES = _fenced_spans(text)

def _in_fence(pos):
    return any(a <= pos < b for (a, b) in _FENCES)

# Build a flat list of all heading positions (for section boundary detection),
# skipping any heading that lives inside a fenced code block (payload, not boundary).
all_heading_positions = sorted(
    [m.start() for m in ANY_H2_RE.finditer(text) if not _in_fence(m.start())] +
    [m.start() for m in re.finditer(r'^\*\*\[', text, re.MULTILINE) if not _in_fence(m.start())]
)

def next_section_start(pos):
    """Return start of next heading at or after pos, or len(text)."""
    for hp in all_heading_positions:
        if hp > pos:
            return hp
    return len(text)

merged_count = 0

# ---------------------------------------------------------------------------
# EXECUTE THE INSTRUCTION — never paste it. (no-paste rule)
#
# THE DEFECT THIS CLOSES. The merger copied the section body verbatim, and almost
# every CORE_UPDATES.md writes its payload as an INSTRUCTION wrapping the payload:
#
#     ## AGENTS.md - UPDATE REQUIRED
#     Add:
#     ```
#     ## Agnes Image 2.1 Flash
#     - ...
#     ```
#     ---
#
# So what landed in every box's AGENTS.md was the word "Add:", a markdown code
# fence, the payload, the closing fence and a horizontal rule — the recipe pasted
# instead of executed. Proven live: skills 63 and 64 both shipped that shape to the
# fleet, and skill 64's pointer additionally arrived as the UNFILLED template
# variable `[MASTER_FILES_FOLDER]/64-agnes-video/agnes-video-full.md`.
#
# clean_block() removes exactly three things and NOTHING else:
#   1. a leading imperative directive line ("Add:", "Append:", "Add this:", …)
#   2. a code fence that WRAPS THE WHOLE remaining block — opening fence on the
#      first line, closing fence on the last, and an EVEN number of fence lines
#      between them (so any fenced example inside the payload is itself balanced
#      and survives intact). An ODD inner count means the first line is not a
#      wrapper at all, and the block is then left exactly as written.
#   3. a trailing horizontal rule left over from the doc's section separator
# then fills the master-files template variables with this box's resolved path.
# Every other byte of the payload is preserved exactly.
# ---------------------------------------------------------------------------
DIRECTIVE_LINE_RE = re.compile(
    r'^\s*(?:add|append|add this|add the following|append the following|'
    r'paste|paste this|insert|insert this)\b[^\n:]{0,40}:\s*$',
    re.IGNORECASE,
)
FENCE_LINE_RE = re.compile(r'^\s*```')
MASTER_FILES_TOKENS = (
    '[MASTER_FILES_FOLDER]', '[MASTER-FILES-FOLDER]', '{{MASTER_FILES_FOLDER}}',
    '<MASTER_FILES_FOLDER>', '[MASTER_FILES_DIR]', '{{MASTER_FILES_DIR}}',
)


def clean_block(raw):
    lines = raw.split('\n')

    # 1. leading directive line(s) + the blank lines that follow them
    while lines and (not lines[0].strip() or DIRECTIVE_LINE_RE.match(lines[0])):
        if lines[0].strip() and not DIRECTIVE_LINE_RE.match(lines[0]):
            break
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()

    # 3. trailing horizontal rule (done before the fence check so a rule sitting
    #    AFTER the closing fence cannot hide it)
    while lines and lines[-1].strip() in ('---', '***', '___'):
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()

    # 2. a fence that wraps the WHOLE block
    if len(lines) >= 2 and FENCE_LINE_RE.match(lines[0]) and FENCE_LINE_RE.match(lines[-1]):
        inner = lines[1:-1]
        if sum(1 for ln in inner if FENCE_LINE_RE.match(ln)) % 2 == 0:
            lines = inner
            while lines and not lines[0].strip():
                lines.pop(0)
            while lines and not lines[-1].strip():
                lines.pop()

    out = '\n'.join(lines).strip()
    if master_files_dir:
        for tok in MASTER_FILES_TOKENS:
            out = out.replace(tok, master_files_dir)
    return out


for (m, target, directive) in real_sections:
    if directive == 'skip':
        continue
    target_file = target_map[target]

    # Extract block: from end of matched header line to next heading
    content_start = m.end()
    content_end = next_section_start(m.start() + 1)
    block = clean_block(text[content_start:content_end].strip())

    if not block:
        continue

    # Check for BEGIN/END idempotency marker in target file
    begin_marker = f'<!-- BEGIN skill:{skill_folder}:{target} -->'
    end_marker   = f'<!-- END skill:{skill_folder}:{target} -->'

    try:
        existing = open(target_file, encoding='utf-8', errors='replace').read()
    except Exception:
        existing = ''

    if begin_marker in existing:
        # Dangling pointer: BEGIN present but its body is only a pointer whose
        # REF zone is missing. Replace the pointer body with the fresh payload
        # so the end-of-roll sweep re-pointerizes it WITH a REF zone. A healthy
        # pointer (zone present) or full-text block keeps the skip.
        _blk = existing[existing.index(begin_marker):existing.index(end_marker)+len(end_marker)] if end_marker in existing else ''
        _refname = {'agents':'AGENTS.md','tools':'TOOLS.md','memory':'MEMORY.md','soul':'SOUL.md'}.get(target,'')
        _refpath = os.path.join(master_files_dir, 'bootstrap-references', _refname) if (master_files_dir and _refname) else ''
        _zone = ('<!-- BEGIN REF skill:%s:%s -->' % (skill_folder, target))
        if '**Full text:**' in _blk and (not _refpath or not os.path.isfile(_refpath) or _zone not in open(_refpath, encoding='utf-8', errors='replace').read()):
            print(f'[CORE_UPDATES] dangling pointer for skill:{skill_folder}:{target} — expanding in place', file=sys.stderr)
            _newblk = begin_marker + '\n' + block + '\n' + end_marker
            _i0 = existing.index(begin_marker); _i1 = existing.index(end_marker)+len(end_marker)
            try:
                with open(target_file, 'w', encoding='utf-8') as fh:
                    fh.write(existing[:_i0] + _newblk + existing[_i1:])
                merged_count += 1
            except OSError as _e:
                _oc_write_failed(target_file, _e)
        continue

    # SELF-HEAL an orphan END (END present, BEGIN absent).
    #
    # The idempotency guard above only looks for the BEGIN marker, so a block
    # whose BEGIN was lost — an interrupted write, an external edit, a
    # summariser — becomes invisible to it: the END is never detected, never
    # repaired, and stays orphaned forever. Measured 2026-07-31: three of four
    # sampled fleet boxes carried the SAME orphan
    # (`16-summarize-youtube:agents  BEGIN=0 END=1`).
    #
    # Consequences: every BEGIN/END pair-balance check on that box fails, and
    # scripts/dedup-agents-md.py deliberately refuses to worsen wiring, so the
    # box's duplicate blocks never get cleaned either. One orphan line blocks
    # the whole self-heal path.
    #
    # Narrowly scoped on purpose: only the end_marker for THIS skill_folder and
    # THIS target, and only when its BEGIN is genuinely absent. A matched pair is
    # never touched. Failure here is non-fatal — we fall through and append a
    # clean pair regardless, because a duplicate marker is recoverable while a
    # crashed updater is not.
    if end_marker in existing:
        try:
            repaired = existing.replace(end_marker + '\n', '').replace(end_marker, '')
            with open(target_file, 'w', encoding='utf-8') as fh:
                fh.write(repaired)
            print(
                f'[CORE_UPDATES] repaired orphan END marker (no matching BEGIN) '
                f'for skill:{skill_folder}:{target} in {os.path.basename(target_file)}',
                file=sys.stderr,
            )
        except Exception as exc:
            print(
                f'[CORE_UPDATES] WARN: could not repair orphan END for '
                f'skill:{skill_folder}:{target} ({exc}) — appending a fresh pair anyway',
                file=sys.stderr,
            )

    # Append wrapped block. GUARDED: an unwritable target is a one-line
    # PERMISSION BLOCK, never a traceback. See _oc_write_failed above.
    try:
        with open(target_file, 'a', encoding='utf-8') as fh:
            fh.write(f'\n\n{begin_marker}\n')
            fh.write(block)
            fh.write(f'\n{end_marker}\n')
    except OSError as exc:
        _oc_write_failed(target_file, exc)

    merged_count += 1

# ---------------------------------------------------------------------------
# WARN on zero-section skills (possible format regression, but not an error)
# ---------------------------------------------------------------------------
mergeable_sections = [(m, t, d) for (m, t, d) in real_sections if d != 'skip']
if not mergeable_sections:
    print(f'[CORE_UPDATES] WARN: {skill_folder} produced no mergeable section', file=sys.stderr)

# ---------------------------------------------------------------------------
# SENTINEL: always stamp to AGENTS.md so install.sh VERIFICATION GATE passes.
# This is unconditional — even for genuine no-op skills (all-skip sections).
# ---------------------------------------------------------------------------
try:
    existing = open(agents_f, encoding='utf-8', errors='replace').read()
except Exception:
    existing = ''
if sentinel not in existing:
    # GUARDED for the same reason as the append above: this stamp lands on
    # AGENTS.md, which is exactly the file that was found root-owned.
    try:
        with open(agents_f, 'a', encoding='utf-8') as fh:
            fh.write('\n' + sentinel + '\n')
    except OSError as exc:
        _oc_write_failed(agents_f, exc)

# <<< CORE-UPDATES-PY-END
PYEOF
    # v14.3.15 dual-write: stamp sentinel to the 2026.x agent dir AGENTS.md too.
    # On VPS boxes that have a legacy $HOME/clawd/ (or /data/clawd/), the Python
    # block above writes to WIRE_WORKSPACE_DIR/AGENTS.md.  If the running agent
    # reads from $HOME/.openclaw/agents/<name>/AGENTS.md instead, the gate sees
    # core-sentinel-missing.  Writing to BOTH paths is safe (idempotent grep check
    # guards against duplicates) and ensures the sentinel is visible regardless of
    # which read-path the agent uses.
    if [ -n "$WIRE_AGENT_DIR" ] && \
       [ "$WIRE_AGENT_DIR/AGENTS.md" != "$AGENTS_FILE" ]; then
      touch "$WIRE_AGENT_DIR/AGENTS.md" 2>/dev/null || true
      if ! grep -qF "$SENTINEL" "$WIRE_AGENT_DIR/AGENTS.md" 2>/dev/null; then
        printf '\n%s\n' "$SENTINEL" >> "$WIRE_AGENT_DIR/AGENTS.md" 2>/dev/null || true
      fi
    fi
    echo "    Wired CORE_UPDATES.md: $SKILL_FOLDER"
  }

  # ---- Helper: install OS prereqs for a skill (idempotent) ----
  wire_prereqs() {
    local SKILL_FOLDER="$1"
    # Skills 25/26/27/28 need ffmpeg + imagemagick; 16 needs nothing extra.
    # We detect by folder prefix; adding explicit cases is safer than parsing INSTALL.md.
    local NEED_FFMPEG=0
    local NEED_IMAGEMAGICK=0
    case "$SKILL_FOLDER" in
      25-video-creator|26-caption-creator|27-video-editor|28-cinematic-forge)
        NEED_FFMPEG=1; NEED_IMAGEMAGICK=1 ;;
    esac

    [ "$NEED_FFMPEG" -eq 0 ] && [ "$NEED_IMAGEMAGICK" -eq 0 ] && return 0
    [ -z "$BREW_CMD" ] && { echo "    (brew not found -- skipping prereqs for $SKILL_FOLDER)"; return 0; }

    if [ "$NEED_FFMPEG" -eq 1 ]; then
      if command -v ffmpeg >/dev/null 2>&1; then
        echo "    ffmpeg: already installed"
      else
        echo "    Installing ffmpeg via brew..."
        "$BREW_CMD" install ffmpeg >> "$LOG_FILE" 2>&1 && echo "    ffmpeg: installed" || echo "    ffmpeg: install failed (see $LOG_FILE)"
      fi
    fi

    if [ "$NEED_IMAGEMAGICK" -eq 1 ]; then
      if command -v convert >/dev/null 2>&1 || command -v magick >/dev/null 2>&1; then
        echo "    imagemagick: already installed"
      else
        echo "    Installing imagemagick via brew..."
        "$BREW_CMD" install imagemagick >> "$LOG_FILE" 2>&1 && echo "    imagemagick: installed" || echo "    imagemagick: install failed (see $LOG_FILE)"
      fi
    fi
  }


  # ---- Main wiring loop ----
  echo ""
  echo "  Wiring installed skills (CORE_UPDATES, prereqs, MCP registration)..."
  WIRED_COUNT=0
  SKIPPED_WIRED_COUNT=0

  for SKILL_DIR in "$SKILLS_DIR"/[0-9]*/; do
    [ -d "$SKILL_DIR" ] || continue
    SKILL_NAME=$(basename "$SKILL_DIR")
    case "$SKILL_NAME" in *ARCHIVED*) continue ;; esac
    # The client's own skill (not shipped by this repo): never wired, never stamped.
    oc_skill_is_client_made "$SKILL_NAME" && continue

    # Per-box model-map RE-RESOLVE -- NOT sentinel-gated (runs BEFORE the wired-sentinel
    # short-circuit below). The anthology-engine's tier map (skill-dir model-map.json,
    # preflight.sh's default output) is resolved from the CLIENT's OWN configured models;
    # if a client changes their models
    # between update passes, the .wired-<version> sentinel would otherwise skip install.sh
    # and leave a STALE map -- which then fails closed deep at S9 (UnresolvedMapError) or
    # trips judge-independence. Re-resolve every pass (idempotent; fail is non-fatal here,
    # the engine's own GATE 1b RESOLVE-then-check is the fail-closed gate at run time).
    if [ -f "$SKILL_DIR/preflight.sh" ] && [ -f "$SKILL_DIR/config/model-map.template.json" ]; then
      echo "    Re-resolving model-map (preflight.sh) for $SKILL_NAME (not sentinel-gated)..."
      if bash "$SKILL_DIR/preflight.sh" >> "$LOG_FILE" 2>&1; then
        echo "    Model-map re-resolved: $SKILL_NAME"
      else
        echo "    Model-map re-resolve FAILED CLOSED for $SKILL_NAME (client has no resolvable/independent model; see $LOG_FILE) -- engine GATE 1b will refuse at run time until fixed"
      fi
    fi

    # GHL MCP (skill 36) -- NOT sentinel-gated, for the same reason the model-map
    # re-resolve above is not (R14).
    #
    # This used to be Step 4 INSIDE the sentinel-gated section below, so it ran
    # exactly once per ONBOARDING_VERSION bump -- which made the release note's
    # "weekly updates actually maintain the server" untrue between bumps. The
    # server is a live third-party process on :8765: it drifts, dies, goes deaf,
    # and (until this release) came back bound to 0.0.0.0 after any rebuild.
    # Repairing it is exactly the kind of convergence that must happen on EVERY
    # pass, not once per version.
    #
    # Concretely, sentinel-gating it would mean the D6 loopback-bind fix reached
    # a box only when the version number happened to change -- the same
    # "shipped but never delivered" failure this release exists to end.
    #
    # Safe to run every pass: wire_ghl_mcp is idempotent (it de-registers a legacy
    # mcp.servers entry and backgrounds ghl-mcp-autostart.sh, which fast-paths to
    # a no-op when the server is already healthy, pinned and answering JSON-RPC).
    wire_ghl_mcp "$SKILL_NAME"

    # DEFECT FIX: the Skill 38 AGENTS.md pointer-stanza rewriter
    # (05-update-agents-md.sh -- the source of the ~24k-char AGENTS.md size
    # win) was invoked NOWHERE in the automated pipeline: not by wiring, not
    # by wire_core_updates(), not by obs_verify_skill. It was documented only
    # as a MANUAL INSTALL.md step-5. Evidence it had not run in months: one
    # box's newest AGENTS.md.bak-skill38-* was ~7 version bumps stale while
    # every sibling skill wrote fresh backups on every roll. Wired here, NOT
    # sentinel-gated -- same reasoning as wire_ghl_mcp just above: the script
    # is idempotent/self-healing by design (a true no-op when the live file
    # already carries the current stanzas, per its own header) and its
    # "staged descent" design for a box running a core-file watcher NEEDS
    # MULTIPLE passes to converge past the watcher's shrink-floor -- gating
    # this to once-per-version-bump would break that convergence on any
    # watched box, the same "shipped but never delivered" failure class this
    # release exists to end.
    if [ "$SKILL_NAME" = "38-conversational-ai-system" ] \
       && [ -x "$SKILL_DIR/scripts/05-update-agents-md.sh" ]; then
      if AGENTS_MD="$WIRE_WORKSPACE_DIR/AGENTS.md" bash "$SKILL_DIR/scripts/05-update-agents-md.sh" >>"$LOG_FILE" 2>&1; then
        echo "    ✓ AGENTS.md pointer stanzas verified/refreshed (05-update-agents-md.sh)"
      else
        echo "    ⚠ 05-update-agents-md.sh reported an error for $SKILL_NAME (see $LOG_FILE) -- continuing"
      fi
    fi

    # RR-028: ENROLLMENT/CRON RECONCILIATION IS NOT VERSION-GATED.
    #
    # `wire.sh` (Skill 65) is the ONLY thing that registers the Rescue Rangers
    # receiver poll, and it used to run only through the `.wired-<version>`
    # sentinel gate below. That made enrollment reconciliation a function of
    # the SOFTWARE version: a box already wired at the current version never
    # re-ran it, so a cron an operator removed (or one that a failed gateway
    # call never created) stayed missing until the next version bump -- and a
    # box whose files were current reported a "successful roll" over a receiver
    # that was not scheduled at all. SPEC RR-028 requires reconciliation to be
    # INDEPENDENT of the software version, so the reconciler runs on every pass
    # for this one skill.
    #
    # Safe every pass by construction: wire.sh re-reads the enrollment store
    # with the shared parser (no sourcing, no export), and when the box is not
    # enrolled it exits before touching the gateway. When it is enrolled it
    # reconciles the DURABLE cron state -- duplicates collapsed, command,
    # schedule, enabled and delivery flags compared and READ BACK -- which is
    # idempotent by design. Its exit code is the INSTALLER's claim (files
    # installed); the readiness state is printed and is a separate claim that
    # still requires a safe test claim receipt (65-rescue-receiver/
    # rr-readiness.sh --probe), so a green roll can never be read as "receiver
    # ready" again.
    if [ "$SKILL_NAME" = "65-rescue-receiver" ] && [ -x "$SKILL_DIR/wire.sh" ]; then
      if bash "$SKILL_DIR/wire.sh" --idempotent --reconcile-only >>"$LOG_FILE" 2>&1; then
        echo "    ✓ enrollment/cron reconciliation ran (RR-028, version-independent -- see readiness line in log)"
      else
        echo "    ⚠ enrollment/cron reconciliation reported a wiring failure for $SKILL_NAME (see $LOG_FILE) -- next pass retries it"
      fi
    fi

    # DSR-101: Drama Studio enrollment + the 2-minute pickup timer (skill 75).
    #
    # shared-bridge/studio_bridge.py refuses BOTH `link` and `poll` until the
    # box holds a machine key ("no machine key; run enroll first"), and the only
    # thing that creates that key is `studio_bridge.py enroll` with
    # DS_ENROLLMENT_SECRET in env. Nothing in the install path called it, so a
    # client's personal studio link could never resolve on this box.
    #
    # NOT sentinel-gated, for the same reason as the RR-028 block above: what is
    # being reconciled is BOX STATE (a key file, a loaded timer), not software
    # files. Gating it to once-per-version-bump would mean a box whose cron an
    # operator removed, or whose enroll failed while the studio was down, stayed
    # dead until the next version number -- the "shipped but never delivered"
    # failure class. Both legs are idempotent by construction (an existing
    # machine key short-circuits enroll; `--register` answers 0 when the timer
    # is already installed), so running them on every pass is safe.
    #
    # Fail-soft by design: no DS_ENROLLMENT_SECRET skips enrollment (exit 0,
    # one line, box untouched) and a `--register` refusal (exit 2) only warns.
    # A client box must never fail to update because the operator has not
    # injected a studio secret.
    if [ -d "$SKILL_DIR/shared-bridge" ]; then
      echo "    Drama Studio: enrolling this box + registering the 2-minute pickup timer (skill 75, idempotent)..."
      _dsr_rc=0
      bash "$SKILL_DIR/shared-bridge/enroll-on-install.sh" 2>&1 | tee -a "$LOG_FILE" || _dsr_rc=$?
      if [ "$_dsr_rc" -ne 0 ]; then
        # The helper is fail-soft and exits 0 on every documented path, so a
        # non-zero means the helper itself broke, not that the studio said no.
        echo "    ⚠ drama-studio enrollment step could not run (rc=$_dsr_rc; see $LOG_FILE) -- next pass retries it"
      fi

      # Timer platform, auto-detected the way the timer's own contract names it:
      # mac, or the two Docker flavours by their persistent home (Hostinger
      # /data, Contabo /home/node). Anything else is reported, never guessed.
      _dsr_platform=""
      case "$(uname -s 2>/dev/null)" in
        Darwin) _dsr_platform="mac" ;;
        Linux)
          case "${HOME:-}" in
            /data)      _dsr_platform="hostinger" ;;
            /home/node) _dsr_platform="contabo" ;;
            *)
              if [ -d "/data" ]; then
                _dsr_platform="hostinger"
              elif [ -d "/home/node" ]; then
                _dsr_platform="contabo"
              fi
              ;;
          esac
          ;;
      esac

      if [ -z "$_dsr_platform" ]; then
        echo "    ⚠ Drama Studio pickup timer: platform not determined (mac / hostinger / contabo) -- timer NOT registered; re-run on a box the timer contract recognises"
      else
        _dsr_timer_rc=0
        bash "$SKILL_DIR/timer-artifacts/install-timer.sh" --platform "$_dsr_platform" --register 2>&1 | tee -a "$LOG_FILE" || _dsr_timer_rc=$?
        if [ "$_dsr_timer_rc" -eq 0 ]; then
          echo "    ✓ Drama Studio pickup timer registered ($_dsr_platform, every 120s)"
        else
          # Exit 2 is the documented "this refuses to register" answer. It is a
          # warning, never a failure: the operator registers the timer by hand
          # (timer-artifacts/README.md) and the roll continues normally.
          echo "    ⚠ install-timer.sh --register refused for $_dsr_platform (rc=$_dsr_timer_rc) -- timer NOT registered; register it by hand per timer-artifacts/README.md. Roll continues."
        fi
      fi
      unset _dsr_platform _dsr_timer_rc _dsr_rc
    fi

    # Per-skill idempotency sentinel
    WIRED_SENTINEL="$SKILL_DIR/.wired-${ONBOARDING_VERSION}"
    if [ -f "$WIRED_SENTINEL" ]; then
      SKIPPED_WIRED_COUNT=$((SKIPPED_WIRED_COUNT + 1))
      continue
    fi

    # M6 (canary-r6 duration): SENTINEL CARRY-FORWARD. The sentinel is keyed
    # to ONBOARDING_VERSION, so every version bump re-ran every skill's
    # installer (bounded 900s each) even when the skill's bytes were proven
    # identical to source this pass and an older-version sentinel shows its
    # installer already succeeded on this box. Re-running an idempotent
    # installer over byte-identical files changes nothing; the only output
    # that matters is the sentinel itself. So: proven-unchanged content +
    # any prior .wired-* sentinel + not a prereq-brew skill (25-28, whose
    # wire_prereqs must still probe for ffmpeg/imagemagick on every version)
    # stamps the current sentinel and skips the installer/core/prereq steps
    # below, exactly like the same-version sentinel skip above. Every
    # deliberately not-sentinel-gated step (model-map re-resolve, GHL MCP,
    # skill 38 stanzas, 65 reconcile, 75 enroll) runs ABOVE this gate and is
    # unaffected. A skill with no prior sentinel, unproven content, or a
    # failed/skipped copy runs its installer exactly as before.
    case "$SKILL_NAME" in
      25-*|26-*|27-*|28-*) ;;
      *)
        if [ "${_RC_UNCHANGED_READY:-0}" = "1" ]; then
          case "${_RC_UNCHANGED_SKILLS:- }" in
            *" $SKILL_NAME "*)
              _oc_old_wired=0
              for _oc_wf in "$SKILL_DIR"/.wired-*; do
                [ -f "$_oc_wf" ] && _oc_old_wired=1
              done
              if [ "$_oc_old_wired" = "1" ]; then
                touch "$WIRED_SENTINEL" 2>/dev/null || true
                command -v obs_set_status >/dev/null 2>&1 && obs_set_status "$SKILL_NAME" "wired"
                WIRED_COUNT=$((WIRED_COUNT + 1))
                echo "    Carried wired sentinel: $SKILL_NAME (content byte-identical to source, wired at a prior version -- installer not re-run)"
                continue
              fi
              ;;
          esac
        fi
        ;;
    esac

    # Step 1: Run the skill's own executable installer if present
    # Priority: wire.sh > install.sh > scripts/install.sh > scripts/install-*.sh
    #           > setup-*.sh (first match).
    # The scripts/install-*.sh glob is what discovers a skill whose installer
    # is named for its job rather than plain install.sh (skill 15 ships
    # scripts/install-remote-rescue.sh, which no other candidate matched).
    SKILL_INSTALLER=""
    # Reset per skill -- gates the sentinel write below. A failed installer
    # must NOT be sentinel-gated (that was the defect that made a failed
    # cron registration permanent -- see the note at the sentinel write for
    # the full story).
    _INSTALLER_FAILED=0
    # Skill 06 ships FOUR maintenance-cron installers under scripts/. The
    # first-match loop below stopped at the alphabetically-first one
    # (install-github-archive-reconcile-cron.sh), so the inventory,
    # routing-drift and selector-drift jobs were never registered on any box.
    # Its aggregate installer names all four explicitly and then reports which
    # jobs are registered; it goes first so the glob below cannot shadow it.
    # NO FALLBACK for skill 06: if the aggregate is missing or not executable,
    # the first-match loop would silently install ONE of the four jobs again —
    # the exact defect this fixes, with "Installer OK" printed on top. Refuse
    # loudly and leave the skill retryable instead.
    if [ "$SKILL_NAME" = "06-ghl-install-pages" ]; then
      if [ -x "$SKILL_DIR/scripts/install-skill6-maintenance-crons.sh" ]; then
        SKILL_INSTALLER="$SKILL_DIR/scripts/install-skill6-maintenance-crons.sh"
      else
        echo "    Installer FAILED for $SKILL_NAME: scripts/install-skill6-maintenance-crons.sh missing or not executable -- refusing the first-match fallback (it installs only 1 of the 4 maintenance jobs); .wired sentinel withheld, will retry next roll"
        _INSTALLER_FAILED=1
      fi
    fi
    if [ -z "$SKILL_INSTALLER" ] && [ "$SKILL_NAME" != "06-ghl-install-pages" ]; then
      for _candidate in "$SKILL_DIR/wire.sh" "$SKILL_DIR/install.sh" "$SKILL_DIR/scripts/install.sh" "$SKILL_DIR"/scripts/install-*.sh; do
        if [ -x "$_candidate" ]; then
          SKILL_INSTALLER="$_candidate"
          break
        fi
      done
    fi
    # Also check for setup-*.sh pattern (skill 06 excluded — see above: its
    # only installer is the aggregate, and any fallback hides its absence)
    if [ -z "$SKILL_INSTALLER" ] && [ "$SKILL_NAME" != "06-ghl-install-pages" ]; then
      for _candidate in "$SKILL_DIR"/setup-*.sh "$SKILL_DIR"/scripts/setup-*.sh; do
        if [ -x "$_candidate" ]; then
          SKILL_INSTALLER="$_candidate"
          break
        fi
      done
    fi

    if [ -n "$SKILL_INSTALLER" ]; then
      echo "    Running installer: $(basename "$SKILL_INSTALLER") for $SKILL_NAME..."
      _installer_rc=0
      if [ "$SKILL_NAME" = "76-local-embedder" ] && command -v perl >/dev/null 2>&1; then
        # Skill 76 downloads Ollama, pulls a model and re-indexes agents. Its
        # own steps are each time-bounded; this outer perl alarm (bash 3.2
        # safe, no GNU timeout on macOS) guarantees the roll can never hang on
        # it. On expiry the sentinel is withheld and the next roll resumes.
        perl -e 'alarm shift; exec @ARGV or exit 127' "${LOCAL_EMBEDDER_ROLL_TIMEOUT:-7200}" \
          bash "$SKILL_INSTALLER" --idempotent >> "$LOG_FILE" 2>&1 || _installer_rc=$?
      else
        # BOUNDED (BOUNDED-CHILD-V1): the general per-skill installer used to be
        # unbounded and is the biggest per-pass time sink in the roll. Skill 76
        # keeps its own perl alarm above (it legitimately runs for hours).
        _inst_secs="$(oc_bounded_seconds "${OPENCLAW_INSTALLER_TIMEOUT_SECONDS:-900}" 900)"
        _inst_out="$(mktemp "${TMPDIR:-/tmp}/oc-installer-out.XXXXXX" 2>/dev/null || echo /dev/null)"
        oc_bounded_run "$_inst_secs" installer bash "$SKILL_INSTALLER" --idempotent >"$_inst_out" 2>&1 || _installer_rc=$?
        cat "$_inst_out" >> "$LOG_FILE" 2>/dev/null || true
        # E6: a FAILED line always carries its cause (last lines of the installer's own output).
        if [ "$_installer_rc" != "0" ] && [ "$_installer_rc" != "124" ] && [ "$_inst_out" != "/dev/null" ]; then
          echo "    Installer cause (last 12 lines of $SKILL_NAME installer output):"
          tail -n 12 "$_inst_out" 2>/dev/null | sed 's/^/        | /'
        fi
        [ "$_inst_out" = "/dev/null" ] || rm -f "$_inst_out"
      fi
      if [ "$_installer_rc" = "0" ]; then
        echo "    Installer OK: $SKILL_NAME"
        # the client has since supplied the input: drop the stale marker
        rm -f "$SKILL_DIR/.needs-client-input" 2>/dev/null || true
      elif [ "$_installer_rc" = "78" ]; then
        # EX_CONFIG: the installer ran to the end and reports that the ONLY thing
        # missing is something the CLIENT must supply (a key, an account, a
        # sign-in). That is not a broken install, so it must not withhold the
        # sentinel: a withheld sentinel makes every roll's content recheck report
        # wired-sentinels-incomplete and fall through to a full content sync (rm -rf
        # plus cp -r of every skill) for a problem no re-install can ever fix.
        # Say so plainly, keep the cause on disk, and wire the skill.
        echo "    Installer needs CLIENT INPUT for $SKILL_NAME (rc=78) -- nothing is broken; the client must supply what the lines above name. Recorded as waiting on the client, .wired sentinel written, NOT retried as a failure"
        # .needs-client-input is excluded from the content digest (scripts/skill-content-hash.sh), so it cannot fail the A3 gate
        { date -u +%Y-%m-%dT%H:%M:%SZ; echo "$SKILL_NAME installer rc=78: waiting on client-supplied input (see the roll log)"; } > "$SKILL_DIR/.needs-client-input" 2>/dev/null || true
      elif [ "$_installer_rc" = "124" ]; then
        _INSTALLER_FAILED=1
        echo "    Installer TIMED OUT for $SKILL_NAME after ${_inst_secs:-?}s (rc=124) -- child and descendants killed, files kept, recorded UNVERIFIED, .wired sentinel withheld, will retry next roll"
      else
        _INSTALLER_FAILED=1
        echo "    Installer FAILED for $SKILL_NAME (rc=$_installer_rc; see $LOG_FILE) -- .wired sentinel withheld, will retry next roll"
      fi
    fi

    # Step 2: Idempotently merge CORE_UPDATES.md into workspace files
    wire_core_updates "$SKILL_NAME"

    # Step 3: Install OS prereqs (ffmpeg/imagemagick for video skills)
    wire_prereqs "$SKILL_NAME"

    # Step 4: (GHL MCP wiring moved ABOVE the sentinel -- see the note there.)

    # Step 5 (v12.0.0): Per-skill prerequisite check -- NOT sentinel-gated.
    # Runs on every wiring pass so a prereq satisfied between runs clears on
    # the next update. Exit 2 = installed-with-missing-prereqs (note + continue).
    # Exit 3 = malformed PREREQS.json (warn + continue). Read-only; self-records.
    PREREQ_CHECKER_UPDATE="$SKILLS_DIR/shared-utils/check-skill-prereqs.sh"
    if [[ -x "$PREREQ_CHECKER_UPDATE" && -f "$SKILL_DIR/PREREQS.json" ]]; then
      PREREQ_RC_UPDATE=0
      bash "$PREREQ_CHECKER_UPDATE" "$SKILL_DIR" || PREREQ_RC_UPDATE=$?
      if [[ $PREREQ_RC_UPDATE -eq 2 ]]; then
        echo "    [prereq] $SKILL_NAME: installed with missing prerequisites"
      elif [[ $PREREQ_RC_UPDATE -eq 3 ]]; then
        echo "    [prereq] $SKILL_NAME: WARN malformed PREREQS.json (skipped)"
      fi
    fi

    # Mark skill as wired for this version -- UNLESS its own installer
    # failed. This is the fix for tonight's false alarm: the sentinel used to
    # be written unconditionally, so a failed `wire.sh` (e.g. the Rescue
    # Rangers cron registration silently swallowing a gateway error) still
    # got sentinel-gated and every later roll skipped the skill entirely --
    # permanently reporting a wired/successful roll while nothing was ever
    # scheduled. A failed installer must remain retryable on the next roll,
    # so withhold the sentinel (and the "wired" status/count) when it failed.
    if [ "$_INSTALLER_FAILED" = "1" ]; then
      echo "    NOT marking $SKILL_NAME wired for $ONBOARDING_VERSION -- installer failed this pass, next roll will retry it"
      command -v obs_set_status >/dev/null 2>&1 && obs_set_status "$SKILL_NAME" "pending"
    else
      touch "$WIRED_SENTINEL" 2>/dev/null || true
      # FIX 1: state transition -- installer + CORE_UPDATES merge ran = WIRED
      # (still NOT "installed" until the verification gate passes below).
      command -v obs_set_status >/dev/null 2>&1 && obs_set_status "$SKILL_NAME" "wired"
      WIRED_COUNT=$((WIRED_COUNT + 1))
    fi
  done

  echo "  Wiring complete: $WIRED_COUNT skill(s) wired, $SKIPPED_WIRED_COUNT already wired (idempotent skip)"

  # ----------------------------------------------------------
  # v16.2.6: DEFENSIVE tool-drift report (installed CLIs vs skill source).
  # Some skills install a standalone CLI by copying their engine into
  # ~/.openclaw/tools/<tool>/ and `pip install -e` on the copy (e.g. caf, skill
  # 44). The routine sync updates skill SOURCE files but the installed binary can
  # still drift. scripts/tool-drift-check.sh reads each tool's .installed-from
  # stamp, compares it to skill-version.txt, and capability-probes the binary.
  # This is REPORT-ONLY and MUST NOT change the update's exit status: it runs
  # only when the script is present + executable, and any non-zero verdict is
  # swallowed (`|| true`) so a stale/missing tool never fails the update here —
  # it is surfaced loudly for an operator/agent rebuild instead.
  TOOL_DRIFT_CHECK="$ONBOARDING_DIR/scripts/tool-drift-check.sh"
  if [ -x "$TOOL_DRIFT_CHECK" ]; then
    TOOL_DRIFT_JSON="${LOG_FILE%.log}-tool-drift.json"
    echo ""
    echo "  Checking installed CLI tools for drift vs skill source (report-only)..."
    if bash "$TOOL_DRIFT_CHECK" --json-only > "$TOOL_DRIFT_JSON" 2>>"$LOG_FILE"; then
      echo "  tool-drift: all installed CLIs in sync with source."
    else
      echo "  tool-drift: STALE/UNPROVEN TOOLING DETECTED -- see $TOOL_DRIFT_JSON"
      echo "  (rebuild commands are printed in that JSON; rebuild is opt-in, never auto-run here)"
    fi || true
  fi

  # ----------------------------------------------------------
  # Harden Google Workspace (gws) credential resilience on the ROLL path too.
  # ----------------------------------------------------------
  # Same guard install.sh Step 8c runs, so an updated box also gets: the file
  # keyring backend forced for every shell (append-only ~/.zshenv etc.), the
  # gws-as PATH wrapper, and an off-box encrypted snapshot of the default gws
  # credential store. This closes the v16.1.x self-wipe class on every box that
  # only ever takes the update path. Idempotent + additive + box-user; best-effort
  # so it can never change the update's exit status.
  HARDEN_GWS="$ONBOARDING_DIR/scripts/harden-gws-credential-resilience.sh"
  [ -f "$HARDEN_GWS" ] || HARDEN_GWS="$OC_CONFIG/scripts/harden-gws-credential-resilience.sh"
  if [ -f "$HARDEN_GWS" ]; then
    echo ""
    echo "  Hardening gws credential resilience (file keyring backend + gws-as wrapper + off-box backup)..."
    if OC_CONFIG="${OC_CONFIG:-}" bash "$HARDEN_GWS" >> "$LOG_FILE" 2>&1; then
      echo "  harden-gws-credential-resilience.sh: OK"
    else
      echo "  harden-gws-credential-resilience.sh: completed with warnings (see $LOG_FILE)"
    fi || true
  else
    echo "  (harden-gws-credential-resilience.sh not found -- skipping gws hardening; older bundle)"
  fi

  # ----------------------------------------------------------
  # v10.15.42: Run migrate-existing-workforce.sh so copied skills
  # actually install into the client's live department tree.
  # This script is idempotent and additive -- it never deletes or
  # overwrites existing departments, only fills gaps.
  #
  # v16.0.2: migrate-existing-workforce.sh Step 2b now MATERIALIZES missing
  # canonical floor roles/SOPs via floor-fill-driver.py (fed by
  # make-gap-from-staleness.py). Before v16.0.2 the update path DETECTED the
  # missing v16 floor roles (devils-advocate/healer per dept, video/graphics/
  # presentations expansions) but never FILLED them, leaving every v16-updated
  # box with an incomplete floor. Running migrate here closes that on the update
  # path (the same floor-fill backstop runs on the install path -- see
  # install.sh step 6b). Idempotent, skip-existing, no-clobber, box-user.
  # ----------------------------------------------------------
  MIGRATE_SCRIPT="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/migrate-existing-workforce.sh"
  if [ -x "$MIGRATE_SCRIPT" ]; then
    echo ""
    echo "  Running workforce migration (installs copied skills into department tree)..."
    if bash "$MIGRATE_SCRIPT" "$(hostname)" --apply >> "$LOG_FILE" 2>&1; then
      echo "  migrate-existing-workforce.sh: OK"
    else
      echo "  migrate-existing-workforce.sh: completed with warnings (see $LOG_FILE)"
      # v20.0.10: migrate-existing-workforce.sh is WORKFORCE floor-fill -- its
      # exit code is its Step-5 qc-completeness WORKFORCE verdict (rc 2 = a dept
      # below the 95% floor; rc 3 = a dept at zero materialization / no workforce
      # built yet for an interview-incomplete client). Those are WORKFORCE-
      # provisioning states, NOT skills-content problems: the A3 content-gate, the
      # U6b persona-content re-assertion, and the refresh-stale-roles IN-SCOPE
      # content-refresh check are what protect the content stamp. A half-built
      # workforce must NOT withhold the skills-version stamp (the box IS on current
      # content) -- it is surfaced as an advisory and driven to completion by the
      # POST-stamp qc-completeness run + the onboarding-resume cron. So route it to
      # the workforce latch, decoupled from the content stamp (was _D2_REFRESH_STATUS,
      # which conflated workforce floor-fill with in-scope content refresh).
      _D2_MIGRATE_STATUS="fail"
    fi
  else
    echo "  (migrate-existing-workforce.sh not found or not executable -- skipping)"
  fi

  # ----------------------------------------------------------
  # v12.27.0: PER-ARTIFACT STALENESS DETECTION (drives the refresh flow).
  # After the new library version lands and the migration filled structural gaps,
  # ask detect-stale-artifacts.py whether THIS client's built roles / depts / SOPs
  # are out of date vs the installed role-library content manifest. The hash is
  # canonical-source based (computed over the library TEMPLATE with {{TOKENS}}
  # intact, NOT rendered client bytes), so this has ZERO per-client false
  # positives: a future edit to ONE role .md flags ONLY clients built from the old
  # content_sha, for ONLY that artifact. rc 10 + the --json item list are the
  # refresh work queue: STALE roles are re-instantiated via the SAME copy+token-fill
  # path migrate-existing-workforce.sh / build-workforce use, MISSING roles are
  # added, build-state.artifactProvenance is rewritten, and the per-file
  # workforce-provenance marker is re-stamped — returning the client to CURRENT.
  # READ-ONLY here (report + queue); the re-instantiation reuses the existing
  # additive migration path so this never deletes or overwrites client edits.
  # ----------------------------------------------------------
  DETECT_SCRIPT="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/detect-stale-artifacts.py"
  DETECT_MANIFEST="$SKILLS_DIR/23-ai-workforce-blueprint/templates/role-library/_index.json"
  if [ "$OPENCLAW_PLATFORM" = "vps" ]; then
    OC_WORKSPACE="/data/.openclaw/workspace"
  else
    OC_WORKSPACE="$HOME/.openclaw/workspace"
  fi
  if [ -f "$DETECT_SCRIPT" ] && [ -f "$DETECT_MANIFEST" ] && \
     { [ -d "$OC_WORKSPACE/departments" ] || [ -f "$OC_WORKSPACE/.workforce-build-state.json" ]; } && \
     command -v python3 >/dev/null 2>&1; then
    echo ""
    echo "  Detecting per-artifact staleness (role / dept / SOP) vs new library content manifest..."
    if DETECT_OUT="$(python3 "$DETECT_SCRIPT" --workspace "$OC_WORKSPACE" --manifest "$DETECT_MANIFEST" --json 2>>"$LOG_FILE")"; then DETECT_RC=0; else DETECT_RC=$?; fi
    if [ -n "$DETECT_OUT" ]; then
      # Persist the refresh work queue so the orchestrator / a follow-up
      # re-instantiation pass can consume it (and for audit).
      QUEUE_FILE="$OC_WORKSPACE/.artifact-refresh-queue.json"
      printf '%s' "$DETECT_OUT" > "$QUEUE_FILE" 2>/dev/null || true
      printf '%s' "$DETECT_OUT" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
s = d.get('summary', {})
act = s.get('stale',0)+s.get('missing',0)+s.get('orphan',0)+s.get('untracked',0)
print(f\"  artifact staleness: CURRENT={s.get('current',0)} STALE={s.get('stale',0)} \"
      f\"MISSING={s.get('missing',0)} ORPHAN={s.get('orphan',0)} UNTRACKED={s.get('untracked',0)}\")
if act:
    print(f'  -> {act} artifact(s) queued for refresh (.artifact-refresh-queue.json); '
          'STALE/MISSING re-instantiate via the additive library-fill path')
else:
    print('  -> all artifacts CURRENT (nothing to refresh)')
" 2>/dev/null || true
      if [ "$DETECT_RC" -eq 10 ]; then
        echo "  (refresh queue written: $QUEUE_FILE)"
      fi
    else
      echo "  (detect-stale-artifacts.py produced no output -- skipping; see $LOG_FILE)"
    fi
  else
    echo "  (detect-stale-artifacts.py / manifest / workspace not present -- skipping per-artifact staleness check)"
  fi

  # ----------------------------------------------------------
  # P2-08 step 2: ARTIFACT-REFRESH-QUEUE CONSUMER.
  # The queue write above (.artifact-refresh-queue.json) has had a producer
  # since v12.27.0 but NEVER a consumer for the STALE-role case -- a box kept
  # OLD role docs forever after an upgrade (Presentation spec Section 13.9
  # deploy trap; the v16.0.2 floor-fill-driver.py only ever handled MISSING
  # roles, skip-existing/no-clobber by design, so it never touches a role
  # that already has a folder on disk). refresh-stale-roles.py drains ONLY
  # kind=="role" AND status=="STALE" queue rows: it re-copies the current
  # library content into the EXISTING role's how-to.md via the SAME
  # library_lookup()/try_library_fill() path create_role_workspace() uses for
  # a brand-new role, then re-stamps the provenance marker with the CURRENT
  # content_sha so a future detect-stale-artifacts.py run classifies it
  # CURRENT. It resolves the department directory against what is ACTUALLY on
  # disk (both the bare `departments/<dept>` layout live boxes use and the
  # legacy `-dept` suffixed form) -- assuming one layout was the 2026-07-21
  # defect that made this step repair nothing on every box while reporting
  # success. persona rows and MISSING/ORPHAN/UNTRACKED rows are left in the
  # queue untouched (out of this consumer's scope).
  #
  # A poisoned row (nonexistent role path, corrupt JSON, no library match) is
  # left queued and never ABORTS the drain -- later rows still drain. But it
  # is NOT swallowed: since 2026-07-21 any in-scope row the drain could not
  # complete is a DETECTED gap left UNFILLED, so the consumer exits 3 and the
  # `if PIPE; then` capture below trips _D2_REFRESH_STATUS. That latch feeds
  # the pre-stamp gate, which withholds the completion stamp and exits 1. A
  # repair step that cannot repair must say so loudly. A MISSING consumer
  # tool (older bundle) is still a benign skip -- see the else branch.
  # ----------------------------------------------------------
  REFRESH_CONSUMER="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/refresh-stale-roles.py"
  if [ -f "$REFRESH_CONSUMER" ] && command -v python3 >/dev/null 2>&1; then
    echo ""
    echo "  Draining artifact-refresh-queue (STALE role docs -> fresh library content)..."
    # D4[F]: pipefail-correct capture (set -euo pipefail active at L50) -- the
    # old `cmd | tee ... || echo` swallowed refresh-stale-roles.py's own exit
    # code (0=drain complete/benign, 3=in-scope refresh incomplete,
    # 1=usage-only) because `tee`'s exit status, not python3's, terminated the
    # pipeline. `if PIPE; then` under `set -o pipefail` correctly reflects the
    # FIRST failing command in the pipe.
    if python3 "$REFRESH_CONSUMER" --workspace "$OC_WORKSPACE" --apply 2>&1 | tee -a "$LOG_FILE"; then
      :
    else
      echo "  refresh-stale-roles.py: completed with warnings (see $LOG_FILE)"
      _D2_REFRESH_STATUS="fail"
    fi
  else
    echo "  (refresh-stale-roles.py not found or python3 unavailable -- skipping artifact-refresh-queue drain; older bundle)"
  fi

  # ----------------------------------------------------------
  # FIX-DELIVERY-02: UNCONDITIONAL DEPARTMENT-SCRIPTS MIRROR.
  # The refresh-stale-roles.py drain immediately above -- like every other
  # repair step on this box -- only ever acts on rows detect-stale-artifacts.py
  # put in a queue. detect-stale-artifacts.py's load_current() never emits a
  # "scripts" kind at all (the literal string never appears in the manifest,
  # and there is no code path that could produce one), so a department's
  # canonical scripts/ files (build_deck.py, capacity.py, deliverables.py,
  # self_audit.py, qc_check.py, ...) can NEVER be queued STALE or MISSING --
  # not on a fresh install, and never again afterward. The only other writer,
  # scaffold_department() (create_role_workspaces.py), has exactly one runtime
  # caller (floor-fill-driver.py), gated behind migrate-existing-workforce.sh's
  # `FF_GAP_DEPTS -gt 0` check -- on a HEALTHY steady-state box (no missing
  # roles/sops/depts) that gate is false and floor-fill-driver.py never runs,
  # so not even the depth-1 files this repo already treats as fleet-owned
  # (.py/.sh/.js/.tpl/.sha256/.pdf) ever refresh again after day one.
  #
  # refresh-dept-scripts.py closes both gaps at once: it mirrors every
  # role-library department's scripts/ tree onto the box's materialized
  # department directory UNCONDITIONALLY, every roll, with no gap-map
  # dependency (same unconditional-every-roll shape as refresh-stale-roles.py
  # above), honoring the same ownership policy scaffold_department already
  # enforces (.py/.sh/.js/.tpl/.sha256/.pdf fleet-owned/always-overwrite-when-
  # divergent; .json box-owned/additive/missing-only). Its pass/fail verdict
  # is re-derived from the filesystem AFTER the copy step (sha256 of the
  # library file vs the destination file), never from its own copy-loop
  # counter, so an incomplete or sabotaged copy is caught here exactly like
  # scaffold_department's own post-materialization proof.
  #
  # A poisoned/missing department is a benign SKIP (not this script's job to
  # create one -- that stays floor-fill-driver.py's MISSING-department job).
  # Only a materialized department whose canonical files fail to verify AFTER
  # the copy counts against the completeness contract (rc 3), which trips
  # _D2_DEPTSCRIPTS_STATUS below -- same pipefail-correct `if PIPE; then`
  # capture as the refresh-stale-roles.py block above. A MISSING generator
  # (older bundle) is still a benign skip -- see the else branch.
  # ----------------------------------------------------------
  DEPT_SCRIPTS_REFRESH="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/refresh-dept-scripts.py"
  if [ -f "$DEPT_SCRIPTS_REFRESH" ] && command -v python3 >/dev/null 2>&1; then
    echo ""
    echo "  Mirroring department scripts/ trees (unconditional, every roll)..."
    if python3 "$DEPT_SCRIPTS_REFRESH" --workspace "$OC_WORKSPACE" --apply 2>&1 | tee -a "$LOG_FILE"; then
      :
    else
      echo "  refresh-dept-scripts.py: completed with warnings (see $LOG_FILE)"
      _D2_DEPTSCRIPTS_STATUS="fail"
    fi
  else
    echo "  (refresh-dept-scripts.py not found or python3 unavailable -- skipping dept scripts/ mirror; older bundle)"
  fi

  # ----------------------------------------------------------
  # FAULT-11 / F20: UNCONDITIONAL DEPARTMENT-INTAKE MIRROR.
  # refresh-dept-scripts.py immediately above mirrors scripts/ only -- its own
  # docstring names intake/ as explicitly OUT OF SCOPE ("a separate, undesigned
  # gap"). Proven live 2026-08-20: a materialized Presentations department's
  # intake/deck-intake-questions.json was stuck at v1.5.0/55 questions while the
  # role-library shipped v1.6.0/57 (FAULT-11's two anti-fabrication questions),
  # because NO writer in this repo ever copies intake/ onto a materialized
  # department -- not scaffold_department (no intake/ branch), not
  # detect-stale-artifacts.py (its manifest only tracks role/dept/sop/persona
  # kinds, never intake), not U001/U006 (both write into sops/ and scripts/
  # only). refresh-dept-intake.py closes that gap the same way
  # refresh-dept-scripts.py closed the scripts/ one: unconditional every roll,
  # no gap-map dependency, verdict re-derived from the filesystem AFTER the
  # copy step. Its ownership policy has a THIRD bucket beyond mirror/additive
  # -- see the script's own docstring "PROVENANCE-GATED BANK REFRESH" -- so the
  # two named question-bank JSON files (deck-intake-questions.json,
  # upsell-questions.json) are refreshed (backed up first) rather than left
  # additive-forever, while a genuine post-delivery client edit is preserved,
  # never silently clobbered.
  # ----------------------------------------------------------
  DEPT_INTAKE_REFRESH="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/refresh-dept-intake.py"
  if [ -f "$DEPT_INTAKE_REFRESH" ] && command -v python3 >/dev/null 2>&1; then
    echo ""
    echo "  Mirroring department intake/ trees (unconditional, every roll)..."
    if python3 "$DEPT_INTAKE_REFRESH" --workspace "$OC_WORKSPACE" --apply 2>&1 | tee -a "$LOG_FILE"; then
      :
    else
      echo "  refresh-dept-intake.py: completed with warnings (see $LOG_FILE)"
      _D2_DEPTINTAKE_STATUS="fail"
    fi
  else
    echo "  (refresh-dept-intake.py not found or python3 unavailable -- skipping dept intake/ mirror; older bundle)"
  fi

  # ----------------------------------------------------------
  # F12b: RE-ASSERT THE PRESENTATIONS SCHEDULES, EVERY ROLL.
  # ----------------------------------------------------------
  # The two mirrors above refresh the department's scripts/ and intake/ trees.
  # NOTHING in this file has ever made sure those scripts are actually RUN.
  # Measured on this repo at v25.0.11 with python3 str.count over the full file
  # text (not grep): this file contained 'presentation-intake-poll' 0 times and
  # 'presentation-watchdog' 0 times, against a same-instrument control of 25 and
  # 0 respectively in install.sh -- so a fleet roll could repair NEITHER
  # scheduler, and install.sh had never scheduled the watchdog on any box in the
  # first place. The consequence is the measured one: a stalled deck run is
  # detected by nobody and restarted by nobody, and every park needs a human.
  #
  # WHY HERE, AND WHY PINNED. install_presentation_schedules() would otherwise
  # resolve its scripts directory from ${_SCRIPT_DIR}, which on this path can be
  # a TEMP CLONE that is deleted later in this same run -- scheduling launchd or
  # a cron against a path that is about to vanish is worse than not scheduling.
  # The MATERIALIZED department is the poller's and watchdog's real runtime home,
  # it is persistent, and refresh-dept-scripts.py has just re-mirrored it three
  # blocks above. So it is pinned explicitly; the lib VALIDATES the pin (it
  # refuses any directory that does not actually hold presentation-intake-poll.sh)
  # rather than trusting it.
  #
  # Both installers are idempotent: the cron branch skips a job that is already
  # present or tombstoned, and the launchd branch re-renders and reloads the SAME
  # label. Advisory only -- a scheduler that cannot be installed is announced,
  # never fatal to a roll that has already delivered content.
  # Both roots are read with `${...:-}`: this file runs under `set -u` (line 50)
  # and an unset ONBOARDING_DIR would abort the whole roll over a lookup that is
  # allowed to come up empty. An EMPTY root is then skipped BEFORE it is
  # concatenated -- FIX 61's own lesson: an empty prefix is never a usable path,
  # it silently becomes the root-anchored literal "/lib-presentation-schedules.sh"
  # and turns an unresolved DIRECTORY into a missing-FILE report.
  _PRES_SCHED_LIB=""
  for _ps_root in "${ONBOARDING_DIR:-}" "${_SCRIPT_DIR:-}"; do
    [ -n "$_ps_root" ] || continue
    if [ -f "$_ps_root/lib-presentation-schedules.sh" ]; then
      _PRES_SCHED_LIB="$_ps_root/lib-presentation-schedules.sh"; break
    fi
  done
  if [ -n "$_PRES_SCHED_LIB" ]; then
    # shellcheck disable=SC1090
    source "$_PRES_SCHED_LIB"
  fi
  if ! command -v install_presentation_schedules >/dev/null 2>&1; then
    echo "  ⚠ lib-presentation-schedules.sh not found (looked in \$ONBOARDING_DIR and \${_SCRIPT_DIR}) -- the Presentations intake poll and the watchdog/supervisor were NOT scheduled or repaired by this roll."
  else
    _PRES_DEPT_SCRIPTS=""
    if [ -n "${OC_WORKSPACE:-}" ] && [ -f "$OC_WORKSPACE/departments/Presentations/scripts/presentation-intake-poll.sh" ]; then
      _PRES_DEPT_SCRIPTS="$OC_WORKSPACE/departments/Presentations/scripts"
    fi
    if [ -z "$_PRES_DEPT_SCRIPTS" ]; then
      echo "  (Presentations department not materialized at \${OC_WORKSPACE}/departments/Presentations/scripts -- schedule re-assert SKIPPED; nothing to schedule)"
    else
      echo ""
      echo "  Re-asserting Presentations schedules (intake poll + watchdog/supervisor)..."
      # Same pipefail-correct `if PIPE; then` capture as the two mirrors above:
      # `cmd | tee` would otherwise report tee's exit status, not the
      # installer's, and a failed schedule would read as a clean roll.
      if PRESENTATIONS_SCRIPTS_SRC="$_PRES_DEPT_SCRIPTS" install_presentation_schedules 2>&1 | tee -a "$LOG_FILE"; then
        :
      else
        echo "  ⚠ Presentations schedule re-assert reported a failure -- see the lines above for WHICH scheduler failed and why (this roll's content delivery is unaffected)."
      fi
    fi
  fi

  # ----------------------------------------------------------
  # U007: MISSING-DEPARTMENTS ANOMALY WARNING. The role-staleness drain above
  # checks role docs against the departments/ tree. If that directory is absent
  # while .workforce-build-state.json says interviewComplete=true, the drain has
  # no departments to check against and SILENTLY skips — the anomaly is invisible
  # (a completed-interview box with no departments on disk is almost always an
  # accidental deletion, not a legitimate state). Surface it explicitly so it is
  # never mistaken for "nothing to do". Advisory only: this never withholds the
  # stamp and never fails the update — it only makes the invisible visible.
  # AC#3: when departments/ IS present this is a no-op (no warning, same
  # staleness result and exit code as before).
  u007_missing_departments_warning "${OC_WORKSPACE:-$HOME/.openclaw/workspace}"

  # U004 -- Assert department doctrine provenance (warn-mode).
  # Non-fatal; logged through $LOG_FILE.
  u004_assert_doctrine_provenance

  # U009 -- FIX 36(1): run sync_check.py as the deploy preflight (SOP-SLIDE-06
  # §3 gate 3). A drifted Presentations stack ABORTS the update before any
  # materialization; OPENCLAW_SYNC_CHECK_GATE=0 downgrades to warn-mode.
  u009_presentations_sync_check

  # ----------------------------------------------------------
  # RETIRED-LIBRARY-FILE RECONCILE (2026-07-21). Canonical DELETIONS reach the
  # live skill dir -- `rm -rf "$SKILLS_DIR/$SKILL_NAME"` + `cp -r` above is a
  # WHOLESALE replace, and it is measured clean (role-library = 913 files, ZERO
  # orphans, on all 30 reachable boxes). They do NOT reach three other trees:
  #   1. $OC_CONFIG/onboarding -- the PERSISTENT staging checkout, merge-copied
  #      by install.sh:3165 (`cp -r .../openclaw-onboarding-main/* $ONBOARDING_DIR/`)
  #      into a durable dir that also holds client state and is never wiped.
  #   2. skills installed FROM that dirty staging tree by install.sh:3193-3205,
  #      which is additive too (no rm -rf), so a re-run can RE-SEED dead files.
  #   3. strays inside the skill search path the wholesale replace never visits
  #      because they are not <NN-skill-name> dirs: skills/onboarding/,
  #      skills/openclaw-onboarding/, skills/templates/role-library/.
  # Measured 2026-07-21: 755 orphan instances across 30 boxes, 369 in
  # agent-reachable trees, 207 of those MISLEADING (a superseded 17,221-byte
  # SOP still readable next to its 22,496-byte replacement).
  #
  # DRY-RUN IS THE DEFAULT and stays the default: this step REPORTS what it
  # would quarantine and touches nothing. Removal is opt-in per box via
  # OPENCLAW_RECONCILE_ORPHANS=apply, and even then it MOVES files to
  # <oc-root>/.orphan-quarantine/<ts>/ (restorable), never unlinks. The tool
  # can only act on a file whose path AND content_sha are both recorded in
  # templates/role-library/_retired.json (generated from git history,
  # CI-gated) -- a client-authored file matches neither, a locally-modified
  # dead file matches only the path and is reported as a CONFLICT.
  # Cold backups (skills.bak*, backups/, updater-src-*) are pruned from the
  # walk: they are rollback material, deleting them would be the bug.
  #
  # ADVISORY ONLY -- it never withholds the version stamp. An orphan is a
  # cleanliness/read-hazard finding about trees the updater does not own; a
  # box that is otherwise fully current must not be held back by one.
  # ----------------------------------------------------------
  RECONCILE_ORPHANS="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/reconcile-orphan-library-files.py"
  if [ -f "$RECONCILE_ORPHANS" ] && command -v python3 >/dev/null 2>&1; then
    echo ""
    _RO_ROOT="$(dirname "$SKILLS_DIR")"
    # rc 10 = orphans found in dry-run, rc 4 = a conflict/undecidable file was
    # reported and skipped, rc 2 = unusable ledger/manifest (nothing touched).
    # None of those is an update failure, and none is swallowed either -- the
    # tool's full report, including its own RECONCILE_STATUS line, is printed.
    if [ "${OPENCLAW_RECONCILE_ORPHANS:-report}" = "apply" ]; then
      echo "  Reconciling RETIRED library files (OPENCLAW_RECONCILE_ORPHANS=apply -> quarantine)..."
      python3 "$RECONCILE_ORPHANS" --root "$SKILLS_DIR" --root "$_RO_ROOT/onboarding" \
        --apply 2>&1 | tee -a "$LOG_FILE" || true
    else
      echo "  Reconciling RETIRED library files (REPORT-ONLY; set OPENCLAW_RECONCILE_ORPHANS=apply to quarantine)..."
      python3 "$RECONCILE_ORPHANS" --root "$SKILLS_DIR" --root "$_RO_ROOT/onboarding" \
        2>&1 | tee -a "$LOG_FILE" || true
    fi
    unset _RO_ROOT
  else
    echo "  (reconcile-orphan-library-files.py not found or python3 unavailable -- skipping retired-file reconcile; older bundle)"
  fi

  # ----------------------------------------------------------
  # v10.15.51: SHARED CORE FILE UNIFICATION (Zero-Human-Workforce file model).
  # AFTER skills + workspaces + CORE_UPDATES wiring + workforce migration, every
  # agent/sub-agent on THIS box shares the box's ONE canonical AGENTS.md /
  # TOOLS.md / USER.md via a real file COPY (N29 amended -- the OpenClaw
  # runtime rejects a symlink whose realpath resolves outside the reading
  # agent's own workspace; see link_shared_core_files() above). Per-agent
  # IDENTITY/SOUL/MEMORY/HEARTBEAT stay each agent's own. Nested workflow
  # agents exempt. Idempotent. Reads THIS box's openclaw.json only
  # (co-mingling guard) -- never a foreign/hardcoded target.
  # ----------------------------------------------------------
  # ONB-UNIFYORDER: the unify call itself no longer runs HERE. Later in this roll
  # the fleet-standards step stamps blocks into the canonical AGENTS.md and the
  # UPDATE PENDING step rewrites its notice, so the canonical file was still
  # changing after this point and every department copy made here was stale the
  # moment the roll ended (1,972 files rewritten, ~39 minutes, on every roll).
  # It runs once, after the canonical file is final: see "ONB-UNIFYORDER: UNIFY
  # RUNS ONCE" below the UPDATE-PENDING-FLAG-LIFECYCLE block.

  # END-OF-ROLL GLOBAL RECLAIM. The per-target prune above only reaches paths
  # the unify scan enumerated; this bounds the orphaned + out-of-tree
  # populations it cannot see, and runs even when the step above refused.
  # See reclaim_unify_backups() for the three shapes and the safety pattern.
  reclaim_unify_backups || true

  # Backup FOLDERS leave the department tree every roll (also run from _content_current_exit).
  migrate_backups_out_of_departments || true

  # ----------------------------------------------------------
  # D5 -- PRE-STAMP dept-agent activation gate (feeds the unified completeness
  # gate below). Runs materialize-dept-agents.sh here so a genuine
  # registration failure blocks the version stamp; the existing POST-stamp
  # materialize block further down (routing-correct final registration) is
  # LEFT IN PLACE and still runs its own idempotent re-pass afterward -- D5
  # keeps BOTH runs. A pre-interview self-skip (INTERVIEW_NOT_COMPLETE) and a
  # box where Skill 32 is not yet installed are BOTH benign -- PASS, not
  # fail. A genuine non-zero exit always flips _D5_ACTIVATION_PASS. For an
  # interview-complete run, agents.list[] is compared against THIS box's real
  # expected department count (department-floor.py's expected_floor_count --
  # the 24-mandatory + 6-universal-primary 30-department floor from
  # department-naming-map.json, net of any owner-declined department) rather
  # than a fixed "under 2" magic number -- a box whose activation genuinely
  # failed for most departments but still kept >=2 agents no longer sails
  # through. When department-floor.py cannot resolve a verdict for this box
  # (older bundle, or no departments dir yet), the gate falls back to the
  # prior "under 2" wiring-only check rather than false-FAIL a box with no
  # computable floor.
  # ----------------------------------------------------------
  _D5_MATERIALIZE="$SKILLS_DIR/32-command-center-setup/scripts/materialize-dept-agents.sh"
  # C2 (b): consolidation guard BEFORE this registration pass writes
  # agents.entries -- finish a half-converted box's converter first, refuse
  # the pass when it is still half-converted, never re-add a journal-deleted id.
  _D5_CONSOLIDATION_SKIP=0
  if [ -f "$_D5_MATERIALIZE" ]; then
    _oc_guard_before_registration "${OC_JSON:-}" || _D5_CONSOLIDATION_SKIP=1
  fi
  if [ -f "$_D5_MATERIALIZE" ] && [ "$_D5_CONSOLIDATION_SKIP" = "0" ]; then
    echo ""
    echo "  [D5] Pre-stamp dept-agent activation check (materialize-dept-agents.sh)..."
    if _D5_OUT="$(bash "$_D5_MATERIALIZE" 2>&1)"; then _D5_RC=0; else _D5_RC=$?; fi
    if [ "$_D5_RC" -ne 0 ]; then
      _D5_ACTIVATION_PASS=0
      _D5_DEPT_STATE="fail"
      _D5_NOTLIVE_DETAIL="materialize-dept-agents.sh exited $_D5_RC"
      echo "  ✗ [D5] materialize-dept-agents.sh exited $_D5_RC — dept agents NOT registered"
    elif printf '%s' "$_D5_OUT" | grep -q "INTERVIEW_NOT_COMPLETE"; then
      _D5_DEPT_STATE="interview-not-complete"
      echo "  ✓ [D5] pre-interview self-skip (INTERVIEW_NOT_COMPLETE) — benign, not a failure"
    else
      # ROSTER-SHAPE FIX (2026-09-04): this counted ONLY the legacy
      # `agents.list` array. On a box migrated to the canonical
      # `agents.entries` roster that count is 0, so D5 false-FAILED
      # ("agents.list[] has only 0 entries ... below the computed department
      # floor") on a box whose departments were in fact fully registered.
      # Count the roster materialize-dept-agents.sh actually writes to:
      # agents.entries when present and non-empty, legacy agents.list
      # otherwise -- the same entries-first precedence as _oc_agents() in
      # scripts/verify-routing.sh (PR #1021).
      _D5_AGENT_COUNT=0
      _D5_ROSTER_LABEL="none"
      if [ -f "$OC_JSON" ]; then
        _D5_ROSTER_INFO=$(python3 -c "import json,sys;d=json.load(open('$OC_JSON'));a=(d.get('agents') or {});e=a.get('entries');r=[v for v in e.values() if isinstance(v,dict)] if isinstance(e,dict) and e else [x for x in (a.get('list') or []) if isinstance(x,dict)];lab='agents.entries' if (isinstance(e,dict) and e) else ('agents.list' if isinstance(a.get('list'),list) else 'none');sys.stdout.write('%d %s' % (len(r), lab))" 2>/dev/null || echo "0 none")
        _D5_AGENT_COUNT="${_D5_ROSTER_INFO%% *}"
        _D5_ROSTER_LABEL="${_D5_ROSTER_INFO#* }"
      fi
      # D5[F2]: gate on THIS box's real expected department count instead of a
      # fixed "-lt 2" magic number. A genuine interview-complete box carries the
      # 30-department universal floor (department-naming-map.json v2.8.0: 24
      # mandatory + 6 universal-primary, net of any owner-declined dept) -- "-lt 2" let a
      # box whose activation genuinely failed for MOST departments but still
      # kept >=2 agents.list[] entries false-PASS. department-floor.py is the
      # single source of truth qc-completeness.sh's own floor gate already
      # imports, so this stays in lockstep with the rest of the completeness
      # contract instead of drifting from it.
      _D5_EXPECTED_COUNT=""
      _D5_CORE_MARKER=""
      _D5_EXPECTED_IDS=""
      _D5_FLOOR_SCRIPT="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/department-floor.py"
      if [ -f "$_D5_FLOOR_SCRIPT" ] && command -v python3 >/dev/null 2>&1; then
        _D5_FLOOR_JSON="$(python3 "$_D5_FLOOR_SCRIPT" --json 2>/dev/null || true)"
        # One read gives the count and (on a core-v1 box only) the ids. The
        # ids key is added ONLY when the build state carries the core-v1
        # marker (department-floor.py: core_roster_expected -> None without
        # it), so its presence IS the marker; no marker -> no ids -> this
        # check keeps today's "too few only" behaviour exactly.
        _D5_FLOOR_INFO="$(printf '%s' "$_D5_FLOOR_JSON" | python3 -c "
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
n = d.get('expected_agent_count')
if not isinstance(n, int) or n <= 0:
    n = d.get('expected_floor_count')
ids = d.get('expected_agents')
more = '|' + ','.join(str(i) for i in ids) if isinstance(n, int) and n > 0 \
    and isinstance(ids, list) and ids else ''
if isinstance(n, int) and n > 0:
    sys.stdout.write('%d%s' % (n, more))
" 2>/dev/null || true)"
        _D5_EXPECTED_COUNT="${_D5_FLOOR_INFO%%|*}"
        if [ "$_D5_FLOOR_INFO" != "${_D5_FLOOR_INFO%%|*}" ]; then
          _D5_CORE_MARKER=1
          _D5_EXPECTED_IDS="${_D5_FLOOR_INFO#*|}"
        fi
      fi
      if [ -n "$_D5_EXPECTED_COUNT" ]; then
        # Precise per-box floor available -- gate on THIS box's real expected count.
        if [ -z "$_D5_AGENT_COUNT" ] || [ "$_D5_AGENT_COUNT" -lt "$_D5_EXPECTED_COUNT" ]; then
          _D5_ACTIVATION_PASS=0
          _D5_DEPT_STATE="fail"
          _D5_NOTLIVE_DETAIL="${_D5_ROSTER_LABEL} holds only ${_D5_AGENT_COUNT:-0} agents after materialize, below this box's computed department floor of ${_D5_EXPECTED_COUNT} (interview complete)"
          echo "  ✗ [D5] WIRING-ASSERT FAIL: ${_D5_ROSTER_LABEL} holds only ${_D5_AGENT_COUNT:-0} agents after materialize, below the computed department floor of ${_D5_EXPECTED_COUNT}"
        elif [ -n "$_D5_CORE_MARKER" ] && [ "$_D5_AGENT_COUNT" -gt "$_D5_EXPECTED_COUNT" ]; then
          # WS2: on a core-v1 box the live list must EQUAL the roster. TOO MANY
          # fails exactly as too few: an extra shipped agent that should have
          # been folded (retire pending, or re-created by another step) is a box
          # that is not consolidated, and a ">= floor" pass hid it.
          _D5_EXTRA_IDS="$(D5_EXPECTED_IDS="$_D5_EXPECTED_IDS" python3 -c "
import json, os, sys
try:
    d = json.load(open('$OC_JSON'))
except Exception:
    sys.exit(0)
a = d.get('agents') or {}
e = a.get('entries')
live = [str(k) for k, v in e.items() if isinstance(v, dict)] if isinstance(e, dict) and e \
    else [str(x.get('id')) for x in (a.get('list') or []) if isinstance(x, dict)]
exp = os.environ.get('D5_EXPECTED_IDS', '').split(',')
sys.stdout.write(','.join(sorted(set(live) - set(x for x in exp if x))))
" 2>/dev/null || true)"
          _D5_ACTIVATION_PASS=0
          _D5_DEPT_STATE="fail"
          oc_run_warn core-company "too-many" "live=${_D5_AGENT_COUNT} expected=${_D5_EXPECTED_COUNT} extra=${_D5_EXTRA_IDS:--}"
          _D5_NOTLIVE_DETAIL="${_D5_ROSTER_LABEL} holds ${_D5_AGENT_COUNT} agents, MORE than this core-v1 box's expected roster of ${_D5_EXPECTED_COUNT} (extra: ${_D5_EXTRA_IDS:-unknown})"
          echo "  ✗ [D5] WIRING-ASSERT FAIL: ${_D5_ROSTER_LABEL} holds ${_D5_AGENT_COUNT} agents, above the core-v1 roster of ${_D5_EXPECTED_COUNT} — extra agent(s): ${_D5_EXTRA_IDS:-unknown}"
        else
          _D5_DEPT_STATE="registered"
          echo "  ✓ [D5] dept agents registered (${_D5_AGENT_COUNT} agents in ${_D5_ROSTER_LABEL}, floor=${_D5_EXPECTED_COUNT})"
        fi
      elif [ -z "$_D5_AGENT_COUNT" ] || [ "$_D5_AGENT_COUNT" -lt 2 ]; then
        # department-floor.py unavailable / no verdict for this box -- fall
        # back to the prior wiring-only check so we never false-FAIL a box
        # we have no computable floor for.
        _D5_ACTIVATION_PASS=0
        _D5_DEPT_STATE="fail"
        _D5_NOTLIVE_DETAIL="${_D5_ROSTER_LABEL} holds only ${_D5_AGENT_COUNT:-0} agents after materialize (interview complete; department-floor.py unavailable -- fell back to the wiring-only check)"
        echo "  ✗ [D5] WIRING-ASSERT FAIL: ${_D5_ROSTER_LABEL} holds only ${_D5_AGENT_COUNT:-0} agents after materialize"
      else
        _D5_DEPT_STATE="registered"
        echo "  ✓ [D5] dept agents registered (${_D5_AGENT_COUNT} agents in ${_D5_ROSTER_LABEL}; department-floor.py unavailable -- wiring-only check)"
      fi
    fi
  elif [ "$_D5_CONSOLIDATION_SKIP" = "1" ]; then
    _D5_ACTIVATION_PASS=0
    _D5_DEPT_STATE="fail"
    _D5_NOTLIVE_DETAIL="consolidation guard refused the registration pass (half-converted box; converter run first)"
    echo "  ✗ [D5] registration pass REFUSED by the consolidation guard -- box still half-converted after the converter ran; no agents.entries write this pass"
  else
    echo "  (materialize-dept-agents.sh not found -- Skill 32 not yet installed on this box; D5 pre-stamp activation check SKIPPED, benign)"
  fi

  # ----------------------------------------------------------
  # A3: CONTENT-GATE — verify installed content matches source
  # BEFORE writing the version stamp. This replaces the old
  # tautological verify (script wrote its own constant) with a
  # real content assertion (destination digest == source digest).
  # If ANY installed skill's content does not match the source,
  # the stamp is NEVER written and the script exits 1.
  # ----------------------------------------------------------
  _A3_GATE_PASS=1
  _A3_MISMATCH_SKILLS=""
  if [ -n "$SRC_MANIFEST" ] && [ -f "$_CONTENT_HASH_SCRIPT" ]; then
    echo ""
    echo "  [A3] Running content-gate: verifying destination matches source..."
    DEST_MANIFEST=$(bash "$_CONTENT_HASH_SCRIPT" "$SKILLS_DIR" 2>/dev/null || true)

    # Compare per-skill digests for skills that were installed this run.
    # We skip skills that were not in scope (ARCHIVED, or not updated by --only).
    while IFS='|' read -r skill_name src_digest; do
      [ -z "$skill_name" ] && continue
      [[ "$skill_name" == "__TREE_SHA__" ]] && continue
      case "$skill_name" in *ARCHIVED*) continue ;; esac

      # U004: when --only is set, restrict A3 check to the target skill(s) only.
      # Otherwise drift in a non-copied skill falsely withholds the stamp.
      if [ -n "$ONLY_SKILLS" ]; then
        _SKILL_PREFIX=$(echo "$skill_name" | cut -d'-' -f1)
        _A3_MATCH="false"
        _A3_OIFS=$IFS; IFS=','
        for _a3_want in $ONLY_SKILLS; do
          _a3_want_trimmed=$(echo "$_a3_want" | tr -d '[:space:]')
          if [ "$_SKILL_PREFIX" = "$_a3_want_trimmed" ]; then
            _A3_MATCH="true"
            break
          fi
        done
        IFS=$_A3_OIFS
        if [ "$_A3_MATCH" != "true" ]; then
          continue
        fi
      fi

      dest_digest=$(echo "$DEST_MANIFEST" | grep "^${skill_name}|" | cut -d'|' -f2 | head -1 || true)
      if [ -z "$dest_digest" ]; then
        echo "    [A3] MISMATCH: $skill_name — present in source but NOT in destination" >&2
        _A3_MISMATCH_SKILLS="${_A3_MISMATCH_SKILLS}  $skill_name: expected=$src_digest found=<missing>\n"
        _A3_GATE_PASS=0
      elif [ "$dest_digest" != "$src_digest" ]; then
        echo "    [A3] MISMATCH: $skill_name — content digest differs" >&2
        _A3_MISMATCH_SKILLS="${_A3_MISMATCH_SKILLS}  $skill_name: expected=$src_digest found=$dest_digest\n"
        _A3_GATE_PASS=0
      else
        : # echo "    [A3] OK: $skill_name"
      fi
    done <<< "$SRC_MANIFEST"

    if [ "$_A3_GATE_PASS" -eq 0 ]; then
      echo ""
      echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
      echo "  A3 CONTENT-GATE FAILED — stamp NOT written."
      echo "  The following skills have content that does not match source:"
      printf '%b' "$_A3_MISMATCH_SKILLS"
      echo ""
      echo "  The version stamp is NEVER written when content is mismatched."
      echo "  Re-run update-skills.sh to retry the install from scratch."
      echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
      _c8_convert_before_gate_exit
      rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
      exit 1
    fi
    echo "  [A3] Content-gate PASSED — all installed skills match source."
  else
    echo "  [A3] skill-content-hash.sh unavailable — skipping content verification (legacy path)"
  fi

  # ----------------------------------------------------------
  # CONTENT-COMPLETENESS GATE (v20.0.10: content-vs-workforce split).
  # The .onboarding-version stamp certifies "this box's skills CONTENT is current
  # and matches the pinned tag" -- NOT "this client's workforce is fully built".
  # Runs strictly AFTER the A3 content-gate above and reuses its exit-1 discipline.
  # A healthy box ALWAYS reaches the stamp below: a fail here is reserved for a
  # genuine SKILLS-CONTENT integrity miss. Workforce-provisioning incompleteness
  # (empty depts for an interview-incomplete client, floor-fill for a box with no
  # workforce, a dept below the 95% floor) is surfaced as an ADVISORY and driven to
  # completion by the POST-stamp qc-completeness run + the onboarding-resume cron --
  # it NO LONGER withholds the content stamp (the ~11-box "content current but
  # unstamped" defect this release fixes).
  #
  # STAMP-GATING (content/wiring integrity -- WITHHOLD the stamp on fail):
  #   - A3 content-gate (above): installed skill digests == source digests.
  #   - _U6B_PERSONA_FAIL: persona-index CONTENT wiring -- triad-divergent library,
  #     asset lacking vectors, installed sentinel != manifest release_tag (installed
  #     persona content does NOT match the pinned tag), or the provision helper
  #     genuinely did not run.
  #   - _D2_REFRESH_STATUS: refresh-stale-roles.py rc 3 -- an IN-SCOPE role/SOP
  #     content refresh that SHOULD have re-applied the new library content to an
  #     EXISTING artifact genuinely failed. (Out-of-scope / MISSING / floor-fill
  #     rows exit 0 and never land here.)
  #   - _D2_DEPTSCRIPTS_STATUS: refresh-dept-scripts.py rc 3 (FIX-DELIVERY-02) --
  #     a MATERIALIZED department's canonical scripts/ file (.py/.sh/.js/.tpl/.sha256/.pdf)
  #     was missing or hash-diverged from the role library AFTER this run's own
  #     copy step -- an incomplete/sabotaged mirror. (A department not yet
  #     materialized on this box is a benign skip and never lands here.)
  #   - _D2_DEPTINTAKE_STATUS: refresh-dept-intake.py rc 3 (FAULT-11/F20) -- a
  #     MATERIALIZED department's intake/ tree (question-bank JSON or
  #     interview-app source) was missing or hash-diverged from the role
  #     library AFTER this run's own copy step, OR a bank-file backup/copy
  #     itself failed. A preserved local override is NOT a failure by design
  #     (see the script's own PROVENANCE-GATED BANK REFRESH policy) and never
  #     lands here. (A department not yet materialized on this box is a benign
  #     skip and never lands here either.)
  #   - _U6C_SOPLIB_FAIL: SOP V2 library CONTENT population (U6c) -- the ingester
  #     is missing, failed, or ran and left the `sops` table below the manifest's
  #     canonical population. A box whose SOP database is a demo fixture must
  #     never be stamped as current: that is the 24-of-2578 defect this closes.
  #   - _U6D_CC_CONFIG_FAIL: Command Center runtime departments + branding (U6d)
  #     tooling was unavailable (python3 missing / reconciler script missing), or
  #     the reconciler returned success but independent re-assertion still found
  #     empty departments or the exact placeholder companyName. (U6D-CC-RUNTIME
  #     fix, 2026-08-04: a genuine reconciler FAILURE (rc!=0, invalid/corrupt existing
  #     CC data, or an unprovisioned box) is CC-side runtime config, not skills
  #     content -- it no longer lands here; see _U6D_CC_RUNTIME_FATAL and
  #     _WORKFORCE_INCOMPLETE_NOTES at the U6d call site instead.)
  #   - _SHAREDCORE_STATUS: link_shared_core_files wiring step errored. (ONB-UNIFYORDER: that step now
  #     runs after the canonical files are final, past the stamp, so it is checked there: a failure
  #     withdraws the stamp and the run returns 1. It is still "ok" when this gate is evaluated.)
  #   - _SHAREDUTILS_STATUS: shared-utils/ refresh landed incomplete (a source
  #     top-level entry — e.g. sop-embed-once/ — is missing from the box). This tree
  #     is NOT covered by the A3 numbered-skill content-gate, so it is gated here.
  # NOT STAMP-GATING (workforce provisioning -- advisory only): _D2_MIGRATE_STATUS,
  #   _D5_ACTIVATION_PASS (handled in the advisory block below).
  # ----------------------------------------------------------
  if [ "${_U6B_PERSONA_FAIL:-0}" -eq 1 ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - persona index (U6b, provision-persona-index.sh): content incomplete${_PIDX_SKIP_WARNINGS:+ — ${_PIDX_SKIP_WARNINGS}}\n"
  fi
  if [ "${_U6C_SOPLIB_FAIL:-0}" -eq 1 ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - SOP V2 library (U6c, ingest-sop-library.sh): the SOP DATABASE was not populated${_U6C_SOPLIB_NOTE:+ — ${_U6C_SOPLIB_NOTE}}\n"
  fi
  if [ "${_U6D_CC_CONFIG_FAIL:-0}" -eq 1 ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - Command Center runtime config (U6d, reconcile_command_center_runtime.py): departments/branding not populated${_U6D_CC_CONFIG_NOTE:+ — ${_U6D_CC_CONFIG_NOTE}}\n"
  fi
  if [ "${_D2_REFRESH_STATUS:-ok}" != "ok" ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - in-scope role/SOP content refresh (D2, refresh-stale-roles.py rc 3): an in-scope refresh that SHOULD have applied did not — see $LOG_FILE\n"
  fi
  if [ "${_D2_DEPTSCRIPTS_STATUS:-ok}" != "ok" ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - department scripts/ mirror (FIX-DELIVERY-02, refresh-dept-scripts.py rc 3): a materialized department's canonical scripts/ file did not verify after the copy step — see $LOG_FILE\n"
  fi
  if [ "${_D2_DEPTINTAKE_STATUS:-ok}" != "ok" ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - department intake/ mirror (FAULT-11/F20, refresh-dept-intake.py rc 3): a materialized department's intake/ tree did not verify after the copy step — see $LOG_FILE\n"
  fi
  if [ "${_SHAREDCORE_STATUS:-ok}" != "ok" ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - shared core file unification (link_shared_core_files): incomplete\n"
  fi
  if [ "${_SHAREDUTILS_STATUS:-ok}" != "ok" ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - shared-utils refresh (cp -r shared-utils): incomplete — source files missing from box (recursive check); not covered by the A3 numbered-skill gate\n"
  fi
  if [ "${_UNIVERSALSOPS_STATUS:-ok}" != "ok" ]; then
    _STEP_GATE_FAILS="${_STEP_GATE_FAILS}  - universal-sops refresh (rm -rf + cp -r universal-sops): incomplete — source SOPs missing from box; not covered by the A3 numbered-skill gate\n"
  fi

  # WORKFORCE-provisioning advisories (v20.0.10): recorded + surfaced, but they
  # NEVER withhold the content stamp. The POST-stamp qc-completeness run
  # (QC_COMPLETENESS_RC) and the onboarding-resume cron drive these to completion.
  if [ "${_D2_MIGRATE_STATUS:-ok}" != "ok" ]; then
    # v20.0.98: NEVER imply the interview is unfinished when the box's own state
    # records it as complete. A completed-interview box (interviewComplete=true)
    # that trips this is a role/SOP FLOOR-fill matter, not an interview matter —
    # the old "/ interview-incomplete" wording caused established clients (built
    # workforce, closeout done) to look like they had skipped the interview.
    _WF_STATE_FILE="${OC_WORKSPACE:-$HOME/.openclaw/workspace}/.workforce-build-state.json"
    _IV_DONE="$(jq -r '.interviewComplete // false' "$_WF_STATE_FILE" 2>/dev/null || echo false)"
    if [ "$_IV_DONE" = "true" ]; then
      _WORKFORCE_INCOMPLETE_NOTES="${_WORKFORCE_INCOMPLETE_NOTES}  - workforce floor-fill (migrate-existing-workforce.sh): interview COMPLETE (respected) — one or more departments are below the role/SOP floor; advisory only, does NOT withhold the stamp and does NOT re-run the interview — see $LOG_FILE\n"
    else
      _WORKFORCE_INCOMPLETE_NOTES="${_WORKFORCE_INCOMPLETE_NOTES}  - workforce floor-fill (migrate-existing-workforce.sh): workforce below floor (interview not yet marked complete for this box) — see $LOG_FILE\n"
    fi
  fi
  if [ "${_D5_ACTIVATION_PASS:-1}" -ne 1 ]; then
    _WORKFORCE_INCOMPLETE_NOTES="${_WORKFORCE_INCOMPLETE_NOTES}  - dept-agent activation (D5, materialize-dept-agents.sh): incomplete${_D5_NOTLIVE_DETAIL:+ — ${_D5_NOTLIVE_DETAIL}}\n"
  fi
  if [ -n "$_WORKFORCE_INCOMPLETE_NOTES" ]; then
    echo ""
    echo "  ------------------------------------------------------------"
    echo "  WORKFORCE-PROVISIONING INCOMPLETE (advisory — does NOT withhold the"
    echo "  skills-content stamp; this box IS on current $ONBOARDING_VERSION content):"
    printf '%b' "$_WORKFORCE_INCOMPLETE_NOTES"
    echo "  Driven to completion by the post-stamp qc-completeness run and the"
    echo "  onboarding-resume cron (re-fires wiring + QC until green)."
    echo "  ------------------------------------------------------------"
  fi

  # --- Claude Code subagent concurrency (operator directive 2026-08-14) -------
  # Merges CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS + CLAUDE_CODE_MAX_SUBAGENTS_PER_SESSION
  # into this box's Claude Code profile(s). Runs AFTER the shared-utils refresh so
  # the helper is present. Deliberately NON-GATING: a box with no Claude Code
  # profile, or an unparseable settings.json we refuse to touch, is an advisory —
  # it must never withhold the content stamp or fail a fleet roll. The helper is
  # idempotent, merge-only, backs up before writing, and restores on any failure.
  # It does NOT change the Workflow tool's per-run cap, which is computed from the
  # box's own CPU count (min(16, max(2, cores-2))) and reads no env var.
  _CCS_HELPER="${SKILLS_DIR:-$HOME/.openclaw/skills}/shared-utils/provision-claude-settings.sh"
  [ -f "$_CCS_HELPER" ] || _CCS_HELPER="${EXTRACTED_DIR:-}/shared-utils/provision-claude-settings.sh"
  if [ -f "$_CCS_HELPER" ]; then
    echo ""
    echo "  Provisioning Claude Code subagent concurrency (500 concurrent / 10000 per session)..."
    if ! bash "$_CCS_HELPER"; then
      echo "  ⚠️  Claude subagent-concurrency provisioning reported a problem (advisory — does NOT withhold the stamp)." >&2
    fi
  else
    echo "  ⚠️  provision-claude-settings.sh not found on this box — subagent concurrency left at platform defaults (advisory)." >&2
  fi

  if [ -n "$_STEP_GATE_FAILS" ]; then
    echo ""
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    echo "  CONTENT-COMPLETENESS GATE FAILED — stamp NOT written."
    echo "  The following skills-content integrity step(s) did not finish:"
    printf '%b' "$_STEP_GATE_FAILS"
    echo ""
    echo "  The version stamp is NEVER written when a content-integrity step fails."
    echo "  Re-run update-skills.sh to retry the incomplete step(s)."
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    _c8_convert_before_gate_exit
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi

  # ----------------------------------------------------------
  # A3: CONTENT-MANIFEST + VERSION-STAMP (v20.0.11 ROOT-CAUSE FIX for the fleet
  # false-"done" defect). Ordering is now MANIFEST-FIRST, STAMP-LAST:
  #
  #   Previously the .onboarding-version stamp was written UNCONDITIONALLY here,
  #   BEFORE the manifest, and the manifest write was (a) gated on a possibly-empty
  #   $SRC_MANIFEST (so it was silently SKIPPED whenever skill-content-hash.sh was
  #   unavailable in the source, i.e. the "legacy path" that also skips A3) and
  #   (b) swallowed with "... || echo WARN (non-fatal)" so a python3/mv failure
  #   left the box STAMPED but WITHOUT a manifest. check-updates.sh (A4) then reads
  #   a missing manifest as "first install — not an error" and reports the box
  #   CURRENT on a version match. Net effect: v20.0.x stamp over stale/unverifiable
  #   content that no drift-detector can ever catch (A4 needs the manifest to compare).
  #
  #   The stamp is a "content is current AND recorded" certificate. It must NEVER
  #   exist without a matching manifest. So we now: build + validate the manifest
  #   to a temp file, FAIL THE WHOLE UPDATE (withhold the stamp) if it cannot be
  #   written or committed, and only THEN drop the stamp as the LAST artifact.
  #   Even on the legacy path (empty $SRC_MANIFEST) we still emit a DEGRADED
  #   manifest (content_verified="unavailable", empty skills map) so the stamp is
  #   never orphaned and A4 can treat the box as degraded rather than silently current.
  # ----------------------------------------------------------
  _NOW_ISO="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  _MANIFEST_TMP=$(mktemp)
  _SKILLS_JSON=""
  _TREE_SHA="unknown"
  _CONTENT_VERIFIED="true"
  if [ -n "$SRC_MANIFEST" ]; then
    # Build the per-skill JSON block from the A2/A3 source manifest.
    while IFS='|' read -r _sn _sd; do
      [ -z "$_sn" ] && continue
      [[ "$_sn" == "__TREE_SHA__" ]] && continue
      case "$_sn" in *ARCHIVED*) continue ;; esac
      [ -n "$_SKILLS_JSON" ] && _SKILLS_JSON="${_SKILLS_JSON},"
      _SKILLS_JSON="${_SKILLS_JSON}\"${_sn}\":\"${_sd}\""
    done <<< "$SRC_MANIFEST"
    _TREE_SHA=$(echo "$SRC_MANIFEST" | grep "^__TREE_SHA__|" | cut -d'|' -f2 | head -1 || true)
    [ -z "$_TREE_SHA" ] && _TREE_SHA="unknown"
  else
    # Legacy path: skill-content-hash.sh was unavailable in source, so A3 was
    # skipped and there are no per-skill digests. Still emit a manifest so the
    # stamp is never orphaned; mark content unverifiable so A4 sees a degraded box.
    _CONTENT_VERIFIED="unavailable"
  fi

  # Build + validate the manifest to a temp file. A build failure is FATAL:
  # the stamp is withheld so this box is never reported "current" without a manifest.
  if ! python3 -c "
import json, sys
data = {
    'version': '${ONBOARDING_VERSION}',
    'src_git_sha': '${SRC_GIT_SHA:-unknown}',
    'src_from_zip': bool(${SRC_FROM_ZIP:-0}),
    'tree_sha': '${_TREE_SHA:-unknown}',
    'content_verified': '${_CONTENT_VERIFIED}',
    'installed_at': '${_NOW_ISO}',
    'skills': {${_SKILLS_JSON}},
    'activation': {
        'deptAgents': '${_D5_DEPT_STATE:-skipped}',
        'deptAgentCount': ${_D5_AGENT_COUNT:-0},
        'skillVerifyGate': '${ONBOARDING_GATE_OK:-pending-resume-cron}'
    }
}
with open('${_MANIFEST_TMP}', 'w') as f:
    json.dump(data, f, indent=2)
    f.write('\n')
"; then
    rm -f "$_MANIFEST_TMP"
    echo ""
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    echo "  A3 MANIFEST-WRITE FAILED — version stamp NOT written."
    echo "  Could not build the content-manifest companion file (python3 error)."
    echo "  The stamp is withheld so this box is never reported 'current' without a"
    echo "  matching manifest. Re-run update-skills.sh to retry."
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi

  # Commit the manifest atomically. A commit failure is FATAL for the same reason.
  if ! mv "$_MANIFEST_TMP" "$SKILLS_DIR/.onboarding-content-manifest.json"; then
    rm -f "$_MANIFEST_TMP"
    echo ""
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    echo "  A3 MANIFEST-COMMIT FAILED — version stamp NOT written."
    echo "  Could not move the content-manifest into $SKILLS_DIR. Stamp withheld."
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi

  # Post-write re-assertion: re-read and confirm tree_sha persisted intact. If the
  # manifest we just wrote is unreadable or diverged, the active dir was modified
  # mid-write — abort with the stamp STILL withheld.
  _RECHECK_TREE=$(python3 -c "import json; d=json.load(open('$SKILLS_DIR/.onboarding-content-manifest.json')); print(d.get('tree_sha',''))" 2>/dev/null || echo "")
  if [ "$_RECHECK_TREE" != "$_TREE_SHA" ]; then
    echo ""
    echo "  A3 POST-WRITE ASSERTION FAILED: tree_sha in manifest does not match what was just written."
    echo "  Expected: $_TREE_SHA  Found: ${_RECHECK_TREE:-<unreadable>}"
    echo "  Active dir may have been modified during the write — aborting (stamp withheld)."
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi

  # Manifest is committed and validated. NOW write the version stamp as the LAST
  # artifact — ordering guarantees a box is never stamped-without-manifest (the
  # exact false-"done" condition this fix eliminates).
  echo "$ONBOARDING_VERSION" > "$SKILLS_DIR/.onboarding-version"

  # Sync version marker to legacy locations if they exist.
  #
  # Bug E (superseded 2026-12-11, round 6 M4): $HOME/.openclaw/onboarding was
  # DELIBERATELY EXCLUDED here because nothing refreshed its CONTENT — it was
  # written once by install.sh and froze (Monique: skill 61 stuck at v1.0.0,
  # Oct 20, while the live skill ran v1.1.6; agents read stale code from it).
  # The fix is to actually refresh it, not to keep excluding it: below, every
  # numbered skill dir ALREADY PRESENT under the sibling onboarding tree is
  # wholesale-replaced from the bundle ($ONBOARDING_DIR, still on disk here),
  # the same pattern the live skills copy uses. The dir is never created,
  # client state elsewhere in the tree is never deleted, and the tree's
  # .onboarding-version stamp is written ONLY with its refreshed content.
  #
  # (Array, not a bare word -- keeps this extensible without a shellcheck
  # SC2066 "loop will only run once" false-flag on a single-element list.)
  # R6: the same legacy master-files dir also holds a CHANGELOG.md copy that no
  # roll ever refreshed (boxes froze at v11.18.3). Refresh it WHEN the dir
  # exists (never create the dir); the bundle is still on disk at this point.
  if [ -d "$HOME/Downloads/openclaw-master-files" ] && [ -f "$ONBOARDING_DIR/CHANGELOG.md" ]; then
    cp -p "$ONBOARDING_DIR/CHANGELOG.md" "$HOME/Downloads/openclaw-master-files/CHANGELOG.md" 2>/dev/null \
      && echo "  ✓ CHANGELOG.md refreshed in openclaw-master-files" || true
  fi
  # Round-6 M4: refresh the sibling onboarding copy's skill trees from the
  # bundle so agents never read a frozen skill (61-loop-protection-system
  # v1.0.0 vs installed v1.1.6 on Monique). Only numbered skill dirs already
  # present are replaced; the onboarding dir is never created, and nothing
  # outside those skill dirs is touched. Non-fatal: a failed refresh leaves
  # the old tree and its old stamp honest.
  _ONB_COPY="$(dirname "$SKILLS_DIR")/onboarding"
  if [ -d "$_ONB_COPY" ] && [ -d "$ONBOARDING_DIR" ]; then
    _ONB_REFRESHED=0
    for _oskill in "$_ONB_COPY"/[0-9]*; do
      [ -d "$_oskill" ] || continue
      _oname="${_oskill##*/}"
      case "$_oname" in *ARCHIVED*) continue ;; esac
      [ -d "$ONBOARDING_DIR/$_oname" ] || continue
      _otmp="${_ONB_COPY}/.${_oname}.refresh-$$"
      if rm -rf "$_otmp" 2>/dev/null && cp -R "$ONBOARDING_DIR/$_oname" "$_otmp" 2>/dev/null \
         && rm -rf "$_oskill" 2>/dev/null && mv "$_otmp" "$_oskill" 2>/dev/null; then
        _ONB_REFRESHED=$((_ONB_REFRESHED + 1))
      else
        rm -rf "$_otmp" 2>/dev/null || true
      fi
    done
    if [ "$_ONB_REFRESHED" -gt 0 ]; then
      printf '%s\n' "$ONBOARDING_VERSION" > "$_ONB_COPY/.onboarding-version" 2>/dev/null || true
      echo "  ✓ onboarding copy refreshed ($_ONB_REFRESHED skill tree(s) from bundle)"
    fi
  fi
  _LEGACY_MARKERS=(
    "$HOME/Downloads/openclaw-master-files/.onboarding-version"
  )
  for _LEGACY_MARKER in "${_LEGACY_MARKERS[@]}"; do
    if [ -f "$_LEGACY_MARKER" ]; then
      echo "$ONBOARDING_VERSION" > "$_LEGACY_MARKER" 2>/dev/null || true
    fi
  done

  # Secondary check: verify the stamp was physically written (defense-in-depth)
  VERIFY_VER=$(cat "$SKILLS_DIR/.onboarding-version" 2>/dev/null | tr -d '[:space:]')
  if [ "$VERIFY_VER" != "$ONBOARDING_VERSION" ]; then
    echo ""
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    echo "  FAILURE: active skills dir was NOT updated!"
    echo "  Expected version : $ONBOARDING_VERSION"
    echo "  Found version    : ${VERIFY_VER:-<missing>}"
    echo "  Active dir       : $SKILLS_DIR"
    echo "  The running agent is still on the OLD skills."
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi
  VERIFY_SKILL_COUNT=$(ls -d "$SKILLS_DIR"/[0-9]*/ 2>/dev/null | wc -l | tr -d ' ')
  if [ "$VERIFY_SKILL_COUNT" -eq 0 ]; then
    echo ""
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    echo "  FAILURE: no skill folders found in active dir after update!"
    echo "  Active dir : $SKILLS_DIR"
    echo "  The running agent is still on the OLD skills."
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"
    exit 1
  fi

  # v14.24.0: Persist hooks/ library before temp-clone is removed.
  # lib-ceo-tool-gate.sh is resolved from ~/.openclaw/hooks/ (or
  # /data/.openclaw/hooks/ on VPS) after the temp clone is gone. Without this,
  # update-only boxes keep the pre-#398/#403 gate library until the next full
  # install.
  # NOTE 2026-08-05: lib-ceo-consent.sh used to be the other consumer named here.
  # It and ceo-intent-gate.sh were DELETED with the intent-gate removal, and the
  # copy below never prunes — see the UN-WIRE block right after it, which deletes
  # those two stale files from already-wired boxes.
  _OC_HOOKS_DEST="$HOME/.openclaw/hooks"
  [ -d "/data/.openclaw" ] && _OC_HOOKS_DEST="/data/.openclaw/hooks"
  mkdir -p "$_OC_HOOKS_DEST" 2>/dev/null || true
  if [ -d "$EXTRACTED_DIR/hooks" ]; then
    # Bug F: the old top-level `hooks/*.sh` glob was non-recursive (silently
    # dropped anything under a subdirectory) and always printed a bare ✓
    # regardless of whether the copy actually succeeded (`|| true` swallowed
    # the failure). Recursive copy of hooks/'s CONTENTS via the trailing
    # `/.` so subdirectories survive, and gate the ✓ on the copy's own exit
    # code -- advisory only, still never fails the roll.
    if cp -Rf "$EXTRACTED_DIR/hooks/." "$_OC_HOOKS_DEST/" 2>/dev/null; then
      find "$_OC_HOOKS_DEST" -type f -name '*.sh' -exec chmod +x {} + 2>/dev/null || true
      echo "  ✓ hooks/ library persisted to $_OC_HOOKS_DEST"
    else
      echo "  ✗ hooks/ library copy FAILED (source: $EXTRACTED_DIR/hooks, dest: $_OC_HOOKS_DEST) — advisory, does not fail the roll"
    fi
  fi

  # cc-compat.json: the Command Center release this onboarding pins. Skill 32's
  # update-only refresh (below, after $EXTRACTED_DIR is gone) deploys exactly
  # that release, reading $SKILLS_DIR/cc-compat.json; a copy left from an older
  # release would pin an old Command Center.
  if [ -f "$EXTRACTED_DIR/cc-compat.json" ] && cp -f "$EXTRACTED_DIR/cc-compat.json" "$SKILLS_DIR/cc-compat.json" 2>/dev/null; then
    echo "  ✓ cc-compat.json refreshed in $SKILLS_DIR"
  else
    echo "  ✗ cc-compat.json not refreshed in $SKILLS_DIR — the Command Center refresh will refuse an unresolvable pin" >&2
  fi

  # ---- BEGIN gateway-watchdog converge ----
  # (tests/unit/roll-converges-gateway-watchdog.test.sh extracts this block
  #  verbatim between these two anchors and drives it. Keep the anchors.)
  #
  # CONVERGE: Mac SERVICE self-heal + gateway-health watchdog (no sudo).
  #
  # THE DEFECT THIS CLOSES. platform/mac/service-selfheal/install-service-remediate.sh
  # lays down remediate.sh, gateway-health-watchdog.sh and the
  # com.openclaw.service-remediate LaunchAgent that drives them every 5 minutes.
  # Before this block, only install.sh (first-time onboarding) and
  # 38-conversational-ai-system/scripts/14-install-cloudflared-service.sh ever
  # ran it. The fleet roll, which is the only thing that touches every box on
  # every release, never did. So a box onboarded before that installer shipped,
  # or one whose LaunchAgent was booted out and never re-bootstrapped, rolls
  # forever with no safety net over a dark gateway.
  #
  # That matters because a detached OpenClaw upgrade STOPS the gateway
  # LaunchAgent for the whole update and only restarts it if the update
  # finishes. Measured on Mac fleet boxes: 10 to 20 minutes routinely, one box
  # spent 8 minutes inside a single git clone, and a third stalled outright and
  # sat dark for about two hours with nothing restarting it.
  #
  # CONVERGENCE, NOT INSTALLATION. When remediate.sh and gateway-watchdog.sh on
  # disk already match this bundle byte for byte, the plist exists, and the
  # LaunchAgent is loaded, nothing is touched and the roll prints
  # already-current. Otherwise the installer runs (it is itself fully
  # idempotent) and the roll prints installed.
  #
  # SCOPE. Mac login user only. Skipped inside a container, on a VPS, and when
  # running as root: com.openclaw.service-remediate is a per-user GUI-domain
  # LaunchAgent, and gui/0 is not the client's session. The VPS equivalent is
  # platform/vps/service-selfheal/install-host-watchdog-cron.sh, which an
  # operator runs on the Docker host.
  #
  # FAIL-SOFT BY CONSTRUCTION. Every failure path prints state=warn and returns.
  # It never fails the roll and never withholds the version stamp. No
  # declaration key is involved: the rescue-tunnel converge this mirrors
  # registers none either, because both artifacts are launchd jobs keyed by
  # their own Label, not `openclaw cron` jobs keyed by a declaration key.
  _GWWD_STATE="skipped-not-mac"
  _GWWD_WHY=""
  if [ "${OPENCLAW_PLATFORM:-}" != "mac" ]; then
    _GWWD_WHY="platform=${OPENCLAW_PLATFORM:-unknown}"
  elif [ -d "/data/.openclaw" ]; then
    _GWWD_WHY="container: /data/.openclaw is present, so this is not a login-user Mac"
  elif [ "$(id -u)" = "0" ]; then
    _GWWD_WHY="running as root; the self-heal is a per-user GUI LaunchAgent and gui/0 is not the client session"
  else
    _SELFHEAL_DIR="$EXTRACTED_DIR/platform/mac/service-selfheal"
    _SELFHEAL_INSTALLER="$_SELFHEAL_DIR/install-service-remediate.sh"
    if [ ! -f "$_SELFHEAL_INSTALLER" ]; then
      _GWWD_STATE="warn"
      _GWWD_WHY="installer not in this bundle ($_SELFHEAL_INSTALLER); older onboarding bundle"
    else
      # $EXTRACTED_DIR is removed at Cleanup a few hundred lines below, so stage
      # a persistent copy. Without it the remedy line in the warn case would
      # name a path that no longer exists by the time anyone reads the log.
      _GWWD_STAGED_DIR="$OC_CONFIG/scripts/service-selfheal"
      mkdir -p "$_GWWD_STAGED_DIR" 2>/dev/null || true
      # mac-app-check.sh is staged too: order P3 runs it after every gateway restart, and the staged copy
      # outlives $EXTRACTED_DIR (removed at Cleanup) so the restart path always has it.
      for _gwwd_f in install-service-remediate.sh remediate.sh gateway-health-watchdog.sh com.openclaw.service-remediate.plist.template mac-app-check.sh; do
        if [ -f "$_SELFHEAL_DIR/$_gwwd_f" ]; then
          cp -f "$_SELFHEAL_DIR/$_gwwd_f" "$_GWWD_STAGED_DIR/$_gwwd_f" 2>/dev/null || true
        fi
      done
      chmod +x "$_GWWD_STAGED_DIR"/*.sh 2>/dev/null || true

      _GWWD_SVC_DIR="$HOME/.openclaw/service-env"
      _GWWD_PLIST="$HOME/Library/LaunchAgents/com.openclaw.service-remediate.plist"
      if cmp -s "$_SELFHEAL_DIR/remediate.sh" "$_GWWD_SVC_DIR/remediate.sh" \
         && cmp -s "$_SELFHEAL_DIR/gateway-health-watchdog.sh" "$_GWWD_SVC_DIR/gateway-watchdog.sh" \
         && [ -f "$_GWWD_PLIST" ] \
         && launchctl print "gui/$(id -u)/com.openclaw.service-remediate" >/dev/null 2>&1; then
        _GWWD_STATE="already-current"
        _GWWD_WHY="remediate.sh and gateway-watchdog.sh match this bundle and com.openclaw.service-remediate is loaded"
      elif bash "$_SELFHEAL_INSTALLER" >>"$LOG_FILE" 2>&1; then
        _GWWD_STATE="installed"
        _GWWD_WHY="com.openclaw.service-remediate every 300s; gateway-watchdog.sh in $_GWWD_SVC_DIR"
      else
        _GWWD_STATE="warn"
        _GWWD_WHY="install-service-remediate.sh returned non-zero (see $LOG_FILE); re-run by hand: bash $_GWWD_STAGED_DIR/install-service-remediate.sh"
      fi
    fi
  fi
  if [ -n "$_GWWD_WHY" ]; then
    echo "  [GATEWAY-WATCHDOG] state=$_GWWD_STATE ($_GWWD_WHY)"
  else
    echo "  [GATEWAY-WATCHDOG] state=$_GWWD_STATE"
  fi
  # ---- END gateway-watchdog converge ----

  # ----------------------------------------------------------
  # LAYER E: Mac RESCUE-TUNNEL reboot-stale watchdog + sshd enable (root).
  #
  # Mirrors the install.sh block of the same name. It lives HERE, before the
  # "# Cleanup" rm -rf of the temp clone, because the installer and the
  # watchdog it lays down are repo artifacts under platform/mac/ and are gone
  # the moment that clone is removed.
  #
  # The gap: the rescue connector com.blackceo.rescue-<slug> is a SYSTEM-domain
  # daemon installed by an operator runbook. After a reboot it can hold a stale
  # cached edge address and dial an RFC1918 address on port 7844 forever while
  # launchd KeepAlive keeps the useless process alive. Alive is not registered,
  # and no watchdog in this repo saw that state before Layer E. The same reboot
  # sometimes leaves sshd disabled in the launchd system domain.
  #
  # Needs root, so this uses `sudo -n`. Without a passwordless sudo ticket the
  # roll is NOT blocked: it prints the exact one-line command instead.
  # Idempotent and fail-soft. An update must never be the thing that stops.
  # ----------------------------------------------------------
  if [ "${OPENCLAW_PLATFORM:-}" = "mac" ]; then
    HERE_RESCUE_WD_DIR="$EXTRACTED_DIR/platform/mac/tunnel-hardening"
    _RESCUE_WD_INSTALLER="$HERE_RESCUE_WD_DIR/install-rescue-tunnel-watchdog.sh"
    if [ -f "$_RESCUE_WD_INSTALLER" ]; then
      if sudo -n true 2>/dev/null; then
        if sudo -n bash "$_RESCUE_WD_INSTALLER" >>"$LOG_FILE" 2>&1; then
          echo "  ✓ rescue-tunnel reboot-stale watchdog installed (com.blackceo.rescue-tunnel-watchdog, every 120s)"
        else
          echo "  ⚠ rescue-tunnel watchdog install returned non-zero (see $LOG_FILE); advisory, does not fail the roll"
        fi
      else
        # The installer lives in the temp clone, which is removed at Cleanup, so
        # stage a persistent copy the client can actually run afterwards.
        _RESCUE_WD_STAGED="$OC_CONFIG/scripts/install-rescue-tunnel-watchdog.sh"
        mkdir -p "$OC_CONFIG/scripts" 2>/dev/null || true
        if cp -f "$HERE_RESCUE_WD_DIR/rescue-tunnel-watchdog.sh" "$OC_CONFIG/scripts/rescue-tunnel-watchdog.sh" 2>/dev/null \
           && cp -f "$HERE_RESCUE_WD_DIR/com.blackceo.rescue-tunnel-watchdog.plist.template" "$OC_CONFIG/scripts/com.blackceo.rescue-tunnel-watchdog.plist.template" 2>/dev/null \
           && cp -f "$_RESCUE_WD_INSTALLER" "$_RESCUE_WD_STAGED" 2>/dev/null; then
          chmod +x "$_RESCUE_WD_STAGED" "$OC_CONFIG/scripts/rescue-tunnel-watchdog.sh" 2>/dev/null || true
          echo "  ℹ rescue-tunnel watchdog NOT installed: no passwordless sudo on this box (the roll continues normally)."
          echo "    Run this ONE command here, entering your own password:"
          echo "      sudo bash $_RESCUE_WD_STAGED"
        else
          echo "  ℹ rescue-tunnel watchdog NOT installed: no passwordless sudo, and the installer could not be staged for a later manual run."
          echo "    Re-run install.sh on this box, which offers the same step."
        fi
      fi
    else
      echo "  ℹ rescue-tunnel watchdog installer not in this bundle; skipping (older onboarding bundle, harmless)"
    fi
  fi

  # ----------------------------------------------------------
  # UN-WIRE the removed CEO intent-gate (2026-08-05, Trevor).
  #
  # The hook staging above is COPY-ONLY: `cp -Rf .../hooks/. "$_OC_HOOKS_DEST/"`
  # never prunes. So deleting hooks/ceo-intent-gate.sh and hooks/lib-ceo-consent.sh
  # from the REPO uninstalls NOTHING from a box that is already wired — the stale
  # files keep sitting in ~/.openclaw/hooks/ and, worse, the PreToolUse entry in
  # ~/.claude/settings.json keeps INVOKING them. That is precisely the write-deny
  # loop that ate two weeks of Telegram messages. Removing the installer is not
  # the same as uninstalling; a box has to be actively un-wired.
  #
  # Idempotent (a clean box changes nothing and prints nothing actionable) and
  # strictly NON-FATAL — an un-wire failure must never fail a roll.
  # ----------------------------------------------------------
  for _stale in ceo-intent-gate.sh lib-ceo-consent.sh; do
    for _stale_path in "$_OC_HOOKS_DEST/$_stale" "$_OC_HOOKS_DEST/$_stale".bak-*; do
      if [ -e "$_stale_path" ]; then
        if rm -f "$_stale_path"; then
          echo "  ✓ un-wired: removed stale $(basename "$_stale_path") from $_OC_HOOKS_DEST"
        else
          echo "  ⚠ could not remove $_stale_path — advisory, does not fail the roll"
        fi
      fi
    done
  done
  # NOTE on hooks/lib-ceo-tool-gate.sh — deliberately KEPT, not deleted.
  # It is NOT the loop: the loop was the PreToolUse hook (ceo-intent-gate.sh)
  # plus a non-empty production deny. The lib is now an EMPTY-DENY SHIM
  # (CEO_GATE_DENY_TOOLS=()) that still supplies two things nobody asked to
  # remove: CEO_GATE_ALLOW_TOOLS (a GRANT list, the opposite of a gate) and
  # CEO_GATE_MCP_PROVIDERS (the GHL MCP deny-by-provider, a separate brake that
  # keeps the router out of client CRM). scripts/grant-ceo-consent.sh sources it,
  # so deleting it would break that script for the second time in one change.
  # Its empty array is `set -u`-safe via the "${arr[*]:-}" guards in
  # ceo_gate_tools() — proven under /bin/bash 3.2.57, which is what the fleet runs.
  #
  # Residual production deny on the router: a box rolled BEFORE the retirement can
  # still carry write/edit/apply_patch in agents.list[].tools.deny. Nothing else
  # in this roll removes it (the stampers only ADD), so it is cleared here.
  # Claude settings: BOTH settings.json and settings.local.json are checked.
  for _cs in "${CLAUDE_SETTINGS_FILE:-$HOME/.claude/settings.json}" \
             "$HOME/.claude/settings.local.json"; do
    [ -f "$_cs" ] || continue
    CEO_UNWIRE_SETTINGS="$_cs" python3 <<'PY' || echo "  ⚠ ceo-intent-gate un-wire from $(basename "$_cs") FAILED — advisory, does not fail the roll"
import json, os, shutil, sys, time

path = os.environ["CEO_UNWIRE_SETTINGS"]
TARGET = "ceo-intent-gate.sh"
try:
    with open(path) as _f:
        cfg = json.load(_f)
except Exception as _e:
    print("  ⚠ settings.json unreadable or not JSON (%s) — left untouched" % _e)
    sys.exit(0)

hooks = cfg.get("hooks")
if not isinstance(hooks, dict):
    sys.exit(0)
pre = hooks.get("PreToolUse")
if not isinstance(pre, list):
    sys.exit(0)

removed = 0
new_pre = []
for group in pre:
    if not isinstance(group, dict):
        new_pre.append(group)
        continue
    # Flat form: the entry itself is the command hook.
    if TARGET in str(group.get("command", "")):
        removed += 1
        continue
    # Nested/matcher form: {"matcher": ..., "hooks": [{"command": ...}, ...]}
    inner = group.get("hooks")
    if isinstance(inner, list):
        kept = [h for h in inner
                if TARGET not in str(h.get("command", "") if isinstance(h, dict) else h)]
        dropped = len(inner) - len(kept)
        if dropped:
            removed += dropped
            if not kept:
                # the matcher group existed only to run the removed hook
                continue
            group = dict(group)
            group["hooks"] = kept
    new_pre.append(group)

if not removed:
    sys.exit(0)

if new_pre:
    hooks["PreToolUse"] = new_pre
else:
    hooks.pop("PreToolUse", None)
if not hooks:
    cfg.pop("hooks", None)

# Atomic write + timestamped backup: this is the user's live Claude settings.
_bak = "%s.bak.ceo-unwire-%s" % (path, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
shutil.copy2(path, _bak)
_tmp = path + ".tmp.ceo-unwire"
with open(_tmp, "w") as _f:
    json.dump(cfg, _f, indent=2)
    _f.write("\n")
    _f.flush()
    os.fsync(_f.fileno())
os.replace(_tmp, path)
print("  ✓ un-wired: removed %d ceo-intent-gate PreToolUse entr%s from %s (backup: %s)"
      % (removed, "y" if removed == 1 else "ies", path, os.path.basename(_bak)))
PY
  done

  # Clear any RESIDUAL production deny left on the router by a pre-retirement roll.
  if [ -f "$OC_JSON" ]; then
    CEO_UNWIRE_OC_JSON="$OC_JSON" python3 <<'PY' || echo "  ⚠ residual CEO production-deny sweep FAILED — advisory, does not fail the roll"
import json, os, shutil, sys, time

path = os.environ["CEO_UNWIRE_OC_JSON"]
# The retired gate's production tools. GHL MCP globs are NOT in this set — that
# deny is a separate, still-wanted brake and must survive untouched.
RETIRED = {"write", "edit", "apply_patch", "browser", "canvas", "image", "process"}
ROUTER_IDS = {"main", "dept-ceo", "ceo", "master-orchestrator",
              "dept-master-orchestrator", "dept-executive-office"}

try:
    with open(path) as _f:
        cfg = json.load(_f)
except Exception as _e:
    print("  ⚠ openclaw.json unreadable or not JSON (%s) — left untouched" % _e)
    sys.exit(0)

def _is_router(ag):
    if not isinstance(ag, dict):
        return False
    if ag.get("is_master") is True:
        return True
    if isinstance(ag.get("role"), str) and ag["role"].strip().lower() == "router":
        return True
    return ag.get("id") in ROUTER_IDS

cleared = []
agents = (cfg.get("agents") or {}).get("list") or []
targets = [a for a in agents if _is_router(a)]
# agents.defaults can carry the same poison.
_defaults = (cfg.get("agents") or {}).get("defaults")
if isinstance(_defaults, dict):
    targets.append(_defaults)

for ag in targets:
    t = ag.get("tools")
    if not isinstance(t, dict) or not isinstance(t.get("deny"), list):
        continue
    keep = [x for x in t["deny"] if x not in RETIRED]
    if len(keep) != len(t["deny"]):
        gone = sorted(set(t["deny"]) - set(keep))
        if keep:
            t["deny"] = keep
        else:
            t.pop("deny", None)
        cleared.append("%s:[%s]" % (ag.get("id", "agents.defaults"), ",".join(gone)))

if not cleared:
    sys.exit(0)

_bak = "%s.bak.ceo-unwire-%s" % (path, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
shutil.copy2(path, _bak)
_tmp = path + ".tmp.ceo-unwire"
with open(_tmp, "w") as _f:
    json.dump(cfg, _f, indent=2)
    _f.write("\n")
    _f.flush()
    os.fsync(_f.fileno())
os.replace(_tmp, path)
print("  ✓ un-wired: cleared the retired CEO production deny from %s (backup: %s)"
      % ("; ".join(cleared), os.path.basename(_bak)))
PY
  fi

  # Cleanup
  rm -rf "$TEMP_EXTRACT" "$TEMP_ZIP"

  # ----------------------------------------------------------
  # FIX 1: VERIFICATION GATE -- run the gate on EVERY non-archived skill.
  # A skill counts INSTALLED only if (a) openclaw skills info shows it,
  # (b) its CORE_UPDATES sentinel is present (if it ships one), and (c) its
  # qc-*.sh exits 0 (if it ships one). We DO NOT claim "installed/onboarded"
  # for un-registered skills. The "complete" Telegram below is CONDITIONAL on
  # this gate. ONBOARDING_GATE_OK / _SUMMARY drive the honest report.
  # ----------------------------------------------------------
  # ----------------------------------------------------------
  # LEAN BOOTSTRAP — pointerize managed blocks before the gate runs.
  #
  # wire_core_updates() above appends each skill's CORE_UPDATES text in full
  # between <!-- BEGIN skill:NN:target --> markers, and its sentinel guard makes
  # every later roll a no-op — so once a block is in AGENTS.md at full length it
  # stays there, and AGENTS.md is re-billed to the model on EVERY turn. Sweeping
  # here (rather than only in apply-fleet-standards.sh) means a block wired by
  # THIS roll is compact by the END of this roll, not one roll later.
  #
  # Non-fatal by design: a failure leaves a correct, merely larger AGENTS.md,
  # which must never fail an update.
  if [ -f "$_SCRIPT_DIR/scripts/bootstrap-pointerize.py" ] && [ -n "${OC_WS_RESOLVED:-}" ]; then
    # shellcheck source=/dev/null
    [ -f "$_SCRIPT_DIR/scripts/lib-bootstrap-pointer.sh" ] && . "$_SCRIPT_DIR/scripts/lib-bootstrap-pointer.sh"
    if command -v bp_mode >/dev/null 2>&1 && [ "$(bp_mode)" != "full" ]; then
      for _bp_f in AGENTS.md TOOLS.md MEMORY.md; do
        [ -f "$OC_WS_RESOLVED/$_bp_f" ] || continue
        # K4 (Dec 12 mac4): skill-70's wire owns its OWN block (full text,
        # rewritten every roll while its cron installer keeps failing --
        # that rewrite is exactly what made the canonical AGENTS.md diverge
        # from its department copies and rotate .bak-unify backups). The
        # sweep must not pointerize a block another writer rewrites full:
        # pointerize -> wire-expands -> link-shared sees divergence every
        # roll. Skip it here; wire.sh itself accepts the pointer form as
        # current when the REF zone carries the desired text (see wire.sh).
        python3 "$_SCRIPT_DIR/scripts/bootstrap-pointerize.py" sweep \
          --bootstrap "$OC_WS_RESOLVED/$_bp_f" \
          --skip 'skill:70-lean-core-file-system:' \
          --ref-file "$(bp_reference_for "$_bp_f")" >/dev/null 2>&1 \
          && echo "  ✓ lean-bootstrap: $_bp_f pointerized (full text in $(bp_reference_for "$_bp_f"))" \
          || true
      done
      unset _bp_f
    fi
  fi

  ONBOARDING_GATE_OK="unknown"
  ONBOARDING_GATE_SUMMARY=""
  if command -v obs_verify_skill >/dev/null 2>&1; then
    echo ""
    echo "  Running the per-skill VERIFICATION GATE (skills info + CORE_UPDATES sentinel + qc-*.sh)..."
    for _gskill in "$SKILLS_DIR"/[0-9]*/; do
      [ -d "$_gskill" ] || continue
      _gname="$(basename "$_gskill")"
      case "$_gname" in *ARCHIVED*) continue ;; esac
      oc_skill_is_client_made "$_gname" && continue   # the client's own skill: not verified, not in the gate
      # INF002: per-skill QC deadline override. Skill 06 (ghl-install-pages) QC runs live
      # builder checks and legitimately needs 10 minutes; every other skill keeps the
      # default (OBS_QC_TIMEOUT_SECONDS, else 180 s) so a hung QC still cannot stall the roll.
      _g_qc_to="${OBS_QC_TIMEOUT_SECONDS:-}"
      case "$_gname" in 06-ghl-install-pages) _g_qc_to=600 ;; esac
      if _greason="$(OBS_QC_TIMEOUT_SECONDS="$_g_qc_to" obs_verify_skill "$_gname" "$SKILLS_DIR")"; then
        echo "    ✓ verified-installed: $_gname"
      else
        echo "    ✗ NOT verified: $_gname -- ${_greason}"
      fi
    done
    ONBOARDING_GATE_SUMMARY="$(obs_gate_summary "$SKILLS_DIR" 2>/dev/null | grep '^GATE-HUMAN:' | sed 's/^GATE-HUMAN: //' || true)"
    if obs_gate_summary "$SKILLS_DIR" >/dev/null 2>&1; then
      ONBOARDING_GATE_OK="yes"
    else
      ONBOARDING_GATE_OK="no"
    fi
  else
    echo "  ⚠ verification gate unavailable (onboarding-state.sh not sourced) -- cannot honestly verify; will report file-sync only."
  fi

  echo ""
  echo "============================================"
  if [ "$ONBOARDING_GATE_OK" = "yes" ]; then
    echo "   Skills updated AND verified-installed."
  elif [ "$ONBOARDING_GATE_OK" = "no" ]; then
    echo "   Skills FILE-SYNCED to disk -- NOT all verified-installed yet."
    echo "   ${ONBOARDING_GATE_SUMMARY:-(gate summary unavailable)}"
    echo "   (The onboarding-resume cron will re-fire wiring + QC until all pass.)"
  else
    echo "   Skills file-synced to disk (verification gate did not run)."
  fi
  echo "   Version: $ONBOARDING_VERSION"
  echo "   Location: $SKILLS_DIR"
  echo "   Files on disk: $VERIFY_SKILL_COUNT skill folders confirmed in active dir"
  SKILLS_CLIENT_EXTRA="$(oc_count_client_skills "$SKILLS_DIR")"
  echo "   skills_client_extra: ${SKILLS_CLIENT_EXTRA} client-made skill folder(s) left untouched (not counted against installed-vs-expected)"
  if [ -n "$ONLY_SKILLS" ]; then
    echo "   Mode: SELECTIVE -- only [$ONLY_SKILLS]"
    echo "   Skipped: $SKIPPED_COUNT other skills (not in --only list)"
  fi
  echo "============================================"

  # Mark the check timestamp so the catchup logic in future runs is accurate
  date -u +%Y-%m-%dT%H:%M:%SZ > "$SKILLS_DIR/.last-update-check" 2>/dev/null || true

  # ----------------------------------------------------------
  # U001-U003 SUNDAY TIMEZONE UNIFICATION (2026-07-23)
  #
  # Before this fix, two mechanisms could fire concurrently at 03:00 on
  # ET boxes: (a) a system crontab entry `0 3 * * 0` running in the
  # system's LOCAL timezone, and (b) this OpenClaw cron entry running in
  # America/New_York.  On ET they collided; on PT/UTC they did not
  # collide, but the inconsistency was a latent bug.
  #
  # Resolution:
  #   - U001's retire_legacy_sunday_crontab removes the system crontab
  #     entry via mutex, so cron(8) no longer fires any Sunday update on
  #     any box.
  #   - U003 confirms that the OpenClaw cron below is the ONE surviving
  #     mechanism, with an EXPLICIT America/New_York timezone.
  #
  #   Single mechanism -> no collision, deterministic timezone, and the
  #   self-heal heal_weekly_cron_updater (defined above at line 1468)
  #   repoints any stale on-disk cron scripts to the canonical root
  #   updater URL, so every box converges to this same path.
  #
  #   If the crontab is ever re-added (new box provision, operator manual
  #   edit), the U001-U003 duplicate-detection gate below calls
  #   retire_legacy_sunday_crontab to remove it again and WARNs the owner.
  #
  # ----------------------------------------------------------
  # U001-U003 DUPLICATE-DETECTION GATE: even though retire_legacy_sunday_crontab
  # runs at main() entry (above), someone could re-add a legacy Sunday crontab
  # entry after the lock is taken but before this cron registration. Re-detect
  # and re-retire to guarantee no collision at 03:00 ET on Sunday.
  # ----------------------------------------------------------
  if detect_legacy_sunday_crontab; then
    echo "  [crontab] WARNING: legacy Sunday '0 3 * * 0' crontab entry detected during update path — re-retiring"
    retire_legacy_sunday_crontab
  fi

  # Ensure the Sunday weekly update-check cron exists (idempotent)
  # Existing clients on pre-v9.2.0 won't have it; running the updater
  # backfills it.
  # ----------------------------------------------------------
  # JSON-exact cron presence check (fix/industry-gate-and-idempotent-crons):
  # `weekly-onboarding-update` is 24 chars — over the ~22-char threshold at
  # which `openclaw cron list`'s TEXT TABLE truncates names — so a text-grep
  # presence gate here false-negatives and re-adds a duplicate on every update
  # run (the same defect confirmed in Skill 39 / Skill 38's own registrars; see
  # shared-utils/cron-lib.sh). Sourced with an inline fallback so this update
  # pass never depends on a specific working directory.
  command -v oc_cron_present >/dev/null 2>&1 || {
    _lib_cron_present_uskl="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/shared-utils/cron-lib.sh"
    if [ -f "$_lib_cron_present_uskl" ]; then
      # shellcheck source=/dev/null
      source "$_lib_cron_present_uskl"
    fi
  }
  command -v oc_cron_present >/dev/null 2>&1 || oc_cron_present() {
    local _name="$1" _raw
    _raw=$(openclaw cron list --json 2>/dev/null) || return 2
    if command -v jq >/dev/null 2>&1; then
      printf '%s' "$_raw" | jq -e --arg n "$_name" '
        ( if type == "array" then . else .jobs // [] end ) | map(select(.name == $n)) | length > 0
      ' >/dev/null 2>&1
      case $? in 0) return 0;; 1) return 1;; *) return 2;; esac
    fi
    if command -v python3 >/dev/null 2>&1; then
      OC_CRON_RAW="$_raw" python3 - "$_name" 2>/dev/null <<'PYEOF'
import json, os, sys
name = sys.argv[1]
raw = os.environ.get("OC_CRON_RAW", "")
try:
    data = json.loads(raw)
except Exception:
    sys.exit(2)
jobs = data if isinstance(data, list) else data.get("jobs", [])
sys.exit(0 if any(j.get("name") == name for j in jobs) else 1)
PYEOF
      return $?
    fi
    return 2
  }
  # DURABLE TOMBSTONE fallback (fix/industry-gate-and-idempotent-crons,
  # live-VPS finding): fail OPEN (never tombstoned) if shared-utils/cron-lib.sh
  # wasn't found above — never block registration outright over a missing
  # helper file. The real oc_cron_tombstoned (durable file-marker check) is
  # used automatically when the shared lib IS found.
  command -v oc_cron_tombstoned >/dev/null 2>&1 || oc_cron_tombstoned() { return 1; }

  if command -v openclaw >/dev/null 2>&1 && oc_cron_tombstoned "weekly-onboarding-update"; then
    echo "  weekly-onboarding-update is TOMBSTONED (deliberately removed) — NOT re-registering. Un-tombstone: bash scripts/tombstone-cron.sh --remove weekly-onboarding-update"
  elif command -v openclaw >/dev/null 2>&1; then
    #=== BEGIN WEEKLY-CRON-FULL-REGISTRATION-V1 ===
    # Box update schedule (2026-11-02): Tue/Fri/Sun 2:00 AM Eastern as a COMMAND
    # job that runs scripts/weekly-full-update.sh directly -- no model turn, no
    # client message. See oc_box_update_cron_ensure in shared-utils/cron-lib.sh.
    # The agent-prompt registration below runs only when that is unavailable
    # (rc 1 = this OpenClaw has no command jobs, rc 2 = list/create failed).
    command -v oc_box_update_cron_ensure >/dev/null 2>&1 || {
      for _wou_lib in "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/shared-utils/cron-lib.sh" "${SKILLS_DIR:-/nonexistent}/shared-utils/cron-lib.sh"; do
        if [ -f "$_wou_lib" ]; then
          # shellcheck source=/dev/null
          source "$_wou_lib"; break
        fi
      done
    }
    _WOU_CMD_RC=1
    if command -v oc_box_update_cron_ensure >/dev/null 2>&1; then
      oc_box_update_cron_ensure && _WOU_CMD_RC=0 || _WOU_CMD_RC=$?
    fi
    #=== BEGIN WEEKLY-CRON-MESSAGE-REFRESH-V1 ===
    # refresh_weekly_cron_message <job_id> <job_kind> <new_content>
    #
    # THE DRIFT BUG THIS CLOSES (2026-07-30): an EXISTING weekly-onboarding-update
    # cron (the "already installed" branch a few lines below) was never touched
    # again after creation. cron-prompt.txt could gain new RULES -- or drop a
    # pattern this same repo now calls a leak -- forever without a single
    # already-provisioned box ever seeing the change; only a box whose cron was
    # ABSENT, or still carried the old auto-announce wiring, ever got a fresh
    # payload. This function is the missing refresh path: it reads the job's
    # CURRENTLY STORED message via `openclaw cron get`, and only when that
    # differs from the freshly-fetched cron-prompt.txt does it patch the message
    # in place with `openclaw cron edit <id> --message` (or `--system-event` for
    # a systemEvent-kind job) -- confirmed via `openclaw cron edit --help` to be
    # a field-level PATCH ("Edit a cron job (patch fields)"), so schedule, tz,
    # sessionTarget, wakeMode, timeoutSeconds, and delivery are never touched
    # because they are never passed. Deliberately NOT delete+recreate: that would
    # require this function to already know every other field to preserve, and
    # getting even one wrong would silently reset it -- an in-place patch cannot.
    #
    # FAIL-SAFE: every step that can fail (CLI missing, gateway unreachable,
    # malformed JSON, python3 absent, edit rejected) is guarded and logs a
    # SKIP/WARN instead of propagating a nonzero exit -- this function always
    # returns 0 so it can never abort the enclosing `set -euo pipefail` run. A
    # failed refresh leaves the OLD message in place (stale-but-safe), never a
    # blank or partial one.
    command -v refresh_weekly_cron_message >/dev/null 2>&1 || refresh_weekly_cron_message() {
      local _job_id="$1" _job_kind="$2" _new_content="$3"
      if [ -z "$_job_id" ] || [ -z "$_new_content" ]; then
        echo "  [weekly-cron-refresh] SKIP — missing job id or empty new content; nothing changed"
        return 0
      fi
      if ! command -v openclaw >/dev/null 2>&1; then
        echo "  [weekly-cron-refresh] SKIP — openclaw CLI not found; nothing changed"
        return 0
      fi
      local _current_json=""
      _current_json=$(openclaw cron get "$_job_id" 2>/dev/null) || _current_json=""
      if [ -z "$_current_json" ]; then
        echo "  [weekly-cron-refresh] SKIP — could not read current cron job ($_job_id); nothing changed"
        return 0
      fi
      local _current_message=""
      if command -v python3 >/dev/null 2>&1; then
        _current_message=$(OC_CRON_JOB_JSON="$_current_json" python3 - <<'PYEOF' 2>/dev/null
import json, os
raw = os.environ.get("OC_CRON_JOB_JSON", "")
try:
    data = json.loads(raw)
except Exception:
    raise SystemExit(0)
payload = data.get("payload") or {}
msg = payload.get("message")
if msg is None:
    msg = payload.get("systemEvent")
print(msg if isinstance(msg, str) else "", end="")
PYEOF
) || _current_message=""
      fi
      if [ -z "$_current_message" ]; then
        echo "  [weekly-cron-refresh] SKIP — could not parse current message from cron get output; nothing changed"
        return 0
      fi
      if [ "$_current_message" = "$_new_content" ]; then
        echo "  [weekly-cron-refresh] OK — cron-prompt.txt content already current, no rewrite needed"
        return 0
      fi
      local -a _edit_flags=(--message "$_new_content")
      if [ "$_job_kind" = "systemEvent" ]; then
        _edit_flags=(--system-event "$_new_content")
      fi
      if openclaw cron edit "$_job_id" "${_edit_flags[@]}" >/dev/null 2>&1; then
        echo "  [weekly-cron-refresh] DONE — refreshed stale cron message from current cron-prompt.txt (schedule/tz/sessionTarget/delivery untouched -- cron edit patches only the flags passed)"
      else
        echo "  [weekly-cron-refresh] WARN — cron edit rejected/failed; message left as-is (stale but safe), will retry next run"
      fi
      return 0
    }
    #=== END WEEKLY-CRON-MESSAGE-REFRESH-V1 ===

    # W3: collapse pre-existing duplicate weekly-onboarding-update jobs.
    # Command path (oc_box_update_cron_ensure) already removes leftovers; this
    # agent-prompt fallback kept every copy forever and each fired (Monique:
    # x2). Keep first id (the refresh target below), rm extras BY ID (`cron
    # delete --name` does not exist on current CLIs). Best-effort: failures
    # warn and retry next run; the kept job is never touched. $1 = cron list
    # --json text (may be empty/unparseable -> no-op, never guesses).
    _wou_collapse_duplicate_weekly_crons() {
      local _raw="${1:-}" _dup_ids="" _dup_id=""
      [ -n "$_raw" ] || return 0
      command -v python3 >/dev/null 2>&1 || return 0
      command -v openclaw >/dev/null 2>&1 || return 0
      _dup_ids=$(OC_CRON_JSON="$_raw" python3 - <<'PYEOF' 2>/dev/null || true
import json, os
raw = os.environ.get('OC_CRON_JSON', '')
try:
    data = json.loads(raw)
except Exception:
    raise SystemExit(0)
jobs = data if isinstance(data, list) else data.get('jobs', [])
ids = [str(j.get('id')) for j in jobs if isinstance(j, dict) and j.get('name') == 'weekly-onboarding-update' and j.get('id')]
print(" ".join(ids[1:]))
PYEOF
)
      for _dup_id in ${_dup_ids:-}; do
        [ -n "$_dup_id" ] || continue
        if openclaw cron rm "$_dup_id" >/dev/null 2>&1; then
          echo "  [weekly-cron] removed duplicate weekly-onboarding-update job $_dup_id (kept first)"
        else
          echo "  [weekly-cron] WARN could not remove duplicate weekly-onboarding-update job $_dup_id — will retry next run"
        fi
      done
      return 0
    }

    # CRON REWRITE MIGRATION (fix/existing-box-cron-rewrite v14.19.1):
    # Boxes provisioned BEFORE the silent-cron fix (v14.10.2) carry the OLD
    # weekly-onboarding-update cron wired with --announce --channel telegram
    # --to <client-chat-id>.  The scheduler auto-delivers the raw maintenance
    # prompt into the CLIENT's Telegram chat every Sunday — internal operator
    # traffic the client was never meant to see.  A plain "already installed"
    # skip leaves the leaking cron in place.  Fix: detect old delivery wiring
    # via openclaw cron list --json and delete the stale entry so the creation
    # block below always lands the SILENT main-session form.
    if [ "$_WOU_CMD_RC" -ne 0 ] && oc_cron_present "weekly-onboarding-update"; then
      _CRON_HAS_OLD_WIRING=false
      if command -v python3 >/dev/null 2>&1; then
        _OC_RAW_JSON=$(openclaw cron list --json 2>/dev/null) || _OC_RAW_JSON=""
        if [ -n "$_OC_RAW_JSON" ] && \
           OC_CRON_JSON="$_OC_RAW_JSON" python3 - <<'PYEOF' 2>/dev/null
import json, os, sys
raw = os.environ.get('OC_CRON_JSON', '')
try:
    data = json.loads(raw)
except Exception:
    sys.exit(1)
jobs = data if isinstance(data, list) else data.get('jobs', [])
for j in jobs:
    if j.get('name') == 'weekly-onboarding-update':
        dl = j.get('delivery') or {}
        if dl.get('mode') == 'announce' or dl.get('to'):
            sys.exit(0)  # old auto-announce wiring detected
sys.exit(1)
PYEOF
        then
          _CRON_HAS_OLD_WIRING=true
        fi
      fi
      if [ "$_CRON_HAS_OLD_WIRING" = "true" ]; then
        echo "  ↻ Existing weekly-onboarding-update cron has old auto-announce delivery — deleting for silent-form recreate"
        openclaw cron delete --name "weekly-onboarding-update" >/dev/null 2>&1 || true
        # Fall through to creation block below (cron is now absent)
      else
        echo "  ✓ Sunday weekly update-check cron already installed (SILENT — no client auto-announce)"
        _wou_collapse_duplicate_weekly_crons "${_OC_RAW_JSON:-}"
        # Refresh the stored message from the CURRENT cron-prompt.txt so a RULE
        # change in the repo actually reaches a box whose cron already exists --
        # see refresh_weekly_cron_message above; this branch used to be a
        # permanent no-op, the confirmed root cause of the RULE 5.6 drift.
        _WOU_JOB_ID=""
        _WOU_JOB_KIND=""
        if [ -n "${_OC_RAW_JSON:-}" ] && command -v python3 >/dev/null 2>&1; then
          _WOU_ID_KIND=$(OC_CRON_JSON="$_OC_RAW_JSON" python3 - <<'PYEOF' 2>/dev/null
import json, os
raw = os.environ.get('OC_CRON_JSON', '')
try:
    data = json.loads(raw)
except Exception:
    raise SystemExit(0)
jobs = data if isinstance(data, list) else data.get('jobs', [])
for j in jobs:
    if j.get('name') == 'weekly-onboarding-update':
        print("%s\t%s" % (j.get('id', ''), (j.get('payload') or {}).get('kind', '')))
        break
PYEOF
) || _WOU_ID_KIND=""
          IFS=$'\t' read -r _WOU_JOB_ID _WOU_JOB_KIND <<< "$_WOU_ID_KIND" || true
        fi
        if [ -n "$_WOU_JOB_ID" ]; then
          _WOU_PROMPT_TMP="/tmp/openclaw-cron-refresh-check-$$.txt"
          if curl -fsSL --max-time 15 "https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF:-main}/cron-prompt.txt" -o "$_WOU_PROMPT_TMP" 2>/dev/null && [ -s "$_WOU_PROMPT_TMP" ]; then
            refresh_weekly_cron_message "$_WOU_JOB_ID" "$_WOU_JOB_KIND" "$(cat "$_WOU_PROMPT_TMP")"
          else
            echo "  [weekly-cron-refresh] SKIP — could not fetch cron-prompt.txt; nothing changed"
          fi
          rm -f "$_WOU_PROMPT_TMP" 2>/dev/null || true
        else
          echo "  [weekly-cron-refresh] SKIP — could not resolve job id for weekly-onboarding-update; nothing changed"
        fi
      fi
    fi
    # Create cron only when it is absent (never existed, or just deleted above)
    # D10: register only on a definite "absent" (rc 1); rc 2 = cron list unreadable -> unknown, skip
    if [ "$_WOU_CMD_RC" -ne 0 ] && { oc_cron_present "weekly-onboarding-update"; [ $? -eq 1 ]; }; then
      # ── SILENT-OPERATOR-CRON RULE (chore/silent-operator-crons) ───────────
      # weekly-onboarding-update is a MAINTENANCE/update-check cron, NOT an
      # owner-facing announcement. The old form registered it
      # `--session isolated --announce --channel telegram --to <owner-chat>`,
      # so the scheduler AUTO-DELIVERED the raw update-check prompt into the
      # CLIENT chat every Sunday — internal operator traffic the owner was never
      # meant to see (the leak OPERATOR-MAINTENANCE.md forbids). NOTE: the old
      # `isolated + --announce + --channel` shape is ALSO rejected by the gateway
      # on some builds (confirmed live; see 35-social-media-planner/INSTRUCTIONS.md).
      #
      # FIX: register a SILENT main-session agent-message cron — `--agent main
      # --session-target main --light-context` with NO --channel/--to/--announce.
      # The update-check runs in the agent's OWN context (log-only); the agent
      # then decides, via its own deliberate `openclaw message send`, whether to
      # surface an owner-facing "an update is available, may I apply it?" question.
      # Nothing is auto-pushed to the client. No owner target needed, so the old
      # operator-ID resolver/guard is removed entirely. Mirrors install.sh Step 12.
      PROMPT_TMP="/tmp/openclaw-cron-prompt-$$.txt"
      REPO_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF:-main}"
      # Unified repo: same URL for both Mac and VPS platforms
      if curl -fsSL --max-time 15 "${REPO_URL}/cron-prompt.txt" -o "$PROMPT_TMP" 2>/dev/null && [ -s "$PROMPT_TMP" ]; then
        PROMPT_CONTENT=$(cat "$PROMPT_TMP")
        # fix/cron-flag-skew: define the runtime-compatible cron helper on the
        # guaranteed path to the create below (the resume-cron lib that also
        # defines it is sourced inside a conditional block above, so we re-guard
        # it here — its definition wins if already present). Emits the flags the
        # INSTALLED runtime accepts: 2026.6.11+ needs `--session main
        # --system-event`; older CLIs `--session-target main --message`.
        command -v _oc_cron_silent_main >/dev/null 2>&1 || _oc_cron_silent_main() {
          local _name="$1" _agent="$2" _expr="$3" _tz="$4" _prompt="$5"; shift 5
          local _extra=( "$@" ); local _n=${#_extra[@]}
          local _base=( --name "$_name" --agent "$_agent" --cron "$_expr" --tz "$_tz" )
          local _help _modern=0
          _help="$(openclaw cron add --help 2>&1 || true)"
          printf '%s' "$_help" | grep -qE '^[[:space:]]*--session[[:space:]<]' && _modern=1
          local _order _k
          if [ "$_modern" = "1" ]; then _order="modern old"; else _order="old modern"; fi
          for _k in $_order; do
            if [ "$_k" = "modern" ]; then
              [ "$_n" -gt 0 ] && openclaw cron create "${_base[@]}" "${_extra[@]}" --session main --system-event "$_prompt" >/dev/null 2>&1 && return 0
              openclaw cron create "${_base[@]}" --session main --system-event "$_prompt" >/dev/null 2>&1 && return 0
            else
              [ "$_n" -gt 0 ] && openclaw cron create "${_base[@]}" "${_extra[@]}" --session-target main --message "$_prompt" >/dev/null 2>&1 && return 0
              openclaw cron create "${_base[@]}" --session-target main --message "$_prompt" >/dev/null 2>&1 && return 0
            fi
          done
          openclaw cron create "$_expr" "$_prompt" --name "$_name" --agent "$_agent" --tz "$_tz" --session main >/dev/null 2>&1 && return 0
          openclaw cron create "${_base[@]}" --message "$_prompt" --no-deliver >/dev/null 2>&1 && return 0
          return 1
        }
        # Runtime-compatible SILENT main-session cron (fix/cron-flag-skew). The
        # 2026.6.11 runtime rejects `--session-target` and requires
        # `--session main --system-event` for main-session jobs; the old two-branch
        # form only ever emitted `--session-target main --message`, so a rolled box
        # silently installed NO weekly cron. _oc_cron_silent_main probes the CLI,
        # emits the accepted form, and degrades gracefully (never hard-fails).
        _WEEKLY_DESC="Tue/Fri/Sun 2am ET -- SILENT update-check: look for OpenClaw onboarding + command-center updates; ask the owner permission (via your own message send) before applying anything."
        # Register under the box's DEFAULT agent, asked of the runtime. A hard-coded
        # "main" is rejected wherever main is not the default ("sessionTarget main is
        # only valid for the default agent" / "cron job agent is unavailable: main"),
        # and every attempt above swallows that error -- 5 boxes silently had NO
        # Sunday update cron at all (found 2026-11-02).
        _WOU_AGENT="$(openclaw agents list --json 2>/dev/null | python3 -c 'import json,sys
r=sys.stdin.read(); i=min([x for x in (r.find("{"),r.find("[")) if x>=0] or [0]); d=json.loads(r[i:])
a=d if isinstance(d,list) else d.get("agents",[])
print(([x.get("id") for x in a if isinstance(x,dict) and (x.get("default") or x.get("isDefault"))] or [""])[0])' 2>/dev/null || true)"
        [ -n "$_WOU_AGENT" ] || _WOU_AGENT=main
        if _oc_cron_silent_main "weekly-onboarding-update" "$_WOU_AGENT" "${OC_BOX_UPDATE_SCHEDULE:-0 2 * * 0,2,5}" "America/New_York" "$PROMPT_CONTENT" \
             --description "$_WEEKLY_DESC" --exact --light-context --thinking high --timeout-seconds 7200; then
          echo "  ✓ Sunday weekly update-check cron installed (Sundays 3am ET, SILENT main-session — no client auto-announce)"
        else
          echo "  ⚠ Cron install failed -- agent can retry manually (SILENT main-session form)"
        fi
        rm -f "$PROMPT_TMP"
      else
        echo "  ⚠ Could not fetch cron-prompt.txt -- agent can install cron manually later"
      fi
    fi
    #=== END WEEKLY-CRON-FULL-REGISTRATION-V1 ===
  fi

  # ----------------------------------------------------------
  # v12.34.0 (ZHC-EXPERIENCE fix BREAK #1): (RE)INSTALL THE PIPELINE TRIGGER CRONS.
  # The fleet HOT-PATCH path used to register ONLY weekly-onboarding-update — so a
  # box patched only via update-skills.sh got the new Skill 37 files but NO
  # closeout trigger, and silently depended on a prior full install.sh run. This
  # call backfills ALL pipeline trigger crons (workforce-build-resume,
  # interview-nudge, closeout-readiness-watchdog, closeout-resume) idempotently,
  # so files AND triggers now land together on the hot-patch path. Shared
  # registrar — the SAME script install.sh runs at end of run.
  # ----------------------------------------------------------
  echo ""
  echo "  Ensuring pipeline trigger crons (closeout experience triggers — hot-patch parity with install.sh)..."
  # BUG-FIX v13.0.1: this block runs AFTER the "# Cleanup" rm -rf "$TEMP_EXTRACT"
  # that wipes the freshly-pulled clone ($ONBOARDING_DIR/$EXTRACTED_DIR). On the
  # SUCCESS path $ONBOARDING_DIR no longer exists here, so resolve the persistent
  # copy first (stashed to ~/.openclaw/scripts during the install phase, before
  # cleanup). Fall back to the clone path / legacy path for older bundles.
  _PERSIST_SCRIPTS="${OC_PERSISTENT_SCRIPTS_DIR:-}"
  if [ -z "$_PERSIST_SCRIPTS" ]; then
    _PERSIST_SCRIPTS="$HOME/.openclaw/scripts"
    [ -d "/data/.openclaw" ] && _PERSIST_SCRIPTS="/data/.openclaw/scripts"
  fi
  ENSURE_CRONS="$_PERSIST_SCRIPTS/ensure-pipeline-crons.sh"
  [ -f "$ENSURE_CRONS" ] || ENSURE_CRONS="$ONBOARDING_DIR/scripts/ensure-pipeline-crons.sh"
  [ -f "$ENSURE_CRONS" ] || ENSURE_CRONS="$SKILLS_DIR/../onboarding/scripts/ensure-pipeline-crons.sh"
  if [ -f "$ENSURE_CRONS" ]; then
    if bash "$ENSURE_CRONS" >> "$LOG_FILE" 2>&1; then
      echo "  ✓ Pipeline trigger crons asserted (closeout has at least one live trigger)"
    else
      echo "  ⚠ ensure-pipeline-crons.sh returned non-zero — one or more pipeline crons not registered (see $LOG_FILE). Re-run to backfill."
    fi
  else
    echo "  ⚠ ensure-pipeline-crons.sh not found — pipeline cron backfill skipped (older bundle?). Closeout trigger may be absent on this box."
  fi

  # ----------------------------------------------------------
  # CEO gate removed 2026-08-05 per Trevor -- was creating loops; see openclaw-telegram-master-plan.md
  # U134 -- Fleet tool allowlist config-patch step (DISABLED).
  # ----------------------------------------------------------
  echo ""
  echo "  CEO tool deny gate removed 2026-08-05 -- U134 step skipped"
  # The u134 script itself is a no-op (keep-safe SKIP) if ever called.

  # Fleet standards: ensure sub-agents fully permitted + Telegram media 50MB
  # (idempotent -- applied on every update, no-op if already canonical)
  # ----------------------------------------------------------
  # Capture openclaw.json hash BEFORE any config mutations so the conditional
  # gateway-restart gate at the end of this section can tell whether anything
  # actually changed (avoids a disruptive restart on a no-op update).
  _OC_CONFIG_HASH_BEFORE=""
  if [ -f "$OC_JSON" ]; then
    _OC_CONFIG_HASH_BEFORE=$(python3 -c "import hashlib; print(hashlib.md5(open('$OC_JSON','rb').read()).hexdigest())" 2>/dev/null || true)
  fi
  # P1 (canary 6, 2026-12-13): record whether the Mac app was running BEFORE this run
  # can restart the gateway. After a restart the app can stay running with no connection
  # to the gateway; mac-app-reconnect.sh (after the restart below) quits+reopens ONLY an
  # app recorded running here, and never launches an app the person had closed.
  _MAC_APP_PRE_RUNNING=""
  if [ "${OPENCLAW_PLATFORM:-}" = "mac" ] && ! pgrep -x OpenClaw >/dev/null 2>&1; then
    _MAC_APP_PRE_RUNNING=0
  elif [ "${OPENCLAW_PLATFORM:-}" = "mac" ]; then
    _MAC_APP_PRE_RUNNING=1
  fi
  echo ""
  echo "  Applying fleet standards (sub-agents fully permitted, Telegram media 50MB)..."
  # BUG-FIX v13.0.1: prefer the persistent copy — $ONBOARDING_DIR (the clone) was
  # already removed by the "# Cleanup" rm -rf above on the success path, which is
  # why this previously printed "Fleet standards script not found" on EVERY
  # successful update. Fall back to the clone path for older/edge bundles.
  FLEET_STD="$_PERSIST_SCRIPTS/apply-fleet-standards.sh"
  [ -f "$FLEET_STD" ] || FLEET_STD="$ONBOARDING_DIR/scripts/apply-fleet-standards.sh"
  if [ -f "$FLEET_STD" ]; then
    # v21.4.41: redirect to LOG_FILE instead of /dev/null (was discarding ALL
    # output, including the AGENTS.md dedup step's greppable one-line summary
    # -- see scripts/dedup-agents-md.py, wired inside apply-fleet-standards.sh
    # 5a-DEDUP). Surfacing to LOG_FILE lets post-roll verification `grep` for
    # it without spamming this console with the full config-merge dump.
    if bash "$FLEET_STD" >> "$LOG_FILE" 2>&1; then
      echo "  ✓ Fleet standards applied"
    else
      echo "  ⚠ Fleet standards application reported errors (update continues)"
    fi
    _DEDUP_LOG_LINE="$(grep -m1 '^\[apply-fleet-standards\] \[AGENTS DEDUP\]' "$LOG_FILE" 2>/dev/null || true)"
    [ -n "$_DEDUP_LOG_LINE" ] && echo "  (check) $_DEDUP_LOG_LINE"
  else
    echo "  ⚠ Fleet standards script not found"
  fi
  # WS20-b: WS21-e's plain-stop stamper, beside the existing doctrine stamps.
  oc_dec8_plain_stop_stamp
  # WS20-c: retired shipped files set aside (ledger+sha gated); stale copies
  # reported, never touched.
  oc_dec8_retired_files_step

  # ----------------------------------------------------------
  # v14.24.0: Operator Telegram channel separation (mirrors install.sh:7113-7124).
  # configure-operator-telegram.sh is idempotent; it emits a machine-readable
  # STATUS: operator-telegram=<state> line for honest reporting.
  # ----------------------------------------------------------
  echo ""
  echo "  Configuring operator Telegram channel separation..."
  _OPTG="$_PERSIST_SCRIPTS/configure-operator-telegram.sh"
  [ -f "$_OPTG" ] || _OPTG="$ONBOARDING_DIR/scripts/configure-operator-telegram.sh"
  if [ -f "$_OPTG" ]; then
    _OPTG_OUT="$(bash "$_OPTG" 2>&1)" || true
    _OPTG_STATUS="$(printf '%s\n' "$_OPTG_OUT" | grep -E '^STATUS:' | tail -1 || true)"
    case "$_OPTG_STATUS" in
      *=CONFIGURED*)                  echo "  ✓ Operator Telegram separation live (${_OPTG_STATUS})" ;;
      *STRUCTURE_ONLY_NEEDS_TOKEN*)   echo "  ⚠ Operator Telegram structure written; bot token still needed (${_OPTG_STATUS})" ;;
      *VALIDATE_FAILED*)              echo "  ⚠ Operator Telegram merge failed validation + rolled back (${_OPTG_STATUS})" ;;
      *)                              echo "  ℹ Operator Telegram config ran (${_OPTG_STATUS:-(no STATUS line)})" ;;
    esac
  else
    echo "  ⚠ configure-operator-telegram.sh not found — skipping"
  fi

  # ----------------------------------------------------------
  # v14.24.0: Install hardening (mirrors install.sh:6770-6776).
  # Idempotent + non-blocking: hooks.token auto-gen, brew check, media tools.
  # ----------------------------------------------------------
  echo ""
  echo "  Running install hardening (hooks.token, brew check, media tools)..."
  _HARDENING="$_PERSIST_SCRIPTS/install-hardening.sh"
  [ -f "$_HARDENING" ] || _HARDENING="$ONBOARDING_DIR/scripts/install-hardening.sh"
  if [ -f "$_HARDENING" ]; then
    # STREAMED, BRACKETED HARDENING LOG (defect fix, 2026-09-17).
    # The old call was `bash "$_HARDENING" 2>&1 | tail -5 || true`. `tail` cannot
    # emit a single byte until the producer exits, so when the hardening step
    # wedged (an unbounded `brew install` blocked in a pseudo-terminal read) the
    # roll log simply STOPPED -- not one hardening line, no marker, nothing to
    # distinguish a hang from a slow step. Operators read a days-old stuck roll
    # as "finished quietly".
    #
    # Fix, three parts:
    #   1. A `[hardening] started` marker goes to the console AND the roll log
    #      BEFORE the work, so the log always shows the step was entered.
    #   2. Output streams through `tee` into a dedicated per-run hardening log
    #      and on into the roll log. `tee` writes each chunk as it arrives, so a
    #      hang now leaves a visible, growing, `tail -f`-able partial log instead
    #      of silence.
    #   3. A `[hardening] finished rc=<n>` marker closes the bracket. A started
    #      marker with no finished marker IS the hang signature.
    # The last 5 lines are still summarised to the console afterwards, which is
    # all the old `tail -5` ever delivered.
    _HARDENING_LOG="${LOG_FILE%.log}-hardening.log"
    _HARDENING_RCFILE="${TMPDIR:-/tmp}/openclaw-hardening-rc.$$"
    rm -f "$_HARDENING_RCFILE"
    printf '  [hardening] started %s -> %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$_HARDENING_LOG" | tee -a "$LOG_FILE"
    {
      _HARDENING_RC_INNER=0
      bash "$_HARDENING" 2>&1 || _HARDENING_RC_INNER=$?
      echo "$_HARDENING_RC_INNER" > "$_HARDENING_RCFILE"
    } | tee -a "$_HARDENING_LOG" >> "$LOG_FILE" || true
    # An unreadable rc file means UNDETERMINED, not success -- say so, never
    # print a rc=0 we did not observe.
    _HARDENING_RC="$(cat "$_HARDENING_RCFILE" 2>/dev/null || true)"
    [ -n "$_HARDENING_RC" ] || _HARDENING_RC="unknown"
    rm -f "$_HARDENING_RCFILE"
    printf '  [hardening] finished rc=%s\n' "$_HARDENING_RC" | tee -a "$LOG_FILE"
    if [ -f "$_HARDENING_LOG" ]; then
      tail -n 5 "$_HARDENING_LOG" 2>/dev/null | sed 's/^/    /' || true
    fi
    echo "  ✓ Install hardening complete"
  else
    echo "  ℹ install-hardening.sh not in bundle — skipping (older bundle, harmless)"
  fi

  # ----------------------------------------------------------
  # v14.24.0: Sane heartbeat defaults (mirrors install.sh Fix D / Fix D2).
  # CONDITIONAL: only sets when unset or below 6h threshold.
  # ----------------------------------------------------------
  echo ""
  echo "  Ensuring heartbeat defaults (6h min, main-only, capped tokens)..."
  _ENSURE_HB="$_PERSIST_SCRIPTS/ensure-heartbeat-defaults.sh"
  [ -f "$_ENSURE_HB" ] || _ENSURE_HB="$ONBOARDING_DIR/scripts/ensure-heartbeat-defaults.sh"
  if [ -f "$_ENSURE_HB" ]; then
    bash "$_ENSURE_HB" 2>&1 || true
  else
    echo "  ℹ ensure-heartbeat-defaults.sh not in bundle — skipping"
  fi

  # ----------------------------------------------------------
  # Built-in per-turn tool-loop detector: ENSURE tools.loopDetection.enabled=true
  # (v20.0.101). OpenClaw ships this key OFF by default — tools.loopDetection.enabled
  # defaults to false (docs.openclaw.ai/tools/loop-detection) — so the per-turn
  # loop detector is disabled on every box out of the box. With it OFF a model that
  # falls into a repeated (tool, args, result) loop runs UNSUPERVISED; the runaway
  # model loop that motivated this fix ran ~46 minutes. With it ON, OpenClaw watches
  # the rolling tool-call history every turn and ABORTS a repeated (tool,args,result)
  # loop (plus a post-compaction guard) in seconds. This step corrects the default to
  # ON, fleet-wide, on every roll.
  #
  # SAFETY-ADDITIVE + NON-FATAL. It uses the validated CLI writer
  # `openclaw config set` — NEVER a root file edit of openclaw.json (writing the
  # config as root freezes the box). OpenClaw itself performs the atomic,
  # schema-validated, single-key write, so it touches ONLY tools.loopDetection.enabled
  # — no models, no routing (primary/fallbacks), no credentials, and no other key is
  # read, reordered, or clobbered. Idempotent: when the key is already true this is a
  # read-only no-op (no write, so the conditional gateway-restart gate below does not
  # fire). GUARDED for old versions: `openclaw config set` validates its own input and
  # exits non-zero if the key is unknown on an older build (or the value is invalid),
  # in which case we DEGRADE to a logged note and CONTINUE — this must NEVER block the
  # roll or the version stamp (same convention as the other ensure-* steps here and
  # the v20.0.99/100 "an optional step must never abort before the stamp" fixes; note
  # this step runs AFTER the stamp, so it structurally cannot withhold it either).
  # ----------------------------------------------------------
  echo ""
  echo "  Ensuring built-in per-turn tool-loop detector is ON (tools.loopDetection.enabled=true)..."
  if command -v openclaw >/dev/null 2>&1; then
    _LD_CUR="$(openclaw config get tools.loopDetection.enabled 2>/dev/null | tr -d '[:space:]' || true)"
    if [ "$_LD_CUR" = "true" ]; then
      echo "  ✓ tools.loopDetection.enabled already true — no change (idempotent no-op)"
    elif openclaw config set tools.loopDetection.enabled true >>"$LOG_FILE" 2>&1; then
      _LD_NOW="$(openclaw config get tools.loopDetection.enabled 2>/dev/null | tr -d '[:space:]' || true)"
      if [ "$_LD_NOW" = "true" ]; then
        echo "  ✓ tools.loopDetection.enabled set to true — per-turn tool-loop detector now ON"
      else
        echo "  ✓ tools.loopDetection.enabled write applied (read-back inconclusive; see $LOG_FILE)"
      fi
    else
      echo "  ℹ Could not set tools.loopDetection.enabled — this OpenClaw build may not support the key"
      echo "    (older version) or rejected the value. Skipping; update continues. Enable it manually with"
      echo "    'openclaw config set tools.loopDetection.enabled true' once on a supported build."
      echo "    Reference: docs.openclaw.ai/tools/loop-detection"
    fi
  else
    echo "  ℹ openclaw CLI not on PATH — skipping loopDetection enablement (update continues)."
  fi


  # ----------------------------------------------------------
  # FLEET MEMORY STANDARDIZATION (v21.2.0) — kills the dark-memory default
  # gap fleet-wide. Root cause: a box ran 17 days with a completely empty
  # embedding index because its qmd vector backend was stalled and the
  # memory-lancedb plugin was disabled — the memory pipeline was fully dark
  # (no recall of any past work) and NOTHING surfaced it. Per the loopDetection
  # precedent (v20.0.101, directly above), the fleet default must be ON, not
  # OFF — so every roll now converges the memory stack to a serveable,
  # always-on state:
  #
  #   (a) memory-lancedb plugin force-disabled when its entry exists
  #       (plugins.entries.memory-lancedb.enabled=false) — it was replaced by
  #       Google/OpenAI embeddings; a present-but-disabled entry is drift.
  #   (b) legacy qmd backend neutralized — the qmd tool (better-sqlite3
  #       backed) was retired 2026-07-23 (U132) and the code no longer
  #       invokes it, but a box may still carry the stale binary or a legacy
  #       qmd config key. When a Google or OpenAI key is configured AND qmd
  #       is present we log "qmd backend migrated to Google/OpenAI
  #       embeddings, skipping" and best-effort disable any legacy
  #       plugins.entries.qmd / memorySearch.qmd keys. The binary itself is
  #       NEVER touched.
  #   (c) embedding default standardized on google/gemini-embedding-2 when a
  #       Google key is SET (presence-only check — the key VALUE is never
  #       read, printed, or written; the provider apiKey stays where the box
  #       already has it), ensuring models.providers.google.models carries
  #       the gemini-embedding-2 entry and agents.defaults.memorySearch pins
  #       provider=gemini model=gemini-embedding-2. Falls back to
  #       openai/text-embedding-3-small when only an OpenAI key is set, and
  #       logs a non-blocking warning when NEITHER is set (never pins a
  #       keyless model — the v13.2.0 regression class).
  #   (d) dreaming ENABLED fleet-wide: plugins.entries.memory-core.enabled=true
  #       plus config.dreaming.enabled=true with the fleet-standard nightly
  #       schedule (frequency "0 3 * * *", timezone America/New_York).
  #
  # SAFETY-ADDITIVE + NON-FATAL, same contract as the loopDetection step:
  # every write goes through the schema-validated CLI writer
  # `openclaw config set` — NEVER a root file edit of openclaw.json. Each key
  # is pre-read and only written when different (idempotent no-op on a
  # converged box). On an older build that rejects a key the step logs a note
  # and CONTINUES — it can never block the roll or withhold the version
  # stamp (this step runs AFTER the stamp, so it structurally cannot). No
  # models, no routing (primary/fallbacks), and no credential VALUES are
  # touched. Any config mutation is picked up by the conditional
  # gateway-restart gate at the end of this section, which activates the
  # dreaming cron.
  # ----------------------------------------------------------
  echo ""
  echo "  Fleet memory standardization (kill qmd/LanceDB, standardize embeddings, enable dreaming)..."
  if command -v openclaw >/dev/null 2>&1; then
    # Presence-only helper: prints SET/NOT-SET for a provider apiKey WITHOUT
    # ever exposing the value. `openclaw config get` on a secret path can
    # echo the key, so output is swallowed and only the exit/success signal
    # and a length bucket are used.
    _ms_key_state() {
      local _raw
      _raw="$(openclaw config get "$1" 2>/dev/null || true)"
      _raw="$(printf '%s' "$_raw" | tr -d '[:space:]')"
      # A real key is never empty and never one of the CLI's null markers.
      if [ -n "$_raw" ] && [ "$_raw" != "null" ] && [ "$_raw" != "undefined" ] \
         && [ "$_raw" != '""' ] && [ "$_raw" != "''" ]; then
        echo "SET"
      else
        echo "NOT-SET"
      fi
    }

    _GOOGLE_KEY_STATE="$(_ms_key_state models.providers.google.apiKey)"
    _OPENAI_KEY_STATE="$(_ms_key_state models.providers.openai.apiKey)"

    # ── (a) memory-lancedb force-disable (only when the entry exists) ──────
    _LDB_PRESENT="$(openclaw config get plugins.entries.memory-lancedb 2>/dev/null | tr -d '[:space:]' || true)"
    if [ -n "$_LDB_PRESENT" ] && [ "$_LDB_PRESENT" != "null" ] && [ "$_LDB_PRESENT" != "undefined" ]; then
      _LDB_CUR="$(openclaw config get plugins.entries.memory-lancedb.enabled 2>/dev/null | tr -d '[:space:]' || true)"
      if [ "$_LDB_CUR" = "false" ]; then
        echo "  ✓ plugins.entries.memory-lancedb.enabled already false — no change (idempotent no-op)"
      elif openclaw config set plugins.entries.memory-lancedb.enabled false >>"$LOG_FILE" 2>&1; then
        echo "  ✓ memory-lancedb plugin force-disabled (replaced by Google/OpenAI embeddings)"
      else
        echo "  ℹ Could not disable memory-lancedb — older build may not support the key; update continues."
      fi
    else
      echo "  ✓ memory-lancedb entry not present — nothing to disable"
    fi

    # ── (b) legacy qmd backend neutralization ──────────────────────────────
    if command -v qmd >/dev/null 2>&1; then
      if [ "$_GOOGLE_KEY_STATE" = "SET" ] || [ "$_OPENAI_KEY_STATE" = "SET" ]; then
        echo "  ℹ qmd backend migrated to Google/OpenAI embeddings, skipping"
        # Legacy qmd config keys were superseded 2026-07-23. Best-effort
        # disable when present; ignore failures (key may not exist — that is
        # the converged state).
        for _QMD_KEY in plugins.entries.qmd.enabled memorySearch.qmd.enabled; do
          _QMD_CUR="$(openclaw config get "$_QMD_KEY" 2>/dev/null | tr -d '[:space:]' || true)"
          if [ "$_QMD_CUR" = "true" ]; then
            openclaw config set "$_QMD_KEY" false >>"$LOG_FILE" 2>&1 \
              && echo "  ✓ legacy qmd key $_QMD_KEY disabled" \
              || echo "  ℹ could not disable $_QMD_KEY (older build) — update continues"
          fi
        done
        unset _QMD_CUR _QMD_KEY
      else
        echo "  ⚠ qmd present but NO Google/OpenAI key set — qmd retired; set GOOGLE_API_KEY or OPENAI_API_KEY to restore memory search"
      fi
    fi

    # ── (c) embedding default standardization ──────────────────────────────
    # Skill 76 LOCAL EMBEDDER GUARD: memory search on a loopback Ollama (provider
    # ollama + remote.baseUrl 127.0.0.1/localhost/::1, read from memory.search,
    # else the legacy agents.defaults.memorySearch) is owned by 76-local-embedder;
    # never re-pin it to gemini/openai here.
    _local_embedder_active() {
      local _cfg="$HOME/.openclaw/openclaw.json"
      [ -f /data/.openclaw/openclaw.json ] && _cfg="/data/.openclaw/openclaw.json"
      [ -f "$_cfg" ] || return 1
      python3 - "$_cfg" <<'LEPY' 2>/dev/null
import json, sys
from urllib.parse import urlparse
c = json.load(open(sys.argv[1]))
new = (c.get("memory") or {}).get("search") if isinstance(c.get("memory"), dict) else None
new = new if isinstance(new, dict) else {}
old = ((c.get("agents") or {}).get("defaults") or {}).get("memorySearch") or {}
prov = new.get("provider") or old.get("provider")
remote = new.get("remote") or old.get("remote") or {}
host = urlparse(str(remote.get("baseUrl") or "")).hostname if isinstance(remote, dict) else ""
sys.exit(0 if str(prov or "").strip().lower() == "ollama" and host in ("127.0.0.1", "localhost", "::1") else 1)
LEPY
    }
    if _local_embedder_active; then
      echo "  ✓ memory.search on local Ollama embedder (Skill 76) — no change"
    elif [ "$_GOOGLE_KEY_STATE" = "SET" ]; then
      # Ensure the gemini-embedding-2 entry is present in the Google provider
      # model list. --merge merges the object map instead of replacing the
      # whole provider block.
      _GMS_CUR="$(openclaw config get models.providers.google.models 2>/dev/null || true)"
      if printf '%s' "$_GMS_CUR" | grep -q '"gemini-embedding-2"' 2>/dev/null; then
        echo "  ✓ models.providers.google.models already includes gemini-embedding-2 — no change"
      elif python3 -I - "$_GMS_CUR" "$OC_JSON" <<'GMSPY' 2>/dev/null && openclaw config set models.providers.google.models \
          "$(python3 -I -c 'import json,os,sys; cur=json.loads(sys.argv[1]) if sys.argv[1].strip() else []; cur=[m for m in cur if isinstance(m,dict)]; print(json.dumps(cur+[{"id":"gemini-embedding-2","name":"Gemini Embedding 2","input":["text"],"contextWindow":2048}]))' "$_GMS_CUR")" \
          --strict-json >>"$LOG_FILE" 2>&1; then
import json,sys
try: cur=json.loads(sys.argv[1]) if sys.argv[1].strip() else []
except Exception: cur=[]
sys.exit(0 if isinstance(cur,list) else 1)
GMSPY
        echo "  ✓ models.providers.google.models now includes gemini-embedding-2 (Gemini Embedding 2, text, 2048 ctx)"
      else
        echo "  ℹ Could not write models.providers.google.models — older build may reject the key; update continues."
      fi
      _MSP_CUR="$(openclaw config get agents.defaults.memorySearch.provider 2>/dev/null | tr -d '[:space:]' || true)"
      _MSM_CUR="$(openclaw config get agents.defaults.memorySearch.model 2>/dev/null | tr -d '[:space:]' || true)"
      if [ "$_MSP_CUR" = "gemini" ] && [ "$_MSM_CUR" = "gemini-embedding-2" ]; then
        echo "  ✓ agents.defaults.memorySearch already gemini/gemini-embedding-2 — no change"
      elif openclaw config set agents.defaults.memorySearch.provider gemini >>"$LOG_FILE" 2>&1 \
        && openclaw config set agents.defaults.memorySearch.model gemini-embedding-2 >>"$LOG_FILE" 2>&1; then
        echo "  ✓ agents.defaults.memorySearch standardized → gemini/gemini-embedding-2 (fleet default)"
      else
        echo "  ℹ Could not set agents.defaults.memorySearch — older build may reject the key; update continues."
      fi
      unset _GMS_CUR _MSP_CUR _MSM_CUR
    elif [ "$_OPENAI_KEY_STATE" = "SET" ]; then
      _MSM_CUR="$(openclaw config get agents.defaults.memorySearch.model 2>/dev/null | tr -d '[:space:]' || true)"
      if [ "$_MSM_CUR" = "text-embedding-3-small" ]; then
        echo "  ✓ agents.defaults.memorySearch already openai/text-embedding-3-small — no change"
      elif openclaw config set agents.defaults.memorySearch.provider openai >>"$LOG_FILE" 2>&1 \
        && openclaw config set agents.defaults.memorySearch.model text-embedding-3-small >>"$LOG_FILE" 2>&1; then
        echo "  ✓ agents.defaults.memorySearch standardized → openai/text-embedding-3-small (no Google key; fleet fallback)"
      else
        echo "  ℹ Could not set agents.defaults.memorySearch — older build may reject the key; update continues."
      fi
      unset _MSM_CUR
    else
      echo "  ⚠ No embedding provider configured — memory features will be degraded. Set GOOGLE_API_KEY or OPENAI_API_KEY."
    fi

    # ── (d) dreaming enablement (memory-core) ──────────────────────────────
    _MC_PRESENT="$(openclaw config get plugins.entries.memory-core 2>/dev/null | tr -d '[:space:]' || true)"
    if [ -n "$_MC_PRESENT" ] && [ "$_MC_PRESENT" != "null" ] && [ "$_MC_PRESENT" != "undefined" ]; then
      _MC_WAS="$(openclaw config get plugins.entries.memory-core.enabled 2>/dev/null | tr -d '[:space:]' || true)"
      if [ "$_MC_WAS" = "true" ]; then
        echo "  ✓ plugins.entries.memory-core.enabled already true — no change"
      elif openclaw config set plugins.entries.memory-core.enabled true >>"$LOG_FILE" 2>&1; then
        echo "  ✓ memory-core plugin enabled (dreaming memory-consolidation now active)"
        echo "    gateway reload (conditional restart below) registers the dreaming cron"
      else
        echo "  ℹ Could not enable memory-core — older build may not support the key; update continues."
      fi
      # Dreaming config: enabled + fleet-standard nightly schedule. Written
      # as one nested object via --strict-json only when not already enabled.
      _DRM_CUR="$(openclaw config get plugins.entries.memory-core.config.dreaming.enabled 2>/dev/null | tr -d '[:space:]' || true)"
      if [ "$_DRM_CUR" = "true" ]; then
        echo "  ✓ memory-core dreaming already enabled — no change"
      elif openclaw config set plugins.entries.memory-core.config.dreaming \
          '{"enabled":true,"frequency":"0 3 * * *","timezone":"America/New_York"}' \
          --strict-json >>"$LOG_FILE" 2>&1; then
        echo "  ✓ memory-core dreaming enabled (nightly 03:00 America/New_York)"
      else
        echo "  ℹ Could not write memory-core dreaming config — older build may not support the key; update continues."
      fi
      unset _MC_WAS _DRM_CUR
    else
      echo "  ℹ memory-core entry not present — this OpenClaw build may predate the dreaming plugin; skipping (update continues)."
    fi

    unset _GOOGLE_KEY_STATE _OPENAI_KEY_STATE _LDB_PRESENT _LDB_CUR _MC_PRESENT
  else
    echo "  ℹ openclaw CLI not on PATH — skipping fleet memory standardization (update continues)."
  fi

  # ----------------------------------------------------------
  # Loop / furnace protection activation (Skill 60 EWS + Skill 61 Loop
  # Protection). Post-sync hook — the SAME shared helper install.sh calls, so the
  # roll/update path activates identically (no copy-paste drift). Client-box
  # activation is GATED HELD by default (61-loop-protection-system/config/
  # rollout.json; env OPENCLAW_LOOP_PROTECTION_ROLLOUT overrides); it installs the
  # 60-then-61 watchdogs (ews-tick + loop-tick crons + ledgers) in DRY_RUN
  # observe-only ONLY when the fleet rollout gate is enabled, and NEVER arms.
  # See GRAPHICS-FURNACE-CONTEXT-RESCUE-SPEC Topic 2 §2.3 item 2. Best-effort.
  # ----------------------------------------------------------
  echo ""
  echo "  Loop/furnace protection (Skill 60 + 61): activation gate (HELD by default; DRY_RUN, never arms)..."
  _ACT_LOOP="$_PERSIST_SCRIPTS/activate-loop-protection.sh"
  [ -f "$_ACT_LOOP" ] || _ACT_LOOP="$ONBOARDING_DIR/scripts/activate-loop-protection.sh"
  if [ -f "$_ACT_LOOP" ]; then
    bash "$_ACT_LOOP" --role client --skills-dir "$SKILLS_DIR" 2>&1 | tail -6 || true
  else
    echo "  ℹ activate-loop-protection.sh not in bundle — loop protection wiring skipped (older bundle)"
  fi

  # Skill 60 baseline refresh (v1.3.0). A fleet update is the operator-sanctioned
  # change, so the early-warning baseline is re-pinned at the end of it. Without
  # this a box compared itself against the baseline from its FIRST install
  # forever (one box: August), and every approved model/skill change since was
  # a permanent "drift" finding. Only re-pins a box that already has a baseline;
  # never installs Skill 60. Best-effort.
  # Never as root over a box-user-owned baseline: the rewrite would leave a
  # root-owned 0600 file the box user's tick can no longer read.
  _EWS_ENTRY="$SKILLS_DIR/60-zhc-early-warning-system/ews-entry.sh"
  _EWS_BASE_OK=1
  if [ "$(id -u)" = "0" ]; then
    _EWS_BASE_OK="$(python3 -c 'import os,sys
sys.path.insert(0, sys.argv[1])
from ews_ledger import default_state_dir
p = default_state_dir() / "baseline.json"
print(1 if (not p.exists() or os.stat(p).st_uid == 0) else 0)' "$SKILLS_DIR/60-zhc-early-warning-system/scripts" 2>/dev/null || echo 0)"
  fi
  if [ "$_EWS_BASE_OK" != "1" ]; then
    echo "  ℹ Skill 60 baseline refresh skipped (running as root; baseline owned by the box user)"
  elif [ -f "$_EWS_ENTRY" ] && bash "$_EWS_ENTRY" baseline show >/dev/null 2>&1; then
    if bash "$_EWS_ENTRY" baseline pin >/dev/null 2>&1; then
      echo "  ✓ Skill 60 early-warning baseline refreshed after the update"
    else
      echo "  ⚠ Skill 60 baseline refresh failed (update continues; re-run: ews-entry.sh baseline pin)"
    fi
  fi

  # ----------------------------------------------------------
  # Routing-defect permanent fix (4-layer: doctrine path, pptx deny, symlink
  # unblock, dept workspace seeding). Mirror of install.sh — idempotent on every
  # update, no-op when already applied. tools.sessions.visibility + agentToAgent
  # require a gateway reload to take effect; that reload is gated below.
  # apply-routing-fix.sh is persisted to $_PERSIST_SCRIPTS at the persistent-copy
  # loop above so it survives the temp-clone cleanup, same as apply-fleet-standards.sh.
  # ----------------------------------------------------------
  echo ""
  echo "  Applying routing-defect permanent fix (4-layer: doctrine, pptx deny, symlink unblock, dept seeding)..."
  ROUTING_FIX="$_PERSIST_SCRIPTS/apply-routing-fix.sh"
  [ -f "$ROUTING_FIX" ] || ROUTING_FIX="$ONBOARDING_DIR/scripts/apply-routing-fix.sh"
  if [ -f "$ROUTING_FIX" ]; then
    bash "$ROUTING_FIX" >/dev/null 2>&1 && echo "  ✓ Routing fix applied" || echo "  ⚠ Routing fix reported errors (update continues — re-run apply-routing-fix.sh)"
  else
    echo "  ⚠ apply-routing-fix.sh not found (skipping routing fix)"
  fi

  # ----------------------------------------------------------
  # ----------------------------------------------------------
  # CEO gate removed 2026-08-05 per Trevor -- was creating loops; see openclaw-telegram-master-plan.md
  # CEO PreToolUse intent-gate -- wiring DISABLED. The CEO tool-deny gate has been removed;
  # the intent-gate hook installer is preserved for review but NOT invoked on update.
  # ----------------------------------------------------------
  echo ""
  echo "  CEO tool deny gate removed 2026-08-05 -- intent-gate wiring skipped (see openclaw-telegram-master-plan.md)"

  # ----------------------------------------------------------
  # Post-stamp verification: verify-routing.sh static gates G1–G8.
  # (CEO tool deny gate removed 2026-08-05 — intent-gate wiring not applied on update.)
  # ----------------------------------------------------------
  VERIFY_ROUTING="$_PERSIST_SCRIPTS/verify-routing.sh"
  [ -f "$VERIFY_ROUTING" ] || VERIFY_ROUTING="$ONBOARDING_DIR/scripts/verify-routing.sh"
  if [ -f "$VERIFY_ROUTING" ]; then
    echo ""
    echo "  Verifying routing wiring (verify-routing.sh static gates G1–G8)..."
    if bash "$VERIFY_ROUTING" 2>&1; then
      echo "  ✓ verify-routing: all static gates PASS"
    else
      echo "  ⚠ verify-routing: one or more gates FAILED — routing/intent-gate wiring incomplete on this box."
      echo "  ⚠ Update continues; re-run apply-routing-fix.sh, then 'bash scripts/verify-routing.sh' to see which gate. (CEO tool deny gate removed 2026-08-05.)"
    fi
  else
    echo "  ⚠ verify-routing.sh not found (skipping post-stamp routing verification)"
  fi

  # ----------------------------------------------------------
  # CEO Routing Doctrine pre-injection plugin (2026-08-05, Trevor).
  # Replaces the removed CEO gate with a before_prompt_build prompt-injection
  # layer: injects "route, don't self-execute" + the human-override carve-out
  # every turn, with NO tool-deny (so no write-denial loop). Installs the
  # extension to ~/.openclaw/extensions/ and enables it in openclaw.json with
  # enabled:true ONLY. Idempotent.
  #
  # FLEET-KILL DEFECT FIX (2026-08-06): this block used to ALSO write
  # plugins.entries.ceo-routing-doctrine.hooks = {allowPromptInjection:true}.
  # `hooks` on a plugins.entries.<id> is additionalProperties:false and does
  # NOT accept `allowPromptInjection` on OpenClaw <=2026.6.11 (the extension's
  # own dist/index.js comment claims that gate only as of 2026.7.1-2, a schema
  # version not yet uniformly on the fleet) -- writing it made
  # `openclaw config validate` FAIL with "hooks: Invalid input". Config
  # validation is FATAL at gateway startup: the gateway never starts, the
  # cron scheduler never initializes, next_run_at_ms freezes in the past
  # forever, and NO cron on the box ever fires again -- silently, because the
  # ALREADY-RUNNING gateway is unaffected until the box's NEXT restart/reboot
  # (this is exactly what update-skills.sh triggers on every fleet roll).
  # DO NOT re-add this key here without first confirming (via
  # `openclaw config validate` against the box's actual installed gateway
  # version) that the target schema accepts
  # plugins.entries.<id>.hooks.allowPromptInjection.
  # ----------------------------------------------------------
  echo "  Installing CEO Routing Doctrine pre-injection plugin..."
  _RD_SRC="${_OC_EXT_STAGE:-$ONBOARDING_DIR/extensions}/ceo-routing-doctrine"
  _RD_DST="$HOME/.openclaw/extensions/ceo-routing-doctrine"
  if [ -d "$_RD_SRC" ]; then
    mkdir -p "$_RD_DST"
    # "$_RD_SRC/." -> "$_RD_DST/" copies CONTENTS INTO the dir. The previous form
    # (cp -r "$_RD_SRC" "$_RD_DST") NESTS once $_RD_DST exists: run 2 produces
    # ceo-routing-doctrine/ceo-routing-doctrine/, so every weekly roll added
    # another nested copy despite the "Idempotent" claim above. Verified by
    # repro: run1 clean, run2 nested; the "/." form is stable across 3+ runs.
    # Errors are NOT swallowed (no 2>/dev/null || true) — a real copy failure
    # must be visible instead of silently shipping a box with no doctrine.
    if ! cp -R "$_RD_SRC/." "$_RD_DST/"; then
      echo "  ⚠ FAILED to copy ceo-routing-doctrine into $_RD_DST — plugin NOT installed"
    else
      python3 - <<'PY'
import json, os, shutil, time
_pin = os.environ.get("OPENCLAW_ROOT") or os.environ.get("OC_ROOT") or os.environ.get("OC_CONFIG") or ""
if _pin:
    _pin = _pin.rstrip("/")
    cfg_path = _pin + "/openclaw.json" if os.path.isfile(_pin + "/openclaw.json") else (_pin + "/.openclaw/openclaw.json" if os.path.isfile(_pin + "/.openclaw/openclaw.json") else _pin + "/openclaw.json")
else:
    cfg_path = os.environ.get("OC_JSON") or os.path.expanduser("~/.openclaw/openclaw.json")
if os.path.isfile(cfg_path):
    with open(cfg_path) as _f:
        cfg = json.load(_f)
    cfg.setdefault("plugins", {}).setdefault("entries", {})
    cfg["plugins"]["entries"]["ceo-routing-doctrine"] = {
        "enabled": True,
    }
    cfg.setdefault("plugins", {}).setdefault("load", {}).setdefault("paths", [])
    # PORTABILITY: expanduser, never "/Users/%s" % USER. The hardcoded /Users
    # prefix is macOS-only and breaks every Linux box in the fleet (10 VPS +
    # 2 Contabo, where $HOME is /root or /home/<user>) — load.paths would point
    # at a directory that does not exist, so the doctrine would never load. It
    # also planted an operator username in a repo that must stay client-neutral.
    p = os.path.expanduser("~/.openclaw/extensions")
    if p not in cfg["plugins"]["load"]["paths"]:
        cfg["plugins"]["load"]["paths"].append(p)
    # plugins.allow, WHEN PRESENT, is an allowlist. apply-fleet-standards.sh
    # rewrites it to the currently-BUNDLED plugin ids, and this extension reports
    # origin:"config" (path-loaded), NOT "bundled" — confirmed against a live
    # `openclaw plugins list --json`. apply-fleet-standards.sh also runs EARLIER
    # in a roll than this installer, so without this the doctrine is silently
    # dropped from the allowlist on a later roll, leaving neither the CEO gate
    # nor the doctrine. Only EXTEND an allowlist that already exists — never
    # create one, since an allowlist where none existed disables every other
    # plugin on the box.
    _allow = cfg["plugins"].get("allow")
    if isinstance(_allow, list) and "ceo-routing-doctrine" not in _allow:
        _allow.append("ceo-routing-doctrine")
    # ATOMIC WRITE + timestamped backup. The previous form was
    # json.dump(cfg, open(cfg_path, "w")) — an exception, signal, or full disk
    # mid-write TRUNCATES the box's openclaw.json and the gateway will not start.
    _bak = "%s.bak.ceo-doctrine-%s" % (cfg_path, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    shutil.copy2(cfg_path, _bak)
    _tmp = cfg_path + ".tmp.ceo-doctrine"
    with open(_tmp, "w") as _f:
        json.dump(cfg, _f, indent=2)
        _f.write("\n")
        _f.flush()
        os.fsync(_f.fileno())
    os.replace(_tmp, cfg_path)
    print("ceo-routing-doctrine enabled + load.paths set (config backup: %s)" % os.path.basename(_bak))
PY
      echo "  ✓ CEO Routing Doctrine plugin installed + enabled (prompt-injection replacement for CEO gate)"
    fi
  else
    echo "  ⚠ ceo-routing-doctrine extension not found in repo ($_RD_SRC) — skipping install"
  fi

  # ----------------------------------------------------------
  # Agent Exchange Telemetry plugin (Headquarters capture, 2026-10-04).
  # The passive observer of the native sessions_send/sessions_spawn exchange path
  # and the run-scoped lifecycle terminal stream. It replaces no tool, edits no
  # parameters, invokes no agent, changes no model and synthesizes no dialogue.
  #
  # WHY IT IS INSTALLED EXPLICITLY HERE. This extension is path-loaded from
  # ~/.openclaw/extensions (origin:"config", never "bundled"), so nothing
  # discovers it by sibling scan: an unregistered copy on disk is a copy that
  # never loads, and Headquarters capture silently reports zero exchanges. The
  # install must therefore deploy the directory AND register the id, exactly as
  # the CEO Routing Doctrine block above does.
  #
  # THE SAME THREE DEFECTS THE DOCTRINE BLOCK DOCUMENTS APPLY HERE, for the same
  # reasons (read that block's comments before editing this one):
  #   • `cp -R "$_TE_SRC/." "$_TE_DST/"` — the "/." form, or run 2 nests a second
  #     copy and every later roll adds another.
  #   • `plugins.entries.<id>` gets `enabled` ONLY. `hooks` on an entries id is
  #     additionalProperties:false and `allowPromptInjection` there made
  #     `openclaw config validate` FAIL — a failed validate is fatal at gateway
  #     startup (gateway never starts, cron freezes forever, silently).
  #   • `plugins.load.paths` is appended ONLY if absent and `plugins.allow` is
  #     EXTENDED only when it already exists and lacks the id. Never create an
  #     allowlist where none existed: that disables every other plugin on the box.
  #
  # ADDITIVE, unlike the doctrine block in one place: the entry is merged with
  # setdefault and only `enabled` is forced. An operator (or a later target
  # capability check) may have written the extension's own `config` block
  # (companyId / installationId / workspaceDir — the trusted identity the plugin
  # may NOT read from hook context). Overwriting that object would silently blank
  # the box's capture identity, so it is preserved. No credentials or provider
  # settings are touched: only plugins.entries / load.paths / allow, key NAMES
  # only, no key VALUE is ever printed.
  #
  # KEEP THE PYTHON BLOCK BELOW BYTE-IDENTICAL TO install.sh.
  # ----------------------------------------------------------
  echo "  Installing Agent Exchange Telemetry plugin (Headquarters capture)..."
  _TE_SRC="${_OC_EXT_STAGE:-$ONBOARDING_DIR/extensions}/agent-exchange-telemetry"
  _TE_DST="$HOME/.openclaw/extensions/agent-exchange-telemetry"
  if [ -d "$_TE_SRC" ]; then
    mkdir -p "$_TE_DST"
    # Errors are NOT swallowed (no 2>/dev/null || true): a real copy failure
    # must be visible instead of shipping a box whose Headquarters feed is
    # permanently empty with a green install log.
    if ! cp -R "$_TE_SRC/." "$_TE_DST/"; then
      echo "  ⚠ FAILED to copy agent-exchange-telemetry into $_TE_DST — plugin NOT installed"
    else
      python3 - <<'PY'
import json, os, shutil, time
_pin = os.environ.get("OPENCLAW_ROOT") or os.environ.get("OC_ROOT") or os.environ.get("OC_CONFIG") or ""
if _pin:
    _pin = _pin.rstrip("/")
    cfg_path = _pin + "/openclaw.json" if os.path.isfile(_pin + "/openclaw.json") else (_pin + "/.openclaw/openclaw.json" if os.path.isfile(_pin + "/.openclaw/openclaw.json") else _pin + "/openclaw.json")
else:
    cfg_path = os.environ.get("OC_JSON") or os.path.expanduser("~/.openclaw/openclaw.json")
if os.path.isfile(cfg_path):
    with open(cfg_path) as _f:
        cfg = json.load(_f)
    # ADDITIVE merge, deliberately NOT the doctrine block's whole-object
    # assignment: this entry has a configSchema, so an existing `config` object
    # (companyId / installationId / workspaceDir — the plugin's ONLY trusted
    # source for those, per capture-bindings F-1/F-2) must survive the install.
    # Only `enabled` is forced true; every other key is left exactly as written.
    _entry = cfg.setdefault("plugins", {}).setdefault("entries", {}).setdefault("agent-exchange-telemetry", {})
    _entry["enabled"] = True
    # TARGET CAPABILITY CHECK (the binding's third clause). The plugin may NOT
    # read the caller's installation identity from hook context or from tool
    # params (capture-bindings F-1: no installationId exists on that surface),
    # so the trusted pair has to come from the box's OWN configuration. Derive
    # it from what this box already recorded — openclaw.json env.vars first,
    # then the installer's own environment — and write ONLY what is actually
    # present: an absent value stays absent (the plugin then records honest
    # uncorrelated capture health rather than a guessed company). Never
    # overwrite an operator-set config block.
    _config = _entry.setdefault("config", {})
    _vars = cfg.get("env", {}).get("vars", {}) if isinstance(cfg.get("env"), dict) else {}
    for _key, _env in (("companyId", "MC_COMPANY_ID"), ("installationId", "MC_INSTALLATION_ID")):
        if _config.get(_key):
            continue                                   # operator value wins
        _val = _vars.get(_env) or os.environ.get(_env) or ""
        if isinstance(_val, str) and _val.strip():
            _config[_key] = _val.strip()
    if not _config:
        _entry.pop("config", None)                     # never leave an empty block behind
    cfg.setdefault("plugins", {}).setdefault("load", {}).setdefault("paths", [])
    # PORTABILITY: expanduser, never a "/Users/%s" literal — the /Users prefix
    # is macOS-only and would point every Linux box (VPS + Contabo) at a
    # directory that does not exist, so the extension would never load.
    p = os.path.expanduser("~/.openclaw/extensions")
    if p not in cfg["plugins"]["load"]["paths"]:
        cfg["plugins"]["load"]["paths"].append(p)
    # plugins.allow, WHEN PRESENT, is an allowlist. apply-fleet-standards.sh
    # rewrites it to the currently-BUNDLED ids and runs EARLIER in a roll than
    # this installer, so without this the telemetry plugin is silently dropped
    # from the allowlist on a later roll. Only EXTEND an existing allowlist.
    _allow = cfg["plugins"].get("allow")
    if isinstance(_allow, list) and "agent-exchange-telemetry" not in _allow:
        _allow.append("agent-exchange-telemetry")
    # ATOMIC WRITE + timestamped backup: a signal or full disk mid-write would
    # TRUNCATE openclaw.json and the gateway would not start.
    _bak = "%s.bak.xet-%s" % (cfg_path, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
    shutil.copy2(cfg_path, _bak)
    _tmp = cfg_path + ".tmp.xet"
    with open(_tmp, "w") as _f:
        json.dump(cfg, _f, indent=2)
        _f.write("\n")
        _f.flush()
        os.fsync(_f.fileno())
    os.replace(_tmp, cfg_path)
    print("agent-exchange-telemetry enabled + load.paths set (config backup: %s)" % os.path.basename(_bak))
PY
      echo "  ✓ Agent Exchange Telemetry plugin installed + enabled (passive Headquarters capture)"
    fi
  else
    echo "  ⚠ agent-exchange-telemetry extension not found in repo ($_TE_SRC) — skipping install"
  fi
  rm -rf "${_OC_EXT_STAGE:-}" 2>/dev/null || true

  # FULL-READ GUARD hook point B: apply-fleet-standards.sh (earlier in this pass) can rewrite
  # plugins.allow after hook point A, so re-assert the config (a no-op when already right),
  # then verify the INSTALLED copy. The roll log gets one "full-read-guard: PASS|FAIL|SKIP"
  # line per box. Advisory only.
  _FRG_VERIFY="$_OC_SCRIPTS_DEST/install-full-read-guard.sh"
  [ -f "$_FRG_VERIFY" ] || _FRG_VERIFY="$ONBOARDING_DIR/scripts/install-full-read-guard.sh"
  if [ -f "$_FRG_VERIFY" ]; then
    bash "$_FRG_VERIFY" --repair-config --root "$OC_CONFIG" 2>&1 | tee -a "$LOG_FILE" || true
    bash "$_FRG_VERIFY" --verify --root "$OC_CONFIG" 2>&1 | tee -a "$LOG_FILE" || true
  fi

  # ----------------------------------------------------------
  # Dept-agent registration: turn built workspace folders into REAL agents in
  # openclaw.json. Runs after apply-routing-fix.sh so the routing config
  # (tools.sessions.visibility / agentToAgent) is set before agents are registered.
  # Idempotent: re-running adds 0 duplicates; updates stale entries in place.
  # Skipped silently when Skill 32 is not yet installed on this box.
  # ----------------------------------------------------------
  _MATERIALIZE="$SKILLS_DIR/32-command-center-setup/scripts/materialize-dept-agents.sh"
  # C2 (b): same consolidation guard before the main registration pass --
  # converter first on a half-converted box, refuse when still half-converted,
  # strip journal-deleted ids afterwards so the output config never carries one.
  _MAT_CONSOLIDATION_SKIP=0
  if [ -f "$_MATERIALIZE" ]; then
    _oc_guard_before_registration "${OC_JSON:-}" || _MAT_CONSOLIDATION_SKIP=1
    if [ "$_MAT_CONSOLIDATION_SKIP" = "0" ] && [ -n "${OC_JSON:-}" ]; then
      _mat_stripped="$(_oc_strip_journal_deleted "${OC_JSON:-}")"
      [ -n "$_mat_stripped" ] && echo "  [consolidation-guard] removed journal-deleted id(s) after registration guard: [${_mat_stripped}]"
    fi
  fi
  if [ -f "$_MATERIALIZE" ] && [ "$_MAT_CONSOLIDATION_SKIP" = "0" ]; then
    echo ""
    echo "  Registering dept agents in openclaw.json (materialize-dept-agents)..."
    if bash "$_MATERIALIZE" >/dev/null 2>&1; then
      # WIRING-ASSERT (v14.26.0): mirrors run-full-install.sh Phase 4 hard gate.
      # Verifies agents.list[] >=2 after materialize so a zero-dept scan, a path
      # miss, or a silent empty run is surfaced loudly — NOT swallowed with a
      # soft "update continues" message.  Skips gracefully when openclaw.json is
      # absent (Skill 32 not yet built on this box).
      # ROSTER-SHAPE FIX (2026-09-04): counted ONLY legacy `agents.list`, so on
      # a migrated box (agents.entries) it always read 0 and warned "Dept agents
      # NOT live" on a box that was fully registered. Entries-first with a list
      # fallback, same precedence as the D5 counter above.
      _AGENT_COUNT=0
      _AGENT_ROSTER_LABEL="none"
      if [ -f "$OC_JSON" ]; then
        _AGENT_ROSTER_INFO=$(python3 -c "import json,sys;d=json.load(open('$OC_JSON'));a=(d.get('agents') or {});e=a.get('entries');r=[v for v in e.values() if isinstance(v,dict)] if isinstance(e,dict) and e else [x for x in (a.get('list') or []) if isinstance(x,dict)];lab='agents.entries' if (isinstance(e,dict) and e) else ('agents.list' if isinstance(a.get('list'),list) else 'none');sys.stdout.write('%d %s' % (len(r), lab))" 2>/dev/null || echo "0 none")
        _AGENT_COUNT="${_AGENT_ROSTER_INFO%% *}"
        _AGENT_ROSTER_LABEL="${_AGENT_ROSTER_INFO#* }"
      fi
      # CORE-10: roster-aware count when department-floor.py supplies one
      # (a core-v1 box only); the prior threshold of 2 otherwise, as today.
      _AGENT_MIN=2
      _AGENT_CORE_MARKER=""
      _AGENT_EXPECTED_IDS=""
      _AGENT_FLOOR_PY="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/department-floor.py"
      if [ -f "$_AGENT_FLOOR_PY" ] && command -v python3 >/dev/null 2>&1; then
        _AGENT_FLOOR_JSON="$(python3 "$_AGENT_FLOOR_PY" --json 2>/dev/null || true)"
        _AGENT_MIN="$(printf '%s' "$_AGENT_FLOOR_JSON" | python3 -c "import json,sys
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
n=d.get('expected_agent_count')
sys.stdout.write(str(n) if isinstance(n,int) and n>0 else '')" 2>/dev/null || true)"
        [ -n "$_AGENT_MIN" ] || _AGENT_MIN=2
        # WS2: expected_agents comes back ONLY on a core-v1 box; its presence is
        # the marker, and the live list must then EQUAL the roster. No marker:
        # the "too few only" threshold above stands, unchanged.
        _AGENT_CORE_READ="$(printf '%s' "$_AGENT_FLOOR_JSON" | python3 -c "import json,sys
try: d=json.load(sys.stdin)
except Exception: sys.exit(0)
ids=d.get('expected_agents')
sys.stdout.write(','.join(str(i) for i in ids) if isinstance(ids,list) and ids else '')" 2>/dev/null || true)"
        _AGENT_EXPECTED_IDS="$_AGENT_CORE_READ"
        [ -n "$_AGENT_EXPECTED_IDS" ] && _AGENT_CORE_MARKER=1
      fi
      if [ -z "$_AGENT_COUNT" ] || [ "$_AGENT_COUNT" -lt "$_AGENT_MIN" ]; then
        echo "  ⚠ WIRING-ASSERT FAIL: ${_AGENT_ROSTER_LABEL} holds only ${_AGENT_COUNT:-0} agents after materialize"
        echo "  ⚠ Dept agents NOT live — re-run update after build-workforce.py completes or check Skill 32 path"
      elif [ -n "$_AGENT_CORE_MARKER" ] && [ "$_AGENT_COUNT" -gt "$_AGENT_MIN" ]; then
        # WS2: too many fails exactly as too few on a core-v1 box. An extra
        # shipped specialty agent that should have been folded is a box that is
        # not consolidated; the 200-store limit and "no false green" both bite.
        _AGENT_EXTRA_IDS="$(AGENT_EXPECTED_IDS="$_AGENT_EXPECTED_IDS" python3 -c "
import json, os, sys
try:
    d = json.load(open('$OC_JSON'))
except Exception:
    sys.exit(0)
a = d.get('agents') or {}
e = a.get('entries')
live = [str(k) for k, v in e.items() if isinstance(v, dict)] if isinstance(e, dict) and e \
    else [str(x.get('id')) for x in (a.get('list') or []) if isinstance(x, dict)]
exp = os.environ.get('AGENT_EXPECTED_IDS', '').split(',')
sys.stdout.write(','.join(sorted(set(live) - set(x for x in exp if x))))
" 2>/dev/null || true)"
        oc_run_warn core-company "too-many" "live=${_AGENT_COUNT} expected=${_AGENT_MIN} extra=${_AGENT_EXTRA_IDS:--}"
        echo "  ⚠ WIRING-ASSERT FAIL: ${_AGENT_ROSTER_LABEL} holds ${_AGENT_COUNT} agents, above this core-v1 box's expected roster of ${_AGENT_MIN} — extra agent(s): ${_AGENT_EXTRA_IDS:-unknown}"
        echo "  ⚠ Box is NOT consolidated — re-run the updater once and read the receipt's reasons"
      else
        echo "  ✓ Dept agents registered (${_AGENT_COUNT} agents in ${_AGENT_ROSTER_LABEL})"
      fi

      # DEPARTMENT-RUNTIME-PARITY GUARD (belt-and-suspenders on update runs): the
      # WIRING-ASSERT above only floors the TOTAL agents.list[] count — it never
      # verifies EACH INDIVIDUAL department board row (a mission-control.db
      # `workspaces` row) has ITS OWN matching runtime entry (the
      # no_specialist_runtime failure class). Cross-checks every seeded
      # department against agents.list[] using the same slug variants
      # blackceo-command-center's resolveSpecialistSessionKey() tries. Non-fatal
      # here (matches this block's own WARN-and-continue convention above) —
      # the SAME check is a HARD, install-blocking gate in run-full-install.sh
      # Phase 6e2, which this update run also invokes moments later via
      # --update-only below, so a real mismatch is never silently swallowed.
      _DEPT_PARITY_GUARD="$SKILLS_DIR/32-command-center-setup/scripts/guard-department-runtime-parity.py"
      if [ -f "$_DEPT_PARITY_GUARD" ]; then
        if _DEPT_PARITY_OUT="$(python3 "$_DEPT_PARITY_GUARD" --config "$OC_JSON" 2>&1)"; then
          echo "  ✓ ${_DEPT_PARITY_OUT##*] }"
        else
          echo "  ⚠ DEPARTMENT-RUNTIME-PARITY FAIL — one or more seeded departments have no matching OpenClaw runtime:"
          printf '%s\n' "$_DEPT_PARITY_OUT" | while IFS= read -r _line; do echo "  ⚠   $_line"; done
          echo "  ⚠ Update continues; this is also a hard install-blocking gate in run-full-install.sh (Phase 6e2)"
        fi
      fi
    else
      echo "  ⚠ WIRING-ASSERT FAIL: materialize-dept-agents.sh exited non-zero — dept agents NOT registered"
      echo "  ⚠ Check that Skill 32 is installed and build-workforce.py has produced department folders"
    fi
  if [ "$_MAT_CONSOLIDATION_SKIP" = "1" ]; then
    echo "  ✗ [consolidation-guard] registration pass REFUSED -- box still half-converted after the converter ran; no agents.entries write this pass"
  fi
  # C2 (b): post-pass strip -- materialize may have re-added a journal-deleted
  # id from a folder still on disk; the output config must never contain one.
  if [ -n "${OC_JSON:-}" ] && [ -f "${OC_JSON:-}" ]; then
    _mat_post_stripped="$(_oc_strip_journal_deleted "${OC_JSON:-}")"
    [ -n "$_mat_post_stripped" ] && echo "  [consolidation-guard] removed journal-deleted id(s) after registration: [${_mat_post_stripped}]"
  fi

  # U006 — Co-locate the canonical presentation entry script + guard into the
  # materialized department's scripts/ directory.
  colocate_presentation_entry

  # ----------------------------------------------------------
  # D5 — Command Center web-app refresh (v14.27.0):
  # git pull --ff-only + npm install + db:push + sync-departments + pm2 restart.
  # Closes the CC #108/#109/#112 delivery gap on EXISTING boxes.
  #
  # install.sh delivers CC v4.54.0 via the Skill-37 closeout agent (run-full-install.sh
  # Phase 6). update-skills.sh previously copied Skill-32 scripts but never INVOKED
  # run-full-install.sh, so existing boxes kept the stale dashboard + the #109
  # demo-department regression until an owner manually approved the weekly cron.
  #
  # Guarded: verify-remote guard — only fires when ~/projects/command-center is a git
  # checkout of blackceo-command-center. Does NOT re-embed the persona index (honors
  # "never rebuild a live correct index" and "client uses own keys").
  #
  # EXIT-CODE CONTRACT (post-stamp section, never withholds the version stamp):
  #   0 = fully current (skills content + CC infrastructure both up to date)
  #   1 = stamp WITHHELD (a content-integrity gate before the stamp failed)
  #   2 = content current, but CC infrastructure is incomplete or needs attention
  #       (advisory — does NOT exit 1 so fleet drivers can distinguish
  #       "stamp withheld" from "CC needs attention"; prevents the exit-1 loop
  #       described in U002 where a post-stamp CC failure causes a re-run that
  #       finds the stamp current but fails CC again → infinite loop).
  #
  # U002 — EXIT-CODE CONTRACT (this section runs AFTER the version stamp is
  # written, so its failures must NOT masquerade as "stamp withheld"):
  #   exit 0 = fully current (stamp written AND CC infrastructure complete)
  #   exit 1 = stamp withheld (content NOT current — raised only by the stamp
  #            verification gates above, never by this section)
  #   exit 2 = content current but CC infrastructure incomplete (a CC refresh
  #            or bootstrap failure below). Fleet drivers: treat 2 as
  #            "onboarding content applied; Command Center needs attention",
  #            NOT as a failed update — re-running the updater will not clear
  #            it until the CC install log is addressed.
  # ----------------------------------------------------------
  # ----------------------------------------------------------
  # TRAP-3 (second-Command-Center guard): _CC_DIR was hardcoded to the SINGLE
  # candidate "$HOME/projects/command-center". Every "does a CC already exist?"
  # test below keyed off that one path, so a box whose CC lives ANYWHERE else
  # (VPS /data/projects/command-center, legacy $HOME/projects/mission-control,
  # a blackceo-command-center-named checkout) looked CC-less to this updater.
  # The F10 bootstrap branch then ran run-full-install.sh in FULL mode, which
  # clones a SECOND Command Center into $HOME/projects/command-center and —
  # 32-command-center-setup/scripts/run-full-install.sh:1215-1218 —
  # `pm2 delete blackceo-command-center` (evicting the LIVE board) and restarts
  # pm2 from the brand-new clone. On a client box that is a service outage plus
  # a divergent mission-control.db. It was disarmed on the operator Mac ONLY
  # because .workforce-build-state.json had an empty contactEmail — an accident,
  # not a guard.
  #
  # Fix: resolve _CC_DIR by scanning the same candidate set the rest of the
  # fleet already uses (32-command-center-setup/scripts/add-department.sh:153-158,
  # qc-command-center-setup.sh:23 `find $HOME /data ... -name blackceo-command-center`),
  # accepting only a VALIDATED checkout (.git + origin remote is
  # blackceo-command-center + package.json). Bootstrap is then gated on ABSENCE
  # proven three independent ways (no checkout, no pm2 app, port unbound)
  # instead of on an unrelated build-state field.
  # ----------------------------------------------------------
  # >>> TRAP3-CC-GUARD-HELPERS-BEGIN  (extracted verbatim by scripts/test-updater-traps-1-and-3.sh)
  _CC_DIR_CANONICAL="${CC_APP_DIR:-$HOME/projects/command-center}"
  _CC_PORT="${CC_PORT:-4000}"
  _CC_PM2_NAMES="blackceo-command-center mission-control command-center"

  # cc_is_valid_checkout — a directory is a real Command Center checkout only if
  # it is a git repo whose origin remote is the blackceo-command-center repo AND
  # it carries a package.json. Remote match is what stops an unrelated
  # ~/projects/command-center scratch dir from being mistaken for the board.
  cc_is_valid_checkout() {
    _ccv_dir="$1"
    [ -n "$_ccv_dir" ] || return 1
    [ -d "$_ccv_dir/.git" ] || return 1
    [ -f "$_ccv_dir/package.json" ] || return 1
    _ccv_remote=$(git -C "$_ccv_dir" remote get-url origin 2>/dev/null || echo "")
    echo "$_ccv_remote" | grep -q 'blackceo-command-center' || return 1
    return 0
  }

  # cc_resolve_existing_dir — echo the first VALIDATED CC checkout on this box.
  # Canonical path first so an already-correct box resolves unchanged; then the
  # documented fleet alternates. Echoes nothing and returns 1 when none exists.
  cc_resolve_existing_dir() {
    # An explicit client app pin must never fall through to another checkout.
    if [ -n "${CC_APP_DIR:-}" ]; then
      cc_is_valid_checkout "$CC_APP_DIR" || return 1
      printf '%s\n' "$CC_APP_DIR"
      return 0
    fi
    # R4 (same fix as _cc_currency_probe): also recognize the Command Center
    # deployed under the OpenClaw root (<root>/command-center).
    for _ccr_cand in \
      "$_CC_DIR_CANONICAL" \
      "/data/projects/command-center" \
      "$HOME/projects/blackceo-command-center" \
      "/data/projects/blackceo-command-center" \
      "$HOME/projects/mission-control" \
      "$HOME/blackceo-command-center" \
      "${OC_ROOT:-$HOME/.openclaw}/command-center" \
      "/opt/mission-control" \
      "/app"
    do
      if cc_is_valid_checkout "$_ccr_cand"; then
        echo "$_ccr_cand"
        return 0
      fi
    done
    return 1
  }

  # cc_running_pm2_app — echo the name of any pm2 app already running a Command
  # Center (canonical or legacy alias). Absence of pm2 is NOT evidence of
  # absence of a CC; it just means this signal abstains.
  cc_running_pm2_app() {
    command -v pm2 >/dev/null 2>&1 || return 1
    _ccp_list=$(pm2 jlist 2>/dev/null || echo "")
    [ -n "$_ccp_list" ] || return 1
    for _ccp_name in $_CC_PM2_NAMES; do
      if printf '%s' "$_ccp_list" \
        | CC_WANT="$_ccp_name" python3 -c 'import json,os,sys
want = os.environ["CC_WANT"]
try:
    apps = json.load(sys.stdin)
except Exception:
    sys.exit(1)
sys.exit(0 if any(a.get("name") == want for a in apps) else 1)' 2>/dev/null; then
        echo "$_ccp_name"
        return 0
      fi
    done
    return 1
  }

  # cc_port_bound — 0 when something is already LISTENING on the CC port.
  # Tries lsof, then ss, then netstat, then an HTTP probe. Every probe missing
  # means "unknown", which returns 1 (abstain) — the checkout and pm2 signals
  # still gate the bootstrap.
  cc_port_bound() {
    if command -v lsof >/dev/null 2>&1; then
      lsof -nP -iTCP:"$_CC_PORT" -sTCP:LISTEN >/dev/null 2>&1 && return 0
      return 1
    fi
    if command -v ss >/dev/null 2>&1; then
      ss -ltn 2>/dev/null | grep -qE "[:.]${_CC_PORT}[[:space:]]" && return 0
      return 1
    fi
    if command -v netstat >/dev/null 2>&1; then
      netstat -an 2>/dev/null | grep -qE "[:.]${_CC_PORT}[[:space:]]+.*LISTEN" && return 0
      return 1
    fi
    if command -v curl >/dev/null 2>&1; then
      curl -fsS -o /dev/null --max-time 5 "http://127.0.0.1:${_CC_PORT}/" 2>/dev/null && return 0
    fi
    return 1
  }

  _CC_DIR="$(cc_resolve_existing_dir || echo "")"
  if [ -n "$_CC_DIR" ]; then
    [ "$_CC_DIR" = "$_CC_DIR_CANONICAL" ] \
      || echo "  ℹ Command Center checkout resolved at non-canonical path: $_CC_DIR"
  else
    # No existing checkout — the canonical path is where a bootstrap would land.
    _CC_DIR="$_CC_DIR_CANONICAL"
  fi
  _CC_RUN_INSTALL="$SKILLS_DIR/32-command-center-setup/scripts/run-full-install.sh"
  # <<< TRAP3-CC-GUARD-HELPERS-END
  # STD001 (Trevor 2026-10-08): interview incomplete 14+ days -> standard company named after the
  # client. Best-effort, never fatal; never writes interview answers or interviewComplete.
  _SP_ENGINE="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/apply-standard-placeholder.py"
  if [ -f "$_SP_ENGINE" ] && [ -f "$OC_WORKSPACE_DEFAULT/.workforce-build-state.json" ]; then
    _SP_LINE="$(python3 "$_SP_ENGINE" --auto --apply --oc-root "$(dirname "$OC_WORKSPACE_DEFAULT")" \
      --build-state-file "$OC_WORKSPACE_DEFAULT/.workforce-build-state.json" 2>&1 | tail -n 1)" || true
    echo "  STANDARD_PLACEHOLDER: ${_SP_LINE:-no output}"
  fi
  # Resolve client identity from build-state once (used by BOTH the refresh and
  # the F10 bootstrap branch). An interview-completed box has these populated.
  _STATE_FILE="$OC_WORKSPACE_DEFAULT/.workforce-build-state.json"
  _CC_SLUG=""
  _CC_COMPANY=""
  _CC_EMAIL=""
  if [ -f "$_STATE_FILE" ]; then
    # P1-3: build-workforce.py now writes the slug as `companySlug` (canonical) and
    # `clientSlug` (transition alias). Read companySlug first, fall back to clientSlug,
    # so both build-state generations resolve. jq fallback chain (was: clientSlug-only).
    _CC_SLUG=$(jq -r '.companySlug // .clientSlug // .slug // ""' "$_STATE_FILE" 2>/dev/null || echo "")
    _CC_COMPANY=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("companyName",""))' "$_STATE_FILE" 2>/dev/null || echo "")
    _CC_EMAIL=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("contactEmail",""))' "$_STATE_FILE" 2>/dev/null || echo "")
  fi
  # ----------------------------------------------------------
  # D5-PRE (stale-checkout guard): both D5 branches below run the ON-BOX Skill-32
  # installer ($SKILLS_DIR/32-command-center-setup/scripts/run-full-install.sh).
  # But the copy loop only refreshes Skill 32 when it is in THIS run's copy set —
  # an `--only <not-32>` run (or a resume/closeout path) leaves a STALE on-box
  # installer, yet D5 invokes it unconditionally. A stale installer silently
  # lacks cc_mirror_api_auth_to_agent_secrets (Skill-32 v12.9.31), so it writes
  # the token to CC .env.local but never mirrors it to $OC_ROOT/secrets/.env —
  # the server is half-provisioned and dept-agent write-backs 401 (root cause of
  # boxes that "provisioned" but stayed dispatch-dead). Fix: bring the on-box
  # Skill-32 folder CURRENT from the freshly-cloned source BEFORE running it, so
  # the installer that runs always carries the latest provisioning logic. Version-
  # gated (skill-version.txt compare) so it is a no-op when already current; best-
  # effort and never fatal.
  if [ -n "${ONBOARDING_DIR:-}" ] \
     && [ -f "$ONBOARDING_DIR/32-command-center-setup/scripts/run-full-install.sh" ]; then
    _CC_SRC_VER=$(tr -d '[:space:]' < "$ONBOARDING_DIR/32-command-center-setup/skill-version.txt" 2>/dev/null || echo "")
    _CC_DST_VER=$(tr -d '[:space:]' < "$SKILLS_DIR/32-command-center-setup/skill-version.txt" 2>/dev/null || echo "")
    if [ -n "$_CC_SRC_VER" ] && [ "$_CC_SRC_VER" != "$_CC_DST_VER" ]; then
      echo "  [D5-PRE] Refreshing on-box Skill 32 (${_CC_DST_VER:-none} -> ${_CC_SRC_VER}) before running the CC installer (stale-checkout guard)..."
      # GUARDED: same class again, and the likeliest of the three to be hit.
      # Command Center scripts are the measured source of root-run python on
      # these boxes, so Skill 32 is where root-owned __pycache__ appears first.
      oc_remove_tree_guarded "$SKILLS_DIR/32-command-center-setup" "skill"
      cp -R "$ONBOARDING_DIR/32-command-center-setup" "$SKILLS_DIR/"
      command -v obs_set_status >/dev/null 2>&1 && obs_set_status "32-command-center-setup" "downloaded"
    fi
  fi

  # Bug B fix: _cc_currency_probe was called from exactly ONE place in this
  # script -- inside the _SAME_VERSION_RECHECK branch far above, which is
  # ONLY entered on a same-version re-roll. On a version-bump roll (the
  # NORMAL case -- every box's version differs from the new release) that
  # branch is never reached, so .command-center-state was never written at
  # all. PROVEN LIVE: a canary run going v21.1.0 -> v21.4.43 produced no
  # `[CC CURRENCY]` line whatsoever. Call it here too, unconditionally, on
  # every full pass -- this call is MARKER-WRITE/REPORT ONLY: the return
  # value is intentionally discarded and must NEVER gate or alter anything
  # below (the full pass already performs the actual CC refresh via
  # run-full-install.sh in the branches that follow). The recheck-branch call
  # above is untouched and still gates its own early exit.
  _cc_currency_probe || true

  # R16: Command Center (v7.4.0+) needs MC_PERSONA_COMPANY_CONTEXTS_JSON in its
  # PERSISTED service env, or every new task sticks on "Missing: persona". Only a
  # fresh interview launch wrote it. Write + verify it on EVERY roll (never
  # overwrites a valid value). Advisory: the "persona-contexts:" line is lifted
  # into the fleet check; failure here never aborts the update.
  if cc_is_valid_checkout "$_CC_DIR" && [ -f "$SKILLS_DIR/shared-utils/ensure_persona_contexts.py" ]; then
    python3 "$SKILLS_DIR/shared-utils/ensure_persona_contexts.py" --app "$_CC_DIR" 2>&1 | sed 's/^/  /' || true
  fi

  # Command Center provisioning self-heal, every roll (idempotent, advisory, never aborts the update):
  #  * cc-interview-flag: an interview finished through the script / Telegram path left
  #    clients.interview_complete at 0, so task ingest parked every task in General Task. Mirrored only
  #    when build-state interviewComplete is exactly true.
  #  * cc-company-slug: more than one companies row and no COMPANY_SLUG rejects every task.
  #  * cc-tenant-registry: a public host without Access issuer/audience/subjects locks the owner out
  #    after Cloudflare sign-in. Boxes hold no Cloudflare credentials, so this only reports, on a
  #    greppable CC_TENANT_REGISTRY_ACCESS_MISSING line.
  if cc_is_valid_checkout "$_CC_DIR"; then
    if [ -f "$SKILLS_DIR/shared-utils/ensure_cc_interview_flag.py" ]; then
      python3 "$SKILLS_DIR/shared-utils/ensure_cc_interview_flag.py" --app "$_CC_DIR" \
        --state "$_STATE_FILE" 2>&1 | sed 's/^/  /' || true
    fi
    if [ -f "$SKILLS_DIR/shared-utils/ensure_cc_tenant_env.py" ]; then
      python3 "$SKILLS_DIR/shared-utils/ensure_cc_tenant_env.py" --app "$_CC_DIR" 2>&1 | sed 's/^/  /' || true
    fi
  fi

  # >>> TRAP3-CC-BOOTSTRAP-BRANCH-BEGIN  (extracted verbatim by scripts/test-updater-traps-1-and-3.sh)
  #
  # U005 -- EXIT-CODE CONTRACT (STAMP/CC-REFRESH ORDERING):
  # The .onboarding-version stamp was written ABOVE this point and certifies
  # that skills CONTENT is current. Command Center infrastructure steps below
  # are ADVISORY: they do not invalidate the content stamp. The exit-code
  # contract is therefore:
  #   exit 0 = skills content current, CC infrastructure refreshed/bootstrapped
  #   exit 1 = stamp WITHHELD (content mismatch, manifest failure, etc.)
  #   exit 2 = skills content current, CC infrastructure INCOMPLETE (advisory)
  # Fleet drivers read exit 2 as "box has current skills; CC needs attention."
  # This contract is asserted by U002 and structuralized by U005.
  #
  if cc_is_valid_checkout "$_CC_DIR" && [ ! -f "$_CC_RUN_INSTALL" ]; then
    echo "FATAL: Command Center exists at $_CC_DIR but the current Skill-32 updater is missing: $_CC_RUN_INSTALL" >&2
    echo "       Refusing a partial one-repo update." >&2
    echo "       ADVISORY: skills CONTENT is current (.onboarding-version stamp written); CC installer missing, refresh deferred." >&2
    exit 2
  fi
  # QC2 fix (WS20 step 5): track what the CC section actually did so the
  # record says refreshed/skipped/pending/refused, never a bare "reached".
  _OC_D8_CC_WORD="not-run"; _OC_D8_CC_DETAIL="CC section did not run"
  if cc_is_valid_checkout "$_CC_DIR" && [ -f "$_CC_RUN_INSTALL" ]; then
    echo ""
    # DIRTY-CHECKOUT GUARD (defect fix): `run-full-install.sh --update-only` does
    # a `git pull`, which is unsafe (and unpredictable) against a checkout that
    # carries uncommitted local changes. On 2 of 3 pilot boxes THIS is what made
    # the CC refresh fail below, which used to `exit 2` and abort the ENTIRE
    # updater before the PENDING-flag lifecycle (further down this script) ever
    # ran -- a dirty client checkout must never take down the whole update. Fix:
    # detect dirty BEFORE attempting the pull, skip ONLY the CC refresh, report
    # it as a WARNING with the exact remediation, and fall through so every
    # unrelated step below (including the PENDING-flag lifecycle) still runs.
    # Nothing is stashed, reset, or discarded here -- uncommitted work on a
    # client box is load-bearing (same rule _cc_currency_probe's own dirty-state
    # marker already follows). This is intentionally NOT the same code path as
    # the genuine installer-failure / not-on-origin-main cases below (U005
    # exit-2 advisory, unchanged) -- those remain fatal-to-this-section by
    # design; a dirty tree is a different, recoverable, expected condition.
    # TRACKED changes only — the canonical spelling, inline because this block
    # is extracted verbatim and sourced standalone by
    # scripts/test-updater-traps-1-and-3.sh. A tree whose only difference is
    # untracked files pulls fine, so it is refreshed, not skipped.
    # >>> CC-GATE-BEGIN  (extracted verbatim by scripts/test-cc-update-leftovers.sh)
    # ONB-CCLEFTOVERS: an interrupted earlier update (unmerged index, merge/rebase/cherry-pick in
    # progress, stash-pop conflict) is tracked dirt to the gate below, so the refresh used to be
    # SKIPPED and the installer's own recovery never ran. Run the SAME recovery first (the client's
    # edits go to a cc-rescue/<stamp> branch plus copies; untracked files are never touched). The gate
    # below is unchanged: ordinary uncommitted client edits are still judged exactly as before.
    _CC_LEFTOVER_LIB="$(dirname "$_CC_RUN_INSTALL")/cc-leftover-lib.sh"
    _CC_LEFTOVER_FAILED=0
    _CC_GD="$(git -C "$_CC_DIR" rev-parse --absolute-git-dir 2>/dev/null || true)"
    if [ -n "$_CC_GD" ] && [ ! -f "$_CC_LEFTOVER_LIB" ] && [ -e "$_CC_GD/onboarding-cc-leftover-unresolved" ]; then
      # a failed recovery left its marker and the recovery code is not here: fail CLOSED
      _CC_LEFTOVER_FAILED=1
    fi
    if [ -f "$_CC_LEFTOVER_LIB" ] && [ -n "$_CC_GD" ] \
       && { [ -e "$_CC_GD/onboarding-cc-leftover-unresolved" ] || [ -e "$_CC_GD/MERGE_HEAD" ] || [ -d "$_CC_GD/rebase-merge" ] || [ -d "$_CC_GD/rebase-apply" ] \
            || [ -e "$_CC_GD/CHERRY_PICK_HEAD" ] || [ -e "$_CC_GD/REVERT_HEAD" ] \
            || [ -n "$(git -C "$_CC_DIR" ls-files -u 2>/dev/null | head -n 1)" ]; }; then
      rm -f "$_CC_GD/onboarding-cc-leftover-note.txt" 2>/dev/null || true
      _CC_LEFTOVER_FAILED=1
      _CC_LO_OP_LIVE=0
      if [ -e "$_CC_GD/MERGE_HEAD" ] || [ -d "$_CC_GD/rebase-merge" ] || [ -d "$_CC_GD/rebase-apply" ] \
         || [ -e "$_CC_GD/CHERRY_PICK_HEAD" ] || [ -e "$_CC_GD/REVERT_HEAD" ] \
         || [ -n "$(git -C "$_CC_DIR" ls-files -u 2>/dev/null | head -n 1)" ]; then _CC_LO_OP_LIVE=1; fi
      if ( log() { printf '%s [%-5s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" >>"$LOG_FILE"; }
           source "$_CC_LEFTOVER_LIB" && cc_recover_interrupted_state "$_CC_DIR" ) >>"$LOG_FILE" 2>&1; then
        _CC_LEFTOVER_FAILED=0
        if [ "$_CC_LO_OP_LIVE" = 1 ]; then
          echo "  Command Center checkout carried an unfinished earlier git operation — cleared before the refresh (client edits kept)."
        else
          echo "  Command Center checkout had only a stale marker from an earlier failed recovery (no unfinished git operation was left) — the marker was cleared before the refresh."
        fi
      else
        echo "  ⚠ Command Center checkout carries an unfinished earlier git operation that could not be cleared safely — no client edit was lost; the refresh is SKIPPED." >&2
      fi
      if [ -s "$_CC_GD/onboarding-cc-leftover-note.txt" ]; then
        while IFS= read -r _cc_lo_line; do
          [ -n "$_cc_lo_line" ] && echo "  ⚠ NOTE FOR OPERATOR (Command Center leftovers): $_cc_lo_line"
        done < "$_CC_GD/onboarding-cc-leftover-note.txt"
        rm -f "$_CC_GD/onboarding-cc-leftover-note.txt" 2>/dev/null || true
      fi
    fi
    _CC_DIRTY_STATUS="$(git -C "$_CC_DIR" status --porcelain 2>/dev/null | grep -v '^??' || true)"
    _CC_UNTRACKED_N="$(git -C "$_CC_DIR" status --porcelain 2>/dev/null | grep -c '^??' || true)"
    _CC_UNTRACKED_N="$(printf '%s' "${_CC_UNTRACKED_N:-0}" | tr -d '[:space:]')"
    if [ "$_CC_LEFTOVER_FAILED" = "1" ]; then
      # The recovery could not finish. The leftover is now plain tracked dirt, so the ordinary overlap
      # check below could let a fast-forward and a deploy through (with conflict markers still in the
      # live tree). A failed recovery always takes the SKIP branch; it never reaches that check.
      [ -n "$_CC_DIRTY_STATUS" ] || _CC_DIRTY_STATUS="(an unfinished earlier git operation that could not be cleared safely)"
    elif [ -n "$_CC_DIRTY_STATUS" ]; then
      # Local edits only block when upstream touched the same files; otherwise
      # the installer's ff merge keeps them (it never resets or stashes).
      _CC_OV=""; _CC_OV_RC=2
      if declare -F cc_dirty_overlap >/dev/null 2>&1; then
        if _CC_OV="$(cc_dirty_overlap "$_CC_DIR")"; then _CC_OV_RC=0; else _CC_OV_RC=$?; fi
      fi
      if [ "$_CC_OV_RC" = "0" ]; then
        _CC_PRESERVED="$(printf '%s\n' "$_CC_DIRTY_STATUS" | wc -l | tr -d '[:space:]')"
        echo "  — Command Center checkout has $_CC_PRESERVED locally modified tracked file(s), none changed upstream — refresh proceeds (local-edits-preserved=$_CC_PRESERVED)."
        _CC_DIRTY_STATUS=""
      fi
    fi
    # Said only when the refresh really proceeds: never directly before a "refresh SKIPPED".
    [ "${_CC_UNTRACKED_N:-0}" = "0" ] || [ -n "$_CC_DIRTY_STATUS" ] || \
      echo "  Command Center checkout has $_CC_UNTRACKED_N untracked file(s) — not dirt, refresh proceeds."
    if [ -n "$_CC_DIRTY_STATUS" ]; then
      _OC_D8_CC_WORD="skipped"; _OC_D8_CC_DETAIL="refresh skipped (dirty/unfinished checkout)"
      if [ "$_CC_LEFTOVER_FAILED" = "1" ]; then
        echo "  ⚠ Command Center checkout at $_CC_DIR carries an unfinished earlier git operation that could not be cleared safely — refresh SKIPPED." >&2
        # Only claim what is true right now: the lines are built from the CUMULATIVE marker (every rescue
        # branch any failed attempt made, every file an attempt really returned to the committed version)
        # and the live git refs, never from the newest attempt alone.
        _CC_LO_MARK="$_CC_GD/onboarding-cc-leftover-unresolved"
        _CC_LO_TXT=""; _CC_LO_BRS=""
        if [ -f "$_CC_LEFTOVER_LIB" ]; then
          _CC_LO_TXT="$( ( source "$_CC_LEFTOVER_LIB" && cc_leftover_skip_text "$_CC_DIR" ) 2>/dev/null || true )"
          _CC_LO_BRS="$( ( source "$_CC_LEFTOVER_LIB" && cc_leftover_branch_list "$_CC_DIR" ) 2>/dev/null || true )"
        fi
        _CC_LO_OPEN=0
        if [ -e "$_CC_GD/MERGE_HEAD" ] || [ -d "$_CC_GD/rebase-merge" ] || [ -d "$_CC_GD/rebase-apply" ] \
           || [ -e "$_CC_GD/CHERRY_PICK_HEAD" ] || [ -e "$_CC_GD/REVERT_HEAD" ] \
           || [ -n "$(git -C "$_CC_DIR" ls-files -u 2>/dev/null | head -n 1)" ]; then _CC_LO_OPEN=1; fi
        if [ -n "$_CC_LO_TXT" ]; then
          printf '%s\n' "$_CC_LO_TXT" | sed 's/^/    /' >&2
        else
          echo "    The earlier failed recovery's marker $_CC_LO_MARK lists what it saved and changed; the recovery code is not available here to read it, so read it before touching the checkout." >&2
        fi
        echo "    The updater retries the recovery on every roll and does not refresh Command Center until it succeeds." >&2
      else
        echo "  ⚠ Command Center checkout at $_CC_DIR has UNCOMMITTED local changes to TRACKED files — refresh SKIPPED." >&2
        echo "    A git pull against a dirty tree is unsafe, so nothing was pulled, reset, or discarded." >&2
      fi
      printf '%s\n' "$_CC_DIRTY_STATUS" | head -n 10 | sed 's/^/      /' >&2
      if [ -n "${_CC_OV:-}" ]; then
        echo "    BLOCKED BY (modified locally AND changed upstream):" >&2
        printf '%s\n' "$_CC_OV" | head -n 20 | sed 's/^/      /' >&2
      fi
      echo "    REMEDIATION: on this box, run:" >&2
      echo "      cd \"$_CC_DIR\" && git status --short" >&2
      if [ "$_CC_LEFTOVER_FAILED" = "1" ]; then
        if [ -n "$_CC_LO_BRS" ]; then
          while IFS= read -r _cc_lo_b; do
            [ -z "$_cc_lo_b" ] || echo "      git show $_cc_lo_b   # the client's edits are saved on this branch and in .client-preserved/" >&2
          done <<EOF_CC_LO_BRS
$_CC_LO_BRS
EOF_CC_LO_BRS
        fi
        [ "$_CC_LO_OPEN" != "1" ] || echo "      then finish or abandon the unfinished git operation by hand (or leave it: the next roll retries the recovery)" >&2
      else
        echo "      git stash                    # to park the changes, OR" >&2
        echo "      git add -A && git commit      # to keep them" >&2
      fi
      echo "    then re-run the updater to pick up the Command Center refresh." >&2
      echo "    Skills content is current; the rest of this update continues normally." >&2
    # <<< CC-GATE-END
    else
      # CONTRACT CHECK (WARN-only on an update roll). The CC ships
      # scripts/openclaw-contract-check.mjs, which proves the config/runtime
      # contract this updater is about to refresh against. A code-only roll
      # must never be blocked by it -- report and continue; run-full-install.sh
      # is where a FULL install makes it fatal.
      _CC_CONTRACT="$_CC_DIR/scripts/openclaw-contract-check.mjs"
      if [ -f "$_CC_CONTRACT" ] && command -v node >/dev/null 2>&1; then
        if bash "$SKILLS_DIR/32-command-center-setup/scripts/run-bounded.sh" 120 node "$_CC_CONTRACT" >>"$LOG_FILE" 2>&1; then
          echo "  ✓ CC contract check passed"
        else
          echo "  ⚠ CC contract check reported issues (WARN on an update roll; see $LOG_FILE). Refresh continues." >&2
        fi
      elif [ -f "$_CC_CONTRACT" ]; then
        echo "  — CC contract check present but node is not on PATH — skipped (not a failure)."
      fi
      echo "  Refreshing Command Center web app (CC #108/#109/#112 — git pull + db:push + workspace seed + sync-departments)..."
      # Pin the exact validated checkout. Without --app-dir, non-canonical fleet
      # layouts silently refreshed $HOME/projects/command-center instead (or did
      # nothing). The installer also proves it is on the origin default branch,
      # contains latest origin/main, and ends on a freshly-built GREEN deployment.
      if ONBOARDING_VERSION="${ONBOARDING_VERSION:-}" bash "$_CC_RUN_INSTALL" --update-only --app-dir "$_CC_DIR" \
          "${_CC_SLUG:-}" "${_CC_COMPANY:-}" "${_CC_EMAIL:-}" >>"$LOG_FILE" 2>&1; then
        _CC_BRANCH="$(git -C "$_CC_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
        # `|| true`: a checkout with no refs/remotes/origin/HEAD (never cloned
        # with it) fails this pipeline under pipefail, and set -e then aborted
        # the whole updater here -- exit 1, no message, AFTER the stamp.
        _CC_DEFAULT="$(git -C "$_CC_DIR" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null | sed 's|^origin/||' || true)"
        [ -n "$_CC_DEFAULT" ] || _CC_DEFAULT="main"
        if [ "$_CC_BRANCH" != "$_CC_DEFAULT" ] \
           || ! git -C "$_CC_DIR" merge-base --is-ancestor "origin/$_CC_DEFAULT" HEAD 2>/dev/null; then
          # Residual mismatch: the installer's phase=6 now converges a checkout
          # that contains the pinned release but is behind origin/<default>.
          # If one still slips through, route it through ONE convergence attempt
          # before failing — the ff-only merge preserves local commits or
          # refuses (never a reset/stash/discard), and a merely-stale checkout
          # must not be a bare FATAL that skips the CC steps below.
          if [ "$_CC_BRANCH" = "$_CC_DEFAULT" ] \
             && git -C "$_CC_DIR" fetch --quiet origin "+refs/heads/$_CC_DEFAULT:refs/remotes/origin/$_CC_DEFAULT" >>"$LOG_FILE" 2>&1 \
             && git -C "$_CC_DIR" -c user.name="Command Center Updater" -c user.email="updater@localhost" merge --ff-only "origin/$_CC_DEFAULT" >>"$LOG_FILE" 2>&1 \
             && git -C "$_CC_DIR" merge-base --is-ancestor "origin/$_CC_DEFAULT" HEAD 2>/dev/null; then
            echo "  ✓ Command Center checkout converged to origin/$_CC_DEFAULT after the installer returned (one ff-only attempt)"
          else
            echo "FATAL: Command Center installer returned success but checkout is not current on origin/$_CC_DEFAULT" >&2
            echo "       ADVISORY: skills CONTENT is current (.onboarding-version stamp written); CC checkout not on origin/$_CC_DEFAULT." >&2
            exit 2
          fi
        fi
        _OC_D8_CC_WORD="ok"; _OC_D8_CC_DETAIL="refreshed on origin/$_CC_DEFAULT"
        echo "  ✓ Command Center app refreshed, current on origin/$_CC_DEFAULT, rebuilt, and health-verified"
        # Report a branch switch the installer made (checkout was not on the default branch).
        _CC_BRANCH_NOTE_FILE="$(git -C "$_CC_DIR" rev-parse --absolute-git-dir 2>/dev/null)/onboarding-cc-branch-note.txt"
        if [ -s "$_CC_BRANCH_NOTE_FILE" ]; then
          echo "  ⚠ NOTE FOR OPERATOR (Command Center branch): $(cat "$_CC_BRANCH_NOTE_FILE")"
        fi
        _CC_LEFTOVER_NOTE_FILE="$(git -C "$_CC_DIR" rev-parse --absolute-git-dir 2>/dev/null)/onboarding-cc-leftover-note.txt"
        if [ -s "$_CC_LEFTOVER_NOTE_FILE" ]; then
          while IFS= read -r _cc_lo_line; do
            [ -n "$_cc_lo_line" ] && echo "  ⚠ NOTE FOR OPERATOR (Command Center leftovers): $_cc_lo_line"
          done < "$_CC_LEFTOVER_NOTE_FILE"
        fi
        # Refresh outcome and parity outcome are separate facts. The installer
        # no longer fails an --update-only roll on a parity finding, so surface
        # it here as its own line instead of letting a green refresh imply a
        # reconciled roster.
        _CC_PARITY_N="$(python3 -c "
import json,sys
try:
    d=json.load(open(sys.argv[1]))
    v=d.get('commandCenterDeptRuntimeParity')
    print('' if v is True or v is None else ('script-missing' if v=='script-missing' else 'warn'))
except Exception:
    print('')
" "$OC_WORKSPACE_DEFAULT/.workforce-build-state.json" 2>/dev/null || echo "")"
        if [ "${_CC_PARITY_N:-}" = "warn" ]; then
          echo "    CC refreshed to $(cat "$_CC_DIR/package.json" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("version","?"))' 2>/dev/null || echo "?"); parity guard WARN: department(s) on the board have no matching runtime entry — run materialize-dept-agents.sh to reconcile (the app itself is current)."
        fi
        # Schema 133 is available only AFTER the verified CC upgrade. This scoped
        # synchronizer never seeds identities or binds another company's runtime.
        _CC_BINDING_SYNC="$SKILLS_DIR/shared-utils/sync_ceo_runtime_bindings.py"
        if [ -f "$_CC_BINDING_SYNC" ] && [ -n "${_CC_SLUG:-}" ]; then
          python3 "$_CC_BINDING_SYNC" --db "$_CC_DIR/mission-control.db" \
            --config "$OC_ROOT/openclaw.json" --company-slug "$_CC_SLUG" \
            --build-state "$OC_WORKSPACE_DEFAULT/.workforce-build-state.json" >>"$LOG_FILE" 2>&1 \
            || echo "  Runtime binding remains unproven; see update log (no identity fabricated)."
        fi
      else
        _CC_INSTALL_RC=$?
        if [ "$_CC_INSTALL_RC" -eq 8 ]; then
          echo "PENDING: skills content is current; interview launch prerequisites remain unresolved (this is not proof of a failed app deployment)." >&2
          echo "         Read the client-scoped interviewLaunch receipt and $OC_WORKSPACE_DEFAULT/.command-center-install.log; resume through this updater." >&2
          exit 8
        fi
        _CC_LEFTOVER_NOTE_FILE="$(git -C "$_CC_DIR" rev-parse --absolute-git-dir 2>/dev/null)/onboarding-cc-leftover-note.txt"
        if [ -s "$_CC_LEFTOVER_NOTE_FILE" ]; then
          while IFS= read -r _cc_lo_line; do
            [ -n "$_cc_lo_line" ] && echo "  ⚠ NOTE FOR OPERATOR (Command Center leftovers): $_cc_lo_line" >&2
          done < "$_CC_LEFTOVER_NOTE_FILE"
        fi
        echo "FATAL: Command Center refresh failed or rolled back; skills content is current but CC web-app is NOT fully refreshed." >&2
        echo "       Check $OC_WORKSPACE_DEFAULT/.command-center-install.log and re-run the updater." >&2
        echo "       ADVISORY: skills CONTENT is current (.onboarding-version stamp written); CC web-app refresh FAILED — check install log." >&2
        exit 2
      fi
    fi
  elif [ -f "$_CC_RUN_INSTALL" ]; then
    # F10 — CC bootstrap on update. The refresh branch above is the path for a
    # box that already HAS a Command Center; this branch is strictly for a box
    # that has NONE. Run run-full-install.sh in FULL mode (clone + npm install +
    # db:push + Phase 6b workspace seed + sync-departments + pm2 start) so the
    # update path truly converges to the install path.
    #
    # TRAP-3: bootstrap is now gated on PROVEN ABSENCE, checked three
    # independent ways, because run-full-install.sh in FULL mode is destructive
    # to an existing board (it pm2-deletes the canonical app and restarts from
    # its own fresh clone). ANY positive existence signal aborts the bootstrap
    # and says so out loud. The previous gate leaned on build-state
    # slug/company/email being populated; an empty contactEmail is an accident
    # of interview state, not a statement about whether a CC exists.

    # PLACEHOLDER-SLUG BOOTSTRAP (bootstrap gap fix, 2026-07-28): companySlug /
    # clientSlug is written by build-workforce.py ONLY at interview-completion
    # (see build-state-schema.json) — so a box with no CC and no completed
    # interview deferred here FOREVER on "interview not completed," blocked on
    # the very artifact only the interview produces. Per OQ-1 the LOCKED
    # No owner-name-as-business fallback, except the STD001 standard placeholder, which applies
    # only after 14 days with an incomplete interview and records companyMode=standard-placeholder.
    # A first onboarding must have the
    # two explicit answers; updater recovery reuses the saved intake silently.
    if [ -z "$_CC_SLUG" ]; then
      _CC_IDENTITY_HELPER="$SKILLS_DIR/../scripts/onboarding-identity.py"
      _CC_IDENTITY_RESULT=""
      if [ -f "$_CC_IDENTITY_HELPER" ]; then
        _CC_IDENTITY_RESULT=$(python3 "$_CC_IDENTITY_HELPER" --root "$SKILLS_DIR/.." --workspace "$(dirname "$_STATE_FILE")") || _CC_IDENTITY_RESULT=""
      fi
      if [ -n "$_CC_IDENTITY_RESULT" ]; then
        _CC_SLUG=$(printf '%s' "$_CC_IDENTITY_RESULT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("companySlug", ""))')
        _CC_COMPANY=$(printf '%s' "$_CC_IDENTITY_RESULT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("companyName", ""))')
        OPENCLAW_OWNER_NAME=$(printf '%s' "$_CC_IDENTITY_RESULT" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("ownerName", ""))')
        export OPENCLAW_OWNER_NAME
        [ -n "$_CC_EMAIL" ] || _CC_EMAIL="pending+${_CC_SLUG}@zerohumanworkforce.com"
      else
        echo "  Client identity pending: ask the ZHC owner/client name and company name before new onboarding; no company name was guessed."
      fi
    fi

    _CC_EXISTS_REASON=""
    if cc_is_valid_checkout "$_CC_DIR"; then
      _CC_EXISTS_REASON="a valid Command Center checkout is present at $_CC_DIR"
    fi
    if [ -z "$_CC_EXISTS_REASON" ]; then
      _CC_PM2_FOUND="$(cc_running_pm2_app || echo "")"
      [ -n "$_CC_PM2_FOUND" ] \
        && _CC_EXISTS_REASON="pm2 is already running a Command Center app named '$_CC_PM2_FOUND'"
    fi
    if [ -z "$_CC_EXISTS_REASON" ] && cc_port_bound; then
      _CC_EXISTS_REASON="port $_CC_PORT is already bound by a listening process"
    fi

    # Poisoned-target guard: run-full-install.sh only clones when
    # $DASHBOARD_DIR/.git is ABSENT (run-full-install.sh:1132). If the canonical
    # path already holds some OTHER git repo, the installer skips the clone and
    # silently adopts that repo as the Command Center. Refuse loudly instead.
    _CC_TARGET_BLOCKED=""
    if [ -z "$_CC_EXISTS_REASON" ] && [ -d "$_CC_DIR_CANONICAL/.git" ] \
       && ! cc_is_valid_checkout "$_CC_DIR_CANONICAL"; then
      _CC_TARGET_BLOCKED="$_CC_DIR_CANONICAL contains a git repo that is NOT blackceo-command-center"
    fi

    if [ -n "$_CC_TARGET_BLOCKED" ]; then
      _OC_D8_CC_WORD="refused"; _OC_D8_CC_DETAIL="bootstrap refused (poisoned target)"
      echo ""
      echo "  ⚠ Command Center bootstrap REFUSED — $_CC_TARGET_BLOCKED."
      echo "    The installer skips its clone when a .git is already present, so it would"
      echo "    adopt that unrelated repo as the Command Center. Move or remove that"
      echo "    directory, then re-run the update."
    elif [ -n "$_CC_EXISTS_REASON" ]; then
      _OC_D8_CC_WORD="skipped"; _OC_D8_CC_DETAIL="bootstrap skipped (CC already present)"
      echo ""
      echo "  ⏭ Command Center bootstrap SKIPPED — this box already has one: $_CC_EXISTS_REASON."
      echo "    Bootstrap is only for a box with NO Command Center. Running the full"
      echo "    installer here would clone a second copy, pm2-delete the running app and"
      echo "    restart from the new clone (service outage + divergent mission-control.db)."
      echo "    If this box genuinely needs a rebuild, run run-full-install.sh manually."
    elif [ -n "$_CC_SLUG" ] && [ -n "$_CC_COMPANY" ] && [ -n "$_CC_EMAIL" ]; then
      # Absence proven. slug+company+email are required ARGUMENTS of a full
      # install (run-full-install.sh:73-83 hard-exits without all three) — an
      # input-completeness precondition, not the safety guard.
      echo ""
      echo "  Command Center not present on this box (no checkout, no pm2 app, port $_CC_PORT free) — bootstrapping full install (clone + db:push + workspace seed + sync)..."
      if bash "$_CC_RUN_INSTALL" "$_CC_SLUG" "$_CC_COMPANY" "$_CC_EMAIL" >>"$LOG_FILE" 2>&1; then
        _OC_D8_CC_WORD="ok"; _OC_D8_CC_DETAIL="bootstrapped (shell install completed)"
        echo "  ✓ Command Center shell installation completed; interviewLaunch receipt separately records verified public prerequisites (provider liveness remains unverified)"
        _CC_BINDING_SYNC="$SKILLS_DIR/shared-utils/sync_ceo_runtime_bindings.py"
        if [ -f "$_CC_BINDING_SYNC" ]; then
          python3 "$_CC_BINDING_SYNC" --db "$_CC_DIR_CANONICAL/mission-control.db" \
            --config "$OC_ROOT/openclaw.json" --company-slug "$_CC_SLUG" \
            --build-state "$OC_WORKSPACE_DEFAULT/.workforce-build-state.json" >>"$LOG_FILE" 2>&1 \
            || echo "  Runtime binding remains unproven; see update log (no identity fabricated)."
        fi
      else
        _CC_INSTALL_RC=$?
        if [ "$_CC_INSTALL_RC" -eq 8 ]; then
          echo "PENDING: skills content is current; interview launch prerequisites remain unresolved (this is not proof of a failed app deployment)." >&2
          echo "         Read the client-scoped interviewLaunch receipt and $OC_WORKSPACE_DEFAULT/.command-center-install.log; resume through this updater." >&2
          exit 8
        fi
        echo "FATAL: Command Center bootstrap failed; skills content is current but CC web-app was not bootstrapped." >&2
        echo "       Check $OC_WORKSPACE_DEFAULT/.command-center-install.log and re-run." >&2
        echo "       ADVISORY: skills CONTENT is current (.onboarding-version stamp written); CC bootstrap FAILED." >&2
        exit 2
      fi
    elif [ -n "$_CC_SLUG" ]; then
      _OC_D8_CC_WORD="pending"; _OC_D8_CC_DETAIL="not provisioned (missing company/email)"
      echo ""
      echo "  ℹ Command Center not provisioned and build-state is missing company/email — launch PENDING: installation identity needs slug+company+email; skills installed does not mean interview ready."
    else
      _OC_D8_CC_WORD="pending"; _OC_D8_CC_DETAIL="not provisioned (no client slug)"
      echo ""
      echo "  ℹ Command Center not provisioned and build-state has no client slug — launch PENDING: installation owner identity unresolved; interview answers are not required to initialize it."
    fi
  fi
  # <<< TRAP3-CC-BOOTSTRAP-BRANCH-END

  # WS20 step 5 record: the Command Center update and rebuild (with migration
  # 188 from WS6) is the step that just closed above. Steps 4 (shared files) and
  # 8 (personas) are recorded where they run below.
  oc_dec8_record_existing_step command-center "${_OC_D8_CC_WORD:-not-run}" "${_OC_D8_CC_DETAIL:-CC section outcome unknown}"
  # WS20 step 6 (CORE-10): the ONE conversion call, after the Command Center
  # refresh above, whose build the retire proofs read. Check first; apply only
  # when the plan says work; one status word into the record; never stops the
  # roll. WS20-a's client sentence rides the first converting run only.
  # CORE-10: the ONE conversion call, after the Command Center refresh above,
  # whose build the retire proofs read. Add and retire run in this single
  # `--phase convert` pass, so the live count never rises (defect 10). The
  # 200-store limit step near the top of main() runs long before this line
  # (asserted by tests/unit/core-company-updater-contract.test.sh); the
  # converter's own pre-check is what refuses when the limit is too low.
  oc_convert_core_company convert
  # CANARY-R6-M3: latch a failed convert so the final verdict cannot exit 0.
  # oc_convert_core_company records refusals only as warnings and always
  # returns 0 ("roll continues"); without this latch the roll saw updater_rc=0
  # and reported `updated` while the converter had FAILED (Monique canary5
  # pass 1: STATUS=failed rc=4, receipt completed=false). Default-deny
  # (round 1, QC): latch UNLESS the word is a clean success
  # (consolidated|not-applicable|added|retired) or the convert never ran
  # ("" / not-run: off mode, no python3, missing tool). An unknown word is
  # spec 3.0 "recorded as failed", so it latches here too -- an allowlist of
  # failure words let bogusword escape to a false `updated`.
  case "${_OC_CC_STATUS:-}" in
    consolidated|not-applicable|added|retired|"")
      ;;
    not-run)
      ;;
    *)
      _CC_CONVERT_FATAL="yes"
      _CC_CONVERT_DETAIL="core-company convert STATUS=${_OC_CC_STATUS} (live=${_OC_CC_LIVE:-?} expected=${_OC_CC_EXPECTED:-?}); box NOT consolidated -- see the converter receipt (.core-company-convert.receipt.json) and the run record warnings"
      echo "  ⚠ [core-company] conversion NOT complete (STATUS=${_OC_CC_STATUS}) -- this run will NOT report success (exit 2 at the final verdict)" >&2
      ;;
  esac
  # WS20 step 6 record: the one conversion call above set the status word.
  oc_dec8_record_cc_from_call
  # WS20 step 7: own files (core_files.py, WS19) -- guarded, one warning when
  # the script is not on the box yet.
  oc_dec8_core_files_step
  # WS20 step 8: persona maps (WS13). The box-side wiring step is the same
  # idempotent call the CC step uses; with WS13 merged the maps it reads carry
  # the departments. Guarded, never stops the roll.
  oc_dec8_personas_step
  # WS20 step 9: embeddings (WS14 order), verdict never hidden.
  oc_dec8_embeddings_step
  # WS20 step 10: the count check (WS2/WS3) and the parity guard record.
  oc_dec8_count_check_step

  # ROW-A15 (WS19-c / WS20-f): own files, after the conversion (spec WS20 step
  # 7). Each agent's IDENTITY.md within 1,200 characters, and the CEO's control
  # settings and subagent tools set, so the bootstrap loads quickly.
  oc_core_files

  # POST-REFRESH CC CURRENCY PROBE (2026-08-15 fix): the pre-refresh probe call
  # above wrote the marker BEFORE the CC refresh ran. run-full-install.sh's
  # Phase 6b seed (seed-workspaces.py -> generate-brand-css.py) re-stamps
  # public/brand.css AFTER the refresh, re-dirtying the tree — so the marker
  # was written while the tree was still clean and never updated after the
  # refresh dirtied it, leaving 3-4 boxes perpetually state=dirty even though
  # their CC code is at origin/main. Re-probe HERE, after the refresh
  # completes, so the marker reflects the true post-update state. Same
  # marker-write/report-only contract: return value intentionally discarded,
  # must never gate or alter anything.
  _cc_currency_probe || true

  fi

  # Skill 76 step 5c (Gemini SOP fallback copy) needs Command Center >= 7.6.108,
  # but the wiring loop runs skill 76 BEFORE this refresh. On a box whose CC was
  # older when skill 76 ran, 5c skipped ("older than 7.6.108") and nothing
  # retried it in the same roll (a client box). Re-run ONLY 5c now that the
  # CC is current. Chosen over reordering the wiring loop: that would move a
  # skill with a 2h time budget past ~2000 unrelated lines and break the generic
  # per-skill sentinel flow, while 5c is already idempotent (manifest sha + sops
  # count stamp), key-gated and non-fatal, so a second call is a cheap no-op on
  # any box that does not need it. Never changes the update's exit status.
  _S76_WIRE="$SKILLS_DIR/76-local-embedder/wire.sh"
  if [ -f "$_S76_WIRE" ]; then
    echo "  Skill 76: re-checking the Gemini SOP fallback copy after the Command Center refresh (idempotent)..."
    if command -v perl >/dev/null 2>&1; then
      perl -e 'alarm shift; exec @ARGV or exit 127' 900 bash "$_S76_WIRE" --sop-fallback-only >>"$LOG_FILE" 2>&1 || echo "  Skill 76 SOP fallback re-check did not complete (non-fatal; see $LOG_FILE)"
    else
      bash "$_S76_WIRE" --sop-fallback-only >>"$LOG_FILE" 2>&1 || echo "  Skill 76 SOP fallback re-check did not complete (non-fatal; see $LOG_FILE)"
    fi
  fi

  # ----------------------------------------------------------
  # Conditional gateway restart: only restart when openclaw.json was actually
  # mutated by fleet-standards, routing-fix, or materialize this run.
  # This ensures tools.sessions.visibility and agentToAgent are live immediately
  # without restarting the gateway on every no-op update.
  # Platform dispatch: openclaw CLI first (works on Mac + VPS); falls back to
  # launchctl kickstart (Mac) or docker restart (VPS) when CLI is not on PATH.
  # ----------------------------------------------------------
  _OC_CONFIG_HASH_AFTER=""
  if [ -f "$OC_JSON" ]; then
    _OC_CONFIG_HASH_AFTER=$(python3 -c "import hashlib; print(hashlib.md5(open('$OC_JSON','rb').read()).hexdigest())" 2>/dev/null || true)
  fi
  # F1: never restart into retiring+configured split state. Repair first
  # (receipt-authoritative, one unit); a repair that changed config makes
  # the hash-after stale, so recompute before the restart decision below.
  _oc_repaired="$(_oc_repair_retiring_conflicts "$OC_JSON" 2>/dev/null || true)"
  if [ -n "$_oc_repaired" ]; then
    echo "  [journal-repair] cleared retiring row(s), finished/kept config atomically: [${_oc_repaired}]"
    if [ -f "$OC_JSON" ]; then
      _OC_CONFIG_HASH_AFTER=$(python3 -c "import hashlib; print(hashlib.md5(open('$OC_JSON','rb').read()).hexdigest())" 2>/dev/null || true)
    fi
  fi
  if [ -n "$_OC_CONFIG_HASH_BEFORE" ] && [ -n "$_OC_CONFIG_HASH_AFTER" ]       && [ "$_OC_CONFIG_HASH_BEFORE" != "$_OC_CONFIG_HASH_AFTER" ]; then
    echo ""
    echo "  openclaw.json changed — restarting gateway to activate routing config..."
    # agent-pull-fix: R1 — inside a container the gateway is supervised by the
    # HOST, and OPENCLAW_NO_GATEWAY_RESTART=1 means the operator forbade a
    # restart. Both defer: write a `needs_host_restart` marker that the
    # host-side script consumes. `docker restart openclaw` named a container
    # that does not exist on these boxes, so it is gone.
    _GW_MARKER="${OC_ROOT:-$HOME/.openclaw}/fleet-refresh/needs_host_restart"
    _gw_defer_restart() {
      mkdir -p "${_GW_MARKER%/*}" 2>/dev/null || true
      if printf 'reason=%s\nstamped=%s\n' "$1" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$_GW_MARKER" 2>/dev/null; then
        echo "  ⏳ Gateway restart deferred to the host ($1) — marker: $_GW_MARKER"
      else
        echo "  ⚠ Cannot write the host-restart marker ($_GW_MARKER) — restart on the host: openclaw gateway restart"
      fi
    }
    # M5 (rerun4 item 3): the marker is a debt ledger, not a permanent flag.
    # A restart THIS run completed (CLI or launchctl) pays the debt: remove
    # any marker, including one stamped by an earlier run or earlier in this
    # run. A deferred restart keeps the marker (written above). The Docker
    # recreate/restart proof runs host-side after this updater exits; the
    # host clears the marker when that proof passes, and a later clean
    # in-container pass (proof green, no new config change) also clears a
    # stale marker at the end-of-run sweep below -- never while a real
    # restart is still owed.
    _gw_clear_restart_marker() {
      rm -f "$_GW_MARKER" 2>/dev/null || true
    }
    # G4 (rerun3 items 4+7): never run the Docker recreate/restart proof
    # while the registry-parity refusal marker is present -- recreating
    # into a known-bad registry resurrects stale .bak entries and crashes
    # the gateway on boot. Defer with the named reason instead.
    # K11: a GIVEN pin whose root is not the live home root is a copy run:
    # hash gates above ran on the COPY config, so restarting here would
    # command the LIVE gateway from a copy's change. Skip loud + defer.
    # Unpinned (no given pin captured at load): unchanged live behaviour.
    _k11_pin="${_OC_GIVEN_BOX_PIN:-${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}}"
    _k11_skip=0
    if [ -n "$_k11_pin" ]; then
      _k11_pin_canon="$(oc_canonical_path "$_k11_pin" 2>/dev/null || printf '%s' "$_k11_pin")"
      _k11_live_canon="$(oc_canonical_path "$HOME/.openclaw" 2>/dev/null || printf '%s' "$HOME/.openclaw")"
      [ "$_k11_pin_canon" != "$_k11_live_canon" ] && _k11_skip=1
    fi
    if [ "$_k11_skip" = "1" ]; then
      echo "  ⏸ [K11 pin] pinned root $_k11_pin != live root $HOME/.openclaw — SKIPPING live gateway restart (copy runs never restart the live gateway)"
      _gw_defer_restart "K11 pinned copy != live home root — live gateway restart skipped"
    elif _oc_parity_refused_marker "$OC_JSON"; then
      echo "  ⏸ [registry-parity] Docker recreate/restart proof SKIPPED: registry-parity refusal marker present ($(dirname "$OC_JSON")/.openclaw-registry-parity-refused) — refusing to restart into a known-bad registry (G4 rerun3 items 4+7)"
      _gw_defer_restart "registry-parity refusal marker present — Docker recreate/restart proof skipped (G4)"
    elif [ -f /.dockerenv ] || [ -d /data/.openclaw ]; then
      _gw_defer_restart "running inside a container — host supervises the gateway"
    elif [ "${OPENCLAW_NO_GATEWAY_RESTART:-0}" = "1" ]; then
      _gw_defer_restart "OPENCLAW_NO_GATEWAY_RESTART=1"
    elif command -v openclaw >/dev/null 2>&1; then
      # C2 (c): two failed starts after this run wrote config = stop and
      # report. NEVER rewrite config again in this run -- a crash loop fed by
      # fresh writes tripped the restart breaker on the canary (problem 10).
      _GW_RESTART_OK=0
      openclaw gateway restart >/dev/null 2>&1 && _GW_RESTART_OK=1 || true
      if [ "$_GW_RESTART_OK" != "1" ]; then
        echo "  ⚠ Gateway restart failed (attempt 1) -- retrying once"
        openclaw gateway restart >/dev/null 2>&1 && _GW_RESTART_OK=1 || true
      fi
      if [ "$_GW_RESTART_OK" = "1" ]; then
        _gw_clear_restart_marker
        _GW_RESTART_DONE=1
        echo "  ✓ Gateway restarted (routing config now live)"
      else
        echo "  ✗ [gateway-twice-failed] gateway failed to start TWICE after this run wrote openclaw.json -- STOPPING this run. Config will NOT be rewritten again this run. Report: gateway logs + openclaw.json hash ${_OC_CONFIG_HASH_AFTER:-unknown}; a human must fix the config before any re-run." >&2
        echo "  [gateway-twice-failed] exit 2 (infrastructure needs attention; content state unchanged by this stop)" >&2
        exit 2
      fi
    elif [ "$OC_PLATFORM" = "vps" ]; then
      _gw_defer_restart "openclaw CLI not on PATH — host supervises the gateway"
    else
      # v16.2.13: `awk '...exit'` closes the pipe on the first match → `launchctl
      # list` (hundreds of lines) dies with SIGPIPE (rc 141) → `pipefail` promotes
      # it → the plain assignment would abort the updater under `set -e` (same
      # SIGPIPE class as the persona-index reconcile bug). `|| true` neutralizes it;
      # the empty fallback on the next line already supplies the default label.
      GW_LABEL="$(launchctl list 2>/dev/null | awk '/openclaw.*gateway/{print $3; exit}' || true)"
      [ -z "$GW_LABEL" ] && GW_LABEL="ai.openclaw.gateway"
      if launchctl kickstart -k "gui/$(id -u)/$GW_LABEL" >/dev/null 2>&1; then
        _gw_clear_restart_marker
        _GW_RESTART_DONE=1
        echo "  ✓ Gateway restarted via launchctl (routing config now live)"
      else
        echo "  ⚠ launchctl restart failed — restart manually: openclaw gateway restart"
      fi
    fi
  else
    echo "  ℹ Routing config unchanged — no gateway restart needed"
  fi

  # ----------------------------------------------------------
  # P1 (canary 6, 2026-12-13): RECONNECT THE MAC APP AFTER THIS RUN'S RESTART.
  # The gateway restart above can leave the app running with no established
  # connection to it, and the roll's READY check then fails the box ("OpenClaw app
  # not reconnected"). The updater owns the restart, so it owns putting the app
  # back: mac-app-reconnect.sh quits+reopens ONLY an app recorded running before
  # the restart (_MAC_APP_PRE_RUNNING), only where the app is installed, and
  # re-checks the connection (its FAIL line names pid/connection state). It runs
  # ONLY when this run actually restarted the gateway on a Mac (never on a
  # deferred/container restart, never on a no-change run). Never touches
  # credentials. The existing [MAC-APP] log check below stays as the second eye.
  # ----------------------------------------------------------
  if [ "${_GW_RESTART_DONE:-0}" = "1" ] && [ "${OPENCLAW_PLATFORM:-}" = "mac" ] && [ ! -d /data/.openclaw ]; then
    _MAC_APP_RECONNECT=""
    for _macf in "${OC_CONFIG:-$HOME/.openclaw}/scripts/service-selfheal/mac-app-reconnect.sh" \
                 "$HOME/.openclaw/service-env/mac-app-reconnect.sh" \
                 "$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/platform/mac/service-selfheal/mac-app-reconnect.sh"; do
      if [ -f "$_macf" ]; then _MAC_APP_RECONNECT="$_macf"; break; fi
    done
    if [ -n "$_MAC_APP_RECONNECT" ]; then
      echo "  [MAC-APP] reconnecting the OpenClaw app after the gateway restart..."
      MAC_APP_PRE_RUNNING="${_MAC_APP_PRE_RUNNING:-}" sh "$_MAC_APP_RECONNECT" || echo "  [MAC-APP] ✗ OpenClaw app not reconnected (see the FAIL line above) — the roll's app check will fail this box until the app is reopened and connected"
    else
      echo "  [MAC-APP] state=unread — the app reconnect helper is not on this box (staged copy missing); look at the app window yourself"
    fi
  fi

  # ----------------------------------------------------------
  # ORDER P3 (Dec 8, audit P10#28): THE MAC APP IS CHECKED AFTER ANY GATEWAY
  # RESTART, not only inside a fleet roll. The app broke twice on Dec 8 and sat
  # on openclaw.ai's "Log in" page while every server signal was green; the only
  # check lived in the roll skill. This runs the same log rule stand-alone.
  # Fail-soft: prints one [MAC-APP] line and never changes the update's result.
  # Mac only (the app exists nowhere else). APP STUCK means the person clicks
  # "Log in" on that page (no password needed).
  # ----------------------------------------------------------
  if [ "${OPENCLAW_PLATFORM:-}" = "mac" ] && [ ! -d /data/.openclaw ] && [ "${OPENCLAW_MAC_APP_CHECK:-1}" != "0" ]; then
    _MAC_APP_CHECK=""
    for _macf in "${OC_CONFIG:-$HOME/.openclaw}/scripts/service-selfheal/mac-app-check.sh" \
                 "$HOME/.openclaw/service-env/mac-app-check.sh" \
                 "$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)/platform/mac/service-selfheal/mac-app-check.sh"; do
      if [ -f "$_macf" ]; then _MAC_APP_CHECK="$_macf"; break; fi
    done
    if [ -n "$_MAC_APP_CHECK" ]; then
      # || true: the check EXITS 1 on APP STUCK, and under set -e a failing
      # assignment would abort the updater over a stuck window. Fail-soft.
      _MAC_APP_VERDICT="$(sh "$_MAC_APP_CHECK" 2>/dev/null | head -1 || true)"
      case "$_MAC_APP_VERDICT" in
        "APP STUCK") echo "  [MAC-APP] state=stuck — the OpenClaw Mac app is on the public login page; click \"Log in\" on it (no password needed). Run: sh $_MAC_APP_CHECK" ;;
        "APP OK")    echo "  [MAC-APP] state=ok — no refused dashboard connection since the last gateway start" ;;
        *)           echo "  [MAC-APP] state=unread — the app could not be checked from the log; look at the app window yourself ($_MAC_APP_CHECK)" ;;
      esac
    else
      echo "  [MAC-APP] state=unread — the app check is not on this box (staged copy missing); look at the app window yourself"
    fi
  fi

  # ----------------------------------------------------------
  # FIX-PRES-02: PRESENTATION DEPS CONVERGE (idempotent, fail-soft). A Mac box that
  # predates install.sh Step 6.5 never receives the four presentation-pipeline
  # runtime deps (soffice, pdftoppm, reportlab, python-pptx) from update-skills.sh,
  # so it would forever refuse every deck build at GATE 1 even after pulling the
  # latest skills. Converge them here exactly like install.sh Step 6.5's Mac branch
  # (VPS is handled by the reassert script the same step writes), then hard-WARN if
  # any dep is still missing. It never blocks the update; the following
  # qc-completeness gate re-checks the same four deps.
  # ----------------------------------------------------------
  # ----------------------------------------------------------
  # FIX 70 (follow-up): the canon-driven presentation-deps helpers.
  #
  # converge_presentation_deps (below) calls pres_deps_check_and_install and
  # pres_deps_verify_rows. Both CALL SITES shipped in v25.0.1; neither FUNCTION
  # BODY did. bash aborts at the first call with rc=127 ("command not found"),
  # which skipped the last ~4% of the updater -- the final verification gate,
  # pres_deps_verify_rows itself, and the operator notification -- AFTER the
  # version stamp had already been written. Every box therefore reported the new
  # version while never running its verification gate: a hollow update that looks
  # like a clean exit, the exact failure mode the retired scripts/update-skills.sh
# shim (deleted outright, OCT4 issue #10) was retired for
  # to prevent.
  #
  # These helpers supply the missing bodies. They read the SAME canon file, in the
  # SAME resolution order, as qc-completeness.sh, so the two consumers cannot
  # disagree. A missing or unparsable canon is always reported -- never a silent
  # clean pass.
  # ----------------------------------------------------------
  _pres_deps_canon_path() {
    local _c
    for _c in \
      "${SKILLS_DIR:-${OC_SKILLS_DIR:-}}/23-ai-workforce-blueprint/presentations/scripts/presentation-deps.json" \
      "${SKILLS_DIR:-${OC_SKILLS_DIR:-}}/23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation-deps.json" \
      "${OC_WORKSPACE:-${OC_WORKSPACE_DEFAULT:-${OC_CONFIG:-$HOME/.openclaw}/workspace}}/departments/Presentations/scripts/presentation-deps.json"; do
      [ -n "$_c" ] && [ -r "$_c" ] && { printf '%s\n' "$_c"; return 0; }
    done
    return 1
  }

  # Emits one row per canon dep:  name|kind|spec|pip_packages_csv|required|features_csv
  _pres_deps_rows() {
    python3 - "$1" <<'PYEOF'
import json, sys
try:
    canon = json.load(open(sys.argv[1]))
except Exception as exc:
    print("__CANON_UNPARSABLE__|__canon__|%s: %s|||" % (sys.argv[1], exc))
    sys.exit(0)
for dep in canon.get("deps", []) or []:
    name = dep.get("name", "")
    kind = dep.get("kind", "")
    req = "1" if dep.get("required", True) else "0"
    feats = ",".join(dep.get("features") or [])
    if kind == "binary":
        print("%s|binary|%s||%s|%s" % (name, dep.get("binary_name", "") or name, req, feats))
    elif kind == "python_import":
        print("%s|python_import|%s|%s|%s|%s" % (
            name,
            dep.get("import_spec", ""),
            ",".join(dep.get("pip_packages") or []),
            req, feats,
        ))
    else:
        print("%s|%s|||%s|%s" % (name, kind, req, feats))
PYEOF
  }

  # Append a token to the caller's _pres_missing exactly once. _pres_missing is a
  # local of converge_presentation_deps, this function's caller -- bash dynamic
  # scoping makes it visible and assignable here, which is how the pre-existing
  # hardcoded checks and this canon pass share one verdict string.
  _pres_missing_add() {
    case " ${_pres_missing:-} " in
      *" $1 "*) return 0 ;;
    esac
    _pres_missing="${_pres_missing:-} $1"
  }

  # Append a token to the caller's _pres_video_missing exactly once. Same dynamic
  # scoping contract as _pres_missing_add: these are the OPTIONAL video-only canon
  # deps (ffmpeg/ffprobe) that are missing. They must never hide a required gap,
  # and they must not block a deck-only run -- only the video branch.
  _pres_video_missing_add() {
    case " ${_pres_video_missing:-} " in
      *" $1 "*) return 0 ;;
    esac
    _pres_video_missing="${_pres_video_missing:-} $1"
  }

  # Install every canon python_import row that is not yet importable in the
  # department venv. Additive to the hardcoded core block above: a dep added to
  # the canon AFTER this roll converges here without editing that block.
  #
  # The canon's per-platform pip_flags are deliberately NOT applied. They exist
  # for the pre-venv system-interpreter path (e.g. --break-system-packages on
  # Debian/Ubuntu) and are meaningless inside the venv, where pip is venv-local
  # by construction.
  pres_deps_check_and_install() {
    local _canon _n _k _s _pkgs
    command -v python3 >/dev/null 2>&1 || return 0
    [ -x "$_PRES_VENV_PY" ] || return 0
    if ! _canon="$(_pres_deps_canon_path)"; then
      echo "    ⚠ presentation-deps canon not found (checked the skill checkout, its role-library copy, and the materialized department) — canon converge skipped; the hardcoded core deps above still applied"
      return 0
    fi
    while IFS='|' read -r _n _k _s _pkgs _req _feats; do
      [ -z "$_n" ] && continue
      [ "$_k" = "python_import" ] || continue
      [ -z "$_s" ] && continue
      "$_PRES_VENV_PY" -c "import ${_s}" >/dev/null 2>&1 && continue
      if [ -z "$_pkgs" ]; then
        echo "    ⚠ canon row '$_n' is missing and declares no pip_packages — cannot converge automatically"
        continue
      fi
      echo "    Converging canon dep '$_n' into the department venv..."
      if "$_PRES_VENV_PY" -m pip install --quiet --disable-pip-version-check $(printf '%s' "$_pkgs" | tr ',' ' ') >/dev/null 2>&1 \
         && "$_PRES_VENV_PY" -c "import ${_s}" >/dev/null 2>&1; then
        echo "    ✓ canon dep '$_n' installed in the venv"
      else
        echo "    ⚠ canon dep '$_n' failed to install. Re-run: $_PRES_VENV_PY -m pip install $(printf '%s' "$_pkgs" | tr ',' ' ')"
      fi
    done < <(_pres_deps_rows "$_canon")
  }

  # PRES-033: persist the presentation readiness receipt. Called at the end of
  # converge_presentation_deps (dynamic scoping reads _pres_missing /
  # _pres_video_missing / _PRES_OC_ROOT / _PRES_VENV_PY). Fields: selected root,
  # exact interpreter, dependency versions, missing required + optional video
  # capabilities, remediation owner (the Capacity & Reliability Engineer —
  # capacity-reliability-engineer.md §11 verifies all deps at Phase-0.5), and a
  # timestamp. Written to <root>/logs/presentation-readiness.json so CC / the
  # readiness probe can surface DEGRADED readiness instead of trusting
  # content-copy success. Never fatal: a receipt write failure logs and returns 0.
  _pres_receipt_write() {
    local _now _rec _out
    _now="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || echo unknown)"
    _rec_dir="$_PRES_OC_ROOT/logs"
    mkdir -p "$_rec_dir" 2>/dev/null || true
    REC_DIR="$_rec_dir" REC_NOW="$_now" REC_ROOT="$_PRES_OC_ROOT" \
    REC_PY="${_PRES_VENV_PY:-}" REC_MISSING="${_pres_missing:-}" \
    REC_VIDEO="${_pres_video_missing:-}" REC_CANON="${_pres_deps_canon:-}" \
    python3 - <<'PY' 2>/dev/null || return 0
import json, os, subprocess, sys
from pathlib import Path

def try_run(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr).strip() else None
    except Exception:
        return None

root = os.environ.get("REC_ROOT", "")
py = os.environ.get("REC_PY", "")
interp = py if py and os.path.exists(py) else (try_run(["command", "-v", "python3"]) or "python3")
versions = {}
# Python package versions from the pipeline interpreter (if it exists).
if interp and os.path.exists(interp):
    vscript = (
        "import importlib.metadata as md;"
        "import json,sys;"
        "out={};"
        "for p in ('reportlab','python-pptx','pypdf','pytesseract','Pillow'):"
        "  try: out[p]=md.version(p)"
        "  except Exception: out[p]=None;"
        "print(json.dumps(out))"
    )
    try:
        r = subprocess.run([interp, "-c", vscript], capture_output=True, text=True, timeout=30)
        versions = json.loads(r.stdout or "{}") if r.stdout.strip() else {}
    except Exception:
        versions = {}
pyver = None
if interp and os.path.exists(interp):
    try:
        r = subprocess.run([interp, "--version"], capture_output=True, text=True, timeout=10)
        pyver = (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else None
    except Exception:
        pyver = None
bin_versions = {}
for tool in ("soffice", "pdftoppm", "ffmpeg", "ffprobe", "tesseract"):
    bin_versions[tool] = try_run([tool, "--version"]) or try_run([tool, "-version"]) or None
rec = {
    "schema": "presentation-readiness/1",
    "status": "READY" if not os.environ.get("REC_MISSING") else "DEGRADED",
    "ready": not bool(os.environ.get("REC_MISSING")),
    "ts": os.environ.get("REC_NOW", ""),
    "root": root,
    "interpreter": interp,
    "python_version": pyver,
    "versions": versions,
    "binary_versions": bin_versions,
    "canon": os.environ.get("REC_CANON", ""),
    "missing_required": [s.strip() for s in os.environ.get("REC_MISSING", "").split() if s.strip()],
    "missing_optional_video": [s.strip() for s in os.environ.get("REC_VIDEO", "").split() if s.strip()],
    "remediation_owner": "capacity-reliability-engineer",
    "note": "readiness receipt written by update-skills.sh converge_presentation_deps (PRES-033). DEGRADED = a required presentation dep is missing; GATE 1 refuses builds until resolved. Optional video deps missing disables only the P9.6-WEBINAR-VIDEO branch.",
}
out = Path(os.environ["REC_DIR"]) / "presentation-readiness.json"
tmp = out.with_suffix(".tmp")
with open(tmp, "w") as fh:
    json.dump(rec, fh, indent=2)
os.replace(tmp, out)
print(f"  [pres-readiness] {out} status={rec['status']}")
PY
    echo "  [pres-readiness] receipt written (root=$_PRES_OC_ROOT, missing='${_pres_missing:-}', optional_video='${_pres_video_missing:-}')"
    return 0
  }

  # Verify EVERY canon row (binary + python_import) on top of the hardcoded core
  # checks above, so this verdict matches qc-completeness.sh's exit-6 deps gate.
  # PRES-033: each canon row carries required=1|0. A required row missing lands in
  # _pres_missing (blocks readiness, nonzero). An OPTIONAL row (video-only
  # ffmpeg/ffprobe) missing lands in _pres_video_missing ONLY -- it can never be
  # hidden inside _pres_missing, and it can never fake a required failure either.
  # A canon row that omits the classification defaults to required (fail closed).
  pres_deps_verify_rows() {
    local _n _k _s _pkgs _req _feats _py
    local _canon=""
    if ! _canon="$(_pres_deps_canon_path)"; then
      _pres_missing_add "__CANON_MISSING__(presentation-deps.json)"
      return 0
    fi
    _pres_deps_canon="$_canon"
    command -v python3 >/dev/null 2>&1 || return 0
    _py="$_PRES_VENV_PY"
    [ -x "$_py" ] || _py="python3"
    while IFS='|' read -r _n _k _s _pkgs _req _feats; do
      [ -z "$_n" ] && continue
      case "$_k" in
        __canon__)     _pres_missing_add "__CANON_UNPARSABLE__" ;;
        binary)
          if command -v "$_s" >/dev/null 2>&1; then :; else
            if [ "$_req" = "0" ]; then _pres_video_missing_add "$_s"; else _pres_missing_add "$_s"; fi
          fi ;;
        python_import)
          [ -z "$_s" ] && continue
          if "$_py" -c "import ${_s}" >/dev/null 2>&1; then :; else
            if [ "$_req" = "0" ]; then _pres_video_missing_add "python(${_s})"; else _pres_missing_add "python(${_s})"; fi
          fi ;;
        *)             _pres_missing_add "${_n}(unknown-kind:${_k})" ;;
      esac
    done < <(_pres_deps_rows "$_canon")
  }
  converge_presentation_deps() {
    echo ""
    echo "  Converging presentation-pipeline runtime deps (soffice, pdftoppm, reportlab, python-pptx, pypdf, pytesseract, ffmpeg, ffprobe, tesseract — per presentation-deps.json)..."
    local _PRES_VENV="${OC_CONFIG:-$HOME/.openclaw}/.venv-presentations"
    local _PRES_VENV_PY="$_PRES_VENV/bin/python"
    # PRES-033: resolve the OpenClaw root via the canonical shared resolver
    # (shared-utils/resolve-oc-root.sh — /data/.openclaw on VPS else
    # $HOME/.openclaw on Mac). The VPS reassert script path is derived from
    # THAT root, never hardcoded, so a container with a custom/mounted root is
    # not re-asserted against a /data path that belongs to a different box.
    _PRES_OC_ROOT=""
    # NOTE the [ -n ] guard: an assignment of an EMPTY string still exits 0, so
    # a resolver that ran but found no root must NOT count as a resolution.
    if declare -F resolve_oc_root >/dev/null 2>&1 \
       && _PRES_OC_ROOT="$(resolve_oc_root 2>/dev/null || true)" \
       && [ -n "$_PRES_OC_ROOT" ]; then
      :
    else
      _PRES_OC_ROOT="${OC_CONFIG:-$HOME/.openclaw}"
      [ -d "/data/.openclaw" ] && _PRES_OC_ROOT="/data/.openclaw"
    fi
    if [ "${OPENCLAW_PLATFORM:-}" = "vps" ]; then
      local _reassert="$_PRES_OC_ROOT/scripts/reassert-presentation-deps.sh"
      if [ -x "$_reassert" ]; then
        echo "    VPS: running the idempotent reassert script ($_reassert)..."
        bash "$_reassert" >/dev/null 2>&1 || echo "    ⚠ reassert script reported an issue (non-fatal)"
      else
        echo "    VPS: reassert script not present yet ($_reassert) — run install.sh Step 6.5 once to create it."
      fi
    else
      # Mac: brew formula for poppler, NONINTERACTIVE cask for LibreOffice (loud
      # warn on failure — a cask can need an admin password), Python modules into
      # the department venv (FIX 71). NONINTERACTIVE + no `read` so a silent roll
      # never hangs.
      if command -v pdftoppm >/dev/null 2>&1; then
        echo "    pdftoppm (poppler) already present"
      elif command -v brew >/dev/null 2>&1; then
        brew install poppler >/dev/null 2>&1 && echo "    poppler (pdftoppm) installed" \
          || echo "    ⚠ brew install poppler failed — pdftoppm unavailable (Phase-6 QC PNG extraction will fail)"
      else
        echo "    ⚠ Homebrew not found — cannot install poppler (pdftoppm)"
      fi
      if command -v soffice >/dev/null 2>&1 || [ -x /Applications/LibreOffice.app/Contents/MacOS/soffice ]; then
        echo "    soffice (LibreOffice) already present"
      elif command -v brew >/dev/null 2>&1; then
        echo "    Installing LibreOffice (soffice) via NONINTERACTIVE Homebrew cask..."
        NONINTERACTIVE=1 brew install --cask libreoffice >/dev/null 2>&1 \
          && echo "    LibreOffice cask install completed" \
          || echo "    ⚠ NONINTERACTIVE LibreOffice cask install failed (may need an admin password). Run once interactively: brew install --cask libreoffice"
      else
        echo "    ⚠ Homebrew not found — cannot install LibreOffice (soffice)"
      fi
      # FIX 70 (W20b-B3): ffmpeg/ffprobe (webinar video render) and tesseract (OCR
      # readback via pytesseract) are canon deps the older converge never installed.
      if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
        echo "    ffmpeg + ffprobe already present"
      elif command -v brew >/dev/null 2>&1; then
        echo "    Installing ffmpeg (provides ffmpeg + ffprobe) via Homebrew..."
        brew install ffmpeg >/dev/null 2>&1 \
          && echo "    ffmpeg installed (ffmpeg + ffprobe)" \
          || echo "    ⚠ brew install ffmpeg failed — webinar video render will fail. Run: brew install ffmpeg"
      else
        echo "    ⚠ Homebrew not found — cannot install ffmpeg/ffprobe"
      fi
      if command -v tesseract >/dev/null 2>&1; then
        echo "    tesseract already present"
      elif command -v brew >/dev/null 2>&1; then
        echo "    Installing tesseract (OCR readback binary) via Homebrew..."
        brew install tesseract >/dev/null 2>&1 \
          && echo "    tesseract installed" \
          || echo "    ⚠ brew install tesseract failed — image QC OCR readback will fail. Run: brew install tesseract"
      else
        echo "    ⚠ Homebrew not found — cannot install tesseract"
      fi
    fi
    # FIX 71: department venv — created on BOTH platforms (the VPS reassert script
    # predates the venv and pip-installs into the system interpreter; converging
    # the venv here closes that gap until install.sh Step 6.5 ships the venv too).
    # ONE-PYTHON (v27.1.80): the venv is built on the canonical interpreter by
    # oc_venv (platform/common.sh): `uv venv --python <canonical> --seed`, so
    # Debian's ensurepip-less 3.13 no longer leaves a hollow venv, and a hollow
    # venv already on the box (bin/python but no pip) is repaired in place.
    if oc_python >/dev/null 2>&1; then
      if [ ! -x "$_PRES_VENV_PY" ] || ! "$_PRES_VENV_PY" -m pip --version >/dev/null 2>&1; then
        echo "    Creating department venv at $_PRES_VENV on $(oc_python 2>/dev/null) ..."
        if oc_venv "$_PRES_VENV" >/dev/null 2>&1 && [ -x "$_PRES_VENV_PY" ]; then
          echo "    ✓ venv created ($_PRES_VENV)"
        else
          echo "    ⚠⚠ venv creation FAILED at $_PRES_VENV (oc_venv: needs uv, or a python with ensurepip). The four Python presentation deps (reportlab, python-pptx, pypdf, pytesseract) are NOT installed; deck assembly + presenter PDF + workbook read-back + OCR readback will fail at GATE 1. Manual: bash ${SKILLS_DIR:-<root>/skills}/shared-utils/oc-python.sh venv $_PRES_VENV"
        fi
      fi
      if [ -x "$_PRES_VENV_PY" ]; then
        if "$_PRES_VENV_PY" -c "import reportlab, pptx, pypdf, pytesseract" >/dev/null 2>&1; then
          echo "    reportlab + python-pptx + pypdf + pytesseract already importable in the department venv"
        else
          echo "    Installing reportlab + python-pptx + pypdf + pytesseract INTO the department venv (venv-local pip only)..."
          if "$_PRES_VENV_PY" -m pip install --quiet --disable-pip-version-check reportlab python-pptx pypdf pytesseract >/dev/null 2>&1 \
             && "$_PRES_VENV_PY" -c "import reportlab, pptx, pypdf, pytesseract" >/dev/null 2>&1; then
            echo "    ✓ reportlab + python-pptx + pypdf + pytesseract installed in the venv"
          else
            echo "    ⚠ venv package install failed, deck assembly + presenter PDF + workbook read-back + OCR readback will fail. Re-run: $_PRES_VENV_PY -m pip install reportlab python-pptx pypdf pytesseract"
          fi
        fi
        # FIX 70: converge every remaining canon python_import row (a canon dep
        # added after this roll is installed here without editing the hardcoded
        # block above).
        pres_deps_check_and_install
        # PRES-035 — PRESERVE a per-client executable override. The roll must
        # never clobber an operator's explicit PRESENTATION_PIPELINE_INTERPRETER
        # pin (a custom venv/path for THIS box) with the default
        # $_PRES_VENV_PY. Sources, in order: this process env (explicit export
        # before the roll), then the box secrets env. A value is honored only
        # when it is absolute, executable and actually runs; anything else is
        # reported and the default wins. The venv is still converged either
        # way — an override that points at a different interpreter does not
        # excuse an empty default venv.
        _PRES_EXISTING_INTERP="${PRESENTATION_PIPELINE_INTERPRETER:-}"
        if [ -z "$_PRES_EXISTING_INTERP" ]; then
          _PRES_PERSIST_ENV="${OC_SECRETS_ENV:-}"
          [ -z "$_PRES_PERSIST_ENV" ] && [ "${OC_PLATFORM:-}" = "vps" ] && _PRES_PERSIST_ENV="/data/.openclaw/secrets/.env"
          [ -z "$_PRES_PERSIST_ENV" ] && _PRES_PERSIST_ENV="$HOME/.openclaw/secrets/.env"
          if [ -f "$_PRES_PERSIST_ENV" ]; then
            _PRES_EXISTING_INTERP="$(sed -n 's/^export PRESENTATION_PIPELINE_INTERPRETER=//p' "$_PRES_PERSIST_ENV" 2>/dev/null | head -n 1 | tr -d '"' )"
          fi
        fi
        _PRES_INTERP_KEEP=""
        if [ -n "$_PRES_EXISTING_INTERP" ]; then
          case "$_PRES_EXISTING_INTERP" in /*)
            if [ -x "$_PRES_EXISTING_INTERP" ] && "$_PRES_EXISTING_INTERP" -c 'import sys' >/dev/null 2>&1; then
              if [ "$_PRES_EXISTING_INTERP" != "$_PRES_VENV_PY" ]; then
                _PRES_INTERP_KEEP="$_PRES_EXISTING_INTERP"
              fi
            else
              echo "    ⚠ existing PRESENTATION_PIPELINE_INTERPRETER=$_PRES_EXISTING_INTERP is not a usable executable — replacing with the default $_PRES_VENV_PY"
            fi ;;
          *) echo "    ⚠ existing PRESENTATION_PIPELINE_INTERPRETER=$_PRES_EXISTING_INTERP is not absolute — replacing with the default $_PRES_VENV_PY" ;;
          esac
        fi
        if [ -n "$_PRES_INTERP_KEEP" ]; then
          export PRESENTATION_PIPELINE_INTERPRETER="$_PRES_INTERP_KEEP"
          echo "    PRESENTATION_PIPELINE_INTERPRETER=$_PRES_INTERP_KEEP (per-client override PRESERVED; default venv is $_PRES_VENV_PY)"
        else
          export PRESENTATION_PIPELINE_INTERPRETER="$_PRES_VENV_PY"
          echo "    PRESENTATION_PIPELINE_INTERPRETER=$_PRES_VENV_PY (exported for this update; qc-completeness consumes it)"
        fi
        unset _PRES_EXISTING_INTERP _PRES_INTERP_KEEP _PRES_PERSIST_ENV
      fi
    fi
    # Hard end-of-converge verdict when any canon dep is STILL missing (FIX 70:
    # the verify pass now checks every presentation-deps.json row on top of the
    # pre-existing hardcoded core checks, so this verdict matches the
    # qc-completeness.sh exit-6 gate).
    # PRES-033: (a) optional video deps (ffmpeg/ffprobe) are classified separately
    # so a missing optional dep NEVER hides a required gap and never claims a
    # required failure; (b) a nonempty required missing list makes this function
    # RETURN NONZERO (readiness = false) instead of printing a warning and
    # returning 0 -- the exact defect this unit fixes; (c) the readiness receipt
    # (root, interpreter, versions, missing, remediation owner, timestamp) is
    # persisted so CC can surface degraded readiness, never claim ready from
    # content-copy success alone.
    local _pres_missing=""
    local _pres_video_missing=""
    local _pres_versions=""
    local _pres_python_ver=""
    command -v soffice  >/dev/null 2>&1 || _pres_missing="${_pres_missing} soffice"
    command -v pdftoppm >/dev/null 2>&1 || _pres_missing="${_pres_missing} pdftoppm"
    if [ -x "$_PRES_VENV_PY" ]; then
      "$_PRES_VENV_PY" -c "import reportlab, pptx, pypdf, pytesseract" >/dev/null 2>&1 || _pres_missing="${_pres_missing} venv(reportlab+python-pptx+pypdf+pytesseract at $_PRES_VENV)"
    elif command -v python3 >/dev/null 2>&1; then
      _pres_missing="${_pres_missing} venv(missing at $_PRES_VENV)"
    fi
    command -v tesseract >/dev/null 2>&1 || _pres_missing="${_pres_missing} tesseract"
    # PD-917: ffmpeg/ffprobe are NOT classified by hand here. presentation-deps.json
    # is the one canon (both required=false) and pres_deps_verify_rows reads that
    # classification: a missing optional dep lands in _pres_video_missing only, so a
    # deck-only run is never blocked. Change the canon, not this block, to change
    # the verdict.
    pres_deps_verify_rows
    if [ -n "$_pres_missing" ]; then
      echo "  ⚠⚠ PRESENTATION_DEPS_MISSING after converge:${_pres_missing}. The Skill 23 presentation pipeline will refuse every deck build at GATE 1 until these resolve. Department venv (FIX 71): bash ${SKILLS_DIR:-${OC_CONFIG:-$HOME/.openclaw}/skills}/shared-utils/oc-python.sh venv ${OC_CONFIG:-$HOME/.openclaw}/.venv-presentations && ${OC_CONFIG:-$HOME/.openclaw}/.venv-presentations/bin/python -m pip install reportlab python-pptx pypdf pytesseract. Mac system deps: brew install poppler; brew install --cask libreoffice; brew install ffmpeg; brew install tesseract. VPS: bash $_PRES_OC_ROOT/scripts/reassert-presentation-deps.sh"
      echo "  [pres-readiness] aggregated updater result PRESERVED: unrelated department updates already performed are NOT rolled back; the final exit code latches this readiness verdict."
    else
      echo "  ✓ presentation deps converged: soffice + pdftoppm + venv(reportlab + python-pptx + pypdf + pytesseract) + ffmpeg/ffprobe + tesseract all present (canon-checked)"
    fi
    if [ -n "$_pres_video_missing" ]; then
      echo "  ℹ PRESENTATION_VIDEO_DEPS_MISSING (optional branch):${_pres_video_missing}. Deck, presenter guide, workbook and QC can still run; the P9.6-WEBINAR-VIDEO branch is disabled until these resolve. Mac: brew install ffmpeg. VPS: bash $_PRES_OC_ROOT/scripts/reassert-presentation-deps.sh"
    fi
    # PRES-033 readiness receipt: persists the exact root/interpreter/versions/
    # missing/remediation-owner/timestamp so a later CC readiness probe can
    # surface DEGRADED readiness instead of trusting content-copy success.
    _pres_receipt_write
    # PRES-033 (the defect): return DOCUMENTED NONZERO readiness when required
    # deps are missing. 2 = "content current, presentation readiness degraded"
    # (same family as the updater's GHL-MCP/CC-runtime infra exits, which also
    # write the stamp and return 2). The caller preserves the aggregated result:
    # unrelated department updates already completed are NOT rolled back, and a
    # later aggregated latch decides the final exit code (see below).
    if [ -n "$_pres_missing" ]; then
      return 2
    fi
    return 0
  }
  # PRES-033: the converge verdict is CAPTURED, not aborted on. A missing required
  # dep returns 2 from converge_presentation_deps; the run continues through the
  # remaining post-stamp steps (qc-completeness gate, Telegram note, resume-cron,
  # registry-parity) so unrelated department updates already performed are
  # preserved -- then the aggregated latch below folds the presentation readiness
  # into the FINAL exit code, exactly like the GHL-MCP/CC-runtime infra latches.
  _PRES_DEPS_CONVERGE_RC=0
  converge_presentation_deps || _PRES_DEPS_CONVERGE_RC=$?
  if [ "$_PRES_DEPS_CONVERGE_RC" -ne 0 ]; then
    echo "  ⚠ Presentation readiness DEGRADED (converge_presentation_deps exit $_PRES_DEPS_CONVERGE_RC) -- see the PRESENTATION_DEPS_MISSING block above. Unrelated department updates already completed are NOT rolled back; the final exit code carries this latch."
  fi
  # ----------------------------------------------------------
  # Skill 75 lip-sync prerequisites (mediapipe, opencv, numpy, face_landmarker.task)
  # ----------------------------------------------------------
  # INSTALL.md called this a manual step ("2b"), so every box reached production
  # with both pieces missing and the fail-closed lip-sync picture gate refused
  # every job. This convergence step runs on EVERY full pass (not sentinel-gated
  # like wire_prereqs, which is why already-wired boxes stayed broken) and
  # backfills an existing box. Idempotent: a satisfied box costs three import
  # probes plus one file hash, no network. Check-only:
  #   DRAMA_LIPSYNC_CHECK=1  (writes nothing; prints present/MISSING per item)
  #   bash <(curl -fsSL .../main/shared-utils/lipsync-deps.sh) --check
  # LATCHED, never aborting: a transient network failure reports FAILED and
  # leaves <oc-root>/.lipsync-deps.pending, and the next roll retries. The gate
  # itself is untouched and still refuses a lip-sync job on an incomplete box.
  echo ""
  echo "  Converging Skill 75 lip-sync deps (mediapipe, opencv, numpy, face_landmarker.task)..."
  _LIPSYNC_DEPS_RC=0
  if command -v ensure_lipsync_deps >/dev/null 2>&1; then
    # `|| rc=$?` (the converge_presentation_deps idiom) keeps errexit from
    # aborting the pass on an incomplete install.
    ensure_lipsync_deps --apply || _LIPSYNC_DEPS_RC=$?
  else
    echo "  ⚠ shared-utils/lipsync-deps.sh missing from the extracted tree — Skill 75 lip-sync prerequisites were NOT verified. Manual: bash <(curl -fsSL https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/shared-utils/lipsync-deps.sh)" >&2
    _LIPSYNC_DEPS_RC=2
  fi
  if [ "$_LIPSYNC_DEPS_RC" -ne 0 ]; then
    echo "  ⚠ Skill 75 lip-sync readiness INCOMPLETE (ensure_lipsync_deps exit $_LIPSYNC_DEPS_RC) -- the picture gate and the measured clip gate will REFUSE lip-sync jobs on this box until repaired. Content updates already delivered are NOT rolled back; the next roll retries this step." >&2
  fi
  export _LIPSYNC_DEPS_RC
  # ponytail: rc is exported for a later readiness probe but NOT folded into the
  # final exit code, so an incomplete lip-sync install cannot flip every fleet
  # roll red on its own. The FAILED line + .lipsync-deps.pending marker are the
  # loud signal. Upgrade path: latch it next to _PRES_DEPS_CONVERGE_RC if the
  # fleet wants this class to gate roll success.
  # ----------------------------------------------------------
  # `jsonschema` for the page / launch skills (CON-13)
  # ----------------------------------------------------------
  # Skills 49, 71, 78-83, 44 and 38 import jsonschema (Skill 79's checkout
  # validator does at module load). No installer provisioned it, so a box that
  # lacked it failed at Skill 83 `check`, after the launch had spent images.
  # Runs on EVERY full pass (not sentinel-gated) so boxes installed before this
  # fix are backfilled. oc_ensure_jsonschema (lib-onboarding-state.sh, the same
  # function install.sh Step 6.5c calls) installs the requirement declared in
  # 83-black-friday-launcher/PREREQS.json and verifies it with a real import.
  # Inspect only: bash update-skills.sh --check. LATCHED, never aborting: a
  # failure is reported loudly, oc_ensure_jsonschema writes the NOT_READY receipt
  # (<root>/logs/launch-skills-readiness.json), the final exit code becomes 2
  # (same "content current, infrastructure needs attention" family as the GHL MCP
  # and presentation latches below) and the next roll retries. Content already
  # delivered is never rolled back.
  # INTERPRETER: on a Docker VPS platform/vps/bootstrap.sh re-execs this updater
  # INSIDE the client container, so `python3` here is the container's python3,
  # the one the agent runtime uses. jsonschema is installed with pip --target into
  # <root>/pydeps/py<X.Y>/ (the one install an externally-managed Python accepts;
  # no --user, no --break-system-packages). On a Docker box that is under
  # /data/.openclaw, the bind-mount, so it survives a container recreate; every
  # importer puts the folder on sys.path itself, and the Black Friday Launcher
  # re-checks and repairs the import before it builds anything.
  echo ""
  echo "  Converging jsonschema (Skills 49, 71, 78-83, 44, 38)..."
  _JSONSCHEMA_RC=0
  if ! command -v oc_ensure_jsonschema >/dev/null 2>&1 && [ -f "$ONBOARDING_DIR/lib-onboarding-state.sh" ]; then
    # shellcheck source=/dev/null
    source "$ONBOARDING_DIR/lib-onboarding-state.sh" || true
  fi
  if command -v oc_ensure_jsonschema >/dev/null 2>&1; then
    oc_ensure_jsonschema --apply || _JSONSCHEMA_RC=$?
  else
    echo "  ⚠ lib-onboarding-state.sh with oc_ensure_jsonschema missing from the extracted tree — jsonschema was NOT verified. Manual: cd to the 83-black-friday-launcher folder and run python3 -m launcher_core.cli dependencies --install (it installs into the pydeps folder with pip --target; never --break-system-packages, never a venv)" >&2
    _JSONSCHEMA_RC=2
  fi
  if [ "$_JSONSCHEMA_RC" -ne 0 ]; then
    echo "  ⚠ jsonschema NOT importable (rc=$_JSONSCHEMA_RC) -- the Skill 79 checkout validator and every wrapper that loads it will fail on this box until repaired. This box is NOT READY for the launch skills (49, 71, 78-83, 44, 38). Content updates already delivered are NOT rolled back; the final exit code carries this latch and the next roll retries this step." >&2
  elif [ -x "$SKILLS_DIR/shared-utils/check-skill-prereqs.sh" ] && [ -d "$SKILLS_DIR/83-black-friday-launcher" ]; then
    # The wiring pass checked 83's prerequisites BEFORE this install; re-record so
    # the state file does not keep a now-stale missingPrereqs entry. Read-only.
    bash "$SKILLS_DIR/shared-utils/check-skill-prereqs.sh" "$SKILLS_DIR/83-black-friday-launcher" >/dev/null 2>&1 || true
  fi
  export _JSONSCHEMA_RC
  # FIX 71 (persistence): record the venv interpreter in the box secrets env (values
  # are a path, never a secret) so the door + engine resolve the venv python on the
  # next run without depending on this process env. Append-only + idempotent.
  if [ -n "${PRESENTATION_PIPELINE_INTERPRETER:-}" ]; then
    _PRES_SECRETS_ENV="${OC_SECRETS_ENV:-}"
    [ -z "$_PRES_SECRETS_ENV" ] && [ "${OC_PLATFORM:-}" = "vps" ] && _PRES_SECRETS_ENV="/data/.openclaw/secrets/.env"
    [ -z "$_PRES_SECRETS_ENV" ] && _PRES_SECRETS_ENV="$HOME/.openclaw/secrets/.env"
    if [ -n "$_PRES_SECRETS_ENV" ]; then
      mkdir -p "$(dirname "$_PRES_SECRETS_ENV")" 2>/dev/null
      touch "$_PRES_SECRETS_ENV" 2>/dev/null || true
      if grep -q '^export PRESENTATION_PIPELINE_INTERPRETER=' "$_PRES_SECRETS_ENV" 2>/dev/null; then
        sed -i.bak-presvenv "s|^export PRESENTATION_PIPELINE_INTERPRETER=.*|export PRESENTATION_PIPELINE_INTERPRETER=\"${PRESENTATION_PIPELINE_INTERPRETER}\"|" "$_PRES_SECRETS_ENV" 2>/dev/null \
          && echo "  ✓ PRESENTATION_PIPELINE_INTERPRETER updated in $_PRES_SECRETS_ENV" \
          || echo "  ⚠ could not update PRESENTATION_PIPELINE_INTERPRETER in $_PRES_SECRETS_ENV (non-fatal; set it by hand)"
      else
        printf 'export PRESENTATION_PIPELINE_INTERPRETER="%s"\n' "$PRESENTATION_PIPELINE_INTERPRETER" >> "$_PRES_SECRETS_ENV" 2>/dev/null \
          && echo "  ✓ PRESENTATION_PIPELINE_INTERPRETER recorded in $_PRES_SECRETS_ENV" \
          || echo "  ⚠ could not write PRESENTATION_PIPELINE_INTERPRETER to $_PRES_SECRETS_ENV (non-fatal; set it by hand)"
      fi
    fi
  fi

  # ----------------------------------------------------------
  # R14: REAP THE GHL MCP STATUS LINE.
  #
  # wire_ghl_mcp used to background ghl-mcp-autostart.sh to /tmp/ghl-mcp-autostart.log
  # and nothing ever read it. Since GU-019 the update path runs the script
  # SYNCHRONOUSLY in retirement mode (no build, so no long hang) and writes its
  # STATUS line to the same file. install.sh Step 14a parses the same states, so
  # both paths describe the state the same way.
  # ----------------------------------------------------------
  GHL_MCP_STATUS_LINE=""
  if [ -f /tmp/ghl-mcp-autostart.log ]; then
    GHL_MCP_STATUS_LINE="$(grep -E '^STATUS:' /tmp/ghl-mcp-autostart.log 2>/dev/null | tail -1 || true)"
  fi
  echo ""
  case "$GHL_MCP_STATUS_LINE" in
    "")                             echo "  GHL MCP: no STATUS line captured (autostart may still be running in the background, or skill 36 is not installed) -- see /tmp/ghl-mcp-autostart.log" ;;
    *HEALTHY_ALREADY*|*"=HEALTHY "*) echo "  ✓ GHL MCP running + ANSWERING JSON-RPC. ${GHL_MCP_STATUS_LINE}" ;;
    *SKIPPED_NO_CREDS*)             echo "  ℹ GHL MCP not started -- GHL token absent (honest gap, not a failure). ${GHL_MCP_STATUS_LINE}" ;;
    *"=DEAF"*)                      echo "  ⚠ GHL MCP is listening but ANSWERING NOTHING (stale-dist deafness) -- every agent init will burn the full connectionTimeoutMs until fixed. ${GHL_MCP_STATUS_LINE}" ;;
    *TOKEN_REJECTED*)               echo "  ⚠ OLD STARTER LOG: GHL rejected the PIT. The community MCP is RETIRED — do NOT re-run the starter (it refuses) and do not restart the service. Rotate/repair GOHIGHLEVEL_API_KEY, then run: bash scripts/ghl-mcp-autostart.sh --retire. ${GHL_MCP_STATUS_LINE}" ;;
    *PIN_MISMATCH*|*PIN_INVALID*)   echo "  ⚠ GHL MCP refused to start: the vetted commit pin could not be honoured -- an UNPINNED third-party MCP is never started. ${GHL_MCP_STATUS_LINE}" ;;
    # DEFECT 1 (proven live 2026-08-04): before this STATUS existed, running
    # ghl-mcp-autostart.sh as root against a checkout owned by a different uid
    # silently swallowed every git error and surfaced ONLY as the generic
    # PIN_MISMATCH above -- which sent the operator to re-vet an innocent pin.
    # This dedicated line names the real remedy so a fleet roll never repeats
    # that misdiagnosis.
    *ROOT_OWNERSHIP_MISMATCH*)      echo "  ⚠ GHL MCP refused to start: this roll invoked ghl-mcp-autostart.sh as ROOT against a checkout owned by a different uid -- every git command was refused by git's dubious-ownership guard. FIX: never invoke it as root (VPS/Docker: docker exec -u node <ctr> bash ...; see scripts/activate-loop-protection.sh for the convention). ${GHL_MCP_STATUS_LINE}" ;;
    *STARTED_UNHEALTHY*)            echo "  ⚠ GHL MCP service installed but /health not green yet -- crash-only restart will retry. ${GHL_MCP_STATUS_LINE}" ;;
    *BUILD_FAILED*)                 echo "  ⚠ GHL MCP build failed -- the PREVIOUS dist was left intact. ${GHL_MCP_STATUS_LINE}" ;;
    # GU-019: retirement states. HEALTHY*/DEAF/PIN_* are now unreachable on a
    # current box (the starter fails closed); they stay mapped so an OLD log is
    # still explained correctly.
    *RETIRED_VERIFIED_OFF*)         echo "  ✓ GHL MCP: community MCP RETIRED and VERIFIED_OFF (no process, no listener, no supervisor, no ghl-community-mcp entry in mcp.servers; the official ghl-mcp registration is preserved). ${GHL_MCP_STATUS_LINE}" ;;
    *RETIRE_DRY_RUN*)               echo "  ℹ GHL MCP retirement DRY RUN -- nothing was touched. ${GHL_MCP_STATUS_LINE}" ;;
    *MIGRATION_FAILED*)             echo "  ⚠ GHL MCP retirement MIGRATION_FAILED -- the community MCP is NOT proven off. Residual state is in the receipt under \$OC_ROOT/.retired/. ${GHL_MCP_STATUS_LINE}" ;;
    *START_REFUSED_RETIRED*)        echo "  ✓ GHL MCP: the community MCP is RETIRED and the old starter refused -- nothing was started. ${GHL_MCP_STATUS_LINE}" ;;
    *)                              echo "  GHL MCP autostart ran. ${GHL_MCP_STATUS_LINE}" ;;
  esac

  # ----------------------------------------------------------
  # v10.15.4: Post-pull qc-completeness check. Read-only. Runs against the live
  # workforce after every successful skill pull.
  #
  # SILENT-MAINTENANCE (v17.0.18): a fleet roll / skill update is inherently
  # MAINTENANCE, so this embedded QC call MUST run with OPENCLAW_MAINTENANCE=1.
  # That forces qc-completeness.sh into quiet mode and SUPPRESSES its Telegram
  # alert entirely (log-only) — the embedded QC step can NEVER message a client
  # during a roll. The operator still gets the workforce QC STATUS folded into the
  # OPERATOR-ROUTED update note below (send_telegram_progress), so no visibility is
  # lost — only the client-facing alert is suppressed.
  #
  # v20.0.9 (SECURITY/PRIVACY): belt-and-suspenders — this call ALSO passes --quiet
  # (log-only path) AND inherits the roll-wide OPENCLAW_MAINTENANCE_SILENT=1 exported
  # at the top of main(). Any ONE of the three (OPENCLAW_MAINTENANCE=1, --quiet,
  # OPENCLAW_MAINTENANCE_SILENT=1) fully suppresses the send, and qc-completeness now
  # routes only to the OPERATOR (never the client owner / allowFrom[0]) in any case.
  # ----------------------------------------------------------
  QC_COMPLETENESS_SCRIPT="$SKILLS_DIR/23-ai-workforce-blueprint/scripts/qc-completeness.sh"
  QC_STATUS_LINE=""
  QC_COMPLETENESS_RC=0   # FIX 1: HONOR this exit code (was ignored). 0=PASS, 2=PARTIAL, 3=FAIL, 4=NO_WORKFORCE
  if [ -x "$QC_COMPLETENESS_SCRIPT" ]; then
    echo ""
    echo "  Running qc-completeness.sh against live workforce (maintenance mode — client alert suppressed)..."
    QC_OUTPUT="$(OPENCLAW_MAINTENANCE=1 bash "$QC_COMPLETENESS_SCRIPT" --quiet 2>&1)" || QC_COMPLETENESS_RC=$?
    QC_STATUS_LINE="$(printf '%s\n' "$QC_OUTPUT" | grep -E '^STATUS:' | tail -1 || true)"
    echo "  ${QC_STATUS_LINE:-qc-completeness ran (no STATUS line captured)} (exit $QC_COMPLETENESS_RC)"
  fi

  # ----------------------------------------------------------
  # Post-update: UPDATE PENDING flag LIFECYCLE + Telegram + backup block
  #
  # The flag is written ONLY when this run genuinely left activation work behind,
  # and REMOVED when it did not. The old code called write_update_pending_flag
  # unconditionally, so every clean run re-stamped a fresh "UPDATE PENDING" block
  # into AGENTS.md that told the agent to activate skills it had already
  # qc-passed, and nothing ever took it back out.
  #
  # The verdict is the SAME _RESUME_NEEDED signal the onboarding-resume cron
  # block below already used to decide there was nothing to self-heal — it was
  # simply never consulted before writing the flag. Computing it ONCE, here,
  # makes the flag and the cron agree by construction:
  #   gate == "no"            -> the gate PROVED unverified skills remain
  #   NEW_SKILLS_CSV non-empty -> new numbered skills need activation
  #   gate == "unknown"        -> the gate could not run; we do NOT know the box
  #                               is clean, so keep the flag (fail toward telling
  #                               the agent there is work, never toward silence)
  #   _pending_flag_currency_probe fails -> AGENTS.md still carries a PENDING
  #                               section from a DIFFERENT (or unparsable)
  #                               version. Neither ONBOARDING_GATE_OK nor
  #                               NEW_SKILLS_CSV can see this: a box whose
  #                               EXISTING skills all read qc-passed and grew
  #                               no new folders can still be sitting on a
  #                               stale, never-processed flag from a run weeks
  #                               ago. Its presence is not proof the work
  #                               happened -- see the probe's own header
  #                               comment (CONTENT-RECHECK-CONVERGENCE-PROBES,
  #                               above) for the 3-box pilot that reproduced
  #                               this: exit 0, stamp advanced, AGENTS.md and
  #                               MEMORY.md byte-identical, self-heal never ran.
  # ----------------------------------------------------------
  # R17: openclaw.json backup pile-up. Every script that edits the config writes its own
  # timestamped copy and nothing pruned them (102 on one box). Keep openclaw.json,
  # .last-good and the 3 newest others. Non-fatal.
  _pj="${_OC_SCRIPTS_DEST:-$HOME/.openclaw/scripts}/prune-openclaw-json-backups.sh"
  [ -f "$_pj" ] || _pj="$ONBOARDING_DIR/scripts/prune-openclaw-json-backups.sh"
  if [ -f "$_pj" ]; then bash "$_pj" 2>&1 | sed 's/^/  /' || true; fi

  # >>> UPDATE-PENDING-FLAG-LIFECYCLE-BEGIN (extracted verbatim by
  #     tests/unit/update-skills-pending-flag-staleness.test.sh)
  _RESUME_NEEDED="no"
  [ "${ONBOARDING_GATE_OK:-unknown}" = "no" ] && _RESUME_NEEDED="yes"       # gate proved unverified skills remain
  [ "${ONBOARDING_GATE_OK:-unknown}" = "unknown" ] && _RESUME_NEEDED="yes"  # gate did not run -- do not claim clean
  [ -n "${NEW_SKILLS_CSV:-}" ] && _RESUME_NEEDED="yes"                      # new numbered skills need activation
  _pending_flag_currency_probe || _RESUME_NEEDED="yes"                     # a stale/unparsable PENDING section is outstanding

  echo ""
  if [ "$_RESUME_NEEDED" = "yes" ]; then
    echo "  Writing UPDATE PENDING flag for agent activation..."
    write_update_pending_flag "$ONBOARDING_VERSION" "$NEW_SKILLS_CSV"
  else
    echo "  Verification gate GREEN and no new skills — removing the UPDATE PENDING flag (and sweeping any stale one)..."
    clear_update_pending_flag
  fi
  # <<< UPDATE-PENDING-FLAG-LIFECYCLE-END

  # ----------------------------------------------------------
  # ONB-UNIFYORDER: UNIFY RUNS ONCE, AFTER THE CANONICAL AGENTS.md IS FINAL.
  # Everything that writes the canonical AGENTS.md / TOOLS.md / USER.md in this
  # roll (skill installers, fleet standards, the UPDATE PENDING notice) has
  # finished by here, so the department copies made now are the copies the next
  # roll will find unchanged: a second update in a row copies and backs up
  # nothing, and writes no PRESERVED block into any IDENTITY.md. What the files
  # say is unchanged; only WHEN they are written moved.
  # A failure keeps the old contract (it used to gate the version stamp): the
  # stamp is withdrawn so the next roll retries, and this run returns 1.
  # ----------------------------------------------------------
  echo ""
  echo "  Unifying shared core files (AGENTS/TOOLS/USER copied from this box's canonical)..."
  if link_shared_core_files; then
    # B8 F2: core_files strips shared blocks appended into IDENTITY.md;
    # running it only before unification leaves department copies made
    # above divergent from the canonical ones made here. A second pass
    # after unification restores AGENTS/TOOLS/USER identity (no-op when
    # already unified). Guarded like every step: never stops the roll.
    oc_core_files || true
  else
    echo "  ⚠ link_shared_core_files reported warnings"
    _SHAREDCORE_STATUS="fail"  # D4[G]: renamed from the old _D5_ACTIVATION_STATUS name collision
    {
      echo ""
      echo "  ============================================================"
      echo "  SHARED CORE FILE UNIFICATION INCOMPLETE (link_shared_core_files)."
      echo "  The version stamp is WITHDRAWN so the next update retries it."
      echo "  ============================================================"
    } >&2
    rm -f "$SKILLS_DIR/.onboarding-version" 2>/dev/null || true
    if [ -f "$HOME/Downloads/openclaw-master-files/.onboarding-version" ]; then
      rm -f "$HOME/Downloads/openclaw-master-files/.onboarding-version" 2>/dev/null || true
    fi
  fi

  # ----------------------------------------------------------
  # v17.0.21: make roll-time activation SELF-HEALING. When this roll left work
  # for the agent (new numbered skills copied, OR the verification gate did NOT
  # pass), install the SAME SILENT, bounded, self-removing onboarding-resume cron
  # that install.sh installs — so the activation flag we just wrote is actually
  # driven to qc-passed autonomously instead of waiting on a human. CONDITIONAL:
  # if there is NO pending activation (gate green AND no new skills) we install
  # NOTHING. IDEMPOTENT: install_onboarding_resume_cron() leaves any existing
  # cron in place. SILENT: the cron carries no --channel/--to/--announce (it is a
  # main-session self-ping); it can never push to a client chat.
  if [ "$_RESUME_NEEDED" = "yes" ]; then
    echo "  Pending activation detected — ensuring the SILENT onboarding-resume cron (idempotent)..."
    if command -v install_onboarding_resume_cron >/dev/null 2>&1; then
      install_onboarding_resume_cron || echo "  ⚠ onboarding-resume cron install reported an issue (non-fatal; agent still has the flag)"
    else
      echo "  ⚠ install_onboarding_resume_cron unavailable (resume-cron lib not sourced) — skipping cron (agent still has the AGENTS.md flag)"
    fi
  else
    echo "  ✓ No pending activation (gate green, no new skills) — onboarding-resume cron NOT installed (nothing to self-heal)."
  fi

  echo "  Sending Telegram notification..."
  # ----------------------------------------------------------
  # FIX 1: HONEST REPORTING CONTRACT. The headline is CONDITIONAL on the
  # verification gate (ONBOARDING_GATE_OK) AND the workforce qc-completeness
  # exit code (QC_COMPLETENESS_RC, previously ignored). We NEVER say
  # "complete/installed/onboarded" unless BOTH gates pass. Otherwise we report
  # the truth: how many skills are verified vs. not, and that resume will retry.
  # ----------------------------------------------------------
  _TG_HEADLINE=""
  if [ "$ONBOARDING_GATE_OK" = "yes" ] && { [ "${QC_COMPLETENESS_RC:-0}" -eq 0 ] || [ "${QC_COMPLETENESS_RC:-0}" -eq 4 ]; }; then
    # Gate passed (qc=PASS, or NO_WORKFORCE which is not an install failure).
    _TG_HEADLINE="✅ OpenClaw skill update ${ONBOARDING_VERSION} verified-installed.

${ONBOARDING_GATE_SUMMARY:-all skills verified}."
  else
    # Honest partial. NEVER claim done.
    _TG_HEADLINE="⏳ OpenClaw skill update ${ONBOARDING_VERSION}: files synced, NOT all verified yet.

${ONBOARDING_GATE_SUMMARY:-verification gate did not produce a summary}.

The onboarding-resume cron will keep re-firing wiring + QC until every skill passes (it does NOT stop on a self-declared 'done')."
  fi

  if [ "${_JSONSCHEMA_RC:-0}" -ne 0 ]; then
    _TG_HEADLINE="${_TG_HEADLINE}

⚠️ NOT READY: the Black Friday Launcher and the page skills (49, 71, 78-83, 44, 38) cannot run on this box yet -- the Python package jsonschema is not importable (convergence exit ${_JSONSCHEMA_RC}). Content is current and was NOT rolled back. Fix: cd to the 83-black-friday-launcher folder and run python3 -m launcher_core.cli dependencies --install (never --break-system-packages, never a venv); the next roll retries it."
  fi

  # WS20-a / A20: the client sentence rides this completion note exactly once.
  # PR relay (_OC_CC_CLIENT_NOTE, set only on a first consolidated apply that
  # printed CLIENT-NOTE) wins; the dec8 notice (_OC_DEC8_CLIENT_NOTICE) is the
  # fallback for paths where the converter printed no CLIENT-NOTE. Both set
  # means the same sentence twice, so an elif keeps it to one hearing.
  if [ -n "${_OC_CC_CLIENT_NOTE:-}" ]; then
    _TG_HEADLINE="${_TG_HEADLINE}

${_OC_CC_CLIENT_NOTE}"
    echo "  [core-company] client note: ${_OC_CC_CLIENT_NOTE}"
  elif [ -n "${_OC_DEC8_CLIENT_NOTICE:-}" ]; then
    _TG_HEADLINE="${_TG_HEADLINE}

${_OC_DEC8_CLIENT_NOTICE}"
  fi

  send_telegram_progress "${_TG_HEADLINE}

New skills (need activation): ${NEW_SKILLS_CSV:-none -- updates only}.

Workforce QC: ${QC_STATUS_LINE:-not run} (exit ${QC_COMPLETENESS_RC:-?})

GHL MCP (Tier 2): ${GHL_MCP_STATUS_LINE:-no STATUS line captured}

Persona-index provisioning: ${_PIDX_SKIP_WARNINGS:+⚠️ SKIPPED — }${_PIDX_SKIP_WARNINGS:-OK (no skip warnings)}

Paste this to your agent:

▶ \"I just ran update-skills.sh. There is an UPDATE PENDING flag at the top of my AGENTS.md describing what changed. Check .onboarding-state.json and run the verification gate (scripts/onboarding-state.sh). Activate + QC every skill that is not yet qc-passed. Do NOT report done until the gate passes. Send me a summary when the gate is green.\"

(If you didn't get THIS Telegram note, the same instructions are also printed in your Terminal.)"

  case "$TELEGRAM_LAST_RESULT" in
    sent-operator:*)        echo "  ✓ Update-result note sent to OPERATOR chat ${TELEGRAM_LAST_RESULT#sent-operator:} (not the client)" ;;
    logged-no-operator-chat) echo "  ℹ Update-result note LOG-ONLY (no operator escalation chat configured) — agent picks up the AGENTS.md UPDATE PENDING flag; client is NOT auto-notified" ;;
    held-for-roll-watcher)  echo "  ℹ Update-result note HELD (running under a roll) — NOT sent to any chat; the roll watcher reads it from the status file; agent picks up the AGENTS.md UPDATE PENDING flag" ;;
    no-openclaw-cli)        echo "  ⚠ Update-result note skipped -- openclaw CLI not on PATH (Terminal backup block below)" ;;
    failed-operator:*)      echo "  ⚠ Update-result operator send FAILED -- see $LOG_FILE (NOT routed to client; Terminal backup block below)" ;;
  esac

  # Always print the backup block so client is never stranded
  cat <<'BACKUP_BLOCK'

╔════════════════════════════════════════════════════════════════════╗
║   BACKUP -- IF YOU DID NOT GET A TELEGRAM NOTE                      ║
╠════════════════════════════════════════════════════════════════════╣
║                                                                    ║
║   Open whatever you use to talk to your OpenClaw agent (Telegram,  ║
║   web UI, terminal chat -- whatever you have set up).               ║
║                                                                    ║
║   Paste this EXACT message to your agent (copy between the         ║
║   >>> and <<< markers):                                            ║
║                                                                    ║
║   >>>                                                              ║
║   I just ran update-skills.sh. There is an UPDATE PENDING flag     ║
║   at the top of my AGENTS.md describing what changed. Please       ║
║   follow the activation steps for any new skills listed in the     ║
║   flag. Run QC after each one. Send me a summary when complete.    ║
║   <<<                                                              ║
║                                                                    ║
║   Your agent will read the flag and walk through the activation    ║
║   for you. You don't need to type any other commands.              ║
║                                                                    ║
╚════════════════════════════════════════════════════════════════════╝

BACKUP_BLOCK

  # ----------------------------------------------------------
  # DEFECT 2 — FINAL VERDICT ON THE GHL MCP TIER-2 RUNTIME.
  #
  # Before this, wire_ghl_mcp printed the runtime FATALs and the run exited 0.
  # A 3-box pilot therefore reported "exit 0, 17-20 skills updated, stamp
  # advanced" on three boxes that were each carrying 7-10 runtime FATALs. That
  # is a HOLLOW UPDATE reported as a success, and it is the reason the hardening
  # "shipped" for a full release without landing anywhere.
  #
  # The exit code is 2, not 1, on purpose — see the long note at the latch in
  # wire_ghl_mcp. 2 is this script's documented "skills content is current, the
  # box's infrastructure needs attention" code, which fleet drivers already
  # distinguish from "stamp withheld" (1). Withholding the content stamp over a
  # pre-existing Tier-2 defect would brick rolls on boxes whose skills are
  # perfectly current.
  # ----------------------------------------------------------
  # ----------------------------------------------------------
  # U6D-CC-RUNTIME — FINAL VERDICT ON THE COMMAND CENTER RUNTIME-CONFIG
  # RECONCILER (2026-08-04 fix; NOT the "DEFECT 2" GHL-MCP block above — a
  # separate defect, same latch/continue/report/exit-non-zero pattern).
  #
  # Before this fix, ANY non-zero exit from reconcile_command_center_runtime.py
  # — including an UNPROVISIONED box (no ZHC identity yet, a KNOWN valid state)
  # and a genuine "refusing to clobber invalid existing data" case with no
  # remediation path — set _U6D_CC_CONFIG_FAIL, which withheld the
  # skills-content stamp entirely (exit 1) on boxes where SKILL38 and the GHL
  # MCP had both converged perfectly. The unprovisioned case is now a plain
  # advisory (see _WORKFORCE_INCOMPLETE_NOTES above) and never reaches here.
  # A genuine reconciliation failure (rc=1: invalid/corrupt existing CC
  # runtime data, or an I/O error) now latches _U6D_CC_RUNTIME_FATAL instead:
  # the stamp still writes, and this run's exit code becomes 2 — the SAME
  # "content current, infrastructure needs attention" code the GHL MCP block
  # above already uses, so fleet drivers do not need a new code to recognize
  # it.
  # ----------------------------------------------------------
  # REGISTRY-PARITY-CALL (post). Runs after EVERY write this updater makes,
  # immediately before the final return -- see registry_parity_gate() above.
  # A registry-parity failure is more severe than the infra-degraded (exit 2)
  # cases below: it is possible agent data was just lost, so this OVERRIDES
  # whatever exit code the rest of this run would otherwise report and exits
  # 78 (EX_CONFIG) directly, the moment it is detected, rather than folding
  # into the normal return-code decision tree.
  # CAN006: re-judge a failed pre-install front-door verdict now that the new
  # tree and stamp are in place; folded into the final return code below.
  # G1/G2 reasoning guard (END of updater). Split, stated plainly:
  #   openclaw.json entries are MERGE-preserved (ensure-reasoning.py step 1:
  #   missing reasoning/levels/window added, existing entries verbatim);
  #   per-agent catalogs are REGENERATED to the exact surviving global
  #   provider/id set (ensure-reasoning-levels.py step 2, run by step 1's
  #   helper and re-asserted here so a stale helper copy cannot silently
  #   degrade this to merge-only: stale providers/ids such as
  #   alibaba-token-plan / agnes-2.5 are dropped, chain providers added).
  # Catalog paths resolve per entry agentDir (see both helpers).
  _REASONING_GUARD_RC=0
  _ERG="${OC_PERSISTENT_SCRIPTS_DIR:-}/ensure-reasoning.py"
  [ -f "$_ERG" ] || _ERG="$ONBOARDING_DIR/scripts/ensure-reasoning.py"
  [ -f "$_ERG" ] || _ERG="$HOME/.openclaw/scripts/ensure-reasoning.py"
  _ERG_ROOT="${OPENCLAW_ROOT:-}"
  [ -n "$_ERG_ROOT" ] || _ERG_ROOT="${OC_ROOT:-}"
  [ -n "$_ERG_ROOT" ] || _ERG_ROOT="$HOME/.openclaw"
  [ -d "/data/.openclaw" ] && [ -z "${OPENCLAW_ROOT:-}" ] && _ERG_ROOT="/data/.openclaw"
  # Chown-back capture (G1 QC): runtime owner of the config BEFORE the guard
  # writes below, which may run as root on the VPS path. Restored after both
  # helpers (config + per-agent catalogs); helpers preserve mode themselves.
  _ERG_OWNER=""
  if [ -f "$_ERG_ROOT/openclaw.json" ]; then
    _ERG_OWNER="$(stat -c '%u:%g' "$_ERG_ROOT/openclaw.json" 2>/dev/null || stat -f '%u:%g' "$_ERG_ROOT/openclaw.json" 2>/dev/null || true)"
    case "$_ERG_OWNER" in *[!0-9:]*) _ERG_OWNER="" ;; esac
  fi
  if [ -f "$_ERG" ]; then
    python3 -I "$_ERG" --root "$_ERG_ROOT" >> "$LOG_FILE" 2>&1 || _REASONING_GUARD_RC=$?
  fi
  # Regeneration re-asserted on every update path (runs after the merge
  # above, which wrote any restored windows into openclaw.json first).
  _ERL_DIR="$(dirname "$_ERG")"
  _ERL="$_ERL_DIR/ensure-reasoning-levels.py"
  [ -f "$_ERL" ] || _ERL="$ONBOARDING_DIR/scripts/ensure-reasoning-levels.py"
  [ -f "$_ERL" ] || _ERL="$HOME/.openclaw/scripts/ensure-reasoning-levels.py"
  if [ -f "$_ERL" ]; then
    _ERL_RC=0
    python3 -I "$_ERL" --config "$_ERG_ROOT/openclaw.json" --agents-root "$_ERG_ROOT/agents" >> "$LOG_FILE" 2>&1 || _ERL_RC=$?
    [ "$_ERL_RC" -ne 0 ] && [ "$_REASONING_GUARD_RC" -eq 0 ] && _REASONING_GUARD_RC=$_ERL_RC
  else
    echo "  reasoning guard: ensure-reasoning-levels.py not found -- per-agent catalog regeneration skipped (older bundle?)" >&2
  fi
  # Chown-back restore: config + catalogs to the pre-guard runtime owner.
  if [ -n "${_ERG_OWNER:-}" ]; then
    chown "$_ERG_OWNER" "$_ERG_ROOT/openclaw.json" 2>/dev/null || true
    find "$_ERG_ROOT/agents" -name 'models.json' -exec chown "$_ERG_OWNER" {} + 2>/dev/null || true
  fi
  unset _ERG_OWNER
  if [ -f "$_ERG" ] || [ -f "$_ERL" ]; then
    if [ "$_REASONING_GUARD_RC" -eq 1 ]; then
      echo "  reasoning guard: gaps remain (see LOG_FILE ENSURE-REASONING lines); box is NOT reasoning-ready" >&2
    elif [ "$_REASONING_GUARD_RC" -eq 0 ]; then
      echo "  reasoning guard: every model has reasoning, five levels, real context window (catalogs regenerated)"
    fi
  fi

  _FD_FINAL_RC=0
  frontdoor_final_verdict || _FD_FINAL_RC=$?
  _REGISTRY_PARITY_POST_RC=0
  registry_parity_gate post || _REGISTRY_PARITY_POST_RC=$?
  if [ "$_REGISTRY_PARITY_POST_RC" -ne 0 ]; then
    echo "FATAL: registry-parity gate REFUSED at the END of this run (exit 78 / EX_CONFIG) -- see the banner above." >&2
    echo "       Skills content may already be current on disk, but the agent registry did not verify -- treat this box as UNVERIFIED, not updated." >&2
    exit 78
  fi

  # M5 marker sweep (rerun4 item 3): this run reached the end with the
  # registry-parity gate GREEN (post proof passed above). _m5_marker_sweep
  # clears a marker older than this run's start and keeps (and names) one
  # stamped during THIS run. _content_current_exit runs the same sweep on
  # the clean-rerun path, whose content-currency check is the equivalent
  # "nothing owed" proof.
  _m5_marker_sweep

  if [ "${_U6D_CC_RUNTIME_FATAL:-no}" = "yes" ]; then
    {
      echo ""
      echo "  ============================================================"
      echo "  UPDATE COMPLETED, BUT THE COMMAND CENTER RUNTIME CONFIG (U6d)"
      echo "  COULD NOT BE RECONCILED."
      echo "  Skills content IS current and the version stamp WAS written."
      printf '%s\n' "${_U6D_CC_RUNTIME_DETAIL:-  (no detail captured)}" | sed 's/^/    /'
      echo ""
      echo "  The reconciler's own FATAL message above states the exact"
      echo "  remediation command for this box's specific data problem."
      echo "  Fix it, then re-run:"
      echo "    python3 \"\$OC_ROOT\"/skills/23-ai-workforce-blueprint/../shared-utils/reconcile_command_center_runtime.py \\"
      echo "      --workspace \$OC_WORKSPACE --command-center-dir <your Command Center checkout>"
      echo "  (\$OC_ROOT is ~/.openclaw on Mac, /data/.openclaw on VPS)"
      echo ""
      echo "  Exiting 2 = content current, infrastructure needs attention."
      echo "  This is deliberately NOT 0: a roll that leaves the Command"
      echo "  Center departments/branding unreconciled has not fully succeeded."
      echo "  ============================================================"
      echo ""
    } >&2
  fi

  if [ "${GHL_MCP_RUNTIME_FATAL:-no}" = "yes" ]; then
    {
      echo ""
      echo "  ============================================================"
      echo "  UPDATE COMPLETED, BUT THE GHL MCP (Tier 2) IS MISCONFIGURED."
      echo "  Skills content IS current and the version stamp WAS written."
      echo "  The INSTALLED MCP service does not match the shipped standard:"
      printf '%s\n' "${GHL_MCP_RUNTIME_DETAIL:-  (no detail captured)}" | sed 's/^/    /'
      echo ""
      echo "  autostart on this run: ${GHL_MCP_AUTOSTART_RAN:-unknown}"
      echo "  The community MCP start path is RETIRED — re-run the retirement"
      echo "  transaction (idempotent), then re-check it:"
      echo "    bash \"\$OC_ROOT\"/scripts/ghl-mcp-autostart.sh --retire"
      echo "    bash \"\$OC_ROOT\"/scripts/ghl-mcp-autostart.sh --status"
      echo "  (\$OC_ROOT is ~/.openclaw on Mac, /data/.openclaw on VPS)"
      echo ""
      echo "  Exiting 2 = content current, infrastructure needs attention."
      echo "  This is deliberately NOT 0: a roll that leaves the MCP"
      echo "  misconfigured has not succeeded."
      echo "  ============================================================"
      echo ""
    } >&2
  fi

  if [ "${_JSONSCHEMA_RC:-0}" -ne 0 ]; then
    {
      echo ""
      echo "  ============================================================"
      echo "  UPDATE COMPLETED, BUT THIS BOX IS NOT READY FOR THE LAUNCH SKILLS."
      echo "  Skills content IS current and the version stamp WAS written."
      echo "  The Python package jsonschema is not importable (exit ${_JSONSCHEMA_RC}), so the"
      echo "  Black Friday Launcher and the page skills (49, 71, 78-83, 44, 38) fail"
      echo "  until it is. Receipt: <root>/logs/launch-skills-readiness.json"
      echo "  Fix, then re-run (or let the next roll retry):"
      echo "    cd to the 83-black-friday-launcher folder, then: python3 -m launcher_core.cli dependencies --install"
      echo "    (it installs into <root>/pydeps/py<X.Y>/ with pip --target; never --break-system-packages, never a venv)"
      echo "  Inspect only: bash update-skills.sh --check"
      echo ""
      echo "  Exiting 2 = content current, infrastructure needs attention."
      echo "  ============================================================"
      echo ""
    } >&2
  fi

  # ONB-UNIFYORDER: unification failed after the stamp was written -> stamp withdrawn above; not a success.
  if [ "${_SHAREDCORE_STATUS:-ok}" != "ok" ]; then
    return 1
  fi
  if [ "${GHL_MCP_RUNTIME_FATAL:-no}" = "yes" ] || [ "${_U6D_CC_RUNTIME_FATAL:-no}" = "yes" ]; then
    return 2
  fi
  # PRES-033: presentation readiness latch. Same exit-2 family: content is
  # current, the presentation department's readiness is degraded, and fleet
  # drivers must not report this roll as fully successful.
  if [ "${_PRES_DEPS_CONVERGE_RC:-0}" -ne 0 ]; then
    return 2
  fi
  # NOT READY latch for the launch skills (jsonschema): same exit-2 family.
  if [ "${_JSONSCHEMA_RC:-0}" -ne 0 ]; then
    return 2
  fi
  # CANARY-R6-M3: a failed core-company conversion is never a clean success.
  # Skills content IS current and the version stamp WAS written, but the box
  # is not consolidated (converter receipt completed=false). Exit 2 (same
  # family as the latches above) so the roll records needs-fix naming the
  # converter failure instead of `updated`. The converter's own warning is
  # already in the end-of-run record; this latch only carries the verdict.
  if [ "${_CC_CONVERT_FATAL:-no}" = "yes" ]; then
    {
      echo ""
      echo "  ============================================================"
      echo "  UPDATE COMPLETED, BUT THE CORE-COMPANY CONVERSION DID NOT FINISH."
      echo "  Skills content IS current and the version stamp WAS written."
      printf '%s\n' "${_CC_CONVERT_DETAIL:-  (see the converter receipt and run record warnings)}"
      echo "  The box is NOT consolidated; do not treat this run as updated."
      echo ""
      echo "  Exiting 2 = content current, consolidation needs attention."
      echo "  ============================================================"
      echo ""
    } >&2
    return 2
  fi
  if [ "${_REASONING_GUARD_RC:-0}" -eq 1 ]; then
    return 2
  fi
  return "${_FD_FINAL_RC:-0}"
}

main "$@"
