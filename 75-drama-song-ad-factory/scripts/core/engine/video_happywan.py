"""video_happywan.py - the request of every video piece that HappyWan makes, standard or Prime.

R-VID-2  The piece's length rounded up to a whole second, the size of the quality answer (480P unless
         changed, 720P at most), the shape answer, the piece's pictures, and its voice alone as Audio1. Only a piece
         with nobody singing or speaking in it gets the full mix. A start or end picture together with
         a reference is refused: KIE does not take the two at once.
R-VID-3  All pieces go at the same time.
R-VID-4  A piece the cut plan marks "continuous" goes after the one before it is done, and gets the end
         of that one as one more picture. The planner kept a place free for it.
         An order approved on the old quality card (ladder.is_legacy_quality) keeps the size it said.
R-VID-6  Only the old quality card has Ultra: Prime at the first size it lists that has a price (4K, else 1080P), and
         every piece is made twice at once. The take with more passed checks is in the film; on a tie the
         one that landed first. ultra() is what the card needs to know.
R-VID-7  sender.py sends the piece, and saves its file in the same call that finds it finished.

The pictures come from reference_planner.py, the words and what Audio1 is from clips.py, the sound from
cut_plan.py. This part only puts `request` on a clip item that is ready, when all of that is there.
Money is pauses.py's: over the limit, or with no known price, it holds the piece back and asks.
`shape` in the order is the answer to question 11. With "Both" every piece has a tall and a wide clip
(planner.py), and what is said below of a piece goes for each of the two by itself.

The two takes of a piece are two clip items, `clip-01` and `clip-01-take-2`, each with its own look and its
own way down the ladder. While a piece waits for its better take, the join and the lip sync repairs of
that piece have HOLD in their waits_for. Then one line of the ledger puts it in the film: `clip-01` gets
`kept` (whose file it now has), the join waits for the clips of that take alone, and what was still to
come of the other one is over. A take that does not come is waited for, but not for ever (_too_late()).

The end of the piece before is cut out of its file here, and is not the last frame KIE hands back: that
clip is up to a second longer than the piece, and the film stops at the piece's end.
"""
from __future__ import annotations

import json
import re
import subprocess

from . import clips, cut_plan, decisions, eyes, ladder, planner, reference_planner, sender, story

MODELS = (ladder.VIDEO_BEST, ladder.VIDEO_PRIME)
NAME = re.compile(r"clip-(\d+(?:%s)?)(-take-\d+)?" % planner.WIDE)      # the piece in its shape, and the take
END_OF = "\nImage%d is the last moment of the part before this one. Go on from there."
HOLD = "better-take"                                       # as in clips.py: no such item, so it holds
MOUTHS = "mouth_lines_passed"                              # on a clip item, from the mouth check
LAST_CALL_S = 300


def mixed(request):
    """A start or end picture together with a reference: the one thing no model list says no to."""
    asks = (request or {}).get("input") or {}
    return (request or {}).get("model") in MODELS and bool(
        (asks.get("first_frame_url") or asks.get("last_frame_url"))
        and any(asks.get("reference_%s_urls" % kind) for kind in ("image", "video", "audio")))


# ── what the order says ─────────────────────────────────────────────────────

def _size(run, model, row):
    """The size of the quality answer in the capitals KIE wants, or this model's usual one when the
    answer is a size it does not make. Nothing goes above the list's `max_resolution`, but an order of
    the old quality card. Prime is not made at a size with no price while it has one."""
    asked = run.order.get("resolution") or reference_planner._quality(run).get("resolution")
    usual = next(m["resolution"] for m in ladder.quality_rows(run.order) if m["video_model"] == model)
    size = str(asked).upper() if str(asked).upper() in row["resolutions"] else usual
    if model == ladder.VIDEO_PRIME and not ladder._priced(row, size):
        size = _ultra_size(row, run.order) or size
    sizes, top = row["resolutions"], row.get("max_resolution")
    if top in sizes and not ladder.is_legacy_quality(run.order):
        size = min(size, top, key=sizes.index)
    return size


def _shape(order, clip):
    if planner.wide(clip):
        return "16:9"
    said = str(order.get("shape") or "").lower()
    found = re.search(r"(\d+)\s*[:x]\s*(\d+)", said)
    return "%s:%s" % found.groups() if found else "16:9" if "wide" in said else "9:16"


