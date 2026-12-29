"""ladder.py - a failed item is made another way, and a slow job gets a twin (R-KIE-6, R-KIE-7).

`work(run)` is the engine's part (ledger.py finds it): one turn for every item on a ladder and
every sent item that may be too slow.

R-KIE-6, the steps (one ladder per kind, round 0 unless written):
    step 1  the same request again, up to 2 more times (every kind)
    step 2  clip/picture: a different writer rewrites the prompt with the failure note
            sound: a different writer rewrites the style words and tags
            voice: send again with the feeling tag removed
            repair: send with the face picture in place of the still
    step 3  clip: the reference planner picks a smaller set of pictures for this one piece
                 (faces and one place) - not a cap for any other piece
            picture: the other picture maker the list has (GPT Image 2.6 or Nano Banana 3)
            sound: the other Suno version in the list (V6)
            voice: the next voice of the same kind
            repair: cut the line in two on a word gap; send both
    step 4  clip: split the piece into two shorter pieces on the next line gap; send both
    step 5  clip: the other video model in the list. Best -> MiniMax H3 in 15-second pieces
                 (768P); Ultra -> standard HappyWan at 1080P. No step 5 on the Lower cost and
                 own-plan roads. HappyWan Prime at step 5 only for an order of the old quality card,
                 when its price is in the list.
                 Step 5 never changes price or look without asking: a problem card in the three
                 plain parts (R-ERR-1) is opened once per piece and the client's Yes is waited
                 for. On No we keep trying the best one (a 15-minute wait, then step 2 again).
    last    wait 15 minutes (on the run's clock), then start again from step 2. A lip-sync
            repair stops here: the first video for that line is left, the repair is taken out
            of the counts (counted False) and the operator is noted.

An item is on the ladder when it is `retry` and has no `send_again_at` (a send KIE refused with
"not now" is the sender's, not the ladder's). Every paid step still passes the run's spending
limit, which is the only thing that can stop the ladder (R-KIE-6); the twin asks its own money
question below, as R-KIE-7 names. What the ladder writes on an item:
    ladder          {"step": last step done, "same": step-1 resends, "round", "wait_until",
                     "rewrite", "decision", "root"}  (one small dict, saved by run.note)
    ladder_*        state left by the twin check (twin_money, twin_try_after, twin_declined)
    road            the model a piece was last sent on
Every step writes one "ladder" line with the step, the road and why (run.log("ladder", ...)).

A rewrite is a free `text` item (counted False) added to the plan, so the writer pool (writers.py)
writes it like any other text item and lands `words/<id>.txt`; the ladder then applies the words
to the piece's request. With the writer road off there is no writer to ask: step 2 then puts the
failure note into the request itself and sends (R-WHO-1: the run still finishes).

Splitting (clip step 4 and a step-5 piece longer than the other model's longest clip) keeps the
original item as the first shorter piece and adds the rest as new clip items (same waits_for,
counted, and a check item when the piece had one). A join waiting on the piece is told to wait
on the new pieces in their order, so nothing is delivered until every piece is made and checked
(R-ENG-2). shortcut: a split copy keeps the whole piece's prompt and sound reference; the clip
builder (U31/U33) is expected to fill per-piece prompts and sound before the job leaves.

R-KIE-7, the twin:
    pictures   twins on from the start, slow = 180 s
    clips      twins off until a measured usual time is known; then slow = 3 x measured
               (`order["measured_s"]`, `order["measured_clip_s"]` or `order["slow_after_s"]`;
               `order["twins"] = False` or {"clip": False} turns any kind off)
    other kinds only with an explicit `slow_after_s` / `measured_s` for that kind
Before a twin is sent the first job's status is read: a failed job goes to the ladder instead, a
finished one lands. Both jobs may be billed, so the twin is counted against
`order["spend_limit_usd"]` (item costs are KIE credits, converted at `credits_usd` in
quality-modes.json; `item["price_usd"]` overrides the model-list price): a twin that would pass
the limit raises one money question and is not sent. Whichever job lands first is used. If
neither lands in twice the slow limit, both are dropped and the item goes to the ladder.
shortcut: a dropped job is not cancelled at KIE (KIE has no cancel call here); a late file it
reports is still accepted if the item is later sent again.
"""
from __future__ import annotations

import copy
import json
import math
import re
import sys
import threading
import time
from pathlib import Path

from . import decisions, sender

MINUTE = 60
SLEEP = time.sleep             # the Skill 74 door sleeps through this; tests hand in the fake clock
SAME_AGAIN = 2                 # step 1: the same request, up to 2 more times
RESTART_S = 15 * MINUTE        # last: wait 15 minutes, then start again from step 2
PICTURE_SLOW_S = 3 * MINUTE    # R-KIE-7: pictures, twins on from the start at 3 minutes
SLOW_FACTOR = 3                # R-KIE-7: slow = 3 x the measured usual time
TWIN_WAIT_FACTOR = 2           # neither landed in twice the slow limit -> both dropped
TWIN_RETRY_S = 10              # wait this long after a refused twin send before trying again
VIDEO_OTHER = "minimax-h3/reference-to-video"
VIDEO_BEST = "happywan/video"
VIDEO_PRIME = "happywan/video-prime"
NANO = "nano-banana-3"
GPT_MODELS = ("gpt-image-2-6/sunburst-image-to-image", "gpt-image-2-6/sunburst-text-to-image",
              "gpt-image-2-6/flare-image-to-image", "gpt-image-2-6/flare-text-to-image",
              "gpt-image-2-6/economy-image-to-image", "gpt-image-2-6/economy-text-to-image")

def _parts(code, **facts):
    """The three plain parts for `code` in references/client-messages.json. factory.py is
    imported here, inside the function, so loading this file never pulls it in; a message
    that is missing there reads as the safe words and stops nothing."""
    from intake_preflight import factory
    told = factory.client_message(code, facts)
    return [told[part] for part in factory.CLIENT_MESSAGE_PARTS]


def _found(folder):
    for parent in Path(__file__).resolve().parents:
        path = parent / folder / "models.json"
        if path.is_file():
            return path
    return None


#: Model lists, read for ids and prices, never copied into code. Tests may point these elsewhere.
LISTS = {"video": _found("67-kie-video"), "image": _found("66-kie-image"),
         "audio": _found("68-kie-audio")}

_busy, _lock = set(), threading.Lock()


# ── the kinds and their steps ───────────────────────────────────────────────

def ladder_kind(item):
    """Which ladder this item walks, or None when it has none."""
    kind = item.get("kind")
    if kind in ("clip", "picture", "repair"):
        return kind
    if kind == "sound":
        voiceish = (item.get("voice") or item.get("voice_id") or item.get("line") is not None
                    or str(item.get("id", "")).startswith(("voice-line", "line-")))
        return "voice" if voiceish else "sound"
    return None


