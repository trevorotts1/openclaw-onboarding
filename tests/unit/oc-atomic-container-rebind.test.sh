#!/usr/bin/env bash
# oc-atomic-container-rebind.test.sh
#
# RUNTIME proof of scripts/oc-atomic-upgrade.sh v1.7.0 `--rebind-workspaces` INSIDE a Docker/VPS container.
# Every case RUNS the real script against a fake container: a fake /proc tree (OC_ATOMIC_PROC_ROOT) whose
# entries are keyed by REAL processes started here (the image wrapper is a `sleep`, the gateway is a small
# HTTP server answering /healthz), a /.dockerenv marker (OC_ATOMIC_CONTAINER_ROOT), a stub `openclaw` whose
# doctor moves the workspace records the way OpenClaw 2026.12.x does and records what it saw, and a fake
# host relay that answers the host-watchdog request. Assertions are on observed side effects only.
#
#   A  ASSERTION  wrapper-spawned gateway, relay pauses: doctor --force ran ONCE with the gateway DOWN and the
#                 watchdog PAUSED, 0 repointed after, the gateway answers again, started with the wrapper's
#                 environment, working directory and output, the pause removed, no secret printed, rc 0
#   B  REFUSAL    no host relay answers: rc 78, the gateway never touched, doctor never ran
#   C  MUTATION   the same box as B with OC_ATOMIC_HOST_WATCHDOG=operator-paused: it proceeds (rc 0) - so B's
#                 refusal is caused by the unanswered handshake, nothing else
#   D  REFUSAL    the relay answers "undetermined": rc 78, gateway untouched, nothing paused
#   E  REFUSAL    the gateway is the container's main process (no wrapper): rc 78 before any request is written
#   F  ROLLBACK   doctor fails: config restored byte for byte, gateway started again and answering, pause
#                 released, rc 78 result=rolled-back
#   G  NO FALSE   doctor exits 0 but rebinds nothing: never success (rc 71, gateway serving, pause released)
#      SUCCESS
#   H  NOTHING    nothing repointed: rc 0 result=nothing-to-do, nothing stopped, no request written
#   I  SAFETY     no case ever called launchctl, osascript or open (the real Mac's gateway and app)
#
# OC_CTR_TEST_EXTERNAL_RELAY=<cmd>: case A only, with a REAL host relay instead of the fake one. <cmd> is
# called as `<cmd> start <container home> <host dir>` and `<cmd> stop`; the operator's relay test
# (~/.claude/tools/test_bfr_wd_relay.sh) uses it to prove both halves of the handshake together.
#
# Written for bash 3.2 (stock macOS) and 5.x.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ATOMIC="$REPO_ROOT/scripts/oc-atomic-upgrade.sh"
MIGRATOR="$REPO_ROOT/scripts/oc-schema-migrate.py"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

EXTERNAL_RELAY="${OC_CTR_TEST_EXTERNAL_RELAY:-}"
echo "=== oc-atomic-upgrade v1.7.0: --rebind-workspaces inside a container ==="
echo "    interpreter: bash ${BASH_VERSION:-unknown}"
[ -f "$ATOMIC" ] && [ -f "$MIGRATOR" ] || { echo "FATAL: script under test missing"; exit 1; }

SB="$(mktemp -d "${TMPDIR:-/tmp}/oc-ctr-rebind.XXXXXX")" && SB="$(cd "$SB" && pwd -P)"   # one spelling of the path
PIDS="$SB/pids"; : > "$PIDS"
cleanup() {
  local p
  for p in $(cat "$PIDS" 2>/dev/null) $(cat "$SB"/case*/gw.pid 2>/dev/null) $(cat "$SB"/case*/relay.pid 2>/dev/null); do
    kill -KILL "$p" 2>/dev/null
  done
  rm -rf "$SB"
}
trap cleanup EXIT

sha() { python3 -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; }
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }

