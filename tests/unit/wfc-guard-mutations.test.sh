#!/usr/bin/env bash
# RV-02 (review row 25, I-11): the guard mutations run on every pull request.
#
# This is the negative-control suite for the consolidation guards. It unpacks
# the checked-out tree with `git archive HEAD | tar -x` into a temporary
# folder, then for each mutation below it applies the mutation to a fresh copy,
# runs the guard that should catch it, and expects a non-zero exit.
#
# Mutations 1-9 are exactly the negative controls the December 5 fix plan named
# for F-11 and F-12, including the three uncaught mutations. The other three
# uncaught mutations were never written down (UNDETERMINED); they are NOT
# invented here.
#
#   1 delete one old-path link                          sop_path_alias.py --check
#   2 retarget one link to a different SOP              sop_path_alias.py --check
#   3 delete one MOVE-MAP.json                     test-old-paths-resolve.sh
#   4 delete every MOVE-MAP.json                   test-old-paths-resolve.sh
#   5 delete every link under 42-personal-assistant-library
#                                                       sop_path_alias.py --check
#   6 delete the Skill 22 personas link                 sop_path_alias.py --check
#   7 gut one universal SOP                                   sop_zero_loss.py
#   8 add one byte-identical SOP copy                     sop_duplicate_scan.py
#   9 delete department-groups/_baseline/                      sop_zero_loss.py
#
# Before mutating, every guard runs once on the unmutated tree and must pass
# (the positive control): a guard that already fails would "catch" everything
# and prove nothing.
#
# The test prints caught or MISSED per mutation and fails on any MISSED.
# Read-only with respect to the checkout; all copies live under a mktemp -d.
#
# Usage: bash tests/unit/wfc-guard-mutations.test.sh
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
S23="$ROOT/23-ai-workforce-blueprint/scripts"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/wfc-guard-mutations.XXXXXX")" || exit 2
# Rule: every test runs with a throwaway HOME.
HOME="$(mktemp -d "${TMPDIR:-/tmp}/wfc-guard-mutations-home.XXXXXX")" || exit 2
export HOME
export PYTHONDONTWRITEBYTECODE=1

BASE="$TMP/base"
WORK="$TMP/work"
OUT="$TMP/guard.out"
CAUGHT=0
MISSED=0
FAILED_POSITIVE=0

cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT INT TERM

# ── timeouts ────────────────────────────────────────────────────────────────
# Every blocking command goes through timeout_cmd. Prefer coreutils timeout
# (Linux); gtimeout on macOS with coreutils; otherwise a bounded kill fallback.
TIMEOUT_BIN="$(command -v timeout || command -v gtimeout || true)"
timeout_cmd() { # <seconds> <command...>
  local secs="$1" pid w rc
  shift
  if [ -n "$TIMEOUT_BIN" ]; then
    "$TIMEOUT_BIN" "$secs" "$@"
    return $?
  fi
  "$@" &
  pid=$!
  ( sleep "$secs"; kill -9 "$pid" 2>/dev/null ) &
  w=$!
  wait "$pid"
  rc=$?
  kill "$w" 2>/dev/null
  wait "$w" 2>/dev/null
  return "$rc"
}

say()  { printf '%s\n' "$*"; }
caught() { CAUGHT=$((CAUGHT + 1)); say "caught   $*"; }
missed() { MISSED=$((MISSED + 1)); say "MISSED   $*"; }

# ── guards ──────────────────────────────────────────────────────────────────
run_guard() { # <guard-id> <repo-root>  -> exit code of the guard
  case "$1" in
    alias)
      timeout_cmd 60 python3 -I -B "$2/23-ai-workforce-blueprint/scripts/sop_path_alias.py" --check "$2"
      ;;
    oldpaths)
      timeout_cmd 120 bash "$2/scripts/test-old-paths-resolve.sh"
      ;;
    zeroloss)
      timeout_cmd 120 python3 -I -B "$2/23-ai-workforce-blueprint/scripts/sop_zero_loss.py" --repo-root "$2"
      ;;
    dup)
      timeout_cmd 60 python3 -I -B "$2/23-ai-workforce-blueprint/scripts/sop_duplicate_scan.py" --repo-root "$2"
      ;;
    *)
      say "unknown guard id: $1"
      return 99
      ;;
  esac
}

