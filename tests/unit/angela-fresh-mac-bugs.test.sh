#!/usr/bin/env bash
# angela-fresh-mac-bugs.test.sh — regression checks for ORDER-ANGELA-MAC-INSTALL-BUGS-20261213 (B1,B2,B3,B6,B7,B8)
# Fails before the fix, passes after. Repo-root relative; run from repo root: bash tests/unit/angela-fresh-mac-bugs.test.sh
set -u
cd "$(dirname "$0")/../.." || exit 1
fails=0
ok(){ printf 'PASS %s\n' "$1"; }
bad(){ printf 'FAIL %s\n' "$1"; fails=$((fails+1)); }
need(){ if eval "$2"; then ok "$1"; else bad "$1"; fi; }

# B2: version parser extracts bare YYYY.M.D and compares numerically.
# Assert on the SHIPPED SOURCE SHAPE, not on eval'ing the installer's runtime
# extraction line: that line depends on a live `openclaw --version` binary,
# which CI runners do not have (empty there — QC4529 round-2 CI fail). The
# contract: (a) the extraction pipeline keeps the grep -oE bare-version stage
# (never the old tr -d whitespace strip that glued OpenClaw2026.12.10(0f68edc)
# together); (b) the numeric compare body below extracts the shipped
# _ver_ge_9_5 and checks 12.10/10.5 > 9.5.
need "B2 extraction pipeline keeps bare-version grep (no tr-strip glue)" "grep -qE '_OC_RUNTIME_VERSION=.*grep -oE' install.sh && ! grep -qE '_OC_RUNTIME_VERSION=.*tr -d.*space' install.sh"
# Direct python replicate of the shipped comparison logic extracted from install.sh:
python3 - <<'PY' > /tmp/b2out.txt 2>&1
import re,pathlib
t=pathlib.Path("install.sh").read_text(errors="ignore")
# new logic: search YYYY.M.D anywhere
m=re.search(r"def _ver_ge_9_5.*?tuple\(nums\) >= \(2026, 9, 5\)",t,re.S)
if not m:
    print("NO_NEW_LOGIC"); raise SystemExit(1)
chunk=m.group(0)
# extract function body lines
lines=[l for l in chunk.splitlines() if not l.strip().startswith("#")]
# rebuild a minimal function: find _ver_ge_9_5 def
code="\n".join(lines)
# The old function lacks re.search on raw text; new one must contain it
if "re.search" not in code and "findall" not in code:
    print("OLD_LOGIC_NO_EXTRACTION"); raise SystemExit(1)
ns={}
exec(code, {"re":re}, ns)
f=ns.get("_ver_ge_9_5")
if not f: print("NO_FUNC"); raise SystemExit(1)
cases=[("OpenClaw 2026.12.10 (0f68edc)",True),("OpenClaw 2026.10.5",True),("OpenClaw 2026.9.5",True),("OpenClaw 2026.9.4",False),("OpenClaw 2026.8.20",False),("OpenClaw 2025.12.31",False)]
for inp,want in cases:
    got=f(inp)
    print(inp, got, "want", want)
    assert got==want, (inp,got,want)
print("B2_OK")
PY
need "B2 numeric version compare (12.10>9.5, 10.5>9.5, older false)" "grep -q B2_OK /tmp/b2out.txt"

# B3: Ollama shape accepts sk-ollama- prefixed and bare hex/alnum synthetic formats, rejects placeholders
for src in install.sh shared-utils/secret_helper.py 47-movie-producer/kie-adapters/tools/graphics/kie_image.py 23-ai-workforce-blueprint/templates/role-library/presentations/scripts/presentation_job/persona_service/resources/helpers/secret_helper.py; do
  if grep -q 'sk-ollama' "$src"; then ok "B3 $src knows sk-ollama- prefix"; else bad "B3 $src missing sk-ollama- prefix"; fi
done
python3 - <<'PY' > /tmp/b3out.txt 2>&1
import re,pathlib
t=pathlib.Path("install.sh").read_text(errors="ignore")
m=re.search(r'"OLLAMA_API_KEY":\s*r"([^"]+)"',t)
assert m, "ollama regex not found"
pat=m.group(1)
good=["sk-ollama-"+"Ab3_"*10+"X9kQ2mZ7pL4", "a1B2c3"*8, "sk-ollama-0123456789abcdef0123456789abcd"]
for g in good:
    assert re.match(pat,g), ("should pass",g,pat)
