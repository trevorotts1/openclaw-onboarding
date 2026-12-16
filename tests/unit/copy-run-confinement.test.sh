#!/usr/bin/env bash
# tests/unit/copy-run-confinement.test.sh
# ---------------------------------------------------------------------------
# Z23 (ZH-023): CONFINE COPIED WORKSPACES TO THEIR OWN RESOURCES.
#
# THE DEFECT. An "alternate root" run -- a copy of a box, a test copy, an
# operator rehearsal -- is started by naming a root in OPENCLAW_ROOT / OC_ROOT /
# OC_CONFIG that is not the live root. Every path this repo resolves from an
# unset variable still falls back to $HOME/.openclaw, /data/.openclaw or
# $HOME/Downloads: the LIVE homes. So a copy run could write the live hooks/
# library, rewrite the live scheduled updater, message the live client,
# re-wire or restart the live gateway, and read/write the live company tree.
# Same shape as the historical 17-link incident (N29, 2026-07-31): 17 agent
# workspaces held AGENTS.md/TOOLS.md/USER.md symlinks the runtime's workspace
# boundary guard rejected, so 17 agents silently ran on a 107-char [MISSING]
# stub while every link "existed". A path that points home looks present and
# acts on the wrong tree.
#
# WHAT THIS PROVES (the checks must be DISCRIMINATING, both directions):
#   T1  live run (no pin): every primitive is INERT -- nothing changes for the
#       regular updater, and no live destination is denied.
#   T1b LIVE-ROOT PIN (D1): OPENCLAW_ROOT=$HOME/.openclaw is a live run too --
#       guard PASSES and copy mode stays INERT (docker/fleet-refresh pins).
#       A symlink into a live SUBdir stays REFUSED (T3).
#   T2  a distinct copy root: copy mode is ACTIVE, children get a bounded
#       environment pointing at the copy (not $HOME), and a live credential
#       path, a live hooks path, a live state/jobs path and a shared home path
#       are each DENIED with their own category.
#   T3  AN ESCAPING SYMLINK: a root spelling that resolves into a live root is
#       REFUSED before any write, naming category + caller + action.
#   T4  A NEW PATH: a root that does not exist yet is judged by its nearest
#       existing parent, so a new dir under a symlinked-to-live parent is
#       refused too.
#   T5  a relative root and the filesystem root are refused.
#   T6  the refusal never echoes a credential VALUE (only categories).
#   T7  a destination inside the copy root stays ALLOWED (the guard confines,
#       it does not blanket-deny).
#   T8  THE CONVERTER: departments_root under a copy root never returns a path
#       outside that root (the live company tree), and a live path that was
#       configured in the copy's config is remapped or dropped, never followed.
#
# Hermetic: mktemp sandbox, no network, no real box, nothing under the real
# $HOME or /data/.openclaw is read or written.
# ---------------------------------------------------------------------------
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMMON="$REPO_ROOT/platform/common.sh"
CONVERT="$REPO_ROOT/23-ai-workforce-blueprint/scripts/core-company-convert.py"

PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); printf '  PASS: %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); printf '  FAIL: %s\n' "$1"; }

echo "=== copy-run-confinement.test.sh ==="

