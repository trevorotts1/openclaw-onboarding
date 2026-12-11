#!/usr/bin/env bash
# tests/unit/canary-library-gate-custom-stubs.test.sh
#
# CANARY C6 (problem 14), superseded for the shipped/custom and marked
# cases by canary round 3 F4 (Trevor decision 2026-12-11): ANY placeholder
# stub is a named WARNING and the gate exits 0, in any department, marked
# or not. Cases 2-3 below now assert that decision; case 1 (marked custom
# stubs warn) is unchanged in behaviour.
# Never touches a real box: every run points at a temp folder.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$HERE/../.."
T="$(mktemp -d "${TMPDIR:-/tmp}/canary-c6-test.XXXXXX")"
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

# good shipped specialty folder: the shipped stub must still fail (case 2).
build_good() {  # build_good <box> : one shipped dept (billing-finance), director + specialist good
  local b="$1"
  local dd="$b/departments/billing-finance"
  mkdir -p "$dd/00-director-of-billing-finance" "$dd/01-specialist" "$dd/sops"
  body > "$dd/00-director-of-billing-finance/how-to.md"
  body > "$dd/01-specialist/how-to.md"
  body > "$dd/sops/handle-request.md"
  echo '{"yearlyRevenueGoal": 1000}' > "$b/company-config.json"
}

run() { # run <box> [sop-needed-path] -> RC, OUT
  local b="$1" sn="${2:-}"
  if [ -n "$sn" ]; then
    OUT="$(WORKFORCE_DEPARTMENT_GROUPS="$REPO_ROOT/23-ai-workforce-blueprint/department-groups.json" SOP_NEEDED_JSON="$sn" bash "$CHECK" --workspace "$b" --departments-dir "$b/departments" --company-config "$b/company-config.json" 2>&1)"; RC=$?
  else
    OUT="$(WORKFORCE_DEPARTMENT_GROUPS="$REPO_ROOT/23-ai-workforce-blueprint/department-groups.json" bash "$CHECK" --workspace "$b" --departments-dir "$b/departments" --company-config "$b/company-config.json" 2>&1)"; RC=$?
  fi
}

# ---- case 1: 6 custom stubs, repair marked them -> rc 0, all 6 named --------
B="$T/custom6"; build_good "$B"
CD="$B/departments/aim-apparel"
mkdir -p "$CD/00-director-of-aim-apparel" "$CD/01-specialist" "$CD/sops"
body > "$CD/00-director-of-aim-apparel/how-to.md"
# ROUTED hand-off notices: exactly what repair-placeholder-sops.py leaves behind.
for f in "$CD/01-specialist/how-to.md" "$CD/sops/how-to.md"; do
  printf '# Specialist - how-to.md  [ROUTED - WORK HANDLED BY GENERAL-TASK]\n\nRouted.\n' > "$f"
done
# PENDING stubs covered only by open SOP-NEEDED records (gaps-left-for-human).
for d in content finance web-funnel ops-lab; do
  mkdir -p "$B/departments/$d/01-specialist" "$B/departments/$d/00-director-of-$d"
  stub "$B/departments/$d/01-specialist/how-to.md"
  body > "$B/departments/$d/00-director-of-$d/how-to.md"
done
# sixth custom stub: a SOP file in ops-lab (the media/how-to.md shape is
# exercised by the shipped-container layout in library-gate-check.test.sh)
mkdir -p "$B/departments/ops-lab/sops"
printf '# Specialist - how-to.md  [ROUTED - WORK HANDLED BY GENERAL-TASK]\n\nRouted.\n' > "$B/departments/ops-lab/sops/how-to.md"
/usr/bin/python3 - "$B" <<'PYEOF'
import json, sys
from pathlib import Path
b = Path(sys.argv[1])
recs = []
for dept in ("content", "finance", "web-funnel", "ops-lab"):
    p = b / "departments" / dept / "01-specialist" / "how-to.md"
    recs.append({"id": "sop-needed-0001", "role": "Specialist", "department": dept,
                 "role_folder": str(p.parent), "how_to_path": str(p),
                 "status": "routed", "reason": "placeholder"})
recs.append({"id": "sop-needed-0002", "role": "Specialist", "department": "ops-lab",
             "role_folder": str(b / "departments/ops-lab/sops"),
             "how_to_path": str(b / "departments/ops-lab/sops/how-to.md"),
             "status": "routed", "reason": "placeholder"})
(b / "SOP-NEEDED.json").write_text(json.dumps({"records": recs}))
PYEOF
run "$B" "$B/SOP-NEEDED.json"
if [ "$RC" = 0 ]; then ok "6 custom stubs -> rc 0"; else bad "6 custom stubs rc=$RC, want 0"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
for want in "aim-apparel/01-specialist/how-to.md" "aim-apparel/sops/how-to.md" \
            "content/01-specialist/how-to.md" "finance/01-specialist/how-to.md" \
            "web-funnel/01-specialist/how-to.md" "ops-lab/01-specialist/how-to.md" \
            "ops-lab/sops/how-to.md" "placeholder-files-custom: WARN"; do
  if printf '%s' "$OUT" | /usr/bin/grep -q -F -- "$want"; then ok "warns: $want"; else bad "missing in output: $want"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
done

# ---- case 2: one shipped-library stub -> WARN (round 3 F4) ----------------
B2="$T/shipped"; build_good "$B2"
stub "$B2/departments/billing-finance/01-specialist/how-to.md"
run "$B2"
if [ "$RC" = 0 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files-custom: WARN' \
   && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "billing-finance/01-specialist/how-to.md"; then
  ok "shipped stub warns (gate rc 0, named)"
else bad "shipped stub rc=$RC, want 0 + WARN naming it"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case 3: unmarked custom stub -> WARN (round 3 F4) --------------------
B3="$T/unmarked"; build_good "$B3"
mkdir -p "$B3/departments/my-lab/00-director-of-my-lab" "$B3/departments/my-lab/01-specialist"
body > "$B3/departments/my-lab/00-director-of-my-lab/how-to.md"
stub "$B3/departments/my-lab/01-specialist/how-to.md"
run "$B3"
if [ "$RC" = 0 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files-custom: WARN' \
   && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "my-lab/01-specialist/how-to.md"; then
  ok "unmarked custom stub warns (gate rc 0, named)"
else bad "unmarked custom stub rc=$RC, want 0 + WARN naming it"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

echo
if [ "$fails" -eq 0 ]; then echo "canary-library-gate-custom-stubs: all tests passed"; exit 0; fi
echo "canary-library-gate-custom-stubs: $fails test(s) FAILED"; exit 1
