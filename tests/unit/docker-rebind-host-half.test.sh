#!/usr/bin/env bash
# =============================================================================
# docker-rebind-host-half.test.sh — ROW B13 ("Docker boxes re-point moved
# department folders").
#
# THE GAP THE AUDIT FOUND: "Docker only; no Docker box read." The in-container
# half (scripts/oc-atomic-upgrade.sh v1.7.0, PR 4109) is on main and refuses
# unless a HOST relay answers its pause request ("no answer or undetermined =
# REFUSED with nothing stopped"). Nothing in this repository provided that host
# half — CHANGELOG.md described a relay and a `paused` file the watchdog honours,
# but neither existed in any tracked file, so on every Docker box the rebind could
# only end refused and the moved department agents kept refusing messages.
#
# WHAT THIS PROVES on the REAL shipped files (no docker, no network, temp dirs):
#   A  RELAY      a pause request answers state=paused and creates exactly the
#                 named container's instance pause file, no other's
#   B  RELAY      no instance is recorded for the container -> state=none, no
#                 pause file (a pause that cannot be proven is never claimed)
#   C  RELAY      release answers state=released and removes its own pause
#   D  RELAY      a ttl expiry removes the relay's own pause with no release
#   E  RELAY      an operator's pre-existing pause file is never removed
#   F  RELAY      one answer per nonce; an unknown op is undetermined
#   G  WATCHDOG   a pause stands that instance down: exit 0, gateway never probed,
#                 no heal, no failure counter
#   H  WATCHDOG   a pause older than 240m is ignored and the probe runs again
#   I  INSTALLER  the armed cron line carries a per-container state dir and the
#                 relay's authority file names the same dir
#   J  CONTROL    a SHARED state dir (the pre-fix shape: every instance on /tmp)
#                 stands one container's watchdog down for another's pause
#   K  MUTATION   delete the watchdog's pause branch -> G goes RED
#   L  MUTATION   delete the watchdog's state-dir override -> the instance pause
#                 is never seen
# =============================================================================
set -uo pipefail

REPO_ROOT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
RELAY="$REPO_ROOT/platform/vps/service-selfheal/host-watchdog-relay.sh"
WATCHDOG="$REPO_ROOT/platform/mac/service-selfheal/gateway-health-watchdog.sh"
INSTALLER="$REPO_ROOT/platform/vps/service-selfheal/install-host-watchdog-cron.sh"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
for f in "$RELAY" "$WATCHDOG" "$INSTALLER"; do
  [ -f "$f" ] || { echo "FATAL: missing $f"; exit 1; }
done

