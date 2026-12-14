#!/usr/bin/env bash
# ============================================================
# platform/mac/bootstrap.sh — Mac mini / macOS platform pre-flight
# ============================================================
#
# Sourced by install.sh (unified) when OPENCLAW_PLATFORM=mac or when
# running on macOS.
#
# Extracted from Mac install.sh v10.13.0–v10.15.48 for PRD 2.1 unified.
#
# Contains:
#   1. Mac platform guard (reject if running on VPS by mistake)
#   2. Homebrew / macOS prerequisites check
#   3. Mac canonical path variable setup
#   4. Log file setup (durable — survives reboot via ~/Downloads)
# ============================================================

# ── 1. Actual OS and client path selection ─────────────────────────────────
_OC_PLATFORM_COMMON="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/common.sh"
# shellcheck source=platform/common.sh
if ! command -v oc_set_platform_paths >/dev/null 2>&1; then
    source "$_OC_PLATFORM_COMMON" || return 1
fi
if [[ "$(oc_detect_platform)" != mac ]]; then
    echo "The Mac bootstrap requires Darwin; use the VPS bootstrap on Linux." >&2
    return 1
fi
oc_set_platform_paths || return 1

# ── 2. Homebrew / macOS prereqs ──────────────────────────────────────────────
# launchd/SSH service environments often omit Homebrew even when it is installed.
# Discover the real installation before declaring the prerequisite absent.
if ! command -v brew >/dev/null 2>&1; then
    for _brew_bin in /opt/homebrew/bin /usr/local/bin; do
        if [[ -x "$_brew_bin/brew" ]]; then
            PATH="$_brew_bin:$PATH"
            export PATH
            break
        fi
    done
fi
if ! command -v brew >/dev/null 2>&1; then
    echo "[install] Homebrew not found on PATH." >&2
    echo "          Install Homebrew first: https://brew.sh" >&2
    echo "          Then re-run this installer." >&2
    exit 1
fi

for _required in curl python3; do
    command -v "$_required" >/dev/null 2>&1 || {
        echo "ERROR: $_required is required but not found." >&2
        echo "       On Mac, install via Homebrew: brew install $_required" >&2
        exit 1
    }
done

# ── 3. Client paths are already resolved by oc_set_platform_paths above ───────
# OPENCLAW_ROOT and workspace pins must survive platform setup unchanged.

# ── 4. Log file setup ────────────────────────────────────────────────────────
# /tmp is wiped on reboot; persist install logs to ~/Downloads/openclaw-backups
# so they survive a restart and can be referenced when reporting issues. (v10.0.2)
mkdir -p "$OC_BACKUPS" "$OC_INSTALL_LOG_DIR"
LOG_FILE="$OC_INSTALL_LOG_DIR/openclaw-install-$(date +%Y%m%d-%H%M%S).log"
exec 1> >(tee -a "$LOG_FILE") 2>&1

