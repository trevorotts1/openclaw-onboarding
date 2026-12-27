"""K4 request checks (Skill 74).

Validation is driven by the K2 catalog record of the chosen model (from KIE's live spec):
required inputs, allowed values (enum), type (string/number/integer/boolean/array/object and
format uri = URL), range (minimum/maximum) and length (minLength/maxLength, minItems/maxItems),
plus oneOf branch rules. Where the spec is missing, the answer SAYS so and invents no field and
no rule: a model with no spec fails as missing spec; a field with no rule in the spec (or a field
not declared at all, or a limit stated only in prose) is named in `data.spec_gaps` and warnings.
Proven overrides (owner prompt cap over the vendor maxLength, word-for-word verbatim fields) still
win before any paid request; special (schema-declared) endpoints stay special; a valid request
passes to the (fake) submit step. Fake transport only: no network, no key, no paid call.
"""
import copy
import io
import json
import os
import sys
import tempfile
import unittest

from fakes import K, MODEL, make

T2I = ["Text to Image"]
SPEC = "spec/checks-model"
LOOSE = "spec/loose-model"
SYNC = "gemini-omni-audio"
TTS = "elevenlabs/text-to-speech-turbo-2-5"
SYNC_PATH = "/api/v1/omni/audio/create"


def create_schema(props, required=None, path=None):
    """A KIE-shaped OpenAPI submit schema: createTask wraps `input`, a special endpoint is the body."""
    path = path or K.JOB_PATH
    if path == K.JOB_PATH:
        inp = {"type": "object", "properties": dict(props)}
        if required is not None:
            inp["required"] = list(required)
        sch = {"type": "object", "required": ["model", "input"],
               "properties": {"model": {"type": "string"}, "callBackUrl": {"type": "string"}, "input": inp}}
    else:
        sch = {"type": "object", "properties": dict(props, model={"type": "string"})}
        if required is not None:
            sch["required"] = list(required)
    doc = {"openapi": "3.1.0", "paths": {path: {"post": {"requestBody": {"content": {
        "application/json": {"schema": sch}}}}}}}
    return (200, {"code": 200, "data": {"model": "spec", "openapi": doc}})


def cat(*rows):
    return (200, {"code": 200, "data": {"total": len(rows), "models": [
        {"model": m, "title": m, "provider": "OpenAI", "taskType": tt, "pricingDesc": pr}
        for m, tt, pr in rows]}})


def routes(model_id, spec, row=None, submit_path=None):
    row = row or (model_id, T2I, "6 credits per image")
    out = [
        ["GET", "/api/v1/models/%s/schema" % model_id, [spec]],
        ["GET", "/api/v1/models", [cat(row)]],
        ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "T1"}})]],
    ]
    if submit_path and submit_path != K.JOB_PATH:
        out.append(["POST", submit_path, [(200, {"code": 200, "data": {"url": "https://x/a.mp3"}})]])
    return out


CHECK_PROPS = {
    "prompt": {"type": "string", "minLength": 1, "maxLength": 100},
    "resolution": {"type": "string", "enum": ["1K", "2K"]},
    "seed": {"type": "integer", "minimum": 0, "maximum": 100},
    "ratio": {"type": "number", "minimum": 0, "maximum": 1},
    "flag": {"type": "boolean"},
    "tags": {"type": "array", "minItems": 1, "maxItems": 2, "items": {"type": "string", "maxLength": 5}},
    "image_url": {"type": "string", "format": "uri"},
    "meta": {"type": "object", "required": ["k"], "properties": {"k": {"type": "string", "maxLength": 3}}},
}
CHECK_REQUIRED = ["prompt", "resolution"]
VALID = {"prompt": "hi", "resolution": "1K"}
FULL = {"prompt": "hi", "resolution": "2K", "seed": 0, "ratio": 1.0, "flag": True,
        "tags": ["a", "bbbbb"], "image_url": "https://cdn.example/i.png", "meta": {"k": "abc"}}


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

    def adapter(self, route_list, env=None, mode="active"):
        e = {"KIE_LIVE_REGISTRY": self.empty_reg, "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills")}
        e.update(env or {})
        return make(self.tmp, route_list, mode=mode, extra_env=e)

    def cli(self, a, argv):
        out = io.StringIO()
        rc = K.main(argv, adapter=a, out=out)
        return rc, json.loads(out.getvalue())

    def checks(self, env=None):
        return self.adapter(routes(SPEC, create_schema(CHECK_PROPS, CHECK_REQUIRED)), env=env)


