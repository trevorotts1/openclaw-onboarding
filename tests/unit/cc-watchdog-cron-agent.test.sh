#!/usr/bin/env bash
# The cc-watchdog `cron add` must name an agent: a box with
# agents.ownership=explicit has no default one and refuses the job.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$ROOT/32-command-center-setup/scripts/run-full-install.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/oc" "$T/cc/scripts"
: > "$T/cc/scripts/watchdog-cc.sh"
cat > "$T/oc/openclaw.json" <<'JSON'
{"agents":{"ownership":"explicit","entries":{"dept-master-orchestrator":{},"dept-sales":{}}},
 "bindings":[{"agentId":"dept-master-orchestrator","match":{"channel":"telegram"}}]}
JSON
openclaw() {
  case "$*" in
    "cron add --help") printf '  --agent <id>\n  --declaration-key <key>\n  --command-env <KEY=VALUE>\n' ;;
    "cron add "*) printf '%s\n' "$*" > "$T/add.args" ;;
    *) return 1 ;;
  esac
}
log() { :; }
oc_cron_tombstoned() { return 1; }
for fn in cc_cron_add_supports cc_watchdog_cron_lookup cc_register_watchdog_cron; do
  eval "$(sed -n "/^$fn() {/,/^}/p" "$SRC")"
done
SKILL_DIR="$ROOT/32-command-center-setup" OC_ROOT="$T/oc" LOG_FILE="$T/log"
DASHBOARD_DIR="$T/cc" DASHBOARD_PORT=4000
CC_WATCHDOG_CRON_NAME=cc-watchdog CC_WATCHDOG_CRON_DECL=skill32-cc-watchdog CC_WATCHDOG_CRON_EXPR='*/5 * * * *'
cc_register_watchdog_cron
grep -q -- '--agent dept-master-orchestrator ' "$T/add.args" || { echo "FAIL: cron add has no --agent"; exit 1; }
echo "PASS: cc-watchdog cron add names the owner's agent"
