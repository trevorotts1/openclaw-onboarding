#!/usr/bin/env python3
"""U26: the reference planner - one library of pictures, the AI's pick for each piece, the price.

Covers R-REF-1, R-REF-2, R-REF-3, R-REF-4, R-REF-8 and R-REF-9. Every check runs on a clean
install: a fresh scratch folder with the skill, the model lists and Skill 74 copied from the branch
under test, a scratch home and no old run folders. The words come from the fake writer and the jobs
go to the fake KIE on this computer; no network, no key, no model and no spend.

The parts of the engine that are not built yet (picture prompts, cut plan, clip prompt, clip
request) are small stand-ins below; they only use what this unit writes on the items.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u26.py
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
import collections
import json
import re
import shutil
import sys
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = {"image": "66-kie-image", "video": "67-kie-video", "audio": "68-kie-audio"}
GB = 1024 ** 3
HAPPYWAN, H3 = "happywan/video", "minimax-h3/reference-to-video"
GPT = "gpt-image-2-6/sunburst-text-to-image"

STORY = """## STORY
1. MAYA opens the shop before dawn and counts every dollar in the till.
2. TASHA walks into the KITCHEN with a box of cookie cutters and asks MAYA to teach the class.
3. They bake a tray together in the KITCHEN while rain hits the window.
4. At sunset MAYA hands the class flyer to TASHA on the STREET.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face, freckles
Hair: dark braids tied back with a red scarf
Build: short and strong
Voice: low, warm and steady
Outfits:
- denim apron over a cream sweater
- red coat and dark jeans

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
Night: one warm lamp over the oven

### STREET
What it looks like: a narrow brick street with a striped awning
Day: soft grey afternoon light

## KEY PROPS
### RED APRON
What it is: a worn denim apron with a pocket full of wooden spoons

## PRODUCT
### COOKIE KIT
What it is and what its label says: a red tin of cookie cutters; the label reads Cookie Kit

## LOOK
Warm amber light, soft shadows, gentle handheld camera, hopeful mood.
"""
#: The table of R-REF-2 for this story, worked out by hand.
FLOOR = {"face": ["MAYA, face", "TASHA, face"],
         "body": ["MAYA, full body, denim apron over a cream sweater",
                  "MAYA, full body, red coat and dark jeans",
                  "TASHA, full body, mustard cardigan and black trousers"],
         "place": ["the KITCHEN, by day", "the KITCHEN, by night", "the STREET, by day"],
         "prop": ["the RED APRON"], "product": ["the COOKIE KIT"], "style": ["the style picture"]}
PLAN = """MAYA | crying, close on the face | scene 1 | she counts the till and it is not enough
TASHA | three-quarter view of the face | scene 2 | she turns from the door to the counter
KITCHEN | seen from the back door | scene 3 | the rain on the window shows from there
COOKIE KIT | held in a hand | scene 4 | it is what she hands over"""
ORDER = {"video": "music", "length_s": 90, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": [],
         "quality_card_version": 3}


# ── a clean install, and a run on it ────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u26-clean-install") / "skills"
    junk = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(SKILL, skills / SKILL.name, ignore=junk)
    shutil.copytree(SKILLS / "74-kie-live-adapter", skills / "74-kie-live-adapter", ignore=junk)
    for name in LISTS.values():
        (skills / name).mkdir()
        shutil.copy(SKILLS / name / "models.json", skills / name)
    (skills / "shared-utils").mkdir()
    for path in (SKILLS / "shared-utils").glob("*.py"):
        shutil.copy(path, skills / "shared-utils")
    sys.path[:0] = [str(skills / SKILL.name / "scripts" / "core"), str(skills / "shared-utils")]
    from engine import (decisions, ladder, ledger, meter, planner, reference_planner, sender, story,
                        writers)
    from engine.testing.fake_kie import FakeKie
    from engine.testing.fake_writer import FakeWriter
    assert Path(reference_planner.__file__).resolve().is_relative_to(skills.resolve())
    return SimpleNamespace(skills=skills, engine=skills / SKILL.name / "scripts/core/engine",
                           decisions=decisions, ladder=ladder, ledger=ledger, meter=meter,
                           planner=planner, refs=reference_planner, sender=sender, story=story,
                           writers=writers, FakeKie=FakeKie, FakeWriter=FakeWriter)


def lists(install, folder, monkeypatch, **edits):
    """This install's model lists with a change in them, put where the engine reads them."""
    paths = {}
    for kind, name in LISTS.items():
        doc = json.loads((install.skills / name / "models.json").read_text(encoding="utf-8"))
        rows = {r["canonical_model_id"]: r for r in doc.get("models") or doc["entries"]}
        edits.get(kind, lambda rows: None)(rows)
        paths[kind] = folder / (kind + ".json")
        paths[kind].write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(install.ladder, "LISTS", paths)


def fake_prices(rows):
    """A made-up price on the picture maker the lists have no per-picture price for."""
    rows["gpt-image-2-6/sunburst-image-to-image"]["pricing"]["usd_per_image"] = 0.083


