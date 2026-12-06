#!/usr/bin/env bash
# tests/unit/mc-route-hint.test.sh
#
# WFC D-09 -- `mc-route.sh task --hint "<department>" "<title>" "<words>"`: the assistant's own department
# guess rides along as `routing_hint` (Command Center offers it to its model step as one more guess, never a
# decision). Drives the REAL scripts/mc-route.sh against a stub curl that records every posted body.
#   (a) no --hint: the body is exactly what it was before (no routing_hint key).
#   (b) --hint "<x>": routing_hint=<x>, title and description untouched, no department_slug.
#   (c) --hint=<x> form works the same.
#   (d) the hint is not part of the idempotency key: same job with and without a hint in 60 s = one card.
#   (e) a hint is trimmed, whitespace-collapsed and capped at 80 characters; an empty hint adds nothing.
#   (f) a title that merely starts with the letters "--hint" later in the text is never eaten (only the first word counts).
#   (g) both stamper heredocs carry the same helper (sync test covers byte identity; here: they accept --hint).
set -uo pipefail
PASS=0; FAIL=0; ERRORS=()
ok()   { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); ERRORS+=("$1"); }
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MC_ROUTE="$REPO_ROOT/scripts/mc-route.sh"
echo ""; echo "=== mc-route.sh --hint (WFC D-09) ==="; echo ""
WORK="$(mktemp -d "${TMPDIR:-/tmp}/mc-route-hint-test.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/home" "$WORK/state"
cat > "$WORK/bin/curl" <<'STUB'
#!/usr/bin/env bash
body=""
for a in "$@"; do case "$a" in @*) body="$(cat "${a#@}")" ;; esac; done
printf '%s\n' "$body" >> "$STUB_DIR/posted.jsonl"
key="$(printf '%s' "$body" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("idempotency_key",""))')"
touch "$STUB_DIR/keys"
if grep -qxF "$key" "$STUB_DIR/keys"; then
  printf '{"ok":true,"deduped":true,"task_id":"t-dup","workspace_id":"sales","resolved_by":"auto-route:sales"}\n200'
else
  printf '%s\n' "$key" >> "$STUB_DIR/keys"
  printf '{"ok":true,"deduped":false,"task_id":"t-1","workspace_id":"sales","resolved_by":"auto-route:sales"}\n201'
fi
STUB
chmod +x "$WORK/bin/curl"
OUT=""; RC=0
run() {
  OUT="$(env PATH="$WORK/bin:$PATH" HOME="$WORK/home" STUB_DIR="$WORK" MC_ROUTE_STATE_DIR="$WORK/state" MC_ROUTE_MAX_RETRIES=0 \
      MC_ROUTE_INGEST_URL="http://127.0.0.1:4000/api/tasks/ingest" bash "$MC_ROUTE" "$@" 2>&1)"; RC=$?
}
cards() { [ -f "$WORK/keys" ] && wc -l < "$WORK/keys" | tr -d ' ' || echo 0; }
field() { tail -n 1 "$WORK/posted.jsonl" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('$1', '<absent>'))"; }
WORDS="Send the proposal to the Hartley lead"

echo "--- (a) no hint: nothing new in the body ---"
run task "Hartley proposal" "$WORDS"
[ "$RC" -eq 0 ] && [ "$(field routing_hint)" = "<absent>" ] && ok "(a) no routing_hint key without --hint" || fail "(a) rc=$RC hint=$(field routing_hint)"
keys="$(tail -n 1 "$WORK/posted.jsonl" | python3 -c 'import json,sys; print(",".join(sorted(json.load(sys.stdin))))')"
[ "$keys" = "description,external_session_id,idempotency_key,priority,source,title" ] && ok "(a) body keys unchanged" || fail "(a) keys=$keys"

echo "--- (b) --hint carries the guess ---"
run task --hint "Sales" "Hartley proposal two" "$WORDS"
[ "$RC" -eq 0 ] && [ "$(field routing_hint)" = "Sales" ] && ok "(b) routing_hint=Sales" || fail "(b) rc=$RC hint=$(field routing_hint) out=$OUT"
[ "$(field title)" = "Hartley proposal two" ] && [ "$(field description)" = "$WORDS" ] && ok "(b) title and words untouched" || fail "(b) title=$(field title)"
[ "$(field department_slug)" = "<absent>" ] && ok "(b) still no department_slug (CC picks)" || fail "(b) department_slug present"
printf '%s\n' "$OUT" | grep -q '^ROUTED ' && ok "(b) prints ROUTED" || fail "(b) $OUT"

echo "--- (c) --hint=<x> form ---"
run task --hint=Marketing "Newsletter" "Write the March newsletter"
[ "$RC" -eq 0 ] && [ "$(field routing_hint)" = "Marketing" ] && [ "$(field title)" = "Newsletter" ] && ok "(c) --hint=Marketing" || fail "(c) hint=$(field routing_hint) title=$(field title)"

echo "--- (d) the hint is not part of the dedupe key ---"
before="$(cards)"
run task "Same job" "Same words for the dedupe case"
run task --hint "Sales" "Same job" "Same words for the dedupe case"
[ "$(cards)" = "$((before + 1))" ] && ok "(d) with and without a hint = one card" || fail "(d) cards $before -> $(cards)"

echo "--- (e) trimmed, collapsed, capped; empty adds nothing ---"
run task --hint "   Customer    Support  " "Refund" "Refund the order"
[ "$(field routing_hint)" = "Customer Support" ] && ok "(e) whitespace collapsed" || fail "(e) hint=[$(field routing_hint)]"
long="$(python3 -c 'print("A"*200)')"
run task --hint "$long" "Long hint" "Long hint words"
[ "$(field routing_hint | wc -c | tr -d ' ')" = "81" ] && ok "(e) capped at 80 characters" || fail "(e) len=$(field routing_hint | wc -c)"
run task --hint "" "Empty hint" "Empty hint words"
[ "$RC" -eq 0 ] && [ "$(field routing_hint)" = "<absent>" ] && [ "$(field title)" = "Empty hint" ] && ok "(e) empty hint adds nothing and eats nothing" || fail "(e) hint=$(field routing_hint) title=$(field title)"

echo "--- (f) --hint only counts as the first word after task ---"
run task "Plan the offsite" "Pick a venue --hint Sales is not a flag here"
[ "$(field routing_hint)" = "<absent>" ] && [ "$(field description)" = "Pick a venue --hint Sales is not a flag here" ] && ok "(f) later --hint is owner words" || fail "(f) hint=$(field routing_hint)"

echo "--- (g) the stamped copies accept it too ---"
for f in scripts/apply-fleet-standards.sh scripts/apply-routing-fix.sh; do
  grep -q 'routing_hint' "$REPO_ROOT/$f" && ok "(g) $f carries routing_hint" || fail "(g) $f stale"
done
echo ""; echo "=== mc-route --hint: $PASS passed, $FAIL failed ==="
[ "$FAIL" -gt 0 ] && { for e in "${ERRORS[@]}"; do echo "  - $e"; done; exit 1; }
exit 0
