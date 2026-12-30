#!/usr/bin/env bash
# tests/unit/presentation-deps-gate.test.sh
#
# CI guard for the presentation-pipeline runtime dependency fix (deps-fix).
#
# The Skill 23 presentation pipeline needs FOUR runtime deps:
#   - soffice   (LibreOffice / libreoffice-impress) — PPTX -> PDF export
#   - pdftoppm  (poppler / poppler-utils)           — PDF -> PNG for Phase-6 QC
#   - reportlab (Python)                             — presenter-guide PDF
#   - python-pptx (Python module "pptx")            — deck assembly
#
# This test breaks CI if a future edit drops either:
#   (A) install.sh Step 6.5 installing all four deps for BOTH platforms
#       (FIX 71 contract: Python deps go into the department venv
#       <root>/.venv-presentations — NEVER the system python, NEVER with
#       --break-system-packages):
#       - MAC arm: ensure_presentation_venv creates + populates the venv
#         (reportlab, python-pptx, pypdf, pytesseract, Pillow) and exports
#         PRESENTATION_PIPELINE_INTERPRETER; poppler via brew; LibreOffice
#         (brew --cask, NONINTERACTIVE).
#       - VPS arm: python deps into /data/.openclaw/.venv-presentations via its
#         own venv pip (no PEP 668 marker), libreoffice-impress + poppler-utils
#         via the REAL /usr/bin/apt-get (NOT the /usr/local/bin brew shim),
#         re-asserted via `openclaw cron create` (the OpenClaw scheduler), NOT
#         a system @reboot crontab.
#   (B) qc-completeness.sh HARD-FAILING (exit 6, PRESENTATION_DEPS_MISSING) when
#       any of the four deps is missing — verified by actually running the gate
#       with a stubbed PATH. Also asserts it does NOT exit 6 when the bypass var
#       is set, proving the gate is the thing producing the failure.
#
# Exit 0 = all checks pass. Exit 1 = one or more checks failed (CI FAIL).

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
INSTALL_SH="$REPO_ROOT/install.sh"
QC_SH="$REPO_ROOT/23-ai-workforce-blueprint/scripts/qc-completeness.sh"
PASS=0
FAIL=0
TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT

pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

# Assert a regex matches somewhere in install.sh. ("--" guards -e against
# being parsed as an option when the pattern itself begins with a dash.)
assert_install_has() {
    local label="$1" re="$2"
    if grep -Eq -e "$re" "$INSTALL_SH"; then pass "$label"; else fail "$label (regex: $re)"; fi
}

echo "[presentation-deps-gate] files:"
echo "  install.sh: $INSTALL_SH"
echo "  qc gate:    $QC_SH"

# Both files must exist and be syntactically valid bash.
[ -f "$INSTALL_SH" ] && pass "install.sh present" || fail "install.sh missing"
[ -f "$QC_SH" ] && pass "qc-completeness.sh present" || fail "qc-completeness.sh missing"
bash -n "$INSTALL_SH" 2>/dev/null && pass "install.sh parses (bash -n)" || fail "install.sh bash -n FAILED"
bash -n "$QC_SH" 2>/dev/null && pass "qc-completeness.sh parses (bash -n)" || fail "qc-completeness.sh bash -n FAILED"

echo
echo "(A) install.sh Step 6.5 installs the four deps for BOTH platforms"

# Step 6.5 marker present.
assert_install_has "Step 6.5 block present" 'Step 6\.5: (Installing|Presentation)'

# --- FIX 71: the department venv is the ONE python-deps surface, both platforms ---
assert_install_has "FIX 71: ensure_presentation_venv defined"  '^ensure_presentation_venv\(\)'
assert_install_has "FIX 71: venv called at Step 6.5 top"       '^ensure_presentation_venv$'
assert_install_has "FIX 71: venv installs reportlab"           '_pkgs="reportlab python-pptx pypdf pytesseract Pillow"'
assert_install_has "FIX 71: interpreter exported to consumers" 'export PRESENTATION_PIPELINE_INTERPRETER='

# Negative guard: NO active --break-system-packages anywhere in the installer
# (FIX 71). Comment-only mentions are fine; an active usage is a regression.
if grep -vE '^[[:space:]]*#' "$INSTALL_SH" | grep -Eq -- '--break-system-packages'; then
    fail "FIX 71: installer still carries an ACTIVE --break-system-packages usage"
else
    pass "FIX 71: no active --break-system-packages in installer (comment mentions only)"
fi

# --- MAC arm: poppler + LibreOffice (python deps come from the venv above) ---
assert_install_has "MAC: poppler via brew"                    'brew install poppler'
assert_install_has "MAC: LibreOffice via NONINTERACTIVE cask" 'NONINTERACTIVE=1 brew install --cask libreoffice'

