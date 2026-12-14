#!/usr/bin/env bash
# B17: fresh-Mac Python deps in pydeps were not on the interpreter path.
# A stub pydeps folder (jsonschema/PIL/pytest/fitz stubs, the packages
# skills 49 and 59 import) is placed at $OPENCLAW_ROOT/pydeps/py<X.Y>/ of a
# clean venv python that has none of them. Proves:
#   1. bare `python -c 'import jsonschema'` fails (the bug, pre-fix shape);
#   2. oc_pydeps_export publishes the folder;
#   3. 49 verify.sh head propagates PYTHONPATH to a child python;
#   4. 59 verify.sh head and verify-deps.sh propagate it;
#   5. 49 entry and 59 entry propagate it;
#   6. both installers pin reportlab<5 only for a sub-3.10 venv python.
# Offline, hermetic (mktemp only). Exit 0 = all pass.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASS=0; FAIL=0
ok()  { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
T="$(mktemp -d "${TMPDIR:-/tmp}/b17-pydeps.XXXXXX")" || exit 1
trap 'rm -rf "$T"' EXIT
echo "=== test_b17_pydeps_path.sh ==="

if ! python3 -m venv "$T/venv" >/dev/null 2>&1; then
  echo "FATAL: cannot create clean venv"; exit 1
fi
PY="$T/venv/bin/python"; TAG="$("$PY" -c 'import sys; print("py%d.%d" % sys.version_info[:2])')"
export OPENCLAW_ROOT="$T/oc"; mkdir -p "$OPENCLAW_ROOT"
DEPS="$OPENCLAW_ROOT/pydeps/$TAG"; mkdir -p "$DEPS"
for m in jsonschema PIL pytest fitz; do printf '__version__="0-stub"\n' > "$DEPS/$m.py"; done
printf 'def main(): pass\n' > "$DEPS/fitz.py"
unset PYTHONPATH OC_PYDEPS_DIR

if "$PY" -c 'import jsonschema, PIL, pytest, fitz' >/dev/null 2>&1; then
  bad "precondition: clean venv already imports a pydeps package"
else
  ok "precondition: clean venv cannot import pydeps packages (bug reproduced)"
fi

# 2. oc_pydeps_export from lib-onboarding-state.sh
out="$(bash -c '
  source "$1" >/dev/null 2>&1 || true
  oc_pydeps_export "$2"
' _ "$REPO/lib-onboarding-state.sh" "$PY" 2>/dev/null || true)"
if [ "$out" = "$DEPS" ]; then ok "oc_pydeps_export publishes $DEPS"; else bad "oc_pydeps_export gave [$out], want [$DEPS]"; fi

child_sees_path() { # <fragment-file>: run head fragment, print child PYTHONPATH
  bash -c '
    PYTHON="$1"; shift
    eval "$(sed -n "/^# B17:/,/^unset _oc_pydeps/p" "$1")"
    "$PYTHON" -c "import jsonschema, PIL, pytest; print(\"CHILD_IMPORT_OK\")" 2>/dev/null \
      && echo "PATH=$PYTHONPATH"
  ' _ "$PY" "$1" 2>/dev/null || true
}
probe_fragment() { # name, file, begin-regex, end-regex
  local name="$1" f="$2"
  local got
  got="$(bash -c '
    PYTHON="$1"; PY="$1"; shift
    src="$(cat "$1")"
    head="$(printf "%s\n" "$src" | sed -n "/$2/,/$3/p")"
    eval "$head"
    "$PYTHON" -c "import jsonschema" >/dev/null 2>&1 && echo IMPORT_OK
    printf "PATH=%s\n" "${PYTHONPATH:-}"
  ' _ "$PY" "$f" "$3" "$4" 2>/dev/null || true)"
  if printf '%s' "$got" | grep -q 'IMPORT_OK' && printf '%s' "$got" | grep -qF "PATH=$DEPS"; then
    ok "$name propagates pydeps PYTHONPATH to child python"
  else
    bad "$name did not propagate pydeps (got: $got)"
  fi
}

probe_fragment "49 verify.sh"        "$REPO/49-signature-funnel/verify.sh"        '^# B17:' '^unset _oc_pydeps'
probe_fragment "49 entry"            "$REPO/49-signature-funnel/signature-funnel-entry.sh" '^# B17:' '^unset _oc_pydeps'
probe_fragment "59 verify.sh"        "$REPO/59-anthology-engine/verify.sh"        '^# B17:' '^unset _oc_pydeps'
probe_fragment "59 verify-deps.sh"   "$REPO/59-anthology-engine/verify-deps.sh"   '^# B17:' '^unset _oc_pydeps'
probe_fragment "59 entry"            "$REPO/59-anthology-engine/anthology-engine-entry.sh" '^# B17:' '^unset _oc_pydeps'

pin_ok() { # file: spec line present AND gated on sub-3.10 version check
  local f="$1"
  if grep -q 'reportlab<5' "$f" && grep -q "version_info\[:2\] < (3, 10)" "$f"; then ok "$(basename "$f") pins reportlab<5 for sub-3.10 venv"; else bad "$(basename "$f") lacks reportlab<5 sub-3.10 pin"; fi
}
pin_ok "$REPO/install.sh"
pin_ok "$REPO/update-skills.sh"

echo "RESULT: $PASS pass, $FAIL fail"
[ "$FAIL" -eq 0 ]
