#!/usr/bin/env bash
# W3 stale-duplicate cleanup: pre-existing duplicate
# weekly-onboarding-update agent-prompt crons collapse to one.
#
# Shape: Monique box carried the name twice; oc_box_update_cron_ensure
# (command path) already removes leftovers, but when command jobs are
# unavailable (rc 1) update-skills.sh falls to the agent-prompt path which
# only refreshed the FIRST job and left every duplicate firing forever.
# _wou_collapse_duplicate_weekly_crons (extracted from the real
# update-skills.sh) runs before that refresh: keep first, `cron rm` extras
# by id. Rerun-twice => still exactly one. Garbage/empty input => no-op.
# Uses tests/fixtures/fake-openclaw-cron.py (FAKE_OC_JOBS_FILE store).
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="${US_OVERRIDE:-$REPO/update-skills.sh}"
T="$(mktemp -d "${TMPDIR:-/tmp}/w3-dedupe.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
cleanup() { [ -n "$T" ] && [ -d "$T" ] && rm -rf "$T"; }
trap cleanup EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

mkdir -p "$T/bin"
cat > "$T/bin/openclaw" <<SHIM
#!/usr/bin/env bash
exec python3 "$REPO/tests/fixtures/fake-openclaw-cron.py" "\$@"
SHIM
chmod +x "$T/bin/openclaw"
export PATH="$T/bin:$PATH" FAKE_OC_JOBS_FILE="$T/jobs.json" FAKE_OC_CALLS_FILE="$T/calls"

extract_fn() {
  # Function is defined indented (inside main); match name anywhere, stop
  # at the first line that is exactly the closing indent + brace.
  awk -v n="$1" 'index($0, n "() {") { f = 1 } f { print } f && /^    }$/ { exit }' "$US"
}
# The function body ends at 4-space indent inside main(); extract to file
# and de-indent one level so it can be sourced at top level.
# Extract verbatim (indentation intact, incl. the python heredoc body whose
# indentation is load-bearing) and source it: bash allows indented defs.
extract_fn _wou_collapse_duplicate_weekly_crons > "$T/fn.sh"
if ! grep -q '_wou_collapse_duplicate_weekly_crons()' "$T/fn.sh"; then
  echo "FAIL extraction: _wou_collapse_duplicate_weekly_crons not found in update-skills.sh"
  exit 1
fi
# shellcheck source=/dev/null
source "$T/fn.sh"

seed_dup_pair() {
  cat > "$FAKE_OC_JOBS_FILE" <<'JSON'
[{"id":"keep-1","name":"weekly-onboarding-update","cron":"0 3 * * 0","agent":"main","message":"p","kind":"agentTurn","payload":{"kind":"agentTurn"},"schedule":{"expr":"0 3 * * 0"},"delivery":{"mode":"none"}},
 {"id":"dup-2","name":"weekly-onboarding-update","cron":"0 3 * * 0","agent":"main","message":"p","kind":"agentTurn","payload":{"kind":"agentTurn"},"schedule":{"expr":"0 3 * * 0"},"delivery":{"mode":"none"}},
 {"id":"other-3","name":"some-other-job","cron":"0 3 * * 0","agent":"main","message":"p","kind":"agentTurn","payload":{"kind":"agentTurn"},"schedule":{"expr":"0 3 * * 0"},"delivery":{"mode":"none"}}]
JSON
}
count_named() {
  python3 - "$FAKE_OC_JOBS_FILE" "$1" <<'PY'
import json, sys
jobs = json.load(open(sys.argv[1]))
print(sum(1 for j in jobs if j.get("name") == sys.argv[2]))
PY
}
list_json() { openclaw cron list --json 2>/dev/null; }

# W3a: dup pair -> single instance, first kept, unrelated kept.
seed_dup_pair
OUT="$(_wou_collapse_duplicate_weekly_crons "$(list_json)")"
if [ "$(count_named weekly-onboarding-update)" = "1" ] \
   && grep -q '"keep-1"' "$FAKE_OC_JOBS_FILE" && ! grep -q '"dup-2"' "$FAKE_OC_JOBS_FILE" \
   && grep -q '"some-other-job"' "$FAKE_OC_JOBS_FILE" \
   && printf '%s' "$OUT" | grep -q 'removed duplicate weekly-onboarding-update job dup-2'; then
  ok "W3a duplicate pair collapsed to first job; unrelated job kept"
else
  bad "W3a dup collapse failed (count=$(count_named weekly-onboarding-update); out: $OUT; jobs: $(cat "$FAKE_OC_JOBS_FILE"))"
fi

# W3b: rerun-twice fixture => still single instance (converges).
_wou_collapse_duplicate_weekly_crons "$(list_json)" >/dev/null
if [ "$(count_named weekly-onboarding-update)" = "1" ] && grep -q '"keep-1"' "$FAKE_OC_JOBS_FILE"; then
  ok "W3b rerun converges: still exactly one weekly-onboarding-update"
else
  bad "W3b rerun broke convergence (count=$(count_named weekly-onboarding-update))"
fi

# W3c: garbage/empty input is a no-op (never guesses, never deletes).
seed_dup_pair
_wou_collapse_duplicate_weekly_crons ""
_wou_collapse_duplicate_weekly_crons "not json at all"
if [ "$(count_named weekly-onboarding-update)" = "2" ]; then
  ok "W3c empty/garbage list input leaves jobs untouched"
else
  bad "W3c garbage input mutated jobs (count=$(count_named weekly-onboarding-update))"
fi

[ "$fail" -eq 0 ] && echo "PASS w3-stale-duplicate-cleanup" || echo "FAIL w3-stale-duplicate-cleanup"
exit "$fail"