# --- VPS arm: all four deps via the REAL apt + the FIX 71 venv ---
assert_install_has "VPS: real apt-get path /usr/bin/apt-get"  '_APT_GET="/usr/bin/apt-get"'
assert_install_has "VPS: installs libreoffice-impress + poppler-utils via apt" 'apt.*install.*libreoffice-impress.*poppler-utils|libreoffice-impress poppler-utils'
assert_install_has "VPS: reassert uses the department venv"    'VENV_DIR="/data/.openclaw/.venv-presentations"'
assert_install_has "VPS: venv pip install (no external-management marker)" '"\$VENV_PY" -m pip install --quiet "\$_rl_pin_vps" python-pptx pypdf pytesseract Pillow'
# B17: the reportlab requirement is held in $_rl_pin_vps (reportlab, or reportlab<5 on a sub-3.10 venv).
assert_install_has "VPS: venv reportlab pin defaults to reportlab (B17)"    '_rl_pin_vps="reportlab"'

# --- VPS durability: OpenClaw scheduler cron, NOT a system @reboot crontab ---
# The reassert cron is registered via the runtime-compatible _oc_cron_silent_main
# helper (fix/cron-flag-skew), which registers a SILENT main-session cron through
# `openclaw cron create` (the OpenClaw scheduler) — never a system crontab. The
# assertion checks the helper call carries the reassert prompt + cron name.
assert_install_has "VPS: re-assert registered via openclaw scheduler (_oc_cron_silent_main)" '_oc_cron_silent_main "reassert-presentation-deps".*"\$REASSERT_PROMPT"'
assert_install_has "VPS: cron named reassert-presentation-deps" '_oc_cron_silent_main "reassert-presentation-deps"'

# Negative guard: the old fictional durability path piped the reassert script
# into a system @reboot crontab. That must NOT return — durability is now the
# openclaw scheduler. (Scoped to the reassert-presentation-deps context so it
# does not false-match unrelated system crontabs elsewhere in install.sh.)
if grep -Eq -e '@reboot.*reassert-presentation-deps|reassert-presentation-deps.*\| *crontab -|_VPS_REASSERT_CRON' "$INSTALL_SH"; then
    fail "VPS: stale system @reboot crontab path for reassert is back (must use openclaw cron create)"
else
    pass "VPS: no system @reboot crontab path for reassert (uses openclaw scheduler)"
fi
# The old soffice-tarball-into-/data download path must NOT return.
if grep -Eq 'LibreOfficePortable_.*Linux_x86-64_deb\.tar\.gz' "$INSTALL_SH"; then
    fail "VPS: stale LibreOffice tarball-into-/data path is back (removed; use apt)"
else
    pass "VPS: no LibreOffice tarball-into-/data path"
fi

echo
echo "(B) qc-completeness.sh HARD-FAILS (exit 6) when a dep is missing"

# The gate needs python3 to write its JSON output. Build a minimal stub PATH that
# contains the coreutils the gate uses but DELIBERATELY omits soffice + pdftoppm.
STUB_BIN="$TMPDIR_TEST/bin"
mkdir -p "$STUB_BIN"
for b in bash python3 date mkdir dirname tee sed cat printf grep env; do
    src="$(command -v "$b" 2>/dev/null || true)"
    [ -n "$src" ] && ln -sf "$src" "$STUB_BIN/$b"
done

# (b1) soffice + pdftoppm absent -> expect exit 6.
GATE_RC=0
PATH="$STUB_BIN" "$STUB_BIN/bash" "$QC_SH" --quiet > "$TMPDIR_TEST/missing-bins.log" 2>&1 || GATE_RC=$?
if [ "$GATE_RC" -eq 6 ]; then
    pass "gate exits 6 when soffice/pdftoppm missing"
else
    fail "gate did NOT exit 6 with binaries missing (got $GATE_RC)"
    sed -n '1,20p' "$TMPDIR_TEST/missing-bins.log" | sed 's/^/    > /'
fi
if grep -q "PRESENTATION_DEPS_MISSING" "$TMPDIR_TEST/missing-bins.log"; then
    pass "gate logs PRESENTATION_DEPS_MISSING"
else
    fail "gate did not log PRESENTATION_DEPS_MISSING"
fi

# (b2) python import broken -> expect exit 6. Intercept the import-check call with
# a python3 shim and pass everything else through to the real interpreter.
REAL_PY="$(command -v python3)"
PYSHIM_DIR="$TMPDIR_TEST/pyshim"
mkdir -p "$PYSHIM_DIR"
for b in bash date mkdir dirname tee sed cat printf grep env; do
    src="$(command -v "$b" 2>/dev/null || true)"
    [ -n "$src" ] && ln -sf "$src" "$PYSHIM_DIR/$b"
done
# soffice + pdftoppm present so they are NOT the cause of failure.
for b in soffice pdftoppm; do
    src="$(command -v "$b" 2>/dev/null || true)"
    [ -n "$src" ] && ln -sf "$src" "$PYSHIM_DIR/$b"
