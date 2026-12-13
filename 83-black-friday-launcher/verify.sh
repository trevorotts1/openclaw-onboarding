#!/usr/bin/env bash
# Read-only verification for the launcher core. Exit 0 pass, non-zero fail.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

# One interpreter for every step below, and it must be dependency-complete.
# L25-BF-40 was exactly the split this removes: an isolated interpreter hid
# user site-packages and reported jsonschema missing while the plain one
# reported it present, so the route tests and check_package could accept a
# missing validator. There is no isolated step left.
# The interpreter is resolved ONCE to an absolute path and printed, so a failure
# names the exact Python that ran (Big Fleet Roll row 23: "No module named attrs"
# came from a python3 nobody could identify afterwards). PYTHON=<path> overrides.
PY="$(command -v "${PYTHON:-python3}" || true)"
if [ -z "$PY" ]; then
    echo "verify: interpreter '${PYTHON:-python3}' was not found on PATH" >&2
    exit 1
fi

echo "== interpreter: $PY =="
"$PY" - <<'PREFLIGHT'
import importlib
import sys

# A REAL import, never importlib.util.find_spec: find_spec only proves the
# package's files are on the path, so jsonschema with its own dependency (attrs)
# missing passed this preflight and then failed ten tests deep with
# "No module named attrs". The Skill 79 validator is loaded too, because it is
# the thing that actually needs jsonschema.
try:
    from launcher_core import checkout  # first: importing the package puts the shared pydeps folder on sys.path
    importlib.import_module("jsonschema")
    if checkout._load_validator() is None:
        raise ImportError("the Skill 79 validator (scripts/validate_checkout.py) was not found")
except Exception as exc:
    raise SystemExit(
        "verify: the Skill 79 checkout validator cannot load under %s (%s: %s). "
        "Install the runtime requirement first (never --break-system-packages, never a venv): "
        "%s -m launcher_core.cli dependencies --install"
        % (sys.executable, type(exc).__name__, exc, sys.executable))
print("dependency-complete interpreter:", sys.executable)
print("runtime requirement importable: jsonschema (and the Skill 79 validator loads)")
PREFLIGHT

echo "== open and decided seams =="
"$PY" -m launcher_core.cli seams

# unittest never loads conftest.py, so the suite runs through a plain discovery here.
# B9 (2026-12-13): per-test timeout. The full discovery is ~1200 tests and the
# BoundToDispatchTests cases each run a real dispatch+assemble (~15-30s per
# case on a loaded Mac), so the suite legitimately takes tens of minutes —
# but one case wedged at 100% CPU for 17+ minutes straight on a fresh-Mac
# install (Angela Tennison second run, 2026-12-13), stalling the installer
# with no diagnosis. Diagnosis: no unbounded loop exists in launcher_core
# (code-scanned); every case passes alone and in pairs; the wedge is
# CPU-starvation/slowness compounding under Python 3.9 + shared dispatch,
# not an infinite loop. Bound it anyway: a single test exceeding
# SKILL83_TEST_TIMEOUT_S (default 180s) dumps its stack (faulthandler),
# fails by name, and the suite continues. The run still ends; nothing spins
# forever. Override: SKILL83_TEST_TIMEOUT_S=<seconds> bash verify.sh
run_unittest() {
    "$PY" - "$HERE" "$@" <<'RUNNER'
import os
import signal
import sys
import unittest

here, argv = sys.argv[1], sys.argv[2:]
sys.path[:0] = [here, here + "/fixtures"]


class _TestTimeout(Exception):
    pass


def _handler(signum, frame):
    raise _TestTimeout()


try:
    _timeout = int(os.environ.get("SKILL83_TEST_TIMEOUT_S", "180"))
except ValueError:
    _timeout = 180
if _timeout > 0 and hasattr(signal, "setitimer") and hasattr(signal, "SIGALRM"):
    signal.signal(signal.SIGALRM, _handler)


# Bound the test-method call itself: unittest TestCase.run() catches bare
# exceptions around _callTestMethod, so arming SIGALRM there (raising
# _TestTimeout inside the test body) lands as a named ERROR for exactly that
# test and the suite continues. (Arming around TestCase.run instead loses the
# timeout to unittest's own except clauses — proven on Python 3.15.)
_orig_call = unittest.TestCase._callTestMethod


def _bounded_call(self, method):
    import faulthandler
    faulthandler.enable()
    signal.setitimer(signal.ITIMER_REAL, _timeout)
    try:
        return _orig_call(self, method)
    except _TestTimeout:
        print("SKILL83_TEST_TIMEOUT_DUMP for %s:" % method.__name__, file=sys.stderr)
        faulthandler.dump_traceback(file=sys.stderr)
        raise _TestTimeout("SKILL83_TEST_TIMEOUT after %ds: %s" % (_timeout, self.id()))
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        faulthandler.disable()


if _timeout > 0 and hasattr(signal, "setitimer"):
    unittest.TestCase._callTestMethod = _bounded_call


unittest.main(module=None, argv=["unittest", "discover", *argv], exit=True)
RUNNER
}

echo "== unit + integration checks =="
run_unittest -s tests -p 'test_*.py' -v

echo "== route invariants, adapter wiring and the offline browser diagnostic =="
# BrowserDiagnosticTests lives in this file and runs here exactly once, through
# discovery. It probes this machine for browser tooling, prints exactly what it
# found, and proves the landing -> checkout route wiring and the Skill 79 order
# form binding without driving a browser; a failure fails this script. Every test
# file in routes/tests runs (test_selection_guard_runtime.py polices the issue 45 guard).
run_unittest -s "$HERE/routes/tests" -p 'test_*.py' -v

echo "== worked-example fixtures =="
"$PY" "$HERE/fixtures/run_fixtures.py"

echo "== 999 dependency package =="
"$PY" -m launcher_core.cli dependencies
