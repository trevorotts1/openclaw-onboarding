"""The prompt lane (U13): one picture prompt for every slide, assembled by code.

Lane `deck`, one unit per slide:

    prompt/slide-014 -> prompts/slide-014.txt

Each unit waits for `plan/outline`, `copy/slide-014` and `copy_check/slide-014`.
The runner starts every prompt unit as soon as those three are done.

Code builds every fixed part of the final picture prompt and measures it:

  * the style block (same for every slide in the deck);
  * the cast block for the people on this slide, read from the cast list
    (`plan/cast.json`, or the copy file's `cast` list);
  * the lighting block, picked by a table from the slide's scene type;
  * the expression words, picked by a table from the slide's feeling;
  * the exact on-slide words, pasted from the copy file with a spelling-lock on
    every string. The scene paragraph is never a source of on-slide words: when
    the copy file carries none, the unit fails with a plain reason so the ladder
    repairs the copy;
  * the closing negative block and the mandatory English pin.

Only the scene paragraph comes from the bulk writer. The assembler measures the
fixed parts, reads the model's band from the shared prompt enforcer at run time
(never typed numbers here), and asks the writer for exactly the characters of
scene that land the finished prompt near the band's target. If the result is
short it asks one time for only the missing characters; if it is long code trims
the scene paragraph at a sentence end. The finished prompt is then checked, on
that one file only, by `build_deck.check_prompt_qc_deterministic` before it is
saved by rename.

What a copy unit's file may look like (`copy/slide-NNN.json`): a JSON object
whose on-slide words are under `copy`, `on_slide_words`, `on_slide`,
`slide_words`, `words`, or `lines` (a list of strings, or the component keys
`headline`, `subhead`, `kicker`, `bullets`), with optional per-slide hints:
`feeling` (or `emotion`/`tone`), `scene_type` (or `setting`), `archetype`
(`A1`-`A5`), `one_big_idea`, and `people`/`cast`.

Optional deck data, read from the run's pinned `plan/` folder:

  * `plan/outline.json` (written by the plan lane): slide count, slide list,
    phases, tags;
  * `plan/style.json`: `family` and `palette` (`background`, `primary`,
    `secondary`, `ink` hex values), when the deck has its own style;
  * `plan/cast.json`: people per slide (hair, skin tone, wardrobe, role), keyed
    by slide number, or a list of entries with `slide`, or `{"slides": ...}`.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

try:
    from runner.unit_api import Failed, Unit, UnitFailed
except ImportError:  # loaded as a bare file with the scripts folder on the path
    from unit_api import Failed, Unit, UnitFailed

_SCRIPTS = Path(__file__).resolve().parents[2]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import build_deck as _bd  # noqa: E402

AFTER = ("plan/outline",)
LANE = "deck"
KIND = "bulk"

# --------------------------------------------------------------------------------------------------
# fixed text: the shared style block, the writer recipe and the closing negative block
# --------------------------------------------------------------------------------------------------

DEFAULT_STYLE = {
    "family": "Montserrat",
    "palette": {
        "background": "#FBF7F4",
        "primary": "#C4A44D",
        "secondary": "#B3243F",
        "ink": "#231F20",
    },
}

STYLE_PARAGRAPHS = (
    "FORMAT: Create a 16:9 presentation slide image at 2K resolution (2560x1440 pixels). "
    "White and warm off-white {background} base background with a light, bright, gallery-clean tone. "
    "{primary} is used only as an accent element, never more than 20% of the visual area. "
    "No dark, navy, charcoal, black, or near-black background anywhere on the slide. The image is built "
    "in clear foreground, midground, and background depth layers: the hero subject or typographic event "
    "is the midground, the real-world environmental setting is the background, and the foreground is any "
    "blur or scrim device; typography and design devices sit in a crisp front layer above the photograph "
    "and are rendered as designed elements, never embedded in the scene.",

    "BRAND PALETTE AND COLOR THEORY: primary accent {primary} marks value, money emphasis, and divider "
    "rules; secondary accent {secondary} marks action, urgency, and single-word emphasis; headline and "
    "body ink {ink} on {background}; supporting neutral is {background}. The brand hexes do not change; "
    "color theory only governs how these fixed colors relate. Reserve the secondary accent for "
    "maximum-impact moments such as a price reveal or the single most important number on the slide. "
    "Headline contrast declaration: {ink} on {background} gives a WCAG AA contrast ratio well above "
    "16:1, PASS for both normal and large text. Color grading profile: WARM, lifted shadows, warm "
    "midtones, controlled saturation on the subject with a gently desaturated background for "
    "separation, HIGH tonal contrast with soft highlight roll-off so every image in this deck feels "
    "shot in the same warm editorial light. Include the comment line: COLOR VERIFICATION: "
    "PRIMARY={primary}, SECONDARY={secondary}, TERTIARY={background}, DARK_OK=false. Include the "
    "comment line: COLOR GRADING: TEMPERATURE=WARM, SATURATION=controlled warm editorial, "
    "TONAL CONTRAST=HIGH, GRADE=warm cinematic editorial.",

    "TYPOGRAPHY LAW: one typeface family, {family}; hierarchy by weight, never by mixing families. "
    "Headlines and giant numbers use {family} Black; sub-headlines and body beats use {family} "
    "ExtraBold; all-caps letter-spaced kicker labels use {family} Bold; section labels and sub-heads "
    "use {family} SemiBold; tertiary breathing lines use {family} Medium Italic; footnotes use "
    "{family} Regular. Size scale on this 1080-tall slide: giant numbers 110pt to 150pt, hero two-line "
    "headline 62pt to 86pt, secondary headline 42pt to 62pt, sub-headline 24pt to 32pt, body beat 17pt "
    "to 22pt, tertiary italic 16pt to 19pt, kicker label 13pt, footnote 11pt to 13pt. Every text line "
    "names its exact weight and its large size; a font name without weight and size is forbidden. The "
    "typography is designed INTO the image as rendered designed type, baked into the pixels as part of "
    "the composition, never a basic font dropped on top. Basic and platform-default fonts (Calibri, "
    "Arial, Times, system default) are forbidden. All type is flat solid brand color only; never apply "
    "a gradient fill, radial glow, bloom, shimmer, or metallic sheen to any letter.",

    "FONT PLACEMENT AND HIERARCHY STACK: build a deliberate stack: an all-caps letter-spaced kicker "
    "label above a thin gold rule, then a massive charcoal Black two-line headline that dominates the "
    "zone and is the first thing the eye reads, then a secondary accent ExtraBold sub-headline, a "
    "second thin rule, then the charcoal body beat or short bullets, then an optional tertiary italic "
    "line only when this slide calls for it. Anchor the headline to a named third of the frame and keep "
    "every line inside the safe margin. No text appears within 5% of any slide edge. Keep the top-right "
    "corner clear of type and imagery for the real logo added after generation; the prompt never draws, "
    "invents, describes, or places any logo, monogram, wordmark, or brand mark.",

    "THIRDS GRID AND COMPOSITION: use the rule of thirds over the full frame, described as a 3x3 grid "
    "whose upper, middle, and lower thirds cross the left, center, and right thirds. State which third "
    "holds the headline, which third holds the primary subject or visual element, and which zone holds "
    "supporting elements. Name zone percentages numerically when the frame is split, such as a 45/55 "
    "split or a top 55% photo band over a bottom 45% type zone. On any slide with a person, the eyes or "
    "face sit at a thirds-grid intersection with stated camera direction: shot distance (close-up, "
    "medium close-up, medium shot, or three-quarter portrait), camera angle (eye-level or slight low "
    "angle), and a lens and aperture pair that fits the scene without contradictory blur. Use negative "
    "space deliberately as a feature, never as an empty gap. Objects, price tags, inset callouts, badge "
    "chips, and drawn strike lines each get a named thirds zone and never overlap the headline text or "
    "the clean text zone.",

    "LIGHTING DIRECTION AND SEPARATION: premium lifestyle-documentary photography with a clear hero "
    "subject, directional lighting, soft depth separation, and a real believable environment rather "
    "than a flat studio backdrop. The subject is separated from the background by rim light and soft "
    "background blur. No text overlays beyond the headline and the on-slide words quoted here; there "
    "is no footer band and no bottom strip.",

    "PROFESSIONALISM AND STANDALONE ART: this slide must read as a finished, gallery-grade standalone "
    "piece of art complete on its own with no other slide for context: intentional art direction, "
    "focal hierarchy, negative space, depth of field, premium lifestyle-documentary photography, and "
    "large designed typography composed into the image. Never a stock-photo aesthetic, never clipart, "
    "never cartoon, never a plain background with text dropped on top. Flat color slides carry a "
    "low-opacity photographic atmospheric background layer at 10% to 15% opacity behind the type zone "
    "so the type reads cleanly above it. Empty space around the focal point is intentional breathing "
    "room, not unfinished space.",
)

SHARED_RECIPE = (
    "YOUR JOB: write only the scene paragraph for one slide picture prompt. The picture prompt already "
    "carries the full style block, the cast block, the lighting block, the facial expression direction, "
    "the exact on-slide words, and the closing negative block; never repeat or rewrite those blocks. "
    "Write one vivid, plain-English scene paragraph describing the visual moment: the setting, the "
    "action, the props, the people matching the cast list, and the mood. Never put the slide's headline "
    "or any on-slide wording in the paragraph. Use no bullet points, no headings, no markdown, no "
    "labels, no notes, and no placeholders. Write continuous prose the image maker can follow, and "
    "return only the scene paragraph. Write the exact number of characters the task asks for. "
    "Keep the paragraph in plain English a fifth grader can follow and stay strictly inside the scene: "
    "describe what the camera sees, where the moment happens, what the people do, and how the light and "
    "the room feel. Match the mood and setting already chosen for this slide. Keep hands and faces "
    "natural and unobstructed, keep the background calm behind where the type will sit, and never "
    "describe any lettering, captions, logos, charts, slides, screens, or interface. Write about two or "
    "three concrete details instead of a list of adjectives, and make every sentence belong to the same "
    "single moment. Measure the length: the paragraph must be close to the exact character count and "
    "must end with a full sentence."
)

NEGATIVE_BLOCK = (
    "DO-NOT BLOCK (final paragraph):\n"
    "Do not misspell, garble, duplicate, drop, add, substitute, or invent any letter or word; render "
    "every quoted text string exactly as written, letter-for-letter, correctly spelled.\n"
    "Do not draw, invent, redesign, recolor, restyle, or place any logo, monogram, icon, wordmark, "
    "badge, or brand mark anywhere on the slide; the real logo is added after generation and the "
    "top-right corner stays clear.\n"
    "Do not render any bracketed token, any square brackets, the phrases \"owner to confirm\", \"to "
    "supply\", \"client win\", \"real result\", the whole words \"tbd\" and \"placeholder\", \"insert\" "
    "when followed by \"real\" or inside brackets, or \"pending\" when inside brackets or after "
    "\"proof\", \"stat\", \"price\", or \"testimonial\", or any build note; only the quoted "
    "audience-facing copy appears.\n"
    "Do not render any description of the picture, any spoken-script or presenter line, any stage "
    "direction, any telegraphing kicker, any internal build note, or the literal word \"webinar\" as "
    "on-slide text; the slide never narrates the scene it shows.\n"
    "Do not render extra or missing fingers, malformed or fused hands, warped or distorted facial "
    "features, mismatched or asymmetric eyes, distorted teeth, plastic over-smoothed skin, or "
    "unnatural body proportions; hands, faces, and limbs are anatomically correct and natural.\n"
    "Do not place a busy, cluttered, or high-detail background directly behind any text zone; keep "
    "the text zone clean with a scrim, a base-color panel, or negative space so the type stays legible "
    "at presentation distance.\n"
    "Do not render a demographic other than the assigned representation for this slide; do not "
    "lighten, ashen, grey, or desaturate deep skin tones; do not mono-cast the deck; render rich, "
    "warm, dimensional skin true to the captured audience.\n"
    "Do not render any watermark, signature, user-interface artifact, emoji or clipart glyph, em dash, "
    "dark or pure-black background, grainy or banded texture, basic or platform-default font (Calibri, "
    "Arial, Times, system default), any text rendered without a designed weight and large size, any "
    "text within 5% of any slide edge, any text overlapping a human face, or any plain background with "
    "text dropped on top; do not apply any gradient fill, radial glow, bloom, or metallic shimmer to "
    "any text element; all type uses flat solid brand color only.\n"
    "Do not render melanated skin as gray, ashy, muddy, dull, or desaturated.\n"
    "Do not crush Black hair to featureless black; preserve individual strands and shape.\n"
    "Do not smooth skin to plastic, wax, or CGI; preserve fine microtexture.\n"
    "Do not replace a specified hairstyle with a generic one or fuse braided hair into clothing.\n"
    "Do not lighten deep skin in aspirational scenes or darken it for dramatic effect."
)

# --------------------------------------------------------------------------------------------------
# tables: lighting block by scene type, expression words by feeling
# --------------------------------------------------------------------------------------------------

LIGHTING_TABLE = {
    "studio": (
        "Premium daylight studio: a clean daylight studio interior with a large bright window, a broad "
        "window key light from the left, a soft fill light, and a defined rim light; a light on top of "
        "the hair and a separation light along the hair and shoulder edge; the background falls soft and "
        "bright so the subject reads dimensional and clear."
    ),
    "golden_hour": (
        "Golden-hour through real windows: warm golden-hour light streams through tall real windows, a "
        "directional window key light, a gentle fill light, and a warm rim light; a light on top of the "
        "hair and a separation light along the hair and shoulder edge; warm highlights and soft "
        "dimensional shadows with internal texture preserved."
    ),
    "editorial": (
        "Bright editorial interior: a modern editorial interior with tall glass and a clean workspace, "
        "a crisp key light from a large window, a soft fill light, and a controlled rim light; a light "
        "on top of the hair and a separation light along the hair and shoulder edge; high-key and "
        "polished while staying natural."
    ),
    "kitchen": (
        "Soft morning kitchen light: a real home kitchen at the start of the day with a soft window key "
        "light, a gentle fill light, and a subtle rim light; a light on top of the hair and a separation "
        "light along the hair and shoulder edge; warm, lived-in, and entirely believable."
    ),
    "exterior": (
        "Clean overcast exterior: a real street or campus exterior under clean overcast daylight with a "
        "soft key light, a broad fill light, and a gentle rim light; a light on top of the hair and a "
        "separation light along the hair and shoulder edge; an honest neutral mood with clear depth "
        "separation."
    ),
}

LIGHTING_ALIASES = (
    ("golden_hour", ("golden", "vision", "future", "story", "hero", "promise", "sunset", "aspir")),
    ("editorial", ("editorial", "proof", "testimonial", "office", "business", "modern", "work",
                   "desk", "meeting")),
    ("kitchen", ("kitchen", "home", "morning", "pain", "recogn", "family", "dinner", "table",
                 "house", "everyday")),
    ("exterior", ("exterior", "journey", "roadmap", "road", "street", "campus", "outdoor",
                  "overcast")),
    ("studio", ("studio", "authority", "recap", "teach", "portrait", "clean", "brand")),
)

WORLD_JUSTIFICATION = (
    "Setting and world believability: this is a real-world setting chosen because it fits the slide's "
    "one idea and this exact person would actually be in this exact room at this moment; props and "
    "scale match the person's real life and station, a normal lived-in space, not a luxury penthouse "
    "or a fantasy set."
)

SKIN_LIGHTING = {
    "deep": (
        "Lighting for deep and dark skin: light rich, warm, and dimensional with a defined key light, "
        "visible catchlights, modeled cheeks and forehead, and lifted exposure so the face shows its "
        "full tonal range; a rim light and a light on top of the hair keep the subject separated from "
        "the background and avoid any dark crushed silhouette."
    ),
    "light": (
        "Lighting for light skin: light with retained texture and shadow, a directional key light with "
        "real falloff and a soft fill light so the face keeps shape and skin texture and is never "
        "over-lit into a flat, ghostly wash; a rim light and a light on top of the hair separate the "
        "subject cleanly from the background."
    ),
}

DEEP_SKIN_HINTS = ("deep", "dark", "black", "african", "melan", "espresso", "mahogany", "ebony",
                   "obsidian", "onyx", "jet black", "midnight", "charcoal", "chestnut", "coffee",
                   "cocoa", "chocolate", "burnt sienna", "toffee", "copper", "caramel", "cinnamon",
                   "butterscotch", "pecan", "honey wheat", "golden", "brown")

EXPRESSION_TABLE = {
    "pain": "brow tension, distant gaze, jaw set, the 2am-spreadsheet face",
    "recognition": "eyes lifting, the \"that's me\" half-smile",
    "vision": "relieved, arrived, soft confident smile, shoulders down",
    "authority": "direct to camera, settled, certain, no grin",
    "celebration": "open-mouth joy, motion, hands up",
    "urgency": "leaning in, serious warmth, hand extended",
}

FEELING_ALIASES = (
    ("pain", ("pain", "problem", "struggle", "stuck", "ache", "frustrat", "fear", "loss", "hurt",
              "worried", "overwhelmed")),
    ("recognition", ("recognition", "realis", "realiz", "relat", "that's me", "resonat", "mirror")),
    ("vision", ("vision", "future", "promise", "dream", "transform", "result", "aspir", "hope",
                "after", "win")),
    ("celebration", ("celebration", "celebrat", "joy", "success", "reward", "congrat")),
    ("urgency", ("urgency", "urgent", "close", "cta", "call to action", "action", "deadline",
                 "now", "scarcity", "enroll")),
    ("authority", ("authority", "credib", "proof", "expert", "trust", "teach", "lesson", "step",
                   "story", "method")),
)

HAIR_DESCRIPTOR_TOKENS = ("coils", "coily", "locs", "afro", "twist-out", "twists", "braids",
                          "cornrows", "fade", "tapered", "natural hair", "silk press", "bantu",
                          "wash-and-go", "low cut", "buzz cut", "waves", "ponytail", "bun", "updo",
                          "bob")

ARCHETYPES = ("A1", "A2", "A3", "A4", "A5")


# --------------------------------------------------------------------------------------------------
# the lane
# --------------------------------------------------------------------------------------------------

def units(run_dir, asked):
    """One prompt unit per slide when the deck is asked for; the same list every time for the same plan."""
    if not any(str(lane) == "deck" for lane in (asked or ())):
        return []
    outline = _read_json(Path(run_dir) / "plan" / "outline.json")
    numbers = _slide_numbers(outline)
    if numbers is None:
        raise RuntimeError("the plan outline is not ready yet, so the prompt list cannot be built")
    out = []
    for number in numbers:
        tag = "%03d" % number
        out.append(Unit(
            "prompt/slide-%s" % tag, LANE, KIND, "prompts/slide-%s.txt" % tag, _work_for(number),
            needs=("plan/outline", "copy/slide-%s" % tag, "copy_check/slide-%s" % tag)))
    return out


def _work_for(number: int):
    def work(given):
        return write_prompt(given, number)
    return work


# --------------------------------------------------------------------------------------------------
# one prompt unit
# --------------------------------------------------------------------------------------------------

def write_prompt(given, ordinal: int):
    """Measure the fixed parts, ask the bulk writer for the scene, fit the band, word-check, save."""
    run_dir = Path(given.run_dir)
    model = chosen_model(run_dir)
    band = band_for(model)
    parts = fixed_parts(run_dir, ordinal)
    fixed_len = len(assemble(parts, ""))
    if fixed_len >= band["max"]:
        _fail("The fixed parts of this picture request are already longer than allowed. I will try again.")

    want = band["target"] - fixed_len
    if want < 1:
        want = max(1, band["max"] - fixed_len - 2)
    if given.writer is None:
        _fail("The writing service is not ready for the picture request. I will try again.")
    shared = shared_text(run_dir)
    answer = given.writer.write(shared, own_task(run_dir, ordinal, want, last_reason=given.last_reason))
    scene = _clean_scene(getattr(answer, "text", "") or "")
    text = assemble(parts, scene)
    band_problem = _band_code(text, model)

    if band_problem == "AF-P1":
        measured = _counted(model, text)
        missing = max(1, band["target"] - measured)
        answer2 = given.writer.write(
            shared, own_task(run_dir, ordinal, missing, last_reason=given.last_reason,
                             existing_scene=scene, topup=True))
        extra = _clean_scene(getattr(answer2, "text", "") or "")
        scene = (scene + "\n\n" + extra).strip() if extra else scene
        text = assemble(parts, scene)
        band_problem = _band_code(text, model)

    if band_problem == "AF-P2":
        scene = _trim_scene(run_dir, ordinal, scene, parts, fixed_len, band, model)
        text = assemble(parts, scene)
        band_problem = _band_code(text, model)

    if band_problem == "AF-P1":
        _fail("The scene paragraph came back too short for the picture request. I will try again.")
    if band_problem is not None:
        _fail("The picture request is still outside its allowed length. I will try again.",
              detail="band problem %s" % band_problem)

    given.alive()
    codes = _wordcheck(given, ordinal, text, parts["words"])
    if codes:
        _fail("The picture request did not pass the word check. I will try again.",
              detail="word check codes: %s" % ", ".join(sorted(codes)))
    return given.save(text.strip() + "\n")


def _band_code(text: str, model: str) -> Optional[str]:
    problems = _bd._length_problems(text, model)
    return problems[0][0] if problems else None


def _trim_scene(run_dir, ordinal: int, scene: str, parts: Mapping[str, Any], fixed_len: int,
                band: Mapping[str, int], model: str) -> str:
    """Trim the scene paragraph at a sentence end so the finished prompt fits the top of the band."""
    allowed = band["max"] - fixed_len
    if allowed <= 0:
        _fail("The fixed parts of this picture request leave no room for the scene. I will try again.")
    scene = _clean_scene(scene)
    cut = scene[:allowed]
    ends = [m.end() for m in re.finditer(r"[.!?](?:\s+|$)", cut)]
    chosen: Optional[str] = None
    for end in reversed(ends):
        candidate = scene[:end].strip()
        if fixed_len + len(candidate) >= band["low"]:
            chosen = candidate
            break
    if chosen is None:
        space = cut.rfind(" ")
        chosen = (cut[:space] if space > 0 else cut).strip()
    while len(chosen) > 1 and _band_code(assemble(parts, chosen), model) == "AF-P2":
        trimmed = chosen[: allowed - 1].rstrip() if allowed > 1 else ""
        space = trimmed.rfind(" ")
        chosen = (trimmed[:space] if space > 0 else trimmed).strip()
        allowed -= 1
    if not chosen:
        _fail("The picture request could not be shortened to its allowed length. I will try again.")
    return chosen


def _wordcheck(given, ordinal: int, text: str, words: Sequence[str]) -> List[str]:
    """Run build_deck.check_prompt_qc_deterministic on THIS ONE file, in a small stage folder."""
    run_dir = Path(given.run_dir)
    prompts_dir = run_dir / "prompts"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".wordcheck-%03d-" % ordinal, dir=str(prompts_dir)))
    try:
        working = stage / "working"
        (working / "prompts").mkdir(parents=True, exist_ok=True)
        (working / "copy").mkdir(parents=True, exist_ok=True)
        (working / "prompts" / "slide-01.txt").write_text(text, encoding="utf-8")
        (working / "copy" / "slides.json").write_text(
            json.dumps({"slides": [{"slide": 1, "copy": list(words)}]}, ensure_ascii=False),
            encoding="utf-8")
        # A one-file check has no deck-level pitch question; the copy and pitch deck checks defer.
        (working / "copy" / "intake.json").write_text(
            json.dumps({"deck_type": "webinar", "pitch_included": False}), encoding="utf-8")
        verdict = _bd.check_prompt_qc_deterministic(stage)
        slide = (verdict.get("slides") or {}).get(1) or {}
        return [str(d.get("code")) for d in (slide.get("deficiencies") or [])
                if isinstance(d, Mapping) and d.get("severity") in ("fatal", "reauthor")]
    finally:
        shutil.rmtree(stage, ignore_errors=True)


# --------------------------------------------------------------------------------------------------
# meters, model, band
# --------------------------------------------------------------------------------------------------

def chosen_model(run_dir) -> str:
    """The picture model picked for this run; the catalog default when the run has not picked one."""
    root = Path(run_dir)
    for path in (root / "plan" / "picture_model.json", root / "picture_model.json"):
        doc = _read_json(path)
        if isinstance(doc, dict):
            value = doc.get("model") or doc.get("id") or doc.get("picture_model")
            if isinstance(value, str) and value.strip():
                return value.strip()
    run = _read_json(root / "RUN.json")
    if isinstance(run, dict):
        for key in ("picture_model", "image_model"):
            value = run.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return _bd.MODEL_T2I


# One lock and one read-only memo for the band: the shared enforcer's first lookup starts a
# subprocess and is not thread-safe, so a hundred prompt units starting together must not each
# start one. The band never changes during a run.
_BAND_LOCK = threading.Lock()
_BAND_CACHE: Dict[str, Dict[str, int]] = {}


def band_for(model: Optional[str] = None) -> Dict[str, int]:
    """The owner band for the chosen model, read at run time from the shared prompt enforcer."""
    model_id = model or _bd.MODEL_T2I
    with _BAND_LOCK:
        cached = _BAND_CACHE.get(model_id)
        if cached is not None:
            return dict(cached)
        try:
            verdict = _bd.KPE.check(model_id, "")
        except Exception as exc:  # noqa: BLE001 -- a band that cannot be read is a failed try, never a guess
            _fail("I could not read the size limit for the picture model. I will try again.",
                  detail="%s: %s" % (type(exc).__name__, exc))
        maximum = verdict.get("max")
        if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum <= 0:
            _fail("I could not read the size limit for the picture model. I will try again.",
                  detail="no maximum resolved")
        hard = verdict.get("hard_floor")
        low = hard if isinstance(hard, int) and 0 < hard <= maximum else verdict.get("floor")
        if not isinstance(low, int) or isinstance(low, bool) or not 0 < low <= maximum:
            _fail("I could not read the size limit for the picture model. I will try again.",
                  detail="no low bound resolved")
        target = verdict.get("target_min")
        if not isinstance(target, int) or isinstance(target, bool) or not low <= target <= maximum:
            target = low + (maximum - low) // 2
        band = {"max": int(maximum), "low": int(low), "target": int(target)}
        _BAND_CACHE[model_id] = dict(band)
        return band


def _counted(model: str, text: str) -> int:
    try:
        verdict = _bd.KPE.check(model, text)
        chars = verdict.get("chars")
        if isinstance(chars, int):
            return chars
    except Exception:  # noqa: BLE001 -- fall back to the plain stripped length
        pass
    return len(text.strip())


# --------------------------------------------------------------------------------------------------
# fixed parts
# --------------------------------------------------------------------------------------------------

def fixed_parts(run_dir, ordinal: int) -> Dict[str, Any]:
    """Build every fixed part for one slide. Reads only the run's own plan and copy files."""
    root = Path(run_dir)
    outline = _read_json(root / "plan" / "outline.json")
    if not isinstance(outline, Mapping):
        _fail("The plan for this presentation is not ready yet. I will try again.")
    slide = _outline_slide(outline, ordinal)
    copy_doc = _read_json(root / "copy" / ("slide-%03d.json" % ordinal))
    words = _on_slide_words(copy_doc)
    if not words:
        _fail("The slide words for this slide are missing. I will try again.")
    style = _style_for(root)
    feeling = _feeling_for(copy_doc, slide)
    scene_type = _scene_type_for(copy_doc, slide, feeling)
    archetype = _archetype_for(copy_doc, slide, ordinal)
    cast = _cast_for(root, ordinal, copy_doc, slide)
    deep = any(_is_deep_skin(person) for person in cast)
    section = _text(_field(slide, "phase", "section")) or "main"
    ladder = _ladder_for(slide)
    idea = (_field(copy_doc, "one_big_idea", "big_idea", "idea")
            or _field(slide, "title") or (words[0] if words else "The one idea of this slide"))
    header = "[ARCHETYPE %s] [SECTION: %s] [LADDER: %s]\nONE BIG IDEA: %s" % (
        archetype, _one_line(section, 60), ladder, _one_line(_text(idea), 200))

    style_text = style_block(style)
    cast_text = cast_block(cast, deep)
    lighting_text = lighting_block(scene_type, deep)
    expression_text = expression_block(feeling)
    words_text = on_slide_block(words)

    before = "\n\n".join([header, style_text, cast_text, lighting_text, expression_text, words_text,
                          "SCENE PARAGRAPH (written by the writer):"])
    pin = getattr(_bd, "ENGLISH_PIN", "")
    after = "\n\n".join([NEGATIVE_BLOCK, pin]) if pin else NEGATIVE_BLOCK
    return {"before": before, "after": after, "words": words, "ordinal": ordinal,
            "archetype": archetype, "section": section, "feeling": feeling,
            "scene_type": scene_type, "people": bool(cast)}


