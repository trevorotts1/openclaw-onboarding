#!/usr/bin/env bash
# test-closeout-env-quotes.sh -- I1 acceptance fixture (bash 3.2 substring).
#
# run-closeout.sh _zhc_source_env_file strips the surrounding quotes from a
# quoted value in a box env file. It used `${val:1:-1}`, a negative length that
# is bash 4.2+ only: on a Mac (bash 3.2, /bin/bash) the assignment aborts with
# "substring expression < 0" and the value is left empty/unset. The real
# function is extracted from run-closeout.sh and driven under /bin/bash (3.2 on
# macOS; a SKIP line is printed when /bin/bash is 4 or newer).
#
# EXIT: 0 all PASS (or SKIP), 1 any FAIL, 2 environment.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN="$SCRIPT_DIR/run-closeout.sh"
BASH_BIN=/bin/bash
[[ -x "$BASH_BIN" ]] || { echo "env: $BASH_BIN not found" >&2; exit 2; }
[[ -f "$RUN" ]] || { echo "env: $RUN not found" >&2; exit 2; }

PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); printf 'PASS: %s\n' "$1"; }
fail() { FAIL=$((FAIL+1)); printf 'FAIL: %s\n' "$1"; }

# The negative-length substring is a bash 4.2 feature; 3.2 is where it breaks.
ver="$("$BASH_BIN" -c 'echo "${BASH_VERSINFO[0]}"' 2>/dev/null || echo 0)"
if [[ "${ver:-0}" -ge 4 ]]; then
  echo "SKIP: /bin/bash is $("$BASH_BIN" -c 'echo "$BASH_VERSION"') (>= 4): negative-length substring is supported, nothing to prove"
  exit 0
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/closeout-env-quotes.XXXXXX")" || exit 2
trap 'rm -rf "$WORK"' EXIT

# Extract the real _zhc_source_env_file from run-closeout.sh (function to its closing brace).
awk '/^_zhc_source_env_file\(\) \{/{f=1} f{print} f&&/^\}/{exit}' "$RUN" > "$WORK/fn.sh"
grep -q '^_zhc_source_env_file() {' "$WORK/fn.sh" || { echo "env: _zhc_source_env_file not found in $RUN" >&2; exit 2; }

printf 'A="x y"\nB='\''z'\''\nC=plain\n' > "$WORK/envfile"

cat > "$WORK/drive.sh" <<'SH'
source "$1"
_zhc_source_env_file "$2"
rc=$?
printf 'rc=%s\nA=[%s]\nB=[%s]\nC=[%s]\n' "$rc" "${A-UNSET}" "${B-UNSET}" "${C-UNSET}"
SH

out="$(env -i PATH=/usr/bin:/bin "$BASH_BIN" "$WORK/drive.sh" "$WORK/fn.sh" "$WORK/envfile" 2>"$WORK/err")"
err="$(cat "$WORK/err")"
[[ -z "$err" ]] && pass "bash 3.2: no substring error on a quoted env file" || fail "bash 3.2: stderr: $err"
printf '%s\n' "$out" | grep -qx 'A=\[x y\]' && pass "bash 3.2: A=\"x y\" strips to x y" || fail "bash 3.2: A=[x y] not read back: $(printf '%s' "$out" | tr '\n' ' ')"
printf '%s\n' "$out" | grep -qx "B=\[z\]" && pass "bash 3.2: B='z' strips to z" || fail "bash 3.2: B=[z] not read back: $(printf '%s' "$out" | tr '\n' ' ')"
printf '%s\n' "$out" | grep -qx 'C=\[plain\]' && pass "bash 3.2: unquoted C=plain unchanged" || fail "bash 3.2: C=[plain] not read back: $(printf '%s' "$out" | tr '\n' ' ')"

echo
echo "PASS=$PASS FAIL=$FAIL"
[[ "$FAIL" -eq 0 ]]
