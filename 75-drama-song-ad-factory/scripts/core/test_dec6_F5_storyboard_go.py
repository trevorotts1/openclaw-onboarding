#!/usr/bin/env python3
"""DEC6 F5 -- the storyboard GO is the go for the video.

The report's second defect (2.3 B): saying GO to the pictures only approved the
pictures; the paid video then waited on a SECOND recap ask and a SECOND go the
client had already given. This file is the unit's proof, three run-folder
fixtures plus the message it carries:

  (a) the storyboard GO opens the video with ONE client answer: the GO to the
      pictures records the production go against the recap digest, and the
      recap hold opens once the cost is inside the limit on the card;
  (b) "Nothing, just make it" (storyboard approval off) opens the video with
      ZERO answers, and the client hears ONE line, not a stop;
  (c) over the limit still stops with BUDGET_EXCEEDED, and no limit at all
      stops the same way;
  (d) the storyboard ask carries the cost line and the picked song;
  (e) spend that moves and still fits the limit is not staleness; spend that
      moves past the limit is.

Zero paid calls, zero network. Every run folder is a throwaway under
HOME/mktemp. Run: python3 -m pytest -q scripts/core/test_dec6_F5_storyboard_go.py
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
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import final_recap as FR                                            # noqa: E402
import spend_ledger as L                                            # noqa: E402
import state_store as SS                                            # noqa: E402
import kie_dispatch.model_lock as ML                                # noqa: E402
from storyboard_director import approval_runner as AR               # noqa: E402

VIDEO_MODEL = "minimax-h3/image-to-video"
CLIENT = "fixture-client-chat"


def _run(tmp, *, limit="$25.00", video_usd=None, spend_cents=0, pick=2):
    """One throwaway run folder with everything the recap measures: a shot
    list, a picked song whose file matches its digest, a locked model and a
    spend ledger. ``limit`` None leaves the card without a spending limit."""
    run = os.path.join(tmp, "run-fixture")
    for d in ("storyboard", "control", "music", "song-choices"):
        os.makedirs(os.path.join(run, d), exist_ok=True)
    shots = [{"shot_id": "s1", "song_start": 0.0, "song_end": 8.0},
             {"shot_id": "s2", "song_start": 8.0, "song_end": 16.0}]
    with open(os.path.join(run, "storyboard", "shot-list.json"), "w") as fh:
        json.dump({"shots": shots}, fh)
    song = os.path.join(run, "music", "picked-song.mp3")
    with open(song, "wb") as fh:
        fh.write(b"fixture master take %d" % pick)
    with open(song, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    with open(os.path.join(run, "song-choices", "pick.json"), "w") as fh:
        json.dump({"pick": pick, "label": "warm-live-band", "sha256": digest}, fh)
    with SS.Store(os.path.join(run, "control", "state.sqlite3")) as st:
        st.init_run("run-fixture", ["music", "storyboard", "image-keyframes",
                                   "video-generation"])
    ML.lock_run_model(os.path.join(run, "control", "state.sqlite3"),
                      "run-fixture", VIDEO_MODEL)
    L.init_run(os.path.join(run, "spend.sqlite3"), "run-fixture", 10_000_000)
    if spend_cents:
        L.plan(os.path.join(run, "spend.sqlite3"), "run-fixture",
               "k-video", "a1", FR._canonical({"k": 1}),
               estimated_cost=int(spend_cents), stage="video-generation")
    rows = [{"id": "purpose", "n": 1, "text": "ad"},
            {"id": "length", "n": 3, "text": "16 seconds", "value": "16"}]
    if limit is not None:
        rows.append({"id": "spend", "n": 1, "text": "up to " + limit,
                     "value": limit.lstrip("$")})
    with open(os.path.join(run, "card-answers.json"), "w") as fh:
        json.dump({"schema_version": 2, "answers": rows}, fh)
    import choice_card.intake_card.delivery_outbox as DO
    DO.save_origin(run, DO.origin_record(channel="telegram",
                                         conversation_id=CLIENT))
    # The projection the recap's own helper reads; the test drives it directly
    # so no live price table is consulted and nothing is invented.
    FR._projection = lambda rd, _c=video_usd: (int(round(_c * 100)) if _c is not None
                                              else None)
    return run


def _card(run, *, storyboard=True):
    with open(os.path.join(run, "control", "card-receipt.json"), "w") as fh:
        json.dump({"storyboard_approval": storyboard, "target": CLIENT,
                   "agnes": {"answer": "no"}}, fh)


def _consent(run, who=CLIENT):
    return FR.record_storyboard_go(run, who, "go")


# (a) ONE client answer = the video opens ----------------------------------

def test_a_storyboard_go_opens_the_video_with_one_client_answer(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5a-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50)
    _card(run, storyboard=True)
    doc = FR.build(run)                       # the recap exists; no go yet
    assert FR.hold(run)["reason_code"] == FR.GO_MISSING
    assert _consent(run) is not None          # the client's GO to the pictures
    got, stop, notice = FR.auto_go(run)
    assert stop is None and got is not None and notice
    assert got["recap_digest"] == doc["recap_digest"]
    assert FR.hold(run) is None, FR.hold(run)
    refusal, line = FR.hold_auto(run)
    assert refusal is None, refusal              # the video opens on that ONE answer


def test_a_recorded_go_names_the_client_not_an_invented_operator(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5a2-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50)
    _card(run)
    FR.build(run)
    _consent(run, who="fixture-client-chat")
    FR.auto_go(run)
    go = FR.read_go(run)
    assert go["operator"] == "fixture-client-chat" and go["decision"] == "GO"
    assert go.get("client_words") == "go"


def test_a_go_to_the_pictures_never_records_without_a_client(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5a3-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50)
    _card(run)
    FR.build(run)
    assert FR.record_storyboard_go(run, "", "go") is None    # nobody to attribute
    assert FR.read_storyboard_go(run) is None
    assert FR.auto_go(run)[0] is None


# (b) ZERO answers inside the limit ----------------------------------------

def test_b_storyboard_off_opens_the_video_with_zero_answers(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5b-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50)
    _card(run, storyboard=False)              # "Nothing, just make it"
    FR.build(run)
    assert FR.read_storyboard_go(run) is None, "no answer was ever given"
    refusal, notice = FR.hold_auto(run, storyboard_off=True)
    assert refusal is None, refusal
    assert notice and "Making your video now" in notice
    assert FR.hold(run) is None
    assert FR.read_go(run)["operator"] == CLIENT   # the run's own chat origin


def test_b_notice_carries_the_song_and_the_cost(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5b2-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50, pick=2)
    _card(run, storyboard=False)
    FR.build(run)
    _refusal, notice = FR.hold_auto(run, storyboard_off=True)
    assert "version 2" in notice and "$9.50" in notice, notice


def test_b_off_with_no_limit_does_not_open(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5b3-"))
    run = _run(tmp, limit=None, video_usd=9.50)
    _card(run, storyboard=False)
    FR.build(run)
    refusal, notice = FR.hold_auto(run, storyboard_off=True)
    assert refusal and refusal["reason_code"] == FR.BUDGET_EXCEEDED
    assert notice is None and FR.read_go(run) is None


# (c) over the limit still stops ------------------------------------------

def test_c_over_the_limit_stops_with_budget_exceeded(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5c-"))
    run = _run(tmp, limit="$10.00", video_usd=41.00)
    _card(run, storyboard=False)
    FR.build(run)
    refusal, notice = FR.hold_auto(run, storyboard_off=True)
    assert refusal["reason_code"] == "BUDGET_EXCEEDED", refusal
    assert notice is None and FR.read_go(run) is None


def test_c_a_go_to_the_pictures_over_the_limit_still_stops(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5c2-"))
    run = _run(tmp, limit="$10.00", video_usd=41.00)
    _card(run)
    FR.build(run)
    _consent(run)
    refusal, notice = FR.hold_auto(run)
    assert refusal["reason_code"] == "BUDGET_EXCEEDED" and notice is None
    assert FR.hold(run)["reason_code"] == FR.GO_MISSING


def test_c_the_stop_explains_itself_to_the_client(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5c3-"))
    run = _run(tmp, limit="$10.00", video_usd=41.00)
    _card(run, storyboard=False)
    FR.build(run)
    refusal, _n = FR.hold_auto(run, storyboard_off=True)
    assert refusal["next_action"] and "raise the limit" in refusal["next_action"].lower()


# (d) the ask carries the cost and the picked song ------------------------

def test_d_the_storyboard_ask_carries_the_cost_line_and_the_song(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5d-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50, pick=3)
    line = FR.ask_line(run)
    assert "version 3" in line and "$9.50" in line, line
    assert AR._cost_and_song(run) == line


def test_d_the_runner_puts_the_line_in_the_message_it_sends(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5d2-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50, pick=3)
    sent = []
    open(os.path.join(run, "storyboard", "s1.png"), "wb").write(b"png")
    AR._present(run, [{"shot_id": "s1", "song_start": 0.0, "song_end": 8.0,
                       "lip_sync": True}],
                {"s1": {"lyric_text": "line one", "viewer_understanding": "stuck",
                        "character_action": "sitting", "visible_emotion": "stuck"}},
                {"s1": os.path.join(run, "storyboard", "s1.png")},
                lambda msg, imgs: sent.append(msg))
    assert sent and "version 3" in sent[-1] and "$9.50" in sent[-1], sent
    assert sent[-1].index("$9.50") < sent[-1].index("Say GO"), "cost comes before the ask"


def test_d_no_price_no_line_never_a_made_up_number(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5d3-"))
    run = _run(tmp, limit=None, video_usd=None)
    line = FR.ask_line(run)
    assert line and "$" not in line, line      # the song is known; the cost is not
    assert FR._projection(run) is None


# (e) staleness ignores spend inside the limit ----------------------------

def test_e_spend_inside_the_limit_is_not_staleness(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5e-"))
    run = _run(tmp, limit="$25.00", video_usd=9.50)
    _card(run)
    doc = FR.build(run)
    _consent(run)
    FR.auto_go(run)
    FR.record_go(run, {"schema": FR.GO_SCHEMA, "decision": "GO", "operator": CLIENT,
                       "at_utc": "2026-12-06T00:00:00Z",
                       "recap_digest": doc["recap_digest"]})
    now = json.loads(json.dumps(doc["measured"]))
    now["spend"]["estimated_cost"] = now["spend"]["estimated_cost"] + 500
    assert FR._moved(doc["measured"], now, run) == [], "still inside the limit"


def test_e_spend_over_the_limit_is_staleness(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5e2-"))
    run = _run(tmp, limit="$0.05", video_usd=9.50)
    doc = FR.build(run)
    now = json.loads(json.dumps(doc["measured"]))
    # a real measure() moves the estimate AND the projection it feeds
    now["spend"]["estimated_cost"] = now["spend"]["estimated_cost"] + 500
    now["spend"]["cost_projection"] = now["spend"]["cost_projection"] + 500
    assert FR._moved(doc["measured"], now, run) == ["spend"]


def test_e_any_spend_movement_without_a_limit_is_staleness(tmp_path=None):
    tmp = str(tmp_path or tempfile.mkdtemp(prefix="f5e3-"))
    run = _run(tmp, limit=None, video_usd=9.50)
    doc = FR.build(run)
    now = json.loads(json.dumps(doc["measured"]))
    now["spend"]["actual_cost"] = now["spend"]["actual_cost"] + 1
    assert FR._moved(doc["measured"], now, run) == ["spend"]


# plain-script runner: the same assertions, no pytest needed ---------------

def _main():
    fails = []
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        try:
            fn()
            print("ok: %s" % name)
        except Exception as exc:                      # noqa: BLE001 - every failure is reported
            print("FAIL: %s (%s: %s)" % (name, type(exc).__name__, exc))
            fails.append(name)
    if fails:
        raise SystemExit("%d failed: %s" % (len(fails), ", ".join(fails)))
    print("ALL PASS")


if __name__ == "__main__":
    _main()
