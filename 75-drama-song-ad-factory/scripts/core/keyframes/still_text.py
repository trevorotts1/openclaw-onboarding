#!/usr/bin/env python3
"""keyframes.still_text: text rules for the Agnes still prompts (Trevor 2026-12-01).

A still carries no on-screen words (Skill 75 SPEC A6). The shot part of a still
prompt must therefore never *invite* the image model to draw text:

* a clock reading ("5:40", "6 am", "o'clock") -- a clock may appear, never with a
  readable time;
* quoted speech ("the words I'm your daughter") -- describe the emotion or the
  action, never the sentence;
* the product or brand name -- the still shows a glowing phone screen whose
  content is not readable, never the product;
* the words "words", "caption", "sign", "logo" and their kin.

``invitations`` lists what it finds; ``assert_clean`` raises ``STILL_TEXT_INVITATION``.
``tidy`` normalises the joins (no ``..`` and no ``.,``). Stdlib only; no write.
"""
from __future__ import annotations

import re

STILL_TEXT_INVITATION = "STILL_TEXT_INVITATION"


class StillTextError(ValueError):
    def __init__(self, message):
        super().__init__("%s: %s" % (STILL_TEXT_INVITATION, message))
        self.code = STILL_TEXT_INVITATION


#: Aspect ratios are not clock readings.
_ASPECT = re.compile(r"\b(?:9:16|16:9|4:5|1:1)\b")
_CLOCK = re.compile(
    r"\b(?:[01]?\d|2[0-3]):[0-5]\d(?:\s?[ap]\.?m\.?)?(?![\d:])"
    r"|\b(?:1[0-2]|[1-9])\s?[ap]\.?m\.?\b"
    r"|\bo['’]clock\b", re.I)
_QUOTE = re.compile(
    r"\"[^\"\n]{2,}\"|“[^”\n]{2,}”"
    r"|(?<![\w])'[^'\n]{3,}'(?![\w])|‘[^’\n]{3,}’")
_TEXT_WORD = re.compile(
    r"\b(?:words?|captions?|subtitles?|signs?(?!\s+of\b)|signage|logos?|lettering|"
    r"letters?|headlines?|slogans?|taglines?|writing|written|text)\b", re.I)


def _find(rx, text, kind):
    return [(kind, m.group(0)) for m in rx.finditer(text)]


def invitations(text, brand_names=()):
    """Every text invitation in ``text`` as ``[(kind, snippet)]``; empty = clean."""
    text = str(text or "")
    out = _find(_CLOCK, _ASPECT.sub(" ", text), "clock reading")
    out += _find(_QUOTE, text, "quoted speech")
    out += _find(_TEXT_WORD, text, "words/caption/sign/logo")
    low = text.lower()
    for name in brand_names or ():
        n = str(name or "").strip()
        if n and n.lower() in low:
            out.append(("product or brand name", n))
    return out


def assert_clean(text, brand_names=(), where="the still part"):
    found = invitations(text, brand_names)
    if found:
        raise StillTextError("%s invites on-screen text: %s; describe the emotion or the "
                             "action instead (a clock never shows a readable time, a phone "
                             "screen glows with content not readable, no product name)"
                             % (where, "; ".join("%s %r" % kv for kv in found[:6])))


_CLOCK_CLAUSE = re.compile(
    r"\s*\b(?:reading|reads|showing|shows|at)\s+(?:[01]?\d|2[0-3]):[0-5]\d(?:\s?[ap]\.?m\.?)?\b",
    re.I)


def strip_clock_reading(text):
    """A record fact with its clock reading removed ("the clock reading 5:40" ->
    "the clock"); the clock may appear, never with a readable time."""
    return _CLOCK_CLAUSE.sub("", str(text or "")).strip()


_J1 = re.compile(r"\.[ \t]*,")
_J2 = re.compile(r"(?<!\.)\.{2}(?!\.)")
_J3 = re.compile(r",[ \t]*\.")
_J4 = re.compile(r"[ \t]+([,.;:])")
_J5 = re.compile(r",[ \t]*,")
_J6 = re.compile(r"([;:])[ \t]*\.")
_J7 = re.compile(r"[ \t]{2,}")


def tidy(text):
    """Normalise joins: no ``..``, ``.,``, ``,.``, ``;.``, ``,,`` or stray spaces."""
    t = str(text or "")
    for _ in range(3):
        t = _J1.sub(".", t)
        t = _J2.sub(".", t)
        t = _J3.sub(".", t)
        t = _J5.sub(",", t)
        t = _J6.sub(r"\1", t)
        t = _J4.sub(r"\1", t)
    return _J7.sub(" ", t)


# --- de-duplication of fixed blocks --------------------------------------
_WORD = re.compile(r"[a-z0-9']+")


def _stems(text):
    skip = {"the", "a", "an", "of", "and", "or", "no", "from", "to", "in", "on", "with",
            "for", "is", "are", "as", "by", "at"}
    return {w[:5] for w in _WORD.findall(text.lower().replace("-", " ")) if w not in skip}


def near_duplicate(a, b):
    """Exact (ignoring case and punctuation) or near-exact: same word stems, or the
    shorter one's stems (two or more) all inside the longer one's, or Jaccard >= 0.6
    on three or more stems."""
    sa, sb = _stems(a), _stems(b)
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    small, big = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if len(small) >= 2 and small <= big:
        return True
    return min(len(sa), len(sb)) >= 3 and len(sa & sb) / float(len(sa | sb)) >= 0.6


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(text or "").strip()) if s.strip()]


