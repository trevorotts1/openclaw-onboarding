"""K3 price engine (Skill 74): every price unit and tier -> highest safe cost for one exact request.

Per job, per image, per second (input + output length), per character / per 1k chars, per token, and
tiers by quality/mode, length, size and quantity. Unknown unit or tier, missing price, stale saved copy
or an incomplete request = NO PAID REQUEST (refuse, never guess, never fall back to a default price).
The 1.30x balance check, the spend ledger and the caps stay as they are. Fake transport only:
no network, no key, no paid call.
"""
import io
import json
import os
import sys
import tempfile
import time
import unittest

from fakes import K, make, slurp

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.abspath(os.path.join(HERE, ".."))
T2I = ["Text to Image"]
M = "m/priced"


def cat(rows):
    return (200, {"code": 200, "data": {"total": len(rows), "models": [
        {"model": m, "title": m, "provider": "x", "taskType": tt, "pricingDesc": pr} for m, tt, pr in rows]}})


def five(price, model=M):
    rows = [(model, T2I, price)]
    rows += [("m/filler-%d" % i, T2I, "6 credits per image") for i in range(1, 5)]
    return rows


# Real pricingDesc shapes copied from KIE's live catalog (public price text).
SEEDANCE = ("480P: 11.5 credits/s ($0.0575/s, with video) | 19 credits/s ($0.095/s, no video)\n"
            "720P: 25 credits/s ($0.125/s, with video) | 41 credits/s ($0.205/s, no video)\n"
            "1080P : 62 credits/s ($0.31/s, with video) | 102 credits/s ($0.51/s, no video)\n"
            "4K:  128 credits/s ($0.64/s, with video) | 208 credits/s ($1.04/s, no video)\n\n"
            "Note: “With video input” has a lower unit price due to a different calculation method: "
            "No video = Price × Output;  With video = Price × (Input + Output)")
PIXVERSE = ("360P: 4.0 credits/s ($0.020/s, no audio) | 5.6 credits/s ($0.028/s, with audio)\n"
            "540P: 5.6 credits/s ($0.028/s, no audio) | 7.2 credits/s ($0.036/s, with audio)\n"
            "720P: 7.2 credits/s ($0.036/s, no audio) | 9.6 credits/s ($0.048/s, with audio)\n"
            "1080P: 14.4 credits/s ($0.072/s, no audio) | 18.4 credits/s ($0.092/s, with audio)")
WAN27 = "Pricing: 16 credits per second for 720p (~$0.08) and 24 credits per second for 1080p (~$0.12)."
WAN30 = ("8 credits/s for 480P ($0.04/s), 16 credits/s for 720P ($0.08/s), and 32 credits/s for 1080P ($0.16/s).\n\n"
         "Note: The billing rule is (input video duration + output video duration) × unit price.")
MINIMAX = ("Video generation & video input — 768P: 8 credits/s ($0.04/s); 2K: 13 credits/s ($0.065/s).\n"
           "Video input is charged at the corresponding resolution rate. Additional image input: 4 credits/image "
           "($0.02/image) for both 768P and 2K.\n\n"
           "Total Cost = Unit Price × (Generated Video Duration + Input Video Duration) + Additional Image Cost\n"
           " - Input images: The first 5 images are free; additional images are charged separately.")
HAILUO23 = ("Hailuo 2.3 Image-to-Video — Standard 6s 768P 30 credits ($0.15), Standard 10s 768P 50 credits ($0.26), "
            "Standard 6s 1080P 50 credits ($0.26), Pro 6s 768P 45 credits ($0.22), Pro 10s 768P 90 credits ($0.45), "
            "Pro 6s 1080P 80 credits ($0.39) — all priced 20% lower than the official rates.")
WAN26 = ("70 / 140 / 209.5 credits (~$0.35 / $0.70 / $1.05) for 5 / 10 / 15 s at 720 p and "
         "104.5 / 209.5 / 315 credits (~$0.53 / $1.05 / $1.58) for 5 / 10 / 15 s at 1080 p — flat, all-inclusive rates.")
GPT_TIERS = ("GPT Image 2.6 — now just 6 credits ($0.03) for 1 K, 10 credits ($0.05) for 2 K, and "
             "16 credits ($0.08) for 4 K.\nHigh-tier top-ups (+10% bonus) bring effective pricing down to ~10% off the above rates.")
QUALITY_TEXT = "medium quality 4 credits ($0.02) per image, high quality 22 credits ($0.11) per image — ~35–45% below fal pricing."
IDEOGRAM = ("Ideogram V3 costs 3.5 credits ($0.0175) for Turbo, 7 credits ($0.035) for Balanced, or 10 credits "
            "(~$0.05) for Quality per image.")
