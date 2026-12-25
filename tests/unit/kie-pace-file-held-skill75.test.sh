#!/usr/bin/env bash
# The KIE pace file reaches a box whose Skill 75 is held, outside --only, or not there at all.
#
# THE DEFECT: update-skills.sh always refreshes shared-utils/, so kie_counter.py lands, but the x11
# gate holds an existing Skill 75. When that folder predates references/speed-limits.json the counter
# finds no pace and refuses every paid KIE job. The updater now adds that one file when it is missing.
# With no Skill 75 the file goes under the counter's second folder name, drama-song-ad-factory.
#
# METHOD: the copy loop, the shared-utils refresh, A2.5 and A3 are cut VERBATIM out of
# update-skills.sh by anchors that also exist without the repair, so an unrepaired updater runs here
# and fails on behaviour. UPDATER_UNDER_TEST points at another copy. Scratch folders and scratch HOME
# only: no network, no box, no KIE job.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
TARGET="${UPDATER_UNDER_TEST:-$REPO/update-skills.sh}"
S75=75-drama-song-ad-factory
REL=references/speed-limits.json
PASS=0; FAIL=0
check() { if eval "$2"; then echo "  PASS: $1"; PASS=$((PASS+1)); else echo "  FAIL: $1"; FAIL=$((FAIL+1)); fi; }

WORK="$(mktemp -d)"; WORK="$(cd "$WORK" && pwd -P)"
trap 'chmod -R u+w "$WORK" 2>/dev/null; rm -rf "$WORK"' EXIT
mkdir -p "$WORK/tmp"

# --- cut the real blocks out of the updater ----------------------------------
LIB="$WORK/roll.sh"
{
  echo 'set -euo pipefail'
  echo 'oc_skill_box_state_save() { :; }; oc_skill_box_state_restore() { :; }'
  echo 'oc_remove_tree_guarded() { rm -rf "$1"; }; oc_dec8_record_existing_step() { :; }'
  echo '_c8_convert_before_gate_exit() { :; }'
  awk '/^_ocs_tree_compare\(\) \{/{on=1} on{print} on && /^}/{exit}' "$TARGET"
  echo '_X11_CONTENT_GATE_SKIP=" "; _X11_PRESERVE_EXCLUDE=""; NEW_SKILLS_CSV=""; SKIPPED_COUNT=0; TEMP_EXTRACT=""; TEMP_ZIP=""'
  echo '_CONTENT_HASH_SCRIPT="$REPO/scripts/skill-content-hash.sh"; SRC_MANIFEST="$(bash "$_CONTENT_HASH_SCRIPT" "$EXTRACTED_DIR")"'
  awk '/^  for SKILL_DIR in "\$EXTRACTED_DIR"\/\[0-9\]\*\/; do/{on=1} on{print} on && /^  done$/{exit}' "$TARGET"
  awk '/^  _SHAREDUTILS_STATUS="ok"$/{on=1} /^  # >>> DECISION-MODE-PRESERVE-BEGIN/{exit} on{print}' "$TARGET"
  awk '/^  if \[ -n "\$SRC_MANIFEST" \] && \[ -f "\$_CONTENT_HASH_SCRIPT" \]; then$/{on=1} on{print} on && /^  fi$/{exit}' "$TARGET"
  awk '/^  _A3_GATE_PASS=1$/{on=1} on{print} on && /^  fi$/{exit}' "$TARGET"
  echo 'echo ROLL_FINISHED'
} > "$LIB"
for a in 'X11-GATE-BEGIN' 'cp -R "$EXTRACTED_DIR/shared-utils/." ' '[A2.5] Early content-gate PASSED' '[A3] Content-gate PASSED'; do
  grep -qF -- "$a" "$LIB" || { echo "FATAL: anchor drifted, block not cut: $a"; exit 2; }
done
bash -n "$LIB" || exit 2

# --- a small release: the real gate, the real pace file, the real counter ------
SRC="$WORK/release"
mkdir -p "$SRC/$S75/scripts/core" "$SRC/$S75/references" "$SRC/01-other" "$SRC/shared-utils"
for f in x11_install_gate.sh release_gate_cli.py apply_release_gate.py; do
  cp "$REPO/$S75/scripts/core/$f" "$SRC/$S75/scripts/core/"