class Studio:
    """Whole runs on the real engine: ledger, meter, story, reference planner and writer pool."""

    def __init__(self, install, folder, monkeypatch, writer):
        self.at, self.folder, self.patch, self.writer = install, folder, monkeypatch, writer
        self.pieces, self.made, self.count = [], [], 0
        writer.on("WRITE bible", text=STORY)

    def plan(self, order=None, name="run", **more):
        self.writers = {"url": self.writer.url + "/v1", "model": "fake-writer",
                        "checker": "fake-checker"}
        run = self.at.planner.plan(self.folder / name, dict(order or ORDER, writer=self.writers,
                                                            **more))
        run.decision("song-choice", kind="approval", ask="Which song?", status="answered",
                     answer="Song 1")
        return run.folder

    def engine(self, folder, *parts):
        """Work the run until nothing moves by itself; gives back the run read from the disk."""
        a = self.at
        parts = parts or (self.clips, self.rest)
        self.patch.setattr(a.ledger, "_workers", lambda: [
            a.meter.work, a.refs.work, a.story.work, *parts, a.writers.work])
        told = a.ledger.engine(sleep=lambda seconds: time.sleep(0.005))
        assert "error" not in told[str(folder)], told[str(folder)]
        return a.ledger.Ledger(folder)

    # the parts other units build
    def clips(self, run):
        """The clip prompt starts with the legend this unit wrote down."""
        for name, item in list(run.items.items()):
            if name.startswith("prompt-clip-") and item.get("legend") and not item.get("brief"):
                run.note(name, brief="LEGEND " + item["legend"], max_chars=20000)
        return False

    def rest(self, run):
        """Every item that is ready is made at once; a paid one counts as one job."""
        for name, item in list(run.items.items()):
            if item["status"] != "ready" or item["kind"] == "text" or name == "library":
                continue
            path = run.folder / "made" / (name + ".bin")
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"pieces": self.pieces}) if name == "cut-plan" else name,
                            encoding="utf-8")
            if item["kind"] in self.at.ledger.KIE_KINDS:
                self.made.append(name)
                run.send(name, lambda task="task-" + name: task)
            run.land(name, file=str(path))
        return False


def clip_words(body):
    """What a writer hands back for a clip prompt: its legend, then the action."""
    said = str(body["messages"][-1]["content"])
    found = re.search(r"^Brief: LEGEND (.*)$", said, re.M)
    if found and said.startswith("WRITE "):
        return found[1] + " 0-7 s: Image1 looks up and smiles."
    return "Fake words for: %s" % said.split("\n")[0]


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setattr(install.meter, "METER", install.meter.Meter(
        memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
        disk=lambda folder: 10 ** 12))
    install.writers._POOLS.clear()
    with install.FakeWriter() as writer:
        writer.words = clip_words
        yield Studio(install, tmp_path / "openclaw" / "drama-runs", monkeypatch, writer)


def pictures_of(run):
    """id -> label of every picture in the run's library."""
    return {i["id"]: i["label"] for i in run.items.values() if i["kind"] == "picture"
            and not i.get("unused")}


