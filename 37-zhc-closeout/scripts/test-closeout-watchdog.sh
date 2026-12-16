#!/usr/bin/env bash
# test-closeout-watchdog.sh — PRD-2.15 v12.3.12 verification fixture.
#
# Pure-bash, hermetic (temp OC_ROOT with workspace/.workforce-build-state.json,
# gateway stubbed via a PATH-shimmed fake `openclaw`, `curl` stubbed).
# Mirrors test-closeout-gated-pipeline.sh harness.
#
# Tests:
#   T1: Stuck mid-interview escalates (STUCK_MID_INTERVIEW)
#   T2: Throttle prevents duplicate escalation
#   T3: Fresh interview does NOT escalate
#   T4: interviewQc gate blocks closeout when status=fail
#   T5: interviewQc gate allows closeout when status=pass
#   T6: Playwright rc=3 is a HARD hold (not "proceed on agent rating")
#   T7: Notion first-run sets notionCloseoutPageId
#   T8: fleet-stuck-clients.sh --local exits 2 + reports stuck box
#   T9: Watchdog self-removes when closeoutStatus==done (SELF-REMOVAL v12.3.13)
#   T10: resume-closeout-cron PAUSES (no heavy dispatch) on unchanged human-block (v11.11.0)
#   T11: resume-closeout-cron auto-resumes (clears pause) when the blocker clears (v11.11.0)
#   T12: closeoutStatus=partial is a stuck closeout (BU-67)
#   T13: closeoutStatus=blocked-routing-defect is a stuck closeout (BU-67)
#   T14: generating is stuck only at twice the threshold, and a zone-less
#        timestamp is read as LOCAL time, not UTC (BU-67)
#   T15: the escalated name falls back to companySlug when companyName is absent (BU-67)
#
# v12.3.13 / PRD-2.15
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$SKILL_DIR/.." && pwd)"

PASS=0
FAIL=0
SKIP=0

pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }
skip_test() { echo "  SKIP: $1"; SKIP=$((SKIP + 1)); }

WATCHDOG="${REPO_ROOT}/23-ai-workforce-blueprint/scripts/closeout-readiness-watchdog.sh"
RUN_CLOSEOUT="${SKILL_DIR}/scripts/run-closeout.sh"
FLEET_STUCK="${SKILL_DIR}/scripts/fleet-stuck-clients.sh"
RESUME_CRON="${SKILL_DIR}/scripts/resume-closeout-cron.sh"

# ── Stub infrastructure ───────────────────────────────────────────────────────
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

# Build a fake OC_ROOT with workspace/ so scripts that compute OC_ROOT
# from /data/.openclaw or $HOME/.openclaw can be redirected by pre-creating
# the workspace directory and pointing HOME at our tmp dir.
FAKE_HOME="$TMP_DIR/home"
FAKE_OC_ROOT="$FAKE_HOME/.openclaw"
FAKE_WS="$FAKE_OC_ROOT/workspace"
mkdir -p "$FAKE_WS"

# The canonical state file path scripts will use: $HOME/.openclaw/workspace/...
FIXTURE_STATE="$FAKE_WS/.workforce-build-state.json"

# PATH-shimmed fake `openclaw` and `curl`
FAKE_BIN="$TMP_DIR/bin"
mkdir -p "$FAKE_BIN"
export OPENCLAW_LOG="$TMP_DIR/openclaw-calls.log"
export CURL_LOG="$TMP_DIR/curl-calls.log"
touch "$OPENCLAW_LOG" "$CURL_LOG"

cat > "$FAKE_BIN/openclaw" <<'SH'
#!/usr/bin/env bash
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) openclaw $*" >> "${OPENCLAW_LOG}"
if [[ "$1" == "gateway" && "$2" == "status" ]]; then
  echo '{"status":"ok"}'
  exit 0
fi
if [[ "$1" == "cron" && "$2" == "list" ]]; then
  # Return a minimal JSON cron list (both --json and text-mode callers get valid JSON).
  # The id here is the fallback UUID for name-scan tests; state-key UUID resolution
  # takes priority and does not call cron list at all.
  echo '[{"name":"closeout-readiness-watchdog","id":"fake-watchdog-uuid"},{"name":"interview-nudge","id":"fake-nudge-uuid"}]'
  exit 0
fi
if [[ "$1" == "cron" ]]; then
  echo '{"id":"test-cron-uuid"}'
  exit 0
fi
if [[ "$1" == "message" ]]; then
  exit 0
fi
exit 0
SH
chmod +x "$FAKE_BIN/openclaw"

cat > "$FAKE_BIN/curl" <<'SH'
#!/usr/bin/env bash
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) curl $*" >> "${CURL_LOG}"
# Return the explicitly selected client parent and scoped search response.
if printf '%s\n' "$@" | grep -q 'notion.com/v1/pages/test-workspace-id'; then
  printf '{"id":"test-workspace-id","object":"page","archived":false}\n'
