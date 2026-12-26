"""K7 proof tests (Skill 74 + consumers).

One named test per proof statement in KIE-ORDERS K7 / the K7 task:
  1 new model appears with no code change
  2 chosen model wins, missing pinned model = clear error, no substitute
  3 GPT Image promotion recorded
  4 schema change honoured, bad request stopped before sending
  5 missing spec, outage, old copy, 429, retirement, broken list told apart
  6 two refreshes at once do not damage the saved copy
  7 every price unit computed right; price change reaches consumers
  8 no price, low balance, over cap or key problem = no paid request
  9 timeout after sending keeps the task and never resends

Every test uses a fake transport or a fake Skill 74 CLI in a temp dir: no network,
no key, no paid call. Existing K2-K5 tests are named beside these in K7-PROOF.md.
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from fakes import K, KEY, MODEL, fx, make, slurp

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(SKILL, ".."))
T2I, I2I, T2V, TTS = ["Text to Image"], ["Image to Image"], ["Text to Video"], ["Text to Speech"]

def cat_rows(rows):
    return (200, {"code": 200, "data": {"total": len(rows), "models": rows}})

def raw_row(mid, title, tt, price):
    return {"model": mid, "title": title, "provider": "x", "taskType": tt, "pricingDesc": price}

def five(price="6 credits per image"):
    return [raw_row("m-%d" % i, "m-%d" % i, T2I, price) for i in range(1, 6)]

def create_schema(props, required=None, path=None):
    path = path or K.JOB_PATH
    inp = {"type": "object", "properties": dict(props)}
    if required is not None:
        inp["required"] = list(required)
    sch = {"type": "object", "required": ["model", "input"],
           "properties": {"model": {"type": "string"}, "input": inp}}
    doc = {"openapi": "3.1.0", "paths": {path: {"post": {"requestBody": {"content": {
        "application/json": {"schema": sch}}}}}}}
    return {"code": 200, "data": {"model": "spec", "openapi": doc}}

def info(state, **kw):
    d = {"taskId": "T1", "model": MODEL, "state": state}
    d.update(kw)
    return (200, {"code": 200, "data": d})

class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.empty_reg = os.path.join(self.tmp, "none.json")

    def adapter(self, routes, env=None, mode="active", clock=None):
        e = {"KIE_LIVE_REGISTRY": self.empty_reg, "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills"),
             "KIE_LIVE_MIN_SPACING": "0"}
        e.update(env or {})
        return make(self.tmp, routes, mode=mode, extra_env=e, clock=clock)

    def consumer_env(self, cache):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.tmp,
                "KIE_LIVE_ADAPTER_PATH": os.path.join(SKILL, "scripts", "kie_live_adapter.py"),
                "KIE_LIVE_CACHE_DIR": cache, "KIE_LIVE_REGISTRY": self.empty_reg,
                "KIE_LIVE_ADAPTER_MODE": "shadow", "KIE_PROMPT_POLICY_TEST_OFF": "1",
                "KIE_LIVE_MIN_SPACING": "0", "PYTHONDONTWRITEBYTECODE": "1"}

    def run_consumer(self, skill, script, args, cache):
        p = subprocess.run([sys.executable, os.path.join(REPO, skill, "scripts", script)] + args,
                           env=self.consumer_env(cache), capture_output=True, text=True, timeout=60)
        return p

class RealClock:
    def now(self):
        return time.time()

    def sleep(self, _s):
        pass

class Proof1NewModel(Base):
    """1. new model appears with no code change."""

    def new_model_world(self):
        rows = [
            raw_row("newvendor/image-new-9", "Brand New Image 9", T2I, "5 credits per image"),
            raw_row("newvendor/video-new-9", "Brand New Video 9", T2V, "8 credits per second"),
            raw_row("newvendor/voice-new-9", "Brand New Voice 9", TTS, "6 credits per 1,000 characters"),
            raw_row("m/filler-1", "f", T2I, "6 credits per image"),
            raw_row("m/filler-2", "f", T2V, "6 credits per second"),
        ]
        routes = [
            ["GET", "voice-new-9/schema", [(200, create_schema({"text": {"type": "string", "maxLength": 20000}}, ["text"]))]],
            ["GET", "/schema", [(200, create_schema({"prompt": {"type": "string", "maxLength": 20000}}, ["prompt"]))]],
            ["GET", "/api/v1/models", [cat_rows(rows)]],
        ]
        a, tr, c = self.adapter(routes, clock=RealClock())
        for mid in ("newvendor/image-new-9", "newvendor/video-new-9", "newvendor/voice-new-9"):
            self.assertEqual(a.cmd_schema(mid)["state"], "success", mid)
        r = a.cmd_catalog()
        self.assertEqual((r["state"], r["data"]["source"], r["data"]["count"]), ("success", "live", 5))
        return a, tr, rows

    def test_k7_proof_1_new_model_appears_with_no_code_change(self):
        a, tr, rows = self.new_model_world()
        # the new ids are in the fake KIE list answer only - nowhere in code or tables
        for rel in ("66-kie-image/models.json", "67-kie-video/models.json",
                    "74-kie-live-adapter/references/kie-model-registry.json"):
            text = slurp(os.path.join(REPO, rel))
            self.assertNotIn("newvendor/image-new-9", text, rel)
            self.assertNotIn("newvendor/video-new-9", text, rel)
            self.assertNotIn("newvendor/voice-new-9", text, rel)
        p = self.run_consumer("66-kie-image", "select_image_model.py",
                              ["use newvendor/image-new-9 for a poster", "--json"], a.cache)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["selected_model_id"], "newvendor/image-new-9")
        p = self.run_consumer("67-kie-video", "select_video_model.py",
                              ["use newvendor/video-new-9 for a city flyover", "--json"], a.cache)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["selected_model_id"], "newvendor/video-new-9")
        pf = os.path.join(self.tmp, "tts.json")
        with open(pf, "w") as f:
            json.dump({"model": "newvendor/voice-new-9", "input": {"text": "hello"}}, f)
        p = self.run_consumer("68-kie-audio", "validate_audio_request.py",
                              ["--domain", "tts", "--payload", pf], a.cache)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("validated by Skill 74", p.stdout)
        self.assertIn("VALIDATION PASSED", p.stdout)
        # no default moved because a new model is listed
        p = self.run_consumer("66-kie-image", "select_image_model.py",
                              ["general product photography request", "--json"], a.cache)
        self.assertEqual(json.loads(p.stdout)["selected_model_id"], "gpt-image-2-6/sunburst-text-to-image")
        p = self.run_consumer("67-kie-video", "select_video_model.py",
                              ["a quiet river at sunrise", "--json"], a.cache)
        self.assertEqual(json.loads(p.stdout)["selected_model_id"], "wan/3-0-video")

class Proof2PinsAndSubstitutes(Base):
    """2. chosen model wins, missing pinned model = clear error, no substitute."""

    def test_k7_proof_2_chosen_model_wins_and_missing_pinned_model_refused(self):
        chosen = "vendor/chosen-x"
        pin = "vendor/pinned-missing"
        rows = [raw_row(chosen, "Chosen X", T2I, "5 credits per image"),
                raw_row("gpt-image-2-6/sunburst-text-to-image", "GPT Image", T2I, "6 credits per image")]
        routes = [
            ["GET", "chosen-x/schema", [(200, create_schema({"prompt": {"type": "string", "maxLength": 100}}, ["prompt"]))]],
            ["GET", "pinned-missing/schema", [(200, {"code": 404, "msg": "no such model: %s" % pin})]],
            ["GET", "/api/v1/models", [cat_rows(rows)]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T1"}})]],
        ]
        a, tr, c = self.adapter(routes)
        self.assertEqual(a.cmd_catalog()["state"], "success")
        r = a.cmd_submit({"model": chosen, "input": {"prompt": "x"}})
        self.assertEqual((r["state"], r["task_id"], r["model_id"]), ("queued", "T1", chosen))
        body = json.loads(next(x for x in tr.calls if x["method"] == "POST")["body"])
        self.assertEqual(body["model"], chosen)
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        # missing pinned model: clear named error, sends nothing, never substitutes
        r = a.cmd_submit({"model": pin, "input": {"prompt": "x"}})
        self.assertEqual((r["state"], r["model_id"]), ("fail", pin))
        self.assertEqual(r["error"]["code"], 404)
        self.assertIn(pin, r["error"]["msg"])
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1, "the missing pin sent nothing")
        self.assertEqual([json.loads(x["body"])["model"] for x in tr.calls if x["method"] == "POST"], [chosen])
        cat = a.cmd_catalog(model=pin)
        self.assertEqual((cat["state"], cat["error"]["code"]), ("fail", "model_not_found"))
        self.assertIn(pin, cat["error"]["msg"])
        q = a.cmd_quote(pin, {})
        self.assertEqual((q["state"], q["error"]["code"]), ("fail", "price_unavailable"))
        self.assertIn(pin, q["error"]["msg"])

    def test_k7_proof_2_unknown_explicit_slash_id_refused_in_66_and_67(self):
        rows = [raw_row("newvendor/image-new-9", "Brand New Image 9", T2I, "5 credits per image"),
                raw_row("newvendor/video-new-9", "Brand New Video 9", T2V, "8 credits per second")] + five()[0:3]
        routes = [["GET", "/schema", [(200, create_schema({"prompt": {"type": "string", "maxLength": 20000}}, ["prompt"]))]],
                  ["GET", "/api/v1/models", [cat_rows(rows)]]]
        a, tr, c = self.adapter(routes, clock=RealClock())
        self.assertEqual(a.cmd_catalog()["state"], "success")
        for skill, script, word in (("66-kie-image", "select_image_model.py", "poster"),
                                    ("67-kie-video", "select_video_model.py", "trailer")):
            p = self.run_consumer(skill, script, ["use ghost/never-heard-9 for a %s" % word, "--json"], a.cache)
            self.assertEqual(p.returncode, 1, (skill, p.stdout + p.stderr))
            got = json.loads(p.stdout)
            self.assertFalse(got["valid"], skill)
            self.assertIsNone(got["selected_model_id"], skill)
            self.assertIsNone(got["alternative"], skill)
            self.assertIn("ghost/never-heard-9", got["reason"], skill)
            self.assertTrue(any("no model substituted" in n for n in got["notes"]), (skill, got["notes"]))

class Proof3Promotion(Base):
    """3. GPT Image promotion recorded."""

    def test_k7_proof_3_gpt_image_promotion_recorded_only_latest_family(self):
        G25S, G25S_I = "gpt-image-2-6/sunburst-text-to-image", "gpt-image-2-6/sunburst-image-to-image"
        G3S, G3S_I = "gpt-image-3-sunburst-text-to-image", "gpt-image-3-sunburst-image-to-image"
        G3F, G3F_I = "gpt-image-3-flare-text-to-image", "gpt-image-3-flare-image-to-image"
        rows = [raw_row(G25S, "2.6 Sunburst", T2I, "6 credits ($0.03) per image"),
                raw_row(G25S_I, "2.6 Sunburst", I2I, "6 credits ($0.03) per image"),
                raw_row(G3S, "3 Sunburst", T2I, "7 credits ($0.035) per image"),
                raw_row(G3S_I, "3 Sunburst", I2I, "7 credits ($0.035) per image"),
                raw_row(G3F, "3 Flare", T2I, "3 credits ($0.015) per image"),
                raw_row(G3F_I, "3 Flare", I2I, "3 credits ($0.015) per image")]
        routes = [["GET", "/schema", [(200, create_schema({"prompt": {"type": "string", "maxLength": 20000}}, ["prompt"]))]],
                  ["GET", "/api/v1/models", [cat_rows(rows)]]]
        a, tr, c = self.adapter(routes)
        r = a.cmd_latest_family("gpt-image")
        self.assertEqual(r["state"], "success", r.get("error"))
        d = r["data"]
        self.assertEqual((d["default"], d["routes"]["Image to Image"], d["variant"], d["changed"],
                          d["previous_default"]), (G3S, G3S_I, "sunburst", True, G25S))
        self.assertTrue(any("DEFAULT CHANGED" in w for w in r["warnings"]), r["warnings"])
        rd = os.path.join(self.tmp, "cache", "receipts")
        promos = sorted(os.listdir(os.path.join(rd, "promotions")))
        self.assertEqual(len(promos), 1)
        promo = json.loads(slurp(os.path.join(rd, "promotions", promos[0])))
        self.assertEqual((promo["family"], promo["previous"], promo["current"], promo["chosen_by"]),
                         ("gpt-image", G25S, G3S, "variant-match"))
        self.assertEqual(promo["routes"], {"Text to Image": G3S, "Image to Image": G3S_I})
        self.assertNotIn("flare", json.dumps(promo))
        lines = "".join(slurp(os.path.join(rd, f)) for f in sorted(os.listdir(rd)) if f.endswith(".jsonl"))
        self.assertIn('"event": "default_promotion"', lines)
        self.assertIn(G3S, lines)
        # only latest-family records a promotion: the default-price / default_model reads never write one
        a.default_model("gpt-image")
        a.cmd_default_price("gpt-image", quality="medium")
        self.assertEqual(os.listdir(os.path.join(rd, "promotions")), promos)
        state = json.loads(slurp(os.path.join(self.tmp, "cache", "promotion-state.json")))
        self.assertEqual(state["gpt-image"]["routes"], {"Text to Image": G3S, "Image to Image": G3S_I})
        # the approved Sunburst rule never promotes a non-Sunburst variant to the fleet default
        self.assertEqual(a.default_model("gpt-image"), G3S)
        self.assertNotIn("flare", a.default_model("gpt-image"))
        self.assertNotIn("flare", a.default_model("gpt-image", edit=True))

class Proof4SchemaChange(Base):
    """4. schema change honoured, bad request stopped before sending."""

    def test_k7_proof_4_schema_change_honoured_and_bad_request_stopped_before_sending(self):
        spec = "spec/changing"
        v1 = create_schema({"prompt": {"type": "string", "maxLength": 100},
                            "resolution": {"type": "string", "enum": ["1K", "2K"]}}, ["prompt", "resolution"])
        routes = [["GET", "/schema", [(200, v1)]],
                  ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T1"}})]],
                  ["GET", "/api/v1/models", [cat_rows([raw_row(spec, spec, T2I, "6 credits per image")] + five()[0:4])]]]
        a, tr, c = self.adapter(routes)
        old = {"prompt": "hi", "resolution": "1K"}
        self.assertEqual(a.cmd_validate(spec, old)["state"], "validated")
        # the live spec changes: enum narrowed, maxLength shortened, a new required field
        c.t += K.SCHEMA_TTL + 1
        v2 = create_schema({"prompt": {"type": "string", "maxLength": 5},
                            "resolution": {"type": "string", "enum": ["2K"]},
                            "aspect_ratio": {"type": "string", "enum": ["1:1", "16:9"]}},
                           ["prompt", "resolution", "aspect_ratio"])
        tr.routes[0] = ["GET", "/schema", [(200, v2)]]
        r = a.cmd_validate(spec, old)
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"))
        self.assertTrue(any("enum" in e and "1K" in e for e in r["data"]["errors"]), r["data"]["errors"])
        r = a.cmd_validate(spec, {"prompt": "hi", "resolution": "2K"})
        self.assertTrue(any("missing required field 'aspect_ratio'" in e for e in r["data"]["errors"]), r["data"]["errors"])
        r = a.cmd_validate(spec, {"prompt": "toolong", "resolution": "2K", "aspect_ratio": "1:1"})
        self.assertTrue(any("maxLength 5" in e for e in r["data"]["errors"]), r["data"]["errors"])
        sub = a.cmd_submit({"model": spec, "input": old})
        self.assertEqual((sub["state"], sub["error"]["code"]), ("fail", "validation_failed"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0, "a bad request is stopped before sending")
        ok = {"prompt": "ok", "resolution": "2K", "aspect_ratio": "1:1"}
        sub = a.cmd_submit({"model": spec, "input": ok})
        self.assertEqual((sub["state"], sub["task_id"]), ("queued", "T1"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)

class Proof5SixStates(Base):
    """5. missing spec, outage, old copy, 429, retirement, broken list told apart."""

    def test_k7_proof_5_six_states_told_apart_and_broken_list_never_retires(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat_rows(five())]]])
        self.assertEqual(a.cmd_catalog()["data"]["source"], "live")
        snap = os.path.join(self.tmp, "cache", "catalog.json")
        before = slurp(snap)
        codes = set()

        def stale():
            c.t += 7 * 3600

        def step(route):
            stale()
            tr.routes = list(route)
            return a.cmd_catalog()

        # (a) missing spec is told apart and names the gap
        tr.add("GET", "/schema", [(200, fx("schema_null.json"))])
        ms = a.cmd_schema("m-5")
        self.assertEqual((ms["state"], ms["error"]["code"]), ("fail", "schema_not_synced"))
        self.assertIn("KIE live spec is missing", ms["error"]["msg"])
        codes.add("schema_not_synced")

        # (b) outage: last good copy shown, nobody retired
        r = step([["GET", "/api/v1/models", [(200, {"code": 500, "msg": "down"})]]])
        self.assertEqual((r["data"]["source"], r["data"]["last_refresh_error"]["code"]), ("last-good", 500))
        self.assertEqual(r["data"]["retired_ids"], [])
        codes.add(r["data"]["last_refresh_error"]["code"])

        # (c) old copy: last good shown with its age and a warning
        self.assertTrue(r["data"]["stale"])
        self.assertGreaterEqual(r["data"]["age_seconds"], K.CATALOG_TTL)
        self.assertTrue(any("last good copy" in w and "age" in w for w in r["warnings"]), r["warnings"])
        self.assertEqual(slurp(snap), before, "a failed read never replaces the saved copy")

        # (d) 429: retried, backed off, last good shown, nobody retired
        before_429 = tr.n("GET", "/api/v1/models")
        r = step([["GET", "/api/v1/models", [(200, {"code": 429, "msg": "slow"})]]])
        self.assertEqual((r["data"]["source"], r["data"]["last_refresh_error"]["code"]), ("last-good", 429))
        self.assertEqual(tr.n("GET", "/api/v1/models") - before_429, 3, "429 retried twice")
        self.assertEqual(r["data"]["retired_ids"], [])
        codes.add(r["data"]["last_refresh_error"]["code"])
        bo = json.loads(slurp(os.path.join(self.tmp, "cache", "catalog-backoff.json")))
        self.assertGreater(bo["next_try_at"], bo["last_failed_at"])

        # (e) broken list: told apart from short_list, never retires (even twice in a row)
        broken_variants = [
            [{"broken": 1}] * 5,
            ["not-a-dict"] * 5,
            [{"model": 5, "title": "x"}] * 5,
            [{"model": ""}] * 5,
            five()[0:1] + [{"broken": 1}] * 4,
            [five()[0]] * 5,  # duplicate ids
            "not-a-list",
        ]
        for i, rows in enumerate(broken_variants):
            r = step([["GET", "/api/v1/models", [(200, {"code": 200, "data": {"models": rows}})]]])
            self.assertEqual(r["state"], "success", (i, r))
            self.assertEqual(r["data"]["source"], "last-good", (i, rows))
            err = r["data"]["last_refresh_error"]
            self.assertEqual(err["code"], "broken_list", (i, err))
            self.assertIn("broken list", err["msg"])
            self.assertEqual((r["data"]["count"], r["data"]["retired_ids"], r["data"]["absent_ids"]), (5, [], []), i)
            self.assertEqual(slurp(snap), before, "a broken list never replaces the saved copy")
            codes.add(err["code"])

        # (f) short list is its own state, distinct from broken_list
        r = step([["GET", "/api/v1/models", [cat_rows(five()[0:1])]]])
        self.assertEqual((r["data"]["source"], r["data"]["last_refresh_error"]["code"]), ("last-good", "short_list"))
        self.assertEqual(r["data"]["retired_ids"], [])
        codes.add(r["data"]["last_refresh_error"]["code"])

        self.assertEqual(codes, {"schema_not_synced", 500, 429, "broken_list", "short_list"})

        # (g) retirement: only a second good read retires; the first only marks unconfirmed_absent
        missing_one = five()[0:4]
        r = step([["GET", "/api/v1/models", [cat_rows(missing_one)]]])
        self.assertEqual((r["data"]["source"], r["data"]["retired_ids"]), ("live", []))
        self.assertEqual(r["data"]["absent_ids"], ["m-5"])
        rec = {m["id"]: m for m in r["data"]["models"]}["m-5"]
        self.assertEqual((rec["availability"], rec["absent_good_reads"]), ("unconfirmed_absent", 1))
        r = step([["GET", "/api/v1/models", [cat_rows(missing_one)]]])
        self.assertEqual((r["data"]["source"], r["data"]["retired_ids"]), ("live", ["m-5"]))
        rec = {m["id"]: m for m in r["data"]["models"]}["m-5"]
        self.assertEqual((rec["availability"], rec["absent_good_reads"]), ("retired", 2))

class Proof6Concurrency(Base):
    """6. two refreshes at once do not damage the saved copy."""

    def test_k7_proof_6_two_refreshes_at_once_do_not_damage_the_saved_copy(self):
        cache = os.path.join(self.tmp, "cache")
        os.makedirs(cache)
        m = time.time() - K.CATALOG_TTL - 60
        stale = {"fetched_at": m, "generated_at": K.iso_utc(m), "ttl_seconds": K.CATALOG_TTL,
                 "models": [raw_row("new-%d" % i, "x", T2I, "6 credits per image") for i in range(1, 6)]}
        with open(os.path.join(cache, "catalog.json"), "w") as f:
            json.dump(stale, f)
        calls, lock = [], threading.Lock()

        class Slow:
            def request(self, method, url, headers=None, body=None, timeout=60, guard=None):
                time.sleep(0.25)
                with lock:
                    calls.append((method, url))
                return 200, json.dumps({"code": 200, "data": {"total": 5, "models": [
                    raw_row("new-%d" % i, "x", T2I, "6 credits per image") for i in range(1, 6)]}}).encode()

        def fresh_adapter():
            env = {"KIE_API_KEY": KEY, "KIE_LIVE_ADAPTER_MODE": "active", "HOME": self.tmp,
                   "KIE_LIVE_CACHE_DIR": cache, "KIE_LIVE_REGISTRY": self.empty_reg,
                   "KIE_PROMPT_POLICY_TEST_OFF": "1", "KIE_LIVE_MIN_SPACING": "0"}
            return K.Adapter(env=env, transport=Slow())

        out, barrier = [None, None], threading.Barrier(2)

        def run(i):
            a = fresh_adapter()
            barrier.wait()
            out[i] = a.cmd_catalog()

        ts = [threading.Thread(target=run, args=(i,)) for i in (0, 1)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertTrue(all(r and r["state"] == "success" for r in out), out)
        self.assertEqual(len(calls), 1, "two concurrent refreshes coalesced into one KIE read")
        saved = json.loads(slurp(os.path.join(cache, "catalog.json")))
        self.assertEqual(len(saved["models"]), 5)
        self.assertEqual(saved["good_reads"], 2)
        self.assertEqual(sorted(r["data"]["source"] for r in out), ["cache", "live"])
        self.assertFalse(os.path.exists(os.path.join(cache, "refresh.lock")))

class Proof7Prices(Base):
    """7. every price unit computed right; price change reaches consumers."""

    def test_k7_proof_7_every_price_unit_computed_right(self):
        from test_price_engine_k3 import (WAN30, TOKEN_TEXT, QUALITY_TEXT, GPT_TIERS, QUANTITY_TIERS)
        cases = [
            ("12 credits per request", {"quantity": 2}, 24.0, "per-job"),
            ("5 credits per image", {"quantity": 3}, 15.0, "per-image"),
            ("27 credits per second", {"length": 10}, 270.0, "per-second"),
            (WAN30, {"size": "480P", "output_length": 5, "input_length": 5}, 80.0, "per-second"),
            ("6 credits per 1,000 characters", {"characters": 2500}, 18.0, "per-1k-chars"),
            ("5 credits per character", {"characters": 12}, 60.0, "per-character"),
            (TOKEN_TEXT, {"input_tokens": 1_000_000, "output_tokens": 500_000}, 4140.0, "per-1m-tokens"),
            (QUALITY_TEXT, {"quality": "medium"}, 4.0, "per-image"),
            (QUALITY_TEXT, {"quality": "high"}, 22.0, "per-image"),
            ("A 5-second video costs 160 credits ($0.80), and a 10-second video costs 320 credits ($1.60).",
             {"length": 10}, 320.0, "per-job"),
            (GPT_TIERS, {"size": "4K", "quantity": 2}, 32.0, "per-job"),
            (QUANTITY_TIERS, {"quantity": 5}, 20.0, "per-image"),
        ]
        for text, req, credits, unit in cases:
            q = K.quote_price(text, req)
            self.assertTrue(q["ok"], (text, req, q))
            self.assertEqual((q["credits"], q["unit"]), (credits, unit), (text, req))

    def test_k7_proof_7_price_change_reaches_consumer_quote_and_refusal(self):
        path = os.path.join(REPO, "83-black-friday-launcher", "launcher_core", "image_plan.py")
        if not os.path.isfile(path):
            self.skipTest("Skill 83 image_plan not beside Skill 74 in this checkout")
        spec = importlib.util.spec_from_file_location("k7_image_plan", path)
        IP = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(IP)
        mod = types.SimpleNamespace(KNOWN_DEFAULTS={})

        worlds = [0]

        def price_world(price_text, balance=100000):
            worlds[0] += 1
            rows = [raw_row("m/priced", "m/priced", T2I, price_text)] + five()[0:4]
            routes = [["GET", "/api/v1/models", [cat_rows(rows)]],
                      ["GET", "/chat/credit", [(200, {"code": 200, "data": balance})]]]
            return self.adapter(routes, env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "cache-w%d" % worlds[0])})[0]

        def quote_with(adapter):
            with mock.patch.object(IP, "_price_module", return_value=mod), \
                    mock.patch.object(IP, "_price_adapter", return_value=adapter):
                return IP.live_price("kie", "USD", model="m/priced")

        q1 = quote_with(price_world("6 credits ($0.03) per image"))
        self.assertEqual((q1["credits"], q1["per_picture_minor"]), (6.0, 3))
        a2 = price_world("10 credits ($0.05) per image")
        q2 = quote_with(a2)
        self.assertEqual((q2["credits"], q2["per_picture_minor"]), (10.0, 5))
        a_usd = price_world("Price ≈ $0.03 per image, depending on the image aspect ratio.")
        with mock.patch.object(IP, "_price_module", return_value=mod), \
                mock.patch.object(IP, "_price_adapter", return_value=a_usd):
            with self.assertRaises(IP.ImagePlanError) as ctx:
                IP.live_price("kie", "USD", model="m/priced")
        self.assertEqual(ctx.exception.code, "AF-LAUNCH-IMAGE-PLAN-PRICE")
        self.assertIn("nothing has been spent", str(ctx.exception))
        # a low balance at the new price is a refusal, not a paid run
        a_low = price_world("10 credits ($0.05) per image", balance=2)
        with mock.patch.object(IP, "_price_module", return_value=mod), \
                mock.patch.object(IP, "_price_adapter", return_value=a_low):
            pf = IP.preflight(q2, 1)
        self.assertEqual((pf["state"], pf["required"], pf["balance"], pf["shortfall"], pf["error"]),
                         ("insufficient_or_unknown", 13.0, 2, 11.0, "insufficient_credits"))

class Proof8NoPaidRequest(Base):
    """8. no price, low balance, over cap or key problem = no paid request."""

    def test_k7_proof_8_no_price_low_balance_over_cap_or_key_problem_no_paid_request(self):
        M = "m/priced"
        # no price: refused before any balance read and before any send
        no_price_rows = [raw_row(M, M, T2I, "Price ≈ $0.03 per image, depending on the image aspect ratio.")] + five()[0:4]
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat_rows(no_price_rows)]],
                                 ["GET", "/chat/credit", [(200, {"code": 200, "data": 999999})]]])
        q = a.cmd_quote(M, {})
        self.assertEqual((q["state"], q["error"]["code"]), ("fail", "price_unavailable"))
        self.assertIn("no paid request", q["error"]["msg"])
        pf = a.cmd_preflight(M, 1, request={})
        self.assertEqual((pf["state"], pf["error"]["code"]), ("fail", "price_unavailable"))
        self.assertEqual(tr.n("GET", "chat/credit"), 0, "no price is refused before the balance read")
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0)

        # low balance: 27 credits/s x 10 s x 1.30 = 351.0; 350.99 is short and sends nothing
        self.assertEqual((K.PREFLIGHT_MULT, K.preflight_amount(270)), (1.30, 351.0))
        rows = [raw_row(M, M, T2V, "27 credits per second")] + five()[0:4]
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat_rows(rows)]],
                                 ["GET", "/chat/credit", [(200, {"code": 200, "data": 350.99})]]],
                                env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "cache-low")})
        pf = a.cmd_preflight(M, 1, request={"length": 10})
        self.assertEqual((pf["state"], pf["error"]["code"], pf["data"]["required"], pf["data"]["shortfall"]),
                         ("fail", "insufficient_credits", 351.0, 0.01))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0)

        # over cap: the Skill 75 ledger refuses unknown price and over-ceiling, parks the run
        lp = os.path.abspath(os.path.join(SKILL, "..", "75-drama-song-ad-factory", "scripts", "core", "spend_ledger.py"))
        if not os.path.isfile(lp):
            self.skipTest("Skill 75 spend ledger not beside Skill 74 in this checkout")
        ls = importlib.util.spec_from_file_location("k7_spend_ledger", lp)
        L = importlib.util.module_from_spec(ls)
        ls.loader.exec_module(L)
        db = os.path.join(self.tmp, "spend.db")
        self.assertEqual(L.init_run(db, "run-k7", 1000)["outcome"], "ok")
        unk = L.can_spend(db, "run-k7", None)
        self.assertEqual((unk["outcome"], unk["reason_code"]), ("rejected", "UNKNOWN_PRICE"))
        over = L.can_spend(db, "run-k7", 1001)
        self.assertEqual((over["outcome"], over["reason_code"]), ("rejected", "BUDGET_EXCEEDED"))
        self.assertEqual(L.plan(db, "run-k7", "lk", "att-1", "d" * 64, estimated_cost=1001)["outcome"], "ok")
        res = L.reserve(db, "run-k7", "lk", "att-1")
        self.assertEqual((res["outcome"], res["reason_code"]), ("parked", "BUDGET_EXCEEDED"))
        self.assertEqual(L.summary(db, "run-k7")["evidence"]["run_status"], "parked")

        # key problem: no key and an invalid key both stop before any paid POST
        routes = [["GET", "/schema", [(200, create_schema({"prompt": {"type": "string", "maxLength": 100}}, ["prompt"]))]],
                  ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T1"}})]],
                  ["GET", "/api/v1/models", [cat_rows(five())]]]
        a, tr, c = self.adapter(routes, env={"KIE_API_KEY": ""})
        a.key = ""
        r = a.cmd_submit({"model": MODEL, "input": {"prompt": "x"}})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "no_key"))
        self.assertEqual(tr.calls, [])
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0)
        bad = [["GET", "/schema", [(200, {"code": 401, "msg": "invalid key"})]],
               ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T1"}})]],
               ["GET", "/api/v1/models", [cat_rows(five())]]]
        a, tr, c = self.adapter(bad, env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "cache-401")})
        r = a.cmd_submit({"model": MODEL, "input": {"prompt": "x"}})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", 401))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0)

class Proof9TimeoutKeepsTask(Base):
    """9. timeout after sending keeps the task and never resends."""

    def test_k7_proof_9_timeout_after_sending_keeps_task_and_never_resends(self):
        routes = [
            ["GET", "/schema", [(200, fx("schema_image.json"))]],
            ["GET", "/api/v1/models", [(200, fx("catalog.json"))]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T-KEEP"}})]],
            ["GET", "recordInfo", [info("generating", taskId="T-KEEP")]],
        ]
        a, tr, c = self.adapter(routes)
        r = a.cmd_run({"model": MODEL, "input": {"prompt": "x"}}, os.path.join(self.tmp, "out"), timeout=20)
        self.assertEqual((r["state"], r["task_id"], r["error"]["code"]), ("running", "T-KEEP", "timeout"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1, "one submit only")
        rd = os.path.join(self.tmp, "cache", "receipts")
        lines = "".join(slurp(os.path.join(rd, f)) for f in sorted(os.listdir(rd)) if f.endswith(".jsonl"))
        self.assertIn('"task_id": "T-KEEP"', lines)
        # the kept task id continues to a finished result with NO second submit
        tr.add("GET", "recordInfo", [info("success", taskId="T-KEEP", creditsConsumed=3,
                                          response={"resultUrls": ["https://x/a.png"]})])
        w = a.cmd_wait("T-KEEP", 300)
        self.assertEqual((w["state"], w["result_urls"], w["task_id"]), ("success", ["https://x/a.png"], "T-KEEP"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1, "reconcile never resends")
        # an ambiguous answer (network error on submit) is attempted once and never retried
        b, btr, bc = self.adapter(routes, env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "cache-amb")})
        orig = btr.request

        def boom(method, url, *x, **k):
            if method == "POST":
                btr.calls.append({"method": method, "url": url})
                raise K.KieError("network", "connection reset after send")
            return orig(method, url, *x, **k)
        btr.request = boom
        r = b.cmd_submit({"model": MODEL, "input": {"prompt": "x"}})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "network"))
        self.assertEqual(btr.n("POST", K.JOB_PATH), 1, "a network error after send is never retried")

if __name__ == "__main__":
    unittest.main()
