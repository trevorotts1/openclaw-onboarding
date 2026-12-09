#!/usr/bin/env bash
# =============================================================================
# tests/rescue/RR-028/test_pickup_retired.sh
# =============================================================================
# RR-E15a. The every-2-minute pick-up job is RETIRED.
#
# Before this unit `wire.sh` registered `rescue-rr-box-poll` (and once removed
# the legacy `rescue-rangers-poll`) and `rr-readiness.sh` reported its absence
# as a pending step. Trevor's order: the pick-up job and its tests go, and the
# first install/update pass removes the job a box already carries — by EXACT
# name, through the guarded removal, and never as a side effect of enrollment
# or of `rescue-poll.sh` existing (RR-E15d deletes that file, and an early exit
# on it would have left the job firing forever).
#
# What this proves, against a stub `openclaw` that records every argv vector
# and keeps a real job store:
#   * a fresh box ends with NO pick-up job, and still gets the two daily jobs;
#   * an ENABLED pre-existing pick-up job (both the current and the legacy
#     name) is removed, exactly once;
#   * a second pass changes nothing (idempotent);
#   * a pick-up job the owner SWITCHED OFF is left alone and reported;
#   * the operator rescue desk's jobs (rr-repair-desk-*) are never matched;
#   * the removal runs with `rescue-poll.sh` absent;
#   * readiness says the receiver is ready with no pick-up job, and names the
#     retirement instead of a pending step.
#
# The recorder is proven live in the same run (control), because a "did NOT
# record" assertion against a dead instrument passes for free.
#
# Exit 0 = all pass. Exit 1 = one or more failed.
# =============================================================================
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
RR028_REPO="$REPO"
export RR028_REPO
. "$HERE/lib-readiness-harness.sh"
rr028_require_files

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); echo "  ok $1"; }
fail() { FAIL=$((FAIL+1)); echo "  FAIL $1 ${2:-}"; }

echo "=== test_pickup_retired.sh ==="

WORK="$(mktemp -d "${TMPDIR:-/tmp}/rr-e15a.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

matching_job() {  # matching_job <box> [overrides-json]
  _box="$1"; _ov="${2:-}"
  _cmd="sh $_box/.openclaw/skills/65-rescue-receiver/rescue-poll.sh"
  _base="{\"id\":\"1\",\"name\":\"rescue-rr-box-poll\",\"enabled\":true,\"schedule\":{\"kind\":\"cron\",\"expr\":\"*/2 * * * *\"},\"payload\":{\"kind\":\"command\",\"command\":\"$_cmd\"},\"delivery\":{\"mode\":\"none\"}}"
  if [ -n "$_ov" ]; then
    RR028_BASE="$_base" RR028_OV="$_ov" python3 -c '
import json, os
b = json.loads(os.environ["RR028_BASE"]); b.update(json.loads(os.environ["RR028_OV"])); print(json.dumps(b))'
  else
    printf '%s' "$_base"
  fi
}
jobs_len() { RR028_JOBS="$1/jobs.json" python3 -c 'import json,os; print(len(json.load(open(os.environ["RR028_JOBS"]))["jobs"]))'; }
names_in_store() { RR028_JOBS="$1/jobs.json" python3 -c '
import json, os
d = json.load(open(os.environ["RR028_JOBS"], encoding="utf-8"))
print(" ".join(sorted(str(j.get("name","")) for j in d.get("jobs", []) or [])))'; }
job_enabled_raw() { RR028_JOBS="$1/jobs.json" RR028_JID="$2" python3 -c '
import json, os
d = json.load(open(os.environ["RR028_JOBS"], encoding="utf-8"))
for j in d.get("jobs", []) or []:
    if str(j.get("id")) == os.environ["RR028_JID"]:
        print(j.get("enabled", "<ABSENT>")); break
else:
    print("<NO-SUCH-ID>")'; }
wire_state() { printf '%s' "$1" | sed -n 's/.*readiness=\([A-Z_]*\).*/\1/p' | head -1; }
wire_reason() { printf '%s' "$1" | sed -n 's/.*reason=\([a-z_]*\).*/\1/p' | head -1; }
aux_adds() { rr028_aux_argv "$1" | tr '\037' '\n' | grep -c '^--name$' || true; }

BOX=""; WRC=0; WOUT=""
new_box() {
  BOX="$WORK/$1"
  rr028_make_box "$BOX"
  RR028_STDERR="$BOX/probe.err"; : > "$RR028_STDERR"
}
run_wire() {
  rr028_wire "$BOX" "$@" >/dev/null 2>&1
  WRC=$?
  WOUT="$RR028_OUT"
}
run_wire_combined() {
  rr028_wire "$BOX" "$@" >/dev/null 2>&1
  WRC=$?
  WOUT="$RR028_OUT
$(cat "$RR028_STDERR" 2>/dev/null)"
}

# -----------------------------------------------------------------------------
# 1. A fresh box registers NO pick-up job and still gets the two daily jobs.
# -----------------------------------------------------------------------------
echo "--- 1. a fresh box registers no pick-up job ---"
new_box box-fresh
run_wire
[ "$WRC" = "0" ] && pass "1a: wire.sh exits 0 on a fresh enrolled box" \
  || fail "1a: wire.sh exited $WRC on a fresh box"
rr028_argv_blocks "$BOX" | grep -q 'rescue-rr-box-poll' \
  && fail "1b: the pick-up job was registered" \
  || pass "1b: no rescue-rr-box-poll job is registered"
rr028_argv_blocks "$BOX" | grep -q 'rescue-rangers-poll' \
  && fail "1c: the legacy pick-up job was registered" \
  || pass "1c: no rescue-rangers-poll job is registered"
[ "$(names_in_store "$BOX")" = "" ] \
  && pass "1d: the job store holds no pick-up job at all" \
  || fail "1d: the store holds jobs" "$(names_in_store "$BOX")"
[ "$(aux_adds "$BOX")" = "2" ] \
  && pass "1e: control — the 5-minute re-send job AND the daily check WERE registered" \
  || fail "1e: expected 2 daily-job registrations (re-send + daily check)" "$(aux_adds "$BOX") adds"
printf '%s' "$WOUT" | grep -q 'reason=pickup_retired' \
  && pass "1f: the readiness line names the retirement" \
  || fail "1f: readiness line does not name the retirement" "$(wire_reason "$WOUT")"

# -----------------------------------------------------------------------------
# 2. An ENABLED pick-up job already on the box is removed, exactly once.
# -----------------------------------------------------------------------------
echo "--- 2. an enabled pick-up job is removed ---"
new_box box-planted
rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"1"}')"
python3 - "$BOX/jobs.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8"))
d["jobs"].append({"id": "2", "name": "rescue-rangers-poll", "enabled": True,
                  "schedule": {"kind": "cron", "expr": "*/2 * * * *"},
                  "payload": {"kind": "command", "command": "sh /gone/rescue-poll.sh"},
                  "delivery": {"mode": "none"}})
