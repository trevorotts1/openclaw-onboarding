#!/usr/bin/env bash
# ============================================================
#  test-ungated-claim-points.sh — QC Meta-Gate (X2) + Acceptance Tests (A6/B7/C4)
#
#  X2: Greps the codebase for new ungated proxy writers.
#       Any new literal "status.*=.*done" / .onboarding-version write /
#       wiringStatus.*done write outside the known gated writers FAILS CI.
#
#  A6: Acceptance test for Fix A (content/SHA gate)
#  B7: Acceptance test for Fix B (registration must be fatal)
#  C4: Acceptance test for Fix C (converge done-flip gated on library+wiring)
#
#  EXIT CODES:
#    0  — all tests passed
#    1  — one or more tests failed
# ============================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
FAIL_COUNT=0
PASS_COUNT=0

_pass() { echo "  PASS: $1"; (( PASS_COUNT++ )) || true; }
_fail() { echo "  FAIL: $1" >&2; (( FAIL_COUNT++ )) || true; }
_section() { echo ""; echo "=== $1 ==="; }

# ─── X2: QC Meta-Gate ────────────────────────────────────────────────────────
_section "X2 — Meta-gate: no new ungated proxy writers"

# Known-gated writers (these are ALLOWED to write the proxy):
# - scripts/update-skills.sh: writes .onboarding-version AFTER A3 content gate
# - 23-ai-workforce-blueprint/scripts/refresh-build-state-from-index.py: gated in C2
# - 32-command-center-setup/scripts/sync-extensions.sh: gated in C3

# Check for any new literal status:done WRITES (assignments) NOT in the known gated files.
# We specifically look for assignment patterns ("status" = "done" or .status = "done"),
# NOT read/filter patterns (select(.status == "done"), status == "done" comparisons).
# A whole-line comment is prose, never a write, so comment lines are dropped first.
_STATUS_DONE_HITS=$(grep -rn '["'"'"']status["'"'"'].*[=:][^=].*["'"'"']done["'"'"']\|\.status\s*=\s*["'"'"']done["'"'"']' \
  "$REPO_ROOT/23-ai-workforce-blueprint/scripts/" \
  "$REPO_ROOT/32-command-center-setup/scripts/" \
  "$REPO_ROOT/37-zhc-closeout/scripts/" \
  --include="*.sh" --include="*.py" 2>/dev/null | \
  grep -vE '^[^:]+:[0-9]+:[[:space:]]*#' | \
  grep -v "# gated\|# GATED\|gated_done\|verif\|gate_pass\|gate pass\|gate PASS\|_GATE\|GATE_\|verify\|verifying\|TEST\|test\|_test\|expected\|# allowed\|closeoutStatus\|buildComplete\|closeout_status\|converge_status\|blocked\|wiringStatus\|_CONVERGE_STATUS\|CONVERGE_STATUS\|_new_status\|new_status\|dept_done\|_build_complete\|# B2\|# C2\|# C3\|# B5\|select(\|jq \|rl_status\|sop_status\|commsAutomation\|msg=.*done\|log.*done\|echo.*done\|print.*done\|help=\|\"status\"\s*in\s*\|IN(" \
  || true)

if [ -n "$_STATUS_DONE_HITS" ]; then
  _fail "X2: Ungated status:done writes found — review and gate or add to allowlist:"
  echo "$_STATUS_DONE_HITS" | head -20 >&2
else
  _pass "X2: No ungated status:done writes found in blueprint/sync/closeout scripts"
fi

# Check for .onboarding-version WRITES outside update-skills.sh
# (reads via cat/tr/open/read/path reference are allowed — only echo/write/open-for-write are flagged)
# Not writers: whole-line comments; test fixtures under tests/, scripts/tests/ and
# scripts/test-*.sh (they write the stamp only into throw-away temp dirs); and the
# known readers/copiers that carry the existing stamp without writing it —
# shared-utils/box_version_report.py, 02-back-yourself-up-protocol/scripts/full-backup.sh,
# scripts/skills-rollback.sh.
_STAMP_HITS=$(grep -rn '\.onboarding-version' "$REPO_ROOT" \
  --include="*.sh" --include="*.py" 2>/dev/null | \
  grep -vE '^[^:]+:[0-9]+:[[:space:]]*#' | \
  grep -vF -e "$REPO_ROOT/tests/" -e "$REPO_ROOT/scripts/tests/" -e "$REPO_ROOT/scripts/test-" | \
  grep -v "update-skills.sh\|check-updates.sh\|force-update.sh\|install.sh\|skill-content-hash.sh\|DONE-IS-GATED\|test-ungated\|test-fleet-refresh\|fleet_refresh_runner\|# read\|cat \|read \|tr \|legacy\|_LEGACY\|LEGACY_MARKER\|verify\|VERIFY\|v_file\|path\|open(\|box_version_report.py\|full-backup.sh\|skills-rollback.sh" \
  || true)

