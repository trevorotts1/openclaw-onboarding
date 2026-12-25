"""quick_test.py - the quick test: the first 15 or 30 seconds of the real video, joined and shown, before the full spend.

R-VID-8  The client turns on "Make a quick test first" under question 14 and picks 15 or 30 seconds. The
         test is the start of the real video: the same story, the same pictures, the same sound. It ends
         at the last gap between lines at or before 15 or 30 seconds (R-CUT-2), cut by cut_plan.py with
         the longest clip of the test's road. What is made depends on the road (quality-modes.json):
             Best (HappyWan)      1 piece on happywan/video at 480P
             Lower cost (H3)      1 piece at 15 s, 2 at 30 s, on minimax-h3/reference-to-video at 768P
             Ultra                1 piece on standard happywan/video at 480P (a preview of the story)
             Own plan             the smallest size in its entry, clips as long as its longest clip
         The price is counted from the model list and written down before anything is sent. The test is
         joined, checked and shown like a small delivery, with one question: "Here is your quick test.
         Make the full video?" Yes (recommended) / Change something / Stop here.
         On Yes the full video is made at the full size by the usual plan (cut_plan.py, the road of the
         order); the quick clips are not reused. "Stop here" ends the run with no more spend. "Change
         something" stops the full video and writes the plan-reopen record (control/plan-reopen.json and
         reopen_plan on the decision) for the page; the plan screen itself is not this file's.
         The test's cost stays in the run's ledger, so it counts against the client's spending limit.

The order may hold: quick_test = {"on": true, "seconds": 15 or 30} (the answer to question 14, more.
quick_test, as the mini app sends it), or quick_test = 15 or 30. Off or absent: this file does nothing.

How it runs. The planner's video items (cut-plan, prompts, sound pieces, clips, looks, join) are the
full video's. While the quick test is on, cut-plan waits for the quick-test question, so nothing of the
full video starts and nothing goes out at full size. The quick test adds its own pieces (quick-clip-NN,
its prompt, its pictures pick, its sound cut, its look), and the road's own request builder makes each
clip's request (video_happywan._prepare, video_h3._request, video_generic._prepare) for the quick
model and size. sender.py, pauses.py and the ladder.py do the rest, unchanged.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from . import (cut_plan, decisions, eyes, join, ladder, ledger, pictures, reference_planner,
               song, timings, video_generic, video_h3, video_happywan)

CARD = "quick-test"                 # the decision id; decisions.CARDS has its words and choices
STATE = "quick-test.json"           # what this part knows about the run's quick test
HOLD = "quick-plan-hold"            # keeps cut-plan at landed until the answer is Yes
REOPEN = Path("control") / "plan-reopen.json"
PROMPT, PICK = "prompt-clip-quick-%02d", "prompt-pictures-quick-%02d"
SOUND, CLIP, CHECK = "sound-piece-quick-%02d", "quick-clip-%02d", "quick-check-%02d"
CHECK_PROMPT = "check-prompt-clip-quick-%02d"
SIZES = (15, 30)                    # R-VID-8: the two sizes of the switch
PIECE = cut_plan.PIECE
FULL = re.compile(r"^(cut-plan|join)$")


# ── what the order and the lists say ────────────────────────────────────────

def setting(order):
    """The seconds the quick-test switch is on for (15 or 30), or None."""
    if not isinstance(order, dict):
        return None
    value = order.get("quick_test", order.get("quick_test_seconds"))
    if isinstance(value, dict):
        value = value.get("seconds") if value.get("on", True) else None
    if isinstance(value, bool) or value is None:
        return None
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds in SIZES and float(value) == seconds else None


def _modes():
    doc = json.loads((song.SKILL_ROOT / "references" / "quality-modes.json").read_text(encoding="utf-8"))
    return {m["id"]: m for m in list(doc.get("modes") or []) + [doc.get("ultra") or {}] if m.get("id")}


def _lines(word):
    found = re.search(r"(\d+)([PK])", str(word).upper())
    return int(found[1]) * (540 if found[2] == "K" else 1) if found else 0


def _smallest(row):
    sizes = list((row or {}).get("resolutions") or [])
    return min(sizes, key=_lines) if sizes else None


def _longest(row, order):
    known = video_generic._lengths(row)[0]
    return known[-1] if known else int(order.get("longest_clip_s") or 0)


def facts(run):
    """What this run's quick test is: road, model, size, longest clip, seconds, row. None when off."""
    seconds = setting(run.order)
    if seconds is None:
        return None
    lists = ladder._catalogs()
    model = reference_planner.video_model(run)
    road = ladder._road(run, {"request": {"model": model}}) if model else ladder._road(run, {})
    if road in ("best", "lower-cost", "ultra"):
        block = (_modes().get(road) or {}).get("quick_test") or {}
        model, size = block.get("model"), block.get("size")
    else:
        row = ladder._row(lists, "video", model) if model else None
        if row is not None and video_generic.problem(row):
            return {"seconds": seconds, "road": road, "error": video_generic.problem(row)}
        size = _smallest(row)
    row = ladder._row(lists, "video", model) if model else None
    if row is None or not size:
        return {"seconds": seconds, "road": road,
                "error": "the model list does not know this video maker"}
    longest = _longest(row, run.order)
    if not longest:
        return {"seconds": seconds, "road": road, "error": "the model list names no clip length"}
    return {"seconds": seconds, "road": road, "model": model, "size": size,
            "longest_s": longest, "row": row}


