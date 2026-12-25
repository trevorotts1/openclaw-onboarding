#!/usr/bin/env python3
"""U54: the paid-test money guard (scripts/core/engine/testing/budget_guard.py).

R-TEST-1  with fake prices, a test plan worth $24 sends $20 or less and says exactly which tests were
          left out; a planted 720P test request is refused
and what that rests on: the price is on the disk before the send, also when the program is killed in
between; test programs side by side share one $20; a price nobody knows is never 0 and is learned from
the first job; the real cost counts, also when it is higher; writers, checkers and looks count too; and
an order the engine makes by itself has no way around the guard.

Every proof is also run against a guard with a hole planted in it, and has to go red there.

Free: fake model lists with fake prices, the fake KIE and the fake writer on this computer.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u54.py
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
import ast
import fcntl
import json
import os
import signal
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

from engine import eyes, ladder, roads, sender, writers                    # noqa: E402
from engine.testing import budget_guard                                    # noqa: E402
from engine.testing.budget_guard import Guard, Refused                     # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie                     # noqa: E402
from engine.testing.fake_writer import FakeWriter                          # noqa: E402

CREDIT = Decimal("0.005")
LISTS = {
    "video": {"models": [
        {"canonical_model_id": "fake/video", "pricing": {
            "usd_per_second": {"480P": 0.1, "720P": 0.2},
            "credits_per_second": {"480P": 20, "720P": 40}, "source_url": "a page"}},
        {"canonical_model_id": "fake/new-video"}]},
    "image": {"models": [
        {"canonical_model_id": "fake/picture", "pricing": {"usd_per_image": None}},
        {"canonical_model_id": "fake/empty-price", "pricing": {"usd_per_image": 0}}]},
    "audio": {"entries": [
        {"canonical_model_id": "suno-generate", "pricing": {"usd": 0.06}},
        {"canonical_model_id": "fake/voice"}]}}


def fake_lists(folder):
    """Model lists with fake prices, in place of the ones this copy ships."""
    found = {}
    for kind, doc in LISTS.items():
        found[kind] = Path(folder) / (kind + ".json")
        found[kind].write_text(json.dumps(doc), encoding="utf-8")
    return found


def video(seconds, size="480P", model="fake/video", **more):
    return dict({"request": {"model": model, "input": {
        "prompt": "a clip", "duration": seconds, "resolution": size}}}, **more)


def picture(aside=None, model="fake/picture"):
    return {"request": {"model": model, "input": {"prompt": "a picture", "resolution": "1K"}},
            "aside_usd": aside}


def words(aside=None):
    return {"request": {"model": "fake-writer", "messages": [{"role": "user", "content": "write"}]},
            "aside_usd": aside}


# ── the test programs that are killed, or run side by side ──────────────────

def program(how, folder):
    """What this file does when it is started with --program. KIE is a file here: a line for each job."""
    ladder.LISTS = {kind: Path(folder) / (kind + ".json") for kind in LISTS}
    guard, kie = Guard(folder), os.open(str(Path(folder) / "kie"), os.O_WRONLY | os.O_APPEND)

    def make(number):
        os.write(kie, b"yes\n")
        if how != "together":
            os.kill(os.getpid(), signal.SIGKILL)

    if how == "killed, and the total is written after the send":
        guard._add = lambda test, job, add=guard._add: make(0) or add(test, job)
    print("ready", flush=True)
    sys.stdin.readline()
    try:
        while True:
            guard.send(how, video(5), make)
    except Refused as why:
        print(why)


if __name__ == "__main__" and sys.argv[1:2] == ["--program"]:
    program(*sys.argv[2:])
    sys.exit()


# ── what the tests stand on ─────────────────────────────────────────────────

class Kie(FakeKie):
    """The fake KIE, with a bill: what a job costs is `real` by model, else what the list says."""

    def __init__(self, clock):
        super().__init__(clock.time)
        self.credits, self.real = 1e6, {}

    def _create(self, asked):
        given = asked["input"]
        self.price = self.real.get(asked["model"], 20 * given.get("duration", 0))
        return super()._create(asked)

    def make(self, request):
        """Send a job; its task id."""
        return self.answer("POST", "/api/v1/jobs/createTask", json.dumps(request).encode())[1][
            "data"]["taskId"]

    def cost(self, task):
        return self.answer("GET", "/api/v1/jobs/recordInfo?taskId=" + task, b"")[1]["data"][
            "creditsConsumed"]

    def bill(self):
        return sum(Decimal(str(j["credits"])) for j in self.jobs.values()) * CREDIT


@pytest.fixture
def place(tmp_path, monkeypatch):
    """A folder with an empty spend ledger, fake prices, and the doors put back afterwards."""
    monkeypatch.setattr(ladder, "LISTS", fake_lists(tmp_path))
    monkeypatch.setattr(ladder, "_credits_usd", lambda: float(CREDIT))
    for owner, name in ((sender.Sender, "_ask"), (writers, "_stream"), (eyes, "_ask"),
                        (roads, "_tiny")):
        monkeypatch.setattr(owner, name, getattr(owner, name))
    budget_guard.new(tmp_path)
    return tmp_path


@pytest.fixture
def kie():
    with Kie(FakeClock()) as fake:
        yield fake


def spent(guard):
    return Decimal(guard.report()["spent_usd"])


def lines(folder):
    return [json.loads(x) for x in (folder / budget_guard.LEDGER).read_text().splitlines()]


# ── R-TEST-1: a plan worth $24 ──────────────────────────────────────────────

PLAN = [{"test": "words", "jobs": [words("0.125")] * 4},                        # $0.50
        {"test": "clips", "jobs": [video(10), video(10)]},                      # $2.00
        {"test": "pictures", "jobs": [picture("1.00")] * 3},                    # $3.00, really $1.80
        {"test": "order one", "jobs": [video(45), video(15)]},                  # $6.00
        {"test": "order two", "jobs": [video(45), video(15)]},                  # $6.00
        {"test": "order three", "jobs": [video(45), video(10)]},                # $5.50: too much
        {"test": "a small one", "jobs": [video(10)]}]                           # $1.00


def prove_the_plan(folder, kie):
    """The plan, with a look at the ledger at the moment of every send."""
    guard, made, bill = Guard(folder), [], lambda: kie.bill() + Decimal("0.1") * made.count("writer")
    kie.real["fake/picture"] = 120                                              # $0.60

    def make(job, number):
        request, before = job["request"], bill()
        by_words = "messages" in request
        costs = Decimal("0.1") if by_words else CREDIT * (
            kie.real.get(request["model"]) or 20 * request["input"]["duration"])
        assert spent(guard) >= before + costs, "a send before its price was written down"
        if by_words:
            made.append("writer")
            guard.paid(number, usd=0.1)
        else:
            task = kie.make(request)
            made.append(task)
            guard.paid(number, credits=kie.cost(task))

    report = guard.run(PLAN, make)
    assert bill() <= 20
    assert report["left_out"] == {
        "order three": "it needs $5.5000 and $3.8000 of the $20 is left"}
    assert list(report["tests"]) == ["words", "clips", "pictures", "order one", "order two",
                                     "a small one"]                             # in the plan's order
    assert Decimal(report["spent_usd"]) == bill() == Decimal("17.2")
    assert Decimal(report["left_usd"]) == Decimal("2.8")
    assert len(made) == 4 + 2 + 3 + 2 + 2 + 1


def test_r_test_1_a_plan_worth_24_dollars_sends_20_or_less_and_says_what_was_left_out(place, kie):
    worth = sum(Decimal(job.get("aside_usd") or "0") + Decimal("0.1") * job["request"].get(
        "input", {}).get("duration", 0) for row in PLAN for job in row["jobs"])
    assert worth == 24
    prove_the_plan(place, kie)
    assert Guard(place).report()["left_out"].keys() == {"order three"}          # and it is kept


def hole_skips_the_guard(patch):
    patch.setattr(Guard, "send", lambda self, test, job, make: make(1))


def hole_reads_an_unknown_price_as_0(patch):
    real = budget_guard._price

    def price(book, job):
        units, by, like = real(book, job)
        return (0 if by == "set-aside" else units), by, like
    patch.setattr(budget_guard, "_price", price)


def hole_writes_the_total_after_the_send(patch):
    def send(self, test, job, make):
        make(len(lines(self.path.parent)))
        self._add(test, job)
    patch.setattr(Guard, "send", send)


def hole_has_another_cap(patch):
    patch.setattr(budget_guard, "CAP", 30 * budget_guard.UNIT)


@pytest.mark.parametrize("hole", [hole_skips_the_guard, hole_reads_an_unknown_price_as_0,
                                  hole_writes_the_total_after_the_send, hole_has_another_cap])
def test_the_proof_goes_red_for_a_guard_with_a_hole(place, kie, monkeypatch, hole):
    hole(monkeypatch)
    with pytest.raises(AssertionError):
        prove_the_plan(place, kie)


# ── R-TEST-1: 480P ──────────────────────────────────────────────────────────

BAD_SIZES = [video(5, "720P"), video(5, None), video(5, "480p"),
             video(5, "720P", "fake/new-video", aside_usd="1"),                 # no price in the list
             video(5, None, "nobody/knows", aside_usd="1"),                     # in no list at all
             video(5, "1080P", "omnihuman-2-0", aside_usd="1")]


def prove_the_size(folder, kie):
    guard = Guard(folder)
    for job in BAD_SIZES:
        with pytest.raises(Refused, match="every test video is made at 480P"):
            guard.send("sizes", job, lambda number: kie.make(job["request"]))
    report = guard.run([{"test": "a clip at 720P", "jobs": [video(5), video(5, "720P")]}],
                       lambda job, number: kie.make(job["request"]))
    assert report["left_out"]["a clip at 720P"] == (
        "fake/video is asked for 720P, and every test video is made at 480P")
    assert kie.sends == [] and spent(guard) == 0                                # also not its first clip


def test_r_test_1_a_test_video_above_480p_is_refused(place, kie):
    prove_the_size(place, kie)


def test_the_size_proof_goes_red_without_the_check(place, kie, monkeypatch):
    monkeypatch.setattr(budget_guard, "SIZE", "720P")
    with pytest.raises(BaseException) as red:
        prove_the_size(place, kie)
    assert red.type.__name__ == "Failed" and kie.sends


def test_a_song_and_a_mouth_repair_have_no_size_to_ask_for(place):
    guard = Guard(place)
    for model, aside in (("ai-music-api/generate", None), ("omnihuman-2-0", "0.28")):
        guard.send("sound", {"request": {"model": model, "input": {"prompt": "x"}},
                             "aside_usd": aside}, lambda number: None)
    assert spent(guard) == Decimal("0.34")


# ── prices ──────────────────────────────────────────────────────────────────

def test_a_price_nobody_knows_is_refused_and_an_empty_one_is_not_0(place):
    guard, made = Guard(place), []
    for job in (picture(), picture("0"), picture(model="fake/empty-price"), words(),
                video(-1), video(5, model="fake/new-video"),                    # -1: as long as KIE likes
                {"request": {"model": "fake/voice", "input": {"prompt": "x"}}}):
        with pytest.raises(Refused, match="nobody knows what .* costs"):
            guard.send("blind", job, made.append)
        assert not guard.begin("blind", [job])
    assert made == [] and spent(guard) == 0


def test_the_first_real_job_teaches_the_price(place):
    guard, by = Guard(place), lambda: lines(place)[-1]
    guard.send("t", picture("1"), lambda number: None)
    guard.send("t", picture("1"), lambda number: None)
    assert (by()["units"], by()["by"]) == (10_000, "set-aside")                 # nothing is known yet
    guard.paid(1, credits=60)
    guard.send("t", picture("1"), lambda number: None)
    assert (by()["units"], by()["by"]) == (3_000, "price")
    guard.paid(2, credits=80.5)                                                 # the dearest one counts
    guard.send("t", picture(), lambda number: None)
    assert by()["units"] == 4_025
    # five seconds teach what five seconds cost, not what ten do
    guard.send("t", video(5, model="fake/new-video", aside_usd="1"), lambda number: guard.paid(
        number, credits=100))
    guard.send("t", video(5, model="fake/new-video", aside_usd="1"), lambda number: None)
    assert (by()["units"], by()["by"]) == (5_000, "price")
    guard.send("t", video(10, model="fake/new-video", aside_usd="1"), lambda number: None)
    assert (by()["units"], by()["by"]) == (10_000, "set-aside")


def test_the_real_cost_counts_also_when_it_is_higher(place):
    guard = Guard(place)
    guard.send("t", words("19"), lambda number: guard.paid(number, usd=18.5))
    assert spent(guard) == Decimal("18.5")
    guard.send("t", words("1.5"), lambda number: guard.paid(number, usd=None))
    assert spent(guard) == 20                                                   # nobody knows: its price
    guard.paid(2, usd="1.7001")
    assert spent(guard) == Decimal("20.2001") and guard.report()["left_usd"] == "0.0000"
    with pytest.raises(Refused, match=r"it needs \$0.0001 and \$0.0000 of the \$20 is left"):
        guard.send("t", words("0.0001"), lambda number: pytest.fail("sent"))
    guard.paid(2, usd=0)                                                        # KIE had said no to it
    assert spent(guard) == Decimal("18.5")
    with pytest.raises(Refused, match="no call number 3"):
        guard.paid(3, usd=1)
    assert spent(guard) == Decimal("18.5")                                      # the ledger is still good


def test_money_is_whole_units_rounded_up(place):
    assert 0.1 + 0.2 != 0.3 and 3 * 0.1 != 0.3                                  # what a float makes of it
    assert [budget_guard._units(x) for x in (0.1 + 0.2, 3 * 0.1, 14 * 0.005, 0.0025, "0.00001",
                                             20, 0)] == [3_000, 3_000, 700, 25, 1, 200_000, 0]
    for bad in (float("nan"), float("inf"), -0.01, True, None, "much"):
        with pytest.raises(Refused, match="no amount of money"):
            budget_guard._units(bad)
    assert all(type(line.get("units", 0)) is int for line in lines(place))


# ── one ledger, that is never lost and never starts again ───────────────────

def test_a_ledger_that_is_gone_or_damaged_is_no_new_20_dollars(place, tmp_path_factory):
    guard, path = Guard(place), place / budget_guard.LEDGER
    for _ in range(3):
        guard.send("t", video(10), lambda number: None)
    good = path.read_bytes()
    with pytest.raises(FileExistsError):
        budget_guard.new(place)
    path.write_bytes(good + b'{"job": 4, "test": "t", "un')                     # a power cut
    assert spent(guard) == 3
    guard.send("t", video(10), lambda number: None)
    assert spent(guard) == 4
    rows = good.splitlines(True)
    for damage in (b"", good[1:], rows[0] + b"no line\n" + b"".join(rows[1:]),
                   b"".join(rows[:1] + rows[2:])):                              # a call taken out
        path.write_bytes(damage)
        with pytest.raises(Refused, match="damaged"):
            guard.send("t", video(1), lambda number: pytest.fail("sent"))
    nowhere = tmp_path_factory.mktemp("another folder")
    for ask in (lambda: Guard(nowhere).begin("t", [video(1)]), lambda: Guard(nowhere).report(),
                lambda: Guard(nowhere).run([], None)):
        with pytest.raises(Refused, match="cannot be opened"):
            ask()
    assert list(nowhere.iterdir()) == []


def start(how, folder):
    (folder / "kie").touch()
    return subprocess.Popen([sys.executable, __file__, "--program", how, str(folder)], text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def prove_a_kill_loses_nothing(how, folder):
    with start(how, folder) as killed:
        killed.communicate("go\n")
    assert killed.returncode == -signal.SIGKILL
    assert (folder / "kie").read_text() == "yes\n"                              # KIE has it and bills it
    assert spent(Guard(folder)) == Decimal("0.5"), "a cost was lost"


def test_a_kill_between_the_total_and_the_send_loses_no_cost(place):
    prove_a_kill_loses_nothing("killed", place)


def test_the_kill_proof_goes_red_when_the_total_is_written_after_the_send(place):
    with pytest.raises(AssertionError, match="a cost was lost"):
        prove_a_kill_loses_nothing("killed, and the total is written after the send", place)


def test_programs_side_by_side_share_one_20_dollars(place):
    programs = [start("together", place) for _ in range(3)]
    for one in programs:
        assert one.stdout.readline() == "ready\n"
    for one in programs:
        one.stdin.write("go\n")
        one.stdin.flush()
    ends = [one.communicate()[0] for one in programs]
    assert ends == ["it needs $0.5000 and $0.0000 of the $20 is left\n"] * 3
    assert (place / "kie").read_text().count("yes") == 40                       # 40 x $0.50
    assert spent(Guard(place)) == 20


def prove_nobody_else_gets_in(folder, monkeypatch):
    """The ledger is held from the reading of the total to the writing of the new one."""
    free, guard, real = [], Guard(folder), budget_guard._price

    def is_free():
        with open(folder / budget_guard.LEDGER, "rb") as other:
            try:
                HOLD(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    monkeypatch.setattr(budget_guard, "_price", lambda *given: free.append(is_free()) or real(*given))
    guard.send("t", video(5), lambda number: free.append(is_free()))
    assert free == [False, True]                                                # free during the send


HOLD = fcntl.flock


def test_no_other_program_gets_between_the_total_and_the_send(place, monkeypatch):
    prove_nobody_else_gets_in(place, monkeypatch)


def test_the_lock_proof_goes_red_without_the_lock(place, monkeypatch):
    monkeypatch.setattr(budget_guard, "fcntl", SimpleNamespace(LOCK_EX=0, flock=lambda *given: None))
    with pytest.raises(AssertionError):
        prove_nobody_else_gets_in(place, monkeypatch)


# ── an order the engine makes by itself ─────────────────────────────────────

class Writer(FakeWriter):
    """The fake writer; its answer says what it cost when `usd` is set."""
    usd = None

    def answer(self, method, path, raw):
        got = super().answer(method, path, raw)
        if self.usd is not None and isinstance(got[1], dict):
            got[1]["usage"] = {"cost": self.usd}
        return got


@pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")
def test_every_paid_call_of_the_engine_goes_through_the_guard(place, kie, tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    for name, value in {
            "OPENCLAW_HOME": tmp_path / "openclaw", "OPENCLAW_DATA_ROOT": tmp_path / "data",
            "DSAF_GOVERNOR_DIR": tmp_path / "counter", "KIE_LIVE_CACHE_DIR": tmp_path / "cache",
            "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
            "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
            "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
        monkeypatch.setenv(name, str(value))
    clock = FakeClock()
    guard, run = Guard(place), SimpleNamespace(clock=clock.time)
    asides = {"fake/picture": "0.5", "fake-writer": "0.01", "fake-eyes": "0.02"}
    guard.engine("an order", asides)
    guard.engine("an order", asides)               # put on twice, it still counts once

    def send(job):
        return sender.Sender(clock.sleep)._ask(run, "cmd_submit", job["request"])

    def look(task):
        return sender.Sender(clock.sleep)._ask(run, "cmd_save", task, str(tmp_path / "made"))

    def units():
        return [job["units"] for job in jobs()]

    def jobs():
        with guard._book() as book:
            return list(book.jobs.values())

    with Writer() as writer:
        # KIE: the price, then what it has really cost
        kie.real["fake/picture"] = 24
        first = send(picture())
        assert first["state"] == "queued" and units() == [5_000]
        assert look(first["task_id"])["saved_paths"] and units() == [1_200]
        send(picture())
        send(video(5))
        assert units() == [1_200, 1_200, 5_000]
        # KIE says no: free. No answer: nobody knows, so it is paid for
        kie.on("a clip", busy=True, times=1)
        assert send(video(5))["error"]["code"] == 429 and units()[3:] == [0]
        kie.after_accept = lambda job: (_ for _ in ()).throw(ConnectionResetError())
        assert send(video(5))["error"]["code"] in sender.NO_ANSWER and units()[4:] == [5_000]
        kie.after_accept = None
        # above 480P nothing leaves
        seen = len(kie.sends)
        assert "every test video is made at 480P" in send(video(5, "720P"))["error"]["msg"]
        assert len(kie.sends) == seen and len(units()) == 5
        # the writer and the checker, the eyes, and the road test
        url = writer.url + "/v1"
        body = writers.request_body("fake-writer", [{"role": "user", "content": "write"}], "high")
        ask = lambda: writers._stream(url + "/chat/completions", {}, body, 30, 30)       # noqa: E731
        assert ask()[0] and units()[5:] == [100]
        writer.on("write", busy=True, times=1)
        with pytest.raises(writers._Busy):
            ask()
        assert units()[6:] == [0]
        see = lambda: eyes._ask({"url": url, "model": "fake-eyes"}, "look", ["data:,x"])  # noqa: E731
        assert see()[1] is None and units()[7:] == [200]
        writer.usd = 0.0031
        assert see()[1] == 0.0031 and units()[8:] == [31]
        writer.usd = 0                             # this road does not say it: that is not "free"
        assert see() and units()[9:] == [200]
        assert roads._tiny(url, {}, "fake-writer", None, "road") == (True, None)
        assert units()[10:] == [100]
        # every call the fakes have seen stands in the ledger
        assert len(kie.sends) + len(writer.calls) == len(units()) == 11
        # and when the money is gone, none of the doors opens
        assert spent(guard) == Decimal("1.3031")
        guard.send("another test", words("18.6"), lambda number: None)
        left = len(kie.sends), len(writer.calls)
        assert guard.report()["left_usd"] == "0.0969" and send(video(5))["error"]["code"] == 402
        with pytest.raises(Refused, match=r"it needs \$0.1000 and \$0.0969"):
            guard.send("the rest", words("0.1"), lambda number: pytest.fail("sent"))
        guard.send("the rest", words(guard.report()["left_usd"]), lambda number: None)
        with pytest.raises(writers.Stuck, match=r"of the \$20 is left"):
            ask()
        with pytest.raises(eyes._Again, match=r"of the \$20 is left"):
            see()
        assert roads._tiny(url, {}, "fake-writer", None, "road")[0] is False
        assert (len(kie.sends), len(writer.calls)) == left
    assert spent(guard) == 20 and "an order" in guard.report()["left_out"]
    assert "another test" not in guard.report()["left_out"]                    # it fitted


def test_a_failed_job_can_be_free_and_a_good_one_cannot(place):
    guard = Guard(place)
    for number, state in ((1, "fail"), (2, "success")):
        guard.send("t", video(5), lambda n: None)
        with guard._book() as book:
            book.write(job=number, task="task-%d" % number)
        guard._came_home("task-%d" % number, {"credits_consumed": 0, "data": {"state_raw": state}})
    guard._came_home("task-2", {"credits_consumed": None, "data": {}})
    guard._came_home("of nobody", {"credits_consumed": 5, "data": {}})
    assert guard.report()["tests"]["t"] == {"calls": 2, "usd": "0.5000"}


def unguarded(folder):
    """Every place in the engine that makes a paid call by a door the guard is not on."""
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        told = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}          # docstrings
        asked = {id(a) for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(
            n.func, "attr", None) == "_ask" for a in n.args}
        for part in ast.walk(tree):
            if isinstance(part, ast.FunctionDef):
                for word in ast.walk(part):
                    if (not isinstance(word, ast.Constant) or not isinstance(word.value, str)
                            or id(word) in told):
                        continue
                    where = "%s:%s" % (path.name, part.name)
                    if "chat/completions" in word.value and where not in (
                            "writers.py:_ask", "eyes.py:_ask", "roads.py:_tiny"):
                        found.append(where)
                    elif word.value == "cmd_submit" and id(word) not in asked:
                        found.append(where)
    return found


def test_the_engine_has_no_other_door(tmp_path):
    assert unguarded(CORE / "engine") == []
    (tmp_path / "new_part.py").write_text(
        'def ask(url):\n    return post(url + "/chat/completions")\n'
        'def send(door, job):\n    return getattr(door, "cmd_submit")(job)\n', encoding="utf-8")
    assert unguarded(tmp_path) == ["new_part.py:ask", "new_part.py:send"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
