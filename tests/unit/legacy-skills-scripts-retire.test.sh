#!/usr/bin/env bash
# tests/unit/legacy-skills-scripts-retire.test.sh
#
# U3 / N3: an old installer copied the repo's scripts/ INTO the skills folder,
# leaving <skills>/scripts behind with a stale ghl-mcp-autostart.sh that still
# STARTS the retired community MCP. update-skills.sh now moves a legacy
# <skills>/scripts to <root>/.retired/skills-scripts.<stamp> on every roll
# (move, never delete; never overwrite; only when the repo ships scripts/ at
# its root). The block is extracted LIVE from update-skills.sh between its
# markers and run against throwaway fixtures. Hermetic.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
UPDATE_SH="$REPO/update-skills.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/legacy-skills-scripts.XXXXXX")"; trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); echo "PASS $1"; }
fail() { FAIL=$((FAIL+1)); echo "FAIL $1" >&2; }

sed -n '/^  # >>> LEGACY-SKILLS-SCRIPTS-RETIRE-BEGIN/,/^  # <<< LEGACY-SKILLS-SCRIPTS-RETIRE-END/p' "$UPDATE_SH" > "$T/block.sh"
if [ -s "$T/block.sh" ] && grep -q 'retire_legacy_skills_scripts' "$T/block.sh"; then
  pass "legacy skills-scripts retire block is extractable from update-skills.sh"
else
  fail "retire block markers missing from update-skills.sh"; exit 1
fi
bash -n "$UPDATE_SH" || { fail "update-skills.sh does not parse"; exit 1; }

# _box <name>: creates root/.openclaw + skills/scripts (stale) + src/scripts (repo)
_box() {
  local R="$T/$1/.openclaw" S="$T/$1/src"
  mkdir -p "$R/skills/scripts" "$R/skills/03-agent-browser" "$S/scripts" "$T/$1/bin"
  printf '#!/bin/sh\necho OLD-STARTER\n' > "$R/skills/scripts/ghl-mcp-autostart.sh"
  printf 'old updater\n' > "$R/skills/scripts/update-skills.sh"
  printf 'live skill\n' > "$R/skills/03-agent-browser/SKILL.md"
  printf '#!/bin/sh\necho new starter\n' > "$S/scripts/ghl-mcp-autostart.sh"
}
_run_block() {  # _run_block <root> <skills> <src> [bin-first]
  ( PATH="${4:-}${PATH}"; SKILLS_DIR="$2"; ONBOARDING_DIR="$3"; . "$T/block.sh" )
}

# ── 1. a stale <skills>/scripts is moved to .retired/ and never deleted ──────
_box b1; R1="$T/b1/.openclaw"
OUT="$(_run_block "$R1" "$R1/skills" "$T/b1/src" 2>&1)"
[ ! -e "$R1/skills/scripts" ] && pass "stale <skills>/scripts is gone from the skills folder" \
  || fail "stale <skills>/scripts still present"
DEST="$(ls -d "$R1"/.retired/skills-scripts.* 2>/dev/null | head -1)"
if [ -n "$DEST" ] && [ -f "$DEST/ghl-mcp-autostart.sh" ] && [ -f "$DEST/update-skills.sh" ]; then
  pass "the folder was MOVED (files present under $(basename "$DEST"))"
else
  fail "stale folder not found under .retired/"
fi
grep -q 'OLD-STARTER' "$DEST/ghl-mcp-autostart.sh" 2>/dev/null && pass "moved content is byte-for-byte the old folder" || fail "moved content changed"
[ -f "$R1/skills/03-agent-browser/SKILL.md" ] && pass "live skill untouched" || fail "live skill removed"
printf '%s' "$OUT" | grep -q 'retired legacy skills scripts folder' && pass "the move is logged" || fail "the move was not logged"

# ── 2. second run is a no-op ──────────────────────────────────────────────────
N1="$(ls -d "$R1"/.retired/skills-scripts.* 2>/dev/null | wc -l | tr -d ' ')"
OUT="$(_run_block "$R1" "$R1/skills" "$T/b1/src" 2>&1)"
N2="$(ls -d "$R1"/.retired/skills-scripts.* 2>/dev/null | wc -l | tr -d ' ')"
[ "$N1" = "$N2" ] && pass "second run creates no second retired copy ($N1 -> $N2)" || fail "second run created a copy ($N1 -> $N2)"

# ── 3. negative control: repo does NOT ship scripts/ -> leave it alone ───────
_box b2; R2="$T/b2/.openclaw"; rm -rf "$T/b2/src/scripts"
_run_block "$R2" "$R2/skills" "$T/b2/src" >/dev/null 2>&1
[ -d "$R2/skills/scripts" ] && [ ! -e "$R2/.retired" ] && pass "no repo scripts/ elsewhere -> legacy folder left alone" \
  || fail "moved without the repo shipping scripts/ elsewhere"

# ── 4. negative control: a symlinked <skills>/scripts is not touched ──────────
_box b3; R3="$T/b3/.openclaw"
mkdir -p "$T/b3/realscripts"; rm -rf "$R3/skills/scripts"; ln -s "$T/b3/realscripts" "$R3/skills/scripts"
_run_block "$R3" "$R3/skills" "$T/b3/src" >/dev/null 2>&1
[ -L "$R3/skills/scripts" ] && [ -d "$T/b3/realscripts" ] && pass "symlinked <skills>/scripts left alone" \
  || fail "symlink was moved"

# ── 5. collision: an existing retired copy is never overwritten ───────────────
_box b4; R4="$T/b4/.openclaw"
mkdir -p "$R4/.retired/skills-scripts.20260101T000000Z"
printf 'older retired copy\n' > "$R4/.retired/skills-scripts.20260101T000000Z/keep.txt"
cat > "$T/b4/bin/date" <<'EOF'
#!/bin/sh
case "$*" in
  *+%Y%m%dT%H%M%SZ*) printf '20260101T000000Z\n' ;;
  *) exec /bin/date "$@" ;;
esac
EOF
chmod +x "$T/b4/bin/date"
_run_block "$R4" "$R4/skills" "$T/b4/src" "$T/b4/bin:" >/dev/null 2>&1
[ "$(cat "$R4/.retired/skills-scripts.20260101T000000Z/keep.txt" 2>/dev/null)" = "older retired copy" ] \
  && pass "existing retired copy untouched" || fail "existing retired copy was overwritten"
[ -f "$R4/.retired/skills-scripts.20260101T000000Z-1/ghl-mcp-autostart.sh" ] \
  && pass "collision gets a -<n> suffix instead of overwriting" \
  || fail "collision did not create a suffixed retired copy"

echo ""
echo "legacy-skills-scripts-retire: $PASS passed, $FAIL failed"
[ "$FAIL" = "0" ] || exit 1
exit 0