def _next_step(kind, state, has_step5):
    """The next step for this failure. 'last' is the 15-minute wait (or the operator note)."""
    last = int(state.get("step") or 0)
    if last == 0:
        return 1, state
    if last == 1:
        return (1, state) if int(state.get("same") or 0) < SAME_AGAIN else (2, state)
    if last == 2:
        return 3, state
    if kind == "clip":
        if last == 3:
            return 4, state
        if last == 4:
            return (5 if has_step5 else "last"), state
        return "last", state
    return "last", state                           # picture, sound, voice, repair


# ── model lists, prices and roads ───────────────────────────────────────────

def _catalogs():
    out = {}
    for kind, path in LISTS.items():
        try:
            out[kind] = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
        except (OSError, ValueError):
            out[kind] = {}
    return out


def _rows(doc, kind):
    return (doc.get(kind) or {}).get("models") or (doc.get(kind) or {}).get("entries") or []


def _row(catalogs, kind, model_id):
    return next((m for m in _rows(catalogs, kind)
                 if m.get("canonical_model_id") == model_id or model_id in (m.get("model_enum") or ())),
                None)


def _credits_usd():
    """One KIE credit in dollars, from quality-modes.json mode_prices; None when unreadable."""
    try:
        doc = json.loads((Path(__file__).resolve().parents[3] / "references" / "quality-modes.json")
                         .read_text(encoding="utf-8"))
        return float((doc.get("mode_prices") or {})["credits_usd"])
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _order(run):
    return getattr(run, "order", None) or {}


#: The quality card that made an order. Version 3 (2026-12-29): Best is HappyWan at 480P,
#: 720P at most; Ultra is not offered. An order saved before that (no version, or 2) keeps
#: the card it was approved on: Best 720P (1080P if saved), Ultra HappyWan Prime.
CARD_VERSION = 3
LEGACY_CARD_VERSION = 2

def quality_card_version(order):
    """The card version of an order; an old order with no version is legacy."""
    value = (order or {}).get("quality_card_version")
    try:
        return int(value)
    except (TypeError, ValueError):
        return LEGACY_CARD_VERSION

def is_legacy_quality(order):
    """True for an order approved before the 2026-12-29 card change."""
    return quality_card_version(order) < CARD_VERSION

def quality_rows(order):
    """The quality choices of the card this order was approved on, Ultra last where it has one."""
    name = "quality-modes-legacy.json" if is_legacy_quality(order) else "quality-modes.json"
    card = json.loads((Path(__file__).resolve().parents[3] / "references" / name).read_text(encoding="utf-8"))
    return card["modes"] + ([card["ultra"]] if "ultra" in card else [])

def _road(run, item):
    model = ((item.get("request") or {}).get("model")) or ""
    if model == VIDEO_BEST:
        return "best"
    if "gemini-omni" in model:
        return "best"                            # Gemini Omni is HappyWan now (owner order 2026-12-29)
    if model == VIDEO_PRIME:
        return "ultra"
    if model.startswith("minimax-h3/"):
        return "lower-cost"
    if model:
        return "own-plan"                        # any video maker outside the three lists
    said = str(_order(run).get("quality") or _order(run).get("quality_mode")
               or _order(run).get("mode") or "").strip().lower().replace("_", "-")
    if said in ("lower-cost", "low-cost", "cheaper", "lowercost"):
        return "lower-cost"
    if said in ("ultra",):
        return "ultra"
    if said in ("own-plan", "own", "ownplan", "my-own-plan"):
        return "own-plan"
    return "best"


def _priced(row, size):
    pricing = row.get("pricing") if isinstance(row.get("pricing"), dict) else {}
    usd = (pricing.get("usd_per_second") or {}).get(size)
    credits = (pricing.get("credits_per_second") or {}).get(size)
    good = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0   # noqa: E731
    return (credits, usd) if good(credits) and good(usd) and pricing.get("source_url") else None


def _prime_offer(catalogs):
    """HappyWan Prime at step 5 only when its price is in the list, with the link it came from."""
    row = _row(catalogs, "video", VIDEO_PRIME)
    if row is None:
        return None
    for size in ("4K", "1080P", "720P", "480P"):
        if _priced(row, size):
            return {"model": VIDEO_PRIME, "resolution": size, "max_s": 45}
    return None


def step5_target(run, item, catalogs=None):
    """The other video model for this piece at step 5, or None when the road has no step 5."""
    road = _road(run, item)
    if road in ("lower-cost", "own-plan"):
        return None
    if road == "ultra":
        return {"model": VIDEO_BEST, "resolution": "1080P", "max_s": 45, "card": "standard"}
    cats = catalogs or _catalogs()
    if _row(cats, "video", VIDEO_OTHER) is not None:
        return {"model": VIDEO_OTHER, "resolution": "768P", "max_s": 15, "card": "lower-cost"}
    prime = _prime_offer(cats) if is_legacy_quality(_order(run)) else None
    if prime:
        return dict(prime, card="other")
    return None


def _picture_other(run, item, catalogs):
    """'The other picture maker the list has (GPT Image 2.6 or Nano Banana 3)', or None."""
    req = item.get("request") or {}
    current = str(req.get("model") or "")
    if current.startswith("gpt-image-2-6/"):
        return NANO if _row(catalogs, "image", NANO) else None
    has_pictures = bool((req.get("input") or {}).get("reference_image_urls")
                        or (req.get("input") or {}).get("image_urls"))
    wants = ([m for m in GPT_MODELS if ("image-to-image" in m) == has_pictures]
             + list(GPT_MODELS))
    if current != NANO and _row(catalogs, "image", NANO):
        return NANO
    return next((m for m in wants if _row(catalogs, "image", m)), None)


def _suno_other(run, item, catalogs):
    """The other Suno version in the list (V6), or None."""
    row = _row(catalogs, "audio", "suno-generate")
    enum = list((row or {}).get("model_enum") or ())
    req = item.get("request") or {}
    inp = req.get("input") or {}
    current = inp.get("model") if inp.get("model") in enum else (
        req.get("model") if req.get("model") in enum else None)
    if current is None:
        return None, None
    target = "V6" if current != "V6" and "V6" in enum else next(
        (v for v in enum if v != current and v in ("V6", "V6_MINI", "V6_1", "V6_WILD")), None)
    return (current, target) if target else (current, None)


def _picture_public(urls):
    """URLs for a smaller picture set: faces and one place (R-KIE-6 step 3)."""
    keep = [p for p in urls if p.get("kind") == "face"]
    place = next((p for p in urls if p.get("kind") == "place"), None)
    if place:
        keep.append(place)
    return keep or list(urls[:1])


def _value(picture):
    if "url" in picture or "value" in picture:
        return picture.get("url", picture.get("value"))
    if "file" in picture:
        return {"file": picture["file"]}          # the sender's upload placeholder
    return None


