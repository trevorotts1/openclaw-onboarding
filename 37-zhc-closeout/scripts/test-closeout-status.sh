#!/usr/bin/env bash
# test-closeout-status.sh -- FIN-D acceptance fixture (Dec 6 fixes, unit FIN-D).
#
# closeout-status.sh must be READ-ONLY and must name, on the STATUS line, WHICH
# OLD CHECK stopped a box. This fixture builds one fake box per old check, plus
# a finished box and a running box, and asserts:
#   * the STATUS line carries the expected check= token for that block
#   * the state file is BYTE-IDENTICAL before and after (no writes)
#   * every expected deliverable name appears, with a sent= token
#
# EXIT: 0 all PASS, 1 any FAIL, 2 environment.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
SUT="$REPO_ROOT/37-zhc-closeout/scripts/closeout-status.sh"

for _bin in bash jq python3 shasum timeout; do
  command -v "$_bin" >/dev/null 2>&1 || { echo "env: $_bin not found" >&2; exit 2; }
done
[[ -f "$SUT" ]] || { echo "env: $SUT not found" >&2; exit 2; }

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/fin-d-status.XXXXXX")"
trap '[[ -n "${KEEP_WORK:-}" ]] || rm -rf "$WORK"' EXIT
echo "fixture work dir: $WORK"

# ---- fake box: HOME/.openclaw/workspace holds the state file ----
make_box() { # name state-json
  local name="$1" json="$2"
  local box="$WORK/$name"
  mkdir -p "$box/home/.openclaw/workspace"
  printf '%s\n' "$json" > "$box/home/.openclaw/workspace/.workforce-build-state.json"
  echo "$box"
}

# run_status <box> -> stdout of the script, HOME pinned, 30s cap
run_status() {
  local box="$1"
  env -i PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    HOME="$box/home" TMPDIR="${TMPDIR:-/tmp}" \
    timeout 30 bash "$SUT" 2>&1
}

# The one assertion this unit exists for: on a fixture blocked at each old
# check, the STATUS line names it.
BASE='"companyName":"Fixture Co","companySlug":"fixture-co","buildCompletedAt":"2026-12-01T00:00:00Z"'

expect_check() { # label state-json expected-check-token
  local label="$1" json="$2" want="$3"
  local box out before after status_line
  box="$(make_box "$label" "{$json}")"
  before="$(shasum -a 256 "$box/home/.openclaw/workspace/.workforce-build-state.json" | awk '{print $1}')"
  out="$(run_status "$box")"; local rc=$?
  after="$(shasum -a 256 "$box/home/.openclaw/workspace/.workforce-build-state.json" | awk '{print $1}')"

  status_line="$(printf '%s\n' "$out" | sed -n 's/^STATUS: //p')"
  if [[ "$rc" -eq 0 && -n "$status_line" ]]; then
    pass "$label: exit 0 and one STATUS line"
  else
    fail "$label: expected exit 0 + STATUS line (rc=$rc); output: $(printf '%s' "$out" | head -3 | tr '\n' ' ')"
  fi
  if printf '%s' "$status_line" | grep -qF "check=$want"; then
    pass "$label: STATUS names the old check (check=$want)"
  else
    fail "$label: STATUS did not name check=$want; got: $status_line"
  fi
  if [[ "$before" == "$after" ]]; then
    pass "$label: state file unchanged (read-only)"
  else
    fail "$label: state file CHANGED $before -> $after"
  fi
}

echo "--- blocked at each old check ---"
expect_check interview-incomplete \
  "\"interviewComplete\":false,\"interviewQc\":{\"status\":\"fail\"},\"closeoutStatus\":\"blocked-interview-incomplete\",\"closeoutBlockReason\":\"interviewQc.status=fail\"}" \
  "interviewQc-gate:interview-incomplete"

expect_check qc-pending \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pending\"},\"closeoutStatus\":\"blocked-qc-pending\"}" \
  "interviewQc-gate:qc-pending"

expect_check floor \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-floor-incomplete\",\"closeoutBlockReason\":\"verify-zhc-standard rc=3 (department floor not met on disk)\"}" \
  "verify-zhc-standard:department-floor"

expect_check libraries \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-libraries-incomplete\"}" \
  "verify-zhc-standard:libraries"

expect_check verifier-missing \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-verifier-missing\"}" \
  "verifier-missing"

expect_check wiring \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-wiring-incomplete\"}" \
  "verify-wiring"

expect_check routing \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-routing-defect\"}" \
  "verify-routing"

expect_check provider \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-provider-mismatch\"}" \
  "smoke-test-provider-capabilities"

expect_check preflight-telegram \
  "\"closeoutStatus\":\"failed\",\"closeoutFailureReason\":\"preflight: Telegram gateway not reachable or not healthy -- cannot deliver celebration messages; resolve gateway before retrying\"}" \
  "preflight:Telegram"

expect_check finalize-telegram \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"failed\",\"closeoutFailureReason\":\"telegram-unconfirmed: msg 2 (verify rc=1)\"}" \
  "telegram-delivery-confirmation"