# ── unpack the checked-out tree ─────────────────────────────────────────────
# `git archive HEAD | tar -x` per the fix plan. Written as two commands with an
# explicit output file so each half carries its own timeout.
mkdir -p "$BASE" || exit 2
say "== unpack HEAD into a temporary folder"
if ! timeout_cmd 300 git -C "$ROOT" archive --format=tar --output="$TMP/tree.tar" HEAD; then
  say "FAIL: git archive HEAD failed"
  exit 1
fi
if ! timeout_cmd 300 tar -xf "$TMP/tree.tar" -C "$BASE"; then
  say "FAIL: tar -x failed"
  exit 1
fi
rm -f "$TMP/tree.tar"

# ── positive control ────────────────────────────────────────────────────────
# A guard that is red before any mutation would "catch" everything. Prove each
# guard is green on the unmutated tree first; if not, the run proves nothing.
say "== positive control: every guard passes on the unmutated tree"
for guard in alias oldpaths zeroloss dup; do
  if run_guard "$guard" "$BASE" >"$OUT" 2>&1; then
    say "PASS     $guard on unmutated tree"
  else
    FAILED_POSITIVE=1
    say "FAIL     $guard on unmutated tree (a red guard makes every mutation a false catch)"
    tail -5 "$OUT" | sed 's/^/         /'
  fi
done
if [ "$FAILED_POSITIVE" -ne 0 ]; then
  say "RESULT FAIL: positive control failed; mutations would prove nothing"
  exit 1
fi

# ── mutation helpers ────────────────────────────────────────────────────────
fresh_copy() {
  rm -rf "$WORK"
  mkdir -p "$WORK" || return 1
  timeout_cmd 180 cp -a "$BASE/." "$WORK/"
}

# First old-path alias (sorted) that is a symlink in the copy.
pick_old_path_link() {
  python3 -I -B - "$1" <<'PY'
import json
import os
import sys

root = sys.argv[1]
path = os.path.join(root, "23-ai-workforce-blueprint", "department-groups", "ALIASES.json")
aliases = json.load(open(path, encoding="utf-8"))["aliases"]
links = sorted(k for k in aliases if os.path.islink(os.path.join(root, k)))
print(links[0] if links else "")
PY
}

# The same pick, plus the new path of a different link (for the retarget).
pick_retarget_pair() {
  python3 -I -B - "$1" <<'PY'
import json
import os
import sys

root = sys.argv[1]
path = os.path.join(root, "23-ai-workforce-blueprint", "department-groups", "ALIASES.json")
aliases = json.load(open(path, encoding="utf-8"))["aliases"]
links = sorted(k for k in aliases if os.path.islink(os.path.join(root, k)))
if len(links) < 2:
    sys.exit(1)
print("%s\t%s" % (links[0], aliases[links[1]]))
PY
}

# ── the nine mutations ──────────────────────────────────────────────────────
# Each returns 0 only when the mutation was actually applied.

m1_delete_old_path_link() {
  local link
  link="$(pick_old_path_link "$WORK")" || return 1
  [ -n "$link" ] || return 1
  rm -f "$WORK/$link"
}

m2_retarget_link() {
  local pair link new
  pair="$(pick_retarget_pair "$WORK")" || return 1
  link="${pair%%	*}"
  new="${pair#*	}"
  [ -n "$link" ] && [ -n "$new" ] || return 1
  ln -sfn "$WORK/$new" "$WORK/$link"
}

m3_delete_one_move_map() {
  local mm
  mm="$(find "$WORK/23-ai-workforce-blueprint/department-groups" -mindepth 2 -maxdepth 2 -name MOVE-MAP.json | sort | head -1)"
  [ -n "$mm" ] || return 1
  rm -f "$mm"
}

