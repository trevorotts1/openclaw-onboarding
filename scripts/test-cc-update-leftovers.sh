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

SANDBOX="$(mktemp -d)"
trap 'rm -rf "${SANDBOX:?}"' EXIT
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
          cc_leftover_fmt cc_leftover_return_to cc_recover_interrupted_state cc_merge_keep_client_edits cc_git_sync_to_default_branch; do
  body="$(extract_func "$fn" "$INSTALLER")"
  if [ -z "$body" ]; then
    # On the old main the new functions do not exist: stub them so the tests run and FAIL for the right reason.
    case "$fn" in
      cc_leftover_note_add|cc_leftover_fmt|cc_preserve_dir_ignore|cc_leftover_return_to|cc_recover_interrupted_state|cc_merge_keep_client_edits)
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

hdr "H2 - A2: a 'git rm --cached' file still on disk makes the return checkout refuse: box is NOT left on the rescue branch, note written"
make_stash_pop_conflict
git -C "$CO" rm -q --cached main.txt
add_untracked "$CO"
run_recover "$CO" >/dev/null 2>&1; RC=$?
if [ "$RC" -ne 0 ] && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] && [ -f "$CO/main.txt" ] && untracked_intact "$CO" \
   && [ -s "$CO/.git/onboarding-cc-leftover-note.txt" ] && grep -q 'could not be cleared safely' "$CO/.git/onboarding-cc-leftover-note.txt" \
   && [ -n "$(git -C "$CO" for-each-ref 'refs/heads/cc-rescue/*')" ] && grep -q 'CLIENT-EDIT' "$CO"/.client-preserved/leftover-*/logo-config.json; then
  ok "H2: back on main, nothing lost, edits on the rescue branch and in copies, failure note written"
else bad "H2: box left on '$(git -C "$CO" symbolic-ref --short HEAD 2>/dev/null)' rc=$RC"; fi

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
    ok "J2: a leftover merge makes the probe return 1 (a convergence trigger, so the recheck cannot exit before the gate)"
  else bad "J2: leftover not counted as work: $OUT"; fi
  GOUT="$(run_gate "$CO")"
  [ ! -e "$CO/.git/MERGE_HEAD" ] && gate_proceeds "$GOUT" && ok "J3: the refresh gate then clears it and proceeds in the same roll" || bad "J3: gate did not recover"
  OUT="$(run_probe "$CO")"; printf '%s' "$OUT" | grep -q 'unfinished earlier git operation' && bad "J4: still reported as a leftover" || ok "J4: probe no longer reports a leftover once recovered"
fi

# ── K. QC round 3 non-blocking findings (A2, X1, X2, X3, X7, X8, RA, RD, A5) - each was a regression against main ──
note_of() { cat "$1/.git/onboarding-cc-leftover-note.txt" 2>/dev/null; }
conflict_markers_live() { grep -q 'CLIENT-EDIT' "$1/logo-config.json" 2>/dev/null; }

hdr "K1 - A2/X1: recovery returned 1 (return checkout refused) -> the gate SKIPS; no fast-forward, no deploy path, markers stay"
make_stash_pop_conflict
printf 'v1 CLIENT\n' > "$CO/main.txt"; git -C "$CO" rm -q --cached main.txt; add_untracked "$CO"
printf 'other upstream file\n' > "$SEED/other.txt"; git -C "$SEED" add other.txt; git -C "$SEED" commit --quiet -m "upstream other file"; git -C "$SEED" push --quiet origin main
HEAD0="$(git -C "$CO" rev-parse HEAD)"
OUT="$(run_gate "$CO")"
if ! gate_proceeds "$OUT" && printf '%s' "$OUT" | grep -q 'refresh SKIPPED' && [ "$(git -C "$CO" rev-parse HEAD)" = "$HEAD0" ] \
   && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] && conflict_markers_live "$CO" && untracked_intact "$CO"; then
  ok "K1: gate took the SKIP branch; HEAD unchanged; the client's edit is still live; untracked intact"
