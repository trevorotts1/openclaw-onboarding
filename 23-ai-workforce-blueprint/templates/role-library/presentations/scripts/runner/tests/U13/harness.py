"""Fakes and fixtures for the U13 prompt assembler tests. No network, no real provider, no paid call."""
from __future__ import annotations

import json
import re
import sys
import threading
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner.lanes import prompts as prompts_lane  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer  # noqa: E402

# --------------------------------------------------------------------------------------------------
# three test deck shapes (the proof-run shapes): 10-slide simple, 40-slide selling, 100-slide Signature
# --------------------------------------------------------------------------------------------------

HEADLINES = (
    "Start With One Small Step Today",
    "Name the Cue That Keeps You Moving",
    "The Quiet Method That Finally Holds",
    "Three Moves That Steady the Room",
    "What Changes When You Keep It Small",
    "Your Next Step Is Closer Than You Think",
    "The Habit You Keep Becomes Your Story",
    "Make the First Move Before the Day Starts",
    "A Calm Plan Beats a Loud Promise",
    "Here Is How the Method Works",
)
BULLETS = (
    "Pick one cue that fits today",
    "Keep the first step tiny",
    "Mark the day you kept it",
    "Share the win with a friend",
)
KICKERS = ("STEP ONE", "CLIENT RESULTS", "YOUR NEXT STEP", "THE PROMISE")
FEELINGS = ("vision", "recognition", "pain", "authority", "celebration", "urgency")
SCENES = ("golden_hour", "kitchen", "editorial", "studio", "exterior")
ARCHETYPES = ("A1", "A2", "A3", "A4", "A5")

CAST_TEMPLATES = (
    {"role": "Maya", "descriptor": "Black woman", "skin_tone": "cocoa powder",
     "hair": "shoulder-length box braids", "wardrobe": "warm gold blouse and dark blazer",
     "shot": "medium close-up", "angle": "eye-level", "anchor": "upper-right",
     "lens": "70mm at f/2.8"},
    {"role": "Andre", "descriptor": "Black man", "skin_tone": "espresso brown",
     "hair": "tapered fade", "facial_hair": "short trimmed beard",
     "wardrobe": "charcoal knit polo", "shot": "medium shot", "angle": "eye-level",
     "anchor": "upper-left", "lens": "50mm at f/4"},
    {"role": "Nia", "descriptor": "Black woman", "skin_tone": "mahogany wood",
     "hair": "short locs", "wardrobe": "rust linen jacket", "shot": "three-quarter portrait",
     "angle": "slight low angle", "anchor": "right third", "lens": "70mm at f/2.8"},
    {"role": "Marcus", "descriptor": "Black man", "skin_tone": "chestnut brown",
     "hair": "coils", "facial_hair": "clean-shaven", "wardrobe": "navy button-down shirt",
     "shot": "close-up", "angle": "eye-level", "anchor": "upper-right", "lens": "85mm at f/2"},
    {"role": "Claire", "descriptor": "woman", "skin_tone": "fair",
     "hair": "soft waves", "wardrobe": "cream knit sweater", "shot": "medium close-up",
     "angle": "eye-level", "anchor": "left third", "lens": "50mm at f/2.8"},
    {"role": "Daniel", "descriptor": "man", "skin_tone": "light",
     "hair": "short tapered cut", "wardrobe": "olive overshirt", "shot": "medium shot",
     "angle": "eye-level", "anchor": "right third", "lens": "50mm at f/4"},
)


def _copy_strings(number: int, bullets: int = 1, with_kicker: bool = False):
    headline = "%s (%d)" % (HEADLINES[(number - 1) % len(HEADLINES)], number)
    subhead = "Slide %d: one steady idea for busy people." % number
    words = [headline, subhead]
    if with_kicker:
        words.append(KICKERS[number % len(KICKERS)])
    for i in range(bullets):
        words.append(BULLETS[(number + i) % len(BULLETS)])
    return words


