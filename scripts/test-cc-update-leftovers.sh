#!/usr/bin/env bash
# ============================================================================
# test-cc-update-leftovers.sh   (FLEETFIX ONB-CCLEFTOVERS)
#
# Two leftovers a client Command Center checkout carried into the 2026-12-08
# four-box roll, both reproduced here in sandbox git repos (no network, no box):
#
#   A. modify/delete: cron-prompt.txt was deleted on Command Center main (v8.0.1)
#      but a client had edited it, so `git merge origin/main` stopped. The update
#      must keep the client's copy under <checkout>/.client-preserved/, take the
#      upstream deletion, finish the merge and print one plain operator line.
#   B. interrupted update: a stash pop (or merge) that stopped on a conflict left
#      an unmerged index. The update must preserve the client's edits on a rescue
#      branch, clear the checkout, never drop a stash, and carry on.
#
# The REAL functions are extracted verbatim from run-full-install.sh (override the
# file with INSTALLER=<path> to prove the tests fail on the old main).
# ============================================================================
set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALLER="${INSTALLER:-$REPO_ROOT/32-command-center-setup/scripts/run-full-install.sh}"
UPDATER="${UPDATER:-$REPO_ROOT/update-skills.sh}"
[ -f "$UPDATER" ] || { echo "FATAL: updater not found at $UPDATER"; exit 2; }
[ -f "$INSTALLER" ] || { echo "FATAL: installer not found at $INSTALLER"; exit 2; }

PASS=0; FAIL=0
ok()  { printf '  PASS - %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL - %s\n' "$1"; FAIL=$((FAIL+1)); }
hdr() { printf '\n%s\n' "$1"; }

SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/cc-leftovers.XXXXXX")"
# a test may leave a Finder-locked (uchg) or read-only file behind: unlock before removing the sandbox
trap 'chflags -R nouchg "${SANDBOX:?}" 2>/dev/null; chmod -R u+w "${SANDBOX:?}" 2>/dev/null; rm -rf "${SANDBOX:?}"' EXIT
export GIT_CONFIG_GLOBAL="$SANDBOX/gitconfig"
git config --global user.email test@example.test
git config --global user.name Test
git config --global init.defaultBranch main

extract_func() {
  awk -v pat="^${1}\\\\(\\\\) \\\\{" '$0 ~ pat { p=1 } p { print } p && /^}/ { exit }' "$2" "$(dirname "$2")/cc-leftover-lib.sh" 2>/dev/null
}

FRAG="$SANDBOX/frag.sh"
: > "$FRAG"
for fn in log cc_leave_non_default_branch cc_clear_branch_note cc_leftover_note_add cc_preserve_dir_ignore \
          cc_leftover_fmt cc_leftover_branch_stamp cc_leftover_branch_exists cc_leftover_sig cc_leftover_load_marker cc_leftover_branch_list cc_leftover_mode_only cc_leftover_live_deleted cc_leftover_live_edited cc_leftover_live_count cc_leftover_where \
          cc_leftover_history_text cc_leftover_copy_one cc_leftover_find_copy cc_leftover_skip_text cc_leftover_write_marker cc_leftover_return_to cc_recover_interrupted_state cc_merge_keep_client_edits cc_git_sync_to_default_branch; do
  body="$(extract_func "$fn" "$INSTALLER")"
  if [ -z "$body" ]; then
    # On the old main the new functions do not exist: stub them so the tests run and FAIL for the right reason.
    case "$fn" in
      cc_leftover_note_add|cc_leftover_fmt|cc_leftover_branch_stamp|cc_leftover_branch_exists|cc_leftover_sig|cc_leftover_load_marker|cc_leftover_branch_list|cc_leftover_mode_only|cc_leftover_live_deleted|cc_leftover_live_edited|cc_leftover_live_count|cc_leftover_where|cc_leftover_history_text|cc_leftover_copy_one|cc_leftover_find_copy|cc_leftover_skip_text|cc_leftover_write_marker|cc_preserve_dir_ignore|cc_leftover_return_to|cc_recover_interrupted_state|cc_merge_keep_client_edits)
        printf '%s() { return 0; }\n' "$fn" >> "$FRAG"; MISSING_FN="${MISSING_FN:-} $fn"; continue ;;
      cc_leave_non_default_branch|cc_clear_branch_note)
        printf '%s() { return 1; }\n' "$fn" >> "$FRAG"; continue ;;
    esac
    echo "FATAL: could not extract '$fn' from $INSTALLER"; exit 2
  fi
  printf '%s\n\n' "$body" >> "$FRAG"
done

# origin with cron-prompt.txt (the file Command Center deleted) and logo-config.json
build_origin() { # prints: root origin seed
  local root origin seed
  root="$(mktemp -d "$SANDBOX/case.XXXXXX")"; origin="$root/origin.git"; seed="$root/seed"
  git init --quiet --bare "$origin"; git init --quiet "$seed"
  printf 'v1\n' > "$seed/main.txt"
  printf 'cron prompt v1\nline two\n' > "$seed/cron-prompt.txt"
  printf 'logo=default\nother=keep\n' > "$seed/logo-config.json"
  git -C "$seed" checkout --quiet -b main; git -C "$seed" add -A; git -C "$seed" commit --quiet -m c1
  git -C "$seed" remote add origin "$origin"; git -C "$seed" push --quiet origin main
  git -C "$origin" symbolic-ref HEAD refs/heads/main
  printf '%s\t%s\t%s\n' "$root" "$origin" "$seed"
}
new_case() { IFS=$'\t' read -r ROOT ORIGIN SEED <<EOF
$(build_origin)
EOF
}
origin_deletes_cron_prompt() {
  git -C "$SEED" rm -q cron-prompt.txt; printf 'v2\n' > "$SEED/main.txt"
  git -C "$SEED" commit --quiet -am "remove cron-prompt.txt (v8.0.1)"; git -C "$SEED" push --quiet origin main
}
run_sync()    { ( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_git_sync_to_default_branch "$1" ); }
run_recover() { ( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_recover_interrupted_state "$1" ); }
porcelain()   { git -C "$1" status --porcelain --untracked-files=no; }

# ── A. modify/delete ────────────────────────────────────────────────────────
hdr "A1 - teeth: a plain merge of origin/main stops on the client-edited, upstream-deleted file"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'cron prompt CLIENT EDIT\nline two\n' > "$CO/cron-prompt.txt"; git -C "$CO" commit --quiet -am "client edit"
origin_deletes_cron_prompt; git -C "$CO" fetch --quiet origin
if ! git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 && git -C "$CO" ls-files -u | grep -q cron-prompt.txt; then
  ok "A1: plain merge conflicts (modify/delete) - the scenario is real"
else bad "A1: could not reproduce the modify/delete conflict"; fi

hdr "A2 - committed client edit: kept, upstream deletion taken, update completes"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'cron prompt CLIENT EDIT\nline two\n' > "$CO/cron-prompt.txt"; git -C "$CO" commit --quiet -am "client edit"
origin_deletes_cron_prompt
LATEST="$(git -C "$SEED" rev-parse main)"
if run_sync "$CO" >/dev/null 2>&1; then
  KEPT="$(ls "$CO"/.client-preserved/cron-prompt.txt.* 2>/dev/null | head -1)"
  [ -n "$KEPT" ] && grep -q 'CLIENT EDIT' "$KEPT" && ok "A2a: client's edited copy kept at .client-preserved/cron-prompt.txt.<stamp>" \
    || bad "A2a: edited copy not preserved"
  [ ! -e "$CO/cron-prompt.txt" ] && ok "A2b: upstream deletion taken" || bad "A2b: cron-prompt.txt still present"
  git -C "$CO" merge-base --is-ancestor "$LATEST" HEAD && [ -z "$(porcelain "$CO")" ] && [ ! -e "$CO/.git/MERGE_HEAD" ] \
    && ok "A2c: checkout contains latest origin/main, clean, no merge in progress" || bad "A2c: not clean at latest"
  grep -q "cron-prompt.txt" "$CO/.git/onboarding-cc-leftover-note.txt" 2>/dev/null \
    && grep -q ".client-preserved/cron-prompt.txt" "$CO/.git/onboarding-cc-leftover-note.txt" \
    && ok "A2d: one operator line names the file and where it was kept" || bad "A2d: operator line missing"
  [ -z "$(git -C "$CO" status --porcelain | grep client-preserved)" ] \
    && ok "A2e: .client-preserved is not reported as an untracked change" || bad "A2e: .client-preserved shows in git status"
else bad "A2: sync failed on a modify/delete conflict (old behavior)"; fi

hdr "A3 - modify/delete plus a real content conflict: refused, nothing lost, no half merge"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'cron prompt CLIENT EDIT\nline two\n' > "$CO/cron-prompt.txt"
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client edits"
git -C "$SEED" rm -q cron-prompt.txt; printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"
git -C "$SEED" commit --quiet -am "upstream"; git -C "$SEED" push --quiet origin main
BEFORE="$(git -C "$CO" rev-parse HEAD)"
if ! run_sync "$CO" >/dev/null 2>&1 && [ "$(git -C "$CO" rev-parse HEAD)" = "$BEFORE" ] \
   && [ ! -e "$CO/.git/MERGE_HEAD" ] && grep -q 'CLIENT EDIT' "$CO/cron-prompt.txt" && [ -z "$(porcelain "$CO")" ]; then
  ok "A3: refused with the checkout exactly as it was"
else bad "A3: wrong handling of a mixed conflict"; fi

# ── B. interrupted earlier update ───────────────────────────────────────────
make_stash_pop_conflict() { # leaves CO with an unmerged index and the stash still listed
  new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
  printf 'logo=CLIENT-EDIT\nother=keep\n' > "$CO/logo-config.json"
  git -C "$CO" stash push -q -m "auto-stash before update-1796370743"
  printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"
  git -C "$SEED" commit --quiet -am "upstream logo"; git -C "$SEED" push --quiet origin main
  git -C "$CO" pull --quiet --ff-only origin main
  git -C "$CO" stash pop -q >/dev/null 2>&1 || true
}

hdr "B1 - teeth: the leftover stash-pop conflict blocks the old update"
make_stash_pop_conflict
if [ -n "$(git -C "$CO" ls-files -u)" ] && [ "$(git -C "$CO" stash list | wc -l | tr -d ' ')" = 1 ] \
   && ! git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1; then
  ok "B1: unmerged index + retained stash reproduced, and a merge refuses"
else bad "B1: could not reproduce the stash-pop leftover"; fi

hdr "B2 - stash-pop leftover: edits preserved on a rescue branch, checkout clean, stash kept"
make_stash_pop_conflict
STASHES="$(git -C "$CO" stash list | wc -l | tr -d ' ')"; HEAD0="$(git -C "$CO" rev-parse HEAD)"
if run_recover "$CO" >/dev/null 2>&1; then
  [ -z "$(git -C "$CO" ls-files -u)" ] && [ -z "$(porcelain "$CO")" ] && [ "$(git -C "$CO" rev-parse HEAD)" = "$HEAD0" ] \
    && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] \
    && ok "B2a: no unmerged paths, tree clean, same branch and commit" || bad "B2a: checkout not clean ($(git -C "$CO" status -sb | tr '\n' ';'))"
  RB="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -1)"
  [ -n "$RB" ] && git -C "$CO" show "$RB:logo-config.json" | grep -q 'CLIENT-EDIT' \
    && ok "B2b: the client's edit is on rescue branch $RB" || bad "B2b: no rescue branch with the client's edit"
  [ "$(git -C "$CO" stash list | wc -l | tr -d ' ')" = "$STASHES" ] && ok "B2c: no stash dropped" || bad "B2c: stash count changed"
  grep -q 'CLIENT-EDIT' "$CO"/.client-preserved/leftover-*/logo-config.json 2>/dev/null \
    && ok "B2d: plain copy of the file in .client-preserved/leftover-<stamp>/" || bad "B2d: no plain copy"
  grep -q "$RB" "$CO/.git/onboarding-cc-leftover-note.txt" 2>/dev/null \
    && ok "B2e: operator line names the rescue branch" || bad "B2e: operator line missing"
  run_sync "$CO" >/dev/null 2>&1 && git -C "$CO" merge-base --is-ancestor "$(git -C "$SEED" rev-parse main)" HEAD \
    && ok "B2f: the normal update then continues to the latest origin/main" || bad "B2f: update did not continue"
else bad "B2: recovery failed"; fi

