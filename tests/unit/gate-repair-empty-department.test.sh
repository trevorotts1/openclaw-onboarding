#!/usr/bin/env bash
# tests/unit/gate-repair-empty-department.test.sh — CAN004 regression lock.
# repair-directors-doctrine.py deliberately skips a role-less department
# (skipped_empty, until CAN007 scaffolded a director for it) but library-gate-check.sh counted it as "no director", so
# repair-then-gate failed on every run (live: branding-dept, daily-briefing-dept)
# and the content update rolled back. Gate and repair must agree: a department
# with no role folders only WARNs. Scratch tree only; never the live ~/.openclaw.
# Exit: 0 green; 1 regressed.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REPAIR="$REPO_ROOT/23-ai-workforce-blueprint/scripts/repair/repair-directors-doctrine.py"
T="$(mktemp -d "${TMPDIR:-/tmp}/gate-repair-empty-XXXXXX")"
trap 'rm -rf "$T"' EXIT
export OPENCLAW_PLATFORM=mac   # hermetic: the repair refuses to run on a runner with no ~/.openclaw (fails identically on main without this)
export WORKFORCE_DEPARTMENT_GROUPS="$REPO_ROOT/23-ai-workforce-blueprint/department-groups.json"   # hermetic shipped set (F2): a bare CI runner has no installed map, so __known__ would be empty and nothing custom
fail=0; ok() { echo "  ok   $1"; }; bad() { echo "  FAIL $1"; fail=1; }

# gate runs as a copy beside a stub general-task check (the real sibling is a different change)
mkdir -p "$T/gate"; cp "$REPO_ROOT/scripts/health/library-gate-check.sh" "$REPO_ROOT/scripts/health/departments_tree.py" "$T/gate/"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/gate/general-task-check.sh"

D="$T/ws/departments"
mkdir -p "$D/sales/01-specialist" "$D/branding-dept"           # sales: roles, no director; branding: role-less
python3 -c 'print("# Role\n" + "Real authored guidance for this role, step by step.\n" * 90)' > "$D/sales/01-specialist/how-to.md"
echo "x" > "$D/branding-dept/AGENTS.md"; echo "x" > "$D/branding-dept/IDENTITY.md"
echo '{"company":"Fixture Co","yearlyRevenueGoal":1000000}' > "$T/ws/company-config.json"

# gate BEFORE repair: a role-less department is warned about, not hidden (CAN004)
pre="$(bash "$T/gate/library-gate-check.sh" --workspace "$T/ws" --departments-dir "$D" --company-config "$T/ws/company-config.json" 2>&1)"
case "$pre" in *'empty-departments: WARN'*) ok "empty department is warned, not hidden";; *) bad "no empty-departments warning";; esac

# a department holding ONLY intake/ and devils-advocate/ keeps main's behaviour: empty-departments WARN, never a directors FAIL
mkdir -p "$T/ws3/departments/side-only-dept/intake" "$T/ws3/departments/side-only-dept/devils-advocate" "$T/ws3/departments/ops/00-director-of-ops"
cp "$D/sales/01-specialist/how-to.md" "$T/ws3/departments/ops/00-director-of-ops/"; cp "$T/ws/company-config.json" "$T/ws3/"
side="$(bash "$T/gate/library-gate-check.sh" --workspace "$T/ws3" --departments-dir "$T/ws3/departments" --company-config "$T/ws3/company-config.json" 2>&1)"
case "$side" in *'directors: FAIL'*) bad "intake/devils-advocate-only department hard-fails directors";; *) ok "intake/devils-advocate-only department is not a hard directors fail";; esac
case "$side" in *'empty-departments: WARN'*) ok "side-only department gets the empty-departments warning";; *) bad "no empty-departments warning for side-only department";; esac

rep="$(python3 "$REPAIR" --departments-dir "$D" --workspace-dir "$T/ws" --json 2>/dev/null)"
# CAN007: repair now scaffolds a director for the role-less stub, so gate and repair still agree
[ -d "$D/branding-dept/00-director-of-branding-dept" ] || ls -d "$D"/branding-dept/00-director-of-* >/dev/null 2>&1 && ok "repair scaffolds a director for the role-less department (CAN007)" || bad "no director for role-less department: $rep"
[ -d "$D/sales/00-director-of-sales" ] && ok "repair scaffolds a director where roles exist" || bad "no director created for sales"

out="$(bash "$T/gate/library-gate-check.sh" --workspace "$T/ws" --departments-dir "$D" --company-config "$T/ws/company-config.json" 2>&1)"; rc=$?
[ "$rc" = 0 ] && ok "repair-then-gate passes (rc=0)" || { bad "gate rc=$rc"; printf '%s\n' "$out" | sed 's/^/      /'; }

# control: a SHIPPED department WITH roles and no director must still fail the
# gate (sales is shipped; ops is unmapped, so F2 warns about it instead)
mkdir -p "$T/ws2/departments/sales/01-specialist"; cp "$D/sales/01-specialist/how-to.md" "$T/ws2/departments/sales/01-specialist/"
cp "$T/ws/company-config.json" "$T/ws2/"
bash "$T/gate/library-gate-check.sh" --workspace "$T/ws2" --departments-dir "$T/ws2/departments" --company-config "$T/ws2/company-config.json" >/dev/null 2>&1; rc=$?
[ "$rc" = 1 ] && ok "control: shipped department with roles but no director still fails" || bad "control rc=$rc (wanted 1)"

# F2 control: a client's own department with roles but no director only WARNS
mkdir -p "$T/ws4/departments/custom-ops/01-specialist" "$T/ws4/departments/custom-ops/00-risk-manager"
cp "$D/sales/01-specialist/how-to.md" "$T/ws4/departments/custom-ops/01-specialist/"; cp "$T/ws/company-config.json" "$T/ws4/"
python3 -c 'print("# R\n" + "Real authored guidance for this role, step by step.\n" * 90)' > "$T/ws4/departments/custom-ops/00-risk-manager/how-to.md"
out4="$(bash "$T/gate/library-gate-check.sh" --workspace "$T/ws4" --departments-dir "$T/ws4/departments" --company-config "$T/ws4/company-config.json" 2>&1)"; rc=$?
[ "$rc" = 0 ] && ok "F2 control: client department without a director passes with a warning" || bad "F2 control rc=$rc (wanted 0)"
case "$out4" in *'custom-ops'*) ok "F2 control names the client department";; *) bad "F2 control does not name the client department";; esac
case "$out4" in *'directors: FAIL'*) bad "F2 control still FAILs directors";; *) ok "F2 control directors never FAILs";; esac

[ "$fail" = 0 ] && echo "PASS" || { echo "REGRESSED"; exit 1; }