# ── Ultra: its size, and what the card says (R-VID-6) ───────────────────────

TODAY = {"quality_card_version": ladder.CARD_VERSION}       # what a new client is shown


def _ultra(order):
    return next((mode for mode in ladder.quality_rows(order) if mode["id"] == "ultra"), None)


def _ultra_size(row, order=None):
    """The first size on Ultra's list that has a price with its link, or None. None too where the card
    of this order has no Ultra."""
    mode = _ultra(order or TODAY)
    return next((size for size in (mode["shown_when_priced"]["sizes_in_order"] if mode else ())
                 if size in (row.get("resolutions") or ()) and ladder._priced(row, size)
                 and str(row["pricing"]["source_url"]).startswith("http")), None)


def ultra(length_s):
    """What the card says about Ultra for a video this long, or None: then Ultra is not on the card.
    `usd` and `price_line` count every take of every clip. `size_line` is the card's own line with the
    size in it, only when that is not the usual one."""
    from choice_card.intake_card import questionnaire
    mode, lists = _ultra(TODAY), ladder._catalogs()
    row = mode and ladder._row(lists, "video", mode["video_model"])
    size = row and _ultra_size(row)
    if not size or not length_s or length_s <= 0:
        return None
    usd = round(mode["takes_per_piece"] * ladder.twin_price_usd(None, {"request": {
        "model": mode["video_model"], "input": {"duration": length_s, "resolution": size}}}, lists), 2)
    asked = next(q for q in questionnaire.load_questions()["questions"] if q["id"] == "quality")
    line = next(c["detail"] for c in asked["which_tools"]["video_maker"]["choices"] if c["id"] == mode["id"])
    return {"size": size, "usd": usd,
            "price_line": decisions.client_line("ultra-price", price="$%.2f" % usd),
            "size_line": None if size == mode["resolution"] else line.replace(mode["resolution"], size)}


def _order_size(run):
    """Once, before anything is priced: the order of a Prime run says the size it is made at. The money
    questions read it there. An "add" line holds an order, as in timings.replan()."""
    if "ultra_size" in run.order or reference_planner.video_model(run) != ladder.VIDEO_PRIME:
        return
    row = ladder._row(ladder._catalogs(), "video", ladder.VIDEO_PRIME)
    if row:
        size = _size(run, ladder.VIDEO_PRIME, row)
        run._write([{"event": "add", "items": [],
                     "order": dict(run.order, resolution=size, ultra_size=size)}])


# ── the better take (R-VID-6) ───────────────────────────────────────────────

def _takes(run):
    """{piece: {take: its clips}} of every piece of a film that has two takes and no better one yet.
    A take is more than one clip when the ladder cut it up."""
    found = {}
    for name in run.items.get("join", {}).get("waits_for", ()):
        part = NAME.match(name)
        if part and not run.items.get("clip-" + part[1], {}).get("kept"):
            found.setdefault(part[1], {}).setdefault(part[2], []).append(name)
    return {number: takes for number, takes in found.items() if len(takes) > 1}


def _passed(run, names):
    """How many checks this take passed: the four answers of eyes.py, each a yes for all of its clips,
    and the mouth lines. With no count of those on the clip, what eyes.py said about them counts."""
    looks = [next((i["look"] for i in list(run.items.values()) if i.get("checks") == name and i.get("look")),
                  None) for name in names]
    lines = 0
    for name, look in zip(names, looks):
        clip = run.items[name]
        told = len(clip.get("lines") or ()) - len(look["mouth"]) if look and "mouth" in look else 0
        lines += told if clip.get(MOUTHS) is None else clip[MOUTHS]
    return lines + sum(all(look and question not in (look.get("failed") or ()) and not (
        question == "mouth" and look.get("mouth")) for look in looks)
        for question in ("people", "place", "broken", "mouth"))


def _landed(run):
    """{clip: the line of the ledger that says it landed, the last time it did}."""
    found = {}
    for n, raw in enumerate(run.path.read_bytes().split(b"\n")):
        try:
            line = json.loads(raw)
        except ValueError:                                 # half a line from a power cut
            continue
        if line.get("to") == "landed":
            found[line["item"]] = n
    return found


