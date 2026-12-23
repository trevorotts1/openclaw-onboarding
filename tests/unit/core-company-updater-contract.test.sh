#!/usr/bin/env bash
# WS2 (DEC 8) — the updater's STATUS= contract, read from the frozen table in
# SPEC-DEC8-ALL-FIXES Part 3.0. Every word and its exit code must be honoured:
#
#   consolidated    0   the box is done; nothing to apply
#   not-applicable  0   no interview / no tree; nothing to apply
#   work            1   check mode only: a plan would change something -> apply
#   refused         2   a precondition failed; a warning, roll continues
#   retire-pending  3   retire is waiting on a named proof; a warning, continues
#   failed          4   an error; a warning, continues
#   added           0   canary phase: it did its job; a success, not a warning
#   retired         0   canary phase: it did its job; a success, not a warning
#   (missing)           no STATUS= line  -> recorded as failed
#   (unknown)           any other word   -> recorded as failed
#   (word/exit disagree) e.g. consolidated with exit 4 -> recorded as failed
#
# It sources the REAL oc_convert_core_company / oc_run_warn /
# oc_run_record_write out of the checkout's update-skills.sh and drives them
# with a scripted converter (the only stand-in besides the fake openclaw
# PATH entry the source tree may consult). No real gateway, no real box.
#
# Must FAIL on main (no STATUS reader, no oc_run_warn, no record warnings).
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="$REPO/update-skills.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/oc-ws2-contract.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

extract_block() {  # $1 = BEGIN marker ; $2 = END marker; prints the block
  awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"
}
extract_fn() {
  awk -v n="$1" 'index($0, n "() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US"
}

# ---- paths and stand-ins ---------------------------------------------------
# The skills dir holds ONLY this test's scripted converter: no symlink into the
# checkout, so nothing here can ever write over the real tool.
mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts" "$T/bin" "$T/box/logs" "$T/home" "$T/tmp"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/bin/openclaw"
chmod +x "$T/bin/openclaw"

# The scripted converter: FAKE_WORD / FAKE_RC for the plan call,
# FAKE_APPLY_WORD / FAKE_APPLY_RC for the --apply call. Every invocation is
# appended to FAKE_LOG so the test can prove whether apply ran.
CONV="$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py"
cat > "$CONV" <<'EOF'
#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(" ".join(args) + "\n")
word = os.environ.get("FAKE_WORD", "")
rc = int(os.environ.get("FAKE_RC", "0"))
extra = os.environ.get("FAKE_EXTRA_LINE", "")
if extra:
    print(extra)
if "--apply" in args:
    aword = os.environ.get("FAKE_APPLY_WORD", word or "consolidated")
    arc = int(os.environ.get("FAKE_APPLY_RC", "0"))
    print("core-convert: STATUS=%s live=10 expected=10 added=10 retired=0 kept=0 reason=-" % aword)
    raise SystemExit(arc)
if word:
    print("core-convert: STATUS=%s live=54 expected=10 added=10 retired=0 kept=0 reason=-" % word)
else:
    print("core-convert: plan only, no status line")
raise SystemExit(rc)
EOF
chmod +x "$CONV"

run_updater() {  # $1 = mode (full|add|check|off); rest = KEY=VAL env for the run
  local mode="$1"; shift
  { echo 'set -u'
    echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
    extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
    extract_fn _oc_cc_field
    extract_fn oc_convert_core_company
    echo 'oc_convert_core_company convert'
    echo 'oc_run_record_write running ""'
    echo 'oc_run_record_write finished 0'
  } > "$T/step.sh"
  rm -f "$T/box/logs/.update-warnings-"* 2>/dev/null || true
  rm -f "$T/skills/.onboarding-last-run.json"
  env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" \
    SKILLS_DIR="$T/skills" OC_CONFIG="$T/box" LOG_FILE="$T/roll.log" \
    OC_CORE_COMPANY="$mode" FAKE_LOG="$T/fake.log" \
    "$@" bash "$T/step.sh" 2>&1
}

