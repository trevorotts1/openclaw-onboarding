#!/usr/bin/env python3
"""U38: the titles, the captions and the end card (scripts/core/engine/polish.py).

R-JOIN-3  HyperFrames does the polish when it is installed: the opening title, the captions, the
          lower-third, the end card with the link. Remotion only when HyperFrames is missing. With
          neither, plain captions and a plain end card, and the client is told in one line. The run
          lock names what was found, and with neither the run still delivers.
R-JOIN-4  Each caption starts within 0.15 second of its first word in words.json, for a song (spoken
          parts too) and for a TV drama.

Free: no browser, no install, no download. The renderers are stand-in programs made here. The rows
that need the real FFmpeg say "skipped: no FFmpeg" where there is none; the plan, the pages, the
captions and the engine's turn are tested without it.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u38.py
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
import html
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from delivery_variants.cover_image import has_filter                             # noqa: E402
from engine import eyes, join, ledger, meter, planner, polish, timings, tv_drama    # noqa: E402

FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")      # the real ones, if any
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="skipped: no FFmpeg")
HYPERFRAMES, REMOTION, PLAIN = "hyperframes", "remotion", "ffmpeg-fallback"
ORDER = {"video": "music", "length_s": 90, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 1, "places": 1, "products": 0, "quality": "best"}
ASKED = {"title": "Her Last Dollar", "answers": {
    "offer": "The Reset Course, it helps moms start over", "action": "Book a call",
    "link": "https://www.example.com/reset/"}}
#: What the client reads in references/client-messages.json, word for word.
SAYS = {"plain": "The words on your video have a simple look this time.",
        "bare": "Your video has no titles or captions. This computer could not draw them."}
AWKWARD = "Her \"Last\" $100: 50% <b>off</b> & {\\b1}it's\\N gone\U0001f389\nline, two; [x]'"


# ── the words ───────────────────────────────────────────────────────────────

def song_words():
    """90 seconds the way timings.py saves them: sung and spoken parts, long rests, quick words."""
    chance, at, heard = random.Random(5), 0.4, []
    parts = [{"name": "Verse %d" % n, "delivery": "spoken" if n % 2 else "sung", "lines": [
        " ".join("%s%d%d%d," % (chance.choice(["love", "a", "money", "it's"]), n, k, w)
                 for w in range(chance.randint(1, 9))) for k in range(4)]} for n in range(6)]
    for word in " ".join(line for part in parts for line in part["lines"]).split():
        long = chance.choice([0.05, 0.1, 0.3, 0.6])
        heard.append({"word": word, "start": round(at, 3), "end": round(at + long, 3)})
        at += long + chance.choice([0, 0, 0.05, 0.2, 0.7])
    lines, words, silent = timings.lines_of({"parts": parts}, heard)
    assert len(lines) == 24 and not silent and {li["delivery"] for li in lines} == {"sung", "spoken"}
    return {"lines": lines, "words": words}


def tv_words():
    """What tv_drama.py saves for a script: the words of each line spread over its place."""
    said, at = [], 0.0
    for n, text in enumerate(["I counted every dollar.", "Twice?", "No. Three times, and then I "
                              "called your mother because nobody else was home that night.", "Oh."]):
        long = 0.4 * len(text.split())
        said.append({"line": n + 1, "scene": 1, "act": 1, "speaker": "MAYA" if n % 2 else "JO",
                     "feeling": "quiet", "words": text, "start": at, "end": at + long, "gap_s": 0.1})
        at += long + 0.1
    return tv_drama.words_document({"placements": said}, "The Kitchen")


def clock(text):
    hours, minutes, seconds = text.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def written(way, texts, role="words"):
    """[(the second it comes, the text)] read back from what this way of drawing is handed."""
    if way == PLAIN:
        rows = re.findall(r"^Dialogue: 1,([^,]+),[^,]+,%s,(.*)$" % role, polish.ass(texts, 720, 1280),
                          re.M)
        return [(clock(at), re.sub(r"\\N(?={\\fs)", "\n\n", said)) for at, said in rows]
    page = polish.page(way, texts, 2160, 720, 1280)[1]
    if way == REMOTION:
        halves = json.loads(re.search(r"^const job = (.*);$", page, re.M).group(1))["halves"]
        assert all((t["role"] == "words") == n for n, half in enumerate(halves) for t in half)
        rows = [(t["start"], t["html"]) for half in halves for t in half if t["role"] == role]
    else:
        halves = page.split('<div class="half"')[1:]
        assert len(halves) == 2 and 'clip words"' not in halves[0]
        rows = re.findall(r'<div class="clip %s" id="[^"]+" data-start="([^"]+)"[^>]*>(.*?)</div>' % role,
                          page, re.S)
    return [(float(at), html.unescape(re.sub("<[^>]*>", "", said.replace("</p><p", "</p>\n\n<p"))))
            for at, said in rows]


def off_beat(found, words):
    """Every way captions break R-JOIN-4 ([] = none): a wrong or a missing word, or a start more
    than 0.15 second from its first word."""
    words, bad = list(words), []
    for start, said in found:
        mine, words = words[:len(said.split())], words[len(said.split()):]
        if said != " ".join(w["word"] for w in mine):
            bad.append("%r is not what is said there" % said)
        elif abs(start - mine[0]["start"]) > 0.15:
            bad.append("%r is at %g and not at %g" % (said, start, mine[0]["start"]))
    return bad + ["%d words have no caption" % len(words)] * bool(words)


@pytest.mark.parametrize("way", [HYPERFRAMES, REMOTION, PLAIN])
@pytest.mark.parametrize("doc", [song_words(), tv_words()], ids=["song", "tv"])
def test_r_join_4_every_caption_starts_on_its_first_word(doc, way, monkeypatch):
    def shown():
        texts = polish.screen({}, doc, 90, 720, 1280)
        found = written(way, texts)
        if way == PLAIN:
            found = [(at, re.sub(r"^{\\fs\d+}", "", said)) for at, said in found]
        return texts, found

    texts, found = shown()
    assert off_beat(found, doc["words"]) == [] and len(found) > 4
    captions = [t for t in texts if t["role"] == "words"]
    assert all(a["end"] <= b["start"] for a, b in zip(captions, captions[1:]))     # one at a time
    assert all(t["start"] < t["end"] <= 90 for t in captions)
    # the check goes red when they come late, and when a word is lost
    real = polish.captions
    monkeypatch.setattr(polish, "captions", lambda *a: [
        dict(c, start=c["start"] + 0.2, end=c["end"] + 0.2) for c in real(*a)])
    assert len(off_beat(shown()[1], doc["words"])) == len(found)
    monkeypatch.setattr(polish, "captions", lambda words, length: real(words[1:], length))
    assert off_beat(shown()[1], doc["words"])


def test_captions_are_short_and_never_go_over_a_rest_or_a_new_line():
    doc = song_words()
    first = {w["word"]: w for w in doc["words"]}
    for caption in polish.captions(doc["words"], 90):
        words = [first[w] for w in caption["text"].split()]
        quick = words[-1]["start"] - words[0]["start"] < polish.SHORTEST_S
        assert quick or len(caption["text"]) <= polish.LONGEST + 9     # 9: a quick word may join it
        for a, b in zip(words, words[1:]):
            assert b["start"] - a["end"] < 0.5 and (a["line"] == b["line"] or b["start"]
                                                    - words[0]["start"] < polish.SHORTEST_S)


# ── what is on the screen ───────────────────────────────────────────────────

@pytest.mark.parametrize("way", [HYPERFRAMES, REMOTION])
def test_r_join_3_the_title_the_lower_third_and_the_end_card_with_the_link(way):
    doc = {"words": [{"word": "now", "start": 87.9, "end": 88.4, "line": 1}]}
    texts = polish.screen(ASKED, doc, 90, 720, 1280)
    assert written(way, texts, "title") == [(0, "Her Last Dollar")]
    assert written(way, texts, "name") == [(67.5, "The Reset Course")]
    (at, card), = written(way, texts, "card")
    assert card.split("\n\n") == ["The Reset Course", "Book a call", "www.example.com/reset"]
    assert at == 87                                # it waits for the last word, but not for ever
    assert {t["role"]: round(t["end"], 3) for t in texts} == {
        "words": 88.8, "title": 3, "name": 71.5, "card": 90}


def test_a_run_with_no_offer_ends_on_its_title_and_with_nothing_there_is_nothing():
    texts = polish.screen({"answers": {"link": "nothing yet"}}, tv_words(), 20, 1280, 720)
    assert [t["lines"][0]["text"] for t in texts if t["role"] == "card"] == ["The Kitchen"]
    assert "name" not in {t["role"] for t in texts}
    assert polish.screen({}, {}, 20, 1280, 720) == polish.screen({}, {"words": []}, 20, 1280, 720) == []


@pytest.mark.parametrize("width,height", [(720, 1280), (1280, 720)])
def test_awkward_words_come_through_as_they_were_typed(width, height):
    order = {"title": AWKWARD, "action": AWKWARD, "link": "a.example/%7Bx%7D?a=1&b={2}#'"}
    doc = {"words": [{"word": w, "start": n, "end": n + 0.5} for n, w in enumerate(AWKWARD.split())]}
    texts = polish.screen(order, doc, 60, width, height)
    whole, want = " ".join(AWKWARD.split()), [AWKWARD, AWKWARD, order["link"]]
    for way in (HYPERFRAMES, REMOTION):
        assert written(way, texts, "title") == [(0, AWKWARD)]
        assert written(way, texts, "card")[0][1].split("\n\n") == want
        assert " ".join(said for _, said in written(way, texts)) == whole
    assert polish.page(HYPERFRAMES, texts, 1440, width, height)[1].count('class="clip ') == len(texts)

    def typed(said):
        """What FFmpeg's text filter shows. Its own commands are {\\fs..}; no other one is there."""
        out = re.sub(r"(?<!\\){\\fs\d+}", "", said)
        assert not re.search(r"(?<!\\)[{}]", out)
        return out.replace("\\{", "{").replace("\\}", "}").replace("\\N", "\n").replace("\\\u2060", "\\")

    (_, card), = written(PLAIN, texts, "card")
    assert [typed(line) for line in card.split("\n\n")] == want
    assert " ".join(typed(said) for _, said in written(PLAIN, texts)) == whole
    longest = max(len(w) for w in order["link"].split())
    assert next(t for t in texts if t["role"] == "card")["lines"][2]["size"] * 0.6 * longest < width


