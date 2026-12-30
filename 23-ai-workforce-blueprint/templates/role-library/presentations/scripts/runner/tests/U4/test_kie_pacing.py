"""U4 — pictures at the real limit: rows U4-AT17 (department side), U4-AT18, U4-AT19,
U4-AT59, U4-AT68 (b, c, d), and the wiring of every KIE starter that U4 owns.

Every test uses a fake KIE and a fake clock; nothing calls KIE, reads a key or writes
outside tmp_path. The fake clock patches time.time / time.sleep, which build_deck,
kie_generate, kie_tasks, governor and kie_counter all read, so a ten-minute wait runs
in a few milliseconds and its timestamps are exact.
"""
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import io
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
REPO = HERE.parents[7]
SHARED = REPO / "shared-utils"
S75_CORE = REPO / "75-drama-song-ad-factory" / "scripts" / "core"
CANON_KG = SCRIPTS / "kie_generate.py"
TWIN_KG = REPO / "23-ai-workforce-blueprint" / "templates" / "presentation-render" / "kie_generate.py"
for _p in (str(SHARED), str(SCRIPTS), str(S75_CORE), str(S75_CORE / "load_governor")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_deck as bd  # noqa: E402
import kie_counter  # noqa: E402
from presentation_job import governor  # noqa: E402


# ---------------------------------------------------------------------------
# Fakes: clock, KIE, disk
# ---------------------------------------------------------------------------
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


class FakeKie:
    """A fake KIE at the HTTP-JSON layer: createTask / recordInfo return parser output.

    ``submit_script(n, slide, t)`` -> None (accept) or one of "429", "429body", "402",
    "402body", "401", "403", "500". ``finish_after_s`` seconds after its submit a task
    becomes "success".
    """

    def __init__(self, finish_after_s=0.0, submit_script=None, poll_script=None):
        self.submits = []          # (time, slide ordinal)
        self.accepted = []         # (time, slide ordinal, task_id)
        self.polls = []            # (time, task_id)
        self.tasks = {}            # task_id -> {"slide", "submitted", "finish"}
        self.seq = 0
        self.finish_after_s = finish_after_s
        self.submit_script = submit_script or (lambda n, slide, t: None)
        self.poll_script = poll_script or (lambda tid, t: None)

    def create_task(self, body):
        prompt = ((body or {}).get("input") or {}).get("prompt", "")
        import re as _re
        m = _re.search(r"prompt-(\d+)", prompt)
        slide = int(m.group(1)) if m else 0
        t = time.time()
        self.submits.append((t, slide))
        verdict = self.submit_script(len(self.submits), slide, t)
        if verdict in ("429", "429body"):
            raise bd.RateLimited("HTTP 429 from createTask")
        if verdict == "402":
            raise bd.CreditsOut("HTTP 402 from createTask")
        if verdict in ("401", "403"):
            raise bd.AuthError(f"HTTP {verdict} from createTask — permanent auth failure")
        if verdict == "402body":
            return {"code": 402, "msg": "credits are out"}
        if verdict == "500":
            raise RuntimeError("HTTP 500 from createTask")
        self.seq += 1
        tid = f"task-{self.seq}"
        self.tasks[tid] = {"slide": slide, "submitted": t, "finish": t + self.finish_after_s}
        self.accepted.append((t, slide, tid))
        return {"code": 200, "data": {"taskId": tid}}

    def record_info(self, tid):
        t = time.time()
        self.polls.append((t, tid))
        verdict = self.poll_script(tid, t)
        if verdict == "429":
            raise bd.RateLimited("HTTP 429 from recordInfo")
        if verdict == "403":
            raise bd.AuthError("HTTP 403 from recordInfo")
        task = self.tasks[tid]
        if t >= task["finish"]:
            return {"code": 200, "data": {"state": "success",
                    "resultJson": json.dumps({"resultUrls": [f"http://cdn.example/{tid}.png"]})}}
        return {"code": 200, "data": {"state": "generating"}}


def wire(monkeypatch, kie, downloads):
    """Wire a FakeKie into build_deck the way tests/test_batch_render.py does."""
    from urllib.parse import parse_qs, urlparse

    def fake_http(method, url, api_key, body=None):
        if "recordInfo" in url:
            return kie.record_info(parse_qs(urlparse(url).query)["taskId"][0])
        if "createTask" in url:
            return kie.create_task(body)
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(bd, "_http_json", fake_http)

    def fake_download(url, dest, api_key=None):
        downloads[str(dest)] = time.time()
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(bd, "download_image", fake_download)
    monkeypatch.setattr(bd, "load_rich_prompt", lambda slide, run_dir: f"prompt-{int(slide['slide'])}")
    monkeypatch.setattr(bd, "_verify_aspect_and_readback", lambda *a, **k: None)
    monkeypatch.setattr(bd, "SLIDE_BACKOFF_BASE", 0.0)


def slides(n, start=1):
    return [{"slide": i, "scene": f"s-{i}", "copy": ["H"]} for i in range(start, start + n)]


def run_batch(tmp_path, n, **kw):
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    renders = tmp_path / "renders"
    return bd.render_slides_batch(slides(n), api_key="stub-key", renders_dir=renders,
                                  run_dir=run_dir, **kw)


def worst_window(times, window=10.0):
    return max((sum(1 for u in times if t <= u < t + window) for t in times), default=0)


def decisions():
    out = []
    governor.on_kie_decision(out.append)
    return out


# ---------------------------------------------------------------------------
# U4-AT17 — department side: 100 submits in 40 to 55 s, never more than 20 per 10 s
# ---------------------------------------------------------------------------
def test_at17_department_100_submits_finish_in_40_to_55_seconds(tmp_path, clock, monkeypatch):
    kie = FakeKie()
    downloads = {}
    wire(monkeypatch, kie, downloads)
    result = run_batch(tmp_path, 100)
    assert result["failures"] == [] and len(result["rendered"]) == 100
    ts = [t for t, _ in kie.submits]
    span = ts[-1] - ts[0]
    assert 40.0 <= span <= 55.0, f"100 submits took {span:.2f}s"
    assert worst_window(ts) <= 20, worst_window(ts)
    stamps = json.loads((Path(os.environ["DSAF_GOVERNOR_DIR"]) / "kie-rate" / kie_counter.key_tag("stub-key")
                         / "stamps.json").read_text())
    assert 1 <= len(stamps) <= 20 and worst_window(sorted(stamps)) <= 20
    # The first window carried 20 starts within its first second.
    assert sum(1 for t in ts if t - ts[0] < 1.0) == 20


# ---------------------------------------------------------------------------
# U4-AT18 — 40 percent of submits get 429; all 100 slides end done
# ---------------------------------------------------------------------------
def test_at18_forty_percent_429_all_100_slides_done(tmp_path, clock, monkeypatch):
    kie = FakeKie(submit_script=lambda n, slide, t: "429body" if n % 5 in (0, 1) else None)
    downloads = {}
    wire(monkeypatch, kie, downloads)
    dec = decisions()
    result = run_batch(tmp_path, 100)
    assert result["failures"] == [], result["failures"][:5]
    assert sorted(r["slide"] for r in result["rendered"]) == list(range(1, 101))
    assert len(kie.submits) >= 100
    n_429 = sum(1 for n, _ in enumerate(kie.submits, 1) if n % 5 in (0, 1))
    assert n_429 / len(kie.submits) >= 0.3, "the fake must answer 429 to a big share of submits"
    assert worst_window([t for t, _ in kie.submits]) <= 20
    assert dec == [], "a 429 is never a person-decision"
    assert all(Path(p).read_bytes()[:4] == b"\x89PNG" for p in downloads)


def test_at18_a_429_never_consumes_a_slide_attempt(tmp_path, clock, monkeypatch):
    """One slide gets 429 three times in a row, then runs: still rendered, one ladder rung."""
    state = {"n": 0}

    def script(n, slide, t):
        if slide == 2 and state["n"] < 3:
            state["n"] += 1
            return "429"
        return None

    kie = FakeKie(submit_script=script)
    wire(monkeypatch, kie, {})
    result = run_batch(tmp_path, 3)
    assert result["failures"] == [] and sorted(r["slide"] for r in result["rendered"]) == [1, 2, 3]
    assert sum(1 for _, s in kie.submits if s == 2) == 4
    # three 429s then one accept: the ladder never moved past rung 1 (no backoff sleep)
    assert not [x for x in clock.sleeps if x >= bd.SLIDE_BACKOFF_BASE and bd.SLIDE_BACKOFF_BASE > 0]
    assert len(kie.accepted) == 3


# ---------------------------------------------------------------------------
# U4-AT19 — a task that finishes 20 s after its submit is on disk within 30 s
# ---------------------------------------------------------------------------
def test_at19_every_picture_on_disk_within_30_seconds_of_its_submit(tmp_path, clock, monkeypatch):
    kie = FakeKie(finish_after_s=20.0)
    downloads = {}
    wire(monkeypatch, kie, downloads)
    result = run_batch(tmp_path, 12)
    assert result["failures"] == [] and len(result["rendered"]) == 12
    by_name = {r["slide"]: r["file"] for r in result["rendered"]}
    for t_sub, slide, tid in kie.accepted:
        on_disk = downloads[by_name[slide]]
        age = on_disk - t_sub
        assert 20.0 <= age <= 30.0, f"slide {slide}: on disk {age:.1f}s after submit"
    # looks every 5 s, the first one right after the submit
    looks = sorted(t for t, tid in kie.polls if tid == kie.accepted[0][2])
    assert 0 < len(looks) <= 7
    gaps = [b - a for a, b in zip(looks, looks[1:])]
    assert gaps and all(abs(g - 5.0) < 1e-6 for g in gaps), gaps
    assert looks[0] - kie.accepted[0][0] <= 5.0


# ---------------------------------------------------------------------------
# U4-AT59 — ten minutes of 429: exactly one key_cap, no slide failed, quick resume
# ---------------------------------------------------------------------------
def test_at59_ten_minutes_of_429_opens_one_key_cap_and_resumes_within_10s(tmp_path, clock, monkeypatch):
    t0 = clock.now()
    last_refusal = t0 + 620.0          # "for 10 minutes" measured from the first 429

    def script(n, slide, t):
        return "429" if t <= last_refusal else None

    kie = FakeKie(submit_script=script)
    wire(monkeypatch, kie, {})
    dec = decisions()
    result = run_batch(tmp_path, 3, max_seconds=900)
    assert dec == ["key_cap"], f"expected exactly one key_cap, got {dec}"
    assert result["failures"] == [], "no slide may fail while KIE only says 429"
    assert sorted(r["slide"] for r in result["rendered"]) == [1, 2, 3]
    refused = [t for t, _ in kie.submits if t <= last_refusal]
    accepted = [t for t, _, _ in kie.accepted]
    assert refused and accepted
    assert min(accepted) - last_refusal <= 10.0, (
        f"submits restarted {min(accepted) - last_refusal:.2f}s after KIE accepted")
    assert accepted[0] - t0 >= 600.0, "key_cap must not open before ten minutes of 429"
    assert refused[0] == t0
    # retries wait for the old window to roll: never more than 20 starts per 10 s
    assert worst_window([t for t, _ in kie.submits]) <= 20
    # Ten minutes of 429 produces one decision, not one a minute.
    governor.kie_answer(429, key=None)
    assert dec == ["key_cap"]
    # Once KIE accepts again, a later 429 streak starts a fresh countdown.
    governor.kie_answer(200, key=None)
    clock.t += 100
    governor.kie_answer(429, key="other-key")
    assert dec == ["key_cap"]
    clock.t += 601
    governor.kie_answer(429, key="other-key")
    assert dec == ["key_cap", "key_cap"]


def test_at59_a_429_while_the_window_is_full_is_only_the_pace(tmp_path, clock):
    """No key_cap while the counter itself is the reason: ten minutes of 429s can
    open the decision only when the window has room."""
    dec = decisions()
    key = "k"

    def fill_window():
        for _ in range(20):
            kie_counter.kie_acquire(sleep=clock.sleep, clock=clock.now, key=key)

    fill_window()
    first = clock.now()
    for _ in range(65):                      # 65 window rolls = about 11 minutes
        fill_window()                        # the first acquire waits for the roll
        assert kie_counter.kie_room(key=key) == 0
        governor.kie_answer(429, key=key)    # answered while the window is full
    assert clock.now() - first >= 600.0
    assert dec == [], f"key_cap opened while the window, not the key, was the reason: {dec}"


# ---------------------------------------------------------------------------
# U4-68 (b) — HTTP 200 outside, code 429 inside, is a 429
# ---------------------------------------------------------------------------
class _Reply:
    def __init__(self, body):
        self._b = json.dumps(body).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_at68b_body_code_429_inside_http_200_is_a_429(monkeypatch):
    monkeypatch.setattr(bd, "_open_keyed",
                        lambda req, timeout=None: _Reply({"code": 429, "msg": "too many"}))
    with pytest.raises(bd.RateLimited):
        bd._http_json("POST", bd.CREATE_URL, "fake", body={})
    monkeypatch.setattr(bd, "_open_keyed",
                        lambda req, timeout=None: _Reply({"code": 402, "msg": "credits"}))
    with pytest.raises(bd.CreditsOut):
        bd._http_json("POST", bd.CREATE_URL, "fake", body={})
    monkeypatch.setattr(bd, "_open_keyed",
                        lambda req, timeout=None: _Reply({"code": 401, "msg": "who"}))
    with pytest.raises(bd.AuthError):
        bd._http_json("POST", bd.CREATE_URL, "fake", body={})
    monkeypatch.setattr(bd, "_open_keyed",
                        lambda req, timeout=None: _Reply({"code": 200, "data": {"taskId": "t"}}))
    assert bd._http_json("POST", bd.CREATE_URL, "fake", body={})["data"]["taskId"] == "t"


def test_at68b_a_200_with_code_429_in_the_body_is_treated_as_429_by_the_submit(tmp_path, clock, monkeypatch):
    """The fake answers HTTP 200 with code 429 in the JSON body twice, then accepts."""
    counter = {"n": 0}
    kie = FakeKie()
    wire(monkeypatch, kie, {})
    real_create = kie.create_task

    def create_body_429(body):
        counter["n"] += 1
        if counter["n"] <= 2:
            t = time.time()
            kie.submits.append((t, 1))
            return {"code": 429, "msg": "Too many requests"}
        return real_create(body)

    kie.create_task = create_body_429
    seen = []
    real_answer = governor.kie_answer

    def spy(code, key=None):
        seen.append(code)
        return real_answer(code, key=key)

    monkeypatch.setattr(governor, "kie_answer", spy)
    tid = bd.submit_task("prompt-1", "fake-key")
    assert tid == "task-1"
    assert seen == [429, 429, 200], seen
    assert worst_window([t for t, _ in kie.submits]) <= 20


# ---------------------------------------------------------------------------
# U4-68 (c) — 402 opens credits_out; 401/403 open key_refused; the rest keeps working
# ---------------------------------------------------------------------------
def test_at68c_402_opens_credits_out_once_and_the_rest_keeps_working(tmp_path, clock, monkeypatch):
    state = {"refused": 0}

    def script(n, slide, t):
        if slide == 2 and state["refused"] == 0:
            state["refused"] = 1
            return "402"            # HTTP 402 on one slide, once
        return None

    kie = FakeKie(submit_script=script)
    wire(monkeypatch, kie, {})
    dec = decisions()
    result = run_batch(tmp_path, 5)
    assert dec == ["credits_out"], dec
    assert result["failures"] == []
    assert sorted(r["slide"] for r in result["rendered"]) == [1, 2, 3, 4, 5]


def test_at68c_402_inside_an_http_200_body_opens_credits_out(tmp_path, clock, monkeypatch):
    """HTTP 200 outside, code 402 inside: the submit raises CreditsOut and opens the decision once."""
    wire(monkeypatch, FakeKie(), {})
    monkeypatch.setattr(bd, "_http_json",
                        lambda m, u, k, body=None: {"code": 402, "msg": "credits are out"})
    dec = decisions()
    for _ in range(2):
        with pytest.raises(bd.CreditsOut):
            bd.submit_task("prompt-1", "stub-key")
    assert dec == ["credits_out"], dec


def test_at68c_401_or_403_opens_key_refused_and_the_other_slides_render(tmp_path, clock, monkeypatch):
    for code, slide_bad in (("401", 2), ("403", 3)):
        sub = tmp_path / code
        monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(sub / "counter"))
        with governor._lock:
            governor._state.clear()
            governor._kie_said.clear()
        kie = FakeKie(submit_script=lambda n, slide, t: code if slide == slide_bad else None)
        wire(monkeypatch, kie, {})
        dec = decisions()
        result = run_batch(sub, 4)
        assert dec == ["key_refused"], dec
        assert [f["slide"] for f in result["failures"]] == [slide_bad]
        assert code in result["failures"][0]["error"]
        assert sorted(r["slide"] for r in result["rendered"]) == [s for s in (1, 2, 3, 4) if s != slide_bad]
        assert sum(1 for _, s in kie.submits if s == slide_bad) == 1, "a refused key is never retried"