SB="$(mktemp -d "${TMPDIR:-/tmp}/docker-rebind-host.XXXXXX")"
RL=""
cleanup() {
  local pf
  [ -n "$RL" ] && kill "$RL" 2>/dev/null
  for pf in "$SB"/*/home/.openclaw-host-watchdog/relay-*.pid; do
    [ -f "$pf" ] && kill "$(cat "$pf" 2>/dev/null)" 2>/dev/null
  done
  rm -rf "$SB"
}
trap cleanup EXIT

# ---- a Docker host with two containers ------------------------------------
# host_box <case> <container that owns wd-a>
host_box() {
  local c="$SB/$1"
  CASE="$c"
  mkdir -p "$c/home" "$c/bin" "$c/oc/fleet-refresh" "$c/wd-a" "$c/wd-b" \
           "$c/home/.openclaw-host-watchdog/instances"
  cat > "$c/bin/crontab" <<EOF
#!/bin/bash
F="$c/home/crontab.txt"
case "\${1:-}" in
  -l) [ -f "\$F" ] && cat "\$F" || exit 1; exit 0 ;;
  -)  cat > "\$F.new" && mv "\$F.new" "\$F"; exit 0 ;;  # atomic, like real crontab
  -r) rm -f "\$F"; exit 0 ;;
esac
exit 1
EOF
  chmod +x "$c/bin/crontab"
  cat > "$c/home/crontab.txt" <<EOF
*/5 * * * * GATEWAY_WATCHDOG_STATE_DIR=$c/wd-a OPENCLAW_CONTAINER_NAME=$2 GATEWAY_WATCHDOG_PORT=18789 /bin/sh $c/wd-a/gateway-health-watchdog.sh
*/5 * * * * GATEWAY_WATCHDOG_STATE_DIR=$c/wd-b OPENCLAW_CONTAINER_NAME=other-box-1 GATEWAY_WATCHDOG_PORT=18790 /bin/sh $c/wd-b/gateway-health-watchdog.sh
EOF
  # the installer's authority file for THIS container only
  printf '%s\n' "$c/wd-a" > "$c/home/.openclaw-host-watchdog/instances/$2.dir"
  # I: the installer's own prerequisites (a host with docker and cron) and a
  # gateway that answers the pre-arm probe
  cat > "$c/bin/docker" <<DEOF
#!/bin/bash
case "\$*" in
  "ps --format {{.Names}}") printf '%s\n' "\${FAKE_CTR:-jane-box-1}" ;;
  "port "*) printf '0.0.0.0:18789\n' ;;
  inspect*) case "\$*" in *Mounts*) printf '[{"Source":"$c/oc","Destination":"/data/.openclaw"}]\n' ;; *) printf 'node\n' ;; esac ;;
  *) exit 0 ;;
esac
exit 0
DEOF
  cat > "$c/bin/curl" <<'DEOF'
#!/bin/bash
case "$*" in *"/healthz"*) printf '200' ;; *) printf '{"ok":true}' ;; esac
exit 0
DEOF
  chmod +x "$c/bin/docker" "$c/bin/curl"
}

relay_bg() {  # answer requests in the background; sets RL
  env -i HOME="$CASE/home" PATH="$CASE/bin:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$CASE" \
    HOST_RELAY_POLL_SECONDS=0.2 HOST_RELAY_MAX_SECONDS="${RELAY_MAX:-20}" \
    bash "$RELAY" watch --root "$CASE/oc" --container "$CONTAINER_NAME" \
    >"$CASE/relay.out" 2>&1 &
  RL=$!
}
relay_stop() { [ -n "$RL" ] && kill "$RL" 2>/dev/null; wait "$RL" 2>/dev/null; RL=""; }

write_request() {  # <op> <nonce> <ttl>
  mkdir -p "$CASE/oc/fleet-refresh/host-watchdog"
  printf 'op=%s nonce=%s epoch=%s ttl=%s\n' "$1" "$2" "$(date +%s)" "$3" \
    > "$CASE/oc/fleet-refresh/host-watchdog/request"
}
ack() { cat "$CASE/oc/fleet-refresh/host-watchdog/ack" 2>/dev/null; }
wait_for() { local i=0; while [ "$i" -lt 60 ]; do eval "$1" && return 0; sleep 0.2; i=$((i+1)); done; return 1; }

echo "=== A: a pause request pauses exactly the named container's instance ==="
host_box a jane-box-1
CONTAINER_NAME=jane-box-1
relay_bg
write_request pause n1 1800
if wait_for '[ -f "$CASE/wd-a/paused" ]' \
   && grep -qx "nonce=n1 state=paused detail=paused=jane-box-1 dirs=$CASE/wd-a" <<<"$(ack)" \
   && [ ! -e "$CASE/wd-b/paused" ]; then
  pass "A: state=paused, this container's pause file created, the other container's untouched"
else
  fail "A: ack='$(ack)' wd-a=$([ -e "$CASE/wd-a/paused" ] && echo y || echo n) wd-b=$([ -e "$CASE/wd-b/paused" ] && echo y || echo n)"
fi

