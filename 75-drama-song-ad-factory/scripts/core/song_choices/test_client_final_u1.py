"""U1 (client's word is final): song choices.

A client's plain approval ("approved", "yes number 2", "I love 3", "that one",
or just "2") records a client-kept pick and the run moves on, whatever the
meters said. A meter that could not run never hides a paid take. The offer is
never all-or-nothing. Every client-facing string is plain English.

Run: python3 -m pytest -q scripts/core/song_choices/test_client_final_u1.py
No provider, no ffmpeg, no spend: bytes on disk and injected senders.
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
import re
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)
from choice_card.intake_card import delivery_outbox as DO   # noqa: E402
from song_choices import song_choices as SC                 # noqa: E402
from song_dispatch import song_dispatch as SD               # noqa: E402

REQUIRED = SD.REQUIRED_TAKE_GATES
ORIGIN = "777000111"
D_GATES = ("D1", "D2", "D3", "D4", "D5")


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def _binding():
    return {"export_digest": os.urandom(32).hex(), "creative_revision": "u1-r1",
            "profile_revision": "1.0.0"}


def make_run(tmp_path, nums=(1, 2, 3), failing=None, unjudged=(), channel="telegram"):
    """A run where every presented take is for LISTENING only (not offered):
    failing takes carry a FAIL record, unjudged takes carry a take folder and
    no record, so the meters never judged them."""
    failing = tuple(nums) if failing is None else tuple(failing)
    run = str(tmp_path / "run")
    os.makedirs(os.path.join(run, "song-choices", "FOR-LISTENING"))
    os.makedirs(os.path.join(run, "music"))
    DO.save_origin(run, DO.origin_record(channel=channel, conversation_id=ORIGIN))
    presented, variants, concerns = [], {}, {}
    for n in nums:
        vid = "v%d" % n
        f = os.path.join(run, "song-choices", "FOR-LISTENING", "%d - Title (desc).mp3" % n)
        with open(f, "wb") as fh:
            fh.write(("take %d" % n).encode())
        presented.append(f)
        variants[str(n)] = vid
        concerns[str(n)] = ["the singing starts a little early"]
        if n in unjudged:
            d = os.path.join(run, "music", "takes", vid, "take-01")
            os.makedirs(d)
            with open(os.path.join(d, "a.mp3"), "wb") as fh:
                fh.write(b"x")
        elif n in failing:
            b = _binding()
            res = {g: {"verdict": "PASS", "binding": dict(b)} for g in D_GATES}
            res["D5"] = {"verdict": "FAIL", "binding": dict(b)}
            SD.record_acceptance(run, vid, b, res)
    with open(os.path.join(run, "song-choices", "state.json"), "w") as fh:
        json.dump({"required": True, "offered": {}, "variants": variants,
                   "presented": presented, "concerns": concerns}, fh)
    return run


def _pick(run):
    with open(os.path.join(run, "song-choices", "pick.json")) as fh:
        return json.load(fh)


def _acc_bytes(run):
    d = os.path.join(run, "music", "acceptance")
    if not os.path.isdir(d):
        return {}
    return {n: open(os.path.join(d, n), "rb").read() for n in sorted(os.listdir(d))}


@pytest.mark.parametrize("reply,nums,expect", [
    ("approved", (2,), "2"),
    ("that one", (3,), "3"),
    ("yes number 2", (1, 2, 3), "2"),
    ("I love 3", (1, 2, 3), "3"),
    ("2", (1, 2, 3), "2"),
])
def test_plain_replies_on_a_failed_take_record_client_kept_and_the_pick(tmp_path, reply, nums, expect):
    run = make_run(tmp_path, nums=nums)
    before = _acc_bytes(run)
    SC.record_pick(run, reply)
    doc = _pick(run)
    assert doc["pick"] == int(expect) and doc["client_kept"] is True
    kept = SC.client_kept(run, expect)
    assert kept and kept["who"] == ORIGIN and kept["client_words"] == reply
    assert SC.refusal(run) is None                       # the run moves on
    assert _acc_bytes(run) == before                     # no take record rewritten, no PASS


def test_approved_with_several_versions_and_none_named_asks_one_question(tmp_path):
    run = make_run(tmp_path)
    with pytest.raises(SC.ChoiceError) as e:
        SC.record_pick(run, "approved")
    assert str(e.value) == "ASK: " + SC.WHICH_ONE
    assert not os.path.exists(os.path.join(run, "song-choices", "pick.json"))


def test_picking_an_unjudged_take_works(tmp_path):
    run = make_run(tmp_path, nums=(1, 2, 3), failing=(), unjudged=(1, 2, 3))
    acc = SD.acceptance_from_run(run)
    assert acc["variants"]["v2"]["verdict"] == "UNMEASURED"
    SC.record_pick(run, "2")
    assert _pick(run)["client_kept"] is True
    assert SC.refusal(run) is None


def test_a_pick_with_no_timing_still_writes_pick_json(tmp_path):
    run = make_run(tmp_path, nums=(1,))
    SC.record_pick(run, "1")
    doc = _pick(run)
    assert doc["pick"] == 1 and doc["word_timings"] is None
    assert "wait" in doc["word_timings_pending"]


def test_a_redo_of_one_version_is_the_authorization_for_that_version_only(tmp_path):
    run = make_run(tmp_path)
    rec = SC.record_fork_decision(run, "redo number 2")
    assert rec["answer"] == "redo_one" and rec["variant"] == "v2"
    assert SC.redo_authorization(run, "song/v2").startswith("fork-decision-")
    assert SC.redo_authorization(run, "song/v1") == ""


def test_plain_redo_wording_funds_a_redo(tmp_path):
    run = make_run(tmp_path)
    for words, answer in (("redo", "redo_all"), ("try again", "redo_all"),
                          ("three new options", "new_three")):
        SC.record_fork_decision(run, words)
        assert SC.fork_decision(run)["answer"] == answer
        assert SC.redo_authorization(run, "song/v1").startswith("fork-decision-")


def test_keep_is_never_a_redo_authorization(tmp_path):
    run = make_run(tmp_path)
    SC.record_fork_decision(run, "keep 2")
    assert SC.redo_authorization(run, "song/v2") == ""


@pytest.mark.parametrize("reply,intent,n", [
    ("approved", "keep", ""), ("Yes!", "keep", ""), ("go with the second one", "keep", "2"),
    ("keep 2", "keep", "2"), ("redo number 2", "redo_one", "2"), ("redo", "redo_all", ""),
    ("no", None, ""), ("I don't like 2", None, ""), ("1 or 2", "keep", ""),
])
def test_the_classifier(reply, intent, n):
    got = SC.classify_reply(reply)
    assert (got["intent"], got["n"]) == (intent, n)


# ---- the offer is never all-or-nothing, and its words are plain ------------

def _gate(v):
    return SD._gate(v)


def _receipt(gates=None):
    full = {k: _gate("PASS") for k in REQUIRED}
    full.update(gates or {})
    return SD.constituent_receipt({"audio_digest": "sha-of-the-take"},
                                  {"verdict": "PASS", "gates": full,
                                   "required_gates": list(REQUIRED)}, {})


def _result(n, tmp, receipt=None, status="PASS"):
    src = os.path.join(str(tmp), "take-%d.mp3" % n)
    with open(src, "wb") as f:
        f.write(b"ID3fake")
    return {"n": n, "variant": {"id": "v%d" % n, "label": "Version %d" % n,
                                "description": "description %d" % n},
            "status": status, "take": {"audio_path": src, "duration_s": 88.0},
            "receipt": receipt or _receipt(), "attempt": 1, "attempts": 1, "receipts": []}


def _ffmpeg(argv):
    shutil.copy2(argv[3], argv[-1])


def test_two_pass_and_one_unjudged_send_three_audio_files_in_one_message(tmp_path):
    run, deliv = str(tmp_path / "run"), str(tmp_path / "D")
    os.makedirs(run)
    d = os.path.join(run, "music", "takes", "v3", "take-01")
    os.makedirs(d)
    open(os.path.join(d, "a.mp3"), "wb").write(b"x")      # a take that was never judged
    res = [_result(1, tmp_path), _result(2, tmp_path), _result(3, tmp_path)]
    sent = []
    DO.save_origin(run, DO.origin_record(channel="telegram", conversation_id="555"))
    msg = SC.deliver_choices(res, deliv, run, runner=_ffmpeg, target="555", send=sent.append)
    assert len(sent) == 1, sent                            # ONE message
    assert sent[0].count("--media") == 3                   # three audio files attached
    st = json.load(open(os.path.join(run, "song-choices", "state.json")))
    assert sorted(st["offered"]) == ["1", "2"] and len(st["presented"]) == 3
    assert "attached right here" in msg and "note from me" in msg


def test_a_low_ram_probe_still_presents_the_take_and_a_keep_is_recorded(tmp_path):
    """The detector refuses to load (LOCAL_MODEL_LOAD_REFUSED): the measure
    raises, the paid take is still presented, and the client's keep works."""
    run, deliv = str(tmp_path / "run"), str(tmp_path / "D")
    os.makedirs(os.path.join(run, "music"))
    take = os.path.join(str(tmp_path), "paid.mp3")
    open(take, "wb").write(b"ID3paid")
    variant = {"id": "v1", "label": "Upbeat", "description": "bright"}

    def generate(v, request):
        return {"audio_path": take, "duration_s": 88.0}

    def measure(t):
        raise RuntimeError("LOCAL_MODEL_LOAD_REFUSED: free memory is 1.20 GB")

    def save(v, t, rc):
        return True

    def fake_run_takes(req, plan, gen, meas, sv, *a, **kw):
        t = gen(req)
        meas(t)                                           # raises
        raise AssertionError("unreachable")

    orig = SD.run_takes
    SD.run_takes = fake_run_takes
    try:
        r = SC.one_variant(1, variant, {}, {}, generate, measure, save, "w", "h",
                           run_dir=run)
    finally:
        SD.run_takes = orig
    assert r["status"] == SC.STATUS_MEASURE_FAILED
    assert r["heard"] and r["heard"]["audio_path"] == take    # kept, not dropped
    assert r["status"] in SC.LISTENING_STATUSES               # so it is presented
    rec = json.load(open(os.path.join(run, "music", "acceptance", "v1.json")))
    assert rec["verdict"] == "UNMEASURED"


