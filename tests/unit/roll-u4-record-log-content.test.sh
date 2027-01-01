#!/usr/bin/env bash
# tests/unit/roll-u4-record-log-content.test.sh
# Updater fixes for N4, N10 and N5 (FEATURE-FIX 2026-12-31 section 6, unit U4).
#
#   N4  A short content-current run must not replace the full run record with a
#       one-step record: the previous run's step results and coreCompany status
#       are carried forward, marked carried:true (with carried_from), on the
#       running write and on the finished write. A full run still writes its own
#       fresh results (no carried).
#   N10 The run record names a readable log_path: the file stdout is redirected
#       to (the caller's job log) when fd 1 is a regular file, else LOG_FILE.
#   N5  The same-version decision hashes the real installed folders: deleting
#       one file from an installed skill makes the content recheck and the
#       pre-copy proof refuse to call that skill unchanged, so the copy loop
#       re-copies it and the file is back. The interactive same-version path
#       must enter the content recheck when a force re-install is declined
#       instead of exiting 0 unverified.
#
# METHOD: the ONB-RUNRECORD block and the recheck / pre-copy / copy-skip blocks
# are extracted verbatim from update-skills.sh by their anchors, so the real
# code runs. Hermetic mktemp fixture only (synthetic skills 30-fixture-a and
# 86-fixture-skill, standing in for any shipped numbered skill).
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO/update-skills.sh"
HASH="$REPO/scripts/skill-content-hash.sh"
T="$(mktemp -d "${TMPDIR:-/tmp}/roll-u4.XXXXXX")" || exit 2
trap 'chmod -R u+rwx "$T" 2>/dev/null; rm -rf "$T"' EXIT
PASS=0; FAIL=0
ok()  { PASS=$((PASS + 1)); echo "  PASS: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

field() { python3 -I -c 'import json,sys
try: d=json.load(open(sys.argv[1]))
except Exception: print("NOFILE"); sys.exit(0)
v=d
for k in sys.argv[2].split("."):
    if isinstance(v,dict) and k in v: v=v[k]
    else: print("MISSING"); sys.exit(0)
if v is None: print("null")
elif isinstance(v,bool): print("true" if v else "false")
else: print(v)' "$1" "$2"; }

# ---------------------------------------------------------------- N4 + N10 --
BLK="$T/blk.sh"
awk '/^#=== BEGIN ONB-RUNRECORD ===$/,/^#=== END ONB-RUNRECORD ===$/' "$SRC" > "$BLK"
if [ ! -s "$BLK" ]; then echo "FAIL: ONB-RUNRECORD block missing in update-skills.sh"; exit 1; fi
bash -n "$BLK" || { echo "FAIL: ONB-RUNRECORD block not valid bash"; exit 1; }
ok "ONB-RUNRECORD block extracted and parses"

# one run: $1=dir $2=mode(full|current|fatal) $3=started_at ; prints rc=<rc>.
# Each mode is one child shell (its own $$), so the step file path matches the
# writer's. The running-state record is snapshotted before the finished write.
do_run() {
  local d="$1" mode="$2"
  SKILLS_DIR="$d" RELEASE_REF="4bd5da70aaaa" ONBOARDING_VERSION="v9.9.9" LOG_FILE="$d/update.log" \
  OC_CONFIG="$d" BLK="$BLK" MODE="$mode" RUN_START="$3" bash -c '
    source "$BLK"
    _OC_RUN_RECORD_ARMED=1
    _OC_RUN_RECORD_STARTED_AT="$RUN_START"
    oc_run_record_write running "" || exit 90
    mkdir -p "$OC_CONFIG/logs"
    cp "$SKILLS_DIR/.onboarding-last-run.json" "$OC_CONFIG/.running-snapshot.json" 2>/dev/null || true
    SF="$OC_CONFIG/logs/.dec8-steps-$$"
    case "$MODE" in
      full)
        printf "1\tagent-limit\tok\tcap check ran\n2\tdepartments\tok\tok\n3\tsop-files\tok\tok\n4\tshared-files\tok\tok\n5\tcommand-center\tok\tok\n6\tcore-company\tok\tconsolidated\n7\tcore-files\tok\tok\n8\tpersonas\tok\tok\n9\tembeddings\tok\tok\n10\tcount-check\tok\tok\n" > "$SF"
        _OC_CC_STATUS="consolidated"; _OC_CC_LIVE="10"; _OC_CC_EXPECTED="10"
        rc=0 ;;
      current)
        _OC_RUN_RECORD_CARRY=1
        printf "1\tagent-limit\tok\tcap check ran\n" > "$SF"
        rc=0 ;;
      fatal)
        rc=78 ;;
    esac
    trap "oc_run_record_write finished \$rc" EXIT
    exit "$rc"
  ' 2>/dev/null
  echo "rc=$?"
}

