"""song.py - the new song sheet, the delivery map and the Suno V6_1 takes.

Drama-Studio.spec.md R-SONG-1 to R-SONG-7 are the rules. The sheet's own data lives in
references/prompt-templates/models/suno-v6.json under "song_sheet"; takes_per_request comes from
68-kie-audio/models.json (suno-generate). No threshold, tag name, model value or rate is written
in code.

    check_style(text)                     R-SONG-1  sound words only, comma list, max chars
    move_negatives(style, negative_tags)  R-SONG-2  "no rap" moves to negative_tags
    check_tag(tag) / check_tags(text)     R-SONG-3  plain tags, delivery named, nothing else
    check_lines(parts)                    R-SONG-4  lines read the way they are delivered
    chorus_count(s) / word_budget(s, spoken_s)
                                          R-SONG-5  words per second sung and spoken
    parse_sheet / make_map / check_map / check_map_matches / check_agreement / save_map
                                          R-SONG-6  the delivery map, sound/delivery.json, and one
                                                    sound/delivery-NN.json per landed lyric sheet
    one_long_scene / strip_mark           R-VID-4   the writer's ONE LONG SCENE answer marks one
                                                    part of the map as one long scene (no mark on
                                                    a missing or strange answer)
    lyrics_brief(seconds)                 the lyric writer's brief: sheet rules and counts
    takes_per_request / requests_needed / build_request / check_request / select_takes
                                          R-SONG-7  V6_1, variety 1, enough requests for 3 takes
    build_song(lyrics, style, title, seconds, negative_tags, vocal_gender)
                                          the whole sheet in one call (raises SongError)

The engine calls work(run): it sets the brief on every waiting lyrics-NN item, each ready song-NN
item gets its `request` note built from the run's order or the landed lyrics-NN words, the map of
the sheet in use is saved as <run>/sound/delivery.json (the file its readers expect) with one
sound/delivery-NN.json beside it for every landed sheet, and the first three takes that land are
kept in <run>/sound/takes.json.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from . import ledger

SKILL_ROOT = Path(__file__).resolve().parents[3]
SHEET_PATH = SKILL_ROOT / "references" / "prompt-templates" / "models" / "suno-v6.json"
SOUND = "sound"
MAP_FILE = "sound/delivery.json"
TAKES_FILE = "sound/takes.json"
SUNO_ENTRY = "suno-generate"
MARK = "ONE LONG SCENE:"   # R-VID-4: the lyric writer's one-line answer naming the long-scene part

_SHEETS = {}


class SongError(ValueError):
    """The song sheet, the map or the request breaks a rule."""


def sheet(path=None):
    """The new song sheet block from suno-v6.json (read once per path)."""
    where = Path(path) if path else SHEET_PATH
    key = str(where)
    if key not in _SHEETS:
        try:
            doc = json.loads(where.read_text(encoding="utf-8"))
        except OSError as why:
            raise SongError("the Suno model block is missing: %s (%s)" % (where, why)) from why
        except ValueError as why:
            raise SongError("the Suno model block is not JSON: %s (%s)" % (where, why)) from why
        block = doc.get("song_sheet")
        if not isinstance(block, dict):
            raise SongError("the Suno model block has no song_sheet: %s" % where)
        _SHEETS[key] = block
    return _SHEETS[key]


# ── small measures ──────────────────────────────────────────────────────────

def _words(text):
    return len(str(text).split())


def _syllables(line):
    """Rough sung syllable count: vowel groups, silent final e, 'le' kept."""
    total = 0
    for raw in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", str(line)):
        w = raw.lower().replace("'", "")
        groups = re.findall(r"[aeiouy]+", w)
        n = len(groups)
        if n == 0:
            total += 1
            continue
        if (n > 1 and w.endswith("e") and len(w) > 2 and w[-2] not in "aeiouy"
                and not w.endswith(("le", "ee", "ye"))):
            n -= 1
        total += max(1, n)
    return total


def _inner_hyphens(word):
    return sum(1 for k in range(1, len(word) - 1)
               if word[k] == "-" and word[k - 1].isalpha() and word[k + 1].isalpha())


def _dedupe(problems):
    out = []
    for p in problems:
        if p not in out:
            out.append(p)
    return out


def _tag_base(inner):
    return inner[7:].strip() if inner.startswith("Spoken ") else inner


def _part_lines(part):
    out = []
    for line in part.get("lines") or ():
        out.append(str(line.get("text", "")) if isinstance(line, dict) else str(line))
    return out


def _part_deliveries(part):
    """Every delivery a part names: its own, and any a line names (a mixed part shows both)."""
    seen = set()
    d = part.get("delivery")
    if isinstance(d, (list, tuple, set)):
        seen |= {str(x).strip().lower() for x in d if str(x).strip()}
    elif d is not None and str(d).strip():
        seen.add(str(d).strip().lower())
    for line in part.get("lines") or ():
        if isinstance(line, dict) and line.get("delivery"):
            seen.add(str(line["delivery"]).strip().lower())
    return seen


def _parts_of(doc):
    parts = doc.get("parts") if isinstance(doc, dict) else doc
    return list(parts) if isinstance(parts, (list, tuple)) else []


# ── R-SONG-1: the style box is sound words only ─────────────────────────────

def check_style(text):
    """R-SONG-1: every way a style box breaks the rule ([] = it passes)."""
    rules = sheet()["style_rules"]
    text = "" if text is None else str(text)
    if not text.strip():
        return ["the style box is empty"]
    bad = []
    if len(text) > rules["max_chars"]:
        bad.append("style is %d characters, over %d" % (len(text), rules["max_chars"]))
    if rules.get("no_full_stop") and "." in text:
        bad.append("style has a full stop: it must be sound words, not a sentence")
    for mark in ("!", "?", ";"):
        if mark in text:
            bad.append("style has %r: no sentences or orders" % mark)
    low = text.lower()
    for word in rules["forbidden_words"]:
        if re.search(r"\b%s\b" % re.escape(word), low):
            bad.append("style has the instruction %r: sound words only" % word)
    if rules.get("must_be_a_comma_list") and "," not in text:
        bad.append("style must be a comma list of sound words")
    return bad


def _spoken_phrase(parts):
    phrases = sheet()["style_rules"]["spoken_phrases"]
    names = [str(p.get("name") or "").lower() for p in parts if p.get("delivery") == "spoken"]
    if not names:
        return None
    if any(n == "intro" for n in names):
        return phrases["intro"]
    if all(n == "outro" for n in names):
        return phrases["outro"]
    return phrases["any"]


def _with_spoken_phrase(style, parts):
    style = str(style or "").strip().rstrip(",")
    phrase = _spoken_phrase(parts)
    if phrase is None or re.search(r"\bspoken\b", style, re.I):
        return style
    return "%s, %s" % (style, phrase) if style else phrase


# ── R-SONG-2: what to keep out goes in negative_tags ────────────────────────

def move_negatives(style, negative_tags=""):
    """R-SONG-2: phrases like 'no rap' leave the style box and join negative_tags."""
    kept, moved = [], []
    for piece in str(style or "").split(","):
        part = piece.strip()
        if not part:
            continue
        m = re.match(r"^(?:no|not|without)\s+(.+?)(?:\s+(?:at all|please))?$", part, re.I)
        if m and m.group(1).strip(" ."):
            moved.append(m.group(1).strip(" ."))
            continue
        kept.append(part)
    tags = [t.strip() for t in str(negative_tags or "").split(",") if t.strip()]
    seen = {t.lower() for t in tags}
    for word in moved:
        if word.lower() not in seen:
            tags.append(word)
            seen.add(word.lower())
    return ", ".join(kept), ", ".join(tags)


# ── R-SONG-3: short plain tags that say how the part is delivered ───────────

def _allowed_tag(inner):
    rules = sheet()["tags"]
    if inner in rules["sung"] or inner in rules["spoken"]:
        return True
    for pattern in rules.get("numbered") or ():
        head = pattern.split(" N")[0]
        if re.fullmatch(re.escape(head) + r" \d+", inner):
            return True
    return False


def check_tag(tag):
    """R-SONG-3: every way one tag breaks the rule ([] = it is short and plain)."""
    rules = sheet()["tags"]
    inner = str(tag or "").strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1].strip()
    bad = []
    for mark in rules.get("forbidden_chars") or ():
        if mark in inner:
            bad.append("tag %r has %r inside brackets" % (inner, mark))
    if "[" in inner or "]" in inner:
        bad.append("tag %r has a second bracket inside it" % inner)
    if len(inner) > rules["max_chars"]:
        bad.append("tag %r is %d characters, over %d" % (inner, len(inner), rules["max_chars"]))
    if not inner:
        bad.append("the tag is empty")
    elif not _allowed_tag(inner):
        bad.append("tag %r is not one of the plain section names (sung: %s; spoken: %s)"
                   % (inner, ", ".join(rules["sung"]), ", ".join(rules["spoken"])))
    return bad


def check_tags(text):
    """R-SONG-3: every bracketed tag in a lyric sheet ([] = all pass)."""
    text = str(text or "")
    bad = []
    if text.count("[") != text.count("]"):
        bad.append("the lyric sheet has an unclosed bracket")
    for m in re.finditer(r"\[([^\]]*)\]", text):
        bad.extend(check_tag(m.group(1)))
    return bad


def strip_mark(text):
    """The lyric sheet without the writer's ONE LONG SCENE answer line: what Suno is sent."""
    return "\n".join(line for line in str(text or "").splitlines()
                     if not line.strip().upper().startswith(MARK))