warnings() {  # prints "step|word" per warning in the record, one per line
  python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
for row in rec.get("warnings") or []:
    if isinstance(row, dict):
        print("%s|%s" % (row.get("step"), row.get("word")))
PY
}

check_case() {  # $1 label ; $2 expected: "apply" | "no-apply" ; $3 expected warning word or "-"
  local label="$1" want_apply="$2" want_word="$3" applied warned
  applied=0; grep -q -- '--apply' "$T/fake.log" 2>/dev/null && applied=1
  if [ "$want_apply" = "apply" ] && [ "$applied" != "1" ]; then
    bad "$label: apply was not run"; return
  fi
  if [ "$want_apply" = "no-apply" ] && [ "$applied" = "1" ]; then
    bad "$label: apply ran when the word said nothing to do"; return
  fi
  warned="$(warnings | grep '^core-company|' | head -1 | cut -d'|' -f2)"
  if [ "$want_word" = "-" ]; then
    [ -z "$warned" ] && ok "$label: no warning, no apply where expected" \
      || bad "$label: unexpected core-company warning '$warned'"
  else
    [ "$warned" = "$want_word" ] && ok "$label: warning word '$want_word' recorded, roll continued" \
      || bad "$label: warning word '${warned:-none}', want '$want_word'"
  fi
}

mkdir -p "$T/tmp"

# ---- consolidated: done, never apply --------------------------------------
: > "$T/fake.log"; OUT="$(run_updater full FAKE_WORD=consolidated FAKE_RC=0)"; rc=$?
check_case "consolidated" no-apply -
[ "$rc" = "0" ] && ok "consolidated: the roll continues (rc 0)" || bad "consolidated: rc=$rc"
grep -q 'consolidated' <<<"$OUT" && ok "consolidated: the word is printed" || bad "consolidated: word not printed"

# ---- not-applicable: nothing to do ----------------------------------------
: > "$T/fake.log"; OUT="$(run_updater full FAKE_WORD=not-applicable FAKE_RC=0)"
check_case "not-applicable" no-apply -

# ---- work: apply runs, and its own word decides the outcome ---------------
: > "$T/fake.log"; OUT="$(run_updater full FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD=consolidated)"
check_case "work -> apply" apply -
grep -q -- '--phase convert' "$T/fake.log" && ok "work: the single phase is convert" \
  || bad "work: --phase convert was not passed"
: > "$T/fake.log"; OUT="$(run_updater add FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD=added)"
grep -q -- '--phase add' "$T/fake.log" && ok "work in add mode: --phase add" \
  || bad "work in add mode: --phase add was not passed"

# ---- refused / retire-pending / failed: warnings, never silent ------------
for pair in "refused 2" "retire-pending 3" "failed 4"; do
  set -- $pair
  : > "$T/fake.log"
  OUT="$(run_updater full FAKE_WORD="$1" FAKE_RC="$2")"; rc=$?
  check_case "$1" no-apply "$1"
  [ "$rc" = "0" ] && ok "$1: never stops the roll (rc 0)" || bad "$1: roll stopped rc=$rc"
done

# ---- added / retired: canary success, not a warning -----------------------
for word in added retired; do
  : > "$T/fake.log"
  OUT="$(run_updater full FAKE_WORD="$word" FAKE_RC=0)"
  check_case "$word" no-apply -
done

# ---- a missing STATUS line is failed --------------------------------------
: > "$T/fake.log"; OUT="$(run_updater full FAKE_WORD="" FAKE_RC=0)"
check_case "missing word" no-apply failed

# ---- an unknown word is failed --------------------------------------------
: > "$T/fake.log"; OUT="$(run_updater full FAKE_WORD=banana FAKE_RC=0)"
check_case "unknown word" no-apply failed

