"""story.py - the one story bible of a run, written first, and the name check on every prompt.

R-STORY-1  One "bible" per run, written first: the story in beats, each character (name, age,
           face, hair, build, voice, 2 outfits at most), each place, each key prop, the product,
           the look. Every later writer gets the same bible. Every picture prompt and clip
           prompt names only characters and places that are in the bible.

The bible is the text item "bible" the planner writes (planner.py). This part runs every beat
before writers.py (ledger.py calls work(run) of every engine file that has one):

  1. The bible writer's brief is templates/bible.md, filled from the run's order. The bible is
     capped at BIBLE_CHARS characters, the same room writers.py gives an earlier item in the
     guidance of a later writer, so the whole page (not only its tail) reaches every later one.
  2. Every other text item waits for "bible". Once the bible is done, writers.py puts the same
     bible text into the guidance of every later writer and its checker.
  3. When the bible has landed it is checked for every part R-STORY-1 names (bible_problems),
     and every picture prompt and clip prompt (item ids starting "prompt-") is checked for names
     that are not in the bible (prompt_problems). The result is written on the item as
     "bible_problems" or "story_problems" and one ledger line event "story" when it is not
     empty. The name check flags; it does not stop the run.

Names are the headings under ## CHARACTERS, ## PLACES, ## KEY PROPS and ## PRODUCT. The template
asks for every character and place name in CAPITALS and no other word in capitals, so a prompt
writes the same names the same way. An ALL-CAPS word that is not one of those names, or a legend
slot "ImageN = the <word>" whose word is not one of the bible's places, props or product, is a
stranger.

    story.template()                        the raw template
    story.brief(order)                      the bible writer's brief, filled from the order
    story.parse(text)                       beats, characters, places, props, product, look
    story.bible_problems(text)              [] or what R-STORY-1 says is missing
    story.names(text)                       {"characters": [...], "places": [...], ...}
    story.strangers(bible_text, prompt_text)  names in the prompt that are not in the bible
    story.prompt_problems(bible_text, prompt_text)  [] or the strangers, as plain lines
    story.work(run)                         the engine's turn
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

BIBLE = "bible"
BIBLE_CHARS = 6000          # = writers.GUIDE_CHARS: the whole bible fits every later writer's guide
MAX_OUTFITS = 2
CHARACTER_FIELDS = ("age", "face", "hair", "build", "voice")
TEMPLATE = Path(__file__).resolve().parent / "templates" / "bible.md"

SECTIONS = {
    "STORY": "story", "STORY BEATS": "story", "BEATS": "story",
    "CHARACTERS": "characters", "CHARACTER": "characters", "PEOPLE": "characters",
    "CAST": "characters",
    "PLACES": "places", "PLACE": "places", "LOCATIONS": "places",
    "KEY PROPS": "props", "KEY PROP": "props", "PROPS": "props",
    "PRODUCT": "product", "THE PRODUCT": "product",
    "LOOK": "look", "THE LOOK": "look", "STYLE": "look",
}
#: ALL-CAPS words that are prompt labels, not names.
STRUCTURAL = re.compile(
    r"^(?:IMAGE|AUDIO|VIDEO|CLIP|SCENE|SHOT|CAMERA|DAY|NIGHT|INT|EXT|TV|OK)\d*$")
#: Legend words that stand in for a thing by its kind rather than by its bible name.
GENERIC_LEGEND = {"PRODUCT", "PROPS", "PROP", "STYLE", "FACE", "BODY", "FULL", "LOOK",
                  "PLACE", "PLACES", "BACKGROUND", "LIGHT"}
PLACEHOLDERS = {"TODO", "TBD", "NONE", "NULL", "N/A", "NA", "UNKNOWN", "PLACEHOLDER"}


# ── the template and the writer's brief ─────────────────────────────────────

def template():
    """The bible template, as written in engine/templates/bible.md."""
    return TEMPLATE.read_text(encoding="utf-8")


def brief(order):
    """The bible writer's brief: the template filled from the run's order."""
    order = order if isinstance(order, dict) else {}
    values = {
        "video": order.get("video") or "music",
        "length_s": order.get("length_s") or order.get("length") or "the order's length",
        "characters": _count(order.get("characters"), "as many as the story needs"),
        "places": _count(order.get("places"), "as many as the story needs"),
        "props": _count(order.get("props", order.get("key_props")), "at least one"),
        "products": _count(order.get("products"), "one"),
        "brief": _story_brief(order),
        "max_chars": BIBLE_CHARS,
    }
    return re.sub(r"\{([a-z_]+)\}",
                  lambda m: str(values.get(m.group(1), m.group(0))), template())


def _count(value, fallback):
    if isinstance(value, bool):
        return fallback
    if isinstance(value, (int, float)) and value > 0:
        return str(int(value))
    if isinstance(value, str) and value.strip():
        return value.strip()
    return fallback


def _story_brief(order):
    """What the client asked for, taken from the plain fields the order may carry."""
    parts = []
    for key in ("title", "topic", "offer", "product_name"):
        value = order.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool) \
                and str(value).strip():
            parts.append("%s: %s" % (key.replace("_", " "), str(value).strip()))
    for key in ("brief", "story", "idea", "premise", "summary"):
        value = order.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
            break
    answers = order.get("answers")
    if isinstance(answers, dict) and answers:
        parts.append("; ".join("%s: %s" % (k, answers[k]) for k in sorted(answers)))
    elif isinstance(answers, (list, tuple)) and answers:
        parts.append("; ".join(str(x) for x in answers))
    if parts:
        return " / ".join(parts)
    return "Follow the order and the interview answers; keep the story true to the numbers above."


# ── reading the bible ───────────────────────────────────────────────────────

def parse(text):
    """The bible's parts; missing parts come back empty and bible_problems names them."""
    out = {"story": [], "characters": [], "places": [], "props": [], "product": [], "look": ""}
    section, entry, look = None, None, []
    for raw in str(text or "").splitlines():
        line = raw.replace("**", "").rstrip()
        head = re.match(r"^##\s+(.+?)\s*$", line)
        if head:
            section = SECTIONS.get(_key(head.group(1)))
            entry = None
            continue
        if section is None:
            continue
        if section == "story":
            beat = re.match(r"^\s*\d+\s*[.)]\s+(.*\S)\s*$", line)
            if beat:
                out["story"].append(beat.group(1).strip())
        elif section == "look":
            if line.strip():
                look.append(line.strip())
        else:
            sub = re.match(r"^###\s+(.+?)\s*$", line)
            if sub:
                entry = {"name": _clean_name(sub.group(1)), "lines": []}
                out[section].append(entry)
            elif entry is not None and line.strip():
                entry["lines"].append(line.strip())
    out["look"] = " ".join(look).strip()
    for character in out["characters"]:
        fields, outfits = _character(character.pop("lines"))
        character.update(fields)
        character["outfits"] = outfits
    for kind in ("places", "props", "product"):
        for entry in out[kind]:
            entry["text"] = " ".join(entry.pop("lines")).strip()
    return out