def one_long_scene(parts, text):
    """R-VID-4, R-SONG-6: the part the writer named as one long scene, or None. One answer line
    whose name is exactly one of the sheet's parts; none, several lines or any other answer mean
    no mark, never an error."""
    answers = [line.strip()[len(MARK):].strip() for line in str(text or "").splitlines()
               if line.strip().upper().startswith(MARK)]
    if len(answers) != 1:
        return None
    said = answers[0].strip("[]().,\"' ").lower()
    names = [str(p.get("name") or p.get("tag") or "").strip() for p in parts or ()]
    hits = [name for name in names if said and said in {
        name.lower(), _tag_base(name).lower(), ("spoken " + _tag_base(name)).lower()}]
    return hits[0] if len(hits) == 1 else None


def parse_sheet(text):
    """The parts of a lyric sheet in order: name, tag, delivery, lines. [End] closes the song.
    The writer's ONE LONG SCENE answer line is not a lyric line and is skipped."""
    parts, cur = [], None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.upper().startswith(MARK):
            continue
        if line.startswith("[") and line.endswith("]"):
            inner = line[1:-1].strip()
            problems = check_tag(inner)
            if problems:
                raise SongError("; ".join(problems))
            if inner == "End":
                cur = None
                continue
            spoken = inner.startswith("Spoken ")
            cur = {"name": _tag_base(inner), "tag": inner,
                   "delivery": "spoken" if spoken else "sung", "lines": []}
            parts.append(cur)
        elif cur is None:
            raise SongError("a lyric line sits outside any tag: %r" % line[:80])
        else:
            cur["lines"].append(line)
    return parts


