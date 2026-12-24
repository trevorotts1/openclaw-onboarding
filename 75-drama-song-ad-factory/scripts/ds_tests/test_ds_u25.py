#!/usr/bin/env python3
"""U25: the bible writer - one bible per run, written first, and the name check on prompts.

Covers R-STORY-1. Every check runs on a clean install: a fresh scratch folder holding a copy of
the skill taken from the branch under test, a scratch home, no old run folders, no network, no
key, no model call and no spend. The writer calls go to the fake writer on this computer.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u25.py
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
import json
import shutil
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
GB = 1024 ** 3

GOOD_BIBLE = """## STORY
1. MAYA opens the cookie shop before dawn and counts every dollar in the till.
2. TASHA walks in with a box of cookie cutters and asks MAYA to teach the class.
3. They bake a tray together in the KITCHEN while rain hits the window.
4. At sunset MAYA hands the class flyer to TASHA on the STREET.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face, freckles on her cheeks
Hair: dark braids tied back with a red scarf
Build: short and strong
Voice: low, warm and steady
Outfits:
- denim apron over a cream sweater
- red coat and dark jeans

### TASHA
Age: 41
Face: olive skin, sharp cheekbones, small scar on her chin
Hair: short black curls
Build: tall and slim
Voice: bright, quick and friendly
Outfits:
- mustard cardigan and black trousers
- blue raincoat

## PLACES
### KITCHEN
What it looks like: a small tidy baking kitchen with a steel counter and a warm lamp
Day: morning light through a wide window
Night: one warm lamp over the oven

### STREET
What it looks like: a narrow brick street with a striped awning and wet cobbles
Day: soft grey afternoon light

## KEY PROPS
### RED APRON
What it is: a worn denim apron with a pocket full of wooden spoons

## PRODUCT
### SWEET DETAILS COOKIE KIT
What it is and what its label says: a red tin box of cookie cutters and icing tubes; the label reads Sweet Details Cookie Kit

## LOOK
Warm amber light, soft shadows, shallow focus, gentle handheld camera, cosy and hopeful mood.
"""

GOOD_PICTURE_PROMPT = (
    "Image1 = MAYA, face. MAYA, a 34-year-old baker with dark braids and freckles, looks "
    "straight at the camera in plain soft light, head and shoulders, neutral expression, "
    "photorealistic portrait.")
GOOD_CLIP_PROMPT = (
    "Image1 = MAYA, face. Image2 = MAYA, full body, denim apron. Image3 = the KITCHEN. "
    "MAYA stands at the steel counter in the KITCHEN, kneading dough, then looks up and "
    "smiles as warm lamp light falls across the RED APRON. Audio1 is the voice for this clip. "
    "0-7 s: MAYA hums softly to herself.")


@pytest.fixture(scope="module")
def install(tmp_path_factory):
    """The skill freshly copied from the branch under test, and nothing else."""
    root = tmp_path_factory.mktemp("u25-clean-install")
    skills = root / "skills"
    shutil.copytree(SKILL, skills / SKILL.name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    skill = skills / SKILL.name
    core = str(skill / "scripts" / "core")
    sys.path.insert(0, core)
    from engine import ledger, meter, planner, story, writers
    from engine.testing.fake_kie import FakeClock
    from engine.testing.fake_writer import FakeWriter
    assert Path(story.__file__).resolve().is_relative_to(skill.resolve())
    return {"skill": skill, "ledger": ledger, "meter": meter, "planner": planner,
            "story": story, "writers": writers, "FakeClock": FakeClock,
            "FakeWriter": FakeWriter}


@pytest.fixture
def room(install, tmp_path, monkeypatch):
    """A scratch home and a computer with plenty of room; never this Mac's memory."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    install["writers"]._POOLS.clear()
    meter = install["meter"]
    monkeypatch.setattr(meter, "METER", meter.Meter(
        memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0,
        files=lambda: 4096, disk=lambda folder: 10 ** 12))
    return tmp_path / "openclaw" / "drama-runs"


