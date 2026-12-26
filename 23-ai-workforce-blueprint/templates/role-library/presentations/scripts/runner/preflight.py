"""Start-up tool check before BUILD IT lights up (spec R54, AT56).

    report = preflight.check(run_dir)                 # the plan screen calls this before BUILD IT
    report.build_it_live                              # False while a missing_tool question is open
    report.missing                                    # MissingTool(lane, tool, plain name) for each gap

It checks only what the ticked deliverables need (the run's `asked` lanes in RUN.json), using a tool
probe that can be handed in by the caller. A missing tool opens one `missing_tool` question for its
lane, in plain words: what happened, what to do, back on track, and the next step. The recommended
answer is "Build everything else", so the rest of the run starts at once and only that lane waits.

To make the waiting lane start by itself when the tool is back without touching the runner, wrap the
lane module with `gated`. The runner asks a lane module again after its retry gap; while a needed
tool is missing the wrapper raises ToolMissing, so no unit of that lane is declared or started. The
moment the probe finds the tool, the runner gets the lane's real units and starts them.
"""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from .decisions import Decisions, others_question
from .errors import LABELS

# Lanes -> tools their work needs (spec R54). Nothing else is checked.
LANE_REQUIREMENTS: Dict[str, Tuple[str, ...]] = {
    "plan": (),
    "deck": ("picture_reader",),
    "speech": ("fish_audio_key",),
    "video": ("ffmpeg", "fish_audio_key"),
    "sales_page": ("picture_reader", "convert_flow_token"),
    "checkout_page": ("picture_reader", "convert_flow_token"),
    "vsl_page": ("picture_reader", "convert_flow_token"),
    "workbook": ("picture_reader",),
    "infographic": ("picture_reader",),
    "emails": ("skill_50",),
    "motion": ("skill_72",),
    "bundle": (),
}
PAGE_LANES = ("sales_page", "checkout_page", "vsl_page")
SIGNATURE_PAGE_TOOLS = ("skill_71", "skill_79", "skill_82")

# What a person reads for each tool and deliverable. No codes, no file paths, no model ids.
TOOL_NAMES = {
    "ffmpeg": "the video tool",
    "fish_audio_key": "your voice key",
    "skill_50": "the email helper",
    "skill_71": "the Signature page helper",
    "skill_72": "the moving graphics helper",
    "skill_79": "the order form helper",
    "skill_82": "the thank-you page helper",
    "picture_reader": "a picture checker",
    "convert_flow_token": "your Convert and Flow sign-in",
}
LANE_NAMES = {
    "plan": "plan",
    "deck": "slides",
    "speech": "voice recording",
    "video": "video",
    "sales_page": "sales page",
    "checkout_page": "checkout page",
    "vsl_page": "video sales letter page",
    "workbook": "workbook",
    "infographic": "infographic",
    "emails": "follow-up emails",
    "motion": "moving graphics",
    "bundle": "final files",
}
SKILL_PREFIXES = {"skill_50": "50-", "skill_71": "71-", "skill_72": "72-",
                  "skill_79": "79-", "skill_82": "82-"}
KEY_NAMES = {
    "fish_audio_key": ("FISH_AUDIO_API_KEY", "FISH_API_KEY"),
    "convert_flow_token": ("GOHIGHLEVEL_API_KEY", "GHL_API_KEY"),
}
MISSING_TOOL_CHOICES = (
    {"key": "A", "label": "Build everything else"},
    {"key": "B", "label": "Set it up now"},
)
RECOMMENDED = "A"


@dataclass(frozen=True)
class MissingTool:
    """One tool a ticked lane needs and the box does not have."""
    lane: str
    tool: str
    name: str


@dataclass(frozen=True)
class Report:
    """What the plan screen gets back before BUILD IT."""
    asked: Tuple[str, ...]
    missing: Tuple[MissingTool, ...]
    open_decisions: Tuple[Mapping[str, Any], ...]
    opened: Tuple[Mapping[str, Any], ...]

    @property
    def build_it_live(self) -> bool:
        """BUILD IT stays off while a missing_tool question about a missing tool is open."""
        return not self.open_decisions

    @property
    def blocked_lanes(self) -> Tuple[str, ...]:
        """Lanes whose units wait for a tool; everything else may start now."""
        return tuple(dict.fromkeys(item.lane for item in self.missing))


