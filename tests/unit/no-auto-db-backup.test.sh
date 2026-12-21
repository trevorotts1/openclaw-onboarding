#!/usr/bin/env bash
# tests/unit/no-auto-db-backup.test.sh
# Trevor's order (2026-12-21): nothing the updater/installer ships may copy the Command Center
# database on its own (clients ran out of disk). A copy is made only when a person asks.
#
#   T1 backfill-per-dept-healer.sh: default run makes NO database copy (still backs up openclaw.json)
#   T2 --db-backup makes exactly one copy; CC_DB_BACKUP=1 makes one; --dry-run makes none
#   T3 nothing in the repo passes the opt-in to atomic-deploy.sh or backfill-per-dept-healer.sh
#      (with a control search proving the scan can find the pattern when it is there)
#   T4 the updater's atomic-deploy callers pass no backup flag
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
S="$REPO/32-command-center-setup/scripts/backfill-per-dept-healer.sh"
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); echo "  PASS  $1"; }
bad(){ FAIL=$((FAIL+1)); echo "  FAIL  $1"; [ $# -ge 2 ] && echo "        $2"; }
W="$(mktemp -d "${TMPDIR:-/tmp}/onb-no-auto-db-backup.XXXXXX")" || exit 1
trap 'rm -rf "$W"' EXIT

awk '/^DRY_RUN=0$/{f=1} /^if \[\[ ! -f "\$CONFIG_FILE" \]\]/{f=0} f' "$S" > "$W/args.sh"
awk '/^# ---- Backup before any write/{f=1} /^# ---- Run the backfill in Python/{f=0} f' "$S" > "$W/backup.sh"
[ -s "$W/args.sh" ] && [ -s "$W/backup.sh" ] && ok "extracted arg parsing + backup block" || { bad "extract"; exit 1; }

echo fake-db > "$W/mission-control.db"; echo '{}' > "$W/openclaw.json"
run() { # run <env CC_DB_BACKUP or ""> args...
  local envv="$1"; shift
  rm -rf "$W/backups"
  ( set -u; export CC_DB_BACKUP="$envv"; [ -z "$envv" ] && unset CC_DB_BACKUP
    CONFIG_FILE="$W/openclaw.json"; BACKUP_DIR="$W/backups"; CC_DB="$W/mission-control.db"
    set -- "$@"
    . "$W/args.sh"; . "$W/backup.sh" ) >"$W/out.txt" 2>&1
}
dbcopies(){ ls "$W/backups"/*.db 2>/dev/null | wc -l | tr -d ' '; }
cfgcopies(){ ls "$W/backups"/*.json 2>/dev/null | wc -l | tr -d ' '; }

run "" ; [ "$(dbcopies)" = 0 ] && [ "$(cfgcopies)" = 1 ] && ok "T1 default: no database copy, openclaw.json still backed up" || bad "T1 default" "db=$(dbcopies) cfg=$(cfgcopies) $(cat "$W/out.txt")"
run "" --db-backup ; [ "$(dbcopies)" = 1 ] && ok "T2 --db-backup: exactly one database copy" || bad "T2 flag" "db=$(dbcopies)"
run 1 ; [ "$(dbcopies)" = 1 ] && ok "T2 CC_DB_BACKUP=1: exactly one database copy" || bad "T2 env" "db=$(dbcopies)"
run "" --dry-run ; [ ! -d "$W/backups" ] && ok "T2 --dry-run: nothing written" || bad "T2 dry-run" "$(ls "$W/backups")"

scan() { # lines that pass or set the opt-in, outside this test and docs
  (cd "$REPO" && grep -rIn -E -e '--db-backup|CC_DB_BACKUP' . \
     --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=QUALITY-CONTROL --exclude-dir=evidence \
     --exclude='*.md' --exclude=no-auto-db-backup.test.sh)
}
all="$(scan || true)"
control="$(printf '%s\n' "$all" | grep -c 'backfill-per-dept-healer.sh' || true)"
[ "$control" -ge 1 ] && ok "T3 control: scan finds the opt-in in backfill-per-dept-healer.sh ($control hit(s))" || bad "T3 control scan found nothing; the scan is broken"
others="$(printf '%s\n' "$all" | grep -v '^./32-command-center-setup/scripts/backfill-per-dept-healer.sh:' | grep -v '^$' || true)"
[ -z "$others" ] && ok "T3 no other file passes or sets the opt-in" || bad "T3 something else uses the opt-in" "$others"
# the script itself may only parse/document it, never set it
inner="$(grep -n -E 'export CC_DB_BACKUP|CC_DB_BACKUP=1' "$S" | grep -v -E '^[0-9]+:\s*#' | grep -v 'CC_DB_BACKUP:-' || true)"
[ -z "$inner" ] && ok "T3 backfill script never sets the opt-in itself" || bad "T3 script sets it" "$inner"

calls="$(grep -n -E '"\$bash4" "\$(atomic|atomic_deploy)"' "$REPO/32-command-center-setup/scripts/run-full-install.sh" | grep -E 'db-backup|CC_DB_BACKUP' || true)"
n="$(grep -c -E '"\$bash4" "\$(atomic|atomic_deploy)"' "$REPO/32-command-center-setup/scripts/run-full-install.sh")"
[ -z "$calls" ] && [ "$n" -ge 2 ] && ok "T4 control: $n atomic-deploy calls found, none passes a backup flag" || bad "T4 atomic-deploy callers" "n=$n $calls"

printf '\n== SUMMARY  PASS %d  FAIL %d\n' "$PASS" "$FAIL"; [ "$FAIL" -eq 0 ]
