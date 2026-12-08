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

# cc_recover_interrupted_state <repo_dir> — returns 0 when there was nothing to do
# or the checkout was cleaned with every edit preserved; 1 when it could not be
# made clean (nothing is lost in that case either; the update then stops).
cc_recover_interrupted_state() {
  local dir="$1" gd stamp state="" f unmerged_n=0 orig_ref orig_sha rescue sfx=0 keep touched touched_list
  gd="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  [[ -e "$gd/MERGE_HEAD" ]] && state="$state merge"
  if [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]]; then state="$state rebase"; fi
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

  # 1. Copy every file the interrupted run touched (conflicted, staged or edited)
  #    BEFORE changing any git state. A plain copy cannot lose anything.
  touched="$(  { git -C "$dir" ls-files -u 2>/dev/null | cut -f2-; git -C "$dir" diff --name-only HEAD 2>/dev/null; } | sort -u | grep -v '^\.client-preserved/' || true)"
  while IFS= read -r f; do
    [[ -n "$f" && -f "$dir/$f" ]] || continue
    mkdir -p "$keep/$(dirname "$f")" && cp -p "$dir/$f" "$keep/$f" 2>/dev/null || true
  done <<<"$touched"
  # Human-readable list (first 12 names) for the operator line.
  touched_list="$(printf '%s\n' "$touched" | sed '/^$/d' | head -12 | paste -sd, - | sed 's/,/, /g')"
  [[ "$(printf '%s\n' "$touched" | sed '/^$/d' | wc -l | tr -d '[:space:]')" -gt 12 ]] && touched_list="$touched_list, and more"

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
    if ! cc_leftover_return_to "$dir" "$orig_ref" "$orig_sha"; then
      cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier git operation ($state) and could not be cleared safely. It held no tracked client edits. Copies of the touched files: $keep. The update was skipped."
      return 1
    fi
    git -C "$dir" branch -d "$rescue" >>"$LOG_FILE" 2>&1 || true
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier git operation ($state). It held no tracked client edits; it was cleared and the update continued. Untracked files were not touched. Copies of the touched files: $keep"
    return 0
  fi
  # gpgsign is forced off: a client's signing config (no key, no agent) must not fail the rescue commit.
  if ! git -C "$dir" -c commit.gpgsign=false -c user.name="Command Center Updater" -c user.email="updater@localhost" \
         commit -q --no-verify -m "onboarding-updater rescue $stamp: client edits left by an interrupted update ($state)" >>"$LOG_FILE" 2>&1; then
    cc_leftover_return_to "$dir" "$orig_ref" "$orig_sha" || true
    git -C "$dir" branch -d "$rescue" >>"$LOG_FILE" 2>&1 || true
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state). Saving the client's edits as a git commit failed, so the checkout was put back on '${orig_ref:-$orig_sha}' with every edit still in place. Copies of the touched files: $keep. The update was skipped."
    return 1
  fi
  if ! cc_leftover_return_to "$dir" "$orig_ref" "$orig_sha" \
     || [[ -n "$(git -C "$dir" status --porcelain --untracked-files=no 2>/dev/null)" ]] \
     || [[ -n "$(git -C "$dir" ls-files -u 2>/dev/null)" ]]; then
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely. The client's edits are saved on git branch '$rescue' (git show $rescue) and as copies in $keep; the checkout was put back on '${orig_ref:-$orig_sha}' and the update was skipped. Nothing was dropped."
    return 1
  fi
  cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state). The client's edits were kept on git branch '$rescue' (git show $rescue) and as copies in $keep; the checkout was cleaned and the update continued. Files that are no longer live in the checkout (their edited versions are on '$rescue' and in $keep): ${touched_list:-none}. Untracked files were not touched. Nothing was dropped."
  return 0
}

# cc_leftover_return_to <dir> <orig_ref|""> <orig_sha> — leave the rescue branch and go back to where
# the checkout was. If the plain checkout is refused (e.g. a `git rm --cached` file is still on disk),
# move HEAD back by hand and reset only the index (--mixed): the working tree is never touched.
cc_leftover_return_to() {
  local dir="$1" ref="$2" sha="$3"
  git -C "$dir" checkout -q "${ref:-$sha}" >>"$LOG_FILE" 2>&1 && return 0
  if [[ -n "$ref" ]]; then
    git -C "$dir" symbolic-ref HEAD "refs/heads/$ref" >>"$LOG_FILE" 2>&1 || return 1
  else
    git -C "$dir" update-ref --no-deref HEAD "$sha" >>"$LOG_FILE" 2>&1 || return 1
  fi
  git -C "$dir" reset -q --mixed "$sha" >>"$LOG_FILE" 2>&1 || return 1
  return 0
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
  local dir="$1" ref="$2" cstage="${3:-2}" want stamp f keep paths
  case "$cstage" in 2|3) ;; *) return 1 ;; esac
  want="1$cstage"
  if git -C "$dir" -c user.name="Command Center Updater" -c user.email="updater@localhost" \
       merge --no-edit "$ref" >>"$LOG_FILE" 2>&1; then
    return 0
  fi
  paths="$(git -C "$dir" ls-files -u 2>/dev/null | awk -F'\t' '{split($1,a," "); s[$2]=s[$2] a[3]} END{for(p in s) print s[p] "\t" p}')"
  if [[ -z "$paths" ]] || printf '%s\n' "$paths" | awk -F'\t' -v w="$want" '$1!=w{bad=1} END{exit !bad}'; then
    git -C "$dir" merge --abort >/dev/null 2>&1 || true
    return 1
  fi
  paths="$(printf '%s\n' "$paths" | cut -f2-)"
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  cc_preserve_dir_ignore "$dir"
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    keep="$dir/.client-preserved/$f.$stamp"
    mkdir -p "$(dirname "$keep")" || { git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    # the client's edited copy is the index stage named by <client_stage>; works whether or not the file is still on disk
    git -C "$dir" show ":${cstage}:$f" >"$keep" 2>>"$LOG_FILE" || { git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
  done <<<"$paths"
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    git -C "$dir" rm -q -f -- "$f" >>"$LOG_FILE" 2>&1 || { git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    cc_leftover_note_add "$dir" "Command Center removed '$f' upstream, but this box had edited it. The client's edited copy was kept at $dir/.client-preserved/$f.$stamp and the upstream deletion was taken."
  done <<<"$paths"
  if ! git -C "$dir" -c user.name="Command Center Updater" -c user.email="updater@localhost" \
       commit -q --no-edit >>"$LOG_FILE" 2>&1; then
    git -C "$dir" merge --abort >/dev/null 2>&1 || true
    return 1
  fi
  return 0
}