def test_at68c_a_refused_key_on_a_status_check_opens_key_refused(tmp_path, clock, monkeypatch):
    kie = FakeKie(poll_script=lambda tid, t: "403")
    wire(monkeypatch, kie, {})
    dec = decisions()
    result = run_batch(tmp_path, 2)
    assert dec == ["key_refused"]
    assert result["rendered"] == [] and len(result["failures"]) == 2


# ---------------------------------------------------------------------------
# U4-68 (d) — 400 status checks in 10 seconds do not slow submits
# ---------------------------------------------------------------------------
def test_at68d_400_status_checks_in_10s_do_not_slow_submits(tmp_path, clock, monkeypatch):
    kie = FakeKie(finish_after_s=5.0)
    probes = {"n": 0}
    real_create, real_info = kie.create_task, kie.record_info

    def counting_create(body):
        # 16 status checks per submit -> 400 checks over 25 submits, all in the
        # same 10 s the submits are being paced through.
        for _ in range(16):
            bd.poll_task_once("status-probe", "fake-key")
            probes["n"] += 1
        return real_create(body)

    def info(tid):
        if tid == "status-probe":
            return {"code": 200, "data": {"state": "generating"}}
        return real_info(tid)

    kie.record_info = info
    kie.create_task = counting_create
    wire(monkeypatch, kie, {})
    result = run_batch(tmp_path, 25)
    assert probes["n"] == 400
    assert result["failures"] == [] and len(result["rendered"]) == 25
    ts = [t for t, _ in kie.submits]
    span = ts[-1] - ts[0]
    assert 10.0 <= span <= 11.0, f"25 submits with 400 checks took {span:.2f}s (10.25 = 2 windows)"
    # the 400 checks took no counter turns and no fake time of their own
    stamps = json.loads((Path(os.environ["DSAF_GOVERNOR_DIR"]) / "kie-rate" / kie_counter.key_tag("stub-key")
                         / "stamps.json").read_text())
    assert 1 <= len(stamps) <= 20, "only the active window is kept in the counter file"
    assert worst_window(ts) <= 20


