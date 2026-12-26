"""quick_test.py - the quick test: the start of the real video, shown and asked about first (R-VID-8).

The client turns on "Make a quick test first" under question 14 and picks 15 or 30 seconds. The run then
makes the start of the real video before the full spend: the same story, the same pictures, the same
sound, cut by cut_plan.py at the last gap between lines at or before the asked seconds (R-CUT-2), at the
test's own road and size (the R-VID-8 table, read from references/quality-modes.json and the model list):

    Best (HappyWan)          480P, pieces of 45 s at most      1 piece both sizes
    Lower cost (MiniMax H3)  768P, pieces of 15 s at most      1 piece for 15 s, 2 for 30 s
    Ultra                    standard HappyWan at 480P, 45 s  1 piece both sizes; the card says the test
                                                               is a preview of the story, not of the 4K sharpness
    Own plan / other maker   the smallest size in its entry, pieces of its longest clip

What it does while the test is made:
    - the test's sound pieces, prompts and clips get ids of their own (sound-piece-test-NN,
      prompt-clip-test-NN, clip-NN-test), so the full video's pieces are never touched;
    - every full-size piece waits on HOLD, a token that no item or question ever answers, so nothing at
      full size can be cut, requested or sent while the test is on;
    - the price of the test's pieces is worked out from the model list and written in the ledger before
      any request exists (the plan screen shows the same price first); a spending limit counts it like
      any other paid piece (pauses.py), and a maker the list has no price for is asked about first;
    - the cut-plan item holds the test's cut plan while the test runs, and the last gap at or before the
      asked seconds is the end of the test;
    - join.make joins the test clips over the first seconds of master.wav, on the meter's own thread,
      and the joined file's length is checked against the cut plan;
    - then decisions.py asks "Here is your quick test. Make the full video?" with Yes (recommended) /
      Change something / Stop here. The card carries the joined file.

After the answer:
    Yes              the full order comes back, cut_plan.py cuts the full video at its own size and
                     pieces, HOLD is let go, and the run goes on as any run. The test clips are not
                     reused: they are other items and another size.
    Stop here        every item not made yet is marked done, so the run ends here and nothing more is
                     spent.
    Change something the same, and the studio page is told needs_you (one plain sentence, no code) so
                     the client's plan screen opens again with their answers.

shortcut: none for the card now: the joined MP4 rides the mini app card like an audio file goes
today (same upload, digest and address), plays inside the card with the browser's own controls and
no autoplay, and the chat carries it too. When the service is older than the engine or the file is
over the service's 25 MB limit, the card still comes with its words and buttons and the video is
left off (decisions.py notes it once in the card's shown mark).
"""
from __future__ import annotations

import math
import re
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

from . import (clips, cut_plan, decisions, eyes, join, ladder, ledger, meter, reference_planner,
               song, timings)

STAGE = "quick-test-stage"          # our own item: what the test is, how far it went, what was paid
CARD = "quick-test"                 # decisions.CARDS["quick-test"]
HOLD = "quick-test-hold"            # a wait no item or question answers: keeps the full-size pieces back
JOIN = "quick-test-join"            # the joined test: kind "join", so ladder.py keeps its clips in order
                                    # when it splits one, and it waits on HOLD, so join.py leaves it to us
FOLDER = "quick-test"               # the test's own folder inside the run: cut plan and trimmed sound
FULL = re.compile(r"^(prompt-clip|prompt-pictures|sound-piece)-(\d+)$")
FULL_PROMPT = re.compile(r"^prompt-clip-(\d+)$")


class NoTest(ValueError):
    """The model list cannot say what the quick test should be made of."""


# ── the switch, the road, and what the test is made of ─────────────────────

def _sizes():
    """The lengths the card offers under "Make a quick test first": the one list questions.json."""
    doc = timings._json(song.SKILL_ROOT / "mini-app" / "ui" / "questions.json") or {}
    quality = next((q for q in doc.get("questions") or () if q.get("id") == "quality"), {})
    return {int(s["seconds"]) for s in (quality.get("quick_test") or {}).get("sizes") or ()
            if isinstance(s.get("seconds"), (int, float)) and not isinstance(s.get("seconds"), bool)}


