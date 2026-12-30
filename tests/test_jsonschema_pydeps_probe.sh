#!/usr/bin/env bash
# tests/test_jsonschema_pydeps_probe.sh   (CON-13 follow-up)
#
# oc_ensure_jsonschema must judge READY from the pydeps folder alone: the
# presentation runner's moving-picture step runs the deck interpreter with -I
# (runner/lanes/extras.py), where the user site and system site are invisible.
# The first probe and the post-install probe pass -I -S. A box whose jsonschema
# is only outside pydeps stays READY ("outside pydeps") and pip --target into
# pydeps is still tried when pip is available. --check uses the same rule.
#
# Offline and hermetic: scratch HOME under mktemp, a stand-in pip module that
# records its arguments and never downloads, stub jsonschema trees. No network.
# Key-like variables are removed from the inherited environment first.
# Exit 0 = all pass, 1 = any failure.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LIB="$REPO/lib-onboarding-state.sh"
MOTION="$REPO/72-motion-video-plus/scripts/motion_contracts.py"
PASS=0; FAIL=0
ok()  { echo "  PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }
has() { [[ "$1" == *"$2"* ]]; }

is_key_like() {
  local _n
  _n="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  case "$_n" in
    *key*|*token*|*secret*|*passw*) return 0 ;;
  esac
  case "$1" in
    *_pat) return 0 ;;
  esac
  return 1
}
for _evar in $(compgen -e); do
  if is_key_like "$_evar"; then unset "$_evar"; fi
done
_left=0
for _evar in $(compgen -e); do
  if is_key_like "$_evar"; then _left=$((_left+1)); fi
done
unset _evar
if [ "$_left" -ne 0 ]; then echo "FATAL: $_left key-like variables remained"; exit 2; fi
unset PYTHONPATH PYTHONUSERBASE PYTHONNOUSERSITE PYTHONHOME OPENCLAW_PREREQS_CHECK \
      OC_PYDEPS_DIR OPENCLAW_ROOT OC_CONFIG OC_SKILLS_DIR OC_PYTHON STUB_PIP_LOG STUB_PIP_MODE

if ! command -v python3 >/dev/null 2>&1; then echo "FATAL: no python3 on PATH"; exit 2; fi
PY0="$(command -v python3)"
T="$(mktemp -d "${TMPDIR:-/tmp}/jsonschema-pydeps-probe.XXXXXX")" || { echo "FATAL: mktemp failed"; exit 1; }
trap 'rm -rf "$T"' EXIT
export PYTHONDONTWRITEBYTECODE=1

echo "=== test_jsonschema_pydeps_probe.sh ==="

py_tag() { "$1" -c 'import sys; print("py%d.%d" % sys.version_info[:2])'; }

write_jsonschema_stub() {   # <site-dir>: jsonschema 4.2.0 stand-in with distribution metadata
  mkdir -p "$1/jsonschema" "$1/jsonschema-4.2.0.dist-info"
  cat > "$1/jsonschema/__init__.py" <<'PYEOF'
__version__ = "4.2.0"


class Draft202012Validator:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("jsonschema stand-in: validation is not run in this test")
PYEOF
  cat > "$1/jsonschema-4.2.0.dist-info/METADATA" <<'METEOF'
Metadata-Version: 2.1
Name: jsonschema
Version: 4.2.0
METEOF
}

write_stub_pip() {   # <site-dir>: module `pip`; logs argv to $STUB_PIP_LOG; writes into --target only when STUB_PIP_MODE=fill
  mkdir -p "$1/pip"
  : > "$1/pip/__init__.py"
  cat > "$1/pip/__main__.py" <<'PIPEOF'
import os
import sys

args = sys.argv[1:]
log = os.environ.get("STUB_PIP_LOG")
if log:
    with open(log, "a") as fh:
        fh.write("|".join(args) + "\n")

if args[:1] == ["--version"]:
    sys.stdout.write("pip 0.0 (stand-in)\n")
    sys.exit(0)

if args[:1] == ["install"] and os.environ.get("STUB_PIP_MODE") == "fill" and "--target" in args:
    target = args[args.index("--target") + 1]
    os.makedirs(os.path.join(target, "jsonschema"), exist_ok=True)
    with open(os.path.join(target, "jsonschema", "__init__.py"), "w") as fh:
        fh.write('__version__ = "4.2.0"\n\n\nclass Draft202012Validator:\n    def __init__(self, *a, **k):\n        raise RuntimeError("stub")\n')
    dist = os.path.join(target, "jsonschema-4.2.0.dist-info")
    os.makedirs(dist, exist_ok=True)
    with open(os.path.join(dist, "METADATA"), "w") as fh:
        fh.write("Metadata-Version: 2.1\nName: jsonschema\nVersion: 4.2.0\n")
    sys.exit(0)

sys.stderr.write("stand-in pip: install refused\n")
sys.exit(1)
PIPEOF
}

