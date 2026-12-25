#!/usr/bin/env python3
"""U27: picture prompts and the picture makers - the face first, the right maker, one burst of words.

Covers R-REF-5, R-REF-6 and R-REF-7. Every run is the real engine on a clean install: a fresh scratch
folder with the skill, the model lists and Skill 74 copied from the branch under test, a scratch home
and no old run folders. The words and the looks come from the fake writer, the pictures from the fake
KIE on this computer; no network, no key, no model and no spend.

A fake picture is a file that holds the prompt it was made from, so the fake eyes can really compare
two of them: whoever "This is NAME." says is in the picture. Songs, clips and the join are not part of
this unit: the song question stays open and a small stand-in lands the songs.

What this cannot prove: that a real vision model knows a face again (that is the paid run), and that
Skill 74's prompt gate lets a prompt this short through. The gate is off here, as in every test that
sends to the fake KIE; on, it asks for 80 percent of the longest prompt a model takes.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u27.py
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
import base64
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = {"image": "66-kie-image", "video": "67-kie-video", "audio": "68-kie-audio"}
GB = 1024 ** 3
GPT, NANO = "gpt-image-2-6", "nano-banana-3"
SUN, SUN_FED = GPT + "/sunburst-text-to-image", GPT + "/sunburst-image-to-image"
FLARE = GPT + "/flare-text-to-image"
PARTS = ("decisions", "eyes", "ladder", "meter", "pictures", "reference_planner", "sender", "story",
         "writers")

STORY = """## STORY
1. MAYA opens the KITCHEN before dawn and counts every dollar in the till.
2. TASHA walks into the KITCHEN with a box and asks MAYA to teach the class.
3. MAYA packs the last COOKIE KIT alone.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face, freckles
Hair: dark braids tied back with a red scarf
Build: short and strong
Voice: low, warm and steady
Outfits:
- denim apron over a cream sweater

### TASHA
Age: 41
Face: olive skin, sharp cheekbones
Hair: short black curls
Build: tall and slim
Voice: bright and quick
Outfits:
- mustard cardigan and black trousers

## PLACES
### KITCHEN
What it looks like: a small tidy baking kitchen with a steel counter
Day: morning light through a wide window

## KEY PROPS
### RED APRON
What it is: a worn denim apron with a pocket full of wooden spoons

## PRODUCT
### COOKIE KIT
What it is and what its label says: a red tin of cookie cutters; the label reads Cookie Kit