def wanted(order):
    """{"seconds": n} when the quick-test switch is on and n is one of the card's lengths, else None.
    The order may carry it as quick_test {on, seconds}, under the quality answer, or as a number."""
    order = order if isinstance(order, dict) else {}
    said = order.get("quick_test", order.get("quick_test_seconds"))
    if said is None:
        for key in ("answers", "answers_by_id"):
            answers = order.get(key)
            quality = answers.get("quality") if isinstance(answers, dict) else None
            if isinstance(quality, dict) and quality.get("quick_test") is not None:
                said = quality["quick_test"]
                break
    if isinstance(said, dict):
        if said.get("on") is False:
            return None
        said = said.get("seconds")
    elif isinstance(said, bool):
        return None
    if isinstance(said, str) and said.strip().isdigit():
        said = int(said)
    if not isinstance(said, int) or isinstance(said, bool):
        return None
    return {"seconds": said} if said in _sizes() else None


def _modes():
    return timings._json(song.SKILL_ROOT / "references" / "quality-modes.json") or {}


def _road(run):
    """The road the full video is made on: its video maker decides, else the quality answer."""
    model, said = reference_planner.video_model(run), ladder._road(run, {})
    if model == ladder.VIDEO_PRIME or (model == ladder.VIDEO_BEST and said == "ultra"):
        return "ultra"
    if model and model.startswith("minimax-h3/"):
        return "lower-cost"
    if model and model != ladder.VIDEO_BEST:
        return "own-plan"
    return said if said in ("lower-cost", "ultra", "own-plan") else "best"


def _lines(word):
    found = re.search(r"(\d+)([PK])", str(word).upper())
    return int(found[1]) * (540 if found[2] == "K" else 1) if found else 0      # 4K is 2160 lines


def _smallest(row):
    """The smallest plain size in a model entry, spelled as the entry spells it."""
    sizes = [(_lines(word), str(word).strip()) for word in (row or {}).get("resolutions") or ()
             if re.fullmatch(r"\d+\s*[PK]", str(word).strip(), re.I)]
    sizes = [pair for pair in sizes if pair[0]]
    return min(sizes)[1] if sizes else None


def config(run, seconds):
    """What the test is made of on this run's road: {"road", "model", "size", "longest_s", "note"}."""
    road, modes = _road(run), _modes()
    mode = next((m for m in list(modes.get("modes") or ()) + [modes.get("ultra") or {}]
                 if m.get("id") == road), {})
    qt = mode.get("quick_test") or {}
    lists = ladder._catalogs()
    if qt.get("model"):
        model, size, note = qt["model"], qt.get("size"), qt.get("note") or ""
    else:
        model = reference_planner.video_model(run)
        size, note = _smallest(ladder._row(lists, "video", model) if model else None), ""
    row = ladder._row(lists, "video", model) if model else None
    if not model or row is None:
        raise NoTest("the model list has no video maker or size for the quick test")
    names = [row.get(k) for k in ("canonical_model_id", "display_name", "family", "aliases",
                                  "model_enum")] + [model]
    if "kling" in str(names).lower():
        raise NoTest("no Kling model is sent")
    if not size or (row.get("resolutions") and size not in row["resolutions"]):
        raise NoTest("the video maker does not make the quick test's size")
    longest = cut_plan.longest_piece(SimpleNamespace(order=dict(run.order, video_model=model)))
    return {"road": road, "model": model, "size": size, "longest_s": int(longest), "note": note}


def _price(run, cfg, pieces):
    """The test's price from the model list: one request per piece, billed by the second asked."""
    lists = ladder._catalogs()
    row = ladder._row(lists, "video", cfg["model"]) or {}
    each = [ladder.twin_price_usd(run, {"request": {"model": cfg["model"], "input": {
        "resolution": cfg["size"], "duration": piece["ask_s"]}}}, lists) for piece in pieces]
    total = None if None in each else round(sum(each), 6)
    priced = ladder._priced(row, cfg["size"])
    ask = sum(piece["ask_s"] for piece in pieces)
    rate = priced[1] if priced else (round(total / ask, 6) if total and ask else None)
    return {"usd": total, "rate_usd": rate, "ask_s": [piece["ask_s"] for piece in pieces]}


# ── the test's cut plan (R-CUT-2) ───────────────────────────────────────────

def _last_gap(pauses, target):
    """(the end, is it tight): the last gap between lines in the 12 seconds before `target` (the 6
    seconds are the last one of them), else between two words as late as it can be. A test is never
    shorter than one piece (R-CUT-2: no piece under 5 seconds)."""
    low = min(float(cut_plan.SHORTEST_S), float(target))
    for in_a_word in (False, True):
        spot = next(iter(cut_plan._spots(pauses, low, float(target), False, in_a_word)), None)
        if spot:
            return spot
    return round(float(target), 3), True


