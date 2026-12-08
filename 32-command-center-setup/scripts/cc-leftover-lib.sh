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
# made clean (nothing is lost in that case either; the caller must then SKIP the
# update: it must never fall through to an ordinary dirty-tree check, because the
# leftover was already turned into plain edits and that check could let a fast-forward through).
# Every path is read NUL-separated (-z), so non-ASCII names are never quoted or lost.
cc_recover_interrupted_state() {
  local dir="$1" gd stamp state="" f ent p unmerged_n=0 orig_ref orig_sha rescue sfx=0 keep
  local mh="" wt_blob mh_blob rebase_name="" rc=0 where="" rb_note="" gone_note=""
  local -a UNM=() TOUCH=() KEPT=() NOCOPY=() GONE=()
  gd="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)" || return 1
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
  [[ -n "$state" ]] || return 0

  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  keep="$dir/.client-preserved/leftover-$stamp"
  mkdir -p "$keep" || return 1
  cc_preserve_dir_ignore "$dir"

  # 1. Work out which paths are the CLIENT's own (conflicted, staged or edited), then copy each one
  #    BEFORE changing any git state. A plain copy cannot lose anything. In a merge leftover the files
  #    that upstream's side merged in cleanly (same content as MERGE_HEAD) are upstream's, not the client's.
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
    f=0; for ent in ${UNM[@]+"${UNM[@]}"}; do [[ "$ent" == "$p" ]] && { f=1; break; }; done
    [[ $f -eq 1 ]] && continue
    if [[ -n "$mh" ]]; then
      mh_blob="$(git -C "$dir" rev-parse -q --verify "$mh:$p" 2>/dev/null || true)"
      wt_blob=""
      if [[ -e "$dir/$p" || -L "$dir/$p" ]]; then wt_blob="$(git -C "$dir" hash-object -- "$p" 2>/dev/null || true)"; fi
      [[ "$wt_blob" == "$mh_blob" ]] && continue
    fi
    TOUCH[${#TOUCH[@]}]="$p"
  done < <(git -C "$dir" diff -z --name-only --no-renames HEAD 2>/dev/null)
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

  orig_ref="$(git -C "$dir" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  orig_sha="$(git -C "$dir" rev-parse --verify --quiet HEAD 2>/dev/null || true)"
  [[ -n "$orig_sha" ]] || return 1

  # 2. Leave the interrupted operation WITHOUT discarding the working tree.
  git -C "$dir" merge --quit >>"$LOG_FILE" 2>&1 || true
  git -C "$dir" cherry-pick --quit >>"$LOG_FILE" 2>&1 || true
  git -C "$dir" revert --quit >>"$LOG_FILE" 2>&1 || true
  if [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]]; then
    git -C "$dir" branch -f "cc-rescue-head/$stamp" HEAD >>"$LOG_FILE" 2>&1 || true
    git -C "$dir" rebase --quit >>"$LOG_FILE" 2>&1 || true
    orig_ref=""; orig_sha="$(git -C "$dir" rev-parse HEAD 2>/dev/null)"
    rb_note=" An interrupted rebase was stopped, not finished: the checkout is detached and the update leaves it on origin/main, so the client's own commits (still on git branch '${rebase_name:-the branch that was being rebased}', and on 'cc-rescue-head/$stamp') are NOT live in this checkout."
  fi

  # 3. Commit the client's edits (conflict markers included, as found) on a rescue branch.
  rescue="cc-rescue/$stamp"
  while git -C "$dir" show-ref --verify --quiet "refs/heads/$rescue"; do
    sfx=$((sfx+1)); rescue="cc-rescue/$stamp-$sfx"
  done
  # Tracked and conflicted paths only (add -u). Untracked files (.npmrc, notes, DB safety copies)
  # are never committed here, so the return checkout below can never delete them.
  git -C "$dir" add -u -- . ':(exclude).client-preserved' >>"$LOG_FILE" 2>&1 || true
  if ! git -C "$dir" checkout -q -b "$rescue" >>"$LOG_FILE" 2>&1; then
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely. Nothing was changed or dropped; copies of the touched files are in $keep. The update was skipped."
    return 1
  fi
  if git -C "$dir" diff --cached --quiet 2>/dev/null; then
    # nothing but git bookkeeping was left over; no edits to keep
    rc=0; cc_leftover_return_to "$dir" "$orig_ref" "$orig_sha" || rc=$?
    if [[ $rc -ne 0 ]]; then
      cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier git operation ($state) and could not be cleared safely. It held no tracked client edits, but the checkout could not be moved off the temporary branch '$rescue' (return code $rc). Copies of the touched files: $keep. The update was skipped.$rb_note"
      return 1
    fi
    git -C "$dir" branch -d "$rescue" >>"$LOG_FILE" 2>&1 || true
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier git operation ($state). It held no tracked client edits; it was cleared and the update continued. Untracked files were not touched. Copies of the touched files: $keep.$rb_note"
    return 0
  fi
  # gpgsign is forced off: a client's signing config (no key, no agent) must not fail the rescue commit.
  if ! git -C "$dir" -c commit.gpgsign=false -c user.name="Command Center Updater" -c user.email="updater@localhost" \
         commit -q --no-verify -m "onboarding-updater rescue $stamp: client edits left by an interrupted update ($state)" >>"$LOG_FILE" 2>&1; then
    rc=0; cc_leftover_return_to "$dir" "$orig_ref" "$orig_sha" || rc=$?
    if [[ $rc -eq 1 ]]; then
      where="Saving the client's edits as a git commit failed, and the checkout could NOT be moved back off the temporary branch '$rescue' (it is still on '$rescue'; no commit was made there). Every edit is still in place in the working tree."
    else
      git -C "$dir" branch -d "$rescue" >>"$LOG_FILE" 2>&1 || true
      where="Saving the client's edits as a git commit failed, so the checkout was put back on '${orig_ref:-$orig_sha}' with every edit still in place."
    fi
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely. $where Copies of the touched files: $keep. The update was skipped. Nothing was dropped.$rb_note"
    return 1
  fi
  rc=0; cc_leftover_return_to "$dir" "$orig_ref" "$orig_sha" || rc=$?
  if [[ $rc -ne 0 ]] \
     || [[ -n "$(git -C "$dir" status --porcelain --untracked-files=no 2>/dev/null)" ]] \
     || [[ -n "$(git -C "$dir" ls-files -u 2>/dev/null)" ]]; then
    if [[ $rc -eq 1 ]]; then
      where="The checkout could NOT be moved back off the temporary branch '$rescue' and is still on it."
    elif [[ -n "${CC_LEFTOVER_BLOCKED:-}" ]]; then
      where="The checkout was put back on '${orig_ref:-$orig_sha}' but its working tree was left exactly as found (it was not cleaned), because cleaning it would have overwritten the client's ignored or untracked file(s): ${CC_LEFTOVER_BLOCKED}. Those files and the client's edits are still in place."
    elif [[ $rc -eq 2 ]]; then
      where="The checkout was put back on '${orig_ref:-$orig_sha}' but its working tree was left exactly as found (git refused to switch branches while the client's files were in the way). The client's edits are still in place."
    else
      where="The checkout was put back on '${orig_ref:-$orig_sha}' but is not clean."
    fi
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely. The client's edits are saved on git branch '$rescue' (git show $rescue) and as copies in $keep. $where The update was skipped. Nothing was dropped.$rb_note"
    return 1
  fi
  if [[ ${#GONE[@]} -gt 0 ]]; then
    gone_note=" Paths the client had deleted or that had no file on disk (no plain copy exists; the record is only on '$rescue'; where the checkout tracks the file it is live again): $(cc_leftover_fmt "${GONE[@]}")."
  fi
  if [[ ${#NOCOPY[@]} -gt 0 ]]; then
    gone_note="$gone_note A plain copy could not be made of: $(cc_leftover_fmt "${NOCOPY[@]}") (they are on '$rescue')."
  fi
  cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state). The client's edits were kept on git branch '$rescue' (git show $rescue) and as copies in $keep; the checkout was cleaned and the update continued. Files that are no longer live in the checkout (their client-edited versions are on '$rescue' and as plain copies in $keep): $(cc_leftover_fmt ${KEPT[@]+"${KEPT[@]}"}).$gone_note Untracked files were not touched. Nothing was dropped.$rb_note"
  return 0
}

# cc_leftover_return_to <dir> <orig_ref|""> <orig_sha> - leave the rescue branch and go back to where
# the checkout was. Returns 0 = back on the original ref with the tree switched; 2 = HEAD moved back
# but the working tree was deliberately left as found (git refused, or switching would have overwritten
# an ignored/untracked client file - those are listed in CC_LEFTOVER_BLOCKED); 1 = could not move HEAD.
# The working tree is never overwritten or cleaned on the 2 path.
cc_leftover_return_to() {
  local dir="$1" ref="$2" sha="$3" p target
  CC_LEFTOVER_BLOCKED=""
  target="${ref:-$sha}"
  # A file the target has but the rescue branch lacks, sitting on disk as an UNTRACKED or IGNORED file:
  # git silently overwrites an ignored one on checkout, so never let it try.
  while IFS= read -r -d '' p; do
    [[ -e "$dir/$p" || -L "$dir/$p" ]] || continue
    git -C "$dir" ls-files --error-unmatch -- ":(literal)$p" >/dev/null 2>&1 && continue
    CC_LEFTOVER_BLOCKED="${CC_LEFTOVER_BLOCKED:+$CC_LEFTOVER_BLOCKED, }${p//$'\n'/ }"
  done < <(git -C "$dir" diff -z --name-only --no-renames --diff-filter=A HEAD "$target" 2>/dev/null)
  if [[ -z "$CC_LEFTOVER_BLOCKED" ]]; then
    git -C "$dir" checkout -q "$target" >>"$LOG_FILE" 2>&1 && return 0
  fi
  if [[ -n "$ref" ]]; then
    git -C "$dir" symbolic-ref HEAD "refs/heads/$ref" >>"$LOG_FILE" 2>&1 || return 1
  else
    git -C "$dir" update-ref --no-deref HEAD "$sha" >>"$LOG_FILE" 2>&1 || return 1
  fi
  git -C "$dir" reset -q --mixed "$sha" >>"$LOG_FILE" 2>&1 || return 1
  return 2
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
