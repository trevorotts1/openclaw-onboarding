"""Decisions: one question to the person, in one shape everywhere, and the first answer wins (R29, R30).

    book = Decisions(run_dir, folder.ledger)          # the runner's main loop holds one
    opened = book.open("picture_fix", "picture/slide-014", "Slide 14 keeps spelling 'Blueprint' wrong.",
                       choices, recommended="A", blocks=["picture/slide-014"])
    opened.token                                      # 32 random bytes, for the page at /d/<token>
    opened.decision                                   # the one shape in 04 Part 4

    try:
        book.answer_by_token(token, "B", answered_from="page")   # the page needs no session
    except AlreadyAnswered as late:
        show(str(late))                               # Already answered: B.

    book.tick()          # each turn of the runner: pick at 15 minutes and send due reminders

decisions.jsonl gets one line each time a question is opened or answered; the last line for the same
id and unit counts. Every line has the shape in 04 Part 4.

The 15 minute timer is on by default (owner decision D5). RUN.json may hold "pick_for_me": false, or
the caller may pass pick_for_me=False, to turn it off. It is never on for a person_only decision:
those are the seven in PERSON_ONLY below and one more unit_fix opened with person_only=True (the
third time). The timer can never publish a page. Reminders go out on the cadence in R30: every 15
minutes for the first 2 hours (8), then every 12 hours for 2 days (4 more), then none.

The decision page token is 32 random bytes, good for one decision on one run. Only its SHA-256 is
kept, in decision-tokens.json beside decisions.jsonl. A link stops working when its question is
answered, when the question is opened again, or after 7 days.
"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import ledger as _ledger
from .run_folder import save as _save_file

DECISIONS_FILE = "decisions.jsonl"
TOKENS_FILE = "decision-tokens.json"
LOCK_FILE = "decisions.lock"
STATES = ("open", "answered", "picked_for_you")
PERSON_PLACES = ("chat", "terminal", "card", "page")
PICKED_NOTE = "picked for you"

# The 17 the system may ask (04 Part 4), in its order.
DECISION_IDS = ("build_it", "missing_tool", "slow_provider", "upload_problem", "proof_missing",
                "credits_out", "key_refused", "key_cap", "over_budget", "picture_fix", "copy_fix",
                "unit_fix", "connect_pages", "publish_pages", "crash_loop", "test_decks_go", "stop")
# The seven the timer never answers (R30, 04 Part 4).
PERSON_ONLY = frozenset({"build_it", "credits_out", "key_refused", "key_cap", "over_budget",
                         "stop", "test_decks_go"})

AUTO_PICK_AFTER_SECONDS = 900          # 15 minutes (R30, D5)
TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60   # 7 days (04 Part 4)
_TOKEN_BYTES = 32
# R30: every 15 minutes for the first 2 hours, then every 12 hours for 2 days.
REMINDER_SECONDS = tuple(m * 60 for m in (15, 30, 45, 60, 75, 90, 105, 120,
                                          840, 1560, 2280, 3000))

_UNIT_NAME = re.compile(r"[a-z0-9_]+/[a-z0-9][a-z0-9_-]*")


@dataclass(frozen=True)
class Opened:
    """A decision that is now open, and the token for its page link."""
    decision: Dict[str, Any]
    token: str


class AlreadyAnswered(RuntimeError):
    """Another place answered first. `.decision` holds the answer that counts; str() is for the screen."""

    def __init__(self, decision: Mapping[str, Any]) -> None:
        self.decision = dict(decision)
        super().__init__(already_answered_text(decision))


class TokenInvalid(ValueError):
    """The link is not for a question in this run."""


class TokenExpired(TokenInvalid):
    """The link is over 7 days old."""


def person_only(decision_id: str) -> bool:
    """True for the seven the timer never answers."""
    return decision_id in PERSON_ONLY


def new_token() -> str:
    """32 random bytes, safe in a link."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def page_path(token: str) -> str:
    """Where the decision page lives for this token (the mini app route is /d/<token>)."""
    return f"/d/{token}"


def already_answered_text(decision: Mapping[str, Any]) -> str:
    """The one line the other places show once any place has answered."""
    return f"Already answered: {decision['answer']}."


