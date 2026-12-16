#!/usr/bin/env bash
# lib-command-center.sh -- Skill 40 ZHC Public Records Scraper
#
# Best-effort Command Center (mission-control Kanban) reflection, mirroring Skill
# 41's fail-soft health-gated helper pattern. A bulk records scan is real work; if
# the operator runs the Command Center, this helper moves the scan's card across
# columns so the board reflects progress. It is a SILENT NO-OP when the Command
# Center is unreachable (client boxes may not run it) and NEVER fatal -- it never
# blocks a records query, never writes the CC database (HTTP only), and never
# prints the auth token.
#
# Source it, do not execute it:
#   source "$(dirname "${BASH_SOURCE[0]}")/lib-command-center.sh"
#
# Contract (identical shape to Skill 41's lib-command-center.sh):
#   cc_url                       -> echoes the base URL.
#   cc_available                 -> 0 if /api/health answers, else nonzero; prints nothing.
#   cc_move_task <id> <st> <ag>  -> PATCHes /api/tasks/<id>; best-effort, operator-only stderr.
#
# Env:
#   MISSION_CONTROL_URL  base URL      (default http://localhost:4000)
#   MC_API_TOKEN         bearer token  (sent ONLY in the Authorization header)

# cc_url -- base URL of the Command Center, env-overridable.
# Registry boxes refuse a loopback Command Center call that does not name the box's
# public host (403 unverified_tenant_registration). shared-utils/cc-loopback-host.sh
# adds that Host; when it is not found, calls go out exactly as before.
for _cc_lb_dir in "$(dirname "${BASH_SOURCE[0]}")/../.." "$(dirname "${BASH_SOURCE[0]}")/.." "$HOME/.openclaw/skills" /data/.openclaw/skills; do
  if [ -f "$_cc_lb_dir/shared-utils/cc-loopback-host.sh" ]; then . "$_cc_lb_dir/shared-utils/cc-loopback-host.sh"; break; fi
done
type cc_loopback_host_args >/dev/null 2>&1 || { cc_loopback_host() { :; }; cc_loopback_host_args() { :; }; }

cc_url() {
  echo "${MISSION_CONTROL_URL:-http://localhost:4000}"
}

# cc_status_valid <status> -- 0 if the status is a known Kanban column, else 1.
cc_status_valid() {
  case "${1:-}" in
    backlog|inbox|planning|in_progress|assigned|review|testing|blocked|pending_dispatch|done)
      return 0 ;;
    *) return 1 ;;
  esac
}

# cc_available -- health probe. Returns curl's status; prints nothing. Short
# timeout so a missing Command Center never stalls a records scan.
cc_available() {
  command -v curl >/dev/null 2>&1 || return 1
  curl -fsS --max-time 3 "$(cc_url)/api/health" >/dev/null 2>&1
}

# cc_move_task <task_id> <status> <agent_id>
#   Moves a Command Center card to <status>. Best-effort and fail-soft:
#     - empty task_id            -> no-op, return 0 (nothing to move)
#     - status not a valid column-> stderr "bad status", return 2
#     - status == done           -> refuse; done is owned by CC's QC scorer, return 3
#     - Command Center down       -> silent no-op, return 0
#     - PATCH non-2xx / transport -> operator-only WARNING to stderr, return 0 (never fatal)
#   The bearer token is passed ONLY inside the Authorization header; never echoed.
cc_move_task() {
  local task_id="${1:-}" status="${2:-}" agent_id="${3:-}"

  # Nothing to move -- silent success (best-effort).
  [ -z "$task_id" ] && return 0

  if ! cc_status_valid "$status"; then
    echo "[skill 40][cc] bad status: '$status' (not a Kanban column) -- card not moved" >&2
    return 2
  fi

  if [ "$status" = "done" ]; then
    echo "[skill 40][cc] refusing 'done': review->done is set by the Command Center QC scorer, not the scraper" >&2
    return 3
  fi

  # Health-gated: if the Command Center is not reachable, do nothing (silent no-op).
  cc_available || return 0
  command -v jq >/dev/null 2>&1 || return 0

  local url body out http_code
  url="$(cc_url)/api/tasks/${task_id}"
  body="$(jq -nc --arg s "$status" --arg a "$agent_id" '{status:$s, updated_by_agent_id:$a}')"

  # Token only ever appears here, by name, inside the header argument.
  local args=(-sS -X PATCH --max-time 8 -w $'\n%{http_code}'
    -H "Authorization: Bearer ${MC_API_TOKEN:-}"
    $(cc_loopback_host_args "$url")
    -H "Content-Type: application/json"
    -d "$body")

  if ! out="$(curl "${args[@]}" "$url" 2>/dev/null)"; then
    echo "[skill 40][cc] WARNING: PATCH ${url} transport error -- card not moved (non-fatal)" >&2
    return 0
  fi

  http_code="${out##*$'\n'}"
  if [[ "$http_code" =~ ^2[0-9][0-9]$ ]]; then
    echo "[skill 40][cc] task ${task_id} -> ${status} (HTTP ${http_code})" >&2
  else
    echo "[skill 40][cc] WARNING: task ${task_id} -> ${status} failed (HTTP ${http_code}) -- non-fatal" >&2
  fi
  return 0
}
