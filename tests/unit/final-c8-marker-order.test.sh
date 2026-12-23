#!/usr/bin/env bash
# FINAL-C8 (Mac): a skill content-gate failure must not stop the updater
# before the converter's completion marker is written.
#
# Before: the A2.5/A3/content-completeness gates `exit 1` ahead of the single
# convert call at the WS20 step-6 site, so a Skill-61 content-gate failure
# (rerun2 item 2; #4395 stops the drift itself) meant the converter never
# ran and its receipt/marker was never written.
#
# After: each pre-convert gate exit runs _c8_convert_before_gate_exit first
# (once-guarded). The successful convert writes its marker, the gate failure
# is still reported verbatim, and the run still exits 1 -- marker present
# plus gate failed is never updated-green (the M3 latch family: a later
# final-verdict latch on a failed convert keeps rc != 0 as well).
#
# This test extracts the REAL helper, the REAL oc_convert_core_company and
# oc_dec8_record_cc_from_call, and the REAL A3 gate-fail block out of
# update-skills.sh, driven by a scripted converter that writes a receipt
# marker on apply. On the pre-fix tree the helper is absent, so no marker
# is written and the test fails.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="$REPO/update-skills.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/oc-c8-marker.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

extract_fn() {
  awk -v n="$1" 'index($0, n "() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US"
}
extract_block() {
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}

mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts" "$T/bin" "$T/box/workspace" "$T/box/logs" "$T/home" "$T/tmp"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/bin/openclaw"
chmod +x "$T/bin/openclaw"

# Scripted converter: plan says work; apply writes the completion marker
# (receipt) and prints STATUS=consolidated, like the real tool.
CONV="$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"
cat > "$CONV" <<'EOF'
#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
if "--apply" in args:
    receipt = os.path.join(os.environ["FAKE_WS"], ".core-company-convert.receipt.json")
    with open(receipt, "w") as fh:
        json.dump({"completed": True, "phase": "retired", "marker": "core-v1"}, fh)
    print("core-convert: STATUS=consolidated live=35 expected=35 added=0 retired=51 kept=0 reason=-")
    raise SystemExit(0)
print("core-convert: STATUS=work live=35 expected=35 added=0 retired=0 kept=0 reason=-")
raise SystemExit(1)
EOF
chmod +x "$CONV"

# ---- forced gate failure: real helper + real converter + real A3 block ----
# The A3 fail block is lifted verbatim from `if [ "$_A3_GATE_PASS" -eq 0 ]`
# through its `exit 1`. Before the fix the block contains no convert call,
# so the marker is never written.
{
  echo 'set -u'
  echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
  echo '_A3_GATE_PASS=0'
  echo '_A3_MISMATCH_SKILLS="  61-loop-protection-system: expected=aaa found=bbb\n"'
  echo 'TEMP_EXTRACT=""; TEMP_ZIP=""'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
  extract_fn _oc_cc_field
  extract_fn oc_convert_core_company
  extract_fn oc_dec8_record_cc_from_call
  extract_fn _c8_convert_before_gate_exit
  awk '/^    if \[ "\$_A3_GATE_PASS" -eq 0 \]; then/{f=1} f{print} f&&/^    fi$/{exit}' "$US"
  echo 'echo "REACHED-AFTER-GATE"'
} > "$T/gatefail.sh"

rm -f "$T/fake.log" "$T/box/workspace/.core-company-convert.receipt.json"
OUT="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" \
  SKILLS_DIR="$T/skills" EXTRACTED_DIR="$T/nope" ONBOARDING_DIR="$T/nope" \
  OC_CONFIG="$T/box" OC_WORKSPACE_DEFAULT="$T/box/workspace" \
  LOG_FILE="$T/roll.log" FAKE_LOG="$T/fake.log" FAKE_WS="$T/box/workspace" \
  bash "$T/gatefail.sh" 2>&1)"; rc=$?

[ "$rc" = "1" ] && ok "gate failed: exit 1 preserved (marker + gate fail is never green)" \
  || bad "gate failed: exit rc=$rc, want 1"
grep -q 'A3 CONTENT-GATE FAILED' <<<"$OUT" && ok "gate failed: A3 failure still reported" \
  || bad "gate failed: A3 failure report missing"
[ -f "$T/box/workspace/.core-company-convert.receipt.json" ] \
  && ok "gate failed: converter marker exists (convert completion stands)" \
  || bad "gate failed: converter marker missing -- convert never ran before the gate exit"
grep -q '"completed": true' "$T/box/workspace/.core-company-convert.receipt.json" 2>/dev/null \
  && ok "gate failed: marker records completed=true" \
  || bad "gate failed: marker missing/completed!=true"
! grep -q 'REACHED-AFTER-GATE' <<<"$OUT" && ok "gate failed: run still stops at the gate (no fall-through)" \
  || bad "gate failed: execution fell through past the gate exit"

# ---- convert runs exactly once across repeated gate-exit calls ------------
{
  echo 'set -u'
  echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
  extract_fn _oc_cc_field
  extract_fn oc_convert_core_company
  extract_fn oc_dec8_record_cc_from_call
  extract_fn _c8_convert_before_gate_exit
  echo '_c8_convert_before_gate_exit'
  echo '_c8_convert_before_gate_exit'
  echo '_c8_convert_before_gate_exit'
} > "$T/once.sh"
: > "$T/fake.log"
OUT="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" \
  SKILLS_DIR="$T/skills" EXTRACTED_DIR="$T/nope" ONBOARDING_DIR="$T/nope" \
  OC_CONFIG="$T/box" OC_WORKSPACE_DEFAULT="$T/box/workspace" \
  LOG_FILE="$T/roll.log" FAKE_LOG="$T/fake.log" FAKE_WS="$T/box/workspace" \
  bash "$T/once.sh" 2>&1)"; rc=$?
n_apply="$(grep -c -- '--apply' "$T/fake.log" 2>/dev/null || true)"
[ "$n_apply" = "1" ] && ok "helper is once-guarded: exactly one apply across 3 calls (n=$n_apply)" \
  || bad "helper ran apply $n_apply times, want 1"

# ---- static: helper wired at every pre-convert skill-gate exit ------------
n_helper="$(grep -c '_c8_convert_before_gate_exit$' "$US" || true)"
[ "$n_helper" = "3" ] && ok "helper called at all 3 pre-convert gate exits (n=$n_helper)" \
  || bad "helper call lines=$n_helper, want 3"
grep -q 'A3 CONTENT-GATE FAILED' "$US" && grep -q 'A2.5 EARLY CONTENT-GATE FAILED' "$US" \
  && grep -q 'CONTENT-COMPLETENESS GATE FAILED' "$US" \
  && ok "all three gate failure reports preserved verbatim" \
  || bad "a gate failure report was altered or removed"
n_conv="$(grep -cE '^[[:space:]]*oc_convert_core_company convert( |$)' "$US")"
[ "$n_conv" = "4" ] && ok "convert call sites: guard + helper + WS20 step-6 + U35 second pass (n=$n_conv)" \
  || bad "convert call-site count changed (n=$n_conv, want 4)"
bash -n "$US" && ok "update-skills.sh syntax clean" || bad "update-skills.sh syntax broken"

exit $fail