def render_lyrics(parts):
    """The lyric text Suno reads: each part's tag and lines, with [End] at the close."""
    blocks = []
    for part in parts or ():
        name = str(part.get("name") or part.get("tag") or "").strip()
        delivery = str(part.get("delivery") or "sung").lower()
        base = _tag_base(name)
        tag = ("Spoken " + base) if delivery == "spoken" else base
        lines = _part_lines(part)
        blocks.append("[%s]\n%s" % (tag, "\n".join(lines)) if lines else "[%s]" % tag)
    return "\n\n".join(blocks + ["[End]"])


# ── R-SONG-4: lines read the way they will be delivered ─────────────────────

def check_lines(parts):
    """R-SONG-4: every way the lines break the rule ([] = they read as delivered)."""
    rules = sheet()["lines"]
    low, high = rules["sung_syllables"]["min"], rules["sung_syllables"]["max"]
    most = rules["spoken_words_max"]
    bad, chorus = [], None
    for i, part in enumerate(parts or (), 1):
        if not isinstance(part, dict):
            bad.append("part %d is not an object" % i)
            continue
        name = str(part.get("name") or part.get("tag") or "")
        named_delivery = part.get("delivery")
        raw_lines = list(part.get("lines") or ())
        for j, item in enumerate(raw_lines, 1):
            is_dict = isinstance(item, dict)
            text = str(item.get("text", "")) if is_dict else str(item)
            delivery = ((str(item.get("delivery") or "").strip().lower() if is_dict else "")
                        or named_delivery)
            for word in re.findall(r"[A-Za-z][A-Za-z'\-]*", text):
                if _inner_hyphens(word) >= rules["min_inner_hyphens_refused"]:
                    bad.append("%s line %d: %r is a stretched spelling (two or more inner "
                               "hyphens): %r" % (name, j, word, text))
            if delivery == "spoken" and _words(text) > most:
                bad.append("%s line %d: spoken line is %d words, over %d: %r"
                           % (name, j, _words(text), most, text))
            if delivery == "sung":
                n = _syllables(text)
                if not low <= n <= high:
                    bad.append("%s line %d: sung line is %d syllables, outside %d to %d: %r"
                               % (name, j, n, low, high, text))
        if re.match(r"^(Spoken )?Chorus\b", name, re.I):
            lines = _part_lines(part)
            if not lines:
                bad.append("%s has no lines: the chorus is written out in full each time" % name)
            for line in lines:
                if re.search(r"repeat|chorus again|\(\s*x\s*\d|\bx\s*\d+\s*\)", line, re.I):
                    bad.append("%s: chorus placeholder %r; write the chorus out in full each "
                               "time" % (name, line))
            if chorus is None:
                chorus = lines
            elif lines != chorus:
                bad.append("the chorus is written out in full each time: two choruses differ")
    return bad


# ── R-SONG-5: word budget and chorus count ──────────────────────────────────

def chorus_count(seconds):
    """R-SONG-5: 2 for 60 to 90 seconds, 3 for 2 to 3 minutes, 4 above."""
    s = float(seconds)
    tiers = sheet()["budget"]["chorus_count"]
    for tier in tiers:
        if tier["max_seconds"] is None or s <= float(tier["max_seconds"]):
            return int(tier["count"])
    return int(tiers[-1]["count"])


def word_budget(seconds, spoken_seconds=0.0):
    """R-SONG-5: about 2 words a second sung and about 2.5 words a second spoken."""
    rates = sheet()["budget"]["words_per_second"]
    total = float(seconds)
    spoken = max(0.0, min(float(spoken_seconds or 0.0), total))
    return round(float(rates["sung"]) * (total - spoken) + float(rates["spoken"]) * spoken, 3)


