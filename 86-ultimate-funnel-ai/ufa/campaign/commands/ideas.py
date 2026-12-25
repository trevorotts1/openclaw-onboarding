"""What the nine ideas of a version B are called in plain words, so the owner's yes and the build name the same one.

The codes are D15's (shared-utils/signature_launch/design/version_b/version_b.py, IDEAS). The words also stand in the
description of `idea` in common.json, where the agent reads them; a test holds the two together.
"""
from __future__ import annotations

from ufa.core.contracts.interfaces import Refusal

ACTION = "page.build_version_b"
SAY = "Version B changes only "
IDEAS = {
    "B0": "the angle of the offer, in the words of the opening, one statement and the form headline",
    "B1": "the arrangement of the opening section",
    "B2": "the picture of the opening section",
    "B3": "the opening claim, the big headline at the top",
    "B4": "the words on the button",
    "B5": "whether the offer strip is shown",
    "B6": "whether the phone button stays on the screen",
    "B7": "the layout of the whole page",
    "B8": "the place of the proof strip",
}


def said(plan):
    """The ideas a plan names in the fixed words."""
    plan = " ".join(plan.split()).lower()
    return [idea for idea, words in IDEAS.items() if (SAY + words).lower() in plan]


def check(command, approvals):
    """Refuses an ask for a yes to a version B that does not say what it changes, and a build of another idea than the yes named."""
    if command["action"] == "approval.ask":
        request = command["inputs"]["request"]
        if request["action"] == ACTION and len(said(request["plan"])) != 1:
            raise Refusal(f"The owner cannot see which idea this version B is. Put this into the plan, for one idea: '{SAY}...', ended with the "
                          f"exact words the description of idea in {ACTION} gives for its code, then the new words themselves.")
    elif command["action"] == ACTION:
        for approval_id in command["approval_refs"]:
            approval = approvals.read(command["client_id"], approval_id) if approvals else None
            request = approval["request"] if approval else {}
            if request.get("kind") != "plan_build" or request["action"] != ACTION:
                continue
            idea, yes = command["inputs"]["idea"], said(request["plan"])
            if yes != [idea]:  # not `not_authorized`: the app sends such a command again without its yes, and this one needs none to run
                named = f"idea {yes[0]}, {IDEAS[yes[0]]}" if len(yes) == 1 else "a card that names no one idea"
                raise Refusal(f"The owner said yes to {named}. This asks for idea {idea}, {IDEAS[idea]}, so nothing was built.")
