#!/usr/bin/env bash
# install-host-watchdog-cron.sh
# VPS HOST-side installer for the OpenClaw gateway-health watchdog.
#
# WHERE THIS RUNS: on the Docker HOST — NOT inside the container.
#   The watchdog must reach the Docker socket to `docker restart` a hung
#   container, which is impossible from inside the container. install.sh re-execs
#   INTO the container (platform/vps/bootstrap.sh §1), so install.sh can never
#   install this — the operator runs it once, by hand, on the host.
#
# WHAT IT DOES (idempotent):
#   1. Resolves the REAL gateway port for THIS host before doing anything: the
#      host has no `openclaw` CLI and the cron env has no PORT, so the watchdog
#      alone would fall through to its 18789 last-resort default. Here — where
#      docker IS available — it asks the container directly
#      (`docker exec <container> openclaw gateway status` / the container's PORT
#      env) and maps that to the host-published port (`docker port <container>`).
#   2. Runs a ONE-SHOT reachability probe over the exact host->container path the
#      cron will use (curl http://127.0.0.1:<resolved-port>/ and /healthz; https with
#      -k when the container's gateway.tls.enabled is true). If the
#      gateway is NOT reachable there, it REFUSES to arm the cron (loud warning +
#      dry-run hint, exits non-zero) — never installs a cron that would mark a
#      HEALTHY container unhealthy and docker-restart it on a loop.
#   3. Only if reachable: copies the box-aware gateway-health-watchdog.sh to a
#      durable host dir and installs a */5 host crontab entry that runs it,
#      FORWARDING the resolved port (GATEWAY_WATCHDOG_PORT + PORT) and the
#      resolved container name so the watchdog probes/acts against the real port
#      and the right container — never the 18789 fallback. On vps-host the
#      watchdog HTTP-probes the gateway and, only after N consecutive fails + a
#      cooldown, `docker restart`s the openclaw container — acting on HEALTH, not
#      just process exit. A HUNG gateway whose PID never dies is invisible to the
#      container's `restart: unless-stopped` policy; this is the belt-and-
#      suspenders that catches exactly that case.
#
# Contract: never edits openclaw config/creds/plists, never runs bare `gws`,
# fail-soft. No sudo required if the host dir + crontab are user-writable.
#
# Env overrides:
#   OPENCLAW_HOST_WATCHDOG_DIR           install + log dir (default ~/.openclaw-host-watchdog)
#   OPENCLAW_HOST_WATCHDOG_INTERVAL_MIN  cron cadence in minutes (default 5)
#   OPENCLAW_CONTAINER_NAME / _USER      target container + exec user (auto-detected)
#   GATEWAY_WATCHDOG_PORT                force the host-reachable gateway port
#                                        (skips auto-resolution; still probed)
#   GATEWAY_WATCHDOG_TLS                 1 = the gateway answers https only
#                                        (gateway.tls.enabled); default: read from the
#                                        container's openclaw.json, forwarded to the cron
#   GATEWAY_WATCHDOG_FAILS / _COOLDOWN / _TIMEOUT  forwarded to the watchdog
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
# The single canonical watchdog ships under the mac self-heal dir (it is box-aware
# and shared by both platforms). Resolve it relative to this script:
#   platform/vps/service-selfheal/  ->  platform/mac/service-selfheal/
SRC_WATCHDOG="$HERE/../../mac/service-selfheal/gateway-health-watchdog.sh"
WATCHDOG_DIR="${OPENCLAW_HOST_WATCHDOG_DIR:-$HOME/.openclaw-host-watchdog}"
DEST_WATCHDOG="$WATCHDOG_DIR/gateway-health-watchdog.sh"
CRON_LOG="$WATCHDOG_DIR/gateway-watchdog-cron.log"
INTERVAL_MIN="${OPENCLAW_HOST_WATCHDOG_INTERVAL_MIN:-5}"
PROBE_TIMEOUT="${GATEWAY_WATCHDOG_TIMEOUT:-5}"
case "$PROBE_TIMEOUT" in ''|*[!0-9]*) PROBE_TIMEOUT=5 ;; esac

