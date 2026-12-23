#!/usr/bin/env bash
# K7 guard: retired-folder catch-up must run BEFORE the content-current
# GHL exit decides the code, and must survive a completed=false receipt.
#
# ORDER (diagnosis at pin 937c58a20): _content_current_exit ran
# wire_ghl_mcp then exited 0/2 with NO converter call, and
# _c8_convert_before_gate_exit only fires in the full pass. A
# stamp-current box with pending receipt-retired shaped folders
# therefore never archived them. Fix: _oc_catchup_before_ghl_exit
# (catch-up first, then the one convert step once nothing is pending -- U35) runs first inside
# _content_current_exit; its failure is recorded loud via _OC_CC_STATUS
# + oc_run_warn and never masks the GHL verdict (exit 2 iff
# GHL_MCP_RUNTIME_FATAL, else frontdoor/0) -- mirroring the full pass,
# where a failed catch-up is a recorded warning and the existing
# _CC_CONVERT_FATAL latch at the WS20 site carries the verdict.
#
# RECEIPT-GATE: _oc_already_converted requires completed==True, so a
# client-shaped receipt (completed=false, marker retired) read
# already=no AND half=no and the k6 yields (already AND due) never
# fired. do_catchup_retired needs no completed flag. Fix: yield sites
# (oc_convert_core_company, oc_dec8_core_company_step) additionally
# yield on _oc_catchup_pending_with_retired_marker (retired marker +
# converter's own pending list). _oc_already_converted is UNCHANGED.
# dec8 apply seam: catch-up-due now branches BEFORE the plan to
# --phase catchup-retired via the one shared runner instead of
# relying on a plan word the add|retire|convert seam could not name.
#
# Fixtures (temp only, stub gateway via shared CORE-09 fixture):
#  (a) stamp-current exit + GHL-fatal stub + pending + completed=False
#      => catch-up archives BEFORE exit 2; rc still 2 (GHL-driven);
#      folder archived + .moved-at stamp.
#  (b) stamp-current exit + pending + completed=True, GHL ok
#      => catch-up archives, rc 0.
#  (c) no pending => skip unchanged, zero converter --apply calls.
#  (d) half-converted (marker NOT retired) => existing convert path
#      unchanged (plan+convert, never catchup-retired).
#  (e) oc_convert_core_company dead zone: completed=False + retired
#      marker + pending => catchup-retired branch first (U35: the plan follows once nothing is pending).
#  (f) oc_dec8_core_company_step dead zone => catchup-retired branch.
# Base 937c58a20 FAIL / head PASS (verbatim in PR body).
set -uo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}" || exit 1

US="$PWD/update-skills.sh"
CONV="$PWD/23-ai-workforce-blueprint/scripts/core-company-convert.py"
test -f "$US" || { echo "k7-catchup-order: FAIL (update-skills.sh missing)"; exit 1; }
test -f "$CONV" || { echo "k7-catchup-order: FAIL (converter missing)"; exit 1; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/k7-catchup-order.XXXXXX")" || exit 1
trap 'rm -rf "$TMP"' EXIT

fail() { echo "k7-catchup-order: FAIL ($1)"; exit 1; }

# --- Build a real consolidated fixture box (shared CORE-09 fixture) -------
FIX="$TMP/fixture.py"
cat > "$FIX" <<'PYEOF'
import json, os, shutil, subprocess, sys
from pathlib import Path
repo, tmp = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo / "23-ai-workforce-blueprint" / "scripts"))
from test_wfc_core09_convert import build_tree  # noqa: E402
stub = tmp / "bin"; stub.mkdir(parents=True)
root = build_tree(tmp / "box" / ".openclaw", stub)
env = dict(os.environ)
env["HOME"] = str(tmp / "box")
env["PATH"] = str(stub) + os.pathsep + env.get("PATH", "")
env["STUB_BOX"] = str(root)
env["STUB_JOBS"] = str(stub / "jobs.json")
proc = subprocess.run([sys.executable, "-I", str(repo / "23-ai-workforce-blueprint/scripts/core-company-convert.py"),
                       "--root", str(root), "--apply", "--phase", "convert"],
                      capture_output=True, text=True, timeout=600, env=env)
print(proc.stdout[-2000:])
if proc.returncode != 0 or "STATUS=consolidated" not in proc.stdout:
    print("FIXTURE CONVERT FAILED rc=%s" % proc.returncode)
    raise SystemExit(1)