def lyrics_brief(seconds=None, change=""):
    """The lyric writer's brief (D2): the sheet rules from suno-v6.json plus the chorus count and
    word budget this length calls for. `change` is a copied sheet's note, with the client's words."""
    block = sheet()
    tags, lines = block["tags"], block["lines"]
    rows = ["Write one song lyric sheet, with nothing before or after it.",
            "Tags: sung parts use %s; spoken parts use %s. Nothing else inside brackets."
            % (", ".join(tags["sung"]), ", ".join(tags["spoken"])),
            "Sung lines are %d to %d syllables, rhyme welcome but not forced, with no stretched "
            "spellings." % (lines["sung_syllables"]["min"], lines["sung_syllables"]["max"]),
            "Spoken lines are plain sentences the way a person talks, %d words or fewer each, "
            "no rhyme needed." % lines["spoken_words_max"],
            "The chorus is written out in full each time, and the chorus is always sung.",
            "A part is all spoken or all sung, never mixed inside one part.",
            "One long scene: when one part of the story is one long scene that runs across a cut "
            "between two pieces, end the sheet with one line, ONE LONG SCENE: <part name>, naming "
            "a part name that appears once, or ONE LONG SCENE: none."]
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0:
        rows.append("This song is %g seconds long: write %d choruses in full, about %g sung "
                    "words or %g spoken words in all."
                    % (seconds, chorus_count(seconds), word_budget(seconds),
                       word_budget(seconds, seconds)))
    if change:
        rows.append(str(change))
    return "\n".join(rows)


def check_chorus_count(parts, seconds):
    """R-SONG-5: the sheet carries the chorus count this length calls for."""
    want = chorus_count(seconds)
    have = sum(1 for p in parts or ()
               if re.match(r"^(Spoken )?Chorus\b", str(p.get("name") or p.get("tag") or ""), re.I))
    if have == want:
        return []
    return ["a %g second song needs %d choruses, the sheet has %d" % (float(seconds), want, have)]


# ── R-SONG-6: the delivery map and the three places that must agree ─────────

def check_map(doc):
    """R-SONG-6: every way a delivery map breaks the rule ([] = it passes)."""
    rules = sheet()["delivery_map"]
    bad = []
    parts = _parts_of(doc)
    if not parts:
        return ["the delivery map has no parts"]
    for i, part in enumerate(parts, 1):
        if not isinstance(part, dict):
            bad.append("part %d is not an object" % i)
            continue
        name = str(part.get("name") or "").strip()
        if not name:
            bad.append("part %d has no name" % i)
        deliveries = _part_deliveries(part)
        if not deliveries:
            bad.append("part %d (%s) names no delivery" % (i, name))
        elif len(deliveries) > 1:
            bad.append("part %d (%s) mixes %s: a part is all spoken or all sung, never mixed"
                       % (i, name, " and ".join(sorted(deliveries))))
        elif next(iter(deliveries)) not in rules["deliveries"]:
            bad.append("part %d (%s) delivery %r is not spoken or sung"
                       % (i, name, next(iter(deliveries))))
        if name.startswith("Spoken ") and deliveries and deliveries != {"spoken"}:
            bad.append("part %d (%s) has a Spoken name but is %s"
                       % (i, name, " and ".join(sorted(deliveries))))
        if not any(t.strip() for t in _part_lines(part)):
            bad.append("part %d (%s) has no lines" % (i, name))
        ps = part.get("planned_seconds")
        if ps is not None and (not isinstance(ps, (int, float)) or isinstance(ps, bool) or ps < 0):
            bad.append("part %d (%s) planned_seconds is not a number of seconds: %r"
                       % (i, name, ps))
        if part.get("long_scene") is not None and part["long_scene"] is not True:
            bad.append("part %d (%s) long_scene is not true" % (i, name))
        base = _tag_base(name)
        if re.match(r"^Chorus\b", base, re.I) and deliveries != {"sung"}:
            bad.append("part %d (%s): the chorus is always sung" % (i, name))
        bad.extend("part %d: %s" % (i, p) for p in check_tag(name))
    marked = [str(p.get("name") or "").strip() for p in parts
              if isinstance(p, dict) and p.get("long_scene") is True]
    if len(marked) > 1:
        bad.append("only one part is one long scene (R-VID-4): %s" % ", ".join(marked))
    return _dedupe(bad)


