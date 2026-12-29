"""Per-run money guard and the cost guess (spec Part 1, R7).

No model id is typed here, and no price but the built-in guess below. The live picture price is read at run time (Skill 74 in the
real run); the writing and voice dollars come from the run's plan. If the read fails, the guess uses
the last price seen, and the plan screen gets the one line R7 asks for. Nothing here blocks a run.

    price = read_picture_price(reader, last_path=last_path)      # never raises
    answer = plan_cost(PlanCost(slides=100, writing_dollars=w, voice_dollars=v), reader=reader)
    guard = MoneyGuard(answer.guess, usd_per_credit=rate)
    if guard.allows_new_paid(): ...
    guard.record(credits=credits, dollars=dollars)
    if guard.should_ask():
        guard.opened()
        payload = over_budget_decision(guard, run=run, opened_at=now, blocks=paid_units)
    guard.answer(choice)                                        # each yes doubles the line
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

FIRST_LINE_TIMES_GUESS = 1.5  # R7: the run may spend up to this times the guess with no question
NEXT_LINE_FACTOR = 2.0        # R7: each yes doubles the line (so 1.5, then 3, then 6 times)
PRICE_MISSING_LINE = "I could not read today's price. My guess uses the last price I saw on {date}."
DEFAULT_LAST_PRICE = Path.home() / ".cache" / "presentation-dept" / "last-picture-price.json"
UNKNOWN_DAY = "an earlier day"
# Only for a run whose price could not be read live or from a saved file. What one real ten-slide deck
# cost, whatever this deck's size, so a longer deck asks early rather than late.
BUILT_IN_GUESS = 2.18
BUILT_IN_USD_PER_CREDIT = 0.005  # KIE's published rate, as in Skill 74's price evidence


@dataclass(frozen=True)
class PlanCost:
    """What the plan asks for, as counts. The formula in R7 is the `picture_count` times one price."""
    slides: int = 0
    look_samples: int = 0
    workbook_pictures: int = 0
    infographic_pictures: int = 0
    page_pictures: int = 0
    writing_dollars: float = 0.0
    voice_dollars: float = 0.0

    def __post_init__(self) -> None:
        for name in ("slides", "look_samples", "workbook_pictures", "infographic_pictures", "page_pictures"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a count of zero or more")
        for name in ("writing_dollars", "voice_dollars"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be zero or more")

    @property
    def picture_count(self) -> int:
        """Slides plus look samples already made, plus workbook, infographic and page pictures."""
        return (self.slides + self.look_samples + self.workbook_pictures
                + self.infographic_pictures + self.page_pictures)


@dataclass(frozen=True)
class PicturePrice:
    """One picture's price in dollars, and whether it was read live."""
    per_picture: float
    live: bool = True
    seen_on: str = ""


@dataclass(frozen=True)
class PlanCostAnswer:
    """What the plan screen shows and what the guard starts with."""
    guess: float
    price: PicturePrice
    line: str
    estimate: bool = True  # writing and voice parts are estimates until U34 measures a real run


def cost_guess(plan: PlanCost, per_picture: float) -> float:
    """(slides + look samples made + workbook, infographic and page pictures) x price, plus writing, plus voice."""
    if per_picture < 0:
        raise ValueError("the price of one picture cannot be negative")
    return plan.picture_count * per_picture + plan.writing_dollars + plan.voice_dollars


def _price_number(answer: Any) -> float:
    """Take a dollar price from a number, a PicturePrice, or a small mapping a price reader may return."""
    if isinstance(answer, PicturePrice):
        return float(answer.per_picture)
    if isinstance(answer, Mapping):
        for key in ("dollars_per_picture", "per_picture", "dollars"):
            if answer.get(key) is not None:
                return float(answer[key])
        if answer.get("credits") is not None and answer.get("usd_per_credit") is not None:
            return float(answer["credits"]) * float(answer["usd_per_credit"])
        raise ValueError("the price reader gave no picture price")
    return float(answer)


def _today(today: Any) -> str:
    if callable(today):
        return str(today())
    if today:
        return str(today)
    return date.today().isoformat()


def _load_last(path: Path) -> PicturePrice:
    try:
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        number = float(saved["dollars_per_picture"])
        if number < 0:
            raise ValueError
        return PicturePrice(number, False, str(saved.get("seen_on") or UNKNOWN_DAY))
    except (OSError, ValueError, KeyError, TypeError):
        return PicturePrice(0.0, False, UNKNOWN_DAY)


def _save_last(path: Path, per_picture: float, day: str) -> None:
    part = Path(path).with_name(f"{Path(path).name}.{os.getpid()}")
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        part.write_text(json.dumps({"dollars_per_picture": per_picture, "seen_on": day}), encoding="utf-8")
        part.replace(path)
    except OSError:
        pass  # only the next run's fallback is lost; the run goes on


def read_picture_price(reader: Optional[Callable[[], Any]], *, last_path: Optional[Path] = None,
                       today: Any = None) -> PicturePrice:
    """Read today's picture price; on any failure use the last price seen. Never raises."""
    day, saved_at = _today(today), Path(last_path) if last_path is not None else DEFAULT_LAST_PRICE
    try:
        if reader is None:
            raise ValueError("no price reader")
        per_picture = _price_number(reader())
        if per_picture != per_picture or per_picture < 0:  # NaN or negative
            raise ValueError("the price reader gave a bad price")
        _save_last(saved_at, per_picture, day)
        return PicturePrice(per_picture, True, day)
    except Exception:  # noqa: BLE001 -- R7: a failed read never blocks the run
        return _load_last(saved_at)


