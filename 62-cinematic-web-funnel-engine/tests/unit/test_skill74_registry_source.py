#!/usr/bin/env python3
"""Skill 62 reads models and prices from Skill 74's one model list (offline, fake Kie answer)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_SKILL_DIR = _TESTS_DIR.parent.parent
if str(_SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(_SKILL_DIR))

from providers import adapter_bridge, base  # noqa: E402


class Skill74RegistrySourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "74-kie-live-adapter"
        (root / "scripts").mkdir(parents=True)
        (root / "references").mkdir(parents=True)
        self.script = root / "scripts" / "kie_live_adapter.py"
        self.script.write_text(
            "import json, sys\n"
            "print(json.dumps({'state': 'success', 'data': {'pricing_desc': 'Lite mode: 720P — 84 credits (≈ $0.42) per video'}}))\n",
            encoding="utf-8",
        )
        self.registry = root / "references" / "kie-model-registry.json"
        self.registry.write_text(
            json.dumps({
                "models": [
                    {
                        "id": "veo-3-1",
                        "title": "Veo 3.1",
                        "availability": "listed",
                        "pricing": {
                            "raw": "Lite mode (text-to-video): 720P — 84 credits (≈ $0.42) per video; "
                                   "1080P — 35 credits (≈ $0.175) per video; 4K — 150 credits (≈ $0.75) per video.",
                            "unit": "per-job", "credits_min": 35.0, "credits_max": 150.0, "credits_estimate": 150.0,
                        },
                    },
                    {
                        "id": "gpt-image-2-text-to-image",
                        "title": "GPT Image 2",
                        "availability": "retired",
                        "pricing": {"raw": "GPT Image 2 — 6 credits ($0.03) for 1 K, 10 credits ($0.05) for 2 K.",
                                    "unit": "per-job", "credits_min": 6.0, "credits_max": 10.0, "credits_estimate": 10.0},
                    },
                ]
            }),
            encoding="utf-8",
        )
        self.saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = str(self.script)

    def tearDown(self) -> None:
        if self.saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self.saved
        self.tmp.cleanup()

    def test_price_and_model_state_come_from_skill74_list(self) -> None:
        reg = base.ModelRegistry()
        veo = reg.get_model("kie-veo3-lite")
        self.assertEqual(veo["skill74"]["availability"], "listed")
        self.assertEqual(reg.price_for("kie-veo3-lite", resolution="720p", strict=True)["resolved_amount"], 0.42)
        self.assertEqual(reg.price_for("kie-veo3-lite", resolution="1080p", strict=True)["resolved_amount"], 0.175)
        # Skill 74 marks the legacy GPT Image 2 row retired -> refused with no substitute.
        with self.assertRaises(base.DeprecatedModelError):
            reg.slug_for("kie-gpt-image-2-text-to-image")

    def test_skill74_price_command_answers_offline(self) -> None:
        got = adapter_bridge.price("veo-3-1")
        self.assertEqual(got["state"], "success")
        self.assertIn("$0.42", got["data"]["pricing_desc"])

    def test_absent_skill74_keeps_local_pins(self) -> None:
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        reg = base.ModelRegistry()
        self.assertNotIn("skill74", reg.get_model("kie-veo3-lite"))
        self.assertEqual(reg.price_for("kie-veo3-lite", resolution="720p", strict=True)["resolved_amount"], 0.15)


if __name__ == "__main__":
    unittest.main()
