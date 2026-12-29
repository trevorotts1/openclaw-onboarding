#!/usr/bin/env python3
"""U24a: errors in three plain parts, factory.py status, and QUICKSTART.md.

Covers R-ERR-1 to R-ERR-6, R-RUN-2; T04-24 and T04-29, and that the engine has
no client sentence of its own: they are all in client-messages.json. Every check
runs on a clean install: a fresh scratch folder holding a copy of the skill taken from
the branch under test, a scratch home folder, and a fresh run folder. No old
run folders, no timers, no network, no key, no model call and no spend.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u24a.py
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
import ast
import copy
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
REGISTRY = SKILLS / "74-kie-live-adapter" / "references" / "kie-model-registry.json"
FACTORY = Path("scripts/core/intake_preflight/factory.py")
MESSAGES = Path("references/client-messages.json")
ENGINE = Path("scripts/core/engine")
QUICKSTART = Path("QUICKSTART.md")
PARTS = ("what_went_wrong", "what_to_do", "getting_back_on_track")
LABELS = ("What went wrong", "What to do", "Getting back on track")

SAFE_PARTS = {
    "what_went_wrong": "Something went wrong that we have not seen before.",
    "what_to_do": "You do not need to do anything.",
    "getting_back_on_track": (
        "Your work is saved and we are trying another way. "
        "If it is still stuck in 15 minutes, we will tell you what we need."),
}
STILL_STUCK_PARTS = {
    "what_went_wrong": "That part of your video is still stuck.",
    "what_to_do": "You do not need to do anything.",
    "getting_back_on_track": "Our team has been told and is looking at it now. Your work is saved.",
}
#: Codes the engine sends to a client, an agent screen, the board or the
#: operator report: the five 5b problems, the unknown pair (R-ERR-3), the
#: progress line and the two command errors U24a adds.
ENGINE_PROBLEM_CODES = (
    "problem-credits-out", "problem-clips-failing", "problem-photo-unusable",
    "problem-link-dead", "problem-more-money", "problem-unknown",
    "problem-still-stuck", "problem-session-no-chat", "problem-video-maker-busy",
    "problem-service-down", "problem-run-not-found", "bad-request",
)

#: The plain-word list for parts shorter than 8 words (R-ERR-2).
_PLAIN_WORDS = set("""
    1 2 3 after again already an and another answer answered answers anything are
    as ask away best card change changed chat check closed command confirm could
    credits did do does engine find finished fits folder for get go has here holds
    in is it last left like link maker mean more music name need newest next no not
    nothing now number numbers ok on one open or order parts pick plan process reach
    ready recommended reply restart right run runs safe saved say script send setup
    show skill slow song songs start started starts step tell than thank that the
    their then there they this three to try us use video waiting want was we what
    which will window with work worker writing yes yet you your
    done everything extra leave longer of out part pictures taking