d="$T/n4"; mkdir -p "$d"
prior_start="2026-12-30T10:00:00Z"
rc="$(do_run "$d" full "$prior_start")"
f="$d/.onboarding-last-run.json"
[ "$rc" = "rc=0" ] && [ "$(field "$f" state)" = "finished" ] && [ "$(field "$f" steps.core-company)" = "ok" ] \
  && ok "N4 fixture: full run records every step" || bad "N4 fixture full run: $rc $(cat "$f" 2>&1)"
[ "$(field "$f" coreCompany.status)" = "consolidated" ] && [ "$(field "$f" coreCompany.live)" = "10" ] \
  && ok "N4 fixture: full run records coreCompany consolidated live/expected" || bad "N4 fixture coreCompany"
prior_finished="$(field "$f" finished_at)"

# same-version short run (content-current exit): only agent-limit is recorded
# this time; the running write alone already keeps the prior results.
rc="$(do_run "$d" current "2026-12-30T11:00:00Z")"
snap="$d/.running-snapshot.json"
[ "$rc" = "rc=0" ] && ok "N4 short run exits 0" || bad "N4 short run rc=$rc"
[ "$(field "$snap" state)" = "running" ] && [ "$(field "$snap" exit_code)" = "null" ] \
  && ok "N4 running record is still state running with no exit code" || bad "N4 running state wrong: $(cat "$snap" 2>&1)"
[ "$(field "$snap" carried)" = "true" ] && [ "$(field "$snap" steps.core-company)" = "ok" ] \
  && [ "$(field "$snap" steps.personas)" = "ok" ] \
  && ok "N4 running write keeps prior step results (carried:true)" || bad "N4 running write lost prior steps: $(cat "$snap" 2>&1)"
for step in core-company sop-files personas command-center; do
  [ "$(field "$f" "steps.$step")" = "ok" ] && ok "N4 short run carries prior step $step" || bad "N4 short run lost step $step"
done
[ "$(field "$f" steps.agent-limit)" = "ok" ] && ok "N4 short run keeps this run agent-limit step" || bad "N4 agent-limit missing"
[ "$(field "$f" carried)" = "true" ] && ok "N4 short record marked carried:true" || bad "N4 carried flag: $(field "$f" carried)"
[ "$(field "$f" carried_from.finished_at)" = "$prior_finished" ] && [ "$(field "$f" carried_from.exit_code)" = "0" ] \
  && ok "N4 carried_from names the full run it came from" || bad "N4 carried_from wrong: $(field "$f" carried_from.finished_at)"
[ "$(field "$f" coreCompany.status)" = "consolidated" ] && [ "$(field "$f" coreCompany.live)" = "10" ] \
  && ok "N4 short run keeps coreCompany consolidated (not not-run)" || bad "N4 coreCompany: $(field "$f" coreCompany.status)"
[ "$(field "$f" exit_code)" = "0" ] && [ "$(field "$f" finished_at)" != "null" ] \
  && [ "$(field "$f" started_at)" = "2026-12-30T11:00:00Z" ] && [ "$(field "$f" carried_from.started_at)" = "$prior_start" ] \
  && ok "N4 short run records its own exit_code/start/finish and carried_from the prior run" || bad "N4 short run exit/finish wrong"