hdr "B3 - merge left in progress by an interrupted run: edits preserved, merge state cleared"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
printf 'logo=HAND-RESOLVED-BY-CLIENT\nother=keep\n' > "$CO/logo-config.json"   # half-finished manual resolution
HEAD0="$(git -C "$CO" rev-parse HEAD)"
if [ -e "$CO/.git/MERGE_HEAD" ] && run_recover "$CO" >/dev/null 2>&1; then
  [ ! -e "$CO/.git/MERGE_HEAD" ] && [ -z "$(git -C "$CO" ls-files -u)" ] && [ -z "$(porcelain "$CO")" ] && [ "$(git -C "$CO" rev-parse HEAD)" = "$HEAD0" ] \
    && ok "B3a: merge state cleared, tree clean, HEAD unchanged" || bad "B3a: not clean"
  RB="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -1)"
  [ -n "$RB" ] && git -C "$CO" show "$RB:logo-config.json" | grep -q 'HAND-RESOLVED-BY-CLIENT' \
    && ok "B3b: the hand-resolved file is on $RB" || bad "B3b: hand resolution not preserved"
else bad "B3: could not set up or recover the in-progress merge"; fi

hdr "B4 - a clean checkout is left alone (no rescue branch, no note, no folder)"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
if run_recover "$CO" >/dev/null 2>&1 && [ -z "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*')" ] \
   && [ ! -e "$CO/.client-preserved" ] && [ ! -e "$CO/.git/onboarding-cc-leftover-note.txt" ]; then
  ok "B4: nothing created on a clean checkout"; else bad "B4: clean checkout was disturbed"; fi

# ── D. the REAL update-skills.sh gate (extracted verbatim between its CC-GATE markers) ──────────
GATE_BLOCK="$(awk '/# >>> CC-GATE-BEGIN/{p=1;next} /# <<< CC-GATE-END/{p=0} p' "$UPDATER")"
DIRTY_FN="$(extract_func cc_dirty_overlap "$UPDATER")"
run_gate() { # $1=checkout. prints gate output; the LAST line says GATE-PROCEED when the refresh would run
  ( LOG_FILE="$ROOT/gate.log"; _CC_DIR="$1"; _CC_RUN_INSTALL="$(dirname "$INSTALLER")/run-full-install.sh"
    eval "$DIRTY_FN"
    # the block ends inside `if [ -n "$_CC_DIRTY_STATUS" ]; then <skip messages>`; the real script's else branch is the refresh
    eval "$GATE_BLOCK
else
  echo GATE-PROCEED
fi" 2>&1 )
}
gate_proceeds() { printf '%s\n' "$1" | tail -n 1 | grep -q '^GATE-PROCEED$'; }
add_untracked() { printf 'registry=https://example.invalid/\n_authToken=NOT-A-REAL-TOKEN\n' > "$1/.npmrc"; printf 'my notes\nline 2\n' > "$1/MY-NOTES.md"
  cp -p "$1/.npmrc" "$ROOT/npmrc.orig"; cp -p "$1/MY-NOTES.md" "$ROOT/notes.orig"; }
untracked_intact() { cmp -s "$ROOT/npmrc.orig" "$1/.npmrc" && cmp -s "$ROOT/notes.orig" "$1/MY-NOTES.md"; }
latest_ok() { git -C "$1" merge-base --is-ancestor "$(git -C "$SEED" rev-parse main)" HEAD && [ -z "$(porcelain "$1")" ] && [ ! -e "$1/.git/MERGE_HEAD" ]; }

hdr "D0 - the gate markers exist in update-skills.sh"
if [ -n "$GATE_BLOCK" ] && [ -n "$DIRTY_FN" ]; then ok "D0: gate block found"; else bad "D0: no CC-GATE markers (the gate cannot run the recovery)"; fi

hdr "D1 - Donna Izzard's shape: staged cron-prompt edit + conflicted file + untracked .npmrc; origin later deletes cron-prompt.txt"
make_stash_pop_conflict
printf 'cron prompt CLIENT STAGED EDIT\nline two\n' > "$CO/cron-prompt.txt"; git -C "$CO" add cron-prompt.txt
add_untracked "$CO"
git -C "$SEED" rm -q cron-prompt.txt; printf 'v2\n' > "$SEED/main.txt"; git -C "$SEED" commit --quiet -am "remove cron-prompt.txt (v8.0.1)"; git -C "$SEED" push --quiet origin main
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && ! printf '%s' "$OUT" | grep -q 'SKIPPED'; then ok "D1a: gate does not skip (recovery ran before it)"; else bad "D1a: gate skipped the refresh: $(printf '%s' "$OUT" | head -3 | tr '\n' '|')"; fi
printf '%s' "$OUT" | grep -q 'NOTE FOR OPERATOR (Command Center leftovers)' && ok "D1b: operator line printed by the gate" || bad "D1b: no operator line"
untracked_intact "$CO" && ok "D1c: untracked .npmrc and MY-NOTES.md byte-identical" || bad "D1c: untracked files lost or changed"
RB="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -1)"
[ -n "$RB" ] && git -C "$CO" show "$RB:cron-prompt.txt" 2>/dev/null | grep -q 'CLIENT STAGED EDIT' && ! git -C "$CO" ls-tree -r --name-only "$RB" | grep -Eq '^(\.npmrc|MY-NOTES\.md)$' \
  && ok "D1d: staged edit on $RB, untracked files NOT committed there" || bad "D1d: rescue branch wrong"
if run_sync "$CO" >/dev/null 2>&1 && latest_ok "$CO" && untracked_intact "$CO"; then ok "D1e: update then completes to latest origin/main, untracked files still intact"; else bad "D1e: update did not complete cleanly"; fi

hdr "D2 - stash-pop leftover after origin moved the same file again"
make_stash_pop_conflict; add_untracked "$CO"
printf 'logo=UPSTREAM-AGAIN\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am again; git -C "$SEED" push --quiet origin main
STASHES="$(git -C "$CO" stash list | wc -l | tr -d ' ')"
OUT="$(run_gate "$CO")"
gate_proceeds "$OUT" && ok "D2a: gate proceeds" || bad "D2a: gate skipped"
[ "$(git -C "$CO" stash list | wc -l | tr -d ' ')" = "$STASHES" ] && untracked_intact "$CO" && ok "D2b: stash kept, untracked intact" || bad "D2b: stash or untracked changed"
run_sync "$CO" >/dev/null 2>&1 && latest_ok "$CO" && ok "D2c: update completes" || bad "D2c: update failed"

hdr "D3 - in-progress merge, origin moved"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
add_untracked "$CO"
printf 'logo=UPSTREAM2\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up2; git -C "$SEED" push --quiet origin main
OUT="$(run_gate "$CO")"
if [ -e "$CO/.git/MERGE_HEAD" ]; then bad "D3a: merge still in progress after the gate"; else ok "D3a: merge state cleared by the gate"; fi
gate_proceeds "$OUT" && untracked_intact "$CO" && ok "D3b: gate proceeds, untracked intact" || bad "D3b: skipped or untracked changed"

hdr "D4 - mixed conflict (client-edited deleted file + real content conflict): refused, nothing lost, untracked intact"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'cron prompt CLIENT EDIT\nline two\n' > "$CO/cron-prompt.txt"; printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client edits"
add_untracked "$CO"
git -C "$SEED" rm -q cron-prompt.txt; printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
BEFORE="$(git -C "$CO" rev-parse HEAD)"
if ! run_sync "$CO" >/dev/null 2>&1 && [ "$(git -C "$CO" rev-parse HEAD)" = "$BEFORE" ] && grep -q 'CLIENT EDIT' "$CO/cron-prompt.txt" \
   && [ -z "$(porcelain "$CO")" ] && untracked_intact "$CO"; then ok "D4: refused, checkout exactly as it was"; else bad "D4: wrong handling"; fi

hdr "D5 - clean checkout (untracked files only): gate proceeds, nothing created"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"; add_untracked "$CO"
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && [ -z "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*')" ] && [ ! -e "$CO/.client-preserved" ] && untracked_intact "$CO"; then
  ok "D5: left alone"; else bad "D5: clean checkout disturbed"; fi

hdr "D6 - the gate stays strict for an ordinary uncommitted client edit upstream also changed"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'logo=CLIENT-UNCOMMITTED\nother=keep\n' > "$CO/logo-config.json"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
OUT="$(run_gate "$CO")"
if ! gate_proceeds "$OUT" && printf '%s' "$OUT" | grep -q 'refresh SKIPPED' && grep -q 'CLIENT-UNCOMMITTED' "$CO/logo-config.json" && [ -z "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*')" ]; then
  ok "D6: still SKIPPED, edit untouched, no rescue branch"; else bad "D6: gate loosened or edit disturbed"; fi

hdr "E - detached HEAD: merge of local main whose client edit upstream deleted (stages 1+3)"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'cron prompt CLIENT EDIT\nline two\n' > "$CO/cron-prompt.txt"; git -C "$CO" commit --quiet -am "client edit"
origin_deletes_cron_prompt
git -C "$CO" checkout -q --detach "$(git -C "$CO" rev-parse HEAD~1)"
if run_sync "$CO" >/dev/null 2>&1 && latest_ok "$CO" && grep -q 'CLIENT EDIT' "$CO"/.client-preserved/cron-prompt.txt.* 2>/dev/null; then
  ok "E1: detached-HEAD sync completes and keeps the client's copy"; else bad "E1: detached-HEAD sync refused or lost the copy"; fi

hdr "F - linked worktree: .client-preserved is ignored through the common exclude file"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"; git -C "$CO" worktree add -q "$ROOT/wt" -b wtbranch
mkdir -p "$ROOT/wt/.client-preserved"; : > "$ROOT/wt/.client-preserved/x"
( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_preserve_dir_ignore "$ROOT/wt" )
[ -z "$(git -C "$ROOT/wt" status --porcelain | grep client-preserved)" ] && ok "F1: not shown in git status" || bad "F1: .client-preserved shows in a linked worktree"

# ── G. reverse modify/delete cases (QC round 2 INV / INV2): the CLIENT deleted, upstream changed ──────
no_note()   { [ ! -e "$1/.git/onboarding-cc-leftover-note.txt" ] && [ -z "$(ls "$1"/.client-preserved 2>/dev/null)" ]; }

hdr "G1 - INV: the client committed 'git rm logo-config.json', upstream then changed it: refused, nothing removed, no false note"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
git -C "$CO" rm -q logo-config.json; git -C "$CO" commit --quiet -m "client removes logo-config.json"
printf 'logo=UPSTREAM-NEW-FEATURE\nnewkey=required\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am "upstream logo"; git -C "$SEED" push --quiet origin main
BEFORE="$(git -C "$CO" rev-parse HEAD)"
if ! run_sync "$CO" >/dev/null 2>&1 && [ "$(git -C "$CO" rev-parse HEAD)" = "$BEFORE" ] && [ ! -e "$CO/.git/MERGE_HEAD" ] \
   && [ -z "$(porcelain "$CO")" ] && no_note "$CO"; then
  ok "G1: merge refused (aborted), HEAD unchanged, no operator note, nothing saved as a 'client copy'"
else bad "G1: reverse case was settled (HEAD moved, or a false note/copy was written)"; fi

hdr "G2 - INV2: detached HEAD; local main deleted a file that HEAD (origin/main) changed: refused, nothing removed, no false note"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
git -C "$CO" rm -q logo-config.json; git -C "$CO" commit --quiet -am "client removes logo-config.json"
printf 'logo=UPSTREAM-NEW-FEATURE\nnewkey=required\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am "upstream logo"; git -C "$SEED" push --quiet origin main
MAIN0="$(git -C "$CO" rev-parse main)"
git -C "$CO" checkout -q --detach "$(git -C "$CO" rev-parse HEAD~1)"
if ! run_sync "$CO" >/dev/null 2>&1 && [ "$(git -C "$CO" rev-parse main)" = "$MAIN0" ] && [ ! -e "$CO/.git/MERGE_HEAD" ] \
   && grep -q 'UPSTREAM-NEW-FEATURE' "$CO/logo-config.json" 2>/dev/null && no_note "$CO"; then
  ok "G2: refused; client's main commit intact; upstream's file still present; no false note"
else bad "G2: reverse case in the detached merge was settled wrongly"; fi

hdr "G3 - the function itself: client stage is required to match (2 for HEAD, 3 for the merged ref)"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'cron prompt CLIENT EDIT\nline two\n' > "$CO/cron-prompt.txt"; git -C "$CO" commit --quiet -am "client edit"
origin_deletes_cron_prompt; git -C "$CO" fetch --quiet origin
if ( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_merge_keep_client_edits "$CO" origin/main 3 ) >/dev/null 2>&1; then
  bad "G3a: a client-is-stage-3 call accepted a client-is-stage-2 conflict"; else ok "G3a: wrong client stage refused (merge aborted)"; fi
[ -z "$(porcelain "$CO")" ] && [ ! -e "$CO/.git/MERGE_HEAD" ] && grep -q 'CLIENT EDIT' "$CO/cron-prompt.txt" && no_note "$CO" \
  && ok "G3b: checkout exactly as it was" || bad "G3b: checkout disturbed"
( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_merge_keep_client_edits "$CO" origin/main 2 ) >/dev/null 2>&1 \
  && grep -q 'CLIENT EDIT' "$CO"/.client-preserved/cron-prompt.txt.* 2>/dev/null && ok "G3c: right client stage accepted" || bad "G3c: right stage refused"

# ── H. a failed recovery never leaves the checkout on cc-rescue/<stamp> ──────────────────────────
hdr "H1 - A8: commit.gpgsign=true with no usable key must not break the rescue commit"
make_stash_pop_conflict
git -C "$CO" config commit.gpgsign true; git -C "$CO" config gpg.program false
if run_recover "$CO" >/dev/null 2>&1 && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] && [ -z "$(git -C "$CO" ls-files -u)" ] \
   && [ -n "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*')" ]; then
  ok "H1: rescue commit made despite gpgsign, back on main, clean"; else bad "H1: gpgsign broke the recovery ($(git -C "$CO" status -sb | head -1))"; fi