_END_OF = "\nImage%d is the last moment of the part before this one. Go on from there."
_END_OF_RE = re.compile(r"\nImage(\d+) is the last moment of the part before this one\. Go on from there\.\s*$")


_ABBR = {"st", "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "approx", "dept",
         "fig", "no", "capt", "lt", "gen", "sgt", "rev", "hon"}


def _own_legend(text, labels=()):
    """(the names in the prompt's own picture lines, where these begin, where they end). A writer
    may have put them in other words, or each on a line of its own. `labels` are the old list's
    names, used only to tell a '. ' inside the last name from the end of the legend."""
    first = re.search(r"(?i)\bimage\s*1\s*[=:]", text)
    names, start = [], first.start() if first else 0
    end = start
    while first:
        n = len(names) + 1
        head = re.compile(r"(?i)\s*image\s*%d\s*[=:]\s*" % n).match(text, end)
        if not head:
            break
        following = re.compile(r"(?i)\bimage\s*%d\s*[=:]" % (n + 1)).search(text, head.end())
        if following:
            names.append(text[head.end():following.start()].strip().rstrip(".;,").strip())
            end = following.start()
            continue
        # the last name: to its line end, to the end of the legend at a '. ' that is not inside
        # the name (an abbreviation, or one the old list's name shows is inside), or to the end.
        # shortcut: a '. ' inside a reworded last name that is neither is taken as the end of the
        # legend; text alone cannot tell that from the prompt following a one-line legend.
        hint = labels[n - 1] if labels and n <= len(labels) else ""
        stop, i = len(text), head.end()
        while i < len(text):
            if text[i] == "\n":
                stop = i
                break
            if text[i] == "." and (i + 1 == len(text) or text[i + 1] in " \t\r\n"):
                token = (re.search(r"([A-Za-z]+)$", text[head.end():i]) or [None, ""])[1]
                candidate = text[head.end():i].strip()
                if token.lower() in _ABBR or len(token) == 1 or (
                        hint and ". " in hint and candidate != hint
                        and hint.startswith(candidate)):
                    i += 1
                    continue
                stop = i + 1
                break
            i += 1
        names.append(text[head.end():stop].strip().rstrip(".;,").strip())
        end = stop
    return names, start, end


def _cut_prompt(prompt, labels, mapping, keep_end):
    """The prompt after its picture list was cut: a legend naming exactly the pictures sent, every
    Image number outside the client's own quoted words renumbered to the file it now means (one
    naming a picture that is gone is taken out), and the last-moment sentence kept with the new
    number of the last-frame picture or dropped with it. `labels` are the names of the old list; when
    the prompt has others, its own count. `mapping` is old Image number -> new one."""
    if not isinstance(prompt, str) or not prompt:
        return prompt
    at = _END_OF_RE.search(prompt)
    body = prompt[:at.start()] if at else prompt
    legend = " ".join("Image%d = %s." % (n, label) for n, label in enumerate(labels, 1))
    names, start, end = ((labels, 0, len(legend)) if labels and body.startswith(legend)
                         else _own_legend(body, labels))
    head = " ".join("Image%d = %s." % (new, names[old - 1]) for old, new in sorted(
        mapping.items(), key=lambda pair: pair[1]) if old <= len(names))

    def renumber(match):
        new = mapping.get(int(match.group(1)))
        return "Image%d" % new if new else ""

    def around(text):                                 # a spoken line may say "Image1": leave it alone
        return "".join(part if i % 2 else re.sub(r"(?i)\bimage\s*(\d+)\b", renumber, part)
                       for i, part in enumerate(re.split(r'("[^"]*")', text)))
    return around(body[:start]) + head + around(body[end:]) + (
        _END_OF % mapping[int(at.group(1))] if at and keep_end else "")


def _label(picture):
    return picture.get("label") or picture.get("id") or ""


def _sent_labels(pics, sent):
    """The labels of the pictures actually sent, in sent order. After step 3 the item still lists
    every picture it was given; the sent list is the shorter one the prompt now legends."""
    by_value = {}
    for p in pics:
        value = _value(p)
        if value is not None:
            by_value.setdefault(repr(value), _label(p))
    return [by_value[repr(v)] for v in sent if repr(v) in by_value]


# ── prices and the spending limit (twins) ───────────────────────────────────

def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _length_s(item):
    inp = (item.get("request") or {}).get("input") or {}
    for value in (inp.get("duration"), item.get("duration_s"), item.get("length_s")):
        if _number(value) and value > 0:
            return float(value)
    return None


def spend_limit_usd(run):
    order = _order(run)
    value = order.get("spend_limit_usd", order.get("spend_limit"))
    return float(value) if _number(value) else None


def spent_usd(run):
    """Dollars spent so far; None when a cost is in credits and the credit rate is unreadable."""
    rate, total = _credits_usd(), 0.0
    for item in list(run.items.values()):
        if _number(item.get("price_usd")):
            total += float(item["price_usd"])
        elif item.get("cost"):
            if rate is None:
                return None
            total += float(item["cost"]) * rate
    return total


def twin_price_usd(run, item, catalogs=None):
    """What one more copy of this job may cost in dollars, or None when the list has no price."""
    if _number(item.get("price_usd")):
        return float(item["price_usd"])
    req = item.get("request") or {}
    model, inp = req.get("model"), req.get("input") or {}
    cats = catalogs or _catalogs()
    row = _row(cats, "video", model)
    if row:
        size = inp.get("resolution") or item.get("resolution")
        price = _priced(row, size) if size else None
        if price is None:
            pricing = row.get("pricing") or {}
            rates = [v for v in (pricing.get("usd_per_second") or {}).values() if _number(v)]
            price = (None, rates[0]) if len(rates) == 1 else None
        length = _length_s(item)
        if price and length:
            return round(price[1] * length, 6)
        return None
    row = _row(cats, "image", model)
    if row:
        pricing = row.get("pricing") or {}
        size = inp.get("resolution") or "1K"
        by_res = pricing.get("usd_by_resolution") or {}
        if _number(by_res.get(size)):
            return float(by_res[size])
        if _number(pricing.get("usd_per_image")):
            return float(pricing["usd_per_image"])
        return None
    row = _row(cats, "audio", model) or _row(cats, "audio", "suno-generate")
    if row and model == "ai-music-api/generate":
        return float((row.get("pricing") or {}).get("usd") or 0) or None
    return None


def twin_after_s(run, kind):
    """Seconds slow before a twin is sent for this kind, or None when twins are off."""
    order = _order(run)
    twins = order.get("twins")
    if twins is False or (isinstance(twins, dict) and twins.get(kind) is False):
        return None
    given = order.get("slow_after_s")
    if isinstance(given, dict):
        given = given.get(kind)
    if _number(given) and given > 0:
        return float(given)
    measured = order.get("measured_s")
    if isinstance(measured, dict):
        measured = measured.get(kind)
    if not _number(measured):
        measured = order.get("measured_%s_s" % kind)
    if _number(measured) and measured > 0:
        return SLOW_FACTOR * float(measured)
    if kind == "picture":
        return float(PICTURE_SLOW_S)
    return None                                # clips off until measured; other kinds too


