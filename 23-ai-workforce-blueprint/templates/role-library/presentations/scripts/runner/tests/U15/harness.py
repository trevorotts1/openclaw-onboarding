"""Fakes for the U15 picture-check tests: fake picture-reading writers, fake KIE and small run folders.

No network, no key, no paid call. The real runner, ladder, ledger, decisions and build_deck read-back run.
U14's fakes are reused for the deck, the fake KIE and the fast clock (the same pair U14 tests).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
for _p in (str(SCRIPTS), str(HERE), str(HERE.parent / "U14")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import u14_fakes as F  # noqa: E402
import build_deck as bd  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.lanes import picture_check, pictures  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Given, Unit  # noqa: E402

SUNBURST = F.SUNBURST
FLARE = F.FLARE


# --- a fast maker pin (U14's own skill read is covered by U14's suite) ---------------------------------

def fast_makers(run_dir, kind="slide"):
    quality = "high" if kind == "slide" else "medium"
    first = {"name": "sunburst", "text_to_image": SUNBURST[0], "image_to_image": SUNBURST[1],
             "photo_field": "input_urls", "most_photos": 16, "quality": quality, "output_format": None,
             "longest_prompt": 20000, "price": {"credits": 19.27, "usd_per_credit": 0.005}}
    second = {"name": "flare", "text_to_image": FLARE[0], "image_to_image": FLARE[1],
              "photo_field": "input_urls", "most_photos": 16, "quality": quality, "output_format": None,
              "longest_prompt": 20000, "price": {"credits": 19.27, "usd_per_credit": 0.005}}
    return {"model": SUNBURST[0], "first": first, "second": second, "note": ""}


class _Lease:
    pass


def patch_pictures(monkeypatch):
    """Keep U14's lane but skip Skill 74, the shared counter wait and the prompt pin subprocess."""
    monkeypatch.setattr(pictures, "choose_makers", fast_makers)
    monkeypatch.setattr(pictures, "_kie_key", lambda: F.KEY)
    monkeypatch.setattr(pictures, "_photos", lambda run_dir, number: [])
    monkeypatch.setattr(pictures.governor, "acquire", lambda *a, **k: _Lease())
    monkeypatch.setattr(pictures.governor, "release", lambda lease: None)
    monkeypatch.setattr(bd, "_ensure_english_pin", lambda text: text)


# --- the fake picture-reading model and the fake writer client ----------------------------------------

class Pick:
    def __init__(self, role, provider, model, family):
        self.role, self.provider, self.model, self.family = role, provider, model, family


class FakeWriters:
    """A fake writer client for the picture-reading model. Answers JSON like the real checker prompt asks."""

    def __init__(self, failing=(), problems=None, answer_for=None, checker_family="gemini",
                 bulk_family="deepseek", exception=None, model="google/gemini-2.5-flash"):
        self.failing = set(int(n) for n in failing)
        self.problems = list(problems or ["The picture needs one more pass."])
        self.answer_for = answer_for
        self.calls = []
        self.counter = 0
        self.exception = exception
        self.checker = Pick("checker", "openrouter", model, checker_family)
        self.bulk = Pick("bulk", "deepseek", "deepseek-flash", bulk_family)
        self.next = Pick("next", "openrouter", "deepseek/deepseek-v4.1-flash-1214", bulk_family)
        self.strong = Pick("strong", "deepseek", "deepseek-flash", bulk_family)

    def picks(self):
        return {"bulk": self.bulk, "next": self.next, "strong": self.strong, "checker": self.checker}

    def checker_exception(self):
        return self.exception

    def writer_for(self, unit, rung=1):
        return BoundFake(self, unit, rung)


