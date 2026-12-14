#!/usr/bin/env bash
# tests/unit/angela-b11-bash4-fresh-mac.test.sh
# ─────────────────────────────────────────────────────────────────────────────
# Regression lock for ANGELA B11 (13 Dec 2026 order) — "Command Center
# bootstrap fails on a fresh Mac: no bash 4+ for atomic-deploy.sh at Step 15c".
#
# Root cause (measured on Angela's fresh Mac): install.sh Step 15c invokes
# 32-command-center-setup/scripts/run-full-install.sh, whose fresh deploy
# (cc_fresh_deploy_atomic, phase 6) requires bash 4+ to run CC's
# scripts/atomic-deploy.sh. A fresh Mac ships only /bin/bash 3.2 and nothing
# in the install path ever installed a newer bash, so _cc_resolve_bash4
# failed and the bootstrap died with:
#   [ERROR] phase=6 (fresh): no bash 4+ available to run .../atomic-deploy.sh
#
# Required behavior:
#   * when no bash 4+ exists, the installer runs `brew install bash`
#     (Homebrew is already present by Step 15c) and retries resolution —
#     in BOTH the fresh path (cc_fresh_deploy_atomic) and the update-only
#     tier-2 path of run-full-install.sh;
#   * install.sh's Step 15c bootstrap (bootstrap_command_center_shell and
#     _bccs_resume) ensures bash 4+ BEFORE invoking run-full-install.sh;
#   * if bash 4+ still cannot be obtained (no brew / brew failed / caller
#     opted out via CC_BASH_SKIP_BREW=1), the failure stays LOUD and names
#     the remedy (`brew install bash`) — never a silent legacy fallback,
#     never a bare `npm run build`;
#   * CC_BASH_SKIP_BREW=1 disables the auto-install entirely (no brew call).
#
# Executes the REAL _cc_resolve_bash4 / _cc_brew_install_bash /
# _cc_ensure_bash4 / cc_fresh_deploy_atomic extracted from
# run-full-install.sh against a fake brew + fake bash5, plus static wiring
# assertions on install.sh. Fully offline/hermetic (mktemp sandbox).
# Exit 0 = all pass, 1 = failure. bash 3.2-safe: no assoc arrays, no mapfile.
# ─────────────────────────────────────────────────────────────────────────────

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RFI="$REPO_ROOT/32-command-center-setup/scripts/run-full-install.sh"
INSTALL_SH="$REPO_ROOT/install.sh"

PASS=0
FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== angela-b11-bash4-fresh-mac.test.sh (B11) ==="

[ -f "$RFI" ] || { echo "  FAIL: required file not found: $RFI"; exit 1; }
[ -f "$INSTALL_SH" ] || { echo "  FAIL: required file not found: $INSTALL_SH"; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "  FAIL: python3 not on PATH"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# ── Extract the REAL bash4 machinery from run-full-install.sh ────────────────
EXTRACT_RC=0
EXTRACTED="$(python3 - "$RFI" <<'INNERPY'
import re, sys
s = open(sys.argv[1]).read()
def fn(name):
    i = s.find(name + "() {")
    if i < 0:
        sys.stderr.write("could not find %s in run-full-install.sh\n" % name)
        sys.exit(3)
    m = re.search(r"^\}$", s[i:], re.M)
    if m is None:
        sys.stderr.write("could not find the closing } of %s\n" % name)
        sys.exit(3)
    return s[i:i + m.end()]
names = ("_cc_resolve_bash4", "_cc_brew_install_bash", "_cc_ensure_bash4",
         "cc_fresh_deploy_atomic")
out = "\n\n".join(fn(n) for n in names)
for need in names:
    if need + "() {" not in out:
        sys.stderr.write("extracted block missing %s\n" % need)
        sys.exit(3)
sys.stdout.write(out)
INNERPY
)" || EXTRACT_RC=$?