# ---- Sanity: must be on the HOST, with docker, not inside the container ------
if [ -d /data/.openclaw ] && ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: this looks like INSIDE the OpenClaw container (/data/.openclaw present," >&2
  echo "       no docker CLI). The host watchdog must run on the Docker HOST so it can" >&2
  echo "       'docker restart' a hung container. Re-run on the host." >&2
  exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: docker CLI not found on PATH. This installer is for the Docker HOST." >&2
  echo "       (On a Mac use ../mac/service-selfheal/install-service-remediate.sh.)" >&2
  exit 1
fi
if [ ! -f "$SRC_WATCHDOG" ]; then
  echo "ERROR: watchdog source not found at $SRC_WATCHDOG" >&2
  echo "       Run this from a checkout of trevorotts1/openclaw-onboarding so the" >&2
  echo "       box-aware watchdog (platform/mac/service-selfheal/gateway-health-watchdog.sh)" >&2
  echo "       is present in the tree." >&2
  exit 1
fi
if ! command -v crontab >/dev/null 2>&1; then
  echo "ERROR: crontab not found. Install cron (e.g. apt-get install -y cron) and retry." >&2
  exit 1
fi
if ! command -v curl >/dev/null 2>&1; then
  echo "ERROR: curl not found. It is required for the pre-arm reachability probe." >&2
  exit 1
fi

# ---- Resolve the target container (mirror bootstrap.sh multi-container guard) -
CONTAINER="${OPENCLAW_CONTAINER_NAME:-}"
if [ -z "$CONTAINER" ]; then
  _matches="$(docker ps --format '{{.Names}}' 2>/dev/null | grep -E 'openclaw' || true)"
  _count="$(printf '%s\n' "$_matches" | grep -c . || true)"
  if [ "${_count:-0}" -gt 1 ]; then
    echo "ERROR: multiple running OpenClaw containers detected on this host:" >&2
    printf '%s\n' "$_matches" | sed 's/^/  - /' >&2
    echo "       Cannot auto-pick. Re-run with the name explicit:" >&2
    echo "         OPENCLAW_CONTAINER_NAME=<name-from-list-above> bash $0" >&2
    exit 1
  fi
  CONTAINER="$(printf '%s\n' "$_matches" | head -1)"
fi
if [ -z "$CONTAINER" ]; then
  echo "ERROR: no running OpenClaw container found (docker ps | grep openclaw is empty)." >&2
  echo "       Start the container first, or set OPENCLAW_CONTAINER_NAME=<name>." >&2
  exit 1
fi
CUSER="${OPENCLAW_CONTAINER_USER:-}"
if [ -z "$CUSER" ]; then
  CUSER="$(docker inspect "$CONTAINER" --format '{{.Config.User}}' 2>/dev/null || true)"
  [ -z "$CUSER" ] && CUSER="node"
fi
sq() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }

# Host path of the container's OpenClaw root (the folder holding openclaw.json
# and fleet-refresh/). The host relay watches it for the container's rebind
# pause request, so it must be the HOST side of the bind mount.
CONTAINER_ROOT="${OPENCLAW_HOST_CONTAINER_ROOT:-}"
if [ -z "$CONTAINER_ROOT" ]; then
  CONTAINER_ROOT="$(docker inspect -f '{{json .Mounts}}' "$CONTAINER" 2>/dev/null | python3 -c '
import json, os, sys
try:
    mounts = json.load(sys.stdin)
except Exception:
    sys.exit(1)
for m in mounts if isinstance(mounts, list) else []:
    src, dst = str(m.get("Source") or ""), str(m.get("Destination") or "")
    cands = ([src] if os.path.basename(dst) == ".openclaw" else []) + \
            ([os.path.join(src, ".openclaw")] if dst == "/data" else [])
    for c in cands:
        if c and os.path.isdir(c):
            print(c); sys.exit(0)
sys.exit(1)' 2>/dev/null || true)"
fi

