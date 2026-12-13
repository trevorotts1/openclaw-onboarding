#!/usr/bin/env bash
# tests/unit/fleet-standards-redact-dumps.test.sh
# B10: apply-fleet-standards BEFORE/AFTER dumps must never print secret-shaped
# values (botToken, apiKey, token, secret, password) to stdout / install log.
# Extracts the redact helper + dump block live from the shipped script.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO_ROOT/scripts/apply-fleet-standards.sh"
PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
TMP="$(mktemp -d "${TMPDIR:-/tmp}/fs-redact.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT

# Extract _redact_for_dump (and its key set) if present; else the dump block.
python3 - "$SRC" "$TMP/block.py" <<'PY'
import sys
t = open(sys.argv[1]).read()
a = t.index("_SECRET_KEY_NAMES = frozenset(")
end = t.index("PYEOF", a)
b = t.rindex("print(json.dumps(", a, end)
b = t.index("\n", b) + 1
open(sys.argv[2], "w").write("import copy, json\n" + t[a:b])
PY
if [[ ! -s "$TMP/block.py" ]] || ! grep -q "_redact_for_dump" "$TMP/block.py" 2>/dev/null; then
  echo "  FAIL: no _redact_for_dump helper in shipped script (B10 not fixed)"
  echo "pass=0 fail=1"; exit 1
fi

# Run the extracted block against a config carrying secrets at every depth the
# order file names: channels.telegram.botToken (root) + accounts.default.botToken,
# plus generic apiKey/token/secret/password shapes.
python3 - "$TMP/block.py" "$TMP/out.txt" <<'PY'
import json, sys
ns = {}
before = {
  "channels": {"telegram": {
    "botToken": "111111111:AAsecretBOTTOKENroot0000000000",
    "mediaMaxMb": 50,
    "accounts": {"default": {
      "botToken": "222222222:AAsecretBOTTOKENacct0000000000",
      "apiKey": "sk-secretAPIKEYvalue000000000000",
      "token": "tok-secretTOKENvalue0000000000000",
      "secret": "shh-secretSECRETvalue000000000000",
      "password": "pw-secretPASSWORDvalue0000000000",
      "nested": {"deep": {"botToken": "333333333:AAsecretBOTTOKENdeep000000000"}},
      "list": [{"apiKey": "sk-listSecretAPIKEY0000000000000"}]
    }}
  }},
  "tools": {"exec": {"security": "full", "ask": "off"}},
  "agents": {"defaults": {"subagents": {"allowAgents": ["*"]}}}
}
CANONICAL = {"channels": {}, "tools": {}, "agents": {}}
ns.update({"CANONICAL": CANONICAL,
           "before_json": json.dumps(before, sort_keys=True, indent=2),
           "after_json": json.dumps(before, sort_keys=True, indent=2)})
import io, contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    exec(open(sys.argv[1]).read(), ns)
out = buf.getvalue()
open(sys.argv[2], "w").write(out)
PY

OUT="$(cat "$TMP/out.txt")"
LEAKED=0
for tok in AAsecretBOTTOKENroot AAsecretBOTTOKENacct sk-secretAPIKEY tok-secretTOKEN shh-secretSECRET pw-secretPASSWORD AAsecretBOTTOKENdeep sk-listSecretAPIKEY; do
  if printf '%s' "$OUT" | grep -qF "$tok"; then echo "  LEAKED: $tok"; LEAKED=1; fi
done
[[ $LEAKED -eq 0 ]] && pass "no secret value reaches stdout in BEFORE/AFTER dumps" || fail "secret value leaked to stdout"
printf '%s' "$OUT" | grep -q "REDACTED" && pass "redaction marker printed for secret fields" || fail "no REDACTED marker in dump"
printf '%s' "$OUT" | grep -q '"mediaMaxMb": 50' && pass "non-secret canonical fields still printed (audit value kept)" || fail "non-secret fields lost from dump"
printf '%s' "$OUT" | grep -q '"security": "full"' && pass "tools.exec still in dump" || fail "tools.exec lost from dump"
# Config file itself must stay untouched by redaction: the write path uses the
# unredacted cfg object; the helper must deep-copy, not mutate canonical dicts.
python3 - "$TMP/block.py" <<'PY'
import json, sys
ns = {"CANONICAL": {}, "before_json": "{}", "after_json": "{}"}
exec(open(sys.argv[1]).read(), ns)
src = {"botToken": "keep-me-secret-value", "ok": 1}
red = ns["_redact_for_dump"](src)
assert src["botToken"] == "keep-me-secret-value", "helper mutated its input"
assert red["botToken"] != "keep-me-secret-value", "helper did not redact"
assert red["ok"] == 1, "helper dropped non-secret key"
print("ok")
PY
[[ $? -eq 0 ]] && pass "helper deep-copies (disk config value preserved)" || fail "helper mutates input or fails to redact"

echo "pass=$PASS fail=$FAIL"; [[ $FAIL -eq 0 ]]