[ "$(field "$f" version)" = "v9.9.9" ] && [ "$(field "$f" pinned_sha)" = "4bd5da70aaaa" ] \
  && ok "N4 short run keeps current version/pin" || bad "N4 short run version/pin wrong"

# chain: a second short run stays carried_from the original full run
rc="$(do_run "$d" current "2026-12-30T12:00:00Z")"
[ "$rc" = "rc=0" ] && [ "$(field "$f" carried)" = "true" ] && [ "$(field "$f" carried_from.finished_at)" = "$prior_finished" ] \
  && [ "$(field "$f" steps.core-company)" = "ok" ] \
  && ok "N4 second short run still carries the original full run" || bad "N4 carry chain broke"

# a short fatal exit with no steps (armed, exit 78) also keeps the prior steps
rc="$(do_run "$d" fatal "2026-12-30T13:00:00Z")"
[ "$rc" = "rc=78" ] && [ "$(field "$f" exit_code)" = "78" ] && [ "$(field "$f" carried)" = "true" ] \
  && [ "$(field "$f" steps.core-company)" = "ok" ] \
  && ok "N4 short fatal exit preserves the full record and records exit 78" || bad "N4 fatal short exit record wrong: $rc $(cat "$f")"

# a full run writes its own fresh record (no carried from the old one)
d3="$T/n4full"; mkdir -p "$d3"
rc="$(do_run "$d3" full "2026-12-31T01:00:00Z")"
f3="$d3/.onboarding-last-run.json"
[ "$rc" = "rc=0" ] && [ "$(field "$f3" carried)" = "MISSING" ] && [ "$(field "$f3" steps.count-check)" = "ok" ] \
  && ok "N4 full run writes fresh results with no carried flag" || bad "N4 full run wrongly carried: $(cat "$f3")"

# N10: log_path names a readable path (LOG_FILE when stdout is not a regular file)
[ "$(field "$f" log_path)" = "$d/update.log" ] && [ -r "$d/update.log" ] \
  && ok "N10 record log_path is the readable LOG_FILE when stdout is not a file" || bad "N10 log_path: $(field "$f" log_path)"
