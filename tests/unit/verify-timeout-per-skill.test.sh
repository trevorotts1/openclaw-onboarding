#!/usr/bin/env bash
# tests/unit/verify-timeout-per-skill.test.sh
#
# Roll verify timeout mismatch (ROLL-REHEARSAL addendum E): update-skills.sh
# bounded every post-copy verify.sh with ONE flat 180 s deadline while
# install.sh allowed 71 -> 900 s and 83 -> 1800 s (plus 49 -> 600 s, measured
# 297 s outside sandbox), default 120 s, with OPENCLAW_VERIFY_TIMEOUT_<skill>
# as the top override. The updater must apply the same table and precedence,
# and both files' tables must stay identical.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO_ROOT/update-skills.sh"
INST="$REPO_ROOT/install.sh"
PASS=0; FAIL=0
ok()  { PASS=$((PASS + 1)); echo "  PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/verify-timeout.XXXXXX")" || exit 2
trap 'rm -rf "$TMP"' EXIT

BLK="$TMP/bounded.sh"
awk '/^#=== BEGIN BOUNDED-CHILD-V1 ===$/,/^#=== END BOUNDED-CHILD-V1 ===$/' "$SRC" > "$BLK"
if [ ! -s "$BLK" ] || ! bash -n "$BLK"; then
  echo "FAIL: could not extract/parse the BOUNDED-CHILD-V1 block from $SRC"; exit 1
fi

# Run the updater's real selector in a clean env: sel <skill-name> [VAR=VAL ...]
sel() {
  local name="$1"; shift
  (
    unset OPENCLAW_VERIFY_TIMEOUT_SECONDS OPENCLAW_VERIFY_TIMEOUT_49 OPENCLAW_VERIFY_TIMEOUT_55 \
          OPENCLAW_VERIFY_TIMEOUT_71 OPENCLAW_VERIFY_TIMEOUT_83
    for kv in "$@"; do export "$kv"; done
    # shellcheck source=/dev/null
    . "$BLK"
    if command -v oc_verify_timeout_seconds >/dev/null 2>&1; then
      oc_verify_timeout_seconds "$name"
    else
      printf 'NO_SELECTOR'
    fi
  ) 2>/dev/null
}

expect() { # expect <label> <want-seconds> <skill-name> [VAR=VAL ...]
  local label="$1" want="$2" name="$3" got; shift 3
  got="$(sel "$name" "$@")"
  if [ "$got" = "$want" ]; then ok "$label ($name => ${got}s)"; else bad "$label: $name => '${got}', want '${want}'"; fi
}

echo "== update-skills.sh per-skill table + default =="
expect "skill 49 allowance is 600s" 600 "49-signature-funnel"
expect "skill 71 allowance is 900s" 900 "71-blackceo-signature-page"
expect "skill 83 allowance is 1800s" 1800 "83-black-friday-launcher"
expect "unlisted skill gets install.sh default 120s" 120 "55-product-bio"
expect "flat OPENCLAW_VERIFY_TIMEOUT_SECONDS is the default for unlisted skills" 300 "55-product-bio" OPENCLAW_VERIFY_TIMEOUT_SECONDS=300
expect "table beats the flat default" 900 "71-blackceo-signature-page" OPENCLAW_VERIFY_TIMEOUT_SECONDS=300
expect "non-digit flat default falls back to 120s" 120 "55-product-bio" OPENCLAW_VERIFY_TIMEOUT_SECONDS=abc
expect "flat default 0 falls back to 120s" 120 "55-product-bio" OPENCLAW_VERIFY_TIMEOUT_SECONDS=0

