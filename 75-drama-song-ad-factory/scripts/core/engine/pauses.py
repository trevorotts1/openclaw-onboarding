"""pauses.py - the only things that pause a run, and how it starts again by itself (R-FIN-1, R-FIN-2).

    pause                       what is held back                       it goes on when
    an approval                 what waits for the answer               the client answers
    money                       what is over the limit, or has no       the client says Yes, or the
                                known price; after a No, all paid work  limit is raised
    KIE has no credits          every send                              the balance is back
    a photo or link is bad      what needs that one file                a good one is there
    KIE or the writer is down   nothing: the sender and the writers     it answers
                                go on asking (R-KIE-4)
    no chat window open         the texts of the session road           a chat session opens
Nothing else pauses a run. An approval needs nothing from this file: decisions.py asks, ledger.py
lets only what waits for the answer wait, and reminders.py asks again.

Holding back. This file has its turn before the sender's. Every item KIE is paid for, and every
twin the ladder may send, is held back first and let go once its file, the money and a balance read
after that say yes. When KIE says "not now" it is held back again. So nothing goes out on a balance
of zero, and an engine that was killed holds back and looks again. What it writes on an item:
    send_again_at    HELD: a moment that never comes (twin_try_after for a twin)
    held             what stood there before: the item waits at least until then
    twin_declined    it is too late for a twin: the ladder drops the first job and sends a new one
    trouble          KIE is down for 5 minutes: what the client reads, in the three plain parts

One pause is one row of cards, <name>, <name>-2, <name>-3 ... (`remade` leads from each to the
next). When a card is answered and the pause is still there, the next one opens, so the answer can
still be changed. It has the words the client has read, and then it is no second message in the chat.
On a card:
    stopped, limit   the client said No to the money, with this limit, and nothing paid goes out
    over             answered, and what it was about is solved
    operator         the operator has been told: one line in operator-report.jsonl

A No to the price of the song (timings.py), of the pictures (reference_planner.py) or of a picture
with no known price (pictures.py) ends here too. Those three only wait for a Yes; this file tells the
client what the No means and lets them come back to it. A No that carries a note says how the run goes
on without the money, so it is no stop; nor is the one to more songs (delivery_check.py).

shortcut: what is already in the sender's line, or on its way to KIE, still goes out. Writing is not
held back: it is not on KIE's bill and the spending limit does not count it.
"""
from __future__ import annotations

import math
import re
import threading
import time
from types import SimpleNamespace

from . import (decisions, ladder, ledger, pictures, progress, reference_planner, roads, sender, story,
               timings)

SLEEP = time.sleep             # the Skill 74 door sleeps through this; tests hand in the fake clock
HELD = 10 ** 11
SEND, TWIN = "send_again_at", "twin_try_after"
LOOK_S = 290                   # every 5 minutes, with 10 s of them to read the answer and to send
AGAIN_S = 60                   # KIE did not say how much is left

CREDITS, PHOTO, LINK, CHAT = "credits", "photo", "link", "chat-window"
MORE, NO_PRICE, SONGS = "money-more", "money-price", "money-songs"      # the last one is not ours
#: The questions of other parts whose No leaves no way on, and the item that waits for the Yes.
ELSEWHERE = {timings.MONEY: timings.FILES, reference_planner.MONEY: reference_planner.LIBRARY,
             pictures.PRICE: None}
OK = "OK"                      # the button of a card with nothing to open


# ── words ───────────────────────────────────────────────────────────────────

def _parts(run, code, **facts):
    """The three plain parts of a message, out of references/client-messages.json."""
    from intake_preflight import factory
    told = factory.client_message(code, facts, settings=run.order)
    return [told[part] for part in factory.CLIENT_MESSAGE_PARTS]


def _problem(run, code, done):
    """The card for something only the client can fix. Its first button is the one the words name.
    shortcut: the page that "Show me how" opens is one more fact, `link`, on the message in
    client-messages.json. It is not there yet, and no code but Skill 74 may name a KIE address."""
    from intake_preflight import factory
    told = factory.client_messages_doc().get("messages", {}).get(code, {})
    parts, link = _parts(run, code), told.get("link")
    named = re.search(r'Tap "([^"]+)"', parts[1])
    return {"kind": "problem", "parts": parts, "options": [named[1] if named else OK, done],
            "show": [{"label": named[1], "link": link}] if named and link else []}


