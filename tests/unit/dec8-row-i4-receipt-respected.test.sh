#!/usr/bin/env bash
# ROW I4 — "Repairs, installs and the lock all respect the receipt."
#
# The audit's exact gap (P2#5/P2#6/P3#20/P3#22/P3#23, UNVERIFIED): "code
# installed and tested; needs a box whose flag is false and that holds a
# receipt." This test builds exactly that box — a VALID build-state whose
# interviewComplete was rewritten to false beside a create-only completion
# receipt — and asserts every surface repairs from the receipt:
#
#   R1 backfill-build-state.py : flag false + receipt + all gate fields already
#      present -> the file is written with interviewComplete true naming the
#      receipt (main: announces the heal, writes nothing, flag stays false)
#   R2 u126-remediate.sh --apply       : same fixture -> flag true
#   R3 fleet-audit-remediate.sh --apply: same fixture -> flag true
#   R4 the lock: run-full-install.sh heals BEFORE its first flag read
#      (_lock_ic= in lock-assert), not only before the interview gate
#   R5 controls: no receipt -> flag stays false on all three; flag already
#      true -> bytes untouched (no repair needed is not a rewrite)
#
# Every case runs under its own mktemp under the lane's TMPDIR. No network.
set -uo pipefail
P="[row-i4]"; PASS=0; FAIL=0
pass() { PASS=$((PASS + 1)); echo "$P PASS: $*"; }
fail() { FAIL=$((FAIL + 1)); echo "$P FAIL: $*" >&2; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKFILL="$ROOT/23-ai-workforce-blueprint/scripts/backfill-build-state.py"
U126="$ROOT/scripts/u126-remediate.sh"
FLEET="$ROOT/scripts/fleet-audit-remediate.sh"
INSTALL="$ROOT/32-command-center-setup/scripts/run-full-install.sh"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/row-i4.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT
PY=""
for candidate in "$(command -v python3 2>/dev/null)" /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  [[ -n "$candidate" && -x "$candidate" ]] || continue
  if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$candidate"; break
  fi
done
[[ -n "$PY" ]] || { echo "$P SKIP: no python3 >= 3.10"; exit 0; }

# A finished box: valid v2 state, flag REWRITTEN to false, every gate field the
# backfill looks at already set (so only a heal can make it write), and the
# create-only receipt written by the shipped module.
make_box() {  # $1 home, $2 receipt? (yes|no)
  local home="$1" want="$2"
  mkdir -p "$home/.openclaw/workspace/company-discovery"
  cat > "$home/.openclaw/workspace/.workforce-build-state.json" <<'EOF'
{"schemaVersion":2,"interviewComplete":false,"departments":{},
 "sopLibraryStatus":"done","roleLibraryStatus":"done",
 "commsAutomationStatus":"not-applicable",
 "canonicalReconciliation":{"status":"reconciled","decisions":{},"autoIncluded":[]},
 "buildCompletedAt":"2026-06-14T12:00:00Z"}
EOF
  if [[ "$want" == "yes" ]]; then
    HOME="$home" "$PY" -I - "$ROOT" "$home/.openclaw/workspace" <<'PYEOF' >/dev/null 2>&1
import sys
repo, workspace = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/scripts")
from interview_receipt import write
write("web", evidence={"questionCount": 24}, quality_verdict="pass",
      company_name="Fixture Client", workspace=workspace,
      state_path=workspace + "/.workforce-build-state.json")
PYEOF
  fi
}

flag_and_receipt() {  # $1 state -> "True|<path>" or "False|"
  "$PY" -I - "$1" <<'PYEOF' 2>/dev/null
import json, sys
d = json.load(open(sys.argv[1]))
print("%s|%s" % (d.get("interviewComplete"), d.get("interviewCompletionReceipt") or ""))
PYEOF
}

echo "=== dec8-row-i4-receipt-respected.test.sh ==="

# --- R1: backfill-build-state.py writes the heal it announces ----------------
home="$TMP/r1"; make_box "$home" yes
state="$home/.openclaw/workspace/.workforce-build-state.json"
HOME="$home" "$PY" -I "$BACKFILL" >"$TMP/r1.log" 2>&1
out="$(flag_and_receipt "$state")"
if [[ "$out" == True\|*interview-completion-receipt.json ]]; then
  pass "R1 backfill-build-state: flag false + receipt -> file says complete and names the receipt"
else
  fail "R1 backfill-build-state: state is ${out:-<unreadable>} (log: $(tail -1 "$TMP/r1.log"))"
fi

# --- R2: u126-remediate.sh ---------------------------------------------------
home="$TMP/r2"; make_box "$home" yes
state="$home/.openclaw/workspace/.workforce-build-state.json"
HOME="$home" timeout 120 bash "$U126" --apply >"$TMP/r2.log" 2>&1
out="$(flag_and_receipt "$state")"
if [[ "$out" == True\|*interview-completion-receipt.json ]]; then
  pass "R2 u126-remediate: valid file + flag false + receipt -> repaired"
else
  fail "R2 u126-remediate: state is ${out:-<unreadable>} (F6: $(grep 'F6' "$TMP/r2.log" | head -2 | tr '\n' ' '))"
fi

# --- R3: fleet-audit-remediate.sh -------------------------------------------
home="$TMP/r3"; make_box "$home" yes
state="$home/.openclaw/workspace/.workforce-build-state.json"
HOME="$home" timeout 120 bash "$FLEET" --apply >"$TMP/r3.log" 2>&1
out="$(flag_and_receipt "$state")"
if [[ "$out" == True\|*interview-completion-receipt.json ]]; then
  pass "R3 fleet-audit-remediate: valid file + flag false + receipt -> repaired"
else
  fail "R3 fleet-audit-remediate: state is ${out:-<unreadable>} (F6: $(grep 'F6' "$TMP/r3.log" | head -2 | tr '\n' ' '))"
fi

# --- R4: the lock heals before it reads -------------------------------------
lock_start="$(grep -n '^# ---- lock-assert' "$INSTALL" | head -1 | cut -d: -f1)"
lock_read="$(grep -n "_lock_ic=\"\$(state_get" "$INSTALL" | head -1 | cut -d: -f1)"
heal_first="$(grep -n 'interview_heal_from_receipt;' "$INSTALL" | head -1 | cut -d: -f1)"
if [[ -n "$lock_start" && -n "$lock_read" && -n "$heal_first" ]] \
   && (( heal_first > lock_start && heal_first < lock_read )); then
  pass "R4 run-full-install: heal runs inside lock-assert before the first flag read ($heal_first < $lock_read)"