VE01 = ("Lite mode (text-to-video / image-to-video/ reference-to-video): 720P — 30 credits (≈ $0.15) per video; "
        "1080P — 35 credits (≈ $0.175) per video; 4K — 150 credits (≈ $0.75) per video.\n"
        "Fast mode (text-to-video / image-to-video / reference-to-video): 720P — 60 credits (≈ $0.30) per video; "
        "1080P — 65 credits (≈ $0.325) per video; 4K — 180 credits (≈ $0.90) per video.\n"
        "Quality mode (text-to-video / image-to-video): 720P — 250 credits (≈ $1.25) per video; "
        "1080P — 255 credits (≈ $1.275) per video; 4K — 370 credits (≈ $1.85) per video.")
RUNWAY = ("5s at 720p costs 12 credits per video (≈ $0.06), while 10s at 720p or 5s at 1080p cost 30 credits "
          "per video (≈ $0.15).")
GEMINI_VIDEO = ("Without video input:\n"
                " - 720P/1080P: 4s 63 credits ($0.315), 6s 84 credits ($0.42), 8s 105 credits ($0.525), 10s 126 credits ($0.63)\n"
                " - 4K: 4s 147 credits ($0.735), 6s 168 credits ($0.84), 8s 189 credits ($0.945), 10s 210 credits ($1.05)\n\n"
                "With video input:\n"
                " - 720P/1080P: 168 credits ($0.84) per generation\n"
                " - 4K: 252 credits ($1.26) per generation")
TOKEN_TEXT = ("Text input 900 credits / 1M tokens ($4.50), cached text input 225 ($1.125), image input 1,440 ($7.20), "
              "cached image input 360 ($1.80), image output 5,400 ($27.00) — 10% below official pricing.")
TTS_TEXT = "ElevenLabs TTS Turbo V2.5: 6 credits per 1,000 characters (≈ $0.03)."
TTS_V3 = "ElevenLabs Text-to-Speech V3: 14 credits per 1,000 characters (≈ $0.07) ~ 30% cheaper than fal pricing."
UPTO3K = ("5.5 credits per image (≈ US $0.0275), up to 3 K resolution text-to-image/edit, "
          "~21 % cheaper than official & Fal.ai rates.")
MEGAPIXEL = "Qwen Image is priced at 4 credits per megapixel (≈ $0.02)."
USD_ONLY = "Price ≈ $0.03 per image, depending on the image aspect ratio. For detailed comparisons, please refer to the README."
QUANTITY_TIERS = "1-4 images: 5 credits per image, 5+ images: 4 credits per image."


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.empty_reg = os.path.join(self.tmp, "none.json")
        self._n = 0
        self._old = os.environ.get("KIE_POLICY_ROOT")
        os.environ["KIE_POLICY_ROOT"] = os.path.join(self.tmp, "skills")
        self.addCleanup(self._restore)

    def _restore(self):
        if self._old is None:
            os.environ.pop("KIE_POLICY_ROOT", None)
        else:
            os.environ["KIE_POLICY_ROOT"] = self._old

    def cache(self):
        self._n += 1
        return os.path.join(self.tmp, "cache-%d" % self._n)

    def adapter(self, routes, env=None, clock=None):
        e = {"KIE_LIVE_REGISTRY": self.empty_reg, "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills"),
             "KIE_LIVE_CACHE_DIR": self.cache()}
        e.update(env or {})
        return make(self.tmp, routes, extra_env=e, clock=clock)

    def quote(self, price, req, mid=M):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five(price, mid))]]])
        return a.cmd_quote(mid, req), tr, a, c

    def ok(self, price, req, mid=M):
        r, _, _, _ = self.quote(price, req, mid)
        self.assertEqual(r["state"], "success", r)
        return r["data"]

    def refused(self, price, req, code=None, mid=M):
        r, _, _, _ = self.quote(price, req, mid)
        self.assertEqual(r["state"], "fail", r)
        if code:
            self.assertEqual(r["error"]["code"], code, r)
        self.assertTrue(r["error"]["msg"], "a refusal always carries a plain reason")
        self.assertIn("no paid request", r["error"]["msg"])
        return r