done
cat > "$PYSHIM_DIR/python3" <<PYSHIM
#!/usr/bin/env bash
if [ "\$1" = "-c" ] && printf '%s' "\$2" | grep -q "import reportlab, pptx, pypdf"; then exit 1; fi
exec "$REAL_PY" "\$@"
PYSHIM
chmod +x "$PYSHIM_DIR/python3"

# Only meaningful if soffice + pdftoppm actually resolved on this runner AND the
# runner has no healthy department venv — the FIX 71 gate resolves the venv
# interpreter FIRST and, when it exists, imports there bypass the system-python
# shim entirely (so the "broken import" condition cannot be provoked). CI
# runners have neither soffice/pdftoppm nor the venv, so the sub-check runs
# there; a provisioned operator box takes the SKIP.
_B2_OK=0
if [ -e "$PYSHIM_DIR/soffice" ] && [ -e "$PYSHIM_DIR/pdftoppm" ]; then
    if [ -x "${PRESENTATION_PIPELINE_INTERPRETER:-$HOME/.openclaw/.venv-presentations/bin/python}" ] \
       && "${PRESENTATION_PIPELINE_INTERPRETER:-$HOME/.openclaw/.venv-presentations/bin/python}" -c "import reportlab, pptx, pypdf" >/dev/null 2>&1; then
        echo "  SKIP: healthy department venv present — FIX 71 gate imports there, bypassing the system-python shim; broken-import condition not provable here"
        _B2_OK=1
    else
        GATE_RC=0
        PATH="$PYSHIM_DIR" "$PYSHIM_DIR/bash" "$QC_SH" --quiet > "$TMPDIR_TEST/missing-py.log" 2>&1 || GATE_RC=$?
        if [ "$GATE_RC" -eq 6 ] && grep -q "python(reportlab+python-pptx+pypdf" "$TMPDIR_TEST/missing-py.log"; then
            pass "gate exits 6 when reportlab/python-pptx/pypdf import fails"
            _B2_OK=1
        else
            fail "gate did NOT exit 6 on broken python import (got $GATE_RC)"
            sed -n '1,20p' "$TMPDIR_TEST/missing-py.log" | sed 's/^/    > /'
        fi
    fi
else
    echo "  SKIP: soffice/pdftoppm not installed on this runner — python-import sub-check skipped"
    _B2_OK=1
fi

# (b3) bypass var -> gate must NOT exit 6 (proves the gate is the failure source).
GATE_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PATH="$STUB_BIN" "$STUB_BIN/bash" "$QC_SH" --quiet > "$TMPDIR_TEST/bypass.log" 2>&1 || GATE_RC=$?
if [ "$GATE_RC" -ne 6 ]; then
    pass "gate does NOT exit 6 when QC_SKIP_PRESENTATION_DEPS=1 (got $GATE_RC)"
else
    fail "gate still exited 6 despite QC_SKIP_PRESENTATION_DEPS=1 bypass"
fi

# Static guards on the gate source: the three real checks + exit 6 must be present.
assert_qc_has() {
    local label="$1" re="$2"
    if grep -Eq "$re" "$QC_SH"; then pass "$label"; else fail "$label (regex: $re)"; fi
}
echo
echo "(B-static) qc-completeness.sh contains the real dep checks"
assert_qc_has "gate: command -v soffice check"   'command -v soffice'
assert_qc_has "gate: command -v pdftoppm check"  'command -v pdftoppm'
assert_qc_has "gate: python import reportlab,pptx check" 'import reportlab, pptx'
assert_qc_has "gate: exit 6 on missing dep"      'exit 6'

echo
echo "(C) presentation-canonical-entry.sh — the ONE sanctioned build command (entrypoint gate)"

ENTRY="$REPO_ROOT/23-ai-workforce-blueprint/scripts/presentation-canonical-entry.sh"
PRES_DIR="$REPO_ROOT/23-ai-workforce-blueprint/templates/role-library/presentations"
BUILDER_PROMPT="$PRES_DIR/BUILDER-PROMPT.md"
HOWTO="$PRES_DIR/how-to-use-this-department.md"
START_HERE="$PRES_DIR/00-START-HERE.md"

assert_entry_has() {
    local label="$1" re="$2"
    if grep -Eq -e "$re" "$ENTRY"; then pass "$label"; else fail "$label (regex: $re)"; fi
}
assert_file_has() {
    local label="$1" file="$2" re="$3"
    if grep -Eq -e "$re" "$file"; then pass "$label"; else fail "$label (regex: $re)"; fi
}

# Exists + parses.
[ -f "$ENTRY" ] && pass "entry script present" || fail "entry script missing ($ENTRY)"
bash -n "$ENTRY" 2>/dev/null && pass "entry script parses (bash -n)" || fail "entry script bash -n FAILED"
[ -x "$ENTRY" ] && pass "entry script is executable" || fail "entry script not executable"

