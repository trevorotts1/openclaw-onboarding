"""timings.py - word times for every song take, the voice of the picked one, and the real length.

R-SONG-8   each take that lands gets its word times (sound/take-N-words.json; N is the number the
           client sees, from song.py's sound/takes.json). The picked take becomes sound/master.wav
           and sound/words.json, and its voice is split off once (sound/voice.wav).
R-SONG-11  a take outside 90 to 110 percent of the ordered length is made again, 2 times at most;
           after that its real length counts. The picked song's length becomes the order's length:
           the pieces and the price are worked out again. Over the client's limit is a money
           question, and nothing after it starts without a Yes.

A look at a take and the cut plan must find their files. So this part adds free items to the list
that they wait for, and lands each one only when its files are on the disk:
    words-NN      sound/take-N-words.json is there         (check-take-NN waits for it)
    sound-files   master.wav, words.json, voice.wav and the money are settled    (cut-plan waits)

words.json, the same shape tv_drama.py writes; times are seconds from the start of master.wav:
    {"source", "approx": false, "take", "file", "length_s",
     "lines": [{"line", "part", "delivery": "sung" or "spoken", "speaker", "text", "start", "end",
                "words"}],
     "words": [{"word", "start", "end", "line"}]}        `line` is null for a word not on the sheet
A line nobody sang has no times, so it is not in `lines`; the ledger line names it.

Word times that never come do not hold a run (R-SONG-10): the take's file then has an empty word
list. That is when KIE did the job and gave no file, when it said nothing for as long as the ladder's
last wait, or when the job still fails after that wait.

For the delivery check: take_words(run_dir, take) and remake(run, song item, why). A length remake
and a delivery remake come out of the same 2.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import wave
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from . import decisions, eyes, ladder, ledger, planner, sender, song

TIMING = "ai-music-api/timeStamped-lyrics"
SPLIT = "ai-music-api/separate-vocals"
SPLIT_TYPE = "separate_vocal"
VOICE, FILES, CUTS, MONEY = "voice-split", "sound-files", "cut-plan", "money-length"

LOW, HIGH = 0.90, 1.10         # R-SONG-11: kept inside this share of the ordered length
REMAKES = 2                    # R-SONG-10 and R-SONG-11 together, for one song request
REMAKE_SHARE = "1.15"          # R-PRICE-1: 15 percent for remakes
AGAIN_S = 60                   # a failed word-times or split job is sent again after this long
ASK_AGAIN_S = 10               # a question about a finished job that got no answer
HERE = ("landed", "checked", "done")


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ── the takes ───────────────────────────────────────────────────────────────

def _songs(run):
    return [i for i in run.items.values() if i["kind"] == "sound" and i["id"].startswith("song-")]


def _takes(run):
    """The rows of sound/takes.json whose file is still the one its song item holds."""
    rows = (_json(run.folder / song.TAKES_FILE) or {}).get("takes") or []
    return [r for r in rows if (run.items.get(r["item"]) or {}).get("status") in HERE
            and r["file"] in [str(f) for f in run.items[r["item"]].get("files")
                              or [run.items[r["item"]]["file"]]]]


def _words_file(run_dir, n):
    return Path(run_dir) / song.SOUND / ("take-%d-words.json" % n)


def take_words(run_dir, take):
    """What sound/take-N-words.json holds for this row of takes.json; None until it is there. A
    file about the take that had this number before a remake does not count."""
    doc = _json(_words_file(run_dir, take["n"]))
    return doc if doc and doc["file"] == take["file"] else None


def remake(run, name, why):
    """Send a landed song request back to the ladder. False when its 2 remakes are used up.
    shortcut: a request is made again whole, so a good take from the same request goes with it;
    one take alone needs a song item of its own in song.py."""
    item = run.items[name]
    if item["status"] != "landed" or item.get("remade", 0) >= REMAKES:
        return False
    run.move(name, "check_failed", "retry", error=why, remade=item.get("remade", 0) + 1,
             send_again_at=None)
    return True


# ── words and lines ─────────────────────────────────────────────────────────

def heard(answer):
    """Suno's aligned words as [{word, start, end}]. A section tag sticks to the word after it
    ("[Verse]\\nHome"); it is not sung, so it goes."""
    from audio_c3 import lyric_timing
    words = [dict(w, word=re.sub(r"\[[^\]]*\]", " ", w["word"]).strip())
             for w in lyric_timing._aligned_from_doc(answer)]
    return sorted((w for w in words if w["word"]), key=lambda w: w["start"])


def _bare(word):
    return re.sub(r"[\W_]+", "", word.lower())


def lines_of(delivery_map, words):
    """(lines with times, the same words with their line number, the lines nobody sang)."""
    sheet = [(part, text) for part in delivery_map["parts"] for text in song._part_lines(part)]
    tokens = [(n, _bare(w)) for n, (_, text) in enumerate(sheet) for w in text.split() if _bare(w)]
    found = {}
    for a, b, size in difflib.SequenceMatcher(None, [t for _, t in tokens], [
            _bare(w["word"]) for w in words], autojunk=False).get_matching_blocks():
        for k in range(size):
            found.setdefault(tokens[a + k][0], []).append(b + k)
    words, lines = [dict(w, line=None) for w in words], []
    for n in sorted(found):
        part, text = sheet[n]
        mine = words[found[n][0]:found[n][-1] + 1]
        for word in mine:
            word["line"] = len(lines) + 1
        lines.append(dict({
            "line": len(lines) + 1, "part": part["name"], "delivery": part["delivery"],
            "speaker": part.get("speaker"), "text": text, "start": mine[0]["start"],
            "end": max(w["end"] for w in mine), "words": mine},
            **({"long_scene": part["name"]} if part.get("long_scene") else {})))
    return lines, words, [text for n, (_, text) in enumerate(sheet) if n not in found]


# ── files ───────────────────────────────────────────────────────────────────

def seconds(path):
    """The real length of a sound file."""
    try:
        with wave.open(str(path), "rb") as f:
            return round(f.getnframes() / f.getframerate(), 3)
    except (wave.Error, EOFError):                 # an MP3, as KIE sends them
        return round(eyes._probe(path)["duration"], 3)


def _to_wav(source, target):
    """The same sound as plain PCM: no re-timing, no change of level or rate."""
    new = target.with_name("." + target.name)
    try:
        wave.open(str(source), "rb").close()
        shutil.copyfile(source, new)
    except (wave.Error, EOFError):
        subprocess.run(eyes.FFMPEG + ["-v", "error", "-y", "-i", str(source), "-vn", "-c:a",
                                      "pcm_s16le", "-f", "wav", str(new)],
                       check=True, capture_output=True, timeout=eyes.TOOL_TIMEOUT_S)
    os.replace(new, target)


# ── the price (R-PRICE-1), from what is in the list and the model lists ─────

def price(run, length_s):
    """{"usd": the estimate or None, "left": what the lists have no price for}."""
    lists, road = ladder._catalogs(), ladder._road(run, {})
    modes = _json(song.SKILL_ROOT / "references" / "quality-modes.json") or {}
    mode = next((m for m in modes.get("modes", []) + [modes.get("ultra", {})]
                 if m.get("id") == road), {})

    def ask(model, **given):
        return ladder.twin_price_usd(run, {"request": {"model": model, "input": given}}, lists)

    def row(model):
        return (ladder._row(lists, "audio", model) or {}).get("pricing") or {}

    clip = ask(mode.get("video_model"), duration=length_s,
               resolution=run.order.get("resolution") or mode.get("resolution"))
    rows = [("video clips", run.order["takes_per_clip"], clip)]
    for item in list(run.items.values()):
        if item["kind"] == "picture":
            rows.append(("pictures", 1, ladder.twin_price_usd(run, item, lists)
                         if item.get("request") else ask(ladder.GPT_MODELS[0])))
        elif item["kind"] == "sound":
            rows.append(("songs", 1, ask("ai-music-api/generate")))
        elif item["kind"] == "timing":
            rows.append(("word times", 1, row(TIMING).get("usd")))
        elif item["kind"] == "split":
            rows.append(("the voice split", 1, ((row(SPLIT).get("by_type") or {}).get(
                SPLIT_TYPE) or {}).get("usd")))
    total = sum((Decimal(str(usd)) * count for _, count, usd in rows if usd), Decimal(0))
    return {"usd": float((total * Decimal(REMAKE_SHARE)).quantize(Decimal("0.01"), ROUND_HALF_UP))
            if clip else None, "left": sorted({name for name, _, usd in rows if not usd})}


def replan(run, length_s):
    """The order, the pieces and the price for the song's real length, in one ledger line, so a
    crash can not leave a join that misses a piece."""
    order = dict(run.order, length_s=length_s,
                 asked_length_s=run.order.get("asked_length_s", run.order["length_s"]))
    was = {r["id"] for r in planner.items(run.order)}
    now = {r["id"]: r for r in planner.items(order)}
    new = [r for name, r in now.items() if name not in run.items]
    over = [run.items[name] for name in sorted(was - set(now))
            if run.items.get(name, {}).get("status") == "todo"]
    gone = {i["id"] for i in over}
    join = run.items["join"]
    waits = [w for w in join["waits_for"] if w not in gone] + [
        r["id"] for r in new if r["kind"] == "clip"]
    # Ledger.add() takes no order and no known id; its "add" line holds both
    run._write([{"event": "add", "order": order, "items": new + [
        dict(i, status="done", counted=False, note="Not needed: the song is shorter")
        for i in over] + [dict(join, waits_for=waits)]}])
    cost = price(run, length_s)
    run.note(FILES, length_s=length_s, price_usd=cost["usd"], price_left=cost["left"],
             pieces=sum(name.startswith("sound-piece-") for name in now))


# ── the engine's turn ───────────────────────────────────────────────────────

class Timings:
    def __init__(self):
        self.asking, self.later, self.lengths = set(), {}, {}

    def work(self, run):
        """True while a question to KIE is on its way; everything else is a line in the ledger."""
        if VOICE not in run.items:                 # a TV drama: tv_drama.py makes these files
            return False
        self._hold(run)
        self._send_again(run)
        # song.py gives a remade request its old place back, so while one is out the numbers of
        # the other takes are not the ones the client will see
        settled = not any(s.get("remade") and s["status"] not in HERE for s in _songs(run))
        song.Song()._takes(run)                    # one may have landed since song.py's own turn
        takes = _takes(run)
        if self._lengths(run, takes):
            return False
        going = self._ask_times(run, takes)
        if settled:
            self._save_times(run, takes)
            going = self._picked(run, takes) or going
        return going

    def _hold(self, run):
        """The free items, and what waits for them. Runs before anything can have started."""
        waits = {name: "words-" + name.split("-")[2] for name in run.items
                 if re.fullmatch(r"check-take-\d+", name)}
        waits[CUTS] = FILES
        missing = [gate for gate in waits.values() if gate not in run.items]
        if missing:
            run.add([{"id": gate, "kind": "cut", "counted": False, "waits_for": [],
                      "note": "The finished sound and its word times" if gate == FILES
                      else "Word times of song %d, saved" % int(gate[6:])} for gate in missing])
        for name, gate in waits.items():
            item = run.items.get(name)
            if item and gate not in item["waits_for"]:
                run.note(name, waits_for=item["waits_for"] + [gate])

    def _send_again(self, run):
        """The ladder has no steps for these two kinds. A job that worked and gave no file is not
        sent again: it would be paid for again and give the same. Word times that will not come are
        closed here without a file, and _save_times() does the rest."""
        for item in list(run.items.values()):
            if item["kind"] not in ("timing", "split") or item["status"] in HERE:
                continue
            times, no_file = item["kind"] == "timing", str(item.get("error")).startswith("no_file")
            failed = item["status"] == "retry" and not item.get("send_again_at")
            if times and (no_file or failed and item["tries"] > ladder.SAME_AGAIN + 1):
                # Ledger.land() wants a job, and it may have none: an "add" line, as in replan()
                run._write([{"event": "add", "items": [dict(item, status="done")]}])
            elif failed and not no_file:
                run.note(item["id"], send_again_at=run.clock() + (
                    AGAIN_S if item["tries"] <= ladder.SAME_AGAIN else ladder.RESTART_S))
            elif times and item["status"] == "sent" and self._over(run, item):
                self._tracks(run, item, "")

    def _length(self, file):
        if file not in self.lengths:
            try:
                self.lengths[file] = seconds(file)
            except ValueError:                     # not a sound file: as good as no length
                self.lengths[file] = 0
        return self.lengths[file]

    def _lengths(self, run, takes):
        """True when a take was sent back for its length."""
        asked, back = run.order.get("asked_length_s", run.order["length_s"]), False
        for take in takes:
            real = self._length(take["file"])
            if not LOW * asked - 1e-6 <= real <= HIGH * asked + 1e-6:
                back = remake(run, take["item"], "length: the song is %g seconds long, not about %g"
                              % (real, asked)) or back
        return back

    # ── what KIE says about a job ───────────────────────────────────────────
    @staticmethod
    def _over(run, item):
        """Has this item waited for KIE's answer as long as the ladder's last wait?"""
        return run.clock() - item["since"] >= ladder.RESTART_S

    def _track(self, run, take):
        """What KIE calls this take, as a request names it; {} when KIE never said it, None while it
        is being asked."""
        source = run.items[take["item"]]
        rows = self._tracks(run, source, take["file"])
        if rows is None:
            return None
        row = dict(enumerate(rows, 1)).get(take["take_in_item"], {})
        return {"task_id": source["tracks"]["job"], "audio_id": row["id"]} if row.get("id") else {}

    def _tracks(self, run, item, file):
        """[{id, url}] of the job this file came from, in the order of its files; None while KIE
        is being asked. Skill 74 saves the files and does not hand these on."""
        job = next((j["task_id"] for j in item["jobs"] if Path(file).name.startswith(
            re.sub(r"[^A-Za-z0-9_-]", "", j["task_id"])[:40] + "_")), item["jobs"][-1]["task_id"])
        known = item.get("tracks") or {}
        if known.get("job") == job:
            return known["rows"]
        if job not in self.asking and run.clock() >= self.later.get(job, 0):
            self.asking.add(job)
            threading.Thread(target=self._ask, args=(run, item["id"], job), name="kie-tracks",
                             daemon=True).start()
        return None

    def _ask(self, run, name, job):
        try:
            item = run.items[name]
            told = sender.Sender(sleep=time.sleep)._ask(run, "_info", job)
            if item["kind"] == "timing":           # its time is up, and this was the last look
                if told.get("state") in ("success", "fail") and not told.get("error"):
                    self.later[job] = run.clock() + ASK_AGAIN_S       # it is over: sender.py lands it
                    return
                with run._lock:                    # sender.py looks at it too
                    if item["status"] == "sent":
                        run.move(name, "retry", send_again_at=None,
                                 error="no_file: KIE took the job and never answered")
                return
            try:
                result = told.get("response") or json.loads(told.get("resultJson") or "{}")
                rows = [{"url": u} for u in result.get("resultUrls") or []] + [
                    {"id": t.get("id"), "url": t["audio_url"]} for t in result.get("data") or []
                    if t.get("audio_url")]
            except (ValueError, TypeError, AttributeError):      # nobody can read it: it names nothing
                rows = []
            if rows or item["kind"] == "sound" and self._over(run, item):
                run.note(name, tracks={"job": job, "rows": rows})
            else:
                self.later[job] = run.clock() + ASK_AGAIN_S
        finally:
            self.asking.discard(job)

    # ── word times ──────────────────────────────────────────────────────────
    def _ask_times(self, run, takes):
        going = False
        for take in takes:
            timings = sorted((i for i in run.items.values() if i["kind"] == "timing"),
                             key=lambda i: i["id"])
            if any(i.get("take_file") == take["file"] for i in timings):
                continue
            track = self._track(run, take)
            if track is None:
                going = True
                continue
            free = next((i["id"] for i in timings if not i.get("take_file")), None)
            if free is None:                       # a remade take: the plan has three
                free = "timing-%02d" % (len(timings) + 1)
                run.add([{"id": free, "kind": "timing", "counted": True, "waits_for": [],
                          "note": "Word times for a song that was made again"}])
            run.note(free, take_file=take["file"], waits_for=[take["item"]], **(
                {"request": {"model": TIMING, "input": track}} if track else
                {"error": "no_file: KIE never said what it calls this song"}))
        return going

    def _save_times(self, run, takes):
        for take in takes:
            timing = next((i for i in run.items.values() if i.get("take_file") == take["file"]
                           and i["kind"] == "timing" and i["status"] in HERE), None)
            if timing and not take_words(run.folder, take):
                words, why = [], None
                try:
                    if not timing["file"]:         # closed in _send_again()
                        raise ValueError(timing.get("error"))
                    words = heard(_json(timing["file"]))
                except ValueError as bad:
                    why = str(bad)
                song._write_json(_words_file(run.folder, take["n"]), {
                    "source": "suno-alignedWords", "take": take["n"], "file": take["file"],
                    "length_s": self._length(take["file"]), "words": words})
                run.log("timings", take=take["n"], words=len(words), why=why)
            gate = run.items.get("words-%02d" % take["n"], {})
            if gate.get("status") == "ready" and take_words(run.folder, take):
                run.land(gate["id"], file=_words_file(run.folder, take["n"]))

    # ── the picked song ─────────────────────────────────────────────────────
    def _picked(self, run, takes):
        """One step of: files, length and price, money, the split, the voice."""
        number = re.search(r"\d+", (decisions.picked(run, "song-choice") or {}).get("label", ""))
        take = next((t for t in takes if number and t["n"] == int(number[0])), None)
        times = take and take_words(run.folder, take)
        if not times or run.items[FILES]["status"] != "ready":
            return False
        sound, gate = run.folder / song.SOUND, run.items[FILES]
        if gate.get("take_file") != take["file"]:
            _to_wav(take["file"], sound / "master.wav")
            sheet = run.items[take["item"]].get("sheet")      # U28: the take's own sheet version
            lines, words, silent = lines_of(song.load_map(
                run.folder, song.sheet_map_path(sheet, run.folder)), times["words"])
            song._write_json(sound / "words.json", dict(
                times, approx=False, length_s=seconds(sound / "master.wav"), lines=lines,
                words=words))
            run.log("timings", picked=take["n"], lines=len(lines), not_heard=silent)
            run.note(FILES, take_file=take["file"])
        if gate.get("length_s") is None:
            replan(run, seconds(sound / "master.wav"))
        if not self._money(run):
            return False
        split = run.items[VOICE]
        if not split.get("request"):
            track = self._track(run, take)
            if track is None:
                return True
            run.note(VOICE, request={"model": SPLIT, "input": dict(    # KIE takes the file as well
                track or {"audio_url": {"file": take["file"]}}, type=SPLIT_TYPE)})
        elif split["status"] in HERE:
            tracks = self._tracks(run, split, split["file"])
            if tracks is None:
                return True
            # the music comes first in KIE's own example, so the order says nothing
            voice = [n for n, t in enumerate(tracks) if re.search(r"vocals?\b", re.sub(
                r"[_\W]+", " ", t["url"].rsplit("/", 1)[-1]), re.I)]
            if len(voice) == 1:
                _to_wav(split["files"][voice[0]], sound / "voice.wav")
                run.land(FILES, file=sound / "master.wav")
            elif not split.get("error"):
                run.note(VOICE, error="KIE did not say which of the %d files is the voice"
                         % len(tracks))
        return False

    def _money(self, run):
        """May the run go on? Only the client can say yes to a price over the limit (R-DEC-6)."""
        gate, limit = run.items[FILES], ladder.spend_limit_usd(run)
        if gate["price_usd"] is None or limit is None or gate["price_usd"] <= limit:
            return True
        asked = decisions.ask(run, MONEY, kind="money", ask=(
            "Your song is %d seconds long, so the video would cost about $%.2f. Your limit is "
            "$%.2f. Is that OK?" % (round(gate["length_s"]), gate["price_usd"], limit)))
        return asked["status"] == "answered" and ladder._yes_answer(asked)


work = Timings().work