def make_map(parts_or_text, seconds=None, long_scene=None):
    """R-SONG-6, R-VID-4: the delivery map for a sheet or its parts. Raises SongError if it
    breaks a rule. The part named by `long_scene` (for text: by the writer's ONE LONG SCENE
    answer) is marked one long scene."""
    if isinstance(parts_or_text, str):
        raw, parts = parts_or_text, parse_sheet(parts_or_text)
        if long_scene is None:
            long_scene = one_long_scene(parts, raw)
    else:
        parts = list(parts_or_text)
    rates = sheet()["budget"]["words_per_second"]
    rows = []
    for part in parts:
        name = str(part.get("name") or part.get("tag") or "").strip()
        delivery = str(part.get("delivery") or "").strip().lower()
        lines = _part_lines(part)
        rate = float(rates.get(delivery) or rates["sung"])
        row = {"name": _tag_base(name), "delivery": delivery, "lines": lines,
               "planned_seconds": round(sum(_words(t) for t in lines) / rate, 2)}
        if long_scene is not None and long_scene == row["name"]:
            row["long_scene"] = True
        rows.append(row)
    if long_scene is not None and not any(r.get("long_scene") for r in rows):
        raise SongError("long_scene %r is not one part of the map" % (long_scene,))
    doc = {"parts": rows}
    if seconds is not None:
        doc["length_s"] = seconds
    problems = check_map(doc)
    if problems:
        raise SongError("; ".join(problems))
    return doc


def check_map_matches(lyrics_text, doc):
    """R-SONG-6: every part in the request has exactly one delivery in the map, and the tags
    say how their part is delivered."""
    bad = []
    try:
        requested = parse_sheet(lyrics_text)
    except SongError as why:
        return [str(why)]
    mapped = _parts_of(doc)
    if len(requested) != len(mapped):
        bad.append("every part in the request needs exactly one delivery in the map: the "
                   "request has %d parts and the map has %d" % (len(requested), len(mapped)))
    for i, (req, mp) in enumerate(zip(requested, mapped), 1):
        if not isinstance(mp, dict):
            bad.append("part %d in the map is not an object" % i)
            continue
        delivered = _part_deliveries(mp)
        name = str(mp.get("name") or "").strip()
        if len(delivered) != 1:
            bad.append("part %d (%s) has %d deliveries in the map, want exactly one"
                       % (i, name or req["name"], len(delivered)))
            continue
        delivery = next(iter(delivered))
        if _tag_base(name) != req["name"]:
            bad.append("part %d: the request tag is %r and the map part is %r"
                       % (i, req["tag"], name))
        if delivery != req["delivery"]:
            bad.append("part %d (%s): the map says %s, the request tag says %s"
                       % (i, req["name"], delivery, req["delivery"]))
        elif req["delivery"] == "spoken" and not req["tag"].startswith("Spoken "):
            bad.append("part %d (%s): every spoken part has a Spoken tag" % (i, req["name"]))
        elif req["delivery"] == "sung" and req["tag"].startswith("Spoken "):
            bad.append("part %d (%s): every sung part has a plain tag" % (i, req["name"]))
    return _dedupe(bad)


def check_agreement(lyrics_text, style, doc):
    """R-SONG-6: the tag on each part, the way the lines are written and the style box's one
    spoken sound phrase all agree."""
    problems = check_tags(lyrics_text)
    try:
        parts = parse_sheet(lyrics_text)
    except SongError as why:
        problems.append(str(why))
        parts = []
    problems += check_map(doc)
    problems += check_map_matches(lyrics_text, doc)
    problems += check_lines(parts)
    delivered = {d for p in _parts_of(doc) if isinstance(p, dict) for d in _part_deliveries(p)}
    delivered |= {p["delivery"] for p in parts}
    says_spoken = bool(re.search(r"\bspoken\b", str(style or ""), re.I))
    if "spoken" in delivered and not says_spoken:
        problems.append("the song has spoken parts, so the style box needs one short spoken "
                        "sound phrase")
    if delivered and "spoken" not in delivered and says_spoken:
        problems.append("the style box names spoken delivery but the song has no spoken part")
    return _dedupe(problems)


