"""Fakes and fixtures for the U18 pages lane tests. No network, no real provider, no paid call."""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner.lanes import pages as pages_lane  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer, Unit  # noqa: E402

TITLE = "The Quiet Habit"
OFFER = "The Quiet Habit Course"
PRICE = "$497"
PROMISE = "A steady rhythm in ten minutes a day."
AUDIENCE = "Busy people who start strong and stop."
SLUG = "quiet-habit"
COMPANY = "Quiet Habit Studio"

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 48

PAGE_REPLIES = {
    "sales": {
        "headline": "Build a habit that stays",
        "subhead": "The Quiet Habit Course for busy people who start strong and stop.",
        "proof": "One reader kept the habit for a year.",
        "cta": "Get the course",
    },
    "checkout": {
        "headline": "Complete Your Order",
        "subhead": OFFER,
        "order_line": OFFER + " - " + PRICE,
        "reassurance": "Your details are safe with us.",
        "cta": "Complete Order",
    },
    "vsl": {
        "headline": "Watch the Quiet Habit training",
        "subhead": "A calm plan for busy people who start strong and stop.",
        "cta": "Watch the free training",
    },
}


def make_run(tmp_path, *, asked=("sales_page", "checkout_page", "vsl_page"), slug=SLUG,
             with_plan=True):
    """One run folder with the pinned plan folder (intake, outline, offer)."""
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title=TITLE, asked=list(asked))
    plan = path / "plan"
    plan.mkdir(parents=True, exist_ok=True)
    intake = {
        "deck_slug": slug,
        "title": TITLE,
        "topic": "A calm way to build one small habit.",
        "audience": AUDIENCE,
        "goal": "Buy my offer",
        "offer_name": OFFER,
        "final_price": PRICE,
        "duration_min": 45,
        "cta_action": "Get the course",
        "brand_primary": "#1a2b6d",
        "company": COMPANY,
    }
    outline = {
        "deck_type": "presentation",
        "title": TITLE,
        "slide_count": 3,
        "minutes": 45,
        "research": {"key_points": ["One small cue beats a big plan."],
                     "audience_pains": ["They stop after a week."],
                     "proof": ["A reader kept it for a year."]},
        "arc": {"promise": PROMISE, "turning_point": "The first small cue stayed.",
                "phases": {"opening": "Their story", "body": "The steps", "close": "The offer"}},
        "hook_package": {"central_hook": "Small steps keep the promise you made to yourself.",
                         "section_hooks": ["You know the ache of stopping.",
                                           "One small cue stayed.",
                                           "The next step is yours."]},
        "slides": [{"slide": n, "phase": "opening" if n == 1 else "body",
                    "label_slide": n == 1, "title": "Slide %d" % n,
                    "body": "Slide %d body." % n, "purpose": "Plan slide %d." % n,
                    "suggested_image": "A visual for slide %d." % n, "tags": []}
                   for n in range(1, 4)],
    }
    offer = {
        "title": TITLE,
        "deck_type": "presentation",
        "minutes": 45,
        "offer": {
            "name": OFFER,
            "price": PRICE,
            "promise": PROMISE,
            "what_you_get": ["Five short lessons", "A one-page tracker"],
            "proof": ["One reader kept it a year."],
            "guarantee": "Try it for two weeks.",
            "honest_scarcity": "The group starts once this season.",
            "close": "Start with one small step today.",
        },
        "research": {"key_points": ["Small cues win."],
                     "audience_pains": ["Starting strong then stopping."],
                     "sources": []},
        "call_to_action": "Get the course",
        "offer_tokens": [OFFER],
    }
    if with_plan:
        (plan / "intake.json").write_text(json.dumps(intake, indent=2), encoding="utf-8")
        (plan / "outline.json").write_text(json.dumps(outline, indent=2), encoding="utf-8")
        (plan / "offer.json").write_text(json.dumps(offer, indent=2), encoding="utf-8")
    return path


def run_runner(runner, timeout=30.0):
    """Run the real runner in a thread so a stuck decision wait fails the test instead of hanging."""
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("summary", runner.run()), daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        runner.stop()
        thread.join(5)
        raise AssertionError("the runner did not finish in time: %r" % (box.get("summary"),))
    return box["summary"]


def write_copy(run_dir, role, data=None):
    path = Path(run_dir) / "copy" / ("page-%s.json" % role)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"page": role}
    payload.update(PAGE_REPLIES[role] if data is None else data)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return path


def write_design(run_dir, role, data=PNG):
    path = Path(run_dir) / "renders" / ("page-%s.png" % role)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def unit_named(run_dir, name, asked=("sales_page", "checkout_page", "vsl_page")):
    for unit in pages_lane.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def default_inputs(unit, run_dir):
    root = Path(run_dir)
    out = {}
    for need in unit.needs:
        if need == "plan/outline":
            out[need] = root / "plan" / "outline.json"
        elif need == "plan/offer":
            out[need] = root / "plan" / "offer.json"
        elif need.startswith("page_copy/"):
            out[need] = root / "copy" / ("page-%s.json" % need.split("/", 1)[1])
        elif need.startswith("page_design/"):
            out[need] = root / "renders" / ("page-%s.png" % need.split("/", 1)[1])
    return out