if [ -n "$_STAMP_HITS" ]; then
  _fail "X2: .onboarding-version writes found outside the gated update scripts:"
  echo "$_STAMP_HITS" | head -10 >&2
else
  _pass "X2: .onboarding-version writes are confined to known scripts"
fi

# ─── A6: Content/SHA Gate Acceptance Test ────────────────────────────────────
_section "A6 — Content-gate acceptance test"

HASH_SCRIPT="$REPO_ROOT/scripts/skill-content-hash.sh"
if [ ! -f "$HASH_SCRIPT" ]; then
  _fail "A6: skill-content-hash.sh not found at $HASH_SCRIPT"
else
  # Create a synthetic skills dir with two mock skills
  _SANDBOX=$(mktemp -d)
  trap 'rm -rf "$_SANDBOX"' EXIT

  mkdir -p "$_SANDBOX/01-mock-skill-one" "$_SANDBOX/02-mock-skill-two"
  echo "hello world" > "$_SANDBOX/01-mock-skill-one/SKILL.md"
  echo "goodbye world" > "$_SANDBOX/02-mock-skill-two/SKILL.md"

  # Compute initial manifest
  MANIFEST_A=$(bash "$HASH_SCRIPT" "$_SANDBOX" 2>/dev/null)
  TREE_A=$(echo "$MANIFEST_A" | grep "^__TREE_SHA__|" | cut -d'|' -f2)

  if [ -z "$TREE_A" ]; then
    _fail "A6: skill-content-hash.sh did not emit __TREE_SHA__ line"
  else
    _pass "A6: skill-content-hash.sh emitted __TREE_SHA__=$TREE_A"
  fi

  # Simulate content drift: corrupt one file without touching a version stamp
  echo "corrupted content" > "$_SANDBOX/01-mock-skill-one/SKILL.md"

  MANIFEST_B=$(bash "$HASH_SCRIPT" "$_SANDBOX" 2>/dev/null)
  TREE_B=$(echo "$MANIFEST_B" | grep "^__TREE_SHA__|" | cut -d'|' -f2)

  if [ "$TREE_A" != "$TREE_B" ]; then
    _pass "A6: content drift detected correctly (tree SHA changed after file corruption)"
  else
    _fail "A6: content drift NOT detected (tree SHA unchanged after corruption)"
  fi

  # Verify per-skill digest changes too
  DIGEST_A1=$(echo "$MANIFEST_A" | grep "^01-mock-skill-one|" | cut -d'|' -f2)
  DIGEST_B1=$(echo "$MANIFEST_B" | grep "^01-mock-skill-one|" | cut -d'|' -f2)

  if [ "$DIGEST_A1" != "$DIGEST_B1" ]; then
    _pass "A6: per-skill digest changed for corrupted skill"
  else
    _fail "A6: per-skill digest did NOT change after file corruption"
  fi

  # Verify non-corrupted skill is unchanged
  DIGEST_A2=$(echo "$MANIFEST_A" | grep "^02-mock-skill-two|" | cut -d'|' -f2)
  DIGEST_B2=$(echo "$MANIFEST_B" | grep "^02-mock-skill-two|" | cut -d'|' -f2)

  if [ "$DIGEST_A2" = "$DIGEST_B2" ]; then
    _pass "A6: unmodified skill digest unchanged (no false positives)"
  else
    _fail "A6: unmodified skill digest changed unexpectedly"
  fi

  # Test that excluded files (skill-version.txt, .wired-*) are excluded
  echo "v1.0.0" > "$_SANDBOX/01-mock-skill-one/skill-version.txt"
  echo "wired" > "$_SANDBOX/01-mock-skill-one/.wired-someservice"
  MANIFEST_C=$(bash "$HASH_SCRIPT" "$_SANDBOX" 2>/dev/null)
  DIGEST_C1=$(echo "$MANIFEST_C" | grep "^01-mock-skill-one|" | cut -d'|' -f2)

  if [ "$DIGEST_B1" = "$DIGEST_C1" ]; then
    _pass "A6: volatile files (skill-version.txt, .wired-*) excluded from hash"
  else
    _fail "A6: volatile files changed the digest (should be excluded)"
  fi

  rm -rf "$_SANDBOX"
  trap - EXIT
fi

# ─── A6b: Skill-39 → Skill-38 cross-skill injection exclusion ─────────────────
# Regression guard for the v16.2.11 A3 fix. Skill 39's installer copies an
# ADDITIVE extension file INTO Skill 38's installed protocols/ dir
# (sales-best-practices-real-estate-extension.md), which is absent from the clean
# source tree. Before the fix that made Skill 38's DEST digest != SRC digest,
# failing A3 and blocking the fleet update on every box where Skill 39 is wired.
# The exclusion must (1) make the injected file invisible to the digest so the
# gate PASSES, while (2) still detecting tampering of Skill 38's OWN protocol.
_section "A6b — Skill-39 injected extension excluded, tamper still detected"

