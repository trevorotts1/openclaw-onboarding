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

# ---------------------------------------------------------------------------------------------
# The CUMULATIVE marker  <git-dir>/onboarding-cc-leftover-unresolved   (one "key=value" per line)
#   checkout=changed|unchanged   "changed" once ANY attempt really changed a tracked file's bytes or the
#                                real index; it is never turned back to "unchanged" until a recovery succeeds
#   index=replaced               (only when an attempt rewrote the real index)
#   rescue=<branch>              the newest rescue branch (kept for older readers)
#   rescue_branches=<b1> <b2>..  EVERY rescue branch any attempt created, oldest first, never overwritten
#   upstream_set_aside=1         an attempt returned files that upstream's side of a merge had staged (never the
#                                client's own edits) to the committed version; they arrive again with the update
#   reverted=<path>              every CLIENT-edited tracked file an attempt really returned to the committed version
#   reverted_on=<branch><TAB><path>  the FIRST rescue branch that holds the client's edited version of it
#   state= why= stamp=           the newest attempt's facts
# A later attempt that fails earlier (a stale index.lock, say) rewrites the marker with the same
# cumulative facts, so no later line can say "left exactly as found" over an earlier change.
# A successful recovery removes the marker.
# ---------------------------------------------------------------------------------------------

# the stamp part of a rescue branch name: cc-rescue/<stamp>[-n]  ->  <stamp>
cc_leftover_branch_stamp() {
  local b="${1#cc-rescue/}"
  printf '%s' "${b%%-*}"
}

cc_leftover_branch_exists() {
  git -C "$1" rev-parse -q --verify "refs/heads/$2" >/dev/null 2>&1
}

# cc_leftover_sig <dir> <path> - a byte-level signature of what is on disk at <path> right now
cc_leftover_sig() {
  local d="$1" p="$2"
  if [[ -L "$d/$p" ]]; then printf 'L:%s' "$(readlink "$d/$p" 2>/dev/null)"
  elif [[ -f "$d/$p" ]]; then
    # bytes AND the executable bit (git tracks it): a chmod the clean-up puts back counts as a change
    printf 'F:%s:%s' "$(git -C "$d" hash-object --no-filters -- "$p" 2>/dev/null)" "$([[ -x "$d/$p" ]] && echo x || echo n)"
  elif [[ -e "$d/$p" ]]; then printf 'O'
  else printf 'none'; fi
}