def assemble(parts: Mapping[str, Any], scene: str) -> str:
    """Join the fixed parts around the writer's scene paragraph."""
    return parts["before"].rstrip() + "\n\n" + (scene or "").strip() + "\n\n" + parts["after"].lstrip()


def build_prompt(run_dir, ordinal: int, scene: str = "", model: Optional[str] = None) -> Dict[str, Any]:
    """Build the fixed parts and the finished prompt for one slide; also returns the measures."""
    parts = fixed_parts(run_dir, ordinal)
    band = band_for(model or chosen_model(run_dir))
    fixed = len(assemble(parts, ""))
    return {"text": assemble(parts, scene), "parts": parts, "fixed_chars": fixed, "band": band,
            "scene_target": band["target"] - fixed}


def shared_text(run_dir) -> str:
    """The shared style block and the writer recipe, first in every writer call for this deck."""
    style = _style_for(Path(run_dir))
    return style_block(style).strip() + "\n\n" + SHARED_RECIPE


def style_block(style: Mapping[str, Any]) -> str:
    palette = dict(DEFAULT_STYLE["palette"])
    palette.update({k: v for k, v in (style.get("palette") or {}).items() if _HEX.match(str(v))})
    family = _text(style.get("family")) or DEFAULT_STYLE["family"]
    values = dict(palette)
    values["family"] = family
    return "\n\n".join(p.format(**values) for p in STYLE_PARAGRAPHS)