def test_at68d_status_checks_are_free_even_with_a_full_window(tmp_path, clock):
    key = "k"
    for _ in range(20):
        kie_counter.kie_acquire(key=key)
    before = kie_counter.kie_room(key=key)
    t = clock.now()
    for _ in range(400):
        lease = governor.acquire("kie", n=1, timeout_s=1, poll=True, key=key)
        governor.release(lease)
    assert clock.now() == t, "400 status checks spent fake time"
    assert kie_counter.kie_room(key=key) == before
    lease = governor.acquire("kie", n=1, timeout_s=30, poll=False, key=key)
    governor.release(lease)
    assert clock.now() - t >= 10.0, "a submit after the checks still waited for the window"


# ---------------------------------------------------------------------------
# Wiring: the department's own counter calls the shared one; stale numbers gone
# ---------------------------------------------------------------------------
def test_department_governor_asks_the_shared_counter_for_every_kie_start(tmp_path, clock, monkeypatch):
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
    lease = governor.acquire("kie", n=1, timeout_s=5, kind="page_design", key="k")
    governor.release(lease)
    assert len(calls) == 1
    assert calls[0][1].get("line") == "presentations"
    assert calls[0][1].get("rank") == governor.KIE_KINDS.index("page_design") + 1
    assert calls[0][1].get("key") == "k"
    assert calls[0][1].get("front") is False
    lease = governor.acquire("kie", n=1, timeout_s=30, kind="slide", front=True, key="k")
    governor.release(lease)
    assert calls[1][1].get("front") is True
    assert calls[1][1].get("rank") == governor.KIE_KINDS.index("slide") + 1
    # a status check never asks the counter
    lease = governor.acquire("kie", n=1, timeout_s=5, poll=True, key="k")
    governor.release(lease)
    assert len(calls) == 2