def _slide_number(deck: str, number: int) -> dict:
    if deck == "signature":
        if number <= 11:
            phase = "avatar"
        elif number <= 24:
            phase = "story"
        elif number <= 60:
            phase = "teaching"
        else:
            phase = "pitch"
        if number in (1, 12, 25, 61):
            feeling = "vision"
            scene = "golden_hour"
            archetype = "A4"
        elif phase == "avatar":
            feeling = ("pain", "recognition", "vision")[(number - 1) % 3]
            scene = SCENES[(number - 1) % len(SCENES)]
            archetype = ARCHETYPES[(number - 1) % len(ARCHETYPES)]
        elif phase == "story":
            feeling = ("recognition", "vision", "pain")[(number - 1) % 3]
            scene = SCENES[(number - 1) % len(SCENES)]
            archetype = ARCHETYPES[(number - 1) % len(ARCHETYPES)]
        elif phase == "teaching":
            feeling = "authority"
            scene = SCENES[(number - 1) % len(SCENES)]
            archetype = ARCHETYPES[(number - 1) % len(ARCHETYPES)]
        else:
            feeling = ("urgency", "vision", "celebration")[(number - 1) % 3]
            scene = SCENES[(number - 1) % len(SCENES)]
            archetype = ARCHETYPES[(number - 1) % len(ARCHETYPES)]
        tags = []
        if number in (1, 12, 25, 61):
            tags.append("PHASE-LABEL")
        if number in (2, 25, 61):
            tags += ["HOOK"]
            if number == 2:
                tags.append("CENTRAL-HOOK")
        if phase == "teaching" and (number - 25) % 9 == 0:
            tags.append("STEP-%d" % (1 + (number - 25) // 9))
        if number == 44:
            tags.append("CASE_STUDY")
        if number == 62:
            tags.append("ANCHOR")
        if number == 72:
            tags.append("DROP1")
        if number == 82:
            tags.append("DROP2")
        if number == 92:
            tags.append("DROP3")
        if number == 98:
            tags.append("FINAL")
        return {"phase": phase, "feeling": feeling, "scene_type": scene, "archetype": archetype,
                "tags": tags}
    if deck == "simple":
        feelings = ("vision", "recognition", "pain", "authority", "vision",
                    "authority", "celebration", "urgency", "vision", "authority")
        scenes = ("golden_hour", "kitchen", "kitchen", "studio", "editorial",
                  "studio", "golden_hour", "studio", "editorial", "studio")
        phase = "opening" if number <= 2 else ("close" if number >= 9 else "body")
        return {"phase": phase, "feeling": feelings[number - 1], "scene_type": scenes[number - 1],
                "archetype": ARCHETYPES[(number - 1) % 5], "tags": []}
    # selling: 40 slides
    if number <= 6:
        phase = "opening"
    elif number <= 30:
        phase = "body"
    else:
        phase = "offer"
    tags = []
    if number == 31:
        tags.append("ANCHOR")
    if number == 36:
        tags.append("DROP1")
    if number == 39:
        tags.append("FINAL")
    if number == 40:
        tags.append("RECAP")
    return {"phase": phase, "feeling": FEELINGS[(number - 1) % len(FEELINGS)],
            "scene_type": SCENES[(number - 1) % len(SCENES)],
            "archetype": ARCHETYPES[(number - 1) % len(ARCHETYPES)], "tags": tags}


def _people_numbers(deck: str):
    if deck == "simple":
        return {2, 4, 5, 7, 9}
    if deck == "selling":
        return {n for n in range(1, 41) if n % 5 in (0, 1, 3)}
    return {n for n in range(1, 101) if n % 4 == 0 or n % 7 == 0}


def make_deck(deck: str) -> dict:
    """A deck fixture: outline, copy docs per slide, cast list, intake."""
    count = {"simple": 10, "selling": 40, "signature": 100}[deck]
    people = _people_numbers(deck)
    slides, copies, cast = [], {}, {}
    cast_index = 0
    for number in range(1, count + 1):
        meta = _slide_number(deck, number)
        words = _copy_strings(number, bullets=(number % 3), with_kicker=(number == 33))
        slides.append({
            "slide": number, "phase": meta["phase"],
            "label_slide": "PHASE-LABEL" in meta["tags"],
            "title": "Slide %d: %s" % (number, HEADLINES[(number - 1) % len(HEADLINES)]),
            "purpose": "Carry one idea for slide %d in the %s part." % (number, meta["phase"]),
            "suggested_image": "A real moment that shows the idea of slide %d." % number,
            "tags": list(meta["tags"]),
        })
        doc = {"slide": number, "copy": words, "one_big_idea": "One clear idea for slide %d." % number}
        # Exercise the inference fallbacks on a few slides by leaving the hint out.
        if number % 7 != 0:
            doc["feeling"] = meta["feeling"]
        if number % 5 != 0:
            doc["scene_type"] = meta["scene_type"]
        if number % 6 != 0:
            doc["archetype"] = meta["archetype"]
        if number in people:
            if number == 20:
                doc["people"] = True
            person = dict(CAST_TEMPLATES[cast_index % len(CAST_TEMPLATES)])
            cast_index += 1
            entry = [person]
            if number in (10, 40) and len(CAST_TEMPLATES) > 1:
                entry.append(dict(CAST_TEMPLATES[(cast_index + 1) % len(CAST_TEMPLATES)]))
            cast[str(number)] = entry
        elif number == 21:
            doc["people"] = False
        copies[number] = doc
    title = {"simple": "The Morning Reset", "selling": "The Quiet Habit Course",
             "signature": "The Quiet Habit Signature Talk"}[deck]
    outline = {
        "deck_type": "signature_presentation" if deck == "signature" else "presentation",
        "title": title,
        "slide_count": count,
        "slides": slides,
    }
    intake = {
        "deck_type": outline["deck_type"],
        "title": title,
        "duration_min": {"simple": 10, "selling": 45, "signature": 90}[deck],
        "topic": "A calm way to build one small habit.",
        "audience": "Busy people who start strong and stop.",
        "goal": "Buy my offer" if deck != "simple" else "Just learn",
        "who_in_pictures": "Me and people like my audience",
    }
    if deck != "simple":
        intake["pitch_included"] = True
    else:
        intake["pitch_included"] = False
    return {"name": deck, "title": title, "count": count, "outline": outline,
            "copies": copies, "cast": {"slides": cast}, "intake": intake,
            "style": ({"family": "Inter",
                       "palette": {"background": "#FFFDF8", "primary": "#0A2540",
                                   "secondary": "#F2B134", "ink": "#141414"}}
                      if deck == "selling" else None)}


DECK_SHAPES = {"simple": 10, "selling": 40, "signature": 100}


def write_run(tmp_path, deck: str, *, write_cast: bool = True, write_outline: bool = True,
              write_copy: bool = True, write_style: bool = True) -> Path:
    """Make a run folder for one of the three test deck shapes (files are fixtures, not lane output)."""
    data = make_deck(deck)
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title=data["title"], asked=["deck"])
    (path / "plan" / "intake.json").write_text(json.dumps(data["intake"]), encoding="utf-8")
    if write_outline:
        (path / "plan" / "outline.json").write_text(json.dumps(data["outline"]), encoding="utf-8")
    if write_cast:
        (path / "plan" / "cast.json").write_text(json.dumps(data["cast"]), encoding="utf-8")
    if write_style and data["style"]:
        (path / "plan" / "style.json").write_text(json.dumps(data["style"]), encoding="utf-8")
    for number in range(1, data["count"] + 1):
        if write_copy:
            (path / "copy" / ("slide-%03d.json" % number)).write_text(
                json.dumps(data["copies"][number]), encoding="utf-8")
        (path / "checks" / ("copy-slide-%03d.json" % number)).write_text(
            json.dumps({"slide": number, "pass": True}), encoding="utf-8")
    return path


# --------------------------------------------------------------------------------------------------
# writer and program fakes
# --------------------------------------------------------------------------------------------------

SCENE_SENTENCES = (
    "Warm window light settles across the quiet room while the subject follows the moment with calm deliberate focus. ",
    "A wooden table holds a notebook, a plain cup, and one small object that belongs to this exact story. ",
    "The camera stays close and honest, keeping the hands clear and the face turned toward the light. ",
    "Soft shadows fall across the wall behind the subject, leaving generous clean space for the slide typography. ",
    "A second figure sits nearby in easy conversation, dressed in the same warm palette and natural posture. ",
    "Outside the tall window the street moves slowly, adding real depth and believable texture to the background. ",
    "The mood is steady and hopeful, with attentive eyes and relaxed shoulders that match the slide feeling. ",
    "Every prop sits to scale for a normal living space, keeping the world grounded and true to the person's station. ",
    "The hero subject reads clearly against the softer background, separated by a gentle rim light and depth of field. ",
    "A calm gesture of the hand draws the eye to the small object in the center of the frame without clutter. ",
    "Fine texture stays visible in the skin, the fabric, and the wood, keeping the whole frame natural and rich. ",
    "The light falls from one clear direction, carrying warmth across the cheek and leaving the background quiet. ",
)
SCENE_WORDS = ("fine", "detail", "warm", "shadow", "calm", "focus", "quiet", "depth", "steady",
               "gentle", "texture", "real")


def make_scene(chars: int) -> str:
    """Deterministic prose of about `chars` characters ending on a sentence."""
    want = max(2, int(chars))
    parts: list = []
    total = 0
    index = 0
    while True:
        sentence = SCENE_SENTENCES[index % len(SCENE_SENTENCES)].strip()
        index += 1
        if total + len(sentence) + 1 > want:
            break
        parts.append(sentence)
        total += len(sentence) + 1
    text = " ".join(parts).strip()
    word_index = 0
    while True:
        word = SCENE_WORDS[word_index % len(SCENE_WORDS)]
        word_index += 1
        candidate = (text + " " + word).strip()
        if len(candidate) + 1 > want:
            break
        text = candidate
    text = text.rstrip(" .,;:")
    return (text or "scene") + "."


class FakeSceneWriter:
    """Returns the requested number of scene characters, or behaves badly on chosen slides."""

    def __init__(self, mode: str = "exact", modes: dict = None, fixed_text: str = ""):
        self.mode = mode
        self.modes = dict(modes or {})
        self.fixed_text = fixed_text
        self.calls = []
        self.per_slide = {}
        self.lock = threading.Lock()

    def write(self, shared, own, pictures=()):
        found = re.search(r"SLIDE (\d+) OF", own)
        slide = int(found.group(1)) if found else 0
        topup = "That paragraph was too short" in own
        wanted = re.search(r"(?:in exactly|Add exactly) (\d+) (?:more )?characters", own)
        want = int(wanted.group(1)) if wanted else 0
        with self.lock:
            count = self.per_slide.get(slide, 0) + 1
            self.per_slide[slide] = count
            self.calls.append({"slide": slide, "shared": shared, "own": own, "topup": topup,
                               "want": want, "call": count})
        mode = self.modes.get(slide, self.mode)
        if mode == "exact":
            return Answer(make_scene(want))
        if mode == "short_first":
            return Answer(make_scene(want) if topup else "A brief opening beat in the room.")
        if mode == "empty_first":
            return Answer(make_scene(want) if topup else "")
        if mode == "long":
            return Answer(make_scene(max(want * 4, 30000)))
        if mode == "short_always":
            return Answer("Too short to use here.")
        if mode == "empty":
            return Answer("")
        if mode == "fixed":
            return Answer(self.fixed_text)
        raise ValueError("unknown fake writer mode %r" % (mode,))


class FakeRoom:
    def __init__(self, capacity: int = 1000):
        self.capacity = capacity

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


def real_run_program(argv):
    import subprocess
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True)


