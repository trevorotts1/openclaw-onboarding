#!/usr/bin/env bash
# lib-frontdoor.sh — the ONE shared pipeline behind every update route (issue #10).
# ============================================================================
# WHAT IT DOES
#   After the onboarding updater has run (and on a route that owns it, after
#   any installed 999-setup has refreshed), this runs the shared tail every
#   route must never skip:
#
#     1. the repair runner      (OCT4 issues #5, #6, #7, #9, then
#                                author-missing-sops.py for the remaining gaps)
#     2. the health gate        (OCT4 issue #11: scripts/health/library-gate-check.sh)
#
#   A regression the gate sees IS the route's rollback signal: the calling
#   route rolls back on failure (the Sunday/operator routes already snapshot
#   first; force-update arms the pending flag and tells the box's agent, which
#   holds the rollback decision for its own route).
#
# CALLED BY (all three routes source this file):
#   update-skills.sh (repo root)          — the onboarding updater's own tail
#   scripts/weekly-full-update.sh         — the Sunday update's fallback path
#   force-update.sh                       — the "machine was off" manual path
#
# WHY A LIBRARY AND NOT THREE COPIES: three routes hand-written their tails
# independently and routes drifted (issue #10's whole defect). One module,
# sourced, is the only shape that cannot drift.
#
# FAIL-SOFT ON THE SHARED STAGE, NEVER SILENT: a stage that cannot run because
# a callee script is not installed on this box is reported as a KNOWN GAP
# ("incomplete-gaps"), printed to the log, and surfaced in the summary — it is
# never read as a pass, and never aborts a route that otherwise converged
# (the callee scripts arrive with the SAME release that ships this wiring;
# before that release lands, every box's route would hard-fail at the tail
# and roll back for nothing).
#
# Maintenance traffic only: OPENCLAW_MAINTENANCE_SILENT=1 is exported for the
# callees (same suppression the fleet roll uses) — nothing here may reach a
# client chat.
# ============================================================================
# shellcheck shell=bash

# Resolve the skills dir the same way the platform layer does: OPENCLAW_ROOT
# first (the fleet-refresh export), then /data/.openclaw (VPS), then ~/.openclaw,
# with the legacy ~/clawd/skills as a Mac fallback when the standard tree is
# absent.
frontdoor_skills_dir() {
  local r="${OPENCLAW_ROOT:-}"
  [ -n "$r" ] || { [ -d /data/.openclaw ] && r=/data/.openclaw; }
  [ -n "$r" ] || r="$HOME/.openclaw"
  if [ -d "$r/skills" ]; then printf '%s' "$r/skills"; return 0; fi
  if [ -d "$HOME/clawd/skills" ]; then printf '%s' "$HOME/clawd/skills"; return 0; fi
  printf '%s' "$r/skills"
}