hdr "H2 - A2/X2: a 'git rm --cached' file still on disk: recovery succeeds, the file stays UNTRACKED and byte-identical (round 4 non-blocking X2)"
make_stash_pop_conflict
printf 'PRIVATE-CLIENT-CONTENT\n' > "$CO/main.txt"; cp -p "$CO/main.txt" "$ROOT/main.private"
git -C "$CO" rm -q --cached main.txt
add_untracked "$CO"
run_recover "$CO" >/dev/null 2>&1; RC=$?
if [ "$RC" -eq 0 ] && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] && [ -z "$(git -C "$CO" ls-files -u)" ] && untracked_intact "$CO" \
   && cmp -s "$ROOT/main.private" "$CO/main.txt" && ! git -C "$CO" ls-files --error-unmatch main.txt >/dev/null 2>&1 \
   && [ -n "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*')" ] && grep -q 'CLIENT-EDIT' "$CO"/.client-preserved/leftover-*/logo-config.json \
   && [ ! -e "$CO/.git/onboarding-cc-leftover-unresolved" ]; then
  ok "H2: recovered; main.txt is still untracked (not re-added to the index), byte-identical; edits on the rescue branch and in copies; no marker"
else bad "H2: rc=$RC main.txt tracked=$(git -C "$CO" ls-files main.txt) branch=$(git -C "$CO" symbolic-ref --short HEAD 2>/dev/null)"; fi

# ── I. ordinary live edits moved to the rescue branch are named in the operator line ───────────
hdr "I1 - A1/A4: an unstaged edit and a staged new file are moved with the leftover; the operator line lists them"
make_stash_pop_conflict
printf 'v1 plus client edit\n' > "$CO/main.txt"
mkdir -p "$CO/src/custom"; printf 'export const mine = 1\n' > "$CO/src/custom/mine.ts"; git -C "$CO" add src/custom/mine.ts
if run_recover "$CO" >/dev/null 2>&1; then
  NOTE="$(cat "$CO/.git/onboarding-cc-leftover-note.txt" 2>/dev/null)"
  printf '%s' "$NOTE" | grep -q 'main.txt' && printf '%s' "$NOTE" | grep -q 'src/custom/mine.ts' \
    && printf '%s' "$NOTE" | grep -q 'no longer live' && printf '%s' "$NOTE" | grep -q 'cc-rescue/' && printf '%s' "$NOTE" | grep -q '.client-preserved/leftover-' \
    && ok "I1: operator line names both files, says they are no longer live, and where they were kept" || bad "I1: note incomplete: $NOTE"
else bad "I1: recovery failed"; fi

# ── J. a leftover on a box already stamped current is work to do (content recheck must not exit first) ─
hdr "J - the content recheck counts a leftover as work, so the recovery runs in the same roll"
PROBE_FN="$(awk '/^  _cc_currency_probe\(\) \{/{p=1} p{print} p&&/^  }$/{exit}' "$UPDATER")"
run_probe() { ( SKILLS_DIR="$ROOT/skills"; mkdir -p "$SKILLS_DIR"; CC_APP_DIR="$1"; export CC_APP_DIR SKILLS_DIR
    _cc_write_marker() { :; }; eval "$DIRTY_FN"; eval "$PROBE_FN"; _cc_currency_probe 2>&1; echo "PROBE-RC=$?" ); }
if [ -z "$PROBE_FN" ]; then bad "J0: _cc_currency_probe not found in update-skills.sh"; else
  new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
  ln -s "$ORIGIN" "$ROOT/command-center.git"; git -C "$CO" remote set-url origin "$ROOT/command-center.git"
  OUT="$(run_probe "$CO")"; printf '%s' "$OUT" | grep -q 'PROBE-RC=0' && ok "J1: a clean current checkout still returns 0" || bad "J1: clean checkout flagged: $OUT"
  printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
  printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
  git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
  OUT="$(run_probe "$CO")"
  if printf '%s' "$OUT" | grep -q 'PROBE-RC=1' && printf '%s' "$OUT" | grep -q 'unfinished earlier git operation'; then
    ! printf '%s' "$OUT" | grep -q 'and runs in this roll' && ok "J2: a leftover merge makes the probe return 1 (a convergence trigger, so the recheck cannot exit before the gate); the forecast does not claim the recovery will succeed" \
      || bad "J2: the probe states the recovery 'runs in this roll' as a fact: $OUT"
  else bad "J2: leftover not counted as work: $OUT"; fi
  GOUT="$(run_gate "$CO")"
  [ ! -e "$CO/.git/MERGE_HEAD" ] && gate_proceeds "$GOUT" && ok "J3: the refresh gate then clears it and proceeds in the same roll" || bad "J3: gate did not recover"
  OUT="$(run_probe "$CO")"; printf '%s' "$OUT" | grep -q 'unfinished earlier git operation' && bad "J4: still reported as a leftover" || ok "J4: probe no longer reports a leftover once recovered"
fi

# ── K. QC round 3 + round 4 findings. Design (round 4): the live checkout's git state is not changed until the rescue
#    is safely recorded; any failure leaves <git-dir>/onboarding-cc-leftover-unresolved, which the gate, the currency
#    probe and the content-recheck fast path all honour on EVERY later roll until a recovery succeeds. ──
note_of() { cat "$1/.git/onboarding-cc-leftover-note.txt" 2>/dev/null; }
conflict_markers_live() { grep -q 'CLIENT-EDIT' "$1/logo-config.json" 2>/dev/null; }
MARKER=".git/onboarding-cc-leftover-unresolved"
FAST_BLOCK="$(awk '/# >>> CC-FASTPATH-BEGIN/{p=1;next} /# <<< CC-FASTPATH-END/{p=0} p' "$UPDATER")"
run_fast() { # the REAL content-recheck fast path loop for checkout $1 (its origin URL must contain "command-center")
  ( HOME="$ROOT/home"; mkdir -p "$HOME"; CC_APP_DIR="$1"; BLACKCEO_COMMAND_CENTER_ROOT=""; export HOME CC_APP_DIR
    eval "$DIRTY_FN"; eval "$FAST_BLOCK" 2>&1 ); }
cc_url() { ln -s "$ORIGIN" "$ROOT/command-center.git"; git -C "$CO" remote set-url origin "$ROOT/command-center.git"; }
snap() { # everything the "leave the checkout exactly as found" rule covers
  { git -C "$1" rev-parse HEAD; git -C "$1" symbolic-ref -q HEAD; git -C "$1" ls-files -s; [ -e "$1/.git/MERGE_HEAD" ] && echo MERGE_HEAD
    git -C "$1" for-each-ref --format='%(refname) %(objectname)'; git -C "$1" stash list; cat "$1/logo-config.json"; } 2>/dev/null | cksum; }
mk_marker_field() { sed -n "s/^$2=//p" "$1/$MARKER" 2>/dev/null | head -n 1; }
upstream_moves() { printf 'other upstream file\n' > "$SEED/other.txt"; git -C "$SEED" add other.txt; git -C "$SEED" commit --quiet -m "upstream other file"; git -C "$SEED" push --quiet origin main; git -C "$CO" fetch --quiet origin; }
not_deployed() { ! git -C "$1" merge-base --is-ancestor "$(git -C "$SEED" rev-parse main)" HEAD; }
IS_ROOT=0; [ "$(id -u)" = 0 ] && IS_ROOT=1
tracked_snap() { # HEAD, the full index (stages and blobs) and every tracked file's bytes
  { git -C "$1" rev-parse HEAD; git -C "$1" ls-files -s; for f in $(git -C "$1" ls-files | sort -u); do [ -f "$1/$f" ] && printf 'F %s %s\n' "$f" "$(cksum < "$1/$f")"; done; } 2>/dev/null | cksum; }

# one roll through every consumer of the marker: the refresh gate, the currency probe and the content-recheck fast path
roll_skips() { # $1=label $2=checkout $3=head-before
  local label="$1" co="$2" h0="$3" g f p
  g="$(run_gate "$co")"; f="$(run_fast "$co")"; p="$(run_probe "$co")"
  if ! gate_proceeds "$g" && printf '%s' "$g" | grep -q 'refresh SKIPPED' && [ "$(git -C "$co" rev-parse HEAD)" = "$h0" ] && { [ "${RS_ALLOW_DEPLOYED:-0}" = 1 ] || not_deployed "$co"; } \
     && printf '%s' "$f" | grep -q 'NOT fast-forwarded' && printf '%s' "$p" | grep -q 'PROBE-RC=1' && [ -e "$co/$MARKER" ]; then
    ok "$label: gate SKIPS, fast path declines to fast-forward, probe reports a leftover, HEAD unchanged, marker present"
  else bad "$label: a consumer let it through: gate=$(printf '%s' "$g" | tail -2 | tr '\n' '|') fast=$(printf '%s' "$f" | tail -1) probe=$(printf '%s' "$p" | tail -1)"; fi
  LAST_GATE="$g"
}

hdr "R1 - X3: the rescue cannot be recorded (a branch named cc-rescue blocks cc-rescue/<stamp>): checkout EXACTLY as found, three rolls"
make_stash_pop_conflict; cc_url; add_untracked "$CO"
git -C "$CO" rev-parse HEAD > "$CO/.git/refs/heads/cc-rescue"
upstream_moves
HEAD0="$(git -C "$CO" rev-parse HEAD)"; S0="$(snap "$CO")"; STASHES="$(git -C "$CO" stash list | wc -l | tr -d ' ')"
roll_skips "R1 roll 1" "$CO" "$HEAD0"
OUT="$LAST_GATE"
if [ "$(snap "$CO")" = "$S0" ] && [ -n "$(git -C "$CO" ls-files -u)" ] && conflict_markers_live "$CO" && untracked_intact "$CO" \
   && [ ! -e "$CO/.client-preserved" ] && [ -z "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue-head/*' 'refs/heads/cc-rescue/*')" ] \
   && [ "$(mk_marker_field "$CO" checkout)" = unchanged ]; then
  ok "R1a: index (unmerged), HEAD, refs, stash, files all byte-for-byte as found; nothing created (no rescue ref, no copy folder); marker says unchanged"
else bad "R1a: the checkout was changed by a failed rescue"; fi
if printf '%s' "$OUT" | grep -q 'No rescue branch exists' && ! printf '%s' "$OUT" | grep -q "git show cc-rescue" \
   && ! printf '%s' "$OUT" | grep -q "branch --list" && printf '%s' "$OUT" | grep -q 'left exactly as found' \
   && printf '%s' "$OUT" | grep -q 'finish or abandon the unfinished git operation' && ! printf '%s' "$OUT" | grep -q 'PARTLY'; then
  ok "R1b: the SKIP text is true: no rescue branch named, the unfinished operation (it IS still there) is named, 'left exactly as found'"
else bad "R1b: untrue SKIP text: $(printf '%s' "$OUT" | tr '\n' '|' | cut -c1-700)"; fi
roll_skips "R1 roll 2" "$CO" "$HEAD0"
[ "$(snap "$CO")" = "$S0" ] && conflict_markers_live "$CO" && ok "R1c: roll 2 changed nothing either" || bad "R1c: roll 2 changed the checkout"
rm -f "$CO/.git/refs/heads/cc-rescue"
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && [ ! -e "$CO/$MARKER" ] && [ -z "$(git -C "$CO" ls-files -u)" ] && untracked_intact "$CO" \
   && [ "$(git -C "$CO" stash list | wc -l | tr -d ' ')" = "$STASHES" ] \
   && git -C "$CO" show "$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -1):logo-config.json" | grep -q 'CLIENT-EDIT'; then
  ok "R1d: roll 3 (obstacle removed) recovers: gate proceeds, marker cleared, edits on a rescue branch, stash kept, untracked intact"
