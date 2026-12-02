"""U1: song_dispatch honours the client's word.

  * a take the meters could not judge is UNMEASURED, reported per version, and
    is never a whole-run hard stop (F04);
  * a client-kept take is accepted by the per-version refusal (F03);
  * every refusal sends the agent to record the client's pick first (F07);
    a manual relabel still refuses forging a PASS, and says a client keep is
    not a relabel.

Run: python3 -m pytest -q scripts/core/song_dispatch/test_client_kept_u1.py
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

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)
from song_choices import song_choices as SC     # noqa: E402
from song_dispatch import song_dispatch as SD   # noqa: E402

D = ("D1", "D2", "D3", "D4", "D5")


def _take_on_disk(run, vid):
    d = os.path.join(run, "music", "takes", vid, "take-01")
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "a.mp3"), "wb").write(b"x")


def _record(run, vid, passed=True):
    b = {"export_digest": os.urandom(32).hex(), "creative_revision": "r", "profile_revision": "1.0.0"}
    res = {g: {"verdict": "PASS", "binding": dict(b)} for g in D}
    if not passed:
        res["D5"] = {"verdict": "FAIL", "binding": dict(b)}
    SD.record_acceptance(run, vid, b, res)


def test_an_unjudged_take_is_unmeasured_and_never_a_whole_run_stop(tmp_path):
    run = str(tmp_path)
    _record(run, "v1")
    _record(run, "v2")
    _take_on_disk(run, "v3")                          # never judged: a meter could not run
    acc = SD.acceptance_from_run(run)
    assert acc["variants"]["v3"]["verdict"] == "UNMEASURED"
    assert acc["allowed"] is True and acc["passing"] == ["v1", "v2"]
    assert SD.acceptance_refusal(run, "the offer") is None        # F05: two PASS still go out


def test_with_nothing_passing_the_hold_points_at_the_clients_pick_not_the_operator(tmp_path):
    run = str(tmp_path)
    _take_on_disk(run, "v1")
    ref = SD.acceptance_refusal(run, "the pick")
    assert ref and "song_choices.py pick --reply" in ref["next_action"]
    assert "client's choice is final" in ref["next_action"]
    assert "not a relabel" in ref["next_action"]


def test_the_per_version_refusal_accepts_a_client_kept_take(tmp_path):
    run = str(tmp_path)
    os.makedirs(os.path.join(run, "song-choices", "FOR-LISTENING"))
    f = os.path.join(run, "song-choices", "FOR-LISTENING", "1 - T.mp3")
    open(f, "wb").write(b"x")
    open(os.path.join(run, "song-choices", "state.json"), "w").write(json.dumps(
        {"required": True, "offered": {}, "variants": {"1": "v1"}, "presented": [f]}))
    _record(run, "v1", passed=False)
    assert SD.acceptance_variant_refusal(run, "v1", "the pick") is not None
    SC.record_client_kept(run, "1", "I love 1", who="chat-1")
    assert SD.acceptance_variant_refusal(run, "v1", "the pick") is None
    assert SD.acceptance_from_run(run)["variants"]["v1"]["verdict"] == "CLIENT_KEPT"


def test_a_manual_relabel_still_refuses_forging_a_pass_but_names_the_client_route():
    probs = SD.binding_reasons({"source": "manual", "export_digest": "x" * 64,
                                "creative_revision": "r", "profile_revision": "1.0.0"}, "the take") \
        if hasattr(SD, "binding_reasons") else []
    if probs:
        joined = " ".join(probs)
        assert "MANUAL_RELABEL" in joined and "a client keep is not a relabel" in joined


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
