#!/usr/bin/env bash
# =============================================================================
# weekly-full-update.sh — a box's own weekly update, identical to the operator's roll.
# =============================================================================
# Runs `scripts/fleet-refresh.sh --local --apply` from this box's onboarding
# clone, so the Sunday update does exactly what the operator's fleet roll does:
#   onboarding (update-skills.sh) + 999-setup (only if already installed)
#   + Command Center pull/build/restart (atomic-deploy.sh) + sessions.reset
#   + repair runner (OCT4 #5/#6/#7/#9, then author-missing-sops) + the
#   library-standard health gate (OCT4 #11) — all inside the root updater now
#   (OCT4 #10 one front door) — plus snapshot before / automatic rollback on
#   regression.
#
# Callers (both fetch this file from GitHub main, so every box runs the latest):
#   * the silent Sunday shell cron   (scripts/setup-weekly-update.sh)
#   * the Sunday agent cron, RULE 9 auto-apply and RULE 10 "install all" (cron-prompt.txt)
#
# It runs from the roll's own copy of the onboarding repo (the same one the
# operator's roll uses, <OpenClaw root>/fleet-refresh/onboarding), cloned if
# absent and synced to origin/main first. If no copy can be made (no git / no
# network to GitHub), it falls back to the root update-skills.sh fetched
# straight from main — which now carries the SAME full path itself (OCT4 #10),
# so the fallback is a narrower TRANSPORT (no snapshot/rollback machinery
# around it), never a narrower update.
#
# --onboarding-only: run ONLY the onboarding stage (the rare narrow case);
# passed through to both the fleet-refresh path and the fallback updater.
#
# PRE-FLIGHT (docs/FLEET-ROLL-RUNBOOK.md section 11): before any install step the updater
# checks account standing, provider standing, free storage and memory pressure. An enforced
# failure ends the run with the documented status "paused-preflight" (the updater prints
# "FLEET-PREFLIGHT-PAUSED: <reasons>"; this script's exit code is fleet-refresh.sh's, and the
# roll records outcome SKIPPED). Nothing is changed on a paused box. At most one plain note per
# issue per week goes to the client through their own Telegram agent.
#
# Never restarts the gateway, never sends a chat message. (The pre-flight note above is the one
# deliberate exception, sent by shared-utils/fleet_preflight.py, capped and recorded weekly.)
# Exit: fleet-refresh.sh's exit code (0 ok, 2 rolled back / partial, 3 unknown),
#       75 DEFERRED / PAUSED — another updater legitimately owns this box, or the
#       pre-flight paused the run (memory pressure, storage); nothing was changed
#       (critic.C13). 75 is never reported as success and is not a failure: retry
#       next time, never alert the client.
# =============================================================================
set -uo pipefail

REPO_URL="${FLEET_ROLL_REPO_URL:-https://github.com/trevorotts1/openclaw-onboarding.git}"
UPDATER_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/update-skills.sh"

# OCT4 issue #10: --onboarding-only passes through to whichever transport runs.
WFU_FLAGS=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --onboarding-only) WFU_FLAGS="--onboarding-only" ;;
    --foreground) WFU_FOREGROUND=1 ;;
    --help|-h)
      echo "Usage: weekly-full-update.sh [--onboarding-only] [--foreground]"
      echo "  (no flag)          The FULL update path (default, same as the operator's roll)"
      echo "  --onboarding-only  ONLY the onboarding stage (skip the shared tail)"
      exit 0 ;;
    *) echo "weekly-full-update.sh: unknown flag: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

