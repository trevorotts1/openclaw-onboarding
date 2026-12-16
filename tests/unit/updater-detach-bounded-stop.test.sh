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
fn() { awk -v n="$2" '$0 ~ "^"n"\\(\\) *[{(]"{p=1} p{print} p&&/^[})]/{exit}' "$1"; }  # extract one top-level function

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

# ---- 1b. THE INCIDENT: the gateway is killed mid-run and the updater must finish -----------
# A copy of the script whose body after the detach block is a 4 s job that logs FINISHED.
awk '/^# >>> RELEASE-PIN BEGIN/{exit} {print}' "$R/scripts/weekly-full-update.sh" > "$T/wfu-fake.sh"
printf 'sleep 4; echo FINISHED >> "$HOME/.openclaw/skills/.update-log"; exit 0\n' >> "$T/wfu-fake.sh"
: > "$HOME/.openclaw/skills/.update-log"
# the fake gateway is its own session/process group, like the real one; the cron runs the script under it
python3 -c 'import subprocess,sys;subprocess.Popen(["bash","-c",sys.argv[1]],start_new_session=True,stdout=open(sys.argv[2],"w"),stderr=subprocess.STDOUT)' \
  "exec -a openclaw-gateway bash -c 'echo \$\$ > \"$T/gw.pid\"; bash \"$T/wfu-fake.sh\"; sleep 60'" "$T/gw.out"
for _ in $(seq 1 100); do [ -s "$T/gw.pid" ] && break; sleep 0.1; done
gpid="$(cat "$T/gw.pid" 2>/dev/null)"
sleep 1   # FIXED: the rebind kills the gateway ~1 s in, whether or not the updater has detached yet (on main it has not, so it dies)
{ [ -n "$gpid" ] && grep -q DETACHED "$T/gw.out"; } && ok "fake gateway ran the updater, which detached (gateway pid $gpid)" || bad "no detach under fake gateway: $(cat "$T/gw.out" 2>/dev/null)"
[ -n "$gpid" ] && kill -KILL -- "-$gpid" 2>/dev/null; [ -n "$gpid" ] && kill -KILL "$gpid" 2>/dev/null   # the rebind stops the gateway: whole group dies
for _ in $(seq 1 150); do grep -q FINISHED "$HOME/.openclaw/skills/.update-log" 2>/dev/null && break; sleep 0.1; done
grep -q FINISHED "$HOME/.openclaw/skills/.update-log" && ok "gateway killed mid-run: the updater still ran to the end" || bad "updater died with the gateway"

# the detached copy's exit status is written to the log (the cron wrapper itself always exits 0)
for _ in $(seq 1 100); do grep -q "detached updater exited rc=0" "$HOME/.openclaw/skills/.update-log" 2>/dev/null && break; sleep 0.1; done
grep -q "detached updater exited rc=0" "$HOME/.openclaw/skills/.update-log" && ok "detached updater's exit status is logged (rc=0)" || bad "detached exit status not logged"
awk '/^# >>> RELEASE-PIN BEGIN/{exit} {print}' "$R/scripts/weekly-full-update.sh" > "$T/wfu-rc.sh"; printf 'exit 75\n' >> "$T/wfu-rc.sh"
: > "$HOME/.openclaw/skills/.update-log"; WFU_DETACH=1 bash "$T/wfu-rc.sh" >/dev/null 2>&1
for _ in $(seq 1 100); do grep -q "exited rc=75" "$HOME/.openclaw/skills/.update-log" 2>/dev/null && break; sleep 0.1; done
grep -q "detached updater exited rc=75" "$HOME/.openclaw/skills/.update-log" && ok "a paused/failed detached run (exit 75) is visible in .update-log" || bad "exit 75 not logged: $(cat "$HOME/.openclaw/skills/.update-log")"

