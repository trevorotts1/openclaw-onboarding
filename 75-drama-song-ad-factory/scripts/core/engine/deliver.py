"""deliver.py - what the client gets, the same links in every place, and a change after that.

R-DEL-1  The folder <run folder>/delivery/ holds exactly what the client ticked in question 16 (the
         order's "deliverables", or the one in its "answers"), and always the video:
             video.mp4  captioned.mp4  clip-1.mp4 ...  trailer.mp4  cover.jpg  post.txt
         An order for both shapes has two finished videos (planner.py): video.mp4 is the tall one, and
         video-wide.mp4 and captioned-wide.mp4 come beside it. The rest is made once, of the tall one: it
         is for phones and social media.
         Short clips and the trailer start and end between two lines, never inside one. A copy with
         captions needs word times; without them it is left out and the delivery card says so.
R-DEL-2  Every file gets one link, once. That list goes to the mini app's Premiere screen (it shows the
         first video, and the wide one beside it when there are two), to the delivery card (the chat, the
         page and the question box: decisions.py) and to the run's card on the Command Center.
R-DEL-3  "Change something" makes one video piece again and joins again, in both shapes when there are
         two. A place no picture of the library shows is one new picture, made first, and its price is
         shown.

It puts these in the run's list:
    post-text       the words for the post, when they were asked for
    delivery        waits for the polish, so the run is not finished before the client was told.
                    uploaded {sha256: [link, was it looked at]}, show (the list), says, and made_of:
                    the polish they are of
    change-N        what the client wants changed after round N, read by a writer: the piece, its
                    pictures, and a new place when there is one
A change puts the items of one piece, the join, the polish and the delivery back to `todo` in one
ledger line, so a kill leaves all of it or none. Their jobs and their cost stay on them.

A file is made in made/delivery/ and moved into delivery/ whole, so there is never half of one there.
Money is not asked for here: pauses.py and pictures.py hold every paid job back when it goes over the
client's limit, or when nobody knows its price.

shortcut: one change makes one piece again. Two pieces are two changes.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path

from delivery_audio import FASTSTART_ARGS

from . import (clips, cut_plan, decisions, join, ladder, ledger, meter, pauses, pictures, planner,
               polish, reference_planner, song, story, timings, writers)

ID, POST, FOLDER = "delivery", "post-text", "delivery"
MADE_BY = "polish"
CALLED = {"": "%s, tall", planner.WIDE: "%s, wide"}         # the two videos of an order for both shapes
#: The answers of question 16, as questions.json words them.
VIDEO, CAPTIONS, SHORTS = "The video", "A copy with captions", "3 short clips for social"
TRAILER, COVER, WORDS = "A trailer", "A cover picture", "Post text"
ITEMS = (VIDEO, CAPTIONS, SHORTS, TRAILER, COVER, WORDS)

SHORT_S = 30                   # a short clip is at most this long, unless its one line is longer
TRAILER_PARTS, TRAILER_S = 3, 6                            # this many moments, each about this long
TRIES = 3                      # a place or a library in trouble this often does not hold up the client
POST_CHARS = 600
UPLOAD_S = 900

POST_BRIEF = """Write the post that goes with this finished video on social media.
What it is about: %s
What people should do: %s
The link: %s
Two to four short, warm sentences in plain words, then what people should do, then the link on a line of
its own when there is one. Say nothing about the offer that is not here, and promise nothing."""

CHANGE_BRIEF = """The client has seen the finished video and wants this changed: %s
Say which one video piece has to be made again for that, and which pictures it gets.
The pieces of the video:
%s
The pictures there are:
%s
Answer with these lines only:
piece: the number of the one piece to make again
new place: NAME | what it looks like, in one sentence
then one picture id on each line, the most important first.
Write the "new place" line only when the piece now happens in a place that none of the pictures shows, and
leave it out in every other case. NAME is one to three words. Keep the pictures the piece has now, but not
the ones of a place it has left, and add any other one the change needs."""

NUMBER = re.compile(r"(?im)^\W*piece\W+(\d+)")
NEW_PLACE = re.compile(r"(?im)^\W*new place\W+([^|\n]+)\|?(.*)$")
SPOKEN = (re.compile(r"\b(?:part|piece|section)\s+(?:number\s+)?(\w+)"),
          re.compile(r"\b(\w+)\s+(?:part|piece|section)\b"))


def _line(code, order, **facts):
    return decisions.client_line(code, **facts)


# ── the chosen items (R-DEL-1) ──────────────────────────────────────────────

def chosen(order):
    """What was ticked in question 16. The video is always in it, and without an answer it is all."""
    said = order.get("deliverables") or (order.get("answers") or {}).get("deliverables")
    while isinstance(said, dict):                  # the chat and the mini app wrap it differently
        said = said.get("items") or said.get("value") or said.get("more")
    said = {str(one).strip().lower() for one in ([said] if isinstance(said, str) else said or ())}
    return [one for one in ITEMS if one == VIDEO or one.lower() in said]


def stretches(lines, length, count, most):
    """`count` stretches of the video, one from each equal part of it, as [(start, end)]. None starts
    or ends inside a line, so one is longer than `most` only when its first line is."""
    def between(at):
        return not any(line["start"] < at < line["end"] for line in lines)

    found = []
    for n in range(count):
        first, last = n * length / count, (n + 1) * length / count
        shown = found[-1][1] if found else 0       # a line that began before this part, and was not shown
        starts = sorted(line["start"] for line in lines if shown <= line["start"] < last
                        and line["end"] > first)
        ends = sorted(line["end"] for line in lines if line["end"] > first)
        start = next((at for at in starts + [first] + ends if between(at)), last)
        if start >= last:                          # one line takes up this whole part
            continue
        end = min(start + most, last)
        if not between(end):
            whole = [at for at in ends if at > start and between(at)]
            end = max([at for at in whole if at < end] or whole[:1])
        found.append((start, min(end, length)))
    return found


def _cut(target, source, parts, frames, started):
    """These stretches of the video, one after the other, to the frame."""
    ways, long = [], 0
    for n, (start, end) in enumerate(parts):
        first, after = math.floor(start * join.FPS), min(frames, math.ceil(end * join.FPS))
        long += after - first
        ways.append("[0:v]trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS[v%d];"
                    "[0:a]atrim=start=%.6f:end=%.6f,asetpts=PTS-STARTPTS[a%d]" % (
                        first, after, n, first / join.FPS, after / join.FPS, n))
    ways.append("".join("[v%d][a%d]" % (n, n) for n in range(len(parts)))
                + "concat=n=%d:v=1:a=1[v][a]" % len(parts))
    join._made(target, long, [source], [
        "-i", str(source), "-filter_complex", ";".join(ways), "-map", "[v]", "-map", "[a]", *join.VIDEO,
        "-pix_fmt", join.PIXELS, "-r", str(join.FPS), "-frames:v", str(long), *join.SOUND,
        *FASTSTART_ARGS], started)
    return target


def _cover(target, video, length_s, started):
    """The moment the opening title is on."""
    new = target.with_name("." + target.name)
    join._ffmpeg(["-ss", "%.3f" % (min(polish.TITLE_S, length_s / 4) / 2), "-i", str(video),
                  "-frames:v", "1", "-update", "1", "-q:v", "2", str(new)], 60, started)
    os.replace(new, target)
    return target


def _films(run):
    """{what the names of its files end on: its polish} of every finished video, the tall one first."""
    return {end: MADE_BY + end for end in CALLED if not end or "join" + end in run.items}


def make(run, started=lambda pid: None):
    """Make the chosen items and put exactly those in the delivery folder: [(label, file)]."""
    done, wanted, films = run.items[MADE_BY], chosen(run.order), _films(run)
    video, captioned = Path(done["file"]), done.get("captioned")
    work, folder = run.folder / "made" / ID, run.folder / FOLDER
    work.mkdir(parents=True, exist_ok=True)
    frames = polish._frames(video)[0]
    length = frames / join.FPS
    # with no word times the lines are laid over the song, as clips.py does it
    lines = (timings._json(run.folder / song.SOUND / "words.json") or {}).get("lines") or (
        clips._spread(run, length))
    social = captioned if captioned and CAPTIONS in wanted else video
    files = [(CALLED[end] % label if len(films) > 1 else label, stem + end + ".mp4", run.items[film][fact])
             for label, stem, fact in ((VIDEO, "video", "file"), (CAPTIONS, "captioned", "captioned"))
             for end, film in films.items() if label in wanted and run.items[film].get(fact)]
    if SHORTS in wanted:
        for n, part in enumerate(stretches(lines, length, int(re.match(r"\d+", SHORTS)[0]), SHORT_S), 1):
            name = "clip-%d.mp4" % n
            files.append(("Short clip %d" % n, name, _cut(work / name, social, [part], frames, started)))
    if TRAILER in wanted:
        files.append((TRAILER, "trailer.mp4", _cut(work / "trailer.mp4", video, stretches(
            lines, length, TRAILER_PARTS, TRAILER_S), frames, started)))
    if COVER in wanted:
        files.append((COVER, "cover.jpg", _cover(work / "cover.jpg", video, length, started)))
    if WORDS in wanted:
        files.append((WORDS, "post.txt", run.items[POST]["file"]))
    folder.mkdir(exist_ok=True)
    for _, name, source in files:
        whole = work / (".to-" + name)
        shutil.copyfile(source, whole)
        os.replace(whole, folder / name)
    for left in folder.iterdir():
        if left.name not in [name for _, name, _ in files]:
            shutil.rmtree(left) if left.is_dir() else left.unlink()
    return [(label, folder / name) for label, name, _ in files]


# ── the links (R-DEL-2) ─────────────────────────────────────────────────────

def _path_to(folder):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A followed redirect would carry the library token to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


def media_library(path):
    """Put a file in the client's own media library, through Skill 6's way in. Its link, or None when
    this computer has no library: then the files themselves go to the client."""
    tools = next((p / folder / "tools" for p in Path(__file__).resolve().parents
                  for folder in ("06-ghl-install-pages", "ghl-install-pages")
                  if (p / folder / "tools" / "ghl_media.py").is_file()), None)
    if tools is None:
        return None
    _path_to(tools)
    import ghl_media
    from ghl_sender import ghl_sender

    def mine(names):                               # this skill's own names: never another skill's account
        return ghl_media._resolver.attempt_resolution(
            None, aliases=names, stores=ghl_media._GHL_ENV_STORES).value

    token, place = mine(ghl_sender.TOKEN_ENV_ALIASES), mine(ghl_sender.LOCATION_ENV_ALIASES)
    if not token or not place:
        return None
    # upload_media() there takes PNG pictures only. shortcut: the whole file is in memory while it goes
    # up; a library that takes a file in pieces is the way out when videos get much longer.
    body, kind = ghl_media._multipart_encode(
        {"locationId": place, "name": path.name, "hosted": "false"}, "file", str(path))
    ask = urllib.request.Request(
        ghl_media.GHL_SERVICES_ORIGIN + ghl_media.GHL_MEDIA_UPLOAD_PATH, data=body, method="POST",
        headers={"Authorization": "Bearer " + token, "Version": ghl_media.GHL_MEDIA_VERSION,
                 "Content-Type": kind})
    with urllib.request.build_opener(_NoRedirect).open(ask, timeout=UPLOAD_S) as told:
        return json.loads(told.read())["url"]


def gives_back(link, sha256):
    """Raises when the link does not give the client this very file."""
    _path_to(song.SKILL_ROOT / "mini-app" / "video-link-delivery")
    import video_link_delivery
    if not video_link_delivery._is_https(link):
        raise ValueError("the link is not an https link")
    told = video_link_delivery.verify_link(link, sha256)
    if not told["ok"]:
        raise OSError("the link does not give the file back: " + told["reason"])


upload = media_library         # the one way out for a file: (its path) -> its link or None


def _links(run, files, failed):
    """What every place shows: [{"label", "link"}]. A file goes up once, also after a kill. The post is
    words, so it is read on the card itself. Without a library, or with one in trouble for too long,
    the files themselves are shown."""
    from choice_card.intake_card import delivery_outbox
    rows = [{"label": label, "file": str(path)} for label, path in files]
    for row in rows:
        if row["label"] == WORDS:
            continue
        sha = delivery_outbox._sha256_file(row["file"])
        sent = run.items[ID].get("uploaded") or {}
        try:
            link, sure = sent.get(sha) or (upload(Path(row["file"])), False)
            if link is None:
                break
            if not sure:
                run.note(ID, uploaded=dict(sent, **{sha: [link, False]}))
                gives_back(link, sha)
                run.note(ID, uploaded=dict(sent, **{sha: [link, True]}))
        except Exception as why:                   # noqa: BLE001 - a few more tries, then without it
            if failed < TRIES:
                raise
            run.log("deliver", place="library", error=repr(why))
            break
        row["link"] = link
        del row["file"]
    return rows


# ── the two places that decisions.py does not see to ────────────────────────

def _premiere(run, rows):
    """The mini app shows the video of the order's own delivery. After a change the order is already
    delivered (or done: downloaded, accepted, or the timer ran out), and the service takes the new
    link as a fresh delivery, so Premiere shows the same new video as the chat and the board."""
    from choice_card.intake_card import channel_send
    order, link = channel_send.studio_order(str(run.folder)), rows[0].get("link")
    wide_row = next((row for row in rows if row.get("label") == CALLED[planner.WIDE] % VIDEO), {})
    wide_link = wide_row.get("link")
    if not order or not link:                      # it shows https links and nothing else
        return
    key = channel_send._bridge_key()               # puts the bridge on the path
    import studio_bridge

    def tell(method, more="", **body):
        status, told = studio_bridge._http(method, "%s/api/studio/orders/%s%s" % (
            order["base_url"].rstrip("/"), order["order_id"], more), key=key, body=body or None)
        if status == 0 or status >= 500:
            raise OSError("the studio page said %s" % status)
        return status, told

    def old_service():
        """True when the page service is older than 0.2.0, which first kept the wide link."""
        status, told = studio_bridge._http("GET", order["base_url"].rstrip("/") + "/api/studio/health")
        try:
            version = tuple(int(n) for n in str(told["version"]).split("."))
            return status == 200 and version[:2] < (0, 2)
        except (KeyError, TypeError, ValueError):
            return False

    shown = tell("GET")[1].get("order") or {}
    shown_delivery = shown.get("delivery") or {}
    if shown_delivery.get("url") == link and shown_delivery.get("wide_url") == wide_link:
        return                                     # this delivery landed already: a retry says nothing
    if (shown_delivery.get("url") == link and wide_link and shown_delivery.get("wide_url") is None
            and old_service()):
        return                                     # an older service keeps no wide link: the tall one landed
    if shown.get("state") not in ("delivered", "done"):
        tell("POST", "/state", event="ready")      # first delivery only: the page wants this step first
    delivery = {"url": link, "kind": "ghl"}
    if wide_link:
        delivery["wide_url"] = wide_link
    status, told = tell("POST", "/state", event="deliver", delivery=delivery)
    if status != 200:
        # An older service still refuses a second delivery. It is written down once for this link,
        # and nothing stops: the card the client gets next shows this same link in the chat.
        if (run.items.get(ID) or {}).get("premiere_refused") != link:
            run.log("deliver", place="mini app", error=told.get("code") or status)
            run.note(ID, premiere_refused=link)


def _board(run, rows):
    """The run's one card, when this computer has a Command Center: every item it does not have yet."""
    import approval_send
    out, job = approval_send._card_outbox(str(run.folder))
    if out is None:
        return
    try:
        if out.binding_refusal():
            return

        def tell(method, where, body=None):
            status, told = out.sender(method, where, body)
            if status not in (200, 201):
                raise OSError("the board said %s to a %s" % (status, method))
            return told

        files = "/api/tasks/%s/deliverables" % tell("GET", "/api/ad-campaigns/" + job)["cards"][0]["id"]
        there = [one["path"] for one in tell("GET", files)]
        turn = 1 + sum(d.get("card") == ID for d in list(run.decisions.values()))
        for row in rows:
            path = row.get("link") or row["file"]
            if path not in there:
                tell("POST", files, {
                    "deliverable_type": "url" if "link" in row else "file", "path": path,
                    "title": row["label"] + (" (version %d)" % turn if turn > 1 else "")})
    finally:
        out.db.close()


