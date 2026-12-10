#!/usr/bin/env bash
# tests/unit/dec9-n6-retired-shared-utils-really-quarantine.test.sh
#
# ORDER N6 (Trevor, Dec 9): "The removed pick-up helper is gone from boxes."
# Audit finding: `shared-utils/rescue-supervise.py` still on the Mac; the
# update only printed "would quarantine".
#
# This test pins the fix at BOTH ends, hermetically (repository bytes only):
#   A. the retired allowlist names rescue-supervise.py with every sha it carried
#   B. the reconciler is ALLOWLIST-driven: a box-authored file never moves, an
#      unmodified retired file is renamed aside on --apply, a modified retired
#      file is left and reported
#   C. the updater CALLS the reconciler with --apply and a ledger (no more
#      report-only default that leaves the helper on the box)
#   D. the generator reproduces the committed ledger (no drift)
#
# Fails on main: (1) there is no ledger file, so A and D fail; (2) main's
# reconciler moves a box-authored file (no ledger concept), so B fails;
# (3) main's call site has no --apply and no --ledger, so C fails.
set -uo pipefail
REPO="${REPO:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$REPO" || { echo "FATAL: cannot cd to $REPO"; exit 2; }

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $*"; }

LEDGER="shared-utils/_retired-shared-utils.json"
TOOL="shared-utils/reconcile-orphan-shared-utils.py"
GEN="shared-utils/gen-retired-shared-utils-ledger.py"
PY="${PYTHON:-python3}"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/dec9-n6.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

echo "--- A. the allowlist names the removed pick-up helper"
if [ -f "$LEDGER" ]; then
  ok "ledger exists: $LEDGER"
  "$PY" - "$LEDGER" <<'PY' && PASS=$((PASS+1)) || FAIL=$((FAIL+1))
import json,sys
d=json.load(open(sys.argv[1]))
assert d.get("schema")=="openclaw/retired-shared-utils@1", d.get("schema")
shas=d.get("retired",{}).get("rescue-supervise.py")
assert shas, "rescue-supervise.py not in the retired allowlist"
assert all(len(s)==64 for s in shas), shas
print("  ok ledger retires rescue-supervise.py with %d sha(s)" % len(shas))
PY
else
  bad "no ledger: $LEDGER (nothing can be proven retired)"
fi

echo "--- B. the reconciler is allowlist-driven"
if [ -f "$TOOL" ]; then
  mkdir -p "$TMP/src" "$TMP/dest"
  echo "def helper(): return 1" > "$TMP/src/helper.py"
  echo "def helper(): return 1" > "$TMP/dest/helper.py"
  echo "# retired shipped content" > "$TMP/dest/retired_helper.py"
  echo "# the box wrote this" > "$TMP/dest/local_notes.py"
  RSH=$("$PY" -c "import hashlib;print(hashlib.sha256(open('$TMP/dest/retired_helper.py','rb').read()).hexdigest())")
  printf '{"schema":"openclaw/retired-shared-utils@1","retired":{"retired_helper.py":["%s"]}}' "$RSH" > "$TMP/ledger.json"

  "$PY" "$TOOL" --src "$TMP/src" --dest "$TMP/dest" --ledger "$TMP/ledger.json" \
    --quarantine-root "$TMP/q" --apply > "$TMP/out" 2> "$TMP/err"
  rc=$?
  [ "$rc" -eq 0 ] && ok "apply rc 0" || bad "apply rc $rc: $(cat "$TMP/err")"
  [ ! -e "$TMP/dest/retired_helper.py" ] && ok "unmodified retired file renamed aside" \
    || bad "unmodified retired file still present"
  [ -e "$TMP/dest/local_notes.py" ] && ok "box-authored file never moved" \
    || bad "box-authored file was moved (BLACKLIST rule)"
  [ -e "$TMP/q/.orphan-shared-utils-quarantine" ] && ok "quarantine batch written (restorable)" \
    || bad "no quarantine batch"

  echo "# the box edited this" > "$TMP/dest/retired_helper.py"
  "$PY" "$TOOL" --src "$TMP/src" --dest "$TMP/dest" --ledger "$TMP/ledger.json" \
    --quarantine-root "$TMP/q2" --apply > "$TMP/out2" 2> "$TMP/err2"
  rc=$?
  [ "$rc" -eq 4 ] && ok "modified retired file rc 4" || bad "modified retired file rc $rc"
  grep -q CONFLICT "$TMP/err2" && ok "modified retired file reported CONFLICT" \
    || bad "modified retired file not reported"
  [ -e "$TMP/dest/retired_helper.py" ] && ok "modified retired file left in place" \
    || bad "modified retired file was moved"
else
  bad "no reconciler: $TOOL"
fi

echo "--- C. the updater really quarantines (not report-only)"
if grep -q 'reconcile-orphan-shared-utils.py' update-skills.sh; then
  ok "update-skills.sh calls the reconciler"
  blk="$(grep -A10 -F 'reconcile-orphan-shared-utils.py"' update-skills.sh | head -24)"
  echo "$blk" | grep -q -- '--apply' && ok "the call passes --apply" \
    || bad "the call does not pass --apply (still report-only)"
  echo "$blk" | grep -q -- '--ledger' && ok "the call passes the retired ledger" \
    || bad "the call passes no --ledger"
else
  bad "update-skills.sh does not call the reconciler"
fi

echo "--- D. the generator reproduces the committed ledger"
if [ -f "$GEN" ] && [ -f "$LEDGER" ]; then
  "$PY" "$GEN" --out "$TMP/regen.json" >/dev/null 2>&1
  "$PY" - "$LEDGER" "$TMP/regen.json" <<'PY' && PASS=$((PASS+1)) || FAIL=$((FAIL+1))
import json,sys
a=json.load(open(sys.argv[1]))["retired"]; b=json.load(open(sys.argv[2]))["retired"]
assert a==b, "ledger drifted from canonical history; regenerate"
print("  ok committed ledger matches canonical history")
PY
else
  bad "generator or ledger missing (GEN=$GEN LEDGER=$LEDGER)"
fi

echo
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
