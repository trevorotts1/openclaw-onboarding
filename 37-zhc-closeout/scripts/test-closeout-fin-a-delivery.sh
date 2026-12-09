#!/usr/bin/env bash
# test-closeout-fin-a-delivery.sh -- FIN-A / FIN-B / --redeliver acceptance fixture.
#
# Runs the REAL run-closeout.sh (and, for C5, the real send-telegram-celebration.sh)
# from this checkout inside a throwaway fake OpenClaw box under mktemp. Every
# vendor is stubbed; nothing leaves this machine, no paid backend runs, and
# nothing is written outside the temp folder this script creates and removes.
#
# Cases:
#   C1  no kie.ai key AND no Notion token: stage one still delivers, status is
#       partial, the skipped items are named, AND the operator summary is sent.
#   C2  provider probe fails: a warning in the operator summary, never a block,
#       and (with every key present) the closeout still reaches done.
#   C3  a held item retries on day two, stops after day three, is never
#       delivered, and the operator is told (summary + direct notice).
#   C4  --redeliver sends stage one exactly once.
#   C5  the REAL sender never ships a finalized (below 8.5) hold; mutation proof.
#   C6  the media-library upload happens BEFORE the stage-two follow-ups.
#   C7  --redeliver refuses on a box that fails the interview or floor gate.
#   C9  one missing key (kie.ai only, then Notion only) skips only that item:
#       the other provider's legs still deliver. Mutation proves it discriminates.
# EXIT: 0 all PASS, 1 any FAIL.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/../.." && pwd)"
[[ -d "$REPO/37-zhc-closeout/scripts" ]] || { echo "cannot find repo root from $SCRIPT_DIR" >&2; exit 2; }

SRC37="$REPO/37-zhc-closeout/scripts"
SRC23="$REPO/23-ai-workforce-blueprint/scripts"
SRCSU="$REPO/shared-utils"

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS: %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL: %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/closeout-fin-a.XXXXXX")" || exit 2
trap 'rm -rf "$WORK"' EXIT
echo "fixture work dir: $WORK"

# ---------------------------------------------------------------- fake box --
build_box() {
  local BOX="$1"
  local OC="$BOX/.openclaw" SK="$BOX/.openclaw/skills"
  mkdir -p "$SK/37-zhc-closeout/scripts" "$SK/23-ai-workforce-blueprint/scripts" \
           "$SK/shared-utils" "$OC/workspace" "$BOX/bin"
  cp "$SRC37/run-closeout.sh" "$SRC37/lib-closeout-state.sh" "$SRC37/cleanup-closeout.py" \
     "$SK/37-zhc-closeout/scripts/" || return 1
  cp "$SRC23/lib-workforce-state.sh" "$SRC23/workforce_state.py" "$SRC23/workforce_completion.py" \
     "$SRC23/interview_eligibility.py" "$SK/23-ai-workforce-blueprint/scripts/" || return 1
  cp "$SRCSU/owner_sends_hold.py" "$SRCSU/resolve-oc-root.sh" "$SRCSU/operator-chat-id.sh" \
     "$SK/shared-utils/" || return 1

  # Stubs: every verifier passes; every vendor is local.
  printf '#!/usr/bin/env bash\nexit 0\n' > "$SK/23-ai-workforce-blueprint/scripts/verify-zhc-standard.sh"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$SK/23-ai-workforce-blueprint/scripts/verify-wiring.sh"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$SK/23-ai-workforce-blueprint/scripts/qc-interview-completion.py"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$SK/37-zhc-closeout/scripts/ensure-notion-parent-page.sh"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$SK/37-zhc-closeout/scripts/qc-rate-artifacts.sh"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$SK/37-zhc-closeout/scripts/cleanup-closeout.py.bak"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$WORK/orgchart-qc.sh"

  # The org chart / picture two generator. Writes a URL + a rating the stub
  # rater keeps. Each call is logged so a retry is observable.
  cat > "$SK/37-zhc-closeout/scripts/generate-infographics.sh" <<'STUB'
#!/usr/bin/env bash
set -u
STATE_FILE="${ZHC_STATE_FILE:-$HOME/.openclaw/workspace/.workforce-build-state.json}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh"
echo "generate $1" >> "${FIN_LOG:-/dev/null}"
case "${1:-}" in
  structure) state_set '.infographic1Url = "file:///fixture/org.png"' ;;
  workflow)  state_set '.infographic2Url = "https://media.example.test/inf2.png"' ;;
esac
exit 0
STUB

  # The deterministic rater. FIN_RATE_SCORE steers pass vs hold.
  cat > "$SK/37-zhc-closeout/scripts/qc-rate-artifacts.sh" <<'STUB'
