"""XF2144: parse_pricing counts bare '$'-suffixed token figures, e.g. "image output 5,400 ($27.00)".

Before the fix it took only numbers directly followed by "credits", so the GPT-IMAGE-2-6 line
understated credits_max (900 instead of 5,400). Real pricingDesc lines copied from
tests/real_pricing.py (live catalog) and tests/test_registry_commands.py.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import kie_live_adapter as K  # noqa: E402

# Live pricingDesc of gpt-image-2-6/flare-text-to-image (the 3 flare/sunburst siblings are identical).
GPT_IMAGE_2_6 = (
    "Text input 900 credits / 1M tokens ($4.50), cached text input 225 ($1.125), image input 1,440 ($7.20), cached "
    "image input 360 ($1.80), image output 5,400 ($27.00) — 10% below official pricing. SVG output: image tokens as "
    "above, plus the SVG author model's tokens — gpt-5.6-luna (default): input 36 credits / 1M tokens ($0.18), output "
    "216 ($1.08); gpt-6-sol: input 360 ($1.80), output 1,800 ($9.00); gpt-5.6-terra: input 360 ($1.80), output 2,160 "
    "($10.80). High-tier top-ups (+10% bonus) bring effective pricing down to ~10% off the above rates.")

# tests/real_pricing.py: kling/v2-1-pro. Old expectation: tests/test_registry_commands.py RealPricing.test_duration_prices_stay_per_job.
KLING_V2_1_PRO = (
    "A 5-second video costs 50 credits ($0.25), and a 10-second video costs 100 credits ($0.5).\n"
    " High-tier top-ups (+10% bonus) bring effective pricing down to ~$0.23 per 5-second video and ~$0.45 per 10-second video.")

# tests/real_pricing.py: google/gemini-3-1-flash-tts. Old expectation: registry row 140 / 2800, unit per-1m-tokens.
GEMINI_3_1_FLASH_TTS = (
    "Input 140 credits / 1M tokens (≈ $0.70), Audio Output 2,800 credits / 1M tokens (≈ $14.00). ~30% cheaper than "
    "official pricing.\nHigh-tier top-ups (+10% bonus) bring effective pricing down to ~90% of the above.")


class BareTokenFigures(unittest.TestCase):
    def test_gpt_image_2_6_line_counts_bare_dollar_figures(self):
        p = K.parse_pricing(GPT_IMAGE_2_6)
        self.assertEqual((p["credits_min"], p["credits_max"], p["unit"]), (36.0, 5400.0, "per-1m-tokens"))
        self.assertEqual(K.estimate_credits(p), 5400.0)

    def test_existing_per_job_line_keeps_old_result(self):
        p = K.parse_pricing(KLING_V2_1_PRO)
        self.assertEqual((p["credits_min"], p["credits_max"], p["unit"]), (50.0, 100.0, "per-job"))
        self.assertEqual(K.estimate_credits(p), 100.0)

    def test_existing_per_1m_tokens_line_keeps_old_result(self):
        p = K.parse_pricing(GEMINI_3_1_FLASH_TTS)
        self.assertEqual((p["credits_min"], p["credits_max"], p["unit"]), (140.0, 2800.0, "per-1m-tokens"))
        self.assertEqual(K.estimate_credits(p), 2800.0)

# Live pricingDesc of ai-music-api/generate (registry 2026-12-26): plain 12, Max Mode (Custom Mode only) 24.
AI_MUSIC_GENERATE = (
    "Generate Music costs 12 credits per request (≈ $0.06). \n"
    "High-tier top-ups (+10% bonus) bring effective pricing down to ~$0.054 per request.\n"
    "Generate Music with Max Mode (Custom Mode only) costs 24 credits per request (≈ $0.12).")

class MaxModeRequest(unittest.TestCase):
    def test_max_mode_false_quotes_the_plain_request_only(self):
        q = K.quote_price(AI_MUSIC_GENERATE, {"max_mode": False})
        self.assertTrue(q["ok"], q)
        self.assertEqual(q["credits"], 12.0)

    def test_max_mode_true_quotes_the_max_tier(self):
        q = K.quote_price(AI_MUSIC_GENERATE, {"max_mode": True})
        self.assertTrue(q["ok"], q)
        self.assertEqual(q["credits"], 24.0)

    def test_absent_max_mode_keeps_todays_answer(self):
        q = K.quote_price(AI_MUSIC_GENERATE, {})
        self.assertTrue(q["ok"], q)
        self.assertEqual(q["credits"], 24.0)  # highest tier, as before the max_mode field existed

    def test_price_line_without_max_mode_is_unchanged(self):
        for req in ({"max_mode": False}, {"max_mode": True}, {}):
            q = K.quote_price(KLING_V2_1_PRO, req)
            self.assertTrue(q["ok"], q)
            self.assertEqual(q["credits"], 100.0)  # highest listed tier, same as before


if __name__ == "__main__":
    unittest.main()