# ---- 1f. ps missing or failing: /proc still identifies the gateway; with neither, a warning is printed ----
mkdir -p "$T/nops"; printf '#!/bin/sh\nexit 1\n' > "$T/nops/ps"; chmod +x "$T/nops/ps"
if [ -r /proc/$$/cmdline ]; then
  out="$(PATH="$T/nops:$PATH" exec -a openclaw-gateway bash -c 'bash "$1" --foreground 2>&1; WFU_DETACH= PATH="$2:$PATH" bash "$1" 2>&1; echo "rc=$?"' _ "$R/scripts/weekly-full-update.sh" "$T/nops")"
  case "$out" in *"DETACHED from the gateway process tree"*) ok "no working ps: the gateway ancestor is still found through /proc" ;; *) bad "no /proc fallback: $out" ;; esac
else
  out="$(PATH="$T/nops:$PATH" bash "$R/scripts/weekly-full-update.sh" 2>&1)"
  case "$out" in *"gateway-ancestor detection is blind"*) ok "no ps and no /proc: a warning is printed instead of silence" ;; *) bad "blind detection is silent: $out" ;; esac
fi


# ---- 1d. the detached copy has its own overall deadline (the cron timeout only covers the wrapper) ----
awk '/^# >>> RELEASE-PIN BEGIN/{exit} {print}' "$R/scripts/weekly-full-update.sh" > "$T/wfu-hang.sh"
printf 'sleep 40; echo NEVER >> "$HOME/.openclaw/skills/.update-log"; exit 0\n' >> "$T/wfu-hang.sh"
: > "$HOME/.openclaw/skills/.update-log"
WFU_MAX_SECONDS=2 WFU_DETACH=1 bash "$T/wfu-hang.sh" >/dev/null 2>&1
for _ in $(seq 1 150); do grep -q DEADLINE "$HOME/.openclaw/skills/.update-log" 2>/dev/null && break; sleep 0.1; done
sleep 1
{ grep -q DEADLINE "$HOME/.openclaw/skills/.update-log" && ! grep -q NEVER "$HOME/.openclaw/skills/.update-log"; } && ok "hung detached updater is stopped at its own deadline" || bad "no overall deadline on the detached copy"

# ---- 1e. the deadline kills the updater's CHILD too, before the lease is free (non-launchd path) ----
# A fake updater that takes the real lease, then runs a 40 s child (update-skills.sh stand-in). A launchctl stub that
# fails forces the setsid / python new-session launch used on Linux, Docker and VPS boxes.
mkdir -p "$T/nl"; printf '#!/bin/sh\nexit 1\n' > "$T/nl/launchctl"; chmod +x "$T/nl/launchctl"
awk '/^# Never move the copy under a run/{exit} {print}' "$R/scripts/weekly-full-update.sh" > "$T/wfu-child.sh"
printf 'sleep 40 & echo $! > "$HOME/child.pid"; wait\n' >> "$T/wfu-child.sh"
export OPENCLAW_UPDATE_LEASE="$T/lk1e.lease" OPENCLAW_RELEASE_PIN_MODE=off; rm -f "$HOME/child.pid" "$OPENCLAW_UPDATE_LEASE"
PATH="$T/nl:$PATH" WFU_MAX_SECONDS=2 WFU_DETACH=1 bash "$T/wfu-child.sh" >/dev/null 2>&1
for _ in $(seq 1 100); do [ -s "$HOME/child.pid" ] && [ -e "$OPENCLAW_UPDATE_LEASE" ] && break; sleep 0.1; done
cpid="$(cat "$HOME/child.pid" 2>/dev/null)"
for _ in $(seq 1 250); do [ ! -e "$OPENCLAW_UPDATE_LEASE" ] && break; sleep 0.1; done   # lease released = the moment a second updater could start
if [ -n "$cpid" ] && [ ! -e "$OPENCLAW_UPDATE_LEASE" ] && ! kill -0 "$cpid" 2>/dev/null; then ok "deadline fired with a child running: child is dead by the time the lease is free"
else bad "child pid '$cpid' alive=$(kill -0 "$cpid" 2>/dev/null && echo yes || echo no) lease_free=$([ ! -e "$OPENCLAW_UPDATE_LEASE" ] && echo yes || echo no)"; fi
[ -n "$cpid" ] && kill -KILL "$cpid" 2>/dev/null
unset OPENCLAW_UPDATE_LEASE