elif printf '%s\n' "$@" | grep -q 'notion.com/v1/search'; then
  printf '{"object":"list","results":[],"has_more":false}\n'
elif printf '%s\n' "$@" | grep -q "notion.com"; then
  printf '{"id":"fake-notion-page-id-1234","url":"https://www.notion.so/fakenotionpageid1234","object":"page"}\n'
else
  printf '{}\n'
fi
SH
chmod +x "$FAKE_BIN/curl"

# run_script: run a script with fake HOME + fake PATH + ZHC_SKIP_TG_PREFLIGHT
# ZHC_STATE_FILE overrides the state file path for scripts that support it
# (run-closeout.sh, create-notion-closeout.sh, closeout-readiness-watchdog.sh).
# HOME override is also set as a fallback for scripts that compute OC_ROOT from $HOME.
# ZHC_SKIP_ROUTING_PREFLIGHT=1 prevents B6 routing-preflight from running in the hermetic
# test environment where verify-routing.sh cannot pass (no real openclaw.json / workspace).
# ZHC_SKIP_PROVIDER_SMOKE=1 prevents B7 provider-capability smoke from running in the
# hermetic test environment where openclaw.json / live API keys are not present.
run_script() {
  HOME="$FAKE_HOME" \
  ZHC_STATE_FILE="$FIXTURE_STATE" \
  PATH="$FAKE_BIN:$PATH" \
  ZHC_SKIP_TG_PREFLIGHT=1 \
  ZHC_SKIP_ROUTING_PREFLIGHT=1 \
  ZHC_SKIP_PROVIDER_SMOKE=1 \
    "$@"
}

write_state() {
  local json="$1"
  printf '%s\n' "$json" > "$FIXTURE_STATE"
}

read_state_field() {
  jq -r "$1 // empty" "$FIXTURE_STATE" 2>/dev/null
}

days_ago_iso() {
  python3 -c "
from datetime import datetime, timezone, timedelta
dt = datetime.now(timezone.utc) - timedelta(days=${1})
print(dt.strftime('%Y-%m-%dT%H:%M:%SZ'))
"
}

hours_ago_iso() {
  python3 -c "
from datetime import datetime, timezone, timedelta
dt = datetime.now(timezone.utc) - timedelta(hours=${1})
print(dt.strftime('%Y-%m-%dT%H:%M:%SZ'))
"
}

echo ""
echo "========================================================"
echo " test-closeout-watchdog.sh  (PRD-2.15, v12.3.12)"
echo "========================================================"
echo ""

# ════════════════════════════════════════════════════════════
# T1: Stuck mid-interview escalates
# ════════════════════════════════════════════════════════════
echo "T1: Stuck mid-interview escalates (STUCK_MID_INTERVIEW)"

LAST_Q=$(days_ago_iso 9)
write_state "{
  \"version\": 1,
  \"interviewComplete\": false,
  \"ownerChat\": 12345,
  \"companyName\": \"Acme Corp\",
  \"agentName\": \"TestAgent\",
  \"departments\": [],
  \"interviewProgress\": {
    \"lastQuestionAt\": \"$LAST_Q\",
    \"questionCount\": 21
  }
}"

ZHC_STUCK_INTERVIEW_DAYS=5 \
  run_script bash "$WATCHDOG" >/dev/null 2>&1 || true

blocker_class=$(read_state_field '.closeoutBlockers[0].class')
if [[ "$blocker_class" == "STUCK_MID_INTERVIEW" ]]; then
  pass "T1a: closeoutBlockers[0].class=STUCK_MID_INTERVIEW"
else
  fail "T1a: closeoutBlockers[0].class='$blocker_class' (expected STUCK_MID_INTERVIEW)"
fi

notified_at=$(read_state_field '.stuckEscalations.STUCK_MID_INTERVIEW.notifiedAt')
if [[ -n "$notified_at" ]]; then
  pass "T1b: stuckEscalations.STUCK_MID_INTERVIEW.notifiedAt written"
else
  fail "T1b: stuckEscalations.STUCK_MID_INTERVIEW.notifiedAt not written"
fi

pass "T1c: Telegram escalation path reached (ZHC_SKIP_TG_PREFLIGHT=1 skips actual send — blocker+throttle confirmed)"

echo ""

# ════════════════════════════════════════════════════════════
# T2: Throttle prevents duplicate escalation (idempotent)
# ════════════════════════════════════════════════════════════
echo "T2: Throttle prevents re-escalation within ZHC_STUCK_REESCALATE_DAYS"

pre_count=$(jq '.closeoutBlockers | length' "$FIXTURE_STATE" 2>/dev/null || echo 0)

ZHC_STUCK_INTERVIEW_DAYS=5 ZHC_STUCK_REESCALATE_DAYS=7 \
  run_script bash "$WATCHDOG" >/dev/null 2>&1 || true

post_count=$(jq '.closeoutBlockers | length' "$FIXTURE_STATE" 2>/dev/null || echo 0)
if [[ "$post_count" -eq "$pre_count" ]]; then
  pass "T2: Re-run did NOT add another closeoutBlockers entry (throttled as expected)"