new_case() {   # <name>: fresh scratch HOME and OpenClaw root under $T; exports what the function reads
  CASE="$T/$1"
  CASE_HOME="$CASE/home"
  CASE_TMP="$CASE/tmp"
  OCROOT="$CASE_HOME/.openclaw"
  PIPLOG="$CASE/pip.log"
  mkdir -p "$CASE_HOME" "$CASE_TMP" "$OCROOT"
  export HOME="$CASE_HOME" TMPDIR="$CASE_TMP" OPENCLAW_ROOT="$OCROOT" OC_CONFIG="$OCROOT"
  export STUB_PIP_LOG="$PIPLOG" STUB_PIP_MODE="fail"
  unset OC_PYTHON OC_PYDEPS_DIR OC_SKILLS_DIR OPENCLAW_PREREQS_CHECK PYTHONPATH PYTHONUSERBASE PYTHONNOUSERSITE
}

invoke() {   # invoke <interpreter> [--apply|--check]  (sets RC and OUT)
  local _py="$1"; shift
  RC=0
  OUT="$(OC_PYTHON="$_py" "$BASH" -c 'source "$1" >/dev/null 2>&1 || true; shift; oc_ensure_jsonschema "$@"' _ "$LIB" "$@" 2>&1)" || RC=$?
}

motion_help() {   # motion_help <interpreter>  (sets RC and OUT for python -I motion_contracts.py --help)
  RC=0
  OUT="$(cd "$CASE_TMP" && "$1" -I "$MOTION" --help 2>&1)" || RC=$?
}

receipt_value() {   # receipt_value <file> <field>
  [ -f "$1" ] || return 0
  "$PY0" -I -c 'import json, sys
v = json.load(open(sys.argv[1])).get(sys.argv[2])
print("" if v is None else ("true" if v is True else ("false" if v is False else v)))' "$1" "$2" 2>/dev/null || true
}

pip_install_hit() {   # pip_install_hit <log> <target-dir> <requirement>
  [ -f "$1" ] || return 1
  local _line _i _n _parts=()
  while IFS= read -r _line; do
    case "$_line" in install\|*) ;; *) continue ;; esac
    _parts=()
    IFS='|' read -r -a _parts <<< "$_line"
    _n=${#_parts[@]}
    _i=0
    while [ "$_i" -lt "$_n" ]; do
      if [ "${_parts[$_i]}" = "--target" ] && [ "$((_i+1))" -lt "$_n" ] \
         && [ "${_parts[$((_i+1))]}" = "$2" ] && [ "${_parts[$((_n-1))]}" = "$3" ]; then
        return 0
      fi
      _i=$((_i+1))
    done
  done < "$1"
  return 1
}

