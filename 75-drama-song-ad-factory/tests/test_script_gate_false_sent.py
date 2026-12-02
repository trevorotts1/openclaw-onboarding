#!/usr/bin/env python3
"""ST11A regression: no false sent=True on a studio script run.

Defect: with control/studio-order.json present and no --target, the script
gate marked the run sent with zero Studio publication calls -- chat/text
delivery alone counted as Studio-sent.

Pin, driven exactly like the E05 repro (factory._script_gate with a stubbed
studio seam): (a) U2: when the studio publish is refused the chat copy still
goes out and sent is True (the studio page is an optional mirror, never a
gate), with no studio receipt; (b) when the publish succeeds, sent is True and
control/studio-script-receipt.json exists. A false sent (marked sent while the
CHAT send failed) is pinned in scripts/core/script_approval/test_stage_u2.py.

Run: python3 tests/test_script_gate_false_sent.py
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
from types import SimpleNamespace

CORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "core")
IP = os.path.join(CORE, "intake_preflight")
SA_DIR = os.path.join(CORE, "script_approval")
for p in (IP, SA_DIR, CORE):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_stage_purpose as T  # noqa: E402
from script_approval import script_approval as SA  # noqa: E402
import factory as F  # noqa: E402


def drive(publish_result):
    """A studio-ordered run through the real gate with a counting studio stub."""
    pubs = []

    def fake_publish(*a, **k):
        pubs.append((a, k))
        return publish_result

    F._studio_publish = fake_publish
    run = T.run_dir(T.story())
    with open(os.path.join(run, "control", "studio-order.json"), "w", encoding="utf-8") as f:
        json.dump({"order_id": "ord-1"}, f)
    r = F._script_gate(run, SimpleNamespace(target="", reply=None, run_dir=run), None)
    return r, SA.record_for(run), pubs, run


def test_refused_studio_publish_never_blocks_the_chat_copy():
    """U2 (the client's chat comes first): the studio page is an optional
    mirror. A refused publish is still attempted, but the chat copy goes out
    and the run is marked sent; no studio receipt is written."""
    r, rec, pubs, run = drive(None)
    assert r["outcome"] == "waiting", r
    assert len(pubs) == 1, pubs                       # the gate attempted the Studio publish
    assert rec is not None and rec.get("sent") is True, rec
    assert len(r["delivered"]) == 1 and "THE SONG LYRICS" in r["delivered"][0], r
    assert not os.path.exists(os.path.join(run, "control", "studio-script-receipt.json"))
    assert os.path.exists(os.path.join(run, "control", "studio-mirror-error.json"))


def test_successful_studio_publish_marks_sent_and_writes_receipt():
    r, rec, pubs, run = drive({"receipt": "r1", "approval": "script"})
    assert r["outcome"] == "waiting", r
    assert len(pubs) == 1, pubs
    assert rec is not None and rec.get("sent") is True, rec
    assert len(r["delivered"]) == 1 and "THE SONG LYRICS" in r["delivered"][0], r
    receipt = os.path.join(run, "control", "studio-script-receipt.json")
    assert os.path.exists(receipt), receipt
    assert json.load(open(receipt, encoding="utf-8")).get("approval") == "script"


if __name__ == "__main__":
    test_refused_studio_publish_never_blocks_the_chat_copy()
    print("PASS test_refused_studio_publish_never_blocks_the_chat_copy")
    test_successful_studio_publish_marks_sent_and_writes_receipt()
    print("PASS test_successful_studio_publish_marks_sent_and_writes_receipt")
    print("ALL PASS")
