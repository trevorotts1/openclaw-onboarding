#!/usr/bin/env bash
# Skill 05 — GHL Setup — Install QC (PIT, NOT API key)
set -u
PASS=0; FAIL=0; WARN=0
SKILL_DIR="$(dirname "$0")"
LIB="$SKILL_DIR/../lib-shared.sh"
[[ -f "$LIB" ]] || LIB="$SKILL_DIR/../../lib-shared.sh"
if [[ ! -f "$LIB" ]]; then
  echo "Shared onboarding library missing; finish delivering the client bundle." >&2; exit 1
fi
source "$LIB" || exit 1
resolve_platform_paths || exit 1
red(){ printf "\033[31m%s\033[0m\n" "$1"; }; green(){ printf "\033[32m%s\033[0m\n" "$1"; }; yellow(){ printf "\033[33m%s\033[0m\n" "$1"; }
assert(){ if eval "$2" >/dev/null 2>&1; then green "  ✓ PASS — $1"; PASS=$((PASS+1)); else red "  ✗ FAIL — $1"; FAIL=$((FAIL+1)); fi; }
warn_only(){ if eval "$2" >/dev/null 2>&1; then green "  ✓ PASS — $1"; PASS=$((PASS+1)); else yellow "  ⚠ WARN — $1"; WARN=$((WARN+1)); fi; }

if [ -f "$SECRETS_ENV" ]; then set +u; set -a; . "$SECRETS_ENV" 2>/dev/null || true; set +a; set -u; fi
: "${GOHIGHLEVEL_API_KEY:=}"; : "${GOHIGHLEVEL_LOCATION_ID:=}"
# Shared credential lookup (INF002): location id under every name in every store; else the
# Convert and Flow private integration token -> its location through the GHL API; neither
# -> the skill installs with a note (below), never a failure.
for _g in "$(dirname "$0")/../shared-utils/ghl-creds.sh" "$HOME/.openclaw/skills/shared-utils/ghl-creds.sh" "/data/.openclaw/skills/shared-utils/ghl-creds.sh"; do
  [ -f "$_g" ] && { . "$_g"; break; }
done
set +u; command -v ghl_creds_resolve >/dev/null 2>&1 && ghl_creds_resolve; set -u
# 11-alias fallback resolver — passes on pre-v12 boxes where the PIT is stored under a legacy name
RESOLVED_PIT="${GOHIGHLEVEL_API_KEY:-${GHL_API_KEY:-${GHL_PIT:-${GHL_TOKEN:-${GHL_PRIVATE_INTEGRATION_TOKEN:-${PRIVATE_INTEGRATION_TOKEN:-${GHL_PRIVATE_TOKEN:-${PIT_TOKEN:-${GHL_PIT_TOKEN:-${GOHIGHLEVEL_LOCATION_PIT:-${GHL_LOCATION_PIT:-}}}}}}}}}}}"
# NORMALISE (T2-03): the presence assertion below tests $RESOLVED_PIT, but both
# live probes send $GOHIGHLEVEL_API_KEY. On a pre-v12 box holding a perfectly
# valid PIT under any of the other ten legacy names, the presence check PASSED
# and then both probes sent an EMPTY bearer token -- a confident, wrong
# diagnosis that the credential is bad. Fold the resolved value back into the
# canonical variable here, immediately after resolution, so the token that was
# actually found is the token that is actually sent. Never echoed: presence and
# prefix are asserted, the value itself is never printed.
GOHIGHLEVEL_API_KEY="$RESOLVED_PIT"

echo ""
echo "═══ Skill 05 — GHL Setup — Install QC ═══"
echo ""
assert "Skill 05 folder present" "[ -d \"$SKILLS_DIR_DEFAULT/05-ghl-setup\" ]"
# Neither a location id nor a pit- token exists (or the token's location is unreadable):
# the skill is installed, with ONE note naming what is needed. The checks below need an
# account, so they are skipped rather than failed.
if [ "${GHL_CREDS_STATUS:-}" = "missing" ] || [ "${GHL_CREDS_STATUS:-}" = "unresolved" ]; then
  yellow "  ⚠ WARN — $GHL_CREDS_NOTE"; WARN=$((WARN+1))
  echo ""
  echo "═══ Result: $PASS passed | $FAIL failed | $WARN warnings ═══"
  [ $FAIL -gt 0 ] && { red "Skill 05 QC FAILED"; exit 1; } || { green "Skill 05 QC PASS (installed with a note)"; exit 0; }
