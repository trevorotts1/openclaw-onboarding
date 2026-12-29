"""The runner core: the unit graph, "start what is ready", the five unit states, width, silence and money.

Run one job folder:

    python -m runner.runner --run-dir <run folder>

or build it for a test:

    r = Runner(run_dir, modules=[a_lane_module], writer=fake_writer, provider_limit=500,
               safe_width=fake_guard, money=MoneyGuard(guess), clock=time.monotonic)
    r.run()                 # until every asked unit is done, or r.stop() is called

A lane is one file in `lanes/` (plus `bundle.py` and `deliver.py` one folder up). It has `AFTER`
(a tuple of unit names) and `units(run_dir, asked)`. The runner asks a lane as soon as its AFTER
units are done. It declares the units in the ledger, marks each `ready` when its needs are done,
and starts as many as width allows:

    width now = the smallest of: ready units, the provider's limit, the computer's safe width

The provider limit is `provider_limit`: an int, a callable(in_flight) -> room, or an object with
`room(in_flight)` or `limit()`. A single `writer` or a `writers` object with `writer_for(unit, rung)`
supplies `given.writer` for bulk, strong and check units; every other kind gets None. `usd_per_credit`
turns provider credits into dollars for the money guard. Nothing here types a model id, a provider
limit or a price: they arrive at run time. `runner_argv` is the exact command that started this
runner (the real program and the doors pass it); with it, the runner starts its watchdog twin and
checks it while it runs. Without it -- a Runner built in-process by a test with its own writer --
no twin is started, as before.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

_SCRIPTS = Path(__file__).resolve().parents[1]
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from . import decisions as decisions_module  # noqa: E402
from . import money as money_module  # noqa: E402
from . import unit_api  # noqa: E402
from .decisions import Decisions  # noqa: E402
from .ladder import HOLD_WAIT_SECONDS, MAX_TRY_AGAIN, Ladder, Step, silence_limit  # noqa: E402
from .ledger import read_lines  # noqa: E402
from .money import MoneyGuard, PlanCostAnswer  # noqa: E402
from .run_folder import RUN_STATES, RunFolder, _answer_of, _cost_answers, _look_samples_paid, save as save_file  # noqa: E402
from .unit_api import PAID_KINDS, Done, Failed, Given, Unit  # noqa: E402

WRITING_KINDS = ("bulk", "strong", "check")
TICK_SECONDS = 0.02          # a turn of the loop while work is moving
IDLE_SECONDS = 0.2           # a turn of the loop while only waiting on a person
FILE_CHECK_SECONDS = 0.5     # how often a finished file is checked to still be there
LANE_RETRY_SECONDS = 5.0     # how soon a lane that raised when asked is asked again
DECISION_TICK_SECONDS = 5.0  # how often the 15 minute picks and reminders are checked while work moves
HOLD_PRIORITY = 0
NORMAL_PRIORITY = 1


def _decision_unit(dec: Mapping[str, Any]) -> str:
    """The unit a decision belongs to; a whole-run question written before the
    update carries unit null, and that is the run's."""
    unit = dec.get("unit")
    return unit if isinstance(unit, str) and unit else "run"


def _json_lines(path: Path) -> List[Dict[str, Any]]:
    try:
        raw = Path(path).read_bytes().splitlines()
    except OSError:
        return []
    out = []
    for line in raw:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


@dataclass
class _Try:
    """One run of one unit's work, in its own thread."""
    unit: Unit
    rung: int
    started_at: float
    last_heard: float
    given_up: bool = False
    resent_count: int = 0
    task_ids: List[str] = field(default_factory=list)
    result: Any = None
    finished: threading.Event = field(default_factory=threading.Event)
    thread: Optional[threading.Thread] = None
    lock: threading.Lock = field(default_factory=threading.Lock)


class _ActiveWriter:
    """Counts a writer call as a sign of life and refuses once the try is over."""

    def __init__(self, inner: Any, try_: _Try, clock: Callable[[], float]) -> None:
        self._inner, self._try, self._clock = inner, try_, clock

    def write(self, shared: str, own: str, pictures: Sequence[Path] = ()):
        with self._try.lock:
            if self._try.given_up:
                raise RuntimeError("this try is over")
            self._try.last_heard = self._clock()
        answer = self._inner.write(shared, own, pictures=pictures)
        with self._try.lock:
            if self._try.given_up:
                raise RuntimeError("this try is over")
            self._try.last_heard = self._clock()
        return answer