# ── DETACH FROM THE GATEWAY (Eddie Otts, 2026-12-15) ─────────────────────────
# The box's cron job runs this script as a CHILD of the OpenClaw gateway. The
# departments step stops the gateway on purpose (workspace rebind), which killed
# this updater mid-run and left onboarding-last-run.json "running" with a dead pid.
# So when a gateway process is an ancestor, re-launch a private copy of this script
# fully detached (own session; on macOS a launchd one-shot) and return at once;
# the copy logs to the same .update-log. Foreground when WFU_FOREGROUND=1, when
# --foreground is given, under self-update, or when no gateway is an ancestor
# (terminal runs, tests). WFU_DETACH=1 forces it.
# A gateway ancestor is recognised by its argument vector, the same parser as
# oc-atomic-upgrade.sh _gateway_cmdline_entry (copied: that script cannot be sourced without running).
# shortcut: no marker from the cron runner; upgrade path: have it export one.
# ps first; a slim container without procps has only /proc, so read that when ps gives nothing.
_wfu_pid_args() {
  local _wa; _wa="$(ps -o args= -p "$1" 2>/dev/null)"
  [ -n "$_wa" ] || _wa="$( { tr '\0' ' ' < "/proc/$1/cmdline"; } 2>/dev/null)"
  printf '%s' "$_wa"
}
# Parent pid: ps, else field 4 of /proc/<pid>/stat (taken after the last ")" because the command name may hold spaces).
_wfu_pid_ppid() {
  local _wp; _wp="$(ps -o ppid= -p "$1" 2>/dev/null | tr -d ' ')"
  [ -n "$_wp" ] || _wp="$(sed -e 's/^.*) //' "/proc/$1/stat" 2>/dev/null | cut -d' ' -f2)"
  printf '%s' "$_wp"
}
_wfu_is_gateway_pid() (
  local args tok seen=0 first=""
  args="$(_wfu_pid_args "$1")"
  [ -n "$args" ] || exit 1
  case "$args" in *.app/*|*.app\ *) exit 1 ;; esac
  set -f
  for tok in $args; do
    if [ -z "$first" ]; then
      first="$tok"
      case "$tok" in openclaw-gateway|*/openclaw-gateway) exit 0 ;; esac
    fi
    if [ "$seen" = "0" ]; then
      case "$tok" in
        -*) ;;
        node|*/node|nodejs|*/nodejs) ;;
        openclaw|*/openclaw|openclaw.mjs|*/openclaw.mjs|*/openclaw.real|*/openclaw/dist/*.js|*/openclaw/dist/*.mjs) seen=1 ;;
        *) exit 1 ;;
      esac
      continue
    fi
    case "$tok" in -*) continue ;; esac
    [ "$tok" = "gateway" ] && exit 0
    exit 1
  done
  exit 1
)
_wfu_gateway_ancestor() {
  local cur="$$" n=0
  while [ -n "$cur" ] && [ "$cur" -gt 1 ] 2>/dev/null && [ "$n" -lt 64 ]; do
    _wfu_is_gateway_pid "$cur" && return 0
    cur="$(_wfu_pid_ppid "$cur")"
    n=$((n + 1))
  done
  # Neither ps nor /proc could even describe this shell: detection is blind, so say so instead of silently running in the foreground.
  [ -n "$(_wfu_pid_args "$$")" ] || echo "[weekly-full-update] WARNING: cannot read process information (no ps, no /proc): gateway-ancestor detection is blind; set WFU_DETACH=1 to force detaching" >&2
  return 1
}
_wfu_detach_self() {
  local root dir copy log cmd label how envf v ran
  root="${OPENCLAW_ROOT:-}"
  [ -n "$root" ] || { if [ -d /data/.openclaw ]; then root=/data/.openclaw; else root="$HOME/.openclaw"; fi; }
  dir="$root/fleet-refresh/detached"; log="${OPENCLAW_UPDATE_LOG:-$HOME/.openclaw/skills/.update-log}"
  mkdir -p "$dir" "$(dirname "$log")" 2>/dev/null && copy="$dir/weekly-full-update.$$.sh" || return 1
  if [ -f "$0" ]; then cp "$0" "$copy" 2>/dev/null || return 1
  else
    # bash <(curl ...) / piped: $0 is /dev/fd/N and holds only the part bash has not read yet, so copying it
    # gives a truncated script that dies in the detached run while this caller prints a false success.
    # Re-fetch the whole script instead; if that fails or looks incomplete, return 1 (run in the foreground).
    curl -fsSL --max-time 60 "${WFU_SELF_URL:-https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main/scripts/weekly-full-update.sh}" -o "$copy" 2>/dev/null \
      && grep -q '^set -uo pipefail' "$copy" && grep -q '^REPO_URL=' "$copy" && bash -n "$copy" 2>/dev/null || { rm -f "$copy"; return 1; }
  fi
  label="com.openclaw.weekly-update.$$"
  # The cron's --timeout-seconds only covers this wrapper, so the detached copy carries its own overall deadline
  # (default 2 h, WFU_MAX_SECONDS; TERM first, KILL only after WFU_KILL_GRACE, default 120 s, so a live oc-atomic window can finish its gateway restart proof and release its lock): a future hang must not hold the lease for ever. "set -m" gives the updater its
  # own process group, and the deadline signals the WHOLE group, so update-skills.sh (which inherited the lease)
  # dies with the shell whose EXIT trap releases it: no second updater can start beside a live child.
  # shortcut: a child that ignores TERM can outlive the owner (whose trap frees the lock) for up to WFU_KILL_GRACE; upgrade: signal children before the owner.
  local maxs="${WFU_MAX_SECONDS:-7200}"; case "$maxs" in ''|*[!0-9]*) maxs=7200 ;; esac
  # The one-shot starts with launchd's bare environment, so the box's own settings travel in a
  # 0600 file (never on a command line, where ps would show them) that the wrapper sources and deletes at the end.
  envf="$dir/weekly-full-update.$$.env"
  ( umask 077; { printf 'export HOME=%q PATH=%q\n' "$HOME" "$PATH"
      for v in $(compgen -e); do
        case "$v" in OPENCLAW_*|OC_*|FLEET_*|ONBOARDING_*|BFX_*|SELF_UPDATE_*|WFU_*|RESCUE_RANGERS_*|BLACKCEO_*|WEEKLY_FULL_UPDATE_*|ONLY_SKILLS) printf 'export %s=%q\n' "$v" "${!v}" ;; esac
      done; echo 'export WFU_DETACHED=1'; } > "$envf" ) 2>/dev/null || return 1
  # launchctl submit ALWAYS keeps a job alive (a job that exits 0 is re-run every ~10 s) and only the final
  # "launchctl remove" stops it. If this wrapper dies from a signal first, launchd re-runs it with a bare
  # environment: the .ran marker makes that re-run clean up and remove the job instead of running the updater
  # twice, and the env file lives until the end so a re-run never starts without the box's settings.
  ran="$dir/weekly-full-update.$$.ran"
  cmd="set -m; if [ -e $(printf '%q' "$ran") ]; then rm -f $(printf '%q' "$envf") $(printf '%q' "$copy") $(printf '%q' "$ran"); launchctl remove $label >/dev/null 2>&1; exit 0; fi; : > $(printf '%q' "$ran"); . $(printf '%q' "$envf"); bash $(printf '%q' "$copy") $WFU_FLAGS </dev/null >>$(printf '%q' "$log") 2>&1 & p=\$!; ( sleep $maxs; echo \"[weekly-full-update] DEADLINE ${maxs}s reached - stopping the detached updater so it cannot hold the lease forever\" >>$(printf '%q' "$log"); kill -TERM -- -\$p; sleep \${WFU_KILL_GRACE:-120}; kill -KILL -- -\$p ) >/dev/null 2>&1 & w=\$!; wait \$p; rc=\$?; kill \$w >/dev/null 2>&1; echo \"[weekly-full-update \$(date '+%Y-%m-%d %H:%M:%S')] detached updater exited rc=\$rc\" >>$(printf '%q' "$log"); rm -f $(printf '%q' "$envf") $(printf '%q' "$copy") $(printf '%q' "$ran"); launchctl remove $label >/dev/null 2>&1; true"
  if [ "$(uname -s)" = "Darwin" ] && command -v launchctl >/dev/null 2>&1 \
     && launchctl submit -l "$label" -- /bin/bash -c "$cmd" >/dev/null 2>&1; then how="launchd one-shot $label"
  elif command -v setsid >/dev/null 2>&1; then
    setsid /bin/bash -c "$cmd" </dev/null >/dev/null 2>&1 & how="setsid"
  elif command -v python3 >/dev/null 2>&1 \
     && python3 -c 'import subprocess,sys;subprocess.Popen(["/bin/bash","-c",sys.argv[1]],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)' "$cmd"; then how="python session leader"
  else nohup /bin/bash -c "$cmd" </dev/null >/dev/null 2>&1 & how="nohup"; fi
  echo "[weekly-full-update $(date '+%Y-%m-%d %H:%M:%S')] DETACHED from the gateway process tree ($how); progress and result in $log"
  return 0
}
if [ "${WFU_DETACHED:-0}" != 1 ] && [ "${WFU_FOREGROUND:-0}" != 1 ] && [ "${SELF_UPDATE_RUN:-0}" != 1 ] \
   && { [ "${WFU_DETACH:-0}" = 1 ] || _wfu_gateway_ancestor; }; then
  if _wfu_detach_self; then exit 0; fi
  echo "[weekly-full-update] could not detach (copy or launch failed) — running in the foreground" >&2
fi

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
# <<< RELEASE-PIN END <<<

_release_pin_require
_PIN_RC=$?
if [ "$_PIN_RC" -ne 0 ]; then
  echo "weekly-full-update.sh: REFUSED — ${OC_RELEASE_PIN_REASON}: no approved immutable release identity is configured; refusing to follow the moving default branch. Nothing was changed." >&2
  exit 78
fi
if [ "$RELEASE_REF" != "main" ]; then
  UPDATER_URL="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/${RELEASE_REF}/update-skills.sh"
fi

_wfu_sync_to_release() {
  local R="$1"
  if [ "$RELEASE_REF" = "main" ]; then
    git -C "$R" fetch -q --depth 1 origin +refs/heads/main:refs/remotes/origin/main || return 1
    git -C "$R" checkout -q -B main origin/main || return 1
    git -C "$R" reset -q --hard origin/main || return 1
  elif _release_is_sha "$RELEASE_REF"; then
    git -C "$R" fetch -q --depth 1 origin "$RELEASE_REF" || return 1
    git -C "$R" checkout -q --detach "$RELEASE_REF" || return 1
    git -C "$R" reset -q --hard "$RELEASE_REF" || return 1
    [ "$(git -C "$R" rev-parse HEAD)" = "$RELEASE_REF" ] || return 1
  else
    git -C "$R" fetch -q --depth 1 origin "refs/tags/$RELEASE_REF:refs/tags/$RELEASE_REF" || return 1
    git -C "$R" checkout -q -B "release-$RELEASE_REF" "refs/tags/$RELEASE_REF" || return 1
    git -C "$R" reset -q --hard "refs/tags/$RELEASE_REF" || return 1
    [ "$(git -C "$R" rev-parse HEAD)" = "$(git -C "$R" rev-parse "refs/tags/$RELEASE_REF")" ] || return 1
  fi
}

# cron runs with PATH=/usr/bin:/bin; openclaw, node, npm and pm2 live elsewhere.
# Without them sessions.reset and atomic-deploy.sh cannot run at all.
for d in "${OPENCLAW_ROOT:-/nonexistent}/npm-global/bin" /data/.openclaw/npm-global/bin \
         "$HOME/.openclaw/npm-global/bin" "$HOME/.npm-global/bin" "$HOME/.local/bin" \
         /usr/local/bin /opt/homebrew/bin; do
  [ -d "$d" ] && case ":$PATH:" in *":$d:"*) ;; *) PATH="$d:$PATH" ;; esac
done
export PATH

log() { echo "[weekly-full-update $(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# Stage timing + heartbeat (VPS FIX 3, 2026-12-10). One timing line per stage
# boundary, plus a "still working: <stage>" heartbeat at least every 5 minutes
# during the long fleet-refresh stage, so the OpenClaw command-cron runner
# (and anyone tailing stdout / .update-log) sees output while the update runs
# instead of killing it at --no-output-timeout-seconds. The heartbeat subshell
# is killed on every exit path (trap below). Still never messages the client.
WFU_STARTED_AT="$(date +%s)"
WFU_HEARTBEAT_PID=""
# Eastern 12-hour clock on every step start and end, so a slow box shows which step ate the time.
_wfu_clock() { TZ=America/New_York date '+%I:%M:%S %p'; }
_wfu_stage_begin() {
  WFU_STARTED_AT="$(date +%s)"
  log "step START $1 at $(_wfu_clock) Eastern"
}
_wfu_stage() {
  local now; now="$(date +%s)"
  log "stage: $1 took $((now - WFU_STARTED_AT))s (cumulative); step END $1 at $(_wfu_clock) Eastern, $((now - WFU_STARTED_AT))s elapsed"
  WFU_STARTED_AT="$now"
}
_wfu_heartbeat_start() {
  local stage="$1"
  # ponytail: the sleep runs in the background of THIS subshell, killed by
  # the TERM trap. Killing only the subshell left a foreground `sleep 300`
  # alive holding the cron output pipe open for up to 300s after the update
  # finished (QC repro: 3s sleep returned at 3.01s despite a kill at 0.2s).
  # Two shell facts shape this loop: a background job in a non-interactive
  # shell IGNORES SIGTERM, so the trap must live in the subshell body around
  # a foreground `wait` (bash runs the trap then exits on `exit 0` there);
  # and the trap kills the sleep so the pipe closes at once. Ceiling: if the
  # trap fires before `_wfu_sleep_pid` is set, the first sleep outlives the
  # subshell by its remaining time — upgrade path: kill by process group.
  ( trap 'kill "$_wfu_sleep_pid" 2>/dev/null; exit 0' TERM INT
    while :; do
      sleep 300 &
      _wfu_sleep_pid=$!
      wait "$_wfu_sleep_pid" && echo "[weekly-full-update $(date '+%Y-%m-%d %H:%M:%S')] still working: $stage"
    done ) &
  WFU_HEARTBEAT_PID=$!
}
_wfu_heartbeat_stop() {
  [ -n "$WFU_HEARTBEAT_PID" ] || return 0
  kill "$WFU_HEARTBEAT_PID" 2>/dev/null || true
  wait "$WFU_HEARTBEAT_PID" 2>/dev/null || true
  WFU_HEARTBEAT_PID=""
}

# ── SHARED INSTALLATION LEASE (mac.MAC-1 / consistency.C1) ───────────────────
# The box's own content update is an update WRITER, so it takes the same lease
# as update-skills.sh, self-update.sh, oc-atomic-upgrade.sh and the Saturday
# cron: /tmp/openclaw-update.lock, one record (pid + process start identity +
# run id). Liveness is decided by the RECORD — never by age, never by the
# file's mere existence (mac.MAC-13). A nested run (self-update → this script)
# INHERITS the lease from its ancestor and must not be refused: refusing our
# own children is the defect that closed PR #2612.
#
# A busy box is DEFERRED: exit 75, never "exit 0, nothing changed" (critic.C13).
EX_BUSY=75
WFU_LEASE="${OPENCLAW_UPDATE_LEASE:-/tmp/openclaw-update.lock}"
WFU_STATE=""      # "" | owned | inherited
WFU_IMPL=""

_wfu_start() { ps -o lstart= -p "$1" 2>/dev/null | tr -s ' ' | sed 's/^ *//;s/ *$//' || true; }
_wfu_ppid()  { ps -o ppid= -p "$1" 2>/dev/null | tr -d ' ' || true; }
_wfu_rpid() {
  if [ -d "$WFU_LEASE" ]; then head -1 "$WFU_LEASE/pid" 2>/dev/null || true
  else sed -n 's/^pid=\([0-9][0-9]*\).*/\1/p' "$WFU_LEASE" 2>/dev/null | head -1 || true
  fi
  return 0
}
_wfu_rstart() { sed -n 's/^start=//p' "$WFU_LEASE" 2>/dev/null | head -1 || true; return 0; }