class BoundFake:
    def __init__(self, client, unit, rung):
        self.client, self.unit, self.rung = client, unit, rung

    def write(self, shared, own, pictures=()):
        self.client.calls.append({"unit": self.unit.name, "rung": self.rung, "shared": shared,
                                  "own": own, "pictures": list(pictures)})
        number = slide_number_from(own, self.unit.name)
        if self.client.answer_for is not None:
            text = self.client.answer_for(number, self.unit, shared, own, list(pictures), self.client)
        elif number in self.client.failing:
            problem = self.client.problems[self.client.counter % len(self.client.problems)]
            self.client.counter += 1
            text = json.dumps({"passed": False, "problems": [problem]})
        else:
            text = json.dumps({"passed": True, "problems": []})
        return unit_api.Answer(text)


def slide_number_from(own, unit_name):
    import re
    match = re.search(r"slide (\d+)", str(own))
    if match:
        return int(match.group(1))
    match = re.search(r"slide-(\d+)", str(unit_name))
    return int(match.group(1)) if match else 0


# --- run folders, units and direct unit runs ----------------------------------------------------------

def copies_for(slides, words=None):
    out = {}
    for n in range(1, slides + 1):
        lines = (words or {}).get(n) or ["Slide %d headline" % n, "Slide %d subhead" % n]
        out[n] = {"slide": n, "on_slide_words": list(lines)}
    return out


def make_run(path, slides=1, copies=None, rows=None, style=None, cast=None, intake=None):
    """A run folder with an outline, copy files and prompt files. No picture yet."""
    copy_docs = copies if copies is not None else copies_for(slides)
    if cast is not None:
        for n, doc in copy_docs.items():
            doc.setdefault("cast", cast)
    run = F.make_deck(path, slides, copies=copy_docs, rows=rows, intake=intake)
    if style is not None:
        (run / "plan" / "style.json").write_text(json.dumps(style), encoding="utf-8")
    return run


def put_picture(run, number, png_bytes=None, name=None):
    run = Path(run)
    (run / "renders").mkdir(parents=True, exist_ok=True)
    path = run / "renders" / (name or ("slide-%03d.png" % number))
    path.write_bytes(png_bytes if png_bytes is not None else F.png(2560, 1440, "slide-%d" % number))
    return path


def unit_for(run, number):
    for unit in picture_check.units(run, ["deck"]):
        if unit.name == "picture_check/slide-%03d" % number:
            return unit
    raise AssertionError("no check unit for slide %d" % number)


def run_unit(unit, run, writer, *, answer=None, rung=1, last_reason="", inputs=None, alive=None,
             write_line=None):
    """Run one try of a unit directly, like runner.run_once."""
    run = Path(run)
    lines = []
    if inputs is None:
        inputs = {}
        for need in unit.needs:
            if need.startswith("picture/"):
                number = int(need.split("-")[-1])
                inputs[need] = run / "renders" / ("slide-%03d.png" % number)
    given = Given(unit=unit, run_dir=run, inputs=inputs, writer=writer,
                  write_line=write_line or lines.append, run_program=lambda argv: None,
                  alive=alive or (lambda: None), overdue=lambda: False, rung=rung,
                  last_reason=last_reason, answer=answer)
    result = unit_api.run_once(given)
    return result, lines


def runner_for(run, modules, writers, *, clock=None, tick_seconds=0.001, idle_seconds=0.002):
    return Runner(run, modules=modules, writers=writers, safe_width=F.Room(),
                  money=MoneyGuard(0.0), clock=clock or (lambda: __import__("time").monotonic()),
                  tick_seconds=tick_seconds, idle_seconds=idle_seconds, warn=lambda line: None)


def answer_decision(run, question, key):
    """Append a person's answer line to decisions.jsonl, the way a door or card does."""
    from datetime import datetime
    record = dict(question, state="answered", answer=key,
                  answered_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                  answered_by="person", answered_from="card")
    with open(Path(run) / "decisions.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps(record) + "\n")
    return record


def units_json(run):
    return json.loads((Path(run) / "units.json").read_text(encoding="utf-8"))["units"]
