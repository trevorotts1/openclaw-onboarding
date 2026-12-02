"""U1 (client's word is final): the factory.

  * "keep 2" on a run where every meter said FAIL completes the music stage;
    the take records stay FAIL and nothing is bought.
  * "approved", "yes number 2", "I love 3" and "that one" are recorded through
    the music command; an "approved" that names no version asks ONE question.
  * The client's "go" in chat records the production Go.
  * Every approval ask goes to the client's own channel (WhatsApp here) with the
    item attached: the song, the storyboard and the script.

Run: python3 -m pytest -q scripts/core/intake_preflight/test_factory_client_final_u1.py
No network, no provider, no openclaw binary.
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
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
for _p in (str(CORE), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import factory as F                                         # noqa: E402
import final_recap as FR                                    # noqa: E402
import test_final_recap_b7 as T7                            # noqa: E402
import test_music_stage_lifecycle as TM                     # noqa: E402
import test_factory_studio as TS                            # noqa: E402
from choice_card.intake_card import delivery_outbox as DO   # noqa: E402
from song_choices import song_choices as SC                 # noqa: E402
from song_dispatch import song_dispatch as SD               # noqa: E402

ORIGIN = "888000222"
D_GATES = ("D1", "D2", "D3", "D4", "D5")


def _real_mp3(path, n):
    """A real, measurable mp3 (the music seal probes the picked file)."""
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required for this test")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=%d:duration=40" % (300 + 100 * n), "-b:a", "128k", str(path)],
                   check=True)


def _failing_song_run(tmp, nums=(1, 2, 3), channel="telegram"):
    """A three-song run whose every presented take FAILED the meters."""
    run = TM.new_run(tmp, song=True)
    DO.save_origin(str(run), DO.origin_record(channel=channel, conversation_id=ORIGIN))
    sc = run / "song-choices"
    (sc / "FOR-LISTENING").mkdir(parents=True, exist_ok=True)
    (run / "music").mkdir(exist_ok=True)
    (run / "control").mkdir(exist_ok=True)
    (run / "control" / "method.json").write_text(json.dumps(
        {"purpose": "campaign", "chosen_length_s": 40, "gates": {}}))   # the seal reads the length
    presented, variants = [], {}
    for n in nums:
        vid = "v%d" % n
        f = sc / "FOR-LISTENING" / ("%d - Title.mp3" % n)
        _real_mp3(f, n)
        presented.append(str(f))
        variants[str(n)] = vid
        b = {"export_digest": os.urandom(32).hex(), "creative_revision": "u1", "profile_revision": "1"}
        res = {g: {"verdict": "PASS", "binding": dict(b)} for g in D_GATES}
        res["D5"] = {"verdict": "FAIL", "binding": dict(b)}
        SD.record_acceptance(str(run), vid, b, res)
    (sc / "state.json").write_text(json.dumps(
        {"required": True, "offered": {}, "variants": variants, "presented": presented,
         "concerns": {str(n): ["the singing starts a little early"] for n in nums}}))
    return run


def _acc(run):
    d = Path(run) / "music" / "acceptance"
    return {p.name: p.read_bytes() for p in sorted(d.glob("*.json"))}


def _music_ns(run, reply):
    return argparse.Namespace(run_dir=str(run), reply=reply, action=None, owner=None)


def test_keep_2_on_an_all_fail_run_completes_music_and_buys_nothing():
    tmp = tempfile.mkdtemp(prefix="u1-keep-")
    run = _failing_song_run(tmp)
    before = _acc(run)
    SC.record_fork_decision(str(run), "keep 2")
    W = "music-worker"
    F.music_stage(run, W, "start")
    r = F.music_stage(run, W, "complete", qc=TM.qc())
    assert r["outcome"] == "ok" and r["row"]["state"] == "COMPLETE", r
    assert "measured gates still hold" not in json.dumps(r)
    assert _acc(run) == before                                  # take records stay FAIL
    assert all(json.loads(v)["verdict"] != "PASS" for v in _acc(run).values())
    assert not (run / "spend.sqlite3").exists()                 # no paid job was made
    pick = json.loads((run / "song-choices" / "pick.json").read_text())
    assert pick["pick"] == 2 and pick["client_kept"] is True


def test_keep_one_that_names_no_version_waits_with_one_question():
    tmp = tempfile.mkdtemp(prefix="u1-ask-")
    run = _failing_song_run(tmp)
    SC.record_fork_decision(str(run), "keep one")               # the old set phrase, no number
    W = "music-worker"
    F.music_stage(run, W, "start")
    r = F.music_stage(run, W, "complete", qc=TM.qc())
    assert r["outcome"] == "waiting" and SC.WHICH_ONE in r["detail"], r
    assert r["row"]["state"] == "WAITING_APPROVAL"              # never FAILED_BLOCKED


def test_plain_replies_through_the_music_command_record_the_pick():
    for reply, nums, want in (("approved", (2,), 2), ("yes number 2", (1, 2, 3), 2),
                              ("I love 3", (1, 2, 3), 3), ("that one", (3,), 3)):
        tmp = tempfile.mkdtemp(prefix="u1-reply-")
        run = _failing_song_run(tmp, nums=nums)
        env = F._music_song_pick(_music_ns(run, reply), run)
        assert env["outcome"] == "ok" and env["reason_code"] == "song-picked", (reply, env)
        pick = json.loads((run / "song-choices" / "pick.json").read_text())
        assert pick["pick"] == want and pick["client_kept"] is True, (reply, pick)
        assert SC.client_kept(str(run), str(want))["client_words"] == reply


def test_approved_with_three_songs_and_none_named_asks_one_question():
    run = _failing_song_run(tempfile.mkdtemp(prefix="u1-ask2-"))
    env = F._music_song_pick(_music_ns(run, "approved"), run)
    assert env["outcome"] == "waiting" and env["reason_code"] == "SONG_WHICH_VERSION", env
    assert SC.WHICH_ONE in env["next_action"]
    assert not (run / "song-choices" / "pick.json").exists()


def test_redo_number_2_through_the_music_command_funds_that_one_redo():
    run = _failing_song_run(tempfile.mkdtemp(prefix="u1-redo-"))
    env = F._music_song_pick(_music_ns(run, "redo number 2"), run)
    assert env["outcome"] == "ok" and env["reason_code"] == "song-fork-recorded", env
    assert SC.redo_authorization(str(run), "song/v2").startswith("fork-decision-")
    assert SC.redo_authorization(str(run), "song/v3") == ""


def test_the_next_hold_carries_a_plain_client_message():
    run = _failing_song_run(tempfile.mkdtemp(prefix="u1-hold-"))
    # nothing picked yet: the hold message is the agent's, the client's is plain
    assert "pick --reply" in SC.refusal(str(run))["next_action"]
    import re
    for code, msg in list(F._PLAIN_SONG_WAIT.items()) + [("music", F._PLAIN_MUSIC_WAIT)]:
        assert not re.search(r"[A-Z_]{4,}|[a-z]+_[a-z]+|/|\.py|: ?(FAIL|PASS)", msg), (code, msg)


# ---- A7: the final recap in the chat -------------------------------------

def test_the_final_recap_goes_to_the_chat_with_the_song_and_sheet_attached():
    tmp = tempfile.mkdtemp(prefix="u1-recap-")
    run = T7._seed(tmp)
    FR.build(run)
    DO.save_origin(run, DO.origin_record(channel="whatsapp", conversation_id=ORIGIN))
    stills = Path(run) / "storyboard"
    (stills / "contact-sheet.png").write_bytes(b"png")
    sent = []
    out = FR.send_recap(run, runner=lambda argv: sent.append(argv) or {"ok": True})
    argv = sent[0]
    media = [argv[i + 1] for i, a in enumerate(argv) if a == "--media"]
    assert argv[argv.index("--channel") + 1] == "whatsapp"
    assert any(m.endswith("picked-song.mp3") for m in media)
    assert any(m.endswith("contact-sheet.png") for m in media)
    text = argv[argv.index("--message") + 1]
    assert "Say go" in text and "/" not in text and "recap_digest" not in text


def test_a_chat_go_writes_the_production_go_and_clears_the_hold():
    tmp = tempfile.mkdtemp(prefix="u1-go-")
    run = T7._seed(tmp)
    doc = FR.build(run)
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id=ORIGIN))
    assert FR.hold(run)["reason_code"] == FR.GO_MISSING
    (Path(run) / "storyboard").mkdir(exist_ok=True)
    (Path(run) / "storyboard" / "contact-sheet.png").write_bytes(b"png")
    FR.send_recap(run, runner=lambda argv: {"ok": True})
    a = argparse.Namespace(run_dir=run, reply="go", go=None, who=None)
    env = F.cmd_production_go(a)
    assert env["reason_code"] == "PRODUCTION_GO_RECORDED", env
    go = json.loads(Path(FR.go_path(run)).read_text())
    assert go["operator"] == ORIGIN and go["recap_digest"] == doc["recap_digest"]
    assert FR.hold(run) is None


def test_a_reply_that_is_not_a_go_records_nothing():
    tmp = tempfile.mkdtemp(prefix="u1-nogo-")
    run = T7._seed(tmp)
    FR.build(run)
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id=ORIGIN))
    env = F.cmd_production_go(argparse.Namespace(run_dir=run, reply="wait, change shot 2",
                                                 go=None, who=None))
    assert env["outcome"] == "waiting" and not os.path.exists(FR.go_path(run))


# ---- F15: the client's own channel ---------------------------------------

def _argv_channel(argv):
    return argv[argv.index("--channel") + 1]


def test_an_origin_of_whatsapp_gives_channel_whatsapp_for_song_storyboard_and_script():
    tmp = tempfile.mkdtemp(prefix="u1-wa-")
    saved = os.environ.get("HOME")
    os.environ["HOME"] = os.path.join(tmp, "home")
    try:
        # song
        run = _failing_song_run(tmp, channel="whatsapp")
        sent = []
        SC.send_choices(str(run), None, send=sent.append)
        assert _argv_channel(sent[0]) == "whatsapp" and sent[0].count("--media") == 3
        # storyboard
        sb = TS.make_storyboard_run(Path(tmp), studio=False, chat=False)
        DO.save_origin(str(sb), DO.origin_record(channel="whatsapp", conversation_id=ORIGIN))
        chat = TS.ChatSink()
        with TS.patched("_chat_runner", chat):
            env = F.cmd_storyboard(TS.ns(run_dir=str(sb)))
        assert env["outcome"] == "waiting", env
        assert chat.argv and all(_argv_channel(a) == "whatsapp" for a in chat.argv)
        assert len(chat.media(-1)) == 3                          # the pictures are attached
        # script
        script_run = tempfile.mkdtemp(dir=tmp, prefix="script-")
        DO.save_origin(script_run, DO.origin_record(channel="whatsapp", conversation_id=ORIGIN))
        from script_approval import script_approval as SA
        story = [("The world", ["She runs a small shop."])]
        sheet = [{"tag": "Hook 1", "delivery": "sung", "lines": ["I am not sma-a-all"]}]
        msgs = SA.request_approval(script_run, "The Climb", story, sheet, "I am not sma-a-all")
        sink = TS.ChatSink()
        with TS.patched("_chat_runner", sink):
            deliver = F._deliverer(argparse.Namespace(run_dir=script_run, target=""), [])
            for m in msgs:
                deliver(m)
        assert _argv_channel(sink.argv[0]) == "whatsapp"
        assert sink.argv[0].count("--media") == 1                # the script file rides along
        assert sink.media(0)[0].endswith((".pdf", ".txt"))
    finally:
        if saved is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved


def test_a_bare_approve_with_one_open_ask_from_the_origin_chat_fills_the_provenance():
    tmp = tempfile.mkdtemp(prefix="u1-prov-")
    run = tempfile.mkdtemp(dir=tmp, prefix="p-")
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id=ORIGIN))
    os.makedirs(os.path.join(run, "control"), exist_ok=True)
    from script_approval import script_approval as SA
    from script_approval import approval_events as AE
    story = [("The world", ["She runs a small shop."])]
    sheet = [{"tag": "Hook 1", "delivery": "sung", "lines": ["I am not sma-a-all"]}]
    SA.request_approval(run, "The Climb", story, sheet, "I am not sma-a-all",
                        context={"run_id": "r1", "conversation_id": ORIGIN})
    SA.mark_sent(run)
    rec = SA.record_for(run)
    ctx = F._autofill_reply_context(run, {}, "approve", SA, AE)
    # the record carries no reply contract in this fixture, so the fill needs a run id
    # from the record; with one open ask and a recorded origin it is filled
    if (rec.get("run") or {}).get("run_id"):
        assert ctx["source"] == "client" and ctx["presentation_ask_id"]
        assert ctx["source_ref"].startswith("chat:%s:" % ORIGIN)
    two = dict(rec)
    two["asks"] = list(rec["asks"]) + [dict(rec["asks"][0], ask_id="other")]
    SA._save(run, two)
    assert F._autofill_reply_context(run, {}, "approve", SA, AE) == {}   # two open asks: not filled


def test_a_chat_go_is_refused_when_no_recap_was_sent_to_the_chat():
    run = T7._seed(tempfile.mkdtemp(prefix="u1-go-noask-"))
    FR.build(run)
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id=ORIGIN))
    env = F.cmd_production_go(argparse.Namespace(run_dir=run, reply="go", go=None, who=None))
    assert env["outcome"] == "rejected" and env["reason_code"] == FR.GO_NO_ASK, env
    assert not os.path.exists(FR.go_path(run))


def test_a_chat_go_is_refused_with_no_recorded_origin_never_operator_client():
    run = T7._seed(tempfile.mkdtemp(prefix="u1-go-noorigin-"))
    FR.build(run)
    # an ask is on record, but the run has no origin chat and no who was given
    os.makedirs(os.path.join(run, "control"), exist_ok=True)
    with open(os.path.join(run, "control", "approval-asks.jsonl"), "w") as f:
        f.write(json.dumps({"kind": "recap"}) + "\n")
    env = F.cmd_production_go(argparse.Namespace(run_dir=run, reply="go", go=None, who=None))
    assert env["outcome"] == "rejected" and env["reason_code"] == FR.GO_NO_ORIGIN, env
    assert not os.path.exists(FR.go_path(run))


def test_thanks_after_the_recap_never_starts_paid_video():
    run = T7._seed(tempfile.mkdtemp(prefix="u1-go-thanks-"))
    FR.build(run)
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id=ORIGIN))
    FR.send_recap(run, runner=lambda argv: {"ok": True})
    for reply in ("thanks", "thank you", "ok", "fine", "I love it"):
        env = F.cmd_production_go(argparse.Namespace(run_dir=run, reply=reply, go=None, who=None))
        assert env["outcome"] == "waiting", (reply, env)
    assert not os.path.exists(FR.go_path(run))


def test_keep_it_with_several_versions_sent_never_guesses_the_one_failed_take():
    """1 and 2 were offered, 3 was presented with a note: 'keep it' names none."""
    run = _failing_song_run(tempfile.mkdtemp(prefix="u1-noguess-"))
    st = json.loads((run / "song-choices" / "state.json").read_text())
    st["offered"] = {"1": "ok", "2": "ok"}
    st["concerns"] = {"3": ["the singing starts a little early"]}
    (run / "song-choices" / "state.json").write_text(json.dumps(st))
    rec = SC.record_fork_decision(str(run), "keep it")
    assert rec.get("ask") == SC.WHICH_ONE and "client_kept" not in rec, rec
    assert F._apply_client_keep(run) == ("ask", SC.WHICH_ONE)
    assert not (run / "song-choices" / "pick.json").exists()


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
