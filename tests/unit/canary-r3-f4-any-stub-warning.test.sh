#!/usr/bin/env bash
# tests/unit/canary-r3-f4-any-stub-warning.test.sh
#
# CANARY ROUND 3 F4 (rerun2 item 5, Trevor decision this round): ANY
# placeholder stub is a WARNING, never a blocker, in any department
# (shipped or custom, marked or unmarked). The round-2 R5 rule downgraded
# only marked stubs and still FAILed Monique Tucker's 11 how-to stubs on
# 2026-12-11 (updater rc=2):
#   aim-apparel/sops/how-to.md
#   content/sops/how-to.md
#   finance/sops/how-to.md
#   operations-delivery/operations/sops/how-to.md
#   web-funnel/sops/how-to.md
#   customer-success/client-experience-booking/identity-archive/how-to.md
#   customer-success/founding-member-concierge/identity-archive/how-to.md
#   leadership-planning/master-orchestrator/media/how-to.md
#   marketing-growth/merchandising/identity-archive/how-to.md
#   operations-delivery/launch-operations/identity-archive/how-to.md
#   operations-delivery/product-production/identity-archive/how-to.md
# (the six nested files sit under aim-global-strategies-girl-overdue/
# departments/ on the box). No gaps mark, no SOP-NEEDED record, no naming
# map is consulted for the downgrade. Non-placeholder failures still FAIL:
# a thin playbook, a missing how-to.md and a missing director.
# Never touches a real box: every run points at a temp folder.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$HERE/../.."
T="$(mktemp -d "${TMPDIR:-/tmp}/canary-r3-f4-test.XXXXXX")"
trap 'rm -rf "$T"' EXIT
GATE_DIR="$T/gate"; mkdir -p "$GATE_DIR"
cp "$REPO_ROOT/scripts/health/library-gate-check.sh" "$REPO_ROOT/scripts/health/departments_tree.py" "$GATE_DIR/"
CHECK="$GATE_DIR/library-gate-check.sh"
printf '#!/usr/bin/env bash\nexit 0\n' > "$GATE_DIR/general-task-check.sh"
fails=0
ok()  { echo "ok   - $1"; }
bad() { echo "FAIL - $1"; fails=$((fails + 1)); }
body() { /usr/bin/python3 -c 'print("# Role playbook\n" + "Real authored guidance for this role, step by step.\n" * 90)'; }
stub() { printf '# Role\n\n[PENDING - FILL FROM LIBRARY]\n' > "$1"; }
routed() { printf '# Specialist - how-to.md  [ROUTED - WORK HANDLED BY GENERAL-TASK]\n\nRouted.\n' > "$1"; }

# a department with a real director playbook (so directors PASS)
dept_with_director() { # dept_with_director <box> <dept-rel-path>
  local b="$1" d="$2" dd="$1/departments/$2" base
  base="$(basename "$d")"
  mkdir -p "$dd/00-director-of-$base"
  body > "$dd/00-director-of-$base/how-to.md"
}

run() { # run <box> [extra-env...]
  local b="$1"; shift
  OUT="$(env TMPDIR="$T" HOME="$T/home" "$@" bash "$CHECK" --workspace "$b" --departments-dir "$b/departments" --company-config "$b/company-config.json" 2>&1)"; RC=$?
}

# ---- case 1: Monique's exact 11 stubs, NO marks of any kind -----------------
B="$T/monique11"; mkdir -p "$B" "$T/home"
echo '{"yearlyRevenueGoal": 1000}' > "$B/company-config.json"
for d in aim-apparel content finance web-funnel; do
  dept_with_director "$B" "$d"
  mkdir -p "$B/departments/$d/sops"
  stub "$B/departments/$d/sops/how-to.md"
done
dept_with_director "$B" operations-delivery
dept_with_director "$B" operations-delivery/operations
mkdir -p "$B/departments/operations-delivery/operations/sops"
stub "$B/departments/operations-delivery/operations/sops/how-to.md"
for top in customer-success leadership-planning marketing-growth; do
  dept_with_director "$B" "$top"
