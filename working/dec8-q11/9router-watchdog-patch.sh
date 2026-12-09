#!/bin/bash
# 9router-watchdog-patch.sh - apply the two December 7 fixes the home-folder wipe reverted.
#
# Q11 (ROW Q11): "one watchdog setting is still reverted" (ALL-TREVOR-ORDERS-STATUS.md Q11, audit
# row P10#63 / LOST-WORK-AUDIT R1). The live ~/.local/bin/9router-watchdog.sh is the October 6
# copy: PROBE_TIMEOUT default 10, no single-run lock. Both December 7 patches forward-apply
# cleanly (measured Dec 9 2026, see the ticket), so nothing is retyped here: this tool applies
# the two recorded patches IN ORDER and proves the result.
#
# Source patches (shipped beside this tool in patches/, byte-identical in effect to
# the Dec 7 originals kept in the room's control folder on the portable drive):
#   patches/9router-watchdog-probe-timeout-20261207.patch   PROBE_TIMEOUT 10 -> 60 (Trevor Dec 7 6:09 AM
#       "fix the 9 router watch dog now"; a 10s probe read SLOW as HUNG and kickstarted the
#       router 49 times Dec 6-7, killing every builder stream)
#   patches/9router-watchdog-single-run-lock-20261207.patch single-run lock (a 60s probe can outlast the
#       1-minute cron cadence; two cycles could both kickstart)
# The vendored copies use relative headers so the tool and its test run anywhere,
# including CI (the fast-guards workflow runs on Ubuntu, with no live watchdog and
# no portable drive). Q11_PATCHDIR still overrides the directory.
#
# DRY RUN BY DEFAULT. Nothing is written until --apply. --apply keeps a timestamped copy of the
# live file, applies both patches, then proves: PROBE_TIMEOUT default is 60, RUNLOCK present,
# `bash -n` passes, and `--dry-run` still decides without calling launchctl.
# --rollback restores the newest kept copy.
#
# Exit: 0 applied (or dry run would apply) | 1 nothing to do or a proof failed | 2 error
#       (patch missing, live file missing, a patch did not apply forward).
#
# Nothing here is installed by CI: this is a CANDIDATE (working/dec8-q11/). Running --apply on
# Trevor's Mac is his word (dec8 addendum Part D line 12); until then --dry-run only.
set -uo pipefail

# Patches ship beside this tool (patches/). Q11_PATCHDIR overrides for a Mac run
# that prefers the room's control-folder originals instead.
SELF_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
LIVE="${Q11_WATCHDOG:-$HOME/.local/bin/9router-watchdog.sh}"
PATCHDIR="${Q11_PATCHDIR:-$SELF_DIR/patches}"
P1="$PATCHDIR/9router-watchdog-probe-timeout-20261207.patch"
P2="$PATCHDIR/9router-watchdog-single-run-lock-20261207.patch"

die() { echo "ERROR: $*" >&2; exit 2; }
note() { echo "$*"; }

apply=0; rollback=0
for a in "$@"; do
  case "$a" in
    --apply) apply=1 ;;
    --rollback) rollback=1 ;;
    --dry-run) apply=0 ;;
    *) die "unknown argument $a (use --dry-run or --apply or --rollback)" ;;
  esac
done

[ -f "$LIVE" ] || die "live watchdog not found: $LIVE (set Q11_WATCHDOG)"
[ -f "$P1" ] || die "patch not found: $P1 (set Q11_PATCHDIR)"
[ -f "$P2" ] || die "patch not found: $P2"

backup_of() { ls -1t "$(dirname "$LIVE")"/.9router-watchdog.sh.q11-before-* 2>/dev/null | head -1; }

if [ "$rollback" = "1" ]; then
  b="$(backup_of)"
  [ -n "$b" ] || die "no kept copy ($(dirname "$LIVE")/.9router-watchdog.sh.q11-before-*) to roll back to"
  cp -p "$b" "$LIVE" || die "could not restore $b"
  bash -n "$LIVE" || die "restored file does not parse: $LIVE"
  note "ROLLBACK: $LIVE restored from $b"
  exit 0
fi

# What is true now (read-only), both settings named separately.
now_timeout="$(sed -n 's/^PROBE_TIMEOUT="\${R9W_PROBE_TIMEOUT:-\([0-9][0-9]*\)}".*/\1/p' "$LIVE" | head -1)"
if grep -q '^RUNLOCK=' "$LIVE"; then now_lock=present; else now_lock=absent; fi
note "NOW   PROBE_TIMEOUT default=${now_timeout:-unknown} lock=$now_lock"

# Forward-apply test on a copy first (read-only for the live file). patch --dry-run semantics.
td="$(mktemp -d "${TMPDIR:-/tmp}/q11-watchdog.XXXXXX")" || die "no temp dir"
trap 'rm -rf "$td"' EXIT
cp "$LIVE" "$td/w.sh" || die "cannot copy the live file"
if ! patch -s -p0 --forward --dry-run "$td/w.sh" "$P1" >/dev/null 2>&1; then
  die "patch 1 (probe timeout) does not apply forward to $LIVE: someone already changed it or it differs from the October 6 copy"
fi
if ! patch -s -p0 --forward "$td/w.sh" "$P1" >/dev/null 2>&1; then die "patch 1 dry-run passes but the real apply failed"; fi
if ! patch -s -p0 --forward --dry-run "$td/w.sh" "$P2" >/dev/null 2>&1; then
  die "patch 2 (single-run lock) does not apply forward after patch 1"
fi
patch -s -p0 --forward "$td/w.sh" "$P2" >/dev/null 2>&1 || die "patch 2 dry-run passes but the real apply failed"
bash -n "$td/w.sh" || die "patched copy does not parse (patches produced invalid shell)"
new_timeout="$(sed -n 's/^PROBE_TIMEOUT="\${R9W_PROBE_TIMEOUT:-\([0-9][0-9]*\)}".*/\1/p' "$td/w.sh" | head -1)"
[ "$new_timeout" = "60" ] || die "after both patches PROBE_TIMEOUT default is '${new_timeout:-missing}', expected 60"
grep -q '^RUNLOCK=' "$td/w.sh" || die "after both patches the single-run lock is missing"

if [ "$apply" = "0" ]; then
  note "WOULD APPLY both patches to $LIVE -> PROBE_TIMEOUT default=60, lock=present"
  exit 0
fi

keep="$(dirname "$LIVE")/.9router-watchdog.sh.q11-before-$(date +%Y%m%dT%H%M%S)"
cp -p "$LIVE" "$keep" || die "cannot keep a copy at $keep"
cat "$td/w.sh" > "$LIVE" || { cp -p "$keep" "$LIVE"; die "write to $LIVE failed; restored from $keep"; }
bash -n "$LIVE" || { cp -p "$keep" "$LIVE"; die "written file does not parse; restored from $keep"; }
"$LIVE" --dry-run >/dev/null 2>&1; rc=$?
if [ "$rc" -gt 1 ]; then cp -p "$keep" "$LIVE"; die "the patched tool's --dry-run exited $rc; restored from $keep"; fi
note "APPLIED PROBE_TIMEOUT default=60 lock=present copy=$keep"
exit 0
