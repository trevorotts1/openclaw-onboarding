#!/usr/bin/env bash
# tests/unit/master-files-selector.test.sh
#
# One shared master-files selector (lib-shared.sh find_master_files) used by
# both shell callers: get_or_create_master_files and skill 36's QC script
# (36-ghl-mcp-setup/qc-ghl-mcp-setup.sh). Both used to take the first fuzzy
# match (head -1), so a stale look-alike folder won over the live tree.
#
# Behaviour locked here:
#   1. Among matches, the folder holding bootstrap-references/ wins.
#   2. Two or more folders holding bootstrap-references/ is ambiguous: stdout
#      stays empty, stderr names every qualifying folder, exit 3.
#   3. One folder reached through overlapping roots counts once (never
#      self-ambiguous).
#   4. No match -> empty, exit 0. No qualifying folder -> first match wins.
#   5. Skill 36 QC calls the shared helper (no private locator copy): a real
#      fixture box PASSes the master-files check, an ambiguous box FAILS loudly
#      naming both folders, a box without lib-shared.sh FAILS loudly.
#
# Hermetic: synthetic HOME trees under mktemp only, no box, no network.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LIB="$ROOT/lib-shared.sh"
QC="$ROOT/36-ghl-mcp-setup/qc-ghl-mcp-setup.sh"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/master-files-selector.XXXXXX")"
trap 'rm -rf "$SANDBOX"' EXIT
ERRF="$SANDBOX/stderr.txt"

echo "=== master-files-selector.test.sh ==="

# run_find <home>: OUT = stdout, RC = exit code, ERRF = stderr
run_find() {
  OUT="$(HOME="$1" bash -c 'set -u; source "$1"; find_master_files' _ "$LIB" 2>"$ERRF")"
  RC=$?
  ERR="$(cat "$ERRF" 2>/dev/null || true)"
}

# --- 1. no match -----------------------------------------------------------
mkdir -p "$SANDBOX/h1"
run_find "$SANDBOX/h1"
if [ "$RC" -eq 0 ] && [ -z "$OUT" ]; then ok "no match -> empty, rc 0"; else bad "no match -> empty, rc 0 (rc=$RC out=$OUT)"; fi

# --- 2. prefer the folder holding bootstrap-references/ --------------------
mkdir -p "$SANDBOX/h2/Downloads/OpenClawMasterFiles" \
         "$SANDBOX/h2/clawd/openclaw-master-files/bootstrap-references"
run_find "$SANDBOX/h2"
if [ "$RC" -eq 0 ] && [ "$OUT" = "$SANDBOX/h2/clawd/openclaw-master-files" ]; then
  ok "stale first match loses to the folder holding bootstrap-references/"
else
  bad "stale first match loses to the folder holding bootstrap-references/ (rc=$RC out=$OUT)"
fi

# --- 3. overlapping roots never self-ambiguate -----------------------------
mkdir -p "$SANDBOX/h3/Downloads/openclaw-master-files/bootstrap-references"
run_find "$SANDBOX/h3"
if [ "$RC" -eq 0 ] && [ "$OUT" = "$SANDBOX/h3/Downloads/openclaw-master-files" ] && [ -z "$ERR" ]; then
  ok "one folder via overlapping roots counts once"
else
  bad "one folder via overlapping roots counts once (rc=$RC out=$OUT err=$ERR)"
fi

# --- 4. two qualifying folders: loud refusal naming both -------------------
mkdir -p "$SANDBOX/h4/Downloads/OpenClawMasterFiles/bootstrap-references" \
         "$SANDBOX/h4/clawd/openclaw-master-files/bootstrap-references"
run_find "$SANDBOX/h4"
if [ "$RC" -eq 3 ] && [ -z "$OUT" ] \
   && [[ "$ERR" == *"$SANDBOX/h4/Downloads/OpenClawMasterFiles"* ]] \
   && [[ "$ERR" == *"$SANDBOX/h4/clawd/openclaw-master-files"* ]]; then
  ok "two qualifying folders -> rc 3, stdout empty, both named on stderr"
else
  bad "two qualifying folders -> rc 3, stdout empty, both named on stderr (rc=$RC out=$OUT err=$ERR)"
fi

# --- 5. a folder name with spaces ------------------------------------------
mkdir -p "$SANDBOX/h5/Downloads/OpenClawMasterFiles" \
         "$SANDBOX/h5/clawd/OpenClaw Master Files/bootstrap-references"
run_find "$SANDBOX/h5"
if [ "$RC" -eq 0 ] && [ "$OUT" = "$SANDBOX/h5/clawd/OpenClaw Master Files" ]; then
  ok "folder name with spaces resolves through the selector"
else
  bad "folder name with spaces resolves through the selector (rc=$RC out=$OUT)"
fi