""".split())

FORWARD_PART_TWO = (
    "You do not need to do anything.", "We recommend", "We need your OK to",
    "Add ", "Answer ", "Check ", "Get ", "Open ", "Pick ", "Restart ", "Run ",
    "Say ", "Send ", "Start ", "Tell ",
)
FORWARD_PART_THREE = (
    "safe", "saved", "lost", "again", "carry", "carries", "goes on", "go on",
    "pick", "picks", "keep", "keeps", "try", "tries", "check", "checks", "look",
    "build", "send", "wait", "will", "fix", "make", "show", "leave", "starts",
    "start", "finish", "read", "open", "once", "as soon", "on yes", "on change",
    "on go", "on approve", "your pick", "your word", "nothing",
)

#: Every line that used to be typed in the engine, word for word as the client read it there:
#: {code: (the words, what is filled in)}.
LINES = {
    "card-script-ok": ("Here is the story and the words. Good to go?", {}),
    "card-song-choice": ("Three songs for your video. Which one?", {}),
    "card-sound-ok": ("Here are the voices and the music. Sound right?", {}),
    "card-pictures-ok": ("Here are your characters and places. Look right?", {}),
    "card-quick-test": ("Here is your quick test. Make the full video?", {}),
    "card-delivery": ("Your video is ready. Want anything changed?", {}),
    "card-again": ("Here it is again, with your change.", {}),
    "card-reminder": ("Still waiting on you. Your video is saved.", {}),
    "card-reply": ("Reply 1, 2 or 3.", {"numbers": "1, 2", "last": 3}),
    "card-answered": ("Answered: Song 2.", {"answer": "Song 2"}),
    "card-comes-back": ("We will show it to you again.", {}),
    "card-closed": ("This is taken care of. Nothing is needed from you.", {}),
    "answer-saved": ("Thank you.", {}),
    "answer-already": ("This was already answered.", {}),
    "answer-nothing": ("Nothing is waiting for an answer.", {}),
    "answer-nothing-there": ("Nothing is waiting for an answer there.", {}),
    "answer-which-one": ("More than one thing is waiting for you. Which one is this about?", {}),
    "answer-help": ("I did not catch that. Tap one, or say recommended.", {}),
    "answer-help-yes-no": ("I did not catch that. Tap one, or say yes or no.", {}),
    "answer-money": ("This one is about money, so only you can say yes or no.", {}),
    "answer-what": ("What should we change? Tell us in your own words.", {}),
    "song-off-plan": ("In song 2 the opening is sung, not spoken.",
                      {"song": 2, "parts": "the opening is sung, not spoken"}),
    "songs-as-is": ("You get the songs as they are.", {}),
    "songs-as-is-pick": ("You get the songs as they are. Which one?", {}),
    "songs-again-cost": (
        "Songs that miss the plan are made again. That can cost up to $1.50 more, and your limit is "
        "$20.00. Is that OK?", {"more": "$1.50", "limit": "$20.00"}),
    "songs-again-no-price": (
        "Songs that miss the plan are made again. We have no known price for that. Is spending "
        "within your $20.00 limit OK?", {"limit": "$20.00"}),
    "polish-plain": ("The words on your video have a simple look this time.", {}),
    "polish-bare": ("Your video has no titles or captions. This computer could not draw them.", {}),
    "ultra-price": ("About $36.00 for the clips: two tries at every scene.", {"price": "$36.00"}),
    "delivery-no-captions": ("We could not time the words, so there is no copy with captions.", {}),
    "change-new-picture": ("This change needs one picture of a new place. It costs about $0.05.",
                           {"price": "$0.05"}),
    "change-new-picture-no-price": (
        "This change needs one picture of a new place. We have no known price for it.", {}),
    "next-done": ("Everything is done. Your video is ready.", {}),
    "next-problem": ("Three songs. Which one? When that is fixed, your video picks up right "
                    "where it stopped.", {"ask": "Three songs. Which one?"}),
    "waiting-for-answer": ("We are waiting for your answer: Three songs. Which one?",
                           {"ask": "Three songs. Which one?"}),
    "next-check-failed": ("One part of your video did not come out right. We are making that "
                          "part again a different way. The rest of your video is safe.", {}),
    "next-parts-done": ("3 of 44 parts done. Nothing is needed from you right now.",
                        {"done": 3, "total": 44}),
    "meter-busy": ("Your computer is busy, so the work is going slower. Nothing is lost.", {}),
    "meter-low-space": ("Your computer is low on space, so some files are waiting to come down. "
                        "Free up some space and they carry on by themselves.", {}),
    "sender-busy": ("The video maker is busy right now. One part of your video has to wait "
                    "a bit longer.", {}),
    "progress-busy": ("The video maker is busy, so 2 clips are taking longer.",
                      {"1": 2, "kind": "clips are"}),
    "progress-check-failed": ("One part of your video did not come out right.", {}),
    "progress-taking": ("Part of your video is taking longer.", {}),
    "progress-writing": ("The writing is taking longer.", {}),
    "progress-follow-card": ("Follow the steps on the card we sent you.", {}),
    "progress-fixed": ("When that is fixed, your video picks up right where it stopped.", {}),
    "reference-no-price": ("We have no known price for video clips. Is spending within your "
                           "$20.00 limit OK?", {"left": "video clips", "limit": "$20.00"}),
    "reference-priced": ("Your story needs 16 pictures, so the video would cost about $36.00. "
                         "Your limit is $20.00. Is that OK?",
                         {"count": 16, "cost": "$36.00", "limit": "$20.00"}),
    "reference-no-note": ("We leave out the extra pictures.", {}),
    "timings-money": ("Your song is 65 seconds long, so the video would cost about $36.00. "
                      "Your limit is $20.00. Is that OK?",
                      {"seconds": 65, "cost": "$36.00", "limit": "$20.00"}),
    "ladder-lower-cost": ("One part of your video will not come out on the best video maker.", {}),
    "ladder-standard": ("One part of your video will not come out on the best video maker.", {}),
    "ladder-other-maker": ("One part of your video will not come out on the best video maker.", {}),
    "ladder-twin-money": ("One part is taking too long. We need your OK to spend about $0.75 "
                          "to make a second copy.", {"price": "$0.75"}),
    "ladder-twin-money-no-price": ("One part is taking too long. We need your OK to make a "
                                   "second copy, which may cost extra.", {}),
}

#: The places in the engine where a typed sentence may stay, and why. {why: {file: places}}
LEFT_OUT = {
    "a writing, picture, song or video model reads it, or the model that looks at the pictures": {
        "clips.py": "VOICE MUSIC _beat brief", "deliver.py": "POST_BRIEF CHANGE_BRIEF _ask_writer",
        "eyes.py": "SYSTEM LOOK_PROMPT MOUTH_PROMPT _see",
        "ladder.py": "_END_OF _END_OF_RE _cut_prompt _queue_rewrite", "lipsync.py": "SAYS",
        "pictures.py": "RULES SAME_PROMPT _facts brief",
        "planner.py": "EPISODE_BRIEF",
        "reference_planner.py": "PLAN_BRIEF PICK_BRIEF extras legend",
        "roads.py": "TINY_WRITER_PROMPT TINY_CHECKER_PROMPT", "song.py": "lyrics_brief",
        "story.py": "_story_brief", "tv_drama.py": "script_brief trim_brief",
        "video_happywan.py": "END_OF", "writers.py": "WRITE_SYSTEM CHECK_SYSTEM"},
    "the agent or the operator reads it: a command's help, an error, a note in the ledger": {
        "decisions.py": "main", "ladder.py": "_do_last", "progress.py": "main",
        "reference_planner.py": "left_out", "sender.py": "_skill_74"},
    "it is a program, with a question mark in it": {"polish.py": "MAC REMOTION_PAGE"},
}

#: U18's worked interview walk: the answers the scripted fake client gives.
WALK = [
    ("PURPOSE", "3"),
    ("OFFER", "Sweet Details Cookie-Decorating Class, https://example.com/class"),
    ("AUDIENCE", "Moms who want to start a small business from home."),
    ("CHARACTER", "Tasha, 34, a braider in a denim apron."),
    ("LENGTH", "recommended"),
    ("MUSIC STYLE", "recommended"),
    ("VIDEO STYLE", "recommended"),
    ("AGNES", "1"),
    ("CHECKPOINTS", "recommended"),
    ("BUDGET", "$25"),
]
#: U09's worked example (03, section 2), and a TV drama the fakes finish alone.
MUSIC = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": []}
TV = {"video": "tv", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
      "characters": 1, "places": 1, "products": 0, "see": [], "music": False}

#: Runs inside the `resume` child: installs the fake KIE worker the test owns,
#: so the quickstart's own command drives the engine on a fake order.
SITECUSTOMIZE = r'''
import json, os, sys
core = os.environ.get("DS_TEST_CORE")
if core and core not in sys.path:
    sys.path.insert(0, core)
kie = os.environ.get("DS_TEST_FAKE_KIE")
if kie:
    import urllib.request
    from engine import ledger
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def call(path, body=None):
        req = urllib.request.Request(kie + path, None if body is None else json.dumps(body).encode())
        try:
            with opener.open(req, timeout=10) as got:
                return json.loads(got.read())
        except Exception:
            return {}
    def work(run):
        busy = False
        for name, item in list(run.items.items()):
            kind, status = item["kind"], item["status"]
            if kind in ledger.KIE_KINDS:
                if status == "ready":
                    def post(item_id=name):
                        got = call("/api/v1/jobs/createTask",
                                   {"model": "fake", "input": {"item": item_id}})
                        return (got.get("data") or {}).get("taskId")
                    run.send(name, post)
                    busy = True
                elif status == "sent":
                    for job in item["jobs"]:
                        got = call("/api/v1/jobs/recordInfo?taskId=" + job["task_id"])
                        if (got.get("data") or {}).get("state") == "success":
                            run.land(name, file="/made/" + name)
                            break
                    busy = True
            elif kind == "text" and status in ("todo", "writing"):
                if status == "todo":
                    if not run.can_start(item):
                        continue
                    run.move(name, "writing")
                run.land(name)
                busy = True
            elif status == "ready":
                run.land(name)
                busy = True
        return busy
    ledger._workers = lambda: [work]
'''


@pytest.fixture(scope="module")
def install(tmp_path_factory):
    """The skill freshly copied from the branch under test, and nothing else."""
    root = tmp_path_factory.mktemp("u24a-clean-install")
    skills = root / "skills"
    shutil.copytree(SKILL, skills / SKILL.name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    reg = skills / "74-kie-live-adapter" / "references"
    reg.mkdir(parents=True)
    shutil.copy(REGISTRY, reg / "kie-model-registry.json")
    skill = skills / SKILL.name
    (skill / "references" / "engine-settings.json").write_text(
        '{"engine_enabled": false}\n', encoding="utf-8")  # quickstart walks legacy purpose-flow
    core = str(skill / "scripts" / "core")
    if core not in sys.path:
        sys.path.insert(0, core)
    from intake_preflight import factory
    from engine import ledger, planner
    from engine.testing.fake_kie import FakeClock, FakeKie
    return {"skill": skill, "factory": factory, "ledger": ledger,
            "planner": planner, "FakeClock": FakeClock, "FakeKie": FakeKie}


def _call(skill, home, args, timeout=180, env_extra=None):
    """One fresh factory.py process with a scratch home; never the real one."""
    env = dict(os.environ)
    env.update(HOME=str(home), TMPDIR=str(home), TMP=str(home), TEMP=str(home),
               OPENCLAW_HOME=str(home / "openclaw"), PYTHONDONTWRITEBYTECODE="1")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(skill / FACTORY)] + [str(x) for x in args],
        capture_output=True, text=True, timeout=timeout,
        cwd=str(skill), env=env)


def _doc(skill):
    return json.loads((skill / MESSAGES).read_text(encoding="utf-8"))


def _entries(doc):
    """(code, variant, parts) for every message, variants included."""
    for code, entry in sorted(doc["messages"].items()):
        if isinstance(entry.get("variants"), dict):
            for name, parts in sorted(entry["variants"].items()):
                yield code, name, parts
        else:
            yield code, "base", entry


# ── R-ERR-2: Flesch-Kincaid grade 5.0 or lower, and 60 words or fewer ───────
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


def part_flesch_problems(text, plain=None):
    """R-ERR-2 for one part: formula at 8+ words, plain-word list below 8."""
    plain = _PLAIN_WORDS if plain is None else plain
    words = re.findall(r"[A-Za-z0-9']+", str(text))
    if len(words) < 8:
        misses = [w.lower() for w in words if w.lower() not in plain]
        return (["short part uses plain-list misses %s: %r" % (misses, text)]
                if misses else [])
    grade = _fk_grade(text)
    return ["grade %.2f: %r" % (grade, text)] if grade > 5.0 else []


def flesch_problems(doc):
    """R-ERR-2 / T04-24: every part scores 5.0 or lower; whole message <= 60 words."""
    bad = []
    for code, variant, parts in _entries(doc):
        where = "%s/%s" % (code, variant)
        if not isinstance(parts, dict):
            bad.append("%s: message is not an object" % where)
            continue
        for key in PARTS:
            if not isinstance(parts.get(key), str) or not parts[key].strip():
                bad.append("%s: missing part %s" % (where, key))
                continue
            for p in part_flesch_problems(parts[key]):
                bad.append("%s/%s: %s" % (where, key, p))
        total = sum(len(re.findall(r"[A-Za-z0-9']+", parts.get(k, ""))) for k in PARTS)
        if total > 60:
            bad.append("%s: %d words over 60" % (where, total))
    return bad


def way_forward_problems(doc):
    """R-ERR-3 / T04-24: every message ends with a way forward."""
    bad = []
    for code, variant, parts in _entries(doc):
        where = "%s/%s" % (code, variant)
        todo = str(parts.get("what_to_do") or "")
        back = str(parts.get("getting_back_on_track") or "").lower()
        if not todo.startswith(FORWARD_PART_TWO):
            bad.append("%s: what_to_do has no plain action: %r" % (where, todo))
        if not any(mark in back for mark in FORWARD_PART_THREE):
            bad.append("%s: getting_back_on_track has no way forward: %r"
                       % (where, parts.get("getting_back_on_track")))
    return bad


def code_name_problems(doc):
    """T04-24: no message carries a code name, a file path or a model id."""
    bad = []
    keys = list(doc["messages"])
    for code, variant, parts in _entries(doc):
        where = "%s/%s" % (code, variant)
        text = " ".join(str(parts.get(k) or "") for k in PARTS)
        if re.search(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b", text):
            bad.append("%s: code-like token in %r" % (where, text))
        for key in keys:
            if len(key) > 3 and key in text:
                bad.append("%s: carries the code name %r" % (where, key))
        if re.search(r"[\w.-]+\.(?:py|json|sqlite3|log|md)\b|/[\w.-]+/", text):
            bad.append("%s: carries a file path in %r" % (where, text))
    return bad


# ── R-ERR-1: the script that lists every code that can reach anyone ─────────
def _literal_strings(node):
    """String literals an expression can evaluate to (constants, or, ifexp, str, getattr default)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return [s for v in node.values for s in _literal_strings(v)]
    if isinstance(node, ast.IfExp):
        return _literal_strings(node.body) + _literal_strings(node.orelse)
    if isinstance(node, ast.Call):
        fn = node.func
        if isinstance(fn, ast.Name) and fn.id == "str" and node.args:
            return _literal_strings(node.args[0])
        if isinstance(fn, ast.Name) and fn.id == "getattr" and len(node.args) >= 3:
            return _literal_strings(node.args[2])
    return []