def lines_of(run, event):
    told = (run.folder / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    return [line for line in map(json.loads, told) if line["event"] == event]


def calls_to(writer, verb):
    return [c for c in writer.calls
            if c["body"]["messages"][-1]["content"].split("\n")[0].startswith(verb)]


# ── U26-A1  R-REF-1: one library, made once, shared by every piece ──────────

def library_problems(few, many):
    """`few` and `many`: (the library, the jobs KIE got) of the same story in 2 and in 4 pieces."""
    bad = []
    if few[0] != many[0]:
        bad.append("the library changed with the number of pieces")
    for pictures, jobs in (few, many):
        made = collections.Counter(jobs)
        bad += ["%s was made %d times" % (name, made[name]) for name in pictures if made[name] != 1]
        bad += ["%s is not in the library" % name for name in made if name not in pictures]
    return bad


def test_u26_a1_r_ref_1_twice_as_many_pieces_make_the_same_library(studio):
    studio.writer.on("WRITE reference-plan", text=PLAN)
    seen = []
    for name, seconds in (("two", 90), ("four", 180)):
        studio.made.clear()
        run = studio.engine(studio.plan(dict(ORDER, length_s=seconds), name))
        assert run.finished(), [i["id"] for i in run.items.values() if i["status"] != "done"]
        clips = [i for i in run.items.values() if i["kind"] == "clip"]
        shots = [n for n in studio.made if run.items[n]["kind"] == "picture"]
        seen.append((pictures_of(run), shots, clips))
    assert [len(clips) for _, _, clips in seen] == [2, 4]          # twice as many pieces
    few, many = seen[0][:2], seen[1][:2]
    assert library_problems(few, many) == []
    assert len(few[0]) == 11 + 4 + 1                               # floor, the plan's, the group
    for pictures, _, clips in seen:                                # every piece draws on the one library
        assert all({p["id"] for p in clip["reference_pictures"]} <= set(pictures) for clip in clips)
    uses = collections.Counter(p["id"] for clip in seen[1][2] for p in clip["reference_pictures"])
    assert uses["face-01"] == 4
    # planted: a start picture per clip, and a picture that is made again for the next piece
    assert library_problems(few, (dict(many[0], **{"start-04": "MAYA at the till"}), many[1]))
    assert library_problems(few, (many[0], many[1] + ["face-01"]))


# ── U26-A2  R-REF-2: the floor is the table; the rest names a scene and why ─

def table_problems(rows):
    """Every way these rows differ from the table of R-REF-2 for STORY ([] = exactly the table)."""
    have = {}
    for row in rows:
        have.setdefault(row["shot"], []).append(row["label"])
    return ["%s: %s, want %s" % (kind, have.get(kind), FLOOR.get(kind))
            for kind in sorted(set(have) | set(FLOOR)) if have.get(kind) != FLOOR.get(kind)]


def extra_problems(rows, scenes=4):
    """Every added picture that names no scene of the story, or not why."""
    return [r["id"] for r in rows if r["label"] not in sum(FLOOR.values(), [])
            and not (r.get("scene") in range(1, scenes + 1) and str(r.get("why") or "").strip())]


def test_u26_a2_r_ref_2_the_floor_matches_the_table_exactly(install):
    refs = install.refs
    rows = refs.floor(STORY)
    assert table_problems(rows) == []
    assert len({r["id"] for r in rows}) == len(rows)
    # planted: one picture too few, one too many, a group picture in the floor
    assert table_problems(rows[1:]) and table_problems(rows + [rows[0]])
    assert table_problems(rows + [refs._row("group-01", "group", ["MAYA", "TASHA"], "both")])
    # two outfits at most; a place the story shows once, or at no named time, is one picture
    three = STORY.replace("- red coat and dark jeans\n", "- red coat\n- blue dress\n")
    assert [r["label"] for r in refs.floor(three) if r["shot"] == "body"][:2] == [
        "MAYA, full body, denim apron over a cream sweater", "MAYA, full body, red coat"]
    assert not any("blue dress" in r["label"] for r in refs.floor(three))
    once = STORY.replace("Night: one warm lamp over the oven", "Night: none")
    assert [r["label"] for r in refs.floor(once) if r["shot"] == "place"] == [
        "the KITCHEN, by day", "the STREET, by day"]


def test_u26_a2_r_ref_2_an_added_picture_names_its_scene_or_is_refused(install):
    refs = install.refs
    rows, refused = refs.library(STORY, PLAN)
    added = [r for r in rows if r.get("scene")]
    assert refused == [] and extra_problems(rows) == []
    assert [(r["label"], r["scene"]) for r in added if r["shot"] == "view"] == [
        ("MAYA, crying, close on the face", 1), ("TASHA, three-quarter view of the face", 2),
        ("the KITCHEN, seen from the back door", 3), ("the COOKIE KIT, held in a hand", 4)]
    # one picture together for the two people who share a scene, though they share two scenes
    assert [(r["label"], r["scene"]) for r in added if r["shot"] == "group"] == [
        ("MAYA and TASHA together, in the KITCHEN", 2)]
    # the check can fail: an added picture that lost its scene, and one that lost its reason
    assert extra_problems([dict(r, scene=None) for r in rows]) == [r["id"] for r in added]
    assert extra_problems([dict(r, why="") for r in rows]) == [r["id"] for r in added]

    planted = {
        "MAYA | laughing | | it looks nice": "no scene",
        "MAYA | laughing | scene 9 | it looks nice": "no scene",
        "MAYA | laughing | scene 0 | it looks nice": "no scene",
        "MAYA | laughing | scene 2 |": "why",
        "MAYA | | scene 2 | she laughs": "what it shows",
        "ZED | waving | scene 2 | he waves": "nobody",
        "MAYA + ZED | waving | scene 2 | they wave": "nobody",
        "MAYA + KITCHEN | waving | scene 2 | they wave": "together",
        "MAYA + MAYA | waving | scene 2 | they wave": "together",
        "one more nice picture of MAYA": "nobody",
        PLAN.splitlines()[0]: "already",
        "MAYA | face | scene 1 | she needs her face again": "already"}
    rows, refused = refs.library(STORY, "\n".join([PLAN, *planted]))
    assert [r["line"] for r in refused] == list(planted)
    for line, word in planted.items():
        assert any(r["line"] == line and word in r["why"] for r in refused), (line, refused)
    assert [r["label"] for r in rows if r.get("scene")] == [r["label"] for r in added]
    assert refs.library(STORY, "no extra pictures")[1] == []


def test_u26_a2_r_ref_2_one_writer_call_reads_the_story_and_another_model_checks_it(studio):
    studio.writer.on("WRITE reference-plan", text=PLAN + "\nMAYA | laughing | | it looks nice")
    folder = studio.plan()
    run = studio.engine(folder)
    wrote, checked = calls_to(studio.writer, "WRITE reference-plan"), calls_to(
        studio.writer, "CHECK reference-plan")
    assert len(wrote) == len(checked) == 1
    assert wrote[0]["model"] != checked[0]["model"]
    told = wrote[0]["body"]["messages"][-1]["content"]
    assert STORY in told and "MAYA, full body, red coat and dark jeans" in told      # bible and floor
    assert set(pictures_of(run).values()) == {
        r["label"] for r in studio.at.refs.library(STORY, PLAN)[0]}
    assert [r["line"] for r in run.items["library"]["refused"]] == ["MAYA | laughing | | it looks nice"]
    assert "MAYA | laughing" in json.dumps(lines_of(run, "references"))
    # each added picture is in the list like planner.py's own: its words, the picture and both looks
    item = run.items["view-01"]
    assert (item["scene"], item["why"]) == (1, "she counts the till and it is not enough")
    assert item["waits_for"] == ["prompt-view-01", "face-01"]       # made from the face
    assert run.items["place-01-night"]["waits_for"] == ["prompt-place-01-night", "place-01"]
    assert set(run.items["group-01"]["waits_for"]) == {"prompt-group-01", "face-01", "face-02"}
    assert {"prompt-view-01", "check-prompt-view-01", "check-view-01"} <= set(run.items)
    # the engine finds this part by itself, before the writers in the same beat
    names = [w.__module__ for w in studio.at.ledger.__dict__["_workers"]() if w]
    assert "engine.reference_planner" in names


# ── U26-A3  R-REF-3: the AI decides how many, up to the model's own limit ───

SIX = ["ANN", "BEA", "CAL", "DOT", "EVE", "FAY"]
CROWD = SIX + ["GUS", "HAL", "IVY", "JON"]


def crowd_story(people=CROWD, places=("HALL", "KITCHEN", "PORCH", "GARDEN", "ATTIC", "CELLAR")):
    """A short bible with many people: a quiet scene for the first of them, then a party."""
    said = ["## STORY", "1. %s sits alone in the KITCHEN." % people[0],
            "2. %s dance in the HALL." % ", ".join(people), "## CHARACTERS"]
    for name in people:
        said += ["### " + name, "Age: 30", "Face: round", "Hair: dark", "Build: tall",
                 "Voice: low", "Outfits:", "- a coat"]
    said.append("## PLACES")
    for name in places:
        said += ["### " + name, "What it looks like: a plain room"]
    return "\n".join(said + ["## KEY PROPS", "### LAMP", "What it is: a lamp", "## PRODUCT",
                             "### TIN", "What it is: a tin", "## LOOK", "Warm light."])


def views(people, each):
    return "\n".join("%s | view %d of the face | scene 2 | the camera goes round" % (name, n)
                     for name in people for n in range(1, each + 1))


def test_u26_a3_r_ref_3_a_quiet_scene_gets_fewer_pictures_than_a_party(studio):
    bible = crowd_story(SIX)
    studio.writer.rules.clear()
    studio.writer.on("WRITE bible", text=bible)
    studio.writer.on("WRITE reference-plan", text=views(SIX, 2))
    quiet = ["face-01", "body-01", "view-01", "place-02", "prop-01", "style-01"]
    party = ["%s-%02d" % (kind, n) for kind in ("face", "body") for n in range(1, 7)] + [
        "view-%02d" % n for n in range(1, 13)] + ["place-01", "style-01"]
    studio.writer.on("WRITE prompt-pictures-01", text="\n".join(quiet))
    studio.writer.on("WRITE prompt-pictures-02", text="\n".join(party))
    run = studio.engine(studio.plan(dict(ORDER, characters=6)))
    got = [[p["id"] for p in run.items["clip-%02d" % n]["reference_pictures"]] for n in (1, 2)]
    # the AI's own numbers come through: 6 and 26 from one library, nothing filled up or cut off
    assert [sorted(ids) for ids in got] == [sorted(quiet), sorted(party)]
    assert len(got[0]) == 6 < len(got[1]) == 26
    assert [run.items["clip-%02d" % n]["pictures_note"] for n in (1, 2)] == [None, None]
    # what the AI was told: the best result, not every slot; the maker's top; the weak spot
    told = calls_to(studio.writer, "WRITE prompt-pictures-02")[0]["body"]["messages"][-1]["content"]
    for words in ("not to fill every slot", "50 at most", "smallest set is 3", "change late",
                  "view-12: FAY, view 2 of the face"):
        assert words in told, words
    # a pick that cannot be read: the people and places the cut plan names, still fewer for one
    rows = studio.at.refs.library(bible, views(SIX, 2))[0]
    alone, crowd = (studio.at.refs.pick(rows, "I like them all", 50, seen)[0] for seen in (
        "ANN sits in the KITCHEN", ", ".join(SIX) + " dance in the HALL"))
    assert 3 <= len(alone) < len(crowd)
    assert {name for r in alone for name in r["who"]} == {"ANN", "KITCHEN"}


def test_u26_a3_r_ref_3_a_scene_that_needs_60_gets_50_on_happywan_and_9_on_h3(studio):
    bible, plan = crowd_story(), views(CROWD, 4)
    rows = studio.at.refs.library(bible, plan)[0]
    want = ([r["id"] for r in rows if r["shot"] in ("face", "body")]
            + [r["id"] for r in rows if r["shot"] == "place"]
            + [r["id"] for r in rows if r["shot"] == "view"])[:60]
    assert len(want) == 60
    studio.writer.rules.clear()
    studio.writer.on("WRITE bible", text=bible)
    studio.writer.on("WRITE reference-plan", text=plan)
    studio.writer.on("WRITE prompt-pictures", text="\n".join(want + ["background: IVY, JON"]))
    order = dict(ORDER, characters=10, places=6, length_s=45)
    for quality, top in (("best", 50), ("lower-cost", 9)):
        clip = studio.engine(studio.plan(dict(order, quality=quality), quality)).items["clip-01"]
        assert len(clip["reference_pictures"]) == top, quality
        note = clip["pictures_note"]
        assert note.startswith("This part needed 60 pictures and the video maker takes %d, so we "
                               "left out" % top), note
        assert sum(int(n) for n in re.findall(r"\d+", note.split("left out")[1])) == 60 - top
        assert "_" not in note and "face-" not in note             # plain words for the client
        # the clip waits for its own pictures and for no other
        assert [w for w in clip["waits_for"] if w in pictures_of(studio.at.ledger.Ledger(
            studio.folder / quality))] == [p["id"] for p in clip["reference_pictures"]]
    kinds = [p["kind"] for p in clip["reference_pictures"]]
    assert kinds.count("face") == 8 and kinds.count("place") == 1   # on 9 slots: faces and one place


def test_u26_a3_r_ref_3_the_top_is_the_model_lists_own_number(install, tmp_path, monkeypatch):
    refs = install.refs
    assert (refs.most(HAPPYWAN), refs.most(H3), refs.most("no/such-maker")) == (50, 9, None)

    def video(rows):
        rows[HAPPYWAN]["max_reference_images"] = 20
        rows["agnes-video-3.0-preview"]["max_reference_images"] = 7
    lists(install, tmp_path, monkeypatch, video=video)
    assert refs.most(HAPPYWAN) == 20                     # KIE says 20 one day: no code changes
    own = SimpleNamespace(order={"quality": "own-plan", "video_model": "agnes-video-3.0-preview"})
    assert refs.most(refs.video_model(own)) == 7         # the client's own plan: its own entry


def test_u26_a3_r_ref_3_what_goes_first_when_it_is_too_many(install):
    refs = install.refs
    rows = refs.library(crowd_story(SIX), views(SIX, 1))[0]
    ids = [r["id"] for r in rows if r["shot"] in ("face", "body", "view", "place")]
    assert len(ids) == 6 * 3 + 6
    text = "\n".join(ids + ["background: EVE, FAY"])

    def gone(top):
        kept, out, needed = refs.pick(rows, text, top)
        assert (len(kept), len(out), needed) == (min(top, len(ids)), len(ids) - len(kept), len(ids))
        return {r["label"] for r in out}
    views_of = {"EVE, view 1 of the face", "FAY, view 1 of the face"}
    bodies_of = {"EVE, full body, a coat", "FAY, full body, a coat"}
    places = {"the KITCHEN", "the PORCH", "the GARDEN", "the ATTIC", "the CELLAR"}
    assert gone(24) == set()
    assert gone(22) == views_of                          # 1. extra angles of background people
    assert gone(20) == views_of | bodies_of              # 2. their full-body pictures
    assert gone(15) == views_of | bodies_of | places     # 3. the places become one
    assert not any(label.endswith("face") and "view" not in label for label in gone(7))
    assert len(gone(0)) == 24                            # a maker that takes none gets none
    # the smallest set is 3, whatever the AI says, and a person never goes without the face
    for said in ("style-01", "body-04", "nothing"):
        assert len(refs.pick(rows, said, 50)[0]) >= 3, said
    assert "DOT, face" in [r["label"] for r in refs.pick(rows, "body-04", 50)[0]]


def test_u26_a3_r_ref_3_the_second_of_a_continuous_pair_gets_one_fewer(studio):
    bible, plan = crowd_story(), views(CROWD, 4)
    every = [r["id"] for r in studio.at.refs.library(bible, plan)[0]]
    studio.writer.rules.clear()
    studio.writer.on("WRITE bible", text=bible)
    studio.writer.on("WRITE reference-plan", text=plan)
    studio.writer.on("WRITE prompt-pictures", text="\n".join(every))
    studio.pieces = [{"start": 0, "end": 45}, {"start": 45, "end": 90, "continuous": True}]
    run = studio.engine(studio.plan(dict(ORDER, characters=10, places=6)))
    assert [len(run.items[c]["reference_pictures"]) for c in ("clip-01", "clip-02")] == [50, 49]
    assert "one place is kept" in run.items["clip-02"]["pictures_note"]
    assert "49 at most" in calls_to(studio.writer, "WRITE prompt-pictures-02")[0]["body"][
        "messages"][-1]["content"]


ABOUT = re.compile(r"picture|image|photo|reference|slot|shot", re.I)
CAP = re.compile(r"max|cap|limit|most|top|at_?once", re.I)
OTHER = re.compile(r"char|pixel|px|width|second|_s$|mb|bytes|frame", re.I)      # not a count of pictures
#: The numbers above the smallest set that the planner's own file may hold, and what they are.
FINE = {"PLAN_CHARS": 12000, "the parts of one line": 4}


def picture_limits(folder):
    """Every number in the engine's code that could cap how many pictures a piece gets. The
    planner's own file is held to more: no whole number at all above the smallest set but FINE."""
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for node, line in _walk(ast.parse(text)):
            if path.name == "reference_planner.py":
                bad = (isinstance(node, ast.Constant) and type(node.value) is int
                       and node.value > 3 and node.value not in FINE.values())
            else:
                bad = _caps_pictures(node)
            if bad:
                found.append("%s: %s" % (path.name, text.splitlines()[line - 1].strip()))
    return sorted(set(found))


def _walk(node, line=1):
    """Every node with the line of the statement it belongs to."""
    line = getattr(node, "lineno", line)
    yield node, line
    for child in ast.iter_child_nodes(node):
        yield from _walk(child, line)


def _caps_pictures(node):
    def words(part):
        return " ".join(str(getattr(n, "id", None) or getattr(n, "attr", None) or getattr(
            n, "arg", None) or "") for n in ast.walk(part))

    def number(part):
        return any(isinstance(n, ast.Constant) and type(n.value) is int and n.value > 1
                   for n in ast.walk(part))
    named = []
    if isinstance(node, ast.Assign):
        named = [(words(t), node.value) for t in node.targets]
    elif isinstance(node, ast.keyword):
        named = [(node.arg or "", node.value)]
    elif isinstance(node, ast.arguments):
        named = [(a.arg, d) for a, d in zip(node.args[::-1], node.defaults[::-1])]
    elif isinstance(node, ast.Call) and getattr(node.func, "id", "") == "min":
        named = [("max " + words(node), node)]
    elif isinstance(node, ast.Compare):
        named = [("max " + words(node), part) for part in [node.left, *node.comparators]
                 if isinstance(part, ast.Constant)]
    elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice) and node.slice.upper:
        named = [("max " + words(node.value), node.slice.upper)]
    return any(ABOUT.search(name) and CAP.search(name) and not OTHER.search(name) and number(value)
               for name, value in named)


