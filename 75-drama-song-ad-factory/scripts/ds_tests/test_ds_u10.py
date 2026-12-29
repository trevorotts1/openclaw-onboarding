#!/usr/bin/env python3
"""U10: the writer pool - direct model calls, thinking on, width from memory, checked by another.

Covers R-PW-1, R-PW-2, R-PW-3, R-PW-6, R-PW-7, R-TIME-1 and R-WHO-1.
Free: every call goes to the fake writer and the fake KIE on this computer; nothing is spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u10.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import http.client
import json
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine import ledger, meter, writers                            # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie               # noqa: E402
from engine.testing.fake_writer import FakeWriter                    # noqa: E402

GB = 1024 ** 3
TWO_MODELS = {"writer_models": ["fake-writer", "fake-second"],
              "checker_models": ["fake-checker", "fake-checker-2"]}
MORE_MODELS = [{"id": "fake-second", "max_output_tokens": 32000},
               {"id": "fake-checker-2", "max_output_tokens": 48000}]


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setattr(writers, "_POOLS", {})
    return tmp_path / "openclaw" / "drama-runs"


def room_to_work(monkeypatch):
    """The meter on a computer with plenty of room: a test never reads this Mac's memory."""
    m = meter.Meter(memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0,
                    files=lambda: 4096, disk=lambda folder: 10 ** 12)
    monkeypatch.setattr(meter, "METER", m)
    return m


def road(writer, **more):
    return dict({"url": writer.url + "/v1", "model": "fake-writer",
                 "checker": "fake-checker"}, **more)


def text_items(names, wait_for=None):
    """Each text item with the free look item the planner puts beside it."""
    rows = []
    for name in names:
        rows.append({"id": name, "kind": "text", "note": "Write " + name,
                     "waits_for": list(wait_for(name)) if wait_for else []})
        rows.append({"id": "check-" + name, "kind": "check", "checks": name,
                     "waits_for": [name], "counted": False, "note": "A look at " + name})
    return rows


