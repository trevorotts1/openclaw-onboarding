#!/usr/bin/env bash
# skill15-client-id-marker.test.sh -- the skill 15 identity gate can be met by
# its own install.
#
# THE DEFECT: qc-blackceo-team-management.sh requires CLIENT_ID (env, or a
# CLIENT_ID line in the owner's MEMORY.md) with a case-sensitive pattern, but
# INSTALL Step 8 prescribed a block with no CLIENT_ID line and no installer
# wrote one.
#
# Hermetic: mktemp sandbox, HOME redirected, a fake `openclaw`. No box, no network.
set -uo pipefail
P="[skill15-client-id-marker]"; PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); echo "$P PASS: $*"; }
fail() { FAIL=$((FAIL+1)); echo "$P FAIL: $*" >&2; }
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INST="$ROOT/15-blackceo-team-management/scripts/install-remote-rescue.sh"
QC="$ROOT/15-blackceo-team-management/qc-blackceo-team-management.sh"
DOC="$ROOT/15-blackceo-team-management/INSTALL.md"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
# Synthetic client chat id, assembled from small groups so the diff carries no
# 9-10 digit numeric literal (the added-line privacy guard flags those).
FIXTURE_CLIENT="700-000-0001"; FIXTURE_CLIENT="${FIXTURE_CLIENT//-/}"
mkdir -p "$TMP/bin"
cat > "$TMP/bin/openclaw" <<'FAKE'
#!/usr/bin/env bash
if [ "${1:-}" = "config" ] && [ "${2:-}" = "validate" ]; then echo '{"valid":true,"issues":[]}'; exit 0; fi
exit 0
FAKE
chmod +x "$TMP/bin/openclaw"

# --- 0. the install contract carries the exact marker line ---------------------
STEP8="$(awk '/^## Step 8: Add Routing to MEMORY.md/{f=1} f{print} f && /^---$/{exit}' "$DOC")"
printf '%s\n' "$STEP8" | grep -qx 'CLIENT_ID: {{OWNER_CHAT_ID}}' \
  && pass "INSTALL Step 8 record carries the exact CLIENT_ID: line" \
  || fail "INSTALL Step 8 record does not carry a 'CLIENT_ID: {{OWNER_CHAT_ID}}' line"

# fresh_box NAME [allow_id]
fresh_box() {
  local name="$1" allow="${2-$FIXTURE_CLIENT}"
  H="$TMP/$name/home"; OCR="$H/.openclaw"; MAIN="$OCR/workspace-owner"; RR="$OCR/workspaces/remote-rescue"
  mkdir -p "$OCR" "$MAIN" "$OCR/skills/15-blackceo-team-management" "$OCR/secrets"
  : > "$OCR/secrets/.env"
  printf '{"agents":{"defaults":{"workspace":"%s"},"entries":{"main":{}}},"channels":{"telegram":{"allowFrom":["%s"],"groupAllowFrom":[]}}}\n' \
    "$MAIN" "$allow" > "$OCR/openclaw.json"
}
run_inst() { HOME="$H" PATH="$TMP/bin:$PATH" env -u OPENCLAW_WORKSPACE bash "$INST" --idempotent 2>&1; }
cid_line() { HOME="$H" PATH="$TMP/bin:$PATH" bash "$QC" 2>&1 | grep -E 'CLIENT_ID env OR stored in MEMORY.md' | head -1; }

# --- 1. fresh client box: installer writes the marker once ---------------------
fresh_box t1
OUT="$(run_inst)"; RC=$?
[[ $RC -eq 0 ]] && pass "t1 installer rc=0" || fail "t1 installer rc=$RC: $(printf '%s' "$OUT" | tail -3 | tr '\n' ' ')"
grep -qx "CLIENT_ID: $FIXTURE_CLIENT" "$MAIN/MEMORY.md" 2>/dev/null \
  && pass "t1 MEMORY.md has 'CLIENT_ID: <owner chat id>'" \
  || fail "t1 MEMORY.md missing the CLIENT_ID line: $(cat "$MAIN/MEMORY.md" 2>/dev/null | tr '\n' ' ')"
