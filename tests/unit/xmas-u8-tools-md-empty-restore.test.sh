#!/usr/bin/env bash
# XMAS-U8: the canonical TOOLS.md must never be left empty or empty-created.
#
# 2026-12-31 updater-empties-canonical-tools-md / updater-empties-main-tools-md:
# wire_core_updates ran `touch AGENTS TOOLS MEMORY SOUL IDENTITY USER`, which
# re-created a missing canonical TOOLS.md at 0 bytes beside MEMORY.md's own
# touch; link_shared then warned "canonical TOOLS.md is empty or unreadable"
# and the roll never restored it (every agent folder still held the identical
# 19,155-byte copy). Fix: never touch-create a missing core file; link-shared
# restores a missing/empty canonical file from the unique matching copies (or
# refuses when copies disagree). Repeat runs stay unchanged.
# bash 3.2 safe. Hermetic: mktemp sandbox, HOME redirected. No box, no network.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PASS=0; FAIL=0
ok()  { printf '  ok   %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL %s\n' "$1"; FAIL=$((FAIL+1)); }
SANDBOX="$(mktemp -d)"; trap 'rm -rf "$SANDBOX"' EXIT

for SRC in update-skills.sh install.sh; do
  LBL="${SRC%.sh}"
  FN="$SANDBOX/$LBL.fn.sh"
  awk '/^link_shared_core_files\(\) \{/{f=1} f{print} f && /^\}$/{exit}' "$ROOT/$SRC" > "$FN"
  bash -n "$FN" || { bad "$LBL: function does not parse"; continue; }
  grep -q 'RESTORE canonical' "$FN" && ok "$LBL: restore leg present" || bad "$LBL: no restore leg"
  grep -q 'touch "\$CANON_DIR' "$FN" && bad "$LBL: empty-canonical touch still present" \
    || ok "$LBL: never touch-creates an empty canonical file"

  prep() {
    D="$SANDBOX/$LBL-$1"; rm -rf "$D"
    mkdir -p "$D/home/.openclaw/workspace" "$D/home/.openclaw/agents/dept-a" "$D/home/.openclaw/agents/dept-b"
    WS="$D/home/.openclaw/workspace"
    printf 'CANON AGENTS\n' > "$WS/AGENTS.md"
    printf 'CANON TOOLS vX\n' > "$WS/TOOLS.md"
    printf 'CANON USER\n' > "$WS/USER.md"
    printf 'id a\n' > "$D/home/.openclaw/agents/dept-a/IDENTITY.md"
    printf 'id b\n' > "$D/home/.openclaw/agents/dept-b/IDENTITY.md"
    cat > "$D/home/.openclaw/openclaw.json" <<JSON
{"agents":{"defaults":{"workspace":"$WS"},"entries":{"main":{"workspace":"$WS"},"dept-a":{"workspace":"$D/home/.openclaw/agents/dept-a"},"dept-b":{"workspace":"$D/home/.openclaw/agents/dept-b"}}}}
JSON
  }
  run_ls() {
    ( set +e
      note() { printf '%s\n' "$*"; }; warn() { printf 'WARN %s\n' "$*" >&2; }
      # shellcheck disable=SC1090
      . "$FN"
      export HOME="$1/home"
      OC_JSON="$1/home/.openclaw/openclaw.json"; OC_WORKSPACE_DEFAULT="$1/home/.openclaw/workspace"
      link_shared_core_files "$1/home/.openclaw/workspace" )
  }

  # Case 1: canonical TOOLS.md MISSING, identical non-empty copies -> restored
  prep missing
  printf 'SHARED TOOLS LONG COPY\nline2\n' > "$D/home/.openclaw/agents/dept-a/TOOLS.md"
  cp "$D/home/.openclaw/agents/dept-a/TOOLS.md" "$D/home/.openclaw/agents/dept-b/TOOLS.md"
  rm -f "$WS/TOOLS.md"
  OUT="$(run_ls "$D" 2>&1)"
  [ -s "$WS/TOOLS.md" ] && cmp -s "$WS/TOOLS.md" "$D/home/.openclaw/agents/dept-a/TOOLS.md" \
    && printf '%s\n' "$OUT" | grep -q 'RESTORE canonical TOOLS.md' \
    && ok "$LBL: missing canonical TOOLS.md restored from matching copies" \
    || bad "$LBL: missing canonical TOOLS.md not restored ($OUT)"

  # Case 2: canonical TOOLS.md exists but 0 bytes -> restored
  prep empty
  printf 'SHARED TOOLS v2\nbody\n' > "$D/home/.openclaw/agents/dept-a/TOOLS.md"
  cp "$D/home/.openclaw/agents/dept-a/TOOLS.md" "$D/home/.openclaw/agents/dept-b/TOOLS.md"
  : > "$WS/TOOLS.md"
  OUT="$(run_ls "$D" 2>&1)"
  [ -s "$WS/TOOLS.md" ] && cmp -s "$WS/TOOLS.md" "$D/home/.openclaw/agents/dept-a/TOOLS.md" \
    && ok "$LBL: 0-byte canonical TOOLS.md restored from matching copies" \
    || bad "$LBL: 0-byte canonical TOOLS.md not restored ($OUT)"

  # Case 3: copies disagree -> no guess; canonical stays empty, WARN, copies untouched
  prep ambig
  printf 'copy one\n' > "$D/home/.openclaw/agents/dept-a/TOOLS.md"
  printf 'copy two\n' > "$D/home/.openclaw/agents/dept-b/TOOLS.md"
  : > "$WS/TOOLS.md"
  OUT="$(run_ls "$D" 2>&1)"
  [ ! -s "$WS/TOOLS.md" ] && printf '%s\n' "$OUT" | grep -q 'copies disagree' \
    && [ "$(cat "$D/home/.openclaw/agents/dept-a/TOOLS.md")" = "copy one" ] \
    && [ "$(cat "$D/home/.openclaw/agents/dept-b/TOOLS.md")" = "copy two" ] \
    && ok "$LBL: disagreeing copies -> canonical not guessed, no overwrite" \
    || bad "$LBL: ambiguous copies mishandled ($OUT)"

  # Case 4: empty canonical + no copies + no seed -> stays empty, nothing invented
  prep nocopy
  rm -f "$D/home/.openclaw/agents/dept-a/TOOLS.md" "$D/home/.openclaw/agents/dept-b/TOOLS.md"
  : > "$WS/TOOLS.md"
  OUT="$(run_ls "$D" 2>&1)"
  [ ! -s "$WS/TOOLS.md" ] && [ ! -e "$D/home/.openclaw/agents/dept-a/TOOLS.md" ] \
    && [ ! -e "$D/home/.openclaw/agents/dept-b/TOOLS.md" ] \
    && ok "$LBL: no copies -> canonical left empty, agents untouched (fail-open)" \
    || bad "$LBL: empty canonical without copies invented content or changed agents ($OUT)"

  # Case 5: repeat run over the restored tree changes nothing
  prep repeat
  printf 'SHARED TOOLS v3\nbody\n' > "$D/home/.openclaw/agents/dept-a/TOOLS.md"
  cp "$D/home/.openclaw/agents/dept-a/TOOLS.md" "$D/home/.openclaw/agents/dept-b/TOOLS.md"
  : > "$WS/TOOLS.md"
  run_ls "$D" >/dev/null 2>&1
  H1="$(cat "$WS/TOOLS.md" "$D/home/.openclaw/agents/dept-a/TOOLS.md" | shasum -a 256 | cut -d' ' -f1)"
  N1="$(ls -1 "$D/home/.openclaw/agents/dept-a" | wc -l | tr -d ' ')"
  run_ls "$D" >/dev/null 2>&1
  H2="$(cat "$WS/TOOLS.md" "$D/home/.openclaw/agents/dept-a/TOOLS.md" | shasum -a 256 | cut -d' ' -f1)"
  N2="$(ls -1 "$D/home/.openclaw/agents/dept-a" | wc -l | tr -d ' ')"
  [ "$H1" = "$H2" ] && [ "$N1" = "$N2" ] \
    && ok "$LBL: repeat run changes nothing" \
    || bad "$LBL: repeat run changed the restored tree"
done

# updater never creates a missing core file empty (2026-12-31: touch left canonical TOOLS.md 0 bytes)
US="$ROOT/update-skills.sh"
grep -q 'touch "$AGENTS_FILE" "$TOOLS_FILE" "$MEMORY_FILE" "$SOUL_FILE"' "$US" \
  && bad "update-skills.sh still touch-creates the core files (empty TOOLS.md)" \
  || ok "update-skills.sh wire_core_updates no longer touch-creates missing core files"
grep -q 'touch "\$MEMORY_FILE"' "$US" \
  && bad "update-skills.sh still touches MEMORY_FILE empty" \
  || ok "update-skills.sh never touch-creates MEMORY.md empty"
grep -q 'refusing to write an empty result' "$US" \
  && ok "update-skills.sh refuses an empty orphan-END rewrite" \
  || bad "update-skills.sh orphan-END repair has no empty-result guard"

echo ""
echo "=== xmas-u8-tools-md-empty-restore: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