json.dump(d, open(p, "w", encoding="utf-8"))
PY
[ "$(jobs_len "$BOX")" = "2" ] && pass "2a: planted — both pick-up names, both ENABLED" \
  || fail "2a: plant failed" "$(jobs_len "$BOX") jobs"
run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && pass "2b: both enabled pick-up jobs were REMOVED (exact names)" \
  || fail "2b: a pick-up job survived" "$(jobs_len "$BOX") jobs left: $(names_in_store "$BOX")"
rr028_argv_blocks "$BOX" | grep -q 'cron.add' \
  && fail "2c: an add was issued (the pass must only remove)" \
  || pass "2c: no cron.add was issued"
# The call log ACCUMULATES across passes (the harness appends), so the third
# pass's own vectors are the tail after the count taken before it.
run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && pass "2d: a second pass changes nothing (idempotent)" \
  || fail "2d: the second pass changed the store" "$(jobs_len "$BOX") jobs"
n_before="$(grep -c '^CALL ' "$BOX/calls.log" 2>/dev/null || echo 0)"
run_wire
n_after="$(grep -c '^CALL ' "$BOX/calls.log" 2>/dev/null || echo 0)"
tail -n $(( n_after - n_before )) "$BOX/calls.log" > "$WORK/third-pass.log" 2>/dev/null || : > "$WORK/third-pass.log"
grep -q '^ARG rm$' "$WORK/third-pass.log" \
  && fail "2e: the next pass issued another cron.rm" \
  || pass "2e: the next pass issued no cron.rm (nothing left to remove)"

# -----------------------------------------------------------------------------
# 3. A pick-up job the owner SWITCHED OFF is left alone and reported.
# -----------------------------------------------------------------------------
echo "--- 3. a job the owner switched off is left alone ---"
new_box box-disabled
rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"7","enabled":false}')"
[ "$(job_enabled_raw "$BOX" 7)" = "False" ] && pass "3a: planted — the pick-up job is DISABLED" \
  || fail "3a: plant failed"
run_wire_combined
[ "$(job_enabled_raw "$BOX" 7)" = "False" ] \
  && pass "3b: the DISABLED pick-up job was NOT deleted (operator intent respected)" \
  || fail "3b: the disabled job was removed or rewritten" "id7=$(job_enabled_raw "$BOX" 7)"
rr028_argv_blocks "$BOX" | grep -q 'cron.rm' \
  && fail "3c: a cron.rm was issued for the disabled job" \
  || pass "3c: no cron.rm was issued"
printf '%s' "$WOUT" | grep -q 'switched it off\|NOT removed' \
  && pass "3d: the refusal is reported in one line" \
  || fail "3d: the refusal is silent"
[ "$(wire_reason "$WOUT")" = "cron_disabled_by_owner" ] \
  && pass "3e: readiness names the operator's disable, not a pending step" \
  || fail "3e: readiness reason wrong" "$(wire_reason "$WOUT")"

