#!/usr/bin/env bash
# tests/unit/update-skills-run-record.test.sh
# ONB-RUNRECORD: update-skills.sh writes skills/.onboarding-last-run.json
# ("running" at start, replaced by "finished" + real exit code by the EXIT trap).
# A killed (SIGKILL) run must leave the "running" record behind.
set -uo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO_ROOT/update-skills.sh"
PASS=0; FAIL=0
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
ok()  { PASS=$((PASS + 1)); echo "  PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

BLK="$TMP/blk.sh"
awk '/^#=== BEGIN ONB-RUNRECORD ===$/,/^#=== END ONB-RUNRECORD ===$/' "$SRC" > "$BLK"
if [ ! -s "$BLK" ]; then echo "FAIL: ONB-RUNRECORD block missing in update-skills.sh"; exit 1; fi
bash -n "$BLK" || { echo "FAIL: block not valid bash"; exit 1; }
grep -q 'oc_run_record_write finished "\$_rc"' "$SRC" && ok "EXIT trap writes the finished record" || bad "EXIT trap does not write the record"
grep -q 'oc_run_record_write running' "$SRC" && ok "running record written at start" || bad "no running record at start"

field() { python3 -I -c 'import json,sys;v=json.load(open(sys.argv[1])).get(sys.argv[2]);print("null" if v is None else v)' "$1" "$2"; }

run_case() { # $1=name $2=exit code
  local d="$TMP/$1"; mkdir -p "$d"
  ( SKILLS_DIR="$d"; RELEASE_REF="4bd5da70aaaa"; ONBOARDING_VERSION="v9.9.9"
    source "$BLK"
    trap 'rc=$?; oc_run_record_write finished "$rc"; exit "$rc"' EXIT
    _OC_RUN_RECORD_STARTED_AT="2026-12-07T00:00:00Z"; _OC_RUN_RECORD_ARMED=1
    oc_run_record_write running ""
    [ "$(field "$d/.onboarding-last-run.json" state)" = running ] || exit 99
    exit "$2" ) 
  echo $?
}
for rc in 0 2 75 1; do
  got="$(run_case "c$rc" "$rc" | tail -1)"
  f="$TMP/c$rc/.onboarding-last-run.json"
  [ "$got" = "$rc" ] && ok "rc $rc preserved" || bad "rc $rc became $got"
  [ "$(field "$f" state)" = finished ] && ok "rc $rc state finished" || bad "rc $rc state wrong"
  [ "$(field "$f" exit_code)" = "$rc" ] && ok "rc $rc recorded" || bad "rc $rc not recorded"
  [ "$(field "$f" pinned_sha)" = 4bd5da70aaaa ] && [ "$(field "$f" version)" = v9.9.9 ] && ok "rc $rc pin+version" || bad "rc $rc pin/version"
  [ "$(field "$f" finished_at)" != null ] && ok "rc $rc finished_at set" || bad "rc $rc no finished_at"
done

# killed run: SIGKILL leaves the running record, with no exit code or end time
d="$TMP/killed"; mkdir -p "$d"
( SKILLS_DIR="$d"; RELEASE_REF="4bd5da70aaaa"; ONBOARDING_VERSION="v9.9.9"
  source "$BLK"
  trap 'oc_run_record_write finished "$?"' EXIT
  _OC_RUN_RECORD_STARTED_AT="2026-12-07T00:00:00Z"; _OC_RUN_RECORD_ARMED=1
  oc_run_record_write running ""
  sleep 30 ) &
sleep 2
pkill -KILL -P $! sleep 2>/dev/null; kill -KILL $! 2>/dev/null; wait $! 2>/dev/null
f="$d/.onboarding-last-run.json"
[ "$(field "$f" state)" = running ] && ok "killed run leaves state running" || bad "killed run record: $(cat "$f" 2>&1)"
[ "$(field "$f" exit_code)" = null ] && [ "$(field "$f" finished_at)" = null ] && ok "killed run has no end" || bad "killed run claims an end"

# Real oc_update_exit_trap + oc_install_signal_traps from update-skills.sh:
# a run stopped by TERM/HUP/INT must be recorded finished with 143/129/130.
FN="$TMP/fn.sh"
awk '/^oc_update_exit_trap\(\) \{$/,/^\}$/' "$SRC" > "$FN"
awk '/^oc_install_signal_traps\(\) \{$/,/^\}$/' "$SRC" >> "$FN"
grep -q '^  oc_install_signal_traps$' "$SRC" && ok "main installs the signal traps" || bad "main does not install signal traps"
sig_case() { # $1=SIG $2=expected rc
  local d="$TMP/sig$1"; mkdir -p "$d"
  cat > "$d/run.sh" <<EOS
SKILLS_DIR="$d"; RELEASE_REF="4bd5da70aaaa"; ONBOARDING_VERSION="v9.9.9"
source "$BLK"; source "$FN"
oc_skill_box_state_on_exit() { return 0; }; release_update_lock() { return 0; }
trap oc_update_exit_trap EXIT; oc_install_signal_traps
_OC_RUN_RECORD_STARTED_AT="2026-12-07T00:00:00Z"; _OC_RUN_RECORD_ARMED=1
oc_run_record_write running ""
kill -$1 \$\$
sleep 5
exit 0
EOS
  bash "$d/run.sh"; local rc=$?
  local f="$d/.onboarding-last-run.json"
  [ "$rc" = "$2" ] && ok "SIG$1 exit status $2" || bad "SIG$1 exit status $rc (want $2)"
  [ "$(field "$f" state)" = finished ] && [ "$(field "$f" exit_code)" = "$2" ] && ok "SIG$1 recorded finished exit_code $2" || bad "SIG$1 record: $(cat "$f" 2>&1)"
}
sig_case TERM 143; sig_case HUP 129; sig_case INT 130

# not armed (exit before the skills dir is known): nothing written
d="$TMP/unarmed"; mkdir -p "$d"
( SKILLS_DIR="$d"; source "$BLK"; oc_run_record_write finished 0 )
[ ! -e "$d/.onboarding-last-run.json" ] && ok "unarmed run writes nothing" || bad "unarmed run wrote a record"

echo "passed=$PASS failed=$FAIL"
[ "$FAIL" -eq 0 ]