_wfu_owner_live() {
  local _p _s
  if [ -d "$WFU_LEASE" ]; then
    _p="$(_wfu_rpid)"; [ -n "$_p" ] || return 1
    kill -0 "$_p" 2>/dev/null || return 1
    return 0
  fi
  [ -f "$WFU_LEASE" ] || return 1
  _p="$(_wfu_rpid)"; [ -n "$_p" ] || return 1
  kill -0 "$_p" 2>/dev/null || return 1
  _s="$(_wfu_rstart)"
  if [ -n "$_s" ]; then [ "$(_wfu_start "$_p")" = "$_s" ] || return 1; fi
  return 0
}

_wfu_in_owner_tree() {
  [ -d "$WFU_LEASE" ] && return 1
  _wfu_owner_live || return 1
  local _p _cur _n
  _p="$(_wfu_rpid)"; _cur="$$"; _n=0
  while [ -n "$_cur" ] && [ "$_cur" -gt 1 ] 2>/dev/null && [ "$_n" -lt 64 ]; do
    [ "$_cur" = "$_p" ] && return 0
    _cur="$(_wfu_ppid "$_cur")"
    _n=$((_n + 1))
  done
  return 1
}

_wfu_write_own() {
  printf 'pid=%s\nstart=%s\nrun_id=%s\nrole=%s\ninstall_path=%s\nutc=%s\n' \
    "$$" "$(_wfu_start "$$")" "${RUN_ID:-weekly-full-update-$$}" "weekly-full-update" "${B:-}" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$WFU_LEASE" 2>/dev/null
}

