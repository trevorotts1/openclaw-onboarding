"""One shared, complete and valid reply list for the studio order checks.

The choice card's first question is PURPOSE (a number from 1 to 4), so an order
that replays only ["yes"] is halted by the bridge at turn 1 (INVALID_OPTION)
and never prints a wake line. The order checks therefore carry the card's own
complete reply list: every screen answered, then the one recap confirmation the
studio page sends. The card is deterministic, so the list is built once per
process by asking the real factory for each next question.

Used by test_studio_handoff.py and test_u3_studio_intake.py. Not a test file.
"""
import json
import pathlib
import subprocess
import sys
import tempfile

_CACHE = []


def card_replies(skill_root, env, py=None):
    """-> a fresh list: the complete, valid reply list for one campaign order."""
    if _CACHE:
        return list(_CACHE[0])
    py = py or sys.executable
    skill_root = pathlib.Path(skill_root)
    factory = str(skill_root / "scripts" / "core" / "intake_preflight"
                  / "factory.py")
    replies = []
    with tempfile.TemporaryDirectory(prefix="card-probe-") as probe:
        # the flag: a new run is asked questions.json while the switch is on
        for _ in range(40):
            argv = [py, factory, "card", "--step", "--format", "session-json",
                    "--purpose-flow", "--run-dir", probe]
            for reply in replies:
                argv.extend(["--reply", reply])
            done = subprocess.run(argv, capture_output=True, text=True,
                                  env=env, cwd=str(skill_root))
            state = json.loads(done.stdout) if done.stdout.strip() else {}
            question_id = state.get("question_id")
            if question_id == "recap" or not question_id:
                break
            if question_id in ("offer", "link", "audience", "character",
                               "photos"):
                replies.append("Spring cookie class for local families")
            elif question_id == "spend":
                replies.append("$25")
            else:                      # purpose "1" = a campaign; the rest "1"
                replies.append("1")
    replies.append("yes")
    _CACHE.append(list(replies))
    return list(replies)