## LOOK
Warm amber light, soft shadows, gentle handheld camera, hopeful mood.
"""
PLAN = """MAYA | crying, close on the face | scene 1 | she counts the till and it is not enough
COOKIE KIT | held in a hand | scene 3 | it is what she packs"""
#: The library of this story: what each picture is, and who has to be fed into it (R-REF-5).
FED = {"face-01": [], "face-02": [], "body-01": ["face-01"], "body-02": ["face-02"],
       "view-01": ["face-01"], "group-01": ["face-01", "face-02"], "place-01": [], "prop-01": [],
       "product-01": [], "view-02": ["product-01"], "style-01": []}
#: The rule table of R-REF-6 for a client who picked GPT Image 2.6.
TABLE = {"face-01": SUN, "face-02": SUN, "body-01": SUN_FED, "body-02": SUN_FED, "view-01": SUN_FED,
         "view-02": SUN_FED, "place-01": SUN, "prop-01": SUN, "style-01": SUN, "product-01": FLARE,
         "group-01": NANO}
OF_ONE = ["body-01", "body-02", "view-01"]                 # the other pictures of one person
ORDER = {"video": "music", "length_s": 45, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 1, "products": 1, "see": []}
GOOD = json.dumps({"people": "yes", "place": "yes", "broken": "no"})
BAD = json.dumps({"people": "yes", "place": "yes", "broken": "yes"})


# ── a clean install, and a run on it ────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u27-clean-install") / "skills"
    junk = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(SKILL, skills / SKILL.name, ignore=junk)
    shutil.copytree(SKILLS / "74-kie-live-adapter", skills / "74-kie-live-adapter", ignore=junk)
    for name in LISTS.values():
        (skills / name).mkdir()
        shutil.copy(SKILLS / name / "models.json", skills / name)
    (skills / "shared-utils").mkdir()
    for path in (SKILLS / "shared-utils").iterdir():
        if path.suffix in (".py", ".sh"):
            shutil.copy(path, skills / "shared-utils")
    sys.path[:0] = [str(skills / SKILL.name / "scripts" / "core"), str(skills / "shared-utils")]
    from engine import (decisions, eyes, ladder, ledger, meter, pictures, planner,
                        reference_planner, sender, story, writers)
    from engine.testing.fake_kie import FakeKie
    from engine.testing.fake_writer import FakeWriter
    assert Path(pictures.__file__).resolve().is_relative_to(skills.resolve())
    return SimpleNamespace(
        skills=skills, skill=skills / SKILL.name, decisions=decisions, eyes=eyes, ladder=ladder,
        ledger=ledger, meter=meter, pictures=pictures, planner=planner, refs=reference_planner,
        sender=sender, story=story, writers=writers, FakeKie=FakeKie, FakeWriter=FakeWriter,
        workers=ledger._workers)


class Studio:
    """Whole runs on the real engine, with every part a picture goes through."""

    def __init__(self, install, folder, monkeypatch, kie, writer):
        self.at, self.folder, self.patch, self.kie, self.writer = (
            install, folder, monkeypatch, kie, writer)
        self.barrier, self.waited = None, set()            # see together()
        writer.words = self.words
        writer.on("WRITE bible", text=STORY)
        writer.on("WRITE reference-plan", text=PLAN)
        kie.on("", ext=".png")                             # planted rules go in front of this one

    def plan(self, name="run", vision="fake-eyes", **more):
        road = {"url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        eyes = {"url": road["url"], "model": vision, "modalities": ["text", "vision"]}
        return self.at.planner.plan(self.folder / name, dict(
            ORDER, writer=road, vision=eyes if vision else None, **more)).folder

    def bad(self, text, **rule):
        """Plant a rule on the fake KIE in front of the usual one."""
        self.kie.on(text, **rule)
        self.kie.rules.insert(0, self.kie.rules.pop())

    def engine(self, folder, *front):
        """Work the run until nothing moves by itself; gives back the run read from the disk."""
        self.patch.setenv("DSAF_GOVERNOR_DIR", str(folder / "counter"))    # its own 20 in 10 s
        until, door = time.monotonic() + 120, self.at.sender.Sender()

        def in_time(run):
            assert time.monotonic() < until, "the run never came to rest"
            return False
        found = {w.__module__.split(".")[-1]: w for w in self.at.workers()}
        parts = [door.work if name == "sender" else found[name] for name in PARTS]
        self.patch.setattr(self.at.ledger, "_workers", lambda: [*front, *parts, rest, in_time])
        told = self.at.ledger.engine(sleep=lambda seconds: time.sleep(0.005))
        assert "error" not in told[str(folder)], told[str(folder)]
        return self.at.ledger.Ledger(folder)

    def words(self, body):
        """The fake writer, the fake checker and the fake eyes."""
        said = body["messages"][-1]["content"]
        if isinstance(said, list):                         # a look: the question, then the pictures
            if said[0]["text"].startswith("LOOK: "):
                return GOOD
            first, second = [who_is_in(picture) for picture in pictures_in(body)]
            return json.dumps({"same": "yes" if first and first == second else "no"})
        head = said.split("\n")[0]
        if head.startswith("CHECK "):
            return "PASS"
        found = re.fullmatch(r"WRITE (?:prompt-(?!clip|pictures)|rewrite-)(.*)", head)
        if not found:
            return "Fake words for: %s" % head
        if self.barrier and head not in self.waited:
            self.waited.add(head)
            try:
                self.barrier.wait()
            except threading.BrokenBarrierError:
                pass
        if "rewrite" in head:                              # the same person, in other words
            old = re.search(r"Old prompt: \[(.*?)\](?: This is (\w+)\.)?", said)
            return picture_words(old[1], old[2], 800)
        about = said.split("\n")[1]                        # the brief's first line names the picture
        return picture_words(found[1], next((who for who in ("MAYA", "TASHA") if who in about), None))


def picture_words(name, who, size=900):
    said = "[%s] %s" % (name, "This is %s. " % who if who else "")
    return (said + "Soft light falls on the scene from the left side. " * 40)[:size].strip()


def pictures_in(body):
    return [base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
            for part in body["messages"][-1]["content"][1:]]


def who_is_in(picture):
    found = re.search(rb"This is ([A-Z ]+)\.", picture)
    return found and found[1]


def rest(run):
    """The stand-in for the units that make the songs: whatever is no picture lands at once."""
    for name, item in list(run.items.items()):
        about = run.items.get(item.get("checks")) or {}
        if (item["status"] == "ready" and item["kind"] not in ("picture", "text")
                and about.get("kind") != "picture" and name != "library"):
            if item["kind"] in ("sound", "timing", "split", "clip"):
                run.send(name, lambda task="task-" + name: task)
            run.land(name)
    return False


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    a = install
    with a.FakeKie() as kie, a.FakeWriter() as writer:
        (tmp_path / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": tmp_path / "openclaw", "OPENCLAW_DATA_ROOT": tmp_path / "data",
                "KIE_LIVE_CACHE_DIR": tmp_path / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
                "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(a.sender, "LOOK_GAPS_S", ((float("inf"), 0.01),))
        monkeypatch.setattr(a.eyes, "LOOK_AGAIN_S", (0,))
        monkeypatch.setattr(a.eyes, "FFPROBE", ["no-such-program"])
        monkeypatch.setattr(a.decisions, "FACES", {})      # no chat and no board in this test
        monkeypatch.setattr(a.decisions, "AWAKE_S", 0)     # and the engine does not sit and wait
        monkeypatch.setattr(a.meter, "METER", a.meter.Meter(
            memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
            disk=lambda folder: 10 ** 12))
        a.writers._POOLS.clear()
        yield Studio(a, tmp_path / "openclaw" / "drama-runs", monkeypatch, kie, writer)


# ── reading a run back ──────────────────────────────────────────────────────

def lines_of(run):
    return [json.loads(line) for line in run.path.read_text(encoding="utf-8").splitlines()]


def sends_of(kie, name):
    """Every request KIE got for this picture, oldest first."""
    return [s for s in kie.sends if "[%s]" % name in s["input"]["prompt"]]


def files_fed(send):
    """The names of the pictures a request carries, whichever field its maker has for them."""
    links = send["input"].get("input_urls") or send["input"].get("image_input") or []
    return [link.rsplit("/", 1)[1] for link in links]


def looks_at(writer, word, name):
    return [n for n, call in enumerate(writer.calls)
            if isinstance(call["body"]["messages"][-1]["content"], list)
            and call["body"]["messages"][-1]["content"][0]["text"].startswith(
                ("%s: %s " % (word, name), "%s: %s." % (word, name)))]


def all_made(run):
    pictures = {n: i for n, i in run.items.items() if i["kind"] == "picture"}
    left = {n: (i["status"], i.get("error")) for n, i in pictures.items() if i["status"] != "done"}
    assert not left, left
    return pictures


def face_problems(run, sends):
    """R-REF-5: every request that does not carry the faces it must, or is a group on another maker."""
    bad = []
    for name, faces in FED.items():
        for send in sends[name]:
            if files_fed(send) != [Path(run.items[face]["file"]).name for face in faces]:
                bad.append("%s carries %s" % (name, files_fed(send)))
            if name.startswith("group") and send["model"] != NANO:
                bad.append("%s went to %s" % (name, send["model"]))
    return bad


def without(send, **changes):
    return dict(send, input=dict(send["input"], **changes))


# ── U27-A1  R-REF-5: faces stay the same ────────────────────────────────────

@pytest.mark.parametrize("pick", [None, GPT, NANO])
def test_u27_a1_r_ref_5_the_face_goes_into_every_other_picture_and_a_group_is_nano_banana_3(
        studio, pick):
    run = studio.engine(studio.plan(picture_maker=pick) if pick else studio.plan())
    assert set(all_made(run)) == set(FED)
    sends = {name: sends_of(studio.kie, name) for name in FED}
    assert {name: len(found) for name, found in sends.items()} == dict.fromkeys(FED, 1)
    assert face_problems(run, sends) == []

    # the face is there before anything is made from it
    told = [(line["item"], line["to"]) for line in lines_of(run) if line["event"] == "move"]
    for name, faces in FED.items():
        for face in faces:
            assert told.index((face, "landed")) < told.index((name, "sending")), (face, name)

    # planted: a full body with no face, one with the other person's, a group on the client's maker
    body, other, group = sends["body-01"][0], sends["body-02"][0], sends["group-01"][0]
    field = "image_input" if pick == NANO else "input_urls"
    assert face_problems(run, dict(sends, **{"body-01": [without(body, **{field: []})]}))
    assert face_problems(run, dict(sends, **{"body-01": [without(
        body, **{field: other["input"][field]})]}))
    assert face_problems(run, dict(sends, **{"group-01": [dict(group, model=SUN_FED)]}))
    assert face_problems(run, dict(sends, **{"group-01": [without(
        group, image_input=group["input"]["image_input"][:1])]}))


def test_u27_a1_r_ref_5_a_planted_picture_of_a_different_face_is_flagged(studio):
    studio.bad("[body-01]", times=1, data=b"This is SOMEBODY ELSE.", ext=".png")
    run = studio.engine(studio.plan())
    all_made(run)
    # each other picture of one person got one question, with the face picture first
    for name in OF_ONE:
        asked = looks_at(studio.writer, "SAME PERSON", name)
        assert len(asked) == (2 if name == "body-01" else 1), name
        body = studio.writer.calls[asked[-1]]["body"]
        said = body["messages"][-1]["content"][0]["text"]
        assert "Is this the same person? yes or no" in said and said.count("?") == 1
        face = run.items[FED[name][0]]
        assert pictures_in(body) == [Path(face["file"]).read_bytes(),
                                     Path(run.items[name]["file"]).read_bytes()]
        assert run.items[name]["same_person"] == {
            "file": run.items[name]["file"], "face": face["file"], "same": True}
        assert studio.writer.calls[asked[0]]["model"] == "fake-eyes"       # not the prompt's writer
    for name in set(FED) - set(OF_ONE):
        assert looks_at(studio.writer, "SAME PERSON", name) == [], name

    # the stranger was flagged, never got as far as the usual look, and was made again
    first, second = looks_at(studio.writer, "SAME PERSON", "body-01")
    assert who_is_in(pictures_in(studio.writer.calls[first]["body"])[1]) == b"SOMEBODY ELSE"
    flagged = [line for line in lines_of(run) if line.get("to") == "retry"]
    assert [(line["item"], line["error"]) for line in flagged] == [
        ("body-01", "look failed: not the same person as the face picture")]
    assert flagged[0]["same_person"]["same"] is False
    looked = looks_at(studio.writer, "LOOK", "body-01")
    assert len(looked) == 1 and looked[0] > second
    assert len(sends_of(studio.kie, "body-01")) == 2
    assert who_is_in(Path(run.items["body-01"]["file"]).read_bytes()) == b"MAYA"


def test_u27_a1_r_ref_5_a_picture_made_again_is_matched_again_before_the_usual_look(studio):
    """The usual look says no to the first full body; the second one meets both looks again."""
    studio.writer.on("LOOK: body-01", text=BAD, times=1)
    run = studio.engine(studio.plan())
    all_made(run)
    same, usual = (looks_at(studio.writer, word, "body-01") for word in ("SAME PERSON", "LOOK"))
    assert len(same) == len(usual) == 2
    assert same[0] < usual[0] < same[1] < usual[1]


@pytest.mark.parametrize("vision", [None, "fake-writer"])
def test_u27_a1_r_ref_5_with_nobody_to_look_everything_is_still_made(studio, vision):
    """No vision model on the computer, or only the one that wrote the words."""
    all_made(studio.engine(studio.plan(vision=vision)))
    assert len(studio.kie.sends) == len(FED)
    assert not [call for call in studio.writer.calls
                if isinstance(call["body"]["messages"][-1]["content"], list)]


def test_u27_a1_r_ref_5_an_answer_nobody_can_read_costs_no_new_picture(studio):
    studio.writer.on("SAME PERSON: body-01", busy=True, times=2)           # the road is quiet twice
    studio.writer.on("SAME PERSON: body-02", text="Well, hard to say.")    # never a yes or a no
    run = studio.engine(studio.plan())
    all_made(run)
    assert len(looks_at(studio.writer, "SAME PERSON", "body-01")) == 3
    assert run.items["body-01"]["same_person"]["same"] is True
    assert len(looks_at(studio.writer, "SAME PERSON", "body-02")) == 3
    assert run.items["body-02"]["same_person"]["same"] is None
    assert [len(sends_of(studio.kie, name)) for name in ("body-01", "body-02")] == [1, 1]
    assert len(looks_at(studio.writer, "LOOK", "body-02")) == 1            # eyes.py still looks


def test_u27_a1_r_ref_5_a_look_that_ends_in_the_middle_of_a_turn_is_not_forgotten(install):
    """The engine rests when nobody has anything going. What such a look found is for the next turn."""
    part = install.pictures.SamePerson()
    part.busy.add(("run", "body-01"))

    class Items(dict):
        def values(self):
            part.busy.clear()                              # the look ends while the turn is reading
            return super().values()
    assert part.work(SimpleNamespace(folder="run", items=Items())) is True
    assert part.work(SimpleNamespace(folder="run", items=Items())) is False


def test_u27_a1_r_ref_5_a_face_the_client_changed_goes_into_everything_made_from_it(studio):
    a = studio.at
    folder = studio.plan(see=["pictures"])
    run = studio.engine(folder)
    for words in ("longer hair", "a green scarf"):
        faces = [i["id"] for i in run.items.values() if i["id"].startswith("face-01")]
        a.decisions.ask(run, "pictures-ok", show=[
            {"item": faces[-1], "file": run.items[faces[-1]]["file"]}])
        card = [d for d in run.decisions.values() if d["status"] == "open"][0]
        assert a.decisions.answer(folder, card["id"], "Change it: " + words, "question box")["saved"]
        run = studio.engine(folder)
    all_made(run)
    # the words for the new face keep the first change too, and say who it is from the bible
    asked = run.items["prompt-face-01-v3"]["brief"]
    assert "longer hair Then: a green scarf" in asked and "freckles" in asked
    assert "longer hair" not in run.items["prompt-face-02"]["brief"]
    for name in ("body-01-v3", "view-01-v3", "group-01-v3"):
        files = [one["file"] for one in list(run.items[name]["request"]["input"].values())[-1]]
        assert files[0] == run.items["face-01-v3"]["file"], name
    assert len(looks_at(studio.writer, "SAME PERSON", "body-01-v3")) == 1


def test_u27_a1_r_ref_5_a_changed_photo_of_the_star_is_made_from_the_photo(studio):
    a = studio.at
    folder = studio.plan(see=["pictures"], star_photos=["uploads/star.png"])
    (folder / "uploads").mkdir()
    (folder / "uploads" / "star.png").write_bytes(b"This is MAYA. The client's own photo.")
    run = studio.engine(folder)
    all_made(run)
    assert sends_of(studio.kie, "face-01") == []           # the photo is the face
    assert files_fed(sends_of(studio.kie, "body-01")[0]) == ["star.png"]
    a.decisions.ask(run, "pictures-ok", show=[{"item": "face-01", "file": run.items["face-01"]["file"]}])
    a.decisions.answer(folder, "pictures-ok", "Change it: let her smile", "question box")
    run = studio.engine(folder)
    all_made(run)
    new = sends_of(studio.kie, "face-01-v2")
    assert [(send["model"], files_fed(send)) for send in new] == [(SUN_FED, ["star.png"])]
    assert "Image1 = MAYA, face." in run.items["prompt-face-01-v2"]["brief"]


# ── U27-A2  R-REF-6: the client picks the picture maker ─────────────────────

def maker_problems(kie, install, pick):
    """Every request on another maker than the rule table's, or with a field its maker has not."""
    rows = {m["canonical_model_id"]: m for m in json.loads(
        (install.skills / LISTS["image"] / "models.json").read_text(encoding="utf-8"))["models"]}
    bad = []
    for name, model in TABLE.items():
        want = NANO if pick == NANO else model
        sends = sends_of(kie, name)
        if not sends:
            bad.append("%s was never asked for" % name)
        for send in sends:
            if send["model"] != want:
                bad.append("%s went to %s, want %s" % (name, send["model"], want))
            fields = set(rows[send["model"]]["control_fields"]) | {"prompt"}
            if set(send["input"]) - fields:
                bad.append("%s has no field %s" % (
                    send["model"], sorted(set(send["input"]) - fields)))
    return bad