_wfu_load_helper() {
  local _h _d
  _d="$(CDPATH= cd -- "$(dirname -- "$0")" 2>/dev/null && pwd)"
  for _h in "$_d/box-update-lock.sh" \
            "${B:-$HOME/.openclaw}/scripts/box-update-lock.sh" \
            "${B:-$HOME/.openclaw}/fleet-refresh/onboarding/scripts/box-update-lock.sh"; do
    if [ -f "$_h" ]; then
      # shellcheck source=/dev/null
      . "$_h" || continue
      command -v box_update_lock_acquire >/dev/null 2>&1 && return 0
    fi
  done
  return 1
}

# 0 held · 3 a live foreign writer owns it · 1 unrecoverable.
_wfu_lease_acquire() {
  WFU_IMPL="inline"
  if _wfu_load_helper; then WFU_IMPL="helper"; fi

  if [ "$WFU_IMPL" = "helper" ]; then
    box_update_lock_acquire "$WFU_LEASE" "${RUN_ID:-weekly-full-update-$$}" "weekly-full-update" "${B:-}"
    case "$?" in
      0) WFU_STATE="owned"; log "lock: $WFU_LEASE held (shared lease)"; return 0 ;;
      3) return 3 ;;
      *) return 1 ;;
    esac
  fi

  if _wfu_in_owner_tree; then
    WFU_STATE="inherited"
    BFX_LOCK_RUN_ID="$(sed -n 's/^run_id=//p' "$WFU_LEASE" 2>/dev/null | head -1 || true)"
    BFX_LOCK_OWNER_PID="$(_wfu_rpid)"
    export BFX_LOCK_RUN_ID BFX_LOCK_OWNER_PID
    log "lock: inherited $WFU_LEASE from pid $(_wfu_rpid) (nested writer)"
    return 0
  fi

  if [ -e "$WFU_LEASE" ] && [ ! -f "$WFU_LEASE" ]; then
    _wfu_owner_live && return 3
    rm -rf "$WFU_LEASE" 2>/dev/null || return 1
  fi

  if command -v flock >/dev/null 2>&1; then
    exec 9<>"$WFU_LEASE" 2>/dev/null || return 1
    if ! flock -n 9 2>/dev/null; then
      exec 9>&- 2>/dev/null || true
      return 3
    fi
    if _wfu_owner_live; then
      flock -u 9 2>/dev/null || true
      exec 9>&- 2>/dev/null || true
      return 3
    fi
    _wfu_write_own || return 1
    WFU_STATE="owned"
    log "lock: acquired $WFU_LEASE (flock + record, pid $$)"
    return 0
  fi

  _wfu_owner_live && return 3
  if [ -e "$WFU_LEASE" ]; then rm -f "$WFU_LEASE" 2>/dev/null || return 1; fi
  ( set -o noclobber; : > "$WFU_LEASE" ) 2>/dev/null || return 3
  _wfu_write_own || return 1
  WFU_STATE="owned"
  log "lock: acquired $WFU_LEASE (exclusive create, pid $$)"
  return 0
}

