#!/usr/bin/env bash
# tests/unit/ghl-mcp-other-program-port.test.sh
#
# The 2026-12-31 fault (filed twice on two boxes): ghl-mcp-assert-runtime.sh
# counted ANY listener on the retired GHL port as the community MCP, so a
# client's own app on that port made a retired box STILL_RUNNING (exit 1) /
# updater exit 2 forever. Check 13 now applies the same owner identity rule as
# ghl-mcp-autostart.sh: only THIS install's own process counts. Another program
# is reported (executable path only, never its arguments) and left alone.
#
# HERMETIC: lsof and ps are PATH stubs over a throwaway sandbox. No real
# socket, supervisor or box state is read or written.
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
GATE_SRC="$REPO_ROOT/scripts/ghl-mcp-assert-runtime.sh"
LIB_SRC="$REPO_ROOT/scripts/lib/ghl-mcp-paths.sh"
BASE="${GHL_OTHER_PORT_TEST_ROOT:-${TMPDIR:-/tmp}/ghl-other-port-test}"
mkdir -p "$BASE"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1" >&2; }

[ -f "$GATE_SRC" ] || { echo "missing $GATE_SRC" >&2; exit 1; }
[ -f "$LIB_SRC" ] || { echo "missing $LIB_SRC" >&2; exit 1; }
WORK="$(mktemp -d "$BASE/other-port.XXXXXX")" || exit 1
trap 'rm -rf "$WORK"' EXIT

SIM_PORT=18765

make_box() {  # make_box -> prints box dir
  local b
  b="$(mktemp -d "$WORK/box.XXXXXX")"
  mkdir -p "$b/scripts/lib" "$b/config" "$b/bin" "$b/state" "$b/archive/ghl-mcp/run1" "$b/logs" "$b/mcp"
  cp "$GATE_SRC" "$b/scripts/ghl-mcp-assert-runtime.sh"
  cp "$LIB_SRC"  "$b/scripts/lib/ghl-mcp-paths.sh"
  cat > "$b/config/ghl-mcp-pin.env" <<EOF
GHL_MCP_VETTED_COMMIT="0e417166569064f5ccc3c694f745dbb74004852b"
GHL_MCP_TOOL_PROFILE="curated"
GHL_MCP_PORT="$SIM_PORT"
GHL_MCP_PIN_VETTED_VERDICT="CLEAN"
EOF
  printf '{"mcp":{"servers":{"ghl-mcp":{}}}}\n' > "$b/openclaw.json"
  printf 'deadbeef  probe.sh\n' > "$b/archive/ghl-mcp/run1/MANIFEST.sha256"
  local msha
  msha="$(shasum -a 256 "$b/archive/ghl-mcp/run1/MANIFEST.sha256" | awk '{print $1}')"
  cat > "$b/state/ghl-mcp-retirement.json" <<EOF
{"final_state":"VERIFIED_OFF","box":"sim","cohort":"mac","archive":{"path":"$b/archive/ghl-mcp/run1","manifest_sha256":"$msha"}}
EOF
  # lsof stub: table form (check 13 address read), -Fp (owner pid), -d cwd (owner cwd)
  cat > "$b/bin/lsof" <<EOF
#!/usr/bin/env bash
ST="$b/state"
pid="\$(cat "\$ST/listener_pid" 2>/dev/null || true)"
[ -n "\$pid" ] || exit 0
case " \$* " in
  *" -d cwd "*)
    printf 'p%s\nfcwd\n' "\$pid"
    if [ -f "\$ST/cwd.\$pid" ]; then printf 'n%s\n' "\$(cat "\$ST/cwd.\$pid")"; fi
    exit 0 ;;
  *" -Fp "*) printf 'p%s\n' "\$pid"; exit 0 ;;
  *) printf 'COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\nclientapp %s user 20u IPv4 0x1 0x2 TCP 127.0.0.1:${SIM_PORT} (LISTEN)\n' "\$pid" ;;
esac
EOF
  # ps stub: owner lookup (-p <pid>) prints cmd.<pid>; inventory scans print nothing
  cat > "$b/bin/ps" <<EOF
#!/usr/bin/env bash
ST="$b/state"
prev=""; pid=""
for a in "\$@"; do [ "\$prev" = "-p" ] && pid="\$a"; prev="\$a"; done
if [ -n "\$pid" ] && [ -f "\$ST/cmd.\$pid" ]; then cat "\$ST/cmd.\$pid"; fi
exit 0
EOF
  chmod +x "$b/bin/"*
  printf '%s' "$b"
}

run_gate() {  # run_gate <box> -> "<rc>|<output>"
  local b="$1" out rc=0
  out="$(PATH="$b/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
         HOME="$b" \
         GHL_MCP_PLATFORM_OVERRIDE=mac \
         GHL_MCP_DIR="$b/mcp" \
         GHL_MCP_LOG_DIR_OVERRIDE="$b/logs" \
         GHL_MCP_OC_JSON="$b/openclaw.json" \
         GHL_MCP_PLIST="$b/none.plist" \
         GHL_MCP_PROBE_PLIST="$b/none-probe.plist" \
         GHL_MCP_SYSTEMD_UNIT="$b/none.service" \
         GHL_MCP_RETIREMENT_RECEIPT="$b/state/ghl-mcp-retirement.json" \
         GHL_MCP_RETIREMENT_FAIL_RECEIPT="$b/state/ghl-mcp-migration-failed.json" \
         GHL_MCP_ARCHIVE_ROOT="$b/archive/ghl-mcp" \
         /bin/bash "$b/scripts/ghl-mcp-assert-runtime.sh" 2>&1)" || rc=$?
  printf '%s|%s' "$rc" "$out"
}

