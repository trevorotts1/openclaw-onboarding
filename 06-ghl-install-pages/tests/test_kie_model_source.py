#!/usr/bin/env python3
"""Skill 6's default KIE image model comes from Skill 74's one model list, not a local copy.

Offline: a fake Skill 74 list (the fake Kie answer, KIE_LIVE_REGISTRY -> temp
kie-model-registry.json) drives the default, no network, no key. The real Skill 74
list must be read again at each use; unreadable evidence must stop the gate.
"""
import json
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
TODAY_T2I = "gpt-image-2-6/sunburst-text-to-image"


def row(model_id, capability, version, variant="sunburst"):
    return {"id": model_id, "family": "gpt-image", "variant": variant, "version": version,
            "taskType": [capability], "availability": "listed", "schema": {"readable": True}}


def test_prompt_gate_rereads_list_and_refuses_missing_list(tmp_path, monkeypatch):
    import sys
    from unittest.mock import Mock

    import pytest

    monkeypatch.syspath_prepend(str(TOOLS))
    import ghl_media

    registry = tmp_path / "registry.json"
    monkeypatch.setenv("KIE_LIVE_REGISTRY", str(registry))
    seen = Mock(return_value={"ok": True})
    monkeypatch.setattr(ghl_media.KPE, "check", seen)
    spec = [{"id": "test", "prompt": "Synthetic frame"}]
    for model, version in ((TODAY_T2I, [2, 6]), ("gpt-image-9/sunburst-text-to-image", [9])):
        registry.write_text(json.dumps({"models": [row(model, "Text to Image", version)]}), encoding="utf-8")
        ghl_media.build_prompts_json(spec, enforce_floor=True)
        assert seen.call_args.args[0] == model
    registry.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="Cannot read Skill 74"):
        ghl_media.build_prompts_json(spec, enforce_floor=True)
    assert seen.call_count == 4