_wfu_lease_release() {
  if [ "$WFU_STATE" = "owned" ]; then
    if [ "$WFU_IMPL" = "helper" ]; then
      command -v box_update_lock_release >/dev/null 2>&1 && box_update_lock_release
    elif _wfu_owner_live && [ "$(_wfu_rpid)" = "$$" ]; then
      rm -rf "$WFU_LEASE" 2>/dev/null || true
    fi
  fi
  WFU_STATE=""
  return 0
}

# ── the lease, before anything touches the onboarding copy ───────────────────
B="${OPENCLAW_ROOT:-}"
[ -n "$B" ] || { if [ -d /data/.openclaw ]; then B=/data/.openclaw; else B="$HOME/.openclaw"; fi; }
_wfu_lease_acquire
_WFU_RC=$?
case "$_WFU_RC" in
  0) trap '_wfu_heartbeat_stop; _wfu_stage "total"; _wfu_lease_release' EXIT ;;
  3) log "another updater owns this box — the shared installation lease ($WFU_LEASE) is held by pid $(_wfu_rpid). DEFERRED (exit 75): nothing changed"
     exit "$EX_BUSY" ;;
  *) log "REFUSED: could not take the shared installation lease at $WFU_LEASE — nothing changed"
     exit 1 ;;
esac

