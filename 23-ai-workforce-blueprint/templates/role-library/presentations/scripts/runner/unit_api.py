"""The one small interface every lane unit follows. Read CONTRACT.md beside this file; it says how to use it.

Boxes ship Python 3.9, so nothing newer is used here.
"""
from __future__ import annotations

import os
import re
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Tuple, Union

STATES = ("waiting", "ready", "started", "done", "asking")
LANES = ("plan", "deck", "speech", "video", "sales_page", "checkout_page", "vsl_page",
         "workbook", "infographic", "emails", "motion", "bundle")
KINDS = ("bulk", "strong", "check", "picture", "voice", "page_install", "local")
PAID_KINDS = ("bulk", "strong", "check", "picture", "voice")
FOLDERS = ("plan", "copy", "prompts", "renders", "checks", "speech", "audio", "clips", "pages", "extras", "delivery")

# The events a unit may send: (fields it must carry, fields it may carry).
EVENTS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    "submitting": (("tag",), ("model",)),
    "submitted": (("tag", "task_id"), ("model",)),
    "resent": (("tag", "task_id"), ("model",)),
    "found_by_tag": (("tag", "task_id"), ()),
    "possible_double_pay": (("tag",), ()),
    "provider_slow_down": (("provider",), ("wait_seconds",)),
    "thinking_used_all_room": (("level",), ()),
}

# First part of a unit's name -> the progress bar it counts toward, in the order the bars are shown.
BARS = {"copy": "Copy", "prompt": "Prompts", "picture": "Pictures", "script": "Speech", "clip": "Video",
        "install": "Pages", "workbook": "Workbook", "infographic": "Infographic", "email": "Emails",
        "motion": "Moving graphics"}

_NAME = re.compile(r"[a-z0-9_]+/[a-z0-9][a-z0-9_-]*")


@dataclass(frozen=True)
class Done:
    """The unit's file is in place."""
    file: str
    credits: float = 0.0
    dollars: float = 0.0


@dataclass(frozen=True)
class Failed:
    """This try did not work. `reason` is plain words for the person; `detail` is for the log only."""
    reason: str
    detail: str = ""
    tag: Optional[str] = None
    hold: Optional[str] = None
    wait_seconds: Optional[float] = None
    redo: Optional[str] = None
    ask: Optional[str] = None
    best: Optional[str] = None
    credits: float = 0.0
    dollars: float = 0.0

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("Failed needs a plain reason")


class UnitFailed(Exception):
    """Raise this from deep inside a lane, or from the writer client, to end the try with `failed`."""

    def __init__(self, failed: Failed) -> None:
        super().__init__(failed.reason)
        self.failed = failed


@dataclass(frozen=True)
class Answer:
    """What the writer client gives back."""
    text: str


class Writer(Protocol):
    """The writer client as a lane sees it."""

    def write(self, shared: str, own: str, pictures: Sequence[Path] = ()) -> Answer: ...


@dataclass(frozen=True)
class Unit:
    """One small piece of work that makes one file."""
    name: str
    lane: str
    kind: str
    makes: str
    work: Callable[["Given"], Union[Done, Failed]]
    needs: Tuple[str, ...] = ()
    heavy: Optional[str] = None
    at_once: Optional[Callable[[], int]] = None

    def __post_init__(self) -> None:
        if isinstance(self.needs, str):
            raise ValueError(f"{self.name}: needs must be a tuple of names, not one string")
        object.__setattr__(self, "needs", tuple(self.needs))
        for name in (self.name, *self.needs):
            if not _NAME.fullmatch(name):
                raise ValueError(f"unit name {name!r} must look like 'picture/slide-014'")
        if self.lane not in LANES:
            raise ValueError(f"{self.name}: no lane named {self.lane!r}")
        if self.kind not in KINDS:
            raise ValueError(f"{self.name}: no kind named {self.kind!r}")
        path = PurePosixPath(self.makes)
        if len(path.parts) < 2 or path.parts[0] not in FOLDERS or ".." in path.parts:
            raise ValueError(f"{self.name}: makes must be a file in one of {FOLDERS}, not {self.makes!r}")


