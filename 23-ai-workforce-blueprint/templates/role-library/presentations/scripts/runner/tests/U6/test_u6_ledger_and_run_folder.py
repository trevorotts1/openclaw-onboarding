"""U6: the ledger and the run folder. Real processes, real hard kills, a fake picture service, no network."""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import TimeoutError as NotYet
from datetime import datetime, timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]
from mini_runner import FakeKie  # noqa: E402
from runner import ledger as ledger_module  # noqa: E402
from runner.ledger import EVENTS, STATE_AFTER, UNIT_STATES, AlreadyPaid, read_lines  # noqa: E402
from runner.run_folder import RUN_STATES, RunBusy, RunFolder  # noqa: E402

DECK = "deck"
PIC = "picture/slide-002"
RUNNERS = []


class Run:
    """One run on disk, with its own fake picture service and its own 'repo' rule file."""

    def __init__(self, root, **plan):
        self.kie = FakeKie(root / "kie")
        self.kie.root.mkdir()
        self.repo_rules = root / "rules.json"
        self.repo_rules.write_text("old rules")
        self.outline = {"slides": 3, "render_s": 0.05, "width": 8, "lookup": False, "kie": str(self.kie.root), **plan}
        (root / "outline.json").write_text(json.dumps(self.outline))
        self.path = root / "run"
        RunFolder.create(self.path, run="run-1", title="My talk", asked=[DECK],
                         pin={"rules.json": self.repo_rules, "outline.json": root / "outline.json"})

    def argv(self):
        return [sys.executable, str(HERE / "mini_runner.py"), str(self.path)]

    def start(self):
        """A brand-new process: empty environment, another folder, and nothing but the run folder's path."""
        RUNNERS.append(subprocess.Popen(self.argv(), env={}, cwd="/", stderr=subprocess.PIPE, text=True))
        return RUNNERS[-1]

    def finish(self):
        runner = self.start()
        _, err = runner.communicate(timeout=60)
        assert runner.returncode == 0, err
        assert self.state() == "done"

    def lines(self, event=None, unit=None):
        return [line for line in read_lines(self.path / "ledger.jsonl")
                if event in (None, line["event"]) and unit in (None, line.get("unit"))]

    def state(self):
        return json.loads((self.path / "RUN.json").read_text())["state"]

    def units(self):
        return json.loads((self.path / "units.json").read_text())["units"]


def wait_for(check, seconds=20):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.01)


def killed(runner):
    runner.communicate(timeout=60)
    return runner.returncode == -signal.SIGKILL


@pytest.fixture(autouse=True)
def no_runner_left_behind():
    yield
    while RUNNERS:
        with RUNNERS.pop() as runner:
            runner.kill()


@pytest.fixture
def folder(tmp_path):
    with RunFolder(Run(tmp_path).path) as opened:
        yield opened


# --- the acceptance rows ---------------------------------------------------------------------------------------------


def test_at5_killed_after_the_id_is_saved_the_same_task_is_polled(tmp_path):
    run = Run(tmp_path)
    (run.kie.root / "die-after-id").write_text(PIC)
    assert killed(run.start())
    [saved] = run.lines("submitted", PIC)
    looks = len(run.kie.calls("look", PIC))
    assert len(run.kie.calls("start", PIC)) == 1 and not run.lines("done", PIC)

    run.finish()

    assert len(run.kie.calls("start", PIC)) == 1  # zero new submits
    new_looks = run.kie.calls("look", PIC)[looks:]
    assert new_looks and {call["task_id"] for call in new_looks} == {saved["task_id"]}
    assert not run.lines("possible_double_pay", PIC)


@pytest.mark.parametrize("lookup, starts, event", [(False, 2, "possible_double_pay"), (True, 1, "found_by_tag")])
def test_at64_killed_before_the_id_is_written(tmp_path, lookup, starts, event):
    run = Run(tmp_path, lookup=lookup)
    (run.kie.root / "die-before-id").write_text(PIC)
    assert killed(run.start())
    [accepted] = run.kie.calls("start", PIC)
    [intent] = run.lines("submitting", PIC)  # written before the paid call, with our own tag
    assert intent["tag"] == accepted["tag"] and not run.lines("submitted", PIC)

    run.finish()

    assert len(run.kie.calls("start", PIC)) == starts
    assert [line["tag"] for line in run.lines(event, PIC)] == [accepted["tag"]]
    assert run.units()[PIC]["state"] == "done"


def test_at6_restarting_a_finished_run_pays_for_nothing(tmp_path):
    run = Run(tmp_path)
    run.finish()
    calls = (run.kie.root / "calls.jsonl").read_text()

    run.finish()

    assert (run.kie.root / "calls.jsonl").read_text() == calls  # not one call of any kind
    assert len(run.lines("skipped_done")) == 3 and len(run.lines("done")) == 3


