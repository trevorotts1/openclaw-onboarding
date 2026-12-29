"""reference_planner.py - the reference pictures of a run, and which of them each piece gets.

R-REF-1  The pictures are one library, made once and shared by every piece. It comes from the
         story alone: how many pieces the video has changes nothing in it.
R-REF-2  The floor is always made: for each person a face and a full body in each outfit (2 at
         most), each place (by day and by night when the story shows both), each key prop and
         product, one style picture. On top come the pictures the reference plan adds, one line
         each with the scene that needs it and why; a line without them is refused. People who
         share a scene get one picture together.
R-REF-3  The AI picks the pictures of each piece, as many as it wants, up to the number the model
         list gives the video maker. A piece that carries on the one before gets one fewer: the
         last frame of that one goes along. When it is too many, _fit() drops them in the rule's
         order and a plain note says what was left out.
R-REF-4  legend() names every picture; legend_problems() holds a prompt and a request against it.
R-REF-8  A client's photo is the face, or the product picture, and no picture is made for it.
R-REF-9  price() counts the real pictures before the first one is asked for. Over the client's
         limit is one money question, and nothing is sent until it is answered.

The words are ordinary text items (writers.py writes them, another model checks them):
    reference-plan          the pictures to add, from the bible and every scene
    prompt-pictures-NN      the pictures video piece NN gets, from the library and the cut plan
and one free item, `library`, is the gate: every picture and every sound waits for it. It lands
when the pictures are in the list and the money is settled.

On a picture item: shot, who, label, and for an added one scene and why. On a clip item:
reference_pictures [{"id", "kind", "label", "file"}] in the order they are sent, legend, and
pictures_note. The cut plan's file is read as {"pieces": [...]}; a piece with "continuous": true
carries on the one before it.

What the order may hold. Photos are files, a full path or one from the run folder:
    star_photos, product_photos    as questions.json names them
    people                         [{"name", "photo"}], the rows under "How many main characters?"
    picture_maker, video_model     what the client picked under "Which tools?"
"""
from __future__ import annotations

import collections
import json
import re
from decimal import ROUND_HALF_UP, Decimal

from . import decisions, ladder, song, story

PLAN, LIBRARY, CUTS, MONEY = "reference-plan", "library", "cut-plan", "money-pictures"
CLIP, PICK = "prompt-clip-", "prompt-pictures-"
SMALLEST = 3                   # R-REF-3: the smallest set a piece gets; the top is in the model list
PLAN_CHARS = 12000             # room for every line the AI wants; it is no count of pictures
REMAKES = "1.15"               # R-PRICE-1: 15 percent for remakes

#: The kinds of picture in the library, and what the client's note calls one of them.
SHOTS = {"face": "face", "body": "full-body picture", "view": "extra view",
         "group": "group picture", "place": "place picture", "prop": "prop picture",
         "product": "product picture", "style": "style picture"}

PLAN_BRIEF = """Name the reference pictures to add so that every scene comes out really well.
These are made already, do not ask for them again: %s.
Read every numbered scene of the story. Pictures worth adding: a side view and a three-quarter
view of a face, a key expression such as crying or laughing, an outfit from behind, a second angle
of a room, a close view of a prop, a hand holding the product.
Write one line for each picture, in four parts with a | between them:
NAME | what the picture shows | scene 2 | why that scene needs it
NAME is one person, place or thing, written as in the bible. For people together write NAME + NAME.
Add as many as the scenes need, and none that no scene needs. When nothing is needed, write:
no extra pictures"""

PICK_BRIEF = """Pick the reference pictures for video piece %s. They keep the people, the places
and the things in it looking the same.
Pick for the best result, not to fill every slot. A quiet scene with one person may need 6, two
people in two places 12, a crowded scene 20 or more. The smallest set is %d. This video maker takes
%d at most. One known weak spot: faces were seen to change late in 45-second clips that used every
slot.
Write one picture id on each line, the most important first. Then, when some people are only in the
background, one last line: background: NAME, NAME
The pictures:
%s
This piece, from the cut plan: %s"""


def _in(name, text):
    """Is this bible name in the text, written the way the bible writes it?"""
    return bool(re.search(r"(?<!\w)%s(?!\w)" % re.escape(name), str(text or "")))