def static_factory_error_codes(factory_path):
    """Every non-ok reason code factory.py hands to an envelope, read from its source.

    Reads envelope(...), _mres(...) and _production_refusal(...) calls whose
    outcome is not literal "ok", plus the error_code dicts it returns."""
    tree = ast.parse(Path(factory_path).read_text(encoding="utf-8"))
    codes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (
                fn.attr if isinstance(fn, ast.Attribute) else "")
            if name == "envelope" and len(node.args) >= 4:
                outcome = _literal_strings(node.args[2])
                found = _literal_strings(node.args[3])
                if outcome != ["ok"]:
                    codes.update(found)
            elif name == "_mres" and len(node.args) >= 2:
                outcome = _literal_strings(node.args[0])
                found = _literal_strings(node.args[1])
                if outcome != ["ok"]:
                    codes.update(found)
            elif name == "_production_refusal":
                codes.add("PRODUCTION_PROCESS_UNVERIFIED")
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and key.value == "error_code"
                        and isinstance(value, ast.Constant) and isinstance(value.value, str)):
                    codes.add(value.value)
    return {c for c in codes if c and c not in ("code", "reason_code", "error_code")}


def list_client_error_codes(skill):
    """R-ERR-1: every code that can reach a client, an agent's screen, the
    board or the operator's report.

    Three sources: every non-ok code factory.py emits into an envelope (read from
    its own source, so a new command joins the list without an edit here), the
    engine's own problem codes, and every code the engine asks the list for.
    Codes another module forwards through factory.py at run time get the safe
    message (R-ERR-3) when the list has none for them."""
    return sorted(static_factory_error_codes(skill / FACTORY)
                  | set(ENGINE_PROBLEM_CODES) | engine_codes(skill / ENGINE))


