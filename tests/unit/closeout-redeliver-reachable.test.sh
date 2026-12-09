#!/usr/bin/env bash
# tests/unit/closeout-redeliver-reachable.test.sh
# ─────────────────────────────────────────────────────────────────────────────
# Order L7: "Clients who never got their celebration can be sent it."
#
# `run-closeout.sh --redeliver` existed and its acceptance fixture passed
# (test-closeout-fin-a-delivery.sh C4/C7), but NOTHING ever passed the flag:
# fleet-sweep-closeouts.sh --apply invoked run-closeout.sh bare, locally and
# over SSH. So per-client redelivery was hand-SSH only — the order was not
# reachable by any tool.
#
# This test copies the REAL fleet-sweep-closeouts.sh into a sandbox beside a
# STUB run-closeout.sh that records its argv, then asserts:
#   R1  --apply --redeliver --local passes --redeliver to run-closeout.sh
#   R2  --apply --local WITHOUT --redeliver passes nothing (no accidental sends)
#   R3  dry run with --redeliver sends nothing (stub never invoked) and still
#       reports the box incomplete (rc=2)
#   R4  MUT: with the passthrough line removed R1 goes red (non-vacuous)
#   R5  fleet mode: the SSH remote command carries --redeliver
#   R6  an unknown flag still exits 1 (the parser was extended, not loosened)
#
# Hermetic: fake $HOME with a fake .openclaw root, a fake `ssh` on PATH, no
# network, no real client box, no openclaw binary. The real run-closeout.sh is
# NEVER executed. bash 3.2-safe (macOS system bash).
# Exit 0 = all pass, 1 = one or more failed.
# ─────────────────────────────────────────────────────────────────────────────

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SWEEP_SRC="$REPO_ROOT/37-zhc-closeout/scripts/fleet-sweep-closeouts.sh"

PASS=0; FAIL=0
pass() { printf '  PASS: %s\n' "$1"; PASS=$((PASS+1)); }
fail() { printf '  FAIL: %s\n' "$1"; FAIL=$((FAIL+1)); }

echo "=== closeout-redeliver-reachable.test.sh ==="

[[ -f "$SWEEP_SRC" ]] || { echo "FAIL: missing $SWEEP_SRC"; exit 1; }
bash -n "$SWEEP_SRC" && pass "0a: fleet-sweep-closeouts.sh is bash -n clean" \
                     || { fail "0a: syntax error"; exit 1; }

if [[ -d /data/.openclaw ]]; then
  echo "!! SKIPPED: /data/.openclaw exists on this host — cannot guarantee isolation"
  exit 0
fi

SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/l7-redeliver.XXXXXX")" || exit 2
trap 'rm -rf "$SANDBOX" 2>/dev/null || true' EXIT

# ---- the sandboxed tool: the real sweep, beside a stub run-closeout.sh -------
# The sweep invokes "$SCRIPT_DIR/run-closeout.sh" — its OWN directory — so the
# copy is what routes its call to the stub and keeps the real script unused.
mk_tool() { # $1 = tool dir; echoes nothing
  mkdir -p "$1"
  cp "$SWEEP_SRC" "$1/fleet-sweep-closeouts.sh"
  cat > "$1/run-closeout.sh" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${L7_ARGV_LOG:?stub needs L7_ARGV_LOG}"
STUB
  chmod +x "$1/run-closeout.sh"
}

# ---- fake box ---------------------------------------------------------------
# $1 = name; builds $SANDBOX/<name>/home with a fake .openclaw root and an
# incomplete closeout (build done, celebration never sent).
mkbox() {
  local h="$SANDBOX/$1"
  mkdir -p "$h/home/.openclaw/workspace" "$h/home/.openclaw/skills" "$h/bin"
  cat > "$h/home/.openclaw/workspace/.workforce-build-state.json" <<'STATE'
{"version":1,"interviewComplete":true,"buildCompletedAt":"2026-06-01T00:00:00Z","closeoutStatus":"generating","companyName":"TestCo","closeoutDeliverables":{}}
STATE
  : > "$h/argv.log"
  printf '%s' "$h"
}

TOOL="$SANDBOX/tool"
mk_tool "$TOOL"

# $1 = box, rest = sweep args
run_sweep() {
  local h="$1"; shift
  HOME="$h/home" L7_ARGV_LOG="$h/argv.log" \
    bash "$TOOL/fleet-sweep-closeouts.sh" "$@" >"$h/out.log" 2>&1
}

# ---- R1: --apply --redeliver --local passes the flag -----------------------
B1="$(mkbox r1)"
run_sweep "$B1" --local --apply --redeliver || true
[[ "$(cat "$B1/argv.log")" == "--redeliver" ]] \
  && pass "R1 --apply --redeliver --local passed --redeliver to run-closeout.sh" \
  || fail "R1 run-closeout.sh got '$(cat "$B1/argv.log")' (expected --redeliver)"

# ---- R2: plain --apply passes nothing --------------------------------------
B2="$(mkbox r2)"
run_sweep "$B2" --local --apply || true
[[ -s "$B2/out.log" ]] && grep -q "invoking run-closeout.sh" "$B2/out.log" \
  && pass "R2a plain --apply did invoke run-closeout.sh (R2 is not vacuous)" \
  || fail "R2a plain --apply never invoked run-closeout.sh"