@pytest.mark.parametrize("where, planted", [
    ("reference_planner.py", "MOST = 14"),
    ("reference_planner.py", "def few(rows): return rows[:14]"),
    ("reference_planner.py", "def few(rows, top=14): return rows"),
    ("reference_planner.py", "def few(rows): return len(rows) > 14"),
    ("reference_planner.py", "def few(top): return min(top, 14)"),
    ("clips_planted.py", "MAX_PICTURES = 14"),
    ("clips_planted.py", "def few(pictures): return pictures[:14]"),
    ("clips_planted.py", "def few(images, max_images=14): return images"),
    ("clips_planted.py", "def few(pictures): return len(pictures) > 14"),
    ("clips_planted.py", "def few(images): return min(len(images), 14)"),
])
def test_u26_a3_r_ref_3_no_picture_limit_is_written_in_code(install, tmp_path, where, planted):
    # ladder.py (U13) still holds the cheaper maker's 9 as a number of its own. It is not this unit's
    # file. Until it reads the list too, it must at least say what the list says.
    old = "ladder.py: MAX_IMAGES_H3 = "
    found = [line for line in picture_limits(install.engine) if not line.startswith(old)]
    assert found == []
    assert getattr(install.ladder, "MAX_IMAGES_H3", 9) == install.refs.most(H3)
    copy = tmp_path / "engine"
    shutil.copytree(install.engine, copy, ignore=shutil.ignore_patterns("__pycache__"))
    with open(copy / where, "a", encoding="utf-8") as code:
        code.write("\n" + planted + "\n")
    assert [line for line in picture_limits(copy) if not line.startswith(old)] == [
        "%s: %s" % (where, planted)]