# ── the library (R-REF-1, R-REF-2, R-REF-8) ─────────────────────────────────

def _row(name, shot, who, label, **more):
    return dict({"id": name, "shot": shot, "who": list(who), "label": label.strip(" .")}, **more)


def _times(text):
    """Which of day and night the bible says a place is shown in."""
    said = re.findall(r"(?i)\b(day|night)\s*:\s*(.*?)(?=\b(?:day|night)\s*:|$)", text)
    return sorted({when.lower() for when, words in said if story._value_ok(words)})


def floor(bible_text):
    """The pictures every run makes: the table of R-REF-2, row by row."""
    bible, rows = story.parse(bible_text), []
    for n, person in enumerate(bible["characters"], 1):
        name = person["name"]
        rows.append(_row("face-%02d" % n, "face", [name], name + ", face"))
        for k, outfit in enumerate(person["outfits"][:story.MAX_OUTFITS] or [""]):
            rows.append(_row("body-%02d%s" % (n, "-%d" % (k + 1) if k else ""), "body", [name],
                             "%s, full body%s" % (name, outfit and ", " + outfit)))
    for n, place in enumerate(bible["places"], 1):
        for k, when in enumerate(_times(place["text"]) or [""]):
            rows.append(_row("place-%02d%s" % (n, "-" + when if k else ""), "place",
                             [place["name"]], "the %s%s" % (place["name"], when and ", by " + when)))
    products = [thing["name"] for thing in bible["product"]]
    props = [thing["name"] for thing in bible["props"] if thing["name"] not in products]
    for shot, names in (("prop", props), ("product", products)):
        rows += [_row("%s-%02d" % (shot, n), shot, [name], "the " + name)
                 for n, name in enumerate(names, 1)]
    return rows + [_row("style-01", "style", [], "the style picture")]


def _together():
    """How many known people fit in one picture: the slots the group picture's maker has."""
    row = ladder._row(ladder._catalogs(), "image", ladder.NANO) or {}
    return (row.get("reference_images_max_by_kind") or {}).get("character") or 0


def extras(bible_text, plan_text):
    """(the pictures on top of the floor, [the lines that were refused and why])."""
    bible, slots = story.parse(bible_text), _together()
    people = [person["name"] for person in bible["characters"]]
    known = {name.upper(): name for names in story.names(bible_text).values() for name in names}
    rows, refused, count = [], [], collections.Counter()
    there = {r["label"] for r in floor(bible_text)}   # a line repeating a floor picture is refused too

    def add(shot, who, label, scene, why):
        count[shot] += 1
        rows.append(_row("%s-%02d" % (shot, count[shot]), shot, who, label, scene=scene, why=why))

    for line in str(plan_text or "").splitlines():
        line = line.strip(" \t-*•")
        if not line or line.lower().startswith("no extra"):
            continue
        of, shows, scene, why = ([part.strip() for part in line.split("|")] + [""] * 4)[:4]
        who = [known.get(name.strip(" *").upper()) for name in of.split("+")]
        number = re.search(r"\d+", scene)
        label = "%s, %s" % (" and ".join(map(str, who)) if set(who) <= set(people)
                            else "the %s" % who[0], shows)
        bad = next((words for wrong, words in (
            (None in who, "it is of nobody and nothing in the bible"),
            (not number or not 1 <= int(number[0]) <= len(bible["story"]),
             "it names no scene of the story"),
            (not story._value_ok(why), "it does not say why the scene needs it"),
            (not story._value_ok(shows), "it does not say what it shows"),
            (len(who) > 1 and not (len(set(who)) == len(who) <= slots and set(who) <= set(people)),
             "a picture together is of 2 to %d different people" % slots),
            (label.strip(" .") in there or label.strip(" .") in [r["label"] for r in rows],
             "it is there already"),
        ) if wrong), None)
        if bad:
            refused.append({"line": line, "why": bad})
        else:
            add("group" if len(who) > 1 else "view", who, label, int(number[0]), why)

    shown = {frozenset(r["who"]) for r in rows if r["shot"] == "group"}
    for n, beat in enumerate(bible["story"], 1):
        cast = [name for name in people if _in(name, beat)]
        if 1 < len(cast) <= slots and frozenset(cast) not in shown:
            shown.add(frozenset(cast))
            where = next((p["name"] for p in bible["places"] if _in(p["name"], beat)), None)
            add("group", cast, "%s together%s" % (" and ".join(cast), ", in the " + where
                                                  if where else ""), n, "They share this scene.")
    return rows, refused