def _repairs(run, names):
    return [i for i in list(run.items.values())
            if i["kind"] == "repair" and i["status"] != "done" and set(i["waits_for"]) & set(names)]


def _open(run, cards):
    return [c for c in dict.fromkeys(cards) if run.decisions.get(c, {}).get("status") == "open"]


def _too_late(run, first, here, away):
    """Is it no use to wait for the clips that are away? It is when the ladder has only a question to the
    client or its long wait left for one, and when we have waited as long as that. Then comes one last
    call: what KIE finished while this computer slept has to be fetched first."""
    if any(i["status"] == "retry" and ((i.get("ladder") or {}).get("decision")
                                       or (i.get("ladder") or {}).get("wait_until")) for i in away):
        return True
    now = run.clock()
    if now - min(max(run.items[n]["since"] for n in names) for names in here.values()) < ladder.RESTART_S:
        return False
    if not first.get("last_call"):
        run.note(first["id"], last_call=now)
        return False
    return now - first["last_call"] >= LAST_CALL_S


def _over(run, item):
    """This item as it stands in the ledger when nobody needs it any more. A job that is still at KIE can
    be billed after that, so it goes on counting as spent."""
    row = dict(item, status="done", counted=False, note="Not needed: the other take is in the video")
    usd = ladder.twin_price_usd(run, item) if item["status"] == "sent" else None
    if usd is not None:
        row["price_usd"] = usd * len(sender._jobs(item)) + (item["cost"] or 0) * (ladder._credits_usd() or 0)
    return row


def _put_in_film(run, first, kept, others):
    """The clips `kept` are this piece from now on, in one line, so a kill can not part it. False while
    something of the other take is on its way out: then nobody knows yet what it comes to."""
    with run._lock:                                        # the sender's threads move them too
        left = [i for i in list(run.items.values()) if i["status"] != "done" and (
            i["id"] in others or i.get("checks") in others or i.get("rewrite_for") in others)]
        left += _repairs(run, others)
        if any(i["status"] in ("sending", "writing") for i in left):
            return False
        rows = {i["id"]: _over(run, i) for i in left}
        rows.update({name: dict(run.items[name], ladder_root=first) for name in kept[1:]})
        film, join = run.items[kept[0]], run.items["join"]
        rows[first] = dict(rows.get(first, run.items[first]), kept=kept[0], **{
            fact: film[fact] for fact in ("file", "files", "duration_s") if fact in film})
        rows.update({i["id"]: dict(i, waits_for=[w for w in i["waits_for"] if w != HOLD])
                     for i in _repairs(run, kept)})
        rows["join"] = dict(join, waits_for=[
            first if w == kept[0] else w for w in join["waits_for"] if w not in others])
        run._write([{"event": "add", "items": list(rows.values())}])
    return True


def _better_takes(run):
    """Put the better take of every piece that was made twice in the film. True while a piece has one take
    and waits for the other."""
    join, pieces, waits = run.items.get("join"), _takes(run), False
    if join and (HOLD in join["waits_for"]) != bool(pieces):
        run.note("join", waits_for=[w for w in join["waits_for"] if w != HOLD] + [HOLD] * bool(pieces))
    for number, takes in pieces.items():
        for repair in _repairs(run, sum(takes.values(), [])):
            if HOLD not in repair["waits_for"]:
                run.note(repair["id"], waits_for=repair["waits_for"] + [HOLD])
        here = {take: names for take, names in takes.items()
                if all(run.items[name]["status"] == "done" for name in names)}
        away = [run.items[name] for take, names in takes.items() if take not in here for name in names]
        cards = _open(run, [(i.get("ladder") or {}).get("decision") for i in away])
        if not here:
            for card in cards[1:]:                         # one piece is one question to the client
                decisions.close(run, card)
        elif away and not _too_late(run, run.items["clip-" + number], here, away):
            waits = True
        else:
            for card in cards + _open(run, [i.get("twin_money") for i in away]):
                decisions.close(run, card)
            passed, landed = {take: _passed(run, names) for take, names in here.items()}, _landed(run)
            best = min(here, key=lambda take: (-passed[take], max(landed.get(n, 0) for n in here[take])))
            if _put_in_film(run, "clip-" + number, takes[best], [
                    name for take, names in takes.items() if take != best for name in names]):
                run.log("takes", piece=int(re.match(r"\d+", number)[0]), kept=takes[best][0], passed={
                    takes[take][0]: count for take, count in passed.items()})
            else:
                waits = True
    return waits


