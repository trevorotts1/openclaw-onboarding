#!/usr/bin/env bash
# Item 45: the Command Center phase 7z ZHE gate must not fail an --update-only refresh on a box the
# converter has not consolidated yet (two client boxes), but a consolidated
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

# run_case <name> <prover-rc> <update-only> <state-json|""> <receipt-json|""> [convert-runs-next] [failing lines, comma separated] -> sets OUT
run_case() {
  local d="$T/$1"; mkdir -p "$d/ws" "$d/skills/32-command-center-setup" "$d/skills/23-ai-workforce-blueprint/scripts"
  printf '#!/usr/bin/env python3\nimport sys\nfor c in "%s".split(","): print("[FAIL] " + c if %s else "OVERALL: PASS")\nsys.exit(%s)\n' "${7-floor_depts_registered_as_agents}" "$2" "$2" \
    > "$d/skills/23-ai-workforce-blueprint/scripts/prove-zhe.py"
  [ -n "$4" ] && printf '%s' "$4" > "$d/ws/.workforce-build-state.json" || printf '{}' > "$d/ws/.workforce-build-state.json"
  [ -n "$5" ] && printf '%s' "$5" > "$d/ws/.core-company-convert.receipt.json"
  OUT="$( STATE_FILE="$d/ws/.workforce-build-state.json" SKILL_DIR="$d/skills/32-command-center-setup" \
    OC_ROOT="$d" UPDATE_ONLY="$3" OC_CONVERT_RUNS_NEXT="${6-1}" LOG_FILE="$d/log" HOME="$d" bash -c '
      log(){ echo "LOG $1 $2"; }; now_iso(){ echo now; }
      state_set(){ jq "$1" "$STATE_FILE" > "$STATE_FILE.n" && mv "$STATE_FILE.n" "$STATE_FILE"; }
      fail_install(){ echo "FAIL_INSTALL $1"; }
      . "'"$T"'/gate.sh"' 2>&1 )"
}
CONV='{"rosterModel":"core-v1","coreCompanyPhase":"retired"}'
REC='{"completed":true}'

run_case unconverted 1 true "" ""
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q DEFERRED <<<"$OUT"; } && ok "unconverted box (no marker), update-only: gate deferred" || bad "unconverted: $OUT"
run_case halfconverted 1 true '{"rosterModel":"core-v1","coreCompanyPhase":"added"}' '{"completed":false}'
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q DEFERRED <<<"$OUT"; } && ok "half-converted box (receipt completed=false): gate deferred" || bad "halfconverted: $OUT"
run_case real 1 true "$CONV" "$REC"
grep -q FAIL_INSTALL <<<"$OUT" && ok "consolidated box still missing heads: still fails" || bad "real: $OUT"
run_case fresh 1 false "" ""
grep -q FAIL_INSTALL <<<"$OUT" && ok "full install (not update-only) unconverted: still fails" || bad "fresh: $OUT"
run_case cron 1 true "" "" 0
grep -q FAIL_INSTALL <<<"$OUT" && ok "update-only without the updater flag (resume cron / hand run): still fails" || bad "cron: $OUT"
run_case green 0 true "" ""
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q 'PASS' <<<"$OUT"; } && ok "prover pass: gate passes" || bad "green: $OUT"
# U35: on a converted box only the converter's re-head repairs the board checks, so failing here on them
# alone kept the converter from ever running. Any other failing line, colon or not, still fails.
BOARD="command_center_board: x,command_center_board_join: y"
run_case boardonly 1 true "$CONV" "$REC" 1 "$BOARD"
{ ! grep -q FAIL_INSTALL <<<"$OUT" && grep -q deferred-until-conversion "$T/boardonly/ws/.workforce-build-state.json"; } \
  && ok "consolidated box failing only its board checks: gate deferred to the converter" || bad "boardonly: $OUT"
for other in "agents_md_doctrine: z" "subprover some-gate"; do
  run_case boardplus 1 true "$CONV" "$REC" 1 "$BOARD,$other"
  grep -q FAIL_INSTALL <<<"$OUT" && ok "board checks plus '$other': still fails" || bad "boardplus $other: $OUT"
done
run_case boardcron 1 true "$CONV" "$REC" 0 "$BOARD"
grep -q FAIL_INSTALL <<<"$OUT" && ok "board checks only, but no converter runs next: still fails" || bad "boardcron: $OUT"