# ── writing a rewrite as a free text item ───────────────────────────────────

def _writer_road(run):
    road = _order(run).get("writer")
    if not isinstance(road, dict) or road.get("off") or not road.get("url"):
        return None
    return road


def _first_writer(run, item):
    return (item.get("wrote_by") or item.get("writer_model")
            or _order(run).get("writer_model") or (_writer_road(run) or {}).get("model"))


def _different_writer(run, item):
    """A writer model for the rewrite that is not the one that wrote the piece (when known)."""
    was, road = _first_writer(run, item), _writer_road(run) or {}
    rows = list(road.get("writer_models") or ())
    if road.get("model"):
        rows = [road["model"]] + rows
    return next((m for m in rows if m and m != was), None)


def _rewrite_id(run, name, state):
    turn = int(state.get("round") or 0) + 1
    while "rewrite-%s-%d" % (name, turn) in run.items:
        turn += 1
    return "rewrite-%s-%d" % (name, turn)


def _queue_rewrite(run, item, name, kind, state, error):
    """Step 2: ask a different writer to rewrite the prompt, style words or tags."""
    rw_id = _rewrite_id(run, name, state)
    req = copy.deepcopy(item.get("request") or {})
    inp = req.get("input") or {}
    if kind == "sound":
        what = "the style words and tags (reply as one JSON object with style and negative_tags)"
        brief = ("Rewrite the style words and tags for %s, a song request that failed (%s).\n"
                 "Old style: %s\nOld negative tags: %s" % (
                     name, error, inp.get("style", ""), inp.get("negative_tags", "")))
        max_chars = 2000
    else:
        what = "the prompt"
        brief = ("Rewrite the prompt for %s, which failed (%s). Use the failure note to make it "
                 "a different way.\nOld prompt: %s" % (name, error, inp.get("prompt", "")))
        max_chars = 1500 if kind == "picture" else 4500
    rw = {"id": rw_id, "kind": "text", "counted": False, "waits_for": [],
          "note": "Rewrite %s for %s with the failure note: %s" % (what, name, error),
          "brief": brief, "rewrite_for": name, "failure_note": error,
          "different_writer": True, "avoid_writer": _first_writer(run, item),
          "max_chars": max_chars}
    model = _different_writer(run, item)
    if model:
        rw["model"] = model
    run.add([rw])
    state = dict(state, step=2, rewrite=rw_id)
    run.log("ladder", item=name, step=2, action="rewrite", rewrite=rw_id,
            model=model, failed=error, round=int(state.get("round") or 0))
    run.note(name, ladder=state)
    return True


def _apply_rewrite(run, item, kind, words, state):
    """Put the rewritten words back where the piece's request keeps them."""
    req = item.get("request")
    if not isinstance(req, dict):
        return
    req = copy.deepcopy(req)
    inp = req.setdefault("input", {})
    text = str(words or "").strip()
    if kind == "sound":
        doc = _json_object(text)
        if isinstance(doc, dict):
            style = doc.get("style", doc.get("style_words"))
            tags = doc.get("negative_tags", doc.get("tags"))
            if isinstance(style, str) and style.strip():
                inp["style"] = style.strip()
            if isinstance(tags, str) and tags.strip():
                inp["negative_tags"] = tags.strip()
        elif text:
            inp["style"] = text
    else:
        if text:
            if isinstance(inp.get("prompt"), str) or "prompt" in inp:
                inp["prompt"] = text
            else:
                inp["prompt"] = text
    state = dict(state)
    state.pop("rewrite", None)
    run.note(item["id"], request=req, ladder=state)


def _json_object(text):
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            found = json.loads(text[start:end + 1])
            return found if isinstance(found, dict) else None
        except ValueError:
            return None
    return None


# ── the small request transforms for steps 2 to 5 ───────────────────────────

def _plain_rewrite(kind, request, error):
    """No writer road: put the failure note into the request itself, so the run still finishes."""
    req = copy.deepcopy(request or {})
    inp = req.setdefault("input", {})
    note = " (made another way after a failure: %s)" % error
    if kind == "sound":
        inp["style"] = str(inp.get("style", "")) + note
    else:
        inp["prompt"] = str(inp.get("prompt", "")) + note
    return req


def _smaller_pictures(run, item, request):
    """Step 3 for a clip: faces and one place, for this one piece only (R-REF-3)."""
    req = copy.deepcopy(request or {})
    inp = req.setdefault("input", {})
    field = next((k for k in ("reference_image_urls", "image_urls", "pictures", "images")
                  if isinstance(inp.get(k), list)), None)
    if field is None:
        return req, None
    pics = item.get("reference_pictures") or []
    if not pics:                                   # the wait list keeps the library order
        waits = [w for w in item.get("waits_for") or ()
                 if str(w).split("-")[0] in ("face", "body", "place", "product", "style")]
        if len(waits) == len(inp[field]):
            pics = [{"id": w, "kind": str(w).split("-")[0], "value": v}
                    for w, v in zip(waits, inp[field])]
    chosen = _picture_public(pics) if pics else []
    sent_pics = [p for p in chosen if _value(p) is not None]
    values = [_value(p) for p in sent_pics]
    if not values:
        return req, None
    at = _END_OF_RE.search(inp.get("prompt") or "")
    keeps_end = bool(at and int(at.group(1)) == len(inp[field]) == len(pics) + 1)
    if keeps_end:                                    # the end of the part before stays, last
        values.append(inp[field][-1])
    if isinstance(inp.get("prompt"), str):
        where = {id(p): n for n, p in enumerate(pics)}
        mapping = {where[id(p)] + 1: n + 1 for n, p in enumerate(sent_pics) if id(p) in where}
        if keeps_end:
            mapping[len(inp[field])] = len(values)
        inp["prompt"] = _cut_prompt(inp["prompt"], [_label(p) for p in pics], mapping, keeps_end)
    inp[field] = values
    return req, [p.get("id") or i for i, p in enumerate(chosen)]


def _strip_feeling(request):
    """Step 2 for a voice line: remove the feeling tag. -> (request, removed)."""
    req = copy.deepcopy(request or {})
    inp = req.setdefault("input", {})
    removed = []
    for key in ("feeling", "emotion", "feeling_tag", "emotion_tag"):
        if key in inp:
            inp.pop(key)
            removed.append(key)
    for key in ("text", "line", "prompt"):
        if isinstance(inp.get(key), str):
            cleaned = re.sub(r"^\s*[\[(][^\]\)]{0,40}[\])]\s*", "", inp[key])
            if cleaned != inp[key]:
                inp[key] = cleaned
                removed.append(key + " tag")
    for line in inp.get("lines") or ():
        if isinstance(line, dict):
            for key in ("feeling", "emotion", "feeling_tag", "emotion_tag"):
                if key in line:
                    line.pop(key)
                    removed.append(key)
            if isinstance(line.get("text"), str):
                cleaned = re.sub(r"^\s*[\[(][^\]\)]{0,40}[\])]\s*", "", line["text"])
                if cleaned != line["text"]:
                    line["text"] = cleaned
                    removed.append("line tag")
    return req, removed


