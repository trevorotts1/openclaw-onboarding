#!/usr/bin/env python3
"""FU-LENGTH-CLIPS: the LENGTH question is a full question with numbered options
that say what the client gets; 3 and 5 minutes name their clips (S75-105: the
10-minute row is gone, because the song stage refuses it); the recap is plain;
the card price for 3 minutes includes the clips.

Run: python3 core/choice_card/intake_card/test_length_question_flc.py
"""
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
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, CORE)
from choice_card.intake_card import intake_card as IC  # noqa: E402
from clip_cutdown import clips_for  # noqa: E402
import prompt_limits  # noqa: E402
from music_styles import music_styles as MS  # noqa: E402

#: S75-105: the card offers only the durations the song stage can make.
ALLOWED_S = tuple(s for s in MS.CANONICAL_DURATION_S
                  if s <= prompt_limits.suno_caps()["duration"]["max_seconds"])

STEP = IC.render_step([q["id"] for q in IC.QUESTIONS].index("length") + 1)
OPTS = [l for l in STEP.split("\n") if re.match(r"^\d\. ", l)]
FIX = os.path.join(CORE, "catalog_calculator", "extensions", "fixtures", "skill74-responses.json")


class Fake:
    R = json.load(open(FIX, encoding="utf-8"))
    SCALING = ("per-second", "per-1k-chars", "per-image", "per-1m-tokens")

    def __call__(self, model, units):
        spec = self.R.get(model)
        if spec is None:
            return {"state": "fail", "error": {"code": "price_unavailable", "msg": model}}
        unit, tier = spec["unit"], spec["tier_credits"]
        est = round(tier * units, 4) if unit in self.SCALING else round(tier, 4)
        return {"state": "ok", "model_id": model, "warnings": [], "data": {
            "pricing_desc": "%s credits (%s)" % (tier, unit), "credits_min": tier,
            "credits_max": tier, "unit": unit, "units": units, "credits_estimate": est,
            "preflight_required": round(est * 1.3, 2), "preflight_multiplier": 1.3,
            "price_source": "test"}}


class T(unittest.TestCase):
    def test_full_question_with_numbered_options(self):
        self.assertIn("How long do you want your ad to be?", STEP)
        self.assertIn("also come with short clips you can post on social media", STEP)
        self.assertEqual(len(OPTS), len(ALLOWED_S))
        self.assertIn("Reply with a number", STEP)
        self.assertIn('"recommended"', STEP)

    def test_clip_wording_on_3_and_5_minutes_only(self):
        for line, mins in zip(OPTS[3:], ("3", "5")):
            self.assertIn(mins + " minutes", line)
            self.assertIn("60s and 90s clips", line)
            self.assertIn("Plus a 60-second clip and a 90-second clip", line)
        for line in OPTS[:3]:
            self.assertNotIn("clip", line)

    def test_card_wording_matches_what_the_code_cuts(self):
        for line, secs in zip(OPTS, ALLOWED_S):
            self.assertEqual("clip" in line, bool(clips_for(secs)), line)

    def test_recap_is_plain(self):
        at = [q["id"] for q in IC.QUESTIONS].index("length")     # after the story brief (DSR-105)
        a = [{"text": "x"}] * len(IC.QUESTIONS)
        a[at] = {"text": IC.QUESTIONS[at]["options"][3][0]}
        self.assertIn("%d. Length: 3 minutes + 60s and 90s clips" % (at + 1), IC.render_recap(a))

    def test_three_minute_price_includes_clips(self):
        from catalog_calculator import card_render as CR
        text, ok = CR.render({"length": "3 minutes"}, Fake())
        row = [l for l in text.splitlines() if l.strip().startswith("Clips:")][0]
        self.assertIn("60-second and 90-second clips", row)
        self.assertIn("included in the price", row)
        self.assertIn("$0.00", row)
        self.assertTrue(ok and "Total:" in text)
        self.assertIn("not offered", CR.render({"length": "90 seconds"}, Fake())[0].split("Clips:")[1].split("\n")[0])


if __name__ == "__main__":
    unittest.main()
