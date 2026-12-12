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

echo "== round1 QC regressions: mixed dup+hygiene one-pass, fence-aware, identity-archive gate, empty-drift triggers =="
# (3) mixed file: exact-dup block AND duplicate marker line. One --apply must
# collapse the block AND clean hygiene in the same pass (was: hygiene skipped
# when blocks_removed>0, detector still dirty after one fix).
FM="$W/agents-mixed.md"
cat > "$FM" <<'EOF'
# AGENTS.md

Intro.

<!-- CORE_REFERENCE_POLICY_V1 -->
# Dup Head

Same body.

<!-- CORE_REFERENCE_POLICY_V1 -->
# Dup Head

Same body.

<!-- CORE_REFERENCE_POLICY_V1 -->
# Second Head

Distinct two.
EOF
python3 scripts/dedup-agents-md.py --apply --file "$FM" >"$W/fix-mixed.txt" 2>&1; MRC=$?
if [ "$MRC" -eq 0 ] && python3 scripts/dedup-agents-md.py --hygiene-check --file "$FM" >/dev/null 2>&1; then
  ok "(3) mixed exact-dup+hygiene: one apply leaves detector clean"
else bad "(3) mixed exact-dup+hygiene: one apply leaves detector clean (rc=$MRC): $(cat "$W/fix-mixed.txt")"; fi
NDUPHEAD=$(grep -c '^# Dup Head$' "$FM" || true)
[ "$NDUPHEAD" -eq 1 ] && ok "(3) mixed: exact-dup block collapsed to one copy" || bad "(3) mixed: exact-dup block collapsed (found $NDUPHEAD)"
grep -q 'Distinct two.' "$FM" && ok "(3) mixed: distinct body preserved" || bad "(3) mixed: distinct body preserved"
# balance-refusal still owns the refused collapse even with hygiene now in-pass:
# the F_D shape from dedup suite (only BEGIN on the copy the marked-copy rule
# removes) must still refuse and write nothing.
FR="$W/agents-refuse.md"
cat > "$FR" <<'EOF'
# AGENTS.md

<!-- BEGIN skill:99-fixture:agents -->
## Foo

Shared body text.
<!-- END skill:99-fixture:agents -->

## Foo

Shared body text.
<!-- END skill:99-fixture:agents -->

<!-- SOME_OTHER_MARKER_V1 -->
## Foo

Shared body text.
<!-- END skill:99-fixture:agents -->

EOF
cp "$FR" "$W/agents-refuse-before.md"
python3 scripts/dedup-agents-md.py --apply --file "$FR" >"$W/fix-refuse.txt" 2>&1; RRC=$?
if [ "$RRC" -eq 3 ] && cmp -s "$FR" "$W/agents-refuse-before.md"; then
  ok "(3) balance-refusal preserved: worsening collapse refused, file untouched (rc=$RRC)"
else bad "(3) balance-refusal preserved (rc=$RRC)"; cat "$W/fix-refuse.txt"; fi
# minor: hygiene is fence-aware. Marker examples inside a fenced block are
# payload text: detector clean, fixer leaves them byte-identical.
FF="$W/agents-fence.md"
cat > "$FF" <<'EOF'
# A

```
<!-- CORE_REFERENCE_POLICY_V1 -->
example in fence
<!-- CORE_REFERENCE_POLICY_V1 -->
```

<!-- CORE_REFERENCE_POLICY_V1 -->
# B

Body.
EOF
if python3 scripts/dedup-agents-md.py --hygiene-check --file "$FF" >/dev/null 2>&1; then
  ok "(3m) fence-aware detector: fenced marker examples not counted"
else bad "(3m) fence-aware detector: fenced marker examples not counted"; fi
cp "$FF" "$W/agents-fence-before.md"
python3 scripts/dedup-agents-md.py --apply --file "$FF" >/dev/null 2>&1
if cmp -s "$FF" "$W/agents-fence-before.md"; then ok "(3m) fence-aware fixer: fenced lines untouched, no write"
else bad "(3m) fence-aware fixer: fenced lines untouched"; diff "$W/agents-fence-before.md" "$FF" | head -20; fi
# (2) identity-archive: excluded from BOTH gate _is_role_dir (NONROLE) and gt-check.
# Synthetic archive with IDENTITY.md only (no how-to.md): both must PASS.
BOX="$W/box"; mkdir -p "$BOX/departments/general-task/00-director-of-general-task" \
  "$BOX/departments/general-task/01-specialist" "$BOX/departments/general-task/identity-archive" \
  "$BOX/departments/sales/00-director-of-sales" "$BOX/departments/sales/01-specialist"
