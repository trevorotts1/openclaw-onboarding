#!/usr/bin/env python3
"""FU-VIDEO-MODEL-CHOICES tests. Zero paid calls: Skill 74 is a fake runner.

Run: python3 core/choice_card/video_models/test_video_models.py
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

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, CORE)

from choice_card.intake_card import intake_card as IC  # noqa: E402
from choice_card.intake_card import ai_models as AM  # noqa: E402
from choice_card.video_models import video_models as VM  # noqa: E402
import kie_dispatch as D  # noqa: E402
import kie_dispatch.model_lock as ML  # noqa: E402
import spend_ledger as L  # noqa: E402
from catalog_calculator import card_render as CR  # noqa: E402

NAMES = ["MiniMax H3", "Veo 3.1 Lite"]

#: S75-006: the card a new run asks is OFFER (the reply carries the web address,
#: so OFFER LINK is never asked), AUDIENCE, CHARACTER, LENGTH, MUSIC STYLE,
#: VIDEO STYLE, CHECKPOINTS and BUDGET one at a time. VIDEO MODEL is a recap
#: line, opened only by replying its number. The client folder below answers
#: AGNES "no" and remembers this computer's AI setup, so neither extra screen is
#: asked. Both line numbers come off the card, never from a count.
#: DEC6 F8 (gate A2): the AI setup is never asked and rides the recap as the
#: default line right above VIDEO MODEL, so the recap number is read off the
#: card the campaign just rendered, in its own order.

def _recap_n(recap, marker):
    """A recap line's number, found by its label on the rendered card."""
    return next(int(l.split(".", 1)[0]) for l in recap.split("\n")
                if l.split(".", 1)[0].strip().isdigit() and marker in l)


def _campaign(length_reply):
    """One reply per screen the card asks, in card order (S75-006)."""
    return ["1", "My course, https://example.com/course", "Women 35-55",
            "Tasha, 40, locs", length_reply, "1", "1", "1", "$25"]


def _model_n(length_reply):
    """VIDEO MODEL's recap line number on the card of this campaign."""
    return _recap_n(IC.conversation(_campaign(length_reply), client_dir=CLIENT,
                                    purpose_flow=True)["message"], "Video model:")


def _length_n(length_reply):
    """EPISODE LENGTH's recap line number on the card of this campaign."""
    return _recap_n(IC.conversation(_campaign(length_reply), client_dir=CLIENT,
                                    purpose_flow=True)["message"], "Episode length")


def _client_dir():
    d = tempfile.mkdtemp(prefix="vm-client-")
    AM.remember_setup(d, AM.recommended())
    with open(os.path.join(d, "agnes.json"), "w", encoding="utf-8") as f:
        json.dump({"subscriber": "no"}, f)
    return d


CLIENT = _client_dir()


def _model_turn(length_reply):
    """The VIDEO MODEL question, opened from its recap line, priced for that length."""
    return IC.conversation(_campaign(length_reply) + [str(_model_n(length_reply))],
                           client_dir=CLIENT, purpose_flow=True)["message"]


def _fake74(model, units):
    """Skill 74 stand-in. Video is deliberately priced at the HIGHEST tier (the
    real `price` behaviour) so a card that leaked it would not match the question."""
    if model.startswith("google/imagen"):
        return {"state": "ok", "data": {"credits_estimate": 4.0 * units, "unit": "per-image"}}
    if model.startswith("ai-music-api"):
        return {"state": "ok", "data": {"credits_estimate": 12.0, "unit": "per-job"}}
    return {"state": "ok", "data": {"credits_estimate": 999.0 * units, "unit": "per-second"}}


def _half_up(num, den):
    return (2 * num + den) // (2 * den)