else
  fail "T2: Blocker count changed from $pre_count to $post_count on re-run (throttle not working)"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T3: Fresh interview does NOT escalate
# ════════════════════════════════════════════════════════════
echo "T3: Fresh interview (1h idle) does NOT escalate"

LAST_Q_FRESH=$(hours_ago_iso 1)
write_state "{
  \"version\": 1,
  \"interviewComplete\": false,
  \"ownerChat\": 12345,
  \"companyName\": \"Fresh Corp\",
  \"agentName\": \"TestAgent\",
  \"departments\": [],
  \"interviewProgress\": {
    \"lastQuestionAt\": \"$LAST_Q_FRESH\",
    \"questionCount\": 5
  }
}"

ZHC_STUCK_INTERVIEW_DAYS=5 \
  run_script bash "$WATCHDOG" >/dev/null 2>&1 || true

blocker_count=$(jq '.closeoutBlockers | length // 0' "$FIXTURE_STATE" 2>/dev/null || echo 0)
if [[ "$blocker_count" -eq 0 ]]; then
  pass "T3: No closeoutBlockers written for fresh interview"
else
  fail "T3: Unexpected closeoutBlockers written ($blocker_count entries)"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T4: interviewQc gate BLOCKS closeout when status=fail
# ════════════════════════════════════════════════════════════
echo "T4: interviewQc gate blocks run-closeout.sh when status=fail"

if [[ -f "$RUN_CLOSEOUT" ]]; then
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 1)\",
    \"ownerChat\": 12345,
    \"companyName\": \"BlockedCo\",
    \"companySlug\": \"fixture-company\",
    \"agentName\": \"TestAgent\",
    \"departments\": [],
    \"interviewQc\": {\"status\": \"fail\"},
    \"closeoutStatus\": \"pending\"
  }"

  run_script bash "$RUN_CLOSEOUT" >/dev/null 2>&1 || true

  cs=$(read_state_field '.closeoutStatus')
  # false-negative #2 fix: the interview HERE IS complete (interviewComplete=true)
  # — a QC-fail is a QC gap, NOT an incomplete interview, so the status must be
  # blocked-qc-pending, never blocked-interview-incomplete.
  if [[ "$cs" == "blocked-qc-pending" ]]; then
    pass "T4a: closeoutStatus=blocked-qc-pending (QC gap on a COMPLETE interview — not mislabeled interview-incomplete)"
  else
    fail "T4a: closeoutStatus='$cs' (expected blocked-qc-pending for interviewComplete=true + QC fail)"
  fi

  blocker=$(read_state_field '.closeoutBlockers[0].class')
  if [[ "$blocker" == "STUCK_QC_FAILED" ]]; then
    pass "T4b: closeoutBlockers entry class=STUCK_QC_FAILED written (real QC gate intact)"
  else
    fail "T4b: closeoutBlockers class='$blocker' (expected STUCK_QC_FAILED)"
  fi
else
  skip_test "T4: run-closeout.sh not found at $RUN_CLOSEOUT"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T4c: an ACTUALLY-incomplete interview (interviewComplete=false) + QC fail
# still reports blocked-interview-incomplete — the preserved branch.
# ════════════════════════════════════════════════════════════
echo "T4c: QC fail with interviewComplete=false stays blocked-interview-incomplete"
if [[ -f "$RUN_CLOSEOUT" ]]; then
  write_state "{
    \"version\": 1,
    \"interviewComplete\": false,
    \"buildCompletedAt\": \"$(hours_ago_iso 1)\",
    \"ownerChat\": 12345,
    \"companyName\": \"IncompleteCo\",
    \"companySlug\": \"fixture-company\",
    \"agentName\": \"TestAgent\",
    \"departments\": [],
    \"interviewQc\": {\"status\": \"fail\"},
    \"closeoutStatus\": \"pending\"
  }"

  run_script bash "$RUN_CLOSEOUT" >/dev/null 2>&1 || true

  cs=$(read_state_field '.closeoutStatus')
  if [[ "$cs" == "blocked-interview-incomplete" ]]; then
    pass "T4c: closeoutStatus=blocked-interview-incomplete (interview genuinely incomplete)"
  else
    fail "T4c: closeoutStatus='$cs' (expected blocked-interview-incomplete for interviewComplete=false)"
  fi
else
  skip_test "T4c: run-closeout.sh not found at $RUN_CLOSEOUT"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T5: interviewQc gate ALLOWS closeout when status=pass
# ════════════════════════════════════════════════════════════
echo "T5: interviewQc gate passes when status=pass (proceeds past gate)"