@dataclass
class Given:
    """What the runner hands to `work`. The runner builds a new one for every try."""
    unit: Unit
    run_dir: Path
    inputs: Mapping[str, Path]
    writer: Optional[Writer]
    write_line: Callable[[Dict[str, Any]], None]
    run_program: Callable[[Sequence[str]], Any]
    alive: Callable[[], None]
    overdue: Callable[[], bool]
    rung: int = 1
    last_reason: str = ""
    task_ids: Tuple[str, ...] = ()
    open_tag: Optional[str] = None
    answer: Optional[Mapping[str, Any]] = None

    def new_tag(self) -> str:
        """A fresh tag for one paid start."""
        return uuid.uuid4().hex

    def send(self, event: str, **fields: Any) -> None:
        """Write one ledger line. Comes back only when the line is on disk, and raises if it is not."""
        if event not in EVENTS:
            raise ValueError(f"a unit may not send {event!r}")
        must, may = EVENTS[event]
        missing = [name for name in must if not fields.get(name)]
        extra = [name for name in fields if name not in must + may]
        if missing or extra:
            raise ValueError(f"{event}: missing {missing}, not allowed {extra}")
        if event == "submitting" and self.unit.kind not in PAID_KINDS:
            raise ValueError(f"{self.unit.name}: kind {self.unit.kind!r} may not start paid work")
        self.write_line({"lane": self.unit.lane, "unit": self.unit.name, "event": event,
                         "rung": self.rung, **fields})

    def new_part(self) -> Path:
        """A new temporary path beside the unit's file, for a program that writes its own output."""
        target = self.run_dir / self.unit.makes
        target.parent.mkdir(parents=True, exist_ok=True)
        return target.with_name(f".part-{uuid.uuid4().hex}-{target.name}")

    def save(self, data: Union[str, bytes, Path], credits: float = 0.0, dollars: float = 0.0) -> Done:
        """Put `data` (words, bytes, or a finished `new_part()` path) in place as the unit's file, by rename."""
        self.alive()  # raises when the runner gave up on this try, so a late try cannot replace newer work
        part = data
        if not isinstance(data, Path):
            part = self.new_part()
            part.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        with open(part, "rb") as saved:
            os.fsync(saved.fileno())
        os.replace(part, self.run_dir / self.unit.makes)
        return Done(self.unit.makes, credits, dollars)


def run_once(given: Given) -> Union[Done, Failed]:
    """One try of one unit. The runner calls this, never `work` itself, so every try ends in Done or Failed."""
    unit, result = given.unit, None
    try:
        try:
            result = unit.work(given)
        except UnitFailed as stop:
            result = stop.failed
        if isinstance(result, Failed):
            if result.redo is not None and result.redo not in unit.needs:
                raise ValueError(f"redo {result.redo!r} is not in needs")
            return result
        if not isinstance(result, Done):
            raise TypeError(f"work must return Done or Failed, not {type(result).__name__}")
        if result.file != unit.makes:
            raise ValueError(f"made {result.file!r}, not {unit.makes!r}")
        if not (given.run_dir / unit.makes).stat().st_size:
            raise ValueError(f"{unit.makes} is empty")
        return result
    except (Exception, SystemExit):  # old builder scripts call sys.exit; in a thread that would vanish
        return Failed("something went wrong that I did not expect", detail=traceback.format_exc(),
                      credits=getattr(result, "credits", 0.0), dollars=getattr(result, "dollars", 0.0))


def bars(units: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The progress bars every door shows, from the `units` part of units.json."""
    count = {label: [0, 0] for label in BARS.values()}
    for name, unit in units.items():
        label = BARS.get(name.split("/")[0])
        if label:
            count[label][0] += unit["state"] == "done"
            count[label][1] += 1
    return [{"label": label, "done": done, "total": total} for label, (done, total) in count.items() if total]
