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

exit $fail
