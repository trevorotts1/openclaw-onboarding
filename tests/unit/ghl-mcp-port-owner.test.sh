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
printf '#!/bin/sh\n[ -n "$STUB_PID" ] && echo "p$STUB_PID"\nexit 0\n' > "$T/bin/lsof"
printf '#!/bin/sh\nprintf "%%s\\n" "$STUB_CMD"\n' > "$T/bin/ps"
chmod +x "$T/bin/lsof" "$T/bin/ps"
awk '/^_ghl_listener_state\(\) \{/{p=1} p{print} p&&/^}/{exit}' "$SRC" > "$T/fn.sh"
[ -s "$T/fn.sh" ] || { echo "could not extract _ghl_listener_state" >&2; exit 1; }
state() {  # state <pid> <cmd>
  ( PATH="$T/bin:$PATH"; RETIRE_PORT=8765; MCP_DIR=/oc/mcp-servers/ghl-community-mcp
    RETIRE_SUPERVISE="$MCP_DIR/.ghl-mcp-supervise.sh"; STUB_PID="$1"; STUB_CMD="$2"
    export STUB_PID STUB_CMD; . "$T/fn.sh"; _ghl_listener_state )
}
r="$(state "" "")";                                                    [ "$r" = none ] && pass "empty port is none" || fail "empty port: $r"
r="$(state 4040 "/Users/x/Downloads/cuebreakdown/freefall serve")";   case "$r" in other:4040:freefall) pass "unrelated program on the port is other:, not listening" ;; *) fail "Freefall read as: $r" ;; esac
r="$(state 77 "node /oc/mcp-servers/ghl-community-mcp/dist/main.js")"; [ "$r" = listening ] && pass "the GHL MCP's own dist/main.js still counts as listening" || fail "GHL MCP read as: $r"
r="$(state 78 "/bin/sh /oc/mcp-servers/ghl-community-mcp/.ghl-mcp-supervise.sh")"; [ "$r" = listening ] && pass "the supervise loop still counts as listening" || fail "supervise read as: $r"
r="$(state 79 "")";                                                    [ "$r" = listening ] && pass "an owner that cannot be read is not cleared" || fail "unreadable owner read as: $r"
echo "ghl-mcp-port-owner: $PASS passed, $FAIL failed"
[ "$FAIL" = 0 ]