python3 - "$BOX" <<'PYEOF'
import sys, pathlib
b = pathlib.Path(sys.argv[1])
body = "# Role playbook\n" + "Real authored guidance for this role, step by step.\n" * 90
for d in ("general-task", "sales"):
    for r in (f"00-director-of-{d}", "01-specialist"):
        (b / "departments" / d / r / "how-to.md").write_text(body)
    (b / "departments" / d / "USER.md").write_text("dept profile\n")
(b / "USER.md").write_text("owner profile\n")
(b / "company-config.json").write_text('{"yearlyRevenueGoal":1000000}')
(b / "departments/general-task/identity-archive/IDENTITY.md").write_text("# archived identity\n")
PYEOF
bash scripts/health/general-task-check.sh --workspace "$BOX" --departments-dir "$BOX/departments" >"$W/gt-out.txt" 2>&1; GTRC=$?
if [ "$GTRC" -eq 0 ]; then ok "(2) general-task-check passes IDENTITY-only identity-archive"
else bad "(2) general-task-check passes IDENTITY-only identity-archive (rc=$GTRC)"; cat "$W/gt-out.txt"; fi
bash scripts/health/library-gate-check.sh --workspace "$BOX" --departments-dir "$BOX/departments" --company-config "$BOX/company-config.json" >"$W/gate-out.txt" 2>&1; LGRC=$?
if [ "$LGRC" -eq 0 ] && grep -q 'RESULT: PASS' "$W/gate-out.txt"; then
  ok "(2) library-gate passes IDENTITY-only identity-archive (no missing how-to)"
else bad "(2) library-gate passes IDENTITY-only identity-archive (rc=$LGRC)"; cat "$W/gate-out.txt"; fi
# control: a REAL role with IDENTITY.md only still fails the gate (missing how-to)
BOX2="$W/box2"; cp -R "$BOX" "$BOX2"; mkdir -p "$BOX2/departments/sales/02-real-role"
printf '# real role identity\n' > "$BOX2/departments/sales/02-real-role/IDENTITY.md"
bash scripts/health/library-gate-check.sh --workspace "$BOX2" --departments-dir "$BOX2/departments" --company-config "$BOX2/company-config.json" >"$W/gate-out2.txt" 2>&1; LG2RC=$?
if [ "$LG2RC" -eq 1 ] && grep -q '02-real-role/how-to.md (missing how-to.md)' "$W/gate-out2.txt"; then
  ok "(2) control: real IDENTITY-only role still fails gate (missing how-to)"
else bad "(2) control: real IDENTITY-only role still fails gate (rc=$LG2RC)"; cat "$W/gate-out2.txt"; fi
# (1) empty-drift guard: reachable states simulated, not grep order. Extract the
# guard line verbatim from update-skills.sh and eval it under each state:
# triggers-outstanding + empty drift must NOT exit (falls through to full pass);
# triggers-clean + empty drift exits; non-empty drift never exits.
GUARD=$(grep -F '_CONVERGENCE_TRIGGERS' update-skills.sh | grep '_RECHECK_DRIFT' | head -1)
simulate() { # simulate <drift> <triggers> -> prints EXIT or FALLTHROUGH
  # GUARD is the `if ...; then` line verbatim; give it a body so eval parses.
  _RECHECK_DRIFT="$1"; _CONVERGENCE_TRIGGERS="$2"
  if eval "$GUARD _sim_exited=1; fi" >/dev/null 2>&1 && [ "${_sim_exited:-}" = "1" ]; then echo EXIT; else echo FALLTHROUGH; fi
}
S_OUT=$(simulate "" "Command Center currency")
S_CLEAN=$(simulate "" "")
S_DRIFT=$(simulate " sales" "")
S_BOTH=$(simulate " sales" "Command Center currency")
if [ "$S_OUT" = "FALLTHROUGH" ]; then ok "(1) empty drift + outstanding triggers falls through to full pass"
else bad "(1) empty drift + outstanding triggers falls through (got $S_OUT, guard: $GUARD)"; fi
if [ "$S_CLEAN" = "EXIT" ]; then ok "(1) empty drift + triggers-clean exits via _content_current_exit"
else bad "(1) empty drift + triggers-clean exits (got $S_CLEAN)"; fi
if [ "$S_DRIFT" = "FALLTHROUGH" ] && [ "$S_BOTH" = "FALLTHROUGH" ]; then ok "(1) non-empty drift falls through regardless of triggers"
else bad "(1) non-empty drift falls through (drift=$S_DRIFT both=$S_BOTH)"; fi