[ -f "$COMMON" ] || { echo "FATAL: $COMMON missing"; exit 2; }
bash -n "$COMMON" || { echo "FATAL: platform/common.sh has a syntax error"; exit 2; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/copy-run-confinement.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# A sandbox home that LOOKS like a live box: .openclaw with secrets, hooks,
# state, workspace, plus the shared home paths a copy must never touch.
H="$WORK/home"
mkdir -p "$H/.openclaw/secrets" "$H/.openclaw/hooks" "$H/.openclaw/state" \
         "$H/.openclaw/workspace/departments" "$H/Downloads" "$H/Documents" "$H/.claude"
: > "$H/.openclaw/openclaw.json"
: > "$H/.openclaw/secrets/.env"
chmod 600 "$H/.openclaw/secrets/.env"   # secrets/.env hygiene (QC static gate)
: > "$H/.openclaw/hooks/lib.sh"
COPY="$WORK/copy/root"
mkdir -p "$COPY/workspace/departments"

# run_in <pin> <shell body> -- source common.sh with a fixed HOME and pin.
run_in() {
  local pin="$1" body="$2"
  HOME="$H" OPENCLAW_ROOT="$pin" bash -c "source '$COMMON'; $body" 2>&1
}

# ---------------------------------------------------------------------------
# T1 -- live run: inert.
# ---------------------------------------------------------------------------
out="$(HOME="$H" bash -c "source '$COMMON'; oc_copy_run_active && echo ACTIVE || echo INERT")"
[ "$out" = "INERT" ] && ok "T1 no pin: copy mode INERT (regular updater unchanged)" \
  || bad "T1 no pin should be INERT, got '$out'"

out="$(HOME="$H" bash -c "source '$COMMON'; oc_copy_run_guard t preflight && echo PASS || echo REFUSED")"
[ "$out" = "PASS" ] && ok "T1 no pin: guard PASSES (never blocks a live run)" \
  || bad "T1 no pin guard should PASS, got '$out'"

out="$(HOME="$H" bash -c "source '$COMMON'; oc_copy_run_deny '$H/.openclaw/secrets/.env' C && echo DENY || echo ALLOW")"
[ "$out" = "ALLOW" ] && ok "T1 no pin: a live credential path is NOT denied on a live run" \
  || bad "T1 no pin should ALLOW, got '$out'"

# ---------------------------------------------------------------------------
# T1b (D1) -- explicit LIVE-root pin: a live run, guard passes, inert.
# ---------------------------------------------------------------------------
out="$(run_in "$H/.openclaw" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
[ "$out" = "PASS" ] && ok "T1b live-root pin: guard PASSES (regular updater pin intact)" \
  || bad "T1b live-root pin guard should PASS, got '$out'"

out="$(run_in "$H/.openclaw" 'oc_copy_run_active && echo ACTIVE || echo INERT')"
[ "$out" = "INERT" ] && ok "T1b live-root pin: copy mode INERT" \
  || bad "T1b live-root pin should be INERT, got '$out'"

# ---------------------------------------------------------------------------
# T2 -- a distinct copy root: active, bounded env, every live class denied.
# ---------------------------------------------------------------------------
out="$(run_in "$COPY" 'oc_copy_run_active && echo ACTIVE || echo INERT')"
[ "$out" = "ACTIVE" ] && ok "T2 distinct copy root: copy mode ACTIVE" \
  || bad "T2 distinct root should be ACTIVE, got '$out'"

out="$(run_in "$COPY" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
[ "$out" = "PASS" ] && ok "T2 distinct copy root: guard PASSES" \
  || bad "T2 distinct root guard should PASS, got '$out'"

out="$(run_in "$COPY" 'eval "$(oc_copy_run_env)"; printf "%s|%s|%s" "${OPENCLAW_STATE_DIR:-}" "${OPENCLAW_CONFIG_PATH:-}" "${OC_COPY_RUN:-}"')"
case "$out" in
  "$COPY|$COPY/openclaw.json|1") ok "T2 bounded env points children at the copy root, not \$HOME" ;;
  *) bad "T2 bounded env wrong: '$out'" ;;
esac

out="$(run_in "$COPY" 'eval "$(oc_copy_run_env)"; printf "%s%s" "${OPENCLAW_GATEWAY_TOKEN:+SET}" "${OPERATOR_ESCALATION_CHAT_ID:+SET}"')"
[ -z "$out" ] && ok "T2 bounded env drops live gateway/credential variables" \
  || bad "T2 bounded env leaked a live variable: '$out'"

deny_case() {  # deny_case <label> <path> <expected-category>
  local label="$1" path="$2" want="$3" got
  got="$(run_in "$COPY" "oc_copy_run_deny '$path' C && printf '%s' \"\$C\" || printf 'ALLOWED'")"
  [ "$got" = "$want" ] && ok "T2 deny $label -> $want" \
    || bad "T2 deny $label: want '$want', got '$got'"
}
deny_case "live credentials"  "$H/.openclaw/secrets/.env"                 live-credentials
deny_case "live hooks"        "$H/.openclaw/hooks/lib.sh"                 live-sockets-hooks
deny_case "live state/jobs"   "$H/.openclaw/state/openclaw.sqlite"        live-jobs
deny_case "live home (other)" "$H/.openclaw/workspace/departments/x/SOUL.md" live-home
deny_case "shared home"       "$H/Downloads/openclaw-backups"             shared-home