def run_unit(unit, run_dir, writer=None, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs=default_inputs(unit, run_dir),
                  writer=writer, write_line=lambda line: None,
                  run_program=lambda argv: None, alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


class FakeWriter:
    """Answers page copy JSON by role; overrides may be a value, a list, a callable or an error."""

    def __init__(self, replies=None):
        self.calls = []
        self.replies = dict(replies or {})

    def _take(self, value, own):
        if isinstance(value, list):
            value = value.pop(0) if len(value) > 1 else value[0]
        if isinstance(value, BaseException):
            raise value
        if callable(value):
            return value(own, len(self.calls))
        return value

    def write(self, shared, own, pictures=()):
        self.calls.append({"shared": shared, "own": own, "pictures": tuple(pictures)})
        for role, phrase in (("sales", "sales page"), ("checkout", "checkout page"),
                             ("vsl", "video sales letter page")):
            if phrase in own:
                value = self._take(self.replies.get(role, PAGE_REPLIES[role]), own) \
                    if role in self.replies else json.dumps(PAGE_REPLIES[role])
                break
        else:
            if "slide copy" in own:
                value = self._take(self.replies.get("slide", '{"title": "Slide copy"}'), own)
            else:
                value = self._take(self.replies.get("default", "{}"), own)
        return Answer(value if isinstance(value, str) else json.dumps(value))


class Lines:
    """Records ledger lines for a unit try, and mirrors them into a shared op list."""

    def __init__(self, ops=None):
        self.lines = []
        self.ops = ops

    def __call__(self, line):
        self.lines.append(dict(line))
        if self.ops is not None:
            self.ops.append(("line", line.get("event")))


class FakeKie:
    """A fake KIE behind the real lane code; records every call in one ordered op list."""

    def __init__(self, ops=None):
        self.ops = ops if ops is not None else []
        self.task_ids = ["task-page-1", "task-page-2", "task-page-3", "task-page-4"]
        self.next_task = 0
        self.submit_errors = []
        self.poll_results = {}
        self.download_errors = []
        self.download_bytes = PNG
        self.last_entry = None
        self.last_key = None


def install_fake_kie(monkeypatch, kg):
    """Fake only the network edges + the counter touch points; the lane code runs for real."""
    import kie_generate

    monkeypatch.setenv("KIE_API_KEY", "fake-kie-key-for-tests")

    def acquire(key):
        kg.ops.append(("acquire", key))
        return ("lease", key)

    def release(lease):
        kg.ops.append(("release", lease))

    def answer(code, key):
        kg.ops.append(("answer", code, key))

    def submit(entry, api_key):
        kg.ops.append(("submit", entry.get("slide")))
        kg.last_entry = entry
        kg.last_key = api_key
        if kg.submit_errors:
            exc = kg.submit_errors.pop(0)
            if exc is not None:
                raise exc
        task_id = kg.task_ids[kg.next_task]
        kg.next_task += 1
        return task_id

    missing = object()

    def poll(task_id, api_key):
        kg.ops.append(("look", task_id))
        value = kg.poll_results.get(task_id, missing)
        if value is missing:
            return {"state": "success", "result_url": "https://fake.test/%s.png" % task_id}
        if isinstance(value, list):
            value = value.pop(0) if len(value) > 1 else value[0]
        if isinstance(value, BaseException):
            raise value
        if value is None:
            return {"state": "waiting", "result_url": None}
        return value

    def download(url, dest, api_key):
        kg.ops.append(("fetch", url))
        if kg.download_errors:
            exc = kg.download_errors.pop(0)
            if exc is not None:
                raise exc
        Path(dest).write_bytes(kg.download_bytes)

    monkeypatch.setattr(pages_lane, "_acquire_kie_turn", acquire)
    monkeypatch.setattr(pages_lane, "_release_kie_turn", release)
    monkeypatch.setattr(pages_lane, "_report_kie_answer", answer)
    monkeypatch.setattr(kie_generate, "_submit_slide", submit)
    monkeypatch.setattr(kie_generate, "poll_task_once", poll)
    monkeypatch.setattr(kie_generate, "_download", download)
    monkeypatch.setattr(pages_lane, "_wait", lambda: kg.ops.append(("wait",)))
    return kg


class FakeRoom:
    def __init__(self, capacity=1000):
        self.capacity = capacity

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


class FakePlanLane:
    """A tiny stand-in for the plan lane: writes the pinned plan files and finishes."""

    def units(self, run_dir, asked):
        root = Path(run_dir)

        def write_outline(given):
            data = (root / "plan" / "outline.json").read_text(encoding="utf-8")
            return given.save(data)

        def write_offer(given):
            data = (root / "plan" / "offer.json").read_text(encoding="utf-8")
            return given.save(data)

        return [Unit("plan/outline", "plan", "local", "plan/outline.json", write_outline),
                Unit("plan/offer", "plan", "local", "plan/offer.json", write_offer)]


class FakeDeckCopyLane:
    """Four slide-copy units for the AT31 ledger ordering check."""

    def __init__(self, count=4):
        self.count = count

    def units(self, run_dir, asked):
        if "deck" not in asked:
            return []
        out = []
        for n in range(1, self.count + 1):
            def work(given, number=n):
                answer = given.writer.write(
                    "You write slide copy.", "Write the slide copy for slide %d." % number)
                return given.save(answer.text)

            out.append(Unit("copy/slide-%03d" % n, "deck", "bulk",
                            "copy/slide-%03d.json" % n, work,
                            needs=("plan/outline", "plan/offer")))
        return out


class AT31Writer(FakeWriter):
    """Slide copy waits until a page-copy unit is also being written: page copy starts mid-deck."""

    def __init__(self):
        super().__init__()
        self.page_started = threading.Event()

    def write(self, shared, own, pictures=()):
        if own.startswith("Write the slide copy"):
            if not self.page_started.wait(30.0):
                raise AssertionError("the page copy never started while the slide copy was waiting")
            self.calls.append({"shared": shared, "own": own, "pictures": tuple(pictures)})
            return Answer('{"title": "Slide copy"}')
        answer = super().write(shared, own, pictures)
        self.page_started.set()
        return answer
