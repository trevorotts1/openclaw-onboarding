#!/usr/bin/env python3
"""End-to-end: the live run sends card + still for every shot BEFORE any video
submit, waits, GO continues, an edit re-sends one shot, No auto-approves
silently, resume never duplicates. Providers and the delivery sink are mocked.

Run: python3 core/storyboard_director/test_approval_runner.py  (stdlib, no spend)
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
import importlib
import json
import os
import sys
import tempfile

CORE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CORE not in sys.path:
    sys.path.insert(0, CORE)

import state_store as SS                                  # noqa: E402
import storyboard_director.approval_runner as AR          # noqa: E402
import kie_dispatch.model_lock as ML                      # noqa: E402
from batch_mode import batch as BATCH                     # noqa: E402

sys.path.insert(0, os.path.join(CORE, "intake_preflight"))
import factory as FACTORY                                 # noqa: E402

KD = importlib.import_module("kie_dispatch.kie_dispatch")
VIDEO_MODEL = "minimax-h3/image-to-video"
FAILS = []


def check(name, cond, detail=""):
    print("%s: %s%s" % ("ok" if cond else "FAIL", name, "" if cond else " (%s)" % (detail,)))
    if not cond:
        FAILS.append(name)


def make_run(choice="yes", *, governed=False):
    run = os.path.join(tempfile.mkdtemp(prefix="sbrun-"), "run1")
    sb = os.path.join(run, "storyboard")
    os.makedirs(sb)
    os.makedirs(os.path.join(run, "control"))
    shots, contracts, stills, ends = [], {}, {}, {}
    for i in range(3):
        sid = "s%d" % (i + 1)
        shots.append({"shot_id": sid, "song_start": i * 8.0, "song_end": i * 8.0 + 8.0,
                      "story_stage": "frozen", "location_id": "kitchen"})
        if governed:
            shots[-1].update(lyric_line_ids=["l%d" % (i + 1)],
                             visual_objective="she makes choice %d" % (i + 1),
                             character_ids=["christine"], wardrobe_ids=["suit"],
                             product_visibility="featured" if i == 1 else "none",
                             camera_direction="close-up direction %d" % (i + 1), reference_assets=[],
                             image_model_capability_request={}, video_model_capability_request={},
                             continuity_constraints=[], negative_constraints=[], cost_estimate=10,
                             qc_requirements=["speaker-visibility"], status="planned")
        contracts[sid] = {"lyric_text": "line %d" % (i + 1),
                          "viewer_understanding": "she is stuck %d" % (i + 1),
                          "character_action": "sitting at table %d" % (i + 1),
                          "visible_emotion": "stuck"}
        stills[sid] = os.path.join(sb, sid + ".png")
        open(stills[sid], "wb").write(b"png")
        ends[sid] = os.path.join(sb, sid + "-end.png")
        open(ends[sid], "wb").write(b"end-png")
    json.dump({"shots": shots}, open(os.path.join(sb, "shot-list.json"), "w"))
    json.dump(contracts, open(os.path.join(sb, "contracts.json"), "w"))
    json.dump(stills, open(os.path.join(sb, "stills.json"), "w"))
    json.dump(ends, open(os.path.join(sb, "end-stills.json"), "w"))
    if governed:
        # The two factory-next assertions require a real production handoff,
        # legal stage transitions/artifacts and current whole-script decisions.
        from test_production_process import confirmed_run, complete_stage, approve_script
        confirmed_run(run, script=True, song=False, storyboard=True)
        for stage in ("research", "creative-strategy", "script-lyrics"):
            complete_stage(run, stage)
        approve_script(run)
        for stage in ("music", "continuity-bible", "storyboard", "image-keyframes"):
            complete_stage(run, stage)
    else:
        if choice:
            json.dump({"storyboard_approval": choice}, open(os.path.join(run, "control", "card-receipt.json"), "w"))
        with SS.Store(os.path.join(run, "control", "state.sqlite3")) as st:
            st.init_run("run1", [s for s, _ in BATCH.STAGES])
    _seed_gate4(run, lock_model=not governed)
    return run


def _seed_gate4(run, *, lock_model=True):
    """The Gate 4 sources a real run carries, then ONE recap and the operator's
    Go bound to its digest. `next` reads exactly these before it may hand out
    the paid video stage: picked song + its digest, the locked video model and
    the spend ledger. Seeding them is what a real run does before the recap;
    without them the stage correctly refuses with FINAL_RECAP_MISSING."""
    import hashlib
    import final_recap as FR
    import spend_ledger as L
    os.makedirs(os.path.join(run, "music"), exist_ok=True)
    master = os.path.join(run, "music", "picked-song.mp3")
    with open(master, "wb") as fh:
        fh.write(b"the picked master")
    os.makedirs(os.path.join(run, "song-choices"), exist_ok=True)
    with open(master, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    json.dump({"pick": 1, "label": "warm-live-band", "sha256": digest},
              open(os.path.join(run, "song-choices", "pick.json"), "w"))
    if lock_model:
        ML.lock_run_model(os.path.join(run, "control", "state.sqlite3"), "run1", VIDEO_MODEL)
    L.init_run(os.path.join(run, "spend.sqlite3"), "run1", 10_000_000)
    doc = FR.build(run)
    FR.record_go(run, {"schema": FR.GO_SCHEMA, "decision": "GO",
                       "operator": "Test Operator",
                       "at_utc": "2026-10-22T00:00:00Z",
                       "recap_digest": doc["recap_digest"]})


class World:
    """Mocked delivery sink + mocked video provider sharing one event log."""
    def __init__(self):
        self.events = []

    def send(self, message, images):
        self.events.append(("message", message))
        for n, img, *role in images:
            self.events.append(("image", n, img, *role))

    def video_submit(self, run):
        gate = json.load(open(os.path.join(run, "storyboard", "gate.json")))
        db = os.path.join(tempfile.mkdtemp(), "state.db")
        ML.lock_run_model(db, "r1", VIDEO_MODEL)

        def runner(*a, **k):
            self.events.append(("video_submit",))
            raise RuntimeError("stop after first submit")   # provider mocked: no spend
        import hashlib
        prompt = "p" * 200
        req = {"model": VIDEO_MODEL, "request_kind": "video", "input": {"prompt": prompt},
               "card_receipt": {"answers": {"video_style": "Lifelike 3D", "audio_style": "Soul Ballad",
                                            "length": 60, "video_model": "Hailuo 02 Standard 768P"},
                                "who": "t", "at": "2026-10-09T09:00:00Z"},
               "prompt_receipt": {"prompt_sha256":
                                  hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                                  "check": {"verdict": "PASS", "reasons": []}},
               "storyboard": {"shots": gate["shots"], "review": {"outcome": "pass"}}}
        led = os.path.join(tempfile.mkdtemp(), "l.db")
        import spend_ledger as L
        L.init_run(led, "r1", 10_000_000)
        return KD.dispatch(model=VIDEO_MODEL, request=req, save_dir=tempfile.mkdtemp(),
                           ledger_db=led, run_id="r1", prompt=prompt,
                           logical_key="k", attempt_id="a", estimated_cost=100,
                           runner=runner, state_store=db)

    def kinds(self):
        return [e[0] for e in self.events]


def nxt(run):
    class A:
        run_dir = run
    return FACTORY.cmd_next(A)


def test_yes_sends_card_and_three_anchor_pairs_before_any_video():
    run, w = make_run("yes", governed=True), World()
    env = nxt(run)
    check("next refuses the video command before approval",
          env["outcome"] == "waiting" and env["reason_code"] == "storyboard-approval-required", env)
    r = AR.run(run, w.send)
    assert w.kinds() == ["message"] + ["image"] * 6
    assert [(e[1], e[3]) for e in w.events[1:]] == [(i, role) for i in (1, 2, 3)
                                                   for role in ("start", "end")]
    assert "end = shot" not in w.events[0][1], "Agnes clip mapping is not H3 routing"
    check("message carries every card", all(("line %d" % i) in w.events[0][1] for i in (1, 2, 3)))
    check("run recorded as waiting", r["action"] == "waiting" and not AR.gate_open(run)
          and json.load(open(os.path.join(run, "storyboard", "approval.json")))["state"] == "pending")
    with SS.Store(os.path.join(run, "control", "state.sqlite3")) as st:
        check("state store says WAITING_APPROVAL", st.get("run1", "video-generation")["state"] == "WAITING_APPROVAL")
    # resume: no reply, nothing re-sent
    n = len(w.events)
    AR.run(run, w.send)
    AR.run(run, w.send)
    check("resume does not duplicate", len(w.events) == n, w.events[n:])
    check("still blocked while pending", nxt(run)["outcome"] == "waiting")
    # edit one shot; each call makes ONE picture, the way the shipped
    # _redo_still does (start, then end) -- never one file for both roles.
    made = [0]
    def make_still(sid, card):
        made[0] += 1
        p = os.path.join(run, "storyboard", "%s.v2-%d.png" % (sid, made[0]))
        open(p, "wb").write(b"png2-%d" % made[0])
        return p
    n = len(w.events)
    r = AR.run(run, w.send, reply="shot 2: change standing at the sink", make_still=make_still)
    sent = w.events[n:]
    assert [e[0] for e in sent] == ["message", "image", "image"]
    assert [e[1] for e in sent[1:]] == [2, 2] and "standing at the sink" in sent[0][1]
    assert "Shot 1 " not in sent[0][1]
    check("still pending after edit", not AR.gate_open(run))
    # GO
    r = AR.run(run, w.send, reply="GO")
    check("GO approves", r["action"] == "approved" and AR.gate_open(run))
    nv = nxt(run)
    check("next now hands out the video command", nv["outcome"] == "ok" and nv["data"]["stage"] == "video-generation", nv)
    before = w.kinds().count("video_submit")
    w.video_submit(run)
    check("video submit happens only after the message + images",
          w.kinds().index("video_submit") > max(i for i, k in enumerate(w.kinds()) if k in ("message", "image")))
    check("exactly one submit attempt", w.kinds().count("video_submit") == before + 1)
    n = len(w.events)
    AR.run(run, w.send, reply="GO")
    check("second GO sends nothing", len(w.events) == n)


def test_agnes_run_keeps_its_end_pictures_for_generic_editorial_routes():
    run, world = make_run("yes"), World()
    card = os.path.join(run, "control", "card-receipt.json")
    with open(card, "w") as fh:
        json.dump({"storyboard_approval": "yes", "agnes": {"answer": "yes"}}, fh)
    board = os.path.join(run, "storyboard", "shot-list.json")
    with open(board) as fh:
        shots = json.load(fh)
    shots["shots"][0]["route"] = "long_take"
    with open(board, "w") as fh:
        json.dump(shots, fh)
    event = AR.run(run, world.send)
    assert event["action"] == "waiting" and event["images"] == 6
    assert "Clips sent to the video model" in world.events[0][1]


def test_unapproved_video_is_blocked():
    run, w = make_run("yes"), World()
    AR.run(run, w.send)                        # pending, shots in gate.json do not exist yet
    check("no gate.json while pending", not os.path.exists(os.path.join(run, "storyboard", "gate.json")))


def test_no_auto_approves_silently():
    run, w = make_run("no"), World()
    r = AR.run(run, w.send)
    check("No: approved, nothing sent", r["action"] == "approved" and w.events == [] and AR.gate_open(run), (r, w.events))
    w.video_submit(run)
    check("No: video submit proceeds", w.kinds() == ["video_submit"])
    os.remove(json.load(open(os.path.join(run, "storyboard", "stills.json")))["s1"])
    run2 = make_run("no")
    os.remove(os.path.join(run2, "storyboard", "s1.png"))
    try:
        AR.run(run2, w.send)
        check("No: missing still still blocks", False)
    except Exception as e:
        check("No: missing still still blocks", getattr(e, "code", "") == "STORYBOARD_STILL_MISSING" and not AR.gate_open(run2), e)


def card_then_run(storyboard_reply):
    """Real intake card, answered end to end, then the runner on the same run dir."""
    from choice_card.intake_card import intake_card as IC
    run, w = make_run(None), World()
    #: S75-006 moved STORYBOARD APPROVAL onto CHECKPOINTS, so this walks the frozen
    #: pre-S75-006 card -- the one that still asks it by name.
    ids = [q["id"] for q in IC.LEGACY_QUESTIONS]
    replies = IC.example_replies(IC.LEGACY_QUESTIONS)   # the story brief is typed, the choices picked
    replies[ids.index("storyboard")] = storyboard_reply
    replies += ["yes"]
    st = IC.conversation(replies, IC.LEGACY_QUESTIONS, run_dir=run, target="555")
    check("card done (%s)" % storyboard_reply, st["done"])
    return run, w, AR.run(run, w.send)


def test_card_answer_reaches_runner():
    run, w, r = card_then_run("2")
    rec = json.load(open(os.path.join(run, "control", "card-receipt.json")))
    check("card No -> receipt false + target", rec == {"storyboard_approval": False, "target": "555"}, rec)
    check("card No -> runner sends nothing, gate open", w.events == [] and AR.gate_open(run), (r, w.events))
    run, w, r = card_then_run("1")
    rec = json.load(open(os.path.join(run, "control", "card-receipt.json")))
    check("card Yes -> receipt true", rec["storyboard_approval"] is True, rec)
    assert w.kinds() == ["message"] + ["image"] * 6 and not AR.gate_open(run)
    run = make_run(None)
    AR.run(run, w.send)
    check("no receipt (old run) = Yes", not AR.gate_open(run))


def test_default_sender_uses_openclaw_message_send():
    """The stills ride in ONE ask through approval_send (U2: images inline in
    the same chat message, on the run's own channel)."""
    import approval_test_support as ATS

    class _MP:
        def __init__(self):
            self.saved = []

        def setattr(self, obj, name, val):
            self.saved.append((obj, name, getattr(obj, name)))
            setattr(obj, name, val)
    mp = _MP()
    run = make_run("yes")
    ATS.set_origin(run, "telegram", "123")
    sent = ATS.capture(mp)
    try:
        AR.run(run, AR.openclaw_sender("123"))
    finally:
        for obj, name, old in reversed(mp.saved):
            setattr(obj, name, old)
    assert len(sent) == 1 and [os.path.basename(m) for m in ATS.media(sent[0])] == [
        name for i in (1, 2, 3) for name in ("s%d.png" % i, "s%d-end.png" % i)]
    check("no file path in the text", os.path.join(run, "storyboard") not in ATS.text(sent[0]),
          ATS.text(sent[0]))


if __name__ == "__main__":
    test_default_sender_uses_openclaw_message_send()
    test_yes_sends_card_and_three_anchor_pairs_before_any_video()
    test_agnes_run_keeps_its_end_pictures_for_generic_editorial_routes()
    test_unapproved_video_is_blocked()
    test_no_auto_approves_silently()
    test_card_answer_reaches_runner()
    print("FAIL (%d): %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)
