#!/usr/bin/env bash
# tests/unit/library-gate-check.test.sh
#
# Proves scripts/health/library-gate-check.sh on throwaway fixture boxes.
# A good box must PASS; then every defect, one at a time, must flip the verdict
# (the check must not be a rubber stamp). Missing revenue goal must only WARN.
# Never touches a real box: every run points --departments-dir/--workspace/
# --company-config at a temp folder.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/library-gate-check-test.XXXXXX")"
trap 'rm -rf "$T"' EXIT
# The gate finds general-task-check.sh next to itself, so run a COPY of the gate beside a
# stub sibling whose exit code the test controls (the real sibling ships in a different change).
GATE_DIR="$T/gate"; mkdir -p "$GATE_DIR"
cp "$HERE/../../scripts/health/library-gate-check.sh" "$HERE/../../scripts/health/departments_tree.py" "$GATE_DIR/"
CHECK="$GATE_DIR/library-gate-check.sh"
gt_stub() { printf '#!/usr/bin/env bash\necho "[general-task-check] stub verdict"\nexit %s\n' "$1" > "$GATE_DIR/general-task-check.sh"; }
gt_stub 0
fails=0
ok()  { echo "ok   - $1"; }
bad() { echo "FAIL - $1"; fails=$((fails + 1)); }

# a role playbook that clears the 3072-byte floor with real-looking text
body() { /usr/bin/python3 -c 'print("# Role playbook\n" + "Real authored guidance for this role, step by step.\n" * 90)'; }

build_box() {  # build_box <dir> : 2 departments, directors, roles, links, SOP, goal
  local b="$1"
  mkdir -p "$b/departments"
  echo "owner profile" > "$b/USER.md"
  for d in sales support; do
    local dd="$b/departments/$d"
    mkdir -p "$dd/00-director-of-$d" "$dd/01-specialist" "$dd/sops"
    body > "$dd/00-director-of-$d/how-to.md"
    body > "$dd/01-specialist/how-to.md"
    body > "$dd/sops/handle-request.md"
    echo "dept profile" > "$dd/USER.md"
    ln -s "$dd/USER.md" "$dd/01-specialist/USER.md"
    ln -s "$b/USER.md" "$dd/00-director-of-$d/USER.md"
  done
  echo '{"company":"Fixture Co","yearlyRevenueGoal":1000000}' > "$b/company-config.json"
}

run() {  # run <box> -> sets RC, OUT
  OUT="$(bash "$CHECK" --workspace "$1" --departments-dir "$1/departments" --company-config "$1/company-config.json" 2>&1)"
  RC=$?
}
expect() {  # expect <label> <rc> <grep-pattern>
  if [ "$RC" = "$2" ] && printf '%s' "$OUT" | /usr/bin/grep -q -E -- "$3"; then ok "$1"; else bad "$1 (rc=$RC, wanted $2 and /$3/)"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
}

# 1. control: good box passes
B="$T/good"; build_box "$B"; run "$B"
expect "good box passes with all four items PASS" 0 'RESULT: PASS \(0 warnings\)'
printf '%s' "$OUT" | /usr/bin/grep -q 'revenue-goal: PASS' || bad "good box revenue-goal should PASS"

# 2. placeholder text in a role playbook -> WARN only (canary round 3 F4:
#    any placeholder stub warns, never a blocker; thin/empty/missing below
#    still FAIL)
B="$T/ph"; build_box "$B"; printf '# Role\n\n[PENDING — FILL FROM LIBRARY]\n' > "$B/departments/sales/01-specialist/how-to.md"; run "$B"
expect "placeholder playbook warns, gate passes" 0 'placeholder-files-custom: WARN.*1 placeholder'
expect "placeholder playbook named with its reason" 0 'sales/01-specialist/how-to.md \(placeholder text\)'

# 3. thin playbook -> fail
B="$T/thin"; build_box "$B"; echo "short" > "$B/departments/sales/01-specialist/how-to.md"; run "$B"
expect "thin playbook fails" 1 'thin \(6 bytes\)'

# 4. empty playbook -> fail
B="$T/empty"; build_box "$B"; : > "$B/departments/support/01-specialist/how-to.md"; run "$B"
expect "empty playbook fails" 1 'support/01-specialist/how-to.md \(empty\)'

