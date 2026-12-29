#!/usr/bin/env python3
"""Skill 58 reads the cover model and the cover price from Skill 74 (the one KIE source).

Offline: a fake Skill 74 adapter module answers latest-family and default-price; no network, no key.
Proves the cover model and the cost ledger's image price follow Skill 74's answer, and that a missing or
failing Skill 74 leaves the shipped fallback (the N43 pin, the 0.04 embedded image price) in place.
Run: python3 58-podcast-production-engine/scripts/tests/test_skill74_source.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
BRIDGE = os.path.join(SCRIPTS, "skill74_bridge.py")
LEDGER = os.path.join(SCRIPTS, "podcast-cost-ledger.py")

FAKE_74 = '''import os

class Adapter:
    def __init__(self, env=None, **kw):
        self.env = env or {}

    def cmd_latest_family(self, family="gpt-image", capabilities=None, current=None, refresh=False):
        if os.environ.get("FAKE_74_FAIL") == "1":
            return {"state": "fail", "error": {"code": "latest_unavailable", "msg": "fake"}}
        return {"state": "success", "data": {
            "family": family,
            "routes": {"Text to Image": "gpt-image-9-9/sunburst-text-to-image",
                       "Image to Image": "gpt-image-9-9/sunburst-image-to-image"},
            "default": "gpt-image-9-9/sunburst-text-to-image"}}

    def cmd_price(self, model, units=1, request=None):
        if model == "gpt-image-2-text-to-image":
            return {"state": "success", "model_id": model, "data": {
                "unit": "per-job",
                "pricing_desc": "GPT Image 2: 6 credits ($0.03) for 1 K, 10 credits ($0.05) for 2 K, 16 credits ($0.08) for 4 K.",
                "credits_estimate": 16.0}}
        return {"state": "fail", "error": {"code": "price_unavailable", "msg": "fake"}}

    def cmd_default_price(self, family="gpt-image", quality=None, edit=False, units=1):
        if os.environ.get("FAKE_74_FAIL") == "1":
            return {"state": "fail", "error": {"code": "no_picture_price", "msg": "fake"}}
        return {"state": "success", "model_id": "gpt-image-2-6/sunburst-text-to-image", "data": {
            "unit": "per-image", "quality": quality or "medium",
            "pricing_desc": "5 credits ($0.025) for 1 K; 9 credits ($0.045) for 2 K; 15 credits ($0.075) for 4 K (reference price per picture, quality medium)",
            "credits_estimate": 15.0, "credits_min": 5.0, "credits_max": 15.0}}
'''


class Skill74Source(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = os.path.join(self.tmp.name, "kie_live_adapter.py")
        with open(self.fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE_74)

    def env(self, **over):
        e = dict(os.environ)
        e["HOME"] = self.tmp.name
        e["KIE_LIVE_ADAPTER_PATH"] = self.fake
        e.pop("KIE_API_KEY", None)
        for k, v in over.items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        return e

    def bridge(self, *args, **over):
        p = subprocess.run([sys.executable, BRIDGE] + list(args), capture_output=True, text=True,
                           env=self.env(**over), timeout=60)
        return p.returncode, p.stdout.strip()

    def ledger(self, *args, **over):
        state = os.path.join(self.tmp.name, "state")
        p = subprocess.run([sys.executable, LEDGER, "--state-dir", state] + list(args),
                           capture_output=True, text=True, env=self.env(**over), timeout=60)
        try:
            return p.returncode, json.loads(p.stdout)
        except ValueError:
            self.fail("ledger printed no JSON (rc=%s): %s %s" % (p.returncode, p.stdout, p.stderr))

    def test_cover_model_comes_from_skill74_latest_family(self):
        rc, out = self.bridge("cover-model", "--current", "gpt-image-2-6/sunburst-text-to-image")
        self.assertEqual((rc, out), (0, "gpt-image-9-9/sunburst-text-to-image"))

    def test_cover_model_is_empty_when_skill74_cannot_answer(self):
        self.assertEqual(self.bridge("cover-model", FAKE_74_FAIL="1"), (0, ""))
        self.assertEqual(self.bridge("cover-model", KIE_LIVE_ADAPTER_PATH=""), (0, ""))

    def test_cover_model_lookup_has_an_overall_time_limit(self):
        with open(self.fake, "w", encoding="utf-8") as fh:
            slow = FAKE_74.replace(
                '        if os.environ.get("FAKE_74_FAIL") == "1":\n'
                '            return {"state": "fail", "error": {"code": "latest_unavailable", "msg": "fake"}}\n',
                "        import time\n        time.sleep(30)\n", 1)
            self.assertNotEqual(slow, FAKE_74)
            fh.write(slow)
        run = ("import sys; sys.path.insert(0, %r); import skill74_bridge as b; b.COVER_MODEL_TIMEOUT = 1; "
               "sys.exit(b._main(['cover-model']))" % SCRIPTS)
        p = subprocess.run([sys.executable, "-c", run], capture_output=True, text=True, env=self.env(), timeout=15)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, ""))

    def test_cover_price_is_the_2k_tier_of_skill74_default_price(self):
        self.assertEqual(self.bridge("cover-price"), (0, "0.045"))

    def test_a_per_picture_priced_model_is_priced_from_cmd_price(self):
        self.assertEqual(self.bridge("cover-price", "--model", "gpt-image-2-text-to-image"), (0, "0.05"))

    def test_a_model_skill74_cannot_price_is_not_given_another_models_price(self):
        self.assertEqual(self.bridge("cover-price", "--model", "some/other-model"), (1, ""))
        self.assertEqual(self.bridge("cover-price", FAKE_74_FAIL="1"), (1, ""))

    def test_ledger_image_precheck_uses_skill74_price(self):
        rc, out = self.ledger("precheck", "--client", "c1", "--kind", "image", "--units", "1")
        self.assertEqual(rc, 0)
        self.assertEqual(out["call_cost_usd_estimate"], 0.045)
        rc, out = self.ledger("precheck", "--client", "c1", "--kind", "image", "--units", "2")
        self.assertEqual(out["call_cost_usd_estimate"], 0.09)

    def test_ledger_image_record_uses_skill74_price(self):
        rc, out = self.ledger("record", "--client", "c1", "--kind", "image", "--episode-id", "ep74",
                              "--units", "1", "--date", "2026-12-28")
        self.assertEqual(rc, 0)
        self.assertEqual(out["recorded_usd"], 0.045)

    def test_ledger_falls_back_to_the_shipped_table_without_skill74(self):
        for over in ({"KIE_LIVE_ADAPTER_PATH": ""}, {"FAKE_74_FAIL": "1"}):
            rc, out = self.ledger("precheck", "--client", "c1", "--kind", "image", "--units", "1", **over)
            self.assertEqual(rc, 0, over)
            self.assertEqual(out["call_cost_usd_estimate"], 0.04, over)

    def test_ledger_asks_skill74_hermetically_even_with_an_ambient_key(self):
        # The ledger's doctrine is "no network, ever": the bridge gets an empty key and a throwaway cache.
        probe = os.path.join(self.tmp.name, "probe_adapter.py")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write(FAKE_74.replace(
                "    def __init__(self, env=None, **kw):\n        self.env = env or {}\n",
                "    def __init__(self, env=None, **kw):\n        self.env = env or {}\n"
                "        assert self.env.get('KIE_API_KEY', '') == '', 'ledger must not hand the adapter a key'\n"))
        rc, out = self.ledger("precheck", "--client", "c1", "--kind", "image", "--units", "1",
                              KIE_LIVE_ADAPTER_PATH=probe, KIE_API_KEY="ambient-key-must-not-be-used")
        self.assertEqual(rc, 0)
        self.assertEqual(out["call_cost_usd_estimate"], 0.045)


if __name__ == "__main__":
    unittest.main(verbosity=2)
