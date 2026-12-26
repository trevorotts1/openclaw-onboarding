#!/usr/bin/env python3
"""The new interview card (U17): 16 questions plus 2 that only show when needed.

One file holds every question: ``mini-app/ui/questions.json``. The mini app
reads that file from its service (``/questions.json``) and this card reads the
same file, so the two can never ask different words. There is no second
question list in this module.

What this module adds to the data file:
  * the path: the 16 main questions in four parts, plus Permission (when
    question 6 or 7 needs it) and Where will it run (when question 11 is Tall
    or Both);
  * the recommended answer for every choice, stored as data or worked out from
    an earlier answer (length, page, mood guess, character);
  * plain replies: "recommended" takes the recommended answer on a choice, and
    on the three questions with no recommended answer it gets one kind line
    and exit code 2;
  * the count: "Question 7 of 16", and "of 17" or "of 18" from the moment an
    extra question is known - it never goes down;
  * "Which tools?" under question 14: the video maker, writing helper and
    picture maker this computer can use, the own-plan pick only on a computer
    where a complete own-plan entry is set up (one more number in the chat),
    and the one OpenRouter tip on OpenClaw without OpenRouter;
  * the quick test switch under question 14: one switch, off by default, with
    two sizes (15 or 30 seconds), never a new question;
  * the page's details in chat, one reply at a time and each skippable with
    one plain reply: the story words (question 6), a name and a few words
    for each person (question 8), a voice for each person of a TV drama
    (question 13) and the quick test yes or no (question 14). They are
    stored on the answer they belong to and sent in the page's shape;
  * "Not yet" on Permission saves the order and starts nothing until a later
    "yes";
  * the money part of question 16: only the client's own amount is ever stored.

``factory.py card`` and ``factory.py answer`` run a client's chat through
``conversation`` one reply at a time; ``intake_preflight/card_session_cli.py``
keeps the answers between replies and picks which card a chat gets.

Stdlib only. No network, no key, no paid call.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

KIND_REPLY = "This one needs your words. One sentence is enough."
UNCAUGHT_REPLY = "Sorry, I did not catch that. Tap one, or say recommended."
MONEY_REPLY = ("This one is about money, so only you can say. Type the most we may "
               "spend, like $25.")
RECAP_REPLY = ("Sorry, I did not catch that. Say lock it in to start, or send the "
               "number of a line to change it.")
LOCKED_IN = "Locked in. I am starting now."
LOCK_WORDS = ("lock it in", "lock in", "yes", "start", "go ahead", "go", "ok")
PICK_WORDS = ("recommended", "recommend", "rec")
MAX_TYPED_ANSWER_CHARS = 2000
#: The page keeps a detailed answer up to this many letters (studio.js LONGEST).
LONGEST_DETAILED_CHARS = 20000

_SKILL = Path(__file__).resolve().parents[4]
DEFAULT_QUESTIONS = _SKILL / "mini-app" / "ui" / "questions.json"
DEFAULT_VIDEO_LIST = _SKILL.parent / "67-kie-video" / "models.json"


def load_questions(path=None):
    """The one questions file, as a dict."""
    where = path or os.environ.get("DS_QUESTIONS_FILE") or DEFAULT_QUESTIONS
    with open(str(where), encoding="utf-8") as fh:
        return json.load(fh)


def _address_in(text):
    """The first token in ``text`` that looks like a web address, or None."""
    for token in re.split(r"[\s,;]+", text or ""):
        word = token.strip("()[]<>\"'")
        if not word or "." not in word or not any(c.isalpha() for c in word):
            continue
        try:
            parts = urlsplit(word if "://" in word else "//" + word)
        except ValueError:
            continue
        host = parts.hostname or ""
        last = host.rsplit(".", 1)[-1]
        if "." in host and last.isalpha() and len(last) >= 2 and all(host.split(".")):
            return word
    return None


def _how_to_answer(item):
    """R-INT-8: the one help line for a reply that does not fit this question."""
    if item.get("kind") == "text":
        return KIND_REPLY
    if item.get("kind") == "two-part":
        return MONEY_REPLY
    if item.get("no_recommended_answer"):
        return "Sorry, I did not catch that. Tap one."
    return UNCAUGHT_REPLY


def _words(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", (text or "").lower())


def _has_hint(text, hints):
    low = " " + " ".join(_words(text)) + " "
    return any(" %s " % h.strip().lower() in low for h in hints)


def _nonempty(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0
    return True


def _is_link(value):
    return isinstance(value, str) and value.strip().startswith(("http://", "https://"))


def _load_list(profile):
    """Skill 67's model list named by a profile, or the shipped one, without its damaged
    rows; None when it cannot be read."""
    where = (profile or {}).get("models_list") or DEFAULT_VIDEO_LIST
    try:
        with open(str(where), encoding="utf-8") as fh:
            doc = json.load(fh)
        return dict(doc, models=[row for row in doc["models"] if isinstance(row, dict)])
    except (OSError, ValueError, TypeError, KeyError):
        return None


def own_plan_problems(entry):
    """R-REG-4 facts and links an own-plan entry still lacks (U50's rule)."""
    facts = ("model_id", "longest_clip", "sizes", "prompt_limit",
             "picture_inputs", "sound_inputs", "price_or_plan_rule")

    def held(fact):
        if fact == "model_id":
            return _nonempty(entry.get("canonical_model_id"))
        if fact == "longest_clip":
            return _nonempty(entry.get("duration_window_seconds"))
        if fact == "sizes":
            return isinstance(entry.get("resolutions"), list) and len(entry["resolutions"]) > 0
        if fact == "prompt_limit":
            cap = entry.get("vendor_hard_cap_chars")
            return isinstance(cap, int) and not isinstance(cap, bool) and cap > 0
        if fact == "picture_inputs":
            n = entry.get("max_reference_images")
            return isinstance(n, int) and not isinstance(n, bool) and n >= 0
        if fact == "sound_inputs":
            n = entry.get("max_reference_audios")
            return (isinstance(n, int) and not isinstance(n, bool) and n >= 0
                    and not (entry.get("native_audio") is None or entry.get("native_audio") == ""))
        pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
        rows = pricing.get("usd_per_second")
        priced = isinstance(rows, dict) and any(
            isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
            for v in rows.values())
        plan = entry.get("plan_rule") if isinstance(entry.get("plan_rule"), dict) else {}
        ruled = any(isinstance(plan.get(k), str) and plan.get(k).strip()
                    for k in ("agent_plan", "token_plan"))
        return priced or ruled

    sources = entry.get("sources") if isinstance(entry.get("sources"), dict) else {}
    return [f for f in facts if not (held(f) and _is_link(sources.get(f)))]


def ultra_priced(profile):
    """R-VID-6: may Ultra be picked? The engine's video_happywan is the one judge: a price above
    zero, with the link it came from, at a size that Ultra is made at."""
    profile = profile or {}
    if "ultra_priced" in profile:
        return bool(profile["ultra_priced"])
    doc = _load_list(profile)
    if not doc:
        return False
    row = next((m for m in doc.get("models", [])
                if m.get("canonical_model_id") == "happywan/video-prime"), None)
    if row is None:
        return False
    try:
        from engine import video_happywan                      # it reads this file too
    except ImportError:                                        # no engine here, so no Ultra either
        return False
    return video_happywan._ultra_size(row) is not None


def own_plan_available(profile):
    """R-INT-10 / R-REG-4: the own-plan choice shows only with a complete entry."""
    profile = profile or {}
    if "own_plan_ready" in profile:
        return bool(profile["own_plan_ready"])
    doc = _load_list(profile)
    if not doc:
        return False
    entry = next((m for m in doc.get("models", []) if m.get("own_plan") is True), None)
    return entry is not None and not own_plan_problems(entry)


class Questionnaire:
    """The new questions file, read into the path, recommendations and tools."""

    def __init__(self, data, profile=None):
        self.data = data
        self.profile = dict(profile or {})
        self.questions = list(data.get("questions") or [])
        self.by_id = {q["id"]: q for q in self.questions}

    # ---- the path ---------------------------------------------------------
    def _answer_n(self, answers, qid):
        a = answers.get(qid) if isinstance(answers, dict) else None
        if isinstance(a, dict):
            return a.get("n")
        return a if isinstance(a, int) else None

    def video_kind(self, answers):
        return "tv" if self._answer_n(answers, "video_kind") == 2 else "music"

    def _cond(self, cond, answers):
        n = self._answer_n(answers, cond.get("question"))
        if n is None:
            return False
        return n in [int(x) for x in cond.get("in", [])]

    def needed(self, q, answers):
        rule = q.get("shows_when") or {}
        if not rule:
            return True
        if "any" in rule:
            return any(self._cond(c, answers) for c in rule["any"])
        if "all" in rule:
            return all(self._cond(c, answers) for c in rule["all"])
        return self._cond(rule, answers)

    def path(self, answers=None):
        """The questions shown for the answers so far, in order.

        The two extras sit where they belong: Permission right after question 7
        (who stars), Where right after question 11 (shape). Both are already in
        the count the moment their answer is known.
        """
        answers = answers or {}
        out = []
        for q in self.questions:
            if q.get("extra"):
                continue
            out.append(q)
            if q["id"] == "who_stars":
                perm = self.by_id.get("permission")
                if perm is not None and self.needed(perm, answers):
                    out.append(perm)
            if q["id"] == "shape":
                where = self.by_id.get("where")
                if where is not None and self.needed(where, answers):
                    out.append(where)
        return out

    def total(self, answers=None):
        return len(self.path(answers or {}))

    def step_number(self, qid, answers=None):
        ids = [q["id"] for q in self.path(answers or {})]
        return ids.index(qid) + 1 if qid in ids else None

    def progress_line(self, qid, answers=None):
        return "Question %d of %d" % (self.step_number(qid, answers), self.total(answers))

    # ---- the question's own words for this path --------------------------
    def question_text(self, q, answers):
        if q["id"] in ("sound", "voice") and self.video_kind(answers) == "tv":
            return q.get("variants", {}).get("tv", {}).get("question", q["question"])
        return q["question"]

    def options_for(self, q, answers):
        opts = list(q.get("options") or [])
        if q["id"] in ("sound", "voice") and self.video_kind(answers) == "tv":
            opts = list(q.get("variants", {}).get("tv", {}).get("options") or [])
        elif q.get("show_all"):          # the mini app's numbers: all of them, one list
            opts = list(q["show_all"]["options"])
        if q["id"] == "quality" and not ultra_priced(self.profile):
            opts = [o for o in opts if o.get("requires_price") != "ultra"]
        return opts

    # ---- recommended answers ---------------------------------------------
    def _static_option(self, opts, q):
        for n, o in enumerate(opts, 1):
            if o.get("recommended"):
                return {"n": n, "text": o["text"]}
        return None

    def _page(self, context):
        return (context or {}).get("page") or {}

    def has_link(self, answers):
        """Has the client pasted a page link yet (question 2 or question 3)?"""
        offer = answers.get("offer") or {}
        if offer.get("address") or _address_in(offer.get("text", "")):
            return True
        link = answers.get("link") or {}
        text = link.get("text", "") if isinstance(link, dict) else str(link or "")
        return bool(_address_in(text))

    def _page_action(self, q, opts, context):
        page = self._page(context)
        action = page.get("action")
        if action is not None:
            if isinstance(action, int):
                return action if 1 <= action <= len(opts) else None
            low = str(action).strip().lower()
            for n, o in enumerate(opts, 1):
                if low == o["text"].lower() or low in o["text"].lower():
                    return n
        if page.get("has_price"):
            for n, o in enumerate(opts, 1):
                if o["text"].lower() == "buy now":
                    return n
        return None

    def chosen_length_s(self, answers):
        a = answers.get("length") if isinstance(answers, dict) else None
        if isinstance(a, dict):
            if isinstance(a.get("seconds"), int):
                return a["seconds"]
            n = a.get("n")
            q = self.by_id.get("length")
            opts = q.get("options") or [] if q else []
            if isinstance(n, int) and 1 <= n <= len(opts):
                return opts[n - 1].get("seconds")
        return None

    def recommended_answer(self, q, answers, context=None):
        """The recommended answer as {"n", "text"} (or {"text"} for typed), or None."""
        answers = answers or {}
        context = context or {}
        qid = q["id"]
        kind = q.get("kind")
        opts = self.options_for(q, answers)

        if kind == "two-part":
            items = [o["text"] for o in opts if o.get("recommended")]
            # No amount is ever picked for the client (money waits for their own words).
            return {"n": 1, "text": "As shown. We will ask you before we spend.",
                    "value": {"items": items, "spend": None}}

        if qid == "link":
            offer = answers.get("offer") or {}
            text = offer.get("address") or _address_in(offer.get("text", ""))
            return {"text": text or q.get("fallback_recommendation") or "nothing yet"}

        if qid == "audience":
            page = self._page(context)
            if page.get("audience") and self.has_link(answers):
                return {"text": page["audience"]}
            return None

        if qid == "action":
            n = self._page_action(q, opts, context) if self.has_link(answers) else None
            if n is None:
                n = 1
            return {"n": n, "text": opts[n - 1]["text"]}

        if qid == "shape":
            seconds = self.chosen_length_s(answers)
            table = q.get("recommended_by_length_s") or {}
            n = table.get(str(seconds)) if seconds is not None else None
            if not n:
                static = self._static_option(opts, q)
                n = static["n"] if static else 1
            return {"n": n, "text": opts[n - 1]["text"]}

        if qid == "sound":
            guess = context.get("mood_guess")
            if isinstance(guess, int) and 1 <= guess <= len(opts):
                return {"n": guess, "text": opts[guess - 1]["text"]}
            if isinstance(guess, str) and guess.strip():
                low = guess.strip().lower()
                for n, o in enumerate(opts, 1):
                    if o["text"].lower() == low or low in o["text"].lower():
                        return {"n": n, "text": o["text"]}
            fallback = (q.get("recommended_fallback") or {}).get(self.video_kind(answers))
            if fallback and 1 <= fallback <= len(opts):
                return {"n": fallback, "text": opts[fallback - 1]["text"]}
            return self._static_option(opts, q)

        if qid == "voice":
            if self.video_kind(answers) == "music":
                chosen = answers.get("characters") or {}
                rows = chosen.get("rows") if isinstance(chosen, dict) else None
                first = ""
                if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                    first = " ".join(str(rows[0].get(k, "")) for k in ("name", "about"))
                hints = q.get("character_hints") or {}
                woman = _has_hint(first, hints.get("woman") or [])
                man = _has_hint(first, hints.get("man") or [])
                if woman and man:
                    return {"n": 3, "text": opts[2]["text"]}
                if woman:
                    return {"n": 1, "text": opts[0]["text"]}
                if man:
                    return {"n": 2, "text": opts[1]["text"]}
            fallback = (q.get("recommended_fallback") or {}).get(self.video_kind(answers), 1)
            return {"n": fallback, "text": opts[fallback - 1]["text"]}

        if kind in ("choice", "upload"):
            if qid == "permission":
                return None
            return self._static_option(opts, q)
        return None

    def recommended_option(self, q, answers, context=None):
        ans = self.recommended_answer(q, answers, context)
        return ans.get("n") if ans else None

    # ---- replies ----------------------------------------------------------
    def parse(self, q, reply, answers, context=None, quick_test=None):
        """One reply -> an answer dict, {"error": ...}, or None (not caught)."""
        raw = (reply or "").strip()
        low = raw.lower()
        qid = q["id"]
        kind = q.get("kind")
        opts = self.options_for(q, answers)

        if qid == "permission":
            if low in PICK_WORDS:
                return {"error": KIND_REPLY, "code": "NEEDS_WORDS", "exit": 2, "id": qid}
            if low in ("yes", "y", "1"):
                return {"n": 1, "text": opts[0]["text"], "value": "yes", "id": qid}
            if low in ("not yet", "not_yet", "no", "n", "2"):
                return {"n": 2, "text": opts[1]["text"], "value": "not_yet", "id": qid}
            return None

        if kind == "two-part":
            rec = self.recommended_answer(q, answers, context)
            amount = re.fullmatch(r"\$?\s*(\d{1,6}(?:\.\d{1,2})?)", low.replace(",", ""))
            if amount and float(amount.group(1)) > 0:
                spend = float(amount.group(1))
                return {"n": 1, "text": "As shown. The most we may spend: $%.2f" % spend,
                        "value": dict(rec["value"], spend=spend), "id": qid}
            if low in PICK_WORDS or low in LOCK_WORDS:
                return {"n": 1, "text": rec["text"], "value": rec["value"], "id": qid}
            return None

        if low in PICK_WORDS:
            rec = self.recommended_answer(q, answers, context)
            if rec is None:
                return {"error": KIND_REPLY, "code": "NEEDS_WORDS", "exit": 2, "id": qid}
            if kind in ("choice", "upload"):
                ans = {"n": rec["n"], "text": rec["text"], "value": rec["text"], "id": qid}
                if qid == "length":
                    ans["seconds"] = opts[rec["n"] - 1].get("seconds")
                if qid == "quality":
                    on = quick_test in (15, 30)
                    ans["quick_test"] = {"on": on, "seconds": int(quick_test) if on else None}
                return ans
            return {"n": 1, "text": rec["text"], "value": rec["text"], "id": qid}

        if kind in ("choice", "upload"):
            own = self.own_plan_pick(q)
            if own and low in (str(len(opts) + 1), own["text"].lower()):
                # kept as the mini app keeps it: a tool under the recommended quality
                return dict(self.parse(q, "recommended", answers, context, quick_test),
                            tools={"video_maker": own["id"]})
            n = None
            if low.isdigit() and 1 <= int(low) <= len(opts):
                n = int(low)
            else:
                for i, o in enumerate(opts, 1):
                    if low == o["text"].lower():
                        n = i
                        break
            if n is None:
                return None
            ans = {"n": n, "text": opts[n - 1]["text"], "value": opts[n - 1]["text"], "id": qid}
            if qid == "length":
                ans["seconds"] = opts[n - 1].get("seconds")
            if qid == "quality":
                on = quick_test in (15, 30)
                ans["quick_test"] = {"on": on, "seconds": int(quick_test) if on else None}
            return ans

        if kind == "text":
            if len(raw) < 2 or low in ("yes", "no", "ok", "y", "n") or len(raw) > MAX_TYPED_ANSWER_CHARS:
                return None
            ans = {"n": 1, "text": raw, "value": raw, "id": qid}
            if qid == "offer":
                addr = _address_in(raw)
                if addr:
                    ans["address"] = addr
            return ans
        return None

    # ---- the page's details, asked in chat -------------------------------
    # The mini app takes these on the same screen as their question; a chat
    # takes one reply at a time. Each one can be passed over with one plain
    # reply (the words for that are in the file, beside the question), and
    # then the same default counts as on the page: no story, blank rows,
    # the voice pick above for Person 1 and Voice 1 for the rest, no test.
    # What is given so far sits on the answer itself, so a chat that stops
    # and goes on later asks for nothing twice.
    def _people_count(self, answers):
        return self._answer_n(answers, "characters") or 2

    def detail_pending(self, answers):
        """The first detail still open, or None. Purely from the answers."""
        answers = answers or {}
        for item in self.path(answers):
            qid, ans = item["id"], answers.get(item["id"])
            if not isinstance(ans, dict):
                continue
            if (qid == "story_source" and (ans.get("n") or 0) > 1
                    and "story" not in ans and item.get("story_detail")):
                return {"id": "story_source:story", "qid": qid, "kind": "story",
                        "index": 0, "item": item}
            if qid == "characters" and item.get("rows_detail"):
                rows = ans.get("rows") if isinstance(ans.get("rows"), list) else []
                for k in range(ans.get("n") or 0):
                    row = rows[k] if k < len(rows) and isinstance(rows[k], dict) else {}
                    if "name" not in row:
                        return {"id": "characters:name-%d" % (k + 1), "qid": qid,
                                "kind": "row_name", "index": k, "item": item}
                    if "about" not in row:
                        return {"id": "characters:about-%d" % (k + 1), "qid": qid,
                                "kind": "row_about", "index": k, "item": item}
            if (qid == "voice" and self.video_kind(answers) == "tv"
                    and item.get("voices_detail")):
                voices = ans.get("voices") if isinstance(ans.get("voices"), list) else []
                if len(voices) < self._people_count(answers):
                    return {"id": "voice:voice-%d" % (len(voices) + 1), "qid": qid,
                            "kind": "voice", "index": len(voices), "item": item}
            if qid == "quality" and item.get("quick_test"):
                quick = ans.get("quick_test") or {}
                if quick.get("on") and quick.get("seconds") is None:
                    return {"id": "quality:quick-test-size", "qid": qid,
                            "kind": "quick_size", "index": 0, "item": item}
                if "quick_test_asked" not in ans:
                    return {"id": "quality:quick-test", "qid": qid, "kind": "quick_on",
                            "index": 0, "item": item}
        return None

    @staticmethod
    def _skip_words(holder):
        return [str(w).strip().lower() for w in (holder or {}).get("skip") or []]

    def take_detail(self, pending, reply, answers):
        """Keep one detail reply on its answer. None when kept, else the line
        to show instead (from the file). The client's words are kept as they
        stand, never read as a command for another question."""
        item, ans = pending["item"], answers[pending["qid"]]
        raw, low = (reply or "").strip(), (reply or "").strip().lower()
        kind = pending["kind"]
        if kind == "story":
            holder = item["story_detail"]
            value = "" if not raw or low in self._skip_words(holder) else raw
            trial = dict(ans, story=value)
            if len(_reply_line(item, trial)) > LONGEST_DETAILED_CHARS:
                return holder["too_long"]
            ans["story"] = value
            return None
        if kind in ("row_name", "row_about"):
            holder = item["rows_detail"]
            field = "name" if kind == "row_name" else "about"
            rows = ans.get("rows") if isinstance(ans.get("rows"), list) else []
            rows = [dict(r) if isinstance(r, dict) else {} for r in rows]
            rows += [{} for _ in range(max(0, (ans.get("n") or 0) - len(rows)))]
            value = "" if not raw or low in self._skip_words(holder) else raw
            trial_rows = [dict(r) for r in rows]
            trial_rows[pending["index"]][field] = value
            if len(_reply_line(item, dict(ans, rows=trial_rows))) > LONGEST_DETAILED_CHARS:
                return holder["too_long"]
            rows[pending["index"]][field] = value
            ans["rows"] = rows
            return None
        if kind == "voice":
            holder = item["voices_detail"]
            opts = self.options_for(item, answers)
            n = None
            if not raw or low in self._skip_words(holder):
                n = (ans.get("n") or 1) if pending["index"] == 0 else 1
            elif low.isdigit() and 1 <= int(low) <= len(opts):
                n = int(low)
            else:
                for i, o in enumerate(opts, 1):
                    if low == o["text"].lower():
                        n = i
                        break
            if n is None:
                return holder["help"]
            voices = ans.get("voices") if isinstance(ans.get("voices"), list) else []
            ans["voices"] = voices + [n]
            return None
        quick = item["quick_test"]
        if kind == "quick_on":
            if low in ("yes", "y", "1"):
                ans["quick_test"] = {"on": True, "seconds": None}
                return None
            if not raw or low in ("no", "n", "2") or low in self._skip_words(quick):
                ans["quick_test"] = {"on": False, "seconds": None}
                ans["quick_test_asked"] = True
                return None
            return quick["help"]
        sizes = quick.get("sizes") or []
        seconds = None
        if not raw or low in self._skip_words(quick) or low in PICK_WORDS:
            seconds = sizes[0]["seconds"] if sizes else None
        elif low.isdigit() and int(low) in [s["seconds"] for s in sizes]:
            seconds = int(low)
        elif low.isdigit() and 1 <= int(low) <= len(sizes):
            seconds = sizes[int(low) - 1]["seconds"]
        else:
            for s in sizes:
                if low == s["text"].lower():
                    seconds = s["seconds"]
                    break
        if seconds is None:
            return quick["help"]
        ans["quick_test"] = {"on": True, "seconds": seconds}
        ans["quick_test_asked"] = True
        return None

    # ---- photos from chat -------------------------------------------------
    def attach_photos(self, answers, upload_ids, box=None):
        """Put upload ids from pictures sent in chat into the photo box the card has open.

        The page keeps who_stars photos under the ids questions.json gives its two
        boxes (``product_photos``, ``star_photos``) and a character row's photo under
        ``rows[k]["photo"]``; this writes the same shape, so an order read from a chat
        matches one read from the page. ``box`` names the box: ``star``, ``product``
        or ``person-N``; when omitted it is the open box (the character detail being
        asked, the star box for choices 2 and 3, else the product box)."""
        ids = [str(one) for one in (upload_ids or ()) if str(one)]
        answers = copy.deepcopy(answers or {})
        if not ids:
            return answers
        who = self.by_id.get("who_stars") or {}
        up, star_up = who.get("upload") or {}, who.get("star_upload") or {}
        star_ns = list(star_up.get("shows_for_options") or [])
        star_now = self._answer_n(answers, "who_stars") in star_ns
        pend = self.detail_pending(answers)
        row = pend["index"] if pend and pend["kind"] in ("row_name", "row_about") else None
        kind, index = (str(box).strip().lower() if box not in (None, "") else ""), row
        if kind.startswith("person-"):
            if not kind[7:].isdigit() or int(kind[7:]) < 1:
                raise ValueError("photo box person-N needs a person's number")
            kind, index = "person", int(kind[7:]) - 1
        elif kind not in ("", "star", "product"):
            raise ValueError("photo box must be star, product or person-N")
        elif not kind:
            kind = "person" if row is not None else ("star" if star_now else "product")
        if kind == "person" and index == 0 and star_now:
            kind = "star"                     # Person 1 is the star: their photos are the star's
        if kind == "star":
            ans = answers.get("who_stars")
            if ans is None or not star_now:
                raise ValueError("The star photo box opens for choices 2 and 3 of Who stars in it.")
            self._keep_photos(ans, star_up, ids)
        elif kind == "product":
            ans = answers.get("who_stars")
            if ans is None:
                raise ValueError("Answer Who stars in it first, or give the photo with that answer.")
            self._keep_photos(ans, up, ids)
        else:
            ans = answers.get("characters")
            have = self._answer_n(answers, "characters") or 0
            if ans is None or index is None or index < 0 or index >= have:
                raise ValueError("There is no Person %d to add a photo to."
                                 % ((index or 0) + 1))
            if len(ids) > 1:
                raise ValueError("A person's photo box holds one picture.")
            rows = ans.get("rows") if isinstance(ans.get("rows"), list) else []
            rows = [dict(r) if isinstance(r, dict) else {} for r in rows]
            rows += [{} for _ in range(index + 1 - len(rows))]
            rows[index]["photo"] = ids[0]
            ans["rows"] = rows
        return answers

    @staticmethod
    def _keep_photos(ans, box, ids):
        have = list(ans.get(box["id"]) or [])
        most = box.get("max") or len(have) + len(ids)
        if len(have) + len(ids) > most:
            raise ValueError("This photo box holds %d pictures." % most)
        ans[box["id"]] = have + ids

    # ---- Which tools? -----------------------------------------------------
    def own_plan_pick(self, q):
        """The "Use my own plan" choice under question 14, or None where it may not be
        picked (T04-23)."""
        if q["id"] != "quality" or not own_plan_available(self.profile):
            return None
        return next((c for c in q["which_tools"]["video_maker"]["choices"]
                     if c.get("shown_when_own_plan")), None)

    def tip_applies(self, profile=None):
        profile = profile if profile is not None else self.profile
        if (profile or {}).get("runtime") != "openclaw":
            return False
        roads = profile.get("roads_answered")
        if roads is None:
            roads = []
        return "openrouter" not in [str(r).lower() for r in roads] and not profile.get("openrouter")

    def which_tools(self, profile=None, tip_shown=False):
        """R-INT-10: what this computer can use, in plain words. No stop in it."""
        profile = profile if profile is not None else self.profile
        profile = profile or {}
        wt = self.by_id["quality"]["which_tools"]
        vm = wt["video_maker"]
        video_choices = []
        for c in vm["choices"]:
            if c.get("shown_when_priced") and not ultra_priced(profile):
                continue
            if c.get("shown_when_own_plan") and not own_plan_available(profile):
                continue
            video_choices.append(dict(c))
        rec_vm = next((c["id"] for c in video_choices if c.get("recommended")), None)

        wh = wt["writing_helper"]
        roads = profile.get("roads_answered")
        roads = [] if roads is None else [str(r).lower() for r in roads]
        writing = [dict(wh["fastest"])] + [dict(r) for r in wh["roads"] if r["id"] in roads]

        pm = wt["picture_maker"]
        picture_choices = [dict(c) for c in pm["choices"]]

        tip = None
        if not tip_shown and self.tip_applies(profile):
            tip = dict(wh["openrouter_tip"])

        return {
            "label": wt.get("label", "Which tools?"),
            "video_maker": {"heading": vm.get("heading"), "choices": video_choices,
                            "recommended": rec_vm},
            "writing_helper": {"heading": wh.get("heading"), "choices": writing,
                               "recommended": "fastest"},
            "picture_maker": {"heading": pm.get("heading"), "choices": picture_choices,
                              "recommended": next((c["id"] for c in picture_choices
                                                   if c.get("recommended")), None)},
            "tip": tip,
            "note": wt.get("note", ""),
        }


def _reply_line(item, ans, people=None):
    """One answer as the mini app sends it (studio.js, cardReply): the pick,
    then its details as one JSON line, flattened the way the page flattens
    them, so an order from a chat reads exactly like one from the page."""
    if item.get("kind") == "text":
        return ans["text"]
    if item.get("kind") == "two-part":
        return ans["text"] + "\n" + json.dumps(ans["value"])
    more = {}
    story = str(ans.get("story") or "").strip()
    if item["id"] == "story_source" and story and (ans.get("n") or 0) > 1:
        more["story"] = story
    raw_rows = ans.get("rows") if isinstance(ans.get("rows"), list) else []
    rows = []
    for row in raw_rows[:(ans.get("n") or len(raw_rows))]:
        if not isinstance(row, dict):
            row = {}
        built = {"name": str(row.get("name") or "").strip(),
                 "about": str(row.get("about") or "").strip()}
        if row.get("photo"):
            built["photo"] = row["photo"]
        rows.append(built)
    if any(any(row.values()) for row in rows):
        more["rows"] = rows
    for box in (item.get("upload"), item.get("star_upload")):
        if box and ans.get(box["id"]):         # a photo box the chat filled (page shape)
            more[box["id"]] = list(ans[box["id"]])
    if ans.get("voices"):
        voices = list(ans["voices"])
        if people is not None:      # the page sends one voice per person, no more
            voices = voices[:people]
            while len(voices) < people:
                voices.append((ans.get("n") or 1) if not voices else 1)
        if voices:
            more["voices"] = voices
    quick = ans.get("quick_test") or {}
    if item["id"] == "quality" and quick.get("on"):
        more["quick_test"] = {"on": True, "seconds": quick.get("seconds")}
    if ans.get("tools"):
        more["tools"] = ans["tools"]
    details = "\n" + json.dumps(more) if more else ""
    return "%d. %s%s" % (ans["n"], ans["text"], details)


def _save_order(save_dir, q, status, answers):
    """Write the order to the save folder; nothing outside it is touched.

    ``replies`` and ``reply_ids`` have the shape of a mini app order, so whoever
    starts an order reads one shape from both places."""
    if not save_dir:
        return {"saved": False, "path": None, "status": status}
    folder = Path(save_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "order.json"
    asked = [x for x in q.path(answers) if x["id"] in answers]
    order = {
        "status": status,
        "format": q.data.get("format"),
        "version": q.data.get("version"),
        "replies": [_reply_line(x, answers[x["id"]], q._people_count(answers)) for x in asked],
        "reply_ids": [x["id"] for x in asked],
        "answers": [answers[x["id"]] for x in asked],
        "answers_by_id": answers,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(order, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return {"saved": True, "path": str(path), "status": status}


def _tip_line(tip):
    return "%s %s: %s" % (tip["text"], tip["link_text"], tip["link"])


def conversation(replies, questions=None, profile=None, context=None,
                 save_dir=None, quick_test=None, questions_path=None, answers=None,
                 photos=(), photo_box=None):
    """Take replies in order; return the next message and the state.

    questions: a loaded questions dict (or None to read the one file).
    profile: what this computer has (runtime, roads_answered, own_plan_ready,
             own_plan_line, ultra_priced, models_list).
    context: page {"audience", "action", "has_price"} and mood_guess.
    quick_test: None/False (off, default) or 15/30 seconds (switch on).
    save_dir: where the saved order goes on lock-in or Permission "Not yet".
    answers: what this chat already answered (a returned ``answers_by_id``), so
             a running chat passes only its newest reply.
    photos: upload ids of pictures the client sent in chat with this turn (the
            caller placed the files where the order looks for them); photo_box
            names the box they go to, or None for the open one.
    """
    data = questions if isinstance(questions, dict) else load_questions(questions_path)
    profile = dict(profile or {})
    ctx = dict(context or {})
    q = Questionnaire(data, profile=profile)
    answers = copy.deepcopy(answers or {})
    todo_photos = [str(one) for one in (photos or ()) if str(one)]
    asked = []
    tips = []
    tip_shown = False
    saved = None
    done = False
    started = False
    outcome = "asking"
    exit_code = 0
    last_message = ""
    reopened = False
    steps = []

    def next_q():
        p = q.path(answers)
        for item in p:
            if item["id"] not in answers or on_hold(item):
                return item, p
        return None, p

    def on_hold(item):                  # "Not yet" waits here for a later "yes"
        return bool(item.get("not_yet_stops")) and q._answer_n(answers, item["id"]) == 2

    def drop_what_no_longer_fits():     # a changed line, or a plan that is gone, changes the choices
        for item in q.questions:
            ans = answers.get(item["id"])
            if ans and item.get("kind") in ("choice", "upload"):
                offered = q.options_for(item, answers)[ans["n"] - 1:ans["n"]]
                if ([o["text"] for o in offered] != [ans["text"]]
                        or ans.get("tools") and not q.own_plan_pick(item)):
                    del answers[item["id"]]

    def render_question(item, path):
        nonlocal tip_shown
        idx = [x["id"] for x in path].index(item["id"]) + 1
        # R-INT-4: a question asked again from the recap shows no count, so the
        # count a client sees can never go down.
        again = reopened or any(x["id"] in answers for x in path[idx:])
        lines = [item["title"] if again else
                 "Question %d of %d - %s" % (idx, len(path), item["title"]),
                 "Why we ask: %s" % item["why"],
                 q.question_text(item, answers)]
        opts = q.options_for(item, answers)
        rec = q.recommended_answer(item, answers, ctx)
        rec_n = rec.get("n") if rec else None
        if item.get("kind") in ("choice", "upload"):
            for n, o in enumerate(opts, 1):
                detail = (" - " + o["detail"]) if o.get("detail") else ""
                mark = " (recommended)" if n == rec_n else ""
                lines.append(" %d. %s%s%s" % (n, o["text"], detail, mark))
        elif item.get("kind") == "two-part":
            for n, o in enumerate(opts, 1):
                state = "on" if o.get("recommended") else "off"
                lines.append(" %s: %s" % (o["text"], state))
            lines.append("%s: type an amount, like $25. Only you can set it. With no amount, "
                         "we will ask you before we spend." % item["parts"][1]["label"])
        else:
            if item.get("placeholder"):
                lines.append(item["placeholder"])
            if item.get("example"):
                lines.append("Example: %s" % item["example"])
            if rec and rec.get("text"):
                lines.append("Recommended: %s" % rec["text"])
        if item["id"] == "who_stars":
            up = item.get("upload") or {}
            lines.append("Upload box, every choice: %s" % up.get("label", "Add a logo or product photo"))
        if item["id"] == "characters":
            lines.append("For each character you can add a name, a few words, and a photo.")
        if item["id"] == "quality":
            qt = item.get("quick_test") or {}
            sizes = " or ".join(s["text"] for s in qt.get("sizes", []))
            lines.append("%s is off by default. When it is on, pick %s."
                         % (qt.get("label", "Make a quick test first"), sizes))
            tools_label = (item.get("which_tools") or {}).get("label", "Which tools?")
            lines.append("%s Tap it to see the tools this computer can use." % tools_label)
            own = q.own_plan_pick(item)
            if own:
                lines.append(" %d. %s" % (len(opts) + 1, own["text"]))
        for note in item.get("notes") or []:
            lines.append(note)
        if item["id"] == "quality" and not tip_shown and q.tip_applies(profile):
            tip = q.which_tools(profile, tip_shown=False).get("tip")
            if tip:
                tip_shown = True
                tips.append({"question": "quality", "text": tip["text"],
                             "link_text": tip["link_text"], "link": tip["link"]})
                lines.append(_tip_line(tip))
        return "\n".join(lines)

    def render_detail(pend, path):
        item = pend["item"]
        lines = [item["title"]]
        if pend["kind"] == "story":
            holder = item["story_detail"]
            lines += [holder["question"], holder["help"]]
        elif pend["kind"] in ("row_name", "row_about"):
            holder = item["rows_detail"]
            if pend["kind"] == "row_name":
                lines.append(holder["name_question"] % (pend["index"] + 1))
            else:
                rows = answers[item["id"]].get("rows") or []
                row = rows[pend["index"]] if pend["index"] < len(rows) else {}
                who = str(row.get("name") or "").strip() or "Person %d" % (pend["index"] + 1)
                lines.append(holder["about_question"] % who)
            lines.append(holder["help"])
        elif pend["kind"] == "voice":
            holder = item["voices_detail"]
            lines.append(holder["question"] % (pend["index"] + 1))
            for n, o in enumerate(q.options_for(item, answers), 1):
                detail = (" - " + o["detail"]) if o.get("detail") else ""
                lines.append(" %d. %s%s" % (n, o["text"], detail))
            lines.append(holder["help"])
        elif pend["kind"] == "quick_on":
            lines += [item["quick_test"]["question"], item["quick_test"]["help"]]
        else:
            lines.append(item["quick_test"]["size_question"])
        return "\n".join(lines)

    def render_recap():
        lines = ["Here is what you picked:"]
        for n, item in enumerate([x for x in q.path(answers) if x["id"] in answers], 1):
            ans = answers[item["id"]]
            text = ans.get("text", "")
            if ans.get("tools"):            # R-VID-9: slower, and why, for this pick only
                text = profile.get("own_plan_line") or q.own_plan_pick(item)["text"]
            lines.append("%d. %s: %s" % (n, item["title"], text))
        lines += ["", "Reply \"lock it in\" to start, or the number of a line to change it."]
        return "\n".join(lines)

    drop_what_no_longer_fits()
    for reply in replies or []:
        pend = q.detail_pending(answers)
        if pend is not None and not done:
            bad = q.take_detail(pend, reply, answers)
            if bad:
                last_message, exit_code, outcome = bad, 2, "unclear"
            else:
                last_message, exit_code, outcome = "", 0, "asking"
                reopened = False
                if todo_photos:
                    answers = q.attach_photos(answers, todo_photos,
                                              photo_box or "person-%d" % (pend["index"] + 1))
                    todo_photos = []
            continue
        item, path = next_q()
        if item is None:
            low = (reply or "").strip().lower()
            if low in LOCK_WORDS:
                if todo_photos:
                    answers = q.attach_photos(answers, todo_photos, photo_box)
                    todo_photos = []
                saved = _save_order(save_dir, q, "started", answers)
                started = True
                done = True
                outcome = "started"
                exit_code = 0
                last_message = LOCKED_IN
            elif low.isdigit() and 1 <= int(low) <= len(path):
                # Ask that one again. Its details are kept aside (in the saved
                # answers too, so a chat stopped here loses nothing) and come
                # back when the question is answered again.
                qid = path[int(low) - 1]["id"]
                old = answers.pop(qid, None)
                if isinstance(old, dict):
                    kept = {k: copy.deepcopy(old[k]) for k in
                            ("story", "rows", "voices", "quick_test", "quick_test_asked",
                             "product_photos", "star_photos")
                            if k in old}
                    if kept:
                        answers.setdefault("_kept_details", {})[qid] = kept
                reopened = True
                exit_code = 0
                last_message = ""
            else:
                last_message = RECAP_REPLY
                exit_code = 2
                outcome = "unclear"
            continue
        ans = q.parse(item, reply, answers, ctx, quick_test=quick_test)
        if ans and ans.get("error"):
            last_message = ans["error"]
            exit_code = ans.get("exit", 2)
            outcome = "needs_words"
            continue
        if not ans:
            last_message = _how_to_answer(item)
            exit_code = 2
            outcome = "unclear"
            continue
        # An answer opened again keeps its details, as the page keeps them in
        # finished(): the story (sent only over choice 1), every row (sent up
        # to the new number), the voices (sent up to the people, person 1
        # taking the new pick) and a quick test that was on. Kept fields
        # already carry their answers, so nothing kept is asked again; a row
        # or voice past them is still open. Details that do not fit now stay
        # on the answer for the number going back up, and the sending above
        # leaves them out.
        stash = answers.get("_kept_details")
        old = stash.pop(item["id"], None) if isinstance(stash, dict) else None
        if isinstance(stash, dict) and not stash:
            del answers["_kept_details"]
        restored_quick = False
        if old:
            for key in ("story", "rows", "voices"):
                if key in old:
                    ans[key] = copy.deepcopy(old[key])
            if item["id"] == "who_stars":     # as the page keeps them: logo always, star for 2 and 3
                if old.get("product_photos"):
                    ans["product_photos"] = copy.deepcopy(old["product_photos"])
                star_up = item.get("star_upload") or {}
                if old.get("star_photos") and ans.get("n") in (star_up.get("shows_for_options") or []):
                    ans["star_photos"] = copy.deepcopy(old["star_photos"])
            if item["id"] == "voice":
                if q.video_kind(answers) == "tv":
                    if ans.get("voices"):
                        ans["voices"][0] = ans["n"]
                else:
                    ans.pop("voices", None)
            quick = old.get("quick_test") or {}
            if quick.get("on"):
                ans["quick_test"] = copy.deepcopy(quick)
                restored_quick = True
                if quick.get("seconds") is not None or "quick_test_asked" in old:
                    ans["quick_test_asked"] = True
        if item["id"] == "quality":      # the switch may come from a reply, not only a parameter
            if quick_test in (15, 30):
                ans["quick_test_asked"] = True
            elif not restored_quick:
                ans.pop("quick_test_asked", None)
        answers[item["id"]] = ans
        asked.append(item["id"])
        reopened = False
        drop_what_no_longer_fits()
        if todo_photos:
            answers = q.attach_photos(answers, todo_photos, photo_box)
            todo_photos = []
        exit_code = 0
        if item["id"] == "quality" and not tip_shown and q.tip_applies(profile):
            tip = q.which_tools(profile, tip_shown=False).get("tip")
            if tip:
                tip_shown = True
                tips.append({"question": "quality", "text": tip["text"],
                             "link_text": tip["link_text"], "link": tip["link"]})
        if item["id"] == "permission" and ans.get("n") == 2:
            saved = _save_order(save_dir, q, "waiting_permission", answers)
            outcome = "waiting_permission"
            last_message = "Your order is saved. Nothing starts until you have this person's OK."
            continue
        last_message = ""

    if todo_photos and not done:          # a picture sent on its own, with no reply
        answers = q.attach_photos(answers, todo_photos, photo_box)
        todo_photos = []
    item, path = next_q()
    pend = q.detail_pending(answers) if not done else None
    if not last_message:
        if pend is not None:
            last_message = render_detail(pend, path)
            steps.append({"id": pend["id"],
                          "step": len([x for x in path if x["id"] in answers]) + 1,
                          "total": len(path),
                          "message": last_message})
            outcome = "asking"
        elif item is None and not done:
            last_message = render_recap()
            outcome = "recap"
        elif item is not None:
            last_message = render_question(item, path)
            steps.append({"id": item["id"],
                          "step": len([x for x in path if x["id"] in answers]) + 1,
                          "total": len(path),
                          "message": last_message})
            outcome = "asking"

    ordered = [answers[x["id"]] for x in q.path(answers) if x["id"] in answers]
    return {
        "answers": ordered,
        "answers_by_id": answers,
        "asked": asked,
        "path": [x["id"] for x in q.path(answers)],
        "next": pend["id"] if pend is not None else (None if item is None else item["id"]),
        "total": q.total(answers),
        "done": done,
        "started": started,
        "outcome": outcome,
        "saved": saved,
        "message": last_message,
        "exit_code": exit_code,
        "tips": tips,
        "tip_shown": tip_shown,
        "steps": steps,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="The new interview card (16 + 2 questions).")
    ap.add_argument("--step", action="store_true",
                    help="one question at a time from the --reply list")
    ap.add_argument("--reply", action="append", default=[],
                    help="a client reply, in order (repeat the flag)")
    ap.add_argument("--questions", default=None, help="path to questions.json")
    ap.add_argument("--profile", default=None, help="JSON: what this computer has")
    ap.add_argument("--context", default=None, help="JSON: page and mood guess")
    ap.add_argument("--save-dir", default=None, help="folder the saved order goes in")
    ap.add_argument("--quick-test", type=int, default=None, choices=(15, 30),
                    help="turn the quick-test switch on for 15 or 30 seconds")
    ap.add_argument("--format", choices=("questions",), default=None,
                    help="questions: print the one questions file as JSON")
    args = ap.parse_args(argv)
    if args.format == "questions":
        sys.stdout.write(json.dumps(load_questions(args.questions), indent=2) + "\n")
        return 0
    profile = json.loads(args.profile) if args.profile else {}
    context = json.loads(args.context) if args.context else {}
    state = conversation(args.reply, profile=profile, context=context,
                         save_dir=args.save_dir, quick_test=args.quick_test,
                         questions_path=args.questions)
    sys.stdout.write(state["message"] + "\n")
    return state["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