# -----------------------------------------------------------------------------
# 4. The removal runs with rescue-poll.sh ABSENT (RR-E15d deletes that file).
# -----------------------------------------------------------------------------
echo "--- 4. the removal runs with rescue-poll.sh absent ---"
new_box box-nopoll
rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"5"}')"
rm -f "$BOX/.openclaw/skills/65-rescue-receiver/rescue-poll.sh"
[ ! -f "$BOX/.openclaw/skills/65-rescue-receiver/rescue-poll.sh" ] \
  && pass "4a: planted — rescue-poll.sh is absent" || fail "4a: could not remove the poll script"
run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && pass "4b: the enabled pick-up job is still REMOVED with rescue-poll.sh absent" \
  || fail "4b: the removal depended on rescue-poll.sh" "$(jobs_len "$BOX") jobs"
[ "$(aux_adds "$BOX")" = "2" ] \
  && pass "4c: control — the pass completed and registered the daily jobs anyway" \
  || fail "4c: the pass did not complete" "$(aux_adds "$BOX") adds"

# -----------------------------------------------------------------------------
# 5. The operator rescue desk's jobs are never matched.
# -----------------------------------------------------------------------------
echo "--- 5. the operator desk's jobs are untouched ---"
new_box box-desk
python3 - "$BOX/jobs.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8"))
# Every desk family the update must leave alone (DEC8 WS17 X-RR: rr-repair-desk-*,
# rr-check-*, rr-wake-*), plus a client job whose NAME CONTAINS the retired name
# (a whole-name match must not touch it) and one whose name is a near-miss.
for jid, name, expr in (("d1", "rr-repair-desk-poll", "*/1 * * * *"),
                        ("d2", "rr-repair-desk-morning-summary", "0 7 * * *"),
                        ("d3", "rr-check-RR-261208-007-watch-20", "*/20 * * * *"),
                        ("d4", "rr-wake-RR-261208-001", "0 6 * * *"),
                        ("d5", "rescue-rr-box-poll-archive", "0 3 * * *"),
                        ("d6", "rescue-rangers-poll-report", "0 4 * * *")):
    d["jobs"].append({"id": jid, "name": name, "enabled": True,
                      "schedule": {"kind": "cron", "expr": expr},
                      "payload": {"kind": "command", "command": "sh /desk/run.sh"},
                      "delivery": {"mode": "none"}})
json.dump(d, open(p, "w", encoding="utf-8"))
PY
run_wire
_desk_want="rescue-rangers-poll-report rescue-rr-box-poll-archive rr-check-RR-261208-007-watch-20 rr-repair-desk-morning-summary rr-repair-desk-poll rr-wake-RR-261208-001"
[ "$(names_in_store "$BOX")" = "$_desk_want" ] \
  && pass "5a: every desk family and both near-miss names SURVIVED (whole-name match only)" \
  || fail "5a: a job outside the retired names was touched" "$(names_in_store "$BOX")"
rr028_argv_blocks "$BOX" | grep -q 'cron.rm' \
  && fail "5b: a cron.rm was issued against a job not named rescue-rr-box-poll / rescue-rangers-poll" \
  || pass "5b: no cron.rm was issued at all"

# -----------------------------------------------------------------------------
# 6. Readiness is ready with no pick-up job, and says why.
# -----------------------------------------------------------------------------
echo "--- 6. readiness reports the retirement, not a pending step ---"
new_box box-ready
rr028_readiness "$BOX" --json >/dev/null 2>&1
_r_state="$(rr028_field "$RR028_OUT" state)"
_r_reason="$(rr028_field "$RR028_OUT" reason)"
[ "$_r_state" = "SCHEDULED" ] && [ "$_r_reason" = "pickup_retired" ] \
  && pass "6a: an enrolled box with no pick-up job is SCHEDULED/pickup_retired" \
  || fail "6a: readiness is wrong" "$_r_state/$_r_reason"
rr028_field "$RR028_OUT" detail | grep -q 'retired' \
  && pass "6b: the detail explains that the absence is intended" \
  || fail "6b: the detail does not explain the absence" "$(rr028_field "$RR028_OUT" detail)"
# The retirement is carried by the ENGINE (shared-utils) and by the reporter
# (65-rescue-receiver), which are two different files.
_eng_hits="$(grep -c 'pickup_retired' "$REPO/shared-utils/rr-readiness.sh" 2>/dev/null || true)"
_rep_hits="$(grep -c 'RRR_RETIRED=1' "$REPO/65-rescue-receiver/rr-readiness.sh" 2>/dev/null || true)"
[ "${_eng_hits:-0}" -ge 2 ] && [ "${_rep_hits:-0}" -ge 1 ] \
  && pass "6c: the engine and the reporter both carry the retirement" \
  || fail "6c: the retirement branches are missing" "engine=$_eng_hits reporter=$_rep_hits"

echo ""
echo "RESULTS: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ] || exit 1
exit 0