#!/usr/bin/env bash
set -u
key=""
while [[ $# -gt 0 ]]; do case "$1" in --key) key="$2"; shift 2 ;; --state) shift 2 ;; *) shift ;; esac; done
STATE_FILE="${ZHC_STATE_FILE:-$HOME/.openclaw/workspace/.workforce-build-state.json}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh"
score="${FIN_RATE_SCORE:-9}"
qcp="pass"
state_set ".qualityRatings.${key} = {\"score\": $score, \"qc\": \"$qcp\", \"note\": \"fixture\"}"
exit 0
STUB

  # The celebration video: only reached with a key; recorded, never generated.
  cat > "$SK/37-zhc-closeout/scripts/generate-celebration-video.sh" <<'STUB'
#!/usr/bin/env bash
set -u
echo "generate video" >> "${FIN_LOG:-/dev/null}"
STATE_FILE="${ZHC_STATE_FILE:-$HOME/.openclaw/workspace/.workforce-build-state.json}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh"
state_set '.celebrationVideoUrl = "https://media.example.test/video.mp4"'
exit 0
STUB

  # The Notion booklet: only reached with a token.
  cat > "$SK/37-zhc-closeout/scripts/create-notion-closeout.sh" <<'STUB'
#!/usr/bin/env bash
set -u
STATE_FILE="${ZHC_STATE_FILE:-$HOME/.openclaw/workspace/.workforce-build-state.json}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh"
state_set '.notionRootPageUrl = "https://www.notion.so/fixture"'
exit 0
STUB

  # The delivery sender. Models the REAL one's observable contract: it sends
  # only slots not already confirmed delivered, and every confirmed send appends
  # one line "send <slot>" to FIN_LOG so a duplicate is visible.
  cat > "$SK/37-zhc-closeout/scripts/send-telegram-celebration.sh" <<'STUB'
#!/usr/bin/env bash
set -u
STATE_FILE="${ZHC_STATE_FILE:-$HOME/.openclaw/workspace/.workforce-build-state.json}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh"
LOG="${FIN_LOG:-/dev/null}"
st() { jq -r "$1 // empty" "$STATE_FILE" 2>/dev/null; }
deliv() { jq -e --argjson n "$1" '(.messagesDelivered // []) | any(.[]; (.n == $n) and ((.messageId // "") | tostring | length > 0))' "$STATE_FILE" >/dev/null 2>&1; }
send() {
  local n="$1"
  if deliv "$n"; then return 0; fi
  echo "send $n" >> "$LOG"
  echo "link $n $(st '.ghlInfographic2PublicUrl')" >> "$LOG"
  state_set ".messagesDelivered = (((.messagesDelivered // []) | map(select(.n != $n))) + [{\"n\": $n, \"messageId\": \"fixture-$n\", \"chatId\": \"9999999999\"}])"
  return 0
}
# Stage one: the announcement, the org chart, the Command Center link, the hint.
send 1
[[ -n "$(st '.infographic1Url')" ]] && send 2
[[ -n "$(st '.commandCenterUrl')" ]] && send 6
send 7
# Stage two: only what exists and is not held.
case ",${ZHC_QUALITY_HELD:-}," in *,flow_diagram,*) : ;; *) [[ -n "$(st '.infographic2Url')" ]] && send 3 ;; esac
if [[ "${ZHC_VIDEO_STATUS:-}" == "pass" || "${ZHC_VIDEO_STATUS:-}" == "ok" ]]; then
  [[ -n "$(st '.celebrationVideoUrl')" ]] && send 4
fi
case ",${ZHC_QUALITY_HELD:-}," in *,closeout_docs,*) : ;; *) [[ -n "$(st '.notionRootPageUrl')" ]] && send 5 ;; esac
exit 0
STUB

  # Delivery verification (the same real receipt shape test-closeout-without-notion.sh
  # uses): the artifactDigest is the exact one the completion check computes from
  # the state, and every slot the sender confirmed is listed, so a closeout that
  # truly delivered can reach done. A fake digest or a lone slot 1 cannot.
  cat > "$SK/37-zhc-closeout/scripts/verify-telegram-delivery.sh" <<'STUB'
#!/usr/bin/env bash
set -u
_h="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="${ZHC_STATE_FILE:?}"
_verify="$(python3 - "$STATE" "$_h/../../23-ai-workforce-blueprint/scripts" <<'PY'
import json, sys
sys.path.insert(0, sys.argv[2])
import workforce_completion as wc
state = json.load(open(sys.argv[1]))
slots = sorted({int(m["n"]) for m in state.get("messagesDelivered", []) if m.get("messageId")} | {1, 6, 7})
print(json.dumps({
    "status": "pass",
    "authority": "gateway-json-registry",
    "buildId": state.get("buildId"),
    "artifactDigest": wc.closeout_artifact_digest(state),
    "results": [{"n": n, "required": True, "verdict": "pass-present", "messageId": "fixture-%d" % n} for n in slots],
}))
PY
)"
python3 "$_h/../../23-ai-workforce-blueprint/scripts/workforce_state.py" jq "$STATE" \
  ".telegramDeliveryVerification = $_verify" || exit 1
exit 0
STUB
  cat > "$SK/37-zhc-closeout/scripts/send-operator-summary.sh" <<STUB
#!/usr/bin/env bash
set -u
echo "called" >> "$WORK/operator-summary.log"
jq -c '{held:(.qualityHeld // []), skipped:(.closeoutSkippedLegs // [] | map(.leg)), waived:(.closeoutWaivedLegs // [])}' "\${ZHC_STATE_FILE:?}" >> "$WORK/operator-summary.log" 2>/dev/null
exit 0
STUB

  cat > "$BOX/bin/openclaw" <<'STUB'
#!/usr/bin/env bash
case "${1:-}" in
  cron)    printf '{"uuid":"fixture-closeout-resume"}\n'; exit 0 ;;
  gateway) printf '{"status":"ok"}\n'; exit 0 ;;
  message) printf '%s\n' "$*" >> "${OC_LOG:-/dev/null}"; printf '{"messageId":"fixture-%s"}\n' "$(date +%s%N)"; exit 0 ;;
  *)       exit 0 ;;
esac
STUB

  # The media-library upload: one shot, like the real one. Logs "upload" and writes
  # the durable public link the stage-two follow-ups must carry.
  cat > "$SK/37-zhc-closeout/scripts/upload-ghl-media.sh" <<'STUB'