def engine_codes(engine):
    """Every code that stands in a call of the engine for the words of a message."""
    found = set()
    for path in engine.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(
                    node.func, "id", "")) in ("client_line", "client_message", "_parts", "_problem",
                                              "_line", "parts3"):
                found |= {word for arg in node.args for word in _literal_strings(arg)
                          if re.fullmatch(r"[A-Z]+(_[A-Z]+)+|[a-z]+(-[a-z]+)+", word)}
    return found


def typed_sentences(name, source):
    """R-ERR-4: ["file place: sentence"] for every sentence typed in this code that is in no place of
    LEFT_OUT. A sentence starts with a capital letter, has two words or more, and ends with . ? or !
    So it does not see a name or a button ("Good to go", "Change it", "Look here"), which the code
    itself compares with the answer, nor delivery_check.verdict(), which puts "the opening is sung,
    not spoken" together from what was heard. Comments and docstrings are not looked at."""
    allowed = {place for files in LEFT_OUT.values() for place in files.get(name, "").split()}
    found = []

    def look(node, place):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            place = (place + "." + node.name).strip(".")
        elif isinstance(node, ast.Assign) and not place:
            place = ast.unparse(node.targets[0])
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "X" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            for child in ast.iter_child_nodes(node):
                look(child, place)
            return
        if place not in allowed:
            found.extend("%s %s: %s" % (name, place, said) for said in re.split(r"(?<=[.?!])\s+", text)
                         if re.search(r"[A-Z]\S*\s.*[.?!]$", said, re.S))

    look(ast.parse(source), "")
    return found


def missing_message_problems(doc, codes):
    """R-ERR-1: fails if any listed code has no message missing one of the three parts."""
    bad = []
    for code in sorted(set(codes)):
        entry = doc["messages"].get(code)
        if not isinstance(entry, dict):
            bad.append("%s: no message" % code)
            continue
        variants = entry.get("variants") if isinstance(entry.get("variants"), dict) else None
        rows = variants.items() if variants else (("base", entry),)
        for variant, parts in rows:
            if not isinstance(parts, dict):
                bad.append("%s/%s: message is not an object" % (code, variant))
                continue
            for key in PARTS:
                if not isinstance(parts.get(key), str) or not parts[key].strip():
                    bad.append("%s/%s: missing part %s" % (code, variant, key))
    return bad


def t04_24_problems(doc, codes):
    """T04-24: every listed message has three parts, grade 5.0 or lower, 60
    words or fewer, no code name, and ends with a way forward."""
    return (missing_message_problems(doc, codes) + flesch_problems(doc)
            + code_name_problems(doc) + way_forward_problems(doc))


def _planted_unknown(install, tmp_path, clock=None, tag="a"):
    """Throw one unknown error in a fake run whose clip-01 just failed its look."""
    factory = install["factory"]
    ledger = install["ledger"]
    planner = install["planner"]
    clock = clock or install["FakeClock"]()
    run_dir = tmp_path / ("run-" + tag)
    run = planner.plan(run_dir, TV, clock=clock.time)
    run.move("clip-01", "ready", "sending")
    run.move("clip-01", "sent", job={"task_id": "t-" + tag, "twin": False, "sent_at": 0})
    run.move("clip-01", "landed", "check_failed")
    result = factory.unknown_error(
        run_dir, "clip-01", "UDEFINED_BACKEND_CODE: odd reply from the server",
        code="UDEFINED_BACKEND_CODE", clock=clock.time)
    return run_dir, clock, result, run


# ── U24a-A1  R-ERR-1 ────────────────────────────────────────────────────────
def test_u24a_a1_r_err_1_every_reachable_code_has_three_plain_parts(install):
    skill = install["skill"]
    doc = _doc(skill)
    codes = list_client_error_codes(skill)
    assert len(codes) >= 60, len(codes)
    assert "no-ledger" in codes and "problem-credits-out" in codes
    assert missing_message_problems(doc, codes) == []
    # the safe message for an unknown code is exact and has all three parts
    safe = doc["messages"][doc["safe_message_code"]]
    assert {k: safe[k] for k in PARTS} == SAFE_PARTS
    # a service is named only when the client has to act at that service
    named = []
    for code, variant, parts in _entries(doc):
        text = " ".join(parts.get(k, "") for k in PARTS)
        if "KIE" in text:
            named.append((code, variant))
    assert named == [("problem-credits-out", "client")], named
    # planted: a code with no message makes the script fail
    planted = missing_message_problems(doc, list(codes) + ["PLANTED_CLIENT_CODE"])
    assert any("PLANTED_CLIENT_CODE" in line for line in planted), planted
    # planted: a code whose message lost a part makes the script fail
    broken = copy.deepcopy(doc)
    del broken["messages"]["no-ledger"]["getting_back_on_track"]
    found = missing_message_problems(broken, codes)
    assert any("no-ledger" in line and "getting_back_on_track" in line for line in found), found
    # a line the engine asks for is on that list by itself, and goes red when the file has lost it
    assert {"polish-bare", "card-closed", "songs-again-cost", "ultra-price"} <= set(codes)
    del broken["messages"]["polish-bare"]
    assert "polish-bare: no message" in missing_message_problems(broken, codes)


def test_u24a_a1_r_err_1_the_engine_reads_its_client_lines_word_for_word_from_the_file(install):
    from engine import decisions, ladder
    for code, (words, facts) in LINES.items():
        assert decisions.client_line(code, **facts) == words, code
    # the ladder's step-5 card, all three parts word for word, for each road it names
    what = LINES["ladder-lower-cost"][0]
    back = "On Yes we carry on right away. On No we keep trying the best one."
    assert ladder._step5_card({"card": "lower-cost"}) == [
        what, "We need your OK to make that one part on the lower-cost one.", back]
    assert ladder._step5_card({"card": "standard"}) == [
        what, "We need your OK to make that one part on the standard video maker.", back]
    assert ladder._step5_card({"card": "other"}) == [
        what, "We need your OK to make that one part on another video maker.", back]
    assert not hasattr(ladder, "STEP5_CARD")
    asked = engine_codes(install["skill"] / ENGINE) | {
        decisions.HELP, decisions.HELP_YES_NO, decisions.MONEY, decisions.WHAT}
    assert set(LINES) <= asked, set(LINES) - asked             # and none is there for nothing
    # no price is typed in the file: it is filled in from the model list
    for code, variant, parts in _entries(_doc(install["skill"])):
        assert not re.search(r"[$€£]|\bdollars?\b|\bcents?\b", " ".join(parts.values())), code