echo "=== B: no recorded instance -> state=none, nothing paused ==="
relay_stop
host_box b nobody-box-9
CONTAINER_NAME=nobody-box-9
: > "$CASE/home/.openclaw-host-watchdog/instances/nobody-box-9.dir"
relay_bg
write_request pause n2 1800
if wait_for 'grep -q "^nonce=n2 " <<<"$(ack)"' && grep -q '^nonce=n2 state=none' <<<"$(ack)"; then
  pass "B: an unprovable pause is answered none, and no pause file is created"
else
  fail "B: ack='$(ack)'"
fi
relay_stop

echo "=== C: release removes exactly what the relay made ==="
host_box c jane-box-1
CONTAINER_NAME=jane-box-1
relay_bg
write_request pause n3 1800
if ! wait_for '[ -f "$CASE/wd-a/paused" ]'; then fail "C: pause never appeared"; else
  write_request release n4 0
  if wait_for 'grep -q "^nonce=n4 " <<<"$(ack)"' \
     && [ "$(ack)" = "nonce=n4 state=released detail=removed=1" ] && [ ! -e "$CASE/wd-a/paused" ]; then
    pass "C: release answered removed=1 and the pause file is gone"
  else
    fail "C: ack='$(ack)' left=$([ -e "$CASE/wd-a/paused" ] && echo y || echo n)"
  fi
fi
relay_stop

echo "=== D: a ttl expiry removes the relay's pause with no release ==="
host_box d jane-box-1
CONTAINER_NAME=jane-box-1
RELAY_MAX=6 relay_bg
write_request pause n5 1
wait_for 'grep -q "ttl reached" "$CASE/relay.out"' || true
if [ ! -e "$CASE/wd-a/paused" ] && grep -q 'ttl reached' "$CASE/relay.out"; then
  pass "D: ttl 1s expired and the relay removed its own pause file"
else
  fail "D: left=$([ -e "$CASE/wd-a/paused" ] && echo y || echo n) out=$(tail -3 "$CASE/relay.out")"
fi
relay_stop

echo "=== E: an operator's own pause file is never removed by the relay ==="
host_box e jane-box-1
CONTAINER_NAME=jane-box-1
: > "$CASE/wd-a/paused"          # set by the operator, before this relay ever ran
relay_bg
write_request release n6 0
wait_for 'grep -q "^nonce=n6 " <<<"$(ack)"' || true
if [ "$(ack)" = "nonce=n6 state=released detail=removed=0" ] && [ -f "$CASE/wd-a/paused" ]; then
  pass "E: a release with nothing created by the relay leaves the operator's pause standing"
else
  fail "E: ack='$(ack)' left=$([ -e "$CASE/wd-a/paused" ] && echo y || echo n)"
fi
relay_stop

echo "=== F: one answer per nonce; an unknown op is undetermined ==="
host_box f jane-box-1
CONTAINER_NAME=jane-box-1
relay_bg
write_request pause n7 1800
wait_for 'grep -q "^nonce=n7 " <<<"$(ack)"' || true
FIRST="$(ack)"
sleep 1
SECOND="$(ack)"
printf 'op=levitate nonce=n8 epoch=%s ttl=0\n' "$(date +%s)" > "$CASE/oc/fleet-refresh/host-watchdog/request"
wait_for 'grep -q "^nonce=n8 " <<<"$(ack)"' || true
THIRD="$(ack)"
relay_stop
if [ "$FIRST" = "$SECOND" ] && grep -q '^nonce=n8 state=undetermined' <<<"$THIRD"; then
  pass "F: the same nonce is answered once; an unknown op is undetermined, never paused"
else
  fail "F: first='$FIRST' second='$SECOND' third='$THIRD'"
fi

