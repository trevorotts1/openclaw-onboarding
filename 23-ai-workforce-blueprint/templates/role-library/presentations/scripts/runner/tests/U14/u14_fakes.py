"""Fakes for the U14 picture tests: a fake KIE under urlopen, a fake live model list, a deck, a fast clock.

No network, no key, no paid call. The real runner, ledger, governor, shared counter and build_deck code run.
"""
import importlib.util
import io
import json
import re
import struct
import sys
import threading
import time
import types
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = HERE.parents[7]
for _p in (str(SCRIPTS), str(REPO / "shared-utils")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_deck as bd  # noqa: E402
from presentation_job import governor  # noqa: E402
from runner.lanes import pictures  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402

KEY = "not-a-real-key-u14"
SUNBURST = ("gpt-image-2-6/sunburst-text-to-image", "gpt-image-2-6/sunburst-image-to-image")
FLARE = ("gpt-image-2-6/flare-text-to-image", "gpt-image-2-6/flare-image-to-image")
BANANA = "nano-banana-3"


def isolate(monkeypatch, tmp_path):
    """The counter, the governor's store and the key all stay inside tmp_path."""
    monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(tmp_path / "counter"))
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(exist_ok=True)
    monkeypatch.setenv("KIE_API_KEY", KEY)
    monkeypatch.setattr(bd, "SECRETS_CANDIDATES", [])
    monkeypatch.setattr(governor, "_kie_hook", None)
    governor.set_log_path(str(tmp_path / "governor_log.jsonl"))
    with governor._lock:
        governor._state.clear()
        governor._kie_said.clear()


def fast_clock(monkeypatch, times):
    """The real clock, `times` as fast, for every module that reads time.time / monotonic / sleep."""
    wall, mono, sleep = time.time, time.monotonic, time.sleep
    wall0, mono0 = wall(), mono()
    monkeypatch.setattr(time, "time", lambda: wall0 + (wall() - wall0) * times)
    monkeypatch.setattr(time, "monotonic", lambda: mono0 + (mono() - mono0) * times)
    monkeypatch.setattr(time, "sleep", lambda s: sleep(max(0.0, s) / times))


# --- the fake KIE -------------------------------------------------------------------------------------

def png(width, height, words):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) \
        + b"\x08\x02\x00\x00\x00" + words.encode()


class FakeKie:
    """Answers createTask, recordInfo and the picture links the way urlopen would.

    start(n, job)    -> None (take it), a code (HTTP or, as {"body": code}, inside a 200), or an exception to raise.
    finish(job)      -> seconds until the picture is ready, None for never, or "fail".
    """

    def __init__(self, start=None, finish=0.0, credits=None, size=lambda job: (2560, 1440), download=None):
        self._start = start or (lambda n, job: None)
        self._finish = finish if callable(finish) else (lambda job: finish)
        self._credits, self._size, self._download = credits, size, download or (lambda n, job: None)
        self.asked, self.jobs, self.looks, self.fetched = [], {}, [], []
        self.lock = threading.Lock()

    def urlopen(self, req, timeout=None):
        url = req.full_url
        assert req.get_header("Authorization") == "Bearer " + KEY
        if url == bd.CREATE_URL:
            return self._create(json.loads(req.data))
        if url.startswith(bd.POLL_URL):
            return self._look(parse_qs(urlparse(url).query)["taskId"][0])
        if url.startswith("https://cdn.example/"):
            return self._fetch(self.jobs[urlparse(url).path.strip("/")[:-4]])
        raise AssertionError("a call to somewhere else: %s" % url)

    def _create(self, body):
        found = re.search(r"\[(?:slide|look) (\d+)\]", body["input"]["prompt"])
        job = types.SimpleNamespace(t=time.time(), slide=int(found.group(1)), model=body["model"], body=body, id=None)
        with self.lock:
            self.asked.append(job)
            answer = self._start(len(self.asked), job)
            if answer is None:
                job.id = "task-%d" % (len(self.jobs) + 1)
                self.jobs[job.id] = job
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, int):
            raise urllib.error.HTTPError(bd.CREATE_URL, answer, "no", {}, io.BytesIO(b"{}"))
        return _reply({"code": answer["body"]} if answer else {"code": 200, "data": {"taskId": job.id}})

    def _look(self, task_id):
        job, now = self.jobs[task_id], time.time()
        self.looks.append((now, task_id))
        wait = self._finish(job)
        if wait == "fail":
            return _reply({"code": 200, "data": {"state": "fail", "failMsg": "no", "creditsConsumed": self._credits}})
        if wait is None or now < job.t + wait:
            return _reply({"code": 200, "data": {"state": "generating"}})
        return _reply({"code": 200, "data": {"state": "success", "creditsConsumed": self._credits, "resultJson":
                       json.dumps({"resultUrls": ["https://cdn.example/%s.png" % task_id]})}})

    def _fetch(self, job):
        self.fetched.append(job.id)
        trouble = self._download(len(self.fetched), job)
        if trouble:
            raise trouble
        return io.BytesIO(png(*self._size(job), words=job.id))

    def starts(self, slide=None):
        """The starts KIE took, oldest first."""
        return [job for job in self.asked if job.id and slide in (None, job.slide)]


def _reply(data):
    return io.BytesIO(json.dumps(data).encode())


def plug_in(monkeypatch, kie):
    monkeypatch.setattr(bd, "_open_keyed", kie.urlopen)
    monkeypatch.setattr(bd, "_open_download", kie.urlopen)
    return kie


# --- Skill 74 with a fake live list -------------------------------------------------------------------

