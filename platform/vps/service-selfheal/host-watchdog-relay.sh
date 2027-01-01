#!/usr/bin/env bash
# ============================================================================
# host-watchdog-relay.sh — the HOST half of the container-rebind handshake.
#
# WHERE THIS RUNS: on the Docker HOST (the machine that can `docker restart`
# the container). It is started by the Big Fleet Roll for the duration of one
# box job, and by an operator by hand:
#
#   bash host-watchdog-relay.sh watch --root /path/to/container/home/.openclaw \
#        --container <docker container name> [--host-watchdog-dir DIR]
#
# It is also armed permanently by install-host-watchdog-cron.sh (ensure mode,
# cron keepalive), so a departments step that runs outside a Big Fleet Roll box
# job (an updater job) is answered instead of refused host-watchdog-no-answer:
#
#   bash host-watchdog-relay.sh ensure --root ... --container ... [--host-watchdog-dir DIR]
#
# WHY IT EXISTS
#   `scripts/oc-atomic-upgrade.sh --rebind-workspaces` INSIDE a container
#   (v1.7.0) stops the gateway on purpose while `openclaw doctor --fix` rebinds
#   moved department workspaces. The host gateway watchdog sees the stopped
#   gateway and `docker restart`s the container, killing doctor (2026-12-06,
#   a client's box). So the rebind asks the host first:
#
#     request  <root>/fleet-refresh/host-watchdog/request   (in the container's
#              HOME as the container sees it, i.e. the path <root> names)
#              "op=pause nonce=<n> epoch=<s> ttl=<s>"  or  "op=release nonce=... ttl=0"
#     ack      <root>/fleet-refresh/host-watchdog/ack
#              "nonce=<n> state=<paused|none|undetermined|released> detail=<text>"
#
#   The rebind only proceeds on `state=paused` or `state=none` with the SAME
#   nonce it wrote. No answer, or undetermined, is a refusal with nothing
#   stopped — an absence it cannot see from inside is not an absence.
#
# WHAT A PAUSE IS
#   One file, <host watchdog dir>/paused, created only when at least one
#   watchdog instance is PROVEN to watch this container: the watchdog line
#   carries OPENCLAW_CONTAINER_NAME=<container>. An instance that cannot be
#   tied to the container is never paused and never counted as paused. The
#   relay removes exactly the pause files IT created, on release, at the
#   request's ttl, on a signal, and when `watch` exits.
#
# CONTRACT
#   * Read-mostly: it writes the ack file and the `paused` file, nothing else.
#   * Never restarts, never edits config, credentials or plists.
#   * Fail-soft: an unreadable watchdog line is `undetermined`, never `none`.
#   * bash 3.2 and 5.x (stock macOS host and Linux host).
#
# Exit codes: 0 = clean end; 1 = usage/argument error; 2 = host prerequisites
# missing (no crontab, no watchdog dir).
# ============================================================================
# Cron and the installer start this with /bin/sh (dash on Debian); it needs bash.
if [ -z "${BASH_VERSION:-}" ] || shopt -qo posix; then exec bash "$0" "$@"; fi
set -uo pipefail

usage() { sed -n '2,51p' "$0"; }

MODE=""
ROOT=""
CONTAINER=""
WD_DIR=""
POLL="${HOST_RELAY_POLL_SECONDS:-1}"
DEADLINE="${HOST_RELAY_MAX_SECONDS:-7200}"      # absolute cap for a `watch` run
STATE=""
NONCE_SEEN=""
CREATED_PAUSE=0
TTL_EPOCH=0
HOST_WATCHDOG_DIR_DEFAULT="$HOME/.openclaw-host-watchdog"

while [ $# -gt 0 ]; do
  case "$1" in
    watch|ensure) MODE="$1"; shift ;;
    --root) ROOT="${2:-}"; shift 2 ;;
    --root=*) ROOT="${1#--root=}"; shift ;;
    --container) CONTAINER="${2:-}"; shift 2 ;;
    --container=*) CONTAINER="${1#--container=}"; shift ;;
    --host-watchdog-dir) WD_DIR="${2:-}"; shift 2 ;;
    --host-watchdog-dir=*) WD_DIR="${1#--host-watchdog-dir=}"; shift ;;
    --help|-h) usage; exit 0 ;;
    *) echo "ERROR: unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

[ -n "$ROOT" ] || { echo "ERROR: --root is required (the container's <oc-root>, i.e. the path that holds fleet-refresh/ inside the container)" >&2; exit 1; }
[ -n "$CONTAINER" ] || { echo "ERROR: --container is required (the running OpenClaw container this relay serves)" >&2; exit 1; }
WD_DIR="${WD_DIR:-${OPENCLAW_HOST_WATCHDOG_DIR:-$HOST_WATCHDOG_DIR_DEFAULT}}"
case "$DEADLINE" in ''|*[!0-9]*) DEADLINE=7200 ;; esac   # 0 = run until killed