expect_check finalize-critical \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"failed\",\"closeoutFailureReason\":\"critical-failed: infographic-1,telegram\"}" \
  "finalize:critical-legs"

expect_check phantom-guard \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"partial\",\"closeoutPartialReason\":\"phantom-closeout-guard: infographic1Url-missing\"}" \
  "none:soft-failed-legs"

echo "--- finished and running boxes ---"
expect_check finished \
  "$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"done\",\"closeoutCompletedAt\":\"2026-12-06T00:00:00Z\"}" \
  "none:finished"

expect_check not-built \
  "\"interviewComplete\":false,\"closeoutStatus\":\"pending\"}" \
  "build-not-complete"

echo "--- deliverables + sent times + blockers ---"
BOX="$(make_box rich "{$BASE,\"interviewComplete\":true,\"interviewQc\":{\"status\":\"pass\"},\"closeoutStatus\":\"blocked-interview-incomplete\",
  \"commandCenterUrl\":\"https://cc.example.invalid\",
  \"infographic1Url\":\"file:///chart.png\",
  \"celebrationVideoUrl\":\"https://video.example.invalid/v.mp4\",
  \"notionRootPageUrl\":\"https://notion.example.invalid/doc\",
  \"closeoutDeliverables\":{\"n8nWired\":\"skipped\"},
  \"messagesDelivered\":[{\"n\":1,\"messageId\":\"m1\",\"chatId\":\"1\",\"ts\":\"2026-12-06T04:00:00Z\"},
                        {\"n\":2,\"status\":\"send-failed\",\"reason\":\"no id\",\"ts\":\"2026-12-06T04:05:00Z\"}],
  \"closeoutBlockers\":[{\"class\":\"org-chart-not-rendered\",\"reason\":\"playwright missing\",\"since\":\"2026-12-05T00:00:00Z\",\"cleared\":false},
                       {\"class\":\"old-cleared\",\"reason\":\"resolved\",\"since\":\"2026-12-01T00:00:00Z\",\"cleared\":true}]}")"
OUT="$(run_status "$BOX")"

for leg in command-center infographic-1 infographic-2 video notion-doc n8n; do
  if printf '%s' "$OUT" | grep -q "^DELIVERABLE  $leg "; then
    pass "deliverables: $leg line present"
  else
    fail "deliverables: $leg line missing"
  fi
done

for pair in "infographic-1:present" "infographic-2:missing" "video:present" "notion-doc:present" "command-center:present"; do
  leg="${pair%%:*}"; want="${pair##*:}"
  if printf '%s' "$OUT" | grep -qE "^DELIVERABLE  $leg +$want "; then
    pass "deliverables: $leg = $want"
  else
    fail "deliverables: $leg not $want; got: $(printf '%s' "$OUT" | grep "^DELIVERABLE  $leg " | head -1)"
  fi
done

if printf '%s' "$OUT" | grep -q "^DELIVERABLE  infographic-1 .*@ 2026-12-06T04:05:00Z"; then
  pass "deliverables: infographic-1 carries the send time of its slot (msg 2)"
else
  fail "deliverables: infographic-1 send time not shown; got: $(printf '%s' "$OUT" | grep '^DELIVERABLE  infographic-1 ')"
fi

if printf '%s' "$OUT" | grep -q "slot 1  delivered .*ts=2026-12-06T04:00:00Z"; then
  pass "messages: slot 1 delivered with its ts"
else
  fail "messages: slot 1 line wrong"
fi
if printf '%s' "$OUT" | grep -q "slot 2  failed:no id"; then
  pass "messages: slot 2 shows the failure reason"
else
  fail "messages: slot 2 failure not shown"
fi

if printf '%s' "$OUT" | grep -q "org-chart-not-rendered"; then
  pass "blockers: open blocker is listed"
else
  fail "blockers: open blocker missing"
fi
if printf '%s' "$OUT" | grep -q "old-cleared"; then
  fail "blockers: a cleared blocker was printed"
else
  pass "blockers: cleared blocker is not printed"
fi

echo "--- no state file names what it checked ---"
EMPTY="$WORK/empty"; mkdir -p "$EMPTY/home/.openclaw"
OUT="$(run_status "$EMPTY")"; RC=$?
if [[ "$RC" -eq 2 ]]; then pass "no state: exit 2"; else fail "no state: expected exit 2, got $RC"; fi
if printf '%s' "$OUT" | grep -q "checked:"; then pass "no state: names the paths checked"; else fail "no state: did not name paths checked"; fi

echo "--- jq-free box still works via the persistent copy path ---"
# The script must not silently print nothing when jq is missing from PATH but the
# durable ~/.openclaw/bin/jq exists. Simulate by putting a wrapper there.
BJ="$WORK/boxjq"; mkdir -p "$BJ/home/.openclaw/workspace" "$BJ/home/.openclaw/bin"
printf '%s\n' "{$BASE,\"closeoutStatus\":\"done\",\"interviewQc\":{\"status\":\"pass\"}}" \
  > "$BJ/home/.openclaw/workspace/.workforce-build-state.json"
ln -sf "$(command -v jq)" "$BJ/home/.openclaw/bin/jq"
env -i PATH="/usr/bin:/bin:/usr/sbin:/sbin" HOME="$BJ/home" TMPDIR="${TMPDIR:-/tmp}" \
  timeout 30 bash "$SUT" > "$WORK/jqless.out" 2>&1
if grep -q "STATUS: done" "$WORK/jqless.out"; then
  pass "jq from ~/.openclaw/bin is found when PATH has none"
else
  fail "jq fallback: $(head -2 "$WORK/jqless.out" | tr '\n' ' ')"
fi

echo "--- DEC8 WS17-a(1): a status older than the newest run-closeout.sh reads STALE ---"
# A fake "installed run-closeout.sh" with a pinned mtime. The status is the
# operator Mac's shape: failed on preflight:Telegram on Nov 14, build never done.
FAKE_RC="$WORK/fake-run-closeout.sh"; : > "$FAKE_RC"; touch -t 202612080900 "$FAKE_RC"
OLD='"companyName":"Fixture Co","companySlug":"fixture-co","closeoutStatus":"failed","closeoutFailureReason":"preflight: Telegram gateway down","closeoutStartedAt":"2026-11-14T12:00:00Z","interviewComplete":true'
SBOX="$(make_box stale-old "{$OLD}")"
SB_BEFORE="$(shasum -a 256 "$SBOX/home/.openclaw/workspace/.workforce-build-state.json" | awk '{print $1}')"
SOUT="$(ZHC_RUN_CLOSEOUT_PATHS="$FAKE_RC" run_status "$SBOX")"
SB_AFTER="$(shasum -a 256 "$SBOX/home/.openclaw/workspace/.workforce-build-state.json" | awk '{print $1}')"
printf '%s' "$SOUT" | grep -q '^STATUS: failed .*| STALE (from 2026-11-14)$' \
  && pass "stale: STATUS line carries STALE (from 2026-11-14)" || fail "stale: no STALE label; got: $(printf '%s' "$SOUT" | grep '^STATUS')"
printf '%s' "$SOUT" | grep -q 'check=preflight:Telegram' \
  && pass "stale: the old check is still printed (nothing hidden)" || fail "stale: check token lost"
printf '%s' "$SOUT" | grep -q "^NOTE: STALE (from 2026-11-14).*NOT today's stop" \
  && pass "stale: a note says it is not today's stop" || fail "stale: no note"
printf '%s' "$SOUT" | grep -q '^TODAY: the build has not finished' \
  && pass "stale: unset build named as today's real stop" || fail "stale: no TODAY line for an unset build"
[[ "$SB_BEFORE" == "$SB_AFTER" ]] && pass "stale: state file byte-identical (read-only)" || fail "stale: state file changed"

# Fresh: status written AFTER the script's mtime must NOT be labelled.
FRESH='"companyName":"Fixture Co","companySlug":"fixture-co","closeoutStatus":"failed","closeoutFailureReason":"preflight: Telegram gateway down","closeoutStartedAt":"2999-01-01T00:00:00Z"'
FBOX="$(make_box stale-fresh "{$FRESH}")"
FOUT="$(ZHC_RUN_CLOSEOUT_PATHS="$FAKE_RC" run_status "$FBOX")"
printf '%s' "$FOUT" | grep -q 'STALE' && fail "fresh: a current status was labelled STALE" || pass "fresh: a current status is not labelled"

# No timestamp on record: age cannot be told, no label (and no crash).
NBOX="$(make_box stale-nots '{"companyName":"Fixture Co","companySlug":"fixture-co","closeoutStatus":"failed","closeoutFailureReason":"preflight: x"}')"
NOUT="$(ZHC_RUN_CLOSEOUT_PATHS="$FAKE_RC" run_status "$NBOX")"
printf '%s' "$NOUT" | grep -q '^STATUS: failed' && ! printf '%s' "$NOUT" | grep -q STALE \
  && pass "no timestamp: printed, not labelled" || fail "no timestamp: wrong output"

# Mutation: the same old status beside an OLDER run-closeout.sh is NOT stale
# (proves the label comes from the comparison, not from the date alone). The
# script is copied next to an old stand-in so no newer checkout copy is a candidate.
MUTDIR="$WORK/mutscripts"; mkdir -p "$MUTDIR"
cp "$SUT" "$MUTDIR/closeout-status.sh"; : > "$MUTDIR/run-closeout.sh"; touch -t 200001010000 "$MUTDIR/run-closeout.sh"
MBOX="$(make_box stale-mut "{$OLD}")"
MOUT="$(env -i PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin" HOME="$MBOX/home" TMPDIR="${TMPDIR:-/tmp}" \
  timeout 30 bash "$MUTDIR/closeout-status.sh" 2>&1)"
printf '%s' "$MOUT" | grep -q '^STATUS: failed' && ! printf '%s' "$MOUT" | grep -q STALE \
  && pass "mutation: not stale when no newer script exists" || fail "mutation: wrong; got: $(printf '%s' "$MOUT" | head -4 | tr '\n' ' ')"

echo ""
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]] || exit 1
exit 0