class Units(Base):
    def test_per_job_and_quantity(self):
        d = self.ok("12 credits per request", {"quantity": 2})
        self.assertEqual((d["unit"], d["credits_estimate"], d["price_basis"]), ("per-job", 24.0, "exact_request"))
        self.assertEqual(d["preflight_required"], 31.2)

    def test_per_image_and_quantity(self):
        d = self.ok("5 credits per image", {"quantity": 3})
        self.assertEqual((d["unit"], d["credits_estimate"]), ("per-image", 15.0))

    def test_per_second_output_length(self):
        d = self.ok("27 credits per second", {"length": 10})
        self.assertEqual((d["unit"], d["credits_estimate"]), ("per-second", 270.0))
        self.assertEqual(d["preflight_required"], 351.0)
        self.assertEqual(self.ok("27 credits per second", {"seconds": 10, "quantity": 2})["credits_estimate"], 540.0)

    def test_per_second_input_plus_output_length(self):
        # billing rule: (input video duration + output video duration) x unit price
        d = self.ok(WAN30, {"size": "480P", "output_length": 5, "input_length": 5})
        self.assertEqual(d["credits_estimate"], 80.0)  # 8/s x 10 s
        self.assertEqual(self.ok(WAN30, {"size": "480P", "output_length": 5})["credits_estimate"], 40.0)
        # video input charged at the corresponding resolution rate
        d = self.ok(MINIMAX, {"size": "768P", "output_length": 5, "input_length": 3})
        self.assertEqual(d["credits_estimate"], 64.0)  # 8/s x 8 s
        self.assertEqual(self.ok(MINIMAX, {"size": "2K", "output_length": 5})["credits_estimate"], 65.0)

    def test_per_second_video_input_tiers_seedance(self):
        # With video input: lower rate x (Input + Output); no video: rate x Output
        no_video = self.ok(SEEDANCE, {"size": "480P", "output_length": 5, "video_input": False})
        with_video = self.ok(SEEDANCE, {"size": "480P", "output_length": 5, "input_length": 3, "video_input": True})
        self.assertEqual(no_video["credits_estimate"], 95.0)    # 19/s x 5
        self.assertEqual(with_video["credits_estimate"], 92.0)  # 11.5/s x (5 + 3)
        # video input named with no input length = cannot bound -> refuse
        self.refused(SEEDANCE, {"size": "480P", "output_length": 5, "video_input": True}, "price_request_incomplete")
        # unspecified video input picks the highest safe entry (19/s x 5 = 95 beats 11.5/s x 5 = 57.5)
        self.assertEqual(self.ok(SEEDANCE, {"size": "480P", "output_length": 5})["credits_estimate"], 95.0)
        # unspecified video input with a long input also bounds the with-video branch (11.5 x 15 = 172.5)
        self.assertEqual(self.ok(SEEDANCE, {"size": "480P", "output_length": 5, "input_length": 10})["credits_estimate"], 172.5)

    def test_per_second_audio_and_resolution_tiers(self):
        self.assertEqual(self.ok(PIXVERSE, {"size": "720P", "length": 10, "audio": True})["credits_estimate"], 96.0)
        self.assertEqual(self.ok(PIXVERSE, {"size": "720P", "length": 10, "audio": False})["credits_estimate"], 72.0)
        # audio unspecified = highest safe (9.6/s)
        self.assertEqual(self.ok(PIXVERSE, {"size": "720P", "length": 10})["credits_estimate"], 96.0)

    def test_per_1k_chars_rounds_up_to_the_next_thousand(self):
        self.assertEqual(self.ok(TTS_TEXT, {"characters": 1000})["credits_estimate"], 6.0)
        self.assertEqual(self.ok(TTS_TEXT, {"characters": 2500})["credits_estimate"], 18.0)  # 3 x 6
        self.assertEqual(self.ok(TTS_V3, {"characters": 1500, "quantity": 2})["credits_estimate"], 56.0)  # 14 x 2 x 2
        self.refused(TTS_TEXT, {}, "price_request_incomplete")

    def test_per_character(self):
        d = self.ok("5 credits per character", {"characters": 12})
        self.assertEqual((d["unit"], d["credits_estimate"]), ("per-character", 60.0))

    def test_per_token_input_output_cached_and_total(self):
        d = self.ok(TOKEN_TEXT, {"input_tokens": 1_000_000, "output_tokens": 500_000})
        # unspecified input tokens take the highest listed input rate (image input 1,440 beats text input 900)
        self.assertEqual((d["unit"], d["credits_estimate"]), ("per-1m-tokens", 1440 + 2700.0))
        # cached input takes the highest cached rate (cached image input 360 beats cached text input 225)
        d = self.ok(TOKEN_TEXT, {"input_tokens": 1_000_000, "cached_tokens": 1_000_000, "output_tokens": 1_000_000})
        self.assertEqual(d["credits_estimate"], 1440 + 360 + 5400.0)
        # total tokens only: conservative = highest listed token rate
        self.assertEqual(self.ok(TOKEN_TEXT, {"tokens": 2_000_000})["credits_estimate"], 10800.0)
        self.assertEqual(self.ok("Input 100 credits / 1M tokens, Output 700 credits / 1M tokens",
                                 {"tokens": 1_000_000})["credits_estimate"], 700.0)
        self.refused(TOKEN_TEXT, {}, "price_request_incomplete")
        self.refused("Input 100 credits / 1M tokens", {"output_tokens": 1000}, "price_tier_unknown")

    def test_free_is_zero(self):
        d = self.ok("Check Voice is free.", {"quantity": 3})
        self.assertEqual((d["credits_estimate"], d["preflight_required"]), (0.0, 0.0))