# N10: when stdout IS redirected to a regular file, that real log path is captured
d4="$T/n10"; mkdir -p "$d4"
( SKILLS_DIR="$d4" RELEASE_REF="4bd5da70aaaa" ONBOARDING_VERSION="v9.9.9" LOG_FILE="$d4/fallback.log" OC_CONFIG="$d4" \
  BLK="$BLK" _OC_RUN_RECORD_ARMED=1 _OC_RUN_RECORD_STARTED_AT="2026-12-31T02:00:00Z" bash -c '
    source "$BLK"
    oc_run_record_write running ""
    oc_run_record_write finished 0
  ' ) > "$d4/job.log" 2>&1
[ "$(field "$d4/.onboarding-last-run.json" log_path)" = "$d4/job.log" ] && [ -r "$d4/job.log" ] \
  && ok "N10 record log_path captures the real stdout log file (roll job log)" \
  || bad "N10 redirected log_path: $(field "$d4/.onboarding-last-run.json" log_path)"

# ---------------------------------------------------------------- N5 -------
RECHECK="$T/recheck.sh"
awk '/^  _RC_UNCHANGED_SKILLS=" "$/{on=1} /^  # v10\.15\.48 \(FIX 1\)/{on=0} on{print}' "$SRC" > "$RECHECK"
PRECOPY="$T/precopy.sh"
awk '/^  # M6 \(canary-r6 duration\): prove per-skill/{on=1} /^  # Copy new skills$/{on=0} on{print}' "$SRC" > "$PRECOPY"
HELPERS="$T/helpers.sh"
awk '/^  _rc_shipped_excluded_same\(\)/{on=1} /^  if \[ "\$\{_SAME_VERSION_RECHECK:-0\}" -eq 1 \]/{on=0} on{print}' "$SRC" > "$HELPERS"
SKIPBLK="$T/skip.sh"
awk '/^    # ONB-FASTUPDATE: same-version recheck proved/{on=1} /^    # Remove old version if exists\./{on=0} on{print}' "$SRC" > "$SKIPBLK"
if [ ! -s "$RECHECK" ] || [ ! -s "$PRECOPY" ] || [ ! -s "$HELPERS" ] || [ ! -s "$SKIPBLK" ]; then
  bad "N5 anchors missing in update-skills.sh"; echo "RESULT: FAIL"; exit 1
fi
bash -n "$RECHECK" && bash -n "$PRECOPY" && bash -n "$HELPERS" && bash -n "$SKIPBLK" \
  && ok "N5 blocks extracted and parse" || { bad "N5 blocks do not parse"; echo "RESULT: FAIL"; exit 1; }

# The pre-copy content proof hashes the real installed folder, not a stored
# manifest: it must run skill-content-hash.sh on $SKILLS_DIR.
grep -q 'bash "\$_CONTENT_HASH_SCRIPT" "\$SKILLS_DIR"' "$PRECOPY" && ! grep -q 'onboarding-content-manifest' "$PRECOPY" \
  && ok "N5 proof hashes the real installed folder (skill-content-hash.sh \$SKILLS_DIR)" \
  || bad "N5 proof does not hash the real installed folder"

REL="$T/release"; BOX="$T/box/skills"; VER="v28.0.9"
mkdir -p "$REL/30-fixture-a" "$REL/86-fixture-skill/scripts"
echo "# 30-fixture-a" > "$REL/30-fixture-a/SKILL.md"
echo "v1.0.25" > "$REL/86-fixture-skill/skill-version.txt"
echo "# 86-fixture-skill" > "$REL/86-fixture-skill/SKILL.md"
echo "# studio doc" > "$REL/86-fixture-skill/STUDIO.md"
echo "echo run" > "$REL/86-fixture-skill/scripts/run.sh"
mkdir -p "$BOX"; cp -R "$REL"/. "$BOX"/
rm "$BOX/86-fixture-skill/STUDIO.md"                 # the N5 state: one shipped file missing
for s in 30-fixture-a 86-fixture-skill; do : > "$BOX/$s/.wired-$VER"; done
SRC_MANIFEST="$(bash "$HASH" "$REL")"

run_recheck() {
  SKILLS_DIR="$1" EXTRACTED_DIR="$REL" ONBOARDING_VERSION="$VER" SRC_MANIFEST="$SRC_MANIFEST" \
  _CONTENT_HASH_SCRIPT="$HASH" TARGET_RECHECK="$RECHECK" bash -c '
    set -u
    _SAME_VERSION_RECHECK=1
    _ocs_tree_in_sync() { return 0; }
    oc_skill_is_client_made() { return 1; }
    _cc_currency_probe() { return 0; }; _sop_library_currency_probe() { return 0; }
    _persona_index_currency_probe() { return 0; }; _weekly_cron_currency_probe() { return 0; }
    _agents_md_hygiene_probe() { return 0; }; _pending_flag_currency_probe() { return 0; }
    _cc_interview_flag_probe() { return 0; }
    _cc_stamp_probe() { return 0; }
    _content_current_exit() { echo "STATE content-current-exit"; exit 0; }
    source "$TARGET_RECHECK"
    echo "STATE drift=[$(echo $_RECHECK_DRIFT)]"
    echo "STATE unchanged=[$(echo $_RC_UNCHANGED_SKILLS)]"
  ' 2>&1
}
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'STATE drift=\[86-fixture-skill\]' \
  && ok "N5 recheck reports the skill with the missing file as drifted" || bad "N5 recheck drift wrong: $(echo "$out" | grep 'STATE')"
echo "$out" | grep -q 'STATE unchanged=\[30-fixture-a\]' \
  && ok "N5 recheck marks only the intact skill unchanged" || bad "N5 recheck unchanged wrong: $(echo "$out" | grep unchanged)"
echo "$out" | grep -q 'content-current-exit' \
  && bad "N5 recheck wrongly took the content-current exit with a file missing" \
  || ok "N5 recheck does not exit content-current with a file missing"

run_precopy() {
  SKILLS_DIR="$1" EXTRACTED_DIR="$REL" SRC_MANIFEST="$SRC_MANIFEST" \
  _CONTENT_HASH_SCRIPT="$HASH" HELPERS="$HELPERS" PRECOPY="$PRECOPY" bash -c '
    set -u
    _RC_UNCHANGED_SKILLS=" "
    source "$HELPERS"
    source "$PRECOPY"
    echo "STATE ready=${_RC_UNCHANGED_READY:-}"
    echo "STATE unchanged=[$(echo $_RC_UNCHANGED_SKILLS)]"
  ' 2>&1
}
out="$(run_precopy "$BOX")"
echo "$out" | grep -q 'STATE unchanged=\[30-fixture-a\]' \
  && ok "N5 pre-copy proof skips only the intact skill" || bad "N5 pre-copy proof: $(echo "$out" | grep STATE)"
echo "$out" | grep -q '86-fixture-skill' && bad "N5 pre-copy proof wrongly skipped 86-fixture-skill" \
  || ok "N5 pre-copy proof does not skip the skill with the missing file (copy goes ahead)"

run_copyloop() {
  SKILLS_DIR="$1" UNCH="$2" SKIPBLK="$SKIPBLK" bash -c '
    set -u
    _RC_UNCHANGED_READY=1
    _RC_UNCHANGED_SKILLS="$UNCH"
    obs_set_status() { :; }
    for SKILL_NAME in 30-fixture-a 86-fixture-skill; do
      source "$SKIPBLK"
      echo "STATE WOULD-COPY $SKILL_NAME"
    done
  ' 2>&1
}
unch="$(echo "$out" | sed -n 's/.*STATE unchanged=\[\(.*\)\]/\1/p')"
cl="$(run_copyloop "$BOX" " $unch ")"
copied="$(echo "$cl" | sed -n 's/^STATE WOULD-COPY //p' | tr '\n' ' ')"
[ "$copied" = "86-fixture-skill " ] \
  && ok "N5 copy loop re-copies the skill with the missing file" || bad "N5 copy loop would copy: [$copied]"

# the copy loop's own action restores the file; the digest then equals source
rm -rf "$BOX/86-fixture-skill" && cp -R "$REL/86-fixture-skill" "$BOX/" && : > "$BOX/86-fixture-skill/.wired-$VER"
[ -f "$BOX/86-fixture-skill/STUDIO.md" ] \
  && [ "$(bash "$HASH" "$BOX" | grep '^86-fixture-skill|')" = "$(printf '%s\n' "$SRC_MANIFEST" | grep '^86-fixture-skill|')" ] \
  && ok "N5 after the re-copy the missing file is back and the real folder digest equals source" \
  || bad "N5 restore check failed"
out="$(run_recheck "$BOX")"
echo "$out" | grep -q 'content-current-exit' \
  && ok "N5 recheck is content-current again once the file is back" || bad "N5 recheck after restore: $(echo "$out" | grep STATE)"

# N5 same-version interactive path: declining a force re-install enters the
# content recheck (which hashes the installed folders) instead of exiting 0.
TTYBLK="$T/ttybranch.sh"
awk '/# TTY GUARD \(v17\.0\.18\): a re-roll at the SAME version/{on=1} on && /^      else$/{exit} on{print}' "$SRC" > "$TTYBLK"
grep -q '_SAME_VERSION_RECHECK=1' "$TTYBLK" \
  && ok "N5 same-version TTY decline sets _SAME_VERSION_RECHECK=1 (verify installed content)" \
  || bad "N5 same-version TTY decline still skips content verification"

echo "passed=$PASS failed=$FAIL"
[ "$FAIL" -eq 0 ]
