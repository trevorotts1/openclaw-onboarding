#!/usr/bin/env bash
# CORE-10: the roll runs the core-company conversion.
# Fail-first: before this unit, update-skills.sh has no oc_convert_core_company,
# no call sites, and the count check reads only expected_floor_count (so a
# core-v1 roster of 15 under a 30-department floor FAILS). Each check below
# exercises the real text of update-skills.sh, not a copy.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="$REPO/update-skills.sh"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fail=0
ok(){ echo "PASS $1"; }
bad(){ echo "FAIL $1"; fail=1; }

# ---- 1. the function exists and the file parses -----------------------------
grep -q '^oc_convert_core_company() {' "$US" && ok "function defined" || bad "oc_convert_core_company missing"
bash -n "$US" && ok "update-skills.sh parses" || bad "syntax error"

# ---- 2. two call sites in the 7D.2 order ------------------------------------
awk '/^main\(\) \{/{m=1} m' "$US" > "$T/main.txt"
grep -n 'oc_convert_core_company add$' "$T/main.txt" | head -1 | cut -d: -f1 > "$T/add.ln"
grep -n '  if link_shared_core_files; then' "$T/main.txt" | head -1 | cut -d: -f1 > "$T/link.ln"
ADD_LN="$(cat "$T/add.ln")"; LINK_LN="$(cat "$T/link.ln")"
[ -n "$ADD_LN" ] && ok "add call site present" || bad "add call site missing"
[ -n "$ADD_LN" ] && [ -n "$LINK_LN" ] && [ "$ADD_LN" -lt "$LINK_LN" ] \
  && ok "add runs before the shared-file refresh" || bad "add not before link_shared_core_files"
grep -n 'oc_convert_core_company retire$' "$T/main.txt" | head -1 | cut -d: -f1 > "$T/ret.ln"
grep -n '^  # <<< TRAP3-CC-BOOTSTRAP-BRANCH-END' "$T/main.txt" | head -1 | cut -d: -f1 > "$T/cc.ln"
RET_LN="$(cat "$T/ret.ln")"; CC_LN="$(cat "$T/cc.ln")"
[ -n "$RET_LN" ] && ok "retire call site present" || bad "retire call site missing"
[ -n "$RET_LN" ] && [ -n "$CC_LN" ] && [ "$RET_LN" -gt "$CC_LN" ] \
  && ok "retire runs after the Command Center refresh" || bad "retire not after the CC block"

# ---- 3. D15 static guard: the hook touches no roster, job or rescue tree ----
FN="$(awk '/^oc_convert_core_company\(\) \{/{f=1} f{print} f&&/^\}$/{exit}' "$US")"
printf '%s' "$FN" | grep -qE 'agents (delete|remove)|rescue-rangers|rr-(repair-desk|check|wake)-|departments/quality-reliability|mv |rm ' \
  && bad "hook names a roster/job/rescue path or a move/delete" \
  || ok "hook never retires, renames or deletes anything (D15)"

# ---- 4. count check reads expected_agent_count, at 15, in BOTH places ------
python3 - "$US" "$T" <<'PY'
import io, re, sys
us, t = sys.argv[1], sys.argv[2]
s = io.open(us, encoding="utf-8").read()
blocks = []
for m in re.finditer(r'python3 -' + 'c "(.*?)" 2>/dev/null', s, re.S):
    if 'expected_agent_count' in m.group(1):
        blocks.append(m.group(1))
io.open(t + "/d5_block.py", "w", encoding="utf-8").write(blocks[0] if blocks else "")
io.open(t + "/blocks.txt", "w", encoding="utf-8").write(str(len(blocks)))
PY
[ "$(cat "$T/blocks.txt")" = "2" ] && ok "both count checks read expected_agent_count" || bad "expected_agent_count read in $(cat "$T/blocks.txt") place(s), want 2"
printf '{"expected_floor_count":30,"expected_agent_count":15}\n' \
  | timeout 30 python3 "$T/d5_block.py" > "$T/d5.out" 2>/dev/null
[ "$(cat "$T/d5.out")" = "15" ] && ok "count check gates at expected_agent_count=15" || bad "count check did not read 15 (got '$(cat "$T/d5.out")')"