@pytest.mark.parametrize("pick", [None, GPT, NANO])
def test_u27_a2_r_ref_6_the_model_follows_the_answer_and_the_rule_table(studio, pick):
    all_made(studio.engine(studio.plan(picture_maker=pick) if pick else studio.plan()))
    kie = studio.kie
    assert maker_problems(kie, studio.at, pick) == []
    models = {name: sends_of(kie, name)[0]["model"] for name in TABLE}
    if pick != NANO:                                       # the spec's own three examples
        assert "sunburst" in models["face-01"] and "flare" in models["product-01"]
    assert models["group-01"] == NANO
    # planted: the check goes red for the other answer, for a wrong version and for a wrong field
    assert maker_problems(kie, studio.at, GPT if pick == NANO else NANO)
    planted = dict(sends_of(kie, "product-01")[0], model=SUN_FED)
    planted["input"] = dict(planted["input"], mask="x")
    kie.sends.append(planted)
    assert any("no field" in line for line in maker_problems(kie, studio.at, pick))
    assert any("product-01 went to" in line for line in maker_problems(kie, studio.at, pick))


def test_u27_a2_r_ref_6_words_that_must_be_read_are_flare(install):
    model_for = install.pictures.model_for
    for shot in ("product", "cover", "end-card"):
        assert model_for(GPT, shot, []) == FLARE
        assert model_for(GPT, shot, ["another picture"]) == SUN_FED        # stronger across edits
        assert model_for(NANO, shot, []) == NANO
    ids = {m["canonical_model_id"] for m in json.loads(
        (install.skills / LISTS["image"] / "models.json").read_text(encoding="utf-8"))["models"]}
    assert {SUN, SUN_FED, FLARE, NANO} <= ids