def cast_block(cast: Sequence[Mapping[str, str]], deep: bool) -> str:
    if not cast:
        return ("PEOPLE: no people, just design. This slide casts no people and shows no faces or "
                "figures; no people element is drawn. The layout is pure design, typography, and "
                "object placement.")
    lines = ["PEOPLE CAST (three engines, match this cast exactly, render with dignity, warmth, and "
             "accurate skin-tone fidelity):"]
    for index, person in enumerate(cast, start=1):
        descriptor = _text(person.get("descriptor") or person.get("demographic") or person.get("who"))
        role = _text(person.get("role") or person.get("name")) or ("person %d" % index)
        skin = _text(person.get("skin_tone") or person.get("skin")) or "natural skin tone"
        hair = _hair_phrase(_text(person.get("hair") or person.get("hairstyle")))
        wardrobe = _text(person.get("wardrobe") or person.get("attire") or person.get("clothing")) \
            or "smart casual wardrobe in the brand palette"
        facial = _text(person.get("facial_hair"))
        shot = _text(person.get("shot")) or "medium close-up"
        angle = _text(person.get("angle")) or "eye-level"
        anchor = _text(person.get("anchor")) or "upper-right"
        lens = _text(person.get("lens")) or "70mm at f/2.8"
        who = ("%s, a %s" % (role, descriptor)) if descriptor else role
        if "woman" in descriptor.lower() or "man" in descriptor.lower():
            who = ("%s, a %s" % (role, descriptor)) if role else ("a " + descriptor)
        person_line = (
            "%d. %s: skin tone %s; hairstyle %s, rendered with visible individual strands and true "
            "shape; wardrobe %s; " % (index, who, skin, hair, wardrobe))
        if facial:
            person_line += "facial hair %s; " % facial
        elif "man" in descriptor.lower():
            person_line += "facial hair: clean-shaven, recorded as a deliberate choice; "
        person_line += (
            "expression and posture in the facial expression block below; camera direction: %s, %s, "
            "subject anchored at the %s third intersection, %s. Keep the hairstyle distinct from "
            "shoulders and clothing and never replace it with a generic style." % (
                shot, angle, anchor, lens))
        if _is_deep_skin(person):
            person_line += (" Render deep melanated skin with rich chromatic depth: warm brown and "
                            "golden tones with subtle red undertones, fine microtexture preserved, "
                            "never ashen or desaturated.")
        lines.append(person_line)
    return "\n".join(lines)


