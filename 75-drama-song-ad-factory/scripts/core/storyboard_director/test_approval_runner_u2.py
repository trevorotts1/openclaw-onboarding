"""U2: the storyboard approval goes to the client's own chat with the pictures
attached; a large plan sends its contact sheets; a client's recorded chat
acceptance is the waiver for their own run; the card text has no file path."""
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


def test_small_plan_is_one_ask_with_every_still(monkeypatch):
    run = _run(3)
    calls = ATS.install_fake(monkeypatch)
    AR.run(run, AR.openclaw_sender("123"))
    assert len(calls) == 1 and calls[0]["kind"] == "storyboard"
    assert len(calls[0]["media"]) == 3
    assert all(os.path.isfile(m) for m in calls[0]["media"])


def test_large_plan_sends_the_contact_sheets_with_their_pictures(monkeypatch):
    run = _run(8)
    calls = ATS.install_fake(monkeypatch)
    sent_text = []
    monkeypatch.setattr(AR.subprocess, "run", lambda argv, **k: sent_text.append(argv))
    AR.run(run, AR.openclaw_sender("123"))
    media_counts = [len(c["media"]) for c in calls]
    assert media_counts == [6, 2], media_counts            # sheet 1 and sheet 2
    assert "Contact sheet 1/2" in calls[0]["text"]
    assert sum(media_counts) == 8                           # every shot picture went out
    assert sent_text, "the card pages go out as plain chat text"


def test_text_parts_follow_the_runs_own_channel(monkeypatch):
    from choice_card.intake_card import delivery_outbox as DO
    run = _run(8)
    DO.save_origin(run, DO.origin_record(channel="whatsapp", conversation_id="+15550001"))
    ATS.install_fake(monkeypatch)
    argvs = []
    monkeypatch.setattr(AR.subprocess, "run", lambda argv, **k: argvs.append(argv))
    AR.run(run, AR.openclaw_sender("123"))
    assert argvs
    for argv in argvs:
        assert argv[argv.index("--channel") + 1] == "whatsapp", argv


def test_sender_with_no_pictures_for_a_picture_ask_is_refused(monkeypatch):
    calls = ATS.install_fake(monkeypatch)
    plain = []
    monkeypatch.setattr(AR.subprocess, "run", lambda argv, **k: plain.append(argv))
    send = AR.openclaw_sender("123", run_dir=tempfile.mkdtemp())
    send("Shot cards only", [])      # text with no pictures is plain text, not an ask
    assert calls == [] and len(plain) == 1
    import approval_ask as AA
    with pytest.raises(AA.ApprovalAskRefused) as e:
        AA.send_ask(tempfile.mkdtemp(), "storyboard", "Here are your pictures", [])
    assert e.value.code == "APPROVAL_MEDIA_MISSING"
    with pytest.raises(AA.ApprovalAskRefused):
        AA.send_ask(tempfile.mkdtemp(), "storyboard", "see /Users/x/stills/s1.png",
                    ["/Users/x/stills/s1.png"])


def test_clients_chat_acceptance_is_the_waiver_for_their_own_run():
    ok = AR.check_waiver_receipt({"accepted_by": "client", "client_reply": "yes that is fine, keep it",
                                  "channel": "telegram"})
    assert ok is None
    assert AR.check_waiver_receipt({"accepted_by": "client", "client_reply": ""})["ok"] is False
    assert AR.check_waiver_receipt(None)["ok"] is False
    assert AR.check_waiver_receipt({"signed_by": "Trevor", "signature": "x"}) is None
