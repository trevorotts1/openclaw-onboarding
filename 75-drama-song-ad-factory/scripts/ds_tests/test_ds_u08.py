#!/usr/bin/env python3
"""U08, rule R-VID-1: the quality data file holds Best and Lower cost.

Best is HappyWan at 480P (720P at most), Lower cost is MiniMax H3, and Ultra is
not offered (owner order 2026-12-29). The old card, quality-modes-legacy.json,
is kept for the orders that were approved on it: Best at 720P, and Ultra on
HappyWan Prime, shown only when the model list holds its price. The card comes from the data file
through the skill's own reader (quality_modes.mode_gate); changing the data
file changes the card with no code edit. No Kling id is in the data. The
5,000-character prompt floor and the 5,000 to 6,800 band are gone. Every
planted fault turns the same check red.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u08.py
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
import shutil
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
DATA = SKILL / "references" / "quality-modes.json"
OLD = SKILL / "references" / "quality-modes-legacy.json"          # the card of the orders before 2026-12-29
TIME_BUDGETS = SKILL / "references" / "time-budgets.json"
RUNBOOK = SKILL / "references" / "stage-runbook.md"
READER = SKILL / "scripts" / "core" / "quality_modes" / "mode_gate.py"
LIST67 = SKILLS / "67-kie-video" / "models.json"

DATA_REL = Path("75-drama-song-ad-factory/references/quality-modes.json")
READER_REL = Path("75-drama-song-ad-factory/scripts/core/quality_modes/mode_gate.py")
LIST_REL = Path("67-kie-video/models.json")

_LOADED = []


def _write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")


def _install(tmp_path, data=DATA):
    """A clean install: the quality data file, the one reader that reads it and
    Skill 67's model list, freshly copied into a new scratch folder."""
    skills = tmp_path / "skills"
    (skills / DATA_REL).parent.mkdir(parents=True)
    (skills / READER_REL).parent.mkdir(parents=True)
    (skills / LIST_REL).parent.mkdir(parents=True)
    shutil.copy(data, skills / DATA_REL)
    shutil.copy(READER, skills / READER_REL)
    shutil.copy(LIST67, skills / LIST_REL)
    return skills