def names(text):
    """The bible's names by kind: characters, places, props and product."""
    doc = parse(text)
    return {kind: [e["name"] for e in doc[kind] if e.get("name")]
            for kind in ("characters", "places", "props", "product")}


def bible_problems(text):
    """Every part R-STORY-1 says the bible must hold ([] = it holds all of them)."""
    doc = parse(text)
    bad = []
    if not doc["story"]:
        bad.append("STORY: no story beats")
    elif not any(_value_ok(beat) for beat in doc["story"]):
        bad.append("STORY: the beats are blank")
    if not doc["characters"]:
        bad.append("CHARACTERS: no characters")
    for character in doc["characters"]:
        name = character["name"] or "(no name)"
        if not _value_ok(character["name"]):
            bad.append("CHARACTERS: a character has no name")
        for field in CHARACTER_FIELDS:
            if not _value_ok(character.get(field)):
                bad.append("%s: no %s" % (name, field))
        count = len(character["outfits"])
        if count > MAX_OUTFITS:
            bad.append("%s: %d outfits (2 at most)" % (name, count))
        elif count == 0:
            bad.append("%s: no outfit" % name)
        if any(not _value_ok(outfit) for outfit in character["outfits"]):
            bad.append("%s: an outfit is blank" % name)
    if not doc["places"]:
        bad.append("PLACES: no places")
    for place in doc["places"]:
        if not _value_ok(place["name"]):
            bad.append("PLACES: a place has no name")
        elif not _value_ok(place["text"]):
            bad.append("%s: no description" % place["name"])
    if not doc["props"]:
        bad.append("KEY PROPS: no key props")
    for prop in doc["props"]:
        if not _value_ok(prop["name"]):
            bad.append("KEY PROPS: a key prop has no name")
    if not doc["product"]:
        bad.append("PRODUCT: no product")
    elif len(doc["product"]) > 1:
        bad.append("PRODUCT: %d products (write one product)" % len(doc["product"]))
    for product in doc["product"]:
        if not _value_ok(product["name"]):
            bad.append("PRODUCT: the product has no name")
        elif not _value_ok(product["text"]):
            bad.append("%s: the product has no description" % product["name"])
    if not _value_ok(doc["look"]):
        bad.append("LOOK: no look")
    return bad


def _key(title):
    return re.sub(r"[*_`:]+", "", str(title)).strip().upper()


def _clean_name(name):
    return re.sub(r"[*_`]+", "", str(name)).strip().strip(":").strip()


def _value_ok(value):
    """A field with real words in it: not blank, not "..." and not a placeholder."""
    said = str(value or "").strip()
    bare = said.strip(" .…-_*")
    if not bare or bare.upper() in PLACEHOLDERS:
        return False
    return len(re.sub(r"[^A-Za-z0-9]", "", said)) >= 2