out="$(run_in "$COPY" "oc_copy_run_deny '$COPY/workspace/departments/x' C && echo DENY || echo ALLOW")"
[ "$out" = "ALLOW" ] && ok "T7 a destination inside the copy root stays ALLOWED" \
  || bad "T7 copy-root destination should be ALLOWED, got '$out'"

# ---------------------------------------------------------------------------
# T3 -- the escaping symlink: a copy root that resolves into a live root.
# ---------------------------------------------------------------------------
ln -s "$H/.openclaw/workspace" "$WORK/escape-link"  # D1: exact live-root spelling is a live run; under-live stays refused
out="$(run_in "$WORK/escape-link" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
case "$out" in
  *REFUSED*) ok "T3 a root symlinked into a live root is REFUSED" ;;
  *) bad "T3 escaping symlink should be REFUSED, got '$out'" ;;
esac
case "$out" in
  *"root-symlink-to-live"*"caller=z23"*"action=preflight"*)
    ok "T3 refusal names the CATEGORY, the CALLER and the ACTION" ;;
  *) bad "T3 refusal does not name category/caller/action: '$out'" ;;
esac

# The same spelling WITHOUT the symlink passes, so the check is discriminating.
mkdir -p "$WORK/real-copy"
out="$(run_in "$WORK/real-copy" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
[ "$out" = "PASS" ] && ok "T3 control: the same path without the symlink PASSES" \
  || bad "T3 control should PASS, got '$out'"

# ---------------------------------------------------------------------------
# T4 -- a new path is judged by its nearest EXISTING parent.
# ---------------------------------------------------------------------------
out="$(run_in "$WORK/escape-link/brand-new/deeper" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
case "$out" in
  *REFUSED*root-parent-in-live*|*REFUSED*root-symlink-to-live*) ok "T4 a new root under a symlinked-to-live parent is REFUSED" ;;
  *) bad "T4 new-path-under-live should be REFUSED (parent/symlink category), got '$out'" ;;
esac

# ---------------------------------------------------------------------------
# T5 -- relative root, filesystem root, and $HOME itself.
# ---------------------------------------------------------------------------
out="$(HOME="$H" OPENCLAW_ROOT="relative/root" bash -c "source '$COMMON'; oc_copy_run_guard z23 preflight 2>&1 && echo PASS || echo REFUSED")"
case "$out" in
  *REFUSED*root-relative*) ok "T5 a relative root is REFUSED" ;;
  *) bad "T5 relative root should be REFUSED, got '$out'" ;;
esac

out="$(run_in "/" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
case "$out" in
  *REFUSED*root-filesystem-root*) ok "T5 the filesystem root is REFUSED" ;;
  *) bad "T5 '/' should be REFUSED, got '$out'" ;;
esac

out="$(run_in "$H" 'oc_copy_run_guard z23 preflight && echo PASS || echo REFUSED')"
case "$out" in
  *REFUSED*root-is-home*) ok "T5 \$HOME itself is REFUSED as a copy root" ;;
  *) bad "T5 \$HOME should be REFUSED, got '$out'" ;;
esac

# ---------------------------------------------------------------------------
# T6 -- the refusal is REDACTED: a secret VALUE never reaches the message.
# ---------------------------------------------------------------------------
SECRET="sk-Z23-do-not-print-this-value"
printf 'OPENCLAW_GATEWAY_TOKEN=%s\n' "$SECRET" > "$H/.openclaw/secrets/.env"
chmod 600 "$H/.openclaw/secrets/.env"   # secrets/.env hygiene (QC static gate)
out="$(run_in "$WORK/escape-link" 'oc_copy_run_guard z23 preflight 2>&1 || true')"
case "$out" in
  *"$SECRET"*) bad "T6 the refusal echoed a credential VALUE" ;;
  *) ok "T6 the refusal carries categories only, never a credential value" ;;
esac