def _deliver(run):
    """On a thread of its own: the files, their links, and the two places. The card comes after it."""
    failed = run.items[ID].get("failed", 0)
    try:
        files = make(run, meter.METER.program)
        rows, films = _links(run, files, failed), [run.items[film] for film in _films(run).values()]
        for place in (_premiere, _board):
            try:
                place(run, rows)
            except Exception as why:               # noqa: BLE001 - a few more tries, then without it
                if failed < TRIES:
                    raise
                run.log("deliver", place=place.__name__.strip("_"), error=repr(why))
        says = next((film["says"] for film in films if film.get("says")), None)
        if CAPTIONS in chosen(run.order) and any(not film.get("captioned") and (
                film.get("engine") or not film.get("says")) for film in films):
            says = _line("delivery-no-captions", run.order)
        run.note(ID, show=rows, says=says, made_of=films[0]["since"], error=None, failed=0)
    except Exception as why:                       # noqa: BLE001 - tried again after a rest
        run.note(ID, error=repr(why), failed=failed + 1, again_at=run.clock() + ledger.REST_S)


# ── "Change something" (R-DEL-3) ────────────────────────────────────────────

def _spoken(words, count):
    """The piece the client's own words name, "the second part", or None."""
    for said in [one for way in SPOKEN for one in way.findall(words.lower())]:
        number = decisions.NUMBERS.get(said, int(re.match(r"\d*", said)[0] or -1))
        number = count if number == 0 else number
        if 1 <= number <= count:
            return number
    return None