def plan_of_the_test(run, seconds, longest):
    """The cut plan of the quick test: the start of the real video, ending at the last gap at or
    before the asked seconds (R-CUT-2), its pieces no longer than the test road's longest clip."""
    sound = run.folder / song.SOUND
    master, timed = sound / "master.wav", timings._json(sound / "words.json")
    try:
        length = timings.seconds(master) if master.is_file() else 0
    except ValueError:                             # it is no sound file
        length = 0
    if not length or timed is None:
        raise cut_plan.NoSound("the finished sound is not there yet")
    words, lines = timed.get("words") or [], timed.get("lines") or []
    target = min(float(seconds), length)
    pauses = cut_plan._pauses(words, lines, length)
    end, end_tight = _last_gap(pauses, target)
    found = cut_plan.cuts(words, lines, end, longest) if end > 0 else []
    edges, pieces, scenes = [0.0] + [at for at, _ in found] + [end], [], set()
    for n, (start, stop) in enumerate(zip(edges, edges[1:]), 1):
        long = round(stop - start, 9)
        pieces.append({
            "piece": n, "start": start, "end": stop, "length_s": long, "ask_s": math.ceil(long),
            "tight": found[n - 1][1] if n <= len(found) else end_tight,
            "lines": [{k: v for k, v in line.items() if k != "words"} for line in lines
                      if line["start"] < stop and line["end"] > start]})
        scenes, before = {line["scene"] for line in pieces[-1]["lines"] if "scene" in line}, scenes
        if scenes & before:
            pieces[-1]["continuous"] = True
    return {"length_s": end, "longest_s": longest, "target_s": float(seconds), "pieces": pieces}


# ── keeping the full-size pieces back ───────────────────────────────────────

def _hold(run):
    """Hold back the full video's cut plan, sound pieces, clip prompts and picture picks with HOLD.
    Gives back True once every full clip prompt's picture pick exists, so it is held too."""
    cut = run.items.get(cut_plan.CUTS)
    if cut and cut["status"] == "todo" and HOLD not in cut["waits_for"]:
        run.note(cut_plan.CUTS, waits_for=cut["waits_for"] + [HOLD])
    ready = True
    for item in list(run.items.values()):
        if item["status"] == "done":
            continue
        if FULL.match(item["id"]) and HOLD not in item["waits_for"]:
            run.note(item["id"], waits_for=item["waits_for"] + [HOLD])
        if FULL_PROMPT.match(item["id"]):
            pick = "prompt-pictures-" + item["id"][len("prompt-clip-"):]
            if pick not in run.items:
                ready = False
    return ready


def _ready_for_test(run):
    """The cut plan's own waits (save HOLD) are done, the pictures are listed, and the sound, its words
    and the voice are there. The library is waited for too, so the whole-video price of the story has
    been worked out on the real order before the test's own model and size take the order over.
    A cut plan the engine already made at full size before this part got its turn counts as ready: its
    waits were done then, and the test's cut plan on the item takes its place (the full one is made
    again on Yes)."""
    cut = run.items.get(cut_plan.CUTS)
    library = run.items.get(reference_planner.LIBRARY)
    if cut is None or library is None or library["status"] != "done":
        return False
    if cut["status"] == "todo":
        for name in cut["waits_for"]:
            if name == HOLD:
                continue
            other = run.items.get(name)
            if other is not None:
                if other["status"] != "done":
                    return False
            elif run.decisions.get(name, {}).get("status", "open") == "open":
                return False
    sound = run.folder / song.SOUND
    voice = "voice-track.wav" if run.order.get("video") == "tv" else "voice.wav"
    return all((sound / name).is_file() for name in ("master.wav", "words.json", voice))


# ── starting the test ───────────────────────────────────────────────────────

def _cut(run, doc):
    """Cut the test's sound pieces and voice pieces from the finished sound (R-CUT-3's ffmpeg)."""
    sound = run.folder / song.SOUND
    master = sound / "master.wav"
    voice = sound / ("voice-track.wav" if run.order.get("video") == "tv" else "voice.wav")
    made = []
    for piece in doc["pieces"]:
        n = piece["piece"]
        file, voice_file = sound / ("piece-test-%02d.wav" % n), sound / ("voice-piece-test-%02d.wav" % n)
        cut_plan.cut_sound(master, file, piece["start"], piece["end"])
        cut_plan.cut_sound(voice, voice_file, piece["start"], piece["end"], fill=True)
        made.append({"file": str(file), "voice_file": str(voice_file),
                     "start_s": piece["start"], "length_s": piece["length_s"]})
    return made