else bad "K1: gate did not skip after a failed recovery: $(printf '%s' "$OUT" | tail -3 | tr '\n' '|')"; fi
printf '%s' "$OUT" | grep -q 'NOTE FOR OPERATOR' && ok "K1b: the operator line is printed" || bad "K1b: no operator line"

hdr "K2 - X3: the rescue commit fails (prepare-commit-msg hook; --no-verify does not skip it): the gate SKIPS, nothing deployed"
make_stash_pop_conflict
printf '#!/bin/sh\nexit 1\n' > "$CO/.git/hooks/prepare-commit-msg"; chmod +x "$CO/.git/hooks/prepare-commit-msg"; add_untracked "$CO"
printf 'other upstream file\n' > "$SEED/other.txt"; git -C "$SEED" add other.txt; git -C "$SEED" commit --quiet -m "upstream other file"; git -C "$SEED" push --quiet origin main
HEAD0="$(git -C "$CO" rev-parse HEAD)"
OUT="$(run_gate "$CO")"
if ! gate_proceeds "$OUT" && printf '%s' "$OUT" | grep -q 'refresh SKIPPED' && [ "$(git -C "$CO" rev-parse HEAD)" = "$HEAD0" ] \
   && conflict_markers_live "$CO" && untracked_intact "$CO"; then
  ok "K2: failed rescue commit -> gate SKIPS, markers stay, nothing moved"
else bad "K2: gate went on after a failed rescue commit: $(printf '%s' "$OUT" | tail -3 | tr '\n' '|')"; fi

hdr "K3 - the failure note says what really happened when the return to the original ref ALSO failed"
make_stash_pop_conflict
printf '#!/bin/sh\ntouch "$(git rev-parse --absolute-git-dir)/HEAD.lock"\nexit 1\n' > "$CO/.git/hooks/prepare-commit-msg"; chmod +x "$CO/.git/hooks/prepare-commit-msg"
run_recover "$CO" >/dev/null 2>&1; RC=$?
NOTE="$(note_of "$CO")"
if [ "$RC" -ne 0 ] && printf '%s' "$NOTE" | grep -q 'could NOT be moved back' && ! printf '%s' "$NOTE" | grep -q 'put back on' \
   && git -C "$CO" symbolic-ref --short HEAD | grep -q '^cc-rescue/'; then
  ok "K3: note says the checkout could NOT be moved back (and does not claim 'put back on'); the box really is still on the rescue branch"
else bad "K3: note is untrue about the return: rc=$RC branch=$(git -C "$CO" symbolic-ref --short HEAD 2>/dev/null) note=$NOTE"; fi
rm -f "$CO/.git/HEAD.lock"

hdr "K4 - X2: the client untracked a file that is now ignored; the return must never overwrite it, and the note must not claim untracked files were untouched"
make_stash_pop_conflict
printf 'SECRET-CLIENT-VALUE\n' > "$CO/main.txt"; cp -p "$CO/main.txt" "$ROOT/main.client"
git -C "$CO" rm -q --cached main.txt; printf 'main.txt\n' >> "$CO/.git/info/exclude"; add_untracked "$CO"
OUT="$(run_gate "$CO")"
NOTE="$(note_of "$CO")"; [ -n "$NOTE" ] || NOTE="$(printf '%s' "$OUT" | grep 'NOTE FOR OPERATOR')"
if cmp -s "$ROOT/main.client" "$CO/main.txt" && ! printf '%s' "$NOTE" | grep -q 'Untracked files were not touched' \
   && [ "$(git -C "$CO" symbolic-ref --short HEAD)" = main ] && untracked_intact "$CO" && ! gate_proceeds "$OUT" \
   && cmp -s "$ROOT/main.client" "$CO"/.client-preserved/leftover-*/main.txt; then
  ok "K4: the ignored file is byte-identical on disk and in the copy; no false 'untouched' claim; the gate stopped safely"
else bad "K4: ignored file overwritten or false claim ($(head -c 60 "$CO/main.txt" | tr '\n' '|'))"; fi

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