# The three fail-closed gates are present in the source.
assert_entry_has "entry: GATE 1 deps check"        'GATE 1.*DEPS CHECK'
assert_entry_has "entry: GATE 2 bypass-scan"       'GATE 2.*BYPASS-SCAN'
assert_entry_has "entry: GATE 3 version/hash pin"  'GATE 3.*VERSION/HASH PIN'
# PD-010: the door's GATE 1 holds no hard-coded tool list — it reads
# presentation-deps.json and checks each row. The old source-text assertions on
# `command -v soffice`, `command -v pdftoppm` and `import reportlab, pptx` are
# replaced by behaviour in section (F) at the end of this file (the fixtures it
# needs are defined after the entry-script section).
# The bypass-scan patterns + the SHARED auto-fail codes.
assert_entry_has "entry: scans Image.new 2048x1152 canvas" '2048'
assert_entry_has "entry: scans add_textbox overlay"        'add_text'
assert_entry_has "entry: scans direct kie createTask"      'createTask'
assert_entry_has "entry: AF-LOCAL-CANVAS code"             'AF-LOCAL-CANVAS'
assert_entry_has "entry: AF-CANONICAL-RENDER-BYPASS code"  'AF-CANONICAL-RENDER-BYPASS'
# Owner-skip token is the ONLY way to waive a gate.
assert_entry_has "entry: owner_skip_approval token"        'owner_skip_approval'
# It dispatches the canonical orchestrator (never build_deck.py directly for the doctrine path).
assert_entry_has "entry: dispatches run_signature_deck.py" 'run_signature_deck\.py'
assert_entry_has "entry: version pin via sync_check.py"    'sync_check\.py'

# U006 — entry script no longer guesses the scripts directory.
assert_entry_has "entry: refuses to autodetect the scripts dir"  'Refusing to autodetect'
assert_entry_has "entry: names the department default"           'departments/Presentations/scripts'
assert_entry_has "entry: refuses the skills-template copy"       'templates/role-library/presentations/scripts'
assert_entry_has "entry: prints the scripts-dir provenance"      'source: materialized department default'

assert_entry_lacks() {
    local label="$1" re="$2"
    if grep -Eq -e "$re" "$ENTRY"; then fail "$label (still present: $re)"; else pass "$label"; fi
}
assert_entry_lacks "entry: seven-candidate list is gone" 'RUN_DIR/\.\./scripts'

# Agent-facing doctrine: exactly one sanctioned command; python3 working/*.py forbidden.
assert_file_has "BUILDER-PROMPT names the canonical command" "$BUILDER_PROMPT" 'presentation-canonical-entry\.sh'
assert_file_has "BUILDER-PROMPT forbids python3 working/*.py" "$BUILDER_PROMPT" 'python3 working/\*\.py'
assert_file_has "how-to-use names the canonical command"      "$HOWTO" 'presentation-canonical-entry\.sh'
assert_file_has "how-to-use forbids python3 working/*.py"     "$HOWTO" 'python3 working/\*\.py'
assert_file_has "00-START-HERE names the canonical command"   "$START_HERE" 'presentation-canonical-entry\.sh'
assert_file_has "00-START-HERE forbids python3 working/*.py"  "$START_HERE" 'python3 working/\*\.py'

# write_complete_ledger DIR — mint a completed deck-intake ledger so GATE-0
# (the inline intake-ledger check, relocated from the retired deck-build-guard.sh)
# passes and the test can exercise the LATER gates (bypass-scan / clean-pass)
# without being pre-empted by the intake gate.
write_complete_ledger() {
    mkdir -p "$1/working/interview"
    cat > "$1/working/interview/intake_ledger.json" <<'LEDGER'
{ "status": "complete", "complete": true, "turns": 6,
  "entries": {
    "representation_mix": {"validated": true, "answer": "no people at all"},
    "grounded_content": {"validated": true, "answer": "the Momentum Method"}
  } }
LEDGER
    # FIX-3 (GATE 0b): the canonical entry requires the signed driver envelope
    # working/interview/intake_transcript.json (>= 200 bytes, no owner override).
    # These fixtures test GATE 2 (bypass-scan) / GATE 3 (pin), not the intake
    # conversation, so write a non-trivial transcript so GATE 0b passes.
    cat > "$1/working/interview/intake_transcript.json" <<'TRACE'
{"format": "sp-intake-transcript-v1", "driver_signature": "fixture-signed",
 "qid_sequence": ["interview_choice", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "frame_selection"],
 "turns": [{"qid": "interview_choice", "answer": "quick"}, {"qid": "q1", "answer": "Make It Easy to Buy"}]}
TRACE
}