def road(writer):
    return {"url": writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}


def item_rows(names):
    """Text items with the free look the planner puts beside each one."""
    rows = []
    for name in names:
        rows.append({"id": name, "kind": "text", "note": "Write " + name, "waits_for": []})
        rows.append({"id": "check-" + name, "kind": "check", "checks": name,
                     "waits_for": [name], "counted": False, "note": "A look at " + name})
    return rows


def lines_of(run_dir):
    return [json.loads(x) for x in (Path(run_dir) / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines() if x]


def calls_of(calls, verb):
    """(item, user content) of every call whose prompt starts with verb ("WRITE"/"CHECK")."""
    found = []
    for call in calls:
        content = call["body"]["messages"][-1]["content"]
        first = content.split("\n", 1)[0]
        if first.startswith(verb + " "):
            found.append((first.split()[1], content))
    return found


# ── U25-A1  R-STORY-1: one bible per run, written first, the same for every writer ──
def test_u25_a1_r_story_1_one_bible_written_first_and_given_to_every_later_writer(
        room, install, monkeypatch):
    ledger, meter, story = install["ledger"], install["meter"], install["story"]
    writers, FakeWriter = install["writers"], install["FakeWriter"]
    names = ["bible", "lyrics-01", "reference-plan", "prompt-face-01", "prompt-clip-01"]
    order = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
             "takes_per_request": 2, "characters": 2, "places": 2, "products": 1}
    with FakeWriter(seconds=0) as writer:
        writer.on("WRITE bible", text=GOOD_BIBLE, times=None)
        writer.on("WRITE prompt-face-01", text=GOOD_PICTURE_PROMPT, times=None)
        writer.on("WRITE prompt-clip-01", text=GOOD_CLIP_PROMPT, times=None)
        run = ledger.start(room / "r1", dict(order, writer=road(writer)), item_rows(names))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, story.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        calls = list(writer.calls)
        lines = lines_of(run.folder)
        before, changes = len(lines), run.changes
        assert story.work(run) is False                    # a second turn changes nothing
        assert len(lines_of(run.folder)) == before and run.changes == changes
    assert run.finished()
    # one bible per run: one in the planner's list, one item, one WRITE call
    planned = install["planner"].items(order)
    assert [row["id"] for row in planned if row["id"] == "bible"] == ["bible"]
    assert [name for name in run.items if name == "bible"] == ["bible"]
    writes = calls_of(calls, "WRITE")
    assert [name for name, _ in writes].count("bible") == 1
    assert writes[0][0] == "bible"                         # the bible is the first word written
    # the bible writer got the filled template brief and the whole-page room
    bible = run.items["bible"]
    assert bible["brief"] == story.brief(order)
    assert "People to write: 2" in bible["brief"] and "## STORY" in bible["brief"]
    assert "Outfits:" in bible["brief"] and "{" not in bible["brief"]
    assert bible["max_chars"] == story.BIBLE_CHARS == writers.GUIDE_CHARS == 6000
    # written first: no later writer starts before the bible item is done
    bible_done = max(i for i, line in enumerate(lines)
                     if line.get("event") == "move" and line.get("item") == "bible"
                     and line.get("to") == "done")
    later_calls = [i for i, line in enumerate(lines)
                   if line.get("event") == "writer" and line.get("stage") == "call"
                   and line.get("item") != "bible"]
    assert later_calls and min(later_calls) > bible_done
    # every later text item waits for the bible, so every later writer and checker sees it whole
    for name in names[1:]:
        assert "bible" in run.items[name]["waits_for"], name
    later = [(n, c) for n, c in writes if n != "bible"]
    later += [(n, c) for n, c in calls_of(calls, "CHECK") if n != "bible"]
    assert sorted({name for name, _ in later}) == sorted(names[1:])
    for name, content in later:
        assert GOOD_BIBLE in content, name
    # the engine's own check passed on the bible and on both prompts
    assert bible["bible_problems"] == []
    assert run.items["prompt-face-01"]["story_problems"] == []
    assert run.items["prompt-clip-01"]["story_problems"] == []
    assert [line for line in lines if line.get("event") == "story"] == []


