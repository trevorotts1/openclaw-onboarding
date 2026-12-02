#!/usr/bin/env python3
"""FU-STYLE-QUESTIONS: music and video style questions explain each choice,
and the video question carries sample-video links from style_samples.json.

Run: python3 core/choice_card/intake_card/test_style_questions.py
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
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from choice_card.intake_card import intake_card as IC  # noqa: E402

MUSIC = next(q for q in IC.QUESTIONS if q["id"] == "music")
LOOK = next(q for q in IC.QUESTIONS if q["id"] == "look")
IDS = ["lifelike-3d", "2d-hand-painted", "sketch-to-life", "canvas-to-life",
       "canvas-to-3d", "stylized-3d"]
MAX_WORDS = 12     # words in an option's explanation line
MAX_ASK = 70       # characters in a question's ask line


def _samples():
    with open(os.path.join(HERE, "style_samples.json"), encoding="utf-8") as f:
        return json.load(f)


def test_every_option_has_a_short_explanation():
    for q in (MUSIC, LOOK):
        assert len(q["ask"]) <= MAX_ASK, q["ask"]
        for opt, sentence in q["options"]:
            if sentence is None:                 # S75-006: the full-list option
                assert opt.startswith("Show me all "), opt
                continue
            assert len(sentence.split()) <= MAX_WORDS, (opt, sentence)
            assert len(sentence.split()) >= 4, (opt, sentence)       # says something


def test_option_order_labels_and_recommended_unchanged():
    # S75-006: three styles, then the option that sends the full list as its
    # own screen. The eighteen stay in the same order behind it.
    assert [o for o, _ in MUSIC["options"]] == [
        "Soul Ballad", "R&B Flow", "Soul Rise", "Show me all 18 styles"]
    assert [o for o, _ in MUSIC["full_options"]] == [
        "Soul Ballad", "R&B Flow", "Soul Rise", "Acoustic Pop",
        "Folk Storytelling", "Country Pop", "Melodic Rap", "Trap Rap",
        "Pop Rap", "Pop Rock", "Reggaeton", "Cinematic Orchestral Song",
        "Musical Theater", "Contemporary Gospel", "Urban Gospel",
        "Alternative R&B", "Afro-Soul", "Country Rap"]
    assert len(MUSIC["full_options"]) == 18
    assert [o for o, _ in LOOK["options"]] == [
        "Lifelike 3D", "2D Hand-Painted", "Sketch to Life (Hybrid)",
        "Canvas to Life", "Canvas to 3D", "Stylized 3D"]
    assert MUSIC["recommended"] == 0 and LOOK["recommended"] == 0
    from choice_card.looks import looks as L
    assert list(L.LOOK_ORDER) == IDS            # ids and order untouched


def test_sample_table_is_well_formed():
    table = _samples()
    assert set(table) == set(IDS)
    for k, url in table.items():
        assert url is None or re.fullmatch(r"https://[^\s/]+/\S+\.mp4", url), (k, url)


def test_links_show_under_their_option_and_missing_link_shows_nothing():
    text = IC.render_step(IC.QUESTIONS.index(LOOK) + 1)
    lines = text.split("\n")
    table = _samples()
    for n, i in enumerate(IDS, 1):
        at = next(j for j, l in enumerate(lines) if l.startswith("%d. " % n))
        nxt = lines[at + 1]
        if table[i]:
            assert nxt == "   Watch: " + table[i]
        else:
            assert not nxt.startswith("   Watch")
    assert text.count("Watch: https://") == sum(1 for v in table.values() if v)
    assert "Watch: None" not in text and "Watch: null" not in text


def test_exact_sample_links():
    B = "https://assets.cdn.filesafe.space/Mct54Bwi1KlNouGXQcDX/media/"
    t = _samples()
    assert t["sketch-to-life"] == B + "923bbada-b8c2-4901-a736-8835a85605b3.mp4"
    assert t["canvas-to-3d"] == B + "9eb9ea93-2cf8-4246-935f-739d2eb576cf.mp4"
    assert t["lifelike-3d"] == B + "ceccdb53-1db7-4513-b7d5-f8da7a9cdd65.mp4"
    assert t["2d-hand-painted"] == B + "79707c0f-e255-4f3f-955a-9fed2e8e9915.mp4"
    assert t["canvas-to-life"] is None


def test_recap_reads_plainly():
    # S75-030: the recap heading is the screen's label with only its first
    # letter capitalised, so a two-word label reads as a sentence, not a title.
    st = IC.conversation(IC.example_replies())
    assert "Music style: Soul Ballad" in st["message"]
    assert "Video style: Lifelike 3D" in st["message"]


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    raise SystemExit(1 if fails else 0)