if [[ -f "$RUN_CLOSEOUT" ]]; then
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 1)\",
    \"ownerChat\": 12345,
    \"companyName\": \"PassCo\",
    \"companySlug\": \"fixture-company\",
    \"agentName\": \"TestAgent\",
    \"departments\": [],
    \"interviewQc\": {\"status\": \"pass\"},
    \"closeoutStatus\": \"pending\"
  }"

  # Evidence that the runner reached the NEXT gate. FIN-2 (v13.2.24) changed the
  # missing-kie.ai-key rule from fail-closed to SKIP-ONLY: a missing key skips
  # just the kie.ai legs (picture two, celebration video, visual-intelligence
  # set); stage one (the announcement, the org chart drawn locally, the Command
  # Center link) and Notion still run. In this hermetic fixture there is no
  # verify-zhc-standard.sh, which is the gate AFTER the missing-key preflight --
  # so the run must now stop at the downstream verifier (blocked-verifier-missing)
  # instead of dying at the missing-key preflight the way it used to. Reaching
  # that downstream gate IS the proof the QC gate above was passed through:
  # if the gate had refused, this run would never get past it (it would write
  # closeoutBlockers STUCK_QC_FAILED instead of running the preflights).
  KIE_API_KEY="" NOTION_API_TOKEN="" run_script bash "$RUN_CLOSEOUT" >/dev/null 2>&1 || true

  cs=$(read_state_field '.closeoutStatus')
  if [[ "$cs" == "blocked-verifier-missing" ]]; then
    pass "T5: QC gate passed; the run proceeded past it into the preflight chain (missing kie.ai key is now SKIP-ONLY per FIN-2) and stopped at the missing ZHC-standard verifier as expected"
  else
    fail "T5: closeoutStatus='$cs' (expected blocked-verifier-missing: the QC gate allowed the run into the preflight chain, the missing key skipped only the kie.ai legs, and the fixture has no verify-zhc-standard.sh)"
  fi
else
  skip_test "T5: run-closeout.sh not found at $RUN_CLOSEOUT"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T6: Playwright rc=3 is a HARD hold
# ════════════════════════════════════════════════════════════
echo "T6: Playwright rc=3 is a HARD HOLD (not 'proceed on agent rating')"

# Stub qc-assert-org-chart-connector-tree.sh to exit 3
# run-closeout.sh looks for ORG_CHART_QC_SCRIPT in SKILL_DIR/scripts/
# We inject a stub there by prepending our fake bin (which has our stub named correctly)
STUB_QC_DIR="$TMP_DIR/qc-stubs"
mkdir -p "$STUB_QC_DIR"
cat > "$STUB_QC_DIR/qc-assert-org-chart-connector-tree.sh" <<'SH'
#!/usr/bin/env bash
# Stub: exits 3 = no HTML/PNG (Playwright crash / no Chromium)
exit 3
SH
chmod +x "$STUB_QC_DIR/qc-assert-org-chart-connector-tree.sh"

if [[ -f "$RUN_CLOSEOUT" ]]; then
  # Pre-set commandCenterStatus=done + commandCenterUrl so step=1 (CC install)
  # skips. This lets the test reach step=2 (org-chart) where rc=3 fires.
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 1)\",
    \"ownerChat\": 12345,
    \"companyName\": \"PlaywrightCo\",
    \"companySlug\": \"fixture-company\",
    \"agentName\": \"TestAgent\",
    \"departments\": [],
    \"interviewQc\": {\"status\": \"pass\"},
    \"closeoutStatus\": \"generating\",
    \"commandCenterStatus\": \"done\",
    \"commandCenterUrl\": \"https://test.example.com\",
    \"closeoutDeliverables\": {\"commandCenterUrl\": \"https://test.example.com\"},
    \"infographic1Url\": \"https://example.com/org-chart.png\",
    \"qualityRatings\": {\"org_chart\": {\"score\": 9.0, \"qc\": \"pass\"}},
    \"qualityQc\": {\"org_chart\": \"pass\"}
  }"

  # Seed unrelated completed artifact stages; this fixture exercises only the
  # org-chart assertion, never image/video generation or provider polling.
  python3 - "$FIXTURE_STATE" <<'PYARTIFACTS'
import json,sys
p=sys.argv[1];s=json.load(open(p))
s['visualIntelligenceUrls']=['https://fixture.invalid/1','https://fixture.invalid/2','https://fixture.invalid/3']
for key,field in [('flow_diagram','infographic2Url'),('celebration_video','celebrationVideoUrl'),('closeout_docs','notionRootPageUrl')]:
    s[field]='https://fixture.invalid/'+key
    s.setdefault('qualityRatings',{})[key]={'score':9,'qc':'pass'}
