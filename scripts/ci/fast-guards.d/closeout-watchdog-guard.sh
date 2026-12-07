#!/usr/bin/env bash
# Folded from .github/workflows/closeout-watchdog-guard.yml (job "Closeout watchdog + interviewQc gate (v12.3.12)"). Generated once by the CIO002 fold; edit freely.
set -e
cd "$GITHUB_WORKSPACE"
( # step: Verify watchdog script is executable and has correct shebang
set -e
set -euo pipefail
if [[ ! -f "23-ai-workforce-blueprint/scripts/closeout-readiness-watchdog.sh" ]]; then
  echo "FAIL: closeout-readiness-watchdog.sh missing"
  exit 1
fi
head -1 23-ai-workforce-blueprint/scripts/closeout-readiness-watchdog.sh | grep -q "bash" || {
  echo "FAIL: watchdog missing bash shebang"
  exit 1
}
echo "OK: watchdog script present and has bash shebang"
)
( # step: Verify interviewQc gate is wired in run-closeout.sh
set -e
set -euo pipefail
if ! grep -q "interviewQc" 37-zhc-closeout/scripts/run-closeout.sh; then
  echo "FAIL: interviewQc gate missing from run-closeout.sh"
  exit 1
fi
if ! grep -q "blocked-interview-incomplete" 37-zhc-closeout/scripts/run-closeout.sh; then
  echo "FAIL: blocked-interview-incomplete status missing from run-closeout.sh"
  exit 1
fi
echo "OK: interviewQc gate wired in run-closeout.sh"
)
( # step: Verify rc=3 hard hold wired in run-closeout.sh
set -e
set -euo pipefail
if grep -q "proceeding on agent rating" 37-zhc-closeout/scripts/run-closeout.sh; then
  echo "FAIL: rc=3 'proceeding on agent rating' still present — must be replaced with hard hold"
  exit 1
fi
if ! grep -q "playwright-rc3\|org-chart-not-rendered\|HARD HOLD" 37-zhc-closeout/scripts/run-closeout.sh; then
  echo "FAIL: rc=3 hard hold not wired in run-closeout.sh"
  exit 1
fi
echo "OK: rc=3 is a hard hold (not 'proceed on agent rating')"
)
( # step: Verify notionCloseoutPageId set in create-notion-closeout.sh
set -e
set -euo pipefail
if ! grep -q "notionCloseoutPageId" 37-zhc-closeout/scripts/create-notion-closeout.sh; then
  echo "FAIL: notionCloseoutPageId not written in create-notion-closeout.sh"
  exit 1
fi
echo "OK: notionCloseoutPageId established in create-notion-closeout.sh"
)
( # step: Verify fleet-stuck-clients.sh exists
set -e
set -euo pipefail
if [[ ! -f "37-zhc-closeout/scripts/fleet-stuck-clients.sh" ]]; then
  echo "FAIL: fleet-stuck-clients.sh missing"
  exit 1
fi
echo "OK: fleet-stuck-clients.sh present"
)
( # step: Verify schema has new fields
set -e
set -euo pipefail
python3 - <<'PYEOF'
import json, sys
with open("23-ai-workforce-blueprint/build-state-schema.json") as f:
    schema = json.load(f)
props = schema.get("properties", {})
required_fields = [
    "interviewStalled", "interviewStalledAt", "closeoutBlockers",
    "stuckEscalations", "closeoutLegStatus",
    "infographic1FailureReason", "notionFailureReason", "notionCloseoutPageId"
]
missing = [f for f in required_fields if f not in props]
if missing:
    print(f"FAIL: schema missing fields: {missing}")
    sys.exit(1)
cs_enum = props.get("closeoutStatus", {}).get("enum", [])
if "blocked-interview-incomplete" not in cs_enum:
    print("FAIL: closeoutStatus enum missing 'blocked-interview-incomplete'")
    sys.exit(1)
print(f"OK: all 8 new schema fields present, closeoutStatus enum extended")
PYEOF
)
( # step: Run watchdog test harness
set -e
set -euo pipefail
chmod +x 37-zhc-closeout/scripts/test-closeout-watchdog.sh
bash 37-zhc-closeout/scripts/test-closeout-watchdog.sh
)
( # step: Interview-receipt gate can fail (temp-folder only; FIN-A)
set -e
set -euo pipefail
bash 37-zhc-closeout/scripts/test-closeout-receipt-gate.sh
)
( # step: FIN-A delivery: stage one, warnings, holds, redeliver, upload order
set -e
set -euo pipefail
bash 37-zhc-closeout/scripts/test-closeout-fin-a-delivery.sh
)