def _write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger._replace(path, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def sheet_map_path(sheet_id, folder=None):
    """R-SONG-6 (D1), U28: the map file named after its sheet, one per version: lyrics-02 ->
    sound/delivery-02.json, a remade sheet lyrics-01-v2 -> sound/delivery-01-v2.json. With
    `folder`, only when that file is there; with no sheet id, the map of the sheet in use."""
    found = re.fullmatch(r"lyrics-(\d+)(-v\d+)?", str(sheet_id or "").strip())
    if not found:
        return None if folder is not None else MAP_FILE
    name = "sound/delivery-%s%s.json" % (found.group(1), found.group(2) or "")
    return name if folder is None or (Path(folder) / name).is_file() else None


def save_map(folder, doc, name=None):
    """R-SONG-6: a delivery map goes under the run folder (sound/delivery.json by default, or the
    per-sheet file `name`)."""
    path = Path(folder) / (name or MAP_FILE)
    _write_json(path, doc)
    return path


def load_map(folder, name=None):
    """The delivery map at `name` under the run folder; sound/delivery.json when `name` is None,
    exactly as its readers have always read it."""
    return json.loads((Path(folder) / (name or MAP_FILE)).read_text(encoding="utf-8"))


# ── R-SONG-7: three takes at once, not three copies ─────────────────────────

def _audio_models():
    try:
        from prompt_limits import find_catalogs  # noqa: PLC0415
        found = find_catalogs()[0]
    except Exception:                       # noqa: BLE001 - the sibling lookup below still answers
        found = None
    if found is not None and Path(found).is_file():
        return Path(found)
    sibling = SKILL_ROOT.parent / "68-kie-audio" / "models.json"
    if sibling.is_file():
        return sibling
    raise SongError("the Suno model list (68-kie-audio/models.json) is missing")


def takes_per_request(models_path=None):
    """R-SONG-7: takes one request brings back, read from the model list, never from code."""
    where = Path(models_path) if models_path else _audio_models()
    try:
        doc = json.loads(where.read_text(encoding="utf-8"))
    except (OSError, ValueError) as why:
        raise SongError("the Suno model list cannot be read: %s (%s)" % (where, why)) from why
    entry = next((e for e in doc.get("entries") or ()
                  if e.get("canonical_model_id") == SUNO_ENTRY), None)
    takes = (entry or {}).get("takes_per_request")
    if not isinstance(takes, int) or isinstance(takes, bool) or takes < 1:
        raise SongError("suno-generate takes_per_request is missing in %s" % where)
    return takes


def requests_needed(takes=None, wanted=None):
    """R-SONG-7: enough requests for three takes: ceil(takes_wanted / takes_per_request)."""
    takes = takes_per_request() if takes is None else int(takes)
    if takes < 1:
        raise SongError("takes_per_request must be at least 1")
    wanted = int(sheet().get("takes_wanted", 3)) if wanted is None else int(wanted)
    return int(math.ceil(float(wanted) / takes))


def build_request(lyrics, style, title, seconds, negative_tags="", vocal_gender=None):
    """R-SONG-7: the createTask envelope for one song request on V6_1 with variety 1."""
    rules = sheet()["request"]
    inp = {"custom_mode": rules["custom_mode"], "instrumental": rules["instrumental"],
           "model": rules["model"], "variety": rules["variety"],
           "style_weight": rules["style_weight"], "max_mode": rules["max_mode"],
           "title": title, "lyrics": lyrics, "style": style,
           "negative_tags": "" if negative_tags is None else str(negative_tags),
           "duration": seconds}
    if vocal_gender:
        inp["vocal_gender"] = vocal_gender
    return {"model": sheet()["route_model"], "input": inp}


def check_request(request, seconds=None):
    """R-SONG-7: every way a song request breaks the rule ([] = send it)."""
    rules = sheet()["request"]
    bad = []
    if not isinstance(request, dict):
        return ["the song request is not an object"]
    if request.get("model") != sheet()["route_model"]:
        bad.append("the route model is %r, want %r"
                   % (request.get("model"), sheet()["route_model"]))
    inp = request.get("input")
    if not isinstance(inp, dict):
        return bad + ["the song request has no input object"]
    if inp.get("model") != rules["model"]:
        bad.append("input.model is %r, want %r" % (inp.get("model"), rules["model"]))
    if inp.get("variety") != rules["variety"]:
        bad.append("variety is %r, want %r" % (inp.get("variety"), rules["variety"]))
    if inp.get("style_weight") != rules["style_weight"]:
        bad.append("style_weight is %r, want %r" % (inp.get("style_weight"),
                                                    rules["style_weight"]))
    if inp.get("max_mode") is not rules["max_mode"]:
        bad.append("max_mode is %r, want %r" % (inp.get("max_mode"), rules["max_mode"]))
    if inp.get("custom_mode") is not rules["custom_mode"]:
        bad.append("custom_mode is %r, want %r" % (inp.get("custom_mode"), rules["custom_mode"]))
    if inp.get("instrumental") is not rules["instrumental"]:
        bad.append("instrumental is %r, want %r" % (inp.get("instrumental"),
                                                    rules["instrumental"]))
    for key in rules.get("never_set") or ():
        if key in inp:
            bad.append("%s is not sent on the new song request" % key)
    dur = inp.get("duration")
    if not isinstance(dur, (int, float)) or isinstance(dur, bool) or dur <= 0:
        bad.append("duration must be the video length in seconds, got %r" % (dur,))
    elif seconds is not None and dur != seconds:
        bad.append("duration is %r, want the video length %r" % (dur, seconds))
    for field in ("title", "lyrics", "style"):
        if not isinstance(inp.get(field), str) or not inp[field].strip():
            bad.append("%s is missing or empty" % field)
    if not isinstance(inp.get("negative_tags"), str):
        bad.append("negative_tags must be a string (what to keep out goes there)")
    if isinstance(inp.get("style"), str):
        bad.extend("style: %s" % p for p in check_style(inp["style"]))
    return _dedupe(bad)


def build_song(lyrics, style, title, seconds, negative_tags="", vocal_gender=None):
    """The whole sheet in one call: negatives moved, spoken phrase added, map built and checked,
    the request built and checked. Raises SongError listing every problem."""
    raw = str(lyrics or "")
    lyrics = strip_mark(raw)                       # the answer line never goes to Suno
    style, negative_tags = move_negatives(style, negative_tags)
    problems = check_tags(lyrics)
    if problems:
        raise SongError("; ".join(_dedupe(problems)))
    parts = parse_sheet(lyrics)
    style = _with_spoken_phrase(style, parts)
    problems = check_style(style)
    doc = None
    if not problems:
        try:
            doc = make_map(parts, long_scene=one_long_scene(parts, raw))
        except SongError as why:
            problems.append(str(why))
    if doc is not None:
        problems += check_agreement(lyrics, style, doc)
    problems = _dedupe(problems)
    if problems:
        raise SongError("; ".join(problems))
    request = build_request(lyrics, style, title, seconds, negative_tags, vocal_gender)
    req_problems = check_request(request, seconds)
    if req_problems:
        raise SongError("; ".join(req_problems))
    return {"style": style, "negative_tags": negative_tags, "lyrics": lyrics,
            "delivery_map": doc, "request": request, "parts": parts}


def select_takes(landed, wanted=None):
    """R-SONG-7: the first `wanted` takes that land, in landing order."""
    wanted = int(sheet().get("takes_wanted", 3)) if wanted is None else int(wanted)
    out = []
    ordered = sorted(landed, key=lambda r: (r.get("at", 0.0), str(r.get("item", "")),
                                            int(r.get("index", 1))))
    for row in ordered:
        if len(out) >= wanted:
            break
        out.append({"n": len(out) + 1, "item": row.get("item"),
                    "take_in_item": int(row.get("index", 1)), "file": row.get("file")})
    return out


# ── the engine's turn ───────────────────────────────────────────────────────

def _song_items(run):
    return [i for i in run.items.values()
            if i["kind"] == "sound" and str(i["id"]).startswith("song-")]


class Song:
    """The engine's song part: requests, the delivery map, and the first three takes."""

    def __init__(self):
        self.refused = {}                  # run folder -> the refusal already written down

    def work(self, run):
        """One turn: brief the waiting lyric sheets, build requests, save the maps, keep the
        first three takes that land. True while a song request is on its way."""
        self._briefs(run)
        acted = self._requests(run)
        acted = self._takes(run) or acted
        return acted or any(
            item["kind"] == "sound" and str(item["id"]).startswith("song-")
            and item["status"] in ("sending", "sent") for item in run.items.values())

    def _briefs(self, run):
        """D2: put the writer's brief on every waiting lyrics-NN item that has none, the way
        pictures.work briefs its prompts, so the sheet rules reach the lyric writer."""
        order = getattr(run, "order", None) or {}
        seconds = (order.get("song") or {}).get("length_s", order.get("length_s"))
        for item in list(run.items.values()):
            if (item["kind"] == "text"
                    and re.match(r"^lyrics-\d+(?:-v\d+)?$", str(item["id"]))
                    and item["status"] == "todo" and not item.get("brief")):
                note = str(item.get("note") or "")
                run.note(item["id"], brief=lyrics_brief(
                    seconds, note if "Your change: " in note else ""))

    def _save_sheet_maps(self, run):
        """D1, U28: one delivery map per landed sheet (base and remade versions alike), named
        after its sheet, beside the delivery.json of the sheet in use. A sheet that breaks a
        rule gets no map; the run goes on with the sheets that hold."""
        saved = {}
        for item in self._lyrics_items(run):
            text = self._lyrics_from_item(run, item)
            if not text:
                continue
            try:
                built = self._build(run, text)
                doc = built["delivery_map"] if built else make_map(text)
            except SongError as why:
                run.log("song", stage="sheet-map", sheet=str(item["id"]), why=str(why))
                continue
            name = sheet_map_path(item["id"])
            save_map(run.folder, doc, name)
            saved[str(item["id"])] = name
        return saved

    def _refuse(self, run, why, items=()):
        key, note = str(run.folder), str(why)
        if self.refused.get(key) != note:
            self.refused[key] = note
            run.log("song", stage="refused", why=note)
        for item in items:
            if item.get("error") != note:
                run.note(item["id"], error=note)

    def _requests(self, run):
        items = _song_items(run)
        if not items or not any(not i.get("request") for i in items):
            return False
        acted = False
        try:
            needed = requests_needed()
        except SongError as why:
            self._refuse(run, why)
            return False
        if len(items) < needed:
            template = sorted(items, key=lambda i: str(i["id"]))[0]
            have = {str(i["id"]) for i in items}
            new = [{"id": "song-%02d" % n, "kind": "sound", "counted": True,
                    "note": "Song request %d" % n,
                    "waits_for": list(template.get("waits_for") or ())}
                   for n in range(1, needed + 1) if ("song-%02d" % n) not in have]
            if new:
                run.add(new)
                acted = True
                items = _song_items(run)
        ready = [i for i in items if i["status"] == "ready" and not i.get("request")]
        if not ready:
            return acted
        try:
            built = self._build(run)
        except SongError as why:
            self._refuse(run, why, ready)
            return acted
        if built is None:
            return acted
        save_map(run.folder, built["delivery_map"])
        self._save_sheet_maps(run)
        sheet_item = self._lyrics_item(run)
        for item in ready:
            run.note(item["id"], request=built["request"], delivery_map=MAP_FILE,
                     sheet=sheet_item["id"] if sheet_item else None, error=None)
        self.refused.pop(str(run.folder), None)
        return True

    def _build(self, run, lyrics_text=None):
        order = getattr(run, "order", None) or {}
        spec = dict(order.get("song") or {})
        seconds = spec.get("length_s", order.get("length_s"))
        lyrics = lyrics_text or spec.get("lyrics") or order.get("lyrics")
        text_item = None if lyrics_text else self._lyrics_item(run)
        if text_item is not None and (text_item.get("remakes")
                                      or re.search(r"-v\d+$", str(text_item["id"]))):
            # A lyric sheet made again (a "Change it" the client answered): the songs are made
            # from its new words, not from the order as it stood. Until they are here, wait.
            lyrics = self._lyrics_from_item(run, text_item)
            if not lyrics:
                return None
        elif not lyrics:
            if text_item is None:
                return None
            lyrics = self._lyrics_from_item(run, text_item)
            if not lyrics:
                return None
        style = spec.get("style") or order.get("style")
        title = spec.get("title") or order.get("title")
        if (not style or not title or not isinstance(seconds, (int, float))
                or isinstance(seconds, bool) or seconds <= 0):
            return None
        vocal = spec.get("vocal_gender") or order.get("vocal_gender")
        negatives = spec.get("negative_tags", order.get("negative_tags", ""))
        return build_song(lyrics, style, title, seconds, negatives, vocal)

    @staticmethod
    def _lyrics_items(run):
        """Every lyrics-NN item (copies included), in id order."""
        return sorted((i for i in run.items.values()
                       if i["kind"] == "text"
                       and re.match(r"^lyrics-\d+(?:-v\d+)?$", str(i["id"]))),
                      key=lambda i: str(i["id"]))

    @staticmethod
    def _lyrics_item(run):
        texts = Song._lyrics_items(run)
        landed = [i for i in texts if i["status"] in ("landed", "checked", "done")]
        if not landed:
            return None
        # A sheet made again wins over the sheets as first written (the newest copy). With no
        # copy — the usual order, never answered with "Change it" — the first sheet stands,
        # exactly as before.
        remade = [i for i in landed if i.get("remakes") or re.search(r"-v\d+$", str(i["id"]))]
        if remade:
            def version(item):
                found = re.search(r"-v(\d+)$", str(item["id"]))
                return int(found.group(1)) if found else 0
            return max(remade, key=lambda i: (version(i), str(i["id"])))
        return landed[0]

    @staticmethod
    def _lyrics_from_item(run, item):
        if isinstance(item.get("lyrics"), str) and item["lyrics"].strip():
            return item["lyrics"]
        if isinstance(item.get("sections"), list) and item["sections"]:
            return render_lyrics(item["sections"])
        path = item.get("file")
        if path:
            where = Path(path)
            if not where.is_absolute():
                where = Path(run.folder) / where
            try:
                text = where.read_text(encoding="utf-8")
            except OSError:
                return None
            return text if text.strip() else None
        return None

    def _takes(self, run):
        items = _song_items(run)
        if not items:
            return False
        ids = {str(i["id"]) for i in items}
        landed_at = {}
        try:
            raw = run.path.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        for line in raw.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (row.get("event") == "move" and row.get("to") == "landed"
                    and row.get("item") in ids):
                landed_at.setdefault(row["item"], row.get("at", 0.0))
        rows = []
        for item in items:
            if item["status"] not in ("landed", "checked", "done"):
                continue
            files = item.get("files") or ([item["file"]] if item.get("file") else [])
            for index, file in enumerate(files, 1):
                rows.append({"at": landed_at.get(str(item["id"]), 0.0),
                             "item": str(item["id"]), "index": index, "file": str(file)})
        # One request made again as a copy (a "Change it"): its takes take the place of the
        # request it copies, so the client picks between the new takes. With no copies the
        # rows are exactly what they were.
        newest = {}
        for row in rows:
            base = re.sub(r"-v\d+$", "", row["item"])
            found = re.search(r"-v(\d+)$", row["item"])
            turn = int(found.group(1)) if found else 1
            if turn > newest.get(base, (0, ""))[0]:
                newest[base] = (turn, row["item"])
        rows = [r for r in rows
                if newest[re.sub(r"-v\d+$", "", r["item"])][1] == r["item"]]
        if not rows:
            return False
        wanted = int(sheet().get("takes_wanted", 3))
        doc = {"takes": select_takes(rows, wanted), "wanted": wanted}
        path = Path(run.folder) / TAKES_FILE
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
        if previous == doc:
            return False
        _write_json(path, doc)
        run.log("song", stage="takes", kept=len(doc["takes"]), landed=len(rows))
        return True


work = Song().work
