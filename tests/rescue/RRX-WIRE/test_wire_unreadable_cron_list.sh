#!/usr/bin/env bash
# =============================================================================
# tests/rescue/RRX-WIRE/test_wire_unreadable_cron_list.sh
# =============================================================================
# RRX-018 CASE 2, restored. RR-E15d deleted test_wire_no_deliver.sh together
# with the pick-up scripts, and with it the only proof of this rule:
#
#   NEVER DECIDE BY GREP. When `openclaw cron list` cannot be parsed as JSON the
#   count is UNKNOWN, not "absent". register_intake_auth_cron (and the outbox
#   flush) must add NOTHING on an unknown. A text grep could read a job that was
#   not there, or miss one that was, and register a second delivering daily job.
#
# The REAL 65-rescue-receiver/wire.sh runs against a stub `openclaw` that
# records every argv vector. The recorder is proven live twice:
#   C0  the stub recorded the `cron list` read in the unreadable-list run;
#   C1  CONTROL: with a readable, empty JSON list the SAME fixture and the SAME
#       wire.sh DO record `cron add` for both daily jobs. A "recorded no add"
#       assertion against a recorder that cannot see an add passes for free; C1
#       shows this one can.
#
# Hermetic: temp dir only, synthetic enrollment values, no network, no real
# credential. Exit 0 = all pass. Exit 1 = one or more failed.
# =============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../../.." && pwd)"
RECEIVER="$REPO_ROOT/65-rescue-receiver"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== test_wire_unreadable_cron_list.sh ==="

WORK="$(mktemp -d "${TMPDIR:-/tmp}/rrx018-unreadable.XXXXXX")" || exit 1
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