# Updater half: the re-proof after the converter (extracted from update-skills.sh).
US="$ROOT/update-skills.sh"
{ awk '/^_oc_prove_deferred_zhe\(\) \{$/{f=1} f{print} f && /^\}$/{exit}' "$US"
  awk '/^  # Item 45: the CC refresh above deferred/{f=1} /^  # WS20 step 6 record:/{exit} f{print}' "$US"; } > "$T/reproof.sh"
grep -q 'deferred-until-conversion' "$T/reproof.sh" || { bad "re-proof block not found in update-skills.sh"; exit 1; }
# reproof_case <name> <prover-rc> <zheGateStatus> [failing checks] [converter's command-center line]
#   -> sets OUT (FATAL=<latch> STATE=<json>)
reproof_case() {
  local d="$T/rp-$1"; mkdir -p "$d/ws" "$d/skills/23-ai-workforce-blueprint/scripts"
  printf 'import sys\nopen(sys.argv[0]+".ran","w").write("1")\nfor c in "%s".split(): print("  [FAIL] %%s: x" %% c)\nsys.exit(%s)\n' "${4-}" "$2" > "$d/skills/23-ai-workforce-blueprint/scripts/prove-zhe.py"
  printf 'import sys\nprint("command-center: %s")\nprint("PROVE-CONSOLIDATED: x")\n' "${5-present but unproven: x}" > "$d/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"
  printf '{"zheGateStatus":"%s","commandCenterStatus":"done"}' "$3" > "$d/ws/.workforce-build-state.json"
  OUT="$( OC_WORKSPACE_DEFAULT="$d/ws" SKILLS_DIR="$d/skills" OC_ROOT="$d" LOG_FILE="$d/log" _OC_CC_STATUS=not-applicable bash -c '
      set -euo pipefail; _CC_CONVERT_FATAL=no; . "'"$T"'/reproof.sh"
      echo "FATAL=$_CC_CONVERT_FATAL"; echo "STATE=$(cat "$OC_WORKSPACE_DEFAULT/.workforce-build-state.json" | tr -d "\n ")"
      [ -f "$SKILLS_DIR/23-ai-workforce-blueprint/scripts/prove-zhe.py.ran" ] && echo PROVER_RAN' 2>&1 )"
}
reproof_case fail 1 deferred-until-conversion
{ grep -q 'FATAL=yes' <<<"$OUT" && grep -q '"zheGateStatus":"failed"' <<<"$OUT" && grep -q 'done-degraded' <<<"$OUT"; } \
  && ok "updater: deferred gate still failing after converter -> exit-2 latch + done-degraded" || bad "rp-fail: $OUT"
reproof_case pass 0 deferred-until-conversion
{ grep -q 'FATAL=no' <<<"$OUT" && grep -q '"zheGateStatus":"pass"' <<<"$OUT" && grep -q '"commandCenterStatus":"done"' <<<"$OUT"; } \
  && ok "updater: deferred gate passes after converter -> pass, no latch" || bad "rp-pass: $OUT"
reproof_case notdeferred 1 pass
{ grep -q 'FATAL=no' <<<"$OUT" && ! grep -q PROVER_RAN <<<"$OUT"; } \
  && ok "updater: gate not deferred -> no re-proof" || bad "rp-notdeferred: $OUT"
# U26: a box proven to have no Command Center cannot pass the gate's board check; only that check is excused.
NONE="none on this box (looked at: x)"
reproof_case nocc 1 deferred-until-conversion command_center_board "$NONE"
{ grep -q 'FATAL=no' <<<"$OUT" && grep -q '"zheGateStatus":"not-applicable"' <<<"$OUT" && grep -q '"commandCenterStatus":"done"' <<<"$OUT"; } \
  && ok "updater: no Command Center on the box, only the board check fails -> not applicable, no latch" || bad "rp-nocc: $OUT"
reproof_case nocc-other 1 deferred-until-conversion "command_center_board floor_depts_registered_as_agents" "$NONE"
{ grep -q 'FATAL=yes' <<<"$OUT" && grep -q '"zheGateStatus":"failed"' <<<"$OUT"; } \
  && ok "updater: no Command Center but another check fails too -> still latched" || bad "rp-nocc-other: $OUT"