def _start(run, want):
    """Make the test's cut plan, its sound pieces and its own items; hold the full video back."""
    seconds = want["seconds"]
    cfg = config(run, seconds)
    doc = plan_of_the_test(run, seconds, cfg["longest_s"])
    if not doc["pieces"]:
        raise NoTest("the sound has no piece for the quick test")
    money = _price(run, cfg, doc["pieces"])
    folder = run.folder / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    cuts = folder / "cuts.json"
    song._write_json(cuts, doc)
    made = _cut(run, doc)
    run.log("quick-test", step="plan", seconds=seconds, road=cfg["road"], model=cfg["model"],
            size=cfg["size"], longest_s=cfg["longest_s"], pieces=len(doc["pieces"]),
            ask_s=money["ask_s"], price_usd=money["usd"], rate_usd=money["rate_usd"])
    pictures = [i["id"] for i in run.items.values() if i["kind"] == "picture"]
    see = run.order.get("see") or ()
    stage = {"id": STAGE, "kind": "quick-test", "counted": False, "status": "ready",
             "note": "The quick test: the start of your video, shown before the full one",
             "waits_for": [], "phase": "testing", "seconds": seconds,
             "road": cfg["road"], "model": cfg["model"], "size": cfg["size"],
             "longest_s": cfg["longest_s"], "card_note": cfg["note"], "price_usd": money["usd"],
             "rate_usd": money["rate_usd"], "ask_s": money["ask_s"],
             "order_before": dict(run.order), "cut": str(cuts)}
    # the test's cut plan takes the cut-plan item in the same line that adds the test's items, so no
    # full-size prompt or piece can be read against it for even one beat
    cut = dict(run.items[cut_plan.CUTS], status="done", file=str(cuts), error=None,
               pieces=len(doc["pieces"]),
               tight=sum(1 for piece in doc["pieces"] if piece.get("tight")))
    new, clip_ids = [cut, stage], []
    for n, piece in enumerate(doc["pieces"], 1):
        prompt, clip, sound = ("prompt-clip-test-%02d" % n, "clip-%02d-test" % n,
                               "sound-piece-test-%02d" % n)
        clip_ids.append(clip)
        new += [
            {"id": prompt, "kind": "text", "counted": False,
             "note": "The words for quick test piece %d" % n, "waits_for": [clips.HOLD]},
            {"id": "check-" + prompt, "kind": "check", "counted": False,
             "note": "A look at: The words for quick test piece %d" % n, "waits_for": [prompt],
             "checks": prompt},
            dict({"id": sound, "kind": "cut", "counted": False, "status": "landed",
                  "note": "The sound for quick test piece %d" % n, "waits_for": []}, **made[n - 1]),
            {"id": clip, "kind": "clip", "counted": False, "note": "The quick test, piece %d" % n,
             "waits_for": [prompt, sound] + pictures + (["pictures-ok"] if "pictures" in see else [])},
            {"id": "check-" + clip, "kind": "check", "counted": False,
             "note": "A look at: The quick test, piece %d" % n, "waits_for": [clip], "checks": clip},
        ]
    new.append({"id": JOIN, "kind": meter.JOIN, "counted": False, "note": "The quick test, joined",
                "waits_for": clip_ids + [HOLD]})
    override = dict(run.order, video_model=cfg["model"], resolution=cfg["size"],
                    longest_clip_s=cfg["longest_s"])
    run._write([{"event": "add", "order": override, "items": new}])


# ── joining, checking and asking ────────────────────────────────────────────

