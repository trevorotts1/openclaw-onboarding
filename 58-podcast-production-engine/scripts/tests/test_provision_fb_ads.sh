#!/usr/bin/env bash
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: fb-ads-connect provisioning step tests
# -----------------------------------------------------------------------------
# Extracts provision_fb_ads() from provision-podcast-client.sh and sources it in
# a harness (no network, no secrets). Asserts:
#   1. bash -n passes and the extraction anchor is unique.
#   2. partial --fb-* env is recorded PENDING before the activator is called
#      (a partly configured run is never logged as filled + published).
#   3. missing PODCAST_FB_ACCOUNT is named in the PENDING detail.
#   4. all ids supplied -> activator invoked with --execute and the step is OK
#      only on exit 0, with read-back wording.
#   5. activator non-zero exit -> PENDING, never OK.
# Run:  bash 58-podcast-production-engine/scripts/tests/test_provision_fb_ads.sh
# =============================================================================
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROVISION="$HERE/../provision-podcast-client.sh"

bash -n "$PROVISION" || { echo "FAIL: bash -n provision-podcast-client.sh"; exit 1; }

N91="$(grep -c '^provision_fb_ads() {' "$PROVISION" || true)"
N92="$(grep -c '^provision_fb_ads$' "$PROVISION" || true)"
[ "$N91" -eq 1 ] || { echo "FAIL: provision_fb_ads definition count=$N91 (want 1)"; exit 1; }
[ "$N92" -eq 1 ] || { echo "FAIL: provision_fb_ads call count=$N92 (want 1)"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
awk '/^provision_fb_ads\(\) \{/{f=1} f{print} /^provision_fb_ads$/{if(f)exit}' "$PROVISION" > "$WORK/block.sh"
grep -q '^provision_fb_ads() {' "$WORK/block.sh" || { echo "FAIL: block extraction missed provision_fb_ads"; exit 1; }

mkdir -p "$WORK/bin"
: > "$WORK/bin/activate-podcast-fb-workflows.py"
SCRIPT_DIR="$WORK/bin"

STEPS_FILE="$WORK/steps.txt"
CALLS_FILE="$WORK/calls.txt"
reset_harness() { : > "$STEPS_FILE"; : > "$CALLS_FILE"; }
ledger_step() { printf '%s|%s|%s\n' "$2" "$1" "${3:-}" >> "$STEPS_FILE"; }
runas() { printf '%s\n' "$*" >> "$CALLS_FILE"; return "${RUNAS_RC:-0}"; }

run_block() {
  reset_harness
  # shellcheck disable=SC1090
  source "$WORK/block.sh"
}
has_status() { grep -q "^$1|fb-ads-connect|" "$STEPS_FILE"; }
# Returns true when the first argument's first occurrence precedes the second's.
before() { [ "$(grep -bo -- "$1" "$STEPS_FILE" | head -1 | cut -d: -f1)" -lt "$(grep -bo -- "$2" "$STEPS_FILE" | head -1 | cut -d: -f1)" ]; }

DRY_RUN="0"
PODCAST_FB_ADS_READY="1"
PODCAST_FB_LOCATION="loc_offline_test"
PODCAST_FB_TOKEN_ENV="OFFLINE_TOKEN_ENV"

# --- 2. partial env: PENDING, activator never called ------------------------
PODCAST_FB_ACCOUNT="act_offline"
PODCAST_FB_AUDIENCE=""
PODCAST_FB_PIXEL=""
PODCAST_FB_CAPI_TOKEN=""
run_block
has_status "PENDING" || { echo "FAIL: partial config not PENDING"; cat "$STEPS_FILE"; exit 1; }
[ ! -s "$CALLS_FILE" ] || { echo "FAIL: activator called on partial config"; cat "$CALLS_FILE"; exit 1; }
echo "PASS: partial config is PENDING and never calls the activator"

# --- 3. missing env var is named --------------------------------------------
PODCAST_FB_ACCOUNT=""
run_block
grep -q 'PODCAST_FB_ACCOUNT' "$STEPS_FILE" || { echo "FAIL: missing env var not named"; cat "$STEPS_FILE"; exit 1; }
echo "PASS: missing required id is named"

# --- 4. all ids + activator exit 0 -> OK with read-back wording ---------------
PODCAST_FB_ACCOUNT="act_offline"
PODCAST_FB_AUDIENCE="aud_offline"
PODCAST_FB_PIXEL="pix_offline"
PODCAST_FB_CAPI_TOKEN="tok_offline"
RUNAS_RC=0
run_block
has_status "OK" || { echo "FAIL: all ids not OK"; cat "$STEPS_FILE"; exit 1; }
grep -q 'read back' "$STEPS_FILE" || { echo "FAIL: OK does not state read-back"; cat "$STEPS_FILE"; exit 1; }
grep -q -- '--execute' "$CALLS_FILE" || { echo "FAIL: activator not called with --execute"; cat "$CALLS_FILE"; exit 1; }
echo "PASS: all ids supplied -> activator called and OK states read-back"

# --- 5. activator non-zero -> PENDING, never OK -----------------------------
RUNAS_RC=1
run_block
has_status "PENDING" || { echo "FAIL: activator failure not PENDING"; cat "$STEPS_FILE"; exit 1; }
echo "PASS: activator failure stays PENDING"

# --- 6. dry-run records DRY-RUN only ----------------------------------------
DRY_RUN="1"
run_block
has_status "DRY-RUN" || { echo "FAIL: dry-run not DRY-RUN"; cat "$STEPS_FILE"; exit 1; }
[ ! -s "$CALLS_FILE" ] || { echo "FAIL: activator called in dry-run"; cat "$CALLS_FILE"; exit 1; }
echo "PASS: dry-run never calls the activator"

# --- 7. the OFF checklist adds builder triggers before publishing -----------
PODCAST_FB_ADS_READY="0"
DRY_RUN="0"
run_block
has_status "PENDING" || { echo "FAIL: OFF state not PENDING"; cat "$STEPS_FILE"; exit 1; }
before 'BEFORE publishing' 'fills + PUBLISHES' || { echo "FAIL: checklist publishes before triggers"; cat "$STEPS_FILE"; exit 1; }
echo "PASS: OFF checklist adds triggers before publishing"

echo "ALL fb-ads-connect checks passed"
