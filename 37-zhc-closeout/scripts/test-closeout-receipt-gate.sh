#!/usr/bin/env bash
# test-closeout-receipt-gate.sh -- the interview-receipt check in run-closeout.sh
# (_zhc_receipt_ok) must be able to FAIL. Supervisor-QC defect 1 (DEC6 FIN-A):
# the check shelled out to a library with no command line, exited 0 for any
# input, and so passed on every box. Hermetic: real receipt module, temp roots.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$SKILL_DIR/.." && pwd)"
MOD="$REPO_ROOT/scripts/interview_receipt.py"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

[[ -f "$MOD" ]] || { echo "FAIL: receipt module missing at $MOD"; exit 1; }

T="$(mktemp -d "${TMPDIR:-/tmp}/receipt-gate.XXXXXX")" || exit 1
case "$T" in "$HOME/.openclaw"*|/data/.openclaw*) echo "REFUSING: temp folder is inside a real OpenClaw root ($T)"; rm -rf "$T"; exit 1 ;; esac
REAL_BEFORE="$(ls -la "$HOME/.openclaw/.interview-completion-receipt.json" 2>&1 | tail -1)"
trap 'rm -rf "$T"' EXIT
FN="$T/fn.sh"
# Pull the real function text out of run-closeout.sh (not a copy).
sed -n '/^_zhc_receipt_ok() {/,/^}/p' "$SKILL_DIR/scripts/run-closeout.sh" > "$FN"
[[ -s "$FN" ]] || { echo "FAIL: _zhc_receipt_ok not found in run-closeout.sh"; exit 1; }

# run_gate <skill_dir> <oc_root> <state_file>: exit code of the real function.
# HOME is pointed at an empty temp folder for this one call only, so a real
# receipt on the machine running the test can never satisfy the check.
run_gate() {
  ( export HOME="$T/emptyhome" OPENCLAW_ROOT="$2" OC_ROOT="$2"
    unset WORKFORCE_BUILD_STATE_FILE OPENCLAW_WORKSPACE_PATH OPENCLAW_WORKSPACE_ROOT
    SKILL_DIR="$1"; STATE_FILE="$3"
    # shellcheck disable=SC1090
    source "$FN"; _zhc_receipt_ok )
}
mkdir -p "$T/emptyhome"

mk_box() {  # <name>: temp box with a state file, no receipt
  local b="$T/$1"; mkdir -p "$b/workspace"; echo '{}' > "$b/workspace/.workforce-build-state.json"; echo "$b"
}
SKILLS_WITH_MOD="$REPO_ROOT/37-zhc-closeout"   # SKILL_DIR%/* = $REPO_ROOT, which has scripts/interview_receipt.py

echo "== receipt gate =="
# 1. module present, NO receipt -> must refuse (rc != 0)
B=$(mk_box nobox)
run_gate "$SKILLS_WITH_MOD" "$B" "$B/workspace/.workforce-build-state.json"; rc=$?
[[ $rc -ne 0 ]] && pass "no receipt -> check fails (rc=$rc)" || fail "no receipt but check passed (fail-open)"

# 2. module present, receipt written by the real module -> must pass
B=$(mk_box goodbox)
# SAFETY: the writer plants a REAL receipt, which on a client box permanently
# bypasses the interview check. It may only ever write inside $T: HOME and every
# OpenClaw root variable are pointed at temp folders for this call, and the call
# refuses to write unless every path the module would use is inside $T.
write_receipt_in_temp() {  # <box>
  local box="$1"
  env -i PATH="$PATH" HOME="$T/emptyhome" OPENCLAW_ROOT="$box" OC_CONFIG="$box" OC_ROOT="$box" \
    python3 -I -c '
import sys, os
sys.path.insert(0, sys.argv[1]); import interview_receipt as r
tmp = os.path.realpath(sys.argv[4])
paths = list(r.receipt_paths(workspace=sys.argv[2], state_path=sys.argv[3])) + r._every_path(workspace=sys.argv[2], state_path=sys.argv[3])
bad = [str(p) for p in paths if not os.path.realpath(str(p)).startswith(tmp + os.sep)]
if bad:
    sys.stderr.write("REFUSING to write a receipt outside the temp folder: %s\n" % bad); sys.exit(97)
r.write("operator", evidence={"note":"t"}, quality_verdict="pass", company_name="X",
        workspace=sys.argv[2], state_path=sys.argv[3])
' "$REPO_ROOT/scripts" "$box/workspace" "$box/workspace/.workforce-build-state.json" "$T"
}
write_receipt_in_temp "$B" || { echo "FAIL: could not write the temp receipt safely"; exit 1; }
HOME="$T/emptyhome" OPENCLAW_ROOT="$B" run_gate "$SKILLS_WITH_MOD" "$B" "$B/workspace/.workforce-build-state.json"; rc=$?
[[ $rc -eq 0 ]] && pass "good receipt -> check passes" || fail "good receipt rejected (rc=$rc)"

# 3. corrupt / empty receipt -> must refuse
B=$(mk_box badbox); mkdir -p "$B/workspace/company-discovery"
echo 'not json' > "$B/workspace/company-discovery/interview-completion-receipt.json"
run_gate "$SKILLS_WITH_MOD" "$B" "$B/workspace/.workforce-build-state.json"; rc=$?
[[ $rc -ne 0 ]] && pass "corrupt receipt -> check fails" || fail "corrupt receipt passed"
echo '{}' > "$B/workspace/company-discovery/interview-completion-receipt.json"
run_gate "$SKILLS_WITH_MOD" "$B" "$B/workspace/.workforce-build-state.json"; rc=$?
[[ $rc -ne 0 ]] && pass "empty-object receipt -> check fails" || fail "empty receipt passed"

# 4. module not installed -> must refuse
B=$(mk_box nomod); mkdir -p "$T/fakeskills/37-zhc-closeout"
run_gate "$T/fakeskills/37-zhc-closeout" "$B" "$B/workspace/.workforce-build-state.json"; rc=$?
[[ $rc -ne 0 ]] && pass "module absent -> check fails" || fail "module absent but check passed"

# 5. mutation: the OLD invocation (library run as a script) passes with no receipt,
#    proving cases 1/3 discriminate and would have caught the defect.
B=$(mk_box mutbox)
HOME="$T/emptyhome" OPENCLAW_ROOT="$B" python3 -I "$MOD" exists "$B/workspace/.workforce-build-state.json" >/dev/null 2>&1; rc=$?
[[ $rc -eq 0 ]] && pass "MUT: old 'python3 module exists' form passes with no receipt (the defect)" \
                || fail "MUT: old form no longer fail-open; revisit this test (rc=$rc)"

# The run must not have created or changed a receipt in the real OpenClaw folder.
REAL_AFTER="$(ls -la "$HOME/.openclaw/.interview-completion-receipt.json" 2>&1 | tail -1)"
[[ "$REAL_BEFORE" == "$REAL_AFTER" ]] && pass "no receipt was written outside the temp folder" || fail "the REAL OpenClaw folder's receipt changed during the test"
echo "receipt gate: $PASS pass, $FAIL fail"
[[ $FAIL -eq 0 ]]
