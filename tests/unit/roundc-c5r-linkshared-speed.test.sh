#!/usr/bin/env bash
# roundc-c5r-linkshared-speed.test.sh -- C5R: link-shared must not spawn python per
# divergent file, must not hash+cmp the same file repeatedly, and _lsc_prune_baks
# must bound via glob without ls/sort/wc/sed forks. Behavioral: divergent copies
# land, backups hold originals, unique blocks archived exactly once, rerun no-ops.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok() { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d)"; trap 'rm -rf "$SANDBOX"' EXIT

check_static() {
  local SRC="$1"
  local FN="$SANDBOX/$(basename "$SRC").fn.sh"
  awk '/^link_shared_core_files\(\) \{/{f=1} f{print} f && /^\}$/{exit}' "$ROOT/$SRC" > "$FN"
  grep -q 'LSC_PRESERVE_LIST' "$FN" && ok "$SRC: batched preserve list present" || bad "$SRC: no batched preserve list"
  # exactly one preserve python invocation (the batch), not one per file
  local n=0
  n="$(grep -c 'python3 -I' "$FN" || true)"
  # scan + custom + batch = 3 expected; per-file would be >=4 and a PYEOF inside the loop.
  grep -q 'AGENT_F=' "$FN" && bad "$SRC: per-file preserve spawn remains" || ok "$SRC: no per-file preserve spawn"
  grep -q '_CUR_HASH_EARLY' "$FN" && ok "$SRC: early hash present" || bad "$SRC: early hash missing"
  # divergent branch must not re-hash (CUR_HASH) after early classification
  grep -q 'CUR_HASH="$(_lsc_sha256 "$LINKPATH")"' "$FN" && bad "$SRC: duplicate CUR_HASH re-hash remains" || ok "$SRC: no duplicate re-hash"
  grep -q 'for _g in "$_p".bak-unify-' "$FN" && ok "$SRC: prune uses glob" || bad "$SRC: prune glob missing"
  grep -q 'ls -1d "$_p".bak-unify' "$FN" && bad "$SRC: prune still forks ls" || ok "$SRC: prune no ls fork"
}
check_static update-skills.sh
check_static install.sh

run_fn() {
  local SRC="$1" LABEL="$2"
  local D="$SANDBOX/$LABEL"; mkdir -p "$D"
  awk '/^link_shared_core_files\(\) \{/{f=1} f{print} f && /^\}$/{exit}' "$ROOT/$SRC" > "$D/fn.sh"
  (
    set +e
    note() { :; }; warn() { :; }
    . "$D/fn.sh"
    export HOME="$D/home"; mkdir -p "$HOME/.openclaw"
    CANON="$D/ws"; mkdir -p "$CANON/departments/dept-a/role-a" "$CANON/departments/dept-b/role-b"
    printf 'CANON AGENTS\n' > "$CANON/AGENTS.md"; printf 'CANON TOOLS\n' > "$CANON/TOOLS.md"; printf 'CANON USER\n' > "$CANON/USER.md"
    printf 'ARCHAIC unique-A-line\n\nsecond block A\n' > "$CANON/departments/dept-a/role-a/TOOLS.md"
    printf 'CANON TOOLS\n' > "$CANON/departments/dept-b/role-b/TOOLS.md"
    printf 'identity A\n' > "$CANON/departments/dept-a/role-a/IDENTITY.md"
    printf 'identity B\n' > "$CANON/departments/dept-b/role-b/IDENTITY.md"
    # 5 stale unify backups on role-a TOOLS (keep=3 bound must prune to 3 incl new)
    for s in 20260101-000000 20260102-000000 20260103-000000 20260104-000000; do printf 'stale\n' > "$CANON/departments/dept-a/role-a/TOOLS.md.bak-unify-$s"; done
    cat > "$HOME/.openclaw/openclaw.json" <<JSON
{"agents":{"defaults":{"workspace":"$CANON"},"entries":{"main":{"workspace":"$CANON"}}}}
JSON
    OC_JSON="$HOME/.openclaw/openclaw.json"; OC_WORKSPACE_DEFAULT="$CANON"
    EXTRACTED_DIR=""; SKILLS_DIR=""
    link_shared_core_files "$CANON" >/dev/null 2>&1
    R=0
    cmp -s "$CANON/TOOLS.md" "$CANON/departments/dept-a/role-a/TOOLS.md" || { echo "copy-A-failed"; R=1; }
    grep -qF "unique-A-line" "$CANON"/departments/dept-a/role-a/TOOLS.md.bak-unify-* 2>/dev/null || { echo "backup-A-missing"; R=1; }
    grep -qF "unique-A-line" "$CANON"/departments/dept-a/role-a/identity-archive/PRESERVED.*.md 2>/dev/null || { echo "archive-A-missing"; R=1; }
    cmp -s "$CANON/TOOLS.md" "$CANON/departments/dept-b/role-b/TOOLS.md" || { echo "identical-B-touched"; R=1; }
    ls "$CANON"/departments/dept-b/role-b/TOOLS.md.bak-unify-* >/dev/null 2>&1 && { echo "identical-B-backed-up"; R=1; }
    _nb="$(ls "$CANON"/departments/dept-a/role-a/TOOLS.md.bak-unify-* 2>/dev/null | wc -l | tr -d ' ')"
    [ "$_nb" = "3" ] || { echo "prune-bound=$_nb want 3"; R=1; }
    # rerun: idempotent, no second archive block for same content
    link_shared_core_files "$CANON" >/dev/null 2>&1
    _na="$(grep -c 'unique-A-line' "$CANON"/departments/dept-a/role-a/identity-archive/PRESERVED.*.md 2>/dev/null || echo 0)"
    [ "$_na" = "1" ] || { echo "rerun-archive-count=$_na"; R=1; }
    exit $R
  ) && ok "$LABEL: behavior (copy/backup/archive/prune/idempotent)" || bad "$LABEL: behavior failed"
}
run_fn update-skills.sh update
run_fn install.sh install
echo "roundc-c5r-linkshared-speed: PASS=$PASS FAIL=$FAIL"
[ "$FAIL" = "0" ]
