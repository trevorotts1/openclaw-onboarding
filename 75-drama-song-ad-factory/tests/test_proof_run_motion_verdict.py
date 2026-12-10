#!/usr/bin/env python3
"""Regression: the Skill 75 proof harness must agree with the N-03 motion rule.

Why this file exists: `scripts/proof_run/run_proof.py` stage 13 once demanded a
motion score for EVERY planned clip. N-03 (motion_score.gate_clips) deliberately
exempts lip-sync takes from story-motion scoring, so on the harness's own
all-lip-sync fixture the gate correctly reports ok/CLIPS_MOTION_PASS with an
EMPTY `scores` map -- and the stage could never pass on main. The harness went
RED and nothing noticed, because no CI job ran it.

The fix keeps the stage honest in both directions: an all-lip-sync timeline is
green, and a NON-lip-sync clip with no score is still RED. That is what these
checks pin, so the stage can never rot back into a false red (or a false green).

Run: python3 tests/test_proof_run_motion_verdict.py
"""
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

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROOF = os.path.join(SKILL, "scripts", "proof_run")
CORE = os.path.join(SKILL, "scripts", "core")
for p in (PROOF, CORE):
    if p not in sys.path:
        sys.path.insert(0, p)

import run_proof as RP                                    # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print("%-52s %s%s" % (name, "PASS" if cond else "FAIL",
                          "" if cond else "  <- " + str(detail)[:200]))
    if not cond:
        FAILS.append(name)


def receipt(segs, motion):
    return {"plan": {"segments": segs}, "motion": motion}


LIPSYNC = {"src": "a.mp4", "lip_sync": True}
LIPSYNC_IDS = {"src": "b.mp4", "lip_sync_line_ids": ["L1"]}
STORY = {"src": "broll.mp4"}


def main():
    # 1. The shipped fixture shape: every clip lip-sync, gate ok, no scores.
    #    N-03 owes no score here, so this is GREEN -- the exact case that
    #    used to be RED on main.
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC, LIPSYNC_IDS],
        {"outcome": "ok", "reason_code": "CLIPS_MOTION_PASS", "scores": {}}))
    check("all-lip-sync timeline is green (N-03)", ok is True, detail)

    # 2. A non-lip-sync clip with no score is still RED: the gate may never
    #    silently pass a story clip nobody scored.
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC, STORY],
        {"outcome": "ok", "reason_code": "CLIPS_MOTION_PASS", "scores": {}}))
    check("unscored non-lip-sync clip is red", ok is False, detail)

    # 3. The same clip, scored: green again. Proves check 2 is not just
    #    "any story clip is red".
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC, STORY],
        {"outcome": "ok", "reason_code": "CLIPS_MOTION_PASS",
         "scores": {"broll.mp4": 0.9}}))
    check("scored non-lip-sync clip is green", ok is True, detail)

    # 4. Extra scores with no clip to explain them would mean the gate scored
    #    a row it does not owe; counts must match exactly.
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC],
        {"outcome": "ok", "reason_code": "CLIPS_MOTION_PASS",
         "scores": {"phantom.mp4": 0.9}}))
    check("score count must match story clips", ok is False, detail)

    # 5. A refused gate stays red whatever the counts say.
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC],
        {"outcome": "rejected", "reason_code": "CLIP_FROZEN_CONFIRMED",
         "scores": {}}))
    check("rejected gate is red", ok is False, detail)

    # 6. An unknown reason word is not a pass.
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC],
        {"outcome": "ok", "reason_code": "SOMETHING_ELSE", "scores": {}}))
    check("unknown reason_code is red", ok is False, detail)

    # 7. An advisory flag is still a pass (N-03: advice, not a block), and
    #    its kept-flagged row rides the receipt.
    ok, detail = RP.motion_receipt_verdict(receipt(
        [LIPSYNC, STORY],
        {"outcome": "ok", "reason_code": "MOTION_FLAG_ADVISORY",
         "scores": {"broll.mp4": 0.001}, "kept_flagged": ["broll.mp4"]}))
    check("advisory flag is green (N-03 advice)", ok is True, detail)

    print("-" * 60)
    if FAILS:
        print("FAILED: %d check(s): %s" % (len(FAILS), ", ".join(FAILS)))
        return 1
    print("ALL PASS: %d checks" % 7)
    return 0


if __name__ == "__main__":
    sys.exit(main())
