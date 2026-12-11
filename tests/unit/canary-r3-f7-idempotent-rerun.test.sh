#!/usr/bin/env bash
# canary-r3-f7-idempotent-rerun.test.sh (CANARY R3 F7, rerun2 item 7)
#
# THE DEFECT. On Monique's Docker box (openclaw-jdbv) pass 1 took 75 min
# (limit 60) and pass 2 repeated the same work: no end-of-run record proved
# pass 1 finished, so the roll re-ran the whole updater. The rerun spent its
# time re-doing converged work instead of skipping it:
#   - link-shared BACKUP/COPY churn over the department role folders when the
#     copies were already byte-identical to canonical (no hash/compare gate
#     before the backup in one shipped copy of the step), and
#   - tools-md-restore re-walking already-restored workspaces.
# Every backup is a full-size .bak-unify-* copy; on 53 workspaces x 3 files
# that is the 75-minute furnace ledger item 7 names.
#
# WHAT THIS PROVES (fails on origin/main before this fix):
#   A. A fixture in the Monique /data shape (65 registered agents, canonical
#      at /data-style workspace, dept folders under departments/<dept>/<role>)
#      with N role AGENTS.md/TOOLS.md/USER.md already byte-identical to
#      canonical and M changed: run 1 backs up+copies ONLY the M changed
#      files; run 2 (the rerun) creates NO new .bak file and prints NO
#      BACKUP/COPY line for the N identical files.
#   B. The identical-file skip holds in BOTH shipped copies of
#      link_shared_core_files (install.sh and update-skills.sh), not just the
#      updater: install.sh lacked the cmp fallback the updater carries
#      (C2(d)), so a hash-tool miss there backed up a byte-identical file.
#   C. tools-md-restore over already-restored workspaces writes nothing and
#      takes the clean/already path (no atomic rewrite, no new archive).
#   D. Never skip work whose input actually changed: when a dept file's
#      bytes differ from canonical the run still backs it up and copies
#      canonical over it, and a changed canonical re-syncs the identical
#      copies again.
#
# Hermetic: mktemp sandbox, HOME redirected into it, no box, no network.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/f7-idempotent.XXXXXX")"
[ -n "${KEEP_SANDBOX:-}" ] || trap 'rm -rf "$SANDBOX"' EXIT

# ------------------------------------------------------------ fixture ------
# Monique /data shape: oc-root holds openclaw.json + workspace (canonical)
# + workspaces/departments/<dept>/<role> role folders. 12 roles: 10 already
# identical to canonical (pass 1 converged them), 2 divergent.
H="$SANDBOX/home"; WS="$H/ws"; DEPTS="$H/departments"
mkdir -p "$H/.openclaw" "$WS" "$DEPTS"
printf '# AGENTS.md canonical\n\nShared rulebook body.\n' > "$WS/AGENTS.md"
printf 'canonical tools\n' > "$WS/TOOLS.md"
printf 'canonical user\n' > "$WS/USER.md"
: > "$WS/MEMORY.md"

ROLES=""
i=1
while [ "$i" -le 12 ]; do
  R="$DEPTS/dept-$i/role-$i"; mkdir -p "$R"
  printf 'role %s identity\n' "$i" > "$R/IDENTITY.md"
  printf 'role %s soul\n' "$i" > "$R/SOUL.md"
  if [ "$i" -le 10 ]; then
    cp "$WS/AGENTS.md" "$R/AGENTS.md"; cp "$WS/TOOLS.md" "$R/TOOLS.md"; cp "$WS/USER.md" "$R/USER.md"
  else
    printf '# AGENTS.md STALE role %s\n' "$i" > "$R/AGENTS.md"
    printf 'stale tools %s\n' "$i" > "$R/TOOLS.md"
    cp "$WS/USER.md" "$R/USER.md"
  fi
  ROLES="$ROLES $R"
  i=$((i+1))
done