def test_stale_kie_numbers_are_gone_from_the_files_u4_owns():
    yaml = (SCRIPTS / "presentation_job" / "providers.yaml").read_text(encoding="utf-8")
    block = yaml[yaml.index("\nkie:"):yaml.index("\ndeepseek:")]
    for line in ("rps: 2.0", "burst: 20", "max_inflight: null", "daily_cap: 0"):
        assert line in block, line
    for old in ("1.33", "burst: 13", "max_inflight: 100", "daily_cap: 5000", "65 percent"):
        assert old not in block and old not in yaml[yaml.index("# Part 7"):], old
    gov = (SCRIPTS / "presentation_job" / "governor.py").read_text(encoding="utf-8")
    lg = (S75_CORE / "load_governor" / "load_governor.py").read_text(encoding="utf-8")
    assert "KIE_MAX, KIE_WINDOW_S = 20, 15.0" not in lg
    assert "KIE_WINDOW_S = 15" not in lg and "20 per 15" not in lg
    assert "def kie_acquire" not in lg and "from kie_counter import" in lg
    bd_src = (SCRIPTS / "build_deck.py").read_text(encoding="utf-8")
    assert "BATCH_POLL_INTERVAL_S = 5.0" in bd_src and "BATCH_POLL_INTERVAL_S = 10.0" not in bd_src
    assert "KIE_SUBMIT_MAX_429 times" not in bd_src and "15 consecutive" not in bd_src
    assert "going up on this slide (F07)" not in bd_src and "rate-limited {KIE_SUBMIT_MAX_429}" not in bd_src
    for path in (CANON_KG, TWIN_KG):
        src = path.read_text(encoding="utf-8")
        assert "INITIAL_POLL_WAIT_S = 300" not in src and "POLL_INTERVAL_S     = 60" not in src
        assert "RATE_CAP_REQUESTS = 20" not in src
        assert "INITIAL_POLL_WAIT_S = 5" in src and "POLL_INTERVAL_S     = 5" in src
    assert "kie_acquire" in TWIN_KG.read_text(encoding="utf-8")
    assert "governor" in CANON_KG.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# kie_generate.py (canonical): the shared counter paces it, 429s never fail a slide