# 5. placeholder SOP file -> WARN only (round 3 F4, same rule as case 2)
B="$T/sop"; build_box "$B"; echo "[Step 1 - to be personalized based on research]" > "$B/departments/sales/sops/handle-request.md"; run "$B"
expect "placeholder SOP warns, gate passes" 0 'handle-request.md \(placeholder text\)'

# 6. role folder with no how-to.md -> fail
B="$T/nohowto"; build_box "$B"; rm "$B/departments/sales/01-specialist/how-to.md"; echo "id" > "$B/departments/sales/01-specialist/IDENTITY.md"; run "$B"
expect "role without how-to.md fails" 1 'missing how-to.md'

# 7. a SHIPPED department without a director -> fail. (The fixture now removes
#    the sales director, shipped, rather than support, which is unmapped and so
#    a client's own department; that case is 20 below.)
B="$T/nodir"; build_box "$B"; rm -rf "$B/departments/sales/00-director-of-sales"; run "$B"
expect "department without director fails" 1 'directors: FAIL - 1 of 2 departments have no director'

# 8. broken USER.md link -> fail
B="$T/link"; build_box "$B"; rm "$B/departments/sales/USER.md"; run "$B"
expect "broken USER.md link fails" 1 'user-md-links: FAIL - 1 of 4 USER.md links are broken'

# 9. missing revenue goal -> WARN only, still exit 0
B="$T/goal"; build_box "$B"; echo '{"company":"Fixture Co"}' > "$B/company-config.json"; run "$B"
expect "missing revenue goal only warns" 0 'RESULT: PASS \(1 warning\)'
printf '%s' "$OUT" | /usr/bin/grep -q 'revenue-goal: WARN' || bad "revenue-goal should say WARN"

# 10. no company-config at all -> WARN only
B="$T/nocfg"; build_box "$B"; rm "$B/company-config.json"; run "$B"
expect "no company-config only warns" 0 'revenue-goal: WARN - no company-config.json found'

# 11. backup snapshot dir is not a department (mirrors qc-completeness)
B="$T/bak"; build_box "$B"; mkdir -p "$B/departments/sales.bak-20260101/x"; echo "junk" > "$B/departments/sales.bak-20260101/x/how-to.md"; run "$B"
expect "backup dir is ignored" 0 'RESULT: PASS'

# 12. placeholder quoted deep inside a real playbook is doctrine, not a stub
B="$T/quote"; build_box "$B"; { body; printf 'A good playbook never leaves [PENDING - FILL FROM LIBRARY] behind.\n'; } > "$B/departments/sales/01-specialist/how-to.md"; run "$B"
expect "quoted stub phrase deep in a real playbook passes" 0 'RESULT: PASS'

# 13. "cannot tell" is never a pass
B="$T/none"; mkdir -p "$B/departments"; run "$B"
expect "no departments is undetermined (exit 5), not a pass" 5 'UNDETERMINED'

# 14. read-only: running the check changes nothing in the box
B="$T/ro"; build_box "$B"; before="$(find "$B" -type f -o -type l | sort | xargs ls -ld 2>/dev/null | cksum)"; run "$B"
after="$(find "$B" -type f -o -type l | sort | xargs ls -ld 2>/dev/null | cksum)"
[ "$before" = "$after" ] && ok "check writes nothing" || bad "check modified the box"