# ---- a word its exit code does not explain is not swallowed ----------------
# Part 3 WS2 item 1: "a non-zero exit that the word does not explain: record a
# warning and continue". consolidated expects exit 0, so exit 4 must not pass
# silently: no apply, and either a warning or the status in the record.
: > "$T/fake.log"
OUT="$(run_updater full FAKE_WORD=consolidated FAKE_RC=4)"
applied=0; grep -q -- '--apply' "$T/fake.log" 2>/dev/null && applied=1
warned="$(warnings | grep '^core-company|' | head -1 | cut -d'|' -f2)"
recorded="$(python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
print((rec.get("coreCompany") or {}).get("status") or "")
PY
)"
[ "$applied" = "0" ] && { [ -n "$warned" ] || [ -n "$recorded" ]; } \
  && ok "consolidated with exit 4: no apply, surfaced (warning='${warned:-none}' record='${recorded:-none}')" \
  || bad "consolidated with exit 4 was swallowed (applied=$applied warning='${warned:-none}' record='${recorded:-none}')"

# ---- APPLY branch: a success word with a non-zero exit is failed ----------
# The plan said work (exit 1); the apply printed a success word but exited 4.
# That must be a failed record plus a warning, never a clean "consolidated".
for pair in "full:consolidated" "add:added" "full:retired"; do
  amode="${pair%%:*}"; aword="${pair##*:}"
  : > "$T/fake.log"
  OUT="$(run_updater "$amode" FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD="$aword" FAKE_APPLY_RC=4)"
  warned="$(warnings | grep '^core-company|' | head -1 | cut -d'|' -f2)"
  recorded="$(python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
print((rec.get("coreCompany") or {}).get("status") or "")
PY
)"
  [ "$warned" = "failed" ] && [ "$recorded" != "$aword" ] \
    && ok "apply $aword with exit 4: warning failed, record not '$aword' (record='${recorded:-none}')" \
    || bad "apply $aword with exit 4 looked clean (warning='${warned:-none}' record='${recorded:-none}')"
done

# ---- a `STATUS=` inside reason= is NOT the status word ---------------------
# reason= is free text and carries a client-chosen job name
# ("scheduled job not moved: <name>"). A job called `STATUS=consolidated` must
# never make the record claim the box is consolidated while the converter said
# retire-pending. The reader anchors on the frozen `core-convert: STATUS=` prefix.
LINE='core-convert: retire-pending: scheduled job not moved: STATUS=consolidated'
: > "$T/fake.log"
OUT="$(run_updater full FAKE_WORD=retire-pending FAKE_RC=3 FAKE_EXTRA_LINE="$LINE")"
warned="$(warnings | grep '^core-company|' | head -1 | cut -d'|' -f2)"
recorded="$(python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY'
import json, sys
try:
    rec = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    raise SystemExit(0)
print((rec.get("coreCompany") or {}).get("status") or "")
PY
)"
if [ "$warned" = "consolidated" ] || [ "$recorded" = "consolidated" ]; then
  bad "a client job named STATUS=consolidated became the status (warning='$warned' record='$recorded')"
else
  [ "$warned" = "retire-pending" ] && [ "$recorded" = "retire-pending" ] \
    && ok "a STATUS= inside reason= is not the status word (warning/record retire-pending)" \
    || bad "retire-pending with a STATUS= in reason= recorded warning='${warned:-none}' record='${recorded:-none}'"
fi
# the same line with a number inside reason= must not corrupt live/expected:
# the contract puts those two at fixed positions, so `expected=1` inside
# reason= must never be read as the count (a greedy scan takes the LAST match).
LINE2='core-convert: STATUS=consolidated live=17 expected=17 added=0 retired=0 kept=17 reason=retired 999 agents, expected=1'
: > "$T/fake.log"
OUT="$(run_updater full FAKE_WORD= FAKE_RC=0 FAKE_EXTRA_LINE="$LINE2")"
python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY' \
  && ok "live/expected are read from the contract positions, not from reason=" \
  || bad "live/expected were read out of reason= (counts corrupted)"