def _character(lines):
    fields = {field: "" for field in CHARACTER_FIELDS}
    outfits, reading = [], False
    for raw in lines:
        line = raw.replace("**", "").strip()
        found = re.match(r"^(Age|Face|Hair|Build|Voice)\s*:\s*(.*)$", line, re.IGNORECASE)
        if found:
            fields[found.group(1).lower()] = found.group(2).strip()
            reading = False
            continue
        found = re.match(r"^(Outfits?|Outfit\s*\d+)\s*(?:\([^)]*\))?\s*:\s*(.*)$",
                         line, re.IGNORECASE)
        if found:
            head, rest = found.group(1), found.group(2).strip()
            reading = False
            if rest:
                if re.fullmatch(r"outfits?", head, re.IGNORECASE):
                    outfits.extend(x.strip() for x in re.split(r"[;|]", rest) if x.strip())
                else:
                    outfits.append(rest)
            else:
                reading = True
            continue
        if reading:
            bullet = re.match(r"^(?:[-*•]|\d+\s*[.)])\s+(.*\S)\s*$", line)
            if bullet:
                outfits.append(bullet.group(1).strip())
            elif re.match(r"^[A-Za-z][A-Za-z ]*\s*:", line):
                reading = False
    return fields, outfits


# ── the name check on a prompt ──────────────────────────────────────────────

def strangers(bible_text, prompt_text):
    """Names a prompt uses that are not in the bible ([] = every name is in it)."""
    known, places, roster = set(), set(), names(bible_text)
    for kind in ("characters", "places", "props", "product"):
        for name in roster[kind]:
            up = name.upper().replace("’", "'")
            known.add(up)
            for part in re.split(r"[^A-Z0-9]+", up):
                if len(part) >= 2:
                    known.add(part)
            if kind != "characters":
                for part in re.split(r"[^A-Z0-9]+", up):
                    if len(part) >= 2:
                        places.add(part)
    text = str(prompt_text or "")
    found, seen = [], set()

    def add(token):
        token = str(token).strip(" .,;:")
        if not token or not re.search(r"[A-Za-z]", token):
            return
        key = token.upper().replace("’", "'")
        if key not in seen:
            seen.add(key)
            found.append(token)

    for match in re.finditer(r"[A-Z][A-Z0-9’']*(?:-[A-Z0-9’']+)*", text):
        token = match.group(0)
        if len(token) < 2 or STRUCTURAL.match(token):
            continue
        if not _is_known(token, known):
            add(token)
    if known:
        for match in re.finditer(
                r"(?i)\bImage\s*\d+\s*=\s*([A-Za-z][A-Za-z’'\-]*)", text):
            word = match.group(1)
            up = word.upper().replace("’", "'")
            if up in ("THE", "A", "AN"):
                continue
            if up not in places and up not in GENERIC_LEGEND and not _is_known(word, known):
                add(word)
        for match in re.finditer(
                r"(?i)\bImage\s*\d+\s*=\s*the\s+([A-Za-z][A-Za-z’'\-]*)", text):
            word = match.group(1)
            up = word.upper().replace("’", "'")
            if up not in places and up not in GENERIC_LEGEND and not _is_known(word, known):
                add(word)
    return found


def prompt_problems(bible_text, prompt_text):
    """Every name in a picture prompt or clip prompt that is not in the bible ([] = clean)."""
    roster = names(bible_text)
    if not any(roster.values()):
        return ["the bible has no characters or places to check against"]
    return ["%s is not in the bible" % token for token in strangers(bible_text, prompt_text)]


def _is_known(token, known):
    up = token.upper().replace("’", "'")
    if up.endswith("'S"):
        up = up[:-2]
    if up in known:
        return True
    parts = [p for p in re.split(r"[^A-Z0-9]+", up) if p]
    return bool(parts) and all(p in known for p in parts)


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """The engine's turn (ledger.py): hand the bible its brief, make every later text item wait
    for it, then check the bible and every landed prompt for names outside it."""
    items = getattr(run, "items", None) or {}
    bible = items.get(BIBLE)
    if not bible or bible.get("kind") != "text":
        return False
    order = getattr(run, "order", None) or {}
    if not bible.get("story_brief"):
        run.note(BIBLE, brief=brief(order), max_chars=BIBLE_CHARS, story_brief=True)
    for item in list(items.values()):
        if item["kind"] != "text" or item["id"] == BIBLE:
            continue
        waits = list(item.get("waits_for") or [])
        if BIBLE not in waits:
            run.note(item["id"], waits_for=waits + [BIBLE])
    bible_text = _item_text(bible)
    if not bible_text:
        return False
    _flag(run, bible, bible_text, "bible_problems", bible_problems(bible_text))
    if any(names(bible_text).values()):
        for item in list(items.values()):
            name = item["id"]
            if not name.startswith("prompt-") or name == BIBLE:
                continue
            if item.get("status") not in ("landed", "checked", "done"):
                continue
            text = _item_text(item)
            if text is None:
                continue
            _flag(run, item, text, "story_problems", prompt_problems(bible_text, text))
    return False


def _item_text(item):
    path = item.get("file")
    if not path:
        return None
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def _flag(run, item, text, field, problems):
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    marker = field.replace("_problems", "_sha")
    if item.get(marker) == digest:
        return
    run.note(item["id"], **{field: problems, marker: digest})
    if problems:
        run.log("story", item=item["id"], field=field, problems=problems)
