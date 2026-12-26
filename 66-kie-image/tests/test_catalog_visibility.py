"""K5: new compatible KIE image models become visible from the Skill 74 catalog; no default changes.

Uses a fake Skill 74 CLI (temp dir, no network, no key) for every catalog answer.
"""
import importlib.util
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "scripts"))

def _load(name):
    spec = importlib.util.spec_from_file_location("k5_66_" + name, os.path.join(SCRIPTS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

SELECT = _load("select_image_model")
VALIDATE = _load("validate_payload")

MODELS = {
    "seedream/6-0-text-to-image": {
        "id": "seedream/6-0-text-to-image", "title": "Seedream 6.0", "modality": "image",
        "capability": ["Text to Image"], "availability": "listed",
        "limits": {"resolution": {"enum": ["1K", "2K", "4K"]}, "aspect_ratio": {"enum": ["1:1", "16:9"]}}},
    "seedream/6-0-image-to-image": {
        "id": "seedream/6-0-image-to-image", "title": "Seedream 6.0", "modality": "image",
        "capability": ["Image to Image"], "availability": "listed"},
    "muse/image-2-0": {
        "id": "muse/image-2-0", "title": "Muse Image 2.0", "modality": "image",
        "capability": ["Text to Image"], "availability": "listed",
        "limits": {"resolution": {"enum": ["1K", "2K"]}}},
    "old-vendor/image-1-0": {
        "id": "old-vendor/image-1-0", "title": "Old Vendor Image 1.0", "modality": "image",
        "capability": ["Text to Image"], "availability": "retired"},
    "gone/image-3-0": {
        "id": "gone/image-3-0", "title": "Gone Image 3.0", "modality": "image",
        "capability": ["Text to Image"], "availability": "unconfirmed_absent"},
    "sound/video-9-0": {
        "id": "sound/video-9-0", "title": "Sound Video 9.0", "modality": "video",
        "capability": ["Text to Video"], "availability": "listed"},
    "ghost/image-9-9": {
        "id": "ghost/image-9-9", "title": "Ghost Image 9.9", "modality": "image",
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
    rows.append({"model": "ghost/image-9-9", "title": "Ghost Image 9.9", "taskType": ["Text to Image"]})
    out = {"state": "success", "data": {"models": rows}}
elif a and a[0] == "validate" and "--model" in a:
    out = {"state": "validated", "capability": "Text to Image", "error": None}
else:
    out = {"state": "fail", "error": {"code": "unexpected", "msg": "unexpected call"}}
sys.stdout.write(json.dumps(out))
'''

class CatalogVisibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        script = os.path.join(self.tmp.name, "kie_live_adapter.py")
        records = dict(MODELS)
        records.pop("ghost/image-9-9")  # listed by discover, then gone on the exact lookup
        with open(os.path.join(self.tmp.name, "catalog.json"), "w") as fh:
            json.dump(records, fh)
        with open(script, "w") as fh:
            fh.write(FAKE_74)
        self.script = script
        self._saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = script
        SELECT._CATALOG_MEMO.clear()
        SELECT._DEFAULT_MEMO.clear()

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self._saved
        SELECT._CATALOG_MEMO.clear()
        SELECT._DEFAULT_MEMO.clear()

    def test_new_compatible_models_are_visible_when_named(self):
        by_id = SELECT.select("use seedream/6-0-text-to-image for a poster")
        self.assertTrue(by_id["valid"])
        self.assertEqual(by_id["selected_model_id"], "seedream/6-0-text-to-image")
        by_title = SELECT.select("seedream 6.0 studio shot")
        self.assertEqual(by_title["selected_model_id"], "seedream/6-0-text-to-image")
        edit = SELECT.select("seedream 6.0 edit this photo")
        self.assertEqual(edit["selected_model_id"], "seedream/6-0-image-to-image")
        muse = SELECT.select("muse image 2.0 product render")
        self.assertEqual(muse["selected_model_id"], "muse/image-2-0")
        self.assertTrue(muse["valid"])

    def test_default_gpt_image_sunburst_never_changes_from_the_catalog(self):
        before = SELECT.select("general product photography request")
        self.assertEqual(before["selected_model_id"], "gpt-image-2-6/sunburst-text-to-image")
        self.assertEqual(before["task"], "text-to-image")
        i2i = SELECT.select("use gpt image for this headshot edit")
        self.assertEqual(i2i["selected_model_id"], "gpt-image-2-6/sunburst-image-to-image")
        # explicit picks and aspect exceptions still win
        pin = SELECT.select("use gpt image 2 for this banner in 3:1 ratio")
        self.assertEqual(pin["selected_model_id"], "gpt-image-2-text-to-image")
        newest = SELECT.select("banner in 3:1 ratio")
        self.assertEqual(newest["selected_model_id"], "gpt-image-2-6/sunburst-text-to-image")

    def test_retired_and_missing_catalog_models_are_refused_with_no_substitute(self):
        for phrase in ("old vendor image 1.0 poster", "gone image 3.0 poster", "use ghost/image-9-9 poster"):
            got = SELECT.select(phrase)
            self.assertFalse(got["valid"], phrase)
            self.assertIsNone(got["selected_model_id"], phrase)
            self.assertIsNone(got["alternative"], phrase)
            self.assertTrue(any("no model substituted" in n for n in got["notes"]), phrase)

    def test_wrong_modality_and_catalog_enum_conflict_are_refused(self):
        wrong = SELECT.select("sound video 9.0 still frame")
        self.assertFalse(wrong["valid"])
        self.assertIn("not an image model", wrong["reason"])
        conflict = SELECT.select("muse image 2.0 at 4K")
        self.assertFalse(conflict["valid"])
        self.assertIn("resolution", conflict["reason"])

    def test_adapter_down_keeps_the_static_routing(self):
        os.environ["KIE_LIVE_ADAPTER_PATH"] = ""
        SELECT._CATALOG_MEMO.clear()
        SELECT._DEFAULT_MEMO.clear()
        got = SELECT.select("seedream 6.0 studio shot")
        self.assertEqual(got["selected_model_id"], "seedream/5-pro-text-to-image")
        generic = SELECT.select("general product photography request")
        self.assertEqual(generic["selected_model_id"], "gpt-image-2-6/sunburst-text-to-image")

    def test_validate_payload_sends_a_new_catalog_model_to_skill_74(self):
        got = VALIDATE.validate({"model": "seedream/6-0-text-to-image",
                                 "input": {"prompt": "a poster"}})
        self.assertTrue(got["valid"], got)
        self.assertEqual(got["checked"].get("via"), "skill-74")

if __name__ == "__main__":
    unittest.main()