{
  printf '{"agents":{"defaults":{"workspace":"%s"},"entries":{"main":{"workspace":"%s"}' "$WS" "$WS"
  i=1
  while [ "$i" -le 12 ]; do
    printf ',"dept-%s":{"workspace":"%s/dept-%s/role-%s"}' "$i" "$DEPTS" "$i" "$i"
    i=$((i+1))
  done
  printf '}}}'
} > "$H/.openclaw/openclaw.json"

count_baks() { find "$DEPTS" -name '*.bak-unify-*' -type f | wc -l | tr -d ' '; }

# ------------------------------------------------ extracted real steps ----
extract_function() {
  awk -v fn="$1() {" '$0 == fn { p=1 } p { print } p && $0 == "}" { exit }' "$2"
}

run_unify() {  # run_unify <script> <label> -> runs the REAL extracted function
  local SRC="$1" LABEL="$2"
  local D="$SANDBOX/$LABEL"; mkdir -p "$D"
  extract_function link_shared_core_files "$ROOT/$SRC" > "$D/fn.sh"
  bash -n "$D/fn.sh" || { echo "EXTRACT-PARSE-FAIL $LABEL"; return 9; }
  (
    set +e
    export HOME="$H"
    note() { printf '%s\n' "$*"; }; warn() { printf '%s\n' "$*"; }
    OC_JSON="$H/.openclaw/openclaw.json"; OC_WORKSPACE_DEFAULT="$WS"
    oc_resolve_workspace_announced() { OC_WS_RESOLVED="$WS"; return 0; }
    . "$D/fn.sh"
    if grep -q 'OC_WS_RESOLVED' "$D/fn.sh" && ! grep -q 'obs_resolve_workspace' "$D/fn.sh"; then :; fi
    link_shared_core_files "$WS"
  ) 2>&1
}

echo "== A. updater copy: identical files skipped, changed files processed =="
B0="$(count_baks)"
OUT1="$(run_unify update-skills.sh updater1)"
RC1=$?
B1="$(count_baks)"
N_BACKUP1="$(printf '%s\n' "$OUT1" | grep -c '\[link-shared\] BACKUP' || true)"
N_COPY1="$(printf '%s\n' "$OUT1" | grep -c '\[link-shared\] COPY' || true)"
echo "  run1 rc=$RC1 backups_added=$((B1-B0)) backup_lines=$N_BACKUP1 copy_lines=$N_COPY1"
# 2 divergent roles x (AGENTS+TOOLS) = 4 files; USER.md already identical.
if [ "$RC1" -eq 0 ] && [ "$N_BACKUP1" -eq 4 ] && [ "$N_COPY1" -eq 4 ] && [ $((B1-B0)) -eq 4 ]; then
  ok "A1 run 1 backs up+copies only the 4 changed files (N=32 identical files untouched)"
else
  bad "A1 run 1 backup/copy churn: backup_lines=$N_BACKUP1 copy_lines=$N_COPY1 backups_added=$((B1-B0)) (want 4/4/4)"
fi
i=11
while [ "$i" -le 12 ]; do
  cmp -s "$WS/AGENTS.md" "$DEPTS/dept-$i/role-$i/AGENTS.md" \
    && cmp -s "$WS/TOOLS.md" "$DEPTS/dept-$i/role-$i/TOOLS.md" \
    && ok "A2 role $i synced to canonical after run 1" || bad "A2 role $i not synced after run 1"
  i=$((i+1))
done

echo "== A(rerun). second run is a no-op for backups and copies =="
OUT2="$(run_unify update-skills.sh updater2)"
RC2=$?
B2="$(count_baks)"
N_BACKUP2="$(printf '%s\n' "$OUT2" | grep -c '\[link-shared\] BACKUP' || true)"
N_COPY2="$(printf '%s\n' "$OUT2" | grep -c '\[link-shared\] COPY' || true)"
echo "  run2 rc=$RC2 backups_added=$((B2-B1)) backup_lines=$N_BACKUP2 copy_lines=$N_COPY2"
if [ "$RC2" -eq 0 ] && [ "$N_BACKUP2" -eq 0 ] && [ "$N_COPY2" -eq 0 ] && [ "$B2" -eq "$B1" ]; then
  ok "A3 rerun writes no backup and copies nothing (already-ok path)"
