#!/usr/bin/env bash
# tests/unit/row-g8-plain-stop-message-stamped.test.sh
# -----------------------------------------------------------------------------
# ROW G8 (status row G8, addendum WS21-e + WS20-b).
#
# THE DEFECT THIS GUARDS AGAINST (proven on main, 2026-12-09):
#   The fifth-grade rule (PLAIN_STOP_MESSAGE_V1) exists in the REPOSITORY's
#   AGENTS.md at :1515, but no install/update step ever stamped it onto a box.
#   `stamp_agents_doctrine_blocks` has ZERO non-test callers in the repo, and
#   `scripts/apply-fleet-standards.sh` — the one AGENTS.md writer run from BOTH
#   install.sh (-:10610) and update-skills.sh (-:12483) — stamped five doctrine
#   blocks and never PLAIN_STOP_MESSAGE_V1. Measured on the operator Mac: its
#   ~/clawd/AGENTS.md carries one MENTION of the rule (inside the
#   CC_OWNER_QUESTIONS block) and no `## PLAIN_STOP_MESSAGE_V1` heading.
#
# WHAT THIS TEST PROVES (on a temp $HOME, the real script, no network, no box):
#   T1  a box whose AGENTS.md lacks the section GETS it, with the heading
#       (`^## PLAIN_STOP_MESSAGE_V1`), exactly once, after a real
#       apply-fleet-standards.sh run.  <- fails on main: the section is absent.
#   T2  the canonical stamper is PREFERRED when it is present beside the script
#       (the branch's helper, shipped by WS21-e): the log says "stamped from
#       canonical" and the stamped heading appears once, not twice.
#   T3  a second run changes NOTHING (byte-identical; the marker guard holds).
#   T4  a box that ALREADY carries the section is untouched (no duplicate).
#   T5  no existing content is lost: a sentinel line written before the run is
#       still present after it.
#
# Hermetic: own mktemp -d sandbox, a stub `openclaw` CLI, no network, no
# credentials, no real ~/.openclaw. Never prints a secret.
#
# Run: TMPDIR=<lane>/tmp bash tests/unit/row-g8-plain-stop-message-stamped.test.sh
# Exit 0 = all checks pass. Exit 1 = one or more failed (CI FAIL).
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APPLY_STD="$SCRIPT_DIR/scripts/apply-fleet-standards.sh"
HELPER_SRC="$SCRIPT_DIR/shared-utils/agents-doctrine-blocks.sh"

PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); echo "  ok  $*"; }
bad() { FAIL=$((FAIL + 1)); echo "  FAIL $*"; }

[ -f "$APPLY_STD" ] || { echo "FATAL: missing $APPLY_STD"; exit 1; }

SB="$(mktemp -d)"; STUB="$(mktemp -d)"
trap 'rm -rf "$SB" "$STUB"' EXIT

# A stub openclaw CLI: no version (safe branch), validate always passes.
cat > "$STUB/openclaw" <<'STUBEOF'
#!/usr/bin/env bash
case "${1:-}" in
  --version) echo "OpenClaw 2026.12.5 (stub)"; exit 0 ;;
  config)
    case "${2:-}" in
      validate) echo "Config valid"; exit 0 ;;
      get) exit 0 ;;
    esac ;;
esac
exit 0
STUBEOF
chmod +x "$STUB/openclaw"
export PATH="$STUB:$PATH"

# A fresh box home per case. The script detects a Mac layout from
# $HOME/.openclaw/openclaw.json and writes $HOME/.openclaw/workspace/AGENTS.md.
make_box() {
  local home="$1"
  rm -rf "$home"; mkdir -p "$home/.openclaw/workspace"
  cat > "$home/.openclaw/openclaw.json" <<'JSON'
{ "agents": { "list": [ { "id": "main", "default": true, "skills": [] } ] } }
JSON
}

# Run the real script against a box home. A copied scripts/ dir lets the
# canonical-stamper leg place the helper beside the script (ONBOARDING_DIR
# style), exactly as a bundle ships it.
run_apply() {
  local home="$1" onboarding="${2:-}"
  ( export HOME="$home"
    unset OPENCLAW_BOOTSTRAP_POINTER_MODE
    if [ -n "$onboarding" ]; then
      export ONBOARDING_DIR="$onboarding"
    else
      unset ONBOARDING_DIR
    fi
    bash "$APPLY_STD" ) 2>&1
}

heading_count() { grep -c '^## PLAIN_STOP_MESSAGE_V1' "$1" 2>/dev/null || true; }
marker_count()  { grep -cF '<!-- PLAIN_STOP_MESSAGE_V1 -->' "$1" 2>/dev/null || true; }

# ── T1. A box without the section gets it, once, with the heading ────────────
echo ""
echo "T1: a box whose AGENTS.md lacks the rule gets it, heading and all"
make_box "$SB/box1"
AF1="$SB/box1/.openclaw/workspace/AGENTS.md"
printf '# My box AGENTS.md\n\nA sentinel line that must survive.\n' > "$AF1"
OUT1="$(run_apply "$SB/box1")"
if grep -q '^## PLAIN_STOP_MESSAGE_V1' "$AF1"; then
  ok "T1a: the PLAIN_STOP_MESSAGE_V1 heading is now in AGENTS.md"
else
  bad "T1a: the rule is STILL absent after a real apply (the G8 defect) — tail: $(printf '%s\n' "$OUT1" | grep -i 'PLAIN_STOP' | tail -1)"
fi
if [ "$(heading_count "$AF1")" -eq 1 ]; then
  ok "T1b: exactly one heading (not zero, not two)"