print("BOX=%s" % root)
print("STUB=%s" % stub)
PYEOF
FIX_OUT="$(python3 -I "$FIX" "$PWD" "$TMP" 2>&1)" || fail "fixture convert failed: $FIX_OUT"
BOX="$(printf '%s\n' "$FIX_OUT" | sed -n 's/^BOX=//p' | tail -1)"
STUBBIN="$(printf '%s\n' "$FIX_OUT" | sed -n 's/^STUB=//p' | tail -1)"
[ -n "$BOX" ] && [ -d "$BOX" ] || fail "fixture box missing: $FIX_OUT"

victim_of() {
  python3 -I -c "
import json,sys
r=json.load(open(sys.argv[1]))
print([x['id'] for x in r.get('retired') or [] if isinstance(x,dict) and x.get('id')][0])
" "$1/workspace/.core-company-convert.receipt.json" 2>/dev/null
}
VICTIM="$(victim_of "$BOX")" || fail "could not read fixture victim id"
[ -n "$VICTIM" ] || fail "fixture receipt has no retired rows"

# Marker + receipt state the updater probes read. $1=root $2=completed $3=marker_phase
set_state() {
  python3 - "$1" "$2" "$3" <<'PYEOF'
import json, sys
from pathlib import Path
root = Path(sys.argv[1]); completed = sys.argv[2] == "true"; phase = sys.argv[3]
state_p = root / "workspace" / ".workforce-build-state.json"
state = json.loads(state_p.read_text())
state["rosterModel"] = "core-v1"
state["coreCompanyPhase"] = phase
state_p.write_text(json.dumps(state, indent=2))
receipt_p = root / "workspace" / ".core-company-convert.receipt.json"
receipt = json.loads(receipt_p.read_text())
receipt["completed"] = completed
receipt_p.write_text(json.dumps(receipt, indent=2))
PYEOF
}
plant_shaped() {
  local folder="$1/agents/$VICTIM/agent"
  mkdir -p "$folder"
  printf 'leftover agent data\n' > "$folder/keep.txt"
}
assert_archived() {
  test ! -e "$1/agents/$VICTIM" || fail "$2-shaped folder still in agents/ ($3): $4"
  test -d "$1/agents-retired/$VICTIM" || fail "$2 folder not archived ($3): $4"
  test -f "$1/agents-retired/$VICTIM/.moved-at" || fail "$2 archived folder lacks .moved-at ($3): $4"
  test -f "$1/agents-retired/$VICTIM/agent/keep.txt" || fail "$2 archived folder lost contents ($3): $4"
}
fresh_copy() { # $1=dest-dirname
  local dst="$TMP/$1/.openclaw"
  mkdir -p "$TMP/$1"
  cp -R "$BOX" "$dst"
  rm -rf "$dst/agents-retired"
  printf '%s' "$dst"
}

# --- Extract updater functions verbatim ------------------------------------
LIB="$TMP/extracted.sh"
python3 - "$US" "$LIB" <<'PYEOF'
import re, sys
src = open(sys.argv[1]).read().splitlines()
out = []
for name in ["_oc_bound_pin", "_registry_parity_ocjson", "_oc_root_dir",
             "_oc_receipt_path", "_oc_half_converted", "_oc_already_converted",
             "_oc_retired_sweep_due", "_oc_retired_catchup_due",
             "_oc_catchup_pending_with_retired_marker", "_oc_run_retired_catchup",
             "_oc_cc_field", "_oc_catchup_before_ghl_exit",
             "_content_current_exit", "oc_convert_core_company",
             "oc_dec8_order_num", "oc_dec8_step", "oc_dec8_gateway_up",
             "oc_dec8_script", "oc_dec8_core_company_step"]:
    hits = [i for i, l in enumerate(src) if re.match(r'^\s*%s\(\) \{' % re.escape(name), l)]
    if not hits:
        sys.exit("extract: %s not found verbatim" % name)
    s = hits[0]
    indent = src[s][:len(src[s]) - len(src[s].lstrip())]
    e = next(j for j in range(s + 1, len(src)) if src[j] == indent + "}")
    out.extend(src[s:e + 1]); out.append("")
open(sys.argv[2], "w").write("\n".join(out) + "\n")
PYEOF
[ -s "$LIB" ] || fail "function extraction produced nothing"
grep -q "_oc_catchup_pending_with_retired_marker" "$LIB" \
  || fail "marker probe not extracted (k7 fix missing?)"
grep -q "_oc_run_retired_catchup" "$LIB" \
  || fail "shared catch-up runner not extracted (k7 fix missing?)"
grep -q "catchup-retired" "$LIB" || fail "catchup branch not extracted (k7 fix missing?)"