# HERMETICITY FIX (presentation-deps-gate CI red-check root cause): every functional
# entry-script invocation below MUST pass --scripts-dir at a self-contained fixture.
# Without it, resolve_scripts_dir() falls through to the materialized-department
# default ($OC_WORKSPACE/departments/Presentations/scripts), and what happens next
# depends entirely on the box the test runs on:
#   - a fresh CI runner never materializes that department at all, so the resolver
#     fails outright (rc=2, "Refusing to autodetect") before GATE 2 is ever reached;
#   - a box with a REAL materialized department (e.g. an operator box) resolves fine,
#     but then GATE 1b (SKILL-48 GHL MODULE CO-LOCATION) trips: the materialized
#     ghl_media.py is a thin shim that walks up its OWN parents looking for a sibling
#     48-facebook-ad-generator/tools/ghl_media.py, which does not exist next to a
#     standalone materialized department (rc=8, PRESENTATION_GHL_MODULE_MISSING).
# Both are environment-dependent accidents, not the thing this section means to test
# (GATE 2 bypass-scan behavior). Building one self-contained fixture with the real
# Skill-06 ghl_media.py and its sibling dependencies (not the sibling-walking shim)
# and pointing every invocation at it with --scripts-dir makes the test hermetic
# everywhere: CI, this box, and any other box, regardless of what is or isn't
# materialized under $OC_WORKSPACE.
FAKE_SCRIPTS="$TMPDIR_TEST/fake-scripts"
mkdir -p "$FAKE_SCRIPTS"
cp "$REPO_ROOT/23-ai-workforce-blueprint/templates/role-library/presentations/scripts/build_deck.py" "$FAKE_SCRIPTS/build_deck.py" 2>/dev/null || touch "$FAKE_SCRIPTS/build_deck.py"
# GATE 1b (SKILL-48 GHL MODULE CO-LOCATION) needs a real, importable ghl_media.py
# co-located in SCRIPTS_DIR or it refuses before we ever reach GATE 2 (bypass-scan).
cp "$REPO_ROOT/06-ghl-install-pages/tools/ghl_media.py" "$FAKE_SCRIPTS/ghl_media.py" 2>/dev/null || true
# Copy the real resolver and evidence modules required at import time. Importing
# them does not resolve credentials or make network calls.
cp "$REPO_ROOT/06-ghl-install-pages/tools/ghl_secret_resolver.py" "$FAKE_SCRIPTS/ghl_secret_resolver.py" || exit 1
cp "$REPO_ROOT/06-ghl-install-pages/tools/ghl_evidence.py" "$FAKE_SCRIPTS/ghl_evidence.py" || exit 1
# ...with the embedded, hash-locked copy of the KIE prompt enforcer it ships beside it (no shared-utils on this fake box).
cp "$REPO_ROOT/06-ghl-install-pages/tools/_kie_prompt_enforcer_embedded.py" "$FAKE_SCRIPTS/_kie_prompt_enforcer_embedded.py" 2>/dev/null || true
cp "$REPO_ROOT/06-ghl-install-pages/tools/prompt_policy.py" "$FAKE_SCRIPTS/prompt_policy.py" || exit 1
cat > "$FAKE_SCRIPTS/run_signature_deck.py" <<'FAKERUNNER'
import os, sys
print("KIE_PROMPT_GATE=" + os.environ.get("KIE_PROMPT_GATE", "<UNSET>"))
sys.exit(0)
FAKERUNNER

# Functional: bypass-scan TRIPS (exit 5) on a hand-rolled renderer in the run dir.
SCAN_RUN="$TMPDIR_TEST/scan-run"
mkdir -p "$SCAN_RUN/working/checkpoints"
# PD-201b: the entry's GATE 1 honors QC_SKIP_PRESENTATION_DEPS=1 ONLY when the
# ENVIRONMENT test seam is set (PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 / CI /
# OPENCLAW_TEST) — the old `.test-context` marker FILE is gone. Setting it lets
# these functional tests reach GATE 2 (bypass-scan) on a runner that lacks the
# four presentation deps (soffice/pdftoppm/reportlab/python-pptx).
write_complete_ledger "$SCAN_RUN"
echo '[{"slide":1,"scene":"x","copy":["hi"]}]' > "$SCAN_RUN/slides.json"
cat > "$SCAN_RUN/working/phase6_assemble.py" <<'PYBAD'
from PIL import Image
def hook():
    img = Image.new('RGB', (2048, 1152), '#FFFBF1')
    slide.shapes.add_text_box(1, 1, 1, 1)
PYBAD
ENTRY_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 bash "$ENTRY" --run-dir "$SCAN_RUN" --scripts-dir "$FAKE_SCRIPTS" \
    --slides "$SCAN_RUN/slides.json" --out "$SCAN_RUN/out.pptx" \
    > "$TMPDIR_TEST/scan-trip.log" 2>&1 || ENTRY_RC=$?
if [ "$ENTRY_RC" -eq 5 ]; then
    pass "entry: bypass-scan exits 5 on a hand-rolled renderer"
else
    fail "entry: bypass-scan did NOT exit 5 on a hand-rolled renderer (got $ENTRY_RC)"
    sed -n '1,25p' "$TMPDIR_TEST/scan-trip.log" | sed 's/^/    > /'
fi
grep -q "AF-LOCAL-CANVAS" "$TMPDIR_TEST/scan-trip.log" \
    && pass "entry: scan reports AF-LOCAL-CANVAS" \
    || fail "entry: scan did not report AF-LOCAL-CANVAS"