def _ask_writer(run, card, name, pieces, rows):
    told = []
    for n, piece in enumerate(pieces, 1):
        clip, prompt = run.items["clip-%02d" % n], run.items["%s%02d" % (clips.CLIP, n)]
        told.append("%d: from %g to %g seconds. Heard: %s. Pictures now: %s.%s" % (
            n, piece["start"], piece["end"],
            " / ".join(str(line.get("text")) for line in piece.get("lines") or ())[:300] or "music",
            ", ".join(p["id"] for p in clip.get("reference_pictures") or ()) or "none",
            " Changed before: " + prompt["change_words"] if prompt.get("change_words") else ""))
    # the delivery is open again too, so the run is not over while nobody knows what to make
    run._write([{"event": "add", "items": [dict(run.items[ID], status="todo"), {
        "id": name, "kind": "text", "counted": False, "note": "Which part the client wants changed",
        "max_chars": reference_planner.PLAN_CHARS, "brief": CHANGE_BRIEF % (
            card["change_words"], "\n".join(told),
            "\n".join("%s: %s" % (r["id"], r["label"]) for r in rows))}]}])


def _show_price(run, card):
    """What the new picture costs, as a money card that is over at once: a line in the chat and on the
    Command Center, and nothing to press. With a limit and no known price pictures.py asks a real
    question, and so does pauses.py when it goes over the limit."""
    name = "money-new-place-%d" % card["round"]
    if name in run.decisions:
        return
    lists = ladder._catalogs()
    request = pictures._request(lists, pictures.model_for(run.order.get("picture_maker"), "place", []),
                                "", [])
    # the list's price, else what one like it has cost in this run
    price = request and pauses._price(run, {"kind": "picture", "request": request}, lists)
    if not price and ladder.spend_limit_usd(run) is not None:
        return
    # in one line, so nobody ever sees it open; `shown` makes decisions.py send its end to the chat
    decisions._put(run, {
        "id": name, "run": run.folder.name, "kind": "money", "status": "closed", "show": [], "card": name,
        "ask": (_line("change-new-picture", run.order, price="$%.2f" % price) if price
                else _line("change-new-picture-no-price", run.order)),
        "options": [{"label": "Yes"}, {"label": "No"}], "opened_at": round(run.clock(), 3),
        "reminders": 0, "round": 1, "number": len(run.decisions) + 1}, shown={"chat": {"says": "open"}})