def _reader(skills):
    """The reader imported fresh from this install, so every constant it read
    (the modes, the card rows) is read again after a change to the data file."""
    spec = importlib.util.spec_from_file_location(
        "ds_u08_reader_%d" % (len(_LOADED) + 1), skills / READER_REL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _LOADED.append(mod)
    return mod


def _data(skills):
    return json.loads((skills / DATA_REL).read_text(encoding="utf-8"))


def _models(skills):
    return json.loads((skills / LIST_REL).read_text(encoding="utf-8"))


def _prime(models_doc):
    return next(m for m in models_doc["models"]
                if m["canonical_model_id"] == "happywan/video-prime")


def _set_prime_price(models_doc, size, usd, credits,
                     link="https://kie.ai/happywan"):
    """Give the Prime row one priced size (or none), with or without its link."""
    row = _prime(models_doc)
    pricing = row["pricing"]
    pricing["usd_per_second"] = {k: None for k in pricing["usd_per_second"]}
    pricing["credits_per_second"] = {k: None for k in pricing["credits_per_second"]}
    pricing["source_url"] = link
    if size:
        pricing["usd_per_second"][size] = usd
        pricing["credits_per_second"][size] = credits
    return row


def ultra_on_card(doc, skills):
    """Ultra's card row, or None when the model list holds no Prime price.

    The rule is the data file's own (ultra.shown_when_priced): read `model_list`
    in the skills folder, find `video_model`, require its price link, and use
    the first size in `sizes_in_order` that has a whole price row."""
    ultra = doc.get("ultra") or {}
    rule = ultra.get("shown_when_priced") or {}
    rel = rule.get("model_list")
    path = (skills / rel) if rel else None
    if not path or not path.is_file():
        return None
    models_doc = json.loads(path.read_text(encoding="utf-8"))
    rows = {m["canonical_model_id"]: m for m in models_doc.get("models", [])}
    row = rows.get(rule.get("video_model"))
    if row is None:
        return None
    pricing = row.get("pricing") or {}
    if rule.get("requires_link") and not pricing.get("source_url"):
        return None
    usd = pricing.get("usd_per_second") or {}
    credits = pricing.get("credits_per_second") or {}
    for size in rule.get("sizes_in_order") or []:
        if isinstance(usd.get(size), (int, float)) and isinstance(credits.get(size), (int, float)):
            return dict(ultra, resolution=size, rate_usd=usd[size])
    return None


def card(gate, doc, skills):
    """The quality choices the client sees: the data file's modes, plus Ultra
    only when its price is in the model list."""
    rows = gate.mode_rows()
    ultra = ultra_on_card(doc, skills)
    return rows + ([ultra] if ultra else [])


# ── R-VID-1: the card ────────────────────────────────────────────────────────
def test_r_vid_1_card_shows_best_and_lower_cost(tmp_path):
    skills = _install(tmp_path)
    MG = _reader(skills)
    text = MG.mode_card_text()
    lines = text.splitlines()
    assert lines[2] == "1. Best - long, smooth scenes (RECOMMENDED)"
    assert lines[3] == "2. Lower cost - still looks good"
    assert len(lines) == 4, text
    assert "Ultra" not in text
    rows = MG.mode_rows()
    assert [r["id"] for r in rows] == ["best", "lower-cost"]
    assert [r["label"] for r in rows] == ["Best", "Lower cost"]
    assert [bool(r["recommended"]) for r in rows] == [True, False]
    assert (MG.recommended(), MG.DEFAULT_MODE) == ("best", "best")
    assert rows[0]["video_model"] == "happywan/video"
    assert rows[1]["video_model"] == "minimax-h3/reference-to-video"


def test_r_vid_1_todays_card_never_has_ultra_or_prime(tmp_path):
    skills = _install(tmp_path)
    MG = _reader(skills)
    doc, models_doc = _data(skills), _models(skills)
    _set_prime_price(models_doc, "4K", 0.40, 80)            # a full price brings it back on no card
    _write(skills / LIST_REL, models_doc)
    assert "ultra" not in doc and ultra_on_card(doc, skills) is None
    assert [r["label"] for r in card(MG, doc, skills)] == ["Best", "Lower cost"]
    assert "happywan/video-prime" not in model_ids(doc)
    assert doc["quality_card_version"] == 3 and "quality_card_version" not in json.loads(OLD.read_text())


def test_r_vid_1_ultra_only_when_its_price_is_in_the_model_list(tmp_path):
    skills = _install(tmp_path, OLD)
    MG = _reader(skills)
    doc, models_doc = _data(skills), _models(skills)

    # no Prime price in the list: two choices, and nothing fails
    _set_prime_price(models_doc, None, None, None)
    _write(skills / LIST_REL, models_doc)
    assert ultra_on_card(doc, skills) is None
    assert [r["label"] for r in card(MG, doc, skills)] == ["Best", "Lower cost"]

    # a real 4K Prime price, with the link it came from: Ultra shows at 4K
    _set_prime_price(models_doc, "4K", 0.40, 80)
    _write(skills / LIST_REL, models_doc)
    ultra = ultra_on_card(doc, skills)
    assert ultra is not None
    assert (ultra["label"], ultra["video_model"], ultra["resolution"]) == (
        "Ultra", "happywan/video-prime", "4K")
    assert [r["label"] for r in card(MG, doc, skills)] == ["Best", "Lower cost", "Ultra"]

    # no 4K price but a 1080P Prime price: Ultra runs at 1080P Prime
    _set_prime_price(models_doc, "1080P", 0.30, 60)
    _write(skills / LIST_REL, models_doc)
    ultra = ultra_on_card(doc, skills)
    assert ultra is not None and ultra["resolution"] == "1080P"

    # a price with no link it came from is not a price
    _set_prime_price(models_doc, "4K", 0.40, 80, link=None)
    _write(skills / LIST_REL, models_doc)
    assert ultra_on_card(doc, skills) is None


def test_r_vid_1_the_ultra_price_rule_comes_from_the_data_file(tmp_path):
    skills = _install(tmp_path, OLD)
    doc, models_doc = _data(skills), _models(skills)
    _set_prime_price(models_doc, "4K", 0.40, 80)
    _write(skills / "alt" / "models.json", models_doc)
    unpriced = _models(skills)
    _set_prime_price(unpriced, None, None, None)
    _write(skills / LIST_REL, unpriced)
    rule = doc["ultra"]["shown_when_priced"]
    # the list the data names has no price; the other one does
    assert ultra_on_card(doc, skills) is None
    rule["model_list"] = "alt/models.json"
    assert ultra_on_card(doc, skills)["resolution"] == "4K"
    # the sizes the data names decide which price counts
    rule["sizes_in_order"] = ["1080P"]
    assert ultra_on_card(doc, skills) is None
    rule["sizes_in_order"] = ["4K"]
    assert ultra_on_card(doc, skills)["resolution"] == "4K"


# ── R-VID-1: Best sends resolution 480P when nothing else is picked ──────────
@pytest.mark.parametrize("data, size, most", [(DATA, "480P", "720P"), (OLD, "720P", "1080P")])
def test_r_vid_1_best_sends_the_size_of_its_card_when_nothing_else_is_picked(tmp_path, data, size, most):
    skills = _install(tmp_path, data)
    MG = _reader(skills)
    doc = _data(skills)
    best = next(m for m in doc["modes"] if m["id"] == "best")
    # nothing picked -> the default / recommended mode is Best on HappyWan at the card's size
    row = MG.resolve_mode("default")
    assert (row["id"], row["video_model"], row["resolution"]) == (
        "best", "happywan/video", size)
    for picked in ("Best", "best", "Best (recommended)", "1. Best"):
        assert MG.resolve_mode(picked)["resolution"] == size
    # nothing above the most; the old card had 1080P one tap away behind Which tools?, never the default
    assert (best["max_resolution"], best["sizes"][-1]) == (most, most)
    assert best.get("one_tap_away") == ({"resolution": "1080P", "behind": "which_tools"} if data == OLD else None)
    assert best["quick_test"]["size"] == "480P"
    assert [m["id"] for m in doc["modes"] if m.get("default")] == ["best"]
    assert [m["id"] for m in doc["modes"] if m.get("recommended")] == ["best"]
    assert doc["recommended"] == "best"


def test_r_vid_1_changing_the_data_file_changes_the_card(tmp_path):
    skills = _install(tmp_path)
    before = _reader(skills)
    assert before.mode_card_text().splitlines()[2] == \
        "1. Best - long, smooth scenes (RECOMMENDED)"
    doc = _data(skills)
    best = next(m for m in doc["modes"] if m["id"] == "best")
    best["label"] = "Top pick"
    best["blurb"] = "the longest, smoothest scenes"
    best["resolution"] = "1080P"
    doc["recommended"] = "lower-cost"
    _write(skills / DATA_REL, doc)
    after = _reader(skills)
    lines = after.mode_card_text().splitlines()
    assert lines[2] == "1. Top pick - the longest, smoothest scenes"
    assert lines[3] == "2. Lower cost - still looks good (RECOMMENDED)"
    assert after.resolve_mode("Top pick")["resolution"] == "1080P"
    assert [r["id"] for r in after.mode_rows() if r["recommended"]] == ["lower-cost"]


# ── R-VID-1: ids, sizes and quick tests ──────────────────────────────────────
def test_r_vid_1_todays_sizes_stop_at_the_most_the_model_list_allows(tmp_path):
    skills = _install(tmp_path)
    doc = _data(skills)
    rows = {m["canonical_model_id"]: m for m in _models(skills)["models"]}
    for row in doc["modes"]:
        listed = rows[row["video_model"]]
        made, top = listed["resolutions"], listed.get("max_resolution")
        assert row["sizes"] == made[:made.index(top) + 1 if top else None], row["id"]
        assert row["quick_test"]["size"] == rows[row["quick_test"]["model"]]["resolutions"][0], row["id"]
        if row["id"] == "best":                              # every size of HappyWan has a listed price
            usd = listed["pricing"]["usd_per_second"]
            assert listed["pricing"]["source_url"] and all(usd[size] > 0 for size in row["sizes"])
            assert usd[row["resolution"]] == min(usd.values())         # and the usual one is the cheapest
    assert [(r["video_model"], r["resolution"], r["quick_test"]["size"]) for r in doc["modes"]] == [
        ("happywan/video", "480P", "480P"), ("minimax-h3/reference-to-video", "768P", "768P")]
    assert [r["quick_test"]["pieces"] for r in doc["modes"]] == [{"15": 1, "30": 1}, {"15": 1, "30": 2}]


def test_r_vid_1_sizes_come_from_the_model_list_and_quick_tests_use_the_lowest(tmp_path):
    skills = _install(tmp_path, OLD)
    doc = _data(skills)
    rows = {m["canonical_model_id"]: m for m in _models(skills)["models"]}
    modes = doc["modes"] + [doc["ultra"]]
    for row in modes:
        assert row["sizes"] == rows[row["video_model"]]["resolutions"], row["id"]
    for row in modes:
        qt = row["quick_test"]
        assert qt["size"] == rows[qt["model"]]["resolutions"][0], row["id"]
    best, low, ultra = doc["modes"][0], doc["modes"][1], doc["ultra"]
    assert (best["resolution"], low["resolution"], ultra["resolution"]) == ("720P", "768P", "4K")
    assert [r["video_model"] for r in (best, low, ultra)] == [
        "happywan/video", "minimax-h3/reference-to-video", "happywan/video-prime"]
    assert [r["quick_test"]["model"] for r in (best, low, ultra)] == [
        "happywan/video", "minimax-h3/reference-to-video", "happywan/video"]
    assert [r["quick_test"]["size"] for r in (best, low, ultra)] == ["480P", "768P", "480P"]
    assert [r["quick_test"]["pieces"] for r in (best, low, ultra)] == [
        {"15": 1, "30": 1}, {"15": 1, "30": 2}, {"15": 1, "30": 1}]
    assert ultra["takes_per_piece"] == 2
    assert "preview of the story, not of the 4K sharpness" in ultra["quick_test"]["note"]


# ── R-VID-1: no Kling id can be sent ─────────────────────────────────────────
def model_ids(doc):
    """Every video model id the quality data can hand the engine."""
    ids = set()
    for row in doc["modes"] + ([doc["ultra"]] if "ultra" in doc else []):
        if row.get("video_model"):
            ids.add(row["video_model"])
        qt = row.get("quick_test") or {}
        if qt.get("model"):
            ids.add(qt["model"])
    return ids


def kling_ids(doc):
    """Any Kling model id in the quality data, or the word Kling anywhere in it."""
    named = sorted(i for i in model_ids(doc) if i.lower().startswith("kling"))
    if "kling" in json.dumps(doc, sort_keys=True).lower():
        named.append("<kling named in the quality data>")
    return named


@pytest.mark.parametrize("data", [DATA, OLD])
def test_r_vid_1_no_kling_id_can_be_sent(tmp_path, data):
    skills = _install(tmp_path, data)
    MG = _reader(skills)
    doc = _data(skills)
    assert kling_ids(doc) == []
    listed = {m["canonical_model_id"] for m in _models(skills)["models"]}
    assert model_ids(doc) <= listed
    for mode_id in MG.mode_ids():
        model_id = MG.resolve_mode(mode_id).get("video_model") or ""
        assert not model_id.lower().startswith("kling"), model_id
    # planted: a Kling mode id, and a Kling quick-test id, each turn the check red
    planted = copy.deepcopy(doc)
    planted["modes"][0]["video_model"] = "kling-3.0/video"
    assert "kling-3.0/video" in kling_ids(planted)
    planted = copy.deepcopy(doc)
    planted.get("ultra", planted["modes"][1])["quick_test"]["model"] = "kling/v2-5-turbo-image-to-video-pro"
    assert "kling/v2-5-turbo-image-to-video-pro" in kling_ids(planted)


# ── the work: the 5,000-character floor and the 5,000 to 6,800 band are gone ─
def floor_and_band_problems(budgets, runbook):
    bad = []
    if "prompt_floor_chars" in budgets:
        bad.append("prompt_floor_chars in time-budgets.json")
    for token in ("5,000", "6,800"):
        if token in runbook:
            bad.append("%s in stage-runbook.md" % token)
    return bad


def test_the_5000_character_floor_and_the_band_are_removed():
    budgets = json.loads(TIME_BUDGETS.read_text(encoding="utf-8"))
    runbook = RUNBOOK.read_text(encoding="utf-8")
    assert floor_and_band_problems(budgets, runbook) == []
    # planted: putting the old floor or band back turns the same check red
    assert floor_and_band_problems(dict(budgets, prompt_floor_chars=5000), runbook)
    assert floor_and_band_problems(
        budgets, runbook.replace("attaches the matching",
                                 "measures the band (5,000-6,800) and attaches the matching"))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
