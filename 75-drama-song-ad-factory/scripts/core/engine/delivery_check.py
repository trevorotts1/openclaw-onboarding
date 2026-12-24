"""delivery_check.py - is each part of a song take spoken or sung, the way its map says? (R-SONG-10)

The word times say where a part is (timings.py), the singing detector says how it sounds
(singing_detector.score_stem_window), and the delivery map of the sheet the take was sung from
(sound/delivery-NN.json, or sound/delivery.json when it has none of its own) says how it should
sound. A request
with a take that is off is made again: 2 times at most, together with the length rule, and through
timings.remake(), so the ledger, the ladder and the sender do the rest. In every place of a request
the best take of all its tries stays. With a spending limit set, a remake that goes over it or has
no known price is a money question first.

What it writes:
    a song item     heard {file: what verdict() gives, and "at", its place in the request}
    check-take-NN   lands with map_score, right (how many parts came out as planned), parts, says
                    (the plain line of a take that is still off) and why (it could not be checked)
and when every take is settled it opens the "song-choice" card with the three songs on it.

It never stops a run: a check that can not be done (no numpy, no word times, a full computer) lets
the take go on, and `why` says so.

shortcut: the detector was made for a voice alone and hears the whole song here, because only the
picked song is split (R-SONG-8). Loud music can hide singing or fake talking, so a part counts as
sung only when both of its rules say so, and as spoken only when both say no by a clear margin
(listen()). Near the margin the honest answer is "could not tell": no remake, no line, and `why`
in the ledger says so. A wrong line costs a remake and trust; a miss costs nothing.
"""
from __future__ import annotations

import collections
import re
from pathlib import Path

from . import decisions, ladder, meter, song, timings

CARD, MONEY = "song-choice", "money-songs"
CALLED = {"Intro": "the opening", "Outro": "the ending"}
#: The detector's sung bar is a pitch-class concentration of 0.70. Over music, "spoken" is only
#: trusted well under it, with at least this many steady notes measured; anything nearer (or its
#: two rules disagreeing) is "could not tell", never a miss.
SPOKEN_PCR_MAX, SPOKEN_MIN_NOTES = 0.5, 3

# What the client reads. shortcut: references/client-messages.json has no such lines yet.
LINE = "In song %d %s."
OVER = ("Songs that miss the plan are made again. That can cost up to $%.2f more, and your limit is "
        "$%.2f. Is that OK?")
NO_PRICE = ("Songs that miss the plan are made again. We have no known price for that. Is spending "
            "within your $%.2f limit OK?")
NO_NOTE = "You get the songs as they are."


# ── one take ────────────────────────────────────────────────────────────────

def names(parts):
    """What the client calls each part: the opening, verse 1, the bridge, chorus 2."""
    many, seen, out = collections.Counter(p["name"] for p in parts), collections.Counter(), []
    for name in (p["name"] for p in parts):
        seen[name] += 1
        plain = name.lower()
        out.append("%s %d" % (plain, seen[name]) if many[name] > 1 else CALLED.get(name) or (
            plain if name[-1].isdigit() else "the " + plain))
    return out


def listen(file, delivery_map, words):
    """[{"name", "want", "got"}] for every part of the map. `got` is sung, spoken or left out, or
    None when the detector can not tell."""
    import singing_detector                        # needs numpy, which a computer may not have
    if not words:
        raise ValueError("no word times")
    parts, heard = delivery_map["parts"], []
    lines = timings.lines_of({"parts": [dict(p, name=n) for n, p in enumerate(parts)]}, words)[0]
    for n, name in enumerate(names(parts)):
        mine = [line for line in lines if line["part"] == n]
        got = "left out"
        if mine:
            got = None
            told = singing_detector.score_stem_window(file, mine[0]["start"], mine[-1]["end"])
            pair = (told["sung"], told["appendix_a_sung"])
            if pair == (True, True):
                got = "sung"
            elif pair == (False, False) and (
                    told.get("pcr") is None or told.get("notes") is None or (
                        told["pcr"] <= SPOKEN_PCR_MAX and told["notes"] >= SPOKEN_MIN_NOTES)):
                got = "spoken"                     # a stand-in detector has no pcr/notes: both noes stand
        heard.append({"name": name, "want": parts[n]["delivery"], "got": got})
    return heard


