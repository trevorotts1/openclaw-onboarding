#!/usr/bin/env bash
# Dec 19 fix: every numbered updater step prints a START and an END line with the
# US Eastern 12-hour clock time and elapsed seconds; and no file tells a client to
# give sshd-keygen-wrapper Full Disk Access (the real cause was a stuck sandboxd).
# Runs the REAL helper blocks extracted from update-skills.sh and weekly-full-update.sh.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok()  { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
chk() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }

TIME_RE='[0-9]{2}:[0-9]{2}:[0-9]{2} (AM|PM) Eastern'

# --- update-skills.sh: the STEP-CLOCK block, extracted and run ---------------
BLK="$(sed -n '/^#=== BEGIN STEP-CLOCK ===/,/^#=== END STEP-CLOCK ===/p' "$REPO/update-skills.sh")"
chk "update-skills.sh has the STEP-CLOCK block" '[ -n "$BLK" ]'
OUT="$(TZ=UTC bash -c "$BLK
oc_step_begin 'alpha'; sleep 1; oc_step_begin 'beta'; oc_step_end; oc_step_end" 2>&1)"
chk "START line has Eastern 12-hour time" 'printf "%s\n" "$OUT" | grep -Eq "START alpha at $TIME_RE"'
chk "END line has Eastern time and elapsed seconds" 'printf "%s\n" "$OUT" | grep -Eq "END   alpha at $TIME_RE, [1-9][0-9]*s elapsed"'
chk "starting a step closes the open one first" '[ "$(printf "%s\n" "$OUT" | grep -n "END   alpha" | cut -d: -f1)" -lt "$(printf "%s\n" "$OUT" | grep -n "START beta" | cut -d: -f1)" ]'
chk "a closed step is not closed twice" '[ "$(printf "%s\n" "$OUT" | grep -c "END   beta")" = 1 ]'
EAST="$(TZ=America/New_York date '+%I:%M')"
chk "clock is Eastern even when TZ=UTC" 'printf "%s\n" "$OUT" | grep -q "START alpha at $EAST"'
chk "no 24-hour or Z time" '! printf "%s\n" "$OUT" | grep -Eq "[0-9]Z|(1[3-9]|2[0-3]):[0-9]{2}:[0-9]{2}"'

# --- every numbered step is marked, and the exit trap closes the last one -----
for lab in 'U6b persona index' 'U6c SOP library' 'U6c1b craft-cluster SOPs' 'U6c2 SOP embeddings' \
           'U6d Command Center config' 'step 1 installer' 'step 2 CORE_UPDATES merge' 'step 3 OS prereqs' 'step 5 prereq check'; do
  chk "step marked: $lab" 'grep -qF "oc_step_begin \"" "$REPO/update-skills.sh" && grep -F "oc_step_begin \"" "$REPO/update-skills.sh" | grep -qF "$lab"'
done
chk "exit trap closes the last step" 'sed -n "/^oc_update_exit_trap() {/,/^}/p" "$REPO/update-skills.sh" | grep -q "oc_step_end"'
# The extracted U6c / U6c2 blocks run in other tests without the helper: no mark may sit inside them.
chk "no step mark inside the extracted U6c block" '! sed -n "/>>> U6C-SOP-LIBRARY-BEGIN/,/<<< U6C-SOP-LIBRARY-END/p" "$REPO/update-skills.sh" | grep -q "oc_step_"'
chk "no step mark inside the extracted U6c2 block" '! sed -n "/>>> U6C2-SOP-EMBEDDINGS-BEGIN/,/<<< U6C2-SOP-EMBEDDINGS-END/p" "$REPO/update-skills.sh" | grep -q "oc_step_"'
# The existing "already current" tests still skip the heavy work.
chk "U6c still skips when the library is already canonical" 'grep -q "SOP library already at/above canonical population" "$REPO/update-skills.sh"'
chk "U6c2 still skips when embeddings are already populated" 'grep -q "SOP embeddings already at/above manifest sop_count" "$REPO/update-skills.sh"'

# --- weekly-full-update.sh: the stage helpers, extracted and run --------------
W="$REPO/scripts/weekly-full-update.sh"
WBLK="$(sed -n '/^log() {/p' "$W"; sed -n '/^_wfu_clock() {/,/^_wfu_heartbeat_start() {/p' "$W" | sed '$d')"
WOUT="$(TZ=UTC bash -c "WFU_STARTED_AT=\$(date +%s)
$WBLK
_wfu_stage_begin one; sleep 1; _wfu_stage one" 2>&1)"
chk "weekly: step START with Eastern time" 'printf "%s\n" "$WOUT" | grep -Eq "step START one at $TIME_RE"'
chk "weekly: step END with Eastern time and elapsed" 'printf "%s\n" "$WOUT" | grep -Eq "step END one at $TIME_RE, [1-9][0-9]*s elapsed"'
chk "weekly: all three stages announce a start" '[ "$(grep -c "^[ ]*_wfu_stage_begin \"" "$W")" = 3 ]'

# --- the wrong Full Disk Access advice is gone everywhere ---------------------
chk "no file tells anyone to use sshd-keygen-wrapper (history in CHANGELOG and this test excepted)" \
  '! git -C "$REPO" grep -nI "sshd-keygen-wrapper" -- . ":(exclude)CHANGELOG.md" ":(exclude)tests/" | grep .'

echo "----------------------------------------"
echo "  PASS: $PASS    FAIL: $FAIL"
[ "$FAIL" -eq 0 ]
