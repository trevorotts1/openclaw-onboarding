"""The three frozen tables: the steps, the actions and which skill does which job."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent


class UnknownJob(LookupError):
    """No row names this job. It is reported to the owner, never guessed."""


@lru_cache(maxsize=None)
def _read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def steps():
    """{step name: {"words", "on_board"}}, in the order of a campaign."""
    return _read("steps.json")["steps"]


def actions():
    """{action name: its module, owner, words, approval, covered_by, no_model, jobs, inputs, outputs, example}."""
    return _read("actions.json")["actions"]


def approved_as(action):
    """The actions an owner's yes may name for this one to go ahead: itself, and any it is a step of."""
    return (action, *actions().get(action, {"covered_by": ()})["covered_by"])


def no_model_actions():
    """The five commands that may run from a queue with no model call."""
    return tuple(name for name, action in actions().items() if action["no_model"])


def examples():
    """{"contracts": {name: record}, "shapes": {name: value}}: one valid example of each."""
    return _read("examples.json")


def skill_rows():
    return _read("which-skill.json")["rows"]


def skill_for(job):
    """The one row of the which-skill table for `job`. A job with no row is refused."""
    for row in skill_rows():
        if row["job"] == job:
            return dict(row)
    raise UnknownJob(f"no skill is named for the job {job!r}, so it is not done")