# A detached process (re-parented away from this shell, so no zombie lingers). Prints its pid.
spawn() {  # <pidfile> <cmd...>
  local pf="$1"; shift
  ( "$@" >/dev/null 2>&1 </dev/null & echo $! > "$pf" )
  cat "$pf"
}

# fake /proc/<pid>: cmdline (NUL separated), stat (ppid, start time), optional environ, cwd and fd/1, fd/2.
proc_entry() {  # <proc> <pid> <ppid> <start> <comm> <args...>
  local proc="$1" pid="$2" ppid="$3" start="$4" comm="$5"; shift 5
  mkdir -p "$proc/$pid/fd"
  printf '%s\0' "$@" > "$proc/$pid/cmdline"
  echo "$pid ($comm) S $ppid 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 $start 1 1" > "$proc/$pid/stat"
}

GW_PY='import http.server,sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path.startswith("/healthz") else 404); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self,*a): pass
http.server.HTTPServer(("127.0.0.1",int(sys.argv[1])),H).serve_forever()'

# box <case> [main]: a container with departments alpha+beta moved under group-a (links left), gamma untouched.
box() {
  local c="$SB/$1" mode="${2:-wrapper}"
  CASE="$c"; mkdir -p "$c"
  HOMED="$c/home"; OC="$HOMED/.openclaw"; PROC="$c/proc"; BIN="$c/bin"; ST="$c/state"; HOSTD="$c/host"
  mkdir -p "$OC/state" "$OC/workspace/departments" "$PROC" "$BIN" "$ST" "$HOSTD" "$c/croot" "$c/hostinger"
  : > "$c/croot/.dockerenv"
  PORT="$(free_port)"
  python3 - "$OC/openclaw.json" "$PORT" <<'PY'
import json, sys
json.dump({"gateway": {"port": int(sys.argv[2])}, "agents": {"defaults": {"model": {"primary": "p/keep-me", "fallbacks": []}, "models": {"p/keep-me": {}}}},
           "channels": {"telegram": {"enabled": True}}}, open(sys.argv[1], "w"), indent=2)
PY
  python3 - "$OC/state/openclaw.sqlite" "$OC/workspace/departments" <<'PY'
import hashlib, os, sqlite3, sys
db, d = sys.argv[1], sys.argv[2]
for n in ("group-a/alpha", "group-a/beta", "gamma"):
    os.makedirs(os.path.join(d, n))
os.symlink("group-a/alpha", os.path.join(d, "alpha")); os.symlink("group-a/beta", os.path.join(d, "beta"))
c = sqlite3.connect(db)
c.execute("create table workspace_path_aliases (alias_key text primary key, alias_path text not null, workspace_key text not null, workspace_path text not null, updated_at_ms integer not null)")
c.execute("create table workspace_setup_state (workspace_key text primary key, workspace_path text, version integer)")
rd = os.path.realpath(d)
for n in ("alpha", "beta", "gamma"):
    p = os.path.join(rd, n); k = hashlib.sha256(p.encode()).hexdigest()
    c.execute("insert into workspace_path_aliases values (?,?,?,?,0)", (k, p, k, p)); c.execute("insert into workspace_setup_state values (?,?,1)", (k, p))
c.commit()
PY
  cat > "$c/ws_rebind.py" <<'PY'
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
for a, w in c.execute("select alias_path, workspace_path from workspace_path_aliases").fetchall():
    t = os.path.realpath(a)
    if os.path.exists(a) and t != w:
        c.execute("update workspace_path_aliases set workspace_path=? where alias_path=?", (t, a))
        c.execute("update workspace_setup_state set workspace_path=? where workspace_path=?", (t, w))
        print("Rebound workspace state for %s to %s. Workspace files were not changed." % (a, t))
c.commit()
PY
  printf '%s' "$GW_PY" > "$c/gw.py"
  # the image wrapper's own spawn line (shape of hvps-openclaw /hostinger/server.mjs), port variable included
  printf 'var h=%s,U="/skeleton";function we(){S=ro("openclaw",["gateway","run","--port",h.toString(),"--bind","loopback"],{stdio:"inherit",env:{...process.env}})}\n' "$PORT" > "$c/hostinger/server.mjs"
  # stubs. openclaw: doctor records what it saw; `gateway run` becomes the HTTP gateway and records env/cwd.
  cat > "$BIN/openclaw" <<EOF
#!/bin/bash
ST="$ST"; OC="$OC"; C="$c"
echo "openclaw \$*" >> "\$ST/calls"
case "\$1" in
  --version) echo "OpenClaw 2026.11.3"; exit 0 ;;
  doctor)
    up=no; [ "\$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:$PORT/healthz)" = "200" ] && up=yes
    echo "args=\$* gateway_up=\$up paused=\$([ -n "\$(find "$HOSTD" -name paused 2>/dev/null)" ] && echo yes || echo no)" >> "\$ST/doctor"
    M="\$(cat "\$ST/doctor_mode" 2>/dev/null || echo ok)"
    case "\$M" in
      fail) python3 -c 'import json,sys;p=sys.argv[1];c=json.load(open(p));c["doctorWasHere"]=True;json.dump(c,open(p,"w"))' "\$OC/openclaw.json"
            echo "Failing check workspace-state (step-threw): boom"; exit 1 ;;
      noop) echo "Doctor complete."; exit 0 ;;
      *) python3 "\$C/ws_rebind.py" "\$OC/state/openclaw.sqlite"; echo "Doctor complete."; exit 0 ;;
    esac ;;
  config) exit 0 ;;
  gateway)
    echo "cwd=\$(pwd) secret_env=\$([ -n "\${FAKE_SECRET:-}" ] && echo present || echo absent) args=\$*" >> "\$ST/gateway_runs"
    echo "gateway starting (stdout)"
    exec python3 "\$C/gw.py" "\$4" ;;