import json, sys
cc = (json.load(open(sys.argv[1])).get("coreCompany") or {})
sys.exit(0 if cc.get("live") == 17 and cc.get("expected") == 17 else 1)
PY

# ---- off: nothing at all ---------------------------------------------------
: > "$T/fake.log"; OUT="$(run_updater off FAKE_WORD=work FAKE_RC=1)"
[ ! -s "$T/fake.log" ] && ok "off: the converter is never invoked" || bad "off: converter was invoked"

# ---- the record carries coreCompany {status, live, expected} --------------
: > "$T/fake.log"; OUT="$(run_updater full FAKE_WORD=consolidated FAKE_RC=0)"
python3 -I - "$T/skills/.onboarding-last-run.json" <<'PY' \
  && ok "the record carries coreCompany status/live/expected" \
  || bad "the record lacks coreCompany {status,live,expected}"
import json, sys
rec = json.load(open(sys.argv[1]))
cc = rec.get("coreCompany") or {}
ok = cc.get("status") == "consolidated" and isinstance(cc.get("live"), int) \
     and isinstance(cc.get("expected"), int)
sys.exit(0 if ok else 1)
PY

# ---- U35: a due retired-folder catch-up is not the end of the convert ------
# $1 = what the pending-folder probe says once the catch-up ran (yes|no)
run_catchup() {
  { echo 'set -u'; echo 'oc_run_warn() { :; }'
    echo '_oc_already_converted() { printf no; }; _oc_catchup_pending_with_retired_marker() { printf yes; }'
    echo "_oc_retired_catchup_due() { printf $1; }"
    extract_fn _oc_cc_field; extract_fn _oc_run_retired_catchup; extract_fn oc_convert_core_company
    echo 'oc_convert_core_company convert; echo "FINAL=$_OC_CC_STATUS"'
  } > "$T/step.sh"
  : > "$T/fake.log"
  env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" SKILLS_DIR="$T/skills" LOG_FILE="$T/roll.log" \
    FAKE_LOG="$T/fake.log" FAKE_WORD=work FAKE_RC=1 FAKE_APPLY_WORD="$2" bash "$T/step.sh" 2>&1
}
OUT="$(run_catchup no consolidated)"
{ grep -q -- '--phase catchup-retired' "$T/fake.log" && grep -q -- '--phase convert' "$T/fake.log" && grep -q 'FINAL=consolidated' <<<"$OUT"; } \
  && ok "catch-up left nothing pending: the convert runs in the same pass and decides the word" \
  || bad "catch-up ended the convert (calls: $(tr '\n' ';' < "$T/fake.log")): $OUT"
OUT="$(run_catchup yes retire-pending)"
{ [ "$(wc -l < "$T/fake.log" | tr -d ' ')" = 1 ] && grep -q -- '--phase catchup-retired' "$T/fake.log" && grep -q 'FINAL=failed' <<<"$OUT"; } \
  && ok "folders still pending: catch-up only, no convert, recorded failed" \
  || bad "a still-pending catch-up went on (calls: $(tr '\n' ';' < "$T/fake.log")): $OUT"

# ---- U35: a convert that stopped only on the heads proof runs once more after unification ----------------
# Real main() lines, in their order: the convert call with its latch and the deferred ZHE gate, the shared-file
# unification with what follows it, and the exit-2 verdicts. The scripted converter reads two real files: while
# a department copy differs from the CEO's its apply stops on the heads proof, exactly as the real one does.
SK2="$T/skills2/23-ai-workforce-blueprint/scripts"; mkdir -p "$SK2"
cat > "$SK2/core-company-convert.py" <<'EOS'
import os, sys
if "--prove-consolidated" in sys.argv:
    print("command-center: present"); raise SystemExit(1)
def say(word, rc, reason="-"):
    print("core-convert: STATUS=%s live=10 expected=10 added=0 retired=0 kept=0 reason=%s" % (word, reason))
    raise SystemExit(rc)