# Stubs for unrelated updater machinery the extracted functions touch.
cat >> "$LIB" <<'SH'
oc_run_warn() { printf 'OC_RUN_WARN %s %s %s\n' "${1:-}" "${2:-}" "${3:-}"; }
_oc_proof_snapshot_before_convert() { return 0; }
migrate_backups_out_of_departments() { return 0; }
_m5_marker_sweep() { return 0; }
frontdoor_final_verdict() { return 0; }
oc_dec8_core_company_notice_once() { return 0; }
SH

# GHL stub: fatal mode latches GHL_MCP_RUNTIME_FATAL=yes (the exact latch
# wire_ghl_mcp sets), ok mode leaves it unset. Appended AFTER extraction
# per-run via GHL_STUB env so one LIB serves both.
cat >> "$LIB" <<'SH'
wire_ghl_mcp() {
  [ "${GHL_STUB:-ok}" = "fatal" ] && GHL_MCP_RUNTIME_FATAL="yes"
  echo "  [stub] wire_ghl_mcp ran (GHL_STUB=${GHL_STUB:-ok})"
  return 0
}
SH

run_exit() { # $1=box $2=ghl-stub(ok|fatal) $3=count-file
  HOME="$TMP/box" OPENCLAW_ROOT="$1" OC_ROOT="$1" OC_CONFIG="$1" \
  PATH="$STUBBIN:$PATH" STUB_BOX="$1" STUB_JOBS="$STUBBIN/jobs.json" \
  SKILLS_DIR="$PWD" EXTRACTED_DIR= ONBOARDING_DIR= LOG_FILE="$TMP/updater.log" \
  GHL_STUB="$2" TEMP_EXTRACT="$TMP/extract-tree" TEMP_ZIP="$TMP/extract.zip" \
  COUNT_FILE="$3" \
  bash -c '. "$1" || exit 99; _content_current_exit' _ "$LIB" 2>&1
}
run_convert() { # $1=box
  HOME="$TMP/box" OPENCLAW_ROOT="$1" OC_ROOT="$1" OC_CONFIG="$1" \
  PATH="$STUBBIN:$PATH" STUB_BOX="$1" STUB_JOBS="$STUBBIN/jobs.json" \
  SKILLS_DIR="$PWD" EXTRACTED_DIR= ONBOARDING_DIR= LOG_FILE="$TMP/updater.log" \
  bash -c '. "$1" || exit 99; oc_convert_core_company convert' _ "$LIB" 2>&1
}
run_dec8() { # $1=box ; fixture stub answers health AND agents.list
  HOME="$TMP/box" OPENCLAW_ROOT="$1" OC_ROOT="$1" OC_CONFIG="$1" \
  PATH="$STUBBIN:$PATH" STUB_BOX="$1" STUB_JOBS="$STUBBIN/jobs.json" \
  SKILLS_DIR="$PWD" EXTRACTED_DIR= ONBOARDING_DIR= LOG_FILE="$TMP/updater.log" \
  _OC_DEC8_STEP_FILE="$TMP/dec8-steps.txt" \
  bash -c '. "$1" || exit 99; oc_dec8_core_company_step' _ "$LIB" 2>&1
}

# Count converter --apply invocations via a wrapper the updater resolves
# through SKILLS_DIR first. The wrapper delegates to the real converter.
WRAPDIR="$TMP/wrap/23-ai-workforce-blueprint/scripts"
mkdir -p "$WRAPDIR"
cat > "$WRAPDIR/core-company-convert.py" <<'SH'
#!/bin/sh
printf '%s\n' "$*" >> "${COUNT_FILE:-/dev/null}" 2>/dev/null || true
exec python3 "$K7_REAL_CONV" "$@"
SH
chmod +x "$WRAPDIR/core-company-convert.py"

run_exit_wrapped() { # $1=box $2=ghl-stub ; SKILLS_DIR points at wrapper tree
  local countf="$TMP/count-$RANDOM.txt"; : > "$countf"; printf '%s' "$countf" > "$TMP/count.path"
  HOME="$TMP/box" OPENCLAW_ROOT="$1" OC_ROOT="$1" OC_CONFIG="$1" \
  PATH="$STUBBIN:$PATH" STUB_BOX="$1" STUB_JOBS="$STUBBIN/jobs.json" \
  SKILLS_DIR="$TMP/wrap" EXTRACTED_DIR= ONBOARDING_DIR="$PWD" LOG_FILE="$TMP/updater.log" \
  K7_REAL_CONV="$CONV" COUNT_FILE="$countf" GHL_STUB="$2" \
  TEMP_EXTRACT="$TMP/extract-tree" TEMP_ZIP="$TMP/extract.zip" \
  bash -c '. "$1" || exit 99; _content_current_exit' _ "$LIB" 2>&1
}

