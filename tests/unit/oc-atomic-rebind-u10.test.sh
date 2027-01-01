#!/usr/bin/env bash
# oc-atomic-rebind-u10.test.sh -- 2026-12-31 rebind fixes in scripts/oc-atomic-upgrade.sh
#   R1  the stopped-window workspace-moves read retries a SQLite open error after the gateway stop
#       (UNDETERMINED "unable to open database file") and does not retry an unrelated undetermined
#   R2  a rollback restart proof in --rebind-workspaces gets the agent-scaled wait, not the flat 60s
#   R3  the doctor rehearsal also runs for --rebind-workspaces (with --force, gateway serving) and
#       a rehearsal that does not fit refuses rc 78 BEFORE any stop
#   R4  the full doctor output is printed for the migration receipt when OC_ATOMIC_FULL_DOCTOR_OUTPUT=1
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ATOMIC="$REPO_ROOT/scripts/oc-atomic-upgrade.sh"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

SB="$(mktemp -d "${TMPDIR:-/tmp}/oc-rebind-u10.XXXXXX")" && SB="$(cd "$SB" && pwd -P)"
trap 'rm -rf "$SB"' EXIT
mkdir -p "$SB/home/Library/LaunchAgents"
: > "$SB/home/Library/LaunchAgents/ai.openclaw.gateway.plist"

# Library copy without the trailing main call (sourcing the script must not run it).
python3 - "$ATOMIC" "$SB/atomic.lib.sh" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read().rstrip()
open(sys.argv[2], "w", encoding="utf-8").write(s[:-len('main "$@"')] + "\n" if s.endswith('main "$@"') else s + "\n")
PY
run_lib() { HOME="$SB/home" PATH="/usr/bin:/bin:/usr/sbin:/sbin" bash -c 'source "$0"; '"$1" "$SB/atomic.lib.sh" 2>&1; }

echo "=== R1: stopped-window workspace-moves retries a SQLite open error ==="
cat > "$SB/fake-migrator.py" <<'PY'
import os, sys
p = os.environ["FAKE_CALLS"]
try: n = int(open(p).read())
except Exception: n = 0
n += 1; open(p, "w").write(str(n))
if n <= 2:
    print("UNDETERMINED: cannot read workspace records from /x/openclaw.sqlite: unable to open database file")
    sys.exit(3)
print("WORKSPACE_MOVES repointed=0 ready=0 blocked=0")
sys.exit(0)
PY
OUT="$(FAKE_CALLS="$SB/calls1"; export FAKE_CALLS
  run_lib 'MIGRATOR="'"$SB"'/fake-migrator.py"; OC_ROOT_DIR="'"$SB"'/oc"; _workspace_moves_retry "'"$SB"'/out1"; echo "rc=$?"; cat "'"$SB"'/out1"')"
CALLS1="$(cat "$SB/calls1" 2>/dev/null || echo 0)"
if grep -q '^rc=0$' <<<"$OUT" && grep -q 'WORKSPACE_MOVES repointed=0' <<<"$OUT" && [ "$CALLS1" = "3" ]; then
  pass "R1a: two 'unable to open database file' answers were retried; the third read succeeded (rc 0)"
else
  fail "R1a: calls=$CALLS1 out=$OUT"
fi
cat > "$SB/fake-other.py" <<'PY'
import os, sys
p = os.environ["FAKE_CALLS"]
try: n = int(open(p).read())
except Exception: n = 0
n += 1; open(p, "w").write(str(n))
print("UNDETERMINED: doctor did not refuse on the workspace-state check alone; --force is not used for anything else")
sys.exit(3)
PY
OUT="$(FAKE_CALLS="$SB/calls2"; export FAKE_CALLS
  run_lib 'MIGRATOR="'"$SB"'/fake-other.py"; OC_ROOT_DIR="'"$SB"'/oc"; _workspace_moves_retry "'"$SB"'/out2"; echo "rc=$?"')"
CALLS2="$(cat "$SB/calls2" 2>/dev/null || echo 0)"
if grep -q '^rc=3$' <<<"$OUT" && [ "$CALLS2" = "1" ]; then
  pass "R1b: an unrelated undetermined answer is not retried (one call, rc 3)"