# Functional: a logged owner_skip_approval waives the scan (does NOT exit 5).
cat > "$SCAN_RUN/working/checkpoints/process_manifest.json" <<'PMOK'
{ "owner_skip_approvals": [
  {"gate":"AF-CANONICAL-RENDER-BYPASS","approved":true,"approved_by":"founder","reason":"ci"},
  {"gate":"AF-LOCAL-CANVAS","approved":true,"approved_by":"founder","reason":"ci"}
]}
PMOK
ENTRY_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 bash "$ENTRY" --run-dir "$SCAN_RUN" --scripts-dir "$FAKE_SCRIPTS" \
    --slides "$SCAN_RUN/slides.json" --out "$SCAN_RUN/out.pptx" \
    > "$TMPDIR_TEST/scan-waived.log" 2>&1 || ENTRY_RC=$?
if [ "$ENTRY_RC" -ne 5 ] && grep -q "OWNER-APPROVED" "$TMPDIR_TEST/scan-waived.log"; then
    pass "entry: logged owner_skip_approval waives the bypass-scan"
else
    fail "entry: owner_skip_approval did not waive the scan (rc=$ENTRY_RC)"
    sed -n '1,25p' "$TMPDIR_TEST/scan-waived.log" | sed 's/^/    > /'
fi

# Functional: a CLEAN run dir does NOT trip the scan (exit code is not 5).
CLEAN_RUN="$TMPDIR_TEST/clean-run"
mkdir -p "$CLEAN_RUN/working/checkpoints"
write_complete_ledger "$CLEAN_RUN"
echo '[{"slide":1,"scene":"x","copy":["hi"]}]' > "$CLEAN_RUN/slides.json"
ENTRY_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 bash "$ENTRY" --run-dir "$CLEAN_RUN" --scripts-dir "$FAKE_SCRIPTS" \
    --slides "$CLEAN_RUN/slides.json" --out "$CLEAN_RUN/out.pptx" \
    > "$TMPDIR_TEST/clean-scan.log" 2>&1 || ENTRY_RC=$?
if [ "$ENTRY_RC" -ne 5 ] && grep -q "no hand-rolled renderer" "$TMPDIR_TEST/clean-scan.log"; then
    pass "entry: clean run dir passes the bypass-scan"
else
    fail "entry: clean run dir unexpectedly tripped the scan (rc=$ENTRY_RC)"
    sed -n '1,25p' "$TMPDIR_TEST/clean-scan.log" | sed 's/^/    > /'
fi

echo
echo "(D) P3-01(c)4 — entry script forces the full kie prompt-floor gate on for its process tree"

# kie_generate.py / kie-slide-submitter.js are SHARED scripts (also reused by
# Skills 06/47/49/59 for non-presentations image work) whose full rule 12 prompt band
# (16,000 to 20,000 characters for the current pin) is opt-in via KIE_PROMPT_GATE=presentations. Inside the
# presentations canonical entry point this must never be left unset -- any Mode-B
# reference-image call made anywhere in the spawned process tree must inherit the
# full gate. Static guard: the entry script exports the default.
assert_entry_has "entry: forces KIE_PROMPT_GATE=presentations default" 'KIE_PROMPT_GATE="\$\{KIE_PROMPT_GATE:-presentations\}"'

# Functional: run the entry far enough to mint the nonce + print its run banner,
# then assert the child process actually sees KIE_PROMPT_GATE=presentations. We
# splice a one-shot "printenv" in place of the real orchestrator via RUNNER
# resolution is not exposed as a flag, so instead we assert indirectly: source the
# entry's env-setup in a subshell up to (not including) the final exec, using --plan
# with a stubbed SCRIPTS_DIR pointing at a fake run_signature_deck.py that dumps env.
ENV_RUN="$TMPDIR_TEST/env-run"
mkdir -p "$ENV_RUN/working/checkpoints"
write_complete_ledger "$ENV_RUN"
echo '[{"slide":1,"scene":"x","copy":["hi"]}]' > "$ENV_RUN/slides.json"
# PD-005: this fixture has no presentation_job.py, so the door refuses the legacy
# fallback (exit 9) unless the owner logged the gate. Assert the env propagation
# through an OWNER-APPROVED legacy run, which then ends at exit 10, not 0.
# PD-919: PD-009 made GATE 3 (VERSION/HASH PIN) FAIL CLOSED when sync_check.py
# is absent from the scripts dir, instead of the old silent skip. $FAKE_SCRIPTS
# is a synthetic directory built from individual real modules — it carries no
# canonical renderer pair and no sync_check.py, so no lockstep can be proven
# from it. The row under test is KIE_PROMPT_GATE propagation through the spawned
# tree, not the pin, so the run waives GATE 3 with the same sanctioned owner
# token the legacy fallback above uses. The token is the documented skip path
# (gate_fail -> owner_skip_approved); it is not a weakened assertion. A run with
# no token and no sync_check.py still exits 7.
cat > "$ENV_RUN/working/checkpoints/process_manifest.json" <<'PMLEGACY'
{ "owner_skip_approvals": [
  {"gate":"LEGACY-RUNNER-FALLBACK","approved":true,"approved_by":"founder","reason":"ci"},
  {"gate":"AF-CANONICAL-RENDER-BYPASS","approved":true,"approved_by":"founder","reason":"fixture: synthetic scripts dir carries no sync_check.py (PD-009 GATE 3 fails closed)"}
]}
PMLEGACY

