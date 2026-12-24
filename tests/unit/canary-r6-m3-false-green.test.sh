#!/usr/bin/env bash
# CANARY-R6-M3 (FALSE GREEN, blocking class): pass-1 receipt said `updated`
# while the converter FAILED and consolidation did not happen. A failed
# convert must never be reported updated/green.
#
# Root cause (canary5, Jane openclaw-box1): oc_convert_core_company records
# refused/retire-pending/failed only as run-record warnings and always
# returns 0 ("roll continues"). The roll (bfr-roll.py) reads updater_rc and
# reports `updated` only on 0 -- so a failed convert with updater_rc=0 was
# judged green by deterministic verify (ledger: "qc-verdict PASS
# (deterministic verify)" then "end updated") while the converter receipt
# said completed=false, refused="memory hash changed during convert".
#
# Fix: the updater latches _CC_CONVERT_FATAL from _OC_CC_STATUS at the single
# convert call site and returns 2 at the final verdict (same exit-2 family
# as GHL_MCP_RUNTIME_FATAL / _U6D_CC_RUNTIME_FATAL / _PRES_DEPS_CONVERGE_RC).
# The roll then records needs-fix naming the converter failure. Success
# words and never-ran (off mode / missing converter / no python3) do not latch.
#
# Round 1 (QC FAIL, same class): the latch was an allowlist of failure words
# (failed|refused|retire-pending|work), so an unknown STATUS word -- which
# the frozen contract records as failed -- and a plan-path word/exit
# disagreement (plan STATUS=consolidated rc=4, remapped only on the apply
# path) escaped to a false `updated`. The latch is now default-deny: it
# fires on every ran word that is not consolidated|not-applicable|added|
# retired or never-ran (""|not-run). Frozen-word outcomes are unchanged.
#
# This test sources the REAL oc_convert_core_company / oc_run_warn /
# oc_run_record_write plus the REAL latch case block and the REAL final
# verdict block out of update-skills.sh, driven by a scripted converter.
# Snapshot-shaped inputs: live=54 expected=26 (Jane canary5: 54 agents,
# expected 26), converter receipt completed=false.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="$REPO/update-skills.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/oc-r6m3.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

extract_block() {
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}
extract_fn() {
  awk -v n="$1" 'index($0, n "() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US"
}

mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts" "$T/bin" "$T/box/logs" "$T/home" "$T/tmp"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/bin/openclaw"
chmod +x "$T/bin/openclaw"

CONV="$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"
cat > "$CONV" <<'EOF'
#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
word = os.environ.get("FAKE_WORD", "")
rc = int(os.environ.get("FAKE_RC", "0"))
if "--apply" in args:
    aword = os.environ.get("FAKE_APPLY_WORD", word or "consolidated")
    arc = int(os.environ.get("FAKE_APPLY_RC", "0"))
    print("core-convert: STATUS=%s live=54 expected=26 added=10 retired=0 kept=4 reason=-" % aword)
    raise SystemExit(arc)
if word:
    print("core-convert: STATUS=%s live=54 expected=26 added=10 retired=0 kept=4 reason=-" % word)
else:
    print("core-convert: plan only, no status line")
raise SystemExit(rc)
EOF
chmod +x "$CONV"

# The REAL latch case block: from the CANARY-R6-M3 comment at the call site
# through the esac that sets _CC_CONVERT_FATAL.
run_case() {  # $1 = mode; rest = KEY=VAL env
  local mode="$1"; shift
  {
    echo 'set -u'
    echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
    echo '_CC_CONVERT_FATAL="no"; _CC_CONVERT_DETAIL=""'
    extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
    extract_fn _oc_cc_field
    extract_fn oc_convert_core_company
    echo 'oc_convert_core_company convert'
    awk '/CANARY-R6-M3: latch a failed convert/{f=1} f{print} f&&/^  esac$/{exit}' "$US"
    echo 'oc_run_record_write running ""'
    echo 'oc_run_record_write finished 0'
    echo 'printf "LATCH=%s DETAIL=%s\n" "$_CC_CONVERT_FATAL" "$_CC_CONVERT_DETAIL"'
    # The REAL final-verdict latch: the CANARY-R6-M3 block just before the
    # final return. Extract it verbatim and run it as a function.
    echo 'final_verdict() {'
    awk '/CANARY-R6-M3: a failed core-company conversion/{f=1} f{print} f&&/^  fi$/{exit}' "$US"
    echo '  return 0; }'
    echo 'final_verdict; echo "FINAL_RC=$?"'
  } > "$T/step.sh"
  rm -f "$T/box/logs/.update-warnings-"* 2>/dev/null || true
  rm -f "$T/skills/.onboarding-last-run.json"
  env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" \
    SKILLS_DIR="$T/skills" OC_CONFIG="$T/box" LOG_FILE="$T/roll.log" \
    OC_CORE_COMPANY="$mode" FAKE_LOG="$T/fake.log" \
    "$@" bash "$T/step.sh" 2>&1
}

