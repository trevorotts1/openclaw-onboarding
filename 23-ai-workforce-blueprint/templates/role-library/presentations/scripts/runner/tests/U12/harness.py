"""Fakes and fixtures for the U12 copy lane tests. No network, no real provider, no paid call."""
from __future__ import annotations

import json
import re
import sys
import threading
import types
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.lanes import copy as copy_lane  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer, Unit  # noqa: E402

TITLE = "The Quiet Habit"
OFFER = "The Quiet Habit Course"
FRAME = "quest"
CENTRAL_HOOK = "Small steps keep the promise you made to yourself."
STEPS = ["Name the habit", "Pick one cue", "Keep it small", "Mark the day", "Share the win"]
PHASES = [("avatar", "Avatar"), ("story", "Story"), ("teaching", "Teaching"), ("pitch", "Pitch")]


def _pad(value: str, huge: bool, fill: str = "z") -> str:
    return value + (" " + fill * 4000 if huge else "")


def make_outline(count: int = 100, huge: bool = False) -> Dict[str, Any]:
    if count >= len(PHASES):
        base = count // len(PHASES)
        sizes = [base] * len(PHASES)
        sizes[-1] += count - sum(sizes)
    else:
        sizes = [count]
    layout = []
    start = 1
    for index, size in enumerate(sizes):
        pid, name = PHASES[index] if index < len(PHASES) else ("part%d" % index, "Part %d" % index)
        layout.append((pid, name, start, size, start + size - 1))
        start += size
    first_pid, _first_name, first_start, first_count, _first_end = layout[0]
    central = first_start + (1 if first_count > 1 else 0)
    section_slides = {s + (1 if c > 1 else 0) for _p, _n, s, c, _e in layout[1:]}
    slides = []
    for pid, _name, pstart, pcount, _pend in layout:
        for offset in range(pcount):
            number = pstart + offset
            tags: List[str] = []
            if offset == 0:
                tags.append("PHASE-LABEL")
            if number == central:
                tags += ["CENTRAL-HOOK", "HOOK"]
            elif number in section_slides:
                tags += ["SECTION-HOOK", "HOOK"]
            slides.append({
                "slide": number,
                "phase": pid,
                "label_slide": offset == 0,
                "title": _pad("Topic %03d for the quiet habit" % number, huge),
                "body": _pad("Body for slide %03d." % number, huge),
                "purpose": _pad("Purpose for slide %03d: teach one small step." % number, huge),
                "suggested_image": _pad("A calm picture for slide %03d." % number, huge),
                "tags": tags,
            })
    phases = [{"id": pid, "name": name, "order": index + 1, "start": s, "end": e, "count": c}
              for index, (pid, name, s, c, e) in enumerate(layout)]
    section_hooks = ["Part %d line: keep the next step small." % (i + 1) for i in range(len(layout))]
    return {
        "deck_type": "signature_presentation",
        "title": _pad(TITLE, huge),
        "slide_count": len(slides),
        "minutes": 90,
        "signature_frame": FRAME,
        "teaching_steps": list(STEPS),
        "hook_package": {"central_hook": _pad(CENTRAL_HOOK, huge), "section_hooks": section_hooks},
        "research": {
            "key_points": [_pad("One small habit beats a big plan.", huge)],
            "audience_pains": [_pad("They stop after a week.", huge)],
            "proof": [_pad("A reader kept it for a year.", huge)],
        },
        "arc": {"promise": "A steady rhythm in ten minutes a day.", "turning_point": "The first week.",
                "phases": {pid: name for pid, name, _s, _c, _e in layout}},
        "phases": phases,
        "slides": slides,
    }


def make_offer(huge: bool = False) -> Dict[str, Any]:
    return {
        "title": _pad(TITLE, huge),
        "offer": {
            "name": _pad(OFFER, huge),
            "price": "$97",
            "promise": _pad("A steady habit in ten minutes a day.", huge),
            "what_you_get": [_pad("Five short lessons", huge), _pad("A one-page tracker", huge)],
            "proof": [_pad("One reader kept it a year.", huge)],
            "guarantee": _pad("Try it for two weeks.", huge),
            "honest_scarcity": _pad("The group starts once this season.", huge),
            "close": _pad("Start with one small step today.", huge),
        },
        "call_to_action": _pad("Join the course today.", huge),
    }


