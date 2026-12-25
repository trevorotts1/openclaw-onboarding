"""pictures.py - the words, the maker and the face-match look of every reference picture.

R-REF-5  The face is made first and every other picture of that person is made from it. People
         together are always made on Nano Banana 3. One more look at each picture of one person:
         the face picture and that picture side by side, "Is this the same person?" On a no the
         picture goes down the ladder.
R-REF-6  The client picks GPT Image 2.6 or Nano Banana 3; model_for() is the rule table that picks
         Flare or Sunburst inside GPT Image 2.6.
R-REF-7  Seven templates (templates/picture-*.md), filled from the bible, are the writers' briefs. A
         prompt is 600 to 1,500 characters, and all of them are written at once.

Which pictures there are, and what each is made from, is reference_planner.py's list: the pictures
an item waits for are the pictures it is made from. writers.py writes the words, sender.py sends.
This part only puts things on the items:
    prompt item     brief, min_chars, max_chars
    picture item    request, once its words and the pictures it is made from are there. When the
                    ladder changes the maker, the request is mended to that maker's own fields.
                    same_person {"file", "face", "same"}: what the face-match look said
    check item      "same-person" in waits_for while the face-match look is still to come, so
                    eyes.py's own look starts after it. Without a vision model neither is there.
With a spending limit and a maker the model list has no price for, the client is asked once and
nothing goes to that maker before a Yes (R-DEC-6).
"""
from __future__ import annotations

import mimetypes
from pathlib import Path

from . import decisions, eyes, ladder, reference_planner, story, writers

MIN_CHARS, MAX_CHARS = 600, writers.PICTURE_CHARS          # R-REF-7
TEMPLATES = Path(__file__).resolve().parent / "templates"
#: What reference_planner.py calls a picture -> the template its words are written from.
TEMPLATE = {"face": "face", "body": "body", "place": "place", "prop": "prop", "product": "prop",
            "style": "style", "group": "group", "view": "view"}
FLARE = ("product", "cover", "end-card")                   # R-REF-6: words that must be read
FIELDS = ("input_urls", "image_input")                     # what a maker calls the pictures fed in
PRICE, SAME = "money-picture-price", "same-person"

RULES = ("Write one paragraph of %d to %d characters that says only what is seen, in plain words and "
         "whole sentences. Write names the way they stand here, in capitals, and no other word in "
         "capitals. Use nobody and nothing that is not in the bible.")
SAME_PROMPT = (
    "SAME PERSON: %s.\n"
    "The first picture is the face picture of %s. The second is another picture made of %s. Where "
    "it does not show the face, go by hair, skin, age and build.\n"
    'Is this the same person? yes or no. Answer as one JSON object: {"same": "yes" or "no"}')


# ── what the list says about a picture ──────────────────────────────────────

def _chain(run, item):
    """This picture, then the one it is made again from, back to the planner's own."""
    chain = [item]
    while chain[-1].get("remakes") in run.items:
        chain.append(run.items[chain[-1]["remakes"]])
    return chain


def _parts(run, item):
    """(the item with its words, the pictures it is made from, in the order they are sent)."""
    waits = [run.items[name] for name in item["waits_for"] if name in run.items]
    given, first = [w for w in waits if w["kind"] == "picture"], _chain(run, item)[-1]
    if first.get("photo") and first is not item:           # a client's own photo, changed
        given.insert(0, first)
    return next((w for w in waits if w["id"].startswith("prompt-")), None), given


# ── the words (R-REF-7) ─────────────────────────────────────────────────────

def _facts(bible, names, outfits):
    """What the bible says about these people, places and things, a line each."""
    said = {}
    for person in bible["characters"]:
        lines = ["%s: %s." % (field.capitalize(), person[field].strip(" ."))
                 for field in ("age", "face", "hair", "build") if person[field]]
        if outfits and person["outfits"]:
            lines.append("Outfits: %s." % "; ".join(person["outfits"]))
        said[person["name"]] = " ".join(lines)
    for thing in bible["places"] + bible["props"] + bible["product"]:
        said[thing["name"]] = thing["text"]
    return "\n".join("%s. %s" % (name, said[name]) for name in names if name in said)


