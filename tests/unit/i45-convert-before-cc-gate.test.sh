#!/usr/bin/env bash
# Item 45: the Command Center phase 7z ZHE gate must not fail an --update-only refresh on a box the
# converter has not consolidated yet (Cheryl Guidry, Evelyn Bethune openclaw-c54p), but a consolidated
# box that still misses core heads, and a full install, must still fail. Hermetic: extracts the real
# gate block from run-full-install.sh and runs it against a fake prover.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RFI="$ROOT/32-command-center-setup/scripts/run-full-install.sh"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
T="$(mktemp -d "${TMPDIR:-/tmp}/i45.XXXXXX")" || exit 1
trap 'rm -rf "$T"' EXIT

awk '/^# zhe_conversion_pending:/{f=1} f{print} /^# FINAL — Mark commandCenterStatus/{exit}' "$RFI" | sed '$d' > "$T/gate.sh"
grep -q 'fail_install' "$T/gate.sh" || { bad "gate block not found in run-full-install.sh"; exit 1; }

# run_case <name> <prover-rc> <update-only> <state-json|""> <receipt-json|""> -> sets OUT
run_case() {
  local d="$T/$1"; mkdir -p "$d/ws" "$d/skills/32-command-center-setup" "$d/skills/23-ai-workforce-blueprint/scripts"
  printf '#!/usr/bin/env python3\nimport sys\nprint("[FAIL] floor_depts_registered_as_agents" if %s else "OVERALL: PASS")\nsys.exit(%s)\n' "$2" "$2" \
    > "$d/skills/23-ai-workforce-blueprint/scripts/prove-zhe.py"
  [ -n "$4" ] && printf '%s' "$4" > "$d/ws/.workforce-build-state.json" || printf '{}' > "$d/ws/.workforce-build-state.json"
  [ -n "$5" ] && printf '%s' "$5" > "$d/ws/.core-company-convert.receipt.json"
  OUT="$( STATE_FILE="$d/ws/.workforce-build-state.json" SKILL_DIR="$d/skills/32-command-center-setup" \
    OC_ROOT="$d" UPDATE_ONLY="$3" LOG_FILE="$d/log" HOME="$d" bash -c '
      log(){ echo "LOG $1 $2"; }; now_iso(){ echo now; }
      state_set(){ jq "$1" "$STATE_FILE" > "$STATE_FILE.n" && mv "$STATE_FILE.n" "$STATE_FILE"; }
      fail_install(){ echo "FAIL_INSTALL $1"; }
      . "'"$T"'/gate.sh"' 2>&1 )"
}
CONV='{"rosterModel":"core-v1","coreCompanyPhase":"retired"}'
REC='{"completed":true}'

run_case cheryl 1 true "" ""
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q DEFERRED <<<"$OUT"; } && ok "unconverted box (no marker), update-only: gate deferred" || bad "cheryl: $OUT"
run_case evelyn 1 true '{"rosterModel":"core-v1","coreCompanyPhase":"added"}' '{"completed":false}'
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q DEFERRED <<<"$OUT"; } && ok "half-converted box (receipt completed=false): gate deferred" || bad "evelyn: $OUT"
run_case real 1 true "$CONV" "$REC"
grep -q FAIL_INSTALL <<<"$OUT" && ok "consolidated box still missing heads: still fails" || bad "real: $OUT"
run_case fresh 1 false "" ""
grep -q FAIL_INSTALL <<<"$OUT" && ok "full install (not update-only) unconverted: still fails" || bad "fresh: $OUT"
run_case green 0 true "" ""
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q 'PASS' <<<"$OUT"; } && ok "prover pass: gate passes" || bad "green: $OUT"
echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