# ---- 5. behaviour: stub converter through the function's documented surface -
mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts" "$T/lane/home"
STUB="$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"
cat > "$STUB" <<'EOF'
import os, sys
a = sys.argv[1:]
log = os.environ["STUB_LOG"]
open(log, "a").write(" ".join(a) + "\n")
if "--check" in a:
    sys.exit(int(os.environ.get("STUB_CHECK_RC", "1")))
phase = a[a.index("--phase") + 1] if "--phase" in a else "?"
want = os.environ.get("STUB_RETIRE_PENDING_FOR", "")
if phase == want:
    print("retire-pending: command-center marker missing")
    sys.exit(3)
print("applied", phase)
EOF
harness() {
  # run the real function body out of update-skills.sh under a stub env
  { echo 'set -u'; awk '/^oc_convert_core_company\(\) \{/{f=1} f{print} f&&/^\}$/{exit}' "$US"; echo "oc_convert_core_company \"\$1\""; } > "$T/fn.sh"
  env -i HOME="$T/lane/home" PATH="$PATH" STUB_LOG="$T/stub.log" \
      SKILLS_DIR="$T/skills" LOG_FILE="$T/roll.log" \
      ${2:+OC_CORE_COMPANY="$2"} ${3:+STUB_RETIRE_PENDING_FOR="$3"} \
      bash "$T/fn.sh" "$1" 2>&1
}
: > "$T/stub.log"
OUT="$(harness add full)"
grep -q 'core-company] add: done' <<<"$OUT" && ok "full: add runs through check then apply" || bad "full add did not apply: $OUT"
grep -q -- '--apply --phase add' "$T/stub.log" && ok "apply calls --phase add" || bad "apply phase add missing"
: > "$T/stub.log"
OUT="$(harness retire full retire)"
grep -q 'retire-pending' <<<"$OUT" && ok "missing CC marker stops at retire-pending" || bad "retire-pending not reported: $OUT"
grep -q 'rc=0\|done' <<<"$OUT" && bad "roll stopped on retire-pending" || true
: > "$T/stub.log"
OUT="$(harness add off)"
[ ! -s "$T/stub.log" ] && ok "OC_CORE_COMPANY=off never invokes the converter" || bad "off still invoked converter"
OUT="$(harness add add)"
grep -q -- '--phase retire' "$T/stub.log" && bad "mode add ran retire" || ok "mode add never retires"
: > "$T/stub.log"
OUT="$(harness retire check)"
grep -q -- '--apply' "$T/stub.log" && bad "check mode applied" || ok "check mode changes nothing"
# no marker box, no converter file at all: silent, rc 0, exactly as today
mkdir -p "$T/empty" "$T/empty2" "$T/empty3"
run_fn() {  # run the extracted function; extra KEY=VAL pairs precede as env
  { echo 'set -u'
    awk '/^oc_convert_core_company\(\) \{/{f=1} f{print} f&&/^\}$/{exit}' "$US"
    echo "oc_convert_core_company \"${1:-add}\""
  } > "$T/fn.sh"
  shift
  env -i HOME="$T/lane/home" PATH="$PATH" LOG_FILE="$T/roll.log" \
    SKILLS_DIR="$T/empty" EXTRACTED_DIR="$T/empty2" ONBOARDING_DIR="$T/empty3" \
    ${STUB_LOG:+STUB_LOG="$STUB_LOG"} "$@" bash "$T/fn.sh" 2>&1
}
: > "$T/stub.log"
OUT="$(run_fn add; echo "rc=$?")"
grep -q '^rc=0$' <<<"$OUT" && [ -z "$(sed 's/^rc=0$//' <<<"$OUT" | tr -d '[:space:]')" ] \
  && ok "no converter file: nothing printed, rc 0 (no-marker box unchanged)" || bad "absent converter not silent: $OUT"

# a converter that errors never stops the roll
OUT="$(STUB_LOG="$T/stub.log" run_fn add SKILLS_DIR="$T/skills" STUB_CHECK_RC=9; echo "rc=$?")"
grep -q '^rc=0$' <<<"$OUT" && ok "converter error (rc 9): roll continues rc 0" || bad "converter error stopped the roll: $OUT"

exit $fail