# ── U26-A4  R-REF-4: the prompt names every picture ─────────────────────────

def test_u26_a4_r_ref_4_every_image_is_in_the_legend_and_in_the_request_in_order(studio):
    refs = studio.at.refs
    studio.writer.on("WRITE reference-plan", text=PLAN)
    studio.writer.on("WRITE prompt-pictures-01", text="body-01-2\nplace-01\nface-01\nprop-01")
    studio.writer.on("WRITE prompt-pictures-02", text="group-01\nplace-02\nstyle-01")
    studio.writer.on("WRITE prompt-clip-02", text="MAYA waves, Image9 is behind her.")
    run = studio.engine(studio.plan())
    clip = run.items["clip-01"]
    pictures = clip["reference_pictures"]
    prompt = Path(run.items["prompt-clip-01"]["file"]).read_text(encoding="utf-8")
    assert prompt.startswith("Image1 = MAYA, face. Image2 = MAYA, full body, red coat and dark jeans. "
                             "Image3 = the KITCHEN, by day. Image4 = the RED APRON. ")
    assert studio.at.story.prompt_problems(STORY, clip["legend"]) == []      # U25 knows every name
    # what the request sends: the files of these pictures, each really made in this run
    request = {"model": HAPPYWAN, "input": {"prompt": prompt, "reference_image_urls": [
        {"file": p["file"]} for p in pictures]}}
    assert [Path(p["file"]).read_text(encoding="utf-8") for p in pictures] == [
        "face-01", "body-01-2", "place-01", "prop-01"]
    assert refs.legend_problems(prompt, pictures, request) == []
    assert run.items["prompt-clip-01"]["legend_problems"] == []
    # planted in the run: a prompt with no legend that uses a picture nobody sent
    assert run.items["prompt-clip-02"]["legend_problems"] == [
        "the prompt does not start with its picture legend", "Image9 is not in the legend"]
    assert [line["item"] for line in lines_of(run, "story")
            if line["field"] == "legend_problems"] == ["prompt-clip-02"]

    def broken(text=prompt, sent=None, given=pictures):
        body = dict(request["input"], reference_image_urls=sent or request["input"][
            "reference_image_urls"])
        return " ".join(refs.legend_problems(text, given, dict(request, input=body)))
    links = request["input"]["reference_image_urls"]
    assert "Image5 is not in the legend" in broken(prompt + " Then Image5 falls.")
    assert "does not start" in broken(prompt.replace("Image1 = MAYA, face", "Image1 = the KITCHEN"))
    assert "does not start" in broken(given=pictures[::-1])
    assert "same order" in broken(sent=links[::-1])
    assert "same order" in broken(sent=links[:-1])


