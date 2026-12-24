"""Sort an owner's instruction in words, by a written rule (F22-A4).

The rule, in one place:

* A **colour** is anything that names a colour: a hex value (#rrggbb or #rgb), an rgb() value, or a
  colour name beside a word that makes it a page colour (colour, background, button, text, ...).
  A colour the client's confirmed brand does not hold is refused by the caller. A colour it holds is
  still not a change of words: the instruction needs a rebuild of the page.
* **Words only**: changing the words already on the page (shorten, lengthen, reword, replace,
  change ... to, tighten) of text (words, text, copy, headline, paragraph, sentence, line, label,
  title, eyebrow, support, cta) with no structural change. The agent drafts the new words under
  Skill 71's copy rules and they come back as a list of {old_text, new_text} for F39's text-change
  command; never a tag.
* **Anything else** (layout, section, picture, image, photo, font, size, spacing, margin, padding,
  border, add, remove, delete, move, swap) needs a rebuild of the page; the Result says so plainly
  and offers it.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

NEEDS_REBUILD_SAY = "This needs a rebuild of the page. I can rebuild it for you if you want."

NAMED_COLOURS = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000", "blue": "#0000ff",
    "yellow": "#ffff00", "orange": "#ffa500", "purple": "#800080", "pink": "#ffc0cb", "grey": "#808080",
    "gray": "#808080", "maroon": "#800000", "navy": "#000080", "teal": "#008080", "olive": "#808000",
    "lime": "#00ff00", "aqua": "#00ffff", "cyan": "#00ffff", "fuchsia": "#ff00ff", "magenta": "#ff00ff",
    "silver": "#c0c0c0", "gold": "#ffd700", "cream": "#fffdd0", "beige": "#f5f5dc", "brown": "#a52a2a",
    "ivory": "#fffff0", "coral": "#ff7f50", "crimson": "#dc143c", "indigo": "#4b0082", "violet": "#ee82ee",
    "turquoise": "#40e0d0", "burgundy": "#800020", "charcoal": "#36454f", "slate": "#708090",
    "tan": "#d2b48c", "khaki": "#f0e68c",
}
HEX_RE = re.compile(r"(?<![\w#])#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})(?:\s*[,/]\s*[\d.]+)?\s*\)", re.I)
COLOUR_CONTEXT = re.compile(
    r"\b(?:colo(?:u)?rs?|background|bg|tint|shade|paint|hex|button|heading|text|border|fill|ground)\b", re.I)
NAMED_RE = re.compile(r"\b(" + "|".join(sorted(NAMED_COLOURS)) + r")\b", re.I)

STRUCTURAL = re.compile(
    r"\b(?:layouts?|pictures?|images?|photos?|fonts?|sizes?|spacing|margins?|padding|borders?|backgrounds?|"
    r"redesign|rebuild|template|grids?|columns?|align(?:ment)?|reorder|move|swap|add|remove|delete|"
    r"insert|bigger|smaller|wider|narrower|larger|taller|extra\s+section|new\s+section|more\s+sections|"
    r"fewer\s+sections|drop|hide|show)\b", re.I)
WORD_VERB = re.compile(
    r"\b(?:shorten(?:ed)?|shorter|short|lengthen(?:ed)?|longer|reword|rewrite|rephrase|tighten|trim|"
    r"edit|change|changed|replace|update|say|says|read|reads|sound|sounds|wording)\b", re.I)
WORDS_NOUN = re.compile(
    r"\b(?:words?|wording|text|copy|headlines?|subheadlines?|paragraphs?|sentences?|lines?|labels?|"
    r"titles?|eyebrows?|support|cta\s+(?:text|words)|button\s+(?:text|words|label))\b", re.I)

_TAG = re.compile(r"<[^>]*>")


def norm_hex(value):
    """A #rrggbb value in lower case, or None when the text is not a colour."""
    text = str(value or "").strip()
    if text.lower() in NAMED_COLOURS:
        return NAMED_COLOURS[text.lower()]
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", text)
    if match:
        return "#" + match.group(1).lower()
    match = re.fullmatch(r"#?([0-9a-fA-F]{3})", text)
    if match:
        return "#" + "".join(ch * 2 for ch in match.group(1).lower())
    match = re.fullmatch(r"rgba?\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*(?:[,/]\s*[\d.]+)?\)", text, re.I)
    if match and all(int(part) <= 255 for part in match.groups()):
        return "#" + "".join(f"{int(part):02x}" for part in match.groups())
    return None


