#!/usr/bin/env bash
# ONB-FAILINSTALLERS: the three real causes behind skill 06 (rc 3) and skill 77
# (rc 1) failing on every roll of a Docker box, plus the client-input exit code.
#   1. oc_bounded_run swallowed the child's output, so "Installer cause:" was empty.
#   2. selected-tree-gate.mjs trusted whichever `unzip` came first on PATH; the
#      npm-global shim on Docker boxes ignores -Z1/-p, so the archive "had no entry".
#   3. cron list JSON was passed in an env var; Linux caps one env string at 128KB
#      and `cron list --all --json` is larger -> "Argument list too long".
#   4. rc 78 = client input missing: wired, not retried as a failure.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/onb-failinstallers.XXXXXX")" || exit 2
trap 'rm -rf "$T"' EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }

# 1. deadline helper replays child output with --stdout, and update-skills passes it
out="$(python3 -I "$ROOT/scripts/run-with-deadline.py" --seconds 20 --diagnostics "$T/diag" --label qc-script --stdout -- bash -c 'echo real-cause-line; exit 3' 2>&1)"; rc=$?
{ [ "$rc" = 3 ] && [ "$out" = "real-cause-line" ]; } && ok "helper replays child output and keeps rc" || bad "helper replay (rc=$rc out=$out)"
grep -qF -- '--label qc-script --stdout -- "$@"' "$ROOT/update-skills.sh" && ok "oc_bounded_run passes --stdout" || bad "oc_bounded_run lacks --stdout"

# 2. selected-tree-gate lists the archive without relying on the PATH unzip
mkdir -p "$T/shim" "$T/home"
printf '#!/bin/sh\nexit 0\n' > "$T/shim/unzip"; chmod +x "$T/shim/unzip"
if PATH="$T/shim:$PATH" node "$ROOT/77-council-of-wise-elders/scripts/selected-tree-gate.mjs" --skill-dir "$ROOT/77-council-of-wise-elders" --prefix "$T/pfx" --home "$T/home" --no-load >"$T/gate.out" 2>&1; then
  ok "gate passes with a useless unzip shim first on PATH"
else bad "gate failed with unzip shim: $(tail -n 3 "$T/gate.out")"; fi

# 3. cron presence works with a cron list far larger than one env string may be
python3 -I - "$T/list.json" <<'PY'
import json, sys
jobs = [{"id": "j%d" % i, "name": "job%d" % i, "payload": {"message": "x" * 1000}} for i in range(220)]
jobs.append({"id": "abc", "name": "skill6-routing-drift-check", "delivery": {"mode": "none"}})
open(sys.argv[1], "w").write(json.dumps({"jobs": jobs}))
PY
mkdir -p "$T/bin"; printf '#!/bin/bash\ncat "%s"\n' "$T/list.json" > "$T/bin/openclaw"; chmod +x "$T/bin/openclaw"
r="$(PATH="$T/bin:$PATH" bash -c 'source "$1"; _cron_state skill6-routing-drift-check; echo "rc=$? id=$OC_CRON_JOB_ID"; _cron_state nope-not-there; echo "rc2=$?"' _ "$ROOT/06-ghl-install-pages/scripts/lib-cron-presence.sh" 2>&1)"
case "$r" in *"rc=0 id=abc"*"rc2=1"*) ok "cron presence reads a >128KB list";; *) bad "cron presence: $r";; esac
if grep -nE 'OC_CRON_(RAW|ALL_JSON)="' "$ROOT"/06-ghl-install-pages/scripts/*.sh "$ROOT/shared-utils/cron-lib.sh" "$ROOT/scripts/ensure-burn-guard.sh" "$ROOT/32-command-center-setup/scripts/run-full-install.sh" >/dev/null 2>&1; then
  bad "an env-var cron list is still used on an --all path"; else ok "no --all cron list rides in an env var"; fi

# 4. rc 78 branch exists and does not set the failed flag
awk '/"\$_installer_rc" = "78"/{f=1} f&&/_INSTALLER_FAILED=1/{print "SET"; exit} f&&/"\$_installer_rc" = "124"/{exit}' "$ROOT/update-skills.sh" | grep -q SET && bad "rc 78 withholds the sentinel" || ok "rc 78 keeps the sentinel path"
grep -qF 'Installer needs CLIENT INPUT' "$ROOT/update-skills.sh" && ok "rc 78 is said plainly" || bad "rc 78 message missing"
# 5. wire.sh (77) falls back to the resolved Node when active.json names a deleted one
grep -qF 'which no longer exists; using the resolved Node' "$ROOT/77-council-of-wise-elders/wire.sh" && ok "wire.sh replaces a dead recorded Node" || bad "wire.sh dead-Node fallback missing"
exit $fail