# ── U26-A5  R-REF-8: a client's photo is a reference too ────────────────────

def test_u26_a5_r_ref_8_the_uploaded_photo_is_image1_and_no_face_is_made(studio):
    studio.writer.on("WRITE reference-plan", text=PLAN)
    studio.writer.on("WRITE prompt-pictures-01", text="place-01\nface-01\nbody-01\nface-02")
    studio.writer.on("WRITE prompt-pictures-02", text="body-02\nproduct-01\nplace-03")
    photos = {"star_photos": ["uploads/star.jpg", "uploads/star-2.jpg"],
              "product_photos": ["uploads/logo.png"], "people": [{"name": "Tasha"}, {"name": "Maya"}]}
    folder = studio.plan(**photos)
    run = studio.engine(folder)
    # the photo is not here yet: nothing is made in its place, and nothing else is sent
    assert "photo" in run.items["library"]["error"]
    assert not [n for n in studio.made if run.items[n]["kind"] in ("picture", "sound")]
    (folder / "uploads").mkdir()
    for name in ("star.jpg", "star-2.jpg", "logo.png"):
        (folder / "uploads" / name).write_text(name, encoding="utf-8")
    run = studio.engine(folder)
    assert run.finished() and not run.items["library"].get("error")
    # the star the client named is TASHA, the second person of the bible: her photo is Image1
    for number in ("01", "02"):
        pictures = run.items["clip-" + number]["reference_pictures"]
        assert pictures[0]["label"] == "TASHA, face"
        assert Path(pictures[0]["file"]).read_text(encoding="utf-8") == "star.jpg"
        assert run.items["clip-" + number]["legend"].startswith("Image1 = TASHA, face. ")
    # no face was made for her and no product picture; the words for them were not written either
    face = next(i for i in run.items.values() if i.get("label") == "TASHA, face")
    product = next(i for i in run.items.values() if i.get("label") == "the COOKIE KIT")
    for item, photo in ((face, "star.jpg"), (product, "logo.png")):
        assert item["status"] == "done" and item["file"] == str(folder / "uploads" / photo)
        assert item["id"] not in studio.made and item["cost"] == 0
        assert calls_to(studio.writer, "WRITE prompt-%s\n" % item["id"]) == []
        assert not calls_to(studio.writer, "WRITE prompt-" + item["id"])
    second = next(i for i in run.items.values() if i.get("label") == "TASHA, another photo")
    assert second["file"].endswith("star-2.jpg") and second["id"] not in studio.made
    # everybody else is still made, and her full body is made from her own photo
    assert "face-01" in studio.made and "body-02" in studio.made
    assert face["id"] in run.items["body-02"]["waits_for"]
    # without a photo the face is made: the same check goes red
    bare = studio.engine(studio.plan(name="bare"))
    assert bare.finished() and studio.made.count("face-02") == 1


def test_u26_a5_a_person_the_story_does_not_have_gets_no_picture(studio):
    """The order said 4 people and 3 places; the bible has 2 and 2."""
    studio.writer.on("WRITE reference-plan", text="no extra pictures")
    run = studio.engine(studio.plan(dict(ORDER, characters=4, places=3)))
    assert run.finished()
    assert not {"face-03", "face-04", "body-03", "place-03"} & set(studio.made)
    assert not {"face-03", "place-03"} & set(pictures_of(run))
    assert all(p["id"] in studio.made for c in ("clip-01", "clip-02")
               for p in run.items[c]["reference_pictures"])


# ── U26-A6  R-REF-9: the price shows the picture count, and money waits ─────

def cents(amount):
    return float(Decimal(amount).quantize(Decimal("0.01"), ROUND_HALF_UP))


