#!/usr/bin/env bash
# Item 52: the converter's agents.delete takes ~89 s per agent on some Docker
# boxes (openclaw-lydh 70+ min, c54p ~10 min) and the updater captured its
# whole output in $(...), so the roll's job log did not grow and the roll
# judged the box stalled. The REAL oc_convert_core_company must pass each
# converter line to stderr while the converter is still running, and must
# still record a failed convert as failed (the exit code survives the pipe).
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
US="${US:-$REPO/update-skills.sh}"
T="$(mktemp -d "${TMPDIR:-/tmp}/oc-i52.XXXXXX")" || { echo "FAIL no temp dir"; exit 1; }
trap 'rm -rf "$T"' EXIT
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=1; }
extract_block() { awk -v b="$1" -v e="$2" 'index($0, b) == 1 { f = 1 } f { print } f && index($0, e) == 1 { exit }' "$US"; }
extract_fn() { awk -v n="$1" 'index($0, n "() {") == 1 { f = 1 } f { print } f && /^\}$/ { exit }' "$US"; }

mkdir -p "$T/skills/23-ai-workforce-blueprint/scripts" "$T/bin" "$T/box/logs" "$T/home" "$T/tmp"
printf '#!/usr/bin/env bash\nexit 0\n' > "$T/bin/openclaw"; chmod +x "$T/bin/openclaw"
# Scripted converter: plan says work; apply prints one retire line, then works
# on (a slow delete) until the test lets it finish, then prints its STATUS.
cat > "$T/skills/23-ai-workforce-blueprint/scripts/core-company-convert.py" <<'EOF'
import os, sys, time
if "--apply" not in sys.argv:
    print("core-convert: STATUS=work live=38 expected=18 reason=-"); raise SystemExit(1)
print("core-convert: retire dept-a: deleted after 89s")
for _ in range(100):
    if os.path.exists(os.environ["GO"]): break
    time.sleep(0.1)
print("core-convert: STATUS=%s live=18 expected=18 reason=-" % os.environ.get("W", "consolidated"))
raise SystemExit(int(os.environ.get("RC", "0")))
EOF
{ echo 'set -euo pipefail'
  echo '_OC_RUN_RECORD_STARTED_AT=""; _OC_RUN_RECORD_ARMED=1'
  extract_block '#=== BEGIN ONB-RUNRECORD ===' '#=== END ONB-RUNRECORD ==='
  extract_fn _oc_cc_field
  extract_fn oc_convert_core_company
  echo 'oc_convert_core_company convert'
  echo 'echo "STATUS_RECORDED=$_OC_CC_STATUS"'
} > "$T/step.sh"
run() {  # env pairs; stdout -> $T/out, stderr (the job log) -> $T/err, in background
  rm -f "$T/go"
  env -i HOME="$T/home" TMPDIR="$T/tmp" PATH="$T/bin:$PATH" SKILLS_DIR="$T/skills" \
    OC_CONFIG="$T/box" LOG_FILE="$T/roll.log" OC_CORE_COMPANY=full GO="$T/go" "$@" \
    bash "$T/step.sh" >"$T/out" 2>"$T/err" &
  PID=$!
}

# a1: the retire line reaches the job log while the converter is still running.
run W=consolidated RC=0
seen=0
for _ in $(seq 1 50); do
  grep -q 'retire dept-a: deleted after 89s' "$T/err" 2>/dev/null && { seen=1; break; }
  sleep 0.1
done
[ ! -e "$T/go" ] && kill -0 "$PID" 2>/dev/null && running=1 || running=0
touch "$T/go"; wait "$PID"
[ "$seen" = 1 ] && [ "$running" = 1 ] \
  && ok "a1 retire progress line is in the job log before the converter ends" \
  || bad "a1 no retire line in the job log while the converter ran (seen=$seen running=$running)"
grep -q 'STATUS_RECORDED=consolidated' "$T/out" \
  && ok "a2 the STATUS word is still parsed from the captured output" \
  || bad "a2 status not recorded: $(cat "$T/out")"

# a3: a converter that exits non-zero is still recorded failed through the pipe.
run W=consolidated RC=4; touch "$T/go"; wait "$PID"
grep -q 'STATUS_RECORDED=failed' "$T/out" \
  && ok "a3 consolidated with exit 4 is still recorded failed" \
  || bad "a3 a failing converter was not recorded failed: $(cat "$T/out")"

[ "$fail" -eq 0 ] && echo "ALL PASS" || echo "SOME FAILED"
exit "$fail"
