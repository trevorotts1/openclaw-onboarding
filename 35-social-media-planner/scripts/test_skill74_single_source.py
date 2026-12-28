#!/usr/bin/env python3
"""Offline test: Skill 35 reads its GPT Image default from Skill 74 (fake adapter answer)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter_bridge  # noqa: E402
import kie_media_plan as kmp  # noqa: E402
import pregen_prompt_gate as gate  # noqa: E402

SUN_T2I = "gpt-image-2-6/sunburst-text-to-image"
SUN_I2I = "gpt-image-2-6/sunburst-image-to-image"
NEW_T2I = "gpt-image-3-aurora-text-to-image"
NEW_I2I = "gpt-image-3-aurora-image-to-image"
FAKE_ANSWER = {"state": "success", "data": {"family": "gpt-image", "source": "live", "changed": True,
                                            "routes": {"Text to Image": NEW_T2I, "Image to Image": NEW_I2I}}}


def _fake_adapter(d):
    script = Path(d) / "kie_live_adapter.py"
    (Path(d) / "answer.json").write_text(json.dumps(FAKE_ANSWER))
    script.write_text("import os, sys\nsys.stdout.write(open(os.path.join(os.path.dirname(__file__), 'answer.json')).read())\n")
    return str(script)


class Skill74DefaultTests(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        kmp._DEFAULT_MEMO.clear()
        gate._DEFAULT_MEMO.clear()

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self._saved
        kmp._DEFAULT_MEMO.clear()
        gate._DEFAULT_MEMO.clear()

    def test_default_follows_skill74_answer(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = _fake_adapter(d)
            self.assertEqual(kmp.default_image_models(), (NEW_T2I, NEW_I2I))
            plan = kmp.build_plan(None, None, d, d)
            self.assertEqual(plan["image"]["text_to_image"], NEW_T2I)
            self.assertEqual(plan["image"]["image_to_image"], NEW_I2I)
            self.assertEqual(plan["violations"], [])
            self.assertEqual(gate.default_image_models(), (NEW_T2I, NEW_I2I))
            args = gate.build_parser().parse_args(["check", "--prompt-file", "x"])
            self.assertEqual(args.model, NEW_T2I)
            self.assertIn(adapter_bridge.find_adapter(), (os.environ["KIE_LIVE_ADAPTER_PATH"],))

    def test_adapter_absent_falls_back_to_defined_pin(self):
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        self.assertEqual(kmp.default_image_models(), (SUN_T2I, SUN_I2I))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(kmp.build_plan(None, None, d, d)["image"]["text_to_image"], SUN_T2I)
        self.assertEqual(gate.default_image_models(), (SUN_T2I, SUN_I2I))
        args = gate.build_parser().parse_args(["check", "--prompt-file", "x"])
        self.assertEqual(args.model, SUN_T2I)


if __name__ == "__main__":
    unittest.main(verbosity=2)