def _load_lane_file(path: Path) -> Any:
    name = f"presentation_lane_{path.stem}_{abs(hash(str(path.resolve())))}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"could not load lane file {path.name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def discover_lanes(lanes_dir: Optional[Union[str, Path]] = None) -> List[Any]:
    """The lane modules: every .py in lanes/, then bundle.py and deliver.py when no folder is named."""
    runner_dir = Path(__file__).resolve().parent
    if lanes_dir is not None:
        folder = Path(lanes_dir)
        return [_load_lane_file(p) for p in sorted(folder.glob("*.py")) if not p.name.startswith("_")] \
            if folder.is_dir() else []
    files = []
    folder = runner_dir / "lanes"
    if folder.is_dir():
        files += [p for p in sorted(folder.glob("*.py")) if not p.name.startswith("_")]
    for extra in (runner_dir / "bundle.py", runner_dir / "deliver.py"):
        if extra.is_file():
            files.append(extra)
    return [_load_lane_file(p) for p in files]


class Runner:
    def __init__(self, path: Union[str, Path], *, modules: Optional[Sequence[Any]] = None,
                 lanes_dir: Optional[Union[str, Path]] = None, writer: Any = None, writers: Any = None,
                 provider_limit: Any = None, safe_width: Any = None, money: Any = None,
                 usd_per_credit: float = 0.0, clock: Callable[[], float] = time.monotonic,
                 tick_seconds: float = TICK_SECONDS, idle_seconds: float = IDLE_SECONDS,
                 warn: Optional[Callable[[str], None]] = None,
                 runner_argv: Optional[Sequence[str]] = None,
                 decision_clock: Optional[Callable[[], Any]] = None,
                 decision_tick_seconds: float = DECISION_TICK_SECONDS) -> None:
        self.path = Path(path).resolve()
        if modules is None:
            modules = discover_lanes(lanes_dir)
        elif not isinstance(modules, (list, tuple)):
            modules = [modules]
        self._modules = list(modules)
        self._writer, self._writers = writer, writers
        self._provider = provider_limit
        self._safe_width = safe_width
        self._money_arg, self._usd_per_credit = money, float(usd_per_credit or 0.0)
        self._clock = clock
        self._tick_seconds, self._idle_seconds = float(tick_seconds), float(idle_seconds)
        self._stop = threading.Event()
        self.warnings: List[str] = []
        self._runner_argv = [str(part) for part in runner_argv] if runner_argv else None
        self._twin_keeper = None
        self._warn_out = warn or (lambda line: print(f"WARNING: {line}", file=sys.stderr, flush=True))
        self._warned: set = set()
        self._lane_retry_at: Dict[str, float] = {}
        self._asked: set = set()
        self._ladders: Dict[str, Ladder] = {}
        self._last_reason: Dict[str, str] = {}
        self._answers: Dict[str, Any] = {}
        self._best: Dict[str, str] = {}
        self._ask_units: set = set()
        self._ready_at: Dict[str, float] = {}
        self._priority: Dict[str, int] = {}
        self._active: Dict[str, _Try] = {}
        self._open_decisions: Dict[str, Dict[str, Any]] = {}
        self._over_budget_decision: Optional[Dict[str, Any]] = None
        self._generation: Dict[str, int] = {}
        self._redo_wait: Dict[str, Tuple[str, int]] = {}
        self._units: Dict[str, Unit] = {}
        self._order: List[str] = []
        self._last_file_check = 0.0
        self._decision_clock = decision_clock
        self._decision_tick_seconds = float(decision_tick_seconds)
        self._decisions: Optional[Decisions] = None
        self._last_decision_tick: Optional[float] = None
        self._last_decision_turn = -10 ** 9
        self._loop_turns = 0
        self._resumed = False
        self._folder: Optional[RunFolder] = None
        self._ledger = None
        self.run_id = ""
        self.run_dir = self.path

    # --- what the caller uses ---------------------------------------------------

    def stop(self) -> None:
        """Ask the loop to finish. It leaves the run folder as it is."""
        self._stop.set()

    def run(self) -> Dict[str, Any]:
        if os.environ.get("PRESENTATION_HARDWARE_BUDGET") == "0":
            self._warn("PRESENTATION_HARDWARE_BUDGET=0 is set, so the memory reader is turned off. "
                       "This runner still stops new work when memory is low.")
        with RunFolder(self.path) as folder:
            self._folder, self._ledger = folder, folder.ledger
            self.run_dir = folder.path
            self.run_id = str(folder.run.get("run") or "")
            self._attach_writer_sinks()
            self._decisions = Decisions(self.run_dir, self._ledger, clock=self._decision_clock)
            self._after_lock()
            self._prepare_guards()
            self._attach_writer_money()
            if not self._modules:
                self._warn("No lanes were found for this run, so nothing was started.")
            self._ask_lanes(declare=False)
            folder.resume([(u.lane, u.name) for u in self._units.values()])
            self._resumed = True
            self._restore_runtime()
            self._tick_decisions(self._clock(), force=True)
            if folder.run.get("state") != "stopped_by_you" and self._modules:
                self._loop()
            if folder.run.get("state") != "stopped_by_you":
                self._tick_decisions(self._clock(), force=True)
            self._give_up_active()
            return self._summary()

    # --- guards and warnings ----------------------------------------------------

    def _warn(self, message: str) -> None:
        if message not in self._warned:
            self._warned.add(message)
            self.warnings.append(message)
            self._warn_out(message)

    def _prepare_guards(self) -> None:
        if self._safe_width is None:
            from .safe_width import SafeWidth

            self._safe_width = SafeWidth(self._say_busy)
        if isinstance(self._money_arg, MoneyGuard):
            self._money: MoneyGuard = self._money_arg
        elif isinstance(self._money_arg, PlanCostAnswer):
            self._money = MoneyGuard(self._money_arg.guess, usd_per_credit=self._usd_per_credit)
        elif self._money_arg is not None:
            self._money = MoneyGuard(float(self._money_arg), usd_per_credit=self._usd_per_credit)
        else:
            self._money = self._load_money()

    def _built_in_money(self, guess: float = 0.0, rate: float = 0.0) -> MoneyGuard:
        """The guard when no price could be read. A guess saved without a credit rate may have left
        the pictures out, so it only counts when it is above the built-in one."""
        guard = MoneyGuard(max(money_module.BUILT_IN_GUESS, guess),
                           usd_per_credit=rate if rate > 0 else money_module.BUILT_IN_USD_PER_CREDIT)
        self._warn(f"No usable cost guess was found in this run folder, so the run goes on with a guess "
                   f"of about ${guard.guess:.2f}. It asks about cost once spending passes ${guard.line:.2f}.")
        return guard

    def _healed_money(self, guess: float, rate: float) -> Optional[Tuple[float, float]]:
        """A usable (guess, credit rate) from the last written-down Skill 74 price, or None.

        The live price is never read here: the guess is recomputed from the pinned
        intake with a reader that always fails, so only saved prices are used.
        """
        try:
            from . import interview_helpers as helpers_module
        except Exception:  # noqa: BLE001 -- no helper, no heal; the warning below still stands
            return None
        evidence_rate = 0.0
        try:
            evidence_rate = float(helpers_module._kie().load_price_evidence().get("usd_per_credit") or 0.0)
        except Exception:  # noqa: BLE001 -- the written-down price is unreadable on this box
            pass
        if guess > 0 and evidence_rate > 0:
            return (guess, evidence_rate)
        try:
            intake = json.loads((self.run_dir / "plan" / "intake.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(intake, Mapping):
            return None
        sp = None
        sp_path = self.run_dir / "plan" / "sp_intake.json"
        if sp_path.is_file():
            try:
                sp = json.loads(sp_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                sp = None
        signature = sp is not None or str(_answer_of(intake, sp, "presentation_type") or "") == "signature"
        ticks: List[str] = []
        recorded = self._folder.run.get("deliverables") if self._folder else None
        if isinstance(recorded, (list, tuple)):
            ticks = [str(t).strip() for t in recorded if str(t).strip()]
        if not ticks:
            raw_ticks = _answer_of(intake, sp, "deliverables")
            if isinstance(raw_ticks, (list, tuple)):
                ticks = [str(t).strip() for t in raw_ticks if str(t).strip()]
            elif raw_ticks:
                ticks = [t.strip() for t in str(raw_ticks).split(",") if t.strip()]

        def no_live_price() -> Any:
            raise RuntimeError("no live price read")

        try:
            answers = _cost_answers(intake, sp, signature, ticks)
            answer = helpers_module.cost_guess(answers, look_samples=_look_samples_paid(self.run_dir),
                                               reader=no_live_price)
        except Exception:  # noqa: BLE001 -- an unreadable intake heals nothing
            return None
        usable_rate = evidence_rate or rate
        if answer.guess > 0 and usable_rate > 0:
            return (round(float(answer.guess), 4), usable_rate)
        return None

    def _load_money(self) -> MoneyGuard:
        for candidate in (self.run_dir / "plan" / "cost.json",):
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                guess = float(data["guess"])
                rate = float(data.get("usd_per_credit", self._usd_per_credit) or 0.0)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if guess > 0 and rate > 0:
                return MoneyGuard(guess, usd_per_credit=rate)
            healed = self._healed_money(guess, rate)
            if healed is not None:
                return MoneyGuard(healed[0], usd_per_credit=healed[1])
            return self._built_in_money(guess, rate)
        guess = self._folder.run.get("cost_guess") if self._folder else None
        if isinstance(guess, (int, float)) and not isinstance(guess, bool):
            rate = float(self._folder.run.get("usd_per_credit", self._usd_per_credit) or 0.0)
            if float(guess) > 0 and rate > 0:
                return MoneyGuard(float(guess), usd_per_credit=rate)
            healed = self._healed_money(float(guess), rate)
            if healed is not None:
                return MoneyGuard(healed[0], usd_per_credit=healed[1])
            return self._built_in_money(float(guess), rate)
        return self._built_in_money(rate=self._usd_per_credit)

    # --- the writer's ledger lines and the twin -----------------------------------
    # ponytail: the sink is set wherever a `sink` attribute is found within three hops of the
    # writer/writers handed in (client, its BoundWriters, a holder's fields). No new interface.

    def _attach_attr(self, obj: Any, name: str, value: Any, seen: Optional[set] = None, depth: int = 0) -> None:
        if obj is None or depth > 3:
            return
        seen = set() if seen is None else seen
        if id(obj) in seen:
            return
        seen.add(id(obj))
        if hasattr(obj, name):
            try:
                setattr(obj, name, value)
            except Exception:  # noqa: BLE001 -- an object that refuses it keeps working; the run goes on
                pass
        try:
            values = list(vars(obj).values())
        except TypeError:
            return
        for item in values:
            if hasattr(item, name) or hasattr(item, "__dict__"):
                self._attach_attr(item, name, value, seen, depth + 1)

    def _attach_sink(self, obj: Any, seen: Optional[set] = None, depth: int = 0) -> None:
        self._attach_attr(obj, "sink", self._ledger.send, seen, depth)

    def _attach_writer_money(self) -> None:
        """Give the writer client the run's money guard, so each paid writing call counts there."""
        self._attach_attr(self._writer, "money", self._money)
        self._attach_attr(self._writers, "money", self._money)

    def _attach_writer_sinks(self) -> None:
        """Give the writer client the ledger's send, now the run folder is open (W1-D1).

        WriterClient._emit falls back to memory only while sink is None, so without this the
        submitting / thinking_used_all_room lines the contract asks for never reach the ledger,
        and a submitting tag is not on disk before the paid call. Note the limit: the writer
        client sends no task id and offers no lookup by tag, so after a hard kill the one
        in-flight writer call may be sent again on the restart; the KIE lanes instead ask
        about their open tag / task ids before paying twice.
        """
        self._attach_sink(self._writer)
        self._attach_sink(self._writers)

    def _after_lock(self) -> None:
        """The run lock is held (RunFolder.__enter__): say so by pid file, and start the twin.

        A twin is started only when the caller gave the exact command that started this runner
        (runner_argv from main() or a door). A Runner built in-process by a test with its own
        writer keeps working as before and starts nothing.
        """
        if self._folder is None or self._ledger is None:
            return
        try:
            from . import watchdog as watchdog_module

            watchdog_module.write_runner_pid(self.run_dir)
        except Exception as exc:  # noqa: BLE001 -- the pid file must never stop the run itself
            self._warn(f"The runner could not save its process number. The run goes on. ({exc})")
            return
        if not self._runner_argv or not self._modules:
            return
        if self._folder.run.get("state") in ("done", "stopped_by_you"):
            return  # a finished or stopped run is never given a twin that could restart it
        try:
            self._twin_keeper = watchdog_module.TwinKeeper(self.run_dir, list(self._runner_argv))
            self._twin_keeper.check(force=True)
        except Exception as exc:  # noqa: BLE001
            self._twin_keeper = None
            self._warn(f"The runner could not start its twin program. The run goes on. ({exc})")

    def _check_twin(self) -> None:
        if self._twin_keeper is None or self._folder is None:
            return
        if self._folder.run.get("state") in ("done", "stopped_by_you"):
            return
        try:
            self._twin_keeper.check(now=self._clock())
        except Exception as exc:  # noqa: BLE001 -- checking the twin must never stop the loop
            self._warn(f"The runner could not check its twin program. The run goes on. ({exc})")

    def _say_busy(self, event: str, line: str) -> None:
        try:
            self._line(event, None, None, message=line)
        except Exception:  # noqa: BLE001 -- showing the line must never stop the run
            pass
        print(line, file=sys.stderr, flush=True)

    # --- ledger helpers ---------------------------------------------------------

    def _line(self, event: str, unit: Optional[Unit], **fields: Any) -> None:
        lane = unit.lane if unit is not None else None
        name = unit.name if unit is not None else None
        self._ledger.send(event, lane, name, **fields).result()

    def _send(self, event: str, unit: Unit, **fields: Any) -> None:
        rung = fields.pop("rung", self._ladders[unit.name].rung)
        self._line(event, unit, rung=rung, **fields)

    def _append_decision(self, decision: Mapping[str, Any]) -> None:
        path = self.run_dir / "decisions.jsonl"
        data = json.dumps(dict(decision)) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, data.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _warn_lane(self, key: str, exc: BaseException) -> None:
        self._warn("A lane could not give its list of units yet. "
                   "It will be asked again soon, and the rest of the run keeps going.")

    # --- lanes and units --------------------------------------------------------

    def _module_key(self, module: Any) -> str:
        return str(getattr(module, "__name__", id(module)))

    def _after_met(self, module: Any) -> bool:
        after = tuple(getattr(module, "AFTER", ()) or ())
        return all(self._ledger.is_done(name) for name in after)

    def _ask_lanes(self, declare: bool = True) -> None:
        asked = list(self._folder.run.get("asked") or [])
        for module in self._modules:
            key = self._module_key(module)
            if key in self._asked or not self._after_met(module):
                continue
            if self._lane_retry_at.get(key, 0.0) > self._clock():
                continue
            maker = getattr(module, "units", None)
            if not callable(maker):
                self._asked.add(key)
                continue
            try:
                produced = list(maker(self.run_dir, asked))
            except Exception as exc:  # noqa: BLE001 -- one lane's problem must not hold the others
                self._lane_retry_at[key] = self._clock() + LANE_RETRY_SECONDS
                self._warn_lane(key, exc)
                continue
            new_units = []
            for unit in produced:
                if not isinstance(unit, unit_api.Unit):
                    raise TypeError(f"a lane gave back {type(unit).__name__}, not a Unit")
                old = self._units.get(unit.name)
                if old is not None:
                    if old.lane != unit.lane or old.makes != unit.makes or old.kind != unit.kind:
                        raise ValueError(f"two lanes both named a unit {unit.name}")
                    continue
                self._units[unit.name] = unit
                self._order.append(unit.name)
                self._ladders[unit.name] = Ladder(unit.kind, unit.name, run_id=self.run_id)
                new_units.append((unit.lane, unit.name))
            self._asked.add(key)
            if declare:
                for lane, name in new_units:
                    self._ledger.declare(lane, name)

    def _restore_runtime(self) -> None:
        """Pick up ladders, reasons, best tries, money spent and open questions left by an earlier run."""
        lines = read_lines(self.run_dir / "ledger.jsonl")
        by_unit: Dict[str, List[Dict[str, Any]]] = {}
        asked_person: Dict[str, bool] = {}
        for line in lines:
            unit = line.get("unit")
            if unit:
                by_unit.setdefault(unit, []).append(line)
                if line["event"] == "failed":
                    asked_person[unit] = bool(line.get("ask"))
            if line["event"] in ("done", "failed") and unit:
                try:
                    self._money.record(float(line.get("credits") or 0.0), float(line.get("dollars") or 0.0))
                except (TypeError, ValueError):
                    pass
            if line["event"] == "failed" and line.get("best") and unit:
                self._best[unit] = str(line["best"])
        decisions = _json_lines(self.run_dir / "decisions.jsonl")
        opened_count: Dict[str, int] = {}
        yes_over: int = 0
        paused_over = False
        last_dec: Dict[Tuple[str, Optional[str]], Dict[str, Any]] = {}
        last_open: Dict[str, Dict[str, Any]] = {}
        for dec in decisions:
            unit = _decision_unit(dec)
            key = (str(dec.get("id") or ""), unit)
            last_dec[key] = dec
            if dec.get("id") == "over_budget" and dec.get("state") == "answered":
                if self._answer_is_yes(dec):
                    yes_over += 1
                else:
                    paused_over = True
            if unit != "run" and dec.get("state") == "open":
                opened_count[unit] = opened_count.get(unit, 0) + 1
                last_open[unit] = dec
        for name, unit in self._units.items():
            rec = self._ledger.units.get(name, {})
            state = rec.get("state", "waiting")
            rung = int(rec.get("rung") or 1)
            events = by_unit.get(name, [])
            passes = max(0, opened_count.get(name, 0) - (1 if state == "asking" else 0))
            passes = min(2, passes)
            calls = 0
            if rung == 1:
                since_up = 0
                for line in events:
                    if line["event"] == "rung_up":
                        since_up = 0
                    elif line["event"] == "failed":
                        since_up += 1
                calls = since_up
            self._ladders[name] = Ladder(unit.kind, name, run_id=self.run_id, passes=passes,
                                         rung=rung, calls_at_rung=calls)
            failed_lines = [ln for ln in events if ln["event"] == "failed"]
            if failed_lines:
                self._last_reason[name] = str(failed_lines[-1].get("reason") or "")
        for dec in last_dec.values():
            unit = _decision_unit(dec)
            if unit in self._units:
                rec = self._ledger.units.get(unit, {})
                if dec.get("state") == "open":
                    question = dec
                elif dec.get("state") in ("answered", "picked_for_you") and rec.get("state") == "asking":
                    question = last_open.get(unit)  # answered while stopped: _poll_answers applies it once
                else:
                    continue
                if question is None:
                    continue
                self._open_decisions[unit] = question
                self._ladders[unit].open_question = question
                if asked_person.get(unit):
                    self._ask_units.add(unit)
            elif dec.get("id") == "over_budget" and dec.get("state") == "open":
                self._over_budget_decision = dec
                self._money.asking = True
        self._money.line_index = yes_over
        self._money.paused = paused_over
        if self._money.paused:
            self._money.asking = False

    @staticmethod
    def _resolve_answer(question: Mapping[str, Any], answer: Any) -> Optional[Mapping[str, Any]]:
        choices = list(question.get("choices") or [])
        if isinstance(answer, int) and 0 <= answer < len(choices):
            return choices[answer]
        if isinstance(answer, str):
            for item in choices:
                if str(item.get("key", "")).lower() == answer.strip().lower():
                    return item
            for item in choices:
                if str(item.get("label", "")).strip().lower() == answer.strip().lower():
                    return item
        return None

    def _answer_is_yes(self, dec: Mapping[str, Any]) -> bool:
        chosen = self._resolve_answer(dec, dec.get("answer"))
        if chosen is not None:
            label = str(chosen.get("label", "")).strip().lower()
            return label.startswith("yes") or label in ("continue", "keep going", "keep going")
        word = str(dec.get("answer") or "").strip().lower()
        return word in ("a", "yes", "y", "true", "continue", "keep going")

    # --- the loop ---------------------------------------------------------------

    def _tick_decisions(self, now: float, *, force: bool = False) -> None:
        """The 15 minute picks and reminders, throttled: tick() takes a lock and reads the
        whole ledger, so a busy run does not pay for it on every turn. While nothing is
        running the loop is mostly waiting on a person, so tick every few idle turns."""
        if self._decisions is None:
            return
        due = (force or self._last_decision_tick is None
               or now - self._last_decision_tick >= self._decision_tick_seconds
               or (not self._active and self._loop_turns - self._last_decision_turn >= 10))
        if not due:
            return
        self._last_decision_tick, self._last_decision_turn = now, self._loop_turns
        try:
            self._decisions.tick(leave_alone=self._not_runners_question)
        except Exception as exc:  # noqa: BLE001 -- checking the timer must never stop the run
            self._warn(f"The 15 minute picks could not be checked just now. The run goes on. ({exc})")

    def _not_runners_question(self, rec: Mapping[str, Any]) -> bool:
        """Questions another program owns and times, which the runner's tick must leave
        alone, ledger lines included: the watchdog's crash_loop, the page install lane's
        two questions (it waits and ticks itself), and a picture_fix while that slide's
        picture check is the active unit waiting on it (it ticks itself too). The runner's
        own picture_fix, opened for a picture unit that is not being checked, it still ticks."""
        if decisions_module.watchdog_owned(rec) or rec.get("id") in ("connect_pages", "publish_pages"):
            return True
        if rec.get("id") == "picture_fix":
            unit = str(rec.get("unit") or "")
            slide = unit.split("/", 1)[-1] if "/" in unit else ""
            return bool(slide) and ("picture_check/%s" % slide) in self._active
        return False

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = self._clock()
            self._loop_turns += 1
            self._folder.tick(wait_s=0.0)
            if self._folder.run.get("state") == "stopped_by_you":
                return
            self._check_twin()
            self._ask_lanes()
            self._collect_results(now)
            self._check_done_files(now)
            self._tick_decisions(now)
            self._poll_answers()
            self._check_silence(now)
            self._check_money(now)
            self._mark_ready(now)
            self._start_ready(now)
            if self._finished():
                self._set_state("done")
                return
            self._set_state(self._run_state())
            wait = self._wait_seconds()
            self._folder.tick(wait_s=wait)

    def _wait_seconds(self) -> float:
        if self._active:
            return self._tick_seconds
        if self._can_start_something():
            return self._tick_seconds
        return self._idle_seconds

    def _can_start_something(self) -> bool:
        now = self._clock()
        paid_paused = not self._money.allows_new_paid()
        for name, unit in self._units.items():
            rec = self._ledger.units.get(name)
            if rec and rec["state"] == "ready" and name not in self._active and name not in self._redo_wait \
                    and name not in self._open_decisions and self._ready_at.get(name, 0.0) <= now \
                    and self._needs_done(unit):
                if paid_paused and unit.kind in PAID_KINDS:
                    continue
                return True
        return False

    # --- units moving -----------------------------------------------------------

    def _needs_done(self, unit: Unit) -> bool:
        return all(self._ledger.is_done(need) for need in unit.needs)

    def _mark_ready(self, now: float) -> None:
        for name in self._order:
            unit = self._units[name]
            rec = self._ledger.units.get(name)
            if not rec or rec["state"] != "waiting":
                continue
            if self._needs_done(unit):
                self._ledger.post("ready", unit.lane, name, rung=self._ladders[name].rung)
        self._ledger.drain()

    def _check_done_files(self, now: float) -> None:
        if now - self._last_file_check < FILE_CHECK_SECONDS:
            return
        self._last_file_check = now
        for name in self._order:
            rec = self._ledger.units.get(name)
            if rec and rec["state"] == "done" and not self._ledger.is_done(name):
                unit = self._units[name]
                self._ladders[name] = Ladder(unit.kind, name, run_id=self.run_id)
                self._ready_at[name] = now
                self._priority[name] = HOLD_PRIORITY
                self._send("ready", unit, rung=1, reason="its file is gone")

    def _provider_room(self, in_flight: int) -> Optional[int]:
        p = self._provider
        if p is None:
            return None
        if isinstance(p, (int, float)) and not isinstance(p, bool):
            return max(0, int(p - in_flight))
        for name in ("room", "available", "room_now"):
            method = getattr(p, name, None)
            if callable(method):
                value = method(in_flight)
                return None if value is None else max(0, int(value))
        limit = getattr(p, "limit", None)
        if callable(limit):
            limit = limit()
        if isinstance(limit, (int, float)) and not isinstance(limit, bool):
            return max(0, int(limit - in_flight))
        if callable(p):
            value = p(in_flight)
            return None if value is None else max(0, int(value))
        return None

    def _heavy_fits(self, kind: str, in_flight: int) -> bool:
        checker = getattr(self._safe_width, "heavy_fits", None)
        return True if checker is None else bool(checker(kind, in_flight))

    def _start_ready(self, now: float) -> None:
        in_flight = len(self._active)
        safe_room = max(0, int(self._safe_width.room(in_flight)))  # at least once every turn of the loop
        provider_room = self._provider_room(in_flight)
        paid_paused = not self._money.allows_new_paid()
        eligible: List[Unit] = []
        for name in self._order:
            unit = self._units[name]
            if name in self._active or name in self._open_decisions or name in self._redo_wait:
                continue
            rec = self._ledger.units.get(name)
            if not rec or rec["state"] != "ready":
                continue
            if self._ready_at.get(name, 0.0) > now:
                continue
            if not self._needs_done(unit):
                continue
            if paid_paused and unit.kind in PAID_KINDS:
                continue
            eligible.append(unit)
        # A unit sent to the front of the line (a service said slow down, or a check asked again) goes first.
        position = {name: index for index, name in enumerate(self._order)}
        eligible.sort(key=lambda u: (self._priority.get(u.name, NORMAL_PRIORITY), position[u.name]))
        room = min(len(eligible), safe_room, len(eligible) if provider_room is None else provider_room)
        selected: Dict[str, int] = {}
        starting: List[Unit] = []
        for unit in eligible:
            if len(starting) >= room:
                break
            name = unit.name
            if unit.at_once is not None:
                step = name.split("/")[0]
                try:
                    cap = max(0, int(unit.at_once()))
                except Exception:  # noqa: BLE001
                    self._warn("A unit's own limit could not be read, so it waits.")
                    continue
                already = sum(1 for n in self._active if n.split("/")[0] == step) + selected.get(step, 0)
                if already >= cap:
                    continue
            if unit.heavy and not self._heavy_fits(unit.heavy, in_flight + len(starting)):
                continue
            if unit.at_once is not None:
                step = name.split("/")[0]
                selected[step] = selected.get(step, 0) + 1
            starting.append(unit)
        for unit in starting:
            self._ledger.post("started", unit.lane, unit.name, rung=self._ladders[unit.name].rung)
        self._ledger.drain()  # one durable batch before any selected unit can start work
        for unit in starting:
            self._start_unit(unit, now)

    def _writer_for(self, unit: Unit, rung: int) -> Any:
        if unit.kind not in WRITING_KINDS:
            return None
        source = self._writers if self._writers is not None else self._writer
        if source is None:
            return None
        writer, found = None, False
        for method in ("writer_for", "for_unit"):
            maker = getattr(source, method, None)
            if callable(maker):
                writer, found = maker(unit, rung), True
                break
        if not found and callable(source) and not hasattr(source, "write"):
            writer = source(unit, rung)
        elif not found:
            writer = source
        if writer is not None and self._ledger is not None:
            self._attach_sink(writer)
        return writer

    def _inputs_for(self, unit: Unit) -> Dict[str, Path]:
        inputs: Dict[str, Path] = {}
        for need in unit.needs:
            producer = self._units.get(need)
            rec = self._ledger.units.get(need) or {}
            if producer is not None:
                inputs[need] = self.run_dir / producer.makes
            elif rec.get("file"):
                inputs[need] = self.run_dir / rec["file"]
            else:
                raise RuntimeError(f"no file is known for the needed unit {need}")
        return inputs

    def _make_write_line(self, try_: _Try) -> Callable[[Dict[str, Any]], None]:
        def write_line(line: Dict[str, Any]) -> None:
            event = line.get("event")
            now = self._clock()
            future = None
            with try_.lock:
                if try_.given_up:
                    raise RuntimeError("this try is over")
                try_.last_heard = now
                if event in ("submitted", "resent", "found_by_tag") and line.get("task_id"):
                    tid = line["task_id"]
                    if tid not in try_.task_ids:
                        try_.task_ids.append(tid)
                if event == "resent":
                    try_.resent_count += 1
                fields = {k: v for k, v in line.items() if k not in ("lane", "unit", "event", "rung")}
                lane = line.get("lane", try_.unit.lane)
                name = line.get("unit", try_.unit.name)
                rung = line.get("rung", try_.rung)
                future = self._ledger.send(event, lane, name, rung=rung, **fields)
            future.result()  # posted under the lock, waited outside it so the main loop can still drain
        return write_line

    def _alive(self, try_: _Try) -> Callable[[], None]:
        def alive() -> None:
            with try_.lock:
                if try_.given_up:
                    raise RuntimeError("this try is over")
                try_.last_heard = self._clock()
        return alive

    def _overdue(self, try_: _Try) -> Callable[[], bool]:
        def overdue() -> bool:
            with try_.lock:
                if try_.given_up:
                    raise RuntimeError("this try is over")
                if try_.unit.kind != "picture" or try_.resent_count >= 1 or not try_.task_ids:
                    return False
                return self._clock() - try_.last_heard >= silence_limit("picture")
        return overdue

    def _make_run_program(self, try_: _Try) -> Callable[[Sequence[str]], Any]:
        def run_program(argv: Sequence[str]) -> Any:
            args = list(argv)
            kind = try_.unit.heavy
            out_file = tempfile.TemporaryFile(dir=str(self.run_dir))
            err_file = tempfile.TemporaryFile(dir=str(self.run_dir))
            proc = subprocess.Popen(args, stdout=out_file, stderr=err_file, stdin=subprocess.DEVNULL,
                                    start_new_session=True)
            if kind:
                starter = getattr(self._safe_width, "heavy_started", None)
                if starter is not None:
                    starter(kind, proc.pid)
            try:
                while proc.poll() is None:
                    with try_.lock:
                        if try_.given_up:
                            proc.terminate()
                            break
                        try_.last_heard = self._clock()
                    time.sleep(min(0.2, self._tick_seconds or 0.02))
                proc.wait()
            finally:
                if kind:
                    finisher = getattr(self._safe_width, "heavy_finished", None)
                    if finisher is not None:
                        finisher(proc.pid)
            try:
                out_file.seek(0)
                err_file.seek(0)
                stdout = out_file.read().decode("utf-8", "replace")
                stderr = err_file.read().decode("utf-8", "replace")
            finally:
                out_file.close()
                err_file.close()
            return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
        return run_program

    def _given_for(self, unit: Unit, try_: _Try) -> Given:
        rec = self._ledger.units.get(unit.name, {})
        writer = self._writer_for(unit, try_.rung)
        if writer is not None:
            writer = _ActiveWriter(writer, try_, self._clock)
        return Given(unit=unit, run_dir=self.run_dir, inputs=self._inputs_for(unit), writer=writer,
                     write_line=self._make_write_line(try_), run_program=self._make_run_program(try_),
                     alive=self._alive(try_), overdue=self._overdue(try_), rung=try_.rung,
                     last_reason=self._last_reason.get(unit.name, ""),
                     task_ids=tuple(rec.get("task_ids") or ()), open_tag=rec.get("tag"),
                     answer=self._answers.get(unit.name))

    def _start_unit(self, unit: Unit, now: float) -> None:
        rung = self._ladders[unit.name].rung
        rec = self._ledger.units.get(unit.name, {})
        try_ = _Try(unit=unit, rung=rung, started_at=now, last_heard=now,
                    task_ids=list(rec.get("task_ids") or ()))
        self._active[unit.name] = try_
        given = self._given_for(unit, try_)

        def run() -> None:
            try:
                result = unit_api.run_once(given)
            except BaseException as exc:  # noqa: BLE001 -- a try always ends in Done or Failed
                result = Failed("something went wrong that I did not expect", detail=repr(exc))
            with try_.lock:
                try_.result = result
            try_.finished.set()

        thread = threading.Thread(target=run, name=f"unit-{unit.name}", daemon=True)
        try_.thread = thread
        thread.start()

    # --- results, silence, answers, money ---------------------------------------

    def _collect_results(self, now: float) -> None:
        for name, try_ in list(self._active.items()):
            if not try_.finished.is_set():
                continue
            with try_.lock:
                result, given_up = try_.result, try_.given_up
            if given_up:
                self._active.pop(name, None)
                continue
            self._active.pop(name, None)
            self._handle_result(try_, result, now)

    def _clear_runtime(self, name: str) -> None:
        self._last_reason.pop(name, None)
        self._answers.pop(name, None)
        self._best.pop(name, None)
        self._ask_units.discard(name)
        self._redo_wait.pop(name, None)
        self._ready_at.pop(name, None)
        self._priority.pop(name, None)

    def _handle_result(self, try_: _Try, result: Any, now: float) -> None:
        unit, name = try_.unit, try_.unit.name
        if self._money is not None:
            self._money.record(float(getattr(result, "credits", 0.0) or 0.0),
                               float(getattr(result, "dollars", 0.0) or 0.0))
        if isinstance(result, Done):
            self._send("done", unit, rung=try_.rung, file=result.file, credits=result.credits,
                       dollars=result.dollars)
            self._clear_runtime(name)
            self._generation[name] = self._generation.get(name, 0) + 1
            self._wake_redo_waiters(name)
            return
        failed: Failed = result
        if failed.redo:
            self._handle_redo(try_, failed, now)
            return
        if failed.hold:
            fields: Dict[str, Any] = {"provider": failed.hold}
            if failed.tag:
                fields["tag"] = failed.tag
            if failed.wait_seconds is not None:
                fields["wait_seconds"] = failed.wait_seconds
            self._send("provider_slow_down", unit, rung=try_.rung, **fields)
            self._send("ready", unit, rung=try_.rung, reason="waiting for the service to come back")
            wait = failed.wait_seconds if failed.wait_seconds is not None else HOLD_WAIT_SECONDS
            self._ready_at[name] = now + max(0.0, float(wait))
            self._priority[name] = HOLD_PRIORITY
            return
        self._last_reason[name] = failed.reason
        if failed.best:
            self._best[name] = failed.best
        attempt_rung = try_.rung
        ladder = self._ladders[name]
        if failed.ask:
            step = ladder.failed(failed.reason, ask=failed.ask)
        else:
            step = ladder.failed(failed.reason, wait_seconds=failed.wait_seconds)
        fields = {"reason": failed.reason, "credits": failed.credits, "dollars": failed.dollars}
        if failed.tag:
            fields["tag"] = failed.tag
        if failed.ask:
            fields["ask"] = failed.ask
        if failed.best:
            fields["best"] = failed.best
        self._send("failed", unit, rung=attempt_rung, **fields)
        if failed.ask:
            self._ask_units.add(name)
            self._open_unit_decision(unit, step, now)
            return
        if step.rung_changed:
            self._send("rung_up", unit, rung=step.rung, reason="trying the next way")
        if step.action == "ask":
            self._open_unit_decision(unit, step, now)
            return
        self._ready_at[name] = now + float(step.wait_seconds or 0.0)
        self._priority[name] = NORMAL_PRIORITY

    def _handle_redo(self, try_: _Try, failed: Failed, now: float) -> None:
        """A check sent the unit it checked back. The check waits for that unit's new done, then runs again."""
        unit, name = try_.unit, try_.unit.name
        target = str(failed.redo)
        self._send("failed", unit, rung=try_.rung, reason=failed.reason, redo=target,
                   credits=failed.credits, dollars=failed.dollars)
        self._last_reason[name] = failed.reason
        self._last_reason[target] = failed.reason
        if target not in self._units:
            self._ready_at[name] = now
            self._priority[name] = HOLD_PRIORITY
            return
        gen_now = self._generation.get(target, 0)
        if self._ledger.is_done(target):
            target_unit = self._units[target]
            asked = self._ladders[target].open_question  # a question restored by a restart is still the runner's
            self._ladders[target] = Ladder(target_unit.kind, target, run_id=self.run_id)
            self._ladders[target].open_question = asked
            self._send("ready", target_unit, rung=1, reason="a check asked for it again")
            self._ready_at[target] = now
            self._priority[target] = HOLD_PRIORITY
        self._redo_wait[name] = (target, gen_now + 1)

    def _wake_redo_waiters(self, name: str) -> None:
        gen = self._generation.get(name, 0)
        for check, (target, needed) in list(self._redo_wait.items()):
            if target == name and gen >= needed:
                del self._redo_wait[check]

    def _open_unit_decision(self, unit: Unit, step: Step, now: float) -> None:
        decision = dict(step.decision or {})
        decision["opened_at"] = self._ledger_now()
        decision["unit"] = unit.name
        decision["run"] = self.run_id
        question = decision.get("question") or ""
        if not question.endswith("?"):
            decision["question"] = (question.rstrip(".") + "?") if question else "What should I do?"
        # Raw line, no page token: the doors mint the token when they first show the question.
        # Decisions.tick recognizes this runner's own ledger line by order (see decisions.py).
        self._append_decision(decision)
        self._open_decisions[unit.name] = decision
        _already, offset = self._decision_line_state(decision, "decision_opened")
        opened_fields: Dict[str, Any] = {"id": decision.get("id"),
                                         "person_only": bool(decision.get("person_only")),
                                         "question": decision.get("question")}
        if offset is not None:
            opened_fields["open_offset"] = offset
        self._send("decision_opened", unit, rung=step.rung, **opened_fields)

    def _ledger_now(self) -> str:
        from .ledger import now as ledger_now
        return ledger_now().isoformat(timespec="seconds")

    def _check_silence(self, now: float) -> None:
        for try_ in list(self._active.values()):
            if try_.finished.is_set():
                continue
            unit = try_.unit
            limit = silence_limit(unit.kind)
            with try_.lock:
                quiet = now - try_.last_heard
                resent = try_.resent_count
                has_task = bool(try_.task_ids)
            if quiet < limit:
                continue
            if unit.kind == "picture":
                if not has_task:
                    self._give_up(try_, now)  # silent before any submit: lost at the limit, no rung used
                elif resent == 0:
                    if quiet >= 2 * limit:
                        self._give_up(try_, now, rung_up_to=3)
                else:
                    self._give_up(try_, now, rung_up_to=3)
                continue
            self._give_up(try_, now)

    def _give_up(self, try_: _Try, now: float, rung_up_to: Optional[int] = None) -> None:
        name, unit = try_.unit.name, try_.unit
        with try_.lock:
            if try_.given_up:
                return
            try_.given_up = True
        self._active.pop(name, None)
        self._send("lost", unit, rung=try_.rung, reason="It was quiet for too long.")
        if rung_up_to is not None:
            self._ladders[name].force_rung(rung_up_to)
            self._send("rung_up", unit, rung=rung_up_to, reason="trying the other picture maker")
        self._ready_at[name] = now
        self._priority[name] = NORMAL_PRIORITY

    def _give_up_active(self) -> None:
        for try_ in list(self._active.values()):
            with try_.lock:
                try_.given_up = True
        self._active.clear()

    # --- the person's answers ---------------------------------------------------

    def _poll_answers(self) -> None:
        if not self._open_decisions and self._over_budget_decision is None:
            return
        last: Dict[Tuple[str, Any], Dict[str, Any]] = {}
        for dec in _json_lines(self.run_dir / "decisions.jsonl"):
            last[(str(dec.get("id") or ""), _decision_unit(dec))] = dec
        for name, question in list(self._open_decisions.items()):
            line = last.get((str(question.get("id") or ""), name))
            if not line or line.get("state") not in ("answered", "picked_for_you"):
                continue
            if line.get("answer") is None:
                continue
            self._apply_unit_answer(name, question, line)
        if self._over_budget_decision is not None:
            question = self._over_budget_decision
            line = last.get((str(question.get("id") or ""), _decision_unit(question)))
            if line and line.get("state") == "answered" and line.get("answer") is not None:
                self._apply_over_budget(line)

    def _decision_line_state(self, question: Mapping[str, Any], event: str) -> Tuple[bool, Optional[int]]:
        """(this answer's ledger line is already written, the open line's byte offset).

        Decisions.tick may have written the line on this same turn, or a door that
        held the ledger wrote it as the person answered. Counting is by order for
        lines this runner wrote itself (see decisions._already).
        """
        did, unit = str(question.get("id") or ""), _decision_unit(question)
        try:
            found = decisions_module._load(self.run_dir).get((did, unit))
            if not found:
                return (False, None)
            rec, offset = found
            opens, answers, picks = decisions_module._state_ordinals(self.run_dir).get((did, unit), (0, 0, 0))
            ordinal = opens if event == "decision_opened" else picks if event == "picked_for_you" else answers
            lines = read_lines(self.run_dir / "ledger.jsonl")
            return (decisions_module._already(lines, rec, offset, event, ordinal), offset)
        except Exception:  # noqa: BLE001 -- an unreadable book must not lose the answer line
            return (False, None)

    def _answer_label(self, question: Mapping[str, Any], line: Mapping[str, Any]) -> str:
        try:
            return Ladder.label_of(question, line.get("answer"))
        except (ValueError, KeyError, TypeError):
            return str(line.get("answer") or "").strip().lower()

    def _best_bytes(self, name: str, question: Mapping[str, Any]) -> Optional[bytes]:
        best = self._best.get(name) or question.get("best")
        if not best:
            return None
        source = (self.run_dir / str(best)).resolve()
        try:
            if self.run_dir in source.parents and source.is_file() and source.stat().st_size > 0:
                return source.read_bytes()
        except OSError:
            return None
        return None

    def _ask_person_only(self, name: str, question: Mapping[str, Any]) -> None:
        """The timer (or a Use with nothing saved) asked for paid work nobody can use:
        keep the piece asking, as a question only the person can answer. Written once;
        the person's answer then works exactly as before."""
        unit = self._units[name]
        ladder = self._ladders[name]
        offer_try = ladder.passes < MAX_TRY_AGAIN
        choices: List[Dict[str, Any]] = []
        if offer_try:
            choices.append({"key": "A", "label": "Try again", "recommended": True})
        tell: Dict[str, Any] = {"key": "B" if offer_try else "A", "label": "Tell me what to change"}
        if not offer_try:
            tell["recommended"] = True
        choices.append(tell)
        words = question.get("question") or "What should I do?"
        if not words.endswith("?"):
            words = words.rstrip(".") + "?"
        decision: Dict[str, Any] = {
            "id": question.get("id"), "unit": name, "run": self.run_id, "state": "open",
            "opened_at": self._ledger_now(), "question": words, "choices": choices,
            "recommended": "A", "auto_pick_after_seconds": None, "person_only": True,
            "allow_typed_answer": True, "blocks": list(question.get("blocks") or [name]),
            "answer": None, "answered_at": None, "answered_by": None, "answered_from": None,
        }
        self._append_decision(decision)
        self._open_decisions[name] = decision
        ladder.open_question = decision
        self._answers.pop(name, None)
        _already, offset = self._decision_line_state(decision, "decision_opened")
        fields: Dict[str, Any] = {"id": decision["id"], "person_only": True, "question": words}
        if offset is not None:
            fields["open_offset"] = offset
        self._send("decision_opened", unit, rung=ladder.rung, **fields)

    def _apply_unit_answer(self, name: str, question: Mapping[str, Any], line: Mapping[str, Any]) -> None:
        unit = self._units[name]
        self._open_decisions.pop(name, None)
        # The one answer line goes to the ledger now, before the piece can start
        # again: a crash after this line loses nothing, and Decisions.tick will
        # not write a second one. A crash before it is replayed from
        # decisions.jsonl on the next start, still before the piece starts.
        event = "picked_for_you" if line.get("state") == "picked_for_you" else "decision_answered"
        already, offset = self._decision_line_state(question, event)
        if not already:
            fields: Dict[str, Any] = {"id": question.get("id"), "answer": line.get("answer")}
            if offset is not None:
                fields["open_offset"] = offset
            self._send(event, unit, rung=self._ladders[name].rung, **fields)
        self._answers[name] = line
        # Root rule: a timer pick never starts a try that costs money. With something
        # saved to use it is used; with nothing saved the piece stays asking (above).
        # Check pieces are the exception: their lanes read the answer and accept the
        # saved work the piece checked, with no paid call, so Use restarts them as before.
        # A piece that is already done is not paid work waiting to start again: its
        # question belongs to finished work (a picture_check waiting on the saved
        # picture, a restored question after a restart), so the answer is applied as
        # before and nothing reopens it.
        if unit.kind in PAID_KINDS and unit.kind != "check" and not self._ledger.is_done(name):
            label = self._answer_label(question, line)
            is_use = label in ("use this one", "use this version")
            if line.get("state") == "picked_for_you":
                if is_use and self._best_bytes(name, question) is not None:
                    self._ask_units.discard(name)
                    self._ladders[name].open_question = None
                    self._accept_best(name, question)
                else:
                    self._ask_person_only(name, question)
                return
            if is_use and self._best_bytes(name, question) is None:
                self._ask_person_only(name, question)
                return
        if name in self._ask_units:
            self._ask_units.discard(name)
            ladder = self._ladders[name]
            ladder.open_question = None
            try:
                label = Ladder.label_of(question, line.get("answer"))
            except (ValueError, KeyError, TypeError):
                label = ""
            if label == "try again":
                # A try-again pick spends one of the ladder's two passes, so the timer
                # cannot start the same broken piece for ever.
                ladder.passes = min(MAX_TRY_AGAIN, ladder.passes + 1)
            self._ready_at[name] = self._clock()
            return
        ladder = self._ladders[name]
        try:
            step = ladder.answer(line)
        except ValueError:
            typed = str(line.get("answer") or "").strip()
            if not typed:
                return
            ladder.rung, ladder.calls_at_rung = 1, 0
            step = Step("try", rung=1)
        if step.action == "accepted":
            self._accept_best(name, question)
        else:
            self._ready_at[name] = self._clock()
            self._priority[name] = NORMAL_PRIORITY

    def _accept_best(self, name: str, question: Mapping[str, Any]) -> None:
        unit = self._units[name]
        data = self._best_bytes(name, question)
        if data is not None:
            save_file(self.run_dir, unit.makes, data)
            self._send("done", unit, rung=5, file=unit.makes, credits=0.0, dollars=0.0)
            self._clear_runtime(name)
            self._generation[name] = self._generation.get(name, 0) + 1
            self._wake_redo_waiters(name)
        else:
            self._ladders[name] = Ladder(unit.kind, name, run_id=self.run_id)
            self._ready_at[name] = self._clock()

    def _apply_over_budget(self, line: Mapping[str, Any]) -> None:
        question = self._over_budget_decision
        self._over_budget_decision = None
        try:
            self._money.answer(line.get("answer"))
        except (ValueError, RuntimeError):
            self._money.asking = False
            self._warn("The answer to the money question could not be read, so new paid work waits.")
            return
        already, offset = self._decision_line_state(
            question or {"id": "over_budget", "unit": "run"}, "decision_answered")
        if not already:
            fields: Dict[str, Any] = {"id": (question or {}).get("id", "over_budget"),
                                      "answer": line.get("answer"), "state": line.get("state"),
                                      "decision_unit": "run"}
            if offset is not None:
                fields["open_offset"] = offset
            self._line("decision_answered", None, **fields)

    def _check_money(self, now: float) -> None:
        if self._over_budget_decision is not None or not self._money.should_ask():
            return
        self._money.opened()
        waiting = [name for name in self._order
                   if self._units[name].kind in PAID_KINDS and not self._ledger.is_done(name)]
        decision = money_module.over_budget_decision(self._money, run=self.run_id,
                                                     opened_at=self._ledger_now(), blocks=waiting)
        self._append_decision(decision)
        self._over_budget_decision = decision
        _already, offset = self._decision_line_state(decision, "decision_opened")
        fields: Dict[str, Any] = {"id": decision["id"], "question": decision["question"],
                                  "person_only": True, "decision_unit": "run"}
        if offset is not None:
            fields["open_offset"] = offset
        self._line("decision_opened", None, **fields)

    # --- the run's state --------------------------------------------------------

    def _open_question_count(self) -> int:
        asking = sum(1 for rec in self._ledger.units.values() if rec["state"] == "asking")
        return asking + len(self._open_decisions) + (1 if self._over_budget_decision is not None else 0)

    def _run_state(self) -> str:
        if self._open_question_count():
            return "working_and_waiting_on_you"
        return "working"

    def _set_state(self, state: str) -> None:
        if state not in RUN_STATES:
            raise ValueError(f"not a run state: {state}")
        if self._folder.run.get("state") != state:
            self._folder.update(state=state)

    def _finished(self) -> bool:
        if not self._units or self._active or self._open_decisions or self._over_budget_decision is not None:
            return False
        if any(rec["state"] == "asking" for rec in self._ledger.units.values()):
            return False
        if not all(self._ledger.is_done(name) for name in self._units):
            return False
        for module in self._modules:
            if self._module_key(module) not in self._asked and self._after_met(module):
                return False
        return True

    def _summary(self) -> Dict[str, Any]:
        done = sum(1 for name in self._units if self._ledger and self._ledger.is_done(name))
        return {"run": self.run_id, "state": (self._folder.run.get("state") if self._folder else "unknown"),
                "units": len(self._units), "done": done, "warnings": list(self.warnings)}


def _show_plain(exc: BaseException, run_dir: Optional[Path]) -> None:
    """One plain three-part message for a failure a person can act on; never a traceback."""
    try:
        from .errors import show_error

        place_dir = run_dir if run_dir is not None and run_dir.is_dir() else None
        print(show_error("unexpected", detail=repr(exc), run_dir=place_dir, place="terminal").text,
              file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 -- even the error shower failing must say something plain
        print("The builder could not start. Fix that and start again.", file=sys.stderr, flush=True)


def _recorded_mode(run_dir: Path) -> Optional[str]:
    """Where the run records the person's mode choice: RUN.json `mode` first
    (it survives every restart), else the PRESENTATION_MODE setting the
    launcher or door handed to this start. None when neither records one."""
    try:
        data = json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    recorded = data.get("mode") if isinstance(data, dict) else None
    if recorded is not None and str(recorded).strip():
        return str(recorded)
    return os.environ.get("PRESENTATION_MODE") or None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run one presentation job folder.")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--lanes-dir", default=None,
                        help="folder holding lane files (default: the lanes beside this file)")
    args = parser.parse_args(argv)
    run_dir = Path(args.run_dir)
    # A finished interview folder is not a run yet: make the run before anything reads
    # RUN.json. Doors already did this before spawning us; this covers a direct start
    # and the watchdog twin's respawn (a no-op once the run exists).
    try:
        from .run_folder import ensure_run_from_interview

        ensure_run_from_interview(run_dir)
    except (FileNotFoundError, ValueError) as exc:
        words = str(exc).strip()
        print(f"{words if words.endswith('.') else words + '.'} Nothing was started and nothing was spent.",
              file=sys.stderr, flush=True)
        return 2
    # The real way in (engine_switch and the watchdog spawn exactly this program): build the
    # writer client the way writer_client.py itself offers -- its own box detection and
    # settings, no model id, limit or price typed here -- and hand it and its limit to Runner.
    # A box with no writer key still builds a client; its writes then fail in plain words
    # (NO_WRITER_REASON, ask="slow_provider") instead of crashing here.
    # The person's recorded mode, mapped in one place (writer_client.writer_mode).
    # An unknown or unmapped value is refused in plain words before any writer
    # exists, so a cheaper run can never be charged as ultra by accident.
    from .writer_client import WriterClient, writer_mode

    try:
        mode = writer_mode(_recorded_mode(run_dir))
    except ValueError as exc:
        print(f"{exc} Nothing was started and nothing was spent. "
              "Choose Ultra, Standard or Saver, then start again.", file=sys.stderr, flush=True)
        return 2
    client = None
    try:
        client = WriterClient.detect(mode=mode)
    except Exception as exc:  # noqa: BLE001 -- missing settings are a plain error, not a traceback
        # Say so plainly, then run on without a writer: local work still finishes, and writing
        # units fail in plain words instead of the whole run refusing to start. (A minimal
        # scripts copy with no providers.yaml is exactly this case.)
        _show_plain(exc, run_dir)
    # The twin restarts this runner with this same command (W1-D3). The doors that start the
    # runner another way (doors/claude.py) pass their own argv through Runner(runner_argv=...).
    twin_argv = [sys.executable, "-m", "runner.runner", "--run-dir", str(run_dir)]
    if args.lanes_dir:
        twin_argv += ["--lanes-dir", str(args.lanes_dir)]
    runner = Runner(run_dir, lanes_dir=args.lanes_dir, writers=client, provider_limit=client,
                    runner_argv=twin_argv)
    while True:
        try:
            summary = runner.run()
            break
        except Exception as exc:  # noqa: BLE001 -- one plain message, never a traceback for the person
            from .run_folder import RunBusy

            if not isinstance(exc, RunBusy):
                _show_plain(exc, run_dir)
                return 1
            # Another runner (started from another door, or restarted by the twin) has this
            # folder. Wait for it the way a second start from chat behaves: when it lets go,
            # either the run is finished or this start takes the lock and carries on.
            print("Another builder is already working on this folder, so this start waits for it.",
                  file=sys.stderr, flush=True)
            state = _wait_for_other_runner(run_dir)
            if state is not None:
                summary = {"state": state}
                break
            runner = Runner(run_dir, lanes_dir=args.lanes_dir, writers=client, provider_limit=client,
                            runner_argv=twin_argv)
    return 0 if summary.get("state") in ("done", "stopped_by_you") else 1


def _wait_for_other_runner(run_dir: Path) -> Optional[str]:
    """Wait while another runner holds the run lock. Returns the run state once it lets go
    at a terminal state (done / stopped_by_you), else None when this start should try again."""
    from . import watchdog as watchdog_module

    while True:
        try:
            state = str(json.loads((run_dir / "RUN.json").read_text(encoding="utf-8")).get("state") or "")
        except (OSError, ValueError):
            state = ""
        if state in ("done", "stopped_by_you") and not watchdog_module.runner_alive(run_dir):
            return state
        if not watchdog_module.runner_alive(run_dir):
            return state if state in ("done", "stopped_by_you") else None
        time.sleep(0.1)


if __name__ == "__main__":
    sys.exit(main())