def test_u26_a6_r_ref_9_thirty_pictures_cost_more_than_ten(install, tmp_path, monkeypatch):
    refs = install.refs
    lists(install, tmp_path, monkeypatch, image=fake_prices)
    items = {i["id"]: i for i in install.planner.items(ORDER)}
    run = SimpleNamespace(order=dict(ORDER), items=items)

    def rows(count, shot="view", **more):
        return [refs._row("x-%02d" % n, shot, ["MAYA"], "MAYA %d" % n, **more) for n in range(count)]
    # R-PRICE-1 by hand from the lists: 90 s at 480P, 2 song requests, 3 word times, 1 voice split
    others = Decimal("0.05") * 90 + 2 * Decimal("0.06") + 3 * Decimal("0.0025") + Decimal("0.05")
    for count in (10, 30):
        told = refs.price(run, rows(count))
        assert told == {"usd": cents((others + count * Decimal("0.083")) * Decimal("1.15")), "left": []}
    assert refs.price(run, rows(30))["usd"] > refs.price(run, rows(10))["usd"]
    # an order approved before 2026-12-29 names no card version: it is priced at the 720P it was shown
    old = SimpleNamespace(order={k: v for k, v in ORDER.items() if k != "quality_card_version"}, items=items)
    assert refs.price(old, rows(10))["usd"] == cents(
        (others + Decimal("0.05") * 90 + 10 * Decimal("0.083")) * Decimal("1.15"))
    # the picture maker the client picked, and the one that makes a picture of people together
    nano = SimpleNamespace(order=dict(ORDER, picture_maker="nano-banana-3"), items=items)
    want = cents((others + 30 * Decimal("0.02")) * Decimal("1.15"))
    assert refs.price(nano, rows(30))["usd"] == refs.price(run, rows(30, "group"))["usd"] == want
    # a client's own photo costs nothing; planner.py's own picture items are not counted twice
    assert refs.price(run, rows(30, photo="a.jpg"))["usd"] == refs.price(run, [])["usd"]
    # with no price in the list: named, and no number made up
    lists(install, tmp_path, monkeypatch)
    told = refs.price(run, rows(30))
    assert told == {"usd": cents(others * Decimal("1.15")), "left": ["pictures"]}


