"""budget_guard.py - one budget for every paid test: $20 in total, and no video above 480P (R-TEST-1).

    budget_guard.new(folder)                once, before the first paid test: an empty spend ledger
    guard = budget_guard.Guard(folder)      every paid test, always with that same folder
    guard.run(plan, make)                   the tests of a plan, in its order
    guard.report()                          what was spent, and every test that was left out and why

A plan is data. The tests, their order, their prices and their set-asides are never typed in here:
    [{"test": "<name>", "jobs": [{"request": {...}, "aside_usd": "0.125"}, ...]}, ...]
`request` is what KIE is sent ({"model", "input"}), or the body of a writer, checker or vision call
({"model", "messages"}): those count too. The price is the one of the model lists. `aside_usd` is the
most a job can cost, for one that has no price there. It counts until the first job of that kind has
said its `creditsConsumed`, so the smallest one goes first in the plan.

make(job, number) makes one call. Its price is on the disk before make() starts, so a kill can never
lose a cost, and it stays there until guard.paid(number, ...) says what the call has really cost. A call
nobody knows the end of is a call that was paid for.

shortcut: the ledger is one file on one disk. A test on another computer needs this folder there, and
no other test open meanwhile. begin() looks whether a whole test fits but keeps no money back for it:
of two tests started at the same moment, one can be stopped half way.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace

from .. import eyes, ladder, pauses, roads, sender, tv_drama, writers

UNIT = 10_000                      # money is counted in whole units: hundredths of a cent
CAP = 20 * UNIT                    # Trevor's number, for all paid tests together
SIZE = "480P"
#: Makers the model lists do not have, and that make no test video: the songs, and the mouth repair.
#: OmniHuman has one size (720P) and no field for it; the join scales it to the video (R-LIP-3).
NO_VIDEO = (tv_drama.MODEL_SCORE, "omnihuman-2-0")

LEDGER, FIRST = "paid-tests.jsonl", {"ledger": "paid tests"}
#: Every way the engine makes a paid call, as it is without the guard.
DOORS = sender.Sender._ask, writers._stream, eyes._ask, roads._tiny


class Refused(Exception):
    """The call was not made. The words say why."""


def new(folder):
    """An empty spend ledger. It refuses to write over one that is there."""
    with open(Path(folder) / LEDGER, "xb") as file:
        file.write(json.dumps(FIRST).encode() + b"\n")
        file.flush()
        os.fsync(file.fileno())


# ── money ───────────────────────────────────────────────────────────────────

def _amount(value):
    with contextlib.suppress(InvalidOperation):
        found = Decimal(str(value))
        if found.is_finite() and found >= 0:
            return found
    raise Refused("%r is no amount of money" % (value,))


def _units(usd):
    """Dollars in whole units, rounded up. Beyond the 9th digit is the dust of a float division
    (0.1 + 0.2), not part of a price; money itself never goes through a float."""
    usd = _amount(usd)
    return max(1, int((round(usd, 9) * UNIT).to_integral_value(ROUND_CEILING))) if usd else 0


def _usd(units):
    return "%d.%04d" % divmod(max(0, units), UNIT)


def _price(book, job):
    """(the units one job counts for, whose number that is, what makes another job like this one)."""
    asked = job["request"]
    model, given, lists = asked["model"], asked.get("input") or {}, ladder._catalogs()
    size, length = given.get("resolution"), ladder._length_s(job)
    picture = ladder._row(lists, "image", model)
    if ("messages" not in asked and size != SIZE and (size or model not in NO_VIDEO)
            and not picture and not ladder._row(lists, "audio", model)):
        raise Refused("%s is asked for %s, and every test video is made at %s" % (
            model, size or "no size", SIZE))
    like = [model, size, length]
    # what a job costs that is billed by the second teaches nothing about one of another length
    paid = {n: {"cost": was["credits"], "request": asked} for n, was in book.jobs.items()
            if was.get("credits") and was["like"] == like and (picture or length)}
    # "timing" is the kind for which the price reader also looks in the list of the sound makers
    usd = pauses._price(SimpleNamespace(items=paid), {
        "kind": "timing", "request": {"model": model, "input": given}}, lists)
    if usd:                                        # a price of 0 is a price nobody has filled in
        return _units(usd), "price", like
    aside = _units(job.get("aside_usd") or 0)
    if not aside:
        raise Refused("nobody knows what %s costs, and nothing is set aside for it" % model)
    return aside, "set-aside", like


# ── the guard ───────────────────────────────────────────────────────────────

class Guard:
    def __init__(self, folder):
        self.path = Path(folder) / LEDGER

    @contextlib.contextmanager
    def _book(self):
        """The ledger, read whole and held: no other test program reads or writes it meanwhile. A
        ledger that is gone or damaged stops all spending. It is never a new $20."""
        try:
            file = open(self.path, "r+b")
        except OSError as why:
            raise Refused("the spend ledger cannot be opened: %s" % why) from why
        with file:                                 # closing it lets the lock go, and so does a kill
            fcntl.flock(file, fcntl.LOCK_EX)
            told = file.read()
            whole = told.rfind(b"\n") + 1
            file.truncate(whole)                   # half a line from a power cut: nothing was sent yet
            file.seek(whole)
            book = SimpleNamespace(jobs={}, left={})

            def learn(line):
                if "test" in line:                 # a call, before it is made
                    if line["job"] != len(book.jobs) + 1:
                        raise ValueError("a call is missing")
                    book.jobs[line["job"]] = line
                elif "job" in line:                # what became known about it later
                    book.jobs[line["job"]].update(line)
                elif "left_out" in line:
                    book.left[line["left_out"]] = line["why"]
                else:
                    book.left.pop(line["begin"], None)

            def write(**line):
                file.write(json.dumps(line, ensure_ascii=False).encode() + b"\n")
                file.flush()
                os.fsync(file.fileno())
                learn(line)

            try:
                first, *lines = map(json.loads, told[:whole].splitlines())
                if first != FIRST:
                    raise ValueError("this is not a spend ledger")
                for line in lines:
                    learn(line)
            except (ValueError, KeyError, TypeError) as why:
                raise Refused("the spend ledger is damaged: %r" % why) from why
            book.write = write
            yield book

    @staticmethod
    def _leave_out(book, test, why):
        if book.left.get(test) != str(why):
            book.write(left_out=test, why=str(why))

    @staticmethod
    def _fits(book, units):
        left = CAP - sum(job["units"] for job in book.jobs.values())
        if units > left:
            raise Refused("it needs $%s and $%s of the $%d is left" % (
                _usd(units), _usd(left), CAP // UNIT))

    def _add(self, test, job):
        """Write the price of one call down, or refuse the call. Gives back its number."""
        with self._book() as book:
            try:
                units, by, like = _price(book, job)
                self._fits(book, units)
            except Refused as why:
                self._leave_out(book, test, why)
                raise
            number = len(book.jobs) + 1
            book.write(job=number, test=test, like=like, units=units, by=by)
            return number

    def begin(self, test, jobs=(), ceiling_usd=0):
        """May this test start? One that does not fit as a whole is not run. `ceiling_usd` is the
        planned ceiling of a test whose jobs nobody knows beforehand."""
        with self._book() as book:
            try:
                self._fits(book, max(_units(ceiling_usd), sum(_price(book, job)[0] for job in jobs)))
            except Refused as why:
                self._leave_out(book, test, why)
                return False
            book.write(begin=test)
            return True

    def send(self, test, job, make):
        """One paid call: first its price, then make(number). Gives back what make() does."""
        return make(self._add(test, job))

    def paid(self, number, credits=None, usd=None):
        """What a call has really cost, higher or lower than its price: `credits` as KIE's
        creditsConsumed says it, `usd` as the answer of a model says it. usd=0 is for a call KIE said
        no to. With None nobody knows, and the price stays."""
        if credits is not None:
            usd = _amount(credits) * _amount(ladder._credits_usd())
        if usd is not None:
            units = _units(usd)
            with self._book() as book:
                if number not in book.jobs:
                    raise Refused("there is no call number %r" % (number,))
                book.write(job=number, units=units, credits=credits)

    def run(self, plan, make):
        """Every test of a plan that fits. One that is refused a call half way stops there."""
        for row in plan:
            if self.begin(row["test"], row["jobs"]):
                with contextlib.suppress(Refused):
                    for job in row["jobs"]:
                        self.send(row["test"], job, lambda number: make(job, number))
        return self.report()

    def report(self):
        """All tests of all programs so far, in dollars."""
        with self._book() as book:
            tests = {}
            for job in book.jobs.values():
                tests.setdefault(job["test"], []).append(job["units"])
            spent = sum(map(sum, tests.values()))
            return {"spent_usd": _usd(spent), "left_usd": _usd(CAP - spent),
                    "tests": {test: {"calls": len(units), "usd": _usd(sum(units))}
                              for test, units in tests.items()},
                    "left_out": dict(book.left)}

    # ── a whole order as a test ─────────────────────────────────────────────

    def engine(self, test, asides):
        """From now on, until this program ends, every paid call the engine makes in it goes through
        the guard, for this test. `asides` is {model: the most one call to it can cost, in dollars},
        for the writers, the checkers, the eyes and every KIE model without a price. What is refused
        waits and is asked for again, as when KIE has no credits: it is up to the test to stop.
        shortcut: a writer's stream does not say what it cost, so each such call stays at its
        set-aside. The timer that wakes the engine must be off, or an engine without a guard goes on
        with the order; and the session road (a chat's own helpers) is not seen here. Put on twice in
        one program, the one put on last is the one on the doors."""
        kie, stream, look, tiny = DOORS

        def add(request, error):
            try:
                return self._add(test, {"request": request, "aside_usd": asides.get(request["model"])})
            except Refused as why:
                raise error("the budget of the paid tests: %s" % why) from why

        def kie_door(part, run, command, *args, **more):
            if command != "cmd_submit":
                got = kie(part, run, command, *args, **more)
                if command == "cmd_save":
                    self._came_home(args[0], got)
                return got
            try:
                number = add(args[0], Refused)
            except Refused as why:
                return {"state": "fail", "data": {}, "saved_paths": [],
                        "error": {"code": 402, "msg": str(why)}}
            got = kie(part, run, command, *args, **more)
            code = (got.get("error") or {}).get("code") or got["state"]
            if got["state"] == "queued":
                with self._book() as book:
                    book.write(job=number, task=got["task_id"])
            elif got["state"] != "success" and code not in sender.NO_ANSWER:
                self.paid(number, usd=0)           # KIE said no: nothing was started
            return got

        def stream_door(url, headers, body, *more):
            number = add(body, writers.Stuck)
            try:
                return stream(url, headers, body, *more)
            except writers._Busy as busy:
                if busy.status == 429:
                    self.paid(number, usd=0)
                raise

        def look_door(cfg, *asked):
            number = add({"model": cfg["model"], "messages": asked}, eyes._Again)
            words, usd = look(cfg, *asked)
            self.paid(number, usd=usd or None)     # a road that says 0 bills somewhere else
            return words, usd

        def tiny_door(url, headers, model, *more):
            try:
                add({"model": model, "messages": more}, Refused)
            except Refused as why:
                return False, str(why)
            return tiny(url, headers, model, *more)

        sender.Sender._ask, writers._stream, eyes._ask, roads._tiny = (
            kie_door, stream_door, look_door, tiny_door)

    def _came_home(self, task, got):
        """KIE says what a job has cost once it is over. 0 is only believed of one that failed."""
        credits = got.get("credits_consumed")
        if credits or credits == 0 and got["data"].get("state_raw") == "fail":
            with self._book() as book:
                mine = [n for n, job in book.jobs.items() if job.get("task") == task]
            for number in mine:
                self.paid(number, credits=credits)