def dedupe(items):
    """Keep the first of every group of exact or near-exact duplicates, in order."""
    out = []
    for it in items:
        if not str(it or "").strip():
            continue
        if any(near_duplicate(it, kept) for kept in out):
            continue
        out.append(str(it).strip())
    return out


def dedupe_sentences(*texts):
    """Merge several texts into one string of sentences, duplicates dropped."""
    out = []
    for t in texts:
        for s in sentences(t):
            if s and not s.endswith((".", "!", "?")):
                s += "."
            out.append(s)
    return " ".join(dedupe(out))


_FILLER = frozenset({"the", "a", "an", "of", "and", "or", "no", "from", "to", "in", "on",
                     "with", "for", "is", "are", "as", "by", "at", "her", "his", "their",
                     "own", "that", "this", "it", "its", "be", "stay", "stays"})


def core_stems(text):
    """The content stems of a fact (plural 's' folded away): what a restatement shares."""
    out = set()
    for w in _WORD.findall(str(text or "").lower().replace("-", " ")):
        if w in _FILLER:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w[:5])
    return out


def covered_by(text, earlier, threshold=0.75, min_stems=2):
    """True when at least ``threshold`` of ``text``'s content stems already stand in
    ``earlier`` (a set of stems): the text restates a fact an earlier block owns."""
    mine = core_stems(text)
    if len(mine) < min_stems:
        return False
    return len(mine & earlier) / float(len(mine)) >= threshold


def drop_restated(clauses, earlier_text, threshold=0.75, min_stems=2):
    """The clauses that are not already said in ``earlier_text`` (each fact once, in
    the block that owns it)."""
    base = core_stems(earlier_text)
    return [c for c in clauses if not covered_by(c, base, threshold, min_stems)]


def dedupe_sentences_union(text, threshold=0.8, min_stems=4):
    """A text's sentences, with a sentence dropped when the sentences before it
    already carry (nearly) all of its content stems: a closing sentence that restates
    the opening ones."""
    out, seen = [], set()
    for s in sentences(text):
        if covered_by(s, seen, threshold, min_stems):
            continue
        out.append(s)
        seen |= core_stems(s)
    return " ".join(out)


def fix_light_join(text):
    """"daylight light" -> "daylight": a lighting word that already ends in light
    needs no second "light" (the camera line's "<lighting> light")."""
    return re.sub(r"\b(\w*light) light\b", r"\1", str(text or ""), flags=re.I)


def split_bans(item):
    """One negative item into its clauses: "no a, no b and no c" -> three."""
    parts = re.split(r",\s*(?=no\b)|\s+and\s+(?=no\b)|;\s*", str(item or "").strip())
    return [p.strip().rstrip(".").strip() for p in parts if p.strip()]


def invites_text(item):
    """A negative-list item that is not a ban but talks about words/writing
    ("first-frame words stay exact")."""
    t = str(item or "").strip()
    return bool(not t.lower().startswith("no ") and _TEXT_WORD.search(t))


# --- the picture lock carries only what a still may show -------------------
#: Record keys that are about the edit, not the picture (time jumps between places).
NOT_PICTURE_KEYS = frozenset({"time_jumps", "span_minutes"})
#: A record item that talks about the end card or the call to action is about the
#: ad's on-screen words, never about a still.
_ON_SCREEN_ITEM = re.compile(r"end card|start free|\bcta\b|call to action", re.I)
_BARE_TIME = re.compile(
    r"\s*\b(?:[01]?\d|2[0-3]):[0-5]\d(?:\s?[ap]\.?m\.?)?(?![\d:])", re.I)
_READS_TIME = re.compile(
    r"\b(?:reads?|reading|showing|shows?)\s+(?:[01]?\d|2[0-3]):[0-5]\d(?:\s?[ap]\.?m\.?)?(?![\d:])",
    re.I)
_QUOTE_MARK = re.compile(r"(?<!\w)'|'(?!\w)|[\"“”]")


def still_safe(value, brand_names=()):
    """A World Bible fact as a still may carry it (same shape back, or None to drop).

    * time jumps and span minutes (the edit's, not the picture's) are dropped;
    * a clock reading becomes "shows no readable time", a bare clock time is removed;
    * the product or brand name becomes "the product";
    * quote marks around phrases are removed (no quoted speech, no quoted words);
    * an item about the end card or the call to action is dropped.
    """
    if isinstance(value, str):
        if _ON_SCREEN_ITEM.search(value):
            return None
        t = _READS_TIME.sub("shows no readable time", value)
        t = _BARE_TIME.sub("", t)
        for name in brand_names or ():
            n = str(name or "").strip()
            if n:
                t = re.sub(re.escape(n), "the product", t, flags=re.I)
        t = _QUOTE_MARK.sub("", t)
        return t.strip() or None
    if isinstance(value, list):
        out = [x for x in (still_safe(v, brand_names) for v in value) if x not in (None, "", [], {})]
        return out or None
    if isinstance(value, dict):
        out = {k: v for k, v in ((k, still_safe(v, brand_names)) for k, v in value.items()
                                 if k not in NOT_PICTURE_KEYS) if v not in (None, "", [], {})}
        return out or None
    return value
