#!/usr/bin/env bash
# WS20-a / A20 -- the update's own completion note carries the reorganisation
# sentence exactly once. Sources the real oc_convert_core_company and the real
# completion-note block out of update-skills.sh; the converter is a stand-in
# that follows the contract (CLIENT-NOTE only on the first consolidated apply).
#   n1 first converting run: the sentence is in the completion note once
#   n2 second run (converter prints no CLIENT-NOTE): not at all
#   n3 refused run: not at all
#   n4 a consolidated word with a non-zero exit: not at all
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="$REPO/update-skills.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/oc-a20-relay.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
trap 'rm -rf "$T"' EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }
SENT="Your team was reorganized: a CEO and a leader for each department. Nothing was deleted. Everything they knew is still there."

awk 'index($0, "oc_convert_core_company() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US" > "$T/fn.sh"
awk 'index($0, "_oc_cc_field() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US" > "$T/field.sh"
awk '/^  if \[ -n "\$\{_OC_CC_CLIENT_NOTE:-\}" \]; then$/ { f = 1 } f { print } f && /^  fi$/ { exit }' "$US" > "$T/note.sh"
[ -s "$T/fn.sh" ] && [ -s "$T/field.sh" ] && [ -s "$T/note.sh" ] || { echo "FAIL could not extract blocks"; exit 1; }

mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts"
cat > "$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py" <<PY
import os, sys
mode = os.environ["FAKE_MODE"]
if "--apply" not in sys.argv:
    print("core-convert: STATUS=work live=20 expected=15 added=0 retired=0 kept=0 reason=-"); sys.exit(1)
if mode == "first":
    print("CLIENT-NOTE: $SENT")
    print("core-convert: STATUS=consolidated live=15 expected=15 added=0 retired=0 kept=0 reason=-"); sys.exit(0)
if mode == "second":
    print("core-convert: STATUS=consolidated live=15 expected=15 added=0 retired=0 kept=0 reason=-"); sys.exit(0)
if mode == "badrc":
    print("CLIENT-NOTE: $SENT")
    print("core-convert: STATUS=consolidated live=15 expected=15 added=0 retired=0 kept=0 reason=-"); sys.exit(3)
print("core-convert: STATUS=refused live=20 expected=15 added=0 retired=0 kept=0 reason=interview"); sys.exit(2)
PY

run_note() {  # $1 = fake mode ; prints the completion note headline
  FAKE_MODE="$1" SKILLS_DIR="$T/skills" LOG_FILE="$T/log" OC_CONFIG="$T/oc" \
  bash -c '
    oc_run_warn() { :; }
    _OC_CC_CLIENT_NOTE=""
    . "$1"; . "$2"
    oc_convert_core_company convert >/dev/null 2>&1
    _TG_HEADLINE="HEAD"
    . "$3" >/dev/null
    printf "%s\n" "$_TG_HEADLINE"
  ' _ "$T/field.sh" "$T/fn.sh" "$T/note.sh" 2>/dev/null
}
count() { printf '%s\n' "$1" | grep -cF "$SENT"; }

o="$(run_note first)";  [ "$(count "$o")" = 1 ] && ok n1 || bad "n1 got $(count "$o")"
o="$(run_note second)"; [ "$(count "$o")" = 0 ] && ok n2 || bad "n2 got $(count "$o")"
o="$(run_note refused)"; [ "$(count "$o")" = 0 ] && ok n3 || bad "n3 got $(count "$o")"
o="$(run_note badrc)";  [ "$(count "$o")" = 0 ] && ok n4 || bad "n4 got $(count "$o")"
exit "$fail"
