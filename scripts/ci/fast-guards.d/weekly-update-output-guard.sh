#!/usr/bin/env bash
# VPS FIX 3 (2026-12-10): the weekly-onboarding-update command job starved the
# OpenClaw runner — `bash "$f" >> .update-log 2>&1` produced no stdout, so the
# runner killed it at noOutputTimeoutSeconds and boxes stopped updating.
# Guard: output must stream (tee to the log AND stdout), the job stays silent
# (--no-deliver, no announce/channel), no-output timeout stays <= job timeout,
# and weekly-full-update.sh keeps its heartbeat + per-stage timing lines.
set +e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}" || exit 1
fail=0
LIB="shared-utils/cron-lib.sh"
WFU="scripts/weekly-full-update.sh"
grep -q 'tee -a' "$LIB" || { echo "FAIL: $LIB command does not tee output to stdout+log"; fail=1; }
if grep -q 'bash "$f" >>' "$LIB"; then echo "FAIL: $LIB still redirects updater output away from stdout (>> only)"; fail=1; fi
grep -q -- '--no-deliver' "$LIB" || { echo "FAIL: $LIB box-update cron lost --no-deliver (must never message the client)"; fail=1; }
if grep -qE -- '--announce|--channel' "$LIB"; then echo "FAIL: $LIB gained announce/channel delivery"; fail=1; fi
python3 - <<'PY' || fail=1
import re, sys
lib = open("shared-utils/cron-lib.sh").read()
m = re.search(r"--timeout-seconds (\d+) --no-output-timeout-seconds (\d+)", lib)
if not m:
    print("FAIL: box-update timeout flags not found in cron-lib.sh"); sys.exit(1)
t, n = int(m.group(1)), int(m.group(2))
if n > t:
    print(f"FAIL: noOutputTimeoutSeconds {n} exceeds timeoutSeconds {t}"); sys.exit(1)
print(f"PASS timeouts: no-output {n}s <= job {t}s")
PY
grep -q 'still working:' "$WFU" || { echo "FAIL: $WFU lost its heartbeat line"; fail=1; }
grep -q 'stage:' "$WFU" || { echo "FAIL: $WFU lost per-stage timing lines"; fail=1; }
if grep -qE 'message send|sendMessage' "$WFU"; then echo "FAIL: $WFU gained a client-message path"; fail=1; fi
[ "$fail" -eq 0 ] && echo "PASS weekly-update-output guard: streaming tee, silent delivery, sane timeouts, heartbeat+timing present"
exit "$fail"