def _change(run, card):
    """Read what the client wants, then put back what has to be made again, in one ledger line."""
    name, words = "change-%d" % card["round"], card["change_words"]
    pieces = timings._json(run.items[cut_plan.CUTS]["file"])["pieces"]
    rows, reader = reference_planner._pictures(run), run.items.get(name)
    if reader is None:
        _ask_writer(run, card, name, pieces, rows)
        return
    if reader["status"] != "done":
        return
    told = story._item_text(reader) or ""
    number = next((int(n) for n in NUMBER.findall(told) if 1 <= int(n) <= len(pieces)), None) or _spoken(
        words, len(pieces))
    if number is None:                             # asked again; nothing is made on a guess
        if run.clock() >= reader["since"] + writers.BACKOFF_S:
            _ask_writer(run, card, name, pieces, rows)
        return

    new, place = [], NEW_PLACE.search(told)
    called, looks = (" ".join(part.split()) for part in place.groups()) if place else ("", "")
    called = re.sub(r"^(?:THE|AN?) |[^A-Z0-9' -]", "", called.upper())[:40].strip()
    if called and looks:
        known = next((r["id"] for r in rows if r["shot"] == "place" and called in (
            who.upper() for who in r["who"])), None)
        if known is None:
            known = next("place-%02d" % n for n in range(1, 1000) if "place-%02d" % n not in run.items)
            looks = re.split(r"[.!?](?:\s|$)", looks)[0][:200]     # it goes into the picture's name
            row = reference_planner._row(known, "place", [called], "the %s, %s" % (called, looks),
                                         change_words="a new place for the video, the %s: %s." % (
                                             called, looks))
            new = reference_planner._listed(row, rows + [row])
            _show_price(run, card)
        told = "%s\n%s" % (known, told)            # the place comes first: it is never left out

    pick = "%s%02d" % (reference_planner.PICK, number)
    again = [dict(run.items[pick], status="done", file=writers._save(run, pick, told))]
    for item in planner.items(dict(run.order, length_s=len(pieces), longest_clip_s=1)):
        piece = cut_plan.PIECE.search(item["id"])
        if not piece or int(piece[1]) != number or item["id"].startswith(cut_plan.SOUND_PIECE):
            continue
        had = run.items[item["id"]]                # money that was spent stays spent
        item.update(jobs=had["jobs"], cost=had["cost"])
        if item["id"].startswith(clips.CLIP):
            # clips.HOLD: writers.py would otherwise write this prompt in the same beat, before
            # clips.py has briefed it with the change (clips.py:292-306 takes the hold away again)
            item.update(waits_for=item["waits_for"] + [pick, clips.HOLD], change_words=" Then: ".join(
                filter(None, [had.get("change_words"), words])))
        again.append(item)
    # the new clips take the place of all that the old piece had there: its better take, what the ladder
    # cut off it, and the one that was made again for its mouths
    waits, films = run.items["join"]["waits_for"], _films(run)
    old = [w for w in waits if int((cut_plan.PIECE.match(w) or (0, 0))[1]) == number]
    at = waits.index(old[0])
    again.append(dict(run.items["join"], status="todo", waits_for=waits[:at] + [
        item["id"] for item in again if item["kind"] == "clip"] + [w for w in waits[at:] if w not in old]))
    again += [dict(run.items[name], status="todo") for name in (
        *("join" + end for end in films if end), *films.values(), ID)]
    # decisions.py brings the card back when all the others in `remade` are done, but this item shows it
    # again itself, with the new links; by then it is there and decisions.py leaves it alone
    run._write([{"event": "add", "items": new + again}, {
        "event": "decision", "id": card["id"], "remade": {
            card["id"]: "%s-%d" % (ID, card["round"] + 1), MADE_BY: ID}}])


