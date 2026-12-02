"""lyric_map: beats come from the approved lyrics. No network, no key."""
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

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from lyric_map import lyric_map as LM  # noqa: E402
from method_plan import method_plan as MP  # noqa: E402

LINES = [("L1", "I'm awake"), ("L2", "I lay her pills in a row"),
         ("L3", "I hear her ask again")]


def _w(word, a, z):
    return {"word": word, "startS": a, "endS": z}


WORDS = [_w("I'm", 0.5, 0.8), _w("awake", 0.9, 1.4),
         _w("I", 3, 3.2), _w("lay", 3.3, 3.5), _w("her", 3.6, 3.7), _w("pills", 3.8, 4.1),
         _w("in", 4.2, 4.3), _w("a", 4.4, 4.5), _w("row", 4.6, 5.0),
         _w("I", 7, 7.2), _w("hear", 7.3, 7.5), _w("her", 7.6, 7.7), _w("ask", 7.8, 8.0),
         _w("again", 8.1, 8.6)]


def _run(tmp_path, aligned=WORDS, lines=LINES, take="music/takes/modern-lift/take-01"):
    run = tmp_path / "run"
    (run / "creative").mkdir(parents=True)
    (run / "creative" / "lyrics.json").write_text(json.dumps(
        {"lines": [{"line_id": i, "text": t} for i, t in lines]}))
    d = run / take
    d.mkdir(parents=True)
    (d / "aligned-words.json").write_text(json.dumps(aligned))
    return str(run)


def test_build_follows_lyric_order_with_aligned_times(tmp_path):
    run = _run(tmp_path)
    m = LM.build_lyric_map(run)
    assert m["method"] == "aligned_words"
    assert [b["lyric_ids"] for b in m["story_beats"]] == [["L1"], ["L2"], ["L3"]]
    assert m["story_beats"][1]["start_s"] == 3.0 and m["story_beats"][1]["end_s"] == 5.0


def test_empty_alignment_without_transcription_refuses_and_does_not_use_blueprint(tmp_path):
    run = _run(tmp_path, aligned=[])
    with pytest.raises(LM.LyricMapError) as e:
        LM.build_lyric_map(run)
    assert e.value.code == "ALIGNMENT_MISSING"
    assert not os.path.exists(os.path.join(run, LM.RELPATH))
    with pytest.raises(LM.LyricMapError):
        LM.write_lyric_map(run)
    assert not os.path.exists(os.path.join(run, LM.RELPATH))


def test_empty_alignment_uses_measured_transcription_and_records_method(tmp_path):
    run = _run(tmp_path, aligned=[])
    m = LM.write_lyric_map(run, transcriber=lambda r: WORDS)
    assert m["method"] == "measured_transcription"
    assert LM.load_lyric_map(run)["method"] == "measured_transcription"
    with pytest.raises(LM.LyricMapError) as e:       # never overwrites
        LM.write_lyric_map(run, transcriber=lambda r: WORDS)
    assert e.value.code == "LYRIC_MAP_EXISTS"


def test_line_not_in_the_song_refuses(tmp_path):
    run = _run(tmp_path, lines=LINES + [("L4", "completely different words here")])
    with pytest.raises(LM.LyricMapError) as e:
        LM.build_lyric_map(run)
    assert e.value.code == "ALIGNMENT_LINE_NOT_FOUND"


def _seed(i, ids):
    return {"shot_id": "s%d" % i, "lyric_ids": ids,
            "lyric_text": " / ".join(dict(LINES)[x] for x in ids)}


def test_seeds_from_the_map_pass_fidelity(tmp_path):
    run = _run(tmp_path)
    m = LM.build_lyric_map(run)
    bp = {"story_beats": [], "music_cues": []}
    seeds = MP.shot_seeds(bp, None, m)
    assert [s["lyric_source"] for s in seeds] == ["lyric_map"] * 3
    assert [s["song_start"] for s in seeds] == [0.5, 3.0, 7.0]
    assert LM.check_lyric_fidelity(run, seeds)["outcome"] == "ok"


def test_draft_cue_lyrics_refuse(tmp_path):
    run = _run(tmp_path)
    seeds = [{"shot_id": "s1", "lyric_text": "5:40 in the morning - and she is already behind"},
             _seed(2, ["L2"]), _seed(3, ["L3"])]
    r = LM.check_lyric_fidelity(run, seeds)
    assert r["reason_code"] == "LYRIC_NOT_APPROVED"
    assert {e["code"] for e in r["errors"]} >= {"LYRIC_NOT_APPROVED", "LYRIC_UNCOVERED"}


def test_two_swapped_clips_refuse_lyric_order(tmp_path):
    run = _run(tmp_path)
    r = LM.check_lyric_fidelity(run, [_seed(1, ["L1"]), _seed(3, ["L3"]), _seed(2, ["L2"])])
    assert r["reason_code"] == "LYRIC_ORDER"


def test_missing_line_refuses_uncovered(tmp_path):
    run = _run(tmp_path)
    r = LM.check_lyric_fidelity(run, [_seed(1, ["L1"]), _seed(2, ["L2"])])
    assert r["reason_code"] == "LYRIC_UNCOVERED"
    assert r["errors"][0]["detail"] == ["L3"]


def test_seeds_read_from_run_file_by_default(tmp_path):
    run = _run(tmp_path)
    os.makedirs(os.path.join(run, "storyboard"))
    with open(os.path.join(run, "storyboard", "shot-seeds.json"), "w") as fh:
        json.dump({"seeds": [_seed(1, ["L1"]), _seed(2, ["L2"]), _seed(3, ["L3"])]}, fh)
    assert LM.check_lyric_fidelity(run)["outcome"] == "ok"