# Run a command inside the resolved container with the gateway CLI on PATH.
# (bootstrap.sh installs the CLI at /data/.npm-global/bin; older images at
# /usr/local/bin.) Never fails the script — every caller guards on the output.
oc_exec() {
  docker exec -u "$CUSER" "$CONTAINER" sh -c \
    'export PATH="/data/.npm-global/bin:/usr/local/bin:$PATH"; '"$1" 2>/dev/null || true
}

# ---- Resolve the host-reachable gateway port --------------------------------
# Precedence: explicit GATEWAY_WATCHDOG_PORT override -> container `openclaw
# gateway status` "Listening: <ip>:<port>" -> container PORT env -> `docker port`
# published mapping for the inner port -> inner port itself (host networking) ->
# the sole published tcp mapping. Whatever we land on is then PROVEN by the
# reachability probe below before we arm anything.
OVERRIDE_PORT="${GATEWAY_WATCHDOG_PORT:-}"
case "$OVERRIDE_PORT" in ''|*[!0-9]*) OVERRIDE_PORT="" ;; esac

INNER_PORT=""
if [ -z "$OVERRIDE_PORT" ]; then
  INNER_PORT="$(oc_exec 'command -v openclaw >/dev/null 2>&1 && openclaw gateway status 2>/dev/null' \
                | grep -iE 'listen' | grep -oE '[0-9]{2,5}' | tail -1 || true)"
  if [ -z "$INNER_PORT" ]; then
    INNER_PORT="$(oc_exec 'printf %s "${PORT:-}"' | grep -oE '^[0-9]{2,5}$' || true)"
  fi
fi

HOST_PORT="$OVERRIDE_PORT"
if [ -z "$HOST_PORT" ] && [ -n "$INNER_PORT" ]; then
  # docker port maps the container-internal port to a host-published "ADDR:PORT".
  _map="$(docker port "$CONTAINER" "$INNER_PORT" 2>/dev/null | head -1 || true)"
  [ -n "$_map" ] && HOST_PORT="$(printf '%s' "$_map" | grep -oE '[0-9]{2,5}$' || true)"
fi
if [ -z "$HOST_PORT" ] && [ -n "$INNER_PORT" ]; then
  # No published mapping -> host networking (network_mode: host) or a loopback-only
  # gateway. With host networking the inner port IS the host port; the probe below
  # decides. (A loopback-only gateway will fail the probe and we refuse — correct.)
  HOST_PORT="$INNER_PORT"
fi
if [ -z "$HOST_PORT" ]; then
  # Inner port unknown: only adopt a published port if there is exactly ONE.
  _allmap="$(docker port "$CONTAINER" 2>/dev/null | grep -iE 'tcp' || true)"
  _mapcount="$(printf '%s\n' "$_allmap" | grep -c . || true)"
  if [ "${_mapcount:-0}" = "1" ]; then
    HOST_PORT="$(printf '%s' "$_allmap" | grep -oE '[0-9]{2,5}$' || true)"
  fi
fi

# ---- Does the gateway answer https only? ------------------------------------
# gateway.tls.enabled=true makes a plain http:// probe read a healthy gateway as
# dead (empty reply), and the cron would then `docker restart` it on a loop. The
# flag lives in the config INSIDE the container, which the host cannot read
# directly: ask the container, parse on the host. Unreadable => http, as before.
GW_TLS="${GATEWAY_WATCHDOG_TLS:-}"
case "$GW_TLS" in 0|1) ;; *)
  GW_TLS="$(oc_exec 'cat /data/.openclaw/openclaw.json' | python3 -c 'import json,sys
try:
    t=((json.load(sys.stdin).get("gateway") or {}).get("tls") or {}).get("enabled")
    print(1 if str(t).lower()=="true" else 0)
except Exception:
    print(0)' 2>/dev/null || echo 0)" ;;
esac
PROBE_SCHEME=http; PROBE_K=""
if [ "$GW_TLS" = "1" ]; then PROBE_SCHEME=https; PROBE_K="-k"; fi   # loopback only, self-signed cert