#!/usr/bin/env bash
set -u
STATE_FILE="${ZHC_STATE_FILE:-$HOME/.openclaw/workspace/.workforce-build-state.json}"
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib-closeout-state.sh"
[[ "$(jq -r '.ghlMediaUploaded // empty' "$STATE_FILE")" == "true" ]] && exit 0
echo "upload" >> "${FIN_LOG:-/dev/null}"
state_set '.ghlMediaUploaded = true | .ghlInfographic2PublicUrl = "https://storage.example.test/inf2-public.png"'
exit 0
STUB
  chmod +x "$SK/37-zhc-closeout/scripts/upload-ghl-media.sh"
  # Operator chat, resolved by the shared resolver from the box config.
  printf '{"env":{"vars":{"OPERATOR_ESCALATION_CHAT_ID":"8888888888"}}}\n' > "$OC/openclaw.json"

  chmod +x "$SK/23-ai-workforce-blueprint/scripts/"*.sh \
           "$SK/37-zhc-closeout/scripts/create-notion-closeout.sh" \
           "$SK/37-zhc-closeout/scripts/generate-celebration-video.sh" \
           "$SK/37-zhc-closeout/scripts/generate-infographics.sh" \
           "$SK/37-zhc-closeout/scripts/qc-rate-artifacts.sh" \
           "$SK/37-zhc-closeout/scripts/ensure-notion-parent-page.sh" \
           "$SK/37-zhc-closeout/scripts/send-telegram-celebration.sh" \
           "$SK/37-zhc-closeout/scripts/verify-telegram-delivery.sh" \
           "$SK/37-zhc-closeout/scripts/send-operator-summary.sh" \
           "$WORK/orgchart-qc.sh" "$BOX/bin/openclaw" 2>/dev/null
  return 0
}

# Fixture state: a finished build, nothing delivered yet.
seed_state() {
  local STATE="$1" BUILD_ID="22222222-2222-2222-2222-222222222222"
  jq -n --arg bid "$BUILD_ID" '{
    version: 1, companySlug: "fixture-co", companyName: "Fixture Co",
    ownerChat: 9999999999, ownerName: "Test Owner", agentName: "TestCEO",
    interviewComplete: true, interviewQc: {status: "pass", reasons: []},
    buildId: $bid, buildCompletedAt: "2026-06-01T00:00:00Z",
    completionVerification: {version: 1, buildId: $bid, companyId: "fixture-co",
                             status: "verified", checkedAt: "2026-06-01T00:00:00Z",
                             unmetRequirements: [], inputDigest: "fixture", artifactDigest: "fixture"},
    commandCenterStatus: "done", commandCenterUrl: "https://cc.example.test/",
    commandCenterBuildFresh: true, commandCenterWorkspacesSeeded: true,
    commandCenterDepartmentsSynced: true, commandCenterMdContentSynced: true,
    commandCenterDashboardContentSeeded: true, commandCenterDeptRuntimeParity: true,
    commandCenterTenantReady: true,
    closeoutStatus: "pending", departments: [], qualityHeld: [], qualityRatings: {}
  }' > "$STATE"
}

# run_box <box> <state> <log> [extra run-closeout args...]
run_box() {
  local BOX="$1" STATE="$2" LOG="$3"; shift 3
  local -a e=(
    "PATH=$BOX/bin:/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"
    "HOME=$BOX" "TMPDIR=$WORK" "FIN_LOG=$LOG" "OC_LOG=$WORK/oc.log"
    "ZHC_SKIP_TG_PREFLIGHT=1" "ZHC_SKIP_ROUTING_PREFLIGHT=1" "OPENCLAW_ROOT=$BOX/.openclaw"
    "ZHC_SKIP_PROVIDER_SMOKE=${FIN_SKIP_SMOKE:-1}"
    "ZHC_ORGCHART_QC_SCRIPT=$WORK/orgchart-qc.sh"
    "ZHC_STATE_FILE=$STATE" "WORKFORCE_BUILD_STATE_FILE=$STATE"
  )
  [[ -n "${FIN_KIE:-}" ]]    && e+=("KIE_API_KEY=$FIN_KIE")
  [[ -n "${FIN_NOTION:-}" ]] && e+=("NOTION_API_TOKEN=$FIN_NOTION")
  [[ -n "${FIN_RATE:-}" ]]   && e+=("FIN_RATE_SCORE=$FIN_RATE")
  [[ -n "${FIN_DAY:-}" ]]    && e+=("ZHC_HOLD_TODAY=$FIN_DAY")
  env -i "${e[@]}" bash "$BOX/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh" "$@"
}

# ============================================================== C1 + C2 ====
echo
echo "--- C1: no kie.ai key, no Notion token -> stage one still delivers, partial ---"
BOX1="$WORK/box1"; build_box "$BOX1" || { echo "fixture build failed" >&2; exit 2; }
ST1="$BOX1/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST1"
LOG1="$WORK/c1.log"; : > "$LOG1"
# provider probe fails (C2) and is a warning; skip the built-in smoke so the
# stub verifier below stands in for it.
mkdir -p "$BOX1/.openclaw/skills/scripts"
printf '#!/usr/bin/env bash\nexit 3\n' > "$BOX1/.openclaw/skills/scripts/smoke-test-provider-capabilities.sh"
chmod +x "$BOX1/.openclaw/skills/scripts/smoke-test-provider-capabilities.sh"
FIN_SKIP_SMOKE=0
rc=0; run_box "$BOX1" "$ST1" "$LOG1" > "$WORK/c1.out" 2>&1 || rc=$?
echo "    rc=$rc"

