#!/usr/bin/env bash
# Shared read-only platform/topology and path resolution. Bash 3.2 compatible.
# Source this before selecting platform/<mac|vps>/bootstrap.sh. Hosting-provider
# names do not determine an operating system, container, or client directory.

oc_detect_platform() {
  case "$(uname -s)" in
    Darwin) printf '%s\n' mac ;;
    Linux) printf '%s\n' vps ;;
    *) echo "Unsupported onboarding OS: $(uname -s)" >&2; return 1 ;;
  esac
}

# Canonicalize a directory path so two SPELLINGS of one directory compare equal.
# A container image whose /data is a symlink to the node user's home makes
# /data/.openclaw and $HOME/.openclaw the same inode reached by two names; a
# string comparison calls that two installations and aborts the updater.
# Portable on purpose: `cd -P` + `pwd -P` are POSIX builtins that work in bash
# 3.2 and in the minimal shells the Docker images ship. `readlink -f` is GNU
# only (macOS shipped no -f for years) and python3 is not present in every
# image, so both are fallbacks, tried only when the builtin cannot answer.
# Never fails: an unresolvable path is returned unchanged, so a caller can
# always still compare and report what it was handed.
oc_canonical_path() {
  local target resolved
  target="$1"
  resolved=""
  [ -n "$target" ] || return 1
  if [ -d "$target" ]; then
    resolved="$(cd -P -- "$target" 2>/dev/null && pwd -P)" || resolved=""
  fi
  if [ -z "$resolved" ]; then
    resolved="$(readlink -f -- "$target" 2>/dev/null)" || resolved=""
  fi
  if [ -z "$resolved" ] && command -v python3 >/dev/null 2>&1; then
    resolved="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$target" 2>/dev/null)" || resolved=""
  fi
  [ -n "$resolved" ] || resolved="$target"
  case "$resolved" in
    /) ;;
    *) resolved="${resolved%/}" ;;
  esac
  printf '%s\n' "$resolved"
}

# >>> COPY-RUN-GUARD BEGIN (Z23, ZH-023) >>>
# CONFINE A COPIED WORKSPACE TO ITS OWN RESOURCES.
#
# WHY. An "alternate root" run (a copy of a box, a test copy, an operator
# rehearsal) is started by naming a root in OPENCLAW_ROOT / OC_ROOT / OC_CONFIG
# that is not this process's live root. Every path this repo resolves from an
# unset variable still falls back to $HOME/.openclaw, /data/.openclaw or
# $HOME/Downloads -- the LIVE homes. So without a guard a copy run can: write
# the live hooks/ library, rewrite the live scheduled updater, message the live
# client, restart or re-wire the live gateway, and (the converter) read and
# write the live company tree. That is the same class as the historical
# 17-link incident (N29, 2026-07-31): 17 agent workspaces carried
# AGENTS.md/TOOLS.md/USER.md symlinks that the runtime's workspace-root
# boundary guard rejected, so 17 agents silently ran on a 107-char [MISSING]
# stub while every link "existed". Links and absolute paths that point home are
# the same failure shape: they look present and act on the wrong tree.
#
# WHAT THIS BLOCK IS. Four small primitives, all read-only, all Bash 3.2 safe:
#   oc_copy_run_active     true when a GIVEN root differs from the live root
#   oc_copy_run_guard      refuse an unsafe alternate root, BEFORE the first
#                          write or child process; sets OC_COPY_RUN=1 on pass
#   oc_copy_run_revalidate re-prove it immediately before writes
#   oc_copy_run_deny       true when a destination must not be touched
#   oc_copy_run_env        the bounded environment handed to children
#
# The refusal reason names the category, the caller and the action. It never
# echoes a credential value: only path categories travel in the message.

# Every root this box could call live. Existing paths only.
oc_copy_run_live_roots() {
  local _l seen=""
  for _l in "$HOME/.openclaw" /data/.openclaw /home/node/.openclaw /root/.openclaw; do
    [ -n "$_l" ] || continue
    [ -d "$_l" ] || continue
    case " $seen " in *" $_l "*) continue ;; esac
    seen="$seen $_l"
    printf '%s\n' "$(oc_copy_run_realish "$_l" 2>/dev/null || printf '%s' "$_l")"
  done
}

# The GIVEN root, or empty. Empty means a live run and every function here is
# inert, so unpinned behaviour is unchanged.
oc_copy_run_given() {
  printf '%s' "${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
}

# Real path of a path that may not exist yet: resolve the deepest EXISTING
# ancestor and append the rest (B2: "the nearest existing parent of a new
# path"). Always resolves through symlinks in the ancestor, so both sides of a
# comparison agree even when $TMPDIR itself is a symlink (macOS /var ->
# /private/var) -- a half-resolved comparison is how a live path slips a guard.
oc_copy_run_realish() {
  local _p="$1" _tail=""
  [ -n "$_p" ] || return 1
  while [ ! -e "$_p" ] && [ "$_p" != "/" ]; do
    _tail="/$(basename "$_p")$_tail"
    _p="$(dirname "$_p")"
  done
  local _base=""
  if [ -e "$_p" ]; then
    if [ -d "$_p" ]; then
      _base="$( ( cd -P -- "$_p" 2>/dev/null && pwd -P ) 2>/dev/null || printf '%s' "$_p")"
    else
      local _d _b
      _d="$(dirname "$_p")"; _b="$(basename "$_p")"
      _base="$(printf '%s/%s' "$( ( cd -P -- "$_d" 2>/dev/null && pwd -P ) 2>/dev/null || printf '%s' "$_d")" "$_b")"
    fi
  else
    _base="$_p"
  fi
  printf '%s%s' "$_base" "$_tail"
}

# True when a given root is in play AND it is not the live root it resolves to.
oc_copy_run_active() {
  local _g _gr _lr
  _g="$(oc_copy_run_given)"
  [ -n "$_g" ] || return 1
  _gr="$(oc_copy_run_realish "$_g")" || return 1
  case "$_gr" in
    "$(oc_copy_run_realish "$HOME")"|/|"") return 1 ;;   # a live-root spelling; unchanged behaviour
  esac
  while IFS= read -r _lr; do
    [ -n "$_lr" ] || continue
    [ "$(oc_copy_run_realish "$_lr")" = "$_gr" ] && return 1
  done <<EOF
