#!/usr/bin/env bash
# dec6-done-d-receipt-skips-rejudge.test.sh - DONE-D.
#
# THE RULE: a completion receipt means the interview is finished, so nothing may
# re-judge it. Four things must hold:
#
#   1. run-full-install.sh : heal BEFORE the first flag read; a receipt replaces
#                            the quality re-check; a pending dashboard login is
#                            recorded, never an exit.
#   2. resume-workforce-build.sh : heal first; a receipt skips the QC re-check.
#   3. apply-standard-placeholder.py : a receipt makes the placeholder ineligible.
#   4. Both readers answer correctly when the receipt module is present, and fall
#      back to today's rules when it is absent (DONE-A may not have landed).
#
# DONE-A owns interview_receipt.py and it is NOT on main yet, so the behaviour
# cases use a stub module that offers the same two functions the real one does
# (exists/read). That tests THIS unit's contract without borrowing DONE-A's
# unmerged file, which is also how the two units stay independent.
#
# Fails before the change (none of the three files know what a receipt is) and
# passes after. Every case runs under its own mktemp HOME; no network.
set -uo pipefail
P="[dec6-done-d]"; PASS=0; FAIL=0
pass() { PASS=$((PASS + 1)); echo "$P PASS: $*"; }
fail() { FAIL=$((FAIL + 1)); echo "$P FAIL: $*" >&2; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RFI="$ROOT/32-command-center-setup/scripts/run-full-install.sh"
RESUME="$ROOT/23-ai-workforce-blueprint/scripts/resume-workforce-build.sh"
PLACEHOLDER="$ROOT/23-ai-workforce-blueprint/scripts/apply-standard-placeholder.py"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home"; mkdir -p "$HOME"
command -v jq >/dev/null 2>&1 || { echo "$P FATAL: jq not on PATH" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "$P FATAL: python3 not on PATH" >&2; exit 1; }

# --- 1. the installer knows what a receipt is, and heals before the first read --
# The gate's first flag read is the `if [[ ... state_get '.interviewComplete' ...`
# line. Healing must come textually before it, and only when a state file exists.
heal_line="$(grep -n 'interview_heal_from_receipt;' "$RFI" | head -1 | cut -d: -f1)"
# The first place an UPDATE reads the flag is inside the interview gate itself
# (the `INTERVIEW_COMPLETE=$(state_get ...)` pre-check), not the earlier
# full-install lock-assert — that one runs in both modes and is not the gate.
first_read="$(grep -n 'INTERVIEW_COMPLETE=$(state_get' "$RFI" | head -1 | cut -d: -f1)"
if [[ -n "$heal_line" && -n "$first_read" ]] && (( heal_line < first_read )); then
  pass "run-full-install: heal is called before the first interviewComplete read ($heal_line < $first_read)"
else
  fail "run-full-install: heal not before the first flag read (heal=$heal_line first_read=$first_read)"
fi
grep -q 'interview_receipt_present' "$RFI" \
  && pass "run-full-install: has a receipt reader" \
  || fail "run-full-install: no receipt reader"
grep -q 'receipt present — skipping the interview quality re-check' "$RFI" \
  && pass "run-full-install: a receipt replaces the quality re-check" \
  || fail "run-full-install: a receipt does not replace the quality re-check"

# The dashboard-login branch records and continues instead of exiting 8.
block="$(awk '/DONE-D \(installer half of LINK-1\)/,/^    fi$/' "$RFI")"
if [[ -n "$block" ]] && ! grep -q '^      exit 8$' <<<"$block"; then
  pass "run-full-install: a pending dashboard login is recorded, not an exit"
else
  fail "run-full-install: the dashboard-login branch still exits 8"
fi
grep -q 'dashboardLogin = "pending-operator"' "$RFI" \
  && pass "run-full-install: records dashboardLogin=pending-operator" \
  || fail "run-full-install: does not record dashboardLogin"

# --- 2. the resume cron heals first, then skips the re-check on a receipt ------
r_heal="$(grep -n 'backfill-interview-receipt.py' "$RESUME" | head -1 | cut -d: -f1)"
r_read="$(grep -n "interview_complete=\$(jq -r '.interviewComplete" "$RESUME" | head -1 | cut -d: -f1)"
if [[ -n "$r_heal" && -n "$r_read" ]] && (( r_heal < r_read )); then
  pass "resume: heal runs before the flag read ($r_heal < $r_read)"
else
  fail "resume: heal not before the flag read (heal=$r_heal read=$r_read)"
fi
grep -q 'completion receipt present - skipping the interview quality re-check' "$RESUME" \
  && pass "resume: a receipt skips the QC re-check" \
  || fail "resume: a receipt does not skip the QC re-check"

# --- 3. the placeholder refuses to apply over a finished interview -------------
grep -q 'receipt_present(state_path)' "$PLACEHOLDER" \
  && pass "placeholder: asks about a receipt" \
  || fail "placeholder: never asks about a receipt"
grep -q 'INELIGIBLE INTERVIEW_COMPLETE_RECEIPT' "$PLACEHOLDER" \
  && pass "placeholder: a receipt is an ineligibility" \
  || fail "placeholder: a receipt is not an ineligibility"

# --- 4. BEHAVIOUR, against a stub receipt module -------------------------------
# The stub is the real module's shipped contract: exists(state_path=..) answers
# whether either copy of the receipt is on disk.
BEH="$TMP/beh"
mkdir -p "$BEH/scripts" "$BEH/23-ai-workforce-blueprint/scripts" "$BEH/32-command-center-setup" \
         "$BEH/workspace/company-discovery"
cat > "$BEH/scripts/interview_receipt.py" <<'PYSTUB'
from pathlib import Path
import json
NAME = "interview-completion-receipt.json"
ROOT = ".interview-completion-receipt.json"
def _candidates(state_path=None):
    out = []
    if state_path:
        out.append(Path(state_path).parent / "company-discovery" / NAME)
    out.append(Path.home() / ".openclaw" / ROOT)
    return out
def read(state_path=None):
    for path in _candidates(state_path):
        try:
            if path.is_file():
                return json.loads(path.read_text())
        except (OSError, ValueError):
            continue
    return None
def exists(state_path=None):
    return read(state_path=state_path) is not None
PYSTUB
cp "$PLACEHOLDER" "$BEH/23-ai-workforce-blueprint/scripts/"
# run() loads its two helpers before eligibility, so the fixture carries them.
cp "$ROOT/23-ai-workforce-blueprint/scripts/set-company-name.py" "$BEH/23-ai-workforce-blueprint/scripts/" 2>/dev/null || true
cp "$ROOT/23-ai-workforce-blueprint/scripts/workforce_state.py" "$BEH/23-ai-workforce-blueprint/scripts/" 2>/dev/null || true
echo '{"interviewComplete": false, "companyName": "Fixture Co"}' \
  > "$BEH/workspace/.workforce-build-state.json"

# 4a. WITH a receipt: the placeholder must be ineligible.
cat > "$BEH/workspace/company-discovery/interview-completion-receipt.json" <<'JSON'
{"version": 1, "when": "2026-01-01T00:00:00Z", "how": "web",
 "evidence": {"note": "fixture"}, "qualityVerdict": "pass", "companyName": "Fixture Co"}
JSON
out="$(timeout 60 env HOME="$TMP/home" python3 -I "$BEH/23-ai-workforce-blueprint/scripts/apply-standard-placeholder.py" \
        --auto --force --json --build-state-file "$BEH/workspace/.workforce-build-state.json" \
        --oc-root "$BEH" 2>&1)"; rc=$?
if grep -q 'INELIGIBLE INTERVIEW_COMPLETE_RECEIPT' <<<"$out"; then
  pass "placeholder behaviour: a receipt blocks the placeholder (rc=$rc)"
else
  fail "placeholder behaviour: a receipt did NOT block the placeholder (rc=$rc): $(head -3 <<<"$out")"
fi

# 4b. WITHOUT a receipt: the placeholder must fall back to today's rules.
rm -f "$BEH/workspace/company-discovery/interview-completion-receipt.json"
out="$(timeout 60 env HOME="$TMP/home" python3 -I "$BEH/23-ai-workforce-blueprint/scripts/apply-standard-placeholder.py" \
        --auto --force --json --build-state-file "$BEH/workspace/.workforce-build-state.json" \
        --oc-root "$BEH" 2>&1)"; rc=$?
if grep -q 'INELIGIBLE INTERVIEW_COMPLETE_RECEIPT' <<<"$out"; then
  fail "placeholder behaviour: no receipt still answered INELIGIBLE_RECEIPT"
else
  pass "placeholder behaviour: no receipt falls back to today's rules (rc=$rc)"
fi

# 4c. The installer's own reader, driven for real (with the deadline helper it
# calls — the reader is only meaningful with its dependency present).
reader() { # reader <state path> -> exit 0 when a receipt is present
  timeout 60 env HOME="$TMP/home" WORKFORCE_PYTHON="$(command -v python3)" \
    bash -c '
      log() { :; }
      STATE_FILE="$1"; SKILL_DIR="$2"
      '"$(awk '/^dd_bounded\(\)/,/^}$/' "$RFI")"'
      '"$(awk '/^interview_receipt_present\(\)/,/^}$/' "$RFI")"'
      interview_receipt_present' _ "$1" "$BEH/32-command-center-setup"
}
reader "$BEH/workspace/.workforce-build-state.json" \
  && fail "installer reader: no receipt still read PRESENT" \
  || pass "installer reader: no receipt reads ABSENT (today's rules)"
cat > "$BEH/workspace/company-discovery/interview-completion-receipt.json" <<'JSON'
{"version": 1, "when": "2026-01-01T00:00:00Z", "how": "web",
 "evidence": {"note": "fixture"}, "qualityVerdict": "pass", "companyName": "Fixture Co"}
JSON
reader "$BEH/workspace/.workforce-build-state.json" \
  && pass "installer reader: a receipt under company-discovery reads PRESENT" \
  || fail "installer reader: a receipt under company-discovery read ABSENT"

echo "$P checks: $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]] || exit 1