else bad "R1d: roll 3 did not recover: $(printf '%s' "$OUT" | tail -3 | tr '\n' '|')"; fi
F="$(run_fast "$CO")"
if printf '%s' "$F" | grep -q 'fast-forwarded to origin/main' && git -C "$CO" merge-base --is-ancestor "$(git -C "$SEED" rev-parse main)" HEAD && [ -z "$(porcelain "$CO")" ]; then
  ok "R1e: after the recovery the fast path fast-forwards a clean checkout and the update completes"
else bad "R1e: fast path after recovery: $F"; fi

hdr "R2 - X3 on an in-progress MERGE: the rescue cannot be recorded; MERGE_HEAD, the unmerged index and the markers stay exactly as found"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"; cc_url
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
add_untracked "$CO"; git -C "$CO" rev-parse HEAD > "$CO/.git/refs/heads/cc-rescue"
HEAD0="$(git -C "$CO" rev-parse HEAD)"; S0="$(snap "$CO")"
OUT="$(run_gate "$CO")"; OUT2="$(run_gate "$CO")"
if ! gate_proceeds "$OUT" && ! gate_proceeds "$OUT2" && [ -e "$CO/.git/MERGE_HEAD" ] && [ "$(snap "$CO")" = "$S0" ] && grep -q '<<<<<<<' "$CO/logo-config.json" \
   && untracked_intact "$CO" && [ -e "$CO/$MARKER" ]; then
  ok "R2: two rolls: both SKIP, MERGE_HEAD + unmerged index + conflict markers exactly as found, marker present"
else bad "R2: merge leftover disturbed by a failed rescue"; fi
rm -f "$CO/.git/refs/heads/cc-rescue"
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && [ ! -e "$CO/.git/MERGE_HEAD" ] && [ ! -e "$CO/$MARKER" ]; then ok "R2b: roll 3 recovers the merge leftover and clears the marker"; else bad "R2b: roll 3 did not recover"; fi

hdr "R3 - X1: a step AFTER the rescue is recorded fails (a staged new file cannot be removed): marker, rescue named truthfully, three rolls"
if [ "$IS_ROOT" = 1 ]; then ok "R3: skipped (root ignores directory permissions)"; else
make_stash_pop_conflict; cc_url
mkdir -p "$CO/src/custom"; printf 'export const mine = 1\n' > "$CO/src/custom/mine.ts"; git -C "$CO" add src/custom/mine.ts
add_untracked "$CO"; upstream_moves
chmod 555 "$CO/src/custom"
HEAD0="$(git -C "$CO" rev-parse HEAD)"; STASHES="$(git -C "$CO" stash list | wc -l | tr -d ' ')"
SNAP_T0="$(tracked_snap "$CO")"
roll_skips "R3 roll 1" "$CO" "$HEAD0"
OUT="$LAST_GATE"; RB="$(mk_marker_field "$CO" rescue)"
if [ -n "$RB" ] && git -C "$CO" rev-parse -q --verify "refs/heads/$RB" >/dev/null && git -C "$CO" show "$RB:src/custom/mine.ts" | grep -q 'mine = 1' \
   && git -C "$CO" show "$RB:logo-config.json" | grep -q 'CLIENT-EDIT' && [ "$(mk_marker_field "$CO" checkout)" = unchanged ] \
   && [ "$(tracked_snap "$CO")" = "$SNAP_T0" ] \
   && printf '%s' "$OUT" | grep -q "$RB" && ! printf '%s' "$OUT" | grep -q 'PARTLY' && printf '%s' "$OUT" | grep -q 'left exactly as found' \
   && ! printf '%s' "$OUT" | grep -q 'No rescue branch exists' && printf '%s' "$OUT" | grep -q 'finish or abandon'; then
  ok "R3a: nothing tracked was cleaned (HEAD, index and every tracked file byte-identical), so the marker says unchanged and the text never says PARTLY; the rescue branch exists and is named; the open operation is named"
else bad "R3a: untrue or missing SKIP text: $(printf '%s' "$OUT" | tr '\n' '|' | cut -c1-800)"; fi
[ -n "$(git -C "$CO" ls-files -u)" ] && [ -f "$CO/src/custom/mine.ts" ] && untracked_intact "$CO" && [ "$(git -C "$CO" stash list | wc -l | tr -d ' ')" = "$STASHES" ] \
  && ok "R3b: the unmerged index is still there (so the next roll sees it), the staged file is still on disk, untracked intact, stash kept" || bad "R3b: state lost after a post-rescue failure"
roll_skips "R3 roll 2" "$CO" "$HEAD0"
[ "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*' | wc -l | tr -d ' ')" = 1 ] && [ "$(ls -d "$CO"/.client-preserved/leftover-* | wc -l | tr -d ' ')" = 1 ] \
  && ok "R3e: the retry saw the identical tree and reused the rescue branch and the copy folder (no pile-up)" || bad "R3e: a retry piled up another rescue branch or copy folder"
chmod 755 "$CO/src/custom"
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && [ ! -e "$CO/$MARKER" ] && [ -z "$(git -C "$CO" ls-files -u)" ] && [ ! -e "$CO/src/custom/mine.ts" ] && untracked_intact "$CO" \
   && [ -z "$(porcelain "$CO")" ] && ls "$CO"/.client-preserved/leftover-*/src/custom/mine.ts >/dev/null 2>&1; then
  ok "R3c: roll 3 (obstacle removed) recovers and completes: clean tree, marker cleared, the staged file kept in the copies"
else bad "R3c: roll 3 did not recover: $(printf '%s' "$OUT" | tail -3 | tr '\n' '|')"; fi
F="$(run_fast "$CO")"
printf '%s' "$F" | grep -q 'fast-forwarded to origin/main' && git -C "$CO" merge-base --is-ancestor "$(git -C "$SEED" rev-parse main)" HEAD \
  && ok "R3d: the fast path then fast-forwards" || bad "R3d: fast path after recovery: $F"
fi

hdr "R4 - X2: the client untracked a file ('git rm --cached', now ignored) AND a post-rescue step fails: three rolls, the file never touched or re-tracked"
if [ "$IS_ROOT" = 1 ]; then ok "R4: skipped (root ignores directory permissions)"; else
make_stash_pop_conflict; cc_url
printf 'SECRET-CLIENT-VALUE\n' > "$CO/main.txt"; cp -p "$CO/main.txt" "$ROOT/main.client"
git -C "$CO" rm -q --cached main.txt; printf 'main.txt\n' >> "$CO/.git/info/exclude"; add_untracked "$CO"
mkdir -p "$CO/src/custom"; printf 'export const mine = 1\n' > "$CO/src/custom/mine.ts"; git -C "$CO" add src/custom/mine.ts
upstream_moves; chmod 555 "$CO/src/custom"
HEAD0="$(git -C "$CO" rev-parse HEAD)"
roll_skips "R4 roll 1" "$CO" "$HEAD0"
roll_skips "R4 roll 2" "$CO" "$HEAD0"
cmp -s "$ROOT/main.client" "$CO/main.txt" && ! git -C "$CO" ls-files --error-unmatch main.txt >/dev/null 2>&1 && untracked_intact "$CO" \
  && ok "R4a: after two failed rolls main.txt is byte-identical, still untracked" || bad "R4a: main.txt disturbed"
chmod 755 "$CO/src/custom"
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && [ ! -e "$CO/$MARKER" ] && cmp -s "$ROOT/main.client" "$CO/main.txt" && ! git -C "$CO" ls-files --error-unmatch main.txt >/dev/null 2>&1 \
   && untracked_intact "$CO" && cmp -s "$ROOT/main.client" "$(ls "$CO"/.client-preserved/leftover-*/main.txt | head -1)" \
   && ! printf '%s' "$(note_of "$CO")$OUT" | grep -q 'NOT-A-REAL-TOKEN'; then
  ok "R4b: roll 3 recovers; main.txt still byte-identical and untracked (never overwritten, never re-added); a copy of it is kept"
else bad "R4b: roll 3: $(printf '%s' "$OUT" | tail -3 | tr '\n' '|')"; fi
fi

hdr "R5 - the index is locked: the recovery fails BEFORE touching anything and says so truthfully; recovers once the lock is gone"
make_stash_pop_conflict; add_untracked "$CO"; : > "$CO/.git/index.lock"
S0="$(snap "$CO")"
run_recover "$CO" >/dev/null 2>&1; RC=$?
NOTE="$(note_of "$CO")"
if [ "$RC" -ne 0 ] && [ "$(snap "$CO")" = "$S0" ] && [ -e "$CO/$MARKER" ] && printf '%s' "$NOTE" | grep -q 'left exactly as found' \
   && printf '%s' "$NOTE" | grep -q 'No rescue branch exists' && ! printf '%s' "$NOTE" | grep -q 'could NOT be moved' && [ ! -e "$CO/.client-preserved" ]; then
  ok "R5: nothing changed, marker written, the note claims no rescue branch and no move"
else bad "R5: rc=$RC note=$NOTE"; fi
rm -f "$CO/.git/index.lock"
run_recover "$CO" >/dev/null 2>&1 && [ ! -e "$CO/$MARKER" ] && [ -z "$(git -C "$CO" ls-files -u)" ] && ok "R5b: once the lock is gone the recovery succeeds and clears the marker" || bad "R5b: no recovery after the lock cleared"

hdr "R6 - X2 (ignored file): the client untracked an ignored file; recovery never overwrites it, the gate goes on safely"
make_stash_pop_conflict
printf 'SECRET-CLIENT-VALUE\n' > "$CO/main.txt"; cp -p "$CO/main.txt" "$ROOT/main.client"
git -C "$CO" rm -q --cached main.txt; printf 'main.txt\n' >> "$CO/.git/info/exclude"; add_untracked "$CO"
OUT="$(run_gate "$CO")"
if cmp -s "$ROOT/main.client" "$CO/main.txt" && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] && untracked_intact "$CO" && gate_proceeds "$OUT" \
   && cmp -s "$ROOT/main.client" "$CO"/.client-preserved/leftover-*/main.txt && ! git -C "$CO" ls-files --error-unmatch main.txt >/dev/null 2>&1; then
  ok "R6: the ignored file is byte-identical on disk and in the copy, still untracked; the recovery succeeded"
else bad "R6: ignored file overwritten or recovery failed ($(head -c 60 "$CO/main.txt" | tr '\n' '|'))"; fi

# ── Q. QC round 5: several failed rolls in a row. The marker is CUMULATIVE, so every operator line names the
#    rescue branch that really holds the client's edit and every file an earlier roll really returned to HEAD. ──
marker_all() { sed -n "s/^$2=//p" "$1/$MARKER" 2>/dev/null; }
# branch_for <output> <path>: the branch the operator line names as holding <path>
branch_for() { printf '%s' "$1" | grep -o "$2 (kept on git branch '[^']*'" | head -n 1 | sed "s/.*branch '//; s/'\$//"; }
named_branches_exist() { local b; for b in $(printf '%s' "$1" | grep -o 'cc-rescue/[0-9TZ]*\(-[0-9]*\)\{0,1\}' | sort -u); do git -C "$2" rev-parse -q --verify "refs/heads/$b" >/dev/null 2>&1 || { echo "MISSING:$b"; return 1; }; done; }
make_q_case() { # stash-pop leftover on cfg/logo.json (its directory is made read-only later) + a live client edit to src/app/route.ts
  new_case; CO="$ROOT/co"
  mkdir -p "$SEED/cfg" "$SEED/src/app"; printf 'logo=default\nother=keep\n' > "$SEED/cfg/logo.json"; printf 'export const a = 1;\n' > "$SEED/src/app/route.ts"
  git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "cfg and route"; git -C "$SEED" push --quiet origin main
  git clone --quiet "$ORIGIN" "$CO"; cc_url
  printf 'logo=CLIENT-EDIT\nother=keep\n' > "$CO/cfg/logo.json"; git -C "$CO" stash push -q -m auto
  printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/cfg/logo.json"; git -C "$SEED" commit --quiet -am "upstream logo"; git -C "$SEED" push --quiet origin main
  git -C "$CO" pull --quiet --ff-only origin main; git -C "$CO" stash pop -q >/dev/null 2>&1 || true
  printf 'export const a = 1; // CLIENT LIVE TWEAK\n' > "$CO/src/app/route.ts"
  add_untracked "$CO"; upstream_moves
}
if [ "$IS_ROOT" = 1 ]; then ok "Q: skipped (root ignores directory permissions)"; else

