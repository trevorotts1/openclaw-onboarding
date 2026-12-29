#!/usr/bin/env python3
"""Skill 71's default KIE model ids come from Skill 74's one model list, not a local copy.

Offline: a fake Skill 74 list (the fake Kie answer) stands in for the live catalog; no network,
no key. The real Skill 74 list must still give today's default, and missing model evidence must stop cleanly.
"""
import importlib.util
import json
import os
import tempfile
import subprocess
import sys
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
        self.assertEqual(load("vp_fake", "validate_prompt.py").inspect("sample")["telemetry"]["model"],
                         "gpt-image-9/sunburst-text-to-image")

    def test_missing_list_and_unknown_capability_stop_without_traceback(self):
        for path, cap, message in ((self.fake.with_name("missing.json"), "Text to Image", "Cannot read Skill 74"),
                                   (self.fake, "Unsupported", "no listed Sunburst model")):
            proc = subprocess.run([sys.executable, str(SCRIPTS / "kie_model_source.py"), cap],
                                  env=dict(os.environ, KIE_LIVE_REGISTRY=str(path)),
                                  capture_output=True, text=True, check=False)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            self.assertIn(message, proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_editing_capability_uses_the_list(self):
        os.environ.pop("KIE_LIVE_REGISTRY", None)
        self.assertEqual(load("kms_edit", "kie_model_source.py").default_model("Image Editing"), TODAY_I2I)

    def test_the_real_skill74_list_gives_todays_default(self):
        os.environ.pop("KIE_LIVE_REGISTRY", None)
        src = load("kms_real", "kie_model_source.py")
        self.assertEqual(src.default_model("Text to Image"), TODAY_T2I)
        self.assertEqual(src.default_model("Image to Image"), TODAY_I2I)
        self.assertEqual(load("bpr_real", "build_production_request.py")
                         .kie_model_source.default_model("Image to Image"), TODAY_I2I)

    def _run_fixture(self, name):
        vie = load(name, "verify_installed_e2e.py")
        run = Path(self.tmp.name) / name
        vie.build_fixture(run)
        (run / "copy" / "internal-manuscript.md").write_text(
            (ROOT / "tests" / "fixtures" / "copy_examples" / "standard-path-b.md").read_text(encoding="utf-8"),
            encoding="utf-8")
        return vie, run

    def test_build_production_request_main_resolves_the_default_model_from_the_list(self):
        _, run = self._run_fixture("bpr_main")
        os.environ["KIE_LIVE_REGISTRY"] = str(self.fake)
        out = run / "production-request.json"
        rc = load("bpr_list", "build_production_request.py").main([
            "--copy-version", "standard", "--manuscript", str(run / "copy" / "internal-manuscript.md"),
            "--stage", "visual-mockup", "--out", str(out)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["model"],
                         "gpt-image-9/sunburst-image-to-image")

    def test_build_production_request_main_refuses_without_a_list(self):
        _, run = self._run_fixture("bpr_nolist")
        os.environ["KIE_LIVE_REGISTRY"] = str(self.fake.with_name("missing.json"))
        out = run / "production-request.json"
        rc = load("bpr_nolist", "build_production_request.py").main([
            "--copy-version", "standard", "--manuscript", str(run / "copy" / "internal-manuscript.md"),
            "--stage", "visual-mockup", "--out", str(out)])
        self.assertEqual(rc, 1)
        self.assertFalse(out.exists())

    def test_verify_installed_e2e_build_resolves_the_model_from_the_list(self):
        vie, run = self._run_fixture("e2e_list")
        os.environ["KIE_LIVE_REGISTRY"] = str(self.fake)
        chk = vie.Check()
        vie.check_build(ROOT, run, chk, Path(self.tmp.name) / "home")
        self.assertTrue(chk.ok, chk.report())
        self.assertEqual(json.loads((run / "production-request.json").read_text(encoding="utf-8"))["model"],
                         "gpt-image-9/sunburst-image-to-image")

    def test_verify_installed_e2e_build_stops_without_a_list(self):
        vie, run = self._run_fixture("e2e_nolist")
        os.environ["KIE_LIVE_REGISTRY"] = str(self.fake.with_name("missing.json"))
        chk = vie.Check()
        self.assertIsNone(vie.check_build(ROOT, run, chk, Path(self.tmp.name) / "home"))
        self.assertEqual(chk.rows, [(False, "build: resolve the Skill 74 image model",
                                     "Cannot read Skill 74's model list. Install or update Skill 74.")])
        self.assertFalse((run / "production-request.json").exists())

if __name__ == "__main__":
    unittest.main()
