#!/usr/bin/env bash
# send-dashboard-link.test.sh — LINK-H proof.
# A client asks for a dashboard link on a finished company (new phone). The
# sender must: mint through the Command Center's own owner-login tool, send ONE
# message to the owner chat, never to an operator chat, and send NOTHING on a
# second call inside the cooldown.
# Hermetic: mktemp sandbox, stubbed npx + openclaw, no network, no box.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$ROOT/23-ai-workforce-blueprint/scripts/send-dashboard-link.sh"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d)"; trap 'rm -rf "$SANDBOX"' EXIT

# Portable wall-clock bound for every invocation (macOS ships no `timeout`).
run_to() { local secs="$1"; shift; perl -e 'alarm shift; exec @ARGV' "$secs" "$@"; }

if [ ! -f "$SCRIPT" ]; then
  bad "send-dashboard-link.sh missing"
  printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
  exit 1
fi

BIN="$SANDBOX/bin"; mkdir -p "$BIN"
CC="$SANDBOX/cc"; mkdir -p "$CC/scripts"
: > "$CC/scripts/mint-owner-login.ts"

# Stub npx: stand-in for `npx tsx scripts/mint-owner-login.ts`. Same output
# shape as the real tool: the private link on line one, expiry note on line two.
cat > "$BIN/npx" <<'EOF'
#!/usr/bin/env bash
echo "https://board.example.test/owner-login?ticket=aaaa.bbbb"
echo "expires at 2026-01-01T00:00:00.000Z (ten minutes, single use)"
EOF
# Stub openclaw: records every send target+message, answers the gateway ACK.
cat > "$BIN/openclaw" <<'EOF'
#!/usr/bin/env bash
target=""; msg=""
while [ $# -gt 0 ]; do
  case "$1" in
    --target) target="$2"; shift ;;
    --message) msg="$2"; shift ;;
  esac
  shift
done
printf '%s\n' "$target" >> "$CALLS"
printf '%s\n---END---\n' "$msg" >> "$MSGS"
python3 - "$target" <<'PY'
import json,sys
print(json.dumps({"ok":True,"payload":{"messageId":"m1","chatId":sys.argv[1],"channel":"telegram"}}))
PY
exit 0
EOF
chmod +x "$BIN/npx" "$BIN/openclaw"

OWNER=5551234
OPERATORS="5252140759 6663821679 6771245262"

# ── Case 1: one message to the owner, none to an operator ────────────────────
H1="$SANDBOX/home1"; mkdir -p "$H1/.openclaw"; CALLS="$SANDBOX/calls1.log"; MSGS="$SANDBOX/msgs1.log"; : > "$CALLS"; : > "$MSGS"
OUT="$(HOME="$H1" CALLS="$CALLS" MSGS="$MSGS" CC_APP_DIR="$CC" \
  DASHBOARD_LINK_MINT_CMD="npx tsx scripts/mint-owner-login.ts" \
  OPENCLAW_OWNER_CHAT_ID="$OWNER" PATH="$BIN:$PATH" \
  run_to 120 bash "$SCRIPT" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "first call exits 0" || bad "first call exit $RC (want 0): $OUT"
N="$(wc -l < "$CALLS" | tr -d ' ')"
[ "$N" = "1" ] && ok "exactly one message sent" || bad "sent $N messages (want 1)"
grep -qx "$OWNER" "$CALLS" && ok "message addressed to the owner chat" || bad "owner chat not the target"
grep -q "https://board.example.test/owner-login?ticket=aaaa.bbbb" "$MSGS" \
  && ok "message carries the minted link" || bad "message missing the minted link"
for op in $OPERATORS; do
  grep -qx "$op" "$CALLS" && bad "message sent to operator $op" || ok "nothing sent to operator $op"
done

# ── Case 2: second call inside the cooldown sends nothing ────────────────────
OUT2="$(HOME="$H1" CALLS="$CALLS" MSGS="$MSGS" CC_APP_DIR="$CC" \
  DASHBOARD_LINK_MINT_CMD="npx tsx scripts/mint-owner-login.ts" \
  OPENCLAW_OWNER_CHAT_ID="$OWNER" PATH="$BIN:$PATH" \
  run_to 120 bash "$SCRIPT" 2>&1)"; RC2=$?
