#!/usr/bin/env bash
# ROW P7 -- "The 200 limit, permanently for everybody" (Trevor's P10#24).
#
# The 64 -> 200 SQLite store cap fixer (scripts/oc-sqlite-store-cap.py, PR 4203)
# is only permanent if EVERY path that installs a new OpenClaw re-applies it:
# a new npm install replaces the patched dist with stock files (64).
#
# Two paths swap the binary in the fleet:
#   update-skills.sh        -- runs the fixer every roll (line ~6832)          [already on main]
#   scripts/oc-atomic-upgrade.sh -- step 7c re-applies it after its own install [already on main]
#
# THE HOLE THIS TEST PINS (measured on main, 106dfcebb):
#   scripts/self-update.sh fetches oc-atomic-upgrade.sh + oc-schema-migrate.py +
#   oc-supervisor-install.py into a private $WORK folder and runs it from there.
#   oc-atomic-upgrade.sh finds its fixer at "$SCRIPT_DIR/oc-sqlite-store-cap.py",
#   so SCRIPT_DIR=$WORK and the file was never fetched: step 7c skipped SILENTLY
#   and an upgraded box went back to stock 64 with no line in any log.
#
# WHAT IS PROVEN HERE (runtime, not a grep of a comment):
#   1. CONTROL: the real self-update fetch block, run against a stub curl that
#      serves every URL it asks for, requests scripts/oc-sqlite-store-cap.py and
#      writes it into the same folder it hands to oc-atomic-upgrade.sh.
#   2. The atomic step, run from a folder that HOLDS the fixer, invokes it with
#      --no-restart and the supervisor prefix.
#   3. NEGATIVE (the defect, reproduced): the SAME atomic step run from a folder
#      WITHOUT the fixer must SAY SO (a warning naming the stock cap), never
#      skip silently.
#   4. MUTATION: delete the fetch block from a copy of self-update.sh and check
#      (1) goes RED -- so (1) is caused by the block, not by the harness.
#
# Portable-drive rule (Part 0A): everything is built under $TMPDIR, which MUST be
# set to a lane folder on the portable drive. Run:
#   TMPDIR="<lane>/tmp" bash tests/unit/rowp7-sqlite-cap-on-upgrade.test.sh

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SELF="$REPO_ROOT/scripts/self-update.sh"
ATOMIC="$REPO_ROOT/scripts/oc-atomic-upgrade.sh"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== ROW-P7: the 200 SQLite store cap is re-applied by every binary-swap path ==="

_portable_prefix="${TMPDIR%%/Downloads/*}/"
case "${TMPDIR:-}" in
  "${_portable_prefix}Downloads/"*) ;;
  "${RUNNER_TEMP:-/nonexistent-runner-temp}/"*) ;;
  *) echo "FATAL: TMPDIR is '${TMPDIR:-unset}' -- set it to a lane tmp folder on the portable drive (Part 0A), or run via the fast-guards CI wrapper"; exit 1 ;;
esac
[ -f "$SELF" ]   || { echo "FATAL: $SELF not found"; exit 1; }
[ -f "$ATOMIC" ] || { echo "FATAL: $ATOMIC not found"; exit 1; }

SANDBOX="$(mktemp -d "$TMPDIR/rowp7-cap.XXXXXX")" || exit 1
trap 'rm -rf "$SANDBOX"' EXIT

# ── 0. the shipped files still parse, and the markers exist ──────────────────
bash -n "$SELF"   2>/dev/null && pass "0a: scripts/self-update.sh parses"      || fail "0a: scripts/self-update.sh does NOT parse"
bash -n "$ATOMIC" 2>/dev/null && pass "0b: scripts/oc-atomic-upgrade.sh parses" || fail "0b: scripts/oc-atomic-upgrade.sh does NOT parse"
grep -q 'ROWP7-CAP-FETCH-BEGIN' "$SELF"   && pass "0c: the fetch block marker is present" || fail "0c: the fetch block marker is MISSING"
grep -q 'ROWP7-CAP-STEP-BEGIN'  "$ATOMIC" && pass "0d: the atomic step marker is present" || fail "0d: the atomic step marker is MISSING"

# extract_marked <file> <BEGIN> <END> -- the lines strictly between the markers.
extract_marked() {
  python3 - "$1" "$2" "$3" <<'PY'
import sys
p, b, e = sys.argv[1:4]
out, on = [], False
for line in open(p, encoding="utf-8"):
    if b in line: on = True; continue
    if e in line: on = False; continue
    if on: out.append(line.rstrip("\n"))
sys.stdout.write("\n".join(out) + "\n")
PY
}
BLOCK="$(extract_marked "$SELF" 'ROWP7-CAP-FETCH-BEGIN' 'ROWP7-CAP-FETCH-END')"
[ -n "$BLOCK" ] && pass "0e: the fetch block extracts non-empty" || fail "0e: the fetch block extracts EMPTY"