# ── U25-A1  R-STORY-1: every part the bible must hold, and 2 outfits at most ──
def test_u25_a1_r_story_1_bible_holds_every_part_and_caps_outfits_at_two(install):
    story = install["story"]
    raw = story.template()
    for heading in ("## STORY", "## CHARACTERS", "## PLACES", "## KEY PROPS",
                    "## PRODUCT", "## LOOK"):
        assert heading in raw, heading
    for field in ("Age:", "Face:", "Hair:", "Build:", "Voice:", "Outfits:"):
        assert field in raw, field
    assert "Two outfits" in raw and "CAPITALS" in raw
    filled = story.brief({"video": "music", "length_s": 60, "characters": 2, "places": 2,
                          "props": 1, "products": 1, "brief": "Maya and Tasha bake cookies."})
    assert "{" not in filled and "People to write: 2" in filled
    assert "Key props to write: 1" in filled and "Maya and Tasha bake cookies." in filled

    doc = story.parse(GOOD_BIBLE)
    assert len(doc["story"]) == 4
    assert [c["name"] for c in doc["characters"]] == ["MAYA", "TASHA"]
    maya = doc["characters"][0]
    assert maya["age"].startswith("34") and maya["face"].startswith("warm brown eyes")
    assert maya["outfits"] == ["denim apron over a cream sweater",
                               "red coat and dark jeans"]
    assert [p["name"] for p in doc["places"]] == ["KITCHEN", "STREET"]
    assert [p["name"] for p in doc["props"]] == ["RED APRON"]
    assert [p["name"] for p in doc["product"]] == ["SWEET DETAILS COOKIE KIT"]
    assert doc["look"].startswith("Warm amber light")
    assert story.bible_problems(GOOD_BIBLE) == []

    # planted: a third outfit, a missing voice, a missing face, no look, no product, no beat
    three = GOOD_BIBLE.replace("- blue raincoat\n", "- blue raincoat\n- grey jumper\n")
    found = story.bible_problems(three)
    assert any("TASHA" in p and "3 outfits" in p and "2 at most" in p for p in found), found
    no_voice = GOOD_BIBLE.replace("Voice: bright, quick and friendly\n", "")
    found = story.bible_problems(no_voice)
    assert any("TASHA" in p and "no voice" in p for p in found), found
    no_face = GOOD_BIBLE.replace(
        "Face: warm brown eyes, round face, freckles on her cheeks", "Face: ...")
    found = story.bible_problems(no_face)
    assert any("MAYA" in p and "no face" in p for p in found), found
    no_look = GOOD_BIBLE[:GOOD_BIBLE.index("## LOOK")]
    assert any(p.startswith("LOOK") for p in story.bible_problems(no_look))
    no_product = GOOD_BIBLE.replace("## PRODUCT", "## NOTES")
    assert any(p.startswith("PRODUCT") for p in story.bible_problems(no_product))
    start, end = GOOD_BIBLE.index("## STORY"), GOOD_BIBLE.index("## CHARACTERS")
    no_beats = GOOD_BIBLE[:start] + GOOD_BIBLE[end:]
    assert any(p.startswith("STORY") for p in story.bible_problems(no_beats))