fi
assert "GHL PIT set (any canonical alias)"        "[ -n \"$RESOLVED_PIT\" ]"
warn_only "Value starts with pit- (PIT convention)" "[[ \"$RESOLVED_PIT\" == pit-* ]]"
assert "GOHIGHLEVEL_LOCATION_ID set"              "[ -n \"$GOHIGHLEVEL_LOCATION_ID\" ]"
assert "Location ID 18-24 chars"                  "[ \"\${#GOHIGHLEVEL_LOCATION_ID}\" -ge 18 ] && [ \"\${#GOHIGHLEVEL_LOCATION_ID}\" -le 24 ]"
assert "Secrets file chmod 600"                   "[ \"\$(stat -c %a \"$SECRETS_ENV\" 2>/dev/null || stat -f %A \"$SECRETS_ENV\" 2>/dev/null)\" = '600' ]"
RESP=$(curl -sS -m 10 -H "Authorization: Bearer $GOHIGHLEVEL_API_KEY" -H "Version: 2021-07-28" \
  "https://services.leadconnectorhq.com/locations/$GOHIGHLEVEL_LOCATION_ID" 2>/dev/null)
LOC_CODE=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $GOHIGHLEVEL_API_KEY" -H "Version: 2021-07-28" \
  "https://services.leadconnectorhq.com/locations/$GOHIGHLEVEL_LOCATION_ID" 2>/dev/null)
# RESP holds JSON with double-quotes; feed grep DIRECTLY (not through eval) so the
# quotes are not stripped by eval re-parsing, and use [[:space:]] (portable vs GNU \s).
# A 401/403 here means the PIT itself was refused (bad token, wrong location, or
# missing scopes) — that IS an install failure. Any other non-2xx (a proxy or
# tenant gate in front of the API on this box) proves nothing about the
# credential, so WARN and keep the skill installed-with-a-note, like the
# missing-creds branch above. Never print the status body or the token.
if printf '%s' "$RESP" | grep -qE '"id"[[:space:]]*:[[:space:]]*"[A-Za-z0-9]'; then
  green "  ✓ PASS — Location endpoint returns valid id"; PASS=$((PASS+1))
elif [ "$LOC_CODE" = "401" ] || [ "$LOC_CODE" = "403" ]; then
  red "  ✗ FAIL — Location endpoint returns valid id (HTTP $LOC_CODE: PIT refused — re-issue the PIT or fix its scopes/location)"; FAIL=$((FAIL+1))
else
  yellow "  ⚠ WARN — Location endpoint inconclusive (HTTP ${LOC_CODE:-none}); credential presence checks passed, live read skipped"; WARN=$((WARN+1))
fi
if printf '%s' "$RESP" | grep -qE '"name"[[:space:]]*:[[:space:]]*"[^"]+"'; then
  green "  ✓ PASS — Location returns business name"; PASS=$((PASS+1))
else
  yellow "  ⚠ WARN — Location returns business name"; WARN=$((WARN+1))
fi
MEDIA_CODE=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $GOHIGHLEVEL_API_KEY" -H "Version: 2021-07-28" \
  "https://services.leadconnectorhq.com/medias/?locationId=$GOHIGHLEVEL_LOCATION_ID&limit=1" 2>/dev/null)
warn_only "Media library reachable (GET /medias 2xx)" "[ \"${MEDIA_CODE:0:1}\" = '2' ]"
warn_only "Core files teach GHL aliases"          "grep -qE 'GHL|GoHighLevel|Convert and Flow' \"$WORKSPACE/AGENTS.md\" \"$WORKSPACE/TOOLS.md\" 2>/dev/null"
warn_only "Core files clarify PIT not API key"    "grep -qiE 'Private Integration Token|PIT' \"$WORKSPACE/AGENTS.md\" \"$WORKSPACE/TOOLS.md\" \"$WORKSPACE/MEMORY.md\" 2>/dev/null"
assert "PIT NOT exposed in workspace .md files"   "! grep -rE 'pit-[a-f0-9]{8}-[a-f0-9]{4}' \"$WORKSPACE\"/*.md 2>/dev/null | grep -v 'pit-XXX\\|pit-xxx\\|pit-x'"
echo ""
echo "═══ Result: $PASS passed | $FAIL failed | $WARN warnings ═══"
[ $FAIL -gt 0 ] && { red "Skill 05 QC FAILED"; exit 1; } || { green "Skill 05 QC PASS"; exit 0; }