def _photos(rows, order):
    """R-REF-8: the client's photos take the place of the pictures they show. The star is the
    first person of the order; a second photo of the same thing is one more view of it."""
    people, faces = list(order.get("people") or ()), [r for r in rows if r["shot"] == "face"]
    things = [r for r in rows if r["shot"] == "product"] or [r for r in rows if r["shot"] == "prop"]
    given = [(0, photo) for photo in order.get("star_photos") or ()]
    given += [(n, person["photo"]) for n, person in enumerate(people) if person.get("photo")]
    pairs = []
    for n, photo in given:
        name = str(people[n].get("name") or "").strip().upper() if n < len(people) else ""
        named = [r for r in faces if r["who"][0].upper() == name]
        pairs += [(row, photo) for row in (named or faces[n:])[:1]]
    pairs += [(row, photo) for photo in order.get("product_photos") or () for row in things[:1]]
    for n, (row, photo) in enumerate(pairs, 1):
        if row.get("photo"):
            rows.append(_row("%s-photo-%d" % (row["id"], n), "view", row["who"],
                             "%s, another photo" % re.sub(", face$", "", row["label"]), photo=photo))
        else:
            row["photo"] = photo
    return rows


def in_order(rows):
    """The order of every legend: people on a client's own photo first, then person by person with
    the face first, people together after the last of them, places and things, the style last."""
    first, own = {}, {r["who"][0] for r in rows if r["shot"] == "face" and r.get("photo")}
    for n, row in enumerate(rows):
        if len(row["who"]) == 1:
            first.setdefault(row["who"][0], n)

    def place(row):
        at = [first.get(name, 0) for name in row["who"]] or [len(rows)]
        return not (row["who"] and set(row["who"]) <= own), max(at), len(at) > 1

    return sorted(rows, key=place)


def library(bible_text, plan_text="", order=None):
    """(every picture of the run in legend order, the refused lines). A row with a `photo` is the
    client's own; a row with a `scene` was added to the floor."""
    more, refused = extras(bible_text, plan_text)
    return in_order(_photos(floor(bible_text), order or {}) + more), refused


# ── the pictures of one piece (R-REF-3) ─────────────────────────────────────

def _quality(run):
    """What the quality card of this order says about the quality this client picked."""
    return next((mode for mode in ladder.quality_rows(run.order)
                 if mode["id"] == ladder._road(run, {})), {})


def video_model(run):
    """The video maker of this run: the client's own pick, else the one of the quality answer.
    An old Gemini Omni order is made with HappyWan, and HappyWan Prime is only for an order of the
    old quality card (owner order 2026-12-29)."""
    model = run.order.get("video_model") or _quality(run).get("video_model")
    if "gemini-omni" in str(model or "") or (
            model == ladder.VIDEO_PRIME and not ladder.is_legacy_quality(run.order)):
        return ladder.VIDEO_BEST
    return model


def most(model):
    """How many pictures one clip of this video maker takes, from the model list. None: the list
    does not know this video maker."""
    row = ladder._row(ladder._catalogs(), "video", model) if model else None
    return None if row is None else int(row.get("max_reference_images") or 0)


def _chosen(text, rows):
    """(the pictures the AI picked, the most important first; who is only in the background)."""
    by_id, ids, behind = {r["id"]: r for r in rows}, [], set()
    for line in str(text or "").splitlines():
        if line.strip(" \t-*•").lower().startswith("background"):
            behind |= {name for r in rows for name in r["who"] if _in(name, line)}
        else:
            ids += re.findall(r"[a-z]+-\d+(?:-\w+)*", line.lower())
    return [by_id[i] for i in dict.fromkeys(ids) if i in by_id], behind


