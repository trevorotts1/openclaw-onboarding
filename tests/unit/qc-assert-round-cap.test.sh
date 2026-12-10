#!/usr/bin/env bash
# tests/unit/qc-assert-round-cap.test.sh
#
# Proves scripts/qc-assert-round-cap.py DISCRIMINATES: one clean case that must
# pass, one case per violation that must fail for exactly that reason, and the
# instrument-error path. A gate that cannot fail is not a gate.
#
# Offline. No network. Fixtures are throwaway folders under TMPDIR.
#
# Run: bash tests/unit/qc-assert-round-cap.test.sh

set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
GATE="$ROOT/scripts/qc-assert-round-cap.py"

[ -f "$GATE" ] || { echo "FATAL: gate not found at $GATE" >&2; exit 2; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/round-cap.XXXXXX")"
cleanup() { rm -rf "$WORK"; }
if [ -z "${KEEP_WORK:-}" ]; then trap cleanup EXIT; fi

FAILURES=0
CHECKS=0

fail() { echo "FAIL: $*" >&2; FAILURES=$((FAILURES + 1)); }
ok()   { echo "ok: $*"; }

assert_rc() { # name expected actual
  CHECKS=$((CHECKS + 1))
  if [ "$2" -eq "$3" ]; then ok "$1 (rc=$3)"; else fail "$1: expected rc=$2, got rc=$3"; fi
}

assert_has() { # name haystack needle
  CHECKS=$((CHECKS + 1))
  case "$2" in
    *"$3"*) ok "$1" ;;
    *) fail "$1: output does not contain '$3'" ;;
  esac
}

assert_lacks() { # name haystack needle
  CHECKS=$((CHECKS + 1))
  case "$2" in
    *"$3"*) fail "$1: output LEAKED '$3'" ;;
    *) ok "$1" ;;
  esac
}

run_gate() { # <outfile> <tickets dir> [extra args...]
  local out="$1" dir="$2"; shift 2
  python3 "$GATE" --tickets "$dir" "$@" > "$out" 2>&1
  echo $?
}

new_dir() { local d="$WORK/$1"; mkdir -p "$d"; echo "$d"; }

# ── 1. clean case passes (rounds 1 and 2 at the cap are legal) ──────────────
D="$(new_dir clean)"
printf '# U001 — fine\n\n**fixer-loop:** 1\n' > "$D/U001.md"
printf '# U002 — fine\n\n**fixer-loop:** 2 (prior)\n\nround: 2\n' > "$D/U002.md"
printf '# U003 — no round recorded\n' > "$D/U003.md"
RC="$(run_gate "$WORK/o.txt" "$D" -v)"
OUT="$(cat "$WORK/o.txt")"
assert_rc "clean: exit" 0 "$RC"
assert_has "clean: says clean" "$OUT" "ROUND CAP: clean"
assert_lacks "clean: no FAIL line" "$OUT" "ROUND-CAP FAIL"

# ── 2. fixer-loop 3 is refused ──────────────────────────────────────────────
D="$(new_dir loop3)"
printf '# U010 — over the cap\n\n**fixer-loop:** 3\n' > "$D/U010.md"
RC="$(run_gate "$WORK/o.txt" "$D")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "fixer-loop 3: exit" 1 "$RC"
assert_has "fixer-loop 3: names the file" "$OUT" "U010.md"
assert_has "fixer-loop 3: names the round" "$OUT" "records round 3 (max 2)"

# ── 3. round: 3 line is refused ─────────────────────────────────────────────
D="$(new_dir round3)"
printf '# U011\n\nround: 3 of 3\n' > "$D/U011.md"
RC="$(run_gate "$WORK/o.txt" "$D")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "round 3: exit" 1 "$RC"
assert_has "round 3: named" "$OUT" "records round 3"

# ── 4. a round-three artifact filename is refused ───────────────────────────
D="$(new_dir artifact)"
printf '{"verdict":"FAIL"}\n' > "$D/FIN-A-r3.json"
RC="$(run_gate "$WORK/o.txt" "$D")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "artifact -r3: exit" 1 "$RC"
assert_has "artifact -r3: named" "$OUT" "FIN-A-r3.json"

D="$(new_dir artifact2)"
printf 'verdict: FAIL\n' > "$D/U012-round-3.md"
RC="$(run_gate "$WORK/o.txt" "$D")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "artifact -round-3: exit" 1 "$RC"

# ── 5. a legal -r2 artifact still passes ────────────────────────────────────
D="$(new_dir artifact-ok)"
printf '{"verdict":"PASS"}\n' > "$D/FIN-A-supervisor-qc-r2.json"
RC="$(run_gate "$WORK/o.txt" "$D")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "artifact -r2: exit" 0 "$RC"

# ── 6. a referee decision does NOT licence round three ──────────────────────
D="$(new_dir referee)"
printf '# U013\n\n**fixer-loop:** 3\nreferee: A - pass with leftovers\n' > "$D/U013.md"
RC="$(run_gate "$WORK/o.txt" "$D")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "referee vs round 3: exit" 1 "$RC"
assert_has "referee vs round 3: named" "$OUT" "records round 3"

# ── 7. missing tickets folder is "nothing to audit", never a red ────────────
RC="$(run_gate "$WORK/o.txt" "$WORK/does-not-exist")"; OUT="$(cat "$WORK/o.txt")"
assert_rc "missing dir: exit" 0 "$RC"
assert_has "missing dir: says so" "$OUT" "nothing to audit"

# ── 8. instrument error fails closed with 2 ─────────────────────────────────
D="$(new_dir instr)"
printf '# x\n' > "$D/U014.md"
RC="$(run_gate "$WORK/o.txt" "$D" --max-rounds 0)"; OUT="$(cat "$WORK/o.txt")"
assert_rc "max-rounds 0: exit" 2 "$RC"
assert_has "max-rounds 0: instrument error" "$OUT" "INSTRUMENT_ERROR"

# ── 9. non-ticket files are ignored ─────────────────────────────────────────
D="$(new_dir other)"
printf 'round: 9\n' > "$D/notes.exe"
RC="$(run_gate "$WORK/o.txt" "$D")"
assert_rc "non-ticket file: exit" 0 "$RC"

# ── 10. the real repo's own tickets are inside the cap ─────────────────────
RC="$(run_gate "$WORK/o.txt" "$ROOT/QUALITY-CONTROL/tickets")"
assert_rc "repo tickets: exit" 0 "$RC"

echo
if [ "$FAILURES" -ne 0 ]; then
  echo "FAILED: $FAILURES of $CHECKS checks" >&2
  exit 1
fi
echo "PASS: $CHECKS checks — round cap bites at round 3, artifact names and instrument errors; rounds 1-2 and -r2 pass."