REQ_DIR="$ROOT/fleet-refresh/host-watchdog"
REQ="$REQ_DIR/request"
ACK="$REQ_DIR/ack"
if [ "$MODE" = "watch" ]; then
  mkdir -p "$REQ_DIR" 2>/dev/null || { echo "ERROR: cannot create $REQ_DIR" >&2; exit 2; }
fi

ts() { date '+%Y-%m-%d %H:%M:%S'; }
say() { echo "[$(ts)] relay: $*" >&2; }

# ---- Which watchdog instances watch THIS container? ------------------------
# The installer records every instance it arms in
#   <host watchdog dir>/instances/<container>.dir
# exactly one absolute state dir per line. That file is the authority: cron
# lines are shell text, and a state dir under a path with a space (an external
# volume mount with spaces in its name) cannot be read back out of them. A host that was armed by an
# older installer has no file: then, and only then, the cron line is read, and
# any line whose dir cannot be extracted is `undetermined` (never `none`).
container_watchdog_dirs() {
  local f line dir out=""
  f="$WD_DIR/instances/$CONTAINER.dir"
  if [ -f "$f" ]; then
    while IFS= read -r line; do
      case "$line" in /*) printf '%s\n' "$line" ;; esac
    done < "$f" | sort -u
    return 0
  fi
  crontab -l 2>/dev/null | grep -F "gateway-health-watchdog.sh" | grep -F "OPENCLAW_CONTAINER_NAME=$CONTAINER" | while IFS= read -r line; do
    dir="$(printf '%s' "$line" | sed -n 's/.*GATEWAY_WATCHDOG_STATE_DIR=\([^ ]*\).*/\1/p')"
    if [ -z "$dir" ] && ! printf '%s' "$line" | grep -q 'GATEWAY_WATCHDOG_STATE_DIR='; then
      dir="/tmp"          # an instance armed before per-container state dirs existed
    fi
    # A line that names a state dir but whose value cannot be read back (a path
    # with a space) is answered as `undetermined` by the caller, never as `none`.
    if [ -n "$dir" ] && [ ! -d "$dir" ]; then dir="UNDETERMINED"; fi
    printf '%s\n' "${dir:-UNDETERMINED}"
  done | sort -u
}

# ---- One pass over the request file ----------------------------------------
# Reads the request, answers it, maintains the pause files. Prints one line:
# "handled <nonce> <op>" or "idle".
# field <name>: the value of key=value in $body. Split on spaces, then on the
# first '='. No sed word boundaries: BSD sed (a macOS host) has no \b, and this
# relay runs on the operator's own Mac as well as on Linux hosts.
field() {
  printf '%s\n' "$body" | tr ' ' '\n' | awk -v k="$1=" 'index($0,k)==1 {print substr($0,length(k)+1); exit}'
}

PASS_OUT=""
pass_once() {
  PASS_OUT="idle"
  [ -f "$REQ" ] || return 0
  local body op nonce epoch ttl now dirs rc=0
  body="$(cat "$REQ" 2>/dev/null)" || return 0
  op="$(field op)"
  nonce="$(field nonce)"
  epoch="$(field epoch)"
  ttl="$(field ttl)"
  [ -n "$op" ] && [ -n "$nonce" ] || return 0
  # An already-answered nonce is never answered twice (a stale ack would let a
  # second rebind believe it was paused when it was not).
  [ "$nonce" = "$NONCE_SEEN" ] && return 0

  dirs="$(container_watchdog_dirs)"
  case "$op" in
    pause)
      if printf '%s\n' "$dirs" | grep -qx 'UNDETERMINED'; then
        # A watchdog line names this container, but its state dir cannot be read
        # (an instance armed by an older installer, or a path with a space).
        # Nothing is paused and nothing is claimed: the rebind treats it exactly
        # like no answer.
        printf 'nonce=%s state=undetermined detail=a watchdog instance for this container exists but its state dir cannot be read (re-run install-host-watchdog-cron.sh to rewrite it)\n' "$nonce" > "$ACK.tmp" \
          && mv -f "$ACK.tmp" "$ACK"
        STATE="undetermined"
        say "pause $nonce -> undetermined (unreadable instance dir)"
      elif [ -z "$dirs" ]; then
        # No instance is proven to watch this container. That is `none`, not a
        # pause: nothing can restart this container, so the rebind is safe.
        printf 'nonce=%s state=none detail=no host watchdog instance names this container (sources: %s/instances, crontab -l)\n' "$nonce" "$WD_DIR" > "$ACK.tmp" \
          && mv -f "$ACK.tmp" "$ACK"
        STATE="none"
        say "pause $nonce -> none (no watchdog instance names $CONTAINER)"
      else
        while IFS= read -r d; do
          [ -n "$d" ] || continue
          mkdir -p "$d" 2>/dev/null || continue
          # shellcheck disable=SC2064  # deliberate: the file's lifetime is the pause's lifetime
          : > "$d/paused" 2>/dev/null && CREATED_PAUSE=1
        done <<< "$dirs"
        now="$(date +%s)"
        # shellcheck disable=SC2086  # ttl is numeric or empty (guarded above)
        TTL_EPOCH=$(( now + ${ttl:-1800} ))
        printf 'nonce=%s state=paused detail=paused=%s dirs=%s\n' "$nonce" "$CONTAINER" "$(printf '%s' "$dirs" | tr '\n' ' ')" > "$ACK.tmp" \
          && mv -f "$ACK.tmp" "$ACK"
        STATE="paused"
        say "pause $nonce -> paused $(printf '%s' "$dirs" | tr '\n' ' ') (ttl ${ttl:-1800}s, ends at $TTL_EPOCH)"
      fi
      NONCE_SEEN="$nonce"
      ;;
    release)
      local made="$CREATED_PAUSE"      # read BEFORE release_pauses resets it
      release_pauses
      printf 'nonce=%s state=released detail=removed=%s\n' "$nonce" "$made" > "$ACK.tmp" && mv -f "$ACK.tmp" "$ACK"
      STATE="released"
      NONCE_SEEN="$nonce"
      say "release $nonce -> released"
      ;;
    *)
      # An op this relay does not know is never a pause.
      printf 'nonce=%s state=undetermined detail=unknown op:%s\n' "$nonce" "$op" > "$ACK.tmp" && mv -f "$ACK.tmp" "$ACK"
      NONCE_SEEN="$nonce"
      say "unknown op '$op' -> undetermined"
      ;;
  esac
  PASS_OUT="handled $nonce $op"
  return "$rc"
}