if [[ "$rc" -eq 0 || "$rc" -eq 1 ]]; then pass "C1 run-closeout exited ($rc) without a hard gate refusal"; else fail "C1 run-closeout exited $rc"; fi
grep -qx 'send 1' "$LOG1" && pass "C1 stage one announcement (slot 1) delivered" || fail "C1 stage one announcement NOT delivered"
grep -qx 'send 2' "$LOG1" && pass "C1 stage one org chart (slot 2) delivered" || fail "C1 stage one org chart NOT delivered"
grep -qx 'send 6' "$LOG1" && pass "C1 stage one Command Center link (slot 6) delivered" || fail "C1 Command Center link NOT delivered"
grep -qx 'send 3' "$LOG1" && fail "C1 kie.ai picture two was sent with no kie.ai key" || pass "C1 kie.ai item skipped with no key"
grep -qx 'send 4' "$LOG1" && fail "C1 celebration video was sent with no kie.ai key" || pass "C1 celebration video skipped with no key"
grep -qx 'send 5' "$LOG1" && fail "C1 Notion was sent with no Notion token" || pass "C1 Notion skipped with no token"

[[ -s "$WORK/operator-summary.log" ]] && pass "C1 partial closeout sends the operator summary" || fail "C1 partial closeout did NOT send the operator summary"
c1_status="$(jq -r '.closeoutStatus // "absent"' "$ST1")"
[[ "$c1_status" == "partial" ]] && pass "C1 final closeoutStatus=partial" || fail "C1 final closeoutStatus=$c1_status (expected partial)"
c1_skipped="$(jq -r '.closeoutSkippedLegs // [] | map(.leg) | join(",")' "$ST1")"
case "$c1_skipped" in *kie-ai*) pass "C1 partial names the missing kie.ai items" ;; *) fail "C1 partial does not name kie-ai (got: $c1_skipped)" ;; esac
case "$c1_skipped" in *notion*) pass "C1 partial names the missing Notion" ;; *) fail "C1 partial does not name notion (got: $c1_skipped)" ;; esac

echo
echo "--- C2: failing provider probe is a warning, not a block ---"
case "$c1_skipped" in *provider-probe*) pass "C2 provider probe failure recorded as a warning" ;; *) fail "C2 provider probe failure not recorded (got: $c1_skipped)" ;; esac
jq -r '.closeoutSkippedLegs // [] | map(select(.leg == "provider-probe")) | length' "$ST1" | grep -q '^1$' \
  && grep -q provider-probe "$WORK/operator-summary.log" && pass "C2 the provider-probe warning is in the operator summary" || fail "C2 provider-probe warning missing from the operator summary"
grep -q 'providerSmokeBuildId' "$ST1" && fail "C2 a FAILED provider probe was recorded as passing" || pass "C2 failed probe not recorded as passing"
grep -q '"blocked-provider-mismatch"' "$ST1" && fail "C2 closeout was blocked on the provider probe" || pass "C2 closeout not blocked on the provider probe"

# ============================================================== C9 =========
# L8: a missing kie.ai key OR a missing Notion token skips ONLY that item's
# legs -- never the other provider's. C1 covers both keys missing at once, which
# a "one missing key fails everything" bug would also pass by skipping
# everything; these cases hold the OTHER key present, so the surviving provider
# must still deliver. The mutation proves the test discriminates.
echo
echo "--- C9a: kie.ai key missing ONLY, Notion token present -> Notion still runs ---"
BOX9A="$WORK/box9a"; build_box "$BOX9A" || exit 2
ST9A="$BOX9A/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST9A"
LOG9A="$WORK/c9a.log"; : > "$LOG9A"
rc=0
FIN_SKIP_SMOKE=1 FIN_NOTION=fixture-notion run_box "$BOX9A" "$ST9A" "$LOG9A" > "$WORK/c9a.out" 2>&1 || rc=$?
[[ "$rc" -eq 0 || "$rc" -eq 1 ]] && pass "C9a run-closeout exited ($rc) without a hard refusal" || fail "C9a run-closeout exited $rc"
grep -qx 'send 5' "$LOG9A" && pass "C9a Notion delivered although only the kie.ai key was missing" \
  || fail "C9a Notion skipped although its token was present (a missing kie.ai key must skip only kie.ai items)"
grep -qx 'send 4' "$LOG9A" && fail "C9a celebration video sent with no kie.ai key" || pass "C9a kie.ai video skipped (needs kie.ai)"
jq -r '.closeoutSkippedLegs // [] | map(.leg) | join(",")' "$ST9A" | grep -q 'notion' \
  && fail "C9a Notion recorded as skipped although its token was present" || pass "C9a Notion not recorded as skipped"
c9a_status="$(jq -r '.closeoutStatus // "absent"' "$ST9A")"
[[ "$c9a_status" == "partial" || "$c9a_status" == "done" ]] && pass "C9a closeout completes (status=$c9a_status), not blocked" \
  || fail "C9a closeout did not complete (status=$c9a_status)"

echo
echo "--- C9b: Notion token missing ONLY, kie.ai key present -> kie.ai items still run ---"
BOX9B="$WORK/box9b"; build_box "$BOX9B" || exit 2
ST9B="$BOX9B/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST9B"
LOG9B="$WORK/c9b.log"; : > "$LOG9B"
rc=0
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie run_box "$BOX9B" "$ST9B" "$LOG9B" > "$WORK/c9b.out" 2>&1 || rc=$?
[[ "$rc" -eq 0 || "$rc" -eq 1 ]] && pass "C9b run-closeout exited ($rc) without a hard refusal" || fail "C9b run-closeout exited $rc"
grep -qx 'send 3' "$LOG9B" && pass "C9b picture two delivered although only the Notion token was missing" \
  || fail "C9b picture two skipped although the kie.ai key was present (a missing Notion token must skip only Notion)"
grep -qx 'send 4' "$LOG9B" && pass "C9b celebration video delivered although only the Notion token was missing" \
  || fail "C9b video skipped although the kie.ai key was present"
grep -qx 'send 5' "$LOG9B" && fail "C9b Notion sent with no token" || pass "C9b Notion skipped (needs its token)"
jq -r '.closeoutSkippedLegs // [] | map(.leg) | join(",")' "$ST9B" | grep -q 'kie-ai' \
  && fail "C9b kie-ai recorded as skipped although its key was present" || pass "C9b kie-ai not recorded as skipped"
