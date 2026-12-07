"""client_yes.py: the ONE reader of the client's plain yes (DEC6 F6).

Every Skill 75 gate that asks the client to approve something -- the script
and lyrics, the character bible, the storyboard, the final recap "go" -- reads
the reply through ``is_yes``. A yes is a yes word ("approved", "yes", "ok",
"perfect", "great", "love it", "sure", "go ahead", "ship it", ...) or a
thumbs-up, with no question mark and no change word:

  * "ok but make it shorter", "approve, change the ending" and "go fix the
    middle" are edit requests, never a yes;
  * "not yet", "no", "wait", "stop" and "he said approve it" decide nothing;
  * "no changes" and "as is" are the client's own clear yes and stay yes.

The gates keep their own context screens (the script gate still refuses a
named shot revision, a selection, a question or a scoped non-artifact); this
module only answers "did the client say plain yes". Stdlib only; no network,
no spend.
"""
from __future__ import annotations

import re

#: a yes that arrives as a picture rather than a word
_THUMBS = ("\U0001f44d", "+1", "thumbs up", "thumbs-up", "thumb up")

#: the client's own clear yes even though it carries a "change" word
_IDIOMS = (
    r"\bno (?:more |further |other )?changes?\b",
    r"\bno (?:more |further )?(?:edits|revisions|tweaks|notes|objections)\b",
    r"\bas is\b",
    r"\bwithout (?:any |further )?changes?\b",
    r"\bnothing (?:else )?to change\b",
)

#: words that make the reply an edit request, never a yes
_CHANGE = frozenset(
    "change changes changing revise revises revised edit edits edited fix fixes "
    "fixing tweak tweaks tweaked alter alters adjust adjusts reword rewrite "
    "rework update updates replace replaces remove removes swap different "
    "instead rethink shorter longer slower faster bigger smaller".split())

#: words that hold or negate: the reply decides nothing
_HOLD = frozenset(
    "no not nope dont doesnt didnt never wait hold stop nothing none neither "
    "cannot cant wont wouldnt shouldnt isnt without refuse refused decline "
    "declined later tomorrow cancel".split())

#: contrast, condition or someone else's words: never a plain yes
_STOP = frozenset(
    "but however although though yet except unless until if when whenever "
    "once after before provided assuming supposing said says told wrote replied "
    "suggested thinks asked wants".split())

#: a restart is a change request, not a yes
_RESTART = ("start over", "from the beginning", "from scratch", "redo")

#: the words a plain yes is made of
_YES = frozenset(
    "yes y yeah yep yup ya ok okay kk approve approved go proceed continue "
    "start sure ship lgtm perfect great good fine wonderful fantastic amazing "
    "exactly correct right absolutely works work love sounds looks look keep "
    "ready amen".split())

#: whole-reply yes phrases; only politeness may sit around them
_PHRASES = ("do it", "make it", "send it", "ship it", "lets go", "let us go",
            "go ahead", "good to go", "looks good", "looks great",
            "sounds good", "sounds great", "works for me", "of course",
            "love it", "that one", "no changes", "as is")

#: words that may sit beside a yes phrase without changing it
_FILLER = frozenset(
    "just please now then yes ok okay and thanks thank let lets us".split())

#: gratitude is not permission: "thanks", "great thanks" and "thank you" never
#: approve anything on their own. Beside an explicit approval word
#: ("thanks, approved") the thanks is just politeness.
_GRATITUDE = frozenset("thanks thank thx thankyou appreciate appreciated".split())
_EXPLICIT = frozenset(
    "yes y yeah yep yup ya ok okay kk approve approved go proceed continue "
    "start sure ship lgtm".split())

#: a numbered pick said as a whole reply ("number 2", "option two", "choice 3")
#: -- the skill lists "number 2" as a clear way to say yes
_PICK = re.compile(
    r"^(?:number|option|choice)\s*[-:.]?\s*"
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)$")

_QUOTES = ('"', "“", "”", "‘", "’", "«", "»")


def _phrase_hit(words):
    for phrase in _PHRASES:
        pw = phrase.split()
        n = len(pw)
        if words[:n] == pw and all(w in _FILLER for w in words[n:]):
            return True
        if words[-n:] == pw and all(w in _FILLER for w in words[:-n]):
            return True
    return False


def is_yes(reply):
    """True when the whole reply is the client's plain yes. See the module
    docstring: a yes word or a thumbs-up, no question mark, no change word."""
    raw = str(reply or "").strip()
    if not raw or "?" in raw:
        return False
    if any(q in raw for q in _QUOTES):
        return False
    low = raw.lower().replace("'", "").replace("’", "")
    idiom = False
    for pattern in _IDIOMS:
        if re.search(pattern, low):
            idiom = True
            low = re.sub(pattern, " ", low)
    if any(phrase in low for phrase in _RESTART):
        return False
    words = [w for w in re.split(r"[^a-z0-9+]+", low) if w]
    if any(w in _CHANGE or w in _HOLD or w in _STOP for w in words):
        return False
    if any(w in _GRATITUDE for w in words) and not any(w in _EXPLICIT for w in words):
        return False
    if idiom or any(w in _YES for w in words) or _phrase_hit(words):
        return True
    if _PICK.match(" ".join(words)):
        return True
    return any(m in low for m in _THUMBS)
