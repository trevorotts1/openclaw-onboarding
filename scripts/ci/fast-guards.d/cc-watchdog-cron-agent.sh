#!/usr/bin/env bash
# cc-watchdog cron agent guard (Skill 32).
#
# The watchdog cron add must carry --agent on boxes with no default agent.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
(
echo "--- step: cc-watchdog cron agent test"
set -e
fg_step='cc-watchdog cron agent test'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards cc-watchdog-cron-agent: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/cc-watchdog-cron-agent.test.sh
)
