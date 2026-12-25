"""ledger.py - the one story of a run, and the loop that carries every open run on.

<run folder>/ledger.jsonl    one line per event, only ever added to. What it says is what happened.
<run folder>/STATE.json      rebuilt from it after every line: every item, its status, what is next.
<run root>/open-runs.json    the run folders the engine still has to work.
<run root>/engine.lock       held by the one engine on this computer.

`factory.py resume` calls engine(). Each beat it opens the items that may start, looks after a
send the last engine died on, and gives every other file in this folder that has a `work(run)`
function one turn. `run` is a Ledger. work() must come back soon (a slow call goes on its own
thread) and says True while it still has something going for this run; when nobody has, and
nothing moved, the engine rests and the next `resume` looks again. When a work() breaks, its run
rests a minute and the client and the operator are told: _tell().

Only the program that holds engine.lock writes to a ledger that is open. Anything else hands its
news over in a file of its own, and a work() picks it up.
"""
from __future__ import annotations

import contextlib
import fcntl
import importlib
import json
import os
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

LEDGER, STATE, INDEX = "ledger.jsonl", "STATE.json", "open-runs.json"

#: The statuses, and the only moves between them.
MOVES = {
    "todo": ("writing", "ready"),                  # waits for something
    "writing": ("ready", "retry"),                 # a writer call is open
    "ready": ("sending",),                         # may be sent
    "sending": ("sent", "retry"),                  # about to be sent, and the ledger says so
    "sent": ("landed", "retry"),                   # KIE said yes and gave a task id
    "landed": ("checked", "check_failed"),         # the file is here
    "check_failed": ("retry", "waiting_client"),   # a check said no
    "waiting_client": ("ready", "done"),           # needs an approval, a money answer or a fix
    "checked": ("done",),                          # it passed
    "retry": ("writing", "ready"),                 # on the ladder
    "done": (),
}
#: The kinds KIE makes and bills. The others (text, check, cut, join) are the engine's own work.
KIE_KINDS = ("picture", "sound", "timing", "split", "clip", "repair")

LOST_SEND_WAIT_S = 120     # a send with no answer is sent again after this long
BEAT_S = 0.2
REST_S = 60                # a run whose work broke is left alone this long, then tried again
ITSELF = "engine"          # stands for the item in what is told of an error of the engine itself