def note(decision: Mapping[str, Any]) -> Optional[str]:
    """The one-line note for a timer pick (listed on the delivery receipt); None for a person's answer."""
    return PICKED_NOTE if decision.get("state") == "picked_for_you" else None


def timer_may_answer(decision: Mapping[str, Any]) -> bool:
    """May the 15 minute timer record the recommended answer for this decision?"""
    if decision.get("id") in PERSON_ONLY or decision.get("person_only"):
        return False
    if decision.get("auto_pick_after_seconds") is None:
        return False
    chosen = _by_key(decision.get("choices") or (), decision.get("recommended"))
    if chosen is None:
        return False
    if decision.get("id") == "publish_pages" and not _is_not_yet(chosen):
        return False
    return True


def watchdog_owned(decision: Mapping[str, Any]) -> bool:
    """The crash_loop question belongs to the watchdog's progress close, not to any timer
    that ticks beside it (the runner, another door, a re-check). A plain Decisions.tick()
    with no owner passed still picks it, as the catalogue promise says."""
    return decision.get("id") == "crash_loop" and decision.get("unit") in (None, "run")


def lane_waited(decision: Mapping[str, Any]) -> bool:
    """Questions whose opener waits inside its own work and ticks the timer itself:
    the picture check's picture_fix and the page install's two whole-run questions.
    Anybody else ticking them puts a second hand on a waiting lane's question."""
    return decision.get("id") in ("connect_pages", "publish_pages", "picture_fix")


def others_question(decision: Mapping[str, Any]) -> bool:
    """A question some other program owns and times; a bystander tick must leave it alone,
    picks and ledger lines included."""
    return watchdog_owned(decision) or lane_waited(decision)


def waiting_units(decisions: Iterable[Mapping[str, Any]]) -> set:
    """Every unit held back right now: the `blocks` of each open decision. Everything else keeps going."""
    return {unit for decision in decisions if decision.get("state") == "open"
            for unit in decision.get("blocks", ())}


def pick_for_me(run_dir: Path) -> bool:
    """The plan screen's setting. On unless RUN.json says "pick_for_me": false."""
    try:
        run = json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return run.get("pick_for_me", True) is not False


_run_setting = pick_for_me