def _next_voice(run, item, request):
    """Step 3 for a voice line: the next voice of the same kind. -> (request, was, now)."""
    req = copy.deepcopy(request or {})
    inp = req.setdefault("input", {})
    holder = next((d for d in [inp] + list(inp.get("lines") or ())
                   if isinstance(d, dict) and any(k in d for k in ("voice", "voice_id", "voiceId"))), None)
    if holder is None:
        return req, None, None
    key = next(k for k in ("voice", "voice_id", "voiceId") if k in holder)
    current = holder.get(key)
    cats = _catalogs()
    row = _row(cats, "audio", "elevenlabs/text-to-dialogue-v3")
    voices = (_order(run).get("voices") if isinstance(_order(run).get("voices"), dict) else None)
    kind = item.get("voice_kind") or (_order(run).get("voice_kind"))
    offered = None
    if isinstance(voices, dict):
        offered = voices.get(kind) or voices.get(str(kind) or "")
    elif isinstance(voices, list):
        offered = voices
    if not offered:
        offered = list(((row or {}).get("caps") or {}).get("voice_enum") or ())
    if not offered:
        return req, current, None
    nxt = (offered[(offered.index(current) + 1) % len(offered)]
           if current in offered else next((v for v in offered if v != current), None))
    if nxt is None:
        return req, current, None
    holder[key] = nxt
    return req, current, nxt


def _cut_at(item, total):
    """The next line gap for a split: the first gap at or after half, else the last before it."""
    gaps = [float(g) for g in (item.get("gaps") or ()) if _number(g) and 0 < g < total]
    if not gaps:
        prev = None
        for line in item.get("lines") or ():
            start = float(line.get("start_s", line.get("start", 0.0)))
            end = float(line.get("end_s", line.get("end", start)))
            if prev is not None and start - prev >= 0.25:
                gaps.append(round(prev + (start - prev) / 2.0, 3))
            prev = end if prev is None else max(prev, end)
    gaps = [g for g in gaps if 0 < g < total]
    if gaps:
        half = total / 2.0
        after = [g for g in gaps if g >= half]
        return min(after) if after else max(gaps)
    return round(total / 2.0, 3)


def _with_length(request, length):
    req = copy.deepcopy(request or {})
    inp = req.setdefault("input", {})
    seconds = max(1, int(math.ceil(length - 1e-9)))
    if "duration" in inp:
        inp["duration"] = seconds
    for key in ("seconds", "length_s"):
        if key in inp and _number(inp[key]):
            inp[key] = seconds if key == "seconds" else round(length, 3)
    return req


def _pieces_for_length(total, max_s):
    """Split a length into pieces no longer than max_s (the other model's longest clip)."""
    if not total or not max_s or total <= max_s:
        return [total] if total else [None]
    count = int(math.ceil(total / float(max_s) - 1e-9))
    out, left = [], total
    for _ in range(count):
        take = min(float(max_s), left)
        out.append(round(take, 3))
        left = round(left - take, 3)
    return out or [total]


def _new_piece_id(run, base):
    n = 2
    while "%s-%d" % (base, n) in run.items:
        n += 1
    return "%s-%d" % (base, n)


def _root_of(item, name):
    return item.get("ladder_root") or (item.get("ladder") or {}).get("root") or name


def _join_after(run, piece_id, new_ids):
    """A join that waits on piece_id must wait on its new pieces, in order, in its place."""
    for join in list(run.items.values()):
        waits = list(join.get("waits_for") or ())
        if join.get("kind") == "join" and piece_id in waits:
            at = waits.index(piece_id) + 1
            updated = waits[:at] + list(new_ids) + waits[at:]
            run.note(join["id"], waits_for=updated)


def _add_check_for(run, item, name, new_id, note):
    """A new piece gets its own look when the piece it came from had one (R-QC-1)."""
    had = any(c.get("checks") == name for c in run.items.values())
    check_id = "check-" + new_id
    if had and check_id not in run.items:
        run.add([{"id": check_id, "kind": "check", "counted": True,
                  "note": "A look at: " + note, "waits_for": [new_id], "checks": new_id}])


def _spawn_pieces(run, item, name, pieces, state, step, catalogs_note=None):
    """Make `pieces` [(length, request)] where pieces[0] is the item itself and the rest new items.
    -> list of item ids in order."""
    root, ids = _root_of(item, name), [name]
    prev = name
    for length, req in pieces[1:]:
        new_id = _new_piece_id(run, root)
        new_state = dict(state, root=root, step=step)
        new_item = {
            "id": new_id, "kind": item["kind"], "note": item.get("note") or new_id,
            "waits_for": list(item.get("waits_for") or ()),
            "counted": item.get("counted", True), "request": req,
            "road": (catalogs_note or {}).get("road") or req.get("model"),
            "ladder": new_state, "ladder_root": root, "split_of": name}
        for extra in ("reference_pictures", "lines", "gaps", "prompt_item", "wrote_by",
                      "duration_s", "length_s", "clip", "mouth_line", "voice", "voice_id",
                      "voice_kind", "face_picture", "face"):
            if extra in item:
                new_item[extra] = copy.deepcopy(item[extra])
        if length is not None:
            new_item["duration_s"] = round(length, 3)
        run.add([new_item])
        _add_check_for(run, item, name, new_id, new_item["note"])
        _join_after(run, prev, [new_id])
        if run.can_start(new_item):
            run.move(new_id, "ready")
        run.log("ladder", item=new_id, step=step, action="piece", split_of=name,
                length_s=new_item.get("duration_s"), model=req.get("model"),
                **(catalogs_note or {}))
        ids.append(new_id)
        prev = new_id
    return ids


def _split_clip(run, item, name, state, request, total, step, error):
    """Keep the piece as the first shorter piece, add the rest, and move them all to ready."""
    at = _cut_at(item, total)
    lengths = [x for x in (at, total - at) if x and x > 0] or [total]
    pieces = [(length, _with_length(request, length)) for length in lengths]
    ids = _spawn_pieces(run, item, name, pieces, state, step)
    state = dict(state, step=step, root=_root_of(item, name))
    run.note(name, request=pieces[0][1], ladder=state)
    run.log("ladder", item=name, step=step, action="split", pieces=ids,
            lengths=[round(x, 3) for x in lengths], model=pieces[0][1].get("model"),
            failed=error, round=int(state.get("round") or 0))
    facts = {"ladder": state, "error": None}
    if "duration_s" in item:
        facts["duration_s"] = round(lengths[0], 3)
    run.move(name, "ready", **facts)
    return True