class Tiers(Base):
    def test_quality_tiers_medium_high(self):
        self.assertEqual(self.ok(QUALITY_TEXT, {"quality": "medium"})["credits_estimate"], 4.0)
        self.assertEqual(self.ok(QUALITY_TEXT, {"quality": "high"})["credits_estimate"], 22.0)
        self.assertEqual(self.ok(QUALITY_TEXT, {"quality": "high", "quantity": 2})["credits_estimate"], 44.0)
        self.refused(QUALITY_TEXT, {"quality": "low"}, "price_tier_unknown")  # unknown tier
        self.assertEqual(self.ok(QUALITY_TEXT, {})["credits_estimate"], 22.0)  # unspecified = highest safe

    def test_quality_tiers_turbo_balanced_quality(self):
        self.assertEqual(self.ok(IDEOGRAM, {"quality": "Turbo"})["credits_estimate"], 3.5)
        self.assertEqual(self.ok(IDEOGRAM, {"quality": "balanced"})["credits_estimate"], 7.0)
        self.assertEqual(self.ok(IDEOGRAM, {"quality": "Quality"})["credits_estimate"], 10.0)
        self.refused(IDEOGRAM, {"mode": "pro"}, "price_tier_unknown")

    def test_size_tiers_image(self):
        self.assertEqual(self.ok(GPT_TIERS, {"size": "1K"})["credits_estimate"], 6.0)
        self.assertEqual(self.ok(GPT_TIERS, {"size": "2K"})["credits_estimate"], 10.0)
        self.assertEqual(self.ok(GPT_TIERS, {"size": "4K", "quantity": 2})["credits_estimate"], 32.0)
        self.refused(GPT_TIERS, {"size": "8K"}, "price_tier_unknown")
        self.assertEqual(self.ok(GPT_TIERS, {})["credits_estimate"], 16.0)
        # "up to 3 K resolution" is a capability note, not a tier: the flat picture price applies to any size
        self.assertEqual(self.ok(UPTO3K, {"size": "1K"})["credits_estimate"], 5.5)
        self.assertEqual(self.ok(UPTO3K, {"size": "4K"})["credits_estimate"], 5.5)
        self.assertEqual(K.parse_price_entries(UPTO3K)["entries"][0]["tiers"], {})

    def test_size_ceiling_and_list_tiers(self):
        t = "10 credits ($0.05) per ≤2 K image, 20 credits ($0.10) per 4 K image."
        self.assertEqual(self.ok(t, {"size": "1K"})["credits_estimate"], 10.0)
        self.assertEqual(self.ok(t, {"size": "2K"})["credits_estimate"], 10.0)
        self.assertEqual(self.ok(t, {"size": "4K"})["credits_estimate"], 20.0)
        self.refused(t, {"size": "8K"}, "price_tier_unknown")
        t2 = "18 credits (~$0.09) for 1K/2K and 24 credits (~$0.12) for 4K—flat rate."
        self.assertEqual(self.ok(t2, {"size": "2K"})["credits_estimate"], 18.0)
        self.assertEqual(self.ok(t2, {"size": "4K"})["credits_estimate"], 24.0)

    def test_length_tiers_per_job(self):
        t = "A 5-second video costs 160 credits ($0.80), and a 10-second video costs 320 credits ($1.60)."
        self.assertEqual(self.ok(t, {"length": 5})["credits_estimate"], 160.0)
        self.assertEqual(self.ok(t, {"length": 10})["credits_estimate"], 320.0)
        self.refused(t, {"length": 7}, "price_tier_unknown")  # unknown length tier
        self.assertEqual(self.ok(t, {})["credits_estimate"], 320.0)

    def test_length_size_and_mode_tiers_hailuo(self):
        self.assertEqual(self.ok(HAILUO23, {"quality": "Standard", "size": "768P", "length": 6})["credits_estimate"], 30.0)
        self.assertEqual(self.ok(HAILUO23, {"quality": "Standard", "size": "768P", "length": 10})["credits_estimate"], 50.0)
        self.assertEqual(self.ok(HAILUO23, {"mode": "Pro", "size": "1080P", "length": 6})["credits_estimate"], 80.0)
        self.assertEqual(self.ok(HAILUO23, {"size": "1080P", "length": 6})["credits_estimate"], 80.0)  # highest safe
        self.refused(HAILUO23, {"quality": "Pro", "size": "1080P", "length": 10}, "price_tier_unknown")
        self.refused(HAILUO23, {"quality": "Standard", "size": "4K", "length": 6}, "price_tier_unknown")

    def test_length_size_value_list(self):
        self.assertEqual(self.ok(WAN26, {"size": "720P", "length": 10})["credits_estimate"], 140.0)
        self.assertEqual(self.ok(WAN26, {"size": "1080P", "length": 15})["credits_estimate"], 315.0)
        self.refused(WAN26, {"size": "720P", "length": 7}, "price_tier_unknown")
        self.refused(WAN26, {"size": "4K", "length": 5}, "price_tier_unknown")

    def test_combos_and_also_or_list(self):
        self.assertEqual(self.ok(RUNWAY, {"size": "720P", "length": 5})["credits_estimate"], 12.0)
        self.assertEqual(self.ok(RUNWAY, {"size": "720P", "length": 10})["credits_estimate"], 30.0)
        self.assertEqual(self.ok(RUNWAY, {"size": "1080P", "length": 5})["credits_estimate"], 30.0)
        self.refused(RUNWAY, {"size": "1080P", "length": 10}, "price_tier_unknown")  # not a listed pair

    def test_mode_tiers_veo(self):
        self.assertEqual(self.ok(VE01, {"mode": "lite", "size": "720P"})["credits_estimate"], 30.0)
        self.assertEqual(self.ok(VE01, {"mode": "fast", "size": "1080P"})["credits_estimate"], 65.0)
        self.assertEqual(self.ok(VE01, {"quality": "Quality", "size": "4K"})["credits_estimate"], 370.0)
        self.refused(VE01, {"mode": "lite", "size": "8K"}, "price_tier_unknown")

    def test_video_input_section_tiers(self):
        self.assertEqual(self.ok(GEMINI_VIDEO, {"size": "720P", "length": 6, "video_input": False})["credits_estimate"], 84.0)
        self.assertEqual(self.ok(GEMINI_VIDEO, {"size": "4K", "length": 6, "video_input": False})["credits_estimate"], 168.0)
        self.assertEqual(self.ok(GEMINI_VIDEO, {"size": "1080P", "video_input": True})["credits_estimate"], 168.0)
        self.assertEqual(self.ok(GEMINI_VIDEO, {"size": "4K", "video_input": True})["credits_estimate"], 252.0)
        self.refused(GEMINI_VIDEO, {"size": "720P", "length": 5, "video_input": False}, "price_tier_unknown")

    def test_quantity_tiers(self):
        self.assertEqual(self.ok(QUANTITY_TIERS, {"quantity": 3})["credits_estimate"], 15.0)   # 5 each x 3
        self.assertEqual(self.ok(QUANTITY_TIERS, {"quantity": 5})["credits_estimate"], 20.0)   # 4 each x 5
        self.refused(QUANTITY_TIERS, {"quantity": 0}, "price_request_invalid")

    def test_highest_safe_cost_unspecified_tier_is_the_maximum(self):
        # kling 3.0: size omitted + mode/audio given -> the 4K tier (67/s) is the highest safe bound
        kling = ("Standard: no-audio 14 credits ($0.07) /s ; with audio 20 credits ($0.10)/s;\n"
                 "Pro:  no-audio 18 credits ($0.09) / s; with audio 27 credits ($0.135)/s\n"
                 "4K：no/with audio 67 credits ($0.335) /s, approximately 80% of the official provider price.")
        self.assertEqual(self.ok(kling, {"quality": "Pro", "audio": True, "output_length": 5})["credits_estimate"], 335.0)
        self.assertEqual(self.ok(kling, {"quality": "Pro", "audio": True, "size": "1080P", "output_length": 5})["credits_estimate"], 135.0)
        self.assertEqual(self.ok(kling, {"audio": False, "output_length": 2})["credits_estimate"], 134.0)  # 67 x 2