@pytest.mark.parametrize("pick, limit, last", [
    (GPT, None, NANO), (NANO, None, SUN_FED), (NANO, 500.0, NANO)])
def test_u27_a2_r_ref_6_a_picture_that_fails_changes_maker_and_keeps_the_face(
        studio, pick, limit, last):
    """The ladder's step 3 is the other maker. The request has to fit that maker: its own field for
    the pictures, the face still in it. People together stay on Nano Banana 3, and a limit keeps a
    picture off a maker whose price nobody knows."""
    for name in ("body-01", "group-01"):
        studio.bad("[%s]" % name, times=4, fail=True)
    studio.writer.on("WRITE rewrite-body-01-1", text="[body-01] Too short.", times=1)
    more = {"spend_limit_usd": limit} if limit else {}
    run = studio.engine(studio.plan(picture_maker=pick, **more))
    all_made(run)
    own = NANO if pick == NANO else SUN_FED
    assert [send["model"] for send in sends_of(studio.kie, "body-01")] == [own] * 4 + [last]
    assert [send["model"] for send in sends_of(studio.kie, "group-01")] == [NANO] * 5
    assert face_problems(run, {name: sends_of(studio.kie, name) for name in FED}) == []
    final = sends_of(studio.kie, "body-01")[-1]["input"]
    assert ("image_input" in final, "input_urls" in final) == (last == NANO, last != NANO)
    assert [d["id"] for d in run.decisions.values()] == []
    # the words the ladder asked for again are in the range too
    again = Path(run.items["rewrite-body-01-1"]["file"]).read_text(encoding="utf-8")
    assert 600 <= len(again) <= 1500 and final["prompt"] == again