def test_a_word_too_long_for_the_picture_is_drawn_smaller_and_the_others_are_not():
    long = "Un" + "believ" * 6 + "able"
    doc = {"words": [{"word": "hello", "start": 1, "end": 2}, {"word": long, "start": 4, "end": 6}]}
    usual, small = [t["lines"][0]["size"] for t in polish.screen({}, doc, 20, 720, 1280)]
    assert usual == 58 and small * 0.6 * len(long) < 720 <= usual * 0.6 * len(long)


# ── where will it run: the answer sets the safe margins ─────────────────────

PLACES = ["Facebook or Instagram ad", "TikTok ad", "LinkedIn ad", "A free post", "My own page"]


def _asked_where(place):
    return {"title": "Her Last Dollar", "answers": {**ASKED["answers"], "where": place}}


def test_no_where_and_an_unknown_where_are_todays_margins_word_for_word():
    from final_assembler import captions_burn
    doc = {"words": [{"word": "hello", "start": 1, "end": 2}]}
    for wide, high in ((720, 1280), (1280, 720)):                # tall and wide, one after the other
        today = captions_burn.caption_style(wide, high)
        assert today["bottom_margin_px"] == high * (0.20 if high >= wide else 0.10) + 24
        assert today["edge_margin_px"] == 24 and "left_margin_px" not in today
        for unknown in (None, "", [], "Somewhere else entirely", ["Nope", ""]):
            assert captions_burn.caption_style(wide, high, where=unknown) == today
        base = polish.screen({}, doc, 20, wide, high)
        assert polish.screen({"answers": {"where": "Somewhere else entirely"}}, doc, 20, wide, high) == base
        unknown = polish.screen(_asked_where("Somewhere else entirely"), doc, 20, wide, high)
        plain = polish.screen(ASKED, doc, 20, wide, high)
        for way in (HYPERFRAMES, REMOTION, PLAIN):
            assert polish.page(way, plain, 480, wide, high) == polish.page(way, unknown, 480, wide, high)
            assert polish.page(way, base, 480, wide, high, where="Somewhere else entirely") == \
                polish.page(way, base, 480, wide, high)
        assert polish.ass(plain, wide, high) == polish.ass(unknown, wide, high) == \
            polish.ass(plain, wide, high, where="Somewhere else entirely")  # byte for byte


