#!/usr/bin/env bash
# tests/unit/ghl-mcp-port-owner.test.sh
#
# Dec 19: the retirement verify-off check called the GHL MCP "still live" whenever ANY program
# listened on 127.0.0.1:8765 (the operator Mac's Freefall app does), so the updater exited 2.
# The port counts as live ONLY when its owner's command line is this install's own launch path.
# _ghl_listener_state / _ghl_ret_verify are extracted live from the shipped script and run with
# stubbed lsof and ps. Nothing real is read, stopped or written.
set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO_ROOT/scripts/ghl-mcp-autostart.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/ghl-port-owner.XXXXXX")"; trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); echo "PASS $1"; }
fail() { FAIL=$((FAIL+1)); echo "FAIL $1" >&2; }
mkdir -p "$T/bin"
# stub lsof prints the pid in $STUB_PID (-Fp form); stub ps prints $STUB_CMD
cat > "$T/bin/lsof" <<'EOF'
#!/bin/sh
# real lsof shapes: -Fp gives "p<pid>" then "f<fd>"; -d cwd gives "p<pid>", "fcwd", "n<path>";
# the table form gives a header then a row
[ -n "$STUB_PID" ] || exit 0
case " $* " in
  *" -d cwd "*)
    printf 'p%s\nfcwd\n' "$STUB_PID"
    if [ -n "$STUB_CWD" ]; then printf 'n%s\n' "$STUB_CWD"; fi ;;
  *" -Fp "*) printf 'p%s\nf6\n' "$STUB_PID" ;;
  *) printf 'COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME\nx %s u 6u IPv4 0x1 0t0 TCP 127.0.0.1:8765 (LISTEN)\n' "$STUB_PID" ;;
esac
EOF
printf '#!/bin/sh\nprintf "%%s\\n" "$STUB_CMD"\n' > "$T/bin/ps"
chmod +x "$T/bin/lsof" "$T/bin/ps"
awk '/^_ghl_listener_state\(\) \{/{p=1} p{print} p&&/^}/{exit}' "$SRC" > "$T/fn.sh"
[ -s "$T/fn.sh" ] || { echo "could not extract _ghl_listener_state" >&2; exit 1; }
state() {  # state <pid> <cmd> [cwd]
  ( PATH="$T/bin:$PATH"; RETIRE_PORT=8765; MCP_DIR=/oc/mcp-servers/ghl-community-mcp
    RETIRE_SUPERVISE="$MCP_DIR/.ghl-mcp-supervise.sh"; STUB_PID="$1"; STUB_CMD="$2"; STUB_CWD="${3:-}"
    export STUB_PID STUB_CMD STUB_CWD; . "$T/fn.sh"; _ghl_listener_state )
}
r="$(state "" "")";                                                    [ "$r" = none ] && pass "empty port is none" || fail "empty port: $r"
r="$(state 4040 "/Users/x/Downloads/cuebreakdown/freefall/.venv/bin/python -m freefall.cli serve --port 8765 --key s3cr3t")"
case "$r" in other:4040:/Users/x/Downloads/cuebreakdown/freefall/.venv/bin/python) pass "unrelated program on the port is other:<pid>:<executable path>, arguments never kept" ;; *) fail "Freefall read as: $r" ;; esac
r="$(state 77 "node /oc/mcp-servers/ghl-community-mcp/dist/main.js")"; [ "$r" = listening ] && pass "the GHL MCP's own dist/main.js still counts as listening" || fail "GHL MCP read as: $r"
r="$(state 78 "/bin/sh /oc/mcp-servers/ghl-community-mcp/.ghl-mcp-supervise.sh")"; [ "$r" = listening ] && pass "the supervise loop still counts as listening" || fail "supervise read as: $r"
r="$(state 79 "")";                                                    [ "$r" = listening ] && pass "an owner that cannot be read is not cleared" || fail "unreadable owner read as: $r"
# legacy RELATIVE launch (the 2026-12-31 fault): `node dist/main.js` reads as the MCP only
# when the process's cwd is inside THIS install dir; from anywhere else it stays another program.
r="$(state 81 "node dist/main.js" "/oc/mcp-servers/ghl-community-mcp")"
[ "$r" = listening ] && pass "relative node dist/main.js run from the install dir is the GHL MCP" || fail "relative ours read as: $r"
r="$(state 82 "node dist/main.js" "/srv/other-app")"
case "$r" in other:82:node) pass "relative dist/main.js from another directory is another program" ;; *) fail "relative foreign read as: $r" ;; esac
r="$(state 83 "node dist/main.js" "")"
case "$r" in other:83:node) pass "relative dist/main.js with no readable cwd stays another program" ;; *) fail "relative unreadable cwd read as: $r" ;; esac
r="$(state 84 "bash ./.ghl-mcp-supervise.sh" "/oc/mcp-servers/ghl-community-mcp")"
[ "$r" = listening ] && pass "relative supervise loop run from the install dir is the GHL MCP" || fail "relative supervise read as: $r"