tree_list() { (cd "$1" && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' -print | LC_ALL=C sort); }

expect_rc() {
  if [ "$RC" -eq "$1" ]; then ok "$2: rc=$1"; else bad "$2: rc=$RC (want $1) out=[$OUT]"; fi
}
expect_has() {
  if has "$1" "$2"; then ok "$3"; else bad "$3 (missing [$2] in out=[$1])"; fi
}
expect_not_has() {
  if has "$1" "$2"; then bad "$3 (found [$2] in out=[$1])"; else ok "$3"; fi
}
expect_file() {
  if [ -f "$1" ]; then ok "$2"; else bad "$2 (no file $1)"; fi
}
expect_no_path() {
  if [ -e "$1" ]; then bad "$2 (exists: $1)"; else ok "$2"; fi
}
expect_install_hit() {
  if pip_install_hit "$PIPLOG" "$1" "jsonschema>=4.0"; then ok "$2"; else bad "$2 (pip log: $(cat "$PIPLOG" 2>/dev/null || echo '<none>'))"; fi
}

# ---------------------------------------------------------------- user folder only + pip fills
new_case "U-fill"
if "$PY0" -m venv --without-pip --system-site-packages "$CASE/py" >/dev/null 2>&1; then
  PY_U="$CASE/py/bin/python3"
  US="$("$PY_U" -c 'import site; print(site.getusersitepackages())')"
  write_jsonschema_stub "$US"
  write_stub_pip "$US"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_U")"
  if [ "$("$PY_U" -c 'import jsonschema; print(jsonschema.__file__)' 2>/dev/null)" = "$US/jsonschema/__init__.py" ]; then
    ok "U-fill precondition: plain python3 sees jsonschema in the scratch user folder"
  else bad "U-fill precondition: plain python3 does not see the user-folder copy"; fi
  if "$PY_U" -I -S -c 'import jsonschema' >/dev/null 2>&1; then bad "U-fill precondition: -I -S still sees the user-folder copy"; else ok "U-fill precondition: -I -S hides the user-folder copy"; fi
  motion_help "$PY_U"
  if [ "$RC" -ne 0 ] && has "$OUT" "ModuleNotFoundError: No module named 'jsonschema'"; then
    ok "U-fill precondition: motion_contracts.py under -I cannot load jsonschema before pydeps is filled"
  else bad "U-fill precondition: motion -I did not fail on jsonschema (rc=$RC out=[$OUT])"; fi
  STUB_PIP_MODE="fill"
  invoke "$PY_U" --apply
  expect_rc 0 "U-fill"
  expect_file "$OCROOT/logs/launch-skills-readiness.json" "U-fill: READY receipt written"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "READY" ] && [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" ready)" = "true" ]; then
    ok "U-fill: receipt says READY"
  else bad "U-fill: receipt not READY"; fi
  if has "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)" "installed into $PYP"; then
    ok "U-fill: receipt detail says installed into pydeps"
  else bad "U-fill: receipt detail [$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)] is not installed into $PYP"; fi
  expect_install_hit "$PYP" "U-fill: pip install --target pydeps was tried"
  expect_file "$PYP/jsonschema/__init__.py" "U-fill: pydeps folder is filled"
  expect_has "$OUT" "installed jsonschema>=4.0 into $PYP and verified the import" "U-fill: OK line names the verified pydeps install"
  motion_help "$PY_U"
  if [ "$RC" -eq 0 ] && ! has "$OUT" "ModuleNotFoundError"; then
    ok "U-fill: python -I motion_contracts.py --help loads jsonschema once pydeps is filled"
  else bad "U-fill: python -I motion_contracts.py --help fails after pydeps fill (rc=$RC out=[$OUT])"; fi
else
  bad "U-fill: could not create the venv"
fi

# ---------------------------------------------------------------- interpreter/system folder only + pip fills
# The venv's own site-packages stands in for the interpreter site: plain python sees
# it, and -I -S (like -S on a system python) hides it.
new_case "S-fill"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_S="$CASE/py/bin/python3"
  SITE_S="$("$PY_S" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
  write_jsonschema_stub "$SITE_S"
  write_stub_pip "$SITE_S"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_S")"
  if [ "$("$PY_S" -c 'import jsonschema; print(jsonschema.__file__)' 2>/dev/null)" = "$SITE_S/jsonschema/__init__.py" ]; then
    ok "S-fill precondition: plain venv python sees jsonschema in its own site folder"
  else bad "S-fill precondition: plain venv python does not see the site-folder copy"; fi
  if "$PY_S" -I -S -c 'import jsonschema' >/dev/null 2>&1; then bad "S-fill precondition: -I -S still sees the site-folder copy"; else ok "S-fill precondition: -I -S hides the site-folder copy"; fi
  STUB_PIP_MODE="fill"
  invoke "$PY_S" --apply
  expect_rc 0 "S-fill"
  expect_file "$OCROOT/logs/launch-skills-readiness.json" "S-fill: READY receipt written"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "READY" ] && has "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)" "installed into $PYP"; then
    ok "S-fill: receipt says READY, installed into pydeps"
  else bad "S-fill: receipt [$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status) / $(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)]"; fi
  expect_install_hit "$PYP" "S-fill: pip install --target pydeps was tried"
  expect_file "$PYP/jsonschema/__init__.py" "S-fill: pydeps folder is filled"
else
  bad "S-fill: could not create the venv"
fi

