"""decisions.py - one question to the client, shown in every place at once. The first answer wins.

<run folder>/decisions/<id>.json          the record; only the engine writes it (and a ledger line)
<run folder>/decisions/<id>.answer.json   the first answer; made once, so a second cannot get in

The other parts of the engine:
    ask(run, "script-ok", show=[{"item": "lyrics-01", "file": path}])      open a question
    picked(run, "song-choice")         the option the client took, or None while it is open
    close(run, name) / remind(run, name)       it solved itself / show the same card again
    told(run, name)                    has every place been handed it?
Any program, on this computer:
    answer(run_dir, name, reply, place)        the one door for an answer
    question_box(run_dir, typed=False)         what an agent at a keyboard pops up now
    python3 -m engine.decisions box|answer     the same two for an agent (from scripts/core)

A step the client chose not to see (question 15) is never asked: ask() settles it on the best
option. "Change it" makes only what that card showed again, and the card comes back as <id>-2;
whatever waited for <id> waits for <id>-2 from then on. A finished run is off the engine's list,
so whoever asks "delivery" keeps an item of its own open until told().
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import mimetypes
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import ledger

FOLDER = "decisions"
KINDS = ("approval", "money", "problem", "quick-test", "delivery")   # the only things that ever ask
FIELDS = ("id", "run", "kind", "ask", "options", "recommended", "show", "status", "opened_at",
          "reminders", "answered_by", "answered_at", "answer", "change_words", "parts", "step",
          "card", "round", "number")
#: The usual cards. `step` is what question 15 calls it. Songs come in as options from the asker.
CARDS = {
    "script-ok": {"kind": "approval", "step": "script", "options": ["Good to go", "Change it"],
                  "ask": "Here is the story and the words. Good to go?"},
    "song-choice": {"kind": "approval", "step": "sound", "options": ["Change it"],
                    "ask": "Three songs for your video. Which one?"},
    "sound-ok": {"kind": "approval", "step": "sound", "options": ["Sounds right", "Change it"],
                 "ask": "Here are the voices and the music. Sound right?"},
    "pictures-ok": {"kind": "approval", "step": "pictures", "options": ["Looks right", "Change it"],
                    "ask": "Here are your characters and places. Look right?"},
    "quick-test": {"kind": "quick-test", "options": ["Yes", "Change something", "Stop here"],
                   "ask": "Here is your quick test. Make the full video?"},
    "delivery": {"kind": "delivery", "options": ["No, it is great", "Change something"],
                 "ask": "Your video is ready. Want anything changed?"},
}

HELP = "I did not catch that. Tap one, or say recommended."
HELP_YES_NO = "I did not catch that. Tap one, or say yes or no."
MONEY = "This one is about money, so only you can say yes or no."
WHAT = "What should we change? Tell us in your own words."

LOOK_EVERY_S = 10           # places are looked at this often, so an answer is everywhere in 30 s
AWAY_S = 300                # a place that is not connected is tried again this often
AT_KEYBOARD_S = 600         # typed in the last 10 minutes
AWAKE_S = 50 * 3600         # after the last reminder the engine rests and looks once a minute


# ── the record ──────────────────────────────────────────────────────────────

def ask(run, name, options=(), show=(), recommended=None, parts=None, **card):
    """Open a question, or settle it at once when the client chose not to see this step. Asking
    again changes nothing. `options` are labels, or {"label", "note", "score", "item"}; `show` is
    what to look at: {"item", "file" or "link", "label"}; `parts` are the three plain parts of a
    problem. Gives back the record."""
    usual, turn = CARDS.get(name, {}), 1
    first = name
    while run.decisions.get(name, {}).get("remade"):           # changed: this is the next round
        name, turn = run.decisions[name]["remade"][name], turn + 1
    if name in run.decisions:
        return run.decisions[name]
    card = dict({"kind": None, "step": None}, **dict(usual, **card))
    options = [dict(o) if isinstance(o, dict) else {"label": o} for o in options]
    options += [{"label": o} for o in card.get("options", ["Yes", "No"] if card["kind"] == "money"
                                               and not options else ())
                if o not in [x["label"] for x in options]]
    best = max(options, key=lambda o: o.get("score", 0), default={}).get("label")   # tie: the first
    if card["kind"] != "money":
        recommended = recommended or best
    rec = dict.fromkeys(FIELDS)
    rec.update(id=name, run=run.folder.name, kind=card["kind"], options=options, status="open",
               ask=card.get("ask") or (parts or [None])[0], recommended=recommended,
               show=list(show), parts=parts and list(parts), opened_at=round(run.clock(), 3),
               reminders=0, step=card["step"], card=first, round=turn, number=len(run.decisions) + 1)
    _check(rec)
    if rec["step"] and rec["step"] not in run.order.get("see", ()):
        rec.update(status="closed", answer=best, answered_by="question 15",
                   answered_at=rec["opened_at"])
    _put(run, rec)
    return run.decisions[name]


def _check(rec):
    labels = [o["label"] for o in rec["options"]]
    seen_by_client = [rec["ask"]] + labels + [o.get("note") or "" for o in rec["options"]] + (
        rec["parts"] or [])
    wrong = [why for bad, why in (
        (not ID.fullmatch(rec["id"]), "an id is small letters, digits and dashes"),
        (rec["kind"] not in KINDS, "only %s may ask the client" % ", ".join(KINDS)),
        (rec["kind"] == "approval" and not rec["step"], "an approval belongs to a step of question 15"),
        (rec["kind"] == "problem" and not (len(rec["parts"] or ()) == 3 and all(rec["parts"])),
         "a problem needs what went wrong, what to do, and getting back on track"),
        (rec["kind"] == "money" and rec["recommended"], "money has no recommended answer"),
        (rec["kind"] != "money" and rec["recommended"] not in labels, "recommend one of the options"),
        (not rec["ask"] or len(rec["ask"].split()) > 25, "ask one sentence of 25 words or fewer"),
        (not 2 <= len(set(labels)) == len(labels) <= 4, "give 2 to 4 different options"),
        (any(len(o.split()) > 12 for o in labels), "an option is 12 words or fewer"),
        (any("_" in str(t) for t in seen_by_client), "no code names in what the client reads"),
    ) if bad]
    if wrong:
        raise ValueError("%s: %s" % (rec["id"], "; ".join(wrong)))
    import approval_send
    for text in seen_by_client:
        approval_send.check_text(text)                         # no file paths, no pages


def _put(run, rec, **more):
    """The file first: a question that only the ledger knows could never be answered."""
    folder = run.folder / FOLDER
    folder.mkdir(exist_ok=True)
    rec = {k: rec.get(k) for k in FIELDS}
    ledger._replace(folder / (rec["id"] + ".json"),
                    json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
    run.decision(rec.pop("id"), **dict(rec, **more))


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def read(run_dir, name):
    """The record as it stands now, first answer included, for any program."""
    folder = Path(run_dir) / FOLDER
    rec = _json(folder / (name + ".json")) if ID.fullmatch(name) else None
    first = _json(folder / (name + ".answer.json")) if rec and rec["status"] == "open" else None
    return dict(rec, status="answered", **first) if first else rec


def close(run, name):
    """It is solved and nobody has to answer any more: the credits are back, the photo came."""
    if run.decisions[name]["status"] == "open":
        _put(run, dict(run.decisions[name], status="closed"))


def remind(run, name):
    """The same card again in the chat. When that is due is not decided here."""
    if run.decisions[name]["status"] == "open":
        _put(run, dict(run.decisions[name], reminders=run.decisions[name]["reminders"] + 1))


def picked(run, name):
    """The option that was taken, of the last round, or None while the client is choosing."""
    d = run.decisions.get(name, {})
    while d.get("remade"):
        d = run.decisions.get(d["remade"][d["id"]], {})
    return next((o for o in d.get("options") or () if o["label"] == d.get("answer")), None)


# ── an answer ───────────────────────────────────────────────────────────────

def answer(run_dir, name, reply, place, clock=time.time):
    """Hand in the client's reply, in their own words or as the number of an option. Gives back
    {"saved": did it count, "say": what to tell the client}. Every place comes through here."""
    folder, rec = Path(run_dir) / FOLDER, read(run_dir, name)
    if rec is None:
        return {"saved": False, "say": "Nothing is waiting for an answer there."}
    if rec["status"] != "open":
        return {"saved": False, "say": "This was already answered. " + closing(rec)}
    waiting = folder / (name + ".change")                      # "Change it" came without the words
    option, words, say = understand(rec, reply, waiting.exists())
    if option is None:
        if say == WHAT:
            waiting.touch()
        return {"saved": False, "say": say}
    line = {"answer": option, "change_words": words, "answered_by": place,
            "answered_at": round(clock(), 3)}
    if not _first(folder / (name + ".answer.json"), line):
        return {"saved": False,
                "say": "This was already answered. " + closing(read(run_dir, name))}
    ledger.open_run(run_dir)                                   # a finished run may have work again
    return {"saved": True, "say": "Thank you. " + closing(dict(rec, status="answered", **line))}


def _first(path, line):
    """Make the file whole or not at all, and only if nobody was before us."""
    fd, new = tempfile.mkstemp(dir=str(path.parent), prefix=".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(line, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.link(new, str(path))
        return True
    except FileExistsError:
        return False
    finally:
        os.unlink(new)


NUMBERS = {"1": 1, "2": 2, "3": 3, "4": 4, "first": 1, "second": 2, "third": 3, "fourth": 4,
           "1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "two": 2, "three": 3, "four": 4, "last": 0}
YES = set("yes yeah yep ok okay sure looks look sounds good great love like perfect best".split())
AROUND = set("the a number option choice song version take picture please i ill want pick choose go "
             "with id lets it is its my favorite one that this thats and we all very so to me for "
             "thanks thank you".split())
YOU_PICK = ("you pick", "you choose", "you decide", "your pick", "up to you", "recommended",
            "the recommended one", "use the recommended answer", "whatever you think")


def _tokens(text):
    low = str(text).lower().replace("(recommended)", " ").replace("'", "").replace("’", "")
    return re.findall(r"[a-z0-9]+", low)


def understand(rec, reply, changing=False):
    """(the option, the client's change words, what to say when it does not fit)."""
    import client_yes
    labels, said = [o["label"] for o in rec["options"]], _tokens(reply)
    parts = {label: _tokens(label) for label in labels}
    change = next((x for x in labels if {"change"} & set(parts[x])), None)
    yes = next((x for x in labels if parts[x][0] == "yes"), None)
    no = next((x for x in labels if parts[x][0] == "no"), None)
    lost = (None, None, HELP if rec["recommended"] else HELP_YES_NO)

    if change and said[:1] == ["change"]:
        label = r"\W+".join(parts[change]) if said[:len(parts[change])] == parts[change] else ""
        words = re.sub(r"(?i)^\W*%s[\W_]*" % label, "", str(reply)).strip()
        return (change, words, None) if _tokens(words) != ["change"] and words else (None, None, WHAT)
    fits = [x for x in labels if parts[x] == said] or [
        x for x in labels if said and parts[x][:len(said)] == said]
    if len(fits) == 1:
        return fits[0], None, None
    if " ".join(t for t in said if t != "please") in YOU_PICK:
        return (rec["recommended"], None, None) if rec["recommended"] else (
            None, None, MONEY if rec["kind"] == "money" else lost[2])
    if changing and change and said:
        return change, str(reply).strip(), None
    left = [t for t in said if t not in AROUND and (yes or t not in YES)]
    if not left and re.fullmatch(r"(number |option |choice |song )?one", " ".join(said)):
        left = ["1"]
    if len(left) == 1 and (left[0] in NUMBERS or left[0].isdigit()):
        songs = [x for x in labels if x != change]
        n = NUMBERS.get(left[0], 99)
        option = songs[-1] if n == 0 else labels[n - 1] if n <= len(labels) else None
        return (None, None, WHAT) if option and option == change else (
            (option, None, None) if option else lost)
    plain = client_yes._YES | client_yes._FILLER | AROUND | set(" ".join(client_yes._PHRASES).split())
    if client_yes.is_yes(reply) and set(said) <= plain and (   # nothing in it that is not a yes
            rec["kind"] != "money" or set(said) & client_yes._EXPLICIT):
        option = yes or rec["recommended"]
        if option == no and set(said) & {"yes", "yeah", "yep", "yup"}:
            option = next(x for x in labels if x != no)        # "Want anything changed?" "Yes"
        return (None, None, WHAT) if option == change else (option, None, None)
    return lost


# ── what the client reads ───────────────────────────────────────────────────

def words(rec):
    """The card in plain lines, the same in every place."""
    if rec["parts"]:
        return "What went wrong: %s\nWhat to do: %s\nGetting back on track: %s" % tuple(rec["parts"])
    again = ["Here it is again, with your change."] if rec["round"] > 1 else []
    return "\n".join(again + [rec["ask"]] + ["%s: %s" % (o["label"], o["note"])
                                             for o in rec["options"] if o.get("note")])


def labels(rec):
    return [o["label"] + (" (recommended)" if o["label"] == rec["recommended"] else "")
            for o in rec["options"]]


def numbered(rec):
    told = ["%d. %s" % pair for pair in enumerate(labels(rec), 1)]
    count = [str(n) for n in range(1, len(told) + 1)]
    return "\n".join(told + ["Reply %s or %s." % (", ".join(count[:-1]), count[-1])])


def closing(rec):
    """What every other place says once it is over."""
    if rec["status"] == "closed":
        return "This is taken care of. Nothing is needed from you."
    again = " We will show it to you again." if rec["change_words"] and _items(rec) else ""
    return "Answered: %s.%s" % (rec["answer"], again)


def _items(rec):
    return [s["item"] for s in rec["show"] if s.get("item")]


def _to_read(rec):
    """The words of a script on the card itself; everything else is looked at or listened to."""
    texts = [s["file"] for s in rec["show"] if str(s.get("file")).endswith((".txt", ".md"))]
    return "\n\n".join(Path(t).read_text(encoding="utf-8").strip() for t in texts), [
        s for s in rec["show"] if s.get("file") and s["file"] not in texts]


def _links(rec):
    return [s["link"] for s in rec["show"] if s.get("link")]


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """Take in new answers, bring changed cards back, and keep every place up to date. True while
    a call is on its way or a client may still answer in a place that has to be looked at."""
    mine = [d for d in list(run.decisions.values()) if d.get("number")]
    for d in mine:
        if d["status"] == "open":
            first = _json(run.folder / FOLDER / (d["id"] + ".answer.json"))
            if first:
                remade = _remake(run, dict(d, **first)) if first.get("change_words") else None
                _put(run, dict(d, status="answered", **first), remade=remade)
        elif d.get("remade"):
            _come_back(run, d)
    mine = [d for d in list(run.decisions.values()) if d.get("number")]
    awake = any(d["status"] == "open" and run.clock() - d["opened_at"] < AWAKE_S for d in mine)
    return _show(run, mine) or awake


def _remake(run, rec):
    """Make what the card showed again, with the client's words, and everything that is a look at
    it or made from it. Gives back {old id: new id}, or None when there is nothing to make."""
    named = [int(n) for n in re.findall(r"(?i)\b(?:picture|photo|shot|song|number)\s*#?(\d+)",
                                        rec["change_words"])]
    wanted = [rec["show"][n - 1].get("item") for n in named if 0 < n <= len(rec["show"])]
    wanted = {i for i in wanted if i} or set(_items(rec))
    if not wanted:
        return None                                            # the asker does this change itself
    wanted |= {"prompt-" + i for i in wanted} & set(run.items)
    turn, new, copies = rec["round"] + 1, {}, []
    for item in list(run.items.values()):                      # a thing is listed before what needs it
        name = item["id"]
        if name in wanted or (item["kind"] in ("check", "timing", "picture")
                              and set(item["waits_for"]) & set(new)):
            new[name] = "%s-v%d" % (re.sub(r"-v\d+$", "", name), turn)
            copy = {"id": new[name], "kind": item["kind"], "counted": item.get("counted", True),
                    "note": item["note"], "remakes": name,
                    "waits_for": [new.get(w, w) for w in item["waits_for"]]}
            if "checks" in item:
                copy["checks"] = new.get(item["checks"], item["checks"])
            if name in wanted:
                copy.update(change_words=rec["change_words"],
                            note="%s. Your change: %s" % (item["note"], rec["change_words"]))
            copies.append(copy)
    new[rec["id"]] = "%s-%d" % (rec["card"], turn)
    run.add([c for c in copies if c["id"] not in run.items])   # some are there if we died here
    for item in list(run.items.values()):
        if item["status"] == "todo" and item["id"] not in new and set(item["waits_for"]) & set(new):
            run.note(item["id"], waits_for=[new.get(w, w) for w in item["waits_for"]])
    return new


def _come_back(run, d):
    """Everything is made again: show the card again. When one item holds several takes only the
    asker knows them apart, so the asker asks again."""
    new, items = d["remade"], _items(d)
    if new[d["id"]] in run.decisions or len(set(items)) < len(items) or any(
            run.items[n]["status"] != "done" for old, n in new.items() if old != d["id"]):
        return
    ask(run, d["card"], d["options"], recommended=d["recommended"], parts=d["parts"],
        kind=d["kind"], step=d["step"], ask=d["ask"], show=[
            dict(s, item=new[s["item"]], file=run.items[new[s["item"]]]["file"])
            if s.get("item") in new else s for s in d["show"]])


# ── the places ──────────────────────────────────────────────────────────────

_calls = {}             # (run folder, place) -> the visit on its way, or the last one


def _says(d, place):
    """What the place should be showing. A phone notice is sent once and never taken back."""
    if place == "phone notice":
        return "open"
    return "open %d" % d["reminders"] if d["status"] == "open" and place == "chat" else (
        "open" if d["status"] == "open" else "over")


def _behind(d, place):
    mark = (d.get("shown") or {}).get(place)
    return d["status"] == "open" if mark is None else mark["says"] != _says(d, place)


def _show(run, mine):
    """One visit at a time to each place, each on its own thread, so a slow one holds up nothing."""
    now, busy = run.clock(), False
    signs = [(d["id"], d["status"], d["reminders"]) for d in mine]
    for place in FACES:
        key = (str(run.folder), place)
        call = _calls.get(key, {"signs": None})
        if "thread" in call:
            if call["thread"].is_alive():
                busy = True
                continue
            del call["thread"]
            for name, mark in call["news"].items():
                run.decision(name, shown=dict(run.decisions[name].get("shown") or {},
                                              **{place: mark}))
            if call["error"] and call["error"] != call["was"]:
                run.log("place", place=place, error=call["error"])
        todo = [dict(d) for d in mine if _behind(d, place) or (d["status"] == "open"
                                                               and FACES[place][1])]
        if todo and (call["signs"] != signs or now >= call["due"]):
            call = {"signs": signs, "news": {}, "due": now + LOOK_EVERY_S, "error": None,
                    "was": call.get("error")}
            call["thread"] = threading.Thread(target=_visit, daemon=True, args=(
                call, run.folder, place, todo, run.clock))
            _calls[key] = call
            call["thread"].start()
            busy = True
    return busy


def _visit(call, folder, place, todo, clock):
    show, look = FACES[place]
    for d in todo:
        mark = (d.get("shown") or {}).get(place)
        try:
            if _behind(d, place):
                mark = show(folder, d, mark or {})
                if mark is None:                               # this run has no such place
                    call["due"] += AWAY_S
                    return
                call["news"][d["id"]] = dict(mark, says=_says(d, place))
            elif look:
                reply = look(folder, d, mark)
                if reply:
                    answer(folder, d["id"], reply, place, clock)
        except Exception as why:                               # noqa: BLE001 - tried again soon
            call["error"] = "%s: %r" % (d["id"], why)


def told(run, name):
    """True once every place has been handed it, or has said it is not connected."""
    calls = [_calls.get((str(run.folder), place), {"signs": ()}) for place in FACES]
    return all("thread" not in c and name in [s[0] for s in c["signs"]] for c in calls)


def _page(folder, d, mark):
    """The mini app. The service knows three kinds of card, so every question is a "script" card
    with two or more choices, and its closing is the next version with the one choice "Answered".
    shortcut: until the service has a kind "decision" of its own."""
    from choice_card.intake_card import channel_send
    if not channel_send.studio_order(str(folder)):
        return None
    version = 2 * d["number"] - 1
    if d["status"] != "open":
        channel_send.studio_send(str(folder), "script", version + 1, closing(d), choices=[
            {"n": version, "label": "Answered"}])
        return {}
    text, files = _to_read(d)
    kinds = [(s, mimetypes.guess_type(s["file"])[0] or "") for s in files]
    channel_send.studio_send(
        str(folder), "script", version,
        "\n".join([words(d)] + ([text] if text else []) + _links(d))[:20000],
        files=[{"path": s["file"], "content_type": kind, "name": "%d-%s" % (n, re.sub(
            r"[^A-Za-z0-9._-]", "-", os.path.basename(s["file"]))[-70:])}
               for n, (s, kind) in enumerate(kinds, 1) if kind.startswith(("image/", "audio/"))],
        choices=[{"n": n, "label": label} for n, label in enumerate(labels(d), 1)])
    return {}


def _page_answer(folder, d, mark):
    from choice_card.intake_card import channel_send
    order = channel_send.studio_order(str(folder))
    channel_send._bridge_publish()                             # puts the bridge on the path
    import approvals_bridge
    return approvals_bridge.answer(order["base_url"], channel_send._bridge_key(),
                                   order["order_id"], "script", 2 * d["number"] - 1)


#: The chats that draw buttons, and the chats that can change a sent message (OpenClaw's own list).
BUTTONS = ("telegram", "discord", "slack", "mattermost", "msteams", "feishu")
EDITS = ("telegram", "discord", "slack", "matrix", "msteams")


def _chat(folder, d, mark):
    """One message in the client's chat: buttons where the app has them, numbers where not."""
    from choice_card.intake_card import channel_send, delivery_outbox, intake_card
    origin = delivery_outbox.load_origin(str(folder)) or {}
    channel, chat = origin.get("channel"), origin.get("conversation_id")
    if channel in (None, "studio", "terminal") or not chat:
        return None
    where = {"account": origin.get("account_id") or None,
             "thread_id": origin.get("thread_id") or None}
    sent = mark.get("messages", [])

    def send(text, media=(), more=()):
        argv = intake_card.channel_send_argv(channel, chat, text, media=media, **where)
        return channel_send._run_send(argv + list(more)).get("message_id")

    if d["status"] == "open":
        text, files = _to_read(d)
        if len(text) > 3000:                                   # too long for one message
            files, text = d["show"], ""
        lines = (["Still waiting on you. Your video is saved."] if d["reminders"] else []) + [
            words(d)] + ([text] if text else []) + _links(d)
        more = []
        if channel in BUTTONS:
            more = ["--presentation", json.dumps({"blocks": [{"type": "buttons", "buttons": [
                {"label": label, "action": {"type": "callback", "value": "ds:%s:%s:%d" % (
                    _tag(folder), d["id"], n)}} for n, label in enumerate(labels(d), 1)]}]})]
        else:
            lines.append(numbered(d))
        got = send("\n".join(lines), [s["file"] for s in files if s.get("file")], more)
        return {"messages": sent + [got] if got else sent}
    text, changed = "%s\n%s" % (d["ask"], closing(d)), 0
    for message in sent if channel in EDITS else ():           # this takes the buttons away too
        argv = intake_card.channel_send_argv(channel, chat, text, **where)
        argv[2:3] = ["edit", "--message-id", str(message)]
        try:
            channel_send._run_send(argv)
            changed += 1
        except Exception:                                      # noqa: BLE001 - too old to change
            continue
    if not changed and str(d["answered_by"]).lower() != channel:
        send(text)
    return {"messages": sent}


#: Until the board has one card per run, a question sits on the stage card it is about.
STAGE = {"script-ok": "script-lyrics", "song-choice": "music", "sound-ok": "music",
         "pictures-ok": "image-keyframes", "quick-test": "final-qc", "delivery": "delivery",
         "problem": "qc-retakes"}


def _stage(d):
    return STAGE.get(d["card"]) or STAGE.get(d["kind"], "video-generation")


def _on_board(d):
    return ("%s\n%s" % (words(d), numbered(d)))[:500]


def _board(folder, d, mark):
    """The Command Center: the card stands on "blocked, needs you" with the question on it."""
    import approval_send
    import media_campaign_adapter as board
    from batch_mode.batch import STAGES
    out, job = approval_send._card_outbox(str(folder))
    if out is None:
        return None
    try:
        if d["status"] == "open":
            board.ensure(out, job, approval_send._run_title(str(folder)),
                         [{"slug": s[0]} for s in STAGES], run_dir=str(folder))
            board.park(out, job, _stage(d), "drama-studio", _on_board(d),
                       reason="waiting for the client: " + d["id"])
        else:
            board.release(out, job, _stage(d), "drama-studio", "%s: %s" % (d["id"], closing(d)))
        if board.flush(out)["pending"]:
            raise OSError("the board did not take it yet")
    finally:
        out.db.close()
    return {}


def _board_answer(folder, d, mark):
    import approval_send
    import media_campaign_adapter as board
    out, job = approval_send._card_outbox(str(folder))
    try:
        for row in board.card_answers(out, job):
            if (row.get("stage_slug") == _stage(d) and row.get("answer") and row.get("answered_at")
                    and str(row.get("question")).split() == _on_board(d).split()):
                at = datetime.datetime.fromisoformat(row["answered_at"].replace("Z", "+00:00"))
                if at.tzinfo is None:
                    at = at.replace(tzinfo=datetime.timezone.utc)
                if at.timestamp() + 0.002 >= d["opened_at"]:   # not an answer to an older question
                    return row["answer"]
    finally:
        out.db.close()
    return None


#: A function (run folder, words) that sends one notice to the client's phone. None: off, as today.
phone_notice = None


def _notice(folder, d, mark):
    if phone_notice is None:
        return None
    phone_notice(folder, d["ask"])
    return {}


#: place -> (show it, or its end, there; look for an answer there). The question box is not here:
#: an agent has to pop it up, so the agent asks for it with question_box().
FACES = {"mini app": (_page, _page_answer), "chat": (_chat, None),
         "Command Center": (_board, _board_answer), "phone notice": (_notice, None)}


# ── the agent's side ────────────────────────────────────────────────────────

def _all(run_dir):
    found = [read(run_dir, p.stem) for p in (Path(run_dir) / FOLDER).glob("*.json")]
    return sorted((r for r in found if r), key=lambda r: r["number"])


def question_box(run_dir, typed=False, clock=time.time):
    """What an agent shows in the built-in question box now: {"ask": cards, "answered": lines}.
    `typed` says the client has just written something: that is noted, and what is open comes
    first. With nothing typed for 10 minutes the client is away and nothing pops up."""
    seen, now = Path(run_dir) / FOLDER / ".typed", clock()
    if typed:
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.touch()
        os.utime(seen, (now, now))
    if not seen.exists() or now - seen.stat().st_mtime >= AT_KEYBOARD_S:
        return {"ask": [], "answered": []}
    cards = _all(run_dir)
    return {"ask": [{"id": r["id"], "above": [{"label": s.get("label") or "Look here",
                                               "link": s.get("link") or Path(s["file"]).as_uri()}
                                              for s in r["show"] if s.get("link") or s.get("file")],
                     "question": {"question": words(r), "header": "Your video", "multiSelect": False,
                                  "options": [{"label": label, "description": o.get("note") or ""}
                                              for label, o in zip(labels(r), r["options"])]}}
                    for r in cards if r["status"] == "open"],
            "answered": ["%s %s" % (r["ask"], closing(r)) for r in cards
                         if r["status"] == "answered" and r["answered_by"] != "question box"
                         and now - r["answered_at"] < AT_KEYBOARD_S]}


def _tag(run_dir):
    return hashlib.sha256(Path(run_dir).name.encode()).hexdigest()[:8]


def hand_in(reply, place, run_dir=None, name=None):
    """answer() for an agent that has only what came out of the chat: a tap names its own run and
    question; words go to the one open question of the run."""
    tap = re.search(r"ds:([0-9a-f]{8}):([a-z0-9-]+):(\d)", reply)
    if tap:
        runs = [str(p.parent) for p in ledger.run_root().glob("*/" + FOLDER)] + ledger.open_runs()
        run_dir = next((r for r in runs if _tag(r) == tap[1]), run_dir)
        name, reply = tap[2], tap[3]
    waiting = [r for r in _all(run_dir or "") if r["status"] == "open"] if not name else []
    if not name and len(waiting) != 1:
        return {"saved": False, "say": "\n".join(
            ["More than one thing is waiting for you. Which one is this about?"]
            + [r["ask"] for r in waiting]) if waiting else "Nothing is waiting for an answer."}
    return answer(run_dir or "", name or waiting[0]["id"], reply, place)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="engine.decisions", description="Questions to the client.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    box = sub.add_parser("box", help="What to pop up in the question box now, as JSON.")
    box.add_argument("--run-dir", required=True)
    box.add_argument("--typed", action="store_true", help="The client has just typed something.")
    box.add_argument("--wait", action="store_true", help="Come back when there is something to ask.")
    say = sub.add_parser("answer", help="Hand in the client's reply. Exit 0: saved. Exit 2: not "
                         "saved; tell the client what `say` holds.")
    say.add_argument("--reply", required=True, help="The client's words, or the tapped ds:... value.")
    say.add_argument("--place", required=True, help="Telegram, question box, ...")
    say.add_argument("--run-dir")
    say.add_argument("--id", help="The question, when more than one is open.")
    a = ap.parse_args(argv)
    if a.cmd == "box":
        out = question_box(a.run_dir, a.typed)
        while a.wait and not out["ask"]:
            time.sleep(2)
            out = question_box(a.run_dir)
    else:
        out = hand_in(a.reply, a.place, a.run_dir, a.id)
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("saved", True) else 2


if __name__ == "__main__":
    sys.exit(main())