class Refusals(Base):
    def test_unknown_unit_refuses_never_falls_back_to_per_job(self):
        # legacy cmd_price used to read this as 4 credits per-job; K3 refuses the unit
        r, tr, a, c = self.quote(MEGAPIXEL, {})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "price_unit_unknown"))
        self.assertIn("no paid request", r["error"]["msg"])
        r2 = a.cmd_price(M, 1)
        self.assertEqual((r2["state"], r2["error"]["code"]), ("fail", "price_unit_unknown"))

    def test_missing_price_refuses(self):
        for price in (USD_ONLY, "", None):
            r = self.refused(price, {}, "price_unavailable")
            self.assertIn("no paid request", r["error"]["msg"])

    def test_stale_catalog_copy_refuses_before_any_balance_call(self):
        routes = [["GET", "/api/v1/models", [cat(five(WAN27, M))]],
                  ["GET", "/chat/credit", [(200, {"code": 200, "data": 10000})]]]
        a, tr, c = self.adapter(routes)
        self.assertEqual(a.cmd_price(M, 1, request={"size": "720p", "length": 5})["data"]["credits_estimate"], 80.0)
        c.t += K.CATALOG_TTL + 60
        tr.routes = [["GET", "/api/v1/models", [(200, {"code": 500, "msg": "down"})]]] + tr.routes[1:]
        r = a.cmd_price(M, 1, request={"size": "720p", "length": 5})
        self.assertEqual((r["state"], r["error"]["code"], r["data"]["price_stale"]), ("fail", "price_stale", True))
        self.assertIn("stale", r["error"]["msg"])
        self.assertIn("no paid request", r["error"]["msg"])
        self.assertGreaterEqual(r["data"]["price_age_seconds"], K.CATALOG_TTL + 60)
        before = tr.n("GET", "/chat/credit")
        pf = a.cmd_preflight(M, 1, request={"size": "720p", "length": 5})
        self.assertEqual((pf["state"], pf["error"]["code"]), ("fail", "price_stale"))
        self.assertEqual(tr.n("GET", "/chat/credit"), before, "a stale price never reaches the balance check")
        # legacy price/preflight refuse stale too
        self.assertEqual(a.cmd_price(M)["error"]["code"], "price_stale")
        self.assertEqual(a.cmd_preflight(M)["error"]["code"], "price_stale")
        # a good refresh clears staleness and answers again
        c.t += 120
        tr.routes = [["GET", "/api/v1/models", [cat(five(WAN27, M))]],
                     ["GET", "/chat/credit", [(200, {"code": 200, "data": 10000})]]]
        self.assertEqual(a.cmd_price(M, 1, request={"size": "720p", "length": 5})["state"], "success")

    def test_stale_registry_copy_refuses_and_fresh_registry_answers(self):
        gen = "2026-10-05T00:00:00Z"
        reg = os.path.join(self.tmp, "reg.json")
        with open(reg, "w") as f:
            json.dump({"generated_at": gen, "source": "live-api",
                       "models": [{"id": M, "pricing": {"raw": "9 credits per image"}}]}, f)
        base = time.mktime(time.strptime(gen[:19], "%Y-%m-%dT%H:%M:%S"))
        from fakes import Clock
        ck = Clock()
        ck.t = base + (K.REGISTRY_STALE_DAYS + 1) * 86400
        a, tr, c = self.adapter([], env={"KIE_LIVE_REGISTRY": reg, "KIE_API_KEY": ""}, clock=ck)
        a.key = ""
        r = a.cmd_price(M, 1, request={"quantity": 2})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "price_stale"))
        self.assertIn("no paid request", r["error"]["msg"])
        self.assertEqual(a.cmd_price(M)["error"]["code"], "price_stale")
        ck2 = Clock()
        ck2.t = base + K.REGISTRY_STALE_DAYS * 86400
        b, tr2, c2 = self.adapter([], env={"KIE_LIVE_REGISTRY": reg, "KIE_API_KEY": ""}, clock=ck2)
        b.key = ""
        r2 = b.cmd_price(M, 1, request={"quantity": 2})
        self.assertEqual((r2["state"], r2["data"]["credits_estimate"], r2["data"]["price_source"]),
                         ("success", 18.0, "registry"))

    def test_unknown_tier_and_incomplete_request_refuse(self):
        self.refused(HAILUO23, {"quality": "Ultra", "size": "768P", "length": 6}, "price_tier_unknown")
        self.refused("27 credits per second", {}, "price_request_incomplete")
        self.refused("27 credits per second", {"input_length": 5}, "price_request_incomplete")
        self.refused(TOKEN_TEXT, {"characters": 10}, "price_request_incomplete")
        self.refused("5 credits per character", {}, "price_request_incomplete")
        self.refused("27 credits per second", {"length": -5}, "price_request_invalid")
        self.refused("27 credits per second", {"length": True}, "price_request_invalid")
        self.refused("27 credits per second", {"audio": "yes"}, "price_request_invalid")

    def test_request_not_in_catalog_or_registry_refuses(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five(WAN27, M))]]])
        r = a.cmd_price("nope/none", 1, request={})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "price_unavailable"))