# ---------------------------------------------------------------- pydeps only (no pip at all)
new_case "P"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_P="$CASE/py/bin/python3"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_P")"
  write_jsonschema_stub "$PYP"
  invoke "$PY_P" --apply
  expect_rc 0 "P"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "READY" ] && [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)" = "already importable" ]; then
    ok "P: receipt READY already importable"
  else bad "P: receipt [$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status) / $(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)]"; fi
  expect_no_path "$PIPLOG" "P: pip was not invoked"
  expect_has "$OUT" "jsonschema-prereq: OK: jsonschema>=4.0 importable in $PY_P" "P: OK line"
else
  bad "P: could not create the venv"
fi

# ---------------------------------------------------------------- nothing at all + pip fails (offline)
new_case "N-fail"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_N="$CASE/py/bin/python3"
  SITE_N="$("$PY_N" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
  write_stub_pip "$SITE_N"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_N")"
  STUB_PIP_MODE="fail"
  invoke "$PY_N" --apply
  expect_rc 2 "N-fail"
  expect_file "$OCROOT/logs/launch-skills-readiness.json" "N-fail: NOT_READY receipt written"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "NOT_READY" ] && [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" ready)" = "false" ]; then
    ok "N-fail: receipt says NOT_READY"
  else bad "N-fail: receipt [$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)]"; fi
  expect_install_hit "$PYP" "N-fail: pip install --target pydeps was tried"
  expect_no_path "$PYP/jsonschema/__init__.py" "N-fail: pydeps is not filled"
  expect_has "$OUT" "FAILED" "N-fail: FAILED line printed"
else
  bad "N-fail: could not create the venv"
fi

# ---------------------------------------------------------------- nothing at all + pip missing
new_case "N-nopip"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_NN="$CASE/py/bin/python3"
  invoke "$PY_NN" --apply
  expect_rc 2 "N-nopip"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "NOT_READY" ]; then ok "N-nopip: receipt NOT_READY"; else bad "N-nopip: receipt not NOT_READY"; fi
  expect_has "$OUT" "pip is not installed" "N-nopip: plain operator line"
  expect_no_path "$PIPLOG" "N-nopip: no pip invoked"
else
  bad "N-nopip: could not create the venv"
fi

# ---------------------------------------------------------------- interpreter/system folder only + pip missing
new_case "S-nopip"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_SN="$CASE/py/bin/python3"
  SITE_SN="$("$PY_SN" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
  write_jsonschema_stub "$SITE_SN"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_SN")"
  invoke "$PY_SN" --apply
  expect_rc 0 "S-nopip"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "READY" ] && [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)" = "importable outside pydeps; pip unavailable to fill pydeps" ]; then
    ok "S-nopip: receipt READY, importable outside pydeps (pip unavailable)"
  else bad "S-nopip: receipt [$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status) / $(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)]"; fi
  expect_has "$OUT" "outside pydeps; pip unavailable to fill pydeps" "S-nopip: OK line says outside pydeps"
  expect_no_path "$PIPLOG" "S-nopip: no pip invoked"
  expect_no_path "$PYP/jsonschema/__init__.py" "S-nopip: pydeps not filled"
else
  bad "S-nopip: could not create the venv"
fi

# ---------------------------------------------------------------- user folder only + pip fails
new_case "U-pipfail"
if "$PY0" -m venv --without-pip --system-site-packages "$CASE/py" >/dev/null 2>&1; then
  PY_UF="$CASE/py/bin/python3"
  US_UF="$("$PY_UF" -c 'import site; print(site.getusersitepackages())')"
  write_jsonschema_stub "$US_UF"
  write_stub_pip "$US_UF"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_UF")"
  STUB_PIP_MODE="fail"
  invoke "$PY_UF" --apply
  expect_rc 0 "U-pipfail"
  if [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status)" = "READY" ] && [ "$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)" = "importable outside pydeps; pydeps fill unavailable" ]; then
    ok "U-pipfail: receipt READY, importable outside pydeps (fill unavailable)"
  else bad "U-pipfail: receipt [$(receipt_value "$OCROOT/logs/launch-skills-readiness.json" status) / $(receipt_value "$OCROOT/logs/launch-skills-readiness.json" detail)]"; fi
  expect_install_hit "$PYP" "U-pipfail: pip install --target pydeps was tried"
  expect_has "$OUT" "outside pydeps; pydeps fill unavailable" "U-pipfail: OK line says outside pydeps"
  expect_no_path "$PYP/jsonschema/__init__.py" "U-pipfail: pydeps not filled"
else
  bad "U-pipfail: could not create the venv"