# Never move the copy under a run that is already in progress (e.g. the
# operator's roll): its lock lives in the OpenClaw root. Legacy marker, still
# honoured for a roll that predates the shared lease; judged by a LIVE pid,
# never by the lock's age. A busy box is DEFERRED (exit 75), never "exit 0".
for L in "${OPENCLAW_ROOT:-/nonexistent}" /data/.openclaw "$HOME/.openclaw"; do
  P="$(cat "$L/.fleet-refresh.lock/pid" 2>/dev/null)" && kill -0 "$P" 2>/dev/null && {
    log "another fleet-refresh (pid $P) is running on this box — DEFERRED (exit 75), nothing changed"; exit "$EX_BUSY"; }
done

# The roll's OWN copy of the onboarding repo, the same one the operator's roll
# keeps (scripts/fleet-roll-copy.sh, same steps): <OpenClaw root>/fleet-refresh/onboarding,
# refreshed to origin/main. The box's other clones are never used or changed.
# ONBOARDING_CLONE, when set, names an explicit clone to run from instead.
R="${ONBOARDING_CLONE:-$B/fleet-refresh/onboarding}"
if [ -z "${ONBOARDING_CLONE:-}" ] && [ -e "$R" ] && [ "$(git -C "$R" remote get-url origin 2>/dev/null)" != "$REPO_URL" ]; then
  rm -rf "$R"
