#!/usr/bin/env python3
"""Installed adapter lookup and prompt rewriting without an adapter."""
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "shared-utils"))
import kie_prompt_enforcer as K
import prompt_policy as policy

MODEL = "gpt-image-2-6/sunburst-text-to-image"


class AdapterResolution(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))
        self.local = self.home / "standalone-skill"
        stack.enter_context(patch.object(policy, "__file__", str(self.local / "tools/prompt_policy.py")))
        isfile = os.path.isfile
        stack.enter_context(patch.object(policy.os.path, "isfile", lambda path:
                            not str(path).startswith("/data/.openclaw/") and isfile(path)))
        K.clear_cache()
        self.addCleanup(K.clear_cache)

    def adapter(self, root, name="74-kie-live-adapter"):
        path = root / name / "scripts/kie_live_adapter.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return str(path)

    def test_installed_skill_roots(self):
        config = self.home / "custom"
        os.environ["CLAUDE_CONFIG_DIR"] = str(config)
        plain = self.adapter(self.home / ".claude/skills", "kie-live-adapter")
        self.assertEqual(policy.find_adapter(), plain)
        nine = self.adapter(self.home / ".claude-nine/skills")
        self.assertEqual(policy.find_adapter(), nine)
        custom = self.adapter(config / "skills")
        self.assertEqual(policy.find_adapter(), custom)

    def test_existing_layout_order_and_override_unchanged(self):
        self.adapter(self.home / ".claude-nine/skills")
        home_adapter = self.adapter(self.home / ".openclaw/skills")
        self.assertEqual(policy.find_adapter(), home_adapter)
        configured = self.home / "configured-openclaw"
        configured_adapter = self.adapter(configured)
        os.environ["OPENCLAW_SKILLS_DIR"] = str(configured)
        self.assertEqual(policy.find_adapter(), configured_adapter)
        local_adapter = self.adapter(self.local)
        self.assertEqual(policy.find_adapter(), local_adapter)
        os.environ["KIE_LIVE_ADAPTER_PATH"] = home_adapter
        self.assertEqual(policy.find_adapter(), home_adapter)
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        self.assertIsNone(policy.find_adapter())

    def test_no_adapter_stops_before_rewriting(self):
        self.assertIsNone(policy.find_adapter())
        self.assertIsNotNone(K.last_known(MODEL))
        expected = K.check(MODEL, "short")
        self.assertEqual(expected["status"], "ADAPTER_UNAVAILABLE")

        def rewriter(text, verdict):
            return "x" * ((verdict["target_min"] + verdict["max"]) // 2)

        with self.assertRaises(K.PromptBudgetEscalation) as caught:
            K.rewrite_to_band(MODEL, "short", rewriter)
        self.assertEqual(caught.exception.verdict["status"], "ADAPTER_UNAVAILABLE")
        self.assertEqual(str(caught.exception), expected["message"])

    def test_explicit_fallback_retains_its_ceiling(self):
        text, verdict = K.rewrite_to_band(MODEL, "x" * 101, lambda text, v: text[:v["max"]],
                                          fallback_max=100)
        self.assertEqual((len(text), verdict["max"], verdict["source"]),
                         (100, 100, "policy-owner fallback"))
        with self.assertRaises(K.PromptBudgetEscalation) as caught:
            K.rewrite_to_band(MODEL, "x" * 101, lambda text, _: text, fallback_max=100)
        self.assertEqual(caught.exception.verdict["status"], "ABOVE_MAX")

    def test_signature_funnel_reports_missing_budget_without_traceback(self):
        for script, args in (("scripts/prove_sf_prompt_floor.py", ["--self-test"]),
                             ("examples/golden-daybreak/build_golden.py", [])):
            with self.subTest(script=script):
                result = subprocess.run(
                    [sys.executable, str(REPO / "49-signature-funnel" / script), *args],
                    env=dict(os.environ, KIE_LIVE_ADAPTER_PATH="", TMPDIR=str(self.home),
                             PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True, timeout=10)
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("ADAPTER_UNAVAILABLE", output)
                self.assertNotIn("Traceback", output)


if __name__ == "__main__":
    unittest.main()
