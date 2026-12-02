"""U2 (F09): the client's recorded chat acceptance is a real waiver, in the two
real waiver checks (final assembler override, motion-gate waiver), only when it
is tied to a real message from the run's own chat. The Trevor-signed path stays.

Run: python3 -m pytest -q scripts/core/test_client_acceptance_u2.py   (offline)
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
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import approval_test_support as ATS                        # noqa: E402
import client_acceptance as CA                             # noqa: E402
import never_again as NA                                   # noqa: E402
from final_assembler import assembler as ASM               # noqa: E402
from shot_planner import motion_score as MS                # noqa: E402

CHAT = "c-4242"


def _run(origin=True, studio=False):
    run = os.path.join(tempfile.mkdtemp(prefix="ca-u2-"), "run")
    os.makedirs(os.path.join(run, "control"))
    if origin:
        ATS.set_origin(run, channel="studio" if studio else "whatsapp", conv=CHAT)
    return run


def _client_receipt(reply="yes, that is fine", who=CHAT, **extra):
    d = {"accepted_by": "client", "client_reply": reply, "who": who, "at": "2026-12-01T00:00:00Z"}
    d.update(extra)
    return d


def _write(run, name, doc):
    with open(os.path.join(run, "control", name), "w") as fh:
        json.dump(doc, fh)


def test_a_recorded_client_message_makes_the_acceptance_real():
    run = _run()
    CA.record_client_message(run, "Yes, that is fine!")
    assert CA.check_client_acceptance(run, _client_receipt("yes, that is fine")) is None


def test_a_dict_that_only_says_client_is_refused():
    run = _run()
    assert CA.check_client_acceptance(run, _client_receipt())["ok"] is False   # nothing recorded
    assert NA.check_waiver_for_run(_client_receipt(), run)["ok"] is False


def test_words_that_were_never_recorded_are_refused():
    run = _run()
    CA.record_client_message(run, "yes, that is fine")
    assert CA.check_client_acceptance(run, _client_receipt("yes, do whatever"))["ok"] is False


def test_another_chat_or_an_operator_is_never_the_client():
    run = _run()
    with pytest.raises(CA.AcceptanceError) as e:
        CA.record_client_message(run, "yes, that is fine", who="someone-else")
    assert e.value.code == CA.NOT_FROM_CLIENT
    CA.record_client_message(run, "yes, that is fine")
    assert CA.check_client_acceptance(run, _client_receipt(who="someone-else"))["ok"] is False


def test_a_run_with_no_client_chat_records_and_accepts_nothing():
    run = _run(origin=False)
    with pytest.raises(CA.AcceptanceError) as e:
        CA.record_client_message(run, "yes")
    assert e.value.code == CA.NO_ORIGIN
    assert CA.check_client_acceptance(run, _client_receipt())["ok"] is False


def test_a_studio_order_is_not_a_chat():
    run = _run(studio=True)
    with pytest.raises(CA.AcceptanceError):
        CA.record_client_message(run, "yes, that is fine")


def test_a_question_or_change_request_is_not_an_acceptance():
    run = _run()
    for words in ("is that fine?", "yes but change it", "no"):
        CA.record_client_message(run, words)
        assert CA.check_client_acceptance(run, _client_receipt(words))["ok"] is False, words


def test_trevor_signed_receipt_still_works_everywhere():
    run = _run()
    signed = {"signed_by": "Trevor", "signature": "sig"}
    assert NA.check_waiver_for_run(signed, run) is None
    assert NA.check_waiver_for_run({"signed_by": "anyone"}, run)["ok"] is False
    assert NA.check_waiver(_client_receipt()) is not None          # the old check is unchanged


def test_the_real_assembler_override_accepts_the_clients_recorded_acceptance():
    run = _run()
    doc = _client_receipt(sites=["dup_frames"])
    _write(run, ASM.OVERRIDE_FILE, doc)
    assert ASM.owner_override(run) is None                          # nothing recorded yet
    CA.record_client_message(run, "yes, that is fine")
    got = ASM.owner_override(run)
    assert got and got["sites"] == ["dup_frames"] and got["who"] == CHAT
    _write(run, ASM.OVERRIDE_FILE, dict(doc, who="other-chat"))
    assert ASM.owner_override(run) is None


def test_the_real_motion_waiver_accepts_the_clients_recorded_acceptance():
    run = _run()
    doc = _client_receipt(shots=["s1", "s2"])
    _write(run, MS.MOTION_GATE_WAIVER, doc)
    assert MS.motion_gate_waiver(run) is None
    CA.record_client_message(run, "yes, that is fine")
    got = MS.motion_gate_waiver(run)
    assert got and got["shots"] == ["s1", "s2"]


def test_the_real_checks_still_take_a_trevor_signed_file():
    run = _run()
    _write(run, ASM.OVERRIDE_FILE, {"signed_by": "Trevor", "signature": "s", "who": "Trevor",
                                    "at": "2026-12-01T00:00:00Z", "sites": ["lipsync_evidence"]})
    assert ASM.owner_override(run)["sites"] == ["lipsync_evidence"]

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
