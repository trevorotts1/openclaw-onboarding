#!/usr/bin/env bash
# Dec 15 2026 incidents: (1) the cron updater died with the gateway it was a child of,
# (2) an unbounded /home/* glob hung the updater for 9 hours, (3) a gateway that ignored
# the stop signal past a flat 60 s made oc-atomic-upgrade refuse to stop and refuse to roll back.
set -uo pipefail
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/updater-detach.XXXXXX")"; trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
ok()  { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
fn() { awk -v n="$2" '$0 ~ "^"n"\\(\\) *\\{"{p=1} p{print} p&&/^}/{exit}' "$1"; }  # extract one top-level function

# ---- 1. weekly-full-update.sh detaches when a gateway process is an ancestor -------------
export HOME="$T/home"; mkdir -p "$HOME/.openclaw/skills"
export OPENCLAW_ROOT="$HOME/.openclaw" OPENCLAW_RELEASE_PIN_MODE=enforce OPENCLAW_RELEASE_PIN_FILE="$T/none.json"
unset OPENCLAW_APPROVED_RELEASE
# the refused pin makes the real body exit 78 in milliseconds, so the test never touches the network
out="$(exec -a openclaw-gateway bash -c 'bash "$1" 2>&1; echo "rc=$?"' _ "$R/scripts/weekly-full-update.sh")"
case "$out" in *"DETACHED from the gateway process tree"*"rc=0"*) ok "under a gateway: detaches and returns 0 at once" ;; *) bad "no detach under gateway: $out" ;; esac
for _ in $(seq 1 100); do grep -q "REFUSED" "$HOME/.openclaw/skills/.update-log" 2>/dev/null && break; sleep 0.1; done
grep -q "REFUSED" "$HOME/.openclaw/skills/.update-log" 2>/dev/null && ok "detached copy ran and logged to .update-log" || bad "detached copy never logged"
out="$(exec -a openclaw-gateway bash -c 'bash "$1" --foreground 2>&1; echo "rc=$?"' _ "$R/scripts/weekly-full-update.sh")"
case "$out" in *"rc=78"*) ok "--foreground stays in the foreground" ;; *) bad "--foreground detached: $out" ;; esac
out="$(bash "$R/scripts/weekly-full-update.sh" 2>&1; echo "rc=$?")"
case "$out" in *"rc=78"*) ok "no gateway ancestor: foreground (terminal runs unchanged)" ;; *) bad "detached without gateway: $out" ;; esac

# ---- 2. update-skills.sh: bounded child + dead 'running' marker --------------------------
export OC_CONFIG="$HOME/.openclaw" SKILLS_DIR="$HOME/.openclaw/skills" ONBOARDING_DIR="$T/empty" _SCRIPT_DIR="$T/empty"; mkdir -p "$T/empty"
{ for f in oc_bounded_deadline_helper oc_bounded_seconds oc_bounded_run oc_run_record_path oc_run_warn oc_run_record_reap_dead; do fn "$R/update-skills.sh" "$f"; done; } > "$T/us.sh"
# shellcheck disable=SC1091
. "$T/us.sh"
s0=$(date +%s); oc_bounded_run 2 t bash -c 'sleep 30' >/dev/null 2>&1; rc=$?; el=$(( $(date +%s) - s0 ))
{ [ "$rc" = 124 ] && [ "$el" -lt 15 ]; } && ok "child with no deadline helper is still bounded (rc 124 in ${el}s)" || bad "unbounded child: rc=$rc ${el}s"
printf '{"state":"running","pid":999999,"started_at":"2026-12-15T07:00:00Z"}' > "$SKILLS_DIR/.onboarding-last-run.json"
msg="$(oc_run_record_reap_dead 2>&1)"
case "$msg" in *"died while running"*) ok "dead-pid 'running' marker is named and replaced" ;; *) bad "dead marker not reaped: $msg" ;; esac
printf '{"state":"running","pid":%s,"started_at":"x"}' "$$" > "$SKILLS_DIR/.onboarding-last-run.json"
[ -z "$(oc_run_record_reap_dead 2>&1)" ] && ok "a live pid is never called dead" || bad "live pid reaped"

# ---- 3. oc-atomic-upgrade.sh: scaled stop wait, SIGKILL escalation ------------------------
A="$R/scripts/oc-atomic-upgrade.sh"
{ echo 'BOOTOUT_TIMEOUT=60; BOOTOUT_EXPLICIT=""'; fn "$A" _bootout_wait_seconds; fn "$A" _stop_gateway_job; } > "$T/oc.sh"
. "$T/oc.sh"
_oc_store_count() { echo 59; }
[ "$(_bootout_wait_seconds)" = 266 ] && ok "59 agents -> 266 s stop wait (was a flat 60)" || bad "scaled wait = $(_bootout_wait_seconds)"
_oc_store_count() { echo 900; }; [ "$(_bootout_wait_seconds)" = 600 ] && ok "wait capped at 600 s" || bad "cap"
_oc_store_count() { echo 59; }; BOOTOUT_EXPLICIT=1; [ "$(_bootout_wait_seconds)" = 60 ] && ok "explicit OC_ATOMIC_BOOTOUT_TIMEOUT wins" || bad "explicit"; BOOTOUT_EXPLICIT=""
SUPERVISOR=launchd; UIDN=1; GATEWAY_LABEL=x
_poll() { shift; "$@"; }; _gateway_unloaded() { [ -f "$T/killed" ]; }; _gateway_pid() { echo 4242; }
kill() { : > "$T/killed"; }; launchctl() { :; }; _warn() { :; }; _err() { :; }; _ok() { :; }
_stop_gateway_job && ok "gateway that ignores the stop is SIGKILLed and the run goes on" || bad "stop refused instead of escalating"

echo "passed=$PASS failed=$FAIL"; [ "$FAIL" -eq 0 ]