# ── U25-A1  R-STORY-1: a prompt names only people and places in the bible ──
def test_u25_a1_r_story_1_prompts_name_only_people_and_places_in_the_bible(install):
    story = install["story"]
    assert story.prompt_problems(GOOD_BIBLE, GOOD_PICTURE_PROMPT) == []
    assert story.prompt_problems(GOOD_BIBLE, GOOD_CLIP_PROMPT) == []
    assert story.prompt_problems(
        GOOD_BIBLE,
        "IMAGE1 = MAYA, face. AUDIO1 is the voice. 0-7 s: MAYA'S hands dust the counter "
        "in the KITCHEN.") == []
    # planted stranger in a picture prompt
    bad_picture = GOOD_PICTURE_PROMPT + " ZED hands MAYA a wooden spoon."
    found = story.prompt_problems(GOOD_BIBLE, bad_picture)
    assert any("ZED" in p and "not in the bible" in p for p in found), found
    # planted stranger in a clip prompt
    bad_clip = GOOD_CLIP_PROMPT.replace(
        "MAYA stands at the steel counter", "MAYA and ZED stand at the steel counter")
    found = story.prompt_problems(GOOD_BIBLE, bad_clip)
    assert any("ZED" in p for p in found), found
    # planted stranger places: capitals in the action, lower case in the legend
    found = story.prompt_problems(
        GOOD_BIBLE, "Image1 = MAYA, face. MAYA runs to the VOLCANO at dawn.")
    assert any("VOLCANO" in p for p in found), found
    found = story.prompt_problems(
        GOOD_BIBLE, "Image1 = MAYA, face. Image3 = the rooftop. MAYA stands alone at dawn.")
    assert any("rooftop" in p for p in found), found
    # a stranger in a legend written in title case is flagged too
    found = story.prompt_problems(
        GOOD_BIBLE, "Image1 = Derek, face. Image2 = the KITCHEN. He waves at MAYA.")
    assert any("Derek" in p for p in found), found
    # the names come from the bible's own headings
    assert story.names(GOOD_BIBLE)["characters"] == ["MAYA", "TASHA"]
    assert story.names(GOOD_BIBLE)["places"] == ["KITCHEN", "STREET"]
    assert story.strangers(GOOD_BIBLE, "the RED APRON on the KITCHEN counter") == []
    # a bible with no names cannot bless a prompt
    assert story.prompt_problems("", GOOD_PICTURE_PROMPT)


# ── U25-A1  R-STORY-1: a planted stranger prompt is flagged in the run ledger ──
def test_u25_a1_r_story_1_a_planted_stranger_is_flagged_in_the_ledger(
        room, install, monkeypatch):
    ledger, meter, story = install["ledger"], install["meter"], install["story"]
    writers, FakeWriter = install["writers"], install["FakeWriter"]
    bad = ("Image1 = MAYA, face. Image2 = the KITCHEN. "
           "MAYA laughs with ZED at the steel counter.")
    order = {"writer": None, "video": "music", "length_s": 60, "characters": 2,
             "places": 2, "products": 1}
    with FakeWriter(seconds=0) as writer:
        writer.on("WRITE bible", text=GOOD_BIBLE, times=None)
        writer.on("WRITE prompt-face-01", text=GOOD_PICTURE_PROMPT, times=None)
        writer.on("WRITE prompt-clip-01", text=bad, times=None)
        run = ledger.start(room / "r1", dict(order, writer=road(writer)),
                           item_rows(["bible", "prompt-face-01", "prompt-clip-01"]))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, story.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        lines = lines_of(run.folder)
    assert run.finished()
    assert run.items["prompt-face-01"]["story_problems"] == []
    flagged = run.items["prompt-clip-01"]["story_problems"]
    assert flagged and any("ZED" in p for p in flagged), flagged
    events = [line for line in lines if line.get("event") == "story"]
    assert len(events) == 1 and events[0]["item"] == "prompt-clip-01", events
    assert events[0]["field"] == "story_problems"
    assert any("ZED" in p for p in events[0]["problems"])
    # the planted prompt is still in the run, flagged: the check is a flag, not a stop
    assert run.items["prompt-clip-01"]["status"] == "done"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