# ── U24a-A2  R-ERR-2 ────────────────────────────────────────────────────────
def test_u24a_a2_r_err_2_fifth_grade_words_and_sixty_word_cap(install):
    skill = install["skill"]
    doc = _doc(skill)
    assert flesch_problems(doc) == []
    # planted: the spec's hard sentence fails on the formula
    planted = copy.deepcopy(doc)
    planted["messages"]["no-ledger"]["what_went_wrong"] = (
        "Authentication credential invalidated due to configuration discrepancy on server.")
    found = flesch_problems(planted)
    assert found and any("grade" in line for line in found), found
    # planted: a short part outside the plain-word list fails
    planted = copy.deepcopy(doc)
    planted["messages"]["no-ledger"]["what_went_wrong"] = "Authentication invalidated."
    found = flesch_problems(planted)
    assert found and any("plain-list" in line for line in found), found
    # planted: a message over 60 words fails
    planted = copy.deepcopy(doc)
    planted["messages"]["no-ledger"]["getting_back_on_track"] = "We keep checking. " * 25
    found = flesch_problems(planted)
    assert found and any("over 60" in line for line in found), found
    # a short plain part passes on the list instead of the formula
    assert part_flesch_problems("No saved work yet.") == []
    assert part_flesch_problems("Authentication invalidated.")