# ---- 1c. gateway command lines with no trailing flags are recognised ----------------------
eval "$(fn "$R/scripts/weekly-full-update.sh" _wfu_pid_args)"
eval "$(fn "$R/scripts/weekly-full-update.sh" _wfu_is_gateway_pid)"
# stub ps so the parser sees chosen argument vectors
for a in "node openclaw.mjs gateway" "node /app/openclaw.mjs gateway" "/usr/local/bin/openclaw.real gateway" "node /usr/lib/node_modules/openclaw/dist/index.js gateway" "openclaw gateway run --port 1"; do
  ps() { echo "$a"; }; _wfu_is_gateway_pid 1 && ok "gateway recognised: $a" || bad "gateway missed: $a"
done
for a in "openclaw gateway-status" "node /app/server.mjs" "bash weekly-full-update.sh" "/Applications/OpenClaw.app/Contents/MacOS/x gateway"; do
  ps() { echo "$a"; }; _wfu_is_gateway_pid 1 && bad "not a gateway but matched: $a" || ok "not a gateway: $a"
done
unset -f ps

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
{ echo 'BOOTOUT_TIMEOUT=60; BOOTOUT_EXPLICIT=""'; fn "$A" _agent_scaled_seconds; fn "$A" _bootout_wait_seconds; fn "$A" _health_forward_seconds; fn "$A" _stop_gateway_job; } > "$T/oc.sh"
. "$T/oc.sh"
_oc_store_count() { echo 59; }
[ "$(_bootout_wait_seconds)" = 266 ] && ok "59 agents -> 266 s stop wait (was a flat 60)" || bad "scaled wait = $(_bootout_wait_seconds)"
_oc_store_count() { echo 900; }; [ "$(_bootout_wait_seconds)" = 600 ] && ok "wait capped at 600 s" || bad "cap"
_oc_store_count() { echo 59; }; BOOTOUT_EXPLICIT=1; [ "$(_bootout_wait_seconds)" = 60 ] && ok "explicit OC_ATOMIC_BOOTOUT_TIMEOUT wins" || bad "explicit"; BOOTOUT_EXPLICIT=""
SUPERVISOR=launchd; UIDN=1; GATEWAY_LABEL=x
_poll() { shift; "$@"; }; _gateway_unloaded() { [ -f "$T/killed" ]; }; _gateway_pid() { echo 4242; }
launchctl() { [ "$1" = kill ] && : > "$T/killed"; return 0; }; _warn() { :; }; _err() { :; }; _ok() { :; }
kill() { echo "bare kill(1) must not be used: $*" >> "$T/barekill"; }
_stop_gateway_job && [ ! -f "$T/barekill" ] && ok "gateway that ignores the stop is SIGKILLed and the run goes on" || bad "stop refused instead of escalating"

HEALTH_TIMEOUT=60; HEALTH_EXPLICIT=""; _oc_store_count() { echo 59; }
[ "$(_health_forward_seconds)" = 266 ] && ok "forward /healthz proof scales too: 59 agents -> 266 s (was a flat 60)" || bad "forward health wait = $(_health_forward_seconds)"

# the down-time budget (doctor's bound) scales with agents unless an operator set it
eval "$(fn "$A" _down_mark_stopped)"; _now() { echo 1000; }; _say() { :; }
DOWN_STARTED=""; DOWN_BUDGET=300; DOWN_BUDGET_SOURCE=rule; _oc_store_count() { echo 59; }; _down_mark_stopped t
[ "$DOWN_BUDGET" = 300 ] && ok "59 agents: the 300 s down-time rule is NOT raised (only the stop wait scales)" || bad "budget = $DOWN_BUDGET"
DOWN_STARTED=""; DOWN_BUDGET=300; DOWN_BUDGET_SOURCE=OC_ATOMIC_DOWN_BUDGET_SECONDS; _down_mark_stopped t
[ "$DOWN_BUDGET" = 300 ] && ok "an explicit down budget is never scaled" || bad "explicit budget changed: $DOWN_BUDGET"