class ToolMissing(RuntimeError):
    """A gated lane cannot be asked yet: a tool it needs is not set up."""

    def __init__(self, lane: str, tool: str) -> None:
        self.lane, self.tool = lane, tool
        super().__init__(f"a tool the {lane} needs is not set up yet")


def needed_tools(asked: Iterable[str], *, signature_pages: bool = False) -> Dict[str, Tuple[str, ...]]:
    """Lane -> the tools its chosen deliverable needs, in a fixed order."""
    out: Dict[str, Tuple[str, ...]] = {}
    for lane in asked:
        lane = str(lane)
        tools = list(LANE_REQUIREMENTS.get(lane, ()))
        if signature_pages and lane in PAGE_LANES:
            tools.extend(SIGNATURE_PAGE_TOOLS)
        out[lane] = tuple(dict.fromkeys(tools))
    return out


def check(run_dir: Any, asked: Optional[Sequence[str]] = None, *, probe: Optional[Callable[[str], bool]] = None,
          units: Optional[Mapping[str, Sequence[str]]] = None, signature_pages: Optional[bool] = None,
          now: Any = None) -> Report:
    """Check only the ticked deliverables' tools and open `missing_tool` where something is missing.

    `probe(tool)` returns True when the tool is present. Without one, `default_probe` is used.
    `units` maps a lane to the unit names that wait on its question (passed as `blocks`).
    Calling this again while a question is open opens nothing new; once the question is answered or
    the recommended answer was picked for the person, `build_it_live` turns True and the blocked
    lane waits for `gated` until its tool is back.
    """
    root = Path(run_dir)
    chosen = _asked(root, asked)
    signature = _wants_signature_pages(root) if signature_pages is None else bool(signature_pages)
    needed = needed_tools(chosen, signature_pages=signature)
    # The speech lane needs the voice key only when a voice recording was ticked: a
    # script-only (written speech) run builds and ends with no key on the box.
    if "speech" in needed and not _speech_voice_wanted(root, chosen):
        needed["speech"] = tuple(tool for tool in needed["speech"] if tool != "fish_audio_key")
    missing = [MissingTool(lane, tool, TOOL_NAMES.get(tool, tool))
               for lane in chosen for tool in needed.get(lane, ()) if not _present(tool, probe, root)]

    book = Decisions(root)
    opened: list = []
    open_decisions: list = []
    for lane in dict.fromkeys(item.lane for item in missing):
        tools = [item.tool for item in missing if item.lane == lane]
        existing = book.get("missing_tool", lane)
        if existing is None:
            blocks = list((units or {}).get(lane, ()))
            made = book.open("missing_tool", lane, missing_tool_question(lane, tools),
                             [dict(choice) for choice in MISSING_TOOL_CHOICES],
                             recommended=RECOMMENDED, blocks=blocks, now=now)
            opened.append(made.decision)
            open_decisions.append(made.decision)
        elif existing.get("state") == "open":
            open_decisions.append(existing)
    try:  # a re-check after 15 minutes picks the recommended answer, even with no runner alive;
        # questions another program owns (crash_loop, lane-waited) are not this check's to pick
        book.tick(now=now, leave_alone=others_question)
    except Exception:  # noqa: BLE001 -- the timer must never stop the start-up check
        pass
    open_decisions = [item for item in open_decisions
                      if (book.get(str(item.get("id")), item.get("unit")) or {}).get("state") == "open"]
    return Report(chosen, tuple(missing), tuple(open_decisions), tuple(opened))


def gated(module: Any, lane: str, *, probe: Optional[Callable[[str], bool]] = None,
          signature_pages: bool = False) -> "_GatedLane":
    """Wrap a lane module so the runner starts it by itself once its tools are back."""
    tools = needed_tools((lane,), signature_pages=signature_pages)[lane]
    return _GatedLane(module, lane, tools, probe)


class _GatedLane:
    """A lane module in the runner's shape. Raises while a tool it needs is missing."""

    def __init__(self, module: Any, lane: str, tools: Tuple[str, ...],
                 probe: Optional[Callable[[str], bool]]) -> None:
        self._module, self._lane, self._tools, self._probe = module, lane, tools, probe
        self.AFTER = tuple(getattr(module, "AFTER", ()) or ())

    def units(self, run_dir: Any, asked: Sequence[str]) -> Any:
        if self._lane in tuple(asked):
            tools = self._tools
            if self._lane == "speech" and not _speech_voice_wanted(Path(run_dir), asked):
                tools = tuple(tool for tool in tools if tool != "fish_audio_key")
            for tool in tools:
                if not _present(tool, self._probe, Path(run_dir)):
                    raise ToolMissing(self._lane, tool)
        return self._module.units(run_dir, asked)