def test_at8_a_lock_of_a_dead_process_holds_nobody_up(tmp_path):
    run = Run(tmp_path, render_s=30)
    first = run.start()
    wait_for(lambda: len(run.lines("submitted")) == 3)
    with pytest.raises(RunBusy):  # while its owner lives, the lock is real
        RunFolder(run.path).__enter__()
    first.kill()
    assert killed(first)
    assert (run.path / "runner.lock").read_text().split() == [str(first.pid)]
    with pytest.raises(ProcessLookupError):
        os.kill(first.pid, 0)

    begin = time.monotonic()
    with RunFolder(run.path) as folder:
        folder.resume([])
        folder.ledger.send("started", DECK, PIC).result()
        assert time.monotonic() - begin < 2
        assert (run.path / "runner.lock").read_text().split() == [str(os.getpid())]


def test_at69a_resume_page_is_never_more_than_5_minutes_old(tmp_path, monkeypatch):
    clock = [datetime(2026, 12, 23, 9, 0).astimezone()]
    monkeypatch.setattr(ledger_module, "now", lambda: clock[0])
    page = Run(tmp_path).path / "RESUME.md"
    with RunFolder(page.parent) as folder:
        folder.resume([(DECK, PIC), ("speech", "script/slide-002")])
        folder.ledger.send("started", DECK, PIC)
        folder.tick()
        written, stamp = clock[0], page.stat().st_mtime_ns
        for _ in range(120):  # an hour in which nothing at all happens
            clock[0] += timedelta(seconds=30)
            folder.tick()
            if page.stat().st_mtime_ns != stamp:
                written, stamp = clock[0], page.stat().st_mtime_ns
            assert clock[0] - written <= timedelta(minutes=5)

        folder.write("renders/slide-002.png", "x")  # a lane change rewrites it at once
        folder.ledger.send("done", DECK, PIC, file="renders/slide-002.png")
        folder.tick()
        assert "Deck: 1 of 1 pieces." in page.read_text() and "Speech: 0 of 1 pieces." in page.read_text()


def test_at69b_units_file_deleted_mid_run_is_rebuilt(tmp_path):
    run = Run(tmp_path, slides=16, width=2, render_s=0.3)
    runner = run.start()
    wait_for(lambda: len(run.lines("done")) >= 2)
    (run.path / "units.json").unlink()
    wait_for((run.path / "units.json").exists)
    assert runner.poll() is None and run.state() == "working"  # rebuilt while the run was still going
    wait_for(lambda: len(run.lines("done")) >= 4)
    runner.kill()
    assert killed(runner)
    (run.path / "units.json").unlink()  # and again with no runner alive: only the ledger and the files are left
    finished = {line["unit"] for line in run.lines("done")}

    run.finish()

    assert {rec["state"] for rec in run.units().values()} == {"done"} and len(run.units()) == 16
    for unit in finished:
        assert len(run.kie.calls("start", unit)) == 1 and len(run.lines("done", unit)) == 1


def test_at69c_a_rule_changed_in_the_repo_does_not_reach_the_run(tmp_path):
    run = Run(tmp_path, slides=12, width=2, render_s=0.2)
    runner = run.start()
    wait_for(lambda: len(run.lines("done")) >= 1)
    run.repo_rules.write_text("new rules")
    runner.kill()
    assert killed(runner)
    run.finish()
    assert (run.path / "plan/rules.json").read_text() == "old rules"
    assert all(page.read_text().endswith("old rules") for page in (run.path / "renders").glob("*.png"))
    with pytest.raises(FileExistsError):  # nobody can pin over a run that exists
        RunFolder.create(run.path, run="run-2", pin={"rules.json": run.repo_rules})


def test_at69d_a_fresh_session_needs_only_the_run_folder(tmp_path):
    run = Run(tmp_path, slides=12, width=2, render_s=0.2)
    first = run.start()
    wait_for(lambda: len(run.lines("done")) >= 2)
    first.kill()
    assert killed(first) and run.state() == "working"
    page = (run.path / "RESUME.md").read_text()
    assert "Start the runner on this folder" in page and "It needs nothing else." in page

    run.finish()  # start() gives it an empty environment, another working folder and the path

    assert len(run.lines("runner_restarted")) == 1
    assert {line["unit"] for line in run.lines("done")} == set(run.units()) and len(run.units()) == 12