@pytest.mark.parametrize("place,left,right,top,bottom", [
    # tall 720x1280 today: bottom 256+24 = 280
    ("Facebook or Instagram ad", 50.4, 115.2, 153.6, 382.4),
    ("TikTok ad", 50.4, 129.6, 179.2, 433.6),
    ("LinkedIn ad", 50.4, 50.4, 102.4, 280.0),
    ("A free post", 50.4, 115.2, 179.2, 408.0),
    ("My own page", 36.0, 36.0, 64.0, 280.0),
])
def test_each_place_gets_its_own_margins_on_a_tall_picture(place, left, right, top, bottom):
    from final_assembler import captions_burn
    style = captions_burn.caption_style(720, 1280, where=place)
    assert style["left_margin_px"] == pytest.approx(left)
    assert style["right_margin_px"] == pytest.approx(right)
    assert style["top_margin_px"] == pytest.approx(top)
    assert style["bottom_margin_px"] == pytest.approx(bottom)
    assert style["bottom_margin_px"] >= 280 and min(left, right, top) >= 24


@pytest.mark.parametrize("place,left,right,top,bottom", [
    # wide 1280x720 today: bottom 72+24 = 96; the picture at hand rules, never the order's shape
    ("Facebook or Instagram ad", 89.6, 204.8, 86.4, 153.6),
    ("TikTok ad", 89.6, 230.4, 100.8, 153.6),
    ("LinkedIn ad", 89.6, 89.6, 57.6, 96.0),
    ("A free post", 89.6, 204.8, 100.8, 153.6),
    ("My own page", 64.0, 64.0, 36.0, 96.0),
])
def test_each_place_gets_its_own_margins_on_a_wide_picture(place, left, right, top, bottom):
    from final_assembler import captions_burn
    style = captions_burn.caption_style(1280, 720, where=place)
    assert style["left_margin_px"] == pytest.approx(left)
    assert style["right_margin_px"] == pytest.approx(right)
    assert style["top_margin_px"] == pytest.approx(top)
    assert style["bottom_margin_px"] == pytest.approx(bottom)
    assert style["bottom_margin_px"] >= 96


def test_more_than_one_place_ticked_takes_the_widest_margin_of_each_side():
    from final_assembler import captions_burn
    got = captions_burn.caption_style(720, 1280, where=["My own page", "TikTok ad", "LinkedIn ad"])
    assert got["left_margin_px"] == pytest.approx(50.4)
    assert got["right_margin_px"] == pytest.approx(129.6)
    assert got["top_margin_px"] == pytest.approx(179.2)
    assert got["bottom_margin_px"] == pytest.approx(433.6)
    joined = captions_burn.caption_style(720, 1280, where="TikTok ad, LinkedIn ad")
    assert joined["right_margin_px"] == pytest.approx(129.6)


def test_titles_captions_and_end_card_stay_inside_the_places_margins_and_words_still_fit():
    from final_assembler import captions_burn
    doc = {"words": [{"word": "hello", "start": 1, "end": 2},
                     {"word": "Unbelievablymorethanusual", "start": 3, "end": 5}]}
    for wide, high in ((720, 1280), (1280, 720)):
        for place in PLACES:
            order = dict(_asked_where(place), title="Unbelievablymorethanusual title words here",
                         shape="both")          # both: the picture at hand still rules
            texts = polish.screen(order, doc, 20, wide, high)
            look = captions_burn.caption_style(wide, high, where=place)
            usable = wide - look["left_margin_px"] - look["right_margin_px"]
            for text in texts:                                   # title, name, card and captions alike
                for line in text["lines"]:
                    longest = max(len(w) for w in line["text"].split())
                    assert line["size"] * 0.65 * longest <= usable + 1
            css = polish.page(HYPERFRAMES, texts, 480, wide, high, where=place)[1]
            assert ".clip{position:absolute;left:%dpx;right:%dpx" % (
                look["left_margin_px"], look["right_margin_px"]) in css
            assert ".words{bottom:%dpx}" % look["bottom_margin_px"] in css
            pad = "padding:0 %dpx;" % look["right_margin_px"] if look["left_margin_px"] == \
                look["right_margin_px"] else "padding:0 %dpx 0 %dpx" % (
                    look["right_margin_px"], look["left_margin_px"])
            assert pad in css
            assert ".title{top:%dpx" % max(high * 0.16, look["top_margin_px"]) in css
            words = polish.ass(texts, wide, high, where=place)
            style = next(x for x in words.splitlines() if x.startswith("Style: words,"))
            assert style.split(",")[-3:] == ["%d" % look["left_margin_px"],
                                             "%d" % look["right_margin_px"],
                                             "%d" % look["bottom_margin_px"]]
            card = next(x for x in words.splitlines() if x.startswith("Style: card,"))
            assert card.split(",")[-3:] == ["%d" % look["left_margin_px"],
                                            "%d" % look["right_margin_px"], "0"]