done
cp "$REPO/$S75/$REL" "$SRC/$S75/$REL"
echo new > "$SRC/$S75/SKILL.md"
echo other > "$SRC/01-other/SKILL.md"
cp "$REPO/shared-utils/kie_counter.py" "$SRC/shared-utils/"

old_box() {   # an installed Skill 75 from before the pace file, with a client edit in it. The gate holds
              # it for the link that leads outside; without one an older Skill 75 is replaced.
  B="$WORK/$1"; L="$B/.openclaw/skills/$S75"
  mkdir -p "$L/references"; echo old > "$L/SKILL.md"; echo mine > "$L/references/client.md"
  ln -s /nowhere/outside "$L/outside"
}
roll() {      # $1 = --only list ('' = full roll)
  OUT="$(env -u S75_X11_GATE_MODE -u S75_X11_RECORDS_DIR -u OPENCLAW_HOME -u OPENCLAW_SKILLS_DIR \
    HOME="$B" TMPDIR="$WORK/tmp" REPO="$REPO" EXTRACTED_DIR="$SRC" SKILLS_DIR="$B/.openclaw/skills" \
    ONLY_SKILLS="$1" bash "$LIB" 2>&1)"; RC=$?
}
tree() { (cd "$1" && find . \( -type f -o -type l \) | LC_ALL=C sort | while IFS= read -r f; do
           if [ -L "$f" ]; then echo "$f -> $(readlink "$f")"; else echo "$f $(cksum < "$f")"; fi; done); }
pace() { env -u OPENCLAW_SKILLS_DIR HOME="$B" python3 -I -B -c 'import sys; sys.path.insert(0, sys.argv[1])
import kie_counter; print(kie_counter.pace())' "$B/.openclaw/skills/shared-utils" 2>/dev/null; }
finished() { [ "$RC" -eq 0 ] && case "$OUT" in *ROLL_FINISHED*) true ;; *) false ;; esac; }
says() { case "$OUT" in *"$1"*) true ;; *) false ;; esac; }

echo "== held Skill 75 without the pace file"
old_box held; before="$(tree "$L")"; roll ''
check "the gate still holds Skill 75" 'says "[x11-gate] HOLD"'
check "the release's pace file is there, byte for byte" 'cmp -s "$SRC/$S75/$REL" "$L/$REL"'
check "nothing else in the folder changed" '[ "$(tree "$L" | grep -vF "./$REL ")" = "$before" ]'
check "the delivered counter gives a pace" '[ "$(pace)" = "(20, 10.0)" ]'
check "A2.5 and A3 pass and name the held folder" 'finished && says "[A2.5] skipped held skill(s)" && says "[A3] skipped held skill(s)"'
check "no refusal warning" '! says "will be refused"'
after="$(tree "$L")"; roll ''
check "a second roll changes nothing and stays held" 'finished && says "[x11-gate] HOLD" && ! says "added the missing" && [ "$(tree "$L")" = "$after" ]'

echo "== control: the same tree outside the held list still fails A2.5"
sed 's/^\( *\*) \)_X11_CONTENT_GATE_SKIP=.*;;$/\1: ;;/' "$LIB" > "$WORK/noskip.sh"
cmp -s "$LIB" "$WORK/noskip.sh" && { echo "FATAL: control did not change the block"; exit 2; }
LIB_KEEP="$LIB"; LIB="$WORK/noskip.sh"; roll ''; LIB="$LIB_KEEP"
check "the content gate is live" '[ "$RC" -eq 1 ] && says "A2.5 EARLY CONTENT-GATE FAILED"'

echo "== --only another skill, old Skill 75 on the box"
old_box only; roll 01
check "the pace file is added" 'finished && cmp -s "$SRC/$S75/$REL" "$L/$REL"'
check "Skill 75 itself is not updated" '[ "$(cat "$L/SKILL.md")" = old ]'