# ── the cut plan of the test (R-CUT-2) ──────────────────────────────────────

def _end_at(words, lines, length_s, seconds):
    """(the second the test ends, was it found between words) - the middle of the last gap at or
    before `seconds`; the gap's edge at `seconds` when its middle is after it; without a gap, as
    late as can be between two words, marked tight."""
    pauses = cut_plan._pauses(words, lines, length_s)
    ends = []
    for start, stop, gap in pauses:
        if not gap or start >= seconds:
            continue
        middle = round((start + stop) / 2, 3)
        if middle <= seconds and middle >= start:
            ends.append(min(middle, stop))
        elif start < seconds <= stop:
            ends.append(round(seconds, 3))
    if ends:
        return max(ends), False
    spots = [cut_plan._between((s, e, g), 0, seconds) for s, e, g in pauses if s < seconds]
    spots = [at for at in spots if at and at > 0]
    return (max(spots) if spots else round(min(seconds, length_s), 3)), True


def plan(run, info):
    """The quick test's cut plan (the shape of cut_plan.plan), or None until the sound is there."""
    sound = run.folder / song.SOUND
    master, timed = sound / "master.wav", timings._json(sound / "words.json")
    if not master.is_file() or not timed:
        return None
    try:
        length = timings.seconds(master)
    except ValueError:
        return None
    if not length:
        return None
    words, lines = timed.get("words") or [], timed.get("lines") or []
    end, tight_end = _end_at(words, lines, length, info["seconds"])
    longest = info["longest_s"]
    try:
        found = cut_plan.cuts(words, lines, end, longest)
    except StopIteration:                      # shorter than any piece the rule can make
        found = []
    edges = [0.0] + [at for at, _ in found] + [end]
    pieces = []
    for n, (start, stop) in enumerate(zip(edges, edges[1:]), 1):
        long = round(stop - start, 9)
        pieces.append({
            "piece": n, "start": start, "end": stop, "length_s": long, "ask_s": math.ceil(long),
            "tight": n <= len(found) and found[n - 1][1] or (n == len(edges) - 1 and tight_end),
            "lines": [{k: v for k, v in line.items() if k != "words"} for line in lines
                      if line["start"] < stop and line["end"] > start]})
    return {"length_s": end, "longest_s": longest, "pieces": pieces}


def price(run, info, quick_plan):
    """What the quick clips cost in dollars, from the model list, or None when it has no price."""
    total = sum(piece["ask_s"] for piece in quick_plan["pieces"])
    return ladder.twin_price_usd(run, {"request": {"model": info["model"], "input": {
        "resolution": info["size"]}}, "duration_s": total})


# ── the record this part keeps ──────────────────────────────────────────────