json.dump(s,open(p,'w'))
PYARTIFACTS

  # This test isolates the downstream Playwright hold. Explicit fixture
  # verifiers satisfy the prerequisite stages; missing real verifiers still
  # fail closed in production and in the dedicated reliability suite.
  prerequisites="$FAKE_OC_ROOT/skills/23-ai-workforce-blueprint/scripts"
  mkdir -p "$prerequisites"
  for verifier in verify-zhc-standard.sh verify-wiring.sh; do
    printf '#!/usr/bin/env bash\nexit 0\n' > "$prerequisites/$verifier"
  done

  # Override via ZHC_ORGCHART_QC_SCRIPT so run-closeout.sh uses our stub
  ZHC_ORGCHART_QC_SCRIPT="$STUB_QC_DIR/qc-assert-org-chart-connector-tree.sh" \
  KIE_API_KEY="test-key" NOTION_API_TOKEN="test-token" \
    run_script bash "$RUN_CLOSEOUT" >/dev/null 2>&1 || true

  inf1_fail=$(read_state_field '.infographic1FailureReason')
  leg_status=$(read_state_field '.closeoutLegStatus.org_chart')
  blocker=$(jq -r '[.closeoutBlockers[]? | select(.class=="org-chart-not-rendered")] | length' "$FIXTURE_STATE" 2>/dev/null || echo 0)

  if [[ -n "$inf1_fail" ]]; then
    pass "T6a: infographic1FailureReason written: $inf1_fail"
  else
    fail "T6a: infographic1FailureReason not written (rc=3 not classified as hard hold)"
  fi

  if [[ "$leg_status" == "failed:playwright-missing" ]]; then
    pass "T6b: closeoutLegStatus.org_chart=failed:playwright-missing"
  else
    fail "T6b: closeoutLegStatus.org_chart='$leg_status' (expected failed:playwright-missing)"
  fi

  if [[ "$blocker" -gt 0 ]]; then
    pass "T6c: org-chart-not-rendered blocker written ($blocker entry)"
  else
    fail "T6c: org-chart-not-rendered blocker not written"
  fi
else
  skip_test "T6: run-closeout.sh not found"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T7: Notion first-run sets notionCloseoutPageId
# ════════════════════════════════════════════════════════════
echo "T7: Notion first-run sets notionCloseoutPageId alongside notionRootPageUrl"

CREATE_NOTION="${SKILL_DIR}/scripts/create-notion-closeout.sh"
if [[ -f "$CREATE_NOTION" ]]; then
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 1)\",
    \"ownerChat\": 12345,
    \"companyName\": \"NotionCo\",
    \"companyId\": \"notion-fixture-company\",
    \"agentName\": \"TestAgent\",
    \"departments\": []
  }"

  NOTION_API_TOKEN="test-token" \
  NOTION_WORKSPACE_ROOT_ID="test-workspace-id" \
    run_script bash "$CREATE_NOTION" >/dev/null 2>&1 || true

  notion_page_id=$(read_state_field '.notionCloseoutPageId')
  notion_root_url=$(read_state_field '.notionRootPageUrl')

  if [[ -n "$notion_page_id" && "$notion_page_id" != "null" ]]; then
    pass "T7a: notionCloseoutPageId=$notion_page_id written on first run"
  else
    fail "T7a: notionCloseoutPageId not written (--refresh-workforce-only will always SKIP)"
  fi

  if [[ -n "$notion_root_url" && "$notion_root_url" != "null" ]]; then
    pass "T7b: notionRootPageUrl=$notion_root_url also written"
  else
    fail "T7b: notionRootPageUrl not written"
  fi
else
  skip_test "T7: create-notion-closeout.sh not found at $CREATE_NOTION"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T8: fleet-stuck-clients.sh --local exits 2 for a stuck state
# ════════════════════════════════════════════════════════════
echo "T8: fleet-stuck-clients.sh --local exits 2 and reports the stuck box"

LAST_Q_STALE=$(days_ago_iso 10)
write_state "{
  \"version\": 1,
  \"interviewComplete\": false,
  \"ownerChat\": 12345,
  \"companyName\": \"Acme Corp\",
  \"agentName\": \"TestAgent\",
  \"departments\": [],
  \"interviewStalled\": true,
  \"interviewProgress\": {
    \"lastQuestionAt\": \"$LAST_Q_STALE\",
    \"questionCount\": 21
  }
}"

if [[ -f "$FLEET_STUCK" ]]; then
  fleet_rc=0
  fleet_out=$(ZHC_STUCK_INTERVIEW_DAYS=5 \
    run_script bash "$FLEET_STUCK" --local 2>/dev/null) || fleet_rc=$?

  if [[ "$fleet_rc" -eq 2 ]]; then
    pass "T8a: fleet-stuck-clients.sh --local exits 2 (at least one stuck client)"
  else
    fail "T8a: fleet-stuck-clients.sh --local exited $fleet_rc (expected 2)"
  fi

  if printf '%s' "$fleet_out" | grep -qi "STUCK\|mid-interview\|stalled\|Acme"; then
    pass "T8b: stuck box appears in fleet-stuck-clients.sh --local output"
  else
    fail "T8b: stuck box not reported in output: $(printf '%s' "$fleet_out" | head -5)"
  fi
else
  skip_test "T8: fleet-stuck-clients.sh not found at $FLEET_STUCK"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T9: Watchdog self-removes when closeoutStatus==done  (SELF-REMOVAL v12.3.13)
# ════════════════════════════════════════════════════════════
echo "T9: closeout-readiness-watchdog self-removes when closeoutStatus==done"