$(oc_copy_run_live_roots)
EOF
  export OC_COPY_RUN=1
  return 0
}

# True when copy-mode rules apply: either a guard already passed this run, or
# a given root is in play right now. Never trusts only the cached variable --
# an operator can export a pin after load.
_oc_copy_mode() {
  [ "${OC_COPY_RUN:-0}" = "1" ] && return 0
  oc_copy_run_active
}

# oc_copy_run_guard <caller> <action>
# 0 = safe (or live run), 1 = refused. Refusal prints ONE redacted line.
oc_copy_run_guard() {
  local _caller="${1:-unknown}" _action="${2:-resolve}"
  local _g _real _lr _lr_real _parent
  _g="$(oc_copy_run_given)"
  [ -n "$_g" ] || return 0     # live run: every default below is intended
  case "$_g" in
    /*) ;;
    *) echo "  [copy-run] REFUSED root-relative: caller=$_caller action=$_action root=$_g (an alternate root must be an absolute path)" >&2
       return 1 ;;
  esac
  _real="$(oc_copy_run_realish "$_g")"
  [ -n "$_real" ] || { echo "  [copy-run] REFUSED root-unresolvable: caller=$_caller action=$_action root=$_g" >&2; return 1; }
  case "$_real" in
    /) echo "  [copy-run] REFUSED root-filesystem-root: caller=$_caller action=$_action root=$_g" >&2; return 1 ;;
    "$(oc_copy_run_realish "$HOME")") echo "  [copy-run] REFUSED root-is-home: caller=$_caller action=$_action root=$_g" >&2; return 1 ;;
  esac
  # LIVE-PIN EXEMPTION (D1): a GIVEN pin naming the live root itself is a live
  # run, not a copy -- operator/docker paths pass OPENCLAW_ROOT=<live root>
  # routinely (vps bootstrap, fleet-refresh, detect-platform exports). Refuse
  # only spellings that land UNDER a live root, never the live root itself.
  while IFS= read -r _lr; do
    [ -n "$_lr" ] || continue
    [ "$(oc_copy_run_realish "$_lr")" = "$_real" ] && { export OC_COPY_RUN=0; return 0; }
  done <<EOF
$(oc_copy_run_live_roots)
EOF
  # THE ESCAPING SYMLINK (QC Z23.1). A spelling that differs from its own
  # resolution is a symlink in play; when that resolution lands on (or under) a
  # live root, the "copy" would write the LIVE tree. Bind mounts and hard
  # spellings of one directory keep realpath == abspath and are left alone.
  if true; then
    while IFS= read -r _lr; do
      [ -n "$_lr" ] || continue
      _lr_real="$(oc_copy_run_realish "$_lr")"
      case "$_real" in
        "$_lr_real"|"$_lr_real"/*)
          echo "  [copy-run] REFUSED root-symlink-to-live: caller=$_caller action=$_action root=$_g -> live root category (a copy root must not resolve into a live installation)" >&2
          return 1 ;;
      esac
    done <<EOF
$(oc_copy_run_live_roots)
EOF
  fi
  # A NON-EXISTENT root is judged by its nearest existing parent for the same
  # escape (a new dir created under a symlinked-to-live parent is the same bug).
  if [ ! -d "$_g" ]; then
    _parent="$(oc_copy_run_realish "$(dirname "$_g")")"
    while IFS= read -r _lr; do
      [ -n "$_lr" ] || continue
      _lr_real="$(oc_copy_run_realish "$_lr")"
      case "$_parent" in
        "$_lr_real"|"$_lr_real"/*)
          echo "  [copy-run] REFUSED root-parent-in-live: caller=$_caller action=$_action root=$_g (nearest existing parent is inside a live root)" >&2
          return 1 ;;
      esac
    done <<EOF
$(oc_copy_run_live_roots)
EOF
  fi
  export OC_COPY_RUN=1
  return 0
}

# Re-prove the root right before a write. A symlink repointed mid-run is the
# one thing the startup check cannot see.
oc_copy_run_revalidate() {
  local _caller="${1:-unknown}" _action="${2:-write}"
  _oc_copy_mode || return 0
  oc_copy_run_guard "$_caller" "$_action"
}

# oc_copy_run_deny <path> [category-out]
# 0 = this destination must NOT be written in copy mode; 1 = allowed.
oc_copy_run_deny() {
  local _p="${1:-}" _lr_real _p_real _home_real
  _oc_copy_mode || return 1
  [ -n "$_p" ] || return 1
  _p_real="$(oc_copy_run_realish "$_p")"
  _home_real="$(oc_copy_run_realish "$HOME")"
  # shared home paths, live credentials, live jobs/sockets, live provider state
  case "$_p_real" in
    "$_home_real/.claude"|"$_home_real/.claude"/*|"$_home_real/Downloads"|"$_home_real/Downloads"/*|"$_home_real/Documents"|"$_home_real/Documents"/*)
      [ -n "${2:-}" ] && eval "$2='shared-home'"; return 0 ;;
  esac
  while IFS= read -r _lr_real; do
    _lr_real="$(oc_copy_run_realish "$_lr_real")"
    [ -n "$_lr_real" ] || continue
    case "$_p_real" in
      "$_lr_real"|"$_lr_real"/*)
        case "$_p_real" in
          "$_lr_real"/secrets|"$_lr_real"/secrets/*|"$_lr_real"/credentials|"$_lr_real"/credentials/*)
            [ -n "${2:-}" ] && eval "$2='live-credentials'" ;;
          "$_lr_real"/state|"$_lr_real"/state/*|"$_lr_real"/*.sqlite|"$_lr_real"/cron*|"$_lr_real"/workspace/.cron-tombstones*)
            [ -n "${2:-}" ] && eval "$2='live-jobs'" ;;
          "$_lr_real"/hooks|"$_lr_real"/hooks/*|"$_lr_real"/sockets|"$_lr_real"/sockets/*|"$_lr_real"/run|"$_lr_real"/run/*)
            [ -n "${2:-}" ] && eval "$2='live-sockets-hooks'" ;;
          *)
            [ -n "${2:-}" ] && eval "$2='live-home'" ;;
        esac
        return 0 ;;
    esac
  done <<EOF
$(oc_copy_run_live_roots)
EOF
  case "$_p_real" in /tmp/openclaw|/tmp/openclaw/*)
    [ -n "${2:-}" ] && eval "$2='live-sockets'" ; return 0 ;;
  esac
  return 1
}

# The bounded environment for children in copy mode: every live-home and
# live-credential pointer is re-pointed at the copy root, and the variables that
# would let a child reach the live gateway are dropped. Nothing is ever
# invented: a variable the caller set explicitly to a copy path is kept.
# Usage:  eval "$(oc_copy_run_env)";  before a child call.
oc_copy_run_env() {
  _oc_copy_mode || return 0
  local _root="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}" _v
  [ -n "$_root" ] || return 0
  printf "export OC_COPY_RUN=1 OC_CONFIG=%q OC_ROOT=%q OPENCLAW_ROOT=%q\n" "$_root" "$_root" "$_root"
  printf "export OPENCLAW_STATE_DIR=%q\n" "$_root"
  printf "export OPENCLAW_CONFIG_PATH=%q\n" "$_root/openclaw.json"
  printf "export OPENCLAW_WORKSPACE_PATH=%q\n" "${OC_WORKSPACE_DEFAULT:-$_root/workspace}"
  # Variables that name a live service or live credential are never inherited.
  for _v in OPENCLAW_GATEWAY_TOKEN OPENCLAW_GATEWAY_URL OPENCLAW_HOME \
            ANTHROPIC_API_KEY OPENAI_API_KEY OPENROUTER_API_KEY GEMINI_API_KEY \
            TELEGRAM_BOT_TOKEN OPERATOR_ESCALATION_CHAT_ID; do
    printf "unset %s\n" "$_v"
  done
  # Log/backup destinations follow the copy, never the live Downloads.
  printf "export OPENCLAW_LOG_DIR=%q\n" "$_root/logs"
  printf "export OC_BACKUPS=%q OC_INSTALL_LOG_DIR=%q\n" "$_root/backups" "$_root/logs/install"
}
# <<< COPY-RUN-GUARD END <<<

# True when <dir> is a mount point. Needs util-linux `mountpoint` (absent on
# macOS, where it simply answers false).
oc_is_mount() {
  [ -d "$1" ] && command -v mountpoint >/dev/null 2>&1 && mountpoint -q "$1"
}

# ONE rule for "where does durable data live" (D04/D05/D06). On Contabo the node
# user's $HOME is the container image's throwaway layer and only the OpenClaw
# root (~/.openclaw) is a mounted volume, so ~/Downloads, ~/999-setup and the
# like vanish on every recreate. Prints the OpenClaw root when it is a mount and
# $HOME is not (Linux only); prints nothing and returns 1 everywhere else (Mac,
# Hostinger where $HOME=/data is itself the volume, a bare VPS). Callers then use
#   <root>/openclaw-master-files   <root>/backups   <root>/persist-home/999-setup
# Same rule as shared-utils/detect_platform.py _home_master_files().
oc_persist_root() {
  local root="${1:-${OPENCLAW_ROOT:-$HOME/.openclaw}}"
  [ "$(uname -s)" = Linux ] || return 1
  oc_is_mount "$root" || return 1
  oc_is_mount "$HOME" && return 1
  printf '%s' "${root%/}"
}

oc_container_marked() {
  [[ -f /.dockerenv || -f /run/.containerenv ]] && return 0
  [[ -r /proc/1/cgroup ]] && grep -qE '(^|/)(docker|kubepods|libpod)(/|[-.])' /proc/1/cgroup && return 0
  return 1
}

# K3 box-root pin: retarget a config-declared workspace path under the bound
# root when a root was GIVEN and the path escapes it. A copied openclaw.json
# names the LIVE clawd (the operator home's clawd dir); a pinned copy run must never
# resolve there (mac3: seeded the live .onboarding-state.json). Copy layouts
# (TEST-COPIES.md): the live clawd workspace copy sits at <root>/clawd, with
# <root>/.openclaw/../clawd the same dir when the root is <home>/.openclaw.
# Candidates, in order: literal <root>/<basename>, <bound-home>/<basename>,
# <root>/workspace, <bound-home>/.openclaw/workspace. The first EXISTING
# candidate wins; a workspace-shaped candidate (AGENTS.md) beats a bare dir.
# No candidate exists: prints nothing, returns 1 — the caller skips loudly.
# Unpinned (no given root): prints the path unchanged, exactly as before.
# $2 is the given root ("" = none given).
oc_retarget_workspace() {
  local path root bound base cand best best_score score
  path="${1%/}"
  root="${2:-}"
  [ -n "$root" ] || { printf '%s' "$path"; return 0; }
  bound="$root"
  case "$root" in */.openclaw) bound="${root%/.openclaw}" ;; esac
  # Canonical containment, not string: a spelling inside the root can
  # symlink out to the live HOME (and a candidate can symlink back).
  local _root_c _bound_c _path_c
  _root_c="$(oc_canonical_path "$root")"
  _bound_c="$(oc_canonical_path "$bound")"
  _path_c="$(oc_canonical_path "$path")"
  case "$_path_c" in
    "$_root_c"|"$_root_c"/*) printf '%s' "$path"; return 0 ;;
  esac
  if [ -n "$bound" ]; then
    case "$_path_c" in
      "$_bound_c"|"$_bound_c"/*) printf '%s' "$path"; return 0 ;;
    esac
  fi
  base="$(basename "$path")"
  best=""; best_score=-1
  local _tails=""
  case "$path" in
    */departments/*) _tails="departments/${path##*/departments/}" ;;
  esac
  local _home_c
  _home_c="$(oc_canonical_path "$HOME")"
  for cand in "$root/$base" "$bound/$base" "$root/workspace" "$bound/.openclaw/workspace"; do
    [ -n "$cand" ] || continue
    [ -d "$cand" ] || continue
    # Candidate must live under the bound home canonically (sibling clawd
    # copy counts) and never canonically inside the live HOME -- a symlink
    # candidate pointing back at live must not win.
    local _cand_c
    _cand_c="$(oc_canonical_path "$cand")"
    case "$_cand_c" in
      "$_bound_c"|"$_bound_c"/*) ;;
      *) continue ;;
    esac
    case "$_cand_c" in
      "$_home_c"|"$_home_c"/*) continue ;;
    esac
    score=0
    [ -f "$cand/AGENTS.md" ] && score=1
    if [ "$score" -gt "$best_score" ]; then best="$cand"; best_score="$score"; fi
  done
  # Suffix preservation for department-shaped paths (…/departments/<dept>).
  if [ -n "$_tails" ]; then
    for cand in "$root/$_tails" "$bound/$_tails" "$root/clawd/$_tails" "$bound/clawd/$_tails"; do
      [ -n "$cand" ] || continue
      [ -d "$cand" ] || continue
      local _cand_c2
      _cand_c2="$(oc_canonical_path "$cand")"
      case "$_cand_c2" in
        "$_bound_c"|"$_bound_c"/*) ;;
        *) continue ;;
      esac
      case "$_cand_c2" in
        "$_home_c"|"$_home_c"/*) continue ;;
      esac
      score=0
      [ -f "$cand/AGENTS.md" ] && score=1
      if [ "$score" -gt "$best_score" ]; then best="$cand"; best_score="$score"; fi
    done
  fi
  [ -n "$best" ] || return 1
  printf '%s' "$best"
}

oc_runtime_topology() {
  if [[ "$(uname -s)" == Linux ]] && oc_container_marked; then
    printf '%s\n' container
  else
    printf '%s\n' native
  fi
}

oc_set_platform_paths() {
  local detected root workspace configured home_canonical data_canonical
  detected="$(oc_detect_platform)" || return 1
  if [[ -n "${OPENCLAW_PLATFORM:-}" && "${OPENCLAW_PLATFORM}" != "$detected" ]]; then
    echo "OPENCLAW_PLATFORM=${OPENCLAW_PLATFORM} conflicts with the actual OS ($detected)." >&2
    return 1
  fi
  OC_PLATFORM="$detected"
  OPENCLAW_PLATFORM="$detected"
  OPENCLAW_RUNTIME_TOPOLOGY="$(oc_runtime_topology)"
  root="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  if [[ -z "$root" ]]; then
    # Preserve an existing /data installation on Linux, but an unrelated /data
    # directory on a native VPS is not evidence of Docker or client ownership.
    root="$HOME/.openclaw"
    if [[ "$detected" == vps && -d /data/.openclaw ]]; then
      root=/data/.openclaw
      if [[ -d "$HOME/.openclaw" && "$HOME/.openclaw" != /data/.openclaw ]]; then
        # Two names can be one directory. Resolve both before deciding, and
        # abort only when they are genuinely separate installations.
        home_canonical="$(oc_canonical_path "$HOME/.openclaw")"
        data_canonical="$(oc_canonical_path /data/.openclaw)"
        if [[ "$home_canonical" == "$data_canonical" ]]; then
          echo "One OpenClaw root reached by two paths: $HOME/.openclaw and /data/.openclaw both resolve to $home_canonical." >&2
          echo "Using $HOME/.openclaw; no OPENCLAW_ROOT is needed." >&2
          root="$HOME/.openclaw"
        else
          echo "Two OpenClaw roots exist; set OPENCLAW_ROOT to the intended client installation." >&2
          echo "  $HOME/.openclaw resolves to $home_canonical" >&2
          echo "  /data/.openclaw resolves to $data_canonical" >&2
          return 1
        fi
      fi
    elif [[ "$detected" == vps && "$OPENCLAW_RUNTIME_TOPOLOGY" == container && -d /data && ! -d "$HOME/.openclaw" ]]; then
      root=/data/.openclaw
    fi
  fi
  case "$root" in /*) ;; *) echo "OPENCLAW_ROOT must be an absolute path." >&2; return 1 ;; esac
  root="${root%/}"
  [[ -n "$root" && "$root" != / ]] || { echo "OpenClaw root cannot be the filesystem root." >&2; return 1; }
  if [[ -n "${OPENCLAW_WORKSPACE_PATH:-}" && -n "${OPENCLAW_WORKSPACE_ROOT:-}" && "${OPENCLAW_WORKSPACE_PATH%/}" != "${OPENCLAW_WORKSPACE_ROOT%/}" ]]; then
    echo "OPENCLAW_WORKSPACE_PATH and OPENCLAW_WORKSPACE_ROOT conflict." >&2
    return 1
  fi
  workspace="${OPENCLAW_WORKSPACE_PATH:-${OPENCLAW_WORKSPACE_ROOT:-}}"
  if [[ -z "$workspace" && -f "$root/openclaw.json" ]] && command -v python3 >/dev/null 2>&1; then
    configured="$(python3 - "$root/openclaw.json" <<'PY'
import json, os, sys
try:
    data = json.load(open(sys.argv[1]))
    value = data.get('agents', {}).get('defaults', {}).get('workspace', '')
    if isinstance(value, str) and value.strip():
        print(os.path.expanduser(value.strip()))
except (OSError, ValueError, AttributeError):
    sys.exit(1)
PY
)" || { echo "Cannot read the configured client workspace; refusing a replacement default." >&2; return 1; }
    workspace="$configured"
  fi
  workspace="${workspace:-$root/workspace}"
  case "$workspace" in /*) ;; *) echo "The client workspace must be an absolute path." >&2; return 1 ;; esac
  # K3: a GIVEN root pins the workspace too. The configured path normally
  # names the live home's clawd; under a pin whose home differs from $HOME
  # it must retarget to the copy equivalent or fail loud (never follow live).
  if [[ -n "${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}" ]]; then
    # K3 fires only under a GIVEN root whose bound home differs from $HOME
    # (a foreign copy pin). On a live box (bound home == $HOME) the
    # configured workspace is honoured as before, wherever it lives.
    # An explicit OPENCLAW_WORKSPACE_PATH / OPENCLAW_WORKSPACE_ROOT pin is
    # caller intent (same authority as the root pin) and is preserved
    # verbatim -- unless it canonically names a path inside the live
    # $HOME while the root pin binds a foreign home: under a foreign pin
    # a pin that resolves into the live home is the mac3 seeded-live
    # shape, so it retargets or refuses like a copied-config path.
    # Retarget or refusal below therefore stays scoped to paths escaping
    # a foreign pin -- never to external explicit pins or live-box configs.
    local _given_root="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
    _given_root="${_given_root%/}"
    local _ws_canon _root_canon
    _ws_canon="$(oc_canonical_path "$workspace")"
    _root_canon="$(oc_canonical_path "$_given_root")"
    case "$_ws_canon" in
      "$_root_canon"|"$_root_canon"/*) : ;;
      *)
        local _bound_home="$_given_root"
        case "$_given_root" in */.openclaw) _bound_home="${_given_root%/.openclaw}" ;; esac
        local _bound_canon _home_canon
        _bound_canon="$(oc_canonical_path "$_bound_home")"
        _home_canon="$(oc_canonical_path "$HOME")"
        if [ -n "${OPENCLAW_WORKSPACE_PATH:-${OPENCLAW_WORKSPACE_ROOT:-}}" ]; then
          # Explicit pin: preserved verbatim except the foreign-pin
          # live-home shape above -- external pins stay caller intent.
          case "$_ws_canon" in
            "$_home_canon"|"$_home_canon"/*)
              if [ "$_bound_canon" = "$_home_canon" ]; then :; else
                local _retargeted
                if _retargeted="$(oc_retarget_workspace "$workspace" "$_given_root")"; then
                  echo "  [workspace] pinned workspace retarget: $workspace -> $_retargeted (box root pin $_given_root; bound home $_bound_home differs from HOME $HOME)" >&2
                  workspace="$_retargeted"
                else
                  echo "  [workspace] pinned workspace $workspace is outside bound home $_bound_home with no copy equivalent under $_given_root -- REFUSING to follow it (K3 pin containment)" >&2
                  return 1
                fi
              fi
              ;;
          esac
        elif [ "$_bound_canon" = "$_home_canon" ]; then
          : # Live box: configured workspace honoured wherever it lives.
        else
        case "$_ws_canon" in
          "$_bound_canon"|"$_bound_canon"/*)
            # Inside the bound home but outside the root: legit company-tree
            # layout (~/clawd beside ~/.openclaw). Only retarget when that
            # home is NOT the process HOME (a foreign copy pin).
            if [ "$_bound_canon" != "$_home_canon" ]; then
              local _retargeted
              if _retargeted="$(oc_retarget_workspace "$workspace" "$_given_root")"; then
                echo "  [workspace] pinned workspace retarget: $workspace -> $_retargeted (box root pin $_given_root; bound home $_bound_home differs from HOME $HOME)" >&2
                workspace="$_retargeted"
              else
                echo "  [workspace] pinned workspace $workspace is outside bound home $_bound_home with no copy equivalent under $_given_root -- REFUSING to follow it (K3 pin containment)" >&2
                return 1
              fi
            fi
            ;;
          *)
            local _retargeted
            if _retargeted="$(oc_retarget_workspace "$workspace" "$_given_root")"; then
              echo "  [workspace] pinned workspace retarget: $workspace -> $_retargeted (box root pin $_given_root; bound home $_bound_home differs from HOME $HOME)" >&2
              workspace="$_retargeted"
            else
              echo "  [workspace] pinned workspace $workspace is outside bound home $_bound_home with no copy equivalent under $_given_root -- REFUSING to follow it (K3 pin containment)" >&2
              return 1
            fi
            ;;
        esac
        fi
        ;;
    esac
  fi
  OC_CONFIG="$root"
  OC_ROOT="$root"
  OPENCLAW_ROOT="$root"
  OC_WORKSPACE_DEFAULT="${workspace%/}"
  OPENCLAW_WORKSPACE_PATH="$OC_WORKSPACE_DEFAULT"
  OPENCLAW_WORKSPACE_ROOT="$OC_WORKSPACE_DEFAULT"
  OC_JSON="$root/openclaw.json"
  OC_SECRETS_ENV="$root/secrets/.env"
  OC_CREDENTIALS="$root/credentials"
  OC_AGENTS="$root/agents"
  OC_SKILLS_DIR="$root/skills"
  OC_LOGS="$root/logs"
  OC_AUTH_PROFILES="$root/agents/main/agent/auth-profiles.json"
  OC_LEGACY_CLAWD="$HOME/clawd"
  if [[ "$detected" == mac ]]; then
    OC_DOWNLOADS="$HOME/Downloads"
    OC_BACKUPS="$HOME/Downloads/openclaw-backups"
    OC_INSTALL_LOG_DIR="$OC_BACKUPS/install-logs"
    if _oc_copy_mode; then
      OC_BACKUPS="$root/backups"
      OC_INSTALL_LOG_DIR="$root/logs/install"
    fi
  else
    OC_DOWNLOADS="${root%/*}/Downloads"
    # Contabo: the volume is the OpenClaw root, not $HOME (D04), so the master
    # files folder ($OC_DOWNLOADS/openclaw-master-files) lives at <root>/openclaw-master-files.
    oc_persist_root "$root" >/dev/null && OC_DOWNLOADS="$root"
    OC_BACKUPS="$root/backups"
    OC_INSTALL_LOG_DIR="$root/logs/install"
  fi
  export OPENCLAW_PLATFORM OPENCLAW_RUNTIME_TOPOLOGY OPENCLAW_ROOT
  export OC_CONFIG OC_ROOT OC_SKILLS_DIR OC_WORKSPACE_DEFAULT OC_JSON OC_BACKUPS OC_INSTALL_LOG_DIR OC_DOWNLOADS
  export OPENCLAW_WORKSPACE_PATH OPENCLAW_WORKSPACE_ROOT
}

# >>> OC-ONE-PYTHON BEGIN (v27.1.80) >>>
# ONE canonical Python interpreter per box. Every installer, skill wire script
# and agent instruction that installs a Python package or creates a venv goes
# through these functions; scripts/ci/one-python-guard.py fails CI on any
# install site outside this block. Bash 3.2 compatible.
#
# WHY: installers said bare `python3`, `pip3`, `uv` or `python3 -m venv` and let
# PATH decide. On a Hostinger container `docker exec` puts Homebrew python 3.14
# first while the gateway (the agent) runs Debian /usr/bin/python3 (3.13), so
# every box grew two or three user-package trees and venvs on two interpreters.
#
# Resolution (oc_python prints ONE absolute path, never consults PATH order on
# Linux unless the image has no /usr/bin/python3):
#   OC_PYTHON (env)  honoured when executable; on Linux refused when Homebrew.
#   Linux (VPS / Docker / Contabo / native): realpath of /usr/bin/python3
#     (Debian image: /usr/bin/python3.13). If absent: the stamp, then the first
#     NON-Homebrew python3 on PATH. Never a Homebrew/Linuxbrew python, even when
#     Homebrew is first on PATH.
#   macOS: `command -v python3`, exactly the resolution every Mac installer used
#     before this block (Mac boxes are unchanged).
# The answer is recorded in <openclaw root>/.oc-python by oc_python_record_stamp
# (install.sh and update-skills.sh call it) so skills, docs and the agent read
# the same answer and an image that changes its Python is reported, not silent.
#
# Installs:
#   oc_pip_install <pip args...>  "<canonical> -m pip install --user ..."; when
#     the interpreter carries the PEP 668 EXTERNALLY-MANAGED marker (Debian's
#     python, a Homebrew python on a Mac) --break-system-packages is added, ONLY
#     together with --user (writes go to the user site, never /usr or Homebrew's
#     own site-packages). A venv interpreter installs into its own venv. On Linux
#     without an NVIDIA GPU, torch / torchvision / torchaudio (and openai-whisper's
#     torch), also when named in a -r requirements file, come from the CPU-only
#     index: no nvidia-* / CUDA wheels.
#   oc_venv <dir>  creates (or repairs a hollow) venv on the canonical python:
#     `uv venv --python <canonical> --seed` (Debian's 3.13 has no ensurepip, so
#     `-m venv` makes hollow venvs there), `-m venv` only when ensurepip exists,
#     and a loud failure otherwise. A healthy existing venv is left untouched; a
#     venv that has packages but no pip (a uv-managed venv) only gets pip seeded
#     into it with its OWN interpreter, never rebuilt.
#   oc_skill_venv <dir>  a PER-SKILL venv pinned to the canonical python (pin file
#     <dir>/.oc-base-python = "<path> <major.minor>"): rebuilt on the canonical
#     python when python3 moves (path or major.minor changed) or the venv is
#     unusable; a venv from before the pin is adopted when it runs the same
#     version. The old venv is put back if the rebuild fails.
#   oc_uv_tool_install <args...>  `uv tool install --python <canonical> ...`.
# OC_UV pins the uv binary (empty = search PATH and the usual install paths).
# Test seams (never set on a box): _OC_PY_SYSTEM (default /usr/bin/python3),
# _OC_PY_DEV (default /dev).

OC_TORCH_CPU_INDEX="${OC_TORCH_CPU_INDEX:-https://download.pytorch.org/whl/cpu}"

oc_python_is_homebrew() {   # oc_python_is_homebrew <path>: 0 when it is a Homebrew/Linuxbrew python
  local p="$1" r=""
  [ -n "$p" ] || return 1
  r="$(readlink -f -- "$p" 2>/dev/null || true)"
  case "$p:$r" in
    *linuxbrew*|*/Homebrew/*|*/homebrew/*|*/Cellar/*|*/opt/python@*) return 0 ;;
  esac
  return 1
}