class PreflightAndCaps(Base):
    def test_exact_price_preflight_keeps_130x_and_shortfall(self):
        routes = [["GET", "/api/v1/models", [cat(five("27 credits per second", M))]],
                  ["GET", "/chat/credit", [(200, {"code": 200, "data": 351})]]]
        a, tr, c = self.adapter(routes)
        ok = a.cmd_preflight(M, 1, request={"length": 10})
        self.assertEqual((ok["state"], ok["data"]["required"], ok["data"]["ok"], ok["data"]["balance"]),
                         ("validated", 351.0, True, 351))
        self.assertEqual(ok["data"]["preflight_multiplier"], 1.30)
        routes[1][2] = [(200, {"code": 200, "data": 350.99})]
        a, tr, c = self.adapter(routes, env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "c2")})
        short = a.cmd_preflight(M, 1, request={"length": 10})
        self.assertEqual((short["state"], short["error"]["code"], short["data"]["shortfall"]),
                         ("fail", "insufficient_credits", 0.01))
        # the request tier picks the tier price, not the max tier, before the 1.30x check
        routes2 = [["GET", "/api/v1/models", [cat(five(GPT_TIERS, M))]],
                   ["GET", "/chat/credit", [(200, {"code": 200, "data": 8})]]]
        a, tr, c = self.adapter(routes2, env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "c3")})
        r = a.cmd_preflight(M, 1, request={"size": "1K"})  # 6 x 1.30 = 7.8 <= 8
        self.assertEqual((r["state"], r["data"]["required"]), ("validated", 7.8))

    def test_price_change_propagates_from_a_refresh(self):
        routes = [["GET", "/api/v1/models", [cat(five("6 credits per image", M))]]]
        a, tr, c = self.adapter(routes)
        self.assertEqual(a.cmd_quote(M, {"quantity": 1})["data"]["credits_estimate"], 6.0)
        c.t += K.CATALOG_TTL + 1
        tr.routes = [["GET", "/api/v1/models", [cat(five("8 credits per image", M))]]]
        r = a.cmd_quote(M, {"quantity": 1})
        self.assertEqual((r["state"], r["data"]["credits_estimate"], r["data"]["price_source"]),
                         ("success", 8.0, "catalog:live"))

    def test_catalog_record_shape_drives_the_engine(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five(HAILUO23, M))]]])
        rec = a.cmd_catalog(model=M)["data"]["models"][0]
        q = K.catalog_record_price(rec, {"quality": "Pro", "size": "768P", "length": 6})
        self.assertEqual((q["ok"], q["credits"], q["unit"]), (True, 45.0, "per-job"))
        raw_row = {"model": M, "pricingDesc": GPT_TIERS}
        self.assertEqual(K.catalog_record_price(raw_row, {"size": "2K"})["credits"], 10.0)

    def test_spend_ledger_and_its_caps_stay_intact(self):
        """Skill 75's ledger still refuses an unknown price, honours the run ceiling and converts exactly."""
        import importlib.util
        path = os.path.abspath(os.path.join(SKILL, "..", "75-drama-song-ad-factory", "scripts", "core",
                                            "spend_ledger.py"))
        if not os.path.isfile(path):
            self.skipTest("Skill 75 spend ledger not beside Skill 74 in this checkout")
        spec = importlib.util.spec_from_file_location("spend_ledger_k3", path)
        L = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(L)
        self.assertEqual(L.TOOL_VERSION, "1.2.0")
        db = os.path.join(self.tmp, "spend.db")
        self.assertEqual(L.init_run(db, "run-k3", 1000)["outcome"], "ok")
        unknown = L.can_spend(db, "run-k3", None)
        self.assertEqual((unknown["outcome"], unknown["reason_code"]), ("rejected", "UNKNOWN_PRICE"))
        self.assertEqual(L.can_spend(db, "run-k3", 260)["outcome"], "ok")
        over = L.can_spend(db, "run-k3", 1001)
        self.assertEqual((over["outcome"], over["reason_code"]), ("rejected", "BUDGET_EXCEEDED"))
        # exact integer conversion of the micro-credit quote (6 credits per image, 2 images = 12)
        quote = self.ok("6 credits per image", {"quantity": 2})
        micro = int(round(quote["credits_estimate"] * L.MICRO_PER_CREDIT))
        sub, residue = L.credits_to_subunits(micro, 1, 2)  # 0.5 USD cents per credit at $0.005: 12 credits = 6 cents
        self.assertEqual((sub, residue), (6, 0))