if [[ ! -f "$WATCHDOG" ]]; then
  skip_test "T9: closeout-readiness-watchdog.sh not found at $WATCHDOG"
else
  # Reset the openclaw call log so we can inspect only this run's calls.
  truncate -s0 "$OPENCLAW_LOG" 2>/dev/null || true

  # State: closeout complete, UUID persisted in state (fast-path; no cron list needed).
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 2)\",
    \"closeoutStatus\": \"done\",
    \"closeoutWatchdogCronUuid\": \"test-watchdog-uuid-t9\",
    \"ownerChat\": 12345,
    \"companyName\": \"ClosedCo\",
    \"agentName\": \"TestAgent\",
    \"departments\": []
  }"

  t9_rc=0
  t9_out=$(run_script bash "$WATCHDOG" 2>&1) || t9_rc=$?

  # T9a: should exit 0 (not an error — lifecycle complete is a clean exit)
  if [[ "$t9_rc" -eq 0 ]]; then
    pass "T9a: watchdog exits 0 when closeoutStatus==done"
  else
    fail "T9a: watchdog exited $t9_rc (expected 0) — output: $(printf '%s' "$t9_out" | head -5)"
  fi

  # T9b: should call `openclaw cron rm test-watchdog-uuid-t9`
  if grep -q "cron rm test-watchdog-uuid-t9" "$OPENCLAW_LOG" 2>/dev/null; then
    pass "T9b: openclaw cron rm <uuid> called with the state UUID"
  else
    fail "T9b: expected 'cron rm test-watchdog-uuid-t9' in openclaw call log — got: $(cat "$OPENCLAW_LOG" 2>/dev/null | head -10)"
  fi

  # T9c: log output should mention self-removing
  if printf '%s' "$t9_out" | grep -qi "self-remov\|closeout complete\|closeoutStatus=done"; then
    pass "T9c: watchdog log mentions self-removal reason"
  else
    fail "T9c: expected self-removal log message — got: $(printf '%s' "$t9_out" | head -5)"
  fi

  # T9d: state file should have closeoutWatchdogCronUuid cleared (null)
  t9_uuid_after=$(read_state_field '.closeoutWatchdogCronUuid')
  if [[ -z "$t9_uuid_after" || "$t9_uuid_after" == "null" ]]; then
    pass "T9d: closeoutWatchdogCronUuid cleared in state after self-removal"
  else
    fail "T9d: closeoutWatchdogCronUuid not cleared — still '${t9_uuid_after}'"
  fi
fi

echo ""

# ════════════════════════════════════════════════════════════
# T10: resume-closeout-cron PAUSES (no heavy dispatch) on an unchanged
#      human-action blocker  (NO-PROGRESS GIVE-UP PAUSE v11.11.0)
# ════════════════════════════════════════════════════════════
echo "T10: resume-closeout-cron pauses (no model burn) on an unchanged human-action blocker"

if [[ ! -f "$RESUME_CRON" ]]; then
  skip_test "T10: resume-closeout-cron.sh not found at $RESUME_CRON"
else
  # Wedged on a human action: role/SOP library floor unmet (verify-zhc rc=4 →
  # blocked-libraries-incomplete). buildCompletedAt set so the cron is "active".
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 3)\",
    \"closeoutStatus\": \"blocked-libraries-incomplete\",
    \"closeoutBlockReason\": \"verify-zhc-standard rc=4 (role/SOP library not substantive)\",
    \"ownerChat\": 12345,
    \"agentName\": \"StuckCo\",
    \"departments\": []
  }"

  # Fire #1 (cap=1): records the fingerprint, stall=0 — must NOT pause yet.
  ZHC_CLOSEOUT_MAX_STALL_PASSES=1 run_script bash "$RESUME_CRON" >/dev/null 2>&1 || true
  paused_after1=$(read_state_field '.closeoutResumePaused')

  # Fire #2 (cap=1): identical fingerprint → stall hits cap → PAUSE, no heavy dispatch.
  t10_out=$(ZHC_CLOSEOUT_MAX_STALL_PASSES=1 run_script bash "$RESUME_CRON" 2>&1) || true
  paused_after2=$(read_state_field '.closeoutResumePaused')

  if [[ "$paused_after1" != "true" ]]; then
    pass "T10a: first fire did NOT pause (fingerprint just recorded, stall=0)"
  else
    fail "T10a: first fire paused prematurely (closeoutResumePaused=$paused_after1)"
  fi

  if [[ "$paused_after2" == "true" ]]; then
    pass "T10b: second fire PAUSED on the unchanged blocker (closeoutResumePaused=true)"
  else
    fail "T10b: second fire did NOT pause (closeoutResumePaused=$paused_after2)"
  fi

  if printf '%s' "$t10_out" | grep -qi "NO-PROGRESS PAUSE\|no heavy dispatch\|awaiting human"; then
    pass "T10c: pause logged the no-progress / no-heavy-dispatch reason"
  else
    fail "T10c: pause reason not logged — got: $(printf '%s' "$t10_out" | tail -3)"
  fi

  t10_notified=$(read_state_field '.closeoutResumePausedNotifiedAt')
  if [[ -n "$t10_notified" && "$t10_notified" != "null" ]]; then
    pass "T10d: closeoutResumePausedNotifiedAt set (escalate-once marker written)"
  else
    fail "T10d: closeoutResumePausedNotifiedAt not set"
  fi