oc_python_root() {   # the OpenClaw root the stamp lives in
  local root="${OPENCLAW_ROOT:-${OC_ROOT:-${OC_CONFIG:-}}}"
  if [ -z "$root" ]; then
    root="$HOME/.openclaw"
    if [ "$(uname -s)" = Linux ] && [ -d /data/.openclaw ] && [ ! -d "$HOME/.openclaw" ]; then
      root=/data/.openclaw
    fi
  fi
  printf '%s' "${root%/}"
}

oc_python_stamp_path() { printf '%s/.oc-python' "$(oc_python_root)"; }

oc_python_stamp_read() {   # prints the recorded interpreter (first line), rc 1 when none
  local f v=""
  f="$(oc_python_stamp_path)"
  [ -f "$f" ] || return 1
  IFS= read -r v < "$f" || true
  [ -n "$v" ] || return 1
  printf '%s' "$v"
}

oc_python() {
  local plat cand real d IFS_SAVE
  plat="$(oc_detect_platform 2>/dev/null)" || plat=""
  if [ -n "${OC_PYTHON:-}" ]; then
    if [ ! -x "$OC_PYTHON" ]; then
      echo "one-python: OC_PYTHON=$OC_PYTHON is not executable; ignoring it" >&2
    elif [ "$plat" = vps ] && oc_python_is_homebrew "$OC_PYTHON"; then
      echo "one-python: OC_PYTHON=$OC_PYTHON is a Homebrew python; refused on Linux" >&2
    else
      printf '%s' "$OC_PYTHON"; return 0
    fi
  fi
  if [ "$plat" = mac ]; then
    command -v python3 2>/dev/null || { echo "one-python: no python3 on PATH" >&2; return 1; }
    return 0
  fi
  # Linux: the image's own interpreter, by absolute path, never PATH order.
  cand="${_OC_PY_SYSTEM:-/usr/bin/python3}"
  if [ -x "$cand" ]; then
    real="$(readlink -f -- "$cand" 2>/dev/null || true)"
    [ -n "$real" ] && [ -x "$real" ] || real="$cand"
    if ! oc_python_is_homebrew "$real"; then printf '%s' "$real"; return 0; fi
  fi
  cand="$(oc_python_stamp_read 2>/dev/null || true)"
  if [ -n "$cand" ] && [ -x "$cand" ] && ! oc_python_is_homebrew "$cand"; then
    printf '%s' "$cand"; return 0
  fi
  IFS_SAVE="$IFS"; IFS=:
  for d in $PATH; do
    [ -n "$d" ] && [ -x "$d/python3" ] || continue
    oc_python_is_homebrew "$d/python3" && continue
    IFS="$IFS_SAVE"; printf '%s' "$d/python3"; return 0
  done
  IFS="$IFS_SAVE"
  echo "one-python: no non-Homebrew python3 found (looked at ${_OC_PY_SYSTEM:-/usr/bin/python3}, the .oc-python stamp and PATH)" >&2
  return 1
}