def _make_test_video(run):
    """join.make on the test clips over the first seconds of master.wav; its length is checked."""
    stage = run.items[STAGE]
    plan = timings._json(stage.get("cut")) or {}
    if not plan.get("pieces"):
        raise RuntimeError("the quick test's cut plan is not there")
    sound = run.folder / song.SOUND
    test_master = run.folder / FOLDER / "master.wav"
    test_master.parent.mkdir(parents=True, exist_ok=True)
    cut_plan.cut_sound(sound / "master.wav", test_master, 0, plan["length_s"])
    waits, timeline = [run.items[i] for i in run.items[JOIN]["waits_for"] if i in run.items], []
    for piece in plan["pieces"]:
        name = "clip-%02d-test" % piece["piece"]
        # the later clips of a piece ladder.py split know how long they are (as join.clips has it)
        later, at = [], piece["start"] + piece["ask_s"]
        for clip in reversed([c for c in waits if c.get("ladder_root") == name]):
            at -= clip["duration_s"]
            later.insert(0, (at, eyes._path(run, clip)))
        timeline += [(piece["start"], eyes._path(run, run.items[name]))] + later
    made = join.make(timeline, test_master, run.folder / "made" / FOLDER, meter.METER.program)
    if abs(made["length_s"] - plan["length_s"]) > 1 / join.FPS + 1e-6:
        raise RuntimeError("the quick test is %.3f s and its sound is %.3f s"
                           % (made["length_s"], plan["length_s"]))
    run.move(JOIN, "ready", "sending", "sent", "landed", error=None, again_at=None, **made)


def _maybe_join(run):
    """Start the join when every clip is done. True in the turn it starts: meter.py had its turn
    before ours, so it speaks for the join only from the next beat on."""
    item = run.items[JOIN]
    if (item["status"] != "todo" or run.clock() < (item.get("again_at") or 0)
            or any(run.items[i]["status"] != "done" for i in item["waits_for"] if i in run.items)
            or not meter.METER.room(run, meter.JOIN, 1)):
        return False

    def carry():
        try:
            _make_test_video(run)
        except Exception as why:                   # noqa: BLE001 - tried again after a rest
            run.note(JOIN, error=repr(why), again_at=run.clock() + ledger.REST_S)

    meter.METER.start(run, meter.JOIN, carry, program=True)
    return True


def _choices():
    labels = list(decisions.CARDS[CARD]["options"])
    return (next(o for o in labels if o.lower() == "yes"),
            next(o for o in labels if "change" in o.lower()),
            next(o for o in labels if "stop" in o.lower()))


def _maybe_ask(run, stage):
    """Ask the one question once the test is joined and checked, the joined file on the card."""
    if run.decisions.get(CARD):
        return
    done = run.items.get(JOIN)
    if not done or done["status"] != "done" or not done.get("file"):
        return
    note, extra = stage.get("card_note") or "", {}
    if note:
        yes, _, _ = _choices()
        extra["options"] = [{"label": yes, "note": note}] + [
            o for o in decisions.CARDS[CARD]["options"] if o != yes]
    decisions.ask(run, CARD, show=[{"label": "Your quick test", "file": str(done["file"])}], **extra)
    run.note(STAGE, asked_at=run.clock(), video=str(done["file"]))


# ── the three answers ───────────────────────────────────────────────────────

def _end(run, stage, phase, **facts):
    """End the run here: what is not made yet is marked not needed, so nothing more is spent."""
    items = []
    for item in list(run.items.values()):
        if item["status"] == "done":
            continue
        if item["id"] == STAGE:
            items.append(dict(item, status="done", phase=phase, counted=False, **facts))
        else:
            items.append(dict(item, status="done", counted=False, stopped_after_quick_test=True,
                              note="Not needed: stopped after the quick test" if phase == "stopped"
                              else "Not needed: the client is changing the plan"))
    if items:
        run._write([{"event": "add", "items": items}])
    run.log("quick-test", step=phase, spent_usd=ladder.spent_usd(run), **facts)


