#!/usr/bin/env python3
"""Preflight check 17 holds each storyboard prompt to the band of the model it targets.

The model is the one the run recorded on the prompt (or its prompts file), else the
storyboard step's model in the dispatcher's own table. The band comes from the shared
enforcer; this test swaps in a stand-in enforcer so it holds on a machine that has no
provider catalog (an empty home), and it names no real model's length.

Run: python3 scripts/core/run_preflight/test_preflight_picture_model.py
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
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
if CORE not in sys.path:
    sys.path.insert(0, CORE)

from run_preflight import preflight_run as P  # noqa: E402
from kie_dispatch import dispatch_gates as DG  # noqa: E402


class StandInEnforcer:
    """Answers like the shared enforcer: a floor per model id, BELOW_FLOOR under it."""
    def __init__(self, floors):
        self.floors = floors

    def check(self, model, text):
        floor = self.floors.get(model)
        if floor is None:
            return {"status": "UNKNOWN", "floor": None}
        return {"status": "BELOW_FLOOR" if len(text) < floor else "OK", "floor": floor}


STEP = DG.STEP_MODEL["storyboard_picture"]
OTHER = "stand-in/other-picture-model"
FLOORS = {STEP: 30, OTHER: 10}


def _prompt_failures(prompts_doc):
    with tempfile.TemporaryDirectory() as run:
        os.makedirs(os.path.join(run, "storyboard"))
        with open(os.path.join(run, "storyboard", "prompts.json"), "w") as fh:
            json.dump(prompts_doc, fh)
        real = P._load_enforcer
        P._load_enforcer = lambda: StandInEnforcer(FLOORS)
        try:
            out = P.run_preflight(run, probe_tools=False)
        finally:
            P._load_enforcer = real
    return [f for f in out["failures"] if f["check"] == "prompts"]


class PictureModelBand(unittest.TestCase):
    def test_default_model_is_the_storyboard_step_model(self):
        self.assertEqual(P._picture_model(), STEP)
        self.assertEqual(P._picture_model({"text": "x"}), STEP)

    def test_a_recorded_model_wins_over_the_step_model(self):
        self.assertEqual(P._picture_model({"model": OTHER}), OTHER)
        self.assertEqual(P._picture_model({}, {"image_model": OTHER}), OTHER)

    def test_floor_follows_the_targeted_model(self):
        mid = "p" * FLOORS[OTHER]          # fits the other model, short of the step model
        self.assertTrue(_prompt_failures({"prompts": [{"text": mid}]}),
                        "default model: a prompt under its floor is refused")
        self.assertEqual(_prompt_failures({"prompts": [{"text": mid, "model": OTHER}]}), [],
                         "the prompt's own model sets its floor")
        self.assertEqual(_prompt_failures({"prompts": [{"text": "p" * FLOORS[STEP]}]}), [])

    def test_two_models_in_one_run_each_get_their_own_floor(self):
        fails = _prompt_failures({"prompts": [{"text": "p" * FLOORS[OTHER], "model": OTHER},
                                              {"text": "p" * FLOORS[OTHER]}]})
        self.assertEqual(len(fails), 1)
        self.assertEqual(fails[0]["code"], "PROMPT_TOO_SHORT")
        self.assertIn("[1]", fails[0]["detail"])

    def test_a_model_the_enforcer_does_not_know_is_refused_not_passed(self):
        self.assertTrue(_prompt_failures({"prompts": [{"text": "p" * 500, "model": "unknown/model"}]}))


if __name__ == "__main__":
    unittest.main()