c9b_status="$(jq -r '.closeoutStatus // "absent"' "$ST9B")"
[[ "$c9b_status" == "partial" || "$c9b_status" == "done" ]] && pass "C9b closeout completes (status=$c9b_status), not blocked" \
  || fail "C9b closeout did not complete (status=$c9b_status)"

# Mutation: one missing key that fails the WHOLE closeout must be caught by C9a
# (no Notion delivery) -- otherwise the test cannot tell the two behaviours apart.
echo
echo "--- C9 MUT: a key that fails the whole closeout must be caught ---"
BOX9M="$WORK/box9m"; build_box "$BOX9M" || exit 2
ST9M="$BOX9M/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST9M"
python3 - "$BOX9M/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh" <<'PY'
import sys
p=sys.argv[1]; s=open(p).read()
old='''  log "WARN" "preflight: KIE_API_KEY not set -- skipping kie.ai items (picture two, celebration video); everything else runs"
  _zhc_skip_leg "kie-ai" "KIE_API_KEY not set"'''
assert old in s, "preflight block moved; update the mutation"
open(p,"w").write(s.replace(old,'''  log "ERROR" "preflight: KIE_API_KEY not set -- failing the closeout"
  exit 1'''))
PY
LOG9M="$WORK/c9m.log"; : > "$LOG9M"
FIN_SKIP_SMOKE=1 FIN_NOTION=fixture-notion run_box "$BOX9M" "$ST9M" "$LOG9M" > "$WORK/c9m.out" 2>&1 || true
grep -qx 'send 5' "$LOG9M" && fail "C9 MUT: mutating run-closeout did not change behaviour; C9a does not discriminate" \
  || pass "C9 MUT: the old fail-whole-closeout behaviour IS caught (Notion went undelivered)"

# ============================================================== C3 =========
echo
echo "--- C3: held item retried on day two, stops after day three ---"
BOX3="$WORK/box3"; build_box "$BOX3" || exit 2
ST3="$BOX3/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST3"
jq '.qualityHeld = ["flow_diagram"] | .qualityHeldAttempts = {"flow_diagram": {"days": ["2026-06-01"], "best": "6"}}' "$ST3" > "$ST3.t" && mv "$ST3.t" "$ST3"
LOG3="$WORK/c3.log"; : > "$LOG3"
# Day two: the generator must run again (a fresh retry).
rc=0
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_RATE=6 FIN_DAY=2026-06-02 \
  run_box "$BOX3" "$ST3" "$LOG3" > "$WORK/c3d2.out" 2>&1 || rc=$?
grep -q '^generate workflow' "$LOG3" && pass "C3 held item regenerated on day two" || fail "C3 held item NOT regenerated on day two"
d3_days="$(jq -r '.qualityHeldAttempts.flow_diagram.days | length' "$ST3")"
[[ "$d3_days" == "2" ]] && pass "C3 day two recorded (2 days tried)" || fail "C3 day count=$d3_days (expected 2)"
# Second fire on the SAME day: no regeneration.
: > "$LOG3"
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_RATE=6 FIN_DAY=2026-06-02 \
  run_box "$BOX3" "$ST3" "$LOG3" > "$WORK/c3d2b.out" 2>&1 || true
grep -q '^generate workflow' "$LOG3" && fail "C3 held item regenerated TWICE in one day" || pass "C3 held item not regenerated twice in one day"
# Day three.
: > "$LOG3"
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_RATE=6 FIN_DAY=2026-06-03 \
  run_box "$BOX3" "$ST3" "$LOG3" > "$WORK/c3d3.out" 2>&1 || true
grep -q '^generate workflow' "$LOG3" && pass "C3 held item regenerated on day three" || fail "C3 held item NOT regenerated on day three"
# Day four: after three days, no more regeneration and one reported line.
: > "$LOG3"; : > "$WORK/operator-summary.log"
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_RATE=6 FIN_DAY=2026-06-04 \
  run_box "$BOX3" "$ST3" "$LOG3" > "$WORK/c3d4.out" 2>&1 || true
grep -q '^generate workflow' "$LOG3" && fail "C3 held item regenerated after day three" || pass "C3 held item stops regenerating after day three"
fin="$(jq -r '.closeoutFinalizedHolds // [] | map(.key) | join(",")' "$ST3")"
case "$fin" in *flow_diagram*) pass "C3 finalized hold recorded" ;; *) fail "C3 finalized hold missing (got: $fin)" ;; esac
jq -r '.closeoutFinalizedHolds // [] | map(.bestScore) | join(",")' "$ST3" | grep -q '6' \
  && pass "C3 finalized hold carries the best score" || fail "C3 finalized hold has no best score"
grep -q 'quality-held:flow_diagram' "$ST3" && pass "C3 finalized hold is reported in the operator summary list" \
  || fail "C3 finalized hold is not in the operator summary list"
"$REPO/37-zhc-closeout/scripts/run-closeout.sh" --help >/dev/null 2>&1 || true
jq -r '.qualityHeld // [] | join(",")' "$ST3" | grep -q flow_diagram \
  && fail "C3 finalized hold still blocks done (still in qualityHeld)" || pass "C3 finalized hold no longer blocks done"