oc_python_record_stamp() {   # write <root>/.oc-python; reports a changed interpreter
  local py root f old=""
  py="$(oc_python)" || return 1
  root="$(oc_python_root)"
  [ -d "$root" ] || { echo "one-python: OpenClaw root $root missing; stamp not written" >&2; return 1; }
  f="$root/.oc-python"
  old="$(oc_python_stamp_read 2>/dev/null || true)"
  if [ "$old" = "$py" ]; then return 0; fi
  if printf '%s\n' "$py" > "$f.tmp.$$" && mv -f "$f.tmp.$$" "$f"; then
    if [ -n "$old" ]; then
      echo "one-python: canonical interpreter CHANGED $old -> $py (packages installed for $old are not visible to $py; reinstall them with oc_pip_install)" >&2
    else
      echo "one-python: canonical interpreter recorded: $py ($f)"
    fi
    return 0
  fi
  rm -f "$f.tmp.$$" 2>/dev/null
  echo "one-python: could not write $f" >&2
  return 1
}

oc_python_is_venv() {   # 0 when <py> runs inside a virtual environment
  "$1" -c 'import sys; sys.exit(0 if sys.prefix != sys.base_prefix else 1)' >/dev/null 2>&1
}

oc_python_externally_managed() {   # 0 when <py> carries the PEP 668 marker
  "$1" -c 'import os, sys, sysconfig
sys.exit(0 if os.path.isfile(os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED")) else 1)' >/dev/null 2>&1
}

oc_has_nvidia_gpu() {
  local dev="${_OC_PY_DEV:-/dev}"
  [ -e "$dev/nvidia0" ] || [ -e "$dev/nvidiactl" ]
}

oc_uv() {   # prints a uv binary (a Rust binary; brew's uv is fine, brew's python is not)
  local c
  if [ -n "${OC_UV:-}" ]; then   # explicit pin: that binary or nothing
    [ -x "$OC_UV" ] && { printf '%s' "$OC_UV"; return 0; }
    return 1
  fi
  for c in "$(command -v uv 2>/dev/null || true)" "$HOME/.local/bin/uv" /data/.local/bin/uv \
           /data/linuxbrew/.linuxbrew/bin/uv /home/linuxbrew/.linuxbrew/bin/uv \
           /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.cargo/bin/uv"; do
    [ -n "$c" ] && [ -x "$c" ] && { printf '%s' "$c"; return 0; }
  done
  return 1
}

oc_pip() {   # oc_pip <pip args>: pip of the canonical python; `install` goes through oc_pip_install
  if [ "${1:-}" = install ]; then shift; oc_pip_install "$@"; return $?; fi
  local py; py="$(oc_python)" || return 1
  "$py" -m pip "$@"
}

oc_pip_install() {
  local py plat a name skip_next=0 want_torch=0 have_torch="" cpu_specs=() base=() cons="" rc=0 v
  py="$(oc_python)" || return 1
  plat="$(oc_detect_platform 2>/dev/null)" || plat=""
  # A venv interpreter installs into its own venv (--user is invalid there).
  # Otherwise --user, plus the PEP 668 override ONLY when the interpreter carries
  # the EXTERNALLY-MANAGED marker, on any platform (a Homebrew python on a Mac
  # needs it exactly like Debian's does; the Mac installers passed it before).
  base=(--user --disable-pip-version-check)
  if oc_python_is_venv "$py"; then
    base=(--disable-pip-version-check)
  elif oc_python_externally_managed "$py"; then
    base=(--user --break-system-packages --disable-pip-version-check)
  fi
  if [ "$plat" = vps ] && ! oc_has_nvidia_gpu; then
    for a in "$@"; do
      if [ "$skip_next" = req ]; then
        # torch named inside a requirements file counts the same as on the command line
        skip_next=0
        if [ -f "$a" ]; then
          while IFS= read -r v; do
            v="${v%%#*}"; v="$(printf '%s' "$v" | tr -d '[:space:]')"
            name="$(printf '%s' "${v%%[<>=!~;[]*}" | tr '[:upper:]' '[:lower:]')"; name="${name//_/-}"
            case "$name" in
              torch|torchvision|torchaudio) cpu_specs+=("$v"); want_torch=1 ;;
              openai-whisper) want_torch=1 ;;
            esac
          done < "$a"
        fi
        continue
      fi
      if [ "$skip_next" = 1 ]; then skip_next=0; continue; fi
      case "$a" in
        -r|--requirement) skip_next=req; continue ;;
        -c|-e|-i|-f|-t|--constraint|--editable|--index-url|--extra-index-url|--find-links|--target|--prefix|--root|--platform|--python-version)
          skip_next=1; continue ;;
        -*) continue ;;
      esac
      name="$(printf '%s' "${a%%[<>=!~;[ ]*}" | tr '[:upper:]' '[:lower:]')"; name="${name//_/-}"
      case "$name" in
        torch|torchvision|torchaudio) cpu_specs+=("$a"); want_torch=1 ;;
        openai-whisper) want_torch=1 ;;
      esac
    done
    if [ "$want_torch" = 1 ]; then
      have_torch="$("$py" -c 'import importlib.metadata as m; print(m.version("torch"))' 2>/dev/null || true)"
      [ "${#cpu_specs[@]}" -eq 0 ] && [ -z "$have_torch" ] && cpu_specs=(torch)
      if [ "${#cpu_specs[@]}" -gt 0 ]; then
        echo "one-python: no NVIDIA GPU: installing ${cpu_specs[*]} from the CPU-only index ($OC_TORCH_CPU_INDEX)"
        "$py" -m pip install "${base[@]}" --index-url "$OC_TORCH_CPU_INDEX" "${cpu_specs[@]}" || return $?
      fi
      cons="$(mktemp "${TMPDIR:-/tmp}/oc-torch-cpu.XXXXXX")" || return 1
      for name in torch torchvision torchaudio; do
        v="$("$py" -c 'import importlib.metadata as m, sys; print(m.version(sys.argv[1]))' "$name" 2>/dev/null || true)"
        [ -n "$v" ] && printf '%s==%s\n' "$name" "$v" >> "$cons"
      done
    fi
  fi
  if [ -n "$cons" ]; then
    "$py" -m pip install "${base[@]}" -c "$cons" "$@" || rc=$?
    rm -f "$cons"
    return $rc
  fi
  "$py" -m pip install "${base[@]}" "$@"
}