# ── 1. another program holds the port -> reported, RETIRED_OK ────────────────
BOX="$(make_box)"
printf '4040' > "$BOX/state/listener_pid"
printf '/opt/apps/client-robot/.venv/bin/python -m client_robot.serve --port 18765 --token fixture-arg-value\n' > "$BOX/state/cmd.4040"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "0" ] && pass "(1) retired box + foreign listener on the port is RETIRED_OK (rc=0)" \
  || fail "(1) foreign listener rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -3)"
printf '%s' "$OUT" | grep -q 'held by another program' \
  && pass "(2) the foreign listener is reported as another program" \
  || fail "(2) no 'held by another program' line"
printf '%s' "$OUT" | grep -q 'client-robot/.venv/bin/python' \
  && pass "(3) the report names the executable path" \
  || fail "(3) report does not name the executable"
printf '%s' "$OUT" | grep -q 'fixture-arg-value' \
  && fail "(4) the report leaked the process arguments" \
  || pass "(4) process arguments are never printed"
case "$OUT" in
  *STILL_RUNNING*|*"listener:tcp:"*) fail "(5) the foreign listener was still called the GHL MCP" ;;
  *) pass "(5) no listener:tcp identity and no STILL_RUNNING for the foreign listener" ;;
esac
rm -rf "$BOX"

# ── 2. THIS install's own absolute path on the port -> STILL_RUNNING ─────────
BOX="$(make_box)"
printf '4041' > "$BOX/state/listener_pid"
printf 'node %s/mcp/dist/main.js\n' "$BOX" > "$BOX/state/cmd.4041"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "1" ] && printf '%s' "$OUT" | grep -q "listener:tcp:127.0.0.1:${SIM_PORT}" \
  && pass "(6) the GHL MCP's own dist/main.js on the port is STILL_RUNNING and named" \
  || fail "(6) own absolute listener rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -2)"
rm -rf "$BOX"

# ── 3. legacy RELATIVE `node dist/main.js` from the install dir -> STILL_RUNNING
BOX="$(make_box)"
printf '4042' > "$BOX/state/listener_pid"
printf 'node dist/main.js\n' > "$BOX/state/cmd.4042"
printf '%s' "$BOX/mcp" > "$BOX/state/cwd.4042"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "1" ] && printf '%s' "$OUT" | grep -q "listener:tcp:127.0.0.1:${SIM_PORT}" \
  && pass "(7) legacy relative node dist/main.js with cwd in the install dir is STILL_RUNNING" \
  || fail "(7) relative own listener rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -2)"
rm -rf "$BOX"

# ── 4. relative `node dist/main.js` from another directory -> foreign ────────
BOX="$(make_box)"
printf '4043' > "$BOX/state/listener_pid"
printf 'node dist/main.js\n' > "$BOX/state/cmd.4043"
printf '/srv/some-other-app' > "$BOX/state/cwd.4043"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "0" ] && printf '%s' "$OUT" | grep -q 'held by another program' \
  && pass "(8) relative dist/main.js from another directory is another program (rc=0)" \
  || fail "(8) relative foreign rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -2)"
rm -rf "$BOX"

# ── 5. owner unreadable -> strict fallback keeps the listener an identity ────
BOX="$(make_box)"
printf '4044' > "$BOX/state/listener_pid"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "1" ] && printf '%s' "$OUT" | grep -q "listener:tcp:127.0.0.1:${SIM_PORT}" \
  && pass "(9) unreadable owner is never cleared (strict fallback)" \
  || fail "(9) unreadable owner rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -2)"
rm -rf "$BOX"

# ── 6. fresh box + foreign listener on the port is NOT_APPLICABLE (rc=2) ─────
# No community-MCP history: another program on the port must not manufacture
# history (before: rc1 STILL_RUNNING; with only the check-13 fix: rc3).
BOX="$(make_box)"
rm -rf "$BOX/mcp" "$BOX/archive" "$BOX/state/ghl-mcp-retirement.json"
printf '4045' > "$BOX/state/listener_pid"
printf '/usr/local/bin/some-other-app --serve\n' > "$BOX/state/cmd.4045"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "2" ] && printf '%s' "$OUT" | grep -q 'NOT_APPLICABLE' \
  && pass "(10) fresh box + foreign listener is NOT_APPLICABLE (rc=2)" \
  || fail "(10) fresh box + foreign listener rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -2)"
rm -rf "$BOX"

# ── 7. fresh box + THIS install's own listener -> history, STILL_RUNNING ─────
BOX="$(make_box)"
rm -rf "$BOX/mcp" "$BOX/archive" "$BOX/state/ghl-mcp-retirement.json"
printf '4046' > "$BOX/state/listener_pid"
printf 'node %s/mcp/dist/main.js\n' "$BOX" > "$BOX/state/cmd.4046"
RES="$(run_gate "$BOX")"; RC="${RES%%|*}"; OUT="${RES#*|}"
[ "$RC" = "1" ] && printf '%s' "$OUT" | grep -q "listener:tcp:127.0.0.1:${SIM_PORT}" \
  && pass "(11) fresh box + own listener is history and STILL_RUNNING" \
  || fail "(11) fresh box + own listener rc=$RC: $(printf '%s' "$OUT" | grep -E 'VERDICT|FAIL' | head -2)"
rm -rf "$BOX"

echo ""
echo "ghl-mcp-other-program-port: $PASS passed, $FAIL failed"
[ "$FAIL" = "0" ] || exit 1
exit 0