# ── one long scene across a cut (R-VID-4) ───────────────────────────────────

def _before(run, piece):
    """The clips of this piece (the one before, in the same shape), as the film shows them: more than one
    when the ladder cut it up. The join knows their order."""
    names = [n for n in run.items["join"]["waits_for"] if NAME.match(n) and NAME.match(n)[1] == piece]
    return [run.items[reference_planner._now(run, name)] for name in names]


def _end_of(run, clip, shown_s):
    """A picture of the last moment of this clip that is in the film, which shows its first `shown_s`
    seconds. None when FFmpeg can not make one: the piece is then made without it."""
    file = eyes._path(run, clip)
    picture = file.with_name("last-frame.jpg")
    try:
        picture.unlink(missing_ok=True)
        subprocess.run(eyes.FFMPEG + [
            "-v", "error", "-y", "-ss", "%.3f" % max(0, shown_s - 1), "-t", "1", "-i", str(file),
            "-update", "1", "-q:v", "2", str(picture)],
            check=True, capture_output=True, timeout=eyes.TOOL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        pass
    return picture if picture.is_file() else None


# ── the request (R-VID-2) ───────────────────────────────────────────────────

def _prepare(run, clip, model, lists):
    row, prompt = ladder._row(lists, "video", model), reference_planner._prompt(run, clip)
    words, given = story._item_text(prompt), clip.get("reference_pictures")
    if row is None or not words or given is None or not all(p.get("file") for p in given):
        return                                             # reference_planner.py is not done with it
    number = int(re.search(r"\d+", prompt["id"])[0])
    piece = reference_planner._piece(run, number)
    last = "%02d%s" % (number - 1, planner.WIDE if planner.wide(clip) else "")
    before = _before(run, last) if piece.get("continuous") else []
    if any(one["status"] != "done" for one in before) or before and last in _takes(run):
        return                                             # looked at too: a remake would end elsewhere
    files = [{"file": p["file"]} for p in given]
    if before:
        was = reference_planner._piece(run, number - 1)
        # a clip the ladder cut off this piece knows how long it is itself
        end = _end_of(run, before[-1],
                      before[-1].get("duration_s", was["ask_s"]) - (was["ask_s"] - was["length_s"]))
        run.log("happywan", item=clip["id"], goes_on_from=before[-1]["id"], picture=bool(end))
        if end:
            files.append({"file": str(end)})
            words += END_OF % len(files)
    sound = next(run.items[w] for w in clip["waits_for"] if w.startswith(cut_plan.SOUND_PIECE))
    voice = clips.facts(run, prompt)["sound"] != clips.MUSIC
    run.note(clip["id"], error=None, request={"model": model, "input": {
        "prompt": words, "duration": piece["ask_s"], "resolution": _size(run, model, row),
        "aspect_ratio": _shape(run.order, clip), "reference_image_urls": files,
        "reference_audio_urls": [{"file": sound["voice_file" if voice else "file"]}],
        "reference_task_type": "reference", "audio": True, "output_format": "mp4",
        "return_last_frame": True}})


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """The engine's turn (ledger.py). Once a request is on a clip it is the sender's, and the ladder's
    when it fails. True while the better take of a piece is waited for."""
    _order_size(run)
    waits = _better_takes(run)
    mine = [i for i in list(run.items.values()) if i["kind"] == "clip" and i["status"] in (
        "todo", "ready")]
    for clip in mine:
        if mixed(clip.get("request")):
            run.note(clip["id"], request=None,
                     error="a start or end picture can not go with references: made anew")
    bare = [i for i in mine if i["status"] == "ready" and not i.get("request")]
    model = reference_planner.video_model(run) if bare else None
    if model in MODELS:
        lists = ladder._catalogs()
        for clip in bare:
            _prepare(run, clip, model, lists)
    return waits