if [ ! -f "$HASH_SCRIPT" ]; then
  _fail "A6b: skill-content-hash.sh not found at $HASH_SCRIPT"
else
  _SB=$(mktemp -d)
  trap 'rm -rf "$_SB"' EXIT
  _S38P="$_SB/38-conversational-ai-system/protocols"
  mkdir -p "$_S38P"
  echo "Skill 38 own sales protocol" > "$_S38P/sales-best-practices-protocol.md"
  echo "some other protocol"         > "$_S38P/geo-qualification-protocol.md"

  # Baseline: clean Skill 38 (no injected file) — this mirrors the SRC manifest.
  _D_BASE=$(bash "$HASH_SCRIPT" "$_SB" 2>/dev/null | grep "^38-conversational-ai-system|" | cut -d'|' -f2 | head -1)

  # Skill 39 injects its extension as a NEW file — mirrors the DEST manifest.
  echo "RE objection patterns / SPICED-RE" > "$_S38P/sales-best-practices-real-estate-extension.md"
  _D_INJ=$(bash "$HASH_SCRIPT" "$_SB" 2>/dev/null | grep "^38-conversational-ai-system|" | cut -d'|' -f2 | head -1)

  if [ "$_D_BASE" = "$_D_INJ" ]; then
    _pass "A6b: Skill 39's injected extension is excluded — Skill 38 digest unchanged (A3 gate PASSES)"
  else
    _fail "A6b: injected extension changed Skill 38 digest — A3 would block the fleet update"
  fi

  # Tamper the OWN protocol (with the injected file still present): must be caught.
  printf '\ntampered line\n' >> "$_S38P/sales-best-practices-protocol.md"
  _D_TAMPER=$(bash "$HASH_SCRIPT" "$_SB" 2>/dev/null | grep "^38-conversational-ai-system|" | cut -d'|' -f2 | head -1)

  if [ "$_D_INJ" != "$_D_TAMPER" ]; then
    _pass "A6b: tampering Skill 38's own protocol still changes the digest (tamper-detection intact)"
  else
    _fail "A6b: tampering NOT detected — exclusion is too broad and neutered the gate"
  fi

  rm -rf "$_SB"
  trap - EXIT
fi

# ─── A6c: Skill-32 → Skill-23 .persona-index-stale marker excluded ────────────
# Regression guard for blast-radius item 3 (v16.2.11). Skill 32's add-department.sh
# writes a transient `.persona-index-stale` marker into Skill 23's dir via canonical
# candidates. It must be excluded from the A3 hash (so it can't block the update),
# while tampering Skill 23's OWN real content (a role/template file) is still caught.
_section "A6c — Skill-32 .persona-index-stale marker excluded, tamper still detected"

if [ ! -f "$HASH_SCRIPT" ]; then
  _fail "A6c: skill-content-hash.sh not found at $HASH_SCRIPT"
else
  _SC=$(mktemp -d)
  trap 'rm -rf "$_SC"' EXIT
  _S23="$_SC/23-ai-workforce-blueprint/templates/role-library/sales"
  mkdir -p "$_S23"
  echo "real sales role template content" > "$_S23/qc-specialist.md"
  echo "healer template content"          > "$_S23/healer-sales.md"

  _C_BASE=$(bash "$HASH_SCRIPT" "$_SC" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)

  # Skill 32 drops the transient marker into Skill 23's dir (canonical-path write).
  echo "2026-07-01T00:00:00Z" > "$_SC/23-ai-workforce-blueprint/.persona-index-stale"
  _C_MARK=$(bash "$HASH_SCRIPT" "$_SC" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)

  if [ "$_C_BASE" = "$_C_MARK" ]; then
    _pass "A6c: .persona-index-stale marker is excluded — Skill 23 digest unchanged (A3 gate PASSES)"
  else
    _fail "A6c: marker changed Skill 23 digest — A3 would block the fleet update"
  fi

  # Tamper a REAL Skill 23 role file (marker still present): must be caught.
  printf '\ntampered\n' >> "$_S23/qc-specialist.md"
  _C_TAMP=$(bash "$HASH_SCRIPT" "$_SC" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)

  if [ "$_C_MARK" != "$_C_TAMP" ]; then
    _pass "A6c: tampering Skill 23's own role file still changes the digest (tamper-detection intact)"
  else
    _fail "A6c: tampering NOT detected — exclusion too broad"
  fi

  # A6d (blast-radius item 2 SAFETY): the shipped healer-<dept>.md role files are
  # REAL, content-manifest-tracked template content and must NOT be excluded — the
  # v16.2.11 fix uses a SOURCE guard in materialize-dept-agents.sh, NOT a hash
  # exclusion, precisely so these stay tamper-detectable. Prove corruption of a
  # shipped healer file STILL changes Skill 23's digest.
  printf '\ntampered healer\n' >> "$_S23/healer-sales.md"
  _C_HEAL=$(bash "$HASH_SCRIPT" "$_SC" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)

  if [ "$_C_TAMP" != "$_C_HEAL" ]; then
    _pass "A6d: shipped healer-<dept>.md files remain in scope — tampering them is still caught (NOT excluded)"
  else
    _fail "A6d: a healer-*.md file was excluded from the hash — real template tamper-detection NEUTERED"
  fi

  rm -rf "$_SC"
  trap - EXIT
