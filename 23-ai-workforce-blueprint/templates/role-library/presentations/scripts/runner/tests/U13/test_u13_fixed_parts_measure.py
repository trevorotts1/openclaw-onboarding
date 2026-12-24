"""U13: how big the fixed parts really are on the three test decks (10-slide simple, 40-slide selling,
100-slide Signature), measured by the assembler itself and saved in fixed_parts_measured.json."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from harness import prompts_lane  # noqa: E402

DECKS = ("simple", "selling", "signature")
SAVED = HERE / "fixed_parts_measured.json"


def measure(tmp_path):
    out = {}
    for deck in DECKS:
        run_dir = H.write_run(tmp_path / deck, deck)
        data = H.make_deck(deck)
        band = H.warm_band_cache(run_dir)
        shared = prompts_lane.shared_text(run_dir)
        fixed, targets, packs = [], [], []
        people = 0
        for number in range(1, data["count"] + 1):
            built = prompts_lane.build_prompt(run_dir, number, "")
            fixed.append(built["fixed_chars"])
            targets.append(built["scene_target"])
            if built["parts"]["people"]:
                people += 1
            own = prompts_lane.own_task(run_dir, number, max(1, built["scene_target"]))
            packs.append(len(shared) + len(own))
        out[deck] = {
            "slides": data["count"],
            "people_slides": people,
            "band": {"low": band["low"], "target": band["target"], "max": band["max"]},
            "fixed_parts_chars": {"min": min(fixed), "max": max(fixed),
                                  "avg": round(sum(fixed) / len(fixed), 1)},
            "scene_target_chars": {"min": min(targets), "max": max(targets),
                                   "avg": round(sum(targets) / len(targets), 1)},
            "writer_input_chars": {"min": min(packs), "max": max(packs),
                                   "avg": round(sum(packs) / len(packs), 1)},
            "style_block_chars": len(prompts_lane.style_block(prompts_lane._style_for(run_dir))),
            "shared_text_chars": len(shared),
            "negative_block_chars": len(prompts_lane.NEGATIVE_BLOCK),
        }
    return out


def test_measured_fixed_parts_on_the_three_test_decks_match_the_saved_figures(tmp_path):
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    measured = measure(tmp_path)
    assert measured == saved["decks"]
    for deck in DECKS:
        row = saved["decks"][deck]
        assert row["slides"] == H.DECK_SHAPES[deck]
        assert row["fixed_parts_chars"]["min"] > 0
        assert row["scene_target_chars"]["min"] > 0
        assert row["fixed_parts_chars"]["max"] < row["band"]["max"]
        # The writer's first-call pack stays in the small-pack range (R11) and always under its hard line.
        assert row["writer_input_chars"]["max"] < 15000
        assert row["writer_input_chars"]["min"] >= 8000