# ---- 4. documented client command: bash <(curl ...) under the gateway (no regular-file $0) ----
# $0 is /dev/fd/N there; the detached copy must be the WHOLE script, not the unread tail.
# big fake: REPO_URL marker straight after the real header, 6000 padding lines, then FINISHED. A tail-only copy lacks REPO_URL (defined before the detach call).
awk '/^# >>> RELEASE-PIN BEGIN/{exit} {print}' "$R/scripts/weekly-full-update.sh" > "$T/wfu-big.sh"
{ echo 'echo "REPO=${REPO_URL:-MISSING}" >> "$HOME/.openclaw/skills/.update-log"'; seq 1 6000 | sed 's/^/# pad /'; echo 'echo FINISHED >> "$HOME/.openclaw/skills/.update-log"; exit 0'; } >> "$T/wfu-big.sh"
: > "$HOME/.openclaw/skills/.update-log"; rm -rf "$OPENCLAW_ROOT/fleet-refresh/detached"
out="$(WFU_SELF_URL="file://${T// /%20}/wfu-big.sh" exec -a openclaw-gateway bash -c 'bash <(cat "$1") 2>&1; echo "rc=$?"' _ "$T/wfu-big.sh")"
for _ in $(seq 1 100); do grep -q FINISHED "$HOME/.openclaw/skills/.update-log" 2>/dev/null && break; sleep 0.1; done
{ case "$out" in *DETACHED*"rc=0"*) true ;; *) false ;; esac; } && grep -q FINISHED "$HOME/.openclaw/skills/.update-log" && grep -q "REPO=https" "$HOME/.openclaw/skills/.update-log" \
  && ok "bash <(script) under a gateway: re-fetched whole script, detached copy ran to the end" || bad "process-substitution detach: $out"
out="$(WFU_SELF_URL="file://${T// /%20}/nope.sh" exec -a openclaw-gateway bash -c 'bash <(cat "$1") 2>&1; echo "rc=$?"' _ "$T/wfu-big.sh")"
case "$out" in *DETACHED*) bad "claimed DETACHED though the re-fetch failed: $out" ;; *"running in the foreground"*) ok "failed re-fetch: no false DETACHED, runs in the foreground" ;; *) bad "unexpected: $out" ;; esac
sleep 5; ls "$OPENCLAW_ROOT/fleet-refresh/detached" 2>/dev/null | grep -q . && bad "detached copy/env/marker files left behind" || ok "detached run cleaned up its copy, env file and marker"

# ---- 5. a second updater cannot start while one is live; a dead-pid lease is taken over ----
mkdir -p "$T/lk/scripts"; cp "$R/scripts/box-update-lock.sh" "$T/lk/scripts/"
awk '/^# Never move the copy under a run/{exit} {print}' "$R/scripts/weekly-full-update.sh" > "$T/lk/scripts/wfu-lease.sh"
echo 'echo ACQUIRED; exit 0' >> "$T/lk/scripts/wfu-lease.sh"
export OPENCLAW_RELEASE_PIN_MODE=off OPENCLAW_UPDATE_LEASE="$T/lk/lease"
sleep 300 & LIVE=$!; LSTART="$(ps -o lstart= -p "$LIVE" | tr -s ' ' | sed 's/^ *//;s/ *$//')"
printf 'pid=%s\nstart=%s\nrun_id=other\nrole=update-skills\ninstall_path=%s\nutc=2026-12-15T00:00:00Z\n' "$LIVE" "$LSTART" "$OPENCLAW_ROOT" > "$OPENCLAW_UPDATE_LEASE"
out="$(bash "$T/lk/scripts/wfu-lease.sh" --foreground 2>&1; echo "rc=$?")"
case "$out" in *"rc=75"*) ok "live updater holds the lease: second updater is DEFERRED (75), nothing started" ;; *) bad "second updater not refused: $out" ;; esac
builtin kill "$LIVE" 2>/dev/null; wait "$LIVE" 2>/dev/null
out="$(bash "$T/lk/scripts/wfu-lease.sh" --foreground </dev/null 2>&1; echo "rc=$?")"
case "$out" in *ACQUIRED*"rc=0"*) ok "dead-pid lease is taken over: the next updater starts" ;; *) bad "dead lease blocked the next run: $out" ;; esac
unset OPENCLAW_UPDATE_LEASE

