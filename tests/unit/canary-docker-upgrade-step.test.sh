#!/usr/bin/env bash
# canary-docker-upgrade-step.test.sh — C11
#
# Proof for scripts/oc-atomic-upgrade.sh v1.9.0 step 7e (Docker only):
#   A) docker upgrade: order is install -> docker stop -> plugins update -> docker start,
#      plugins update runs only while the gateway is down, receipt records
#      coldBootSeconds=270 and pluginsUpdateRc=0.
#   B) plugins update failure: rolls back (old binary restored, gateway back up),
#      receipt records the failing rc.
#   C) launchd upgrade: no plugins update call at all.
#   D) OC_ATOMIC_SKIP_PLUGINS_UPDATE=1 on docker: upgrade succeeds, no plugins call,
#      receipt records rc=skipped.
# Every case runs the real script against a fixture box with stand-in
# docker/openclaw/launchctl/npm/curl and asserts on the recorded event order.
# No source-text assertions.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ATOMIC="$REPO_ROOT/scripts/oc-atomic-upgrade.sh"
MIGRATOR="$REPO_ROOT/scripts/oc-schema-migrate.py"
SUPHELPER="$REPO_ROOT/scripts/oc-supervisor-install.py"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== canary-docker-upgrade-step: docker plugins update order + receipt ==="
echo "    interpreter: bash ${BASH_VERSION:-unknown}"
echo "    script under test: $ATOMIC"
echo ""

[ -f "$ATOMIC" ]   || { echo "FATAL: $ATOMIC not found"; exit 1; }
[ -f "$MIGRATOR" ] || { echo "FATAL: $MIGRATOR not found"; exit 1; }
[ -f "$SUPHELPER" ] || { echo "FATAL: $SUPHELPER not found"; exit 1; }

bash -n "$ATOMIC" 2>/dev/null && pass "0: oc-atomic-upgrade.sh parses" \
  || fail "0: oc-atomic-upgrade.sh does NOT parse"

SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/oc-atomic-docker-test.XXXXXX")"
export OPENCLAW_UPDATE_LEASE="$SANDBOX/openclaw-update.lock"
cleanup() { rm -rf "$SANDBOX"; }
trap cleanup EXIT

OLD_V="2026.12.6"
NEW_V="2026.12.8"

write_config() {
  cat > "$1" <<'EOF'
{
  "agents": {
    "defaults": {
      "workspace": "~/defaults-workspace",
      "models": {"primary": "pinned-model-do-not-touch"}
    },
    "entries": {"main": {"workspace": "~/real-canon-dir", "role": "primary"}}
  },
  "channels": {"telegram": {"enabled": true}},
  "otherTopLevel": {"keep": "me"}
}
EOF
}

# make_stubs <dir> <state> <plugins_rc>
# docker stub records every call; container state in $STATE/docker_running (1/0).
# openclaw stub records plugins update with the container state at that moment,
# so a plugins call while the gateway is up is observable.
make_stubs() {
  local dir="$1" state="$2" plugins_rc="$3"
  mkdir -p "$dir" "$state"
  printf '%s' "$OLD_V" > "$state/version"
  printf '%s' "$NEW_V" > "$state/latest"
  printf '%s' "$plugins_rc" > "$state/plugins_rc"
  printf '1' > "$state/docker_running"
  printf '0' > "$state/healthz_down"

  cat > "$dir/docker" <<EOF
#!/bin/bash
STATE="$state"
echo "docker \$*" >> "\$STATE/events"
case "\$*" in
  *".Names"*) echo "proj-openclaw-1"; exit 0 ;;
  *"ps -a"*) echo "proj-openclaw-1"; exit 0 ;;
  *inspect*State.Running*)
    if [ "\$(cat "\$STATE/docker_running")" = "1" ]; then echo "true"; else echo "false"; fi; exit 0 ;;
  *inspect*State.Pid*)
    if [ "\$(cat "\$STATE/docker_running")" = "1" ]; then echo "4242"; fi; exit 0 ;;
  *inspect*"Config.Cmd"*"HostConfig.Binds"*) echo '["npm-global"]'; exit 0 ;;
  *inspect*"Config.Cmd"*) echo '["node","server.mjs"]'; exit 0 ;;
  *inspect*Mounts*) echo "[]"; exit 0 ;;
  "stop "*) printf '0' > "\$STATE/docker_running"; printf '1' > "\$STATE/healthz_down"; exit 0 ;;
  "start "*) printf '1' > "\$STATE/docker_running"; printf '0' > "\$STATE/healthz_down"; exit 0 ;;