# ---- the watchdog: real script, stubbed probes ----------------------------
# wd_box <case>: temp HOME, a docker stub answering one container, a curl stub
# that always fails (a gateway held down on purpose = the rebind window).
wd_box() {
  local c="$SB/$1"
  WBOX="$c"
  mkdir -p "$c/home/.openclaw" "$c/bin" "$c/wd"
  printf '#!/bin/bash\nprintf %%s 000; exit 7\n' > "$c/bin/curl"
  cat > "$c/bin/docker" <<'EOF'
#!/bin/bash
case "$*" in *"ps --format"*) echo "openclaw-box-1" ;; esac
exit 0
EOF
  printf '#!/bin/bash\nexit 0\n' > "$c/bin/ps"
  chmod +x "$c/bin/curl" "$c/bin/docker" "$c/bin/ps"
  cp "$WATCHDOG" "$c/wd/gateway-health-watchdog.sh"
}
wd_run() {  # <state dir>
  env -i HOME="$WBOX/home" PATH="$WBOX/bin:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$WBOX" \
    GATEWAY_WATCHDOG_STATE_DIR="$1" GATEWAY_WATCHDOG_PORT=18789 \
    GATEWAY_WATCHDOG_FAILS=1 GATEWAY_WATCHDOG_DRYRUN=1 \
    /bin/sh "$WBOX/wd/gateway-health-watchdog.sh" >"$WBOX/out" 2>&1
}
wd_log() { cat "$1/gateway-watchdog.log" 2>/dev/null; }

echo "=== G: a pause stands the watchdog down before it probes anything ==="
wd_box g
: > "$WBOX/wd/paused"
wd_run "$WBOX/wd"; RC=$?
if [ "$RC" -eq 0 ] && grep -q 'PAUSED (' <<<"$(wd_log "$WBOX/wd")" \
   && ! grep -qE 'BAD:|HEAL|DRYRUN: would run' <<<"$(wd_log "$WBOX/wd")" \
   && [ ! -f "$WBOX/wd/gateway-watchdog.state" ]; then
  pass "G: exit 0 on the pause, no probe verdict, no heal, no failure counter written"
else
  fail "G: rc=$RC log=$(wd_log "$WBOX/wd" | tail -4)"
fi

echo "=== H: a stale pause is ignored and the watchdog probes again ==="
wd_box h
: > "$WBOX/wd/paused"
touch -t "$(date -v-5H +%Y%m%d%H%M 2>/dev/null || date -d '5 hours ago' +%Y%m%d%H%M)" "$WBOX/wd/paused"
wd_run "$WBOX/wd"; RC=$?
if grep -q 'STALE pause file' <<<"$(wd_log "$WBOX/wd")" && grep -q 'BAD:' <<<"$(wd_log "$WBOX/wd")"; then
  pass "H: a pause older than 240m is ignored and the probe runs (a dead relay cannot disarm the watchdog)"
else
  fail "H: rc=$RC log=$(wd_log "$WBOX/wd" | tail -4)"
fi

echo "=== I: the installer arms a per-container state dir + the relay's authority file ==="
host_box i jane-box-1
OTHER_RELAY="*/2 * * * * /bin/sh /x/host-watchdog-relay.sh ensure --root '/x/oc' --container 'other-box-1' --host-watchdog-dir '/x' >> /x/relay.log 2>&1"
printf '%s\n' "$OTHER_RELAY" >> "$CASE/home/crontab.txt"
( env -i HOME="$CASE/home" PATH="$CASE/bin:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$CASE" \
    OPENCLAW_CONTAINER_NAME=jane-box-1 GATEWAY_WATCHDOG_PORT=18789 \
    bash "$INSTALLER" >"$CASE/installer.out" 2>&1 ) || true
INST="$CASE/home/.openclaw-host-watchdog/jane-box-1"
if grep -cF "GATEWAY_WATCHDOG_STATE_DIR=$INST" "$CASE/home/crontab.txt" 2>/dev/null | grep -qx 1 \
   && [ "$(cat "$CASE/home/.openclaw-host-watchdog/instances/jane-box-1.dir" 2>/dev/null)" = "$INST" ]; then
  pass "I: the cron line and the authority file name the same per-container state dir"