else
  bad "T1b: heading count is $(heading_count "$AF1"), expected 1"
fi
if grep -qF '<!-- PLAIN_STOP_MESSAGE_V1 -->' "$AF1"; then
  ok "T1c: the idempotency marker is present"
else
  bad "T1c: the marker is missing"
fi
if grep -q 'A sentinel line that must survive.' "$AF1"; then
  ok "T1d: existing content was not lost"
else
  bad "T1d: pre-existing content was lost"
fi
# The four-part body must be the real rule, not an empty stamp.
if grep -q 'What happened' "$AF1" && grep -q 'Best next step' "$AF1"; then
  ok "T1e: the stamped body carries the four-part rule"
else
  bad "T1e: the stamped body is missing the four-part rule text"
fi

# ── T2. Canonical stamper preferred when shipped beside the script ───────────
echo ""
echo "T2: the canonical stamper (WS21-e helper) is used when present"
make_box "$SB/box2"
AF2="$SB/box2/.openclaw/workspace/AGENTS.md"
printf '# Another box\n' > "$AF2"
if ( . "$HELPER_SRC"; declare -F stamp_plain_stop_message >/dev/null 2>&1 ); then
  # Build an ONBOARDING_DIR that ships the real helper, like a bundle does.
  ONB="$SB/onboarding"; mkdir -p "$ONB/shared-utils"
  cp "$HELPER_SRC" "$ONB/shared-utils/agents-doctrine-blocks.sh"
  OUT2="$(run_apply "$SB/box2" "$ONB")"
  if printf '%s' "$OUT2" | grep -q 'stamped from canonical'; then
    ok "T2a: the run used the canonical stamper (log says so)"
  else
    bad "T2a: the canonical stamper was not used — log: $(printf '%s\n' "$OUT2" | grep -i 'PLAIN_STOP' | tail -2 | tr '\n' ' ')"
  fi
  if [ "$(heading_count "$AF2")" -eq 1 ]; then
    ok "T2b: exactly one heading (canonical stamp did not double-write)"
  else
    bad "T2b: heading count is $(heading_count "$AF2"), expected 1 — canonical + inline both fired"
  fi
else
  # SKIP is honest: the canonical stamper is WS21-e's unit (PR 4214). Until it
  # merges, this branch proves the wiring via the inline fallback (T1). The
  # canonical path is exercised by WS21-e's own test when that helper ships.
  echo "  SKIP T2: shared-utils/agents-doctrine-blocks.sh has no stamp_plain_stop_message yet (WS21-e not merged) — inline fallback covers T1"
fi

# ── T3. Second run changes nothing ───────────────────────────────────────────
echo ""
echo "T3: a second run is byte-identical (idempotent)"
BEFORE3="$(shasum -a 256 "$AF1" | awk '{print $1}')"
run_apply "$SB/box1" >/dev/null 2>&1
AFTER3="$(shasum -a 256 "$AF1" | awk '{print $1}')"
if [ "$BEFORE3" = "$AFTER3" ]; then
  ok "T3a: second run changed nothing (sha256 identical)"
else
  bad "T3a: second run changed AGENTS.md (not idempotent)"
fi
if [ "$(heading_count "$AF1")" -eq 1 ]; then
  ok "T3b: still exactly one heading after the second run"
else
  bad "T3b: heading count is $(heading_count "$AF1") after the second run"
fi

# ── T4. A box that already carries the section is untouched ──────────────────
echo ""
echo "T4: a box that already carries the rule is a no-op"
make_box "$SB/box4"
AF4="$SB/box4/.openclaw/workspace/AGENTS.md"
cat > "$AF4" <<'PRE'
# Box that already has it

<!-- PLAIN_STOP_MESSAGE_V1 -->
## PLAIN_STOP_MESSAGE_V1 — hand-written, do not duplicate

This box already carries the rule.
PRE
# Measure THIS block only: the run legitimately stamps the other doctrine
# blocks around it, so a whole-file hash would measure them, not this unit.
# The block runs from its own marker line to the next marker comment, a `---`
# rule, or EOF — never past a boundary another writer owns.
block_of() {
  awk '
    /^<!-- PLAIN_STOP_MESSAGE_V1 -->$/ { inb = 1; print; next }
    inb && (/^<!-- / || /^---$/) { exit }
    inb { print }
  ' "$1"
}
BEFORE4="$(block_of "$AF4")"
OUT4="$(run_apply "$SB/box4")"
AFTER4="$(block_of "$AF4")"
if [ "$BEFORE4" = "$AFTER4" ]; then
  ok "T4a: an existing section is not re-stamped (block unchanged)"
else
  bad "T4a: an existing section was re-written or duplicated"
fi
if grep -qF 'hand-written, do not duplicate' "$AF4" && [ "$(grep -cF '<!-- PLAIN_STOP_MESSAGE_V1 -->' "$AF4")" -eq 1 ]; then
  ok "T4c: the hand-written block survives, exactly one marker"
else
  bad "T4c: marker count is $(grep -cF '<!-- PLAIN_STOP_MESSAGE_V1 -->' "$AF4"), expected 1 with the original text intact"
fi
if printf '%s' "$OUT4" | grep -q 'already present'; then
  ok "T4b: the run reports it as already present"
else
  bad "T4b: the run did not report the section as already present"
fi

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
if [ "$FAIL" -gt 0 ]; then
  echo "FAIL: the fifth-grade rule does not reach the box's AGENTS.md (G8 regression)"
  exit 1
fi
echo "PASS: the fifth-grade rule is stamped onto every box's AGENTS.md, idempotently"
exit 0
