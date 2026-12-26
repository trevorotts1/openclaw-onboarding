"""What the nine ideas of a version B are called in plain words, so the owner's yes and the build name the same one;
and how many pages `pages.plan` builds, for the same reason.

The codes are D15's (shared-utils/signature_launch/design/version_b/version_b.py, IDEAS). The words also stand in the
description of `idea` in common.json, where the agent reads them; a test holds the two together.
"""
from __future__ import annotations

import re

from ufa.campaign.personas.module import confirmed_set
from ufa.core.contracts.interfaces import Refusal

ACTION = "page.build_version_b"
ALL_PAGES = "pages.plan"  # it builds the pages of every group, so its yes names their number
ONE_PAGE = "One page the owner asked for is page.build."
SAY = "Version B changes only "
WRITER = "The writer chooses the words."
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
WORDED = ("B0", "B3", "B4")  # these put new words on the page: the owner's own, or the writer's
NO_END = ("The double quotes in the plan do not show where the owner's new words end. Put “ before them and ” after them, and keep the "
          "quotes inside them straight.")


def said(plan):
    """The ideas a plan names in the fixed words."""
    plan = " ".join(plan.split()).lower()
    return [idea for idea, words in IDEAS.items() if (SAY + words).lower() in plan]


def new_words(plan, idea):
    """The new words a plan shows the owner, in quotes after the idea's own; None when it shows none, "" when a quote inside
    them, or a stray one, leaves open where they end: a cut-off piece is never taken for the owner's words."""
    plan = " ".join(plan.split())
    found = re.search(re.escape(SAY + IDEAS[idea]) + r'\s*:\s*(["“])', plan, re.IGNORECASE)
    if not found:
        return None
    rest, depth, end = plan[found.end():], 1, None
    for quote in re.finditer('[“”]' if found.group(1) == "“" else '"', rest):
        before, after = rest[:quote.start()][-1:], rest[quote.end():][:1]
        # a straight quote opens only where a word begins after it and none ends before it
        opens = quote.group() == "“" or quote.group() == '"' and before in ' ([—–"' and after not in ' .,;:!?)]"'
        depth += 1 if opens else -1
        if depth == 0 and end is None:
            end = quote.start()
        if depth < 0:
            return ""
    return "" if depth else rest[:end].strip() or None


def page_count(groups):
    """How many pages `pages.plan` builds for so many groups, in the fixed words of the owner's card."""
    each = f"each of the {groups} groups" if groups > 1 else "the one group"
    return f"This builds {1 + 2 * groups} pages: one main page, and for {each} of people a page in two versions, A and B."


def check_all_pages(command, approvals, store):
    """A yes to the pages of every group is one whose card said how many they are; a yes to one page is none to them."""
    client_id, run_id, asks = command["client_id"], command["run_id"], command["action"] == "approval.ask"
    if asks:
        requests = [command["inputs"]["request"]]
    else:
        found = [approvals.read(client_id, approval_id) for approval_id in command["approval_refs"]] if approvals else []
        requests = [one["request"] for one in found if one and one["request"]["kind"] == "plan_build"]
    if not requests:
        return
    try:
        words = page_count(len(confirmed_set(store, client_id, run_id)[1]))
    except Refusal as why:
        raise Refusal(f"{why}. {ONE_PAGE}") from None
    for request in requests:
        if request["action"] == ALL_PAGES and words.lower() in " ".join(request["plan"].split()).lower():
            continue
        raise Refusal(("The owner cannot see how many pages this builds." if asks else "Nothing was built. The owner's yes was not to these pages.")
                      + f" {ONE_PAGE} For all groups, ask with this in the plan: '{words}'")


def check_promise(command, store):
    """A card that says the page holds the owner's promise is one whose campaign has it: the writer reads the saved answers and no card."""
    if not re.search(r"\b(?:(?:your|the owner['’]s)(?: own)?|repeats? the) promise\b", command["inputs"]["request"]["plan"], re.IGNORECASE):
        return
    offers = store.find(command["client_id"], "offer", run_id=command["run_id"])
    if not any(fact["name"] == "promise" and fact["state"] == "confirmed" for fact in (offers[-1]["body"]["facts"] if offers else ())):
        raise Refusal("The owner's promise is not saved, so the page would not hold it. Save it word for word with offer.answer under the name promise, "
                      "then ask again; or ask without saying that the page holds it.")


def check(command, approvals, store):
    """Refuses an ask for a yes to a version B that does not say what it changes, and a build of anything else than the yes named."""
    asked = command["inputs"]["request"]["action"] if command["action"] == "approval.ask" else command["action"]
    if asked == ALL_PAGES:
        return check_all_pages(command, approvals, store)
    if command["action"] == "approval.ask":
        request = command["inputs"]["request"]
        if request["action"] == "page.build":
            check_promise(command, store)
        if request["action"] != ACTION:
            return
        named = said(request["plan"])
        if len(named) != 1:
            raise Refusal(f"The owner cannot see which idea this version B is. Put this into the plan, for one idea: '{SAY}...', ended with the "
                          f"exact words the description of idea in {ACTION} gives for its code.")
        shown = new_words(request["plan"], named[0]) if named[0] in WORDED else None
        if shown == "":
            raise Refusal(NO_END)
        if named[0] in WORDED and not shown and WRITER.lower() not in request["plan"].lower():
            raise Refusal("The owner cannot see the new words. In the plan, put them in double quotes after the words of the idea and a colon, "
                          f"or, when the owner named none, write: {WRITER}")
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
            shown, sent = new_words(request["plan"], idea), command["inputs"].get("words")
            folded = " ".join(sent.split()) if isinstance(sent, str) else sent  # the card's spaces are folded the same way
            if shown == "" or (shown and shown != folded and re.search(re.escape(shown) + r'["“”]\s*\S', folded or "")):
                raise Refusal(f"Nothing was built. {NO_END} Then ask for a new yes.")
            if shown != folded:
                raise Refusal(f"Nothing was built. The owner said yes to these new words, so send them as words, exactly: {shown}" if shown else
                              "Nothing was built. The owner's yes shows no new words of the owner's, so leave words out or ask for a new yes that shows them.")
            if folded != sent:
                command["inputs"]["words"] = folded  # the adapter checks the same words again, and holds them to one space