# ---- Pre-arm reachability gate (the D1 blocker fix) -------------------------
# Probe the EXACT host->container path the cron will use. Two corroborating
# signals (mirrors the watchdog's is_healthy A/B): {"ok":true} on / OR 200 on
# /healthz. A few quick attempts guard against a single transient miss; this only
# ever PREVENTS a false arm, it can never cause a false arm.
probe_reachable() {
  _port="$1"
  case "$_port" in ''|*[!0-9]*) return 1 ;; esac
  # shellcheck disable=SC2086  # PROBE_K is empty or the single word -k
  _body="$(curl -fsS $PROBE_K --max-time "$PROBE_TIMEOUT" "${PROBE_SCHEME}://127.0.0.1:${_port}/" 2>/dev/null || true)"
  case "$_body" in *'"ok":true'*|*'"ok": true'*) return 0 ;; esac
  # shellcheck disable=SC2086
  _code="$(curl -s $PROBE_K -o /dev/null -w '%{http_code}' --max-time "$PROBE_TIMEOUT" \
           "${PROBE_SCHEME}://127.0.0.1:${_port}/healthz" 2>/dev/null || true)"
  [ "$_code" = "200" ] && return 0
  return 1
}

REACHABLE=0
if [ -n "$HOST_PORT" ]; then
  for _attempt in 1 2 3; do
    if probe_reachable "$HOST_PORT"; then REACHABLE=1; break; fi
    [ "$_attempt" -lt 3 ] && sleep 1 || true
  done
fi

if [ "$REACHABLE" != "1" ]; then
  echo "" >&2
  echo "REFUSING TO ARM the host watchdog cron — could not confirm the gateway is" >&2
  echo "reachable from THIS host at the resolved port." >&2
  echo "" >&2
  echo "  Container         : ${CONTAINER}" >&2
  echo "  Exec user         : ${CUSER}" >&2
  echo "  Inner gw port      : ${INNER_PORT:-<unresolved>}" >&2
  echo "  Host probe port    : ${HOST_PORT:-<unresolved>}" >&2
  echo "  Probed (both failed): ${PROBE_SCHEME}://127.0.0.1:${HOST_PORT:-<port>}/  (no {\"ok\":true})" >&2
  echo "                        ${PROBE_SCHEME}://127.0.0.1:${HOST_PORT:-<port>}/healthz  (no HTTP 200)" >&2
  echo "" >&2
  echo "  A */${INTERVAL_MIN} cron probing an unreachable port would count a HEALTHY" >&2
  echo "  container as failing and 'docker restart' it on a loop. Not arming." >&2
  echo "" >&2
  echo "  Likely causes:" >&2
  echo "    - The gateway is published only on the CONTAINER's loopback (no host -p" >&2
  echo "      mapping) and is reached via the in-container cloudflared tunnel. The host" >&2
  echo "      cannot health-check it directly; the in-container restart policy is the" >&2
  echo "      correct recovery there, not a host cron." >&2
  echo "    - The published host port differs from what was resolved." >&2
  echo "" >&2
  echo "  Investigate, then re-run once you know the host-reachable port:" >&2
  echo "    docker exec -u ${CUSER} ${CONTAINER} openclaw gateway status" >&2
  echo "    docker port ${CONTAINER}" >&2
  echo "    GATEWAY_WATCHDOG_PORT=<host-port> bash $0" >&2
  echo "" >&2
  echo "  Dry-run the watchdog itself (no action taken) to confirm the port first:" >&2
  echo "    GATEWAY_WATCHDOG_PORT=<host-port> GATEWAY_WATCHDOG_DRYRUN=1 /bin/sh \\" >&2
  echo "        \"$SRC_WATCHDOG\" --report-only; tail -n 20 /tmp/gateway-watchdog.log" >&2
  exit 1
fi
echo "Gateway reachable from host at 127.0.0.1:${HOST_PORT} (container: ${CONTAINER}) — proceeding."

# ---- 1) Install the watchdog into a durable host dir ------------------------
mkdir -p "$WATCHDOG_DIR"
cp "$SRC_WATCHDOG" "$DEST_WATCHDOG"
chmod 700 "$DEST_WATCHDOG"
echo "Installed: $DEST_WATCHDOG"