# ---------------------------------------------------------------------------
# T8 -- the converter never walks out of a copy root.
# ---------------------------------------------------------------------------
if [ -f "$CONVERT" ]; then
  mkdir -p "$COPY/workspace/.workforce-build-state.json.d"
  cat > "$COPY/workspace/.workforce-build-state.json" <<J
{"interviewComplete": true, "status": "complete",
 "companyRoot": "$H/Documents/openclaw-master-files/zero-human-company",
 "companySlug": "z23box"}
J
  mkdir -p "$H/Documents/openclaw-master-files/zero-human-company/z23box/departments"
  out="$(cd "$CONVERT" >/dev/null 2>&1; HOME="$H" python3 -I - "$CONVERT" "$COPY" <<'PY' 2>&1
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("z23_cc", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
box = mod.Box(sys.argv[2])
state = box.st()
got = Path(mod.departments_root(box, state))
root = Path(sys.argv[2]).resolve()
print("INSIDE" if (got.resolve() == root or root in got.resolve().parents) else "ESCAPED:" + str(got.resolve()))
PY
)"
  case "$out" in
    INSIDE) ok "T8 departments_root under a copy root stays inside that root" ;;
    ESCAPED*) bad "T8 departments_root ESCAPED the copy root: $out" ;;
    *) bad "T8 converter probe failed: $out" ;;
  esac
else
  bad "T8 core-company-convert.py missing at $CONVERT"
fi

# ---------------------------------------------------------------------------
# T9 (D2) -- deny/env/revalidate have PRODUCTION callers in update-skills.sh,
# and the live scheduler + telegram sends are copy-gated there.
# ---------------------------------------------------------------------------
US="$REPO_ROOT/update-skills.sh"
for fn in oc_copy_run_deny oc_copy_run_env oc_copy_run_revalidate; do
  if grep -q "$fn" "$US"; then ok "T9 $fn has a production caller in update-skills.sh"; else bad "T9 $fn still dead code (no caller in update-skills.sh)"; fi
done
tg_gate="$(python3 - "$US" <<'PYEOF'
import sys
src = open(sys.argv[1]).read()
i = src.index('send_telegram_progress()')
print('GATED' if '_oc_copy_mode' in src[i:i+600] else 'OPEN')
PYEOF
)"
[ "$tg_gate" = "GATED" ] && ok "T9 send_telegram_progress is copy-gated at its head" || bad "T9 send_telegram_progress lacks a copy-mode gate"
zw_gate="$(python3 - "$US" <<'PYEOF'
import sys
src = open(sys.argv[1]).read()
i = src.index('oc_zhc_welcome_step()')
print('GATED' if '_oc_copy_mode' in src[i:i+400] else 'OPEN')
PYEOF
)"
[ "$zw_gate" = "GATED" ] && ok "T9 oc_zhc_welcome_step is copy-gated at its head" || bad "T9 oc_zhc_welcome_step lacks a copy-mode gate"
cron_gate="$(python3 - "$US" <<'PYEOF'
import sys
src = open(sys.argv[1]).read()
i = src.index('register-weekly-cron')
seg = src[max(0, i-400):i+400]
print('GATED' if ('_oc_copy_mode' in seg and 'oc_copy_run_deny' in seg and 'weekly-onboarding-update' in src[i:i+3000]) else 'OPEN')
PYEOF
)"
[ "$cron_gate" = "GATED" ] && ok "T9 weekly cron registration is copy-gated before the live branch" || bad "T9 weekly cron branch lacks a copy-mode gate"