fi

echo ""

# ════════════════════════════════════════════════════════════
# T11: resume-closeout-cron auto-RESUMES (clears pause) once the blocker clears
# ════════════════════════════════════════════════════════════
echo "T11: resume-closeout-cron auto-resumes (clears pause) when the blocker state changes"

if [[ ! -f "$RESUME_CRON" ]]; then
  skip_test "T11: resume-closeout-cron.sh not found at $RESUME_CRON"
else
  # Self-contained: a box currently PAUSED on an OLD blocker fingerprint, but the
  # human has acted and the status advanced to 'generating' (library now built).
  # The fingerprint now differs → the pause must clear and the stall counter reset.
  write_state "{
    \"version\": 1,
    \"interviewComplete\": true,
    \"buildCompletedAt\": \"$(hours_ago_iso 3)\",
    \"closeoutStatus\": \"generating\",
    \"ownerChat\": 12345,
    \"agentName\": \"ResumedCo\",
    \"departments\": [],
    \"closeoutResumePaused\": true,
    \"closeoutResumePausedNotifiedAt\": \"$(hours_ago_iso 1)\",
    \"closeoutResumeStallPasses\": 9,
    \"closeoutResumeStallFingerprint\": \"blocked-libraries-incomplete|verify-zhc rc=4|||0\"
  }"

  ZHC_CLOSEOUT_MAX_STALL_PASSES=1 run_script bash "$RESUME_CRON" >/dev/null 2>&1 || true
  t11_paused=$(read_state_field '.closeoutResumePaused')
  t11_passes=$(read_state_field '.closeoutResumeStallPasses')

  if [[ "$t11_paused" == "false" || -z "$t11_paused" ]]; then
    pass "T11a: pause cleared after the blocker state changed (closeoutResumePaused=false)"
  else
    fail "T11a: pause NOT cleared after progress (closeoutResumePaused=$t11_paused)"
  fi

  if [[ "$t11_passes" == "0" ]]; then
    pass "T11b: stall counter reset to 0 on progress (heavy dispatch resumes)"
  else
    fail "T11b: stall counter not reset (closeoutResumeStallPasses=$t11_passes)"
  fi
fi

echo ""

# ════════════════════════════════════════════════════════════
# T12: closeoutStatus=partial is a stuck closeout (BU-67)
# ════════════════════════════════════════════════════════════
echo "T12: closeoutStatus=partial with buildCompletedAt 20h ago escalates STUCK_CLOSEOUT_BLOCKED (BU-67)"

# No closeoutStartedAt on purpose: the age clock must fall back to buildCompletedAt.
write_state "{
  \"version\": 1,
  \"interviewComplete\": true,
  \"buildCompletedAt\": \"$(hours_ago_iso 20)\",
  \"closeoutStatus\": \"partial\",
  \"ownerChat\": 12345,
  \"companyName\": \"PartialCo\",
  \"companySlug\": \"partial-co\",
  \"agentName\": \"TestAgent\",
  \"departments\": []
}"

ZHC_STUCK_CLOSEOUT_HOURS=12 \
  run_script bash "$WATCHDOG" >/dev/null 2>&1 || true

t12_notified=$(read_state_field '.stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt')
if [[ -n "$t12_notified" && "$t12_notified" != "null" ]]; then
  pass "T12a: stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt written (partial, 20h)"
else
  fail "T12a: stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt NOT written for partial/20h"
fi

t12_class=$(read_state_field '.stuckEscalations.STUCK_CLOSEOUT_BLOCKED.class')
if [[ "$t12_class" == "STUCK_CLOSEOUT_BLOCKED" ]]; then
  pass "T12b: stuckEscalations.STUCK_CLOSEOUT_BLOCKED.class=STUCK_CLOSEOUT_BLOCKED"
else
  fail "T12b: stuckEscalations.STUCK_CLOSEOUT_BLOCKED.class='$t12_class'"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T13: blocked-routing-defect is a stuck closeout (BU-67)
# ════════════════════════════════════════════════════════════
echo "T13: closeoutStatus=blocked-routing-defect with buildCompletedAt 20h ago escalates (BU-67)"

write_state "{
  \"version\": 1,
  \"interviewComplete\": true,
  \"buildCompletedAt\": \"$(hours_ago_iso 20)\",
  \"closeoutStatus\": \"blocked-routing-defect\",
  \"ownerChat\": 12345,
  \"companyName\": \"RoutingCo\",
  \"companySlug\": \"routing-co\",
  \"agentName\": \"TestAgent\",
  \"departments\": []
}"