def lighting_block(scene_type: str, deep: bool) -> str:
    row = LIGHTING_TABLE.get(scene_type) or LIGHTING_TABLE["studio"]
    doctrine = SKIN_LIGHTING["deep"] if deep else SKIN_LIGHTING["light"]
    return "LIGHTING AND WORLD:\n%s\n%s\n%s" % (row, doctrine, WORLD_JUSTIFICATION)


def expression_block(feeling: str) -> str:
    phrase = EXPRESSION_TABLE.get(feeling) or EXPRESSION_TABLE["authority"]
    return ("FACIAL EXPRESSION AND MOOD (%s): %s. Physical cues: gaze, eyelids, brow tension, mouth "
            "and jaw, shoulder position, hand behavior, and head angle all match this feeling; never a "
            "generic broad camera smile." % (feeling.replace("_", " "), phrase))


def on_slide_block(words: Sequence[str]) -> str:
    lines = ["ON-SLIDE WORDS (verbatim, the only text that may appear on the slide; every string is "
             "pinned letter-for-letter):"]
    for index, word in enumerate(words):
        label = "The slide headline reads exactly" if index == 0 else "The next on-slide line reads exactly"
        lines.append(
            "- %s: \"%s\". Render this exact string, letter-for-letter, correctly spelled, with no "
            "added, dropped, doubled, or substituted characters: \"%s\". Do not alter, misspell, "
            "duplicate, abbreviate, translate, or garble any character of it." % (label, word, word))
    lines.append("SPELLING-LOCK: every quoted on-slide string above is locked; render each exact "
                 "string exactly as spelled, spelled exactly as written, letter-for-letter, with no "
                 "added, dropped, doubled, or substituted characters.")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------------