# ---- plain words only -----------------------------------------------------

_JARGON = [re.compile(p) for p in (r"[A-Z_]{4,}", r"[a-z]+_[a-z]+", r": ?(FAIL|PASS|FLAG)",
                                   r"/", r"\.mp3", r"SONG-CHOICES", r"NOT PASSED", r"GB\b")]


def _plain(text):
    for rx in _JARGON:
        m = rx.search(text)
        assert not m, "jargon %r in client text: %s" % (m.group(0), text)


def test_client_text_has_no_codes_no_snake_case_no_verdicts_no_paths(tmp_path):
    bad = _receipt({"rap_share": _gate("FAIL"), "first_sung": _gate("UNMEASURED"),
                    "song_contract": _gate("FAIL"), "story_start": _gate("FAIL")})
    results = [dict(_result(n, tmp_path, receipt=bad, status="FAILED"),
                    concerns=SC.failure_concerns({"receipt": bad})) for n in (1, 2, 3)]
    msg = SC.failure_fork_message(results)
    _plain(msg)
    assert "your choice is final" in msg.lower()
    offered = {"1": {"label": "1 - Upbeat (bright)", "duration": "1:28"}}
    _plain(SC.client_message(offered, [2], concerns={"2": SC.failure_concerns({"receipt": bad})},
                             listening={"2": {"title": "Soulful (slow)", "duration": "1:30"}}))
    _plain(SC.FAILURE_FORK)
    for c in SC.failure_concerns({"receipt": bad}):
        _plain(c)
    for raw in ("BLOCKING_VERDICT: D1 returned FAIL; only PASS advances",
                "UNMEASURED: free RAM 1.20 GB"):
        _plain(SC.plain_concern_from_reason(raw))