# ── 5. POWER-OUTAGE SURVIVAL PRE-FLIGHT (HARD GATE on PROVISION, ADVISORY on UPDATE) ──
#
# WHY THIS IS A GATE ON PROVISIONING AND ONLY AN ADVISORY ON UPDATES:
#   A fleet audit measured 0 of 11 client Macs surviving a power outage. The
#   installer happily laid LaunchAgent-based services (gateway, pm2 resurrect,
#   Command Center tunnel, self-heal remediator) onto FileVault-locked boxes
#   that never auto-log-in — and REPORTED SUCCESS. Those boxes are undead: they
#   look provisioned and they never come back after a power cut.
#
#   That justifies a HARD gate when FIRST PROVISIONING a box (proving it can boot
#   unattended before it is trusted to run headless). It does NOT justify aborting
#   a ROUTINE UPDATE of an already-provisioned box that is up and reachable right
#   now: an update is delivered over a live connection and does not depend on the
#   box surviving a power cut, so FileVault-on / no-auto-login (a physical-security
#   posture, not a software fault) must not refuse the update. The caller signals
#   which path this is via OPENCLAW_BOOTSTRAP_MODE:
#     • update-skills.sh sets OPENCLAW_BOOTSTRAP_MODE=update → ADVISORY, never aborts.
#     • install.sh (first-time provisioning) leaves it unset → HARD gate, exit 78.
#   The decision lives in ONE place: pr_preflight_gate() in lib-power-resilience.sh.
#
#   A user LaunchAgent lives in the `gui/<uid>` launchd domain. That domain DOES
#   NOT EXIST until a console login creates it. RunAtLoad=true and KeepAlive=true
#   are a RED HERRING — a perfect LaunchAgent at a login window is a dead
#   process. Measured on a real client box: gateway DEAD for 3 days 14 hours,
#   machine powered on, networked, both tunnels green. It started the exact
#   second a human logged in.
#
#   And with FileVault ON on Apple Silicon it is worse: /Library and /Users are
#   firmlinks onto the ENCRYPTED Data volume, so the Mac halts at the PRE-BOOT
#   unlock screen and macOS never finishes booting. LaunchDaemons do not run
#   either. sshd does not run. "SSH rescue will save us" is FALSE.
#
#   So: the installer must FAIL if it is about to lay a login-gated service onto
#   a box that never logs in. It must not ship another undead Mac.
#
#   Full rationale + the LaunchDaemon-vs-checked-LaunchAgent decision:
#     platform/mac/power-resilience/lib-power-resilience.sh
#     platform/mac/power-resilience/README.md
#
# WHERE THE LIBRARY IS FOUND (measured defect, fixed 2026-11-06):
#   _PR_LIB used to be built from ONE relative path rooted at ${_SCRIPT_DIR:-...}.
#   But _SCRIPT_DIR is the directory of the ENTRY script (install.sh /
#   update-skills.sh) — NOT the checkout — and its `|| pwd` fallback silently
#   substitutes the CALLER'S CURRENT DIRECTORY whenever the entry script is piped,
#   temp-file bootstrapped, or invoked by a bare name. Measured on a live client
#   box: the updater was entered from the login cwd ($HOME), so _PR_LIB became
#   "$HOME/platform/mac/power-resilience/lib-power-resilience.sh" — the `.openclaw`
#   segment was dropped — while the library actually sat at
#   "$HOME/.openclaw/platform/mac/power-resilience/lib-power-resilience.sh".
#   The whole outage-survival gate (pr_preflight_gate, pr_apply_pmset,
#   pr_check_ethernet) silently skipped, so nobody ever set autorestart and the
#   box would stay OFF when mains returned.
#
#   Search the known REAL layouts instead, first existing wins:
#     1. <_SCRIPT_DIR>/platform/...            unchanged behaviour when correct
#     2. <_SCRIPT_DIR>/.openclaw/platform/...  entry run from $HOME (the defect)
#     3. <bootstrap.sh checkout root>/...      in-tree; correct for a real file
#     4. $OPENCLAW_ROOT/platform/...           explicit override
#     5. $HOME/.openclaw/platform/...          THE INSTALL ROOT
#     6. $HOME/.openclaw/onboarding/platform/...   mirror layout
#     7. $HOME/.openclaw/fleet-refresh/onboarding/platform/...  roll clone
#     8. $HOME/openclaw-onboarding/platform/...    plain git checkout
#
#   Candidates 5-8 are anchored to $HOME, so they are independent of the caller's
#   cwd AND of where bootstrap.sh itself lives. That is what closes the canonical
#   `curl ... | bash` path: there _SCRIPT_DIR collapses to the caller's cwd and
#   the bootstrap file sits in a mktemp file, so candidates 1-3 all miss on any
#   box whose library is not in the cwd. 5 and 6 are the two layouts measured as
#   real on a live Mac; 7 and 8 are the same library inside the roll's clone and
#   a plain checkout. Candidate 5 duplicates 4 in the normal case ($OPENCLAW_ROOT
#   defaults to $HOME/.openclaw) — deliberately, so a run where OPENCLAW_ROOT was
#   never set still finds the install root.
#   NOT covered: a run under `sudo` with sudo's HOME ($HOME then points at root's
#   home). That box still warns; it is not silently passed.
#   Empty candidates are SKIPPED, so a failed `cd` can never degrade to
#   "/platform/...". A genuine miss still warns and is never a silent pass.
_PR_LIB=""
_PR_TRIED=""
for _pr_root in \
    "${_SCRIPT_DIR:-}" \
    "${_SCRIPT_DIR:+$_SCRIPT_DIR/.openclaw}" \
    "$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." 2>/dev/null && pwd)" \
    "${OPENCLAW_ROOT:-}" \
    "${HOME:+$HOME/.openclaw}" \
    "${HOME:+$HOME/.openclaw/onboarding}" \
    "${HOME:+$HOME/.openclaw/fleet-refresh/onboarding}" \
    "${HOME:+$HOME/openclaw-onboarding}"; do
    [ -n "$_pr_root" ] || continue
    _pr_cand="$_pr_root/platform/mac/power-resilience/lib-power-resilience.sh"
    _PR_TRIED="${_PR_TRIED}${_PR_TRIED:+ | }$_pr_cand"
    if [ -f "$_pr_cand" ]; then
        _PR_LIB="$_pr_cand"
        break
    fi