# ── 1. CONTROL + 4. MUTATION: run the block, then run it with the block deleted ─
# A real /bin/sh run of the extracted lines with the same helpers self-update.sh
# defines (fetch/log), a stub curl that serves ANY url, and $WORK where
# self-update puts the atomic script.
run_block() {   # <block-text> <work-dir> <curl-log>
  local block="$1" work="$2" curllog="$3"
  local stubs="$SANDBOX/stubs-$RANDOM"; mkdir -p "$stubs" "$work"
  cat > "$stubs/curl" <<EOF
#!/bin/bash
# stub curl: -fsSL --max-time N URL -o DEST  ->  log the URL, write it
url=""; dest=""; prev=""
for a in "\$@"; do
  [ "\$prev" = "-o" ] && dest="\$a"
  prev="\$a"
done
for a in "\$@"; do case "\$a" in http*) url="\$a" ;; esac; done
echo "\$url" >> "$curllog"
[ -n "\$dest" ] || exit 0
mkdir -p "\$(dirname "\$dest")"
printf '#!/usr/bin/env python3\n# stub fixer served by the harness\n' > "\$dest"
exit 0
EOF
  chmod +x "$stubs/curl"
  log() { echo "[self-update] $*"; }
  export -f log 2>/dev/null || true
  # fetch() is self-update.sh's own helper, verbatim.
  fetch() { "$stubs/curl" -fsSL --max-time 60 "$1" -o "$2"; }
  # shellcheck disable=SC2034
  REPO_RAW="https://raw.githubusercontent.com/trevorotts1/openclaw-onboarding/main"
  WORK="$work"
  # shellcheck disable=SC1090
  eval "$block" >/dev/null 2>&1
  return 0
}

W1="$SANDBOX/work-control"; C1="$SANDBOX/curl-control.log"; : > "$C1"
run_block "$BLOCK" "$W1" "$C1"
if grep -q 'scripts/oc-sqlite-store-cap\.py$' "$C1" && [ -f "$W1/oc-sqlite-store-cap.py" ]; then
  pass "1a: CONTROL -- self-update's fetch block requests oc-sqlite-store-cap.py and lands it in \$WORK (the folder oc-atomic-upgrade.sh is run from)"
else
  fail "1a: CONTROL FAILED -- no fixer fetched or written. URLs seen: $(tr '\n' ' ' < "$C1")"
fi
# The script the fixer would patch beside: prove $WORK is the SCRIPT_DIR it lands in.
cp "$ATOMIC" "$W1/oc-atomic-upgrade.sh"
[ -f "$W1/oc-sqlite-store-cap.py" ] && [ -f "$W1/oc-atomic-upgrade.sh" ] \
  && pass "1b: the fixer sits beside oc-atomic-upgrade.sh in \$WORK (STEP 7c's \$SCRIPT_DIR)" \
  || fail "1b: the fixer is NOT beside the atomic script"

# MUTATION: the block deleted must turn 1a RED on the SAME harness.
W2="$SANDBOX/work-mutant"; C2="$SANDBOX/curl-mutant.log"; : > "$C2"
run_block "" "$W2" "$C2"
if grep -q 'scripts/oc-sqlite-store-cap\.py$' "$C2" || [ -f "$W2/oc-sqlite-store-cap.py" ]; then
  fail "4a: MUTATION FAILED -- the fixer was fetched WITHOUT the block, so 1a proves nothing"
else
  pass "4a: MUTATION -- with the block deleted the fixer is never fetched (1a is caused by the block)"
fi