def pick(rows, text, top, seen=""):
    """(the pictures of one piece in legend order, the ones left out, how many it needed).

    `rows` is the library in legend order, `text` the AI's pick, `top` what the video maker takes,
    `seen` what the cut plan says about the piece. When the pick names nothing of the library, the
    people, places and things named in `seen` are the pick, or without any name the floor."""
    def named(row):
        return bool(row["who"]) and all(_in(name, seen) for name in row["who"])

    want, behind = _chosen(text, rows)
    if not want:
        want = ([r for r in rows if named(r) or r["shot"] == "style"] if any(map(named, rows))
                else [r for r in rows if not r.get("scene")])
    for row in list(want):                         # a person is never sent without the face
        face = next((r for r in rows if r["shot"] == "face" and r["who"] == row["who"]), None)
        if face and face not in want:
            want.insert(want.index(row), face)
    for row in sorted(rows, key=lambda r: (not named(r), r["shot"] not in ("style", "place"))):
        if len(want) < SMALLEST and row not in want:
            want.append(row)
    kept = _fit(want, max(0, top), behind)
    return [r for r in rows if r in kept], [r for r in want if r not in kept], len(want)


def _fit(want, top, behind):
    """What stays when the video maker takes fewer: out go the extra views of background people,
    then their full-body pictures, then every place but the first; then, from the least important
    up, everything that is not a face, and faces last."""
    rows = list(want)
    people = [r["who"][0] for r in rows if r["shot"] == "face"]
    behind = behind or set(people[1:])
    place = next((r for r in rows if r["shot"] == "place"), None)
    for goes in (lambda r: r["shot"] == "view" and set(r["who"]) <= behind,
                 lambda r: r["shot"] == "body" and set(r["who"]) <= behind,
                 lambda r: r["shot"] == "place" and r is not place,
                 lambda r: r["shot"] != "face" and r is not place,
                 lambda r: r["shot"] == "face",
                 lambda r: True):
        for row in [r for r in reversed(rows) if goes(r)]:
            if len(rows) > top:
                rows.remove(row)
    return rows


def left_out(out, needed, takes, carries_on=False):
    """The plain note for a piece that needed more than the video maker takes, or None."""
    if not out:
        return None
    count = collections.Counter(SHOTS[r["shot"]] for r in out)
    return "This part needed %d pictures and the video maker takes %d%s, so we left out %s." % (
        needed, takes, " (one place is kept for the end of the part before it)" if carries_on
        else "", ", ".join("%d %s%s" % (n, kind, "s" * (n > 1)) for kind, n in count.items()))


# ── the legend (R-REF-4) ────────────────────────────────────────────────────

def legend(pictures):
    """The first line of a clip prompt: "Image1 = MAYA, face. Image2 = the KITCHEN." """
    return " ".join("Image%d = %s." % (n, p["label"]) for n, p in enumerate(pictures, 1))


def legend_problems(prompt, pictures, request=None):
    """Every way a clip prompt, and the request it goes out in, breaks R-REF-4 ([] = none)."""
    words, bad = str(prompt or "").strip(), []
    if not words.startswith(legend(pictures)):
        bad.append("the prompt does not start with its picture legend")
    for n in sorted({int(n) for n in re.findall(r"(?i)\bimage\s*(\d+)", words)}):
        if not 1 <= n <= len(pictures):
            bad.append("Image%d is not in the legend" % n)
    if request is not None:
        sent = (request.get("input") or {}).get("reference_image_urls") or []
        if sent != [ladder._value(p) for p in pictures]:
            bad.append("the request does not send the legend's pictures in the same order")
    return bad


# ── the price (R-REF-9) ─────────────────────────────────────────────────────

