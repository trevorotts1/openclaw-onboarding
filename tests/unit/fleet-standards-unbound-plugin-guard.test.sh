#!/usr/bin/env bash
# tests/unit/fleet-standards-unbound-plugin-guard.test.sh
#
# Guards the UNBOUND-PLUGIN GUARD in scripts/apply-fleet-standards.sh: an
# installed plugin whose manifest requires per-box config (council-before-
# dispatch) must NOT be added to plugins.allow while its plugins.entries
# config is missing or incomplete, because `openclaw config validate` then
# fails on every required key and the whole roll is rolled back (rc=2).
# The block is extracted live from the shipped script; no real config is touched.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO_ROOT/scripts/apply-fleet-standards.sh"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
TMP="$(mktemp -d "${TMPDIR:-/tmp}/unbound-guard.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT

s="$(grep -nE 'DYNAMIC plugins\.allow — vetted-bundled-only plugin gate' "$SRC" | head -1 | cut -d: -f1)"
e="$(grep -nE 'DEFECT 1 \(v13\.1\.3\) — schema-version-aware no-refusal baseline\.' "$SRC" | head -1 | cut -d: -f1)"
[[ -n "$s" && -n "$e" && "$e" -gt "$s" ]] || { echo "FATAL: anchors not found"; exit 1; }
sed -n "$((s+1)),$((e-1))p" "$SRC" > "$TMP/block.py"

cat > "$TMP/driver.py" <<'PY'
import json, os, sys
from pathlib import Path
cfg = json.load(open(os.environ["CFG"]))
exec(compile(open(os.environ["BLOCK"]).read(), "block", "exec"))
print("ALLOW=" + ",".join(cfg.get("plugins", {}).get("allow", [])))
PY

printf '{"plugins":[{"id":"moonshot","origin":"bundled"},{"id":"council-before-dispatch","origin":"global"}]}' > "$TMP/plugins.json"
FULL='{"channel":"telegram","accountId":"a","conversationId":"1","senderIds":["1"],"agentId":"main","agentWorkspace":"/w","councilAskPath":"/c","stateDir":"/s"}'

run() { CFG="$1" BLOCK="$TMP/block.py" FLEET_PLUGINS_ENUM_OK=1 FLEET_PLUGINS_JSON_FILE="$TMP/plugins.json" FLEET_DENYLIST_FILE="" python3 "$TMP/driver.py" 2>&1; }

echo '{"plugins":{"allow":[]}}' > "$TMP/c1.json"
o="$(run "$TMP/c1.json")"
[[ "$o" == *"ALLOW=moonshot"* && "$o" != *"council-before-dispatch,"* && "$o" != *"ALLOW=council"* && "$o" != *",council-before-dispatch"* ]] \
  && pass "1: no entry -> council-before-dispatch held back, moonshot kept" || fail "1: $o"

echo '{"plugins":{"allow":[],"entries":{"council-before-dispatch":{"enabled":true,"config":{}}}}}' > "$TMP/c2.json"
o="$(run "$TMP/c2.json")"
[[ "$o" == *"held back 1"* && "$o" == *"ALLOW=moonshot" ]] \
  && pass "2: empty config -> held back (exact observed failure shape)" || fail "2: $o"

echo "{\"plugins\":{\"allow\":[],\"entries\":{\"council-before-dispatch\":{\"enabled\":true,\"config\":$FULL}}}}" > "$TMP/c3.json"
o="$(run "$TMP/c3.json")"
[[ "$o" == *"ALLOW=council-before-dispatch,moonshot" && "$o" != *"held back"* ]] \
  && pass "3: complete entry -> allow-listed as before" || fail "3: $o"

echo "=== Results: $PASS passed, $FAIL failed ==="
[[ "$FAIL" -eq 0 ]]
