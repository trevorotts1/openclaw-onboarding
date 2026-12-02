#!/usr/bin/env python3
"""Lip-sync close-up rule (owner order 2026-10-08): planned per character,
default source image for lip-sync jobs, QC fails a set without a clear mouth.
Mocked, $0. Run: python3 scripts/core/lip_sync/lip_gate/test_lipsync_closeup.py"""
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
CORE = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(CORE, "catalog_calculator"))
try:                                   # pytest imports the lip_gate PACKAGE first,
    from lip_gate import lip_gate as L                # noqa: E402
except ImportError:                    # while a script run gets the module file
    import lip_gate as L                              # noqa: E402
try:                                   # pytest imports the catalog_calculator PACKAGE,
    from catalog_calculator import catalog_calculator as C  # noqa: E402
except ImportError:                    # script run gets the module file
    import catalog_calculator as C                        # noqa: E402

def test_lipsync_closeup():
    # 1. the plan carries one lip-sync close-up per character
    plan = C.image_plan(4, ("9:16",), ["Ana", "Ben"], "m")
    refs = plan["reference_set"]
    assert [r["character"] for r in refs if r["view"] == "lipsync-closeup"] == ["Ana", "Ben"]
    assert plan["reference_images"] == 14

    # 2. every lip-sync attempt uses it as the source image (try 1 and the changed-input try 2; never InfiniTalk)
    pic = L.lipsync_closeup(refs, "Ana")
    seen = []
    def gen(provider, spec):
        seen.append((provider, spec["source_image"]))
        return provider
    bad = {"offset_s": 0.3, "lag_frames": 9, "corr": 0.1, "pct": 0.9, "control_corr": 0.5, "margin": -0.4, "unmeasurable": None}
    L.run_gate("l1", gen, lambda clip: bad, source_image=pic,
               image_check=lambda img: {"pass": True},
               retry_input={"window": "next-best"}, person_verdict="DEFECT", acquire=lambda: None)
    assert seen == [(L.PROVIDER, pic), (L.PROVIDER, pic)], seen

    # 3. QC: missing close-up fails; unclear mouth fails; clear passes
    assert L.check_reference_set(refs, ["Ana", "Ben"], lambda e: True)["pass"]
    no_pic = [r for r in refs if r["view"] != "lipsync-closeup"]
    r = L.check_reference_set(no_pic, ["Ana"], lambda e: True)
    assert not r["pass"] and r["failed"][0]["reason_code"] == L.LIPSYNC_REF_MISSING
    r = L.check_reference_set(refs, ["Ana"], lambda e: False)
    assert not r["pass"] and r["failed"][0]["reason_code"] == L.LIPSYNC_MOUTH_BAD
    print("ALL CHECKS PASS")

if __name__ == "__main__":
    test_lipsync_closeup()