def live_list(monkeypatch, tmp_path, *, drop=(), add=(), prices=None, schemas=None, offline=False):
    """The real Skill 74 code over a fake live list made from the one it ships with."""
    spec = importlib.util.spec_from_file_location("u14_skill_74", bd.KPE.find_adapter())
    skill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(skill)
    real = skill.Adapter
    token_price = skill.load_price_evidence()["token_priced_catalog_row"]["pricingDesc"]

    class FakeAdapter(real):
        def __init__(self):
            super().__init__(env={"HOME": str(tmp_path / "skill74"), "PATH": "/usr/bin:/bin"})

        def catalog(self):
            if offline:
                raise skill.KieError("network", "network error")
            rows = []
            for model, entry in self.registry()[1].items():
                if model not in drop:
                    text = token_price if "gpt-image-2-6" in model else (entry.get("pricing") or {}).get("raw")
                    rows.append({"model": model, "taskType": entry["taskType"],
                                 "pricingDesc": (prices or {}).get(model, text)})
            return rows + [dict(row) for row in add], time.time(), "live"

        def schema(self, model):
            if model in (schemas or {}):
                return schemas[model], time.time(), "live"
            raise skill.KieError("network", "network error")

    skill.Adapter = FakeAdapter
    monkeypatch.setattr(pictures, "_skill_74", lambda: skill)
    return skill


# --- a deck, and the lane that stands in for the plan and prompt lanes --------------------------------

def make_deck(path, slides, *, intake=None, run=None, rows=None, copies=None, chars=19000, long_slides=()):
    """A run folder whose plan, copy and prompts are fixtures. `rows` and `copies` add fields for one slide."""
    path = Path(path)
    RunFolder.create(path, run="run-1", title="Test talk", asked=["deck"])
    if run:
        saved = json.loads((path / "RUN.json").read_text())
        (path / "RUN.json").write_text(json.dumps(dict(saved, **run)))
    (path / "plan" / "intake.json").write_text(json.dumps(intake or {}))
    (path / "plan" / "outline.json").write_text(json.dumps(
        {"slides": [dict({"slide": n}, **(rows or {}).get(n, {})) for n in range(1, slides + 1)]}))
    for n in range(1, slides + 1):
        (path / "copy" / ("slide-%03d.json" % n)).write_text(json.dumps(dict({"slide": n}, **(copies or {}).get(n, {}))))
        (path / "prompts" / ("slide-%03d.txt" % n)).write_text(
            prompt("slide", n, 20600 if n in long_slides else chars))
    return path


def prompt(word, number, chars):
    text = "[%s %d] A calm room with warm window light and one clear idea. " % (word, number)
    return (text * (chars // len(text) + 1))[:chars]


def feeder():
    """Units plan/outline and prompt/slide-NNN over the files make_deck wrote."""
    def keep(file):
        return lambda given: given.save((given.run_dir / file).read_bytes())

    def units(run_dir, asked):
        slides = json.loads((Path(run_dir) / "plan" / "outline.json").read_text())["slides"]
        return [Unit("plan/outline", "plan", "local", "plan/outline.json", keep("plan/outline.json"))] + [
            Unit("prompt/slide-%03d" % s["slide"], "deck", "local", "prompts/slide-%03d.txt" % s["slide"],
                 keep("prompts/slide-%03d.txt" % s["slide"]), needs=("plan/outline",)) for s in slides]
    return types.SimpleNamespace(__name__="u14_feeder", units=units)


class Room:
    def room(self, in_flight):
        return 1000


def runner(path, *extra, modules=None, money=None):
    return Runner(path, modules=modules or [feeder(), pictures, *extra], safe_width=Room(),
                  money=money or MoneyGuard(0.0), clock=lambda: time.monotonic(), warn=lambda line: None)


def run_deck(path, *extra, limit=150, **kw):
    """Run to the end. `limit` is real seconds; a run that is not done by then fails the test."""
    r = runner(path, *extra, **kw)
    stop = threading.Timer(limit, r.stop)
    stop.start()
    try:
        summary = r.run()
    finally:
        stop.cancel()
    assert summary["state"] == "done", (summary, [line for line in ledger(path) if line["event"] != "ready"][-8:])
    return r


class running:
    """A runner in its own thread, for runs that stop at a question."""

    def __init__(self, path, *extra, **kw):
        self.r = runner(path, *extra, **kw)

    def __enter__(self):
        self.thread = threading.Thread(target=self.r.run, daemon=True)
        self.thread.start()
        return self.r

    def __exit__(self, *exc):
        self.r.stop()
        self.thread.join(20)


_real_mono, _real_sleep = time.monotonic, time.sleep


def wait_for(check, limit=60.0):
    end = _real_mono() + limit
    while not check():
        assert _real_mono() < end, "waited too long"
        _real_sleep(0.02)


# --- reading a run ------------------------------------------------------------------------------------

def ledger(path, unit=None, event=None):
    return [line for line in read_lines(Path(path) / "ledger.jsonl")
            if unit in (None, line.get("unit")) and event in (None, line["event"])]


def questions(path, state="open"):
    """The questions whose last line is in this state."""
    file, last = Path(path) / "decisions.jsonl", {}
    for raw in file.read_text().splitlines() if file.exists() else ():
        line = json.loads(raw)
        last[(line["id"], line.get("unit"))] = line
    return [line for line in last.values() if line["state"] == state]


def answer(path, question, state, words):
    with open(Path(path) / "decisions.jsonl", "a") as out:
        out.write(json.dumps(dict(question, state=state, answer=words)) + "\n")


def picture(path, number):
    """Which task's picture is in place for a slide."""
    return (Path(path) / "renders" / ("slide-%03d.png" % number)).read_bytes()[29:].decode()


def worst_window(times, window=10.0):
    return max(sum(1 for u in times if t <= u < t + window) for t in times)
