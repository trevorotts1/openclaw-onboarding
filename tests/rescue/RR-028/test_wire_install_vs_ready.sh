#!/usr/bin/env bash
# tests/rescue/RR-028/test_wire_install_vs_ready.sh — RR-028 gate (ONB receiver).
#
# Pins required behaviours 5, 7 and 2 at the INSTALLER:
#   * wire.sh's exit code is the INSTALLER's claim (files installed). It is
#     NEVER "receiver ready" — the readiness line it prints is a separate claim
#     that still needs a safe test claim receipt.
#   * a write that does not READ BACK is never reported as success;
#   * duplicates, command, schedule, enabled state and delivery flags are
#     reconciled against the readback;
#   * reconciliation is NOT version-gated (a `.wired-<version>` sentinel and a
#     changed software version change nothing);
#   * an operator-disabled cron or a tombstone is never resurrected.
#
# Every case drives the REAL wire.sh against a synthetic box + mock CLI and
# asserts on the printed readiness line, the rc, and the STORE the mock wrote.
set -u

if [ -n "${BASH_SOURCE:-}" ]; then _HERE_SRC="${BASH_SOURCE[0]}"; else _HERE_SRC="$0"; fi
HERE="$(cd "$(dirname "$_HERE_SRC")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
RR028_REPO="$REPO"
export RR028_REPO

PASS=0; FAIL=0; SKIP=0
ok()   { PASS=$((PASS+1)); echo "  ok $1"; }
bad()  { FAIL=$((FAIL+1)); echo "  FAIL $1 ${2:-}"; }
skip() { SKIP=$((SKIP+1)); echo "  SKIP $1 ${2:-}"; }

. "$HERE/lib-readiness-harness.sh"
rr028_require_files

