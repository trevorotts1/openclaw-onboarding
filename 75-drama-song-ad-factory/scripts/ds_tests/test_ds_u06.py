#!/usr/bin/env python3
"""U06, R-REG-1 (sound rows): Suno V6_1, word timings, the voice split, the voices.

Each check runs on a clean install: a new scratch folder holding only a fresh
copy of the audio model list and of the skill's own prompt-limit reader. The
facts below are what the public vendor pages said on 2026-12-23. Every fact is
also planted wrong or missing, to prove the check can fail.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u06.py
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

import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "core"
SONG = "suno-generate"
TIMINGS = "ai-music-api/timeStamped-lyrics"
SPLIT = "ai-music-api/separate-vocals"
DIALOGUE = "elevenlabs/text-to-dialogue-v3"
CREATE_TASK = "/api/v1/jobs/createTask"
DOCS = "https://docs.kie.ai/"
PRICES = "https://kie.ai/music-api"

#: The 20 voice ids in the vendor page's order, as one digest: a single wrong
#: letter in an id sends a voice the vendor does not have.
VOICES_SHA256 = "17bd0516362cb94e97d0ecc5969a0b1a1c654858a04164839c040a39c11d180f"


def _reader(path):
    """prompt_limits.py loaded from ``path``, not from the repository."""
    spec = importlib.util.spec_from_file_location("prompt_limits_ds_u06", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def install(tmp_path):
    """(the reader, the path of the audio list it finds) in a clean install."""
    source = _reader(CORE / "prompt_limits.py").find_catalogs()[0]
    assert source is not None, "the audio model list is not next to this skill"
    core = tmp_path / "skills" / "75-drama-song-ad-factory" / "scripts" / "core"
    audio = tmp_path / "skills" / "68-kie-audio"
    core.mkdir(parents=True)
    audio.mkdir()
    shutil.copy(CORE / "prompt_limits.py", core)
    shutil.copy(source, audio / "models.json")
    reader = _reader(core / "prompt_limits.py")
    assert reader.find_catalogs()[0] == (audio / "models.json").resolve()
    return reader, audio / "models.json"


def problems(install):
    """Every way the sound rows differ from the vendor pages ([] = none)."""
    reader, path = install
    rows = {e["canonical_model_id"]: e
            for e in json.loads(path.read_text(encoding="utf-8"))["entries"]}
    bad = []

    def want(what, got, expected):
        if got != expected:
            bad.append("%s is %r, want %r" % (what, got, expected))

    # The skill's own prompt-limit check measures a V6_1 request with the list.
    request = {"model": "ai-music-api/generate", "input": {
        "model": "V6_1", "lyrics": "l", "style": "s", "title": "t"}}
    caps = {m["field"]: m["cap"] for m in reader.check_request(SONG, request)["measured"]}
    want("V6_1 limits", caps, {"lyrics": 5000, "style": 1000, "title": 80})
    want("V6_1 length", reader.suno_caps("V6_1")["duration"],
         {"min_seconds": 10, "max_seconds": 360})

    song = rows.get(SONG, {})
    want("V6_1 listed", "V6_1" in song.get("model_enum", []), True)
    want("takes_per_request", song.get("takes_per_request"), 2)
    price = song.get("pricing", {})
    want("song price", (price.get("credits"), price.get("usd")), (12, 0.06))
    want("max mode price", price.get("max_mode"), {"credits": 24, "usd": 0.12})

    timings = rows.get(TIMINGS, {}).get("pricing", {})
    want("timings price", (timings.get("credits"), timings.get("usd")), (0.5, 0.0025))
    split = rows.get(SPLIT, {})
    want("split prices", split.get("pricing", {}).get("by_type"), {
        "separate_vocal": {"credits": 10, "usd": 0.05},
        "split_stem_advanced": {"credits": 20, "usd": 0.10},
        "split_stem": {"credits": 50, "usd": 0.25}})
    want("split types", sorted(split.get("caps", {}).get("type_enum", [])),
         ["separate_vocal", "split_stem", "split_stem_advanced"])

    for model in (TIMINGS, SPLIT):
        route = rows.get(model, {}).get("route_models", {})
        want(model + " call", (route.get("current"), route.get("current_endpoint")),
             (model, CREATE_TASK))
    for model in (SONG, TIMINGS, SPLIT):
        row = rows.get(model, {})
        want(model + " page link", str(row.get("source_url")).startswith(DOCS), True)
        want(model + " price link", row.get("pricing", {}).get("source_url"), PRICES)

    voice = rows.get(DIALOGUE, {}).get("caps", {})
    ids = voice.get("voice_enum", [])
    want("voices", len(set(ids)), 20)
    want("voice ids digest", hashlib.sha256("\n".join(ids).encode()).hexdigest(), VOICES_SHA256)
    want("voice names", list(voice.get("voice_labels", {})), ids)
    want("default voice is a listed voice or none", voice.get("default_voice") in [None] + ids, True)
    return bad


def test_the_sound_rows_match_the_vendor_pages(install):
    assert problems(install) == []


@pytest.mark.parametrize("field, cap", [("lyrics", 5000), ("style", 1000), ("title", 80)])
def test_a_v6_1_request_over_a_limit_is_refused(install, field, cap):
    reader, _ = install
    reader.check_request(SONG, {"input": {"model": "V6_1", field: "x" * cap}})
    with pytest.raises(reader.PromptLimitError) as refused:
        reader.check_request(SONG, {"input": {"model": "V6_1", field: "x" * (cap + 1)}})
    assert (refused.value.code, refused.value.field, refused.value.cap) == (
        "PROMPT_OVER_CAP", field, cap)


GONE = object()


@pytest.mark.parametrize("model, keys, value, named", [
    (SONG, ["model_enum"], ["V6"], "V6_1 listed"),
    (SONG, ["caps", "custom_style_max_chars", "V6_1"], GONE, "V6_1 limits"),
    (SONG, ["caps", "custom_style_max_chars", "V6_1"], 200, "V6_1 limits"),
    (SONG, ["caps", "duration", "max_seconds"], 240, "V6_1 length"),
    (SONG, ["takes_per_request"], GONE, "takes_per_request"),
    (SONG, ["pricing", "usd"], 0.6, "song price"),
    (SONG, ["pricing", "max_mode"], GONE, "max mode price"),
    (SONG, ["pricing", "source_url"], GONE, "price link"),
    (TIMINGS, ["pricing", "usd"], 0.025, "timings price"),
    (TIMINGS, ["source_url"], GONE, "page link"),
    (TIMINGS, ["canonical_model_id"], "ai-music-api/timestamped-lyrics", "timings price"),
    (TIMINGS, ["route_models", "current"], "ai-music-api/generate", "call"),
    (SPLIT, ["pricing", "by_type", "separate_vocal", "usd"], 0.5, "split prices"),
    (SPLIT, ["caps", "type_enum"], ["split_stem"], "split types"),
    (SPLIT, ["route_models", "current_endpoint"], "/api/v1/vocal-removal/generate", "call"),
    (DIALOGUE, ["caps", "voice_enum", 0], "pNInz6obpgDQGcFmaJgb", "voice ids digest"),
    (DIALOGUE, ["caps", "voice_enum", 19], GONE, "voices"),
    (DIALOGUE, ["caps", "voice_labels", "bIHbv24MWmeRgasZH58o"], GONE, "voice names"),
    (DIALOGUE, ["caps", "default_voice"], "EkK5I93UQWFDigLMpZcX", "default voice"),
])
def test_a_planted_fault_is_found(install, model, keys, value, named):
    _, path = install
    doc = json.loads(path.read_text(encoding="utf-8"))
    spot = next(e for e in doc["entries"] if e["canonical_model_id"] == model)
    for key in keys[:-1]:
        spot = spot[key]
    if value is GONE:
        del spot[keys[-1]]
    else:
        spot[keys[-1]] = value
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert any(named in line for line in problems(install))