# make_box <dir>: a box tree with the REAL wire.sh, the real helper, the two
# scripts the daily jobs run, and a stub `openclaw` that logs argv and answers
# `cron list` with $RR_STUB_LIST_ANSWER.
make_box() {
  _box="$1"
  _oc="$_box/.openclaw"
  mkdir -p "$_oc/skills/65-rescue-receiver" "$_oc/skills/shared-utils" \
           "$_oc/secrets" "$_oc/state" "$_box/bin"

  cp "$RECEIVER/wire.sh"                 "$_oc/skills/65-rescue-receiver/"
  cp "$RECEIVER/rr-intake-auth-check.sh" "$_oc/skills/65-rescue-receiver/"
  cp "$RECEIVER/rr_escalate.py"          "$_oc/skills/65-rescue-receiver/"
  # NO rr-readiness.sh: engine absent, the plain registration path.
  cp "$REPO_ROOT/shared-utils/rescue-env.sh" "$_oc/skills/shared-utils/"

  # Unenrolled on the reply leg (slug only): wire.sh still registers the two
  # daily jobs, so register_intake_auth_cron is reached with nothing in the way.
  printf 'RR_RECEIVER_URL=http://127.0.0.1:1/rr\nRR_BOX_SLUG=box-synthetic\n' \
    > "$_oc/secrets/.env"
  chmod 600 "$_oc/secrets/.env"

  cat > "$_box/bin/openclaw" <<'SH'
#!/usr/bin/env python3
import json, os, sys

argv = sys.argv[1:]
with open(os.environ["RR_STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\n")

if len(argv) >= 2 and argv[0] == "cron" and argv[1] == "list":
    sys.stdout.write(os.environ.get("RR_STUB_LIST_ANSWER", ""))
sys.exit(0)
SH
  chmod +x "$_box/bin/openclaw"
  : > "$_box/argv.jsonl"
}

# run_wire <box> <list-answer> -> prints wire.sh combined output; sets RC.
run_wire() {
  _b="$1"; _ans="$2"
  env \
    RR_ROOT="$_b/.openclaw" \
    OC_CONFIG_ROOT="$_b/.openclaw" \
    OC_PLATFORM=mac \
    OC_TARGET_MODE=launchd \
    OC_TARGET_ID=ai.openclaw.gateway \
    OC_SERVICE_LABEL=ai.openclaw.gateway \
    OC_SKIP_CLI_PROBE=1 \
    RR_STUB_LOG="$_b/argv.jsonl" \
    RR_STUB_LIST_ANSWER="$_ans" \
    HOME="$_b" \
    PATH="$_b/bin:$PATH" \
    bash "$_b/.openclaw/skills/65-rescue-receiver/wire.sh" 2>&1
}

# counts <argv.jsonl> -> "INTAKE FLUSH TOTAL LIST" cron add / list counts.
counts() {
  RR_STUB_LOG="$1" python3 - <<'PY'
import json, os
calls = []
with open(os.environ["RR_STUB_LOG"], encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if line:
            calls.append(json.loads(line))
def cron(act):
    return [c for c in calls if len(c) >= 2 and c[0] == "cron" and c[1] == act]
def adds(name):
    return [c for c in cron("add") if name in c]
print(len(adds("rr-intake-auth-check")), len(adds("rr-escalate-flush")),
      len(cron("add")), len(cron("list")))
PY
}

# -----------------------------------------------------------------------------
# CONTROL: a readable, empty JSON list. Both daily jobs must be ADDED, which
# proves the recorder can see an add and wire.sh reaches the add path here.
# -----------------------------------------------------------------------------
echo "--- control: cron list is readable JSON (empty) ---"
BOXC="$WORK/boxc"
make_box "$BOXC"
OUTC="$(run_wire "$BOXC" '{"jobs":[]}')"; RCC=$?
read -r CI CF CT CL <<EOF2
$(counts "$BOXC/argv.jsonl")
EOF2
[ "$RCC" -eq 0 ] \
  && pass "K0: wire.sh exits 0 on the control box" \
  || fail "K0: wire.sh exited $RCC on the control box; output: $OUTC"
[ "${CI:-x}" = "1" ] && [ "${CF:-x}" = "1" ] \
  && pass "C1: the recorder saw the intake add and the flush add on a readable list (the instrument can see an add)" \
  || fail "C1: control expected 1 intake add and 1 flush add, got intake=${CI:-?} flush=${CF:-?}; the recorder or the fixture is broken"

# -----------------------------------------------------------------------------
# CASE 2: `cron list` answers "not json". The count is UNKNOWN: add NOTHING.
# -----------------------------------------------------------------------------
echo "--- case 2: cron list is not JSON ---"
BOX2="$WORK/box2"
make_box "$BOX2"
OUT2="$(run_wire "$BOX2" 'not json')"; RC2=$?
read -r I2 F2 T2 L2 <<EOF2
$(counts "$BOX2/argv.jsonl")
EOF2

[ "$RC2" -eq 0 ] \
  && pass "B1: wire.sh exits 0 on an unenrolled box even when the cron list is unreadable" \
  || fail "B1: wire.sh exited $RC2, expected 0; output: $OUT2"

[ "${L2:-0}" -ge 1 ] 2>/dev/null \
  && pass "C0: the stub was reached and 'cron list' was read ($L2 time(s)); the recorder is live" \
  || fail "C0: no 'cron list' recorded; the stub was never reached, the instrument is dead"

[ "${I2:-x}" = "0" ] \
  && pass "B2: register_intake_auth_cron added NOTHING on an UNKNOWN count" \
  || fail "B2: the intake auth cron was added on an unreadable cron list (adds: ${I2:-?})"
[ "${F2:-x}" = "0" ] \
  && pass "B3: the outbox flush was not added on an UNKNOWN count either" \
  || fail "B3: the outbox flush was added on an unreadable cron list (adds: ${F2:-?})"
[ "${T2:-x}" = "0" ] \
  && pass "B4: no cron add of any name was made on an UNKNOWN count" \
  || fail "B4: ${T2:-some} cron add call(s) were made despite an unreadable cron list"

case "$OUT2" in
  *"cron rr-intake-auth-check present or unknown"*) pass "B5: the box is told 'present or unknown', not 'already declared'" ;;
  *) fail "B5: the output did not say the intake cron is 'present or unknown'; output: $OUT2" ;;
esac

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
  echo "FAIL: $FAIL assertion(s) failed"
  exit 1
fi
echo "PASS: all assertions passed"
exit 0
