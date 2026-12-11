#!/usr/bin/env bash
# tests/unit/canary-rerun-r5-library-gate.test.sh
#
# CANARY RERUN R5 (VPS problem 5, Trevor decision 1): C6's library-gate fix
# does not cover Monique's 6 stubs -- the updater still exits 2. C6 downgraded
# only a stub that is (a) in a CUSTOM department AND (b) marked (ROUTED notice
# or open SOP-NEEDED record). The real layout from section 5:
#   departments/aim-apparel, content, finance,
#   operations-delivery/operations, web-funnel (PENDING stubs, no ROUTED),
#   plus master-orchestrator/media (ROUTED). content / finance /
#   operations-delivery are shipped names; the open SOP-NEEDED records name
#   '.sop-files-stash.*' copies, not the live files; and the repair step left
#   these files byte-identical as REVIEW (gaps-left-for-human, exit 3) -- the
#   front-door log said exactly that for both placeholder-sops and
#   author-missing-sops.
#
# Fixed behaviour (option 1): the gate downgrades to WARNING (named in the
# log/receipt, updater continues rc=0 on this item alone) any placeholder stub
# that the repair step already reported gaps-left-for-human -- via the
# front-door mark file ($WORKFORCE_GAPS_FILE, written by oct4_frontdoor.py
# from the repair runner's REVIEW lines) or an open SOP-NEEDED record matched
# by tail -- regardless of whether the department folder name is shipped
# (content, finance, operations-delivery) or custom. Unmarked stubs still FAIL;
# every non-stub failure still FAILs. Never writes client SOP content.
# Never touches a real box: every run points at a temp folder.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$HERE/../.."
T="$(mktemp -d "${TMPDIR:-/tmp}/canary-r5-test.XXXXXX")"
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

# good shipped specialty folder (control; mirrors the C6 test helper)
build_good() {  # build_good <box>
  local b="$1"
  local dd="$b/departments/billing-finance"
  mkdir -p "$dd/00-director-of-billing-finance" "$dd/01-specialist" "$dd/sops"
  body > "$dd/00-director-of-billing-finance/how-to.md"
  body > "$dd/01-specialist/how-to.md"
  body > "$dd/sops/handle-request.md"
  echo '{"yearlyRevenueGoal": 1000}' > "$b/company-config.json"
}

# one department with a director + one specialist (stub or body per arg 3)
one_dept() {  # one_dept <box> <dept> <stub|body|routed>
  local b="$1" d="$2" kind="$3"
  mkdir -p "$b/departments/$d/00-director-of-$d" "$b/departments/$d/01-specialist"
  body > "$b/departments/$d/00-director-of-$d/how-to.md"
  case "$kind" in
    stub)   stub "$b/departments/$d/01-specialist/how-to.md" ;;
    routed) routed "$b/departments/$d/01-specialist/how-to.md" ;;
    *)      body > "$b/departments/$d/01-specialist/how-to.md" ;;
  esac
}

run() { # run <box> [gaps-file|NONE] [sop-needed-path]
  local b="$1" gaps="${2:-NONE}" sn="${3:-}"
  local envs=(WORKFORCE_DEPARTMENT_GROUPS="$REPO_ROOT/23-ai-workforce-blueprint/department-groups.json")
  [ "$gaps" != "NONE" ] && envs+=(WORKFORCE_GAPS_FILE="$gaps")
  [ -n "$sn" ] && envs+=(SOP_NEEDED_JSON="$sn")
  OUT="$(env "${envs[@]}" bash "$CHECK" --workspace "$b" --departments-dir "$b/departments" --company-config "$b/company-config.json" 2>&1)"; RC=$?
}

# ---- case (a): shipped-name departments + gaps-left-for-human report -------
# Mirrors section 5 exactly: content, finance, operations-delivery stubs with
# NO ROUTED notice, covered only by the front-door gaps mark file (the repair
# step's REVIEW lines). Gate warns, names all, rc 0.
B="$T/r5a"; build_good "$B"
one_dept "$B" content stub
one_dept "$B" finance stub
one_dept "$B" operations-delivery stub
one_dept "$B" aim-apparel stub
one_dept "$B" web-funnel stub
# operations-delivery/operations nested shape: a specialty child department.
mkdir -p "$B/departments/operations-delivery/operations/00-director-of-operations" "$B/departments/operations-delivery/operations/01-specialist"
body > "$B/departments/operations-delivery/operations/00-director-of-operations/how-to.md"
stub "$B/departments/operations-delivery/operations/01-specialist/how-to.md"
# master-orchestrator/media ROUTED stub (the sixth). media/inbound marks the
# runtime staging folder (the real Monique layout); without it the gate scores
# media/ as a role of its own.
mkdir -p "$B/departments/master-orchestrator/00-director-of-master-orchestrator" "$B/departments/master-orchestrator/media/inbound"
body > "$B/departments/master-orchestrator/00-director-of-master-orchestrator/how-to.md"
routed "$B/departments/master-orchestrator/media/how-to.md"
cat > "$T/r5a-gaps.txt" <<'EOF'
content/01-specialist/how-to.md
finance/01-specialist/how-to.md
operations-delivery/01-specialist/how-to.md
operations-delivery/operations/01-specialist/how-to.md
aim-apparel/01-specialist/how-to.md
web-funnel/01-specialist/how-to.md
master-orchestrator/media/how-to.md
EOF
run "$B" "$T/r5a-gaps.txt"
if [ "$RC" = 0 ]; then ok "(a) shipped-name stubs + gaps report -> rc 0"; else bad "(a) rc=$RC, want 0"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
for want in "content/01-specialist/how-to.md" "finance/01-specialist/how-to.md" \
            "operations-delivery/01-specialist/how-to.md" \
            "operations-delivery/operations/01-specialist/how-to.md" \
            "aim-apparel/01-specialist/how-to.md" "web-funnel/01-specialist/how-to.md" \
            "placeholder-files-custom: WARN"; do
  if printf '%s' "$OUT" | /usr/bin/grep -q -F -- "$want"; then ok "(a) warns: $want"; else bad "(a) missing in output: $want"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi
done

# ---- case (a2): same shipped stubs covered ONLY by stash-tail records ------
# The other half of section 5: 49 open SOP-NEEDED records name the
# '.sop-files-stash.*' copies, not the live files. Tail match must downgrade.
B="$T/r5a2"; build_good "$B"
one_dept "$B" content stub
one_dept "$B" finance stub
one_dept "$B" operations-delivery stub
/usr/bin/python3 - "$B" <<'PYEOF'
import json, sys
from pathlib import Path
b = Path(sys.argv[1])
recs = []
for dept in ("content", "finance", "operations-delivery"):
    stash = str(b / "departments" / ".sop-files-stash.20261210T000000000000"
                / "departments" / dept / "01-specialist" / "how-to.md")
    recs.append({"id": "sop-needed-0001", "role": "Specialist", "department": dept,
                 "role_folder": str(Path(stash).parent), "how_to_path": stash,
                 "status": "routed", "reason": "placeholder"})
(b / "SOP-NEEDED.json").write_text(json.dumps({"records": recs}))
PYEOF
run "$B" NONE "$B/SOP-NEEDED.json"
if [ "$RC" = 0 ] && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "content/01-specialist/how-to.md" \
   && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "finance/01-specialist/how-to.md" \
   && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "operations-delivery/01-specialist/how-to.md"; then
  ok "(a2) shipped stubs + stash-tail SOP-NEEDED records -> rc 0, all named"
else bad "(a2) rc=$RC, want 0 with all three named"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case (b): stub WITHOUT gaps-left-for-human evidence still FAILs -------
B="$T/r5b"; build_good "$B"
one_dept "$B" content stub
one_dept "$B" finance stub
run "$B"
if [ "$RC" = 1 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files: FAIL'; then
  ok "(b) unmarked shipped stubs still FAIL (gate rc 1)"
else bad "(b) rc=$RC, want 1 + placeholder-files FAIL"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case (c): C6 custom-department ROUTED case still warns ----------------
B="$T/r5c"; build_good "$B"
one_dept "$B" aim-apparel routed
run "$B"
if [ "$RC" = 0 ] && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "aim-apparel/01-specialist/how-to.md" \
   && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files-custom: WARN'; then
  ok "(c) C6 custom ROUTED stub still warns, rc 0"
else bad "(c) rc=$RC, want 0 + WARN"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case (d): a real non-placeholder failure still FAILs rc nonzero -------
B="$T/r5d"; build_good "$B"
one_dept "$B" content stub
printf 'content/01-specialist/how-to.md\n' > "$T/r5d-gaps.txt"
# break a non-stub item: remove the good box's director -> directors FAIL.
rm -rf "$B/departments/billing-finance/00-director-of-billing-finance"
run "$B" "$T/r5d-gaps.txt"
if [ "$RC" = 1 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'directors: FAIL'; then
  ok "(d) non-stub failure (no director) still FAILs rc 1 even with marks"
else bad "(d) rc=$RC, want 1 + directors FAIL"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case (d2): bare ROUTED stub in a shipped department still FAILs -------
# Standalone gate (no frontdoor mark): a ROUTED notice alone in a shipped
# department is not gaps evidence. test_onb_stubclean pins this contract
# (edited ROUTED stubs fail); the front door's gaps mark is the downgrade.
B="$T/r5d2"; build_good "$B"
one_dept "$B" billing-finance routed
run "$B"
if [ "$RC" = 1 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'placeholder-files: FAIL' \
   && printf '%s' "$OUT" | /usr/bin/grep -q -F -- "billing-finance/01-specialist/how-to.md"; then
  ok "(d2) shipped-department ROUTED stub without gaps mark still FAILs"
else bad "(d2) rc=$RC, want 1 + placeholder-files FAIL naming the stub"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

# ---- case (e): wired-but-unreadable mark channel is UNDETERMINED, never warn
B="$T/r5e"; build_good "$B"
one_dept "$B" content stub
run "$B" "$T/no-such-gaps-file.txt"
if [ "$RC" = 5 ] && printf '%s' "$OUT" | /usr/bin/grep -q 'UNDETERMINED'; then
  ok "(e) unreadable gaps mark -> exit 5 (cannot tell), never a warning"
else bad "(e) rc=$RC, want 5 + UNDETERMINED"; printf '%s\n' "$OUT" | sed 's/^/      /'; fi

echo
if [ "$fails" -eq 0 ]; then echo "canary-rerun-r5-library-gate: all tests passed"; exit 0; fi
echo "canary-rerun-r5-library-gate: $fails test(s) FAILED"; exit 1