echo "== OPENCLAW_VERIFY_TIMEOUT_<skill> is the top override =="
expect "OPENCLAW_VERIFY_TIMEOUT_49 wins over table" 45 "49-signature-funnel" OPENCLAW_VERIFY_TIMEOUT_49=45
expect "OPENCLAW_VERIFY_TIMEOUT_71 wins over table" 45 "71-blackceo-signature-page" OPENCLAW_VERIFY_TIMEOUT_71=45
expect "OPENCLAW_VERIFY_TIMEOUT_83 wins over table" 45 "83-black-friday-launcher" OPENCLAW_VERIFY_TIMEOUT_83=45
expect "per-skill override wins over flat default" 45 "55-product-bio" OPENCLAW_VERIFY_TIMEOUT_SECONDS=300 OPENCLAW_VERIFY_TIMEOUT_55=45
expect "non-digit per-skill override ignored (table value stands)" 900 "71-blackceo-signature-page" OPENCLAW_VERIFY_TIMEOUT_71=abc
expect "out-of-range per-skill override clamps to 3600" 3600 "71-blackceo-signature-page" OPENCLAW_VERIFY_TIMEOUT_71=999999
expect "out-of-range flat default clamps to 3600" 3600 "55-product-bio" OPENCLAW_VERIFY_TIMEOUT_SECONDS=999999

echo "== call site and install.sh tables agree =="
has()  { awk -v pat="$1" 'index($0, pat) { f=1 } END { exit (f ? 0 : 1) }' "$2"; }
cnt()  { awk -v pat="$1" 'index($0, pat) { n++ } END { print n + 0 }' "$2"; }
want_count() { # want_count <file> <count> <literal>
  local n; n="$(cnt "$3" "$1")"
  if [ "$n" = "$2" ]; then ok "$(basename "$1") has $2 x: $3"; else bad "$(basename "$1") has $n x '$3' (want $2)"; fi
}

awk '/^oc_verify_timeout_seconds\(\)/{p=1} p{print} p&&/^}/{exit}' "$SRC" > "$TMP/sel.sh"
for arm in '49-*) secs=600 ;;' '71-*) secs=900 ;;' '83-*) secs=1800 ;;'; do
  has "$arm" "$TMP/sel.sh" && ok "update-skills.sh selector arm: $arm" || bad "update-skills.sh selector missing arm: $arm"
done
has 'OPENCLAW_VERIFY_TIMEOUT_${name%%-*}' "$TMP/sel.sh" \
  && ok "update-skills.sh selector reads OPENCLAW_VERIFY_TIMEOUT_<skill>" \
  || bad "update-skills.sh selector lacks the per-skill env override"

has '_vf_secs="$(oc_verify_timeout_seconds "$SKILL_NAME")"' "$SRC" \
  && ok "post-copy verify call site uses oc_verify_timeout_seconds" \
  || bad "post-copy verify call site does not call oc_verify_timeout_seconds"
has 'oc_bounded_run "$_vf_secs" verify' "$SRC" \
  && ok "post-copy verify still runs through the bounded runner (kill semantics)" \
  || bad "post-copy verify lost oc_bounded_run kill semantics"
if has 'OPENCLAW_VERIFY_TIMEOUT_SECONDS:-180' "$SRC"; then
  bad "flat 180 s verify deadline still present in update-skills.sh"
else
  ok "flat 180 s verify deadline is gone"
fi

# install.sh Step 5 table (runs first pass) and Step 5c table (re-verify) must match.
want_count "$INST" 1 '49-*) _vt_secs=600 ;;'
want_count "$INST" 1 '71-*) _vt_secs=900 ;;'
want_count "$INST" 1 '83-*) _vt_secs=1800 ;;'
want_count "$INST" 1 '_vt_secs=120'
want_count "$INST" 1 'OPENCLAW_VERIFY_TIMEOUT_${SKILL_NAME%%-*}'
want_count "$INST" 1 '49-*) _vt2_secs=600 ;;'
want_count "$INST" 1 '71-*) _vt2_secs=900 ;;'
want_count "$INST" 1 '83-*) _vt2_secs=1800 ;;'
want_count "$INST" 1 '_vt2_secs=120'
want_count "$INST" 1 'OPENCLAW_VERIFY_TIMEOUT_${_vs%%-*}'

echo
echo "passed=$PASS failed=$FAIL"
[ "$FAIL" -eq 0 ]