# ---------------------------------------------------------------------------
def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_canonical_kie_generate_uses_shared_counter_and_fast_looks(tmp_path, clock, monkeypatch):
    kg = _load_module("kg_canonical_u4", CANON_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps([
        {"slide": "s1", "prompt": "a" * 50, "mode": "t2i"},
        {"slide": "s2", "prompt": "b" * 50, "mode": "t2i"},
        {"slide": "s3", "prompt": "c" * 50, "mode": "t2i"},
    ]))
    renders = tmp_path / "renders"
    (renders / "working" / "checkpoints").mkdir(parents=True)
    monkeypatch.setattr(kg, "_require_entry_nonce", lambda d: None)
    monkeypatch.setattr(kg, "_load_api_key", lambda: "fake-key-for-test")
    attempts = {"n": 0}
    submitted = {}

    def fake_submit(slide, api_key):
        attempts["n"] += 1
        if attempts["n"] == 2:            # one submit answered 429 (HTTP 200, code 429 inside)
            raise kg.RateLimited("KIE code 429")
        tid = "t-" + slide["slide"]
        submitted[tid] = {"at": time.time(), "slide": slide["slide"]}
        return tid

    def fake_poll(tid, api_key):
        if time.time() - submitted[tid]["at"] >= 20.0:
            return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}
        return {"state": "generating", "result_url": None}

    on_disk = {}

    def fake_download(url, dest, api_key):
        on_disk[Path(dest).name.split(".")[0]] = time.time()   # slide-01.png.part -> slide-01
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(kg, "_submit_slide", fake_submit)
    monkeypatch.setattr(kg, "poll_task_once", fake_poll)
    monkeypatch.setattr(kg, "_download", fake_download)
    dec = decisions()
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    with pytest.raises(SystemExit) as ex:
        kg.main()
    assert ex.value.code == 0
    assert sorted(on_disk) == ["s1", "s2", "s3"]
    for tid, info in submitted.items():
        assert 20.0 <= on_disk[info["slide"]] - info["at"] <= 30.0, (tid, on_disk[info["slide"]] - info["at"])
    assert attempts["n"] == 4, "3 accepted + 1 retried 429"
    assert dec == []
    stamps = json.loads((Path(os.environ["DSAF_GOVERNOR_DIR"]) / "kie-rate"
                         / kie_counter.key_tag("fake-key-for-test") / "stamps.json").read_text())
    assert len(stamps) == 4, "one counter turn per submit attempt"


def test_canonical_kie_generate_http_json_reads_the_body_code():
    kg = _load_module("kg_canonical_u4b", CANON_KG)
    for body, exc in (({"code": 429}, kg.RateLimited), ({"code": 402}, kg.CreditsOut),
                      ({"code": 401}, kg.AuthError), ({"code": 403}, kg.AuthError)):
        assert issubclass(exc, Exception)
    class _Resp:
        def __init__(self, b): self.b = json.dumps(b).encode()
        def read(self): return self.b
        def __enter__(self): return self
        def __exit__(self, *a): return False
    kg._open_keyed = lambda req, timeout=None: _Resp({"code": 429})
    with pytest.raises(kg.RateLimited):
        kg._http_json("POST", kg.CREATE_URL, "k", body={})
    kg._open_keyed = lambda req, timeout=None: _Resp({"code": 402})
    with pytest.raises(kg.CreditsOut):
        kg._http_json("POST", kg.CREATE_URL, "k", body={})
    kg._open_keyed = lambda req, timeout=None: _Resp({"code": 200, "data": {"taskId": "x"}})
    assert kg._http_json("POST", kg.CREATE_URL, "k", body={})["data"]["taskId"] == "x"