[ "$RC2" -eq 7 ] && ok "second call inside cooldown exits 7" || bad "second call exit $RC2 (want 7): $OUT2"
N2="$(wc -l < "$CALLS" | tr -d ' ')"
[ "$N2" = "1" ] && ok "cooldown sent nothing further" || bad "cooldown sent again ($N2 lines)"

# ── Case 3: an operator chat pinned as owner is refused, nothing sent ────────
H3="$SANDBOX/home3"; mkdir -p "$H3/.openclaw"; CALLS3="$SANDBOX/calls3.log"; MSGS3="$SANDBOX/msgs3.log"; : > "$CALLS3"; : > "$MSGS3"
OUT3="$(HOME="$H3" CALLS="$CALLS3" MSGS="$MSGS3" CC_APP_DIR="$CC" \
  DASHBOARD_LINK_MINT_CMD="npx tsx scripts/mint-owner-login.ts" \
  OPENCLAW_OWNER_CHAT_ID=5252140759 PATH="$BIN:$PATH" \
  run_to 120 bash "$SCRIPT" 2>&1)"; RC3=$?
[ "$RC3" -eq 4 ] && ok "operator-only owner record refused (exit 4)" || bad "operator-only exit $RC3 (want 4): $OUT3"
[ ! -s "$CALLS3" ] && ok "refusal sent nothing" || bad "refusal still sent a message"

# ── Case 4 (H9 / WS21-c): owner IS the operator on the operator's own box ────
# Registration `self`, operator-box marker present, the only owner record is an
# operator chat. Spec: send to that owner chat. Dry run: nothing minted, nothing
# sent; the line says it would send to the owner chat.
H4="$SANDBOX/home4"; mkdir -p "$H4/.openclaw"; : > "$H4/.openclaw/.operator-is-owner"
cat > "$H4/.openclaw/openclaw.json" <<'EOF'
{"env":{"vars":{"OPENCLAW_OWNER_CHAT_ID":"5252140759"}}}
EOF
CALLS4="$SANDBOX/calls4.log"; MSGS4="$SANDBOX/msgs4.log"; : > "$CALLS4"; : > "$MSGS4"
OUT4="$(HOME="$H4" CALLS="$CALLS4" MSGS="$MSGS4" CC_APP_DIR="$CC" \
  PATH="$BIN:$PATH" \
  run_to 120 bash "$SCRIPT" --dry-run 2>&1)"; RC4=$?
[ "$RC4" -eq 0 ] && ok "owner-is-operator dry run exits 0" || bad "owner-is-operator dry run exit $RC4 (want 0): $OUT4"
case "$OUT4" in
  *"DRY-RUN"*"would send to owner chat"*) ok "dry run says it would send to the owner chat" ;;
  *) bad "dry run did not say 'would send to owner chat': $OUT4" ;;
esac
[ ! -s "$CALLS4" ] && ok "owner-is-operator dry run sent nothing" || bad "dry run sent a message"

# ── Case 5 (H9): a CLIENT box with a separate operator is unchanged ─────────
# Same shape, but no operator-box marker and a client-kind registration: the
# operator chat must stay refused exactly as on main.
H5="$SANDBOX/home5"; mkdir -p "$H5/.openclaw"
cat > "$H5/.openclaw/openclaw.json" <<'EOF'
{"env":{"vars":{"OPENCLAW_OWNER_CHAT_ID":"5252140759"}}}
EOF
CC5="$SANDBOX/cc5"; mkdir -p "$CC5/scripts"; : > "$CC5/scripts/mint-owner-login.ts"
printf 'MC_TENANT_REGISTRY_JSON=%s\n' \
  '{"client.example.test":{"kind":"client","tenantId":"t","companyId":"c","installationId":"i","clientId":"x"}}' \
  > "$CC5/.env.local"
CALLS5="$SANDBOX/calls5.log"; MSGS5="$SANDBOX/msgs5.log"; : > "$CALLS5"; : > "$MSGS5"
OUT5="$(HOME="$H5" CALLS="$CALLS5" MSGS="$MSGS5" CC_APP_DIR="$CC5" \
  PATH="$BIN:$PATH" \
  run_to 120 bash "$SCRIPT" --dry-run 2>&1)"; RC5=$?
[ "$RC5" -eq 4 ] && ok "client box with operator-only record still refused (exit 4)" \
  || bad "client box exit $RC5 (want 4): $OUT5"
[ ! -s "$CALLS5" ] && ok "client box sent nothing" || bad "client box sent a message"

printf '\n%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