def test_at69e_the_run_goes_on_after_the_session_that_started_it_is_closed(tmp_path):
    run = Run(tmp_path, slides=16, width=2, render_s=0.3)
    window = ("import sys, time; sys.path.insert(0, sys.argv[1]); from runner.run_folder import start_detached; "
              "start_detached(sys.argv[2:], sys.argv[-1]); time.sleep(60)")
    session = subprocess.Popen([sys.executable, "-c", window, str(SCRIPTS), *run.argv()], start_new_session=True)
    wait_for(lambda: len(run.lines("done")) >= 2)
    os.killpg(session.pid, signal.SIGHUP)  # what the system does to everything in a window that closes
    assert session.wait(timeout=10) == -signal.SIGHUP
    at_close = len(run.lines("done"))
    assert at_close < 16

    wait_for(lambda: run.state() == "done")

    assert len(run.lines("done")) == 16 and not run.lines("runner_restarted")


# --- the rules under them --------------------------------------------------------------------------------------------


def test_names_are_the_specs_own():
    assert UNIT_STATES == ("waiting", "ready", "started", "done", "asking")
    assert RUN_STATES == ("asking", "working", "working_and_waiting_on_you", "done", "stopped_by_you")
    assert " ".join(EVENTS) == (
        "ready submitting started submitted found_by_tag possible_double_pay resent done failed lost rung_up "
        "thinking_used_all_room width_changed computer_busy provider_slow_down decision_opened decision_answered "
        "picked_for_you reminder_sent runner_restarted skipped_done")
    assert set(STATE_AFTER) < set(EVENTS) and set(STATE_AFTER.values()) < set(UNIT_STATES)


def test_hundreds_of_lines_at_once_never_mix(folder):
    def work(n):
        for i in range(20):
            folder.ledger.send("width_changed", width=i, worker=n, note="x" * 500)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(100)]
    for thread in threads:
        thread.start()
    written = 0
    while written < 2000:
        written += folder.ledger.drain(wait_s=5)
    raw = (folder.path / "ledger.jsonl").read_bytes().splitlines()
    assert len(raw) == len(read_lines(folder.path / "ledger.jsonl")) == 2000


def test_only_the_main_loop_writes(folder):
    errors = []

    def other():
        try:
            folder.ledger.drain()
        except RuntimeError as error:
            errors.append(error)

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    assert len(errors) == 1


def test_a_full_disk_loses_no_line_and_starts_no_paid_call(folder, monkeypatch):
    path, waiting = folder.path / "ledger.jsonl", []
    thread = threading.Thread(
        target=lambda: waiting.append(folder.ledger.send("submitting", DECK, PIC, tag="t1")))
    thread.start()
    thread.join()
    real = os.write
    monkeypatch.setattr(ledger_module.os, "write", lambda fd, data: real(fd, data[:20]))  # room for half a line
    with pytest.raises(OSError):
        folder.tick()
    assert path.read_bytes() == b""
    with pytest.raises(NotYet):  # the worker is still held, so it has not paid
        waiting[0].result(timeout=0.1)
    monkeypatch.setattr(ledger_module.os, "write", real)
    folder.tick()
    waiting[0].result(timeout=0.1)
    assert [line["event"] for line in read_lines(path)] == ["submitting"]


def test_a_line_torn_by_a_power_cut_costs_only_itself(folder):
    folder.ledger.send("ready", DECK, PIC)
    with open(folder.path / "ledger.jsonl", "ab") as fh:
        fh.write(b'{"t":"2026-12-23T09:00:00-05:00","lane":"deck","unit":"picture/sl')
    folder.__exit__()
    folder.__enter__()
    folder.ledger.send("started", DECK, PIC)
    assert [line["event"] for line in read_lines(folder.path / "ledger.jsonl")] == ["ready", "started"]


def test_a_unit_is_paid_for_at_most_twice_and_never_after_it_is_done(folder):
    send = folder.ledger.send
    for tag, event in (("t1", "submitted"), ("t2", "resent")):
        send("submitting", DECK, PIC, tag=tag)
        assert folder.ledger.units[PIC]["tag"] == tag
        send(event, DECK, PIC, tag=tag, task_id=f"id-{tag}")
    assert folder.ledger.units[PIC]["task_ids"] == ["id-t1", "id-t2"] and folder.ledger.units[PIC]["tag"] is None
    with pytest.raises(AlreadyPaid):
        send("submitting", DECK, PIC, tag="t3")
    send("lost", DECK, PIC)  # back in line, but what was paid for is still known
    assert folder.ledger.units[PIC]["state"] == "ready" and len(folder.ledger.units[PIC]["task_ids"]) == 2
    send("rung_up", DECK, PIC, rung=3)  # the other picture model starts clean
    assert folder.ledger.units[PIC]["task_ids"] == [] and folder.ledger.units[PIC]["rung"] == 3
    folder.write("renders/slide-002.png", "x")
    send("done", DECK, PIC, file="renders/slide-002.png")
    with pytest.raises(AlreadyPaid):
        send("submitting", DECK, PIC, tag="t4")


