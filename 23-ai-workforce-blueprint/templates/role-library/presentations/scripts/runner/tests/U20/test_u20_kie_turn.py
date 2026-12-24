"""W0-D1 through the extras lane: one start through lanes/extras.py takes exactly
one turn at the shared KIE counter, not two (extras takes it before `submitting`,
the submit function must not take a second), and an unusable counter refuses
before anything is submitted or POSTed.
"""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = HERE.parents[7]
for _p in (str(REPO / "shared-utils"), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import harness as H  # noqa: E402
import build_infographic as bi  # noqa: E402
import kie_counter  # noqa: E402
import workbook_builder as wb  # noqa: E402
from presentation_job import governor  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner import unit_api  # noqa: E402


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.t = start
        self._l = threading.Lock()

    def now(self):
        with self._l:
            return self.t

    def sleep(self, s):
        with self._l:
            self.t = max(self.t, self.t + s)


@pytest.fixture
def clock(monkeypatch, tmp_path):
    c = FakeClock()
    monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(tmp_path / "counter"))
    monkeypatch.delenv("KIE_API_KEY", raising=False)
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(exist_ok=True)
    governor.set_log_path(str(tmp_path / "governor_log.jsonl"))
    with governor._lock:
        governor._state.clear()
        governor._kie_said.clear()
    monkeypatch.setattr(governor, "_kie_hook", None)
    monkeypatch.setattr(time, "time", c.now)
    monkeypatch.setattr(time, "sleep", c.sleep)
    return c


def counting_counter(monkeypatch):
    calls = []
    real = kie_counter.kie_acquire

    class _Counter:
        KIE_MAX, KIE_WINDOW_S = kie_counter.KIE_MAX, kie_counter.KIE_WINDOW_S
        key_tag = staticmethod(kie_counter.key_tag)
        kie_room = staticmethod(kie_counter.kie_room)

        @staticmethod
        def kie_acquire(*a, **k):
            calls.append((a, k))
            return real(*a, **k)

    monkeypatch.setattr(governor, "_kie_counter", lambda: _Counter)
    return calls


def run_unit(unit, run_dir, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs={}, writer=None,
                  write_line=lambda line: None,
                  run_program=lambda argv: None, alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return unit_api.run_once(unit_api.Given(**fields))


def unit_named(name, run_dir, asked):
    for unit in extras.units(Path(run_dir), list(asked)):
        if unit.name == name:
            return unit
    raise KeyError(name)


def fake_http(posts):
    def http(method, url, key, body=None, **kw):
        if method == "POST":
            posts.append(time.time())
            return {"code": 200, "data": {"taskId": "task-1"}}
        return {"code": 200, "data": {"state": "success",
                "resultJson": json.dumps({"resultUrls": ["https://cdn.example/page.png"]})}}
    return http


def test_extras_workbook_start_takes_one_turn_not_two(tmp_path, clock, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("workbook",))
    calls = counting_counter(monkeypatch)
    posts = []
    monkeypatch.setattr(wb, "_load_api_key", lambda: "fake-kie-key")
    monkeypatch.setattr(wb, "_http_json", fake_http(posts))
    monkeypatch.setattr(wb, "download",
                        lambda url, dest: Path(dest).write_bytes(H.png_bytes()))
    result = run_unit(unit_named("workbook/page-001", run_dir, ("workbook",)), run_dir)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(posts) == 1, "one KIE start"
    assert len(calls) == 1, "one counter turn for that start, not two"


def test_extras_infographic_start_takes_one_turn_not_two(tmp_path, clock, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("infographic",))
    calls = counting_counter(monkeypatch)
    posts = []
    monkeypatch.setattr(bi, "load_api_key", lambda: "fake-kie-key")
    monkeypatch.setattr(bi, "_http_json", fake_http(posts))

    def download(url, dest, api_key):
        Path(dest).write_bytes(H.png_bytes())
        return Path(dest).stat().st_size

    monkeypatch.setattr(bi, "download_image", download)
    result = run_unit(unit_named("infographic/main", run_dir, ("infographic",)), run_dir)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(posts) == 1, "one KIE start"
    assert len(calls) == 1, "one counter turn for that start, not two"


def test_unusable_counter_refuses_before_submitting_or_posting(tmp_path, clock, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("infographic",))

    def boom():
        raise ImportError("shared-utils/kie_counter.py not found")

    monkeypatch.setattr(governor, "_kie_counter", boom)
    posts = []
    monkeypatch.setattr(bi, "load_api_key", lambda: "fake-kie-key")
    monkeypatch.setattr(bi, "_http_json", fake_http(posts))
    lines = []
    result = run_unit(unit_named("infographic/main", run_dir, ("infographic",)), run_dir,
                      write_line=lines.append)
    assert isinstance(result, unit_api.Failed)
    assert result.tag is None
    assert [l for l in lines if l["event"] == "submitting"] == []
    assert posts == []