hdr "Q6 - the SAME obstacle every roll; roll 1 really returns route.ts to HEAD, rolls 2 and 3 must still name the branch that holds the edit"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "Q6 roll 1" "$CO" "$HEAD0"; OUT1="$LAST_GATE"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
if [ "$(mk_marker_field "$CO" checkout)" = changed ] && [ "$(cat "$CO/src/app/route.ts")" = 'export const a = 1;' ] \
   && [ "$(marker_all "$CO" reverted)" = 'src/app/route.ts' ] && [ "$(mk_marker_field "$CO" rescue_branches)" = "$R1" ] \
   && git -C "$CO" show "$R1:src/app/route.ts" | grep -q 'CLIENT LIVE TWEAK' && [ "$(branch_for "$OUT1" src/app/route.ts)" = "$R1" ] \
   && printf '%s' "$OUT1" | grep -q 'PARTLY' && ! printf '%s' "$OUT1" | grep -q 'left exactly as found\|No rescue branch exists'; then
  ok "Q6a: roll 1: route.ts really went back to HEAD, the marker says changed and lists it, $R1 holds the tweak and is the branch named"
else bad "Q6a: roll 1 claims: $(printf '%s' "$OUT1" | tr '\n' '|' | cut -c1-900) marker=$(tr '\n' ' ' < "$CO/$MARKER")"; fi
roll_skips "Q6 roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
NB="$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*' | wc -l | tr -d ' ')"
if [ "$(mk_marker_field "$CO" checkout)" = changed ] && [ "$(marker_all "$CO" reverted)" = 'src/app/route.ts' ] && [ "$(branch_for "$OUT2" src/app/route.ts)" = "$R1" ] \
   && printf '%s' "$(mk_marker_field "$CO" rescue_branches)" | grep -q "$R1" && [ -z "$(named_branches_exist "$OUT2" "$CO")" ] \
   && ! printf '%s' "$OUT2" | grep -q 'left exactly as found\|No rescue branch exists\|all still in place' && printf '%s' "$OUT2" | grep -q 'no longer live'; then
  ok "Q6b: roll 2: the file roll 1 returned to HEAD is still listed as no longer live, kept on $R1 (the branch with the edit), not on roll 2's own branch; every named branch exists"
else bad "Q6b: roll 2 claims: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-1100) marker=$(tr '\n' ' ' < "$CO/$MARKER")"; fi
chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
if gate_proceeds "$OUT3" && [ ! -e "$CO/$MARKER" ] && [ "$(branch_for "$OUT3" src/app/route.ts)" = "$R1" ] && printf '%s' "$OUT3" | grep -q 'cfg/logo.json' \
   && [ -z "$(named_branches_exist "$OUT3" "$CO")" ] && ! printf '%s' "$OUT3" | grep -q 'No rescue branch exists' \
   && git -C "$CO" show "$R1:src/app/route.ts" | grep -q 'CLIENT LIVE TWEAK' && [ "$(cat "$CO/src/app/route.ts")" = 'export const a = 1;' ] \
   && [ "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*' | wc -l | tr -d ' ')" = "$NB" ] && untracked_intact "$CO"; then
  ok "Q6c: roll 3 recovers; the success note still names $R1 for route.ts and lists cfg/logo.json; the identical retry reused its branch (still $NB branches)"
else bad "Q6c: roll 3: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1100)"; fi

hdr "Q5 - roll 1 fails AFTER really returning route.ts to HEAD; roll 2 then fails EARLIER (stale index.lock): roll 2 must not say 'exactly as found' or 'no rescue branch'"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "Q5 roll 1" "$CO" "$HEAD0"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
: > "$CO/.git/index.lock"; S0="$(snap "$CO")"
roll_skips "Q5 roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
if [ "$(mk_marker_field "$CO" checkout)" = changed ] && [ "$(mk_marker_field "$CO" rescue)" = "$R1" ] && [ "$(marker_all "$CO" reverted)" = 'src/app/route.ts' ] \
   && [ "$(branch_for "$OUT2" src/app/route.ts)" = "$R1" ] && ! printf '%s' "$OUT2" | grep -q 'left exactly as found\|No rescue branch exists\|all still in place' \
   && printf '%s' "$OUT2" | grep -q 'index is locked' && printf '%s' "$OUT2" | grep -q 'This attempt changed nothing' && [ "$(snap "$CO")" = "$S0" ] \
   && [ "$(cat "$CO/src/app/route.ts")" = 'export const a = 1;' ]; then
  ok "Q5a: the lock failure keeps checkout=changed, rescue=$R1 and the reverted list; the text names $R1 for route.ts and says this attempt changed nothing"
else bad "Q5a: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-1100) marker=$(tr '\n' ' ' < "$CO/$MARKER")"; fi
rm -f "$CO/.git/index.lock"; chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
if gate_proceeds "$OUT3" && [ ! -e "$CO/$MARKER" ] && [ "$(branch_for "$OUT3" src/app/route.ts)" = "$R1" ] && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "Q5b: once the lock is gone the recovery succeeds and the success note still names $R1 for route.ts"
else bad "Q5b: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-900)"; fi

hdr "Q1 - a post-rescue failure that cleaned NOTHING (the conflicted file cannot be rewritten): marker unchanged, no PARTLY, git state identical, two rolls reuse one branch"
make_q_case; git -C "$CO" checkout -q -- src/app/route.ts; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
T0="$(tracked_snap "$CO")"
roll_skips "Q1 roll 1" "$CO" "$HEAD0"; OUT1="$LAST_GATE"
roll_skips "Q1 roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
if [ "$(mk_marker_field "$CO" checkout)" = unchanged ] && [ "$(tracked_snap "$CO")" = "$T0" ] && [ -z "$(marker_all "$CO" reverted)" ] \
   && ! printf '%s%s' "$OUT1" "$OUT2" | grep -q 'PARTLY' && printf '%s' "$OUT2" | grep -q 'left exactly as found' && ! printf '%s' "$OUT2" | grep -q 'No rescue branch exists' \
   && [ -z "$(named_branches_exist "$OUT2" "$CO")" ] && [ "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*' | wc -l | tr -d ' ')" = 1 ]; then
  ok "Q1a: HEAD, the full index and every tracked file are byte-identical after two rolls; 'unchanged' and no PARTLY; one rescue branch, named and real"
else bad "Q1a: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-900)"; fi
chmod 755 "$CO/cfg"

hdr "Q4 - roll 1 fails after the rescue but cleaned nothing; roll 2 fails earlier (stale index.lock): still no false 'no rescue branch'"
make_q_case; git -C "$CO" checkout -q -- src/app/route.ts; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "Q4 roll 1" "$CO" "$HEAD0"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
: > "$CO/.git/index.lock"; T0="$(tracked_snap "$CO")"
roll_skips "Q4 roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
if [ "$(mk_marker_field "$CO" checkout)" = unchanged ] && [ "$(mk_marker_field "$CO" rescue)" = "$R1" ] && [ "$(tracked_snap "$CO")" = "$T0" ] \
   && printf '%s' "$OUT2" | grep -q "$R1" && ! printf '%s' "$OUT2" | grep -q 'No rescue branch exists\|PARTLY' && printf '%s' "$OUT2" | grep -q 'index is locked'; then
  ok "Q4: the early failure keeps the rescue branch $R1 in the marker and the text names it instead of claiming none exists"
else bad "Q4: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-900) marker=$(tr '\n' ' ' < "$CO/$MARKER")"; fi
rm -f "$CO/.git/index.lock"; chmod 755 "$CO/cfg"

hdr "Q7 - the installer's own recovery call (no gate): roll 1 reverts route.ts then fails, roll 2 fails on a stale lock, roll 3 recovers; every note line is true"
make_q_case; chmod 555 "$CO/cfg"
run_recover "$CO" >/dev/null 2>&1; RC1=$?; N1="$(note_of "$CO")"; rm -f "$CO/.git/onboarding-cc-leftover-note.txt"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
: > "$CO/.git/index.lock"; run_recover "$CO" >/dev/null 2>&1; RC2=$?; N2="$(note_of "$CO")"; rm -f "$CO/.git/onboarding-cc-leftover-note.txt" "$CO/.git/index.lock"
chmod 755 "$CO/cfg"; run_recover "$CO" >/dev/null 2>&1; RC3=$?; N3="$(note_of "$CO")"
if [ "$RC1" -ne 0 ] && [ "$RC2" -ne 0 ] && [ "$RC3" -eq 0 ] && [ "$(branch_for "$N2" src/app/route.ts)" = "$R1" ] && [ "$(branch_for "$N3" src/app/route.ts)" = "$R1" ] \
   && ! printf '%s' "$N2" | grep -q 'exactly as found\|No rescue branch exists\|all still in place' && [ -z "$(named_branches_exist "$N1$N2$N3" "$CO")" ] \
   && [ ! -e "$CO/$MARKER" ] && printf '%s' "$N3" | grep -q 'no longer live'; then
  ok "Q7: the notes of failed roll 2 and of the successful roll 3 both name $R1 (the branch with route.ts's edit); no untrue line"
else bad "Q7: rc=$RC1/$RC2/$RC3 N2=$N2 N3=$N3"; fi
fi

# ── S. QC round 6: a locked conflicted file in a REUSED copy folder, and a merge leftover whose upstream half is not the
#    client's. Every printed line must be true: three rolls through the real gate, fast path and probe. ──
lock_file()   { chmod 444 "$1" 2>/dev/null; command -v chflags >/dev/null 2>&1 && chflags uchg "$1" 2>/dev/null; true; }
unlock_file() { command -v chflags >/dev/null 2>&1 && chflags nouchg "$1" 2>/dev/null; chmod 644 "$1" 2>/dev/null; true; }
if [ "$IS_ROOT" = 1 ]; then ok "S: skipped (root ignores directory permissions)"; else

hdr "S1 - B1: the conflicted file is read-only/locked; roll 1 makes a plain copy, an earlier-style LOCKED copy sits in the reused folder; the success note must still list it"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
lock_file "$CO/cfg/logo.json"
roll_skips "S1 roll 1" "$CO" "$HEAD0"; OUT1="$LAST_GATE"
CPY="$(ls "$CO"/.client-preserved/leftover-*/cfg/logo.json 2>/dev/null | head -n 1)"
if [ -n "$CPY" ] && [ -w "$CPY" ] && grep -q 'CLIENT-EDIT' "$CPY"; then
  ok "S1a: the copy of the read-only/locked file is plain: its mode and flag were not carried over (it is writable)"
else bad "S1a: copy missing or carried the lock: ${CPY:-none}"; fi
lock_file "$CPY"
roll_skips "S1 roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
unlock_file "$CO/cfg/logo.json"; chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
if gate_proceeds "$OUT3" && [ ! -e "$CO/$MARKER" ] && ! grep -q 'CLIENT-EDIT' "$CO/cfg/logo.json" \
   && [ -n "$(branch_for "$OUT3" cfg/logo.json)" ] && [ "$(branch_for "$OUT3" src/app/route.ts)" = "$R1" ] \
   && printf '%s' "$OUT3" | grep -q 'cfg/logo.json (kept on git branch .*as a plain copy in' \
   && ! printf '%s' "$OUT3" | grep -q 'plain copy could not be made\|: none\.' && [ -z "$(named_branches_exist "$OUT2$OUT3" "$CO")" ] \
   && grep -q 'CLIENT-EDIT' "$CPY"; then
  ok "S1b: roll 3 lists cfg/logo.json AND route.ts as no longer live (route.ts on $R1, each with its branch and copy), never 'none' or 'a plain copy could not be made'; the locked identical copy counts as kept"
else bad "S1b: roll 3 note: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1200)"; fi
printf '%s' "$OUT2" | grep -q 'plain copy could not be made' && bad "S1c: roll 2 claims no copy exists" || ok "S1c: roll 2 never claims a missing copy"

hdr "S2 - B2: X7 merge shape (upstream changed many files the client never touched) + a locked conflicted file: upstream's files are never called client-edited, in any roll"
new_case; CO="$ROOT/co"
mkdir -p "$SEED/cfg" "$SEED/src/app"; printf 'logo=default\n' > "$SEED/cfg/logo.json"; printf 'export const a = 1;\n' > "$SEED/src/app/route.ts"
git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "cfg and route"; git -C "$SEED" push --quiet origin main
git clone --quiet "$ORIGIN" "$CO"; cc_url
printf 'logo=CLIENT\n' > "$CO/cfg/logo.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\n' > "$SEED/cfg/logo.json"; for i in 1 2 3; do printf 'u%s\n' "$i" > "$SEED/up$i.txt"; done; printf 'export const a = 9;\n' > "$SEED/src/app/route.ts"
git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "upstream many files"; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
add_untracked "$CO"; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"; lock_file "$CO/cfg/logo.json"
roll_skips "S2 roll 1" "$CO" "$HEAD0"; OUT1="$LAST_GATE"
roll_skips "S2 roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
BAD_RV="$(marker_all "$CO" reverted | grep -E 'up[123]\.txt|route\.ts' || true)"; BAD_ON="$(marker_all "$CO" reverted_on | grep -E 'up[123]\.txt|route\.ts' || true)"
NOSTAT() { printf '%s' "$1" | grep -v '^      [A-Z?][A-Z?] '; }
if [ -z "$BAD_RV" ] && [ -z "$BAD_ON" ] && ! { NOSTAT "$OUT1"; NOSTAT "$OUT2"; } | grep -Eq 'up[123]\.txt|route\.ts \(kept' \
   && printf '%s%s' "$OUT1" "$OUT2" | grep -q 'set aside' && ! printf '%s%s' "$OUT1" "$OUT2" | grep -q 'client-edited version of each is saved as named): up'; then
  ok "S2a: after two failed rolls the marker records only the client's own paths, and no line calls upstream's files client-edited (they are described as set aside)"