def test_a_start_nobody_answered_stays_open_until_its_tag_comes_back(folder):
    send, rec = folder.ledger.send, lambda: folder.ledger.units[PIC]
    send("submitting", DECK, PIC, tag="t1")
    send("failed", DECK, PIC, reason="the line went quiet")
    assert rec()["tag"] == "t1" and rec()["state"] == "ready"
    send("possible_double_pay", DECK, PIC, tag="t1")
    assert rec()["tag"] is None
    send("submitting", DECK, PIC, tag="t2")
    send("failed", DECK, PIC, reason="refused", tag="t2")  # clearly refused: nothing was paid
    assert rec()["tag"] is None and rec()["state"] == "ready"


def test_a_waiting_or_held_unit_is_not_handed_out_twice(folder):
    folder.resume([(DECK, PIC)])
    assert folder.ledger.units[PIC]["state"] == "waiting"
    folder.ledger.send("started", DECK, PIC)
    for event in ("provider_slow_down", "thinking_used_all_room", "possible_double_pay", "reminder_sent"):
        folder.ledger.send(event, DECK, PIC)
        assert folder.ledger.units[PIC]["state"] == "started", event
    folder.ledger.send("decision_opened", DECK, PIC, id="picture_fix")
    assert folder.ledger.units[PIC]["state"] == "asking"
    folder.ledger.send("decision_answered", DECK, PIC, id="picture_fix")
    assert folder.ledger.units[PIC]["state"] == "ready"
    with pytest.raises(ValueError):
        folder.ledger.declare("speech", PIC)  # one name is one unit for the whole run


def test_done_means_the_file_is_there(folder, tmp_path):
    (tmp_path / "elsewhere.png").write_text("x")
    folder.write("renders/empty.png", "")
    for file in ("renders/slide-002.png", "renders/empty.png", "../elsewhere.png", str(tmp_path / "elsewhere.png")):
        with pytest.raises(ValueError):
            folder.ledger.send("done", DECK, PIC, file=file)
    with pytest.raises(ValueError):
        folder.write("../elsewhere.png", "y")
    with pytest.raises(ValueError):
        folder.update(state="done")  # no units yet
    folder.write("renders/slide-002.png", "x")
    folder.ledger.send("done", DECK, PIC, file="renders/slide-002.png")
    folder.update(state="done")
    (folder.path / "renders/slide-002.png").unlink()
    with pytest.raises(ValueError):
        folder.update(state="done")
    folder.resume([])
    assert folder.ledger.units[PIC]["state"] == "ready"  # made again
    assert folder.ledger.units[PIC]["file"] is None
    for event in ("finished", "blocked"):
        with pytest.raises(ValueError):
            folder.ledger.send(event, DECK, PIC)
        with pytest.raises(ValueError):
            folder.update(state=event)


def test_a_worker_waiting_when_the_run_closes_gets_an_error_not_a_hang(folder, monkeypatch):
    waiting = []
    thread = threading.Thread(target=lambda: waiting.append(folder.ledger.send("started", DECK, PIC)))
    thread.start()
    thread.join()
    old = folder.ledger
    monkeypatch.setattr(ledger_module.os, "write", lambda fd, data: 0)
    with pytest.raises(OSError):
        folder.__exit__()
    monkeypatch.undo()
    with pytest.raises(OSError):
        waiting[0].result(timeout=0.1)
    with pytest.raises(RuntimeError):
        old.send("started", DECK, PIC)
    folder.__enter__()  # and the lock was let go


def test_a_deleted_run_folder_stays_deleted_and_stops_its_runner(folder, tmp_path):
    folder.path.rename(tmp_path / "gone")
    with pytest.raises(FileNotFoundError):
        folder.tick()
    assert not folder.path.exists()
    (tmp_path / "gone").rename(folder.path)


def test_the_resume_page_is_plain_words_and_never_ends_on_the_problem(folder):
    folder.resume([(DECK, PIC), (DECK, "picture/slide-010"), ("sales_page", "page/sales")])
    folder.ledger.send("decision_opened", DECK, PIC, id="picture_fix")
    folder.ledger.send("ready", DECK, "picture/slide-010")
    for state in RUN_STATES:
        folder.run["state"] = state
        folder.tick()
        (folder.path / "RESUME.md").unlink()
        folder.tick()
        page = (folder.path / "RESUME.md").read_text()
        assert not set("/_{}[]\\") & set(page), page
        assert "picture for slide 2" in page and "Sales page: 0 of 1 pieces." in page
        assert page.split("## The next step")[1].strip()
    assert "slide 10" not in page.split("## The next step")[1]
    folder.run["state"] = "working"
    (folder.path / "RESUME.md").unlink()
    folder.tick()
    assert "Next in line: picture for slide 10." in (folder.path / "RESUME.md").read_text()
