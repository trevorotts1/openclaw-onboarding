#!/usr/bin/env bash
# E6: ensure-heartbeat-defaults.sh must not write agents.defaults.heartbeat.maxTokens (not in the OpenClaw
# schema; the gateway rejects it with INVALID_REQUEST on every roll). The 6h interval write must remain.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
F="$REPO/scripts/ensure-heartbeat-defaults.sh"
fail=0
if grep -v '^[[:space:]]*#' "$F" | grep -q 'heartbeat\.maxTokens'; then echo "FAIL maxTokens still written"; fail=1; else echo "PASS no maxTokens write"; fi
grep -q 'openclaw config set agents.defaults.heartbeat.every 6h' "$F" && echo "PASS interval write kept" || { echo "FAIL interval write missing"; fail=1; }
bash -n "$F" && echo "PASS syntax" || { echo "FAIL syntax"; fail=1; }
exit $fail