def unit_named(name, run_dir, asked=("deck",)):
    for unit in prompts_lane.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def run_unit(unit, run_dir, writer, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs={}, writer=writer,
                  write_line=lambda line: None, run_program=real_run_program,
                  alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


# --------------------------------------------------------------------------------------------------
# a fake deck lane for the real runner: plan/outline, copy and copy_check units over fixture files
# --------------------------------------------------------------------------------------------------

def fake_deck_lane():
    """A stand-in plan + copy lane for the runner test: its units re-save the fixture files."""

    def reader(relative):
        def work(given):
            data = (Path(given.run_dir) / relative).read_bytes()
            return given.save(data)
        return work

    def checker(relative):
        def work(given):
            return given.save('{"pass": true}\n')
        return work

    def units(run_dir, asked):
        if "deck" not in (asked or ()):
            return []
        outline = json.loads((Path(run_dir) / "plan" / "outline.json").read_text(encoding="utf-8"))
        numbers = sorted(int(item.get("slide", i)) for i, item in enumerate(outline["slides"], start=1))
        out = [unit_api.Unit("plan/outline", "plan", "local", "plan/outline.json",
                             reader("plan/outline.json"))]
        for number in numbers:
            tag = "%03d" % number
            out.append(unit_api.Unit(
                "copy/slide-%s" % tag, "deck", "local", "copy/slide-%s.json" % tag,
                reader("copy/slide-%s.json" % tag), needs=("plan/outline",)))
            out.append(unit_api.Unit(
                "copy_check/slide-%s" % tag, "deck", "local", "checks/copy-slide-%s.json" % tag,
                checker("checks/copy-slide-%s.json" % tag), needs=("copy/slide-%s" % tag,)))
        return out

    module = types.ModuleType("u13_fake_deck_lane")
    module.AFTER = ()
    module.units = units
    return module


def warm_band_cache(run_dir) -> dict:
    """Resolve the shared prompt enforcer once before a wide test run (it caches per model)."""
    return prompts_lane.band_for(prompts_lane.chosen_model(run_dir))
