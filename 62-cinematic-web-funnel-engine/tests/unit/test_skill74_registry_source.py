#!/usr/bin/env python3
"""Skill 62 reads models and prices from Skill 74's one model list (offline, fake Kie answer).

Skill 74 (74-kie-live-adapter/references/kie-model-registry.json) is the PRIMARY source:
a change in that list reaches Skill 62's ModelRegistry (price, availability, model presence).
Without Skill 74 the shipped providers/model-registry.json pins are the fallback.
"""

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

    def test_skill74_list_change_reaches_skill62_price(self) -> None:
        reg = base.ModelRegistry()
        self.assertEqual(reg.source, "skill74")
        self.assertEqual(reg.price_for("kie-veo3-lite", resolution="720p", strict=True)["resolved_amount"], 0.42)
        self.assertEqual(reg.price_for("kie-veo3-lite", resolution="1080p", strict=True)["resolved_amount"], 0.175)
        self.assertEqual(reg.estimate("kie-veo3-lite", 1, resolution="720p").estimated_total, 0.42)

    def test_skill74_retired_or_missing_model_is_refused(self) -> None:
        reg = base.ModelRegistry()
        with self.assertRaises(base.DeprecatedModelError):
            reg.slug_for("kie-gpt-image-2-text-to-image")  # Skill 74 marks it retired
        with self.assertRaises(base.DeprecatedModelError):
            reg.slug_for("kie-gpt-image-2-6/sunburst-text-to-image")  # Skill 74 no longer lists it

    def test_present_adapter_without_a_readable_list_cannot_verify_a_pin(self):
        for bad in ("{broken", '{"models": []}'):
            with self.subTest(contents=bad):
                self.registry.write_text(bad, encoding="utf-8")
                with self.assertRaisesRegex(base.UnpricedModelError, "Skill 74 model list unavailable"):
                    base.ModelRegistry().price_for("kie-veo3-lite", resolution="720p")

    def test_unlisted_availability_is_deprecated(self):
        data = json.loads(self.registry.read_text(encoding="utf-8"))
        data["models"][0]["availability"] = "hidden"
        self.registry.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(base.DeprecatedModelError):
            base.ModelRegistry().slug_for("kie-veo3-lite")

    def test_skill74_price_command_answers_offline(self) -> None:
        got = adapter_bridge.price("veo-3-1")
        self.assertEqual(got["state"], "success")
        self.assertIn("$0.42", got["data"]["pricing_desc"])

    def test_absent_skill74_keeps_local_pins(self) -> None:
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        reg = base.ModelRegistry()
        self.assertEqual(reg.source, "local-pins")
        self.assertEqual(reg.price_for("kie-veo3-lite", resolution="720p", strict=True)["resolved_amount"], 0.15)
        self.assertEqual(reg.slug_for("kie-gpt-image-2-image-to-image"), "gpt-image-2-image-to-image")


if __name__ == "__main__":
    unittest.main()