def verdict(heard):
    """{"parts", "right", "off", "line", "score"}. The score is 1 when every part came out as planned
    and 0 when none did; a part the detector can not tell counts for half. It is never below 0:
    decisions.py gives "Change it" a 0, and that must not win from a song."""
    off = {}
    for part in heard:
        if part["got"] not in (None, part["want"]):
            how = part["got"] if part["got"] == "left out" else "%s, not %s" % (
                part["got"], part["want"])
            off.setdefault(how, []).append(part["name"])
    line = ", and ".join("%s %s" % (of[0] + " is" if len(of) == 1 else "%s and %s are" % (
        ", ".join(of[:-1]), of[-1]), how) for how, of in off.items())
    count, right = sum(map(len, off.values())), sum(p["got"] == p["want"] for p in heard)
    unsure = [p["name"] for p in heard if p["got"] is None]
    return {"parts": len(heard), "right": right, "off": count, "line": line or None,
            "why": "could not tell: %s" % ", ".join(unsure) if unsure else None,
            "score": round((len(heard) + right - count) / (2 * len(heard)), 3)}


def sheet_map(sheet_id, folder):
    """The map file of the sheet a take was sung from, or None for sound/delivery.json: no
    sheet recorded, a remade (-v) sheet (no map of its own is saved for one, and delivery.json
    is rebuilt from it), or its map file is not there."""
    if not sheet_id or not re.fullmatch(r"lyrics-\d+", str(sheet_id)):
        return None
    name = song.sheet_map_path(sheet_id)
    return name if (Path(folder) / name).is_file() else None


# ── the engine's turn ───────────────────────────────────────────────────────