def price(run, rows):
    """{"usd": what the run comes to with these pictures (R-PRICE-1), or None without a clip price,
    "left": what the model lists have no price for}. A client's own photo costs nothing."""
    lists, order = ladder._catalogs(), run.order

    def ask(model, **given):
        return ladder.twin_price_usd(run, {"request": {"model": model, "input": given}}, lists)

    def listed(model):
        return (ladder._row(lists, "audio", model) or {}).get("pricing") or {}

    maker = ladder.NANO if order.get("picture_maker") == ladder.NANO else ladder.GPT_MODELS[0]
    clip = ask(video_model(run), duration=order["length_s"],
               resolution=order.get("resolution") or _quality(run).get("resolution"))
    parts = [("video clips", order["takes_per_clip"], clip)]
    parts += [("pictures", 1, ask(ladder.NANO if row["shot"] == "group" else maker))
              for row in rows if not row.get("photo")]
    each = {"sound": ("songs", 1, ask("ai-music-api/generate")),
            "timing": ("word times", 1, listed("ai-music-api/timeStamped-lyrics").get("usd")),
            "split": ("the voice split", 1, ((listed("ai-music-api/separate-vocals").get("by_type")
                                              or {}).get("separate_vocal") or {}).get("usd"))}
    parts += [each[item["kind"]] for item in list(run.items.values()) if item["kind"] in each]
    if order.get("video") == "tv":
        parts.append(("voices", 1, None))          # the lists have no price for spoken lines
    total = sum((Decimal(str(usd)) * count for _, count, usd in parts if usd), Decimal(0))
    return {"usd": float((total * Decimal(REMAKES)).quantize(Decimal("0.01"), ROUND_HALF_UP))
            if clip else None, "left": sorted({name for name, _, usd in parts if not usd})}


# ── the engine's turn ───────────────────────────────────────────────────────

def _hold(run):
    """The gate and the picks, and what waits for them. Runs before any of it can have started."""
    new, waits = [], {}
    if LIBRARY not in run.items:
        new.append({"id": LIBRARY, "kind": "cut", "counted": False, "waits_for": [PLAN],
                    "note": "The list of reference pictures"})
    open_gate = run.items.get(LIBRARY, {}).get("status") == "done"
    for name, item in list(run.items.items()):
        if item["status"] != "todo" or name.startswith(PICK):
            continue
        if name.startswith(CLIP):
            if not any(w.startswith(PICK) for w in item["waits_for"]):
                waits[name] = PICK + name[len(CLIP):]
                if waits[name] not in run.items:   # a kill after the add, before the note below
                    new.append({"id": waits[name], "kind": "text", "counted": False,
                                "waits_for": [LIBRARY] + [CUTS] * (CUTS in run.items),
                                "note": "The pictures of video piece " + name[len(CLIP):]})
        elif not open_gate and (name.startswith("prompt-") or item["kind"] in ("picture", "sound")
                                or name == "voice-track"):
            waits[name] = LIBRARY
    if new:
        run.add(new)
    for name, gate in waits.items():
        if gate not in run.items[name]["waits_for"]:
            run.note(name, waits_for=run.items[name]["waits_for"] + [gate])


def _money(run, rows):
    """(the pictures that may be made, the price), or None while the client has to say. Only the
    client can say yes to a price over the limit (R-DEC-6); on No the added pictures stay out.
    With a limit set and no known total, the same card names the part with no price first (the
    pattern of ladder._money_verdict); on No nothing paid is sent. No limit: R-REF-9 asks only
    when the list would push the run over a limit, so there is nothing to ask."""
    cost, limit = price(run, rows), ladder.spend_limit_usd(run)
    if limit is None or (cost["usd"] is not None and cost["usd"] <= limit):
        return rows, cost
    if cost["usd"] is None:
        asked = decisions.ask(run, MONEY, kind="money", ask=decisions.client_line(
            "reference-no-price", left=", ".join(cost["left"]), limit="$%.2f" % limit),
            options=["Yes", "No"])
        if asked["status"] != "answered":
            return None
        return (rows, cost) if ladder._yes_answer(asked) else None
    fewer = [r for r in rows if not r.get("scene")]
    small = price(run, fewer)
    fits = small["usd"] <= limit
    asked = decisions.ask(run, MONEY, kind="money", ask=decisions.client_line(
        "reference-priced", count=sum(not r.get("photo") for r in rows),
        cost="$%.2f" % cost["usd"], limit="$%.2f" % limit),
        options=["Yes", {"label": "No", "note": decisions.client_line("reference-no-note")}
                 if fits else "No"])
    if asked["status"] != "answered":
        return None
    if ladder._yes_answer(asked):
        return rows, cost
    return (fewer, small) if fits else None