def picture_list(install, folder, monkeypatch, edit):
    """This install's list of picture makers with a change in it, put where the engine reads it."""
    doc = json.loads((install.skills / LISTS["image"] / "models.json").read_text(encoding="utf-8"))
    edit({m["canonical_model_id"]: m for m in doc["models"]})
    doc["models"] = [m for m in doc["models"] if not m.get("gone")]
    path = folder / "image.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(install.ladder, "LISTS", dict(install.ladder.LISTS, image=path))


def money_of(run):
    return [d for d in run.decisions.values() if d["kind"] == "money"]


def test_u27_a2_a_limit_and_an_unknown_price_is_one_question_and_nothing_is_sent(studio):
    a, kie = studio.at, studio.kie
    yes = studio.plan("yes", spend_limit_usd=500.0)
    for _ in range(3):                                     # however often the engine runs
        run = studio.engine(yes)
        assert kie.sends == [] and len(money_of(run)) == 1
    card = money_of(run)[0]
    assert card["status"] == "open" and card["recommended"] is None
    assert run.items["face-01"]["status"] == "ready" and not run.items["face-01"].get("request")
    # every line on the card is one of the skill's own client messages
    words = json.loads((a.skill / "references" / "client-messages.json").read_text(
        encoding="utf-8"))["messages"]
    money = words["problem-more-money"]
    assert card["parts"] == [words["UNKNOWN_PRICE"]["what_went_wrong"],
                             money["what_to_do"].replace("{limit}", "$500.00"),
                             money["getting_back_on_track"]]
    # yes: everything is made, and nothing is asked again
    assert a.decisions.answer(yes, card["id"], "Yes", "question box")["saved"]
    run = studio.engine(yes)
    all_made(run)
    assert len(kie.sends) == len(FED) and [d["status"] for d in money_of(run)] == ["answered"]
    # no: nothing is ever sent
    kie.sends.clear()
    no = studio.plan("no", spend_limit_usd=500.0)
    studio.engine(no)
    assert a.decisions.answer(no, card["id"], "No", "question box")["saved"]
    for _ in range(2):
        run = studio.engine(no)
        assert kie.sends == [] and len(money_of(run)) == 1