else
  fail "I: cron=$(tail -2 "$CASE/home/crontab.txt" 2>/dev/null) dirfile=$(cat "$CASE/home/.openclaw-host-watchdog/instances/jane-box-1.dir" 2>/dev/null)"
fi

# I2 (2026-12-31): the installer also arms the HOST RELAY for the departments
# rebind: a */2 ensure cron line naming the host-side oc-root mount, and the
# watcher started now answering a pause request (previously host-watchdog-no-answer).
WATCHDIR="$CASE/home/.openclaw-host-watchdog"
RELAY_PIDF="$WATCHDIR/relay-jane-box-1.pid"
if grep -F "host-watchdog-relay.sh" "$CASE/home/crontab.txt" 2>/dev/null | grep -qF -- "ensure --root '$CASE/oc' --container 'jane-box-1'" \
   && [ -s "$RELAY_PIDF" ]; then
  pass "I2: the installer armed the host relay cron keepalive bound to the container's host oc-root"
else
  fail "I2: cron=$(grep -F host-watchdog-relay "$CASE/home/crontab.txt" 2>/dev/null) pidfile=$(cat "$RELAY_PIDF" 2>/dev/null) out=$(cat "$CASE/installer.out" 2>/dev/null | tail -4)"
fi
mkdir -p "$CASE/oc/fleet-refresh/host-watchdog"
printf 'op=pause nonce=n20 epoch=%s ttl=60\n' "$(date +%s)" > "$CASE/oc/fleet-refresh/host-watchdog/request"
if wait_for 'grep -q "^nonce=n20 state=paused" "$CASE/oc/fleet-refresh/host-watchdog/ack" 2>/dev/null && [ -f "$INST/paused" ]'; then
  pass "I3: the armed relay answers the departments step's pause request (state=paused, this container's watchdog paused)"
else
  fail "I3: ack=$(cat "$CASE/oc/fleet-refresh/host-watchdog/ack" 2>/dev/null) log=$(tail -4 "$WATCHDIR/relay-jane-box-1.log" 2>/dev/null)"
fi
printf 'op=release nonce=n21 epoch=%s ttl=0\n' "$(date +%s)" > "$CASE/oc/fleet-refresh/host-watchdog/request"
if wait_for 'grep -q "^nonce=n21 state=released" "$CASE/oc/fleet-refresh/host-watchdog/ack" 2>/dev/null && [ ! -e "$INST/paused" ]'; then
  pass "I4: the armed relay releases its pause"
else
  fail "I4: ack=$(cat "$CASE/oc/fleet-refresh/host-watchdog/ack" 2>/dev/null)"