class Cli(Base):
    def cli(self, a, argv):
        out = io.StringIO()
        rc = K.main(argv, adapter=a, out=out)
        return rc, json.loads(out.getvalue())

    def test_quote_and_preflight_exact_flags(self):
        routes = [["GET", "/api/v1/models", [cat(five(PIXVERSE, M))]],
                  ["GET", "/chat/credit", [(200, {"code": 200, "data": 1000})]]]
        a, tr, c = self.adapter(routes)
        rc, r = self.cli(a, ["quote", "--model", M, "--size", "720P", "--length", "10", "--audio", "--json"])
        self.assertEqual((rc, r["state"], r["data"]["credits_estimate"], r["data"]["unit"]), (0, "success", 96.0, "per-second"))
        rc, r = self.cli(a, ["preflight", "--model", M, "--size", "720P", "--length", "10", "--no-audio", "--json"])
        self.assertEqual((rc, r["state"], r["data"]["required"], r["data"]["ok"]), (0, "validated", 93.6, True))
        req = os.path.join(self.tmp, "req.json")
        with open(req, "w") as f:
            json.dump({"mode": "fast", "size": "720P", "length": 5}, f)
        rc, r = self.cli(a, ["quote", "--model", M, "--request", req, "--json"])
        # pixverse has no mode tier, so the untagged tiers answer with the highest safe audio rate x 5 s
        self.assertEqual((r["state"], r["data"]["credits_estimate"]), ("success", 48.0))
        rc, r = self.cli(a, ["quote", "--model", M, "--size", "8K", "--length", "5", "--json"])
        self.assertEqual((rc, r["state"], r["error"]["code"]), (1, "fail", "price_tier_unknown"))
        # legacy price keeps every data key and adds the age/basis keys
        rc, r = self.cli(a, ["price", "--model", M, "--units", "2", "--json"])
        d = r["data"]
        for k in ("pricing_desc", "credits_min", "credits_max", "unit", "units", "credits_estimate",
                  "preflight_required", "preflight_multiplier", "price_source", "price_basis", "price_stale",
                  "price_age_seconds", "price_age_limit_seconds"):
            self.assertIn(k, d)
        self.assertEqual((d["credits_estimate"], d["price_basis"], d["price_stale"]), (18.4 * 2, "highest_tier", False))


