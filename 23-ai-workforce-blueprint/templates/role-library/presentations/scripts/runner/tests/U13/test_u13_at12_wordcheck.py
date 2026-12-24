"""U13-AT12: the existing word-check on 100 assembled prompts whose writer part is the single word "scene".

Zero of the four rule codes (AF-P-VERBATIM, AF-HAIR-INAUTHENTIC, AF-LIGHT-PROMPT-MISSING,
AF-FACE-PROMPT-MISSING) may appear, because code pastes the on-slide words, the hair words,
the lighting block and the expression words itself.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from harness import prompts_lane  # noqa: E402

import build_deck as bd  # noqa: E402

FOUR = {"AF-P-VERBATIM", "AF-HAIR-INAUTHENTIC", "AF-LIGHT-PROMPT-MISSING",
        "AF-FACE-PROMPT-MISSING"}
SCENE_ONLY = "scene"


def stage(tmp_path, items, name="stage"):
    """Write assembled prompts as working/prompts/slide-NNN.txt and run build_deck's own checker."""
    root = Path(tmp_path) / name
    working = root / "working"
    (working / "prompts").mkdir(parents=True, exist_ok=True)
    (working / "copy").mkdir(parents=True, exist_ok=True)
    slides = []
    for index, (text, words) in enumerate(items, start=1):
        (working / "prompts" / ("slide-%03d.txt" % index)).write_text(text, encoding="utf-8")
        slides.append({"slide": index, "copy": list(words)})
    (working / "copy" / "slides.json").write_text(json.dumps({"slides": slides}), encoding="utf-8")
    (working / "copy" / "intake.json").write_text(
        json.dumps({"deck_type": "webinar", "pitch_included": False}), encoding="utf-8")
    return bd.check_prompt_qc_deterministic(root)


def codes_of(verdict):
    return [d.get("code") for d in verdict.get("deficiencies", []) if isinstance(d, dict)]


def assemble_scene_only(tmp_path, deck="signature"):
    run_dir = H.write_run(tmp_path, deck)
    data = H.make_deck(deck)
    items = []
    for number in range(1, data["count"] + 1):
        built = prompts_lane.build_prompt(run_dir, number, SCENE_ONLY)
        items.append((built["text"], built["parts"]["words"]))
    return run_dir, data, items


def test_at12_100_assembled_prompts_with_scene_only_word_have_zero_of_the_four_codes(tmp_path):
    _, data, items = assemble_scene_only(tmp_path)
    assert len(items) == 100
    verdict = stage(tmp_path, items)
    assert verdict["n_slides"] == 100
    assert len(verdict["slides"]) == 100
    found = codes_of(verdict)
    assert not (set(found) & FOUR), sorted(set(found) & FOUR)
    # The checker really ran on our files: the one-word writer part is far too short, so the
    # length gate must speak up (proves the verdict is not an empty pass).
    assert "AF-P1" in found
    # Both kinds of slide are in the 100: people slides (hair, lighting, expression checked) and
    # no-people slides.
    people = [number for number, (text, _) in enumerate(items, start=1) if "PEOPLE CAST" in text]
    assert 0 < len(people) < 100
    assert people == sorted(H._people_numbers("signature"))
    for number in people:
        text = items[number - 1][0]
        assert "key light" in text and "fill light" in text and "rim light" in text
        assert "light on top of the hair" in text and "separation light" in text
        assert "FACIAL EXPRESSION AND MOOD" in text
        assert any(tok in text.lower() for tok in prompts_lane.HAIR_DESCRIPTOR_TOKENS)
    for number in range(1, 101):
        if number not in people:
            assert "PEOPLE: no people, just design" in items[number - 1][0]


def test_the_four_codes_are_true_by_construction_not_by_the_writer(tmp_path):
    """The fixed parts alone carry the words, hair, light and expression: writer part is one word."""
    run_dir, _, items = assemble_scene_only(tmp_path, "simple")
    for number, (text, words) in enumerate(items, start=1):
        assert text.count(SCENE_ONLY) >= 1
        low = " ".join(text.split()).lower()
        for word in words:
            assert " ".join(word.split()).lower() in low, (number, word)
        if "PEOPLE CAST" in text:
            copy_doc = json.loads((run_dir / "copy" / ("slide-%03d.json" % number)).read_text())
            outline = json.loads((run_dir / "plan" / "outline.json").read_text())
            slide = prompts_lane._outline_slide(outline, number)
            feeling = prompts_lane._feeling_for(copy_doc, slide)
            assert prompts_lane.EXPRESSION_TABLE[feeling] in text


def test_negative_controls_each_removed_part_makes_its_code_fire(tmp_path):
    """The gate has teeth: removing one pasted part from a people prompt makes its code appear."""
    run_dir = H.write_run(tmp_path, "signature")
    number = 4  # a people slide: Maya, Black woman, box braids
    parts = prompts_lane.fixed_parts(run_dir, number)
    assert "PEOPLE CAST" in parts["before"] and parts["people"] is True
    words = parts["words"]
    intact = prompts_lane.assemble(parts, SCENE_ONLY)

    def check(variant, tag):
        verdict = stage(tmp_path, [(variant, words)], name="stage-" + tag)
        return set(codes_of(verdict))

    assert not (check(intact, "intact") & FOUR)

    no_words = copy.deepcopy(parts)
    before = no_words["before"]
    start = before.index("ON-SLIDE WORDS")
    end = before.index("SCENE PARAGRAPH")
    no_words["before"] = before[:start] + before[end:]
    assert "AF-P-VERBATIM" in check(prompts_lane.assemble(no_words, SCENE_ONLY), "words")

    no_expr = copy.deepcopy(parts)
    expr = prompts_lane.expression_block(parts["feeling"])
    no_expr["before"] = no_expr["before"].replace(expr, "FACIAL EXPRESSION AND MOOD: smiling.")
    assert "AF-FACE-PROMPT-MISSING" in check(prompts_lane.assemble(no_expr, SCENE_ONLY), "expr")

    no_hair = copy.deepcopy(parts)
    no_hair["before"] = no_hair["before"].replace("shoulder-length box braids", "neatly styled hair")
    assert "AF-HAIR-INAUTHENTIC" in check(prompts_lane.assemble(no_hair, SCENE_ONLY), "hair")

    no_light = copy.deepcopy(parts)
    light = prompts_lane.lighting_block(parts["scene_type"], True)
    text = no_light["before"].replace(light, "")
    text = text.replace("LIGHTING DIRECTION AND SEPARATION", "EDGE SEPARATION")
    text = text.replace("rim light", "edge light")
    no_light["before"] = text
    assert "AF-LIGHT-PROMPT-MISSING" in check(prompts_lane.assemble(no_light, SCENE_ONLY), "light")