else bad "S2a: rv=[$BAD_RV] on=[$BAD_ON] roll2=$(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-1200)"; fi
unlock_file "$CO/cfg/logo.json"; chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
LIVE3="${OUT3#*no longer live}"
if gate_proceeds "$OUT3" && [ ! -e "$CO/$MARKER" ] && printf '%s' "$LIVE3" | grep -q 'cfg/logo.json' && ! NOSTAT "$OUT3" | grep -Eq 'up[123]\.txt' \
   && ! printf '%s' "$LIVE3" | grep -q 'route.ts (' && [ ! -e "$CO"/.client-preserved/leftover-*/up1.txt ] && untracked_intact "$CO" \
   && [ -z "$(named_branches_exist "$OUT1$OUT2$OUT3" "$CO")" ]; then
  ok "S2b: roll 3 lists only the client's cfg/logo.json as no longer live; upstream's files are not named as client files; every named branch exists"
else bad "S2b: roll 3 note: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1200)"; fi

hdr "S3 - non-blocking: a mode-only client change (chmod +x) that the clean-up puts back is a real change: never 'left exactly as found'"
make_q_case; git -C "$CO" checkout -q -- src/app/route.ts; chmod 755 "$CO/main.txt"; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "S3 roll 1" "$CO" "$HEAD0"; OUT1="$LAST_GATE"
if [ ! -x "$CO/main.txt" ] && [ "$(mk_marker_field "$CO" checkout)" = changed ] && [ "$(marker_all "$CO" reverted)" = 'main.txt' ] \
   && ! printf '%s' "$OUT1" | grep -q 'left exactly as found\|did not change any tracked file'; then
  ok "S3: the mode that was put back counts as a change: the marker says changed, lists main.txt, and the text does not claim 'as found'"
else bad "S3: mode=$([ -x "$CO/main.txt" ] && echo x || echo plain) marker=$(tr '\n' ' ' < "$CO/$MARKER") text=$(printf '%s' "$OUT1" | tr '\n' '|' | cut -c1-700)"; fi
chmod 755 "$CO/cfg"

hdr "S4 - non-blocking: two attempts within one second never share (and overwrite) one copy folder"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "S4 roll 1" "$CO" "$HEAD0"
printf 'export const a = 1; // SECOND TWEAK\n' > "$CO/src/app/route.ts"
roll_skips "S4 roll 2" "$CO" "$HEAD0"
if [ -n "$(grep -l 'CLIENT LIVE TWEAK' "$CO"/.client-preserved/leftover-*/src/app/route.ts 2>/dev/null)" ] && [ -n "$(grep -l 'SECOND TWEAK' "$CO"/.client-preserved/leftover-*/src/app/route.ts 2>/dev/null)" ]; then
  ok "S4: both edits of route.ts still exist as copies (no overwrite)"; else bad "S4: a copy was overwritten: $(cd "$CO" && ls -d .client-preserved/leftover-* | tr '\n' ' ')"; fi
chmod 755 "$CO/cfg"

hdr "S5 - non-blocking: the operator finishes the leftover by hand after a failed roll: the probe and the gate say only a stale marker was left"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "S5 roll 1" "$CO" "$HEAD0"
chmod 755 "$CO/cfg"; printf 'logo=RESOLVED-BY-HAND\nother=keep\n' > "$CO/cfg/logo.json"; git -C "$CO" add cfg/logo.json; git -C "$CO" checkout -q -- src/app/route.ts 2>/dev/null; git -C "$CO" commit -q -m "resolved by hand" 2>/dev/null || true
if [ -z "$(git -C "$CO" ls-files -u)" ] && [ -e "$CO/$MARKER" ]; then
  P="$(run_probe "$CO")"; G="$(run_gate "$CO")"
  if ! printf '%s' "$P" | grep -q 'is left in the checkout and an earlier recovery' && printf '%s' "$P" | grep -q 'marker from an earlier FAILED recovery' \
     && printf '%s' "$G" | grep -q 'only a stale marker' && ! printf '%s' "$G" | grep -q 'carried an unfinished earlier git operation — cleared' && gate_proceeds "$G" && [ ! -e "$CO/$MARKER" ]; then
    ok "S5: after a hand-finished leftover the probe and the gate name the stale marker, not an unfinished operation"
  else bad "S5: probe=$(printf '%s' "$P" | tr '\n' '|' | cut -c1-500) gate=$(printf '%s' "$G" | tr '\n' '|' | cut -c1-700)"; fi
else bad "S5: could not set up the hand-finished leftover"; fi

# ── T. QC round 7: the LAST roll finds nothing new to save (an earlier attempt already returned the files to HEAD and only the
#    `--quit` step failed). The success note must still list every file that is no longer live. A git shim makes only `--quit` fail. ──
PATH0="$PATH"
make_shim() { mkdir -p "$ROOT/shim"; printf '#!/bin/sh\nfor a in "$@"; do [ "$a" = "--quit" ] && exit 1; done\nexec "%s" "$@"\n' "$(command -v git)" > "$ROOT/shim/git"; chmod 755 "$ROOT/shim/git"; }
shim_on()  { PATH="$ROOT/shim:$PATH0"; export PATH; }
shim_off() { PATH="$PATH0"; export PATH; }
make_t_case() { # $1 = merge | cherry | rebase ; leaves CO inside that unfinished operation + a live client tweak to src/app/route.ts
  new_case; CO="$ROOT/co"
  mkdir -p "$SEED/cfg" "$SEED/src/app"; printf 'logo=default\nother=keep\n' > "$SEED/cfg/logo.json"; printf 'export const a = 1;\n' > "$SEED/src/app/route.ts"
  git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "cfg and route"; git -C "$SEED" push --quiet origin main
  git clone --quiet "$ORIGIN" "$CO"; cc_url
  case "$1" in
    cherry)
      git -C "$CO" checkout -q -b side; printf 'logo=SIDE\nother=keep\n' > "$CO/cfg/logo.json"; git -C "$CO" commit --quiet -am side
      git -C "$CO" checkout -q main; printf 'logo=CLIENT\nother=keep\n' > "$CO/cfg/logo.json"; git -C "$CO" commit --quiet -am "client logo"
      git -C "$CO" cherry-pick side >/dev/null 2>&1 || true; upstream_moves ;;
    *)
      printf 'logo=CLIENT\nother=keep\n' > "$CO/cfg/logo.json"; git -C "$CO" commit --quiet -am "client logo"
      printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/cfg/logo.json"; git -C "$SEED" commit --quiet -am "upstream logo"; git -C "$SEED" push --quiet origin main
      git -C "$CO" fetch --quiet origin
      if [ "$1" = merge ]; then git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
      else git -C "$CO" rebase origin/main >/dev/null 2>&1 || true; fi ;;
  esac
  printf 'export const a = 1; // CLIENT LIVE TWEAK\n' > "$CO/src/app/route.ts"; add_untracked "$CO"
  make_shim
}
t_op_present() { [ -e "$1/.git/MERGE_HEAD" ] || [ -e "$1/.git/CHERRY_PICK_HEAD" ] || [ -d "$1/.git/rebase-merge" ] || [ -d "$1/.git/rebase-apply" ]; }
for SHAPE in merge cherry rebase; do for VIA in gate installer; do
  [ "$VIA" = installer ] && [ "$SHAPE" != merge ] && continue
  hdr "T-$SHAPE ($VIA) - earlier attempt returned the files to HEAD, only --quit failed; roll 3 finds nothing new: the note must still name every file no longer live"
  make_t_case "$SHAPE"; HEAD0="$(git -C "$CO" rev-parse HEAD)"
  if ! t_op_present "$CO"; then bad "T-$SHAPE: the unfinished $SHAPE operation could not be set up"; continue; fi
  shim_on
  # a rebase leaves HEAD detached on origin/main (HEAD is unchanged by the recovery; nothing is deployed from it)
  if [ "$SHAPE" = rebase ]; then RS_ALLOW_DEPLOYED=1; else RS_ALLOW_DEPLOYED=0; fi
  roll_skips "T-$SHAPE roll 1" "$CO" "$HEAD0"
  AFTER1_OK=0
  [ "$(cat "$CO/src/app/route.ts")" = 'export const a = 1;' ] && ! grep -q '<<<<<<<' "$CO/cfg/logo.json" && t_op_present "$CO" \
    && [ "$(mk_marker_field "$CO" checkout)" = changed ] && marker_all "$CO" reverted | grep -qx 'src/app/route.ts' && marker_all "$CO" reverted | grep -qx 'cfg/logo.json' && AFTER1_OK=1
  [ $AFTER1_OK = 1 ] && ok "T-$SHAPE roll 1: both files really went back to HEAD, only the --quit step failed (operation still open, marker lists both)" \
                      || bad "T-$SHAPE roll 1: not the intended shape: $(tr '\n' ' ' < "$CO/$MARKER")"
  roll_skips "T-$SHAPE roll 2" "$CO" "$HEAD0"
  shim_off; RS_ALLOW_DEPLOYED=0
  if [ "$VIA" = gate ]; then OUT3="$(run_gate "$CO")"; else run_recover "$CO" >/dev/null 2>&1; OUT3="$(note_of "$CO")"; fi
  RB="$(branch_for "$OUT3" src/app/route.ts)"
  if { [ "$VIA" = installer ] || gate_proceeds "$OUT3"; } && [ ! -e "$CO/$MARKER" ] && ! t_op_present "$CO" \
     && printf '%s' "$OUT3" | grep -q 'no longer live' \
     && printf '%s' "$OUT3" | grep -q "src/app/route.ts (kept on git branch '[^']*' and as a plain copy in \.client-preserved/leftover-" \
     && printf '%s' "$OUT3" | grep -q "cfg/logo.json (kept on git branch '[^']*' and as a plain copy in \.client-preserved/leftover-" \
     && [ -n "$RB" ] && git -C "$CO" show "$RB:src/app/route.ts" | grep -q 'CLIENT LIVE TWEAK' && [ "$(cat "$CO/src/app/route.ts")" = 'export const a = 1;' ] \
     && [ -z "$(named_branches_exist "$OUT3" "$CO")" ] && grep -rq 'CLIENT LIVE TWEAK' "$CO"/.client-preserved/leftover-*/src/app/route.ts && untracked_intact "$CO"; then
    ok "T-$SHAPE: roll 3 names src/app/route.ts and cfg/logo.json as no longer live, each with an existing branch and a real copy; live files are HEAD's, the tweak is on $RB"
  else bad "T-$SHAPE: roll 3 note: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1400)"; fi
done; done

hdr "T5 - the client edits route.ts AGAIN between rolls: the per-file line names the branch and copy of the NEWEST version"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "T5 roll 1" "$CO" "$HEAD0"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
printf 'export const a = 1; // NEWER CLIENT TWEAK\n' > "$CO/src/app/route.ts"
roll_skips "T5 roll 2" "$CO" "$HEAD0"
R2="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | grep -vx "$R1" | head -n 1)"
chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
RB="$(branch_for "$OUT3" src/app/route.ts)"
CPYF="$(printf '%s' "$OUT3" | grep -o "src/app/route.ts (kept on git branch '[^']*' and as a plain copy in [^ ]*" | head -n 1 | sed 's/.* in //; s#/).*$##; s#/$##')"
if gate_proceeds "$OUT3" && [ -n "$R2" ] && [ "$RB" = "$R2" ] && git -C "$CO" show "$RB:src/app/route.ts" | grep -q 'NEWER CLIENT TWEAK' \
   && [ -n "$CPYF" ] && grep -q 'NEWER CLIENT TWEAK' "$CO/$CPYF/src/app/route.ts" && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "T5: route.ts is tied to $R2 and the copy folder $CPYF, which hold the newer edit (not the older one on $R1)"
else bad "T5: R1=$R1 R2=$R2 line=$(printf '%s' "$OUT3" | grep -o "src/app/route.ts ([^)]*)" | head -n 1) note=$(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-900)"; fi

