#!/usr/bin/env python3
"""U11: writer roads from one data file (scripts/core/engine/roads.py).

Covers R-ROAD-1, R-PW-4, R-INT-9 and R-RUN-1.
Free: roads are tested against FakeWriter and FakeKie on this computer; no key, model call,
KIE job or spend leaves the machine. Every check runs on a clean install: a fresh scratch
folder holding a copy of the skill taken from the branch under test, a scratch home folder,
and fresh run folders.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u11.py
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
import copy
import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine import ledger, meter, planner, roads, writers              # noqa: E402
from engine.testing.fake_kie import FakeKie                            # noqa: E402
from engine.testing.fake_writer import FakeWriter                      # noqa: E402

GB = 1024 ** 3
TV = {"video": "tv", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
      "characters": 1, "places": 1, "products": 0, "see": [], "music": False}
ROAD_ENV = ("DS_PROFILE", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY",
            "DS_ROAD_ROUTER_URL", "DS_ROAD_OPENROUTER_URL", "DS_ROAD_DEEPSEEK_URL",
            "DS_WRITER_OTHER_URL", "DS_WRITER_OTHER_MODEL", "DS_WRITER_OTHER_CHECKER",
            "DS_WRITER_OTHER_API_KEY")


@pytest.fixture
def lane(tmp_path, monkeypatch):
    """A scratch profile and a pretend computer with plenty of room."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setattr(writers, "_POOLS", {})
    for name in ROAD_ENV:
        monkeypatch.delenv(name, raising=False)
    box = meter.Meter(memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0,
                      files=lambda: 4096, disk=lambda folder: 10 ** 12)
    monkeypatch.setattr(meter, "METER", box)
    return tmp_path


def text_items(names):
    rows = []
    for name in names:
        rows.append({"id": name, "kind": "text", "note": "Write " + name, "waits_for": []})
        rows.append({"id": "check-" + name, "kind": "check", "checks": name,
                     "waits_for": [name], "counted": False, "note": "A look at " + name})
    return rows


