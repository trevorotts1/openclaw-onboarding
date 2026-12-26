"""K2 single live catalog (Skill 74).

One normalized catalog record per model; a dated saved copy with a TTL and its age; a locked, coalesced
refresh with bounded backoff; the last good copy shown with its age; retirement only after more than
one good read (a failed read, 429, missing schema or short list never retires a model); deterministic
dated snapshot files from the one source; and a no-spend what-changed report between two snapshots.
Fake transport only: no network, no key, no paid call.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from fakes import K, KEY, MODEL, fx, make, slurp

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import build_model_registry as B  # noqa: E402

T2I, I2I, T2V = ["Text to Image"], ["Image to Image"], ["Text to Video"]
HERE = os.path.dirname(os.path.abspath(__file__))


def cat(rows):
    return (200, {"code": 200, "data": {"total": len(rows), "models": [
        {"model": m, "title": m, "provider": "OpenAI", "taskType": tt, "pricingDesc": pr} for m, tt, pr in rows]}})


def schema(prompt_max=20000):
    doc = {"paths": {K.JOB_PATH: {"post": {"requestBody": {"content": {"application/json": {"schema": {
        "type": "object", "required": ["model", "input"], "properties": {"model": {"type": "string"}, "input": {
            "type": "object", "required": ["prompt"], "properties": {
                "prompt": {"type": "string", "maxLength": prompt_max},
                "resolution": {"type": "string", "enum": ["1K", "2K", "4K"]}}}}}}}}}}}}
    return (200, {"code": 200, "data": {"openapi": doc}})


def five(n=5):
    return [("m-%d" % i, T2I, "6 credits per image") for i in range(1, n + 1)]


def by_model(r):
    return {m["id"]: m for m in r["data"]["models"]}


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.empty_reg = os.path.join(self.tmp, "none.json")
        self._old = os.environ.get("KIE_POLICY_ROOT")
        os.environ["KIE_POLICY_ROOT"] = os.path.join(self.tmp, "skills")
        self.addCleanup(self._restore)

    def _restore(self):
        if self._old is None:
            os.environ.pop("KIE_POLICY_ROOT", None)
        else:
            os.environ["KIE_POLICY_ROOT"] = self._old

    def adapter(self, routes, env=None):
        e = {"KIE_LIVE_REGISTRY": self.empty_reg, "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills")}
        e.update(env or {})
        return make(self.tmp, routes, extra_env=e)


class CatalogRecord(Base):
    def test_normalized_record_has_every_field(self):
        a, tr, c = self.adapter([["GET", "/schema", [schema()]],
                                 ["GET", "/api/v1/models", [cat(five())]]])
        a.cmd_schema("m-1")  # so the normalized record can name endpoint, inputs, enums and limits
        r = a.cmd_catalog(model="m-1")
        self.assertEqual(r["state"], "success")
        rec = r["data"]["models"][0]
        self.assertEqual(rec["id"], "m-1")
        self.assertEqual(rec["capability"], T2I)
        self.assertEqual(rec["modality"], "image")
        self.assertEqual(rec["endpoint"], {"path": K.JOB_PATH, "method": "post", "envelope": "createTask"})
        self.assertEqual(rec["envelope"], "createTask")
        self.assertEqual(rec["required_inputs"], ["prompt"])
        self.assertEqual(rec["allowed_values"], {"resolution": ["1K", "2K", "4K"]})
        self.assertEqual(rec["limits"]["prompt"]["maxLength"], 20000)
        self.assertEqual(rec["price_units"], {"raw": "6 credits per image", "unit": "per-image",
                                              "credits_min": 6.0, "credits_max": 6.0, "credits_estimate": 6.0})
        self.assertEqual(rec["availability"], "listed")
        self.assertTrue(rec["fetched_at"].endswith("Z"))
        self.assertEqual(rec["schema_source"], "cache")
        d = r["data"]
        self.assertEqual((d["source"], d["ttl_seconds"], d["age_seconds"], d["stale"], d["count"]),
                         ("live", K.CATALOG_TTL, 0, False, 1))
        self.assertTrue(d["generated_at"].endswith("Z"))

    def test_discover_output_keys_unchanged(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five())]]])
        r = a.cmd_discover("image")
        self.assertEqual(set(r["data"]), {"total", "matched", "models"})
        self.assertEqual(set(r["data"]["models"][0]), {"model", "title", "provider", "taskType", "pricingDesc"})
        self.assertTrue(set(r) >= {"provider", "adapter", "adapter_mode", "backend", "model_id", "capability",
                                   "schema_source", "schema_fetched_at", "task_id", "state", "result_urls",
                                   "saved_paths", "credits_consumed", "warnings", "fallback_used", "raw_family",
                                   "error", "data"})

    def test_saved_copy_has_date_and_ttl(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five())]]])
        a.cmd_catalog()
        saved = json.loads(slurp(os.path.join(self.tmp, "cache", "catalog.json")))
        self.assertTrue(saved["generated_at"].endswith("Z"))
        self.assertEqual(saved["ttl_seconds"], K.CATALOG_TTL)
        self.assertEqual(saved["good_reads"], 1)
        self.assertEqual(len(saved["normalized"]), 5)
        # a dated snapshot was generated from the same one source
        snaps = sorted(os.listdir(os.path.join(self.tmp, "cache", "snapshots")))
        self.assertEqual(snaps, ["catalog-kie-%s.json" % saved["generated_at"][:10]])


class LastGoodAge(Base):
    def test_ttl_last_good_age_and_bounded_backoff(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five())]]])
        a.cmd_catalog()
        saved_before = slurp(os.path.join(self.tmp, "cache", "catalog.json"))
        c.t += K.CATALOG_TTL + 60
        tr.routes = [["GET", "/api/v1/models", [(200, {"code": 500, "msg": "down"})]]]
        r = a.cmd_catalog()
        self.assertEqual(r["state"], "success")
        self.assertEqual((r["data"]["source"], r["data"]["stale"]), ("last-good", True))
        self.assertGreaterEqual(r["data"]["age_seconds"], K.CATALOG_TTL + 60)
        self.assertEqual(r["data"]["last_refresh_error"]["code"], 500)
        self.assertEqual(r["data"]["count"], 5)
        self.assertTrue(any("last good copy" in w and "age" in w for w in r["warnings"]), r["warnings"])
        self.assertEqual(slurp(os.path.join(self.tmp, "cache", "catalog.json")), saved_before,
                         "the failed read never touches the saved copy")
        self.assertEqual(tr.n("GET", "/api/v1/models"), 2)
        # bounded backoff: a second call inside the window makes no network call
        r2 = a.cmd_catalog()
        self.assertEqual((r2["data"]["source"], tr.n("GET", "/api/v1/models")), ("last-good", 2))
        bo = json.loads(slurp(os.path.join(self.tmp, "cache", "catalog-backoff.json")))
        self.assertEqual((bo["failures"], bo["next_try_at"] - bo["last_failed_at"]), (1, K.BACKOFF_BASE))
        c.t = bo["next_try_at"] + 1
        r3 = a.cmd_catalog()
        self.assertEqual((r3["data"]["source"], tr.n("GET", "/api/v1/models")), ("last-good", 3))
        bo2 = json.loads(slurp(os.path.join(self.tmp, "cache", "catalog-backoff.json")))
        self.assertEqual(bo2["failures"], 2)
        self.assertEqual(bo2["next_try_at"] - bo2["last_failed_at"], min(K.BACKOFF_BASE * 2, K.BACKOFF_CAP))
        # once backoff clears and KIE answers again, the copy refreshes and the failure state clears
        tr.routes = [["GET", "/api/v1/models", [cat(five())]]]
        c.t = bo2["next_try_at"] + 1
        r4 = a.cmd_catalog()
        self.assertEqual((r4["data"]["source"], r4["data"]["good_reads"]), ("live", 2))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "cache", "catalog-backoff.json")))

    def test_health_reports_catalog_age_without_network(self):
        routes = [["GET", "/api/v1/models", [cat(five())]],
                  ["GET", "/chat/credit", [(200, {"code": 200, "data": 100})]]]
        a, tr, c = self.adapter(routes)
        a.cmd_catalog()
        c.t += 120
        h = a.cmd_health()
        self.assertEqual((h["data"]["catalog_stale"], h["data"]["catalog_age_seconds"], h["data"]["catalog_ttl_seconds"]),
                         (False, 120, K.CATALOG_TTL))
        self.assertTrue(h["data"]["catalog_generated_at"].endswith("Z"))


class RefreshLock(Base):
    def test_stale_lock_is_broken_and_refresh_runs(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five())]]])
        a.cmd_catalog()
        c.t += K.CATALOG_TTL + 1
        lock = os.path.join(self.tmp, "cache", "refresh.lock")
        with open(lock, "w") as f:
            json.dump({"pid": 999999, "token": "dead", "started_at": c.t - K.REFRESH_LOCK_TIMEOUT - 1}, f)
        tr.routes = [["GET", "/api/v1/models", [cat(five(6))]]]
        r = a.cmd_catalog()
        self.assertEqual((r["data"]["source"], r["data"]["count"]), ("live", 6))
        self.assertFalse(os.path.exists(lock))

    def test_waiter_coalesces_onto_the_in_flight_refresh(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five())]]])
        a.cmd_catalog()
        c.t += K.CATALOG_TTL + 1
        lock = os.path.join(self.tmp, "cache", "refresh.lock")
        with open(lock, "w") as f:
            json.dump({"pid": 999999, "token": "holder", "started_at": c.t}, f)
        b, btr, bc = make(self.tmp, [["GET", "/api/v1/models", [cat(five())]]],
                          extra_env={"KIE_LIVE_REGISTRY": self.empty_reg,
                                     "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills")}, clock=c)

        def other_process_finishes(_s):
            # the holder publishes the fresh copy and removes its lock while the waiter sleeps
            st = json.loads(slurp(os.path.join(self.tmp, "cache", "catalog.json")))
            st.update({"fetched_at": bc.now(), "generated_at": K.iso_utc(bc.now()), "good_reads": st["good_reads"] + 1,
                       "models": [{"model": "fresh-%d" % i, "title": "x", "provider": "OpenAI",
                                   "taskType": T2I, "pricingDesc": "6 credits per image"} for i in range(1, 4)],
                       "live_count": 3})
            st["normalized"] = b._normalize_rows(st["models"], st["fetched_at"])
            with open(os.path.join(self.tmp, "cache", "catalog.json"), "w") as f:
                json.dump(st, f)
            os.unlink(lock)
            bc.sleep(_s)

        b.sleep = other_process_finishes
        r = b.cmd_catalog()
        self.assertEqual((r["data"]["source"], r["data"]["count"]), ("cache", 3))
        self.assertEqual(btr.n("GET", "/api/v1/models"), 0, "the waiter coalesced instead of calling KIE again")

    def test_two_real_concurrent_refreshes_make_one_call_and_keep_a_valid_copy(self):
        cache = os.path.join(self.tmp, "cache")
        os.makedirs(cache)
        m = time.time() - K.CATALOG_TTL - 60
        stale = {"fetched_at": m, "generated_at": K.iso_utc(m), "ttl_seconds": K.CATALOG_TTL,
                 "models": [{"model": "new-%d" % i, "title": "x", "provider": "OpenAI", "taskType": T2I,
                             "pricingDesc": "6 credits per image"} for i in range(1, 6)]}
        with open(os.path.join(cache, "catalog.json"), "w") as f:
            json.dump(stale, f)
        calls, lock = [], threading.Lock()

        class Slow:
            def request(self, method, url, headers=None, body=None, timeout=60, guard=None):
                time.sleep(0.25)
                with lock:
                    calls.append((method, url))
                return 200, json.dumps({"code": 200, "data": {"total": 5, "models": [
                    {"model": "new-%d" % i, "title": "x", "provider": "OpenAI", "taskType": T2I,
                     "pricingDesc": "6 credits per image"} for i in range(1, 6)]}}).encode()

        def fresh_adapter():
            env = {"KIE_API_KEY": KEY, "KIE_LIVE_ADAPTER_MODE": "active", "HOME": self.tmp,
                   "KIE_LIVE_CACHE_DIR": cache, "KIE_LIVE_REGISTRY": self.empty_reg,
                   "KIE_PROMPT_POLICY_TEST_OFF": "1"}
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
        self.assertFalse(os.path.exists(os.path.join(cache, "refresh.lock")))


class Retirement(Base):
    def _state(self, a):
        return by_model(a.cmd_catalog())

    def test_failed_429_missing_schema_and_short_list_never_retire_only_two_good_reads(self):
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five())]]])
        a.cmd_catalog()
        snap = os.path.join(self.tmp, "cache", "catalog.json")

        def step(route):
            c.t += 7 * 3600
            tr.routes = list(route) + [["GET", "/api/v1/models", [cat(five())]]][:0]
            return a.cmd_catalog()

        # 429: three attempts, last good shown, nobody retired
        r = step([["GET", "/api/v1/models", [(200, {"code": 429, "msg": "slow"})]]])
        self.assertEqual(r["data"]["source"], "last-good")
        self.assertEqual(r["data"]["retired_ids"], [])
        self.assertTrue(all(m["availability"] == "listed" for m in r["data"]["models"]))
        # failed read
        r = step([["GET", "/api/v1/models", [(200, {"code": 500, "msg": "down"})]]])
        self.assertEqual((r["data"]["source"], r["data"]["retired_ids"]), ("last-good", []))
        # short list (1 of 5): never a catalog, never a retirement
        r = step([["GET", "/api/v1/models", [cat(five(1))]]])
        self.assertEqual((r["data"]["source"], r["data"]["count"], r["data"]["retired_ids"]), ("last-good", 5, []))
        self.assertTrue(any("last good copy" in w for w in r["warnings"]))
        # missing schema (openapi null) never retires the model
        tr.add("GET", "/schema", [(200, fx("schema_null.json"))])
        self.assertEqual(a.cmd_schema("m-5")["error"]["code"], "schema_not_synced")
        self.assertEqual(self._state(a)["m-5"]["availability"], "listed")
        # first good read without m-5: kept, marked unconfirmed_absent 1 (never retired on one read)
        r = step([["GET", "/api/v1/models", [cat(five(4))]]])
        self.assertEqual(r["data"]["source"], "live")
        rec = by_model(r)["m-5"]
        self.assertEqual((rec["availability"], rec["absent_good_reads"]), ("unconfirmed_absent", 1))
        self.assertEqual(r["data"]["retired_ids"], [])
        self.assertEqual(len(json.loads(slurp(snap))["models"]), 5)
        # a 429 in between changes nothing
        r = step([["GET", "/api/v1/models", [(200, {"code": 429, "msg": "slow"})]]])
        self.assertEqual(by_model(r)["m-5"]["absent_good_reads"], 1)
        self.assertEqual(r["data"]["retired_ids"], [])
        # second good read confirms the removal
        r = step([["GET", "/api/v1/models", [cat(five(4))]]])
        rec = by_model(r)["m-5"]
        self.assertEqual((r["data"]["source"], rec["availability"], rec["absent_good_reads"]),
                         ("live", "retired", 2))
        self.assertEqual(r["data"]["retired_ids"], ["m-5"])
        self.assertEqual(len(json.loads(slurp(snap))["models"]), 4)
        # it comes back: listed again, not retired
        r = step([["GET", "/api/v1/models", [cat(five(5))]]])
        self.assertEqual((by_model(r)["m-5"]["availability"], r["data"]["retired_ids"]), ("listed", []))


class Snapshots(Base):
    def test_dated_registry_snapshot_is_deterministic_from_the_one_source(self):
        def build(tag):
            a, tr, c = self.adapter([["GET", "/models/m-1/schema", [schema(1000)]],
                                     ["GET", "/api/v1/models", [cat([("m-1", T2I, "6 credits per image"),
                                                                      ("m-2", T2V, "9 credits per second")])]]])
            out = os.path.join(self.tmp, tag, "r.json")
            reg = B.build(ad=a, source="auto", out=out, now=lambda: 1_700_000_000.0, log=lambda *x: None)
            return out, reg, slurp(out), slurp(os.path.join(self.tmp, tag, "snapshots",
                                                           "kie-model-registry-%s.json" % reg["generated_at"][:10]))
        out1, reg1, raw1, snap1 = build("one")
        out2, reg2, raw2, snap2 = build("two")
        self.assertEqual(snap1, snap2, "same input -> byte-identical dated snapshot")
        date = reg1["generated_at"][:10]
        self.assertEqual(reg1["dated_snapshot"], "kie-model-registry-%s.json" % date)
        rows = {m["id"]: m for m in json.loads(snap1)["models"]}
        g = rows["m-1"]
        self.assertEqual((g["capability"], g["envelope"], g["endpoint"]["path"], g["required_inputs"],
                          g["allowed_values"], g["limits"]["prompt"]["maxLength"], g["price_units"]["unit"],
                          g["availability"]), (T2I, "createTask", K.JOB_PATH, ["prompt"],
                                               {"resolution": ["1K", "2K", "4K"]}, 1000, "per-image", "listed"))
        # legacy shape keys kept for the offline fallbacks (66/67/68, tests)
        for k in ("input_fields", "prompt_field", "pricing", "schema", "schema_paths", "taskType", "family"):
            self.assertIn(k, g)

    def test_catalog_snapshot_command_is_deterministic_and_dated(self):
        d1, d2 = os.path.join(self.tmp, "s1"), os.path.join(self.tmp, "s2")
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat(five(3))]]])
        b, btr, bc = self.adapter([["GET", "/api/v1/models", [cat(five(3))]]], env={"KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "cache2")})
        r1 = a.cmd_catalog(snapshot_dir=d1)
        r2 = b.cmd_catalog(snapshot_dir=d2)
        n1 = os.listdir(d1)
        self.assertEqual(len(n1), 1)
        self.assertRegex(n1[0], r"^catalog-kie-\d{4}-\d{2}-\d{2}\.json$")
        self.assertEqual(r1["data"]["snapshot_path"], os.path.join(d1, n1[0]))
        self.assertEqual(slurp(r1["data"]["snapshot_path"]), slurp(r2["data"]["snapshot_path"]))
        doc = json.loads(slurp(r1["data"]["snapshot_path"]))
        self.assertEqual([m["id"] for m in doc["models"]], ["m-1", "m-2", "m-3"])
        self.assertEqual(doc["counts"]["models"], 3)


class WhatChanged(Base):
    def _write(self, name, doc):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as f:
            json.dump(doc, f)
        return p

    def _row(self, mid, tt, raw, fields, req, availability="listed"):
        return {"id": mid, "taskType": tt, "pricing": {"raw": raw, "unit": K.parse_pricing(raw)["unit"]},
                "input_fields": fields, "required": req, "schema_paths": [{"path": K.JOB_PATH, "method": "post"}],
                "availability": availability}

    def test_what_changed_reads_snapshots_with_no_network(self):
        old = {"generated_at": "2026-12-20T00:00:00Z", "models": [
            self._row("img/a", T2I, "6 credits per image", {"prompt": {"type": "string", "maxLength": 1000},
                                                            "resolution": {"type": "string", "enum": ["1K"]}}, ["prompt"]),
            self._row("vid/b", T2V, "12 credits per second", {"prompt": {"type": "string", "maxLength": 2000}}, ["prompt"]),
            self._row("gone/d", T2I, "5 credits", {"prompt": {"type": "string", "maxLength": 500}}, ["prompt"]),
        ]}
        new = {"generated_at": "2026-12-25T00:00:00Z", "models": [
            self._row("img/a", T2I + I2I, "8 credits per image", {"prompt": {"type": "string", "maxLength": 2000},
                                                                  "resolution": {"type": "string", "enum": ["1K", "2K"]}},
                      ["prompt", "resolution"]),
            self._row("new/c", T2I, "4 credits per image", {"prompt": {"type": "string"}}, ["prompt"]),
            self._row("gone/d", T2I, "5 credits", {"prompt": {"type": "string", "maxLength": 500}}, ["prompt"],
                      availability="retired"),
        ]}
        p1, p2 = self._write("old.json", old), self._write("new.json", new)
        a, tr, c = self.adapter([])
        r = a.cmd_what_changed(p1, p2)
        self.assertEqual(r["state"], "success")
        d = r["data"]
        self.assertEqual(tr.calls, [], "no network needed for the diff")
        self.assertEqual((d["network_used"], d["spend_credits"], d["changed"]), (False, 0, True))
        self.assertEqual((d["added"], d["removed"]), (["new/c"], ["vid/b"]))
        self.assertEqual([x["id"] for x in d["price_changes"]], ["img/a"])
        self.assertEqual((d["price_changes"][0]["old"]["credits_max"], d["price_changes"][0]["new"]["credits_max"]),
                         (6.0, 8.0))
        self.assertEqual([x["id"] for x in d["capability_changes"]], ["img/a"])
        self.assertEqual([x["id"] for x in d["schema_changes"]], ["img/a"])
        sc = d["schema_changes"][0]
        self.assertEqual(sorted(sc["fields"]["changed"]), ["prompt", "resolution"])
        self.assertIn("required_inputs", sc["changed"])
        self.assertEqual(d["availability_changes"], [{"id": "gone/d", "old": "listed", "new": "retired"}])
        # same file twice: nothing changed
        same = a.cmd_what_changed(p1, p1)["data"]
        self.assertEqual((same["changed"], same["added"], same["removed"]), (False, [], []))

    def test_what_changed_on_the_committed_registry_and_cli(self):
        reg = os.path.join(HERE, "..", "references", "kie-model-registry.json")
        count = len(json.loads(slurp(reg))["models"])
        a, tr, c = self.adapter([])
        out = io.StringIO()
        rc = K.main(["what-changed", "--old", reg, "--new", reg, "--json"], adapter=a, out=out)
        r = json.loads(out.getvalue())
        self.assertEqual((rc, r["state"], r["data"]["changed"], r["data"]["old_count"]), (0, "success", False, count))
        self.assertEqual(tr.calls, [])
        bad = a.cmd_what_changed(os.path.join(self.tmp, "missing.json"), reg)
        self.assertEqual(bad["error"]["code"], "bad_snapshot")


class PriceUnits(Base):
    def test_price_unit_parsing_unchanged_and_catalog_carries_the_unit(self):
        from real_pricing import REAL
        for mid, unit, raw in REAL:
            self.assertEqual(K.parse_pricing(raw)["unit"], unit, mid)
        cases = [("a", "6 credits per image", "per-image"), ("b", "27 credits per second", "per-second"),
                 ("c", "6 credits per 1,000 characters", "per-1k-chars"),
                 ("d", "Input 100 credits / 1M tokens, Output 700 credits / 1M tokens", "per-1m-tokens"),
                 ("e", "12 credits", "per-job"), ("f", "A 5-second video costs 160 credits", "per-job")]
        a, tr, c = self.adapter([["GET", "/api/v1/models", [cat([(m, T2V, raw) for m, raw, _ in cases])]]])
        recs = by_model(a.cmd_catalog())
        for mid, _, unit in cases:
            self.assertEqual(recs[mid]["price_units"]["unit"], unit, mid)
        self.assertEqual(K.SCALING_UNITS, ("per-second", "per-1k-chars", "per-image", "per-1m-tokens"))
        self.assertEqual(K.preflight_amount(K.estimate_credits(K.parse_pricing("27 credits per second"), 10)), 351.0)


class RefreshScript(Base):
    def _run(self, extra_env):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.tmp,
               "KIE_LIVE_CACHE_DIR": os.path.join(self.tmp, "scriptcache"), "KIE_LIVE_ADAPTER_MODE": "off",
               "KIE_LIVE_REGISTRY": self.empty_reg, "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills"),
               "KIE_PROMPT_POLICY_TEST_OFF": "1"}
        env.update(extra_env)
        return subprocess.run(["bash", os.path.join(HERE, "..", "scripts", "refresh_catalog.sh")],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                              timeout=60)

    def test_no_key_by_name_never_reads_live_and_prints_no_value(self):
        p = subprocess.run(["bash", "-n", os.path.join(HERE, "..", "scripts", "refresh_catalog.sh")],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self._run({"OPENCLAW_SECRETS_ENV": os.path.join(self.tmp, "no-such.env")})
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("NOT-SET", p.stderr)
        self.assertNotIn("SET (live", p.stderr)
        doc = json.loads(p.stdout)
        self.assertEqual(doc["error"]["code"], "no_key")

    def test_key_name_present_runs_live_read_only_through_localhost_fake_and_never_prints_it(self):
        import http.server
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                body = json.dumps({"code": 200, "data": {"total": 1, "models": [
                    {"model": "m-1", "title": "x", "provider": "OpenAI", "taskType": T2I,
                     "pricingDesc": "6 credits per image"}]}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        secret = "fake-script-key-SENTINEL-987654"
        envfile = os.path.join(self.tmp, "fake.env")
        with open(envfile, "w") as f:
            f.write("KIE_API_KEY=%s\n" % secret)
        p = self._run({"OPENCLAW_SECRETS_ENV": envfile,
                       "KIE_LIVE_API_BASE": "http://127.0.0.1:%d" % srv.server_port})
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.assertIn("SET", p.stderr)
        self.assertNotIn(secret, p.stdout + p.stderr)
        doc = json.loads(p.stdout)
        self.assertEqual((doc["state"], doc["data"]["source"], doc["data"]["count"]), ("success", "live", 1))
        self.assertEqual([s[0] for s in seen], ["/api/v1/models"])
        self.assertEqual(seen[0][1], "Bearer " + secret)
        # the same run wrote the dated snapshot copy from that one live read
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "scriptcache", "snapshots")))


if __name__ == "__main__":
    unittest.main()