esac
exit 0
EOF

  cat > "$dir/openclaw" <<EOF
#!/bin/bash
STATE="$state"
echo "openclaw \$*" >> "\$STATE/events"
V="\$(cat "\$STATE/version" 2>/dev/null)"
if [ "\${1:-}" = "--version" ]; then echo "\$V"; exit 0; fi
if [ "\${1:-}" = "plugins" ] && [ "\${2:-}" = "update" ]; then
  echo "plugins-update container_running=\$(cat "\$STATE/docker_running")" >> "\$STATE/events"
  if [ "\$(cat "\$STATE/plugins_rc")" != "0" ]; then echo "plugins update failed" >&2; exit "\$(cat "\$STATE/plugins_rc")"; fi
  echo "plugins updated"; exit 0
fi
if [ "\${1:-}" = "config" ] && [ "\${2:-}" = "schema" ]; then
  echo '{"properties":{"agents":{"additionalProperties":false,"properties":{"defaults":{},"entries":{}}},"skills":{"properties":{"workshop":{"additionalProperties":false,"properties":{"autonomous":{"properties":{"mode":{"anyOf":[{"const":"off"},{"const":"auto"}]}}}}}}}}}'
  exit 0
fi
if [ "\${1:-}" = "config" ] && [ "\${2:-}" = "validate" ]; then
  echo '{"ok":true,"valid":true}'; exit 0
fi
if [ "\${1:-}" = "doctor" ]; then echo "doctor: ok"; exit 0; fi
exit 0
EOF

  cat > "$dir/npm" <<EOF
#!/bin/bash
STATE="$state"
echo "npm \$*" >> "\$STATE/events"
if [ "\${1:-}" = "view" ]; then cat "\$STATE/latest"; exit 0; fi
if [ "\${1:-}" = "install" ]; then
  PFX=""; VER=""; prev=""
  for a in "\$@"; do
    case "\$a" in openclaw@*) VER="\${a#openclaw@}" ;; esac
    [ "\$prev" = "--prefix" ] && PFX="\$a"
    prev="\$a"
  done
  if [ -n "\$PFX" ]; then
    mkdir -p "\$PFX/lib/node_modules/openclaw/dist"
    printf '{"name":"openclaw","version":"%s"}\n' "\$VER" > "\$PFX/lib/node_modules/openclaw/package.json"
    : > "\$PFX/lib/node_modules/openclaw/dist/index.js"
  fi
  printf '%s' "\$VER" > "\$STATE/version"
  exit 0
fi
exit 0
EOF

  cat > "$dir/launchctl" <<EOF
#!/bin/bash
STATE="$state"
echo "launchctl \$*" >> "\$STATE/events"
LBL="\$(basename "\${2:-}")"
case "\${1:-}" in
  print)
    [ -f "\$STATE/loaded_\$LBL" ] || exit 1
    echo "	pid = 777"; exit 0 ;;
  bootout) rm -f "\$STATE/loaded_\$LBL"; printf '1' > "\$STATE/healthz_down"; exit 0 ;;
  bootstrap) LBL="\$(basename "\${3:-}" .plist)"; touch "\$STATE/loaded_\$LBL"; printf '0' > "\$STATE/healthz_down"; exit 0 ;;
esac
exit 0
EOF

  cat > "$dir/curl" <<EOF
#!/bin/bash
STATE="$state"
echo "curl \$*" >> "\$STATE/events"
if [ "\$(cat "\$STATE/healthz_down" 2>/dev/null)" = "1" ]; then printf '000'; exit 7; fi
printf '200'; exit 0
EOF

  cat > "$dir/hostname" <<'EOF'
#!/bin/bash
echo "a-box"
EOF
  cat > "$dir/node" <<'EOF'