done

if [ -n "$_PR_LIB" ]; then
    # shellcheck source=/dev/null
    . "$_PR_LIB"
    _PR_MODE="${OPENCLAW_BOOTSTRAP_MODE:-provision}"
    if [ "$_PR_MODE" = "update" ]; then
        echo "[update] Power-outage survival check (advisory — routine update path)..."
    else
        echo "[install] Power-outage survival pre-flight (hard gate — provisioning)..."
    fi
    # pr_preflight_gate decides provision (hard, exit 78) vs update (advisory,
    # never aborts a reachable box). It returns non-zero ONLY on the provision
    # path when the box cannot boot unattended.
    if ! pr_preflight_gate "$_PR_MODE"; then
        echo "[install] ABORTED at the power-resilience gate (EX_CONFIG 78)." >&2
        echo "[install] Nothing was installed. Fix the box and re-run." >&2
        echo "[install] To remediate an EXISTING box:" >&2
        echo "[install]   bash scripts/fix-power-resilience.sh <box> --apply" >&2
        exit 78
    fi
    # DEFECT 2: pmset was never touched by the provisioner. autorestart defaults
    # to 0 → mains returns and the Mac just stays off. Non-negotiable; needs sudo.
    if [ "$(id -u)" -eq 0 ] || sudo -n true 2>/dev/null; then
        pr_apply_pmset || echo "[install] WARNING: pmset policy not fully applied" >&2
    else
        echo "[install] WARNING: no non-interactive sudo — pmset NOT applied." >&2
        echo "[install]          Without it, this Mac stays OFF when mains returns." >&2
        echo "[install]          Run:  sudo pmset -a autorestart 1 sleep 0 disksleep 0 womp 1" >&2
    fi
    pr_check_ethernet
else
    # B1 (2026-12-13): on the documented curl first run this code executes BEFORE
    # Step 4 extraction, so the library cannot exist yet. Never call that a skip:
    # on the provision path the gate is DEFERRED and install.sh re-runs it after
    # extraction (Step 4.1). Only the update path may proceed without it.
    _PR_MODE="${OPENCLAW_BOOTSTRAP_MODE:-provision}"
    if [ "$_PR_MODE" = "update" ]; then
        echo "[update] WARNING: power-resilience library not found (advisory update path). Searched: $_PR_TRIED" >&2
    else
        export OPENCLAW_POWER_GATE_DEFERRED=1
        echo "[install] WARNING: power-resilience library not found. Searched:" >&2
        echo "[install]          $_PR_TRIED" >&2
        echo "[install] power-resilience gate DEFERRED until after Step 4 extraction" >&2
        echo "[install]          (library cannot exist before the package is downloaded)." >&2
    fi
fi