# 14b-14h. TEN-DEPARTMENT LAYOUT (FR5, Jane Doe roll 2026-12-06). After the
# consolidation a specialty lives in departments/<department>/<specialty>/ and the old
# departments/<specialty> is a link to it. The gate used to examine every specialty twice
# (through the link and inside the container) and to score each specialty inside a
# container as a ROLE of the container ("missing how-to.md"): 121 of Jane's 245.
build_ten_box() {  # build_ten_box <dir> : flat "sales" + container customer-success with two specialties
  local b="$1" c sp
  build_box "$b"; rm -rf "$b/departments/support"
  c="$b/departments/customer-success"
  mkdir -p "$c/00-director-of-customer-success"
  body > "$c/00-director-of-customer-success/how-to.md"
  echo "id" > "$c/00-director-of-customer-success/IDENTITY.md"
  for sp in account-management customer-support; do
    mkdir -p "$c/$sp/00-director-of-$sp" "$c/$sp/01-specialist" "$c/$sp/sops"
    body > "$c/$sp/00-director-of-$sp/how-to.md"
    body > "$c/$sp/01-specialist/how-to.md"
    body > "$c/$sp/sops/handle-request.md"
    echo "id" > "$c/$sp/IDENTITY.md"   # a specialty carries IDENTITY.md: what fooled the old walk
    ln -s "customer-success/$sp" "$b/departments/$sp"
  done
  # the stray top-level link to the container's director folder seen on the box
  ln -s "customer-success/00-director-of-customer-success" "$b/departments/00-director-of-customer-success"
}
MAP="$HERE/../../23-ai-workforce-blueprint/department-groups.json"
gt_stub 0
for mode in map none; do
  if [ "$mode" = "map" ]; then export WORKFORCE_DEPARTMENT_GROUPS="$MAP"; else export WORKFORCE_DEPARTMENT_GROUPS=none; fi
  B="$T/ten-$mode"; build_ten_box "$B"; run "$B"
  expect "[$mode] ten-department good box passes" 0 'RESULT: PASS \(0 warnings\)'
  expect "[$mode] four departments, each once (sales, container, two specialties)" 0 'departments tree: .* \(4 departments\)'
  printf '%s' "$OUT" | /usr/bin/grep -q 'missing how-to.md' && bad "[$mode] a specialty was scored as a role of its container"

  B="$T/ten-ph-$mode"; build_ten_box "$B"
  printf '# Role\n\n[PENDING — FILL FROM LIBRARY]\n' > "$B/departments/customer-success/account-management/01-specialist/how-to.md"; run "$B"
  expect "[$mode] a nested placeholder warns once (round 3 F4)" 0 'placeholder-files-custom: WARN - 1 placeholder stub'
  expect "[$mode] ... under its real path" 0 '    - customer-success/account-management/01-specialist/how-to.md \(placeholder text\)'

  B="$T/ten-sop-$mode"; build_ten_box "$B"
  echo "[Step 1 - to be personalized based on research]" > "$B/departments/customer-success/customer-support/sops/handle-request.md"; run "$B"
  expect "[$mode] a nested placeholder SOP warns once" 0 'placeholder-files-custom: WARN - 1 placeholder stub'
  expect "[$mode] ... under its real path" 0 '    - customer-success/customer-support/sops/handle-request.md \(placeholder text\)'

  B="$T/ten-nohowto-$mode"; build_ten_box "$B"
  rm "$B/departments/customer-success/customer-support/01-specialist/how-to.md"
  echo "id" > "$B/departments/customer-success/customer-support/01-specialist/IDENTITY.md"; run "$B"
  expect "[$mode] a nested role without how-to.md still fails" 1 'customer-support/01-specialist/how-to.md \(missing how-to.md\)'

  B="$T/ten-thin-dir-$mode"; build_ten_box "$B"
  echo "short" > "$B/departments/customer-success/00-director-of-customer-success/how-to.md"; run "$B"
  expect "[$mode] the container's own director playbook keeps the 3072-byte floor" 1 \
    'customer-success/00-director-of-customer-success/how-to.md \(thin \(6 bytes\)\)'

  B="$T/ten-nodir-$mode"; build_ten_box "$B"
  rm -rf "$B/departments/customer-success/00-director-of-customer-success" "$B/departments/00-director-of-customer-success"; run "$B"
  expect "[$mode] a container with no director of its own still fails directors" 1 'directors: FAIL - 1 of 4 departments have no director'

  B="$T/ten-specdir-$mode"; build_ten_box "$B"
  rm -rf "$B/departments/customer-success/account-management/00-director-of-account-management"; run "$B"
  expect "[$mode] a nested specialty with no director fails directors" 1 'customer-success/account-management'
done
unset WORKFORCE_DEPARTMENT_GROUPS

# 14i. K10/P5: legacy carry inside a container (live Mac shape:
#      ROSTER.md + dept-product-development/{how-to.md,IDENTITY.md,...}) must
#      NOT count as a department; dot carry .r1-carry likewise.
for carry_name in r1-carry .r1-carry .r1-carry-orphan r1-carry-orphan; do
  gt_stub 0; export WORKFORCE_DEPARTMENT_GROUPS="$MAP"
  B="$T/carry-$carry_name"; build_ten_box "$B"
  mkdir -p "$B/departments/customer-success/$carry_name/dept-product-development"
  body > "$B/departments/customer-success/$carry_name/dept-product-development/how-to.md"
  echo "id" > "$B/departments/customer-success/$carry_name/dept-product-development/IDENTITY.md"
  echo "roster" > "$B/departments/customer-success/$carry_name/ROSTER.md"
  ln -s "customer-success/$carry_name" "$B/departments/$carry_name"
  run "$B"
  expect "[$carry_name] carry inside container is not a department" 0 'RESULT: PASS'
  expect "[$carry_name] still four departments" 0 'departments tree: .* \(4 departments\)'
  printf '%s' "$OUT" | grep -E 'customer-success/\.?r1-carry' && bad "[$carry_name] carry counted as a department"