echo "== RR-028: installer vs readiness, reconciliation with readback =="
echo "   host: $(uname -s) $(uname -m)"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/rr028-wire.XXXXXX")"
RR028_DONE=""
# M-5: reap EVERY receiver this battery spawned (not just the last pid) and
# remove $WORK on ANY exit — including a killed/timed-out run, which is when
# the leak used to happen. RR028_PIDFILE_BOX names the box whose registry (and
# stub processes) this battery owns; the registry lives inside $WORK.
RR028_PIDFILE_BOX="$WORK"
# An ALREADY-EXPORTED RR028_PIDFILE wins, so a reviewer can neuter the registry
# (Z-5 evidence) without patching this battery.
RR028_PIDFILE="${RR028_PIDFILE:-$WORK/rr028-receivers.pid}"
trap 'rr028_cleanup' EXIT
trap 'rr028_cleanup; exit 130' INT
trap 'rr028_cleanup; exit 143' TERM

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
# no_enabled_job <box> [overrides-json] — a MANAGED row carrying NO `enabled`
# key at all: the shape a build whose job JSON omits the bit writes, where the
# engine cannot tell an operator-DISABLED job from an ENABLED one. (matching_job
# always sets enabled:true, so it cannot express this fixture.)
no_enabled_job() {
  _box="$1"; _ov="${2:-}"
  _cmd="sh $_box/.openclaw/skills/65-rescue-receiver/rescue-poll.sh"
  _base="{\"id\":\"1\",\"name\":\"rescue-rr-box-poll\",\"schedule\":{\"kind\":\"cron\",\"expr\":\"*/2 * * * *\"},\"payload\":{\"kind\":\"command\",\"command\":\"$_cmd\"},\"delivery\":{\"mode\":\"none\"}}"
  if [ -n "$_ov" ]; then
    RR028_BASE="$_base" RR028_OV="$_ov" python3 -c '
import json, os
b = json.loads(os.environ["RR028_BASE"]); b.update(json.loads(os.environ["RR028_OV"])); print(json.dumps(b))'
  else
    printf '%s' "$_base"
  fi
}
# job_enabled_raw <box> <id> — the RAW `enabled` value of a stored job, with
# <ABSENT> for a row that carries no such key (a replace would have minted one).
job_enabled_raw() { RR028_JOBS="$1/jobs.json" RR028_JID="$2" python3 -c '
import json, os
d = json.load(open(os.environ["RR028_JOBS"], encoding="utf-8"))
for j in d.get("jobs", []) or []:
    if str(j.get("id")) == os.environ["RR028_JID"]:
        print(j.get("enabled", "<ABSENT>")); break
else:
    print("<NO-SUCH-ID>")'; }
# legacy_job <box> <enabled-fragment> — a job under the pre-RR-028 name the
# legacy cleanup deletes.
legacy_job() {
  python3 -c '
import json, sys
frag = json.loads(sys.argv[1])
j = {"id": "42", "name": "rescue-rangers-poll",
     "schedule": {"kind": "cron", "expr": "*/2 * * * *"},
     "payload": {"kind": "command", "command": "sh /gone/rescue-poll.sh"},
     "delivery": {"mode": "none"}}
j.update(frag)
print(json.dumps(j))' "$2"
}
job_field() { RR028_JOBS="$1/jobs.json" RR028_F="$2" python3 -c '
import json, os
d = json.load(open(os.environ["RR028_JOBS"], encoding="utf-8"))
j = (d["jobs"] or [{}])[0]
o = j
for k in os.environ["RR028_F"].split("."):
    o = (o or {}).get(k) if isinstance(o, dict) else None
print(o if o is not None else "")'; }
# job_by_id <box> <id> -> enabled | disabled | absent (looks the id up, not [0])
job_by_id() { RR028_JOBS="$1/jobs.json" RR028_JID="$2" python3 -c '
import json, os
d = json.load(open(os.environ["RR028_JOBS"], encoding="utf-8"))
for j in d.get("jobs", []) or []:
    if str(j.get("id")) == os.environ["RR028_JID"]:
        print("enabled" if j.get("enabled", True) else "disabled"); break
else:
    print("absent")'; }
# seed_store_only <box> <job-json> — put a row in the state DB and NOT in the
# CLI store: exactly the shape a diverged/alternate candidate file has.
seed_store_only() { RR028_DB="$1/.openclaw/state/openclaw.sqlite" RR028_JOB="$2" python3 - <<'PY'
import json, os, sqlite3
con = sqlite3.connect(os.environ["RR028_DB"])
con.execute("create table if not exists cron_jobs (job_id text primary key, job_json text)")
j = json.loads(os.environ["RR028_JOB"])
con.execute("insert or replace into cron_jobs (job_id, job_json) values (?,?)",
            (str(j.get("id", "")), json.dumps(j)))
con.commit(); con.close()
PY
}
store_rows() { sqlite3 -readonly "$1/.openclaw/state/openclaw.sqlite" 'select count(*) from cron_jobs;' 2>/dev/null || echo "?"; }
wire_state() { printf '%s' "$1" | sed -n 's/.*readiness=\([A-Z_]*\).*/\1/p' | head -1; }
wire_reason() { printf '%s' "$1" | sed -n 's/.*reason=\([a-z_]*\).*/\1/p' | head -1; }

new_box() {  # new_box <name> [store-file]
  BOX="$WORK/$1"
  rr028_make_box "$BOX" "${2:-}"
  RR028_STDERR="$BOX/probe.err"
  : > "$RR028_STDERR"
}

# run_wire — runs wire.sh on $BOX, leaves WRC (exit code) and WOUT (stdout).
WRC=0; WOUT=""
run_wire() {
  rr028_wire "$BOX" >/dev/null 2>&1
  WRC=$?
  WOUT="$RR028_OUT"
}

# The SAME run with the tool's STDERR appended to its stdout, for asserting on a
# reason the tool prints on the failing surface (`>&2`) — which is exactly where
# a roll log keeps its detail. The harness pins stderr to a file, so read that
# block rather than trying to re-merge streams around it. Exit code is preserved.
run_wire_combined() {
  rr028_wire "$BOX" "$@" >/dev/null 2>&1
  WRC=$?
  WOUT="$RR028_OUT
$(cat "$RR028_STDERR" 2>/dev/null)"
}

# ---------------------------------------------------------------------------
# 1. FILES INSTALLED != READY
# ---------------------------------------------------------------------------
echo "--- 1. installer success is files-installed, never receiver-ready ---"
new_box box-ready
rr028_job "$BOX" "$(matching_job "$BOX")"
P_READY="$(rr028_port 40)"
printf 'RR_RECEIVER_URL=http://127.0.0.1:%s/rr\nRR_BOX_TOKEN="tok-synthetic-rr028"\nRR_BOX_SLUG=box-synthetic\n' "$P_READY" \
  > "$BOX/.openclaw/secrets/.env"; chmod 600 "$BOX/.openclaw/secrets/.env"
rr028_start_receiver "$BOX" "$P_READY" no_work || bad "receiver stub for the verified control failed to start"
run_wire
OUT="$WOUT"
[ "$WRC" = "0" ] && ok "wire.sh exits 0 with the cron already correct (installer claim)" \
  || bad "wire.sh rc=$WRC with a correct cron"
printf '%s' "$OUT" | grep -q 'files-installed=1' \
  && ok "the installer states its own claim explicitly (files-installed=1)" \
  || bad "installer claim line missing"
[ "$(wire_state "$OUT")" = "SCHEDULED" ] \
  && ok "readiness is reported SEPARATELY as SCHEDULED (no receipt yet)" \
  || bad "readiness line wrong" "$(wire_state "$OUT")"
printf '%s' "$OUT" | grep -q 'readiness=VERIFIED' \
  && bad "wire.sh claimed VERIFIED without any safe test claim receipt" \
  || ok "wire.sh NEVER claims VERIFIED without a verified receipt"
printf '%s' "$OUT" | grep -qi 'separate claim' \
  && ok "the output says receiver readiness is a SEPARATE claim" \
  || bad "the output does not separate installation from readiness"
# The claim is reachable only through the probe.
rr028_readiness "$BOX" --probe >/dev/null 2>&1
run_wire
[ "$(wire_state "$WOUT")" = "VERIFIED" ] \
  && ok "control: after a safe test claim receipt the SAME box reports VERIFIED" \
  || bad "verified control failed" "$(wire_state "$WOUT")"

# ---------------------------------------------------------------------------
# 2. A WRITE THAT DOES NOT READ BACK IS NOT SUCCESS (the failing-readback plant)
# ---------------------------------------------------------------------------
echo "--- 2. a write that does not read back cannot happen: nothing is written ---"
# RR-E15a: wire.sh no longer reconciles the pick-up job at all, so the old
# failing-readback plant has no write to fail. What must hold instead: the
# pass issues NO mutating argv for the poll name, and it still reports the
# retirement on the readiness line (never a phantom success or a phantom poll).
new_box box-silent
RR028_EXTRA_ENV="RR028_MOCK_ADD_MODE=silent" run_wire_combined
OUT="$WOUT"
[ "$WRC" = "0" ] && ok "a CLI whose cron add silently stores nothing changes nothing (rc=$WRC)" \
  || bad "wire.sh failed although it writes no cron" "rc=$WRC"
rr028_argv_blocks "$BOX" | grep -q -e 'cron.add' -e 'cron.edit' -e 'cron.rm' \
  && bad "a mutating argv was issued for the poll name" \
  || ok "no cron.add / cron.edit / cron.rm argv was issued"
[ "$(jobs_len "$BOX")" = "0" ] \
  && ok "the store holds no pick-up job (nothing was registered)" \
  || bad "a job appeared in the store" "$(jobs_len "$BOX") jobs"
[ "$(wire_reason "$OUT")" = "pickup_retired" ] \
  && ok "the readiness reason names the retirement" \
  || bad "readback failure reported as success" "$(wire_reason "$OUT")"
printf '%s' "$OUT" | grep -q 'readiness=SCHEDULED' \
  && ok "the receiver is still reported SCHEDULED (the daily jobs and the probe are untouched)" \
  || bad "a non-read-back write was reported SCHEDULED" "$(wire_state "$OUT")"
printf '%s' "$OUT" | grep -qi 'not verified' \
  && ok "the output says the receiver readiness is NOT verified" || bad "no not-verified warning"
rr028_readiness "$BOX" --json >/dev/null 2>&1
[ "$(rr028_field "$RR028_OUT" state)" = "SCHEDULED" ] \
  && [ "$(rr028_field "$RR028_OUT" reason)" = "pickup_retired" ] \
  && ok "the independent report agrees: SCHEDULED/pickup_retired" \
  || bad "independent report disagrees" "$(rr028_field "$RR028_OUT" state)/$(rr028_field "$RR028_OUT" reason)"
# CONTROL: the daily jobs are still registered on the same pass, so "nothing was
# written" means the pick-up job specifically, not a dead installer.
[ -n "$(rr028_aux_argv "$BOX")" ] \
  && ok "control: the two daily jobs WERE registered (the pass really ran)" \
  || bad "control: no daily job was registered; the pass did not run"

# ---------------------------------------------------------------------------
# 3. DUPLICATES, COMMAND, SCHEDULE, ENABLED, DELIVERY — all with readback
# ---------------------------------------------------------------------------
echo "--- 3. an existing pick-up job is removed; the operator's switch is respected ---"
new_box box-dupes
rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"5"}')"
rr028_job "$BOX" '{"id":"6","name":"rescue-rr-box-poll","enabled":true,"schedule":{"kind":"cron","expr":"*/2 * * * *"},"payload":{"kind":"command","command":"sh /gone/stale-poll.sh"},"delivery":{"mode":"none"}}'
[ "$(jobs_len "$BOX")" = "2" ] && ok "planted: two ENABLED jobs carry the managed name" || bad "plant failed"
run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && ok "both enabled pick-up jobs are REMOVED (exact-name match, no duplicate survives)" \
  || bad "duplicates remain" "$(jobs_len "$BOX") jobs"
rr028_argv_blocks "$BOX" | grep -q 'cron.add' \
  && bad "an add was issued — the retirement must only remove" \
  || ok "no cron.add was issued (removal only)"
[ "$(wire_reason "$WOUT")" = "pickup_retired" ] \
  && ok "readiness says pickup_retired after the removal" || bad "reason wrong" "$(wire_reason "$WOUT")"

new_box box-second-pass
rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"9"}')"
run_wire; FIRST_STATE="$(wire_state "$WOUT")"; FIRST_JOBS="$(jobs_len "$BOX")"
run_wire
[ "$(jobs_len "$BOX")" = "$FIRST_JOBS" ] && [ "$(wire_state "$WOUT")" = "$FIRST_STATE" ] \
  && ok "a second pass changes nothing (idempotent: $FIRST_JOBS jobs, $FIRST_STATE)" \
  || bad "second pass changed the box" "$(jobs_len "$BOX") jobs"

new_box box-disabled
rr028_job "$BOX" "$(matching_job "$BOX" '{"enabled":false}')"
run_wire
[ "$(wire_state "$WOUT")" = "ENROLLED_PENDING" ] \
  && ok "a DISABLED job is reported ENROLLED_PENDING, never silently 'already wired'" \
  || bad "disabled job reported ready" "$(wire_state "$WOUT")"
[ "$(wire_reason "$WOUT")" = "cron_disabled_by_owner" ] \
  && ok "reason names the operator's disable (cron_disabled_by_owner)" \
  || bad "reason wrong" "$(wire_reason "$WOUT")"
[ "$(job_field "$BOX" enabled)" = "False" ] \
  && ok "the job is STILL DISABLED after the wire run (never re-enabled behind the operator)" \
  || bad "wire.sh re-enabled an operator-disabled cron"
[ "$(jobs_len "$BOX")" = "1" ] \
  && ok "the switched-off job is LEFT in place (the owner's intent is not deleted)" \
  || bad "the switched-off job was removed" "$(jobs_len "$BOX") jobs"
rr028_argv_blocks "$BOX" | grep -q -e 'cron.add' -e 'cron.edit' -e 'cron.rm' \
  && bad "wire.sh mutated a job it must not touch" \
  || ok "no add/edit/rm was issued for the disabled job"

new_box box-tombstone
mkdir -p "$BOX/.openclaw/workspace/.cron-tombstones"
: > "$BOX/.openclaw/workspace/.cron-tombstones/rescue-rr-box-poll"
run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && ok "a tombstoned name is NOT resurrected (0 jobs created)" || bad "tombstone ignored"
[ "$(wire_reason "$WOUT")" = "pickup_retired" ] \
  && ok "the reason is the retirement, not a pending step" || bad "reason wrong" "$(wire_reason "$WOUT")"

# ---------------------------------------------------------------------------
# 4. VERSION INDEPENDENCE AT THE INSTALLER
# ---------------------------------------------------------------------------
echo "--- 4. the retirement is not version-gated ---"
new_box box-sentinel
: > "$BOX/.openclaw/skills/65-rescue-receiver/.wired-v99.0.0"
RR028_EXTRA_ENV="ONBOARDING_VERSION=v99.0.0" run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && ok "a .wired-<version> sentinel does not stop the retirement (still 0 jobs)" \
  || bad "version sentinel suppressed reconciliation" "$(jobs_len "$BOX") jobs"
[ "$(wire_state "$WOUT")" = "SCHEDULED" ] \
  && ok "the box is SCHEDULED on readback regardless of the sentinel" || bad "not scheduled"
# Same box, a DIFFERENT version: the verdict and the job count are unchanged.
run_wire
[ "$(jobs_len "$BOX")" = "0" ] && [ "$(wire_state "$WOUT")" = "SCHEDULED" ] \
  && ok "a second pass at the same version is a no-op (idempotent, 0 jobs)" \
  || bad "second pass changed state" "$(jobs_len "$BOX") jobs $(wire_state "$WOUT")"
RR028_EXTRA_ENV="ONBOARDING_VERSION=v100.0.0" run_wire
[ "$(jobs_len "$BOX")" = "0" ] && [ "$(wire_state "$WOUT")" = "SCHEDULED" ] \
  && ok "a version change does not register or re-verdict a cron" \
  || bad "version change altered reconciliation" "$(jobs_len "$BOX") jobs"

# ---------------------------------------------------------------------------
# 5. THE DARK PATH AND THE FAIL-CLOSED PATH
# ---------------------------------------------------------------------------
echo "--- 5. unenrolled / malformed / CLI-unresolved ---"
new_box box-unenrolled
printf 'RR_BOX_SLUG=box-synthetic\n' > "$BOX/.openclaw/secrets/.env"
chmod 600 "$BOX/.openclaw/secrets/.env"
run_wire
WRC=$?
[ "$WRC" = "0" ] && [ "$(wire_state "$WOUT")" = "UNENROLLED" ] \
  && ok "not enrolled: rc 0 (nothing to wire) with an explicit UNENROLLED state" \
  || bad "unenrolled path" "rc=$WRC $(wire_state "$WOUT")"
[ "$(jobs_len "$BOX")" = "0" ] && ok "no cron registered for an unenrolled box" || bad "cron registered while dark"

new_box box-malformed
{ printf 'RR_RECEIVER_URL=http://127.0.0.1:1/rr\n'; printf 'JUNKLINE\n'; } > "$BOX/.openclaw/secrets/.env"
chmod 600 "$BOX/.openclaw/secrets/.env"
run_wire
[ "$WRC" = "1" ] && ok "a MALFORMED store still fails visibly with rc 1 (RR-027 contract held)" \
  || bad "malformed store no longer exits 1"
grep -q 'malformed line' "$BOX/probe.err" && ok "the malformed line is named on stderr" \
  || bad "malformed reason missing"

new_box box-nooc
# PATH without the mock AND without a resolvable absolute fallback for this HOME.
rr028_jobs_backup="$(cat "$BOX/jobs.json")"
OUT="$(env -u RR028_JOBS RR_ROOT="$BOX/.openclaw" OC_CONFIG_ROOT="$BOX/.openclaw" \
      OC_PLATFORM=mac OC_TARGET_MODE=launchd OC_SKIP_CLI_PROBE=1 HOME="$BOX" \
      PATH="/usr/bin:/bin" bash "$BOX/.openclaw/skills/65-rescue-receiver/wire.sh" 2>&1)"
WRC=$?
if [ -x /opt/homebrew/bin/openclaw ] || [ -x /usr/local/bin/openclaw ]; then
  skip "OpenClaw CLI absent-path case (an absolute fallback CLI exists on this host)"
else
  [ "$WRC" = "1" ] && ok "an unresolvable OpenClaw CLI exits 1 (retryable, never silent)" \
    || bad "missing CLI rc=$WRC"
fi

# ---------------------------------------------------------------------------
# 5-L. AD-6 (RR-028 review): the LEGACY cleanup is a REMOVAL too.
#
# `wire.sh` deletes the pre-RR-028 job name (`rescue-rangers-poll`) outside the
# reconcile ladder. That path used to be `cron list --json | grep` + an
# UNCONDITIONAL `cron rm`: it asked for no full-status flag and never looked at
# the row's `enabled` bit, so on a build whose DEFAULT listing includes disabled
# jobs it resolved the id of a job the operator had switched OFF and deleted it
# — the same destruction class as AD-2/AD-7. It now asks the LADDER'S OWN
# question (rrr_cron_removable against the engine's two-view readback): the
# CLI's own listing must show the row with an OBSERVED enabled=true.
# RR028_MOCK_LIST_ALL_DEFAULT=1 models that build.
# ---------------------------------------------------------------------------
echo "--- 5-L. AD-6: the legacy name obeys the same guarded removal ---"
legacy_default_list_shows() {  # <box> <needle> — prove the DEFAULT listing shows it
  RR028_JOBS="$1/jobs.json" RR028_CALLLOG="" RR028_MOCK_LIST_ALL_DEFAULT=1 \
    "$1/bin/openclaw" cron list --json 2>/dev/null | grep -q "$2"
}

new_box box-legacy-disabled
rr028_job "$BOX" "$(legacy_job "$BOX" '{"enabled":false}')"
[ "$(jobs_len "$BOX")" = "1" ] && [ "$(job_enabled_raw "$BOX" 42)" = "False" ] \
  && ok "AD-6 planted: a DISABLED legacy job (rescue-rangers-poll, id 42) is in the CLI's own store" \
  || bad "legacy plant failed" "$(jobs_len "$BOX") jobs"
legacy_default_list_shows "$BOX" 'rescue-rangers-poll' \
  && ok "AD-6 control: this build's DEFAULT listing SHOWS the disabled legacy row (the old grep resolved its id and rm'd it)" \
  || bad "AD-6 fixture does not discriminate: the default listing hides the legacy row"
RR028_EXTRA_ENV="RR028_MOCK_LIST_ALL_DEFAULT=1" run_wire_combined
[ "$(job_enabled_raw "$BOX" 42)" = "False" ] \
  && ok "AD-6: the operator-DISABLED legacy job was NOT deleted" \
  || bad "the disabled legacy job was destroyed" "id42=$(job_enabled_raw "$BOX" 42)"
rr028_mutating_argv "$BOX" | grep -q 'cron.rm' \
  && bad "a cron rm was still issued for the disabled legacy job" \
  || ok "AD-6: no cron.rm was issued at all"
printf '%s' "$WOUT" | grep -q 'retired pick-up job rescue-rangers-poll.*NOT removed' \
  && ok "AD-6: the refusal is stated on the failing surface (an operator can see why it stayed)" \
  || bad "the legacy refusal is silent"

new_box box-legacy-unobs
rr028_job "$BOX" "$(legacy_job "$BOX" '{}')"
[ "$(job_enabled_raw "$BOX" 42)" = "<ABSENT>" ] \
  && ok "AD-6 planted: a legacy row whose enabled bit NO view reports" \
  || bad "legacy-unobservable plant failed"
legacy_default_list_shows "$BOX" 'rescue-rangers-poll' \
  && ok "AD-6 control: the default listing shows the enabled-unobservable legacy row too" \
  || bad "AD-6 fixture does not discriminate (unobservable row hidden)"
RR028_EXTRA_ENV="RR028_MOCK_LIST_ALL_DEFAULT=1" run_wire_combined
[ "$(job_enabled_raw "$BOX" 42)" = "<ABSENT>" ] \
  && ok "AD-6/AD-7: a legacy row whose enabled bit is UNOBSERVABLE was NOT deleted either" \
  || bad "an unobservable legacy row was deleted or rewritten" "id42=$(job_enabled_raw "$BOX" 42)"
rr028_mutating_argv "$BOX" | grep -q 'cron.rm' \
  && bad "a cron rm was issued for the unobservable legacy job" \
  || ok "AD-6/AD-7: no cron.rm was issued for it"

new_box box-legacy-enabled
rr028_job "$BOX" "$(legacy_job "$BOX" '{"enabled":true}')"
RR028_EXTRA_ENV="RR028_MOCK_LIST_ALL_DEFAULT=1" run_wire_combined
[ "$(job_enabled_raw "$BOX" 42)" = "<NO-SUCH-ID>" ] \
  && ok "AD-6 control: an ENABLED legacy job IS removed (the guard discriminates, no double delivery)" \
  || bad "the enabled legacy job survived" "id42=$(job_enabled_raw "$BOX" 42)"
[ "$(jobs_len "$BOX")" = "0" ] \
  && ok "AD-6 control: and nothing is registered in its place (0 jobs left)" \
  || bad "the canonical reconcile did not run after the legacy removal" "$(jobs_len "$BOX") jobs"

# The desk's jobs must never be matched by the retirement.
new_box box-desk-jobs
rr028_job "$BOX" '{"id":"d1","name":"rr-repair-desk-poll","enabled":true,"schedule":{"kind":"cron","expr":"*/1 * * * *"},"payload":{"kind":"command","command":"sh /desk/poll.sh"},"delivery":{"mode":"none"}}'
rr028_job "$BOX" '{"id":"d2","name":"rr-repair-desk-morning-summary","enabled":true,"schedule":{"kind":"cron","expr":"0 7 * * *"},"payload":{"kind":"command","command":"sh /desk/morning.sh"},"delivery":{"mode":"none"}}'
run_wire
[ "$(jobs_len "$BOX")" = "2" ] \
  && ok "the operator desk's poll and morning-summary jobs are UNTOUCHED (exact names only)" \
  || bad "the desk's jobs were matched" "$(jobs_len "$BOX") jobs"

# The removal must not depend on rescue-poll.sh existing (RR-E15d deletes it).
new_box box-no-poll-script
rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"5"}')"
rm -f "$BOX/.openclaw/skills/65-rescue-receiver/rescue-poll.sh"
[ ! -f "$BOX/.openclaw/skills/65-rescue-receiver/rescue-poll.sh" ] \
  && ok "planted: rescue-poll.sh is absent (the file RR-E15d deletes)" \
  || bad "could not remove the poll script for the fixture"
