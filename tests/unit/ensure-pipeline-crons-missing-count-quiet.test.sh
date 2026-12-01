#!/usr/bin/env bash
# A missing .closeout-resume-runs.count must not leak "No such file or directory" into the log
# (redirections apply before 2>/dev/null, so the read must be guarded by a -f test).
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
F="$REPO_ROOT/scripts/ensure-pipeline-crons.sh"
PASS=0; FAIL=0
ok(){ echo "  PASS: $1"; PASS=$((PASS+1)); }
no(){ echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
echo "=== ensure-pipeline-crons-missing-count-quiet.test.sh ==="
if grep -q '\[\[ -f "\$_rc_file" \]\] && _rc=\$(tr' "$F"; then ok "count read is guarded by -f"; else no "count read not guarded"; fi
if grep -qE '^\s*_rc=\$\(tr -d .\[:space:\]. < "\$_rc_file"' "$F"; then no "unguarded read still present"; else ok "no unguarded read"; fi
# Behavior of the guarded form with a missing file, under set -e style strictness
out=$(bash -c '_rc_file=/nonexistent/x.count; _rc=""; [[ -f "$_rc_file" ]] && _rc=$(tr -d "[:space:]" < "$_rc_file" 2>/dev/null || true); echo "rc=[$_rc]"' 2>&1)
[[ "$out" == "rc=[]" ]] && ok "missing file: empty value, no stderr" || no "missing file output: $out"
d=$(mktemp -d); printf '7\n' > "$d/c"
out=$(bash -c '_rc_file="$1"; _rc=""; [[ -f "$_rc_file" ]] && _rc=$(tr -d "[:space:]" < "$_rc_file" 2>/dev/null || true); echo "rc=[$_rc]"' _ "$d/c" 2>&1); rm -rf "$d"
[[ "$out" == "rc=[7]" ]] && ok "present file read" || no "present file output: $out"
bash -n "$F" && ok "syntax ok" || no "syntax"
echo "Results: $PASS passed, $FAIL failed"; [[ $FAIL -eq 0 ]]
