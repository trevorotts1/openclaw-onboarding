#!/usr/bin/env python3
"""Owner contract: the canonical durations under the song limit, without
changing unrelated intake text (S75-105 drops only the 10-minute row)."""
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
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, CORE)
import prompt_limits
from choice_card.intake_card import intake_card as IC
from music_styles import music_styles as MS

# Captured from accepted baseline 65858d2e9 before the duration restoration.
# These are complete question definitions, including every description,
# option, link, ask, recommendation and closing. VIDEO MODEL is separately
# owned by the authorized MiniMax H3 restoration.
QUESTION_SHA256 = {
    # Re-pinned for S75-006, which changes these screens on purpose: OFFER takes
    # the web address, CHARACTER carries the new wording, PHOTOS and SHAPE are
    # recap defaults, AI MODELS carries the new plain wording, MUSIC STYLE shows
    # three styles plus the full-list option, and CHECKPOINTS is new.
    "offer": "8cbe11218554e2a13153de6ed6d1d727a8bdbe77e4feee7b3f25b78e362c2299",
    "link": "732ae7a34eb770a0d20f99efda0cd9903f4fb265b10fca785602d9f9ea418664",
    "audience": "62f46da48b1eaa8c2d43cb14c680daef3d89e0ffeeb051c53cf2625e3e48886b",
    "character": "1e6bdbaacc82d59de35b56734913b9df23b0fba1bcc6ba49bc1d8bd306f2b0f2",
    "photos": "fca6e105bd1fd50fad8b3e69e5fbfb587d1903d6c197aa99cda43ca7293cc590",
    "models": "919c74f6bc6b3d43f5fedf2caa75fec466d3149b5f541fcb631f332f25bf491e",
    # Re-pinned for U-GEN437: MUSIC STYLE's full-list option now carries the
    # ``opens_screen`` marker (it opens the music_full screen), so the Studio
    # export can drop an option it cannot serve instead of offering a dead end.
    "music": "774ace65739dcd05d0262f09552c8b5ad9522ee59ecdcc780adb54a923baeabc",
    # Re-pinned for S75-074, which replaces "I start as soon as the card is
    # approved." with plain client words on the CHECKPOINTS screen.
    # Re-pinned for U02b (R-POP-5): the recommendation now says the first
    # choice instead of a numbered option name.
    "checkpoints": "7d19b3b1a530ff3e00ec6d390aaaba48a0f0e3bc442098313612bc82a7e93882",
    # Re-pinned for N-36/N-37: Lifelike 3D is described as clearly animated
    # (never "realistic" / "look real"), and the sixth look, Stylized 3D
    # animation (stylized-3d), joins the screen.
    "look": "4617d0514838bfc968be4da51196d878650a72431abe2e12076e8494c1339940",
    "spend": "5cacf6bad2179a77011f9f7d865b36d7c08ecdcecda267968a9678a902091d85",
    "storyboard": "249a2ac08375b9b6e79ca85e0a0d46699fe18d20a90ada328d54423ec4bac042",
    "song": "54ca39ff3ae50581dcb53fce2021b566a524b1df6f9c640892b4989a77ffc569",
    "script": "db5bfe711ebed43c1fa28d8c9b1a88336ccc58abc1bc461a268142df0c238559",
    "purpose": "ba2c6e713acb726ffe0b6ce60d767228db80dd5e48495f62d18509afa8aa2e0d",
    "shape": "6b2e9955b66e960b5752c1c36ee72d08e4b642623d5e01e7aed41110e465c461",
    "permission": "5b47700c188a5b746dc5ab37df55bfbe073e4345cfc065f8ffcb62a095f8f802",
    "where": "5ca5da1b331bd2ef5c9de489cd1777d8b24190b6af3dff3ca99db46b9f8686e3",
    # Re-pinned for S75-020: AGNES recommends a pick only for a client who said
    # yes before, and its closing says "Reply 1 or 2." when nothing is marked.
    "agnes": "c53035ef359c1092760a0d00cf286230ebcecc64b3d7c4e43a1ccc6d7452af2a",
}


def seconds(question):
    return tuple(IC._vm().length_seconds(row[0]) for row in question["options"])