def test_u27_a2_a_yes_to_the_known_part_of_the_price_is_no_yes_to_the_unknown_part(studio):
    folder = studio.plan(spend_limit_usd=0.01)             # the clips alone cost more than this
    run = studio.engine(folder)
    assert [d["id"] for d in money_of(run)] == ["money-pictures"] and studio.kie.sends == []
    studio.at.decisions.answer(folder, "money-pictures", "Yes", "question box")
    run = studio.engine(folder)
    assert [d["status"] for d in money_of(run)] == ["answered", "open"] and studio.kie.sends == []
    studio.at.decisions.answer(folder, money_of(run)[1]["id"], "Yes", "question box")
    all_made(studio.engine(folder))


def test_u27_a2_a_known_price_asks_nothing(studio):
    run = studio.engine(studio.plan(spend_limit_usd=500.0, picture_maker=NANO))
    all_made(run)
    assert money_of(run) == [] and len(studio.kie.sends) == len(FED)


def test_u27_a2_one_yes_on_the_planners_card_covers_the_pictures(studio, tmp_path, monkeypatch):
    """With no price for the clips either, that card has named the pictures already."""
    videos = json.loads((studio.at.skills / LISTS["video"] / "models.json").read_text(
        encoding="utf-8"))
    for row in videos["models"]:
        row.pop("pricing", None)
    (tmp_path / "video.json").write_text(json.dumps(videos), encoding="utf-8")
    monkeypatch.setattr(studio.at.ladder, "LISTS", dict(
        studio.at.ladder.LISTS, video=tmp_path / "video.json"))
    folder = studio.plan(spend_limit_usd=500.0)
    run = studio.engine(folder)
    assert studio.kie.sends == [] and "pictures" in money_of(run)[0]["ask"]
    studio.at.decisions.answer(folder, money_of(run)[0]["id"], "Yes", "question box")
    run = studio.engine(folder)
    all_made(run)
    assert [d["id"] for d in money_of(run)] == ["money-pictures"]