def plan_price_line(price: PicturePrice) -> str:
    """The plan screen's line. Empty when today's price was read; else the exact R7 sentence."""
    if price.live:
        return ""
    return PRICE_MISSING_LINE.format(date=price.seen_on or UNKNOWN_DAY)


def plan_cost(plan: PlanCost, *, reader: Optional[Callable[[], Any]], last_path: Optional[Path] = None,
              today: Any = None) -> PlanCostAnswer:
    """The plan screen's cost guess and its line. A failed read still gives a guess and a line."""
    price = read_picture_price(reader, last_path=last_path, today=today)
    return PlanCostAnswer(cost_guess(plan, price.per_picture), price, plan_price_line(price))


@dataclass(frozen=True)
class GuardStatus:
    guess: float
    spend: float
    line: float
    line_index: int
    asking: bool
    paused: bool
    asked: int


class MoneyGuard:
    """One run's money guard. It never stops paid work already in flight, and it never answers itself.

    `spend` is the dollars and credits the providers report, converted with the runtime `usd_per_credit`.
    `line` starts at FIRST_LINE_TIMES_GUESS x the guess. Each yes doubles it. A no pauses new paid work.
    """

    def __init__(self, guess: float, *, usd_per_credit: float = 0.0,
                 first_factor: float = FIRST_LINE_TIMES_GUESS) -> None:
        if guess < 0:
            raise ValueError("the guess cannot be negative")
        if usd_per_credit < 0 or first_factor <= 0:
            raise ValueError("bad money settings")
        self.guess = float(guess)
        self.usd_per_credit = float(usd_per_credit)
        self.first_factor = float(first_factor)
        self.dollars = 0.0
        self.credits = 0.0
        self.line_index = 0
        self.asking = False
        self.paused = False
        self.asked = 0
        self.answers_yes = 0
        self._lock = threading.Lock()  # writer threads record spend beside the runner's own records

    @property
    def spend(self) -> float:
        return round(self.dollars + self.credits * self.usd_per_credit, 6)

    @property
    def line(self) -> float:
        return round(self.guess * self.first_factor * (NEXT_LINE_FACTOR ** self.line_index), 6)

    def record(self, credits: float = 0.0, dollars: float = 0.0) -> None:
        if credits < 0 or dollars < 0:
            raise ValueError("reported cost cannot be negative")
        with self._lock:
            self.dollars = round(self.dollars + float(dollars), 6)
            self.credits = round(self.credits + float(credits), 6)

    def allows_new_paid(self) -> bool:
        """False once a question is open or the line is passed, and after a no."""
        return not self.paused and not self.asking and (self.guess <= 0 or self.spend <= self.line)

    def should_ask(self) -> bool:
        """True once spend passes the current line, until this question is opened.

        With no guess at all (no live price and no last price) there is no line to pass, and the
        run goes on: R7 says a price that cannot be read never blocks the run. The runner never
        makes a guard like that; it starts from BUILT_IN_GUESS instead.
        """
        return self.guess > 0 and not self.paused and not self.asking and self.spend > self.line

    def opened(self) -> None:
        if not self.should_ask():
            raise RuntimeError("there is no money question to open")
        self.asking = True
        self.asked += 1

    def answer(self, choice: Any) -> bool:
        """Apply the person's answer. True means go on; then the next line doubles."""
        if isinstance(choice, str):
            word = choice.strip().lower()
            yes = word in ("a", "yes", "y", "true", "keep going", "keep_going", "continue") or word.startswith("yes")
            no = word in ("b", "no", "n", "false", "stop", "stop new paid work") or word.startswith("no")
        elif isinstance(choice, bool):
            yes, no = choice, not choice
        else:
            yes = no = False
        if not (yes or no):
            raise ValueError("an over-budget answer must be yes or no")
        if not self.asking:
            raise RuntimeError("no money question is open")
        self.asking = False
        if yes:
            self.answers_yes += 1
            self.line_index += 1
        else:
            self.paused = True
        return bool(yes)

    def status(self) -> GuardStatus:
        return GuardStatus(self.guess, self.spend, self.line, self.line_index,
                           self.asking, self.paused, self.asked)


def over_budget_decision(guard: MoneyGuard, *, run: str, opened_at: str,
                         blocks: Sequence[str] = ()) -> dict:
    """The one `over_budget` question. A person must answer it; the timer never says yes to money."""
    return {
        "id": "over_budget",
        "unit": None,
        "run": run,
        "state": "open",
        "opened_at": opened_at,
        "question": f"This is costing more than I guessed. It is now about ${guard.spend:.2f}. Keep going?",
        "choices": [
            {"key": "A", "label": "Yes, keep going", "recommended": True},
            {"key": "B", "label": "No, stop new paid work"},
        ],
        "recommended": "A",
        "auto_pick_after_seconds": None,
        "person_only": True,
        "allow_typed_answer": False,
        "blocks": list(blocks),
        "answer": None,
        "answered_at": None,
        "answered_by": None,
        "answered_from": None,
    }