def allowed_durations():
    """The registry durations the card may offer (S75-105: never over the song
    stage's own limit, read from the one cap table)."""
    cap = prompt_limits.suno_caps()["duration"]["max_seconds"]
    return tuple(s for s in MS.CANONICAL_DURATION_S if s <= cap)


class DurationOwnerContract(unittest.TestCase):
    def test_non_duration_questions_are_byte_exact_to_accepted_baseline(self):
        questions = IC.QUESTIONS + IC._conditional_questions()
        for q in questions:
            if q["id"] in ("length", "episode_length", "model"):
                continue
            with self.subTest(question=q["id"]):
                encoded = json.dumps(q, sort_keys=True, separators=(",", ":")).encode()
                self.assertEqual(hashlib.sha256(encoded).hexdigest(), QUESTION_SHA256[q["id"]])

    def test_agnes_supplement_reaches_each_renderer_without_changing_choices(self):
        from choice_card.intake_card.agnes_explanation import lines
        q = IC._agnes_q("unknown")
        expected_options = list(q["options"])
        expected = lines()
        full = IC.render_card([q])
        step = IC.render_step(1, [q])
        screen = IC.studio_questions([q])[0]
        self.assertEqual(screen["supplementary_explanation"], expected)
        for paragraph in expected:
            self.assertIn(paragraph, full)
            self.assertIn(paragraph, step)
        self.assertEqual(q["options"], expected_options)
        self.assertEqual([o["text"] for o in screen["options"]], [o[0] for o in expected_options])

    def test_ordinary_menu_stops_at_the_song_limit(self):
        # S75-105: the song stage refuses anything over its own limit, so the
        # registry's 600 s row is never offered on the LENGTH screen.
        q = next(q for q in IC.QUESTIONS if q["id"] == "length")
        self.assertEqual(seconds(q), allowed_durations())
        self.assertEqual(q["options"][2], ("2 minutes", None))
        self.assertEqual(q["options"][0], ("60 seconds", "The standard ad length."))
        self.assertEqual(q["options"][1], ("90 seconds", "Room for a fuller story."))
        self.assertEqual(q["options"][3], ("3 minutes + 60s and 90s clips", "Plus a 60-second clip and a 90-second clip."))
        self.assertEqual(q["options"][4], ("5 minutes + 60s and 90s clips", "Plus a 60-second clip and a 90-second clip."))
        self.assertEqual(len(q["options"]), len(allowed_durations()))

    def test_campaign_preserves_its_existing_descriptions_under_the_limit(self):
        q = IC._episode_length_q()
        self.assertEqual(seconds(q), allowed_durations())
        self.assertEqual(IC._vm().length_seconds(q["options"][q["recommended"]][0]), 180)
        self.assertEqual(q["options"][3], ("3 minutes", "one full story with room for the turn and the offer."))
        self.assertEqual(q["options"][4], ("5 minutes", "a deeper story with more of the solution at work."))
        # S75-006: no vendor name in a client question; S75-105: no 10-minute row.
        self.assertEqual(q["options"][-1], ("5 minutes", "a deeper story with more of the solution at work."))

    def test_purpose_never_removes_a_canonical_duration(self):
        for purpose in ("testimonial", "lesson", "paid_ad", "short_post"):
            with self.subTest(purpose=purpose):
                self.assertEqual(seconds(IC._length_q(purpose)), allowed_durations())

    def test_campaign_120_survives_shaping_and_method_record(self):
        answers = []
        while True:
            qs = IC._shaped(IC.QUESTIONS, answers)
            q = qs[len(answers)]
            reply = ("1" if q["id"] == "purpose" else
                     "Christine, a lawyer, is alone at the New Year's Eve ball drop" if q.get("free_text") else
                     "3" if q["id"] == "episode_length" else "recommended")
            parsed = IC._parse(reply, q)
            self.assertIsNotNone(parsed, (q["id"], reply))
            answers.append(parsed)
            if q["id"] == "episode_length":
                break
        for _ in range(3):
            qs = IC._shaped(IC.QUESTIONS, answers)
            rec = IC._method_record(answers, qs)
            self.assertEqual(rec["chosen_length_s"], 120)
            self.assertEqual(IC._length_text(answers, [q["id"] for q in qs], "campaign"), "2 minutes")
            self.assertEqual(answers[-1]["text"], "2 minutes")


if __name__ == "__main__":
    unittest.main()
