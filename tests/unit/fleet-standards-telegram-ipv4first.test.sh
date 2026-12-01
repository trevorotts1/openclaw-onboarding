#!/usr/bin/env bash
# tests/unit/fleet-standards-telegram-ipv4first.test.sh
# Proves the E4 block in scripts/apply-fleet-standards.sh: sets
# channels.telegram.network.dnsResultOrder=ipv4first only when Telegram is
# configured, IPv6 is broken, and no authored value exists. Extracts the block
# live from the shipped script; touches no real config.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO_ROOT/scripts/apply-fleet-standards.sh"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
TMP="$(mktemp -d "${TMPDIR:-/tmp}/fs-tg-ipv4.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT

python3 - "$SRC" "$TMP/block.py" <<'PY'
import sys
t = open(sys.argv[1]).read()
a = t.index("def _telegram_ipv6_broken():")
b = t.index("if _apply_telegram_ipv4first(cfg):")
open(sys.argv[2], "w").write("import os\n" + t[a:b])
PY
[[ -s "$TMP/block.py" ]] || { echo "FATAL: block not found in script"; exit 1; }

run() { # $1=forced env  $2=cfg json ; prints resulting json
  FLEET_TELEGRAM_IPV6_BROKEN="$1" python3 - "$TMP/block.py" "$2" <<'PY'
import json, sys
ns = {}
exec(open(sys.argv[1]).read(), ns)
cfg = json.loads(sys.argv[2])
ns["_apply_telegram_ipv4first"](cfg)
print(json.dumps(cfg, sort_keys=True))
PY
}
want='{"channels": {"telegram": {"network": {"dnsResultOrder": "ipv4first"}}}}'
[[ "$(run 1 '{"channels":{"telegram":{}}}')" == "$want" ]] && pass "broken IPv6 + telegram -> ipv4first set" || fail "broken IPv6 not set"
[[ "$(run 0 '{"channels":{"telegram":{}}}')" == '{"channels": {"telegram": {}}}' ]] && pass "healthy IPv6 -> unchanged" || fail "healthy IPv6 changed"
[[ "$(run 1 '{"channels":{"telegram":{"network":{"dnsResultOrder":"verbatim"}}}}')" == '{"channels": {"telegram": {"network": {"dnsResultOrder": "verbatim"}}}}' ]] && pass "authored value preserved" || fail "authored value overwritten"
[[ "$(run 1 '{"channels":{}}')" == '{"channels": {}}' ]] && pass "no telegram -> unchanged" || fail "telegram created from nothing"
[[ "$(run 1 '{"channels":{"telegram":{"network":{"autoSelectFamily":false}}}}')" == '{"channels": {"telegram": {"network": {"autoSelectFamily": false, "dnsResultOrder": "ipv4first"}}}}' ]] && pass "sibling network keys kept" || fail "sibling key lost"
echo "pass=$PASS fail=$FAIL"; [[ $FAIL -eq 0 ]]