else
  fail "R1b: calls=$CALLS2 out=$OUT"
fi

echo "=== R2: rollback restart proof uses the scaled wait for --rebind-workspaces ==="
OUT="$(run_lib 'MODE=rebind; HEALTH_TIMEOUT=60; NEW_GATEWAY_RAN=0; SETTLE_SECONDS=0; SUPERVISOR=launchd
  _health_forward_seconds(){ echo 222; }
  _gateway_loaded(){ return 0; }; _healthz_ok(){ return 0; }; _gateway_pid(){ echo 1; }
  _restore_gateway_step(){ return 1; }; _poll(){ echo "poll-wait=$1"; return 1; }
  _restore_gateway; echo "rc=$?"')"
if grep -q 'poll-wait=222' <<<"$OUT" && grep -q 'per-attempt wait 222s' <<<"$OUT"; then
  pass "R2a: MODE=rebind rollback waits the scaled (222s) proof and names it, not the flat 60s"
else
  fail "R2a: out=$OUT"
fi
OUT="$(run_lib 'MODE=upgrade; HEALTH_TIMEOUT=60; NEW_GATEWAY_RAN=0; SETTLE_SECONDS=0; SUPERVISOR=launchd
  _health_forward_seconds(){ echo 222; }
  _gateway_loaded(){ return 0; }; _healthz_ok(){ return 0; }; _gateway_pid(){ echo 1; }
  _restore_gateway_step(){ return 1; }; _poll(){ echo "poll-wait=$1"; return 1; }
  _restore_gateway; echo "rc=$?"')"
if grep -q 'poll-wait=60' <<<"$OUT"; then
  pass "R2b: control -- the upgrade rollback proof stays flat (60s) when the new build never ran"
else
  fail "R2b: out=$OUT"
fi

echo "=== R3: doctor rehearsal for --rebind-workspaces on a launchd box ==="
make_box() {  # <home> <slow:0|1> <live-doctor-rebinds:0|1>
  local home="$1" slow="$2" rebinds="$3" st="$1/.state" dir="$1/.stubs" pfx="$1/sup"
  mkdir -p "$home/.openclaw/state" "$home/.openclaw/workspace/departments/group-a/marketing" "$home/Library/LaunchAgents" \
           "$pfx/lib/node_modules/openclaw/dist" "$st" "$dir"
  printf '{"agents":{"defaults":{"workspace":"%s/clawd"},"entries":{"dept-marketing-growth":{"workspace":"%s/.openclaw/workspace/departments/group-a/marketing"}}},"gateway":{"port":18789}}\n' \
    "$home" "$home" > "$home/.openclaw/openclaw.json"
  ln -s group-a/marketing "$home/.openclaw/workspace/departments/marketing"
  python3 - "$home/.openclaw/state/openclaw.sqlite" "$home/.openclaw/workspace/departments" <<'PY'
import hashlib, os, sqlite3, sys
db, d = sys.argv[1], sys.argv[2]
p = os.path.join(os.path.realpath(d), "marketing"); k = hashlib.sha256(p.encode()).hexdigest()
c = sqlite3.connect(db)
c.execute("create table workspace_path_aliases (alias_key text primary key, alias_path text, workspace_key text, workspace_path text, updated_at_ms integer)")
c.execute("create table workspace_setup_state (workspace_key text primary key, workspace_path text, version integer)")
c.execute("insert into workspace_path_aliases values (?,?,?,?,0)", (k, p, k, p))
c.execute("insert into workspace_setup_state values (?,?,1)", (k, p))
c.commit()
PY
  printf '{"name":"openclaw","version":"2026.12.8"}\n' > "$pfx/lib/node_modules/openclaw/package.json"
  : > "$pfx/lib/node_modules/openclaw/dist/index.js"; printf 'const MAX_STORES = 200;\n' > "$pfx/lib/node_modules/openclaw/dist/store-x.mjs"
  cat > "$home/Library/LaunchAgents/ai.openclaw.gateway.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>Label</key><string>ai.openclaw.gateway</string>
<key>ProgramArguments</key><array><string>node</string><string>$pfx/lib/node_modules/openclaw/dist/index.js</string><string>gateway</string></array></dict></plist>
EOF
  touch "$st/loaded"; echo 1 > "$st/health"; echo 500 > "$st/pid"; echo "$slow" > "$st/slow"; echo "$rebinds" > "$st/rebinds"
  for t in osascript open; do printf '#!/bin/bash\nexit 1\n' > "$dir/$t"; done
  cat > "$dir/ps" <<EOF
#!/bin/bash
case "\$*" in
  *"-axo"*) exit 0 ;;
  *"-o args="*) echo "node $pfx/lib/node_modules/openclaw/dist/index.js gateway" ;;
  *"-o etime="*) echo "00:01" ;;
  *"-o lstart="*) echo "Mon Jan  1 00:00:00 2027" ;;
  *"-o ppid="*) echo "1" ;;