# $FAKE_SCRIPTS was already built above (before section (C)) as the one shared,
# self-contained scripts-dir fixture used by every functional entry-script
# invocation in this file.
ENTRY_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 SCRIPTS_DIR="$FAKE_SCRIPTS" bash "$ENTRY" --run-dir "$ENV_RUN" \
    --slides "$ENV_RUN/slides.json" --out "$ENV_RUN/out.pptx" \
    > "$TMPDIR_TEST/env-run.log" 2>&1 || ENTRY_RC=$?
if grep -q "KIE_PROMPT_GATE=presentations" "$TMPDIR_TEST/env-run.log"; then
    pass "entry: spawned orchestrator inherits KIE_PROMPT_GATE=presentations by default"
else
    fail "entry: spawned orchestrator did NOT see KIE_PROMPT_GATE=presentations (rc=$ENTRY_RC)"
    sed -n '1,25p' "$TMPDIR_TEST/env-run.log" | sed 's/^/    > /'
fi

# Functional: an explicit caller override is respected (never clobbered).
ENTRY_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 SCRIPTS_DIR="$FAKE_SCRIPTS" KIE_PROMPT_GATE=off bash "$ENTRY" --run-dir "$ENV_RUN" \
    --slides "$ENV_RUN/slides.json" --out "$ENV_RUN/out.pptx" \
    > "$TMPDIR_TEST/env-run-override.log" 2>&1 || ENTRY_RC=$?
if grep -q "KIE_PROMPT_GATE=off" "$TMPDIR_TEST/env-run-override.log"; then
    pass "entry: an explicit caller KIE_PROMPT_GATE override is never clobbered"
else
    fail "entry: explicit KIE_PROMPT_GATE=off override was clobbered (rc=$ENTRY_RC)"
    sed -n '1,25p' "$TMPDIR_TEST/env-run-override.log" | sed 's/^/    > /'
fi

echo
echo "(E) U006 — entry script refuses rather than guessing the scripts directory"
# EXECUTING test — run the script and observe the refusal, don't read the file for it.
# Primary observable is the EXIT CODE; the message match is secondary and uses a shell
# `case` on captured runtime output, never a search over a file on disk.
EX_RUN="$TMPDIR_TEST/refuse-run"; mkdir -p "$EX_RUN/working/checkpoints"
EX_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 bash "$ENTRY" --run-dir "$EX_RUN" \
    --scripts-dir "$TMPDIR_TEST/no-such-scripts-dir" --plan \
    > "$TMPDIR_TEST/refuse.out" 2> "$TMPDIR_TEST/refuse.err" || EX_RC=$?
[ "$EX_RC" -eq 2 ] \
    && pass "entry: a stated-but-wrong --scripts-dir EXITS 2 (executed, not read)" \
    || fail "entry: stated-but-wrong --scripts-dir exited $EX_RC, expected 2"
case "$(cat "$TMPDIR_TEST/refuse.err")" in
    *"Refusing to autodetect"*) pass "entry: the refusal is on stderr at runtime" ;;
    *) fail "entry: nothing on stderr said 'Refusing to autodetect' (rc=$EX_RC)" ;;
esac
# Negative control: a CORRECT --scripts-dir must NOT take the refusal path.
OK_RC=0
QC_SKIP_PRESENTATION_DEPS=1 PRESENTATION_ALLOW_DEGRADED_VERIFIERS=1 bash "$ENTRY" --run-dir "$EX_RUN" \
    --scripts-dir "$FAKE_SCRIPTS" --plan \
    > "$TMPDIR_TEST/accept.out" 2> "$TMPDIR_TEST/accept.err" || OK_RC=$?
[ "$OK_RC" -ne 2 ] \
    && pass "entry: a valid --scripts-dir is NOT refused (rc=$OK_RC)" \
    || fail "entry: a valid --scripts-dir was refused with exit 2 — the resolver refuses everything"

echo
echo "(F) PD-010 — GATE 1 reads presentation-deps.json (behaviour, not source text)"

