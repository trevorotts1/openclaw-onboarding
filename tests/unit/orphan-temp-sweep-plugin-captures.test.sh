#!/usr/bin/env bash
# orphan-temp-sweep-plugin-captures.test.sh — plugin-captures must survive the sweep.
#
# Regression for dec22-U13: an external disk sweep removed capture subdirs
# under ~/.openclaw/tmp/plugin-captures while the gateway held them in
# memory, and every assistant then failed with "Captured plugin source is
# missing" until a gateway restart. This pins the repo-owned sweep
# (scripts/orphan-temp-sweep.sh) to never delete inside plugin-captures,
# while still sweeping the old temp orphans it owns.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SWEEP="$REPO_ROOT/scripts/orphan-temp-sweep.sh"
[ -f "$SWEEP" ] || { echo "FATAL: $SWEEP not found"; exit 1; }
PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf '  PASS  %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf '  FAIL  %s\n' "$1"; }
WORK="$(mktemp -d "${TMPDIR:-/tmp}/orphan-sweep-pc-test.XXXXXX")" || exit 1
trap 'rm -rf "$WORK"' EXIT

aged() { # path minutes_old — touch file and backdate it (BSD touch -t)
  local ts
  ts=$(date -v-"$2"M +%Y%m%d%H%M.%S 2>/dev/null) || ts=""
  mkdir -p "$(dirname "$1")"
  : > "$1"
  [ -n "$ts" ] && touch -t "$ts" "$1" 2>/dev/null || true
}

OC="$WORK/home/.openclaw"
MEM="$OC/memory"

# Fixture: old orphan inside the sweep's own tree (must be removed) ...
aged "$MEM/idx.sqlite.tmp" 120
# ... and the same kind of file inside plugin-captures under memory (must
# survive: the prune guard, not the scope, is what protects it).
CAPDIR="$MEM/tmp/plugin-captures/c3ecc191-captures/openclaw-plugin-build-abc"
aged "$CAPDIR/idx.sqlite.tmp" 120
aged "$CAPDIR/index.js" 120

HOME="$WORK/home" OC_TMP_MIN_AGE_MIN=60 bash "$SWEEP" >/dev/null 2>&1
RC=$?
[ "$RC" -eq 0 ] && pass "sweep exits 0 (rc=$RC)" || fail "sweep rc=$RC"

[ ! -e "$MEM/idx.sqlite.tmp" ] && pass "orphan in memory dir swept" || fail "memory orphan survived"
[ -e "$CAPDIR/idx.sqlite.tmp" ] && pass "plugin-captures orphan survives" || fail "plugin-captures/idx.sqlite.tmp deleted"
[ -e "$CAPDIR/index.js" ] && pass "plugin-captures content survives" || fail "plugin-captures/index.js deleted"

echo ""; echo "=== SUMMARY  PASS $PASS  FAIL $FAIL ==="
[ "$FAIL" -gt 0 ] && exit 1
echo "PASS: all checks pass"; exit 0