def test_readme_and_state_carry_no_not_passed_label_or_folder_sentence(tmp_path):
    run, deliv = str(tmp_path / "run"), str(tmp_path / "D")
    os.makedirs(run)
    bad = _receipt({"rap_share": _gate("FAIL")})
    res = [_result(1, tmp_path), _result(2, tmp_path, receipt=bad, status="FAILED")]
    res.append(_result(3, tmp_path))
    msg = SC.deliver_choices(res, deliv, run, runner=_ffmpeg)
    readme = open(os.path.join(deliv, "SONG-CHOICES", "README.txt")).read()
    for text in (msg, readme):
        assert "NOT PASSED" not in text and "folder" not in text
    names = [n for _r, _d, fs in os.walk(deliv) for n in fs]
    assert not any("NOT PASSED" in n for n in names)
    _plain(msg)


def test_chat_target_none_is_loud_and_never_prints_paths(tmp_path, capsys):
    run, deliv = str(tmp_path / "run"), str(tmp_path / "D")
    os.makedirs(run)
    SC.deliver_choices([_result(1, tmp_path), _result(2, tmp_path), _result(3, tmp_path)],
                       deliv, run, runner=_ffmpeg)
    out = capsys.readouterr()
    assert "NO_CHAT_TARGET" in out.err and "/" not in out.out