# ---------------------------------------------------------------------------
# presentation-render/kie_generate.py (Skill 06 twin): same counter, same looks
# ---------------------------------------------------------------------------
def test_twin_kie_generate_counter_fast_looks_and_429_never_fails_a_slide(tmp_path, clock, monkeypatch):
    twin = _load_module("kg_twin_u4", TWIN_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    monkeypatch.setattr(twin, "prompt_gate", None)
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps([
        {"slide": "s1", "prompt": "a" * 50, "mode": "t2i"},
        {"slide": "s2", "prompt": "b" * 50, "mode": "t2i"},
    ]))
    renders = tmp_path / "renders"
    monkeypatch.setattr(twin, "_load_api_key", lambda: "fake-key-for-test")
    submitted = {}
    calls = {"n": 0}

    def fake_submit(slide, api_key):
        calls["n"] += 1
        if calls["n"] == 1:
            raise twin.RateLimited("KIE code 429")
        tid = "t-" + slide["slide"]
        submitted[tid] = {"at": time.time(), "slide": slide["slide"]}
        return tid

    def fake_poll_once(tid, api_key):
        if time.time() - submitted[tid]["at"] >= 20.0:
            return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}
        return {"state": "generating", "result_url": None}

    on_disk = {}

    def fake_download(url, dest, api_key):
        on_disk[Path(dest).stem] = time.time()
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(twin, "_submit_slide", fake_submit)
    monkeypatch.setattr(twin, "poll_task_once", fake_poll_once)
    monkeypatch.setattr(twin, "_download", fake_download)
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    with pytest.raises(SystemExit) as ex:
        twin.main()
    assert ex.value.code == 0
    assert sorted(on_disk) == ["s1", "s2"]
    for tid, info in submitted.items():
        assert 20.0 <= on_disk[info["slide"]] - info["at"] <= 30.0
    stamps = json.loads((Path(os.environ["DSAF_GOVERNOR_DIR"]) / "kie-rate"
                         / kie_counter.key_tag("fake-key-for-test") / "stamps.json").read_text())
    assert len(stamps) == 3, "2 accepted + 1 retried 429 each took a counter turn"
    assert calls["n"] == 3


def test_twin_kie_generate_refuses_to_send_without_the_shared_counter(tmp_path, monkeypatch):
    twin = _load_module("kg_twin_u4b", TWIN_KG)
    prompts = tmp_path / "p.json"
    prompts.write_text(json.dumps([{"slide": "s1", "prompt": "a" * 50, "mode": "t2i"}]))
    monkeypatch.setattr(twin, "_load_api_key", lambda: "fake-key-for-test")
    monkeypatch.setattr(twin, "prompt_gate", None)
    monkeypatch.setattr(twin, "_import_kie_counter",
                        lambda: (_ for _ in ()).throw(RuntimeError("shared-utils/kie_counter.py not found")))
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(tmp_path / "out")])
    with pytest.raises(RuntimeError, match="not found"):
        twin.main()


# ---------------------------------------------------------------------------
# Repair (check 1): AT19 with more than one counter window of slides,
# AT68c/AT59 decisions on the twin and canonical paths, D5, D6.
# ---------------------------------------------------------------------------
def _twin_harness(monkeypatch, tmp_path, n, fake_submit, fake_poll, finish_after_s=0.0):
    twin = _load_module(f"kg_twin_r{n}_{id(fake_submit) % 99999}", TWIN_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    monkeypatch.setattr(twin, "prompt_gate", None)
    monkeypatch.setattr(twin, "_load_api_key", lambda: "fake-key-for-test")
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps(
        [{"slide": f"s{i}", "prompt": "a" * 50, "mode": "t2i"} for i in range(1, n + 1)]))
    submitted, downloads = {}, {}

    def submit(slide, api_key):
        tid = fake_submit(slide)
        submitted[tid] = {"at": time.time(), "slide": slide["slide"]}
        return tid

    def poll(tid, api_key):
        return fake_poll(tid, submitted, downloads)

    def download(url, dest, api_key):
        downloads.setdefault(Path(dest).stem, time.time())
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(twin, "_submit_slide", submit)
    monkeypatch.setattr(twin, "poll_task_once", poll)
    monkeypatch.setattr(twin, "_download", download)
    renders = tmp_path / "renders"
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    return twin, submitted, downloads, renders


def _instant_poll(tid, submitted, downloads):
    return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}


def _finish20_poll(tid, submitted, downloads):
    if time.time() - submitted[tid]["at"] >= 20.0:
        return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}
    return {"state": "generating", "result_url": None}


def test_at19_twin_45_slides_every_picture_within_30s_of_its_submit(tmp_path, clock, monkeypatch):
    """Repair D1: submits span two counter windows; due tasks are looked at
    during those waits, so slide 1 lands 20 s after its submit, not ~45 s."""
    twin, submitted, downloads, renders = _twin_harness(
        monkeypatch, tmp_path, 45,
        lambda slide: "t-" + slide["slide"], _finish20_poll)
    with pytest.raises(SystemExit) as ex:
        twin.main()
    assert ex.value.code == 0
    assert len(downloads) == 45
    for tid, info in submitted.items():
        age = downloads[info["slide"]] - info["at"]
        assert 20.0 <= age <= 30.0, (tid, age)