done
for rel in \
  "customer-success/client-experience-booking/identity-archive" \
  "customer-success/founding-member-concierge/identity-archive" \
  "leadership-planning/master-orchestrator/media" \
  "marketing-growth/merchandising/identity-archive" \
  "operations-delivery/launch-operations/identity-archive" \
  "operations-delivery/product-production/identity-archive"; do
  dept_with_director "$B" "$(dirname "$rel")"
  # the box layout: the specialty is also a top-level link in departments/
  ln -s "$(dirname "$rel")" "$B/departments/$(basename "$(dirname "$rel")")"
  mkdir -p "$B/departments/$rel/media" "$B/departments/$rel/inbound"
  if [ "$rel" = "leadership-planning/master-orchestrator/media" ]; then
    routed "$B/departments/$rel/how-to.md"
  else
    stub "$B/departments/$rel/how-to.md"
  fi
done
run "$B" WORKFORCE_DEPARTMENT_GROUPS=none
if [ "$RC" = 0 ]; then ok "(1) Monique 11 unmarked stubs -> rc 0"; else bad "(1) rc=$RC, want 0"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
for want in "aim-apparel/sops/how-to.md" "content/sops/how-to.md" "finance/sops/how-to.md" \
            "operations-delivery/operations/sops/how-to.md" "web-funnel/sops/how-to.md" \
            "customer-success/client-experience-booking/identity-archive/how-to.md" \
            "customer-success/founding-member-concierge/identity-archive/how-to.md" \
            "leadership-planning/master-orchestrator/media/how-to.md" \
            "marketing-growth/merchandising/identity-archive/how-to.md" \
            "operations-delivery/launch-operations/identity-archive/how-to.md" \
            "operations-delivery/product-production/identity-archive/how-to.md" \
            "placeholder-files-custom: WARN" "placeholder text"; do
  if printf '%s' "$OUT" | /usr/bin/grep -q -F -- "$want"; then ok "(1) warns: $want"; else bad "(1) missing in output: $want"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
done
if printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files: FAIL'; then bad "(1) placeholder-files still FAILs"; else ok "(1) no placeholder-files FAIL line"; fi

# ---- case 2: thin playbook (NOT placeholder text) still FAILs ---------------
B="$T/thin"; mkdir -p "$B" "$T/home"
echo '{"yearlyRevenueGoal": 1000}' > "$B/company-config.json"
dept_with_director "$B" content
mkdir -p "$B/departments/content/01-specialist"
echo "short" > "$B/departments/content/01-specialist/how-to.md"
run "$B" WORKFORCE_DEPARTMENT_GROUPS=none
if [ "$RC" = 1 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files: FAIL'; then
  ok "(2) thin playbook still FAILs rc 1"
else bad "(2) rc=$RC, want 1 + placeholder-files FAIL"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case 3: missing director still FAILs even with a stub present ----------
B="$T/nodir"; mkdir -p "$B" "$T/home"
echo '{"yearlyRevenueGoal": 1000}' > "$B/company-config.json"
mkdir -p "$B/departments/content/01-specialist"
stub "$B/departments/content/01-specialist/how-to.md"
run "$B" WORKFORCE_DEPARTMENT_GROUPS=none
if [ "$RC" = 1 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'directors: FAIL'; then
  ok "(3) missing director still FAILs rc 1 (stub warns, director fails)"
else bad "(3) rc=$RC, want 1 + directors FAIL"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case 4: shipped-department ROUTED stub, no mark, still warns -----------
B="$T/routed"; mkdir -p "$B" "$T/home"
echo '{"yearlyRevenueGoal": 1000}' > "$B/company-config.json"
dept_with_director "$B" billing-finance
mkdir -p "$B/departments/billing-finance/01-specialist"
routed "$B/departments/billing-finance/01-specialist/how-to.md"
run "$B" WORKFORCE_DEPARTMENT_GROUPS=none
if [ "$RC" = 0 ] && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "billing-finance/01-specialist/how-to.md" \
   && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files-custom: WARN'; then
  ok "(4) shipped ROUTED stub without any mark warns, rc 0"
else bad "(4) rc=$RC, want 0 + WARN naming the stub"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

echo
if [ "$fails" -eq 0 ]; then echo "canary-r3-f4-any-stub-warning: all tests passed"; exit 0; fi
echo "canary-r3-f4-any-stub-warning: $fails test(s) FAILED"; exit 1