def _step5_card(target):
    if target.get("card") == "standard":
        return _parts("ladder-standard")
    if target.get("card") == "other":
        return _parts("ladder-other-maker")
    return _parts("ladder-lower-cost")


def _decision_id(item, name):
    root = _root_of(item, name)
    return re.sub(r"[^a-z0-9-]", "-", ("ladder5-" + root).lower())[:40]


def _yes_answer(rec):
    labels = [o["label"] for o in (rec.get("options") or ())]
    yes = next((x for x in labels if x.lower().startswith("yes")), None)
    said = str(rec.get("answer") or "").strip()
    if yes is None:
        return said.lower() in ("yes", "yeah", "yep", "ok", "okay", "sure")
    try:
        return decisions.understand(rec, said)[0] == yes or said == yes
    except Exception:                              # noqa: BLE001 - plain answer still counts
        return said.lower() in (yes.lower(), "yes", "yeah", "yep", "ok", "okay")


def _do_step5(run, item, name, kind, state, now, error):
    """Step 5: the other video model, after the client's Yes (or when no card was needed)."""
    target = step5_target(run, item)
    if target is None:
        return _do_last(run, item, name, kind, state, now, error)
    limit = (_row(_catalogs(), "video", target["model"]) or {}).get("max_reference_images")
    if target["model"] == VIDEO_OTHER and not (type(limit) is int and limit > 0):    # as video_h3.py
        return _do_last(run, item, name, kind, state, now, error,
                        why="the model list does not say how many pictures the other maker takes")
    root = _root_of(item, name)
    did = _decision_id(item, name)
    rec = run.decisions.get(did)
    if rec is None:
        try:
            decisions.ask(run, did, kind="problem", parts=_step5_card(target),
                          options=["Yes", "No"], recommended="Yes")
        except Exception as why:                   # noqa: BLE001 - a card that cannot open waits
            print("ladder: step 5 card: %r" % (why,), file=sys.stderr)
            return False
        rec = run.decisions.get(did)
    if rec is None or rec.get("status") == "open":
        state = dict(state, step=4, decision=did, root=root)
        run.note(name, ladder=state)
        return False
    state = dict(state, decision=None, step=5, root=root)
    if not _yes_answer(rec):
        return _do_last(run, item, name, kind, state, now, error, why="client said No to step 5")
    request = copy.deepcopy(item.get("request") or {})
    request["model"] = target["model"]
    inp = request.setdefault("input", {})
    inp["resolution"] = target["resolution"]
    total = _length_s(item)
    if target["model"].startswith("minimax-h3/"):
        for key in ("reference_image_urls", "image_urls"):
            if isinstance(inp.get(key), list) and len(inp[key]) > limit:
                sent = inp[key]
                pics = item.get("reference_pictures") or []
                labels = _sent_labels(pics, sent) or [_label(p) for p in pics]
                at = _END_OF_RE.search(inp.get("prompt") or "")
                keeps_end = bool(at and int(at.group(1)) <= limit)
                kept = list(range(limit))
                if isinstance(inp.get("prompt"), str):
                    inp["prompt"] = _cut_prompt(inp["prompt"], labels,
                                                 {n + 1: n + 1 for n in kept}, keeps_end)
                inp[key] = sent[:limit]
    lengths = _pieces_for_length(total, target["max_s"])
    pieces = [(length, _with_length(request, length) if length else copy.deepcopy(request))
              for length in lengths]
    note = {"resolution": target["resolution"], "step5": True,
            "round": int(state.get("round") or 0)}
    if len(pieces) > 1:
        ids = _spawn_pieces(run, item, name, pieces, state, 5, catalogs_note={"road": target["model"]})
        state = dict(state, root=root, step=5)
        run.note(name, request=pieces[0][1], ladder=state, road=target["model"])
        run.log("ladder", item=name, step=5, action="other_model", pieces=ids,
                lengths=[round(x, 3) for x in lengths], model=target["model"],
                resolution=target["resolution"], failed=error, round=int(state.get("round") or 0))
        run.move(name, "ready", ladder=state, road=target["model"], error=None,
                 **({"duration_s": round(lengths[0], 3)} if "duration_s" in item else {}))
        return True
    state = dict(state, root=root)
    run.log("ladder", item=name, step=5, action="other_model", model=target["model"],
            resolution=target["resolution"], failed=error, round=int(state.get("round") or 0))
    run.move(name, "ready", request=pieces[0][1], ladder=state, road=target["model"],
             error=None, **note)
    return True


def _do_last(run, item, name, kind, state, now, error, why=None):
    """Last row: repair leaves the first video and notes the operator; others wait 15 minutes."""
    if kind == "repair":
        state = dict(state, step="last", stopped=True, operator_note=(
            "Lip-sync repair left after every step: the first video stays for this line."))
        run.log("ladder", item=name, step="last", action="operator_note",
                note=state["operator_note"], failed=error, round=int(state.get("round") or 0))
        run.note(name, ladder=state, operator_note=state["operator_note"], counted=False)
        return False
    state = dict(state, step="last", wait_until=round(now + RESTART_S, 6),
                 root=_root_of(item, name))
    run.log("ladder", item=name, step="last", action="wait", seconds=RESTART_S,
            failed=error, why=why or "every step failed", round=int(state.get("round") or 0))
    run.note(name, ladder=state)
    return True


# ── one retry item's turn ───────────────────────────────────────────────────

