"""Skill 25 reads its I2V model facts and prices from Skill 74's one model list, not a local copy.

Offline: a fake Skill 74 registry snapshot (KIE_LIVE_REGISTRY) answers; no network, no key.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("skill25_ai_providers_skill74", SKILL_ROOT / "scripts" / "ai_providers.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_i2v_models_and_prices_come_from_skill74_registry(monkeypatch, tmp_path):
    fake = tmp_path / "kie-model-registry.json"
    fake.write_text(json.dumps({"models": [
        {"id": "wan/3-0-video",
         "input_fields": {"first_frame_url": {"type": "string"},
                          "duration": {"type": "integer", "minimum": 3, "maximum": 9},
                          "resolution": {"type": "string", "enum": ["480P", "720P"]}},
         "required_inputs": [],
         "price_units": {"unit": "per-second", "credits_min": 1.0, "credits_max": 2.0,
                         "credits_estimate": 2.0, "raw": "fake Kie answer: 1 credit/s"}},
        {"id": "not/in-skill25-list",
         "input_fields": {"image_url": {"type": "string"}},
         "price_units": {"unit": "per-job", "credits_min": 9.0, "credits_max": 9.0, "raw": "fake"}},
    ]}), encoding="utf-8")
    monkeypatch.setenv("KIE_LIVE_REGISTRY", str(fake))
    module = _load()

    assert module.KIE_I2V_IMAGE_FIELD == {"wan/3-0-video": ("first_frame_url", "str")}
    spec = module.KIE_INPUT_SPECS["wan/3-0-video"]
    assert spec["fields"]["resolution"] == {"kind": "enum", "values": ["480P", "720P"]}  # from the fake registry
    assert spec["fields"]["duration"] == {"kind": "int", "min": 2, "max": 30, "also": (-1,)}  # Skill 25 pin kept
    assert module.kie_model_price("wan/3-0-video") == {
        "unit": "per-second", "credits_min": 1.0, "credits_max": 2.0,
        "credits_estimate": 2.0, "raw": "fake Kie answer: 1 credit/s"}
    # price comes from Skill 74's one list for any model it lists; unknown = None (no local price table)
    assert module.kie_model_price("not/in-skill25-list")["credits_max"] == 9.0
    assert module.kie_model_price("unknown/model") is None