# --- (a) completed=False + GHL fatal => catch-up BEFORE exit 2, rc=2 --------
BA="$(fresh_copy boxA)"; set_state "$BA" false retired; plant_shaped "$BA"
OUT="$(run_exit "$BA" fatal x)"; RC=$?
[ "$RC" -eq 2 ] || fail "(a) expected rc=2 (GHL fatal), got rc=$RC: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired before the GHL gate" \
  || fail "(a) catch-up did not run on the content-current path: $OUT"
# completed=false: catch-up archives the folder, but the receipt is
# unfinished so prove condition 6 fails and no run may say consolidated.
printf '%s\n' "$OUT" | grep -q "catchup-retired reported STATUS=retire-pending" \
  || fail "(a) catch-up did not run: $OUT"
printf '%s\n' "$OUT" | grep -q "6 receipt finished" \
  || fail "(a) catch-up outcome does not name condition 6: $OUT"
assert_archived "$BA" "(a)" "completed=false+GHL-fatal" "$OUT"

# --- (b) completed=True + GHL ok => catch-up archives, rc=0 ------------------
BB="$(fresh_copy boxB)"; set_state "$BB" true retired; plant_shaped "$BB"
OUT="$(run_exit "$BB" ok x)"; RC=$?
[ "$RC" -eq 0 ] || fail "(b) expected rc=0, got rc=$RC: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired: consolidated" \
  || fail "(b) catch-up did not run: $OUT"
assert_archived "$BB" "(b)" "completed=true+GHL-ok" "$OUT"

# --- (c) no pending => skip unchanged, ZERO converter --apply calls ----------
BC="$(fresh_copy boxC)"; set_state "$BC" false retired
OUT="$(run_exit_wrapped "$BC" ok)"; RC=$?
[ "$RC" -eq 0 ] || fail "(c) expected rc=0, got rc=$RC: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired" \
  && fail "(c) catch-up ran with nothing pending: $OUT"
COUNTF="$(cat "$TMP/count.path")"
APPLIES="$(grep -c -- '--apply' "$COUNTF" 2>/dev/null || true)"
[ "${APPLIES:-0}" = "0" ] || fail "(c) converter --apply called $APPLIES times with nothing pending: $OUT"

# --- (d) half-converted (marker NOT retired) => convert path unchanged -------
BD="$(fresh_copy boxD)"; set_state "$BD" false convert; plant_shaped "$BD"
OUT="$(run_exit "$BD" ok x)"; RC=$?
[ "$RC" -eq 0 ] || fail "(d) expected rc=0 from content exit, got rc=$RC: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired" \
  && fail "(d) content-exit ran catch-up for a half-converted box (must stay on the convert path): $OUT"
test -d "$BD/agents/$VICTIM/agent" \
  || fail "(d) half-converted box folder was moved by the catch-up-only path: $OUT"
OUT="$(run_convert "$BD")"; RC=$?
[ "$RC" -eq 0 ] || fail "(d) convert step rc!=0: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired" \
  && fail "(d) convert step took catch-up branch for half-converted box: $OUT"
assert_archived "$BD" "(d)" "half-converted convert path" "$OUT"

# --- (e) oc_convert_core_company dead zone -----------------------------------
BE="$(fresh_copy boxE)"; set_state "$BE" false retired; plant_shaped "$BE"
OUT="$(run_convert "$BE")"; RC=$?
[ "$RC" -eq 0 ] || fail "(e) convert rc!=0: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired reported STATUS=retire-pending" \
  || fail "(e) dead-zone catch-up did not run: $OUT"
printf '%s\n' "$OUT" | grep -q "6 receipt finished" \
  || fail "(e) dead-zone outcome does not name condition 6: $OUT"
assert_archived "$BE" "(e)" "completed=false dead zone" "$OUT"

# --- (f) oc_dec8_core_company_step dead zone ---------------------------------
BF="$(fresh_copy boxF)"; set_state "$BF" false retired; plant_shaped "$BF"
: > "$TMP/dec8-steps.txt"
OUT="$(run_dec8 "$BF")"; RC=$?
[ "$RC" -eq 0 ] || fail "(f) dec8 step rc!=0: $OUT"
printf '%s\n' "$OUT" | grep -q "catchup-retired" \
  || fail "(f) dec8 did not run catch-up for dead-zone box: $OUT"
grep -q "core-company.*failed.*catchup-retired" "$TMP/dec8-steps.txt" \
  || fail "(f) dec8 step record lacks catchup-retired failed (cond6 unfinished): $(cat "$TMP/dec8-steps.txt" 2>/dev/null)"
assert_archived "$BF" "(f)" "dec8 completed=false dead zone" "$OUT"

echo "k7-catchup-order: PASS"