m4_delete_every_move_map() {
  local mm n=0
  for mm in "$WORK"/23-ai-workforce-blueprint/department-groups/*/MOVE-MAP.json; do
    [ -f "$mm" ] || continue
    rm -f "$mm"
    n=$((n + 1))
  done
  [ "$n" -gt 0 ]
}

m5_delete_pal_links() {
  local d="$WORK/42-personal-assistant-library" l n=0
  [ -d "$d" ] || return 1
  while IFS= read -r l; do
    rm -f "$l"
    n=$((n + 1))
  done <<EOF
$(find "$d" -type l)
EOF
  [ "$n" -gt 0 ]
}

m6_delete_skill22_personas_link() {
  local link="$WORK/22-book-to-persona-coaching-leadership-system/personas"
  [ -L "$link" ] || return 1
  rm -f "$link"
}

m7_gut_universal_sop() {
  local link target
  link="$(find "$WORK/universal-sops" -maxdepth 1 -type l -name '*.md' | sort | head -1)"
  [ -n "$link" ] || return 1
  target="$(python3 -I -B -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$link")"
  [ -f "$target" ] || return 1
  # Replace the whole SOP body with one line: the bytes no longer match the
  # baseline and every section body is gone.
  rm -f "$target"
  printf '# gutted by the guard-mutation negative control\n' > "$target"
}

m8_add_identical_copy() {
  local src="$WORK/universal-sops/_content-manifest.json" c py
  # Any real file from an old SOP home works; an SOP markdown is the honest
  # case. Fall back to the manifest if no markdown link exists.
  for c in "$WORK"/universal-sops/*.md; do
    [ -e "$c" ] || continue
    src="$c"
    break
  done
  [ -e "$src" ] || return 1
  py="$WORK/universal-sops/GUARD-MUTATION-IDENTICAL-COPY.md"
  cp "$src" "$py"
}

m9_delete_baseline() {
  local d="$WORK/23-ai-workforce-blueprint/department-groups/_baseline"
  [ -d "$d" ] || return 1
  rm -rf "$d"
}

# ── run each mutation against a fresh copy ──────────────────────────────────
check_mutation() { # <n> <label> <guard-id> <mutation-fn>
  local n="$1" label="$2" guard="$3" fn="$4"
  if ! fresh_copy; then
    missed "$n/9 $label (could not make a fresh copy)"
    return
  fi
  if ! "$fn"; then
    missed "$n/9 $label (mutation could not be applied)"
    return
  fi
  if run_guard "$guard" "$WORK" >"$OUT" 2>&1; then
    missed "$n/9 $label -> $guard"
    say "         guard exited 0; output tail:"
    tail -5 "$OUT" | sed 's/^/         /'
  else
    caught "$n/9 $label -> $guard"
  fi
  rm -rf "$WORK"
}

say "== guard mutations (each against a fresh copy of HEAD)"
check_mutation 1 "delete one old-path link"                            alias    m1_delete_old_path_link
check_mutation 2 "retarget one link to a different SOP"                alias    m2_retarget_link
check_mutation 3 "delete one MOVE-MAP.json"                            oldpaths m3_delete_one_move_map
check_mutation 4 "delete every MOVE-MAP.json"                          oldpaths m4_delete_every_move_map
check_mutation 5 "delete every link under 42-personal-assistant-library" alias  m5_delete_pal_links
check_mutation 6 "delete the Skill 22 personas link"                    alias   m6_delete_skill22_personas_link
check_mutation 7 "gut one universal SOP"                               zeroloss m7_gut_universal_sop
check_mutation 8 "add one byte-identical SOP copy"                     dup      m8_add_identical_copy
check_mutation 9 "delete department-groups/_baseline/"                 zeroloss m9_delete_baseline

say ""
if [ "$MISSED" -ne 0 ]; then
  say "RESULT FAIL: $CAUGHT of 9 caught, $MISSED MISSED"
  exit 1
fi
say "RESULT PASS: $CAUGHT of 9 caught"
exit 0