# ============================================================== C4 =========
echo
echo "--- C4: --redeliver sends once, never twice ---"
BOX4="$WORK/box4"; build_box "$BOX4" || exit 2
ST4="$BOX4/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST4"
jq '.infographic1Url = "file:///fixture/org.png" | .messagesDelivered = []' "$ST4" > "$ST4.t" && mv "$ST4.t" "$ST4"
LOG4="$WORK/c4.log"; : > "$LOG4"
rc=0
FIN_SKIP_SMOKE=1 run_box "$BOX4" "$ST4" "$LOG4" --redeliver > "$WORK/c4a.out" 2>&1 || rc=$?
[[ "$rc" -eq 0 ]] && pass "C4 --redeliver exited 0" || fail "C4 --redeliver exited $rc"
c4_sends="$(grep -c '^send 1$' "$LOG4" 2>/dev/null || true)"
[[ "${c4_sends:-0}" == "1" ]] && pass "C4 --redeliver sent stage one exactly once" || fail "C4 --redeliver sent stage one ${c4_sends:-0} times (expected 1)"
grep -q '^generate ' "$LOG4" && fail "C4 --redeliver regenerated an artifact" || pass "C4 --redeliver regenerated nothing"
rc=0
FIN_SKIP_SMOKE=1 run_box "$BOX4" "$ST4" "$LOG4" --redeliver > "$WORK/c4b.out" 2>&1 || rc=$?
c4_sends2="$(grep -c '^send 1$' "$LOG4" 2>/dev/null || true)"
[[ "${c4_sends2:-0}" == "1" ]] && pass "C4 a second --redeliver sent stage one zero more times" || fail "C4 a second --redeliver re-sent stage one (total ${c4_sends2:-0})"


# ============================================================ C2b ==========
echo
echo "--- C2b: every key present, provider probe failing -> warning, still reaches done, summary sent ---"
BOX2="$WORK/box2"; build_box "$BOX2" || exit 2
ST2="$BOX2/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST2"
mkdir -p "$BOX2/.openclaw/skills/scripts"
printf '#!/usr/bin/env bash\nexit 3\n' > "$BOX2/.openclaw/skills/scripts/smoke-test-provider-capabilities.sh"
chmod +x "$BOX2/.openclaw/skills/scripts/smoke-test-provider-capabilities.sh"
LOG2="$WORK/c2.log"; : > "$LOG2"; : > "$WORK/operator-summary.log"
rc=0
FIN_SKIP_SMOKE=0 FIN_KIE=fixture-kie FIN_NOTION=fixture-notion run_box "$BOX2" "$ST2" "$LOG2" > "$WORK/c2.out" 2>&1 || rc=$?
c2_status="$(jq -r '.closeoutStatus // "absent"' "$ST2")"
case "$c2_status" in
  done) pass "C2b a provider-probe warning does not fail or block the closeout: it reaches done (status=$c2_status)" ;;
  *) fail "C2b closeoutStatus=$c2_status (with every key present and only a warning, the closeout must reach done; partialReason=$(jq -c '.closeoutPartialReason // .closeoutPartialArtifacts // null' "$ST2"))" ;;
esac
jq -e '(.closeoutPartialArtifacts // []) | any(. == "provider-probe" or . == "routing")' "$ST2" >/dev/null 2>&1 \
  && fail "C2b a warning leg was counted as a soft failure (listed as a partial artifact)" || pass "C2b the provider-probe warning is not counted as a soft failure"
grep -q provider-probe "$WORK/operator-summary.log" && pass "C2b the operator summary was sent and names the warning" || fail "C2b operator summary not sent / does not name the warning"

# ---- C3 additions: a finalized hold is never delivered; the operator is told ----
echo
echo "--- C3b: finalized hold is never delivered, operator told ---"
# Day four ran above (hold finalized). Day five: another fire must still not deliver slot 3.
: > "$LOG3"
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_RATE=6 FIN_DAY=2026-06-05 \
  run_box "$BOX3" "$ST3" "$LOG3" > "$WORK/c3d5.out" 2>&1 || true
grep -qx 'send 3' "$LOG3" && fail "C3b the finalized below-8.5 picture two was SENT to the client" || pass "C3b the finalized below-8.5 picture two is never sent"
jq -e '(.messagesDelivered // []) | any(.[]; .n == 3)' "$ST3" >/dev/null 2>&1 \
  && fail "C3b slot 3 is marked delivered for a finalized hold" || pass "C3b slot 3 is not marked delivered for a finalized hold"
grep -q "Quality gate HOLD" "$WORK/oc.log" 2>/dev/null && pass "C3b the operator got a direct hold notice" || fail "C3b no direct operator hold notice was sent"
grep -q "HOLD FINALIZED" "$WORK/oc.log" 2>/dev/null && pass "C3b the operator got a finalized-hold notice" || fail "C3b no finalized-hold notice"
# Mutation: the old behaviour (held list = .qualityHeld only) must let slot 3 out.
BOX3M="$WORK/box3m"; build_box "$BOX3M" || exit 2
ST3M="$BOX3M/.openclaw/workspace/.workforce-build-state.json"; cp "$ST3" "$ST3M"
jq 'del(.messagesDelivered)' "$ST3M" > "$ST3M.t" && mv "$ST3M.t" "$ST3M"
python3 - "$BOX3M/.openclaw/skills/37-zhc-closeout/scripts/run-closeout.sh" <<'PY'
import sys
p=sys.argv[1]; s=open(p).read()
old="""state_get '((.qualityHeld // []) + ((.closeoutFinalizedHolds // []) | map(.key)) | unique) | join(",")'"""
assert old in s
open(p,"w").write(s.replace(old,"""state_get '.qualityHeld | join(",")'"""))
PY
LOG3M="$WORK/c3m.log"; : > "$LOG3M"
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_RATE=6 FIN_DAY=2026-06-06 \
  run_box "$BOX3M" "$ST3M" "$LOG3M" > "$WORK/c3m.out" 2>&1 || true
grep -qx 'send 3' "$LOG3M" && pass "C3b MUT: with the finalized keys left out of the held list, slot 3 IS sent (the test would have caught it)" \
  || fail "C3b MUT: removing the fix did not let slot 3 out; the test does not discriminate"