class Decisions:
    """decisions.jsonl in one run folder. Open, answer, tick; the first answer wins across processes."""

    def __init__(self, run_dir: Path, ledger: Any = None, *, pick_for_me: Optional[bool] = None,
                 clock: Optional[Callable[[], datetime]] = None,
                 auto_pick_after_seconds: int = AUTO_PICK_AFTER_SECONDS) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.ledger = ledger
        self._pick = _run_setting(self.run_dir) if pick_for_me is None else bool(pick_for_me)
        self.clock = clock if clock is not None else (lambda: _ledger.now())
        self.auto_pick_after_seconds = auto_pick_after_seconds

    # ---- what the doors and the runner call ----------------------------------------------------------------

    def open(self, decision_id: str, unit: str, question: str, choices: Sequence[Mapping[str, Any]],
             recommended: Optional[str] = None, *, blocks: Iterable[str] = (), person_only: bool = False,
             allow_typed_answer: bool = True, now: Optional[datetime] = None) -> Opened:
        """Open one decision. Writes its line to decisions.jsonl and the token to decision-tokens.json."""
        if decision_id not in DECISION_IDS:
            raise ValueError(f"there is no decision named {decision_id!r}")
        unit = _words("run" if unit is None else unit, "unit")
        question = _words(question, "question")
        options, recommended = _choices(decision_id, choices, recommended)
        blocked = _blocks(blocks)
        is_person = decision_id in PERSON_ONLY or bool(person_only)
        when = self._now(now)
        opened_at = when.isoformat(timespec="seconds")
        run = _run_id(self.run_dir)
        auto = None if (is_person or not self._pick) else self.auto_pick_after_seconds
        record: Dict[str, Any] = {
            "id": decision_id, "unit": unit, "run": run, "state": "open", "opened_at": opened_at,
            "question": question, "choices": options, "recommended": recommended,
            "auto_pick_after_seconds": auto, "person_only": is_person,
            "allow_typed_answer": bool(allow_typed_answer), "blocks": blocked,
            "answer": None, "answered_at": None, "answered_by": None, "answered_from": None,
        }
        token = new_token()
        with _locked(self.run_dir):
            latest = _load(self.run_dir)
            if (decision_id, unit) in latest and latest[(decision_id, unit)][0]["state"] == "open":
                raise ValueError(f"{decision_id} is already open for {unit}")
            offset = _append(self.run_dir / DECISIONS_FILE, record)
            entries = _load_tokens(self.run_dir)
            entries[_hash(token)] = {
                "id": decision_id, "unit": unit, "run": run, "opened_at": opened_at,
                "expires_at": (when + timedelta(seconds=TOKEN_TTL_SECONDS)).isoformat(timespec="seconds"),
                "offset": offset,
            }
            _save_file(self.run_dir, TOKENS_FILE, json.dumps(entries, indent=1))
        self._say("decision_opened", record, offset, id=decision_id)
        return Opened(record, token)

    def answer(self, decision_id: str, unit: str, choice: str, *, answered_from: str,
               answered_by: str = "person", now: Optional[datetime] = None) -> Dict[str, Any]:
        """Record a person's answer. First answer wins: a later one raises AlreadyAnswered."""
        unit = "run" if unit is None else unit  # a whole-run question may be written with unit null
        if answered_from not in PERSON_PLACES:
            raise ValueError(f"a person answers from one of {PERSON_PLACES}, not {answered_from!r}")
        answered_by = _words(answered_by, "answered_by")
        when = self._now(now)
        stamp = when.isoformat(timespec="seconds")
        with _locked(self.run_dir):
            found = _load(self.run_dir).get((decision_id, unit))
            if found is None:
                raise ValueError(f"there is no decision {decision_id!r} for {unit}")
            rec, offset = found
            if rec["state"] != "open":
                raise AlreadyAnswered(rec)
            answer = _check_answer(rec, choice)
            updated = dict(rec, state="answered", answer=answer, answered_at=stamp,
                           answered_by=answered_by, answered_from=answered_from)
            _append(self.run_dir / DECISIONS_FILE, updated)
        self._say("decision_answered", updated, offset, id=decision_id, answer=answer)
        return updated

    def answer_by_token(self, token: str, choice: str, *, answered_from: str = "page",
                        answered_by: str = "person", now: Optional[datetime] = None) -> Dict[str, Any]:
        """Answer through a decision page link. Needs no session and no runner: the file is the record."""
        when = self._now(now)
        entry = self._token_entry(token)
        if entry is None:
            raise TokenInvalid("that link is not for a question in this run")
        if when > _parse(entry["expires_at"]):
            raise TokenExpired("that link stopped working after seven days")
        found = _load(self.run_dir).get((entry["id"], entry["unit"]))
        if found is None or found[1] != entry.get("offset"):
            raise TokenInvalid("that link was for a question that is no longer the same one")
        return self.answer(entry["id"], entry["unit"], choice, answered_from=answered_from,
                           answered_by=answered_by, now=when)

    def resolve_token(self, token: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """The decision a page link points at, or None if unknown, reopened, or over 7 days.

        A page that opens an answered link still gets the record, so it can show "Already answered: B.".
        """
        when = self._now(now)
        entry = self._token_entry(token)
        if entry is None or when > _parse(entry["expires_at"]):
            return None
        found = _load(self.run_dir).get((entry["id"], entry["unit"]))
        if found is None or found[1] != entry.get("offset"):
            return None
        return found[0]

    def tick(self, now: Optional[datetime] = None, *,
             leave_alone: Optional[Callable[[Mapping[str, Any]], bool]] = None,
             only: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        """One turn of the runner's loop.

        Picks the recommended answer for every open decision whose 15 minutes are up; sends any reminders
        that are due; and writes the ledger line for an answer another program put in decisions.jsonl.
        Returns the events it wrote, each with `event`, `id`, `unit` and its own fields.
        `leave_alone` marks questions another program owns and times: this tick neither picks
        them nor writes their ledger or reminder lines. With none passed, every question is
        this book's to tick, as the catalogue promise says.
        `only` names the decision ids this caller owns and times (a waiting lane names its own
        question); every other question is left exactly as it is, picks and ledger lines alike.
        """
        when = self._now(now)
        stamp = when.isoformat(timespec="seconds")
        events: List[Dict[str, Any]] = []
        new_picks: List[Dict[str, Any]] = []
        wanted = None if only is None else set(only)
        with _locked(self.run_dir):
            records = _load(self.run_dir)
            if self._pick:
                for key, (rec, offset) in list(records.items()):
                    if leave_alone is not None and leave_alone(rec):
                        continue
                    if wanted is not None and rec["id"] not in wanted:
                        continue
                    if rec["state"] != "open" or not timer_may_answer(rec):
                        continue
                    age = (when - _parse(rec["opened_at"])).total_seconds()
                    if age < rec["auto_pick_after_seconds"]:
                        continue
                    picked = dict(rec, state="picked_for_you", answer=rec["recommended"], answered_at=stamp,
                                  answered_by="timer", answered_from="timer")
                    _append(self.run_dir / DECISIONS_FILE, picked)
                    records[key] = (picked, offset)
                    new_picks.append(picked)
            if self.ledger is None:
                return [{"event": "picked_for_you", "id": rec["id"], "unit": rec["unit"],
                         "answer": rec["answer"], "note": PICKED_NOTE, "at": rec["answered_at"]}
                        for rec in new_picks]
            lines = _ledger.read_lines(self.run_dir / _ledger.LEDGER_FILE)
            ordinals = _state_ordinals(self.run_dir)
            for rec, offset in records.values():
                if leave_alone is not None and leave_alone(rec):
                    continue
                if wanted is not None and rec["id"] not in wanted:
                    continue
                n_open, n_answered, n_picked = ordinals.get((rec["id"], rec["unit"]), (0, 0, 0))
                if not _already(lines, rec, offset, "decision_opened", n_open):
                    events.append({"event": "decision_opened", "id": rec["id"], "unit": rec["unit"],
                                   "open_offset": offset})
                if rec["state"] == "picked_for_you":
                    if not _already(lines, rec, offset, "picked_for_you", n_picked):
                        events.append({"event": "picked_for_you", "id": rec["id"], "unit": rec["unit"],
                                       "open_offset": offset, "answer": rec["answer"], "note": PICKED_NOTE,
                                       "at": rec.get("answered_at") or stamp})
                elif rec["state"] == "answered":
                    if not _already(lines, rec, offset, "decision_answered", n_answered):
                        events.append({"event": "decision_answered", "id": rec["id"], "unit": rec["unit"],
                                       "open_offset": offset, "answer": rec["answer"],
                                       "at": rec.get("answered_at") or stamp})
                else:
                    age = (when - _parse(rec["opened_at"])).total_seconds()
                    due = sum(1 for seconds in REMINDER_SECONDS if seconds <= age)
                    sent = _reminders_sent(lines, offset)
                    while sent < due:
                        sent += 1
                        events.append({"event": "reminder_sent", "id": rec["id"], "unit": rec["unit"],
                                       "open_offset": offset, "n": sent, "at": stamp})
        for event in events:
            self._emit(event)
        return events

    def get(self, decision_id: str, unit: str) -> Optional[Dict[str, Any]]:
        """The last line for this id and unit, or None."""
        found = _load(self.run_dir).get((decision_id, "run" if unit is None else unit))
        return found[0] if found else None

    def current(self, open_only: bool = False) -> List[Dict[str, Any]]:
        """The last line for every decision, oldest first. With open_only only the ones still open."""
        records = [rec for rec, _ in _load(self.run_dir).values()]
        return [rec for rec in records if rec["state"] == "open"] if open_only else records

    # ---- inside -------------------------------------------------------------------------------------------

    def _now(self, now: Optional[datetime]) -> datetime:
        when = self.clock() if now is None else now
        return when if when.tzinfo is not None else when.astimezone()

    def _token_entry(self, token: str) -> Optional[Dict[str, Any]]:
        if not isinstance(token, str) or not token:
            return None
        entry = _load_tokens(self.run_dir).get(_hash(token))
        needed = {"id", "unit", "opened_at", "expires_at", "offset"}
        return entry if isinstance(entry, dict) and needed <= set(entry) else None

    def _place(self, rec: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """(lane, unit) for the ledger line, or (None, None) for a whole-run decision like build_it."""
        unit = rec["unit"]
        if not isinstance(unit, str) or not _UNIT_NAME.fullmatch(unit):
            return None, None
        try:
            units = json.loads((self.run_dir / "units.json").read_text(encoding="utf-8")).get("units", {})
            lane = (units.get(unit) or {}).get("lane")
        except (OSError, ValueError, AttributeError):
            lane = None
        if not lane and self.ledger is not None and unit in self.ledger.units:
            lane = self.ledger.units[unit].get("lane")
        return (lane, unit) if lane else (None, None)

    def _say(self, event: str, rec: Mapping[str, Any], offset: int, **fields: Any) -> None:
        self._emit({"event": event, "id": rec["id"], "unit": rec["unit"], "open_offset": offset, **fields})

    def _emit(self, event: Mapping[str, Any]) -> None:
        if self.ledger is None:
            return
        lane, unit = self._place(event)
        fields = {key: value for key, value in event.items() if key not in ("event", "unit")}
        fields["decision_unit"] = event["unit"]
        written = self.ledger.send(event["event"], lane, unit, **fields)
        if hasattr(written, "result"):
            written.result()


# ---- the small parts --------------------------------------------------------------------------------------


def _parse(stamp: str) -> datetime:
    when = datetime.fromisoformat(stamp)
    return when if when.tzinfo is not None else when.astimezone()


def _words(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} cannot be blank")
    return value.strip()


def _choices(decision_id: str, choices: Sequence[Mapping[str, Any]],
             recommended: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    items = list(choices)
    if not 1 <= len(items) <= 4:
        raise ValueError("a decision has one to four choices")
    keys, clean = set(), []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("each choice needs a key and a label")
        key = _words(item.get("key"), "choice key")
        label = _words(item.get("label"), "choice label")
        if key in keys:
            raise ValueError(f"two choices share the key {key!r}")
        keys.add(key)
        entry: Dict[str, Any] = {"key": key, "label": label}
        if item.get("image") is not None:
            image = _words(item["image"], "choice picture")
            path = PurePosixPath(image)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("a choice picture must sit inside the run folder")
            entry["image"] = image
        clean.append(entry)
    if decision_id == "build_it":
        if len(clean) != 1:
            raise ValueError("build_it has one button, and the person must tap it")
        if recommended is None:
            return clean, None
    if recommended is None:
        raise ValueError(f"{decision_id} needs one recommended choice")
    if recommended not in keys:
        raise ValueError(f"recommended {recommended!r} is not one of the choices")
    chosen = _by_key(clean, recommended)
    chosen["recommended"] = True
    if decision_id == "publish_pages" and not _is_not_yet(chosen):
        raise ValueError('publish_pages always recommends "Not yet. Look first."')
    return clean, recommended


def _blocks(blocks: Iterable[str]) -> List[str]:
    if isinstance(blocks, (str, bytes)):
        raise ValueError("blocks is a list of unit names")
    out: List[str] = []
    for unit in blocks:
        name = _words(unit, "blocked unit")
        if not _UNIT_NAME.fullmatch(name):
            raise ValueError(f"a blocked unit looks like 'picture/slide-014', not {name!r}")
        if name not in out:
            out.append(name)
    return out


def _check_answer(rec: Mapping[str, Any], choice: Any) -> str:
    if not isinstance(choice, str) or not choice.strip():
        raise ValueError("an answer cannot be blank")
    choice = choice.strip()
    if choice in {item["key"] for item in rec["choices"]}:
        return choice
    if not rec.get("allow_typed_answer"):
        raise ValueError(f"{choice!r} is not one of the choices")
    return choice


def _by_key(choices: Iterable[Mapping[str, Any]], key: Optional[str]) -> Optional[Mapping[str, Any]]:
    return next((item for item in choices if item.get("key") == key), None)


def _is_not_yet(choice: Mapping[str, Any]) -> bool:
    return str(choice.get("label", "")).strip().lower().startswith("not yet")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _run_id(run_dir: Path) -> str:
    return _words(json.loads((run_dir / "RUN.json").read_text(encoding="utf-8")).get("run"), "run")


def _load_tokens(run_dir: Path) -> Dict[str, Any]:
    try:
        data = json.loads((run_dir / TOKENS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@contextmanager
def _locked(run_dir: Path):
    # shortcut: no Windows (no fcntl there, same as run_folder.py); add msvcrt.locking if Windows gets the runner
    fd = os.open(run_dir / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _load(run_dir: Path) -> Dict[Tuple[str, str], Tuple[Dict[str, Any], int]]:
    """(the last whole line, the byte offset where its opening line began) for each (id, unit).

    A line torn by a crash is skipped. The offset gives each open its own identity, even two in one second.
    """
    out: Dict[Tuple[str, str], Tuple[Dict[str, Any], int]] = {}
    try:
        raw = (run_dir / DECISIONS_FILE).read_bytes()
    except FileNotFoundError:
        return out
    offset = 0
    for line in raw.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("state") in STATES and isinstance(rec.get("id"), str):
            # A whole-run question written before the update may carry unit null; it is the run's.
            if not isinstance(rec.get("unit"), str):
                rec = dict(rec, unit="run")
            key = (rec["id"], rec["unit"])
            opened = start if rec["state"] == "open" or key not in out else out[key][1]
            out[key] = (rec, opened)
    return out


def _append(path: Path, record: Mapping[str, Any]) -> int:
    """One whole line, under the run's decision lock, flushed to disk. Gives the offset of the record's start."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    start = os.fstat(fd).st_size
    try:
        head = b"" if not start or os.pread(fd, 1, start - 1) == b"\n" else b"\n"
        body = json.dumps(record).encode("utf-8") + b"\n"
        data = head + body
        if os.write(fd, data) != len(data):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        os.fsync(fd)
        return start + len(head)
    except OSError:
        os.ftruncate(fd, start)
        raise
    finally:
        os.close(fd)


def _since_open(lines: Sequence[Mapping[str, Any]], offset: int) -> List[Mapping[str, Any]]:
    """Ledger lines for this open, newest first, from its decision_opened line on."""
    seen = []
    for line in reversed(lines):
        if line.get("open_offset") == offset:
            seen.append(line)
            if line["event"] == "decision_opened":
                break
    return seen


def _logged(lines: Sequence[Mapping[str, Any]], offset: int, event: str) -> bool:
    return any(line["event"] == event for line in _since_open(lines, offset))


def _state_ordinals(run_dir: Path) -> Dict[Tuple[str, str], Tuple[int, int, int]]:
    """(opens, answers, picks) per id and unit in decisions.jsonl: the latest line's place in line."""
    out: Dict[Tuple[str, str], List[int]] = {}
    try:
        raw = (run_dir / DECISIONS_FILE).read_bytes()
    except FileNotFoundError:
        return {}
    for line in raw.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not (isinstance(rec, dict) and isinstance(rec.get("id"), str)):
            continue
        unit = rec.get("unit") if isinstance(rec.get("unit"), str) else "run"
        counts = out.setdefault((rec["id"], unit), [0, 0, 0])
        if rec.get("state") == "open":
            counts[0] += 1
        elif rec.get("state") == "answered":
            counts[1] += 1
        elif rec.get("state") == "picked_for_you":
            counts[2] += 1
    return {key: (counts[0], counts[1], counts[2]) for key, counts in out.items()}


def _already(lines: Sequence[Mapping[str, Any]], rec: Mapping[str, Any], offset: int,
             event: str, ordinal: int) -> bool:
    """True when this open's ledger line is already written, by this module (open_offset) or
    by the runner's own hand (no open_offset, matched by order: the k-th ledger line for
    this id and unit belongs to the k-th open)."""
    if _logged(lines, offset, event):
        return True
    if ordinal <= 0:
        return False
    seen = 0
    for line in lines:
        if line.get("event") != event or line.get("id") != rec.get("id"):
            continue
        # A whole-run line written before the update carries no unit at all.
        whole_run = rec.get("unit") == "run" and line.get("unit") is None \
            and not line.get("decision_unit")
        if whole_run or rec.get("unit") in (line.get("unit"), line.get("decision_unit")):
            seen += 1
    return seen >= ordinal


def _reminders_sent(lines: Sequence[Mapping[str, Any]], offset: int) -> int:
    return sum(1 for line in _since_open(lines, offset) if line["event"] == "reminder_sent")
