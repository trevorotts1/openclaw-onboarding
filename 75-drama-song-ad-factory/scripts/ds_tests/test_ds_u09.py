#!/usr/bin/env python3
"""U09: the ledger, the item list, `factory.py resume`, and the fake KIE and fake writer.

Free: everything talks to the two fakes on this computer; nothing is spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u09.py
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
import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
FACTORY = CORE / "intake_preflight" / "factory.py"
sys.path.insert(0, str(CORE))

from engine import ledger, planner                                   # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie              # noqa: E402
from engine.testing.fake_writer import FakeWriter                   # noqa: E402
from intake_preflight import factory                                # noqa: E402

ADAPTER = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"

#: The worked example in the spec (03, section 2): 60 s music video, 2 people, 2 places, 1 product.
MUSIC = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": []}
#: A TV drama with no music and nothing to approve: the engine can carry it to the end alone.
TV = {"video": "tv", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
      "characters": 1, "places": 1, "products": 0, "see": [], "music": False}
PAID = ("picture", "clip")

#: A child process that is the engine with one worker part: it sends ready paid items through
#: the ledger, lands them when the fake KIE says they are done, writes text and does free work.
#: argv: CORE, KIE_URL, [resume-all]
CHILD = r'''
import json, sys, urllib.request

CORE, KIE = sys.argv[1], sys.argv[2]
sys.path.insert(0, CORE)
from engine import ledger

# quick in the kill test; the 120 s wait is proven on a fake clock in the pytest process
ledger.LOST_SEND_WAIT_S = 1.0


def call(path, body=None):
    req = urllib.request.Request(KIE + path, None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as got:
            return json.loads(got.read())
    except Exception:
        return {}


def work(run):
    busy = False
    for name, item in list(run.items.items()):
        kind, status = item["kind"], item["status"]
        if kind in ledger.KIE_KINDS:
            if status == "retry":
                run.move(name, "ready")
                status = "ready"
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
                    if (got.get("data") or {}).get("state") == "success":
                        run.land(name, file="/made/" + name)
                        break
                busy = True
        elif kind == "text" and status in ("todo", "writing", "retry"):
            if status in ("todo", "retry"):
                if not run.can_start(item):
                    continue
                run.move(name, "writing")
            run.land(name)
            busy = True
        elif status in ("ready", "retry"):
            if status == "retry":
                run.move(name, "ready")
            run.land(name)
            busy = True
    return busy


ledger._workers = lambda: [work]
if len(sys.argv) > 3 and sys.argv[3] == "resume-all":
    from intake_preflight import factory
    print(json.dumps(factory.cmd_resume(__import__("argparse").Namespace(all=True, run_dir=None))))
else:
    print("started", flush=True)        # the kill test kills from here on, inside the engine
    print(json.dumps(ledger.engine()), flush=True)
'''


def ask(url, body=None):
    """One web call to a fake: (status, the answer)."""
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request, timeout=30) as got:
            return got.status, got.read()
    except urllib.error.HTTPError as no:
        return no.code, no.read()


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A scratch run root on this computer; HOME never looked at."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    return tmp_path / "openclaw" / "drama-runs"


def state_of(run_dir):
    return json.loads((Path(run_dir) / "STATE.json").read_text(encoding="utf-8"))


def items_of(run_dir):
    return {i["id"]: i for i in state_of(run_dir)["items"]}


def lines_of(run_dir):
    return [json.loads(x) for x in
            (Path(run_dir) / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if x]


def land_text(run, *names):
    """Write a text item and its look, as a writer wave and its checker would."""
    for name in names:
        run.move(name, "writing")
        run.land(name)
        run.beat([])
        run.land("check-" + name)
        run.beat([])
        run.beat([])


# ── the fakes every other unit's tests use ──────────────────────────────────

@pytest.mark.skipif(not ADAPTER.is_file(), reason="Skill 74 is not beside this copy")
def test_skill_74_can_run_a_whole_job_on_the_fake_kie(tmp_path):
    with FakeKie() as kie:
        kie.on("take", songs=2, ext=".mp3")
        env = {"KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
               "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
               "KIE_LIVE_MIN_SPACING": "0", "KIE_LIVE_POLL_INITIAL": "0.05",
               "KIE_PROMPT_POLICY_TEST_OFF": "1", "HOME": str(tmp_path),
               "PATH": "/usr/bin:/bin"}

        def adapter(*args):
            ran = subprocess.run([sys.executable, str(ADAPTER)] + list(args), env=env,
                                 capture_output=True, text=True, timeout=60)
            return json.loads(ran.stdout)

        request = tmp_path / "request.json"
        request.write_text(json.dumps({"model": "a/model", "input": {"prompt": "take one"}}))
        saved = adapter("run", "--request", str(request), "--save-dir", str(tmp_path / "out"))
        assert saved["state"] == "success", saved
        assert [Path(p).suffix for p in saved["saved_paths"]] == [".mp3", ".mp3"]
        assert Path(saved["saved_paths"][0]).read_bytes() == kie.jobs[saved["task_id"]]["data"]
        assert adapter("credits")["data"]["credits"] == 999.0
        (tmp_path / "face.png").write_bytes(b"picture")
        assert kie.url in adapter("upload", "--file", str(tmp_path / "face.png")
                                  )["data"]["download_url"]
        kie.credits = 0
        assert adapter("submit", "--request", str(request))["error"]["code"] == 402
        assert (kie.accepted(), len(kie.sends)) == (1, 2)


def test_the_fake_kie_plants_trouble_on_a_clock_the_test_moves():
    clock = FakeClock()
    with FakeKie(clock.time, seconds=30) as kie:
        def send(name):
            return json.loads(ask(kie.url + "/api/v1/jobs/createTask",
                                  {"model": "m", "input": {"item": name}})[1])

        def look(task):
            got = json.loads(ask(kie.url + "/api/v1/jobs/recordInfo?taskId=" + task)[1])
            return got.get("data", got).get("state", got["code"])

        kie.on("busy one", busy=True, for_s=600)
        kie.on("bad one", fail=True, times=1)
        kie.on("lost one", never=True)
        kie.on("slow answer", busy_status=True, times=1)
        assert send("busy one")["code"] == 429 and kie.accepted("busy one") == 0
        tasks = [send(name)["data"]["taskId"]
                 for name in ("bad one", "bad one", "lost one", "slow answer")]
        assert [look(t) for t in tasks] == ["generating"] * 3 + [429]
        clock.sleep(600)
        assert send("busy one")["code"] == 200
        assert [look(t) for t in tasks] == ["fail", "success", "generating", "success"]
        kie.down = True
        assert ask(kie.url + "/api/v1/chat/credit")[0] == 503


def test_the_fake_writer_answers_streams_and_plants_trouble():
    with FakeWriter() as writer:
        def write(words, **more):
            status, got = ask(writer.url + "/v1/chat/completions", dict(
                more, model="fake-writer", messages=[{"role": "user", "content": words}]))
            return got.decode() if more else (status, json.loads(got))

        writer.on("no words", empty=True)
        writer.on("busy", busy=True, times=1)
        assert write("clip 1")[1]["choices"][0]["message"]["content"] == "Fake words for: clip 1"
        assert write("no words")[1]["choices"][0] == {
            "index": 0, "finish_reason": "length", "message": {
                "role": "assistant", "content": "", "reasoning": "Thinking.",
                "reasoning_content": "Thinking."}}
        assert (write("busy")[0], write("busy")[0]) == (429, 200)
        parts = [json.loads(line[6:]) for line in write("clip 2", stream=True).split("\n\n")
                 if line.startswith("data: {")]
        deltas = [p["choices"][0]["delta"] for p in parts]
        assert deltas[0]["reasoning"] == "Thinking."
        assert "".join(d.get("content", "") for d in deltas) == "Fake words for: clip 2"
        assert writer.calls[-1]["body"]["stream"] is True and len(writer.calls) == 5


# ── R-PLAN-1: the whole list is written first ───────────────────────────────

def test_r_plan_1_the_whole_list_is_written_before_any_send(root, monkeypatch):
    run_dir = root / "r1"
    run = planner.plan(run_dir, MUSIC)
    state = state_of(run_dir)
    # the spec's worked example: 44 parts, plus 19 free items (text looks, cut plan, sound
    # pieces, the join) that are listed and not counted
    assert state["total"] == 44 and len(state["items"]) == 63
    kinds = {}
    for item in state["items"]:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
    assert kinds == {"text": 15, "picture": 8, "sound": 2, "timing": 3, "split": 1,
                     "clip": 2, "check": 28, "cut": 3, "join": 1}
    assert sum(i["counted"] for i in state["items"]) == 44
    by_id = {i["id"]: i for i in state["items"]}
    assert {"bible", "lyrics-01", "reference-plan", "prompt-face-01", "face-01", "body-01",
            "song-01", "song-02", "timing-01", "voice-split", "cut-plan", "sound-piece-01",
            "clip-01", "clip-02", "check-clip-01", "check-take-01", "join"} <= set(by_id)
    for item in state["items"]:
        assert item["status"] == "todo" and item["tries"] == 0 and item["jobs"] == []
        assert item["file"] is None and item["cost"] == 0 and item["note"]
        assert isinstance(item["waits_for"], list)
    assert "face-01" in by_id["body-01"]["waits_for"]                   # a body waits for its face
    assert "prompt-body-01" in by_id["body-01"]["waits_for"]
    assert by_id["check-clip-01"]["checks"] == "clip-01"
    assert by_id["check-clip-01"]["counted"] is True and by_id["clip-01"]["counted"] is True
    for free in ("check-prompt-clip-01", "cut-plan", "sound-piece-01", "join"):
        assert by_id[free]["counted"] is False                          # free parts are not counted
    assert [l["event"] for l in lines_of(run_dir)] == ["plan"]          # one line, nothing sent
    assert json.loads((root / "open-runs.json").read_text()) == [str(run_dir.resolve())]

    # the numbers and shapes come from the order, never from code
    smaller = planner.items(dict(MUSIC, longest_clip_s=15, takes_per_request=1,
                                 characters=1, places=1, products=0))
    ids = {i["id"] for i in smaller}
    assert {"song-01", "song-02", "song-03"} <= ids
    assert {"clip-01", "clip-02", "clip-03", "clip-04"} <= ids and "clip-05" not in ids
    ultra = {i["id"] for i in planner.items(dict(MUSIC, takes_per_clip=2))}
    assert {"clip-01", "clip-01-take-2", "clip-02", "clip-02-take-2"} <= ultra
    seen = {i["id"]: i["waits_for"] for i in planner.items(dict(MUSIC, see=["script", "pictures"]))}
    assert "script-ok" in seen["song-01"] and "pictures-ok" in seen["clip-01"]
    tv = planner.items(dict(TV, music=True))
    assert {i["id"] for i in tv} >= {"script-01", "voice-track", "score-01", "mix"}
    assert "score-01" not in {i["id"] for i in planner.items(TV)}
    assert "voice-track" in {i["id"] for i in planner.items(TV)}
    with pytest.raises(ValueError):
        planner.items(dict(MUSIC, longest_clip_s=0))
    assert planner.plan(run_dir, MUSIC).order == run.order             # planning twice changes nothing
    assert len(lines_of(run_dir)) == 1

    # a fake run up to the edge of the first send: every item is listed, the fake KIE saw nothing
    pictures = ["face-01", "face-02", "place-01", "place-02", "product-01", "style-01"]
    land_text(run, "bible", "lyrics-01", "lyrics-02", "lyrics-03", "reference-plan",
              *["prompt-" + n for n in pictures + ["body-01", "body-02"]])
    run.beat([])
    state = state_of(run_dir)
    assert len(state["items"]) == 63 and state["total"] == 44
    ready = sorted(i["id"] for i in state["items"] if i["status"] == "ready")
    assert ready == sorted(pictures + ["song-01", "song-02"])          # bodies still wait on faces
    with FakeKie() as kie:
        def work(r):
            for item in list(r.items.values()):
                if item["status"] == "ready" and item["kind"] == "picture":
                    r.send(item["id"], lambda n=item["id"]: json.loads(ask(
                        kie.url + "/api/v1/jobs/createTask",
                        {"model": "m", "input": {"item": n}})[1])["data"]["taskId"])
            return False

        monkeypatch.setattr(ledger, "_workers", lambda: [work])
        told = ledger.engine()
        assert told[str(run_dir.resolve())]["total"] == 44
        assert len(state_of(run_dir)["items"]) == 63                   # still every item
        assert sorted(kie.jobs.values(), key=lambda j: j["task_id"]) and len(kie.sends) == 6
        assert all(kie.accepted('"item": "%s"' % n) == 1 for n in pictures)
        assert all(kie.accepted('"item": "%s"' % n) == 0 for n in ("body-01", "body-02"))


# ── R-LG-1: every change is written to the ledger before the next action ────

def test_r_lg_1_written_before_the_next_action_and_only_legal_moves(root):
    run_dir = root / "r1"
    run = planner.plan(run_dir, MUSIC)
    before = len(lines_of(run_dir))
    with pytest.raises(ValueError):
        run.move("clip-01", "sent")                                    # todo -> sent is not a move
    with pytest.raises(ValueError):
        run.move("song-01", "writing", "ready", "sending", "sent")     # no task id, so never "sent"
    with pytest.raises(ValueError):
        run.note("song-01", status="done")
    with pytest.raises(ValueError):
        run.add([{"id": "bible", "kind": "text"}])
    assert len(lines_of(run_dir)) == before                            # a refusal writes nothing
    assert state_of(run_dir)["total"] == 44

    seen = {}

    def post():
        # what is on the disk at the moment of the send: `sending`, and nothing more
        on_disk = [l for l in lines_of(run_dir) if l.get("item") == "song-01"]
        seen["line"] = on_disk[-1]["to"]
        seen["state"] = items_of(run_dir)["song-01"]["status"]
        return "task-77"

    run.move("song-01", "writing", "ready")
    assert run.send("song-01", post) == "task-77"
    assert seen == {"line": "sending", "state": "sending"}
    item = run.items["song-01"]
    sending = [l for l in lines_of(run_dir) if l.get("item") == "song-01" and l.get("to") == "sending"]
    assert item["status"] == "sent" and item["jobs"] == [
        {"task_id": "task-77", "twin": False, "sent_at": sending[-1]["at"]}]
    assert items_of(run_dir)["song-01"]["jobs"][0]["task_id"] == "task-77"

    # a refused send: back to retry, try count up, no job
    run.move("song-02", "writing", "ready")
    assert run.send("song-02", lambda: None) is None
    assert (run.items["song-02"]["status"], run.items["song-02"]["tries"]) == ("retry", 1)
    assert run.items["song-02"]["jobs"] == []
    run.move("song-02", "ready")

    # a send that raises: stays sending, so the next engine looks after it
    run.move("clip-01", "writing", "ready")
    assert run.send("clip-01", lambda: 1 / 0) is None
    assert run.items["clip-01"]["status"] == "sending"

    # every other legal move in the table, once
    run.add([{"id": "extra", "kind": "join", "note": "one more join", "waits_for": []}])
    run.note("extra", note="a note")
    assert run.decision("d1", kind="approval", ask="Q?", status="open") is None
    assert run.decisions["d1"]["status"] == "open"
    run.log("meter", width=4)
    assert lines_of(run_dir)[-1]["event"] == "meter"
    run.move("extra", "ready", "sending", "sent", "landed", "check_failed", "waiting_client",
             "done")
    assert run.items["extra"]["status"] == "done"
    with pytest.raises(ValueError):
        run.move("extra", "ready")                                     # done goes nowhere


# ── R-LG-2 / R-ENG-3: nothing is sent twice ─────────────────────────────────

def test_r_lg_2_a_send_with_no_answer_waits_two_minutes_then_is_marked(root):
    clock = FakeClock()
    run_dir = root / "r1"
    run = planner.plan(run_dir, TV, clock=clock.time)
    land_text(run, "bible", "script-01", "script-02", "script-03", "reference-plan",
              "prompt-face-01")
    assert run.items["face-01"]["status"] == "ready"                   # started when ready
    run.move("face-01", "sending")                                     # the engine died mid-send

    restarted = ledger.Ledger(run_dir, clock.time)                     # a new engine comes up
    restarted.take_over()
    assert restarted.items["face-01"]["status"] == "sending"
    clock.sleep(119)
    assert restarted.beat([]) is True                                  # still waiting
    assert restarted.items["face-01"]["status"] == "sending"
    clock.sleep(2)
    restarted.beat([])
    item = restarted.items["face-01"]
    assert (item["status"], item.get("possible_double_send")) == ("ready", True)
    assert [l for l in lines_of(run_dir) if l.get("possible_double_send")]

    # the one accepted send is never sent again: `sent` waits for KIE, nothing re-sends it
    run2_dir = root / "r2"
    with FakeKie(clock.time) as kie:
        def post():
            return json.loads(ask(kie.url + "/api/v1/jobs/createTask",
                                  {"model": "m", "input": {"item": "clip-01"}})[1]
                              )["data"]["taskId"]

        run2 = planner.plan(run2_dir, TV, clock=clock.time)
        run2.move("clip-01", "writing", "ready")
        task = run2.send("clip-01", post)
        assert task and kie.accepted("clip-01") == 1
        fresh = ledger.Ledger(run2_dir, clock.time)
        fresh.take_over()
        for _ in range(3):
            fresh.beat([])
            clock.sleep(60)
        assert fresh.items["clip-01"]["status"] == "sent"
        assert kie.accepted("clip-01") == 1 and len(kie.sends) == 1
        assert [j["task_id"] for j in fresh.items["clip-01"]["jobs"]] == [task]
        with pytest.raises(ValueError):
            fresh.send("clip-01", post)                                 # never sent again
        assert kie.accepted("clip-01") == 1


def test_r_lg_2_r_eng_3_killed_at_twenty_moments_then_resume_all_ten_at_once(tmp_path, root):
    """Kill the engine at 20 random moments; then start resume --all 10 times at the same moment."""
    child = tmp_path / "engine_child.py"
    child.write_text(CHILD, encoding="utf-8")
    run_dir = root / "killed"
    planner.plan(run_dir, TV)
    env = dict(os.environ, OPENCLAW_HOME=os.environ["OPENCLAW_HOME"],
               PYTHONDONTWRITEBYTECODE="1")

    with FakeKie(seconds=0.2) as kie:
        def start_engine(*args):
            return subprocess.Popen([sys.executable, str(child), str(CORE), kie.url]
                                    + list(args), env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)

        rng = random.Random(9)
        for _ in range(20):
            proc = start_engine()
            assert proc.stdout.readline().strip() == "started"
            time.sleep(rng.uniform(0.01, 0.30))
            proc.kill()
            proc.wait(timeout=20)
        out, err = start_engine().communicate(timeout=120)
        assert json.loads(out.strip().splitlines()[-1]) is not None   # the last engine ran

        state = state_of(run_dir)
        assert state["next"] == "Everything is done. Your video is ready."
        assert all(i["status"] == "done" for i in state["items"])
        for item in state["items"]:
            if item["kind"] not in PAID:
                continue
            accepted = kie.accepted('"item": "%s"' % item["id"])
            # One job is ever noted in this run. A second accepted send is allowed only as the
            # one risky case, marked possible_double_send, and never more than one extra.
            assert accepted >= 1 and len(item["jobs"]) == 1, (item["id"], item["jobs"], accepted)
            assert accepted <= 2, (item["id"], accepted)
            if accepted == 2:
                assert item.get("possible_double_send") is True, item["id"]
            if item.get("possible_double_send"):
                assert accepted in (1, 2), (item["id"], accepted)
            else:
                assert accepted == 1, (item["id"], accepted)
        assert json.loads((root / "open-runs.json").read_text()) == []

    # resume --all, ten times at the same moment: one engine runs and each item is sent once
    run_all = root / "at-once"
    planner.plan(run_all, TV)
    with FakeKie(seconds=0.08) as kie:
        real_workers = ledger._workers
        ledger._workers = lambda: [_send_everything(kie)]
        gate, results = threading.Barrier(10), [None] * 10
        try:
            def resume(i):
                gate.wait()
                results[i] = factory.cmd_resume(argparse.Namespace(all=True, run_dir=None))

            threads = [threading.Thread(target=resume, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(120)
        finally:
            ledger._workers = real_workers
        ran = [r for r in results if r["data"].get("ran")]
        assert len(ran) == 1, [r["reason_code"] for r in results]
        assert all(r["outcome"] == "ok" for r in results)
        assert sorted(r["reason_code"] for r in results) == \
            ["engine-already-running"] * 9 + ["resumed"]
        state = state_of(run_all)
        assert state["next"] == "Everything is done. Your video is ready."
        for item in state["items"]:
            if item["kind"] in PAID:
                assert kie.accepted('"item": "%s"' % item["id"]) == 1, item["id"]
                assert not item.get("possible_double_send")
            assert item["status"] == "done"


def _send_everything(kie):
    """A worker part that sends every ready paid item to the fake KIE and lands it when done."""
    def call(path, body=None):
        return json.loads(ask(kie.url + path, body)[1])

    def work(run):
        busy = False
        for name, item in list(run.items.items()):
            kind, status = item["kind"], item["status"]
            if kind in ledger.KIE_KINDS:
                if status == "retry":
                    run.move(name, "ready")
                    status = "ready"
                if status == "ready":
                    run.send(name, lambda n=name: (call("/api/v1/jobs/createTask", {
                        "model": "fake", "input": {"item": n}}).get("data") or {}).get("taskId"))
                    busy = True
                elif status == "sent":
                    for job in item["jobs"]:
                        got = call("/api/v1/jobs/recordInfo?taskId=" + job["task_id"])
                        if (got.get("data") or {}).get("state") == "success":
                            run.land(name, file="/made/" + name)
                            break
                    busy = True
            elif kind == "text" and status in ("todo", "writing", "retry"):
                if status in ("todo", "retry") and not run.can_start(item):
                    continue
                if status in ("todo", "retry"):
                    run.move(name, "writing")
                run.land(name)
                busy = True
            elif status in ("ready", "retry"):
                if status == "retry":
                    run.move(name, "ready")
                run.land(name)
                busy = True
        return busy
    return work


# ── R-LG-4: one engine at a time ────────────────────────────────────────────

def test_r_lg_4_a_second_engine_exits_at_once(root):
    run_dir = root / "r1"
    planner.plan(run_dir, TV)
    holding, let_go = threading.Event(), threading.Event()

    def slow(run):
        holding.set()
        let_go.wait(30)
        return False

    real_workers = ledger._workers
    ledger._workers = lambda: [slow]
    first = threading.Thread(target=ledger.engine)
    try:
        first.start()
        assert holding.wait(10)
        assert (root / "engine.lock").is_file()
        before = len(lines_of(run_dir))
        started = time.monotonic()
        assert ledger.engine() is None                                  # exits at once
        assert time.monotonic() - started < 1
        assert len(lines_of(run_dir)) == before                         # changed nothing
        ran = subprocess.run([sys.executable, str(FACTORY), "resume", "--all"], cwd=str(SKILL),
                             capture_output=True, text=True, timeout=60)
        env = json.loads(ran.stdout)
        assert ran.returncode == 0 and env["reason_code"] == "engine-already-running"
        assert env["data"]["ran"] is False
    finally:
        let_go.set()
        first.join(30)
        ledger._workers = real_workers
    assert not first.is_alive()


# ── R-LG-3: factory.py resume --run-dir R, and --all ────────────────────────

def test_r_lg_3_resume_carries_on_and_is_safe_to_run_any_number_of_times(root):
    def factory(*args):
        ran = subprocess.run([sys.executable, str(FACTORY)] + list(args), cwd=str(SKILL),
                             capture_output=True, text=True, timeout=60)
        return ran.returncode, json.loads(ran.stdout)

    one, two = root / "one", root / "two"
    run1 = planner.plan(one, TV)
    planner.plan(two, TV)
    for name in ("bible", "script-01"):
        run1.move(name, "writing")
        run1.land(name)
    assert items_of(one)["check-bible"]["status"] == "todo"            # nothing has looked yet

    code, env = factory("resume", "--run-dir", str(one))
    assert (code, env["command"], env["outcome"], env["data"]["ran"]) == (0, "resume", "ok", True)
    assert env["data"]["runs"][0]["run"] == "one"
    assert env["next_action"] == "0 of %d parts done. Nothing is needed from you right now." % (
        state_of(one)["total"])
    assert items_of(one)["check-bible"]["status"] == "ready"           # carried on
    assert items_of(one)["check-script-01"]["status"] == "ready"
    assert items_of(one)["check-bible"]["note"] == "A look at: " + items_of(one)["bible"]["note"]

    settled = (one / "ledger.jsonl").read_bytes(), (one / "STATE.json").read_bytes()
    for _ in range(3):
        code, env = factory("resume", "--run-dir", str(one))
        assert (code, env["outcome"], env["data"]["ran"]) == (0, "ok", True)
    assert ((one / "ledger.jsonl").read_bytes(), (one / "STATE.json").read_bytes()) == settled

    code, env = factory("resume", "--all")
    assert (code, env["outcome"]) == (0, "ok")
    assert sorted(r["run"] for r in env["data"]["runs"]) == ["one", "two"]
    assert items_of(two)["bible"]["status"] == "todo" and len(state_of(two)["items"]) > 0

    code, env = factory("resume", "--run-dir", str(root / "no-such-run"))
    assert (code, env["outcome"], env["reason_code"]) == (4, "rejected", "no-ledger")
    code, env = factory("resume")
    assert (code, env["reason_code"]) == (4, "resume-needs-one-run-or-all")
    code, env = factory("resume", "--run-dir", str(one), "--all")
    assert (code, env["reason_code"]) == (4, "resume-needs-one-run-or-all")


# ── R-ENG-4: one file tells the whole story ─────────────────────────────────

def test_r_eng_4_state_next_line_at_five_planted_points(root):
    run_dir = root / "r1"
    run = planner.plan(run_dir, MUSIC)
    land_text(run, "bible", "lyrics-01", "lyrics-02", "lyrics-03", "reference-plan")

    def check(expected):
        state = state_of(run_dir)
        assert state["next"] == expected and ledger.next_line(state) == expected
        assert {i["id"]: i["status"] for i in state["items"]} == \
            {k: v["status"] for k, v in run.items.items()}
        return state

    # 1. waiting on a song choice
    run.decision("song-choice", kind="approval", ask="Three songs. Which one?", status="open")
    check("We are waiting for your answer: Three songs. Which one?")
    # 2. waiting on money
    run.decision("song-choice", status="answered", answer="1")
    run.decision("money-01", kind="money",
                 ask="This needs about $4 more than your limit. OK?", status="open")
    check("We are waiting for your answer: This needs about $4 more than your limit. OK?")
    # 3. credits at zero
    run.decision("money-01", status="answered", answer="Yes")
    run.decision("problem-credits", kind="problem",
                 ask="The video maker account is out of credits.", status="open")
    check("The video maker account is out of credits. When that is fixed, your video picks "
          "up right where it stopped.")
    # 4. a clip on the ladder
    run.decision("problem-credits", status="closed")
    for to in ("ready", "sending"):
        run.move("clip-01", to)
    run.move("clip-01", "sent", job={"task_id": "t-1", "twin": False, "sent_at": 0})
    run.move("clip-01", "landed", "check_failed", "retry")
    check("One part of your video did not come out right. We are making that part again a "
          "different way. The rest of your video is safe.")
    # 5. everything done
    for name in list(run.items):
        finish(run, name)
    state = check("Everything is done. Your video is ready.")
    assert state["done"] == state["total"] == 44                       # free parts are not counted
    assert all(i["status"] == "done" for i in state["items"])


def finish(run, name):
    """Walk one item to done by the table's own moves, planting a task id where one is needed."""
    while run.items[name]["status"] != "done":
        item, status = run.items[name], run.items[name]["status"]
        if status == "todo":
            run.move(name, "writing")
        elif status in ("writing", "retry", "waiting_client"):
            run.move(name, "ready")
        elif status == "ready":
            if item["kind"] in ledger.KIE_KINDS:
                run.move(name, "sending")
                run.move(name, "sent", job={"task_id": "p-" + name, "twin": False, "sent_at": 0})
            else:
                run.move(name, "sending", "sent")
        elif status == "sent":
            run.move(name, "landed")
        elif status == "landed":
            run.move(name, "checked", "done")
        elif status == "checked":
            run.move(name, "done")
        elif status == "check_failed":
            run.move(name, "retry")
        else:
            raise AssertionError((name, status))


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