def _more_money(run, price, may):
    """The money question. The amount rides on its Yes, so a kill cannot part the two."""
    up_to = math.ceil(price - 1e-9)
    return {"kind": "money", "options": [{"label": "Yes", "ok_to": up_to}, "No"], "parts": _parts(
        run, "problem-more-money", limit="$%d" % up_to, shortfall="$%.2f" % (up_to - may))}


def _no_price(run, limit):
    """shortcut: client-messages.json has no line of its own for "we do not know the price, may we
    go on?", so this is the first part of one message and the rest of the other."""
    return {"kind": "money", "options": ["Yes", "No"],
            "parts": _parts(run, "UNKNOWN_PRICE")[:1] + _parts(
                run, "problem-more-money", limit="$%.2f" % limit)[1:]}


# ── the cards of a pause ────────────────────────────────────────────────────

def _last(run, base):
    """The newest card of a pause, or None."""
    rec = run.decisions.get(base)
    while rec and (rec.get("remade") or {}).get(rec["id"]) in run.decisions:
        rec = run.decisions[rec["remade"][rec["id"]]]
    return rec


def _said(rec, yes):
    return bool(rec) and rec["status"] == "answered" and ladder._yes_answer(rec) == yes


def _on(rec):
    """Is the pause this card is about still on?"""
    return bool(rec) and (rec["status"] == "open" or rec["status"] == "answered" and not (
        rec.get("over") or rec["kind"] == "money" and ladder._yes_answer(rec)))


def _pause(run, base, why, code, card):
    """Keep the cards of a pause in step with `why`: open one, or say it is over. Gives back the
    open card, or None."""
    rec = _last(run, base)
    on = _on(rec)
    if not why:
        if on and rec["status"] == "open":
            decisions.close(run, rec["id"])
        elif on:
            run.decision(rec["id"], over=True)
        return None
    if on and rec["status"] != "open" and base == CREDITS:
        return rec                                 # _balance() says when the client is told again
    if not rec:
        rec = decisions.ask(run, base, **card())
    elif not on or rec["status"] != "open":
        rec = _next_card(run, base, rec, on, card)
    if (rec["kind"] == "problem" or rec.get("stopped")) and not rec.get("operator"):
        _tell(run, rec["id"], code, rec["parts"])
        run.decision(rec["id"], operator=True)
    return rec


def _next_card(run, base, rec, on, card):
    """The card after `rec`. While the pause goes on it has the words the client has read, and the
    amount in them, so the chat gets no second message; nobody who said No to money is reminded of
    it. The new card is written first and led to second: the asker of the old one never finds a card
    of its own missing, whenever we are killed."""
    new, same = "%s-%d" % (base, rec["round"] + 1), on and rec["parts"]
    if new not in run.decisions:
        card, more = rec if same else card(), {}
        if on or rec.get("retry"):
            more["operator"] = rec.get("operator")                     # one report line a pause
        if on and card["kind"] == "money":
            more.update(stopped=True, limit=ladder.spend_limit_usd(run), reminded_at=HELD)
        if same:
            chat = (rec.get("shown") or {}).get("chat") or {}
            more["shown"] = {"chat": dict(chat, says="open 0"), "phone notice": {"says": "open"}}
        options = [dict(o) if isinstance(o, dict) else {"label": o} for o in card["options"]]
        decisions._put(run, dict(
            dict.fromkeys(decisions.FIELDS), id=new, run=rec["run"], kind=card["kind"],
            ask=card["parts"][0], parts=card["parts"], options=options, show=card.get("show") or [],
            recommended=None if card["kind"] == "money" else options[0]["label"], status="open",
            opened_at=round(run.clock(), 3), reminders=0, card=base, round=rec["round"] + 1,
            number=len(run.decisions) + 1), **more)
    run.decision(rec["id"], remade={rec["id"]: new})
    return run.decisions[new]


def _tell(run, pause, code, parts):
    """One line in the operator's report for a pause, also when a kill came right after it."""
    import emergency_owner
    from intake_preflight import factory
    report = run.folder / roads.RECORD
    if not report.exists() or '"pause": "%s"' % pause not in report.read_text(encoding="utf-8"):
        roads._report(run, "paused", pause=pause, code=code,
                      on_call=emergency_owner.resolve()["owner"],
                      **dict(zip(factory.CLIENT_MESSAGE_PARTS, parts)))


# ── one item ────────────────────────────────────────────────────────────────

