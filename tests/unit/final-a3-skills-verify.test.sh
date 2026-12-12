#!/usr/bin/env bash
# final-a3-skills-verify.test.sh — A3 (canary6): skills 05/30/36/85 gate.
# Defects: 85 nested under skills/ (never copied/wired, sentinel derived from
# prose); 36 dangling pointers short-circuit forever; qc36 scans undelivered
# stale trees. Fixture: tmp workspace + tmp skills root only.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
PASS=0; FAIL=0
pass(){ PASS=$((PASS+1)); echo "  PASS $1"; }
fail(){ FAIL=$((FAIL+1)); echo "  FAIL $1"; }

# --- fixture box ---
mkdir -p "$TMP/skills/85-android-sms-system" "$TMP/skills/36-ghl-mcp-setup" "$TMP/ws" "$TMP/master/bootstrap-references"
cp "$REPO/85-android-sms-system/CORE_UPDATES.md" "$TMP/skills/85-android-sms-system/"
cp "$REPO/36-ghl-mcp-setup/CORE_UPDATES.md" "$TMP/skills/36-ghl-mcp-setup/"
cat > "$TMP/ws/TOOLS.md" <<'EOF'
<!-- BEGIN skill:85-android-sms-system:pointer -->
When a task involves sending SMS, read SKILL.md first.
<!-- END skill:85-android-sms-system:pointer -->
EOF
cat > "$TMP/ws/AGENTS.md" <<'EOF'
<!-- BEGIN skill:36-ghl-mcp-setup:agents -->
**Full text:** /MASTER/bootstrap-references/AGENTS.md §skill:36-ghl-mcp-setup:agents — read it BEFORE acting.
<!-- END skill:36-ghl-mcp-setup:agents -->
EOF
: > "$TMP/master/bootstrap-references/AGENTS.md"
: > "$TMP/ws/MEMORY.md"; : > "$TMP/ws/SOUL.md"

export OC_SKILLS_DIR="$TMP/skills" OC_WORKSPACE_DEFAULT="$TMP/ws" OC_CONFIG="$TMP"

# T1: 85 top-level in repo (copy-loop layout)
if [ -f "$REPO/85-android-sms-system/CORE_UPDATES.md" ] && [ ! -e "$REPO/skills/85-android-sms-system" ]; then
  pass "85 ships top-level (copy loop sees it)"
else fail "85 still nested or missing"; fi

# T2: lib gate accepts 85 payload heading (prose lines must not matter)
bash -c 'source "$1/lib-onboarding-state.sh" >/dev/null 2>&1; oc_core_sentinel_present 85-android-sms-system' _ "$REPO" >/dev/null 2>&1
if [ $? -eq 0 ]; then pass "lib gate: 85 sentinel present via payload heading"; else fail "lib gate: 85 sentinel-missing (false)"; fi

# T3: shim gate logic accepts same (derive sentinels the way the shim does)
_sents="$(OBS_CORE="$TMP/skills/85-android-sms-system/CORE_UPDATES.md" OBS_FOLDER="85-android-sms-system" python3 -I - <<'PYEOF'
import os, re
core=open(os.environ["OBS_CORE"]).read()
print("<!-- skill:%s:core-update-applied -->" % os.environ["OBS_FOLDER"])
_want=False; _inf=False
for _ln in core.splitlines():
    _st=_ln.strip()
    if re.match(r'## (AGENTS|TOOLS|MEMORY|SOUL)\.md', _ln):
        _want=('NO UPDATE' not in _ln and 'OPTIONAL' not in _ln)
        _inf=False; continue
    if _want and _st.startswith('```'):
        if not _inf: _inf=True; continue
        _inf=False; _want=False; continue
    if _want and _inf and _st:
        print(_st); _want=False; _inf=False
PYEOF
)"
_found=0
while IFS= read -r _s; do
  [ -n "$_s" ] || continue
  grep -qF "$_s" "$TMP/ws/TOOLS.md" 2>/dev/null && { _found=1; break; }
done <<EOF
$_sents
EOF
if [ "$_found" -eq 1 ]; then pass "shim derivation: 85 payload heading found in TOOLS"; else fail "shim derivation missed 85 heading"; fi
case "$_sents" in *"Search TOOLS.md first"*) fail "prose leaked into sentinels";; *) pass "prose excluded from sentinels";; esac

# T4: negative — empty workspace still sentinel-missing (lib)
mkdir -p "$TMP/ws2"; : > "$TMP/ws2/TOOLS.md"
_OC_WS_SAVE="$OC_WORKSPACE_DEFAULT"
bash -c 'source "$1/lib-onboarding-state.sh" >/dev/null 2>&1; OC_WORKSPACE_DEFAULT="$2" oc_core_sentinel_present 85-android-sms-system' _ "$REPO" "$TMP/ws2" >/dev/null 2>&1
if [ $? -ne 0 ]; then pass "lib gate negative: empty ws fails"; else fail "lib gate negative passed vacuously"; fi
export OC_WORKSPACE_DEFAULT="$_OC_WS_SAVE"

# T5: dangling pointer heal — sweep expands 36 block from shipped payload when REF zone missing
cp "$REPO/36-ghl-mcp-setup/CORE_UPDATES.md" "$TMP/master/36-ghl-mcp-setup.tmp" 2>/dev/null || true
mkdir -p "$TMP/master/36-ghl-mcp-setup"; cp "$REPO/36-ghl-mcp-setup/CORE_UPDATES.md" "$TMP/master/36-ghl-mcp-setup/"
python3 -I "$REPO/scripts/bootstrap-pointerize.py" sweep --bootstrap "$TMP/ws/AGENTS.md" --ref-file "$TMP/master/bootstrap-references/AGENTS.md" >/dev/null 2>&1 || true
if grep -q 'Tier Escalation Protocol' "$TMP/master/bootstrap-references/AGENTS.md" 2>/dev/null && grep -q '<!-- BEGIN REF skill:36-ghl-mcp-setup:agents -->' "$TMP/master/bootstrap-references/AGENTS.md"; then
  pass "sweep heal: dangling 36 pointer gains REF zone with payload"
else
  fail "sweep heal: 36 payload still unreachable"
fi

# T6: qc36 no longer scans undelivered skills/scripts tree
if grep -q 'SKILL_DIR/../scripts/ghl-mcp-autostart' "$REPO/36-ghl-mcp-setup/qc-ghl-mcp-setup.sh"; then
  fail "qc36 still scans skills/scripts mirror"
else pass "qc36 lifecycle scan scoped to delivered trees"; fi

# T7: syntax
bash -n "$REPO/update-skills.sh" && bash -n "$REPO/lib-onboarding-state.sh" && bash -n "$REPO/scripts/onboarding-state.sh" && bash -n "$REPO/36-ghl-mcp-setup/qc-ghl-mcp-setup.sh" \
  && pass "bash -n clean" || fail "bash -n failed"

echo "Result: $PASS passed | $FAIL failed"
[ "$FAIL" -eq 0 ]
