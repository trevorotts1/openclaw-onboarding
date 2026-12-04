#!/usr/bin/env bash
# test-how-to-use-writer-check-agree.sh - the guide writer and --check must agree.
#
# FX-04 / row R-04: writing a guide used to turn --check red because the writer
# inserted the department line and the checker did not. This runs against a
# throwaway copy of 23-ai-workforce-blueprint so no committed guide is touched.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
S23="$(dirname "$HERE")"
GUIDE_REL="templates/role-library/marketing/how-to-use-this-department.md"
PASS=0; FAIL=0
ok(){ printf '  ok - %s\n' "$1"; PASS=$((PASS+1)); }
bad(){ printf '  X FAIL - %s\n' "$1" >&2; FAIL=$((FAIL+1)); }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp -R "$S23" "$TMP/skill"
GEN="$TMP/skill/scripts/generate_how_to_use_docs.py"
GUIDE="$TMP/skill/$GUIDE_REL"

echo "=== writer/checker agreement ==="

python3 "$GEN" --check >"$TMP/check-committed.out" 2>&1
if [ $? -eq 0 ]; then
  ok "committed guides pass --check"
else
  bad "committed guides fail --check"
  cat "$TMP/check-committed.out" >&2
fi

python3 "$GEN" marketing >"$TMP/write.out" 2>&1
if [ $? -eq 0 ]; then
  ok "writer wrote the marketing guide"
else
  bad "writer failed"
  cat "$TMP/write.out" >&2
fi

line3="$(sed -n '3p' "$GUIDE")"
if [ "$line3" = "Part of the Marketing & Growth department" ]; then
  ok "guide line 3 names the department"
else
  bad "guide line 3 is '$line3'"
fi

python3 "$GEN" --check >"$TMP/check-written.out" 2>&1
if [ $? -eq 0 ]; then
  ok "--check accepts the guide the writer just wrote"
else
  bad "writer/checker disagree after a write"
  cat "$TMP/check-written.out" >&2
fi

printf '\ntampered line\n' >> "$GUIDE"
python3 "$GEN" --check >"$TMP/check-tampered.out" 2>&1
if [ $? -eq 1 ]; then
  ok "--check rejects a tampered guide (exit 1)"
else
  bad "--check did not reject a tampered guide"
  cat "$TMP/check-tampered.out" >&2
fi

echo "=== Result: $PASS passed | $FAIL failed ==="
[ "$FAIL" -eq 0 ]