# ---- 6. the path boxes really use: run-with-deadline.py, inside $(...) with a background grandchild ----
( ONBOARDING_DIR="$R"; export ONBOARDING_DIR
  s0=$(date +%s); out="$(oc_bounded_run 2 t bash -c 'sleep 60 & sleep 60' 2>&1)"; rc=$?; el=$(( $(date +%s) - s0 ))
  { [ "$rc" = 124 ] && [ "$el" -lt 12 ]; } && echo "  PASS: deadline helper in \$(...) with a grandchild: rc 124 in ${el}s" || echo "  FAIL: deadline helper: rc=$rc ${el}s" ) > "$T/s6.out"
cat "$T/s6.out"; grep -q "^  FAIL" "$T/s6.out" && FAIL=$((FAIL+1)) || PASS=$((PASS+1))

# ---- 6b. macOS never expands /home/* (autofs opendir hang); Linux still does ----
snip="$(grep -F '_pm2_homes="$(printf' "$R/scripts/ghl-mcp-assert-runtime.sh")"
[ -n "$snip" ] && ok "found the /home/* line in ghl-mcp-assert-runtime.sh" || bad "/home/* line missing"
rm -f "$T/globbed"; printf() { : > "$T/globbed"; }
uname() { echo Darwin; }; _pm2_homes=""; eval "$snip"; [ ! -f "$T/globbed" ] && ok "Darwin: /home/* is never expanded" || bad "Darwin expanded /home/*"
uname() { echo Linux; };  _pm2_homes=""; eval "$snip"; [ -f "$T/globbed" ] && ok "Linux: /home/* still swept" || bad "Linux no longer sweeps /home/*"
unset -f printf uname

# ---- 6c. a hung runtime assert ends wire_ghl_mcp's check with the exit-2 failure latch, in seconds ----
mkdir -p "$T/gm"; printf '#!/usr/bin/env bash\nsleep 60 &\nsleep 60\n' > "$T/gm/ghl-mcp-assert-runtime.sh"
{ echo 'chk() {'; sed -n '/^  local RUNTIME_ASSERT=""/,/^}/p' "$R/update-skills.sh"; } > "$T/chk.sh"
. "$T/chk.sh"
( ONBOARDING_DIR="$R"; export ONBOARDING_DIR OC_PERSISTENT_SCRIPTS_DIR="$T/gm" OPENCLAW_GHL_ASSERT_TIMEOUT_SECONDS=2
  LOG_FILE="$T/chk.log"; AUTOSTART=/nonexistent; GHL_MCP_RUNTIME_FATAL=""
  s0=$(date +%s); chk >/dev/null 2>&1; el=$(( $(date +%s) - s0 ))
  { [ "$GHL_MCP_RUNTIME_FATAL" = yes ] && [ "$el" -lt 15 ]; } && echo "  PASS: hung GHL assert: FATAL latch set (exit-2 contract) in ${el}s" || echo "  FAIL: hung GHL assert: fatal='$GHL_MCP_RUNTIME_FATAL' ${el}s" ) > "$T/s6c.out"
cat "$T/s6c.out"; grep -q "^  FAIL" "$T/s6c.out" && FAIL=$((FAIL+1)) || PASS=$((PASS+1))

echo "passed=$PASS failed=$FAIL"; [ "$FAIL" -eq 0 ]