latch_of() { grep '^LATCH=' <<<"$1" | cut -d= -f2 | cut -d' ' -f1; }
final_rc_of() { grep '^FINAL_RC=' <<<"$1" | tail -1 | cut -d= -f2; }
rec_cc() {
  python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
print((rec.get("coreCompany") or {}).get("status") or "")
PY
}

# ---- BEFORE (the false green): converter FAILED, updater exit was 0 -------
# Jane canary5 pass 1 shape: plan STATUS=failed rc=4. Before the fix the
# updater recorded the word yet returned 0, and the roll said `updated`.
: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=failed FAKE_RC=4)"; rc=$?
[ "$(latch_of "$OUT")" = "yes" ] && ok "failed convert latches (was: exit 0 false green)" \
  || bad "failed convert did not latch: $(grep '^LATCH=' <<<"$OUT")"
[ "$(final_rc_of "$OUT")" = "2" ] && ok "failed convert: final verdict rc=2 (roll records needs-fix, never updated)" \
  || bad "failed convert: final verdict rc=$(final_rc_of "$OUT"), want 2"
[ "$(rec_cc)" = "failed" ] && ok "failed convert: run record still carries coreCompany=failed" \
  || bad "failed convert: run record coreCompany='$(rec_cc)'"
grep -q 'conversion NOT complete' <<<"$OUT" && ok "failed convert: named at the call site" \
  || bad "failed convert: call-site message missing"

