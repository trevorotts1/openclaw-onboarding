#!/usr/bin/env python3
"""Per-ad spoken share target. Run: python3 core/spoken_share/test_per_ad_target.py"""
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
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import spoken_share as S  # noqa: E402

def test_per_ad_target():
    assert S.target_for_range() == 22.5 and S.target_for_range((15, 20)) == 17.5
    r = S.check_share(0.175, target_pct=17.5)
    assert r["verdict"] == "PASS" and r["target_pct"] == 17.5, r
    assert S.check_share(0.175)["verdict"] == "PASS"          # default 22.5: 5 points, accept
    assert S.check_share(0.10, target_pct=17.5)["verdict"] == "FLAG"
    assert S.check_share(0.05, target_pct=17.5)["verdict"] == "FAIL"
    print("ok: per-ad spoken target")

if __name__ == "__main__":
    test_per_ad_target()
