"""picture_prompt.py: the picture-prompt builder (rows N-26 and N-121). Stdlib only.

Section 9.3 gives `scripts/core/keyframes/` "the picture-prompt builder", so a
keyframe prompt is assembled here from locked blocks, never hand-written:

* N-26 (3A.5): the words on props come from the text record; the builder writes
  one sentence per written object, with the exact words in quotes and the
  phrase "reads exactly", plus the Prop Facing sentence (3P).
* N-121 (3M.4): the place block carries the World Bible's own numbers -- the
  room's size, its set pieces, the crowd sentence for the shot's state, and the
  story clock's light. The blanket "no extra people" line is sent only when the
  shot's crowd state is empty.

The dispatcher's rule then holds: a prompt for a shot with a record entry must
carry every recorded string in quotes and "reads exactly"
(``text_on_screen.text_prompt_ok``). No provider call, no spend, no picture.
"""
from __future__ import annotations

import re

from keyframes import still_text as _ST
from storyboard import text_on_screen as _text

TEXT_PROMPT_MISSING = _text.TEXT_PROMPT_MISSING

PLACE_BLOCK_INCOMPLETE = "PLACE_BLOCK_INCOMPLETE"
CROWD_SENTENCE_MISSING = "CROWD_SENTENCE_MISSING"

#: The line that survives only for a shot whose crowd state is empty (3M.4.3).
EMPTY_ROOM_LINE = "The room is empty of other people."
#: The same line for a place the World Bible records as outdoors (``interior`` false):
#: a street is not a room.
EMPTY_OUTDOOR_LINE = "No other people are in view."

STILL_SET_PIECE_UNLISTED = "STILL_SET_PIECE_UNLISTED"
STILL_SET_PIECE_MISSING = "STILL_SET_PIECE_MISSING"

#: Crowd states the story calls a service, a class or a meeting are full by
#: count unless the beat says otherwise (3M.4.2).
FULL_STATES = frozenset({"full", "service", "class", "meeting", "congregation"})

class PromptError(ValueError):
    def __init__(self, code, message):
        super().__init__("%s: %s" % (code, message))
        self.code = code

def _text_of(value):
    return value if isinstance(value, str) else ""

def _places(world):
    if not isinstance(world, dict):
        return []
    rows = world.get("locations") or world.get("places")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

def _space(place):
    """What this place is called as a space: a room indoors, the place outdoors (the
    World Bible's own ``interior`` fact; a record without it is read as a room)."""
    return "place" if place.get("interior") is False else "room"


