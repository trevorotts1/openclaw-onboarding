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
after that say yes. So nothing goes out on a balance of zero, and an engine that was killed holds
back and looks again. What it writes on an item:
    send_again_at    HELD: a moment that never comes (twin_try_after for a twin)
    held             what stood there before; it comes back when the item is let go
    trouble          KIE is down for 5 minutes: what the client reads, in the three plain parts

One pause is one row of cards, <name>, <name>-2, <name>-3 ... (`remade` leads from each to the
next). When a card is answered and the pause is still there, the next one opens without a second
message in the chat, so the answer can still be changed. On a card:
    stopped          the client said No to the money and nothing paid goes out
    over             answered, and what it was about is solved
    operator         the operator has been told: one line in operator-report.jsonl

"No" to the price of the song (timings.py) or of the pictures (reference_planner.py) ends here too.
Those two only wait for a Yes; this file tells the client what the No means and lets them come back
to it. A "No" that carries a note says how the run goes on without the money, so it is no stop.

shortcut: what is already in the sender's line, or on its way to KIE, still goes out. Writing is not
held back: it is not on KIE's bill and the spending limit does not count it.
"""
from __future__ import annotations

import math
import re
import threading
import time
from types import SimpleNamespace

from . import decisions, ladder, ledger, progress, reference_planner, roads, sender, story, timings

SLEEP = time.sleep             # the Skill 74 door sleeps through this; tests hand in the fake clock
HELD = 10 ** 11
SEND, TWIN = "send_again_at", "twin_try_after"
NEAR_S = 2                     # a wait of the sender's own is left alone until this close to its end
LOOK_S = 290                   # every 5 minutes, with 10 s of them to read the answer and to send
AGAIN_S = 60                   # KIE did not say how much is left
TOP_UP = "https://kie.ai/pricing"                  # 07-kie-setup/references/kie-common-rules.md, 6

CREDITS, PHOTO, LINK, CHAT = "credits", "photo", "link", "chat-window"
MORE, NO_PRICE, SONGS = "money-more", "money-price", "money-songs"      # the last one is not ours


# ── words ───────────────────────────────────────────────────────────────────

def _parts(run, code, **facts):
    """The three plain parts of a message, out of references/client-messages.json."""
    from intake_preflight import factory
    told = factory.client_message(code, facts, settings=run.order)
    return [told[part] for part in factory.CLIENT_MESSAGE_PARTS]


def _problem(run, code, done, link=None):
    """The card for something only the client can fix. Its first button is the one the words name."""
    parts = _parts(run, code)
    named = re.search(r'Tap "([^"]+)"', parts[1])
    return {"kind": "problem", "parts": parts, "options": [named[1] if named else "OK", done],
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
    if on and rec["status"] != "open" and not (rec["kind"] == "money" and not ladder._yes_answer(rec)):
        return rec                                 # a problem answered: the pause goes on regardless
    if not on or rec["status"] != "open":
        card = card()
        rec = _next_card(run, base, rec, on, card) if rec else decisions.ask(run, base, **card)
    if rec["kind"] == "problem" or rec.get("stopped"):
        if not rec.get("operator"):
            _tell(run, rec["id"], code, rec["parts"])
            run.decision(rec["id"], operator=True)
    return rec


def _next_card(run, base, rec, on, card):
    """The card after `rec`. The client who read the same words there gets no second message, and
    nobody who said No to money is reminded of it. The new card is written first and led to second:
    the asker of the old one never finds a card of its own missing, whenever we are killed."""
    new, carry = "%s-%d" % (base, rec["round"] + 1), on or bool(rec.get("retry"))
    if new not in run.decisions:
        more = {"operator": rec.get("operator")} if carry else {}       # one report line a pause
        if carry and rec["kind"] == "money":
            more.update(stopped=True, reminded_at=HELD)
        if carry and not rec.get("retry") and rec["parts"]:
            chat = (rec.get("shown") or {}).get("chat") or {}
            more["shown"] = {"chat": dict(chat, says="open 0"), "phone notice": {"says": "open"}}
        options = [dict(o) if isinstance(o, dict) else {"label": o} for o in card["options"]]
        decisions._put(run, dict(
            dict.fromkeys(decisions.FIELDS), id=new, run=rec["run"], kind=card["kind"],
            ask=card["parts"][0], parts=card["parts"], options=options, show=card.get("show", []),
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
    """(the fact that holds this item back, when it may go by itself), or None: nothing of it can
    be sent now."""
    if item["status"] == "ready" or item["status"] == "retry" and item.get(SEND):
        return SEND, 0
    if item["status"] == "sent" and not item.get("twin_declined"):
        kind, jobs = ladder.ladder_kind(item), sender._jobs(item)
        slow = kind and ladder.twin_after_s(run, kind)
        if slow and len(jobs) == 1:
            return TWIN, jobs[0]["sent_at"] + slow
    return None


def _try(item):
    """One try of one item: every way back to `ready` counts a try, and a send adds a job."""
    return item["status"] == "sent", item["tries"], len(item["jobs"])


def _refused(item):
    return (item.get("refused") or {}).get("code")


def _price(run, item, lists):
    """What this job costs in dollars, or None when the lists do not say."""
    usd = ladder.twin_price_usd(run, item, lists)
    if usd is None and item["kind"] in ("timing", "split"):
        asked = item["request"]
        told = (ladder._row(lists, "audio", asked["model"]) or {}).get("pricing") or {}
        usd = told.get("usd") or ((told.get("by_type") or {}).get(
            asked["input"].get("type")) or {}).get("usd")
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

    def work(self, run):
        """True while something waits for the balance, or for a chat window to open."""
        could = self._hold(run)
        could = self._files(run, could)
        could = self._money(run, could)
        waits = self._balance(run, could)
        self._say_down(run)
        return _chat_window(run) or waits

    def _here(self, run, item):
        return str(run.folder), item["id"]

    def _in_air(self, run, item):
        return self.gone.get(self._here(run, item)) == _try(item)

    def _hold(self, run):
        """Hold back what would go out by itself. Gives back the items whose time has come."""
        now, lines, could = run.clock(), [], []
        for item in list(run.items.values()):
            slot = item["kind"] in ledger.KIE_KINDS and _slot(run, item)
            if not slot:
                continue
            (field, due), at, facts = slot, item.get(slot[0]) or 0, {}
            if self._in_air(run, item):
                if field == SEND or not str(item.get("twin_error")).startswith("402"):
                    continue
                facts = {"twin_error": None}       # no credits for the twin: it is held back again
            if at != HELD:
                if (at if field == SEND else max(at, due)) - now > NEAR_S:
                    continue                       # the sender's or the ladder's own wait
                lines.append(dict(facts, event="note", item=item["id"], held=at or None,
                                  **{field: HELD}))
            else:
                at = item.get("held") or 0
            if item["status"] != "retry" and item.get("request") and now >= max(at, due):
                could.append(item)
        if lines:
            run._write(lines)
            for line in lines:
                self.gone.pop((str(run.folder), line["item"]), None)
        return could

    def _let_go(self, run, items):
        if items:
            run._write([{"event": "note", "item": i["id"], _slot(run, i)[0]: i.get("held"),
                         "held": None} for i in items])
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
    def _files(self, run, could):
        bad = _bad_photos(run)
        for base, code, those in (
                (PHOTO, "problem-photo-unusable", [p for p in bad if "://" not in p]),
                (LINK, "problem-link-dead", [p for p in bad if "://" in p])):
            _pause(run, base, bool(those), code, lambda: _problem(run, code, "I sent it"))
        if not bad:
            return could
        bad, fine = {run.folder / p for p in bad}, []
        for item in could:
            files = []
            sender._fill(item["request"], files.append)
            if not bad & {run.folder / f for f in files}:
                fine.append(item)
        return fine

    # ── money ───────────────────────────────────────────────────────────────
    def _money(self, run, could):
        """The items that may be paid for. shortcut: a twin is only stopped here; what it costs is
        the ladder's own question."""
        limit, stopped = ladder.spend_limit_usd(run), self._no_elsewhere(run)
        mine = [_last(run, base) for base in (MORE, NO_PRICE)]
        if limit is not None and (could or any(map(_on, mine))):
            fits, price, may, unknown = self._fits(run, could, limit)
            over = price > may + 1e-9              # one question at a time; the open one goes first
            asked = _pause(run, NO_PRICE, unknown and (_on(mine[1]) or not over), "UNKNOWN_PRICE",
                           lambda: _no_price(run, limit))
            more = _pause(run, MORE, over and not asked, "problem-more-money",
                          lambda: _more_money(run, price, may))
            stopped = stopped or bool((asked or more or {}).get("stopped"))
            could = fits
        elif limit is None:                        # the client took the limit away
            for base in (MORE, NO_PRICE):
                _pause(run, base, False, None, None)
        if stopped:
            self._take_back(run)
            return []
        return could

    def _fits(self, run, could, limit):
        """(what fits, what it all comes to, what the client said OK to, has something no price?)"""
        lists, may, price = ladder._catalogs(), [limit], 0
        gates = {base: run.items.get(gate, {}).get(fact) for base, gate, fact in (
            (timings.MONEY, timings.FILES, "price_usd"),
            (reference_planner.MONEY, reference_planner.LIBRARY, "run_price_usd"))}
        planned = "run_price_usd" in run.items.get(reference_planner.LIBRARY, {})
        for rec in list(run.decisions.values()):
            if rec.get("card") in (MORE, *gates) and _said(rec, True):
                may += [o["ok_to"] for o in rec["options"] if o.get("ok_to")]
        may = max(may + [usd for base, usd in gates.items() if usd and _said(_last(run, base), True)])
        blind = _said(_last(run, NO_PRICE), True) or planned and (      # a Yes to an unknown price
            gates[reference_planner.MONEY] is None and _said(_last(run, reference_planner.MONEY), True))
        songs_ok = _said(_last(run, SONGS), True)
        spent, fits, over, unknown = self._spent(run, lists), [], 0, False
        for item in sorted(could, key=lambda i: i["since"]):
            if item["status"] == "sent" or songs_ok and item["kind"] in ("sound", "timing"):
                fits.append(item)
                continue
            price = _price(run, item, lists)
            if spent is None or price is None:
                if blind:
                    fits.append(item)
                else:
                    unknown = True
            elif spent + price <= may + 1e-9:
                spent += price
                fits.append(item)
            else:
                over += price
        whole = max([usd for usd in gates.values() if usd] or [0])     # so one question is enough
        return fits, max(spent + over, whole) if over else 0, may, unknown

    def _spent(self, run, lists):
        """Dollars paid for or on their way; None when it cannot be told. An estimate that stands on
        an item with no job is not spent."""
        total = ladder.spent_usd(SimpleNamespace(items={
            name: i for name, i in list(run.items.items()) if i["jobs"]}))
        for item in list(run.items.values()) if total is not None else ():
            if item["kind"] not in ledger.KIE_KINDS or not item.get("request"):
                continue
            jobs = 0
            if item["status"] == "sent":           # spent_usd() has counted a price_usd once
                jobs = len(sender._jobs(item)) - ladder._number(item.get("price_usd"))
            elif item["status"] == "sending" or item["status"] == "ready" and self._in_air(run, item):
                jobs = 1
            if jobs:
                total += jobs * (_price(run, item, lists) or 0)
        return total

    def _no_elsewhere(self, run):
        """Did the client say No to a price another part asked about, with no other way on?"""
        limit, stopped = ladder.spend_limit_usd(run), False
        for base, gate in ((timings.MONEY, timings.FILES),
                           (reference_planner.MONEY, reference_planner.LIBRARY)):
            rec = _last(run, base)
            if not _on(rec) or rec["status"] == "open" and not rec.get("stopped"):
                continue                           # not asked, or not answered, or Yes
            if any(o.get("note") for o in rec["options"] if o["label"] == rec["answer"]):
                continue
            waits = limit is not None and run.items[gate]["status"] == "ready"
            stopped = bool(_pause(run, base, waits, "problem-more-money",
                                  lambda: _asked_again(run, base, limit))) or stopped
        return stopped

    # ── credits ─────────────────────────────────────────────────────────────
    def _balance(self, run, could):
        """Let go what the balance allows. True while a balance is waited for."""
        now, names = run.clock(), {self._here(run, i) for i in could}
        for key in [k for k in self.wants if k[0] == str(run.folder) and k not in names]:
            del self.wants[key]
        for key in names:
            self.wants.setdefault(key, now)
        (at, credits), rec = self.said, _last(run, CREDITS)
        read = [i for i in could if at >= self.wants[self._here(run, i)]]
        on = _on(rec)
        if on and rec["status"] == "answered" and not rec.get("resumed"):
            run.decision(rec["id"], resumed=True, resumed_at=round(now, 3))   # "I added credits"
            self.said = at, credits = float("-inf"), None                 # looked at once
        elif on and rec["status"] == "answered" and at >= (rec.get("resumed_at") or 0) and (
                credits is not None and credits <= 0):
            run.decision(rec["id"], over=True, retry=True)   # told it was done, and it is not
            on = False
        if not on:
            on = any(credits is not None and credits <= 0 or _refused(i) == 402 and (
                credits is None or i["refused"]["times"] > 1) for i in read)
        elif at >= (rec.get("resumed_at") or rec["opened_at"]) - .001 and (
                credits is not None and credits > 0):
            # there is something: everything is let go once, and what KIE takes ends the pause
            on = bool(read) or any(self._in_air(run, i) if i["status"] == "ready" else
                                   i["status"] == "sending" for i in run.items.values()) or any(
                _refused(i) == 402 and i["status"] in ("ready", "retry")
                for i in run.items.values())
            self._let_go(run, read)
            read = []
        was = _on(rec)
        _pause(run, CREDITS, on, "problem-credits-out", lambda: _problem(
            run, "problem-credits-out", "I added credits", TOP_UP))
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


def _asked_again(run, base, limit):
    """The card for the price the client said No to; nobody knows it when the lists have none."""
    if base == timings.MONEY:
        price = run.items[timings.FILES]["price_usd"]
    else:
        price = reference_planner.price(run, reference_planner.library(
            story._item_text(run.items[story.BIBLE]),
            story._item_text(run.items[reference_planner.PLAN]), run.order)[0])["usd"]
    return _more_money(run, price, limit) if price else _no_price(run, limit)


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