def test_u26_a6_r_ref_9_over_the_limit_is_one_money_question_and_nothing_is_sent(
        studio, tmp_path, monkeypatch):
    a = studio.at
    lists(a, tmp_path, monkeypatch, image=fake_prices)
    studio.writer.on("WRITE reference-plan", text=PLAN)
    whole = SimpleNamespace(order=dict(ORDER), items={i["id"]: i for i in a.planner.items(ORDER)})
    rows = a.refs.library(STORY, PLAN)[0]
    full = a.refs.price(whole, rows)["usd"]
    small = a.refs.price(whole, a.refs.floor(STORY))["usd"]
    assert len(rows) == 16 and small < full

    with a.FakeKie() as kie:
        for name, value in {
                "OPENCLAW_DATA_ROOT": tmp_path / "data", "DSAF_GOVERNOR_DIR": tmp_path / "counter",
                "KIE_LIVE_CACHE_DIR": tmp_path / "cache", "KIE_API_KEY": "not-a-real-key",
                "KIE_LIVE_ADAPTER_MODE": "active", "KIE_LIVE_API_BASE": kie.url,
                "KIE_LIVE_UPLOAD_BASE": kie.url, "KIE_LIVE_MIN_SPACING": "0",
                "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
            monkeypatch.setenv(name, str(value))
        (tmp_path / "data").mkdir()
        monkeypatch.setattr(a.sender, "LOOK_GAPS_S", ((float("inf"), 0.01),))
        monkeypatch.setattr(a.decisions, "FACES", {})          # no chat and no board in this test

        def requests(run):
            """The stand-in for the picture and song parts: a request on everything that is ready."""
            for name, item in list(run.items.items()):
                if (item["kind"] in ("picture", "sound") and item["status"] == "ready"
                        and not item.get("request")):
                    run.note(name, request={"model": GPT, "input": {"prompt": "make " + name}})
            return False

        def go(folder, *more):
            kie.sends.clear()
            run = studio.engine(folder, *more, requests, a.sender.Sender().work, looks)
            return run, sorted(s["input"]["prompt"][5:] for s in kie.sends)

        def looks(run):
            for name, item in list(run.items.items()):
                if item["kind"] == "check" and item["status"] == "ready":
                    run.land(name)
            return False

        def money(run):
            return [d for d in run.decisions.values() if d.get("kind") == "money"]

        # inside the limit: no question, and the jobs leave
        run, sent = go(studio.plan(name="inside", spend_limit_usd=full))
        assert money(run) == []
        assert set(sent) == set(pictures_of(run)) | {"song-01", "song-02"} and len(sent) == 18
        gate = run.items["library"]
        assert (gate["pictures"], gate["run_price_usd"], gate["price_left"]) == (16, full, [])

        # one cent over: one question, and KIE hears nothing at all, however often the engine runs
        over = studio.plan(name="over", spend_limit_usd=full - 0.01)
        for _ in range(3):
            run, sent = go(over)
            assert sent == [] and len(money(run)) == 1
        asked = money(run)[0]
        assert asked["status"] == "open"
        assert "16 pictures" in asked["ask"] and "$%.2f" % full in asked["ask"]
        assert run.items["library"]["status"] == "ready"
        assert not [i for i in run.items.values() if i["kind"] in ("picture", "sound")
                    and i["status"] != "todo"]
        # the client says yes: everything is made, and nothing is asked again
        assert a.decisions.answer(over, asked["id"], "Yes", "question box")["saved"]
        run, sent = go(over, a.decisions.work)
        assert len(sent) == 18 and [d["status"] for d in money(run)] == ["answered"]

        # the client says no: the main pictures are made and the added ones are not
        no = studio.plan(name="no", spend_limit_usd=small)
        run, sent = go(no)
        assert sent == [] and "leave out the extra" in money(run)[0]["options"][1]["note"]
        a.decisions.answer(no, "money-pictures", "No", "question box")
        run, sent = go(no, a.decisions.work)
        assert set(pictures_of(run).values()) == {r["label"] for r in a.refs.floor(STORY)}
        assert set(sent) == set(pictures_of(run)) | {"song-01", "song-02"}

        # not even the main pictures fit, and the client says no: nothing is ever sent
        tight = studio.plan(name="tight", spend_limit_usd=1.0)
        assert go(tight)[1] == []
        a.decisions.answer(tight, "money-pictures", "No", "question box")
        run, sent = go(tight, a.decisions.work)
        assert sent == [] and len(money(run)) == 1

        # a limit set but the clip price missing from the list: the total is unknowable, so one
        # money question names the unpriced part and nothing is sent until the client answers
        def no_clip_price(rows):
            rows[HAPPYWAN].pop("pricing", None)
        lists(a, tmp_path, monkeypatch, image=fake_prices, video=no_clip_price)
        unknown = studio.plan(name="unknown", spend_limit_usd=full)
        for _ in range(3):
            run, sent = go(unknown)
            assert sent == [] and len(money(run)) == 1
        asked = money(run)[0]
        assert asked["status"] == "open" and "video clips" in asked["ask"]
        assert run.items["library"]["status"] == "ready"
        assert not [i for i in run.items.values() if i["kind"] in ("picture", "sound")
                    and i["status"] != "todo"]
        # yes: the pictures go out, and nothing is asked again
        assert a.decisions.answer(unknown, asked["id"], "Yes", "question box")["saved"]
        run, sent = go(unknown, a.decisions.work)
        assert len(sent) == 18 and [d["status"] for d in money(run)] == ["answered"]
        # no: no paid picture is sent, however often the engine runs
        unknown_no = studio.plan(name="unknown-no", spend_limit_usd=full)
        run, sent = go(unknown_no)
        assert sent == [] and len(money(run)) == 1
        assert a.decisions.answer(unknown_no, "money-pictures", "No", "question box")["saved"]
        for _ in range(3):
            run, sent = go(unknown_no, a.decisions.work)
            assert sent == [] and len(money(run)) == 1
        assert not [i for i in run.items.values() if i["kind"] in ("picture", "sound")
                    and i["status"] != "todo"]


# ── KILL: killed while a piece is given its pictures, the run goes on after the restart ──
# R-LG-1..R-LG-4 for this file. The kill is planted at the write itself: a stand-in for
# Ledger.note / Ledger.add lets the write land, then raises, so the disk holds exactly the
# half-done state a dead engine leaves. The next engine start must finish the giving:
# nothing waiting for ever, nothing made or sent twice.


class _Killed(BaseException):
    """The engine died here. A BaseException, so the engine loop cannot catch it as a fault."""


def _kill_plants(install, monkeypatch, where):
    """A one-shot kill after one write lands: "give" after clip-01's note in _give, "hold"
    after the prompt-pictures items are added in _hold (before the clips wait for them)."""
    ledger, armed = install.ledger.Ledger, {"on": True}
    if where == "give":
        note = ledger.note

        def dying_note(self, item_id, **facts):
            note(self, item_id, **facts)
            if (armed["on"] and item_id == "clip-01" and "legend" in facts
                    and "reference_pictures" in facts):
                armed["on"] = False
                raise _Killed
        monkeypatch.setattr(ledger, "note", dying_note)
    else:
        add = ledger.add

        def dying_add(self, items):
            add(self, items)
            if armed["on"] and any(i["id"].startswith("prompt-pictures-") for i in items):
                armed["on"] = False
                raise _Killed
        monkeypatch.setattr(ledger, "add", dying_add)


@pytest.mark.parametrize("kind,order,photos", [
    ("song", dict(ORDER), {}),
    ("tv", dict(ORDER, video="tv"), {}),
    ("photo", dict(ORDER), {"people": [{"name": "Maya", "photo": "uploads/star.jpg"}]}),
])
@pytest.mark.parametrize("where", ["give", "hold"])
def test_kill_while_pictures_are_given_the_run_goes_on_after_the_restart(
        studio, monkeypatch, kind, order, photos, where):
    studio.writer.on("WRITE reference-plan", text=PLAN)
    folder = studio.plan(dict(order, **photos), "%s-%s" % (kind, where))
    _kill_plants(studio.at, monkeypatch, where)
    if photos and where == "give":
        run = studio.engine(folder)            # stops at the missing photo; _give not reached
        assert "photo" in run.items["library"]["error"]
        (folder / "uploads").mkdir()
        (folder / "uploads" / "star.jpg").write_text("star", encoding="utf-8")
    with pytest.raises(_Killed):
        studio.engine(folder)
    run = studio.at.ledger.Ledger(folder)       # the disk as the dead engine left it
    if where == "give":
        assert run.items["clip-01"].get("reference_pictures") is not None
    else:
        assert "prompt-pictures-01" in run.items
        assert not any(w.startswith("prompt-pictures-")
                       for w in run.items["clip-01"]["waits_for"])
    if photos and not (folder / "uploads" / "star.jpg").exists():
        (folder / "uploads").mkdir()
        (folder / "uploads" / "star.jpg").write_text("star", encoding="utf-8")
    run = studio.engine(folder)                  # the restart
    assert run.finished(), [i["id"] for i in run.items.values() if i["status"] != "done"]
    for name in ("clip-01", "clip-02"):
        clip = run.items[name]
        assert clip["reference_pictures"]
        assert run.items["prompt-clip-" + name[5:]]["legend"] == clip["legend"]
    assert all(n == 1 for n in collections.Counter(studio.made).values())   # nothing sent twice
    if photos:
        face = next(p for p in run.items["clip-01"]["reference_pictures"] if p["id"] == "face-01")
        assert face["file"].endswith("star.jpg") and "face-01" not in studio.made


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