fi
_wfu_stage_begin "sync-onboarding-copy"
PREV="$(git -C "$R" rev-parse HEAD 2>/dev/null || true)"
if [ -d "$R/.git" ]; then
  # Tool-owned copy, but an old scrub (or anyone) can leave edits in it, and
  # `checkout -B` aborts on them ("local changes ... would be overwritten") so the
  # whole update exited 1. Save them first in a stash that is kept in the copy and
  # never dropped, then hard-sync. If the stash cannot be written, stop: nothing
  # is ever discarded unsaved. Only this copy is touched, never another checkout.
  _n="$(git -C "$R" status --porcelain --untracked-files=all 2>/dev/null | wc -l | tr -d ' ')"
  if [ "${_n:-0}" -gt 0 ]; then
    _s0="$(git -C "$R" rev-parse -q --verify refs/stash 2>/dev/null || true)"
    if ! git -C "$R" -c user.name=fleet-refresh -c user.email=fleet-refresh@localhost \
           stash push -q --include-untracked -m "fleet-refresh auto-stash $(date -u +%Y%m%dT%H%M%SZ)"; then
      log "ERROR: could not save the $_n local change(s) in $R before syncing — nothing was changed on this box"
      exit 1
    fi
    _s1="$(git -C "$R" rev-parse -q --verify refs/stash 2>/dev/null || true)"
    if [ -n "$_s1" ] && [ "$_s1" != "$_s0" ]; then
      log "onboarding copy $R had $_n locally changed file(s): saved as stash ${_s1:0:12} (stash@{0}; kept in the copy, never dropped)"
    else
      log "WARNING: onboarding copy $R reported $_n local change(s) but git stashed nothing (e.g. a nested repository); syncing anyway"
    fi
  fi
  if ! _wfu_sync_to_release "$R"; then
    log "ERROR: could not sync $R to approved release $RELEASE_REF — nothing was changed on this box"
    exit 1
  fi