def _load(run):
    try:
        doc = json.loads((run.folder / STATE).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def _save(run, state):
    ledger._replace(run.folder / STATE, json.dumps(state, ensure_ascii=False, indent=1) + "\n")


class _Ordered:
    """The run as one road builder sees it: the same ledger, with the quick test's own order."""

    def __init__(self, run, order):
        self._run, self.order = run, order

    def __getattr__(self, name):
        return getattr(self._run, name)


# ── the engine's turn ───────────────────────────────────────────────────────

def _hold(run):
    """Keep cut-plan from starting until the quick-test question is answered, and keep it at
    `landed` (not `done`) if a broken start let it make the full plan already."""
    item = run.items.get(cut_plan.CUTS)
    if item is None or item["status"] == "done":
        return
    if item["status"] == "todo" and CARD not in item["waits_for"]:
        run.note(item["id"], waits_for=item["waits_for"] + [CARD])
    if HOLD not in run.items:
        run.add([{"id": HOLD, "kind": "check", "counted": False, "checks": cut_plan.CUTS,
                  "waits_for": [CARD], "note": "The quick test holds back the full video"}])


def _ready(run):
    """The sound is there: master.wav, words.json and the voice alone."""
    sound = run.folder / song.SOUND
    voice = "voice-track.wav" if run.order.get("video") == "tv" else "voice.wav"
    return ((sound / "master.wav").is_file() and timings._json(sound / "words.json") is not None
            and (sound / voice).is_file())


def _items(run, info, quick_plan):
    """The quick test's own items, with the sound of each piece cut out of the master and the
    voice alone, as cut_plan.py cuts them."""
    sound, made = run.folder / song.SOUND, []
    voice_name = "voice-track.wav" if run.order.get("video") == "tv" else "voice.wav"
    for piece in quick_plan["pieces"]:
        n = piece["piece"]
        part = sound / ("quick-piece-%02d.wav" % n)
        cut_plan.cut_sound(sound / "master.wav", part, piece["start"], piece["end"])
        voice = sound / ("quick-voice-piece-%02d.wav" % n)
        if (sound / voice_name).is_file():
            cut_plan.cut_sound(sound / voice_name, voice, piece["start"], piece["end"], fill=True)
            voice_file = str(voice)
        else:
            voice_file = str(part)
        note_p = "The words for quick-test piece %d" % n
        made += [
            {"id": SOUND % n, "kind": "cut", "counted": False, "status": "done",
             "note": "The sound for quick-test piece %d" % n, "file": str(part),
             "voice_file": voice_file, "start_s": piece["start"], "length_s": piece["length_s"]},
            {"id": PICK % n, "kind": "text", "counted": False, "waits_for": ["library"],
             "note": "The pictures of quick-test piece %d" % n},
            {"id": PROMPT % n, "kind": "text", "counted": True, "waits_for": [PICK % n, "library"],
             "note": note_p},
            {"id": CHECK_PROMPT % n, "kind": "check", "counted": False, "waits_for": [PROMPT % n],
             "checks": PROMPT % n, "note": "A look at: " + note_p},
            {"id": CLIP % n, "kind": "clip", "counted": True,
             "waits_for": [PROMPT % n, SOUND % n, "library"],
             "note": "Quick test video piece %d" % n, "length_s": piece["length_s"]},
            {"id": CHECK % n, "kind": "check", "counted": True, "waits_for": [CLIP % n],
             "checks": CLIP % n, "note": "A look at: quick test video piece %d" % n}]
    return made


def _start(run, info, old=None):
    """Set the quick test going: the plan, the price first, and its items. False while the sound
    is not there yet. A kill between the items and the record adds nothing a second time."""
    if not _ready(run):
        return False
    quick_plan = plan(run, info)
    if quick_plan is None:
        return False
    cost = price(run, info, quick_plan)
    fresh = (CLIP % 1) not in run.items
    if fresh:
        # the price first: written down before any clip item exists or can be sent
        run.log("quick-test", action="price", price_usd=cost, model=info["model"],
                size=info["size"], seconds=info["seconds"], road=info["road"],
                pieces=len(quick_plan["pieces"]), end_s=quick_plan["length_s"])
        path = run.folder / cut_plan.PLAN_FILE
        song._write_json(path, quick_plan)
        item = run.items.get(cut_plan.CUTS)
        if item is not None:
            run.note(item["id"], file=str(path), pieces=len(quick_plan["pieces"]),
                     tight=sum(p["tight"] for p in quick_plan["pieces"]), error=None)
        run.add(_items(run, info, quick_plan))
    state = dict(old or {}, seconds=info["seconds"], road=info["road"], model=info["model"],
                 size=info["size"], price_usd=cost, end_s=quick_plan["length_s"],
                 plan=quick_plan, asked=(old or {}).get("asked", False),
                 answer=(old or {}).get("answer"), joined=(old or {}).get("joined"), done=False)
    _save(run, state)
    if fresh:
        run.log("quick-test", action="plan", pieces=len(quick_plan["pieces"]),
                lengths=[piece["ask_s"] for piece in quick_plan["pieces"]],
                end_s=quick_plan["length_s"], tight_end=any(p["tight"] for p in quick_plan["pieces"]))
    return True


def _files(run, clip):
    """Every picked picture has its file on the clip (the pick's items have landed); False if not."""
    given = clip.get("reference_pictures")
    if given is None:
        return False
    filled, ok = [], bool(given)
    for picture in given:
        file = picture.get("file") or (
            run.items.get(reference_planner._now(run, picture["id"])) or {}).get("file")
        if not file:
            ok = False
        filled.append(dict(picture, file=file))
    if ok and filled != list(given):
        run.note(clip["id"], reference_pictures=filled)
    return ok


def _requests(run, info, state):
    """Put the road's own request on every quick clip that is ready and has none."""
    mine = [i for i in list(run.items.values())
            if i["id"].startswith("quick-clip-") and i["kind"] == "clip"
            and i["status"] == "ready" and not i.get("request")]
    if not mine:
        return
    reference_planner._picks(run)                       # the pictures' files, as the pick asks
    lists = ladder._catalogs()
    order = dict(run.order, resolution=info["size"], video_model=info["model"],
                 quality=info["road"] if info["road"] in ("best", "lower-cost", "ultra", "own-plan")
                 else run.order.get("quality"))
    shim = _Ordered(run, order)
    for clip in mine:
        clip = run.items[clip["id"]]
        if clip["status"] != "ready" or clip.get("request") or not _files(run, clip):
            continue
        model = info["model"]
        if model in video_happywan.MODELS:
            video_happywan._prepare(shim, clip, model, lists)
        elif model == video_h3.MODEL:
            request = video_h3._request(shim, clip, lists)
            why = "H3 can not make this piece: no words, no picture, or more than the model list allows"
            if request is None:
                if clip.get("error") != why:
                    run.note(clip["id"], error=why)
            elif not pictures._unpriced(run, lists, request) or pictures._said_yes(shim):
                run.note(clip["id"], request=request, error=None)
        else:
            row = ladder._row(lists, "video", model)
            video_generic._prepare(shim, clip, model, row)


def _quick_clips_done(run):
    mine = [i for i in run.items.values()
            if i["kind"] == "clip" and (i["id"].startswith("quick-clip-")
                                        or str(i.get("ladder_root") or "").startswith("quick-clip-"))]
    return bool(mine) and all(i["status"] == "done" for i in mine)


def _timeline(run, quick_plan):
    """[(start, file)] of the quick clips in the order the cut plan shows them, splits included."""
    found = []
    for piece in quick_plan["pieces"]:
        root = CLIP % piece["piece"]
        item = run.items[root]
        found.append((piece["start"], eyes._path(run, item)))
        later, at = [], piece["start"] + piece["ask_s"]
        children = [c for c in run.items.values() if c.get("ladder_root") == root]
        for clip in reversed(children):
            at -= clip["duration_s"]
            later.insert(0, (at, eyes._path(run, clip)))
        found += later
    return found


def _show(run, info, state):
    """Join the quick clips with the start of the sound, check the file, and ask the one question."""
    if state.get("asked") or not _quick_clips_done(run):
        return
    if run.clock() < (state.get("join_again_at") or 0):
        return
    sound, quick_plan = run.folder / song.SOUND, state["plan"]
    master = sound / "quick-test.wav"
    try:
        end = quick_plan["length_s"]
        cut_plan.cut_sound(sound / "master.wav", master, 0, end if end < timings.seconds(
            sound / "master.wav") else None)
        # shortcut: the small join runs in the engine's turn; a long clip on a busy disk could hold
        # the beat for a few seconds - move it to meter.METER.start if a run ever shows that.
        made = join.make(_timeline(run, quick_plan), master, run.folder / "made" / "quick-join")
    except Exception as why:                       # noqa: BLE001 - tried again after a rest
        state = dict(state, join_error=repr(why), join_again_at=run.clock() + ledger.REST_S)
        _save(run, state)
        run.log("quick-test", action="join-failed", error=repr(why))
        return
    state = dict(state, joined=made["file"], joined_length_s=made["length_s"], join_error=None,
                 join_again_at=None)
    _save(run, state)
    run.log("quick-test", action="joined", file=made["file"], length_s=made["length_s"])
    decisions.ask(run, CARD, show=[{"file": made["file"], "label": "Your quick test"}])
    state = dict(state, asked=True)
    _save(run, state)
    run.log("quick-test", action="asked", decision=CARD, file=made["file"])


def _mark_rest_done(run, note):
    """No more spend from this part of the run: everything not done is marked done, not counted."""
    rows = [dict(item, status="done", counted=False, note=note)
            for item in list(run.items.values()) if item["status"] != "done"]
    if rows:
        run._write([{"event": "add", "items": rows}])


def _release(run, state):
    """Yes: the full video goes on. Let cut-plan run the full plan (or finish the one already made)
    and release the hold."""
    item = run.items.get(cut_plan.CUTS)
    if item is not None and item["status"] in ("landed", "checked"):
        # a broken start let the full plan be made before the question: make it again for the full
        # size, and settle the pieces the sound really gives (as cut_plan._make does)
        doc = cut_plan.plan(run.folder, cut_plan.longest_piece(run))
        song._write_json(run.folder / cut_plan.PLAN_FILE, doc)
        cut_plan._settle(run, len(doc["pieces"]))
        run.note(item["id"], file=str(run.folder / cut_plan.PLAN_FILE), pieces=len(doc["pieces"]),
                 tight=sum(p["tight"] for p in doc["pieces"]), error=None)
        run.log("quick-test", action="full-plan", pieces=len(doc["pieces"]))
    elif item is not None and item["status"] == "done":
        run.log("quick-test", action="full-plan", by="already released")
    else:
        run.log("quick-test", action="full-plan", by="cut_plan.py")
    hold = run.items.get(HOLD)
    if hold is not None and hold["status"] != "done":
        run._write([{"event": "add", "items": [dict(hold, status="done")]}])


def _answer(run, info, state):
    rec = run.decisions.get(CARD)
    if not rec or rec["status"] != "answered":
        return
    answer = str(rec.get("answer") or "")
    state = dict(state, answer=answer, done=True)
    if ladder._yes_answer(rec):
        _release(run, state)
        _save(run, state)
        run.log("quick-test", action="yes", answer=answer)
        return
    words = rec.get("change_words")
    if "change" in answer.lower():
        record = {"at": run.clock(), "change_words": words, "answer": answer,
                  "run": run.folder.name, "reopen": "plan"}
        (run.folder / REOPEN).parent.mkdir(parents=True, exist_ok=True)
        ledger._replace(run.folder / REOPEN, json.dumps(record, ensure_ascii=False, indent=1) + "\n")
        run.decision(CARD, reopen_plan=True, change_words=words)
        _mark_rest_done(run, "Not needed: the client asked to change something at the quick test")
        _save(run, state)
        run.log("quick-test", action="reopen-plan", answer=answer, change_words=words,
                file=str(REOPEN))
        return
    _mark_rest_done(run, "Not needed: you stopped at the quick test")
    _save(run, state)
    run.log("quick-test", action="stop", answer=answer)


def work(run):
    """The engine's turn (ledger.py): quick test first, then the one question, then the full video,
    stop, or the plan again. Does nothing at all when the quick-test switch is off."""
    if setting(getattr(run, "order", None)) is None:
        return False
    state = _load(run)
    if state is not None and state.get("done"):
        return False
    info = facts(run)
    if info is None:
        return False
    if info.get("error"):
        if state is None:
            _save(run, {"done": True, "error": info["error"]})
            run.log("quick-test", action="refused", error=info["error"])
        return False
    _hold(run)
    if state is None or not state.get("plan"):
        _start(run, info, state)
        state = _load(run)
        if state is None:
            return False
    if not state.get("asked"):
        _requests(run, info, state)
        _show(run, info, state)
        return False
    _answer(run, info, state)
    return False