# ---- refused / retire-pending also latch (never green) --------------------
for pair in "refused 2" "retire-pending 3"; do
  set -- $pair
  : > "$T/fake.log"
  OUT="$(run_case full FAKE_WORD="$1" FAKE_RC="$2")"
  [ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
    && ok "$1 latches to rc=2" || bad "$1 latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
done

# ---- work that never applied (apply fails) latches ------------------------
: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD=failed FAKE_APPLY_RC=4)"
[ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
  && ok "work -> apply failed latches to rc=2" || bad "work->failed latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"

# ---- success words never latch --------------------------------------------
for word in consolidated not-applicable added retired; do
  : > "$T/fake.log"
  OUT="$(run_case full FAKE_WORD="$word" FAKE_RC=0)"
  [ "$(latch_of "$OUT")" = "no" ] && [ "$(final_rc_of "$OUT")" = "0" ] \
    && ok "$word does not latch (rc 0, updated as today)" || bad "$word latched wrongly: latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
done

# ---- work that never applied (apply rc=1, no STATUS) latches --------------
: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD= FAKE_APPLY_RC=1)"
[ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
  && ok "work -> apply failed (empty word) latches to rc=2" || bad "work->apply-empty latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"

# ---- ROUND 1 (QC FAIL, same false-green class): unknown word latches ------
# Frozen contract (core-company-updater-contract header): an unknown STATUS
# word is recorded as failed. Round 0 latched only failed|refused|
# retire-pending|work, so STATUS=bogusword rc=0 escaped the latch and the
# roll reported `updated`. The latch is now default-deny: it fires on every
# ran word that is not a clean success. Both entry points are covered:
# plan (bogusword, no apply) and apply (work -> bogusword). The recorded
# status word must also be failed, never the literal unknown word.
: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=bogusword FAKE_RC=0)"
[ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
  && ok "unknown plan word bogusword latches to rc=2 (was: false updated)" \
  || bad "unknown plan word latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
[ "$(rec_cc)" = "failed" ] && ok "unknown plan word: run record carries coreCompany=failed (not the literal word)" \
  || bad "unknown plan word: run record coreCompany='$(rec_cc)'"
grep -q 'conversion NOT complete' <<<"$OUT" && ok "unknown plan word: named at the call site" \
  || bad "unknown plan word: call-site message missing"

: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD=bogusword FAKE_APPLY_RC=0)"
[ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
  && ok "unknown apply word bogusword latches to rc=2 (was: false updated)" \
  || bad "unknown apply word latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
[ "$(rec_cc)" = "failed" ] && ok "unknown apply word: run record carries coreCompany=failed (not the literal word)" \
  || bad "unknown apply word: run record coreCompany='$(rec_cc)'"

# ---- ROUND 1 (QC FAIL): plan consolidated with a disagreeing exit latches -
# Frozen contract: a word its exit code does not explain (consolidated,
# exit 4) is recorded as failed. Round 0 remapped that case only on the
# apply path; the plan path kept STATUS=consolidated and never latched, so
# the roll reported `updated`. Both plan success words are covered, plus
# the apply path (already remapped in round 0, locked here byte-identical).
for pair in "consolidated 4" "not-applicable 4"; do
  set -- $pair
  : > "$T/fake.log"
  OUT="$(run_case full FAKE_WORD="$1" FAKE_RC="$2")"
  [ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
    && ok "plan $1 with exit $2 (word/exit disagree) latches to rc=2 (was: false updated)" \
    || bad "plan $1 rc$2 latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
  [ "$(rec_cc)" = "failed" ] && ok "plan $1 rc$2: run record carries coreCompany=failed" \
    || bad "plan $1 rc$2: run record coreCompany='$(rec_cc)'"
done

: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD=consolidated FAKE_APPLY_RC=4)"
[ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
  && ok "apply consolidated with exit 4 latches to rc=2 (round-0 behavior, unchanged)" \
  || bad "apply consolidated rc4 latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
[ "$(rec_cc)" = "failed" ] && ok "apply consolidated rc4: run record carries coreCompany=failed" \
  || bad "apply consolidated rc4: run record coreCompany='$(rec_cc)'"

# ---- ROUND 1: work with a disagreeing plan exit latches --------------------
# word=work expects exit 1; exit 2 means nothing was applied and no later
# status exists. The word stays `work` (the round-0 latch already fired on
# it); default-deny must keep it latched.
: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=work FAKE_RC=2 FAKE_APPLY_WORD=consolidated FAKE_APPLY_RC=0)"
[ "$(latch_of "$OUT")" = "yes" ] && [ "$(final_rc_of "$OUT")" = "2" ] \
  && ok "work with plan exit 2 (never applied) latches to rc=2" \
  || bad "work rc2 latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"
grep -q -- '--apply' "$T/fake.log" && bad "work rc2: apply ran when the plan exit refused it" \
  || ok "work rc2: apply never ran"

# ---- work -> apply consolidated never latches -----------------------------
: > "$T/fake.log"
OUT="$(run_case full FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD=consolidated FAKE_APPLY_RC=0)"
[ "$(latch_of "$OUT")" = "no" ] && [ "$(final_rc_of "$OUT")" = "0" ] \
  && ok "work -> apply consolidated: rc 0" || bad "work->consolidated latch='$(latch_of "$OUT")' rc=$(final_rc_of "$OUT")"

# ---- off mode never latches (converter never invoked) ---------------------
: > "$T/fake.log"
OUT="$(run_case off FAKE_WORD=failed FAKE_RC=4)"
[ ! -s "$T/fake.log" ] && [ "$(latch_of "$OUT")" = "no" ] \
  && ok "off: converter never invoked, no latch" || bad "off: invoked or latched (log: $(cat "$T/fake.log" 2>/dev/null))"

# ---- missing converter never latches --------------------------------------
mkdir -p "$T/empty/skills" "$T/empty/box/logs"
{
  echo 'set -u'
  echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
  echo '_CC_CONVERT_FATAL="no"; _CC_CONVERT_DETAIL=""'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
  extract_fn _oc_cc_field
  extract_fn oc_convert_core_company
  echo 'oc_convert_core_company convert'
  awk '/CANARY-R6-M3: latch a failed convert/{f=1} f{print} f&&/^  esac$/{exit}' "$US"
  echo 'printf "LATCH=%s\n" "$_CC_CONVERT_FATAL"'
} > "$T/step-missing.sh"
OUT="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" \
  SKILLS_DIR="$T/empty/skills" OC_CONFIG="$T/empty/box" LOG_FILE="$T/roll.log" \
  OC_CORE_COMPANY=full bash "$T/step-missing.sh" 2>&1)"
[ "$OUT" = "LATCH=no" ] && ok "missing converter: no latch (unchanged silent no-op)" \
  || bad "missing converter latched: $OUT"

# ---- static: the latch is wired at the single call site + final verdict ---
grep -q '_CC_CONVERT_FATAL="yes"' "$US" && ok "updater sets the latch at the convert call site" || bad "latch assignment missing"
grep -q 'CANARY-R6-M3: a failed core-company conversion' "$US" && ok "final verdict carries the M3 latch" || bad "final-verdict latch missing"
n="$(grep -cE '^[[:space:]]*oc_convert_core_company convert( |$)' "$US")"
[ "$n" = "4" ] && ok "convert call sites unchanged (guard, gate-exit helper, main, U35 second pass, n=$n)" || bad "convert call-site count changed (n=$n)"

exit $fail
