"""K-75: Skill 75 keeps no copy of Skill 74's Kie model registry; its readers use Skill 74's list."""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
CORE = os.path.join(SKILL, "scripts", "core")
SKILL_74 = os.path.join(os.path.dirname(SKILL), "74-kie-live-adapter")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

REGISTRY_74 = os.path.join(SKILL_74, "references", "kie-model-registry.json")


class Skill74RegistryOnly(unittest.TestCase):
    def test_no_local_copy_of_the_kie_model_registry(self):
        self.assertFalse(os.path.exists(os.path.join(
            CORE, "lip_sync", "references", "kie-model-registry.json")))
        self.assertTrue(os.path.isfile(REGISTRY_74))

    def test_voice_model_fallback_reads_skill_74_registry(self):
        from engine import tv_drama
        with open(REGISTRY_74, encoding="utf-8") as fh:
            row = next(m for m in json.load(fh)["models"]
                       if m.get("id") == "elevenlabs/text-to-dialogue-v3")
        got = tv_drama._load_voice_model(REGISTRY_74, "registry")
        self.assertIsNotNone(got)
        voices, _labels, limit = got
        self.assertEqual(limit, 5000)
        self.assertEqual(voices, row["input_fields"]["dialogue"]["items"]["properties"]["voice"]["enum"])
        info = tv_drama.voice_model()
        self.assertTrue(set(info["voices"]) <= set(voices))
        self.assertEqual(info["max_chars"], 5000)

    def test_lipsync_maker_reads_skill_74_registry(self):
        from engine import lipsync
        maker = lipsync._maker()
        self.assertIsNotNone(maker)
        self.assertEqual(maker["model"], "omnihuman-2-0")
        self.assertEqual(maker["prompt"], 300)
        self.assertEqual(maker["price"], 14.0)


if __name__ == "__main__":
    unittest.main()
