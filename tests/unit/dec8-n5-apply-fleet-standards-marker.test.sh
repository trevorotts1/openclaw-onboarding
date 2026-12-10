#!/usr/bin/env bash
# tests/unit/dec8-n5-apply-fleet-standards-marker.test.sh   (DEC8 order N5)
# ---------------------------------------------------------------------------
# The fleet roll's escalation stamper (scripts/apply-fleet-standards.sh §5j)
# must find the marker pair OF THE TEMPLATE IT IS RENDERING.
#
# The defect this pins down. Commit 3f0bb2e7d (Dec 6, RR-E15c) bumped the
# template marker V3 -> V4 and touched only the two .tpl files. §5j kept a
# hardcoded V3 START/END, so on a box already carrying V4:
#   - the `replace` branch missed (V4 != V3),
#   - the `upgrade` branch ran, and its boundary stops at the next "## "
#     heading, so the template's tail section was re-appended every roll,
#   - the verdict was never `noop`.
# Measured on that code with the live template: 1 tail -> 2 tails -> 3 tails
# in two runs. That is the escalation wording a client box reads, growing a
# duplicate section on every update.
#
# The ESCPY block is EXTRACTED from apply-fleet-standards.sh with the same awk
# the sibling tests use -- never a pasted copy, which would drift.
#
# SCENARIO 1 (the assertion): a V4 box is a byte-identical `noop`.
# SCENARIO 2 (control):       a V3 box migrates to exactly one current block.
# SCENARIO 3 (control):       a box with no section is left alone (`absent`).
# SCENARIO 4 (the guard):     the marker version is not hardcoded -- the §5j
#                             body must carry no literal RESCUE_ESCALATION_
#                             BOXNAME_V<n> marker constant.
# Runs offline, in TMPDIR, no network.
# ---------------------------------------------------------------------------
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AFS="$REPO_ROOT/scripts/apply-fleet-standards.sh"
TPL="$REPO_ROOT/scripts/rescue-escalation-section.md.tpl"
[ -f "$AFS" ] || { echo "FATAL: $AFS not found"; exit 2; }
[ -f "$TPL" ] || { echo "FATAL: $TPL not found"; exit 2; }

PASS=0
FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok   $1"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $1"; }

# The template's own version, read the same way §5j reads it.
VER="$(grep -oE '^<!-- RESCUE_ESCALATION_BOXNAME_V[0-9]+ -->' "$TPL" | head -1 | grep -oE 'V[0-9]+')"
[ -n "$VER" ] || { echo "FATAL: template carries no marker"; exit 2; }
echo "template marker: $VER"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/dec8-n5-marker-XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

ESCPY="$WORK/escpy.py"
awk '
  /python3 - "\$AGENTS_FILE" 2>\/dev\/null <</ { p=1; next }
  p && $0 == "ESCPY" { exit }
  p { print }
' "$AFS" > "$ESCPY"
[ -s "$ESCPY" ] || { echo "FATAL: could not extract the ESCPY body from $AFS (marker drift?)"; exit 2; }
python3 -c "compile(open('$ESCPY').read(), '$ESCPY', 'exec')" || { echo "FATAL: extracted ESCPY is not valid python"; exit 2; }

run_escpy() {
  RESCUE_BOX_SLUG="test-box-slug" RESCUE_TPL="$TPL" _RESCUE_IS_VPS="0" \
    python3 "$ESCPY" "$1"
}

render_fixture() {
  # render_fixture <out> -- a box already carrying the CURRENT template, tokens
  # bound, exactly as a previous roll would have left it.
  python3 - "$TPL" "$1" <<'PY'
import sys
tpl = open(sys.argv[1], encoding="utf-8").read()
for k, v in {"BOX_NAME": "test-box-slug", "CLIENT": "Fixture Co",
             "AGENT": "fixture-agent", "BOX_TYPE": "Mac Mini",
             "RETURN_TO": "12345"}.items():
    tpl = tpl.replace("{{%s}}" % k, v)
open(sys.argv[2], "w", encoding="utf-8").write("# Agent Instructions\n\nExisting content.\n\n" + tpl)
PY
}

TAIL_HEADING='^## What Rescue Rangers IS'