#!/bin/bash
case "$*" in
  *FTS_REPAIR_SUMMARY*) echo "FTS_REPAIR_RUNTIME node=v26.13.0 sqlite=3.54.0"; echo "FTS_REPAIR_SUMMARY total=1 clean=1 fixed=0 skipped=0 unchecked=0 fail=0"; exit 0 ;;
esac
exit 0
EOF
  cat > "$dir/ps" <<EOF
#!/bin/bash
case "\$*" in
  *etime*) echo "00:01" ;;
  *args*) echo "node \$HOME/sup/lib/node_modules/openclaw/dist/index.js gateway" ;;
esac
exit 0
EOF
  cat > "$dir/flock" <<'EOF'
#!/bin/bash
exit 0
EOF
  cat > "$dir/lsof" <<'EOF'
#!/bin/bash
exit 1
EOF
  cat > "$dir/osascript" <<'EOF'
#!/bin/bash
exit 0
EOF
  cat > "$dir/open" <<'EOF'
#!/bin/bash
exit 1
EOF
  chmod +x "$dir/docker" "$dir/openclaw" "$dir/npm" "$dir/launchctl" "$dir/curl" \
    "$dir/hostname" "$dir/node" "$dir/ps" "$dir/flock" "$dir/lsof" "$dir/osascript" "$dir/open"
}

# make_docker_box <name> <state> — bind-mounted persistent prefix at <home>/data,
# supervisor helper resolves docker via mounts; package at <home>/data/.npm-global.
make_docker_box() {
  local name="$1" state="$2"
  local home="$SANDBOX/$name"
  mkdir -p "$home/.openclaw/scripts" "$home/data/.npm-global/lib/node_modules/openclaw/dist"
  write_config "$home/.openclaw/openclaw.json"
  printf '{"name":"openclaw","version":"%s"}\n' "$OLD_V" > "$home/data/.npm-global/lib/node_modules/openclaw/package.json"
  : > "$home/data/.npm-global/lib/node_modules/openclaw/dist/index.js"
  # The supervisor helper finds the package by scanning docker inspect Mounts;
  # point its mount source at this fixture by making the docker stub report it.
  printf '%s' "$home/data" > "$state/mount_src"
  echo "$home"
}

# make_launchd_box <name> — plist supervisor (no docker).
make_launchd_box() {
  local name="$1"
  local home="$SANDBOX/$name"
  mkdir -p "$home/.openclaw/scripts" "$home/Library/LaunchAgents" "$home/sup/lib/node_modules/openclaw/dist"
  write_config "$home/.openclaw/openclaw.json"
  printf '{"name":"openclaw","version":"%s"}\n' "$OLD_V" > "$home/sup/lib/node_modules/openclaw/package.json"
  : > "$home/sup/lib/node_modules/openclaw/dist/index.js"
  cat > "$home/Library/LaunchAgents/ai.openclaw.gateway.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>ai.openclaw.gateway</string>
<key>ProgramArguments</key><array>
<string>node</string>
<string>$home/sup/lib/node_modules/openclaw/dist/index.js</string>
<string>gateway</string>
</array></dict></plist>
EOF
  echo "$home"
}

run_atomic() {
  local home="$1" stubs="$2" state="$3"
  HOME="$home" PATH="$stubs:/usr/bin:/bin:/usr/sbin:/sbin" \
    OC_ATOMIC_QUIESCE_PROOF_SECONDS=1 OC_ATOMIC_STABILITY_SECONDS=1 \
    OC_ATOMIC_BOOTOUT_TIMEOUT=6 OC_ATOMIC_HEALTH_TIMEOUT=10 \
    OC_ATOMIC_SETTLE_SECONDS=1 OC_ATOMIC_DOCTOR_TIMEOUT=60 \
    OC_ATOMIC_PLUGINS_UPDATE_TIMEOUT="${T_PLUGINS_TIMEOUT:-30}" \
    OC_ATOMIC_SKIP_PLUGINS_UPDATE="${T_SKIP_PLUGINS:-}" \
    bash "$ATOMIC" --upgrade --target-version "$NEW_V" 2>&1
}