def test_u27_a2_the_limits_are_the_model_lists_own(studio, tmp_path, monkeypatch):
    def edit(rows):
        rows[SUN]["owner_prompt_cap_chars"] = 1000         # a maker that takes shorter words
        rows[NANO]["reference_images_max"] = 1             # and one that takes one picture
        rows[FLARE]["gone"] = True                         # and one that is not in the list
    picture_list(studio.at, tmp_path, monkeypatch, edit)
    run = studio.engine(studio.plan())
    assert run.items["prompt-face-01"]["max_chars"] == 1000
    assert "600 to 1000 characters" in run.items["prompt-face-01"]["brief"]
    assert run.items["prompt-body-01"]["max_chars"] == 1500
    left = {n: i for n, i in run.items.items() if i["kind"] == "picture" and i["status"] != "done"}
    assert set(left) == {"group-01", "product-01", "view-02"}
    for name in ("group-01", "product-01"):                # not cut down in silence, not sent
        assert sends_of(studio.kie, name) == [] and "model list" in left[name]["error"]


# ── U27-A3  R-REF-7: picture prompts are short and all written at once ──────

def together(studio, count, seconds):
    """Make every first draft of a picture prompt wait until all of them are being written."""
    studio.waited, studio.barrier = set(), threading.Barrier(count, timeout=seconds)


def spans(run):
    """prompt -> (when its writing began, when it landed), for the picture prompts."""
    out = {}
    for line in lines_of(run):
        if line["event"] == "move" and re.match(r"prompt-(?!clip|pictures)", line["item"]):
            if line["to"] in ("writing", "landed"):
                out.setdefault(line["item"], {}).setdefault(line["to"], line["at"])
    return {name: (told["writing"], told["landed"]) for name, told in out.items()}


def burst_problems(spans):
    """R-REF-7: every way these prompts were not written in one burst."""
    first, last = min(s for s, _ in spans.values()), max(e for _, e in spans.values())
    bad = ["the last was done %.0f s after the first began" % (last - first)] * (last - first > 60)
    done = min(e for _, e in spans.values())
    return bad + ["%s began after another was done" % n for n, (s, _) in spans.items() if s > done]


def length_problems(run):
    """R-REF-7: every picture prompt that is not 600 to 1,500 characters."""
    sizes = {name: len(Path(item["file"]).read_text(encoding="utf-8"))
             for name, item in run.items.items() if re.match(r"prompt-(?!clip|pictures)", name)}
    assert set(sizes) == {"prompt-" + name for name in FED}
    return ["%s: %d" % pair for pair in sizes.items() if not 600 <= pair[1] <= 1500]


def test_u27_a3_r_ref_7_every_picture_prompt_is_written_in_one_burst(studio):
    together(studio, len(FED), 60)
    run = studio.engine(studio.plan())
    all_made(run)
    assert not studio.barrier.broken                       # all of them were open at one moment
    assert len(spans(run)) == len(FED) and burst_problems(spans(run)) == []
    assert burst_problems({"a": (0, 61), "b": (1, 5)}) and burst_problems({"a": (0, 5), "b": (6, 9)})

    # planted: each prompt waits for the one before it
    def one_by_one(run):
        prompts = ["prompt-" + name for name in FED if "prompt-" + name in run.items]
        for before, name in zip(prompts, prompts[1:]):
            item = run.items[name]
            if item["status"] == "todo" and before not in item["waits_for"]:
                run.note(name, waits_for=item["waits_for"] + [before])
        return False
    together(studio, len(FED), 0.5)
    run = studio.engine(studio.plan("slow"), one_by_one)
    assert studio.barrier.broken and burst_problems(spans(run))