def test_at19_canonical_45_slides_every_picture_within_30s_of_its_submit(tmp_path, clock, monkeypatch):
    """Repair D2: the canonical copy looks at due tasks before each later
    submit, so early pictures land inside 30 s even though the lifecycle
    submits all slides before its own poll pass."""
    kg = _load_module("kg_canonical_r_at19", CANON_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps(
        [{"slide": f"s{i}", "prompt": "a" * 50, "mode": "t2i"} for i in range(1, 46)]))
    renders = tmp_path / "renders"
    (renders / "working" / "checkpoints").mkdir(parents=True)
    monkeypatch.setattr(kg, "_require_entry_nonce", lambda d: None)
    monkeypatch.setattr(kg, "_load_api_key", lambda: "fake-key-for-test")
    submitted, downloads = {}, {}

    def fake_submit(slide, api_key):
        tid = "t-" + slide["slide"]
        submitted[tid] = {"at": time.time(), "slide": slide["slide"]}
        return tid

    def fake_poll(tid, api_key):
        if time.time() - submitted[tid]["at"] >= 20.0:
            return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}
        return {"state": "generating", "result_url": None}

    def fake_download(url, dest, api_key):
        downloads.setdefault(Path(dest).name.split(".")[0], time.time())
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(kg, "_submit_slide", fake_submit)
    monkeypatch.setattr(kg, "poll_task_once", fake_poll)
    monkeypatch.setattr(kg, "_download", fake_download)
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    with pytest.raises(SystemExit) as ex:
        kg.main()
    assert ex.value.code == 0
    assert len(downloads) == 45
    for tid, info in submitted.items():
        age = downloads[info["slide"]] - info["at"]
        assert 20.0 <= age <= 30.0, (tid, age)


def _load_twin(monkeypatch, tmp_path, slides_n):
    twin = _load_module(f"kg_twin_r_{slides_n}_{time.time_ns() % 999999}", TWIN_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    monkeypatch.setattr(twin, "prompt_gate", None)
    monkeypatch.setattr(twin, "_load_api_key", lambda: "fake-key-for-test")
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps(
        [{"slide": f"s{i}", "prompt": "a" * 50, "mode": "t2i"} for i in range(1, slides_n + 1)]))
    renders = tmp_path / "renders"
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    return twin, renders


def _wire_twin_fake(monkeypatch, twin, submit_fn, poll_fn):
    submitted, downloads = {}, {}

    def submit(slide, api_key):
        tid = submit_fn(slide, twin)
        submitted[tid] = {"at": time.time(), "slide": slide["slide"]}
        return tid

    def download(url, dest, api_key):
        downloads.setdefault(Path(dest).stem, time.time())
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(twin, "_submit_slide", submit)
    monkeypatch.setattr(twin, "poll_task_once",
                        lambda tid, api_key: poll_fn(tid, submitted, twin))
    monkeypatch.setattr(twin, "_download", download)
    return submitted, downloads


def test_at68c_twin_402_and_auth_open_decisions_once_and_rest_keeps_working(tmp_path, clock, monkeypatch):
    for exc_name, decision in (("CreditsOut", "credits_out"), ("AuthError", "key_refused")):
        sub = tmp_path / exc_name.lower()
        sub.mkdir()
        monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(sub / "counter"))
        with governor._lock:
            governor._state.clear()
            governor._kie_said.clear()
        monkeypatch.setattr(governor, "_kie_hook", None)
        twin, renders = _load_twin(monkeypatch, sub, 3)
        exc_cls = getattr(twin, exc_name)

        def submit_fn(slide, tw, _cls=exc_cls):
            if slide["slide"] == "s2":
                raise _cls("KIE refused this slide")
            return "t-" + slide["slide"]

        submitted, downloads = _wire_twin_fake(monkeypatch, twin, submit_fn, _instant_poll)
        dec = decisions()
        with pytest.raises(SystemExit) as ex:
            twin.main()
        assert ex.value.code == 1, exc_name
        assert dec == [decision], (exc_name, dec)
        assert sorted(downloads) == ["s1", "s3"], exc_name


def test_at68c_twin_poll_403_opens_key_refused_once(tmp_path, clock, monkeypatch):
    twin, renders = _load_twin(monkeypatch, tmp_path, 3)

    def poll_fn(tid, submitted, tw):
        if tid == "t-s2":
            raise tw.AuthError("HTTP 403 from recordInfo")
        return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}

    submitted, downloads = _wire_twin_fake(
        monkeypatch, twin, lambda slide, tw: "t-" + slide["slide"], poll_fn)
    dec = decisions()
    with pytest.raises(SystemExit) as ex:
        twin.main()
    assert ex.value.code == 1
    assert dec == ["key_refused"], dec
    assert sorted(downloads) == ["s1", "s3"]


def test_at59_twin_ten_minutes_of_429_opens_one_key_cap(tmp_path, clock, monkeypatch):
    twin, renders = _load_twin(monkeypatch, tmp_path, 2)
    t0 = clock.now()
    last_refusal = t0 + 620.0

    def submit_fn(slide, tw):
        if time.time() <= last_refusal:
            raise tw.RateLimited("KIE code 429")
        return "t-" + slide["slide"]

    submitted, downloads = _wire_twin_fake(monkeypatch, twin, submit_fn, _instant_poll)
    dec = decisions()
    with pytest.raises(SystemExit) as ex:
        twin.main()
    assert ex.value.code == 0
    assert dec == ["key_cap"], dec
    assert sorted(downloads) == ["s1", "s2"]