# ---------------------------------------------------------------------------
# T10 (D2-R1..R4, correction 3 FINAL) -- per-residual confinement.
# ---------------------------------------------------------------------------
US="$REPO_ROOT/update-skills.sh"
probe() { python3 - "$US" "$2" "$3" <<'PYEOF'
import sys
src=open(sys.argv[1]).read(); i=src.index(sys.argv[2])
print('OK' if sys.argv[3] in src[i:i+600] else 'OPEN')
PYEOF
}
# R1 source: hooks dest repoint + deny near staging site.
[ "$(probe hooks '_OC_HOOKS_DEST="$HOME/.openclaw/hooks"' 'oc_copy_run_deny')" = "OK" ] && ok "T10-R1 hooks staging copy-gated (repoint+deny)" || bad "T10-R1 hooks staging lacks copy gate"
# R1 behavior (script file, no nested-quote trap).
mkdir -p "$WORK/bundle/hooks" "$H/.openclaw/hooks"
printf 'live-keep\n' > "$H/.openclaw/hooks/lib-test-gate.sh"; printf 'bundle\n' > "$WORK/bundle/hooks/lib-test-gate.sh"
printf '%s\n' 'source "$COMMON"' '_OC_HOOKS_DEST="$HOME/.openclaw/hooks"' \
  'if _oc_copy_mode; then _OC_HOOKS_DEST="$(oc_copy_run_given)/hooks"; fi' \
  '_skip=0; oc_copy_run_deny "$_OC_HOOKS_DEST" _c && _skip=1' \
  '[ "$_skip" = 0 ] && cp -Rf "$EXTRACTED_DIR/hooks/." "$_OC_HOOKS_DEST/"' \
  'printf "dest=%s live=%s copy=%s\n" "$_OC_HOOKS_DEST" "$(cat "$HOME/.openclaw/hooks/lib-test-gate.sh")" "$(cat "$OPENCLAW_ROOT/hooks/lib-test-gate.sh" 2>/dev/null)"' > "$WORK/r1.sh"
out="$(HOME="$H" OPENCLAW_ROOT="$COPY" COMMON="$COMMON" EXTRACTED_DIR="$WORK/bundle" bash "$WORK/r1.sh")"
case "$out" in *dest="$COPY/hooks"*live=live-keep*copy=bundle*) ok "T10-R1 live hooks untouched, copy hooks written" ;; *) bad "T10-R1 behavior wrong: '$out'" ;; esac
# R2 source + behavior (fake crontab must never be invoked under copy pin).
[ "$(probe crontab 'retire_legacy_sunday_crontab()' '_oc_copy_mode')" = "OK" ] && ok "T10-R2 retire head gated (covers both call sites)" || bad "T10-R2 crontab lacks head gate"
mkdir -p "$WORK/bin"; printf '#!/usr/bin/env bash\necho X >> "$HOME/crontab.log"\n[ "$1" = "-l" ] && printf "0 3 * * 0 /x\n"\n' > "$WORK/bin/crontab"; chmod +x "$WORK/bin/crontab"
{ printf '%s\n' 'source "$COMMON"'; sed -n '/^detect_legacy_sunday_crontab()/,/^}/p' "$US"; sed -n '/^retire_legacy_sunday_crontab()/,/^}/p' "$US"; printf '%s\n' 'retire_legacy_sunday_crontab; echo DONE'; } > "$WORK/r2.sh"
out="$(HOME="$H" OPENCLAW_ROOT="$COPY" PATH="$WORK/bin:$PATH" COMMON="$COMMON" bash "$WORK/r2.sh" 2>&1)"
[ ! -f "$H/crontab.log" ] && ok "T10-R2 copy run never invokes crontab" || bad "T10-R2 copy run invoked crontab"
# R3 source + behavior.
seg="$(python3 - "$US" <<'PYEOF'
import sys
src=open(sys.argv[1]).read(); i=src.index('CHANGELOG.md" ]; then', src.index('openclaw-master-files'))
print('OK' if '_oc_copy_mode' in src[max(0,i-120):i] else 'OPEN')
PYEOF
)"
[ "$seg" = "OK" ] && ok "T10-R3 live CHANGELOG copy-gated" || bad "T10-R3 CHANGELOG lacks copy gate"
mkdir -p "$H/Downloads/openclaw-master-files" "$WORK/bundle2"; printf 'LIVE\n' > "$H/Downloads/openclaw-master-files/CHANGELOG.md"; printf 'BUNDLE\n' > "$WORK/bundle2/CHANGELOG.md"
printf '%s\n' 'source "$COMMON"' 'if ! _oc_copy_mode && [ -f "$ONBOARDING_DIR/CHANGELOG.md" ]; then cp -p "$ONBOARDING_DIR/CHANGELOG.md" "$HOME/Downloads/openclaw-master-files/CHANGELOG.md"; fi' > "$WORK/r3.sh"
HOME="$H" OPENCLAW_ROOT="$COPY" COMMON="$COMMON" ONBOARDING_DIR="$WORK/bundle2" bash "$WORK/r3.sh"
[ "$(cat "$H/Downloads/openclaw-master-files/CHANGELOG.md")" = "LIVE" ] && ok "T10-R3 live CHANGELOG untouched under copy pin" || bad "T10-R3 live CHANGELOG overwritten"
# R4: mac vars follow copy, env exports them, mkdir confined; live control intact.
printf '%s\n' 'source "$COMMON"' 'oc_detect_platform(){ printf mac; }' 'oc_set_platform_paths >/dev/null 2>&1' 'printf "%s|%s\n" "$OC_BACKUPS" "$OC_INSTALL_LOG_DIR"' 'mkdir -p "$OC_BACKUPS" "$OC_INSTALL_LOG_DIR"' > "$WORK/r4.sh"
rm -rf "$H/Downloads/openclaw-backups"
out="$(HOME="$H" OPENCLAW_ROOT="$COPY" COMMON="$COMMON" bash "$WORK/r4.sh")"
[ "$out" = "$COPY/backups|$COPY/logs/install" ] && [ ! -e "$H/Downloads/openclaw-backups" ] && [ -d "$COPY/logs/install" ] && ok "T10-R4 mac paths+mkdir confined to copy, live Downloads absent" || bad "T10-R4 mac confinement wrong: '$out' live=$(test -e "$H/Downloads/openclaw-backups" && echo Y || echo N)"
out="$(run_in "$COPY" 'eval "$(oc_copy_run_env)"; printf "%s|%s" "${OC_BACKUPS:-}" "${OC_INSTALL_LOG_DIR:-}"')"
[ "$out" = "$COPY/backups|$COPY/logs/install" ] && ok "T10-R4 bounded env exports copy backup/log dirs" || bad "T10-R4 bounded env wrong: '$out'"
printf '%s\n' 'source "$COMMON"' 'export OPENCLAW_WORKSPACE_PATH="$HOME/.openclaw/workspace"' 'oc_detect_platform(){ printf mac; }' 'oc_set_platform_paths >/dev/null' 'printf "%s|%s\n" "$OC_BACKUPS" "$OC_INSTALL_LOG_DIR"' > "$WORK/r4live.sh"
mkdir -p "$H/.openclaw/workspace"
out="$(HOME="$H" COMMON="$COMMON" bash "$WORK/r4live.sh" 2>&1)"
[ "$out" = "$H/Downloads/openclaw-backups|$H/Downloads/openclaw-backups/install-logs" ] && ok "T10-R4 live control: no pin keeps mac defaults" || bad "T10-R4 live defaults changed: '$out'"