def _retry(run, item, name, kind, state, now, error):
    rewrite_id = state.get("rewrite")
    if rewrite_id:
        rw = run.items.get(rewrite_id)
        if rw is None:
            state = dict(state)
            state.pop("rewrite", None)
            run.note(name, ladder=state)
        elif rw.get("status") in ("landed", "checked", "done") and rw.get("file"):
            try:
                words = Path(rw["file"]).read_text(encoding="utf-8")
            except OSError as why:
                run.log("ladder", item=name, step=2, action="rewrite_unreadable", why=repr(why))
                return False
            _apply_rewrite(run, item, kind, words, state)
            fresh = dict(run.items[name].get("ladder") or {})
            fresh.pop("rewrite", None)
            run.log("ladder", item=name, step=2, action="rewritten", model=(
                run.items[name].get("request") or {}).get("model"))
            run.move(name, "ready", error=None, ladder=fresh)
            return True
        else:
            return False

    wait_until = state.get("wait_until")
    if wait_until:
        if now < wait_until:
            return False
        state = dict(state)
        state.pop("wait_until", None)
        state["round"] = int(state.get("round") or 0) + 1
        state["step"], state["same"] = 1, SAME_AGAIN      # next is step 2
        run.log("ladder", item=name, action="restart", step=2,
                round=state["round"], after_s=RESTART_S)
        run.note(name, ladder=state)

    did = state.get("decision")
    if did:
        rec = run.decisions.get(did)
        if rec is None or rec.get("status") == "open":
            return False
        state = dict(state, decision=None)
        run.note(name, ladder=state)
        return _do_step5(run, item, name, kind, state, now, error or "")

    has5 = (kind == "clip" and step5_target(run, item) is not None)
    step, state = _next_step(kind, state, has5)
    state = dict(state)
    root = _root_of(item, name)
    state["root"] = root
    request = item.get("request")

    if step == 1:
        state.update(step=1, same=int(state.get("same") or 0) + 1)
        run.log("ladder", item=name, step=1, action="same", attempt=state["same"],
                model=(request or {}).get("model"), failed=error, round=int(state.get("round") or 0))
        run.move(name, "ready", error=None, ladder=state)
        return True

    if step == 2:
        if kind == "voice":
            req, removed = _strip_feeling(request)
            state["step"] = 2
            run.log("ladder", item=name, step=2, action="feeling_removed", removed=removed,
                    model=(req or {}).get("model"), failed=error, round=int(state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=state)
            return True
        if kind == "repair":
            req, used = _face_for_still(run, item, request)
            state["step"] = 2
            run.log("ladder", item=name, step=2, action="face_for_still", picture=used,
                    model=(req or {}).get("model"), failed=error, round=int(state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=state)
            return True
        if _writer_road(run) is None:
            req = _plain_rewrite(kind, request, error or "")
            state["step"] = 2
            run.log("ladder", item=name, step=2, action="rewrite_plain", reason="no writer road",
                    model=req.get("model"), failed=error, round=int(state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=state)
            return True
        return _queue_rewrite(run, item, name, kind, state, error or "")

    if step == 3:
        if kind == "clip":
            req, kept = _smaller_pictures(run, item, request)
            state["step"] = 3
            run.log("ladder", item=name, step=3, action="smaller_pictures", kept=kept,
                    model=(req or {}).get("model"), failed=error, round=int(state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=state)
            return True
        if kind == "picture":
            target = _picture_other(run, item, _catalogs())
            if target is None:
                return _do_last(run, item, name, kind, dict(state, step=3), now, error,
                                why="no other picture maker in the list")
            req = copy.deepcopy(request or {})
            req["model"] = target
            state["step"] = 3
            run.log("ladder", item=name, step=3, action="other_picture_maker", model=target,
                    failed=error, round=int(state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=state, road=target)
            return True
        if kind == "sound":
            was, target = _suno_other(run, item, _catalogs())
            step_state = dict(state, step=3)
            if target is None:
                return _do_last(run, item, name, kind, step_state, now, error,
                                why="no other Suno version in the list")
            req = copy.deepcopy(request or {})
            inp = req.setdefault("input", {})
            if inp.get("model") == was:
                inp["model"] = target
            else:
                req["model"] = target
            run.log("ladder", item=name, step=3, action="other_song_version",
                    model=target, was=was, failed=error, round=int(step_state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=step_state, road=target)
            return True
        if kind == "voice":
            req, was, nxt = _next_voice(run, item, request)
            step_state = dict(state, step=3)
            if nxt is None:
                return _do_last(run, item, name, kind, step_state, now, error,
                                why="no next voice in the list")
            run.log("ladder", item=name, step=3, action="next_voice", voice=nxt, was=was,
                    model=(req or {}).get("model"), failed=error,
                    round=int(step_state.get("round") or 0))
            run.move(name, "ready", request=req, error=None, ladder=step_state)
            return True
        if kind == "repair":
            total = _length_s(item)
            if not total:
                return _do_last(run, item, name, kind, dict(state, step=3), now, error,
                                why="no line length to cut")
            return _split_clip(run, item, name, state, request, total, 3, error)

    if step == 4:
        total = _length_s(item)
        if not total:
            return _do_last(run, item, name, kind, dict(state, step=3), now, error,
                            why="no piece length to split")
        return _split_clip(run, item, name, state, request, total, 4, error)

    if step == 5:
        return _do_step5(run, item, name, kind, state, now, error)

    return _do_last(run, item, name, kind, state, now, error)


def _face_for_still(run, item, request):
    """Step 2 for a repair: send with the face picture in place of the still."""
    req = copy.deepcopy(request or {})
    inp = req.setdefault("input", {})
    face = item.get("face_picture") or item.get("face")
    if face is None:
        for other in run.items.values():
            if other.get("kind") == "picture" and str(other.get("id", "")).startswith("face-"):
                face = other.get("file") or other.get("id")
                break
    used = None
    for key in ("image_url", "image", "picture", "still", "reference_image_url"):
        if key in inp:
            inp[key] = {"file": face} if (face and isinstance(inp[key], dict)
                                          and "file" in inp[key]) else face
            used = face
            break
    if used is None:
        inp["image_url"] = face
        used = face
    return req, used


# ── twins on a sent item (R-KIE-7) ──────────────────────────────────────────

def _jobs(item):
    jobs = item.get("jobs") or []
    if not jobs:
        return []
    first = max((n for n, job in enumerate(jobs) if not job.get("twin")), default=0)
    return jobs[first:]


def _ask_money(run, did, ask):
    try:
        decisions.ask(run, did, kind="money", ask=ask, options=["Yes", "No"])
    except Exception as why:                       # noqa: BLE001 - no card, no twin
        print("ladder: money card: %r" % (why,), file=sys.stderr)
        return None
    return did


def _money_verdict(run, item, name):
    """('ok'|'wait'|'declined', decision id). A twin that would pass the limit asks first."""
    did = "twin-" + re.sub(r"[^a-z0-9-]", "-", name.lower())[:32]
    rec = run.decisions.get(did)
    if rec:
        if rec.get("status") == "open":
            return "wait", did
        return ("ok", did) if _yes_answer(rec) else ("declined", did)
    limit = spend_limit_usd(run)
    if limit is None:
        return "ok", None
    spent = spent_usd(run)
    price = twin_price_usd(run, item)
    if spent is not None and price is not None and spent + price <= limit + 1e-9:
        return "ok", None
    if spent is not None and price is not None:
        ask = _parts("ladder-twin-money", price="$%.2f" % price)[0]
    else:
        ask = _parts("ladder-twin-money-no-price")[0]
    made = _ask_money(run, did, ask)
    return ("wait", made) if made else ("wait", None)


def _twin_request(run, item):
    """The same request with fresh upload links; None while a file link is missing."""
    links, missing = item.get("links") or {}, []

    def link(file):
        found = links.get(file)
        if found and 0 <= run.clock() - found["at"] < sender.LINK_GOOD_S:
            return found["url"]
        missing.append(file)
        return None

    filled = sender._fill(item.get("request") or {}, link)
    return None if missing else filled


def _twin_job(run, name, slow):
    key = (str(run.folder), name)
    try:
        item = run.items.get(name)
        if not item or item["status"] != "sent":
            return
        jobs = _jobs(item)
        if not jobs or len(jobs) > 1:
            return
        first = jobs[0]
        api = sender.Sender(sleep=SLEEP)
        saved = api._ask(run, "cmd_save", first["task_id"], str(run.folder / "made" / name))
        if saved.get("saved_paths"):
            if run.items[name]["status"] == "sent":
                run.land(name, file=saved["saved_paths"][0], files=saved["saved_paths"],
                         cost=(run.items[name].get("cost") or 0)
                         + (saved.get("credits_consumed") or 0))
            return
        err, raw = saved.get("error") or {}, (saved.get("data") or {}).get("state_raw")
        if err.get("code") in sender.NOT_NOW:
            run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S,
                     twin_error="%s: %s" % (err.get("code"), err.get("msg")))
            return
        if raw in ("fail", "success"):
            err = err or {"code": "no_file", "msg": "the job is done and made no file"}
            if run.items[name]["status"] == "sent":
                run.move(name, "retry", error="%s: %s" % (err.get("code"), err.get("msg")),
                         send_again_at=None)
                run.log("ladder", item=name, action="first_failed", task_id=first["task_id"],
                        failed="%s: %s" % (err.get("code"), err.get("msg")))
            return
        if saved.get("state") == "fail":           # the status could not be read: try again
            run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S,
                     twin_error="%s: %s" % (err.get("code"), err.get("msg")))
            return
        verdict, did = _money_verdict(run, item, name)
        if verdict == "wait":
            if did:
                run.note(name, twin_money=did)
            else:
                run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S)
            return
        if verdict == "declined":
            run.note(name, twin_declined=True, twin_money=did)
            return
        request = _twin_request(run, item)
        if request is None:
            run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S)
            return
        gate = api._ask(run, "check", request)
        if gate.get("state") != "validated":
            err = gate.get("error") or {"code": gate.get("state") or "bad_request",
                                        "msg": "the twin request was refused"}
            run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S,
                     twin_error="%s: %s" % (err.get("code"), err.get("msg")))
            return
        slot = api._ask(run, "slot")
        if slot.get("state") == "fail":
            err = slot.get("error") or {"code": "no_slot", "msg": "no slot"}
            run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S,
                     twin_error="%s: %s" % (err.get("code"), err.get("msg")))
            return
        got = api._ask(run, "cmd_submit", request)
        if got.get("state") == "queued" and got.get("task_id"):
            task = got["task_id"]
            fresh = run.items.get(name)
            if fresh and task not in {j["task_id"] for j in fresh.get("jobs") or ()}:
                run.note(name, job={"task_id": task, "twin": True, "sent_at": run.clock()})
            run.log("ladder", item=name, action="twin", task_id=task,
                    model=request.get("model"), slow_after_s=slow)
            return
        err = got.get("error") or {"code": got.get("state") or "no_answer", "msg": "no task id"}
        run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S,
                 twin_error="%s: %s" % (err.get("code"), err.get("msg")))
    except Exception as why:                       # noqa: BLE001 - one bad twin never stops the run
        print("ladder: twin %s: %r" % (name, why), file=sys.stderr)
        try:
            run.note(name, twin_try_after=run.clock() + TWIN_RETRY_S, twin_error=repr(why))
        except Exception:                          # noqa: BLE001 - the ledger said its last
            pass
    finally:
        with _lock:
            _busy.discard(key)