def test_u27_a3_r_ref_7_every_prompt_is_600_to_1500_characters(studio):
    studio.writer.on("WRITE prompt-face-01", text=picture_words("face-01", "MAYA", 400), times=1)
    studio.writer.on("WRITE prompt-place-01", text=picture_words("place-01", None, 1700), times=1)
    run = studio.engine(studio.plan())
    all_made(run)
    assert length_problems(run) == []
    wrote = [call["body"]["messages"][-1]["content"] for call in studio.writer.calls]
    for name, why in (("face-01", "shorter than 600"), ("place-01", "longer than 1500")):
        drafts = [said for said in wrote if str(said).startswith("WRITE prompt-%s\n" % name)]
        assert len(drafts) == 2 and why in drafts[1], name             # sent back with the reason
    # planted: the check goes red for a prompt that is too short or too long
    for size in (599, 1501):
        Path(run.items["prompt-style-01"]["file"]).write_text("x" * size, encoding="utf-8")
        assert length_problems(run) == ["prompt-style-01: %d" % size]


#: What each brief must hold from the bible, and what only its own template says.
SAYS = {
    "face-01": ["MAYA, face", "Age: 34", "freckles", "red scarf", "Head and shoulders"],
    "body-02": ["TASHA, full body, mustard cardigan", "olive skin", "Image1 = TASHA, face.",
                "head to toe"],
    "place-01": ["the KITCHEN", "steel counter", "Warm amber light", "no people"],
    "prop-01": ["the RED APRON", "wooden spoons", "alone"],
    "product-01": ["the COOKIE KIT", "the label reads Cookie Kit", "every word on it can be read"],
    "style-01": ["Warm amber light", "sets the colours and the light", "no people"],
    "group-01": ["MAYA and TASHA together, in the KITCHEN", "Image1 = MAYA, face. Image2 = TASHA, "
                 "face.", "freckles", "sharp cheekbones", "steel counter", "asks MAYA to teach"],
    "view-01": ["MAYA, crying, close on the face", "Image1 = MAYA, face.", "counts every dollar",
                "it is not enough"],
    "view-02": ["the COOKIE KIT, held in a hand", "Image1 = the COOKIE KIT.", "it is what she packs"]}


def brief_problems(briefs):
    """Every brief that misses something from the bible or its template, or has an empty slot."""
    bad = ["%s does not say %r" % (name, words) for name, said in SAYS.items() for words in said
           if words.lower() not in briefs[name].lower()]
    return bad + ["%s has an empty slot" % name for name, text in briefs.items()
                  if re.search(r"\{\w*\}", text)]


def test_u27_a3_r_ref_7_seven_templates_are_filled_from_the_bible(studio):
    folder = studio.at.skill / "scripts" / "core" / "engine" / "templates"
    assert sorted(p.name for p in folder.glob("picture-*.md")) == [
        "picture-%s.md" % kind for kind in (
            "body", "face", "group", "place", "prop", "style", "view")]
    run = studio.engine(studio.plan())
    briefs = {name: run.items["prompt-" + name]["brief"] for name in FED}
    assert brief_problems(briefs) == []
    for name, text in briefs.items():
        assert "600 to 1500 characters" in text and 600 <= len(text) <= 1500, (name, len(text))
        assert studio.at.story.prompt_problems(STORY, text) == [], name    # no name from outside it
        # the writer got the brief, and the whole bible beside it
        said = next(c["body"]["messages"][-1]["content"] for c in studio.writer.calls if str(
            c["body"]["messages"][-1]["content"]).startswith("WRITE prompt-%s\n" % name))
        assert text in said and STORY.strip() in said
    # planted: a brief that lost a fact, one that is another picture's, one with an empty slot
    assert brief_problems(dict(briefs, **{"face-01": briefs["face-01"].replace("freckles", "")}))
    assert brief_problems(dict(briefs, **{"prop-01": briefs["place-01"]}))
    assert brief_problems(dict(briefs, **{"style-01": briefs["style-01"] + " {look}"}))


def test_u27_the_engine_finds_this_part_before_the_sender_and_the_writers(install):
    names = [w.__module__.split(".")[-1] for w in install.workers()]
    assert names.index("ladder") < names.index("pictures") < names.index("sender")
    assert names.index("pictures") < names.index("writers")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