def lines_of(run_dir):
    return [json.loads(x) for x in (Path(run_dir) / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines() if x]


def ended(limit=60):
    until = time.monotonic() + limit

    def guard(run):
        assert time.monotonic() < until, "the run never ended"
        return False
    return guard


def drive(monkeypatch, parts):
    monkeypatch.setattr(ledger, "_workers", lambda: list(parts))
    told = ledger.engine(time.time, lambda s: time.sleep(0.003))
    assert told is not None
    return told


def model_row(name, room=64000):
    return {"id": name, "context_length": 1000000, "max_output_tokens": room}


# ── U11-A1  R-ROAD-1: the order comes from one data file ────────────────────

def test_u11_a1_r_road_1_the_order_and_start_models_come_from_the_data_file():
    data = roads.load()
    assert data["profiles"]["claude-nine"]["order"] == ["9router", "session"]
    assert data["profiles"]["openclaw"]["order"] == [
        "openrouter", "deepseek-direct", "other-writing-model", "session"]
    assert data["profiles"]["plain-claude-code"]["order"] == ["session"]

    router = data["roads"]["9router"]
    assert router["url"] == "http://127.0.0.1:20128/v1"
    assert router["writer"] == "ds/deepseek-flash"
    assert router["checker"] == "openrouter/z-ai/glm-5.3"
    openrouter = data["roads"]["openrouter"]
    assert openrouter["writer"] == "deepseek/deepseek-v4.1-flash-1214"
    assert openrouter["checker"] == "z-ai/glm-5.3"
    assert openrouter["key_env"] == "OPENROUTER_API_KEY"
    # step 1: each start model carries what was read, with its link; unstated facts stay null
    for road_id, model in (("9router", "ds/deepseek-flash"),
                           ("9router", "openrouter/z-ai/glm-5.3"),
                           ("openrouter", "deepseek/deepseek-v4.1-flash-1214"),
                           ("openrouter", "z-ai/glm-5.3"),
                           ("deepseek-direct", "deepseek-flash")):
        facts = data["roads"][road_id]["facts"]["models"][model]
        assert {"context_size", "output_room", "price_per_million_tokens",
                "source", "read"} <= set(facts), (road_id, model)
        assert facts["source"].startswith(("http://", "https://"))
    flash = data["roads"]["openrouter"]["facts"]["models"][
        "deepseek/deepseek-v4.1-flash-1214"]
    assert flash["price_per_million_tokens"]["input_usd_min"] == 0.02
    assert flash["price_per_million_tokens"]["output_usd_max"] == 3.65
    assert data["roads"]["deepseek-direct"]["writer"] == "deepseek-flash"
    assert data["roads"]["deepseek-direct"]["facts"]["rate_limits"][
        "calls_at_once_per_account"] == {"deepseek-flash": 2500}

    assert data["tip"]["text"] == (
        "Adding OpenRouter makes the writing much faster. "
        "Your video will still be made without it.")
    assert data["tip"]["show_me_how"] == "Show me how"
    parts = data["session_wait_parts"]
    assert " ".join(parts[k] for k in ("what_went_wrong", "what_to_do",
                                       "getting_back_on_track")) == data["session_wait_line"]


def test_u11_a1_r_road_1_first_answering_road_wins_and_swapping_data_changes_it(lane):
    data = roads.load()
    with FakeWriter(seconds=0) as first, FakeWriter(seconds=0) as second:
        first.models = [model_row("deepseek/deepseek-v4.1-flash-1214"),
                        model_row("z-ai/glm-5.3", 48000)]
        second.models = [model_row("deepseek-flash"), model_row("deepseek-v4.1-flash", 48000)]
        env = {"OPENROUTER_API_KEY": "fake", "DEEPSEEK_API_KEY": "fake",
               "DS_ROAD_OPENROUTER_URL": first.url + "/v1",
               "DS_ROAD_DEEPSEEK_URL": second.url + "/v1"}
        chosen = roads.choose(profile="openclaw", data=data, env=env)
        assert chosen["road"] == "openrouter" and chosen["url"] == first.url + "/v1"
        assert chosen["writer_model"] == "deepseek/deepseek-v4.1-flash-1214"
        assert chosen["checker_model"] == "z-ai/glm-5.3"
        assert chosen["checker_same_model"] is False and chosen["tip_due"] is False
        # one tiny call to the writer and one to the checker, before the run starts
        tiny = [(call["model"], call["body"]["messages"][-1]["content"])
                for call in first.calls]
        assert [model for model, _ in tiny[:2]] == [
            "deepseek/deepseek-v4.1-flash-1214", "z-ai/glm-5.3"]
        assert all(prompt.startswith("Road test") for _, prompt in tiny[:2])
        assert second.calls == []

        # flipping two entries in the profile order changes the chosen road; no code change
        swapped = copy.deepcopy(data)
        swapped["profiles"]["openclaw"]["order"] = [
            "deepseek-direct", "openrouter", "other-writing-model", "session"]
        chosen = roads.choose(profile="openclaw", data=swapped, env=env)
        assert chosen["road"] == "deepseek-direct" and chosen["url"] == second.url + "/v1"
        assert chosen["writer_model"] == "deepseek-flash"
        assert chosen["checker_model"] == "deepseek-v4.1-flash"
        assert chosen["checker_same_model"] is False


def test_u11_a1_r_road_1_a_silent_road_is_passed_over_for_the_next_one(lane):
    data = roads.load()
    with FakeWriter(seconds=0) as first, FakeWriter(seconds=0) as second:
        first.models = [model_row("deepseek/deepseek-v4.1-flash-1214"),
                        model_row("z-ai/glm-5.3", 48000)]
        first.on("Road test", busy=True, times=1)           # tiny call gets 429
        second.models = [model_row("deepseek-flash"), model_row("deepseek-v4.1-flash", 48000)]
        env = {"OPENROUTER_API_KEY": "fake", "DEEPSEEK_API_KEY": "fake",
               "DS_ROAD_OPENROUTER_URL": first.url + "/v1",
               "DS_ROAD_DEEPSEEK_URL": second.url + "/v1"}
        chosen = roads.choose(profile="openclaw", data=data, env=env)
        assert chosen["road"] == "deepseek-direct"
        attempts = chosen["attempts"]
        assert attempts[0]["road"] == "openrouter" and attempts[0]["answered"] is False
        assert attempts[1]["road"] == "deepseek-direct" and attempts[1]["answered"] is True
        assert first.calls and "Road test" in first.calls[0]["body"]["messages"][-1]["content"]


def test_u11_a1_r_road_1_session_road_waits_closed_then_finishes_when_session_opens(
        lane, monkeypatch):
    # every direct road removed on a scratch OpenClaw profile: no keys, no other model
    monkeypatch.setenv("DS_PROFILE", "openclaw")
    data = roads.load()
    line = data["session_wait_line"]
    assert roads.choose(profile="plain-claude-code", data=data, env={})["session"] is True
    run_dir = (lane / "openclaw" / "drama-runs" / "session-run").resolve()
    run = ledger.start(run_dir, {"video": "music"}, text_items(["bible", "lyrics-01"]))
    chosen = roads.prepare(run)
    assert chosen["session"] is True and chosen["road"] == "session"
    assert chosen["writer_model"] == "session"
    assert [a["road"] for a in chosen["attempts"]] == [
        "openrouter", "deepseek-direct", "other-writing-model", "session"]
    assert all(a.get("skipped") for a in chosen["attempts"][:3])
    assert roads.waiting_line(run.folder) == line
    assert roads.progress_line(run.folder) == line

    # fake session closed: the run waits, the progress line is the three-part line, no error
    assert run.beat([roads.work]) is False
    assert run.items["bible"]["status"] == "todo" and run.decisions == {}
    assert roads.waiting_line(run.folder) == line
    waits = [line_ for line_ in lines_of(run_dir) if line_["event"] == "road-wait"]
    assert len(waits) == 1 and waits[0]["line"] == line
    assert waits[0]["parts"] == data["session_wait_parts"]
    assert not any(line_.get("error") for line_ in lines_of(run_dir))
    assert (run_dir / "run.lock.json").is_file()

    # fake session opens: helpers write the answers; every item finishes
    (run_dir / "session").mkdir(exist_ok=True)
    (run_dir / "session" / "open.json").write_text('{"open": true}', encoding="utf-8")
    assert roads.waiting_line(run.folder) is None
    seen_jobs = set()

    def fake_session(book):
        if not (book.folder / "session" / "open.json").exists():
            return False
        jobs, answers = book.folder / "session" / "jobs", book.folder / "session" / "answers"
        made = False
        if jobs.is_dir():
            for job in sorted(jobs.glob("*.json")):
                seen_jobs.add(job.name)
                answer = answers / (job.stem + ".json")
                if answer.exists():
                    continue
                answers.mkdir(parents=True, exist_ok=True)
                doc = json.loads(job.read_text(encoding="utf-8"))
                ledger._replace(answer, json.dumps({
                    "text": "Session words for %s, written by the chat." % doc["id"],
                    "writer_model": "chat-helper-a", "checker_model": "chat-helper-b"}))
                made = True
        return made

    told = drive(monkeypatch, [roads.work, fake_session, ended()])
    assert "error" not in told[str(run_dir)], told
    end = ledger.Ledger(run_dir)
    assert end.finished()
    assert seen_jobs == {"bible.json", "lyrics-01.json"}       # written together, one go
    for name in ("bible", "lyrics-01"):
        item = end.items[name]
        assert item["status"] == "done" and Path(item["file"]).is_file()
        assert item["writer_model"] == "chat-helper-a"
        assert item["checker_model"] == "chat-helper-b"
    assert end.decisions == {}
    assert not any(line_.get("error") for line_ in lines_of(run_dir))
    assert roads.waiting_line(run.folder) is None
    assert roads.lock_for(run_dir)["session"] is True


def test_u11_a1_r_road_1_missing_openrouter_key_uses_next_road_and_tips_once(lane, monkeypatch):
    data = roads.load()
    tip_text = data["tip"]["text"]
    with FakeWriter(seconds=0) as deep:
        deep.models = [model_row("deepseek-flash"), model_row("deepseek-v4.1-flash", 48000)]
        monkeypatch.setenv("DS_PROFILE", "openclaw")
        monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
        monkeypatch.setenv("DS_ROAD_DEEPSEEK_URL", deep.url + "/v1")
        runs = []
        for number in (1, 2):
            folder = (lane / "openclaw" / "drama-runs" / ("tip-run-%d" % number)).resolve()
            run = ledger.start(folder, {"video": "music"},
                               [{"id": "bible", "kind": "text", "note": "story",
                                 "waits_for": []}])
            chosen = roads.prepare(run)
            assert chosen["road"] == "deepseek-direct"
            assert chosen["writer_model"] == "deepseek-flash"
            assert chosen["checker_model"] == "deepseek-v4.1-flash"
            assert chosen["tip_due"] is True and chosen["tip"] == tip_text
            runs.append((run, chosen))
        assert runs[0][1]["tip_shown"] is True and runs[1][1]["tip_shown"] is False
        tips = [line_ for run, _ in runs for line_ in lines_of(run.folder)
                if line_["event"] == "tip"]
        assert len(tips) == 1
        assert tips[0]["text"] == tip_text and tips[0]["show_me_how"] == "Show me how"
        attempts = runs[0][1]["attempts"]
        assert attempts[0]["road"] == "openrouter" and attempts[0].get("missing_key") is True
        assert runs[0][0].decisions == {}
        assert not any(line_.get("error") for run, _ in runs for line_ in lines_of(run.folder))
        assert (lane / "openclaw" / "drama-runs" / "tips.json").is_file()


# ── U11-A2  R-PW-4: the writer and the checker are never the same model ─────

def test_u11_a2_r_pw_4_same_model_for_both_picks_a_different_checker(lane, monkeypatch):
    data = copy.deepcopy(roads.load())
    road = data["roads"]["openrouter"]
    road["writer"] = road["checker"] = "fake-writer"
    road["writer_models"] = ["fake-writer"]
    road["checker_models"] = ["fake-writer"]
    with FakeWriter(seconds=0) as writer:
        env = {"OPENROUTER_API_KEY": "fake", "DS_ROAD_OPENROUTER_URL": writer.url + "/v1"}
        chosen = roads.choose(profile="openclaw", data=data, env=env)
        assert chosen["writer_model"] == "fake-writer"
        assert chosen["checker_model"] == "fake-checker"
        assert chosen["checker_same_model"] is False and chosen["checker"] == "fake-checker"
        tiny = [(call["model"], call["body"]["messages"][-1]["content"])
                for call in writer.calls]
        assert [model for model, _ in tiny[:2]] == ["fake-writer", "fake-checker"]
        assert all(prompt.startswith("Road test") for _, prompt in tiny[:2])

        monkeypatch.setenv("OPENROUTER_API_KEY", "fake")
        monkeypatch.setenv("DS_ROAD_OPENROUTER_URL", writer.url + "/v1")
        folder = (lane / "openclaw" / "drama-runs" / "pw4-different").resolve()
        run = ledger.start(folder, {"profile": "openclaw"}, text_items(["bible"]))
        roads.prepare(run, data=data)
        told = drive(monkeypatch, [meter.work, roads.work, writers.work, ended()])
        assert "error" not in told[str(folder)], told
        end = ledger.Ledger(folder)
        assert end.finished()
        writes = [call["model"] for call in writer.calls
                  if call["body"]["messages"][-1]["content"].startswith("WRITE ")]
        checks = [call["model"] for call in writer.calls
                  if call["body"]["messages"][-1]["content"].startswith("CHECK ")]
        assert writes == ["fake-writer"] and checks == ["fake-checker"]
        lock = roads.lock_for(folder)
        assert lock["writer_model"] == "fake-writer"
        assert lock["checker_model"] == "fake-checker"
        assert lock["checker_same_model"] is False


def test_u11_a2_r_pw_4_one_model_profile_finishes_and_marks_checker_same_model(
        lane, monkeypatch):
    data = copy.deepcopy(roads.load())
    road = data["roads"]["openrouter"]
    road["writer"] = road["checker"] = "only-one"
    road["writer_models"] = ["only-one"]
    road["checker_models"] = ["only-one"]
    with FakeWriter(seconds=0) as writer:
        writer.models = [model_row("only-one", 32000)]
        monkeypatch.setenv("OPENROUTER_API_KEY", "fake")
        monkeypatch.setenv("DS_ROAD_OPENROUTER_URL", writer.url + "/v1")
        folder = (lane / "openclaw" / "drama-runs" / "pw4-one").resolve()
        run = ledger.start(folder, {"profile": "openclaw"}, text_items(["bible"]))
        chosen = roads.prepare(run, data=data)
        assert chosen["checker_same_model"] is True
        assert chosen["checker"] == "same model"
        assert chosen["writer_model"] == chosen["checker_model"] == "only-one"
        lock = roads.lock_for(folder)
        assert lock["checker"] == "same model" and lock["checker_same_model"] is True
        marks = [line_ for line_ in lines_of(folder) if line_["event"] == "checker"]
        assert len(marks) == 1 and marks[0]["checker"] == "same model"
        report = [json.loads(line_) for line_ in
                  (folder / "operator-report.jsonl").read_text(encoding="utf-8").splitlines()
                  if line_]
        assert report and report[-1]["kind"] == "checker-same-model"
        assert report[-1]["checker"] == "same model"
        assert "same model" in report[-1]["text"]

        told = drive(monkeypatch, [meter.work, roads.work, writers.work, ended()])
        assert "error" not in told[str(folder)], told
        end = ledger.Ledger(folder)
        assert end.finished()
        writes = [call for call in writer.calls
                  if call["body"]["messages"][-1]["content"].startswith("WRITE ")]
        checks = [call for call in writer.calls
                  if call["body"]["messages"][-1]["content"].startswith("CHECK ")]
        assert [call["model"] for call in writes] == ["only-one"]
        assert [call["model"] for call in checks] == ["only-one"]
        assert "Checklist:" in checks[0]["body"]["messages"][-1]["content"]
        assert end.items["bible"]["writer_model"] == "only-one"
        assert end.items["bible"]["checker_model"] == "only-one"
        assert end.decisions == {}


# ── U11-A3  R-INT-9: picked from what the computer has, not a question ──────

def test_u11_a3_r_int_9_openrouter_removed_on_both_profiles_starts_and_tips_once(
        lane, monkeypatch):
    data = roads.load()
    # claude-nine: the router has another model (no OpenRouter model); the run starts on it
    with FakeWriter(seconds=0) as router:
        router.models = [model_row("ds/deepseek-flash"), model_row("deepseek-chain", 48000)]
        monkeypatch.setenv("DS_PROFILE", "claude-nine")
        monkeypatch.setenv("DS_ROAD_ROUTER_URL", router.url + "/v1")
        folder = (lane / "openclaw" / "drama-runs" / "nine-no-router-check").resolve()
        run = ledger.start(folder, {"video": "music"}, text_items(["bible"]))
        chosen = roads.prepare(run)
        assert chosen["road"] == "9router"
        assert chosen["writer_model"] == "ds/deepseek-flash"
        assert chosen["checker_model"] == "deepseek-chain"
        assert chosen["checker_same_model"] is False
        assert chosen["tip_due"] is False
        assert not [line_ for line_ in lines_of(folder) if line_["event"] == "tip"]
        told = drive(monkeypatch, [meter.work, roads.work, writers.work, ended()])
        assert "error" not in told[str(folder)], told
        end = ledger.Ledger(folder)
        assert end.finished() and end.decisions == {}
        assert not any(line_.get("error") for line_ in lines_of(folder))

    # openclaw: no OpenRouter key; DeepSeek Direct is on the box; tip shows once
    with FakeWriter(seconds=0) as deep:
        deep.models = [model_row("deepseek-flash"), model_row("deepseek-v4.1-flash", 48000)]
        monkeypatch.delenv("DS_ROAD_ROUTER_URL", raising=False)
        monkeypatch.setenv("DS_PROFILE", "openclaw")
        monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")
        monkeypatch.setenv("DS_ROAD_DEEPSEEK_URL", deep.url + "/v1")
        runs = []
        for number in (1, 2):
            folder = (lane / "openclaw" / "drama-runs" / ("oc-%d" % number)).resolve()
            run = ledger.start(folder, {"video": "music"}, text_items(["bible"]))
            chosen = roads.prepare(run)
            assert chosen["road"] == "deepseek-direct"
            assert chosen["writer_model"] == "deepseek-flash"
            assert chosen["checker_model"] == "deepseek-v4.1-flash"
            assert chosen["tip_due"] is True
            runs.append((run, folder))
        tips = []
        tells = []
        for number, (run, folder) in enumerate(runs, 1):
            tips += [line_ for line_ in lines_of(folder) if line_["event"] == "tip"]
            if number == 1:
                told = drive(monkeypatch, [meter.work, roads.work, writers.work, ended()])
                assert "error" not in told[str(folder)], told
                end = ledger.Ledger(folder)
                assert end.finished() and end.decisions == {}
                tells.append(told)
            assert not any(line_.get("error") for line_ in lines_of(folder))
        assert len(tips) == 1
        assert tips[0]["text"] == data["tip"]["text"]
        assert tips[0]["show_me_how"] == "Show me how"


# ── U11-A4  R-RUN-1: same engine in both ────────────────────────────────────

def _full_workers(kie):
    def kie_work(book):
        busy = False
        for name in sorted(book.items):
            item = book.items[name]
            if item["kind"] not in ("picture", "clip"):
                continue
            if item["status"] == "ready":
                got = kie._create({"model": "fake/m", "input": {"prompt": "[%s]" % name}})
                task = (got.get("data") or {}).get("taskId")
                book.send(name, lambda t=task: t)
                busy = True
            elif item["status"] == "sent":
                busy = True
                job = item["jobs"][-1]
                info = kie._info(job["task_id"])
                if (info.get("data") or {}).get("state") == "success":
                    path = book.folder / "made" / name / (job["task_id"] + "_0.bin")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(kie.jobs[job["task_id"]]["data"])
                    book.land(name, file=str(path), cost=1.0)
        return busy

    def check_work(book):
        busy = False
        for name, item in list(book.items.items()):
            if item["kind"] != "check" or item["status"] != "ready":
                continue
            target = book.items.get(item.get("checks"))
            if (target is not None and target["kind"] in ("picture", "clip")
                    and target["status"] in ("landed", "checked", "done")):
                book.land(name, look={"pass": True, "eyes": "none", "measured": {}})
                busy = True
        return busy

    def cut_work(book):
        busy = False
        for name, item in list(book.items.items()):
            if item["kind"] != "cut" or item["status"] != "ready":
                continue
            path = book.folder / "made" / ("cut-" + name + ".bin")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("cut:%s" % name).encode("utf-8"))
            book.land(name, file=str(path))
            busy = True
        return busy

    def join_work(book):
        item = book.items.get("join")
        if item is None or item["status"] != "ready":
            return False
        pieces = []
        for name in sorted(book.items):
            if name == "join":
                continue
            other = book.items[name]
            if other.get("file"):
                try:
                    pieces.append(name.encode("utf-8") + b"="
                                  + Path(other["file"]).read_bytes())
                except OSError:
                    pass
        final = book.folder / "final.mp4"
        final.write_bytes(b"\n".join(pieces))
        book.land("join", file=str(final))
        return True

    return [kie_work, check_work, cut_work, join_work]


