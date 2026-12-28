#!/usr/bin/env python3
"""K-shared-utils: model_selector and social_prompt_compiler read their KIE model id from Skill 74.

Hermetic: a fake kie_live_adapter.py in a temp dir answers `latest-family` (no key, no network).
The pin stays the fallback when Skill 74 is absent.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SHARED = Path(__file__).resolve().parent
sys.path.insert(0, str(SHARED))

def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SHARED / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

ms = _load("model_selector", "model_selector.py")
spc = _load("social_prompt_compiler", "social_prompt_compiler.py")

FAKE_74 = r'''
import json, sys
a = sys.argv[1:]
if a and a[0] == "latest-family":
    out = {"state": "success", "data": {
        "family": "gpt-image", "version": [2, 7], "variant": "sunburst",
        "routes": {"Text to Image": "gpt-image-2-7/sunburst-text-to-image",
                   "Image to Image": "gpt-image-2-7/sunburst-image-to-image"},
        "default": "gpt-image-2-7/sunburst-text-to-image", "source": "registry"}}
else:
    out = {"state": "fail", "error": {"code": "unexpected", "msg": "unexpected call"}}
sys.stdout.write(json.dumps(out))
'''

class Skill74Source(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        script = os.path.join(self.tmp.name, "kie_live_adapter.py")
        with open(script, "w") as fh:
            fh.write(FAKE_74)
        self._saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = script
        ms._KIE_IMAGE_CACHE.clear()
        spc._DEFAULT_MODEL_CACHE.clear()

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self._saved
        ms._KIE_IMAGE_CACHE.clear()
        spc._DEFAULT_MODEL_CACHE.clear()

    def test_model_selector_image_pipeline_follows_skill74(self):
        info = ms.infer_class("ai-image-generator-specialist", "graphics")
        self.assertEqual(info["capability_class"], ms.CLASS_GENERATION)
        self.assertEqual(info["generation_pipeline"],
                         "kie-ai/gpt-image-2-7/sunburst-image-to-image")

    def test_social_prompt_compiler_default_model_follows_skill74(self):
        self.assertEqual(spc._default_model(), "gpt-image-2-7/sunburst-text-to-image")
        v = spc.validate_final("x" * 19000)
        self.assertEqual(v["model"], "gpt-image-2-7/sunburst-text-to-image")

    def test_pin_remains_when_skill74_is_absent(self):
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        ms._KIE_IMAGE_CACHE.clear()
        spc._DEFAULT_MODEL_CACHE.clear()
        self.assertEqual(ms.infer_class("ai-image-generator-specialist", "graphics")["generation_pipeline"],
                         "kie-ai/gpt-image-2-6/sunburst-image-to-image")
        self.assertEqual(spc._default_model(), "gpt-image-2-6/sunburst-text-to-image")

    def test_non_kie_pipelines_unchanged(self):
        self.assertEqual(ms.infer_class("music-and-audio-producer", "audio")["generation_pipeline"],
                         "fish-audio/text-to-audio")
        self.assertEqual(ms.infer_class("ai-video-generator-specialist", "video")["generation_pipeline"],
                         "video-pipeline/ai-video-generator")

if __name__ == "__main__":
    unittest.main(verbosity=2)