echo ""
echo "=== SCENARIO 1: a box on the current marker is a byte-identical noop (ASSERTION) ==="
a1="$WORK/AGENTS-current.md"
render_fixture "$a1"
sha_before="$(shasum -a 256 "$a1" | awk '{print $1}')"
v1="$(run_escpy "$a1")"
sha_after="$(shasum -a 256 "$a1" | awk '{print $1}')"
echo "  verdict: $v1"
if [ "$v1" = "noop" ] && [ "$sha_before" = "$sha_after" ]; then
  ok "current-marker box: first run is a byte-identical noop"
else
  bad "current-marker box: expected noop and unchanged bytes (verdict=$v1)"
fi
for i in 2 3; do
  v="$(run_escpy "$a1")"
  [ "$v" = "noop" ] || bad "current-marker box: run $i returned '$v', expected noop"
done
n_tail="$(grep -cE "$TAIL_HEADING" "$a1" || true)"
[ "${n_tail:-0}" = "1" ] && ok "current-marker box: exactly one tail section after three rolls" \
  || bad "current-marker box: ${n_tail:-0} tail sections after three rolls, expected 1 (the defect duplicated it)"
n_mark="$(grep -cF "RESCUE_ESCALATION_BOXNAME_${VER}" "$a1" || true)"
[ "${n_mark:-0}" = "2" ] && ok "current-marker box: exactly one marker pair" \
  || bad "current-marker box: ${n_mark:-0} marker lines, expected 2 (start + end)"

echo ""
echo "=== SCENARIO 2: an older-marker box migrates to one current block (CONTROL) ==="
a2="$WORK/AGENTS-old.md"
cat > "$a2" <<'EOF'
# Agent Instructions

<!-- RESCUE_ESCALATION_BOXNAME_V2 -->
## Escalate to Rescue Rangers (when you are stuck)

Old body text.
<!-- END RESCUE_ESCALATION_BOXNAME_V2 -->

## Some Other Section
Untouched.
EOF
v2="$(run_escpy "$a2")"
echo "  verdict: $v2"
if grep -qF "RESCUE_ESCALATION_BOXNAME_${VER}" "$a2" \
   && ! grep -q "RESCUE_ESCALATION_BOXNAME_V2" "$a2" \
   && [ "$(grep -cF "RESCUE_ESCALATION_BOXNAME_${VER}" "$a2")" = "2" ] \
   && grep -q "## Some Other Section" "$a2" \
   && ! grep -q "Old body text." "$a2"; then
  ok "older-marker box: migrated to one current block, no orphan, following section intact"
else
  bad "older-marker box: expected a one-roll migration to the current marker (verdict=$v2)"
fi
v2b="$(run_escpy "$a2")"
[ "$v2b" = "noop" ] && ok "older-marker box: the roll after the migration is a noop" \
  || bad "older-marker box: the roll after the migration returned '$v2b', expected noop"

echo ""
echo "=== SCENARIO 3: a box with no section at all is left alone (CONTROL) ==="
a3="$WORK/AGENTS-none.md"
printf '# Agent Instructions\n\nNothing about Rescue Rangers here.\n' > "$a3"
sha3="$(shasum -a 256 "$a3" | awk '{print $1}')"
v3="$(run_escpy "$a3")"
[ "$v3" = "absent" ] && [ "$sha3" = "$(shasum -a 256 "$a3" | awk '{print $1}')" ] \
  && ok "no-section box: verdict=absent, file untouched" \
  || bad "no-section box: expected absent and untouched (verdict=$v3)"

echo ""
echo "=== SCENARIO 4: the marker version is not hardcoded in the §5j body (GUARD) ==="
if grep -qE '^START *= *"<!-- RESCUE_ESCALATION_BOXNAME_V[0-9]+ -->"' "$ESCPY"; then
  bad "the §5j body still hardcodes START to one marker version (a template bump leaves it behind)"
else
  ok "the §5j body derives START from the template"
fi
if grep -qE '^END *= *"<!-- END RESCUE_ESCALATION_BOXNAME_V[0-9]+ -->"' "$ESCPY"; then
  bad "the §5j body still hardcodes END to one marker version"
else
  ok "the §5j body derives END from the template"
fi

echo ""
echo "============================================================"
echo "RESULT: $PASS passed, $FAIL failed"
echo "============================================================"
[ "$FAIL" -eq 0 ]