class LiveShapes(Base):
    def test_every_live_pricing_text_parses_or_refuses_cleanly(self):
        """Every distinct pricingDesc in the committed live registry: supported units parse, megapixel/USD-only
        are refused, and nothing crashes or silently becomes a guessed per-job price."""
        with open(os.path.join(SKILL, "references", "kie-model-registry.json")) as f:
            reg = json.load(f)
        texts = {}
        for m in reg["models"]:
            raw = (m.get("pricing") or {}).get("raw")
            if raw:
                texts.setdefault(raw, m["id"])
        allowed = set(K.PRICE_UNITS) | set(K._UNKNOWN_PRICE_UNITS)
        refused = []
        for raw, mid in texts.items():
            spec = K.parse_price_entries(raw)
            for e in spec["entries"]:
                self.assertIn(e["unit"], allowed, (mid, e["unit"]))
            if not spec["entries"]:
                q = K.quote_price(raw, {})
                self.assertFalse(q["ok"], mid)
                self.assertIn(q["code"], ("price_unavailable", "price_unit_unknown"), mid)
                refused.append(mid)
            elif any(e["unit"] in K._UNKNOWN_PRICE_UNITS for e in spec["entries"]):
                q = K.quote_price(raw, {})
                self.assertEqual((q["ok"], q["code"]), (False, "price_unit_unknown"), mid)
                refused.append(mid)
            else:
                units = {e["unit"] for e in spec["entries"]}
                q = K.quote_price(raw, {})
                if units & {"per-second", "per-1k-chars", "per-character", "per-1m-tokens"}:
                    # a rate per second/character/token needs a quantity: refuse, never assume one
                    self.assertEqual((q["ok"], q["code"]), (False, "price_request_incomplete"), (mid, q))
                else:
                    self.assertTrue(q["ok"], (mid, q["code"], q["reason"]))
                    self.assertGreaterEqual(q["credits"], 0.0, mid)
        self.assertTrue(refused, "megapixel and USD-only rows must be refused, not guessed")


if __name__ == "__main__":
    unittest.main()
