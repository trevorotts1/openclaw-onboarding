#!/usr/bin/env bash
# Dec 20 2026: macOS privacy (TCC) denies ~/Downloads to the scheduled update.
# update-skills.sh kept the skills rollback in ~/Downloads/openclaw-backups, so the
# next step after the company-folder fix was `mkdir: Permission denied` under
# set -e: the whole update died. Runs the REAL backup block from update-skills.sh
# with Downloads refused (chmod 000) and with Downloads hanging (mkdir sleeps).
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
US="$REPO/update-skills.sh"
PASS=0; FAIL=0
ok()  { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
WORK="$(mktemp -d)"; trap 'chmod -R u+rwx "$WORK" 2>/dev/null; rm -rf "$WORK"' EXIT

if [ "$(id -u)" = 0 ]; then echo "  SKIP: root ignores chmod 000"; exit 0; fi

build() {  # $1 = script path
  { echo 'set -euo pipefail'
    echo 'oc_persist_root(){ return 1; }; _oc_copy_mode(){ return 1; }; oc_copy_run_deny(){ return 1; }'
    sed -n '/^oc_bounded_deadline_helper() {/,/^}/p;/^oc_bounded_run() {/,/^}/p;/^oc_backup_precheck_disk() {/,/^}/p;/^oc_backup_size_kb() {/,/^}/p;/^oc_backup_keep() {/,/^}/p;/^oc_backup_prune() {/,/^}/p' "$US"
    sed -n '/if _SKILLS_BACKUP_ROOT="$(oc_persist_root/,/# END NO-SKILLS-BACKUP-COPY-V1/p' "$US"
    echo 'echo "AFTER-BACKUP root=$_SKILLS_BACKUP_ROOT"'
  } > "$1"
}

H="$WORK/home"; mkdir -p "$H/Downloads" "$H/.openclaw/skills/01-x"; echo hi > "$H/.openclaw/skills/01-x/SKILL.md"
build "$WORK/b.sh"

# 1. Downloads refused (EACCES stands in for TCC's EPERM: both make mkdir fail).
chmod 000 "$H/Downloads"
out="$(HOME="$H" ONBOARDING_DIR="$REPO" SKILLS_DIR="$H/.openclaw/skills" EXTRACTED_DIR="$WORK/none" bash "$WORK/b.sh" 2>&1)"; rc=$?
chmod 755 "$H/Downloads"
[ "$rc" = 0 ] && ok "refused Downloads does not stop the update" || bad "refused Downloads stopped the update (rc=$rc): $(printf '%s' "$out" | tail -n 2)"
printf '%s' "$out" | grep -q "AFTER-BACKUP root=$H/.openclaw/backups" && ok "rollback kept in ~/.openclaw/backups" || bad "rollback root wrong"
[ "$(printf '%s' "$out" | grep -c 'WARN: cannot write')" = 1 ] && ok "one WARN names the folder" || bad "WARN missing or repeated"
ls -d "$H/.openclaw/backups"/skills-backup-* >/dev/null 2>&1 && ok "the way back exists" || bad "no backup written"

# 2. Downloads hangs: mkdir never answers. Bounded at 10s, then the same fallback.
mkdir -p "$WORK/bin"; printf '#!/bin/sh\ncase "$*" in *Downloads*) sleep 60;; esac\nexec /bin/mkdir "$@"\n' > "$WORK/bin/mkdir"; chmod +x "$WORK/bin/mkdir"
rm -rf "$H/.openclaw/backups"
t0=$(date +%s)
out="$(PATH="$WORK/bin:$PATH" HOME="$H" ONBOARDING_DIR="$REPO" SKILLS_DIR="$H/.openclaw/skills" EXTRACTED_DIR="$WORK/none" bash "$WORK/b.sh" 2>&1)"; rc=$?
secs=$(( $(date +%s) - t0 ))
[ "$rc" = 0 ] && [ "$secs" -lt 30 ] && ok "hung Downloads is bounded (${secs}s) and the update continues" || bad "hung Downloads: rc=$rc after ${secs}s"
printf '%s' "$out" | grep -q "AFTER-BACKUP root=$H/.openclaw/backups" && ok "hang: rollback kept in ~/.openclaw/backups" || bad "hang: rollback root wrong"

# 3. Control: a readable Downloads keeps the old place.
rm -rf "$H/.openclaw/backups"
out="$(HOME="$H" ONBOARDING_DIR="$REPO" SKILLS_DIR="$H/.openclaw/skills" EXTRACTED_DIR="$WORK/none" bash "$WORK/b.sh" 2>&1)"
printf '%s' "$out" | grep -q "AFTER-BACKUP root=$H/Downloads/openclaw-backups" && ok "readable Downloads unchanged" || bad "readable Downloads moved: $(printf '%s' "$out" | tail -n 1)"

echo "----------------------------------------"
echo "  PASS: $PASS    FAIL: $FAIL"
[ "$FAIL" -eq 0 ]
