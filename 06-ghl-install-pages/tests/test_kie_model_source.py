#!/usr/bin/env python3
"""Skill 6's default KIE image model comes from Skill 74's one model list, not a local copy.

Offline: a fake Skill 74 list (the fake Kie answer, KIE_LIVE_REGISTRY -> temp
kie-model-registry.json) drives the default, no network, no key. The real Skill 74
list must still give today's default, and a missing list must fall back to the pin.
Each case imports in a fresh subprocess so no module state leaks into other suites.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
TODAY_T2I = "gpt-image-2-6/sunburst-text-to-image"


def row(model_id, capability, version, variant="sunburst"):
    return {"id": model_id, "family": "gpt-image", "variant": variant, "version": version,
            "taskType": [capability], "availability": "listed", "schema": {"readable": True}}


FAKE_LIST = {"models": [
    row(TODAY_T2I, "Text to Image", [2, 6]),
    row("gpt-image-9/sunburst-text-to-image", "Text to Image", [9]),
    row("gpt-image-9/flare-text-to-image", "Text to Image", [9], variant="flare"),
    row("gpt-image-8/sunburst-text-to-image", "Text to Image", [8]),
]}


def _defaults(registry_path=None):
    """Import ghl_media + ghl_image_stage in a fresh process; return their default model ids."""
    env = {k: v for k, v in os.environ.items() if k != "KIE_LIVE_REGISTRY"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if registry_path is not None:
        env["KIE_LIVE_REGISTRY"] = registry_path
    code = ("import json, sys; sys.path.insert(0, %r); import ghl_media as m, ghl_image_stage as st; "
            "print(json.dumps([m.IMAGE_MODEL_DEFAULT, st.KIE_IMAGE_MODEL_DEFAULT, "
            "st.ghl_media.IMAGE_MODEL_DEFAULT]))" % str(TOOLS))
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                       cwd=str(TOOLS))
    if p.returncode != 0:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout.strip().splitlines()[-1])


class KieModelSource(unittest.TestCase):
    def test_default_comes_from_the_skill74_list_not_a_local_literal(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "kie-model-registry.json"
            fake.write_text(json.dumps(FAKE_LIST), encoding="utf-8")
            self.assertEqual(_defaults(str(fake)),
                             ["gpt-image-9/sunburst-text-to-image"] * 3)

    def test_missing_or_unreadable_list_falls_back_to_the_pin(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_defaults(str(Path(d) / "absent.json")), [TODAY_T2I] * 3)
            bad = Path(d) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(_defaults(str(bad)), [TODAY_T2I] * 3)

    def test_real_skill74_list_gives_today_default(self):
        self.assertEqual(_defaults(None), [TODAY_T2I] * 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