# Run the shared tail. Sets FRONTDOOR_STATUS + FRONTDOOR_JSON:
#   status: ok | ran-with-notes | incomplete-gaps | gate-failed | gate-undetermined | failed
#   json:   the stage report (one line of JSON on the caller's stdout fd 9)
# Nothing here exits; the caller decides from the status.
frontdoor_run_stage() {
  local lib="$1"                       # path to shared-utils/oct4_frontdoor.py
  local py="${OC_FRONTDOOR_PYTHON:-python3}"
  FRONTDOOR_STATUS="failed"
  FRONTDOOR_JSON=""
  [ -f "$lib" ] || {
    echo "[front-door] FATAL: shared stage module missing: $lib" >&2
    FRONTDOOR_STATUS="failed"
    echo "{\"frontdoor\":{\"status\":\"failed\",\"reason\":\"module missing: $lib\"}}"
    return 1
  }
  # The module exits 1 for a gate-failed / gate-undetermined VERDICT, so a
  # non-zero exit is NOT proof the module errored: trust the report it printed
  # and only call it "module errored" when no parseable report came out. The
  # real stderr/traceback goes into the reason (it used to be sent to /dev/null).
  local report rc=0 errf reason
  errf="$(mktemp "${TMPDIR:-/tmp}/oc-frontdoor-err.XXXXXX" 2>/dev/null || echo /dev/null)"
  report="$(OC_FRONTDOOR_PYTHON="$py" "$py" "$lib" --json 2>"$errf")" || rc=$?
  if ! printf '%s' "$report" | "$py" -c 'import json,sys; assert json.load(sys.stdin)["status"]' >/dev/null 2>&1; then
    reason="module errored (exit $rc): $lib: $(tail -c 400 "$errf" 2>/dev/null | tr '\n' ' ')"
    [ "$errf" = /dev/null ] || rm -f "$errf"
    echo "[front-door] WARN: shared stage could not run: $reason" >&2
    FRONTDOOR_STATUS="failed"
    printf '%s' "$reason" | "$py" -c 'import json,sys; print(json.dumps({"frontdoor":{"status":"failed","reason":sys.stdin.read()}}))' 2>/dev/null \
      || echo "{\"frontdoor\":{\"status\":\"failed\",\"reason\":\"module errored (exit $rc): interpreter unusable, no JSON encoder: $lib\"}}"
    return 1
  fi
  [ "$errf" = /dev/null ] || { [ ! -s "$errf" ] || cat "$errf" >&2; rm -f "$errf"; }
  FRONTDOOR_JSON="$report"
  FRONTDOOR_STATUS="$(printf '%s' "$report" | OC_FRONTDOOR_PYTHON="$py" "$py" -c '
import json,sys
try:
    d=json.load(sys.stdin)
    print(d.get("status","failed"))
except Exception:
    print("failed")
')"
  echo "$report" | OC_FRONTDOOR_PYTHON="$py" "$py" -c '
import json,sys
d=json.load(sys.stdin)
rep=d.get("repair") or {}
steps=rep.get("steps") or {}
for name,s in steps.items():
    if not s.get("present"):
        print("[front-door]   repair %-22s NOT INSTALLED (%s)" % (name, s.get("path","")), file=sys.stderr)
        continue
    print("[front-door]   repair %-22s %s" % (name, s.get("meaning","?")), file=sys.stderr)
print("[front-door]   health-gate            %s" % (d.get("gate") or {}).get("meaning","absent"), file=sys.stderr)
if d.get("reason"):  # gate failed/undetermined: name the failing items (they were only in gate.detail)
    print("[front-door]   health-gate verdicts:\n%s" % d["reason"], file=sys.stderr)
print("[front-door] stage status: %s" % d.get("status","failed"), file=sys.stderr)
' >&2
  case "$FRONTDOOR_STATUS" in
    ok|ran-with-notes|incomplete-gaps) return 0 ;;
    *) return 1 ;;
  esac
}