class RequiredAllowedTypeRangeLength(Base):
    def test_required_missing_is_named_and_refused_before_send(self):
        a, tr, c = self.checks()
        r = a.cmd_validate(SPEC, {"prompt": "hi"})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"))
        self.assertTrue(any("missing required field 'resolution'" in e for e in r["data"]["errors"]),
                        r["data"]["errors"])
        self.assertTrue(any("resolution" in e for e in r["data"]["errors"]))
        sub = a.cmd_submit({"model": SPEC, "input": {"prompt": "hi"}})
        self.assertEqual((sub["state"], sub["error"]["code"]), ("fail", "validation_failed"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0, "a failed check sends nothing")

    def test_resolution_letter_case_is_sent_in_the_models_spelling(self):
        a, tr, c = self.checks()
        req = {"model": SPEC, "input": {"prompt": "hi", "resolution": "2k"}}
        self.assertEqual(a.cmd_validate(SPEC, dict(req["input"]))["state"], "validated")
        self.assertEqual(a.cmd_submit(req)["state"], "queued")
        self.assertEqual(req["input"]["resolution"], "2K")

    def test_allowed_values_enum_refused(self):
        a, tr, c = self.checks()
        r = a.cmd_validate(SPEC, {"prompt": "hi", "resolution": "9K"})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"))
        self.assertTrue(any("enum" in e and "9K" in e for e in r["data"]["errors"]), r["data"]["errors"])
        sub = a.cmd_submit({"model": SPEC, "input": {"prompt": "hi", "resolution": "9K"}})
        self.assertEqual(sub["state"], "fail")
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0)

    def test_type_refused(self):
        a, tr, c = self.checks()
        for bad in ({"prompt": 5, "resolution": "1K"}, {"prompt": "hi", "resolution": "1K", "seed": "7"},
                    {"prompt": "hi", "resolution": "1K", "seed": True},
                    {"prompt": "hi", "resolution": "1K", "ratio": "x"},
                    {"prompt": "hi", "resolution": "1K", "flag": "yes"},
                    {"prompt": "hi", "resolution": "1K", "tags": "a"},
                    {"prompt": "hi", "resolution": "1K", "meta": []},
                    {"prompt": "hi", "resolution": "1K", "meta": {"k": 1}}):
            r = a.cmd_validate(SPEC, bad)
            self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"), bad)

    def test_url_format_refused(self):
        a, tr, c = self.checks()
        for bad in ("not a url", "u", "ftp://cdn.example/i.png", "https:///nohost"):
            r = a.cmd_validate(SPEC, dict(VALID, image_url=bad))
            self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"), bad)
            self.assertTrue(any("URL" in e for e in r["data"]["errors"]), r["data"]["errors"])
        for good in ("https://cdn.example/i.png", "http://cdn.example/i.png"):
            self.assertEqual(a.cmd_validate(SPEC, dict(VALID, image_url=good))["state"], "validated", good)

    def test_range_min_max_refused(self):
        a, tr, c = self.checks()
        for bad, why in (({"seed": -1}, "minimum"), ({"seed": 101}, "maximum"),
                         ({"seed": 50.5}, "expected integer"),
                         ({"ratio": -0.1}, "minimum"), ({"ratio": 1.5}, "maximum")):
            r = a.cmd_validate(SPEC, dict(VALID, **bad))
            self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"), bad)
            self.assertTrue(any(why in e for e in r["data"]["errors"]), (bad, r["data"]["errors"]))

    def test_length_min_max_refused(self):
        a, tr, c = self.checks()
        for bad, why in (({"prompt": ""}, "shorter than minLength 1"),
                         ({"prompt": "x" * 101}, "longer than maxLength 100"),
                         ({"tags": []}, "fewer than minItems 1"),
                         ({"tags": ["a", "b", "c"]}, "more than maxItems 2"),
                         ({"tags": ["a", "toolong"]}, "longer than maxLength 5"),
                         ({"meta": {"k": "abcd"}}, "longer than maxLength 3")):
            r = a.cmd_validate(SPEC, dict(VALID, **bad))
            self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"), bad)
            self.assertTrue(any(why in e for e in r["data"]["errors"]), (bad, r["data"]["errors"]))

    def test_closed_object_and_multiple_of_from_the_live_spec_are_kept(self):
        props = {"prompt": {"type": "string", "maxLength": 100},
                 "frame_duration_ms": {"type": "integer", "minimum": 20, "maximum": 2000, "multipleOf": 10},
                 "svg": {"type": "object", "additionalProperties": False,
                         "properties": {"model": {"type": "string"}}}}
        sch = create_schema(props, ["prompt"])
        # close the input object exactly as KIE's live schema does (additionalProperties: false)
        sch[1]["data"]["openapi"]["paths"][K.JOB_PATH]["post"]["requestBody"]["content"][
            "application/json"]["schema"]["properties"]["input"]["additionalProperties"] = False
        a, tr, c = self.adapter(routes(SPEC, sch))
        r = a.cmd_validate(SPEC, {"prompt": "hi", "extra": 1})
        self.assertEqual(r["state"], "fail")
        self.assertTrue(any("unexpected field 'extra'" in e for e in r["data"]["errors"]), r["data"]["errors"])
        self.assertTrue(any("additionalProperties=false" in g for g in r["data"]["spec_gaps"]), r["data"]["spec_gaps"])
        self.assertEqual(a.cmd_validate(SPEC, {"prompt": "hi", "svg": {"model": "x", "bad": 1}})["state"], "fail")
        bad = a.cmd_validate(SPEC, {"prompt": "hi", "frame_duration_ms": 25})
        self.assertEqual(bad["state"], "fail")
        self.assertTrue(any("multiple of 10" in e for e in bad["data"]["errors"]), bad["data"]["errors"])
        self.assertEqual(a.cmd_validate(SPEC, {"prompt": "hi", "frame_duration_ms": 30,
                                               "svg": {"model": "x"}})["state"], "validated")
        rec = a.cmd_catalog(model=SPEC)["data"]["models"][0]
        self.assertIs(rec["additionalProperties"], False)
        self.assertEqual(rec["limits"]["frame_duration_ms"]["multipleOf"], 10)

    def test_boundaries_and_full_valid_payload_pass(self):
        a, tr, c = self.checks()
        self.assertEqual(a.cmd_validate(SPEC, VALID)["state"], "validated")
        r = a.cmd_validate(SPEC, FULL)
        self.assertEqual(r["state"], "validated", r.get("error"))
        self.assertEqual(r["data"]["errors"], [])
        self.assertEqual(r["data"]["spec_gaps"], [])
        # exact bounds pass (0 and max for range, min and max for items)
        edge = {"prompt": "x", "resolution": "2K", "seed": 100, "ratio": 0.0,
                "tags": ["a"], "meta": {"k": "abc"}}
        self.assertEqual(a.cmd_validate(SPEC, edge)["state"], "validated")