def test_the_answer_travels_from_the_order_through_make_to_the_drawn_page(tools, tmp_path):
    tools.install(HYPERFRAMES)
    video = paper(tmp_path / "join.mp4")
    video.write_text("720 1280 240 0")                            # a tall picture the stand-ins can read
    told = polish.make(video, _asked_where("TikTok ad"), DOC, tmp_path / "made", HYPERFRAMES)
    assert Path(told["file"]).is_file()
    made = (tmp_path / "made" / "page" / "index.html").read_text()
    assert ".clip{position:absolute;left:50px;right:129px" in made
    assert ".words{bottom:433px}" in made
    assert "padding:0 129px 0 50px" in made
    told = polish.make(video, ASKED, DOC, tmp_path / "none", HYPERFRAMES)
    assert Path(told["file"]).is_file()
    plain_page = (tmp_path / "none" / "page" / "index.html").read_text()
    assert ".clip{position:absolute;left:36px;right:36px" in plain_page
    assert ".words{bottom:280px}" in plain_page


def test_the_answer_travels_to_plain_captions_too(tools, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FILTERS", "ass")
    video = paper(tmp_path / "join.mp4")
    video.write_text("720 1280 240 0")
    told = polish.make(video, _asked_where("TikTok ad"), DOC, tmp_path / "made", PLAIN)
    assert told["engine"] == PLAIN and Path(told["captioned"]).is_file()
    style = next(x for x in (tmp_path / "made" / "captioned.ass").read_text().splitlines()
                 if x.startswith("Style: words,"))
    assert style.split(",")[-3:] == ["50", "129", "433"]


def test_a_mac_drawn_title_and_card_never_start_above_the_top_margin(tools, tmp_path, monkeypatch):
    """The Mac's own drawing starts the title and the end card no higher than the margin the page
    uses (max of 16 percent of the height and the where answer's top margin)."""
    from final_assembler import captions_burn
    tools.install("osascript")
    video = tmp_path / "join.mp4"
    video.write_text("720 1280 240 0")                          # a tall picture the stand-ins can read
    told = polish.make(video, _asked_where("TikTok ad"), DOC, tmp_path / "made", PLAIN)
    assert told["engine"] == PLAIN
    (job,) = [json.loads(Path(c[-1]).read_text()) for c in tools.asked() if c[0] == "osascript"]
    look = captions_burn.caption_style(720, 1280, where="TikTok ad")
    assert job["top"] == pytest.approx(max(1280 * 0.16, look["top_margin_px"]))
    assert "Math.min(job.height + (job.height + tall) / 2" in polish.MAC
    assert "2 * job.height - (job.top || 0)" in polish.MAC
    told = polish.make(paper(tmp_path / "other.mp4"), ASKED, DOC, tmp_path / "none", PLAIN)
    assert told["engine"] == PLAIN
    (plain_job,) = [json.loads(Path(c[-1]).read_text()) for c in tools.asked()
                    if c[0] == "osascript" and str(tmp_path / "none") in c[-1]]
    assert plain_job["top"] == pytest.approx(48 * 0.16)        # no where answer: today's 16 percent


# ── stand-ins for the programs ──────────────────────────────────────────────

#: A stand-in for every program. What it "makes" says its width, its height, its frames and whether
#: one can see through it. FAKE says what goes wrong, and with which program.
TOOLS = '''
import json, os, re, subprocess, sys, time
name, args, wrong = sys.argv[1], sys.argv[2:], os.environ.get("FAKE", "").split()
def text(path):
    return open(path, encoding="utf-8").read()
if name == "ffprobe":
    wide, high, frames, alpha = text(args[-1]).split()
    print(frames if "default=nk=1:nw=1" in args else json.dumps({"format": {"duration": 9}, "streams": [
        {"codec_type": "video", "width": int(wide), "height": int(high), "nb_read_packets": frames,
         "tags": {"alpha_mode": alpha}}]}))
    sys.exit()
if name == "npx":                                   # it knows one program and installs nothing
    if args[:2] != ["--no-install", os.environ["FAKE_NPX"]]:
        sys.exit("not here")
    name, args = args[1], args[2:]
if args == ["--version"]:
    print("1.2.3")
    sys.exit()
if args[-1] == "-filters":
    print(" T. " + os.environ.get("FAKE_FILTERS", "scale") + "  V->V  words")
    sys.exit()
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps([name] + args) + "\\n")
size, frames, outs = "64 48", None, [args[-1]]
if name == "hyperframes":
    page = text(os.path.join(args[1], "index.html"))
    frames = round(float(re.search('data-duration="([^"]+)"', page).group(1)) * 24)
    outs = [args[args.index("--output") + 1]]
elif name == "remotion":
    frames, outs = json.loads(re.search("const job = (.*);", text(args[1])).group(1))["durationInFrames"], [args[3]]
elif name == "osascript":
    outs = [p["file"] for p in json.loads(text(args[-1]))["pictures"]]
else:
    frames = int(args[args.index("-frames:v") + 1])
if "breaks:" + name in wrong:
    open(outs[0], "w").write("half")
    sys.exit("no " + name + " today")
if "killed:" + name in wrong:                       # its engine dies, and it goes on writing
    with open(outs[0], "w") as out:
        out.write("half")
        out.flush()
        while not os.path.exists(os.environ["FAKE_LOG"] + ".go"):
            time.sleep(0.02)
        out.write("garbage" * 9)
    open(os.environ["FAKE_LOG"] + ".over", "w").close()
    sys.exit()
if os.environ.get("FAKE_REAL") and name == "hyperframes":     # a real layer: red above, white below
    gone = bytes(4)
    top = (b"\\xff\\0\\0\\xff" * 16 + gone * 48) * 16 + gone * 64 * 32
    low = gone * 64 * 32 + (gone * 48 + b"\\xff" * 64) * 16
    told = subprocess.run([os.environ["FAKE_REAL"], "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba",
        "-s", "64x96", "-r", "24", "-i", "-", "-c:v", "libvpx-vp9", "-auto-alt-ref", "0", "-crf", "10", "-b:v", "0",
        "-pix_fmt", "yuv420p" if "opaque" in wrong else "yuva420p", *outs], input=(top + low) * frames)
    sys.exit(told.returncode)
for out in outs:
    open(out, "w").write("%s %s %d" % (size, frames, "opaque" not in wrong))
'''


class Tools:
    """A computer that has only these programs."""

    def __init__(self, folder, monkeypatch):
        self.bin, self.log = folder / "bin", folder / "fake.log"
        self.script = folder / "fake.py"
        self.script.write_text(TOOLS)
        self.bin.mkdir()
        for name, value in {"PATH": self.bin, "FAKE_LOG": self.log, "FAKE": "", "FAKE_NPX": "",
                            "FAKE_REAL": "", "FAKE_FILTERS": "scale"}.items():
            monkeypatch.setenv(name, str(value))
        self.install("ffmpeg", "ffprobe")
        monkeypatch.setattr(eyes, "FFMPEG", [str(self.bin / "ffmpeg")])
        monkeypatch.setattr(eyes, "FFPROBE", [str(self.bin / "ffprobe")])

    def install(self, *names):
        for name in names:
            file = self.bin / name
            file.write_text('#!/bin/sh\nexec "%s" "%s" %s "$@"\n' % (sys.executable, self.script, name))
            file.chmod(0o755)

    def asked(self):
        """The commands so far, without the questions."""
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def used(self):
        return [command[0] for command in self.asked()]


@pytest.fixture
def tools(tmp_path, monkeypatch):
    return Tools(tmp_path, monkeypatch)


def paper(path, frames=240):
    """A video only the stand-ins can read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("64 48 %d 0" % frames)
    return path


# ── one polish, with the stand-ins ──────────────────────────────────────────

DOC = {"words": [{"word": "hello", "start": 1.0, "end": 1.4, "line": 1},
                 {"word": "there", "start": 3.0, "end": 3.5, "line": 2}]}


def test_a_finished_polish_is_not_made_again(tools, tmp_path):
    tools.install(HYPERFRAMES)
    video, folder = paper(tmp_path / "join.mp4"), tmp_path / "made"

    def again(order=ASKED):
        before = len(tools.used())
        told = polish.make(video, order, DOC, folder, HYPERFRAMES)
        assert Path(told["file"]).is_file() and Path(told["captioned"]).is_file()
        return tools.used()[before:]

    assert again() == [HYPERFRAMES, "ffmpeg", "ffmpeg"]
    assert again() == []
    (folder / "captioned.mp4").unlink()            # stopped before the last step
    assert again() == ["ffmpeg"]
    video.write_text("64  48 240 0")               # the join was made again
    assert again() == ["ffmpeg", "ffmpeg"]
    assert again(dict(ASKED, title="Another")) == [HYPERFRAMES, "ffmpeg", "ffmpeg"]
    assert again(dict(ASKED, title="Another")) == []
    assert not [p.name for p in folder.iterdir() if p.name.startswith((".", "dsaf"))]


@pytest.mark.parametrize("program", [HYPERFRAMES, "ffmpeg"])
def test_a_killed_engine_and_its_program_can_not_spoil_the_next_polish(tools, tmp_path, program):
    tools.install(HYPERFRAMES)
    video, folder = paper(tmp_path / "join.mp4"), tmp_path / "made"
    child = subprocess.Popen([sys.executable, "-c", (
        "import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1])\n"
        "from engine import eyes, polish\n"
        "eyes.FFMPEG, eyes.FFPROBE = [sys.argv[2] + '/ffmpeg'], [sys.argv[2] + '/ffprobe']\n"
        "polish.make(Path(sys.argv[3]), *json.loads(sys.argv[4]), Path(sys.argv[5]), 'hyperframes')"),
        str(CORE), str(tools.bin), str(video), json.dumps([ASKED, DOC]), str(folder)],
        env=dict(os.environ, FAKE="killed:" + program))
    half = folder / (".layer.webm" if program == HYPERFRAMES else ".video.mp4")

    def wait(done):
        until = time.monotonic() + 30
        while not done():
            assert time.monotonic() < until
            time.sleep(0.02)

    try:
        wait(lambda: half.exists() and half.read_text() == "half")
        child.send_signal(signal.SIGKILL)
        child.wait()
        assert not list(folder.glob("[!.]*.mp4"))                          # nothing that looks finished
        told = polish.make(video, ASKED, DOC, folder, HYPERFRAMES)     # the old program still runs
    finally:
        (tmp_path / "fake.log.go").touch()
    wait((tmp_path / "fake.log.over").exists)                          # and now it is over
    assert [Path(told[name]).read_text() for name in ("file", "captioned")] == ["64 48 240 1"] * 2
    assert not half.exists() and not list(folder.glob("dsaf*"))        # and no folder of a browser
    assert tools.used().count(HYPERFRAMES) == (2 if program == HYPERFRAMES else 1)


@pytest.mark.parametrize("wrong,why", [
    ("opaque", "alpha: {'alpha_mode': '0'}"), ("breaks:hyperframes", "no hyperframes today"),
    ("breaks:ffmpeg", "no ffmpeg today")])
def test_a_program_that_goes_wrong_leaves_no_video(tools, tmp_path, monkeypatch, wrong, why):
    tools.install(HYPERFRAMES)
    monkeypatch.setenv("FAKE", wrong)
    with pytest.raises((RuntimeError, ValueError), match=re.escape(why)):
        polish.make(paper(tmp_path / "join.mp4"), ASKED, DOC, tmp_path / "made", HYPERFRAMES)
    assert not list((tmp_path / "made").glob("[!.]*.mp4"))


@pytest.mark.parametrize("doc", [None, {}, {"words": []}])
def test_no_word_times_is_no_captions_and_never_a_stop(tools, tmp_path, doc):
    tools.install(HYPERFRAMES)
    video = paper(tmp_path / "join.mp4")
    told = polish.make(video, ASKED, doc, tmp_path / "made", HYPERFRAMES)
    assert (told["captions"], told["captioned"], told["engine"]) == (0, None, HYPERFRAMES)
    assert Path(told["file"]).name == "video.mp4" and tools.used() == [HYPERFRAMES, "ffmpeg"]
    told = polish.make(video, {}, doc, tmp_path / "none", HYPERFRAMES)     # and nothing at all to say
    assert (told["file"], told["engine"], told["says"]) == (str(video), None, None)
    assert len(tools.used()) == 2


def test_the_mac_draws_one_picture_for_every_change_on_the_screen(tools, tmp_path):
    """And the pictures follow the words too (R-JOIN-4), however many go in at once."""
    tools.install("osascript")
    doc, folder = song_words(), tmp_path / "made"
    told = polish.make(paper(tmp_path / "join.mp4", 2160), {}, doc, folder, PLAIN)
    jobs = [c for c in tools.used() if c == "osascript"]
    shown, at, texts = [], 0.0, {}
    for name in (folder / "pictures").glob("*.png"):
        assert name.read_text().startswith("64 48")
    order = re.findall(r"file (\S+)\nduration (\S+)", (folder / "pictures" / "order.txt").read_text())
    on = {(round(t["start"] * 24), round(t["end"] * 24)): t for t in polish.screen({}, doc, 90, 64, 48)}
    for name, long in order:
        frame = round(at * 24)
        texts.setdefault(name, set()).add(tuple(
            t["lines"][0]["text"] for (a, b), t in on.items() if a <= frame < b))
        shown += [(at, t["lines"][0]["text"]) for (a, _), t in on.items() if a == frame]
        at += float(long)
    assert at == pytest.approx(90, abs=0.01) and all(len(said) == 1 for said in texts.values())
    assert off_beat(shown, doc["words"]) == [] and told["captions"] == len(shown)
    assert len(jobs) == -(-len(texts) // polish.PICTURES_A_GO) > 1
    assert (told["engine"], told["says"]) == (PLAIN, SAYS["plain"])


@pytest.mark.parametrize("have,filters", [([], "ass"), (["osascript"], "scale"), ([], "scale")])
def test_a_title_alone_is_not_drawn_the_plain_way_and_the_line_says_so(
        tools, tmp_path, monkeypatch, have, filters):
    tools.install(*have)
    monkeypatch.setenv("FAKE_FILTERS", filters)
    title = [{"role": polish.TITLE, "start": 0, "end": 3, "lines": [{"text": "Rise", "size": 9}]}]
    monkeypatch.setattr(polish, "screen", lambda *asked: title)
    video = paper(tmp_path / "join.mp4")
    told = polish.make(video, ASKED, DOC, tmp_path / "made", PLAIN)
    assert (told["file"], told["captioned"], told["engine"]) == (str(video), None, None)
    assert told["says"] == SAYS["bare"] and tools.used() == []


def test_the_line_for_the_client_comes_from_the_shared_file(tools, tmp_path, monkeypatch):
    from intake_preflight import factory
    monkeypatch.setenv("FAKE_FILTERS", "ass")
    doc, video = factory.client_messages_doc(), paper(tmp_path / "join.mp4")
    for theirs in ("Theirs.", None):               # with no such message the video is made all the same
        doc["messages"]["polish-plain"]["what_went_wrong"] = theirs
        monkeypatch.setattr(factory, "client_messages_doc", lambda: doc)
        told = polish.make(video, ASKED, DOC, tmp_path / "made", PLAIN)
        assert told["engine"] == PLAIN and Path(told["captioned"]).is_file()
        assert told["says"] == (theirs or "Something went wrong that we have not seen before.")


# ── the engine's turn ───────────────────────────────────────────────────────

class Studio:
    """A real run on the real engine. Everything up to the join is done at once, on paper."""

    def __init__(self, folder, monkeypatch, doc=DOC, **order):
        monkeypatch.setenv("OPENCLAW_HOME", str(folder))
        self.folder, self.now = (folder / "drama-runs" / "run").resolve(), 1e9
        run = planner.plan(self.folder, dict(ORDER, **ASKED, **order), self.clock)
        run.decision("song-choice", status="answered", answer="Song 1")
        self.video = paper(self.folder / "made" / "join" / "video.mp4", 2160)
        if doc is not None:
            (self.folder / "sound").mkdir()
            (self.folder / "sound" / "words.json").write_text(json.dumps(doc))

        def everyone_else(run):
            for item in list(run.items.values()):
                if item["id"].startswith("polish"):
                    continue
                if item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
                    run.move(item["id"], "writing")
                    run.land(item["id"])
                elif item["status"] == "ready":
                    paid = item["kind"] not in ("cut", "join")
                    run.land(item["id"], file=self.video if item["kind"] == "join" else None,
                             **({"job": {"task_id": "job-" + item["id"]}} if paid else {}))
            return False

        # in the engine's own order: meter.py has had its turn when polish.py gets one
        real = [work for work in ledger._workers() if work in (join.work, meter.work, polish.work)]
        assert len(real) == 3
        monkeypatch.setattr(ledger, "_workers", lambda: [everyone_else, *real])

    def clock(self):
        return self.now

    def engine(self):
        until = time.monotonic() + 60              # a polish that keeps failing fast fails the test

        def beat(seconds):
            assert time.monotonic() < until, "the engine kept the polish going"
            time.sleep(0.01)

        told = ledger.engine(self.clock, sleep=beat)
        assert not any("error" in t for t in told.values()), told
        return ledger.Ledger(self.folder)

    def lock(self):
        return json.loads((self.folder / "run.lock.json").read_text())


def test_the_engine_runs_this_part():
    assert "engine.polish" in [work.__module__ for work in ledger._workers()]


@pytest.mark.parametrize("have,filters,lock,drawn,used", [
    ([HYPERFRAMES, REMOTION], "ass", HYPERFRAMES, HYPERFRAMES, [HYPERFRAMES, "ffmpeg", "ffmpeg"]),
    (["npx"], "ass", HYPERFRAMES, HYPERFRAMES, [HYPERFRAMES, "ffmpeg", "ffmpeg"]),
    ([REMOTION], "ass", REMOTION, REMOTION, [REMOTION, "ffmpeg", "ffmpeg"]),
    ([], "ass", PLAIN, PLAIN, ["ffmpeg", "ffmpeg"]),
    (["osascript"], "scale", PLAIN, PLAIN, ["osascript", "ffmpeg", "ffmpeg", "ffmpeg"]),
    ([], "scale", PLAIN, None, [])],
    ids=["hyperframes", "hyperframes from npx", "remotion", "neither", "neither, on a Mac", "nothing"])
def test_r_join_3_the_run_lock_names_what_does_the_polish_and_the_run_always_delivers(
        tools, tmp_path, monkeypatch, have, filters, lock, drawn, used):
    tools.install(*have)
    monkeypatch.setenv("FAKE_NPX", HYPERFRAMES)
    monkeypatch.setenv("FAKE_FILTERS", filters)
    studio = Studio(tmp_path, monkeypatch)
    run = studio.engine()
    item = run.items["polish"]
    assert run.finished() and item["error"] is None
    assert studio.lock()["compose_engine"] == lock and tools.used() == used
    assert (item["engine"], item["captions"]) == (drawn, 2)
    made = studio.folder / "made" / "polish"
    if drawn:
        assert (item["file"], item["captioned"]) == (str(made / "video.mp4"), str(made / "captioned.mp4"))
        assert Path(item["file"]).read_text().split()[2] == "2160"     # as long as the join
    else:
        assert (item["file"], item["captioned"]) == (str(studio.video), None)
    if lock == PLAIN:                              # the client is told in one line
        assert item["says"] == SAYS["plain" if drawn else "bare"]
    else:
        assert item["says"] is None


@pytest.mark.parametrize("video", ["music", "tv"])
def test_a_polish_is_on_the_list_before_its_join_is_over(tools, tmp_path, monkeypatch, video):
    """Or the engine calls the run finished and looks away. And join.py does not take it."""
    tools.install(HYPERFRAMES)
    studio = Studio(tmp_path, monkeypatch, doc=tv_words() if video == "tv" else DOC, video=video)
    run = studio.engine()
    lines = [json.loads(x) for x in (studio.folder / ledger.LEDGER).read_text().splitlines()]
    added = next(n for n, x in enumerate(lines) if x["event"] == "add" and x["items"][0]["id"] == "polish")
    over = next(n for n, x in enumerate(lines) if (x.get("item"), x.get("to")) == ("join", "done"))
    assert added < over and run.finished()
    item = run.items["polish"]
    assert (item["kind"], item["waits_for"], item["counted"]) == ("cut", ["join"], False)
    assert item["engine"] == HYPERFRAMES and item["captions"] > 1
    before = len(tools.used())
    assert studio.engine().finished() and len(tools.used()) == before


@pytest.mark.parametrize("have", [[HYPERFRAMES], ["osascript"]], ids=["hyperframes", "neither"])
def test_a_run_with_no_word_file_is_polished_too(tools, tmp_path, monkeypatch, have):
    tools.install(*have)
    run = Studio(tmp_path, monkeypatch, doc=None).engine()
    item = run.items["polish"]
    assert run.finished() and (item["captions"], item["captioned"]) == (0, None)
    assert "caption" not in (item["says"] or "").lower()               # it has none, so it names none


def test_a_join_that_is_made_again_is_polished_again_by_the_same_renderer(tools, tmp_path, monkeypatch):
    """What a change after the delivery does (deliver.py): both items go back in one line. A
    renderer that broke for the first video is asked again for the next one."""
    tools.install(HYPERFRAMES, "osascript")
    monkeypatch.setenv("FAKE", "breaks:hyperframes")
    studio = Studio(tmp_path, monkeypatch)
    run = studio.engine()
    while not run.finished():
        studio.now += ledger.REST_S
        run = studio.engine()
    assert run.items["polish"]["engine"] == PLAIN
    monkeypatch.setenv("FAKE", "")
    ledger.open_run(studio.folder)
    run._write([{"event": "add", "items": [
        dict(run.items[name], status="todo") for name in ("join", "polish")]}])
    paper(studio.video, 2400)                      # the new video is longer
    item = studio.engine().items["polish"]
    assert (item["status"], item["engine"], item["says"]) == ("done", HYPERFRAMES, None)
    assert Path(item["file"]).read_text().split()[2] == "2400"


@pytest.mark.parametrize("wrong,ends", [
    ("breaks:hyperframes", PLAIN), ("opaque", PLAIN), ("breaks:hyperframes breaks:osascript", None)])
def test_a_renderer_that_breaks_never_stops_the_run(tools, tmp_path, monkeypatch, wrong, ends):
    tools.install(HYPERFRAMES, REMOTION, "osascript")
    monkeypatch.setenv("FAKE", wrong)
    studio, tries = Studio(tmp_path, monkeypatch), 0
    run = studio.engine()
    while not run.finished():
        tries += 1
        item, before = run.items["polish"], len(tools.used())
        assert (item["status"], item["failed"]) == ("ready", tries) and item["error"]
        assert item["again_at"] == studio.now + ledger.REST_S
        studio.engine()
        assert len(tools.used()) == before and tries < 9               # a minute's rest first
        studio.now += ledger.REST_S
        run = studio.engine()
    item = run.items["polish"]
    assert tries == (polish.TRIES if ends else 2 * polish.TRIES) and item["error"] is None
    assert item["engine"] == ends and Path(item["file"]).is_file() and item["says"]
    assert REMOTION not in tools.used()            # the lock's one engine, and then the plain way
    assert studio.lock()["compose_engine"] == HYPERFRAMES


# ── with the real FFmpeg ────────────────────────────────────────────────────

def ffmpeg(*args):
    return subprocess.run([FFMPEG, "-v", "error", "-y", *map(str, args)], check=True, timeout=120,
                          stdout=subprocess.PIPE).stdout


def film(path, seconds, wide, high):
    """A grey video with a sound, as a join leaves it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", "color=c=0x606060:s=%dx%d:r=24:d=%s" % (wide, high, seconds),
           "-f", "lavfi", "-i", "sine=f=440:r=48000:d=%s" % seconds, "-c:v", "libx264", "-pix_fmt",
           "yuv420p", "-c:a", "aac", "-ac", "2", "-frames:v", round(seconds * 24), path)
    return path