echo "== what is already there is never touched"
old_box existing; echo '{"pacing": {"requests_per_window": 20, "window_seconds": 15.0}}' > "$L/$REL"
before="$(tree "$L")"; roll ''
check "an old pace file stays" 'finished && [ "$(tree "$L")" = "$before" ] && [ "$(pace)" = "(20, 15.0)" ]'
old_box broken; echo 'not json' > "$L/$REL"; before="$(tree "$L")"; roll ''
check "a changed, unusable file stays; one warning, the roll goes on" 'finished && [ "$(tree "$L")" = "$before" ] && says "will be refused"'
old_box link; ln -s "$WORK/nowhere.json" "$L/$REL"; before="$(tree "$L")"; roll ''
check "a dead link in its place stays, nothing is written through it" 'finished && [ "$(tree "$L")" = "$before" ] && [ ! -e "$WORK/nowhere.json" ]'
old_box dirlink; rm -r "$L/references"; mkdir "$WORK/outside"; ln -s "$WORK/outside" "$L/references"; roll ''
check "a references link gets nothing" 'finished && [ -L "$L/references" ] && [ -z "$(ls -A "$WORK/outside")" ]'
old_box toplink; mv "$L" "$WORK/elsewhere"; ln -s "$WORK/elsewhere" "$L"; before="$(tree "$WORK/elsewhere")"; roll ''
check "a linked Skill 75 folder gets nothing" 'finished && [ -L "$L" ] && [ "$(tree "$WORK/elsewhere")" = "$before" ]'

echo "== it cannot be written"
old_box nowrite; rm -r "$L/references"; echo x > "$L/references"; before="$(tree "$L")"; roll ''
check "one plain line, the roll goes on, the folder is unchanged" 'finished && [ "$(printf "%s\n" "$OUT" | grep -c "could not write")" = 1 ] && [ "$(tree "$L")" = "$before" ]'

echo "== no Skill 75, or an empty one, and --only another skill"
B="$WORK/none"; L="$B/.openclaw/skills/$S75"; N="$B/.openclaw/skills/drama-song-ad-factory"
mkdir -p "$B/.openclaw/skills"; roll 01
check "the delivered counter gives a pace" 'finished && [ "$(pace)" = "(20, 10.0)" ] && ! says "will be refused"'
check "no half Skill 75 folder is made; the second folder holds this one file" '[ ! -e "$L" ] && [ "$(tree "$N")" = "./$REL $(cksum < "$SRC/$S75/$REL")" ]'
check "no working file stays behind" '[ -z "$(find "$WORK" -name ".kie-pace*")" ]'
rm -rf "$N"; mkdir "$L"; roll 01
check "an empty folder stays empty (one file would make the gate hold it)" 'finished && [ -z "$(ls -A "$L")" ] && [ "$(pace)" = "(20, 10.0)" ]'
roll ''
check "the next full roll installs Skill 75 whole" 'finished && [ "$(tree "$L")" = "$(tree "$SRC/$S75")" ] && ! says "will be refused"'
rm -rf "$L" "$N"; mkdir "$N"; echo mine > "$N/SKILL.md"; roll 01
check "a drama-song-ad-factory folder that is not ours gets nothing; one warning" 'finished && [ "$(ls -A "$N")" = SKILL.md ] && says "will be refused"'

echo "== the ways that need no repair"
old_box same; rm -r "$L"; cp -R "$SRC/$S75" "$L"; rm "$L/$REL"
digest() { bash "$REPO/scripts/skill-content-hash.sh" "$1" | grep "^$S75|"; }
check "same version: the recheck sees this one missing file as drift, so the full pass runs" \
  '[ -n "$(digest "$SRC")" ] && [ "$(digest "$SRC")" != "$(digest "$B/.openclaw/skills")" ]'
old_box install
awk '/^    for ITEM in "\$SKILL_DIR"\/\*; do$/{on=1} on{print} on && /^    done$/{exit}' "$REPO/install.sh" > "$WORK/copy.sh"
grep -qF 'cp -R "$ITEM" "$SKILLS_DIR/$SKILL_NAME/"' "$WORK/copy.sh" || { echo "FATAL: anchor drifted, install.sh copy not cut"; exit 2; }
SKILL_DIR="$SRC/$S75" SKILL_NAME="$S75" SKILLS_DIR="$B/.openclaw/skills" bash -euc '_oc_prepare_overlay_links() { :; }; . "$1"' _ "$WORK/copy.sh"
check "install.sh holds nothing: its copy brings the file to an old Skill 75" 'cmp -s "$SRC/$S75/$REL" "$L/$REL" && [ "$(cat "$L/references/client.md")" = mine ]'

echo "== a release without the file"
old_box norelease; before="$(tree "$L")"; rm "$SRC/$S75/$REL"; roll ''
check "nothing is written, one warning, the roll goes on" 'finished && [ "$(tree "$L")" = "$before" ] && says "will be refused"'

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