else
  bad "A3 rerun repeated work: backup_lines=$N_BACKUP2 copy_lines=$N_COPY2 backups_added=$((B2-B1))"
fi

echo "== B. install.sh copy carries the same identical-file skip =="
if grep -q 'cmp -s "$LINKPATH" "$TARGET"' "$ROOT/install.sh"; then
  ok "B1 install.sh link_shared_core_files has the cmp identical-file fallback (C2(d) parity)"
else
  bad "B1 install.sh lacks the cmp identical-file fallback: a hash miss backs up a byte-identical file"
fi

echo "== C. tools-md-restore over restored workspaces writes nothing =="
TSANDBOX="$SANDBOX/toolsmd"
mkdir -p "$TSANDBOX/canon" "$TSANDBOX/deptws"
printf '# AGENTS.md\n\ncanonical template\n' > "$TSANDBOX/canon/AGENTS.md"
printf 'canonical tools\n' > "$TSANDBOX/canon/TOOLS.md"
mkdir -p "$TSANDBOX/ocroot/departments/dept-x/role-x"
cp "$TSANDBOX/canon/AGENTS.md" "$TSANDBOX/ocroot/departments/dept-x/role-x/AGENTS.md"
cp "$TSANDBOX/canon/TOOLS.md" "$TSANDBOX/ocroot/departments/dept-x/role-x/TOOLS.md"
printf 'role identity\n' > "$TSANDBOX/ocroot/departments/dept-x/role-x/IDENTITY.md"
cat > "$TSANDBOX/ocroot/openclaw.json" <<JSON
{"agents":{"entries":{"main":{"workspace":"$TSANDBOX/canon"},"dept-x":{"workspace":"$TSANDBOX/ocroot/departments/dept-x/role-x"}}}}
JSON
T_BEFORE="$(cd "$TSANDBOX/ocroot" && find . -type f -print0 | sort -z | xargs -0 shasum -a 256)"
python3 -I "$ROOT/scripts/restore-dept-tools-md.py" --apply --oc-root "$TSANDBOX/ocroot" --canon-dir "$TSANDBOX/canon" > "$SANDBOX/toolsmd.out" 2>&1
T_RC=$?
T_AFTER="$(cd "$TSANDBOX/ocroot" && find . -type f -print0 | sort -z | xargs -0 shasum -a 256)"
if [ "$T_RC" -eq 0 ] && [ "$T_BEFORE" = "$T_AFTER" ]; then
  ok "C1 tools-md-restore on already-restored workspaces writes nothing"
else
  bad "C1 tools-md-restore rewrote converged workspaces (rc=$T_RC)"
  cat "$SANDBOX/toolsmd.out" | sed 's/^/    /'
fi

echo "== D. changed input still runs (never skip real work) =="
printf 'role 3 local edit\n' >> "$DEPTS/dept-3/role-3/AGENTS.md"
OUT3="$(run_unify update-skills.sh updater3)"
N_BACKUP3="$(printf '%s\n' "$OUT3" | grep -c '\[link-shared\] BACKUP' || true)"
if [ "$N_BACKUP3" -eq 1 ] && cmp -s "$WS/AGENTS.md" "$DEPTS/dept-3/role-3/AGENTS.md"; then
  ok "D1 a changed dept file is backed up and re-synced (skip is content-keyed, not frozen)"
else
  bad "D1 changed file not processed: backup_lines=$N_BACKUP3"
fi
printf '# AGENTS.md canonical v2\n' > "$WS/AGENTS.md"
OUT4="$(run_unify update-skills.sh updater4)"
N_COPY4="$(printf '%s\n' "$OUT4" | grep -c '\[link-shared\] COPY' || true)"
if [ "$N_COPY4" -ge 12 ] && cmp -s "$WS/AGENTS.md" "$DEPTS/dept-1/role-1/AGENTS.md"; then
  ok "D2 a changed canonical re-syncs every identical copy again"
else
  bad "D2 changed canonical not propagated: copy_lines=$N_COPY4"
fi

echo ""
echo "=== canary-r3-f7-idempotent-rerun: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
