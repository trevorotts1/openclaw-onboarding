"""W0-D1: standalone workbook/infographic starts take their turn at the one shared
KIE counter (20 starts per 10 s for the whole account), exactly like deck starts.

Failing on the base: workbook_builder.submit_page and build_infographic.submit_task
POSTed with no counter turn, so 10 workbook + 10 infographic + 10 deck starts at the
same moment put 30 starts in one window. A counter that cannot be used refuses the
start and no POST leaves. Status checks and downloads take no turn.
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
SHARED = REPO / "shared-utils"
for _p in (str(SHARED), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_deck as bd  # noqa: E402
import build_infographic as bi  # noqa: E402
import kie_counter  # noqa: E402
import workbook_builder as wb  # noqa: E402
from presentation_job import governor  # noqa: E402


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.t = start
        self.sleeps = []
        self._l = threading.Lock()

    def now(self):
        with self._l:
            return self.t

    def sleep(self, s):
        with self._l:
            self.sleeps.append(s)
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
    """Real shared counter, counting every kie_acquire the governor makes."""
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


class FakeHttp:
    """Counts every POST (a KIE start) with its fake-clock time; GETs succeed."""

    def __init__(self):
        self.posts = []
        self.seq = 0

    def __call__(self, method, url, api_key, body=None, **kw):
        if method == "POST":
            self.posts.append(time.time())
            self.seq += 1
            return {"code": 200, "data": {"taskId": "task-%d" % self.seq}}
        return {"code": 200, "data": {"state": "success",
                "resultJson": json.dumps({"resultUrls": ["https://cdn.example/x.png"]})}}


def worst_window(times, window=10.0):
    return max((sum(1 for u in times if t <= u < t + window) for t in times), default=0)


def wb_page(index=1):
    content = {
        "headline": "My Goals",
        "subhead": "Name the outcomes you want",
        "bullets": ["One goal I will commit to.", "One habit that helps me move.",
                    "One result I want this month."],
        "question": "What is the one thing I must start today?",
        "affirmation": "My commitment is:",
    }
    brand = {"primary": wb.DEFAULT_PRIMARY, "secondary": wb.DEFAULT_SECONDARY,
             "accent": wb.DEFAULT_ACCENT, "base": wb.DEFAULT_BASE, "ink": wb.DEFAULT_INK}
    prompt = wb.build_page_prompt(page_role="My Goals", motif_position="top-right",
                                  brand=brand, client_name="Test Client", is_i2i=False,
                                  page_index=index, page_count_total=3, content=content)
    return {"id": "page-%02d" % index, "mode": "t2i", "prompt": prompt, "content": content}


def test_workbook_infographic_and_deck_together_never_pass_20_in_10_seconds(clock, monkeypatch):
    calls = counting_counter(monkeypatch)
    fake_wb, fake_bi, fake_bd = FakeHttp(), FakeHttp(), FakeHttp()
    monkeypatch.setattr(wb, "_http_json", fake_wb)
    monkeypatch.setattr(bi, "_http_json", fake_bi)
    monkeypatch.setattr(bd, "_http_json", fake_bd)
    for n in range(1, 11):
        assert wb.submit_page(wb_page(n), "stub-key")
        assert bi.submit_task("prompt", "stub-key", model_t2i="stub-t2i", model_i2i="stub-i2i")
        assert bd.submit_task("prompt-1", "stub-key")
    posts = sorted(fake_wb.posts + fake_bi.posts + fake_bd.posts)
    assert len(posts) == 30, "one POST per start"
    assert worst_window(posts) <= 20, posts
    assert len(calls) == 30, "exactly one counter turn per start"


def test_standalone_starts_wait_for_a_turn_when_the_window_is_full(clock, monkeypatch):
    calls = counting_counter(monkeypatch)
    fake_wb, fake_bi = FakeHttp(), FakeHttp()
    monkeypatch.setattr(wb, "_http_json", fake_wb)
    monkeypatch.setattr(bi, "_http_json", fake_bi)
    for _ in range(20):
        kie_counter.kie_acquire(key="stub-key")
    calls.clear()
    t_full = clock.now()
    wb.submit_page(wb_page(1), "stub-key")
    bi.submit_task("prompt", "stub-key", model_t2i="stub-t2i", model_i2i="stub-i2i")
    assert fake_wb.posts and fake_wb.posts[0] >= t_full + 10.0, fake_wb.posts
    assert len(fake_bi.posts) == 1
    assert len(calls) == 2, "one turn each, taken inside the submit functions"


def test_unusable_counter_refuses_the_start_and_no_post_leaves(clock, monkeypatch):
    def boom():
        raise ImportError("shared-utils/kie_counter.py not found")

    monkeypatch.setattr(governor, "_kie_counter", boom)
    fake_wb, fake_bi = FakeHttp(), FakeHttp()
    monkeypatch.setattr(wb, "_http_json", fake_wb)
    monkeypatch.setattr(bi, "_http_json", fake_bi)
    with pytest.raises(RuntimeError, match="shared KIE counter cannot be used"):
        wb.submit_page(wb_page(1), "stub-key")
    with pytest.raises(RuntimeError, match="shared KIE counter cannot be used"):
        bi.submit_task("prompt", "stub-key", model_t2i="stub-t2i", model_i2i="stub-i2i")
    assert fake_wb.posts == [] and fake_bi.posts == [], "no start may leave uncounted"


def test_status_checks_take_no_turn(clock, monkeypatch, tmp_path):
    calls = counting_counter(monkeypatch)
    fake_wb, fake_bi = FakeHttp(), FakeHttp()
    monkeypatch.setattr(wb, "_http_json", fake_wb)
    monkeypatch.setattr(bi, "_http_json", fake_bi)
    for _ in range(20):
        kie_counter.kie_acquire(key="stub-key")
    calls.clear()
    t = clock.now()
    assert wb.poll_task("task-1", "stub-key") == "https://cdn.example/x.png"
    assert bi.poll_task("task-1", "stub-key") == "https://cdn.example/x.png"
    assert clock.now() == t and calls == []


def test_caller_that_already_holds_a_turn_takes_no_second_one(clock, monkeypatch):
    calls = counting_counter(monkeypatch)
    fake_wb, fake_bi = FakeHttp(), FakeHttp()
    monkeypatch.setattr(wb, "_http_json", fake_wb)
    monkeypatch.setattr(bi, "_http_json", fake_bi)
    wb.submit_page(wb_page(1), "stub-key", turn_taken=True)
    bi.submit_task("prompt", "stub-key", model_t2i="stub-t2i", model_i2i="stub-i2i",
                   turn_taken=True)
    assert len(fake_wb.posts) == 1 and len(fake_bi.posts) == 1
    assert calls == [], "the caller's turn is the one turn for the start"