# R5: skills backup root must not fall back to live Downloads under copy pin.
seg="$(python3 - "$US" <<'PYEOF'
import sys
src=open(sys.argv[1]).read(); i=src.index('_SKILLS_BACKUP_ROOT="$(oc_persist_root')
print('OK' if '_oc_copy_mode' in src[i:i+600] and 'oc_copy_run_given' in src[i:i+600] and 'oc_copy_run_deny' in src[i:i+800] else 'OPEN')
PYEOF
)"
[ "$seg" = "OK" ] && ok "T10-R5 skills backup root copy-gated (repoint+deny)" || bad "T10-R5 skills backup root lacks copy gate"
mkdir -p "$H/Downloads/openclaw-backups/skills-backup-keep" "$COPY/skills"
printf 'keep\n' > "$H/Downloads/openclaw-backups/skills-backup-keep/marker"; printf 's\n' > "$COPY/skills/x"
printf '%s\n' 'source "$COMMON"' 'oc_persist_root(){ return 1; }' 'oc_backup_prune(){ echo "PRUNE $1"; }' 'oc_backup_size_kb(){ echo 1; }' 'oc_backup_precheck_disk(){ return 0; }' 'SKILLS_DIR="$COPY/skills"' 'EXTRACTED_DIR="$WORK/bundle"' \
  'if _SKILLS_BACKUP_ROOT="$(oc_persist_root 2>/dev/null)"; then _SKILLS_BACKUP_ROOT="$_SKILLS_BACKUP_ROOT/backups"; elif _oc_copy_mode; then _SKILLS_BACKUP_ROOT="$(oc_copy_run_given)/backups"; else _SKILLS_BACKUP_ROOT="$HOME/Downloads/openclaw-backups"; fi' \
  '_sb_skip=0; if oc_copy_run_deny "$_SKILLS_BACKUP_ROOT" _oc_cat; then _sb_skip=1; fi' \
  'printf "root=%s skip=%s\n" "$_SKILLS_BACKUP_ROOT" "$_sb_skip"' 'mkdir -p "$_SKILLS_BACKUP_ROOT/skills-backup-probe"' > "$WORK/r5.sh"