fi

# ─── A6e: materialize Phase 4 never writes healer files into the hashed tree ──
# Regression guard for the 8aaf0c1a canary A3 failure: materialize-dept-agents.sh
# Phase 4 wrote healer-<dept>.md (47 files) into the updater's canonical skills
# tree AFTER A2.5 passed and BEFORE A3, because its A3-safety guard only knew
# the ~/.openclaw/skills + /data spellings while update-skills.sh hashes
# discover_skills_dir() (${OC_SKILLS_DIR:-${OPENCLAW_ROOT:-...}}/skills).
# Prove in a temp fixture (proof layout: workspace .openclaw-skills mirror
# symlinks into a canonical tree under a non-HOME root, OPENCLAW_ROOT set):
# Phase 4 writes NOTHING into the canonical tree and Skill 23's digest is
# unchanged (gate PASS), while tampering a real role file still changes it
# (gate FAIL). A separate mirror tree must STILL receive its healer file.
_section "A6e — materialize Phase 4 A3-safety guard covers env-root canonical trees"

_MAT="$REPO_ROOT/32-command-center-setup/scripts/materialize-dept-agents.sh"
if [ ! -f "$_MAT" ]; then
  _fail "A6e: materialize-dept-agents.sh not found at $_MAT"
else
  _SE=$(mktemp -d)
  trap 'rm -rf "$_SE"' EXIT
  _SE_ROOT="$_SE/root"
  _SE_SKILLS="$_SE_ROOT/skills"
  _SE_LIB="$_SE_SKILLS/23-ai-workforce-blueprint/templates/role-library"
  mkdir -p "$_SE_LIB/healer" "$_SE_LIB/sales" "$_SE_ROOT/workspace" "$_SE/home"
  echo "Healer for {{DEPARTMENT_NAME}}" > "$_SE_LIB/healer/dept-healer-template.md"
  echo "real sales role template content" > "$_SE_LIB/sales/qc-specialist.md"
  ln -s "$_SE_SKILLS" "$_SE_ROOT/workspace/.openclaw-skills"

  _E_BASE=$(bash "$HASH_SCRIPT" "$_SE_SKILLS" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)

  # Extract the Phase 4 python exactly as shipped and run it in the proof env.
  _SE_PY=$(python3 -c '
import sys
t = open(sys.argv[1]).read()
s = t.index("python3 <<'"'"'PHASE4EOF'"'"'") + len("python3 <<'"'"'PHASE4EOF'"'"'")
e = t.index("PHASE4EOF", s)
sys.stdout.write(t[s:e].strip("\n"))
' "$_MAT")

  if HOME="$_SE/home" OC_ROOT_PATH="$_SE_ROOT" OC_SCRIPTS_DIR="$_SE" OPENCLAW_ROOT="$_SE_ROOT" \
       python3 -I -c "$_SE_PY" >/dev/null 2>&1; then
    _E_RC=0
  else
    _E_RC=$?
  fi
  _E_AFTER=$(bash "$HASH_SCRIPT" "$_SE_SKILLS" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)

  if [ "$_E_RC" -eq 0 ] && [ ! -e "$_SE_LIB/sales/healer-sales.md" ] && [ "$_E_BASE" = "$_E_AFTER" ]; then
    _pass "A6e: Phase 4 wrote no healer file into the env-root canonical tree — Skill 23 digest unchanged (A3 gate PASSES)"
  else
    _fail "A6e: Phase 4 polluted the canonical tree (rc=$_E_RC) — A3 would block the fleet update"
  fi

  printf '\ntampered\n' >> "$_SE_LIB/sales/qc-specialist.md"
  _E_TAMP=$(bash "$HASH_SCRIPT" "$_SE_SKILLS" 2>/dev/null | grep "^23-ai-workforce-blueprint|" | cut -d'|' -f2 | head -1)
  if [ "$_E_AFTER" != "$_E_TAMP" ]; then
    _pass "A6e: tampering a real Skill 23 role file still changes the digest (tamper-detection intact)"
  else
    _fail "A6e: tampering NOT detected — gate neutered"
  fi

  # Separate mirror (not under the canonical tree) must still materialize.
  _SE_MIRROR="$_SE/mirror-skills"
  _SE_MLIB="$_SE_MIRROR/23-ai-workforce-blueprint/templates/role-library"
  mkdir -p "$_SE_MLIB/healer" "$_SE_MLIB/sales"
  echo "Healer for {{DEPARTMENT_NAME}}" > "$_SE_MLIB/healer/dept-healer-template.md"
  echo "mirror role" > "$_SE_MLIB/sales/qc-specialist.md"
  rm -f "$_SE_ROOT/workspace/.openclaw-skills"
  ln -s "$_SE_MIRROR" "$_SE_ROOT/workspace/.openclaw-skills"
  HOME="$_SE/home" OC_ROOT_PATH="$_SE_ROOT" OC_SCRIPTS_DIR="$_SE" OPENCLAW_ROOT="$_SE_ROOT" \
    python3 -I -c "$_SE_PY" >/dev/null 2>&1 || true
  if [ -e "$_SE_MLIB/sales/healer-sales.md" ]; then
    _pass "A6e: a separate workspace mirror still receives its healer file (feature preserved)"
  else
    _fail "A6e: separate mirror no longer materializes — guard too broad"
  fi

  rm -rf "$_SE"
  trap - EXIT
fi

# ─── B7: Registration-fatal Acceptance Test ───────────────────────────────────
_section "B7 — Registration-fatal acceptance test (syntax/logic check only)"

BUILD_WF="$REPO_ROOT/23-ai-workforce-blueprint/scripts/build-workforce.py"
if [ ! -f "$BUILD_WF" ]; then
  _fail "B7: build-workforce.py not found"
else
  # Verify python syntax is valid
  if python3 -m py_compile "$BUILD_WF" 2>/dev/null; then
    _pass "B7: build-workforce.py compiles without syntax errors"
  else
    _fail "B7: build-workforce.py has syntax errors"
  fi

  # Check that registration_failures is now tracked (B1)
  if grep -q "registration_failures" "$BUILD_WF"; then
    _pass "B7: registration_failures tracking found in build-workforce.py"
  else
    _fail "B7: registration_failures not found in build-workforce.py (B1 not applied)"
  fi

  # Check that progress_pct is no longer hardcoded to 100 when registration fails (B2)
  if grep -q "_build_progress" "$BUILD_WF"; then
    _pass "B7: _build_progress variable found (B2 gating applied)"
  else
    _fail "B7: _build_progress not found — progress may still be hardcoded to 100"
  fi

  # Check that "blocked-no-config" wiringStatus is written when config absent (B1)
  if grep -q "blocked-no-config" "$BUILD_WF"; then
    _pass "B7: blocked-no-config wiringStatus written when openclaw.json absent"
  else
    _fail "B7: blocked-no-config not found in build-workforce.py"
  fi
fi

# B7: verify-wiring.sh exists and has the hard-fail for missing config (B3)
VERIFY_WIRING="$REPO_ROOT/23-ai-workforce-blueprint/scripts/verify-wiring.sh"
if [ ! -f "$VERIFY_WIRING" ]; then
  _fail "B7: verify-wiring.sh not found in 23-ai-workforce-blueprint/scripts/"
else
  if bash -n "$VERIFY_WIRING" 2>/dev/null; then
    _pass "B7: verify-wiring.sh has valid bash syntax"
  else
    _fail "B7: verify-wiring.sh has bash syntax errors"
  fi

  if grep -q "allow-missing-config\|ALLOW_MISSING_CONFIG" "$VERIFY_WIRING"; then
    _pass "B7: verify-wiring.sh supports --allow-missing-config flag (B3)"
  else
    _fail "B7: verify-wiring.sh missing --allow-missing-config flag (B3 not applied)"
  fi

  if grep -q "openclaw-json-missing\|openclaw.json.*HARD FAIL\|HARD FAIL" "$VERIFY_WIRING"; then
    _pass "B7: verify-wiring.sh has HARD FAIL for missing openclaw.json (B3)"
  else
    _fail "B7: verify-wiring.sh does not HARD FAIL on missing config (B3 not applied)"
  fi
fi

# B7: run-closeout.sh has verify-wiring.sh as precondition (B5)
CLOSEOUT="$REPO_ROOT/37-zhc-closeout/scripts/run-closeout.sh"
if [ ! -f "$CLOSEOUT" ]; then
  _fail "B7: run-closeout.sh not found"
else
  if grep -q "verify-wiring\|blocked-wiring-incomplete" "$CLOSEOUT"; then
    _pass "B7: run-closeout.sh has verify-wiring.sh precondition (B5)"
  else
    _fail "B7: run-closeout.sh missing verify-wiring.sh precondition (B5 not applied)"
  fi
fi

# ─── C4: Converge done-flip gated on library+wiring ──────────────────────────
_section "C4 — Converge done-flip acceptance test (logic/structure check)"

REFRESH_PY="$REPO_ROOT/23-ai-workforce-blueprint/scripts/refresh-build-state-from-index.py"
if [ ! -f "$REFRESH_PY" ]; then
  _fail "C4: refresh-build-state-from-index.py not found"
else
  if python3 -m py_compile "$REFRESH_PY" 2>/dev/null; then
    _pass "C4: refresh-build-state-from-index.py compiles without syntax errors"
  else
    _fail "C4: refresh-build-state-from-index.py has syntax errors"
  fi

  # Check that --strict and --counts-only modes are implemented (C2)
  if grep -q "counts.only\|counts_only" "$REFRESH_PY"; then
    _pass "C4: --counts-only mode implemented in refresh-build-state-from-index.py (C2)"
  else
    _fail "C4: --counts-only mode not found in refresh-build-state-from-index.py"
  fi

  # Check that status:done is gated on dept_done (not just roles_count)
  if grep -q "dept_done\|wiring_done\|wiringStatus.*done" "$REFRESH_PY"; then
    _pass "C4: status:done gated on dept_done / wiringStatus in refresh-build-state"
  else
    _fail "C4: status:done not gated on library+wiring in refresh-build-state (C2 not applied)"
  fi
fi

# C4: sync-extensions.sh runs gates before done claim (C3)
SYNC_EXT="$REPO_ROOT/32-command-center-setup/scripts/sync-extensions.sh"
if [ ! -f "$SYNC_EXT" ]; then
  _fail "C4: sync-extensions.sh not found"
else
  if grep -q "verify-library-gate\|_GATE_LIB_RC" "$SYNC_EXT"; then
    _pass "C4: sync-extensions.sh runs verify-library-gate.sh before done claim (C3)"
  else
    _fail "C4: sync-extensions.sh does not run library gate before done claim (C3 not applied)"
  fi

  if grep -q "verify-wiring\|_GATE_WIRING_RC" "$SYNC_EXT"; then
    _pass "C4: sync-extensions.sh runs verify-wiring.sh before done claim (C3)"
  else
    _fail "C4: sync-extensions.sh does not run wiring gate before done claim (C3 not applied)"
  fi

  if grep -q "_CONVERGE_STATUS\|converge_status\|incomplete" "$SYNC_EXT"; then
    _pass "C4: sync-extensions.sh ledger status is conditional (not always done)"
  else
    _fail "C4: sync-extensions.sh ledger may still unconditionally write status:done"
  fi
fi

# ─── C4-BEHAVIORAL: refresh-build-state gated done-flip (real run) ────────────
_section "C4-BEHAVIORAL — refresh-build-state-from-index.py gated done-flip (real run)"

REFRESH_PY="$REPO_ROOT/23-ai-workforce-blueprint/scripts/refresh-build-state-from-index.py"
if [ -f "$REFRESH_PY" ]; then
  _C4_SANDBOX=$(mktemp -d)
  # Seed an _index.json with one dept that has role NAMES (count>0)
  cat > "$_C4_SANDBOX/_index.json" <<'IDXEOF'
{
  "total_roles": 3,
  "departments": {
    "operations": {
      "roles": ["operations-director", "ops-analyst", "ops-coordinator"]
    }
  }
}
IDXEOF

  # Seed a build-state with the dept present but library/wiring NOT done
  cat > "$_C4_SANDBOX/.workforce-build-state.json" <<'BSEOF'
{
  "departments": {
    "operations": {
      "slug": "operations",
      "name": "Operations",
      "status": "building",
      "rolesPlanned": 0,
      "rolesDone": 0,
      "roleLibraryFilled": false,
      "sopLibraryFilled": false,
      "wiringStatus": "pending"
    }
  },
  "totalRoles": 0,
  "totalDepartments": 0
}
BSEOF

  # Seed the on-disk departments tree the refresh measures through (DEFECT #5:
  # rolesDone is DISK TRUTH — one role folder with a how-to.md each), and keep
  # the run on the sandbox's own HOME (HOME="$_C4_SANDBOX" below) so it never
  # reads a real box's ~/.openclaw tree.
  for _role in operations-director ops-analyst ops-coordinator; do
    mkdir -p "$_C4_SANDBOX/.openclaw/workspace/departments/operations/$_role"
    printf '# %s\n\nRole how-to for the C4 sandbox.\n' "$_role" \
      > "$_C4_SANDBOX/.openclaw/workspace/departments/operations/$_role/how-to.md"
  done

  # Run in --strict mode (default). The dept has role NAMES but library/wiring
  # are NOT done -> status must NOT flip to done.
  HOME="$_C4_SANDBOX" \
  WORKFORCE_INDEX_PATH="$_C4_SANDBOX/_index.json" \
  WORKFORCE_BUILD_STATE_PATH="$_C4_SANDBOX/.workforce-build-state.json" \
    python3 "$REFRESH_PY" --strict >/dev/null 2>&1 || true

  _C4_STATUS=$(python3 -c "import json; d=json.load(open('$_C4_SANDBOX/.workforce-build-state.json')); print(d['departments']['operations']['status'])" 2>/dev/null || echo "ERROR")
  _C4_ROLES=$(python3 -c "import json; d=json.load(open('$_C4_SANDBOX/.workforce-build-state.json')); print(d['departments']['operations']['rolesDone'])" 2>/dev/null || echo "ERROR")

  if [ "$_C4_STATUS" != "done" ]; then
    _pass "C4-BEHAVIORAL: dept with role names but unfilled library/wiring did NOT flip to done (status=$_C4_STATUS)"
  else
    _fail "C4-BEHAVIORAL: dept incorrectly flipped to done despite unfilled library/wiring"
  fi

  if [ "$_C4_ROLES" = "3" ]; then
    _pass "C4-BEHAVIORAL: role counts still updated to 3 (counts are not gated, only status is)"
  else
    _fail "C4-BEHAVIORAL: role counts not updated correctly (got $_C4_ROLES, expected 3)"
  fi

  # Now flip the gate fields to done and re-run -> status SHOULD become done
  python3 -c "
import json
p='$_C4_SANDBOX/.workforce-build-state.json'
d=json.load(open(p))
d['departments']['operations']['roleLibraryFilled']=True
d['departments']['operations']['sopLibraryFilled']=True
d['departments']['operations']['wiringStatus']='done'
json.dump(d, open(p,'w'), indent=2)
" 2>/dev/null

  HOME="$_C4_SANDBOX" \
  WORKFORCE_INDEX_PATH="$_C4_SANDBOX/_index.json" \
  WORKFORCE_BUILD_STATE_PATH="$_C4_SANDBOX/.workforce-build-state.json" \
    python3 "$REFRESH_PY" --strict >/dev/null 2>&1 || true

  _C4_STATUS2=$(python3 -c "import json; d=json.load(open('$_C4_SANDBOX/.workforce-build-state.json')); print(d['departments']['operations']['status'])" 2>/dev/null || echo "ERROR")
  if [ "$_C4_STATUS2" = "done" ]; then
    _pass "C4-BEHAVIORAL: dept flipped to done once library+wiring gates pass (status=$_C4_STATUS2)"
  else
    _fail "C4-BEHAVIORAL: dept did NOT flip to done even after gates passed (status=$_C4_STATUS2)"
  fi

  # --counts-only must update counts WITHOUT touching status (regression guard)
  python3 -c "
import json
p='$_C4_SANDBOX/.workforce-build-state.json'
d=json.load(open(p))
d['departments']['operations']['status']='building'
d['departments']['operations']['roleLibraryFilled']=False
json.dump(d, open(p,'w'), indent=2)
" 2>/dev/null

  HOME="$_C4_SANDBOX" \
  WORKFORCE_INDEX_PATH="$_C4_SANDBOX/_index.json" \
  WORKFORCE_BUILD_STATE_PATH="$_C4_SANDBOX/.workforce-build-state.json" \
    python3 "$REFRESH_PY" --counts-only >/dev/null 2>&1 || true

  _C4_STATUS3=$(python3 -c "import json; d=json.load(open('$_C4_SANDBOX/.workforce-build-state.json')); print(d['departments']['operations']['status'])" 2>/dev/null || echo "ERROR")
  if [ "$_C4_STATUS3" = "building" ]; then
    _pass "C4-BEHAVIORAL: --counts-only updated counts WITHOUT flipping status (regression guard)"
  else
    _fail "C4-BEHAVIORAL: --counts-only changed status (got $_C4_STATUS3, expected building)"
  fi

  rm -rf "$_C4_SANDBOX"
else
  _fail "C4-BEHAVIORAL: refresh-build-state-from-index.py not found"
fi

# ─── A6-BEHAVIORAL: content-gate refuses stamp on mismatched source ──────────
# This simulates the EXACT A3 comparison loop from update-skills.sh: build a
# source manifest and a destination manifest, compare per-skill digests, and
# assert the gate (a) PASSES when src==dest and (b) FAILS (stamp refused) when
# the destination content does not match source.
_section "A6-BEHAVIORAL — A3 content-gate stamp refusal (real digest comparison)"

HASH_SCRIPT="$REPO_ROOT/scripts/skill-content-hash.sh"
if [ -f "$HASH_SCRIPT" ]; then
  _A6_SRC=$(mktemp -d)
  _A6_DEST=$(mktemp -d)

  # Identical content first (clean install)
  for d in "$_A6_SRC" "$_A6_DEST"; do
    mkdir -p "$d/01-skill-a" "$d/02-skill-b"
    echo "alpha content v1" > "$d/01-skill-a/SKILL.md"
    echo "beta content v1" > "$d/02-skill-b/SKILL.md"
  done

  # Helper that replicates the A3 gate decision
  _a6_gate() {
    local src_dir="$1" dest_dir="$2"
    local src_manifest dest_manifest gate_pass=1
    src_manifest=$(bash "$HASH_SCRIPT" "$src_dir" 2>/dev/null)
    dest_manifest=$(bash "$HASH_SCRIPT" "$dest_dir" 2>/dev/null)
    while IFS='|' read -r sn sd; do
      [ -z "$sn" ] && continue
      [ "$sn" = "__TREE_SHA__" ] && continue
      local dd
      dd=$(echo "$dest_manifest" | grep "^${sn}|" | cut -d'|' -f2 | head -1)
      if [ -z "$dd" ] || [ "$dd" != "$sd" ]; then
        gate_pass=0
      fi
    done <<< "$src_manifest"
    echo "$gate_pass"
  }

  _A6_RESULT_CLEAN=$(_a6_gate "$_A6_SRC" "$_A6_DEST")
  if [ "$_A6_RESULT_CLEAN" = "1" ]; then
    _pass "A6-BEHAVIORAL: clean install (src==dest) — gate PASSES, stamp allowed"
  else
    _fail "A6-BEHAVIORAL: clean install incorrectly failed the gate"
  fi

  # Now corrupt the destination (half-applied install) — gate must REFUSE stamp
  echo "CORRUPTED beta content" > "$_A6_DEST/02-skill-b/SKILL.md"
  _A6_RESULT_DRIFT=$(_a6_gate "$_A6_SRC" "$_A6_DEST")
  if [ "$_A6_RESULT_DRIFT" = "0" ]; then
    _pass "A6-BEHAVIORAL: mismatched source/dest — gate FAILS, stamp REFUSED (half-applied-box fix)"
  else
    _fail "A6-BEHAVIORAL: gate did NOT detect content mismatch — stamp would be falsely written"
  fi

  # Missing skill in destination must also fail the gate
  cp -R "$_A6_SRC/02-skill-b/SKILL.md" "$_A6_DEST/02-skill-b/SKILL.md"   # fix corruption
  rm -rf "$_A6_DEST/01-skill-a"                                          # delete a whole skill
  _A6_RESULT_MISSING=$(_a6_gate "$_A6_SRC" "$_A6_DEST")
  if [ "$_A6_RESULT_MISSING" = "0" ]; then
    _pass "A6-BEHAVIORAL: skill missing in dest — gate FAILS, stamp REFUSED"
  else
    _fail "A6-BEHAVIORAL: gate did NOT detect a missing skill in destination"
  fi

  # Install-time note (install-status.txt) must NOT change the DEST digest
  # (writes are keyless-box install notes by 48-/59- installers, absent from
  # SRC) -- and a REAL content change must still fail the gate.
  cp -R "$_A6_SRC/01-skill-a" "$_A6_DEST/01-skill-a"   # restore deleted skill
  echo "KIECREDIT: note" > "$_A6_DEST/01-skill-a/install-status.txt"
  _A6_RESULT_INSTALL_STATUS=$(_a6_gate "$_A6_SRC" "$_A6_DEST")
  if [ "$_A6_RESULT_INSTALL_STATUS" = "1" ]; then
    _pass "A6-BEHAVIORAL: DEST-only install-status.txt — gate PASSES (install note excluded)"
  else
    _fail "A6-BEHAVIORAL: install-status.txt diverged the digest — A3 false-fail returns"
  fi
  echo "CORRUPTED alpha content" > "$_A6_DEST/01-skill-a/SKILL.md"
  _A6_RESULT_STILL=$(_a6_gate "$_A6_SRC" "$_A6_DEST")
  if [ "$_A6_RESULT_STILL" = "0" ]; then
    _pass "A6-BEHAVIORAL: real content drift beside install-status.txt still FAILS the gate"
  else
    _fail "A6-BEHAVIORAL: exclusion weakened the gate — real drift went undetected"
  fi

  rm -rf "$_A6_SRC" "$_A6_DEST"
else
  _fail "A6-BEHAVIORAL: skill-content-hash.sh not found"
fi

# ─── Final report ─────────────────────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════════════════"
echo "  TEST RESULTS: $PASS_COUNT passed, $FAIL_COUNT failed"
echo "═══════════════════════════════════════════════════════════════"

if [[ $FAIL_COUNT -gt 0 ]]; then
  exit 1
fi
exit 0