done
unset WORKFORCE_DEPARTMENT_GROUPS

# 14j. Z10 (ZH-010): a REAL top-level departments/r1-carry DIRECTORY is the
#      retired-memory carry store, not a department -- it must never demand a
#      director. (The dot spelling is already hidden from this gate; only the
#      visible spelling regressed.)
gt_stub 0; export WORKFORCE_DEPARTMENT_GROUPS="$MAP"
B="$T/realcarry"; build_ten_box "$B"
mkdir -p "$B/departments/r1-carry/dept-product-development"
body > "$B/departments/r1-carry/dept-product-development/how-to.md"
echo "roster" > "$B/departments/r1-carry/ROSTER.md"
run "$B"
expect "[r1-carry] a real top-level carry dir is not a department" 0 'RESULT: PASS'
printf '%s' "$OUT" | grep -E 'directors: FAIL.*r1-carry' && bad "[r1-carry] carry dir demanded a director"
unset WORKFORCE_DEPARTMENT_GROUPS

# 14k. Z10 control: the guard is exact-name only -- a client's own
#      r1-carry-projects folder is a real department and still needs a director.
gt_stub 0; export WORKFORCE_DEPARTMENT_GROUPS="$MAP"
B="$T/clientcarry"; build_ten_box "$B"
mkdir -p "$B/departments/r1-carry-projects"
echo "howto" > "$B/departments/r1-carry-projects/how-to.md"
run "$B"
printf '%s' "$OUT" | grep -q 'r1-carry-projects' && ok "client r1-carry-projects folder still counted" \
  || bad "client r1-carry-projects folder silently dropped"
unset WORKFORCE_DEPARTMENT_GROUPS

# 15. general-task item: pass line present on a good box
gt_stub 0; B="$T/gt-pass"; build_box "$B"; run "$B"
expect "general-task check exit 0 passes the item" 0 'general-task: PASS'

# 16. general-task check fails -> gate fails (exit 1)
gt_stub 1; B="$T/gt-fail"; build_box "$B"; run "$B"
expect "general-task check exit 1 fails the gate" 1 'general-task: FAIL'

# 17. general-task check cannot tell -> gate cannot tell (exit 5), never a pass
gt_stub 5; B="$T/gt-cant"; build_box "$B"; run "$B"
expect "general-task check exit 5 is undetermined, not a pass" 5 'general-task: UNDETERMINED'

# 18. a real failure wins over cannot-tell (shipped department, sales, as in case 7)
gt_stub 5; B="$T/gt-both"; build_box "$B"; rm -rf "$B/departments/sales/00-director-of-sales"; run "$B"
expect "failed item wins over cannot-tell" 1 'RESULT: FAIL'

# 19. check script missing -> HARD FAIL (never downgraded to WARN or skipped)
rm -f "$GATE_DIR/general-task-check.sh"; B="$T/gt-missing"; build_box "$B"; run "$B"
expect "missing general-task-check.sh hard-fails" 1 'general-task: FAIL - check script not found'
printf '%s' "$OUT" | /usr/bin/grep -q 'general-task: WARN' && bad "missing check must not downgrade to WARN"

# 20-23. F2 (Dec 18): a client's OWN department warns, never fails.
#    The verdict lines are read with the naming-map override pinned, so the
#    shipped set in play is exactly THIS fixture's map: sales is shipped,
#    risk-management is the client's. gt_stub 0 is restored first (case 19
#    removed the stub).
gt_stub 0
cat > "$T/f2-map.json" <<'EOF'
{"aliases": {}, "departments": {"sales": {"specialties": [], "industry": [], "library_only": [], "compatibility": []}}}
EOF
export WORKFORCE_DEPARTMENT_GROUPS="$T/f2-map.json"