oc_venv() {   # oc_venv <dir>: a venv on the canonical python with pip in it
  local dir="${1:-}" py uv
  [ -n "$dir" ] || { echo "one-python: oc_venv needs a directory" >&2; return 1; }
  if [ -x "$dir/bin/python" ] && "$dir/bin/python" -m pip --version >/dev/null 2>&1; then
    return 0
  fi
  if [ -x "$dir/bin/python" ] && "$dir/bin/python" -c 'import os, sys, sysconfig
d = sysconfig.get_paths()["purelib"]
seed = ("pip", "setuptools", "wheel", "_distutils_hack", "pkg_resources", "__pycache__", "distutils-precedence.pth", "_virtualenv")
names = [n for n in os.listdir(d) if not n.split("-")[0].lower().startswith(seed)] if os.path.isdir(d) else []
sys.exit(0 if names else 1)' >/dev/null 2>&1; then
    # Not hollow: it holds packages, it just has no pip (a uv-managed venv).
    # Seed pip with the venv's OWN interpreter; never re-point or rebuild it.
    if uv="$(oc_uv)"; then
      UV_PYTHON_DOWNLOADS=never "$uv" pip install --python "$dir/bin/python" pip >&2 || return $?
    else
      "$dir/bin/python" -m ensurepip >&2 || { echo "one-python: $dir has packages but no pip, and neither uv nor ensurepip can add it" >&2; return 1; }
    fi
    "$dir/bin/python" -m pip --version >/dev/null 2>&1 || { echo "one-python: could not seed pip into $dir" >&2; return 1; }
    return 0
  fi
  py="$(oc_python)" || return 1
  if ! oc_uv >/dev/null && ! "$py" -c 'import ensurepip' >/dev/null 2>&1; then
    # Debian's python has no ensurepip: bootstrap uv (a static binary from PyPI)
    # into the canonical user site, so the next step never makes a hollow venv.
    echo "one-python: $py has no ensurepip and no uv is installed; installing uv into the user site" >&2
    oc_pip_install --quiet uv >&2 || true
  fi
  if uv="$(oc_uv)"; then
    if [ -e "$dir" ]; then
      UV_PYTHON_DOWNLOADS=never "$uv" venv --python "$py" --seed --allow-existing "$dir" >&2 || return $?
    else
      UV_PYTHON_DOWNLOADS=never "$uv" venv --python "$py" --seed "$dir" >&2 || return $?
    fi
  elif "$py" -c 'import ensurepip' >/dev/null 2>&1; then
    "$py" -m venv "$dir" >&2 || return $?
  else
    echo "one-python: cannot create $dir: no uv binary and $py has no ensurepip (would be a hollow venv). Install uv, then re-run." >&2
    return 1
  fi
  if ! "$dir/bin/python" -m pip --version >/dev/null 2>&1; then
    echo "one-python: venv at $dir has no working pip after creation" >&2
    return 1
  fi
}

