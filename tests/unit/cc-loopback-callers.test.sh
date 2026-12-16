#!/usr/bin/env bash
# cc-loopback-callers.test.sh -- every script that calls the Command Center with the
# bearer token on a loopback or configurable address also sends the box's public Host.
#
# Why: on a box with a tenant registry (MC_TENANT_REGISTRY_JSON) and no loopback entry,
# a bearer call to http://localhost:4000 gets 403 unverified_tenant_registration. The
# gate is correct; the caller must name the box's public host (shared-utils/
# cc_loopback_host.py, shared-utils/cc-loopback-host.sh). Static check: a caller is any
# non-test code file that sends "Bearer", reads MC_API_TOKEN, and names a loopback
# address or a Command Center URL variable. Each must use the helper, or be on the
# short allow-list below with its reason.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO" || exit 2
python3 -I - <<'PY'
import re, subprocess, sys
ALLOW = {
    # Cloudflare worker: calls the public https address, never loopback.
    "23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app/worker/src/index.js",
    "23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app/worker/src/index.js",
    # Test fixture: runs its own fake server; not a real Command Center call.
    "23-ai-workforce-blueprint/templates/role-library/rescue-rangers/scripts/verify.sh",
    "23-ai-workforce-blueprint/department-groups/quality-reliability/23-ai-workforce-blueprint/templates/role-library/rescue-rangers/scripts/verify.sh",
    # Sends Host=<public netloc> itself on its loopback probes.
    "32-command-center-setup/scripts/verify-tenant-readiness.py",
    # Refuses loopback outright: public https origin only.
    "shared-utils/interview_invitation.py",
    # Make no request themselves; they hand off to the patched cc_board/mc_board clients.
    "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job/env_store.py",
    "23-ai-workforce-blueprint/department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job/env_store.py",
    "53-book-writer/mini-app/board/mc_seam.py",
}
SKIP = re.compile(r"(^|/)tests?/|(^|/)test_|_test\.|\.test\.|^QUALITY-CONTROL/|/backups/|node_modules")
URLISH = re.compile(r"localhost|127\.0\.0\.1|MISSION_CONTROL_URL|COMMAND_CENTER_URL|CC_BASE_URL|MC_URL|HQ_CC_ACTIVITY_URL")
MARK = re.compile(r"cc_loopback_host|_cc_host_header|CC_LOOPBACK_HOST")
files = subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True).stdout.split()
callers, missing = [], []
for f in files:
    if not re.search(r"\.(py|sh|bash|js|mjs|cjs|ts)$", f) or SKIP.search(f):
        continue
    try:
        src = open(f, encoding="utf-8", errors="replace").read()
    except OSError:
        continue
    if "Bearer" in src and "MC_API_TOKEN" in src and URLISH.search(src):
        callers.append(f)
        if f not in ALLOW and not MARK.search(src):
            missing.append(f)
stale = sorted(a for a in ALLOW if a not in callers)
for f in missing:
    print("FAIL: sends the bearer to a loopback/configurable Command Center address without the public Host:", f)
for f in stale:
    print("FAIL: allow-list entry is no longer a caller (remove it):", f)
print("Results: %d callers, %d missing the Host helper, %d stale allow-list entries" % (len(callers), len(missing), len(stale)))
sys.exit(1 if missing or stale or len(callers) < 20 else 0)
PY