esac
exit 0
EOF
  cat > "$BIN/node" <<'EOF'
#!/bin/bash
echo "FTS_REPAIR_SUMMARY checked=0 rebuilt=0 fail=0"; exit 0
EOF
  for t in launchctl osascript open; do printf '#!/bin/bash\necho "%s $*" >> "%s/forbidden"\nexit 1\n' "$t" "$ST" > "$BIN/$t"; done
  chmod +x "$BIN"/*
  # processes: pid 1 (an init), the wrapper (real sleep), the gateway (real HTTP server)
  proc_entry "$PROC" 1 0 1 docker-init /sbin/docker-init -- /entrypoint.sh
  W="$(spawn "$c/wrapper.pid" sleep 900)"; echo "$W" >> "$PIDS"
  G="$(spawn "$c/gw.pid" python3 "$c/gw.py" "$PORT")"
  if [ "$mode" = "main" ]; then
    proc_entry "$PROC" "$G" 1 4242 openclaw-gatewa openclaw-gateway
  else
    proc_entry "$PROC" "$W" 1 100 node node server.mjs
    ln -s "$c/hostinger" "$PROC/$W/cwd"
    printf 'PATH=%s\0HOME=%s\0FAKE_SECRET=s3cr3t-VALUE-never-printed\0' "$BIN:/usr/bin:/bin:/usr/sbin:/sbin" "$HOMED" > "$PROC/$W/environ"
    : > "$c/wrapper.out"; : > "$c/wrapper.err"
    ln -s "$c/wrapper.out" "$PROC/$W/fd/1"; ln -s "$c/wrapper.err" "$PROC/$W/fd/2"
    proc_entry "$PROC" "$G" "$W" 4242 openclaw-gatewa openclaw-gateway
  fi
  python3 - "$PORT" <<'PY'
import sys, time, urllib.request
for _ in range(100):
    try:
        urllib.request.urlopen("http://127.0.0.1:%s/healthz" % sys.argv[1], timeout=1); break
    except Exception:
        time.sleep(0.1)
PY
}

# fake host relay: <mode> paused|none|undetermined. Answers the request the way bfr-roll.py's relay does.
relay() {
  local mode="$1" hd="$OC/fleet-refresh/host-watchdog"
  cat > "$CASE/relay.sh" <<EOF
#!/bin/bash
HD="$hd"; HOSTD="$HOSTD"; MODE="$mode"; last=""
while :; do
  r="\$(cat "\$HD/request" 2>/dev/null)"
  n="\$(printf '%s' "\$r" | sed -n 's/.*nonce=\([^ ]*\).*/\1/p')"; op="\$(printf '%s' "\$r" | sed -n 's/^op=\([^ ]*\).*/\1/p')"
  if [ -n "\$n" ] && [ "\$op:\$n" != "\$last" ]; then
    last="\$op:\$n"
    if [ "\$op" = pause ]; then
      case "\$MODE" in
        paused) : > "\$HOSTD/paused"; printf 'nonce=%s state=paused detail=paused=1 /var/lib/openclaw-gw-watchdog-x/paused\n' "\$n" > "\$HD/ack" ;;
        none) printf 'nonce=%s state=none detail=no watchdog line covers this container (sources: /etc/cron.d, root crontab)\n' "\$n" > "\$HD/ack" ;;
        *) printf 'nonce=%s state=undetermined detail=watchdog regex unreadable\n' "\$n" > "\$HD/ack" ;;
      esac
      echo "pause \$n" >> "\$HOSTD/relay.log"
    elif [ "\$op" = release ]; then
      rm -f "\$HOSTD/paused"; printf 'nonce=%s state=released detail=removed=1\n' "\$n" > "\$HD/ack"; echo "release \$n" >> "\$HOSTD/relay.log"
    fi
  fi
  sleep 0.2