if [ "$EXTRACT_RC" -ne 0 ] || [ -z "$EXTRACTED" ]; then
  fail "could not extract bash4 helpers from run-full-install.sh (B11 fix absent or structure changed?)"
  echo ""; echo "  RESULT: $PASS passed, $FAIL failed"; exit 1
fi
pass "extracted the live _cc_resolve_bash4 + _cc_brew_install_bash + _cc_ensure_bash4 + cc_fresh_deploy_atomic from run-full-install.sh"

# ── Harness ──────────────────────────────────────────────────────────────────
DASHBOARD_DIR="$WORK/cc-checkout"
FAKE_BASH4_DIR="$WORK/fake-bash4"
mkdir -p "$DASHBOARD_DIR/scripts" "$WORK/bin" "$FAKE_BASH4_DIR"
DASHBOARD_PORT=4000
CC_PM2_NAME="blackceo-command-center"
LOG_FILE="$WORK/install.log"
: > "$LOG_FILE"

# Real log() in run-full-install.sh:227-230 writes to $LOG_FILE *and* stdout.
# The stub MUST mirror both legs: a file-only stub hid the captured-stdout
# contamination bug (WARN line became part of $bash4 -> rc 127). Do not revert.
log() {
  printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" >> "$LOG_FILE"
  printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2"
}
cc_reconcile_pm2_names() { return 0; }   # pm2 fixture churn is not this test's subject

printf '%s\n' "$EXTRACTED" > "$WORK/fn.sh"
# shellcheck disable=SC1090
. "$WORK/fn.sh" || { fail "extracted functions failed to source"; echo ""; echo "  RESULT: $PASS passed, $FAIL failed"; exit 1; }

# Fake bash 5: answers the resolver's version probe with "5"; otherwise
# records its argv (proves atomic-deploy ran under it) and exits STUB_AD_RC.
cat > "$WORK/fake-bash5" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  *BASH_VERSINFO*) echo 5 ;;
  *) printf '%s\n' "$*" > "$STUB_ARGS_FILE"; printf 'RAN\n' >> "$STUB_ARGS_FILE"; exit "${STUB_AD_RC:-0}" ;;
esac
STUB
chmod +x "$WORK/fake-bash5"
export STUB_ARGS_FILE="$WORK/atomic.args"
export FAKE_BASH_TEMPLATE="$WORK/fake-bash5"
export FAKE_BASH4_DIR="$FAKE_BASH4_DIR"
export FAKE_BREW_LOG="$WORK/brew.calls"

# Fake brew: records argv; `brew install bash` drops the fake bash5 where the
# resolver looks for it (simulating /opt/homebrew/bin/bash appearing).
cat > "$WORK/bin/brew" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${FAKE_BREW_LOG:-/dev/null}"
case "$*" in
  *"install bash"*)
    mkdir -p "$FAKE_BASH4_DIR"
    cp "$FAKE_BASH_TEMPLATE" "$FAKE_BASH4_DIR/bash"
    chmod +x "$FAKE_BASH4_DIR/bash"
    ;;
esac
exit 0
STUB
chmod +x "$WORK/bin/brew"
export PATH="$WORK/bin:$PATH"

# Fake atomic-deploy.sh at the path the real helper looks for.
cat > "$DASHBOARD_DIR/scripts/atomic-deploy.sh" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" > "$STUB_ARGS_FILE"
printf 'RAN\n' >> "$STUB_ARGS_FILE"
exit "${STUB_AD_RC:-0}"
STUB
chmod +x "$DASHBOARD_DIR/scripts/atomic-deploy.sh"

# A npm on PATH that records any invocation: proves no legacy build runs.
cat > "$WORK/bin/npm" <<'STUB'
#!/usr/bin/env bash
printf 'npm %s\n' "$*" >> "$WORK/npm.calls"
exit 0
STUB
chmod +x "$WORK/bin/npm"