run_wire
[ "$(jobs_len "$BOX")" = "0" ] \
  && ok "the enabled pick-up job is still REMOVED with rescue-poll.sh absent" \
  || bad "the removal depended on rescue-poll.sh" "$(jobs_len "$BOX") jobs"
[ -n "$(rr028_aux_argv "$BOX")" ] \
  && ok "control: the pass completed and registered the daily jobs anyway" \
  || bad "control: the pass did not run"

# ---------------------------------------------------------------------------
# 6. TWO-VIEW READBACK: the disabled job the CLI hides
# ---------------------------------------------------------------------------
echo "--- 6. a DISABLED pick-up job is seen through the gateway store and left alone ---"
if ! command -v sqlite3 >/dev/null 2>&1; then
  skip "two-view readback case (no sqlite3 CLI on this host — the DB view is unavailable)"
else
  new_box box-dbview
  rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"4","enabled":false}')"
  rr028_make_db "$BOX" || bad "could not build the state DB fixture"
  [ -s "$BOX/.openclaw/state/openclaw.sqlite" ] \
    && ok "planted: the job is DISABLED and present in the gateway store" || bad "DB fixture missing"
  # This CLI build advertises no --all: disabled jobs are hidden from `cron list`.
  RR028_EXTRA_ENV="RR028_MOCK_NO_ALL=1" rr028_readiness "$BOX" --json >/dev/null 2>&1
  [ "$(rr028_field "$RR028_OUT" cron.coverage)" = "cli+db" ] \
    && ok "the readback used BOTH views (coverage=cli+db)" \
    || bad "coverage wrong" "$(rr028_field "$RR028_OUT" cron.coverage)"
  [ "$(rr028_field "$RR028_OUT" reason)" = "cron_disabled_by_owner" ] \
    && ok "the DISABLED job hidden from the CLI is still seen via the gateway store" \
    || bad "two-view readback failed" "$(rr028_field "$RR028_OUT" reason)"
  # Without the DB the same box is honestly reported as CLI-ONLY coverage.
  mv "$BOX/.openclaw/state/openclaw.sqlite" "$BOX/openclaw.sqlite.bak"
  RR028_EXTRA_ENV="RR028_MOCK_NO_ALL=1" rr028_readiness "$BOX" --json >/dev/null 2>&1
  [ "$(rr028_field "$RR028_OUT" cron.coverage)" = "cli-only" ] \
    && ok "with no state DB the coverage is reported as cli-only (never overclaimed)" \
    || bad "coverage overclaimed" "$(rr028_field "$RR028_OUT" cron.coverage)"
  [ "$(rr028_field "$RR028_OUT" state)" = "ENROLLED_PENDING" ] \
    && ok "the CLI-only blind spot still yields ENROLLED_PENDING, not a false SCHEDULED" \
    || bad "CLI-only readback claimed success" "$(rr028_field "$RR028_OUT" state)"