class DeliveryCheck:
    def __init__(self):
        self.told = {}                             # (run folder, file) -> None while it is listened to

    def work(self, run):
        """True while a take is being listened to."""
        looks = {int(i["id"][11:]): i for i in list(run.items.values())
                 if re.fullmatch(r"check-take-\d+", i["id"]) and i["status"] != "done"}
        if not looks:                              # a TV drama, over, or the card was answered
            return self._change_it(run)
        # who is still out comes first: a song that lands after this line waits for the next turn
        songs = timings._songs(run)
        out = [s for s in songs if s["status"] not in timings.HERE]
        song.Song()._takes(run)                    # one may have landed since song.py's own turn
        takes = timings._takes(run)
        if self._listen(run, takes):
            return True
        # While a remade song is out, the numbers in takes.json are not the client's. timings.py saves
        # no word times then, so a fourth take that shows up there is never heard, or made again.
        if not all(self._heard(run, take) for take in takes):
            return False
        if not all([self._settle(run, s, takes) for s in songs if s not in out]) or out:
            return False
        if takes and all(i["status"] == "ready" for i in looks.values()):
            self._hand_on(run, looks, takes)
        return False

    @staticmethod
    def _heard(run, take):
        return (run.items[take["item"]].get("heard") or {}).get(take["file"])

    def _listen(self, run, takes):
        """Write down what was heard, and listen to every take whose word times are here."""
        times = [d for d in map(timings._json, (run.folder / song.SOUND).glob("take-*-words.json"))
                 if d]
        new, going = [], False
        for take in takes:
            key, item = (str(run.folder), take["file"]), run.items[take["item"]]
            words = next((d["words"] for d in times if d["file"] == take["file"]), None)
            if self._heard(run, take) or words is None:
                continue
            if self.told.get(key):
                run.note(item["id"], heard={**(item.get("heard") or {}), take["file"]: dict(
                    self.told.pop(key), at=take["take_in_item"])})
                continue
            going = True
            if key not in self.told:
                new.append((key, words, sheet_map(item.get("sheet"), run.folder)))
        for key, words, map_name in new[:meter.METER.room(
                run, "song check", len(new)) if new else 0]:
            self.told[key] = None
            try:
                meter.METER.start(run, "song check", self._hear, key, run.folder, words, map_name)
            except RuntimeError:                   # no thread left to give: the next turn tries again
                del self.told[key]
        return going

    def _hear(self, key, folder, words, map_name=None):
        try:
            found = verdict(listen(key[1], song.load_map(folder, map_name), words))
        except Exception as why:                   # noqa: BLE001 - a check that fails is no bad take
            found = {"off": 0, "line": None, "score": 0.5, "why": "not checked: %r" % (why,)}
        self.told[key] = found

    def _settle(self, run, source, takes):
        """True once nothing about this request's takes will change any more."""
        heard, was = source.get("heard") or {}, source.get("files") or [source["file"]]
        files, off = list(was), []
        for at in [t["take_in_item"] for t in takes if t["item"] == source["id"]]:
            # By place, because KIE's own track ids follow the place in the answer. On a tie the
            # oldest: only the last try can have the wrong length (R-SONG-11).
            best = max((f for f in heard if heard[f]["at"] == at), key=lambda f: heard[f]["score"])
            files[at - 1] = best
            off += [heard[best]["line"]] if heard[best]["off"] else []
        if off and source["status"] == "landed" and source.get("remade", 0) < timings.REMAKES:
            may = self._may_pay(run, source)
            if may is None or may and timings.remake(run, source["id"], "delivery: " + off[0]):
                return False
        if files != was:                           # song.py and timings.py take it from here
            run.note(source["id"], file=files[0], files=files)
            return False
        return True

    def _may_pay(self, run, source):
        """May this request be made again? None while the client is asked (R-DEC-6)."""
        limit, asked = ladder.spend_limit_usd(run), run.decisions.get(MONEY)
        if limit is None:
            return True
        if not asked:
            songs, spent, price = timings._songs(run), ladder.spent_usd(run), _price(run, source)
            out = sum(s["status"] not in timings.HERE for s in songs)      # paid for, not counted yet
            if None not in (spent, price) and spent + price * (1 + out) <= limit + 1e-9:
                return True
            left = sum(timings.REMAKES - s.get("remade", 0) for s in songs)
            asked = decisions.ask(run, MONEY, kind="money", ask=NO_PRICE % limit if price is None
                                  else OVER % (price * left, limit),
                                  options=["Yes", {"label": "No", "note": NO_NOTE}])
        return None if asked["status"] == "open" else ladder._yes_answer(asked)

    def _change_it(self, run):
        """An answered "Change it" ends somewhere (R-SONG-10 never stops a run).

        This asker owns the change, not decisions._remake(): that machinery would copy the lyrics
        sheet before the money question is asked (and would copy it again when the tries are used
        up), and its _come_back() will not re-ask when every show row names the same sheet. So:
        money and tries first (the same _may_pay question as a delivery remake); only then a copy
        of the one lyric sheet behind the songs shown, with the client's words on its note, which
        is the brief writers.py gives the writer; then a copy of each song request (the originals
        are done, so timings.remake() cannot take them back), waiting for that new sheet. The
        copies are heard and settled like any take, and only then is the card asked as its next
        round showing the new takes. Tries used up, or the money answered No, asks again as-is
        with a plain line and nothing is made or sent. The plan (change_lyrics, change_songs) is
        written on the decision before the copies are added, so a kill anywhere resumes it once.
        """
        latest = run.decisions.get(CARD) or {}
        while latest.get("remade"):
            latest = run.decisions.get(latest["remade"][latest["id"]]) or {}
        if latest.get("status") != "answered" or latest.get("answer") != "Change it":
            return False
        sources = timings._songs(run)
        originals = [s for s in sources if not s.get("remakes")]
        if not originals:
            return False
        words = latest.get("change_words") or ""

        def tries(source, pool=None):
            return source.get("remade", 0) + sum(
                1 for i in (pool or sources) if i.get("remakes") == source["id"])

        def ask_as_is():
            run.decision(latest["id"], remade={latest["id"]: "%s-%d" % (
                latest["card"], latest["round"] + 1)})
            song.Song()._takes(run)
            self._ask(run, timings._takes(run), NO_NOTE + " Which one?")
            return False

        baseline = latest.get("change_from")
        if baseline is None:
            baseline = {s["id"]: tries(s) for s in originals}
            run.decision(latest["id"], change_from=baseline)
        planned_songs = dict(latest.get("change_songs") or {})

        # Money and tries first: nothing is made, and nothing is sent, before both pass.
        waiting = False
        for source in originals:
            if source["id"] in planned_songs or baseline.get(source["id"], 0) >= timings.REMAKES:
                continue
            may = self._may_pay(run, source)
            if may is None:
                waiting = True
            elif not may:
                return ask_as_is()
        if waiting:
            return False
        if not planned_songs and all(
                baseline.get(s["id"], 0) >= timings.REMAKES for s in originals):
            return ask_as_is()

        # The one lyric sheet behind the songs shown, copied with the client's words on its note.
        lyrics_id = latest.get("change_lyrics")
        if lyrics_id is None:
            sheet = song.Song._lyrics_item(run)
            if sheet is None:
                lyrics_id = ""
                run.decision(latest["id"], change_lyrics="", change_sheet="")
            else:
                base, turn = re.sub(r"-v\d+$", "", sheet["id"]), 2
                while "%s-v%d" % (base, turn) in run.items:
                    turn += 1
                lyrics_id = "%s-v%d" % (base, turn)
                run.decision(latest["id"], change_lyrics=lyrics_id, change_sheet=sheet["id"])
        if lyrics_id:
            if lyrics_id not in run.items:
                sheet = run.items[latest["change_sheet"]]
                note = ("%s. Your change: %s" % (sheet.get("note") or "Song words", words)
                        if words else sheet.get("note"))
                run.add([{"id": lyrics_id, "kind": "text", "counted": True, "note": note,
                          "waits_for": list(sheet.get("waits_for") or ()),
                          "remakes": sheet["id"]}])
            copy = run.items[lyrics_id]
            if copy["status"] not in timings.HERE or not song.Song._lyrics_from_item(run, copy):
                return copy["status"] in ("todo", "writing")

        # A copy of each request that still has a try: planned on the decision first, added once.
        if not planned_songs:
            for source in originals:
                if baseline.get(source["id"], 0) >= timings.REMAKES:
                    continue
                base, turn = re.sub(r"-v\d+$", "", source["id"]), 2
                while "%s-v%d" % (base, turn) in run.items:
                    turn += 1
                planned_songs[source["id"]] = "%s-v%d" % (base, turn)
            if planned_songs:
                run.decision(latest["id"], change_songs=planned_songs)
        made = []
        for original_id, copy_id in planned_songs.items():
            if copy_id not in run.items:
                source = run.items[original_id]
                waits = [lyrics_id if w == latest.get("change_sheet") else w
                         for w in (source.get("waits_for") or ())]
                if lyrics_id and lyrics_id not in waits:
                    waits.append(lyrics_id)
                note = ("%s. Your change: %s" % (source.get("note") or "Song request", words)
                        if words else source.get("note"))
                run.add([{"id": copy_id, "kind": "sound", "counted": True, "note": note,
                          "waits_for": waits, "remakes": original_id}])
            made.append(run.items[copy_id])

        # Heard and settled, like any take; the card comes back only after that.
        sources = timings._songs(run)
        song.Song()._takes(run)
        takes = timings._takes(run)
        if any(c["status"] not in timings.HERE for c in made):
            return self._listen(run, takes)
        if not takes or self._listen(run, takes):
            return bool(takes)
        if not all(self._heard(run, take) for take in takes):
            return False
        if not all(self._settle(run, s, takes) for s in sources):
            return False
        run.decision(latest["id"], remade={latest["id"]: "%s-%d" % (
            latest["card"], latest["round"] + 1)})
        self._ask(run, takes, None if made else NO_NOTE + " Which one?")
        return False

    def _ask(self, run, takes, ask_text):
        found = {take["n"]: self._heard(run, take) for take in takes}
        decisions.ask(run, CARD, options=[
            {"label": "Song %d" % n, "score": f["score"], "note": f["line"] and f["line"] + "."}
            for n, f in found.items()],
            show=[{"label": "Song %d" % take["n"], "file": take["file"]} for take in takes],
            **({"ask": ask_text} if ask_text else {}))

    def _hand_on(self, run, looks, takes):
        """The song card, then the looks. The best score is used when the client did not want to see
        the songs (R-DEC-3)."""
        found = {take["n"]: self._heard(run, take) for take in takes}
        self._ask(run, takes, None)
        for n, look in looks.items():
            f = found.get(n, {})
            run.land(look["id"], map_score=f.get("score"), right=f.get("right"),
                     parts=f.get("parts"), says=LINE % (n, f["line"]) if f.get("line") else None,
                     why=f.get("why"))


def _price(run, source):
    """What one more try of a song request costs, its word times included; None: not in the lists."""
    lists = ladder._catalogs()
    each = [ladder.twin_price_usd(run, source, lists)] + [
        ((ladder._row(lists, "audio", timings.TIMING) or {}).get("pricing") or {}).get("usd")
    ] * run.order["takes_per_request"]
    return None if None in each else sum(each)


work = DeliveryCheck().work