def pictures(video, wide, high):
    """Every picture, as bytes of (red, green, blue)."""
    raw = ffmpeg("-i", video, "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    assert len(raw) % (wide * high * 3) == 0
    return [raw[at:at + wide * high * 3] for at in range(0, len(raw), wide * high * 3)]


def sound(video):
    """The sound's own packets, as they are in the file."""
    return ffmpeg("-i", video, "-map", "0:a:0", "-c:a", "copy", "-f", "md5", "-")


@pytest.fixture
def real(tmp_path, monkeypatch):
    monkeypatch.setattr(eyes, "FFMPEG", [FFMPEG])
    monkeypatch.setattr(eyes, "FFPROBE", [FFPROBE])
    return tmp_path / "it's a: [folder], 100% {x};"


@needs_ffmpeg
def test_a_real_layer_goes_on_the_video_and_nothing_else_changes(tools, real, monkeypatch):
    """The top half of the layer is on both videos, the bottom half on the captioned one only."""
    tools.install(HYPERFRAMES)
    monkeypatch.setenv("FAKE_REAL", FFMPEG)
    monkeypatch.setattr(eyes, "FFMPEG", [FFMPEG])
    monkeypatch.setattr(eyes, "FFPROBE", [FFPROBE])
    video = film(real / "join.mp4", 2, 64, 48)
    told = polish.make(video, dict(ASKED, title=AWKWARD), DOC, real / "made", HYPERFRAMES)

    def colour(picture, across, down):
        at = 3 * (down * 64 + across)
        return "".join("#" if part > 200 else "." if part < 60 else "-" for part in picture[at:at + 3])

    for name, low in (("file", "---"), ("captioned", "###")):
        seen = pictures(told[name], 64, 48)
        assert len(seen) == 48                                         # to the frame
        assert {(colour(p, 8, 8), colour(p, 56, 40), colour(p, 32, 24)) for p in seen} == {
            ("#..", low, "---")}
        assert sound(told[name]) == sound(video)                       # bit for bit
    monkeypatch.setenv("FAKE", "opaque")           # one that hides the video is not used
    with pytest.raises(ValueError, match="alpha"):
        polish.make(video, ASKED, DOC, real / "other", HYPERFRAMES)
    ffmpeg("-i", video, "-c:v", "copy", "-c:a", "aac", real / "again.mp4")
    assert sound(real / "again.mp4") != sound(video)                   # so the check can fail


@needs_ffmpeg
def test_r_join_3_and_4_the_plain_words_are_really_there(real):
    """With no renderer: a white box with words on the frame of its first word, in the middle and
    clear of the bottom, then a dark end card. The names and the words are awkward."""
    if not has_filter("ass", FFMPEG) and not shutil.which("osascript"):
        pytest.skip("nothing here can draw words")
    wide, high = 270, 480
    video = film(real / "join.mp4", 6, wide, high)
    doc = {"words": [{"word": "\"100%:", "start": 1.0, "end": 1.4, "line": 1},
                     {"word": "{\\b1}it's", "start": 2.0, "end": 2.4, "line": 2}]}
    told = polish.make(video, dict(ASKED, title=AWKWARD), doc, real / "made", PLAIN)
    assert (told["engine"], told["captions"]) == (PLAIN, 2) and told["says"]

    def white(picture):
        """[(across, down)] of the white points."""
        return [(at // 3 % wide, at // 3 // wide) for at in range(0, len(picture), 3)
                if min(picture[at:at + 3]) > 235]

    seen = {name: pictures(told[name], wide, high) for name in ("file", "captioned")}
    assert [len(p) for p in seen.values()] == [144, 144]
    assert sound(told["file"]) == sound(told["captioned"]) == sound(video)
    boxes = [white(picture) for picture in seen["captioned"][:72]]     # the end card is on from 3 s
    there = [n for n, box in enumerate(boxes) if len(box) > 200]
    starts = [n for n in there if n - 1 not in there]
    assert len(starts) == 2 and all(abs(n - 24 * s) <= 0.15 * 24 for n, s in zip(starts, (1, 2)))
    for n in (there[0] + 3, there[-1] - 3):
        across, down = zip(*boxes[n])
        assert abs((min(across) + max(across)) / 2 - wide / 2) < wide * 0.03
        assert high * 0.5 < min(down) and max(down) < high * 0.8       # clear of an app's buttons
        assert any(sum(seen["captioned"][n][3 * (y * wide + x):][:3]) < 200     # black words in it
                   for x, y in zip(range(min(across), max(across)), [sum(down) // len(down)] * wide))
    assert not any(white(picture) for picture in seen["file"][:70])
    for name in seen:
        assert max(seen[name][60][:3]) > 80 > max(seen[name][100][:3])     # darker behind the card
        assert len(white(seen[name][100])) > 50                        # and white words on it


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-rs"]))