# ============================================================== C5 =========
echo
echo "--- C5: the REAL sender never ships a finalized hold (and a mutated sender does) ---"
build_real_sender_box() {
  local BOX="$1"; build_box "$BOX" || return 1
  local SK="$BOX/.openclaw/skills/37-zhc-closeout/scripts"
  cp "$SRC37/send-telegram-celebration.sh" "$SRC37/closeout_facts.py" "$SK/" || return 1
  cp "$SRC23/department_layout.py" "$SRC23/department_groups.py" "$BOX/.openclaw/skills/23-ai-workforce-blueprint/scripts/" || return 1
  cat > "$BOX/bin/openclaw" <<'STUB'
#!/usr/bin/env bash
case "${1:-}" in
  message) printf '%s\n' "$*" >> "${OC_LOG:-/dev/null}"; printf '{"messageId":"4242"}\n'; exit 0 ;;
  *) exit 0 ;;
esac
STUB
  chmod +x "$BOX/bin/openclaw" "$SK/send-telegram-celebration.sh"
}
BOX5="$WORK/box5"; build_real_sender_box "$BOX5" || { echo "fixture build failed" >&2; exit 2; }
ST5="$BOX5/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST5"
jq '.infographic2Url = "https://media.example.test/diagram-score6.png"
    | .closeoutFinalizedHolds = [{"key":"flow_diagram","bestScore":"6","finalizedAt":"2026-06-04T00:00:00Z"}]
    | .qualityHeld = [] | .messagesDelivered = []' "$ST5" > "$ST5.t" && mv "$ST5.t" "$ST5"
run_real_sender() {  # <box> <state> <oclog>  -- note: ZHC_QUALITY_HELD is deliberately EMPTY
  local BOX="$1" STATE="$2" OCL="$3"
  env -i "PATH=$BOX/bin:/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin" "HOME=$BOX" "TMPDIR=$WORK" \
    "OC_LOG=$OCL" "ZHC_STATE_FILE=$STATE" "WORKFORCE_BUILD_STATE_FILE=$STATE" "ZHC_QUALITY_HELD=" \
    "ZHC_VIDEO_STATUS=skipped" "ZHC_GATE_FLOW_DIAGRAM=held" \
    bash "$BOX/.openclaw/skills/37-zhc-closeout/scripts/send-telegram-celebration.sh"
}
OC5="$WORK/oc5.log"; : > "$OC5"
run_real_sender "$BOX5" "$ST5" "$OC5" > "$WORK/c5.out" 2>&1 || true
grep -q 'diagram-score6' "$OC5" && fail "C5 the real sender shipped a finalized below-8.5 diagram" || pass "C5 the real sender does not ship a finalized below-8.5 diagram"
jq -e '(.messagesDelivered // []) | any(.[]; .n == 3)' "$ST5" >/dev/null 2>&1 \
  && fail "C5 the real sender marked slot 3 delivered" || pass "C5 the real sender leaves slot 3 undelivered"
jq -e '(.messagesDelivered // []) | any(.[]; .n == 1)' "$ST5" >/dev/null 2>&1 \
  && pass "C5 control: the real sender still delivers stage one (the check is not vacuous)" || fail "C5 control: the real sender delivered nothing at all; this box cannot prove the hold"
# Mutation: sender without the finalized-ledger read ships it.
BOX5M="$WORK/box5m"; build_real_sender_box "$BOX5M" || exit 2
ST5M="$BOX5M/.openclaw/workspace/.workforce-build-state.json"; cp "$ST5" "$ST5M"
jq '.messagesDelivered = []' "$ST5M" > "$ST5M.t" && mv "$ST5M.t" "$ST5M"
python3 - "$BOX5M/.openclaw/skills/37-zhc-closeout/scripts/send-telegram-celebration.sh" <<'PY'
import sys
p=sys.argv[1]; s=open(p).read()
old='_held_list=",${ZHC_QUALITY_HELD:-},${_final_held},"'
assert old in s
open(p,"w").write(s.replace(old,'_held_list=",${ZHC_QUALITY_HELD:-},"'))
PY
OC5M="$WORK/oc5m.log"; : > "$OC5M"
run_real_sender "$BOX5M" "$ST5M" "$OC5M" > "$WORK/c5m.out" 2>&1 || true
grep -q 'diagram-score6' "$OC5M" && pass "C5 MUT: a sender that ignores the finalized ledger DOES ship it (the test would have caught it)" \
  || fail "C5 MUT: mutated sender did not ship it; the test does not discriminate"

# ============================================================== C6 =========
echo
echo "--- C6: media-library upload runs BEFORE the stage-two follow-ups, link present ---"
BOX6="$WORK/box6"; build_box "$BOX6" || exit 2
ST6="$BOX6/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST6"
LOG6="$WORK/c6.log"; : > "$LOG6"
FIN_SKIP_SMOKE=1 FIN_KIE=fixture-kie FIN_NOTION=fixture-notion run_box "$BOX6" "$ST6" "$LOG6" > "$WORK/c6.out" 2>&1 || true
up_line="$(grep -n '^upload$' "$LOG6" | head -1 | cut -d: -f1)"
s3_line="$(grep -n '^send 3$' "$LOG6" | head -1 | cut -d: -f1)"
s4_line="$(grep -n '^send 4$' "$LOG6" | head -1 | cut -d: -f1)"
[[ -n "$up_line" && -n "$s3_line" && "$up_line" -lt "$s3_line" ]] && pass "C6 upload precedes the picture-two message" || fail "C6 upload (line ${up_line:-none}) does not precede picture two (line ${s3_line:-none})"
[[ -n "$up_line" && -n "$s4_line" && "$up_line" -lt "$s4_line" ]] && pass "C6 upload precedes the video message" || fail "C6 upload (line ${up_line:-none}) does not precede the video (line ${s4_line:-none})"
grep -qx 'link 3 https://storage.example.test/inf2-public.png' "$LOG6" && pass "C6 the picture-two message carries the durable open-it-directly link" || fail "C6 picture two was sent without the durable link"

