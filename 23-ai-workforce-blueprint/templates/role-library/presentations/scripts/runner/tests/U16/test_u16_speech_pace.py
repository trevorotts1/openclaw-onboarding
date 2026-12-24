"""U16 speech pace: the planned words and the speed asked of the voice must agree,
so a talk of the asked length comes out within R53's 20 percent rule at every pace
a person can choose, for a short talk and a long one.

R53 (voice recording): "total length within 20 percent of the talk length asked for".
The plan counts words at the documented speaking rate (130 a minute, the default in
speech_build_harness.DEFAULT_WPM). The voice is asked to speak at prosody.speed times
that rate (synthesize_full_speech.py calibrates its gate the same way:
effective_wpm = wpm * prosody_speed). Spoken length is therefore
planned words / (documented wpm * speed handed to the voice service).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

from harness import (FakeFish, fishless_env, make_given, make_run, speech,  # noqa: E402
                     unit_named)
from runner import unit_api  # noqa: E402
from runner.unit_api import Done  # noqa: E402

TAGGED = ("# PRESENTER'S SPEECH -- The Quiet Habit\n"
          "DURATION_MIN: 10 | SPOKEN_RATE_WPM: 130\n\n"
          "## Slide 1 -- Talk point 1  (TEACH)\n"
          "> STAGE: TEACH  KIND: normal  BUDGET: 10w  ACTUAL: 4w  SECONDS: 2s\n\n"
          "[warm and credible] Slide 1 words. [pause]\n\n---\n")


def handed_speed(tmp_path, monkeypatch, pace):
    """Run one voice unit against the fake Fish and return the speed really handed over."""
    fake = FakeFish(allow=5, delay=0.0).start()
    try:
        run_dir = make_run(tmp_path / ("pace-%s" % pace), count=10, minutes=10, asked=["speech"],
                           intake={"voice": "studio", "studio_voice_id": "studio-voice-7",
                                   "speech_speed_preference": pace,
                                   "deliverables": ["script", "voice"]})
        path = run_dir / "speech" / "presenters-speech-tagged.md"
        path.write_text(TAGGED, encoding="utf-8")
        fishless_env(monkeypatch, base_url=fake.url, key="fake-fish-key-not-real", voice=None)
        unit = unit_named("voice/slide-001", run_dir)
        result = unit_api.run_once(make_given(unit, run_dir, inputs={"tag/speech": path}))
        assert isinstance(result, Done), result
        assert len(fake.calls) == 1
        return fake.calls[0]["body"]["prosody"]["speed"]
    finally:
        fake.close()


@pytest.mark.parametrize("pace", ["default", "medium", "fast"])
def test_spoken_length_within_r53_for_each_pace_short_and_long_talk(tmp_path, monkeypatch, pace):
    speed = handed_speed(tmp_path, monkeypatch, pace)
    assert speed == speech.PACE_SPEEDS[pace], "the person's pace answer still sets the voice speed"

    for label, count, minutes in (("short", 10, 10), ("long", 100, 90)):
        run_dir = make_run(tmp_path / ("%s-%s" % (pace, label)), count=count, minutes=minutes,
                           asked=["speech"],
                           intake={"voice": "studio", "studio_voice_id": "studio-voice-7",
                                   "speech_speed_preference": pace,
                                   "deliverables": ["script", "voice"]})
        plan = speech._plan(run_dir)
        assert plan.wpm == speech.DEFAULT_WPM == 130, "the documented speaking rate"
        assert plan.minutes == minutes, "the talk length the person asked for"
        planned_words = sum(slide.budget for slide in plan.slides)
        spoken_minutes = planned_words / (plan.wpm * speed)
        ratio = spoken_minutes / plan.minutes
        assert 0.80 <= ratio <= 1.20, (
            "R53: total voice length within 20 percent of the asked length; "
            "pace=%s %s talk: %d planned words at %d wpm x %s speed speaks %.2f of %.2f minutes (%.1f%%)"
            % (pace, label, planned_words, plan.wpm, speed, spoken_minutes, plan.minutes, ratio * 100))
