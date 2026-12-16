#!/usr/bin/env bash
# cc-loopback-host.sh -- the Host a loopback call to the Command Center must carry.
#
# On a box with a tenant registry (MC_TENANT_REGISTRY_JSON) and no loopback entry,
# a bearer call to http://127.0.0.1:4000 gets 403 unverified_tenant_registration.
# That is a safety check, not a broken box: send the box's public host name as Host.
#
#   . shared-utils/cc-loopback-host.sh
#   curl ... $(cc_loopback_host_args "$CC_URL") "$CC_URL/api/..."
#
# cc_loopback_host <url>       prints the public host for a loopback URL on a box
#                              that needs it, else nothing.
# cc_loopback_host_args <url>  prints "--header Host:<public-host>", or nothing.
# Both never fail and never print any other value.

_CC_LB_HELPER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"

cc_loopback_host() {
  case "${1:-}" in
    http://127.0.0.1|http://127.0.0.1[:/]*|http://localhost|http://localhost[:/]*) ;;
    *) return 0 ;;
  esac
  local env_file
  for env_file in "$HOME/projects/command-center/.env.local" "/data/projects/command-center/.env.local"; do
    [ -f "$env_file" ] || continue
    python3 -I "$_CC_LB_HELPER_DIR/cc_loopback_host.py" "$env_file" 2>/dev/null || true
    return 0
  done
  return 0
}

cc_loopback_host_args() {
  local host
  host="$(cc_loopback_host "${1:-}")"
  [ -n "$host" ] && printf -- '--header Host:%s' "$host"
  return 0
}