done
EOF
  spawn "$CASE/relay.pid" bash "$CASE/relay.sh" >/dev/null
}

run_ctr() {  # extra env as args (KEY=VAL ...)
  env -i HOME="$HOMED" PATH="$BIN:/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$CASE" \
    OPENCLAW_UPDATE_LEASE="$CASE/lease" OC_ATOMIC_PROC_ROOT="$PROC" OC_ATOMIC_CONTAINER_ROOT="$CASE/croot" \
    OC_ATOMIC_STABILITY_SECONDS=2 OC_ATOMIC_BOOTOUT_TIMEOUT=10 OC_ATOMIC_CONTAINER_HEALTH_TIMEOUT=20 \
    OC_ATOMIC_WATCHDOG_ACK_SECONDS=4 "$@" bash "$ATOMIC" --rebind-workspaces 2>&1
}
ws_left() { python3 "$MIGRATOR" workspace-moves "$OC/state/openclaw.sqlite" | tail -1; }
gw_up() { [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://127.0.0.1:$PORT/healthz")" = "200" ]; }
alive() { kill -0 "$1" 2>/dev/null; }
newgw_pid() { sed -n 's/.*(pid \([0-9]*\), the wrapper.s environment.*/\1/p' <<<"$1" | tail -1; }
track_new() { local p; p="$(newgw_pid "$1")"; [ -n "$p" ] && echo "$p" >> "$PIDS"; }

echo "--- A: wrapper-spawned gateway, the host relay pauses the watchdog ---"
box caseA
if [ -n "$EXTERNAL_RELAY" ]; then "$EXTERNAL_RELAY" start "$HOMED" "$HOSTD"; else relay paused; fi
OUT="$(run_ctr)"; RC=$?; track_new "$OUT"
if [ "$RC" -eq 0 ] && [ "$(tail -1 <<<"$OUT")" = "WORKSPACE_REBIND repointed=0 result=rebound" ] \
   && [ "$(ws_left)" = "WORKSPACE_MOVES repointed=0 ready=0 blocked=0" ] \
   && [ "$(grep -c . "$ST/doctor")" = "1" ] && grep -q 'args=doctor --fix --non-interactive --force gateway_up=no paused=yes' "$ST/doctor"; then
  pass "A1: rc 0, doctor --force ran ONCE with the gateway down and the host watchdog paused, 0 workspaces left repointed"
else
  fail "A1: rc=$RC left=$(ws_left) doctor=$(cat "$ST/doctor" 2>/dev/null). Output: $OUT"
fi
NEWP="$(newgw_pid "$OUT")"
if gw_up && ! alive "$(cat "$CASE/gw.pid")" && [ -n "$NEWP" ] && alive "$NEWP" \
   && grep -q "cwd=$CASE/hostinger secret_env=present args=gateway run --port $PORT --bind loopback" "$ST/gateway_runs" \
   && grep -q 'gateway starting (stdout)' "$CASE/wrapper.out"; then
  pass "A2: the old gateway is gone; the new one answers /healthz and was started with the wrapper's command, environment, working directory and output"
else
  fail "A2: up=$(gw_up && echo y || echo n) runs=$(cat "$ST/gateway_runs" 2>/dev/null) out=$(cat "$CASE/wrapper.out")"
fi
if [ -z "$(find "$HOSTD" -name paused 2>/dev/null)" ] && { [ -n "$EXTERNAL_RELAY" ] || grep -q '^release ' "$HOSTD/relay.log"; } \
   && grep -q 'host watchdog: un-paused by the host relay' <<<"$OUT" \
   && [ ! -e "$OC/.openclaw-maintenance-lock" ] && [ -z "$(ls "$OC"/openclaw.json.bak-pre-atomic-rebind-* 2>/dev/null)" ] \
   && ! grep -q 's3cr3t-VALUE' <<<"$OUT" && grep -q '"primary": "p/keep-me"' "$OC/openclaw.json"; then
  pass "A3: pause released, lock released, config backup deleted, model untouched, the wrapper's secret never printed"
else
  fail "A3: paused=$([ -e "$HOSTD/paused" ] && echo y || echo n) relay=$(cat "$HOSTD/relay.log" 2>/dev/null). Output: $OUT"
fi
kill "$(cat "$CASE/relay.pid" 2>/dev/null)" 2>/dev/null
if [ -n "$EXTERNAL_RELAY" ]; then
  "$EXTERNAL_RELAY" stop
  echo ""; echo "=== $PASS passed, $FAIL failed (case A with the external relay) ==="
  [ "$FAIL" -eq 0 ]; exit $?
fi

echo "--- B: no host relay answers ---"
box caseB
OUT="$(run_ctr)"; RC=$?
if [ "$RC" -eq 78 ] && alive "$(cat "$CASE/gw.pid")" && gw_up && [ ! -s "$ST/doctor" ] \
   && grep -q 'result=refused reason=host-watchdog-no-answer' <<<"$OUT" && [ "$(ws_left)" = "WORKSPACE_MOVES repointed=2 ready=2 blocked=0" ]; then
  pass "B: no relay answer = rc 78, the gateway (same pid) never touched, doctor never ran, still repointed=2"
else
  fail "B: rc=$RC. Output: $OUT"
fi

echo "--- C: MUTATION - the same box with OC_ATOMIC_HOST_WATCHDOG=operator-paused ---"
OUT="$(run_ctr OC_ATOMIC_HOST_WATCHDOG=operator-paused)"; RC=$?; track_new "$OUT"
if [ "$RC" -eq 0 ] && [ "$(ws_left)" = "WORKSPACE_MOVES repointed=0 ready=0 blocked=0" ] && gw_up && grep -q 'operator-paused' <<<"$OUT"; then
  pass "C: with only the operator's statement added the same box rebinds (rc 0) - B's refusal was the unanswered handshake"
else
  fail "C: rc=$RC. Output: $OUT"
fi

echo "--- D: the relay answers undetermined ---"
box caseD; relay undetermined
OUT="$(run_ctr)"; RC=$?
if [ "$RC" -eq 78 ] && alive "$(cat "$CASE/gw.pid")" && [ ! -s "$ST/doctor" ] && [ ! -e "$HOSTD/paused" ] \
   && grep -q 'reason=host-watchdog-undetermined' <<<"$OUT" && grep -q 'watchdog regex unreadable' <<<"$OUT"; then
  pass "D: 'undetermined' = rc 78 with the relay's reason, gateway untouched, nothing paused"
else
  fail "D: rc=$RC. Output: $OUT"
fi
kill "$(cat "$CASE/relay.pid")" 2>/dev/null

echo "--- E: the gateway is the container's main process ---"
box caseE main; relay paused
OUT="$(run_ctr)"; RC=$?
if [ "$RC" -eq 78 ] && alive "$(cat "$CASE/gw.pid")" && [ ! -e "$OC/fleet-refresh/host-watchdog/request" ] && [ ! -s "$ST/doctor" ] \
   && grep -q "is this container's main process: stopping it stops the container" <<<"$OUT" && grep -q 'reason=gateway-supervisor' <<<"$OUT"; then
  pass "E: a gateway under the container's init = rc 78, nothing asked of the host, nothing stopped"
else
  fail "E: rc=$RC. Output: $OUT"
fi
kill "$(cat "$CASE/relay.pid")" 2>/dev/null

echo "--- F: doctor fails ---"
box caseF; relay paused; echo fail > "$ST/doctor_mode"; SHA0="$(sha "$OC/openclaw.json")"
OUT="$(run_ctr)"; RC=$?; track_new "$OUT"
if [ "$RC" -eq 78 ] && grep -q 'result=rolled-back' <<<"$OUT" && [ "$(sha "$OC/openclaw.json")" = "$SHA0" ] \
   && gw_up && [ ! -e "$HOSTD/paused" ] && grep -q '^release ' "$HOSTD/relay.log"; then
  pass "F: doctor failure = config restored byte for byte, gateway started again and answering, pause released, rc 78"
else
  fail "F: rc=$RC up=$(gw_up && echo y || echo n). Output: $OUT"
fi
kill "$(cat "$CASE/relay.pid")" 2>/dev/null

echo "--- G: doctor exits 0 but rebinds nothing ---"
box caseG; relay paused; echo noop > "$ST/doctor_mode"
OUT="$(run_ctr)"; RC=$?; track_new "$OUT"
if [ "$RC" -eq 71 ] && ! grep -q 'result=rebound' <<<"$OUT" && grep -q 'result=stuck' <<<"$OUT" && gw_up && [ ! -e "$HOSTD/paused" ] \
   && [ "$(ws_left)" = "WORKSPACE_MOVES repointed=2 ready=2 blocked=0" ]; then
  pass "G: doctor exit 0 without a rebind is never success (rc 71, gateway serving, pause released, still repointed=2)"
else
  fail "G: rc=$RC. Output: $OUT"
fi
kill "$(cat "$CASE/relay.pid")" 2>/dev/null

echo "--- H: nothing repointed ---"
box caseH; python3 "$CASE/ws_rebind.py" "$OC/state/openclaw.sqlite" >/dev/null
OUT="$(run_ctr)"; RC=$?
if [ "$RC" -eq 0 ] && [ "$(tail -1 <<<"$OUT")" = "WORKSPACE_REBIND repointed=0 ready=0 blocked=0 result=nothing-to-do" ] \
   && alive "$(cat "$CASE/gw.pid")" && [ ! -e "$OC/fleet-refresh/host-watchdog/request" ]; then
  pass "H: nothing repointed = rc 0, nothing stopped, no host request"
else
  fail "H: rc=$RC. Output: $OUT"
fi

echo "--- I: safety ---"
if [ -z "$(cat "$SB"/case*/state/forbidden 2>/dev/null)" ]; then
  pass "I: no case called launchctl, osascript or open"
else
  fail "I: $(cat "$SB"/case*/state/forbidden)"
fi

echo ""
echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