elif ! { mkdir -p "$(dirname "$R")" && _release_clone_source "$R" "$REPO_URL"; }; then
  # critic.C11 (code side): under self-update the content step is NEVER handed
  # to the bare updater — it has no snapshot and no rollback, so a bad release
  # would be unrecoverable on that box. Exit non-zero and say nothing changed.
  if [ "${SELF_UPDATE_RUN:-0}" = "1" ]; then
    log "REFUSED: no usable onboarding copy (could not create $R) and this run is under self-update — the bare updater has no snapshot/rollback, so it is never used here. Nothing was changed on this box."
    exit 1
  fi
  log "WARNING: no usable onboarding copy (could not create $R) — falling back to the root updater fetched from ${RELEASE_REF} (same FULL path per OCT4 #10; narrower transport only, no snapshot/rollback machinery around it)"
  tmp="$(mktemp "${TMPDIR:-/tmp}/openclaw-update-XXXXXX")"
  # Chain, never overwrite: the EXIT trap from the lease block (heartbeat
  # stop + total stage + lease release) must still run on this fallback
  # path — overwriting it leaked the heartbeat and the shared lease
  # (QC finding, weekly-full-update.sh:420).
  trap '_wfu_heartbeat_stop; _wfu_stage "total"; _wfu_lease_release; rm -f "$tmp"' EXIT
  _wfu_stage_begin "download-fallback-updater"
  curl -fsSL --max-time 60 "$UPDATER_URL" -o "$tmp" || { log "ERROR: could not download update-skills.sh"; exit 1; }
  _wfu_stage "download-fallback-updater"
  _wfu_heartbeat_start "update-skills (fallback transport)"
  bash "$tmp" $WFU_FLAGS
  _rc=$?
  [ "$_rc" -ne 75 ] || log "the updater paused (pre-flight): nothing was installed; exit 75, it will retry on the next scheduled run"
  exit "$_rc"
fi
log "onboarding copy $R: ${PREV:0:12} -> $(git -C "$R" rev-parse --short=12 HEAD)"
_wfu_stage "sync-onboarding-copy"

export FLEET_PREV_ONBOARDING_SHA="$PREV"   # rollback target for the snapshot
# Exit 75 from fleet-refresh.sh = the pre-flight paused this box (nothing installed): it passes
# straight through to the caller, which retries next time.
# No `exec`: stage timing + heartbeat need the parent alive around the long
# fleet-refresh stage (incl. the slow update-skills stage inside it). The
# fleet-refresh exit code still passes straight through as this script's.
_wfu_stage_begin "fleet-refresh"
_wfu_heartbeat_start "fleet-refresh (onboarding + command-center update)"
bash "$R/scripts/fleet-refresh.sh" --local --apply $WFU_FLAGS
_rc=$?
_wfu_heartbeat_stop
_wfu_stage "fleet-refresh"
exit "$_rc"
