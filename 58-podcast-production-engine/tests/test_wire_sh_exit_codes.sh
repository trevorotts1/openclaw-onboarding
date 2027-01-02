#!/usr/bin/env bash
# =============================================================================
# PODCAST PRODUCTION ENGINE :: test_wire_sh_exit_codes.sh
# -----------------------------------------------------------------------------
# wire.sh exits nonzero when it was asked to activate a client (a client slug
# was resolved) and nothing was activated: missing secret, missing activation
# helper, or missing health guard. A box with no podcast client still exits 0
# so a skills roll never fails on it.
#
# Runs the real wire.sh inside throwaway skill roots and a throwaway HOME; no
# real openclaw config, secrets file, gateway or network is touched.
#
# Exit 0 = all checks pass. Exit 1 = one or more failed.
# =============================================================================
set -uo pipefail

SKILL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WIRE="$SKILL_ROOT/wire.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== test_wire_sh_exit_codes.sh ==="
[ -f "$WIRE" ] || { echo "FATAL: $WIRE not found"; exit 1; }
bash -n "$WIRE" || { echo "FATAL: bash -n wire.sh failed"; exit 1; }
pass "wire.sh parses as bash"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/wire-exit-codes.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# make_skill <dir> <with_helpers:0|1> <with_health:0|1>
make_skill() {
  local dir="$1" helpers="$2" health="$3"
  mkdir -p "$dir/scripts"
  cp "$WIRE" "$dir/wire.sh"
  chmod +x "$dir/wire.sh"
  if [ "$helpers" = "1" ]; then
    printf '#!/usr/bin/env bash\nexit 0\n' > "$dir/scripts/install-podcast-department.sh"
    printf '#!/usr/bin/env bash\nexit 0\n' > "$dir/scripts/register-podcast-hook.sh"
    chmod +x "$dir/scripts/install-podcast-department.sh" "$dir/scripts/register-podcast-hook.sh"
  fi
  if [ "$health" = "1" ]; then
    printf 'import sys\nsys.exit(0)\n' > "$dir/scripts/guard-activation-health.py"
    chmod +x "$dir/scripts/guard-activation-health.py"
  fi
}

# run_wire <skill-dir> <home-dir> [ENV=VALUE ...]
# PODCAST_OPENCLAW_CONFIG points at $home/no-openclaw.json (absent unless the
# scenario writes a route config there).
run_wire() {
  local skill="$1" home="$2"; shift 2
  env -i PATH="$PATH" HOME="$home" \
      PODCAST_OPENCLAW_CONFIG="$home/no-openclaw.json" \
      SECRETS_ENV_FILE="$home/no-secrets.env" \
      "$@" \
      bash "$skill/wire.sh" --idempotent
}

mkdir -p "$WORK/skill-full" "$WORK/skill-nohelpers" "$WORK/skill-nohealth"
make_skill "$WORK/skill-full" 1 1
make_skill "$WORK/skill-nohelpers" 0 0
make_skill "$WORK/skill-nohealth" 1 0

# 1. No podcast client on this box: slug unresolved -> exit 0, rescue SOP named.
mkdir -p "$WORK/home1"
OUT1="$(run_wire "$WORK/skill-full" "$WORK/home1" 2>&1)"; RC1=$?
[ "$RC1" = "0" ] && pass "no client: exits 0" || fail "no client: expected exit 0, got $RC1"
printf '%s' "$OUT1" | grep -q "SOP-PODCAST-07" \
  && pass "no client: names SOP-PODCAST-07" || fail "no client: rescue SOP not named"
[ -f "$WORK/skill-nohelpers/wire.sh" ] || fail "fixture missing"

# 2. Slug resolved (PODCAST_CLIENT_SLUG), secret missing -> nothing activated -> exit 1.
mkdir -p "$WORK/home2"
OUT2="$(run_wire "$WORK/skill-full" "$WORK/home2" PODCAST_CLIENT_SLUG=demo-slug 2>&1)"; RC2=$?
[ "$RC2" = "1" ] && pass "client slug without secret: exits 1" \
  || fail "client slug without secret: expected exit 1, got $RC2"