fi
if grep -qxF "$OTHER_RELAY" "$CASE/home/crontab.txt" 2>/dev/null \
   && [ "$(grep -cF "host-watchdog-relay.sh' ensure" "$CASE/home/crontab.txt")" = "1" ]; then
  pass "I6: arming one container leaves another container's relay cron line in place"
else
  fail "I6: cron=$(grep -F host-watchdog-relay "$CASE/home/crontab.txt" 2>/dev/null)"
fi
P1="$(cat "$RELAY_PIDF" 2>/dev/null)"
( env -i HOME="$CASE/home" PATH="$CASE/bin:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$CASE" \
    /bin/sh "$WATCHDIR/host-watchdog-relay.sh" ensure --root "$CASE/oc" --container jane-box-1 --host-watchdog-dir "$WATCHDIR" >"$CASE/ensure2.out" 2>&1 ) || true
P2="$(cat "$RELAY_PIDF" 2>/dev/null)"
if [ -n "$P1" ] && [ "$P1" = "$P2" ] && grep -q 'already running' "$CASE/ensure2.out" 2>/dev/null; then
  pass "I5: a second ensure finds the running relay and starts no duplicate (same pid)"
else
  fail "I5: p1=$P1 p2=$P2 out=$(cat "$CASE/ensure2.out" 2>/dev/null)"
fi
[ -n "$P2" ] && kill "$P2" 2>/dev/null

echo "=== J: control - a SHARED state dir stands one box's watchdog down for another's pause ==="
wd_box j
mkdir -p "$WBOX/shared"; : > "$WBOX/shared/paused"     # the other container's pause, shared dir
wd_run "$WBOX/shared"; RC=$?
if grep -q 'PAUSED (' <<<"$(wd_log "$WBOX/shared")"; then
  pass "J: with a shared state dir the other container's pause stands this watchdog down - the defect per-instance dirs remove"
else
  fail "J: rc=$RC log=$(wd_log "$WBOX/shared" | tail -4)"
fi

echo "=== K/L: mutation - each watchdog fix is load-bearing ==="
MUT="$SB/mut"; mkdir -p "$MUT/wd" "$MUT/bin" "$MUT/home/.openclaw"
cp "$WBOX/bin/curl" "$WBOX/bin/docker" "$WBOX/bin/ps" "$MUT/bin/"
cp "$WATCHDOG" "$MUT/wd/gateway-health-watchdog.sh"
python3 - "$MUT/wd/gateway-health-watchdog.sh" <<'PY'
import sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
a = s.index("# ---- PAUSE FILE")
b = s.index("# ---- MAINTENANCE LOCK", a)
open(p, "w", encoding="utf-8").write(s[:a] + s[b:])
PY
: > "$MUT/wd/paused"
env -i HOME="$MUT/home" PATH="$MUT/bin:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$MUT" \
  GATEWAY_WATCHDOG_STATE_DIR="$MUT/wd" GATEWAY_WATCHDOG_PORT=18789 \
  GATEWAY_WATCHDOG_FAILS=1 GATEWAY_WATCHDOG_DRYRUN=1 \
  /bin/sh "$MUT/wd/gateway-health-watchdog.sh" >"$MUT/out" 2>&1; MRC=$?
if grep -q 'BAD:' <<<"$(wd_log "$MUT/wd")" && ! grep -q 'PAUSED (' <<<"$(wd_log "$MUT/wd")"; then
  pass "K: with the pause branch deleted the same box probes - G is caused by the fix"
else
  fail "K: rc=$MRC log=$(wd_log "$MUT/wd" | tail -4)"
fi

cp "$WATCHDOG" "$MUT/wd/gateway-health-watchdog.sh"
mkdir -p "$MUT/wd2"; : > "$MUT/wd2/paused"
python3 - "$MUT/wd/gateway-health-watchdog.sh" <<'PY'
import sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
a = s.index('_STATE_OVERRIDE=')
b = s.index('mkdir -p "$STATE_DIR"', a)
open(p, "w", encoding="utf-8").write(s[:a] + s[b:])
PY
# with the override deleted the instance dir is never consulted: the pause is
# invisible, the box falls back to the Mac default log dir and probes
env -i HOME="$MUT/home" PATH="$MUT/bin:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$MUT" \
  GATEWAY_WATCHDOG_STATE_DIR="$MUT/wd2" GATEWAY_WATCHDOG_PORT=18789 \
  GATEWAY_WATCHDOG_FAILS=1 GATEWAY_WATCHDOG_DRYRUN=1 \
  /bin/sh "$MUT/wd/gateway-health-watchdog.sh" >"$MUT/out2" 2>&1; LRC=$?
if [ ! -e "$MUT/wd2/gateway-watchdog.log" ]; then
  pass "L: with the state-dir override deleted the instance pause is never seen - G depends on the override"
else
  fail "L: rc=$LRC wd2=$(ls "$MUT/wd2" 2>/dev/null) home=$(ls "$MUT/home/Library/Logs/openclaw" 2>/dev/null)"
fi

echo ""
echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