# ============================================================== C7 =========
echo
echo "--- C7: --redeliver never sends on a box that fails the interview or floor gate ---"
BOX7="$WORK/box7"; build_box "$BOX7" || exit 2
ST7="$BOX7/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST7"
jq '.interviewComplete = false | .interviewQc = {"status":"fail","reasons":["fixture"]} | .infographic1Url = "file:///fixture/org.png"' "$ST7" > "$ST7.t" && mv "$ST7.t" "$ST7"
LOG7="$WORK/c7.log"; : > "$LOG7"
FIN_SKIP_SMOKE=1 run_box "$BOX7" "$ST7" "$LOG7" --redeliver > "$WORK/c7a.out" 2>&1 || true
grep -q '^send ' "$LOG7" && fail "C7 --redeliver sent on a box whose interview QC failed" || pass "C7 --redeliver sends nothing when the interview QC failed"
BOX7B="$WORK/box7b"; build_box "$BOX7B" || exit 2
ST7B="$BOX7B/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST7B"
printf '#!/usr/bin/env bash\nexit 3\n' > "$BOX7B/.openclaw/skills/23-ai-workforce-blueprint/scripts/verify-zhc-standard.sh"
LOG7B="$WORK/c7b.log"; : > "$LOG7B"
FIN_SKIP_SMOKE=1 run_box "$BOX7B" "$ST7B" "$LOG7B" --redeliver > "$WORK/c7b.out" 2>&1 || true
grep -q '^send ' "$LOG7B" && fail "C7 --redeliver sent on a box that fails the department floor" || pass "C7 --redeliver sends nothing when the department floor is not met"
ST7C="$WORK/box7c-state.json"
BOX7C="$WORK/box7c"; build_box "$BOX7C" || exit 2
ST7C="$BOX7C/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST7C"
jq 'del(.buildCompletedAt)' "$ST7C" > "$ST7C.t" && mv "$ST7C.t" "$ST7C"
LOG7C="$WORK/c7c.log"; : > "$LOG7C"
FIN_SKIP_SMOKE=1 run_box "$BOX7C" "$ST7C" "$LOG7C" --redeliver > "$WORK/c7c.out" 2>&1 || true
grep -q '^send ' "$LOG7C" && fail "C7 --redeliver sent before the build was done" || pass "C7 --redeliver sends nothing before the build is done"

# ============================================================== C8 =========
echo
echo "--- C8: the REAL operator summary goes out once per closeout state (partial, then finished), never twice for one state ---"
BOX8="$WORK/box8"; build_box "$BOX8" || exit 2
cp "$SRC37/send-operator-summary.sh" "$BOX8/.openclaw/skills/37-zhc-closeout/scripts/send-operator-summary.sh" || exit 2
chmod +x "$BOX8/.openclaw/skills/37-zhc-closeout/scripts/send-operator-summary.sh"
ST8="$BOX8/.openclaw/workspace/.workforce-build-state.json"; seed_state "$ST8"
jq '.closeoutStatus = "partial"
    | .closeoutFinalizedHolds = [{"key":"flow_diagram","bestScore":6,"finalizedAt":"2026-06-04T00:00:00Z"}]' "$ST8" > "$ST8.t" && mv "$ST8.t" "$ST8"
OC8="$WORK/oc8.log"; : > "$OC8"
run_summary() {
  env -i "PATH=$BOX8/bin:/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin" "HOME=$BOX8" "TMPDIR=$WORK" \
    "OC_LOG=$OC8" "ZHC_STATE_FILE=$ST8" "ZHC_OPERATOR_CHAT_ID=8888888888" \
    bash "$BOX8/.openclaw/skills/37-zhc-closeout/scripts/send-operator-summary.sh" > /dev/null 2>&1 || true
}
count_sends() { grep -c 'message send' "$OC8" 2>/dev/null || true; }
run_summary
[[ "$(count_sends)" == "1" ]] && pass "C8 the partial summary was sent once" || fail "C8 partial summary sends=$(count_sends) (expected 1)"
grep -q 'PARTIAL' "$OC8" && pass "C8 the first summary says PARTIAL" || fail "C8 the first summary does not say PARTIAL"
run_summary
[[ "$(count_sends)" == "1" ]] && pass "C8 a second partial run did not send the partial summary again" || fail "C8 partial summary was sent twice (sends=$(count_sends))"
jq '.closeoutStatus = "generating"' "$ST8" > "$ST8.t" && mv "$ST8.t" "$ST8"
run_summary
[[ "$(count_sends)" == "2" ]] && pass "C8 the finished summary still went out after the partial one" || fail "C8 the finished summary was swallowed by the partial one (sends=$(count_sends))"
grep -q 'ZHC Closeout finished' "$OC8" && pass "C8 the second summary says finished" || fail "C8 the second summary does not say finished"
grep -q 'flow_diagram (best 6)' "$OC8" && pass "C8 the finished summary lists the finalized hold with its best score" || fail "C8 the finalized hold and its best score are missing from the summary"
run_summary
[[ "$(count_sends)" == "2" ]] && pass "C8 a second finished run did not send again" || fail "C8 finished summary was sent twice (sends=$(count_sends))"

echo
printf 'Total: %d passed, %d failed\n' "$PASS" "$FAIL"
[[ "$FAIL" -eq 0 ]] && exit 0 || exit 1