class CatalogRecordDrivesChecks(Base):
    def test_4k_is_normalized_without_normalizing_720p(self):
        for expected in ("4K", "4k"):
            schema = {"properties": {"resolution": {"enum": [expected, "720P"]}}}
            for supplied, result in ((expected.swapcase(), expected), ("720p", "720p")):
                payload = {"resolution": supplied}
                K.canon_resolution(schema, payload)
                self.assertEqual(payload["resolution"], result)

    def test_record_carries_the_live_spec_and_validation_follows_it(self):
        a, tr, c = self.checks()
        a.cmd_validate(SPEC, VALID)  # caches the live schema the K2 catalog record reads
        rec = a.cmd_catalog(model=SPEC)["data"]["models"][0]
        self.assertEqual(rec["required_inputs"], CHECK_REQUIRED)
        self.assertEqual(rec["allowed_values"]["resolution"], ["1K", "2K"])
        self.assertEqual(rec["limits"]["seed"], {"type": "integer", "minimum": 0, "maximum": 100})
        self.assertEqual((rec["limits"]["tags"]["minItems"], rec["limits"]["tags"]["maxItems"]), (1, 2))
        self.assertEqual(rec["input_fields"]["image_url"]["format"], "uri")
        self.assertEqual(rec["endpoint"], {"path": K.JOB_PATH, "method": "post", "envelope": "createTask"})
        self.assertEqual(a.cmd_validate(SPEC, {"prompt": "hi", "resolution": "4K"})["state"], "fail")

    def test_live_spec_change_is_honoured(self):
        a, tr, c = self.checks()
        self.assertEqual(a.cmd_validate(SPEC, {"prompt": "hi", "resolution": "2K"})["state"], "validated")
        c.t += K.SCHEMA_TTL + 1
        newer = create_schema({"prompt": {"type": "string", "maxLength": 5},
                               "resolution": {"type": "string", "enum": ["1K"]}}, CHECK_REQUIRED)
        tr.routes[0] = ["GET", "/api/v1/models/%s/schema" % SPEC, [newer]]
        r = a.cmd_validate(SPEC, {"prompt": "hi", "resolution": "2K"})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"))
        r = a.cmd_validate(SPEC, {"prompt": "toolong", "resolution": "1K"})
        self.assertEqual(r["state"], "fail")
        self.assertEqual(a.cmd_validate(SPEC, {"prompt": "ok", "resolution": "1K"})["state"], "validated")


