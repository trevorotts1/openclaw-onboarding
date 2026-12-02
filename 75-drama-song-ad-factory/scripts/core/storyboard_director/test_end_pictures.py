"""Trevor 2026-12-01: the storyboard approval shows BOTH pictures of every clip.

A START picture and an END picture per shot, shown directly in the chat as
images ("Shot N - start", "Shot N - end"); a missing end picture refuses
END_STILL_MISSING; changing the end picture invalidates that shot's approval;
"shot 2 end: ..." redoes only the end picture.

Run: python3 -m pytest -q scripts/core/storyboard_director/test_end_pictures.py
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

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import storyboard_director.approval_package as AP   # noqa: E402
import storyboard_director.approval_runner as AR    # noqa: E402


def fixture(agnes=True, end=True):
    run = os.path.join(tempfile.mkdtemp(prefix="sbend-"), "run1")
    sb = os.path.join(run, "storyboard")
    os.makedirs(sb)
    os.makedirs(os.path.join(run, "control"))
    shots, contracts, stills, ends = [], {}, {}, {}
    for i in range(3):
        sid = "s%d" % (i + 1)
        shots.append({"shot_id": sid, "song_start": i * 8.0, "song_end": i * 8.0 + 8.0,
                      "story_stage": "frozen", "location_id": "kitchen"})
        contracts[sid] = {"lyric_text": "line %d" % (i + 1),
                          "viewer_understanding": "she is stuck %d" % (i + 1),
                          "character_action": "sitting at table %d" % (i + 1),
                          "visible_emotion": "stuck"}
        stills[sid] = os.path.join(sb, sid + ".png")
        open(stills[sid], "wb").write(b"start-%d" % i)
        ends[sid] = os.path.join(sb, sid + "-end.png")
        open(ends[sid], "wb").write(b"end-%d" % i)
    json.dump({"shots": shots}, open(os.path.join(sb, "shot-list.json"), "w"))
    json.dump(contracts, open(os.path.join(sb, "contracts.json"), "w"))
    json.dump(stills, open(os.path.join(sb, "stills.json"), "w"))
    if end:
        json.dump(ends, open(os.path.join(sb, "end-stills.json"), "w"))
    json.dump({"storyboard_approval": "yes",
               **({"agnes": {"answer": "yes"}} if agnes else {})},
              open(os.path.join(run, "control", "card-receipt.json"), "w"))
    return run, shots, contracts, stills, ends


def test_package_has_two_images_per_shot_and_both_pictures_in_the_card():
    _, shots, contracts, stills, ends = fixture()
    pkg = AP.build(shots, contracts, stills, end_stills=ends)
    assert pkg["images"] == [p for s in ("s1", "s2", "s3") for p in (stills[s], ends[s])]
    for e in pkg["items"]:
        assert e["end_still"] == ends[e["shot_id"]]
        assert "a start picture and an end picture (both attached)" in pkg["message"]
        assert e["still"] not in pkg["message"] and e["end_still"] not in pkg["message"]
    sheet_images = [i for sh in pkg["sheets"] for i in sh["images"]]
    assert sheet_images[:2] == [(1, stills["s1"], "start"), (1, ends["s1"], "end")]
    legacy = AP.build(shots, contracts, stills)         # a start-only run is unchanged
    assert legacy["images"] == [stills[s] for s in ("s1", "s2", "s3")]
    assert "end picture" not in legacy["message"]


def test_a_missing_end_picture_refuses_by_name():
    _, shots, contracts, stills, ends = fixture()
    os.remove(ends["s2"])
    try:
        AP.build(shots, contracts, stills, end_stills=ends)
    except AP.ApprovalError as exc:
        assert exc.code == AP.END_STILL_MISSING == "END_STILL_MISSING" and "s2" in str(exc)
    else:
        raise AssertionError("a shot with no end picture was approved")
    # a shot that keeps one picture (a lip-sync close-up) is exempt
    pkg = AP.build(shots, contracts, stills, end_stills=ends, start_only_shots=("s2",))
    assert "end_still" not in next(i for i in pkg["items"] if i["shot_id"] == "s2")


def test_changing_the_end_picture_invalidates_that_shots_approval():
    _, shots, contracts, stills, ends = fixture()
    before = AP.approval_entries(shots, contracts, stills, end_stills=ends)
    open(ends["s2"], "wb").write(b"a different ending")
    after = AP.approval_entries(shots, contracts, stills, end_stills=ends)
    assert before["s1"]["revision"] == after["s1"]["revision"]
    assert before["s2"]["revision"] != after["s2"]["revision"]
    assert before["s2"]["end_still_sha256"] != after["s2"]["end_still_sha256"]
    legacy = AP.approval_entries(shots, contracts, stills)
    assert "end_still_sha256" not in legacy["s1"]


def test_runner_sends_start_and_end_images_per_shot_and_go_approves():
    run, *_ = fixture()
    sent = []
    first = AR.run(run, lambda message, images: sent.append((message, list(images))))
    assert first["action"] == "waiting" and first["images"] == 6
    images = [i for _m, imgs in sent for i in imgs]
    assert [(n, role) for n, _p, role in images] == [
        (1, "start"), (1, "end"), (2, "start"), (2, "end"), (3, "start"), (3, "end")]
    done = AR.run(run, lambda m, i: None, reply="GO")
    assert done["action"] == "approved"
    assert AR.gate_open(run)
    state = json.load(open(os.path.join(run, "storyboard", "approval.json")))
    assert all(r.get("end_still_sha256") for r in state["shots"].values())


def test_the_sender_attaches_both_pictures_of_a_clip_in_one_ask(monkeypatch):
    import approval_test_support as ATS
    run, _s, _c, stills, ends = fixture()
    ATS.set_origin(run, "telegram", "900100200")
    sent = ATS.capture(monkeypatch)
    send = AR.openclaw_sender("900100200", run_dir=run)
    send("Storyboard (pictures attached)\n\nSay GO if you like them",
         [(1, stills["s1"], "start"), (1, ends["s1"], "end"), (2, stills["s2"])])
    with_pics = [a for a in sent if ATS.media(a)]
    assert len(with_pics) == 1
    assert ATS.media(with_pics[0]) == [stills["s1"], ends["s1"], stills["s2"]]
    assert "Say GO" in ATS.text(with_pics[0])


def test_a_run_that_needs_end_pictures_refuses_until_every_shot_has_one():
    run, *_ = fixture(end=False)                    # Agnes: 2 pictures per clip
    try:
        AR.run(run, lambda m, i: None)
    except AP.ApprovalError as exc:
        assert exc.code == "END_STILL_MISSING"
    else:
        raise AssertionError("approval was shown with no end pictures")


def test_a_start_only_model_keeps_one_picture():
    run, *_ = fixture(agnes=False, end=False)       # no Agnes, no lock, no end file
    sent = []
    AR.run(run, lambda m, i: sent.extend(i))
    assert [len(i) for i in sent] == [2, 2, 2] and all(len(i) == 2 for i in sent)


def test_reply_role_reads_which_picture_to_redo():
    assert AR.reply_role("shot 2 end: she looks up") == "end"
    assert AR.reply_role("shot 2 start: closer") == "start"
    assert AR.reply_role("shot 2: change the room") == "both"
    assert AR._parse_reply("shot 2 end: she looks up") == ("revise", (["2"], "she looks up"))


def test_end_only_revision_redoes_the_end_picture_and_nothing_else():
    run, shots, contracts, stills, ends = fixture()
    sent = []
    AR.run(run, lambda m, i: None)
    AR.run(run, lambda m, i: None, reply="GO")
    new_end = os.path.join(run, "storyboard", "s2-end-new.png")
    open(new_end, "wb").write(b"new ending")
    made = []
    out = AR.run(run, lambda m, i: sent.append(list(i)), reply="shot 2 end: she smiles",
                 make_still=lambda sid, card: (made.append(sid), new_end)[1])
    assert out["action"] == "revised" and out["shot_id"] == "s2", out
    assert made == ["s2"]
    assert json.load(open(os.path.join(run, "storyboard", "end-stills.json")))["s2"] == new_end
    assert json.load(open(os.path.join(run, "storyboard", "stills.json")))["s2"] == stills["s2"]
    assert [(n, role) for n, _p, role in sent[0]] == [(2, "start"), (2, "end")]
    assert "s1" in out["kept"] and "s2" not in out["kept"]


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