def _slot(run, item):
    """(the fact that holds this item back, when it may go by itself), or (None, 0): nothing of it
    can be sent now."""
    if item["status"] == "ready" or item["status"] == "retry" and item.get(SEND):
        return SEND, 0
    if item["status"] == "sent" and not item.get("twin_declined"):
        slow, jobs = _slow(run, item), sender._jobs(item)
        if slow and len(jobs) == 1:
            return TWIN, jobs[0]["sent_at"] + slow
    return None, 0


def _slow(run, item):
    """After how many seconds the ladder sends a second copy of this job, or None: never."""
    kind = ladder.ladder_kind(item)
    return kind and ladder.twin_after_s(run, kind)


def _try(item):
    """One try of one item: every way back to `ready` counts a try, and a send adds a job."""
    return item["status"] == "sent", item["tries"], len(item["jobs"])


def _refused(item):
    refused = item.get("refused")                    # KIE's answer is a dict; the library's is a list of lines
    return refused.get("code") if isinstance(refused, dict) else None


def _price(run, item, lists):
    """What this job costs in dollars, or None when the lists do not say."""
    usd = ladder.twin_price_usd(run, item, lists)
    if usd is None and item["kind"] in ("timing", "split"):
        asked = item["request"]
        told = (ladder._row(lists, "audio", asked["model"]) or {}).get("pricing") or {}
        usd = told.get("usd") or ((told.get("by_type") or {}).get(
            asked["input"].get("type")) or {}).get("usd")
    if usd is None:                                # what one like it has really cost
        rate, paid = ladder._credits_usd(), [i["cost"] for i in list(run.items.values()) if i["cost"]
                                             and (i.get("request") or {}).get("model")
                                             == item["request"]["model"]]
        usd = max(paid) * rate if paid and rate else None
    return usd


# ── files ───────────────────────────────────────────────────────────────────

