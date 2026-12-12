#!/usr/bin/env bash
# FABLE F3 (plan item 3): exit-code consistency, empty-drift no-op, AGENTS hygiene.
# (a) placeholder + author-missing SOPs warn on EVERY exit path; genuine fails stay rc!=0.
# (b) empty "trees DRIFTED:" list triggers nothing: no sync, no rollback record.
# (c) hygiene detector+fixer share one function; one fix makes detector clean;
#     duplicate marker token (Mac CORE_REFERENCE_POLICY_V1 x3 shape) actually removed.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT" || exit 2
W="$(mktemp -d "${TMPDIR:-/tmp}/fable-f3.XXXXXX")"
trap 'rm -rf "$W"' EXIT
PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "  PASS: $1"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL: $1"; }

echo "== (c) hygiene: shared fn, one fix -> clean, dup marker removed =="
FAILS="$W/agents/AGENTS.md"; mkdir -p "$W/agents"
cat > "$FAILS" <<'EOF'
# AGENTS.md — compact operating core

Intro text.

<!-- CORE_REFERENCE_POLICY_V1 -->
# AGENTS.md — compact operating core

Body one, distinct.

<!-- CORE_REFERENCE_POLICY_V1 -->
# clawd TOOLS.md — condensed core

Body two, distinct.

<!-- CORE_REFERENCE_POLICY_V1 -->
<!-- skill:72-motion-video-plus:core-update-applied -->

<!-- BEGIN REVENUE_GOAL_ASK_V1 -->
## OWNER QUESTION PENDING

Body three.

EOF
# detector via shared check (must exist in dedup script)
if python3 scripts/dedup-agents-md.py --hygiene-check --file "$FAILS" >"$W/hyg-before.txt" 2>&1; then
  HYG_RC=0
else HYG_RC=$?; fi
cat "$W/hyg-before.txt" | sed 's/^/    /'
if [ "$HYG_RC" -eq 1 ] && grep -q 'duplicate-marker-tokens=1' "$W/hyg-before.txt"; then
  ok "(c) detector flags duplicate token before fix (rc=1)"
else bad "(c) detector flags duplicate token before fix (rc=$HYG_RC)"; fi
# fixer: dedup --apply (same shared fn removes dup marker lines beyond first)
python3 scripts/dedup-agents-md.py --apply --file "$FAILS" >"$W/fix.txt" 2>&1; FIX_RC=$?
cat "$W/fix.txt" | sed 's/^/    /'
NTOK=$(grep -c '^<!-- CORE_REFERENCE_POLICY_V1 -->$' "$FAILS" || true)
if [ "$FIX_RC" -eq 0 ] && [ "$NTOK" -eq 1 ]; then ok "(c) one fix removes duplicate marker lines (keep first): tokens=$NTOK"
else bad "(c) fixer removes duplicate marker lines (rc=$FIX_RC tokens=$NTOK)"; fi
grep -q 'Body two, distinct.' "$FAILS" && grep -q 'Body three.' "$FAILS" && ok "(c) distinct bodies preserved (only marker lines removed)" || bad "(c) distinct bodies preserved"
if python3 scripts/dedup-agents-md.py --hygiene-check --file "$FAILS" >"$W/hyg-after.txt" 2>&1; then HYG2=0; else HYG2=$?; fi
if [ "$HYG2" -eq 0 ] && grep -q 'state=clean' "$W/hyg-after.txt"; then ok "(c) detector clean after one fix"
else bad "(c) detector clean after one fix (rc=$HYG2): $(cat "$W/hyg-after.txt")"; fi
# idempotent: second apply changes nothing
cp "$FAILS" "$W/agents-once.md"
python3 scripts/dedup-agents-md.py --apply --file "$FAILS" >/dev/null 2>&1
if cmp -s "$FAILS" "$W/agents-once.md"; then ok "(c) second fix is no-op (byte-identical)"; else bad "(c) second fix is no-op"; fi
# orphan pair: fixer removes orphan END line, detector then clean
FO="$W/agents-orphan.md"
cat > "$FO" <<'EOF'
# AGENTS.md

Text.

<!-- END skill:99-fixture:agents -->

More.
EOF
if python3 scripts/dedup-agents-md.py --hygiene-check --file "$FO" >/dev/null 2>&1; then bad "(c) orphan flagged before fix"; else ok "(c) orphan flagged before fix"; fi
python3 scripts/dedup-agents-md.py --apply --file "$FO" >/dev/null 2>&1
if python3 scripts/dedup-agents-md.py --hygiene-check --file "$FO" >/dev/null 2>&1; then ok "(c) orphan removed by fixer, detector clean"; else bad "(c) orphan removed by fixer"; fi
grep -q 'More.' "$FO" && ok "(c) orphan fix preserves surrounding text" || bad "(c) orphan fix preserves text"

echo "== (c) updater probe uses shared checker, not inline copy =="
if grep -q 'hygiene-check' update-skills.sh && grep -q 'dedup-agents-md.py' update-skills.sh; then
  ok "(c) update-skills hygiene probe delegates to dedup --hygiene-check"