def _build(run, bible_text):
    """Put the library in the run's list: the pictures planner.py wrote down get their names, the
    others are added, and the gate opens."""
    if run.decisions.get(MONEY, {}).get("status") == "open":
        return
    rows, refused = library(bible_text, story._item_text(run.items[PLAN]), run.order)
    for row in rows:
        if row.get("photo") and not (run.folder / row["photo"]).is_file():
            _wait(run, "the photo the client sent for %s is not on this computer" % row["label"])
            return
    if most(video_model(run)) is None:
        _wait(run, "the model list does not know the video maker %s" % video_model(run))
        return
    settled = _money(run, rows)
    if settled is None:
        return
    rows, cost = settled
    new = []
    for row in rows:
        listed = _listed(row, rows)
        if row["id"] not in run.items:
            new += listed
        else:
            for item in listed:
                if item["id"] in run.items:
                    run.note(item["id"], **{k: item[k] for k in item if k not in (
                        "id", "kind", "counted", "waits_for", "checks")})
    if new:
        run.add(new)
    kinds = {r["shot"] for r in rows}
    for row in rows:
        if row.get("photo"):
            _settle(run, row["id"], file=str(run.folder / row["photo"]))
    for name, item in list(run.items.items()):     # the order counted more of them than the story has
        if (item["kind"] == "picture" and name.split("-")[0] in kinds
                and name not in {r["id"] for r in rows}):
            _settle(run, name, counted=False, unused=True, note="Not needed: not in the story")
    made = sum(not r.get("photo") for r in rows)
    run.log("references", pictures=len(rows), to_make=made, refused=refused, price_usd=cost["usd"],
            price_left=cost["left"])
    run.land(LIBRARY, error=None, pictures=made, refused=refused, run_price_usd=cost["usd"],
             price_left=cost["left"])


def _wait(run, why):
    """What the gate waits for, noted once. It goes on by itself as soon as that is there."""
    if run.items[LIBRARY].get("error") != why:
        run.note(LIBRARY, error=why)


def _listed(row, rows):
    """The four items of one picture, in the shape planner.py gives them. A second picture of a
    person, a place or a thing is made from the first one, so it waits for that."""
    name, words = row["id"], "The words for the picture: " + row["label"]
    first = [next(r["id"] for r in rows if r["who"] == [who]) for who in row["who"]]
    return [{"id": "prompt-" + name, "kind": "text", "counted": True, "note": words,
             "waits_for": [LIBRARY]},
            {"id": "check-prompt-" + name, "kind": "check", "counted": False,
             "note": "A look at: " + words, "waits_for": ["prompt-" + name],
             "checks": "prompt-" + name},
            dict(row, kind="picture", counted=True, note=row["label"],
                 waits_for=["prompt-" + name] + [one for one in first if one != name]),
            {"id": "check-" + name, "kind": "check", "counted": True,
             "note": "A look at: " + row["label"], "waits_for": [name], "checks": name}]


def _settle(run, name, file=None, **facts):
    """No picture is made here: its words, the picture and the looks at both are over at once."""
    for one in ("prompt-" + name, "check-prompt-" + name, name, "check-" + name):
        if run.items.get(one, {}).get("status") == "todo":
            more = {"file": file, "job": {"task_id": "nothing-sent", "twin": False,
                                          "sent_at": run.clock()}} if one == name else {}
            run.move(one, "ready", "sending", "sent", "landed", **dict(facts, **more))


def _pictures(run):
    """The library as it stands in the run's list, in legend order."""
    return in_order([{"id": i["id"], "shot": i.get("shot") or i["id"].split("-")[0],
                      "who": i.get("who") or [], "label": i.get("label") or i["note"],
                      "scene": i.get("scene"), "photo": i.get("photo")}
                     for i in list(run.items.values()) if i["kind"] == "picture"
                     and i["id"].split("-")[0] in SHOTS and not i.get("unused")
                     and not i.get("remakes")])


def _now(run, name):
    """The item that holds this picture now: the client may have asked for a change."""
    again = next((i["id"] for i in list(run.items.values()) if i.get("remakes") == name), None)
    return _now(run, again) if again else name


def _piece(run, number):
    """What the cut plan says about this piece."""
    try:
        pieces = json.loads(story._item_text(run.items.get(CUTS) or {}) or "{}")["pieces"]
        return dict(pieces[number - 1])
    except (ValueError, KeyError, IndexError, TypeError):
        return {}


