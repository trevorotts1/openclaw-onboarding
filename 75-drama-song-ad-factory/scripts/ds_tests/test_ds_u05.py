#!/usr/bin/env python3
"""U05, R-REG-1 (picture rows): the picture models are in Skill 66's list with KIE's limits, prices and links.

Asks the shipped checks, not the JSON: prompt_limits (the prompt-limit check) and Skill 66's
validate_payload (the picture-count, size and shape check). No network, no key, no paid call.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u05.py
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
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
SKILL_66 = next(p / "66-kie-image" for p in SCRIPTS.parents if (p / "66-kie-image" / "models.json").is_file())
LIST = SKILL_66 / "models.json"
sys.path.insert(0, str(SCRIPTS / "core"))
import prompt_limits as PL  # noqa: E402

_spec = importlib.util.spec_from_file_location("s66_validate_payload", SKILL_66 / "scripts" / "validate_payload.py")
VP = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(VP)

SUNBURST = ("gpt-image-2-6/sunburst-text-to-image", "gpt-image-2-6/sunburst-image-to-image")
FLARE = ("gpt-image-2-6/flare-text-to-image", "gpt-image-2-6/flare-image-to-image")
ECONOMY = ("gpt-image-2-6/economy-text-to-image", "gpt-image-2-6/economy-image-to-image")
NB3 = "nano-banana-3"
PROMPT_LIMIT = {**{m: 32000 for m in SUNBURST + FLARE}, **{m: 20000 for m in ECONOMY}, NB3: 20000}

GPT_PRICE_PAGE = "https://kie.ai/gpt-image-2-6"
TOKEN_USD = {"text_in": 4.50, "image_in": 7.20, "image_out": 27.00}


def rows():
    return {m["canonical_model_id"]: m for m in json.loads(LIST.read_text(encoding="utf-8"))["models"]}


def wrong_limits(path):
    """The models whose answer from the prompt-limit check is not KIE's limit: {model: what it said}."""
    wrong = {}
    for model, limit in PROMPT_LIMIT.items():
        try:
            said = PL.video_caps(model, models_path=path)["prompt"]
        except PL.PromptLimitError as exc:
            said = exc.code
        if said != limit:
            wrong[model] = said
    return wrong


def refused(model, **fields):
    """Skill 66's refusals for one request, as one string ('' = accepted)."""
    return "; ".join(VP.validate({"model": model, "input": dict({"prompt": "a red door"}, **fields)})["errors"])


def pictures(n):
    return ["https://cdn.example.invalid/%d.png" % i for i in range(n)]


def test_the_prompt_limit_check_returns_kies_limits():
    assert wrong_limits(LIST) == {}


def test_a_planted_old_limit_or_missing_row_is_caught(tmp_path):
    doc = json.loads(LIST.read_text(encoding="utf-8"))
    doc["models"] = [m for m in doc["models"] if m["canonical_model_id"] != NB3]
    next(m for m in doc["models"] if m["canonical_model_id"] == SUNBURST[0])["vendor_hard_cap_chars"] = 20000
    planted = tmp_path / "models.json"
    planted.write_text(json.dumps(doc), encoding="utf-8")
    assert wrong_limits(planted) == {SUNBURST[0]: 20000, NB3: "PROMPT_LIMIT_NO_CATALOG"}


@pytest.mark.parametrize("model", PROMPT_LIMIT)
def test_a_prompt_at_the_limit_passes_and_one_character_more_is_refused(model):
    limit = PROMPT_LIMIT[model]
    assert PL.check_request(model, {"prompt": "x" * limit}, models_path=LIST)["ok"]
    with pytest.raises(PL.PromptLimitError) as caught:
        PL.check_request(model, {"prompt": "x" * (limit + 1)}, models_path=LIST)
    assert (caught.value.code, caught.value.cap) == ("PROMPT_OVER_CAP", limit)


@pytest.mark.parametrize("model,field,most", [
    (SUNBURST[1], "input_urls", 16), (FLARE[1], "input_urls", 16), (ECONOMY[1], "input_urls", 16),
    (NB3, "image_input", 14)])
def test_the_picture_count_check(model, field, most):
    assert refused(model, **{field: pictures(most)}) == ""
    assert "exceeds published maximum %d" % most in refused(model, **{field: pictures(most + 1)})


def test_nano_banana_3_has_ten_object_and_four_character_pictures():
    assert rows()[NB3]["reference_images_max_by_kind"] == {"object": 10, "character": 4}


def test_sizes_and_shapes_follow_each_models_own_page():
    assert refused(NB3, resolution="8K", aspect_ratio="8:1") == ""
    for model in (SUNBURST[0], FLARE[0]):
        assert refused(model, resolution="4K", aspect_ratio="3:1", quality="xhigh") == ""
        assert "resolution '8K'" in refused(model, resolution="8K")
    for model in ECONOMY:
        assert refused(model, resolution="1K", aspect_ratio="21:9") == ""
        assert "resolution '2K'" in refused(model, resolution="2K")
        assert "aspect_ratio '3:1'" in refused(model, aspect_ratio="3:1")


def test_every_price_and_its_link():
    price = {model: rows()[model]["pricing"] for model in PROMPT_LIMIT}
    assert price[NB3] == {"unit": "per-image", "source_url": "https://kie.ai/nano-banana-3",
                          "usd_by_resolution": {"1K": 0.02, "2K": 0.03, "4K": 0.045, "8K": 0.09}}
    for model in ECONOMY:
        assert price[model] == {"unit": "per-image", "source_url": GPT_PRICE_PAGE, "usd_by_resolution": {"1K": 0.025}}
    for model in SUNBURST + FLARE:  # billed by tokens: the cost of one picture is not known, so it stays empty
        assert price[model] == {"unit": "per-1m-tokens", "source_url": GPT_PRICE_PAGE, "usd_by_token_type": TOKEN_USD,
                                "usd_per_image": None}


def test_every_row_links_the_page_its_limits_came_from():
    listed = rows()
    assert listed[NB3]["source_url"] == "https://docs.kie.ai/market/google/nano-banana-3.md"
    for model in SUNBURST + FLARE + ECONOMY:
        assert listed[model]["source_url"] == "https://docs.kie.ai/market/gpt/%s.md" % model.replace("/", "-")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