def make_run(tmp_path, *, count: int = 100, write_plan: bool = True, huge: bool = False,
             asked: Sequence[str] = ("deck",)):
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title=TITLE, asked=list(asked))
    if write_plan:
        write_plan_files(path, count=count, huge=huge)
    return path


def write_plan_files(run_dir, *, count: int = 100, huge: bool = False):
    root = Path(run_dir)
    (root / "plan").mkdir(parents=True, exist_ok=True)
    (root / "plan" / "outline.json").write_text(
        json.dumps(make_outline(count, huge=huge), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8")
    (root / "plan" / "offer.json").write_text(
        json.dumps(make_offer(huge=huge), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8")
    (root / "plan" / "intake.json").write_text(json.dumps({
        "deck_type": "signature_presentation",
        "topic": _pad("A calm way to build one small habit.", huge),
        "audience": _pad("Busy people who start strong and stop.", huge),
        "goal": _pad("Buy my offer", huge),
        "offer_name": _pad(OFFER, huge),
        "final_price": "$97",
    }), encoding="utf-8")
    (root / "plan" / "sp_intake.json").write_text(json.dumps({
        "deck_type": "signature_presentation",
        "signature_frame": FRAME,
        "answers": {
            "q1": TITLE,
            "q3": _pad("Busy people who start strong and stop.", huge),
            "q8": _pad("Keep it plain and warm.", huge),
        },
    }), encoding="utf-8")


class FakeWriter:
    """Answers copy prompts with valid slide JSON and check prompts with a pass, unless told to fail."""

    def __init__(self, *, fail_checks: Optional[Mapping[int, int]] = None,
                 answers: Optional[Sequence[Any]] = None):
        self.calls: List[Dict[str, Any]] = []
        self.fail_checks = dict(fail_checks or {})
        self.answers = list(answers or [])
        self.lock = threading.Lock()

    def write(self, shared, own, pictures=()):
        with self.lock:
            self.calls.append({"shared": shared, "own": own, "pictures": tuple(pictures or ())})
            if self.answers:
                item = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
                if callable(item):
                    item = item(shared, own, len(self.calls))
                if isinstance(item, BaseException):
                    raise item
                return Answer(item if isinstance(item, str) else json.dumps(item))
        check = re.search(r"Check the words for slide (\d+)", own)
        if check:
            slide = int(check.group(1))
            should_fail = False
            with self.lock:
                if self.fail_checks.get(slide, 0) > 0:
                    self.fail_checks[slide] -= 1
                    should_fail = True
            if should_fail:
                return Answer(json.dumps({
                    "passed": False,
                    "problems": ["The headline says two ideas at once. Pick the one idea this slide must make."],
                }))
            return Answer(json.dumps({"passed": True, "problems": []}))
        copy = re.search(r"Write the words for slide (\d+)", own)
        if copy:
            slide = int(copy.group(1))
            word = "Fixed" if "sent this slide back" in own else "Clear"
            return Answer(json.dumps({
                "headline": "%s Steps For Slide %d" % (word, slide),
                "subhead": "One small step you can take today.",
                "supporting": [],
                "presenter_note": "Say why slide %d matters and what to do next." % slide,
            }))
        raise AssertionError("the test writer got a prompt it did not expect")


class FakeRoom:
    def __init__(self, capacity=1000):
        self.capacity = capacity

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


def fake_plan_lane(outline=None, offer=None):
    """A tiny local lane that writes the two pinned plan files the copy lane waits for."""
    module = types.ModuleType("u12_fake_plan_lane")
    module.AFTER = ()
    data = {"outline": outline if outline is not None else make_outline(3),
            "offer": offer if offer is not None else make_offer()}

    def make_outline_unit(given):
        return given.save(json.dumps(data["outline"], indent=2, sort_keys=True, ensure_ascii=False) + "\n")

    def make_offer_unit(given):
        return given.save(json.dumps(data["offer"], indent=2, sort_keys=True, ensure_ascii=False) + "\n")

    def units(run_dir, asked):
        return [
            Unit("plan/outline", "plan", "local", "plan/outline.json", make_outline_unit),
            Unit("plan/offer", "plan", "local", "plan/offer.json", make_offer_unit),
        ]

    module.units = units
    return module


def run_unit(unit, run_dir, writer, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs={}, writer=writer,
                  write_line=lambda line: None, run_program=lambda argv: None,
                  alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


def unit_named(name, run_dir, asked=("deck",)):
    for unit in copy_lane.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def plain(reason):
    """A reason a person reads: plain words, no codes, no paths, ends on a next step."""
    assert reason.strip().endswith((".", "!", "?")), reason
    assert not re.search(r"AF-[A-Z]", reason), reason
    assert "/" not in reason and "\\" not in reason, reason
    assert not re.search(r"https?://", reason), reason
    assert "try" in reason.lower() or "fix" in reason.lower(), reason


# --- U8-style writer client fakes for AT24 -----------------------------------------------------------

DEEPSEEK_LIVE = ["deepseek-flash", "deepseek-v4.1-flash"]
OPENROUTER_LIVE = [
    "deepseek/deepseek-v4.1-flash-1214",
    "anthropic/claude-sonnet-4",
    "openai/gpt-4o",
    "google/gemini-2.5-pro",
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
    "anthropic/claude-haiku-3",
    "meta/llama-4-70b:free",
]
ROUTER_LIVE = [
    "ds/deepseek-flash",
    "deepseek/deepseek-v4.1-flash-1214",
    "opus-chain",
    "anthropic/claude-sonnet-4",
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
    "anthropic/claude-haiku-3",
]
OLLAMA_LIVE = [
    {"id": "deepseek-v4.1-flash", "size": 30},
    {"id": "llama-3-70b", "size": 70},
    {"id": "gemini-2.5-flash", "size": 20},
    {"id": "gpt-4o-mini", "size": 10},
]


class ListStream(wc.Stream):
    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END

    def close(self):
        self.closed = True


class RoutingTransport:
    """Records every request and answers copy or check prompts from the user message."""

    def __init__(self):
        self.requests: List[Dict[str, Any]] = []
        self.lock = threading.Lock()

    def open(self, request, timeout=None):
        with self.lock:
            self.requests.append(request)
        messages = request["body"].get("messages") or []
        own = messages[-1].get("content") if messages else ""
        if isinstance(own, list):
            own = " ".join(part.get("text", "") for part in own if isinstance(part, dict))
        check = re.search(r"Check the words for slide (\d+)", own or "")
        if check:
            text = json.dumps({"passed": True, "problems": []})
        else:
            copy = re.search(r"Write the words for slide (\d+)", own or "")
            if not copy:
                raise AssertionError("the fake transport got a prompt it did not expect")
            slide = int(copy.group(1))
            text = json.dumps({
                "headline": "Slide %d Learns Fast" % slide,
                "subhead": "You can start today.",
                "supporting": [],
                "presenter_note": "Say why slide %d matters." % slide,
            })
        return ListStream([
            {"choices": [{"delta": {"reasoning_content": "thinking about the slide"}}]},
            {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]},
        ])


def normal_boxes():
    return [
        ("both keys", wc.Box(kind="openclaw", deepseek_key="fake-deepseek-value",
                             openrouter_key="fake-openrouter-value",
                             deepseek_base="http://fake.deepseek/v1",
                             openrouter_base="http://fake.openrouter/v1"),
         {"deepseek": list(DEEPSEEK_LIVE), "openrouter": list(OPENROUTER_LIVE)}),
        ("openrouter only", wc.Box(kind="openclaw", openrouter_key="fake-openrouter-value",
                                   openrouter_base="http://fake.openrouter/v1"),
         {"openrouter": list(OPENROUTER_LIVE)}),
        ("router", wc.Box(kind="claude-nine", router_base="http://127.0.0.1:20128/v1"),
         {"router": list(ROUTER_LIVE)}),
        ("ollama only", wc.Box(kind="openclaw", ollama_key="fake-ollama-value",
                               ollama_base="http://fake.ollama", ollama_model="deepseek-v4.1-flash"),
         {"ollama": list(OLLAMA_LIVE)}),
    ]


def deepseek_only_box():
    return wc.Box(kind="openclaw", deepseek_key="fake-deepseek-value",
                  deepseek_base="http://fake.deepseek/v1")


def make_client(box, live_models, transport, tmp_path):
    return wc.WriterClient(box=box, transport=transport, live_models=live_models,
                           counter_dir=Path(tmp_path) / "writer-counter",
                           u2_results_path=Path(tmp_path) / "no-u2.json")