# ---- 2) Install / refresh the */N host crontab entry ------------------------
# Forward the PROVEN host port (GATEWAY_WATCHDOG_PORT + PORT) and the resolved
# container so the watchdog's detect_port() uses the real port FIRST (never its
# 18789 fallback) and docker-restarts the right container. The cron also tees run
# output to a durable host log so it survives a /tmp wipe on reboot.
CRON_ENV="GATEWAY_WATCHDOG_PORT=${HOST_PORT} PORT=${HOST_PORT} OPENCLAW_CONTAINER_NAME=${CONTAINER}"
[ -n "${GATEWAY_WATCHDOG_FAILS:-}" ]    && CRON_ENV="$CRON_ENV GATEWAY_WATCHDOG_FAILS=${GATEWAY_WATCHDOG_FAILS}"
[ -n "${GATEWAY_WATCHDOG_COOLDOWN:-}" ] && CRON_ENV="$CRON_ENV GATEWAY_WATCHDOG_COOLDOWN=${GATEWAY_WATCHDOG_COOLDOWN}"
[ -n "${GATEWAY_WATCHDOG_TIMEOUT:-}" ]  && CRON_ENV="$CRON_ENV GATEWAY_WATCHDOG_TIMEOUT=${GATEWAY_WATCHDOG_TIMEOUT}"
# The host has no openclaw.json to read, so the watchdog cannot see the TLS flag
# itself: forward what was read from the container.
[ "$GW_TLS" = "1" ] && CRON_ENV="$CRON_ENV GATEWAY_WATCHDOG_TLS=1"
# ONE state dir per container. A host can carry several OpenClaw containers; a
# shared /tmp made every instance share one failure counter and one `paused`
# file, so a pause raised for one container stood down the watchdog of another
# (and the container rebind's host handshake could never name its own pause).
# Per-container dirs are ALSO what the host relay ties a pause to: it pauses an
# instance only when its cron line names this container (host-watchdog-relay.sh).
WATCHDOG_INSTANCE_DIR="${WATCHDOG_DIR}/${CONTAINER}"
mkdir -p "$WATCHDOG_INSTANCE_DIR" "$WATCHDOG_DIR/instances" 2>/dev/null || \
  { echo "ERROR: cannot create the per-container state dir $WATCHDOG_INSTANCE_DIR" >&2; exit 1; }
# The relay (host-watchdog-relay.sh) pauses an instance by writing
# <state dir>/paused. It finds the state dirs from this file, not from the cron
# line: cron lines are shell text, and a state dir under a path with a space
# (an external volume mount whose name contains spaces) cannot be
# read back out of one. One absolute dir
# per line, rewritten on every arm so it can never go stale.
printf '%s\n' "$WATCHDOG_INSTANCE_DIR" > "$WATCHDOG_DIR/instances/${CONTAINER}.dir" 2>/dev/null || \
  { echo "ERROR: cannot write $WATCHDOG_DIR/instances/${CONTAINER}.dir" >&2; exit 1; }
CRON_ENV="$CRON_ENV GATEWAY_WATCHDOG_STATE_DIR=${WATCHDOG_INSTANCE_DIR}"
CRON_LINE="*/${INTERVAL_MIN} * * * * ${CRON_ENV} /bin/sh ${DEST_WATCHDOG} >> ${CRON_LOG} 2>&1"

# NOTE on the `|| true` guards below: under `set -euo pipefail`, `crontab -l`
# exits non-zero when the user has no crontab yet, and `grep -vF` exits non-zero
# when it filters out EVERY line (the replace case). Without the guards that
# non-zero would abort the subshell BEFORE `echo "$CRON_LINE"` ran — feeding
# `crontab -` an empty stdin and WIPING the crontab, then aborting the script.
# The guards keep this fail-soft and genuinely idempotent.
if crontab -l 2>/dev/null | grep -qF "gateway-health-watchdog.sh"; then
  # Replace any prior line so the entry stays current + idempotent.
  ( crontab -l 2>/dev/null | grep -vF "gateway-health-watchdog.sh" || true; echo "$CRON_LINE" ) | crontab -
  echo "Updated existing host crontab entry (*/${INTERVAL_MIN} min)"