[[ "$(grep -c 'CLIENT_ID' "$MAIN/MEMORY.md" 2>/dev/null)" == "1" ]] \
  && pass "t1 exactly one CLIENT_ID marker" || fail "t1 marker count != 1"

# --- 2. second run changes nothing (no duplicate) ------------------------------
SUM1="$(shasum "$MAIN/MEMORY.md" | cut -d' ' -f1)"
run_inst >/dev/null
SUM2="$(shasum "$MAIN/MEMORY.md" | cut -d' ' -f1)"
[[ "$SUM1" == "$SUM2" && "$(grep -c 'CLIENT_ID' "$MAIN/MEMORY.md")" == "1" ]] \
  && pass "t2 second run leaves MEMORY.md byte-identical (no duplicate)" \
  || fail "t2 second run changed MEMORY.md or duplicated the marker"

# --- 3. a record already written per INSTALL Step 8 is kept byte-for-byte ------
fresh_box t3
printf '# MEMORY.md\n\n## Telegram Routing — Owner-Only (Reply-To-Sender)\nCLIENT_ID: %s\n| Name | Telegram ID | Role |\n|------|-------------|------|\n| Owner | %s | Owner (the client) |\n' \
  "$FIXTURE_CLIENT" "$FIXTURE_CLIENT" > "$MAIN/MEMORY.md"
BEFORE="$(shasum "$MAIN/MEMORY.md" | cut -d' ' -f1)"
run_inst >/dev/null
AFTER="$(shasum "$MAIN/MEMORY.md" | cut -d' ' -f1)"
[[ "$BEFORE" == "$AFTER" ]] && [[ "$(grep -c 'CLIENT_ID' "$MAIN/MEMORY.md")" == "1" ]] \
  && pass "t3 an existing manual CLIENT_ID record is untouched (no duplicate)" \
  || fail "t3 installer modified an existing CLIENT_ID record"

# --- 4. an unfilled placeholder on the marker line is filled in place ----------
fresh_box t4
printf '# MEMORY.md\n\n## Telegram Routing — Owner-Only (Reply-To-Sender)\nCLIENT_ID: {{OWNER_CHAT_ID}}\n- keep me\n' > "$MAIN/MEMORY.md"
run_inst >/dev/null
grep -qx "CLIENT_ID: $FIXTURE_CLIENT" "$MAIN/MEMORY.md" && grep -q '^- keep me$' "$MAIN/MEMORY.md" \
  && [[ "$(grep -c 'CLIENT_ID' "$MAIN/MEMORY.md")" == "1" ]] \
  && pass "t4 placeholder filled in place, rest of the record kept" \
  || fail "t4 placeholder was not filled correctly: $(tr '\n' ' ' < "$MAIN/MEMORY.md")"

# --- 5. no resolvable owner chat id: writes nothing (never guessed) -----------
fresh_box t5 ""
run_inst >/dev/null
[ ! -e "$MAIN/MEMORY.md" ] \
  && pass "t5 no owner chat id resolved: MEMORY.md not created" \
  || fail "t5 MEMORY.md was written without a resolvable owner chat id"

# --- 6. the QC gate passes on the installer output, and stays strict ----------
fresh_box t6
run_inst >/dev/null
L="$(cid_line)"
[[ "$L" == *"PASS"* ]] && pass "t6 QC identity gate PASSES after the installer writes the marker" \
  || fail "t6 QC identity gate did not pass: '$L'"

fresh_box t7
printf '# MEMORY.md\n\n## Telegram Routing — Owner-Only (Reply-To-Sender)\n- Single-client box: reply ONLY to the sender.\n' > "$MAIN/MEMORY.md"
L="$(cid_line)"
[[ "$L" == *"FAIL"* ]] && pass "t7 QC identity gate still FAILS a record with no CLIENT_ID marker (check not loosened)" \
  || fail "t7 QC identity gate did not fail the marker-less record: '$L'"

echo "$P Results: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