# the writer's own task
# --------------------------------------------------------------------------------------------------

def own_task(run_dir, ordinal: int, chars: int, *, last_reason: str = "",
             existing_scene: str = "", topup: bool = False) -> str:
    """This slide's part of the writer call: its words, neighbours, guidance and exact length."""
    root = Path(run_dir)
    outline = _read_json(root / "plan" / "outline.json")
    slide = _outline_slide(outline, ordinal) if isinstance(outline, Mapping) else {}
    copy_doc = _read_json(root / "copy" / ("slide-%03d.json" % ordinal))
    words = _on_slide_words(copy_doc)
    total = len(_slide_numbers(outline) or [])
    feeling = _feeling_for(copy_doc, slide)
    scene_type = _scene_type_for(copy_doc, slide, feeling)
    archetype = _archetype_for(copy_doc, slide, ordinal)
    cast = _cast_for(root, ordinal, copy_doc, slide)
    lines = [
        "SLIDE %d OF %d" % (ordinal, max(total, ordinal)),
        "Slide title: %s" % (_one_line(_text(_field(slide, "title")), 120) or "Slide %d" % ordinal),
        "Slide purpose: %s" % (_one_line(_text(_field(slide, "purpose", "body")), 200)
                               or "This slide carries one clear idea."),
        "Archetype: %s. Feeling: %s. Scene type: %s." % (archetype, feeling.replace("_", " "),
                                                        scene_type.replace("_", " ")),
        "Before this slide: %s" % _neighbour_line(outline, ordinal - 1),
        "After this slide: %s" % _neighbour_line(outline, ordinal + 1),
        "On-slide words (for reference only; never repeat them or any of their wording in the scene "
        "paragraph):",
    ]
    for word in words:
        lines.append("- \"%s\"" % word)
    if cast:
        people = "; ".join(
            "%s (%s, skin tone %s, hair %s, wardrobe %s)" % (
                _text(p.get("role") or p.get("name")) or "a person",
                _text(p.get("descriptor") or p.get("demographic") or p.get("who")) or "person",
                _text(p.get("skin_tone") or p.get("skin")) or "natural skin tone",
                _hair_phrase(_text(p.get("hair") or p.get("hairstyle"))),
                _text(p.get("wardrobe") or p.get("attire") or p.get("clothing")) or "smart casual")
            for p in cast)
        lines.append("People in this picture: %s. Describe these same people and wardrobe; never a "
                     "different person." % people)
    else:
        lines.append("People in this picture: no people, just design. Do not describe any person, "
                     "face, or figure.")
    if topup:
        lines.append("You already wrote this scene paragraph:")
        lines.append(existing_scene.strip())
        lines.append("That paragraph was too short for the picture request. Add exactly %d more "
                     "characters of new scene description that continues the same scene naturally, "
                     "without repeating the existing paragraph. Return only the new additional text, "
                     "plain continuous prose, no heading, no list, no notes." % chars)
    else:
        lines.append("Write the scene paragraph in exactly %d characters (about %d words). Plain "
                     "continuous prose only: no title, no list, no quotes around the paragraph, no "
                     "preamble, and no commentary. Do not put any text that should appear on the slide "
                     "in the paragraph." % (chars, max(1, chars // 6)))
    if last_reason:
        lines.append("The last try did not work: %s Fix that in this scene paragraph." % last_reason)
    return "\n".join(lines)


def _neighbour_line(outline, number: int) -> str:
    if not isinstance(outline, Mapping) or number < 1:
        return "This is the first slide." if number < 1 else "No line is available."
    slide = _outline_slide(outline, number)
    if not slide:
        return "This is the last slide." if number > 1 else "No line is available."
    title = _text(_field(slide, "title"))
    purpose = _text(_field(slide, "purpose", "body"))
    line = ": ".join(part for part in (title, purpose) if part)
    return _one_line(line, 160) or "Slide %d." % number


# --------------------------------------------------------------------------------------------------
# reading the run's plan, copy and cast files
# --------------------------------------------------------------------------------------------------

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _read_json(path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _slide_numbers(outline: Any) -> Optional[List[int]]:
    if not isinstance(outline, Mapping):
        return None
    slides = outline.get("slides")
    numbers: List[int] = []
    if isinstance(slides, list):
        for index, item in enumerate(slides, start=1):
            if isinstance(item, Mapping):
                raw = item.get("slide", item.get("slide_number", item.get("ordinal")))
                number = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else index
            else:
                number = index
            if number not in numbers:
                numbers.append(number)
    if not numbers:
        count = outline.get("slide_count")
        if isinstance(count, int) and not isinstance(count, bool) and count > 0:
            numbers = list(range(1, count + 1))
    return sorted(numbers) if numbers else None


def _outline_slide(outline: Any, ordinal: int) -> Dict[str, Any]:
    if not isinstance(outline, Mapping):
        return {}
    slides = outline.get("slides")
    if isinstance(slides, list):
        for index, item in enumerate(slides, start=1):
            if not isinstance(item, Mapping):
                continue
            raw = item.get("slide", item.get("slide_number", item.get("ordinal")))
            number = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else index
            if number == ordinal:
                return dict(item)
    return {}


def _field(doc: Any, *keys: str) -> Any:
    if not isinstance(doc, Mapping):
        return None
    for key in keys:
        value = doc.get(key)
        if value not in (None, "", []):
            return value
    for nested in ("meta", "copy_meta", "slide", "fields"):
        inner = doc.get(nested)
        if isinstance(inner, Mapping):
            found = _field(inner, *keys)
            if found not in (None, "", []):
                return found
    return None


def _strings(value: Any) -> List[str]:
    out: List[str] = []
    if isinstance(value, str):
        text = value.strip()
        if text:
            out.append(text)
    elif isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_strings(item))
    elif isinstance(value, Mapping):
        for key in ("text", "line", "copy", "value", "content"):
            if key in value:
                out.extend(_strings(value.get(key)))
                break
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        out.append(str(value))
    return out


def _on_slide_words(copy_doc: Any) -> List[str]:
    """The exact on-slide words, read ONLY from the copy unit's file."""
    if isinstance(copy_doc, list):
        raw: List[str] = _strings(copy_doc)
    elif isinstance(copy_doc, Mapping):
        raw = []
        for key in ("copy", "on_slide_words", "on_slide", "slide_words", "words", "lines"):
            value = copy_doc.get(key)
            if value not in (None, "", []):
                raw = _strings(value)
                if raw:
                    break
        if not raw:
            parts: List[str] = []
            for key in ("headline", "subhead", "sub_headline", "sub", "kicker",
                        "bullets", "bullet_points", "supporting"):
                if key in copy_doc:
                    parts.extend(_strings(copy_doc.get(key)))
            raw = parts
    else:
        raw = []
    out: List[str] = []
    seen = set()
    for item in raw:
        clean = re.sub(r"\s+", " ", str(item)).strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _style_for(root: Path) -> Dict[str, Any]:
    style = dict(DEFAULT_STYLE)
    style["palette"] = dict(DEFAULT_STYLE["palette"])
    doc = _read_json(root / "plan" / "style.json") or _read_json(root / "plan" / "style_block.json")
    if not isinstance(doc, Mapping):
        return style
    family = _text(doc.get("family") or doc.get("typeface"))
    if family:
        style["family"] = family
    palette = doc.get("palette") or doc.get("colors") or {}
    if isinstance(palette, Mapping):
        for key in ("background", "primary", "secondary", "ink"):
            value = palette.get(key)
            if isinstance(value, str) and _HEX.match(value.strip()):
                style["palette"][key] = value.strip()
    return style


def _feeling_for(copy_doc: Any, slide: Mapping[str, Any]) -> str:
    explicit = _text(_field(copy_doc, "feeling", "emotion", "tone", "mood")) or _text(
        _field(slide, "feeling", "emotion", "tone"))
    key = _key_for(explicit, EXPRESSION_TABLE, FEELING_ALIASES, default="")
    if key:
        return key
    tags = " ".join(str(t) for t in (slide.get("tags") or []) if isinstance(t, str)).lower()
    phase = _text(_field(slide, "phase", "section")).lower()
    hinted = _key_for(tags + " " + phase, EXPRESSION_TABLE, FEELING_ALIASES, default="")
    return hinted or "authority"


def _scene_type_for(copy_doc: Any, slide: Mapping[str, Any], feeling: str) -> str:
    explicit = _text(_field(copy_doc, "scene_type", "setting", "scene_kind")) or _text(
        _field(slide, "scene_type", "setting"))
    key = _key_for(explicit, LIGHTING_TABLE, LIGHTING_ALIASES, default="")
    if key:
        return key
    hinted = _key_for(feeling, LIGHTING_TABLE, LIGHTING_ALIASES, default="")
    if hinted:
        return hinted
    image = _text(_field(slide, "suggested_image", "image"))
    from_image = _key_for(image, LIGHTING_TABLE, LIGHTING_ALIASES, default="")
    return from_image or "studio"


def _key_for(text: str, table: Mapping[str, Any], aliases: Sequence[Tuple[str, Sequence[str]]],
             default: str) -> str:
    low = (text or "").strip().lower().replace("-", " ").replace("_", " ")
    if not low:
        return default
    for key in table:
        if low == key.replace("_", " "):
            return key
    for key, words in aliases:
        if any(word in low for word in words):
            return key
    for key in table:
        if key.replace("_", " ") in low:
            return key
    return default


def _archetype_for(copy_doc: Any, slide: Mapping[str, Any], ordinal: int) -> str:
    raw = _text(_field(copy_doc, "archetype", "layout")) or _text(_field(slide, "archetype"))
    found = re.search(r"(?i)\bA([1-5])\b", raw or "")
    if found:
        return "A" + found.group(1)
    return ARCHETYPES[(max(1, ordinal) - 1) % len(ARCHETYPES)]


def _ladder_for(slide: Mapping[str, Any]) -> str:
    tags = [str(t).upper() for t in (slide.get("tags") or []) if isinstance(t, str)]
    for tag in tags:
        for known in ("FINAL", "DROP3", "DROP2", "DROP1", "ANCHOR", "BUILDUP", "REPITCH"):
            if tag == known or tag.startswith(known + "-"):
                return known
    return "none"


def _load_cast_list(root: Path) -> Dict[str, Any]:
    for name in ("cast.json", "cast_list.json", "casting.json"):
        doc = _read_json(root / "plan" / name)
        if doc:
            return doc
    return {}


def _raw_field(doc: Any, *keys: str) -> Any:
    """The first present key's value, keeping explicit empty values ([] or False) as answers."""
    if not isinstance(doc, Mapping):
        return None
    for key in keys:
        if key in doc:
            return doc.get(key)
    for nested in ("meta", "copy_meta", "slide", "fields"):
        inner = doc.get(nested)
        if isinstance(inner, Mapping):
            for key in keys:
                if key in inner:
                    return inner.get(key)
    return None


def _cast_entries(raw: Any) -> Optional[List[Dict[str, str]]]:
    """Normalise one slide's cast value. [] means no people; None means "people wanted, none named"."""
    if raw in (None, ""):
        return None
    if isinstance(raw, bool):
        return None if raw else []
    if isinstance(raw, (list, tuple)) and not raw:
        return []
    if isinstance(raw, str):
        if "no people" in raw.lower():
            return []
        return [{"role": raw.strip()}]
    if isinstance(raw, Mapping):
        if "people" in raw:
            return _cast_entries(raw.get("people"))
        return [dict(raw)]
    if isinstance(raw, (list, tuple)):
        out: List[Dict[str, str]] = []
        for item in raw:
            if isinstance(item, Mapping):
                if "people" in item:
                    out.extend(_cast_entries(item.get("people")) or [])
                else:
                    out.append(dict(item))
            elif isinstance(item, str) and item.strip():
                out.append({"role": item.strip()})
        return out
    return None


def _cast_for(root: Path, ordinal: int, copy_doc: Any, slide: Mapping[str, Any]) -> List[Dict[str, str]]:
    """People on this slide, from the copy file, the cast list, or the intake's no-people answer."""
    intake = _read_json(root / "plan" / "intake.json")
    who = _text(_field(intake, "who_in_pictures", "people_in_pictures", "representation_mix"))
    if "no people" in who.lower():
        return []

    wanted: Optional[bool] = None

    def from_document(doc: Any) -> Optional[List[Dict[str, str]]]:
        nonlocal wanted
        raw = _raw_field(doc, "cast", "people", "characters")
        if raw is None:
            return None
        entries = _cast_entries(raw)
        if entries:
            return entries
        if entries == []:
            wanted = False
            return []
        if raw is True:
            wanted = True
        return None

    for doc in (copy_doc, slide):
        entries = from_document(doc)
        if entries is not None:
            return entries

    outline = _read_json(root / "plan" / "outline.json")
    if not slide:
        entries = from_document(_outline_slide(outline, ordinal))
        if entries is not None:
            return entries

    doc = _load_cast_list(root)
    entries: Optional[List[Dict[str, str]]] = None
    if isinstance(doc, Mapping):
        slides = doc.get("slides") if isinstance(doc.get("slides"), Mapping) else doc
        for key in (str(ordinal), "%03d" % ordinal, "slide-%03d" % ordinal, "slide-%d" % ordinal):
            if isinstance(slides, Mapping) and key in slides:
                entries = _cast_entries(slides.get(key))
                break
        if entries is None and isinstance(doc.get("entries"), list):
            entries = _cast_for_list(doc["entries"], ordinal)
        if entries is None:
            default = doc.get("default")
            if default is not None:
                entries = _cast_entries(default)
    elif isinstance(doc, list):
        entries = _cast_for_list(doc, ordinal)
    if entries:
        return entries
    if wanted is True:
        _fail("I do not know who is in the picture for this slide yet. I will try again.")
    return []


def _cast_for_list(items: Sequence[Any], ordinal: int) -> Optional[List[Dict[str, str]]]:
    out: List[Any] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        raw = item.get("slide", item.get("slide_number", item.get("ordinal")))
        if raw == ordinal or raw == str(ordinal) or raw == "%03d" % ordinal or raw == "slide-%03d" % ordinal:
            out.append(item)
    if not out:
        return None
    cleaned: List[Dict[str, str]] = []
    for item in out:
        if "people" in item:
            cleaned.extend(_cast_entries(item.get("people")) or [])
        else:
            entry = {k: v for k, v in item.items() if k not in ("slide", "slide_number", "ordinal")}
            cleaned.append(dict(entry))
    return cleaned


def _is_deep_skin(person: Mapping[str, Any]) -> bool:
    blob = " ".join(str(person.get(k) or "") for k in ("skin_tone", "skin", "descriptor", "demographic",
                                                       "who")).lower()
    return any(hint in blob for hint in DEEP_SKIN_HINTS)


def _hair_phrase(hair: str) -> str:
    text = _text(hair) or "natural hair"
    if any(token in text.lower() for token in HAIR_DESCRIPTOR_TOKENS):
        return text
    return text + ", natural hair"


# --------------------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------------------

def _clean_scene(text: str) -> str:
    value = str(text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value).strip()
    return value


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, (list, tuple)):
        return " ".join(part for part in (_text(item) for item in value) if part)
    return ""


def _one_line(text: str, max_chars: int) -> str:
    line = re.sub(r"\s+", " ", text or "").strip()
    return line if len(line) <= max_chars else line[:max_chars - 3].rstrip() + "..."


def _fail(reason: str, detail: str = ""):
    raise UnitFailed(Failed(reason, detail=detail))