order_check() {
  # order_check <events> — prints OK when install < docker stop < plugins update < docker start.
  python3 - "$1" <<'PY'
import sys
try:
    lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
except Exception:
    print("NOFILE"); raise SystemExit(0)
def first(sub):
    for i, l in enumerate(lines):
        if sub in l: return i
    return None
a, b, c, d = first("npm install"), first("docker stop"), first("plugins-update"), first("docker start")
if None in (a, b, c, d):
    print("MISSING install=%s stop=%s plugins=%s start=%s" % (a, b, c, d)); raise SystemExit(0)
print("OK" if a < b < c < d else "WRONG-ORDER install=%s stop=%s plugins=%s start=%s" % (a, b, c, d))
PY
}

receipt_field() {
  python3 - "$1" "$2" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    print(d.get(sys.argv[2], "ABSENT"))
except Exception as e:
    print("UNREADABLE:%s" % e)
PY
}

check_plugins_down() {
  # OK when every plugins-update event ran with the container stopped.
  python3 - "$1" <<'PY'
import sys
try:
    lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
except Exception:
    print("NOFILE"); raise SystemExit(0)
hits = [l for l in lines if l.startswith("plugins-update")]
if not hits:
    print("NONE"); raise SystemExit(0)
print("OK" if all("container_running=0" in l for l in hits) else "LIVE:" + "|".join(hits))
PY
}

# ── A: docker happy path ────────────────────────────────────────────────────
echo ""
echo "--- (A) docker: install, stop, plugins update, start; receipt cold boot ---"
SA="$SANDBOX/stubsA"; STA="$SANDBOX/stateA"
make_stubs "$SA" "$STA" 0
HA="$(make_docker_box boxA "$STA")"
# Patch the docker stub Mounts answer to this fixture's data dir.
python3 - "$SA/docker" "$STA/mount_src" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); src = pathlib.Path(sys.argv[2]).read_text().strip()
t = p.read_text()
t = t.replace('echo "[]"', 'echo "[{\\"Source\\": \\"%s\\"}]"' % src)
p.write_text(t)
PY
chmod +x "$SA/docker"
printf '0' > "$STA/healthz_down"
OUTA="$(run_atomic "$HA" "$SA" "$STA")"; RCA=$?
[ "$RCA" -eq 0 ] && pass "A1: docker upgrade rc=0" || fail "A1: docker upgrade rc=$RCA. Output: $OUTA"
ORD="$(order_check "$STA/events")"
[ "$ORD" = "OK" ] && pass "A2: order install -> stop -> plugins update -> start" \
  || fail "A2: order wrong ($ORD). Events: $(cat "$STA/events" 2>/dev/null | tr '\n' '|')"
DN="$(check_plugins_down "$STA/events")"
[ "$DN" = "OK" ] && pass "A3: plugins update ran only with the gateway down" \
  || fail "A3: plugins update gateway state ($DN)"
RES_A="$HA/.openclaw/logs/oc-atomic-upgrade.result.json"
CB="$(receipt_field "$RES_A" coldBootSeconds)"
[ "$CB" = "270" ] && pass "A4: receipt coldBootSeconds=270" || fail "A4: coldBootSeconds=$CB ($RES_A)"
PR="$(receipt_field "$RES_A" pluginsUpdateRc)"
[ "$PR" = "0" ] && pass "A5: receipt pluginsUpdateRc=0" || fail "A5: pluginsUpdateRc=$PR"
V_A="$(cat "$STA/version" 2>/dev/null)"
[ "$V_A" = "$NEW_V" ] && pass "A6: box ends on the target build" || fail "A6: version=$V_A"

# ── B: plugins update fails -> rollback ─────────────────────────────────────
echo ""
echo "--- (B) docker: plugins update failure rolls back ---"
SB="$SANDBOX/stubsB"; STB="$SANDBOX/stateB"
make_stubs "$SB" "$STB" 3
HB="$(make_docker_box boxB "$STB")"
python3 - "$SB/docker" "$STB/mount_src" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); src = pathlib.Path(sys.argv[2]).read_text().strip()
t = p.read_text()
t = t.replace('echo "[]"', 'echo "[{\\"Source\\": \\"%s\\"}]"' % src)
p.write_text(t)
PY
chmod +x "$SB/docker"
printf '0' > "$STB/healthz_down"
OUTB="$(run_atomic "$HB" "$SB" "$STB")"; RCB=$?
[ "$RCB" -ne 0 ] && pass "B1: plugins failure does not report success (rc=$RCB)" \
  || fail "B1: plugins failure reported success. Output: $OUTB"
