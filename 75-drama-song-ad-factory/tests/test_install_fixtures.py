#!/usr/bin/env python3
"""S75-T33 — runnable entry point for the supported-install fixtures.

Thin wrapper over tests/install_fixtures/harness.py --self-check.

Candidate resolution:
  ONB   $DSAF_ONB_CANDIDATE, else the checkout this file ships in (parents[2])
  N999  $DSAF_N999_CANDIDATE (required; exit 2 with a clear message if absent)

Exit 0 = every row ok; 1 = any FAIL; 2 = a candidate could not be resolved
(nothing was checked — never reported as a pass).
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import importlib.util
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS = HERE / "install_fixtures" / "harness.py"


def load_harness():
    spec = importlib.util.spec_from_file_location("s75_install_harness", HARNESS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    if not HARNESS.is_file():
        print(f"resolve-failure: harness missing at {HARNESS}", file=sys.stderr)
        return 2
    harness = load_harness()
    argv = ["--self-check", "--keep" if "--keep" in sys.argv else ""]
    argv = [a for a in argv if a]
    onb = os.environ.get("DSAF_ONB_CANDIDATE") or str(HERE.parent.parent)
    n999 = os.environ.get("DSAF_N999_CANDIDATE")
    if not n999:
        print("resolve-failure: set DSAF_N999_CANDIDATE to a 999-setup checkout "
              "(nothing checked; this is not a pass)", file=sys.stderr)
        return 2
    return harness.main(argv + ["--candidate-onb", onb, "--candidate-n999", n999])


if __name__ == "__main__":
    sys.exit(main())
