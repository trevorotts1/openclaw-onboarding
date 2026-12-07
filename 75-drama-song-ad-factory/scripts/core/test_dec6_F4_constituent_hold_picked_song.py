#!/usr/bin/env python3
"""DEC6 F4: a song the client did not pick no longer blocks the run.

Skill 75 cause 5, first defect. ``song_choices.constituent_hold`` checked every
OFFERED song's constituent receipt, so once the client had picked version 2 a
FAILed gate on version 1 closed the gate at every later purchase -- the run
stopped on a song the client never chose.

Rule: with a pick recorded, the hold looks only at the picked song. With no
pick, nothing changes: every offered song is still checked.

Run: python3 scripts/core/test_dec6_F4_constituent_hold_picked_song.py
(also collects as pytest). Offline, no spend, made-up fixtures.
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
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# The U1 fixtures build three REAL offered takes through deliver_choices (fake
# transport, ffmpeg sine tones, zero provider calls). Reused, not re-invented,
# so these controls drive the same offer path the run does.
_spec = importlib.util.spec_from_file_location(
    "s75_ww_u1_fixtures", os.path.join(HERE, "song_dispatch", "test_song_dispatch_ww_u1.py"))
_u1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_u1)
SC, SD = _u1.SC, _u1.SD

FLAGGED = {"schema": SD._QC.CONSTITUENT_SCHEMA, "accepted": False, "blocked": ["x"]}


def _flag(run, n):
    st = json.load(open(os.path.join(run, "song-choices", "state.json")))
    st["offered"][str(n)]["receipt"] = dict(FLAGGED)
    SC._write(run, "state.json", st)


def _offered_clean(tmp):
    run, deliv = os.path.join(tmp, "run"), os.path.join(tmp, "delivery")
    SC.deliver_choices(_u1._three(tmp), deliv, run)
    return run


def test_dec6_f4_a_song_the_client_did_not_pick_does_not_block_the_run():
    with tempfile.TemporaryDirectory() as tmp:
        run = _offered_clean(tmp)
        assert SC.constituent_hold(run) is None, "control: all three clean"
        _flag(run, 1)
        assert (SC.constituent_hold(run) or {}).get("reason_code") == \
            "SONG_CONSTITUENT_EVIDENCE_MISSING", "no pick: every offered song is checked"
        # unchanged order: with no pick the dispatch still stops at the pick gate
        assert (SC.dispatch_refusal(False, run) or {}).get("reason_code") == \
            "SONG_PICK_MISSING"
        SC.record_pick(run, "2")
        assert SC.constituent_hold(run) is None, \
            "a song the client did not pick still blocked the run"
        assert SC.dispatch_refusal(False, run) is None
        assert SC.dispatch_refusal(True, run) is None


def test_dec6_f4_with_no_pick_every_offered_song_is_still_checked():
    with tempfile.TemporaryDirectory() as tmp:
        run = _offered_clean(tmp)
        _flag(run, 2)
        h = SC.constituent_hold(run) or {}
        assert h.get("reason_code") == "SONG_CONSTITUENT_EVIDENCE_MISSING"
        assert "2:" in (h.get("detail") or ""), h
        _flag(run, 3)
        h = SC.constituent_hold(run) or {}
        assert "2:" in (h.get("detail") or "") and "3:" in (h.get("detail") or ""), h


if __name__ == "__main__":
    import tempfile as _t
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS %s" % name)
            except AssertionError as exc:
                failures += 1
                print("FAIL %s: %s" % (name, exc))
    print("%d failure(s)" % failures)
    raise SystemExit(1 if failures else 0)