def _is_picture(path):
    """shortcut: only the first bytes are read, so a photo that is cut off half way looks good."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return False
    return head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (
        head[:4] == b"RIFF" and head[8:] == b"WEBP")


def _bad_photos(run):
    """The photos of the order that nobody can open. A link that still stands there was never turned
    into a photo, so it is dead."""
    order = run.order
    given = [*(order.get("star_photos") or ()), *(order.get("product_photos") or ()),
             *(p.get("photo") for p in order.get("people") or () if isinstance(p, dict))]
    return [p for p in given if isinstance(p, str) and p and not _is_picture(run.folder / p)]


# ── the engine's turn ───────────────────────────────────────────────────────

class Pauses:
    def __init__(self):
        self.gone = {}                             # (run, item) -> the try that was let go
        self.wants = {}                            # (run, item) -> since when only credits are asked
        self.said = float("-inf"), None            # when the balance was asked, and what it was
        self.looking = False
        self.limits = {}                           # run -> the spending limit at the last turn

    def work(self, run):
        """True while something waits for the balance, or for a chat window to open."""
        wants = self._hold(run)
        wants = self._files(run, wants)
        wants = self._money(run, wants)
        waits = wants is not None and self._balance(run, wants)
        self._say_down(run)
        return _chat_window(run) or waits

    def _here(self, run, item):
        return str(run.folder), item["id"]

    def _in_air(self, run, item):
        return self.gone.get(self._here(run, item)) == _try(item)

    def _hold(self, run):
        """Hold back what would go out by itself. Gives back {item: may it go now?} of all that is
        held; False is one that KIE told to wait a little."""
        now, lines, wants = run.clock(), [], {}
        for item in list(run.items.values()):
            field, due = _slot(run, item) if item["kind"] in ledger.KIE_KINDS else (None, 0)
            if not field:
                continue
            at = item.get(field) or 0
            asked = field == TWIN and (             # the ladder's own money question is open
                run.decisions.get(item.get("twin_money")) or {}).get("status") == "open"
            if at == HELD:
                at = item.get("held") or 0
            elif at or asked or not self._in_air(run, item):
                lines.append({"event": "note", "item": item["id"], "held": at or None, field: HELD})
            else:
                continue                           # let go, and nobody has said "not now" since
            may = item["status"] != "retry" and now >= max(at, due) and not asked
            if item.get("request") and (may or field == SEND):
                wants[item["id"]] = may
        if lines:
            run._write(lines)
            for line in lines:
                self.gone.pop((str(run.folder), line["item"]), None)
        return wants

    def _let_go(self, run, items):
        """Its twin is held back in the same line, so no engine that starts late can send that one
        by itself. A twin that is let go when the ladder gives up on the pair is money for nothing."""
        lines = []
        for item in items:
            if item["status"] == "ready":
                facts = {SEND: None, TWIN: HELD, "twin_declined": None}
            else:
                late = run.clock() - sender._jobs(item)[0]["sent_at"] >= (
                    ladder.TWIN_WAIT_FACTOR * _slow(run, item))
                facts = {"twin_declined": True} if late else {TWIN: None}
            lines.append(dict(facts, event="note", item=item["id"], held=None))
        if lines:
            run._write(lines)
            for item in items:                     # after the write: what is not written is held
                self.gone[self._here(run, item)] = _try(item)

    def _take_back(self, run):
        """What was let go and has not been sent yet."""
        mine = [i for i in list(run.items.values()) if self._in_air(run, i) and i["status"] in (
            "ready", "sent")]
        for item in mine:
            del self.gone[self._here(run, item)]
        if mine:
            self._hold(run)

    # ── a photo or a link ───────────────────────────────────────────────────
    def _files(self, run, wants):
        bad = _bad_photos(run)
        for base, code, those in (
                (PHOTO, "problem-photo-unusable", [p for p in bad if "://" not in p]),
                (LINK, "problem-link-dead", [p for p in bad if "://" in p])):
            _pause(run, base, bool(those), code, lambda: _problem(run, code, "I sent it"))
        if not bad:
            return wants
        bad, fine = {run.folder / p for p in bad}, {}
        for name, may in wants.items():
            files = []
            sender._fill(run.items[name]["request"], files.append)
            if not bad & {run.folder / f for f in files}:
                fine[name] = may
        return fine

    # ── money ───────────────────────────────────────────────────────────────
    def _money(self, run, wants):
        """The items that may be paid for, or None when the client has stopped the paying. shortcut:
        a twin is only stopped here; what it costs is the ladder's own question."""
        limit = ladder.spend_limit_usd(run)
        for base in (MORE, NO_PRICE, *ELSEWHERE):  # a No stands for the limit it was said to
            rec = _last(run, base)
            if rec and rec["status"] == "open" and rec.get("stopped") and (
                    limit is None or limit > rec["limit"]):
                decisions.close(run, rec["id"])
        news = self.limits.get(str(run.folder), "a new engine") != limit
        self.limits[str(run.folder)] = limit
        other = _asked_elsewhere(run, limit, news)
        stopped = bool(other and other.get("stopped"))
        more_on, price_on = [_on(_last(run, base)) for base in (MORE, NO_PRICE)]
        if stopped or limit is None:               # no use to ask, or the client took the limit away
            for base in (MORE, NO_PRICE):
                _pause(run, base, False, None, None)
        elif wants or more_on or price_on:
            fits, price, may, unknown = self._fits(run, limit)
            over = price > may + 1e-9              # one question at a time; the open one goes first
            asked = _pause(run, NO_PRICE, unknown and (price_on or not (over or other)),
                           "UNKNOWN_PRICE", lambda: _no_price(run, limit))
            more = _pause(run, MORE, over and not asked and (more_on or not other),
                          "problem-more-money", lambda: _more_money(run, price, may))
            stopped = bool((asked or more or {}).get("stopped"))
            wants = {name: go for name, go in wants.items()
                     if name in fits or run.items[name]["status"] == "sent"}
        if stopped:                                # nobody has to add credits for that either
            self._take_back(run)
            _pause(run, CREDITS, False, None, None)
            return None
        return wants

    def _fits(self, run, limit):
        """(what fits, what it all comes to, what the client said OK to, has something no price?).
        Everything that still has to be paid for counts, in the order of the plan and also while it
        waits or is on the ladder, so a question does not come and go with every try."""
        lists, may = ladder._catalogs(), [limit]
        gates = {base: run.items.get(gate, {}).get(fact) for base, gate, fact in (
            (timings.MONEY, timings.FILES, "price_usd"),
            (reference_planner.MONEY, reference_planner.LIBRARY, "run_price_usd"))}
        planned = "run_price_usd" in run.items.get(reference_planner.LIBRARY, {})
        for rec in list(run.decisions.values()):
            if rec.get("card") in (MORE, *gates) and _said(rec, True):
                may += [o["ok_to"] for o in rec["options"] if o.get("ok_to")]
        may = max(may + [usd for base, usd in gates.items() if usd and _said(_last(run, base), True)])
        blind = ()                                 # the kinds with a Yes to an unknown price
        if _said(_last(run, NO_PRICE), True) or planned and (
                gates[reference_planner.MONEY] is None
                and _said(_last(run, reference_planner.MONEY), True)):
            blind = ledger.KIE_KINDS
        elif _said(_last(run, pictures.PRICE), True):
            blind = ("picture",)
        songs = ("sound", "timing") if _said(_last(run, SONGS), True) else ()
        # one look at every item: the sender's threads move them while we count
        items = [dict(i) for i in list(run.items.values()) if i["kind"] in ledger.KIE_KINDS]
        spent, fits, over, unknown = self._spent(run, items, lists), set(), 0, False
        for item in items:
            if (item["status"] not in ("ready", "retry") or not item.get("request")
                    or self._in_air(run, item) or (item.get("ladder") or {}).get("stopped")):
                continue
            price = _price(run, item, lists)
            if item["kind"] in songs:
                fits.add(item["id"])
            elif spent is None or price is None:
                if item["kind"] in blind:
                    fits.add(item["id"])
                else:
                    unknown = True
            elif spent + price <= may + 1e-9:
                spent += price
                fits.add(item["id"])
            else:
                over += price
        whole = max([usd for usd in gates.values() if usd] or [0])     # so one question is enough
        return fits, max(spent + over, whole) if over else 0, may, unknown

    def _spent(self, run, items, lists):
        """Dollars paid for or on their way; None when it cannot be told. An estimate that stands on
        an item with no job is not spent."""
        total = ladder.spent_usd(SimpleNamespace(items={i["id"]: i for i in items if i["jobs"]}))
        for item in items if total is not None else ():
            jobs = 0
            if item["status"] == "sent":           # spent_usd() has counted a price_usd once
                jobs = len(sender._jobs(item)) - ladder._number(item.get("price_usd"))
            elif item["status"] == "sending" or item["status"] == "ready" and self._in_air(run, item):
                jobs = 1
            if jobs and item.get("request"):
                total += jobs * (_price(run, item, lists) or 0)
        return total

    # ── credits ─────────────────────────────────────────────────────────────
    def _balance(self, run, wants):
        """Let go what the balance allows. True while a balance is waited for."""
        now, could = run.clock(), [run.items[name] for name, may in wants.items() if may]
        names = {self._here(run, i) for i in could}
        for key in [k for k in self.wants if k[0] == str(run.folder) and k not in names]:
            del self.wants[key]
        for key in names:
            self.wants.setdefault(key, now)
        (at, credits), rec = self.said, _last(run, CREDITS)
        read = [i for i in could if at >= self.wants[self._here(run, i)]]
        was = on = _on(rec)
        since = on and (rec.get("resumed_at") or rec["opened_at"]) - .001      # it is kept rounded
        told = on and rec["status"] == "answered" and rec["answer"] != OK      # "I added credits"
        if told and not rec.get("resumed"):
            run.decision(rec["id"], resumed=True, resumed_at=round(now, 3))
            self.said = at, credits = float("-inf"), None                 # looked at once
        elif told and at >= since and credits is not None and credits <= 0:
            run.decision(rec["id"], over=True, retry=True)   # told it was done, and it is not
            was = on = False
        if not on:
            on = any(credits is not None and credits <= 0 or _refused(i) == 402 and (
                credits is None or i["refused"]["times"] > 1) for i in read)
        elif at >= since and credits is not None and credits > 0:
            # there is something: everything is let go once, and what KIE takes ends the pause
            on = bool(read) or any(self._in_air(run, i) if i["status"] == "ready" else
                                   i["status"] == "sending" for i in list(run.items.values())) or any(
                _refused(run.items[name]) == 402 for name in wants)
            self._let_go(run, read)
            read = []
        rec = _pause(run, CREDITS, on, "problem-credits-out", lambda: _problem(
            run, "problem-credits-out", "I added credits"))
        if (rec and rec["status"] == "open" and rec.get("reminded_at") != HELD
                and run.order.get("kie_key_owner") == "operator"):
            run.decision(rec["id"], reminded_at=HELD)        # nothing the client can do about it
        if on:
            if not was:
                self._take_back(run)
            if now - at >= (AGAIN_S if credits is None else LOOK_S):
                self._look(run)
        else:
            self._let_go(run, read)
            if len(read) < len(could):
                self._look(run)
        return on or bool(could)

    def _look(self, run):
        """Ask KIE for the balance, on a thread of its own. Every open run reads the same answer."""
        if self.looking:
            return
        self.looking = True

        def ask():
            at, left = run.clock(), None
            try:
                left = sender.Sender(SLEEP)._ask(run, "cmd_credits")["data"].get("credits")
            finally:
                self.said = at, left if ladder._number(left) else None
                self.looking = False

        try:
            threading.Thread(target=ask, name="kie-credits", daemon=True).start()
        except RuntimeError:                       # no room for one more thread: the next turn asks
            self.looking = False

    # ── KIE is down ─────────────────────────────────────────────────────────
    def _say_down(self, run):
        """After 5 minutes of no answer the item says so in the three plain parts, as the sender does
        for a busy KIE. A key KIE does not take is the operator's to fix."""
        from intake_preflight import factory
        for item in list(run.items.values()):
            code = _refused(item)
            if (code in (None, 402, 429) or item["status"] not in ("ready", "retry")
                    or item.get("trouble")
                    or run.clock() - item["refused"]["since"] < progress.STALL_S):
                continue
            parts = _parts(run, "problem-service-down")
            if code in (401, "off", "no_key"):
                _tell(run, "kie-key", code, parts)
            run.note(item["id"], trouble=dict(zip(factory.CLIENT_MESSAGE_PARTS, parts)))