reproof_case unread 1 deferred-until-conversion command_center_board
{ grep -q 'FATAL=yes' <<<"$OUT" && grep -q '"zheGateStatus":"failed"' <<<"$OUT"; } \
  && ok "updater: a Command Center that is there but unproven -> still latched" || bad "rp-unread: $OUT"

# U35: a failed Command Center refresh or bootstrap no longer ends the run before the converter, and the run
# still exits 2. Real blocks: the Command Center section through the convert latch, then the final verdict.
{ echo 'upd() {'
  awk '/^  # >>> TRAP3-CC-BOOTSTRAP-BRANCH-BEGIN/{f=1} /^  # Item 45: the CC refresh above deferred/{exit} f{print}' "$US"
  awk '/^  # NOT READY latch for the launch skills/{f=1} /_REASONING_GUARD_RC:-0/{exit} f{print}' "$US"
  echo '}'; } > "$T/upd.sh"
{ bash -n "$T/upd.sh" && grep -q 'oc_convert_core_company convert' "$T/upd.sh" && grep -q '_CC_CONVERT_FATAL:-no' "$T/upd.sh"; } \
  || { bad "updater Command Center section or final verdict not found"; exit 1; }
# upd_case <name> <installer-rc> <checkout-present 0|1> [converter STATUS word] -> sets OUT and RC
upd_case() {
  local d="$T/upd-$1"; mkdir -p "$d/cc" "$d/ws" "$d/skills/32-command-center-setup/scripts"
  printf 'exit %s\n' "$2" > "$d/skills/32-command-center-setup/scripts/run-full-install.sh"
  OUT="$( HOME="$d" SKILLS_DIR="$d/skills" LOG_FILE="$d/log" OC_ROOT="$d" OC_WORKSPACE_DEFAULT="$d/ws" _STATE_FILE="$d/ws/s.json" \
    _CC_DIR="$d/cc" _CC_DIR_CANONICAL="$d/cc" _CC_RUN_INSTALL="$d/skills/32-command-center-setup/scripts/run-full-install.sh" \
    _CC_SLUG=client-x _CC_COMPANY="Client X" _CC_EMAIL=a@example.com _CC_PORT=1 HAS_CC="$3" WORD="${4-consolidated}" bash -c '
      set -uo pipefail
      cc_is_valid_checkout(){ [ "$HAS_CC" = 1 ]; }; cc_running_pm2_app(){ return 1; }; cc_port_bound(){ return 1; }
      oc_dec8_record_existing_step(){ echo "STEP $1 $2"; }
      oc_convert_core_company(){ echo CONVERTER_RAN; _OC_CC_STATUS="$WORD"; }
      . "$1"; upd; exit $?' _ "$T/upd.sh" 2>&1 )"; RC=$?
}
upd_case refresh 1 1
{ [ "$RC" = 2 ] && grep -q CONVERTER_RAN <<<"$OUT" && grep -q 'STEP command-center failed' <<<"$OUT" && grep -q 'FATAL: Command Center refresh failed' <<<"$OUT"; } \
  && ok "updater: refresh failed -> converter still runs, run exits 2" || bad "upd-refresh rc=$RC: $OUT"
upd_case notcurrent 0 1
{ [ "$RC" = 2 ] && grep -q CONVERTER_RAN <<<"$OUT" && ! grep -q 'app refreshed, current on' <<<"$OUT"; } \
  && ok "updater: checkout not current -> converter still runs, no refreshed claim, run exits 2" || bad "upd-notcurrent rc=$RC: $OUT"
upd_case bootstrap 1 0
{ [ "$RC" = 2 ] && grep -q CONVERTER_RAN <<<"$OUT"; } \
  && ok "updater: bootstrap failed -> converter still runs, run exits 2" || bad "upd-bootstrap rc=$RC: $OUT"
upd_case both 1 1 failed
{ [ "$RC" = 2 ] && grep -q 'COMMAND CENTER REFRESH FAILED' <<<"$OUT" && grep -q 'CONVERSION DID NOT FINISH' <<<"$OUT"; } \
  && ok "updater: refresh and conversion both failed -> both named, run exits 2" || bad "upd-both rc=$RC: $OUT"
upd_case pending 8 1
{ [ "$RC" = 8 ] && ! grep -q CONVERTER_RAN <<<"$OUT"; } \
  && ok "updater: installer pending (8) still exits 8 at once" || bad "upd-pending rc=$RC: $OUT"
echo "=== $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