fi

# ---------------------------------------------------------------- --check in each state (never mutates)
new_case "check-U"
if "$PY0" -m venv --without-pip --system-site-packages "$CASE/py" >/dev/null 2>&1; then
  PY_CU="$CASE/py/bin/python3"
  US_C="$("$PY_CU" -c 'import site; print(site.getusersitepackages())')"
  write_jsonschema_stub "$US_C"
  write_stub_pip "$US_C"
  SNAP_BEFORE="$(tree_list "$CASE_HOME")"
  invoke "$PY_CU" --check
  expect_rc 0 "check-U"
  expect_has "$OUT" "jsonschema-prereq: OK: jsonschema>=4.0 importable in $PY_CU (outside pydeps" "check-U: says outside pydeps"
  expect_no_path "$OCROOT/logs/launch-skills-readiness.json" "check-U: no receipt written"
  expect_no_path "$OCROOT/pydeps" "check-U: no pydeps folder created"
  expect_no_path "$PIPLOG" "check-U: no pip invoked"
  if [ "$(tree_list "$CASE_HOME")" = "$SNAP_BEFORE" ]; then ok "check-U: changed nothing on disk"; else bad "check-U: changed files under HOME"; fi
else
  bad "check-U: could not create the venv"
fi

new_case "check-S"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_CS="$CASE/py/bin/python3"
  SITE_CS="$("$PY_CS" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
  write_jsonschema_stub "$SITE_CS"
  write_stub_pip "$SITE_CS"
  SNAP_BEFORE="$(tree_list "$CASE_HOME")"
  invoke "$PY_CS" --check
  expect_rc 0 "check-S"
  expect_has "$OUT" "jsonschema-prereq: OK: jsonschema>=4.0 importable in $PY_CS (outside pydeps" "check-S: says outside pydeps"
  expect_no_path "$OCROOT/logs/launch-skills-readiness.json" "check-S: no receipt written"
  expect_no_path "$OCROOT/pydeps" "check-S: no pydeps folder created"
  expect_no_path "$PIPLOG" "check-S: no pip invoked"
  if [ "$(tree_list "$CASE_HOME")" = "$SNAP_BEFORE" ]; then ok "check-S: changed nothing on disk"; else bad "check-S: changed files under HOME"; fi
else
  bad "check-S: could not create the venv"
fi

new_case "check-P"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_CP="$CASE/py/bin/python3"
  PYP="$OCROOT/pydeps/$(py_tag "$PY_CP")"
  write_jsonschema_stub "$PYP"
  SNAP_BEFORE="$(tree_list "$CASE_HOME")"
  invoke "$PY_CP" --check
  expect_rc 0 "check-P"
  expect_has "$OUT" "jsonschema-prereq: OK: jsonschema>=4.0 importable in $PY_CP" "check-P: OK line"
  expect_not_has "$OUT" "outside pydeps" "check-P: does not say outside pydeps"
  expect_no_path "$OCROOT/logs/launch-skills-readiness.json" "check-P: no receipt written"
  expect_no_path "$PIPLOG" "check-P: no pip invoked"
  if [ "$(tree_list "$CASE_HOME")" = "$SNAP_BEFORE" ]; then ok "check-P: changed nothing on disk"; else bad "check-P: changed files under HOME"; fi
else
  bad "check-P: could not create the venv"
fi

new_case "check-N"
if "$PY0" -m venv --without-pip "$CASE/py" >/dev/null 2>&1; then
  PY_CN="$CASE/py/bin/python3"
  SNAP_BEFORE="$(tree_list "$CASE_HOME")"
  invoke "$PY_CN" --check
  expect_rc 2 "check-N"
  expect_has "$OUT" "[prereq][83-black-friday-launcher][required] jsonschema" "check-N: prerequisite line printed"
  expect_no_path "$OCROOT/logs/launch-skills-readiness.json" "check-N: no receipt written"
  expect_no_path "$OCROOT/pydeps" "check-N: no pydeps folder created"
  expect_no_path "$PIPLOG" "check-N: no pip invoked"
  if [ "$(tree_list "$CASE_HOME")" = "$SNAP_BEFORE" ]; then ok "check-N: changed nothing on disk"; else bad "check-N: changed files under HOME"; fi
else
  bad "check-N: could not create the venv"
fi

echo ""
echo "  Result: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ] || { echo "  FAIL"; exit 1; }
echo "  OK"
exit 0