else
  ( crontab -l 2>/dev/null || true; echo "$CRON_LINE" ) | crontab -
  echo "Installed host crontab entry (*/${INTERVAL_MIN} min)"
fi

# ---- 2b) Arm the HOST relay for the container rebind handshake --------------
# `oc-atomic-upgrade.sh --rebind-workspaces` INSIDE this container stops the
# gateway and asks the HOST relay (host-watchdog-relay.sh) in
# <oc-root>/fleet-refresh/host-watchdog/ to pause the host watchdog first. No
# answer = refused reason=host-watchdog-no-answer (2026-12-31: the departments
# step runs in an updater job no Big Fleet Roll relay covers). Arm ONE watcher
# for this container: ensure now, and a */2 cron keepalive that restarts it
# after a reboot or a crash.
RELAY_SRC="$HERE/host-watchdog-relay.sh"
RELAY_DEST="$WATCHDOG_DIR/host-watchdog-relay.sh"
RELAY_ARMED=0
if [ -n "$CONTAINER_ROOT" ] && [ -d "$CONTAINER_ROOT" ] && [ -f "$RELAY_SRC" ]; then
  cp "$RELAY_SRC" "$RELAY_DEST" && chmod 700 "$RELAY_DEST"
  RELAY_CRON="*/2 * * * * /bin/sh $(sq "$RELAY_DEST") ensure --root $(sq "$CONTAINER_ROOT") --container $(sq "$CONTAINER") --host-watchdog-dir $(sq "$WATCHDOG_DIR") >> $(sq "$WATCHDOG_DIR/relay-${CONTAINER}.log") 2>&1"
  _relay_cron_now="$(crontab -l 2>/dev/null || true)"
  if printf '%s\n' "$_relay_cron_now" | grep -qF "host-watchdog-relay.sh"; then
    { printf '%s\n' "$_relay_cron_now" | grep -vF "host-watchdog-relay.sh" || true; echo "$RELAY_CRON"; } | crontab -
  else
    { [ -n "$_relay_cron_now" ] && printf '%s\n' "$_relay_cron_now"; echo "$RELAY_CRON"; } | crontab -
  fi
  /bin/sh "$RELAY_DEST" ensure --root "$CONTAINER_ROOT" --container "$CONTAINER" \
    --host-watchdog-dir "$WATCHDOG_DIR" >> "$WATCHDOG_DIR/relay-${CONTAINER}.log" 2>&1 || true
  RELAY_ARMED=1
fi

# ---- 3) Report --------------------------------------------------------------
echo ""
echo "OK: gateway-health watchdog cron installed on this HOST."
echo "    Script:    $DEST_WATCHDOG"
echo "    Container: $CONTAINER"
echo "    Port:      $HOST_PORT  (confirmed reachable; forwarded as GATEWAY_WATCHDOG_PORT)"
echo "    Cron log:  $CRON_LOG  (durable)"
echo "    Watchdog state/log on vps-host defaults to /tmp/gateway-watchdog.{log,state}."
echo "    It HTTP-probes the gateway and 'docker restart's the openclaw container"
echo "    ONLY after consecutive health failures + cooldown."
echo ""
if [ "$RELAY_ARMED" = "1" ]; then
  echo "    Host relay: armed for the container rebind (root $CONTAINER_ROOT; cron keepalive */2 min)"
else
  echo "    Host relay: NOT armed — container oc-root mount not resolved." >&2
  echo "                Set OPENCLAW_HOST_CONTAINER_ROOT to the host path of the container's .openclaw and re-run," >&2
  echo "                else the departments rebind refuses host-watchdog-no-answer." >&2
fi
echo ""
echo "Verify:   crontab -l | grep gateway-health-watchdog"
echo "Dry-run:  GATEWAY_WATCHDOG_PORT=$HOST_PORT GATEWAY_WATCHDOG_DRYRUN=1 /bin/sh $DEST_WATCHDOG --report-only; tail -n 20 /tmp/gateway-watchdog.log"