def _needs_you(run, reason):
    """Tell the studio page the order waits on the client, so the plan screen opens again."""
    from choice_card.intake_card import channel_send
    order = channel_send.studio_order(str(run.folder))
    if not order:
        return {"posted": False, "why": "no studio order"}
    channel_send._bridge_publish()
    import studio_bridge
    key = studio_bridge.load_key()
    if not key:
        return {"posted": False, "why": "no key"}
    status, out = studio_bridge._http(
        "POST", order["base_url"].rstrip("/") + "/api/studio/orders/%s/state"
        % urllib.parse.quote(str(order["order_id"]), safe=""),
        key=key, body={"event": "needs_you", "reason": reason})
    return {"posted": bool(status and status // 100 == 2 and out.get("ok")), "status": status}


def _change(run, stage):
    """"Change something": the run ends and the client's plan screen opens again."""
    from intake_preflight.factory import client_message
    asked = run.decisions.get(CARD) or {}
    reason = client_message("PRODUCTION_GO_INVALID", settings=run.order)["getting_back_on_track"]
    if run.clock() < (stage.get("again_at") or 0):
        return
    told = _needs_you(run, reason)
    if not 0 < told.get("status", 200) < 500:      # the studio is away: held back, and asked again
        run.note(STAGE, needs_you=told, again_at=run.clock() + ledger.REST_S)
        return
    _end(run, stage, "change", change_words=asked.get("change_words") or "", needs_you=told,
         reason_code="PRODUCTION_GO_INVALID")


def _to_full_plan(run, stage):
    """Yes: the full order comes back and the full video is cut at its own size and pieces."""
    run._write([{"event": "add", "order": dict(stage.get("order_before") or {}),
                 "items": [dict(run.items[STAGE], phase="full_plan")]}])
    _full_after_yes(run, run.items[STAGE])


def _full_after_yes(run, stage):
    """cut_plan.py's full cut, then HOLD is let go so every full-size piece can go."""
    doc = cut_plan.plan(run.folder, cut_plan.longest_piece(run))
    song._write_json(run.folder / cut_plan.PLAN_FILE, doc)
    cut_plan._settle(run, len(doc["pieces"]))
    changed = {
        cut_plan.CUTS: dict(run.items[cut_plan.CUTS], file=str(run.folder / cut_plan.PLAN_FILE),
                            error=None, pieces=len(doc["pieces"]),
                            tight=sum(1 for p in doc["pieces"] if p.get("tight"))),
        STAGE: dict(run.items[STAGE], phase="full", status="landed", full_at=run.clock()),
    }
    join_item = run.items["join"]
    if join_item["status"] != "todo":
        changed["join"] = dict(join_item, status="todo")
    for item in run.items.values():
        if HOLD in item.get("waits_for", ()) and item["id"] not in changed:
            changed[item["id"]] = dict(item, waits_for=[w for w in item["waits_for"] if w != HOLD])
    run._write([{"event": "add", "items": list(changed.values())}])
    run.log("quick-test", step="yes", full_pieces=len(doc["pieces"]), at=run.clock())


def _refuse(run, why):
    """The test cannot be set up: the run ends here, nothing more is spent, and the ledger says why."""
    changed = {}
    for item in run.items.values():
        if item["status"] == "done" and item["id"] != STAGE:
            continue
        if item["id"] == STAGE:
            changed[STAGE] = dict(item, status="done", phase="off", counted=False, why=str(why),
                                  note="The quick test was not made: %s" % why)
        else:
            changed[item["id"]] = dict(item, status="done", counted=False,
                                       note="Not needed: the quick test was not made")
    changed.setdefault(STAGE, {"id": STAGE, "kind": "quick-test", "counted": False,
                               "status": "done", "phase": "off", "why": str(why), "waits_for": [],
                               "note": "The quick test was not made: %s" % why})
    run._write([{"event": "add", "items": list(changed.values())}])
    run.log("quick-test", step="refused", why=str(why))


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """The engine's turn (ledger.py). The cut and the sound pieces are done before the test's pieces
    are unlocked; the join runs on the meter's own thread. True only in the turn that starts it."""
    want = wanted(run.order)
    if not want:
        return False
    stage = run.items.get(STAGE)
    if stage is None:
        if not _hold(run) or not _ready_for_test(run):
            return False
        try:
            _start(run, want)
        except cut_plan.NoSound:
            return False
        except NoTest as why:
            _refuse(run, why)
        return False
    if stage["status"] == "done":
        return False
    phase = stage.get("phase") or "testing"
    if phase == "testing":
        _hold(run)
        if _maybe_join(run):
            return True
        picked = decisions.picked(run, CARD)
        asked = run.decisions.get(CARD) or {}
        label = (picked or {}).get("label") or (
            asked.get("answer") if asked.get("status") == "answered" else None)
        yes, change, stop = _choices()
        if label == yes:
            _to_full_plan(run, stage)
        elif label == stop:
            _end(run, stage, "stopped")
        elif label == change:
            _change(run, stage)
        else:
            _maybe_ask(run, stage)
        return False
    if phase == "full_plan":
        try:
            _full_after_yes(run, stage)
        except cut_plan.NoSound as why:
            run.note(STAGE, error=str(why))
        return False
    return False