# 20. custom department (not in the fixture map), lead folder 00-risk-manager,
#     no director: gate exits 0, WARN names it, directors never FAIL.
B="$T/f2-custom"; mkdir -p "$B"
echo '{"company":"Fixture Co","yearlyRevenueGoal":1000000}' > "$B/company-config.json"
mkdir -p "$B/departments/risk-management/00-risk-manager" "$B/departments/risk-management/01-specialist"
body > "$B/departments/risk-management/00-risk-manager/how-to.md"
body > "$B/departments/risk-management/01-specialist/how-to.md"
echo "dept profile" > "$B/departments/risk-management/USER.md"
run "$B"
expect "F2 custom dept without director passes with a warning" 0 'RESULT: PASS \(1 warning\)'
expect "F2 custom dept director warning names it" 0 'custom-departments-director: WARN.*no director-named folder'
printf '%s' "$OUT" | /usr/bin/grep -q -F -- '    - risk-management' && ok "F2 custom dept is named in the warning list" || bad "F2 custom dept is not named in the warning list"
if printf '%s' "$OUT" | /usr/bin/grep -q 'directors: FAIL'; then bad "F2 custom dept must never FAIL directors"; else ok "F2 custom dept directors reads PASS/WARN, never FAIL"; fi

# 21. a thin file under the custom department warns, gate still exits 0
B="$T/f2-thin-custom"; mkdir -p "$B"
echo '{"company":"Fixture Co","yearlyRevenueGoal":1000000}' > "$B/company-config.json"
mkdir -p "$B/departments/risk-management/00-risk-manager" "$B/departments/risk-management/01-specialist"
body > "$B/departments/risk-management/00-risk-manager/how-to.md"
echo "short" > "$B/departments/risk-management/01-specialist/how-to.md"
run "$B"
expect "F2 thin file under custom dept warns, gate passes" 0 'RESULT: PASS \(2 warnings\)'
expect "F2 thin custom file is named" 0 'risk-management/01-specialist/how-to.md \(thin \(6 bytes\)\)'

# 22. a shipped department with no director still fails (fixture map)
B="$T/f2-shipped-nodir"; build_box "$B"; rm -rf "$B/departments/sales/00-director-of-sales"; run "$B"
expect "F2 shipped dept without director still fails" 1 'directors: FAIL - 1 of 2 departments have no director'

# 23. a thin file under a shipped department still fails, and says the refresh
#     queue did not replace it by name
B="$T/f2-thin-shipped"; build_box "$B"; echo "short" > "$B/departments/sales/01-specialist/how-to.md"; run "$B"
expect "F2 thin file under shipped dept still fails" 1 'sales/01-specialist/how-to.md \(thin \(6 bytes\)\)'
expect "F2 shipped thin failure names the refresh queue" 1 'refresh queue did not replace'
unset WORKFORCE_DEPARTMENT_GROUPS

# 24. Dec 19: technology-automation/media is the OpenClaw runtime inbound drop-off (an old
#     installer bug left a role scaffold in inbound/), reachable through a top-level
#     departments/media symlink. It is never a department; real departments still need a director.
B="$T/media-link"; build_box "$B"
mkdir -p "$B/departments/technology-automation/00-director-of-technology-automation" "$B/departments/technology-automation/media/inbound"
body > "$B/departments/technology-automation/00-director-of-technology-automation/how-to.md"
body > "$B/departments/technology-automation/media/inbound/how-to.md"
echo "scaffold" > "$B/departments/technology-automation/media/inbound/IDENTITY.md"
run "$B"
if printf '%s' "$OUT" | /usr/bin/grep -q 'directors: FAIL'; then bad "direct runtime media/inbound folder must not count as a department"; else ok "direct runtime media/inbound folder is not a department"; fi
ln -s "$B/departments/technology-automation/media" "$B/departments/media"
run "$B"
if printf '%s' "$OUT" | /usr/bin/grep -q 'directors: FAIL'; then bad "linked runtime media/inbound folder must not count as a department"; printf '%s\n' "$OUT" | sed 's/^/      /'; else ok "linked runtime media/inbound folder is not a department"; fi
rm -rf "$B/departments/technology-automation/00-director-of-technology-automation"; mkdir -p "$B/departments/technology-automation/01-specialist"; body > "$B/departments/technology-automation/01-specialist/how-to.md"; run "$B"
expect "media exclusion does not loosen a real department without a director" 1 'directors: FAIL'

echo
if [ "$fails" -eq 0 ]; then echo "library-gate-check: all tests passed"; exit 0; fi
echo "library-gate-check: $fails test(s) FAILED"; exit 1