# Fresh-Mac simulation: resolver candidates point only at paths that do not
# exist yet (no /opt/homebrew/bin/bash, no PATH bash5).
FRESH_CANDIDATES="$FAKE_BASH4_DIR/bash /nonexistent/bash"

reset_logs() { : > "$LOG_FILE"; : > "$WORK/brew.calls"; : > "$WORK/npm.calls"; rm -f "$STUB_ARGS_FILE" "$FAKE_BASH4_DIR/bash"; }

# ── D1. Fresh Mac + brew present: installs bash, atomic runs GREEN ───────────
reset_logs
rc="$( ( export _CC_BASH4_CANDIDATES="$FRESH_CANDIDATES" _CC_BREW="$WORK/bin/brew" STUB_AD_RC=0; unset CC_BASH_SKIP_BREW; cc_fresh_deploy_atomic ) >/dev/null 2>&1; echo $? )"
[ "$rc" = "0" ] && pass "fresh Mac (no bash4) + brew: helper succeeds after installing bash" \
  || fail "fresh Mac + brew: helper rc $rc (expected 0)"
grep -q "install bash" "$WORK/brew.calls" \
  && pass "brew was invoked as 'brew install bash'" \
  || fail "brew install bash never ran on the fresh-Mac path"
grep -q "RAN" "$STUB_ARGS_FILE" 2>/dev/null \
  && pass "atomic-deploy.sh actually ran (under the installed bash)" \
  || fail "atomic-deploy.sh never ran on the fresh-Mac path"
[ -s "$WORK/npm.calls" ] && fail "fresh path fell back to a bare npm build" \
  || pass "fresh path never falls back to npm run build"

# ── D1b. _cc_ensure_bash4 captured stdout is EXACTLY one executable path ────
# Regression lock for QC FAIL on 9466bbb: real log() prints to stdout, so a
# WARN emitted inside _cc_brew_install_bash polluted $(_cc_ensure_bash4).
reset_logs
got="$( ( export _CC_BASH4_CANDIDATES="$FRESH_CANDIDATES" _CC_BREW="$WORK/bin/brew"; unset CC_BASH_SKIP_BREW; _cc_ensure_bash4 ) 2>/dev/null )"
[ -x "$got" ] \
  && pass "_cc_ensure_bash4 stdout is a single executable path (no log contamination)" \
  || fail "_cc_ensure_bash4 stdout not one executable path: [$got]"
case "$got" in
  *$'\n'*) fail "_cc_ensure_bash4 stdout contains a newline (log line leaked): [$got]" ;;
  *) pass "_cc_ensure_bash4 stdout is single-line" ;;
esac

# ── D2. Fresh Mac + no brew: loud failure naming the remedy, no legacy build ─
reset_logs
rc="$( ( export _CC_BASH4_CANDIDATES="$FRESH_CANDIDATES" _CC_BREW=/nonexistent/brew STUB_AD_RC=0; unset CC_BASH_SKIP_BREW; cc_fresh_deploy_atomic ) >/dev/null 2>&1; echo $? )"
[ "$rc" = "1" ] && pass "fresh Mac + no brew: helper fails loudly (rc 1)" \
  || fail "fresh Mac + no brew: helper rc $rc (expected 1)"
grep -q "brew install bash" "$LOG_FILE" \
  && pass "no-brew failure names the remedy (brew install bash) in the log" \
  || fail "no-brew failure log does not name 'brew install bash'"
[ -s "$STUB_ARGS_FILE" ] && fail "atomic-deploy ran without bash 4+" \
  || pass "atomic-deploy never ran without bash 4+"
[ -s "$WORK/npm.calls" ] && fail "no-brew path fell back to a bare npm build" \
  || pass "no-brew path never falls back to npm run build"