out="$(HOME="$H" OPENCLAW_ROOT="$COPY" COMMON="$COMMON" COPY="$COPY" WORK="$WORK" bash "$WORK/r5.sh" 2>&1)"
case "$out" in *"root=$COPY/backups skip=0"*) ok "T10-R5 copy backup root under copy, deny allows" ;; *) bad "T10-R5 behavior wrong: '$out'" ;; esac
[ -f "$H/Downloads/openclaw-backups/skills-backup-keep/marker" ] && [ ! -d "$H/Downloads/openclaw-backups/skills-backup-probe" ] && ok "T10-R5 live Downloads backup untouched under copy pin" || bad "T10-R5 live Downloads backup mutated"
# R6: reap must be gated; live files survive under copy pin.
[ "$(probe reap 'reap_dead_skill_manifest()' '_oc_copy_mode')" = "OK" ] && ok "T10-R6 reap head gated" || bad "T10-R6 reap lacks head gate"
mkdir -p "$H/.openclaw/skills" "$H/Downloads/openclaw-master-files" "$H/.openclaw/scripts"
printf 'x\n' > "$H/.openclaw/skills/.skill-manifest.json"; printf 'x\n' > "$H/Downloads/openclaw-master-files/.skill-manifest.json"; printf 'x\n' > "$H/.openclaw/scripts/generate-manifest.sh"
{ printf '%s\n' 'source "$COMMON"'; sed -n '/^reap_dead_skill_manifest()/,/^}/p' "$US"; printf '%s\n' 'reap_dead_skill_manifest; echo DONE'; } > "$WORK/r6.sh"
HOME="$H" OPENCLAW_ROOT="$COPY" COMMON="$COMMON" SKILLS_DIR="$COPY/skills" bash "$WORK/r6.sh" >/dev/null 2>&1
[ -f "$H/.openclaw/skills/.skill-manifest.json" ] && [ -f "$H/Downloads/openclaw-master-files/.skill-manifest.json" ] && [ -f "$H/.openclaw/scripts/generate-manifest.sh" ] && ok "T10-R6 live reap targets survive under copy pin" || bad "T10-R6 copy run reaped live home"
# R7: version-stamp rm must be gated.
seg="$(python3 - "$US" <<'PYEOF'
import sys
src=open(sys.argv[1]).read(); i=src.index('rm -f "$SKILLS_DIR/.onboarding-version"')
print('OK' if '! _oc_copy_mode' in src[i:i+400] else 'OPEN')
PYEOF
)"
[ "$seg" = "OK" ] && ok "T10-R7 live version-stamp delete copy-gated" || bad "T10-R7 version-stamp delete lacks copy gate"
mkdir -p "$H/Downloads/openclaw-master-files"; printf 'v\n' > "$H/Downloads/openclaw-master-files/.onboarding-version"
printf '%s\n' 'source "$COMMON"' 'if ! _oc_copy_mode && [ -f "$HOME/Downloads/openclaw-master-files/.onboarding-version" ]; then rm -f "$HOME/Downloads/openclaw-master-files/.onboarding-version"; fi' > "$WORK/r7.sh"
HOME="$H" OPENCLAW_ROOT="$COPY" COMMON="$COMMON" bash "$WORK/r7.sh"
[ -f "$H/Downloads/openclaw-master-files/.onboarding-version" ] && ok "T10-R7 live version stamp survives under copy pin" || bad "T10-R7 copy run deleted live version stamp"

printf 'RESULT: PASS=%d FAIL=%d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
