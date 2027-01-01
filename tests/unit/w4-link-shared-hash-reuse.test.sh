#!/usr/bin/env bash
# w4-link-shared-hash-reuse.test.sh (W4) -- _lsc_sha256(CANON) must be called
# exactly once per canonical file per unify run, never once per copy.
#
# Evidence (jane14 pass1, pin bad1b2809): link-shared copied=6500 files in
# ~22 min. _lsc_write_copy re-hashed the canonical SRC on every copy to verify
# the temp file, although link_shared_core_files already precomputed the same
# digests once (CANON_HASH_AGENTS/TOOLS/USER) in the same run. Fix: pass the
# precomputed digest in as an optional 5th argument; _lsc_write_copy falls back
# to hashing SRC itself only when no digest is supplied (behavior unchanged).
#
# This test counts _lsc_sha256 invocations on the canonical files via a PATH
# shim for sha256sum: with N divergent copies the canonical path must be hashed
# exactly 3 times (once per file), while every copy still verifies OK, backs up
# the original and refreshes content. Runs the REAL function extracted from
# BOTH install.sh and update-skills.sh. Hermetic: mktemp sandbox, no box.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d)"; trap 'rm -rf "$SANDBOX"' EXIT

run_one() {
  local SRC="$1" LABEL="$2"
  local D="$SANDBOX/$LABEL"; mkdir -p "$D/bin"
  awk '/^link_shared_core_files\(\) \{/{f=1} f{print} f && /^\}$/{exit}' "$ROOT/$SRC" > "$D/fn.sh"
  bash -n "$D/fn.sh" || { bad "$LABEL: extracted function does not parse"; return; }

  # sha256sum shim: count invocations per path, then delegate to the real tool.
  local REAL_SUM=""
  command -v sha256sum >/dev/null 2>&1 && REAL_SUM="$(command -v sha256sum)"
  [ -n "$REAL_SUM" ] || { bad "$LABEL: no sha256sum on PATH for shim"; return; }
  cat > "$D/bin/sha256sum" <<SHIM
#!/usr/bin/env bash
for a in "\$@"; do case "\$a" in --) ;; *) echo "\$a" >> "$D/hashlog.txt" ;; esac; done
exec "$REAL_SUM" "$@"
SHIM
  chmod +x "$D/bin/sha256sum"

  (
    set +e
    note() { :; }; warn() { :; }
    . "$D/fn.sh"
    export HOME="$D/home"; mkdir -p "$HOME/.openclaw"
    export PATH="$D/bin:$PATH"
    CANON="$D/ws"; mkdir -p "$CANON"
    printf 'canon agents\n' > "$CANON/AGENTS.md"
    printf 'canon tools\n'  > "$CANON/TOOLS.md"
    printf 'canon user\n'   > "$CANON/USER.md"
    # 6 registered divergent workspaces -> 18 divergent copies.
    REGJSON=""
    for i in 1 2 3 4 5 6; do
      W="$D/ws-reg$i"; mkdir -p "$W"
      printf 'old agents %s\n' "$i" > "$W/AGENTS.md"
      printf 'old tools %s\n'  "$i" > "$W/TOOLS.md"
      printf 'old user %s\n'   "$i" > "$W/USER.md"
      REGJSON="${REGJSON:+$REGJSON,}\"dept-reg$i\":{\"workspace\":\"$W\"}"
    done
    cat > "$HOME/.openclaw/openclaw.json" <<JSON
{"agents":{"defaults":{"workspace":"$CANON"},"entries":{"main":{"workspace":"$CANON"}${REGJSON:+,}$REGJSON}}}
JSON
    OC_JSON="$HOME/.openclaw/openclaw.json"; OC_WORKSPACE_DEFAULT="$CANON"
    : > "$D/hashlog.txt"
    link_shared_core_files "$CANON" > "$D/run.log" 2>&1
    R=0
    # every copy landed canonical content (verify path still proves bytes)
    for i in 1 2 3 4 5 6; do
      cmp -s "$CANON/AGENTS.md" "$D/ws-reg$i/AGENTS.md" || { echo "reg$i-agents-not-refreshed"; R=1; }
      cmp -s "$CANON/TOOLS.md"  "$D/ws-reg$i/TOOLS.md"  || { echo "reg$i-tools-not-refreshed"; R=1; }
      cmp -s "$CANON/USER.md"   "$D/ws-reg$i/USER.md"   || { echo "reg$i-user-not-refreshed"; R=1; }
      grep -qF "old agents $i" "$D/ws-reg$i"/AGENTS.md.bak-unify-* 2>/dev/null || { echo "reg$i-no-backup"; R=1; }
    done
    # install.sh prints its done line via note() (no-op stub here) -- assert content, not the line
    if [ "$LABEL" = "updater" ]; then
      grep -q 'failed=0' "$D/run.log" || { echo "done-line-not-clean"; R=1; }
      grep -q 'copied=18' "$D/run.log" || { echo "copied-count-wrong"; R=1; }
    fi
    # canonical hashed once per file (3), NOT once per copy (18+3=21 on base)
    for f in AGENTS.md TOOLS.md USER.md; do
      _cr="$(cd "$CANON" && pwd -P)/$f"
      N="$(grep -cxF "$_cr" "$D/hashlog.txt" || true)"
      [ "$N" = "1" ] || { echo "canon-$f-hashed-$N-times"; R=1; }
    done
    exit $R
  ) > "$D/out.txt" 2>&1
  local RC=$?
  if [ $RC -eq 0 ]; then ok "$LABEL: 18 divergent copies refreshed+backed-up, canonical hashed exactly once per file"
  else bad "$LABEL: $(tr '\n' ' ' < "$D/out.txt")"; fi
}

run_one install.sh install
run_one update-skills.sh updater

echo ""
echo "=== w4-link-shared-hash-reuse: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