def colours_in(instruction):
    """Every colour the instruction names, in a #rrggbb form, in the order they appear."""
    found = []
    for match in HEX_RE.finditer(instruction):
        value = norm_hex(match.group(1))
        if value and value not in found:
            found.append(value)
    for match in RGB_RE.finditer(instruction):
        value = norm_hex(match.group(0))
        if value and value not in found:
            found.append(value)
    if COLOUR_CONTEXT.search(instruction):
        for match in NAMED_RE.finditer(instruction):
            value = NAMED_COLOURS[match.group(1).lower()]
            if value not in found:
                found.append(value)
    return found


def classify(instruction):
    """The written rule above. Returns {"kind": "colour"|"words"|"rebuild", "colours": [...]}."""
    text = str(instruction or "")
    colours = colours_in(text)
    if colours:
        return {"kind": "colour", "colours": colours}
    if STRUCTURAL.search(text):
        return {"kind": "rebuild", "colours": []}
    if WORD_VERB.search(text) or WORDS_NOUN.search(text):
        return {"kind": "words", "colours": []}
    return {"kind": "rebuild", "colours": []}


def brand_colours(store, client_id, run_id):
    """The client's confirmed brand colours: the confirmed facts of the stored offer record."""
    records_found = store.find(client_id, "offer", run_id=run_id) or []
    if not records_found:
        return set()
    facts = (records_found[-1].get("body") or {}).get("facts") or []
    colours = set()
    for fact in facts:
        if isinstance(fact, dict) and fact.get("state") == "confirmed":
            value = norm_hex(fact.get("value"))
            if value:
                colours.add(value)
    return colours


class _Text(HTMLParser):
    """The visible text of a page: data outside tags, and outside script and style blocks."""

    SILENT = ("script", "style", "template", "noscript")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.silent = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SILENT:
            self.silent += 1

    def handle_endtag(self, tag):
        if tag in self.SILENT and self.silent:
            self.silent -= 1

    def handle_data(self, data):
        if not self.silent:
            self.parts.append(data)


def visible_text(html):
    """One plain string of the words a visitor sees."""
    reader = _Text()
    reader.feed(html)
    reader.close()
    return " ".join("".join(reader.parts).split())


def _tag_problem(text, field):
    if "<" in text or ">" in text:
        return f"{field} carries a tag character (< or >): a text change never touches a tag"
    return None


def validate_changes(draft, html):
    """(changes, problems) for the draft the Skill 71 worker wrote: old words, new words, never a tag."""
    if not isinstance(draft, dict) or not isinstance(draft.get("changes"), list) or not draft["changes"]:
        return [], ["the draft holds no list of changes"]
    page_text = visible_text(html)
    changes, problems = [], []
    for number, item in enumerate(draft["changes"], 1):
        if not isinstance(item, dict) or set(item) != {"old_text", "new_text"}:
            problems.append(f"change {number}: it must hold exactly old_text and new_text")
            continue
        old, new = item["old_text"], item["new_text"]
        if not isinstance(old, str) or not isinstance(new, str) or not old.strip() or not new.strip():
            problems.append(f"change {number}: old_text and new_text must be non-empty strings")
            continue
        for field, text in (("old_text", old), ("new_text", new)):
            bad = _tag_problem(text, field)
            if bad:
                problems.append(f"change {number}: {bad}")
        if " ".join(old.split()) not in page_text:
            problems.append(f"change {number}: the old words {old!r} are not visible text on the stored page")
        if old == new:
            problems.append(f"change {number}: the change from {old!r} to itself changes nothing")
        if not problems:
            changes.append({"old_text": old, "new_text": new})
    if problems:
        return [], problems
    return changes, []


def draft_file(page_key, version, revision):
    """Where the Skill 71 worker writes its drafted text changes, inside the run's folder."""
    return f"page/{page_key}/change-draft-{version}-{revision}.json"


def draft_instructions(page_key, version, revision, rel, instruction):
    """The Skill 71 worker brief: draft the new words under Skill 71's copy rules, never a tag."""
    return (
        "Draft new words for the stored page, under Skill 71's own copy rules. "
        f"page_key={page_key} version={version} revision={revision}. "
        f"The owner's instruction: {instruction}. "
        "Return only the visible words to replace, never a tag, an attribute, a link or a style: "
        'write the JSON object {"changes": [{"old_text": "...", "new_text": "..."}]} '
        f"to draft_file={rel} inside the run folder.")
