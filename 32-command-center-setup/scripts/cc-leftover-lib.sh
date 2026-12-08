#!/usr/bin/env bash
# cc-leftover-lib.sh (FLEETFIX ONB-CCLEFTOVERS) - shared by run-full-install.sh and update-skills.sh.
# Sourced, never executed. Needs: LOG_FILE and a log "<LEVEL>" "<message>" function in the caller.
# Never reset --hard / checkout -f / clean / stash drop. Untracked client files are never touched.

cc_leftover_note_add() {
  local dir="$1" line="$2" gd
  gd="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  printf '%s\n' "$line" >>"$gd/onboarding-cc-leftover-note.txt" 2>/dev/null || true
  log "WARN" "phase=6: $line"
}

# Keep the preserved-copy folder out of `git status` without touching tracked files.
cc_preserve_dir_ignore() {
  local dir="$1" ex
  # --git-path resolves the file git really reads (a linked worktree uses the common dir, not its own git dir)
  ex="$(git -C "$dir" rev-parse --git-path info/exclude 2>/dev/null)" || return 0
  case "$ex" in /*) ;; *) ex="$dir/$ex" ;; esac
  mkdir -p "$(dirname "$ex")" 2>/dev/null || true
  grep -qxF '/.client-preserved/' "$ex" 2>/dev/null || printf '/.client-preserved/\n' >>"$ex" 2>/dev/null || true
}

# cc_leftover_fmt <name>... - the first 12 names, comma separated, then "and N more" ("none" for no names).
cc_leftover_fmt() {
  local n=$# i=0 out="" a
  [[ $n -gt 0 ]] || { printf 'none'; return 0; }
  for a in "$@"; do
    i=$((i+1)); [[ $i -le 12 ]] || break
    a="${a//$'\n'/ }"
    out="${out:+$out, }$a"
  done
  if [[ $n -gt 12 ]]; then out="$out, and $((n-12)) more"; fi
  printf '%s' "$out"
}

# cc_recover_interrupted_state <repo_dir> - returns 0 when there was nothing to do
# or the checkout was cleaned with every edit preserved; 1 when it could not be
# made clean. DESIGN (operator decision, QC round 4): the live checkout's git state
# (index, HEAD, MERGE_HEAD, every ref except the new rescue refs) is NOT changed until the
# rescue is SAFELY recorded:
#   1. the rescue commit is built with a TEMPORARY index (a copy of the real one in the git dir),
#      write-tree + commit-tree (no hooks, no signing) + update-ref refs/heads/cc-rescue/<stamp>;
#      plain copies go to .client-preserved/leftover-<stamp>/.
#   2. only after that does the checkout get cleaned (working tree returned to HEAD for the tracked
#      paths, then the real index is replaced, then merge/rebase/cherry-pick/revert --quit).
#   3. any failure leaves <git-dir>/onboarding-cc-leftover-unresolved. A failure BEFORE the rescue is
#      recorded leaves the checkout exactly as found (and deletes only what this run created). A failure
#      AFTER it leaves the unfinished operation in place, so the next roll sees it again. The marker is
#      what update-skills.sh (refresh gate, _cc_currency_probe, content-recheck fast path) and the
#      installer read as "leftover present: do not refresh, do not fast-forward, do not deploy"; a later
#      successful recovery clears it. The caller must SKIP the update on return 1.
# Every path is read NUL-separated (-z), so non-ASCII names are never quoted or lost.
cc_recover_interrupted_state() {
  local dir="$1" gd marker stamp state="" f ent p unmerged_n=0 orig_sha rescue="" sfx=0 keep cm
  local mh="" wt_blob mh_blob rebase_name="" why="" rb_note="" gone_note="" prior="" tmpidx="" tree_new="" tree_head=""
  local prior_note="" resc_note="" still_note="" keep_made=0 pres_made=0 rescue_made=0 head_branch_made="" recorded=0 left_now="" ch
  local -a UNM=() TOUCH=() KEPT=() NOCOPY=() GONE=() LIVE=()
  gd="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  marker="$gd/onboarding-cc-leftover-unresolved"
  [[ -e "$gd/MERGE_HEAD" ]] && state="$state merge"
  if [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]]; then
    state="$state rebase"
    for f in "$gd/rebase-merge/head-name" "$gd/rebase-apply/head-name"; do
      [[ -f "$f" ]] && { rebase_name="$(head -n 1 "$f" 2>/dev/null || true)"; break; }
    done
    rebase_name="${rebase_name#refs/heads/}"
  fi
  [[ -e "$gd/CHERRY_PICK_HEAD" ]] && state="$state cherry-pick"
  [[ -e "$gd/REVERT_HEAD" ]] && state="$state revert"
  unmerged_n="$(git -C "$dir" ls-files -u 2>/dev/null | wc -l | tr -d '[:space:]')"
  [[ "${unmerged_n:-0}" -gt 0 ]] && state="$state unmerged-index"
  state="${state# }"
  if [[ -e "$marker" ]]; then
    prior="$(sed -n 's/^rescue=//p' "$marker" 2>/dev/null | head -n 1)"
    if [[ -n "$prior" ]] && ! git -C "$dir" rev-parse -q --verify "refs/heads/$prior" >/dev/null 2>&1; then prior=""; fi
  fi
  if [[ -z "$state" ]]; then
    # Nothing unfinished is left in git. A marker from an earlier failed attempt is stale now (the
    # operation was finished or abandoned by hand).
    if [[ -e "$marker" ]]; then
      rm -f -- "$marker" 2>/dev/null || return 1
      prior_note=""; [[ -z "$prior" ]] || prior_note=" The client edits from that attempt are on git branch '$prior' (git show $prior)."
      cc_leftover_note_add "$dir" "Command Center checkout had a marker from an earlier failed recovery of an unfinished git operation; that operation is gone now, so the marker was cleared.$prior_note"
    fi
    return 0
  fi

  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  keep="$dir/.client-preserved/leftover-$stamp"
  orig_sha="$(git -C "$dir" rev-parse --verify --quiet HEAD 2>/dev/null || true)"
  tmpidx="$gd/onboarding-cc-leftover-index.$$"

  # One pass; every failure sets $why and breaks. Nothing here changes the live git state until $recorded=1.
  for f in once; do
    [[ -n "$orig_sha" ]] || { why="the checkout has no HEAD commit"; break; }
    [[ ! -e "$gd/index.lock" ]] || { why="git's index is locked ($gd/index.lock)"; break; }
    [[ -f "$gd/index" ]] || { why="the checkout has no index file"; break; }

    # 1. Which paths are the CLIENT's own (conflicted, staged or edited)? Copy each one (a plain copy
    #    cannot lose anything). In a merge leftover the files that upstream's side merged in cleanly
    #    (same content as MERGE_HEAD) are upstream's, not the client's.
    mh=""; [[ -e "$gd/MERGE_HEAD" ]] && mh="$(git -C "$dir" rev-parse -q --verify MERGE_HEAD 2>/dev/null || true)"
    while IFS= read -r -d '' ent; do
      p="${ent#*$'\t'}"
      [[ ${#UNM[@]} -gt 0 && "${UNM[${#UNM[@]}-1]}" == "$p" ]] && continue
      UNM[${#UNM[@]}]="$p"
    done < <(git -C "$dir" ls-files -u -z 2>/dev/null)
    for p in ${UNM[@]+"${UNM[@]}"}; do
      [[ "$p" == .client-preserved/* ]] || TOUCH[${#TOUCH[@]}]="$p"
    done
    while IFS= read -r -d '' p; do
      [[ "$p" == .client-preserved/* ]] && continue
      ch=0; for ent in ${UNM[@]+"${UNM[@]}"}; do [[ "$ent" == "$p" ]] && { ch=1; break; }; done
      [[ $ch -eq 1 ]] && continue
      if [[ -n "$mh" ]]; then
        mh_blob="$(git -C "$dir" rev-parse -q --verify "$mh:$p" 2>/dev/null || true)"
        wt_blob=""
        if [[ -e "$dir/$p" || -L "$dir/$p" ]]; then wt_blob="$(git -C "$dir" hash-object -- "$p" 2>/dev/null || true)"; fi
        [[ "$wt_blob" == "$mh_blob" ]] && continue
      fi
      TOUCH[${#TOUCH[@]}]="$p"
    done < <(git -C "$dir" diff -z --name-only --no-renames HEAD 2>/dev/null)
    [[ -d "$dir/.client-preserved" ]] || pres_made=1
    [[ -d "$keep" ]] || keep_made=1
    mkdir -p "$keep" 2>>"$LOG_FILE" || { why="could not create $keep"; break; }
    for p in ${TOUCH[@]+"${TOUCH[@]}"}; do
      if [[ -f "$dir/$p" || -L "$dir/$p" ]]; then
        if mkdir -p "$keep/$(dirname "$p")" && cp -p "$dir/$p" "$keep/$p" 2>>"$LOG_FILE"; then
          KEPT[${#KEPT[@]}]="$p"
        else
          NOCOPY[${#NOCOPY[@]}]="$p"
        fi
      elif [[ ! -e "$dir/$p" ]]; then
        GONE[${#GONE[@]}]="$p"
      fi
    done

    # 2. Record the rescue WITHOUT touching the real index, HEAD or any other ref.
    if [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]]; then
      git -C "$dir" update-ref "refs/heads/cc-rescue-head/$stamp" "$orig_sha" "" >>"$LOG_FILE" 2>&1 \
        || { why="could not record the interrupted rebase's position as 'cc-rescue-head/$stamp'"; break; }
      head_branch_made="cc-rescue-head/$stamp"
      rb_note=" An interrupted rebase was stopped, not finished: the checkout is detached and the update leaves it on origin/main, so the client's own commits (still on git branch '${rebase_name:-the branch that was being rebased}', and on 'cc-rescue-head/$stamp') are NOT live in this checkout."
    fi
    cp -p "$gd/index" "$tmpidx" 2>>"$LOG_FILE" || { why="could not copy git's index to a temporary file"; break; }
    # Tracked and conflicted paths only (add -u; an unmerged path takes the working-tree file as it is).
    # Untracked files (.npmrc, notes, DB safety copies) are never committed here.
    GIT_INDEX_FILE="$tmpidx" git -C "$dir" add -u -- . ':(exclude).client-preserved' >>"$LOG_FILE" 2>&1 \
      || { why="staging the client's edits in a temporary index failed"; break; }
    tree_new="$(GIT_INDEX_FILE="$tmpidx" git -C "$dir" write-tree 2>>"$LOG_FILE")" \
      || { why="writing the rescue tree failed"; break; }
    tree_head="$(git -C "$dir" rev-parse --verify --quiet "$orig_sha^{tree}" 2>/dev/null)" \
      || { why="could not read the HEAD tree"; break; }
    if [[ "$tree_new" != "$tree_head" ]]; then
      rescue="cc-rescue/$stamp"
      while git -C "$dir" show-ref --verify --quiet "refs/heads/$rescue"; do
        sfx=$((sfx+1)); rescue="cc-rescue/$stamp-$sfx"
      done
      # no hooks (commit-tree runs none) and no signing: a client's gpg config must not fail the rescue commit
      cm="$(git -C "$dir" -c commit.gpgsign=false -c user.name="Command Center Updater" -c user.email="updater@localhost" \
              commit-tree "$tree_new" -p "$orig_sha" -m "onboarding-updater rescue $stamp: client edits left by an interrupted update ($state)" 2>>"$LOG_FILE")" \
        || { why="creating the rescue commit failed"; rescue=""; break; }
      git -C "$dir" update-ref "refs/heads/$rescue" "$cm" "" >>"$LOG_FILE" 2>&1 \
        || { why="creating the rescue branch '$rescue' failed"; rescue=""; break; }
      rescue_made=1
      [[ "$(git -C "$dir" rev-parse -q --verify "refs/heads/$rescue^{tree}" 2>/dev/null)" == "$tree_new" ]] \
        || { why="the rescue branch '$rescue' did not read back with the client's tree"; break; }
    fi
    recorded=1
    cc_preserve_dir_ignore "$dir"

    # 3. Only now clean the checkout: working tree back to HEAD for the tracked paths, then the real index.
    if ! cc_leftover_return_to "$dir" "$tree_new" "$orig_sha"; then
      why="${CC_LEFTOVER_WHY:-returning the checkout to a clean state failed}"; break
    fi
    git -C "$dir" merge --quit >>"$LOG_FILE" 2>&1 || true
    git -C "$dir" cherry-pick --quit >>"$LOG_FILE" 2>&1 || true
    git -C "$dir" revert --quit >>"$LOG_FILE" 2>&1 || true
    git -C "$dir" rebase --quit >>"$LOG_FILE" 2>&1 || true
    if [[ -e "$gd/MERGE_HEAD" || -d "$gd/rebase-merge" || -d "$gd/rebase-apply" || -e "$gd/CHERRY_PICK_HEAD" || -e "$gd/REVERT_HEAD" ]]; then
      why="the unfinished git operation could not be stopped"; break
    fi
  done
  rm -f -- "$tmpidx" 2>/dev/null || true

  if [[ -n "$why" ]]; then
    # The unfinished operation that STILL exists right now (never claimed otherwise).
    [[ -e "$gd/MERGE_HEAD" ]] && left_now="$left_now merge"
    [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]] && left_now="$left_now rebase"
    [[ -e "$gd/CHERRY_PICK_HEAD" ]] && left_now="$left_now cherry-pick"
    [[ -e "$gd/REVERT_HEAD" ]] && left_now="$left_now revert"
    [[ -n "$(git -C "$dir" ls-files -u 2>/dev/null | head -n 1)" ]] && left_now="$left_now unmerged-index"
    left_now="${left_now# }"
    if [[ $recorded -eq 0 ]]; then
      # Before the rescue was recorded: leave the checkout exactly as found; delete only what THIS run created.
      if [[ -n "$head_branch_made" ]]; then git -C "$dir" update-ref -d "refs/heads/$head_branch_made" >>"$LOG_FILE" 2>&1 || true; fi
      if [[ $rescue_made -eq 1 && -n "$rescue" ]]; then git -C "$dir" update-ref -d "refs/heads/$rescue" >>"$LOG_FILE" 2>&1 || true; fi
      if [[ $keep_made -eq 1 ]]; then
        for p in ${KEPT[@]+"${KEPT[@]}"}; do rm -f -- "${keep:?}/${p:?}" 2>/dev/null || true; done
        find "${keep:?}" -depth -type d -empty -delete 2>/dev/null || true
      fi
      if [[ $pres_made -eq 1 ]]; then rmdir "$dir/.client-preserved" 2>/dev/null || true; fi
      printf 'checkout=unchanged\nrescue=\nstate=%s\nwhy=%s\nstamp=%s\n' "$state" "$why" "$stamp" >"$marker" 2>/dev/null || true
      cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely: $why. The checkout was left exactly as found (${left_now:-no unfinished git operation} still in place) and nothing was changed, reset or dropped; the client files are all still in place. No rescue branch exists. The update was skipped, and it stays skipped until a later recovery succeeds.$rb_note"
    else
      [[ $rescue_made -eq 1 ]] || rescue=""
      printf 'checkout=changed\nrescue=%s\nstate=%s\nwhy=%s\nstamp=%s\n' "$rescue" "$state" "$why" "$stamp" >"$marker" 2>/dev/null || true
      resc_note=""; [[ -z "$rescue" ]] || resc_note=" on git branch '$rescue' (git show $rescue) and"
      still_note=""; [[ -z "$left_now" ]] || still_note="Still unfinished: $left_now. "
      cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely: $why. The client edits are saved$resc_note as copies in $keep. The checkout may be partly cleaned (tracked files are returned to the committed version only after their edits were saved). ${still_note}The update was skipped, and it stays skipped until a later recovery succeeds. Nothing was dropped.$rb_note"
    fi
    return 1
  fi

  # Success: the rescue is recorded, the checkout is clean, the unfinished operation is gone.
  rm -f -- "$marker" 2>/dev/null || true
  for p in ${KEPT[@]+"${KEPT[@]}"}; do
    for ch in ${CC_LEFTOVER_CHANGED[@]+"${CC_LEFTOVER_CHANGED[@]}"}; do
      if [[ "$ch" == "$p" ]]; then LIVE[${#LIVE[@]}]="$p"; break; fi
    done
  done
  if [[ -z "$rescue" ]]; then
    prior_note=""; [[ -z "$prior" ]] || prior_note=" An earlier failed attempt saved the client edits on git branch '$prior' (git show $prior)."
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier git operation ($state). It held no tracked client edits; it was cleared and the update continued. Untracked files were not touched. Copies of the touched files: $keep.$rb_note$prior_note"
    return 0
  fi
  if [[ ${#GONE[@]} -gt 0 ]]; then
    gone_note=" Paths the client had deleted or that had no file on disk (no plain copy exists; the record is only on '$rescue'; where the checkout tracks the file it is live again): $(cc_leftover_fmt "${GONE[@]}")."
  fi
  if [[ ${#NOCOPY[@]} -gt 0 ]]; then
    gone_note="$gone_note A plain copy could not be made of: $(cc_leftover_fmt "${NOCOPY[@]}") (they are on '$rescue')."
  fi
  prior_note=""; [[ -z "$prior" ]] || prior_note=" An earlier failed attempt also saved edits on git branch '$prior'."
  cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state). The client's edits were kept on git branch '$rescue' (git show $rescue) and as copies in $keep; the checkout was cleaned and the update continued. Files that are no longer live in the checkout (their client-edited versions are on '$rescue' and as plain copies in $keep): $(cc_leftover_fmt ${LIVE[@]+"${LIVE[@]}"}).$gone_note Untracked files were not touched. Nothing was dropped.$rb_note$prior_note"
  return 0
}

# cc_leftover_return_to <dir> <rescue_tree> <head_sha> - AFTER the rescue is recorded: return the tracked
# files to the committed version and replace the real index. HEAD is never moved. Returns 0 or 1 (reason in
# CC_LEFTOVER_WHY); the paths it really changed are in CC_LEFTOVER_CHANGED.
#   - a path the rescue tree has and HEAD lacks (staged new file): removed from disk (it is saved on the rescue branch)
#   - a path both have but that differs: HEAD's version is written (the edited version is saved)
#   - a path HEAD has and the rescue tree lacks: restored only if nothing is on disk there. If a file IS on
#     disk it is the client's untracked/ignored file ("git rm --cached"): never overwritten, and it stays
#     out of the index (it stays untracked).
# The new index is built next to the real one and moved into place in one rename. Never reset --hard / clean.
cc_leftover_return_to() {
  local dir="$1" tree="$2" head="$3" gd st p parent idx2 lst drop n_restore=0 n_drop=0 f
  CC_LEFTOVER_WHY=""; CC_LEFTOVER_CHANGED=()
  gd="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)" || { CC_LEFTOVER_WHY="could not find the git directory"; return 1; }
  idx2="$gd/onboarding-cc-leftover-index2.$$"; lst="$gd/onboarding-cc-leftover-restore.$$"; drop="$gd/onboarding-cc-leftover-drop.$$"
  for f in once; do
    { : >"$lst" && : >"$drop"; } 2>/dev/null || { CC_LEFTOVER_WHY="could not write temporary files in $gd"; break; }
    [[ ! -e "$gd/index.lock" ]] || { CC_LEFTOVER_WHY="git's index is locked ($gd/index.lock)"; break; }
    while IFS= read -r -d '' st && IFS= read -r -d '' p; do
      case "$st" in
        A)
          if [[ -e "$dir/$p" || -L "$dir/$p" ]]; then
            rm -f -- "$dir/$p" 2>>"$LOG_FILE" || { CC_LEFTOVER_WHY="could not remove '$p' from the working tree"; break; }
            CC_LEFTOVER_CHANGED[${#CC_LEFTOVER_CHANGED[@]}]="$p"
            parent="$(dirname "$dir/$p")"
            while [[ "$parent" != "$dir" && "$parent" == "$dir"/* ]] && rmdir "$parent" 2>/dev/null; do parent="$(dirname "$parent")"; done
          fi ;;
        D)
          if [[ -e "$dir/$p" || -L "$dir/$p" ]]; then
            printf '%s\0' "$p" >>"$drop"; n_drop=$((n_drop+1))
          else
            printf '%s\0' "$p" >>"$lst"; n_restore=$((n_restore+1)); CC_LEFTOVER_CHANGED[${#CC_LEFTOVER_CHANGED[@]}]="$p"
          fi ;;
        *)
          printf '%s\0' "$p" >>"$lst"; n_restore=$((n_restore+1)); CC_LEFTOVER_CHANGED[${#CC_LEFTOVER_CHANGED[@]}]="$p" ;;
      esac
    done < <(git -C "$dir" diff-tree -r -z --name-status --no-renames "$head" "$tree" 2>/dev/null)
    [[ -z "$CC_LEFTOVER_WHY" ]] || break
    # the new index: HEAD's, minus the paths the client keeps untracked
    GIT_INDEX_FILE="$idx2" git -C "$dir" read-tree "$head" >>"$LOG_FILE" 2>&1 \
      || { CC_LEFTOVER_WHY="could not build the replacement index"; break; }
    if [[ $n_restore -gt 0 ]]; then
      GIT_INDEX_FILE="$idx2" git -C "$dir" checkout-index -f -q -z --stdin <"$lst" >>"$LOG_FILE" 2>&1 \
        || { CC_LEFTOVER_WHY="could not write the committed version of the edited files back"; break; }
    fi
    if [[ $n_drop -gt 0 ]]; then
      GIT_INDEX_FILE="$idx2" git -C "$dir" update-index -z --force-remove --stdin <"$drop" >>"$LOG_FILE" 2>&1 \
        || { CC_LEFTOVER_WHY="could not keep the client's untracked files out of the index"; break; }
    fi
    GIT_INDEX_FILE="$idx2" git -C "$dir" update-index -q --refresh >>"$LOG_FILE" 2>&1 || true
    GIT_INDEX_FILE="$idx2" git -C "$dir" diff --quiet >>"$LOG_FILE" 2>&1 \
      || { CC_LEFTOVER_WHY="the working tree still differs from the committed version after the clean-up"; break; }
    if [[ -e "$gd/index.lock" ]] || ! mv -f "$idx2" "$gd/index" 2>>"$LOG_FILE"; then
      CC_LEFTOVER_WHY="could not put the clean index in place"; break
    fi
  done
  rm -f -- "$lst" "$drop" "$idx2" 2>/dev/null || true
  [[ -z "$CC_LEFTOVER_WHY" ]]
}

# cc_merge_keep_client_edits <repo_dir> <ref> <client_stage> — merge <ref>; when the ONLY
# conflicts are files the CLIENT edited and the other side deleted, keep the client's copy under
# .client-preserved/, take the deletion and finish the merge. <client_stage> says which index
# stage holds the client's side of the merge:
#   2 = the client is HEAD (merging the pin / origin/main into the client's checkout): the only
#       accepted shape is stages 1+2 (client modified, upstream deleted).
#   3 = the client is <ref> (detached-HEAD merge of the client's local main): the only accepted
#       shape is stages 1+3 (HEAD deleted, the client's main modified).
# Any other conflict, including the reverse cases (the client DELETED a file the other side
# changed), gets merge --abort and return 1: nothing is removed and nothing is claimed.
cc_merge_keep_client_edits() {
  local dir="$1" ref="$2" cstage="${3:-2}" want stamp f keep ent meta p st i n b up in_base
  local -a PP=() SS=()
  case "$cstage" in 2|3) ;; *) return 1 ;; esac
  want="1$cstage"
  if git -C "$dir" -c user.name="Command Center Updater" -c user.email="updater@localhost" \
       merge --no-edit "$ref" >>"$LOG_FILE" 2>&1; then
    return 0
  fi
  # Unmerged entries, NUL separated: a quoted non-ASCII name would never match a real path.
  while IFS= read -r -d '' ent; do
    meta="${ent%%$'\t'*}"; p="${ent#*$'\t'}"; st="${meta##* }"
    n=${#PP[@]}
    if [[ $n -gt 0 && "${PP[$((n-1))]}" == "$p" ]]; then SS[$((n-1))]="${SS[$((n-1))]}$st"
    else PP[$n]="$p"; SS[$n]="$st"; fi
  done < <(git -C "$dir" ls-files -u -z 2>/dev/null)
  n=${#PP[@]}
  if [[ $n -eq 0 ]]; then git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; fi
  # The other side (the one that deleted the file) is <ref> when the client is HEAD, and HEAD when the client is <ref>.
  if [[ "$cstage" == 2 ]]; then up="$ref"; else up="HEAD"; fi
  for ((i=0; i<n; i++)); do
    p="${PP[$i]}"
    [[ "${SS[$i]}" == "$want" ]] || { git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    # A real modify/delete: the path must exist in the merge base AND be absent on the deleting side.
    # A rename/delete shows stages 1+2 at the client's NEW path, which the base never had: refuse it.
    in_base=0
    while IFS= read -r b; do
      [[ -n "$b" ]] || continue
      git -C "$dir" cat-file -e "$b:$p" 2>/dev/null && { in_base=1; break; }
    done < <(git -C "$dir" merge-base --all HEAD "$ref" 2>/dev/null)
    if [[ $in_base -ne 1 ]] || git -C "$dir" cat-file -e "$up:$p" 2>/dev/null; then
      git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1
    fi
  done
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  cc_preserve_dir_ignore "$dir"
  for ((i=0; i<n; i++)); do
    f="${PP[$i]}"
    keep="$dir/.client-preserved/$f.$stamp"
    mkdir -p "$(dirname "$keep")" || { git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    # the client's edited copy is the index stage named by <client_stage>; works whether or not the file is still on disk
    git -C "$dir" show ":${cstage}:$f" >"$keep" 2>>"$LOG_FILE" || { rm -f "$keep"; git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
  done
  for ((i=0; i<n; i++)); do
    f="${PP[$i]}"
    git -C "$dir" rm -q -f -- "$f" >>"$LOG_FILE" 2>&1 || { git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    cc_leftover_note_add "$dir" "Command Center removed '$f' upstream, but this box had edited it. The client's edited copy was kept at $dir/.client-preserved/$f.$stamp and the upstream deletion was taken."
  done
  if ! git -C "$dir" -c user.name="Command Center Updater" -c user.email="updater@localhost" \
       commit -q --no-edit >>"$LOG_FILE" 2>&1; then
    git -C "$dir" merge --abort >/dev/null 2>&1 || true
    return 1
  fi
  return 0
}