# --- 6. no qualifying folder: first match still wins -----------------------
mkdir -p "$SANDBOX/h6/Downloads/OpenClawMasterFiles" "$SANDBOX/h6/clawd/openclaw-master-files"
run_find "$SANDBOX/h6"
if [ "$RC" -eq 0 ] && [ "$OUT" = "$SANDBOX/h6/Downloads/OpenClawMasterFiles" ]; then
  ok "no bootstrap-references anywhere -> first match wins"
else
  bad "no bootstrap-references anywhere -> first match wins (rc=$RC out=$OUT)"
fi

# --- 7. skill 36 QC uses the shared helper, not a private locator ----------
if grep -q 'find_master_files' "$QC"; then
  ok "qc-ghl-mcp-setup.sh calls find_master_files"
else
  bad "qc-ghl-mcp-setup.sh calls find_master_files"
fi
if grep -q 'openclaw\*master\*file' "$QC"; then
  bad "qc-ghl-mcp-setup.sh still carries a private fuzzy locator copy"
else
  ok "qc-ghl-mcp-setup.sh carries no private fuzzy locator copy"
fi

# --- 8. skill 36 QC in a synthetic box -------------------------------------
build_box() { # $1 = fixture home
  local h="$1"
  mkdir -p "$h/.openclaw/skills" "$h/.openclaw/platform" "$h/.openclaw/workspace" "$h/Downloads" "$h/clawd"
  cp "$LIB" "$h/.openclaw/skills/lib-shared.sh"
  cp "$ROOT/platform/common.sh" "$h/.openclaw/platform/common.sh"
  cp -R "$ROOT/36-ghl-mcp-setup" "$h/.openclaw/skills/36-ghl-mcp-setup"
  mkdir -p "$h/.openclaw/skills/shared-utils"
  # Synthetic credentials stub: the QC exits after Section A with creds missing.
  printf '%s\n' 'ghl_creds_resolve() { export GHL_CREDS_STATUS=missing GHL_CREDS_NOTE="fixture: no creds"; }' \
    > "$h/.openclaw/skills/shared-utils/ghl-creds.sh"
}
run_qc() { # $1 = fixture home
  QCOUT="$(env -u OPENCLAW_PLATFORM -u OPENCLAW_ROOT -u OC_ROOT -u OC_CONFIG \
    -u MASTER_FILES_DIR -u OPENCLAW_MASTER_FILES_DIR -u OPENCLAW_WORKSPACE_PATH \
    -u OPENCLAW_WORKSPACE_ROOT -u OC_PERSISTENT_SCRIPTS_DIR \
    HOME="$1" bash "$1/.openclaw/skills/36-ghl-mcp-setup/qc-ghl-mcp-setup.sh" 2>&1)"
  QCRC=$?
}

# 8a. stale look-alike + real tree: PASS
Q1="$SANDBOX/q1"; build_box "$Q1"
mkdir -p "$Q1/Downloads/OpenClawMasterFiles" "$Q1/clawd/openclaw-master-files/bootstrap-references"
run_qc "$Q1"
if [ "$QCRC" -eq 0 ] && [[ "$QCOUT" == *"Master files folder located"* ]] && [[ "$QCOUT" != *"FAIL"* ]]; then
  ok "qc fixture: real bootstrap-references tree PASSes alongside a stale look-alike"
else
  bad "qc fixture: real bootstrap-references tree PASSes alongside a stale look-alike (rc=$QCRC)"
fi

# 8b. two qualifying trees: FAIL loudly naming both
Q2="$SANDBOX/q2"; build_box "$Q2"
mkdir -p "$Q2/Downloads/OpenClawMasterFiles/bootstrap-references" "$Q2/clawd/openclaw-master-files/bootstrap-references"
run_qc "$Q2"
if [ "$QCRC" -ne 0 ] && [[ "$QCOUT" == *"ambiguous"* ]] \
   && [[ "$QCOUT" == *"$Q2/Downloads/OpenClawMasterFiles"* ]] \
   && [[ "$QCOUT" == *"$Q2/clawd/openclaw-master-files"* ]]; then
  ok "qc fixture: two qualifying trees FAIL and name both folders"
else
  bad "qc fixture: two qualifying trees FAIL and name both folders (rc=$QCRC)"
fi

# 8c. lib-shared.sh missing: FAIL loudly, never a private fallback
Q3="$SANDBOX/q3"; build_box "$Q3"
rm -f "$Q3/.openclaw/skills/lib-shared.sh"
mkdir -p "$Q3/Downloads/openclaw-master-files"
run_qc "$Q3"
if [ "$QCRC" -ne 0 ] && [[ "$QCOUT" == *"find_master_files unavailable"* ]]; then
  ok "qc fixture: missing lib-shared.sh FAILS loudly"
else
  bad "qc fixture: missing lib-shared.sh FAILS loudly (rc=$QCRC)"
fi

echo ""
echo "RESULTS: $PASS passed, $FAIL failed"
[ "$FAIL" -gt 0 ] && exit 1
exit 0