# ── 999-setup refresh (Mac boxes only) ──────────────────────────────────────
# Every roll must leave a CLEAN, current trevorotts1/999-setup checkout and the
# bundled skills linked to it (NFX001 owner order). Steps:
#  1. Find every checkout (HOME/999-setup, Documents/999-setup, .claude-nine,
#     installed skill-link parents). Clean ones are pulled --ff-only. Dirty or
#     diverged ones are left UNTOUCHED (the owner's work is never overwritten)
#     and named in one log line.
#  2. If no clean checkout exists, clone one to $HOME/999-setup (Contabo:
#     <openclaw-root>/persist-home/999-setup plus a $HOME/999-setup symlink,
#     because $HOME is thrown away on a recreate) (never the full
#     installer; never 9Router config/models/credentials/.env/providers).
#  3. Link the skills from the clean checkout, per skill: a hand-managed real
#     directory is skipped alone, every other skill is linked; symlinks that
#     pointed at an untouched copy are repointed. Symlinks only, nothing deleted.
frontdoor_update_999() {
  # 999 is for Mac-type boxes only (owner order 2026-11-10). A box that is not a Mac is
  # skipped; an existing 999 checkout on it is left exactly as found.
  if [ "$(uname -s 2>/dev/null)" != "Darwin" ] && [ "${FRONTDOOR_999_ALL_PLATFORMS:-0}" != "1" ]; then
    echo "[front-door] 999-setup: not a Mac — skipped (999 is Mac-only)"
    return 0
  fi
  # K1 box-root pin: when a root was GIVEN (OPENCLAW_ROOT/OC_ROOT/OC_CONFIG)
  # and that root's bound home differs from $HOME, every $HOME-based 999 path
  # below (checkout discovery, nine-router guard home, skill-link roots,
  # persist-home symlink) would write the LIVE home, never the given copy.
  # Retarget _FD_HOME to the bound home for the whole step; when the bound
  # home cannot be derived, skip loudly. Unpinned behaviour is unchanged.
  local _fd_pin="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  local _FD_HOME="$HOME"
  if [ -n "$_fd_pin" ]; then
    local _fd_bound=""
    case "$_fd_pin" in
      */.openclaw) _fd_bound="$(dirname "$_fd_pin")" ;;
      *) _fd_bound="$_fd_pin" ;;
    esac
    # Canonicalise both spellings (symlinked copies) before comparing.
    local _fd_bound_r _fd_home_r
    _fd_bound_r="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$_fd_bound" 2>/dev/null)" \
      && [ -n "$_fd_bound_r" ] || _fd_bound_r="$_fd_bound"
    _fd_home_r="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$HOME" 2>/dev/null)" \
      && [ -n "$_fd_home_r" ] || _fd_home_r="$HOME"
    if [ "$_fd_bound_r" != "$_fd_home_r" ]; then
      echo "[front-door] 999-setup: box root pin $_fd_pin (bound home $_fd_bound differs from HOME $HOME) — retargeting 999 checkout/link homes under $_fd_bound"
      _FD_HOME="$_fd_bound"
      export HOME="$_fd_bound"
      # CLAUDE_CONFIG_DIR (the claude-nine launcher sets it to the LIVE
      # ~/.claude-nine) would otherwise make the link step's PRIMARY escape
      # the retarget. When it points outside the bound home, drop it so
      # PRIMARY derives from the bound HOME like every other path here.
      if [ -n "${CLAUDE_CONFIG_DIR:-}" ]; then
        local _fd_ccd_r
        _fd_ccd_r="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$CLAUDE_CONFIG_DIR" 2>/dev/null)" \
          && [ -n "$_fd_ccd_r" ] || _fd_ccd_r="$CLAUDE_CONFIG_DIR"
        case "$_fd_ccd_r" in
          "$_fd_bound_r"|"$_fd_bound_r"/*) : ;;
          *) echo "[front-door] 999-setup: CLAUDE_CONFIG_DIR $CLAUDE_CONFIG_DIR is outside the bound home — unsetting it for the retargeted link step"
             unset CLAUDE_CONFIG_DIR ;;
        esac
      fi
    fi
  fi
  local _home canon cand real repo="" origin before after pull_out
  local _seen=" " _fail=0 _untouched="" _ffs _ffrc
  _home="$HOME"
  [ -d /data/.openclaw ] && _home="/data"
  canon="$_home/999-setup"
  # D06: on Contabo $HOME is the throwaway container layer and only the OpenClaw
  # root is a volume, so the checkout lives at <root>/persist-home/999-setup and
  # $HOME/999-setup is a symlink to it. oc_persist_root: platform/common.sh.
  local _proot=""
  if ! declare -F oc_persist_root >/dev/null 2>&1; then
    local _fd_d _fd_c
    _fd_d="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    for _fd_c in "$_fd_d/../platform/common.sh" "$_fd_d/../../platform/common.sh"; do
      [ -r "$_fd_c" ] && { . "$_fd_c"; break; }
    done
  fi
  if declare -F oc_persist_root >/dev/null 2>&1 && _proot="$(oc_persist_root 2>/dev/null)"; then
    canon="$_proot/persist-home/999-setup"
    mkdir -p "$_proot/persist-home" 2>/dev/null || true
  fi
  local _cands link
  _cands="$canon
$HOME/999-setup
$canon-clean
$HOME/Documents/999-setup
$HOME/.claude-nine/../999-setup
$HOME/.claude-nine"
  for link in "$HOME/.claude/skills/nine-router-setup" \
              "$HOME/.claude-nine/skills/nine-router-setup" \
              "$_home/.claude/skills/nine-router-setup"; do
    if [ -L "$link" ]; then
      cand="$(cd "$link" 2>/dev/null && cd ../../.. 2>/dev/null && pwd -P)" || continue
      _cands="$_cands
$cand"
    fi
  done
  while IFS= read -r cand; do
    [ -n "$cand" ] && [ -d "$cand/.git" ] || continue
    { [ -f "$cand/AGENT_INSTALL.md" ] && [ -f "$cand/CONTROL/bundled-skills.txt" ] \
      && [ -f "$cand/.claude/skills/nine-router-setup/scripts/setup-macos.sh" ]; } || continue
    real="$(cd "$cand" && pwd -P)"
    case "$_seen" in *" $real "*) continue ;; esac
    _seen="$_seen$real "
    origin="$(git -C "$real" config --get remote.origin.url 2>/dev/null || echo "")"
    case "$origin" in
      *trevorotts1/999-setup*) : ;;
      *) echo "[front-door] 999-setup at $real: origin is not trevorotts1/999-setup — not touched"; continue ;;
    esac
    if [ -n "$(git -C "$real" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
      _untouched="$_untouched $real (local changes)"; continue
    fi
    before="$(git -C "$real" rev-parse HEAD || true)"
    # CAN005: git_ff_sync.sh handles a gone upstream (rc 3 = left untouched, named below).
    _ffs="$(dirname "${BASH_SOURCE[0]}")/git_ff_sync.sh"
    if [ -f "$_ffs" ]; then pull_out="$(sh "$_ffs" "$real" 2>&1)"; _ffrc=$?
    else pull_out="$(git -C "$real" pull --ff-only --quiet 2>&1)"; _ffrc=$?; fi
    if [ "$_ffrc" = 3 ]; then
      _untouched="$_untouched $real ($pull_out)"; continue
    elif [ "$_ffrc" != 0 ]; then
      if [ "$(git -C "$real" rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)" != 0 ] \
         && [ "$(git -C "$real" rev-list --count 'HEAD..@{u}' 2>/dev/null || echo 0)" != 0 ]; then
        _untouched="$_untouched $real (diverged)"; continue
      fi
      echo "[front-door] 999-setup: git pull --ff-only FAILED at $real — left unchanged: ${pull_out:0:200}" >&2
      _fail=1
    else
      after="$(git -C "$real" rev-parse HEAD || true)"
      [ "$after" = "$before" ] && echo "[front-door] 999-setup: $real already current (${after:0:12})" \
                               || echo "[front-door] 999-setup: $real ${before:0:12} -> ${after:0:12}"
    fi
    [ -n "$repo" ] || repo="$real"
  done <<FDEOF
$_cands
FDEOF
  if [ -z "$repo" ]; then
    local _clone_dest="$canon"
    [ -e "$_clone_dest" ] && _clone_dest="$canon-clean"
    if [ -e "$_clone_dest" ]; then
      echo "[front-door] 999-setup: no clean checkout and $_clone_dest is occupied — cannot clone" >&2
      return 1
    fi
    command -v git >/dev/null 2>&1 || { echo "[front-door] 999-setup: git missing — cannot clone" >&2; return 1; }
    echo "[front-door] 999-setup: no clean checkout — cloning $_clone_dest (links only; installer never run)"
    if git clone --depth 1 --quiet https://github.com/trevorotts1/999-setup.git "$_clone_dest" 2>&1 | sed 's/^/[front-door]   /'; \
       [ -f "$_clone_dest/AGENT_INSTALL.md" ] && [ -d "$_clone_dest/.git" ]; then
      repo="$(cd "$_clone_dest" && pwd -P)"
    else
      rm -rf "$_clone_dest" 2>/dev/null
      echo "[front-door] 999-setup: clone FAILED — 999 not refreshed this roll" >&2
      return 1
    fi
  fi
  # D06: keep $HOME/999-setup pointing at the persistent checkout (a recreate wipes the link).
  if [ -n "$_proot" ] && [ "$repo" = "$(cd "$canon" 2>/dev/null && pwd -P)" ] \
     && [ ! -e "$HOME/999-setup" ] && [ ! -L "$HOME/999-setup" ]; then
    ln -s "$canon" "$HOME/999-setup" 2>/dev/null && echo "[front-door] 999-setup: linked $HOME/999-setup -> $canon"
  fi
  [ -z "$_untouched" ] || echo "[front-door] 999-setup: UNTOUCHED (owner's work kept):$_untouched — using clean copy $repo for skill links"
  # A box that already runs 9Router NEVER takes the link/installer path below
  # (it replaces ~/.claude/skills/nine-router-setup and can touch the launcher).
  # It gets the 999 installer's `--skills-only` between two checksum snapshots
  # (shared-utils/nine_router_guard.py). Cheap bash-only signals first, so a
  # missing python3/guard file still keeps the box off the link path.
  local _nr_guard _nr_here
  _nr_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  _nr_guard="$_nr_here/nine_router_guard.py"
  if [ -d "$HOME/.9router" ] || [ -f "$HOME/.local/bin/claude-nine" ] \
     || { [ -f "$_nr_guard" ] && python3 "$_nr_guard" detect >/dev/null 2>&1; }; then
    if [ ! -f "$_nr_guard" ] || ! command -v python3 >/dev/null 2>&1; then
      echo "[front-door] 999-setup: 9Router box but the guard module/python3 is missing — skill step NOT run (the full installer is never used here)"
      return 0
    fi
    local _nr_out _nr_rc=0
    _nr_out="$(python3 "$_nr_guard" skills-only --repo "$repo" 2>&1)" || _nr_rc=$?
    printf '%s\n' "$_nr_out" | sed 's/^/[front-door]   /'
    case "$_nr_rc" in
      0) echo "[front-door] 999-setup: 9Router box — skills-only done, checksums MATCH"; return 0 ;;
      4) echo "[front-door] 999-setup: 9Router box — installer predates --skills-only, skill step NOT run"; return 0 ;;
      3) # a router/launcher file changed: tell the roll's runner (labels only), fail loudly
         [ -n "${NINE_ROUTER_GUARD_MARK:-}" ] && printf '%s\n' "$_nr_out" | sed -n 's/^\[9router-guard\] MISMATCH: //p' >> "$NINE_ROUTER_GUARD_MARK" 2>/dev/null
         echo "[front-door] 999-setup: 9Router guard MISMATCH — a router/launcher file changed" >&2; return 3 ;;
      *) echo "[front-door] 999-setup: 9Router skills-only failed (rc=$_nr_rc)" >&2; return 1 ;;
    esac
  fi
  # Link the skills per skill, from the clean checkout, in a bash of their own so
  # the installer's `set -euo pipefail` never leaks here. Only the link
  # functions are taken from setup-macos.sh (entrypoint self-check kept); it is
  # sourced from its own scripts dir so its $0-derived paths resolve (B4), and
  # NINE_SETUP_SCRIPT_DIR carries the real dir for checkouts that honor it.
  local link_script="$repo/.claude/skills/nine-router-setup/scripts/setup-macos.sh"
  if [ ! -f "$link_script" ]; then
    echo "[front-door] 999-setup: installer not found at $link_script — links not re-run" >&2
    return 1
  fi
  command -v bash >/dev/null 2>&1 || { echo "[front-door] 999-setup: no bash on PATH — links not re-run" >&2; return 1; }
  echo "[front-door] 999-setup: linking skills from $repo (per skill)..."
  local out rc=0
  out="$(FRONTDOOR_999_REPO="$repo" bash -c '
    set -euo pipefail
    R="$FRONTDOOR_999_REPO"; D="$R/.claude/skills/nine-router-setup/scripts"; S="$D/setup-macos.sh"
    [ "$(tail -n 1 "$S")" = '"'"'main "$@"'"'"' ] || { echo "installer entrypoint changed: last line of $S is not main" >&2; exit 3; }
    T="$(mktemp)"; trap '"'"'rm -f "$T"'"'"' EXIT
    sed '"'"'$d'"'"' "$S" > "$T"
    cd "$D"; export NINE_SETUP_SCRIPT_DIR="$D"
    . "$T"
    declare -F link_one_skill >/dev/null 2>&1 || { echo "installer has no link_one_skill" >&2; exit 3; }
    REPO_ROOT="$R"; REPO_SKILL_DIR="$R/.claude/skills/nine-router-setup"
    # K1: PRIMARY/ROOTS derive from the (possibly retargeted) HOME exported
    # by frontdoor_update_999 above — never an unpinned live home when a
    # box root pin pointed this step at a copy.
    PRIMARY="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
    # K1: keep the roots in an array — a space-joined ROOTS string word-splits
    # on spaces, so a bound home containing a space (copy-test tmp dirs)
    # broke into bogus roots. Single-word homes behave identically.
    ROOTS_ARR=("$PRIMARY")
    [ -f "$HOME/.claude-nine/settings.json" ] && [ "$HOME/.claude-nine" != "$PRIMARY" ] && ROOTS_ARR+=("$HOME/.claude-nine")
    rc=0
    for root in "${ROOTS_ARR[@]}"; do
      mkdir -p "$root/skills"
      while IFS= read -r s; do
        [ -n "$s" ] || continue
        dst="$root/skills/$s"
        if [ -e "$dst" ] && [ ! -L "$dst" ]; then echo "skill HAND-MANAGED, skipped: $s ($dst)"; continue; fi
        src="$(resolve_skill_source "$s")"
        if [ -z "$src" ]; then echo "skill ERROR: $s: no source in $R" >&2; rc=$((rc + 1)); continue; fi
        [ "$src" != "$dst" ] || continue
        link_one_skill "$src" "$dst" "$s" || rc=$((rc + 1))
      done < <(bundled_skills)
    done
    exit "$rc"' 2>&1)" || rc=$?
  printf '%s\n' "$out" | sed 's/^/[front-door]   /'
  if [ "$rc" -ne 0 ]; then
    echo "[front-door] 999-setup: installer skill step exited $rc" >&2
    return "$rc"
  fi
  [ "$_fail" = 0 ] || { echo "[front-door] 999-setup: links done but a pull failed (see above)" >&2; return 1; }
  echo "[front-door] 999-setup: skill links verified"
  return 0
}