class Ledger:
    """One run. `items` and `decisions` hold what the ledger says, by id; read them freely and
    change them only through the methods here."""

    def __init__(self, run_dir, clock=time.time):
        self.folder, self.clock = Path(run_dir).resolve(), clock
        self.path = self.folder / LEDGER
        self.order, self.items, self.decisions = {}, {}, {}
        self.changes = 0
        self.trouble = None                        # what _tell() has said and is not over yet
        self._lost, self._hello, self._lock = set(), [], threading.RLock()
        self._sending, self._leaving = 0, False    # paid jobs on their way to KIE; leave()
        told = self.path.read_bytes() if self.path.exists() else b""
        self._torn = bool(told) and not told.endswith(b"\n")
        for raw in told.split(b"\n"):
            try:
                line = json.loads(raw)
            except ValueError:                     # half a line from a power cut: it never happened
                continue
            self._apply(line)

    # ── writing ─────────────────────────────────────────────────────────────
    def move(self, item_id, *steps, **facts):
        """Move an item along MOVES; `facts` (note, cost, file, job ...) go with the last step."""
        with self._lock:
            item, lines = self.items[item_id], []
            was = item["status"]
            for to in steps:
                if to not in MOVES[was]:
                    raise ValueError("%s cannot go from %s to %s" % (item_id, was, to))
                if (to == "sent" and item["kind"] in KIE_KINDS
                        and not (facts.get("job") or {}).get("task_id")):
                    raise ValueError("%s is not sent until KIE gave a task id" % item_id)
                lines.append({"event": "move", "item": item_id, "from": was, "to": to})
                was = to
            lines[-1].update(facts)
            self._write(lines)

    def note(self, item_id, **facts):
        """Change what is known about an item (note, cost, waits_for, job ...), never its status."""
        if {"id", "status"} & set(facts):
            raise ValueError("a status changes only through move()")
        self.items[item_id]                        # an unknown id must not reach the file
        self._write([dict(facts, event="note", item=item_id)])

    def add(self, items):
        """More items for the same run: extra pictures, a repair, one more piece."""
        with self._lock:
            known = [i["id"] for i in items if i["id"] in self.items]
            if known:
                raise ValueError("already in the list: %s" % ", ".join(known))
            self._write([{"event": "add", "items": items}])

    def decision(self, decision_id, **facts):
        """Note a question for the client (kind, ask, status open/answered/closed, answer ...)."""
        self._write([dict(facts, event="decision", id=decision_id)])

    def log(self, event, **facts):
        """A line that changes no item, such as a memory reading."""
        self._write([dict(facts, event=event)])

    def send(self, item_id, post):
        """The one way to start a paid job: note it, ask KIE, note the task id.

        post() gives back the task id, or None when KIE said no (nothing was started; the item
        goes to `retry`). If post() raises, nobody knows what KIE did: the item stays `sending`
        and is looked after like a send an engine died on. Once the engine is leaving nothing is
        asked and the item stays `ready`.
        """
        with self._lock:
            if self._leaving:
                return None
            self.move(item_id, "sending")
            self._sending += 1
        told = self.items[item_id]["since"]
        try:
            task_id = post()
            if task_id is None:
                self.move(item_id, "retry")
            else:
                self.move(item_id, "sent", job={"task_id": task_id, "twin": False,
                                                "sent_at": told})
            return task_id
        except Exception as why:                   # noqa: BLE001 - any failure leaves the same doubt
            self._lost.add(item_id)
            self.note(item_id, error=repr(why))
            return None
        finally:
            with self._lock:
                self._sending -= 1

    def leave(self):
        """The engine wants to go. From here on no paid job is started, and it may not go while one is
        on its way: with the engine gone nobody notes KIE's yes, and the job would be paid again.
        A twin does not go through send(): the ladder's own list, when it is loaded, says which are."""
        twins = getattr(sys.modules.get(__package__ + ".ladder"), "_busy", ())
        with self._lock:
            self._leaving = True
            return not self._sending and str(self.folder) not in [run for run, _ in list(twins)]

    def land(self, item_id, file=None, **facts):
        """The item's file is here. Work the engine does itself has no job to send: from `ready`
        (or `writing`) it walks the same moves in one write."""
        walk = ("writing", "ready", "sending", "sent", "landed")
        status = self.items[item_id]["status"]
        steps = walk[walk.index(status) + 1:] if status in walk[:4] else ("landed",)
        self.move(item_id, *steps, file=None if file is None else str(file), **facts)

    def _write(self, lines, show=True):
        """Put the lines on the disk, and only then in `items` and STATE.json."""
        with self._lock:
            at = round(self.clock(), 3)
            lines = [dict({"at": at}, **line) for line in self._hello + lines]
            text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
            torn, self._torn = self._torn, True    # until the disk has said yes
            with open(self.path, "ab") as f:
                f.write((b"\n" if torn else b"") + text.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            self._torn, self._hello = False, []
            for line in lines:
                self._apply(line)
            if show:
                self._show()

    def _show(self):
        """STATE.json, one item to a line so a person can read it."""
        rows = ["%s: %s" % (json.dumps(key), "[\n  %s\n ]" % ",\n  ".join(
            json.dumps(row, ensure_ascii=False) for row in value) if isinstance(value, list)
            else json.dumps(value, ensure_ascii=False)) for key, value in self.state().items()]
        _replace(self.folder / STATE, "{\n %s\n}\n" % ",\n ".join(rows))

    def _apply(self, line):
        event = line["event"]
        facts = {k: v for k, v in line.items()
                 if k not in ("at", "event", "item", "from", "to", "job")}
        if event in ("plan", "add"):
            self.order = line.get("order", self.order)
            for item in line["items"]:
                self.items[item["id"]] = {
                    "id": item["id"], "kind": item["kind"], "waits_for": [], "status": "todo",
                    "tries": 0, "jobs": [], "file": None, "cost": 0, "note": "",
                    "since": line["at"], **item}
        elif event == "decision":
            self.decisions.setdefault(line["id"], {"id": line["id"]}).update(facts)
        elif event in ("move", "note"):
            item = self.items[line["item"]]
            item.update(facts)
            if "job" in line:
                item["jobs"] = item["jobs"] + [line["job"]]
            if event == "move":
                item.update(status=line["to"], since=line["at"])
                item["tries"] += line["to"] == "retry"
        else:
            if event == "trouble":                 # about no item, so nothing has moved
                self.trouble = dict(facts, at=line["at"]) if facts.get("parts") else None
            return
        self.changes += 1

    # ── reading ─────────────────────────────────────────────────────────────
    def state(self):
        """What STATE.json holds. A part is an item that counts (planner.py says which)."""
        with self._lock:
            items, trouble = list(self.items.values()), self.trouble
        parts = [i["status"] == "done" for i in items if i.get("counted", True)]
        doc = {"run": self.folder.name, "next": "", "done": sum(parts), "total": len(parts),
               "decisions": list(self.decisions.values()), "items": items}
        if trouble:
            doc["trouble"] = trouble["parts"]
        doc["next"] = next_line(doc)
        return doc

    def finished(self):
        return bool(self.items) and all(i["status"] == "done" for i in list(self.items.values()))

    def can_start(self, item):
        """Is everything this item waits for there? Most items need it done. A look, word timings,
        and a picture made from a face picture start as soon as it has landed. An id that is not
        an item is a question to the client, and that needs an answer."""
        for name in item["waits_for"]:
            other = self.items.get(name)
            if other is None:
                if self.decisions.get(name, {}).get("status", "open") == "open":
                    return False
                continue
            early = (item["kind"] in ("check", "timing")
                     or item["kind"] == other["kind"] == "picture")
            if other["status"] not in (("landed", "checked", "done") if early else ("done",)):
                return False
        return True

    # ── one beat of the engine ──────────────────────────────────────────────
    def take_over(self):
        """The first thing an engine does with a run: sort out what the last one died on. Its own
        "engine" line goes in front of the first thing it changes, so a look that changes nothing
        leaves nothing behind."""
        self._hello = [{"event": "engine", "pid": os.getpid()}]
        self._show()
        for item in list(self.items.values()):
            name, status, paid = item["id"], item["status"], item["kind"] in KIE_KINDS
            if status == "sending" and paid:
                self._lost.add(name)               # did KIE say yes? Nobody noted it
            elif status == "writing":
                self.move(name, "retry")           # the call died with the engine
            elif status in ("sending", "sent") and not paid:
                self.move(name, "retry", "ready")  # the engine's own work: just do it again

    def beat(self, parts):
        """One turn. True while something is still going."""
        self._leaving = False
        looks = {}
        for item in list(self.items.values()):
            if "checks" in item:
                looks.setdefault(item["checks"], []).append(item)
        for item in list(self.items.values()):
            name, status = item["id"], item["status"]
            if status == "todo" and item["kind"] != "text" and self.can_start(item):
                self.move(name, "ready")
            elif status == "landed" and all(k["status"] == "done" for k in looks.get(name, ())):
                self.move(name, "checked", "done")
            elif status == "checked":
                self.move(name, "done")
        for name in sorted(self._lost):
            item = self.items[name]
            if item["status"] == "sending":
                if self.clock() - item["since"] < LOST_SEND_WAIT_S:
                    continue
                self.note(name, possible_double_send=True)
                self.move(name, "retry", "ready")
            self._lost.discard(name)
        going = bool(self._lost)
        for work in parts:
            going = bool(work(self)) or going
        return going


def next_line(state):
    """What is next, in one plain sentence or two. STATE.json and every screen say these words."""
    from intake_preflight import factory
    if state["items"] and all(i["status"] == "done" for i in state["items"]):
        return factory.client_message("next-done")["what_went_wrong"]
    if state.get("trouble"):
        return " ".join(state["trouble"][part] for part in factory.CLIENT_MESSAGE_PARTS)
    asks = [d for d in state["decisions"] if d.get("status") == "open"]
    for ask in asks:
        if ask.get("kind") == "problem":
            return factory.client_message("next-problem", {"ask": ask["ask"]})["what_went_wrong"]
    for ask in sorted(asks, key=lambda d: d.get("kind") != "money"):
        return factory.client_message("waiting-for-answer", {"ask": ask["ask"]})["what_went_wrong"]
    if any(i["status"] in ("check_failed", "retry") for i in state["items"]):
        return factory.client_message("next-check-failed")["what_went_wrong"]
    return factory.client_message("next-parts-done", {"done": state["done"],
                                                      "total": state["total"]})["what_went_wrong"]


# ── the run root: the open runs and the one engine ──────────────────────────

def run_root():
    """Where the skill keeps its runs today (timer-artifacts/README.md, cc_sync.py)."""
    home = os.environ.get("OPENCLAW_HOME", "").strip() or os.path.join(
        os.path.expanduser("~"), ".openclaw")
    return Path(home) / "drama-runs"


@contextlib.contextmanager
def _locked(name, wait=True):
    """Hold a lock file in the run root; gives False when `wait` is off and another holds it."""
    run_root().mkdir(parents=True, exist_ok=True)
    fd = os.open(str(run_root() / name), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            mine = True
        except BlockingIOError:
            mine = False
        yield mine
    finally:
        os.close(fd)                               # this lets the lock go, and so does a kill


def _replace(path, text):
    """Swap a file in one step, so a reader never sees half of it. Each write has a scratch file of
    its own: with one name for all, two writers of one run take it from each other."""
    new = path.with_name("%s.%s.tmp" % (path.name, uuid.uuid4().hex))
    try:
        new.write_text(text, encoding="utf-8")
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)                # still there only when the disk said no


def open_runs():
    """The run folders the engine still has to work, oldest first."""
    try:
        return json.loads((run_root() / INDEX).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except ValueError:                             # damaged: every run of ours in the root, then
        return sorted(str(p.parent) for p in run_root().glob("*/" + LEDGER))


def _list_run(run_dir, wanted):
    folder = str(Path(run_dir).resolve())
    with _locked(INDEX + ".lock"):
        runs = open_runs()
        if (folder in runs) != wanted:
            runs = runs + [folder] if wanted else [r for r in runs if r != folder]
            _replace(run_root() / INDEX, json.dumps(runs, indent=1) + "\n")


def open_run(run_dir):
    _list_run(run_dir, True)


def start(run_dir, order, items, clock=time.time):
    """Write a new run: the order and every item in one line, then STATE.json. Nothing has been
    sent yet. Calling it again for the same run changes nothing."""
    folder = Path(run_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    open_run(folder)                               # listed first, so a crash here loses no run
    with _locked(INDEX + ".lock"):
        if not (folder / LEDGER).exists():
            run = Ledger(folder, clock)
            run.path = folder / (LEDGER + ".new")  # the engine sees all of it or none of it
            run.path.unlink(missing_ok=True)
            run._write([{"event": "plan", "order": order, "items": items}], show=False)
            os.replace(run.path, folder / LEDGER)
            run._show()
    return Ledger(folder, clock)


# ── an error of the engine itself (R-ERR-3) ─────────────────────────────────

def _tell(run, detail):
    """A part of the engine broke, and no item is to blame. The client reads the safe message at once
    and the follow-up after 15 minutes, in `next`; the operator gets one line for each, with `detail`.

    The run's own ledger says it first, with the moment; then the line of that moment is written,
    unless it is there. So a kill, or a new engine every minute, loses nothing and says nothing twice.
    The helpers of factory.py open a Ledger of their own, so they get no item to move and nobody else
    writes meanwhile: what was sent stays sent, and `run` knows all that the disk does."""
    from intake_preflight import factory
    now, report = round(run.clock(), 3), run.folder / factory.OPERATOR_REPORT

    def say(code, first):
        told = factory.client_message(code, settings=run.order)
        run.log("trouble", at=now, first=first,
                parts={part: told[part] for part in factory.CLIENT_MESSAGE_PARTS})

    if not run.trouble:
        say("problem-unknown", now)
    first = run.trouble["first"]
    stuck = next((i["id"] for i in list(run.items.values())
                  if i["status"] in factory.STUCK_STATUSES), None)
    if run.trouble["at"] == first:
        if not _told(report, first, "unknown-error"):
            factory.unknown_error(run.folder, ITSELF, detail, clock=lambda: first)
        if stuck is None or now - first < factory.TROUBLE_WAIT_S:
            return
        say("problem-still-stuck", first)
    at = run.trouble["at"]
    _row(run, item=stuck, detail=detail, first_seen=first, status="stuck",
         follow_up_sent=_told(run.folder.joinpath(*factory.CLIENT_NOTICES), at, "client"),
         operator_notified=_told(report, at, "still-stuck"))
    with run._lock:
        factory.trouble_tick(run.folder, lambda: at)


def _told(path, at, what):
    """Is the line of this moment in the file? Each line there starts with its moment."""
    return path.exists() and any(
        line.startswith('{"at": %r,' % float(at)) and '"%s"' % what in line
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines())


def _row(run, **row):
    """Put the engine's row in the list trouble_tick() goes by, or take it out."""
    from intake_preflight import factory
    mine = "trouble-" + ITSELF
    factory._trouble_save(run.folder, [
        r for r in factory._trouble_load(run.folder) if r.get("id") != mine] + (
            [dict(row, id=mine)] if row else []))


def _workers():
    """The work() of every file in this folder that has one."""
    found = []
    for path in sorted(Path(__file__).parent.glob("*.py")):
        if path.stem not in ("__init__", "ledger"):
            part = importlib.import_module("%s.%s" % (__package__, path.stem))
            if hasattr(part, "work"):
                found.append(part.work)
    return found


def engine(clock=time.time, sleep=time.sleep):
    """Work every open run until nothing can move by itself. Gives back {run folder: its state},
    or None at once when another engine holds the lock."""
    told = {}
    while True:
        with _locked("engine.lock", wait=False) as mine:
            if not mine:
                return None
            listed = _work_open_runs(told, clock, sleep)
        if open_runs() == listed:                  # else a run was added while we let go
            return told


def _work_open_runs(told, clock, sleep):
    parts, runs, resting = _workers(), {}, {}
    while True:
        listed, moved, going = open_runs(), False, False
        for folder in listed:
            if clock() < resting.get(folder, 0) or not os.path.exists(os.path.join(folder, LEDGER)):
                continue                           # it broke just now, or its drive is away
            try:
                if folder not in runs:
                    run = Ledger(folder, clock)
                    run.take_over()
                    runs[folder] = run
                run = runs[folder]
                changes = run.changes
                going = run.beat(parts) or going
                if run.trouble:                    # every part had its turn: it is fixed
                    _row(run)
                    run.log("trouble", parts=None)
                moved = moved or run.changes != changes
                told[folder] = run.state()
                if run.finished():
                    _list_run(folder, False)
            except Exception as why:               # noqa: BLE001 - one bad run never stops the others
                resting[folder] = clock() + REST_S
                told[folder] = {"run": Path(folder).name, "error": repr(why)}
                print("engine: %s: %r" % (folder, why), file=sys.stderr)
                try:
                    run = runs.get(folder) or Ledger(folder, clock)
                    _tell(run, "%r\n%s" % (why, traceback.format_exc(limit=-3)))
                    for work in parts:             # the client reads it there, if its turn never came
                        if work.__module__ == __package__ + ".progress":
                            work(run)
                except Exception as worse:         # noqa: BLE001 - no ledger, no place to say it in
                    print("engine: %s: telling it: %r" % (folder, worse), file=sys.stderr)
        if not moved:
            if not going and all(run.leave() for run in runs.values()):
                return listed
            sleep(BEAT_S)
