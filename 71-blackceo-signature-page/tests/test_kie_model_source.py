#!/usr/bin/env python3
"""Skill 71's default KIE model ids come from Skill 74's one model list, not a local copy.

Offline: a fake Skill 74 list (the fake Kie answer) stands in for the live catalog; no network,
no key. The real Skill 74 list must still give today's default, and a missing list must fall
back to the same pinned default.
"""
import argparse
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
TODAY_T2I = "gpt-image-2-6/sunburst-text-to-image"
TODAY_I2I = "gpt-image-2-6/sunburst-image-to-image"

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def row(model_id, capability, version, variant="sunburst"):
    return {"id": model_id, "family": "gpt-image", "variant": variant, "version": version,
            "taskType": [capability], "availability": "listed", "schema": {"readable": True}}

FAKE_LIST = {"models": [
    row(TODAY_T2I, "Text to Image", [2, 6]),
    row(TODAY_I2I, "Image to Image", [2, 6]),
    row("gpt-image-9/sunburst-text-to-image", "Text to Image", [9]),
    row("gpt-image-9/sunburst-image-to-image", "Image to Image", [9]),
    row("gpt-image-9/flare-text-to-image", "Text to Image", [9], variant="flare"),
]}

class KieModelSource(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = Path(self.tmp.name) / "kie-model-registry.json"
        self.fake.write_text(json.dumps(FAKE_LIST), encoding="utf-8")
        self.saved = os.environ.get("KIE_LIVE_REGISTRY")
        self.addCleanup(self._restore)

    def _restore(self):
        if self.saved is None:
            os.environ.pop("KIE_LIVE_REGISTRY", None)
        else:
            os.environ["KIE_LIVE_REGISTRY"] = self.saved

    def test_default_comes_from_the_skill74_list_not_a_local_literal(self):
        os.environ["KIE_LIVE_REGISTRY"] = str(self.fake)
        src = load("kms_fake", "kie_model_source.py")
        self.assertEqual(src.default_model("Text to Image"), "gpt-image-9/sunburst-text-to-image")
        self.assertEqual(src.default_model("Image to Image"), "gpt-image-9/sunburst-image-to-image")
        self.assertEqual(load("vp_fake", "validate_prompt.py").IMAGE_MODEL_DEFAULT,
                         "gpt-image-9/sunburst-text-to-image")
        self.assertEqual(load("e2e_fake", "verify_installed_e2e.py").MODEL,
                         "gpt-image-9/sunburst-image-to-image")

    def test_build_production_request_model_default_comes_from_the_list(self):
        os.environ["KIE_LIVE_REGISTRY"] = str(self.fake)
        builder = load("bpr_fake", "build_production_request.py")
        got = {}
        orig = argparse.ArgumentParser.parse_args

        def grab(parser, args=None, namespace=None):
            got["model"] = next(a.default for a in parser._actions if a.dest == "model")
            raise SystemExit(0)
        argparse.ArgumentParser.parse_args = grab
        try:
            with self.assertRaises(SystemExit):
                builder.main(["--copy-version", "standard", "--manuscript", "m", "--stage",
                              "visual-mockup", "--out", "o"])
        finally:
            argparse.ArgumentParser.parse_args = orig
        self.assertEqual(got.get("model"), "gpt-image-9/sunburst-image-to-image")

    def test_missing_list_falls_back_to_the_pinned_default(self):
        os.environ["KIE_LIVE_REGISTRY"] = str(Path(self.tmp.name) / "absent.json")
        src = load("kms_absent", "kie_model_source.py")
        self.assertEqual(src.default_model("Text to Image"), TODAY_T2I)
        self.assertEqual(src.default_model("Image to Image"), TODAY_I2I)
        self.assertEqual(load("vp_absent", "validate_prompt.py").IMAGE_MODEL_DEFAULT, TODAY_T2I)

    def test_the_real_skill74_list_gives_todays_default(self):
        os.environ.pop("KIE_LIVE_REGISTRY", None)
        src = load("kms_real", "kie_model_source.py")
        self.assertEqual(src.default_model("Text to Image"), TODAY_T2I)
        self.assertEqual(src.default_model("Image to Image"), TODAY_I2I)
        self.assertEqual(load("vp_real", "validate_prompt.py").IMAGE_MODEL_DEFAULT, TODAY_T2I)
        self.assertEqual(load("bpr_real", "build_production_request.py")
                         .kie_model_source.default_model("Image to Image"), TODAY_I2I)

if __name__ == "__main__":
    unittest.main()
