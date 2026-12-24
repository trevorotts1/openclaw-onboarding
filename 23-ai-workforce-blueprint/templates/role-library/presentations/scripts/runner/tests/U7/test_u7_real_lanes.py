"""U7 real-lanes tests: the runner's own loading of the repo's real lane files.

(a) every real lane file loads the way the runner loads it (discover_lanes);
(b) the real runner program, as its own process on the real lanes, offline with the
    loopback fake writer the U9a real-runner tests use, comes up, writes units.json
    with units of each lane that can list them at the start, and stops cleanly;
(c) with a small finished plan in the run folder, every name a unit needs is made
    by some unit, across the real lanes (bundle.py/deliver.py are taken in when
    they are on this tree and skipped when they are not).
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
RUNNER_DIR = SCRIPTS / "runner"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner.runner import _load_lane_file, discover_lanes  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

ALL_LANES = ("plan", "deck", "speech", "video", "sales_page", "checkout_page", "vsl_page",
             "workbook", "infographic", "emails", "motion", "bundle")

TITLE = "The Quiet Habit"
OFFER = "The Quiet Habit Course"
PROMISE = "A steady habit in ten minutes a day."


def _finished_plan():
    rows = [
        {"slide": 1, "phase": "avatar", "label_slide": True, "tags": ["PHASE-LABEL"]},
        {"slide": 2, "phase": "avatar", "label_slide": False, "tags": ["CENTRAL-HOOK", "HOOK"]},
        {"slide": 3, "phase": "story", "label_slide": True, "tags": ["PHASE-LABEL"]},
        {"slide": 4, "phase": "teaching", "label_slide": True, "tags": ["PHASE-LABEL", "STEP-1"]},
        {"slide": 5, "phase": "teaching", "label_slide": False, "tags": ["STEP-2"]},
        {"slide": 6, "phase": "teaching", "label_slide": False, "tags": ["STEP-3"]},
        {"slide": 7, "phase": "pitch", "label_slide": True, "tags": ["PHASE-LABEL"]},
        {"slide": 8, "phase": "pitch", "label_slide": False, "tags": []},
    ]
    slides = [{"slide": r["slide"], "phase": r["phase"], "label_slide": r["label_slide"],
               "title": "Habit step %d" % r["slide"], "body": "Body for slide %d." % r["slide"],
               "purpose": "Purpose for slide %d." % r["slide"],
               "suggested_image": "A clear picture for slide %d." % r["slide"],
               "tags": list(r["tags"])} for r in rows]
    outline = {
        "title": TITLE, "slide_count": len(slides), "minutes": 45, "teaching_steps": 3,
        "hook_package": {"central_hook": "Small steps keep the promise you made to yourself.",
                         "section_hooks": ["One small cue", "One short lesson", "One shared win"]},
        "research": {"key_points": ["One small habit beats a big plan."],
                     "audience_pains": ["They stop after a week."],
                     "proof": ["A reader kept it for a year."]},
        "arc": {"promise": PROMISE, "turning_point": "The first week they kept it small.", "phases": {}},
        "phases": [{"id": "avatar", "name": "Avatar Section", "order": 1, "start": 1, "end": 2, "count": 2}],
        "slides": slides,
    }
    offer = {"offer": {"name": OFFER, "price": "$497", "promise": PROMISE,
                       "what_you_get": ["Five short lessons", "A one-page tracker", "Daily prompts"],
                       "proof": ["One reader kept it a year."], "guarantee": "Try it for two weeks.",
                       "honest_scarcity": "The group starts once this season.",
                       "close": "Start with one small step today."},
             "research": {"key_points": ["Small cues win."],
                          "audience_pains": ["Starting strong then stopping."], "sources": []}}
    intake = {"title": TITLE, "client_name": "Test Client",
              "audience": "busy people who start strong and stop",
              "offer_name": OFFER, "final_price": "$497", "duration_min": 45,
              "cta_action": "Get the course",
              "brand": {"palette": {"primary": "#3D2B1F", "secondary": "#C0653C",
                                     "accent": "#C9A227", "base": "#F5EDE3", "ink": "#3D2B1F"}}}
    return outline, offer, intake


def _make_run(tmp_path, name="run"):
    run_dir = Path(tmp_path) / name
    RunFolder.create(run_dir, run="run-1", title=TITLE, asked=list(ALL_LANES))
    return run_dir


# --- (a) every real lane file loads the way the runner loads it -----------------------------------

def test_every_real_lane_file_loads_the_way_the_runner_loads_it():
    modules = discover_lanes()
    expected = {p.resolve() for p in sorted((RUNNER_DIR / "lanes").glob("*.py"))
                if not p.name.startswith("_")}
    for extra in ("bundle.py", "deliver.py"):
        if (RUNNER_DIR / extra).is_file():
            expected.add((RUNNER_DIR / extra).resolve())
    assert {Path(m.__file__).resolve() for m in modules} == expected
    assert len(modules) == len(expected)
    for module in modules:
        assert callable(getattr(module, "units", None)), module.__file__
        # registered before exec, so a dataclass in the file finds its module; kept after success
        assert sys.modules.get(module.__name__) is module, module.__name__
    speech = next(m for m in modules if Path(m.__file__).name == "speech.py")
    assert speech.Slide(number=1, title="t", stage="WELCOME", kind="normal",
                        purpose="p", body="b", image="", budget=10).budget == 10


_BROKEN_LANE = (
    "from dataclasses import dataclass\n"
    "\n"
    "@dataclass(frozen=True)\n"
    "class Slide:\n"
    "    number: int\n"
    "\n"
    "raise RuntimeError('broken lane')\n"
)


def test_a_lane_file_that_fails_to_load_leaves_nothing_registered(tmp_path):
    path = tmp_path / "broken_lane.py"
    path.write_text(_BROKEN_LANE, encoding="utf-8")
    name = "presentation_lane_%s_%s" % (path.stem, abs(hash(str(path.resolve()))))
    with pytest.raises(RuntimeError, match="broken lane"):
        _load_lane_file(path)
    assert name not in sys.modules


def test_interview_helpers_load_file_registers_and_cleans_up(tmp_path):
    from runner.interview_helpers import _load_file

    good = tmp_path / "probe_good.py"
    good.write_text("from dataclasses import dataclass\n\n\n"
                    "@dataclass(frozen=True)\nclass Slide:\n    number: int\n", encoding="utf-8")
    try:
        module = _load_file("u7_probe_good", good)
        assert sys.modules.get("u7_probe_good") is module
        assert module.Slide(2).number == 2
    finally:
        sys.modules.pop("u7_probe_good", None)

    bad = tmp_path / "probe_bad.py"
    bad.write_text(_BROKEN_LANE, encoding="utf-8")
    with pytest.raises(RuntimeError, match="broken lane"):
        _load_file("u7_probe_bad", bad)
    assert "u7_probe_bad" not in sys.modules


# --- (b) the real runner program on the real lanes ------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send_json(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send_json({"data": [{"id": "fake-flash-1"}, {"id": "fake-pro-1"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        lines = [
            'data: {"choices": [{"delta": {"content": "hello slide one"}, "finish_reason": null}]}',
            'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}',
            "data: [DONE]",
            "",
        ]
        body = "\n".join(lines).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def _pid(path):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def _alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True


def _kill_leftovers(run_dir, proc=None):
    for pid_file, sig in (("watchdog.pid", signal.SIGTERM), ("runner.pid", signal.SIGKILL)):
        pid = _pid(Path(run_dir) / pid_file)
        if pid and _alive(pid):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    if proc is not None and proc.poll() is None:
        proc.kill()
    if proc is not None:
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def test_real_runner_program_starts_on_real_lanes_writes_units_and_stops_cleanly(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    run_dir = _make_run(tmp_path)
    home, temp = tmp_path / "home", tmp_path / "tmp"
    home.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home),
           "TMPDIR": str(temp), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "en_US.UTF-8",
           "DEEPSEEK_API_KEY": "fake-test-key-not-real",
           "DEEPSEEK_BASE_URL": "http://127.0.0.1:%d/v1" % port,
           "PRESENTATION_WRITER_DIR": str(tmp_path / "writer-inflight")}
    out = open(tmp_path / "runner.out.log", "ab")
    err = open(tmp_path / "runner.err.log", "ab")
    proc = subprocess.Popen([sys.executable, "-m", "runner.runner", "--run-dir", str(run_dir)],
                            cwd=str(SCRIPTS), env=env, stdin=subprocess.DEVNULL,
                            stdout=out, stderr=err)
    startable = {"plan", "sales_page", "checkout_page", "vsl_page"}
    try:
        def started_units():
            if proc.poll() is not None:
                err_text = (tmp_path / "runner.err.log").read_text(errors="replace")
                raise AssertionError(
                    "real runner left with exit %s before listing units:\n%s"
                    % (proc.returncode, err_text[-3000:]))
            path = run_dir / "units.json"
            if not path.is_file():
                return None
            try:
                units = json.loads(path.read_text(encoding="utf-8"))["units"]
            except (OSError, ValueError):
                return None
            lanes = {rec["lane"] for rec in units.values()}
            return units if startable <= lanes else None

        end = time.monotonic() + 180
        units = None
        while units is None:
            units = started_units()
            assert time.monotonic() < end, "real runner did not list startable lanes in time"
            time.sleep(0.05)
        for name in ("plan/outline", "plan/offer", "page_copy/sales", "page/sales",
                     "install/sales", "publish/pages"):
            assert name in units, name
        assert proc.poll() is None, "real runner left before it was stopped"
        runner_pid = _pid(run_dir / "runner.pid")
        assert runner_pid and _alive(runner_pid)

        # stopped cleanly: mark the run stopped_by_you on disk first, so the twin
        # never restarts it, then end the runner process itself.
        data = json.loads((run_dir / "RUN.json").read_text(encoding="utf-8"))
        data["state"] = "stopped_by_you"
        staged = run_dir / "RUN.json.u7tmp"
        staged.write_text(json.dumps(data), encoding="utf-8")
        os.replace(staged, run_dir / "RUN.json")
        proc.terminate()
        proc.wait(timeout=30)
        for pid_file in ("runner.pid", "watchdog.pid"):
            end = time.monotonic() + 120
            while time.monotonic() < end:
                pid = _pid(run_dir / pid_file)
                if not pid or not _alive(pid):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("%s still alive after stop" % pid_file)
        err_text = (tmp_path / "runner.err.log").read_text(errors="replace")
        assert "Traceback" not in err_text
        assert "AttributeError" not in err_text
    finally:
        _kill_leftovers(run_dir, proc)
        server.shutdown()
        server.server_close()
        out.close()
        err.close()


# --- (c) every need is made by some unit, with a small finished plan ------------------------------

def test_every_need_is_made_by_some_unit_with_a_finished_plan(tmp_path):
    modules = discover_lanes()
    run_dir = _make_run(tmp_path)
    outline, offer, intake = _finished_plan()
    (run_dir / "plan" / "outline.json").write_text(json.dumps(outline), encoding="utf-8")
    (run_dir / "plan" / "offer.json").write_text(json.dumps(offer), encoding="utf-8")
    (run_dir / "plan" / "intake.json").write_text(json.dumps(intake), encoding="utf-8")

    made = []
    for module in modules:
        made += list(module.units(run_dir, list(ALL_LANES)))
    names = [unit.name for unit in made]
    assert len(names) == len(set(names)), "two units share a name"
    name_set = set(names)
    missing = sorted({need for unit in made for need in unit.needs} - name_set)
    assert missing == [], "needs nobody makes: %s" % missing
    lanes_present = {unit.lane for unit in made}
    assert {"plan", "deck", "speech", "video", "sales_page", "checkout_page",
            "vsl_page", "workbook", "infographic", "emails", "motion"} <= lanes_present
    # bundle.py and deliver.py are on the tree in U21's check and not yet on this base:
    # take them in by themselves when they are there, never fail when they are not.
    if (RUNNER_DIR / "bundle.py").is_file():
        assert {"powerpoint/deck", "pdf/deck"} <= name_set
    if (RUNNER_DIR / "deliver.py").is_file():
        assert "receipt/deck" in name_set