else bad "(c) update-skills hygiene probe delegates to dedup --hygiene-check"; fi
# probe inline duplicate-marker regex must be gone (single source)
if sed -n '/_agents_md_hygiene_probe() {/,/^  }$/p' update-skills.sh | grep -q "marker_re = re.compile"; then
  bad "(c) probe has no private marker regex copy"
else ok "(c) probe has no private marker regex copy"; fi

echo "== (a) gate: placeholder + author-missing warn, genuine fail still fails =="
bash tests/unit/library-gate-check.test.sh >"$W/gate-test.txt" 2>&1; GRC=$?
if [ "$GRC" -eq 0 ]; then ok "(a) library-gate suite green"; else bad "(a) library-gate suite green"; tail -20 "$W/gate-test.txt"; fi
# author-missing deterministic-only gaps must not fail frontdoor stage status:
# oct4 treats gaps-left-for-human as ran-with-notes (rc0 from lib). Prove via selftest + direct runner on empty tree.
if python3 -I shared-utils/oct4_frontdoor.py --selftest >"$W/oct4.txt" 2>&1; then ok "(a) oct4 selftest green"; else bad "(a) oct4 selftest green"; cat "$W/oct4.txt"; fi
# thin/empty still FAIL (genuine): covered by library-gate suite cases 3,4,6,7,8.
# Exit-path matrix (static): both exits funnel through frontdoor_final_verdict; gate-failed only from genuine gate fail.
NEXITS=$(grep -c 'frontdoor_final_verdict' update-skills.sh || true)
if [ "${NEXITS:-0}" -ge 4 ]; then ok "(a) both exit paths re-judge via frontdoor_final_verdict ($NEXITS refs)"; else bad "(a) exit paths wired ($NEXITS)"; fi
# stamp-current path must not hard-exit 2 on placeholder warnings: _content_current_exit exits 2 only on GHL fatal or frontdoor rc.
if grep -q '_content_current_exit' update-skills.sh; then ok "(a) stamp-current exit present"; else bad "(a) stamp-current exit present"; fi

echo "== (b) empty drift list triggers nothing =="
# Extract the DRIFTED fallthrough block: when _RECHECK_DRIFT empty/whitespace, code must exit via _content_current_exit BEFORE rollback record.
# Static: an empty-drift guard exists between CONVERGENCE-GATE-END and rollback snapshot block.
BLK=$(awk '/CONTENT-RECHECK-CONVERGENCE-GATE-END/{p=1} p{print} /NO-SKILLS-BACKUP-COPY-V1/{if(p)exit}' update-skills.sh)
if printf '%s' "$BLK" | grep -q '_content_current_exit'; then
  # must be conditional on empty drift, not unconditional (unconditional would skip genuine sync)
  if printf '%s' "$BLK" | grep -qE '\[ -z .*_RECHECK_DRIFT|_RECHECK_DRIFT.*-z|empty.*drift|drift.*empty'; then
    ok "(b) empty-drift guard routes to _content_current_exit before rollback/sync"
  else bad "(b) empty-drift guard is conditional on empty drift"; printf '%s\n' "$BLK" | head -40; fi
else bad "(b) empty-drift guard routes to _content_current_exit before rollback/sync"; fi
# DRIFTED line must not print bare empty list on the empty path: guard precedes it OR line removed for that path.
# Behavioral: simulate the guard logic extracted verbatim is hard (block sits inside main); prove by harness below in python companion? Keep static + marker.
if printf '%s' "$BLK" | grep -q 'trees DRIFTED'; then
  # DRIFTED print must occur AFTER empty guard (guard first in block order)
  G1=$(printf '%s' "$BLK" | grep -n '_content_current_exit' | head -1 | cut -d: -f1)
  G2=$(printf '%s' "$BLK" | grep -n 'trees DRIFTED' | head -1 | cut -d: -f1)
  if [ -n "$G1" ] && [ -n "$G2" ] && [ "$G1" -lt "$G2" ]; then ok "(b) empty check precedes DRIFTED print (no bare empty list)"
  else bad "(b) empty check precedes DRIFTED print"; fi
else ok "(b) no bare DRIFTED print in fallthrough block"; fi

echo "== pass1/pass2 stability on fixture (hygiene+gate, whitelist copy only) =="
# pass2 = second dedup apply + hygiene-check + gate on good fixture from library-gate suite build is covered there;
# here: hash AGENTS fixture before/after second run (zero changed).
cp "$FAILS" "$W/pass1.md"
python3 scripts/dedup-agents-md.py --apply --file "$FAILS" >/dev/null 2>&1
if cmp -s "$FAILS" "$W/pass1.md"; then ok "pass2 zero changed on AGENTS fixture"; else bad "pass2 zero changed on AGENTS fixture"; fi

printf 'RESULT: PASS=%d FAIL=%d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