esac
exit 0
EOF
  cat > "$dir/launchctl" <<EOF
#!/bin/bash
case "\$1" in
  print) [ -f "$st/loaded" ] || exit 1; echo "	pid = \$(cat "$st/pid")"; exit 0 ;;
  bootout) rm -f "$st/loaded"; echo 0 > "$st/health"; exit 0 ;;
  bootstrap) touch "$st/loaded"; echo \$((\$(cat "$st/pid") + 1)) > "$st/pid"; echo 1 > "$st/health"; exit 0 ;;
esac
exit 0
EOF
  cat > "$dir/node" <<EOF
#!/bin/bash
case "\$*" in
  *FTS_REPAIR_SUMMARY*) echo "FTS_REPAIR_SUMMARY total=1 clean=1 fixed=0 skipped=0 unchecked=0 fail=0"; exit 0 ;;
esac
exit 0
EOF
  cat > "$dir/openclaw" <<EOF
#!/bin/bash
case "\${1:-} \${2:-}" in
  "--version ") echo "OpenClaw 2026.12.8"; exit 0 ;;
  "config schema") echo '{"properties":{"agents":{"additionalProperties":false,"properties":{"defaults":{},"entries":{}}},"skills":{"properties":{"workshop":{"additionalProperties":false,"properties":{"autonomous":{"properties":{"mode":{"enum":["off","auto"]}}}}}}}}}' ;;
  "config validate") echo '{"ok":true,"valid":true}' ;;
  "doctor --fix")
    if [ "\${OPENCLAW_UPDATE_IN_PROGRESS:-}" = "1" ]; then
      echo "rehearsal args=\$* gateway_loaded=\$([ -f "$st/loaded" ] && echo yes || echo no)" >> "$st/calls"
      [ -f "$st/slow" ] && [ "\$(cat "$st/slow")" = "1" ] && sleep 20
    else
      echo "live args=\$* gateway_loaded=\$([ -f "$st/loaded" ] && echo yes || echo no)" >> "$st/calls"
      if [ "\$(cat "$st/rebinds")" = "1" ]; then python3 - "$home/.openclaw/state/openclaw.sqlite" <<'PY'
import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1])
for a, w in c.execute("select alias_path, workspace_path from workspace_path_aliases").fetchall():
    t = os.path.realpath(a)
    if t != w:
        c.execute("update workspace_path_aliases set workspace_path=? where alias_path=?", (t, a))
        c.execute("update workspace_setup_state set workspace_path=? where workspace_path=?", (t, w))
c.commit()
PY
      fi
    fi
    echo "doctor: ok" ;;
esac
exit 0
EOF
  cat > "$dir/curl" <<EOF