# ── U24a-A3  R-ERR-3 ────────────────────────────────────────────────────────
def test_u24a_a3_r_err_3_no_dead_ends_unknown_error_ladder_and_follow_up(
        install, tmp_path, monkeypatch):
    skill, factory = install["skill"], install["factory"]
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    run_dir, clock, result, run = _planted_unknown(install, tmp_path, tag="a3")

    # the client sees the safe message with all three parts, never a code
    parts = {k: result["client_message"][k] for k in PARTS}
    assert parts == SAFE_PARTS
    assert result["client_message"]["text"] == "\n\n".join(
        "%s: %s" % (label, parts[key]) for label, key in zip(LABELS, PARTS))
    assert "UDEFINED_BACKEND_CODE" not in result["client_message"]["text"]

    # the operator's report holds the raw detail; the ledger holds code + parts
    report = [json.loads(x) for x in (run_dir / "operator-report.jsonl").read_text(
        encoding="utf-8").splitlines() if x]
    assert len(report) == 1 and report[0]["kind"] == "unknown-error"
    assert report[0]["raw_detail"] == "UDEFINED_BACKEND_CODE: odd reply from the server"
    assert report[0]["code"] == "UDEFINED_BACKEND_CODE"
    assert {k: report[0][k] for k in PARTS} == SAFE_PARTS
    lines = [json.loads(x) for x in (run_dir / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines() if x]
    ladder = [l for l in lines if l.get("event") == "ladder"]
    assert len(ladder) == 1 and ladder[0]["item"] == "clip-01"
    assert ladder[0]["code"] == "UDEFINED_BACKEND_CODE"
    assert ladder[0]["step"] == 1 and ladder[0]["road"] == "send the same request again"
    assert {k: ladder[0][k] for k in PARTS} == SAFE_PARTS
    # the run goes down the ladder: the item is queued again for another try
    fresh = install["ledger"].Ledger(run_dir, clock.time)
    assert fresh.items["clip-01"]["status"] == "ready"
    assert fresh.items["clip-01"]["ladder_step"] == 1

    # minute 15 on the fake clock: the follow-up and the operator notice go out
    clock.now += 899
    assert factory.trouble_tick(run_dir, clock=clock.time) == []
    clock.now += 1
    events = factory.trouble_tick(run_dir, clock=clock.time)
    assert [e["to"] for e in events] == ["client", "operator"]
    assert {k: events[0]["message"][k] for k in PARTS} == STILL_STUCK_PARTS
    notices = [json.loads(x) for x in (run_dir / "control" / "client-notices.jsonl")
               .read_text(encoding="utf-8").splitlines() if x]
    assert len(notices) == 1 and {k: notices[0][k] for k in PARTS} == STILL_STUCK_PARTS
    report = [json.loads(x) for x in (run_dir / "operator-report.jsonl").read_text(
        encoding="utf-8").splitlines() if x]
    assert [r["kind"] for r in report] == ["unknown-error", "still-stuck"]
    assert report[1]["raw_detail"] == "UDEFINED_BACKEND_CODE: odd reply from the server"
    assert any(l.get("event") == "operator-notice" for l in [json.loads(x) for x in (
        run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if x])
    # a second tick sends nothing twice
    clock.now += 120
    assert factory.trouble_tick(run_dir, clock=clock.time) == []

    # fixed before minute 15: no follow-up and no operator notice
    fixed_dir, fixed_clock, _, _fixed_run = _planted_unknown(install, tmp_path, tag="a3fix")
    fixed_run = install["ledger"].Ledger(fixed_dir, fixed_clock.time)
    fixed_run.move("clip-01", "sending")
    fixed_run.move("clip-01", "sent", job={"task_id": "t-fix", "twin": False, "sent_at": 0})
    fixed_run.move("clip-01", "landed", "checked", "done")
    fixed_clock.now += 900
    assert factory.trouble_tick(fixed_dir, clock=fixed_clock.time) == []
    assert not (fixed_dir / "control" / "client-notices.jsonl").exists()
    fixed_report = [json.loads(x) for x in (fixed_dir / "operator-report.jsonl").read_text(
        encoding="utf-8").splitlines() if x]
    assert [r["kind"] for r in fixed_report] == ["unknown-error"]

    # a second unknown error takes the next rung of the ladder (R-KIE-6 step 2)
    again_dir, again_clock, _, _ = _planted_unknown(install, tmp_path, tag="a3again")
    again = factory.unknown_error(again_dir, "clip-01", "second odd reply",
                                  code="UDEFINED_BACKEND_CODE", clock=again_clock.time)
    assert again["ladder"] == {"step": 2, "road": "a different writer rewrites it",
                               "status": "ready"}


def button_problems(doc):
    """R-ERR-3: a message that says Tap "Show me how" has the page that button opens."""
    return [code for code, variant, parts in _entries(doc) if 'Tap "Show me how"' in parts["what_to_do"]
            and not re.fullmatch(r"https://[\w./-]+", str(doc["messages"][code].get("link")))]


def test_u24a_a3_r_err_3_show_me_how_opens_the_page_to_add_credits(install):
    from engine import pauses
    doc = _doc(install["skill"])
    assert button_problems(doc) == []
    ours = [pauses._problem(SimpleNamespace(order=order), "problem-credits-out", "I added credits")
            for order in ({}, {"kie_key_owner": "operator"})]
    # the page 07-kie-setup/references/kie-common-rules.md (rule 6) names for it
    assert ours[0]["show"] == [{"label": "Show me how", "link": "https://kie.ai/pricing"}]
    assert ours[0]["options"] == ["Show me how", "I added credits"]
    assert ours[1]["show"] == [] and "Show me how" not in ours[1]["options"]   # ours to add
    del doc["messages"]["problem-credits-out"]["link"]
    assert button_problems(doc) == ["problem-credits-out"]


#: What an engine on a computer with a broken message file does with a question and its answers.
ON_A_BROKEN_FILE = """
import json, sys
from engine import decisions, delivery_check, ledger, polish
run = ledger.start(sys.argv[1], {"see": ["script"], "spend_limit_usd": 9}, [
    {"id": "bible", "kind": "text", "note": ""}])
card = decisions.ask(run, "script-ok")
hears = [decisions.answer(run.folder, "script-ok", reply, "telegram") for reply in (
    "what is this", "hmm", "yes", "yes")]
money = decisions.ask(run, "money-1", kind="money", ask=decisions.client_line("songs-again-cost"))
print(json.dumps({"card": card["ask"], "hears": hears, "money": [money["status"], money["recommended"]],
                  "line": decisions.client_line("polish-bare")}))
"""


@pytest.mark.parametrize("broken", [None, "{", '{"messages": {}}'], ids=["gone", "no JSON", "empty"])
def test_u24a_a3_r_err_3_a_message_file_that_is_broken_never_stops_a_run(install, tmp_path, broken):
    file, home = install["skill"] / MESSAGES, tmp_path / "home"
    good = file.read_bytes()
    home.mkdir()
    try:
        file.unlink() if broken is None else file.write_text(broken, encoding="utf-8")
        ran = subprocess.run(
            [sys.executable, "-c", ON_A_BROKEN_FILE, str(tmp_path / "run")], capture_output=True,
            text=True, timeout=120, cwd=str(install["skill"] / "scripts" / "core"), env=dict(
                os.environ, HOME=str(home), OPENCLAW_HOME=str(home / "openclaw"), TMPDIR=str(home),
                PYTHONDONTWRITEBYTECODE="1"))
    finally:
        file.write_bytes(good)
    assert ran.returncode == 0, ran.stderr
    told, safe = json.loads(ran.stdout), SAFE_PARTS["what_went_wrong"]
    assert told["card"] == told["line"] == safe
    # a reply that does not fit is still no answer, "yes" still is one, and money still waits
    assert [hear["saved"] for hear in told["hears"]] == [False, False, True, False]
    assert all(hear["say"].startswith(safe) for hear in told["hears"])
    assert told["money"] == ["open", None]


# ── U24a-A4  R-ERR-4 ────────────────────────────────────────────────────────
def test_u24a_a4_r_err_4_no_client_sentence_is_typed_in_the_engine(install):
    files = {path.name: path.read_text(encoding="utf-8")
             for path in sorted((install["skill"] / ENGINE).glob("*.py"))}
    assert len(files) > 25
    assert [hit for name, source in files.items() for hit in typed_sentences(name, source)] == []
    # planted: every line that was moved, back in the code, in each of the four files it came from
    for words, _facts in LINES.values():
        for name in ("decisions.py", "delivery_check.py", "polish.py", "video_happywan.py"):
            hits = typed_sentences(name, files[name] + "\n\ndef planted():\n    return %r\n" % words)
            assert hits and hits[0].startswith(name + " planted: "), words
    # planted: a new sentence, in a new file, in the middle of a call, and with something filled in
    for code, place in (
            ('SAYS = "We could not finish your video."', "SAYS"),
            ('def ask(run):\n    decisions.ask(run, "x", ask="Your song is %d s long. OK?" % 9)', "ask"),
            ('def ask(n):\n    return {"say": f"We made {n} songs."}', "ask")):
        assert typed_sentences("new.py", code)[0].startswith("new.py %s: " % place), code
    # and it leaves alone what is no sentence, and a place with a reason
    assert typed_sentences("new.py", '"""Words. For us."""\nA, B = "Good to go", "script-ok"') == []
    assert typed_sentences("writers.py", 'CHECK_SYSTEM = "You check one item."') == []


@pytest.mark.parametrize("price, words", [
    (0.75, LINES["songs-again-cost"][0]), (None, LINES["songs-again-no-price"][0])])
def test_u24a_a4_r_err_4_the_money_question_about_songs_reads_as_it_did(
        install, tmp_path, monkeypatch, price, words):
    """One song request with two tries left, a limit of $20 and $19.99 of it spent."""
    from engine import delivery_check, ladder, timings
    source = {"id": "song-01", "status": "landed", "remade": 0}
    run = install["ledger"].start(tmp_path / "run", {"spend_limit_usd": 20}, [
        {"id": "bible", "kind": "text", "note": ""}])
    monkeypatch.setattr(timings, "_songs", lambda run: [source])
    monkeypatch.setattr(ladder, "spent_usd", lambda run: 19.99)
    monkeypatch.setattr(delivery_check, "_price", lambda run, source: price)
    assert delivery_check.DeliveryCheck()._may_pay(run, source) is None        # it waits for the client
    card = run.decisions[delivery_check.MONEY]
    assert card["ask"] == words and card["recommended"] is None
    assert [o.get("note") for o in card["options"]] == [None, LINES["songs-as-is"][0]]


def test_u24a_a4_r_err_4_same_message_in_every_place_and_every_error_exit(
        install, tmp_path, monkeypatch):
    skill, factory = install["skill"], install["factory"]
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    home = tmp_path / "home"
    home.mkdir()
    # one planted failure, shown in all five places with the same three parts
    run_dir, _clock, result, _run = _planted_unknown(install, tmp_path, tag="a4")
    planted = result["client_message"]
    seen = {}
    for place in factory.CLIENT_PLACES:
        seen[place] = factory.client_message_for_place(place, "problem-unknown")
        assert {k: seen[place][k] for k in PARTS} == SAFE_PARTS, place
        assert seen[place]["text"] == planted["text"], place
    assert set(seen) == {"mini_app", "telegram", "question_box", "command_center", "factory"}
    with pytest.raises(ValueError):
        factory.client_message_for_place("somewhere_else", "problem-unknown")

    # factory.py error exits print the three parts (JSON envelope + usage errors)
    cases = [
        (["resume"], 4, "resume-needs-one-run-or-all"),
        (["next", "--run-dir", str(tmp_path / "empty-run")], 1, "state-file-missing"),
        (["music", "--run-dir", str(tmp_path / "empty-run")], 1, "MUSIC_ACTION_REQUIRED"),
        (["resume", "--run-dir", str(run_dir)], 0, None),
    ]
    for args, want_rc, want_code in cases:
        proc = _call(skill, home, args)
        assert proc.returncode == want_rc, (args, proc.returncode, proc.stdout, proc.stderr)
        if want_code is None:
            continue
        env = json.loads(proc.stdout)
        assert env["reason_code"] == want_code, (args, env["reason_code"])
        msg = env["client_message"]
        expected = factory.client_message(want_code)
        assert {k: msg[k] for k in PARTS} == {k: expected[k] for k in PARTS}, args
        assert msg["text"] == expected["text"]
        assert all(("%s:" % label) in msg["text"] for label in LABELS), msg["text"]
    # a mistyped command prints the three parts on stderr, never a bare error
    bad = _call(skill, home, ["resume", "--not-a-flag"])
    assert bad.returncode == 1
    assert "What went wrong:" in bad.stderr and "What to do:" in bad.stderr
    assert "Getting back on track:" in bad.stderr
    assert "The command has a word that does not fit." in bad.stderr


# ── U24a-A5  R-ERR-5 ────────────────────────────────────────────────────────
def _land_text(run, *names):
    for name in names:
        run.move(name, "writing")
        run.land(name)
        run.beat([])
        run.land("check-" + name)
        run.beat([])
        run.beat([])


def _finish(ledger_mod, run, name):
    while run.items[name]["status"] != "done":
        item, status = run.items[name], run.items[name]["status"]
        if status == "todo":
            run.move(name, "writing")
        elif status in ("writing", "retry", "waiting_client"):
            run.move(name, "ready")
        elif status == "ready":
            if item["kind"] in ledger_mod.KIE_KINDS:
                run.move(name, "sending")
                run.move(name, "sent", job={"task_id": "p-" + name, "twin": False, "sent_at": 0})
            else:
                run.move(name, "sending", "sent")
        elif status == "sent":
            run.move(name, "landed")
        elif status == "landed":
            run.move(name, "checked", "done")
        elif status == "checked":
            run.move(name, "done")
        elif status == "check_failed":
            run.move(name, "retry")
        else:
            raise AssertionError((name, status))


def test_u24a_a5_r_err_5_status_at_five_planted_points(install, tmp_path, monkeypatch):
    skill, ledger, planner = install["skill"], install["ledger"], install["planner"]
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENCLAW_HOME", str(home / "openclaw"))
    run_dir = tmp_path / "run"
    run = planner.plan(run_dir, MUSIC)
    _land_text(run, "bible", "lyrics-01", "lyrics-02", "lyrics-03", "reference-plan")

    def check(expected, where):
        state = json.loads((run_dir / "STATE.json").read_text(encoding="utf-8"))
        assert state["next"] == expected, where
        proc = _call(skill, home, ["status", "--run-dir", str(run_dir)])
        assert proc.returncode == 0, (where, proc.returncode, proc.stdout, proc.stderr)
        out = proc.stdout.strip().splitlines()
        assert len(out) == 3, (where, out)
        assert out[0].startswith("Your video: ") and out[1].startswith("What it is waiting for: ")
        assert out[2] == "What the engine will do next: " + expected, (where, out[2])
        assert expected in proc.stdout
        # no code name and no file path in what status prints
        assert not re.search(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b", proc.stdout), out
        assert not re.search(r"[\w.-]+\.(?:py|json|sqlite3|log|md)\b|/", proc.stdout), out
        for code in _doc(skill)["messages"]:
            assert len(code) < 4 or code not in proc.stdout, (where, code)
        return state

    # 1. waiting on a song choice
    run.decision("song-choice", kind="approval", ask="Three songs. Which one?", status="open")
    check("We are waiting for your answer: Three songs. Which one?", "song choice")
    # 2. waiting on money
    run.decision("song-choice", status="answered", answer="1")
    run.decision("money-01", kind="money",
                 ask="This needs about $4 more than your limit. OK?", status="open")
    check("We are waiting for your answer: This needs about $4 more than your limit. OK?",
          "money")
    # 3. credits at zero
    run.decision("money-01", status="answered", answer="Yes")
    run.decision("problem-credits", kind="problem",
                 ask="The video maker account is out of credits.", status="open")
    check("The video maker account is out of credits. When that is fixed, your video picks "
          "up right where it stopped.", "credits")
    # 4. a clip on the ladder
    run.decision("problem-credits", status="closed")
    for to in ("ready", "sending"):
        run.move("clip-01", to)
    run.move("clip-01", "sent", job={"task_id": "t-1", "twin": False, "sent_at": 0})
    run.move("clip-01", "landed", "check_failed", "retry")
    check("One part of your video did not come out right. We are making that part again a "
          "different way. The rest of your video is safe.", "ladder")
    # 5. everything done
    for name in list(run.items):
        _finish(ledger, run, name)
    state = check("Everything is done. Your video is ready.", "done")
    assert state["done"] == state["total"] == 44

    # a missing run still answers in the three plain parts, never blank
    missing = _call(skill, home, ["status", "--run-dir", str(tmp_path / "no-such-run")])
    assert missing.returncode == 1
    for label in LABELS:
        assert ("%s:" % label) in missing.stdout, missing.stdout
    assert "We could not find your video yet." in missing.stdout


# ── U24a-A6  R-ERR-6 ────────────────────────────────────────────────────────
def _quickstart_templates(skill):
    """The literal commands the quickstart prints for the agent, by factory.py subcommand."""
    text = (skill / QUICKSTART).read_text(encoding="utf-8")
    templates = {}
    for line in text.splitlines():
        line = line.strip()
        if "scripts/core/intake_preflight/factory.py" not in line:
            continue
        tokens = shlex.split(line)
        at = next(i for i, t in enumerate(tokens) if t.endswith("factory.py"))
        templates.setdefault(tokens[at + 1], line)
    return templates


def _agent_args(templates, sub, run, reply=None, msg_id=None):
    """Expand one printed quickstart command; a missing command fails the test."""
    line = templates[sub]
    line = line.replace("<run folder>", shlex.quote(str(run)))
    if reply is not None:
        line = line.replace('"<the client\'s words>"', shlex.quote(reply))
    if msg_id is not None:
        line = line.replace("<message id>", str(msg_id))
    tokens = shlex.split(line)
    assert tokens[0] == "python3", tokens[:2]
    assert tokens[1] == "scripts/core/intake_preflight/factory.py", tokens[:2]
    return tokens[2:]


def test_u24a_a6_r_err_6_quickstart_fits_two_pages_and_runs_a_fake_order(
        install, tmp_path, monkeypatch):
    skill, planner, FakeKie = install["skill"], install["planner"], install["FakeKie"]
    text = (skill / QUICKSTART).read_text(encoding="utf-8")
    words = re.findall(r"\S+", text)
    assert len(words) <= 1500, len(words)
    # the five jobs and the three new commands are all named
    low = text.lower()
    for job in ("start the interview", "hand off to the engine", "relay decisions",
                'answer "status"', "pass on error messages word for word"):
        assert job in low, job
    templates = _quickstart_templates(skill)
    for sub in ("answer", "status", "resume", "card"):
        assert sub in templates, (sub, sorted(templates))

    # The scripted fake agent: plain code, same replies and result every time.
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("OPENCLAW_HOME", str(home / "openclaw"))
    run_dir = tmp_path / "fake-order"
    planner.plan(run_dir, TV)                    # the fake order the harness gives it

    first = _call(skill, home, _agent_args(templates, "card", run_dir))
    assert first.returncode == 0, (first.returncode, first.stdout, first.stderr)
    match = re.search(r"Question \d+ of \d+ - (.+)", first.stdout)
    assert match and match.group(1).strip() == WALK[0][0], first.stdout.splitlines()[:1]

    out = first.stdout
    for n, (label, reply) in enumerate(WALK, 1):
        seen = re.search(r"Question \d+ of \d+ - (.+)", out)
        assert seen and seen.group(1).strip() == label, (n, out.splitlines()[:1])
        step = _call(skill, home, _agent_args(templates, "answer", run_dir,
                                              reply=reply, msg_id="q-%02d" % n))
        assert step.returncode == 0, (label, step.returncode, step.stdout, step.stderr)
        out = step.stdout
    assert out.startswith("Here is what you picked:"), out.splitlines()[:1]
    done = _call(skill, home, _agent_args(templates, "answer", run_dir,
                                          reply="yes", msg_id="q-confirm"))
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert done.stdout.strip() == "Locked in. I am starting now."

    # hand off to the engine, with the fake KIE worker the test owns
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
    guard_path = os.environ.get("PYTHONPATH", "")
    env_extra = {
        "PYTHONPATH": (guard_path + os.pathsep + str(site)) if guard_path else str(site),
        "DS_TEST_CORE": str(skill / "scripts" / "core"),
    }
    with FakeKie(seconds=0.0) as kie:
        env_extra["DS_TEST_FAKE_KIE"] = kie.url
        resume = _call(skill, home, _agent_args(templates, "resume", run_dir),
                       env_extra=env_extra)
    assert resume.returncode == 0, (resume.returncode, resume.stdout, resume.stderr)
    env = json.loads(resume.stdout)
    assert env["outcome"] == "ok" and env["data"]["ran"] is True, env
    assert env["next_action"] == "Everything is done. Your video is ready."

    # status carries the fake order from the engine's finish to the client
    final = _call(skill, home, _agent_args(templates, "status", run_dir))
    assert final.returncode == 0, (final.returncode, final.stdout, final.stderr)
    assert "Everything is done. Your video is ready." in final.stdout
    assert "What it is waiting for: Nothing. The run is finished." in final.stdout


# ── U24a-A7  R-RUN-2 ────────────────────────────────────────────────────────
def quickstart_agent_work_problems(text):
    """R-RUN-2: no instruction to write a prompt or send a KIE job."""
    low = text.lower()
    bad = []
    for needle in ("kie_dispatch", "createtask", "api.kie.ai", "/jobs/createtask"):
        if needle in low:
            bad.append("names %r" % needle)
    for rx in (r"\b(write|writes|writing|draft|drafts)\s+(a\s+|the\s+|every\s+|each\s+)?prompt\b",
               r"\b(write|send)\b[^.\n]{0,40}\bprompt\b",
               r"\b(call|invoke|run)\b[^.\n]{0,30}\bkie_dispatch\b",
               r"\bsend\b[^.\n]{0,30}\bkie\b"):
        m = re.search(rx, low)
        if m:
            bad.append("instruction %r" % m.group(0))
    return bad


def test_u24a_a7_r_run_2_agent_talks_engine_works(install):
    skill = install["skill"]
    text = (skill / QUICKSTART).read_text(encoding="utf-8")
    assert quickstart_agent_work_problems(text) == []
    assert "The engine writes the words" in text
    assert "You never do that work yourself" in text
    # planted: a prompt-writing line or a KIE dispatch line turns the scan red
    planted = text + "\nWrite a prompt for each shot and call kie_dispatch.\n"
    assert quickstart_agent_work_problems(planted)
    assert quickstart_agent_work_problems(text + "\nCall kie_dispatch for the clip.\n")


# ── U24a-A8  T04-24 ─────────────────────────────────────────────────────────
def test_u24a_a8_t04_24_full_message_list_rules_and_planted_code(install):
    skill = install["skill"]
    doc = _doc(skill)
    codes = list_client_error_codes(skill)
    assert t04_24_problems(doc, codes) == []
    # planted: a code with no message fails
    bad = t04_24_problems(doc, list(codes) + ["PLANTED_NO_MESSAGE"])
    assert any("PLANTED_NO_MESSAGE" in line for line in bad), bad
    # planted: a hard sentence fails the reading level
    planted = copy.deepcopy(doc)
    planted["messages"]["no-ledger"]["what_went_wrong"] = (
        "Authentication credential invalidated due to configuration discrepancy on server.")
    bad = t04_24_problems(planted, codes)
    assert any("grade" in line for line in bad), bad
    # planted: a code name inside the words fails
    planted = copy.deepcopy(doc)
    planted["messages"]["no-ledger"]["what_went_wrong"] = "The step stopped with NO_LEDGER today. Your work is safe."
    bad = t04_24_problems(planted, codes)
    assert any("code-like" in line or "code name" in line for line in bad), bad
    # planted: no way forward fails
    planted = copy.deepcopy(doc)
    planted["messages"]["no-ledger"]["what_to_do"] = "Sorry."
    bad = t04_24_problems(planted, codes)
    assert any("plain action" in line for line in bad), bad


# ── U24a-A9  T04-29 ─────────────────────────────────────────────────────────
def test_u24a_a9_t04_29_stuck_unknown_sends_follow_up_and_operator_notice_at_15(
        install, tmp_path, monkeypatch):
    factory = install["factory"]
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    run_dir, clock, _result, _run = _planted_unknown(install, tmp_path, tag="a9")
    # before minute 15: nothing is sent
    clock.now += 15 * 60 - 1
    assert factory.trouble_tick(run_dir, clock=clock.time) == []
    clock.now += 1
    events = factory.trouble_tick(run_dir, clock=clock.time)
    client = [e for e in events if e["to"] == "client"]
    operator = [e for e in events if e["to"] == "operator"]
    assert len(client) == 1 and len(operator) == 1, events
    msg = client[0]["message"]
    assert {k: msg[k] for k in PARTS} == STILL_STUCK_PARTS
    assert msg["what_went_wrong"] == "That part of your video is still stuck."
    assert operator[0]["notice"]["raw_detail"] == (
        "UDEFINED_BACKEND_CODE: odd reply from the server")
    assert operator[0]["notice"]["code"] == "problem-still-stuck"

    # fixed before minute 15: neither goes out
    fixed_dir, fixed_clock, _, _fixed_run = _planted_unknown(install, tmp_path, tag="a9fix")
    fixed_run = install["ledger"].Ledger(fixed_dir, fixed_clock.time)
    fixed_run.move("clip-01", "sending")
    fixed_run.move("clip-01", "sent", job={"task_id": "t-f", "twin": False, "sent_at": 0})
    fixed_run.move("clip-01", "landed", "checked", "done")
    fixed_clock.now += 15 * 60
    assert factory.trouble_tick(fixed_dir, clock=fixed_clock.time) == []
    assert not (fixed_dir / "control" / "client-notices.jsonl").exists()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
