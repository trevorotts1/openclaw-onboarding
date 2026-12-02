"""A lip-sync shot keeps ONE picture, and the real present-then-GO path says so.

Drives ``approval_runner.run`` itself (present the storyboard, then the client
says GO), not ``approval_package`` directly, for the two lip-sync cases:
(a) the lip-sync shot also has an end picture on file, (b) it has none.
If ``_present`` drops ``start_only_shots`` from its ``approval_entries`` call the
shown revisions no longer match the approved ones and GO is refused, so these
tests fail on that drop (checked by hand with the argument removed).

Run: python3 -m pytest -q scripts/core/storyboard_director/test_lipsync_present_then_go.py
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
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for p in (CORE, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import storyboard_director.approval_runner as AR     # noqa: E402
from frame_support import approved_frames as AF      # noqa: E402
from test_end_pictures import fixture                # noqa: E402


def _lip_run(end_for_lip_shot):
    run, shots, _c, stills, ends = fixture()
    sb = os.path.join(run, "storyboard")
    for s in shots:
        if s["shot_id"] == "s2":
            s["lip_sync"] = True
    json.dump({"shots": shots}, open(os.path.join(sb, "shot-list.json"), "w"))
    if not end_for_lip_shot:
        ends.pop("s2")
        json.dump(ends, open(os.path.join(sb, "end-stills.json"), "w"))
    return run, stills, ends


@pytest.mark.parametrize("end_for_lip_shot", [True, False], ids=["a-end-on-file", "b-no-end"])
def test_lip_sync_shot_is_presented_and_approved_with_its_start_picture_only(end_for_lip_shot):
    run, stills, ends = _lip_run(end_for_lip_shot)
    sent = []
    shown = AR.run(run, lambda message, images: sent.append((message, list(images))))
    assert shown["action"] == "waiting"
    pictures = [i for _m, imgs in sent for i in imgs]
    # the chat shows the lip-sync shot's start picture and NO end picture for it
    assert [(n, p, *r) for n, p, *r in pictures] == [
        (1, stills["s1"], "start"), (1, ends["s1"], "end"),
        (2, stills["s2"]),
        (3, stills["s3"], "start"), (3, ends["s3"], "end")]
    message = sent[0][0]
    assert "Clip 1: start = shot 1 start picture; end = shot 2 start picture" in message
    assert "Clip 2: start = shot 2 start picture; end = shot 3 end picture" in message

    presented = json.load(open(os.path.join(run, "storyboard", "approval.json")))["shots"]
    assert presented["s2"].get("start_only") and "end_still_sha256" not in presented["s2"]

    done = AR.run(run, lambda m, i: None, reply="GO")
    assert done["action"] == "approved", done
    assert AR.gate_open(run)
    rows = json.load(open(os.path.join(run, "storyboard", "approval.json")))["shots"]
    assert rows["s2"].get("start_only") and "end_still_sha256" not in rows["s2"]
    assert rows["s1"].get("end_still_sha256") and rows["s3"].get("end_still_sha256")

    # dispatch reads the same record: every clip's pair is exactly what was shown
    for n in (1, 2, 3):
        assert AF.adopt(run, n)
        assert AF.refusal(run, n) is None, (n, AF.refusal(run, n))


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