printf '%s' "$OUT2" | grep -q "NOT ACTIVATED" \
  && pass "client slug without secret: says nothing was wired" \
  || fail "client slug without secret: NOT ACTIVATED message missing"
printf '%s' "$OUT2" | grep -q "SOP-PODCAST-07" \
  && pass "client slug without secret: names SOP-PODCAST-07" \
  || fail "client slug without secret: rescue SOP not named"

# 3. Slug resolved from PODCAST_INTAKE_ROUTE_ID, secret missing -> exit 1.
mkdir -p "$WORK/home3"
OUT3="$(run_wire "$WORK/skill-full" "$WORK/home3" PODCAST_INTAKE_ROUTE_ID=podcast-intake-demo-slug 2>&1)"; RC3=$?
[ "$RC3" = "1" ] && pass "route id without secret: exits 1" \
  || fail "route id without secret: expected exit 1, got $RC3"
printf '%s' "$OUT3" | grep -q "demo-slug" \
  && pass "route id without secret: resolves the slug" \
  || fail "route id without secret: slug not resolved"

# 4. Slug resolved from the registered intake route in the config, secret missing -> exit 1.
mkdir -p "$WORK/home4"
printf '%s' '{"plugins":{"entries":{"webhooks":{"config":{"routes":{"podcast-intake-demo-slug":{}}}}}}}' \
  > "$WORK/home4/no-openclaw.json"
OUT4="$(run_wire "$WORK/skill-full" "$WORK/home4" 2>&1)"; RC4=$?
[ "$RC4" = "1" ] && pass "route config without secret: exits 1" \
  || fail "route config without secret: expected exit 1, got $RC4"

# 5. Missing activation helper on a client box -> exit 1, clear message.
mkdir -p "$WORK/home5"
OUT5="$(run_wire "$WORK/skill-nohelpers" "$WORK/home5" \
  PODCAST_CLIENT_SLUG=demo-slug PODCAST_INTAKE_HOOK_SECRET=test-value 2>&1)"; RC5=$?
[ "$RC5" = "1" ] && pass "missing activation helper on a client box: exits 1" \
  || fail "missing activation helper on a client box: expected exit 1, got $RC5"
printf '%s' "$OUT5" | grep -q "install-podcast-department.sh is not present" \
  && pass "missing activation helper: names the missing helper" \
  || fail "missing activation helper: helper name missing"
printf '%s' "$OUT5" | grep -q "test-value" \
  && fail "missing activation helper: secret value leaked in output" \
  || pass "missing activation helper: secret value never printed"

# 6. No client box with a missing helper -> exit 0 (nothing to wire).
mkdir -p "$WORK/home6"
OUT6="$(run_wire "$WORK/skill-nohelpers" "$WORK/home6" 2>&1)"; RC6=$?
[ "$RC6" = "0" ] && pass "no client, missing helper: exits 0" \
  || fail "no client, missing helper: expected exit 0, got $RC6"

# 7. Helpers pass but health guard missing on a client box -> exit 1.
mkdir -p "$WORK/home7"
OUT7="$(run_wire "$WORK/skill-nohealth" "$WORK/home7" \
  PODCAST_CLIENT_SLUG=demo-slug PODCAST_INTAKE_HOOK_SECRET=test-value 2>&1)"; RC7=$?
[ "$RC7" = "1" ] && pass "missing health guard on a client box: exits 1" \
  || fail "missing health guard on a client box: expected exit 1, got $RC7"
printf '%s' "$OUT7" | grep -q "NOT independently health-checked" \
  && pass "missing health guard: says it was not health-checked" \
  || fail "missing health guard: message missing"

# 8. Everything present on a client box -> exit 0 and wired.
mkdir -p "$WORK/home8"
OUT8="$(run_wire "$WORK/skill-full" "$WORK/home8" \
  PODCAST_CLIENT_SLUG=demo-slug PODCAST_INTAKE_HOOK_SECRET=test-value 2>&1)"; RC8=$?
[ "$RC8" = "0" ] && pass "fully wired client box: exits 0" \
  || fail "fully wired client box: expected exit 0, got $RC8"
printf '%s' "$OUT8" | grep -q "podcast engine wired for demo-slug" \
  && pass "fully wired client box: reports wired" \
  || fail "fully wired client box: wired line missing"

echo ""
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