hdr "T6 - a mode-only change (chmod +x): the line says the mode change is kept on the branch only and claims no copy holds it"
make_q_case; git -C "$CO" checkout -q -- src/app/route.ts; chmod 755 "$CO/main.txt"; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "T6 roll 1" "$CO" "$HEAD0"
chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
if gate_proceeds "$OUT3" && printf '%s' "$OUT3" | grep -q "main.txt (only its mode change (executable bit) is kept, on git branch 'cc-rescue/[^']*' only; no copy holds it)" \
   && ! printf '%s' "$OUT3" | grep -q "main.txt (kept on git branch\|main.txt ([^)]*plain copy" && printf '%s' "$OUT3" | grep -q "cfg/logo.json (kept on git branch '[^']*' and as a plain copy in" \
   && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "T6: main.txt is described as a mode change on the branch only; the real content file keeps its plain copy"
else bad "T6: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1200)"; fi

hdr "T7 - an ordinary dirty-overlap SKIP never prints 'untracked file(s) - not dirt, refresh proceeds' before 'refresh SKIPPED'; a proceeding gate still does"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"; add_untracked "$CO"
printf 'logo=CLIENT-UNCOMMITTED\nother=keep\n' > "$CO/logo-config.json"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
OUT="$(run_gate "$CO")"
if ! gate_proceeds "$OUT" && printf '%s' "$OUT" | grep -q 'refresh SKIPPED' && ! printf '%s' "$OUT" | grep -q 'not dirt, refresh proceeds'; then
  ok "T7a: the ordinary SKIP prints no 'not dirt, refresh proceeds' line"; else bad "T7a: $(printf '%s' "$OUT" | tr '\n' '|' | cut -c1-600)"; fi
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"; add_untracked "$CO"
OUT="$(run_gate "$CO")"
if gate_proceeds "$OUT" && printf '%s' "$OUT" | grep -q 'untracked file(s) — not dirt, refresh proceeds'; then
  ok "T7b: a gate that proceeds still says the untracked files are not dirt"; else bad "T7b: $(printf '%s' "$OUT" | tr '\n' '|' | cut -c1-600)"; fi

hdr "MM - B1: a merge leftover plus chmod +x on a file upstream did NOT touch: the +x is the client's own change, never 'upstream'"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; printf 'u1\n' > "$SEED/up1.txt"
git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "upstream"; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
chmod 755 "$CO/main.txt"; add_untracked "$CO"
run_recover "$CO" >/dev/null 2>&1
NOTE="$(note_of "$CO")"; RB="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
if [ -n "$RB" ] && git -C "$CO" ls-tree "$RB" -- main.txt | grep -q '^100755' && git -C "$CO" ls-tree origin/main -- main.txt | grep -q '^100644' && [ ! -x "$CO/main.txt" ] \
   && printf '%s' "$NOTE" | grep -q "main.txt (only its mode change (executable bit) is kept, on git branch '$RB' only; no copy holds it)" \
   && printf '%s' "$NOTE" | grep -q 'Upstream changes from the interrupted merge (1 file(s))' && ! printf '%s' "$NOTE" | grep -q 'up1.txt' && untracked_intact "$CO"; then
  ok "MM: main.txt is listed as the client's mode-only change kept on $RB; only up1.txt is counted as upstream's (1 file); the live main.txt is 644"
else bad "MM: $NOTE"; fi

hdr "MM-multi - B1 over rolls: the same shape with MERGE_HEAD held by a failing --quit; roll 1 and 2 keep main.txt in the marker, roll 3 names it"
make_t_case merge; chmod 755 "$CO/main.txt"; HEAD0="$(git -C "$CO" rev-parse HEAD)"
shim_on
roll_skips "MM-multi roll 1" "$CO" "$HEAD0"
M1_OK=0; marker_all "$CO" reverted | grep -qx 'main.txt' && marker_all "$CO" reverted_on | grep -q "main.txt" && [ ! -x "$CO/main.txt" ] && t_op_present "$CO" && M1_OK=1
[ $M1_OK = 1 ] && ok "MM-multi roll 1: main.txt went back to 644, MERGE_HEAD is still held, the marker records reverted=main.txt" || bad "MM-multi roll 1: marker=$(tr '\n' ' ' < "$CO/$MARKER")"
roll_skips "MM-multi roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
shim_off
OUT3="$(run_gate "$CO")"; RB="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
if gate_proceeds "$OUT3" && [ ! -e "$CO/$MARKER" ] && printf '%s' "$OUT2" | grep -q "main.txt (only its mode change" \
   && printf '%s' "$OUT3" | grep -q "main.txt (only its mode change (executable bit) is kept, on git branch 'cc-rescue/[^']*' only; no copy holds it)" \
   && git -C "$CO" ls-tree "$RB" -- main.txt | grep -q '^100755' && [ ! -x "$CO/main.txt" ] && [ -z "$(named_branches_exist "$OUT2$OUT3" "$CO")" ]; then
  ok "MM-multi roll 3: main.txt is listed (mode-only, on the branch only) in roll 2's skip text and in the success note; the +x is on $RB"
else bad "MM-multi roll 3: OUT2=$(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-700) OUT3=$(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-900)"; fi

hdr "S5b - B2: the client edits route.ts AGAIN after roll 1 returned it; roll 2 fails early (stale index.lock): the newer edit is LIVE and the text says so"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "S5b roll 1" "$CO" "$HEAD0"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
printf 'export const a = 1; // SECOND TWEAK\n' > "$CO/src/app/route.ts"; : > "$CO/.git/index.lock"
roll_skips "S5b roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
if grep -q 'SECOND TWEAK' "$CO/src/app/route.ts" && printf '%s' "$OUT2" | grep -q "edited again" && printf '%s' "$OUT2" | grep -q 'LIVE in the checkout' \
   && printf '%s' "$OUT2" | grep -q "src/app/route.ts (kept on git branch '$R1'" && ! printf '%s' "$OUT2" | grep -q 'NOT as the client last left it' \
   && ! printf '%s' "$OUT2" | grep -q 'so they are no longer live in the checkout (the client-edited version of each is saved as named): src/app/route.ts'; then
  ok "S5b roll 2: route.ts is described as edited again and LIVE (older version on $R1); no 'NOT as the client last left it'"
else bad "S5b roll 2: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-1400)"; fi
rm -f "$CO/.git/index.lock"
roll_skips "S5b roll 3" "$CO" "$HEAD0"; OUT3="$LAST_GATE"
R2="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | grep -vx "$R1" | head -n 1)"
if [ -n "$R2" ] && [ "$(cat "$CO/src/app/route.ts")" = 'export const a = 1;' ] && git -C "$CO" show "$R2:src/app/route.ts" | grep -q 'SECOND TWEAK' \
   && printf '%s' "$OUT3" | grep -q "src/app/route.ts (kept on git branch '$R2'" && ! printf '%s' "$OUT3" | grep -q "src/app/route.ts (kept on git branch '$R1'" \
   && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "S5b roll 3: the attempt that returned route.ts again ties it to the newest branch $R2 everywhere (failure note too), not the older $R1"
else bad "S5b roll 3: R1=$R1 R2=$R2 $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1400)"; fi
chmod 755 "$CO/cfg"
OUT4="$(run_gate "$CO")"
if gate_proceeds "$OUT4" && [ ! -e "$CO/$MARKER" ] && [ "$(branch_for "$OUT4" src/app/route.ts)" = "$R2" ] && [ -z "$(named_branches_exist "$OUT4" "$CO")" ]; then
  ok "S5b roll 4: recovery succeeds and the success note names $R2 for route.ts"
else bad "S5b roll 4: $(printf '%s' "$OUT4" | tr '\n' '|' | cut -c1-1000)"; fi

hdr "S5e - the client DELETES route.ts after roll 1 returned it; roll 2 fails early (stale index.lock): the deletion is LIVE, never 'no longer live' or 'NOT as the client last left it'"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "S5e roll 1" "$CO" "$HEAD0"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
rm -f "$CO/src/app/route.ts"; : > "$CO/.git/index.lock"
roll_skips "S5e roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
if [ ! -e "$CO/src/app/route.ts" ] && printf '%s' "$OUT2" | grep -q 'the client then deleted again, so the deletion is live' \
   && printf '%s' "$OUT2" | grep -q "src/app/route.ts (kept on git branch '$R1'" && ! printf '%s' "$OUT2" | grep -q 'NOT as the client last left it' \
   && ! printf '%s' "$OUT2" | grep -q 'so they are no longer live in the checkout (the client-edited version of each is saved as named): src/app/route.ts' \
   && printf '%s' "$OUT2" | grep -q 'as the client last left it'; then
  ok "S5e roll 2: the re-deleted route.ts is described as a live deletion (older version on $R1); the working tree is said to be as the client left it"
else bad "S5e roll 2: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-1400)"; fi
rm -f "$CO/.git/index.lock"
roll_skips "S5e roll 3" "$CO" "$HEAD0"; OUT3="$LAST_GATE"
if ! printf '%s' "$OUT3" | grep -q 'NOT as the client last left it.*src/app/route.ts (kept' && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "S5e roll 3: every branch named in the skip text exists"
else bad "S5e roll 3: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1400)"; fi
chmod 755 "$CO/cfg"

hdr "X8Lb - the client deletes main.txt, roll 1 restores it, the client deletes it again; roll 2 (stale index.lock) says the deletion is live"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
rm -f "$CO/main.txt"
roll_skips "X8Lb roll 1" "$CO" "$HEAD0"
rm -f "$CO/main.txt"; printf 'export const a = 1; // CLIENT LIVE TWEAK 2\n' > "$CO/src/app/route.ts"; : > "$CO/.git/index.lock"
roll_skips "X8Lb roll 2" "$CO" "$HEAD0"; OUT2="$LAST_GATE"
if [ ! -e "$CO/main.txt" ] && printf '%s' "$OUT2" | grep -q 'the client then deleted again, so the deletion is live in the checkout (where an older version exists it is saved as named): main.txt' \
   && ! printf '%s' "$OUT2" | grep -q 'no longer live in the checkout (the client-edited version of each is saved as named): [^.]*main.txt' \
   && ! printf '%s' "$OUT2" | grep -q 'NOT as the client last left it'; then
  ok "X8Lb roll 2: main.txt is not listed as no longer live and the tree is not said to differ from the client's"