class MissingSpecSaysSo(Base):
    def test_missing_model_spec_is_named_and_no_field_is_invented(self):
        null = (200, {"code": 200, "data": {"model": "new", "openapi": None}})
        a, tr, c = self.adapter(routes("new/no-spec-model", null, row=("new/no-spec-model", T2I, "5 credits")))
        r = a.cmd_validate("new/no-spec-model", {"prompt": "hi"})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "schema_not_synced"))
        msg = r["error"]["msg"]
        self.assertIn("KIE live spec is missing", msg)
        self.assertIn("no fields", msg)
        self.assertNotIn("missing required", msg, "no field rule was invented")
        sub = a.cmd_submit({"model": "new/no-spec-model", "input": {"prompt": "hi"}})
        self.assertEqual(sub["state"], "fail")
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0)

    def test_field_with_no_spec_rule_is_named_not_invented(self):
        loose = create_schema({"prompt": {"type": "string", "maxLength": 100},
                               "mystery": {"description": "free-form, no rule stated"}}, ["prompt"])
        a, tr, c = self.adapter(routes(LOOSE, loose, row=(LOOSE, T2I, "5 credits")))
        for value in ("anything", 12345, {"nested": "x"}, "y" * 5000):
            r = a.cmd_validate(LOOSE, {"prompt": "hi", "mystery": value})
            self.assertEqual(r["state"], "validated", (value, r.get("error")))
            gaps = r["data"]["spec_gaps"]
            self.assertTrue(any("input.mystery" in g and "no rule" in g and "none invented" in g for g in gaps), gaps)
            self.assertTrue(any("input.mystery" in w for w in r["warnings"]), r["warnings"])

    def test_field_not_in_spec_is_named_not_refused(self):
        a, tr, c = self.checks()
        r = a.cmd_validate(SPEC, dict(VALID, extra_field={"x": 1}))
        self.assertEqual(r["state"], "validated")
        self.assertTrue(any("input.extra_field" in g and "not declared" in g for g in r["data"]["spec_gaps"]),
                        r["data"]["spec_gaps"])

    def test_prose_only_length_is_named_not_turned_into_a_hard_rule(self):
        prose = create_schema({"prompt": {"type": "string",
                                          "description": "Text prompts, up to 1,000 characters."}}, ["prompt"])
        a, tr, c = self.adapter(routes(LOOSE, prose, row=(LOOSE, T2I, "5 credits")))
        r = a.cmd_validate(LOOSE, {"prompt": "x" * 1500})
        self.assertEqual(r["state"], "validated", "a described limit is not a schema maxLength")
        self.assertTrue(any("description" in g and "1000" in g for g in r["data"]["spec_gaps"]),
                        r["data"]["spec_gaps"])


class ProvenOverridesStay(Base):
    def setUp(self):
        super().setUp()
        sk = os.path.join(self.tmp, "skills", "66-kie-image")
        os.makedirs(sk)
        with open(os.path.join(sk, "models.json"), "w") as f:
            json.dump({"models": [{"canonical_model_id": MODEL, "modality": "image",
                                   "owner_prompt_cap_chars": 20000}]}, f)

    def test_owner_prompt_cap_still_outranks_the_live_spec_before_send(self):
        spec = create_schema({"prompt": {"type": "string", "maxLength": 32000}}, ["prompt"])
        a, tr, c = self.adapter(routes(MODEL, spec), env={"KIE_PROMPT_POLICY_TEST_OFF": "0"})
        self.assertEqual(a.cmd_prompt_budget(MODEL)["data"]["max"], 20000)
        long_prompt = "x" * 25000
        self.assertEqual(a.cmd_validate(MODEL, {"prompt": long_prompt})["state"], "validated",
                         "25,000 is inside the live spec's 32,000 maxLength")
        r = a.cmd_submit({"model": MODEL, "input": {"prompt": long_prompt}})
        self.assertEqual(r["state"], "fail")
        self.assertEqual(r["error"]["code"], "prompt_above_max")
        self.assertFalse(r["data"]["prompt_policy"]["ok"])
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0, "the proven owner cap wins before any paid request")
        over_spec = "x" * 32001
        r2 = a.cmd_validate(MODEL, {"prompt": over_spec})
        self.assertEqual((r2["state"], r2["error"]["code"]), ("fail", "validation_failed"))

    def test_word_for_word_verbatim_field_is_unchanged_and_has_no_floor(self):
        spec = create_schema({"text": {"type": "string", "maxLength": 5000}}, ["text"])
        a, tr, c = self.adapter(routes(TTS, spec, row=(TTS, ["Text to Speech"], "6 credits per 1,000 characters")))
        payload = {"text": "  Keep  every word, exactly.\n"}
        before = copy.deepcopy(payload)
        r = a.cmd_validate(TTS, payload)
        self.assertEqual(r["state"], "validated")
        self.assertEqual(payload, before, "validation never rewrites a word-for-word field")
        pb = a.cmd_prompt_budget(TTS, True, "hello")
        self.assertEqual((pb["state"], pb["data"]["status"], pb["data"]["verbatim"]),
                         ("validated", "VERBATIM_EXEMPT", True))
        rec = a.cmd_catalog(model=TTS)["data"]["models"][0]
        self.assertEqual((rec["prompt_field"]["name"], rec["prompt_field"]["verbatim"]), ("text", True))