def _start_twin(run, name, slow):
    key = (str(run.folder), name)
    with _lock:
        if key in _busy:
            return False
        _busy.add(key)
    thread = threading.Thread(target=_twin_job, args=(run, name, slow), name="ladder-twin",
                              daemon=True)
    try:
        thread.start()
    except RuntimeError:                           # no room for one more thread: try again later
        with _lock:
            _busy.discard(key)
        return False
    return True


def _sent(run, item, name, kind, slow, now):
    jobs = _jobs(item)
    if not jobs:
        return False
    first = jobs[0]
    twins = [j for j in jobs if j.get("twin")]
    sent_at = float(first.get("sent_at") or item.get("since") or now)
    age = now - sent_at
    if not twins:
        if age < slow:
            return False
        if item.get("twin_declined"):
            if age >= TWIN_WAIT_FACTOR * slow:
                return _drop_pair(run, item, name, jobs, slow, now)
            return False
        money = (item.get("twin_money") and
                 (run.decisions.get(item["twin_money"]) or {}).get("status") == "open")
        if money or now < float(item.get("twin_try_after") or 0):
            return False
        _start_twin(run, name, slow)
        return True
    if age >= TWIN_WAIT_FACTOR * slow:
        return _drop_pair(run, item, name, jobs, slow, now)
    return False


def _drop_pair(run, item, name, jobs, slow, now):
    """Neither lands in twice the slow limit: both dropped, the item goes to the ladder."""
    tasks = [j["task_id"] for j in jobs]
    if run.items[name]["status"] == "sent":
        run.log("ladder", item=name, action="drop_both", tasks=tasks,
                wait_s=TWIN_WAIT_FACTOR * slow, slow_after_s=slow)
        run.move(name, "retry", send_again_at=None,
                 error="too slow: neither copy landed in %g seconds" % (TWIN_WAIT_FACTOR * slow))
        return True
    return False


# ── the engine's turn ───────────────────────────────────────────────────────

def _is_waiting(run, state, now):
    """True while this item waits on the ladder's own clock, a rewrite, or the client's answer."""
    if state.get("wait_until") and now < float(state["wait_until"]):
        return True
    rid = state.get("rewrite")
    if rid:
        rw = run.items.get(rid)
        if rw is None or not (rw.get("file") and rw.get("status") in ("landed", "checked", "done")):
            return True
    did = state.get("decision")
    if did:
        rec = run.decisions.get(did)
        if rec is None or rec.get("status") == "open":
            return True
    return False


def work(run):
    """One turn of the ladder and the twin. True while something was started, moved or waits."""
    now, touched, waiting = run.clock(), False, False
    for name, item in list(run.items.items()):
        kind = ladder_kind(item)
        if kind is None:
            continue
        state = dict(item.get("ladder") or {})
        try:
            if item.get("status") == "retry" and not item.get("send_again_at"):
                if state.get("stopped"):
                    continue
                if _is_waiting(run, state, now):
                    waiting = True
                    continue
                touched = _retry(run, item, name, kind, state, now, item.get("error")) or touched
            elif item.get("status") == "sent":
                slow = twin_after_s(run, kind)
                if slow is not None:
                    touched = _sent(run, item, name, kind, slow, now) or touched
        except Exception as why:                   # noqa: BLE001 - one item never stops the run
            print("ladder: %s: %r" % (name, why), file=sys.stderr)
    return touched or waiting