def brief(run, item, bible_text, longest=MAX_CHARS):
    """The writer's brief for one picture: its template, filled from the bible."""
    chain, bible = _chain(run, item), story.parse(bible_text)
    row, places = chain[-1], [place["name"] for place in bible["places"]]
    names = list(row["who"] or places[:1])                 # the style picture is of the first place
    names += [p for p in places if p not in names and reference_planner._in(p, row["label"])]
    fill = {"label": row["label"], "look": bible["look"], "rules": RULES % (MIN_CHARS, longest),
            "facts": _facts(bible, names, row["shot"] in ("group", "view")),
            "given": "", "scene": "", "change": ""}
    given = [_chain(run, one)[-1] for one in _parts(run, item)[1]]
    if given:
        fill["given"] = ("The picture maker is shown: %s Whoever and whatever is in there stays the "
                         "same." % reference_planner.legend(given))
    if row.get("scene"):
        fill["scene"] = "It is for this scene: %s Why: %s" % (
            bible["story"][row["scene"] - 1], row.get("why"))
    changes = [one["change_words"] for one in chain[::-1] if one.get("change_words")]
    if changes:
        fill["change"] = "The client asked for this change, do it: " + " Then: ".join(changes)
    text = (TEMPLATES / ("picture-%s.md" % TEMPLATE[row["shot"]])).read_text(encoding="utf-8")
    return "\n".join(line for line in text.format(**fill).splitlines() if line.strip())


# ── the maker and the request (R-REF-5, R-REF-6) ────────────────────────────

def model_for(pick, shot, made_from):
    """The model id of a picture. `pick` is the client's picture maker (or any model id of it),
    `made_from` the pictures fed in. A product, a cover with words and end-card art are Flare; a
    face, every picture made from another one and everything else are Sunburst."""
    if shot == "group" or pick == ladder.NANO:
        return ladder.NANO
    return "gpt-image-2-6/%s-%s" % (
        "flare" if shot in FLARE and not made_from else "sunburst",
        "image-to-image" if made_from else "text-to-image")


def _request(lists, model, words, files):
    """The request in this maker's own fields, or None when the model list has no such maker or it
    takes fewer pictures."""
    row = ladder._row(lists, "image", model)
    if row is None or len(files) > (row.get("reference_images_max") or 0):
        return None
    asks = {"prompt": words, "resolution": row["resolutions"][0]}      # the size the price counts
    if files:
        asks[next(f for f in FIELDS if f in row["control_fields"])] = files
    return {"model": model, "input": asks}


def _unpriced(run, lists, request):
    return (ladder.spend_limit_usd(run) is not None
            and ladder.twin_price_usd(run, {"request": request}, lists) is None)


def _said_yes(run):
    """Did the client say yes to a price nobody knows? Asked here once, unless the planner's card
    named the pictures already (it does when it had no total at all)."""
    told = run.decisions.get(reference_planner.MONEY)
    if told and (run.items.get(reference_planner.LIBRARY) or {}).get("run_price_usd") is None:
        return ladder._yes_answer(told)
    card = run.decisions.get(PRICE)
    if card is None:
        from intake_preflight.factory import client_message    # the one list of client words
        money = client_message("problem-more-money",
                               {"limit": "$%.2f" % ladder.spend_limit_usd(run)})
        card = decisions.ask(run, PRICE, kind="money", ask=money["what_to_do"], options=["Yes", "No"],
                             parts=[client_message("UNKNOWN_PRICE")["what_went_wrong"],
                                    money["what_to_do"], money["getting_back_on_track"]])
    return card["status"] == "answered" and ladder._yes_answer(card)


def _prepare(run, item, lists):
    """Put the request on a picture that may be sent, or mend the one the ladder has changed."""
    shot, (prompt, given) = _chain(run, item)[-1]["shot"], _parts(run, item)
    had, own = item.get("request") or {}, run.order.get("picture_maker")
    words = (had.get("input") or {}).get("prompt") or story._item_text(prompt or {})
    files = [{"file": one["file"]} for one in given]
    request = _request(lists, model_for(had.get("model") or own, shot, given), words, files)
    if had and (request is None or _unpriced(run, lists, request)):    # the ladder's other maker
        request = _request(lists, model_for(own, shot, given), words, files)       # is no way out
    if request is None or not words:
        why = "no picture maker in the model list, or no words, for this picture"
        if item.get("error") != why:
            run.note(item["id"], error=why)
    elif request != had and (had or not _unpriced(run, lists, request) or _said_yes(run)):
        run.note(item["id"], request=request, error=None)


# ── the face-match look (R-REF-5) ───────────────────────────────────────────