equal = open(os.environ["CEO"]).read() == open(os.environ["DEPT"]).read()
if "--apply" not in sys.argv:
    say("work", 1)
open(os.environ["FAKE_LOG"], "a").write("apply\n")
if os.environ.get("OTHER"):
    say(os.environ["OTHER"].split("|")[0], int(os.environ["OTHER"].split("|")[1]), os.environ["OTHER"].split("|")[2])
if not equal or os.environ.get("STUCK"):
    say("retire-pending", 3, "heads proof: shared copy differs from the CEO's: dept-x/AGENTS.md; a note")
say("consolidated", 0)
EOS
# the gate behind the deferral: it passes once the department copy is the CEO's, unless ZHE_BAD is set
printf 'import os, sys\nok = open(os.environ["CEO"]).read() == open(os.environ["DEPT"]).read() and not os.environ.get("ZHE_BAD")\nprint("OVERALL: PASS" if ok else "  [FAIL] agents_md_doctrine: x")\nsys.exit(0 if ok else 1)\n' > "$SK2/prove-zhe.py"
{ echo 'set -euo pipefail'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
  extract_block '#=== BEGIN DEC8-UPDATE-ORDER-V1' '#=== END DEC8-UPDATE-ORDER-V1'
  extract_fn _oc_cc_field; extract_fn oc_convert_core_company; extract_fn _oc_convert_again_after_unify
  extract_fn _oc_prove_deferred_zhe; extract_fn _oc_guard_before_registration
  cat <<'EOS'
_oc_journal_deleted_ids() { :; }; _oc_strip_journal_deleted() { :; }; _oc_half_converted() { printf yes; }
_oc_copy_mode() { return 1; }; oc_core_files() { :; }
link_shared_core_files() { [ "${UNIFY_RC:-0}" = 0 ] && cp "$CEO" "$DEPT"; return "${UNIFY_RC:-0}"; }
_CC_CONVERT_FATAL=no; _CC_CONVERT_DETAIL=""; _CC_REFRESH_FATAL="${REFRESH_FATAL:-no}"; _SHAREDCORE_STATUS=ok
_OC_RUN_RECORD_ARMED=1
upd() {
if [ -n "${GUARD_REFUSED:-}" ]; then
  _oc_guard_before_registration "$CEO" || true   # main() skips the whole convert section after this refusal
else
EOS
  awk '/^  oc_convert_core_company convert$/{f=1} f{print} f && /^  oc_dec8_record_cc_from_call$/{exit}' "$US"
  echo 'fi'
  awk '/^  if link_shared_core_files; then$/{f=1} /^  # v17\.0\.21: make roll-time activation/{exit} f{print}' "$US"
  awk '/^  # ONB-UNIFYORDER: unification failed after the stamp/{f=1} /_REASONING_GUARD_RC:-0/{exit} f{print}' "$US"
  echo 'return 0; }'
  echo 'rc=0; upd || rc=$?; oc_run_record_write finished "$rc"; echo "RC=$rc"'
} > "$T/timing.sh"
bash -n "$T/timing.sh" || bad "U35 the extracted updater lines do not parse"
# timing <zheGateStatus> [KEY=VAL ...] -> sets OUT, RC, N (applies) and REC (word, core-company warnings, first-pass rows)
timing() {
  local zhe="$1"; shift
  rm -rf "$T/box2"; mkdir -p "$T/box2/logs" "$T/box2/ws"; : > "$T/fake.log"
  rm -f "$T/skills2/.onboarding-last-run.json"
  printf 'rules of this run\n' > "$T/box2/ceo.md"; printf 'rules of the last run\n' > "$T/box2/dept.md"
  printf '{"zheGateStatus":"%s","commandCenterStatus":"done"}' "$zhe" > "$T/box2/ws/.workforce-build-state.json"
  OUT="$(env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" SKILLS_DIR="$T/skills2" OC_CONFIG="$T/box2" \
    OC_ROOT="$T/box2" OC_WORKSPACE_DEFAULT="$T/box2/ws" LOG_FILE="$T/box2/roll.log" FAKE_LOG="$T/fake.log" \
    CEO="$T/box2/ceo.md" DEPT="$T/box2/dept.md" "$@" bash "$T/timing.sh" 2>&1)"
  RC="$(sed -n 's/^RC=//p' <<<"$OUT")"; N="$(grep -c apply "$T/fake.log")"
  REC="$(python3 -I -c 'import json,sys
r = json.load(open(sys.argv[1])); s = [w["step"] for w in r["warnings"]]
print(r["coreCompany"]["status"], s.count("core-company"), s.count("core-company-first-pass"), json.load(open(sys.argv[2]))["zheGateStatus"])' \
    "$T/skills2/.onboarding-last-run.json" "$T/box2/ws/.workforce-build-state.json" 2>&1)"
}
want() {  # want <rc> <applies> <label>
  { [ "$RC" = "$1" ] && [ "$N" = "$2" ]; } && ok "U35 $3 (rc $RC, $N applies, record: $REC)" \
    || bad "U35 $3: rc=$RC want $1, applies=$N want $2, record: $REC; $OUT"
}
HEADS_LINE="retire-pending|3|scheduled job not moved: heads proof: weekly"
timing pass; want 0 2 "heads proof only, copies made equal later in the run: the second pass clears the latch"
[ "$REC" = "consolidated 0 2 pass" ] && ok "U35 the record ends consolidated and still names the first pass" || bad "U35 record after a cleared first pass: $REC"
timing pass OTHER="retire-pending|3|scheduled jobs unread"; want 2 1 "another reason: no second pass"
timing pass OTHER="$HEADS_LINE"; want 2 1 "a job named after the heads proof is not the heads proof"
timing pass OTHER="failed|4|heads proof: x"; want 2 1 "another word: no second pass"
timing pass STUCK=1; want 2 2 "the heads proof fails again: exactly two passes, still latched"
grep -q 'after its second pass' <<<"$OUT" && ok "U35 the verdict names the second pass" || bad "U35 verdict after two failures: $OUT"
timing pass OTHER="consolidated|0|-"; want 0 1 "consolidated at once: one pass"
timing pass UNIFY_RC=1; want 1 1 "unification failed: no second pass"
timing pass REFRESH_FATAL=yes; want 2 2 "a refresh failure keeps its own latch when the second pass is consolidated"
{ grep -q 'COMMAND CENTER REFRESH FAILED' <<<"$OUT" && ! grep -q 'CONVERSION DID NOT FINISH' <<<"$OUT"; } \
  && ok "U35 only the refresh is named" || bad "U35 verdict with a refresh failure: $OUT"
timing pass OC_CORE_COMPANY=off; want 0 0 "off: neither pass runs"
timing pass GUARD_REFUSED=1; want 0 2 "the registration guard stopped on the heads proof: the second pass still finishes the box"
timing pass GUARD_REFUSED=1 STUCK=1; want 2 2 "the registration guard stopped on the heads proof twice: the run is no success"
timing deferred-until-conversion; want 0 2 "deferred ZHE gate: judged after the second pass, and it passes"
[ "$REC" = "consolidated 0 2 pass" ] || bad "U35 deferred gate after the second pass: $REC"
timing deferred-until-conversion ZHE_BAD=1; want 2 2 "deferred ZHE gate still failing after the second pass keeps the run latched"
[ "$REC" = "consolidated 0 2 failed" ] || bad "U35 failed deferred gate: $REC"
timing deferred-until-conversion UNIFY_RC=1; want 1 1 "unification failed: the deferred gate is still judged"
case "$REC" in *" failed") ;; *) bad "U35 the gate was left deferred: $REC" ;; esac

exit $fail