def lines_of(run_dir):
    return [json.loads(x) for x in (Path(run_dir) / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines() if x]


def calls_of(calls, verb):
    """(item, model, level) of every call whose prompt starts with verb ("WRITE"/"CHECK")."""
    found = []
    for call in calls:
        first = call["body"]["messages"][-1]["content"].split("\n")[0]
        if first.startswith(verb + " "):
            found.append((first.split()[1], call["model"],
                          call["body"].get("reasoning", {}).get("effort")))
    return found


def land_times(lines):
    return {l["item"]: l["at"] for l in lines
            if l.get("event") == "move" and l.get("to") == "landed"}


# ── R-PW-1: a hundred items at once, in under 15 seconds ────────────────────

def test_r_pw_1_a_hundred_items_finish_in_under_fifteen_seconds(root, monkeypatch):
    room_to_work(monkeypatch)
    names = ["item-%03d" % n for n in range(100)]
    with FakeWriter(seconds=4) as writer:
        run = ledger.start(root / "r1", {"writer": road(writer)}, text_items(names))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        started = time.monotonic()
        ledger.engine()
        took = time.monotonic() - started
        run = ledger.Ledger(run.folder)
        calls = writer.calls
    stuck = [(i["id"], i["status"]) for i in run.items.values() if i["status"] != "done"]
    assert stuck == [] and run.finished()
    assert took < 15, "100 items took %.1f seconds: they ran in a line" % took
    assert len(calls_of(calls, "WRITE")) == 100 and len(calls_of(calls, "CHECK")) == 100


# ── R-PW-2: 3 of 100 fail; only those 3 are redone ──────────────────────────

def test_r_pw_2_three_failed_items_are_redone_and_ninety_seven_untouched(root, monkeypatch):
    room_to_work(monkeypatch)
    names = ["item-%03d" % n for n in range(100)]
    failed = ["item-003", "item-042", "item-099"]
    with FakeWriter(seconds=0) as writer:
        for name in failed:
            writer.on("CHECK " + name, text="FAIL: it does not fit the length limit", times=1)
        run = ledger.start(root / "r1", {"writer": road(writer)}, text_items(names))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        calls = list(writer.calls)
    assert run.finished()
    writes = {}
    for call in calls:
        first = call["body"]["messages"][-1]["content"].split("\n")[0]
        if first.startswith("WRITE "):
            writes.setdefault(first.split()[1], []).append(call)
    assert set(writes) == set(names)
    for name in names:
        assert len(writes[name]) == (2 if name in failed else 1), name
    for name in failed:
        again = writes[name][1]["body"]["messages"][-1]["content"]
        assert "Rewrite it with the checker's note: it does not fit the length limit" in again
    lines = lines_of(run.folder)
    rewritten = sorted({l["item"] for l in lines
                        if l.get("event") == "writer" and l.get("stage") == "rewrite"})
    assert rewritten == sorted(failed)                       # 97 untouched
    landed = [l["item"] for l in lines if l.get("event") == "move" and l.get("to") == "landed"]
    assert sorted(landed) == sorted(names + ["check-" + n for n in names])  # once each
    assert run.items["item-003"]["rewrites"] == 1 and run.items["item-000"]["rewrites"] == 0


# ── R-PW-3: 429 to half the calls for 10 seconds; nothing lost ──────────────

def test_r_pw_3_a_429_storm_on_half_the_calls_loses_nothing(root, monkeypatch):
    room_to_work(monkeypatch)
    names = ["a%03d" % n for n in range(50)] + ["b%03d" % n for n in range(50)]
    with FakeWriter(seconds=0) as writer:
        writer.on("WRITE b", busy=True, for_s=10)            # Retry-After: 2 s (the fake's default)
        run = ledger.start(root / "r1", {"writer": road(writer)}, text_items(names))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        pool = writers._POOLS[json.dumps(road(writer), sort_keys=True)]
        run = ledger.Ledger(run.folder)
        lines = lines_of(run.folder)
        calls = list(writer.calls)
    assert run.finished()
    landed = [l["item"] for l in lines if l.get("event") == "move" and l.get("to") == "landed"]
    assert sorted(landed) == sorted(names + ["check-" + n for n in names])   # none lost, none twice
    busy = [c for c in calls if c["model"] == "fake-writer" and "WRITE b" in json.dumps(c["body"])]
    assert len(busy) > 50                                   # 429 really happened and they went again
    backed_off = pool.ceiling()
    assert backed_off is not None and backed_off <= 50      # the width halved on the 429


def test_r_pw_3_the_width_halves_on_429_and_climbs_ten_percent_each_clean_second():
    clock = FakeClock()
    pool = writers.Pool({"url": "http://127.0.0.1:9/v1", "model": "m", "checker": "c"},
                        clock=clock.time, sleep=clock.sleep)
    pool._open, pool._peak = 80, 80
    pool._busy(2)                                           # 80 calls were open: halve to 40
    assert pool.ceiling() == 40
    pool._ok()                                              # a clean second: climb by 10 percent
    clock.sleep(1)
    assert pool.ceiling() == 44
    clock.sleep(10)
    assert pool.ceiling() >= 80                             # and it carries on climbing


# ── R-PW-6: thinking on, full room, streaming, empty-answer guard ───────────

def test_r_pw_6_thinking_stays_on_and_room_comes_from_the_model_list(root, monkeypatch):
    room_to_work(monkeypatch)
    with FakeWriter(seconds=0) as writer:
        writer.models = [{"id": "fake-writer", "max_output_tokens": 64000},
                         {"id": "fake-checker", "max_output_tokens": 48000}]
        run = ledger.start(root / "r1", {"writer": road(writer)}, text_items(["item-000", "item-001"]))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        calls = list(writer.calls)
    assert run.finished() and len(calls) == 4
    for call in calls:
        body = call["body"]
        assert writers.thinking_off(body) == []
        assert body["thinking"] == {"type": "enabled"}
        assert body["reasoning"]["effort"] == "high"        # thinking on, level high to start
        assert body["stream"] is True                       # every call streams
    assert {c["model"]: c["body"]["max_tokens"] for c in calls} == {
        "fake-writer": 64000, "fake-checker": 48000}       # the full room, from /models
    # a planted thinking-off setting makes the scan fail
    for bad in ({"thinking": {"type": "disabled"}}, {"thinking": {"type": "off"}},
                {"reasoning": {"effort": "none"}}, {"reasoning": {"enabled": False}},
                {"reasoning_effort": "off"}, {"enable_thinking": False}):
        planted = dict(calls[0]["body"], **bad)
        assert writers.thinking_off(planted), bad
    for level in ("off", "none", "disabled", None, False):
        with pytest.raises(ValueError):
            writers.request_body("fake-writer", [], level)


def test_r_pw_6_an_empty_answer_is_caught_sent_one_level_lower_and_recorded(root, monkeypatch):
    room_to_work(monkeypatch)
    with FakeWriter(seconds=0) as writer:
        writer.models += MORE_MODELS
        writer.on("WRITE item-001", empty=True, times=1)    # thinking, no words
        writer.on("WRITE item-002", cut=True, times=1)      # words cut off: the room ran out
        writer.on("WRITE item-003", empty=True, times=2)    # empty at high and at low
        r = road(writer, **TWO_MODELS)
        run = ledger.start(root / "r1", {"writer": r},
                           text_items(["item-001", "item-002", "item-003"]))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        calls = list(writer.calls)
        lines = lines_of(run.folder)
    assert run.finished()
    one = calls_of(calls, "WRITE")
    assert [x for x in one if x[0] == "item-001"] == [
        ("item-001", "fake-writer", "high"), ("item-001", "fake-writer", "low")]
    assert [x for x in one if x[0] == "item-002"] == [
        ("item-002", "fake-writer", "high"), ("item-002", "fake-writer", "low")]
    assert [x for x in one if x[0] == "item-003"] == [
        ("item-003", "fake-writer", "high"), ("item-003", "fake-writer", "low"),
        ("item-003", "fake-second", "high")]                # still empty at low: next model
    for call in calls:
        assert call["body"]["thinking"] == {"type": "enabled"}   # still on, every call
    second = [c for c in calls if c["model"] == "fake-second"]
    assert second and second[0]["body"]["max_tokens"] == 32000  # the next model's own room
    rooms = [l for l in lines if l["event"] == "thinking_used_all_room"]
    assert sorted((l["item"], l["level"]) for l in rooms) == [
        ("item-001", "high"), ("item-002", "high"), ("item-003", "high"), ("item-003", "low")]
    # the level each call used is in the ledger
    logged = [(l["item"], l["model"], l["level"]) for l in lines
              if l["event"] == "writer" and l.get("stage") == "call"]
    assert ("item-001", "fake-writer", "high") in logged and ("item-001", "fake-writer", "low") in logged
    assert ("item-003", "fake-second", "high") in logged
    assert run.items["item-001"]["writer_level"] == "low"
    assert run.items["item-001"]["status"] == "done"


def test_r_pw_6_a_quiet_call_is_resent_and_the_quiet_limit_doubles(root, monkeypatch):
    room_to_work(monkeypatch)
    with FakeWriter(seconds=0) as writer:
        writer.on("WRITE item-001", stall=0.5, times=1)     # says thinking, then goes quiet
        writer.on("WRITE item-002", stall=0.35, times=2)    # 0.35 s: quiet 0.2 stops it, 0.4 lets it in
        writer.on("WRITE item-003", seconds=0.45, times=1)  # says nothing at all for 0.45 s
        r = road(writer)
        run = ledger.start(root / "r1", {"writer": r},
                           text_items(["item-001", "item-002", "item-003"]))
        writers._POOLS[json.dumps(r, sort_keys=True)] = writers.Pool(r, first_s=0.3, quiet_s=0.2)
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        calls = list(writer.calls)
        lines = lines_of(run.folder)
    assert run.finished()
    writes = calls_of(calls, "WRITE")
    for name in ("item-001", "item-002", "item-003"):
        assert len([x for x in writes if x[0] == name]) == 2, name    # stopped once, resent once
    assert all(c["body"]["stream"] is True for c in calls)
    stopped = [l for l in lines if l.get("stage") == "stopped"]
    assert any(l["item"] == "item-001" and "quiet" in l["why"] for l in stopped)
    assert any(l["item"] == "item-002" and l["try_no"] == 1 for l in stopped)
    assert any(l["item"] == "item-003" and l["try_no"] == 1 for l in stopped)


# ── an https road is called over https, and the key never leaves in the clear ─

def test_an_https_road_is_opened_with_tls_on_443_and_an_http_road_stays_on_80():
    for url, kind, port in (("https://openrouter.ai/api/v1/models", http.client.HTTPSConnection, 443),
                            ("http://road.example/v1/models", http.client.HTTPConnection, 80),
                            ("https://road.example:8443/v1/models", http.client.HTTPSConnection, 8443),
                            ("http://127.0.0.1:20128/v1/models", http.client.HTTPConnection, 20128)):
        conn, _ = writers._connection(url, 1)               # nothing is sent until a request
        assert (type(conn), conn.port) == (kind, port), url

def test_the_model_list_and_the_words_both_come_over_an_https_road(tmp_path, monkeypatch):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    monkeypatch.setenv("FAKE_ROAD_KEY", "fake-road-key")
    body = writers.request_body("fake-writer", [{"role": "user", "content": "WRITE item-000"}],
                                writers.START_LEVEL)
    with FakeWriter(seconds=0) as writer:
        accept = writer.server.get_request

        def over_tls():
            sock, address = accept()
            return tls.wrap_socket(sock, server_side=True), address

        writer.server.get_request = over_tls
        pool = writers.Pool(road(writer, url=writer.url.replace("http:", "https:") + "/v1",
                                 key_env="FAKE_ROAD_KEY"))
        ask = lambda: writers._stream(pool._url("chat/completions"), pool._head(), body, 5, 5)  # noqa: E731
        with pytest.raises(writers.Stuck, match="CERTIFICATE_VERIFY_FAILED"):
            ask()                                           # a road nobody vouches for gets no key
        assert writer.calls == []
        monkeypatch.setenv("SSL_CERT_FILE", str(cert))
        assert [m["id"] for m in pool.models()] == ["fake-writer", "fake-checker"]
        words, finish, thought = ask()
    assert (words, finish, thought) == ("Fake words for: WRITE item-000", "stop", "Thinking.")
    assert len(writer.calls) == 1

# ── R-PW-7: a writer and checker that never agree stop after 6 rewrites ─────

def test_r_pw_7_a_checker_that_always_fails_stops_after_six_rewrites(root, monkeypatch):
    room_to_work(monkeypatch)
    with FakeWriter(seconds=0) as writer:
        writer.models += MORE_MODELS
        writer.on("CHECK ", text="FAIL: the tone is off", times=None)
        run = ledger.start(root / "r1", {"writer": road(writer, **TWO_MODELS)},
                           text_items(["item-000"]))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        calls = list(writer.calls)
        lines = lines_of(run.folder)
    assert run.finished()
    writes = [model for name, model, _ in calls_of(calls, "WRITE")]
    checks = [model for name, model, _ in calls_of(calls, "CHECK")]
    assert writes == ["fake-writer"] * 3 + ["fake-second"] * 4       # first writer, 2 rewrites, next
    assert checks == ["fake-checker"] * 5 + ["fake-checker-2"] * 2   # then a different checker
    item = run.items["item-000"]
    assert item["status"] == "done" and item["mark"] == "checker disagreed"
    assert item["checker_disagreed"] is True and item["accepted"] is True
    assert item["rewrites"] == 6
    assert run.items["check-item-000"]["status"] == "done"
    steps = [l for l in lines if l.get("event") == "writer" and l.get("stage") == "rewrite"]
    assert [l["rewrite"] for l in steps] == [1, 2, 3, 4, 5, 6]
    assert [(l["writer_model"], l["checker_model"]) for l in steps] == [
        ("fake-writer", "fake-checker")] * 2 + [("fake-second", "fake-checker")] * 2 + [
        ("fake-second", "fake-checker-2")] * 2
    decided = [l for l in lines if l.get("event") == "writer" and l.get("stage") == "decided"]
    assert len(decided) == 1 and decided[0]["accepted"] is True
    assert "checker disagreed" in decided[0]["mark"]


def test_r_pw_7_when_code_checks_fail_the_item_waits_fifteen_minutes_and_restarts(root, monkeypatch):
    room_to_work(monkeypatch)
    clock = FakeClock()
    with FakeWriter(clock=clock.time, seconds=0) as writer:
        writer.models += MORE_MODELS
        writer.on("WRITE item-000", text="[insert the story here]", times=7)   # fails plain code
        writer.on("CHECK ", text="FAIL: the tone is off", times=None)
        r = road(writer, **TWO_MODELS)
        run = ledger.start(root / "r1", {"writer": r}, text_items(["item-000"]), clock.time)
        writers._POOLS[json.dumps(r, sort_keys=True)] = writers.Pool(
            r, clock=clock.time, sleep=clock.sleep)

        def drive(until, limit=30):
            till = time.monotonic() + limit
            while not until() and time.monotonic() < till:
                run.beat([])
                writers.work(run)
                time.sleep(0.002)
            assert until(), (run.items["item-000"]["status"], time.monotonic())

        drive(lambda: run.items["item-000"]["status"] == "retry")
        item = run.items["item-000"]
        assert item["accepted"] is False and item["checker_disagreed"] is True
        assert item["back_off_s"] == 15 * 60
        assert item["retry_at"] == pytest.approx(clock.time() + 15 * 60, abs=1)
        before = len(writer.calls)
        for _ in range(60):                       # not started again while the 15 minutes run
            run.beat([])
            writers.work(run)
            time.sleep(0.002)
        assert len(writer.calls) == before and run.items["item-000"]["status"] == "retry"
        clock.sleep(15 * 60 + 1)
        drive(lambda: run.items["item-000"]["status"] == "done")
        assert run.finished()
        writes = [model for _, model, _ in calls_of(writer.calls, "WRITE")]
        assert writes == (["fake-writer"] * 3 + ["fake-second"] * 4) * 2  # back to the start
        assert run.items["item-000"]["mark"] == "checker disagreed"


# ── R-TIME-1: each wave finishes in one call + one check + 5 seconds ────────

def test_r_time_1_every_wave_finishes_in_one_call_plus_one_check(root, monkeypatch):
    room_to_work(monkeypatch)
    waves = [["bible"],
             ["lyrics-01", "lyrics-02", "lyrics-03", "reference-plan"],
             ["prompt-face-%02d" % n for n in range(1, 9)],
             ["prompt-clip-%02d" % n for n in range(1, 9)]]

    def wait_for(name):
        if name in ("lyrics-01", "lyrics-02", "lyrics-03", "reference-plan"):
            return ["bible"]
        if name.startswith("prompt-"):
            return ["reference-plan"]
        return []

    names = [name for wave in waves for name in wave]
    with FakeWriter(seconds=4) as writer:
        run = ledger.start(root / "r1", {"writer": road(writer)}, text_items(names, wait_for))
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        started = time.time()
        ledger.engine()
        run = ledger.Ledger(run.folder)
    assert run.finished()
    landed = land_times(lines_of(run.folder))
    marks = [started] + [max([landed[n] for n in w] + [landed["check-" + n] for n in w])
                         for w in waves]
    for i, wave in enumerate(waves):
        took = marks[i + 1] - marks[i]
        assert took <= 4 + 4 + 5, ("wave %d (%d items) took %.1f s" % (i + 1, len(wave), took))
        spread = max(landed[n] for n in wave) - min(landed[n] for n in wave)
        assert spread <= 4, ("wave %d was not written at once" % (i + 1))


# ── R-WHO-1: writer road off, words already written, the run still finishes ─

def test_r_who_1_with_the_writer_road_turned_off_no_word_is_written(root, monkeypatch):
    room_to_work(monkeypatch)
    with FakeWriter(seconds=0) as writer:
        off = road(writer, off=True)
        run = ledger.start(root / "r1", {"writer": off}, text_items(["bible"]))
        assert writers.road_for(run) is None
        assert writers.work(run) is False
        assert run.items["bible"]["status"] == "todo"
        assert writer.calls == []


def rest_worker(kie):
    """The rest of the engine for this run: send paid items to the fake KIE, download what comes
    back, land the looks, the sound piece and the join. It writes no words."""
    def call(path, body=None):
        req = urllib.request.Request(kie.url + path,
                                     None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=10) as got:
            return json.loads(got.read())

    def work(run):
        busy = False
        for name, item in list(run.items.items()):
            kind, status = item["kind"], item["status"]
            if kind in ledger.KIE_KINDS:
                if status == "ready":
                    def post(item_id=name):
                        got = call("/api/v1/jobs/createTask",
                                   {"model": "fake", "input": {"item": item_id}})
                        return (got.get("data") or {}).get("taskId")
                    run.send(name, post)
                    busy = True
                elif status == "sent":
                    for job in item["jobs"]:
                        got = call("/api/v1/jobs/recordInfo?taskId=" + job["task_id"])
                        data = got.get("data") or {}
                        if data.get("state") == "success":
                            link = json.loads(data["resultJson"])["resultUrls"][0]
                            with urllib.request.urlopen(link, timeout=10) as got_file:
                                blob = got_file.read()
                            folder = Path(run.folder) / "made"
                            folder.mkdir(exist_ok=True)
                            path = folder / (name + ".bin")
                            path.write_bytes(blob)
                            run.land(name, file=str(path))
                            break
                    busy = True
            elif kind == "text":
                continue
            elif status == "ready":
                if kind == "join":
                    path = Path(run.folder) / "final.mp4"
                    path.write_text("the finished video", encoding="utf-8")
                    run.land(name, file=str(path))
                else:
                    run.land(name)
                busy = True
        return busy
    return work


def test_r_who_1_words_written_then_the_road_off_the_rest_of_the_run_finishes(root, monkeypatch):
    room_to_work(monkeypatch)
    names = ["bible", "reference-plan", "prompt-face-01", "prompt-place-01", "prompt-clip-01"]
    parents = {"bible": [], "reference-plan": ["bible"], "prompt-face-01": ["reference-plan"],
               "prompt-place-01": ["reference-plan"], "prompt-clip-01": ["reference-plan"]}
    items = text_items(names, lambda name: parents[name]) + [
        {"id": "face-01", "kind": "picture", "note": "A face", "waits_for": ["prompt-face-01"]},
        {"id": "check-face-01", "kind": "check", "checks": "face-01", "counted": False,
         "note": "A look at the face", "waits_for": ["face-01"]},
        {"id": "place-01", "kind": "picture", "note": "A place", "waits_for": ["prompt-place-01"]},
        {"id": "check-place-01", "kind": "check", "checks": "place-01", "counted": False,
         "note": "A look at the place", "waits_for": ["place-01"]},
        {"id": "sound-piece-01", "kind": "cut", "note": "The sound for the piece",
         "waits_for": [], "counted": False},
        {"id": "clip-01", "kind": "clip", "note": "Video piece 1",
         "waits_for": ["prompt-clip-01", "face-01", "place-01", "sound-piece-01"]},
        {"id": "check-clip-01", "kind": "check", "checks": "clip-01", "counted": False,
         "note": "A look at the clip", "waits_for": ["clip-01"]},
        {"id": "join", "kind": "join", "note": "The finished video", "waits_for": ["clip-01"],
         "counted": False}]
    with FakeWriter(seconds=0) as writer, FakeKie(seconds=0.01) as kie:
        run = ledger.start(root / "r1", {"writer": road(writer), "video": "tv"}, items)
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        assert all(run.items[n]["status"] == "done" for n in names + ["check-" + n for n in names])
        assert all(run.items[n]["status"] != "done" for n in ("face-01", "clip-01", "join"))
        written = len(writer.calls)
        assert written == 2 * len(names)
        writer.close()                                       # the fake writer goes away: road off
        assert writers.work(run) is False                    # nothing left to write: no call made
        monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, writers.work, rest_worker(kie)])
        ledger.engine()
        run = ledger.Ledger(run.folder)
        lines = lines_of(run.folder)
        assert len(writer.calls) == written
    assert run.finished()
    calls = [l for l in lines if l.get("event") in ("writer", "checker") and l.get("stage") == "call"]
    assert len(calls) == 2 * len(names)                      # no writer or checker call after off
    final = Path(run.items["join"]["file"])
    assert final.is_file() and final.read_text(encoding="utf-8") == "the finished video"
    for name in ("face-01", "place-01", "clip-01"):
        item = run.items[name]
        assert item["status"] == "done" and Path(item["file"]).is_file()
        assert kie.accepted('"%s"' % name) >= 1              # sent, downloaded and landed
    assert run.items["sound-piece-01"]["status"] == "done"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
