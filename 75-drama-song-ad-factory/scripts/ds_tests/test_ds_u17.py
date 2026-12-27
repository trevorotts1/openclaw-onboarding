#!/usr/bin/env python3
"""U17: the new questions file - 16 questions plus 2 that only show when needed.

Covers R-INT-1 to R-INT-5, R-INT-10, R-INT-11 and T04-01 to T04-04, T04-09 to
T04-11. Every check runs on a clean install: a fresh scratch folder holding a
copy of the skill's one questions file and the card reader that reads it.

The last part runs a client's chat the way QUICKSTART.md shows it, through
``factory.py card`` and ``factory.py answer``, on a copy of the whole skill: with
``engine_enabled`` on the chat is asked from questions.json, and with it off
(today's state) it keeps today's card, whose answers today's flow reads. There the
client's own plan (R-INT-10, T04-23) is looked for on the computer itself: the shipped
model list hides it, and a planted complete entry with the plan's key shows it. What this
cannot prove: a real plan, whose entry is not complete yet, making a real video.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u17.py
No network, no key, no spend; writes only in pytest's own temp folder.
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
import contextlib
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
QUESTIONS = SKILL / "mini-app" / "ui" / "questions.json"
CORE = SKILL / "scripts" / "core"
MODULE = CORE / "choice_card" / "intake_card" / "questionnaire.py"
LIST67 = SKILLS / "67-kie-video" / "models.json"

REL_Q = Path("75-drama-song-ad-factory/mini-app/ui/questions.json")
REL_M = Path("75-drama-song-ad-factory/scripts/core/choice_card/intake_card/questionnaire.py")
REL_LIST = Path("67-kie-video/models.json")

KIND_REPLY = "This one needs your words. One sentence is enough."
PAGE = {"page": {"audience": "Moms who want to start a business from home.",
                 "action": "Buy now", "has_price": True}}
OFFER_WITH_LINK = "My course, https://example.com/course"
OPENROUTER_TIP = ("Tip: adding OpenRouter makes the writing much faster. "
                  "Your video will still be made without it.")

_LOADED = []


def _load(skill):
    spec = importlib.util.spec_from_file_location(
        "ds_u17_card_%d" % (len(_LOADED) + 1),
        skill / "scripts" / "core" / "choice_card" / "intake_card" / "questionnaire.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _LOADED.append(mod)
    return mod


def _install(tmp_path):
    """A clean install: the one questions file, the card reader and the model list."""
    skills = tmp_path / "skills"
    for rel, src in ((REL_Q, QUESTIONS), (REL_M, MODULE), (REL_LIST, LIST67)):
        dest = skills / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dest)
    return skills / "75-drama-song-ad-factory"


@pytest.fixture
def install(tmp_path):
    skill = _install(tmp_path)
    return skill, _load(skill)


def _doc(skill):
    return json.loads((skill / "mini-app" / "ui" / "questions.json").read_text(encoding="utf-8"))


def _walk(mod, overrides=None, profile=None, context=PAGE, quick_test=None):
    """Walk the whole card reply by reply; return (state, asked ids, replies, messages).

    Detail replies (story, rows, voices, quick test) are part of their
    question: they are answered with "skip" unless overridden by their full
    id, and they never add to the asked count."""
    overrides = dict(overrides or {})
    replies, asked, messages = [], [], []
    for _ in range(80):
        st = mod.conversation(replies, context=context, profile=profile or {},
                              quick_test=quick_test)
        messages.append(st["message"])
        if st["outcome"] in ("started", "waiting_permission"):
            return st, asked, replies, messages
        if st["outcome"] == "recap":
            replies.append("lock it in")
            continue
        if st["outcome"] in ("needs_words", "unclear"):
            raise AssertionError("refusal at %r: %s" % (replies[-1:], st["message"]))
        nxt = st["next"]
        if nxt is None:
            replies.append("lock it in")
            continue
        if ":" in nxt:
            replies.append(str(overrides.get(nxt, "skip")))
            continue
        if nxt in overrides:
            reply = str(overrides[nxt])
        elif nxt == "offer":
            reply = OFFER_WITH_LINK
        elif nxt == "permission":
            reply = "yes"
        else:
            reply = "recommended"
        replies.append(reply)
        asked.append(nxt)
    raise AssertionError("the card did not finish")


def _choice_data(doc, qid):
    return next(q for q in doc["questions"] if q["id"] == qid)


def _options(q, answers=None):
    mod_opts = list(q.get("options") or [])
    if q["id"] in ("sound", "voice"):
        kind = "tv" if (answers or {}).get("video_kind", {}).get("n") == 2 else "music"
        if kind == "tv":
            return list(q["variants"]["tv"]["options"])
    return mod_opts


def _plain_words():
    """The plain-word list for questions shorter than 8 words (R-ERR-2)."""
    return set("""
        a an and are at be best big buy call can come do does for from get go
        good have how i in is it join let like list long make me my next no
        not now of on one or our out people pick please say see short so song
        start story that the their them then they thing this to us use video
        want watch we what when where which who why wide will with woman word
        words yes you your tall another both kind look much many main
        characters minute minutes seconds sound voice quality checkpoints
        permission where run promoting link audience action end screen video
        good like look long make music play sing star story tall video wide
        """.split())


def _syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def _fk_grade(text):
    words = re.findall(r"[A-Za-z0-9']+", text)
    sents = [s for s in re.split(r"[.!?]+", text) if s.strip()]
    if not words:
        return 0.0
    syl = sum(_syllables(w) for w in words)
    return 0.39 * (len(words) / max(1, len(sents))) + 11.8 * (syl / len(words)) - 15.59


def plain_word_problems(doc):
    """R-INT-3 / T04-03: word counts, banned words and tool names in the open."""
    banned = ("agnes", "builder", "checker", "kie", "registry", "gate")
    tool_names = ("happywan", "minimax", "seedance", "veo", "nano banana", "gpt image",
                  "openrouter", "deepseek", "suno", "kling", "elevenlabs")
    model_id = re.compile(r"\b[a-z0-9]+-[a-z0-9.-]+/[a-z0-9.-]+\b")
    bad = []

    def scan(qid, where, text):
        if not isinstance(text, str):
            return
        low = text.lower()
        for word in banned:
            if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(word), low):
                bad.append("%s %s: banned word %r in %r" % (qid, where, word, text))
        for name in tool_names:
            if name in low:
                bad.append("%s %s: tool name %r is outside Which tools?: %r" % (qid, where, name, text))
        if model_id.search(low):
            bad.append("%s %s: model id in %r" % (qid, where, text))

    for q in doc["questions"]:
        qid = q["id"]
        for field in ("title", "question", "why"):
            text = q.get(field) or ""
            if len(re.findall(r"\S+", text)) > 30:
                bad.append("%s %s: over 30 words: %r" % (qid, field, text))
            scan(qid, field, text)
        for field in ("hint", "placeholder", "example"):
            scan(qid, field, q.get(field) or "")
        for note in q.get("notes") or []:
            if len(re.findall(r"\S+", note)) > 30:
                bad.append("%s note: over 30 words: %r" % (qid, note))
            scan(qid, "note", note)
        for holder_name in ("story_detail", "rows_detail", "voices_detail"):
            holder = q.get(holder_name) or {}
            for field in ("question", "name_question", "about_question", "help", "too_long"):
                text = holder.get(field) or ""
                if text and len(re.findall(r"\S+", text)) > 30:
                    bad.append("%s %s: over 30 words: %r" % (qid, holder_name, text))
                scan(qid, "%s %s" % (holder_name, field), text)
        quick = q.get("quick_test") or {}
        for field in ("question", "help", "size_question"):
            text = quick.get(field) or ""
            if text and len(re.findall(r"\S+", text)) > 30:
                bad.append("%s quick_test: over 30 words: %r" % (qid, text))
            scan(qid, "quick_test %s" % field, text)
        lists = [("option", q.get("options") or [])]
        for vname, v in (q.get("variants") or {}).items():
            lists.append(("variant %s option" % vname, v.get("options") or []))
            scan(qid, "variant %s question" % vname, v.get("question") or "")
        if q.get("show_all"):
            lists.append(("show all option", q["show_all"].get("options") or []))
        for where, opts in lists:
            for n, o in enumerate(opts, 1):
                text = o.get("text") or ""
                detail = o.get("detail") or ""
                if len(re.findall(r"\S+", text)) > 12:
                    bad.append("%s %s %d: choice over 12 words: %r" % (qid, where, n, text))
                if len(re.findall(r"\S+", detail)) > 12:
                    bad.append("%s %s %d: detail over 12 words: %r" % (qid, where, n, detail))
                scan(qid, "%s %d" % (where, n), text)
                scan(qid, "%s %d detail" % (where, n), detail)
    return bad


def flc_problems(doc):
    """T04-04: every question reads at grade 5.0 or lower, or uses plain words."""
    plain = _plain_words()
    bad = []
    for q in doc["questions"]:
        texts = [q["question"]]
        for v in (q.get("variants") or {}).values():
            if v.get("question"):
                texts.append(v["question"])
        for holder_name in ("story_detail", "rows_detail", "voices_detail"):
            holder = q.get(holder_name) or {}
            for field in ("question", "name_question", "about_question", "help", "too_long"):
                text = holder.get(field)
                if text:
                    texts.append(text.replace("%d", "1").replace("%s", "Maya"))
        quick = q.get("quick_test") or {}
        for field in ("question", "help", "size_question"):
            if quick.get(field):
                texts.append(quick[field])
        for text in texts:
            words = re.findall(r"[A-Za-z0-9']+", text)
            if len(words) < 8:
                unknown = [w.lower() for w in words if w.lower() not in plain]
                if unknown:
                    bad.append("%s: short question uses plain-list misses %s: %r"
                               % (q["id"], unknown, text))
            else:
                grade = _fk_grade(text)
                if grade > 5.0:
                    bad.append("%s: grade %.2f: %r" % (q["id"], grade, text))
    return bad


def q7_upload_problems(doc):
    """T04-11: the logo/product upload box shows on question 7 for all choices."""
    q = _choice_data(doc, "who_stars")
    up = q.get("upload") or {}
    star = q.get("star_upload") or {}
    bad = []
    if not up:
        bad.append("question 7 has no logo or product upload box")
    else:
        if not up.get("shows_for_all_options"):
            bad.append("the logo upload box is not shown for all three choices")
        if up.get("shows_for_options") is not None:
            bad.append("the logo upload box is limited to some choices")
        if not any(word in (up.get("label") or "").lower() for word in ("logo", "product")):
            bad.append("the upload label does not name a logo or product photo")
    if len(q.get("options") or []) != 3:
        bad.append("question 7 does not carry its three choices")
    if star.get("shows_for_options") != [2, 3]:
        bad.append("the star photo box must open for choices 2 and 3 only")
    return bad


def length_recommendation_problems(doc):
    """T04-10: question 11 recommends Tall up to 2 minutes, Wide at 3 and 5."""
    q = _choice_data(doc, "shape")
    table = q.get("recommended_by_length_s") or {}
    want = {"60": 1, "90": 1, "120": 1, "180": 2, "300": 2}
    return ["length %s recommends option %r, want %r" % (k, table.get(k), v)
            for k, v in want.items() if table.get(k) != v]


# ── R-INT-1 / T04-02: 16 questions plus 2 that only show when needed ─────────
def test_u17_a1_r_int_1_t04_02_every_path_asks_16_to_18(install):
    skill, mod = install
    doc = _doc(skill)
    main = [q for q in doc["questions"] if not q.get("extra")]
    extras = [q for q in doc["questions"] if q.get("extra")]
    assert len(main) == 16 and len(extras) == 2
    assert [len([q for q in main if q["part"] == p]) for p in (1, 2, 3, 4)] == [5, 4, 4, 3]
    assert sorted(q["id"] for q in extras) == ["permission", "where"]
    assert doc["question_count"] == 18 and doc["main_question_count"] == 16

    counts = {}
    for story in range(1, 6):
        for star in range(1, 4):
            for shape in range(1, 4):
                st, asked, _, _ = _walk(mod, {"story_source": story, "who_stars": star,
                                              "shape": shape})
                assert st["outcome"] == "started" and st["started"] is True
                perm_needed = story == 3 or star == 3
                where_needed = shape in (1, 3)
                expected = 16 + int(perm_needed) + int(where_needed)
                assert len(asked) == expected, (story, star, shape, len(asked), expected)
                assert ("permission" in asked) is perm_needed, (story, star, shape)
                assert ("where" in asked) is where_needed, (story, star, shape)
                assert [q for q in asked if q in ("video_kind", "offer", "link", "audience",
                                                  "action", "story_source", "who_stars",
                                                  "characters", "look", "length", "shape",
                                                  "sound", "voice", "quality", "checkpoints",
                                                  "deliverables")] == [
                    q["id"] for q in main], (story, star, shape)
                counts[(story, star, shape)] = len(asked)
    assert min(counts.values()) == 16 and max(counts.values()) == 18
    # the shortest path is a wide video with made-up characters; the longest
    # uses a client's story (or someone else's face) and a tall or both shape
    assert counts[(1, 1, 2)] == 16
    assert counts[(3, 1, 1)] == 18 and counts[(1, 3, 1)] == 18 and counts[(3, 3, 3)] == 18
    # planted: a missing shows_when makes the count leave 16..18
    bad = copy.deepcopy(doc)
    _choice_data(bad, "where")["shows_when"] = {}
    q = mod.Questionnaire(bad)
    assert q.total({"shape": {"n": 2}}) == 17      # Where shows for a wide video now


# ── R-INT-2: every choice has a recommended answer stored as data ────────────
def test_u17_a2_r_int_2_recommended_answers_and_kind_reply(install):
    skill, mod = install
    doc = _doc(skill)
    q = mod.Questionnaire(doc)
    base = {"offer": {"text": OFFER_WITH_LINK, "address": "https://example.com/course"},
            "length": {"n": 1, "seconds": 60}}
    for item in doc["questions"]:
        if item["kind"] not in ("choice", "upload"):
            continue
        opts = item["options"]
        stored = [i for i, o in enumerate(opts, 1) if o.get("recommended")]
        if item["id"] == "permission":
            assert stored == [] and item.get("no_recommended_answer") is True
            assert q.recommended_answer(item, base, PAGE) is None
        elif item["id"] in ("shape", "sound", "voice"):
            assert item.get("recommended_from") and len(stored) == 1, item["id"]
            assert q.recommended_answer(item, base, PAGE) is not None, item["id"]
        else:
            assert stored == [stored[0]] and len(stored) == 1, (item["id"], stored)
            assert q.recommended_answer(item, base, PAGE) is not None, item["id"]
    # exactly three questions have no recommended answer: 2, 4 without a link, Permission
    no_rec = []
    for item in doc["questions"]:
        if item["kind"] == "text" and item["id"] in ("offer", "audience"):
            no_rec.append((item["id"], q.recommended_answer(item, {}, PAGE) is None))
        if item["id"] == "permission":
            no_rec.append((item["id"], q.recommended_answer(item, base, PAGE) is None))
    assert sorted(no_rec) == [("audience", True), ("offer", True), ("permission", True)]
    assert q.recommended_answer(_choice_data(doc, "audience"),
                                {"offer": {"text": "My course", "value": "My course"}},
                                PAGE) is None
    assert q.recommended_answer(_choice_data(doc, "audience"),
                                {"offer": {**base["offer"]}}, PAGE)["text"] == PAGE["page"]["audience"]

    # every choice question accepts "recommended" in chat; Permission gets the kind reply
    answers = {}
    for item in doc["questions"]:
        if item["kind"] not in ("choice", "upload"):
            continue
        ans = q.parse(item, "recommended", answers, PAGE)
        if item["id"] == "permission":
            assert ans == {"error": KIND_REPLY, "code": "NEEDS_WORDS", "exit": 2,
                           "id": "permission"}, ans
        else:
            assert ans and ans.get("n") and "error" not in ans, (item["id"], ans)
            answers[item["id"]] = ans
    assert len(q.path(answers)) >= 16


# ── R-INT-3 / T04-03: plain words, 30 and 12 limits, no banned word ──────────
def test_u17_a3_r_int_3_t04_03_plain_words_scan_and_planted_agnes(install):
    skill, mod = install
    doc = _doc(skill)
    assert plain_word_problems(doc) == []
    # Which tools? is where tool names live; every other field stays clean
    tools = json.dumps(_choice_data(doc, "quality")["which_tools"])
    assert "HappyWan" in tools and "OpenRouter" in tools and "GPT Image 2.6" in tools
    # planted: "Agnes" in a question turns the scan red
    planted = copy.deepcopy(doc)
    _choice_data(planted, "video_kind")["question"] = "What kind of video does Agnes want?"
    found = plain_word_problems(planted)
    assert found and any("agnes" in line.lower() for line in found), found
    # planted: an over-long question and an over-long choice each go red
    planted = copy.deepcopy(doc)
    _choice_data(planted, "video_kind")["question"] = "word " * 31
    assert any("over 30 words" in line for line in plain_word_problems(planted))
    planted = copy.deepcopy(doc)
    _choice_data(planted, "video_kind")["options"][0]["text"] = "word " * 13
    assert any("choice over 12 words" in line for line in plain_word_problems(planted))
    # planted: a tool name in the open (not behind Which tools?) goes red
    planted = copy.deepcopy(doc)
    _choice_data(planted, "quality")["options"][0]["detail"] = "Made by HappyWan."
    assert any("tool name" in line for line in plain_word_problems(planted))


# ── R-INT-4: the count never changes (down) and changes at most twice ────────
def _displayed_totals(mod, replies, profile=None):
    totals = []
    st = mod.conversation([], context=PAGE, profile=profile or {})
    m = re.search(r"Question (\d+) of (\d+)", st["message"])
    if m:
        totals.append(int(m.group(2)))
    for i in range(1, len(replies) + 1):
        st = mod.conversation(replies[:i], context=PAGE, profile=profile or {})
        m = re.search(r"Question (\d+) of (\d+)", st["message"])
        if m:
            totals.append(int(m.group(2)))
    return totals


def test_u17_a4_r_int_4_the_count_never_goes_down_and_changes_at_most_twice(install):
    _, mod = install
    # longest path: Permission (client's story or someone else's face) and Where (Tall)
    _, _, replies_long, _ = _walk(mod, {"who_stars": 3, "shape": 1})
    totals = _displayed_totals(mod, replies_long)
    assert totals[0] == 16 and totals[-1] == 18
    assert all(b >= a for a, b in zip(totals, totals[1:])), totals
    changes = sum(1 for a, b in zip(totals, totals[1:]) if b != a)
    assert changes == 2, totals
    # shortest path: wide video with made-up characters, always "of 16"
    _, _, replies_short, _ = _walk(mod, {"shape": 2})
    short = _displayed_totals(mod, replies_short)
    assert set(short) == {16} and len(short) >= 16
    # only Permission: one change, 16 -> 17; only Where: one change, 16 -> 17
    _, _, replies_perm, _ = _walk(mod, {"who_stars": 3, "shape": 2})
    perm = _displayed_totals(mod, replies_perm)
    assert perm[0] == 16 and perm[-1] == 17 and all(b >= a for a, b in zip(perm, perm[1:]))
    assert sum(1 for a, b in zip(perm, perm[1:]) if b != a) == 1
    _, _, replies_where, _ = _walk(mod, {"shape": 1})
    where = _displayed_totals(mod, replies_where)
    assert where[0] == 16 and where[-1] == 17 and all(b >= a for a, b in zip(where, where[1:]))
    assert sum(1 for a, b in zip(where, where[1:]) if b != a) == 1
    # "Question 7 of 16" is the exact wording at step 7 on the shortest path
    st = mod.conversation(replies_short[:6], context=PAGE)
    assert "Question 7 of 16" in st["message"], st["message"].splitlines()[0]


# ── R-INT-5: the mini app and the chat ask the same questions from one file ──
def test_u17_a5_r_int_5_mini_app_and_chat_share_one_file(tmp_path):
    skill = _install(tmp_path)
    old = "What kind of video do you want us to make?"
    new = "What kind of video should we make for your event?"
    path = skill / "mini-app" / "ui" / "questions.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    _choice_data(doc, "video_kind")["question"] = new
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    # no code edit: the chat card loaded fresh from the clean install reads the file
    mod = _load(skill)
    st = mod.conversation([], context=PAGE)
    assert new in st["message"] and old not in st["message"], st["message"]
    # the mini app reads the same file (the service serves ui/questions.json)
    mini = json.loads(path.read_text(encoding="utf-8"))
    mini_q = next(q for q in mini["questions"] if q["id"] == "video_kind")
    assert mini_q["question"] == new
    # and no second question list hides in the card's code
    source = (skill / "scripts/core/choice_card/intake_card/questionnaire.py").read_text(encoding="utf-8")
    for q in doc["questions"]:
        assert q["question"] not in source, q["id"]
        if len(q["title"]) > 12:
            assert q["title"] not in source, q["id"]


# ── R-INT-10: Which tools? - own plan only when set up, one OpenRouter tip ───
def _complete_own_plan_list(skill, tmp_path):
    src = skill.parent / "67-kie-video" / "models.json"
    doc = json.loads(src.read_text(encoding="utf-8"))
    entry = next(m for m in doc["models"] if m.get("own_plan") is True)
    entry["duration_window_seconds"] = [4, 10]
    entry["vendor_hard_cap_chars"] = 20000
    out = tmp_path / "models-complete.json"
    out.write_text(json.dumps(doc), encoding="utf-8")
    return out


def test_u17_a6_r_int_10_which_tools_own_plan_and_openrouter_tip(install, tmp_path):
    skill, mod = install
    doc = _doc(skill)
    q = mod.Questionnaire(doc)

    # own plan: hidden without a complete own-plan entry, shown with one
    assert mod.own_plan_available({"models_list": str(skill.parent / "67-kie-video" / "models.json")}) is False
    complete = _complete_own_plan_list(skill, tmp_path)
    assert mod.own_plan_available({"models_list": str(complete)}) is True
    by_list = q.which_tools({"models_list": str(complete)})
    hidden = q.which_tools({"models_list": str(skill.parent / "67-kie-video" / "models.json")})
    assert "own-plan" in [c["id"] for c in by_list["video_maker"]["choices"]]
    assert "own-plan" not in [c["id"] for c in hidden["video_maker"]["choices"]]
    off = q.which_tools({"own_plan_ready": False})
    on = q.which_tools({"own_plan_ready": True})
    assert "own-plan" not in [c["id"] for c in off["video_maker"]["choices"]]
    own = next(c for c in on["video_maker"]["choices"] if c["id"] == "own-plan")
    assert own["text"] == "Use my own plan. Slower. Scenes are cut into 10-second pieces."
    # Ultra only once priced; other video makers stay reachable
    unpriced = q.which_tools({"ultra_priced": False})
    priced = q.which_tools({"ultra_priced": True})
    assert "ultra" not in [c["id"] for c in unpriced["video_maker"]["choices"]]
    assert "ultra" in [c["id"] for c in priced["video_maker"]["choices"]]
    for names in (unpriced, priced):
        ids = [c["id"] for c in names["video_maker"]["choices"]]
        assert {"veo-3-1"} <= set(ids)
        # KIE no longer sells Seedance: the card must not offer it
        assert not ({"seedance-2-5", "seedance-2-0-mini"} & set(ids))
    # every item behind the link has a recommended pick; none is required
    for tools in (off, on, unpriced, priced):
        assert tools["video_maker"]["recommended"] == "best"
        assert tools["writing_helper"]["choices"][0]["id"] == "fastest"
        assert tools["writing_helper"]["choices"][0]["recommended"] is True
        assert tools["writing_helper"]["recommended"] == "fastest"
        assert tools["picture_maker"]["recommended"] == "gpt-image-2-6"
    # writing helper: fastest picked, then each other road that answered its test call
    roads = q.which_tools({"roads_answered": ["openrouter", "deepseek", "own_plan", "chat"]})
    labels = [c["text"] for c in roads["writing_helper"]["choices"]]
    assert labels == ["Fastest this computer has", "OpenRouter", "DeepSeek",
                      "My own plan", "This chat's own helpers (slowest)"]
    sub = q.which_tools({"roads_answered": ["deepseek"]})
    assert [c["text"] for c in sub["writing_helper"]["choices"]] == [
        "Fastest this computer has", "DeepSeek"]

    # OpenRouter tip: OpenClaw with no OpenRouter, exactly once, and the run starts
    openclaw = {"runtime": "openclaw", "roads_answered": ["deepseek"]}
    tip = q.which_tools(openclaw)["tip"]
    assert tip and tip["text"] == OPENROUTER_TIP and tip["link_text"] == "Show me how"
    st, asked, replies, _ = _walk(mod, profile=openclaw)
    assert st["outcome"] == "started" and st["started"] is True
    assert len(st["tips"]) == 1 and st["tips"][0]["text"] == OPENROUTER_TIP
    # across the step-by-step messages the tip appears exactly once (under question 14)
    tip_hits = [m for m in _prefix_messages(mod, replies, profile=openclaw)
                if OPENROUTER_TIP in m]
    assert len(tip_hits) == 1 and "Make a quick test first" in tip_hits[0]
    # no tip with OpenRouter, and no tip on a non-OpenClaw computer
    assert q.which_tools({"runtime": "openclaw",
                          "roads_answered": ["openrouter", "deepseek"]})["tip"] is None
    assert q.which_tools({"runtime": "claude-nine", "roads_answered": ["deepseek"]})["tip"] is None
    st2, _, _, _ = _walk(mod, profile={"runtime": "claude-nine", "roads_answered": ["deepseek"]})
    assert st2["started"] is True and st2["tips"] == []
    # planted: name OpenRouter as an answered road and the tip must vanish
    planted = copy.deepcopy(openclaw)
    planted["roads_answered"] = ["openrouter", "deepseek"]
    assert q.which_tools(planted)["tip"] is None


def _prefix_messages(mod, replies, profile=None, context=PAGE):
    out = []
    for i in range(0, len(replies) + 1):
        st = mod.conversation(replies[:i], context=context, profile=profile or {})
        out.append(st["message"])
    return out


# ── R-INT-11: a quick test is one switch, not a new question ─────────────────
def test_u17_a7_r_int_11_quick_test_is_one_switch(install):
    skill, mod = install
    doc = _doc(skill)
    q14 = _choice_data(doc, "quality")
    qt = q14.get("quick_test")
    assert qt and qt["default"] is False
    assert qt["label"] == "Make a quick test first"
    assert [(s["seconds"], s["text"]) for s in qt["sizes"]] == [(15, "15 seconds"), (30, "30 seconds")]
    assert not any(q["id"] in ("quick_test", "quick test") for q in doc["questions"])
    assert "pick for me" not in json.dumps(doc).lower()
    # the count stays 16 to 18 with the switch on or off
    for override in ({}, {"shape": 2}, {"story_source": 3, "shape": 1}):
        off, asked_off, replies_off, _ = _walk(mod, override, quick_test=None)
        on15, asked_15, replies_15, _ = _walk(mod, override, quick_test=15)
        on30, asked_30, replies_30, _ = _walk(mod, override, quick_test=30)
        assert asked_off == asked_15 == asked_30
        assert 16 <= len(asked_off) <= 18
        assert off["total"] == on15["total"] == on30["total"]
        assert off["answers_by_id"]["quality"].get("quick_test") == {"on": False, "seconds": None}
        assert on15["answers_by_id"]["quality"].get("quick_test") == {"on": True, "seconds": 15}
        assert on30["answers_by_id"]["quality"].get("quick_test") == {"on": True, "seconds": 30}
    # the switch and the Which tools? link are both under question 14
    _, _, replies, _ = _walk(mod, {"shape": 2})
    under14 = next(m for m in _prefix_messages(mod, replies) if "Make a quick test first" in m)
    assert "Question 14 of 16" in under14 and "Which tools?" in under14
    assert "15 seconds or 30 seconds" in under14


# ── R-INT-5: the chat takes the four details the page takes ─────────────────
def _drive_details(mod, script, save_dir=None, answers=None, lock=True):
    """One chat reply at a time, like card_session_cli: ask, then send one.

    Returns (answers, seen ids in order, messages by id, sent replies, state).
    With lock=False it stops at the recap instead of locking in."""
    answers = copy.deepcopy(answers or {})
    seen, messages, sent = [], {}, []
    for _ in range(80):
        st = mod.conversation([], context=PAGE, answers=answers)
        if st["next"] is not None:
            seen.append(st["next"])
            messages.setdefault(st["next"], st["message"])
        if st["outcome"] == "recap":
            if not lock:
                return answers, seen, messages, sent, st
            fin = mod.conversation(["lock it in"], context=PAGE, answers=answers,
                                   save_dir=str(save_dir) if save_dir else None)
            sent.append("lock it in")
            assert fin["started"] is True, fin
            return fin["answers_by_id"], seen, messages, sent, fin
        assert st["exit_code"] == 0, (st["next"], st["message"])
        nxt = st["next"]
        reply = script.get(nxt, None)
        if reply is None:
            if ":" in nxt:
                reply = "skip"
            elif nxt == "offer":
                reply = OFFER_WITH_LINK
            elif nxt == "permission":
                reply = "yes"
            elif nxt == "deliverables":
                reply = "$25"
            else:
                reply = "recommended"
        st = mod.conversation([str(reply)], context=PAGE, answers=answers)
        assert st["exit_code"] == 0, (nxt, reply, st["message"])
        answers = st["answers_by_id"]
        sent.append(str(reply))
    raise AssertionError("the chat did not finish")


def _page_line(head, more=None):
    """A mini app reply line (studio.js cardReply) for the same answers."""
    return head if not more else head + "\n" + json.dumps(more)


def _line_parts(line):
    head, _, rest = line.partition("\n")
    return head, (json.loads(rest) if rest.strip() else None)


def test_u17_a5_chat_takes_the_details_and_the_order_matches_the_page(install, tmp_path):
    skill, mod = install
    doc = _doc(skill)

    def option_text(qid, n, answers=None):
        q = _choice_data(doc, qid)
        return _options(q, answers or {})[n - 1]["text"]

    # one song video: story words, one named person, quick test 30 seconds
    story = 'José said "lock it in" at home\nand baked at night.'
    rows = [{"name": 'José "J"', "about": "34, tired\nbut hopeful"}, {"name": "", "about": ""}]
    script = {"story_source": "2", "story_source:story": story, "characters": "2",
              "characters:name-1": rows[0]["name"], "characters:about-1": rows[0]["about"],
              "characters:name-2": "skip", "characters:about-2": "skip", "shape": "2",
              "quality:quick-test": "yes", "quality:quick-test-size": "30"}
    folder = tmp_path / "music"
    _, seen, messages, sent, fin = _drive_details(mod, script, folder)
    assert [s for s in seen if ":" in s] == [
        "story_source:story", "characters:name-1", "characters:about-1",
        "characters:name-2", "characters:about-2", "quality:quick-test",
        "quality:quick-test-size"]
    # every detail prompt is the file's own words, and shows no new count
    story_q = _choice_data(doc, "story_source")["story_detail"]
    assert story_q["question"] in messages["story_source:story"]
    assert story_q["help"] in messages["story_source:story"]
    rows_q = _choice_data(doc, "characters")["rows_detail"]
    assert rows_q["name_question"] % 1 in messages["characters:name-1"]
    assert rows_q["about_question"] % rows[0]["name"] in messages["characters:about-1"]
    quick_q = _choice_data(doc, "quality")["quick_test"]
    assert quick_q["question"] in messages["quality:quick-test"]
    assert quick_q["size_question"] in messages["quality:quick-test-size"]
    for qid, shown in messages.items():
        if ":" in qid:
            assert not re.search(r"Question \d+ of \d+", shown), (qid, shown)
    order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    want = {
        "story_source": _page_line("2. " + option_text("story_source", 2), {"story": story}),
        "characters": _page_line("2. 2", {"rows": rows}),
        "voice": _page_line("1. " + option_text("voice", 1)),
        "quality": _page_line("1. Best", {"quick_test": {"on": True, "seconds": 30}}),
    }
    for qid, line in want.items():
        assert _line_parts(by_id[qid]) == _line_parts(line), (qid, by_id[qid], line)
    # the same replies replayed from scratch make the same order, word for word
    replay_dir = tmp_path / "music-replay"
    replayed = mod.conversation(sent, context=PAGE, save_dir=str(replay_dir))
    assert replayed["started"] is True
    replay_order = json.loads((replay_dir / "order.json").read_text(encoding="utf-8"))
    assert replay_order["replies"] == order["replies"]
    assert replay_order["reply_ids"] == order["reply_ids"]

    # one TV drama: no story asked for "write one", a voice for each person
    tv_rows = [{"name": "Maya", "about": "42"}, {"name": "", "about": "a boy of nine"},
               {"name": "", "about": ""}]
    tv = {"video_kind": "2", "characters": "3", "characters:name-1": "Maya",
          "characters:about-1": "42", "characters:name-2": "skip",
          "characters:about-2": "a boy of nine", "characters:name-3": "skip",
          "characters:about-3": "skip", "shape": "2", "voice": "2",
          "voice:voice-1": "skip", "voice:voice-2": "3", "voice:voice-3": "1",
          "quality": "2", "quality:quick-test": "skip"}
    folder = tmp_path / "tv"
    _, seen, messages, _, _ = _drive_details(mod, tv, folder)
    assert "story_source:story" not in seen
    assert [s for s in seen if s.startswith("voice:")] == [
        "voice:voice-1", "voice:voice-2", "voice:voice-3"]
    assert _choice_data(doc, "voice")["voices_detail"]["question"] % 2 in messages["voice:voice-2"]
    order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    want = {
        "story_source": _page_line("1. " + option_text("story_source", 1)),
        "characters": _page_line("3. 3", {"rows": tv_rows}),
        "voice": _page_line("2. Voice 2", {"voices": [2, 3, 1]}),
        "quality": _page_line("2. Lower cost"),
    }
    for qid, line in want.items():
        assert _line_parts(by_id[qid]) == _line_parts(line), (qid, by_id[qid], line)

    # skipping every detail leaves the page's defaults: no story, no rows, no test
    folder = tmp_path / "skipped"
    _, seen, _, _, _ = _drive_details(mod, {"story_source": "2", "characters": "1",
                                            "shape": "2"}, folder)
    assert "quality:quick-test" in seen and "quality:quick-test-size" not in seen
    order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    for qid in ("story_source", "characters", "quality"):
        assert "\n" not in by_id[qid], (qid, by_id[qid])

    # a chat that stops in the middle goes on later and asks nothing twice
    answers, asked = {}, []
    for _ in range(30):
        st = mod.conversation([], context=PAGE, answers=answers)
        if st["next"] == "characters:name-2":
            break
        asked.append(st["next"])
        reply = {"characters": "2", "characters:name-1": "Maya",
                 "characters:about-1": "42"}.get(
                     st["next"], "skip" if ":" in str(st["next"]) else
                     OFFER_WITH_LINK if st["next"] == "offer" else "recommended")
        answers = mod.conversation([reply], context=PAGE, answers=answers)["answers_by_id"]
    answers = json.loads(json.dumps(answers))          # saved and loaded again
    st = mod.conversation([], context=PAGE, answers=answers)
    assert st["next"] == "characters:name-2", st["next"]
    assert asked.count("characters:name-1") == 1 and asked.count("characters:about-1") == 1
    assert answers["characters"]["rows"][0] == {"name": "Maya", "about": "42"}

    # a story longer than the page saves is refused in the file's words, then kept short
    answers = {}
    for _ in range(30):
        st = mod.conversation([], context=PAGE, answers=answers)
        if st["next"] == "story_source:story":
            break
        reply = {"story_source": "2"}.get(st["next"], OFFER_WITH_LINK
                                          if st["next"] == "offer" else "recommended")
        answers = mod.conversation([reply], context=PAGE, answers=answers)["answers_by_id"]
    bad = mod.conversation(["x" * 21000], context=PAGE, answers=answers)
    assert bad["exit_code"] == 2 and bad["outcome"] == "unclear"
    assert bad["message"] == story_q["too_long"], bad["message"]
    assert "story" not in bad["answers_by_id"]["story_source"]
    good = mod.conversation(["short story"], context=PAGE, answers=bad["answers_by_id"])
    assert good["answers_by_id"]["story_source"]["story"] == "short story"

    # Changing an answer keeps the details that still fit, as the page does
    # (studio.js finished()): rows up to the new number, the story over
    # choice 1, the quick test when it was on, voices up to the people.
    base_answers, _, _, _, recap_state = _drive_details(mod, script, lock=False)
    path = recap_state["path"]

    def changed_order(qid, new, folder, answers=None, extra=None):
        st = mod.conversation([str(path.index(qid) + 1)], context=PAGE,
                              answers=copy.deepcopy(answers or base_answers))
        assert st["next"] == qid, (qid, st["next"])
        scr = {qid: new}
        scr.update(extra or {})
        done, seen_c, _, _, _ = _drive_details(mod, scr, folder, answers=st["answers_by_id"])
        order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
        return dict(zip(order["reply_ids"], order["replies"])), seen_c, done

    by_id, seen_c, _ = changed_order("characters", "1", tmp_path / "changed-characters")
    assert _line_parts(by_id["characters"]) == ("1. 1", {"rows": [rows[0]]})
    assert "characters:name-1" not in seen_c and "characters:about-1" not in seen_c
    assert json.loads(by_id["story_source"].split("\n", 1)[1]) == {"story": story}
    by_id, seen_c, _ = changed_order("story_source", "4", tmp_path / "changed-story-4")
    assert json.loads(by_id["story_source"].split("\n", 1)[1]) == {"story": story}
    assert "story_source:story" not in seen_c
    by_id, seen_c, _ = changed_order("story_source", "1", tmp_path / "changed-story")
    assert "\n" not in by_id["story_source"]
    assert json.loads(by_id["characters"].split("\n", 1)[1]) == {"rows": rows}
    assert json.loads(by_id["quality"].split("\n", 1)[1]) == {"quick_test": {"on": True, "seconds": 30}}
    by_id, seen_c, _ = changed_order("quality", "2", tmp_path / "changed-quality")
    assert json.loads(by_id["quality"].split("\n", 1)[1]) == {"quick_test": {"on": True, "seconds": 30}}
    assert "quality:quick-test" not in seen_c and "quality:quick-test-size" not in seen_c
    # the same answer given again keeps every detail and asks nothing again
    by_id, seen_c, _ = changed_order("characters", "2", tmp_path / "same-characters")
    assert _line_parts(by_id["characters"]) == ("2. 2", {"rows": rows})
    assert not [s for s in seen_c if ":" in s], seen_c
    # a chat that stops between the change and the new answer keeps the details
    st = mod.conversation([str(path.index("characters") + 1)], context=PAGE,
                          answers=copy.deepcopy(base_answers))
    stopped = json.loads(json.dumps(st["answers_by_id"]))
    folder = tmp_path / "stopped-characters"
    _, seen_c, _, _, _ = _drive_details(mod, {"characters": "1"}, folder, answers=stopped)
    by_id = dict(zip(json.loads((folder / "order.json").read_text(encoding="utf-8"))["reply_ids"],
                     json.loads((folder / "order.json").read_text(encoding="utf-8"))["replies"]))
    assert _line_parts(by_id["characters"]) == ("1. 1", {"rows": [rows[0]]})
    assert "characters:name-1" not in seen_c
    # TV drama: 3 people to 1 sends one voice, and 1 back to 3 sends them all
    tv_base, _, _, _, tv_recap = _drive_details(mod, tv, lock=False)
    tv_path = tv_recap["path"]

    def tv_reopen(qid, answers, path_list):
        st = mod.conversation([str(path_list.index(qid) + 1)], context=PAGE,
                              answers=copy.deepcopy(answers))
        assert st["next"] == qid, (qid, st["next"])
        return st["answers_by_id"]

    folder = tmp_path / "tv-one"
    _, _, _, _, _ = _drive_details(mod, {"characters": "1"}, folder,
                                   answers=tv_reopen("characters", tv_base, tv_path))
    order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    assert _line_parts(by_id["voice"]) == ("2. Voice 2", {"voices": [2]})
    assert _line_parts(by_id["characters"]) == ("1. 1", {"rows": [tv_rows[0]]})
    mid, _, _, _, mid_recap = _drive_details(
        mod, {"characters": "1"},
        answers=tv_reopen("characters", tv_base, tv_path), lock=False)
    folder = tmp_path / "tv-back-three"
    _, seen_c, _, _, _ = _drive_details(
        mod, {"characters": "3"}, folder,
        answers=tv_reopen("characters", mid, mid_recap["path"]))
    order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    assert _line_parts(by_id["characters"]) == ("3. 3", {"rows": tv_rows})
    assert _line_parts(by_id["voice"]) == ("2. Voice 2", {"voices": [2, 3, 1]})
    assert not [s for s in seen_c if s.startswith("characters:") or s.startswith("voice:")], seen_c
    # TV drama to song video and back: the music answers replace the TV ones,
    # so the voices are asked fresh on the way back, as on the page.
    mid, _, _, _, mid_recap = _drive_details(
        mod, {"video_kind": "1", "sound": "recommended", "voice": "recommended"},
        answers=mod.conversation([str(tv_path.index("video_kind") + 1)], context=PAGE,
                                 answers=copy.deepcopy(tv_base))["answers_by_id"],
        lock=False)
    st = mod.conversation([str(mid_recap["path"].index("video_kind") + 1)], context=PAGE,
                          answers=mid)
    assert st["next"] == "video_kind"
    folder = tmp_path / "tv-flip-back"
    _, seen_c, _, _, _ = _drive_details(
        mod, {"video_kind": "2", "sound": "recommended", "voice": "recommended"}, folder,
        answers=st["answers_by_id"])
    order = json.loads((folder / "order.json").read_text(encoding="utf-8"))
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    assert _line_parts(by_id["voice"]) == ("1. Voice 1", {"voices": [1, 1, 1]})
    assert _line_parts(by_id["characters"]) == ("3. 3", {"rows": tv_rows})
    assert [s for s in seen_c if s.startswith("voice:")] == [
        "voice:voice-1", "voice:voice-2", "voice:voice-3"]


# ── T04-01: one sentence for question 2, then "recommended", then lock in ────
def test_u17_a8_t04_01_one_sentence_then_recommended_then_lock_in(install, tmp_path):
    skill, mod = install
    save_dir = tmp_path / "orders"
    st, asked, replies, _ = _walk(mod)
    assert st["outcome"] == "started" and st["done"] and st["started"]
    assert asked == st["path"] == [qid for qid in st["path"]]
    assert set(asked) <= set(st["answers_by_id"])
    ans = st["answers_by_id"]
    assert ans["offer"]["text"] == OFFER_WITH_LINK
    assert ans["link"]["text"] == "https://example.com/course"
    assert ans["audience"]["text"] == PAGE["page"]["audience"]
    assert ans["shape"]["text"] == "Tall, for phones"
    assert ans["sound"]["text"] == "Soul Ballad"
    assert ans["quality"]["text"] == "Best"
    assert ans["deliverables"]["value"]["items"] == [
        "The video", "A copy with captions", "3 short clips for social",
        "A cover picture", "Post text"]
    # with a save folder, lock-in writes the order and every saved answer
    saved = mod.conversation(replies, context=PAGE, save_dir=str(save_dir))
    assert saved["started"] is True and saved["saved"]["saved"] is True
    order_file = Path(saved["saved"]["path"])
    assert order_file.is_file() and save_dir in order_file.parents
    order = json.loads(order_file.read_text(encoding="utf-8"))
    assert order["status"] == "started"
    assert order["answers_by_id"]["offer"]["text"] == OFFER_WITH_LINK
    assert len(order["answers"]) == len(saved["answers_by_id"])
    # "recommended" on question 2 returns the kind reply and exit code 2 (CLI too)
    bad = mod.conversation(["recommended", "recommended"], context=PAGE)
    assert bad["message"] == KIND_REPLY and bad["exit_code"] == 2
    assert bad["outcome"] == "needs_words" and "offer" not in bad["answers_by_id"]
    cli = subprocess.run(
        [sys.executable, str(skill / "scripts/core/choice_card/intake_card/questionnaire.py"),
         "--questions", str(skill / "mini-app/ui/questions.json"),
         "--reply", "recommended", "--reply", "recommended"],
        capture_output=True, text=True, timeout=60)
    assert cli.returncode == 2, (cli.returncode, cli.stdout, cli.stderr)
    assert cli.stdout.strip() == KIND_REPLY, (cli.stdout, cli.stderr)


# ── T04-04: fifth-grade questions, or plain words when shorter than 8 ────────
def test_u17_a11_t04_04_flesch_kincaid_or_plain_words(install):
    skill, mod = install
    doc = _doc(skill)
    assert flc_problems(doc) == []
    # planted: a long, hard question goes red on the formula
    planted = copy.deepcopy(doc)
    _choice_data(planted, "video_kind")["question"] = (
        "Authentication credential invalidated due to configuration discrepancy on server.")
    found = flc_problems(planted)
    assert found and any("grade" in line for line in found), found
    # planted: a short question with a non-plain word goes red on the plain list
    planted = copy.deepcopy(doc)
    _choice_data(planted, "video_kind")["question"] = "Authentication invalidated."
    found = flc_problems(planted)
    assert found and any("plain-list" in line for line in found), found
    # a short plain question passes
    planted = copy.deepcopy(doc)
    _choice_data(planted, "video_kind")["question"] = "How long?"
    assert flc_problems(planted) == []


# ── T04-09: "Not yet" on Permission saves the order and starts nothing ───────
def test_u17_a12_t04_09_permission_not_yet_saves_order_and_starts_nothing(install, tmp_path):
    skill, mod = install
    save_dir = tmp_path / "orders"
    st, asked, replies, _ = _walk(mod, {"story_source": 3, "permission": "not yet"})
    assert st["outcome"] == "waiting_permission"
    assert st["started"] is False and st["done"] is False
    assert "permission" in asked
    assert st["answers_by_id"]["permission"]["n"] == 2
    assert st["answers_by_id"]["permission"]["text"] == "Not yet"
    saved = mod.conversation(replies, context=PAGE, save_dir=str(save_dir))
    assert saved["outcome"] == "waiting_permission" and saved["started"] is False
    assert saved["saved"]["saved"] is True
    order_file = Path(saved["saved"]["path"])
    assert order_file.is_file() and save_dir in order_file.parents
    order = json.loads(order_file.read_text(encoding="utf-8"))
    assert order["status"] == "waiting_permission"
    assert order["answers_by_id"]["permission"]["text"] == "Not yet"
    assert order["status"] != "started"
    # planted control: Permission has no recommended answer, so "recommended" is refused
    rec = mod.conversation(replies[:-1] + ["recommended"], context=PAGE)
    assert rec["message"] == KIND_REPLY and rec["exit_code"] == 2
    assert mod.Questionnaire(_doc(skill)).recommended_answer(
        _choice_data(_doc(skill), "permission"), {}, PAGE) is None


# ── T04-10: question 11 recommends Tall up to 2 minutes, Wide at 3 and 5 ─────
def test_u17_a13_t04_10_shape_recommended_tall_or_wide_by_length(install):
    skill, mod = install
    doc = _doc(skill)
    assert length_recommendation_problems(doc) == []
    q = mod.Questionnaire(doc)
    shape = _choice_data(doc, "shape")
    for seconds, want, text in ((60, 1, "Tall, for phones"), (90, 1, "Tall, for phones"),
                                (120, 1, "Tall, for phones"),
                                (180, 2, "Wide, for YouTube and TV"),
                                (300, 2, "Wide, for YouTube and TV")):
        rec = q.recommended_answer(shape, {"length": {"n": 1, "seconds": seconds}}, {})
        assert rec == {"n": want, "text": text}, (seconds, rec)
    # walk it: picking 2 minutes recommends Tall, picking 3 or 5 recommends Wide
    for length_reply, want_text in (("3", "Tall, for phones"), ("4", "Wide, for YouTube and TV"),
                                    ("5", "Wide, for YouTube and TV")):
        st, _, _, _ = _walk(mod, {"length": length_reply, "shape": 2})
        # shape was overridden; ask for the recommendation instead
        answers = dict(st["answers_by_id"])
        del answers["shape"]
        ans = q.parse(shape, "recommended", answers, PAGE)
        assert ans["text"] == want_text, (length_reply, ans)
        assert ans["n"] == (1 if want_text.startswith("Tall") else 2)
    # planted: a wrong stored mapping goes red on the same check
    planted = copy.deepcopy(doc)
    _choice_data(planted, "shape")["recommended_by_length_s"]["180"] = 1
    assert length_recommendation_problems(planted)


# ── T04-11: the logo/product upload box shows on question 7 for all choices ──
def test_u17_a14_t04_11_logo_upload_on_question_7_for_all_three_choices(install):
    skill, mod = install
    doc = _doc(skill)
    assert q7_upload_problems(doc) == []
    q7 = _choice_data(doc, "who_stars")
    label = q7["upload"]["label"]
    # on question 7's own screen the upload box is there before any pick
    _, _, replies, _ = _walk(mod, {"shape": 2})
    screens = _prefix_messages(mod, replies)
    q7_screen = next(m for m in screens if "Question 7 of 16" in m)
    assert label in q7_screen and "Upload box" in q7_screen
    # every one of the three choices keeps the logo/product box (data and card)
    for n in (1, 2, 3):
        assert q7["upload"].get("shows_for_all_options") is True
        assert "shows_for_options" not in q7["upload"]
        # card parses the choice; the star photo box is only for choices 2 and 3
        ans = mod.Questionnaire(doc).parse(q7, str(n), {}, PAGE)
        assert ans["n"] == n
    # planted: limiting the logo box to one choice turns the check red
    planted = copy.deepcopy(doc)
    _choice_data(planted, "who_stars")["upload"]["shows_for_options"] = [1]
    found = q7_upload_problems(planted)
    assert found and any("limited" in line or "all three" in line for line in found)


# ── the live chat: factory.py card, then factory.py answer (QUICKSTART.md) ───
LOCKED = "Locked in. I am starting now."
MONEY = ("This one is about money, so only you can say. Type the most we may spend, "
         "like $25.")
SAY = {"offer": "Sweet Details Class, https://example.com/class",
       "audience": "Moms who want to start a small business from home.",
       "permission": "yes", "deliverables": "$25"}
TODAY = [("PURPOSE", "3"), ("OFFER", SAY["offer"]), ("AUDIENCE", SAY["audience"]),
         ("CHARACTER", "Tasha, 34, a braider in a denim apron."), ("LENGTH", "recommended"),
         ("MUSIC STYLE", "recommended"), ("VIDEO STYLE", "recommended"), ("AGNES", "2"),
         ("CHECKPOINTS", "recommended"), ("BUDGET", "$25")]
#: The ten screens of today's card for TODAY, as commit 2f1dc6b0 printed them before the
#: chat could be asked from the file. Prices are left out: the price list owns them.
#: This branch printed the same hash, run alone and against the base tree.
TODAY_SHA256 = "14728df8306951368f96655d5243d7b48d7aed6b98484e796cd8ffff42c5e7c0"


class Chat:
    """One client's chat on a clean install; every turn is a fresh process."""

    def __init__(self, skill, run, plan=None):
        """plan: what this computer's environment holds of the client's own plan."""
        self.skill, self.run, self.sent = skill, Path(run), 0
        self.plan, self.log = plan or {}, []
        self.home = skill.parent / "home"
        self.home.mkdir(exist_ok=True)

    def factory(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OPEN", "DS_", "AGNES"))}
        env.update(self.plan, HOME=str(self.home), TMPDIR=str(self.home),
                   PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run(
            [sys.executable, str(self.skill / "scripts/core/intake_preflight/factory.py"),
             *map(str, args)], capture_output=True, text=True, timeout=180,
            cwd=str(self.skill), env=env)
        self.log += [out.stdout, out.stderr]
        return out

    def card(self, *more):
        out = self.factory("card", "--step", "--run-dir", self.run, *more)
        assert out.returncode == 0, (out.returncode, out.stdout, out.stderr)
        return out.stdout.strip()

    def answer(self, words, code=0):
        self.sent += 1
        out = self.factory("answer", "--run-dir", self.run, "--reply", words,
                           "--from", "u17-message-%d" % self.sent)
        assert out.returncode == code, (words, out.returncode, out.stdout, out.stderr)
        return out.stdout.strip()

    def saved(self):
        return json.loads((self.run / "control/intake-session.json").read_text(encoding="utf-8"))

    def order(self):
        return json.loads((self.run / "control/order.json").read_text(encoding="utf-8"))

    def walk(self, say, stop="recap"):
        """Answer until `stop`: [(question id, what the client was shown)] and what came then.

        Detail steps belong to their question, so they are answered (by
        their full id in `say`, else the plain skip reply "recommended")
        but are not screens of their own."""
        shown, screens = self.card(), []
        while self.saved()["pending"]["id"] != stop:
            qid = self.saved()["pending"]["id"]
            if ":" not in qid:
                screens.append((qid, shown))
            assert len(screens) < 25, [q for q, _ in screens]
            shown = self.answer({**SAY, **say}.get(qid, "recommended"))
        return screens, shown


def _switch(skill, on):
    (skill / "references" / "engine-settings.json").write_text(
        json.dumps({"engine_enabled": on}), encoding="utf-8")


def _whole_install(root):
    """The whole skill, freshly copied, with the two model lists beside it."""
    skills = root / "skills"
    shutil.copytree(SKILL, skills / SKILL.name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules"))
    (skills / SKILL.name / "references/engine-settings.json").unlink(missing_ok=True)
    for rel in ("67-kie-video/models.json",
                "74-kie-live-adapter/references/kie-model-registry.json"):
        (skills / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SKILLS / rel, skills / rel)
    return skills / SKILL.name


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    """The clean install with the switch on, and its two whole chats."""
    root = tmp_path_factory.mktemp("u17-live")
    skill = _whole_install(root)
    _switch(skill, True)
    chats = {}
    for name, say in (("shortest", {"shape": "2"}), ("longest", {"who_stars": "3", "shape": "1"})):
        chat = Chat(skill, root / name)
        chats[name] = (chat, *chat.walk(say))
    return skill, chats


def _again(live, name, tmp_path):
    """The same chat at its recap, in its own copy of the run folder."""
    return _copy_of(live[1][name][0], tmp_path / "run")


def _copy_of(chat, run, plan=None):
    shutil.copytree(chat.run, run)
    return Chat(chat.skill, run, plan)


def _said(chat):
    """What today's card holds for each question, in the order the answers came: the
    client's words, their message and the question they answered."""
    records = sorted(chat.saved()["answer_records"].items(), key=lambda row: row[1]["sequence"])
    return {qid: (rec["raw_answer"], rec["source_ref"], rec["question_digest"])
            for qid, rec in records}


def _count(screen):
    found = re.match(r"Question (\d+) of (\d+) - ", screen)
    return found and (int(found.group(1)), int(found.group(2)))


def chat_against_file(doc, screens):
    """R-INT-5: what a client was shown that is not the file's own words ([] = pass)."""
    bad = []
    for qid, shown in screens:
        q = next((q for q in doc["questions"] if q["id"] == qid), None)
        if q is None:
            bad.append("%s is not a question of the file" % qid)
            continue
        for words in [q["title"], q["why"], q["question"]] + [o["text"] for o in q["options"]
                                                              if not o.get("requires_price")]:
            if words not in shown:
                bad.append("%s: the chat does not say %r" % (qid, words))
    return bad


def second_lists(skill, doc):
    """R-INT-5: product code that carries a question of the file ([] = pass)."""
    asks = [q["question"] for q in doc["questions"]] + [
        v["question"] for q in doc["questions"] for v in (q.get("variants") or {}).values()]
    found = []
    for path in sorted(skill.rglob("*")):
        rel = path.relative_to(skill)
        if (path.suffix not in (".py", ".js", ".mjs", ".sh", ".json") or not path.is_file()
                or path.name.startswith("test_") or {"test", "checks"} & set(rel.parts)
                or rel.as_posix() == "mini-app/ui/questions.json"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        found += ["%s carries %r" % (rel, ask) for ask in asks if ask in text]
    return found


def test_u17_a1_r_int_1_the_live_chat_asks_16_on_the_shortest_path_and_18_on_the_longest(live):
    skill, chats = live
    doc = _doc(skill)
    main = [q["id"] for q in doc["questions"] if not q.get("extra")]
    longest = list(main)
    longest.insert(longest.index("who_stars") + 1, "permission")
    longest.insert(longest.index("shape") + 1, "where")
    for name, want in (("shortest", main), ("longest", longest)):
        chat, screens, recap = chats[name]
        assert [qid for qid, _ in screens] == want, name
        assert [_count(shown)[0] for _, shown in screens] == list(range(1, len(want) + 1))
        assert _count(screens[-1][1]) == (len(want), len(want)) and len(want) in (16, 18)
        assert screens[0][1].splitlines()[2] == doc["questions"][0]["question"]
        assert recap.startswith("Here is what you picked:")
        state = chat.saved()
        assert sorted(state["answers"]) == sorted(want)
        main_events = [e for e in state["events"] if ":" not in str(e["question_id"])]
        assert [e["question_id"] for e in main_events] == want, name
        refs = [int(e["source_ref"].rsplit("-", 1)[1]) for e in main_events]
        assert refs == sorted(refs) and len(set(refs)) == len(refs), name


def test_u17_a4_r_int_4_the_live_count_never_goes_down(live, tmp_path):
    totals = {name: [_count(shown)[1] for _, shown in screens]
              for name, (_, screens, _) in live[1].items()}
    assert set(totals["shortest"]) == {16}
    long = totals["longest"]
    assert long[0] == 16 and long[-1] == 18 and long == sorted(long)
    assert sum(a != b for a, b in zip(long, long[1:])) == 2
    # a line changed from the recap takes the extra question away again: no count is shown
    chat = _again(live, "longest", tmp_path)
    shown = chat.answer("7")
    assert shown.startswith("Who stars in it?\n") and _count(shown) is None
    recap = chat.answer("1")
    assert recap.startswith("Here is what you picked:") and "Permission" not in recap
    shown = chat.answer("17")
    assert shown.startswith("What you get and your spending limit\n") and _count(shown) is None
    # a changed first answer asks again only what no longer fits, and keeps the rest
    chat.answer("$30")
    chat.answer("1")
    shown = chat.answer("2")
    assert shown.startswith("The sound\n") and "Hopeful" in shown and _count(shown) is None
    before = chat.saved()["answers"]
    assert before["offer"]["text"] == SAY["offer"] and "sound" not in before


def test_u17_a5_r_int_5_the_live_chat_and_the_mini_app_read_one_file(live, tmp_path):
    skill, chats = live
    doc = _doc(skill)
    for name in chats:
        assert chat_against_file(doc, chats[name][1]) == [], name
    assert second_lists(skill, doc) == []

    # change one question in the file: the chat and the mini app's export both say it
    skill = _whole_install(tmp_path)
    _switch(skill, True)
    path = skill / "mini-app/ui/questions.json"
    started = Chat(skill, tmp_path / "started")
    first = started.card()
    new = json.loads(path.read_text(encoding="utf-8"))
    new["questions"][0]["question"] = "What kind of video should we make for your event?"
    path.write_text(json.dumps(new, indent=2, ensure_ascii=False), encoding="utf-8")
    fresh = Chat(skill, tmp_path / "fresh")
    shown = fresh.card()
    assert "What kind of video should we make for your event?" in shown
    assert chat_against_file(new, [("video_kind", shown)]) == []
    assert json.loads(fresh.factory("card", "--format", "studio-json").stdout) == new
    # a chat that is already running keeps the words it was shown
    assert started.card() == first and "for your event" not in first

    # the mini app's own drift check agrees, and goes red on a file that differs
    if shutil.which("node"):
        drift = [shutil.which("node"), str(skill / "mini-app/ui/checks/questions-drift.mjs")]
        env = dict(os.environ, PATH="%s%s%s" % (Path(sys.executable).parent, os.pathsep,
                                                os.environ.get("PATH", "")))
        assert subprocess.run(drift, capture_output=True, env=env, timeout=120).returncode == 0
        assert subprocess.run(drift, capture_output=True, timeout=120, env=dict(
            env, QUESTIONS_FILE=str(QUESTIONS))).returncode == 1

    # planted: a second list in code, and a chat that reads it, both turn the checks red
    second = skill / "scripts/core/choice_card/intake_card/second.json"
    second.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    reader = second.with_name("questionnaire.py")
    code = reader.read_text(encoding="utf-8")
    where = '_SKILL / "mini-app" / "ui" / "questions.json"'
    assert code.count(where) == 1
    reader.write_text(code.replace(where, 'Path(__file__).with_name("second.json")'),
                      encoding="utf-8")
    assert any("second.json" in line for line in second_lists(skill, new))
    assert chat_against_file(new, [("video_kind", Chat(skill, tmp_path / "other").card())])


def test_u17_the_live_money_question_is_never_answered_for_the_client(live, tmp_path):
    chat, screens, recap = live[1]["shortest"]
    qid, shown = screens[-1]
    money = [line for line in shown.splitlines() if line.startswith("The most we may spend")]
    assert qid == "deliverables" and len(money) == 1
    assert "Only you can set it" in money[0] and "recommended" not in shown.lower()
    assert "25 percent" not in shown
    assert chat.saved()["answers"]["deliverables"]["value"]["spend"] == 25
    assert "The most we may spend: $25.00" in recap

    chat = _again(live, "shortest", tmp_path)
    shown = chat.answer("16")                         # open it again from the recap
    for words in ("you pick", "whatever you think", "$0", "no"):
        said = chat.answer(words, code=2)
        assert said == MONEY + "\n\n" + shown, words
        assert "deliverables" not in chat.saved()["answers"]
    # "recommended" keeps the ticks as shown and stores no amount for the client
    recap = chat.answer("recommended")
    value = chat.saved()["answers"]["deliverables"]["value"]
    assert value["spend"] is None and value["items"][0] == "The video"
    assert "We will ask you before we spend." in recap


def test_u17_the_live_chat_locks_in_and_help_and_not_yet_lose_nothing(live, tmp_path):
    skill, chats = live
    chat = _again(live, "longest", tmp_path)
    said = chat.answer("banana", code=2)
    assert said.startswith("Sorry, I did not catch that. Say lock it in to start")
    assert not (chat.run / "control/order.json").exists()
    assert chat.answer("lock it in") == LOCKED
    order = chat.order()
    assert order["status"] == "started"
    assert order["reply_ids"] == [qid for qid, _ in chats["longest"][1]]
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    assert by_id["video_kind"] == "1. Music-video drama. A song tells the story."
    assert by_id["offer"] == SAY["offer"] and by_id["permission"] == "1. Yes"
    assert json.loads(by_id["deliverables"].split("\n", 1)[1])["spend"] == 25
    assert chat.card() == LOCKED and chat.answer("yes", code=2) == LOCKED
    turn = json.loads(chat.factory("card", "--step", "--run-dir", chat.run,
                                   "--format", "session-json").stdout)
    assert turn["done"] is True and turn["answered_count"] == turn["total_count"] == 18
    # today's flow never starts from these answers
    nxt = chat.factory("next", "--run-dir", chat.run)
    assert nxt.returncode == 1 and json.loads(nxt.stdout)["data"]["command"] is None

    # nothing is saved before the first question was shown; help lists the choices again
    late = Chat(skill, tmp_path / "late")
    first = late.answer("2", code=2)
    assert _count(first) == (1, 16) and late.saved()["answers"] == {}
    assert late.answer("banana", code=2) == (
        "Sorry, I did not catch that. Tap one, or say recommended.\n\n" + first)
    # "Not yet" saves the order and waits; a later "yes" goes on
    shown = first
    while late.saved()["pending"]["id"] != "permission":
        qid = late.saved()["pending"]["id"]
        shown = late.answer({**SAY, "story_source": "3"}.get(qid, "recommended"))
    held = late.answer("not yet")
    assert held.startswith("Your order is saved. Nothing starts")
    assert late.order()["status"] == "waiting_permission"
    assert late.card() == shown
    assert late.answer("lock it in", code=2).endswith(shown)
    assert _count(late.answer("yes")) == (9, 17)

    # the one-time hello counts the questions this chat really asks
    hello = Chat(skill, tmp_path / "hello")
    launch = ("--run-state-file", hello.run / "control/run-state.json")
    assert "I'll ask about 16 short questions" in hello.card(*launch)
    assert _count(hello.card(*launch)) == (1, 16)
    # SKILL.md's call names the run state and no run folder: the same questions
    call = ("card", "--step", "--run-state-file", tmp_path / "state-only" / "run-state.json")
    assert "I'll ask about 16 short questions" in chat.factory(*call).stdout
    assert chat.factory(*call).stdout.strip() == first


def test_u17_the_live_chat_takes_a_photo_during_the_interview(live, tmp_path):
    """R-INT-5: the chat takes the photos the page's upload boxes take, and the
    locked-in order carries them in the page's own shape."""
    skill = live[0]
    chat = Chat(skill, tmp_path / "chat-photo")
    pics = {}
    for name, head in (("star.png", b"\x89PNG\r\n\x1a\n"), ("logo.webp", b"RIFF\x10\x00\x00\x00WEBP"),
                       ("maya.jpg", b"\xff\xd8\xff\xe0")):
        path = tmp_path / name
        path.write_bytes(head + b"the client's picture " + name.encode())
        pics[name] = path
    bad = tmp_path / "words.jpg"
    bad.write_bytes(b"plain words, not a picture")

    assert _count(chat.card()) == (1, 16)
    while chat.saved()["pending"]["id"] != "who_stars":
        qid = chat.saved()["pending"]["id"]
        chat.answer(SAY.get(qid, "recommended"))
    assert "Who should be the star of your video?" in chat.saved()["pending"]["message"]

    # a file that is no picture is refused: nothing kept, the same question waits
    refused = chat.factory("answer", "--run-dir", chat.run, "--reply", "2",
                           "--from", "u17-photo-bad", "--photo", str(bad))
    assert refused.returncode != 0 and "JPG or PNG" in (refused.stdout + refused.stderr)
    assert chat.saved()["pending"]["id"] == "who_stars"
    assert "who_stars" not in chat.saved()["answers"] and not (chat.run / "intake").exists()

    # choice 2 with the star's photo sent in the same message
    good = chat.factory("answer", "--run-dir", chat.run, "--reply", "2",
                        "--from", "u17-photo-star", "--photo", str(pics["star.png"]))
    assert good.returncode == 0, (good.stdout, good.stderr)
    star = chat.saved()["answers"]["who_stars"]
    assert len(star["star_photos"]) == 1 and "product_photos" not in star
    star_id = star["star_photos"][0]
    assert (chat.run / "intake" / "uploads" / (star_id + ".jpg")).read_bytes() == \
        pics["star.png"].read_bytes()

    # the logo box, the picture sent by itself with no reply
    good = chat.factory("card", "--step", "--run-dir", chat.run,
                        "--photo", str(pics["logo.webp"]), "--photo-box", "product")
    assert good.returncode == 0, (good.stdout, good.stderr)
    logo_id = chat.saved()["answers"]["who_stars"]["product_photos"][0]
    assert (chat.run / "intake" / "uploads" / (logo_id + ".jpg")).read_bytes() == \
        pics["logo.webp"].read_bytes()

    # walk on to Person 2's name and give their photo there
    while chat.saved()["pending"]["id"] != "characters:name-2":
        qid = chat.saved()["pending"]["id"]
        chat.answer(SAY.get(qid, "recommended"))
    good = chat.factory("answer", "--run-dir", chat.run, "--reply", "Maya",
                        "--from", "u17-photo-person", "--photo", str(pics["maya.jpg"]))
    assert good.returncode == 0, (good.stdout, good.stderr)
    rows = chat.saved()["answers"]["characters"]["rows"]
    assert rows[1]["name"] == "Maya" and rows[1]["photo"].startswith("u_")
    maya_id = rows[1]["photo"]
    assert (chat.run / "intake" / "uploads" / (maya_id + ".jpg")).read_bytes() == \
        pics["maya.jpg"].read_bytes()

    chat.walk({})                              # the rest of the chat, to the recap
    assert chat.answer("lock it in") == LOCKED
    order = chat.order()
    by_id = dict(zip(order["reply_ids"], order["replies"]))
    who = json.loads(by_id["who_stars"].split("\n", 1)[1])
    assert who == {"star_photos": [star_id], "product_photos": [logo_id]}
    chars = json.loads(by_id["characters"].split("\n", 1)[1])
    assert chars["rows"][1]["photo"] == maya_id

    # the engine reads the same photos out of the locked-in order
    audio = skill.parent / "68-kie-audio" / "models.json"       # as a real install has it
    audio.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(SKILLS / "68-kie-audio" / "models.json", audio)
    probe = subprocess.run(
        [sys.executable, "-c",
         "import json,sys; sys.path.insert(0, sys.argv[1]); "
         "from intake_preflight import factory; print(json.dumps(factory.engine_order(sys.argv[2])))",
         str(skill / "scripts" / "core"), str(chat.run)],
        capture_output=True, text=True, timeout=120, cwd=str(skill),
        env={k: v for k, v in os.environ.items() if not k.startswith(("OPEN", "DS_", "AGNES"))}
        | {"HOME": str(chat.home), "TMPDIR": str(chat.home), "PYTHONDONTWRITEBYTECODE": "1"})
    assert probe.returncode == 0, probe.stderr
    order_doc = json.loads(probe.stdout)
    assert order_doc["star_photos"] == ["intake/uploads/%s.jpg" % star_id]
    assert order_doc["product_photos"] == ["intake/uploads/%s.jpg" % logo_id]
    assert order_doc["people"][1]["photo"] == "intake/uploads/%s.jpg" % maya_id


# ── R-INT-10 / T04-23 in the live chat: "Use my own plan" ────────────────────
#: A stand-in key of the plan, and the two facts its shipped entry still lacks. 12 is not the
#: number in the questions file, so the line can only have it from the entry.
PLAN = {"AGNES_AI_API_KEY": "sk-stand-in-plan-key-for-one-test-0001"}
WHOLE = {"duration_window_seconds": [4, 12], "vendor_hard_cap_chars": 2500}
CHANGED = "I did not save that, because the question changed. Please answer this one.\n\n"


def _own_entry(skill, **facts):
    """This install's list of video makers: the shipped one, with these facts in its own-plan entry."""
    doc = json.loads(LIST67.read_text(encoding="utf-8"))
    next(m for m in doc["models"] if m.get("own_plan") is True).update(facts)
    (skill.parent / REL_LIST).write_text(json.dumps(doc), encoding="utf-8")


def _own_choice(skill):
    """The file's own words for the choice, and the line about it with the entry's number."""
    makers = _choice_data(_doc(skill), "quality")["which_tools"]["video_maker"]["choices"]
    words = next(c["text"] for c in makers if c["id"] == "own-plan")
    return words, words.replace("10-second", "12-second")


def _next_number(shown):
    """The number after the last choice of this question."""
    return str(len(re.findall(r"(?m)^ \d+\. ", shown)) + 1)


@pytest.fixture(scope="module")
def planned(tmp_path_factory):
    """A clean install with the switch on, a chat at question 14 where no plan is set up, and a whole
    chat of a client whose own plan is ready and who picked it, with every screen of it."""
    root = tmp_path_factory.mktemp("u17-own-plan")
    skill = _whole_install(root)
    _switch(skill, True)
    at14 = Chat(skill, root / "at14")
    at14.walk({"shape": "2"}, stop="quality")
    _own_entry(skill, **WHOLE)
    own = Chat(skill, root / "own", PLAN)
    return at14, own, *own.walk({"shape": "2", "quality": _own_choice(skill)[0]})


def check_hidden_on_the_shipped_list(planned, folder):
    """The plan's key is here, but its entry has holes: the client sees what every client sees."""
    at14 = planned[0]
    _own_entry(at14.skill)
    chat, before = _copy_of(at14, folder / "hidden", PLAN), at14.saved()["pending"]["message"]
    assert chat.card() == before and "own plan" not in before.lower()
    assert chat.answer(_next_number(before), code=2).endswith("\n\n" + before)


def check_shown_when_whole(planned, folder):
    """The entry is whole too: one more choice under "Which tools?", and the slower line on the recap
    only for the client who picked it."""
    at14 = planned[0]
    _own_entry(at14.skill, **WHOLE)
    chat, before = _copy_of(at14, folder / "shown", PLAN), at14.saved()["pending"]["message"]
    (words, line), n = _own_choice(at14.skill), _next_number(before)
    assert before.splitlines()[-1].startswith("Which tools?") and _count(before) == (14, 16)
    assert chat.card() == "%s\n %s. %s" % (before, n, words)
    assert _count(chat.answer("1")) is None        # its quick-test detail follows
    assert _count(chat.answer("recommended")) == (15, 16)
    recap = chat.walk({})[1]
    assert "14. Video quality: Best\n" in recap and "Slower." not in recap
    shown = chat.answer("14")
    assert _count(shown) is None and shown.endswith("\n %s. %s" % (n, words))
    assert chat.answer(n).startswith("Video quality\n")     # the quick-test detail
    recap = chat.answer("recommended")
    assert "\n14. Video quality: %s\n" % line in recap and recap.count("Slower.") == 1


def check_asked_again_when_the_plan_is_gone(planned, folder):
    """A saved pick of a plan that lost a fact, or its key, is never used: only that question is asked
    again, and every other answer stays."""
    own = planned[1]
    kept = {qid: ans for qid, ans in own.saved()["answers"].items() if qid != "quality"}
    _own_entry(own.skill, vendor_hard_cap_chars=2500)
    chat = _copy_of(own, folder / "gone", PLAN)
    said = chat.answer("lock it in", code=2)
    assert said.startswith(CHANGED + "Video quality\n") and "own plan" not in said.lower()
    assert chat.saved()["answers"] == kept and not (chat.run / "control/order.json").exists()
    assert CHANGED + chat.card() == said
    chat.answer("recommended")                              # quality, then its quick-test detail
    assert "14. Video quality: Best\n" in chat.answer("recommended")
    assert chat.answer("lock it in") == LOCKED
    order = chat.order()
    assert dict(zip(order["reply_ids"], order["replies"]))["quality"] == "1. Best"
    # while an earlier line is open again: that one first, then the quality
    _own_entry(own.skill, **WHOLE)
    chat = _copy_of(own, folder / "earlier", PLAN)
    assert chat.answer("3").startswith("Where should people go?\n")
    chat.plan = {}
    shown = chat.answer("recommended")
    assert shown.startswith("Video quality\n") and "own plan" not in shown.lower()
    assert chat.saved()["answers"] == kept


def written_secrets(chat):
    """Every place the plan's key, its name or its address was written down ([] = none)."""
    texts = {str(p.relative_to(chat.run)): p.read_text(encoding="utf-8", errors="replace")
             for p in chat.run.rglob("*") if p.is_file()}
    texts["what the commands said"] = "\n".join(chat.log)
    return [name for name, text in texts.items()
            if any(word in text for word in (*PLAN, *PLAN.values(), "AGNES_API_KEY", "apihub."))]


def test_u17_a6_r_int_10_the_live_chat_hides_the_own_plan_on_todays_list(live, planned, tmp_path):
    check_hidden_on_the_shipped_list(planned, tmp_path)
    # the whole chat of a client with the plan's key is word for word the chat of one without
    chat, (_, screens, recap) = Chat(planned[0].skill, tmp_path / "whole", PLAN), live[1]["shortest"]
    assert chat.walk({"shape": "2"}) == (screens, recap)
    assert chat.saved()["profile"]["own_plan_ready"] is False and written_secrets(chat) == []


def test_u17_a6_r_int_10_the_live_chat_offers_a_whole_own_plan_and_says_once_that_it_is_slower(
        live, planned, tmp_path):
    check_shown_when_whole(planned, tmp_path)
    _, own, screens, recap = planned
    words, line = _own_choice(own.skill)
    # from the first question on: the same 16 screens, with one choice more on the 14th
    same = list(live[1]["shortest"][1])
    qid, shown = same[13]
    same[13] = (qid, "%s\n %s. %s" % (shown, _next_number(shown), words))
    assert qid == "quality" and screens == same
    assert recap == live[1]["shortest"][2].replace("quality: Best", "quality: " + line)

    _own_entry(own.skill, **WHOLE)
    chat = _copy_of(own, tmp_path / "locked", PLAN)
    assert chat.answer("lock it in") == LOCKED
    order = chat.order()                             # as the mini app sends this pick
    best, more = dict(zip(order["reply_ids"], order["replies"]))["quality"].split("\n")
    assert best == "1. Best" and json.loads(more) == {"tools": {"video_maker": "own-plan"}}
    # an order that is locked in stays as it is; the engine asks the same judge before it sends
    _own_entry(own.skill)
    assert chat.card() == LOCKED and chat.order() == order
    # nothing of the plan but the yes and the line was written down, and the scan can go red
    assert written_secrets(own) == written_secrets(chat) == []
    assert (own.saved()["profile"]["own_plan_ready"], own.saved()["profile"]["own_plan_line"]) == (True, line)
    (chat.run / "planted.txt").write_text(PLAN["AGNES_AI_API_KEY"], encoding="utf-8")
    assert written_secrets(chat) == ["planted.txt"]
    # the entry is whole but no plan is set up on this computer
    chat, before = _copy_of(planned[0], tmp_path / "no-key"), planned[0].saved()["pending"]["message"]
    _own_entry(own.skill, **WHOLE)
    assert chat.card() == before


def test_u17_a6_r_int_10_a_plan_that_comes_or_goes_loses_no_answer(planned, tmp_path):
    check_asked_again_when_the_plan_is_gone(planned, tmp_path)
    at14 = planned[0]
    kept, before = at14.saved()["answers"], at14.saved()["pending"]["message"]

    def begun_before(name):                          # by a version that never looked for a plan
        chat, state = _copy_of(at14, tmp_path / name, PLAN), at14.saved()
        for fact in ("own_plan_ready", "own_plan_line"):
            del state["profile"][fact]
        (chat.run / "control/intake-session.json").write_text(json.dumps(state), encoding="utf-8")
        return chat

    _own_entry(at14.skill)
    chat = begun_before("same")
    assert chat.card() == before and _count(chat.answer("recommended")) is None
    assert _count(chat.answer("recommended")) == (15, 16)
    _own_entry(at14.skill, **WHOLE)
    chat, n = begun_before("more"), _next_number(before)      # no choice yet on the screen it answers
    assert chat.answer(n, code=2) == "%s%s\n %s. %s" % (CHANGED, before, n, _own_choice(at14.skill)[0])
    assert chat.saved()["answers"] == kept
    chat.answer(n)                                            # quality, then its quick-test detail
    assert _count(chat.answer("recommended")) == (15, 16) and kept.items() <= chat.saved()["answers"].items()


def test_u17_a6_r_int_10_a_list_that_cannot_be_read_never_stops_the_chat(planned, tmp_path):
    at14 = planned[0]
    where, before = at14.skill.parent / REL_LIST, at14.saved()["pending"]["message"]
    for n, text in enumerate(("{broken", "[7]", '{"models": [7]}', None)):
        where.unlink() if text is None else where.write_text(text, encoding="utf-8")
        assert _count(Chat(at14.skill, tmp_path / ("new%d" % n), PLAN).card()) == (1, 16), text
        chat = _copy_of(at14, tmp_path / ("old%d" % n), PLAN)
        assert chat.card() == before and _count(chat.answer("recommended")) is None, text
        assert _count(chat.answer("recommended")) == (15, 16), text


SESSION, CARD = "intake_preflight/card_session_cli.py", "choice_card/intake_card/questionnaire.py"
FAULTS = {
    "the fact is always yes": (
        SESSION, "line = video_generic.plan_line(video_generic.OWN)",
        'line = "Use my own plan. Slower. Scenes are cut into 10-second pieces."',
        check_hidden_on_the_shipped_list),
    "the fact is never set": (
        SESSION, 'return {"own_plan_ready": bool(line), "own_plan_line": line}', "return {}",
        check_shown_when_whole),
    "the plan is looked for only once": (
        SESSION, 'state["profile"].update(_own_plan())', "pass", check_asked_again_when_the_plan_is_gone),
    "the slower line for every pick": (
        CARD, 'if ans.get("tools"):            #', 'if item["id"] == "quality":  #', check_shown_when_whole),
    "a saved pick is used without the plan": (
        CARD, 'or ans.get("tools") and not q.own_plan_pick(item)', "", check_asked_again_when_the_plan_is_gone),
}


@contextlib.contextmanager
def _broken(path, old, new):
    code = path.read_text(encoding="utf-8")
    assert code.count(old) == 1, "the planted fault no longer fits: %r" % old
    path.write_text(code.replace(old, new), encoding="utf-8")
    try:
        yield
    finally:
        path.write_text(code, encoding="utf-8")


@pytest.mark.parametrize("name", FAULTS)
def test_u17_a6_r_int_10_a_planted_fault_turns_the_own_plan_check_red(planned, tmp_path, name):
    rel, old, new, check = FAULTS[name]
    with _broken(planned[0].skill / "scripts/core" / rel, old, new), pytest.raises(AssertionError):
        check(planned, tmp_path)


def _todays_chat(chat, after=None, then=None):
    """The TODAY chat from its first screen to the engine; then() runs after that many answers."""
    screens = [chat.card()]
    for n, (label, words) in enumerate(TODAY, 1):
        assert screens[-1].splitlines()[0].endswith("- " + label), screens[-1].splitlines()[0]
        if label == "BUDGET":                         # no recommended amount, no pick for you
            assert "recommended" not in screens[-1].lower()
            for refused in ("recommended", "you pick"):
                assert "Type a dollar amount" in chat.answer(refused, code=2)
        screens.append(chat.answer(words))
        if n == after:
            kept = _said(chat)
            then()
            assert chat.card() == screens[-1]         # the same question, word for word
    recap = screens.pop()
    said = _said(chat)
    assert [rec[0] for rec in said.values()] == [words for _, words in TODAY]
    if after:
        assert len(kept) == after and {qid: said[qid] for qid in kept} == kept
    assert recap.startswith("Here is what you picked:")
    assert chat.answer("yes") == LOCKED
    nxt = chat.factory("next", "--run-dir", chat.run)
    assert nxt.returncode == 0 and json.loads(nxt.stdout)["reason_code"] == "next-stage"
    assert not (chat.run / "control/order.json").exists()
    words = re.sub(r"\$\d[\d.,]*", "$", "\n\n".join(screens))
    return hashlib.sha256(words.encode("utf-8")).hexdigest()


def test_u17_with_the_switch_off_a_chat_is_todays_card_word_for_word_and_reaches_todays_flow(
        tmp_path):
    skill = _whole_install(tmp_path)                  # no settings file at all: off
    _own_entry(skill, **WHOLE)                        # and the client's own plan is ready here
    assert _todays_chat(Chat(skill, tmp_path / "off", PLAN)) == TODAY_SHA256
    # the switch turns on in the middle of a chat: it goes on with its card, nothing is lost
    assert _todays_chat(Chat(skill, tmp_path / "middle"), 3,
                        lambda: _switch(skill, True)) == TODAY_SHA256

    # begun by an older version, only the answers or only the hello saved: today's card too
    older = Chat(skill, tmp_path / "older")
    older.run.mkdir()
    (older.run / "card-answers.json").write_text(json.dumps(
        {"schema_version": 2, "answers": [{"id": "purpose", "n": 1, "text": "Grow my business"}]}))
    assert "- PURPOSE" in older.card().splitlines()[0]
    greeted = Chat(skill, tmp_path / "greeted")
    (greeted.run / "control").mkdir(parents=True)
    state = greeted.run / "control/run-state.json"
    state.write_text(json.dumps({"intro_shown": True, "intake_purpose_flow": True}))
    assert "- PURPOSE" in greeted.card("--run-state-file", state).splitlines()[0]

    # a new chat is asked from the file, and keeps it when the switch goes off again
    new = Chat(skill, tmp_path / "new")
    first = new.card()
    assert _count(first) == (1, 16)
    _switch(skill, False)
    assert new.card() == first and _count(new.answer("recommended")) == (2, 16)
    # anything but a plain true is off
    for text in ('{"engine_enabled": "yes"}', '{"engine_enabled": 1}', "[]", "{broken"):
        (skill / "references/engine-settings.json").write_text(text)
        assert "- PURPOSE" in Chat(skill, tmp_path / ("x%d" % len(text))).card().splitlines()[0]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