echo "== pass1/pass2 stability on fixture (hygiene+gate, whitelist copy only) =="
# pass2 = second dedup apply + hygiene-check + gate on good fixture from library-gate suite build is covered there;
# here: hash AGENTS fixture before/after second run (zero changed).
cp "$FAILS" "$W/pass1.md"
python3 scripts/dedup-agents-md.py --apply --file "$FAILS" >/dev/null 2>&1
if cmp -s "$FAILS" "$W/pass1.md"; then ok "pass2 zero changed on AGENTS fixture"; else bad "pass2 zero changed on AGENTS fixture"; fi

# (round2) dry-run must not camouflage a refused mixed collapse: the old
# mixed dry-run branch returned rc0 before the balance guard, so preview
# said "block collapse + hygiene fix" while --apply refused rc3 untouched.
# Guard now adjudicates before any block dry-run return.
FC="$W/agents-camo.md"
cat > "$FC" <<'EOF'
# AGENTS.md

<!-- BEGIN skill:99-fixture:agents -->
## Foo

Shared body text.
<!-- END skill:99-fixture:agents -->

## Foo

Shared body text.
<!-- END skill:99-fixture:agents -->

<!-- SOME_OTHER_MARKER_V1 -->
## Foo

Shared body text.
<!-- END skill:99-fixture:agents -->

<!-- SOME_OTHER_MARKER_V1 -->
## Bar

Distinct tail.
EOF
cp "$FC" "$W/agents-camo-before.md"
python3 scripts/dedup-agents-md.py --file "$FC" >"$W/camo-dry.txt" 2>&1; CDRC=$?
if [ "$CDRC" -eq 3 ] && grep -q 'REFUSED' "$W/camo-dry.txt" && cmp -s "$FC" "$W/agents-camo-before.md"; then
  ok "(round2) camouflage dry-run refuses rc3, file untouched (preview matches apply)"
else bad "(round2) camouflage dry-run refuses rc3 (rc=$CDRC)"; cat "$W/camo-dry.txt"; fi
python3 scripts/dedup-agents-md.py --apply --file "$FC" >"$W/camo-apply.txt" 2>&1; CARC=$?
if [ "$CARC" -eq 3 ] && cmp -s "$FC" "$W/agents-camo-before.md"; then
  ok "(round2) camouflage apply still refuses rc3, file untouched (unchanged)"
else bad "(round2) camouflage apply still refuses rc3 (rc=$CARC)"; cat "$W/camo-apply.txt"; fi
# clean mixed dry-run still passes preview (guard pass -> rc0, labelled)
FCL="$W/agents-clean-mixed.md"; cp "$FM" "$W/agents-clean-mixed-src.md" 2>/dev/null || true
cat > "$FCL" <<'EOF'
# AGENTS.md

Intro.

<!-- CORE_REFERENCE_POLICY_V1 -->
# Dup Head

Same body.

<!-- CORE_REFERENCE_POLICY_V1 -->
# Dup Head

Same body.

<!-- CORE_REFERENCE_POLICY_V1 -->
# Second Head

Distinct two.
EOF
cp "$FCL" "$W/agents-clean-before.md"
python3 scripts/dedup-agents-md.py --file "$FCL" >"$W/clean-dry.txt" 2>&1; CLRC=$?
if [ "$CLRC" -eq 0 ] && grep -q 'DRY-RUN (block collapse + hygiene fix in one pass' "$W/clean-dry.txt" && cmp -s "$FCL" "$W/agents-clean-before.md"; then
  ok "(round2) clean mixed dry-run passes rc0 with honest label, no write"
else bad "(round2) clean mixed dry-run passes rc0 (rc=$CLRC)"; cat "$W/clean-dry.txt"; fi

printf 'RESULT: PASS=%d FAIL=%d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
