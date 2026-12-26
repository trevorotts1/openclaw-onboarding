"""K5: new KIE video models become visible from the Skill 74 catalog; no default changes by itself.

Uses a fake Skill 74 CLI (temp dir, no network, no key) for every catalog answer.
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "scripts"))

def _load(name):
    spec = importlib.util.spec_from_file_location("k5_67_" + name, os.path.join(SCRIPTS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

SELECT = _load("select_video_model")
VALIDATE = _load("validate_payload")

MODELS = {
    "kling-4.5-preview/text-to-video": {
        "id": "kling-4.5-preview/text-to-video", "title": "Kling 4.5 Preview", "modality": "video",
        "capability": ["Text to Video", "Image to Video"], "availability": "listed",
        "limits": {"duration": {"minimum": 3, "maximum": 10}}},
    "kling-4.5-preview/image-to-video": {
        "id": "kling-4.5-preview/image-to-video", "title": "Kling 4.5 Preview", "modality": "video",
        "capability": ["Image to Video"], "availability": "listed"},
    "muse/video-2-0": {
        "id": "muse/video-2-0", "title": "Muse Video 2.0", "modality": "video",
        "capability": ["Text to Video"], "availability": "listed"},
    "old-vendor/video-1-0": {
        "id": "old-vendor/video-1-0", "title": "Old Vendor Video 1.0", "modality": "video",
        "capability": ["Text to Video"], "availability": "retired"},
    "still-here/video-2-0": {
        "id": "still-here/video-2-0", "title": "Still Here Video 2.0", "modality": "video",
        "capability": ["Text to Video"], "availability": "unconfirmed_absent"},
    "paint/builder-1-0": {
        "id": "paint/builder-1-0", "title": "Paint Builder 1.0", "modality": "image",
        "capability": ["Text to Image"], "availability": "listed"},
}

FAKE_74 = r'''
import json, os, sys
d = os.path.dirname(os.path.abspath(__file__))
a = sys.argv[1:]
recs = json.load(open(os.path.join(d, "catalog.json")))
if a and a[0] == "catalog" and "--model" in a:
    m = a[a.index("--model") + 1]
    out = ({"state": "success", "data": {"models": [recs[m]]}} if m in recs else
           {"state": "fail", "data": {}, "error": {"code": "model_not_found", "msg": "no catalog record for %s" % m}})
elif a and a[0] == "discover":
    rows = [{"model": k, "title": v["title"], "taskType": v["capability"]} for k, v in sorted(recs.items())]
    out = {"state": "success", "data": {"models": rows}}
elif a and a[0] == "validate" and "--model" in a:
    out = {"state": "validated", "capability": "Text to Video, Image to Video", "error": None}
else:
    out = {"state": "fail", "error": {"code": "unexpected", "msg": "unexpected call"}}
sys.stdout.write(json.dumps(out))
'''

class CatalogVisibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        script = os.path.join(self.tmp.name, "kie_live_adapter.py")
        with open(os.path.join(self.tmp.name, "catalog.json"), "w") as fh:
            json.dump(MODELS, fh)
        with open(script, "w") as fh:
            fh.write(FAKE_74)
        self.script = script
        self._saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = script
        SELECT._CATALOG_MEMO.clear()

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self._saved
        SELECT._CATALOG_MEMO.clear()

    def test_kling_4_5_preview_and_muse_video_2_0_are_visible_when_named(self):
        got = SELECT.select("use kling-4.5-preview/text-to-video for a city flyover")
        self.assertTrue(got["valid"])
        self.assertEqual(got["selected_model_id"], "kling-4.5-preview/text-to-video")
        self.assertIn("Skill 74 catalog", got["reason"])
        by_title = SELECT.select("kling 4.5 preview cinematic shot")
        self.assertEqual(by_title["selected_model_id"], "kling-4.5-preview/text-to-video")
        i2v = SELECT.select("kling 4.5 preview image to video")
        self.assertEqual(i2v["selected_model_id"], "kling-4.5-preview/image-to-video")
        muse = SELECT.select("make a muse video 2.0 dreamscape")
        self.assertEqual(muse["selected_model_id"], "muse/video-2-0")
        self.assertTrue(muse["valid"])

    def test_no_default_changes_because_the_catalog_has_new_models(self):
        before = SELECT.select("a quiet river at sunrise")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        SELECT._CATALOG_MEMO.clear()
        offline = SELECT.select("a quiet river at sunrise")
        self.assertEqual(before["selected_model_id"], "wan/3-0-video")
        self.assertEqual(offline["selected_model_id"], before["selected_model_id"])
        # static pin still wins even while the catalog is live
        os.environ["KIE_LIVE_ADAPTER_PATH"] = self.script
        SELECT._CATALOG_MEMO.clear()
        pin = SELECT.select("kling 3.0 video single shot scene")
        self.assertEqual(pin["selected_model_id"], "kling-3.0/video")
        # no new model sneaks into the static defaults
        self.assertEqual(SELECT.REGISTRY["kling-2-5-turbo"]["routes"]["t2v"]["canonical_model_id"],
                         "kling/v2-5-turbo-text-to-video-pro")
        self.assertEqual(SELECT.REGISTRY["wan-3-0"]["default"], "std")

    def test_retired_or_unconfirmed_catalog_model_is_refused_with_no_substitute(self):
        for phrase, mid in (("old vendor video 1.0 trailer", "old-vendor/video-1-0"),
                            ("use still-here/video-2-0 epic", "still-here/video-2-0")):
            got = SELECT.select(phrase)
            self.assertFalse(got["valid"], phrase)
            self.assertIsNone(got["selected_model_id"], phrase)
            self.assertIsNone(got["alternative"], phrase)
            self.assertIn(mid, got["reason"])
            self.assertTrue(any("no model substituted" in n for n in got["notes"]))

    def test_wrong_modality_catalog_model_is_refused(self):
        got = SELECT.select("paint builder 1.0 poster")
        self.assertFalse(got["valid"])
        self.assertIsNone(got["selected_model_id"])
        self.assertIn("not a video model", got["reason"])

    def test_adapter_down_keeps_the_static_routing(self):
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        SELECT._CATALOG_MEMO.clear()
        got = SELECT.select("kling 4.5 preview cinematic shot")
        self.assertEqual(got["selected_model_id"], "kling/v2-5-turbo-text-to-video-pro")

    def test_catalog_duration_limit_feeds_the_clip_plan_note(self):
        got = SELECT.select("kling 4.5 preview 20 second cinematic shot")
        self.assertEqual(got["selected_model_id"], "kling-4.5-preview/text-to-video")
        self.assertTrue(any("target 20s exceeds" in n and "plan 2 clips" in n for n in got["notes"]),
                        got["notes"])

    def test_validate_payload_sends_a_new_catalog_model_to_skill_74(self):
        got = VALIDATE.validate({"model": "kling-4.5-preview/text-to-video",
                                 "input": {"prompt": "a city flyover"}})
        self.assertTrue(got["valid"], got)
        self.assertEqual(got["checked"].get("via"), "skill-74")
        self.assertTrue(any("not in models.json" in w for w in got["warnings"]))

if __name__ == "__main__":
    unittest.main()