# ---- Removing exactly what this relay created ------------------------------
release_pauses() {
  local dirs d
  dirs="$(container_watchdog_dirs)"
  [ -n "$dirs" ] || return 0
  while IFS= read -r d; do
    [ -n "$d" ] || continue
    # Only a pause THIS relay made is removed; an operator's own pause file is
    # left alone (CREATED_PAUSE is set only by a pause this process answered).
    if [ "$CREATED_PAUSE" = "1" ] && [ -f "$d/paused" ]; then rm -f "$d/paused" 2>/dev/null; say "removed $d/paused"; fi
  done <<< "$dirs"
  CREATED_PAUSE=0
  TTL_EPOCH=0
}

# ---- Cleanup on every exit path --------------------------------------------
cleanup() {
  release_pauses
  # A pause we created must not outlive us: if we answered a pause and never
  # got a release, remove it now (the rebind's own receipt says what it did).
  STATE=""
}
trap 'cleanup; say "exit"; exit 0' INT TERM EXIT

# ---- ensure: start ONE detached watcher if none is alive (cron keepalive) ---
ensure_running() {
  local pidf log pid
  mkdir -p "$WD_DIR" 2>/dev/null || { echo "ERROR: cannot create $WD_DIR" >&2; return 2; }
  [ -d "$ROOT" ] || { echo "ERROR: --root is not a directory on this host: $ROOT" >&2; return 2; }
  pidf="$WD_DIR/relay-$CONTAINER.pid"
  log="$WD_DIR/relay-$CONTAINER.log"
  if [ -f "$pidf" ]; then
    pid="$(cat "$pidf" 2>/dev/null)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      if [ ! -r "/proc/$pid/cmdline" ] || tr '\0' ' ' < "/proc/$pid/cmdline" | grep -q 'host-watchdog-relay\.sh'; then
        echo "relay already running for $CONTAINER (pid $pid)"
        return 0
      fi
    fi
  fi
  HOST_RELAY_MAX_SECONDS=0 nohup bash "$0" watch --root "$ROOT" --container "$CONTAINER" \
    --host-watchdog-dir "$WD_DIR" >> "$log" 2>&1 < /dev/null &
  echo $! > "$pidf"
  echo "relay started for $CONTAINER (pid $!, root $ROOT, log $log)"
  return 0
}

# ---- Main -------------------------------------------------------------------
case "$MODE" in
  ensure)
    ensure_running; rc=$?; trap - EXIT; exit "$rc"
    ;;
  watch)
    say "watch root=$ROOT container=$CONTAINER watchdog_dirs=${WD_DIR} deadline=${DEADLINE}s"
    START="$(date +%s)"
    while :; do
      pass_once
      [ "$PASS_OUT" != "idle" ] && say "$PASS_OUT"
      # TTL: a pause whose request named a ttl is removed by the relay exactly at
      # that point, even if the rebind process died without sending `release`.
      if [ "$CREATED_PAUSE" = "1" ] && [ "$TTL_EPOCH" -gt 0 ] && [ "$(date +%s)" -ge "$TTL_EPOCH" ]; then
        say "ttl reached - removing this relay's pause files"
        release_pauses
      fi
      NOW="$(date +%s)"
      if [ "$DEADLINE" -gt 0 ] && [ $(( NOW - START )) -ge "$DEADLINE" ]; then
        say "deadline reached - exiting"; exit 0
      fi
      sleep "$POLL"
    done
    ;;
  *)
    echo "ERROR: unknown mode: $MODE" >&2; exit 1 ;;
esac