class SamePerson(eyes.Eyes):
    """One question about the face picture and one other picture of that person, asked before the
    usual look. It waits for a face that has passed its own look."""

    def work(self, run):
        here = str(run.folder)
        with self.lock:                                    # first: a look that ends during this turn
            going = any(key[0] == here for key in self.busy)          # has news for the next one
        looks = {i["checks"]: i for i in list(run.items.values()) if i["kind"] == "check"
                 and i["status"] in ("todo", "ready", "retry") and "checks" in i}      # still to come
        for item in list(run.items.values()):
            look, key = looks.get(item["id"]), (here, item["id"])
            with self.lock:
                if item["kind"] != "picture" or look is None or key in self.busy:
                    continue
            face = self._face(run, item)
            if face is None:
                continue
            landed = item["status"] == "landed"
            asked = landed and (item.get("same_person") or {}).get("file") == item["file"]
            hold = not asked and eyes._vision(run, eyes._writer(run, item)) is not None
            waits = [w for w in look["waits_for"] if w != SAME] + [SAME] * hold
            if waits != look["waits_for"]:
                run.note(look["id"], waits_for=waits)
            if (hold and landed and face["status"] == "done"
                    and run.clock() >= (item.get("same_again_at") or 0)):
                with self.lock:
                    self.busy.add(key)
                self._start(run, key, look["id"], item["id"])
                going = True
        return going

    @staticmethod
    def _face(run, item):
        """The face picture this one is made from, when it is a picture of one person."""
        given = _parts(run, item)[1]
        alone = given and len(_chain(run, item)[-1].get("who") or ()) == 1
        return given[0] if alone and _chain(run, given[0])[-1].get("shot") == "face" else None

    def _look(self, run, check_id, target_id):
        item, face = run.items[target_id], self._face(run, run.items[target_id])
        who, tries = _chain(run, item)[-1]["who"][0], int(item.get("same_tries") or 0) + 1
        same, trouble, silent = None, "the answer could not be read", False
        try:
            words, paid = eyes._ask(
                eyes._vision(run, eyes._writer(run, item)), SAME_PROMPT % (target_id, who, who),
                [eyes._data_url(path, mimetypes.guess_type(str(path))[0] or "image/png")
                 for path in (eyes._path(run, face), eyes._path(run, item))])
            same = eyes._yes((eyes._json_answer(words) or {}).get("same"))
            if paid is not None:
                run.note(check_id, cost=(run.items[check_id].get("cost") or 0) + paid)
        except eyes._Again as why:                         # the road: asked again until it answers
            trouble, silent = str(why), True
        except OSError as why:
            trouble = "a picture could not be read: %s" % why
        if same is None and (silent or tries < eyes.UNREADABLE_TRIES):
            gap = eyes.LOOK_AGAIN_S[min(tries, len(eyes.LOOK_AGAIN_S)) - 1]
            run.note(target_id, same_tries=tries, same_error=trouble,
                     same_again_at=run.clock() + gap)
            return
        facts = {"same_tries": 0, "same_again_at": None, "same_person": {
            "file": item["file"], "face": face["file"], "same": same}}
        if same is False:
            run.move(target_id, "check_failed", "retry",
                     error="look failed: not the same person as the face picture", **facts)
        else:                                              # no answer to be had is no reason to pay
            run.note(target_id, **facts)                   # for one more picture: eyes.py looks on


_same_person = SamePerson()


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """The engine's turn (ledger.py): it runs before the sender's and the writers' in every beat.
    True while a face-match look is on its way."""
    bible_text = story._item_text(run.items.get(story.BIBLE) or {})
    mine = [i for i in list(run.items.values()) if i["kind"] == "picture" and i["status"] in (
        "todo", "ready") and _chain(run, i)[-1].get("shot") in TEMPLATE]
    if bible_text and mine:
        lists = ladder._catalogs()
        for item in mine:
            prompt, given = _parts(run, item)
            if prompt and prompt["status"] == "todo" and not prompt.get("brief"):
                row = ladder._row(lists, "image", model_for(
                    run.order.get("picture_maker"), _chain(run, item)[-1]["shot"], given)) or {}
                longest = min(MAX_CHARS, row.get("owner_prompt_cap_chars")
                              or row.get("vendor_hard_cap_chars") or MAX_CHARS)
                run.note(prompt["id"], brief=brief(run, item, bible_text, longest),
                         min_chars=MIN_CHARS, max_chars=longest)
            if item["status"] == "ready":
                _prepare(run, item, lists)
    for item in list(run.items.values()):                  # the ladder's rewrite of a picture prompt
        if (item["kind"] == "text" and item["status"] == "todo" and not item.get("min_chars") and (
                run.items.get(item.get("rewrite_for")) or {}).get("kind") == "picture"):
            run.note(item["id"], min_chars=MIN_CHARS)
    return _same_person.work(run)