def _picks(run):
    """Brief every pick that may start, give each piece its pictures once its pick is there, and
    hold the clip prompts that landed against their legend."""
    clips = [i for i in list(run.items.values()) if i["kind"] == "clip" and i["status"] != "done"]
    todo = [i for i in list(run.items.values()) if i["id"].startswith(PICK)
            and i["status"] == "todo" and not i.get("brief") and run.can_start(i)]
    bare = [c for c in clips if c.get("reference_pictures") is None
            and _pick_of(run, c).get("status") == "done"]
    if todo or bare:
        rows, takes = _pictures(run), most(video_model(run)) or 0
        for item in todo:
            number = int(re.search(r"\d+", item["id"])[0])
            piece = _piece(run, number)
            run.note(item["id"], max_chars=PLAN_CHARS, brief=PICK_BRIEF % (
                number, SMALLEST, max(0, takes - bool(piece.get("continuous"))),
                "\n".join("%s: %s" % (r["id"], r["label"]) for r in rows),
                json.dumps(piece, ensure_ascii=False)[1:-1] or "nothing more is known"))
        for clip in bare:
            _give(run, clip, rows, takes)
    for clip in clips:
        given = clip.get("reference_pictures") or []
        files = [run.items[_now(run, p["id"])]["file"] for p in given]
        if given and all(files) and files != [p.get("file") for p in given]:
            run.note(clip["id"], reference_pictures=[     # the ladder and the request read these
                dict(p, file=file) for p, file in zip(given, files)])
        prompt = _prompt(run, clip)
        if given and prompt.get("status") in ("landed", "checked", "done"):
            words = story._item_text(prompt)
            if words is not None:
                story._flag(run, prompt, words, "legend_problems", legend_problems(words, given))


def _prompt(run, clip):
    return next((run.items[w] for w in clip["waits_for"] if w.startswith(CLIP)), {})


def _pick_of(run, clip):
    waits = _prompt(run, clip).get("waits_for") or ()
    return next((run.items[w] for w in waits if w.startswith(PICK)), {})


def _give(run, clip, rows, takes):
    """The AI's pick goes on the clip, and the clip waits for those pictures and no others."""
    prompt, chosen = _prompt(run, clip), _pick_of(run, clip)
    number = int(re.search(r"\d+", chosen["id"])[0])
    piece = _piece(run, number)
    carries_on = bool(piece.get("continuous"))
    got, out, needed = pick(rows, story._item_text(chosen), takes - carries_on,
                            json.dumps(piece, ensure_ascii=False))
    note, line = left_out(out, needed, takes, carries_on), legend(got)
    whole = {r["id"] for r in rows} | {_now(run, r["id"]) for r in rows} | {
        i["id"] for i in run.items.values() if i.get("unused")}
    # The prompt's legend lands first, the clip's pictures last: a kill in between leaves the
    # clip bare, and the next start gives it its pictures again (see _picks).
    if prompt.get("legend") != line:
        run.note(prompt["id"], legend=line)
        run.log("references", piece=number, pictures=len(got), left_out=[r["id"] for r in out],
                note=note)
    run.note(clip["id"], legend=line, pictures_note=note, reference_pictures=[
        {"id": r["id"], "kind": r["shot"], "label": r["label"]} for r in got],
        waits_for=[w for w in clip["waits_for"] if w not in whole] + [
            _now(run, r["id"]) for r in got])


def work(run):
    """The engine's turn (ledger.py). Everything here is quick; the writing is writers.py's."""
    if PLAN not in run.items:
        return False
    _hold(run)
    bible_text = story._item_text(run.items.get(story.BIBLE) or {})
    if not bible_text:
        return False
    plan, gate = run.items[PLAN], run.items[LIBRARY]["status"]
    if plan["status"] == "todo" and not plan.get("brief") and run.can_start(plan):
        run.note(PLAN, max_chars=PLAN_CHARS, brief=PLAN_BRIEF % "; ".join(
            row["label"] for row in floor(bible_text)))
    if gate == "ready":
        _build(run, bible_text)
    elif gate == "done":
        _picks(run)
    return False