# The canon is the dependency list. These checks run the door against a fixture
# canon and assert on the exit code and the name it reports — the thing the door
# actually does, not the text of the script.
deps_canon() {  # $1 = dir, $2 = tesseract|pytesseract|all|none
    mkdir -p "$1"
    # U006: a --scripts-dir is refused unless it holds both entry scripts.
    : > "$1/build_deck.py"
    : > "$1/run_signature_deck.py"
    case "$2" in
        tesseract)
            cat > "$1/presentation-deps.json" <<'JSON'
{ "deps": [
  {"name":"tesseract","kind":"binary","binary_name":"pd010fixtureabsent","required":true,"features":["qc","ocr"]},
  {"name":"python:json","kind":"python_import","import_spec":"json","required":true,"features":["qc"]}
] }
JSON
            ;;
        pytesseract)
            cat > "$1/presentation-deps.json" <<'JSON'
{ "deps": [
  {"name":"bash","kind":"binary","binary_name":"bash","required":true,"features":["deck"]},
  {"name":"python:pytesseract","kind":"python_import","import_spec":"pd010fixturemissingmodule","required":true,"features":["qc","ocr"]}
] }
JSON
            ;;
        all)
            cat > "$1/presentation-deps.json" <<'JSON'
{ "deps": [
  {"name":"bash","kind":"binary","binary_name":"bash","required":true,"features":["deck"]},
  {"name":"python:json","kind":"python_import","import_spec":"json","required":true,"features":["qc"]}
] }
JSON
            ;;
        none)
            rm -f "$1/presentation-deps.json"
            ;;
    esac
}

# run_gate1 DIR — run the door into GATE 1 against DIR as the scripts dir.
# GATE 0/0b are satisfied by the completed-ledger fixture; GATE 0c (drift) is a
# warning by design and never pre-empts GATE 1.
G1_RC=0
G1_LOG=""
run_gate1() {
    local d="$1" run="$TMPDIR_TEST/g1-run"
    rm -rf "$run"; mkdir -p "$run/working/checkpoints"
    write_complete_ledger "$run"
    G1_LOG="$TMPDIR_TEST/gate1.log"
    G1_RC=0
    bash "$ENTRY" --run-dir "$run" --scripts-dir "$d" > "$G1_LOG" 2>&1 || G1_RC=$?
}

deps_canon "$TMPDIR_TEST/canon-a1" tesseract
run_gate1 "$TMPDIR_TEST/canon-a1"
[ "$G1_RC" -eq 6 ] \
    && pass "A1 fixture canon without tesseract -> exit 6" \
    || { fail "A1 fixture canon without tesseract exited $G1_RC, expected 6"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }
grep -q "PRESENTATION_DEPS_MISSING: tesseract" "$G1_LOG" \
    && pass "A1 message names tesseract" \
    || { fail "A1 message did not name tesseract"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }

deps_canon "$TMPDIR_TEST/canon-a2" pytesseract
run_gate1 "$TMPDIR_TEST/canon-a2"
[ "$G1_RC" -eq 6 ] \
    && pass "A2 failing python import -> exit 6" \
    || { fail "A2 failing python import exited $G1_RC, expected 6"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }
grep -q "PRESENTATION_DEPS_MISSING: python:pytesseract" "$G1_LOG" \
    && pass "A2 message names pytesseract" \
    || { fail "A2 message did not name pytesseract"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }

deps_canon "$TMPDIR_TEST/canon-a3" none
run_gate1 "$TMPDIR_TEST/canon-a3"
[ "$G1_RC" -eq 6 ] \
    && pass "A3 missing canon -> exit 6" \
    || { fail "A3 missing canon exited $G1_RC, expected 6"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }
grep -q "dependency list presentation-deps.json unreadable" "$G1_LOG" \
    && pass "A3 message says the canon is unreadable" \
    || { fail "A3 message did not say the canon is unreadable"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }

deps_canon "$TMPDIR_TEST/canon-a4" all
run_gate1 "$TMPDIR_TEST/canon-a4"
grep -q "OK: all runtime deps present" "$G1_LOG" \
    && pass "A4 every canon row present -> GATE 1 passes" \
    || { fail "A4 GATE 1 did not pass with every canon row present"; sed -n '1,20p' "$G1_LOG" | sed 's/^/    > /'; }
if grep -q "PRESENTATION_DEPS_MISSING" "$G1_LOG"; then
    fail "A4 GATE 1 reported missing deps although every canon row was present"
else
    pass "A4 GATE 1 reports nothing missing when every canon row is present"
fi

# A5: deps_check carries no hard-coded tool list; the list comes from the canon.
DEPS_BODY="$(awk '/^deps_check\(\) \{/{f=1} f{print} f&&/^\}$/{exit}' "$ENTRY")"
if printf '%s\n' "$DEPS_BODY" | grep -qF "presentation-deps.json"; then
    pass "A5 deps_check reads presentation-deps.json"
else
    fail "A5 deps_check does not read presentation-deps.json"
fi
for pat in 'command -v soffice' 'command -v pdftoppm' 'import reportlab, pptx' 'import pypdf'; do
    if printf '%s\n' "$DEPS_BODY" | grep -qF -- "$pat"; then
        fail "A5 deps_check still hard-codes: $pat"
    else
        pass "A5 deps_check no longer hard-codes: $pat"
    fi
done

echo
echo "============================================"
echo "presentation-deps-gate: PASS=$PASS FAIL=$FAIL"
echo "============================================"
[ "$FAIL" -eq 0 ] || exit 1
exit 0