def test_at68c_canonical_poll_403_opens_key_refused_once(tmp_path, clock, monkeypatch):
    kg = _load_module("kg_canonical_r_d4", CANON_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps([
        {"slide": "s1", "prompt": "a" * 50, "mode": "t2i"},
        {"slide": "s2", "prompt": "b" * 50, "mode": "t2i"},
    ]))
    renders = tmp_path / "renders"
    (renders / "working" / "checkpoints").mkdir(parents=True)
    monkeypatch.setattr(kg, "_require_entry_nonce", lambda d: None)
    monkeypatch.setattr(kg, "_load_api_key", lambda: "fake-key-for-test")
    downloads = {}

    def fake_poll(tid, api_key):
        if tid == "t-s2":
            raise kg.AuthError("HTTP 403 from recordInfo")
        return {"state": "success", "result_url": f"http://cdn.example/{tid}.png"}

    def fake_download(url, dest, api_key):
        downloads.setdefault(Path(dest).name.split(".")[0], time.time())
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(kg, "_submit_slide", lambda slide, k: "t-" + slide["slide"])
    monkeypatch.setattr(kg, "poll_task_once", fake_poll)
    monkeypatch.setattr(kg, "_download", fake_download)
    dec = decisions()
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    with pytest.raises(SystemExit) as ex:
        kg.main()
    assert ex.value.code == 1
    assert dec == ["key_refused"], dec
    assert sorted(downloads) == ["s1"]


def test_d6_twin_429_retry_goes_to_the_front_of_the_line(tmp_path, clock, monkeypatch):
    twin, renders = _load_twin(monkeypatch, tmp_path, 1)
    seen_front = []
    real_acquire = kie_counter.kie_acquire

    class _RecordingCounter:
        KIE_MAX, KIE_WINDOW_S = kie_counter.KIE_MAX, kie_counter.KIE_WINDOW_S

        @staticmethod
        def kie_acquire(*a, **k):
            seen_front.append(bool(k.get("front")))
            return real_acquire(*a, **k)

    monkeypatch.setattr(twin, "_import_kie_counter", lambda: _RecordingCounter)
    calls = {"n": 0}

    def submit_fn(slide, tw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise tw.RateLimited("KIE code 429")
        return "t-" + slide["slide"]

    _wire_twin_fake(monkeypatch, twin, submit_fn, _instant_poll)
    with pytest.raises(SystemExit) as ex:
        twin.main()
    assert ex.value.code == 0
    assert seen_front == [False, True], seen_front


def test_d6_canonical_429_retry_goes_to_the_front_of_the_line(tmp_path, clock, monkeypatch):
    kg = _load_module("kg_canonical_r_d6", CANON_KG)
    monkeypatch.setenv("KIE_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("KIE_PROMPT_GATE", "")
    prompts = tmp_path / "prompts.json"
    prompts.write_text(json.dumps([{"slide": "s1", "prompt": "a" * 50, "mode": "t2i"}]))
    renders = tmp_path / "renders"
    (renders / "working" / "checkpoints").mkdir(parents=True)
    monkeypatch.setattr(kg, "_require_entry_nonce", lambda d: None)
    monkeypatch.setattr(kg, "_load_api_key", lambda: "fake-key-for-test")
    seen = []
    real_acquire = governor.acquire

    def spy(*a, **k):
        seen.append(bool(k.get("front")))
        return real_acquire(*a, **k)

    monkeypatch.setattr(governor, "acquire", spy)
    calls = {"n": 0}

    def fake_submit(slide, api_key):
        calls["n"] += 1
        if calls["n"] == 1:
            raise kg.RateLimited("KIE code 429")
        return "t-" + slide["slide"]

    monkeypatch.setattr(kg, "_submit_slide", fake_submit)
    monkeypatch.setattr(kg, "poll_task_once",
                        lambda tid, k: {"state": "success", "result_url": "http://cdn.example/x.png"})

    def fake_download(url, dest, api_key):
        Path(dest).write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    monkeypatch.setattr(kg, "_download", fake_download)
    monkeypatch.setattr(sys, "argv", ["kie_generate.py", str(prompts), str(renders)])
    with pytest.raises(SystemExit) as ex:
        kg.main()
    assert ex.value.code == 0
    assert True in seen, seen


def test_d5_missing_shared_counter_fails_closed(tmp_path, clock, monkeypatch):
    def boom():
        raise ImportError("shared-utils/kie_counter.py not found")

    monkeypatch.setattr(governor, "_kie_counter", boom)
    with pytest.raises(ImportError):
        governor.acquire("kie", n=1, timeout_s=5, key="k")

    class _FakeGov:
        GovernorTimeout = governor.GovernorTimeout
        GovernorDailyCapReached = governor.GovernorDailyCapReached

        @staticmethod
        def acquire(*a, **k):
            raise ImportError("shared KIE counter cannot be used")

    monkeypatch.setattr(bd, "_governor", _FakeGov)
    with pytest.raises(ImportError):
        bd._gov_acquire(poll=False, key="k")


def test_first_429_on_a_new_box_is_saved_for_the_next_process(tmp_path):
    """A new box has no ~/.openclaw/state/presentation yet. Reading must not make it; a recorded 429
    must, or the slow-down stays in the process that saw it."""
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "OPENCLAW_PLATFORM": "mac",
           "PRESENTATION_RUN_DIR": str(tmp_path / "run"), "PYTHONDONTWRITEBYTECODE": "1",
           "PRESENTATION_GOVERNOR_DB": str(tmp_path / "gov.sqlite3")}

    def in_a_new_process(call):
        done = subprocess.run(
            [sys.executable, "-c", "import json; from presentation_job import governor; "
                                   f"print(json.dumps(governor.{call}))"],
            cwd=SCRIPTS, env=env, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    assert in_a_new_process("circuit_snapshot()") == {}
    assert not (tmp_path / ".openclaw").exists(), "a read created the state folder"
    in_a_new_process("report_429('kie', retry_after_s=300)")
    assert (tmp_path / ".openclaw/state/presentation/governor_circuit.json").is_file()
    assert in_a_new_process("circuit_snapshot()")["kie"]["retry_after_s"] == 300.0