def test_u11_a4_r_run_1_same_fake_order_same_plan_and_final_checksum(lane, monkeypatch):
    order, items = copy.deepcopy(TV), planner.items(copy.deepcopy(TV))

    def one(profile, writer, env_set, name):
        for env_name in ROAD_ENV:
            monkeypatch.delenv(env_name, raising=False)
        monkeypatch.setenv("DS_PROFILE", profile)
        for key, value in env_set.items():
            monkeypatch.setenv(key, value)
        folder = (lane / name / "drama-runs" / "run").resolve()
        run = ledger.start(folder, copy.deepcopy(order), copy.deepcopy(items))
        kie = FakeKie(seconds=0)
        parts = [meter.work, roads.work, writers.work] + _full_workers(kie) + [ended()]
        told = drive(monkeypatch, parts)
        assert "error" not in told[str(folder)], told
        end = ledger.Ledger(folder)
        assert end.finished(), [(k, v["status"]) for k, v in end.items.items()
                                if v["status"] != "done"]
        plan = json.loads((folder / "ledger.jsonl").read_text(
            encoding="utf-8").splitlines()[0])
        final = folder / "final.mp4"
        assert final.is_file()
        return {"plan": (plan["order"], plan["items"]),
                "checksum": hashlib.sha256(final.read_bytes()).hexdigest(),
                "lock": roads.lock_for(folder),
                "state": json.loads((folder / "STATE.json").read_text(encoding="utf-8"))}

    with FakeWriter(seconds=0) as nine, FakeWriter(seconds=0) as openclaw, \
            FakeWriter(seconds=0) as deep:
        nine.models = [model_row("ds/deepseek-flash"),
                       model_row("openrouter/z-ai/glm-5.3", 48000)]
        openclaw.models = [model_row("deepseek/deepseek-v4.1-flash-1214"),
                           model_row("z-ai/glm-5.3", 48000)]
        deep.models = [model_row("deepseek-flash"), model_row("deepseek-v4.1-flash", 48000)]
        got = [
            one("claude-nine", nine, {"DS_ROAD_ROUTER_URL": nine.url + "/v1"}, "nine"),
            one("openclaw", openclaw, {"OPENROUTER_API_KEY": "fake",
                                       "DS_ROAD_OPENROUTER_URL": openclaw.url + "/v1"},
                "openclaw"),
            one("openclaw", deep, {"DEEPSEEK_API_KEY": "fake",
                                   "DS_ROAD_DEEPSEEK_URL": deep.url + "/v1"}, "no-openrouter"),
        ]

    assert got[0]["plan"] == got[1]["plan"] == got[2]["plan"]          # same plan
    assert got[0]["checksum"] == got[1]["checksum"] == got[2]["checksum"]  # same final file
    assert [row["lock"]["profile"] for row in got] == [
        "claude-nine", "openclaw", "openclaw"]
    assert [row["lock"]["road"] for row in got] == [
        "9router", "openrouter", "deepseek-direct"]
    assert [row["lock"]["writer_model"] for row in got] == [
        "ds/deepseek-flash", "deepseek/deepseek-v4.1-flash-1214", "deepseek-flash"]
    assert [row["lock"]["checker_model"] for row in got] == [
        "openrouter/z-ai/glm-5.3", "z-ai/glm-5.3", "deepseek-v4.1-flash"]
    for row in got:
        assert row["state"]["next"] == "Everything is done. Your video is ready."
        assert len(row["checksum"]) == 64


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