[[ -z "$(cat "$B2/argv.log")" ]] \
  && pass "R2 plain --apply passed no flag (no accidental redelivery)" \
  || fail "R2 plain --apply passed '$(cat "$B2/argv.log")' (a client could be messaged unasked)"

# ---- R3: dry run with --redeliver sends nothing ----------------------------
B3="$(mkbox r3)"
rc=0; run_sweep "$B3" --local --redeliver || rc=$?
[[ ! -s "$B3/argv.log" ]] \
  && pass "R3 dry-run --redeliver invoked run-closeout.sh zero times (nothing sent)" \
  || fail "R3 dry-run --redeliver invoked run-closeout.sh: '$(cat "$B3/argv.log")'"
[[ "$rc" -eq 2 ]] \
  && pass "R3b dry-run --redeliver still reports the box incomplete (rc=2)" \
  || fail "R3b dry-run returned rc=$rc (expected 2)"
grep -q "dry-run" "$B3/out.log" \
  && pass "R3c dry-run says it would send, in words" \
  || fail "R3c dry-run did not say 'dry-run'"

# ---- R4: mutation proof — remove the passthrough, R1 must go red ------------
MUT_TOOL="$SANDBOX/mut-tool"
mk_tool "$MUT_TOOL"
# shellcheck disable=SC2016
sed 's|^    \[\[ "\$REDELIVER" -eq 1 \]\] && _rd_flag="--redeliver"$|    # MUTATED: passthrough removed|' \
  "$SWEEP_SRC" > "$MUT_TOOL/fleet-sweep-closeouts.sh"
if diff -q "$SWEEP_SRC" "$MUT_TOOL/fleet-sweep-closeouts.sh" >/dev/null 2>&1; then
  fail "R4 could not mutate the file (passthrough line not found verbatim) — R1 may be vacuous"
else
  B4="$(mkbox r4)"
  HOME="$B4/home" L7_ARGV_LOG="$B4/argv.log" \
    bash "$MUT_TOOL/fleet-sweep-closeouts.sh" --local --apply --redeliver >/dev/null 2>&1 || true
  [[ "$(cat "$B4/argv.log")" != "--redeliver" ]] \
    && pass "R4 MUT: with the passthrough removed the flag is NOT passed — R1 is non-vacuous" \
    || fail "R4 MUT: the flag was still passed without the passthrough (R1 would miss a regression)"
fi

# ---- R5: fleet mode builds the SSH command with the flag -------------------
# A fake ssh serves the state fetch; the assertion is on the bash -x trace of
# the eval'd remote command (the exact string the sweep hands to ssh), NOT on
# the fake ssh's argv. Reason: the sweep appends ">> <log> 2>&1" to that
# command and eval's it, so the redirect is parsed LOCALLY. With a sandbox path
# that contains spaces (this drive's name does) that redirect is ambiguous and
# the apply never reaches ssh — a pre-existing quirk of this path, absent on
# production roots (the container's /data/.openclaw and a Mac home dir), and
# NOT this order's bug.
# The trace prints the fully expanded command before the redirect fails, which
# is exactly what we need to prove.
B5="$SANDBOX/r5"
mkdir -p "$B5/home/.openclaw/workspace" "$B5/bin"
cat > "$B5/bin/ssh" <<'SSHSTUB'
#!/usr/bin/env bash
case "$*" in
  *".workforce-build-state.json"*)
    printf '%s' '{"version":1,"interviewComplete":true,"buildCompletedAt":"2026-06-01T00:00:00Z","closeoutStatus":"generating","closeoutDeliverables":{}}' ;;
esac
exit 0
SSHSTUB
chmod +x "$B5/bin/ssh"
printf '[{"name":"client-a","platform":"mac","ssh_target":"fake"}]' > "$B5/boxes.json"
PATH="$B5/bin:$PATH" HOME="$B5/home" bash -x "$TOOL/fleet-sweep-closeouts.sh" \
  --boxes-file "$B5/boxes.json" --apply --redeliver >"$B5/out.log" 2>"$B5/trace.log" || true
grep -q 'run-closeout\.sh --redeliver' "$B5/trace.log" \
  && pass "R5 fleet mode: the expanded SSH remote command carries --redeliver" \
  || fail "R5 fleet mode: no 'run-closeout.sh --redeliver' in the built SSH command"

# ---- R5c: fleet mode WITHOUT --redeliver builds a bare command -------------
printf '[{"name":"client-a","platform":"mac","ssh_target":"fake"}]' > "$B5/boxes2.json"
PATH="$B5/bin:$PATH" HOME="$B5/home" bash -x "$TOOL/fleet-sweep-closeouts.sh" \
  --boxes-file "$B5/boxes2.json" --apply >"$B5/out2.log" 2>"$B5/trace2.log" || true
if grep -q 'run-closeout\.sh --redeliver' "$B5/trace2.log"; then
  fail "R5c fleet mode without --redeliver still built a --redeliver command"
else
  pass "R5c fleet mode without --redeliver builds a bare command (no unasked sends)"
fi

# ---- R6: flag parsing was extended, not loosened ---------------------------
rc=0; HOME="$B5/home" bash "$TOOL/fleet-sweep-closeouts.sh" --not-a-flag >/dev/null 2>&1 || rc=$?
[[ "$rc" -eq 1 ]] \
  && pass "R6 an unknown flag still exits 1 (parse not loosened)" \
  || fail "R6 unknown flag exited $rc (expected 1)"

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ "$FAIL" -eq 0 ]] || exit 1
exit 0
