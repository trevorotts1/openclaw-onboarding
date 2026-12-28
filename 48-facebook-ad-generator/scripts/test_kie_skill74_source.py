#!/usr/bin/env python3
"""Skill 48 reads its image default model, credit rate and balance floor from Skill 74's one list.

Offline: a fake Skill 74 answer (KIE_SKILL74_DIR -> temp scripts/kie_live_adapter.py) drives the
four constants, no network, no key, no paid call. Without Skill 74 the old literals apply.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent

FAKE_74 = '''
KNOWN_DEFAULTS = {"gpt-image": "gpt-image-9-9/sunburst-text-to-image"}
PREFLIGHT_MULT = 1.5
API = "https://fake.kie.example"

def load_price_evidence():
    return {"usd_per_credit": 0.01}
'''

TODAY = ["gpt-image-2-6/sunburst-text-to-image", 200, 1.3, "https://api.kie.ai/api/v1/chat/credit"]

def _facts(skill74_dir=None):
    """Import ad_build_check in a fresh process and return its four Skill 74 facts."""
    env = {k: v for k, v in os.environ.items() if k != "KIE_SKILL74_DIR"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if skill74_dir is not None:
        env["KIE_SKILL74_DIR"] = skill74_dir
    code = ("import json, sys; sys.path.insert(0, %r); import ad_build_check as a; "
            "print(json.dumps([a.IMAGE_MODEL_DEFAULT, a.FBAD_CREDIT_PER_USD, "
            "a.FBAD_KIE_BALANCE_FLOOR_MULTIPLIER, a.FBAD_KIE_CREDIT_URL]))" % str(SCRIPTS))
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                       cwd=str(SCRIPTS))
    if p.returncode != 0:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout.strip().splitlines()[-1])

class Skill74Source(unittest.TestCase):
    def test_fake_skill74_answer_is_where_the_facts_come_from(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "scripts").mkdir()
            (Path(d) / "scripts" / "kie_live_adapter.py").write_text(FAKE_74, encoding="utf-8")
            self.assertEqual(_facts(d), ["gpt-image-9-9/sunburst-text-to-image", 100, 1.5,
                                         "https://fake.kie.example/api/v1/chat/credit"])

    def test_repo_skill74_gives_todays_answers(self):
        self.assertEqual(_facts(None), TODAY)

    def test_no_skill74_keeps_the_old_literals(self):
        self.assertEqual(_facts(""), TODAY)

    def test_broken_skill74_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "scripts").mkdir()
            (Path(d) / "scripts" / "kie_live_adapter.py").write_text("raise RuntimeError('broken')\n",
                                                                     encoding="utf-8")
            self.assertEqual(_facts(d), TODAY)

if __name__ == "__main__":
    unittest.main()