else
  fail "R4 run-full-install: heal at ${heal_first:-none}, lock read at ${lock_read:-none} (heal must sit between ${lock_start:-?} and $lock_read)"
fi

# --- R5 controls: no receipt invents nothing -------------------------------
for script in backfill u126 fleet; do
  home="$TMP/r5-$script"; make_box "$home" no
  state="$home/.openclaw/workspace/.workforce-build-state.json"
  case "$script" in
    backfill) HOME="$home" "$PY" -I "$BACKFILL" >/dev/null 2>&1 ;;
    u126)     HOME="$home" timeout 120 bash "$U126" --apply >/dev/null 2>&1 ;;
    fleet)    HOME="$home" timeout 120 bash "$FLEET" --apply >/dev/null 2>&1 ;;
  esac
  out="$(flag_and_receipt "$state")"
  [[ "$out" == False\|* ]] \
    && pass "R5 $script: no receipt -> completion not invented" \
    || fail "R5 $script: no receipt but state says $out"
done

# already true: every surface leaves the bytes exactly as they were.
home="$TMP/r5-true"; make_box "$home" yes
state="$home/.openclaw/workspace/.workforce-build-state.json"
"$PY" -I -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["interviewComplete"]=True; json.dump(d,open(p,"w"),indent=2)' "$state"
before="$(shasum "$state" | cut -d' ' -f1)"
HOME="$home" "$PY" -I "$BACKFILL" >/dev/null 2>&1
HOME="$home" timeout 120 bash "$U126" --apply >/dev/null 2>&1
HOME="$home" timeout 120 bash "$FLEET" --apply >/dev/null 2>&1
after="$(shasum "$state" | cut -d' ' -f1)"
[[ "$before" == "$after" ]] \
  && pass "R5 already-true: no surface rewrote the file" \
  || fail "R5 already-true: file bytes changed ($before -> $after)"

echo "$P RESULT: $PASS passed, $FAIL failed"
[[ "$FAIL" -eq 0 ]]