# cc_leftover_load_marker <dir> - fills CC_LO_CHECKOUT CC_LO_INDEX CC_LO_BRANCHES CC_LO_REV_PATH CC_LO_REV_BR
# from the marker of EARLIER attempts (all empty / "unchanged" when there is no marker).
cc_leftover_load_marker() {
  local gd m line k v b p i dup legacy=""
  CC_LO_CHECKOUT="unchanged"; CC_LO_INDEX=""; CC_LO_UPSTREAM=""; CC_LO_BRANCHES=(); CC_LO_REV_PATH=(); CC_LO_REV_BR=()
  gd="$(git -C "$1" rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  m="$gd/onboarding-cc-leftover-unresolved"
  [[ -f "$m" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    k="${line%%=*}"; v="${line#*=}"
    case "$k" in
      checkout) if [[ "$v" == changed ]]; then CC_LO_CHECKOUT="changed"; fi ;;
      index) if [[ "$v" == replaced ]]; then CC_LO_INDEX="replaced"; fi ;;
      upstream_set_aside) if [[ "$v" == 1 ]]; then CC_LO_UPSTREAM="1"; fi ;;
      rescue) legacy="$v" ;;
      rescue_branches)
        for b in $v; do
          dup=0; for i in ${CC_LO_BRANCHES[@]+"${CC_LO_BRANCHES[@]}"}; do [[ "$i" == "$b" ]] && dup=1; done
          if [[ $dup -eq 0 ]]; then CC_LO_BRANCHES[${#CC_LO_BRANCHES[@]}]="$b"; fi
        done ;;
      reverted_on)
        b="${v%%$'\t'*}"; p="${v#*$'\t'}"
        dup=0; for i in ${CC_LO_REV_PATH[@]+"${CC_LO_REV_PATH[@]}"}; do [[ "$i" == "$p" ]] && dup=1; done
        if [[ $dup -eq 0 ]]; then CC_LO_REV_PATH[${#CC_LO_REV_PATH[@]}]="$p"; CC_LO_REV_BR[${#CC_LO_REV_BR[@]}]="$b"; fi ;;
    esac
  done <"$m"
  if [[ ${#CC_LO_BRANCHES[@]} -eq 0 && -n "$legacy" ]]; then CC_LO_BRANCHES[0]="$legacy"; fi
  return 0
}

# cc_leftover_branch_list <dir> - the rescue branches of the marker that still exist, one per line
cc_leftover_branch_list() {
  local b
  cc_leftover_load_marker "$1"
  for b in ${CC_LO_BRANCHES[@]+"${CC_LO_BRANCHES[@]}"}; do
    if cc_leftover_branch_exists "$1" "$b"; then printf '%s\n' "$b"; fi
  done
  return 0
}

# cc_leftover_mode_only <dir> <branch> <path> - 0 when the rescue branch's only difference for <path> is the
# file mode (same bytes as the branch's parent, different mode, e.g. chmod +x). A plain copy cannot carry a mode.
cc_leftover_mode_only() {
  local d="$1" b="$2" p="$3" a c
  a="$(git -C "$d" ls-tree "$b^" -- "$p" 2>/dev/null | head -n 1)"
  c="$(git -C "$d" ls-tree "$b" -- "$p" 2>/dev/null | head -n 1)"
  [[ -n "$a" && -n "$c" ]] || return 1
  [[ "${a%%$'\t'*}" != "${c%%$'\t'*}" ]] || return 1
  [[ "$(printf '%s' "${a%%$'\t'*}" | awk '{print $3}')" == "$(printf '%s' "${c%%$'\t'*}" | awk '{print $3}')" ]]
}

# cc_leftover_live_deleted <dir> <path> - 0 when <path> is ABSENT on disk right now while HEAD tracks it: the
# client deleted it again after an earlier attempt returned it, so the deletion is the client's newest change.
cc_leftover_live_deleted() {
  local d="$1" p="$2"
  [[ ! -e "$d/$p" && ! -L "$d/$p" ]] || return 1
  [[ -n "$(git -C "$d" ls-tree HEAD -- "$p" 2>/dev/null | head -n 1)" ]]
}

# cc_leftover_live_edited <dir> <path> - 0 when what is on disk right now is NOT the committed (HEAD) version
# (different bytes, a different link target, a different executable bit, or the file deleted while HEAD tracks it):
# the client changed it again after an earlier attempt returned it. A symlink is compared by its link target.
cc_leftover_live_edited() {
  local d="$1" p="$2" hl hb hm wb wm
  if [[ ! -e "$d/$p" && ! -L "$d/$p" ]]; then cc_leftover_live_deleted "$d" "$p"; return $?; fi
  hl="$(git -C "$d" ls-tree HEAD -- "$p" 2>/dev/null | head -n 1)"
  [[ -n "$hl" ]] || return 0
  hm="$(printf '%s' "$hl" | awk '{print $1}')"; hb="$(printf '%s' "$hl" | awk '{print $3}')"
  if [[ -L "$d/$p" ]]; then
    wm=120000
    wb="$(printf '%s' "$(readlink "$d/$p")" | git -C "$d" hash-object --stdin 2>/dev/null)"
  else
    if [[ -x "$d/$p" ]]; then wm=100755; else wm=100644; fi
    wb="$(git -C "$d" hash-object --no-filters -- "$p" 2>/dev/null)"
  fi
  [[ "$wb" == "$hb" && "$wm" == "$hm" ]] && return 1
  return 0
}

# cc_leftover_live_count <dir> - how many reverted= files of the loaded marker were edited again and are live
cc_leftover_live_count() {
  local d="$1" i=0 n=0
  while [[ $i -lt ${#CC_LO_REV_PATH[@]} ]]; do
    if cc_leftover_live_edited "$d" "${CC_LO_REV_PATH[$i]}"; then n=$((n+1)); fi
    i=$((i+1))
  done
  printf '%s' "$n"
}

# cc_leftover_where <dir> <path> <copy-folder-or-empty> <branch>... - where the client's version of <path> is
# saved, by what exists right now, newest branch first. A mode-only change is said to be on the branch only.
cc_leftover_where() {
  local d="$1" p="$2" fold="$3" b n=0 allmode=1 where=""
  shift 3
  for b in "$@"; do
    [[ -n "$b" ]] && cc_leftover_branch_exists "$d" "$b" || continue
    if [[ $n -eq 0 ]]; then where="'$b'"; else where="$where and '$b'"; fi
    cc_leftover_mode_only "$d" "$b" "$p" || allmode=0
    n=$((n+1))
  done
  if [[ $n -gt 0 && $allmode -eq 1 ]]; then
    printf 'only its mode change (executable bit) is kept, on git branch %s only; no copy holds it' "$where"
    return 0
  fi
  if [[ $n -eq 1 ]]; then where="kept on git branch $where"
  elif [[ $n -gt 1 ]]; then where="kept on git branches $where"; fi
  if [[ -n "$fold" ]]; then
    if [[ -L "$d/$fold/$p" ]]; then where="${where:+$where and }as a copy of the link in $fold/"
    else where="${where:+$where and }as a plain copy in $fold/"; fi
  fi
  printf '%s' "$where"
}

# cc_leftover_history_text <dir> - what EARLIER attempts (the loaded marker) saved and changed, as one
# sentence group starting with a space ("" when there is nothing to say). Names only what is true now:
# a branch that no longer exists, or a copy that is gone, is not claimed.
cc_leftover_history_text() {
  local dir="$1" mode="${2:-files}" b i p where fold out=""
  local -a EXB=() ITEMS=() LIVEITEMS=() DELITEMS=()
  local x skip
  for b in ${CC_LO_BRANCHES[@]+"${CC_LO_BRANCHES[@]}"}; do
    if cc_leftover_branch_exists "$dir" "$b"; then EXB[${#EXB[@]}]="'$b'"; fi
  done
  i=0
  while [[ "$mode" == files && $i -lt ${#CC_LO_REV_PATH[@]} ]]; do
    p="${CC_LO_REV_PATH[$i]}"; b="${CC_LO_REV_BR[$i]}"; fold=""
    skip=0; for x in ${CC_LO_HIST_EXCL[@]+"${CC_LO_HIST_EXCL[@]}"}; do [[ "$x" == "$p" ]] && skip=1; done
    if [[ $skip -eq 1 ]]; then i=$((i+1)); continue; fi
    if [[ -e "$dir/.client-preserved/leftover-$(cc_leftover_branch_stamp "$b")/$p" || -L "$dir/.client-preserved/leftover-$(cc_leftover_branch_stamp "$b")/$p" ]]; then fold=".client-preserved/leftover-$(cc_leftover_branch_stamp "$b")"; fi
    where="$(cc_leftover_where "$dir" "$p" "$fold" "$b")"
    # a branch that records only the deletion holds no older version: do not name it for a deleted path
    if cc_leftover_live_deleted "$dir" "$p" && [[ -z "$fold" ]] && ! git -C "$dir" cat-file -e "$b:$p" 2>/dev/null; then where=""; fi
    if cc_leftover_live_deleted "$dir" "$p"; then DELITEMS[${#DELITEMS[@]}]="$p${where:+ ($where)}"
    elif cc_leftover_live_edited "$dir" "$p"; then LIVEITEMS[${#LIVEITEMS[@]}]="$p${where:+ ($where)}"
    else ITEMS[${#ITEMS[@]}]="$p${where:+ ($where)}"; fi
    i=$((i+1))
  done
  if [[ ${#EXB[@]} -gt 0 ]]; then
    out=" Rescue branch(es) from earlier attempts that hold the client's edits: $(cc_leftover_fmt "${EXB[@]}") (git show <branch>)."
  fi
  if [[ ${#ITEMS[@]} -gt 0 ]]; then
    out="$out Files an earlier attempt returned to the committed version, so they are no longer live in the checkout (the client-edited version of each is saved as named): $(cc_leftover_fmt "${ITEMS[@]}")."
  fi
  if [[ ${#LIVEITEMS[@]} -gt 0 ]]; then
    out="$out Files an earlier attempt returned to the committed version, and the client then edited again, so the client's newer edit is LIVE in the checkout (the older version is saved as named): $(cc_leftover_fmt "${LIVEITEMS[@]}")."
  fi
  if [[ ${#DELITEMS[@]} -gt 0 ]]; then
    out="$out Files an earlier attempt returned to the committed version, which the client then deleted again, so the deletion is live in the checkout (where an older version exists it is saved as named): $(cc_leftover_fmt "${DELITEMS[@]}")."
  fi
  if [[ "$CC_LO_INDEX" == replaced ]]; then
    out="$out An earlier attempt also rewrote git's index from the committed version."
  fi
  if [[ "$CC_LO_UPSTREAM" == 1 ]]; then
    out="$out Upstream changes from the interrupted merge were set aside by an earlier attempt (they are not client edits); they arrive again with the update."
  fi
  printf '%s' "$out"
}

# cc_leftover_copy_one <dir> <path> <keepdir> - a PLAIN copy of the client's file: bytes only, the source's
# flags (uchg) and read-only mode are not carried over, so a later attempt can write next to it. Returns 0
# when a byte-identical copy is at <keepdir>/<path> afterwards (an identical copy already there counts).
cc_leftover_copy_one() {
  local dir="$1" p="$2" keep="$3" src dst
  src="$dir/$p"; dst="$keep/$p"
  mkdir -p "$(dirname "$dst")" 2>>"$LOG_FILE" || return 1
  if [[ -L "$src" ]]; then
    # a symlink is copied AS A LINK (same target text); its target's bytes are never copied in its place
    if [[ -L "$dst" && "$(readlink "$dst")" == "$(readlink "$src")" ]]; then return 0; fi
    rm -f -- "$dst" 2>/dev/null || true
    if cp -P "$src" "$dst" 2>>"$LOG_FILE" && [[ -L "$dst" && "$(readlink "$dst")" == "$(readlink "$src")" ]]; then return 0; fi
    return 1
  fi
  if [[ -f "$dst" ]] && cmp -s "$src" "$dst" 2>/dev/null; then return 0; fi
  if cat "$src" >"$dst" 2>>"$LOG_FILE" && cmp -s "$src" "$dst" 2>/dev/null; then return 0; fi
  if [[ -f "$dst" ]]; then
    chmod u+w "$dst" 2>/dev/null || true
    if cat "$src" >"$dst" 2>>"$LOG_FILE" && cmp -s "$src" "$dst" 2>/dev/null; then return 0; fi
  fi
  return 1
}

# cc_leftover_find_copy <dir> <path> - prints the folder (relative to <dir>) of the first
# .client-preserved/leftover-* folder that holds a byte-identical copy of <dir>/<path>; returns 1 if none.
cc_leftover_find_copy() {
  local dir="$1" p="$2" d
  for d in "$dir"/.client-preserved/leftover-*; do
    if [[ -L "$dir/$p" ]]; then
      [[ -L "$d/$p" && "$(readlink "$d/$p")" == "$(readlink "$dir/$p")" ]] && { printf '%s' "${d#"$dir"/}"; return 0; }
      continue
    fi
    [[ -f "$d/$p" && ! -L "$d/$p" ]] || continue
    if cmp -s "$dir/$p" "$d/$p" 2>/dev/null; then printf '%s' "${d#"$dir"/}"; return 0; fi
  done
  return 1
}

# cc_leftover_skip_text <dir> - the plain lines the refresh gate prints when it SKIPS because of the
# marker. Built only from the cumulative marker and the live git refs (never from a guess).
cc_leftover_skip_text() {
  local dir="$1" hist
  cc_leftover_load_marker "$dir"
  hist="$(cc_leftover_history_text "$dir")"; hist="${hist# }"
  if [[ "$CC_LO_CHECKOUT" == changed ]]; then
    if [[ ${#CC_LO_REV_PATH[@]} -gt 0 || -n "$CC_LO_UPSTREAM" ]]; then
      printf '%s\n' "Nothing was pulled and no client edit was discarded; an earlier attempt PARTLY cleaned the checkout (tracked files were returned to the committed version only after their edits were saved)."
    else
      printf '%s\n' "Nothing was pulled and no client edit was discarded; an earlier attempt changed only git's own bookkeeping (no tracked file was returned to the committed version)."
    fi
    [[ -z "$hist" ]] || printf '%s\n' "$hist"
  else
    printf '%s\n' "Nothing was pulled, reset, or discarded; the checkout was left exactly as found (no attempt changed a tracked file or the index)."
    if [[ -n "$hist" ]]; then
      printf '%s\n' "The client's files are still in place in the working tree. $hist"
    else
      printf '%s\n' "No rescue branch exists; the client's files are still in place in the working tree."
    fi
  fi
  return 0
}

# cc_leftover_write_marker <marker> <state> <why> <stamp> <rescue-branch-this-attempt-made-or-empty>
# Rewrites the marker CUMULATIVELY: the earlier facts (CC_LO_*) plus this attempt's rescue branch and
# the paths / index it REALLY changed (CC_LEFTOVER_CHANGED, CC_LEFTOVER_INDEX_REPLACED).
cc_leftover_write_marker() {
  local m="$1" st="$2" wy="$3" sp="$4" rb="${5:-}" co="$CC_LO_CHECKOUT" ix="$CC_LO_INDEX" up="$CC_LO_UPSTREAM" b p i dup last="" tmp IFS=' '
  local -a BR=() RP=() RB=()
  tmp="$m.new.$$"
  for b in ${CC_LO_BRANCHES[@]+"${CC_LO_BRANCHES[@]}"}; do BR[${#BR[@]}]="$b"; done
  i=0; while [[ $i -lt ${#CC_LO_REV_PATH[@]} ]]; do RP[${#RP[@]}]="${CC_LO_REV_PATH[$i]}"; RB[${#RB[@]}]="${CC_LO_REV_BR[$i]}"; i=$((i+1)); done
  if [[ -n "$rb" ]]; then
    dup=0; for b in ${BR[@]+"${BR[@]}"}; do [[ "$b" == "$rb" ]] && dup=1; done
    if [[ $dup -eq 0 ]]; then BR[${#BR[@]}]="$rb"; fi
  fi
  for p in ${CC_LEFTOVER_CHANGED[@]+"${CC_LEFTOVER_CHANGED[@]}"}; do
    co="changed"; p="${p//$'\n'/ }"
    [[ -n "$rb" ]] || continue
    dup=0; i=0
    # a path returned again by a later attempt: the NEWEST client version is on the newest branch
    for b in ${RP[@]+"${RP[@]}"}; do if [[ "$b" == "$p" ]]; then dup=1; RB[$i]="$rb"; fi; i=$((i+1)); done
    if [[ $dup -eq 0 ]]; then RP[${#RP[@]}]="$p"; RB[${#RB[@]}]="$rb"; fi
  done
  if [[ "${CC_LEFTOVER_INDEX_REPLACED:-0}" -eq 1 ]]; then co="changed"; ix="replaced"; fi
  # upstream's half-merged files really went back to HEAD: that is a change to the checkout, but never a client edit
  if [[ -n "${CC_LEFTOVER_UPSTREAM_CHANGED[*]-}" ]]; then co="changed"; up=1; fi
  if [[ ${#BR[@]} -gt 0 ]]; then last="${BR[${#BR[@]}-1]}"; fi
  {
    printf 'checkout=%s\n' "$co"
    printf 'rescue=%s\n' "$last"
    printf 'rescue_branches=%s\n' "${BR[*]-}"
    [[ -z "$ix" ]] || printf 'index=%s\n' "$ix"
    [[ -z "$up" ]] || printf 'upstream_set_aside=1\n'
    i=0; while [[ $i -lt ${#RP[@]} ]]; do printf 'reverted=%s\n' "${RP[$i]}"; i=$((i+1)); done
    i=0; while [[ $i -lt ${#RP[@]} ]]; do printf 'reverted_on=%s\t%s\n' "${RB[$i]}" "${RP[$i]}"; i=$((i+1)); done
    printf 'state=%s\nwhy=%s\nstamp=%s\n' "$st" "$wy" "$sp"
  } >"$tmp" 2>/dev/null && mv -f "$tmp" "$m" 2>/dev/null || rm -f -- "$tmp" 2>/dev/null || true
  return 0
}

# cc_recover_interrupted_state <repo_dir> - returns 0 when there was nothing to do
# or the checkout was cleaned with every edit preserved; 1 when it could not be
# made clean. DESIGN (operator decision, QC round 4): the live checkout's git state
# (index, HEAD, MERGE_HEAD, every ref except the new rescue refs) is NOT changed until the
# rescue is SAFELY recorded:
#   1. the rescue commit is built with a TEMPORARY index (a copy of the real one in the git dir),
#      write-tree + commit-tree (no hooks, no signing) + update-ref refs/heads/cc-rescue/<stamp>;
#      plain copies go to .client-preserved/leftover-<stamp>/. When the tree is identical to the one an
#      earlier attempt already saved (same HEAD), that branch and its copy folder are reused.
#   2. only after that does the checkout get cleaned (working tree returned to HEAD for the tracked
#      paths, then the real index is replaced, then merge/rebase/cherry-pick/revert --quit).
#   3. any failure leaves the CUMULATIVE marker above. A failure BEFORE the rescue is
#      recorded leaves the checkout exactly as this attempt found it (and deletes only what this run
#      created). A failure AFTER it leaves the unfinished operation in place, so the next roll sees it
#      again. The marker is what update-skills.sh (refresh gate, _cc_currency_probe, content-recheck
#      fast path) and the installer read as "leftover present: do not refresh, do not fast-forward,
#      do not deploy"; a later successful recovery clears it. The caller must SKIP the update on return 1.
# Every operator line is built from what the marker and the live refs prove, so it names every
# rescue branch and every file an earlier attempt returned to the committed version.
# Every path is read NUL-separated (-z), so non-ASCII names are never quoted or lost.
cc_recover_interrupted_state() {
  local dir="$1" gd marker stamp state="" f ent p unmerged_n=0 orig_sha rescue="" sfx=0 keep cm
  local -a OLDG=(); local isgone ch live_part n_live not_note mh="" wt_blob mh_blob mh_mode wt_mode rebase_name="" why="" rb_note="" gone_note="" tmpidx="" tree_new="" tree_head=""
  local hist="" resc_note="" still_note="" keep_made=0 pres_made=0 rescue_made=0 rescue_reused=0 head_branch_made="" recorded=0 left_now="" ch
  local i b ostamp now_note="" changed_note="" marker_rb="" rt_rc=0 base_stamp="" k=0 fb="" up_note="" cp_note="" where="" fold="" n_br=0 dupl=0 hist_nf="" live_note="" kc=0
  local -a UNM=() TOUCH=() KEPT=() KEPT_AT=() NOCOPY=() GONE=() CLIENT_CH=() LP=() LB1=() LB2=()
  # CC_LEFTOVER_CHANGED = ONLY the client's own paths (TOUCH) this attempt really returned to the committed version;
  # CC_LEFTOVER_UPSTREAM_CHANGED = paths that upstream's side of a merge had staged (never client edits).
  CC_LEFTOVER_CHANGED=(); CC_LEFTOVER_UPSTREAM_CHANGED=(); CC_LEFTOVER_INDEX_REPLACED=0; CC_LEFTOVER_WHY=""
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
  # what EARLIER attempts saved and changed (empty when there is no marker)
  cc_leftover_load_marker "$dir"
  hist="$(cc_leftover_history_text "$dir")"
  if [[ -z "$state" ]]; then
    # Nothing unfinished is left in git. A marker from an earlier failed attempt is stale now (the
    # operation was finished or abandoned by hand).
    if [[ -e "$marker" ]]; then
      rm -f -- "$marker" 2>/dev/null || return 1
      cc_leftover_note_add "$dir" "Command Center checkout had a marker from an earlier failed recovery of an unfinished git operation; that operation is gone now, so the marker was cleared.$hist"
    fi
    return 0
  fi

  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  # two attempts in the same second must not share one copy folder (the second would overwrite the first's copies)
  base_stamp="$stamp"; k=0
  while [[ -e "$dir/.client-preserved/leftover-$stamp" ]] || git -C "$dir" show-ref --verify --quiet "refs/heads/cc-rescue/$stamp"; do
    k=$((k+1)); stamp="${base_stamp}n$k"
  done
  keep="$dir/.client-preserved/leftover-$stamp"
  orig_sha="$(git -C "$dir" rev-parse --verify --quiet HEAD 2>/dev/null || true)"
  tmpidx="$gd/onboarding-cc-leftover-index.$$"

  # One pass; every failure sets $why and breaks. Nothing here changes the live git state until $recorded=1.
  for f in once; do
    [[ -n "$orig_sha" ]] || { why="the checkout has no HEAD commit"; break; }
    [[ ! -e "$gd/index.lock" ]] || { why="git's index is locked ($gd/index.lock)"; break; }
    [[ -f "$gd/index" ]] || { why="the checkout has no index file"; break; }

    # 1. Which paths are the CLIENT's own (conflicted, staged or edited)? In a merge leftover the files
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
      ch=0; for ent in ${UNM[@]+"${UNM[@]}"}; do [[ "$ent" == "$p" ]] && { ch=1; break; }; done
      [[ $ch -eq 1 ]] && continue
      if [[ -n "$mh" ]]; then
        mh_blob="$(git -C "$dir" rev-parse -q --verify "$mh:$p" 2>/dev/null || true)"
        wt_blob=""
        if [[ -L "$dir/$p" ]]; then wt_blob="$(printf '%s' "$(readlink "$dir/$p")" | git -C "$dir" hash-object --stdin 2>/dev/null || true)"
        elif [[ -e "$dir/$p" ]]; then wt_blob="$(git -C "$dir" hash-object -- "$p" 2>/dev/null || true)"; fi
        if [[ "$wt_blob" == "$mh_blob" ]]; then
          # same bytes as MERGE_HEAD: upstream's only when the file MODE (executable bit) is upstream's too;
          # a chmod the client made on a file upstream did not touch is the client's own change
          mh_mode="$(git -C "$dir" ls-tree "$mh" -- "$p" 2>/dev/null | head -n 1 | awk '{print $1}')"
          wt_mode=""
          if [[ -L "$dir/$p" ]]; then wt_mode="120000"
          elif [[ -f "$dir/$p" ]]; then if [[ -x "$dir/$p" ]]; then wt_mode="100755"; else wt_mode="100644"; fi; fi
          [[ -z "$mh_mode" || "$wt_mode" == "$mh_mode" ]] && continue
        fi
      fi
      TOUCH[${#TOUCH[@]}]="$p"
    done < <(git -C "$dir" diff -z --name-only --no-renames HEAD 2>/dev/null)

    # 2. The rescue tree, built WITHOUT touching the real index, HEAD or any other ref.
    cp -p "$gd/index" "$tmpidx" 2>>"$LOG_FILE" || { why="could not copy git's index to a temporary file"; break; }
    # Tracked and conflicted paths only (add -u; an unmerged path takes the working-tree file as it is).
    # Untracked files (.npmrc, notes, DB safety copies) are never committed here.
    GIT_INDEX_FILE="$tmpidx" git -C "$dir" add -u -- . ':(exclude).client-preserved' >>"$LOG_FILE" 2>&1 \
      || { why="staging the client's edits in a temporary index failed"; break; }
    tree_new="$(GIT_INDEX_FILE="$tmpidx" git -C "$dir" write-tree 2>>"$LOG_FILE")" \
      || { why="writing the rescue tree failed"; break; }
    tree_head="$(git -C "$dir" rev-parse --verify --quiet "$orig_sha^{tree}" 2>/dev/null)" \
      || { why="could not read the HEAD tree"; break; }
    # An earlier attempt may already have saved exactly this tree on this HEAD: reuse its branch and
    # copy folder instead of piling up another one.
    if [[ "$tree_new" != "$tree_head" ]]; then
      i=${#CC_LO_BRANCHES[@]}
      while [[ $i -gt 0 ]]; do
        i=$((i-1)); b="${CC_LO_BRANCHES[$i]}"
        if [[ "$(git -C "$dir" rev-parse -q --verify "refs/heads/$b^{tree}" 2>/dev/null)" == "$tree_new" \
              && "$(git -C "$dir" rev-parse -q --verify "refs/heads/$b^" 2>/dev/null)" == "$orig_sha" ]]; then
          rescue="$b"; rescue_reused=1
          ostamp="$(cc_leftover_branch_stamp "$b")"
          [[ -d "$dir/.client-preserved/leftover-$ostamp" ]] && keep="$dir/.client-preserved/leftover-$ostamp"
          break
        fi
      done
    fi

    # Copy each client path (a plain copy cannot lose anything).
    [[ -d "$dir/.client-preserved" ]] || pres_made=1
    [[ -d "$keep" ]] || keep_made=1
    mkdir -p "$keep" 2>>"$LOG_FILE" || { why="could not create $keep"; break; }
    for p in ${TOUCH[@]+"${TOUCH[@]}"}; do
      if [[ -f "$dir/$p" || -L "$dir/$p" ]]; then
        # a plain copy (no flags, no read-only mode); an identical copy already in a reused folder counts as kept;
        # only when no byte-identical copy exists in any copy folder is the file listed as not copied
        if cc_leftover_copy_one "$dir" "$p" "$keep"; then
          KEPT[${#KEPT[@]}]="$p"; KEPT_AT[${#KEPT_AT[@]}]="${keep#"$dir"/}"
        elif fb="$(cc_leftover_find_copy "$dir" "$p")"; then
          KEPT[${#KEPT[@]}]="$p"; KEPT_AT[${#KEPT_AT[@]}]="$fb"
        else
          NOCOPY[${#NOCOPY[@]}]="$p"
        fi
      elif [[ ! -e "$dir/$p" ]]; then
        GONE[${#GONE[@]}]="$p"
      fi
    done

    # 3. Record the rescue.
    if [[ -d "$gd/rebase-merge" || -d "$gd/rebase-apply" ]]; then
      git -C "$dir" update-ref "refs/heads/cc-rescue-head/$stamp" "$orig_sha" "" >>"$LOG_FILE" 2>&1 \
        || { why="could not record the interrupted rebase's position as 'cc-rescue-head/$stamp'"; break; }
      head_branch_made="cc-rescue-head/$stamp"
      rb_note=" An interrupted rebase was stopped, not finished: the checkout is detached and the update leaves it on origin/main, so the client's own commits (still on git branch '${rebase_name:-the branch that was being rebased}', and on 'cc-rescue-head/$stamp') are NOT live in this checkout."
    fi
    if [[ "$tree_new" != "$tree_head" ]]; then
      if [[ $rescue_reused -eq 0 ]]; then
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
      fi
      [[ "$(git -C "$dir" rev-parse -q --verify "refs/heads/$rescue^{tree}" 2>/dev/null)" == "$tree_new" ]] \
        || { why="the rescue branch '$rescue' did not read back with the client's tree"; break; }
    fi
    recorded=1
    cc_preserve_dir_ignore "$dir"

    # 4. Only now clean the checkout: working tree back to HEAD for the tracked paths, then the real index.
    cc_leftover_return_to "$dir" "$tree_new" "$orig_sha"; rt_rc=$?
    # Split what really went back to the committed version: the client's own paths (TOUCH) versus paths that
    # only upstream's side of the merge had staged. Only the first kind is ever called a client edit.
    CLIENT_CH=(); CC_LEFTOVER_UPSTREAM_CHANGED=()
    for ch in ${CC_LEFTOVER_CHANGED[@]+"${CC_LEFTOVER_CHANGED[@]}"}; do
      dupl=0; for p in ${TOUCH[@]+"${TOUCH[@]}"}; do [[ "$p" == "$ch" ]] && { dupl=1; break; }; done
      if [[ $dupl -eq 1 ]]; then CLIENT_CH[${#CLIENT_CH[@]}]="$ch"; else CC_LEFTOVER_UPSTREAM_CHANGED[${#CC_LEFTOVER_UPSTREAM_CHANGED[@]}]="$ch"; fi
    done
    CC_LEFTOVER_CHANGED=(${CLIENT_CH[@]+"${CLIENT_CH[@]}"})
    if [[ $rt_rc -ne 0 ]]; then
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
      # Before the rescue was recorded: this attempt changes nothing; delete only what THIS run created.
      if [[ -n "$head_branch_made" ]]; then git -C "$dir" update-ref -d "refs/heads/$head_branch_made" >>"$LOG_FILE" 2>&1 || true; fi
      if [[ $rescue_made -eq 1 && -n "$rescue" ]]; then git -C "$dir" update-ref -d "refs/heads/$rescue" >>"$LOG_FILE" 2>&1 || true; fi
      if [[ $keep_made -eq 1 ]]; then
        for p in ${KEPT[@]+"${KEPT[@]}"}; do rm -f -- "${keep:?}/${p:?}" 2>/dev/null || true; done
        find "${keep:?}" -depth -type d -empty -delete 2>/dev/null || true
      fi
      if [[ $pres_made -eq 1 ]]; then rmdir "$dir/.client-preserved" 2>/dev/null || true; fi
      CC_LEFTOVER_CHANGED=(); CC_LEFTOVER_UPSTREAM_CHANGED=(); CC_LEFTOVER_INDEX_REPLACED=0
      cc_leftover_write_marker "$marker" "$state" "$why" "$stamp" ""
      if [[ "$CC_LO_CHECKOUT" == changed ]]; then
        # An EARLIER attempt did change the checkout: never say "as found" / "all still in place" / "no rescue branch".
        n_live="$(cc_leftover_live_count "$dir")"
        if [[ ${#CC_LO_REV_PATH[@]} -eq 0 && -z "$CC_LO_UPSTREAM" ]]; then
          not_note="no tracked file was returned to the committed version (an earlier attempt only rewrote git's own bookkeeping), so the working tree is as the client last left it"
        elif [[ ${#CC_LO_REV_PATH[@]} -gt 0 && "$n_live" -ge ${#CC_LO_REV_PATH[@]} && -z "$CC_LO_UPSTREAM" ]]; then
          not_note="the files an earlier attempt returned to the committed version were changed again by the client (edited or deleted again) and that newer change is live in the checkout, so the working tree is as the client last left it"
        else
          not_note="the working tree can differ from what the client last left, because an earlier attempt already returned part of it to the committed version"
        fi
        cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely: $why. This attempt changed nothing (${left_now:-no unfinished git operation} is still in place) and nothing was reset or dropped, but $not_note.$hist The update was skipped, and it stays skipped until a later recovery succeeds.$rb_note"
      elif [[ -n "$hist" ]]; then
        cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely: $why. This attempt changed nothing and no earlier attempt changed a tracked file or the index (${left_now:-no unfinished git operation} still in place); nothing was reset or dropped, and the client files are all still in place.$hist The update was skipped, and it stays skipped until a later recovery succeeds.$rb_note"
      else
        cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely: $why. The checkout was left exactly as found (${left_now:-no unfinished git operation} still in place) and nothing was changed, reset or dropped; the client files are all still in place. No rescue branch exists. The update was skipped, and it stays skipped until a later recovery succeeds.$rb_note"
      fi
    else
      [[ $rescue_made -eq 1 || $rescue_reused -eq 1 ]] || rescue=""
      marker_rb=""; [[ $rescue_made -eq 1 ]] && marker_rb="$rescue"
      # a reused branch is already in the marker; the paths this attempt really changed belong to it
      [[ $rescue_reused -eq 1 ]] && marker_rb="$rescue"
      cc_leftover_write_marker "$marker" "$state" "$why" "$stamp" "$marker_rb"
      # the history clause must not tie a file this attempt returned again to the OLDER branch: those files
      # are named below with this attempt's (newest) branch
      CC_LO_HIST_EXCL=(${CC_LEFTOVER_CHANGED[@]+"${CC_LEFTOVER_CHANGED[@]}"}); hist="$(cc_leftover_history_text "$dir")"; CC_LO_HIST_EXCL=()
      kc=0; for p in ${KEPT[@]+"${KEPT[@]}"}; do { [[ -n "$rescue" ]] && cc_leftover_mode_only "$dir" "$rescue" "$p"; } || kc=1; done
      cp_note=""; [[ $kc -eq 0 ]] || cp_note=" and as copies in $keep"
      resc_note=" This attempt saved no new tracked edits (the tracked files already match the committed version)${cp_note:+; copies of the touched files are in $keep}."
      if [[ -n "$rescue" ]]; then
        resc_note=" This attempt saved the client edits on git branch '$rescue' (git show $rescue)"
        [[ $rescue_reused -eq 0 ]] || resc_note="$resc_note (the same tree an earlier attempt saved; that branch was reused)"
        resc_note="$resc_note$cp_note."
      fi
      up_note=""
      if [[ ${#CC_LEFTOVER_UPSTREAM_CHANGED[@]} -gt 0 ]]; then
        up_note=" Upstream changes from the interrupted merge (${#CC_LEFTOVER_UPSTREAM_CHANGED[@]} file(s)) were set aside; they are not client edits and they arrive again with the update."
      fi
      if [[ ${#CC_LEFTOVER_CHANGED[@]} -gt 0 ]]; then
        changed_note=" This attempt returned these tracked files to the committed version after saving the client's edits, so they are no longer live: $(cc_leftover_fmt "${CC_LEFTOVER_CHANGED[@]}").$up_note"
        [[ "${CC_LEFTOVER_INDEX_REPLACED:-0}" -ne 1 ]] || changed_note="$changed_note It also rewrote git's index from the committed version."
      elif [[ "${CC_LEFTOVER_INDEX_REPLACED:-0}" -eq 1 ]]; then
        changed_note=" This attempt rewrote git's index from the committed version; it changed none of the client's files.$up_note"
      elif [[ -n "$up_note" ]]; then
        changed_note=" This attempt changed none of the client's files.$up_note"
      else
        changed_note=" This attempt did not change any tracked file or the index."
      fi
      still_note=""; [[ -z "$left_now" ]] || still_note=" Still unfinished: $left_now."
      cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state) and could not be cleared safely: $why.$resc_note$changed_note$hist$still_note The update was skipped, and it stays skipped until a later recovery succeeds. Nothing was dropped.$rb_note"
    fi
    return 1
  fi

  # Success: the rescue is recorded, the checkout is clean, the unfinished operation is gone.
  rm -f -- "$marker" 2>/dev/null || true
  # Every client file really returned to the committed version, by THIS attempt or (from the cumulative
  # marker) an EARLIER one, whether or not a fresh copy succeeded this time. Never upstream's paths.
  for p in ${CLIENT_CH[@]+"${CLIENT_CH[@]}"}; do
    dupl=0; for ch in ${GONE[@]+"${GONE[@]}"}; do [[ "$ch" == "$p" ]] && { dupl=1; break; }; done
    [[ $dupl -eq 1 ]] && continue
    LP[${#LP[@]}]="$p"; LB1[${#LB1[@]}]="$rescue"; LB2[${#LB2[@]}]=""
  done
  i=0
  while [[ $i -lt ${#CC_LO_REV_PATH[@]} ]]; do
    p="${CC_LO_REV_PATH[$i]}"; dupl=-1; n_br=0
    for ch in ${LP[@]+"${LP[@]}"}; do [[ "$ch" == "$p" ]] && { dupl=$n_br; break; }; n_br=$((n_br+1)); done
    if [[ $dupl -ge 0 ]]; then LB2[$dupl]="${CC_LO_REV_BR[$i]}"
    else LP[${#LP[@]}]="$p"; LB1[${#LB1[@]}]=""; LB2[${#LB2[@]}]="${CC_LO_REV_BR[$i]}"; fi
    i=$((i+1))
  done
  # where each one is saved, by what exists right now (the newest client version first)
  LIVE=(); OLDG=()
  i=0
  while [[ $i -lt ${#LP[@]} ]]; do
    p="${LP[$i]}"; fold=""
    k=0; while [[ $k -lt ${#KEPT[@]} ]]; do
      [[ "${KEPT[$k]}" == "$p" ]] && { fold="${KEPT_AT[$k]}"; break; }; k=$((k+1))
    done
    # an older attempt's copy folder holds the OLDER client version: named only when this attempt has no newer one
    if [[ -z "$fold" && -z "${LB1[$i]}" && -n "${LB2[$i]}" ]]; then
      b=".client-preserved/leftover-$(cc_leftover_branch_stamp "${LB2[$i]}")"
      [[ -e "$dir/$b/$p" || -L "$dir/$b/$p" ]] && fold="$b"
    fi
    where="$(cc_leftover_where "$dir" "$p" "$fold" "${LB1[$i]}" "${LB2[$i]}")"
    isgone=0; for ch in ${GONE[@]+"${GONE[@]}"}; do [[ "$ch" == "$p" ]] && { isgone=1; break; }; done
    if [[ $isgone -eq 1 ]]; then
      # the client's newest change is the deletion (on the rescue branch); what an earlier attempt saved is the OLDER version
      # named only when an older version really exists: a copy folder, or a branch that holds content for the path
      if [[ -n "$fold" ]] || { [[ -n "${LB2[$i]}" ]] && git -C "$dir" cat-file -e "${LB2[$i]}:$p" 2>/dev/null; }; then
        OLDG[${#OLDG[@]}]="$p${where:+ (the older version: $where)}"
      fi
    else
      LIVE[${#LIVE[@]}]="$p${where:+ ($where)}"
    fi
    i=$((i+1))
  done
  up_note=""
  if [[ ${#CC_LEFTOVER_UPSTREAM_CHANGED[@]} -gt 0 ]]; then
    up_note=" Upstream changes from the interrupted merge (${#CC_LEFTOVER_UPSTREAM_CHANGED[@]} file(s)) were set aside; they are not client edits and they arrive again with the update."
  fi
  hist_nf="$(cc_leftover_history_text "$dir" nofiles)"
  live_note=""
  if [[ ${#LIVE[@]} -gt 0 ]]; then
    live_note=" Files that are no longer live in the checkout (an earlier attempt returned them to the committed version; where the client-edited version of each is saved is named): $(cc_leftover_fmt "${LIVE[@]}")."
  fi
  if [[ -z "$rescue" ]]; then
    cp_note=""; [[ ${#KEPT[@]} -eq 0 ]] || cp_note=" Copies of the touched files: $keep."
    if [[ ${#KEPT[@]} -eq 0 && $keep_made -eq 1 ]]; then rmdir "$keep" 2>/dev/null || true; fi
    cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier git operation ($state). It held no tracked client edits that were not already saved; it was cleared and the update continued. Untracked files were not touched.$cp_note$up_note$rb_note$live_note$hist_nf"
    return 0
  fi
  if [[ ${#GONE[@]} -gt 0 ]]; then
    gone_note=" Paths the client had deleted or that had no file on disk (the newest record, the deletion, is only on '$rescue' and has no copy; where the checkout tracks the file it is live again): $(cc_leftover_fmt "${GONE[@]}")."
    if [[ ${#OLDG[@]} -eq 0 ]]; then
      gone_note=" Paths the client had deleted or that had no file on disk (no plain copy exists; the record is only on '$rescue'; where the checkout tracks the file it is live again): $(cc_leftover_fmt "${GONE[@]}")."
    else
      gone_note="$gone_note For some of these an earlier attempt had saved an older version before the client deleted the file: $(cc_leftover_fmt "${OLDG[@]}")."
    fi
  fi
  if [[ ${#NOCOPY[@]} -gt 0 ]]; then
    gone_note="$gone_note A plain copy could not be made of: $(cc_leftover_fmt "${NOCOPY[@]}") (they are on '$rescue')."
  fi
  live_part=""
  if [[ ${#LIVE[@]} -gt 0 ]]; then live_part=" Files that are no longer live in the checkout (where the client-edited version of each is saved is named): $(cc_leftover_fmt "${LIVE[@]}")."; fi
  resc_note=""; [[ $rescue_reused -eq 0 ]] || resc_note=" (the tree an earlier attempt had already saved; that branch was reused)"
  kc=0; for p in ${KEPT[@]+"${KEPT[@]}"}; do cc_leftover_mode_only "$dir" "$rescue" "$p" || kc=1; done
  cp_note=""; [[ $kc -eq 0 ]] || cp_note=" and as copies in $keep"
  cc_leftover_note_add "$dir" "Command Center checkout carried an unfinished earlier update ($state). The client's edits were kept on git branch '$rescue'$resc_note (git show $rescue)$cp_note; the checkout was cleaned and the update continued.$live_part$gone_note$up_note Untracked files were not touched. Nothing was dropped.$rb_note$hist_nf"
  return 0
}

# cc_leftover_return_to <dir> <rescue_tree> <head_sha> - AFTER the rescue is recorded: return the tracked
# files to the committed version and replace the real index. HEAD is never moved. Returns 0 or 1 (reason in
# CC_LEFTOVER_WHY). What it REALLY changed is reported in CC_LEFTOVER_CHANGED (a path is listed only when its
# bytes on disk are different after the step than before it, measured, not queued) and
# CC_LEFTOVER_INDEX_REPLACED (1 only when the real index file was replaced).
#   - a path the rescue tree has and HEAD lacks (staged new file): removed from disk (it is saved on the rescue branch)
#   - a path both have but that differs: HEAD's version is written (the edited version is saved)
#   - a path HEAD has and the rescue tree lacks: restored only if nothing is on disk there. If a file IS on
#     disk it is the client's untracked/ignored file ("git rm --cached"): never overwritten, and it stays
#     out of the index (it stays untracked).
# The new index is built next to the real one and moved into place in one rename. Never reset --hard / clean.
cc_leftover_return_to() {
  local dir="$1" tree="$2" head="$3" gd st p parent idx2 lst drop n_restore=0 n_drop=0 f i now
  local -a QP=() QS=()
  CC_LEFTOVER_WHY=""; CC_LEFTOVER_CHANGED=(); CC_LEFTOVER_INDEX_REPLACED=0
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
            printf '%s\0' "$p" >>"$lst"; n_restore=$((n_restore+1)); QP[${#QP[@]}]="$p"; QS[${#QS[@]}]="none"
          fi ;;
        *)
          printf '%s\0' "$p" >>"$lst"; n_restore=$((n_restore+1)); QP[${#QP[@]}]="$p"; QS[${#QS[@]}]="$(cc_leftover_sig "$dir" "$p")" ;;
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
    CC_LEFTOVER_INDEX_REPLACED=1
  done
  # Measure what really changed: a queued path counts only when what is on disk now differs from before.
  i=0
  while [[ $i -lt ${#QP[@]} ]]; do
    now="$(cc_leftover_sig "$dir" "${QP[$i]}")"
    if [[ "$now" != "${QS[$i]}" ]]; then CC_LEFTOVER_CHANGED[${#CC_LEFTOVER_CHANGED[@]}]="${QP[$i]}"; fi
    i=$((i+1))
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
  local lt dir="$1" ref="$2" cstage="${3:-2}" want stamp f keep ent meta p st i n b up in_base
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
    # a client's re-pointed symlink is saved as a link (same target), not as a file holding the link text
    if git -C "$dir" ls-files -u -z -- "$f" 2>/dev/null | tr '\0' '\n' | awk -F'[ \t]' -v s="$cstage" '$3==s && $1=="120000"{f=1} END{exit !f}'; then
      lt="$(git -C "$dir" show ":${cstage}:$f" 2>>"$LOG_FILE")" && ln -s -- "$lt" "$keep" 2>>"$LOG_FILE" || { rm -f "$keep"; git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    else
      git -C "$dir" show ":${cstage}:$f" >"$keep" 2>>"$LOG_FILE" || { rm -f "$keep"; git -C "$dir" merge --abort >/dev/null 2>&1 || true; return 1; }
    fi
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