def _asked_elsewhere(run, limit, news):
    """The open money question of another part, one the client said No to first, or None. `news`: the
    limit is not the one of the last turn, so a price that was too high may fit now."""
    cards = []
    for base, gate in ELSEWHERE.items():
        rec, price = _last(run, base), None
        if not rec:
            continue
        if _said(rec, True):
            if not _said(run.decisions[base], True):         # pictures.py reads the first card only
                run.decision(base, answer=rec["answer"])
            continue
        if any(o.get("note") for o in rec["options"] if o["label"] == rec["answer"]):
            continue
        waits = limit is not None and (run.items[gate]["status"] == "ready" if gate else any(
            i["kind"] == "picture" and i["status"] == "ready" and not i.get("request")
            for i in list(run.items.values())))
        if waits and (news or rec["status"] != "open"):
            price = _asked_price(run, base)
            waits = not price or price > limit
        if not waits or rec["status"] != "open":
            rec = _pause(run, base, waits, "problem-more-money", lambda: _more_money(
                run, price, limit) if price else _no_price(run, limit))
        cards += [rec] if rec else []
    return max(cards, key=lambda card: bool(card.get("stopped")), default=None)


def _asked_price(run, base):
    """The price that question is about; None when the lists have none."""
    if base == timings.MONEY:
        return run.items[timings.FILES]["price_usd"]
    if base == reference_planner.MONEY and story.BIBLE in run.items and (
            reference_planner.PLAN in run.items):
        rows = reference_planner.library(
            story._item_text(run.items[story.BIBLE]),
            story._item_text(run.items[reference_planner.PLAN]), run.order)[0]
        kept = (run.order.get("kept") or {}).get("pictures")     # planner._new_pictures: the same rows
        if kept:
            names = {name.upper() for row in kept for name in row.get("who") or ()}
            rows = [row for row in rows if row.get("who")
                    and not names & {name.upper() for name in row["who"]}]
        return reference_planner.price(run, rows)["usd"]
    return None


# ── the session road ────────────────────────────────────────────────────────

def _chat_window(run):
    """The session road writes only while a chat session is open. This card has no buttons and no
    number, so it is never sent or reminded: opening the window is the answer. True while the engine
    stays awake for that; later the `resume` of the session that opens finds the run."""
    road, rec, now = run.order.get("writer"), run.decisions.get(CHAT), run.clock()
    waits = isinstance(road, dict) and bool(road.get("session")) and any(
        i["status"] == "writing" or i["status"] in ("todo", "retry") and run.can_start(i)
        for i in list(run.items.values()) if i["kind"] == "text") and not roads._session_open(run)
    asked = rec and rec["status"] == "open"
    if waits and not asked:
        run.decision(CHAT, kind="problem", status="open", ask=roads.load()["session_wait_line"],
                     parts=_parts(run, "problem-session-no-chat"), options=[], reminders=0,
                     opened_at=round(now, 3))
    elif asked and not waits:
        run.decision(CHAT, status="closed")
    return waits and now - run.decisions[CHAT]["opened_at"] < decisions.AWAKE_S


work = Pauses().work