def _size_sentence(place):
    """The room's size in numbers (3M.4, "the room's size, in numbers")."""
    size = place.get("size") or place.get("size_text")
    if isinstance(size, str) and size.strip():
        return "The %s, in numbers: %s." % (_space(place), size.strip())
    if isinstance(size, dict):
        parts = ["%s %s" % (k.replace("_", " "), v) for k, v in size.items()
                 if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if parts:
            return "The %s, in numbers: %s." % (_space(place), ", ".join(parts))
    return ""

def crowd_sentence(place, state):
    """The crowd's own sentence for this state (3M.4 rule 3).

    Empty (or no state) sends the "room is empty" line and nothing else; any
    other state says who is there and how many from the place's own numbers.
    """
    state = _text_of(state).strip().lower()
    if not state or state == "empty":
        return EMPTY_OUTDOOR_LINE if place.get("interior") is False else EMPTY_ROOM_LINE
    states = place.get("crowd_states") or {}
    entry = states.get(state) if isinstance(states, dict) else None
    if isinstance(entry, dict):
        lo, hi = entry.get("min"), entry.get("max")
        count = entry.get("count")
        life = place.get("background_life") or {}
        who = _text_of(life.get("who")).strip()
        doing = _text_of(life.get("doing")).strip()
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            how_many = "about %d to %d people" % (lo, hi)
        elif isinstance(count, (int, float)) and not isinstance(count, bool):
            how_many = "about %d people" % count
        else:
            how_many = "the people its state gives"
        out = "The %s holds %s" % (_space(place), how_many)
        if who:
            out += ": %s" % who
        if doing:
            out += ", %s" % doing
        return out + "."
    if state in FULL_STATES:
        raise PromptError(
            CROWD_SENTENCE_MISSING,
            "crowd state %r is a service/class/meeting but the place names no "
            "count for it; a full room is recorded by count (3M.4)" % state)
    return ""

def _fact(value):
    """A record value as plain text: lists joined by '; ', dicts as 'key value'."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip().rstrip(".").strip()
    if isinstance(value, list):
        return "; ".join(t for t in (_fact(v) for v in value) if t)
    if isinstance(value, dict):
        return ", ".join("%s %s" % (k.replace("_", " "), _fact(v))
                         for k, v in value.items() if _fact(v))
    return ""

def _features(place):
    """The set pieces a place records: its set_pieces and its layout features."""
    out = [str(p).strip() for p in place.get("set_pieces") or [] if str(p).strip()]
    layout = place.get("layout")
    if isinstance(layout, dict):
        out += [str(p).strip() for p in layout.get("features") or [] if str(p).strip()]
    return out

def feature_match(place, name):
    """The recorded set piece ``name`` stands for, or None. A set piece named in a
    frame must be one the World Bible records for this place (clock reading aside)."""
    want = _ST.strip_clock_reading(name).lower().strip()
    if not want:
        return None
    feats = [(f, _ST.strip_clock_reading(f).lower().strip()) for f in _features(place)]
    for f, have in feats:             # the exact name first ("the dashboard on the counter"
        if want == have:              # is not "the counter")
            return f
    near = [(f, have) for f, have in feats if want in have or have in want]
    if near:                          # else the closest: the longest shared name
        return max(near, key=lambda fh: min(len(fh[1]), len(want)))[0]
    return None

_DETERMINERS = frozenset({"the", "a", "an", "her", "his", "their", "own"})


def _feature_key(feature):
    """The words a picture part uses when it shows this set piece: the head of the
    set piece's name ("the armchair where Tracy fell asleep" -> "armchair", "the
    water glass" -> "water glass", "her mother's pills laid out in a row" -> "pills")."""
    head = re.split(r"\s+(?:where|beside|reading|on|in|laid|gone|with|at|that|which)\s+",
                    _ST.strip_clock_reading(feature).lower(), maxsplit=1)[0]
    words = [w for w in re.findall(r"[a-z]+(?:'s)?", head) if w not in _DETERMINERS]
    if not words:
        return ""
    if any(w.endswith("'s") for w in words) or len(words) > 2:
        words = words[-1:]
    return " ".join(words)


#: Other words a part uses for a set piece: the dashboard is the glowing screen the
#: character looks at ("screen-left", "screen left" and "on-screen" are not it).
_ALIASES = {"dashboard": (r"(?<![-\w])screens?(?![-\w])(?!\s+(?:left|right)\b)",)}


def unlisted_set_pieces(place, in_view, text):
    """The recorded set pieces of ``place`` that ``text`` shows but ``in_view`` does
    not list (a frame names only the set pieces it lists)."""
    listed = {f for f in (feature_match(place, str(n)) for n in in_view or []) if f}
    low = _text_of(text).lower()
    out = []
    for f in _features(place):
        if f in listed:
            continue
        key = _feature_key(f)
        if not key:
            continue
        patterns = [r"\b%s(?:s|es)?\b" % re.escape(key)] + list(_ALIASES.get(key, ()))
        if any(re.search(rx, low) for rx in patterns):
            out.append(f)
    return out


def place_block(place, state="", time_of_day="", in_view=None):
    """The ONE place description a still carries (3M.4, N-121): the place's name,
    its size and geography, the set pieces IN VIEW in this frame, the crowd
    sentence and the frame's time of day (and the story clock's light when the
    place records one).

    Deliberately NOT here: the world-level era, light, palette, texture and
    continuity (the lock's place block carries them once), the place's function,
    access, entrances, social rules, layout list, continuity boundaries, other
    places and time jumps. ``in_view`` is the writer's list of set pieces this
    frame shows; without it the place's own ``set_pieces`` are named. A clock in
    view never carries a readable time."""
    if not isinstance(place, dict):
        raise PromptError(PLACE_BLOCK_INCOMPLETE,
                          "no World Bible entry for this shot's place")
    lid = _text_of(place.get("location_id")).strip()
    name = _text_of(place.get("name")).strip()
    sentences = ["The place is %s." % (name or lid or "the named set")]
    size = _size_sentence(place)
    if size:
        sentences.append(size)
    geography = _fact(place.get("geography"))
    if geography:
        sentences.append("Place geography: %s." % geography)
    if in_view is None:
        pieces = [str(p) for p in place.get("set_pieces") or [] if str(p).strip()]
    else:
        pieces = [str(p) for p in in_view if str(p).strip()]
    pieces = [_ST.strip_clock_reading(p) for p in pieces]
    if pieces:
        label = "In view" if in_view is not None else "Its set pieces are there"
        sentences.append("%s: %s." % (label, ", ".join(pieces)))
        if any(re.search(r"\bclock\b", p, re.I) for p in pieces):
            sentences.append("The clock's face shows no readable time.")
    crowd = crowd_sentence(place, state)
    if crowd:
        sentences.append(crowd)
    clock = place.get("clock") or {}
    tod = _text_of(time_of_day).strip().lower()
    if isinstance(clock, dict) and tod in clock:
        light = _text_of(clock[tod]).strip()
        if light:
            sentences.append(_ST.fix_light_join(
                "The light is %s light, the story clock's own." % light))
    elif tod:
        sentences.append("Time of day: %s." % tod)
    return _ST.tidy(" ".join(sentences))

def place_for(world, location_id):
    """The World Bible entry for one place, or None."""
    lid = _text_of(location_id).strip()
    for place in _places(world):
        if _text_of(place.get("location_id")).strip() == lid:
            return place
    return None

def build_picture_prompt(shot, text_entry=None, world=None):
    """Assemble one keyframe prompt: the shot's part, the place, the words.

    ``shot["picture_part"]`` is the section writer's own part (3H.1). The place
    block comes from the World Bible (N-121); the written objects from the text
    record (N-26). A prompt that does not carry every recorded string is
    refused ``TEXT_PROMPT_MISSING`` (3A.5.3).
    """
    if not isinstance(shot, dict):
        raise PromptError(TEXT_PROMPT_MISSING, "shot is not a row")
    sid = _text_of(shot.get("shot_id")) or "the shot"
    parts = [_text_of(shot.get("picture_part")).strip()
             or _text_of(shot.get("picture_prompt")).strip()]
    if world is not None:
        place = place_for(world, shot.get("location_id"))
        if place is None:
            raise PromptError(
                PLACE_BLOCK_INCOMPLETE,
                "shot %s names place %r with no World Bible entry; the run "
                "creates and locks it first (3C.10, 3M.4 rule 7)"
                % (sid, shot.get("location_id")))
        if isinstance(shot.get("set_pieces_in_view"), list):
            bad = unlisted_set_pieces(place, shot["set_pieces_in_view"],
                                        shot.get("writer_part") or shot.get("picture_part"))
            if bad:
                raise PromptError(STILL_SET_PIECE_UNLISTED,
                                  "shot %s shows %s but set_pieces_in_view does not list %s"
                                  % (sid, "; ".join(bad), "it" if len(bad) == 1 else "them"))
        parts.append(place_block(place, shot.get("crowd_state"),
                                 shot.get("time_of_day"),
                                 in_view=shot.get("set_pieces_in_view")))
    if text_entry:
        parts.extend(_text.picture_prompt_sentences(text_entry))
        parts.extend(_text.facing_sentence(text_entry))
    prompt = _ST.tidy(" ".join(p for p in parts if p))
    if text_entry and not all(_text.text_prompt_ok(prompt, [obj])
                              for obj in text_entry):
        raise PromptError(TEXT_PROMPT_MISSING,
                          "shot %s prompt does not quote every recorded string "
                          "and say \"reads exactly\" (3A.5.3)" % sid)
    return prompt