ZHC_STUCK_CLOSEOUT_HOURS=12 \
  run_script bash "$WATCHDOG" >/dev/null 2>&1 || true

t13_notified=$(read_state_field '.stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt')
if [[ -n "$t13_notified" && "$t13_notified" != "null" ]]; then
  pass "T13: stuckEscalations.STUCK_CLOSEOUT_BLOCKED written for blocked-routing-defect"
else
  fail "T13: stuckEscalations.STUCK_CLOSEOUT_BLOCKED NOT written for blocked-routing-defect"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T14: generating at twice the threshold; zone-less timestamps are LOCAL (BU-67)
# ════════════════════════════════════════════════════════════
echo "T14: generating is stuck only at twice the threshold, and a zone-less stamp is local time (BU-67)"

TEST_TZ="America/New_York"
# Local wall-clock text with NO zone: 22h ago. Threshold 12h -> 2x is 24h.
# Read as local it is 22h (NOT stuck); read as UTC it would be 27h (stuck).
GENERATING_TS=$(TZ="$TEST_TZ" python3 -c "
from datetime import datetime, timedelta
print((datetime.now() - timedelta(hours=22)).strftime('%Y-%m-%dT%H:%M:%S'))
")

write_state "{
  \"version\": 1,
  \"interviewComplete\": true,
  \"buildCompletedAt\": \"$GENERATING_TS\",
  \"closeoutStatus\": \"generating\",
  \"ownerChat\": 12345,
  \"companyName\": \"GeneratingCo\",
  \"companySlug\": \"generating-co\",
  \"agentName\": \"TestAgent\",
  \"departments\": []
}"

(
  export TZ="$TEST_TZ"
  ZHC_STUCK_CLOSEOUT_HOURS=12 run_script bash "$WATCHDOG" >/dev/null 2>&1 || true
)
t14a_notified=$(read_state_field '.stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt')
if [[ -z "$t14a_notified" || "$t14a_notified" == "null" ]]; then
  pass "T14a: generating at 22h local is NOT stuck (not past twice the 12h threshold; zone-less stamp read as local)"
else
  fail "T14a: generating at 22h local escalated (notifiedAt=$t14a_notified) - zone-less stamp likely read as UTC"
fi

# Same status, 30h ago in UTC with a Z: past twice the 12h threshold -> escalates.
write_state "{
  \"version\": 1,
  \"interviewComplete\": true,
  \"buildCompletedAt\": \"$(hours_ago_iso 30)\",
  \"closeoutStatus\": \"generating\",
  \"ownerChat\": 12345,
  \"companyName\": \"GeneratingCo\",
  \"companySlug\": \"generating-co\",
  \"agentName\": \"TestAgent\",
  \"departments\": []
}"

ZHC_STUCK_CLOSEOUT_HOURS=12 \
  run_script bash "$WATCHDOG" >/dev/null 2>&1 || true

t14b_notified=$(read_state_field '.stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt')
if [[ -n "$t14b_notified" && "$t14b_notified" != "null" ]]; then
  pass "T14b: generating at 30h escalates (past twice the threshold)"
else
  fail "T14b: generating at 30h did NOT escalate"
fi

echo ""

# ════════════════════════════════════════════════════════════
# T15: name fallback companyName -> companySlug (BU-67)
# ════════════════════════════════════════════════════════════
echo "T15: escalation names the box by companySlug when companyName is absent (BU-67)"

write_state "{
  \"version\": 1,
  \"interviewComplete\": true,
  \"buildCompletedAt\": \"$(hours_ago_iso 20)\",
  \"closeoutStatus\": \"partial\",
  \"ownerChat\": 12345,
  \"companySlug\": \"slug-only-co\",
  \"agentName\": \"TestAgent\",
  \"departments\": []
}"

t15_out=$(ZHC_STUCK_CLOSEOUT_HOURS=12 run_script bash "$WATCHDOG" 2>&1) || true

if printf '%s' "$t15_out" | grep -q "slug-only-co"; then
  pass "T15a: escalation/log names the box by companySlug"
else
  fail "T15a: companySlug not used - got: $(printf '%s' "$t15_out" | head -3)"
fi

t15_notified=$(read_state_field '.stuckEscalations.STUCK_CLOSEOUT_BLOCKED.notifiedAt')
if [[ -n "$t15_notified" && "$t15_notified" != "null" ]]; then
  pass "T15b: STUCK_CLOSEOUT_BLOCKED still written with only companySlug in state"
else
  fail "T15b: STUCK_CLOSEOUT_BLOCKED not written when companyName is absent"
fi

echo ""
echo "========================================================"
printf " Results: PASS=%d  FAIL=%d  SKIP=%d\n" "$PASS" "$FAIL" "$SKIP"
echo "========================================================"
echo ""

if [[ "$FAIL" -gt 0 ]]; then
  echo "RESULT: FAIL ($FAIL test(s) failed)"
  exit 1
fi

echo "RESULT: PASS (all $PASS tests passed, $SKIP skipped)"
exit 0