else bad "X8Lb roll 2: $(printf '%s' "$OUT2" | tr '\n' '|' | cut -c1-1400)"; fi
rm -f "$CO/.git/index.lock"
roll_skips "X8Lb roll 3" "$CO" "$HEAD0"; OUT3="$LAST_GATE"
if [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then ok "X8Lb roll 3: every branch named exists"; else bad "X8Lb roll 3: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1000)"; fi
chmod 755 "$CO/cfg"

hdr "X8Lc - the client deletes main.txt twice (roll 1 saved only the deletion); roll 3 succeeds and must not claim an older version of main.txt"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
rm -f "$CO/main.txt"
roll_skips "X8Lc roll 1" "$CO" "$HEAD0"
rm -f "$CO/main.txt"; : > "$CO/.git/index.lock"
roll_skips "X8Lc roll 2" "$CO" "$HEAD0"
if ! printf '%s' "$LAST_GATE" | grep -q 'main.txt (kept on git branch'; then ok "X8Lc roll 2: the failure line does not name the branch that records only the earlier deletion"
else bad "X8Lc roll 2: failure line names a deletion-only branch: $(printf '%s' "$LAST_GATE" | tr '\n' '|' | cut -c1-1400)"; fi
rm -f "$CO/.git/index.lock"; chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
if gate_proceeds "$OUT3" && ! printf '%s' "$OUT3" | grep -q 'saved an older version' \
   && ! printf '%s' "$OUT3" | grep -q 'main.txt (the older version' && printf '%s' "$OUT3" | grep -q 'main.txt' \
   && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "X8Lc roll 3: no older version of main.txt is claimed (the earlier branch records only a deletion)"
else bad "X8Lc roll 3: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1600)"; fi

hdr "X8Ld - X8Lc plus a client edit before roll 3 (a new branch is made): still no older version of main.txt is claimed"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
rm -f "$CO/main.txt"
roll_skips "X8Ld roll 1" "$CO" "$HEAD0"
rm -f "$CO/main.txt"; : > "$CO/.git/index.lock"
roll_skips "X8Ld roll 2" "$CO" "$HEAD0"
rm -f "$CO/.git/index.lock"; chmod 755 "$CO/cfg"
printf 'export const a = 1; // CLIENT EDIT BEFORE ROLL 3\n' > "$CO/src/app/route.ts"
OUT3="$(run_gate "$CO")"
if gate_proceeds "$OUT3" && ! printf '%s' "$OUT3" | grep -q 'saved an older version' \
   && ! printf '%s' "$OUT3" | grep -q 'main.txt (the older version' \
   && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "X8Ld roll 3: no older version of main.txt is claimed after a new rescue branch"
else bad "X8Ld roll 3: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1600)"; fi

hdr "CPI - a marker with checkout=changed but no reverted= path (only the index was rewritten): the skip text never says tracked files were returned"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'checkout=changed\nindex=replaced\n' > "$CO/$MARKER"
OUTC="$( ( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_leftover_skip_text "$CO" ) 2>&1 )"
if printf '%s' "$OUTC" | grep -q "changed only git's own bookkeeping" && ! printf '%s' "$OUTC" | grep -q 'tracked files were returned' && ! printf '%s' "$OUTC" | grep -q 'were edited again'; then
  ok "CPI: no reverted= path, so the skip text says only bookkeeping changed"; else bad "CPI: $OUTC"; fi

hdr "SYM - a reverted symlink identical to HEAD is not edited again (compared by link target)"
SY="$ROOT/sym"; git init -q "$SY"; ln -s target-a "$SY/lnk"; printf 'x\n' > "$SY/f"; git -C "$SY" add -A; git -C "$SY" -c user.name=t -c user.email=t@t commit -qm i
if ( source "$REPO_ROOT/32-command-center-setup/scripts/cc-leftover-lib.sh"; ! cc_leftover_live_edited "$SY" lnk && { rm "$SY/lnk"; ln -s target-b "$SY/lnk"; cc_leftover_live_edited "$SY" lnk; } && { rm "$SY/lnk"; cc_leftover_live_edited "$SY" lnk; } && cc_leftover_live_deleted "$SY" lnk ); then
  ok "SYM: same target = not edited; other target = edited; deleted = live deleted"; else bad "SYM: link comparison wrong"; fi
fi

hdr "SYMk - upstream adds a symlink (agents/a2/AGENTS.md -> ../_shared/AGENTS.md) in an interrupted merge: it is upstream's, never the client's; a client-repointed link is copied as a link"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
mkdir -p "$SEED/agents/_shared" "$SEED/agents/a1"; printf 'shared\n' > "$SEED/agents/_shared/AGENTS.md"; ln -s ../_shared/AGENTS.md "$SEED/agents/a1/AGENTS.md"
git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "agents"; git -C "$SEED" push --quiet origin main; git -C "$CO" pull --quiet origin main
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; mkdir -p "$SEED/agents/a2"; ln -s ../_shared/AGENTS.md "$SEED/agents/a2/AGENTS.md"
git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "upstream a2 + logo"; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
rm -f "$CO/agents/a1/AGENTS.md"; ln -s ../_shared/OTHER.md "$CO/agents/a1/AGENTS.md"
run_recover "$CO" >/dev/null 2>&1
NOTE="$(note_of "$CO")"; LIVE="${NOTE#*no longer live}"
CPL="$(ls "$CO"/.client-preserved/leftover-*/agents/a1/AGENTS.md 2>/dev/null | head -n 1)"
if [ -n "$NOTE" ] && printf '%s' "$LIVE" | grep -q 'logo-config.json' && ! printf '%s' "$LIVE" | grep -q 'agents/a2/AGENTS.md' \
   && { [ -z "$CPL" ] || { [ -L "$CPL" ] && [ "$(readlink "$CPL")" = "../_shared/OTHER.md" ]; }; }; then
  ok "SYMk: upstream's new symlink is not named as the client's; the client's repointed link is copied as a link"
else bad "SYMk: $NOTE / copy=$CPL"; fi

hdr "S5g - S5e with both obstacles removed before roll 3: the success note names the newest branch (the deletion) for route.ts, the older version separately, and never contradicts itself"
make_q_case; HEAD0="$(git -C "$CO" rev-parse HEAD)"; chmod 555 "$CO/cfg"
roll_skips "S5g roll 1" "$CO" "$HEAD0"
R1="$(git -C "$CO" for-each-ref --format='%(refname:short)' 'refs/heads/cc-rescue/*' | head -n 1)"
rm -f "$CO/src/app/route.ts"; : > "$CO/.git/index.lock"
roll_skips "S5g roll 2" "$CO" "$HEAD0"
rm -f "$CO/.git/index.lock"; chmod 755 "$CO/cfg"
OUT3="$(run_gate "$CO")"
if gate_proceeds "$OUT3" && ! printf '%s' "$OUT3" | grep -q 'no plain copy exists' \
   && ! printf '%s' "$OUT3" | grep -q 'no longer live in the checkout (where the client-edited version of each is saved is named): [^.]*src/app/route.ts' \
   && printf '%s' "$OUT3" | grep -q 'the older version: kept on git branch' && printf '%s' "$OUT3" | grep -q "src/app/route.ts (the older version: kept on git branch '$R1'" \
   && [ -z "$(named_branches_exist "$OUT3" "$CO")" ]; then
  ok "S5g roll 3: route.ts is a deleted path on the newest branch, its older version is named as older on $R1"
else bad "S5g roll 3: $(printf '%s' "$OUT3" | tr '\n' '|' | cut -c1-1600)"; fi

hdr "K5 - X7: a merge leftover lists ONLY the client's own paths, not upstream's merged files"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; printf 'u1\n' > "$SEED/up1.txt"; printf 'u2\n' > "$SEED/up2.txt"; printf 'v2\n' > "$SEED/main.txt"
git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m "upstream many files"; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1 || true
run_recover "$CO" >/dev/null 2>&1
NOTE="$(note_of "$CO")"; LIVE="${NOTE#*no longer live}"
if [ -n "$NOTE" ] && printf '%s' "$LIVE" | grep -q 'logo-config.json' && ! printf '%s' "$LIVE" | grep -Eq 'up1.txt|up2.txt|main.txt' \
   && [ ! -e "$CO"/.client-preserved/leftover-*/up1.txt ]; then
  ok "K5: only logo-config.json is named as the client's"; else bad "K5: upstream's files are named as the client's: $NOTE"; fi

hdr "K6 - X8: an unstaged client deletion has no copy and is live again: the note must not claim a copy"
make_stash_pop_conflict
rm "$CO/main.txt"; add_untracked "$CO"
run_recover "$CO" >/dev/null 2>&1
NOTE="$(note_of "$CO")"; LIVE="${NOTE#*no longer live}"; LIVE="${LIVE%%Paths the client had deleted*}"; DEL="${NOTE#*Paths the client had deleted}"
if ! ls "$CO"/.client-preserved/leftover-*/main.txt >/dev/null 2>&1 && [ -f "$CO/main.txt" ] && ! printf '%s' "$LIVE" | grep -q 'main.txt' \
   && printf '%s' "$DEL" | grep -q 'main.txt' && printf '%s' "$DEL" | grep -q 'no plain copy exists'; then
  ok "K6: main.txt is not listed as kept in the copies; it is listed as deleted (no copy) and is live again"
else bad "K6: wrong claim about main.txt: $NOTE"; fi

hdr "K7 - RA: the client RENAMED the file upstream deleted: refused with merge --abort, like main; no false note"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
git -C "$CO" mv logo-config.json brand-config.json; printf 'line3-client\n' >> "$CO/brand-config.json"; git -C "$CO" commit --quiet -am "client rename"
git -C "$SEED" rm -q logo-config.json; git -C "$SEED" commit --quiet -m "upstream deletes logo-config.json"; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin
if git -C "$CO" merge --no-edit origin/main >/dev/null 2>&1; then bad "K7-teeth: no conflict, the scenario is not real"
else git -C "$CO" ls-files -u | grep -q 'brand-config.json' && ok "K7-teeth: git stops with the conflict recorded at the client's NEW path" || bad "K7-teeth: unexpected conflict shape"; git -C "$CO" merge --abort; fi
HEAD0="$(git -C "$CO" rev-parse HEAD)"
if ! ( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_merge_keep_client_edits "$CO" origin/main 2 ) >/dev/null 2>&1 \
   && [ "$(git -C "$CO" rev-parse HEAD)" = "$HEAD0" ] && [ ! -e "$CO/.git/MERGE_HEAD" ] && grep -q 'line3-client' "$CO/brand-config.json" && no_note "$CO"; then
  ok "K7: refused; brand-config.json untouched; no operator note; nothing in .client-preserved"
else bad "K7: rename/delete was accepted or left a note/copy"; fi

hdr "K8 - RD: non-ASCII path, client modified / upstream deleted: copy made under the real name, no quoted junk file"
new_case; CO="$ROOT/co"; printf 'x\n' > "$SEED/café.json"; git -C "$SEED" add -A; git -C "$SEED" commit --quiet -m cafe; git -C "$SEED" push --quiet origin main
git clone --quiet "$ORIGIN" "$CO"; printf 'CLIENT\n' > "$CO/café.json"; git -C "$CO" commit --quiet -am "client cafe"
git -C "$SEED" rm -q café.json; git -C "$SEED" commit --quiet -m "rm cafe"; git -C "$SEED" push --quiet origin main; git -C "$CO" fetch --quiet origin
if ( LOG_FILE="$ROOT/run.log"; source "$FRAG"; cc_merge_keep_client_edits "$CO" origin/main 2 ) >/dev/null 2>&1 \
   && grep -q CLIENT "$CO"/.client-preserved/café.json.* 2>/dev/null && [ -z "$(find "$CO/.client-preserved" -name '"*' 2>/dev/null)" ] \
   && [ ! -e "$CO/café.json" ] && note_of "$CO" | grep -q 'café.json'; then
  ok "K8: copy kept as .client-preserved/café.json.<stamp>, no junk file, upstream deletion taken, note names the file"
else bad "K8: non-ASCII modify/delete mishandled: $(cd "$CO" && find .client-preserved -type f 2>/dev/null | tr '\n' ' ')"; fi

hdr "K9 - RD: a leftover touching a non-ASCII path gets a plain copy under its real name"
make_stash_pop_conflict
printf 'x\n' > "$CO/café-notes.txt"; git -C "$CO" add café-notes.txt
run_recover "$CO" >/dev/null 2>&1
if [ -f "$(ls -d "$CO"/.client-preserved/leftover-* | head -1)/café-notes.txt" ] && note_of "$CO" | grep -q 'café-notes.txt' \
   && [ -z "$(find "$CO/.client-preserved" -name '"*' 2>/dev/null)" ]; then
  ok "K9: café-notes.txt copied under its real name and named in the note"; else bad "K9: non-ASCII leftover path lost: $(note_of "$CO" | cut -c1-300)"; fi

hdr "K10 - A5: a rebase leftover says plainly the box is left on origin/main and the client's commits stay on their branch, not live"
new_case; CO="$ROOT/co"; git clone --quiet "$ORIGIN" "$CO"
printf 'logo=CLIENT\nother=keep\n' > "$CO/logo-config.json"; git -C "$CO" commit --quiet -am "client logo"
printf 'logo=UPSTREAM\nother=keep\n' > "$SEED/logo-config.json"; git -C "$SEED" commit --quiet -am up; git -C "$SEED" push --quiet origin main
git -C "$CO" fetch --quiet origin; git -C "$CO" rebase origin/main >/dev/null 2>&1 || true
if [ -d "$CO/.git/rebase-merge" ] || [ -d "$CO/.git/rebase-apply" ]; then
  run_recover "$CO" >/dev/null 2>&1
  NOTE="$(note_of "$CO")"
  if printf '%s' "$NOTE" | grep -q 'origin/main' && printf '%s' "$NOTE" | grep -q "branch 'main'" && printf '%s' "$NOTE" | grep -q 'NOT live'; then
    ok "K10: the note names origin/main, the client's branch 'main', and says the commits are NOT live"
  else bad "K10: rebase note is not plain: $NOTE"; fi
else bad "K10: could not stop a rebase"; fi

hdr "C - static: no destructive git command in the new functions; update-only runs the recovery first"
BODY="$(for f in cc_leftover_note_add cc_preserve_dir_ignore cc_leftover_return_to cc_recover_interrupted_state cc_merge_keep_client_edits; do extract_func "$f" "$INSTALLER"; done | sed 's/#.*$//')"
if [ -n "$BODY" ] && ! printf '%s\n' "$BODY" | grep -Eq 'reset[[:space:]]+--hard|checkout[[:space:]]+(-f|--force)|clean[[:space:]]+-|stash[[:space:]]+(drop|pop|clear)|branch[[:space:]]+-D|rm[[:space:]]+-rf'; then
  ok "C1: no reset --hard / checkout -f / clean / stash drop|pop|clear / branch -D / rm -rf"
else bad "C1: new functions missing or contain a destructive command"; fi
POS_REC="$(grep -n 'cc_recover_interrupted_state "\$DASHBOARD_DIR"' "$INSTALLER" | head -1 | cut -d: -f1)"
POS_PIN="$(grep -n '^  cc_resolve_pinned_target' "$INSTALLER" | head -1 | cut -d: -f1)"
if [ -n "$POS_REC" ] && [ -n "$POS_PIN" ] && [ "$POS_REC" -lt "$POS_PIN" ]; then
  ok "C2: the --update-only phase calls the recovery before the pin is resolved"; else bad "C2: recovery not wired into the update path"; fi

printf '\n%s passed, %s failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