class SpecialEndpointStaysSpecial(Base):
    SYNC_PROPS = {"name": {"type": "string", "maxLength": 50}, "audio_id": {"type": "string"},
                  "example_dialogue": {"type": "string", "maxLength": 100},
                  "gain": {"type": "integer", "minimum": 0, "maximum": 10}}

    def setUp(self):
        super().setUp()
        spec = create_schema(self.SYNC_PROPS, ["name", "audio_id"], path=SYNC_PATH)
        self.a, self.tr, self.c = self.adapter(
            routes(SYNC, spec, row=(SYNC, ["Text to Speech"], "5 credits"), submit_path=SYNC_PATH))

    def test_checks_apply_to_the_declared_endpoint_body(self):
        r = self.a.cmd_validate(SYNC, {"name": "n"})
        self.assertEqual((r["state"], r["error"]["code"]), ("fail", "validation_failed"))
        self.assertTrue(any("missing required field 'audio_id'" in e for e in r["data"]["errors"]))
        self.assertEqual(r["data"]["path"], SYNC_PATH)
        self.assertEqual(r["raw_family"], "sync")
        self.assertEqual(self.a.cmd_validate(SYNC, {"name": "n", "audio_id": "a", "gain": 11})["state"], "fail")
        ok = self.a.cmd_validate(SYNC, {"name": "n", "audio_id": "a", "gain": 10})
        self.assertEqual((ok["state"], ok["data"]["path"], ok["raw_family"]), ("validated", SYNC_PATH, "sync"))

    def test_special_endpoint_routes_to_its_own_path_and_catalog_names_it(self):
        sub = self.a.cmd_submit({"model": SYNC, "input": {"name": "n", "audio_id": "a"}})
        self.assertEqual((sub["state"], sub["raw_family"]), ("success", "sync"), sub.get("error"))
        self.assertEqual(self.tr.n("POST", SYNC_PATH), 1)
        self.assertEqual(self.tr.n("POST", "createTask"), 0)
        body = json.loads(next(x for x in self.tr.calls if x["method"] == "POST" and "omni" in x["url"])["body"])
        self.assertEqual((body["model"], body["name"], body["audio_id"]), (SYNC, "n", "a"))
        rec = self.a.cmd_catalog(model=SYNC)["data"]["models"][0]
        self.assertEqual(rec["endpoint"], {"path": SYNC_PATH, "method": "post", "envelope": "sync"})
        self.assertEqual(rec["envelope"], "sync")


class ValidRequestToSubmit(Base):
    def test_valid_request_passes_to_fake_submit(self):
        a, tr, c = self.checks()
        r = a.cmd_submit({"model": SPEC, "input": VALID})
        self.assertEqual((r["state"], r["task_id"]), ("queued", "T1"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        body = json.loads(next(x for x in tr.calls if x["method"] == "POST" and "createTask" in x["url"])["body"])
        self.assertEqual(body, {"model": SPEC, "input": VALID})

    def test_cli_validate_keeps_keys_and_exit_codes(self):
        a, tr, c = self.checks()
        pf = os.path.join(self.tmp, "pay.json")
        for payload, want_rc, want_state in (({}, 1, "fail"), (VALID, 0, "validated")):
            with open(pf, "w") as f:
                json.dump(payload, f)
            rc, r = self.cli(a, ["validate", "--model", SPEC, "--payload", pf, "--json"])
            self.assertEqual((rc, r["state"]), (want_rc, want_state))
            self.assertTrue({"valid", "errors", "path", "method", "spec_gaps"} <= set(r["data"]), r["data"])


if __name__ == "__main__":
    unittest.main()
