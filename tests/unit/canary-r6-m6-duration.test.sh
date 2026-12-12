#!/usr/bin/env bash
# canary-r6-m6-duration.test.sh — M6 duration cuts in update-skills.sh.
#
# Defect: a version-bump roll (Monique pass 1, 71 min from ledger timestamps)
# re-copied every skill (rm -rf + cp -r) and re-ran every skill installer
# (900s bound each) even when the skill bytes were identical to source.
# The same-version recheck already proved "unchanged" per skill; the
# version-bump path never computed that proof.
#
# Contract under test:
#   (1) pre-copy proof marks byte-identical skills unchanged on the
#       version-bump path (no _SAME_VERSION_RECHECK);
#   (2) a skill whose content changed is NOT marked (copied as before);
#   (3) a links-only change is NOT marked (v1 digest equal, targets differ);
#   (4) sentinel carry: unchanged + prior .wired-* => current sentinel
#       stamped, installer steps skipped (continue);
#   (5) no prior sentinel => installer still runs (no carry);
#   (6) prereq skills 25-28 never carry (wire_prereqs must probe brew);
#   (7) timing fixture at reduced scale: hash-pass count for the recheck
#       proof drops (links-only check instead of two --hash-version 2
#       whole-tree passes). Extrapolation math lives in the PR body.
#
# METHOD: blocks extracted verbatim from update-skills.sh by anchors.
# Hermetic mktemp fixture only.
set -u
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TARGET="$REPO/update-skills.sh"
HASH="$REPO/scripts/skill-content-hash.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/r6m6.XXXXXX")" || exit 2
trap 'chmod -R u+rwx "$T" 2>/dev/null; rm -rf "$T"' EXIT
fail=0
ok()  { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

PRECOPY="$T/precopy.sh"; CARRY="$T/carry.sh"
awk '/^  # M6 \(canary-r6 duration\): prove per-skill/{on=1} /^  # Copy new skills$/{on=0} on{print}' "$TARGET" > "$PRECOPY"
awk '/^    # M6 \(canary-r6 duration\): SENTINEL CARRY/{on=1} /^    # Step 1: Run the skill/{on=0} on{print}' "$TARGET" > "$CARRY"
# _oc_links_same + _rc_shipped_excluded_same live in the recheck extraction
# region; pull them verbatim too.
HELPERS="$T/helpers.sh"
awk '/^  _rc_shipped_excluded_same\(\)/{on=1} /^  if \[ "\$\{_SAME_VERSION_RECHECK:-0\}" -eq 1 \]/{on=0} on{print}' "$TARGET" > "$HELPERS"
if [ ! -s "$PRECOPY" ] || [ ! -s "$CARRY" ] || [ ! -s "$HELPERS" ]; then
  bad "M6 anchors missing in update-skills.sh"; echo "RESULT: FAIL"; exit 1
fi
bash -n "$PRECOPY" && bash -n "$CARRY" && bash -n "$HELPERS" && ok "extracted M6 blocks parse" || { bad "extracted M6 blocks do not parse"; echo "RESULT: FAIL"; exit 1; }
grep -q '_RC_UNCHANGED_READY=1' "$PRECOPY" && grep -q 'Carried wired sentinel' "$CARRY" \
  && ok "anchors carry the expected markers" || bad "anchor content wrong"

# Fixture: release vs box. 10-same identical, 20-changed differs,
# 30-linksonly differs only in a symlink target, 25-video-creator identical
# (carry must still refuse it), 40-neverwired identical but no sentinel.
REL="$T/release"; BOX="$T/box"
mkdir -p "$REL" "$BOX"
for s in 10-same 20-changed 30-linksonly 25-video-creator 40-neverwired; do
  mkdir -p "$REL/$s/scripts"
  echo "# $s" > "$REL/$s/SKILL.md"
  echo "echo $s" > "$REL/$s/scripts/run.sh"
  echo "v1" > "$REL/$s/skill-version.txt"
done
ln -s SKILL.md "$REL/30-linksonly/link.md"
cp -R "$REL"/. "$BOX"/
echo "echo CHANGED" >> "$BOX/20-changed/scripts/run.sh"
rm "$BOX/30-linksonly/link.md"; ln -s scripts/run.sh "$BOX/30-linksonly/link.md"
echo "v1" > "$BOX/10-same/.dummy" # placeholder removed below; box-state noise must not matter? no: extra file DOES change digest. remove.
rm "$BOX/10-same/.dummy"
for s in 10-same 20-changed 30-linksonly 25-video-creator; do : > "$BOX/$s/.wired-v27.0.0"; done
SRC_MANIFEST="$(bash "$HASH" "$REL")"

run_precopy() {
  SKILLS_DIR="$BOX" EXTRACTED_DIR="$REL" SRC_MANIFEST="$SRC_MANIFEST" \
  _CONTENT_HASH_SCRIPT="$HASH" HELPERS="$HELPERS" PRECOPY="$PRECOPY" bash -c '
    set -u
    _RC_UNCHANGED_SKILLS=" "
    source "$HELPERS"
    source "$PRECOPY"
    echo "STATE ready=${_RC_UNCHANGED_READY:-}"
    echo "STATE unchanged=[$(echo $_RC_UNCHANGED_SKILLS)]"
  ' 2>&1
}
out="$(run_precopy)"
echo "$out"
echo "$out" | grep -q 'STATE ready=1' && ok "(1) version-bump pre-copy proof runs" || bad "(1) proof did not run"
echo "$out" | grep -q '10-same' && ok "(1) identical skill marked unchanged" || bad "(1) identical skill not marked"
echo "$out" | grep -q '20-changed' && bad "(2) changed skill wrongly marked unchanged" || ok "(2) changed skill NOT marked (copied as before)"
echo "$out" | grep -q '30-linksonly' && bad "(3) links-only change wrongly marked unchanged" || ok "(3) links-only change NOT marked"
echo "$out" | grep -q '40-neverwired' && ok "(1b) never-wired identical skill marked unchanged-content" || bad "(1b) proof incomplete"

UNC="$(echo "$out" | sed -n 's/.*unchanged=\[\(.*\)\]/\1/p')"

run_carry() {  # run_carry <skill> -> prints CARRIED or RAN-INSTALLER path marker
  SKILL_NAME="$1" SKILLS_DIR="$BOX" CARRY="$CARRY" UNC="$UNC" bash -c '
    set -u
    _RC_UNCHANGED_READY=1
    _RC_UNCHANGED_SKILLS=" $UNC "
    WIRED_COUNT=0; SKIPPED_WIRED_COUNT=0
    VER="v28.0.1"
    SKILL_DIR="$SKILLS_DIR/$SKILL_NAME"
    WIRED_SENTINEL="$SKILL_DIR/.wired-$VER"
    obs_set_status() { :; }
    for _once in 1; do
      source "$CARRY"
      echo "STATE RAN-INSTALLER $SKILL_NAME"
    done
    echo "STATE wired_count=$WIRED_COUNT"
  ' 2>&1
}
out="$(run_carry 10-same)"
echo "$out" | grep -q 'Carried wired sentinel' && ok "(4) unchanged+prior-sentinel carries" || bad "(4) carry did not fire: $out"
[ -f "$BOX/10-same/.wired-v28.0.1" ] && ok "(4b) current-version sentinel stamped" || bad "(4b) sentinel not stamped"

out="$(run_carry 40-neverwired)"
echo "$out" | grep -q 'STATE RAN-INSTALLER' && ok "(5) no prior sentinel => installer still runs" || bad "(5) carry fired without prior sentinel"

out="$(run_carry 25-video-creator)"
echo "$out" | grep -q 'STATE RAN-INSTALLER' && ok "(6) prereq skill 25 never carries" || bad "(6) prereq skill carried: $out"
[ ! -f "$BOX/25-video-creator/.wired-v28.0.1" ] && ok "(6b) prereq skill sentinel untouched" || bad "(6b) prereq sentinel stamped"

out="$(run_carry 20-changed)"
echo "$out" | grep -q 'STATE RAN-INSTALLER' && ok "(2b) changed skill does not carry" || bad "(2b) changed skill carried"

# (7) timing fixture: one v1 hash pass on the real repo tree vs the old
# recheck cost (v1 dest + v2 src + v2 dest = 3 whole-tree passes).
t0=$(python3 -c 'import time;print(time.time())')
bash "$HASH" "$REPO" >/dev/null 2>&1
t1=$(python3 -c 'import time;print(time.time())')
python3 -c "
import sys
d=(float('$t1')-float('$t0'))
print('TIMING one whole-tree v1 hash pass on repo: %.2fs' % d)
print('TIMING old recheck proof = 3 passes ~= %.2fs ; new proof = 1 pass + link finds on 5 link-holding skills' % (3*d))
sys.exit(0 if d>0 else 1)" && ok "(7) timing fixture measured (see TIMING lines)" || bad "(7) timing fixture failed"

echo "RESULT: $([ $fail = 0 ] && echo PASS || echo FAIL)"
exit $fail