def _speech_voice_wanted(root: Path, asked: Sequence[str]) -> bool:
    """The speech lane's own tick rule (lanes/speech.py), read without importing the lane:
    a missing lane module keeps today's behaviour (the lane name carries the voice)."""
    try:
        from .lanes.speech import _wants_voice
    except Exception:  # noqa: BLE001 -- a minimal copy keeps the old gate
        return True
    try:
        return bool(_wants_voice(root, tuple(asked)))
    except Exception:  # noqa: BLE001 -- unreadable ticks keep the old gate
        return True


def missing_tool_question(lane: str, tools: Sequence[str]) -> str:
    """The plain three-part question and next step (same labels as the U40 message file)."""
    thing = LANE_NAMES.get(lane, str(lane).replace("_", " "))
    named = _join([TOOL_NAMES.get(tool, str(tool)) for tool in tools])
    tool_word = "tool" if len(tools) == 1 else "tools"
    parts = {
        "what_happened": f"To make your {thing} I need {named}.",
        "what_to_do": f"Set it up now [How], or build everything else and add your {thing} later?",
        "back_on_track": (f"Everything else starts now and is safe. "
                          f"Your {thing} starts by itself when the {tool_word} is back."),
        "next_step": "Tap Build everything else.",
    }
    return "\n".join(f"{label}: {parts[name]}" for name, label in LABELS)


def default_probe(tool: str, run_dir: Any = None, *, environ: Optional[Mapping[str, str]] = None) -> bool:
    """Look for a tool on this box. Presence only; a secret value is never read into a result."""
    view = os.environ if environ is None else environ
    if tool == "ffmpeg":
        path = None if environ is None else str(view.get("PATH") or "")
        return shutil.which("ffmpeg", path=path) is not None
    if tool in KEY_NAMES:
        return any(str(view.get(name) or "").strip() for name in KEY_NAMES[tool])
    if tool in SKILL_PREFIXES:
        return _skill_present(SKILL_PREFIXES[tool], view)
    if tool == "picture_reader":
        return _picture_reader(run_dir)
    return False


def _present(tool: str, probe: Optional[Callable[[str], bool]], run_dir: Path) -> bool:
    try:
        if probe is not None:
            return bool(probe(tool))
        return bool(default_probe(tool, run_dir))
    except Exception:  # a probe that fails cannot prove the tool is there
        return False


def _asked(root: Path, asked: Optional[Sequence[str]]) -> Tuple[str, ...]:
    if asked is None:
        data = json.loads((root / "RUN.json").read_text(encoding="utf-8"))
        asked = data.get("asked") or ()
    if isinstance(asked, (str, bytes)):
        asked = (asked.decode() if isinstance(asked, bytes) else asked,)
    return tuple(dict.fromkeys(str(lane) for lane in asked))


def _wants_signature_pages(root: Path) -> bool:
    try:
        data = json.loads((root / "RUN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if data.get("signature_pages") is True:
        return True
    pages = str(data.get("pages") or "").strip().lower().replace("-", "_").replace(" ", "_")
    return pages in ("signature", "signature_pages")


def _join(items: Sequence[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f" and {items[-1]}"


def _skills_dir(view: Mapping[str, str]) -> Path:
    override = str(view.get("OC_SKILLS_DIR") or "").strip()
    if override:
        return Path(override)
    home = str(view.get("HOME") or str(Path.home()))
    return Path(home) / ".openclaw" / "skills"


def _skill_present(prefix: str, view: Mapping[str, str]) -> bool:
    try:
        return any(entry.is_dir() and entry.name.startswith(prefix) for entry in _skills_dir(view).iterdir())
    except OSError:
        return False


def _picture_reader(run_dir: Any) -> bool:
    if run_dir is None:
        return False
    try:
        data = json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    models = data.get("models") if isinstance(data.get("models"), dict) else {}
    return any(str(models.get(key) or "").strip() for key in ("picture_reader", "picture_check"))