def test_the_real_measure_survives_a_detector_that_refuses_to_load(tmp_path, monkeypatch):
    """F04 at the real transport: low memory makes the singing detector refuse
    (LOCAL_MODEL_LOAD_REFUSED). The measure still returns, saying only that the
    check could not run; the take is then presented and can be kept."""
    import subprocess
    import types
    assert shutil.which("ffmpeg"), "ffmpeg is required for this test"
    wav = str(tmp_path / "paid.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=3", wav], check=True)
    fake = types.ModuleType("singing_detector")

    def refuse(path):
        raise RuntimeError("LOCAL_MODEL_LOAD_REFUSED: free memory is 1.20 GB, need 3.5 GB")
    fake.detect_track = refuse
    monkeypatch.setitem(sys.modules, "singing_detector", fake)
    import song_transports as ST
    out = ST.make_measure()({"audio_path": wav})
    assert out["measure_unavailable"].startswith("the singing check could not run")
    assert out["segments"] == [] and out["duration_s"] >= 2.9
    # and the words the client reads for that take are one plain sentence
    assert SC.failure_concerns({"heard": out}) == [SC._CHECK_NOT_RUN]


@pytest.mark.parametrize("reply", [
    "what is song 2 about?", "can you make 2 longer?", "change the words in 2",
    "make 3 slower", "why did 2 fail?", "is 3 the rap one?", "I love 2 but make it shorter",
])
def test_questions_and_change_requests_are_never_an_approval(reply):
    assert SC.classify_reply(reply)["intent"] is None
    assert SC.parse_fork_answer(reply) is None


@pytest.mark.parametrize("reply", [
    "ok but make it shorter", "great question, how long is it?",
    "why does it cost so much? ok", "wait ok", "stop", "go but change the song",
    "what will it cost", "ok " * 9,
    "thanks", "thank you", "great thanks", "ok", "okay", "fine", "i love it",
    "please", "you", "Thanks!", "perfect", "sounds good", "yes thanks",
])
def test_a_recap_go_needs_a_clean_go(reply):
    import final_recap as FR
    assert FR.is_go_reply(reply) is False


@pytest.mark.parametrize("reply", ["go", "Yes please", "looks good, go ahead", "Approved!", "lets go"])
def test_a_clean_go_counts(reply):
    import final_recap as FR
    assert FR.is_go_reply(reply) is True


def test_a_funded_redo_of_one_version_makes_only_that_version(tmp_path, monkeypatch):
    """After "redo number 2" the umbrella round dispatches ONLY version 2 (the
    other two would be refused for lack of an OK, and the client's earlier takes
    of them stay untouched)."""
    import types
    run = make_run(tmp_path)
    SC.record_fork_decision(run, "redo number 2")
    seen = {}
    rows = json.load(open(os.path.join(os.path.dirname(SC.__file__), "variants.json")))["rnb-flow"]
    monkeypatch.setattr(SC, "_load_request", lambda *a, **k: {
        "style_id": "rnb-flow", "sheet": [], "sheet_text": "s", "client_text": "c", "title": "t",
        "length_s": 180, "vocal_gender": "f", "hook_plan": [], "pace_plan": [], "run_authorities": {}})
    monkeypatch.setattr(SC, "_hook_text", lambda spec: "hook")
    monkeypatch.setattr(SC, "build_requests", lambda *a, **k: [(dict(r), None) for r in rows])
    monkeypatch.setattr(SC, "_sheet_lyric_words", lambda spec: "w")
    monkeypatch.setattr(SC, "run_unit", lambda reqs, unit_id=None, variant_id=None, **kw:
                        seen.update(unit=variant_id) or [{"attempts": 1, "n": 2}])
    monkeypatch.setattr(SC, "generate_choices", lambda reqs, **kw: seen.update(all=True) or [])
    ns = types.SimpleNamespace(run_dir=run, request="req.json", variant="", unit_id="",
                               ledger="l.sqlite3", run_id="rid")
    SC.cmd_generate(ns, generate=lambda v, r: [], measure=lambda t: None, save=lambda v, t, rc: True)
    assert seen == {"unit": "v2"}, seen

if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