# ── the engine's turn ───────────────────────────────────────────────────────

def _last_card(run):
    """The delivery question of the last round, or None while it is not asked."""
    card = run.decisions.get(ID)
    while card and card.get("remade"):
        card = run.decisions.get(card["remade"][card["id"]])
    return card


def _told(run, card):
    """Does every place have this card? decisions.told() says yes for a place that could not take it and
    is tried again, and says no for ever when the engine started anew after a place had it."""
    for place in decisions.FACES:
        call = decisions._calls.get((str(run.folder), place), {"signs": ()})
        if "thread" in call or decisions._behind(card, place) and (
                card["id"] not in [sign[0] for sign in call["signs"]]
                or str(call["error"]).startswith(card["id"] + ":")):
            return False
    return True


def _list(run):
    """The delivery is on the list before the polish is over, so the run is not finished without it."""
    new = [{"id": ID, "kind": "cut", "counted": False, "waits_for": list(_films(run).values()),
            "note": "Handing the video over"}]
    if WORDS in chosen(run.order):
        asked = polish._asked
        new[0]["waits_for"].append(POST)
        new.append({"id": POST, "kind": "text", "counted": False, "max_chars": POST_CHARS,
                    "note": "The words for the post", "brief": POST_BRIEF % (
                        asked(run.order, "product_name", "offer") or "the story", asked(
                            run.order, "action") or "watch the video", asked(run.order, "link") or "none")})
    run.add(new)


def work(run):
    """The engine's turn (ledger.py). The files are made on a thread of its own, one run at a time like
    a join; meter.py's own turn says that it is still going."""
    item, card = run.items.get(ID), _last_card(run)
    if item is None:
        if MADE_BY in run.items:
            _list(run)
    elif card and card["status"] == "answered" and card.get("change_words"):
        _change(run, card)
    elif item["status"] == "ready" and item.get("made_of") != run.items[MADE_BY]["since"]:
        if run.clock() >= (item.get("again_at") or 0) and meter.METER.room(run, meter.JOIN, 1):
            meter.METER.start(run, meter.JOIN, _deliver, run, program=True)
    elif item["status"] == "ready":
        card = decisions.ask(run, ID, show=item["show"], ask=" ".join(filter(None, [
            item.get("says"), _line("card-delivery-two", run.order) if len(_films(run)) > 1
            else decisions.CARDS[ID]["ask"]])))
        if _told(run, card):
            # progress.py puts the join's file on the finished card; what was delivered is there already
            for end, row in zip(_films(run), item["show"]):
                run.note("join" + end, file=row.get("link") or row["file"])
            run.land(ID, file=run.folder / FOLDER / "video.mp4")
    return False
