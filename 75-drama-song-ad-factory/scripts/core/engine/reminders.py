"""reminders.py - when an unanswered question is shown to the client again (Trevor's decision D5).

Every 15 minutes for the first 2 hours, then every 12 hours for 2 days, then quiet. The order stays
saved and the client can still answer. The finished video is sent once and never reminded.

This file only says when. The card, its words and the places are decisions.py's: one more in the
question's `reminders` makes the chat send the card again; the mini app and the Command Center keep
an open question on top by themselves. Nothing here answers or closes a question, so money waits
for the client, however long that takes.

A computer that was off sends one reminder for all the times it missed, and first gives the places
half a minute to say that the client has answered in the meantime.
"""
from __future__ import annotations

import json

from . import decisions, ledger

AT_S = tuple(900 * n for n in range(1, 9)) + tuple(3600 * h for h in (14, 26, 38, 50))
SETTLE_S = 30           # every place is looked at within this time (decisions.LOOK_EVERY_S)

_late = {}              # (run folder, question) -> when its missed reminder was found


def work(run):
    """The engine's turn. True while a missed reminder waits its half minute."""
    now, holding = run.clock(), False
    for d in list(run.decisions.values()):
        if not d.get("number") or d["status"] != "open" or d["kind"] == "delivery":
            continue
        asked, key = d["opened_at"], (str(run.folder), d["id"])
        # one that went out late stands for the next time too, if that is only minutes away
        since = d.get("reminded_at", asked) + AT_S[0] / 2
        due = [asked + t for t in AT_S if since < asked + t <= now]
        if not due:
            continue
        if now - due[0] > SETTLE_S and now - _late.setdefault(key, now) < SETTLE_S:
            holding = True
            continue
        _late.pop(key, None)
        rec = decisions.read(run.folder, d["id"])      # an answer the engine has not taken in yet?
        if rec and rec["status"] == "open":
            rec["reminders"] = d["reminders"] + 1
            ledger._replace(run.folder / decisions.FOLDER / (d["id"] + ".json"),
                            json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
            # the count and the time in one line, so a kill cannot part them; no `status` in it,
            # because progress.py reads a status as the video moving
            run.decision(d["id"], reminders=rec["reminders"], reminded_at=round(now, 3))
    return holding


def _chat(folder, d, mark):
    """decisions.py's chat, and a reminder leaves at most once. It is claimed on the disk before it
    is sent: when the engine is killed before the ledger says "shown", the next engine finds the
    claim and does not send it again. A send that failed gives the claim back and is tried again."""
    if d["status"] != "open" or not d["reminders"]:
        return decisions._chat(folder, d, mark)
    if (decisions.read(folder, d["id"]) or d)["status"] != "open":
        return mark                                    # answered just now: the answer wins
    claim = folder / decisions.FOLDER / ("%s.reminder-%d" % (d["id"], d["reminders"]))
    try:
        claim.touch(exist_ok=False)
    except FileExistsError:
        return mark
    shown = None
    try:
        shown = decisions._chat(folder, d, mark)
        return shown
    finally:
        if shown is None:                              # it failed, or this run has no chat
            claim.unlink()


# Here and not in work(): after a kill decisions.py has its turn before this file does.
decisions.FACES["chat"] = (_chat, None)