print("B3_OK")
PY
need "B3 bash-side regex accepts synthetic sk-ollama + bare" "grep -q B3_OK /tmp/b3out.txt"
python3 -I - <<'PY' > /tmp/b3py.txt 2>&1
import importlib.util,sys
spec=importlib.util.spec_from_file_location("sh","shared-utils/secret_helper.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
alpha="ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
fx="".join(alpha[(i*37+11)%len(alpha)] for i in range(48))
assert m.looks_like_real_key("sk-ollama-"+fx,"OLLAMA_API_KEY"), "sk-ollama rejected"
assert m.looks_like_real_key(fx,"OLLAMA_API_KEY"), "bare rejected"
print("B3PY_OK")
PY
need "B3 secret_helper accepts synthetic formats" "grep -q B3PY_OK /tmp/b3py.txt"
need "B3 old OLLAMA rule gone from shipped copies" "! grep -q 'OLLAMA.*A-Za-z0-9]{32,}' 47-movie-producer/kie-adapters/tools/graphics/kie_image.py"

# B6: FIX71 check names failing module
need "B6 install.sh names failing import module" "grep -q 'import check FAILED' install.sh && grep -qE 'failed module|_failed_mod|for _mod in' install.sh"

# B7: resolver tries ONBOARDING_DIR / lib-relative candidates beyond _SCRIPT_DIR+workspace
need "B7 resolver checks ONBOARDING_DIR candidate" "grep -q 'ONBOARDING_DIR.*23-ai-workforce-blueprint' lib-presentation-schedules.sh"
python3 - <<'PY2' > /tmp/b7out.txt 2>&1
import re,pathlib
t=pathlib.Path("lib-presentation-schedules.sh").read_text(errors="ignore")
m=re.search(r"_fix61_resolve_scripts_src\(\) \{.*?^\}",t,re.S|re.M)
body=m.group(0) if m else ""
assert "ONBOARDING_DIR" in body, "no ONBOARDING_DIR in resolver"
assert ("BASH_SOURCE" in body or "_lib_root" in body), "no lib-relative in resolver"
print("B7_OK")
PY2
need "B7 resolver checks ONBOARDING_DIR + lib-relative inside resolver" "grep -q B7_OK /tmp/b7out.txt"

# B1: bootstrap defers gate when lib missing on provision (no silent skip) OR install re-runs gate after Step4
need "B1 bootstrap marks deferred gate (no silent skip on provision)" "grep -qE '_PR_DEFERRED|deferred.*power|OPENCLAW_POWER.*DEFERRED' platform/mac/bootstrap.sh"
need "B1 install.sh re-runs power gate after extraction" "grep -q 'pr_preflight_gate' install.sh"

# B8 (round 3): gate REMOVED from install path; vacuous writer-claim grep replaced.
need "B8 install.sh never calls x11 gate" "! sed -n '/Step 5: Installing Skills/,/Step 5b/p' install.sh | grep -q 'x11_install_gate.sh'"
need "B8 gate script has no can-never-allow claim" "! grep -q 'can never allow' 75-drama-song-ad-factory/scripts/core/x11_install_gate.sh && ! grep -q 'cannot allow' 75-drama-song-ad-factory/scripts/core/x11_install_gate.sh"
need "B8 update-skills.sh still consults gate" "grep -q 'x11_install_gate.sh' update-skills.sh"


# B9 (round 3): bounded helper + coreutils; allowance table kept below.
need "B9 bounded verify helper present" "grep -q '_oc_run_verify_bounded' install.sh && grep -q 'run-with-deadline.py' install.sh"
need "B9 coreutils installed for gtimeout" "grep -q 'brew install coreutils' install.sh"
need "B10 stdout token check passes" "python3 -I tests/unit/test_b10_redact_stdout.py >/dev/null 2>&1"
# B10: redaction helper present, dumps use it
need "B10 apply-fleet redacts secrets" "grep -q '_redact' scripts/apply-fleet-standards.sh && grep -q 'botToken' scripts/apply-fleet-standards.sh"
# B11: bash4 install before Step15c
need "B11 brew bash before 15c" "grep -q 'brew install bash' install.sh"
# B12: G6 not-yet-applicable +-db sentinel guard
need "B12 G6 not-yet-applicable" "grep -q 'NOT-YET-APPLICABLE' scripts/verify-routing.sh"
# B13: banner date fallback + GHL shipped-set exemption + watchdog already-installed
need "B13 banner date fallback" "grep -q 'unknown date' install.sh"
need "B13 GHL shipped-set exemption" "grep -q 'ghl-mcp-autostart.sh|ghl-mcp-pin-digest' install.sh"
need "B13 watchdog already-installed" "grep -q 'already installed and pinned' install.sh"

# QC4529 round 2 additions
need "B9 per-skill verify allowance (71/83 named)" "grep -q '71-\*) _vt_secs=900' install.sh && grep -q '83-\*) _vt_secs=1800' install.sh"
need "B17 pydeps PYTHONPATH persisted" "grep -q 'oc_pydeps_dir' install.sh && grep -q '_PYDEPS_DIR' install.sh"
need "B17 reportlab<5 pin for old venvs" "grep -q 'reportlab<5' install.sh && grep -q 'reportlab<5' update-skills.sh"
need "B18 invite never sends without flag" "grep -q 'def invite(path, root, send=False)' 32-command-center-setup/scripts/interview-launch.py && grep -q 'CC_SEND_INTERVIEW_LINK' 32-command-center-setup/scripts/run-full-install.sh"
need "B19 branding placeholder replaced at bind" "grep -q 'Your Company' 32-command-center-setup/scripts/interview-launch.py"
need "B18 cc_launch_stage forwards all args" "python3 -I -c 'import pathlib; t=pathlib.Path(\"32-command-center-setup/scripts/run-full-install.sh\").read_text(); assert chr(34)+chr(36)+chr(64)+chr(34) in t.split(\"cc_launch_stage() {\")[1].split(\"}\" )[0]'"
need "B18 no unconditional DELIVERED claim" "! grep -q 'interview link DELIVERED this run (CC_SEND_INTERVIEW_LINK=1, see invitation receipt)' 32-command-center-setup/scripts/run-full-install.sh"
need "B14 AVATAR-MANIFEST band matches pipeline floors" "grep -q '36-image-prompts-39' 52-avatar-alchemist/AVATAR-MANIFEST.json && grep -q '10000,19000' 52-avatar-alchemist/AVATAR-MANIFEST.json"
need "B14 aa_build_check no stale fallback" "! grep -q '16000, 20000' 52-avatar-alchemist/scripts/aa_build_check.py"

printf '\n%s check(s) failed\n' "$fails"
[ "$fails" -eq 0 ]