# ── D3. CC_BASH_SKIP_BREW=1: brew never attempted, still loud ────────────────
reset_logs
rc="$( ( export _CC_BASH4_CANDIDATES="$FRESH_CANDIDATES" _CC_BREW="$WORK/bin/brew" CC_BASH_SKIP_BREW=1 STUB_AD_RC=0; cc_fresh_deploy_atomic ) >/dev/null 2>&1; echo $? )"
[ "$rc" = "1" ] && pass "CC_BASH_SKIP_BREW=1 + no bash4: helper fails (rc 1)" \
  || fail "CC_BASH_SKIP_BREW=1: helper rc $rc (expected 1)"
[ -s "$WORK/brew.calls" ] && fail "brew was invoked despite CC_BASH_SKIP_BREW=1" \
  || pass "brew never invoked when CC_BASH_SKIP_BREW=1"
grep -q "brew install bash" "$LOG_FILE" \
  && pass "skip-brew failure still names the remedy in the log" \
  || fail "skip-brew failure log does not name 'brew install bash'"

# ── D4. bash4 already present: no brew call at all ───────────────────────────
reset_logs
cp "$FAKE_BASH_TEMPLATE" "$FAKE_BASH4_DIR/bash"; chmod +x "$FAKE_BASH4_DIR/bash"
rc="$( ( export _CC_BASH4_CANDIDATES="$FRESH_CANDIDATES" _CC_BREW="$WORK/bin/brew" STUB_AD_RC=0; unset CC_BASH_SKIP_BREW; cc_fresh_deploy_atomic ) >/dev/null 2>&1; echo $? )"
[ "$rc" = "0" ] && pass "bash4 already present: helper succeeds" \
  || fail "bash4 present: helper rc $rc (expected 0)"
[ -s "$WORK/brew.calls" ] && fail "brew invoked even though bash4 already existed" \
  || pass "brew not invoked when bash4 already exists"

# ── Static wiring: run-full-install.sh tier-2 + fresh error text ─────────────
grep -q '_cc_ensure_bash4() {' "$RFI" \
  && pass "run-full-install.sh defines _cc_ensure_bash4" \
  || fail "_cc_ensure_bash4 definition missing from run-full-install.sh"
n="$(grep -c '_cc_ensure_bash4' "$RFI" || true)"
[ "$n" -ge 3 ] && pass "_cc_ensure_bash4 wired at fresh + tier-2 sites (plus definition, count=$n)" \
  || fail "_cc_ensure_bash4 call sites missing (count=$n, expected >= 3)"
grep -q "brew install bash" "$RFI" \
  && pass "run-full-install.sh failure text names 'brew install bash'" \
  || fail "run-full-install.sh never names the brew remedy"

# ── Static wiring: install.sh Step 15c ensures bash4 before the bootstrap ────
if python3 - "$INSTALL_SH" <<'INNERPY'
import re, sys
s = open(sys.argv[1]).read()
def fn(name):
    i = s.find(name + "() {")
    if i < 0:
        return None
    m = re.search(r"^\}$", s[i:], re.M)
    return s[i:i + m.end()] if m else None
helper = fn("_bccs_ensure_bash4")
boot = fn("bootstrap_command_center_shell")
resume = fn("_bccs_resume")
if helper is None or boot is None or resume is None:
    sys.exit(1)
if "brew install bash" not in helper:
    sys.exit(1)
# bootstrap: ensure runs before the fresh-invoke exec line
bi = boot.find("_bccs_ensure_bash4")
ei = boot.find('bash "${_bccs_args')
if bi < 0 or ei < 0 or bi > ei:
    sys.exit(1)
# resume: ensure runs before the --resume exec line
ri = resume.find("_bccs_ensure_bash4")
ti = resume.find('bash "$RUN_INSTALL" --resume')
if ri < 0 or ti < 0 or ri > ti:
    sys.exit(1)
sys.exit(0)
INNERPY
then
  pass "install.sh _bccs_ensure_bash4 (brew install bash) runs before both Step 15c bootstrap execs"
else
  fail "install.sh Step 15c does not ensure bash4 before invoking run-full-install.sh"
fi

echo ""
echo "  RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ] || exit 1
exit 0