V_B="$(cat "$STB/version" 2>/dev/null)"
[ "$V_B" = "$OLD_V" ] && pass "B2: rollback restored the previous build" || fail "B2: version=$V_B"
RUN_B="$(cat "$STB/docker_running" 2>/dev/null)"
[ "$RUN_B" = "1" ] && pass "B3: gateway container is back up after rollback" || fail "B3: container_running=$RUN_B"
RES_B="$HB/.openclaw/logs/oc-atomic-upgrade.result.json"
PR_B="$(receipt_field "$RES_B" pluginsUpdateRc)"
[ "$PR_B" = "3" ] && pass "B4: receipt pluginsUpdateRc=3" || fail "B4: pluginsUpdateRc=$PR_B"

# ── C: launchd never calls plugins update ───────────────────────────────────
echo ""
echo "--- (C) launchd: no plugins update call ---"
SC="$SANDBOX/stubsC"; STC="$SANDBOX/stateC"
# docker stub must never answer as a supervisor on this box.
make_stubs "$SC" "$STC" 0
cat > "$SC/docker" <<'EOF'
#!/bin/bash
exit 1
EOF
chmod +x "$SC/docker"
HC="$(make_launchd_box boxC)"
touch "$STC/loaded_ai.openclaw.gateway"
mkdir -p "$STC"
printf '0' > "$STC/healthz_down"; printf '1' > "$STC/docker_running"
OUTC="$(run_atomic "$HC" "$SC" "$STC")"; RCC=$?
[ "$RCC" -eq 0 ] && pass "C1: launchd upgrade rc=0" || fail "C1: launchd upgrade rc=$RCC. Output: $OUTC"
if grep -q "openclaw plugins update" "$STC/events" 2>/dev/null; then
  fail "C2: launchd ran plugins update (must be docker-only)"
else
  pass "C2: launchd made no plugins update call"
fi
RES_C="$HC/.openclaw/logs/oc-atomic-upgrade.result.json"
CB_C="$(receipt_field "$RES_C" coldBootSeconds)"
[ "$CB_C" = "None" ] && pass "C3: launchd receipt coldBootSeconds=null" || fail "C3: coldBootSeconds=$CB_C"

# ── D: skip switch on docker ────────────────────────────────────────────────
echo ""
echo "--- (D) docker + OC_ATOMIC_SKIP_PLUGINS_UPDATE=1: deliberate skip ---"
SD="$SANDBOX/stubsD"; STD="$SANDBOX/stateD"
make_stubs "$SD" "$STD" 0
HD="$(make_docker_box boxD "$STD")"
python3 - "$SD/docker" "$STD/mount_src" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); src = pathlib.Path(sys.argv[2]).read_text().strip()
t = p.read_text()
t = t.replace('echo "[]"', 'echo "[{\\"Source\\": \\"%s\\"}]"' % src)
p.write_text(t)
PY
chmod +x "$SD/docker"
printf '0' > "$STD/healthz_down"
T_SKIP_PLUGINS=1 OUTD="$(run_atomic "$HD" "$SD" "$STD")"; RCD=$?
[ "$RCD" -eq 0 ] && pass "D1: skipped plugins update still upgrades (rc=0)" \
  || fail "D1: rc=$RCD. Output: $OUTD"
if grep -q "openclaw plugins update" "$STD/events" 2>/dev/null; then
  fail "D2: plugins update ran despite the skip switch"
else
  pass "D2: no plugins update call with the skip switch"
fi
RES_D="$HD/.openclaw/logs/oc-atomic-upgrade.result.json"
PR_D="$(receipt_field "$RES_D" pluginsUpdateRc)"
[ "$PR_D" = "skipped" ] && pass "D3: receipt pluginsUpdateRc=skipped" || fail "D3: pluginsUpdateRc=$PR_D"

echo ""
echo "=== canary-docker-upgrade-step: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
