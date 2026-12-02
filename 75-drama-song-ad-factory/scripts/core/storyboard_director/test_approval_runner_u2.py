"""U2: the storyboard approval goes to the client's own chat with the pictures
attached; a large plan sends its contact sheets; a client's recorded chat
acceptance is the waiver for their own run; the card text has no file path."""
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

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import approval_test_support as ATS                        # noqa: E402
import storyboard_director.approval_package as AP          # noqa: E402
import storyboard_director.approval_runner as AR           # noqa: E402


def _run(n_shots):
    run = os.path.join(tempfile.mkdtemp(prefix="sbu2-"), "run1")
    sb = os.path.join(run, "storyboard")
    os.makedirs(sb)
    os.makedirs(os.path.join(run, "control"))
    shots, contracts, stills = [], {}, {}
    for i in range(n_shots):
        sid = "s%d" % (i + 1)
        shots.append({"shot_id": sid, "song_start": i * 4.0, "song_end": i * 4.0 + 4.0,
                      "story_stage": "frozen", "location_id": "kitchen"})
        contracts[sid] = {"lyric_text": "line %d" % (i + 1),
                          "viewer_understanding": "she is stuck %d" % (i + 1),
                          "character_action": "sitting at table %d" % (i + 1),
                          "visible_emotion": "stuck"}
        stills[sid] = os.path.join(sb, sid + ".png")
        open(stills[sid], "wb").write(b"png")
    json.dump({"shots": shots}, open(os.path.join(sb, "shot-list.json"), "w"))
    json.dump(contracts, open(os.path.join(sb, "contracts.json"), "w"))
    json.dump(stills, open(os.path.join(sb, "stills.json"), "w"))
    json.dump({"storyboard_approval": "yes"},
              open(os.path.join(run, "control", "card-receipt.json"), "w"))
    return run


def test_card_text_has_no_file_path_and_plain_labels():
    run = _run(3)
    shots, contracts, stills = AR._load(run)
    pkg = AP.build(shots, contracts, stills)
    for still in stills.values():
        assert still not in pkg["message"]
    assert "Picture:" not in pkg["message"]
    for jargon in ("Viewer must understand", "Emotional purpose", "Timing:"):
        assert jargon not in pkg["message"]
    assert 'Say GO if you like them' in pkg["message"]
    assert "shot 2: make her smile" in pkg["message"]


def _chat_run(tmp_path, n, channel="telegram", conv="900100200"):
    run = _run(n)
    ATS.set_origin(run, channel, conv)
    return run


def test_small_plan_is_one_ask_with_every_still(tmp_path, monkeypatch):
    run = _chat_run(tmp_path, 3)
    sent = ATS.capture(monkeypatch)
    AR.run(run, AR.openclaw_sender("900100200"))
    assert len(sent) == 1
    assert len(ATS.media(sent[0])) == 3
    assert all(os.path.isfile(m) for m in ATS.media(sent[0]))
    assert "Say GO if you like them" in ATS.text(sent[0])      # ask and pictures: one message
    assert run not in ATS.text(sent[0])


def test_large_plan_sends_the_contact_sheets_and_the_question_rides_with_the_pictures(
        tmp_path, monkeypatch):
    run = _chat_run(tmp_path, 8)
    sent = ATS.capture(monkeypatch)
    AR.run(run, AR.openclaw_sender("900100200"))
    with_pics = [a for a in sent if ATS.media(a)]
    assert [len(ATS.media(a)) for a in with_pics] == [6, 2]      # sheet 1 and sheet 2
    assert "Contact sheet 1/2" in ATS.text(with_pics[0])
    # EVERY message that asks the question carries pictures; text pages never ask it
    asking = [a for a in sent if "Say GO if you like them" in ATS.text(a)]
    assert asking and all(ATS.media(a) for a in asking), [ATS.text(a)[-80:] for a in asking]
    plain = [a for a in sent if not ATS.media(a)]
    assert plain and all("Say GO" not in ATS.text(a) for a in plain)


def test_every_message_follows_the_runs_own_channel(tmp_path, monkeypatch):
    run = _chat_run(tmp_path, 8, channel="whatsapp", conv="+15550001")
    sent = ATS.capture(monkeypatch)
    AR.run(run, AR.openclaw_sender("+15550001"))
    assert sent
    for argv in sent:
        assert ATS.val(argv, "--channel") == "whatsapp", argv


def test_a_picture_ask_with_no_pictures_or_only_a_path_is_refused():
    import approval_ask as AA
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask(tempfile.mkdtemp(), "storyboard", "Here are your pictures", [])
    assert e.value.code == "APPROVAL_MEDIA_MISSING"
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask(tempfile.mkdtemp(), "storyboard", "see /Us" "ers/x/stills/s1.png",
                    ["/Us" "ers/x/stills/s1.png"])


def test_clients_chat_acceptance_is_the_waiver_for_their_own_run():
    """A bare dict that says "client" is never believed; the words must be
    recorded from the run's own chat (see test_client_acceptance_u2.py)."""
    bare = {"accepted_by": "client", "client_reply": "yes that is fine, keep it",
            "channel": "telegram"}
    assert AR.check_waiver_receipt(bare)["ok"] is False               # no run: not believed
    run = os.path.join(tempfile.mkdtemp(prefix="sbu2-w-"), "run1")
    os.makedirs(os.path.join(run, "control"))
    ATS.set_origin(run, channel="telegram", conv="c-9")
    import client_acceptance as CA
    CA.record_client_message(run, "yes that is fine, keep it")
    assert AR.check_waiver_receipt(dict(bare, who="c-9"), run) is None
    assert AR.check_waiver_receipt(bare, run)["ok"] is False          # not tied to the chat
    assert AR.check_waiver_receipt({"accepted_by": "client", "client_reply": ""})["ok"] is False
    assert AR.check_waiver_receipt(None)["ok"] is False
    assert AR.check_waiver_receipt({"signed_by": "Trevor", "signature": "x"}) is None

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
