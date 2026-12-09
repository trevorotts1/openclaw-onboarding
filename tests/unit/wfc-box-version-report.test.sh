#!/usr/bin/env bash
# O10: the box says which version it is on.
# shared-utils/box_version_report.py must name the live skills stamp and mark
# every older copy (root version, September onboarding copy, stale updater
# copies, master-files marker) STALE — reporting only, never writing.
# Hermetic: fixtures under TMPDIR, HOME pointed at the fixture.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/o10.XXXXXX")"; trap 'rm -rf "$T"' EXIT
fail=0; ok(){ echo "PASS $1"; }; bad(){ echo "FAIL $1"; fail=1; }
TOOL="$REPO/shared-utils/box_version_report.py"

[ -f "$TOOL" ] && ok "0 tool exists" || { bad "0 tool missing: $TOOL"; exit 1; }

mkfixture(){ # $1 = home dir
  local H="$1"
  mkdir -p "$H/.openclaw/skills" "$H/.openclaw/onboarding" \
           "$H/.openclaw/fleet-refresh/onboarding" "$H/.openclaw/scripts"
  printf 'v28.0.1\n' > "$H/.openclaw/skills/.onboarding-version"
  printf 'v25.1.89\n' > "$H/.openclaw/version"
  printf 'v25.1.89\n' > "$H/.openclaw/onboarding/version"
  printf 'v21.1.0\n'  > "$H/.openclaw/onboarding/.onboarding-version"
  printf '#!/bin/sh\nONBOARDING_VERSION="v25.1.89"\n' > "$H/.openclaw/onboarding/update-skills.sh"
  printf '#!/bin/sh\nONBOARDING_VERSION="v28.0.1"\n' > "$H/.openclaw/fleet-refresh/onboarding/update-skills.sh"
  # Updater with no parseable version constant: older mtime must mark it STALE.
  printf '#!/bin/sh\n# no version constant here\n' > "$H/.openclaw/scripts/update-skills.sh"
  touch -t 202609272051 "$H/.openclaw/scripts/update-skills.sh"
}

# 1. The operator-Mac shape: live v28.0.1 beside a September copy.
H1="$T/h1"; mkfixture "$H1"
out="$(HOME="$H1" python3 -I -B "$TOOL" 2>&1)"; rc=$?
echo "$out" | grep -q 'BOX-VERSION: live=v28.0.1' \
  && ok "1a live stamp named" || bad "1a live: $out"
echo "$out" | grep -qE 'STALE: root-version=v25\.1\.89' \
  && ok "1b root version marked STALE" || bad "1b root version: $out"
echo "$out" | grep -qE 'STALE: onboarding-copy-version=v25\.1\.89' \
  && ok "1c September onboarding copy marked STALE" || bad "1c onboarding copy: $out"
echo "$out" | grep -qE 'STALE: updater-onboarding-copy=v25\.1\.89' \
  && ok "1d stale updater copy marked STALE" || bad "1d stale updater: $out"
echo "$out" | grep -qE 'STALE: updater-scripts=None' \
  && ok "1e unversioned older updater marked STALE by mtime" || bad "1e mtime fallback: $out"
echo "$out" | grep -qE 'ok: updater-fleet-refresh=v28\.0\.1' \
  && ok "1f live updater copy not flagged" || bad "1f live updater flagged: $out"
[ "$rc" -eq 8 ] && ok "1g exit 8 when stale copies reported" || bad "1g rc=$rc"

# 2. Report only: nothing on disk changes.
before="$(cd "$H1" && find . -type f | sort | xargs cksum 2>/dev/null | cksum)"
HOME="$H1" python3 -I -B "$TOOL" >/dev/null 2>&1
after="$(cd "$H1" && find . -type f | sort | xargs cksum 2>/dev/null | cksum)"
[ "$before" = "$after" ] && ok "2 nothing written" || bad "2 fixture changed"

# 3. A consistent box: exit 0, no STALE line.
H2="$T/h2"; mkfixture "$H2"
printf 'v28.0.1\n' > "$H2/.openclaw/version"
printf 'v28.0.1\n' > "$H2/.openclaw/onboarding/version"
printf 'v28.0.1\n' > "$H2/.openclaw/onboarding/.onboarding-version"
printf '#!/bin/sh\nONBOARDING_VERSION="v28.0.1"\n' > "$H2/.openclaw/onboarding/update-skills.sh"
printf '#!/bin/sh\nONBOARDING_VERSION="v28.0.1"\n' > "$H2/.openclaw/scripts/update-skills.sh"
touch "$H2/.openclaw/skills/.onboarding-version" "$H2/.openclaw/scripts/update-skills.sh"
out="$(HOME="$H2" python3 -I -B "$TOOL" 2>&1)"; rc=$?
echo "$out" | grep -q 'BOX-VERSION: consistent' && [ "$rc" -eq 0 ] \
  && ok "3 consistent box exits 0" || bad "3 consistent: rc=$rc $out"

# 4. No stamps at all: says so, exits 0 (never a false STALE).
H3="$T/h3"; mkdir -p "$H3"
out="$(HOME="$H3" python3 -I -B "$TOOL" 2>&1)"; rc=$?
echo "$out" | grep -q 'BOX-VERSION: no-stamps' && [ "$rc" -eq 0 ] \
  && ok "4 no stamps -> no-stamps, exit 0" || bad "4 empty box: rc=$rc $out"

# 5. --skills-dir wins over the default (Docker/VPS layout).
H4="$T/h4"; mkfixture "$H4"
mkdir -p "$T/alt"
printf 'v29.0.0\n' > "$T/alt/.onboarding-version"
out="$(HOME="$H4" python3 -I -B "$TOOL" --openclaw-root "$H4/.openclaw" --skills-dir "$T/alt" 2>&1)"
echo "$out" | grep -q 'BOX-VERSION: live=v29.0.0' \
  && ok "5 explicit skills dir honored" || bad "5 skills-dir: $out"

# 6. Skill 41's prereq check must read the LIVE stamp, not the stale root
#    version file: a v28.0.1 box with a v25.1.89 ./version must not be called
#    "older than" 10.0.0 when the live stamp says v28.0.1.
PREREQ="$REPO/41-build-with-ai-playbook/scripts/00-verify-prerequisites.sh"
H5="$T/h5"; mkfixture "$H5"
mkdir -p "$T/bin6"
printf '#!/bin/sh\nexit 127\n' > "$T/bin6/openclaw"; chmod +x "$T/bin6/openclaw"
out="$(HOME="$H5" PATH="$T/bin6:$PATH" bash "$PREREQ" 2>&1)"
echo "$out" | grep -q '\[skill 41\] OpenClaw version: 28.0.1' \
  && ok "6 prereq check reads live stamp (28.0.1)" || bad "6 prereq version: $out"
if echo "$out" | grep -q 'OpenClaw 25.1.89 is older'; then
  bad "6 prereq still read the stale root version"
else ok "6 no false older-than warning"; fi

exit $fail