fi

# ---------------------------------------------------------------------------
# 7. FAIL-CLOSED MUTATION: the blind spot must REFUSE to add (RR-028 review M-1)
#
# The coverage gap E's battery missed: RR028_MOCK_NO_ALL=1 *without* a state DB,
# driven through the MUTATION path (--reconcile), not just the read-only --json
# report. Here the CLI cannot show a DISABLED job and no gateway store resolves
# to cover for it, so `cron list` returning nothing CANNOT distinguish "no such
# cron" from "the operator's cron is disabled and hidden". Before the fix the
# ladder took the `add` arm and registered a SECOND, ENABLED poller beside the
# operator's disabled one, then reported SCHEDULED.
# ---------------------------------------------------------------------------
echo "--- 7. a hidden DISABLED job is never added beside, duplicated or deleted ---"
if ! command -v sqlite3 >/dev/null 2>&1; then
  skip "blind-spot reconcile case (no sqlite3 on this host)"
else
  new_box box-blindspot
  rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"7","enabled":false}')"
  [ "$(jobs_len "$BOX")" = "1" ] && [ "$(job_field "$BOX" enabled)" = "False" ] \
    && ok "planted: exactly ONE operator-DISABLED poller, and NO state DB to see it" \
    || bad "blind-spot plant failed" "$(jobs_len "$BOX") jobs"

  # (a) the read-only report names the ambiguity honestly
  RR028_EXTRA_ENV="RR028_MOCK_NO_ALL=1" rr028_readiness "$BOX" --json >/dev/null 2>&1
  [ "$(rr028_field "$RR028_OUT" cron.coverage)" = "cli-only" ] \
    && ok "blind spot: coverage is cli-only (no gateway store to prove an absence)" \
    || bad "coverage wrong" "$(rr028_field "$RR028_OUT" cron.coverage)"
  [ "$(rr028_field "$RR028_OUT" cron.visibility)" = "enabled_only" ] \
    && ok "the report states the CLI can only see ENABLED jobs (visibility=enabled_only)" \
    || bad "visibility not reported" "$(rr028_field "$RR028_OUT" cron.visibility)"
  [ "$(rr028_field "$RR028_OUT" reason)" = "cron_state_unverifiable" ] \
    && ok "reason names the real fault: cron_state_unverifiable (not 'absent')" \
    || bad "reason wrong" "$(rr028_field "$RR028_OUT" reason)"

  # (b) THE INSTALLER never adds, edits or deletes a row it cannot see the
  # switch state of.
  RR028_EXTRA_ENV="RR028_MOCK_NO_ALL=1" run_wire_combined --idempotent --reconcile-only
  [ "$WRC" = "0" ] \
    && ok "the fail-closed refusal exits 0 (nothing failed; nothing was attempted)" \
    || bad "the refusal must not be reported as a wiring failure" "rc=$WRC"
  [ "$(jobs_len "$BOX")" = "1" ] \
    && ok "NO job was added: still exactly ONE job" \
    || bad "the blind spot ADDED a job" "$(jobs_len "$BOX") jobs"
  [ "$(job_field "$BOX" enabled)" = "False" ] \
    && ok "the operator's job is STILL DISABLED (never re-enabled, never duplicated)" \
    || bad "the operator's disabled job was mutated" "enabled=$(job_field "$BOX" enabled)"
  [ "$(job_field "$BOX" id)" = "7" ] \
    && ok "the surviving job is the OPERATOR's (id 7)" \
    || bad "the operator's job was replaced" "id=$(job_field "$BOX" id)"
  rr028_argv_blocks "$BOX" | grep -q -e 'cron.add' -e 'cron.edit' -e 'cron.rm' \
    && bad "a mutating argv was issued in the blind spot" \
    || ok "no add/edit/rm argv was issued at all (the pass refuses before mutating)"
  [ "$(wire_state "$WOUT")" = "ENROLLED_PENDING" ] \
    && [ "$(wire_reason "$WOUT")" = "cron_state_unverifiable" ] \
    && ok "the installer reports the honest non-SCHEDULED state (never a false SCHEDULED)" \
    || bad "wire reported the wrong verdict" "$(wire_state "$WOUT")/$(wire_reason "$WOUT")"

  # (c) CONTROL: the SAME box WITH a readable gateway store still detects the
  #     disable and refuses for the RIGHT reason.
  new_box box-blindspot-db
  rr028_job "$BOX" "$(matching_job "$BOX" '{"id":"7","enabled":false}')"
  rr028_make_db "$BOX" || bad "could not build the control state DB"
  RR028_EXTRA_ENV="RR028_MOCK_NO_ALL=1" run_wire --idempotent --reconcile-only
  WRC_DB="$WRC"; WOUT_DB="$WOUT"
  [ "$(jobs_len "$BOX")" = "1" ] && [ "$(job_field "$BOX" enabled)" = "False" ] \
    && ok "control: with the DB readable the disabled job is SEEN via the store and still left alone (1 job, still disabled)" \
    || bad "control mutated the operator's job" "$(jobs_len "$BOX") jobs enabled=$(job_field "$BOX" enabled)"
  [ "$(wire_reason "$WOUT_DB")" = "cron_disabled_by_owner" ] \
    && ok "control: the reason is the specific cron_disabled_by_owner (the observer really can see it)" \
    || bad "control reason wrong" "$(wire_reason "$WOUT_DB")"
  [ "$WRC_DB" = "0" ] \
    && ok "control: an operator-disabled job does not turn the roll red (exit 0)" \
    || bad "control exit code" "rc=$WRC_DB"

  # -------------------------------------------------------------------------
  # (d) Z-1c: only the STORE shows the job and the CLI's own listing cannot be
  #     read. The store may VETO, never ESTABLISH.
  # -------------------------------------------------------------------------
  new_box box-store-only
  rr028_job "$BOX" "$(matching_job "$BOX")"
  rr028_make_db "$BOX" || bad "could not build the store-only fixture"
  [ "$(jobs_len "$BOX")" = "1" ] && [ "$(store_rows "$BOX")" = "1" ] \
    && ok "planted: the store carries the matching job while the CLI listing is made unreadable" \
    || bad "store-only plant failed" "jobs=$(jobs_len "$BOX") rows=$(store_rows "$BOX")"
  RR028_EXTRA_ENV="RR028_MOCK_LIST_MODE=unreadable" run_wire_combined --idempotent --reconcile-only
  [ "$(wire_state "$WOUT")" = "ENROLLED_PENDING" ] \
    && [ "$(wire_reason "$WOUT")" = "cron_store_unconfirmed" ] \
    && ok "Z-1c: a store-only match is NOT readiness (ENROLLED_PENDING/cron_store_unconfirmed)" \
    || bad "the store alone established readiness" "$(wire_state "$WOUT")/$(wire_reason "$WOUT")"
  [ "$WRC" != "0" ] \
    && ok "Z-1c: an uncorroborated store does not report wiring success (rc=$WRC)" \
    || bad "store-only match exited 0" "rc=$WRC"
  [ "$(jobs_len "$BOX")" = "1" ] && [ "$(store_rows "$BOX")" = "1" ] \
    && ok "Z-1c: nothing was mutated (1 CLI job, 1 store row)" \
    || bad "the store-only case mutated something" "jobs=$(jobs_len "$BOX") rows=$(store_rows "$BOX")"
  rr028_argv_blocks "$BOX" | grep -q -e 'cron.add' -e 'cron.rm' -e 'cron.edit' \
    && bad "an uncorroborated store licensed a mutation" \
    || ok "Z-1c: no add/rm/edit argv was issued"

  # -------------------------------------------------------------------------
  # (e) Z-1d: the store and the CLI's own listing CONTRADICT each other.
  # -------------------------------------------------------------------------
  new_box box-store-stale
  seed_store_only "$BOX" "$(matching_job "$BOX")"
  [ "$(jobs_len "$BOX")" = "0" ] && [ "$(store_rows "$BOX")" = "1" ] \
    && ok "planted: a matching ENABLED row exists ONLY in the store (the CLI's own listing is empty)" \
    || bad "stale-store plant failed" "jobs=$(jobs_len "$BOX") rows=$(store_rows "$BOX")"
  run_wire_combined --idempotent --reconcile-only
  [ "$(wire_state "$WOUT")" = "ENROLLED_PENDING" ] \
    && [ "$(wire_reason "$WOUT")" = "cron_source_disagreement" ] \
    && ok "Z-1d: contradicting views claim nothing (ENROLLED_PENDING/cron_source_disagreement)" \
    || bad "a contradicting store still produced a verdict" "$(wire_state "$WOUT")/$(wire_reason "$WOUT")"
  [ "$WRC" != "0" ] \
    && ok "Z-1d: a self-contradicting readback does not report wiring success (rc=$WRC)" \
    || bad "a contradicting store exited 0" "rc=$WRC"
  [ "$(jobs_len "$BOX")" = "0" ] && [ "$(store_rows "$BOX")" = "1" ] \
    && ok "Z-1d: nothing was mutated on either surface (0 CLI jobs, 1 store row)" \
    || bad "the diverged store licensed a mutation" "jobs=$(jobs_len "$BOX") rows=$(store_rows "$BOX")"
  rr028_argv_blocks "$BOX" | grep -q -e 'cron.add' -e 'cron.rm' -e 'cron.edit' \
    && bad "a diverged store licensed a mutation" \
    || ok "Z-1d: no add/rm/edit argv was issued"
fi

echo ""
echo "RESULT: $PASS passed, $FAIL failed, $SKIP skipped"
RR028_DONE=1
[ "$FAIL" -eq 0 ] || exit 1
exit 0
