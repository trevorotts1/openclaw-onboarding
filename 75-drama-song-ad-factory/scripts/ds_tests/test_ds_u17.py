#!/usr/bin/env python3
"""U17: the new questions file - 16 questions plus 2 that only show when needed.

Covers R-INT-1 to R-INT-5, R-INT-10, R-INT-11 and T04-01 to T04-04, T04-09 to
T04-11. Every check runs on a clean install: a fresh scratch folder holding a
copy of the skill's one questions file and the card reader that reads it.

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
import copy
import importlib.util
import json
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
    """Walk the whole card reply by reply; return (state, asked ids, replies, messages)."""
    overrides = dict(overrides or {})
    replies, asked, messages = [], [], []
    for _ in range(60):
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
        nxt = next((qid for qid in st["path"] if qid not in st["answers_by_id"]), None)
        if nxt is None:
            replies.append("lock it in")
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
        assert {"seedance-2-5", "seedance-2-0-mini", "veo-3-1"} <= set(ids)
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