#!/bin/bash
[ -f "$st/loaded" ] && [ "\$(cat "$st/health")" = "1" ] && { printf 200; exit 0; }; printf 000; exit 7
EOF
  chmod +x "$dir"/*
}
run_rebind() {  # <home> [extra env...]
  local home="$1"; shift
  env HOME="$home" PATH="$home/.stubs:/usr/bin:/bin:/usr/sbin:/sbin" \
    OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 OC_ATOMIC_STABILITY_SECONDS=1 OC_ATOMIC_BOOTOUT_TIMEOUT=5 \
    OC_ATOMIC_HEALTH_TIMEOUT=5 OC_ATOMIC_SETTLE_SECONDS=1 OC_ATOMIC_DOCTOR_TIMEOUT=60 "$@" \
    bash "$ATOMIC" --rebind-workspaces 2>&1
}
H1="$SB/h1"; make_box "$H1" 0 1
OUT="$(run_rebind "$H1" OC_ATOMIC_DOCTOR_REHEARSAL_SECONDS=10)"; RC=$?
if [ "$RC" -eq 0 ] && grep -q 'rehearsal args=doctor --fix --non-interactive --force gateway_loaded=yes' "$H1/.state/calls" \
   && grep -q 'live args=doctor --fix --non-interactive --force gateway_loaded=no' "$H1/.state/calls" \
   && grep -q 'WORKSPACE_REBIND repointed=0 result=rebound' <<<"$OUT"; then
  pass "R3a: --rebind-workspaces rehearses doctor --fix --force on the clone BEFORE the stop, then runs it live once, rc 0"
else
  fail "R3a: rc=$RC calls=$(cat "$H1/.state/calls" 2>/dev/null | tr '\n' '|'). out=$(tail -6 <<<"$OUT" | tr '\n' '|')"
fi
H2="$SB/h2"; make_box "$H2" 1 1
OUT="$(run_rebind "$H2" OC_ATOMIC_DOCTOR_REHEARSAL_SECONDS=2)"; RC=$?
if [ "$RC" -eq 78 ] && [ -f "$H2/.state/loaded" ] && ! grep -q '^live ' "$H2/.state/calls" 2>/dev/null \
   && grep -q 'result=refused reason=doctor-rehearsal' <<<"$OUT" && grep -q 'gateway was NOT stopped' <<<"$OUT"; then
  pass "R3b: a rehearsal that does not fit refuses rc 78 BEFORE the stop (gateway still loaded, no live doctor)"
else
  fail "R3b: rc=$RC loaded=$([ -f "$H2/.state/loaded" ] && echo y || echo n) calls=$(cat "$H2/.state/calls" 2>/dev/null | tr '\n' '|'). out=$(tail -5 <<<"$OUT" | tr '\n' '|')"
fi
H3="$SB/h3"; make_box "$H3" 0 1
OUT="$(run_rebind "$H3" OC_ATOMIC_DOCTOR_REHEARSAL=0)"; RC=$?
if [ "$RC" -eq 0 ] && ! grep -q '^rehearsal ' "$H3/.state/calls" && grep -q '^live ' "$H3/.state/calls"; then
  pass "R3c: OC_ATOMIC_DOCTOR_REHEARSAL=0 still turns the rehearsal off"
else
  fail "R3c: rc=$RC calls=$(cat "$H3/.state/calls" 2>/dev/null | tr '\n' '|')"
fi

echo "=== R4: full doctor output printed for the receipt when OC_ATOMIC_FULL_DOCTOR_OUTPUT=1 ==="
H4="$SB/h4"; make_box "$H4" 0 1
# a doctor that prints a detail line only visible when the full output is emitted
python3 - "$H4/.stubs/openclaw" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read()
s = s.replace('    echo "doctor: ok" ;;', '    echo "doctor detail line one"; for i in 2 3 4 5 6; do echo "doctor detail line $i"; done; echo "doctor: ok" ;;')
open(p, "w").write(s)
PY
OUT="$(run_rebind "$H4" OC_ATOMIC_DOCTOR_REHEARSAL_SECONDS=10 OC_ATOMIC_FULL_DOCTOR_OUTPUT=1)"; RC=$?
if [ "$RC" -eq 0 ] && grep -q '    | doctor detail line one' <<<"$OUT" && grep -q '    | doctor detail line 6' <<<"$OUT"; then
  pass "R4: with OC_ATOMIC_FULL_DOCTOR_OUTPUT=1 every doctor output line is printed (masked) for the receipt"
else
  fail "R4: rc=$RC out=$(grep 'doctor detail' <<<"$OUT" | head -5 | tr '\n' '|')"
fi

echo ""
echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
