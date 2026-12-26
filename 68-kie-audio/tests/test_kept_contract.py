"""K5: Skill 68 keeps speech, voices, music, timing, exact text/lyrics checks, file checks and the
refusal of retired routes; new abilities stay off until proven and allowed.

Fake Skill 74 CLI only (temp dir, no network, no key).
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.abspath(os.path.join(HERE, "..", "scripts"))

def _load():
    sys.path.insert(0, SCRIPTS)
    spec = importlib.util.spec_from_file_location("k5_68_validator", os.path.join(SCRIPTS, "validate_audio_request.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

V = _load()

FAKE_74 = r'''
import json, os, sys
a = sys.argv[1:]
ans = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "answers.json")))
if a and a[0] == "validate" and "--model" in a:
    m = a[a.index("--model") + 1]
    out = ans["validate"].get(m) or {"state": "fail", "error": {"code": "unknown_model", "msg": "no schema for %s" % m}}
elif a and a[0] == "discover":
    out = {"state": "success", "data": {"models": ans["discover"]}}
else:
    out = {"state": "fail", "error": {"code": "unexpected", "msg": "unexpected call"}}
sys.stdout.write(json.dumps(out))
'''

class KeptContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        script = os.path.join(self.tmp.name, "kie_live_adapter.py")
        answers = {
            "validate": {
                "newvendor/voice-9": {"state": "validated", "capability": "Text to Speech", "error": None},
                "newvendor/stt-9": {"state": "validated", "capability": "Speech to Text", "error": None},
            },
            "discover": [{"model": "newvendor/stt-9", "title": "New STT", "taskType": ["Speech to Text"]}],
        }
        with open(os.path.join(self.tmp.name, "answers.json"), "w") as fh:
            json.dump(answers, fh)
        with open(script, "w") as fh:
            fh.write(FAKE_74)
        self._saved = os.environ.get("KIE_LIVE_ADAPTER_PATH")
        os.environ["KIE_LIVE_ADAPTER_PATH"] = script
        V.errors.clear()
        V.warnings.clear()

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("KIE_LIVE_ADAPTER_PATH", None)
        else:
            os.environ["KIE_LIVE_ADAPTER_PATH"] = self._saved

    def test_retired_legacy_music_route_is_still_refused(self):
        V.errors.clear()
        V.validate_music({"endpoint": "/api/v1/generate", "model": "V5", "prompt": "x", "callBackUrl": "https://x.invalid/cb"})
        self.assertTrue(any("RETIRED" in e and "WW-30" in e for e in V.errors), V.errors)

    def test_current_create_task_music_envelope_still_rides_create_task(self):
        V.errors.clear()
        V.warnings.clear()
        V.validate_music({"endpoint": "/api/v1/jobs/createTask", "model": "ai-music-api/generate",
                          "callBackUrl": "https://x.invalid/cb",
                          "input": {"model": "V6", "custom_mode": True, "instrumental": False,
                                    "title": "t", "lyrics": "la la", "style": "pop", "negative_tags": "noise",
                                    "duration": 60}})
        self.assertFalse(any("endpoint" in e.lower() or "RETIRED" in e for e in V.errors), V.errors)

    def test_tts_model_absent_from_models_json_is_checked_by_skill_74(self):
        V.errors.clear()
        V.warnings.clear()
        V.validate_tts({"model": "newvendor/voice-9", "input": {"text": "hello"}, "callBackUrl": "https://x.invalid/cb"})
        self.assertEqual(V.errors, [])
        self.assertTrue(any("validated by Skill 74" in w for w in V.warnings), V.warnings)

    def test_speech_to_text_named_as_a_tts_model_stays_refused(self):
        V.errors.clear()
        V.validate_tts({"model": "newvendor/stt-9", "input": {"text": "hello"}})
        self.assertTrue(any("not a Text to Speech model" in e for e in V.errors), V.errors)

    def test_stt_dispatch_stays_off_even_when_the_catalog_lists_a_candidate(self):
        V.errors.clear()
        V.validate_stt({"dispatch": True, "model": "newvendor/stt-9"})
        self.assertTrue(V.errors, "STT dispatch must stay refused")
        V.errors.clear()
        V.validate_stt({})
        self.assertEqual(V.errors, [], "report-only STT call never enables dispatch")

if __name__ == "__main__":
    unittest.main()