# ── 2 + 3. the atomic step: runs the fixer when present, WARNS when absent ────
# Invoke the real step from a copy of the marker block with tiny stand-ins for
# the two variables and python3, so the assertion is on OBSERVED argv.
run_step() {   # <dir-with-or-without-fixer> -> prints the step's output
  local dir="$1"; local state; state="$(mktemp -d "$SANDBOX/step.XXXXXX")"
  local stubs; stubs="$(mktemp -d "$SANDBOX/stubs-step.XXXXXX")"
  cat > "$stubs/python3" <<EOF
#!/bin/bash
for a in "\$@"; do printf '%s\n' "\$a"; done >> "$state/python_argv"
exit 0
EOF
  chmod +x "$stubs/python3"
  cp "$ATOMIC" "$dir/oc-atomic-upgrade.sh"
  # the script's own _warn, so the absent-fixer line is the real one, not a
  # "command not found" from the harness; then the marked block, marker lines
  # themselves removed (NOT first/last line: the markers wrap the whole if/fi).
  grep -m1 '^_warn() ' "$ATOMIC" > "$dir/step.sh"
  grep -m1 '^_err() ' "$ATOMIC" >> "$dir/step.sh" || true
  grep -m1 '^_ok() ' "$ATOMIC" >> "$dir/step.sh" || true
  echo '_rollback() { echo "ROLLBACK: $1"; return 78; }' >> "$dir/step.sh"
  echo 'run_step_body() {' >> "$dir/step.sh"
  python3 - "$ATOMIC" "$dir/step.sh" <<'PY'
import sys
src, dst = sys.argv[1:3]
out, on = [], False
for line in open(src, encoding="utf-8"):
    if "ROWP7-CAP-STEP-BEGIN" in line: on = True; continue
    if "ROWP7-CAP-STEP-END" in line: on = False; continue
    if on: out.append(line)
open(dst, "a", encoding="utf-8").write("".join(out) + "}\nrun_step_body\n")
PY
  SCRIPT_DIR="$dir" OC_ROOT_DIR="/nonexistent-root" SUP_PREFIX="/nonexistent-prefix" \
    PATH="$stubs:/usr/bin:/bin" bash "$dir/step.sh" 2>&1
  echo "ARGV:$(cat "$state/python_argv" 2>/dev/null | tr '\n' ' ')"
}

D_YES="$SANDBOX/with-fixer"; mkdir -p "$D_YES"
printf '#!/usr/bin/env python3\n' > "$D_YES/oc-sqlite-store-cap.py"
OUT_YES="$(run_step "$D_YES")"
if grep -q 'oc-sqlite-store-cap\.py --no-restart --root /nonexistent-root --prefix /nonexistent-prefix' <<<"$OUT_YES"; then
  pass "2a: with the fixer beside it, step 7c runs it with --no-restart, the root and the supervisor prefix"
else
  fail "2a: step 7c did not run the fixer as expected. Output: $OUT_YES"
fi

D_NO="$SANDBOX/no-fixer"; mkdir -p "$D_NO"
OUT_NO="$(run_step "$D_NO")"
if grep -qi 'oc-sqlite-store-cap.py is not beside this script' <<<"$OUT_NO" \
   && grep -qi 'NOT re-applied' <<<"$OUT_NO"; then
  pass "3a: NEGATIVE -- without the fixer step 7c warns in words (the defect was a silent skip)"
else
  fail "3a: the silent-skip defect is still there -- no warning when the fixer is absent. Output: $OUT_NO"
fi
if grep -q 'ARGV:' <<<"$OUT_NO" && ! grep -q 'ARGV:.*oc-sqlite-store-cap' <<<"$OUT_NO"; then
  pass "3b: and it really did NOT run a fixer"
else
  fail "3b: the absent-fixer path still tried to run something. Output: $OUT_NO"
fi

# ── 5. the update-skills roll path still runs it (regression pin) ─────────────
if grep -q 'oc-sqlite-store-cap.py' "$REPO_ROOT/update-skills.sh" \
   && python3 - "$REPO_ROOT/update-skills.sh" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read()
i = s.find("_SQLITE_CAP=")
assert i > 0, "the updater no longer runs the fixer"
# it must come before the content-recheck early exit
assert s.find("_SQLITE_CAP=") < s.find("CONTENT RECHECK (stamp already current"), "the fixer moved after the content-recheck exit"
PY
then
  pass "5a: update-skills.sh still runs the fixer, before the content-recheck early exit"
else
  fail "5a: the roll path no longer runs the fixer (or moved after the early exit)"
fi

# ── 6. the guard is registered so CI runs this file ─────────────────────────
if python3 - "$REPO_ROOT/scripts/ci/fast-guards.json" <<'PY'
import json, sys
for g in json.load(open(sys.argv[1])):
    if g.get("name") == "rowp7-sqlite-cap-on-upgrade":
        assert g["script"] == "scripts/ci/fast-guards.d/rowp7-sqlite-cap-on-upgrade.sh"
        for ev in ("push", "pull_request"):
            paths = g["events"][ev]["paths"]
            assert "scripts/self-update.sh" in paths, "self-update.sh missing from %s paths" % ev
            assert "scripts/oc-atomic-upgrade.sh" in paths
        sys.exit(0)
sys.exit(1)
PY
then
  pass "6a: fast-guards.json registers this unit on both self-update.sh and oc-atomic-upgrade.sh"
else
  fail "6a: this unit is not registered in scripts/ci/fast-guards.json"
fi

echo ""
echo "=== ROW-P7: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