oc_skill_venv() {   # oc_skill_venv <dir>: per-skill venv PINNED to the canonical python; rebuilt when python3 moves
  # oc_venv deliberately never re-points an existing venv. A per-skill venv
  # must follow the box's python: when the canonical interpreter (path or
  # major.minor) is not the one the venv was built for, packages installed for
  # the old python are invisible to the new one, so the venv is rebuilt on the
  # canonical python. The pin lives in <dir>/.oc-base-python ("<path> <X.Y>").
  local dir="${1:-}" py ver want pin cur="" have="" old=""
  [ -n "$dir" ] || { echo "one-python: oc_skill_venv needs a directory" >&2; return 1; }
  py="$(oc_python)" || { echo "one-python: no canonical python3 for skill venv $dir" >&2; return 1; }
  ver="$("$py" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
  [ -n "$ver" ] || { echo "one-python: $py did not report its python version; cannot pin $dir" >&2; return 1; }
  want="$py $ver"
  pin="$dir/.oc-base-python"
  [ -f "$pin" ] && IFS= read -r cur < "$pin" || true
  if [ "$cur" = "$want" ]; then
    # Same interpreter as when the venv was built: healthy is a no-op, hollow /
    # pip-less is repaired in place by oc_venv; anything else falls through to a rebuild.
    if oc_venv "$dir" && [ -x "$dir/bin/python" ] && "$dir/bin/python" -m pip --version >/dev/null 2>&1; then
      return 0
    fi
  elif [ -e "$dir" ] && [ -x "$dir/bin/python" ] && [ -z "$cur" ] \
       && "$dir/bin/python" -m pip --version >/dev/null 2>&1; then
    # A venv from before this pin existed: adopt it when it runs the same version.
    have="$("$dir/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
    if [ "$have" = "$ver" ]; then
      printf '%s\n' "$want" > "$pin.tmp.$$" && mv -f "$pin.tmp.$$" "$pin" || return 1
      return 0
    fi
  fi
  if [ -e "$dir" ]; then
    if [ "$cur" = "$want" ]; then
      echo "one-python: skill venv $dir is unusable with $want — rebuilding it" >&2
    else
      echo "one-python: skill venv $dir was built for ${cur:-python ${have:-unknown}}; python3 is now $want — rebuilding it" >&2
    fi
    old="$dir.rebuild.$$"
    mv "$dir" "$old" 2>/dev/null || { echo "one-python: cannot move $dir aside to rebuild it" >&2; return 1; }
  fi
  if oc_venv "$dir" && [ -x "$dir/bin/python" ] && "$dir/bin/python" -m pip --version >/dev/null 2>&1; then
    [ -n "$old" ] && rm -rf "$old" 2>/dev/null
    printf '%s\n' "$want" > "$pin.tmp.$$" && mv -f "$pin.tmp.$$" "$pin" || return 1
    return 0
  fi
  if [ -n "$old" ] && [ -e "$old" ]; then      # rebuild failed: put the previous venv back
    rm -rf "$dir" 2>/dev/null
    mv "$old" "$dir" 2>/dev/null || true
  fi
  echo "one-python: could not build skill venv $dir on $py" >&2
  return 1
}

oc_venv_repair_scripts() {   # regenerate activate/scripts of a relocated venv in place (no pip, no network)
  local dir="${1:-}"
  [ -n "$dir" ] && [ -x "$dir/bin/python" ] || return 1
  "$dir/bin/python" -m venv --without-pip "$dir"
}

oc_uv_tool_install() {   # oc_uv_tool_install <uv tool install args...>
  local py uv
  py="$(oc_python)" || return 1
  uv="$(oc_uv)" || { echo "one-python: uv not found; cannot uv tool install $*" >&2; return 1; }
  UV_PYTHON_DOWNLOADS=never "$uv" tool install --python "$py" "$@"
}
# <<< OC-ONE-PYTHON END <<<
