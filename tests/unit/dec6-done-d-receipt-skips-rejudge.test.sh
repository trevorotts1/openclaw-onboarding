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
#   5. The heal call actually runs: both callers invoke
#      backfill-interview-receipt.py with only flags its parser accepts, and the
#      flag really ends up true afterwards.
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

# --- 5. the heal call actually runs (supervisor-QC 2026-12-06) ------------------
# The supervisor QC reproduced rc=2: both callers used to pass a flag the healer's
# argparse rejects, so the heal never ran and a lost interviewComplete flag stayed
# lost. Two proofs here: (a) each call site passes only flags the parser accepts,
# executed for real on a fixture state; (b) the healed flag is really true after.
BACKFILL="$ROOT/23-ai-workforce-blueprint/scripts/backfill-interview-receipt.py"
HEALH="$TMP/heal"
mkdir -p "$HEALH/scripts" "$HEALH/23-ai-workforce-blueprint/scripts" \
         "$HEALH/32-command-center-setup" "$HEALH/workspace"
# The real backfill (it is THIS repo's file, not DONE-A's) imports
# interview_receipt from scripts/ and workforce_state from beside itself; the
# deadline runner comes from scripts/, exactly as on a box.
cp "$BACKFILL" "$HEALH/23-ai-workforce-blueprint/scripts/"
cp "$ROOT/23-ai-workforce-blueprint/scripts/workforce_state.py" "$HEALH/23-ai-workforce-blueprint/scripts/"
cp "$ROOT/scripts/interview_receipt.py" "$HEALH/scripts/"
cp "$ROOT/scripts/run-with-deadline.py" "$HEALH/scripts/"
heal_fixture_state="$HEALH/workspace/.workforce-build-state.json"
heal_receipt_dir="$HEALH/workspace/company-discovery"
# A receipt on disk (as if a completion was accepted, then the flag rewritten).
# The real receipt module's read() is what the healer consults; no stub here.
mkdir -p "$heal_receipt_dir"
cat > "$heal_receipt_dir/interview-completion-receipt.json" <<'JSON'
{"version": 1, "when": "2026-01-01T00:00:00Z", "how": "backfill",
 "evidence": {"note": "fixture for the heal test"}, "qualityVerdict": "pass",
 "companyName": "Heal Fixture Co"}
JSON

# 5a. the installer call. The scratch script carries the REAL dd_bounded and
#     interview_heal_from_receipt extracted from run-full-install.sh, so the
#     argv the heal line runs is exercised for real, through the deadline runner.
SCR5A="$TMP/heal-installer.sh"
{
  echo 'log() { :; }'
  awk '/^dd_bounded\(\)/,/^}$/' "$RFI"
  awk '/^interview_heal_from_receipt\(\)/,/^}$/' "$RFI"
  printf '%s\n' \
    'STATE_FILE="$1"; SKILL_DIR="$2"; LOG_FILE="$3"' \
    'WORKFORCE_PYTHON="$(command -v python3)"' \
    'interview_heal_from_receipt'
} > "$SCR5A"
echo '{"interviewComplete": false, "companyName": "Heal Fixture Co"}' > "$heal_fixture_state"
out="$(timeout 120 env HOME="$TMP/home" bash "$SCR5A" \
  "$heal_fixture_state" "$HEALH/32-command-center-setup" "$TMP/heal-install.log" 2>&1)"; rc=$?
flag_now="$(jq -r '.interviewComplete // false' "$heal_fixture_state")"
if [[ "$rc" -eq 0 && "$flag_now" == "true" ]]; then
  pass "installer heal: backfill ran under the flags its parser accepts and the flag became true (rc=$rc)"
else
  fail "installer heal: rc=$rc flag=$flag_now out=$(head -3 <<<"$out")"
fi

# 5b. the resume cron call, same way against a fresh flag: the REAL _dd_bounded
#     and the REAL heal lines extracted from resume-workforce-build.sh.
SCR5B="$TMP/heal-resume.sh"
{
  echo 'log() { :; }'
  # the extracted backfill block is LIVE code, not a definition: it must see
  # its variables when it runs, so they are set before it is extracted here.
  printf '%s\n' \
    'STATE_FILE="$1"; SCRIPT_DIR="$2"; OC_ROOT="$3"; LOG_FILE="$4"' \
    'WORKFORCE_PYTHON="$(command -v python3)"'
  awk '/^_dd_bounded\(\)/,/^}$/' "$RESUME"
  sed -n '/^_DD_BACKFILL=""$/,/^fi$/p' "$RESUME"
} > "$SCR5B"
echo '{"interviewComplete": false, "companyName": "Heal Fixture Co"}' > "$heal_fixture_state"
out2="$(timeout 120 env HOME="$TMP/home" bash "$SCR5B" \
  "$heal_fixture_state" "$HEALH/23-ai-workforce-blueprint/scripts" "$HEALH" "$TMP/heal-resume.log" 2>&1)"; rc2=$?
flag_now2="$(jq -r '.interviewComplete // false' "$heal_fixture_state")"
if [[ "$rc2" -eq 0 && "$flag_now2" == "true" ]]; then
  pass "resume heal: backfill ran under the flags its parser accepts and the flag became true (rc=$rc2)"
else
  fail "resume heal: rc=$rc2 flag=$flag_now2 out=$(head -3 <<<"$out2")"
fi

# 5c. the receipt is really what healed it: without one, the flag stays false.
echo '{"interviewComplete": false, "companyName": "Heal Fixture Co"}' > "$heal_fixture_state"
rm -f "$heal_receipt_dir/interview-completion-receipt.json"
timeout 120 env HOME="$TMP/home" python3 -I "$BACKFILL" --state "$heal_fixture_state" \
  --workspace "$HEALH/workspace" >/dev/null 2>&1
flag_now3="$(jq -r '.interviewComplete // false' "$heal_fixture_state")"
if [[ "$flag_now3" == "false" ]]; then
  pass "heal is receipt-driven: no receipt, flag stays false (no invention)"
else
  fail "heal invented a flag with no receipt: interviewComplete=$flag_now3"
fi

# 5d. neither caller passes the rejected flag any more (belt and braces over 5a/5b).
if ! grep -q -- '\-\-heal' "$RFI" && ! grep -q -- '\-\-heal' "$RESUME"; then
  pass "call sites: no rejected flag remains in either caller"
else
  fail "call sites: a rejected flag remains in one of the callers"
fi

echo "$P checks: $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]] || exit 1