# _ghl_matched_pids uses the same owner rule (stop + verify depend on it).
awk '/^_ghl_matched_pids\(\) \{/{p=1} p{print} p&&/^}/{exit}' "$SRC" > "$T/mp.sh"
[ -s "$T/mp.sh" ] || { echo "could not extract _ghl_matched_pids" >&2; exit 1; }
printf '#!/bin/sh\nprintf "%%s\\n" "$STUB_PID"\n' > "$T/bin/pgrep"
chmod +x "$T/bin/pgrep"
matched() {  # matched <pid> <cmd> [cwd] -> space-free pid list
  ( PATH="$T/bin:$PATH"; MCP_DIR=/oc/mcp-servers/ghl-community-mcp
    RETIRE_SUPERVISE="$MCP_DIR/.ghl-mcp-supervise.sh"; STUB_PID="$1"; STUB_CMD="$2"; STUB_CWD="${3:-}"
    export STUB_PID STUB_CMD STUB_CWD; . "$T/mp.sh"; _ghl_matched_pids ) | tr -d ' '
}
r="$(matched 90 "node /oc/mcp-servers/ghl-community-mcp/dist/main.js")"
[ "$r" = 90 ] && pass "matched_pids: absolute install path matches" || fail "matched_pids absolute: '$r'"
r="$(matched 91 "node dist/main.js" "/oc/mcp-servers/ghl-community-mcp")"
[ "$r" = 91 ] && pass "matched_pids: relative dist/main.js with cwd in the install dir matches" || fail "matched_pids relative ours: '$r'"
r="$(matched 92 "node dist/main.js" "/srv/other-app")"
[ -z "$r" ] && pass "matched_pids: relative dist/main.js elsewhere is not ours" || fail "matched_pids relative foreign: '$r'"
r="$(matched 93 "bash ./.ghl-mcp-supervise.sh" "/oc/mcp-servers/ghl-community-mcp")"
[ "$r" = 93 ] && pass "matched_pids: relative supervise loop with cwd in the install dir matches" || fail "matched_pids relative supervise: '$r'"

# the verify-off step itself: another program on the port is clear + one info line; the MCP is live.
awk '/^_ret_v_ok\(\)|^_ret_v_live\(\)|^_ret_v_unk\(\)/{print} /^_ghl_ret_verify\(\) \{/{p=1} p{print} p&&/^}/{exit}' "$SRC" > "$T/verify.sh"
verify() {  # verify <pid> <cmd> -> prints "LIVE=<..> OK=<..> LOG=<..>"
  ( PATH="$T/bin:$PATH"; RETIRE_PORT=8765; MCP_DIR=/oc/mcp-servers/ghl-community-mcp; PLATFORM=none
    RETIRE_SUPERVISE="$MCP_DIR/.ghl-mcp-supervise.sh"; RETIRE_SYSTEMD_PATH="$T/none"; STUB_PID="$1"; STUB_CMD="$2"
    export STUB_PID STUB_CMD; . "$T/fn.sh"; . "$T/verify.sh"; LOG=""
    log() { LOG="$LOG$*|"; }; command() { [ "$2" = lsof ] || [ "$2" = pgrep ]; }
    _ghl_matched_pids() { :; }; _ghl_cron_has() { return 1; }; _ghl_oc_cron_has() { return 1; }; _ghl_mcp_registered() { return 1; }
    _ghl_ret_verify; printf 'LIVE=%s OK=%s LOG=%s' "$RET_V_LIVE" "$RET_V_OK" "$LOG" )
}
r="$(verify 4040 "/Users/x/freefall/.venv/bin/python -m freefall.cli serve")"
case "$r" in *LIVE=\ OK=*port:8765*"LOG=info: port 8765 is held by another program (/Users/x/freefall/.venv/bin/python, pid 4040), not the GHL MCP; left running|") pass "verify-off: another program is clear with one info line" ;; *) fail "verify-off with Freefall: $r" ;; esac
r="$(verify 77 "node /oc/mcp-servers/ghl-community-mcp/dist/main.js")"
case "$r" in *LIVE=\ port:8765\ OK=*) pass "verify-off: the GHL MCP on the port is still live" ;; *) fail "verify-off with the MCP: $r" ;; esac

echo "ghl-mcp-port-owner: $PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