def _expect(rate, per_clip, shot_s, frames, seconds):
    """Independent restatement of the card, in whole cents: video + (7 character
    reference pictures + `frames` keyframes per shot) at 2c + song 6c, then +50%
    half-up. Trevor 2026-12-01: a model that takes an end frame (`frames` 2) is
    priced at a START and an END keyframe per shot; MiniMax H3 keeps one."""
    shots = -(-seconds // shot_s)
    mills = round(rate * 1000) * (shots if per_clip else seconds)
    total = _half_up(mills, 10) + 2 * (shots * frames + 7) + 6
    return total + _half_up(total * 50, 100)


EXPECT = {  # (rate, per_clip, shot_s) -> the models in order
    "MiniMax H3": (0.04, False, 15, 2), "Veo 3.1 Lite": (0.15, True, 8, 2)}
def _length_reply(seconds):
    question = next(q for q in IC.QUESTIONS if q["id"] == "length")
    return str(next(i for i, option in enumerate(question["options"], 1)
                    if VM.length_seconds(option[0]) == seconds))


LENGTHS = ((_length_reply(60), 60, "60 seconds"),
           (_length_reply(180), 180, "3 minutes"))


def _card_total(n, label, price_fn, **kw):
    """The final card's spending line: the number after the last '=' on Total."""
    text, ok = CR.render({"length": label, "video_model": n}, price_fn, **kw)
    assert ok, text
    return text, next(l for l in text.split("\n") if "Total:" in l).rsplit("= $", 1)[1]


def _question_price(reply, name):
    msg = _model_turn(reply)
    line = next(l for l in msg.split("\n") if l[3:].startswith(name + " - "))
    return line.split("about $")[1].split(" ")[0]


def test_options_in_order_h3_first_and_recommended():
    msg = _model_turn("1")
    opts = [l for l in msg.split("\n") if l[:2] in ("1.", "2.", "3.", "4.")]
    assert len(opts) == len(NAMES), msg
    for line, name in zip(opts, NAMES):
        assert line[3:].startswith(name + " - "), line
    assert "(RECOMMENDED)" in opts[0] and sum("(RECOMMENDED)" in l for l in opts) == 1
    assert "I recommend MiniMax H3 because" in msg
    assert "Prices are for your 60-second ad" in msg


def test_question_price_equals_final_card_total_all_models_60s_and_3min():
    for reply, secs, label in LENGTHS:
        for n, name in enumerate(NAMES, 1):
            q = _question_price(reply, name)
            _text, card = _card_total(n, label, _fake74)
            assert q == card, (name, label, q, card)
            cents = _expect(*EXPECT[name], secs)
            assert q == "%d.%02d" % (cents // 100, cents % 100), (name, label, q, cents)


def test_question_price_equals_card_with_real_skill_74_registry_prices():
    pf = CR.price_fn_default()
    if pf is None:
        return  # no Skill 74 beside this skill: nothing to compare
    for reply, _secs, label in LENGTHS:
        for n, name in enumerate(NAMES, 1):
            assert _question_price(reply, name) == _card_total(n, label, pf)[1], (name, label)


def test_recap_line_is_plain_and_priced():
    """S75-006 / U-GEN425: the recap names the model and its exact price, in plain words."""
    n = _model_n(_length_reply(180))
    msg = IC.conversation(_campaign(_length_reply(180)) + [str(n), "2"],
                          client_dir=CLIENT, purpose_flow=True)["message"]
    recap = [l for l in msg.split("\n") if l.startswith("%d. Video model: " % n)]
    assert len(recap) == 1, msg
    cents = _expect(*EXPECT["Veo 3.1 Lite"], 180)
    price = "%d.%02d" % (cents // 100, cents % 100)
    #: the WHOLE line, not a prefix of it: a price that merely starts with the
    #: right digits ("$85.715") must fail as surely as a plain line does.
    expected = "%d. Video model: Veo 3.1 Lite - about $%s" % (n, price)
    assert recap[0] == expected, recap[0]
    assert _question_price(_length_reply(180), "Veo 3.1 Lite") == price


def test_changing_length_keeps_the_model_and_moves_the_length():
    # the full card at 60 s with Veo 3.1 Lite, then change LENGTH to 3 minutes
    n, length_n = _model_n(_length_reply(60)), _length_n(_length_reply(60))
    msg = IC.conversation(_campaign(_length_reply(60))
                          + [str(n), "2", str(length_n), _length_reply(180)],
                          client_dir=CLIENT, purpose_flow=True)["message"]
    assert ("%d. Video model: Veo 3.1 Lite" % n) in msg, msg
    assert ("%d. Episode length: 3 minutes" % length_n) in msg, msg


# ---- payload tests: lock -> dispatch -> the request Skill 74 would submit ----

#: input fields and enums from the live createTask schemas (Skill 74 `schema`, 2026-10-09)
SCHEMA = {
    "minimax-h3/image-to-video": {"prompt", "first_frame_url", "last_frame_url", "duration", "resolution"},
    "veo-3-1": {"prompt", "model", "image_urls", "generation_type", "aspect_ratio", "resolution", "duration"},
}


class Fake74:
    def __init__(self):
        self.submitted = None

    def __call__(self, argv):
        sub = argv[1]
        if sub == "submit":
            with open(argv[argv.index("--request") + 1], encoding="utf-8") as f:
                self.submitted = json.load(f)
            return 0, {"state": "queued", "task_id": "t-1", "raw_family": "market"}
        if sub == "wait":
            return 0, {"state": "success", "task_id": "t-1", "credits_consumed": 10}
        if sub == "save":
            out = os.path.join(tempfile.mkdtemp(prefix="vm-save-"), "x.mp4")
            with open(out, "wb") as fh:  # F12 hold: a reported path must exist and be non-empty
                fh.write(b"vm-bytes")
            return 0, {"state": "success", "task_id": "t-1", "saved_paths": [out]}
        if sub == "health":
            return 0, {"adapter_mode": "active", "state": "success"}
        if sub == "preflight":
            return 0, {"state": "validated", "data": {"ok": True}}
        if sub == "prompt-budget":
            return 0, {"state": "success", "data": {"status": "OK", "exit_code": 0, "max": 20000}}
        raise AssertionError("unexpected Skill 74 call %r" % sub)


def _dispatch_choice(n, first_frame=None):
    """Lock choice n, build its request, dispatch through the factory. -> (envelope, submitted)."""
    m = VM.model_for(n)
    tmp = tempfile.mkdtemp(prefix="vm-")
    state, ledger = os.path.join(tmp, "state.db"), os.path.join(tmp, "spend.db")
    L.init_run(ledger, "run-vm", 10000)
    IC.conversation(_campaign(_length_reply(60)) + [str(_model_n(_length_reply(60))), str(n)], client_dir=CLIENT,
                    purpose_flow=True, state_store=state, run_id="run-vm")   # the client answers; run state is written
    shot_s = 6 if n == 1 else 8   # H3 takes any whole second; Veo only 4, 6 or 8
    start = (first_frame or "https://example.invalid/start.png") if n == 1 else first_frame
    end = "https://example.invalid/end.png" if n == 1 else None
    req = VM.request_for_run(state, "run-vm", "A woman sings at a kitchen window. " * 6,
                             shot_s, "9:16", start, end)
    req["storyboard"] = {"shots": [{"shot_id": "s1", "status": "storyboard_approved"}],
                         "review": {"outcome": "pass", "reason_code": "storyboard-accepted"}}
    req["card_receipt"] = {"answers": {"video_style": "Lifelike 3D", "audio_style": "Soul Ballad",
                                       "length": 60, "video_model": m["name"]},
                           "who": "FU-VIDEO-MODEL-CHOICES test", "at": "2026-10-09T09:00:00Z"}
    import hashlib
    req["prompt_receipt"] = {"prompt_sha256": hashlib.sha256(req["input"]["prompt"].encode("utf-8")).hexdigest(),
                             "check": {"verdict": "PASS", "reasons": []}}  # H3 only; others ignore it
    fake = Fake74()
    #: F-QM-4: point dispatch at the LIVE Skill 74 adapter so its registry lookup
    #: reads `74-kie-live-adapter/references/kie-model-registry.json`. Passing
    #: this test file (`__file__`) made the resolver seek a registry beside the
    #: test and log KIE_REGISTRY_UNREADABLE. The fake runner keeps $0 spend.
    env = D.dispatch(model=req["model"], request=req, save_dir=os.path.join(tmp, "out"),
                     ledger_db=ledger, run_id="run-vm", logical_key="k%d" % n, attempt_id="a1",
                     estimated_cost=100, prompt=req["input"]["prompt"],
                     adapter_path=D.resolve_adapter() or __file__,
                     runner=fake, state_store=state, video_job=True)
    return env, fake.submitted


def _check_fields(submitted):
    fields = SCHEMA[submitted["model"]]
    extra = set(submitted["input"]) - fields
    assert not extra, "fields the provider schema does not have: %s" % sorted(extra)


def test_payload_veo_3_1_lite():
    env, sub = _dispatch_choice(2, "https://example.invalid/f.png")
    assert env["outcome"] == "ok", env
    assert sub["model"] == "veo-3-1" and sub["input"]["model"] == "veo3_lite"
    assert sub["input"]["generation_type"] == "FIRST_AND_LAST_FRAMES_2_VIDEO"
    assert sub["input"]["image_urls"] == ["https://example.invalid/f.png"]
    assert sub["input"]["resolution"] == "720p" and sub["input"]["duration"] == 8
    _check_fields(sub)


def test_payload_minimax_h3():
    env, sub = _dispatch_choice(1)
    assert env["outcome"] == "ok", env
    assert sub["model"] == "minimax-h3/image-to-video" and sub["input"]["resolution"] == "768P"
    assert sub["input"]["first_frame_url"] == "https://example.invalid/start.png"
    assert sub["input"]["last_frame_url"] == "https://example.invalid/end.png"


def test_unsupported_durations_refused_before_any_call():
    for n, d in ((2, 5), (2, 9), (2, 3), (1, 16)):
        try:
            VM.build_request(VM.model_for(n), "p", d)
        except ValueError:
            continue
        raise AssertionError("duration %s accepted for choice %s" % (d, n))


def test_client_pick_reaches_card_row_and_dispatch_payload_for_every_model():
    want = {1: ("minimax-h3/image-to-video", "768P", "MiniMax H3 768P (RECOMMENDED)"),
            2: ("veo-3-1", "720p", "Veo 3.1 Lite 720p")}
    for n, (kie, res, row) in want.items():
        env, sub = _dispatch_choice(n)
        assert env["outcome"] == "ok" and sub["model"] == kie and sub["input"]["resolution"] == res, (n, env, sub)
        tmp = tempfile.mkdtemp(prefix="vm-")
        state = os.path.join(tmp, "state.db")
        IC.conversation(_campaign(_length_reply(60)) + [str(_model_n(_length_reply(60))), str(n)], client_dir=CLIENT,
                        purpose_flow=True, state_store=state, run_id="r")
        text, _ok = CR.render({"length": "60 seconds"}, _fake74, state_store=state, run_id="r")   # no card field: run state decides
        assert "Video model: %s" % row in " ".join(text.split()), text


def test_a_veo_lock_runs_as_lite_and_old_veo_locks_are_retired():
    import sqlite3
    tmp = tempfile.mkdtemp(prefix="vm-")
    state = os.path.join(tmp, "state.db")
    ML.lock_run_model(state, "r", "veo-3-1")
    assert VM.chosen(state, "r")["name"] == "Veo 3.1 Lite"
    for old in ("veo3", "veo3_fast"):
        try:
            ML.assert_allowed(old)
            raise AssertionError("%s is still choosable" % old)
        except ML.ModelLockError as e:
            assert e.reason == "MODEL_NOT_ON_MENU", e.reason
        assert "no longer sells Veo" in VM.retired_lock_sentence(old)
        con = sqlite3.connect(state)
        con.execute("INSERT OR REPLACE INTO video_model_lock(run_id, model, "
                    "locked_at, version) VALUES(?,?,datetime('now'),1)",
                    ("old-" + old, old))
        con.commit()
        con.close()
        try:
            VM.chosen(state, "old-" + old)
            raise AssertionError("old lock %s was swapped silently" % old)
        except VM.ModelResolutionError as e:
            assert e.reason == "MODEL_RETIRED", str(e)
            assert "no longer sells Veo" in str(e), str(e)


def test_dispatch_stamps_the_chosen_resolution_over_a_wrong_one():
    tmp = tempfile.mkdtemp(prefix="vm-")
    state = os.path.join(tmp, "state.db")
    IC.conversation(_campaign(_length_reply(60)) + [str(_model_n(_length_reply(60))), "2"], client_dir=CLIENT,
                    purpose_flow=True, state_store=state, run_id="r")
    req = {"model": "veo-3-1", "input": {"prompt": "x", "duration": 8, "resolution": "1080p"}}
    assert VM.apply_locked_choice(req, ML.read_locked_model(state, "r"))["input"]["resolution"] == "720p"


def test_a_run_locked_to_one_model_refuses_another():
    tmp = tempfile.mkdtemp(prefix="vm-")
    state = os.path.join(tmp, "state.db")
    VM.lock_choice(state, "r", 1)
    locked = ML.read_locked_model(state, "r")
    assert locked == "minimax-h3/*"
    assert not ML.matches_family("veo-3-1", locked) and ML.matches_family("minimax-h3/image-to-video", locked)


def test_a_model_missing_from_the_price_list_is_never_offered():
    """KIE's live list carries models the price list does not price (e.g.
    wan/3-0-video, kling-3.0/video): the card offers only rows of
    video_model_rates.json, and a model KIE stopped selling (Seedance) is
    never offered either."""
    live = VM.resolve_registry()
    assert live, "no live KIE registry found"
    old = os.environ.get("KIE_MODEL_REGISTRY_JSON")
    os.environ["KIE_MODEL_REGISTRY_JSON"] = live
    try:
        offered = VM.require_choices()
        priced = {m["kie_model"] for m in VM.MODELS}
        assert offered and all(r["kie_model"] in priced for r in offered)
        assert "wan/3-0-video" in VM.registry_ids()      # control: in the live list
        assert "wan/3-0-video" not in {r["kie_model"] for r in offered}
        msg = _model_turn("1")
        opts = [l for l in msg.split("\n") if l[:2] in ("1.", "2.", "3.", "4.")]
        assert len(opts) == len(VM.MODELS), msg
        assert [l[3:].split(" - ")[0] for l in opts] == [m["name"] for m in VM.MODELS], msg
        assert "Wan" not in msg and "Seedance" not in msg, msg
    finally:
        if old is None:
            os.environ.pop("KIE_MODEL_REGISTRY_JSON", None)
        else:
            os.environ["KIE_MODEL_REGISTRY_JSON"] = old


def test_locked_seedance_campaign_is_told_and_asked_again():
    """A campaign already locked to Seedance (a lock recorded before KIE
    retired it) gets one plain sentence that KIE no longer sells it and the
    choice again -- never a silent swap to another model or price."""
    import sqlite3
    tmp = tempfile.mkdtemp(prefix="vm-")
    state = os.path.join(tmp, "state.db")
    con = sqlite3.connect(state)
    con.execute(ML._LOCK_DDL)
    con.execute("INSERT INTO video_model_lock(run_id, model, locked_at, version)"
                " VALUES(?,?,datetime('now'),1)", ("r", "bytedance/seedance-2-5"))
    con.commit()
    con.close()
    try:
        VM.chosen(state, "r")
        raise AssertionError("a retired lock was swapped silently")
    except VM.ModelResolutionError as e:
        assert e.reason == "MODEL_RETIRED", str(e)
        assert "no longer sells Seedance 2.5" in str(e), str(e)
    assert VM.retired_lock_sentence("bytedance/seedance-2-mini") == (
        "KIE no longer sells Seedance 2.0 Mini, so please choose a video model again.")
    assert VM.retired_lock_sentence("minimax-h3/*") is None
    assert [m["name"] for m in VM.require_choices()] == NAMES   # the choice again


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e))
    print("ALL PASS" if not fails else "%d FAILED" % fails)
    sys.exit(1 if fails else 0)


# --- Trevor 2026-12-01: a START and an END picture for every clip ---------

START_URL = "https://example.invalid/start.png"
END_URL = "https://example.invalid/end.png"


def test_veo_request_carries_both_pictures_in_image_urls():
    req = VM.build_request(VM.model_for(2), "p", 8, "9:16", START_URL, END_URL)
    assert req["input"]["image_urls"] == [START_URL, END_URL], req
    assert req["input"]["generation_type"] == "FIRST_AND_LAST_FRAMES_2_VIDEO"


def test_h3_requires_both_frames_in_one_request():
    req = VM.build_request(VM.model_for(1), "p", 6, "9:16", START_URL, END_URL)
    assert req["input"]["first_frame_url"] == START_URL, req
    assert req["input"]["last_frame_url"] == END_URL, req
    assert "end_frame" not in req
